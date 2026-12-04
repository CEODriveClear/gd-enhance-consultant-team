"""Integration checks for the prospect graph and Lead Finder."""

from collections import Counter
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
import unittest

from desk import Desk, Invalid, Settings
from lead_catalog import build_catalog
from lead_finder import LeadFinder
from lead_sources import LeadSources
from prospects import STAGES
from providers import Providers
from segments import niche_slug

ROOT = Path(__file__).resolve().parent


def make_test_desk(path, live=False):
    settings = Settings({"APP_MODE": "live" if live else "demo", "APP_DB": str(path),
                         "PUBLIC_URL": "https://crm.example.test", "ADMIN_PASSWORD": "synthetic-credential-for-tests"})
    return Desk(settings, Providers(settings))


def old_database(path, count):
    schema = (ROOT / "schema.sql").read_text().split("CREATE TABLE IF NOT EXISTS prospect_profiles", 1)[0]
    stamps = int(time.time())
    stages = tuple(STAGES)
    with sqlite3.connect(path) as db:
        db.executescript(schema)
        db.executemany("INSERT INTO lists(id,name) VALUES (?,?)",
                       [(1, "Home Services"), (2, "Field Services"), (3, "Trade Partners"), (4, "Local Business")])
        db.executemany("INSERT INTO prospects(id,name,company,stage,created) VALUES (?,?,?,?,?)", (
            (i, f"Sample Prospect {i:05}", f"Company {i:05}", stages[(i-1) % 7], stamps)
            for i in range(1, count + 1)
        ))
        db.executemany("""INSERT INTO contacts(id,channel,address,name,opted_in,consent_source,consent_at,suppressed)
            VALUES (?,'email',?,?,1,'fixture','2025-01-01',?)""", (
            (i, f"sample{i:05}@example.test", f"Sample Prospect {i:05}", int(i == count))
            for i in range(1, count + 1)
        ))
        db.executemany("INSERT INTO prospect_channels VALUES (?,?)", ((i,i) for i in range(1,count+1)))
        db.executemany("INSERT INTO list_members VALUES (?,?)", ((1 + i % 4,i) for i in range(1,count+1)))
        db.executemany("""INSERT INTO prospect_events(prospect_id,kind,value,note,created)
                       VALUES (?,'call','voicemail','Left a follow-up note.',?)""",
                       ((i,stamps) for i in range(1,count+1,7)))
        db.execute("""INSERT INTO prospect_events(prospect_id,kind,value,note,created)
                    VALUES (?,'call','connected','Asked for a Tuesday callback.',?)""", (count,stamps))
        db.commit()


def snapshot(desk, **changes):
    return desk.prospect_map({"list_id":0,"q":"","called":"","stage":"","after":0,**changes})


def graph(desk):
    result, through, after = [], 0, 0
    while after is not None:
        page = desk.prospect_graph({"after":after,"through":through})
        result.extend(page["points"])
        through, after = page["through"], page["next"]
    return result


def source_query(**extra):
    return {"source":"local", "niche":"roofing contractors","location":"Dallas–Fort Worth, TX",
            "radius":0,"keywords":"","size":"",**extra}


def drain(finder):
    for _ in range(100):
        if not finder.step():
            return
    raise AssertionError("Lead Finder work did not settle")


