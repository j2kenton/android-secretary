"""Owner, 2026-12-22: tapping a card opens where it came from, not a pop-up that only copies the text; and
↪ forwarding leaves the card on screen."""

import unittest
from datetime import datetime, date
from unittest import mock

from automations import actions, android, proposals
from automations.actions import cards, mail_cards, triage, group_cards, basic

GMAIL = cards.GMAIL


def tap_of(notify) -> str:
    return notify.call_args.kwargs.get("on_tap") or ""


class Patched(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(android, "launcher", return_value="app/.Main"))
        self.enterContext(mock.patch.object(android, "jid_for", return_value=None))
        self.notify = self.enterContext(mock.patch.object(android, "notify"))
        self.enterContext(mock.patch.object(cards.reminders, "offer"))
        self.enterContext(mock.patch.object(cards.reminders, "set_check"))


class ForwardKeepsTheCard(Patched):
    def test_forward_leaves_the_card_up_other_buttons_take_it_away(self):
        cards._own_card("n1", "t", "x", [("↪ Forward to Dana", "fwd"), ("✓ Done", "done-it")], on_tap="open")
        buttons = dict(self.notify.call_args.kwargs["buttons"])
        self.assertEqual(buttons["↪ To Dana"] if "↪ To Dana" in buttons else buttons["↪ Forward to Dana"], "fwd")
        self.assertIn("termux-notification-remove", buttons["✓ Done"])


class TapsOpenTheSource(Patched):
    def test_a_secretary_card_with_an_approve_button_opens_the_email(self):
        r = {"kind": "act_now", "summary": "Sign the trip form", "suggestion": "Sign it today", "app": "Gmail",
             "title": "The school", "text": "Trip on Thursday\nPlease sign", "package": GMAIL}
        with mock.patch.object(cards, "_approval_button", return_value=("✅ Approve", "approve-cmd")):
            triage.secretary_card(r, {})
        self.assertIn("mail.google.com/mail/u/0/#search/", tap_of(self.notify))
        self.assertNotIn("termux-dialog", tap_of(self.notify))

    def test_an_app_notification_opens_its_app(self):
        r = {"kind": "schedule", "summary": "Dentist Tue 10:00", "suggestion": "", "app": "Clinic",
             "title": "Clinic", "text": "Your visit is booked", "package": "com.example.clinic", "calendar": ""}
        with mock.patch.object(cards, "_calendar_button", return_value=("📅 Add", "add-cmd")):
            triage.secretary_card(r, {})
        self.assertIn("am start --user 0 -n app/.Main", tap_of(self.notify))

    def test_an_email_card_opens_the_email(self):
        with mock.patch.object(cards, "_approval_button", return_value=("✅ Approve", "approve-cmd")):
            mail_cards._email_card({"thread": "18c0ffee00aa11", "line": "The school: approve the trip"})
        self.assertIn("#all/18c0ffee00aa11", tap_of(self.notify))

    def test_an_sms_alert_opens_the_message(self):
        basic.alert_card({"id": "1", "source": "sms", "number": "+15550001234", "body": "Card declined"}, "⚠ Declined")
        self.assertIn("smsto:+15550001234", tap_of(self.notify))

    def test_a_school_item_opens_its_group_or_app(self):
        self.assertIn("chat-read", group_cards._school_source({"group": "Class 3", "package": "com.whatsapp"})[1])   # its chat
        self.assertIn("app/.Main", group_cards._school_source({"package": "com.example.school"})[1])
        self.assertIsNone(group_cards._school_source({}))

    def test_a_follow_up_reminder_comes_back_opening_its_source(self):
        p = {"id": "f1", "kind": "follow_up", "title": "Reply to Dana", "why": "w", "when": "2026-12-23T10:00",
             "source": {"thread": "18c0ffee00bb22"}, "state": "open"}
        with mock.patch.object(proposals, "get", return_value=p), mock.patch.object(proposals, "update"), \
             mock.patch.object(actions.plans.reminders, "offer") as offer, \
             mock.patch.object(actions.plans.reminders, "schedule"), mock.patch.object(android, "remove"), \
             mock.patch.object(android, "toast"):
            actions.proposal_do("f1")
        self.assertIn("#all/18c0ffee00bb22", offer.call_args.kwargs["opens"][1])


class MorningLines(Patched):
    def test_each_line_opens_its_source(self):
        notifs = [{"key": "k1", "packageName": "com.example.bank", "title": "Bank", "content": "Payment due",
                   "when": "2"},
                  {"key": "k2", "packageName": GMAIL, "title": "Dana", "content": "Interview slots", "when": "1"}]
        with mock.patch.object(android, "notifications", return_value=notifs), \
             mock.patch.object(android, "media_keys", return_value=set()), \
             mock.patch.object(mail_cards, "_carded_keys", return_value=set()), \
             mock.patch.object(mail_cards.summaries, "post") as post, \
             mock.patch.object(mail_cards.group_cards, "news_roundup"), \
             mock.patch.object(mail_cards.cards, "DIGESTS", new=mock.MagicMock()), \
             mock.patch("builtins.open", mock.mock_open()):
            mail_cards.notification_digest({"source": "clock"})
        items = post.call_args.args[2]
        opens = {line: meta.get("open", "") for _, line, meta in items}
        bank = next(v for k, v in opens.items() if "Payment due" in k)
        mail = next(v for k, v in opens.items() if "Interview slots" in k)
        self.assertIn("app/.Main", bank)
        self.assertIn("mail.google.com/mail/u/0/#search/", mail)


if __name__ == "__main__":
    unittest.main()
