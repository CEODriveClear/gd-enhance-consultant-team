"""End to end: send through the real bulk and sequence paths, hit the tracked URLs over HTTP as a person,
a security scanner and Apple Mail Privacy Protection, then assert the exact /engagement numbers."""

import itertools
import json
import re
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import app as crm_app
from bulk_campaigns import BulkCampaigns
from desk import Desk, Settings
from mailbox import SmtpBulk
from providers import Providers
from test_studio_http import _FakeServer, dispatch

CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
SCANNER = "Mozilla/5.0 (compatible; Barracuda Sentinel; +https://barracuda.example)"
APPLE_MPP = "Mozilla/5.0"
LIVE = {"APP_MODE": "live", "PUBLIC_URL": "https://crm.example.test", "ADMIN_PASSWORD": "test-only-password-123456789",
        "BUSINESS_MAILING_ADDRESS": "1 Sample St", "POSTMARK_SERVER_TOKEN": "fixture-token",
        "POSTMARK_WEBHOOK_PASSWORD": "fixture-webhook-123456789", "EMAIL_FROM": "sales@example.test",
        "EMAIL_REPLY_TO": "inbound@example.test", "EMAIL_BROADCAST_STREAM": "broadcast",
        "ANTHROPIC_API_KEY": "fixture-key"}
BODY = "Hi {first_name}, book here: https://acme.test/book thanks"
CSV = "first_name,company,email\nRiley,Sample,riley@example.test\nCasey,Sample,casey@example.test"
PIXEL = re.compile(r'/t/o/(?:b|m)\d+\.[0-9a-f]{32}\.gif')
CLICK = re.compile(r'/t/c/(?:b|m)\d+\.0\.[0-9a-f]{32}')
IDS = itertools.count(1)


def path_of(url):
    return url.removeprefix("https://crm.example.test")


