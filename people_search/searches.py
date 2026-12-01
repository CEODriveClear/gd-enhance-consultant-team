"""Saved filters and workspace-wide search history."""
import json
import re
import sqlite3
import time

from .hardening import add_metric, audit
from .filters import normalize_state, search_title
from .providers import ProviderError


PATH = "/api/leadfinder/saved-searches"
ID = re.compile(PATH + r"/([1-9][0-9]{0,14})")


def describe(row):
    return {"id": row["id"], "name": row["name"], "state": json.loads(row["state"]), "updated": row["updated"]}


def encode(state):
    return json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class Searches:
    def __init__(self, desk):
        self.desk = desk

    def record(self, state, mode):
        raw = encode(state)
        timestamp = int(time.time())
        with self.desk.db(True) as db:
            add_metric(db, mode, "searches")
            audit(db, "search.previewed")
            db.execute("""INSERT INTO leadfinder_recent_searches(state,updated) VALUES (?,?)
                ON CONFLICT(state) DO UPDATE SET updated=excluded.updated""", (raw, timestamp))
            db.execute("""DELETE FROM leadfinder_recent_searches WHERE state IN (
                SELECT state FROM leadfinder_recent_searches ORDER BY updated DESC,rowid DESC LIMIT -1 OFFSET 25)""")

    def recent(self):
        with self.desk.db() as db:
            return {"searches": [{"name": search_title(state), "state": state, "updated": row["updated"]}
                                 for row in db.execute(
                "SELECT state,updated FROM leadfinder_recent_searches ORDER BY updated DESC,rowid DESC")
                if (state := json.loads(row["state"])) is not None]}

    def saved(self, method, path, data):
        match = ID.fullmatch(path)
        search_id = int(match[1]) if match else None
        if not (match or path == PATH):
            raise ProviderError(404, "Saved search not found.")
        write = method in {"POST", "PATCH", "DELETE"}
        with self.desk.db(write) as db:
            row = db.execute("SELECT * FROM leadfinder_saved_searches WHERE id=?", (search_id,)).fetchone() if search_id else None
            if search_id and not row:
                raise ProviderError(404, "Saved search not found.")
            if method == "GET":
                if row:
                    return describe(row)
                return {"searches": [describe(row) for row in db.execute(
                    "SELECT * FROM leadfinder_saved_searches ORDER BY updated DESC,id DESC LIMIT 200")]}
            if method == "DELETE" and row:
                db.execute("DELETE FROM leadfinder_saved_searches WHERE id=?", (search_id,))
                audit(db, "search.deleted", search_id)
                return {"deleted": True}
            if not ((method == "POST" and not search_id) or (method == "PATCH" and row)):
                raise ProviderError(405, "Choose a saved-search action.")
            state = normalize_state(data["state"] if "state" in data else json.loads(row["state"]) if row else {})
            name = data.get("name", row["name"] if row else search_title(state))
            if not isinstance(name, str) or not 0 < len(name.strip()) <= 100:
                raise ValueError("Enter a saved search name between 1 and 100 characters.")
            name, timestamp = name.strip(), int(time.time())
            try:
                if row:
                    db.execute("UPDATE leadfinder_saved_searches SET name=?,state=?,updated=? WHERE id=?",
                               (name, encode(state), timestamp, search_id))
                else:
                    search_id = db.execute("INSERT INTO leadfinder_saved_searches(name,state,created,updated) VALUES(?,?,?,?)",
                                           (name, encode(state), timestamp, timestamp)).lastrowid
            except sqlite3.IntegrityError:
                raise ProviderError(409, "A saved search already uses that name.") from None
            audit(db, "search.updated" if row else "search.saved", search_id)
            return describe(db.execute("SELECT * FROM leadfinder_saved_searches WHERE id=?", (search_id,)).fetchone())
