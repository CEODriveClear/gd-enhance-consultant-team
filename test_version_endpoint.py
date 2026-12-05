"""/version lets open pages notice a deploy and offer a refresh (static/update-notice.js)."""
import tempfile
import unittest
from pathlib import Path

import app as crm_app
from desk import Desk, Settings
from providers import Providers
from test_studio_http import _FakeServer, dispatch


class VersionEndpointTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = Settings({"APP_MODE": "demo", "APP_DB": str(Path(tmp.name) / "v.sqlite3")})
        self.server = _FakeServer(Desk(settings, Providers(settings)), None)

    def test_version_is_public_uncached_and_matches_the_files(self):
        status, headers, body = dispatch(self.server, "GET", "/version")
        self.assertEqual(status, 200)
        self.assertIn("no-store", headers["cache-control"])
        self.assertEqual(crm_app.json.loads(body)["version"], crm_app.APP_VERSION)
        self.assertEqual(crm_app.frontend_version(), crm_app.APP_VERSION)
        self.assertRegex(crm_app.APP_VERSION, r"^[0-9a-f]{16}$")

    def test_version_changes_when_a_served_file_changes(self):
        original = crm_app.STATIC
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "static"
            target.mkdir()
            (target / "a.js").write_text("one")
            old_root = crm_app.ROOT
            crm_app.ROOT = Path(tmp)
            crm_app.STATIC = {"/a.js": ("a.js", "text/javascript")}
            try:
                before = crm_app.frontend_version()
                (target / "a.js").write_text("two")
                self.assertNotEqual(before, crm_app.frontend_version())
            finally:
                crm_app.ROOT = old_root
                crm_app.STATIC = original


if __name__ == "__main__":
    unittest.main()
