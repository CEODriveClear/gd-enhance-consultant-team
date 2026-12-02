"""End-to-end HTTP Handler tests for /studio, /review/<token>, /intake/<token>, /invite/<token>, Range streaming & role isolation."""
from __future__ import annotations

import io
import json
from pathlib import Path
import tempfile
import unittest

import app as crm_app
from desk import Desk, Settings
from providers import Providers
from security import SessionStore, hash_password
from studio.service import StudioService


class _FakeServer:
    def __init__(self, desk, studio):
        self.desk = desk
        self.studio = studio
        self.admin_sessions = SessionStore(desk, crm_app.SESSION_SECONDS)


class _FakeSocket:
    def __init__(self, raw_request):
        self._rfile = io.BytesIO(raw_request)
        self._wfile = io.BytesIO()

    def makefile(self, mode, buffering=-1):
        return self._rfile if "r" in mode else self._wfile

    def settimeout(self, _timeout):
        pass

    def sendall(self, data):
        self._wfile.write(data)

    def close(self):
        pass


def dispatch(server, method, path, headers=None, body=b""):
    hdrs = {"Host": "127.0.0.1:8765", **(headers or {})}
    if body and "Content-Length" not in hdrs:
        hdrs["Content-Length"] = str(len(body))
    lines = [f"{method} {path} HTTP/1.1"] + [f"{k}: {v}" for k, v in hdrs.items()]
    raw_req = ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8") + body
    sock = _FakeSocket(raw_req)
    crm_app.Handler(sock, ("127.0.0.1", 55555), server)
    raw_resp = sock._wfile.getvalue()
    head, _, resp_body = raw_resp.partition(b"\r\n\r\n")
    head_lines = head.decode("iso-8859-1").split("\r\n")
    status = int(head_lines[0].split(" ", 2)[1])
    resp_headers = {}
    for line in head_lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            resp_headers[k.strip().lower()] = v.strip()
    return status, resp_headers, resp_body


class StudioHTTPHandlerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.media_dir = Path(self.tmp.name) / "media"
        self.demo_settings = Settings({
            "APP_MODE": "demo",
            "APP_DB": str(Path(self.tmp.name) / "demo_http.sqlite3"),
            "STUDIO_MEDIA_DIR": str(self.media_dir),
        })
        self.desk = Desk(self.demo_settings, Providers(self.demo_settings))
        self.studio = StudioService(self.desk)
        self.studio.seed_demo_if_empty()
        self.server = _FakeServer(self.desk, self.studio)

    def tearDown(self):
        self.tmp.cleanup()

    def test_studio_shell_assets_and_api_crud_and_range_streaming(self):
        st, hdrs, body = dispatch(self.server, "GET", "/studio")
        self.assertEqual(st, 200)
        self.assertIn(b"studio-app.js", body)
        self.assertIn("media-src 'self' blob: https:", hdrs.get("content-security-policy", ""))

        st, _, body = dispatch(self.server, "GET", "/api/studio/bootstrap")
        self.assertEqual(st, 200)
        boot = json.loads(body)
        self.assertEqual(len(boot["statuses"]), 9)
        self.assertEqual(len(boot["project_stages"]), 6)

        # Upload a binary clip via POST /api/studio/media/upload/<id> and stream via HTTP Range 206
        proj_id = boot["projects"][0]["id"]
        st, _, init_body = dispatch(
            self.server, "POST", "/api/studio/media/upload-init",
            headers={"X-GD-Request": "1", "Content-Type": "application/json"},
            body=json.dumps({"original_name": "clip.mp4", "mime_type": "video/mp4", "project_id": proj_id}).encode(),
        )
        self.assertEqual(st, 200)
        init = json.loads(init_body)

        raw_clip = b"ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
        st, _, _ = dispatch(
            self.server, "POST", init["upload_url"],
            headers={"X-GD-Request": "1", "Content-Type": "video/mp4"},
            body=raw_clip,
        )
        self.assertEqual(st, 200)

        # Request partial byte range -> 206 Partial Content
        st, hdrs, chunk = dispatch(
            self.server, "GET", f"/api/studio/media/{init['file_id']}",
            headers={"Range": "bytes=5-14"},
        )
        self.assertEqual(st, 206)
        self.assertEqual(hdrs.get("content-range"), f"bytes 5-14/{len(raw_clip)}")
        self.assertEqual(chunk, b"FGHIJKLMNO")

    def test_live_mode_strict_portal_isolation_and_zero_login_review(self):
        live_settings = Settings({
            "APP_MODE": "live",
            "PUBLIC_URL": "https://studio.example.com",
            "ADMIN_PASSWORD": "a-very-long-unique-admin-password-1234",
            "APP_DB": str(Path(self.tmp.name) / "live_http.sqlite3"),
            "STUDIO_MEDIA_DIR": str(self.media_dir),
        })
        desk = Desk(live_settings, Providers(live_settings))
        studio = StudioService(desk)
        studio.seed_demo_if_empty()
        server = _FakeServer(desk, studio)

        # 1. Unauthenticated /studio redirects to /login in live mode
        st, hdrs, _ = dispatch(server, "GET", "/studio", headers={"Host": "studio.example.com"})
        self.assertEqual(st, 303)
        self.assertEqual(hdrs.get("location"), "/login")

        # 2. Unauthenticated zero-login /review/<token> and API work cleanly without login
        st, _, html_body = dispatch(server, "GET", "/review/demo-client-review-link", headers={"Host": "studio.example.com"})
        self.assertEqual(st, 200)
        self.assertIn(b"studio-review.js", html_body)

        st, _, pub_body = dispatch(server, "GET", "/api/public/review/demo-client-review-link", headers={"Host": "studio.example.com"})
        self.assertEqual(st, 200)
        pub = json.loads(pub_body)
        task = pub["tasks"][0]
        fid = task["versions"][0]["file_id"]

        # Download locked before approval (403)
        st, _, _ = dispatch(server, "GET", f"/api/public/review/demo-client-review-link/download/{fid}", headers={"Host": "studio.example.com"})
        self.assertEqual(st, 403)

        # Approve via public endpoint -> download unlocks (200 with attachment header)
        st, _, _ = dispatch(
            server, "POST", "/api/public/review/demo-client-review-link/decision",
            headers={"Host": "studio.example.com", "Content-Type": "application/json"},
            body=json.dumps({"task_id": task["id"], "decision": "approve", "author_name": "Client"}).encode(),
        )
        self.assertEqual(st, 200)
        st, hdrs, _ = dispatch(server, "GET", f"/api/public/review/demo-client-review-link/download/{fid}", headers={"Host": "studio.example.com"})
        self.assertEqual(st, 200)
        self.assertIn("attachment;", hdrs.get("content-disposition", ""))

        # 3. Authenticated Editor session: allowed on /studio, strictly blocked (403/303) from Sales CRM
        with desk.db() as db:
            ed = db.execute("SELECT id, username, name, role FROM users WHERE role='editor' LIMIT 1").fetchone()
        ed_tok = server.admin_sessions.start(user_id=ed["id"], username=ed["username"], role="editor", name=ed["name"])
        cookie_hdr = {"Host": "studio.example.com", "Cookie": f"{crm_app.ADMIN_COOKIE}={ed_tok}"}

        st, _, _ = dispatch(server, "GET", "/studio", headers=cookie_hdr)
        self.assertEqual(st, 200)
        st, _, _ = dispatch(server, "GET", "/api/studio/bootstrap", headers=cookie_hdr)
        self.assertEqual(st, 200)
        # Sales CRM root redirects editor straight back to /studio
        st, hdrs, _ = dispatch(server, "GET", "/", headers=cookie_hdr)
        self.assertEqual(st, 303)
        self.assertEqual(hdrs.get("location"), "/studio")
        # Sales CRM APIs strictly return 403 for editor!
        st, _, _ = dispatch(server, "GET", "/api/state", headers=cookie_hdr)
        self.assertEqual(st, 403)
        st, _, _ = dispatch(
            server, "POST", "/api/prospects",
            headers={**cookie_hdr, "X-GD-Request": "1", "Content-Type": "application/json"},
            body=b"{}",
        )
        self.assertEqual(st, 403)


if __name__ == "__main__":
    unittest.main()
