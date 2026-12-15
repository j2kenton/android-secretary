"""A chat's messages are on its card or on 🗂, never both: once a chat has a
card (or gets one in this batch), all its messages go on it, and its earlier
🗂 lines move onto the new card."""

import unittest
from unittest import mock

from automations import actions, secretary

WA = "com.whatsapp"


def rec(text, kind, at="2026-11-25 13:31", suggestion="", **kw):
    return {"at": at, "app": "WhatsApp", "package": WA, "title": "Sam", "text": text, "key": "0|com.whatsapp|1|null|7",
            "summary": f"Sam: {text}", "kind": kind, "suggestion": suggestion, "rule_idea": "", "reply": "",
            "event": None, **kw}


class ChatOnceTests(unittest.TestCase):
    def triage(self, recs, state, live=()):
        with mock.patch.object(actions.secretary, "triage", return_value=recs), \
             mock.patch.object(actions.android, "notifications", return_value=[{"packageName": "com.termux.api",
                                                                               "tag": t} for t in live]), \
             mock.patch.object(actions.android, "dismiss") as dismiss, \
             mock.patch.object(actions.android, "contacts", return_value={}), \
             mock.patch.object(actions.summaries, "seen", return_value=set()), \
             mock.patch.object(actions.summaries, "post") as post, \
             mock.patch.object(actions.cards, "_card_with_reminders") as card:
            actions.secretary_triage({}, _state=state)
        return card, post, dismiss

    def test_a_later_message_before_the_question_joins_its_card(self):
        state = {}
        card, post, dismiss = self.triage([rec("Focusing on data roles", "later"),
                                           rec("Has it changed since August?", "reply", suggestion="Say if it has")], state)
        text = card.call_args.args[2]
        self.assertIn("since August", text)           # the newest summary, which takes in the earlier (Claude's)
        self.assertNotIn("Focusing on data roles", text)   # one summary, not a line per message (owner, 2026-12-14)
        post.assert_not_called()                       # no 🗂 line for it
        dismiss.assert_not_called()                    # nor is the chat's notification swiped
        self.assertEqual(state["card"], [])

    def test_the_question_stays_when_a_later_message_follows(self):
        card, _post, _d = self.triage([rec("Has it changed since August?", "reply", suggestion="Say if it has"),
                                       rec("It's a tight market", "later")], {})
        self.assertIn("→ Say if it has", card.call_args.args[2])

    def test_its_earlier_summary_line_moves_onto_the_new_card(self):
        state = {}
        _card, post, _d = self.triage([rec("Focusing on data roles", "later", at="2026-11-25 13:00")], state)
        self.assertEqual(len(post.call_args.args[2]), 1)                  # on 🗂 for now
        card, post, _d = self.triage([rec("Has it changed since August?", "reply")], state)
        text = card.call_args.args[2]
        self.assertIn("13:00–13:31 Sam: Has it", text)                     # one summary since 13:00
        self.assertEqual(post.call_args.args[2], [])                       # and off 🗂
        self.assertEqual(state["card"], [])

    def test_other_chats_lines_stay(self):
        state = {}
        self.triage([{**rec("Lunch?", "later"), "title": "Alex", "summary": "Alex: lunch?"}], state)
        _card, post, _d = self.triage([rec("Has it changed since August?", "reply")], state)
        post.assert_not_called()                                            # 🗂 left as it is
        self.assertEqual([r["title"] for r in state["card"]], ["Alex"])

    def test_new_messages_counts_show_only_until_words_come(self):
        state = {}
        card, _p, _d = self.triage([rec("53 new messages", "reply", at="2026-11-25 19:05")], state)
        self.assertIn("53 new messages", card.call_args.args[2])                 # all there is, for now
        nid = card.call_args.args[0]
        card, _p, _d = self.triage([rec("did u see the originals?", "reply", at="2026-11-25 19:12"),
                                    rec("3 new messages", "reply", at="2026-11-25 19:12")], state, live=[nid])
        text = card.call_args.args[2]
        self.assertIn("originals", text)
        self.assertNotIn("new messages", text)


class TapTests(unittest.TestCase):
    def post(self, buttons, **kw):
        with mock.patch.object(actions.android, "notify") as notify:
            actions._own_card("n1", "📣 Something is blocking", "text", buttons, **kw)
        return notify.call_args.kwargs

    def test_a_group_card_without_an_open_button_still_opens_the_group(self):
        out = self.post([("↪ Forward to Dana", "fwd")], opens=(actions.OPEN_CHAT, "open-group"))
        self.assertTrue(out["on_tap"].startswith("open-group; "))
        self.assertEqual([b[0] for b in out["buttons"]], ["↪ Forward to Dana"])

    def test_the_open_chat_button_gives_way_to_the_tap(self):
        out = self.post([("↪ To Dana", "fwd"), (actions.OPEN_CHAT, "open-group")], opens=(actions.OPEN_CHAT, "open-group"))
        self.assertEqual([b[0] for b in out["buttons"]], ["↪ To Dana"])

    def test_a_link_card_opens_the_link(self):
        self.assertTrue(self.post([("🔗 Open", "url")])["on_tap"].startswith("url; "))


if __name__ == "__main__":
    unittest.main()


class RunningSummaryTests(unittest.TestCase):
    """Owner, 2026-12-14: a chat card shows one summary of the conversation, replaced as messages come,
    and the next triage gets the card's summary so far to build on."""
    def test_the_card_summary_is_replaced_and_fed_back(self):
        state = {}
        t = ChatOnceTests()
        card, _p, _d = t.triage([rec("Loving the editor", "reply", at="2026-11-25 09:05")], state)
        nid = card.call_args.args[0]
        self.assertEqual(state["chats"][nid]["gist"], "Sam: Loving the editor")
        seen = {}
        with mock.patch.object(actions.secretary, "triage",
                               side_effect=lambda *a, **k: seen.update(k) or [rec("Pray for me", "reply", at="2026-11-25 09:06")]), \
             mock.patch.object(actions.android, "notifications", return_value=[{"packageName": "com.termux.api", "tag": nid}]), \
             mock.patch.object(actions.android, "dismiss"), mock.patch.object(actions.android, "contacts", return_value={}), \
             mock.patch.object(actions.summaries, "seen", return_value=set()), \
             mock.patch.object(actions.summaries, "post"), \
             mock.patch.object(actions.secretary, "_read", return_value=[{"text": "Pray for me"}]), \
             mock.patch.object(actions.cards, "_card_with_reminders") as card:
            actions.secretary_triage({}, _state=state)
        self.assertEqual(seen["earlier"], {nid: ["Sam: Loving the editor"]})
        text = card.call_args.args[2]
        self.assertIn("09:05–09:06 Sam: Pray for me", text)
        self.assertNotIn("Loving", text)
        self.assertIn("· 2 messages", card.call_args.args[1])
