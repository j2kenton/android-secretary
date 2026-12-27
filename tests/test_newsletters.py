"""Newsletters under a Gmail label: a few 📚 lines on the morning card, asked
once a day, each newsletter summarised once."""

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from automations import claude, newsletters as nl

CFG = {"label": "@News", "max_lines": 3, "interests": "front-end"}
TOOL = '{"threads":[{"id":"abcdef0000000001","messageCount":1},{"id":"abcdef0000000002","messageCount":1}]}'


def answer(text, tool=TOOL):
    return claude.Answer(text, [], tool)


class NewslettersTests(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp())
        for name, path in (("STATE", root / "nl.json"), ("PRIORITY", root / "priority.json")):
            patch = mock.patch.object(nl, name, path)
            patch.start()
            self.addCleanup(patch.stop)

    def test_lines_once_a_day_and_made_up_threads_dropped(self):
        ans = answer("abcdef0000000001 | Frontend Focus: new browser features\n"
                     "ffffffffffffffff | Made Up: not in the search\nchatter")
        with mock.patch.object(nl.claude, "ask", return_value=ans) as ask:
            first = nl.lines(CFG, datetime(2026, 11, 27, 5, 0))
            again = nl.lines(CFG, datetime(2026, 11, 27, 6, 10))
        self.assertEqual(first, ["📚 Frontend Focus: new browser features"])
        self.assertEqual(again, first)                       # 06:10: the same lines, Claude not asked again
        ask.assert_called_once()
        self.assertIn('label:"@News"', ask.call_args.args[0])

    def test_a_newsletter_seen_yesterday_is_skipped_today(self):
        with mock.patch.object(nl.claude, "ask", return_value=answer("NONE")):
            self.assertEqual(nl.lines(CFG, datetime(2026, 11, 27, 5, 0)), [])
        with mock.patch.object(nl.claude, "ask", return_value=answer(
                "abcdef0000000002 | JavaScript Weekly: imports without a bundler")) as ask:
            out = nl.lines(CFG, datetime(2026, 11, 28, 5, 0))
        self.assertIn("abcdef0000000001", ask.call_args.args[0])   # told to skip what it read yesterday
        self.assertEqual(out, [])                                   # and a line about one of them is dropped

    def test_a_failed_read_marks_nothing_and_is_tried_again(self):
        with mock.patch.object(nl.claude, "ask", side_effect=claude.ClaudeError("down")):
            with self.assertRaises(claude.ClaudeError):
                nl.lines(CFG, datetime(2026, 11, 27, 5, 0))
        with mock.patch.object(nl.claude, "ask", return_value=answer("NONE")) as ask:
            nl.lines(CFG, datetime(2026, 11, 27, 6, 10))
        ask.assert_called_once()

    def test_adding_a_label_preserves_the_existing_labels_cached_summary(self):
        now = datetime(2026, 11, 27, 5)
        nl._save({"day": "2026-11-27", "lines": ["Front-end update"], "seen": {}})
        with mock.patch.object(nl.claude, "ask", return_value=answer(
                "abcdef0000000001 | Tool News: new model launch")) as ask:
            self.assertEqual(nl.lines(CFG, now), ["Front-end update"])
            self.assertEqual(nl.lines({"label": "@Models", "icon": "🤖"}, now),
                             ["🤖 Tool News: new model launch"])
            self.assertEqual(nl.lines(CFG, now), ["Front-end update"])
        ask.assert_called_once()

    def test_priority_posts_one_card_and_summarizes_only_daily_items(self):
        cfg = {**CFG, "priority": True}
        judged = answer("abcdef0000000001 | card | Release notes: breaking change tomorrow\n"
                        "abcdef0000000002 | daily | Tech News: new browser feature\n"
                        "ffffffffffffffff | card | Invented: missing from Gmail")
        post = mock.Mock()
        with mock.patch.object(nl.quiet, "active", return_value=False), \
             mock.patch.object(nl.claude, "ask", return_value=judged) as ask:
            self.assertEqual(nl.check_priority(cfg, post), {"classified": 2, "posted": 1})
            self.assertEqual(nl.check_priority(cfg, post), {"classified": 0, "posted": 0})
            self.assertIn("abcdef0000000001", ask.call_args.args[0])
            self.assertEqual(nl.lines(cfg), ["📚 Tech News: new browser feature"])
            self.assertEqual(ask.call_count, 2)
        post.assert_called_once_with("abcdef0000000001", "Release notes: breaking change tomorrow")

    def test_priority_keeps_unposted_card_when_post_fails(self):
        judged = answer("abcdef0000000001 | card | Release notes: breaking change tomorrow")
        post = mock.Mock(side_effect=[OSError("notify failed"), None])
        with mock.patch.object(nl.quiet, "active", return_value=False), \
             mock.patch.object(nl.claude, "ask", side_effect=[judged, answer("NONE")]):
            with self.assertRaises(OSError):
                nl.check_priority(CFG, post)
            self.assertEqual(nl.check_priority(CFG, post), {"classified": 0, "posted": 1})

    def test_marks_only_unread_messages_in_both_search_and_full_read(self):
        threads = ["abcdef0000000001", "abcdef0000000002"]
        good, unread_reply, search_only, personal = [
            "1a33333333333331", "1a33333333333332", "1a33333333333333", "1a33333333333334"]
        matching = ["Label_123", "UNREAD"]
        tool = "\n".join(json.dumps({"structured_content": payload}) for payload in (
            {"emails": [
                {"id": good, "thread_id": threads[0], "labels": matching},
                {"id": search_only, "thread_id": threads[1], "labels": matching},
                {"id": personal, "thread_id": threads[1], "labels": matching},
            ]},
            {"messages": [
                {"id": good, "thread_id": threads[0], "label_ids": matching, "payload": {"parts": []}},
                {"id": unread_reply, "thread_id": threads[0], "label_ids": ["UNREAD"], "payload": {"parts": []}},
                {"id": personal, "thread_id": threads[1], "label_ids": matching, "payload": {"parts": []}},
            ]},
        ))
        judged = answer(f"{threads[0]} | Frontend Focus: new browser feature\n{threads[1]} | leave", tool)
        with mock.patch.object(nl.claude, "ask", return_value=judged), \
             mock.patch.object(nl, "_mark_messages_read") as mark:
            self.assertEqual(nl.lines({**CFG, "mark_read_label_id": "Label_123"}),
                             ["📚 Frontend Focus: new browser feature"])
        mark.assert_called_once_with([good])

    def test_reads_claudes_gmail_the_same_way(self):
        thread, mid, other = "abcdef0000000001", "1a33333333333331", "1a33333333333332"
        labels = ["Label_123", "UNREAD"]
        out = json.dumps({"threads": [{"id": thread, "messages": [
            {"id": mid, "threadId": thread, "labelIds": labels},
            {"id": other, "threadId": thread, "labelIds": labels}]}]}) + "\n" + json.dumps(
            {"id": thread, "messages": [{"id": mid, "threadId": thread, "labelIds": labels, "plaintextBody": "Hi"},
                                        {"id": other, "threadId": thread, "labelIds": labels}]}, indent=1)
        self.assertEqual(nl._read_label_messages(out, "Label_123"), {thread: [mid]})     # only the one read in full
        self.assertEqual(nl._read_label_messages(out, "Label_9"), {})

    def test_labels_go_through_claude_and_else_codex(self):
        ids = ["1a33333333333331", "1a33333333333332"]
        cfg = nl.assistant.Settings("agy", "claude")
        ok = nl.claude.Answer("DONE", [nl.UPDATE_LABELS] * 2, "")
        with mock.patch.object(nl.assistant, "settings", return_value=cfg), \
             mock.patch.object(nl.claude, "ask", return_value=ok) as ask:
            nl._mark_messages_read(ids)
        ask.assert_called_once()
        self.assertIn('{"messageId": "1a33333333333331", "removeLabelIds": ["UNREAD"]}', ask.call_args.args[0])
        half = nl.claude.Answer("DONE", [nl.UPDATE_LABELS], "")            # said DONE after one of two
        with mock.patch.object(nl.assistant, "settings", return_value=cfg), \
             mock.patch.object(nl.claude, "ask", side_effect=[half, ok]) as ask:
            nl._mark_messages_read(ids)
        self.assertEqual(ask.call_args.args[1], ["gmail_batch_modify_email"])

    def test_priority_marks_read_after_the_card_is_posted(self):
        thread = "abcdef0000000001"
        mid = "1a33333333333331"
        labels = ["Label_123", "UNREAD"]
        tool = "\n".join(json.dumps({"structured_content": payload}) for payload in (
            {"emails": [{"id": mid, "thread_id": thread, "labels": labels}]},
            {"messages": [{"id": mid, "thread_id": thread, "label_ids": labels, "payload": {"parts": []}}]},
        ))
        judged = answer(f"{thread} | card | Tool News: breaking change tomorrow", tool)
        post = mock.Mock(side_effect=[OSError("notification failed"), None])
        with mock.patch.object(nl.quiet, "active", return_value=False), \
             mock.patch.object(nl.claude, "ask", return_value=judged), \
             mock.patch.object(nl, "_mark_messages_read") as mark:
            with self.assertRaises(OSError):
                nl.check_priority({**CFG, "mark_read_label_id": "Label_123"}, post)
            mark.assert_not_called()
            nl.check_priority({**CFG, "mark_read_label_id": "Label_123"}, post)
        mark.assert_called_once_with([mid])

    def test_no_label_no_call(self):
        with mock.patch.object(nl.claude, "ask") as ask:
            self.assertEqual(nl.lines({}), [])
        ask.assert_not_called()


if __name__ == "__main__":
    unittest.main()
