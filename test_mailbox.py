"""Tests for direct PrivateEmail SMTP/IMAP mailbox sync, compose, replies, and bulk sending."""

import tempfile
import unittest
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import MagicMock, patch

from bulk_campaigns import BulkCampaigns
from desk import Desk, Invalid, Settings, address_for, field, number
from mailbox import SmtpBulk
from providers import Providers


def _sample_rfc822(from_hdr, to_hdr, subject, body, msg_id="<msg-1@client.test>", html_only=False):
    msg = EmailMessage()
    msg["From"] = from_hdr
    msg["To"] = to_hdr
    msg["Subject"] = subject
    msg["Date"] = "Tue, 01 Dec 2026 14:00:00 -0600"
    msg["Message-ID"] = msg_id
    if html_only:
        msg.set_content(f"<html><body><p>{body}</p><br><p>Thanks!</p></body></html>", subtype="html")
    else:
        msg.set_content(body)
    return msg.as_bytes()


class MailboxIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmp.name) / "live.sqlite3")
        self.base_env = {
            "APP_MODE": "live",
            "PUBLIC_URL": "https://gdenhance.group",
            "ADMIN_PASSWORD": "a" * 32,
            "APP_DB": self.db_path,
            "BUSINESS_NAME": "GD Enhance Consultant Team",
            "SMTP_USER": "mark@gdenhance.agency",
            "SMTP_HOST": "mail.privateemail.com",
            "SMTP_PORT": "465",
            "IMAP_HOST": "mail.privateemail.com",
            "IMAP_PORT": "993",
        }

    def tearDown(self):
        self.tmp.cleanup()

    def _make_desk(self, extra=None):
        settings = Settings({**self.base_env, **(extra or {})})
        return Desk(settings, Providers(settings))

    def test_prefilled_email_awaits_password_and_connects_cleanly(self):
        desk = self._make_desk()
        status = desk.mailbox.status()
        self.assertFalse(status["configured"])
        self.assertEqual(status["email"], "mark@gdenhance.agency")
        self.assertEqual(status["smtp_host"], "mail.privateemail.com")
        self.assertEqual(status["provider"], "PrivateEmail")
        self.assertFalse(desk.email_is_ready())

        fake_smtp = MagicMock()
        fake_smtp.__enter__.return_value = fake_smtp
        fake_imap = MagicMock()
        fake_imap.select.return_value = ("OK", [b"0"])
        fake_imap.response.return_value = ("UIDVALIDITY", [b"100"])
        fake_imap.uid.return_value = ("OK", [b""])

        with patch("mailbox.smtplib.SMTP_SSL", return_value=fake_smtp), \
             patch("mailbox.imaplib.IMAP4_SSL", return_value=fake_imap):
            saved = desk.mailbox.save_config(
                {"email": "mark@gdenhance.agency", "password": "secret-app-password", "from_name": "Mark - GD Enhance"},
                address_for, field, number, Invalid,
            )

        self.assertTrue(saved["status"]["configured"])
        self.assertTrue(saved["status"]["has_password"])
        self.assertNotIn("password", saved["status"])
        self.assertTrue(desk.email_is_ready())
        fake_smtp.login.assert_called_with("mark@gdenhance.agency", "secret-app-password")
        fake_imap.login.assert_called_with("mark@gdenhance.agency", "secret-app-password")

        # Disconnect clears password and disables sending.
        desk.mailbox.disconnect()
        self.assertFalse(desk.mailbox.status()["configured"])
        self.assertFalse(desk.email_is_ready())

    def test_imap_sync_imports_messages_and_allows_direct_reply_with_threading(self):
        desk = self._make_desk({"SMTP_PASSWORD": "env-password"})
        self.assertTrue(desk.email_is_ready())

        raw_1 = _sample_rfc822(
            "Sarah Connor <sarah@acme.example>",
            "mark@gdenhance.agency",
            "Interested in consulting",
            "Hi Mark, can we chat this week?",
            msg_id="<sarah-1@acme.example>",
        )
        raw_2 = _sample_rfc822(
            "Bob Lee <bob@widgets.example>",
            "mark@gdenhance.agency",
            "Quote request",
            "Need help with our site",
            msg_id="<bob-2@widgets.example>",
            html_only=True,
        )

        fake_imap = MagicMock()
        fake_imap.select.return_value = ("OK", [b"2"])
        fake_imap.response.return_value = ("UIDVALIDITY", [b"42"])
        def fake_uid(cmd, *args):
            if cmd == "SEARCH":
                return ("OK", [b"10 11"])
            if cmd == "FETCH" and args[0] == "10":
                return ("OK", [(b"10 (BODY[] {100})", raw_1), b")"])
            if cmd == "FETCH" and args[0] == "11":
                return ("OK", [(b"11 (BODY[] {100})", raw_2), b")"])
            return ("OK", [])
        fake_imap.uid.side_effect = fake_uid

        with patch("mailbox.imaplib.IMAP4_SSL", return_value=fake_imap):
            res = desk.mailbox.sync_inbox(limit=50)
        self.assertEqual(res["synced"], 2)
        self.assertEqual(res["error"], "")

        dash = desk.dashboard()
        self.assertEqual(len(dash["inbox"]), 2)
        sarah = next(item for item in dash["inbox"] if item["address"] == "sarah@acme.example")
        self.assertEqual(sarah["name"], "Sarah Connor")
        self.assertEqual(sarah["subject"], "Interested in consulting")

        # Reply to Sarah even though opted_in=0 (direct email inbox reply).
        desk.manual({
            "contact_id": sarah["id"],
            "request_id": "reply-1",
            "subject": "Re: Interested in consulting",
            "body": "Sure Sarah, let's talk tomorrow at 2pm.",
        })

        fake_smtp = MagicMock()
        fake_smtp.__enter__.return_value = fake_smtp
        with patch("mailbox.smtplib.SMTP_SSL", return_value=fake_smtp):
            self.assertTrue(desk.dispatch())

        sent_msg = fake_smtp.send_message.call_args.args[0]
        self.assertEqual(sent_msg["To"], "sarah@acme.example")
        self.assertEqual(sent_msg["Subject"], "Re: Interested in consulting")
        self.assertEqual(sent_msg["In-Reply-To"], "<sarah-1@acme.example>")
        self.assertNotIn("pm:unsubscribe", sent_msg.as_string())
        self.assertNotIn("Promotional message", sent_msg.as_string())

    def test_compose_email_sends_to_new_recipient_and_bulk_uses_smtp_without_ses(self):
        desk = self._make_desk({"SMTP_PASSWORD": "env-password"})
        composed = desk.compose_email({
            "to": "prospect@newclient.example",
            "name": "Alex Rivera",
            "subject": "Quick intro",
            "body": "Hey Alex, reaching out from GD Enhance.",
            "request_id": "comp-1",
        })
        self.assertTrue(composed["queued"])

        fake_smtp = MagicMock()
        fake_smtp.__enter__.return_value = fake_smtp
        with patch("mailbox.smtplib.SMTP_SSL", return_value=fake_smtp):
            self.assertTrue(desk.dispatch())
        sent_msg = fake_smtp.send_message.call_args.args[0]
        self.assertEqual(sent_msg["To"], "prospect@newclient.example")
        self.assertIn("mark@gdenhance.agency", sent_msg["From"])

        # BulkCampaigns uses SmtpBulk automatically when no SES_REGION is set.
        bulk = BulkCampaigns(desk)
        self.assertIsInstance(bulk.sender, SmtpBulk)
        bulk_status = bulk.status()
        self.assertTrue(bulk_status["ready"])
        self.assertEqual(bulk_status["sender"], "mark@gdenhance.agency")
        domains = bulk.domains()["domains"]
        self.assertTrue(any(d["domain"] == "gdenhance.agency" and d["ready"] for d in domains))


if __name__ == "__main__":
    unittest.main()
