"""Tests for Studio portal role isolation, legacy DB migration, ACLs, onboarding invites, and CRM handoff."""
from __future__ import annotations

from pathlib import Path
import sqlite3
import tempfile
import unittest

from desk import Desk, Settings
from providers import Providers
from studio.acl import can_access_crm, can_access_studio, is_studio_only_role
from studio.service import StudioError, StudioService
import users


class StudioACLTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "studio_acl.sqlite3"
        self.media_dir = Path(self.tmp.name) / "media"
        self.settings = Settings({
            "APP_MODE": "demo",
            "APP_DB": str(self.db_path),
            "STUDIO_MEDIA_DIR": str(self.media_dir),
        })
        self.desk = Desk(self.settings, Providers(self.settings))
        self.studio = StudioService(self.desk)
        self.admin = {"id": 0, "username": "admin", "name": "Admin", "role": "admin"}

    def tearDown(self):
        self.tmp.cleanup()

    def test_legacy_users_table_migrates_to_support_editor_and_supervisor(self):
        legacy_db = Path(self.tmp.name) / "legacy.sqlite3"
        conn = sqlite3.connect(legacy_db)
        conn.executescript("""
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                email TEXT NOT NULL DEFAULT '',
                name TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL DEFAULT 'rep' CHECK (role IN ('admin','rep')),
                password_hash TEXT NOT NULL,
                ct_agent_id TEXT NOT NULL DEFAULT '',
                signature_json TEXT NOT NULL DEFAULT '{}',
                active INTEGER NOT NULL DEFAULT 1,
                created INTEGER NOT NULL
            );
            INSERT INTO users(id, username, email, name, role, password_hash, created)
            VALUES (1, 'salesrep', 'rep@example.com', 'Sales Rep', 'rep', 'hash', 100);
        """)
        conn.commit()
        conn.close()

        settings = Settings({"APP_MODE": "demo", "APP_DB": str(legacy_db), "STUDIO_MEDIA_DIR": str(self.media_dir)})
        desk = Desk(settings, Providers(settings))
        with desk.db() as db:
            old = db.execute("SELECT username, role FROM users WHERE id=1").fetchone()
            self.assertEqual(old["username"], "salesrep")
            self.assertEqual(old["role"], "rep")
            # Now inserting an editor must succeed
            db.execute(
                "INSERT INTO users(username, name, role, password_hash, created) VALUES ('ed1','Editor One','editor','hash',101)"
            )
            ed = db.execute("SELECT role FROM users WHERE username='ed1'").fetchone()
            self.assertEqual(ed["role"], "editor")

    def test_role_portal_boundaries(self):
        self.assertTrue(can_access_crm(self.admin))
        self.assertTrue(can_access_studio(self.admin))
        self.assertFalse(is_studio_only_role(self.admin))

        rep = {"id": 2, "role": "rep"}
        self.assertTrue(can_access_crm(rep))
        self.assertFalse(can_access_studio(rep))

        ed = {"id": 3, "role": "editor"}
        sup = {"id": 4, "role": "supervisor"}
        for u in (ed, sup):
            self.assertFalse(can_access_crm(u))
            self.assertTrue(can_access_studio(u))
            self.assertTrue(is_studio_only_role(u))

    def test_editor_scoping_hides_unassigned_brands_pricing_and_leadership_hq(self):
        b1 = self.studio.route("POST", "/api/studio/brands", {}, {"name": "Alpha Brand"}, self.admin)
        b2 = self.studio.route("POST", "/api/studio/brands", {}, {"name": "Beta Secret Brand"}, self.admin)
        p1 = b1["default_project_id"]
        p2 = b2["default_project_id"]

        t1 = self.studio.route("POST", "/api/studio/tasks", {}, {
            "project_id": p1, "title": "Alpha Cut", "price_cents": 50000, "editor_pay_cents": 10000,
        }, self.admin)["task"]
        t2 = self.studio.route("POST", "/api/studio/tasks", {}, {
            "project_id": p2, "title": "Beta Secret Cut", "price_cents": 90000,
        }, self.admin)["task"]

        # Create HQ boards (one editor-visible, one leadership-only)
        self.studio.route("POST", "/api/studio/hq/boards", {}, {
            "name": "Editor SOP", "restricted_roles": "admin,supervisor,editor",
        }, self.admin)
        self.studio.route("POST", "/api/studio/hq/boards", {}, {
            "name": "Leadership Playbook", "restricted_roles": "admin,supervisor",
        }, self.admin)

        # Invite an editor scoped ONLY to Alpha Brand
        inv = self.studio.route("POST", "/api/studio/invites", {}, {
            "role": "editor", "sub_role": "Short-Form", "brand_ids": [b1["brand"]["id"]],
        }, self.admin)["invite"]

        accepted = self.studio.route_public("POST", f"/api/public/invite/{inv['token']}", {}, {
            "username": "sam.editor", "name": "Sam Editor", "email": "sam@studio.test", "password": "securepassword123",
        })
        self.assertEqual(accepted["redirect"], "/studio")
        ed_user = accepted["user"]

        # Single-use invite cannot be reused
        with self.assertRaises(StudioError) as ctx:
            self.studio.route_public("POST", f"/api/public/invite/{inv['token']}", {}, {
                "username": "other.editor", "name": "Other", "password": "securepassword123",
            })
        self.assertEqual(ctx.exception.status, 410)

        # Editor bootstrap sees Alpha Brand, NOT Beta Secret Brand
        boot = self.studio.route("GET", "/api/studio/bootstrap", {}, None, ed_user)
        brand_names = [b["name"] for b in boot["brands"]]
        self.assertEqual(brand_names, ["Alpha Brand"])
        self.assertFalse(boot["user"]["can_see_pricing"])
        self.assertFalse(boot["user"]["can_access_crm"])

        # Editor task list sees Alpha Cut with pricing stripped, never Beta Secret Cut
        tasks = self.studio.route("GET", "/api/studio/tasks", {}, None, ed_user)["tasks"]
        self.assertEqual([t["id"] for t in tasks], [t1["id"]])
        self.assertIsNone(tasks[0]["price_cents"])
        self.assertIsNone(tasks[0]["editor_pay_cents"])

        # Editor attempting to open Beta Secret Cut directly gets 403
        with self.assertRaises(StudioError) as ctx2:
            self.studio.route("GET", f"/api/studio/tasks/{t2['id']}", {}, None, ed_user)
        self.assertEqual(ctx2.exception.status, 403)

        # Editor cannot self-approve or publish tasks
        with self.assertRaises(StudioError) as ctx3:
            self.studio.route("PATCH", f"/api/studio/tasks/{t1['id']}", {}, {"status": "approved"}, ed_user)
        self.assertEqual(ctx3.exception.status, 403)

        # Editor sees Editor SOP but NOT Leadership Playbook in HQ
        boards = self.studio.route("GET", "/api/studio/hq/boards", {}, None, ed_user)["boards"]
        self.assertEqual([b["name"] for b in boards], ["Editor SOP"])

    def test_new_supervisor_auto_receives_all_active_brands(self):
        self.studio.route("POST", "/api/studio/brands", {}, {"name": "Brand One"}, self.admin)
        self.studio.route("POST", "/api/studio/brands", {}, {"name": "Brand Two"}, self.admin)
        inv = self.studio.route("POST", "/api/studio/invites", {}, {"role": "supervisor"}, self.admin)["invite"]
        sup = self.studio.route_public("POST", f"/api/public/invite/{inv['token']}", {}, {
            "username": "lead.sup", "name": "Lead Sup", "password": "securepassword123",
        })["user"]
        boot = self.studio.route("GET", "/api/studio/bootstrap", {}, None, sup)
        self.assertEqual(len(boot["brands"]), 2)
        self.assertTrue(boot["user"]["can_manage"])

    def test_crm_prospect_one_click_handoff_to_studio(self):
        with self.desk.db(True) as db:
            pid = db.execute(
                "INSERT INTO prospects(name, company, stage, created) VALUES ('Jordan Lee','Peak Roofing','won',100)"
            ).lastrowid
        rep = {"id": 9, "username": "rep1", "name": "Rep One", "role": "rep"}
        res = self.studio.route("POST", "/api/studio/brands/from-prospect", {}, {"prospect_id": pid}, rep)
        self.assertFalse(res["already_existed"])
        self.assertEqual(res["brand"]["name"], "Peak Roofing")
        self.assertTrue(res["studio_url"].startswith("/studio#brand/"))
        # Calling again is idempotent
        res2 = self.studio.route("POST", "/api/studio/brands/from-prospect", {}, {"prospect_id": pid}, rep)
        self.assertTrue(res2["already_existed"])
        self.assertEqual(res2["brand"]["id"], res["brand"]["id"])


if __name__ == "__main__":
    unittest.main()
