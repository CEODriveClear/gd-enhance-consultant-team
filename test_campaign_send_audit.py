"""Audit of the Campaign Studio send path: review counts, who gets sent, how often, when, and the report numbers.

Every test drives the real ``preview`` -> ``schedule`` -> ``dispatch`` code with a fake transport and a fixed
clock, then checks the outcome against rows counted by hand.
"""

from collections import Counter
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

import campaign_metrics
from bulk_campaigns import BulkCampaigns
from desk import Desk, Invalid, Settings
from providers import Providers
from ses_bulk import SendError

T0 = 1_800_000_000          # Friday 2027-01-15 08:00 UTC
HOUR = 3600
DAY = 86400
CHICAGO = ZoneInfo("America/Chicago")
LEADS = ("first_name,company,email,phone,city,state,country\n"
         "Ann,Acme,ann@a.test,,Tulsa,Oklahoma,United States\n"
         "Ben,Beta,BEN@b.test,,Tulsa,Oklahoma,United States\n"     # same address as the next row (case differs)
         "Ben2,Beta,ben@b.test,,Tulsa,Oklahoma,United States\n"
         "Cal,Cove,,405-555-0101,Norman,Oklahoma,United States\n"   # no email at all
         "Dee,Dune,dee@d.test,,Austin,Texas,United States\n"
         "Eve,Echo,eve@e.test,,Tulsa,Oklahoma,United States\n")    # suppressed below
SECOND = ("first_name,company,email,city,state,country\n"
          "Ann,Acme,ann@a.test,Tulsa,Oklahoma,United States\n"       # in both lists
          "Fay,Fern,fay@f.test,Tulsa,Oklahoma,United States\n")


class Sender:
    """Fake transport: records every accepted send; ``errors`` holds outcomes to raise, one per call."""

    def __init__(self, cap=5000):
        self.cap = cap
        self.calls = []
        self.accepted = []
        self.errors = []

    def status(self):
        return {"ready": True, "cap": self.cap, "available": self.cap, "rate": 20, "detail": "", "demo": True}

    def send(self, address, subject, body, url, attempt):
        self.calls.append(address)
        if self.errors:
            outcome = self.errors.pop(0)
            if outcome:
                raise SendError(f"Fake {outcome}", outcome)
        self.accepted.append((address, subject, attempt))
        return f"fake-{attempt}"


