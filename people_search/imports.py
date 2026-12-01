"""Conversion pricing and persistent import operations.

Credit amounts are represented in quarter-credit units in SQLite.
"""
import json
import re
from urllib.parse import urlsplit
import time
import uuid

from .filters import integer, normalize_state, search_title, to_search_filters
from geography import locate_record
from lead_finder import valid_address

from .assist import ai_column, canned_column
from .providers import ProviderError
from .hardening import LINKEDIN_SQL, add_metric, audit, is_suppressed
from .waterfall import steps_for


EMAIL_ESTIMATE = 6
EMAIL_MAX = 8
PROFILE_PRICE = 2


def pricing(count, email, profile, extra=0):
    count = integer(count, 1, 1_000_000)
    if type(email) is not bool or type(profile) is not bool:
        raise ValueError("Choose whether to include email and profile details.")
    estimate_rate = email * EMAIL_ESTIMATE + profile * PROFILE_PRICE + extra
    maximum_rate = email * EMAIL_MAX + profile * PROFILE_PRICE + extra
    return {"count": count, "estimate": count * estimate_rate / 4, "maximum": count * maximum_rate / 4,
            "rates": {"email": EMAIL_ESTIMATE / 4 if email else 0, "profile": PROFILE_PRICE / 4 if profile else 0,
                      "extras": extra / 4}, "reserve_units": count * maximum_rate}


INITIAL_UNITS = 4_000
REQUEST_KEY = re.compile(r"[a-zA-Z0-9_-]{16,80}")


def units_as_credits(units):
    return units / 4


def balance_units(db):
    row = db.execute("SELECT balance_after FROM credit_ledger ORDER BY id DESC LIMIT 1").fetchone()
    return row[0] if row else INITIAL_UNITS


def add_entry(db, kind, units, change, job_id=None):
    after = balance_units(db) + change
    if after < 0:
        raise ProviderError(402, "Not enough demo credits for this import. Reduce the count or add demo credits.")
    db.execute("INSERT INTO credit_ledger(job_id,kind,units,balance_after,created) VALUES (?,?,?,?,?)",
               (job_id, kind, units, after, int(time.time())))
    return after


