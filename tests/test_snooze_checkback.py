"""A card's ⏰ times run out while it waits in the shade (owner, 2026-12-15: "⏰ At 07:21"
still showing at 07:33 does nothing when tapped). Once its earliest one has passed, the
card is put up again in place, without a sound, with times that still work before the
event, or with none when it's too late."""

import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from automations import actions, android, reminders
from automations.actions import cards

NINE = datetime(2026, 12, 15, 9, 0)            # a Tuesday
NOON = datetime(2026, 12, 15, 12, 0)


class _Now(datetime):
    at = NINE

    @classmethod
    def now(cls, tz=None):
        return cls.at


class CheckBack(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        for p in (mock.patch.object(reminders, "DIR", d), mock.patch.object(reminders, "CARDS", d / "cards.json"),
                  mock.patch.object(cards, "datetime", _Now)):
            p.start()
            self.addCleanup(p.stop)
        self.notify = mock.patch.object(android, "notify").start()
        self.addCleanup(mock.patch.stopall)

    def post(self, at):
        _Now.at = at
        cards._card_with_reminders("person-1", "💬 Dana", "Lunch at 12:00?", [("✓ Done", "true")],
                                   deadline=NOON)

    def labels(self):
        return [label for label, _ in self.notify.call_args.kwargs["buttons"]]

    def test_the_earliest_time_is_when_the_card_is_looked_at_again(self):
        self.post(NINE)
        self.assertEqual(self.labels(), ["⏰ In 1h", "⏰ At 11:00", "✓ Done"])     # three share the width
        self.assertEqual(reminders._load()["person-1"]["check"], "2026-12-15T10:00")
        self.assertEqual(reminders.pop_stale(datetime(2026, 12, 15, 9, 59)), [])
        [c] = reminders.pop_stale(datetime(2026, 12, 15, 10, 0))
        self.assertEqual(c["title"], "💬 Dana")
        self.assertEqual(reminders.pop_stale(datetime(2026, 12, 15, 10, 5)), [])       # once

    def test_a_card_snoozed_is_not_stale(self):
        self.post(NINE)
        reminders.snooze("person-1", "2026-12-15T10:00", NINE)
        self.assertEqual(reminders.pop_stale(datetime(2026, 12, 15, 10, 30)), [])

    def test_put_up_again_quietly_with_a_time_that_still_works(self):
        self.post(NINE)
        _Now.at = datetime(2026, 12, 15, 10, 0)
        up = [{"packageName": "com.termux.api", "tag": "person-1", "title": "💬 Dana"}]
        with mock.patch.object(reminders, "datetime", _Now), \
             mock.patch.object(actions.android, "notifications", return_value=up):
            actions.reminders_due({})
        kw = self.notify.call_args.kwargs
        self.assertTrue(kw["alert_once"])
        self.assertEqual(self.notify.call_args.args[0], "💬 Dana")          # no ⏰ mark: it wasn't snoozed
        self.assertEqual(self.labels(), ["⏰ In an hour", "✓ Done"])           # 11:00, the last time that works
        self.assertIn("2026-12-15T11:00", kw["buttons"][0][1])
        self.assertEqual(reminders._load()["person-1"]["check"], "2026-12-15T11:00")

    def test_too_late_to_snooze_the_dead_time_goes(self):
        self.post(NINE)
        _Now.at = datetime(2026, 12, 15, 11, 40)
        reminders.set_check("person-1", datetime(2026, 12, 15, 11, 0))
        up = [{"packageName": "com.termux.api", "tag": "person-1", "title": "💬 Dana"}]
        with mock.patch.object(reminders, "datetime", _Now), \
             mock.patch.object(actions.android, "notifications", return_value=up):
            actions.reminders_due({})
        self.assertEqual(self.labels(), ["✓ Done"])
        self.assertIsNone(reminders._load()["person-1"]["check"])

    def test_not_put_up_again_once_it_is_gone_or_replaced(self):
        for up in ([], [{"packageName": "com.termux.api", "tag": "person-1", "title": "💬 Rina"}]):
            self.post(NINE)
            self.notify.reset_mock()
            _Now.at = datetime(2026, 12, 15, 10, 0)
            with mock.patch.object(reminders, "datetime", _Now), \
                 mock.patch.object(actions.android, "notifications", return_value=up):
                actions.reminders_due({})
            self.notify.assert_not_called()

    def test_a_tap_meanwhile_wins(self):
        self.post(NINE)
        self.notify.reset_mock()
        _Now.at = datetime(2026, 12, 15, 10, 0)
        up = [{"packageName": "com.termux.api", "tag": "person-1", "title": "💬 Dana"}]

        def tapped():
            reminders.snooze("person-1", "2026-12-15T11:00", _Now.at)       # "⏰ At 11:00" tapped at that moment
            return up
        with mock.patch.object(reminders, "datetime", _Now), \
             mock.patch.object(actions.android, "notifications", side_effect=tapped):
            actions.reminders_due({})
        self.notify.assert_not_called()
        self.assertEqual(reminders._load()["person-1"]["due"], "2026-12-15T11:00")

    def test_tonight_and_tomorrow_run_out_at_their_times(self):
        cmd = "bin/automations remind person-1"
        self.assertEqual(reminders.expires(f"{cmd} 2026-12-15T07:21", NINE), datetime(2026, 12, 15, 7, 21))
        self.assertEqual(reminders.expires(f"{cmd} evening", NINE), datetime(2026, 12, 15, 19, 30))
        self.assertEqual(reminders.expires(f"{cmd} morning", NINE), datetime(2026, 12, 16, 6, 10))
        self.assertIsNone(reminders.expires("open", NINE))


class AlertOnce(unittest.TestCase):
    def test_an_update_in_place_makes_no_sound(self):
        with mock.patch.object(android, "_run") as run:
            android.notify("t", "x", notif_id="n", alert_once=True)
            self.assertIn("--alert-once", run.call_args.args[0])
            android.notify("t", "x", notif_id="n")
            self.assertNotIn("--alert-once", run.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
