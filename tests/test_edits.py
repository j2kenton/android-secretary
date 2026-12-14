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


def chat(rows, box=""):
    return ('<?xml version="1.0"?><hierarchy rotation="0"><node ' + WA + ' text="">'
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
        self.assertEqual(next(iter(pending.values()))["suggested"], "will do!")


if __name__ == "__main__":
    unittest.main()
