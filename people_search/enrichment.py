"""Sample list enrichment, with named outputs and automatic updates."""
import json
import time

from .assist import ai_column, canned_column
from .filters import integer, string
from .hardening import audit, is_suppressed
from .imports import add_entry, balance_units, units_as_credits
from .providers import ProviderError, mock_rows, mock_waterfall
from .waterfall import steps_for


ENRICHMENTS = {
    "email_verification": ("Email verification", 1),
    "joblisting": ("Open roles", 4),
    "technologies": ("Technologies", 2),
    "news": ("Company news", 2),
    "funding": ("Funding", 2),
    "signals": ("Signals", 4),
    "custom_flow": ("Work email waterfall", 8),
    "fully_enriched_profile": ("Company and role details", 2),
    "ai": ("AI column", 2),
}


class Enrichment:
    def __init__(self, service):
        self.service, self.desk = service, service.desk

    def definitions(self):
        from .assist import AI_INPUTS, AI_MODELS, AI_STARTERS
        return {"types": ENRICHMENTS, "starters": AI_STARTERS, "models": AI_MODELS, "inputs": AI_INPUTS,
                "can_run": self.service.jobs.mode == "mock"}

    def settings(self, data):
        kind = data.get("kind")
        if not isinstance(kind, str) or kind not in ENRICHMENTS:
            raise ValueError("Choose a list enrichment.")
        list_id = integer(data.get("list_id"), 1, 10**15)
        limit = integer(data.get("limit", 10), 1, 200)
        ai = ai_column(data.get("ai")) if kind == "ai" else None
        signal = string(data.get("signal", "job_change"), "signals") if kind == "signals" else None
        column = "ai:" + ai["name"].casefold() if ai else "signals:" + signal if signal else kind
        return {"kind": kind, "list_id": list_id, "limit": limit, "column": column,
                "ai": ai, "signal": signal, "auto_update": data.get("auto_update") is True and data.get("trial") is not True,
                "price": ai["cost"] if ai else ENRICHMENTS[kind][1]}

    def run(self, data):
        if self.service.jobs.mode != "mock":
            raise ProviderError(403, "Use demo mode for list enrichments. Live import enrichment is configured during conversion.")
        request = self.settings(data)
        with self.desk.db(True) as db:
            self.check_list(db, request["list_id"])
            rows = db.execute("""SELECT prospect_id FROM prospect_lists WHERE list_id=? ORDER BY prospect_id LIMIT ?""",
                              (request["list_id"], request["limit"])).fetchall()
            request["flow"] = [step["id"] for step in steps_for(db) if step["enabled"]]
            if request["kind"] == "custom_flow" and not request["flow"]:
                raise ValueError("Enable a provider before running the email waterfall.")
            if data.get("trial") is not True:
                db.execute("""UPDATE leadfinder_enrich_runs SET auto_update=0
                              WHERE list_id=? AND column_key=? AND auto_update=1""",
                           (request["list_id"], request["column"]))
                db.execute("""DELETE FROM leadfinder_enrich_pending
                              WHERE run_id IN (SELECT id FROM leadfinder_enrich_runs WHERE auto_update=0)""")
            run_id = db.execute("""INSERT INTO leadfinder_enrich_runs(list_id,kind,column_key,request,auto_update,created)
                                  VALUES (?,?,?,?,?,?)""", (request["list_id"], request["kind"], request["column"],
                                    json.dumps(request), int(request["auto_update"]), int(time.time()))).lastrowid
            audit(db, "enrichment.started", run_id)
            for row in rows:
                self.process(db, run_id, request, row["prospect_id"])
            return self.history_row(db.execute("SELECT * FROM leadfinder_enrich_runs WHERE id=?", (run_id,)).fetchone())

    def check_list(self, db, list_id):
        if not db.execute("SELECT 1 FROM lists WHERE id=?", (list_id,)).fetchone():
            raise ProviderError(404, "Customer list not found.")

    def process(self, db, run_id, request, prospect_id):
        list_id, key, kind, ai = request["list_id"], request["column"], request["kind"], request["ai"]
        if ai and not ai["overwrite"] and db.execute("""SELECT 1 FROM leadfinder_enrich_results
            WHERE list_id=? AND prospect_id=? AND column_key=?""", (list_id, prospect_id, key)).fetchone():
            return
        row = db.execute("""SELECT p.id,p.name,p.company,x.title,x.location,x.headcount,x.niche
                            FROM prospect_lists l JOIN prospects p ON p.id=l.prospect_id
                            LEFT JOIN prospect_profiles x ON x.prospect_id=p.id
                            WHERE l.list_id=? AND l.prospect_id=?""", (list_id, prospect_id)).fetchone()
        if not row:
            return
        emails = [email[0] for email in db.execute("""SELECT c.address FROM prospect_channels pc
                  JOIN contacts c ON c.id=pc.contact_id WHERE pc.prospect_id=? AND c.channel='email'""",
                                                    (prospect_id,))]
        if any(is_suppressed(db, email) for email in emails):
            return
        owned = db.execute("""SELECT provider_id FROM leadfinder_owned
                              WHERE mode='mock' AND prospect_id=? ORDER BY provider_id LIMIT 1""", (prospect_id,)).fetchone()
        fixture_id = int(owned[0]) if owned else 1 + (row["id"] % 250)
        sample = FIXTURES[fixture_id]
        label, cost = ENRICHMENTS[kind]
        trail = []
        if ai:
            label = ai["name"]
            value = canned_column(ai, {"first_name": row["name"].split(" ")[0], "full_name": row["name"],
                                       "company_name": row["company"], "title": row["title"], "location": row["location"]})
            cost = ai["cost"]
        elif kind == "custom_flow":
            value, trail, cost = mock_waterfall(sample, request["flow"])
            value = value or "No verified demo match"
        elif kind == "fully_enriched_profile":
            value = f"{sample['industry']} · {sample['size']} employees · {sample['department']}"
        else:
            value = {"email_verification": "Sample email checks passed", "joblisting": sample["jobListing"],
                     "technologies": sample["technologies"], "news": sample["news"].replace("_", " "),
                     "funding": sample["funding_type"].replace("_", " "),
                     "signals": (request["signal"] or "").replace("_", " ") + " · Sample signal"}[kind]
        if cost:
            add_entry(db, "charge", cost, -cost)
        payload = json.dumps({"label": label, "value": value, "trail": trail, "mode": "mock"})
        db.execute("""INSERT INTO leadfinder_enrich_results(list_id,prospect_id,column_key,value,run_id) VALUES(?,?,?,?,?)
                      ON CONFLICT(list_id,prospect_id,column_key) DO UPDATE
                      SET value=excluded.value,run_id=excluded.run_id""", (list_id, prospect_id, key, payload, run_id))
        db.execute("""UPDATE leadfinder_enrich_runs SET processed=processed+1,charged_units=charged_units+? WHERE id=?""",
                   (cost, run_id))

    @staticmethod
    def history_row(row):
        request = json.loads(row["request"])
        return {"id": row["id"], "kind": row["kind"], "name": request["ai"]["name"] if request["ai"] else ENRICHMENTS[row["kind"]][0],
                "processed": row["processed"], "charged": units_as_credits(row["charged_units"]),
                "auto_update": bool(row["auto_update"]), "created": row["created"]}

    def history(self, list_id, after=0):
        with self.desk.db() as db:
            self.check_list(db, list_id)
            runs = [self.history_row(row) for row in db.execute(
                "SELECT * FROM leadfinder_enrich_runs WHERE list_id=? ORDER BY id DESC LIMIT 30", (list_id,))]
            rows = [dict(row) for row in db.execute("""SELECT p.id,p.name,p.company
                    FROM prospect_lists l JOIN prospects p ON p.id=l.prospect_id
                    WHERE l.list_id=? AND p.id>? AND (EXISTS(SELECT 1 FROM leadfinder_owned o WHERE o.prospect_id=p.id)
                      OR EXISTS(SELECT 1 FROM leadfinder_enrich_results r WHERE r.list_id=l.list_id AND r.prospect_id=p.id))
                    ORDER BY p.id LIMIT 51""", (list_id, after))]
            next_page = rows[49]["id"] if len(rows) > 50 else None
            for row in rows[:50]:
                row["columns"] = [value for item in db.execute("""SELECT value FROM leadfinder_enrich_results
                       WHERE list_id=? AND prospect_id=? ORDER BY column_key LIMIT 50""", (list_id, row["id"]))
                       if (value := json.loads(item[0])).get("mode") == self.service.jobs.mode]
                profile = db.execute("""SELECT d.details FROM leadfinder_profile_details d
                    JOIN leadfinder_owned o ON d.mode=o.mode AND d.provider_id=o.provider_id
                    WHERE o.prospect_id=? AND o.mode=? ORDER BY o.provider_id LIMIT 1""",
                                     (row["id"], self.service.jobs.mode)).fetchone()
                if profile:
                    row["columns"].extend({"label": label, "value": value}
                                          for label, value in json.loads(profile[0]).items())
                row["providers"] = [hit for item in db.execute("""SELECT provider_results FROM leadfinder_owned
                       WHERE prospect_id=? AND mode=? LIMIT 1""", (row["id"], self.service.jobs.mode))
                                    for hit in json.loads(item[0])]
            return {"runs": runs, "rows": rows[:50], "next": next_page}

    def stop(self, data):
        run_id = integer(data.get("id"), 1, 10**15)
        with self.desk.db(True) as db:
            db.execute("UPDATE leadfinder_enrich_runs SET auto_update=0 WHERE id=?", (run_id,))
            db.execute("DELETE FROM leadfinder_enrich_pending WHERE run_id=?", (run_id,))
            audit(db, "enrichment.auto-update-stopped", run_id)
        return {"stopped": True}

    def step(self):
        if self.service.jobs.mode != "mock":
            return False
        with self.desk.db() as db:
            if not db.execute("SELECT 1 FROM leadfinder_enrich_pending LIMIT 1").fetchone():
                return False
        with self.desk.db(True) as db:
            row = db.execute("""SELECT p.run_id,p.prospect_id,r.request FROM leadfinder_enrich_pending p
                                JOIN leadfinder_enrich_runs r ON r.id=p.run_id WHERE r.auto_update=1
                                ORDER BY p.run_id,p.prospect_id LIMIT 1""").fetchone()
            if not row:
                return False
            request = json.loads(row["request"])
            if balance_units(db) < request["price"]:
                return False
            self.process(db, row["run_id"], request, row["prospect_id"])
            db.execute("DELETE FROM leadfinder_enrich_pending WHERE run_id=? AND prospect_id=?",
                       (row["run_id"], row["prospect_id"]))
        return True


FIXTURES = {int(row["id"]): row for row in mock_rows()}
