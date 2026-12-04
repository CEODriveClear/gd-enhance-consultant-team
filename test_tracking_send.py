"""Send-path wiring: every sender receives instrumented mail, stored copies stay clean."""

import itertools
import json
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bulk_campaigns import BulkCampaigns
from desk import Desk, Settings, now
from mailbox import SmtpBulk
from providers import Providers
from ses_bulk import SesBulk

LIVE = {"APP_MODE": "live", "PUBLIC_URL": "https://crm.example.test", "ADMIN_PASSWORD": "test-only-password-123456789",
        "BUSINESS_MAILING_ADDRESS": "1 Sample St"}
POSTMARK = {"POSTMARK_SERVER_TOKEN": "fixture-token", "POSTMARK_WEBHOOK_PASSWORD": "fixture-webhook-123456789",
            "EMAIL_FROM": "sales@example.test", "EMAIL_REPLY_TO": "inbound@example.test",
            "EMAIL_BROADCAST_STREAM": "broadcast"}
BODY = "Hi {first_name}, book here: https://acme.test/book?x=1 thanks"
CSV = "first_name,company,email\nRiley,Sample,lead0@example.test\nCasey,Sample,lead1@example.test"
IDS = itertools.count(1)
PIXEL = re.compile(r'<img src="[^"]*/t/o/(b\d+|m\d+)\.[0-9a-f]{32}\.gif"')
TRACKED = re.compile(r"/t/c/(?:b|m)\d+\.(\d+)\.[0-9a-f]{32}")


class Base(unittest.TestCase):
    config = {}

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.settings = Settings({"APP_DB": str(Path(directory.name) / "crm.sqlite3"),
                                  "ANTHROPIC_API_KEY": "fixture-key", **self.config})
        self.desk = Desk(self.settings, Providers(self.settings))

    def rows(self, sql, *args):
        with self.desk.db() as db:
            return [dict(r) for r in db.execute(sql, args)]

    def links(self, ref):
        return {r["idx"]: r["url"] for r in self.rows("SELECT idx,url FROM email_links WHERE ref=?", ref)}


class BulkBase(Base):
    sender_cls = None

    def setUp(self):
        super().setUp()
        self.stamp = 1_800_000_000
        self.sent = []
        self.sender = self.make_sender()
        self.bulk = BulkCampaigns(self.desk, self.sender)
        ready = {"ready": True, "demo": False, "cap": 5000, "available": 5000, "rate": 20, "detail": ""}
        patcher = patch.object(self.bulk, "status", return_value=ready)
        patcher.start()
        self.addCleanup(patcher.stop)
        for target, clock in (("now", lambda: self.stamp), ("time.time_ns", lambda: self.stamp * 1_000_000_000)):
            patcher = patch("bulk_campaigns." + target, side_effect=clock)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.desk.import_csv({"list_name": "Audience", "csv": CSV, "confirm_consent": True})

    def schedule(self, **changes):
        data = {"name": "Run", "subject": "For {company}", "body": BODY, "list_id": 1, "request_id": "run", **changes}
        preview = self.bulk.preview(data)
        return self.bulk.schedule({**data, **preview, "starts": "", "confirmed": True})["id"]

    def dispatch(self, count=1):
        for _ in range(count):
            self.assertTrue(self.bulk.dispatch())
            self.stamp += 1

    def messages(self):
        return self.rows("SELECT * FROM messages WHERE bulk_run_id IS NOT NULL ORDER BY id")

    def assert_instrumented(self, html, text, ref):
        self.assertEqual(PIXEL.search(html).group(1), ref)
        tracked_html = TRACKED.findall(html)
        self.assertIn("0", tracked_html)
        self.assertIn("999", tracked_html)                       # honeypot
        self.assertIn("/t/c/" + ref + ".0.", text)               # plain-text link is tracked as well
        self.assertEqual(self.links(ref)[0], "https://acme.test/book?x=1")
        self.assertIn("/unsubscribe/", html)
        self.assertNotIn("/t/c/" + ref + ".1.", html)            # unsubscribe link was not rewritten

    def assert_clean(self, ref):
        for message in self.messages():
            self.assertEqual(message["track_ref"], ref)
            self.assertNotIn("/t/o/", message["body_html"])
            self.assertNotIn("/t/c/", message["body_html"])
            self.assertNotIn("/t/c/", message["rendered"])
            self.assertIn("https://acme.test/book?x=1", message["body_html"])


