"""Calls are logged on the prospect that was dialed, even when several records share a phone number."""

import tempfile
import unittest
from pathlib import Path

from desk import Desk, Invalid, Settings, field, number
from providers import Providers


class CallAttributionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        settings = Settings({"APP_DB": str(Path(self.tmp.name) / "demo.sqlite3")})
        self.desk = Desk(settings, Providers(settings))
        self.first = self.desk.create_prospect({"name": "Avery First", "email": "avery@first.example", "phone": "918-555-0100"})["id"]
        self.second = self.desk.create_prospect({"name": "Blair Second", "email": "blair@second.example", "phone": "918-555-0100"})["id"]

    def tearDown(self):
        self.tmp.cleanup()

    def calls_on(self, prospect_id):
        with self.desk.db() as db:
            return db.execute(
                "SELECT value FROM prospect_events WHERE prospect_id=? AND kind='call'", (prospect_id,)
            ).fetchall()

    def start(self, **extra):
        return self.desk.voice.start_call({"to_number": "+19185550100", **extra}, field, number, Invalid)["call"]

    def finish(self, call_id, **extra):
        return self.desk.voice.update_call({"call_id": call_id, "outcome": "connected", **extra}, field, number, Invalid)

    def test_shared_number_is_logged_on_the_prospect_that_was_dialed(self):
        call = self.start(prospect_id=self.second, contact_name="Blair Second")
        self.finish(call["id"], prospect_id=self.second)
        self.assertEqual(len(self.calls_on(self.second)), 1)
        self.assertEqual(len(self.calls_on(self.first)), 0)

        call = self.start(prospect_id=self.first)
        self.finish(call["id"], prospect_id=self.first)
        self.assertEqual(len(self.calls_on(self.first)), 1)
        self.assertEqual(len(self.calls_on(self.second)), 1)

    def test_saving_the_outcome_twice_does_not_double_count(self):
        call = self.start(prospect_id=self.second)
        self.finish(call["id"], prospect_id=self.second)
        self.finish(call["id"], prospect_id=self.second, notes="Edited notes")
        self.assertEqual(len(self.calls_on(self.second)), 1)

    def test_prospect_without_contact_records_still_counts_as_called(self):
        bare = self.desk.create_prospect({"name": "No Channels Co"})["id"]
        call = self.start(prospect_id=bare)
        self.assertIsNone(call["contact_id"])          # not attached to another record that shares the number
        self.finish(call["id"], prospect_id=bare)
        self.assertEqual([row["value"] for row in self.calls_on(bare)], ["connected"])
        self.assertEqual(len(self.calls_on(self.first)) + len(self.calls_on(self.second)), 0)

    def test_number_typed_on_keypad_without_a_prospect_matches_by_phone(self):
        call = self.start()
        self.assertIsNotNone(call["contact_id"])


if __name__ == "__main__":
    unittest.main()