class ImportJobs:
    def __init__(self, service):
        self.service = service
        self.desk = service.desk

    @property
    def mode(self):
        return self.service.provider.capabilities()["mode"]

    def balance(self):
        if self.mode != "mock":
            return {"mode": self.mode, "balance": None}
        with self.desk.db() as db:
            return {"mode": self.mode, "balance": units_as_credits(balance_units(db))}

    def top_up(self, data):
        if self.mode != "mock":
            raise ProviderError(403, "Manage your paid balance with the provider.")
        amount = integer(data.get("amount"), 1, 100_000) * 4
        with self.desk.db(True) as db:
            balance = add_entry(db, "top_up", amount, amount)
            audit(db, "credits.demo-top-up", amount // 4)
        return {"mode": "mock", "balance": units_as_credits(balance)}

    def prepare(self, data):
        state = normalize_state(data.get("state", {}))
        email, profile = data.get("email", True), data.get("profile", True)
        ai = ai_column(data["ai"]) if data.get("ai") else None
        quote = pricing(data.get("count"), email, profile, ai["cost"] if ai else 0)
        selected = data.get("selected", [])
        if not isinstance(selected, list) or any(not isinstance(i, str) or not i or len(i) > 128 for i in selected):
            raise ValueError("Choose valid preview profiles.")
        if selected and (len(selected) != quote["count"] or len(selected) > 50 or len(set(selected)) != len(selected)):
            raise ValueError("Choose up to 50 distinct preview profiles.")
        if selected and not self.service.provider.capabilities()["selection"]:
            raise ValueError("This provider supports importing by search and count.")
        list_id = integer(data.get("list_id", 0), 0, 10**15)
        name = data.get("name") or search_title(state)
        if not isinstance(name, str) or not 0 < len(name.strip()) <= 100:
            raise ValueError("Use a name between 1 and 100 characters.")
        destination = data.get("destination", "list")
        if destination not in ("list", "campaign"):
            raise ValueError("Choose a customer list or campaign draft.")
        request = {"filters": to_search_filters(state), "options": self.service.options(state),
                   "selected": selected, "count": quote["count"], "email": email, "profile": profile,
                   "list_id": list_id, "name": name.strip(), "destination": destination}
        request["ai"] = ai
        return request, quote

    def enqueue(self, data):
        key = data.get("key")
        if not isinstance(key, str) or not REQUEST_KEY.fullmatch(key):
            raise ValueError("Use an idempotency key for conversion.")
        request, quote = self.prepare(data)
        with self.desk.db(True) as db:
            existing = db.execute("SELECT * FROM lead_import_jobs WHERE request_key=?", (key,)).fetchone()
            if existing:
                return self.serialize(existing)
            if request["selected"]:
                options = {**request["options"], **self.service.mock_options(db)}
                preview = self.service.provider.preview(request["filters"], options)
                if not set(request["selected"]).issubset(row["id"] for row in preview["leads"]):
                    raise ValueError("Select profiles from the current preview.")
            if request["list_id"] and not db.execute("SELECT 1 FROM lists WHERE id=?",
                                                      (request["list_id"],)).fetchone():
                raise ValueError("Choose an existing customer list.")
            request["flow"] = [step["id"] for step in steps_for(db) if step["enabled"]]
            if request["email"] and not request["flow"]:
                raise ValueError("Enable an email provider or turn off work email enrichment.")
            reserve = quote["reserve_units"] if self.mode == "mock" else 0
            job_id, timestamp = uuid.uuid4().hex, int(time.time())
            if self.mode == "mock":
                mock_options = self.service.mock_options(db)
                request["options"].update({key: sorted(value) for key, value in mock_options.items()})
            request["remote_name"] = f"{request['name'][:75]} ({job_id[:8]})"
            request["job_id"] = job_id
            db.execute("""INSERT INTO lead_import_jobs(id,request_key,mode,request_json,status,reserved_units,created,updated)
                          VALUES(?,?,?,?,'queued',?,?,?)""",
                       (job_id, key, self.mode, json.dumps(request), reserve, timestamp, timestamp))
            audit(db, "import.queued", job_id)
            add_metric(db, self.mode, "conversions")
            if reserve:
                add_entry(db, "reserve", reserve, -reserve, job_id)
            return self.serialize(db.execute("SELECT * FROM lead_import_jobs WHERE id=?", (job_id,)).fetchone())

    def report(self, job_id):
        with self.desk.db() as db:
            row = db.execute("SELECT * FROM lead_import_jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                raise ProviderError(404, "Import not found.")
            return self.serialize(row)

    def recent(self):
        with self.desk.db() as db:
            return {"jobs": [self.serialize(row) for row in db.execute(
                "SELECT * FROM lead_import_jobs WHERE mode=? ORDER BY created DESC, rowid DESC LIMIT 12",
                (self.mode,))]}

    def recover(self):
        with self.desk.db(True) as db:
            db.execute("UPDATE lead_import_jobs SET status='queued',next_check=0 WHERE status='starting' AND mode='mock'")
            db.execute("""UPDATE lead_import_jobs SET status='review',error=?
                          WHERE status='starting' AND mode='instantly'""",
                       ("Check the provider before retrying. Its import may have been accepted.",))

    def step(self):
        timestamp = int(time.time())
        with self.desk.db() as db:
            if not db.execute(
                """SELECT 1 FROM lead_import_jobs WHERE mode=? AND status IN ('queued','running')
                   AND next_check<=? LIMIT 1""",
                (self.mode, timestamp),
            ).fetchone():
                return False
        with self.desk.db(True) as db:
            job = db.execute("""SELECT * FROM lead_import_jobs WHERE mode=? AND status IN ('queued','running')
                                AND next_check<=? ORDER BY next_check,created LIMIT 1""",
                             (self.mode, timestamp)).fetchone()
            if not job:
                return False
            starting = job["status"] == "queued"
            db.execute("UPDATE lead_import_jobs SET status=?,next_check=? WHERE id=?",
                       ("starting" if starting else "running", timestamp + 60, job["id"]))

        request = json.loads(job["request_json"])
        try:
            if starting:
                provider_job = self.service.provider.start_import(request)
                with self.desk.db(True) as db:
                    db.execute("""UPDATE lead_import_jobs SET provider_json=?,status='running',next_check=?,updated=?
                                  WHERE id=?""", (json.dumps(provider_job), timestamp, timestamp, job["id"]))
            else:
                provider_job = json.loads(job["provider_json"])
                status = self.service.provider.get_import_status({**provider_job, "checked": job["checked"]}, request)
                self.advance(job, request, provider_job, status)
        except ProviderError as error:
            with self.desk.db(True) as db:
                if error.retry_after is not None:
                    db.execute("UPDATE lead_import_jobs SET status=?,next_check=? WHERE id=?",
                               (job["status"], int(time.time()) + max(1, error.retry_after), job["id"]))
                else:
                    ambiguous = self.mode == "instantly" and starting and error.status >= 500 and error.status != 503
                    self.finish(db, job, job["charged_units"], "review" if ambiguous else "failed",
                                "Check the provider before retrying this import." if ambiguous else str(error))
        except Exception:
            if starting and self.mode == "instantly":
                with self.desk.db(True) as db:
                    self.finish(db, job, 0, "review", "Check the provider before retrying this import.")
            elif self.mode == "mock":
                with self.desk.db(True) as db:
                    self.finish(db, job, job["charged_units"], "failed", "The import could not be completed.")
                raise
            else:
                # Poll and CRM writes are repeatable after a transient failure.
                raise
        return True

    def advance(self, job, request, provider_job, status):
        timestamp = int(time.time())
        with self.desk.db(True) as db:
            if status["status"] == "failed":
                self.finish(db, job, job["charged_units"], "failed", status["error"])
                return
            if status["status"] == "running":
                progress = max(0, min(99, int(status.get("progress") or 0)))
                db.execute("UPDATE lead_import_jobs SET progress=?,next_check=?,updated=? WHERE id=?",
                           (progress, timestamp + 5, timestamp, job["id"]))
                return
            list_id, draft_id = self.destination(db, job, request)
            saved, checked, charged = job["saved"], job["checked"], job["charged_units"]
            previous_saved, previous_charged = saved, charged
            page = status["rows"][:request["count"] - checked]
            for row in page:
                checked += 1
                prospect, units = self.save_row(db, list_id, request, row)
                if prospect:
                    saved += 1
                if units:
                    charged += units
                    add_entry(db, "charge", units, 0, job["id"])
            add_metric(db, self.mode, "checked", len(page))
            add_metric(db, self.mode, "saved", saved - previous_saved)
            add_metric(db, self.mode, "charged_units", charged - previous_charged)
            if request["email"]:
                add_metric(db, self.mode, "email_checked", len(page))
                add_metric(db, self.mode, "email_hits", sum(bool(row.get("email")) for row in page))
            cursor = status.get("cursor")
            if cursor and cursor == provider_job.get("cursor"):
                raise ProviderError(502, "The provider returned the same page twice.")
            progress = min(99, int(100 * checked / request["count"]))
            db.execute("""UPDATE lead_import_jobs SET list_id=?,draft_id=?,saved=?,checked=?,charged_units=?,
                          provider_json=?,progress=?,next_check=?,updated=? WHERE id=?""",
                       (list_id, draft_id, saved, checked, charged, json.dumps({**provider_job, "cursor": cursor}),
                        progress, timestamp, timestamp, job["id"]))
            if not cursor or checked >= request["count"]:
                self.finish(db, job, charged, "complete")

    def destination(self, db, job, request):
        if job["list_id"]:
            return job["list_id"], job["draft_id"]
        list_id = request["list_id"]
        if not list_id:
            list_name = request["name"]
            db.execute("INSERT OR IGNORE INTO lists(name) VALUES (?)", (list_name,))
            list_id = db.execute("SELECT id FROM lists WHERE name=?", (list_name,)).fetchone()[0]
        draft_id = None
        if request["destination"] == "campaign":
            payload = {"name": request["name"], "channel": "email", "list_id": list_id}
            draft_id = db.execute("INSERT INTO campaign_drafts(request_id,payload,updated) VALUES (?,?,?)",
                                  ("leadfinder-" + job["id"], json.dumps(payload), int(time.time()))).lastrowid
        return list_id, draft_id

    def save_row(self, db, list_id, request, row):
        provider_id = str(row.get("id") or "")[:150]
        email = valid_address("email", row.get("email")) if isinstance(row.get("email"), str) else ""
        if self.mode == "mock" and email and not email.endswith(".example"):
            raise ValueError("Unexpected email domain in the demo catalog.")
        if not provider_id or (request["email"] and not email):
            return None, 0
        supplied_email = email
        email = email if request["email"] else ""
        linkedin = linkedin_key(row.get("linkedIn"))
        company_domain = website_host(row.get("domain"))
        if is_suppressed(db, supplied_email, linkedin, f"{self.mode}:{provider_id}", company_domain):
            return None, 0
        channels = db.execute("""SELECT c.id, c.suppressed, pc.prospect_id FROM contacts c
                        LEFT JOIN prospect_channels pc ON c.id=pc.contact_id
                        WHERE c.channel='email' AND c.address=?""", (email,)).fetchone() if email else None
        if channels and channels["suppressed"]:
            return None, 0
        match = db.execute("SELECT prospect_id,provider_results FROM leadfinder_owned WHERE mode=? AND provider_id=?",
                           (self.mode, provider_id)).fetchone()
        known = match
        if not match and linkedin:
            match = db.execute(f"""SELECT prospect_id FROM prospect_profiles WHERE linkedin != ''
                AND {LINKEDIN_SQL}=?
                LIMIT 1""", (linkedin,)).fetchone()
        prospect = match["prospect_id"] if match else channels["prospect_id"] if channels else None
        if channels and channels["prospect_id"] and prospect != channels["prospect_id"]:
            return None, 0
        if prospect and db.execute("""SELECT 1 FROM prospect_channels pc JOIN contacts c ON c.id=pc.contact_id
                                      WHERE pc.prospect_id=? AND c.channel='email' AND c.suppressed=1 LIMIT 1""",
                                   (prospect,)).fetchone():
            return None, 0
        contact_name = clean_text(row.get("fullName"), 200)
        company = clean_text(row.get("companyName"), 200)
        if not prospect:
            prospect = db.execute("INSERT INTO prospects(name,company,created) VALUES (?,?,?)",
                                  (contact_name, company, int(time.time()))).lastrowid
            db.execute("INSERT INTO leadfinder_created_prospects VALUES(?)", (prospect,))
        location = clean_text(row.get("location"), 200)
        place = locate_record(location=location)
        profile = row.get("profile") or {}
        db.execute("""INSERT OR IGNORE INTO prospect_profiles
            (prospect_id,location,city,region,country,title,linkedin,headcount,niche,source,email_verification,website)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (prospect, location, place["city"], place["region"], place["country"],
             clean_text(row.get("jobTitle"), 150), "https://" + linkedin if linkedin else "",
             clean_text(profile.get("headcount"), 100), clean_text(profile.get("industry"), 100),
             "People Search demo" if self.mode == "mock" else "People Search",
             "verified" if email and row.get("verified") else "", "https://" + company_domain if company_domain else ""))
        db.execute("INSERT OR IGNORE INTO prospect_lists VALUES (?,?)", (prospect, list_id))
        if email:
            inserted = db.execute("""INSERT OR IGNORE INTO contacts(channel,address,name,opted_in,consent_source,consent_at)
                          VALUES ('email',?,?,0,'','')""", (email, contact_name))
            contact = db.execute("SELECT id FROM contacts WHERE channel='email' AND address=?", (email,)).fetchone()[0]
            if inserted.rowcount:
                db.execute("INSERT INTO leadfinder_created_contacts VALUES(?)", (contact,))
            db.execute("INSERT OR IGNORE INTO prospect_channels VALUES (?,?)", (contact, prospect))
            db.execute("INSERT OR IGNORE INTO list_members VALUES (?,?)", (list_id, contact))
        trail = row.get("trail", [])
        db.execute("""INSERT INTO leadfinder_owned(mode,provider_id,prospect_id,provider_results) VALUES (?,?,?,?)
                      ON CONFLICT(mode,provider_id) DO UPDATE SET provider_results=excluded.provider_results
                      WHERE excluded.provider_results!='[]' AND leadfinder_owned.provider_results='[]'""",
                   (self.mode, provider_id, prospect, json.dumps(trail)))
        cost = 0
        if self.mode == "mock":
            if email and not channels and (not known or json.loads(known["provider_results"]) == []):
                cost += row.get("email_cost", 0)
        if request["profile"]:
            details = {label: clean_text(profile.get(key), limit) for key, label, limit in (
                ("headcount", "Employees", 100), ("industry", "Industry", 100),
                ("department", "Department", 100), ("description", "Company description", 600),
                ("contactDescription", "Contact description", 600))}
            details = {label: value for label, value in details.items() if value}
            if details:
                inserted = db.execute("""INSERT OR IGNORE INTO leadfinder_profile_details VALUES(?,?,?)""",
                                      (self.mode, provider_id, json.dumps(details)))
                if self.mode == "mock" and inserted.rowcount:
                    cost += PROFILE_PRICE
        if request["profile"] and profile:
            db.execute("""UPDATE prospect_profiles SET headcount=coalesce(nullif(headcount,''),?),
                          niche=coalesce(nullif(niche,''),?) WHERE prospect_id=?
                          AND source IN ('People Search','People Search demo')""",
                       (clean_text(profile.get("headcount"), 100), clean_text(profile.get("industry"), 100), prospect))
        if ai := request.get("ai"):
            key = "ai:" + ai["name"].casefold()
            existing = db.execute("""SELECT 1 FROM leadfinder_enrich_results
                                     WHERE list_id=? AND prospect_id=? AND column_key=?""",
                                  (list_id, prospect, key)).fetchone()
            if self.mode == "mock" and (ai["overwrite"] or not existing):
                value = canned_column(ai, {"first_name": contact_name.split(" ")[0], "full_name": contact_name,
                                           "company_name": company, "title": row.get("jobTitle"), "location": location})
                cost += ai["cost"]
            elif self.mode == "instantly":
                value = profile.get(ai["name"])
            else:
                value = None
            if value is not None:
                db.execute("""INSERT INTO leadfinder_enrich_results(list_id,prospect_id,column_key,value) VALUES(?,?,?,?)
                              ON CONFLICT(list_id,prospect_id,column_key) DO UPDATE SET value=excluded.value""",
                           (list_id, prospect, key, json.dumps({"label": ai["name"], "value": clean_text(value, 2000),
                                                              "mode": self.mode})))
        return prospect, cost

    def finish(self, db, job, charged, status, error=""):
        settle(db, job, charged, record_charge=False)
        audit(db, "import." + status, job["id"])
        db.execute("UPDATE lead_import_jobs SET status=?, progress=?, error=?, updated=? WHERE id=?",
                   (status, 100 if status == "complete" else job["progress"], error, int(time.time()), job["id"]))

    @staticmethod
    def serialize(row):
        return {key: row[key] for key in ("id", "mode", "status", "list_id", "draft_id", "progress", "saved",
                                          "checked", "error", "created", "updated")} | {
            "name": json.loads(row["request_json"]).get("name", "People search"),
            "reserved": units_as_credits(row["reserved_units"]),
            "charged": units_as_credits(row["charged_units"]),
        }


def settle(db, job, charged_units, record_charge=True):
    reserved = job["reserved_units"]
    if not 0 <= charged_units <= reserved:
        raise ValueError("Import costs exceeded the reserved credit amount.")
    if charged_units and record_charge:
        add_entry(db, "charge", charged_units, 0, job["id"])
    if charged_units < reserved:
        unused = reserved - charged_units
        add_entry(db, "release", unused, unused, job["id"])



def clean_text(value, limit):
    return " ".join(str(value or "").split())[:limit]


def linkedin_key(value):
    value = clean_text(value, 400).lower()
    try:
        url = urlsplit(value if "://" in value else "https://" + value)
    except ValueError:
        return ""
    if url.hostname not in {"www.linkedin.com", "linkedin.com"} or not re.fullmatch(r"/in/[a-z0-9_.%-]+/?", url.path):
        return ""
    return "linkedin.com" + url.path.rstrip("/")



def website_host(value):
    if not isinstance(value, str):
        return ""
    try:
        return urlsplit(value if "://" in value else "https://" + value).hostname or ""
    except ValueError:
        return ""
