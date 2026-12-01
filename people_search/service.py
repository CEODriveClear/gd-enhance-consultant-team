"""Service entry points shared by the HTTP handler and worker."""
import json
import os
import threading
import time
from collections import OrderedDict

from .assist import AiFilterGenerator, PlacesResolver, ai_column
from .enrichment import Enrichment
from .waterfall import steps_for, update_steps
from .searches import PATH as SAVED_SEARCHES, Searches
from .filters import FIELDS, OPTIONS, TAXONOMY, normalize_state, to_search_filters
from .imports import ImportJobs, pricing
from .providers import InstantlyProvider, MockProvider, ProviderError, QUALITY


class PeopleSearch:
    def __init__(self, desk, provider=None, places=None):
        self.desk = desk
        self.provider = provider if provider is not None else (
            InstantlyProvider(os.environ.get("INSTANTLY_API_KEY", ""))
            if os.environ.get("LEADFINDER_PROVIDER") == "instantly" else MockProvider()
        )
        self.places = places or PlacesResolver(os.environ.get("GOOGLE_PLACES_API_KEY", ""))
        live = self.provider.capabilities()["mode"] == "instantly"
        if not live and places is None:
            self.places = PlacesResolver()
        self.ai = AiFilterGenerator(self.places, os.environ.get("OPENAI_API_KEY", "") if live else "",
                                    os.environ.get("OPENAI_MODEL", "gpt-4.1-mini"))
        self.jobs = ImportJobs(self)
        self.searches = Searches(desk)
        self.enrichment = Enrichment(self)
        self.cache = OrderedDict()
        self.lock = threading.Lock()

    def owned(self, db):
        return {row[0] for row in db.execute("SELECT provider_id FROM leadfinder_owned WHERE mode='mock'")}

    def options(self, state):
        return {api: True for key, api in OPTIONS.items() if state.get(key)}

    def preview(self, data):
        state = normalize_state(data.get("state", {}))
        filters, options = to_search_filters(state), self.options(state)
        key = json.dumps([filters, options], sort_keys=True)
        if self.desk and self.provider.capabilities()["mode"] == "mock":
            with self.desk.db() as db:
                owned = self.owned(db)
            options["owned"] = owned
            key += "|" + ",".join(sorted(owned))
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

    def route(self, method, path, query, data=None):
        if path == SAVED_SEARCHES or path.startswith(SAVED_SEARCHES + "/"):
            return self.searches.saved(method, path, data)
        if path == "/api/leadfinder/waterfall":
            if method == "GET":
                with self.desk.db() as db:
                    return {"steps": steps_for(db)}
            if method == "PUT":
                with self.desk.db(True) as db:
                    return {"steps": update_steps(db, data)}
        if method == "GET":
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
                    self.searches.record(result["state"])
                return result
            if path == "/api/leadfinder/quality-counts":
                if not self.provider.capabilities()["quality"]:
                    raise ProviderError(400, "Lead quality counts are unavailable for this provider.")
                state = normalize_state(data.get("state", {}))
                options = self.options(state)
                filters = to_search_filters(state)
                options = {key: value for key, value in options.items() if key not in QUALITY}
                total = self.provider.count(filters, options)
                counts = {key: {"matching": self.provider.count(filters, {**options, key: True})}
                          for key in QUALITY}
                counts["skip_overcontacted"]["removed"] = total - counts["skip_overcontacted"]["matching"]
                return {"total": total, **counts}
        raise ProviderError(404, "People Search action not found.")
