import unittest

from people_search.filters import (FIELDS, count_active_filters, decode_state, encode_state,
                                   from_search_filters, search_title, to_search_filters)


class FilterTests(unittest.TestCase):
    def test_round_trips_every_filter(self):
        filters = {
            "title": {"include": ["Director"], "exclude": ["Assistant"], "includeMode": "EXACT",
                      "excludeMode": "CONTAINS"},
            "level": ["Director"], "department": ["Marketing"],
            "locations": {"include": [{"place_id": "test", "label": "Texas"}],
                          "exclude": [{"city": "Dallas"}]}, "location_mode": "company",
            "industry": {"include": ["Software & Internet"]}, "subIndustry": {"exclude": ["Internet"]},
            "businessType": {"include": ["software_saas"]}, "customerType": {"exclude": ["b2c"]},
            "keyword_filter": {"include": ["growth"], "exclude": ["agency"], "include_mode": "ALL"},
            "employeeCount": ["25 - 100", {"op": "between", "min": 50, "max": 200}],
            "revenue": ["$0 - 1M"], "look_alike": "company.example",
            "domains": ["company.example"], "website_visitors": True,
            "jobListing": {"include": ["Writer"], "exclude": ["Engineer"]},
            "name": ["Avery"], "company_name": {"include": ["Cedar"]},
            "technologies": ["React"], "signals": [{"key": "job_change", "period_days": 30, "keywords": []}],
            "news": ["hires"], "funding_type": ["seed"],
        }
        self.assertEqual(set(filters), {f[1] for f in FIELDS} | {"location_mode"})
        state = from_search_filters(filters)
        self.assertEqual(to_search_filters(state), filters)
        self.assertEqual(decode_state(encode_state(state)), state)
        self.assertEqual(count_active_filters(state), 18)
        self.assertEqual(search_title(state), "growth · Director")

    def test_unknown_options_and_empty(self):
        self.assertEqual(to_search_filters({"title": {}, "skipOwnedLeads": True}), {})
        self.assertEqual(decode_state(encode_state({})), {})
        for state in ({"revenue": {"unknown": True}}, {"signals": ["unknown"]},
                      {"location": {"include": [{"label": "fake"}], "mode": "moon"}},
                      {"businessType": {"exclude": ["unknown"]}}):
            with self.subTest(state=state), self.assertRaises(ValueError):
                to_search_filters(state)


class PreviewTests(unittest.TestCase):
    def test_preview_route_redacts_contacts_caches_and_caps(self):
        from unittest.mock import Mock
        from people_search.service import PeopleSearch
        from people_search.providers import InstantlyProvider

        transport = Mock(return_value={"number_of_leads": 1_000_000, "number_of_redacted_results": 1,
            "leads": [{"fullName": "Hidden name", "email": "private@example.com",
                       "phone": "555", "identityHidden": True}] +
                     [{"fullName": f"Person {i}"} for i in range(55)]})
        app = PeopleSearch(None, InstantlyProvider("stub-key", transport))
        result = app.route("POST", "/api/leadfinder/preview", {}, {"state": {"title": {"include": {"VP": True}}}})
        self.assertEqual(result["label"], "Over 1,000,000")
        self.assertEqual(len(result["leads"]), 50)
        self.assertEqual(result["leads"][0]["fullName"], "")
        self.assertNotIn("private@", str(result))
        self.assertNotIn("phone", result["leads"][0])
        app.preview(result)
        transport.assert_called_once_with(
            "https://api.instantly.ai/api/v2/supersearch-enrichment/preview-leads-from-supersearch",
            {"Authorization": "Bearer stub-key"}, {"search_filters": {"title": {"include": ["VP"]}},
                                                  "skip_owned_leads": False, "show_one_lead_per_company": False})

    def test_mock_and_places(self):
        from people_search.providers import MockProvider
        from people_search.assist import PlacesResolver
        from people_search.service import PeopleSearch

        app = PeopleSearch(None, MockProvider(), PlacesResolver())
        places = app.route("GET", "/api/leadfinder/places", {"q": ["texas"]})
        self.assertIn("Texas", places["places"][0]["state"])
        state = {"industry": {"include": {"Software & Internet": True}},
                 "location": {"include": {"Texas": places["places"][0]}}}
        result = app.preview({"state": state})
        self.assertEqual(result["total"], 50)
        self.assertTrue(all(row["jobTitle"] == "Marketing Director" for row in result["leads"]))

    def test_provider_respects_retry_after(self):
        from unittest.mock import Mock
        from people_search.providers import InstantlyProvider, ProviderError

        transport = Mock(side_effect=ProviderError(429, "Wait.", 20))
        provider = InstantlyProvider("stub", transport)
        for _ in range(2):
            with self.assertRaises(ProviderError) as error:
                provider.count({}, {})
            self.assertEqual(error.exception.status, 429)
            self.assertGreater(error.exception.retry_after, 0)
        transport.assert_called_once()


