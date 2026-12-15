"""A message from someone in the phone's contacts is a card of its own, never
a 🗂 line, even a "good night" (owner, 2026-12-02)."""

import unittest
from unittest import mock

from automations import actions


def rec(title, kind="dismiss", package="com.samsung.android.messaging", text="לילה טוב"):
    return {"at": "2026-12-01 20:30", "app": "Messages", "package": package, "title": f"⁨{title}⁩",
            "text": text, "key": f"k-{title}", "summary": f"{title}: good night", "kind": kind,
            "suggestion": "", "rule_idea": "", "reply": "", "event": None}


class ContactCardTests(unittest.TestCase):
    def triage(self, recs):
        with mock.patch.object(actions.secretary, "triage", return_value=recs), \
             mock.patch.object(actions.android, "notifications", return_value=[]), \
             mock.patch.object(actions.android, "contact_names", return_value={"dana cohen"}), \
             mock.patch.object(actions.android, "dismiss") as dismiss, \
             mock.patch.object(actions.chat_cards, "chat_card") as card, \
             mock.patch.object(actions.summaries, "post") as post:
            actions.secretary_triage({}, _state={})
        lines = [x[1] for c in post.call_args_list if c.args[0] == "secretary" for x in c.args[2]]
        return [c.args[0]["title"] for c in card.call_args_list], lines, dismiss

    def test_a_contacts_message_is_a_card_and_left_in_the_shade(self):
        cards, lines, dismiss = self.triage([rec("Dana Cohen")])
        self.assertEqual(len(cards), 1)
        self.assertEqual(lines, [])
        dismiss.assert_not_called()

    def test_a_stranger_or_spam_is_still_a_line(self):
        cards, lines, _d = self.triage([rec("Some Shop"), rec("Dana Cohen", kind="ignore")])
        self.assertEqual(cards, [])
        self.assertEqual(len(lines), 1)


if __name__ == "__main__":
    unittest.main()