class AuditBase(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.settings = Settings({"APP_DB": str(Path(directory.name) / "crm.sqlite3"),
                                  "SES_EVENT_TOPIC_ARN": "arn:aws:sns:us-east-1:123456789012:feedback"})
        self.desk = Desk(self.settings, Providers(self.settings))
        self.sender = Sender()
        self.bulk = BulkCampaigns(self.desk, self.sender)
        self.stamp = T0
        for target, clock in (("now", lambda: self.stamp), ("time.time_ns", lambda: self.stamp * 1_000_000_000)):
            patcher = patch("bulk_campaigns." + target, side_effect=clock)
            patcher.start()
            self.addCleanup(patcher.stop)

    # -- helpers ------------------------------------------------------------------------------------------------
    def rows(self, sql, args=()):
        with self.desk.db() as db:
            return [dict(row) for row in db.execute(sql, args)]

    def value(self, sql, args=()):
        with self.desk.db() as db:
            return db.execute(sql, args).fetchone()[0]

    def contact(self, address):
        return self.value("SELECT id FROM contacts WHERE channel='email' AND address=?", (address,))

    def prospect(self, address):
        return self.value("""SELECT pc.prospect_id FROM prospect_channels pc JOIN contacts c ON c.id=pc.contact_id
                             WHERE c.address=?""", (address,))

    def message(self, request_id, **changes):
        return {"name": "Audit", "subject": "For {company}", "body": "Hello {first_name}",
                "request_id": request_id, **changes}

    def launch(self, audience, request_id, **changes):
        """Review then schedule exactly the way Campaign Studio does (only the quote's key fields go back)."""
        draft = {**self.message(request_id, **changes), **audience}
        quote = self.bulk.preview(draft)
        run = self.bulk.schedule({**draft, "eligible": quote["eligible"], "audience_key": quote["audience_key"],
                                  "daily_cap": quote["daily_cap"], "confirmed": True})["id"]
        return quote, run

    def members(self, run):
        return {row["address"]: row["variant"] for row in self.rows(
            """SELECT c.address, bm.variant FROM bulk_members bm JOIN contacts c ON c.id=bm.contact_id
               WHERE bm.run_id=?""", (run,))}

    def drain(self, times=20, step=5):
        for _ in range(times):
            self.bulk.dispatch()
            self.stamp += step

    def sends_per_step(self, run):
        return Counter((row["address"], row["step"]) for row in self.rows(
            """SELECT c.address, a.step FROM bulk_attempts a JOIN contacts c ON c.id=a.contact_id
               WHERE a.run_id=? AND a.status='accepted'""", (run,)))


class ReviewMatchesScheduleTest(AuditBase):
    def setUp(self):
        super().setUp()
        self.desk.import_csv({"list_name": "Leads", "csv": LEADS, "confirm_consent": True})
        self.desk.import_csv({"list_name": "Second", "csv": SECOND, "confirm_consent": True})
        with self.desk.db(True) as db:
            self.desk.suppress(db, "email", "eve@e.test")
        self.texas = self.desk.save_segment({"name": "Texas", "criteria": {"filters": {"region": ["US-TX"]}}})

    def audiences(self):
        ann, cal, eve = (self.value("SELECT id FROM prospects WHERE name=?", (name,)) for name in ("Ann", "Cal", "Eve"))
        return [
            ({"list_id": 1}, {"ann@a.test", "ben@b.test", "dee@d.test"}, 1),
            ({"list_id": 2}, {"ann@a.test", "fay@f.test"}, 0),
            ({"criteria": {"list_id": 1, "filters": {"region": ["US-OK"]}}}, {"ann@a.test", "ben@b.test"}, 1),
            ({"criteria": {"list_id": 1}}, {"ann@a.test", "ben@b.test", "dee@d.test"}, 1),
            ({"criteria": {"filters": {"region": ["US-OK"]}}}, {"ann@a.test", "ben@b.test", "fay@f.test"}, 1),
            ({"criteria": {"q": "Dune"}}, {"dee@d.test"}, 0),
            ({"criteria": {}, "all_prospects": True}, {"ann@a.test", "ben@b.test", "dee@d.test", "fay@f.test"}, 1),
            ({"segment_id": self.texas["id"]}, {"dee@d.test"}, 0),
            ({"prospect_ids": [ann, cal, eve, 999_999]}, {"ann@a.test"}, 1),
        ]

    def test_review_count_equals_scheduled_recipients_for_every_audience_mode(self):
        self.assertEqual(self.value("SELECT COUNT(*) FROM contacts WHERE address='ben@b.test'"), 1)  # deduplicated
        for index, (audience, expected, excluded) in enumerate(self.audiences()):
            for indexed in (True, False):
                with self.subTest(audience=audience, indexed=indexed), \
                        patch("prospect_scale.ready", return_value=False) if not indexed else nullcontext():
                    shown = self.bulk.audience_preview(audience)
                    quote, run = self.launch(audience, f"mode-{index}-{indexed}")
                    scheduled = self.members(run)
                    self.assertEqual(set(scheduled), expected)
                    self.assertEqual((shown["eligible"], quote["eligible"], len(scheduled)), (len(expected),) * 3)
                    self.assertEqual((shown["excluded"], quote["excluded"]), (excluded, excluded))
                    self.assertEqual(self.bulk.report(run)["eligible"], len(expected))
                    self.assertEqual(quote["planned"], len(expected))
                    self.assertNotIn("eve@e.test", scheduled)

    def test_ab_split_and_followups_match_the_review(self):
        audience = {"criteria": {}, "all_prospects": True}
        quote, run = self.launch(audience, "ab", variant_b={"subject": "Alt for {company}", "body": "Hi {first_name}"},
                                 steps=[{"hours": 24, "body": "Following up"}, {"hours": 72, "body": "Last note"}])
        scheduled = Counter(self.members(run).values())
        self.assertEqual(quote["variant_split"], {"a": scheduled["A"], "b": scheduled["B"]})
        self.assertEqual((scheduled["A"], scheduled["B"]), (2, 2))
        self.assertEqual(quote["planned"], 4 * 3)
        report = self.bulk.report(run)
        self.assertEqual({v["variant"]: v["recipients"] for v in report["variants"]}, {"A": 2, "B": 2})

    def test_schedule_refuses_an_audience_that_changed_after_review(self):
        ann = self.prospect("ann@a.test")
        dee = self.prospect("dee@d.test")
        changes = [
            ({"criteria": {"filters": {"region": ["US-OK"]}}},
             lambda: self.desk.suppress_contact(self.contact("fay@f.test"))),
            ({"segment_id": self.texas["id"]},
             lambda: self.desk.import_csv({"list_name": "Third", "confirm_consent": True,
                                           "csv": "first_name,email,state,country\nGus,gus@g.test,Texas,United States"})),
            ({"list_id": 1}, lambda: self.desk.import_csv({"list_name": "Leads", "confirm_consent": True,
                                                           "csv": "first_name,email\nHal,hal@h.test"})),
            ({"prospect_ids": [ann, dee]}, lambda: self.desk.delete_prospects([dee])),
        ]
        for index, (audience, change) in enumerate(changes):
            with self.subTest(audience=audience):
                draft = {**self.message(f"stale-{index}"), **audience}
                quote = self.bulk.preview(draft)
                change()
                with self.assertRaisesRegex(Invalid, "audience changed"):
                    self.bulk.schedule({**draft, "eligible": quote["eligible"], "audience_key": quote["audience_key"],
                                        "daily_cap": quote["daily_cap"], "confirmed": True})
        self.assertEqual(self.bulk.runs()["campaigns"], [])
        self.assertEqual(self.value("SELECT COUNT(*) FROM bulk_members"), 0)

    def test_schedule_requires_the_reviewed_count_and_key(self):
        draft = {**self.message("tampered"), "list_id": 1}
        quote = self.bulk.preview(draft)
        approved = {**draft, "eligible": quote["eligible"], "audience_key": quote["audience_key"],
                    "daily_cap": quote["daily_cap"], "confirmed": True}
        with self.assertRaisesRegex(Invalid, "audience changed"):
            self.bulk.schedule({**approved, "eligible": quote["eligible"] + 1})
        with self.assertRaisesRegex(Invalid, "audience_key"):
            self.bulk.schedule({key: value for key, value in approved.items() if key != "audience_key"})
        with self.assertRaisesRegex(Invalid, "Confirm"):
            self.bulk.schedule({**approved, "confirmed": False})
        self.assertEqual(self.bulk.runs()["campaigns"], [])
        run = self.bulk.schedule(approved)["id"]
        self.assertEqual(self.bulk.schedule(approved)["id"], run)       # a double click schedules once
        self.assertEqual(len(self.bulk.runs()["campaigns"]), 1)


class DispatchTest(AuditBase):
    def setUp(self):
        super().setUp()
        csv = "first_name,company,email\n" + "\n".join(f"P{i},Co{i},p{i}@x.test" for i in range(4))
        self.desk.import_csv({"list_name": "Four", "csv": csv, "confirm_consent": True})

    def test_people_who_opt_out_after_scheduling_are_never_sent_any_further_step(self):
        _, run = self.launch({"list_id": 1}, "optout", steps=[{"hours": 24, "body": "Following up"}])
        with self.desk.db(True) as db:                                   # opted out before their first email
            self.desk.suppress(db, "email", "p3@x.test")
        self.drain(6)
        self.assertEqual(sorted(a for a, _, _ in self.sender.accepted), ["p0@x.test", "p1@x.test", "p2@x.test"])
        # After the first email: one replies STOP, one uses the unsubscribe link.
        self.desk.receive("email", "p0@x.test", "STOP", "imap:p0-stop", received_at=self.stamp)
        self.assertTrue(self.bulk.unsubscribe(self.bulk.token(self.contact("p1@x.test"))))
        self.stamp += DAY + HOUR
        self.drain(6)
        self.assertEqual(self.sends_per_step(run), Counter({("p0@x.test", 0): 1, ("p1@x.test", 0): 1,
                                                            ("p2@x.test", 0): 1, ("p2@x.test", 1): 1}))
        report = self.bulk.report(run)
        self.assertEqual((report["status"], report["accepted"], report["skipped"]), ("complete", 4, 4))
        self.assertEqual(len(self.sender.calls), 4)

    def test_no_recipient_gets_the_same_step_twice_across_retries_restarts_and_recovery(self):
        _, run = self.launch({"list_id": 1}, "once", steps=[{"hours": 1, "body": "Following up"}])
        self.sender.errors = ["retry", None, "failed"]                  # throttled once, then one hard failure
        self.drain(3, step=20)
        self.bulk = BulkCampaigns(self.desk, self.sender)                # worker restart mid-run
        claim = self.bulk.claim(self.sender.status(), self.stamp)       # crash after claiming, before sending
        self.stamp += 300
        self.bulk.recover(self.stamp)
        self.drain(10, step=20)
        self.stamp += 2 * HOUR
        self.drain(10, step=20)
        before_retry = self.sends_per_step(run)
        self.assertNotIn((claim["address"], 0), before_retry)            # interrupted: never retried by itself
        self.assertNotIn((claim["address"], 1), before_retry)            # ... and gets no follow-up either
        self.assertEqual(self.value("SELECT status FROM bulk_attempts WHERE id=?", (claim["attempt"],)), "unknown")
        self.assertEqual(self.bulk.report(run)["status"], "complete")
        self.bulk.requeue({"id": run})                                   # "Retry failed" (failed + unconfirmed)
        self.drain(10, step=20)
        self.stamp += 2 * HOUR
        self.drain(10, step=20)
        accepted = self.sends_per_step(run)
        self.assertEqual(len(accepted), 8)                               # 4 people x 2 steps
        self.assertEqual(set(accepted.values()), {1})
        self.assertEqual(Counter(address for address, _, _ in self.sender.accepted),
                         Counter(address for address, _ in accepted.elements()))
        self.assertEqual(self.bulk.report(run)["status"], "complete")
        self.assertFalse(self.bulk.dispatch())

    def test_daily_cap_counts_only_accepted_sends_and_rolls_after_24_hours(self):
        self.sender.cap = 2
        _, run = self.launch({"list_id": 1}, "capped")
        self.sender.errors = ["failed"]                                   # refused recipient: no cap used
        self.drain(10)
        self.assertEqual(len(self.sender.accepted), 2)
        self.assertEqual(len(self.sender.calls), 3)
        self.assertEqual(self.value("SELECT COALESCE(SUM(used),0) FROM bulk_send_budget"), 2)
        self.stamp += 12 * HOUR
        self.assertFalse(self.bulk.dispatch())
        self.assertEqual(len(self.sender.calls), 3)
        self.stamp = T0 + DAY + 120
        self.drain(3)
        self.assertEqual(len(self.sender.accepted), 3)
        self.assertEqual(self.bulk.report(run)["status"], "complete")
        self.assertEqual(self.value("SELECT COUNT(*) FROM bulk_attempts WHERE status='accepted'"), 3)

    def test_send_window_is_respected_in_the_campaign_timezone(self):
        self.settings.live = True
        self.bulk.last_feedback = 10 ** 12                                # fake feedback queue is healthy
        window = {"start": 9, "end": 17, "days": [0, 1, 2, 3, 4], "timezone": "America/Chicago", "daily_limit": 0}
        friday_noon = int(datetime(2027, 1, 15, 12, 0, tzinfo=CHICAGO).timestamp())
        self.stamp = friday_noon
        quote, run = self.launch({"list_id": 1}, "window", window=window, starts="")
        self.assertEqual(quote["starts"], friday_noon)
        self.assertTrue(self.bulk.dispatch())
        self.assertEqual(len(self.sender.accepted), 1)
        used = self.value("SELECT SUM(used) FROM bulk_send_budget")

        self.stamp = int(datetime(2027, 1, 15, 17, 0, tzinfo=CHICAGO).timestamp())    # window just closed
        self.assertTrue(self.bulk.dispatch())
        self.assertEqual(len(self.sender.calls), 1)
        monday_nine = int(datetime(2027, 1, 18, 9, 0, tzinfo=CHICAGO).timestamp())
        deferred = self.rows("SELECT contact_id, due FROM bulk_members WHERE run_id=? AND due>?", (run, self.stamp))
        self.assertEqual([row["due"] for row in deferred], [monday_nine])
        self.assertEqual(self.value("SELECT SUM(used) FROM bulk_send_budget"), used)  # a deferral is not a send

        self.stamp = int(datetime(2027, 1, 16, 10, 0, tzinfo=CHICAGO).timestamp())    # Saturday morning
        self.drain(6)
        self.assertEqual(len(self.sender.calls), 1)
        self.assertEqual(self.value("SELECT COUNT(*) FROM bulk_attempts WHERE status='accepted'"), 1)

        self.stamp = monday_nine - 60
        self.assertFalse(self.bulk.dispatch())                           # not due yet
        self.assertEqual(len(self.sender.calls), 1)
        self.stamp = monday_nine
        self.drain(6)
        self.assertEqual(len(self.sender.accepted), 4)
        sent_at = [datetime.fromtimestamp(row["tried"], CHICAGO) for row in
                   self.rows("SELECT tried FROM bulk_attempts WHERE status='accepted' ORDER BY id")]
        self.assertTrue(all(t.weekday() < 5 and 9 <= t.hour < 17 for t in sent_at), sent_at)

    def test_paused_and_cancelled_runs_send_nothing(self):
        _, run = self.launch({"list_id": 1}, "control")
        self.assertTrue(self.bulk.dispatch())
        self.bulk.control({"id": run, "action": "pause"})
        self.drain(5)
        self.bulk.control({"id": run, "action": "cancel"})
        self.drain(5)
        self.assertEqual(len(self.sender.calls), 1)
        self.assertEqual(self.bulk.control({"id": run, "action": "resume"})["status"], "cancelled")
        self.drain(5)
        self.assertEqual(len(self.sender.calls), 1)


class MetricsMatchRowsTest(AuditBase):
    """Report numbers recomputed by hand from ``bulk_attempts`` / ``messages`` / ``email_events`` rows."""

    def setUp(self):
        super().setUp()
        csv = "first_name,company,email\n" + "\n".join(f"P{i},Co{i},p{i}@x.test" for i in range(5))
        self.desk.import_csv({"list_name": "Five", "csv": csv, "confirm_consent": True})

    def open_event(self, attempt, contact, at, *, kind="open", agent="human", step=0, variant="A", run=1):
        with self.desk.db(True) as db:
            db.execute("""INSERT INTO email_events(ref,contact_id,bulk_run_id,step,variant,kind,link_idx,at,agent,
                                                   agent_reason) VALUES (?,?,?,?,?,?,?,?,?,'')""",
                       (f"b{attempt}", contact, run, step, variant, kind, 0 if kind == "click" else None, at, agent))

    def test_report_numbers_match_hand_counted_rows(self):
        _, run = self.launch({"list_id": 1}, "metrics", steps=[{"hours": 24, "body": "Following up"}])
        listed = campaign_metrics.overview(self.desk)["bulk"][0]["metrics"]
        self.assertEqual((listed["audience"], listed["sent"], listed["send_rate"], listed["open_rate"],
                          listed["fail_rate"], listed["close_rate"]), (5, 0, 0.0, 0.0, 0.0, 0.0))   # no ÷0

        # Step 0: p2 is refused once (fixed by "Retry failed"), p3 bounces, p4 is not reached before the pause.
        self.sender.errors = [None, None, "failed"]
        self.drain(4)
        self.bulk.control({"id": run, "action": "pause"})
        self.assertEqual(self.bulk.requeue({"id": run})["requeued"], 1)   # also resumes the run
        self.bulk.control({"id": run, "action": "pause"})
        p = {i: self.contact(f"p{i}@x.test") for i in range(5)}
        attempts = {r["contact_id"]: r["id"] for r in self.rows(
            "SELECT id, contact_id FROM bulk_attempts WHERE status='accepted' AND step=0")}
        self.assertEqual(sorted(attempts), [p[0], p[1], p[3]])
        self.bulk.feedback({"eventType": "Bounce", "bounce": {"bounceType": "Permanent"},
                            "mail": {"destination": ["p3@x.test"], "messageId": f"fake-{attempts[p[3]]}",
                                     "tags": {"crm_bulk_attempt": [str(attempts[p[3]])]}}})

        # Engagement: p0 opens three times and clicks, p1 only has a scanner open, p4 (not yet sent) replies.
        for offset in (100, 200, 300):
            self.open_event(attempts[p[0]], p[0], self.stamp + offset)
        self.open_event(attempts[p[0]], p[0], self.stamp + 400, kind="click")
        self.open_event(attempts[p[1]], p[1], self.stamp + 100, agent="bot")
        self.desk.receive("email", "p4@x.test", "Who is this?", "imap:p4", received_at=self.stamp + 50)
        self.desk.receive("email", "p0@x.test", "Sounds good", "imap:p0", received_at=self.stamp + 500)
        with self.desk.db(True) as db:
            db.execute("INSERT INTO prospect_events(prospect_id,kind,value,created) VALUES (?,'stage','won',?)",
                       (self.prospect("p1@x.test"), self.stamp + 600))
        self.stamp += 1000

        self.bulk.control({"id": run, "action": "resume"})
        self.drain(4)                                                    # p2 retried, p4 sent
        self.stamp += DAY + HOUR
        self.drain(8)                                                    # follow-ups: p1, p2, p4 (p0 replied, p3 bounced)

        self.assertEqual(self.sends_per_step(run), Counter({
            ("p0@x.test", 0): 1, ("p1@x.test", 0): 1, ("p2@x.test", 0): 1, ("p3@x.test", 0): 1, ("p4@x.test", 0): 1,
            ("p1@x.test", 1): 1, ("p2@x.test", 1): 1, ("p4@x.test", 1): 1}))
        m = self.bulk.report(run)["metrics"]

        # Hand counts straight from the rows.
        attempts = self.rows("SELECT contact_id, status, delivery FROM bulk_attempts WHERE run_id=?", (run,))
        accepted = [a for a in attempts if a["status"] == "accepted"]
        good = [a for a in accepted if a["delivery"] not in campaign_metrics.FAIL_DELIVERY]
        failed = [a for a in attempts if a["status"] in ("failed", "unknown")
                  or a["delivery"] in campaign_metrics.FAIL_DELIVERY]
        reached = {a["contact_id"] for a in accepted}
        recipients = {a["contact_id"] for a in good}
        self.assertEqual((len(good), len(failed), len(reached), len(recipients)), (7, 1, 5, 4))
        self.assertEqual(Counter(a["status"] for a in attempts)["requeued"], 1)   # the retried failure
        self.assertEqual({key: m[key] for key in ("audience", "reached", "recipients", "sent", "failed", "bounced",
                                                  "attempts", "opened", "opens_total", "clicked", "replied",
                                                  "closed", "queued")},
                         {"audience": 5, "reached": 5, "recipients": 4, "sent": 7, "failed": 1, "bounced": 1,
                          "attempts": 8, "opened": 1, "opens_total": 3, "clicked": 1, "replied": 1,
                          "closed": 1, "queued": 0})
        # Rates use exactly the numerator / denominator their labels name.
        self.assertEqual(m["send_rate"], round(100 * 5 / 5, 1))         # recipients reached ÷ audience
        self.assertEqual(m["fail_rate"], round(100 * 1 / 8, 1))         # failed or bounced ÷ send attempts
        self.assertEqual(m["open_rate"], round(100 * 1 / 4, 1))         # recipients who opened ÷ recipients sent to
        self.assertEqual(m["click_rate"], round(100 * 1 / 4, 1))
        self.assertEqual(m["reply_rate"], round(100 * 1 / 4, 1))        # p4's reply predates its email
        self.assertEqual(m["close_rate"], round(100 * 1 / 5, 1))        # recipients marked Won ÷ recipients reached
        self.assertEqual(m["bounce_rate"], round(100 * 1 / 8, 1))

        # The list, the report, the engagement API, and the per-run replies all agree.
        listed = campaign_metrics.overview(self.desk)["bulk"][0]["metrics"]
        self.assertEqual(listed, m)
        totals = campaign_metrics.engagement_for(self.desk, bulk_run_id=run)["totals"]
        self.assertEqual(totals, {key: m[key] for key in campaign_metrics.PUBLIC_KEYS})
        self.assertEqual(self.bulk.report(run)["replies"], 1)
        self.assertEqual(self.bulk.runs()["campaigns"][0]["replies"], 1)
        steps = {row["step"]: row for row in self.bulk.report(run)["steps"]}
        self.assertEqual((steps[0]["accepted"], steps[0]["failed"], steps[1]["accepted"]), (5, 1, 3))

    def test_replies_and_opt_outs_only_count_from_people_the_run_emailed(self):
        later = "2027-02-01T00:00:00Z"
        _, early = self.launch({"list_id": 1}, "early")
        quote, pending = self.launch({"list_id": 1}, "pending", starts=later,
                                     variant_b={"subject": "Alt", "body": "Hi {first_name}"})
        self.drain(5)                                                    # only the early run is due
        self.assertEqual(self.value("SELECT COUNT(*) FROM bulk_attempts WHERE run_id=?", (pending,)), 0)
        self.desk.receive("email", "p0@x.test", "Interested", "imap:p0", received_at=self.stamp + 10)
        self.desk.receive("email", "p1@x.test", "STOP", "imap:p1", received_at=self.stamp + 20)
        self.stamp += 60
        with self.desk.db() as db:
            stats = campaign_metrics.bulk_metrics(db)
        self.assertEqual((stats[early]["replied"], stats[early]["unsubscribed"]), (1, 1))
        self.assertEqual((stats[pending]["replied"], stats[pending]["unsubscribed"], stats[pending]["reply_rate"]),
                         (0, 0, 0.0))
        report = self.bulk.report(pending)
        self.assertEqual(report["replies"], 0)
        self.assertEqual([v["replies"] for v in report["variants"]], [0, 0])
        self.assertEqual({row["id"]: row["replies"] for row in self.bulk.runs()["campaigns"]}, {early: 1, pending: 0})
        engagement = campaign_metrics.engagement_for(self.desk, bulk_run_id=pending)
        self.assertEqual((engagement["totals"]["replied"], engagement["totals"]["unsubscribed"]), (0, 0))
        self.assertEqual(campaign_metrics.overview(self.desk)["totals"]["replied"], 1)

        # Once the pending run reaches p0, a later reply counts for it; the earlier one still does not.
        self.stamp = int(datetime(2027, 2, 1, tzinfo=ZoneInfo("UTC")).timestamp())
        self.drain(5)
        self.assertEqual(self.value("SELECT COUNT(*) FROM bulk_attempts WHERE run_id=? AND status='accepted'",
                                    (pending,)), quote["eligible"] - 1)  # p1 opted out: skipped
        with self.desk.db() as db:
            self.assertEqual(campaign_metrics.bulk_metrics(db, [pending])[pending]["replied"], 0)
        self.desk.receive("email", "p0@x.test", "Yes, call me", "imap:p0-2", received_at=self.stamp + 10)
        with self.desk.db() as db:
            self.assertEqual(campaign_metrics.bulk_metrics(db, [pending])[pending]["replied"], 1)
        self.assertEqual(self.bulk.report(pending)["replies"], 1)


if __name__ == "__main__":
    unittest.main()
