"""Run with Python 3.11 or later. Demo mode sends no external messages."""

import gzip
import hashlib
import hmac
import html
from pathlib import Path
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import secrets
import threading
import time
import tempfile
from datetime import datetime
from email import policy
from email.parser import BytesParser
from urllib.parse import parse_qs, unquote, urlencode, urlsplit
import uuid

import appointments
import campaign_metrics
import prospect_scale
import sms_center
import users

from bulk_campaigns import BulkCampaigns
from campaigns import Campaigns
from discovery import DiscoveryError, discover, target
from desk import Desk, Invalid, ROOT, address_for, field, load_settings, number, now, read_date
from lead_finder import LeadFinder
from offers import DEMO_OFFER
from people_search.service import PeopleSearch
from people_search.providers import ProviderError
from providers import Providers, basic, twilio_signature
from security import SessionStore
from studio.acl import is_studio_only_role
from studio.automations import on_new_supervisor_created
from studio.media import parse_range_header
from studio.service import StudioError, StudioService
from unibox import call_brief_ai, draft_reply_ai

# 1x1 transparent GIF served for campaign open tracking.
OPEN_PIXEL = bytes.fromhex("47494638396101000100800000000000ffffff21f90401000000002c00000000010001000002024401003b")

STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
    "/favicon.ico": ("favicon.ico", "image/x-icon"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/upgrades.css": ("upgrades.css", "text/css; charset=utf-8"),
    "/geist.woff2": ("geist.woff2", "font/woff2"),
    "/inter.woff2": ("inter.woff2", "font/woff2"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/sms.css": ("sms.css", "text/css; charset=utf-8"),
    "/sms.js": ("sms.js", "text/javascript; charset=utf-8"),
    "/theme-init.js": ("theme-init.js", "text/javascript; charset=utf-8"),
    "/workspace-icons.woff2": ("workspace-icons.woff2", "font/woff2"),
    "/orbit.js": ("orbit.js", "text/javascript; charset=utf-8"),
    "/desk.js": ("desk.js", "text/javascript; charset=utf-8"),
    "/kanban.js": ("kanban.js", "text/javascript; charset=utf-8"),
    "/tasks.js": ("tasks.js", "text/javascript; charset=utf-8"),
    "/power-dialer.js": ("power-dialer.js", "text/javascript; charset=utf-8"),
    "/team.js": ("team.js", "text/javascript; charset=utf-8"),
    "/campaigns.js": ("campaigns.js", "text/javascript; charset=utf-8"),
    "/campaign-results.js": ("campaign-results.js", "text/javascript; charset=utf-8"),
    "/campaign-assistant.js": ("campaign-assistant.js", "text/javascript; charset=utf-8"),
    "/campaign-assistant.css": ("campaign-assistant.css", "text/css; charset=utf-8"),
    "/campaigns.css": ("campaigns.css", "text/css; charset=utf-8"),
    "/segments.js": ("segments.js", "text/javascript; charset=utf-8"),
    "/login.js": ("login.js", "text/javascript; charset=utf-8"),
    "/prospect-map.js": ("prospect-map.js", "text/javascript; charset=utf-8"),
    "/atlas.js": ("atlas.js", "text/javascript; charset=utf-8"),
    "/atlas-layout.js": ("atlas-layout.js", "text/javascript; charset=utf-8"),
    "/mission.js": ("mission.js", "text/javascript; charset=utf-8"),
    "/mission-globe.js": ("mission-globe.js", "text/javascript; charset=utf-8"),
    "/mission-globe-land.json": ("mission-globe-land.json", "application/json"),
    "/premium.css": ("premium.css", "text/css; charset=utf-8"),
    "/workspace-brand.css": ("workspace-brand.css", "text/css; charset=utf-8"),
    "/prospect-directory.css": ("prospect-directory.css", "text/css; charset=utf-8"),
    "/territory-atlas.json": ("territory-atlas.json", "application/json"),
    "/sample.csv": ("sample.csv", "text/csv; charset=utf-8"),
    "/gd-enhance-banner.jpg": ("gd-enhance-banner.jpg", "image/jpeg"),
    "/unibox.css": ("unibox.css", "text/css; charset=utf-8"),
    "/unibox.js": ("unibox.js", "text/javascript; charset=utf-8"),
    "/dot-field.js": ("dot-field.js", "text/javascript; charset=utf-8"),
    "/update-notice.js": ("update-notice.js", "text/javascript; charset=utf-8"),
    "/studio": ("studio.html", "text/html; charset=utf-8"),
    "/studio.css": ("studio.css", "text/css; charset=utf-8"),
    "/studio-player.css": ("studio-player.css", "text/css; charset=utf-8"),
    "/studio-app.js": ("studio-app.js", "text/javascript; charset=utf-8"),
    "/studio-views.js": ("studio-views.js", "text/javascript; charset=utf-8"),
    "/studio-player.js": ("studio-player.js", "text/javascript; charset=utf-8"),
    "/studio-review.js": ("studio-review.js", "text/javascript; charset=utf-8"),
    "/studio-intake.js": ("studio-intake.js", "text/javascript; charset=utf-8"),
    "/studio-invite.js": ("studio-invite.js", "text/javascript; charset=utf-8"),
}
UPLOAD_LIMIT = 250 * 1024 * 1024
LINK = re.compile(r"/(book|pay)/([a-zA-Z0-9_-]{32})")
ADMIN_COOKIE = "__Host-gd_admin"
LOGIN_COOKIE = "__Host-gd_login"
SESSION_SECONDS = 8 * 60 * 60
LOGIN_SECONDS = 10 * 60


def match_secret(supplied, expected):
    return hmac.compare_digest(supplied.encode(), expected.encode())


def secure_cookie(name, value, seconds, same_site="Lax"):
    return f"{name}={value}; Path=/; Max-Age={seconds}; Secure; HttpOnly; SameSite={same_site}"


class AdminSessions:
    def __init__(self):
        self.expiry = {}
        self.lock = threading.Lock()

    def start(self):
        token = secrets.token_urlsafe(32)
        with self.lock:
            timestamp = time.monotonic()
            self.expiry = {key: end for key, end in self.expiry.items() if end > timestamp}
            if len(self.expiry) >= 256:
                del self.expiry[next(iter(self.expiry))]
            self.expiry[token] = timestamp + SESSION_SECONDS
        return token

    def active(self, token):
        with self.lock:
            return self.expiry.get(token, 0) > time.monotonic()

    def end(self, token):
        with self.lock:
            self.expiry.pop(token, None)


class CRMHTTPServer(ThreadingHTTPServer):
    request_queue_size = 128
    daemon_threads = True
    allow_reuse_address = True


class StaticAssetCache:
    COMPRESSIBLE = ("text/", "application/json", "application/javascript", "image/svg+xml")

    def __init__(self):
        self._lock = threading.Lock()
        self._entries = {}

    def get(self, path, file_path, mime):
        stat = file_path.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
        with self._lock:
            cached = self._entries.get(path)
            if cached and cached["stamp"] == stamp:
                return cached
        raw = file_path.read_bytes()
        etag = '"' + hashlib.sha256(raw).hexdigest()[:16] + '"'
        gz = None
        if len(raw) >= 512 and mime.startswith(self.COMPRESSIBLE):
            compressed = gzip.compress(raw, compresslevel=6)
            if len(compressed) < len(raw):
                gz = compressed
        entry = {"stamp": stamp, "raw": raw, "gz": gz, "etag": etag}
        with self._lock:
            self._entries[path] = entry
        return entry


STATIC_CACHE = StaticAssetCache()


def frontend_version():
    """Fingerprint of the files the browser loads. Open pages compare it to offer a refresh after a deploy."""
    digest = hashlib.sha256()
    for path in sorted(STATIC):
        try:
            content = (ROOT / "static" / STATIC[path][0]).read_bytes()
        except OSError:
            continue
        digest.update(path.encode())
        digest.update(hashlib.sha256(content).digest())
    return digest.hexdigest()[:16]


APP_VERSION = frontend_version()


class Rejected(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Handler(BaseHTTPRequestHandler):
    server_version = "GDEnhance"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(25)

    def log_message(self, format_string, *args):
        # Request URLs can contain appointment or payment tokens.
        pass

    @property
    def desk(self):
        return self.server.desk

    @property
    def settings(self):
        return self.desk.s

    def _accepts_gzip(self):
        return "gzip" in self.headers.get("Accept-Encoding", "").lower()

    def _send_security_headers(self, cache_control="no-store", email_frame=False):
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if email_frame:
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; script-src 'none'; style-src 'unsafe-inline'; "
                             "img-src 'self' data: https:; font-src 'self' data: https:; "
                             "frame-ancestors 'self'; base-uri 'self'; object-src 'none'")
        else:
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; script-src 'self'; style-src 'self'; "
                             "img-src 'self' data: blob: https:; media-src 'self' blob: https:; "
                             "connect-src 'self' https:; "
                             "frame-src 'self' https://phone.cloudtalk.io https://*.cloudtalk.io; "
                             "form-action 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")

    def output(self, status, payload, mime="application/json", extra=None, *,
               cache_control="no-store", compress=True, email_frame=False):
        if mime == "application/json" and not isinstance(payload, (bytes, bytearray)):
            payload = json.dumps(payload, ensure_ascii=False).encode()
        elif isinstance(payload, str):
            payload = payload.encode()
        extra_headers = dict(extra) if extra else {}
        if (compress and status == 200 and len(payload) >= 1024
                and "Content-Encoding" not in extra_headers
                and mime.startswith(StaticAssetCache.COMPRESSIBLE)
                and self._accepts_gzip()):
            compressed = gzip.compress(payload, compresslevel=5)
            if len(compressed) < len(payload):
                payload = compressed
                extra_headers["Content-Encoding"] = "gzip"
                extra_headers.setdefault("Vary", "Accept-Encoding")
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(payload)))
        self._send_security_headers(cache_control, email_frame=email_frame)
        for key, value in extra_headers.items():
            self.send_header(key, value)
        self.end_headers()
        if payload:
            self.wfile.write(payload)

    def authorize(self, expected):
        if not match_secret(self.headers.get("Authorization", ""), expected):
            raise Rejected(403, "Webhook credentials did not match.")

    def cookie(self, name):
        try:
            cookies = SimpleCookie(self.headers.get("Cookie", ""))
        except CookieError:
            return ""
        return cookies[name].value if name in cookies else ""

    def login(self, post, session_active):
        if not self.settings.admin_configured:
            self.public_page("Sign-in unavailable",
                             '<p>Set an admin password in Railway to open the workspace.</p><a href="/">Back to dashboard</a>',
                             403)
            return
        if not post:
            if session_active:
                dest = "/studio" if is_studio_only_role(self.current_user) else "/"
                self.output(303, b"", "text/plain", {"Location": dest})
            else:
                self.login_form()
            return
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            raise Rejected(403, "Open the sign-in page to continue.")
        data = parse_qs(self.read_body("application/x-www-form-urlencoded", 256 * 1024).decode(),
                        max_num_fields=3)
        token = data.get("token", [""])[0]
        if not token or not match_secret(token, self.cookie(LOGIN_COOKIE)):
            self.login_form(403, "Your sign-in form expired. Enter your password again.")
            return
        entered_user = data.get("username", [""])[0].strip()
        entered_pw = data.get("password", [""])[0]
        authed = None
        if entered_user == "admin" and match_secret(entered_pw, self.settings.admin_password):
            authed = {"id": 0, "username": "admin", "role": "admin", "name": "Admin"}
        else:
            authed = users.authenticate_user(self.desk, entered_user, entered_pw)
        if not authed:
            self.login_form(401, "The username or password didn’t match. Try again.")
            return
        self.server.admin_sessions.end(self.cookie(ADMIN_COOKIE))
        session = self.server.admin_sessions.start(
            user_id=authed["id"], username=authed["username"], role=authed["role"], name=authed["name"]
        )
        dest = "/studio" if is_studio_only_role(authed) else "/"
        self.output(303, b"", "text/plain", {
            "Location": dest, "Set-Cookie": secure_cookie(ADMIN_COOKIE, session, SESSION_SECONDS),
        })

    def login_form(self, status=200, error=""):
        token = secrets.token_urlsafe(32)
        feedback = f'<p class="notice error" role="alert">{html.escape(error)}</p>' if error else ""
        self.public_page("Sign in", f"""
            <p>Open your prospect map, contact lists, and call history.</p>
            {feedback}
            <form class="stack compact" action="/login" method="post">
              <input type="hidden" name="token" value="{token}">
              <label>Username<input name="username" value="admin" autocomplete="username" required></label>
              <div class="password-field">
                <label for="admin-password">Password</label>
                <div class="password-entry">
                  <input id="admin-password" type="password" name="password" autocomplete="current-password"
                         autocapitalize="none" autocorrect="off" spellcheck="false" required>
                  <button class="secondary" type="button" id="password-visibility" aria-controls="admin-password"
                          hidden>Show password</button>
                </div>
              </div>
              <button class="primary" type="submit">Sign in</button>
            </form>
            <a class="login-return" href="/">Back to dashboard</a>
            <script src="/orbit.js" defer></script>
            <script src="/login.js" defer></script>""", status,
            extra={"Set-Cookie": secure_cookie(LOGIN_COOKIE, token, LOGIN_SECONDS, "Strict")},
            auth_layout=True)

    def read_body(self, mime, limit):
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise Rejected(400, "Invalid content length.") from exc
        if self.headers.get_content_type() != mime:
            raise Rejected(415, "Unexpected content type.")
        if not 0 < size <= limit:
            raise Rejected(413, "Request is empty or exceeds the size limit.")
        return self.rfile.read(size)

    def read_json(self, limit=9_000_000):
        value = json.loads(self.read_body("application/json", limit))
        if not isinstance(value, dict):
            raise Invalid("Expected a JSON object.")
        return value

    def do_GET(self):
        self.handle_api(False)

    def do_HEAD(self):
        # Link scanners probe with HEAD; only the tracking endpoints answer it.
        if re.fullmatch(r"/t/(o|c)/[A-Za-z0-9_.-]{1,120}", urlsplit(self.path).path):
            self.handle_api(False)
        else:
            self.send_error(405)

    def do_POST(self):
        self.handle_api(True)

    def client_ip(self):
        if self.settings.live:
            # Behind the platform proxy the last X-Forwarded-For entry is the one the proxy appended.
            forwarded = self.headers.get("X-Forwarded-For", "").split(",")[-1].strip()
            if forwarded:
                return forwarded[:64]
        return str(self.client_address[0])[:64]

    def tracking_rate_ok(self, token):
        """Limit repeat hits on one email from one IP: over 120/min we still serve but skip recording.

        Keyed by IP *and* tracked email, not IP alone: Gmail/Outlook/Apple image proxies fetch for thousands of
        recipients from a few shared IPs, and a per-IP cap would silently drop real opens after a big send.
        Tokens are HMAC-signed, so a client cannot mint new refs to dodge the limit.
        """
        hits = self.server.__dict__.setdefault("_tracking_hits", {})
        minute = int(time.time() // 60)
        key = (self.client_ip(), token.split(".", 1)[0])
        if len(hits) > 50000:
            hits.clear()
        window = hits.get(key)
        if window is None or window[0] != minute:
            window = hits[key] = [minute, 0]
        window[1] += 1
        return window[1] <= 120

    def tracking_lookup(self, kind, token):
        with self.desk.db(True) as db:
            parsed = self.desk.tracking._parse(kind, token, db)
            if parsed is None:
                return None
            if kind == "open":
                return ""
            row = db.execute("SELECT url FROM email_links WHERE ref=? AND idx=?", parsed).fetchone()
            return row["url"] if row else None

    def tracking_hit(self, kind, token, post):
        if post:
            raise Rejected(405, "Method not allowed.")
        tracker = self.desk.tracking
        head = self.command == "HEAD"
        if self.tracking_rate_ok(token):
            result = tracker.record(kind, token, method=self.command, user_agent=self.headers.get("User-Agent", ""),
                                    ip=self.client_ip())
        else:
            result = self.tracking_lookup(kind, token)  # rate limited: serve, don't record
        if kind == "open":
            self.output(200, b"" if head else OPEN_PIXEL, "image/gif", {
                "Cache-Control": "no-store, no-cache, must-revalidate, private", "Pragma": "no-cache"},
                compress=False, cache_control="no-store, no-cache, must-revalidate, private")
            return
        if not result:
            self.output(404, "" if head else "Link not found.", "text/plain; charset=utf-8")
            return
        self.send_response(302)
        self.send_header("Location", result)
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Length", "0")
        self._send_security_headers("no-store")
        self.end_headers()

    def do_PATCH(self):
        self.handle_api(True)

    def do_PUT(self):
        self.handle_api(True)

    def do_DELETE(self):
        self.handle_api(True)

    def handle_api(self, post):
        path = urlsplit(self.path).path
        s = self.settings
        try:
            if self.command in ("PATCH", "PUT", "DELETE") and not (
                path.startswith("/api/leadfinder/") or path.startswith("/api/studio/")
            ):
                raise Rejected(405, "Method not allowed.")
            if not s.live and self.headers.get("Host") not in {
                f"127.0.0.1:{s.port}", f"localhost:{s.port}"
            }:
                raise Rejected(403, "Open the app via its local address.")
            if post and s.live and path.startswith("/webhooks/"):
                self.webhook(path)
                return
            # Public zero-login Studio portals (Review, Client Intake, Editor Invite)
            if not post and re.fullmatch(r"/review/[a-zA-Z0-9_-]{8,64}", path):
                self.serve_static_file("studio-review.html", "text/html; charset=utf-8")
                return
            if not post and re.fullmatch(r"/intake/[a-zA-Z0-9_-]{8,64}", path):
                self.serve_static_file("studio-intake.html", "text/html; charset=utf-8")
                return
            if not post and re.fullmatch(r"/invite/[a-zA-Z0-9_-]{8,64}", path):
                self.serve_static_file("studio-invite.html", "text/html; charset=utf-8")
                return
            if not post and (pub_media := re.fullmatch(r"/api/public/review/([a-zA-Z0-9_-]{8,64})/(media|download)/([0-9]{1,16})", path)):
                file_row = self.server.studio.resolve_media_for_share(
                    pub_media[1], int(pub_media[3]), download=(pub_media[2] == "download")
                )
                self.stream_studio_media(file_row, attachment=(pub_media[2] == "download"))
                return
            if path.startswith("/api/public/review/") or path.startswith("/api/public/intake/") or path.startswith("/api/public/invite/"):
                if post and self.headers.get("Sec-Fetch-Site") == "cross-site":
                    raise Rejected(403, "Open the portal link directly to submit.")
                data = self.read_json(1_000_000) if post else None
                query = parse_qs(urlsplit(self.path).query, max_num_fields=10)
                payload = self.server.studio.route_public(self.command, path, query, data)
                self.output(200, payload)
                return
            if tracked := re.fullmatch(r"/t/(o|c)/([A-Za-z0-9_.-]{1,120})", path):
                self.tracking_hit("open" if tracked[1] == "o" else "click", tracked[2], post)
                return
            if open_pixel := re.fullmatch(r"/o/([1-9][0-9]{0,18}-[0-9a-f]{32})\.gif", path):
                if not post and self.tracking_rate_ok(open_pixel[1]):
                    self.desk.tracking.legacy_open(open_pixel[1], user_agent=self.headers.get("User-Agent", ""),
                                                   ip=self.client_ip())
                self.output(200, OPEN_PIXEL, "image/gif", compress=False)
                return
            if bulk_link := re.fullmatch(r"/(?:bulk-)?unsubscribe/([1-9][0-9]{0,18}-[0-9a-f]{64})", path):
                self.bulk_unsubscribe(bulk_link[1], post)
                return
            if ics_match := re.fullmatch(r"/book/([a-zA-Z0-9_-]{32})/invite\.ics", path):
                if post:
                    raise Rejected(405, "Method not allowed.")
                details = self.desk.booking_details(ics_match[1])
                if not details:
                    raise Rejected(404, "Booking invite not found.")
                rule = appointments.get_rule(self.desk)
                ics_text = appointments.build_ics(
                    self.settings.business, details["starts"], duration_min=rule["duration_min"],
                    attendee_email=details["address"] if details["channel"] == "email" else "",
                    attendee_name=details["name"], location=self.settings.location, uid_suffix=ics_match[1][:12],
                )
                self.output(200, ics_text, "text/calendar; charset=utf-8",
                            {"Content-Disposition": 'attachment; filename="appointment.ics"'})
                return
            match = LINK.fullmatch(path)
            if match:
                self.public_link(match[1], match[2], post)
                return
            if path == "/health" and not post:
                self.output(200, {"service": "ok", "prospect_map": True, "studio": True})
                return
            if path == "/version" and not post:
                self.output(200, {"version": APP_VERSION})
                return
            if not post and path in STATIC and path != "/studio" and (path != "/" or not s.require_admin):
                self.asset(path)
                return
            session_active = False
            self.current_user = {"id": 0, "username": "admin", "role": "admin", "name": "Admin"}
            if s.live:
                sess_info = self.server.admin_sessions.lookup(self.cookie(ADMIN_COOKIE)) if s.admin_configured else None
                session_active = sess_info is not None
                if sess_info:
                    self.current_user = sess_info
                if path == "/login":
                    self.login(post, session_active)
                    return
                credential = basic("admin", s.admin_password)
                # Existing API clients may send an explicit Basic credential. Browser sessions use the form.
                signed_in = session_active or (
                    s.admin_configured and not self.headers.get("Sec-Fetch-Mode")
                    and match_secret(self.headers.get("Authorization", ""), credential)
                )
                if not signed_in:
                    if path == "/api/state" and not post and not s.require_admin:
                        self.output(200, self.public_workspace())
                    elif not s.admin_configured:
                        raise Rejected(403, "Configure admin sign-in to access prospect records.")
                    elif path in ("/", "/studio") and not post:
                        self.output(303, b"", "text/plain", {"Location": "/login"})
                    else:
                        raise Rejected(401, "Sign in to access prospect records.")
                    return
            if path == "/login" and not post:
                dest = "/studio" if is_studio_only_role(self.current_user) else "/"
                self.output(303, b"", "text/plain", {"Location": dest})
                return
            # Studio Portal static shell & API routes
            if path == "/studio" and not post:
                self.asset("/studio")
                return
            if not post and (st_media := re.fullmatch(r"/api/studio/media/([0-9]{1,16})", path)):
                q = parse_qs(urlsplit(self.path).query, max_num_fields=5)
                file_row = self.server.studio.resolve_media_for_user(int(st_media[1]), self.current_user)
                self.stream_studio_media(file_row, attachment=(q.get("download", ["0"])[0] == "1"))
                return
            if post and (st_up := re.fullmatch(r"/api/studio/media/upload/([0-9]{1,16})", path)):
                if self.headers.get("X-GD-Request") != "1" or self.headers.get("Sec-Fetch-Site") == "cross-site":
                    raise Rejected(403, "Open the Studio portal to upload files.")
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                except ValueError as exc:
                    raise Rejected(400, "Invalid content length.") from exc
                if not 0 < size <= UPLOAD_LIMIT:
                    raise Rejected(413, "Upload exceeds size limit.")
                raw = self.rfile.read(size)
                payload = self.server.studio.save_uploaded_media_bytes(int(st_up[1]), raw, self.current_user)
                self.output(200, payload)
                return
            if path.startswith("/api/studio/"):
                if post and (self.headers.get("X-GD-Request") != "1" or
                             self.headers.get("Sec-Fetch-Site") == "cross-site"):
                    raise Rejected(403, "Open the Studio portal to perform this action.")
                data = self.read_json(4_000_000) if self.command in ("POST", "PATCH", "PUT") else None
                query = parse_qs(urlsplit(self.path).query, max_num_fields=20)
                payload = self.server.studio.route(self.command, path, query, data, self.current_user)
                self.output(200, payload)
                return
            # Enforce strict portal boundary: studio-only roles (editor, supervisor) cannot access Sales CRM routes.
            if is_studio_only_role(self.current_user) and path != "/logout":
                if path == "/" and not post:
                    self.output(303, b"", "text/plain", {"Location": "/studio"})
                    return
                if not (not post and path in STATIC):
                    raise Rejected(403, "Your account is scoped to the Studio production portal (/studio).")
            if path == "/api/credits" or path.startswith("/api/leadfinder/"):
                if post and (self.headers.get("X-GD-Request") != "1" or
                             self.headers.get("Sec-Fetch-Site") == "cross-site"):
                    raise Rejected(403, "Open the dashboard to perform this action.")
                data = self.read_json(64_000) if self.command in ("POST", "PATCH", "PUT") else None
                query = parse_qs(urlsplit(self.path).query, max_num_fields=10)
                try:
                    payload = self.server.people_search.route(self.command, path, query, data)
                except ValueError as exc:
                    raise Rejected(400, str(exc)) from None
                self.output(200, payload)
                return
            if not post:
                if path in STATIC:
                    self.asset(path)
                elif path == "/api/import-jobs":
                    self.output(200, {"jobs": self.desk.import_jobs()})
                elif path == "/api/campaigns/drafts":
                    self.output(200, self.server.campaigns.drafts())
                elif path == "/api/campaigns/bulk":
                    self.output(200, self.server.bulk_campaigns.runs())
                elif path == "/api/campaigns/performance":
                    self.output(200, campaign_metrics.overview(self.desk))
                elif (engagement_path := re.fullmatch(
                        r"/api/campaigns/(bulk/)?([0-9]{1,16})/engagement|/api/contacts/([0-9]{1,16})/engagement", path)):
                    query = parse_qs(urlsplit(self.path).query, max_num_fields=10)
                    bucket = query.get("bucket", [None])[0]
                    if bucket not in (None, "hour", "day"):
                        raise Invalid("Choose hour or day buckets.")
                    bots = query.get("include_bots", ["0"])[0] == "1"
                    try:
                        if engagement_path[3]:
                            with self.desk.db() as db:
                                payload = campaign_metrics.contact_engagement(db, int(engagement_path[3]), include_bots=bots)
                        else:
                            kind = "bulk_run_id" if engagement_path[1] else "campaign_id"
                            payload = campaign_metrics.engagement_for(
                                self.desk, **{kind: int(engagement_path[2])}, bucket=bucket, include_bots=bots)
                    except LookupError:
                        raise Rejected(404, "Campaign was not found.") from None
                    self.output(200, payload)
                elif path == "/api/tracking/settings":
                    import tracking_settings
                    self.output(200, tracking_settings.current(self.desk))
                elif path == "/api/campaigns/bulk/assistant":
                    self.output(200, self.server.bulk_campaigns.assistant_catalog())
                elif path == "/api/campaigns/bulk/domains":
                    self.output(200, self.server.bulk_campaigns.domains())
                elif path == "/api/campaigns/bulk/attachments":
                    self.output(200, self.server.bulk_campaigns.attachments())
                elif (bulk_path := re.fullmatch(r"/api/campaigns/bulk/([0-9]{1,16})", path)):
                    batch = parse_qs(urlsplit(self.path).query, max_num_fields=5).get("batch", ["1"])[0]
                    if not re.fullmatch(r"[1-9][0-9]{0,8}", batch):
                        raise Invalid("Choose a valid batch page.")
                    self.output(200, self.server.bulk_campaigns.report(int(bulk_path[1]), int(batch)))
                elif path == "/api/segments":
                    self.output(200, self.desk.segments())
                elif path == "/api/prospects/views":
                    self.output(200, self.desk.saved_views())
                elif (draft_path := re.fullmatch(r"/api/campaigns/drafts/([0-9]{1,16})", path)):
                    self.output(200, self.server.campaigns.draft(int(draft_path[1])))
                elif (campaign_path := re.fullmatch(r"/api/campaigns/([0-9]{1,16})", path)):
                    cursor = parse_qs(urlsplit(self.path).query, max_num_fields=10).get("before", ["0"])[0]
                    if not re.fullmatch(r"[0-9]{1,16}", cursor):
                        raise Invalid("Choose a valid activity page.")
                    self.output(200, self.server.campaigns.report(int(campaign_path[1]), int(cursor)))
                elif path == "/api/lead-finder":
                    self.output(200, self.server.leads.configuration())
                elif (lead_path := re.fullmatch(r"/api/lead-finder/([0-9]{1,16})(/export)?", path)):
                    run_id = int(lead_path[1])
                    if lead_path[2]:
                        self.output(200, self.server.leads.export(run_id), "text/csv; charset=utf-8",
                                    {"Content-Disposition": 'attachment; filename="business-search.csv"'})
                    else:
                        self.output(200, self.server.leads.report(run_id))
                elif path == "/api/inbox/status":
                    self.output(200, self.desk.mailbox.status())
                elif path == "/api/voice/status":
                    self.output(200, self.desk.voice.status())
                elif path == "/api/voice/numbers":
                    self.output(200, {"numbers": self.desk.voice.list_owned_numbers(Invalid)})
                elif path == "/api/voice/cloudtalk/agents":
                    self.output(200, {"agents": self.desk.voice.list_cloudtalk_agents(Invalid)})
                elif path == "/api/calls":
                    q = parse_qs(urlsplit(self.path).query, max_num_fields=5)
                    cid_raw = q.get("contact_id", [""])[0]
                    cid = int(cid_raw) if re.fullmatch(r"[0-9]{1,12}", cid_raw) else None
                    self.output(200, {"calls": self.desk.voice.list_calls(contact_id=cid, limit=100),
                                      "voice": self.desk.voice.status()})
                elif path == "/api/signature":
                    self.output(200, self.desk.mailbox.signature())
                elif path == "/api/signature/banner":
                    raw, mime, _ = self.desk.mailbox.banner_asset()
                    if not raw:
                        raise Rejected(404, "Banner image not found.")
                    self.output(200, raw, mime, {"Cache-Control": "private, max-age=300"})
                elif path == "/api/pulse":
                    self.output(200, self.desk.pulse())
                elif path == "/api/today":
                    self.output(200, self.desk.today_summary())
                elif path == "/api/tasks":
                    q = parse_qs(urlsplit(self.path).query, max_num_fields=5)
                    pid_raw = q.get("prospect_id", [""])[0]
                    pid = int(pid_raw) if re.fullmatch(r"[0-9]{1,12}", pid_raw) else None
                    inc_done = q.get("all", [""])[0] in ("1", "true")
                    self.output(200, {"tasks": self.desk.list_tasks(prospect_id=pid, include_done=inc_done)})
                elif path == "/api/users":
                    self.output(200, {"users": users.list_users(self.desk), "current_user": self.current_user})
                elif path == "/api/mailboxes":
                    self.output(200, {"mailboxes": self.desk.mailbox.list_mailboxes(), "total_cap": self.desk.mailbox.total_daily_cap()})
                elif path == "/api/appointments/rules":
                    self.output(200, appointments.get_rule(self.desk))
                elif path == "/api/state":
                    self.output(200, {
                        **self.desk.dashboard(), "demo_offer": DEMO_OFFER if not s.live else None,
                        "admin_session": session_active,
                        "current_user": self.current_user,
                    })
                elif re.fullmatch(r"/api/prospects/[0-9]{1,16}", path):
                    self.output(200, self.desk.prospect(int(path.rsplit("/", 1)[-1])))
                elif re.fullmatch(r"/api/thread/[0-9]{1,12}", path):
                    thread = self.desk.thread(int(path.rsplit("/", 1)[-1]))
                    for msg in thread.get("messages", ()):
                        if msg.get("body_html"):
                            msg["body_html"] = "1"
                    self.output(200, thread)
                elif (msg_html := re.fullmatch(r"/api/message/([0-9]{1,16})/html", path)):
                    body_html = self.desk.message_html(int(msg_html[1]))
                    doc = (
                        '<!doctype html><html><head><meta charset="utf-8"><base target="_blank">'
                        "<style>"
                        "html,body{margin:0;padding:0;background:#ffffff;color:#182439;"
                        "font-family:Arial,Helvetica,sans-serif;font-size:14.5px;line-height:1.52;"
                        "font-weight:400;-webkit-font-smoothing:antialiased;overflow-wrap:anywhere;}"
                        "body{padding:20px 24px;}"
                        "p{margin:0 0 12px 0;}p:last-child{margin-bottom:0;}"
                        "a{color:#1746a2;text-decoration:underline;}"
                        "img{max-width:100%;height:auto;border:0;}"
                        "blockquote,.gmail_quote{border-left:3px solid #cbd5e1;margin:12px 0;padding:2px 0 2px 14px;color:#475569;}"
                        "pre{white-space:pre-wrap;font-family:inherit;}"
                        "</style></head><body>"
                        + body_html
                        + "</body></html>"
                    )
                    self.output(200, doc, "text/html; charset=utf-8", email_frame=True)
                else:
                    raise Rejected(404, "Page not found.")
                return
            if self.headers.get("X-GD-Request") != "1" or self.headers.get("Sec-Fetch-Site") == "cross-site":
                raise Rejected(403, "Open the dashboard to perform this action.")
            if path == "/logout" and s.live:
                self.server.admin_sessions.end(self.cookie(ADMIN_COOKIE))
                self.output(200, {"signed_out": True}, extra={"Set-Cookie": secure_cookie(ADMIN_COOKIE, "", 0)})
            elif path == "/api/import-upload":
                self.output(202, self.upload_contacts())
            elif path == "/api/signature":
                self.admin_action(path, self.read_json(6_000_000))
            elif path.startswith("/api/campaigns/bulk/"):
                self.admin_action(path, self.read_json(400_000))
            else:
                self.admin_action(path, self.read_json())
        except Rejected as exc:
            self.output(exc.status, {"error": str(exc)})
        except StudioError as exc:
            self.output(exc.status, {"error": str(exc)})
        except ProviderError as exc:
            headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after is not None else None
            self.output(exc.status, {"error": str(exc), **(exc.detail or {})}, extra=headers)
        except (ValueError, UnicodeError) as exc:
            message = str(exc) if isinstance(exc, (DiscoveryError, Invalid)) else "Request data is invalid."
            self.output(400, {"error": message})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except Exception as exc:
            print(f"Request failed ({type(exc).__name__})", flush=True)
            self.output(500, {"error": "The request could not be completed."})

    def public_workspace(self):
        return {
            "mode": "locked", "business": self.settings.business, "timezone": self.settings.timezone.key,
            "admin_configured": self.settings.admin_configured,
            "channels": {"email": False, "sms": False}, "ai_ready": False,
            "payments_ready": False, "open_tracking": False,
            "totals": dict.fromkeys(("sent", "opened", "replies", "booked", "paid", "review"), 0),
            "lists": [], "campaigns": [], "inbox": [], "slots": [],
        }

    def asset(self, path):
        filename, mime = STATIC[path]
        file_path = ROOT / "static" / filename
        entry = STATIC_CACHE.get(path, file_path, mime)
        if path in ("/", "/studio"):
            cache_control = "no-store"
        elif path.endswith(".woff2"):
            cache_control = "public, max-age=86400"
        else:
            cache_control = "public, max-age=0, must-revalidate"
        if path not in ("/", "/studio"):
            inm = self.headers.get("If-None-Match", "")
            if inm:
                tags = {part.strip().removeprefix("W/") for part in inm.split(",")}
                if entry["etag"] in tags or "*" in tags:
                    self.send_response(304)
                    self.send_header("ETag", entry["etag"])
                    self.send_header("Vary", "Accept-Encoding")
                    self._send_security_headers(cache_control)
                    self.end_headers()
                    return
        headers = {"ETag": entry["etag"], "Vary": "Accept-Encoding"}
        if path == "/sample.csv":
            headers["Content-Disposition"] = 'attachment; filename="customer-list-template.csv"'
        use_gzip = entry["gz"] is not None and self._accepts_gzip()
        payload = entry["gz"] if use_gzip else entry["raw"]
        if use_gzip:
            headers["Content-Encoding"] = "gzip"
        self.output(200, payload, mime, headers, cache_control=cache_control, compress=False)

    def serve_static_file(self, filename, mime):
        file_path = ROOT / "static" / filename
        if not file_path.is_file():
            raise Rejected(404, "Page not found.")
        self.output(200, file_path.read_bytes(), mime, cache_control="no-store")

    def stream_studio_media(self, file_row, attachment=False):
        backend = file_row.get("storage_backend", "local")
        mime = file_row.get("mime_type") or "application/octet-stream"
        orig_name = re.sub(r'[^a-zA-Z0-9._ -]', "_", file_row.get("original_name") or "file")[:120]
        if backend == "external" and file_row.get("external_url"):
            self.output(302, b"", "text/plain", {"Location": file_row["external_url"]})
            return
        if backend == "s3":
            url = self.server.studio.media.presign_download(file_row["storage_key"], orig_name, attachment=attachment)
            if not url:
                raise Rejected(503, "Object storage is not configured.")
            self.output(302, b"", "text/plain", {"Location": url})
            return
        total = self.server.studio.media.local_size(file_row["storage_key"])
        if total is None:
            raise Rejected(404, "Media file is missing from storage.")
        extra = {"Accept-Ranges": "bytes"}
        if attachment:
            extra["Content-Disposition"] = f'attachment; filename="{orig_name}"'
        rng = parse_range_header(self.headers.get("Range", ""), total)
        if rng is not None:
            start, end = rng
            # Cap single range chunk to 8 MB for smooth seeking
            end = min(end, start + 8 * 1024 * 1024 - 1)
            chunk = self.server.studio.media.read_local_slice(file_row["storage_key"], start, end - start + 1)
            extra["Content-Range"] = f"bytes {start}-{end}/{total}"
            self.output(206, chunk, mime, extra, cache_control="private, max-age=60", compress=False)
            return
        data = self.server.studio.media.read_local_slice(file_row["storage_key"], 0, total)
        self.output(200, data, mime, extra, cache_control="private, max-age=60", compress=False)

    def admin_action(self, path, data):
        desk = self.desk
        result = {"ok": True}
        if path == "/api/prospects":
            result = desk.prospect_map(data)
        elif path == "/api/prospects/create":
            result = desk.create_prospect(data)
        elif path == "/api/prospects/update":
            result = desk.update_prospect(data)
        elif path == "/api/prospects/delete":
            result = desk.delete_prospects(data.get("ids") or ([data.get("prospect_id")] if data.get("prospect_id") else []))
        elif path == "/api/prospects/bulk":
            result = desk.bulk_prospect_action(data)
        elif path == "/api/prospects/export":
            csv_body = desk.export_prospects_csv(data)
            self.output(200, csv_body, "text/csv; charset=utf-8",
                        {"Content-Disposition": 'attachment; filename="prospects-export.csv"'})
            return
        elif path == "/api/pipeline/board":
            result = desk.pipeline_board(data)
        elif path == "/api/tasks/create":
            result = desk.create_task(data)
        elif path == "/api/tasks/toggle":
            result = desk.toggle_task(data)
        elif path == "/api/tasks/delete":
            result = desk.delete_task(data)
        elif path == "/api/discover/save":
            result = desk.save_discovered_emails(data)
        elif path == "/api/inbox/draft-reply":
            cid = number(data, "contact_id")
            intent = field({"intent": "book", **data}, "intent", 30)
            instr = field(data, "instruction", 400, False)
            result = draft_reply_ai(desk, cid, intent=intent, instruction=instr)
        elif path == "/api/calls/brief":
            pid = number(data, "prospect_id")
            result = call_brief_ai(desk, pid)
        elif path == "/api/users/create":
            if self.current_user.get("role") != "admin":
                raise Rejected(403, "Only workspace admins can manage team members.")
            result = users.create_user(desk, data, field, address_for, Invalid)
            if (data.get("role") or "").lower() == "supervisor" and result.get("id"):
                with desk.db(True) as db:
                    on_new_supervisor_created(db, result["id"])
        elif path == "/api/users/update":
            if self.current_user.get("role") != "admin":
                raise Rejected(403, "Only workspace admins can manage team members.")
            result = users.update_user(desk, data, field, number, address_for, Invalid)
        elif path == "/api/users/delete":
            if self.current_user.get("role") != "admin":
                raise Rejected(403, "Only workspace admins can manage team members.")
            result = users.delete_user(desk, data, number, Invalid)
        elif path == "/api/mailboxes/save":
            result = desk.mailbox.save_mailbox(data, address_for, field, number, Invalid)
        elif path == "/api/mailboxes/delete":
            result = desk.mailbox.delete_mailbox(data, number, Invalid)
        elif path == "/api/mailboxes/check-dns":
            result = desk.mailbox.check_mailbox_dns(data, number, Invalid)
        elif path == "/api/appointments/rules":
            result = appointments.save_rule(desk, data, field, number, Invalid)
        elif path == "/api/appointments/generate":
            result = appointments.generate_slots(desk, data if data else None, field, number, Invalid)
        elif path == "/api/prospects/views":
            result = desk.save_view(data)
        elif path == "/api/segments":
            result = desk.save_segment(data)
        elif path == "/api/segments/delete":
            result = desk.delete_segment(data)
        elif path == "/api/segments/preview":
            result = self.server.campaigns.segment_preview(data)
        elif path == "/api/prospect-graph":
            result = desk.prospect_graph(data)
        elif path.startswith("/api/lead-finder/"):
            leads = self.server.leads
            tasks = {
                "search": leads.start, "enrich": leads.enrich, "quote": lambda data: leads.enrich(data, quote_only=True),
                "cancel": leads.cancel, "resume": leads.resume, "save": leads.save,
            }
            action = tasks.get(path.rsplit("/", 1)[-1])
            if action is None:
                raise Rejected(404, "Page not found.")
            result = action(data)
        elif path == "/api/prospects/stage":
            result = desk.prospect_stage(data)
        elif path == "/api/prospects/call":
            result = desk.prospect_call(data)
        elif path == "/api/prospects/permission":
            result = desk.prospect_permission(data)
        elif path == "/api/territory":
            result = desk.territory(data)
        elif path == "/api/territory/prospects":
            result = desk.territory_prospects(data)
        elif path == "/api/mission":
            result = desk.update_mission(data)
        elif path == "/api/import":
            result = desk.import_csv(data)
        elif path == "/api/batch":
            result = desk.recipient_batch(data)
        elif path == "/api/campaigns/suggest":
            if not self.server.campaign_ai_limit.acquire(blocking=False):
                raise Rejected(429, "A draft is being generated. Try again in a moment.")
            try:
                result = self.server.campaigns.suggest(data)
            finally:
                self.server.campaign_ai_limit.release()
        elif path.startswith("/api/campaigns/bulk/"):
            bulk = self.server.bulk_campaigns
            action = path.removeprefix("/api/campaigns/bulk/")
            if action in {"suggest", "assistant"}:
                if not self.server.campaign_ai_limit.acquire(blocking=False):
                    raise Rejected(429, "Another AI draft is in progress. Try again shortly.")
                try:
                    result = bulk.assist(data) if action == "assistant" else bulk.suggest(data)
                finally:
                    self.server.campaign_ai_limit.release()
            elif action in {
                "preview", "schedule", "control", "requeue", "audience",
                "domains/save", "domains/verify", "domains/delete",
                "attachments/google-doc", "attachments/upload",
                "attachments/toggle", "attachments/refresh", "attachments/delete",
            }:
                result = {
                    "preview": bulk.preview,
                    "schedule": bulk.schedule,
                    "control": bulk.control,
                    "requeue": bulk.requeue,
                    "audience": bulk.audience_preview,
                    "domains/save": bulk.save_domain,
                    "domains/verify": bulk.verify_domain,
                    "domains/delete": bulk.delete_domain,
                    "attachments/google-doc": bulk.attach_google_doc,
                    "attachments/upload": bulk.attach_upload,
                    "attachments/toggle": bulk.toggle_attachment,
                    "attachments/refresh": bulk.refresh_attachment,
                    "attachments/delete": bulk.delete_attachment,
                }[action](data)
            else:
                raise Rejected(404, "Bulk campaign action not found.")
        elif path.startswith("/api/campaigns/"):
            campaigns = self.server.campaigns
            action = {"draft": campaigns.save_draft, "delete-draft": campaigns.delete_draft,
                      "contacts": campaigns.contact_page, "preview": campaigns.preview, "test": campaigns.test_send,
                      "launch": campaigns.launch, "cancel": campaigns.cancel,
                      "split-drafts": campaigns.split_drafts}.get(path.rsplit("/", 1)[-1])
            if action is None:
                raise Rejected(404, "Action not found.")
            result = action(data)
        elif path == "/api/discover":
            urls = target(field(data, "websites", 3000))
            if not self.server.discovery_limit.acquire(blocking=False):
                raise Rejected(429, "A contact scan is already running. Try again after it finishes.")
            try:
                result = discover(urls, data.get("include_named") is True, desk.known_emails)
            finally:
                self.server.discovery_limit.release()
        elif path == "/api/draft":
            result = desk.draft(data)
        elif path == "/api/plan":
            result = desk.plan(data)
        elif path == "/api/launch":
            result = desk.launch(data)
        elif path == "/api/pause":
            desk.pause_campaign(data)
        elif path == "/api/reply":
            desk.manual(data)
        elif path == "/api/phones":
            result = sms_center.directory(desk, data)
        elif path == "/api/phones/summary":
            result = sms_center.summary(desk, data)
        elif path == "/api/phones/consent":
            result = sms_center.record_consent(desk, data)
        elif path == "/api/inbox/lookup-phone":
            result = sms_center.lookup(desk, data)
        elif path == "/api/inbox/compose-sms":
            result = sms_center.compose(desk, data)
        elif path == "/api/inbox/compose":
            result = desk.compose_email(data)
        elif path == "/api/inbox/lookup":
            result = desk.lookup_email_recipient(data.get("email") or data.get("to") or "")
        elif path == "/api/tracking/settings":
            import tracking_settings
            result = tracking_settings.save(desk, data, Invalid)
        elif path == "/api/tracking/check-domain":
            import tracking_settings
            result = tracking_settings.check_domain(desk, field(data, "domain", 300))
        elif path == "/api/tracking/campaign":
            import tracking_settings
            result = tracking_settings.set_campaign(desk, data.get("kind"), data.get("id"), data, Invalid)
        elif path == "/api/inbox/config":
            result = desk.mailbox.save_config(data, address_for, field, number, Invalid)
        elif path == "/api/inbox/disconnect":
            result = desk.mailbox.disconnect()
        elif path == "/api/inbox/test":
            result = desk.mailbox.test_connection()
        elif path == "/api/inbox/sync":
            result = desk.mailbox.sync_inbox(limit=50, refresh_html=True)
        elif path == "/api/inbox/status":
            result = desk.set_lead_status(data)
        elif path == "/api/inbox/contact-phone":
            result = desk.set_contact_phone(data)
        elif path == "/api/inbox/forward":
            result = desk.forward_email(data)
        elif path == "/api/inbox/classify":
            result = desk.classify_inbox({**data, "force": True})
        elif path == "/api/inbox/classify-all":
            result = desk.classify_inbox({"force": data.get("force") is True})
        elif path == "/api/voice/config":
            result = desk.voice.save_config(data, field, Invalid)
        elif path == "/api/voice/cloudtalk/config":
            result = desk.voice.save_cloudtalk_config(data, field, Invalid)
        elif path == "/api/voice/cloudtalk/sync":
            result = desk.voice.sync_cloudtalk_calls(limit=40)
        elif path == "/api/voice/disconnect":
            result = desk.voice.disconnect()
        elif path == "/api/voice/numbers/search":
            result = desk.voice.search_available_numbers(data, Invalid)
        elif path == "/api/voice/numbers/buy":
            result = desk.voice.buy_number(data, Invalid)
        elif path == "/api/calls/start":
            result = desk.voice.start_call(data, field, number, Invalid)
        elif path == "/api/calls/update":
            result = desk.voice.update_call(data, field, number, Invalid)
        elif path == "/api/signature":
            result = desk.mailbox.save_signature(data, field, Invalid)
        elif path == "/api/suppress":
            desk.suppress_contact(number(data, "contact_id"))
        elif path == "/api/slot":
            desk.add_slot(read_date(field(data, "starts", 40)))
        elif path == "/api/remove-slot":
            desk.remove_slot(number(data, "slot_id"))
        elif path == "/api/demo/reply" and not self.settings.live:
            contact = desk.thread(number(data, "contact_id"))["contact"]
            desk.receive(contact["channel"], contact["address"], field(data, "body", 4000),
                         "demo:" + uuid.uuid4().hex)
        elif path == "/api/demo/open" and not self.settings.live:
            desk.demo_open(number(data, "message_id"), click=data.get("click") is True)
        else:
            raise Rejected(404, "Action not found.")
        self.output(200, result)

    def upload_contacts(self):
        if self.headers.get_content_type() != "text/csv":
            raise Rejected(415, "Choose a CSV file.")
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= UPLOAD_LIMIT:
            raise Rejected(413, "Choose a CSV up to 250 MB.")
        consent_confirmed = self.headers.get("X-GD-Consent") == "1"
        name = field({"list_name": unquote(self.headers.get("X-GD-List", ""))}, "list_name", 80)
        if any(c in name for c in "\r\n\x00"):
            raise Invalid("Use a single line for the list name.")
        if not self.server.upload_limit.acquire(blocking=False):
            raise Rejected(429, "An upload is already in progress. Try again after it finishes.")
        folder = self.desk.uploads
        job_id = uuid.uuid4().hex
        path = folder / (job_id + ".csv")
        temporary = None
        try:
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            with tempfile.NamedTemporaryFile(dir=folder, suffix=".part", delete=False) as output:
                temporary = Path(output.name).resolve()
                remaining = size
                while remaining:
                    block = self.rfile.read(min(remaining, 1024 * 1024))
                    if not block:
                        raise Rejected(400, "The upload ended before the whole file arrived.")
                    output.write(block)
                    remaining -= len(block)
            temporary.replace(path)
            self.desk.register_upload(job_id, name, size, consent_confirmed=consent_confirmed)
        except Exception:
            if temporary:
                temporary.unlink(missing_ok=True)
            path.unlink(missing_ok=True)
            raise
        finally:
            self.server.upload_limit.release()
        return {"job_id": job_id}

    def bulk_unsubscribe(self, token, post):
        if not post:
            self.public_page(
                "Unsubscribe from GD Enhance marketing emails",
                '<p>Click below to opt out and stop receiving marketing emails from GD Enhance.</p>'
                '<form method="post"><button name="List-Unsubscribe" value="One-Click">Confirm unsubscribe</button></form>',
            )
            return
        mime = self.headers.get_content_type()
        if mime == "application/x-www-form-urlencoded":
            values = parse_qs(self.read_body(mime, 3000).decode("ascii"), max_num_fields=3)
            confirmed = values.get("List-Unsubscribe") == ["One-Click"]
        elif mime == "multipart/form-data":
            content_type = str(self.headers["Content-Type"])
            if "\r" in content_type or "\n" in content_type:
                raise Invalid("The unsubscribe request is invalid.")
            message = BytesParser(policy=policy.default).parsebytes(
                b"Content-Type: " + content_type.encode("ascii") + b"\r\n\r\n" + self.read_body(mime, 3000),
            )
            confirmed = any(part.get_param("name", header="content-disposition") == "List-Unsubscribe"
                            and part.get_payload(decode=True) == b"One-Click" for part in message.iter_parts())
        else:
            raise Rejected(415, "Unexpected unsubscribe request content type.")
        if not confirmed or not self.server.bulk_campaigns.unsubscribe(token):
            raise Rejected(404, "This unsubscribe link is unavailable.")
        self.public_page("You’re unsubscribed", "<p>You will no longer receive marketing emails.</p>")

    def public_link(self, kind, token, post):
        s = self.settings
        desk = self.desk
        if kind == "pay":
            if not s.payments_ready or not desk.payment_link(token):
                raise Rejected(404, "This payment link is unavailable.")
            if not post and s.live:
                target = s.stripe_link + "?" + urlencode({"client_reference_id": token})
                self.output(303, b"", "text/plain", {"Location": target})
            elif post and not s.live:
                desk.record_payment(token, "demo-" + token, 0, "usd")
                self.public_page("Test payment recorded", "<p>The demo did not collect payment.</p>")
            elif not post:
                self.public_page("Test payment",
                                 '<p>Record a simulated payment.</p><form method="post"><button>Simulate payment</button></form>')
            else:
                raise Rejected(405, "Open the payment link in your browser.")
            return
        try:
            slot_id = None
            if post:
                form = parse_qs(self.read_body("application/x-www-form-urlencoded", 1024).decode(), max_num_fields=4)
                slot_id = number({"slot": int(form.get("slot", ["0"])[0])}, "slot")
            booked, slots = desk.booking_view(token, slot_id)
        except Invalid as exc:
            self.public_page("Appointment booking", f"<p>{html.escape(str(exc))}</p>"
                             '<p><a href="">See available times</a></p>', status=400)
            return
        def local(stamp):
            return datetime.fromtimestamp(stamp, s.timezone).strftime("%a, %b %d at %I:%M %p %Z")
        if booked:
            content = (
                f"<p>{local(booked)}</p>"
                f'<p><a class="button primary" href="/book/{html.escape(token)}/invite.ics">Add to Calendar (.ics)</a></p>'
            )
            title = "Appointment confirmed"
        else:
            title = "Choose a time"
            content = "".join(f'<form method="post"><button name="slot" value="{x["id"]}">{local(x["starts"])}</button></form>'
                              for x in slots)
            content = content or "<p>All available times are booked. Reply to your original message for help.</p>"
        self.public_page(title, content)

    def public_page(self, title, content, status=200, *, extra=None, auth_layout=False):
        business = html.escape(self.settings.business)
        mode = " · Demo" if not self.settings.live else ""
        if auth_layout:
            main = f"""<main class="auth-shell">
                <section class="login-page">
                    <div class="login-brand"><span class="monogram" aria-hidden="true"><span class="icon i-orbit"></span></span>{business}</div>
                    <h1>{title}</h1>{content}
                </section>
                <div class="login-art" aria-hidden="true"><canvas data-orbit></canvas></div>
            </main>"""
        else:
            main = f'<main class="public-page panel"><p class="eyebrow">{business}{mode}</p><h1>{title}</h1>{content}</main>'
        self.output(status, f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport"
            content="width=device-width,initial-scale=1"><meta name="theme-color" content="#f6f6f7">
            <title>{title}</title><script src="/theme-init.js"></script><link rel="icon" type="image/svg+xml" href="/favicon.svg"><link rel="icon" href="/favicon.ico" sizes="32x32"><link rel="stylesheet" href="/style.css">
            <link rel="stylesheet" href="/workspace-brand.css"><link rel="stylesheet" href="/app.css">{main}</html>""",
            "text/html; charset=utf-8", extra)

    def webhook(self, path):
        s, desk = self.settings, self.desk
        if path in ("/webhooks/twilio", "/webhooks/twilio/status") and s.sms_ready:
            form = self.read_body("application/x-www-form-urlencoded", 65_536).decode()
            data = parse_qs(form, keep_blank_values=True, max_num_fields=400)
            signature = twilio_signature(s.base_url + self.path, data, s.twilio_token)
            if not match_secret(self.headers.get("X-Twilio-Signature", ""), signature):
                raise Rejected(403, "Twilio signature did not match.")
            values = {key: items[0] for key, items in data.items()}
            if field(values, "AccountSid", 50) != s.twilio_sid:
                raise Rejected(403, "Twilio account did not match.")
            reported_service = field(values, "MessagingServiceSid", 50, False)
            if reported_service and reported_service != s.twilio_service:
                raise Rejected(403, "Messaging service did not match.")
            if path.endswith("/status"):
                status = values.get("MessageStatus") or values.get("SmsStatus", "")
                if status in ("delivered", "undelivered", "failed"):
                    cursor = parse_qs(urlsplit(self.path).query, max_num_fields=5).get("id", [""])[0]
                    code = values.get("ErrorCode", "")
                    detail = f"Twilio error {code}" if re.fullmatch(r"[0-9]{1,8}", code) else ""
                    desk.delivery_event("sms", field(values, "MessageSid", 80),
                                        address_for("sms", field(values, "To", 40)),
                                        "delivered" if status == "delivered" else "failed", detail,
                                        local_id=int(cursor) if re.fullmatch(r"[0-9]{1,16}", cursor) else 0)
            else:
                desk.receive("sms", address_for("sms", field(values, "From", 40)), values.get("Body", "")[:4000],
                             "sms:" + field(values, "MessageSid", 80), values.get("OptOutType", ""))
            self.output(200, "<Response/>", "application/xml")
        elif path in ("/webhooks/twilio/voice", "/webhooks/twilio/voice-status") and desk.voice.twilio_connected:
            form = self.read_body("application/x-www-form-urlencoded", 65_536).decode()
            data = parse_qs(form, keep_blank_values=True, max_num_fields=400)
            creds = desk.voice._creds()
            signature = twilio_signature(s.base_url + self.path, data, creds["auth_token"])
            if not match_secret(self.headers.get("X-Twilio-Signature", ""), signature):
                raise Rejected(403, "Twilio signature did not match.")
            values = {key: items[0] for key, items in data.items()}
            if field(values, "AccountSid", 50) != creds["account_sid"]:
                raise Rejected(403, "Twilio account did not match.")
            if path.endswith("/voice-status"):
                desk.voice.handle_voice_status(values)
                self.output(200, "<Response/>", "application/xml")
            else:
                twiml = desk.voice.handle_inbound_voice(values)
                self.output(200, twiml, "application/xml")
        elif path in ("/webhooks/postmark/inbound", "/webhooks/postmark/events") and s.email_ready:
            self.authorize(basic("postmark", s.postmark_secret))
            data = self.read_json(limit=12_000_000)
            if path.endswith("/inbound"):
                self.postmark_inbound(data)
            elif data.get("MessageStream") == s.email_stream:
                self.postmark_event(data)
            self.output(200, {"ok": True})
        elif path == "/webhooks/stripe" and s.payments_ready:
            self.stripe_event()
            self.output(200, {"ok": True})
        else:
            raise Rejected(404, "Webhook is unavailable.")

    def postmark_event(self, data):
        s = self.settings
        kind = data.get("RecordType")
        event = ""
        detail, suppress = "", False
        if kind == "Delivery":
            event = "delivered"
        elif kind in ("Open", "Click"):
            # Mail sent before our own engine was switched on still reports through Postmark.
            metadata = data.get("Metadata")
            local = metadata.get("crm_id") if isinstance(metadata, dict) else None
            if isinstance(local, str) and re.fullmatch(r"[0-9]{1,16}", local):
                received = data.get("ReceivedAt")
                try:
                    at = int(datetime.fromisoformat(str(received).replace("Z", "+00:00")).timestamp())
                except ValueError:
                    at = None
                self.desk.tracking.record_external(
                    int(local), "open" if kind == "Open" else "click", at=at,
                    url=str(data.get("OriginalLink") or "")[:2000], user_agent=str(data.get("UserAgent") or "")[:300])
            return
        elif kind == "Bounce":
            event, detail = "bounced", "Email bounced"
            suppress = data.get("Inactive") is True or data.get("Type") == "HardBounce"
        elif kind == "SpamComplaint":
            event, detail, suppress = "bounced", "Spam complaint", True
        elif kind == "SubscriptionChange" and data.get("SuppressSending") is True:
            reason = data.get("SuppressionReason")
            if reason in ("SpamComplaint", "HardBounce"):
                event, detail = "bounced", "Spam complaint" if reason == "SpamComplaint" else "Email hard bounced"
            else:
                event, detail = "opted_out", "Contact opted out"
            suppress = True
        if not event:
            return
        raw_address = data.get("Recipient") or data.get("Email") or ""
        address = address_for("email", raw_address) if isinstance(raw_address, str) and raw_address else ""
        provider_id = field({"id": data.get("MessageID") or ""}, "id", 80, False)
        metadata = data.get("Metadata")
        local = metadata.get("crm_id") if isinstance(metadata, dict) else None
        self.desk.delivery_event("email", provider_id, address, event, detail, suppress=suppress,
                                 local_id=int(local) if isinstance(local, str) and re.fullmatch(r"[0-9]{1,16}", local) else 0)

    def postmark_inbound(self, data):
        sender = data.get("FromFull")
        if not isinstance(sender, dict):
            raise Invalid("Missing inbound sender.")
        address = address_for("email", field(sender, "Email", 254))
        headers = {str(x.get("Name", "")).lower(): str(x.get("Value", "")).lower()
                   for x in data.get("Headers", []) if isinstance(x, dict)}
        automated = (headers.get("auto-submitted", "no") != "no"
                     or headers.get("precedence", "") in {"bulk", "junk", "list"}
                     or "list-id" in headers
                     or address.split("@")[0] in {"mailer-daemon", "postmaster", "no-reply", "noreply"})
        body = data.get("StrippedTextReply") or data.get("TextBody") or ""
        if not isinstance(body, str):
            raise Invalid("Invalid inbound email text.")
        # A plain-text blank or an attachment-only message is available for human review.
        message_id = field(data, "MessageID", 80)
        self.desk.receive("email", address, body[:8000].strip(), "email:" + message_id, automated=automated)

    def stripe_event(self):
        s = self.settings
        raw = self.read_body("application/json", 1_000_000)
        parts = self.headers.get("Stripe-Signature", "").split(",")
        stamp = next((x[2:] for x in parts if x.startswith("t=")), "")
        if not re.fullmatch(r"[0-9]{1,12}", stamp) or abs(now() - int(stamp)) > 300:
            raise Rejected(403, "Stripe timestamp did not match.")
        signed = hmac.new(s.stripe_secret.encode(), stamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
        if not any(match_secret(x[3:], signed) for x in parts if x.startswith("v1=")):
            raise Rejected(403, "Stripe signature did not match.")
        data = json.loads(raw)
        if data.get("type") not in {"checkout.session.completed", "checkout.session.async_payment_succeeded"}:
            return
        session = data["data"]["object"]
        if session.get("payment_link") != s.stripe_link_id or session.get("payment_status") != "paid":
            return
        ref = session.get("client_reference_id")
        if isinstance(ref, str) and re.fullmatch(r"[a-zA-Z0-9_-]{32}", ref):
            self.desk.record_payment(ref, field(session, "id", 128),
                                     number(session, "amount_total", 0), field(session, "currency", 3))


def worker(desk, stop):
    from unibox import classify_pending_contacts
    recovered, next_send, next_ai_tag = 0, 0.0, 0.0
    while not stop.is_set():
        try:
            now_mono = time.monotonic()
            if now_mono >= recovered:
                desk.recover_stale()
                recovered = now_mono + 30
            classified = desk.process_inbound()
            desk.tracking_nightly()
            if now_mono >= next_ai_tag:
                if classify_pending_contacts(desk, limit=3):
                    classified = True
                    next_ai_tag = now_mono + 2
                else:
                    next_ai_tag = now_mono + 8
            dispatched = False
            if now_mono >= next_send:
                dispatched = desk.dispatch()
                if dispatched:
                    next_send = now_mono + (1.25 if desk.s.live else 0.1)
            stop.wait(0.1 if classified or dispatched else 0.4)
        except Exception as exc:
            print(f"Worker failed ({type(exc).__name__}); will check queue again.", flush=True)
            stop.wait(1)


def import_worker(desk, stop):
    while not stop.is_set():
        try:
            if not desk.process_import(stop):
                stop.wait(0.65)
        except Exception as exc:
            print(f"Import worker failed ({type(exc).__name__}); will check again.", flush=True)
            stop.wait(1)


def prospect_index_worker(desk, stop):
    with desk.db() as db:
        is_ready = prospect_scale.ready(db)
    if not is_ready:
        started = time.monotonic()
        print("Building the prospect read models in background batches.", flush=True)
        with desk.bulk_writer() as db:
            while not stop.is_set():
                try:
                    if not prospect_scale.backfill_step(desk, connection=db):
                        print(f"Prospect read models ready in {time.monotonic() - started:.1f} seconds.", flush=True)
                        break
                    stop.wait(0.02)
                except Exception as exc:
                    print(f"Prospect backfill will retry ({type(exc).__name__}).", flush=True)
                    stop.wait(3)
    if not stop.is_set():
        try:
            t0 = time.monotonic()
            with desk.db() as db:
                prospect_scale.warm_caches(db)
            print(f"Prospect caches warm in {time.monotonic() - t0:.2f}s.", flush=True)
        except Exception as exc:
            print(f"Prospect cache warmup skipped ({type(exc).__name__}).", flush=True)
    if not stop.is_set():
        try:
            with desk.db() as db:
                has_idx = db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='index' AND name='contacts_phone'"
                ).fetchone()
            if not has_idx:
                with desk.db(True) as db:
                    db.execute("CREATE INDEX IF NOT EXISTS contacts_phone ON contacts(phone) WHERE phone != ''")
        except Exception:
            pass


def lead_worker(leads, stop):
    while not stop.is_set():
        try:
            stop.wait(0.18 if leads.step() else 0.7)
        except Exception as exc:
            print(f"Lead Finder worker failed ({type(exc).__name__}); will check again.", flush=True)
            stop.wait(1)


def bulk_worker(bulk, stop):
    recovered = 0
    while not stop.is_set():
        try:
            if time.monotonic() >= recovered:
                bulk.recover(now())
                recovered = time.monotonic() + 20
            stop.wait(0.01 if bulk.dispatch() else 0.1)
        except Exception as exc:
            print(f"Bulk email worker failed ({type(exc).__name__}); will check again.", flush=True)
            stop.wait(2)


def bulk_feedback_worker(bulk, stop):
    while not stop.is_set():
        try:
            bulk.receive_feedback()
        except Exception as exc:
            bulk.last_feedback = 0
            print(f"SES feedback is unavailable ({type(exc).__name__}); will check again.", flush=True)
            stop.wait(5)


def imap_worker(desk, stop):
    while not stop.is_set():
        try:
            if desk.mailbox.imap_ready or any(m["enabled"] for m in desk.mailbox.list_mailboxes()):
                res = desk.mailbox.sync_all_inboxes(limit=50)
                if res.get("synced"):
                    desk.bump_event("imap")
                stop.wait(desk.s.imap_sync_interval)
            else:
                stop.wait(5)
        except Exception as exc:
            print(f"Inbox sync failed ({type(exc).__name__}); will check again.", flush=True)
            stop.wait(15)


def studio_automation_worker(studio, stop):
    while not stop.is_set():
        try:
            fired = studio.step_automations()
            stop.wait(1.0 if fired else 5.0)
        except Exception as exc:
            print(f"Studio automation worker failed ({type(exc).__name__}); will check again.", flush=True)
            stop.wait(5)


def main():
    settings = load_settings()
    desk = Desk(settings, Providers(settings))
    if not settings.live:
        from demo_data import seed_if_empty
        seeded = seed_if_empty(desk)
        if seeded:
            print(f"Loaded {seeded} sample prospects across the United States and Canada.", flush=True)
    stop = threading.Event()
    with CRMHTTPServer((settings.host, settings.port), Handler) as server:
        server.desk = desk
        server.campaigns = Campaigns(desk)
        server.bulk_campaigns = BulkCampaigns(desk)
        server.leads = LeadFinder(desk)
        server.people_search = PeopleSearch(desk)
        server.studio = StudioService(desk)
        if not settings.live:
            st_seeded = server.studio.seed_demo_if_empty()
            if st_seeded:
                print(f"Loaded {st_seeded} sample Studio production tasks at {settings.base_url}/studio.", flush=True)
        server.people_search.jobs.recover()
        server.leads.recover()
        server.admin_sessions = SessionStore(desk, SESSION_SECONDS)
        server.discovery_limit = threading.BoundedSemaphore(1)
        server.campaign_ai_limit = threading.BoundedSemaphore(1)
        server.upload_limit = threading.BoundedSemaphore(1)
        threads = [threading.Thread(target=target, args=(desk, stop), daemon=True)
                   for target in (worker, import_worker, prospect_index_worker)]
        threads.extend(threading.Thread(target=lead_worker, args=(jobs, stop), daemon=True)
                       for jobs in (server.leads, server.people_search.jobs, server.people_search.enrichment))
        threads.append(threading.Thread(target=bulk_worker, args=(server.bulk_campaigns, stop), daemon=True))
        threads.append(threading.Thread(target=studio_automation_worker, args=(server.studio, stop), daemon=True))
        if settings.live:
            threads.append(threading.Thread(target=imap_worker, args=(desk, stop), daemon=True))
        if settings.live and settings.ses_region and settings.ses_event_queue and settings.ses_topic:
            threads.append(threading.Thread(target=bulk_feedback_worker, args=(server.bulk_campaigns, stop), daemon=True))
        for thread in threads:
            thread.start()
        print(f"GD Enhance Consultant Team · {'live' if settings.live else 'demo'} · {settings.base_url}", flush=True)
        try:
            server.serve_forever(poll_interval=0.25)
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            for thread in threads:
                thread.join(timeout=22)


if __name__ == "__main__":
    try:
        main()
    except Invalid as err:
        raise SystemExit(str(err)) from err