class SmtpBulkSendTest(BulkBase):
    config = {**LIVE}

    def make_sender(self):
        return SmtpBulk(self.settings, self.desk.mailbox)

    def run_one(self, **changes):
        run = self.schedule(**changes)
        with patch.object(self.desk.mailbox, "send_email", side_effect=lambda **kw: f"<{next(IDS)}@x>") as send:
            self.dispatch(2)
        return run, send

    def test_smtp_receives_instrumented_html_and_text_but_stored_copy_is_clean(self):
        _, send = self.run_one()
        self.assertEqual(send.call_count, 2)
        attempts = [r["id"] for r in self.rows("SELECT id FROM bulk_attempts ORDER BY id")]
        for call, attempt in zip(send.call_args_list, attempts):
            self.assert_instrumented(call.kwargs["html_body"], call.kwargs["text_body"], f"b{attempt}")
        self.assertEqual([m["track_ref"] for m in self.messages()], [f"b{a}" for a in attempts])
        for message in self.messages():
            self.assertNotIn("/t/o/", message["body_html"])
            self.assertNotIn("/t/c/", message["body_html"])
            self.assertNotIn("/t/c/", message["rendered"])

    def test_variant_b_is_instrumented_too(self):
        _, send = self.run_one(request_id="ab", ab_enabled=True,
                               variant_b={"subject": "B for {company}", "body": "Variant B https://b.test/page"})
        self.assertEqual({m["variant"] for m in self.messages()}, {"A", "B"})
        b_call = next(c for c in send.call_args_list if "Variant B" in c.kwargs["text_body"])
        ref = PIXEL.search(b_call.kwargs["html_body"]).group(1)
        self.assertEqual(self.links(ref)[0], "https://b.test/page")
        self.assertIn(f"/t/c/{ref}.0.", b_call.kwargs["text_body"])

    def test_run_override_turns_clicks_off_but_keeps_opens(self):
        run = self.schedule()
        with self.desk.db(True) as db:
            db.execute("UPDATE bulk_runs SET tracking_json=?", (json.dumps({"clicks": False}),))
        with patch.object(self.desk.mailbox, "send_email", side_effect=lambda **kw: f"<{next(IDS)}@x>") as send:
            self.dispatch()
        html = send.call_args.kwargs["html_body"]
        self.assertTrue(PIXEL.search(html))
        self.assertNotIn("/t/c/", html)
        self.assertIn("https://acme.test/book?x=1", html)
        self.assertTrue(self.messages()[0]["track_ref"].startswith("b"))
        self.assertTrue(run)

    def test_run_override_off_sends_untouched_mail(self):
        self.schedule()
        with self.desk.db(True) as db:
            db.execute("UPDATE bulk_runs SET tracking_json=?", (json.dumps({"opens": False, "clicks": False}),))
        with patch.object(self.desk.mailbox, "send_email", side_effect=lambda **kw: f"<{next(IDS)}@x>") as send:
            self.dispatch()
        self.assertNotIn("/t/", send.call_args.kwargs["html_body"])
        self.assertNotIn("/t/", send.call_args.kwargs["text_body"])
        self.assertEqual(self.messages()[0]["track_ref"], "")
        self.assertEqual(self.rows("SELECT * FROM email_links"), [])

    def test_tracking_choice_saved_with_the_run_before_any_send(self):
        self.schedule(tracking={"opens": False, "clicks": False, "junk": True})
        self.assertEqual(json.loads(self.rows("SELECT tracking_json FROM bulk_runs")[0]["tracking_json"]),
                         {"opens": False, "clicks": False})
        with patch.object(self.desk.mailbox, "send_email", side_effect=lambda **kw: f"<{next(IDS)}@x>") as send:
            self.dispatch()
        self.assertNotIn("/t/", send.call_args.kwargs["html_body"])

    def test_global_switch_off(self):
        self.settings.track_opens = self.settings.track_clicks = False
        self.schedule()
        with patch.object(self.desk.mailbox, "send_email", side_effect=lambda **kw: f"<{next(IDS)}@x>") as send:
            self.dispatch()
        self.assertNotIn("/t/", send.call_args.kwargs["html_body"])
        self.assertEqual(self.messages()[0]["track_ref"], "")

    def test_open_during_send_attaches_to_the_message_row_after_insert(self):
        self.schedule()

        def fast_open(**kwargs):
            token = PIXEL.search(kwargs["html_body"]).group(0)
            ref_and_sig = re.search(r"/t/o/([^\"]+)\.gif", token).group(1)
            self.desk.tracking.record("open", ref_and_sig, method="GET", user_agent="Mozilla/5.0 Chrome/126 Safari/537",
                                      ip="203.0.113.1", at=self.stamp + 30)
            return "<fast@x>"

        sent_at = self.stamp
        with patch.object(self.desk.mailbox, "send_email", side_effect=fast_open):
            self.dispatch()
        message = self.messages()[0]
        event, = self.rows("SELECT * FROM email_events")
        self.assertEqual((event["message_id"], event["agent"]), (message["id"], "human"))
        self.assertEqual(message["opened"], sent_at + 30)


