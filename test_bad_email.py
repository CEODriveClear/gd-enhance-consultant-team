"""Bounced/refused emails move prospects to the Bad email tab; the pipeline board lists only responders."""

from email import policy
from email.parser import BytesParser
import tempfile
import time
import unittest
from pathlib import Path

import bounces
import prospects
from desk import Invalid
from test_crm_features import make_test_desk


DSN = b"""From: Mail Delivery Subsystem <mailer-daemon@mail.example.net>
To: sales@gdenhance.test
Subject: Undelivered Mail Returned to Sender
MIME-Version: 1.0
Content-Type: multipart/report; report-type=delivery-status; boundary="b1"

--b1
Content-Type: text/plain

This is the mail system. Your message could not be delivered.

--b1
Content-Type: message/delivery-status

Reporting-MTA: dns; mail.example.net

Final-Recipient: rfc822; {rcpt}
Action: {action}
Status: {status}
Diagnostic-Code: smtp; 550 5.1.1 user unknown

--b1--
"""


def dsn(rcpt="gone@example.com", action="failed", status="5.1.1"):
    raw = DSN.replace(b"{rcpt}", rcpt.encode()).replace(b"{action}", action.encode()).replace(b"{status}", status.encode())
    return BytesParser(policy=policy.default).parsebytes(raw)


class BounceParsingTest(unittest.TestCase):
    def test_delivery_report_permanent_failure(self):
        message = dsn()
        self.assertEqual(bounces.failed_recipients(message, "mailer-daemon@mail.example.net", message["Subject"], ""),
                         ["gone@example.com"])

    def test_delivery_report_delay_is_ignored(self):
        message = dsn(action="delayed", status="4.4.1")
        self.assertEqual(bounces.failed_recipients(message, "mailer-daemon@mail.example.net", message["Subject"], ""), [])

    def test_text_fallback_needs_permanent_wording(self):
        sender, subject = "postmaster@outlook.test", "Undeliverable: Quick question"
        hard = "Your message to lost@example.com couldn't be delivered. 550 5.1.10 Recipient not found."
        soft = "Delivery to lost@example.com has been delayed. The server will retry."
        self.assertEqual(bounces.failed_recipients(None, sender, subject, hard, own_addresses=("me@gd.test",)),
                         ["lost@example.com"])
        self.assertEqual(bounces.failed_recipients(None, sender, subject, soft), [])

    def test_ordinary_reply_is_not_a_bounce(self):
        self.assertEqual(bounces.failed_recipients(None, "jane@example.com", "Re: hello",
                                                   "This address does not exist anymore, email bob@example.com"), [])

    def test_refused_recipient_detail(self):
        self.assertTrue(bounces.is_bad_recipient("Recipient email address was rejected by the mail server."))
        self.assertFalse(bounces.is_bad_recipient("Mail server is temporarily busy (SMTP 451). Will retry."))


class BadEmailStageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.desk = make_test_desk(Path(self.tmp.name) / "crm.db")

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, name, email, *, emailed=True, replied=False):
        record = self.desk.create_prospect({"name": name, "email": email})
        pid = record["id"] if isinstance(record, dict) and "id" in record else record
        with self.desk.db(True) as db:
            cid = db.execute("SELECT contact_id FROM prospect_channels WHERE prospect_id=?", (pid,)).fetchone()[0]
            stamp = int(time.time())
            if emailed:
                db.execute("""INSERT INTO messages(contact_id,kind,body,status,due,created,updated)
                              VALUES (?,'initial','Hi','accepted',?,?,?)""", (cid, stamp, stamp, stamp))
            if replied:
                db.execute("""INSERT INTO messages(contact_id,kind,body,status,due,created,updated)
                              VALUES (?,'inbound','Sounds good','received',?,?,?)""", (cid, stamp, stamp, stamp))
        return pid, cid

    def stage(self, pid):
        with self.desk.db() as db:
            return db.execute(f"SELECT {prospects.STAGE_SQL} AS stage FROM prospects p WHERE p.id=?", (pid,)).fetchone()[0]

    def test_bounce_marks_bad_email_and_suppresses(self):
        pid, cid = self.add("Gone", "gone@example.com")
        self.assertEqual(self.stage(pid), "attempted")
        with self.desk.db(True) as db:
            self.assertEqual(self.desk.mark_bad_email(db, "gone@example.com", "Hard bounce"), 1)
        self.assertEqual(self.stage(pid), "bad_email")
        with self.desk.db() as db:
            row = db.execute("SELECT suppressed,bad_email,bad_email_reason FROM contacts WHERE id=?", (cid,)).fetchone()
        self.assertEqual(tuple(row), (1, 1, "Hard bounce"))

    def test_never_emailed_address_is_left_alone(self):
        pid, _ = self.add("Fresh", "fresh@example.com", emailed=False)
        with self.desk.db(True) as db:
            self.assertEqual(self.desk.mark_bad_email(db, "fresh@example.com"), 0)
        self.assertEqual(self.stage(pid), "new")

    def test_reply_outranks_bounce(self):
        pid, _ = self.add("Replied", "replied@example.com", replied=True)
        with self.desk.db(True) as db:
            self.desk.mark_bad_email(db, "replied@example.com")
        self.assertEqual(self.stage(pid), "engaged")

    def test_postmark_hard_bounce_marks_bad_email(self):
        pid, _ = self.add("Hard", "hard@example.com")
        self.desk.delivery_event("email", "", "hard@example.com", "bounced", "Email hard bounced", suppress=True)
        self.assertEqual(self.stage(pid), "bad_email")

    def test_spam_complaint_is_not_bad_email(self):
        pid, _ = self.add("Angry", "angry@example.com")
        self.desk.delivery_event("email", "", "angry@example.com", "bounced", "Spam complaint", suppress=True)
        self.assertEqual(self.stage(pid), "attempted")

    def test_board_shows_only_responders(self):
        sent, _ = self.add("Sent only", "sent@example.com")
        replied, _ = self.add("Replied", "yes@example.com", replied=True)
        bounced, _ = self.add("Bounced", "bounce@example.com")
        with self.desk.db(True) as db:
            self.desk.mark_bad_email(db, "bounce@example.com")
        board = self.desk.pipeline_board({})
        self.assertEqual([c["id"] for c in board["columns"]], list(prospects.BOARD_STAGES))
        on_board = {card["id"] for column in board["columns"] for card in column["cards"]}
        self.assertEqual(on_board, {replied})
        self.assertNotIn(sent, on_board)
        self.assertNotIn(bounced, on_board)

    def test_bad_email_cannot_be_set_by_hand(self):
        pid, _ = self.add("Manual", "manual@example.com")
        with self.assertRaises(Invalid):
            self.desk.prospect_stage({"prospect_id": pid, "stage": "bad_email"})

    def test_bad_email_is_filterable(self):
        pid, _ = self.add("Filter", "filter@example.com")
        with self.desk.db(True) as db:
            self.desk.mark_bad_email(db, "filter@example.com")
        self.add("Other", "other@example.com")
        snap = self.desk.prospect_map({"list_id": 0, "q": "", "called": "", "stage": "bad_email", "after": 0})
        totals = {row["id"]: row["total"] for row in snap["stages"]}
        self.assertEqual(totals["bad_email"], 1)
        self.assertEqual(snap["matched"], 1)


if __name__ == "__main__":
    unittest.main()
