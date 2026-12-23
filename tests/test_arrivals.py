import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from automations import actions, arrivals
from automations.rules import load

ARRIVED = "Dana has arrived at Hilltop School"


class ArrivalTests(unittest.TestCase):
    """Only the day's first arrival is kept, at the time the notification gives."""

    def setUp(self):
        self.file = Path(tempfile.mkdtemp()) / "arrivals.json"
        mock.patch.object(arrivals, "FILE", self.file).start()

    def tearDown(self):
        mock.patch.stopall()

    def test_the_first_arrival_of_the_day_is_kept_and_later_ones_are_not(self):
        self.assertTrue(arrivals.note("Dana at school", f"{ARRIVED}\n21 Dec at 09:39", datetime(2026, 12, 21, 9, 40)))
        self.assertFalse(arrivals.note("Dana at school", f"{ARRIVED}\n21 Dec at 18:44", datetime(2026, 12, 21, 18, 44)))
        self.assertTrue(arrivals.note("Dana at school", f"{ARRIVED}\n22 Dec at 08:05", datetime(2026, 12, 22, 8, 5)))
        days = json.loads(self.file.read_text())["Dana at school"]
        self.assertEqual({d: r["at"] for d, r in days.items()}, {"2026-12-21": "09:39", "2026-12-22": "08:05"})

    def test_the_time_is_the_notifications_own_even_if_seen_late(self):
        arrivals.note("Dana at school", f"{ARRIVED}\n1 Dec at 13:00", datetime(2026, 12, 1, 13, 26))
        row = arrivals.load()["Dana at school"]["2026-12-01"]
        self.assertEqual((row["at"], row["seen"], row["from"]), ("13:00", "2026-12-01 13:26", "notification"))

    def test_an_earlier_arrival_seen_later_replaces_the_one_kept(self):
        arrivals.note("Dana at school", f"{ARRIVED}\n21 Dec at 18:44", datetime(2026, 12, 21, 18, 44))
        self.assertTrue(arrivals.note("Dana at school", f"{ARRIVED}\n21 Dec at 09:39", datetime(2026, 12, 21, 19, 0)))
        self.assertEqual(arrivals.load()["Dana at school"]["2026-12-21"]["at"], "09:39")

    def test_no_time_in_the_text_uses_when_it_was_seen_and_says_so(self):
        arrivals.note("Dana at school", ARRIVED, datetime(2026, 12, 21, 9, 41))
        row = arrivals.load()["Dana at school"]["2026-12-21"]
        self.assertEqual((row["at"], row["from"]), ("09:41", "seen"))
        self.assertIn("gave no time", arrivals.report())

    def test_a_december_arrival_seen_in_january_is_last_years(self):
        self.assertEqual(arrivals.when_of("31 Dec at 23:58", datetime(2027, 1, 1, 0, 3)), datetime(2026, 12, 31, 23, 58))

    def test_report_lists_the_days_and_can_be_narrowed(self):
        self.assertEqual(arrivals.report(), "No arrivals recorded yet.")
        for day in (20, 21, 23):
            arrivals.note("Dana at school", f"{ARRIVED}\n{day} Dec at 09:0{day % 10}", datetime(2026, 12, day, 10))
        text = arrivals.report()
        self.assertIn("Dana at school: 3 day(s)", text)
        self.assertIn("Sun 20 Dec 2026  09:00", text)
        recent = arrivals.report(days=2, today=datetime(2026, 12, 23))
        self.assertNotIn("20 Dec", recent)
        self.assertIn("23 Dec", recent)
        self.assertEqual(arrivals.report("someone else"), "No arrivals recorded for that.")

    def test_the_rule_matches_arrivals_only_and_shows_nothing(self):
        path = self.file.with_name("rules.toml")
        path.write_text('''
[[rule]]
name = "child-arrives-at-school"
source = "notification"
package = "com.google.android.apps.kids.familylink"
regex = "^Dana has arrived at Hilltop School"
[[rule.actions]]
type = "arrival_log"
label = "Dana at school"
''', encoding="utf-8")
        _, rules = load(path, self.file.with_name("none.toml"))
        event = {"source": "notification", "package": "com.google.android.apps.kids.familylink",
                 "title": ARRIVED, "body": "21 Dec at 09:39"}
        left = {**event, "title": "Dana has left Hilltop School"}
        self.assertTrue(rules[0].matches(event))
        self.assertFalse(rules[0].matches(left))
        with mock.patch.object(actions.android, "notify") as shown:
            actions.ACTIONS["arrival_log"](event, label="Dana at school")
        shown.assert_not_called()
        self.assertTrue(any(d.endswith("-12-21") for d in arrivals.load()["Dana at school"]))


if __name__ == "__main__":
    unittest.main()
