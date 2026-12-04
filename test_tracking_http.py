"""HTTP tests for the public tracking endpoints (/t/o, /t/c, legacy /o) and Postmark Open/Click webhooks."""
from __future__ import annotations

import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import app as crm_app
from desk import Desk, Settings
from providers import Providers
from test_studio_http import _FakeServer, dispatch

CHROME = "Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 Chrome/120 Safari/537.36"
HTML = "<html><body><p><a href='https://acme.test/book'>Book</a></p></body></html>"


class TrackingHTTPTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.settings = Settings({"APP_MODE": "demo", "APP_DB": str(Path(tmp.name) / "t.sqlite3"),
                                  "PUBLIC_URL": "https://desk.test"})
        self.desk = Desk(self.settings, Providers(self.settings))
        self.server = _FakeServer(self.desk, None)
        self.t = self.desk.tracking
        old = int(time.time()) - 7200
        with self.desk.db(True) as db:
            db.execute("INSERT INTO contacts(id,channel,address,name,opted_in,consent_source,consent_at) "
                       "VALUES (1,'email','a@acme.test','Alice',1,'form','2026-01-01')")
            db.execute("INSERT INTO messages(id,contact_id,kind,body,status,due,created,updated,send_attempted) "
                       "VALUES (1,1,'initial','b','accepted',?,?,?,?)", (old, old, old, old))
        self.html, _ = self.t.instrument("m1", HTML, "x")

    def handler(self):
        desk, settings = self.desk, self.settings

        class Stub(crm_app.Handler):
            def __init__(self):
                pass

            desk = property(lambda self: desk)
            settings = property(lambda self: settings)

        return Stub()

    def path(self, url):
        return url.removeprefix("https://desk.test")

    def get(self, path, ua=CHROME, method="GET", ip=None):
        headers = {"User-Agent": ua}
        return dispatch(self.server, method, path, headers)

    def events(self, kind=None):
        with self.desk.db() as db:
            return [dict(r) for r in db.execute("SELECT * FROM email_events ORDER BY id")
                    if kind in (None, r["kind"])]

    def test_pixel_serves_gif_and_records(self):
        st, h, body = self.get(self.path(self.t.open_url("m1")))
        self.assertEqual((st, h["content-type"]), (200, "image/gif"))
        self.assertTrue(body.startswith(b"GIF8"))
        self.assertIn("no-store", h["cache-control"])
        self.assertIn("no-cache", h["cache-control"])
        self.assertEqual(h["pragma"], "no-cache")
        self.assertEqual([e["agent"] for e in self.events("open")], ["human"])

    def test_bad_pixel_token_still_gif_but_records_nothing(self):
        st, _, body = self.get("/t/o/m1." + "0" * 32 + ".gif")
        self.assertEqual(st, 200)
        self.assertTrue(body.startswith(b"GIF8"))
        self.assertEqual(self.events(), [])

    def test_click_redirects_to_stored_url(self):
        st, h, _ = self.get(self.path(self.t.click_url("m1", 0)))
        self.assertEqual(st, 302)
        self.assertEqual(h["location"], "https://acme.test/book")
        self.assertEqual(h["referrer-policy"], "no-referrer")
        self.assertIn("no-store", h["cache-control"])
        self.assertEqual(len(self.events("click")), 1)

    def test_tampered_or_unknown_click_is_404_never_redirect(self):
        good = self.path(self.t.click_url("m1", 0))
        for bad in (good[:-1] + ("0" if good[-1] != "0" else "1"), good.replace(".0.", ".7."),
                    "/t/c/m1.0.zz", "/t/c/m1.0.%s?u=https://evil.test" % ("0" * 32)):
            st, h, _ = self.get(bad)
            self.assertEqual(st, 404, bad)
            self.assertNotIn("location", h)
        self.assertEqual(self.events(), [])

    def test_query_string_url_is_ignored(self):
        st, h, _ = self.get(self.path(self.t.click_url("m1", 0)) + "?url=https://evil.test")
        self.assertEqual(h["location"], "https://acme.test/book")

    def test_head_redirects_but_counts_as_bot(self):
        st, h, _ = self.get(self.path(self.t.click_url("m1", 0)), method="HEAD")
        self.assertEqual((st, h["location"]), (302, "https://acme.test/book"))
        st, _, body = self.get(self.path(self.t.open_url("m1")), method="HEAD")
        self.assertEqual((st, body), (200, b""))
        self.assertTrue(self.events())
        self.assertEqual({e["agent"] for e in self.events()}, {"bot"})

    def test_scanner_ua_flagged_bot(self):
        self.get(self.path(self.t.click_url("m1", 0)), ua="python-requests/2.31")
        self.assertEqual(self.events("click")[0]["agent"], "bot")

    def test_post_not_allowed_on_tracking_routes(self):
        st, _, _ = dispatch(self.server, "POST", self.path(self.t.open_url("m1")),
                            {"X-GD-Request": "1", "Content-Type": "application/json"}, b"{}")
        self.assertIn(st, (404, 405))
        self.assertEqual(self.events(), [])

    def test_other_methods_on_unrelated_head_rejected(self):
        st, _, _ = self.get("/api/state", method="HEAD")
        self.assertEqual(st, 405)

    def test_rate_limit_serves_but_skips_recording(self):
        url = self.path(self.t.click_url("m1", 0))
        for _ in range(125):
            st, h, _ = self.get(url, ua="Mozilla/5.0 Chrome/120")
            self.assertEqual((st, h["location"]), (302, "https://acme.test/book"))
        recorded = self.server._tracking_hits[("127.0.0.1", "m1")][1]
        self.assertEqual(recorded, 125)
        with self.desk.db() as db:
            n = db.execute("SELECT COUNT(*) FROM email_events").fetchone()[0]
        self.assertLessEqual(n, 120)
        # limited clicks with a bad token are still 404
        self.assertEqual(self.get("/t/c/m1.0." + "0" * 32)[0], 404)

    def test_shared_proxy_ip_is_not_capped_across_different_emails(self):
        # Gmail/Apple image proxies fetch for many recipients from one IP: every email's open must count.
        for n in range(130):
            self.assertEqual(self.get(self.path(self.t.open_url(f"m{5000 + n}")), ua="GoogleImageProxy")[0], 200)
        with self.desk.db() as db:
            refs = db.execute("SELECT COUNT(DISTINCT ref) FROM email_events WHERE kind='open'").fetchone()[0]
        self.assertEqual(refs, 130)

    def test_head_on_unknown_link_has_no_body(self):
        st, _, body = self.get(self.path(self.t.click_url("m1", 77)), method="HEAD")
        self.assertEqual((st, body), (404, b""))

    def test_legacy_pixel_still_records(self):
        calls = []
        self.t.legacy_open = lambda token, **kw: calls.append((token, kw)) or True
        st, h, body = self.get("/o/5-" + "a" * 32 + ".gif")
        self.assertEqual((st, h["content-type"]), (200, "image/gif"))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "5-" + "a" * 32)

    def test_postmark_open_and_click_go_through_record_external(self):
        calls = []
        self.t.record_external = lambda *a, **kw: calls.append((a, kw))
        handler = self.handler()
        handler.postmark_event({"RecordType": "Open", "Metadata": {"crm_id": "1"},
                                "ReceivedAt": "2026-12-04T10:00:00Z", "UserAgent": CHROME})
        handler.postmark_event({"RecordType": "Click", "Metadata": {"crm_id": "1"}, "OriginalLink": "https://x.test/",
                                "ReceivedAt": "2026-12-04T10:00:05Z"})
        handler.postmark_event({"RecordType": "Open", "Metadata": {}})  # no local id: ignored
        self.assertEqual([c[0][1] for c in calls], ["open", "click"])
        self.assertEqual(calls[0][0][0], 1)
        self.assertEqual(calls[1][1]["url"], "https://x.test/")
        self.assertIsInstance(calls[0][1]["at"], int)

    def test_postmark_click_records_event_end_to_end(self):
        handler = self.handler()
        handler.postmark_event({"RecordType": "Click", "Metadata": {"crm_id": "1"}, "OriginalLink": "https://x.test/",
                                "ReceivedAt": "2026-12-04T10:00:05Z", "UserAgent": CHROME})
        ev = self.events("click")
        self.assertEqual(len(ev), 1)
        self.assertGreaterEqual(ev[0]["link_idx"], 1000)


if __name__ == "__main__":
    unittest.main()
