"""Regression checks for bulk scheduling, recovery and provider feedback."""

from datetime import date, datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bulk_campaigns import BulkCampaigns, LEASE_SECONDS
from desk import Desk, Invalid, Settings, address_for, field, number
from mailbox import SmtpBulk
import prospect_scale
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

    def members(self, count=2, excluded=0, start=0):
        rows = ["first_name,company,email"]
        rows.extend(f"Riley,Sample,lead{index}@example.test" for index in range(start, start + count))
        excluded_addresses = [f"excluded{index}@example.test" for index in range(excluded)]
        rows.extend(f",,{address}" for address in excluded_addresses)
        self.desk.import_csv({"list_name": "Sample audience", "csv": "\n".join(rows), "confirm_consent": True})
        if excluded_addresses:
            with self.desk.db(True) as db:
                for address in excluded_addresses:
                    self.desk.suppress(db, "email", address)
        return {"list_id": 1}

    def prepare(self, audience=None, **changes):
        data = {"name": "Seasonal campaign", "subject": "For {company}", "body": "Hello {first_name}",
                "request_id": "sample-run", **(audience or {"list_id": 1}), **changes}
        preview = self.bulk.preview(data)
        return {**data, **preview, "starts": data.get("starts", ""), "confirmed": True}

    def test_review_excludes_suppressed_addresses_and_costs_each_followup(self):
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
        self.assertIn("http://127.0.0.1:8765/unsubscribe/", body)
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
        self.assertEqual((data["eligible"], data["excluded"]), (2, 0))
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
        self.assertTrue(self.bulk.dispatch())
        self.assertEqual([send[0] for send in self.sender.sent], ["sol@example.test"])

    def test_indexed_list_send_rechecks_suppression_after_review_and_claim(self):
        audience = self.members(3, excluded=1)
        with self.desk.db() as db:
            self.assertTrue(prospect_scale.ready(db))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM scale_eligible").fetchone()[0], 0)
        indexed = self.bulk.audience_preview(audience)
        self.assertEqual((indexed["eligible"], indexed["excluded"]), (3, 1))
        self.assertEqual([row["reason"] for row in indexed["samples"]], ["Ready"] * 3 + ["Suppressed"])
        with patch("prospect_scale.ready", return_value=False):
            self.assertEqual(self.bulk.audience_preview(audience), indexed)

        stale = self.prepare(audience)
        with self.desk.db(True) as db:
            self.desk.suppress(db, "email", "lead0@example.test")
        with self.assertRaisesRegex(Invalid, "audience changed"):
            self.bulk.schedule(stale)
        self.assertEqual(self.bulk.runs()["campaigns"], [])
        run = self.bulk.schedule(self.prepare(audience))["id"]
        claim = self.bulk.claim

        def claim_then_unsubscribe(*args):
            member = claim(*args)
            self.assertTrue(self.bulk.unsubscribe(self.bulk.token(member["contact_id"])))
            return member

        with patch.object(self.bulk, "claim", side_effect=claim_then_unsubscribe):
            self.assertTrue(self.bulk.dispatch())
        self.assertEqual(self.sender.sent, [])
        self.assertEqual(self.bulk.report(run)["skipped"], 1)
        self.stamp += 1
        self.assertTrue(self.bulk.dispatch())
        self.assertEqual([send[0] for send in self.sender.sent], ["lead2@example.test"])

    def test_preview_and_schedule_use_the_same_send_window(self):
        self.members()
        self.settings.live = True
        data = {"name": "Windowed outreach", "subject": "Hello", "body": "A quick question", "list_id": 1,
                "starts": "2027-02-01T04:00:00Z",
                "window": {"start": 9, "end": 17, "days": [0], "timezone": "UTC", "daily_limit": 0}}
        with patch.object(self.bulk, "status", return_value=self.sender.status()):
            preview = self.bulk.preview(data)
            run = self.bulk.schedule({**preview, **data, "request_id": "windowed", "confirmed": True})["id"]
        expected = int(datetime.fromisoformat("2027-02-01T09:00:00+00:00").timestamp())
        self.assertEqual(preview["starts"], expected)
        self.assertEqual(self.bulk.report(run)["starts"], expected)

    def test_smtp_pool_at_limit_defers_without_falling_back_to_primary(self):
        self.members(1)
        mailbox = self.desk.mailbox
        mailbox.save_mailbox({"email": "sender@example.test", "daily_cap": 1}, address_for, field, number, Invalid)
        self.settings.live = True
        self.bulk.sender = SmtpBulk(self.settings, mailbox)
        run = self.bulk.schedule(self.prepare())["id"]
        available = self.bulk.status()
        self.assertEqual(available["available"], 1)
        with self.desk.db(True) as db:
            db.execute("UPDATE mailboxes SET sent_today=1,sent_day=?", (date.today().isoformat(),))
        self.assertEqual(self.bulk.status()["available"], 0)
        with patch.object(mailbox, "_open_smtp") as network:
            self.assertFalse(self.bulk.dispatch())
            with patch.object(self.bulk, "status", return_value=available):
                self.assertTrue(self.bulk.dispatch())
            self.assertFalse(self.bulk.dispatch())
        network.assert_not_called()
        with self.desk.db(True) as db:
            member = db.execute("SELECT state,tries FROM bulk_members WHERE run_id=?", (run,)).fetchone()
            self.assertEqual(tuple(member), ("queued", 0))
            self.assertEqual(db.execute("SELECT status FROM bulk_attempts").fetchone()[0], "defer")
            db.execute("DELETE FROM mailboxes")
        self.assertEqual(mailbox._pick_sending_creds()["email"], "sender@example.test")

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

    def test_assistant_pulls_oklahoma_emails_from_specific_list_and_schedules_ab_with_followups(self):
        self.desk.import_csv({
            "list_name": "GD Enhanced Prospect",
            "confirm_consent": True,
            "csv": (
                "first_name,company,email,city,state,country,niche,email_opt_in,consent_source,consent_at\n"
                "Ava,Sooner Dental,ava@sooner.test,Tulsa,Oklahoma,United States,Dentists & Dental Practices,yes,form,2025-01-01T00:00:00Z\n"
                "Ben,OKC Legal,ben@okc.test,Oklahoma City,Oklahoma,United States,Law Firms & Attorneys,yes,form,2025-01-01T00:00:00Z\n"
                "Cal,Norman Clinic,cal@norman.test,Norman,Oklahoma,United States,Medical Practices & Clinics,no,,\n"
                "Dan,Dallas Dental,dan@dallas.test,Dallas,Texas,United States,Dentists & Dental Practices,yes,form,2025-01-01T00:00:00Z\n"
            ),
        })
        self.desk.import_csv({
            "list_name": "Other List",
            "confirm_consent": True,
            "csv": (
                "first_name,company,email,city,state,country,email_opt_in,consent_source,consent_at\n"
                "Eve,Tulsa Co,eve@other.test,Tulsa,Oklahoma,United States,yes,form,2025-01-01T00:00:00Z\n"
            ),
        })
        result = self.bulk.assist({
            "prompt": "From the list, GD Enhanced Prospect, pull all emails that are in Oklahoma and build an A/B test campaign with 1 follow-up."
        })
        self.assertIsNotNone(result["criteria"])
        self.assertEqual(result["criteria"]["filters"]["region"], ["US-OK"])
        self.assertEqual(result["preview"]["total"], 3)
        self.assertEqual(result["preview"]["eligible"], 3)
        self.assertEqual(result["preview"]["excluded"], 0)
        self.assertEqual({s["email"] for s in result["preview"]["samples"]},
                         {"ava@sooner.test", "ben@okc.test", "cal@norman.test"})
        self.assertTrue(bool(result["draft"]["variant_b"]))
        self.assertEqual(len(result["draft"]["steps"]), 1)

        # Schedule the Oklahoma slice with two variants and follow-ups.
        preview = self.bulk.preview({
            "name": "OK A/B Test",
            "subject": "Subject A for {company}",
            "body": "Body A for {first_name}",
            "ab_enabled": True,
            "variant_b": {"subject": "Subject B for {company}", "body": "Body B for {first_name}"},
            "steps": [{"hours": 48, "subject": "Follow-up", "body": "Checking back in {first_name}"}],
            "criteria": result["criteria"],
        })
        self.assertTrue(preview["ab_enabled"])
        self.assertEqual(preview["variant_split"], {"a": 2, "b": 1})
        self.assertEqual(preview["eligible"], 3)
        self.assertEqual(preview["planned"], 6)

        run_id = self.bulk.schedule({
            "name": "OK A/B Test",
            "subject": "Subject A for {company}",
            "body": "Body A for {first_name}",
            "ab_enabled": True,
            "variant_b": {"subject": "Subject B for {company}", "body": "Body B for {first_name}"},
            "steps": [{"hours": 48, "subject": "Follow-up", "body": "Checking back in {first_name}"}],
            "criteria": result["criteria"],
            "request_id": "ok-ab-run",
            "confirmed": True,
            "eligible": preview["eligible"],
            "audience_key": preview["audience_key"],
            "daily_cap": preview["daily_cap"],
        })["id"]
        for _ in range(3):
            self.assertTrue(self.bulk.dispatch())
            self.stamp += 1
        self.assertEqual({s[0] for s in self.sender.sent}, {"ava@sooner.test", "ben@okc.test", "cal@norman.test"})
        subjects = [s[1] for s in self.sender.sent]
        self.assertTrue(any(s.startswith("Subject A for ") for s in subjects))
        self.assertTrue(any(s.startswith("Subject B for ") for s in subjects))
        report = self.bulk.report(run_id)
        self.assertEqual(len(report["variants"]), 2)
        self.assertEqual({v["variant"]: v["accepted"] for v in report["variants"]}, {"A": 2, "B": 1})

    def test_sending_domains_save_verify_cap_and_ai_helpers(self):
        saved = self.bulk.save_domain({
            "domain": "outreach.gdenhance.com",
            "from_name": "Josh at GD Enhance",
            "from_email": "josh@outreach.gdenhance.com",
            "reply_to": "josh@gdenhance.com",
            "daily_cap": 75,
            "is_default": True,
        })
        dom = saved["domain"]
        self.assertEqual(dom["domain"], "outreach.gdenhance.com")
        self.assertEqual(dom["mail_from"], "mail.outreach.gdenhance.com")
        self.assertEqual(dom["daily_cap"], 75)
        self.assertTrue(any(r["type"] == "CNAME" for r in dom["dns_records"]))
        self.assertTrue(any(r["purpose"] == "DMARC" for r in dom["dns_records"]))

        with self.assertRaises(Invalid):
            self.bulk.save_domain({
                "domain": "outreach.gdenhance.com",
                "from_email": "wrong@otherdomain.com",
            })

        verified = self.bulk.verify_domain({"id": dom["id"]})
        self.assertEqual(verified["domain"]["status"], "demo")

        self.members(2)
        preview = self.bulk.preview({
            "name": "Domain capped run",
            "subject": "Hello {company}",
            "body": "Hi {first_name}",
            "list_id": 1,
            "domain_id": dom["id"],
        })
        self.assertEqual(preview["daily_cap"], 75)
        self.assertEqual(preview["sender"]["from_email"], "josh@outreach.gdenhance.com")

        vb = self.bulk.assist({"mode": "variant_b", "subject": "Quick audit", "body": "Hi {first_name}, want a quick audit?"})
        self.assertIn("subject", vb["variant_b"])
        self.assertNotEqual(vb["variant_b"]["subject"], "Quick audit")
        fu = self.bulk.assist({"mode": "followup", "subject": "Quick audit", "body": "Hi {first_name}", "step_index": 0})
        self.assertEqual(fu["step"]["hours"], 72)

        sf = self.bulk.assist({"mode": "suggest_fields", "subject": "Quick audit", "body": "Want a review?",
                               "audience_label": "Oklahoma", "field_coverage": {"first_name": 100, "city": 90, "company": 100}})
        self.assertTrue(len(sf["recommended_fields"]) >= 3)
        self.assertIn("{first_name}", sf["suggested_body"])

        after_del = self.bulk.delete_domain({"id": dom["id"]})
        self.assertFalse(any(d["id"] == dom["id"] for d in after_del["domains"]))

    def test_extended_personalization_fields_render_on_bulk_dispatch(self):
        self.desk.import_csv({
            "list_name": "Rich Profiles",
            "confirm_consent": True,
            "csv": (
                "first_name,company,title,email,city,state,country,niche,website,email_opt_in,consent_source,consent_at\n"
                "Ava,Sooner Dental,Practice Owner,ava@sooner.test,Tulsa,Oklahoma,United States,Dentists & Dental Practices,https://soonerdental.test,yes,form,2025-01-01T00:00:00Z\n"
            ),
        })
        preview = self.bulk.audience_preview({"list_id": 1})
        self.assertEqual(preview["field_coverage"]["city"], 100)
        self.assertEqual(preview["field_coverage"]["title"], 100)
        self.assertIn("city", preview["suggested_fields"])

        data = self.prepare(
            {"list_id": 1},
            subject="For {title} at {company} in {city}, {state}",
            body="Hi {first_name}, love what you do in {niche} at {website} ({location}).",
            request_id="rich-fields-run",
        )
        self.bulk.schedule(data)
        self.assertTrue(self.bulk.dispatch())
        _, subj, body, _, _ = self.sender.sent[0]
        self.assertEqual(subj, "For Practice Owner at Sooner Dental in Tulsa, Oklahoma")
        # The plain-text link is tracked; the redirect target must still be the merged website.
        with self.desk.db() as db:
            original = db.execute("SELECT url FROM email_links WHERE ref='b1' AND idx=0").fetchone()["url"]
        self.assertEqual(original, "https://soonerdental.test")
        tracked = self.desk.tracking.click_url("b1", 0)
        self.assertIn(f"Hi Ava, love what you do in Dentists & Dental Practices at {tracked} (Tulsa, Oklahoma).", body)

    def test_selected_prospect_ids_campaign_preview_assist_and_dispatch(self):
        self.desk.import_csv({
            "list_name": "Prospect Selection Test",
            "confirm_consent": True,
            "csv": (
                "first_name,company,email,city,state,country,niche,email_opt_in,consent_source,consent_at\n"
                "Alice,Tulsa Dental,alice@tulsa.test,Tulsa,Oklahoma,United States,Dentists & Dental Practices,yes,form,2025-01-01T00:00:00Z\n"
                "Bob,Austin Legal,bob@austin.test,Austin,Texas,United States,Law Firms & Attorneys,yes,form,2025-01-01T00:00:00Z\n"
                "Cara,Norman Smiles,cara@norman.test,Norman,Oklahoma,United States,Dentists & Dental Practices,yes,form,2025-01-01T00:00:00Z\n"
            ),
        })
        with self.desk.db() as db:
            rows = db.execute("SELECT id, name FROM prospects ORDER BY id").fetchall()
        picked = [r["id"] for r in rows if r["name"] in ("Alice", "Cara")]
        self.assertEqual(len(picked), 2)

        preview = self.bulk.audience_preview({"prospect_ids": picked, "audience_label": "2 selected Oklahoma dentists"})
        self.assertEqual(preview["total"], 2)
        self.assertEqual(preview["eligible"], 2)
        self.assertEqual(preview["label"], "2 selected Oklahoma dentists")
        self.assertEqual({s["email"] for s in preview["samples"]}, {"alice@tulsa.test", "cara@norman.test"})

        assisted = self.bulk.assist({
            "prompt": "Build an email outreach campaign for these selected leads",
            "prospect_ids": picked,
            "audience_label": "2 selected Oklahoma dentists",
        })
        self.assertEqual(assisted["prospect_ids"], sorted(picked))
        self.assertEqual(assisted["preview"]["eligible"], 2)
        self.assertTrue(assisted["draft"]["subject"])
        self.assertTrue(assisted["draft"]["body"])

        data = self.prepare(
            {"prospect_ids": picked, "audience_label": "2 selected Oklahoma dentists"},
            subject=assisted["draft"]["subject"],
            body=assisted["draft"]["body"],
            request_id="selected-prospects-run",
        )
        run = self.bulk.schedule(data)
        self.assertGreater(run["id"], 0)
        for _ in range(2):
            self.assertTrue(self.bulk.dispatch())
            self.stamp += 1
        self.assertFalse(self.bulk.dispatch())
        self.assertEqual({item[0] for item in self.sender.sent}, {"alice@tulsa.test", "cara@norman.test"})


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