class FeatureTests(unittest.TestCase):
    def test_csv_import_without_consent_keeps_valid_contacts_without_recording_opt_ins(self):
        with TemporaryDirectory() as temp:
            desk = make_test_desk(Path(temp) / "import.sqlite")
            data = {"list_name": "New list", "csv": (
                "email,phone,email_opt_in,sms_opt_in,consent_source,consent_at\n"
                "new@example.test,+19185550101,yes,yes,signup form,2025-01-01T00:00:00Z\n"
                "bad-email,,,,,\n"
            )}
            result = desk.import_csv(data)
            self.assertEqual((result["valid"], result["error_count"]), (2, 1))
            with desk.db() as db:
                recorded = db.execute("SELECT channel,opted_in,consent_source,consent_at FROM contacts ORDER BY channel")
                self.assertEqual([tuple(row) for row in recorded], [("email", 0, "", ""), ("sms", 0, "", "")])
            desk.import_csv({**data, "confirm_consent": True})
            with desk.db() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM contacts WHERE opted_in=1").fetchone()[0], 2)

    def test_segment_migration_backfills_existing_note_fields(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "legacy-segments.sqlite"
            old_database(path, 1)
            with sqlite3.connect(path) as db:
                db.execute("""CREATE TABLE prospect_profiles (
                    prospect_id INTEGER PRIMARY KEY, niche TEXT NOT NULL DEFAULT '', location TEXT NOT NULL DEFAULT '',
                    city TEXT NOT NULL DEFAULT '', region TEXT NOT NULL DEFAULT '', country TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '')""")
                db.execute("INSERT INTO prospect_profiles VALUES (1,?,?,?,?,?,?)", (
                    "Dentists & Dental Practices", "New York, New York", "Dallas", "US-TX", "US",
                    "Sub-industry: Dentists; Headcount: 0 - 25",
                ))
                consent = db.execute("SELECT opted_in,consent_source,consent_at,suppressed FROM contacts").fetchone()
            desk = make_test_desk(path)
            record = desk.prospect(1)
            self.assertEqual((record["niche_slug"], record["sub_niche"], record["headcount"], record["region"]),
                             ("dentists-dental-practices", "Dentists", "0 - 25", "US-TX"))
            desk.migrate()
            self.assertEqual(desk.prospect(1), record)
            with desk.db() as db:
                self.assertEqual(tuple(db.execute("SELECT opted_in,consent_source,consent_at,suppressed FROM contacts").fetchone()), consent)

    def test_directory_cascades_filters_groups_and_saves_views(self):
        with TemporaryDirectory() as temp:
            desk = make_test_desk(Path(temp) / "segments.sqlite")
            dental = "Dentists & Dental Practices"
            medical = "Medical Practices & Clinics"
            health = "Health & Wellness"
            csv = "Business,Category,Contact Name,Email,City,State,Country,Notes\n" + "\n".join(
                f"Company {i},{niche},{name},prospect{i}@example.test,{city},{state},United States,{notes}"
                for i, (niche, name, city, state, notes) in enumerate([
                    (dental, "Zoe", "Dallas", "Texas", "Sub-industry: Dentists; Headcount: 0 - 25"),
                    (dental, "Ana", "Austin", "Texas", "Sub-industry: New specialty; Headcount: > 100K"),
                    (dental, "Bree", "Miami", "Florida", "Headcount: No data found"),
                    (medical, "Cal", "Dallas", "Texas", "Sub-industry: Medical Practice; Headcount: 250 - 1K"),
                    (health, "Devi", "", "", ""),
                ])
            )
            imported = {"list_name": "Segmentation", "csv": csv, "confirm_consent": True}
            desk.import_csv(imported)
            desk.import_csv(imported)
            filters = {"niche": [niche_slug(dental)], "region": ["US-TX"]}
            result = desk.prospect_map({"filters": filters, "sort": "name", "direction": "desc"})
            self.assertEqual([row["name"] for row in result["records"]], ["Zoe", "Ana"])
            self.assertEqual(result["matched"], 2)
            self.assertEqual([(row["region"], row["country"], row["headcount"]) for row in result["records"]],
                             [("US-TX", "US", "0 - 25"), ("US-TX", "US", "> 100K")])
            self.assertEqual({option["value"]: option["count"] for option in result["options"]["region"]}["US-FL"], 1)
            self.assertEqual({option["value"]: option["count"] for option in result["options"]["niche"]}[niche_slug(medical)], 1)
            widened = {**filters, "niche": [niche_slug(dental), niche_slug(medical)]}
            self.assertEqual(desk.prospect_map({"filters": widened})["matched"], 3)
            self.assertEqual(desk.prospect_map({"filters": widened, "q": "zoe"})["matched"], 1)
            groups = desk.prospect_map({"filters": widened, "grouped": True})["groups"]
            self.assertEqual([(group["label"], group["count"]) for group in groups], [(dental, 2), (medical, 1)])
            page = desk.prospect_map({"filters": widened, "group": groups[0]["value"], "sort": "name"})
            self.assertEqual([row["name"] for row in page["records"]], ["Ana", "Zoe"])
            no_state = desk.prospect_map({"filters": {"region": [""]}})
            self.assertEqual([(row["name"], row["country"]) for row in no_state["records"]], [("Devi", "US")])
            saved = desk.save_view({"name": "Dentists in Texas", "settings": {"filters": filters, "sort": "name"}})
            updated = desk.save_view({"name": saved["name"], "settings": {"filters": widened, "sort": "niche"}})
            self.assertEqual(desk.saved_views()["views"], [updated])
            self.assertEqual(saved["id"], updated["id"])
            self.assertEqual(desk.dashboard()["lists"][0]["email_total"], 5)
            self.assertEqual(desk.dashboard()["lists"][0]["email"], 5)

    def test_prospect_csv_stores_all_fields_and_preserves_consent_on_reimport(self):
        header = ("Business,Category,Contact Name,Title,Email,Phone,Website,City,State,Country,LinkedIn,"
                  "Email Verification,Source,Notes,Outreach Status,Owner")
        csv = '\n'.join([
            header,
            'Sample Dental,Dentists & Dental Practices,Avery Quinn,Office Manager,avery@example.test,+19185550101,'
            'https://sample.example,Tulsa,Oklahoma,United States,https://linkedin.com/in/sample,Verified,'
            '"leads.csv, leads (2).csv","Sub-industry: Dentists; Headcount: 0 - 25",Not Contacted,Josh',
            'No Address,Dentists & Dental Practices,Jamie Smith,Dentist,,,https://no-address.example,Tulsa,'
            'Oklahoma,United States,,Unknown,leads.csv,,Not Contacted,',
            'Incomplete,Dentists & Dental Practices,,,,,,,,,,,,,,',
        ])
        with TemporaryDirectory() as temp:
            desk = make_test_desk(Path(temp) / "profiles.sqlite")
            data = {"list_name": "Prospect import", "confirm_consent": True}
            result = desk.import_csv({**data, "csv": csv})
            self.assertEqual((result["valid"], result["error_count"]), (2, 1))
            self.assertIn("no email or phone", result["errors"][0])
            expected = {
                "name": "Avery Quinn", "company": "Sample Dental", "niche": "Dentists & Dental Practices",
                "title": "Office Manager", "website": "https://sample.example", "city": "Tulsa",
                "region": "US-OK", "country": "US", "linkedin": "https://linkedin.com/in/sample",
                "email_verification": "Verified", "source": "leads.csv, leads (2).csv",
                "notes": "Sub-industry: Dentists; Headcount: 0 - 25", "outreach_status": "Not Contacted", "owner": "Josh",
                "niche_slug": "dentists-dental-practices", "sub_niche": "Dentists", "headcount": "0 - 25",
            }
            record = desk.prospect(1)
            self.assertEqual({key: record[key] for key in expected}, expected)
            self.assertEqual([row["address"] for row in record["channels"]], ["avery@example.test", "+19185550101"])
            self.assertEqual(snapshot(desk)["records"][0]["title"], "Office Manager")
            self.assertTrue(all(not channel["opted_in"] for channel in record["channels"]))
            with desk.db(True) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM contacts WHERE consent_source!=''").fetchone()[0], 0)
                db.execute("""UPDATE contacts SET opted_in=1,consent_source='web form',consent_at='2025-03-01',
                              suppressed=1 WHERE channel='email'""")
                db.execute("UPDATE prospects SET stage='qualified'")
            update = ("Business,Contact Name,Email,Job Title,Company URL,Linked In,Verification Status,Notes,"
                      "Outreach Status,Owner\nSample Dental,Avery Quinn,avery@example.test,Director,,"
                      "linkedin.com/in/updated,Catch All,,Replied,Mark")
            desk.import_csv({**data, "csv": update})
            record = desk.prospect(1)
            self.assertEqual((record["title"], record["linkedin"], record["email_verification"], record["owner"]),
                             ("Director", "linkedin.com/in/updated", "Catch All", "Mark"))
            self.assertEqual((record["outreach_status"], record["stage"]), ("Replied", "qualified"))
            self.assertEqual((record["website"], record["notes"], record["source"], record["niche"]),
                             tuple(expected[key] for key in ("website", "notes", "source", "niche")))
            with desk.db() as db:
                consent = db.execute("SELECT opted_in,consent_source,consent_at,suppressed FROM contacts WHERE channel='email'").fetchone()
                self.assertEqual(tuple(consent), (1, "web form", "2025-03-01", 1))
                self.assertEqual(db.execute("SELECT COUNT(*) FROM list_members").fetchone()[0], 2)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM prospects").fetchone()[0], 2)
            self.assertEqual(desk.prospect(2)["channels"], [])
            self.assertEqual(snapshot(desk, list_id=1)["matched"], 2)

    def test_existing_profile_table_migrates_in_place(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "legacy-profile.sqlite"
            old_database(path, 1)
            with sqlite3.connect(path) as db:
                db.execute("""CREATE TABLE prospect_profiles (
                    prospect_id INTEGER PRIMARY KEY, niche TEXT NOT NULL DEFAULT '', location TEXT NOT NULL DEFAULT '',
                    city TEXT NOT NULL DEFAULT '', region TEXT NOT NULL DEFAULT '', country TEXT NOT NULL DEFAULT '')""")
                db.execute("INSERT INTO prospect_profiles VALUES (1,'Dental','Tulsa, Oklahoma','Tulsa','US-OK','US')")
            desk = make_test_desk(path)
            record = desk.prospect(1)
            self.assertEqual((record["niche"], record["region"], record["website"], record["owner"]),
                             ("Dental", "US-OK", "", ""))
            self.assertTrue(record["channels"][0]["opted_in"])
            self.assertTrue(record["channels"][0]["suppressed"])
            self.assertEqual(make_test_desk(path).prospect(1), record)

    def test_full_map_on_copy_of_legacy_database(self):
        with TemporaryDirectory() as temp:
            old, copy = Path(temp) / "old.sqlite3", Path(temp) / "copy.sqlite3"
            old_database(old, 12_000)
            with sqlite3.connect(old) as initial, sqlite3.connect(copy) as target:
                initial.backup(target)
                expected = dict(initial.execute("SELECT stage,COUNT(*) FROM prospects GROUP BY stage"))
            desk = make_test_desk(copy)
            before = time.perf_counter()
            rows = graph(desk)
            graph_ms = (time.perf_counter()-before)*1000
            self.assertEqual(len(rows),12_000)
            self.assertEqual(len({row[0] for row in rows}),12_000)
            self.assertEqual(Counter(row[1] for row in rows),expected)
            self.assertEqual({row["id"]:row["total"] for row in snapshot(desk)["stages"]},{**expected, "bad_email": 0})
            self.assertEqual(desk.prospect_graph({"q":"sample12000@example.test"})["ids"],[12_000])
            self.assertEqual(sum(1 for row in rows if 2 in row[7]),snapshot(desk,list_id=2)["matched"])
            record = desk.prospect(12_000)
            before_stage = record["stage"]
            self.assertIn("callback",record["activity"][0]["note"])
            self.assertTrue(record["channels"][0]["suppressed"])
            self.assertTrue(record["channels"][0]["opted_in"])
            self.assertEqual(record["last_call"]["value"],"connected")
            changed = desk.prospect_stage({"prospect_id":12_000,"stage":"won"})
            self.assertEqual(changed["stage"],"won")
            reopened = make_test_desk(copy)
            self.assertEqual(reopened.prospect(12_000)["stage"],"won")
            expected[before_stage] -= 1
            expected["won"] += 1
            self.assertEqual(Counter(row[1] for row in graph(reopened)),expected)
            self.assertEqual({row["id"]:row["total"] for row in snapshot(reopened)["stages"]},{**expected, "bad_email": 0})
            with sqlite3.connect(old) as initial:
                self.assertEqual(initial.execute("SELECT stage FROM prospects WHERE id=12000").fetchone()[0],before_stage)
            print(f"12,000 SQLite graph rows in {graph_ms:.1f} ms. Seven stages: {expected}.")

    def test_larger_graph_reaches_every_record(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "large.sqlite3"
            old_database(path,40_000)
            desk = make_test_desk(path)
            start = time.perf_counter()
            rows = graph(desk)
            self.assertEqual((len(rows),rows[0][0],rows[-1][0]),(40_000,1,40_000))
            print(f"40,000 SQLite graph rows in {(time.perf_counter()-start)*1000:.1f} ms.")

    def test_search_enrich_save_rerun_and_cancel(self):
        with TemporaryDirectory() as temp:
            desk = make_test_desk(Path(temp) / "workflow.sqlite3")
            finder = LeadFinder(desk)
            run_id = finder.start(source_query())["id"]
            self.assertTrue(finder.step())
            self.assertEqual(len(finder.report(run_id)["results"]),4)
            finder.cancel({"run_id":run_id})
            self.assertFalse(finder.step())
            self.assertEqual(finder.report(run_id)["status"],"cancelled")
            LeadFinder(desk).recover()
            finder.resume({"run_id":run_id})
            drain(finder)
            report = finder.report(run_id)
            self.assertEqual((len(report["results"]),report["status"]),(8,"complete"))
            selected = [x["id"] for x in report["results"][:3]] + [report["results"][-1]["id"]]
            finder.enrich({"run_id":run_id,"ids":selected})
            drain(finder)
            report = finder.report(run_id)
            self.assertEqual([x["email_status"] for x in report["results"][:3]],["verified","catch_all","invalid"])
            self.assertFalse(report["results"][-1]["email"])
            saved = finder.save({"run_id":run_id,"ids":selected,"list_id":0,"list_name":"Dallas Trades"})
            self.assertEqual(saved["created"],4)
            self.assertEqual(snapshot(desk,list_id=saved["list_id"])["total"],4)
            self.assertTrue(any(row[4] == "Limestone Workshop" for row in graph(desk)))
            duplicate = finder.save({"run_id":run_id,"ids":selected,"list_id":saved["list_id"]})
            self.assertEqual((duplicate["created"],duplicate["existing"]),(0,4))
            with desk.db(True) as db:
                prospect = db.execute("SELECT prospect_id FROM prospect_business_keys WHERE identity='sample:1'").fetchone()[0]
                db.execute("UPDATE prospects SET stage='qualified' WHERE id=?", (prospect,))
                db.execute("UPDATE contacts SET opted_in=1,suppressed=1")
            repeated = finder.start(source_query())["id"]
            drain(finder)
            repeated_items = finder.report(repeated)["results"]
            self.assertEqual(sum(x["known"] for x in repeated_items),4)
            finder.save({"run_id":repeated,"ids":[repeated_items[0]["id"]],"list_id":saved["list_id"]})
            self.assertEqual(desk.prospect(prospect)["stage"],"qualified")
            with desk.db() as db:
                self.assertEqual(db.execute("SELECT MIN(opted_in),MIN(suppressed) FROM contacts").fetchone()[:],(1,1))
                self.assertEqual(db.execute("SELECT COUNT(*) FROM messages").fetchone()[0],0)
            self.assertIn("email_status",finder.export(run_id))

    def test_timeout_coverage_and_missing_key(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            finder = LeadFinder(make_test_desk(root/"demo.sqlite3"))
            cover = finder.start(source_query(location="No coverage"))["id"]
            timeout = finder.start(source_query(location="Timeout test"))["id"]
            drain(finder)
            self.assertTrue(finder.report(cover)["partial"])
            self.assertFalse(finder.report(cover)["results"])
            self.assertEqual(finder.report(timeout)["status"],"failed")
            self.assertIn("timed out",finder.report(timeout)["detail"])
            finder.resume({"run_id":timeout})
            self.assertEqual(finder.report(timeout)["status"],"queued")
            live = LeadFinder(make_test_desk(root/"live.sqlite3",True))
            self.assertFalse(live.configuration()["hunter"])
            self.assertFalse(live.configuration()["local"])
            with self.assertRaisesRegex(Invalid,"HUNTER_API_KEY"):
                live.start(source_query(source="hunter"))

    def test_local_catalog_radius_and_export_attribution(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            data = root / "fixture.jsonl"
            geojson = []
            for i,lon in enumerate((-96.8,-96.81,-97.41),1):
                geojson.append({"type":"Feature","id":f"sample-{i}","geometry":{"type":"Point","coordinates":[lon,32.8]},
                    "properties":{"names":{"primary":f"Sample Roofing {i}"},"taxonomy":{"primary":"roofing"},
                    "addresses":[{"locality":"Dallas" if i<3 else "Fort Worth","region":"US-TX","freeform":f"{i} Sample Street"}],
                    "websites":[f"https://roofing-{i}.example"],"sources":[{"dataset":"Fixture dataset","license":"CDLA-Permissive-2.0"}]}})
            data.write_text("\n".join(map(json.dumps,geojson)))
            catalog = root/"catalog.sqlite3"
            self.assertEqual(build_catalog(data,catalog,"Dallas–Fort Worth, TX",(-98,32,-96,34)),3)
            finder = LeadFinder(make_test_desk(root/"live.sqlite3",True),LeadSources(live=True,catalog=str(catalog)))
            run_id = finder.start(source_query(location="Dallas, Texas",radius=4))["id"]
            drain(finder)
            report = finder.report(run_id)
            self.assertEqual(len(report["results"]),2)
            self.assertIn("4 mi",report["detail"])
            exported = finder.export(run_id)
            self.assertIn("Fixture dataset",exported)
            self.assertIn("CDLA-Permissive-2.0",exported)
            self.assertIn("Business location",exported)

    def test_paid_enrichment_requires_an_estimate_and_recovers_safely(self):
        class PaidFixture(LeadSources):
            def available(self):
                return {**super().available(),"hunter":True}

            def published_email(self,business):
                return {}

            def domain_email(self,business,department):
                return {"email":"sales@example.test","email_status":"unverified","email_source":"Fixture","email_source_url":""}

            def verify_email(self,email,published):
                return "catch_all"

        with TemporaryDirectory() as temp:
            finder = LeadFinder(make_test_desk(Path(temp)/"workflow.sqlite3"),PaidFixture(live=False))
            run_id = finder.start(source_query())["id"]
            drain(finder)
            result_id = finder.report(run_id)["results"][0]["id"]
            payload = {"run_id":run_id,"ids":[result_id],"use_hunter":True,"verify":True}
            self.assertEqual(finder.enrich(payload,quote_only=True),{"searches":1,"verifications":1})
            with self.assertRaisesRegex(Invalid,"Review"):
                finder.enrich(payload)
            payload.update(confirm_credits=True,max_searches=1,max_verifications=1)
            finder.enrich(payload)
            finder.step()
            with finder.desk.db(True) as db:
                db.execute("UPDATE lead_enrichments SET status='running' WHERE result_id=?", (result_id,))
            finder.recover()
            self.assertEqual(finder.report(run_id)["results"][0]["enrichment"],"review")
            self.assertFalse(finder.step())
            finder.enrich(payload)
            drain(finder)
            self.assertEqual(finder.report(run_id)["results"][0]["email_status"],"catch_all")


if __name__ == "__main__":
    unittest.main()
