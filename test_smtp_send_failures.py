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

    def drop_good_mailbox(self):
        with self.desk.db(True) as db:
            db.execute("DELETE FROM mailboxes WHERE email='good@example.test'")

    def test_refused_mailbox_leaves_rotation_and_the_others_finish_the_run(self):
        self.send_all(smtplib.SMTPDataError(554, b"5.7.1 Message rejected: sending limit exceeded"), tries=20)
        run = self.bulk.report(self.run)
        self.assertEqual((run["status"], run["accepted"], run["issues"]), ("complete", 6, 0))
        deferred = self.rows("SELECT detail FROM bulk_attempts WHERE run_id=? AND status='defer'")
        self.assertEqual(len(deferred), 1)  # Tried once, then benched.
        self.assertIn("SMTP 554: 5.7.1 Message rejected: sending limit exceeded", deferred[0]["detail"])
        self.assertIn("taken out of rotation", deferred[0]["detail"])
        self.assertEqual(self.sent_today(), {"good@example.test": 6})
        bad, = [m for m in self.desk.mailbox.list_mailboxes() if m["email"] == "bad@example.test"]
        self.assertFalse(bad["healthy"])
        self.assertIn("SMTP 554", bad["health_error"])
        self.assertIn("Out of rotation: bad@example.test", self.bulk.status()["detail"])
        # Saving the mailbox again (after fixing it) puts it back in rotation.
        self.settings.live = False  # Skip the real connection test while saving.
        self.desk.mailbox.save_mailbox({"email": "bad@example.test", "daily_cap": 50, "password": "new"},
                                       address_for, field, number, Invalid)
        self.settings.live = True
        self.assertTrue(all(m["healthy"] for m in self.desk.mailbox.list_mailboxes()))

    def test_when_every_mailbox_is_refused_the_run_pauses_with_the_reason(self):
        self.drop_good_mailbox()
        self.send_all(smtplib.SMTPDataError(554, b"5.7.1 Account suspended"), tries=10)
        run = self.bulk.report(self.run)
        self.assertEqual((run["status"], run["accepted"], run["issues"]), ("paused", 0, 0))
        self.assertIn("SMTP 554: 5.7.1 Account suspended", run["paused_reason"])
        self.assertEqual(self.rows("SELECT COUNT(*) AS n FROM bulk_members WHERE run_id=? AND state='queued'")[0]["n"], 6)
        self.assertEqual(self.sent_today(), {})
        self.assertFalse(self.bulk.status()["ready"])

    def test_failure_streak_trips_the_breaker_and_requeue_sends_them_again(self):
        self.drop_good_mailbox()
        relay_denied = smtplib.SMTPRecipientsRefused({"x@example.test": (554, b"5.7.1 Relay access denied")})
        self.send_all(relay_denied, tries=20)
        run = self.bulk.report(self.run)
        self.assertEqual((run["status"], run["issues"], run["requeueable"]), ("paused", 5, 5))
        self.assertIn("the last 5 sends failed", run["paused_reason"])
        self.assertIn("Relay access denied", run["paused_reason"])
        self.assertEqual(run["metrics"]["failed"], 5)

        result = self.bulk.requeue({"id": self.run})
        self.assertEqual((result["requeued"], result["status"]), (5, "scheduled"))
        run = self.bulk.report(self.run)
        self.assertEqual((run["finished"], run["issues"], run["requeueable"], run["paused_reason"]), (0, 0, 0, ""))
        self.assertEqual(run["metrics"]["failed"], 0)

        self.send_all(None, tries=20)
        run = self.bulk.report(self.run)
        self.assertEqual((run["status"], run["accepted"], run["finished"], run["issues"]), ("complete", 6, 6, 0))
        self.assertEqual(self.bulk.requeue({"id": self.run})["requeued"], 0)

    def test_breaker_only_counts_sends_since_resume(self):
        self.drop_good_mailbox()
        relay_denied = smtplib.SMTPRecipientsRefused({"x@example.test": (554, b"5.7.1 Relay access denied")})
        self.send_all(relay_denied, tries=20)
        self.bulk.control({"id": self.run, "action": "resume"})
        self.assertEqual(self.bulk.report(self.run)["paused_reason"], "")
        self.send_all(relay_denied, tries=3)
        run = self.bulk.report(self.run)
        self.assertEqual((run["status"], run["issues"]), ("complete", 6))  # One more failure did not re-trip it.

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
