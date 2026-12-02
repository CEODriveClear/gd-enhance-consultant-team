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
        self.assertNotIn("Promotional email", sent_msg.as_string())
        # Signature + inline GD Enhance banner attached automatically.
        self.assertIn("Mark Saffa", sent_msg.as_string())
        self.assertIn("Co-Founder, GD Enhance", sent_msg.as_string())
        self.assertIn("918.779.8971", sent_msg.as_string())
        self.assertIn("gd-signature-banner", sent_msg.as_string())

    def test_signature_banner_upload_reset_and_campaign_footer_unsubscribe(self):
        import base64
        desk = self._make_desk({"SMTP_PASSWORD": "env-password"})

        # Default banner loads from static/gd-enhance-banner.jpg.
        raw_bytes, mime, _ = desk.mailbox.banner_asset()
        self.assertGreater(len(raw_bytes), 5000)
        self.assertEqual(mime, "image/jpeg")

        # Save custom signature + uploaded PNG banner + real mailing address.
        tiny_png = base64.b64encode(b"\x89PNG\r\n\x1a\nFAKEPNGDATA").decode("ascii")
        saved = desk.mailbox.save_signature({
            "name": "Mark Saffa",
            "title": "Co-Founder, GD Enhance",
            "phone": "918.779.8971",
            "mailing_address": "123 Main St, Tulsa, OK 74103",
            "banner_data_url": f"data:image/png;base64,{tiny_png}",
        }, field, Invalid)
        self.assertTrue(saved["signature"]["custom_banner"])
        self.assertEqual(saved["signature"]["mailing_address"], "123 Main St, Tulsa, OK 74103")
        custom_bytes, custom_mime, _ = desk.mailbox.banner_asset()
        self.assertEqual(custom_mime, "image/png")
        self.assertTrue(custom_bytes.startswith(b"\x89PNG"))

        # Reset banner back to default GD Enhance banner.
        reset = desk.mailbox.save_signature({"reset_banner": True}, field, Invalid)
        self.assertFalse(reset["signature"]["custom_banner"])
        restored_bytes, restored_mime, _ = desk.mailbox.banner_asset()
        self.assertEqual(restored_mime, "image/jpeg")
        self.assertEqual(restored_bytes, raw_bytes)

        # Campaign email renders signature + banner + exact smaller-font promotional footer with opt-out URL.
        desk.import_csv({
            "list_name": "Test List",
            "csv": "name,email,email_opt_in,consent_source,consent_at\nAlex,alex@client.example,yes,Website form,2026-12-01T10:00:00Z\n",
            "confirm_consent": True,
        })
        bulk = BulkCampaigns(desk)
        req = {
            "list_id": 1,
            "name": "Promo test",
            "subject": "Quick video idea",
            "body": "Hi {first_name},\n\nLet's chat about short videos.",
            "request_id": "promo-req-1",
        }
        preview = bulk.preview(req)
        bulk.schedule({**req, **preview, "starts": "", "confirmed": True})
        fake_smtp = MagicMock()
        fake_smtp.__enter__.return_value = fake_smtp
        with patch("mailbox.smtplib.SMTP_SSL", return_value=fake_smtp):
            self.assertTrue(bulk.dispatch())
        sent_msg = fake_smtp.send_message.call_args.args[0]
        html_part = sent_msg.get_body(preferencelist=("html",)).get_content()
        text_part = sent_msg.get_body(preferencelist=("plain",)).get_content()
        self.assertIn("Mark Saffa", html_part)
        self.assertIn("cid:gd-signature-banner", html_part)
        self.assertIn("Promotional email from GD Enhance", html_part)
        self.assertIn("123 Main St, Tulsa, OK 74103", html_part)
        self.assertIn("Link or reply", html_part)
        self.assertIn(">unsubscribe here</a>", html_part)
        self.assertIn("https://gdenhance.group/unsubscribe/", html_part)
        self.assertIn("Promotional email from GD Enhance", text_part)
        self.assertIn("gd-signature-banner", sent_msg.as_string())

        # Extracting the signed token from the HTML link opts the contact out in the CRM.
        import re
        token = re.search(r"https://gdenhance\.group/unsubscribe/([0-9]+-[0-9a-f]{64})", html_part).group(1)
        self.assertTrue(bulk.unsubscribe(token))
        with desk.db() as db:
            sup = db.execute("SELECT suppressed FROM contacts WHERE address='alex@client.example'").fetchone()[0]
        self.assertEqual(sup, 1)

    def test_imap_sync_sanitizes_html_and_inlines_cid_images(self):
        desk = self._make_desk({"SMTP_PASSWORD": "env-password"})
        msg = EmailMessage()
        msg["From"] = "Client <client@brand.example>"
        msg["To"] = "mark@gdenhance.agency"
        msg["Subject"] = "Formatted email with image"
        msg["Date"] = "Tue, 01 Dec 2026 15:00:00 -0600"
        msg["Message-ID"] = "<rich-1@brand.example>"
        msg.set_content("Plain fallback")
        msg.add_alternative(
            '<div><p>Hello <strong>Mark</strong>!</p><img src="cid:logo123"><script>alert(1)</script></div>',
            subtype="html",
        )
        msg.get_payload()[-1].add_related(b"FAKEJPG", maintype="image", subtype="jpeg", cid="<logo123>")
        raw = msg.as_bytes()

        fake_imap = MagicMock()
        fake_imap.select.return_value = ("OK", [b"1"])
        fake_imap.response.return_value = ("UIDVALIDITY", [b"7"])
        fake_imap.uid.side_effect = lambda cmd, *a: ("OK", [b"5"]) if cmd == "SEARCH" else ("OK", [(b"5 (BODY[] {10})", raw), b")"])

        with patch("mailbox.imaplib.IMAP4_SSL", return_value=fake_imap):
            res = desk.mailbox.sync_inbox(limit=10)
        self.assertEqual(res["synced"], 1)
        inbox = desk.dashboard()["inbox"]
        thread = desk.thread(inbox[0]["id"])
        html_saved = thread["messages"][0]["body_html"]
        self.assertIn("<strong>Mark</strong>", html_saved)
        self.assertIn("data:image/jpeg;base64,", html_saved)
        self.assertNotIn("<script>", html_saved)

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

    def test_personal_email_autofills_brackets_name_company_and_includes_unsubscribe(self):
        import re
        desk = self._make_desk({"SMTP_PASSWORD": "env-password"})
        desk.mailbox.save_signature({
            "name": "Mark Saffa",
            "title": "Co-Founder, GD Enhance",
            "phone": "918.779.8971",
            "mailing_address": "123 Main St, Tulsa, OK 74103",
            "include_banner": True,
            "include_in_inbox": True,
            "include_in_campaigns": True,
        }, field, Invalid)
        desk.import_csv({
            "list_name": "CRM Prospects",
            "confirm_consent": True,
            "csv": (
                "first_name,company,email,city,state,email_opt_in,consent_source,consent_at\n"
                "Alex Rivera,Sooner Dental,alex@sooner.example,Tulsa,Oklahoma,yes,form,2026-12-01T10:00:00Z\n"
            ),
        })

        # Recipient lookup detects CRM contact + company automatically
        lookup = desk.lookup_email_recipient("alex@sooner.example")
        self.assertTrue(lookup["found"])
        self.assertEqual(lookup["name"], "Alex Rivera")
        self.assertEqual(lookup["first_name"], "Alex")
        self.assertEqual(lookup["company"], "Sooner Dental")

        # Personal email sent WITHOUT passing name/company still detects CRM contact and replaces [first name] + [Company]
        desk.compose_email({
            "to": "alex@sooner.example",
            "subject": "Quick idea for [Company]",
            "body": "Hi [first name],\n\nLoved checking out [Company] in [city].",
            "request_id": "personal-crm-1",
        })
        fake_smtp = MagicMock()
        fake_smtp.__enter__.return_value = fake_smtp
        with patch("mailbox.smtplib.SMTP_SSL", return_value=fake_smtp):
            self.assertTrue(desk.dispatch())

        sent_msg = fake_smtp.send_message.call_args.args[0]
        self.assertEqual(sent_msg["Subject"], "Quick idea for Sooner Dental")
        # Stored thread & inbox subjects must also reflect the personalized subject, never raw [Company]
        alex_inbox = next(row for row in desk.dashboard()["inbox"] if row["address"] == "alex@sooner.example")
        self.assertEqual(alex_inbox["subject"], "Quick idea for Sooner Dental")
        alex_thread = desk.thread(alex_inbox["id"])
        self.assertEqual(alex_thread["messages"][-1]["subject"], "Quick idea for Sooner Dental")
        # Campaign subjects using [Company] / [company] normalize to canonical {company}
        camp_subj, camp_body, _, _ = desk.campaign_content({
            "channel": "email",
            "subject": "3 videos to help new patients book at [Company]",
            "body": "Hi [first name], quick idea for [company].",
        })
        self.assertEqual(camp_subj, "3 videos to help new patients book at {company}")
        self.assertEqual(camp_body, "Hi {first_name}, quick idea for {company}.")
        html_part = sent_msg.get_body(preferencelist=("html",)).get_content()
        text_part = sent_msg.get_body(preferencelist=("plain",)).get_content()
        self.assertIn("Hi Alex,", text_part)
        self.assertIn("Sooner Dental in Tulsa.", text_part)
        self.assertNotIn("[first name]", text_part)
        self.assertNotIn("[Company]", text_part)
        # Opt-out link & mailing address from Campaigns Builder signature settings are included!
        self.assertIn("123 Main St, Tulsa, OK 74103", html_part)
        self.assertIn(">unsubscribe here</a>", html_part)
        self.assertIn("https://gdenhance.group/unsubscribe/", html_part)
        self.assertIn("List-Unsubscribe", sent_msg)

        # Clicking the opt-out link from the personal email suppresses the contact cleanly
        token = re.search(r"https://gdenhance\.group/unsubscribe/([0-9]+-[0-9a-f]{64})", html_part).group(1)
        bulk = BulkCampaigns(desk)
        self.assertTrue(bulk.unsubscribe(token))

        # Personal email with explicit optional name & company on a brand-new recipient
        desk.compose_email({
            "to": "jordan@freshbrand.example",
            "name": "Jordan Lee",
            "company": "Fresh Brand Co",
            "subject": "Hello {first_name}",
            "body": "Hi [First Name],\n\nReaching out about {{company}}.",
            "request_id": "personal-new-2",
        })
        with patch("mailbox.smtplib.SMTP_SSL", return_value=fake_smtp):
            self.assertTrue(desk.dispatch())
        sent_msg2 = fake_smtp.send_message.call_args.args[0]
        self.assertEqual(sent_msg2["Subject"], "Hello Jordan")
        text_part2 = sent_msg2.get_body(preferencelist=("plain",)).get_content()
        self.assertIn("Hi Jordan,", text_part2)
        self.assertIn("Reaching out about Fresh Brand Co.", text_part2)
        self.assertIn("unsubscribe here", text_part2)

        # Brand-new recipient with no name/company entered infers first name from first.last@ and never leaks brackets
        desk.compose_email({
            "to": "taylor.brooks@example.org",
            "subject": "Quick note",
            "body": "Hi [first name], let's connect.",
            "request_id": "personal-infer-3",
        })
        with patch("mailbox.smtplib.SMTP_SSL", return_value=fake_smtp):
            self.assertTrue(desk.dispatch())
        sent_msg3 = fake_smtp.send_message.call_args.args[0]
        text_part3 = sent_msg3.get_body(preferencelist=("plain",)).get_content()
        self.assertIn("Hi Taylor, let's connect.", text_part3)
        self.assertNotIn("[first name]", text_part3)


if __name__ == "__main__":
    unittest.main()