class SesBulkSendTest(BulkBase):
    config = {**LIVE, "AWS_REGION": "us-east-1", "SES_FROM_EMAIL": "send@example.test",
              "SES_REPLY_TO": "reply@example.test", "SES_CONFIGURATION_SET": "crm"}

    def make_sender(self):
        return SesBulk(self.settings)

    def test_ses_sends_html_with_pixel_and_tracked_links(self):
        self.schedule()
        with patch.object(self.sender, "client") as client:
            client.return_value.send_email.side_effect = lambda **kw: {"MessageId": f"ses-{next(IDS)}"}
            self.dispatch()
        body = client.return_value.send_email.call_args.kwargs["Content"]["Simple"]["Body"]
        attempt = self.rows("SELECT id FROM bulk_attempts")[0]["id"]
        self.assert_instrumented(body["Html"]["Data"], body["Text"]["Data"], f"b{attempt}")
        self.assertEqual(body["Html"]["Charset"], "UTF-8")
        self.assert_clean(f"b{attempt}")

    def test_ses_with_sender_override_also_gets_html(self):
        self.schedule()
        with self.desk.db(True) as db:
            db.execute("UPDATE bulk_runs SET from_email='other@example.test',from_name='Other'")
        with patch.object(self.sender, "client") as client:
            client.return_value.send_email.side_effect = lambda **kw: {"MessageId": f"ses-{next(IDS)}"}
            self.dispatch()
        kwargs = client.return_value.send_email.call_args.kwargs
        self.assertEqual(kwargs["FromEmailAddress"], "Other <other@example.test>")
        self.assertTrue(PIXEL.search(kwargs["Content"]["Simple"]["Body"]["Html"]["Data"]))

    def test_ses_without_html_stays_text_only(self):
        with patch.object(self.sender, "client") as client:
            client.return_value.send_email.return_value = {"MessageId": "x"}
            self.sender.send("a@example.test", "S", "Text", "https://u.test/x", 1)
        self.assertEqual(list(client.return_value.send_email.call_args.kwargs["Content"]["Simple"]["Body"]), ["Text"])


