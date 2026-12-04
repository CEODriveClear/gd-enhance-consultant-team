"""Editable email-tracking settings, per-campaign overrides, hot-lead signal and nightly upkeep (T6).

Settings keep their environment defaults (``desk.Settings``); values saved here live in the
``tracking_config`` table and are applied over ``desk.s`` at start-up and on every save.
"""

import json
import re
import socket
import time
from urllib.parse import urlsplit

KEYS = ("track_opens", "track_clicks", "tracking_base_url", "track_personal_emails", "tracking_retention_days")
HOT_WINDOW_DAYS = 7
HOT_OPENS = 3
_HOST_RE = re.compile(r"(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


def _ensure(db):
    db.execute("CREATE TABLE IF NOT EXISTS tracking_config (id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL DEFAULT '{}')")


def _stored(db):
    _ensure(db)
    row = db.execute("SELECT data FROM tracking_config WHERE id=1").fetchone()
    try:
        data = json.loads(row["data"]) if row else {}
    except ValueError:
        data = {}
    return {k: v for k, v in data.items() if k in KEYS} if isinstance(data, dict) else {}


def defaults(desk):
    """Environment defaults, remembered the first time settings are read so 'reset' can restore them."""
    if not hasattr(desk, "_tracking_env_defaults"):
        desk._tracking_env_defaults = {k: getattr(desk.s, k) for k in KEYS}
    return desk._tracking_env_defaults


def apply(desk):
    """Overlay DB-saved values on ``desk.s``. Call once after the schema exists."""
    base = defaults(desk)
    with desk.db(True) as db:
        stored = _stored(db)
    for key in KEYS:
        setattr(desk.s, key, stored.get(key, base[key]))


def current(desk):
    base = defaults(desk)
    with desk.db() as db:
        try:
            stored = _stored(db)
        except Exception:
            stored = {}
    values = {key: getattr(desk.s, key) for key in KEYS}
    return {**values, "public_url": desk.s.base_url,
            "overridden": sorted(stored), "env_defaults": base}


def _clean(data, invalid, base_url):
    out = {}
    for key in ("track_opens", "track_clicks", "track_personal_emails"):
        if key in data:
            if not isinstance(data[key], bool):
                raise invalid("Tracking switches must be on or off.")
            out[key] = data[key]
    if "tracking_base_url" in data:
        url = data["tracking_base_url"]
        if not isinstance(url, str) or len(url) > 300:
            raise invalid("Enter a valid tracking domain.")
        url = url.strip().rstrip("/")
        if url:
            if "://" not in url:
                url = "https://" + url
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.query or parts.fragment \
                    or parts.path not in ("", "/") or not (_HOST_RE.fullmatch(parts.hostname.lower()) or parts.hostname in ("localhost", "127.0.0.1")):
                raise invalid("Enter a tracking domain like https://t.example.com.")
            url = f"{parts.scheme}://{parts.netloc}".lower()
        out["tracking_base_url"] = url or base_url
    if "tracking_retention_days" in data:
        days = data["tracking_retention_days"]
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 3650:
            raise invalid("Retention must be between 1 and 3650 days.")
        out["tracking_retention_days"] = days
    return out


def save(desk, data, invalid=ValueError):
    if not isinstance(data, dict):
        raise invalid("Send tracking settings as an object.")
    clean = _clean(data, invalid, desk.s.base_url.rstrip("/"))
    defaults(desk)
    with desk.db(True) as db:
        stored = _stored(db)
        stored.update(clean)
        db.execute("""INSERT INTO tracking_config(id,data) VALUES (1,?)
                      ON CONFLICT(id) DO UPDATE SET data=excluded.data""", (json.dumps(stored),))
    apply(desk)
    return current(desk)


def check_domain(desk, domain, resolver=None):
    """Does the tracking host resolve to the same place as the app's public host?  Informational only."""
    parts = urlsplit(domain if "://" in domain else "https://" + domain)
    host = (parts.hostname or "").lower()
    public = (urlsplit(desk.s.base_url).hostname or "").lower()
    if not host or not _HOST_RE.fullmatch(host):
        return {"host": host, "ok": False, "detail": "Enter a valid host name first."}
    if host == public:
        return {"host": host, "ok": True, "detail": "Same host as the app."}
    resolve = resolver or (lambda name: sorted({i[4][0] for i in socket.getaddrinfo(name, None, proto=socket.IPPROTO_TCP)}))
    try:
        theirs = set(resolve(host))
    except OSError:
        return {"host": host, "ok": False,
                "detail": f"{host} does not resolve yet. Add a CNAME record pointing to {public or 'your app host'}."}
    try:
        ours = set(resolve(public)) if public else set()
    except OSError:
        ours = set()
    if ours and theirs & ours:
        return {"host": host, "ok": True, "detail": f"{host} points at the app."}
    return {"host": host, "ok": False,
            "detail": f"{host} resolves but not to {public or 'the app'}. Check its CNAME record."}


def set_campaign(desk, kind, row_id, data, invalid=ValueError):
    """Write ``{"opens": bool, "clicks": bool}`` into ``tracking_json``; ``null`` removes the override."""
    table = {"campaign": "campaigns", "bulk": "bulk_runs"}.get(kind)
    if table is None or isinstance(row_id, bool) or not isinstance(row_id, int):
        raise invalid("Choose a campaign.")
    override = {}
    for key in ("opens", "clicks"):
        value = data.get(key)
        if value is None:
            continue
        if not isinstance(value, bool):
            raise invalid("Tracking switches must be on or off.")
        override[key] = value
    with desk.db(True) as db:
        if not db.execute(f"UPDATE {table} SET tracking_json=? WHERE id=?", (json.dumps(override), row_id)).rowcount:
            raise invalid("Campaign was not found.")
    return {"id": row_id, "tracking": override}


def mark_hot_leads(desk, now=None):
    """Mark contacts hot: >= 3 human opens, or any human click on a non-unsubscribe link, in 7 days.

    Reuses ``contacts.lead_status``: only contacts still at plain ``lead`` with no manual / AI source are
    moved to ``interested`` (source stays '' so AI reply triage can still take over). Returns the ids.
    """
    since = int(now if now is not None else time.time()) - HOT_WINDOW_DAYS * 86400
    with desk.db(True) as db:
        rows = db.execute(
            """SELECT c.id, SUM(e.kind='open') AS opens, SUM(e.kind='click') AS clicks
               FROM contacts c JOIN email_events e ON e.contact_id=c.id
               WHERE e.agent='human' AND e.at>=? AND c.suppressed=0
                 AND c.lead_status='lead' AND c.lead_status_source=''
                 AND (e.kind='open' OR lower(COALESCE((SELECT l.url FROM email_links l WHERE l.ref=e.ref AND l.idx=e.link_idx),'')) NOT LIKE '%unsub%')
               GROUP BY c.id
               HAVING SUM(e.kind='open')>=? OR SUM(e.kind='click')>=1""", (since, HOT_OPENS)).fetchall()
        for row in rows:
            reason = ("Hot lead: clicked a link" if row["clicks"] else f"Hot lead: opened {row['opens']} times") + \
                     f" in the last {HOT_WINDOW_DAYS} days"
            db.execute("UPDATE contacts SET lead_status='interested', lead_status_reason=? WHERE id=? AND lead_status='lead'",
                       (reason, row["id"]))
    return [row["id"] for row in rows]


def nightly(desk, now=None):
    """Purge old events and refresh hot leads. Safe to call often; runs at most once per 20 h per process."""
    stamp = time.monotonic() if now is None else now
    if now is None and getattr(desk, "_tracking_nightly", None) is not None and stamp - desk._tracking_nightly < 20 * 3600:
        return None
    result = {"purged": desk.tracking.purge_old(), "hot": mark_hot_leads(desk)}
    desk._tracking_nightly = stamp    # set only after success, so a locked DB retries on the next loop
    return result
