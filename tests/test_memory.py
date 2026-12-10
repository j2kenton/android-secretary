"""Chat memory (memory.py): judged, redacted, short-lived when sensitive, folded into notes;
and how the secretary and the group digest use it."""

import json
import os
import shutil
import stat
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from automations import actions, groups, memory, secretary
from automations.claude import Answer, ClaudeError

NOW = datetime(2030, 1, 4, 16, 30)


def answer(*rows):
    return lambda *a, **k: Answer("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), [], "")


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.patch = mock.patch.object(memory, "DIR", self.dir)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        shutil.rmtree(self.dir, True)

    def test_stand_ins_and_empty_messages_are_not_kept(self):
        self.assertFalse(memory.add("c1", "Sam", "Sam", "📷 Photo"))
        self.assertFalse(memory.add("c1", "Sam", "Sam", "3 new messages"))
        self.assertFalse(memory.add("c1", "Sam", "Sam", "  "))
        self.assertTrue(memory.add("c1", "Sam", "Sam", "Working on the VR build", "2030-01-04 10:00"))

    def test_judged_messages_are_kept_redacted_short_lived_or_dropped(self):
        memory.add("c1", "Sam", "Sam", "The game works in VR now", "2030-01-04 10:00")
        memory.add("c1", "Sam", "Sam", "My card is 4580 1234 5678 9012, can you book it?", "2030-01-04 10:01")
        memory.add("c1", "Sam", "Sam", "The doctor says it's my heart", "2030-01-04 10:02")
        memory.add("c1", "Sam", "Sam", "Your code is 123456", "2030-01-04 10:03")
        n = memory.judge(NOW, ask=answer(
            {"i": 0, "keep": "keep", "text": "The game works in VR now"},
            {"i": 1, "keep": "keep", "text": "My card is [private], can you book it?"},
            {"i": 2, "keep": "short", "text": ""},
            {"i": 3, "keep": "none", "text": ""}))
        self.assertEqual(n, 4)
        kept = memory._read(memory.KEPT)
        self.assertEqual([r["level"] for r in kept], ["keep", "keep", "short"])
        self.assertEqual(kept[0]["until"], "2030-03-05 10:00")         # 60 days
        self.assertEqual(kept[2]["until"], "2030-01-06 10:02")         # 2 days
        self.assertNotIn("4580", json.dumps(kept))
        self.assertNotIn("123456", json.dumps(kept))
        self.assertEqual(memory._read(memory.PENDING), [])
        self.assertEqual(memory.history("c1", NOW), [
            "[01-04 10:00] Sam: The game works in VR now",
            "[01-04 10:01] Sam: My card is [private], can you book it?",
            "[01-04 10:02] Sam: The doctor says it's my heart"])
        self.assertEqual(memory.history("other", NOW), [])

    def test_a_keep_text_longer_than_the_message_is_not_trusted(self):
        memory.add("c1", "Sam", "Sam", "ok see you", "2030-01-04 10:00")
        memory.judge(NOW, ask=answer({"i": 0, "keep": "keep", "text": "x" * 200}))
        self.assertEqual(memory._read(memory.KEPT)[0]["level"], "short")
        self.assertEqual(memory._read(memory.KEPT)[0]["text"], "ok see you")

    def test_waits_for_a_batch_and_keeps_messages_added_while_judging(self):
        memory.add("c1", "Sam", "Sam", "first", "2030-01-04 16:20")
        calls = []
        self.assertEqual(memory.judge(NOW, ask=lambda *a, **k: calls.append(1)), 0)    # 10 min old: not yet
        self.assertEqual(calls, [])

        def ask(*a, **k):
            memory.add("c1", "Sam", "Sam", "second", "2030-01-04 16:29")   # arrives meanwhile
            return answer({"i": 0, "keep": "keep", "text": "first"})()
        self.assertEqual(memory.judge(NOW, ask=ask, force=True), 1)
        self.assertEqual([r["text"] for r in memory._read(memory.PENDING)], ["second"])

    def test_a_failed_judging_keeps_them_pending_and_unjudged_ones_go_after_two_days(self):
        memory.add("c1", "Sam", "Sam", "hello there friend", "2030-01-01 10:00")

        def fail(*a, **k):
            raise ClaudeError("down")
        self.assertEqual(memory.judge(NOW, ask=fail), 0)
        self.assertEqual(len(memory._read(memory.PENDING)), 1)
        memory.tidy(NOW, ask=fail)
        self.assertEqual(memory._read(memory.PENDING), [])                # never judged in 2 days: gone

    def test_tidy_deletes_what_expired_and_folds_old_kept_messages_into_a_note(self):
        rows = [{"at": "2029-12-20 10:00", "chat": "c1", "name": "Sam", "sender": "Sam",
                 "text": "Building a VR game in Unity, aiming for Steam", "level": "keep", "until": "2030-02-18 10:00"},
                {"at": "2030-01-01 10:00", "chat": "c1", "name": "Sam", "sender": "Sam",
                 "text": "about my diagnosis", "level": "short", "until": "2030-01-03 10:00"},
                {"at": "2030-01-04 10:00", "chat": "c1", "name": "Sam", "sender": "Sam",
                 "text": "multiplayer now?", "level": "keep", "until": "2030-03-05 10:00"}]
        memory._write(memory.KEPT, rows)
        seen = {}
        memory.tidy(NOW, ask=lambda p, *a, **k: seen.update(p=p) or
                    Answer(json.dumps({"chat": "c1", "note": "Building a VR game in Unity for Steam."}), [], ""))
        self.assertIn("Building a VR game", seen["p"])
        self.assertNotIn("diagnosis", seen["p"])                           # sensitive, expired: never folded
        self.assertNotIn("multiplayer", seen["p"])                         # still in the history window
        self.assertEqual(memory.note("c1"), "Building a VR game in Unity for Steam.")
        kept = memory._read(memory.KEPT)
        self.assertEqual([r["text"] for r in kept], ["Building a VR game in Unity, aiming for Steam", "multiplayer now?"])
        self.assertTrue(kept[0]["folded"])
        memory.tidy(NOW, ask=lambda *a, **k: self.fail("once a day"))

    def test_forget_removes_a_chat_entirely(self):
        memory.add("c1", "Sam", "Sam", "hello there", "2030-01-04 10:00")
        memory._save(memory.NOTES, {"c1": {"note": "x", "name": "Sam"}, "c2": {"note": "y", "name": "Dana"}})
        self.assertEqual(memory.forget("sam"), 2)
        self.assertEqual(memory.history("c1", NOW), [])
        self.assertEqual(memory.note("c2"), "y")

    def test_overview_lists_each_chat_and_its_note(self):
        memory.add("c1", "Sam", "Sam", "hello there", "2030-01-04 10:00")
        memory._save(memory.NOTES, {"c1": {"note": "Building a VR game", "name": "Sam"}})
        text = memory.overview()
        self.assertIn("- Sam: 0 kept, 0 sensitive, 1 not judged yet", text)
        self.assertIn("note: Building a VR game", text)

    def test_files_are_readable_by_their_owner_only(self):
        memory.add("c1", "Sam", "Sam", "hello there", "2030-01-04 10:00")
        self.assertEqual(stat.S_IMODE(os.stat(self.dir / memory.PENDING).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.dir).st_mode), 0o700)

    def test_a_group_key_is_its_chat_cards_id(self):
        self.assertEqual(memory.group_key("Book club"),
                         actions._chat_nid({"package": "com.whatsapp", "title": "Book club: Dana"}))

    def test_broadcast_channels_are_not_remembered(self):
        with mock.patch.object(groups, "profile_of", side_effect=lambda g: {"News": "news", "Fam": "family"}.get(g)), \
             mock.patch.object(groups, "paused_until", return_value=""):
            self.assertFalse(groups.remembered("News"))
            self.assertTrue(groups.remembered("Fam"))
            self.assertTrue(groups.remembered("Unknown group"))


class SecretaryMemoryTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.patches = [mock.patch.object(memory, "DIR", self.dir / "m"),
                        mock.patch.object(secretary, "DIR", self.dir),
                        mock.patch.object(secretary, "QUEUE", self.dir / "q.jsonl"),
                        mock.patch.object(secretary, "TRIAGED", self.dir / "t.jsonl"),
                        mock.patch.object(secretary, "_contacts", return_value=set()),
                        mock.patch.object(secretary, "_in_english")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.dir, True)

    def queue(self, *items):
        secretary.QUEUE.write_text("".join(json.dumps({"at": "2030-01-04 16:00", "app": "WhatsApp",
                                                       "package": "com.whatsapp", "key": "", **it}) + "\n"
                                           for it in items))

    def test_a_chat_brings_its_history_and_its_messages_are_remembered_spam_not(self):
        memory.add("person-sam", "Sam", "Sam", "Is the printer working for you?", "2030-01-04 09:00")
        memory._save(memory.NOTES, {"person-sam": {"note": "Sam: printer at home is old", "name": "Sam"}})
        self.queue({"title": "Sam", "text": "for phone or computer?"},
                   {"title": "Promo", "text": "50% off everything"})
        seen = {}
        reply = {"i": 0, "summary": "Sam asks", "kind": "reply", "suggestion": "", "reply": "",
                 "replies": ["Phone", "Computer"]}
        with mock.patch.object(secretary.claude, "ask", side_effect=lambda p, *a, **k: seen.update(p=p) or
                               answer(reply, {"i": 1, "summary": "promo", "kind": "ignore", "suggestion": ""})()):
            records = secretary.triage([], chat_of=lambda r: {"Sam": "person-sam", "Promo": "person-promo"}[r["title"]])
        self.assertIn("Is the printer working for you?", seen["p"])
        self.assertIn("printer at home is old", seen["p"])
        self.assertEqual(records[0]["replies"], ["Phone", "Computer"])
        said = [r["text"] for r in memory._read(memory.PENDING)]
        self.assertEqual(said, ["Is the printer working for you?", "for phone or computer?"])

    def test_options_only_without_a_reply_and_in_the_messages_language(self):
        out = secretary.parse(json.dumps({"i": 0, "kind": "reply", "summary": "s", "suggestion": "",
                                          "reply": "Yes", "replies": ["Yes", "No"]}), 1)
        self.assertNotIn("replies", out[0])
        out = secretary.parse(json.dumps({"i": 0, "kind": "reply", "summary": "s", "suggestion": "",
                                          "reply": "", "replies": ["Same", "Same"]}), 1)
        self.assertNotIn("replies", out[0])
        self.queue({"title": "Sam", "text": "you have the headphones?"})
        bad = {"i": 0, "summary": "s", "kind": "reply", "suggestion": "", "reply": "", "replies": ["כן", "לא"]}
        with mock.patch.object(secretary.claude, "ask", side_effect=answer(bad)):
            records = secretary.triage([], chat_of=lambda r: "person-sam")
        self.assertNotIn("replies", records[0])

    def test_old_chat_words_leave_the_triage_log_summaries_stay(self):
        rows = [{"at": "2029-11-01 10:00", "package": "com.whatsapp", "title": "Sam", "text": "secret plans",
                 "summary": "Sam's plans", "kind": "later", "reply": "ok"},
                {"at": "2029-11-01 10:00", "package": "com.google.android.gm", "title": "Bank", "text": "statement",
                 "summary": "Statement", "kind": "dismiss"},
                {"at": "2030-01-03 10:00", "package": "com.whatsapp", "title": "Sam", "text": "recent",
                 "summary": "recent", "kind": "later"}]
        secretary.TRIAGED.write_text("".join(json.dumps(r) + "\n" for r in rows))
        self.assertEqual(secretary.strip_old_text(now=NOW), 1)
        after = secretary._read(secretary.TRIAGED)
        self.assertEqual([r["text"] for r in after], ["", "statement", "recent"])
        self.assertEqual(after[0]["summary"], "Sam's plans")
        self.assertNotIn("reply", after[0])


class ReplyOptionCardTests(unittest.TestCase):
    def test_two_options_two_buttons_each_typing_its_reply(self):
        r = {"title": "MUM", "text": "you have the headphones?", "summary": "s", "reply": "",
             "replies": ["Yes, I've got them", "No, they're at home"]}
        with mock.patch.object(actions.android, "whatsapp_jids", return_value={"MUM": "447700900123@s.whatsapp.net"}), \
             mock.patch.object(actions.android, "notify") as notify:
            actions.whatsapp_reply_card(r, {})
        buttons = notify.call_args.kwargs["buttons"]
        self.assertEqual([b[0] for b in buttons[:2]], ["✏️ Yes, I've got them", "✏️ No, they're at home"])
        self.assertIn("wa.me/447700900123?text=Yes", buttons[0][1])
        self.assertIn("wa.me/447700900123?text=No", buttons[1][1])
        self.assertIn("Suggested: Yes, I've got them / No, they're at home", notify.call_args.args[1])

    def test_a_long_option_is_shortened_on_its_button_only(self):
        self.assertEqual(actions._label("Sure, I'll check after maariv tonight"), "Sure, I'll check after…")


if __name__ == "__main__":
    unittest.main()
