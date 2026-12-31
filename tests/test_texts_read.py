"""Text messages (SMS) the secretary has dealt with are marked read in Messages, not
just swiped away (owner, 2026-12-31); one that still needs the owner stays unread."""

import unittest
from unittest import mock

from automations import actions, android

SMS = "com.samsung.android.messaging"


def rec(text, kind, title="CardCo", key="t1", **kw):
    return {"at": "2026-12-31 09:00", "app": "Messages", "package": SMS, "title": f"\u2068{title}\u2069", "text": text,
            "key": key, "summary": kw.pop("summary", "a text"), "kind": kind, "suggestion": "", "rule_idea": "",
            "reply": "", "event": None, **kw}


class TextsRead(unittest.TestCase):
    def triage(self, recs, pressed=True, live=None, state=None, cfg=None, cards_up=(), contacts=()):
        """What a triage of `recs` pressed "Mark as read" on, and what it swiped."""
        shade = live if live is not None else [
            {"key": r["key"], "packageName": r["package"], "title": r["title"], "content": r["text"]} for r in recs]
        shade = shade + [{"packageName": "com.termux.api", "tag": t} for t in cards_up]
        with mock.patch.object(actions.secretary, "triage", return_value=recs), \
             mock.patch.object(android, "notifications", return_value=shade), \
             mock.patch.object(android, "dismiss") as dismiss, \
             mock.patch.object(android, "contacts", return_value={}), \
             mock.patch.object(android, "contact_names", return_value={c.lower() for c in contacts}), \
             mock.patch.object(actions.chat_cards, "_clear", return_value=pressed) as clear, \
             mock.patch.object(actions.summaries, "seen", return_value=set()), \
             mock.patch.object(actions.summaries, "post"), \
             mock.patch.object(actions.cards, "_card_with_reminders") as self.card:
            actions.secretary_triage({}, secretary_cfg=cfg or {}, _state=state if state is not None else {})
        return [c.args[0]["key"] for c in clear.call_args_list], [c.args[2] for c in dismiss.call_args_list]

    def test_on_the_summary_or_of_no_value_is_marked_read(self):
        for kind in ("ignore", "dismiss", "later", "automate"):
            self.assertEqual(self.triage([rec("Your statement is ready", kind)]), (["t1"], []), kind)

    def test_swiped_as_before_when_the_button_does_not_work(self):
        self.assertEqual(self.triage([rec("Sale today", "ignore")], pressed=False), (["t1"], ["t1"]))
        self.assertEqual(self.triage([rec("Dentist Tue 10:00", "schedule")], pressed=False), (["t1"], []))   # on a card: left

    def test_a_card_with_nothing_to_answer(self):
        self.assertEqual(self.triage([rec("Dentist Tue 10:00", "schedule")]), (["t1"], []))
        self.card.assert_called_once()
        self.assertEqual(self.triage([rec("Dentist Tue 10:00", "schedule")], cfg={"read_after_card": False}), ([], []))

    def test_what_needs_the_owner_stays_unread(self):
        self.assertEqual(self.triage([rec("Can you confirm?", "reply")]), ([], []))
        self.assertEqual(self.triage([rec("Pay by noon", "act_now")]), ([], []))
        self.assertEqual(self.triage([rec("Can you confirm?", "reply"), rec("Thanks", "later")]), ([], []))
        self.assertEqual(self.triage([rec("Dentist Tue", "schedule", summary="Payment declined")]), ([], []))

    def test_a_question_holds_the_chat_while_its_card_is_up(self):
        state = {}
        self.triage([rec("Can you confirm?", "reply")], state=state)
        nid = self.card.call_args.args[0]
        self.assertEqual(self.triage([rec("Office hours 9-5", "later")], state=state, cards_up=[nid]), ([], []))
        self.assertEqual(self.triage([rec("Office hours 9-6", "later")], state=state), (["t1"], []))   # card gone: done

    def test_a_contact_s_text_stays_unread(self):
        self.assertEqual(self.triage([rec("Good night", "dismiss", title="Dana")], contacts=["Dana"]), ([], []))

    def test_codes_stay_but_coupons_and_points_do_not(self):
        for text in ("Your code is [code]", "Your OTP 482913"):
            self.assertEqual(self.triage([rec(text, "dismiss")]), ([], []), text)
        for text in ("צברת 120 נקודות", "קוד קופון SAVE20"):
            self.assertEqual(self.triage([rec(text, "ignore")]), (["t1"], []), text)

    def test_a_newer_text_waits_for_its_own_turn(self):
        live = [{"key": "t1", "packageName": SMS, "title": "CardCo", "content": "Charge declined"}]
        self.assertEqual(self.triage([rec("Sale today", "ignore")], live=live), ([], []))
        self.assertEqual(self.triage([rec("Sale today", "ignore")], live=[]), ([], []))              # read meanwhile

    def test_a_long_or_redacted_text_is_still_the_same(self):
        r = rec("Card [card] was charged 20 at a shop, more words follow " + "x" * 300, "dismiss")
        live = [{"key": "t1", "packageName": SMS, "title": "CardCo",
                 "content": "Card 4111 1111 1111 1111\nwas charged 20 at a shop, more words follow"}]
        self.assertEqual(self.triage([r], live=live), (["t1"], []))

    def test_a_name_inside_another_conversation_s_is_not_pressed(self):
        live = [{"key": "t1", "packageName": SMS, "title": "Shop", "content": "Sale"},
                {"key": "t2", "packageName": SMS, "title": "Shop Support", "content": "Can you call us?"}]
        self.assertEqual(self.triage([rec("Sale", "ignore", title="Shop")], live=live), ([], []))
        live[1] = {**live[0], "key": "t2"}               # the app's own summary of the same chat: no matter
        self.assertEqual(self.triage([rec("Sale", "ignore", title="Shop")], live=live), (["t1"], []))

    def test_other_apps_are_swiped_as_before(self):
        self.assertEqual(self.triage([{**rec("Sale", "ignore"), "package": "com.example"}]), ([], ["t1"]))


class ClearSays(unittest.TestCase):
    EV = {"key": "0|" + SMS + "|1|t|1", "package": SMS, "title": "CardCo"}

    def test_whether_the_button_did_it(self):
        with mock.patch.object(android, "mark_read", return_value=True), mock.patch("time.sleep"):
            with mock.patch.object(android, "notifications", side_effect=[[{"key": self.EV["key"]}], []]):
                self.assertTrue(actions._clear(self.EV))
            with mock.patch.object(android, "notifications", return_value=[{"key": self.EV["key"]}]):
                self.assertFalse(actions._clear(self.EV))
            with mock.patch.object(android, "notifications", return_value=[]):
                self.assertFalse(actions._clear(self.EV))

    def test_a_button_with_other_words_is_logged(self):
        with mock.patch.object(android, "notification_actions", return_value=["Reply", "Seen"]), \
             mock.patch.object(android, "_run") as run, self.assertLogs(android.log, "INFO") as logs:
            self.assertFalse(android.mark_read(SMS, "CardCo", "k"))
        run.assert_not_called()
        self.assertIn("Reply, Seen", logs.output[0])


if __name__ == "__main__":
    unittest.main()
