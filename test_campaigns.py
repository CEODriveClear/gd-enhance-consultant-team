"""Campaign queue, delivery callback, and draft regression checks."""

from datetime import datetime
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from app import AdminSessions, Handler
from campaigns import Campaigns, sms_segments
from desk import Desk, Invalid, Settings, now
from providers import ProviderError, Providers, basic, twilio_signature
from segments import niche_slug

CSV = """first_name,company,email,phone,email_opt_in,sms_opt_in,consent_source,consent_at
Avery,River Co,avery@example.test,+19185550101,yes,yes,web form,2025-01-01T00:00:00Z
Jordan,Oak Co,jordan@example.test,+19185550102,yes,yes,web form,2025-01-01T00:00:00Z
Morgan,Lake Co,morgan@example.test,+19185550103,yes,yes,web form,2025-01-01T00:00:00Z
"""
SEGMENT_CSV = """Business,Category,Contact Name,Email,City,State,Country,Email Verification
Lone Dental,Dentists & Dental Practices,Riley Dallas,riley-dallas@example.test,Dallas,Texas,United States,Verified
Sunrise Dental,Dentists & Dental Practices,Casey Miami,casey-miami@example.test,Miami,Florida,United States,Verified
Hill Clinic,Medical Practices & Clinics,Alex Austin,alex-austin@example.test,Austin,Texas,United States,Verified
Oak Dental,Dentists & Dental Practices,Jamie Oak,,Dallas,Texas,United States,Unknown
"""


class CampaignTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "desk.sqlite"
        self.configure()

    def configure(self, live=False):
        config = {"APP_DB": str(self.path)}
        if live:
            config.update({
                "APP_MODE": "live", "PUBLIC_URL": "https://crm.example.test",
                "ADMIN_PASSWORD": "test-only-password-123456789",
                "POSTMARK_SERVER_TOKEN": "fixture-token", "POSTMARK_WEBHOOK_PASSWORD": "fixture-webhook-123456789",
                "EMAIL_FROM": "sales@example.test", "EMAIL_REPLY_TO": "inbound@example.test",
                "EMAIL_BROADCAST_STREAM": "broadcast", "BUSINESS_MAILING_ADDRESS": "1 Sample St",
                "TRACK_EMAIL_OPENS": "true", "TRACK_EMAIL_CLICKS": "true", "OPENAI_API_KEY": "fixture-key",
                "TWILIO_ACCOUNT_SID": "AC" + "a" * 32, "TWILIO_AUTH_TOKEN": "fixture-auth",
                "TWILIO_MESSAGING_SERVICE_SID": "MG" + "a" * 32,
            })
        self.settings = Settings(config)
        self.desk = Desk(self.settings, Providers(self.settings))
        self.campaigns = Campaigns(self.desk)
        self.desk.import_csv({"list_name": "Pilot", "csv": CSV, "confirm_consent": True})

    def payload(self, **changes):
        return {
            "name": "Pilot campaign", "channel": "email", "list_id": 1, "recipient_limit": 2,
            "after_contact_id": 0, "subject": "For {company}", "body": "Hi {first_name}, want a quick call?",
            "steps": [{"hours": 24, "body": "Following up."}, {"hours": 72, "body": "A closing note."}],
            **changes,
        }

    def save(self, payload, request_id="test"):
        return self.campaigns.save_draft({"draft_id": 0, "request_id": request_id, "payload": payload})

    def reviewed(self, draft, payload):
        preview = self.campaigns.preview(payload)
        return {"draft_id": draft["id"], "version": draft["version"], "confirm_send": True,
                "expected_recipients": preview["count"], "audience_key": preview["audience_key"]}

    def queue(self, payload):
        return self.campaigns.launch(self.reviewed(self.save(payload), payload))["campaign_id"]

    def test_saved_segment_is_dynamic_and_requires_fresh_eligible_review(self):
        self.desk.import_csv({"list_name": "Segment leads", "csv": SEGMENT_CSV, "confirm_consent": True})
        dental = niche_slug("Dentists & Dental Practices")
        criteria = {"filters": {"niche": [dental], "region": ["US-TX"]}}
        saved_segment = self.desk.save_segment({"name": "Dentists in Texas", "criteria": criteria})
        self.assertEqual(self.desk.segments()["segments"], [saved_segment])
        data = self.payload(list_id=0, segment_id=saved_segment["id"])
        initial = self.campaigns.segment_preview({"segment_id": saved_segment["id"]})
        self.assertEqual((initial["prospect_total"], initial["excludes"]["eligible"]), (2, 1))
        self.assertEqual(initial["contacts"][0]["address"], "riley-dallas@example.test")
        draft = self.save(data)
        reviewed = self.reviewed(draft, data)
        self.desk.import_csv({"list_name": "New matching import", "confirm_consent": True,
                              "csv": SEGMENT_CSV.splitlines()[0] + "\n"
                              "Central Dental,Dentists & Dental Practices,Emerson Dent,emerson-dent@example.test,Austin,Texas,United States,Verified"})
        current = self.campaigns.contact_page(data)
        self.assertEqual((current["prospect_total"], current["excludes"]["eligible"]), (3, 2))
        self.desk.save_segment({"id": saved_segment["id"], "name": "Dentists in Texas",
                                "criteria": {"filters": {"niche": [dental], "region": ["US-TX", "US-FL"]}}})
        with self.assertRaisesRegex(Invalid, "audience changed"):
            self.campaigns.launch(reviewed)
        with self.desk.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0], 0)

    def test_split_creates_only_drafts_and_niche_copy_applies_to_preview(self):
        self.desk.import_csv({"list_name": "Segment leads", "csv": SEGMENT_CSV, "confirm_consent": True})
        criteria = {"filters": {"region": ["US-TX", "US-FL"]}}
        dental = niche_slug("Dentists & Dental Practices")
        data = self.payload(list_id=0, criteria=criteria, niche_sequences={dental: {
            "subject": "Dental message for {company}", "body": "Dental introduction.", "steps": [],
        }})
        preview = self.campaigns.preview(data)
        self.assertEqual(preview["count"], 2)
        self.assertEqual(preview["preview_niche"], dental)
        self.assertEqual(preview["messages"][0]["subject"], "Dental message for Lone Dental")
        self.assertEqual(preview["samples"][0]["status"], "eligible")
        with self.desk.db() as db:
            before = [tuple(row) for row in db.execute("SELECT id,opted_in,consent_source,consent_at,suppressed FROM contacts")]
        result = self.campaigns.split_drafts({"payload": data, "request_id": "test-split"})
        self.assertEqual(result, {"created": 3, "matched_pairs": 3, "launched": 0})
        self.assertEqual(self.campaigns.split_drafts({"payload": data, "request_id": "test-split"})["created"], 0)
        drafts = {row["name"]: self.campaigns.draft(row["id"])["payload"] for row in self.campaigns.drafts()["drafts"]}
        self.assertEqual(set(drafts), {"Dentists & Dental Practices — Texas", "Dentists & Dental Practices — Florida",
                                      "Medical Practices & Clinics — Texas"})
        texas = drafts["Dentists & Dental Practices — Texas"]
        self.assertEqual((texas["body"], texas["steps"]), ("Dental introduction.", []))
        self.assertEqual(self.campaigns.contact_page(texas)["excludes"]["channel_total"], 1)
        self.assertEqual(drafts["Medical Practices & Clinics — Texas"]["body"], data["body"])
        with self.desk.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0], 0)
            after = [tuple(row) for row in db.execute("SELECT id,opted_in,consent_source,consent_at,suppressed FROM contacts")]
            self.assertEqual(before, after)

    def test_email_preview_excludes_suppressed_contacts_without_needing_opt_in(self):
        csv = "Business,Contact Name,Email,Phone,Email Verification,Source\n" + "\n".join(
            f"Company {i},Contact {i} Sample,contact{i}@example.test,+1918555{i:04},Verified,lead file"
            for i in range(1, 36)
        )
        self.desk.import_csv({"list_name": "Read-only roster", "csv": csv, "confirm_consent": True})
        with self.desk.db() as db:
            opted_out = db.execute("SELECT id FROM contacts WHERE address='contact1@example.test'").fetchone()["id"]
        self.desk.suppress_contact(opted_out)
        customer_list = next(item for item in self.desk.dashboard()["lists"] if item["name"] == "Read-only roster")
        self.assertEqual((customer_list["email_total"], customer_list["email"], customer_list["sms_total"], customer_list["sms"]),
                         (35, 34, 35, 0))
        payload = self.payload(list_id=customer_list["id"], recipient_limit=1)
        preview = self.campaigns.preview(payload)
        self.assertEqual((preview["count"], preview["samples"][0]["address"]), (1, "contact2@example.test"))
        self.assertEqual(preview["excludes"], {"channel_total": 35, "eligible": 34, "opted_out": 1, "needs_consent": 0})
        self.assertEqual(preview["contacts"][0], {"id": opted_out, "address": "contact1@example.test",
                         "company": "Company 1", "status": "suppressed", "name": "Contact 1 Sample"})
        self.assertEqual(preview["contacts"][1]["status"], "eligible")
        other = self.campaigns.contact_page({**payload, "after": preview["next_contact"]})
        all_addresses = [row["address"] for row in preview["contacts"] + other["contacts"]]
        self.assertEqual(all_addresses, [f"contact{i}@example.test" for i in range(1, 36)])
        self.assertIsNone(other["next_contact"])
        sms = self.campaigns.preview({**payload, "channel": "sms"})
        self.assertEqual((sms["count"], sms["contacts"][0]["address"], sms["contacts"][0]["status"]),
                         (0, "+19185550001", "needs_consent"))
        with self.desk.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 0)
        campaign = self.queue(payload)
        self.assertTrue(self.desk.dispatch())
        with self.desk.db() as db:
            messages = db.execute("SELECT kind,status,contact_id FROM messages WHERE campaign_id=? ORDER BY id", (campaign,)).fetchall()
        self.assertEqual([tuple(row) for row in messages],
                         [("initial", "accepted", preview["sample_id"]), ("followup", "queued", preview["sample_id"])])

    def test_preview_uses_only_the_eligible_batch_for_personalization(self):
        self.desk.import_csv({"list_name": "Pilot", "confirm_consent": True,
                              "csv": "Business,Contact Name,Email\nNew Co,Riley Sample,riley@example.test"})
        preview = self.campaigns.preview(self.payload(recipient_limit=1))
        self.assertEqual((preview["count"], preview["excludes"]["eligible"]), (1, 4))
        self.assertEqual([item["address"] for item in preview["samples"]], ["avery@example.test"])
        self.assertTrue(all(row["status"] == "eligible" for row in preview["contacts"]))

    def test_review_blocks_same_size_audience_swap_and_duplicate_launch(self):
        payload = self.payload(variant_b={"subject": "Alternative"})
        draft = self.save(payload)
        expected = self.reviewed(draft, payload)
        with self.desk.db() as db:
            contact = db.execute("SELECT id FROM contacts WHERE address='avery@example.test'").fetchone()
        self.desk.suppress_contact(contact["id"])
        with self.assertRaisesRegex(Invalid, "audience changed"):
            self.campaigns.launch(expected)
        approved = self.reviewed(draft, payload)
        result = self.campaigns.launch(approved)
        self.assertEqual(result["queued"], 2)
        self.assertEqual(self.campaigns.launch(approved),
                         {"campaign_id": result["campaign_id"], "duplicate": True})
        report = self.campaigns.report(result["campaign_id"])
        self.assertEqual({row["variant"]: row["recipients"] for row in report["stats"]}, {"A": 1, "B": 1})
        self.assertEqual(self.campaigns.drafts()["drafts"], [])

    def test_draft_edit_conflicts_and_test_send_do_not_change_contact_list(self):
        payload = self.payload()
        draft = self.save(payload)
        self.assertEqual(self.save(payload), draft)
        snapshot = self.reviewed(draft, payload)
        saved = self.campaigns.save_draft({"draft_id": draft["id"], "version": 1,
                                           "payload": {**payload, "name": "Edited"}})
        self.assertEqual(saved["version"], 2)
        with self.assertRaisesRegex(Invalid, "updated"):
            self.campaigns.save_draft({"draft_id": draft["id"], "version": 1,
                                       "payload": {**payload, "name": "Old edit"}})
        with self.assertRaisesRegex(Invalid, "changed"):
            self.campaigns.launch(snapshot)
        with self.assertRaisesRegex(Invalid, "changed"):
            self.campaigns.delete_draft({"draft_id": draft["id"], "version": 1})
        data = {**payload, "confirm_test": True, "destination": "owner@example.test", "step": 0,
                "request_id": "test-delivery"}
        with patch.object(self.desk.providers, "send", return_value="test-provider-id") as sender:
            self.assertEqual(self.campaigns.test_send(data)["status"], "accepted")
            self.assertEqual(self.campaigns.test_send(data)["status"], "accepted")
            sender.assert_called_once()
            self.assertIn("Example Company", sender.call_args.args[0]["subject"])
        with self.desk.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM contacts").fetchone()[0], 6)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 0)

    def test_followups_chain_and_stop_on_reply_and_opt_out(self):
        payload = self.payload(channel="sms")
        campaign = self.queue(payload)
        self.assertTrue(self.desk.dispatch())
        self.assertTrue(self.desk.dispatch())
        report = self.campaigns.report(campaign)
        self.assertEqual([(step["step"], step["enrolled"]) for step in report["steps"]], [(0, 2), (1, 2)])
        self.desk.receive("sms", "+19185550101", "Yes please", "fixture-sms-reply")
        self.desk.receive("sms", "+19185550102", "STOP", "fixture-sms-stop")
        with self.desk.db(True) as db:
            db.execute("UPDATE messages SET due=?", (now(),))
        self.assertFalse(self.desk.dispatch())
        stats = self.campaigns.report(campaign)["stats"][0]
        self.assertEqual((stats["replied"], stats["opted_out"], stats["skipped"], stats["queued"]), (1, 1, 2, 0))
        self.assertEqual(sms_segments("^" * 81), {"segments": 2, "units": 162, "encoding": "GSM-7"})
        self.assertEqual(sms_segments("😀" * 36)["segments"], 2)

    def test_live_send_window_and_daily_cap(self):
        self.configure(live=True)
        monday = int(datetime.fromisoformat("2026-11-30T09:30:00-06:00").timestamp())
        wednesday = int(datetime.fromisoformat("2026-12-02T09:00:00-06:00").timestamp())
        payload = self.payload(steps=[], window={"timezone": "America/Chicago", "days": [0, 2],
                                                "start": 9, "end": 16, "daily_limit": 1})
        with patch("desk.now", return_value=monday), patch.object(self.desk.providers, "send", return_value="accepted"):
            campaign = self.queue(payload)
            self.desk.pause_campaign({"campaign_id": campaign, "paused": True})
            self.assertFalse(self.desk.dispatch())
            self.desk.pause_campaign({"campaign_id": campaign, "paused": False})
            self.assertTrue(self.desk.dispatch())
            self.assertTrue(self.desk.dispatch())
            self.assertFalse(self.desk.dispatch())
        with self.desk.db() as db:
            waiting = db.execute("SELECT due FROM messages WHERE campaign_id=? AND status='queued'", (campaign,)).fetchone()
        self.assertEqual(waiting["due"], wednesday)
        self.campaigns.cancel({"campaign_id": campaign})
        self.assertTrue(self.campaigns.report(campaign)["cancelled"])
        self.assertEqual(self.campaigns.report(campaign)["stats"][0]["queued"], 0)

    def test_provider_webhooks_are_authenticated_and_reconcile_before_or_after_acceptance(self):
        self.configure(live=True)
        s = self.settings
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.desk = self.desk
            server.admin_sessions = AdminSessions()
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(thread.join, 3)
            self.addCleanup(server.shutdown)

            def post(path, payload, authorization, form=False):
                headers = {"Content-Type": "application/x-www-form-urlencoded" if form else "application/json",
                           **authorization}
                connection = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                try:
                    connection.request("POST", path, urlencode(payload) if form else json.dumps(payload), headers)
                    response = connection.getresponse()
                    response.read()
                    return response.status
                finally:
                    connection.close()

            password = {"Authorization": basic("postmark", s.postmark_secret)}
            path = "/webhooks/postmark/events"
            with patch("desk.now", return_value=int(datetime.fromisoformat("2026-11-30T09:30:00-06:00").timestamp())):
                email = self.queue(self.payload(recipient_limit=1))

                def postmark(_url, payload, _headers):
                    event = {"MessageStream": "broadcast", "RecordType": "Delivery", "MessageID": "pm-1",
                             "Recipient": payload["To"], "Metadata": payload["Metadata"]}
                    self.assertIn("pm:unsubscribe", payload["TextBody"])
                    self.assertEqual(post(path, event, {}), 403)
                    self.assertEqual(post(path, event, password), 200)
                    raise ProviderError("Response lost", uncertain=True)

                with patch("providers.call", side_effect=postmark):
                    self.assertTrue(self.desk.dispatch())
                self.assertEqual(self.campaigns.report(email)["stats"][0]["initial_delivered"], 1)
                bounce = {"MessageStream": "broadcast", "RecordType": "SubscriptionChange",
                          "MessageID": "pm-1", "Recipient": "avery@example.test", "SuppressSending": True,
                          "SuppressionReason": "HardBounce"}
                self.assertEqual(post(path, bounce, password), 200)
                self.assertEqual(post(path, bounce, password), 200)
                self.assertEqual(self.campaigns.report(email)["stats"][0]["issues"], 1)

                sms = self.campaigns.launch(self.reviewed(self.save(
                    self.payload(channel="sms", recipient_limit=1), "sms"),
                    self.payload(channel="sms", recipient_limit=1)))["campaign_id"]
                with patch("providers.call", return_value={"sid": "SM-fixture"}) as transport:
                    self.assertTrue(self.desk.dispatch())
                    callback = transport.call_args.args[1]["StatusCallback"].removeprefix(s.base_url)
                params = {"AccountSid": s.twilio_sid, "MessagingServiceSid": s.twilio_service,
                          "MessageSid": "SM-fixture", "MessageStatus": "undelivered", "To": "+19185550101",
                          "ErrorCode": "30003"}
                signature = twilio_signature(s.base_url + callback, {k: [v] for k, v in params.items()}, s.twilio_token)
                self.assertEqual(post(callback, params, {"X-Twilio-Signature": "invalid"}, form=True), 403)
                self.assertEqual(post(callback, params, {"X-Twilio-Signature": signature}, form=True), 200)
                stats = self.campaigns.report(sms)["stats"][0]
                self.assertEqual((stats["accepted"], stats["delivered"], stats["issues"], stats["skipped"]), (1, 0, 1, 1))

    def test_ai_sequence_uses_provider_and_leaves_copy_for_review(self):
        self.configure(live=True)
        output = {"subject": "A short planning call", "body": "Hi {first_name}, want to plan a call?",
                  "alternative_subject": "", "alternative_body": "", "followups": ["Would next week work?"]}
        response = {"output": [{"content": [{"type": "output_text", "text": json.dumps(output)}]}]}
        with patch("providers.call", return_value=response) as sender:
            draft = self.campaigns.suggest({"channel": "email", "brief": "Invite opted-in customers to a call",
                                            "tone": "friendly", "followups": 1})
        sent_to_ai = sender.call_args.args[1]
        self.assertFalse(sent_to_ai["store"])
        self.assertNotIn("@example.test", sent_to_ai["input"])
        self.assertEqual(draft["steps"], [{"hours": 72, "body": "Would next week work?"}])
        self.assertEqual(self.campaigns.drafts()["drafts"], [])


if __name__ == "__main__":
    unittest.main()
