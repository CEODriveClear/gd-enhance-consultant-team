"""Tracking settings, per-campaign overrides, hot-lead signal, engagement segment filters and nightly upkeep."""

import json
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import segments
import tracking_settings
from desk import Desk, Settings
from providers import Providers


class Invalid(ValueError):
    pass


class Base(unittest.TestCase):
    env = {}

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = str(Path(tmp.name) / "crm.sqlite3")
        self.desk = self.make()
        with self.desk.db(True) as db:
            for n in range(1, 7):
                db.execute("INSERT INTO contacts(id,channel,address,name,opted_in,consent_source,consent_at) "
                           "VALUES (?,?,?,?,1,'form','2026-01-01')", (n, "email", f"c{n}@acme.test", f"C{n}"))

    def make(self):
        settings = Settings({"APP_DB": self.path, "ADMIN_PASSWORD": "x" * 32, "PUBLIC_URL": "https://desk.test", **self.env})
        return Desk(settings, Providers(settings))

    def sql(self, query, args=()):
        with self.desk.db(True) as db:
            db.execute(query, args)

    def rows(self, query, args=()):
        with self.desk.db() as db:
            return [dict(r) for r in db.execute(query, args)]

    def event(self, contact, kind, at, *, agent="human", ref="m1", idx=None):
        self.sql("INSERT INTO email_events(ref,contact_id,kind,link_idx,at,agent) VALUES (?,?,?,?,?,?)",
                 (ref, contact, kind, idx, at, agent))

    def status(self, contact):
        return self.rows("SELECT lead_status,lead_status_reason FROM contacts WHERE id=?", (contact,))[0]


class SettingsTests(Base):
    def test_defaults_come_from_environment(self):
        cur = tracking_settings.current(self.desk)
        self.assertTrue(cur["track_opens"] and cur["track_clicks"])
        self.assertEqual(cur["tracking_retention_days"], 395)
        self.assertEqual(cur["overridden"], [])

    def test_save_persists_and_applies_live(self):
        tracking_settings.save(self.desk, {"track_clicks": False, "tracking_retention_days": 30,
                                           "tracking_base_url": "t.example.com"}, Invalid)
        self.assertFalse(self.desk.tracking.enabled("clicks"))
        self.assertTrue(self.desk.tracking.enabled("opens"))
        self.assertEqual(self.desk.tracking.open_url("m1").split("/t/o/")[0], "https://t.example.com")
        again = self.make()  # restart: DB values win over env defaults
        self.assertFalse(again.s.track_clicks)
        self.assertEqual(again.s.tracking_retention_days, 30)
        self.assertEqual(again.s.tracking_base_url, "https://t.example.com")

    def test_blank_domain_falls_back_to_public_url(self):
        tracking_settings.save(self.desk, {"tracking_base_url": "https://t.example.com"}, Invalid)
        cur = tracking_settings.save(self.desk, {"tracking_base_url": ""}, Invalid)
        self.assertEqual(cur["tracking_base_url"], "https://desk.test")

    def test_validation(self):
        for bad in ({"track_opens": "yes"}, {"tracking_retention_days": 0}, {"tracking_retention_days": "9"},
                    {"tracking_retention_days": True}, {"tracking_base_url": "javascript:alert(1)"},
                    {"tracking_base_url": "https://t.example.com/path"}, {"tracking_base_url": "https://u:p@t.example.com"},
                    {"tracking_base_url": "not a host"}):
            with self.assertRaises(Invalid, msg=bad):
                tracking_settings.save(self.desk, bad, Invalid)
        self.assertEqual(tracking_settings.current(self.desk)["overridden"], [])

    def test_env_off_stays_off_until_saved_on(self):
        self.env = {"TRACK_EMAIL_OPENS": "false"}
        desk = self.make()
        self.assertFalse(desk.s.track_opens)
        tracking_settings.save(desk, {"track_opens": True}, Invalid)
        self.assertTrue(desk.tracking.enabled("opens"))

    def test_check_domain(self):
        table = {"t.example.com": ["10.0.0.1"], "desk.test": ["10.0.0.1"], "other.example.com": ["10.0.0.2"]}

        def resolve(name):
            if name not in table:
                raise OSError("nope")
            return table[name]
        self.assertTrue(tracking_settings.check_domain(self.desk, "t.example.com", resolve)["ok"])
        self.assertFalse(tracking_settings.check_domain(self.desk, "other.example.com", resolve)["ok"])
        self.assertFalse(tracking_settings.check_domain(self.desk, "missing.example.com", resolve)["ok"])
        self.assertFalse(tracking_settings.check_domain(self.desk, "bad host", resolve)["ok"])
        self.assertTrue(tracking_settings.check_domain(self.desk, "https://desk.test", resolve)["ok"])


