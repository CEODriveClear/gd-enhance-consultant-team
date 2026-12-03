import csv
from io import StringIO
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from campaigns import Campaigns
from desk import Desk, Settings
import prospect_scale as scale
from providers import Providers
from test_crm_features import old_database


CSV_HEADER = ["full_name", "company", "niche", "email", "phone", "city", "state", "country",
              "notes", "email_opt_in", "sms_opt_in"]


def rows(count):
    output = StringIO()
    writer = csv.writer(output)
    writer.writerow(CSV_HEADER)
    for index in range(count):
        city, state = ("Dallas", "TX") if index % 2 else ("Toronto", "ON")
        writer.writerow(("", f"Shared office {index:04}", "Dental",
                         f"office{index}@example.test", "", city, state,
                         "US" if state == "TX" else "CA", "Sub-industry: Dental offices", "no", "no"))
    return output.getvalue()


def make_desk(path):
    settings = Settings({"APP_DB": str(path)})
    return Desk(settings, Providers(settings))


class ScaleTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "fixture.sqlite3"

    def check_exact(self, desk):
        campaigns = Campaigns(desk)
        criteria = {"filters": {"region": ["US-TX"]}}

        def read():
            directory = desk.prospect_map({**criteria, "directory": True})
            directory.pop("cursor", None)
            segment = campaigns.segment_preview({**criteria, "facet": "sub_niche"})
            dashboard = desk.dashboard()
            return (directory, segment, dashboard["lists"], dashboard["mission"]["won"],
                    desk.prospect_map({}), desk.territory({"list_id": 0, "options": True}),
                    campaigns.contact_page({"channel": "email", "list_id": 1}))

        accelerated = read()
        try:
            with desk.db(True) as db:
                db.execute("UPDATE scale_checkpoint SET ready=0")
            self.assertEqual(read(), accelerated)
        finally:
            with desk.db(True) as db:
                db.execute("UPDATE scale_checkpoint SET ready=1")

    def test_bulk_and_generic_writes_are_exact_after_changes(self):
        desk = make_desk(self.path)
        original = rows(72)
        desk.import_csv({"confirm_consent": True, "list_name": "Shared inboxes", "csv": original})
        desk.import_csv({"confirm_consent": True, "list_name": "Overlap", "csv": original})
        desk.import_csv({"confirm_consent": True, "list_name": "Overlap", "csv": (
            "full_name,company,niche,email,phone,city,state,country,email_opt_in,sms_opt_in\n"
            "María Silva,Some Company,Manufacturing,maria@example.test,2145550123,Dallas,TX,US,no,no\n"
        )})
        with desk.db(True) as db:
            email = db.execute("SELECT id FROM contacts WHERE address='office1@example.test'").fetchone()[0]
            db.execute("UPDATE contacts SET opted_in=1 WHERE id=?", (email,))
            db.execute("UPDATE contacts SET suppressed=1 WHERE address='office3@example.test'")
            db.execute("DELETE FROM list_members WHERE list_id=1 AND contact_id=?", (email,))
            db.execute("INSERT INTO prospect_lists VALUES(1,2) ON CONFLICT DO NOTHING")
        desk.prospect_stage({"prospect_id": 4, "stage": "won"})
        desk.prospect_call({"prospect_id": 2, "outcome": "connected", "request_id": "test-scale-call-123"})
        self.assertEqual(desk.prospect_map({})["total"], 73)
        self.check_exact(desk)
        with desk.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM scale_eligible").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM scale_dirty").fetchone()[0], 0)

    def test_indexed_substrings_phone_and_real_cursor(self):
        desk = make_desk(self.path)
        desk.import_csv({"confirm_consent": True, "list_name": "Directory", "csv": rows(110)})
        first = desk.prospect_map({"directory": True})
        second = desk.prospect_map({"directory": True, "cursor": first["cursor"], "offset": first["next"]})
        by_offset = desk.prospect_map({"directory": True, "offset": 32})
        self.assertEqual(second, by_offset)
        self.assertFalse({row["id"] for row in first["records"]} & {row["id"] for row in second["records"]})
        desk.import_csv({"confirm_consent": True, "list_name": "Directory", "csv":
                         "full_name,company,niche,phone,city,state,country\n"
                         "Mara,Other Company,Legal,2145550123,Dallas,TX,US\n"})
        for query in ("office32@", "Ed office 00", "business nowhere", "44", "(214) 555-0123"):
            request = {"q": query, "directory": True, "options": False}
            indexed = desk.prospect_map(request)
            with patch("prospect_scale.indexed_search", return_value=False):
                self.assertEqual(indexed, desk.prospect_map(request))
        with desk.db() as db:
            plan = [row[3] for row in db.execute("""
                EXPLAIN QUERY PLAN SELECT id FROM scale_directory
                WHERE (niche,region,name)>(?,?,?)
                ORDER BY niche,region,name,id LIMIT 32
            """, ("Dental", "Ontario", "Shared office 0031"))]
            self.assertTrue(any("SEARCH" in line and "scale_default_order" in line for line in plan), plan)

    def test_list_pages_include_both_membership_types_and_keep_order(self):
        desk = make_desk(self.path)
        desk.import_csv({"confirm_consent": True, "list_name": "Everyone", "csv": rows(110)})
        with desk.db(True) as db:
            list_id = db.execute("INSERT INTO lists(name) VALUES ('Selected offices')").lastrowid
            db.execute("INSERT INTO prospect_lists SELECT id,? FROM prospects WHERE id BETWEEN 41 AND 75", (list_id,))
            db.execute("INSERT INTO list_members SELECT ?,id FROM contacts WHERE id BETWEEN 75 AND 110", (list_id,))
        criteria = {"directory": True, "list_id": list_id, "options": False}
        for sort in ("default", "name"):
            request = {**criteria, "sort": sort}
            first = desk.prospect_map(request)
            second = desk.prospect_map({**request, "offset": first["next"], "cursor": first["cursor"]})
            third = desk.prospect_map({**request, "offset": second["next"], "cursor": second["cursor"]})
            self.assertEqual(first["matched"], 70)
            self.assertEqual(sorted(row["id"] for page in (first, second, third) for row in page["records"]), list(range(41, 111)))
            with patch("prospects.DIRECTORY_ORDER_WINDOW", 1):
                self.assertEqual(desk.prospect_map(request), first)
                self.assertEqual(desk.prospect_map({**request, "offset": first["next"], "cursor": first["cursor"]}), second)
        result = desk.prospect_map({**criteria, "q": "office109@"})
        self.assertEqual([row["id"] for row in result["records"]], [110])
        with patch("prospects.directory_page", side_effect=AssertionError("Empty lists should skip the page query")):
            self.assertEqual(desk.prospect_map({**criteria, "list_id": 999})["matched"], 0)

    def test_lazy_facet_is_scoped_and_preserves_selected_options(self):
        desk = make_desk(self.path)
        desk.import_csv({"confirm_consent": True, "list_name": "Two regions", "csv": rows(40)})
        request = {"directory": True, "facets_only": True, "facet": "region", "list_id": 1,
                   "filters": {"region": ["US-CA"]}}
        with patch("prospects.directory_page", side_effect=AssertionError("Facet request should skip the page query")):
            result = desk.prospect_map(request)
        self.assertEqual(set(result), {"options"})
        self.assertEqual({row["value"]: row["count"] for row in result["options"]["region"]},
                         {"US-CA": 0, "US-TX": 20, "CA-ON": 20})

    def test_existing_database_backfills_in_restartable_batches(self):
        old_database(self.path, 75)
        desk = make_desk(self.path)
        with desk.db() as db:
            self.assertFalse(scale.ready(db))
        expected = desk.prospect_map({})
        self.assertTrue(scale.backfill_step(desk, batch=13))
        reopened = make_desk(self.path)
        with reopened.db() as db:
            self.assertEqual(db.execute("SELECT last_prospect FROM scale_checkpoint").fetchone()[0], 13)
        while scale.backfill_step(reopened, batch=13):
            pass
        self.assertEqual(reopened.prospect_map({}), expected)
        self.assertFalse(scale.backfill_step(make_desk(self.path)))
        with reopened.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM scale_directory").fetchone()[0], 75)
            self.assertTrue(scale.ready(db))
            self.assertIsNone(db.execute("PRAGMA foreign_key_check").fetchone())

    def test_background_import_resumes_after_batch_commit(self):
        desk = make_desk(self.path)
        raw = ("email,email_opt_in,consent_source,consent_at\n" + "".join(
            f"office{i}@example.test,yes,signup form,2025-01-01T00:00:00Z\n" for i in range(4200)
        )).encode("utf-8")
        desk.uploads.mkdir()
        job = "fixture"
        (desk.uploads / (job + ".csv")).write_bytes(raw)
        desk.register_upload(job, "Resume", len(raw), consent_confirmed=False)
        stop = threading.Event()
        original = desk.commit_import_batch

        def pause(*args, **kwargs):
            original(*args, **kwargs)
            stop.set()

        with patch.object(desk, "commit_import_batch", side_effect=pause):
            desk.process_import(stop)
        job_state = desk.import_jobs()[0]
        self.assertEqual(job_state["status"], "processing")
        self.assertGreater(job_state["records"], 0)
        self.assertLess(job_state["records"], 4200)
        restarted = make_desk(self.path)
        restarted.process_import(threading.Event())
        self.assertEqual(restarted.import_jobs()[0]["records"], 4200)
        self.assertEqual(restarted.import_jobs()[0]["status"], "done")
        self.assertEqual(restarted.prospect_map({})["total"], 4200)
        with restarted.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM contacts WHERE opted_in=1").fetchone()[0], 0)

    def test_revision_cache_invalidates_and_covering_indexes_are_used(self):
        from bulk_campaigns import BulkCampaigns
        import app

        desk = make_desk(self.path)
        bulk = BulkCampaigns(desk)
        desk.import_csv({"confirm_consent": True, "list_name": "Scale Cache", "csv": rows(60)})
        # Populate caches
        dash1 = desk.dashboard()
        terr1 = desk.territory({"list_id": 0, "options": True})
        cat1 = bulk.assistant_catalog()
        self.assertEqual(dash1["mission"]["won"], 0)
        self.assertEqual(terr1["total"], 60)
        self.assertEqual(cat1["lists"][0]["emails"], 60)
        # Mutating stage or importing must immediately invalidate caches
        desk.prospect_stage({"prospect_id": 1, "stage": "won"})
        self.assertEqual(desk.dashboard()["mission"]["won"], 1)
        desk.import_csv({"confirm_consent": True, "list_name": "Scale Cache", "csv": (
            "full_name,company,niche,email,city,state,country,email_opt_in,consent_source,consent_at\n"
            "Alex Vance,Sooner Dental,Dental,alex@sooner.test,Tulsa,OK,US,yes,Form,2026-01-10T10:00:00Z\n"
        )})
        self.assertEqual(desk.territory({"list_id": 0, "options": True})["total"], 61)
        self.assertEqual(bulk.assistant_catalog()["lists"][0]["emails"], 61)
        # Verify bulk audience_preview & preview parity with scale ready=1 vs ready=0
        for payload in ({"list_id": 1}, {"criteria": {"list_id": 1, "filters": {"region": ["US-OK"]}}}):
            acc_aud = bulk.audience_preview(payload)
            acc_prev = bulk.preview({**payload, "name": "Test", "subject": "Hi", "body": "Body"})
            with desk.db(True) as db:
                db.execute("UPDATE scale_checkpoint SET ready=0")
            try:
                raw_aud = bulk.audience_preview(payload)
                raw_prev = bulk.preview({**payload, "name": "Test", "subject": "Hi", "body": "Body"})
            finally:
                with desk.db(True) as db:
                    db.execute("UPDATE scale_checkpoint SET ready=1")
            self.assertEqual((acc_aud["total"], acc_aud["eligible"], acc_aud["excluded"]),
                             (raw_aud["total"], raw_aud["eligible"], raw_aud["excluded"]))
            self.assertEqual((acc_prev["eligible"], acc_prev["excluded"], acc_prev["audience_key"]),
                             (raw_prev["eligible"], raw_prev["excluded"], raw_prev["audience_key"]))
        # Verify new covering indexes are picked by SQLite planner
        with desk.db() as db:
            plan_won = [r[3] for r in db.execute(
                "EXPLAIN QUERY PLAN SELECT COALESCE(SUM(total),0) FROM scale_totals WHERE list_id=0 AND total>0 AND stage='won'"
            )]
            self.assertTrue(any("scale_totals_stage_cov" in line for line in plan_won), plan_won)
            plan_dim = [r[3] for r in db.execute(
                "EXPLAIN QUERY PLAN SELECT id FROM scale_dimensions WHERE niche_slug='dental'"
            )]
            self.assertTrue(any("scale_dim_niche" in line for line in plan_dim), plan_dim)
        # Verify static asset cache computes ETag and gzip for large JSON/JS assets
        entry = app.STATIC_CACHE.get("/territory-atlas.json",
                                     Path(app.ROOT) / "static" / "territory-atlas.json", "application/json")
        self.assertTrue(entry["etag"].startswith('"') and entry["etag"].endswith('"'))
        self.assertIsNotNone(entry["gz"])
        self.assertLess(len(entry["gz"]), len(entry["raw"]) // 2)
