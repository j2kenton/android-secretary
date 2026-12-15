"""A message asking for several personal details gets "📋 Fill" buttons that open the reply with them
typed in (owner, 2026-12-15). Every value here is made up."""

import unittest
from unittest import mock

from automations import actions, details

DATA = {"details": {"people": {
    "me": {"label": "Me", "name": "Alex Sample", "birth_date": "01/02/1980", "email": "alex@example.com",
           "phone": "+15550100", "id_number": "000000000"},
    "kid": {"label": "Kid", "name": "Robin Sample", "birth_date": "03/04/2015"},
    "other": {"label": "Third"}}}}

ASK_EN = "Hi, please send the following: full name, date of birth, ID number, home address, email and phone."
ASK_HE = "שלום, נא לשלוח: שם מלא, תאריך לידה, תעודת זהות, כתובת, מייל וטלפון נייד, וקופת חולים"


class DetailsTests(unittest.TestCase):
    def test_what_is_asked_in_its_order(self):
        self.assertEqual(details.requested(ASK_EN),
                         ["name", "birth_date", "id_number", "address", "email", "phone"])
        self.assertEqual(details.requested(ASK_HE)[:3], ["name", "birth_date", "id_number"])
        self.assertIn("health_fund", details.requested(ASK_HE))

    def test_an_ordinary_message_is_not_a_request(self):
        self.assertEqual(details.requested("Call me on my phone later"), [])
        self.assertEqual(details.requested("Running late, see you soon"), [])
        self.assertEqual(details.requested("What's your email and phone?"), ["email", "phone"])

    def test_filled_in_with_what_is_known_and_blanks_for_the_rest(self):
        me = details.people(DATA)[0]
        text = details.filled(details.requested(ASK_EN), me)
        self.assertEqual(text.splitlines(), ["Full name: Alex Sample", "Date of birth: 01/02/1980",
                                             "ID number: 000000000", "Address:", "Email: alex@example.com",
                                             "Phone: +15550100"])
        self.assertTrue(details.filled(["name"], me, hebrew=True).startswith("שם מלא: "))

    def test_two_people_at_most_and_whatsapp_opens_with_it_typed_in(self):
        r = {"package": "com.whatsapp", "text": ASK_EN}
        buttons = details.buttons(r, "+15550001234", DATA)
        self.assertEqual([b[0] for b in buttons], ["📋 Fill: Me", "📋 Fill: Kid"])
        self.assertIn("wa.me/15550001234?text=Full%20name%3A%20Alex%20Sample", buttons[0][1])
        self.assertIn("Robin%20Sample", buttons[1][1])

    def test_nothing_without_a_request_or_a_profile(self):
        r = {"package": "com.whatsapp", "text": ASK_EN}
        self.assertEqual(details.buttons(r, None, {}), [])
        self.assertEqual(details.buttons({"package": "com.whatsapp", "text": "Hi"}, None, DATA), [])

    def test_the_chat_card_offers_them_instead_of_a_reply(self):
        r = {"at": "2026-12-15 10:00", "app": "WhatsApp", "package": "com.whatsapp", "title": "Some Office",
             "text": ASK_EN, "summary": "Some Office asks for your details", "kind": "reply",
             "reply": "Sure", "suggestion": ""}
        with mock.patch.object(actions.chat_cards, "_open_chat_button", return_value=("💬 Open chat", "open")), \
             mock.patch.object(actions.chat_cards, "_chat_jid", return_value=None), \
             mock.patch.object(details, "_private", return_value=DATA), \
             mock.patch.object(actions.chat_cards, "whatsapp_reply_card") as reply_card, \
             mock.patch.object(actions.cards, "_card_with_reminders") as card:
            actions.chat_card(r, {"": ""}, {})
        reply_card.assert_not_called()
        labels = [b[0] for b in card.call_args.args[3]]
        self.assertEqual(labels, ["📋 Fill: Me", "📋 Fill: Kid", "💬 Open chat"])
        self.assertIn("Asks for details", card.call_args.args[2])
        self.assertNotIn("Alex Sample", card.call_args.args[2])       # the values are only in the button


if __name__ == "__main__":
    unittest.main()