class SequenceSendTest(Base):
    config = {**LIVE, **POSTMARK}

    def setUp(self):
        super().setUp()
        patcher = patch.object(self.desk, "outreach_time", side_effect=lambda stamp, window=None: stamp)
        patcher.start()
        self.addCleanup(patcher.stop)
        with self.desk.db(True) as db:
            db.execute("INSERT INTO contacts(id,channel,address,name,opted_in,consent_source,consent_at) "
                       "VALUES (1,'email','a@acme.test','Alice',1,'form','2026-01-01')")
            db.execute("INSERT INTO campaigns(id,request_id,name,channel,subject,body,followup,delay_hours,"
                       "auto_reply,auto_payment,created) VALUES (5,'r','C','email','s','b','',24,0,0,1)")

    def queue(self, kind="initial", campaign=5, body=BODY):
        with self.desk.db(True) as db:
            return self.desk.make_message(db, 1, campaign, kind, body, "Hello")

    def dispatch_via_postmark(self):
        with patch("providers.call", return_value={"MessageID": "pm-1"}) as call:
            self.assertTrue(self.desk.dispatch())
        return call.call_args.args[1]

    def stored(self, mid):
        return self.rows("SELECT * FROM messages WHERE id=?", mid)[0]

    def test_postmark_gets_instrumented_html_and_native_tracking_off(self):
        mid = self.queue()
        payload = self.dispatch_via_postmark()
        ref = f"m{mid}"
        self.assertEqual(PIXEL.search(payload["HtmlBody"]).group(1), ref)
        self.assertIn(f"/t/c/{ref}.0.", payload["HtmlBody"])
        self.assertIn(f"/t/c/{ref}.0.", payload["TextBody"])
        self.assertIn("{{{ pm:unsubscribe }}}", payload["HtmlBody"])
        self.assertEqual((payload["TrackOpens"], payload["TrackLinks"]), (False, "None"))
        message = self.stored(mid)
        self.assertEqual(message["track_ref"], ref)
        self.assertNotIn("/t/", message["body_html"])
        self.assertNotIn("/t/", message["rendered"])
        self.assertIn("https://acme.test/book?x=1", message["body_html"])
        self.assertEqual(self.links(ref)[0], "https://acme.test/book?x=1")

    def test_followup_gets_its_own_ref(self):
        first = self.queue()
        self.dispatch_via_postmark()
        second = self.queue("followup")
        payload = self.dispatch_via_postmark()
        self.assertIn(f"/t/o/m{second}.", payload["HtmlBody"])
        self.assertNotEqual(first, second)

    def test_campaign_override_off(self):
        with self.desk.db(True) as db:
            db.execute("UPDATE campaigns SET tracking_json=? WHERE id=5", (json.dumps({"opens": False, "clicks": False}),))
        mid = self.queue()
        payload = self.dispatch_via_postmark()
        self.assertNotIn("/t/", payload["HtmlBody"])
        self.assertEqual(self.stored(mid)["track_ref"], "")

    def test_campaign_override_opens_only(self):
        with self.desk.db(True) as db:
            db.execute("UPDATE campaigns SET tracking_json=? WHERE id=5", (json.dumps({"clicks": False}),))
        self.queue()
        payload = self.dispatch_via_postmark()
        self.assertTrue(PIXEL.search(payload["HtmlBody"]))
        self.assertNotIn("/t/c/", payload["HtmlBody"])

    def test_personal_replies_untracked_unless_enabled(self):
        mid = self.queue("manual", campaign=None)
        payload = self.dispatch_via_postmark()
        self.assertNotIn("/t/", payload["HtmlBody"])
        self.assertEqual(self.stored(mid)["track_ref"], "")
        self.settings.track_personal_emails = True
        mid = self.queue("manual", campaign=None)
        payload = self.dispatch_via_postmark()
        self.assertIn(f"/t/o/m{mid}.", payload["HtmlBody"])
        self.assertEqual(self.stored(mid)["track_ref"], f"m{mid}")
        self.assertEqual((payload["TrackOpens"], payload["TrackLinks"]), (False, "None"))

    def test_smtp_mailbox_receives_instrumented_html(self):
        mid = self.queue()
        with patch.object(self.desk.mailbox.__class__, "ready", True), \
                patch.object(self.desk.mailbox, "send_email", side_effect=lambda **kw: f"<{next(IDS)}@x>") as send:
            self.assertTrue(self.desk.dispatch())
        kwargs = send.call_args.kwargs
        self.assertEqual(PIXEL.search(kwargs["html_body"]).group(1), f"m{mid}")
        self.assertIn(f"/t/c/m{mid}.0.", kwargs["text_body"])
        self.assertIn("/unsubscribe/", kwargs["html_body"])
        self.assertNotIn(f"/t/c/m{mid}.1.", kwargs["html_body"])
        self.assertNotIn("/t/", self.stored(mid)["body_html"])

    def test_test_send_is_never_instrumented(self):
        row = {"name": "Jordan", "company": "Example", "channel": "email", "address": "me@example.test",
               "kind": "test", "subject": "[Test] s", "body": "[Test] " + BODY}
        out = self.desk.render(None, row, preview=True)
        with patch("providers.call", return_value={"MessageID": "pm-1"}) as call:
            self.desk.providers.send(out)
        payload = call.call_args.args[1]
        self.assertNotIn("/t/", payload["HtmlBody"])
        self.assertEqual((payload["TrackOpens"], payload["TrackLinks"]), (False, "None"))
        self.assertEqual(self.rows("SELECT * FROM email_links"), [])

    def test_hits_on_a_sequence_email_are_recorded_against_the_message(self):
        mid = self.queue()
        payload = self.dispatch_via_postmark()
        token = re.search(r"/t/c/(m\d+\.0\.[0-9a-f]{32})", payload["HtmlBody"]).group(1)
        url = self.desk.tracking.record("click", token, method="GET", ip="203.0.113.5",
                                        user_agent="Mozilla/5.0 (X11) Chrome/126 Safari/537", at=now() + 3600)
        self.assertEqual(url, "https://acme.test/book?x=1")
        message = self.stored(mid)
        self.assertTrue(message["clicked"] and message["opened"])


if __name__ == "__main__":
    unittest.main()