class CampaignOverrideTests(Base):
    def test_bulk_and_sequence_override_round_trip(self):
        bulk_id = self.make_bulk()
        result = tracking_settings.set_campaign(self.desk, "bulk", bulk_id, {"opens": False, "clicks": True}, Invalid)
        self.assertEqual(result["tracking"], {"opens": False, "clicks": True})
        stored = self.rows("SELECT tracking_json FROM bulk_runs WHERE id=?", (bulk_id,))[0]["tracking_json"]
        self.assertFalse(self.desk.tracking.enabled("opens", stored))
        self.assertTrue(self.desk.tracking.enabled("clicks", stored))
        tracking_settings.set_campaign(self.desk, "bulk", bulk_id, {}, Invalid)  # clears back to "follow global"
        self.assertEqual(self.rows("SELECT tracking_json FROM bulk_runs WHERE id=?", (bulk_id,))[0]["tracking_json"], "{}")

    def test_rejects_bad_input(self):
        bulk_id = self.make_bulk()
        for args in (("nope", bulk_id, {}), ("bulk", "1", {}), ("bulk", True, {}), ("bulk", 999, {}),
                     ("bulk", bulk_id, {"opens": "no"})):
            with self.assertRaises(Invalid, msg=args):
                tracking_settings.set_campaign(self.desk, *args, Invalid)

    def test_global_off_beats_campaign_on(self):
        bulk_id = self.make_bulk()
        tracking_settings.set_campaign(self.desk, "bulk", bulk_id, {"opens": True}, Invalid)
        tracking_settings.save(self.desk, {"track_opens": False}, Invalid)
        stored = self.rows("SELECT tracking_json FROM bulk_runs WHERE id=?", (bulk_id,))[0]["tracking_json"]
        self.assertFalse(self.desk.tracking.enabled("opens", stored))

    def make_bulk(self):
        with self.desk.db(True) as db:
            return db.execute("INSERT INTO bulk_runs(request_id,name,audience,messages,variant_b,created,starts,eligible) "
                              "VALUES ('r1','Run','{}','[]','{}',?,?,0)", (int(time.time()),) * 2).lastrowid


class HotLeadTests(Base):
    NOW = 1_800_000_000

    def hot(self):
        return tracking_settings.mark_hot_leads(self.desk, now=self.NOW)

    def test_three_human_opens_in_window(self):
        for i in range(3):
            self.event(1, "open", self.NOW - 3600 * (i + 1))
        for i in range(2):
            self.event(2, "open", self.NOW - 3600 * (i + 1))
        self.assertEqual(self.hot(), [1])
        self.assertEqual(self.status(1)["lead_status"], "interested")
        self.assertIn("opened 3 times", self.status(1)["lead_status_reason"])
        self.assertEqual(self.status(2)["lead_status"], "lead")
        self.assertEqual(self.rows("SELECT lead_status_source s FROM contacts WHERE id=1")[0]["s"], "")

    def test_single_human_click(self):
        self.event(3, "click", self.NOW - 100, idx=0)
        self.sql("INSERT INTO email_links(ref,idx,url) VALUES ('m1',0,'https://acme.test/book')")
        self.assertEqual(self.hot(), [3])
        self.assertIn("clicked", self.status(3)["lead_status_reason"])

    def test_unsubscribe_click_is_not_a_signal(self):
        self.sql("INSERT INTO email_links(ref,idx,url) VALUES ('m1',1,'https://desk.test/unsubscribe/abc')")
        self.event(3, "click", self.NOW - 100, idx=1)
        self.assertEqual(self.hot(), [])

    def test_bots_proxies_and_old_events_do_not_count(self):
        for agent in ("bot", "proxy", "bot"):
            self.event(1, "open", self.NOW - 60, agent=agent)
        self.event(2, "click", self.NOW - 60, agent="bot", idx=0)
        for _ in range(3):
            self.event(4, "open", self.NOW - 8 * 86400)
        self.assertEqual(self.hot(), [])

    def test_never_overrides_existing_status_or_suppressed(self):
        self.sql("UPDATE contacts SET lead_status='not_interested', lead_status_source='manual' WHERE id=1")
        self.sql("UPDATE contacts SET lead_status='won' WHERE id=2")
        self.sql("UPDATE contacts SET suppressed=1 WHERE id=3")
        self.sql("UPDATE contacts SET lead_status_source='ai' WHERE id=4")
        for c in (1, 2, 3, 4):
            self.event(c, "click", self.NOW - 60, idx=0)
        self.assertEqual(self.hot(), [])
        self.assertEqual(self.status(1)["lead_status"], "not_interested")

    def test_idempotent(self):
        self.event(1, "click", self.NOW - 60, idx=0)
        self.assertEqual(self.hot(), [1])
        self.assertEqual(self.hot(), [])