class TrackingE2ETest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.settings = Settings({"APP_DB": str(Path(tmp.name) / "crm.sqlite3"), **LIVE})
        self.desk = Desk(self.settings, Providers(self.settings))
        self.server = _FakeServer(self.desk, None)
        self.stamp = int(time.time()) - 3 * 86400

    # -- sending ---------------------------------------------------------------------------------
    def send_bulk(self):
        bulk = BulkCampaigns(self.desk, SmtpBulk(self.settings, self.desk.mailbox))
        ready = {"ready": True, "demo": False, "cap": 5000, "available": 5000, "rate": 20, "detail": ""}
        self.desk.import_csv({"list_name": "Audience", "csv": CSV, "confirm_consent": True})
        data = {"name": "Run", "subject": "For {company}", "body": BODY, "list_id": 1, "request_id": "run"}
        sent = []
        with patch.object(bulk, "status", return_value=ready), \
                patch("bulk_campaigns.now", side_effect=lambda: self.stamp), \
                patch("bulk_campaigns.time.time_ns", side_effect=lambda: self.stamp * 1_000_000_000), \
                patch.object(self.desk.mailbox, "send_email",
                             side_effect=lambda **kw: sent.append(kw) or f"<{next(IDS)}@x>"):
            preview = bulk.preview(data)
            bulk.schedule({**data, **preview, "starts": "", "confirmed": True})
            for _ in range(2):
                self.assertTrue(bulk.dispatch())
                self.stamp += 1
        self.assertEqual(len(sent), 2)
        return [kw["html_body"] for kw in sent]

    def send_sequence(self):
        with self.desk.db(True) as db:
            for n, name in ((101, "Alice"), (102, "Bob")):
                db.execute("INSERT INTO contacts(id,channel,address,name,opted_in,consent_source,consent_at) "
                           "VALUES (?,'email',?,?,1,'form','2026-01-01')", (n, f"{name.lower()}@acme.test", name))
            db.execute("INSERT INTO campaigns(id,request_id,name,channel,subject,body,followup,delay_hours,"
                       "auto_reply,auto_payment,created) VALUES (5,'r','Seq','email','s','b','',24,0,0,1)")
            for n in (101, 102):
                self.desk.make_message(db, n, 5, "initial", BODY, "Hello")
        sent = []
        with patch.object(self.desk, "outreach_time", side_effect=lambda stamp, window=None: stamp), \
                patch("providers.call", side_effect=lambda *a, **k: sent.append(a[1]) or {"MessageID": f"pm-{next(IDS)}"}):
            self.assertTrue(self.desk.dispatch())
            self.assertTrue(self.desk.dispatch())
        self.assertEqual(len(sent), 2)
        return [payload["HtmlBody"] for payload in sent]

    def age_sends(self):
        """Move send times into the past so the 'click within 10 s of sending' rule does not apply."""
        old = int(time.time()) - 7200
        with self.desk.db(True) as db:
            db.execute("UPDATE messages SET send_attempted=? WHERE send_attempted IS NOT NULL", (old,))
            db.execute("UPDATE bulk_attempts SET tried=?", (old,))

    # -- traffic ---------------------------------------------------------------------------------
    def hit(self, url, ua, method="GET"):
        return dispatch(self.server, method, path_of(url), {"User-Agent": ua})

    def engagement(self, path):
        cookie = f"{crm_app.ADMIN_COOKIE}={self.server.admin_sessions.start()}"
        status, _, body = dispatch(self.server, "GET", path, {"Cookie": cookie})
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def drive(self, htmls, api):
        """htmls[0]: a person opens and clicks. htmls[1]: Apple MPP prefetches the pixel, a scanner opens the link."""
        pixel = [PIXEL.search(h).group(0) for h in htmls]
        click = [CLICK.search(h).group(0) for h in htmls]
        self.age_sends()
        status, headers, body = self.hit(pixel[0], CHROME)
        self.assertEqual((status, headers["content-type"]), (200, "image/gif"))
        status, headers, _ = self.hit(click[0], CHROME)
        self.assertEqual((status, headers["location"]), (302, "https://acme.test/book"))
        self.assertEqual(self.hit(pixel[1], APPLE_MPP)[0], 200)
        status, headers, _ = self.hit(click[1], SCANNER)
        self.assertEqual((status, headers["location"]), (302, "https://acme.test/book"))   # scanner still gets through
        report = self.engagement(api)
        totals = report["totals"]
        self.assertEqual({k: totals[k] for k in ("sent", "opened", "opens_total", "machine_opens", "clicked",
                                                 "clicks_total", "open_rate", "click_rate", "ctor")},
                         {"sent": 2, "opened": 1, "opens_total": 1, "machine_opens": 1, "clicked": 1,
                          "clicks_total": 1, "open_rate": 50.0, "click_rate": 50.0, "ctor": 100.0})
        self.assertEqual([(l["url"], l["clicked"], l["clicks_total"]) for l in report["links"]],
                         [("https://acme.test/book", 1, 1)])
        self.assertEqual(sum(p["opens"] for p in report["timeline"]["points"]), 1)
        self.assertEqual(sum(p["clicks"] for p in report["timeline"]["points"]), 1)
        self.assertEqual({r["agent"] for r in report["recent"]}, {"human"})
        with_bots = self.engagement(api + "?include_bots=1")
        self.assertIn(("click", "bot"), {(r["kind"], r["agent"]) for r in with_bots["recent"]})
        self.assertIn(("open", "proxy"), {(r["kind"], r["agent"]) for r in with_bots["recent"]})
        self.assertEqual(with_bots["totals"], totals)       # bots never move the numbers
        with self.desk.db() as db:
            cached = {r["track_ref"]: (bool(r["opened"]), bool(r["clicked"])) for r in
                      db.execute("SELECT track_ref,opened,clicked FROM messages WHERE track_ref!='' ORDER BY id")}
        self.assertEqual(sorted(cached.values()), [(False, False), (True, True)])
        return report

    def test_bulk_run_end_to_end(self):
        htmls = self.send_bulk()
        self.drive(htmls, "/api/campaigns/bulk/1/engagement")

    def test_sequence_campaign_end_to_end(self):
        htmls = self.send_sequence()
        self.drive(htmls, "/api/campaigns/5/engagement")

    def test_bad_token_and_head_do_not_count(self):
        htmls = self.send_sequence()
        self.age_sends()
        click = CLICK.search(htmls[0]).group(0)
        self.assertEqual(dispatch(self.server, "GET", click[:-4] + "0000", {"User-Agent": CHROME})[0], 404)
        self.assertEqual(self.hit("https://crm.example.test" + click, CHROME, "HEAD")[0], 302)
        totals = self.engagement("/api/campaigns/5/engagement")["totals"]
        self.assertEqual((totals["opened"], totals["clicked"], totals["clicks_total"]), (0, 0, 0))

    def test_contact_engagement_lists_human_events(self):
        htmls = self.send_sequence()
        self.age_sends()
        self.hit(PIXEL.search(htmls[0]).group(0), CHROME)
        events = self.engagement("/api/contacts/101/engagement")
        self.assertEqual([e["kind"] for e in events["recent"]], ["open"])


if __name__ == "__main__":
    unittest.main()
