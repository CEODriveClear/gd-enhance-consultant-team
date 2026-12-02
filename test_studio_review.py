"""Tests for MediaStore Range streaming, version timers, internal vs client comment isolation, zero-login review & intake."""
from __future__ import annotations

from pathlib import Path
import tempfile
import time
import unittest

from desk import Desk, Settings
from providers import Providers
from studio.media import parse_range_header
from studio.service import StudioError, StudioService


class StudioReviewAndAutomationsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = Settings({
            "APP_MODE": "demo",
            "APP_DB": str(Path(self.tmp.name) / "review.sqlite3"),
            "STUDIO_MEDIA_DIR": str(Path(self.tmp.name) / "media"),
        })
        self.desk = Desk(self.settings, Providers(self.settings))
        self.studio = StudioService(self.desk)
        self.admin = {"id": 0, "username": "admin", "name": "Admin", "role": "admin"}

        br = self.studio.route("POST", "/api/studio/brands", {}, {"name": "Summit Client"}, self.admin)
        self.brand = br["brand"]
        self.project_id = br["default_project_id"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_range_header_parser_and_local_media_upload(self):
        self.assertEqual(parse_range_header("bytes=0-15", 100), (0, 15))
        self.assertEqual(parse_range_header("bytes=50-", 100), (50, 99))
        self.assertEqual(parse_range_header("bytes=-10", 100), (90, 99))
        self.assertIsNone(parse_range_header("bytes=200-300", 100))

        init = self.studio.route("POST", "/api/studio/media/upload-init", {}, {
            "original_name": "cut_v1.mp4", "mime_type": "video/mp4", "project_id": self.project_id,
        }, self.admin)
        sample_bytes = b"0123456789abcdefghijklmnopqrstuvwxyz"
        saved = self.studio.save_uploaded_media_bytes(init["file_id"], sample_bytes, self.admin)
        self.assertEqual(saved["size_bytes"], len(sample_bytes))
        done = self.studio.route("POST", "/api/studio/media/upload-complete", {}, {"file_id": init["file_id"]}, self.admin)
        self.assertEqual(done["file"]["file_kind"], "video")
        row = self.studio.resolve_media_for_user(init["file_id"], self.admin)
        self.assertEqual(self.studio.media.read_local_slice(row["storage_key"], 10, 6), b"abcdef")

    def test_zero_login_review_isolates_internal_comments_locks_download_and_supports_undo(self):
        init = self.studio.route("POST", "/api/studio/media/upload-init", {}, {
            "original_name": "final_cut.mp4", "mime_type": "video/mp4", "project_id": self.project_id,
        }, self.admin)
        self.studio.save_uploaded_media_bytes(init["file_id"], b"fake-mp4-stream-payload", self.admin)

        task = self.studio.route("POST", "/api/studio/tasks", {}, {
            "project_id": self.project_id,
            "title": "Hero Brand Reel",
            "status": "awaiting_client_review",
            "file_id": init["file_id"],
            "price_cents": 75000,
        }, self.admin)["task"]

        # Post one INTERNAL comment and one CLIENT comment
        self.studio.route("POST", f"/api/studio/tasks/{task['id']}/comments", {}, {
            "body": "INTERNAL SECRET: Editor took 2 extra hours.",
            "visibility": "internal",
            "timecode_start_ms": 5000,
        }, self.admin)
        self.studio.route("POST", f"/api/studio/tasks/{task['id']}/comments", {}, {
            "body": "Please confirm logo sizing at 0:12.",
            "visibility": "client",
            "timecode_start_ms": 12000,
        }, self.admin)

        share = self.studio.route("POST", "/api/studio/share-links", {}, {
            "scope": "task", "scope_id": task["id"], "lock_download_until_approved": True,
        }, self.admin)["share_link"]
        tok = share["token"]

        # Public review payload must NEVER leak internal comments or pricing
        pub = self.studio.route_public("GET", f"/api/public/review/{tok}", {}, None)
        pub_task = pub["tasks"][0]
        self.assertEqual(len(pub_task["comments"]), 1)
        self.assertIn("logo sizing", pub_task["comments"][0]["body"])
        self.assertNotIn("price_cents", pub_task)
        self.assertFalse(pub_task["can_download"])

        # Download BEFORE approval is strictly blocked with 403
        with self.assertRaises(StudioError) as dl_err:
            self.studio.resolve_media_for_share(tok, init["file_id"], download=True)
        self.assertEqual(dl_err.exception.status, 403)
        # Streaming preview still works
        stream_row = self.studio.resolve_media_for_share(tok, init["file_id"], download=False)
        self.assertEqual(stream_row["id"], init["file_id"])

        # Client posts a timecoded drawing comment + requests revisions -> can undo within grace window
        self.studio.route_public("POST", f"/api/public/review/{tok}/comments", {}, {
            "task_id": task["id"],
            "author_name": "Client CEO",
            "body": "Trim intro by 1 second",
            "timecode_start_ms": 1000,
            "timecode_end_ms": 2500,
            "drawing": [{"type": "rect", "color": "#f59e0b", "x": 0.1, "y": 0.2, "w": 0.3, "h": 0.2}],
        })
        rev = self.studio.route_public("POST", f"/api/public/review/{tok}/decision", {}, {
            "task_id": task["id"], "decision": "request_revisions", "author_name": "Client CEO",
        })
        self.assertEqual(rev["transition"]["to_status"], "revisions_requested")
        self.assertEqual(rev["transition"]["revision_count"], 1)

        # Undo within window restores awaiting_client_review
        undone = self.studio.route_public("POST", f"/api/public/review/{tok}/decision", {}, {
            "task_id": task["id"], "decision": "undo", "author_name": "Client CEO",
        })
        self.assertEqual(undone["transition"]["to_status"], "awaiting_client_review")

        # Client approves -> downloads immediately unlock!
        app_res = self.studio.route_public("POST", f"/api/public/review/{tok}/decision", {}, {
            "task_id": task["id"], "decision": "approve", "author_name": "Client CEO",
        })
        self.assertEqual(app_res["transition"]["to_status"], "approved")
        dl_row = self.studio.resolve_media_for_share(tok, init["file_id"], download=True)
        self.assertEqual(dl_row["id"], init["file_id"])

        # Revoking share link invalidates public access
        self.studio.route("DELETE", f"/api/studio/share-links/{tok}", {}, None, self.admin)
        with self.assertRaises(StudioError) as rev_err:
            self.studio.route_public("GET", f"/api/public/review/{tok}", {}, None)
        self.assertEqual(rev_err.exception.status, 404)

    def test_builtin_automation_timers_auto_submit_and_send_back_on_comments(self):
        task = self.studio.route("POST", "/api/studio/tasks", {}, {
            "project_id": self.project_id, "title": "Timer Test Cut", "status": "to_be_edited",
        }, self.admin)["task"]

        # Uploading V2 arms auto_submit_after_upload timer (default 5 min)
        self.studio.route("POST", f"/api/studio/tasks/{task['id']}/versions", {}, {"notes": "V2 rough cut"}, self.admin)
        fired = self.studio.step_automations(current_time=int(time.time()) + 600)
        self.assertEqual(fired, 1)
        t_after_v2 = self.studio.route("GET", f"/api/studio/tasks/{task['id']}", {}, None, self.admin)["task"]
        self.assertEqual(t_after_v2["status"], "needs_review")

        # Posting a comment while in needs_review arms send_back_on_new_comments timer (default 10 min)
        self.studio.route("POST", f"/api/studio/tasks/{task['id']}/comments", {}, {
            "body": "Fix lower third typo", "visibility": "internal",
        }, self.admin)
        fired2 = self.studio.step_automations(current_time=int(time.time()) + 1200)
        self.assertEqual(fired2, 1)
        t_after_cmt = self.studio.route("GET", f"/api/studio/tasks/{task['id']}", {}, None, self.admin)["task"]
        self.assertEqual(t_after_cmt["status"], "revisions_requested")

        # Enabling skip_supervisor_after_first_round routes V3 straight to awaiting_client_review!
        self.studio.route("PATCH", "/api/studio/automations", {}, {
            "key": "skip_supervisor_after_first_round", "enabled": True,
        }, self.admin)
        self.studio.route("POST", f"/api/studio/tasks/{task['id']}/versions", {}, {"notes": "V3 fixed"}, self.admin)
        fired3 = self.studio.step_automations(current_time=int(time.time()) + 1800)
        self.assertEqual(fired3, 1)
        t_after_v3 = self.studio.route("GET", f"/api/studio/tasks/{task['id']}", {}, None, self.admin)["task"]
        self.assertEqual(t_after_v3["status"], "awaiting_client_review")

    def test_client_intake_form_triage_and_auto_approve(self):
        tok = self.brand["intake_token"]
        info = self.studio.route_public("GET", f"/api/public/intake/{tok}", {}, None)
        self.assertEqual(info["brand"]["name"], "Summit Client")

        sub = self.studio.route_public("POST", f"/api/public/intake/{tok}", {}, {
            "requester_name": "Client Marketing",
            "requester_email": "mkt@summit.test",
            "title": "Memorial Day Promo",
            "brief_md": "30s vertical ad with bold text hook",
        })
        self.assertEqual(sub["status"], "pending")
        dec = self.studio.route("POST", f"/api/studio/intake/{sub['request_id']}/decision", {}, {"decision": "approve"}, self.admin)
        self.assertEqual(dec["status"], "approved")
        self.assertTrue(dec["task_id"] > 0)

        # Turn on auto_approve_intake -> creates task immediately
        self.studio.route("PATCH", "/api/studio/automations", {}, {"key": "auto_approve_intake", "enabled": True}, self.admin)
        sub2 = self.studio.route_public("POST", f"/api/public/intake/{tok}", {}, {
            "requester_name": "Client Marketing", "title": "Auto-Approved Cut", "brief_md": "Fast turnaround",
        })
        self.assertEqual(sub2["status"], "approved")
        self.assertTrue(sub2["created_task_id"] > 0)


if __name__ == "__main__":
    unittest.main()
