"""Persistent discovery and enrichment jobs. This module never queues outreach."""

import csv
import io
import json

from desk import Invalid, address_for, field, now, number
from discovery import site_host
from geography import locate_record
from lead_catalog import normalize
from lead_sources import DEPARTMENTS, SIZES, LeadSources, ProviderIssue

RUN_LIMIT = 1000
ACTIVE = ("queued", "running")


def selected(data):
    ids = data.get("ids")
    if not isinstance(ids, list) or not ids or len(ids) > RUN_LIMIT:
        raise Invalid("Select at least one business.")
    return list(dict.fromkeys(number({"id": item}, "id") for item in ids))


def valid_address(channel, value):
    try:
        return address_for(channel, value) if value else ""
    except Invalid:
        return ""


def keys(business):
    provider = business["provider_id"]
    if business["website"] and business["location"]:
        domain = site_host(business["website"])
        return (provider, f"site:{domain}:{normalize(business['location'])}")
    return (provider,)


def safe_cell(value):
    value = str(value or "")
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


class LeadFinder:
    def __init__(self, desk, sources=None):
        self.desk = desk
        self.source = sources or LeadSources(
            live=desk.s.live, catalog=desk.s.lead_places_file, hunter_key=desk.s.hunter_key,
        )

    def configuration(self):
        with self.desk.db() as db:
            runs = db.execute("SELECT id,request,status FROM lead_runs ORDER BY id DESC LIMIT 30").fetchall()
        return {
            **self.source.available(), "sizes": SIZES, "departments": DEPARTMENTS,
            "runs": [{"id": row["id"], "status": row["status"], **json.loads(row["request"])} for row in runs],
        }

    def start(self, data):
        flags = self.source.available()
        filters = {
            "source": field(data, "source", 10),
            "niche": field(data, "niche", 100),
            "location": field(data, "location", 120),
            "keywords": field(data, "keywords", 100, False),
            "size": field(data, "size", 12, False),
            "radius": number(data, "radius", 0, 100),
        }
        if filters["source"] not in ("local", "hunter"):
            raise Invalid("Choose a directory.")
        if not flags[filters["source"]]:
            raise Invalid("Set HUNTER_API_KEY for headquarters search or load an Overture catalog for local businesses.")
        if filters["source"] == "hunter" and filters["radius"]:
            raise Invalid("Select the local directory to use a radius.")
        if filters["size"] and (filters["source"] != "hunter" or filters["size"] not in SIZES):
            raise Invalid("Choose a supported company size for Hunter.")
        with self.desk.db(True) as db:
            stamp = now()
            row = db.execute("INSERT INTO lead_runs(request,status,created,updated) VALUES (?,'queued',?,?)",
                             (json.dumps(filters), stamp, stamp))
            return {"id": row.lastrowid}

    def load_run(self, db, run_id):
        run = db.execute("SELECT * FROM lead_runs WHERE id=?", (run_id,)).fetchone()
        if run is None:
            raise Invalid("This search was not found.")
        return run

    def rows(self, db, run_id, ids=None):
        sql = """SELECT r.*,q.status AS enrichment,q.detail AS enrichment_detail FROM lead_results r
            LEFT JOIN lead_enrichments q ON q.result_id=r.id WHERE r.run_id=?"""
        params = [run_id]
        if ids is not None:
            sql += " AND r.id IN (" + ",".join("?" for _ in ids) + ")"
            params.extend(ids)
        return db.execute(sql + " ORDER BY r.id", params).fetchall()

    @staticmethod
    def matches(db, item):
        args = keys(item)
        marks = ",".join("?" for _ in args)
        ids = {r[0] for r in db.execute(f"SELECT prospect_id FROM prospect_business_keys WHERE identity IN ({marks})", args)}
        for channel, value in (("email", item["email"] if item["email_status"] != "invalid" else ""),
                               ("sms", valid_address("sms", item["phone"]))):
            if value:
                ids.update(r[0] for r in db.execute("""
                    SELECT pc.prospect_id FROM contacts c JOIN prospect_channels pc ON pc.contact_id=c.id
                    WHERE c.channel=? AND c.address=?
                    """, (channel, value)))
        return ids

    @staticmethod
    def as_item(row):
        item = json.loads(row["business"])
        return {**item, **{key: row[key] for key in (
            "id", "email", "email_status", "email_source", "email_source_url", "enrichment", "enrichment_detail",
        )}}

    def report(self, run_id):
        with self.desk.db() as db:
            db.execute("BEGIN")
            run = self.load_run(db, run_id)
            items = [self.as_item(row) for row in self.rows(db, run_id)]
            known_identities = set()
            known_emails = set()
            known_phones = set()
            all_keys = list({k for item in items for k in keys(item)})
            all_emails = list({item["email"] for item in items if item["email"] and item["email_status"] != "invalid"})
            all_phones = list({phone for item in items if (phone := valid_address("sms", item["phone"]))})
            for start in range(0, len(all_keys), 500):
                batch = all_keys[start:start + 500]
                marks = ",".join("?" for _ in batch)
                known_identities.update(r[0] for r in db.execute(
                    f"SELECT identity FROM prospect_business_keys WHERE identity IN ({marks})", batch
                ))
            for start in range(0, len(all_emails), 500):
                batch = all_emails[start:start + 500]
                marks = ",".join("?" for _ in batch)
                known_emails.update(r[0] for r in db.execute(
                    f"""SELECT c.address FROM contacts c JOIN prospect_channels pc ON pc.contact_id=c.id
                        WHERE c.channel='email' AND c.address IN ({marks})""", batch
                ))
            for start in range(0, len(all_phones), 500):
                batch = all_phones[start:start + 500]
                marks = ",".join("?" for _ in batch)
                known_phones.update(r[0] for r in db.execute(
                    f"""SELECT c.address FROM contacts c JOIN prospect_channels pc ON pc.contact_id=c.id
                        WHERE c.channel='sms' AND c.address IN ({marks})""", batch
                ))
            for item in items:
                phone = valid_address("sms", item["phone"])
                email = item["email"] if item["email_status"] != "invalid" else ""
                item["known"] = (
                    any(k in known_identities for k in keys(item))
                    or (bool(email) and email in known_emails)
                    or (bool(phone) and phone in known_phones)
                )
            return {
                "id": run_id, "request": json.loads(run["request"]), "status": run["status"], "partial": bool(run["partial"]),
                "detail": run["detail"], "checked": run["cursor"], "results": items,
            }

    def enrichment_options(self, data):
        use_hunter = data.get("use_hunter") is True
        verify = data.get("verify") is True
        department = field(data, "department", 25, False)
        if department and (not use_hunter or department not in DEPARTMENTS):
            raise Invalid("Choose a valid Hunter department.")
        if (use_hunter or verify) and not self.source.available()["hunter"]:
            raise Invalid("Set HUNTER_API_KEY to enable paid lookup or verification.")
        return use_hunter, verify, department

    def enrich(self, data, quote_only=False):
        run_id = number(data, "run_id")
        ids = selected(data)
        use_hunter, verify, department = self.enrichment_options(data)
        with self.desk.db(not quote_only) as db:
            self.load_run(db, run_id)
            items = [self.as_item(row) for row in self.rows(db, run_id, ids)]
            if len(items) != len(ids):
                raise Invalid("Select businesses from the current search.")
            estimate = {
                "searches": sum(bool(item["website"] and (department or not item["email"])) for item in items) if use_hunter else 0,
                "verifications": sum(bool(item["website"] or item["email"]) for item in items) if verify else 0,
            }
            if quote_only:
                return estimate
            if any(estimate.values()) and data.get("confirm_credits") is not True:
                raise Invalid("Review the Hunter credit estimate before starting enrichment.")
            if any(estimate.values()) and (estimate["searches"] > number(data, "max_searches", 0, RUN_LIMIT)
                                           or estimate["verifications"] > number(data, "max_verifications", 0, RUN_LIMIT)):
                raise Invalid("The selection changed. Request a new Hunter credit estimate.")
            for item in items:
                previous = db.execute("SELECT * FROM lead_enrichments WHERE result_id=?", (item["id"],)).fetchone()
                if previous and previous["status"] in ACTIVE:
                    continue
                same = previous and (previous["use_hunter"], previous["verify"], previous["department"]) == (use_hunter, verify, department)
                if same and previous["status"] == "done":
                    continue
                phase = previous["phase"] if same else "website"
                db.execute("""
                    INSERT INTO lead_enrichments(result_id,status,phase,use_hunter,verify,department,updated)
                    VALUES (?,'queued',?,?,?,?,?)
                    ON CONFLICT(result_id) DO UPDATE SET status='queued',phase=excluded.phase,use_hunter=excluded.use_hunter,
                       verify=excluded.verify,department=excluded.department,detail='',updated=excluded.updated
                    """, (item["id"], phase, use_hunter, verify, department, now()))
            return estimate

    def cancel(self, data):
        run_id = number(data, "run_id")
        with self.desk.db(True) as db:
            self.load_run(db, run_id)
            db.execute("""UPDATE lead_runs SET status='cancelled', detail='Search paused. Resume to continue.', updated=?
                          WHERE id=? AND status IN ('queued','running')""", (now(), run_id))
            db.execute("""
                UPDATE lead_enrichments SET status=CASE WHEN status='running' AND phase!='website' THEN 'review' ELSE 'cancelled' END,
                  detail=CASE WHEN status='running' AND phase!='website' THEN 'Request in flight. Review credits before retrying.' ELSE 'Enrichment paused.' END,
                  updated=? WHERE status IN ('queued','running') AND result_id IN (SELECT id FROM lead_results WHERE run_id=?)
                """, (now(), run_id))
        return {"id": run_id}

    def resume(self, data):
        run_id = number(data, "run_id")
        with self.desk.db(True) as db:
            self.load_run(db, run_id)
            db.execute("""UPDATE lead_runs SET status='queued',detail='',updated=?
                          WHERE id=? AND status IN ('failed','cancelled')""", (now(), run_id))
        return {"id": run_id}

    def recover(self):
        with self.desk.db(True) as db:
            db.execute("UPDATE lead_runs SET status='queued' WHERE status='running'")
            db.execute("""
                UPDATE lead_enrichments SET status=CASE WHEN phase='website' THEN 'queued' ELSE 'review' END,
                detail=CASE WHEN phase='website' THEN '' ELSE 'Last request was interrupted. Review credits before retrying.' END
                WHERE status='running'
                """)

    def step(self):
        with self.desk.db() as db:
            has_work = (
                db.execute("SELECT 1 FROM lead_runs WHERE status='queued' LIMIT 1").fetchone()
                or db.execute("SELECT 1 FROM lead_enrichments WHERE status='queued' LIMIT 1").fetchone()
            )
            if not has_work:
                return False
        with self.desk.db(True) as db:
            run = db.execute("SELECT * FROM lead_runs WHERE status='queued' ORDER BY id LIMIT 1").fetchone()
            if run:
                db.execute("UPDATE lead_runs SET status='running',updated=? WHERE id=?", (now(), run["id"]))
            else:
                job = db.execute("""SELECT e.*,r.business,r.email,r.email_status,r.email_source,r.email_source_url
                    FROM lead_enrichments e JOIN lead_results r ON r.id=e.result_id
                    WHERE e.status='queued' ORDER BY e.updated,e.result_id LIMIT 1""").fetchone()
                if job:
                    db.execute("UPDATE lead_enrichments SET status='running',updated=? WHERE result_id=?", (now(), job["result_id"]))
        if run:
            self.discover_page(run)
            return True
        if job:
            self.enrich_step(job)
            return True
        return False

    def discover_page(self, run):
        try:
            incoming, more, partial, detail = self.source.discover(json.loads(run["request"]), run["cursor"])
        except (ProviderIssue, KeyError, TypeError, ValueError) as error:
            detail = str(error) if isinstance(error, ProviderIssue) else "The directory returned an unreadable result."
            with self.desk.db(True) as db:
                db.execute("""UPDATE lead_runs SET status='failed',detail=?,updated=? WHERE id=? AND status='running'""",
                           (detail, now(), run["id"]))
            return
        cursor = run["cursor"] + len(incoming)
        capped = more and cursor >= RUN_LIMIT
        with self.desk.db(True) as db:
            row = self.load_run(db, run["id"])
            if row["status"] != "running":
                return
            for business in incoming[:max(0, RUN_LIMIT - run["cursor"])]:
                email = valid_address("email", business.pop("email", ""))
                status = business.pop("email_status", "unavailable") if email else "unavailable"
                source, url = business.pop("email_source", ""), business.pop("email_source_url", "")
                db.execute("""INSERT OR IGNORE INTO lead_results(
                    run_id,provider_id,identity,business,email,email_status,email_source,email_source_url
                    ) VALUES (?,?,?,?,?,?,?,?)""",
                    (run["id"], business["provider_id"], keys(business)[-1], json.dumps(business), email, status, source, url),
                )
            if capped:
                detail += f" Stopped at {RUN_LIMIT:,} records. Narrow the search for more matches."
            db.execute("UPDATE lead_runs SET status=?,cursor=?,partial=?,detail=?,updated=? WHERE id=?",
                       ("queued" if more and not capped else "complete", cursor, int(bool(row["partial"] or partial or capped)),
                        detail, now(), run["id"]))

    def enrich_step(self, job):
        business = json.loads(job["business"])
        data = {key: job[key] for key in ("email", "email_status", "email_source", "email_source_url")}
        phase = job["phase"]
        following = ""
        status, detail = "done", ""
        try:
            if phase == "website":
                if not data["email"] and not job["department"]:
                    data.update(self.source.published_email(business))
                if job["use_hunter"] and business["website"] and (job["department"] or not data["email"]):
                    following = "hunter"
                elif job["verify"] and data["email"]:
                    following = "verify"
            elif phase == "hunter":
                data.update(self.source.domain_email(business, job["department"]))
                if job["verify"] and data["email"]:
                    following = "verify"
            elif phase == "verify":
                data["email_status"] = self.source.verify_email(data["email"], bool(data["email_source_url"]))
        except (ProviderIssue, KeyError, TypeError, ValueError) as error:
            status = "failed"
            detail = str(error) if isinstance(error, ProviderIssue) else "The enrichment provider returned an unreadable result."
        email = valid_address("email", data["email"])
        with self.desk.db(True) as db:
            updated = db.execute("""UPDATE lead_enrichments SET status=?,phase=?,detail=?,updated=?
                WHERE result_id=? AND status='running'""",
                ("queued" if following else status, following or phase, detail, now(), job["result_id"]),
            )
            if updated.rowcount:
                db.execute("""UPDATE lead_results SET email=?,email_status=?,email_source=?,email_source_url=? WHERE id=?""",
                    (email, data["email_status"] if email else "unavailable", data["email_source"], data["email_source_url"], job["result_id"]),
                )

    def save(self, data):
        run_id = number(data, "run_id")
        ids = selected(data)
        list_id = number(data, "list_id", 0)
        with self.desk.db(True) as db:
            self.load_run(db, run_id)
            items = [self.as_item(row) for row in self.rows(db, run_id, ids)]
            if len(items) != len(ids):
                raise Invalid("Select businesses from the current search.")
            if list_id:
                if db.execute("SELECT 1 FROM lists WHERE id=?", (list_id,)).fetchone() is None:
                    raise Invalid("Choose a valid customer list.")
            else:
                name = field(data, "list_name", 100)
                db.execute("INSERT OR IGNORE INTO lists(name) VALUES (?)", (name,))
                list_id = db.execute("SELECT id FROM lists WHERE name=?", (name,)).fetchone()[0]
            created = existing = conflicts = 0
            for item in items:
                matches = self.matches(db, item)
                if len(matches) > 1:
                    conflicts += 1
                    continue
                if matches:
                    prospect = next(iter(matches))
                    db.execute("UPDATE prospects SET company=? WHERE id=? AND trim(company)=''", (item["name"], prospect))
                    existing += 1
                else:
                    prospect = db.execute("INSERT INTO prospects(company,created) VALUES (?,?)",
                                          (item["name"], now())).lastrowid
                    created += 1
                db.executemany("INSERT OR IGNORE INTO prospect_business_keys VALUES (?,?)",
                               [(key, prospect) for key in keys(item)])
                db.execute("INSERT OR IGNORE INTO prospect_lists VALUES (?,?)", (prospect, list_id))
                place = locate_record(location=item["location"] or "")
                db.execute(
                    """INSERT OR IGNORE INTO prospect_profiles(prospect_id,niche,location,city,region,country)
                       VALUES (?,?,?,?,?,?)""",
                    (prospect, item["category"], item["location"], place["city"], place["region"], place["country"]),
                )
                for channel, value in (("email", item["email"] if item["email_status"] != "invalid" else ""),
                                       ("sms", valid_address("sms", item["phone"]))):
                    if not value:
                        continue
                    db.execute("""INSERT OR IGNORE INTO contacts(channel,address,name,opted_in,consent_source,consent_at)
                                  VALUES (?,?,?,0,'','')""", (channel, value, item["name"]))
                    contact = db.execute("SELECT id FROM contacts WHERE channel=? AND address=?", (channel, value)).fetchone()[0]
                    db.execute("INSERT OR IGNORE INTO prospect_channels VALUES (?,?)", (contact, prospect))
                    db.execute("INSERT OR IGNORE INTO list_members VALUES (?,?)", (list_id, contact))
            return {"list_id": list_id, "created": created, "existing": existing, "conflicts": conflicts}

    def export(self, run_id):
        columns = ("name", "category", "location", "location_type", "website", "phone", "source", "source_url",
                   "attribution", "license", "license_url", "email", "email_status", "email_source", "email_source_url")
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer)
        writer.writerow(columns)
        with self.desk.db() as db:
            self.load_run(db, run_id)
            for row in self.rows(db, run_id):
                item = self.as_item(row)
                writer.writerow(safe_cell(item.get(column)) for column in columns)
        return buffer.getvalue()
