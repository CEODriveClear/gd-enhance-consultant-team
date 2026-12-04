"""Engagement metrics (campaign_metrics.engagement) and the /engagement API routes."""

import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

import app as crm_app
import campaign_metrics
from desk import Desk, Settings
from providers import Providers
from security import SessionStore

T0 = 1_800_000_000          # multiple of 3600, so hour buckets line up with T0
HOUR = 3600
DAY = 86400
BOOK = "https://acme.test/book"
CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"


class Seeded(unittest.TestCase):
    """A desk with six email contacts; subclasses add campaigns and events with plain SQL."""

    env = {}

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.settings = Settings({"APP_DB": str(Path(tmp.name) / "crm.sqlite3"), "ADMIN_PASSWORD": "x" * 32,
                                  "PUBLIC_URL": "https://desk.test", **self.env})
        self.desk = Desk(self.settings, Providers(self.settings))
        with self.desk.db(True) as db:
            for n in range(1, 7):
                db.execute("INSERT INTO contacts(id,channel,address,name,opted_in,consent_source,consent_at) "
                           "VALUES (?,?,?,?,1,'form','2026-01-01')",
                           (n, "email", f"c{n}@acme.test", f"Contact {n}"))

    def engagement(self, **kw):
        with self.desk.db() as db:
            return campaign_metrics.engagement(db, **kw)

    def sql(self, query, args=()):
        with self.desk.db(True) as db:
            db.execute(query, args)

    def event(self, ref, contact, kind, at, *, agent="human", idx=None, step=0, variant="A",
              campaign=None, bulk=None, reason=""):
        self.sql("""INSERT INTO email_events(ref,contact_id,campaign_id,bulk_run_id,step,variant,kind,link_idx,at,
                                             agent,agent_reason)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                 (ref, contact, campaign, bulk, step, variant, kind, idx, at, agent, reason))

    def link(self, ref, idx, url, label=""):
        self.sql("INSERT INTO email_links(ref,idx,url,label) VALUES (?,?,?,?)", (ref, idx, url, label))


class SequenceFixture(Seeded):
    """Sequence campaign 5 ('Spring'): 7 messages over 2 steps and 2 variants, plus a spread of events."""

    def setUp(self):
        super().setUp()
        self.sql("""INSERT INTO campaigns(id,request_id,name,channel,subject,body,followup,delay_hours,auto_reply,
                                          auto_payment,created) VALUES (5,'r','Spring','email','s','b','f',24,0,0,?)""",
                 (T0,))

        def msg(mid, contact, step, variant, delivery="delivered", status="accepted", **extra):
            cols = {"id": mid, "contact_id": contact, "campaign_id": 5, "kind": "initial" if step == 0 else "followup",
                    "body": "b", "status": status, "due": T0, "created": T0, "updated": T0, "send_attempted": T0,
                    "step": step, "variant": variant, "delivery": delivery, **extra}
            self.sql(f"INSERT INTO messages({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                     tuple(cols.values()))

        msg(1, 1, 0, "A")
        msg(2, 2, 0, "A")
        msg(3, 3, 0, "B")
        msg(4, 4, 0, "B", delivery="bounced")
        msg(5, 1, 1, "A")
        msg(6, 5, 0, "A", delivery="complained")
        msg(7, 6, 0, "B", delivery="", opened=T0 + HOUR + 100)        # sent before tracking: cache only
        # contact 2 replies, contact 3 opts out by reply, contact 6 used the unsubscribe link,
        # contact 5 is suppressed only because they complained (not an unsubscribe)
        self.sql("""INSERT INTO messages(contact_id,campaign_id,kind,body,status,due,created,updated,detail,unsubscribe)
                    VALUES (2,5,'inbound','Interested',  'new',?,?,?,'',0)""", (T0, T0 + 2 * HOUR, T0))
        self.sql("""INSERT INTO messages(contact_id,campaign_id,kind,body,status,due,created,updated,detail,unsubscribe)
                    VALUES (3,5,'inbound','STOP','handled',?,?,?,'Opted out',1)""", (T0, T0 + 3 * HOUR, T0))
        self.sql("UPDATE contacts SET suppressed=1 WHERE id IN (3,5,6)")

        self.link("m1", 0, BOOK, "Book a call")
        self.link("m1", 1, "https://acme.test/pricing", "Pricing")
        self.link("m1", 999, "https://desk.test/", "")
        self.link("m1", 1000, "https://acme.test/docs")                    # Postmark-reported click
        self.link("m2", 0, BOOK, "Book a call")
        ev = lambda *a, **k: self.event(*a, campaign=5, **k)               # noqa: E731
        ev("m1", 1, "open", T0 + 100)
        ev("m1", 1, "open", T0 + 200)
        ev("m1", 1, "click", T0 + 300, idx=0)
        ev("m1", 1, "click", T0 + 400, idx=1000)
        ev("m1", 1, "click", T0 + 410, idx=1, agent="bot", reason="scanner_ua")
        ev("m1", 1, "click", T0 + 420, idx=999, agent="bot", reason="honeypot")
        ev("m1", 1, "open", T0 + 50, agent="proxy", reason="apple_mpp")
        ev("m2", 2, "click", T0 + 2 * HOUR + 100, idx=0)                   # click, no open event: implies an open
        ev("m3", 3, "open", T0 + 60, agent="bot", reason="scanner_ua", variant="B")
        ev("m5", 1, "open", T0 + 30 * HOUR + 5, step=1)


class SequenceEngagementTest(SequenceFixture):
    def test_totals_follow_the_metric_definitions(self):
        totals = self.engagement(campaign_id=5, now=T0 + 40 * HOUR)["totals"]
        # 5 messages went to 4 people (one got a follow-up): people-based rates divide by 4, not 5.
        self.assertEqual(totals, {
            "recipients": 4, "sent": 5, "delivered": 4, "opened": 3, "opens_total": 4, "machine_opens": 1,
            "clicked": 2, "clicks_total": 3, "replied": 1, "unsubscribed": 2, "bounced": 1, "complained": 1,
            "open_rate": 75.0, "click_rate": 50.0, "ctor": 66.7, "reply_rate": 25.0,
            "unsubscribe_rate": 50.0, "bounce_rate": 14.3, "complaint_rate": 14.3,
        })

    def test_totals_match_the_campaign_overview_metrics(self):
        report = self.engagement(campaign_id=5)["totals"]
        with self.desk.db() as db:
            overview = campaign_metrics.desk_metrics(db, [5])[5]
        self.assertEqual(report, {key: overview[key] for key in campaign_metrics.PUBLIC_KEYS})
        for key in ("clicked", "click_rate", "ctor", "unsubscribe_rate", "bounce_rate"):
            self.assertIn(key, campaign_metrics.overview(self.desk)["campaigns"]["5"])

    def test_bots_and_scanners_never_count_as_opens_or_clicks(self):
        # contact 3 has only a scanner "open" and contact 1's scanner click / honeypot are bot rows
        report = self.engagement(campaign_id=5)
        self.assertEqual(report["totals"]["opened"], 3)          # contacts 1, 2 and 6 — not contact 3
        self.assertEqual(report["totals"]["clicks_total"], 3)    # not the 2 bot clicks
        self.assertNotIn("bot", {row["agent"] for row in report["recent"]})

    def test_steps_and_variants(self):
        report = self.engagement(campaign_id=5)
        steps = {row["step"]: row for row in report["steps"]}
        self.assertEqual(sorted(steps), [0, 1])
        self.assertEqual({k: steps[0][k] for k in ("sent", "opened", "clicked", "replied", "unsubscribed",
                                                    "bounced", "complained")},
                         {"sent": 4, "opened": 3, "clicked": 2, "replied": 1, "unsubscribed": 2,
                          "bounced": 1, "complained": 1})
        self.assertEqual(steps[0]["open_rate"], 75.0)
        self.assertEqual((steps[1]["sent"], steps[1]["opened"], steps[1]["open_rate"], steps[1]["clicked"]),
                         (1, 1, 100.0, 0))
        a, b = report["variants"]["A"], report["variants"]["B"]
        self.assertEqual((a["sent"], a["opened"], a["clicked"], a["replied"], a["unsubscribed"], a["complained"]),
                         (3, 2, 2, 1, 0, 1))
        self.assertEqual((b["sent"], b["opened"], b["clicked"], b["replied"], b["unsubscribed"], b["bounced"]),
                         (2, 1, 0, 0, 2, 1))
        # every step / variant carries exactly the keys the totals do
        for row in report["steps"]:
            self.assertEqual(set(row) - {"step"}, set(report["totals"]))
        for row in report["variants"].values():
            self.assertEqual(set(row), set(report["totals"]))

    def test_pre_tracking_messages_fall_back_to_the_cache(self):
        self.assertEqual(self.engagement(campaign_id=5)["variants"]["B"]["opened"], 1)      # message 7, no events
        # as soon as a message has any event the events win: a bot-only event hides the stale cache
        self.event("m7", 6, "open", T0 + HOUR + 200, agent="bot", reason="scanner_ua", campaign=5, variant="B")
        self.assertEqual(self.engagement(campaign_id=5)["variants"]["B"]["opened"], 0)

    def test_links_group_by_destination_and_label(self):
        links = self.engagement(campaign_id=5)["links"]
        self.assertEqual(links, [
            {"url": BOOK, "label": "Book a call", "clicked": 2, "clicks_total": 2, "share": 66.7},
            {"url": "https://acme.test/docs", "label": "", "clicked": 1, "clicks_total": 1, "share": 33.3},
        ])        # honeypot (999) and the scanner click on "Pricing" are excluded

    def test_timeline_buckets(self):
        report = self.engagement(campaign_id=5, now=T0 + 40 * HOUR)
        timeline = report["timeline"]
        self.assertEqual(timeline["bucket"], "hour")
        points = {p["t"]: (p["opens"], p["clicks"]) for p in timeline["points"]}
        self.assertEqual(points[T0], (2, 2))                  # contact 1: two opens, two clicks
        self.assertEqual(points[T0 + HOUR], (1, 0))           # message 7's cached open
        self.assertEqual(points[T0 + 2 * HOUR], (0, 1))
        self.assertEqual(points[T0 + 3 * HOUR], (0, 0))       # empty buckets are zero-filled
        self.assertEqual(points[T0 + 30 * HOUR], (1, 0))
        self.assertEqual(len(points), 31)
        self.assertEqual(sorted(points), list(points))
        self.assertEqual(sum(o for o, _ in points.values()), 4)      # = opens_total
        self.assertEqual(sum(c for _, c in points.values()), 3)      # = clicks_total

        old = self.engagement(campaign_id=5, now=T0 + 90 * DAY)["timeline"]       # first send > 72 h ago
        self.assertEqual(old["bucket"], "day")
        day0 = T0 - T0 % DAY
        self.assertEqual({p["t"]: (p["opens"], p["clicks"]) for p in old["points"]},
                         {day0: (3, 3), day0 + DAY: (1, 0)})     # T0+30h falls on the next UTC day
        forced = self.engagement(campaign_id=5, now=T0 + 90 * DAY, bucket="hour")["timeline"]
        self.assertEqual(forced["bucket"], "hour")
        self.assertEqual(self.engagement(campaign_id=5, now=T0 + HOUR)["timeline"]["bucket"], "hour")

    def test_recent_hides_bots_unless_asked(self):
        humans = self.engagement(campaign_id=5)["recent"]
        self.assertEqual([r["agent"] for r in humans], ["human"] * len(humans))
        self.assertEqual(humans[0], {"at": T0 + 30 * HOUR + 5, "kind": "open", "contact_id": 1, "name": "Contact 1",
                                     "email": "c1@acme.test", "url": "", "agent": "human"})
        self.assertEqual([r["at"] for r in humans], sorted((r["at"] for r in humans), reverse=True))
        click = next(r for r in humans if r["contact_id"] == 2)
        self.assertEqual((click["kind"], click["url"]), ("click", BOOK))
        everything = self.engagement(campaign_id=5, include_bots=True)["recent"]
        self.assertEqual({r["agent"] for r in everything}, {"human", "bot", "proxy"})
        self.assertEqual(len(everything), 10)

    def test_recent_is_capped_at_50_newest(self):
        for n in range(80):
            self.event("m1", 1, "open", T0 + 10 * HOUR + n, campaign=5)
        recent = self.engagement(campaign_id=5)["recent"]
        self.assertEqual(len(recent), 50)
        self.assertEqual(recent[0]["at"], T0 + 30 * HOUR + 5)
        self.assertEqual(recent[1]["at"], T0 + 10 * HOUR + 79)

    def test_tracking_flags_and_errors(self):
        self.assertEqual(self.engagement(campaign_id=5)["tracking"], {"opens": True, "clicks": True})
        self.assertEqual(self.engagement(campaign_id=5, tracking={"opens": True, "clicks": False})["tracking"],
                         {"opens": True, "clicks": False})
        self.sql("""UPDATE campaigns SET tracking_json='{"opens": false}' WHERE id=5""")
        self.assertEqual(campaign_metrics.engagement_for(self.desk, campaign_id=5)["tracking"],
                         {"opens": False, "clicks": True})
        with self.assertRaises(LookupError):
            self.engagement(campaign_id=999)
        with self.assertRaises(ValueError):
            self.engagement(campaign_id=5, bucket="week")
        with self.assertRaises(ValueError):
            self.engagement()

    def test_empty_campaign_has_zeroed_report(self):
        self.sql("""INSERT INTO campaigns(id,request_id,name,channel,subject,body,followup,delay_hours,auto_reply,
                                          auto_payment,created) VALUES (6,'r2','Empty','email','s','b','f',24,0,0,?)""",
                 (T0,))
        report = self.engagement(campaign_id=6)
        self.assertEqual(report["totals"], {**report["totals"], "sent": 0, "opened": 0, "open_rate": 0.0, "ctor": 0.0})
        self.assertEqual((report["steps"], report["links"], report["recent"], report["timeline"]["points"]),
                         ([], [], [], []))
        self.assertEqual(list(report["variants"]), ["A"])

    def test_campaign_report_payload_uses_engagement(self):
        from campaigns import Campaigns
        report = Campaigns(self.desk).report(5)
        self.assertEqual(report["tracking"], {"opens": True, "clicks": True})
        self.assertEqual(report["metrics"]["opened"], 3)
        self.assertEqual(report["metrics"]["clicked"], 2)
        stats = {row["variant"]: row for row in report["stats"]}
        self.assertEqual((stats["A"]["opened"], stats["A"]["clicked"]), (2, 2))
        self.assertEqual((stats["B"]["opened"], stats["B"]["clicked"]), (1, 0))

    def test_contact_engagement(self):
        with self.desk.db() as db:
            humans = campaign_metrics.contact_engagement(db, 1)["recent"]
            everything = campaign_metrics.contact_engagement(db, 1, include_bots=True)["recent"]
            nothing = campaign_metrics.contact_engagement(db, 4)["recent"]
        self.assertEqual({r["agent"] for r in humans}, {"human"})
        self.assertEqual(len(humans), 5)
        self.assertEqual(humans[0]["at"], T0 + 30 * HOUR + 5)
        self.assertEqual((humans[0]["campaign_id"], humans[0]["campaign"], humans[0]["step"]), (5, "Spring", 1))
        self.assertEqual(len(everything), 8)
        self.assertEqual(nothing, [])


class TrackerIntegrationTest(Seeded):
    """Hits recorded by the real Tracker (bot rules, click-implies-open, cache) show up in the report."""

    def test_real_hits_flow_into_the_report(self):
        self.sql("""INSERT INTO campaigns(id,request_id,name,channel,subject,body,followup,delay_hours,auto_reply,
                                          auto_payment,created) VALUES (5,'r','C','email','s','b','f',24,0,0,?)""", (T0,))
        for mid, contact in ((1, 1), (2, 2), (3, 3)):
            self.sql("""INSERT INTO messages(id,contact_id,campaign_id,kind,body,status,due,created,updated,
                                             send_attempted,delivery,track_ref)
                        VALUES (?,?,5,'initial','b','accepted',?,?,?,?,'delivered',?)""",
                     (mid, contact, T0, T0, T0, T0, f"m{mid}"))
        tracker = self.desk.tracking
        html = f'<html><body><a href="{BOOK}">Book a call</a></body></html>'
        for mid in (1, 2, 3):
            tracker.instrument(f"m{mid}", html, "")

        def hit(kind, mid, at, ua=CHROME, ip="203.0.113.1", idx=0):
            ref = f"m{mid}"
            token = (tracker.open_url(ref).rsplit("/", 1)[1] if kind == "open"
                     else tracker.click_url(ref, idx).rsplit("/", 1)[1])
            return tracker.record(kind, token, method="GET", user_agent=ua, ip=ip, at=at)

        hit("open", 1, T0 + 120)                                            # human open
        self.assertEqual(hit("click", 1, T0 + 300), BOOK)                   # human click
        hit("open", 2, T0 + 130, ua="Mozilla/5.0", ip="198.51.100.2")       # Apple MPP prefetch
        hit("click", 3, T0 + 140, ua="Barracuda Email Security Gateway")    # scanner
        hit("click", 3, T0 + 3 * HOUR)                                      # contact 3 really clicks later
        report = self.engagement(campaign_id=5, now=T0 + HOUR)
        totals = report["totals"]
        self.assertEqual((totals["sent"], totals["opened"], totals["opens_total"], totals["machine_opens"],
                          totals["clicked"], totals["clicks_total"]), (3, 2, 1, 1, 2, 2))
        self.assertEqual((totals["open_rate"], totals["click_rate"], totals["ctor"]), (66.7, 66.7, 100.0))
        self.assertEqual(report["links"], [{"url": BOOK, "label": "Book a call", "clicked": 2, "clicks_total": 2,
                                            "share": 100.0}])
        self.assertEqual({r["agent"] for r in self.engagement(campaign_id=5, include_bots=True)["recent"]},
                         {"human", "bot", "proxy"})
        self.assertEqual({r["agent"] for r in report["recent"]}, {"human"})


class BulkEngagementTest(Seeded):
    def setUp(self):
        super().setUp()
        self.sql("""INSERT INTO bulk_runs(id,request_id,name,audience,messages,starts,created,eligible,variant_b)
                    VALUES (1,'b1','Studio','{}',?,?,?,3,'{"subject":"Alt"}')""",
                 (json.dumps([{"subject": "Hi", "body": "x"}]), T0, T0))
        for attempt, contact, variant, delivery in ((1, 1, "A", "delivered"), (2, 2, "B", "delivered"),
                                                    (3, 3, "B", "bounced")):
            self.sql("""INSERT INTO bulk_attempts(id,run_id,contact_id,step,tried,status,delivery,variant)
                        VALUES (?,1,?,0,?,'accepted',?,?)""", (attempt, contact, T0, delivery, variant))
            self.sql("INSERT INTO bulk_members(run_id,contact_id,batch,due,state,variant) VALUES (1,?,1,?,'done',?)",
                     (contact, T0, variant))
        self.sql("""INSERT INTO messages(id,contact_id,bulk_run_id,kind,body,status,due,created,updated,source_id,
                                         track_ref,step,variant,delivery,send_attempted,opened)
                    VALUES (1,2,1,'initial','b','accepted',?,?,?,'bulk-attempt:2','b2',0,'B','delivered',?,?)""",
                 (T0, T0, T0, T0, T0 + 50))       # legacy cache says opened, but only a scanner touched it
        self.link("b1", 0, BOOK, "Book a call")
        ev = lambda *a, **k: self.event(*a, bulk=1, **k)                   # noqa: E731
        ev("b1", 1, "open", T0 + 100)
        ev("b1", 1, "click", T0 + 200, idx=0)
        ev("b2", 2, "open", T0 + 60, agent="bot", reason="scanner_ua", variant="B")
        self.sql("""INSERT INTO messages(contact_id,kind,body,status,due,created,updated,detail,unsubscribe)
                    VALUES (3,'inbound','Please stop','handled',?,?,?,'Opted out',1)""", (T0, T0 + HOUR, T0))

    def test_bulk_report_and_overview_agree(self):
        report = self.engagement(bulk_run_id=1, now=T0 + HOUR)
        with self.desk.db() as db:
            overview = campaign_metrics.bulk_metrics(db, [1])[1]
        self.assertEqual(report["totals"], {key: overview[key] for key in campaign_metrics.PUBLIC_KEYS})
        self.assertEqual({k: report["totals"][k] for k in ("sent", "opened", "clicked", "bounced", "unsubscribed",
                                                           "open_rate", "click_rate", "bounce_rate")},
                         {"sent": 2, "opened": 1, "clicked": 1, "bounced": 1, "unsubscribed": 1,
                          "open_rate": 50.0, "click_rate": 50.0, "bounce_rate": 33.3})
        self.assertEqual(report["links"], [{"url": BOOK, "label": "Book a call", "clicked": 1, "clicks_total": 1,
                                            "share": 100.0}])
        self.assertEqual(report["variants"]["A"]["opened"], 1)
        self.assertEqual((report["variants"]["B"]["opened"], report["variants"]["B"]["unsubscribed"]), (0, 1))
        self.assertEqual([row["step"] for row in report["steps"]], [0])
        self.assertEqual(report["timeline"]["bucket"], "hour")
        self.assertEqual([r["contact_id"] for r in report["recent"]], [1, 1])

    def test_unmatched_ref_events_still_count_for_the_run(self):
        # b-ref event recorded before its message row existed: message_id is NULL but bulk_run_id is set
        self.event("b1", 1, "open", T0 + 500, bulk=1)
        self.assertEqual(self.engagement(bulk_run_id=1)["totals"]["opens_total"], 2)

    def test_bulk_report_payload_uses_engagement(self):
        from bulk_campaigns import BulkCampaigns
        from test_crm_upgrades import FakeBulkSender
        report = BulkCampaigns(self.desk, FakeBulkSender()).report(1)
        self.assertEqual(report["tracking"], {"opens": True, "clicks": True})
        self.assertTrue(report["open_tracking"])
        self.assertEqual((report["steps"][0]["opened"], report["steps"][0]["clicked"]), (1, 1))
        self.assertEqual(report["steps"][0]["open_rate"], 50.0)
        variants = {row["variant"]: row for row in report["variants"]}
        self.assertEqual((variants["A"]["opened"], variants["B"]["opened"]), (1, 0))
        self.sql("""UPDATE bulk_runs SET tracking_json='{"opens": false}' WHERE id=1""")
        off = BulkCampaigns(self.desk, FakeBulkSender()).report(1)
        self.assertEqual((off["tracking"], off["open_tracking"]), ({"opens": False, "clicks": True}, False))


class _FakeSocket:
    def __init__(self, raw):
        self._rfile, self._wfile = io.BytesIO(raw), io.BytesIO()

    def makefile(self, mode, buffering=-1):
        return self._rfile if "r" in mode else self._wfile

    def settimeout(self, _timeout):
        pass

    def sendall(self, data):
        self._wfile.write(data)

    def close(self):
        pass


class _FakeServer:
    def __init__(self, desk):
        self.desk = desk
        self.admin_sessions = SessionStore(desk, crm_app.SESSION_SECONDS)


def get(server, path, host="127.0.0.1:8765"):
    raw = f"GET {path} HTTP/1.1\r\nHost: {host}\r\n\r\n".encode()
    sock = _FakeSocket(raw)
    crm_app.Handler(sock, ("127.0.0.1", 55555), server)
    head, _, body = sock._wfile.getvalue().partition(b"\r\n\r\n")
    return int(head.split(b" ", 2)[1]), body


class EngagementHttpTest(SequenceFixture):
    env = {"APP_MODE": "demo"}

    def setUp(self):
        super().setUp()
        self.server = _FakeServer(self.desk)

    def test_sequence_campaign_route(self):
        status, body = get(self.server, "/api/campaigns/5/engagement")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(set(payload), {"tracking", "totals", "steps", "variants", "links", "timeline", "recent"})
        self.assertEqual(payload["totals"]["opened"], 3)
        self.assertEqual(payload["tracking"], {"opens": True, "clicks": True})
        self.assertNotIn("bot", {r["agent"] for r in payload["recent"]})

    def test_query_options(self):
        payload = json.loads(get(self.server, "/api/campaigns/5/engagement?bucket=day&include_bots=1")[1])
        self.assertEqual(payload["timeline"]["bucket"], "day")
        self.assertIn("bot", {r["agent"] for r in payload["recent"]})
        self.assertEqual(get(self.server, "/api/campaigns/5/engagement?bucket=week")[0], 400)

    def test_missing_campaign_is_404(self):
        self.assertEqual(get(self.server, "/api/campaigns/999/engagement")[0], 404)
        self.assertEqual(get(self.server, "/api/campaigns/bulk/999/engagement")[0], 404)

    def test_bulk_and_contact_routes(self):
        self.sql("""INSERT INTO bulk_runs(id,request_id,name,audience,messages,starts,created,eligible)
                    VALUES (1,'b1','Studio','{}','[]',?,?,0)""", (T0, T0))
        status, body = get(self.server, "/api/campaigns/bulk/1/engagement")
        self.assertEqual((status, json.loads(body)["totals"]["sent"]), (200, 0))
        status, body = get(self.server, "/api/contacts/1/engagement")
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(body)["recent"]), 5)

    def test_performance_route_has_new_metrics(self):
        payload = json.loads(get(self.server, "/api/campaigns/performance")[1])
        metrics = payload["campaigns"]["5"]
        for key in ("clicked", "click_rate", "ctor", "unsubscribe_rate"):
            self.assertIn(key, metrics)
        self.assertEqual(payload["totals"]["clicked"], 2)


class EngagementAuthTest(unittest.TestCase):
    def test_engagement_routes_require_sign_in_in_live_mode(self):
        with TemporaryDirectory() as tmp:
            settings = Settings({"APP_MODE": "live", "PUBLIC_URL": "https://crm.example.com",
                                 "ADMIN_PASSWORD": "a-very-long-unique-admin-password-1234",
                                 "APP_DB": str(Path(tmp) / "live.sqlite3")})
            server = _FakeServer(Desk(settings, Providers(settings)))
            for path in ("/api/campaigns/1/engagement", "/api/campaigns/bulk/1/engagement",
                         "/api/contacts/1/engagement"):
                self.assertEqual(get(server, path, host="crm.example.com")[0], 401, path)


class EngagementPerformanceTest(Seeded):
    EVENTS, MESSAGES, CONTACTS = 200_000, 50_000, 20_000

    def test_engagement_on_200k_events_is_fast(self):
        with self.desk.db(True) as db:
            db.execute("""INSERT INTO campaigns(id,request_id,name,channel,subject,body,followup,delay_hours,auto_reply,
                                                auto_payment,created) VALUES (7,'big','Big','email','s','b','f',24,0,0,?)""",
                       (T0,))
            db.execute("""INSERT INTO campaigns(id,request_id,name,channel,subject,body,followup,delay_hours,auto_reply,
                                                auto_payment,created) VALUES (8,'other','Other','email','s','b','f',24,0,0,?)""",
                       (T0,))
            db.executemany(
                "INSERT INTO contacts(id,channel,address,name,opted_in,consent_source,consent_at) VALUES (?,?,?,?,1,'f','x')",
                [(1000 + n, "email", f"p{n}@perf.test", f"P{n}") for n in range(self.CONTACTS)])
            db.executemany(
                """INSERT INTO messages(id,contact_id,campaign_id,kind,body,status,due,created,updated,send_attempted,
                                        step,variant,delivery,track_ref,opened)
                   VALUES (?,?,7,?,'b','accepted',?,?,?,?,?,?,?,?,?)""",
                [(10_000 + n, 1000 + n % self.CONTACTS, "initial" if n < 30_000 else "followup", T0, T0, T0, T0,
                  0 if n < 30_000 else 1 + n % 2, "AB"[n % 2], "delivered" if n % 7 else "bounced",
                  f"m{10_000 + n}", T0 + 99 if n % 11 == 0 else None) for n in range(self.MESSAGES)])
            db.executemany(
                """INSERT INTO email_links(ref,idx,url,label) VALUES (?,?,?,?)""",
                [(f"m{10_000 + n}", 0, f"https://perf.test/{n % 40}", f"Link {n % 40}") for n in range(self.MESSAGES)])
            db.executemany(
                """INSERT INTO email_events(ref,message_id,contact_id,campaign_id,step,variant,kind,link_idx,at,agent)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                [(f"m{10_000 + n % self.MESSAGES}", 10_000 + n % self.MESSAGES, 1000 + (n % self.MESSAGES) % self.CONTACTS,
                  7 if n % 10 else 8, 0 if n % self.MESSAGES < 30_000 else 1, "AB"[n % 2],
                  "click" if n % 5 == 0 else "open", 0 if n % 5 == 0 else None, T0 + 60 + (n * 37) % (10 * DAY),
                  ("human", "human", "human", "proxy", "bot")[n % 5 if n % 5 else 1])
                 for n in range(self.EVENTS)])
        campaign_metrics.ensure_indexes(self.desk)          # what engagement_for does on first use
        with self.desk.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM email_events").fetchone()[0], self.EVENTS)
            timings = []
            for _ in range(3):
                started = time.perf_counter()
                report = campaign_metrics.engagement(db, campaign_id=7, now=T0 + 20 * DAY)
                timings.append(time.perf_counter() - started)
        print(f"\nengagement(): 200k events / 50k messages — runs {[round(t * 1000) for t in timings]} ms")
        self.assertGreater(report["totals"]["opened"], 1000)
        self.assertTrue(report["links"] and report["timeline"]["points"] and len(report["recent"]) == 50)
        # Plan target is 300 ms on a dev machine; allow headroom so shared CI runners do not flake.
        self.assertLess(min(timings), 1.0)


if __name__ == "__main__":
    unittest.main()
