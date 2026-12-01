"""Service entry points shared by the HTTP handler and worker."""
import json
import threading
import time
from collections import OrderedDict

from .assist import AiFilterGenerator, PlacesResolver, ai_column
from .enrichment import Enrichment
from .hardening import Privacy, RateLimit, audit, digest
from .waterfall import steps_for, update_steps
from .searches import PATH as SAVED_SEARCHES, Searches
from .filters import FIELDS, OPTIONS, TAXONOMY, normalize_state, to_search_filters
from .imports import ImportJobs, pricing
from .providers import InstantlyProvider, MockProvider, ProviderError, QUALITY


MOCK_KEYS = {digest("mock:" + str(index)): str(index) for index in range(1, 251)}


class PeopleSearch:
    def __init__(self, desk, provider=None, places=None):
        self.desk = desk
        settings = desk.s if desk else None
        self.provider = provider if provider is not None else (
            InstantlyProvider(settings.instantly_key)
            if settings.leadfinder_provider == "instantly" else MockProvider()
        )
        live = self.provider.capabilities()["mode"] == "instantly"
        self.places = places or PlacesResolver(settings.google_places_key if settings and live else "")
        self.ai = AiFilterGenerator(self.places, settings.openai_key if settings and live else "",
                                    settings.openai_model if settings else "gpt-4.1-mini")
        self.jobs = ImportJobs(self)
        self.searches = Searches(desk)
        self.enrichment = Enrichment(self)
        self.privacy = Privacy(desk)
        self.limits = RateLimit()
        self.cache = OrderedDict()
        self.lock = threading.Lock()

    @staticmethod
    def mock_options(db):
        owned = {row[0] for row in db.execute("SELECT provider_id FROM leadfinder_owned WHERE mode='mock'")}
        blocked = {MOCK_KEYS[row[0]] for row in db.execute("SELECT digest FROM leadfinder_suppression WHERE reason='deletion'")
                   if row[0] in MOCK_KEYS}
        return {"owned": owned, "blocked": blocked}

    def options(self, state):
        return {api: True for key, api in OPTIONS.items() if state.get(key)}

    def preview(self, data):
        state = normalize_state(data.get("state", {}))
        filters, options = to_search_filters(state), self.options(state)
        key = json.dumps([filters, options], sort_keys=True)
        if self.desk and self.provider.capabilities()["mode"] == "mock":
            with self.desk.db() as db:
                mock_options = self.mock_options(db)
            options.update(mock_options)
            key += json.dumps({key: sorted(values) for key, values in mock_options.items()}, sort_keys=True)
        with self.lock:
            cached = self.cache.get(key)
            if cached and cached[0] > time.monotonic():
                self.cache.move_to_end(key)
                return cached[1]
        result = {"state": state, **self.provider.preview(filters, options)}
        result["label"] = "Over 1,000,000" if result["capped"] else f"{result['total']:,}"
        with self.lock:
            self.cache[key] = (time.monotonic() + 60, result)
            self.cache.move_to_end(key)
            if len(self.cache) > 64:
                self.cache.popitem(last=False)
        return result

    def telemetry(self):
        with self.desk.db() as db:
            metrics = dict(db.execute("SELECT metric,value FROM leadfinder_metrics WHERE mode=?", (self.jobs.mode,)).fetchall())
            events = [dict(row) for row in db.execute("SELECT event,subject,created FROM leadfinder_audit ORDER BY id DESC LIMIT 40")]
        checked, saved = metrics.get("email_checked", 0), metrics.get("saved", 0)
        return {"mode": self.jobs.mode, "searches": metrics.get("searches", 0),
                "conversions": metrics.get("conversions", 0), "saved": saved,
                "email_hit_rate": metrics.get("email_hits", 0) / checked if checked else None,
                "credits_per_lead": (metrics.get("charged_units", 0) / 4 / saved if saved else None)
                if self.jobs.mode == "mock" else None, "events": events}

    def route(self, method, path, query, data=None):
        if path.endswith("/ai-filters"):
            self.limits.check("ai", 24)
        elif path.endswith(("/convert", "/enrich")):
            self.limits.check("conversion", 30)
        elif path.endswith(("/preview", "/quality-counts")):
            self.limits.check("search", 160)
        elif method == "GET":
            self.limits.check("read", 300)
        else:
            self.limits.check("settings", 60)
        if path == SAVED_SEARCHES or path.startswith(SAVED_SEARCHES + "/"):
            return self.searches.saved(method, path, data)
        if path == "/api/leadfinder/waterfall":
            if method == "GET":
                with self.desk.db() as db:
                    return {"steps": steps_for(db)}
            if method == "PUT":
                with self.desk.db(True) as db:
                    steps = update_steps(db, data)
                    audit(db, "waterfall.updated")
                    return {"steps": steps}
        if method == "GET":
            if path == "/api/leadfinder/metrics":
                return self.telemetry()
            if path == "/api/leadfinder/enrichment-options":
                return self.enrichment.definitions()
            if path == "/api/leadfinder/enrichments":
                list_id = query.get("list", [""])[0]
                after = query.get("after", ["0"])[0]
                if not list_id.isdecimal() or not after.isdecimal() or max(len(list_id), len(after)) > 15:
                    raise ValueError("Choose a list and a valid results page.")
                return self.enrichment.history(int(list_id), int(after))
            if path == "/api/leadfinder/recent-searches":
                return self.searches.recent()
            if path == "/api/credits":
                return self.jobs.balance()
            if path == "/api/leadfinder/jobs":
                return self.jobs.recent()
            if path.startswith("/api/leadfinder/jobs/"):
                return self.jobs.report(path.rsplit("/", 1)[-1])
            if path == "/api/leadfinder/taxonomy":
                return {"taxonomy": TAXONOMY, "fields": FIELDS, "options": OPTIONS,
                        "capabilities": self.provider.capabilities()}
            if path == "/api/leadfinder/destinations":
                with self.desk.db() as db:
                    return {"lists": [dict(row) for row in db.execute("SELECT id, name FROM lists ORDER BY name")]}
            if path == "/api/leadfinder/places":
                return {"places": self.places.suggest(query.get("q", [""])[0])}
        if method == "POST":
            if path == "/api/leadfinder/privacy/suppress":
                return self.privacy.suppress(data)
            if path == "/api/leadfinder/privacy/delete":
                response = self.privacy.delete(data)
                with self.lock:
                    self.cache.clear()
                return response
            if path == "/api/leadfinder/enrich":
                return self.enrichment.run(data)
            if path == "/api/leadfinder/enrichments/stop":
                return self.enrichment.stop(data)
            if path == "/api/leadfinder/convert":
                return self.jobs.enqueue(data)
            if path == "/api/leadfinder/credits/top-up":
                return self.jobs.top_up(data)
            if path == "/api/leadfinder/estimate":
                extra = ai_column(data["ai"])["cost"] if data.get("ai") else 0
                return pricing(data.get("count"), data.get("email", True), data.get("profile", True), extra)
            if path == "/api/leadfinder/ai-filters":
                return {"state": self.ai.generate(data.get("sentence"))}
            if path == "/api/leadfinder/preview":
                result = self.preview(data)
                if self.desk:
                    self.searches.record(result["state"], self.jobs.mode)
                return result
            if path == "/api/leadfinder/quality-counts":
                if not self.provider.capabilities()["quality"]:
                    raise ProviderError(400, "Lead quality counts are unavailable for this provider.")
                state = normalize_state(data.get("state", {}))
                options = self.options(state)
                filters = to_search_filters(state)
                options = {key: value for key, value in options.items() if key not in QUALITY}
                if self.desk:
                    with self.desk.db() as db:
                        options.update(self.mock_options(db))
                total = self.provider.count(filters, options)
                counts = {key: {"matching": self.provider.count(filters, {**options, key: True})}
                          for key in QUALITY}
                counts["skip_overcontacted"]["removed"] = total - counts["skip_overcontacted"]["matching"]
                return {"total": total, **counts}
        raise ProviderError(404, "People Search action not found.")
