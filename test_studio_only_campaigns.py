"""Campaign Studio is the only campaign builder in the UI: the markup and scripts the page loads are consistent."""

import re
import unittest
from pathlib import Path

import app

STATIC = Path(__file__).parent / "static"
INDEX = (STATIC / "index.html").read_text()


class StudioOnlyUiTest(unittest.TestCase):
    def test_every_page_script_and_style_is_served_and_exists(self):
        for path in re.findall(r'<(?:script|link)[^>]*(?:src|href)="(/[^"]+\.(?:js|css))"', INDEX):
            self.assertIn(path, app.STATIC, path)
            self.assertTrue((STATIC / app.STATIC[path][0]).is_file(), path)

    def test_sequence_builder_and_bulk_popup_are_gone(self):
        for needle in ('data-view="planner"', "campaign-planner-form", 'id="bulk-email"', "bulk-email-open",
                       'href="#planner"', "bulk-campaigns.js", 'id="campaign-review"', 'id="campaign-test-dialog"'):
            self.assertNotIn(needle, INDEX)
        self.assertNotIn("/bulk-campaigns.js", app.STATIC)
        self.assertFalse((STATIC / "bulk-campaigns.js").exists())
        desk = (STATIC / "desk.js").read_text()
        self.assertNotIn('"planner",', desk)                                   # no page / command-palette entry
        self.assertIn('location.replace("#campaigns/assistant")', desk)        # old links redirect to Studio
        self.assertNotIn("planner", (STATIC / "segments.js").read_text().lower())

    def test_ids_are_unique(self):
        ids = re.findall(r'\sid="([^"]+)"', INDEX)
        self.assertEqual(sorted({i for i in ids if ids.count(i) > 1}), [])

    def test_studio_launch_has_tracking_checkboxes_on_by_default(self):
        form = re.search(r'<form id="assistant-timing-form".*?</form>', INDEX, re.S).group(0)
        for name in ("track_opens", "track_clicks"):
            self.assertRegex(form, rf'<input type="checkbox" name="{name}" checked>')

    def test_studio_has_results_view_and_campaigns_buttons_open_studio(self):
        for needle in ('id="assistant-results"', 'id="assistant-results-rows"', 'data-studio-view="results"',
                       'id="assistant-report-engagement"'):
            self.assertIn(needle, INDEX)
        home = re.search(r'<div id="campaign-home">.*?<div id="campaign-summary"', INDEX, re.S).group(0)
        self.assertIn('class="button primary" href="#campaigns/assistant"', home)
        self.assertNotRegex(INDEX, r"email or SMS sequence")

    def test_engagement_report_is_shared_not_duplicated(self):
        self.assertIn("window.CampaignEngagement", (STATIC / "campaigns.js").read_text())
        results = (STATIC / "campaign-results.js").read_text()
        self.assertIn("CampaignEngagement", results)
        self.assertNotIn("function mountEngagement", results)


if __name__ == "__main__":
    unittest.main()
