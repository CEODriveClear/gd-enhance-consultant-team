"""Campaign Studio launches show up in the Campaigns overview with full funnel metrics."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import campaign_metrics
from bulk_campaigns import BulkCampaigns
from desk import Desk, Settings
from providers import Providers
from test_crm_upgrades import FakeBulkSender


class CampaignMetricsTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = Settings({"APP_DB": str(Path(tmp.name) / "crm.sqlite3"), "ADMIN_PASSWORD": "x" * 32})
        self.desk = Desk(settings, Providers(settings))
        self.desk.import_csv({
            "list_name": "Leads", "confirm_consent": True,
            "csv": ("first_name,company,email,email_opt_in,consent_source,consent_at\n"
                    "Alice,Acme,alice@acme.test,yes,form,2026-01-01T00:00:00Z\n"
                    "Bob,Beta,bob@beta.test,yes,form,2026-01-01T00:00:00Z\n"
                    "Cara,Cove,cara@cove.test,yes,form,2026-01-01T00:00:00Z\n"
                    "Dan,Dune,dan@dune.test,yes,form,2026-01-01T00:00:00Z\n"),
        })
        self.bulk = BulkCampaigns(self.desk, FakeBulkSender())

    def test_launched_bulk_campaign_is_listed_with_rates(self):
        stamp = 1_800_000_000
        with patch("bulk_campaigns.now", side_effect=lambda: stamp), \
             patch("bulk_campaigns.time.time_ns", side_effect=lambda: stamp * 1_000_000_000):
            req = {"name": "Studio launch", "subject": "Hi {first_name}", "body": "Hello {first_name}",
                   "steps": [], "list_id": 1, "request_id": "metrics-1"}
            run_id = self.bulk.schedule({**req, **self.bulk.preview(req), "starts": "", "confirmed": True})["id"]

            # Freshly launched: listed even before anything is sent.
            listed = campaign_metrics.overview(self.desk)
            self.assertEqual([row["id"] for row in listed["bulk"]], [run_id])
            self.assertEqual(listed["bulk"][0]["metrics"]["audience"], 4)
            self.assertEqual(listed["bulk"][0]["metrics"]["send_rate"], 0.0)

            for _ in range(4):
                self.assertTrue(self.bulk.dispatch())
                stamp += 5

        with self.desk.db(True) as db:
            attempts = [r[0] for r in db.execute("SELECT id FROM bulk_attempts WHERE run_id=? ORDER BY id", (run_id,))]
            # One hard bounce, one closed deal.
            db.execute("UPDATE bulk_attempts SET delivery='bounced' WHERE id=?", (attempts[3],))
            # Alice was moved to Won after the email; Cara was already Won before it (not credited).
            alice = db.execute("""SELECT pc.prospect_id FROM prospect_channels pc JOIN contacts c ON c.id=pc.contact_id
                                   WHERE c.address='alice@acme.test'""").fetchone()[0]
            cara = db.execute("""SELECT pc.prospect_id FROM prospect_channels pc JOIN contacts c ON c.id=pc.contact_id
                                  WHERE c.address='cara@cove.test'""").fetchone()[0]
            db.execute("INSERT INTO prospect_events(prospect_id,kind,value,created) VALUES (?,'stage','won',?)",
                       (alice, stamp + 100))
            db.execute("INSERT INTO prospect_events(prospect_id,kind,value,created) VALUES (?,'stage','won',?)",
                       (cara, 1_700_000_000))
            db.execute("UPDATE prospects SET stage='won' WHERE id IN (?,?)", (alice, cara))

        # Open pixel: bad signature ignored, good one recorded once.
        self.assertFalse(self.bulk.record_open(f"{attempts[0]}-" + "0" * 32))
        self.assertTrue(self.bulk.record_open(self.bulk.open_token(attempts[0])))
        self.assertTrue(self.bulk.record_open(self.bulk.open_token(attempts[1])))
        self.assertIn("/o/", self.bulk.with_pixel("<html><body>x</body></html>", self.bulk.open_pixel(1)))

        self.desk.receive("email", "bob@beta.test", "Interested!", "imap:bob-1", received_at=stamp + 60)

        metrics = self.bulk.report(run_id)["metrics"]
        self.assertEqual(metrics["audience"], 4)
        self.assertEqual(metrics["reached"], 4)
        self.assertEqual(metrics["send_rate"], 100.0)
        self.assertEqual(metrics["failed"], 1)
        self.assertEqual(metrics["fail_rate"], 25.0)
        # Engagement rates use ``sent`` (accepted minus the bounced one) as the denominator.
        self.assertEqual(metrics["sent"], 3)
        self.assertEqual(metrics["opened"], 2)
        self.assertEqual(metrics["open_rate"], 66.7)
        self.assertEqual(metrics["replied"], 1)
        self.assertEqual(metrics["reply_rate"], 33.3)
        self.assertEqual(metrics["bounced"], 1)
        self.assertEqual(metrics["bounce_rate"], 25.0)        # bounced / attempts (3 sent + 1 failed)
        self.assertEqual(metrics["closed"], 1)
        self.assertEqual(metrics["close_rate"], 25.0)

        totals = campaign_metrics.overview(self.desk)["totals"]
        self.assertEqual(totals["closed"], 1)


if __name__ == "__main__":
    unittest.main()
