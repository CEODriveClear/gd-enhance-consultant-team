"""Self-hosted email engagement tracking (docs/email-tracking/BUILD_PLAN.md).

One engine for every send path: ``Tracker.instrument`` adds an open pixel and
rewrites links right before a sender gets the HTML; ``Tracker.record`` verifies
the token on the way back, classifies bot / proxy / human traffic and logs an
``email_events`` row.  Stdlib only.
"""

import hashlib
import hmac
import html as htmllib
import json
import re
import secrets
import time
from collections import defaultdict, deque
from urllib.parse import urlsplit

HONEYPOT_IDX = 999
MAX_LINKS = HONEYPOT_IDX                 # indexes 0..998 are real links
LABEL_MAX = 120
DEDUP_SECONDS = 60
TOO_FAST_SECONDS = 10
BURST_LINKS = 3
BURST_SECONDS = 2
HONEYPOT_WINDOW = 10

REF_RE = re.compile(r"[mb][1-9][0-9]{0,17}")
SIG_RE = re.compile(r"[0-9a-f]{32}")

SCANNER_RE = re.compile(
    r"barracuda|mimecast|proofpoint|symantec|microsoft defender|\batp\b|safelinks|ironport|fireeye|"
    r"trend ?micro|python-|curl|go-http-client|java/|headlesschrome|"
    r"(?<!cu)bot(?![a-z])|crawler|spider|slurp",
    re.I,
)
# Image proxies that fetch when a person really opens the message.
HUMAN_PROXY_RE = re.compile(r"googleimageproxy|yahoomailproxy|outlook.*proxy", re.I)

# Anchors / comments / head / script / style in one pass, so we never rewrite inside <head>.
_SCAN_RE = re.compile(
    r"(?P<skip><head\b.*?</head\s*>|<!--.*?-->|<(?:script|style)\b.*?</(?:script|style)\s*>)"
    r"|(?P<a><a\b(?:[^>\"']|\"[^\"]*\"|'[^']*')*>)",
    re.I | re.S,
)
_HREF_RE = re.compile(r"(?<![\w-])href\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))", re.I)
_CLOSE_A_RE = re.compile(r"</a\s*>", re.I)
_TAG_RE = re.compile(r"<[^>]*>")
_TEXT_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
_UNSUB_LINE_RE = re.compile(r"\s*unsubscribe\s*:", re.I)
_TRACKED_RE = re.compile(r"/t/c/(?P<ref>[mb][0-9]+)\.(?P<idx>[0-9]+)\.[0-9a-f]{32}")


def classify(kind, *, method="GET", user_agent="", external=False):
    """Classify one hit by request signals alone: ``(agent, reason, ua_class)``.

    Rules that need history (too_fast, burst, honeypot) live in ``Tracker``.
    ``external`` hits come from a provider webhook (Postmark): a missing UA is normal there.
    """
    ua = (user_agent or "").strip()
    ua_class = _ua_class(ua)
    if (method or "GET").upper() == "HEAD":
        return "bot", "head", ua_class
    if not ua:
        return ("human", "", ua_class) if external else ("bot", "scanner_ua", ua_class)
    if HUMAN_PROXY_RE.search(ua):
        return "human", "", ua_class
    if ua == "Mozilla/5.0":
        # Apple Mail Privacy Protection prefetches images with a bare "Mozilla/5.0".
        # Nobody clicks with that UA, so for clicks it is a scanner.
        if kind == "open":
            return "proxy", "apple_mpp", "apple_mail"
        return "bot", "scanner_ua", ua_class
    if SCANNER_RE.search(ua):
        return "bot", "scanner_ua", ua_class
    return "human", "", ua_class


def _ua_class(ua):
    low = ua.lower()
    if not low:
        return "unknown"
    if "googleimageproxy" in low:
        return "gmail_proxy"
    if ua == "Mozilla/5.0":
        return "apple_mail"
    if "outlook" in low or "microsoft office" in low:
        return "outlook"
    if "applewebkit" in low and "mobile/" in low and "safari/" not in low:
        return "apple_mail"
    if low.startswith("mozilla/") and re.search(r"chrome|safari|firefox|edg", low):
        return "browser"
    return "unknown"


