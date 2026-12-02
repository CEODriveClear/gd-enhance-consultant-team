"""Tests for Unibox AI lead-status classification, forwarding, and Twilio Voice calling & number provisioning."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from desk import Desk, Invalid, Settings, field, number
from providers import Providers
from unibox import classify_contact_lead, classify_pending_contacts


class UniboxTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmp.name) / "live.sqlite3")
        self.env = {
            "APP_MODE": "live",
            "PUBLIC_URL": "https://crm-production-0793b8b3.up.railway.app",
            "ADMIN_PASSWORD": "a" * 32,
            "APP_DB": self.db_path,
            "BUSINESS_NAME": "GD Enhance Consultant Team",
            "ANTHROPIC_API_KEY": "sk-ant-test",
            "SMTP_USER": "mark@gdenhance.agency",
            "SMTP_PASSWORD": "test-password",
        }
        settings = Settings(self.env)
        self.desk = Desk(settings, Providers(settings))

    def tearDown(self):
        self.tmp.cleanup()

    def test_claude_ai_classifies_inbound_replies_and_respects_manual_override(self):
        self.desk.receive(
            "email", "lead1@clinic.example",
            "Yes! Send me a few times next week for a 15-min call.",
            "imap:msg-1", subject="Re: Short videos", sender_name="Dr. Jane",
        )
        self.desk.receive(
            "email", "lead2@clinic.example",
            "STOP",
            "imap:msg-2", subject="Re: Short videos", sender_name="Dr. Stop",
        )
        self.desk.receive(
            "email", "lead3@clinic.example",
            "I am currently out of the office until Monday with limited access to email.",
            "imap:msg-3", automated=True, subject="Automatic reply: Short videos", sender_name="Dr. OOO",
        )

        claude_resp = {
            "content": [{"type": "text", "text": json.dumps({"status": "interested", "reason": "Wants a 15-minute call next week"})}]
        }
        with patch("unibox.call", return_value=claude_resp) as mocked_call:
            self.assertTrue(classify_pending_contacts(self.desk, limit=10))
            self.assertEqual(mocked_call.call_count, 1)  # STOP and OOO resolved deterministically without API spend

        inbox = {row["address"]: row for row in self.desk.dashboard()["inbox"]}
        self.assertEqual(inbox["lead1@clinic.example"]["lead_status"], "interested")
        self.assertEqual(inbox["lead1@clinic.example"]["lead_status_source"], "ai")
        self.assertIn("15-minute call", inbox["lead1@clinic.example"]["lead_status_reason"])
        self.assertEqual(inbox["lead2@clinic.example"]["lead_status"], "not_interested")
        self.assertEqual(inbox["lead3@clinic.example"]["lead_status"], "out_of_office")

        # Manual override persists and is not overwritten by non-forced classify.
        lead1_id = inbox["lead1@clinic.example"]["id"]
        self.desk.set_lead_status({"contact_id": lead1_id, "status": "meeting_booked"})
        res = classify_contact_lead(self.desk, lead1_id, force=False)
        self.assertTrue(res["skipped"])
        self.assertEqual(res["lead_status"], "meeting_booked")

    def test_contact_phone_and_forward_email(self):
        self.desk.receive(
            "email", "owner@bistro.example",
            "Let's shoot next Thursday.",
            "imap:bistro-1", subject="Menu videos", sender_name="Chef Sam",
        )
        cid = self.desk.dashboard()["inbox"][0]["id"]
        saved = self.desk.set_contact_phone({"contact_id": cid, "phone": "918-555-0144"})
        self.assertEqual(saved["phone"], "+19185550144")
        self.assertEqual(self.desk.thread(cid)["contact"]["phone"], "+19185550144")

        fwd = self.desk.forward_email({
            "contact_id": cid,
            "to": "teammate@gdenhance.agency",
            "note": "Check this out",
            "request_id": "fwd-1",
        })
        self.assertTrue(fwd["queued"])

    def test_twilio_voice_setup_buy_number_dial_and_log_outcome(self):
        self.desk.receive(
            "email", "buyer@dental.example",
            "Call me today.",
            "imap:dental-1", subject="Video quote", sender_name="Dr. Pat",
        )
        cid = self.desk.dashboard()["inbox"][0]["id"]

        fake_sid = "AC" + "1" * 32
        with patch("unibox._twilio_get") as mock_get:
            mock_get.side_effect = [
                {"sid": fake_sid, "status": "active"},  # account verify
                {"incoming_phone_numbers": []},         # owned numbers
            ]
            cfg = self.desk.voice.save_config({
                "account_sid": fake_sid,
                "auth_token": "secret-token-123",
                "agent_phone": "918-779-8971",
            }, field, Invalid)
        self.assertTrue(cfg["status"]["twilio_connected"])
        self.assertNotIn("auth_token", cfg["status"])
        self.assertEqual(cfg["status"]["agent_phone"], "+19187798971")

        # Search available local numbers in 918 area code.
        with patch("unibox._twilio_get", return_value={
            "available_phone_numbers": [{"phone_number": "+19185550199", "friendly_name": "(918) 555-0199", "locality": "Tulsa", "region": "OK"}]
        }):
            found = self.desk.voice.search_available_numbers({"area_code": "918"}, Invalid)
        self.assertEqual(found["numbers"][0]["phone_number"], "+19185550199")

        # Buy number configures voice webhook and activates from_number.
        with patch("unibox.call", return_value={"sid": "PN123", "phone_number": "+19185550199"}) as mock_buy:
            bought = self.desk.voice.buy_number({"phone_number": "+19185550199"}, Invalid)
        self.assertEqual(bought["purchased"], "+19185550199")
        self.assertTrue(bought["status"]["ready_to_dial"])
        self.assertIn("/webhooks/twilio/voice", mock_buy.call_args.args[1]["VoiceUrl"])

        # Start outbound Twilio call bridge.
        with patch("unibox.call", return_value={"sid": "CA999"}) as mock_dial:
            started = self.desk.voice.start_call({
                "to_number": "918-555-0122",
                "contact_name": "Dr. Pat",
                "contact_id": cid,
            }, field, number, Invalid)
        self.assertEqual(started["call"]["mode"], "twilio")
        self.assertEqual(started["call"]["provider_sid"], "CA999")
        dial_payload = mock_dial.call_args.args[1]
        self.assertEqual(dial_payload["To"], "+19187798971")
        self.assertEqual(dial_payload["From"], "+19185550199")
        self.assertIn("+19185550122", dial_payload["Twiml"])

        # Logging outcome=booked updates call log AND sets contact lead_status to meeting_booked.
        updated = self.desk.voice.update_call({
            "call_id": started["call"]["id"],
            "outcome": "booked",
            "duration_sec": 185,
            "notes": "Booked Zoom for Thursday 2pm",
        }, field, number, Invalid)
        self.assertEqual(updated["call"]["duration_sec"], 185)
        thread = self.desk.thread(cid)
        self.assertEqual(thread["contact"]["lead_status"], "meeting_booked")
        self.assertEqual(len(thread["calls"]), 1)

        # Inbound voice webhook forwards to agent phone & logs inbound call.
        twiml = self.desk.voice.handle_inbound_voice({
            "From": "+19185550122",
            "To": "+19185550199",
            "CallSid": "CA_IN_1",
        })
        self.assertIn("<Dial>+19187798971</Dial>", twiml)
        self.assertEqual(len(self.desk.voice.list_calls()), 2)

    def test_cloudtalk_config_click_to_call_and_cdr_sync(self):
        self.desk.receive(
            "email", "chef@taco.example",
            "Give me a ring!",
            "imap:taco-1", subject="Videos", sender_name="Chef Leo",
        )
        cid = self.desk.dashboard()["inbox"][0]["id"]
        self.desk.set_contact_phone({"contact_id": cid, "phone": "918-555-0177"})

        agents_resp = {"responseData": {"data": [{"Agent": {
            "id": 777, "name": "Mark Saffa", "email": "mark@gdenhance.agency", "phone_number": "+19187798971", "status": "online",
        }}]}}
        calls_resp = {"responseData": {"data": [{
            "Cdr": {"id": 9001, "call_id": "ct-uuid-1", "type": "outbound", "status": "answered",
                    "started_at": "2026-12-01T18:00:00Z", "talking_time": 95},
            "Contact": {"name": "Chef Leo", "phone": "+19185550177"},
            "Notes": [{"note": "Interested in 3 menu reels"}],
        }]}}

        with patch("unibox._cloudtalk_request", side_effect=[agents_resp, calls_resp]):
            res = self.desk.voice.save_cloudtalk_config({
                "ct_key_id": "KEY12345678",
                "ct_key_secret": "SECRET987654",
            }, field, Invalid)

        self.assertTrue(res["status"]["cloudtalk_ready"])
        self.assertEqual(res["status"]["cloudtalk_agent_id"], "777")
        self.assertEqual(res["status"]["cloudtalk_agent_name"], "Mark Saffa")
        self.assertEqual(res["sync"]["synced"], 1)

        # Verify synced CloudTalk call matched Chef Leo's contact thread.
        thread = self.desk.thread(cid)
        self.assertEqual(len(thread["calls"]), 1)
        self.assertEqual(thread["calls"][0]["duration_sec"], 95)
        self.assertIn("3 menu reels", thread["calls"][0]["notes"])

        # Click-to-call triggers CloudTalk /calls/create.json with agent_id and callee_number.
        with patch("unibox._cloudtalk_request", return_value={"responseData": {"status": 200}}) as mock_ct:
            started = self.desk.voice.start_call({
                "to_number": "+19185550177",
                "contact_name": "Chef Leo",
                "contact_id": cid,
            }, field, number, Invalid)
        self.assertEqual(started["call"]["mode"], "cloudtalk")
        mock_ct.assert_called_once_with(
            "POST", "/calls/create.json", "KEY12345678", "SECRET987654",
            {"agent_id": 777, "callee_number": "+19185550177"},
        )


if __name__ == "__main__":
    unittest.main()
