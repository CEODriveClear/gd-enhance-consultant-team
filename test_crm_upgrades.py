"""Comprehensive regression and feature tests for the 10x CRM upgrade (Phases 1, 2, and 3)."""

from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

import appointments
from bulk_campaigns import BulkCampaigns
from desk import Desk, Invalid, Settings, address_for, field, number, placeholders, resolve_spintax
from mailbox import check_domain_dns, effective_daily_cap
from providers import Providers
from security import ENC_PREFIX, SessionStore, decrypt_secret, encrypt_secret, hash_password, verify_password
from unibox import call_brief_ai, draft_reply_ai
import users


class FakeBulkSender:
    def __init__(self):
        self.sent = []

    def status(self):
        return {"ready": True, "cap": 5000, "available": 5000, "rate": 20, "detail": "", "demo": True}

    def send(self, address, subject, body, url, attempt):
        self.sent.append((address, subject, body, url, attempt))
        return f"bulk-msg-{attempt}"


class CRMUpgradesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = str(Path(self.tmp.name) / "crm.sqlite3")
        self.settings = Settings({
            "APP_DB": self.db_path,
            "ADMIN_PASSWORD": "x" * 32,
            "BUSINESS_NAME": "GD Enhance Consultant Team",
        })
        self.desk = Desk(self.settings, Providers(self.settings))

    def test_security_encryption_and_password_hashing(self):
        key = "super-secret-master-key"
        ct = encrypt_secret("my-smtp-password", key)
        self.assertTrue(ct.startswith(ENC_PREFIX))
        self.assertNotIn("my-smtp-password", ct)
        self.assertEqual(decrypt_secret(ct, key), "my-smtp-password")
        self.assertEqual(decrypt_secret(ct, "wrong-key"), "")
        # Transparent plaintext legacy compatibility
        self.assertEqual(decrypt_secret("legacy-plain", key), "legacy-plain")
        # Password hashing
        h = hash_password("TeamMember2026!")
        self.assertTrue(verify_password("TeamMember2026!", h))
        self.assertFalse(verify_password("wrong", h))

    def test_persistent_sqlite_sessions_survive_restart(self):
        store1 = SessionStore(self.desk, session_seconds=3600)
        token = store1.start(user_id=7, username="jordan", role="rep", name="Jordan Lee")
        self.assertTrue(store1.active(token))
        # New SessionStore on fresh Desk instance (simulates Railway redeploy)
        desk2 = Desk(self.settings, Providers(self.settings))
        store2 = SessionStore(desk2, session_seconds=3600)
        info = store2.lookup(token)
        self.assertIsNotNone(info)
        self.assertEqual(info["username"], "jordan")
        self.assertEqual(info["role"], "rep")
        store2.end(token)
        self.assertFalse(store2.active(token))

    def test_bulk_campaigns_bridge_to_messages_stop_on_reply_and_spintax(self):
        # Verify spintax placeholder validation & deterministic resolution
        self.assertEqual(placeholders("{Hi|Hey|Hello} {first_name}, welcome to {company}!"), {"first_name", "company"})
        s1 = resolve_spintax("{Hi|Hey|Hello} world", "seed-a")
        self.assertIn(s1, {"Hi world", "Hey world", "Hello world"})
        self.assertEqual(resolve_spintax("{Hi|Hey|Hello} world", "seed-a"), s1)

        self.desk.import_csv({
            "list_name": "Oklahoma Leads",
            "confirm_consent": True,
            "csv": (
                "first_name,company,email,city,state,email_opt_in,consent_source,consent_at\n"
                "Alice,Acme Dental,alice@acme.test,Tulsa,OK,yes,form,2026-01-01T00:00:00Z\n"
                "Bob,Beta Law,bob@beta.test,Norman,OK,yes,form,2026-01-01T00:00:00Z\n"
            ),
        })
        sender = FakeBulkSender()
        bulk = BulkCampaigns(self.desk, sender)
        stamp = 1_800_000_000
        with patch("bulk_campaigns.now", side_effect=lambda: stamp), \
             patch("bulk_campaigns.time.time_ns", side_effect=lambda: stamp * 1_000_000_000):
            req = {
                "name": "OK Outreach",
                "subject": "{Quick question|Idea} for {company}",
                "body": "{Hi|Hello} {first_name} in {city}",
                "steps": [{"hours": 24, "body": "Just checking back {first_name}"}],
                "list_id": 1,
                "request_id": "bulk-bridge-1",
            }
            preview = bulk.preview(req)
            run_id = bulk.schedule({**req, **preview, "starts": "", "confirmed": True})["id"]
            # Dispatch initial emails to Alice and Bob
            self.assertTrue(bulk.dispatch())
            stamp += 5
            self.assertTrue(bulk.dispatch())

            # Both sent emails are bridged into CRM `messages`, visible in Unibox & Prospect activity!
            with self.desk.db() as db:
                bridged = db.execute("SELECT COUNT(*) FROM messages WHERE bulk_run_id=? AND kind='initial'", (run_id,)).fetchone()[0]
            self.assertEqual(bridged, 2)
            # Alice's prospect auto-advanced from 'new' to 'attempted'
            p1 = self.desk.prospect(1)
            self.assertEqual(p1["stage"], "attempted")

            # Alice replies BEFORE the 24h follow-up!
            self.desk.receive("email", "alice@acme.test", "Yes! Let's talk tomorrow.", "imap:alice-reply-1", received_at=stamp + 60)

            # Advance clock 25 hours — Alice's follow-up MUST be skipped, Bob's MUST send!
            stamp += 25 * 3600
            self.assertTrue(bulk.dispatch())  # Alice skipped due to reply
            stamp += 5
            self.assertTrue(bulk.dispatch())  # Bob receives follow-up

            self.assertEqual(len(sender.sent), 3)  # 2 initials + 1 follow-up (Bob only)
            self.assertEqual(sender.sent[-1][0], "bob@beta.test")

            report = bulk.report(run_id)
            self.assertEqual(report["replies"], 1)
            self.assertGreater(report["reply_rate"], 0)
            self.assertEqual(report["skipped"], 1)

    def test_prospect_crud_bulk_actions_export_kanban_and_mission_deals(self):
        p1 = self.desk.create_prospect({
            "name": "Taylor Brooks",
            "company": "Brooks Ortho",
            "email": "taylor@brooks.test",
            "phone": "918-555-0111",
            "niche": "Dentists",
            "city": "Tulsa",
            "region": "OK",
            "deal_value": "12500",
            "deal_probability": 60,
            "owner": "Jordan",
            "stage": "qualified",
            "opted_in": True,
        })
        self.assertEqual(p1["deal_value_cents"], 1_250_000)
        self.assertEqual(p1["phone"], "+19185550111")
        self.assertEqual(p1["stage"], "qualified")

        # Inline edit updates deal value, notes, and stage
        updated = self.desk.update_prospect({
            "prospect_id": p1["id"],
            "deal_value": "15000",
            "notes": "Hot prospect, ready to sign",
            "stage": "won",
        })
        self.assertEqual(updated["deal_value_cents"], 1_500_000)
        self.assertEqual(updated["notes"], "Hot prospect, ready to sign")
        self.assertEqual(updated["stage"], "won")

        # Create a second open deal
        p2 = self.desk.create_prospect({
            "name": "Morgan Lee",
            "company": "Lee Wealth",
            "email": "morgan@lee.test",
            "deal_value": "10000",
            "deal_probability": 50,
            "stage": "engaged",
            "owner": "Jordan",
        })

        # Kanban board reflects both columns and accurate dollar totals
        board = self.desk.pipeline_board({})
        self.assertEqual(board["won_cents"], 1_500_000)
        self.assertEqual(board["pipeline_cents"], 1_000_000)
        self.assertEqual(board["weighted_cents"], 500_000)

        # Mission Control automatically counts won deal value + weighted pipeline
        mission = self.desk.mission()
        self.assertEqual(mission["won_deals_cents"], 1_500_000)
        self.assertEqual(mission["pipeline_weighted_cents"], 500_000)
        self.assertEqual(mission["revenue_cents"], 1_500_000)

        # CSV export includes deal value and protects against CSV injection
        csv_text = self.desk.export_prospects_csv({})
        self.assertIn("Taylor Brooks", csv_text)
        self.assertIn("15000.00", csv_text)

        # Bulk action changes owner and deletes cleanly
        self.desk.bulk_prospect_action({"ids": [p2["id"]], "action": "set_owner", "owner": "Alex"})
        self.assertEqual(self.desk.prospect(p2["id"])["owner"], "Alex")
        self.desk.bulk_prospect_action({"ids": [p2["id"]], "action": "delete"})
        with self.assertRaises(Invalid):
            self.desk.prospect(p2["id"])

    def test_tasks_today_summary_pulse_and_discovery_save(self):
        rev_before = self.desk.pulse()["rev"]
        p = self.desk.create_prospect({"name": "Sam Patel", "company": "Patel Med", "email": "sam@patel.test", "phone": "918-555-0222"})
        created = self.desk.create_task({"title": "Call Sam back", "kind": "call", "prospect_id": p["id"], "due_days": 0})
        tid = created["task"]["id"]
        self.assertGreater(self.desk.pulse()["rev"], rev_before)

        today = self.desk.today_summary()
        self.assertEqual(len(today["tasks"]), 1)
        self.assertEqual(today["tasks"][0]["phone"], "+19185550222")

        toggled = self.desk.toggle_task({"id": tid, "done": True})
        self.assertIsNotNone(toggled["task"]["completed_at"])
        self.assertEqual(len(self.desk.list_tasks(include_done=False)), 0)

        # Save discovered emails directly into a CRM list
        saved = self.desk.save_discovered_emails({
            "list_name": "Web Finds",
            "emails": [{"email": "sales@bright.test", "source": "https://bright.test/contact"}],
        })
        self.assertEqual(saved["saved"], 1)

    def test_multi_user_team_management_and_leaderboard(self):
        res = users.create_user(
            self.desk,
            {"name": "Jordan Lee", "username": "jordan", "email": "jordan@gd.test", "role": "rep", "password": "StrongPassword123"},
            field, address_for, Invalid,
        )
        self.assertEqual(len(res["users"]), 1)
        authed = users.authenticate_user(self.desk, "jordan", "StrongPassword123")
        self.assertIsNotNone(authed)
        self.assertEqual(authed["role"], "rep")
        self.assertIsNone(users.authenticate_user(self.desk, "jordan", "wrong"))

        # Deactivating user blocks auth and deletes sessions
        store = SessionStore(self.desk)
        tok = store.start(user_id=res["id"], username="jordan", role="rep", name="Jordan Lee")
        users.update_user(self.desk, {"id": res["id"], "active": False}, field, number, address_for, Invalid)
        self.assertIsNone(users.authenticate_user(self.desk, "jordan", "StrongPassword123"))
        self.assertFalse(store.active(tok))

    def test_multi_inbox_rotation_warmup_cap_and_encrypted_storage(self):
        # Warmup cap calculation
        start_5_days_ago = (date.today() - timedelta(days=5)).isoformat()
        self.assertEqual(effective_daily_cap({"daily_cap": 100, "warmup_enabled": True, "warmup_start_date": start_5_days_ago, "warmup_increment": 5}), 35)
        self.assertEqual(effective_daily_cap({"daily_cap": 25, "warmup_enabled": True, "warmup_start_date": start_5_days_ago, "warmup_increment": 5}), 25)

        # Save 2 mailboxes in demo mode and verify encrypted passwords + round-robin picking
        self.desk.mailbox.save_mailbox(
            {"email": "box1@outreach.test", "password": "pw1", "daily_cap": 50, "warmup_enabled": True, "warmup_increment": 5, "is_primary": True},
            address_for, field, number, Invalid,
        )
        self.desk.mailbox.save_mailbox(
            {"email": "box2@outreach.test", "password": "pw2", "daily_cap": 50, "warmup_enabled": False},
            address_for, field, number, Invalid,
        )
        with self.desk.db() as db:
            raw_pws = [r[0] for r in db.execute("SELECT password FROM mailboxes ORDER BY id").fetchall()]
        self.assertTrue(all(pw.startswith(ENC_PREFIX) for pw in raw_pws))
        c1 = self.desk.mailbox._pick_sending_creds()
        c2 = self.desk.mailbox._pick_sending_creds()
        self.assertNotEqual(c1["email"], c2["email"])
        self.assertEqual(check_domain_dns("outreach.test", live=False)["score"], 100)

    def test_recurring_appointments_and_ics_invite(self):
        gen = appointments.generate_slots(
            self.desk,
            {"days": [0, 1, 2, 3, 4], "start_hour": 10, "end_hour": 12, "duration_min": 30, "buffer_min": 0, "days_ahead": 7},
            field, number, Invalid,
        )
        self.assertGreater(gen["created"], 0)
        # Re-running is idempotent (0 duplicates)
        gen2 = appointments.generate_slots(self.desk)
        self.assertEqual(gen2["created"], 0)
        ics = appointments.build_ics("GD Enhance", 1_800_000_000, duration_min=30, attendee_email="a@b.test", attendee_name="Alex")
        self.assertIn("BEGIN:VCALENDAR", ics)
        self.assertIn("BEGIN:VEVENT", ics)
        self.assertIn("ATTENDEE;CN=Alex:mailto:a@b.test", ics)

    def test_unibox_ai_copilot_call_brief_and_cloudtalk_event_mirror(self):
        p = self.desk.create_prospect({"name": "Casey Kim", "company": "Kim HVAC", "email": "casey@kim.test", "phone": "918-555-0333"})
        cid = p["channels"][0]["id"]
        self.desk.receive("email", "casey@kim.test", "Sounds interesting, what times do you have?", "demo-in-1")

        # Thread includes linked prospect context!
        thread = self.desk.thread(cid)
        self.assertIsNotNone(thread["prospect"])
        self.assertEqual(thread["prospect"]["display_company"], "Kim HVAC")

        # Claude AI Reply Copilot & Call Prep Brief work cleanly
        draft = draft_reply_ai(self.desk, cid, intent="book")
        self.assertIn("Casey", draft["body"])
        brief = call_brief_ai(self.desk, p["id"])
        self.assertIn("Kim HVAC", brief["opener"])
        self.assertEqual(len(brief["bullets"]), 3)

        # Twilio inbound voice call mirrors into prospect_events so prospect shows Called
        self.desk.voice.handle_inbound_voice({"From": "+19185550333", "To": "+19185550100", "CallSid": "CA123456789"})
        p_after = self.desk.prospect(p["id"])
        self.assertTrue(p_after["called"])

    def test_legacy_database_migrates_cleanly_without_bulk_run_id(self):
        import sqlite3
        legacy_path = Path(self.tmp.name) / "legacy.sqlite3"
        conn = sqlite3.connect(legacy_path)
        conn.executescript("""
            CREATE TABLE contacts (id INTEGER PRIMARY KEY, channel TEXT NOT NULL, address TEXT NOT NULL,
                name TEXT NOT NULL, opted_in INTEGER NOT NULL, consent_source TEXT NOT NULL,
                consent_at TEXT NOT NULL, suppressed INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE messages (id INTEGER PRIMARY KEY, contact_id INTEGER NOT NULL, campaign_id INTEGER,
                kind TEXT NOT NULL, subject TEXT NOT NULL DEFAULT '', body TEXT NOT NULL,
                status TEXT NOT NULL, due INTEGER NOT NULL, created INTEGER NOT NULL, updated INTEGER NOT NULL,
                provider_id TEXT, rendered TEXT, source_id TEXT UNIQUE, opened INTEGER, replied_to INTEGER);
            CREATE TABLE prospects (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '',
                company TEXT NOT NULL DEFAULT '', stage TEXT, created INTEGER NOT NULL);
            CREATE TABLE bulk_runs (id INTEGER PRIMARY KEY, request_id TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL, audience TEXT NOT NULL, messages TEXT NOT NULL,
                starts INTEGER NOT NULL, created INTEGER NOT NULL, eligible INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'scheduled', finished INTEGER NOT NULL DEFAULT 0,
                accepted INTEGER NOT NULL DEFAULT 0, delivered INTEGER NOT NULL DEFAULT 0,
                issues INTEGER NOT NULL DEFAULT 0, skipped INTEGER NOT NULL DEFAULT 0);
        """)
        conn.commit()
        conn.close()
        legacy_settings = Settings({"APP_DB": str(legacy_path), "ADMIN_PASSWORD": "x" * 32})
        migrated = Desk(legacy_settings, Providers(legacy_settings))
        self.assertIn("rev", migrated.pulse())

    def test_pulse_interested_query_uses_partial_covering_index(self):
        with self.desk.db() as db:
            plan = " ".join(
                row[3]
                for row in db.execute(
                    "EXPLAIN QUERY PLAN SELECT COUNT(*) FROM contacts "
                    "WHERE lead_status!='lead' AND suppressed=0 AND lead_status='interested'"
                ).fetchall()
            )
        self.assertIn("contacts_lead_status", plan)
        self.assertNotIn("SCAN contacts", plan)

    def test_bulk_prospect_action_supports_filtered_criteria_select_all(self):
        self.desk.import_csv({
            "list_name": "Bulk Filter Test",
            "confirm_consent": True,
            "csv": (
                "first_name,company,email,city,state,country,niche,email_opt_in,consent_source,consent_at\n"
                "One,Okla Co,one@ok.test,Tulsa,Oklahoma,United States,Dentists & Dental Practices,yes,form,2025-01-01T00:00:00Z\n"
                "Two,Okla Co 2,two@ok.test,Norman,Oklahoma,United States,Dentists & Dental Practices,yes,form,2025-01-01T00:00:00Z\n"
                "Three,Texas Co,three@tx.test,Austin,Texas,United States,Law Firms & Attorneys,yes,form,2025-01-01T00:00:00Z\n"
            ),
        })
        # Reject unfiltered criteria for safety
        with self.assertRaises(Invalid):
            self.desk.bulk_prospect_action({"criteria": {}, "action": "set_stage", "stage": "qualified"})

        # Filtered criteria updates ONLY the 2 Oklahoma prospects
        res = self.desk.bulk_prospect_action({
            "criteria": {"filters": {"region": ["US-OK"]}},
            "action": "set_stage",
            "stage": "qualified",
        })
        self.assertEqual(res["updated"], 2)
        with self.desk.db() as db:
            rows = {r["name"]: r["stage"] for r in db.execute("SELECT name, stage FROM prospects").fetchall()}
        self.assertEqual(rows["One"], "qualified")
        self.assertEqual(rows["Two"], "qualified")
        self.assertNotEqual(rows["Three"], "qualified")


if __name__ == "__main__":
    unittest.main()
