"""Goal settings, place names, and the USA/Canada territory aggregate."""

from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from desk import Desk, Invalid, Settings
from geography import city_coordinates, gazetteer, locate_record, mission_window, region_coordinates
from providers import Providers


def make_desk(path):
    settings = Settings({
        "APP_MODE": "demo", "APP_DB": str(path), "PUBLIC_URL": "http://127.0.0.1:8765",
        "ADMIN_PASSWORD": "synthetic-credential-for-tests",
    })
    return Desk(settings, Providers(settings))


def import_places(desk, csv):
    return desk.import_csv({"list_name": "Places", "csv": csv, "confirm_consent": True})


class MissionMapTests(unittest.TestCase):
    def test_place_names_and_abbreviations(self):
        self.assertEqual(locate_record(state="California")["region"], "US-CA")
        self.assertEqual(locate_record(state="CA")["region"], "US-CA")
        self.assertEqual(locate_record(location="Austin, TX")["region"], "US-TX")
        self.assertEqual(locate_record(location="Toronto, Ontario, Canada")["region"], "CA-ON")
        self.assertEqual(locate_record(location="Toronto, ON")["city"], "Toronto")
        self.assertEqual(locate_record(state="QC", country="Canada")["region"], "CA-QC")
        # A two-letter "CA" with country Canada is Canada, not California.
        self.assertEqual(locate_record(state="CA", country="Canada")["region"], "")
        self.assertEqual(locate_record(city="Toronto", country="Canada")["region"], "CA-ON")
        window = mission_window("2026-11-30", 45, __import__("datetime").date(2026, 11, 30))
        self.assertEqual((window["remaining_days"], window["elapsed_days"], window["phase"]), (45, 0, "active"))

    def test_csv_city_state_country_and_territory_filters(self):
        with TemporaryDirectory() as temp:
            desk = make_desk(Path(temp) / "places.sqlite3")
            import_places(desk, "\n".join([
                "first_name,email,city,state,country,niche,email_opt_in",
                "Ava,ava@example.test,Los Angeles,California,United States,med spa,no",
                "Noah,noah@example.test,Toronto,Ontario,Canada,legal,no",
                "Mia,mia@example.test,Austin,TX,USA,med spa,no",
                "Leo,leo@example.test,,, ,remote,no",
            ]))
            report = desk.territory({"list_id": 0, "q": "", "niche": "", "called": "", "stage": ""})
            counts = {row["id"]: row["total"] for row in report["regions"]}
            self.assertEqual(counts["US-CA"], 1)
            self.assertEqual(counts["US-TX"], 1)
            self.assertEqual(counts["CA-ON"], 1)
            self.assertEqual(report["unlocated"], 1)
            self.assertEqual(report["total"], 4)
            self.assertIn("med spa", report["niches"])
            los_angeles = next(city for city in report["cities"] if city["city"] == "Los Angeles")
            self.assertIsNotNone(los_angeles["x"])
            self.assertAlmostEqual(los_angeles["lon"], -118.24, delta=0.2)
            self.assertAlmostEqual(los_angeles["lat"], 34.05, delta=0.2)
            filtered = desk.territory({"list_id": 0, "q": "", "niche": "legal", "called": "", "stage": ""})
            self.assertEqual([row["id"] for row in filtered["regions"]], ["CA-ON"])
            page = desk.territory_prospects({
                "region": "US-CA", "list_id": 0, "q": "", "niche": "", "called": "", "stage": "", "after": 0,
            })
            self.assertEqual(page["name"], "California")
            self.assertEqual([(row["name"], row["city"]) for row in page["records"]], [("Ava", "Los Angeles")])
            self.assertEqual(desk.prospect(page["records"][0]["id"])["region_name"], "California")
            directory = desk.prospect_map({"q": "ava@example.test", "list_id": 0, "after": 0})
            record, = directory["records"]
            self.assertEqual(record["methods"]["email"], {"address": "ava@example.test", "total": 1})
            self.assertEqual((record["city"], record["region_name"]), ("Los Angeles", "California"))

    def test_business_names_and_linked_person_names_agree_across_views(self):
        with TemporaryDirectory() as temp:
            desk = make_desk(Path(temp) / "names.sqlite3")
            import_places(desk, "\n".join([
                "contact_name,email,business_name,city,state,country,email_opt_in",
                "Unknown prospect,office@example.test,Blue Iris Dental,Tulsa,OK,US,no",
                "Dara Chen,dara@example.test,Meridian Health,Tulsa,OK,US,no",
            ]))
            filters = {"region": "US-OK", "list_id": 0, "after": 0, "q": "Tulsa"}
            rows = desk.territory_prospects(filters)["records"]
            self.assertEqual([(row["display_name"], row["display_kind"]) for row in rows],
                             [("Blue Iris Dental", "company"), ("Dara Chen", "person")])
            business, person = rows
            self.assertEqual(business["methods"]["email"]["address"], "office@example.test")
            self.assertEqual(desk.prospect(business["id"])["display_name"], "Blue Iris Dental")
            with desk.db(True) as db:
                db.execute("UPDATE prospects SET name='Unnamed prospect' WHERE id=?", (person["id"],))
                db.execute("UPDATE contacts SET name='Dara Chen' WHERE address='dara@example.test'")
            self.assertEqual(desk.prospect(person["id"])["display_name"], "Dara Chen")
            found = desk.prospect_map({"q": "Dara Chen", "list_id": 0, "after": 0})["records"]
            self.assertEqual([row["display_name"] for row in found], ["Dara Chen"])

    def test_location_text_is_backfilled_and_revenue_is_not_invented(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "goal.sqlite3"
            desk = make_desk(path)
            with desk.db(True) as db:
                prospect = db.execute("INSERT INTO prospects(name,created) VALUES ('Blake',1)").lastrowid
                db.execute(
                    "INSERT INTO prospect_profiles(prospect_id,location) VALUES (?,?)",
                    (prospect, "Ottawa, Ontario"),
                )
            reopened = make_desk(path)
            report = reopened.territory({"list_id": 0, "q": "", "niche": "", "called": "", "stage": ""})
            self.assertEqual(report["regions"][0]["id"], "CA-ON")
            mission = reopened.mission()
            self.assertEqual(mission["target_cents"], 10_000_000)
            self.assertEqual(mission["day_count"], 45)
            self.assertEqual(mission["revenue_cents"], 0)
            self.assertEqual(mission["revenue_source"], "none")
            self.assertEqual(mission["won"], 0)
            saved = reopened.update_mission({
                "target_cents": 5_000_000, "day_count": 30, "revenue_mode": "manual",
                "manual_cents": 125_000, "start_date": mission["start_date"],
            })
            self.assertEqual((saved["revenue_cents"], saved["revenue_source"], saved["target_cents"]),
                             (125_000, "manual", 5_000_000))
            reopened.update_mission({
                "target_cents": 10_000_000, "day_count": 45, "revenue_mode": "auto",
                "start_date": mission["start_date"],
            })
            with reopened.db(True) as db:
                contact = db.execute(
                    """INSERT INTO contacts(channel,address,name,opted_in,consent_source,consent_at)
                       VALUES ('email','pay@example.test','Pay',0,'','')"""
                ).lastrowid
                campaign = db.execute(
                    """INSERT INTO campaigns(request_id,name,channel,subject,body,followup,delay_hours,auto_reply,auto_payment,created)
                       VALUES ('req-pay','Pay','email','Subject','Body','',1,0,0,1)"""
                ).lastrowid
                db.execute("INSERT INTO links(token,contact_id,campaign_id,kind) VALUES ('tokpay',?,?,'payment')",
                           (contact, campaign))
                db.execute("INSERT INTO payments(session_id,token,amount,currency,created) VALUES ('sess','tokpay',250000,'usd',1)")
                db.execute("INSERT INTO payments(session_id,token,amount,currency,created) VALUES ('yen','tokpay',5000,'jpy',1)")
                db.execute("UPDATE prospects SET stage='won' WHERE id=?", (prospect,))
            counted = reopened.mission()
            self.assertEqual(counted["revenue_cents"], 250_000)
            self.assertEqual(counted["revenue_source"], "payments")
            self.assertEqual(counted["other_payment_count"], 1)
            self.assertEqual(counted["won"], 1)
            self.assertEqual(counted["revenue_cents"], 250_000)
            with self.assertRaises(Invalid):
                reopened.update_mission({
                    "target_cents": 0, "day_count": 45, "revenue_mode": "auto", "start_date": mission["start_date"],
                })

    def test_startup_on_pre_region_database_keeps_rows(self):
        # The production database was created before city/region/country existed.
        # schema.sql must not index those columns until migrate() adds them.
        current = (Path(__file__).resolve().parent / "schema.sql").read_text()
        start = current.index("CREATE TABLE IF NOT EXISTS prospect_profiles")
        end = current.index("CREATE TABLE IF NOT EXISTS prospect_lists")
        legacy = current[:start] + """CREATE TABLE IF NOT EXISTS prospect_profiles (
    prospect_id INTEGER PRIMARY KEY REFERENCES prospects(id),
    niche TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT ''
);
""" + current[end:current.index("CREATE TABLE IF NOT EXISTS mission_goal")]
        with TemporaryDirectory() as temp:
            path = Path(temp) / "legacy.sqlite3"
            with sqlite3.connect(path) as db:
                db.executescript(legacy)
                db.execute("INSERT INTO prospects(id,name,company,created) VALUES (7,'Ada','Ada Co',1)")
                db.execute("INSERT INTO prospect_profiles(prospect_id,niche,location) VALUES (7,'roofing','Austin, Texas')")
                db.commit()
            desk = make_desk(path)
            with desk.db() as db:
                columns = {row["name"] for row in db.execute("PRAGMA table_info(prospect_profiles)")}
                indexes = {row["name"] for row in db.execute("PRAGMA index_list(prospect_profiles)")}
                saved = db.execute("SELECT name FROM prospects WHERE id=7").fetchone()["name"]
                profile = db.execute("SELECT niche,location,region FROM prospect_profiles WHERE prospect_id=7").fetchone()
            self.assertEqual(saved, "Ada")
            self.assertEqual((profile["niche"], profile["location"], profile["region"]), ("roofing", "Austin, Texas", "US-TX"))
            self.assertTrue({"city", "region", "country"} <= columns)
            self.assertIn("prospect_profiles_region", indexes)
            self.assertEqual(desk.mission()["target_cents"], 10_000_000)
            fresh = make_desk(Path(temp) / "fresh.sqlite3")
            with fresh.db() as db:
                fresh_columns = {row["name"] for row in db.execute("PRAGMA table_info(prospect_profiles)")}
                fresh_indexes = {row["name"] for row in db.execute("PRAGMA index_list(prospect_profiles)")}
                count = db.execute("SELECT COUNT(*) FROM prospects").fetchone()[0]
            self.assertTrue({"city", "region", "country"} <= fresh_columns)
            self.assertIn("prospect_profiles_region", fresh_indexes)
            self.assertEqual(count, 0)
            self.assertEqual(fresh.mission()["revenue_source"], "none")

    def test_plots_beyond_500_cities_and_falls_back_to_region_and_country_centers(self):
        with TemporaryDirectory() as temp:
            desk = make_desk(Path(temp) / "many-cities.sqlite3")
            # Pull 620 real US cities across multiple states so we exceed the old 500-city cap.
            sample_cities = []
            for region, entries in sorted(gazetteer().by_region.items()):
                if not region.startswith("US-"):
                    continue
                state = region.split("-", 1)[1]
                for city_key in sorted(entries):
                    sample_cities.append((city_key.title(), state))
                    if len(sample_cities) >= 620:
                        break
                if len(sample_cities) >= 620:
                    break
            rows = ["first_name,email,city,state,country,email_opt_in"]
            for i, (city, state) in enumerate(sample_cities):
                rows.append(f"Lead {i},lead{i}@example.test,{city},{state},US,no")
            # Variants that should normalize and merge into existing cities:
            rows.extend([
                "Ft,ft@example.test,Ft. Worth,TX,US,no",
                "Fort,fort@example.test,FORT WORTH,TX,US,no",
                "Fort2,fort2@example.test,Fort Worth,TX,US,no",
                "Scar,scar@example.test,Scarborough,ON,Canada,no",
                "Port,port@example.test,Port St. Lucie,FL,US,no",
                # State known, blank city or unknown town -> plotted via state centroid
                "StateOnly,stateonly@example.test,,Texas,US,no",
                "UnknownTown,unknowntown@example.test,NotARealHamletXYZ,Texas,US,no",
                # Country known, no state -> plotted via country centroid
                "CountryOnly,countryonly@example.test,,,United States,no",
                # Truly no location at all -> unplotted
                "Blank,blank@example.test,,,,no",
            ])
            import_places(desk, "\n".join(rows))

            report = desk.territory({"list_id": 0, "q": "", "niche": "", "called": "", "stage": ""})
            expected_total = len(sample_cities) + 9
            self.assertEqual(report["total"], expected_total)
            # All located + country-only prospects (everything except the 1 blank row) must be plotted.
            self.assertEqual(report["plotted"], expected_total - 1)
            self.assertEqual(
                sum(c["total"] for c in report["cities"] if c["lon"] is not None and c["lat"] is not None),
                expected_total - 1,
            )
            city_entries = [c for c in report["cities"] if c.get("scope") not in ("region", "country")]
            self.assertGreater(len(city_entries), 500)
            fort_worth = [c for c in city_entries if c["region"] == "US-TX" and c["city"] == "Fort Worth"]
            self.assertEqual(len(fort_worth), 1)
            self.assertGreaterEqual(fort_worth[0]["total"], 3)
            self.assertIsNotNone(city_coordinates("CA-ON", "Scarborough"))
            self.assertIsNotNone(city_coordinates("US-FL", "Port St. Lucie"))
            tx_fallback = next(c for c in report["cities"] if c.get("scope") == "region" and c["region"] == "US-TX")
            self.assertEqual(tx_fallback["total"], 2)
            self.assertEqual((tx_fallback["lon"], tx_fallback["lat"]), region_coordinates("US-TX"))
            us_fallback = next(c for c in report["cities"] if c.get("scope") == "country" and c.get("country") == "US")
            self.assertEqual(us_fallback["total"], 1)

            # Verify rollup (ready=1) and non-rollup (ready=0) produce identical territory output.
            with desk.db(True) as db:
                db.execute("UPDATE scale_checkpoint SET ready=0")
            try:
                raw_report = desk.territory({"list_id": 0, "q": "", "niche": "", "called": "", "stage": ""})
            finally:
                with desk.db(True) as db:
                    db.execute("UPDATE scale_checkpoint SET ready=1")
            self.assertEqual(raw_report, report)


if __name__ == "__main__":
    unittest.main()