class Tracker:
    def __init__(self, desk):
        self.desk = desk
        self._key_cache = None

    # ------------------------------------------------------------------ settings
    @property
    def _s(self):
        return self.desk.s

    def enabled(self, kind, overrides=None):
        """Is ``kind`` ('opens' | 'clicks') tracked? Global switch AND per-campaign override."""
        if kind not in ("opens", "clicks"):
            raise ValueError("kind must be 'opens' or 'clicks'")
        if not getattr(self._s, "track_opens" if kind == "opens" else "track_clicks"):
            return False
        if isinstance(overrides, str):
            try:
                overrides = json.loads(overrides or "{}")
            except ValueError:
                overrides = {}
        if isinstance(overrides, dict) and kind in overrides and overrides[kind] is not None:
            return bool(overrides[kind])
        return True

    # ------------------------------------------------------------------ tokens
    def _key(self, db=None):
        if self._key_cache is None:
            if db is not None:
                self._key_cache = self._load_key(db)
            else:
                with self.desk.db(True) as conn:
                    self._key_cache = self._load_key(conn)
        return self._key_cache

    @staticmethod
    def _load_key(db):
        db.execute("INSERT OR IGNORE INTO tracking_state(id,key) VALUES (1,?)", (secrets.token_hex(32),))
        return bytes.fromhex(db.execute("SELECT key FROM tracking_state WHERE id=1").fetchone()[0])

    def _sig(self, message, db=None):
        return hmac.digest(self._key(db), message.encode(), "sha256").hex()[:32]

    def _base(self):
        return self._s.tracking_base_url

    def open_url(self, ref, db=None):
        return f"{self._base()}/t/o/{ref}.{self._sig('o:' + ref, db)}.gif"

    def click_url(self, ref, idx, db=None):
        return f"{self._base()}/t/c/{ref}.{idx}.{self._sig(f'c:{ref}:{idx}', db)}"

    def _parse(self, kind, token, db=None):
        """Verify a token and return ``(ref, idx)`` (idx None for opens), else None."""
        token = str(token or "")
        if kind == "open":
            token = token.removesuffix(".gif")
            parts = token.split(".")
            if len(parts) != 2:
                return None
            ref, sig = parts
            idx, message = None, "o:" + ref
        elif kind == "click":
            parts = token.split(".")
            if len(parts) != 3 or not re.fullmatch(r"[0-9]{1,4}", parts[1]):
                return None
            ref, raw_idx, sig = parts
            idx = int(raw_idx)
            if str(idx) != raw_idx:
                return None
            message = f"c:{ref}:{idx}"
        else:
            return None
        if not REF_RE.fullmatch(ref) or not SIG_RE.fullmatch(sig):
            return None
        if not hmac.compare_digest(self._sig(message, db), sig):
            return None
        return ref, idx

    # ------------------------------------------------------------------ instrumentation
    def instrument(self, ref, html, text, *, unsubscribe_url="", opens=True, clicks=True, db=None):
        """Return ``(html, text)`` with pixel / tracked links added.

        Idempotent: links already under ``/t/c/`` and an existing pixel / honeypot are left alone.
        Pass ``db`` when calling inside an open write transaction.
        """
        if not REF_RE.fullmatch(str(ref)):
            raise ValueError("ref must look like m123 or b456")
        html, text = html or "", text or ""
        if not (opens or clicks) or not (html or text):
            return html, text
        rows = []                      # (idx, url, label) to store
        by_url = defaultdict(deque)    # url -> idxs created from html, in order (for the text part)
        next_idx = [self._next_idx(ref, html + "\n" + text)]

        def allocate(url, label):
            if next_idx[0] >= MAX_LINKS:
                return None
            idx = next_idx[0]
            next_idx[0] += 1
            rows.append((idx, url, label))
            return idx

        if clicks and html:
            def rewrite(m):
                if not m.group("a"):
                    return m.group(0)
                tag = m.group("a")
                href = _HREF_RE.search(tag)
                if not href:
                    return tag
                raw = next(g for g in href.groups() if g is not None)
                url = htmllib.unescape(raw).strip()
                if not self._rewritable(url, unsubscribe_url):
                    return tag
                end = m.end()
                close = _CLOSE_A_RE.search(m.string, end)
                inner = m.string[end:close.start()] if close else ""
                label = " ".join(htmllib.unescape(_TAG_RE.sub("", inner)).split())[:LABEL_MAX]
                idx = allocate(url, label)
                if idx is None:
                    return tag
                by_url[url].append(idx)
                start, stop = href.span(1 if href.group(1) is not None else 2 if href.group(2) is not None else 3)
                return tag[:start] + self.click_url(ref, idx, db) + tag[stop:]

            html = _SCAN_RE.sub(rewrite, html)

        if clicks and text:
            def rewrite_text(m):
                url = m.group(0)
                trail = ""
                while url and (url[-1] in ".,;:!?" or (url[-1] in ")]}" and url.count(")") + url.count("]") + url.count("}")
                                                       > url.count("(") + url.count("[") + url.count("{"))):
                    trail = url[-1] + trail
                    url = url[:-1]
                if not self._rewritable(url, unsubscribe_url):
                    return m.group(0)
                idx = by_url[url].popleft() if by_url.get(url) else allocate(url, "")
                return (self.click_url(ref, idx, db) + trail) if idx is not None else m.group(0)

            text = "".join(
                line if _UNSUB_LINE_RE.match(line) else _TEXT_URL_RE.sub(rewrite_text, line)
                for line in text.splitlines(True)
            )

        if clicks and html and f"/t/c/{ref}.{HONEYPOT_IDX}." not in html:
            rows.append((HONEYPOT_IDX, self._s.base_url + "/", ""))
            honeypot = (f'<a href="{self.click_url(ref, HONEYPOT_IDX, db)}" '
                        'style="display:none!important;max-height:0;overflow:hidden" '
                        'aria-hidden="true" tabindex="-1"></a>')
        else:
            honeypot = ""
        pixel = ""
        if opens and html and f"/t/o/{ref}." not in html:
            pixel = (f'<img src="{self.open_url(ref, db)}" width="1" height="1" alt="" '
                     'style="display:block;border:0;width:1px;height:1px">')
        if html and (honeypot or pixel):
            cut = html.lower().rfind("</body>")
            html = html[:cut] + honeypot + pixel + html[cut:] if cut >= 0 else html + honeypot + pixel

        if rows:
            def store(conn):
                conn.executemany(
                    "INSERT OR REPLACE INTO email_links(ref,idx,url,label) VALUES (?,?,?,?)",
                    [(ref, idx, url, label) for idx, url, label in rows])
            if db is not None:
                store(db)
            else:
                with self.desk.db(True) as conn:
                    store(conn)
        return html, text

    @staticmethod
    def _next_idx(ref, content):
        """First free index: 0 for raw content, after the highest tracked one for already-instrumented content."""
        used = [int(m["idx"]) for m in _TRACKED_RE.finditer(content)
                if m["ref"] == ref and int(m["idx"]) != HONEYPOT_IDX]
        return max(used) + 1 if used else 0

    def _rewritable(self, url, unsubscribe_url):
        if not re.match(r"https?://", url, re.I):
            return False                               # mailto:, tel:, #anchor, relative, cid:, ...
        parts = urlsplit(url)
        if not parts.netloc:
            return False
        if parts.path.startswith("/t/c/"):
            return False                               # already tracked (idempotent)
        if unsubscribe_url and url.rstrip("/") == unsubscribe_url.rstrip("/"):
            return False
        if parts.path.startswith("/unsubscribe/") or parts.path.startswith("/bulk-unsubscribe/"):
            hosts = {urlsplit(self._s.base_url).netloc}
            if unsubscribe_url:
                hosts.add(urlsplit(unsubscribe_url).netloc)
            return parts.netloc not in hosts
        return True

    # ------------------------------------------------------------------ resolving refs
    def resolve_ref(self, db, ref):
        """``{message_id, contact_id, campaign_id, bulk_run_id, step, variant, sent_at}`` or None."""
        m = re.fullmatch(r"([mb])([0-9]+)", str(ref or ""))
        if not m:
            return None
        n = int(m.group(2))
        if m.group(1) == "m":
            row = db.execute(
                """SELECT id,contact_id,campaign_id,bulk_run_id,step,variant,send_attempted
                   FROM messages WHERE id=?""", (n,)).fetchone()
            if row is None:
                return None
            return {"message_id": row["id"], "contact_id": row["contact_id"], "campaign_id": row["campaign_id"],
                    "bulk_run_id": row["bulk_run_id"], "step": row["step"] or 0, "variant": row["variant"] or "A",
                    "sent_at": row["send_attempted"]}
        attempt = db.execute(
            "SELECT run_id,contact_id,step,tried,variant FROM bulk_attempts WHERE id=?", (n,)).fetchone()
        if attempt is None:
            return None
        message = db.execute(
            "SELECT id,campaign_id,send_attempted FROM messages WHERE source_id=?", (f"bulk-attempt:{n}",)).fetchone()
        return {"message_id": message["id"] if message else None, "contact_id": attempt["contact_id"],
                "campaign_id": message["campaign_id"] if message else None, "bulk_run_id": attempt["run_id"],
                "step": attempt["step"] or 0, "variant": attempt["variant"] or "A",
                "sent_at": (message["send_attempted"] if message and message["send_attempted"] else attempt["tried"])}

    # ------------------------------------------------------------------ recording
    def record(self, kind, token, *, method, user_agent, ip, at=None):
        """Record one pixel / link hit. Returns the redirect URL for clicks ('' for opens), None if invalid."""
        with self.desk.db(True) as db:
            parsed = self._parse(kind, token, db)
            if parsed is None:
                return None
            ref, idx = parsed
            url = ""
            if kind == "click":
                row = db.execute("SELECT url FROM email_links WHERE ref=? AND idx=?", (ref, idx)).fetchone()
                if row is None:
                    return None
                url = row["url"]
            self._record(db, ref, kind, idx, method=method, user_agent=user_agent, ip=ip,
                         at=int(at if at is not None else time.time()))
            return url

    def legacy_open(self, token, *, user_agent, ip):
        """Old ``/o/{attempt}-{sig}.gif`` pixels. True when the token is genuine."""
        m = re.fullmatch(r"([1-9][0-9]{0,17})-([0-9a-f]{32})", str(token or "").removesuffix(".gif"))
        if not m:
            return False
        with self.desk.db(True) as db:
            row = db.execute("SELECT unsubscribe_key FROM bulk_state WHERE id=1").fetchone()
            if row is None:
                return False
            expected = hmac.digest(bytes.fromhex(row[0]), f"open:{int(m.group(1))}".encode(), "sha256")[:16].hex()
            if not hmac.compare_digest(expected, m.group(2)):
                return False
            self._record(db, f"b{int(m.group(1))}", "open", None, method="GET", user_agent=user_agent,
                         ip=ip, at=int(time.time()))
        return True

    def record_external(self, message_id, kind, *, at=None, url="", user_agent=""):
        """Postmark Open / Click webhooks (mail sent before our engine was on)."""
        if kind not in ("open", "click"):
            return
        at = int(at if at is not None else time.time())
        with self.desk.db(True) as db:
            row = db.execute("SELECT track_ref FROM messages WHERE id=?", (int(message_id),)).fetchone()
            if row is None:
                return
            ref = row["track_ref"] or f"m{int(message_id)}"
            idx = self._external_idx(db, ref, url) if kind == "click" else None
            self._record(db, ref, kind, idx, method="GET", user_agent=user_agent, ip="", at=at, external=True,
                         message_id=int(message_id))

    @staticmethod
    def _external_idx(db, ref, url):
        """Provider-reported click URLs get indexes above the honeypot so per-link reports include them."""
        url = (url or "").strip()
        if not url:
            return None
        row = db.execute("SELECT idx FROM email_links WHERE ref=? AND url=? AND idx>?", (ref, url, HONEYPOT_IDX)).fetchone()
        if row:
            return row["idx"]
        idx = (db.execute("SELECT MAX(idx) FROM email_links WHERE ref=?", (ref,)).fetchone()[0] or 0)
        idx = max(idx, HONEYPOT_IDX) + 1
        db.execute("INSERT INTO email_links(ref,idx,url,label) VALUES (?,?,?,'')", (ref, idx, url))
        return idx

    def _ip_hash(self, ip, at, db):
        if not ip:
            return ""
        salt = hmac.digest(self._key(db), f"ip:{at // 86400}".encode(), "sha256")
        return hashlib.sha256(salt + str(ip).encode()).hexdigest()[:16]

    def _record(self, db, ref, kind, idx, *, method, user_agent, ip, at, external=False, message_id=None):
        info = self.resolve_ref(db, ref) or {}
        if message_id is not None:
            info = {**info, "message_id": message_id}
        if info.get("message_id") and ref.startswith("b"):
            self.backfill(db, info["message_id"], ref)
        agent, reason, ua_class = classify(kind, method=method, user_agent=user_agent, external=external)
        if kind == "click" and idx == HONEYPOT_IDX:
            agent, reason = "bot", "honeypot"
        elif agent == "human":
            sent_at = info.get("sent_at")
            if kind == "click" and sent_at and at - sent_at < TOO_FAST_SECONDS:
                agent, reason = "bot", "too_fast"
            elif db.execute(
                    """SELECT 1 FROM email_events WHERE ref=? AND agent_reason='honeypot' AND kind='click'
                       AND link_idx=? AND ABS(at-?)<=? LIMIT 1""",
                    (ref, HONEYPOT_IDX, at, HONEYPOT_WINDOW)).fetchone():
                agent, reason = "bot", "honeypot"
        ip_hash = self._ip_hash(ip, at, db)
        if db.execute(
                """SELECT 1 FROM email_events WHERE ref=? AND kind=? AND link_idx IS ? AND ip_hash=? AND agent=?
                   AND at>? AND at<=? LIMIT 1""",
                (ref, kind, idx, ip_hash, agent, at - DEDUP_SECONDS, at)).fetchone():
            return
        db.execute(
            """INSERT INTO email_events(ref,message_id,contact_id,campaign_id,bulk_run_id,step,variant,kind,
                                        link_idx,at,agent,agent_reason,ua_class,ip_hash)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (ref, info.get("message_id"), info.get("contact_id"), info.get("campaign_id"), info.get("bulk_run_id"),
             info.get("step", 0), info.get("variant", "A"), kind, idx, at, agent, reason, ua_class, ip_hash))
        changed = False
        if kind == "click" and agent == "human":
            changed |= self._flag_burst(db, ref, at)
        if kind == "click" and idx == HONEYPOT_IDX:
            changed |= self._flag_honeypot(db, ref, at)
        if changed:
            self._refresh_cache(db, ref, info)
        elif agent == "human":
            self._set_cache(db, info.get("message_id"), kind, at)

    def _flag_burst(self, db, ref, at):
        """>= 3 different links on one ref within 2 s: every one of them is a scanner."""
        rows = db.execute(
            """SELECT id,at,link_idx,agent FROM email_events WHERE ref=? AND kind='click' AND at BETWEEN ? AND ?
               ORDER BY at,id""", (ref, at - BURST_SECONDS, at + BURST_SECONDS)).fetchall()
        flagged = set()
        for i, first in enumerate(rows):
            window = [r for r in rows[i:] if r["at"] - first["at"] <= BURST_SECONDS]
            if len({r["link_idx"] for r in window}) >= BURST_LINKS:
                flagged.update(r["id"] for r in window)
        flagged = [r["id"] for r in rows if r["id"] in flagged and r["agent"] != "bot"]
        for row_id in flagged:
            db.execute("UPDATE email_events SET agent='bot',agent_reason='burst' WHERE id=?", (row_id,))
        return bool(flagged)

    def _flag_honeypot(self, db, ref, at):
        """A hidden link was clicked: everything on that ref within +-10 s is a machine."""
        cur = db.execute(
            """UPDATE email_events SET agent='bot',agent_reason='honeypot'
               WHERE ref=? AND agent!='bot' AND ABS(at-?)<=?""", (ref, at, HONEYPOT_WINDOW))
        return cur.rowcount > 0

    # ------------------------------------------------------------------ messages.opened / clicked cache
    @staticmethod
    def _set_cache(db, message_id, kind, at):
        """Human event: first human open / click wins; a human click also implies an open."""
        if not message_id:
            return
        if kind == "click":
            db.execute("UPDATE messages SET clicked=COALESCE(clicked,?),opened=COALESCE(opened,?) WHERE id=?",
                       (at, at, message_id))
        else:
            db.execute("UPDATE messages SET opened=COALESCE(opened,?) WHERE id=?", (at, message_id))

    def _refresh_cache(self, db, ref, info=None):
        """Recompute the cache after events were re-flagged as bot (earlier human click may have been a scanner)."""
        message_id = (info or {}).get("message_id") or (self.resolve_ref(db, ref) or {}).get("message_id")
        if not message_id:
            return
        first = {k: db.execute(
            "SELECT MIN(at) FROM email_events WHERE ref=? AND kind=? AND agent='human'", (ref, k)).fetchone()[0]
            for k in ("open", "click")}
        opened = min((t for t in (first["open"], first["click"]) if t is not None), default=None)
        db.execute("UPDATE messages SET opened=?,clicked=? WHERE id=?", (opened, first["click"], message_id))

    def backfill(self, db, message_id, ref):
        """A bulk message row now exists: attach it to earlier events (message_id NULL) and refresh its cache.

        ``record`` does this automatically on the next hit; the bulk sender may also call it right
        after inserting the message row.
        """
        cur = db.execute("UPDATE email_events SET message_id=? WHERE ref=? AND message_id IS NULL",
                         (message_id, ref))
        if cur.rowcount:
            self._refresh_cache(db, ref, {"message_id": message_id})

    # ------------------------------------------------------------------ retention
    def purge_old(self):
        """Delete ``email_events`` older than TRACKING_RETENTION_DAYS. Returns rows deleted.

        ``email_links`` rows are kept on purpose: they are what makes a link in an old email still redirect.
        Deleting them would turn every link in mail older than the retention period into a 404.
        """
        cutoff = int(time.time()) - self._s.tracking_retention_days * 86400
        with self.desk.db(True) as db:
            return db.execute("DELETE FROM email_events WHERE at<?", (cutoff,)).rowcount
