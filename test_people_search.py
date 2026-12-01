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