class SegmentTests(Base):
    def ids(self, value, since=0):
        clause, params = segments.engagement_predicate(value, since=since)
        return [r["id"] for r in self.rows(f"SELECT c.id FROM contacts c WHERE {clause} ORDER BY c.id", params)]

    def setUp(self):
        super().setUp()
        for contact in (1, 2, 3, 4):
            self.send(contact, f"m{contact}")
        self.event(1, "open", 100)                       # opened
        self.event(2, "click", 100, ref="m2", idx=0)      # clicked (implies opened)
        self.event(3, "open", 100, ref="m3", agent="bot")  # bot only -> did not open
        # contact 4 sent, nothing; contacts 5, 6 never sent

    def send(self, contact, ref):
        with self.desk.db(True) as db:
            db.execute("INSERT INTO messages(contact_id,kind,status,body,due,created,updated,track_ref) "
                       "VALUES (?,?,?,?,0,0,0,?)", (contact, "initial", "accepted", "x", ref))

    def test_filters(self):
        self.assertEqual(self.ids("opened"), [1, 2])
        self.assertEqual(self.ids("clicked"), [2])
        self.assertEqual(self.ids("not_opened"), [3, 4])

    def test_since_window(self):
        self.assertEqual(self.ids("opened", since=101), [])
        self.assertEqual(self.ids("not_opened", since=101), [1, 2, 3, 4])

    def test_clean_and_empty(self):
        self.assertEqual(segments.engagement_predicate(""), ("", ()))
        self.assertEqual(segments.clean_engagement("", Invalid), "")
        self.assertEqual(segments.clean_engagement("clicked", Invalid), "clicked")
        with self.assertRaises(Invalid):
            segments.clean_engagement("whatever", Invalid)
        with self.assertRaises(ValueError):
            segments.engagement_predicate("x")


class NightlyTests(Base):
    def test_purges_and_marks_hot_once(self):
        now = int(time.time())
        self.event(1, "open", now - 400 * 86400)
        self.event(2, "click", now - 60, idx=0)
        result = self.desk.tracking_nightly()
        self.assertEqual(result["purged"], 1)
        self.assertEqual(result["hot"], [2])
        self.assertIsNone(self.desk.tracking_nightly())  # throttled
        self.assertEqual(len(self.rows("SELECT id FROM email_events")), 1)

    def test_retention_setting_drives_purge(self):
        now = int(time.time())
        tracking_settings.save(self.desk, {"tracking_retention_days": 10}, Invalid)
        self.event(1, "open", now - 20 * 86400)
        self.assertEqual(tracking_settings.nightly(self.desk, now=1)["purged"], 1)


class HttpTests(Base):
    env = {"APP_MODE": "demo"}

    def setUp(self):
        super().setUp()
        from test_engagement_api import _FakeServer
        self.server = _FakeServer(self.desk)

    def call(self, method, path, body=None):
        from test_engagement_api import _FakeSocket
        import app as crm_app
        payload = json.dumps(body).encode() if body is not None else b""
        head = f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:8765\r\nX-GD-Request: 1\r\n"
        if method == "POST":
            head += f"Content-Type: application/json\r\nContent-Length: {len(payload)}\r\n"
        sock = _FakeSocket(head.encode() + b"\r\n" + payload)
        crm_app.Handler(sock, ("127.0.0.1", 55555), self.server)
        raw, _, text = sock._wfile.getvalue().partition(b"\r\n\r\n")
        return int(raw.split(b" ", 2)[1]), json.loads(text or b"{}")

    def test_settings_round_trip(self):
        status, cur = self.call("GET", "/api/tracking/settings")
        self.assertEqual((status, cur["track_opens"]), (200, True))
        status, cur = self.call("POST", "/api/tracking/settings", {"track_opens": False, "tracking_retention_days": 60})
        self.assertEqual((status, cur["track_opens"], cur["tracking_retention_days"]), (200, False, 60))
        self.assertFalse(self.desk.s.track_opens)
        self.assertEqual(self.call("POST", "/api/tracking/settings", {"tracking_retention_days": 0})[0], 400)

    def test_campaign_override_route(self):
        bulk_id = CampaignOverrideTests.make_bulk(self)
        status, out = self.call("POST", "/api/tracking/campaign", {"kind": "bulk", "id": bulk_id, "opens": False})
        self.assertEqual((status, out["tracking"]), (200, {"opens": False}))
        self.assertEqual(self.call("POST", "/api/tracking/campaign", {"kind": "bulk", "id": 999})[0], 400)

    def test_check_domain_route_rejects_junk(self):
        status, out = self.call("POST", "/api/tracking/check-domain", {"domain": "bad host"})
        self.assertEqual((status, out["ok"]), (200, False))


if __name__ == "__main__":
    unittest.main()
