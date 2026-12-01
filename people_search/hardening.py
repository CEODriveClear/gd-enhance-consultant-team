"""Shared-workspace throttling, event recording, and import privacy controls."""
import hashlib
import math
import threading
import time
from collections import defaultdict, deque

from lead_finder import valid_address

from .filters import domain, integer
from .providers import ProviderError


LINKEDIN_SQL = "lower(rtrim(replace(replace(replace(linkedin,'https://',''),'http://',''),'www.',''),'/'))"


class RateLimit:
    """Bounded rolling minute counters for the CRM's single shared workspace."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.buckets = defaultdict(deque)

    def check(self, action, maximum):
        timestamp = self.clock()
        with self.lock:
            arrivals = self.buckets[action]
            while arrivals and timestamp - arrivals[0] >= 60:
                arrivals.popleft()
            if len(arrivals) >= maximum:
                raise ProviderError(429, "This workspace is making too many requests. Try again shortly.",
                                    max(1, math.ceil(60 - (timestamp - arrivals[0]))))
            arrivals.append(timestamp)


def audit(db, event, subject=""):
    db.execute("INSERT INTO leadfinder_audit(event,subject,created) VALUES (?,?,?)",
               (event, str(subject)[:100], int(time.time())))


def add_metric(db, mode, key, amount=1):
    if amount:
        db.execute("""INSERT INTO leadfinder_metrics(mode,metric,value) VALUES (?,?,?)
                      ON CONFLICT(mode,metric) DO UPDATE SET value=value+excluded.value""", (mode, key, amount))


def digest(value):
    return hashlib.sha256(value.lower().encode()).hexdigest()


def suppression_keys(email, linkedin, provider_key, company_domain):
    addresses = [key for key in (email, linkedin, provider_key) if key]
    domains = {host for host in (email.partition("@")[2], company_domain) if host}
    for host in domains:
        labels = host.split(".")
        addresses.extend("domain:" + ".".join(labels[i:]) for i in range(len(labels) - 1))
    return [digest(key) for key in addresses]


def is_suppressed(db, email, linkedin="", provider_key="", company_domain=""):
    keys = suppression_keys(email, linkedin, provider_key, company_domain)
    if not keys:
        return False
    placeholders = ",".join("?" for _ in keys)
    return db.execute(f"SELECT 1 FROM leadfinder_suppression WHERE digest IN ({placeholders}) LIMIT 1", keys).fetchone() is not None


def suppress_key(db, key, reason):
    db.execute("INSERT OR IGNORE INTO leadfinder_suppression(digest,reason,created) VALUES (?,?,?)",
               (digest(key), reason, int(time.time())))


class Privacy:
    def __init__(self, desk):
        self.desk = desk

    def suppress(self, data):
        value = data.get("value")
        if not isinstance(value, str) or len(value) > 254:
            raise ValueError("Enter an email address or company domain.")
        email = valid_address("email", value) if "@" in value else None
        if "@" in value and not email:
            raise ValueError("Enter a valid email address.")
        key = email or ("domain:" + domain(value))
        with self.desk.db(True) as db:
            suppress_key(db, key, "manual")
            audit(db, "suppression.added")
        return {"suppressed": True}

    def delete(self, data):
        prospect_id = integer(data.get("prospect_id"), 1, 10**15)
        if data.get("confirm") is not True:
            raise ValueError("Confirm the profile deletion.")
        with self.desk.db(True) as db:
            original = db.execute(f"""SELECT p.id,p.name,{LINKEDIN_SQL} AS linkedin
                                      FROM prospects p LEFT JOIN prospect_profiles pp ON pp.prospect_id=p.id
                                      WHERE p.id=?""", (prospect_id,)).fetchone()
            owned = db.execute("SELECT mode,provider_id FROM leadfinder_owned WHERE prospect_id=?", (prospect_id,)).fetchall()
            has_results = db.execute("SELECT 1 FROM leadfinder_enrich_results WHERE prospect_id=? LIMIT 1",
                                     (prospect_id,)).fetchone()
            if not original or not (owned or has_results):
                raise ProviderError(404, "This profile has no People Search records to remove.")
            contacts = db.execute("""SELECT c.id,c.address,c.channel, c.opted_in,
                    EXISTS(SELECT 1 FROM leadfinder_created_contacts WHERE contact_id=c.id) AS created_here,
                    EXISTS(SELECT 1 FROM messages WHERE contact_id=c.id)
                      OR EXISTS(SELECT 1 FROM slots WHERE contact_id=c.id)
                      OR EXISTS(SELECT 1 FROM links WHERE contact_id=c.id) AS has_activity
                    FROM prospect_channels pc JOIN contacts c ON c.id=pc.contact_id WHERE pc.prospect_id=?""",
                                  (prospect_id,)).fetchall()
            for row in owned:
                suppress_key(db, f"{row['mode']}:{row['provider_id']}", "deletion")
            if original["linkedin"]:
                suppress_key(db, original["linkedin"], "deletion")
            for contact in contacts:
                if contact["channel"] == "email":
                    suppress_key(db, contact["address"], "deletion")
            self.clear_searches(db, original, contacts)
            db.execute("DELETE FROM leadfinder_enrich_pending WHERE prospect_id=?", (prospect_id,))
            db.execute("DELETE FROM leadfinder_enrich_results WHERE prospect_id=?", (prospect_id,))
            db.execute("DELETE FROM leadfinder_owned WHERE prospect_id=?", (prospect_id,))
            created_here = db.execute("SELECT 1 FROM leadfinder_created_prospects WHERE prospect_id=?",
                                      (prospect_id,)).fetchone()
            has_activity = db.execute("""SELECT 1 FROM prospect_events WHERE prospect_id=?
                         UNION ALL SELECT 1 FROM prospect_business_keys WHERE prospect_id=? LIMIT 1""",
                                      (prospect_id, prospect_id)).fetchone()
            removable = (bool(created_here) and not has_activity and
                         all(c["created_here"] and not c["has_activity"] and not c["opted_in"] for c in contacts))
            if removable:
                for contact in contacts:
                    db.execute("DELETE FROM list_members WHERE contact_id=?", (contact["id"],))
                    db.execute("DELETE FROM prospect_channels WHERE contact_id=?", (contact["id"],))
                    db.execute("DELETE FROM contacts WHERE id=?", (contact["id"],))
                db.execute("DELETE FROM prospect_lists WHERE prospect_id=?", (prospect_id,))
                db.execute("DELETE FROM prospect_profiles WHERE prospect_id=?", (prospect_id,))
                db.execute("DELETE FROM prospects WHERE id=?", (prospect_id,))
            audit(db, "privacy.deleted" if removable else "privacy.finder-data-deleted")
        return {"deleted": True, "crm_profile_removed": removable}

    @staticmethod
    def clear_searches(db, original, contacts):
        identifiers = {original["name"].casefold(), original["linkedin"] or "",
                       *(contact["address"].casefold() for contact in contacts)}
        identifiers.discard("")
        if not identifiers:
            return
        for table in ("leadfinder_saved_searches", "leadfinder_recent_searches"):
            for row in db.execute(f"SELECT rowid AS record_id,state FROM {table}").fetchall():
                if any(identifier in row["state"].casefold() for identifier in identifiers):
                    db.execute(f"DELETE FROM {table} WHERE rowid=?", (row["record_id"],))
