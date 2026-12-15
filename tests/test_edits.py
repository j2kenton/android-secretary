"""Learning from the owner's edits (owner, 2026-12-14): after "✏️ Open with reply", what they really send in
that chat is kept next to the suggestion; a clear pattern becomes a habit only once they say yes."""

import json
import tempfile
import shutil
import subprocess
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
        return edits.watch(token, dump=lambda: next(shots, ""), sleep=lambda s: None, clock=clock,
                           events=lambda: None)          # events unavailable: the polling fallback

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
        edits.watch(cmd.split("edit-watch ")[1].split()[0], dump=lambda: looks.append(1) or before, events=lambda: "ERR",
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
        with mock.patch.object(actions.chat_cards, "_chat_jid", return_value="972500000000@s.whatsapp.net"), \
             mock.patch.object(actions.chat_cards, "_learn_jid"), \
             mock.patch.object(actions.cards, "_card_with_reminders") as card:
            actions.whatsapp_reply_card(r, {})
        cmd = dict(card.call_args.args[3])["✏️ Open with reply"]
        self.assertIn("edit-watch", cmd)
        self.assertIn("nohup", cmd)
        pending = json.loads(edits.PENDING.read_text())
        watch = [v for v in pending.values() if "suggested" in v]
        self.assertEqual(watch[0]["suggested"], "will do!")
        self.assertTrue(watch[0]["key"].startswith("person-"))
        self.assertIn("chat-read", dict(card.call_args.args[3])["💬 Open chat"])     # opening it reads it once too

    def test_tapping_the_card_itself_reads_the_chat_too(self):
        """Owner, 2026-12-14: tapping the card (not a button) should let the secretary read the chat."""
        r = {"title": "James", "text": "Pray for me", "summary": "James asks for prayers", "reply": "will do!", "package": "com.whatsapp"}
        with mock.patch.object(actions.chat_cards, "_chat_jid", return_value="972500000000@s.whatsapp.net"), \
             mock.patch.object(actions.chat_cards, "_learn_jid"), mock.patch.object(actions.chat_cards, "_contacts", return_value={}), \
             mock.patch.object(actions.android, "notify") as notify:
            actions.whatsapp_reply_card(r, {})
        self.assertIn("chat-read", notify.call_args.kwargs["on_tap"])


def ev(kind, pkg="com.whatsapp", cls="android.widget.EditText", text="", before="", removed=0, desc="null"):
    return (f"12-14 11:24:36.918 EventType: {kind}; EventTime: 1; PackageName: {pkg}; MovementGranularity: 0; "
            f"Action: 0; ContentChangeTypes: []; WindowChangeTypes: []; TextChangeTypes: [] [ ClassName: {cls}; "
            f"Text: [{text}]; ContentDescription: {desc}; ItemCount: -1; CurrentItemIndex: -1; Enabled: true; "
            f"Password: false; BeforeText: {before}; FromIndex: 0; ToIndex: -1; AddedCount: 1; "
            f"RemovedCount: {removed}; ParcelableData: null ]; recordCount: 0")


@unittest.skipUnless(shutil.which("awk"), "needs awk")
class EventTests(unittest.TestCase):
    """Owner, 2026-12-14: follow changes as they happen (a quick edit and send can take under 6 seconds)."""
    def run_awk(self, lines):
        return subprocess.run(["awk", edits.EVENTS_AWK], input="\n".join(lines) + "\n", capture_output=True,
                              text=True, check=True).stdout

    def test_only_the_box_gets_through_and_a_send_is_seen(self):
        out = self.run_awk([
            ev("TYPE_WINDOW_STATE_CHANGED", cls="com.whatsapp.Conversation"),
            ev("TYPE_VIEW_TEXT_CHANGED", cls="android.widget.TextView", text="a private message"),
            ev("TYPE_VIEW_TEXT_CHANGED", text="will do!", before="will do! hope it all goes well", removed=22),
            ev("TYPE_VIEW_TEXT_CHANGED", text="will do! good luck", before="will do!"),
            ev("TYPE_VIEW_CLICKED", cls="android.widget.ImageButton", desc="Send"),
            ev("TYPE_VIEW_TEXT_CHANGED", text="", before="will do! good luck", removed=18),
            ev("TYPE_VIEW_TEXT_CHANGED", text="never seen"),
        ])
        self.assertNotIn("private", out)
        self.assertNotIn("never seen", out)
        self.assertEqual(edits.parse_events(out), ("sent", "will do! good luck"))

    def test_clearing_the_box_to_retype_is_not_a_send(self):
        out = self.run_awk([
            ev("TYPE_VIEW_TEXT_CHANGED", text="", before="will do! hope it all goes well", removed=30),
            ev("TYPE_VIEW_TEXT_CHANGED", text="what time?", before=""),
            ev("TYPE_WINDOW_STATE_CHANGED", pkg="com.google.android.apps.nexuslauncher", cls="x"),
        ])
        self.assertEqual(edits.parse_events(out), ("left", "what time?"))

    def test_a_multi_line_message(self):
        out = self.run_awk(ev("TYPE_VIEW_TEXT_CHANGED", text="ok\nand see you there", before="ok\n").split("\n"))
        self.assertEqual(edits.parse_events(out), ("time", "ok\nand see you there"))

    def test_sent_kept_and_the_chat_read_once_after(self):
        token = edits.offer("James", "x", "will do! hope it all goes well", key="person-abc").split("edit-watch ")[1].split()[0]
        looks = []
        out = "\n".join(["T " + ev("TYPE_VIEW_TEXT_CHANGED", text="", before="will do!", removed=8), "SENT"])
        with mock.patch.object(edits, "remember") as rem:
            got = edits.watch(token, dump=lambda: looks.append(1) or "<x/>", sleep=lambda s: None, events=lambda: out)
        self.assertEqual((got["sent"], got["same"], len(looks), rem.call_count), ("will do!", False, 3, 1))

    def test_the_chat_is_read_first_while_they_are_there(self):
        token = edits.offer("James", "x", "will do!", key="person-abc").split("edit-watch ")[1].split()[0]
        order = []
        with mock.patch.object(edits, "remember", side_effect=lambda *a: order.append("read")):
            edits.watch(token, dump=lambda: chat([row("hi", False)]), sleep=lambda s: None,
                        events=lambda: order.append("events") or "LEFT")
        self.assertEqual(order, ["read", "events"])

    def test_left_quickly_no_screen_read(self):
        token = edits.offer("James", "x", "will do!").split("edit-watch ")[1].split()[0]
        got = edits.watch(token, dump=lambda: "<hierarchy/>", sleep=lambda s: None, events=lambda: "LEFT")
        self.assertIsNone(got)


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

    def test_a_tapped_notification_reads_that_chat_only(self):
        from datetime import datetime
        xml = chat([row("Pray for me", False)], name="James")
        with mock.patch.object(self.memory, "add", return_value=True) as add:
            self.assertEqual(edits.opened(["James", "Shul: Avi"], dump=lambda: xml, sleep=lambda s: None), 1)
            self.assertEqual(add.call_args.args[0][:7], "person-")
            self.assertEqual(edits.opened(["Dana"], dump=lambda: xml, sleep=lambda s: None), 0)   # another chat

    def test_read_chat_waits_for_the_chat_to_open(self):
        token = edits.look("James", "person-abc").split("chat-read ")[1].split()[0]
        shots = iter(["<hierarchy/>", chat([row("ok", True)])])
        self.assertEqual(edits.read_chat(token, dump=lambda: next(shots), sleep=lambda s: None), 1)


if __name__ == "__main__":
    unittest.main()
