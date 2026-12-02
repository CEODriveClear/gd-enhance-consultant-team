"""Tests for AI Campaign Studio Google Docs / file attachments & niche template classification."""
from __future__ import annotations

import base64
import io
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from bulk_campaigns import BulkCampaigns
import campaign_attachments
from desk import Desk, Invalid, Settings
from providers import Providers


SAMPLE_PLAYBOOK = """
GD Enhance Cold Email Playbook

## Dentists & Dental Practices
Subject: Quick video idea for [Practice Name] in {{city}}
Hi [First Name],

We help dental practices in [City] bring in high-value implant & cosmetic patients with short-form video.
Open to a 10-minute look at how we'd position [Practice Name]?

Variant B
Subject: Growing implant consultations at [Practice Name]
Hi [First Name],

Saw [Practice Name] in [City] — we've built a predictable video funnel for dental offices. Worth a quick chat?

Follow-up 1
Subject: Re: Quick video idea for [Practice Name]
Hi [First Name],

Bumping this up in case you missed it — happy to send over 2 sample dental scripts tailored to [Practice Name].

## Law Firms & Personal Injury Attorneys
Subject: Inbound video cases for {{Firm Name}}
Hi [First Name],

We produce high-trust short-form video for attorneys in [State] that turns local viewers into signed cases for [Firm Name].
Want to see 3 examples we filmed for firms like yours?

## Med Spas & Aesthetics
Subject: Booking more aesthetic consults for [Company Name]
Hi [First Name],

We help med spas in [City] fill their treatment calendar with organic reels and paid video ads.
"""


def _make_docx_bytes(text: str) -> bytes:
    buf = io.BytesIO()
    paras = "".join(
        f"<w:p><w:r><w:t>{line.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')}</w:t></w:r></w:p>"
        for line in text.splitlines()
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{paras}</w:body></w:document>"
    )
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", xml.encode("utf-8"))
    return buf.getvalue()


