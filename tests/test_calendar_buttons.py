"""Cards about something with a date and time offer "📅 Add to calendar", and
say what the calendars already have then (owner, 2026-11-30: a clinic's
appointment by SMS said "add it" but had no button; a kindergarten teacher's
"bring it tomorrow" had no reminder). Nothing is ever added without the tap."""

import unittest
from unittest import mock

from automations import actions

EVENT = {"title": "Dr Cohen (clinic)", "start": "2026-12-06T11:30", "minutes": 30, "location": "Main St 2"}
CALS = {"Personal": 6, "Family": 4}


class ChatCardTests(unittest.TestCase):
    def card(self, r):
        with mock.patch.object(actions.chat_cards, "_open_chat_button", return_value=("💬 Open chat", "open")), \
             mock.patch.object(actions.cards, "_card_with_reminders") as card:
            actions.chat_card(r, {"": ""}, {})
        return card.call_args

    def rec(self, **kw):
        return {"at": "2026-11-30 14:50", "app": "WhatsApp", "package": "com.whatsapp", "title": "Clinic",
                "text": "קבענו לך תור", "summary": "Clinic: appointment 6 Dec 11:30", "kind": "schedule",
                "suggestion": "Add it to your calendar", "event": dict(EVENT), **kw}

    def test_an_appointment_from_a_chat_has_the_add_button(self):
        c = self.card(self.rec(calendar='Not in your calendars yet; Family has "D: Dr Kohen" then: the same?'))
        self.assertEqual([b[0] for b in c.args[3]], ["📅 Add to calendar", "💬 Open chat"])
        self.assertIn("Dr Cohen (clinic)", c.args[3][0][1])
        self.assertIn('Family has "D: Dr Kohen" then', c.args[2])

    def test_an_ordinary_message_has_none(self):
        c = self.card(self.rec(kind="later", event=None))
        self.assertEqual([b[0] for b in c.args[3]], ["💬 Open chat"])


class GroupCardTests(unittest.TestCase):
    def post(self, found=None, **kw):
        out = [{"do": "card", "nid": "g1", "group": "Kids", "sender": "Teacher", "title": "Bring for tomorrow",
                "line": "The teacher asks to bring it tomorrow", "text": "להביא למחר", "url": "", "telegram": False,
                "replies": [], **kw}]
        with mock.patch.object(actions.grp, "digest", return_value=out), \
             mock.patch.object(actions.android, "jid_for", return_value="1@g.us"), \
             mock.patch.object(actions.cal, "where", return_value=found), \
             mock.patch.object(actions.cards, "_card_with_reminders") as remind, \
             mock.patch.object(actions.cards, "_own_card") as own:
            actions.group_digest({}, groups={"profiles": {}}, calendars=CALS)
        return remind, own

    def test_a_date_and_time_get_the_add_button_and_reminders(self):
        remind, own = self.post(found={"Personal": "", "Family": ""}, event=dict(EVENT))
        own.assert_not_called()
        self.assertEqual([b[0] for b in remind.call_args.args[3]], ["📅 Add to calendar", "💬 Open chat"])
        self.assertIn("Not in your calendars yet", remind.call_args.args[2])

    def test_already_in_both_calendars_no_add_button(self):
        remind, _own = self.post(found={"Personal": "Dr Cohen", "Family": "Dr Cohen"}, event=dict(EVENT))
        self.assertEqual([b[0] for b in remind.call_args.args[3]], ["💬 Open chat"])
        self.assertIn("Already in Personal and Family", remind.call_args.args[2])

    def test_something_to_do_gets_reminders(self):
        remind, own = self.post(todo=True)
        own.assert_not_called()
        self.assertEqual(remind.call_args.kwargs["which"], ("evening", "morning"))

    def test_other_cards_are_as_before(self):
        remind, own = self.post()
        remind.assert_not_called()
        self.assertEqual([b[0] for b in own.call_args.args[3]], ["💬 Open chat", "📌 Track"])


if __name__ == "__main__":
    unittest.main()
