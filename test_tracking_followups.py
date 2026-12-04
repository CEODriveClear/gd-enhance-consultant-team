"""Follow-ups: engagement audience filters, per-campaign tracking toggle saved at launch, demo click."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import bulk_campaigns
from campaigns import Campaigns
from desk import Desk, Invalid, Settings
from providers import Providers
from segments import niche_slug
from test_campaigns import SEGMENT_CSV

DENTAL = niche_slug("Dentists & Dental Practices")


class Base(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        settings = Settings({"APP_DB": str(Path(folder.name) / "desk.sqlite")})
        self.desk = Desk(settings, Providers(settings))
        self.campaigns = Campaigns(self.desk)
        self.desk.import_csv({"list_name": "Leads", "csv": SEGMENT_CSV, "confirm_consent": True})

    def contact(self, address):
        with self.desk.db() as db:
            return db.execute("SELECT id FROM contacts WHERE address=?", (address,)).fetchone()["id"]

    def payload(self, **changes):
        return {"name": "Follow-ups", "channel": "email", "list_id": 0, "recipient_limit": 10, "after_contact_id": 0,
                "subject": "Hello {company}", "body": "Hi {first_name}, see https://acme.test/book thanks",
                "steps": [], "criteria": {"filters": {"niche": [DENTAL]}}, **changes}

    def launch(self, payload):
        draft = self.campaigns.save_draft({"draft_id": 0, "request_id": "r" + str(id(payload)), "payload": payload})
        preview = self.campaigns.preview(payload)
        return self.campaigns.launch({"draft_id": draft["id"], "version": draft["version"], "confirm_send": True,
                                      "expected_recipients": preview["count"], "audience_key": preview["audience_key"]})


class EngagementAudienceTest(Base):
    def setUp(self):
        super().setUp()
        self.riley, self.casey = self.contact("riley-dallas@example.test"), self.contact("casey-miami@example.test")
        with self.desk.db(True) as db:
            for contact, ref in ((self.riley, "m901"), (self.casey, "m902")):
                db.execute("INSERT INTO messages(contact_id,kind,status,body,due,created,updated,track_ref) "
                           "VALUES (?,?,?,?,0,0,0,?)", (contact, "initial", "sent", "x", ref))
            db.execute("INSERT INTO email_events(ref,contact_id,kind,link_idx,at,agent) VALUES ('m901',?,'click',0,100,'human')",
                       (self.riley,))
            db.execute("INSERT INTO email_events(ref,contact_id,kind,at,agent) VALUES ('m902',?,'open',100,'bot')",
                       (self.casey,))

    def addresses(self, engagement):
        criteria = {"filters": {"niche": [DENTAL]}, **({"engagement": engagement} if engagement else {})}
        roster = self.campaigns.segment_preview({"criteria": criteria})
        return sorted(row["address"] for row in roster["contacts"])

    def test_preview_filters_by_engagement(self):
        both = ["casey-miami@example.test", "riley-dallas@example.test"]
        self.assertEqual(self.addresses(""), both)
        self.assertEqual(self.addresses("opened"), ["riley-dallas@example.test"])
        self.assertEqual(self.addresses("clicked"), ["riley-dallas@example.test"])
        self.assertEqual(self.addresses("not_opened"), ["casey-miami@example.test"])

    def test_send_audience_uses_the_filter(self):
        with self.desk.db() as db:
            _, rows, _, _ = self.desk.audience(db, self.payload(criteria={
                "filters": {"niche": [DENTAL]}, "engagement": "not_opened"}))
        self.assertEqual([row["address"] for row in rows], ["casey-miami@example.test"])

    def test_invalid_value_and_saved_segment_round_trip(self):
        with self.assertRaises(Invalid):
            self.desk.prospect_criteria({"filters": {}, "engagement": "maybe"})
        self.assertNotIn("engagement", self.desk.prospect_criteria({"filters": {}}))
        saved = self.desk.save_segment({"name": "Clickers", "criteria": {
            "filters": {"niche": [DENTAL]}, "engagement": "clicked"}})
        self.assertEqual(saved["criteria"]["engagement"], "clicked")
        with self.desk.db() as db:
            _, rows, _, _ = self.desk.audience(db, {"channel": "email", "segment_id": saved["id"], "recipient_limit": 10})
        self.assertEqual([row["address"] for row in rows], ["riley-dallas@example.test"])

    def test_studio_criteria_count_the_filter(self):
        self.assertTrue(bulk_campaigns._criteria_active({"engagement": "opened"}))
        self.assertIn("Opened", bulk_campaigns._describe_criteria({"engagement": "opened"}))


class LaunchTrackingTest(Base):
    def stored(self, campaign):
        with self.desk.db() as db:
            return json.loads(db.execute("SELECT tracking_json FROM campaigns WHERE id=?", (campaign,)).fetchone()[0])

    def test_choice_is_saved_with_the_campaign(self):
        result = self.launch(self.payload(tracking={"opens": False, "clicks": True}))
        self.assertEqual(self.stored(result["campaign_id"]), {"opens": False, "clicks": True})
        # Queued messages already see the override, so no first send can beat it.
        self.assertFalse(self.desk.tracking.enabled("opens", json.dumps(self.stored(result["campaign_id"]))))
        self.assertTrue(self.desk.tracking.enabled("clicks", json.dumps(self.stored(result["campaign_id"]))))

    def test_default_is_no_override_and_junk_is_ignored(self):
        self.assertEqual(self.stored(self.launch(self.payload())["campaign_id"]), {})
        junk = self.payload(name="Junk", tracking={"opens": "no", "clicks": False, "x": 1})
        self.assertEqual(self.stored(self.launch(junk)["campaign_id"]), {"clicks": False})

    def test_bad_shape_is_rejected(self):
        with self.assertRaises(Invalid):
            self.campaigns.save_draft({"draft_id": 0, "request_id": "bad", "payload": self.payload(tracking="off")})


class DemoClickTest(Base):
    def accepted_message(self, body):
        self.launch(self.payload(body=body))
        self.assertTrue(self.desk.dispatch())
        with self.desk.db() as db:
            return db.execute("SELECT id FROM messages WHERE status='accepted' ORDER BY id").fetchone()["id"]

    def events(self, message):
        with self.desk.db() as db:
            return [tuple(r) for r in db.execute(
                "SELECT kind,agent,link_idx FROM email_events WHERE message_id=? ORDER BY id", (message,))]

    def test_click_is_recorded_as_a_human_on_the_first_link(self):
        message = self.accepted_message("Hi {first_name}, see https://acme.test/book and https://acme.test/more")
        self.desk.demo_open(message, click=True)
        clicks = [e for e in self.events(message) if e[0] == "click"]
        self.assertEqual(clicks, [("click", "human", 0)])

    def test_plain_open_still_works_and_click_needs_a_link(self):
        message = self.accepted_message("Hi {first_name}, no links here")
        self.desk.demo_open(message)
        with self.desk.db() as db:
            self.assertIsNotNone(db.execute("SELECT opened FROM messages WHERE id=?", (message,)).fetchone()[0])
        with self.assertRaisesRegex(Invalid, "no tracked link"):
            self.desk.demo_open(message, click=True)


if __name__ == "__main__":
    unittest.main()