class _FakeResponse:
    def __init__(self, body: str, final_url: str, content_type: str = "text/plain; charset=utf-8"):
        self._body = body.encode("utf-8")
        self._final_url = final_url
        self.headers = {"Content-Type": content_type}

    def read(self, n=-1):
        return self._body if n < 0 else self._body[:n]

    def geturl(self):
        return self._final_url

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class CampaignAttachmentsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        settings = Settings({"APP_DB": f"{self.tmp.name}/crm.db", "BUSINESS_NAME": "GD Enhance"})
        self.desk = Desk(settings, Providers(settings))
        self.bulk = BulkCampaigns(self.desk)

        # Seed a few opted-in email prospects across niches using real CRM tables
        with self.desk.db(True) as db:
            list_id = db.execute("INSERT INTO lists(name) VALUES ('GD Enhanced Prospect')").lastrowid
            rows = [
                ("Dr. Sarah Lane", "Sooner Dental", "sarah@soonerdental.test", "Tulsa", "Oklahoma", "US-OK", "dentists-dental-practices", "Dentists & Dental Practices"),
                ("Mark Holloway", "Holloway Injury Law", "mark@hollowaylaw.test", "Dallas", "Texas", "US-TX", "law-firms-attorneys", "Law Firms & Attorneys"),
                ("Tom Vance", "Apex Roofing OK", "tom@apexroofing.test", "Oklahoma City", "Oklahoma", "US-OK", "roofing-contractors", "Roofing Contractors"),
            ]
            for name, comp, email, city, state, reg, slug, niche_lbl in rows:
                pid = db.execute(
                    "INSERT INTO prospects(name, company, stage, created) VALUES (?,?,'new',1000)",
                    (name, comp),
                ).lastrowid
                cid = db.execute(
                    """INSERT INTO contacts(channel, address, name, opted_in, consent_source, consent_at, suppressed, lead_status)
                       VALUES ('email',?,?,1,'import','2026-01-01',0,'lead')""",
                    (email, name),
                ).lastrowid
                db.execute("INSERT INTO prospect_channels(contact_id, prospect_id) VALUES (?,?)", (cid, pid))
                db.execute("INSERT INTO list_members(list_id, contact_id) VALUES (?,?)", (list_id, cid))
                db.execute(
                    """INSERT INTO prospect_profiles(prospect_id, niche, niche_slug, city, region, location, country)
                       VALUES (?,?,?,?,?,?,'US')""",
                    (pid, niche_lbl, slug, city, reg, f"{city}, {state}"),
                )

    def test_google_doc_url_validation_blocks_ssrf(self):
        self.assertEqual(
            campaign_attachments.parse_google_doc_url("https://docs.google.com/document/d/1AbCdEfGhIjKlMnOpQrStUv/edit?usp=sharing"),
            ("id", "1AbCdEfGhIjKlMnOpQrStUv"),
        )
        self.assertEqual(
            campaign_attachments.parse_google_doc_url("https://docs.google.com/document/u/0/d/1AbCdEfGhIjKlMnOpQrStUv/edit"),
            ("id", "1AbCdEfGhIjKlMnOpQrStUv"),
        )
        self.assertEqual(
            campaign_attachments.parse_google_doc_url("https://docs.google.com/document/d/e/2PACX-1vTestPublishedDocId12345/pub"),
            ("pub", "2PACX-1vTestPublishedDocId12345"),
        )
        for bad in ("http://127.0.0.1/secret", "https://evil.example.com/document/d/1234567890123", "https://docs.google.com/spreadsheets/d/1234567890123"):
            with self.assertRaises(Invalid):
                campaign_attachments.parse_google_doc_url(bad)

    def test_private_google_doc_returns_clear_sharing_instructions(self):
        def fake_private(req, timeout=15):
            return _FakeResponse("<html>Sign in</html>", "https://accounts.google.com/ServiceLogin", "text/html")

        with self.assertRaises(Invalid) as ctx:
            campaign_attachments.fetch_google_doc(
                "https://docs.google.com/document/d/1AbCdEfGhIjKlMnOpQrStUv/edit",
                opener=fake_private,
            )
        self.assertIn("Anyone with the link", str(ctx.exception))

    def test_google_doc_attach_parse_and_niche_auto_populate_and_fallback(self):
        def fake_gdoc(req, timeout=15):
            return _FakeResponse(SAMPLE_PLAYBOOK, req.full_url)

        attached = self.bulk.attach_google_doc(
            {"url": "https://docs.google.com/document/d/1AbCdEfGhIjKlMnOpQrStUv/edit", "name": "Niche Cold Email Playbook"},
            opener=fake_gdoc,
        )
        att = attached["attachment"]
        self.assertEqual(att["name"], "Niche Cold Email Playbook")
        self.assertEqual(att["template_count"], 3)
        self.assertIn("Dentists & Dental Practices", att["detected_niches"])
        self.assertIn("Law Firms & Personal Injury Attorneys", att["detected_niches"])

        # Catalog exposes saved attachments
        cat = self.bulk.assistant_catalog()
        self.assertEqual(len(cat["attachments"]), 1)

        # 1) Dental prompt -> auto-populates Dental template (with normalized {company}, {city}, {first_name}, Variant B & Follow-up 1!)
        res_dental = self.bulk.assist({"prompt": "Pull all dentists in Oklahoma and build an email campaign"})
        self.assertTrue(res_dental["template_match"]["matched"])
        self.assertEqual(res_dental["template_match"]["attachment_name"], "Niche Cold Email Playbook")
        self.assertIn("{company}", res_dental["draft"]["subject"])
        self.assertIn("{city}", res_dental["draft"]["subject"])
        self.assertIn("implant & cosmetic patients", res_dental["draft"]["body"])
        self.assertIsNotNone(res_dental["draft"].get("variant_b"))
        self.assertIn("Growing implant consultations", res_dental["draft"]["variant_b"]["subject"])
        self.assertEqual(len(res_dental["draft"]["steps"]), 1)

        # 2) Law firm prompt -> auto-switches to Law Firms template
        res_law = self.bulk.assist({"prompt": "Now pull all law firms in Texas and build a campaign"})
        self.assertTrue(res_law["template_match"]["matched"])
        self.assertIn("Inbound video cases for {company}", res_law["draft"]["subject"])
        self.assertIn("signed cases", res_law["draft"]["body"])

        # 3) Roofing prompt (NOT in attached doc) -> falls back gracefully & generates fresh template
        res_roof = self.bulk.assist({"prompt": "Pull roofing leads in Oklahoma and build a campaign"})
        self.assertFalse(res_roof["template_match"]["matched"])
        self.assertTrue(res_roof["template_match"]["fallback_created"])
        self.assertTrue(res_roof["draft"]["subject"])
        self.assertTrue(res_roof["draft"]["body"])

        # 4) Toggle off -> attachment no longer used
        self.bulk.toggle_attachment({"id": att["id"], "enabled": False})
        res_off = self.bulk.assist({"prompt": "Pull all dentists in Oklahoma"})
        self.assertFalse(res_off["template_match"]["matched"])

        # 5) Refresh & Delete
        self.bulk.toggle_attachment({"id": att["id"], "enabled": True})
        ref = self.bulk.refresh_attachment({"id": att["id"]}, opener=fake_gdoc)
        self.assertEqual(ref["attachment"]["template_count"], 3)
        deleted = self.bulk.delete_attachment({"id": att["id"]})
        self.assertEqual(deleted["attachments"], [])

    def test_docx_file_upload_extracts_and_normalizes_templates(self):
        docx_bytes = _make_docx_bytes(SAMPLE_PLAYBOOK)
        res = self.bulk.attach_upload({
            "source_type": "file",
            "name": "agency-niche-templates.docx",
            "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "content_base64": base64.b64encode(docx_bytes).decode("ascii"),
        })
        att = res["attachment"]
        self.assertEqual(att["source_type"], "file")
        self.assertEqual(att["template_count"], 3)
        self.assertEqual(att["templates"][0]["subject"], "Quick video idea for {company} in {city}")

    def test_live_claude_mode_receives_attached_docs_and_falls_back_on_pulled_prospect_niche(self):
        self.bulk.attach_upload({
            "source_type": "paste",
            "name": "Pasted Playbook",
            "text": SAMPLE_PLAYBOOK,
        })
        self.bulk.s = Settings({
            "APP_DB": f"{self.tmp.name}/crm.db",
            "APP_MODE": "live",
            "PUBLIC_URL": "https://gdenhance.group",
            "ADMIN_PASSWORD": "x" * 32,
            "BUSINESS_MAILING_ADDRESS": "123 Main St, Tulsa, OK 74103",
            "ANTHROPIC_API_KEY": "test-key",
            "BUSINESS_NAME": "GD Enhance",
        })
        captured = {}

        def fake_claude(properties, system, message):
            captured["system"] = system
            captured["message"] = message
            return {
                "name": "Oklahoma Dental Campaign",
                "subject": "Quick video idea for [Practice Name] in {{city}}",
                "body": "Hi [First Name],\n\nWe help dental practices in [City] bring in implant patients.",
                "followups": [],
                "audience_key": "",
                "use_criteria": True,
                "criteria": {
                    "list_id": 0, "regions": ["US-OK"], "niches": ["dentists-dental-practices"],
                    "sub_niches": [], "countries": [], "email_verification": [],
                    "outreach_status": [], "owners": [], "headcounts": [], "stage": "", "called": "", "q": "",
                },
                "ab_enabled": False,
                "subject_b": "",
                "body_b": "",
                "matched_template_niche": "Dentists & Dental Practices",
                "used_attachment_name": "Pasted Playbook",
                "summary": "Pulled Oklahoma dental practices and loaded your Dental template.",
                "question": "",
            }

        with patch.object(self.bulk, "claude_draft", side_effect=fake_claude):
            out = self.bulk.assist({"prompt": "Pull all dentists in Oklahoma"})

        self.assertEqual(len(captured["message"]["attached_docs"]), 1)
        self.assertIsNotNone(captured["message"]["pre_matched_template"])
        self.assertTrue(out["template_match"]["matched"])
        self.assertEqual(out["template_match"]["niche"], "Dentists & Dental Practices")
        # Even if Claude echoes [Practice Name] / {{city}}, placeholders are normalized safely!
        self.assertEqual(out["draft"]["subject"], "Quick video idea for {company} in {city}")
        self.assertIn("Hi {first_name},", out["draft"]["body"])


if __name__ == "__main__":
    unittest.main()
