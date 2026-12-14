"""Learning from the owner's edits (owner, 2026-12-14): after "✏️ Open with reply", what they really send in
that chat is kept next to the suggestion; a clear pattern becomes a habit only once they say yes."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from automations import actions, claude, edits, owner

WA = 'package="com.whatsapp"'


def row(text, mine):
    status = f'<node resource-id="com.whatsapp:id/status" {WA} text="" />' if mine else ""
    return (f'<node resource-id="com.whatsapp:id/main_layout" {WA} text="">'
            f'<node resource-id="com.whatsapp:id/message_text" {WA} text="{text}" />'
            f'<node resource-id="com.whatsapp:id/date" {WA} text="09:06" />{status}</node>')


def chat(rows, box="", name="James"):
    return ('<?xml version="1.0"?><hierarchy rotation="0"><node ' + WA + ' text="">'
            + f'<node resource-id="com.whatsapp:id/conversation_contact_name" {WA} text="{name}" />'
            + "".join(rows) + f'<node resource-id="com.whatsapp:id/entry" {WA} text="{box}" /></node></hierarchy>')


class ScreenTests(unittest.TestCase):
    def test_their_own_messages_and_the_box(self):
        mine, box = edits.screen(chat([row("Pray for me", False), row("will do!", True)], box="hi"))
        self.assertEqual((mine, box), (["will do!"], "hi"))
        self.assertIsNone(edits.screen('<hierarchy><node package="com.android.systemui" /></hierarchy>'))


class WatchTests(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        for k, v in (("DIR", d), ("PENDING", d / "p.json"), ("LOG", d / "e.jsonl"), ("HABITS", d / "h.json")):
            self.enterContext(mock.patch.object(edits, k, v))

    def run_watch(self, screens, suggested="will do! hope it all goes well"):
        cmd = edits.offer("James", "James asks for prayers", suggested)
        token = cmd.split("edit-watch ")[1].split()[0]
        shots = iter(screens)
        t = [0]
        def clock():
            t[0] += 8
            return t[0]
        return edits.watch(token, dump=lambda: next(shots, ""), sleep=lambda s: None, clock=clock)

    def test_what_they_sent_is_kept_with_the_suggestion(self):
        before = chat([row("old one", True)], box="will do! hope it all goes well")
        after = chat([row("old one", True), row("Amen! good luck today", True)])
        got = self.run_watch([before, before, after])
        self.assertEqual((got["sent"], got["same"]), ("Amen! good luck today", False))
        self.assertEqual(len(edits.pairs()), 1)

    def test_nothing_sent_nothing_kept(self):
        before = chat([row("old one", True)], box="will do! hope it all goes well")
        self.assertIsNone(self.run_watch([before] + ["<hierarchy/>"] * 20))
        self.assertEqual(edits.pairs(), [])

    def test_after_a_minute_unsent_what_they_typed_is_the_direction(self):
        before = chat([row("old one", True)], box="will do! hope it all goes well")
        typing = chat([row("old one", True)], box="what time is it?")
        got = self.run_watch([before] + [typing] * 20)
        self.assertEqual((got["sent"], got.get("unsent")), ("what time is it?", True))

    def test_watched_for_a_minute_at_most(self):
        before = chat([row("old one", True)], box="will do! hope it all goes well")
        looks = []
        cmd = edits.offer("James", "x", "will do! hope it all goes well")
        t = [0]
        def clock():
            t[0] += 1
            return t[0]
        edits.watch(cmd.split("edit-watch ")[1].split()[0], dump=lambda: looks.append(1) or before,
                    sleep=lambda s: t.__setitem__(0, t[0] + s), clock=clock)
        self.assertLessEqual(t[0], 70)

    def test_a_habit_is_used_only_once_confirmed(self):
        for i in range(edits.MIN_NEW):
            edits.record({"chat": "x", "said": "s", "suggested": "sure!"}, f"what time? {i}")
        ans = '{"habit": "Ask a clarifying question before agreeing", "evidence": "8 of 8", "scope": "style"}'
        [h] = edits.review(ask=lambda p: claude.Answer(ans, [], ""))
        self.assertEqual(edits.review(ask=lambda p: claude.Answer(ans, [], "")), [])   # no new pairs since
        self.assertNotIn("clarifying", owner.style())
        edits.answer(h["id"], True)
        self.assertIn("- Ask a clarifying question before agreeing", owner.style())

    def test_the_reply_button_starts_the_watch(self):
        r = {"title": "James", "text": "Pray for me", "summary": "James asks for prayers", "reply": "will do!", "package": "com.whatsapp"}
        with mock.patch.object(actions, "_chat_jid", return_value="972500000000@s.whatsapp.net"), \
             mock.patch.object(actions, "_learn_jid"), \
             mock.patch.object(actions, "_card_with_reminders") as card:
            actions.whatsapp_reply_card(r, {})
        cmd = dict(card.call_args.args[3])["✏️ Open with reply"]
        self.assertIn("edit-watch", cmd)
        self.assertIn("nohup", cmd)
        pending = json.loads(edits.PENDING.read_text())
        watch = [v for v in pending.values() if "suggested" in v]
        self.assertEqual(watch[0]["suggested"], "will do!")
        self.assertTrue(watch[0]["key"].startswith("person-"))
        self.assertIn("chat-read", dict(card.call_args.args[3])["💬 Open chat"])     # opening it reads it once too


class ChatMemoryTests(unittest.TestCase):
    """Owner, 2026-12-14: a chat opened from a card is read once, so the memory has the owner's side too."""
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        for k, v in (("DIR", d), ("PENDING", d / "p.json"), ("LOG", d / "e.jsonl"), ("HABITS", d / "h.json")):
            self.enterContext(mock.patch.object(edits, k, v))
        from automations import memory
        self.memory = memory
        self.enterContext(mock.patch.object(memory, "DIR", d / "memory"))

    def test_both_sides_once_and_only_the_right_chat(self):
        from datetime import datetime
        now = datetime(2026, 12, 14, 10, 0)
        xml = chat([row("Pray for me", False), row("will do! good luck", True)])
        p = {"chat": "James", "key": "person-abc", "group": False}
        self.assertEqual(edits.remember(p, xml, now), 2)
        self.assertEqual(edits.remember(p, xml, now), 0)                       # already there
        lines = self.memory.history("person-abc", now)
        self.assertTrue(any("me: will do! good luck" in l for l in lines))
        self.assertTrue(any("James: Pray for me" in l for l in lines))
        self.assertEqual(edits.remember({**p, "key": "person-x"}, chat([row("hi", True)], name="Dana"), now), 0)

    def test_in_a_group_others_too_named_as_on_screen_or_someone(self):
        from datetime import datetime
        named = row("who's bringing chairs?", False).replace(
            "</node>", f'<node resource-id="com.whatsapp:id/name_in_group_tv" {WA} text="Avi" /></node>')
        xml = chat([named, row("any news?", False), row("I can", True)], name="Shul")
        now = datetime(2026, 12, 14, 10)
        self.assertEqual(edits.remember({"chat": "Shul", "key": "chat-1", "group": True}, xml, now), 3)
        lines = self.memory.history("chat-1", now)
        self.assertTrue(any("Avi: who's bringing chairs?" in l for l in lines))
        self.assertTrue(any("someone: any news?" in l for l in lines))
        self.assertTrue(any("me: I can" in l for l in lines))

    def test_read_chat_waits_for_the_chat_to_open(self):
        token = edits.look("James", "person-abc").split("chat-read ")[1].split()[0]
        shots = iter(["<hierarchy/>", chat([row("ok", True)])])
        self.assertEqual(edits.read_chat(token, dump=lambda: next(shots), sleep=lambda s: None), 1)


if __name__ == "__main__":
    unittest.main()