class EstimateTests(unittest.TestCase):
    def test_every_count_and_core_option(self):
        from itertools import product
        from people_search.service import PeopleSearch
        from people_search.providers import MockProvider

        service = PeopleSearch(None, MockProvider())
        for count, email, profile in product((1, 25, 50, 100, 250, 500, 1_000_000), (False, True), (False, True)):
            quote = service.route("POST", "/api/leadfinder/estimate", {},
                                  {"count": count, "email": email, "profile": profile})
            self.assertEqual(quote["estimate"], count * (email * 1.5 + profile * .5))
            self.assertEqual(quote["maximum"], count * (email * 2 + profile * .5))
        with self.assertRaises(ValueError):
            service.route("POST", "/api/leadfinder/estimate", {}, {"count": 0})


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from desk import Desk, Settings
        from people_search.providers import MockProvider
        from people_search.service import PeopleSearch

        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.desk = Desk(Settings({"APP_DB": str(Path(temp.name) / "workspace.db")}), None)
        self.service = PeopleSearch(self.desk, MockProvider())


class CreditTests(WorkspaceTest):
    def test_parallel_reservations_cannot_overdraw(self):
        from concurrent.futures import ThreadPoolExecutor
        from people_search.providers import ProviderError
        from people_search.imports import settle

        def convert(index):
            try:
                return self.service.jobs.enqueue({"key": f"concurrent-test-{index}", "count": 250})
            except ProviderError as error:
                self.assertEqual(error.status, 402)
                return None

        with ThreadPoolExecutor(max_workers=8) as pool:
            jobs = [job for job in pool.map(convert, range(8)) if job]
        self.assertEqual(len(jobs), 1)
        self.assertEqual(self.service.jobs.balance()["balance"], 375)
        with self.desk.db(True) as db:
            job = db.execute("SELECT * FROM lead_import_jobs WHERE id=?", (jobs[0]["id"],)).fetchone()
            settle(db, job, 100)
            self.assertEqual([row[0] for row in db.execute("SELECT kind FROM credit_ledger ORDER BY id")],
                             ["reserve", "charge", "release"])
        self.assertEqual(self.service.jobs.balance()["balance"], 975)
        self.assertEqual(self.service.jobs.top_up({"amount": 30})["balance"], 1005)


