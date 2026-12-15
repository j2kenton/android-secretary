"""A card brought back on a later day says what's true that day: "tomorrow"
written yesterday is "today", in its text and in what ↪ Forward sends
(owner, 2026-12-01: a test reminder snoozed to the day itself still said
"tomorrow" when forwarded). The quoted original message is left as written."""

import unittest
import urllib.parse
from datetime import date
from unittest import mock

from automations import actions, android, reminders

MON, TUE = date(2026, 11, 30), date(2026, 12, 1)


class RedateTests(unittest.TestCase):
    def test_words(self):
        self.assertEqual(reminders.redate("Appointment tomorrow 13:10; reply today", MON, TUE),
                         "Appointment today 13:10; reply yesterday")
        self.assertEqual(reminders.redate("Tomorrow: test. Tonight: pack", MON, TUE), "Today: test. Last night: pack")
        self.assertEqual(reminders.redate("test tomorrow", MON, date(2026, 12, 3)), "test on Tue 01/12")
        self.assertEqual(reminders.redate("מחר בחינה", MON, TUE), "מחר בחינה")
        self.assertEqual(reminders.redate("tomorrow", TUE, TUE), "tomorrow")

    def test_forward_link(self):
        cmd = android.cmd_whatsapp_reply("Reminder: Kings test tomorrow\n(Grade 10)\n\nמחר בחינה", "0501234567")
        new = reminders.redate_button(cmd, MON, TUE)
        text = urllib.parse.unquote(new.split("?text=")[1].split("'")[0])
        self.assertEqual(text, "Reminder: Kings test today\n(Grade 10)\n\nמחר בחינה")

    def test_a_reminder_card_comes_back_redated(self):
        fwd = android.cmd_whatsapp_reply("Reminder: Kings test tomorrow", "0501234567")
        due = [{"nid": "school-1", "title": "🏫 Tomorrow: Kings test", "text": "Grade 10\nמחר בחינה",
                "buttons": [["↪ Forward to Son", fwd]], "priority": "high", "day": "2026-12-01",
                "saved": "2026-11-30T19:30", "due": "2026-12-01T07:00", "which": ["evening", "morning"]},
               {"nid": "person-1", "title": "💬 Clinic", "text": "13:21 Clinic: appointment tomorrow 13:10",
                "buttons": [["Open WhatsApp", "open"]], "priority": "default", "day": None,
                "saved": "2026-11-30T19:30", "due": "2026-12-01T07:00", "which": ["evening"]}]

        class Day(date):
            @classmethod
            def today(cls):
                return TUE
        with mock.patch.object(actions.reminders, "pop_due", return_value=due), \
             mock.patch.object(actions.android, "notifications", return_value=[]), \
             mock.patch.object(actions.mail_cards, "date", Day), \
             mock.patch.object(actions.sch, "label", side_effect=lambda d: "Today" if d == "2026-12-01" else d), \
             mock.patch.object(actions.cards, "_card_with_reminders") as card:
            actions.reminders_due({})
        school, person = (c.args for c in card.call_args_list)
        self.assertEqual(school[1], "⏰ 🏫 Today: Kings test")
        self.assertIn("Kings%20test%20today", school[3][0][1])
        self.assertEqual(school[2], "Grade 10\nמחר בחינה")
        self.assertEqual(person[2], "13:21 Clinic: appointment today 13:10")


if __name__ == "__main__":
    unittest.main()
