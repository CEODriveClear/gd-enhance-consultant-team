"""Phone directory, bulk SMS consent, one-to-one texts, and large SMS campaigns."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from campaigns import Campaigns
from desk import Desk, Invalid, Settings
from providers import Providers
import sms_center

CSV = "first_name,company,email,Cell Phone\n" + "".join(
    f"Person{i},Co {i},p{i}@example.test,+1918555{i:04d}\n" for i in range(1, 1201)
)


class SmsCenterTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        settings = Settings({"APP_DB": str(Path(folder.name) / "desk.sqlite")})
        self.desk = Desk(settings, Providers(settings))
        self.campaigns = Campaigns(self.desk)
        self.desk.import_csv({"list_name": "Phones", "csv": CSV})
        while self.desk.process_import(lambda: False):
            pass

    def test_phone_directory_counts_and_search(self):
        summary = sms_center.summary(self.desk)
        self.assertEqual((summary["total"], summary["ready"], summary["needs_consent"]), (1200, 0, 1200))
        self.assertEqual(summary["lists"][0]["phones"], 1200)
        page = sms_center.directory(self.desk, {"q": "Person12"})
        self.assertTrue(all("Person12" in row["name"] for row in page["phones"]))
        self.assertEqual(sms_center.directory(self.desk, {"q": "5550007"})["phones"][0]["phone"], "+19185550007")
        first = sms_center.directory(self.desk, {})
        self.assertEqual((first["total"], len(first["phones"]), first["next"]), (1200, 50, 50))

    def test_bulk_consent_then_campaign_over_one_thousand(self):
        with self.assertRaises(Invalid):
            sms_center.record_consent(self.desk, {"all": True, "list_id": 1, "source": "Signup form"})
        result = sms_center.record_consent(self.desk, {"all": True, "list_id": 1, "source": "Signup form",
                                                       "confirm_consent": True})
        self.assertEqual(result["updated"], 1200)
        self.assertEqual(sms_center.summary(self.desk, {"list_id": 1})["ready"], 1200)
        payload = {"name": "Text blast", "channel": "sms", "list_id": 1, "recipient_limit": 10000,
                   "after_contact_id": 0, "subject": "", "body": "Hi {first_name}, quick question?", "steps": []}
        draft = self.campaigns.save_draft({"draft_id": 0, "request_id": "sms-big", "payload": payload})
        preview = self.campaigns.preview(payload)
        self.assertEqual(preview["count"], 1200)
        launched = self.campaigns.launch({"draft_id": draft["id"], "version": draft["version"], "confirm_send": True,
                                          "expected_recipients": 1200, "audience_key": preview["audience_key"]})
        self.assertEqual(launched["queued"], 1200)

    def test_compose_requires_permission_and_blocks_opt_outs(self):
        with self.assertRaises(Invalid):
            sms_center.compose(self.desk, {"to": "(918) 555-0001", "body": "Hi", "request_id": "a"})
        sent = sms_center.compose(self.desk, {"to": "(918) 555-0001", "body": "Hi", "request_id": "b",
                                              "confirm_consent": True})
        self.assertEqual(sms_center.lookup(self.desk, {"phone": "9185550001"})["status"], "ready")
        thread = self.desk.thread(sent["contact_id"])
        self.assertEqual(thread["messages"][-1]["body"], "Hi")
        new = sms_center.compose(self.desk, {"to": "+14055550199", "name": "Walk In", "body": "Hello",
                                             "request_id": "c", "confirm_consent": True})
        self.assertTrue(new["queued"])
        self.desk.receive("sms", "+19185550001", "STOP", "stop-1")
        with self.assertRaises(Invalid):
            sms_center.compose(self.desk, {"to": "+19185550001", "body": "Again", "request_id": "d",
                                           "confirm_consent": True})

    def test_every_list_is_offered_and_odd_phone_headers_import(self):
        self.desk.import_csv({"list_name": "Emails only", "csv": "email\nsolo@example.test\n"})
        self.desk.import_csv({"list_name": "Direct dials", "csv":
                              "first_name,email,Company Phone,Direct Dial\nRay,ray@example.test,4055550100,918-555-0999 ext 4\n"})
        while self.desk.process_import(lambda: False):
            pass
        lists = {row["name"]: row["phones"] for row in sms_center.summary(self.desk)["lists"]}
        self.assertEqual((lists["Emails only"], lists["Direct dials"]), (0, 1))
        self.assertEqual(sms_center.lookup(self.desk, {"phone": "9185550999"})["status"], "needs_consent")

    def test_numbers_saved_on_email_contacts_become_textable(self):
        with self.desk.db(True) as db:
            contact = db.execute("SELECT id FROM contacts WHERE channel='email' AND address='p5@example.test'").fetchone()["id"]
            db.execute("DELETE FROM list_members WHERE contact_id IN (SELECT id FROM contacts WHERE channel='sms')")
            db.execute("DELETE FROM prospect_channels WHERE contact_id IN (SELECT id FROM contacts WHERE channel='sms')")
            db.execute("DELETE FROM contacts WHERE channel='sms'")
        self.desk.set_contact_phone({"contact_id": contact, "phone": "(405) 555-0123"})
        page = sms_center.directory(self.desk, {"list_id": 1})
        self.assertEqual([row["phone"] for row in page["phones"]], ["+14055550123"])
        self.assertTrue(page["phones"][0]["prospect_id"])


if __name__ == "__main__":
    unittest.main()
