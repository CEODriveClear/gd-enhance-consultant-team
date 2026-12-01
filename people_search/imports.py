"""Conversion pricing and persistent import operations.

Credit amounts are represented in quarter-credit units in SQLite.
"""
import json
import re
import time
import uuid

from .filters import integer, normalize_state, search_title, to_search_filters
from .providers import ProviderError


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
        return {"mode": "mock", "balance": units_as_credits(balance)}

    def prepare(self, data):
        state = normalize_state(data.get("state", {}))
        email, profile = data.get("email", True), data.get("profile", True)
        quote = pricing(data.get("count"), email, profile)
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
            if request["list_id"] and not db.execute("SELECT 1 FROM lists WHERE id=?",
                                                      (request["list_id"],)).fetchone():
                raise ValueError("Choose an existing customer list.")
            reserve = quote["reserve_units"] if self.mode == "mock" else 0
            job_id, timestamp = uuid.uuid4().hex, int(time.time())
            db.execute("""INSERT INTO lead_import_jobs(id,request_key,mode,request_json,status,reserved_units,created,updated)
                          VALUES(?,?,?,?,'queued',?,?,?)""",
                       (job_id, key, self.mode, json.dumps(request), reserve, timestamp, timestamp))
            if reserve:
                add_entry(db, "reserve", reserve, -reserve, job_id)
            return self.serialize(db.execute("SELECT * FROM lead_import_jobs WHERE id=?", (job_id,)).fetchone())

    @staticmethod
    def serialize(row):
        return {key: row[key] for key in ("id", "mode", "status", "list_id", "draft_id", "progress", "saved",
                                          "checked", "error", "created", "updated")} | {
            "reserved": units_as_credits(row["reserved_units"]),
            "charged": units_as_credits(row["charged_units"]),
        }


def settle(db, job, charged_units):
    reserved = job["reserved_units"]
    if not 0 <= charged_units <= reserved:
        raise ValueError("Import costs exceeded the reserved credit amount.")
    if charged_units:
        add_entry(db, "charge", charged_units, 0, job["id"])
    if charged_units < reserved:
        unused = reserved - charged_units
        add_entry(db, "release", unused, unused, job["id"])
