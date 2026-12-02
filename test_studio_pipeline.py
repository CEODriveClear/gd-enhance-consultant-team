"""Tests for Studio pipeline statuses, project stages, variant rollup, filters, workload, calendar, and analytics."""
from __future__ import annotations

from pathlib import Path
import tempfile
import time
import unittest

from desk import Desk, Settings
from providers import Providers
from studio.constants import PROJECT_STAGES, TASK_STATUSES
from studio.service import StudioService


class StudioPipelineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = Settings({
            "APP_MODE": "demo",
            "APP_DB": str(Path(self.tmp.name) / "pipeline.sqlite3"),
            "STUDIO_MEDIA_DIR": str(Path(self.tmp.name) / "media"),
        })
        self.desk = Desk(self.settings, Providers(self.settings))
        self.studio = StudioService(self.desk)
        self.admin = {"id": 0, "username": "admin", "name": "Admin", "role": "admin"}

    def tearDown(self):
        self.tmp.cleanup()

    def test_demo_seed_populates_all_9_statuses_and_is_idempotent(self):
        n1 = self.studio.seed_demo_if_empty()
        self.assertGreaterEqual(n1, 12)
        self.assertEqual(self.studio.seed_demo_if_empty(), 0)

        boot = self.studio.route("GET", "/api/studio/bootstrap", {}, None, self.admin)
        self.assertEqual(len(boot["statuses"]), len(TASK_STATUSES))
        self.assertEqual(len(boot["project_stages"]), len(PROJECT_STAGES))
        for st in TASK_STATUSES:
            self.assertGreaterEqual(boot["counts"]["by_status"][st["key"]], 1, f"Missing demo task in {st['key']}")

    def test_cuts_decide_parent_automation_rollup(self):
        br = self.studio.route("POST", "/api/studio/brands", {}, {"name": "Variant Studio"}, self.admin)
        pid = br["default_project_id"]
        parent = self.studio.route("POST", "/api/studio/tasks", {}, {
            "project_id": pid,
            "title": "Spring Campaign Pack",
            "task_kind": "variant_parent",
            "variant_titles": ["Hook A", "Hook B"],
        }, self.admin)["task"]
        self.assertEqual(len(parent["variants"]), 2)
        c1, c2 = parent["variants"]

        # Move child 1 to revisions -> parent immediately rolls to revisions_requested
        self.studio.route("PATCH", f"/api/studio/tasks/{c1['id']}", {}, {"status": "revisions_requested"}, self.admin)
        p_now = self.studio.route("GET", f"/api/studio/tasks/{parent['id']}", {}, None, self.admin)["task"]
        self.assertEqual(p_now["status"], "revisions_requested")

        # Approve both children -> parent rolls up to approved
        self.studio.route("PATCH", f"/api/studio/tasks/{c1['id']}", {}, {"status": "approved"}, self.admin)
        self.studio.route("PATCH", f"/api/studio/tasks/{c2['id']}", {}, {"status": "approved"}, self.admin)
        p_done = self.studio.route("GET", f"/api/studio/tasks/{parent['id']}", {}, None, self.admin)["task"]
        self.assertEqual(p_done["status"], "approved")

    def test_filters_saved_views_bulk_trash_workload_calendar_and_analytics(self):
        self.studio.seed_demo_if_empty()
        # Filter overdue
        overdue = self.studio.route("GET", "/api/studio/tasks", {"deadline": ["overdue"]}, None, self.admin)["tasks"]
        self.assertTrue(len(overdue) >= 1)
        self.assertTrue(all(t["overdue"] for t in overdue))

        # Filter documents
        docs = self.studio.route("GET", "/api/studio/tasks", {"task_kind": ["document"]}, None, self.admin)["tasks"]
        self.assertTrue(len(docs) >= 1)
        self.assertTrue(all(t["task_kind"] == "document" for t in docs))

        # Saved views CRUD
        sv = self.studio.route("POST", "/api/studio/views", {}, {
            "name": "Overdue Queue", "view_mode": "board", "filters": {"deadline": "overdue"},
        }, self.admin)["view"]
        views = self.studio.route("GET", "/api/studio/views", {}, None, self.admin)["views"]
        self.assertTrue(any(v["id"] == sv["id"] for v in views))
        self.studio.route("DELETE", f"/api/studio/views/{sv['id']}", {}, None, self.admin)

        # Bulk status + soft delete + restore
        all_tasks = self.studio.route("GET", "/api/studio/tasks", {}, None, self.admin)["tasks"]
        target_id = all_tasks[0]["id"]
        self.studio.route("POST", "/api/studio/tasks/bulk", {}, {"ids": [target_id], "action": "status", "status": "internal_approval"}, self.admin)
        self.assertEqual(self.studio.route("GET", f"/api/studio/tasks/{target_id}", {}, None, self.admin)["task"]["status"], "internal_approval")

        self.studio.route("DELETE", f"/api/studio/tasks/{target_id}", {}, None, self.admin)
        trash = self.studio.route("GET", "/api/studio/tasks", {"trash": ["1"]}, None, self.admin)["tasks"]
        self.assertTrue(any(t["id"] == target_id for t in trash))
        self.studio.route("POST", f"/api/studio/tasks/{target_id}/restore", {}, {}, self.admin)
        trash_after = self.studio.route("GET", "/api/studio/tasks", {"trash": ["1"]}, None, self.admin)["tasks"]
        self.assertFalse(any(t["id"] == target_id for t in trash_after))

        # Workload, Calendar, Files, Analytics
        wl = self.studio.route("GET", "/api/studio/workload", {}, None, self.admin)
        self.assertEqual(len(wl["days"]), 14)
        self.assertTrue(len(wl["members"]) >= 2)
        today = time.strftime("%Y-%m-%d")
        blk = self.studio.route("POST", "/api/studio/workload/blocks", {}, {
            "user_id": wl["members"][0]["id"], "task_id": target_id, "work_date": today, "hours": 3.5,
        }, self.admin)["block"]
        self.studio.route("DELETE", f"/api/studio/workload/blocks/{blk['id']}", {}, None, self.admin)

        cal = self.studio.route("GET", "/api/studio/calendar", {"mode": ["deadline"]}, None, self.admin)
        self.assertTrue(len(cal["events"]) >= 1)

        files = self.studio.route("GET", "/api/studio/files", {}, None, self.admin)
        self.assertTrue(len(files["brand_cards"]) >= 4)

        ana = self.studio.route("GET", "/api/studio/analytics", {}, None, self.admin)
        self.assertGreaterEqual(ana["summary"]["total_tasks"], 12)


if __name__ == "__main__":
    unittest.main()