class ImportTests(WorkspaceTest):
    def test_25_preview_rows_import_dedupe_and_charge(self):
        data = {"key": "import-idempotency-key", "count": 25, "name": "Fixture contacts", "destination": "campaign"}
        job = self.service.route("POST", "/api/leadfinder/convert", {}, data)
        self.assertEqual(job["reserved"], 62.5)
        while self.service.jobs.step():
            pass
        report = self.service.jobs.report(job["id"])
        self.assertEqual((report["status"], report["checked"], report["saved"]), ("complete", 25, 22))
        with self.desk.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM prospect_lists").fetchone()[0], 22)
            self.assertEqual(db.execute("SELECT sum(opted_in) FROM contacts").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM campaign_drafts").fetchone()[0], 1)
            outcomes = [__import__("json").loads(row[0]) for row in db.execute(
                "SELECT provider_results FROM leadfinder_owned")]
        self.assertEqual(report["charged"], sum(1.5 if outcome[-1]["provider"] == "instantly" else 2.5
                                                for outcome in outcomes))
        self.assertEqual(self.service.jobs.balance()["balance"], 1000 - report["charged"])
        self.assertEqual(self.service.jobs.enqueue(data)["id"], job["id"])
        self.assertFalse(self.service.jobs.step())
        self.assertEqual(sum(row["isOwned"] for row in self.service.preview({})["leads"]), 22)
        skipped = self.service.preview({"state": {"skipOwnedLeads": True}})
        self.assertEqual(skipped["total"], 228)
        self.assertTrue(all(not row["isOwned"] for row in skipped["leads"]))

    def test_live_adapter_uses_stubbed_background_and_list_endpoints(self):
        from unittest.mock import Mock
        from people_search.providers import InstantlyProvider

        transport = Mock(side_effect=[
            {"resource_id": "list-ref", "background_job_id": "job-ref"},
            {"status": "in-progress", "progress": 75},
            {"status": "success", "progress": 100},
            {"items": [{"id": "lead", "first_name": "Avery", "email": "avery@fixture.example",
                        "payload": {"title": "Director"}}], "next_starting_after": "next-page"},
        ])
        provider = InstantlyProvider("stub", transport)
        request = {"count": 2, "selected": [], "filters": {}, "options": {}, "name": "Search",
                   "remote_name": "Search (job)", "email": True, "profile": False, "flow": ["instantly"]}
        job = provider.start_import(request)
        self.assertEqual(provider.get_import_status(job, request)["progress"], 75)
        status = provider.get_import_status(job, request)
        self.assertEqual(status["rows"][0]["email"], "avery@fixture.example")
        self.assertEqual(status["cursor"], "next-page")
        self.assertTrue(transport.call_args_list[0].args[0].endswith("/enrich-leads-from-supersearch"))
        self.assertEqual(transport.call_args_list[0].args[2]["custom_flow"], ["instantly"])
        self.assertEqual(transport.call_args_list[3].args[2], {"list_id": "list-ref", "limit": 2})


class SearchLibraryTests(WorkspaceTest):
    def test_saved_and_recent_searches(self):
        base = "/api/leadfinder"
        state = {"department": {"Marketing": True}}
        saved_path = base + "/saved-searches"
        self.service.route("POST", base + "/preview", {}, {"state": state})
        self.assertEqual(self.service.route("GET", base + "/recent-searches", {})["searches"][0]["state"], state)
        saved = self.service.route("POST", saved_path, {}, {"name": "Marketing", "state": state})
        url = saved_path + "/" + str(saved["id"])
        self.assertEqual(self.service.route("GET", url, {}), saved)
        self.assertEqual(self.service.route("PATCH", url, {}, {"name": "Demand generation"})["state"], state)
        self.assertEqual(self.service.route("DELETE", url, {}), {"deleted": True})
        self.assertEqual(self.service.route("GET", saved_path, {}), {"searches": []})

    def test_twenty_mock_audiences(self):
        cases = [
            ("Marketing directors", "title", {"include": {"Marketing Director": True}}),
            ("Practice owners", "level", {"Owner": True}),
            ("Engineering VPs", "department", {"Engineering": True}),
            ("Managing partners", "title", {"include": {"Managing Partner": True}}),
            ("Founders", "department", {"Sales": True}),
            ("SaaS teams", "industry", {"include": {"Software & Internet": True}}),
            ("Dental clinics", "industry", {"include": {"Healthcare, Pharmaceuticals, & Biotech": True}}),
            ("Legal firms", "industry", {"include": {"Business Services": True}}),
            ("Creative agencies", "industry", {"include": {"Business Services": True}}),
            ("Selling to B2B and B2C", "customerType", {"include": {"b2b": True, "b2c": True}}),
            ("50 to 200 employees", "employees", {"include": {}, "customRanges": [{"op":"between","min":50,"max":200}]}),
            ("Under 75 employees", "employees", {"include": {}, "customRanges": [{"op":"lte","max":75}]}),
            ("At least 100 employees", "employees", {"include": {}, "customRanges": [{"op":"gte","min":100}]}),
            ("Boston", "location", {"include": {"Boston, Massachusetts, United States": {
                "city":"Boston","state":"Massachusetts","label":"Boston, Massachusetts, United States"}}, "mode": "contact"}),
            ("Headquartered in Toronto", "location", {"include": {"Toronto, Ontario, Canada": {
                "city":"Toronto","state":"Ontario","label":"Toronto, Ontario, Canada"}}, "mode": "company"}),
            ("Exclude Seattle", "location", {"exclude": {"Seattle, Washington, United States": {
                "city":"Seattle","state":"Washington","label":"Seattle, Washington, United States"}}, "mode": "contact"}),
            ("Equipment leasing", "keywords", {"include": {"Equipment leasing": True}}),
            ("vp of engineering in Toronto", "title", {"include": {"VP of Engineering": True}}),
            ("I need Dallas practice owners", "department", {"Operations": True}),
            ("Marketing directors at software companies in Texas with 50 to 200 employees", "level", {"Director": True}),
        ]
        self.assertEqual(len(cases), 20)
        for sentence, key, value in cases:
            with self.subTest(sentence=sentence):
                result = self.service.route("POST", "/api/leadfinder/ai-filters", {}, {"sentence": sentence})
                self.assertEqual(result["state"][key], value)
                self.assertEqual(from_search_filters(to_search_filters(result["state"])), result["state"])

    def test_ai_transport_has_strict_enums_and_validates_response(self):
        import json
        from unittest.mock import Mock
        from people_search.assist import AiFilterGenerator, PlacesResolver

        payload = {"filters": {"department": ["Marketing"]}, "include_locations": ["Austin"],
                   "exclude_locations": [], "location_mode": "contact"}
        transport = Mock(return_value={"choices": [{"message": {"content": json.dumps(payload)}}]})
        ai = AiFilterGenerator(PlacesResolver(), "stub", transport=transport)
        self.assertEqual(ai.generate("Marketing in Austin")["department"], {"Marketing": True})
        response_format = transport.call_args.args[2]["response_format"]["json_schema"]
        schema = response_format["schema"]["properties"]["filters"]["properties"]
        self.assertTrue(response_format["strict"])
        self.assertIn("Marketing", schema["department"]["anyOf"][0]["items"]["enum"])
        payload["filters"]["department"] = ["Invented"]
        transport.return_value["choices"][0]["message"]["content"] = json.dumps(payload)
        with self.assertRaises(ValueError):
            ai.generate("Bad option")


class EnrichmentTests(WorkspaceTest):
    def setUp(self):
        super().setUp()
        job = self.service.jobs.enqueue({"key": "enrichment-fixture-import", "count": 5, "name": "Enrichment fixtures",
                                         "email": False, "profile": False})
        while self.service.jobs.step():
            pass
        self.list_id = self.service.jobs.report(job["id"])["list_id"]

    def test_all_actions_and_ai_columns_price_five_rows(self):
        choices = {"email_verification": 1.25, "joblisting": 5, "technologies": 2.5, "news": 2.5,
                   "funding": 2.5, "signals": 5, "custom_flow": 9, "fully_enriched_profile": 2.5}
        for kind, expected in choices.items():
            with self.subTest(kind=kind):
                run = self.service.enrichment.run({"list_id": self.list_id, "kind": kind, "limit": 5})
                self.assertEqual(run["processed"], 5)
                self.assertEqual(run["charged"], expected)
        for template in ("opening", "email", "research", "cleanup", "custom"):
            request = {"list_id": self.list_id, "kind": "ai", "limit": 5,
                       "ai": {"template": template} if template != "custom" else
                             {"template": "custom", "name": "Custom greeting", "prompt": "Hello {{first_name}}"}}
            run = self.service.enrichment.run(request)
            self.assertEqual(run["processed"], 5)
            self.assertEqual(run["charged"], 5 if template == "research" else 2.5)
            self.assertEqual(self.service.enrichment.run(request)["charged"], 0)
        history = self.service.enrichment.history(self.list_id)
        self.assertEqual(len(history["rows"][0]["columns"]), 13)
        with self.desk.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone()[0], 0)

    def test_auto_update_and_waterfall_order(self):
        path = "/api/leadfinder/waterfall"
        steps = [{"id": "findymail", "enabled": True}, {"id": "instantly", "enabled": False}]
        self.assertEqual(self.service.route("PUT", path, {}, {"steps": steps})["steps"], steps)
        self.assertEqual(self.service.route("GET", path, {})["steps"], steps)
        run = self.service.enrichment.run({"list_id": self.list_id, "kind": "custom_flow", "auto_update": True})
        with self.desk.db(True) as db:
            new_id = db.execute("INSERT INTO prospects(name,created) VALUES('Fixture new',1)").lastrowid
            db.execute("INSERT INTO prospect_lists(prospect_id,list_id) VALUES(?,?)", (new_id, self.list_id))
        self.assertTrue(self.service.enrichment.step())
        self.assertFalse(self.service.enrichment.step())
        history = self.service.enrichment.history(self.list_id)
        self.assertEqual(history["runs"][0]["processed"], 6)
        self.assertTrue(all(hit["provider"] == "findymail" for row in history["rows"]
                            for column in row["columns"] for hit in column["trail"]))
        self.service.enrichment.stop({"id": run["id"]})
        self.assertFalse(self.service.enrichment.history(self.list_id)["runs"][0]["auto_update"])
