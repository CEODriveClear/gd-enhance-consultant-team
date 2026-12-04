"""A mailbox the server refuses must pause the campaign, not burn through the audience or the daily cap."""

from datetime import date
from pathlib import Path
import smtplib
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from bulk_campaigns import BulkCampaigns
from desk import Desk, Invalid, Settings, address_for, field, number
from mailbox import SmtpBulk
from providers import Providers


class SmtpFailureTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.settings = Settings({"APP_DB": str(Path(directory.name) / "crm.sqlite3")})
        self.desk = Desk(self.settings, Providers(self.settings))
        self.stamp = 1_800_000_000
        for target, clock in (("now", lambda: self.stamp), ("time.time_ns", lambda: self.stamp * 1_000_000_000)):
            patcher = patch("bulk_campaigns." + target, side_effect=clock)
            patcher.start()
            self.addCleanup(patcher.stop)
        csv = "first_name,company,email\n" + "\n".join(f"Riley,Sample,lead{i}@example.test" for i in range(6))
        self.desk.import_csv({"list_name": "Sample", "csv": csv, "confirm_consent": True})
        mailbox = self.desk.mailbox
        for email in ("good@example.test", "bad@example.test"):
            mailbox.save_mailbox({"email": email, "daily_cap": 50}, address_for, field, number, Invalid)
        self.settings.live = True
        self.bulk = BulkCampaigns(self.desk, SmtpBulk(self.settings, mailbox))
        data = {"name": "Run", "subject": "For {company}", "body": "Hello {first_name}",
                "request_id": "run", "list_id": 1}
        self.run = self.bulk.schedule({**data, **self.bulk.preview(data), "starts": "", "confirmed": True})["id"]

    def connect(self, error):
        def opened(creds, timeout=20):
            conn = MagicMock()
            conn.__enter__.return_value = conn
            if creds["email"] == "bad@example.test" and error:
                conn.send_message.side_effect = error
            return conn
        return patch.object(self.desk.mailbox, "_open_smtp", side_effect=opened)

    def send_all(self, error, tries=10):
        with self.connect(error):
            for _ in range(tries):
                self.bulk.dispatch()
                self.stamp += 5

    def rows(self, sql):
        with self.desk.db() as db:
            return [dict(r) for r in db.execute(sql, (self.run,))]

    def sent_today(self):
        with self.desk.db() as db:
            return {r["email"]: r["sent_today"] for r in db.execute(
                "SELECT email,sent_today FROM mailboxes WHERE sent_day=? AND sent_today>0",
                (date.today().isoformat(),))}

    def test_server_refusing_a_mailbox_pauses_the_run_and_keeps_prospects_queued(self):
        self.send_all(smtplib.SMTPDataError(554, b"5.7.1 Message rejected: sending limit exceeded"))
        run = self.bulk.report(self.run)
        self.assertEqual(run["status"], "paused")
        self.assertEqual(run["issues"], 0)
        paused = self.rows("SELECT status,detail FROM bulk_attempts WHERE run_id=? AND status!='accepted'")
        self.assertEqual([p["status"] for p in paused], ["pause"])
        self.assertIn("SMTP 554: 5.7.1 Message rejected: sending limit exceeded", paused[0]["detail"])
        self.assertIn("bad@example.test", paused[0]["detail"])
        queued = self.rows("SELECT COUNT(*) AS n FROM bulk_members WHERE run_id=? AND state='queued'")[0]["n"]
        self.assertEqual(queued + run["accepted"], 6)
        self.assertNotIn("bad@example.test", self.sent_today())  # The refused send did not use up its cap.

    def test_refused_recipient_fails_only_that_prospect_and_the_run_keeps_going(self):
        refused = smtplib.SMTPRecipientsRefused({"x@example.test": (550, b"5.1.1 No such user")})
        self.send_all(refused, tries=20)
        run = self.bulk.report(self.run)
        self.assertEqual((run["status"], run["accepted"] + run["issues"]), ("complete", 6))
        self.assertGreater(run["issues"], 0)
        failed = self.rows("SELECT detail FROM bulk_attempts WHERE run_id=? AND status='failed'")
        self.assertIn("SMTP 550: 5.1.1 No such user", failed[0]["detail"])
        self.assertEqual(self.sent_today(), {"good@example.test": run["accepted"]})

    def test_temporary_refusal_retries_without_using_the_cap(self):
        self.send_all(smtplib.SMTPDataError(451, b"4.7.1 Try again later"), tries=1)
        self.send_all(smtplib.SMTPDataError(451, b"4.7.1 Try again later"), tries=1)
        statuses = [r["status"] for r in self.rows("SELECT status FROM bulk_attempts WHERE run_id=? ORDER BY id")]
        self.assertIn("retry", statuses)
        self.assertEqual(self.bulk.report(self.run)["status"], "scheduled")
        self.assertNotIn("bad@example.test", self.sent_today())

    def test_crash_while_preparing_an_email_pauses_instead_of_becoming_unknown(self):
        with patch.object(self.desk, "render", side_effect=KeyError("first_name")):
            self.assertTrue(self.bulk.dispatch())
        attempt, = self.rows("SELECT status,detail FROM bulk_attempts WHERE run_id=?")
        self.assertEqual(attempt["status"], "pause")
        self.assertIn("KeyError", attempt["detail"])
        self.assertEqual(self.bulk.report(self.run)["status"], "paused")
        self.assertEqual(self.sent_today(), {})


if __name__ == "__main__":
    unittest.main()
