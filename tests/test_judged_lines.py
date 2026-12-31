"""A judged app in summary_max (Blind; owner, 2026-12-31): its own notifications always go, its posts share a page on
🗂, and only a rare top post gets a card."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from automations import actions, android, secretary, summaries

BLIND = "com.teamblind.blind"
CFG = {"judge": {BLIND: "news about Acme first"}, "summary_max": ["Blind"]}


class JudgedLinesTests(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        for target, name, value in ((secretary, "DIR", d), (secretary, "QUEUE", d / "q.jsonl"),
                                    (secretary, "TRIAGED", d / "t.jsonl"), (secretary, "JUDGED", d / "j.jsonl"),
                                    (summaries, "DIR", d / "summaries")):
            mock.patch.object(target, name, value).start()
        mock.patch.object(android, "notification_extras", return_value={}).start()
        mock.patch.object(android, "contact_names", return_value=set()).start()
        mock.patch.object(android, "contacts", return_value={}).start()
        mock.patch.object(actions.memory, "run_soon").start()
        mock.patch("time.sleep").start()
        self.live = mock.patch.object(android, "notifications", return_value=[]).start()
        self.dismiss = mock.patch.object(android, "dismiss", return_value=True).start()
        self.snooze = mock.patch.object(android, "snooze", return_value=True).start()
        mock.patch.object(android, "notify").start()
        mock.patch.object(android, "remove").start()
        self.card = mock.patch.object(actions.cards, "_card_with_reminders").start()
        self.addCleanup(mock.patch.stopall)
        self.state, self.collected = {}, {}

    def arrives(self, title, body="words"):
        actions.secretary_collect({"package": BLIND, "title": title, "body": body, "key": f"key {title}"}, {}, {}, {},
                                  CFG, _state=self.collected)

    def triage(self, *keeps):
        """One triage; keeps: Claude's verdict on each queued post, None for one it skips."""
        rows = [{"i": i, "kind": "later", "summary": f"Blind: post {i} {k}", "suggestion": "", "keep": k}
                for i, k in enumerate(keeps) if k]
        with mock.patch.object(secretary.claude, "ask", return_value=secretary.claude.Answer(
                "\n".join(map(json.dumps, rows)), [], "")) as ask:
            actions.secretary_triage({}, secretary_cfg=CFG, _state=self.state)
        return ask.call_args.args[0] if ask.called else ""

    def pages(self):
        return summaries._load("secretary")["pending"]

    def test_its_notification_goes_as_soon_as_the_post_is_saved_a_repost_too(self):
        self.dismiss.side_effect = lambda *a: self.assertEqual(len(secretary._read(secretary.QUEUE)), 1)
        self.arrives("Acme layoffs")
        self.arrives("Acme layoffs")
        self.assertEqual(self.dismiss.call_args_list, [mock.call(BLIND, "Acme layoffs", "key Acme layoffs")] * 2)

    def test_other_apps_are_not_swiped_on_arrival(self):
        actions.secretary_collect({"package": "com.shop", "title": "Order", "body": "sent", "key": "k"}, {}, {}, {}, CFG,
                                  _state={})
        self.dismiss.assert_not_called()
        self.assertEqual(actions._line_apps({"judge": {BLIND: ""}}), set())

    def test_posts_share_a_page_and_one_seen_doesnt_come_back(self):
        for t in "ABC":
            self.arrives(f"Post {t}")
        self.triage("summary", "clear", "card")
        [[page, line, _meta]] = self.pages()
        self.assertRegex(line, r"^\d\d:\d\d 📰 Blind · 2 posts\n• post 0 summary\n• post 2 card$")
        self.card.assert_not_called()
        summaries.mark_seen("secretary", [page])
        self.arrives("Post D")
        self.triage("summary")
        [[_page, line, meta]] = self.pages()                    # only the new one, alone: with its whole text
        self.assertTrue(line.endswith("📰 Blind · post 0 summary"))
        self.assertIn("words", meta["body"])

    def test_unseen_posts_join_the_next_ones_eight_a_page(self):
        for n in range(6):
            self.arrives(f"First {n}")
        self.triage(*["summary"] * 6)
        for n in range(3):
            self.arrives(f"Second {n}")
        self.triage(*["summary"] * 3)
        self.assertEqual([p[1].count("•") for p in self.pages()], [8, 0])

    def test_a_top_post_gets_a_card_with_its_words_one_a_day(self):
        self.arrives("Acme is hiring in Tel Aviv", "Twenty frontend roles")
        self.arrives("Another")
        prompt = self.triage("top", "top")
        self.assertIn('For Blind, "card" too becomes a line', prompt)
        self.card.assert_called_once()
        nid, title, text = self.card.call_args.args[:3]
        self.assertEqual(title, "📰 post 0 top")
        self.assertIn("Blind · Acme is hiring in Tel Aviv\nTwenty frontend roles", text)
        [[_i, line, _m]] = self.pages()
        self.assertTrue(line.endswith("post 1 top"))

    def test_a_card_that_cant_be_put_up_is_a_line(self):
        self.card.side_effect = android.AndroidError("timed out")
        self.arrives("Acme")
        self.triage("top")
        self.assertEqual(len(self.pages()), 1)

    def test_a_post_never_judged_becomes_a_line_after_three_tries(self):
        self.arrives("Acme and the long answer")
        for _ in range(2):
            self.triage(None)
            self.assertEqual(summaries._load("secretary")["pending"], [])
        self.triage(None)
        self.assertTrue(self.pages()[0][1].endswith("📰 Blind · Acme and the long answer"))
        self.assertEqual(secretary._read(secretary.QUEUE), [])

    def test_lines_outlive_a_failure_later_in_the_same_run(self):
        self.arrives("Acme")
        self.live.side_effect = [[], android.AndroidError("timed out")]
        with self.assertRaises(android.AndroidError):
            self.triage("summary")
        self.live.side_effect = None
        self.arrives("Later")
        self.triage("summary")
        self.assertEqual(self.pages()[0][1].count("•"), 2)

    def test_one_the_swipe_misses_is_snoozed_else_tried_again(self):
        self.arrives("Acme")
        self.live.return_value = [{"key": "key Acme"}]
        self.snooze.return_value = False
        with mock.patch.object(actions.chat_cards, "retry_later") as retry:
            self.triage("clear")
        self.snooze.assert_called_once_with("key Acme")
        retry.assert_called_once_with("key Acme")


if __name__ == "__main__":
    unittest.main()
