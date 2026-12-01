"""Regression checks for bulk scheduling, recovery and provider feedback."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bulk_campaigns import BulkCampaigns, LEASE_SECONDS
from desk import Desk, Invalid, Settings
from providers import Providers
from ses_bulk import SendError, SesBulk


class Sender:
    def __init__(self, cap=5000):
        self.cap = cap
        self.sent = []
        self.events = []
        self.deleted = []
        self.error = None

    def status(self):
        return {"ready": True, "cap": self.cap, "available": self.cap,
                "rate": 20, "detail": "", "demo": True}

    def send(self, address, subject, body, url, attempt):
        self.sent.append((address, subject, body, url, attempt))
        if self.error:
            raise self.error
        return f"ses-{attempt}"

    def receive(self):
        return self.events

    def acknowledge(self, message):
        self.deleted.append(message)


class BulkCampaignTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.settings = Settings({"APP_DB": str(Path(directory.name) / "crm.sqlite3"),
                                  "SES_EVENT_TOPIC_ARN": "arn:aws:sns:us-east-1:123456789012:feedback",
                                  "ANTHROPIC_API_KEY": "fixture-key"})
        self.desk = Desk(self.settings, Providers(self.settings))
        self.sender = Sender()
        self.bulk = BulkCampaigns(self.desk, self.sender)
        self.stamp = 1_800_000_000
        for target, clock in (("now", lambda: self.stamp), ("time.time_ns", lambda: self.stamp * 1_000_000_000)):
            patcher = patch("bulk_campaigns." + target, side_effect=clock)
            patcher.start()
            self.addCleanup(patcher.stop)

    def members(self, count=2, excluded=0, start=0, consent=True):
        rows = ["first_name,company,email,email_opt_in,consent_source,consent_at"]
        rows.extend(f"Riley,Sample,lead{index}@example.test,yes,website,2025-01-01T00:00:00Z"
                    if consent else f"Riley,Sample,lead{index}@example.test,no,,"
                    for index in range(start, start + count))
        rows.extend(f",,unknown{index}@example.test,no,," for index in range(excluded))
        self.desk.import_csv({"list_name": "Sample audience", "csv": "\n".join(rows), "confirm_consent": True})
        return {"list_id": 1}

    def prepare(self, audience=None, **changes):
        data = {"name": "Seasonal campaign", "subject": "For {company}", "body": "Hello {first_name}",
                "request_id": "sample-run", **(audience or {"list_id": 1}), **changes}
        preview = self.bulk.preview(data)
        return {**data, **preview, "starts": data.get("starts", ""), "confirmed": True}

    def test_review_excludes_nonconsenting_and_costs_each_followup(self):
        self.members(1002, excluded=1)
        data = self.prepare(steps=[{"hours": 24, "body": "Following up."}])
        self.assertEqual((data["eligible"], data["excluded"], data["batches"], data["planned"], data["price_usd"]),
                         (1002, 1, 2, 2004, 0.2004))
        with self.desk.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM bulk_attempts").fetchone()[0], 0)
        run = self.bulk.schedule(data)["id"]
        self.assertEqual(self.bulk.schedule(data)["id"], run)
        self.assertEqual([batch["recipients"] for batch in self.bulk.report(run)["batches"]], [1000, 2])
        self.members(1, start=2000)
        self.assertEqual(self.bulk.report(run)["eligible"], 1002)
        self.assertTrue(self.bulk.dispatch())
        _, subject, body, _, _ = self.sender.sent[0]
        self.assertEqual(subject, "For Sample")
        self.assertIn("Hello Riley", body)
        self.assertIn("Unsubscribe: http://127.0.0.1:8765/", body)
        self.assertEqual(self.bulk.report(run)["finished"], 0)  # Follow-up pending.

    def test_automatically_crosses_the_batch_boundary_after_restart(self):
        self.members(1002)
        run = self.bulk.schedule(self.prepare())["id"]
        for _ in range(1000):
            self.assertTrue(self.bulk.dispatch())
            self.stamp += 1
        self.bulk = BulkCampaigns(Desk(self.settings, Providers(self.settings)), self.sender)
        for _ in range(2):
            self.assertTrue(self.bulk.dispatch())
            self.stamp += 1
        report = self.bulk.report(run)
        self.assertEqual((report["status"], report["accepted"], report["finished"]), ("complete", 1002, 1002))
        self.assertEqual([item["batch"] for item in report["activity"][:3]], [2, 2, 1])
        self.assertEqual(len({send[0] for send in self.sender.sent}), 1002)

    def test_approval_is_invalidated_when_membership_or_cap_changes(self):
        self.members(2)
        prior_review = self.prepare()
        self.members(1, start=3)
        with self.assertRaisesRegex(Invalid, "audience changed"):
            self.bulk.schedule(prior_review)
        self.assertEqual(self.bulk.runs()["campaigns"], [])
        current = self.prepare()
        self.sender.cap = 5
        with self.assertRaisesRegex(Invalid, "cap changed"):
            self.bulk.schedule(current)

    def test_saved_segment_and_unsubscribe_after_scheduling(self):
        self.desk.import_csv({"list_name": "Geography", "confirm_consent": True, "csv":
                             "first_name,email,city,state,country,email_opt_in,consent_source,consent_at\n"
                             "River,river@example.test,Dallas,Texas,United States,yes,form,2025-01-01T00:00:00Z\n"
                             "Sol,sol@example.test,Dallas,Texas,United States,no,,\n"
                             "Lee,lee@example.test,Miami,Florida,United States,yes,form,2025-01-01T00:00:00Z"})
        segment = self.desk.save_segment({"name": "Texas", "criteria": {"filters": {"region": ["US-TX"]}}})
        data = self.prepare({"segment_id": segment["id"]})
        self.assertEqual((data["eligible"], data["excluded"]), (1, 1))
        run = self.bulk.schedule(data)["id"]
        with self.desk.db() as db:
            contact = db.execute("SELECT id FROM contacts WHERE address='river@example.test'").fetchone()["id"]
        token = self.bulk.token(contact)
        self.bulk = BulkCampaigns(self.desk, self.sender)
        self.assertFalse(self.bulk.unsubscribe(token + "f"))
        self.assertTrue(self.bulk.unsubscribe(token))
        self.bulk.dispatch()
        self.assertEqual(self.sender.sent, [])
        self.assertEqual(self.bulk.report(run)["skipped"], 1)

    def test_pause_retry_and_rolling_cap_survive_reopen(self):
        self.members(2)
        self.sender.cap = 1
        run = self.bulk.schedule(self.prepare())["id"]
        self.bulk.control({"id": run, "action": "pause"})
        self.assertFalse(self.bulk.dispatch())
        self.bulk.control({"id": run, "action": "resume"})
        self.sender.error = SendError("Throttle", "retry")
        self.assertTrue(self.bulk.dispatch())
        self.sender.error = None
        self.stamp += 2
        self.assertFalse(self.bulk.dispatch())
        self.stamp += 15
        self.assertTrue(self.bulk.dispatch())
        self.bulk = BulkCampaigns(self.desk, self.sender)
        self.stamp += 80
        self.assertFalse(self.bulk.dispatch())
        self.stamp += 86460
        self.assertTrue(self.bulk.dispatch())
        self.assertEqual(self.bulk.report(run)["accepted"], 2)

    def event(self, kind, address, attempt, **fields):
        return {"eventType": kind, "mail": {"destination": [address], "messageId": f"ses-{attempt}",
                                           "tags": {"crm_bulk_attempt": [str(attempt)]}}, **fields}

    def test_interrupted_send_is_never_retried_and_late_feedback_reconciles(self):
        self.members(2)
        run = self.bulk.schedule(self.prepare())["id"]
        claim = self.bulk.claim(self.sender.status(), self.stamp)
        self.stamp += LEASE_SECONDS + 1
        self.bulk = BulkCampaigns(self.desk, self.sender)
        self.bulk.recover(self.stamp)
        self.assertTrue(self.bulk.dispatch())
        report = self.bulk.report(run)
        self.assertEqual((report["status"], report["accepted"], report["issues"]), ("complete", 1, 1))
        self.assertNotEqual(claim["address"], self.sender.sent[0][0])
        self.bulk.feedback(self.event("Delivery", claim["address"], claim["attempt"]))
        report = self.bulk.report(run)
        self.assertEqual((report["accepted"], report["delivered"], report["issues"]), (2, 1, 0))

    def test_feedback_is_idempotent_and_suppresses_across_campaigns(self):
        self.members(3)
        run = self.bulk.schedule(self.prepare(steps=[{"hours": 1, "body": "Checking in"}]))["id"]
        for _ in range(3):
            self.assertTrue(self.bulk.dispatch())
            self.stamp += 1
        first, second, third = [(send[0], send[-1]) for send in self.sender.sent]
        self.bulk.feedback(self.event("Delivery", *third))
        deliveries = [self.event("Bounce", *first, bounce={"bounceType": "Permanent"}),
                      self.event("Complaint", *second), self.event("Complaint", *second),
                      self.event("Bounce", *third, bounce={"bounceType": "Transient"})]
        self.sender.events = [{"Body": json.dumps({"Type": "Notification", "TopicArn": self.settings.ses_topic,
                                                    "Message": json.dumps(event)})} for event in deliveries]
        self.bulk.receive_feedback()
        self.assertEqual(self.sender.deleted, self.sender.events)
        self.assertEqual(self.bulk.preview(self.prepare())["eligible"], 1)
        self.stamp += 3600
        for _ in range(3):
            self.bulk.dispatch()
        self.assertEqual([send[0] for send in self.sender.sent[3:]], [third[0]])
        report = self.bulk.report(run)
        self.assertEqual((report["accepted"], report["delivered"], report["issues"], report["skipped"]), (4, 1, 2, 2))

    def test_claude_only_receives_brief_and_returns_validated_fields(self):
        output = {"name": "Fall estimate", "subject": "Quick question for {company}", "body": "Hi {first_name}",
                  "followups": [{"subject": "One last note", "body": "Would an estimate help?"}]}
        args = {"brief": "Offer a roof estimate", "tone": "friendly", "audience": "Opted-in homeowners", "followups": 1}
        response = {"stop_reason": "end_turn", "content": [{"type": "text", "text": json.dumps(output)}]}
        with patch("bulk_campaigns.call", return_value=response) as request:
            result = self.bulk.suggest(args)
        self.assertEqual((result["name"], result["steps"][0]["hours"]), ("Fall estimate", 72))
        payload = json.loads(request.call_args.args[1]["messages"][0]["content"])
        self.assertEqual(set(payload), {"brief", "tone", "audience", "followups", "business"})
        self.assertEqual(request.call_args.args[2]["x-api-key"], "fixture-key")
        response["stop_reason"] = "max_tokens"
        with patch("bulk_campaigns.call", return_value=response), self.assertRaises(Invalid):
            self.bulk.suggest(args)

    def test_assistant_matches_crm_audience_without_sending_recipient_data_or_scheduling(self):
        self.members(2, excluded=1)
        other = self.desk.save_segment({"name": "Texas dental", "criteria": {"filters": {"region": ["US-TX"]}}})
        self.settings.live = True
        output = {"name": "Summer offer", "subject": "Summer hours", "body": "Reply if you need a time.",
                  "followups": [], "audience_key": "list:1", "question": ""}
        response = {"stop_reason": "end_turn", "content": [{"type": "text", "text": json.dumps(output)}]}
        with patch("bulk_campaigns.call", return_value=response) as request:
            result = self.bulk.assist({"prompt": "Email Sample audience about summer hours. Ask people to reply."})
        self.assertEqual(result["audience"], {"key": "list:1", "kind": "list", "name": "Sample audience"})
        payload = request.call_args.args[1]["messages"][0]["content"]
        self.assertEqual(json.loads(payload)["candidates"], [result["audience"]])
        self.assertNotIn("@example.test", payload)
        output["audience_key"] = f"segment:{other['id']}"
        response["content"][0]["text"] = json.dumps(output)
        with patch("bulk_campaigns.call", return_value=response):
            self.assertIsNone(self.bulk.assist({"prompt": "Email Sample audience about summer hours."})["audience"])
        with self.desk.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM bulk_runs").fetchone()[0], 0)

    def test_assistant_does_not_guess_between_equally_named_audiences(self):
        self.members()
        self.desk.save_segment({"name": "Sample audience", "criteria": {"filters": {"region": ["US-TX"]}}})
        with patch("bulk_campaigns.call") as request:
            result = self.bulk.assist({"prompt": "Send to Sample audience."})
        request.assert_not_called()
        self.assertIsNone(result["audience"])
        self.assertEqual({item["kind"] for item in result["matches"]}, {"list", "segment"})


class SesTransportTest(unittest.TestCase):
    def test_send_passes_one_recipient_configuration_set_and_unsubscribe_headers(self):
        settings = Settings({"APP_MODE": "live", "PUBLIC_URL": "https://crm.example.test",
                             "ALLOW_PUBLIC_DASHBOARD": "true", "AWS_REGION": "us-east-1",
                             "SES_FROM_EMAIL": "send@example.test", "SES_REPLY_TO": "reply@example.test",
                             "SES_CONFIGURATION_SET": "crm"})
        ses = SesBulk(settings)
        with patch.object(ses, "client") as client:
            client.return_value.send_email.return_value = {"MessageId": "provider-id"}
            self.assertEqual(ses.send("recipient@example.test", "Example", "Text", "https://test.example/x", 43),
                             "provider-id")
        args = client.return_value.send_email.call_args.kwargs
        self.assertEqual(args["Destination"], {"ToAddresses": ["recipient@example.test"]})
        self.assertEqual(args["ConfigurationSetName"], "crm")
        self.assertEqual(args["ReplyToAddresses"], ["reply@example.test"])
        self.assertEqual(args["EmailTags"], [{"Name": "crm_bulk_attempt", "Value": "43"}])
        self.assertEqual(args["Content"]["Simple"]["Headers"][1]["Value"], "List-Unsubscribe=One-Click")


if __name__ == "__main__":
    unittest.main()
