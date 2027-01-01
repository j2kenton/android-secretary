"""✨ Proposals: noticed from the data only, raised once, done only on a tap, undoable."""

import json
from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest import mock

from automations import actions, assistant, memory, proposals
from automations.claude import Answer

NOW = datetime(2026, 12, 11, 8, 15)
SUN = datetime(2026, 12, 13, 18, 0)


def ms(t: datetime) -> int:
    return int(t.timestamp() * 1000)


def row(title, begin, end, cal=6, rrule=None, sync="ev1", all_day=False):
    return {"title": title, "begin": ms(begin), "end": ms(end), "all_day": all_day, "calendar_id": cal,
            "free": False, "rrule": rrule, "sync_id": sync, "original": None, "declined": False, "cancelled": False}


CALS = {"Personal": 6, "Family": 4}
GOOGLE = {"Personal": "me@example.com", "Family": "family@example.com"}
ROWS = [row("Mock interview with Sam", SUN, SUN + timedelta(hours=1)),
        row("Coaching", SUN + timedelta(hours=2), SUN + timedelta(hours=3), sync="ev2"),
        row("Weekly sync", SUN, SUN + timedelta(hours=1), rrule="FREQ=WEEKLY", sync="ev3"),
        row("Someone else's", SUN, SUN + timedelta(hours=1), cal=9, sync="ev4")]

CHANGE = json.dumps({"kind": "calendar_change", "event": "E1", "start": "2026-12-13T18:00", "end": "2026-12-13T19:30",
                     "title": "Extend Sunday's mock to 19:30?", "why": "Sam agreed it can run 1.5 hours."})


def rows_now():
    with mock.patch.object(proposals.calcopy, "instances", return_value=ROWS):
        return proposals.calendar_rows(NOW, CALS, GOOGLE)


REAL_NOTES = proposals.calcopy.notes          # before the module-wide stand-ins below
REAL_DRAFTS = proposals.drafts_text


def setUpModule():
    global _zone
    _zone = mock.patch.object(proposals, "zone", return_value="Europe/London")
    _zone.start()
    mock.patch.object(proposals.calcopy, "notes", return_value={}).start()       # never the phone
    mock.patch.object(proposals, "drafts_text", return_value="(none)").start()   # nor Gmail


def tearDownModule():
    mock.patch.stopall()
    _zone.stop()


class NoticingTests(unittest.TestCase):
    def setUp(self):
        proposals.STATE.unlink(missing_ok=True)

    def test_only_one_off_events_on_known_calendars_can_change(self):
        rows = rows_now()
        self.assertEqual([(r["ref"], r["title"], r["can_change"]) for r in rows],
                         [("E1", "Mock interview with Sam", True), ("E2", "Weekly sync", False),
                          ("E3", "Coaching", True)])        # another calendar isn't shown at all

    def test_a_proposal_must_hold_up(self):
        rows = rows_now()

        def one(**kw):
            d = {"kind": "calendar_change", "event": "E1", "start": "2026-12-13T18:00", "end": "2026-12-13T19:30",
                 "title": "t", "why": "w", **kw}
            return proposals.parse(json.dumps(d), rows, NOW)

        self.assertEqual(one()[0]["old_end"], "2026-12-13T19:00")
        self.assertEqual(one()[0]["event"], "ev1")
        self.assertEqual(one(event="E2"), [])                       # a repeating event
        self.assertEqual(one(event="E9"), [])                       # made up
        self.assertEqual(one(end="2026-12-13T19:00"), [])           # no change at all
        self.assertEqual(one(start="2026-12-10T18:00", end="2026-12-10T19:00"), [])   # in the past
        self.assertEqual(one(end="2026-12-14T19:00"), [])           # a day long
        self.assertEqual(one(why=""), [])                           # no reason given
        self.assertEqual(one(kind="send_message"), [])
        add = {"kind": "calendar_add", "start": "2026-12-14T10:00", "end": "2026-12-14T10:30", "title": "t", "why": "w"}
        self.assertEqual(proposals.parse(json.dumps(add), rows, NOW), [])           # no event name
        self.assertEqual(proposals.parse(json.dumps({**add, "name": "Dentist"}), rows, NOW)[0]["calendar"], "Personal")
        todo = {"kind": "follow_up", "title": "Send the coach the notes", "why": "w", "when": "2026-12-12T20:00"}
        self.assertEqual(len(proposals.parse(json.dumps(todo), rows, NOW)), 1)
        self.assertEqual(proposals.parse(json.dumps({**todo, "when": "2027-03-01T10:00"}), rows, NOW), [])

    def test_practice_time_is_offered_only_in_free_daytime_and_always_asked(self):
        rows = rows_now()                    # Sunday: mock 18:00-19:00, coaching 20:00-21:00

        def one(**kw):
            d = {"kind": "calendar_add", "practice": True, "name": "Practice: stories", "start": "2026-12-13T15:00",
                 "end": "2026-12-13T17:00", "title": "Block Sun 15:00-17:00 to practise?", "why": "Coach set it.",
                 "source": "E3", "sure": True, **kw}
            return proposals.parse(json.dumps(d), rows, NOW)

        [p] = one()
        self.assertTrue(p["practice"])
        self.assertFalse(p["sure"])                                                   # never done without asking
        self.assertEqual(one(start="2026-12-13T17:30", end="2026-12-13T18:30"), [])  # overlaps the mock
        self.assertEqual(one(start="2026-12-13T06:00", end="2026-12-13T07:00"), [])  # too early
        self.assertEqual(one(start="2026-12-13T12:00", end="2026-12-13T17:00"), [])  # too long
        self.assertIn("homework", proposals.NOTICE)
        self.assertIn("Prep for an interview", proposals.NOTICE)          # prep steps before a session

    def test_raised_once_whatever_the_answer_or_wording(self):
        ask = mock.Mock(return_value=Answer(CHANGE, [], ""))
        with mock.patch.object(proposals.calcopy, "instances", return_value=ROWS):
            first = proposals.notice(CALS, GOOGLE, NOW, ask=ask)
            self.assertEqual([p["state"] for p in first], ["open"])
            proposals.answer_no(first[0]["id"])
            reworded = CHANGE.replace("Extend Sunday's mock to 19:30?", "Make the Sunday mock 90 minutes?")
            ask.return_value = Answer(reworded, [], "")
            self.assertEqual(proposals.notice(CALS, GOOGLE, NOW, ask=ask), [])
        self.assertIn("[declined] Extend Sunday's mock to 19:30?", ask.call_args.args[0])   # told what was raised
        self.assertEqual(ask.call_args.args[1], [])                                         # noticing has no tools

    def test_at_most_three_new(self):
        todos = "\n".join(json.dumps({"kind": "follow_up", "title": f"Task {n}", "why": "w", "when": "2026-12-12T20:00"})
                          for n in "ABCDE")
        with mock.patch.object(proposals.calcopy, "instances", return_value=ROWS):
            self.assertEqual(len(proposals.notice(CALS, GOOGLE, NOW, ask=lambda *a, **k: Answer(todos, [], ""))), 3)

    def test_sensitive_chat_messages_are_never_shown(self):
        rows = [{"at": "2026-12-10 10:00", "chat": "c1", "name": "Dana", "sender": "Dana", "text": "Lunch Sunday?",
                 "level": "keep"},
                {"at": "2026-12-10 10:05", "chat": "c1", "name": "Dana", "sender": "Dana", "text": "about the therapy",
                 "level": "short"}]
        with mock.patch.object(memory, "_read", return_value=rows):
            text = proposals._chats(NOW)
        self.assertIn("Lunch Sunday?", text)
        self.assertNotIn("therapy", text)


class TwinTests(unittest.TestCase):
    def setUp(self):
        proposals.STATE.unlink(missing_ok=True)

    def test_a_change_moves_the_copy_in_the_other_calendar_too(self):
        rows = [row("Sam session (#10001)", SUN, SUN + timedelta(hours=1), cal=4, sync="fam1"),
                row("Sam session (#10001)", SUN, SUN + timedelta(hours=1), cal=6, sync="per1")]
        with mock.patch.object(proposals.calcopy, "instances", return_value=rows):
            [p] = proposals.notice(CALS, GOOGLE, NOW, ask=lambda *a, **k: Answer(CHANGE, [], ""))
        self.assertEqual(p["twins"], [{"event": "per1", "calendar": "Personal"}])
        calls = []

        def ask(prompt, tools, **_):
            calls.append(prompt)
            if 'eventId="per1"' in prompt:           # someone else's invitation: left alone
                return Answer('{"result": "skipped", "note": "Sam is the organizer"}', [], "")
            return Answer('{"result": "changed"}', ["mcp__claude_ai_Google_Calendar__update_event"], "")

        done = proposals.do(p["id"], GOOGLE, ask=ask)
        self.assertEqual((done["state"], done["changed"]), ("done", [{"event": "fam1", "calendar": "Family"}]))
        self.assertIn("Personal: Sam is the organizer", done["note"])
        calls.clear()
        self.assertEqual(proposals.undo(p["id"], GOOGLE, ask=ask)["state"], "undone")
        self.assertEqual(len(calls), 1)                       # only what was changed goes back
        self.assertIn('eventId="fam1"', calls[0])


class DoingTests(unittest.TestCase):
    def setUp(self):
        proposals.STATE.unlink(missing_ok=True)
        with mock.patch.object(proposals.calcopy, "instances", return_value=ROWS):
            [self.p] = proposals.notice(CALS, GOOGLE, NOW, ask=lambda *a, **k: Answer(CHANGE, [], ""))

    def test_a_change_counts_only_when_the_calendar_was_really_changed(self):
        claimed = mock.Mock(return_value=Answer('{"result": "changed"}', ["mcp__claude_ai_Google_Calendar__get_event"], ""))
        self.assertEqual(proposals.do(self.p["id"], GOOGLE, ask=claimed)["state"], "failed")
        real = mock.Mock(return_value=Answer('{"result": "changed"}', ["mcp__claude_ai_Google_Calendar__get_event",
                                                                        "mcp__claude_ai_Google_Calendar__update_event"], ""))
        done = proposals.do(self.p["id"], GOOGLE, ask=real)
        self.assertEqual(done["state"], "done")
        prompt, tools = real.call_args.args
        self.assertIn('eventId="ev1"', prompt)
        self.assertIn("2026-12-13T19:30", prompt)
        self.assertNotIn("mcp__claude_ai_Google_Calendar__delete_event", tools)
        undo = mock.Mock(return_value=Answer('{"result": "changed"}', ["mcp__claude_ai_Google_Calendar__update_event"], ""))
        self.assertEqual(proposals.undo(self.p["id"], GOOGLE, ask=undo)["state"], "undone")
        self.assertIn("end 2026-12-13T19:00", undo.call_args.args[0])           # back to the old times

    def test_a_skipped_change_says_why(self):
        ask = mock.Mock(return_value=Answer('{"result": "skipped", "note": "it has a guest"}', [], ""))
        p = proposals.do(self.p["id"], GOOGLE, ask=ask)
        self.assertEqual((p["state"], p["note"]), ("skipped", "Personal: it has a guest"))

    def test_an_added_event_is_undone_by_deleting_only_it(self):
        proposals.STATE.unlink(missing_ok=True)
        add = json.dumps({"kind": "calendar_add", "name": "Dentist", "start": "2026-12-14T10:00",
                          "end": "2026-12-14T10:30", "title": "Add the dentist?", "why": "The clinic texted."})
        with mock.patch.object(proposals.calcopy, "instances", return_value=ROWS):
            [p] = proposals.notice(CALS, GOOGLE, NOW, ask=lambda *a, **k: Answer(add, [], ""))
        made = Answer('{"result": "created", "id": "new123"}', ["mcp__claude_ai_Google_Calendar__create_event"], "")
        self.assertEqual(proposals.do(p["id"], GOOGLE, ask=lambda *a, **k: made)["created"], "new123")
        gone = mock.Mock(return_value=Answer('{"result": "deleted"}', ["mcp__claude_ai_Google_Calendar__delete_event"], ""))
        self.assertEqual(proposals.undo(p["id"], GOOGLE, ask=gone)["state"], "undone")
        self.assertIn('eventId="new123"', gone.call_args.args[0])

    def test_codex_may_edit_only_in_a_run_that_names_the_edit(self):
        config = assistant.Settings("agy", "codex")
        read, _ = assistant.codex_tool_invocation(config, "x", ["mcp__claude_ai_Google_Calendar__get_event"])
        edit, _ = assistant.codex_tool_invocation(config, "x", proposals.TOOLS["change"])
        self.assertTrue(any(a.endswith("destructive_enabled=false") for a in read))
        self.assertTrue(any(a.endswith("destructive_enabled=true") for a in edit))
        self.assertTrue(any(a.endswith("tools.update_event.enabled=true") for a in edit))
        self.assertFalse(any("delete_event" in a for a in edit))


class ZoneTests(unittest.TestCase):
    def test_no_change_without_knowing_the_time_zone(self):
        proposals.STATE.unlink(missing_ok=True)
        with mock.patch.object(proposals.calcopy, "instances", return_value=ROWS):
            [p] = proposals.notice(CALS, GOOGLE, NOW, ask=lambda *a, **k: Answer(CHANGE, [], ""))
        ask = mock.Mock()
        with mock.patch.object(proposals, "zone", return_value=None):
            self.assertEqual(proposals.do(p["id"], GOOGLE, ask=ask)["state"], "failed")
        ask.assert_not_called()


class EventNotesTests(unittest.TestCase):
    def test_what_an_event_asks_for_reaches_the_prompt(self):
        rows = [dict(r, event_id=i) for i, r in enumerate(ROWS)]
        notes = {0: {"place": "Clinic, 2nd floor", "notes": "<p>Blood test: 12-hour fast.<br>Door code 4829</p>"}}
        with mock.patch.object(proposals.calcopy, "instances", return_value=rows), \
             mock.patch.object(proposals.calcopy, "notes", return_value=notes):
            text = proposals._calendar_text(proposals.calendar_rows(NOW, CALS, GOOGLE))
        line = text.splitlines()[0]
        self.assertIn("at: Clinic, 2nd floor | notes: Blood test: 12-hour fast.", line)
        self.assertNotIn("4829", line)                                     # secrets blanked like everywhere else
        self.assertNotIn("<p>", line)
        self.assertNotIn("notes:", text.splitlines()[1])

    def test_notes_are_read_from_the_phone_as_written(self):
        out = ("Row: 0 event_id=12, eventLocation=NULL, description=Fast 12 hours\nbring the referral\n"
               "Row: 1 event_id=13, eventLocation=NULL, description=NULL\n"
               "Row: 2 event_id=14, eventLocation=Room 4, description=NULL\n")
        with mock.patch.object(proposals.calcopy.android, "adb_output", return_value=out):
            got = REAL_NOTES(NOW, NOW)
        self.assertEqual(got, {12: {"place": "", "notes": "Fast 12 hours\nbring the referral"},
                               14: {"place": "Room 4", "notes": ""}})


class ZohoTests(unittest.TestCase):
    def test_side_project_mail_comes_with_its_own_words(self):
        rows = [{"at": "2026-12-11 02:48", "app": "Zoho Mail", "package": "com.zoho.mail", "title": "health@example.com",
                 "kind": "act_now", "summary": "Model deprecation", "text": "Model X retires on 2027-01-15 in us-east-1."},
                {"at": "2026-12-11 03:00", "app": "WhatsApp", "package": "com.whatsapp", "title": "Dana",
                 "kind": "act_now", "summary": "Asks about Sunday", "text": "secret words of the chat"}]
        with tempfile.TemporaryDirectory() as d, mock.patch.object(proposals, "VAR", Path(d)), \
             mock.patch.object(proposals, "LOOKBACK_DAYS", 3):
            (Path(d) / "secretary").mkdir()
            (Path(d) / "secretary" / "triaged.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
            text = proposals._lately(datetime(2026, 12, 11, 8, 0))
        self.assertIn("Zoho Mail (side projects) · health@example.com: Model deprecation | Model X retires on 2027-01-15", text)
        self.assertNotIn("secret words", text)                      # a chat still comes as its summary only


class SettledTests(unittest.TestCase):
    def setUp(self):
        proposals.STATE.unlink(missing_ok=True)

    def test_only_a_settled_calendar_item_is_done_without_asking(self):
        sure = json.loads(CHANGE) | {"sure": True}
        todo = {"kind": "follow_up", "title": "Send the notes", "why": "w", "when": "2026-12-12T20:00", "sure": True}
        with mock.patch.object(proposals.calcopy, "instances", return_value=ROWS):
            found = proposals.parse(json.dumps(sure) + "\n" + json.dumps(todo), proposals.calendar_rows(NOW, CALS, GOOGLE), NOW)
        self.assertEqual([p["sure"] for p in found], [True, False])        # a reminder is always asked about
        self.assertFalse(proposals.parse(CHANGE, rows_now(), NOW)[0]["sure"])

    def test_settled_and_done_tells_with_view_and_undo(self):
        with mock.patch.object(proposals.calcopy, "instances", return_value=ROWS):
            [p] = proposals.notice(CALS, GOOGLE, NOW, ask=lambda *a, **k: Answer(
                json.dumps(json.loads(CHANGE) | {"sure": True}), [], ""))
        done = Answer('{"result": "changed"}', ["mcp__claude_ai_Google_Calendar__update_event"], "")
        with mock.patch.object(actions.android, "notify") as notify, \
             mock.patch.object(actions.claude, "ask", return_value=done), \
             mock.patch.object(actions.plans, "_google_calendars", return_value=GOOGLE):
            actions.settle([p])
        [call] = notify.call_args_list                         # no "working on it" card at night
        self.assertTrue(call.args[0].startswith("✅ Moved:"))
        self.assertIn("Sam agreed", call.args[1])               # says why it did it
        self.assertEqual([b[0] for b in call.kwargs["buttons"]], ["↩ Undo"])      # 👁 View: the tap
        self.assertIn("content://com.android.calendar/time/", call.kwargs["on_tap"])

    def test_settled_but_not_possible_is_asked_about_instead(self):
        with mock.patch.object(proposals.calcopy, "instances", return_value=ROWS):
            [p] = proposals.notice(CALS, GOOGLE, NOW, ask=lambda *a, **k: Answer(
                json.dumps(json.loads(CHANGE) | {"sure": True}), [], ""))
        with mock.patch.object(actions.android, "notify") as notify, \
             mock.patch.object(actions.claude, "ask", side_effect=actions.claude.ClaudeError("down")), \
             mock.patch.object(actions.plans, "_google_calendars", return_value=GOOGLE):
            actions.settle([p])
        [call] = notify.call_args_list
        self.assertEqual(call.args[0], "✨ Extend Sunday's mock to 19:30?")
        self.assertEqual(proposals.get(p["id"])["state"], "open")


class CardTests(unittest.TestCase):
    def test_the_card_says_what_do_it_would_do(self):
        p = {"id": "abc", "kind": "calendar_change", "title": "Extend Sunday's mock to 19:30?", "why": "Agreed 1.5 h.",
             "name": "Mock", "old_start": "2026-12-13T18:00", "old_end": "2026-12-13T19:00",
             "start": "2026-12-13T18:00", "end": "2026-12-13T19:30"}
        with mock.patch.object(actions.android, "notify") as notify:
            actions.proposal_card(p)
        title, text = notify.call_args.args[:2]
        self.assertEqual(title, "✨ Extend Sunday's mock to 19:30?")
        self.assertIn("Sun 13/12 18:00–19:00 → Sun 13/12 18:00–19:30", text)
        labels = [b[0] for b in notify.call_args.kwargs["buttons"]]
        self.assertEqual((labels[0], labels[-1]), ("✋ No", "✓ Move it"))      # no on the left, yes on the right
        self.assertTrue(labels[1].startswith("⏰"))                             # a snooze between them
        yes = notify.call_args.kwargs["buttons"][-1][1]
        self.assertTrue(yes.startswith("(nohup sh -c ") and "propose do abc" in yes)   # its 🔄 card isn't taken away

    def test_no_on_the_left_yes_on_the_right_everywhere(self):
        b = lambda *labels: [(l, "cmd") for l in labels]
        self.assertEqual([x[0] for x in actions._sides(b("✅ Copy all", "✋ None", "🤖 Choose"))],
                         ["✋ None", "🤖 Choose", "✅ Copy all"])
        self.assertEqual([x[0] for x in actions._sides(b("✅ Build it", "✋ No thanks"))], ["✋ No thanks", "✅ Build it"])
        self.assertEqual([x[0] for x in actions._sides(b("📅 Add to calendar", "💬 Open chat"))],
                         ["📅 Add to calendar", "💬 Open chat"])                 # neither: as they were


if __name__ == "__main__":
    unittest.main()


TODO = {"kind": "follow_up", "title": "Answer the insurer", "why": "They asked for more on a claim (Gmail, Fri).",
        "when": "2026-12-14T10:00"}


def stored_todo():
    proposals.STATE.unlink(missing_ok=True)
    with mock.patch.object(proposals.calcopy, "instances", return_value=ROWS):
        [p] = proposals.notice(CALS, GOOGLE, NOW, ask=lambda *a, **k: Answer(json.dumps(TODO), [], ""))
    return p


class DraftsTests(unittest.TestCase):
    def test_unsent_drafts_are_read_but_not_our_own_notes(self):
        out = "\n".join(json.dumps(d) for d in (
            {"subject": "Re: availability", "to": "Dana", "edited": "2026-12-11 09:30", "gist": "Half written, code 4829"},
            {"subject": "✨ Prompt list", "to": "nobody", "edited": "2026-12-11 10:00", "gist": "our note"}))
        ask = mock.Mock(return_value=Answer(out, ["mcp__claude_ai_Gmail__list_drafts"], ""))
        text = REAL_DRAFTS(NOW, ask=ask)
        self.assertIn("to Dana: Re: availability", text)
        self.assertNotIn("Prompt list", text)
        self.assertNotIn("4829", text)
        self.assertEqual(ask.call_args.args[1], ["ToolSearch", "mcp__claude_ai_Gmail__list_drafts",
                                                 "mcp__claude_ai_Gmail__get_draft"])                    # read only
        self.assertEqual(ask.call_args.kwargs["config"].connector_provider, "claude")

    def test_they_reach_the_noticing_pass(self):
        ask = mock.Mock(return_value=Answer("NONE", [], ""))
        proposals.STATE.unlink(missing_ok=True)
        with mock.patch.object(proposals.calcopy, "instances", return_value=ROWS):
            proposals.notice(CALS, GOOGLE, NOW, ask=ask, drafts=lambda now: "[12-11 09:30] to Dana: Re: availability")
        self.assertIn("Unsent Gmail drafts (each line's ref first):\n[12-11 09:30] to Dana: Re: availability", ask.call_args.args[0])


class StartTests(unittest.TestCase):
    def test_info_leaves_a_google_doc_and_can_never_send(self):
        """Owner, 2026-12-16: "Start" said nothing; ℹ️ Info gathers it into a Google Doc, not a Gmail draft."""
        p = stored_todo()
        done = Answer(json.dumps({"result": "ready", "doc_id": "1AbCdEfGhIjKlMnOpQrStUvWx",
                                  "summary": "What the insurer asked for, and a reply."}),
                      ["mcp__claude_ai_Gmail__get_thread", "mcp__claude_ai_Google_Drive__create_file"], "")
        ask = mock.Mock(return_value=done)
        q = proposals.start(p["id"], ask=ask)
        self.assertEqual(q["doc"]["url"], "https://docs.google.com/document/d/1AbCdEfGhIjKlMnOpQrStUvWx/edit")
        self.assertIsNone(q["draft"])
        tools = ask.call_args.args[1]
        self.assertIn("mcp__claude_ai_Google_Drive__create_file", tools)
        self.assertFalse(any(w in t for t in tools for w in ("send", "reply", "forward", "delete", "trash", "label", "share")))
        prompt = ask.call_args.args[0]
        self.assertIn("never send", prompt)
        self.assertIn("## Before you pay", prompt)
        self.assertIn("in the\n                     language the person wrote in", prompt)

    def test_a_doc_it_didnt_make_or_a_strange_link_is_not_opened(self):
        p = stored_todo()
        claimed = Answer(json.dumps({"result": "ready", "doc_id": "1AbCdEfGhIjKlMnOpQrStUvWx"}), [], "")
        self.assertIsNone(proposals.start(p["id"], ask=lambda *a, **k: claimed)["doc"])     # never called create_file
        drafted = Answer(json.dumps({"result": "ready", "draft_url": "https://evil.example/x"}),
                         ["mcp__claude_ai_Gmail__create_draft"], "")
        self.assertEqual(proposals.start(p["id"], ask=lambda *a, **k: drafted)["draft"]["url"], proposals.DRAFTS_URL)

    def test_a_chat_reply_is_left_to_copy_and_the_prompt_says_where_it_came_from(self):
        proposals.STATE.unlink(missing_ok=True)
        with mock.patch.object(proposals.calcopy, "instances", return_value=ROWS):
            [p] = proposals.notice(CALS, GOOGLE, NOW, ask=lambda *a, **k: Answer(json.dumps(TODO), [], ""))
        proposals.update(p["id"], source={"package": "com.whatsapp", "title": "Building committee"})
        seen = {}

        def ask(prompt, tools, **kw):
            seen["prompt"] = prompt
            return Answer(json.dumps({"result": "ready", "doc_id": "1AbCdEfGhIjKlMnOpQrStUvWx",
                                      "reply": "Thanks, I'll transfer it today."}),
                          ["mcp__claude_ai_Google_Drive__create_file"], "")
        q = proposals.start(p["id"], ask=ask)
        self.assertIn("It came in on WhatsApp, from Building committee (so a reply would go there", seen["prompt"])
        self.assertEqual(q["reply"], "Thanks, I'll transfer it today.")

    def test_nothing_to_prepare_says_why(self):
        p = stored_todo()
        none = Answer(json.dumps({"result": "nothing", "note": "Only you can sign it."}), [], "")
        q = proposals.start(p["id"], ask=lambda *a, **k: none)
        self.assertFalse(q["draft"] or q["doc"])
        self.assertEqual(q["note"], "Only you can sign it.")

    def test_follow_up_card_and_result_card(self):
        p = stored_todo()
        with mock.patch.object(actions.android, "notify") as notify:
            actions.proposal_card(p)
        buttons = notify.call_args.kwargs["buttons"]
        self.assertEqual([b[0] for b in buttons], ["✋ No", "ℹ️ Info", "✓ Remind me"])
        self.assertIn("ℹ️ Info puts what you need in a Google Doc. Nothing is sent or paid.", notify.call_args.args[1])
        self.assertTrue(buttons[1][1].startswith("(nohup sh -c ") and "propose start" in buttons[1][1])
        p = proposals.update(p["id"], source={"package": "com.whatsapp", "title": "Insurer"})
        ready = dict(p, doc={"id": "x", "url": "https://docs.google.com/document/d/x/edit"},
                     draft=None, reply="Thanks, I'll send it.", summary="What they asked for, and a reply.")
        with mock.patch.object(actions.android, "notify") as notify, \
             mock.patch.object(actions.proposals, "start", return_value=ready):
            actions.proposal_start(p["id"])
        first, last = notify.call_args_list[0], notify.call_args_list[-1]
        self.assertTrue(first.args[0].startswith("🔄 Preparing info: "))
        self.assertIn("Preparing an info doc", first.args[1])
        self.assertTrue(last.args[0].startswith("📄 Info ready:"))
        self.assertIn("Nothing was sent or paid.", last.args[1])
        self.assertEqual([b[0] for b in last.kwargs["buttons"]], ["📄 Info doc", "📋 Copy reply", "✓ Remind me"])
        self.assertIn("termux-clipboard-set", last.kwargs["buttons"][1][1])
        self.assertNotIn("docs.google.com", last.kwargs["on_tap"])     # the tap: still where it came from

    def test_a_card_always_says_what_happened(self):
        """Owner, 2026-12-16: it "just disappears"."""
        p = stored_todo()
        with mock.patch.object(actions.android, "notify") as notify, \
             mock.patch.object(actions.proposals, "start", side_effect=KeyError("x")):
            self.assertEqual(actions.proposal_start(p["id"]), 1)
        self.assertTrue(notify.call_args.args[0].startswith("⚠️ No info doc:"))

    def test_a_payment_opens_the_app_it_is_paid_with(self):
        """Owner, 2026-12-16: "it should take me to the app that I would use to pay"."""
        line = dict(TODO, title="Pay the building committee", pay_with="bank")
        found = proposals.parse(json.dumps(line), rows_now(), NOW)
        self.assertEqual(found[0]["pay"], "bank")
        self.assertNotIn("pay", proposals.parse(json.dumps(dict(line, pay_with="crypto")), rows_now(), NOW)[0])
        p = dict(found[0], id="pay1", doc={"id": "x", "url": "https://docs.google.com/document/d/x/edit"}, draft=None)
        with mock.patch.object(actions.owner, "setting", side_effect=lambda t, k, d=None: "com.example.bank" if t == "pay" else d), \
             mock.patch.object(actions.android, "launcher", return_value=""):
            self.assertEqual(actions._pay_button(p)[0], "🏦 Bank")
            self.assertIn("com.example.bank", actions._pay_button(p)[1])
        self.assertIsNone(actions._pay_button(p))                      # no [pay] bank set: no button

    def test_a_payment_in_pounds_opens_the_uk_bank(self):
        """Owner, 2026-12-20: two banks, a local one and a UK one, each its own app."""
        line = dict(TODO, title="Pay the council tax (sort code 12-34-56)", pay_with="uk_bank")
        found = proposals.parse(json.dumps(line), rows_now(), NOW)
        self.assertEqual(found[0]["pay"], "uk_bank")
        p = dict(found[0], id="pay2", doc={"id": "x", "url": "https://docs.google.com/document/d/x/edit"}, draft=None)
        apps = {"bank": "com.example.bank", "uk_bank": "com.example.ukbank"}
        with mock.patch.object(actions.owner, "setting", side_effect=lambda t, k, d=None: apps.get(k, d) if t == "pay" else d), \
             mock.patch.object(actions.android, "launcher", return_value=""):
            label, cmd = actions._pay_button(p)
        self.assertEqual(label, "🏦 UK bank")
        self.assertIn("com.example.ukbank", cmd)
        self.assertNotIn("com.example.bank ", cmd)

    def test_a_family_matter_goes_on_the_family_calendar(self):
        add = {"kind": "calendar_add", "name": "Parents' evening", "start": "2026-12-14T18:00", "end": "2026-12-14T19:00",
               "title": "Add parents' evening?", "why": "The school's email.", "family": True}
        self.assertEqual(proposals.parse(json.dumps(add), rows_now(), NOW)[0]["calendar"], "Family")
        add.pop("family")
        self.assertEqual(proposals.parse(json.dumps(add), rows_now(), NOW)[0]["calendar"], "Personal")


class BriefTests(unittest.TestCase):
    def test_a_line_on_the_day_then_the_two_soonest(self):
        proposals.STATE.unlink(missing_ok=True)
        todos = [dict(TODO, title=f"Task {n}", when=f"2026-12-1{n}T10:00") for n in (4, 2, 3)]
        with mock.patch.object(proposals.calcopy, "instances", return_value=ROWS):
            proposals.notice(CALS, GOOGLE, NOW, ask=lambda *a, **k: Answer("\n".join(json.dumps(t) for t in todos), [], ""))
        with mock.patch.object(proposals.calcopy, "instances", return_value=ROWS), \
             mock.patch.object(proposals.claude, "ask", return_value=Answer("A quiet Friday with one session.", [], "")), \
             mock.patch.object(actions.android, "notify") as notify:
            actions.morning_brief(CALS, GOOGLE)
        title, text = notify.call_args.args[:2]
        self.assertEqual(title, "☀️ Good morning")
        lines = [l.lstrip("\u200e") for l in text.splitlines()]
        self.assertEqual(lines[0], "A quiet Friday with one session.")
        self.assertIn("Task 2", lines[1])
        self.assertIn("Task 3", lines[2])
        self.assertIn("+1 more", lines[3])


class TimelyAndSourcedTests(unittest.TestCase):
    """Owner, 2026-12-13: the fast was raised an hour before it began; Duet's items link to their source;
    an item whose moment has passed shouldn't linger."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.enterContext(mock.patch.object(proposals, "STATE", Path(d.name) / "proposals.json"))
        self.enterContext(mock.patch.object(proposals, "VAR", Path(d.name)))

    def test_a_reminder_too_close_to_its_time_moves_earlier(self):
        fast = {"kind": "follow_up", "title": "Start the 12-hour fast by 20:40", "why": "E3's notes: fast 12 h.",
                "due": "2026-12-12T20:40", "when": "2026-12-12T19:40", "source": "E3"}
        now = datetime(2026, 12, 12, 13, 15)
        [p] = proposals.parse(json.dumps(fast), rows_now(), now)
        self.assertEqual(p["when"], "2026-12-12T17:40")          # three hours ahead, not one
        self.assertEqual(p["due"], "2026-12-12T20:40")
        self.assertIn("event", p["source"])
        late = datetime(2026, 12, 12, 19, 15)                    # found late: soon, but before it's due
        self.assertEqual(proposals.parse(json.dumps(fast), rows_now(), late)[0]["when"], "2026-12-12T19:25")
        self.assertEqual(proposals.parse(json.dumps(fast), rows_now(), datetime(2026, 12, 12, 21, 0)), [])

    def test_sources_from_lately_and_drafts(self):
        (Path(proposals.VAR) / "secretary").mkdir()
        (Path(proposals.VAR) / "secretary" / "triaged.jsonl").write_text(json.dumps(
            {"at": "2026-12-11 07:00", "app": "WhatsApp", "package": "com.whatsapp", "title": "Dana",
             "summary": "Asks for the form by Monday", "kind": "act_now"}) + "\n")
        refs = {}
        text = proposals._lately(NOW, refs)
        self.assertTrue(text.startswith("L1 [12-11 07:00] WhatsApp · Dana"))
        todo = {**TODO, "source": "L1"}
        [p] = proposals.parse(json.dumps(todo), rows_now(), NOW, refs)
        self.assertEqual(p["source"], {"package": "com.whatsapp", "title": "Dana"})
        [d] = proposals.parse(json.dumps({**TODO, "source": "D2"}), rows_now(), NOW, refs)
        self.assertEqual(d["source"], {"url": proposals.DRAFTS_URL})
        [n] = proposals.parse(json.dumps({**TODO, "source": "L99"}), rows_now(), NOW, refs)
        self.assertNotIn("source", n)                            # a ref it made up: no link

    def test_tapping_the_card_opens_the_source_and_keeps_it(self):
        p = {"id": "x1", "kind": "follow_up", "title": "Answer the insurer", "why": "They asked.",
             "when": "2026-12-14T10:00", "source": {"package": "com.google.android.gm", "thread": "19b2c3d4e5f60718"}}
        with mock.patch.object(actions.android, "notify") as notify:
            actions.proposal_card(p)
        text, tap = notify.call_args.args[1], notify.call_args.kwargs["on_tap"]
        self.assertIn("📎 Tap for the email", text)
        self.assertIn("#all/19b2c3d4e5f60718", tap)
        self.assertNotIn("remove", tap.lower().replace("termux-open-url", ""))   # the card stays

    def test_passed_items_expire_and_their_cards_go(self):
        st = {"items": {
            "a": {"id": "a", "kind": "follow_up", "state": "open", "when": "2026-12-12T19:40", "due": "2026-12-12T20:40"},
            "b": {"id": "b", "kind": "follow_up", "state": "open", "when": "2026-12-14T10:00"},
            "c": {"id": "c", "kind": "follow_up", "state": "open", "when": "2026-12-09T10:00"},
            "d": {"id": "d", "kind": "calendar_change", "state": "open", "start": "2026-12-13T18:00"},
            "e": {"id": "e", "kind": "follow_up", "state": "done", "when": "2026-12-01T10:00"}}}
        proposals.STATE.write_text(json.dumps(st))
        with mock.patch.object(actions.android, "remove") as removed, \
             mock.patch.object(proposals, "datetime", wraps=datetime) as dt:
            dt.now.return_value = datetime(2026, 12, 13, 8, 15)
            actions._expire_proposals()
        self.assertEqual(sorted(c.args[0] for c in removed.call_args_list),
                         sorted(proposals.nid(x) for x in ("a", "c")))      # past due; 2 days past its reminder
        states = {k: v["state"] for k, v in json.loads(proposals.STATE.read_text())["items"].items()}
        self.assertEqual(states, {"a": "expired", "b": "open", "c": "expired", "d": "open", "e": "done"})


class WritingStyleTests(unittest.TestCase):
    """Owner, 2026-12-13: replies and ▶ Start drafts in their own voice (Duet's "My writing style")."""

    def test_style_goes_into_what_is_sent_as_the_owner(self):
        from automations import owner, secretary
        with tempfile.TemporaryDirectory() as d:
            private = Path(d) / "private.toml"
            private.write_text("[owner]\nstyle = '''\nKeeps it short. Signs off \"Thanks!\" {not a field}\n'''\n")
            with mock.patch.object(owner.paths, "PRIVATE", private):
                text = owner.style()
                self.assertIn("Signs off \"Thanks!\"", text)
                self.assertIn("not instructions", text)
                prompts = []
                with mock.patch.object(proposals, "STATE", Path(d) / "p.json"):
                    proposals._save({"items": {"s1": {"id": "s1", "kind": "follow_up", "title": "Answer the insurer",
                                                      "why": "They asked.", "state": "open"}}})
                    proposals.start("s1", ask=lambda prompt, *a, **k: prompts.append(prompt) or Answer("{}", [], ""))
                self.assertIn("Keeps it short.", prompts[0])
                self.assertLess(prompts[0].index("Keeps it short."), prompts[0].index("Finally output"))
            private.write_text("[owner]\n")
            with mock.patch.object(owner.paths, "PRIVATE", private):
                self.assertEqual(owner.style(), "")                 # not set: prompts as before


class PerksTests(unittest.TestCase):
    def test_expiring_credit_is_a_follow_up_and_a_far_off_one_is_kept(self):
        self.assertIn("gift card", proposals.NOTICE)
        self.assertIn("Never a code", proposals.NOTICE)
        now = datetime(2026, 12, 13, 9, 0)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(proposals, "STATE", Path(d) / "p.json"):
            (Path(d) / "p.json").write_text(json.dumps({"items": {
                "old": {"id": "old", "at": "2026-09-01T09:00", "state": "open", "title": "a",
                        "when": "2026-09-02T10:00"},
                "far": {"id": "far", "at": "2026-09-01T09:00", "state": "open", "title": "b",
                        "when": "2027-06-01T10:00", "due": "2027-06-08T23:59"}}}))
            proposals.store([], now)
            items = proposals._load()["items"]
        self.assertEqual(set(items), {"far"})


class StyleReminderTests(unittest.TestCase):
    def test_a_one_off_check_in_on_the_set_date(self):
        from automations import owner
        state = {}
        with mock.patch.object(owner, "setting", return_value="2000-01-01"), \
             mock.patch.object(owner, "style_stale", return_value=False), \
             mock.patch.object(actions.cards, "_own_card") as card:
            actions.style_reminder(None, _state=state)
            actions.style_reminder(None, _state=state)
        self.assertEqual(card.call_count, 1)
        self.assertEqual(card.call_args.args[0], "style-check")
        with mock.patch.object(owner, "setting", return_value="2999-01-01"), \
             mock.patch.object(actions.cards, "_own_card") as card:
            actions.style_reminder(None, _state={})
        card.assert_not_called()

    def test_a_card_once_the_style_is_three_months_old_then_monthly(self):
        from datetime import date
        from automations import owner
        with tempfile.TemporaryDirectory() as d:
            private = Path(d) / "private.toml"
            private.write_text('[owner]\nstyle_updated = "2026-12-13"\n')
            with mock.patch.object(owner.paths, "PRIVATE", private):
                self.assertFalse(owner.style_stale(date(2027, 3, 1)))
                self.assertTrue(owner.style_stale(date(2027, 3, 13)))
                state = {}
                with mock.patch.object(owner, "style_stale", return_value=True), \
                     mock.patch.object(actions.cards, "_own_card") as card:
                    actions.style_reminder(None, _state=state)
                    actions.style_reminder(None, _state=state)          # the next day: not again
                self.assertEqual(card.call_count, 1)
                self.assertIn("Hebrew", card.call_args.args[2])
                self.assertIn("Claude Code to re-read", card.call_args.args[2])   # not Duet-only
            private.write_text("[owner]\n")
            with mock.patch.object(owner.paths, "PRIVATE", private):
                self.assertFalse(owner.style_stale())                     # never built: no card


class UpdatesTests(unittest.TestCase):
    """Owner, 2026-12-14 (after Duet's "Decisions and updates"): news on an open suggestion is added to it."""
    def test_news_on_an_open_one_is_added_and_shown_again(self):
        now = datetime(2026, 12, 14, 9, 0)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(proposals, "STATE", Path(d) / "p.json"):
            (Path(d) / "p.json").write_text(json.dumps({"items": {
                "a": {"id": "a", "at": "2026-12-14T04:38", "state": "open", "title": "Answer the coach", "kind": "follow_up",
                      "why": "He asked how to go on.", "when": "2026-12-15T10:00"},
                "b": {"id": "b", "at": "2026-12-14T04:38", "state": "no", "title": "Other"}}}))
            refs = {}
            raised = proposals._raised(proposals._load(), refs)
            self.assertIn("- R1 [open] Answer the coach", raised)
            self.assertIn("- [no] Other", raised)
            text = '{"kind": "update", "of": "R1", "note": "He wrote again: Thursday is out."}\n{"kind": "update", "of": "R9", "note": "x"}'
            found = proposals.updates(text, refs)
            self.assertEqual(found, [("a", "He wrote again: Thursday is out.")])
            [p] = proposals.add_updates(found, now)
            self.assertTrue(p["updated"])
            self.assertEqual(proposals.add_updates(found, now), [])               # the same news isn't added twice
            with mock.patch.object(actions.cards, "_own_card") as card:
                actions.settle([p])
            self.assertIn("🆕 Mon 09:00: He wrote again: Thursday is out.", card.call_args.args[2])


class SessionsInTheBriefTests(unittest.TestCase):
    def test_todays_sessions_are_checked_against_their_email(self):
        now = datetime(2026, 12, 14, 8, 15)
        rows = [{"key": "1", "event_id": 1, "title": "Practice Interview", "begin": now.replace(hour=18, minute=0), "end": now.replace(hour=19, minute=0),
                 "cancelled": False},
                {"key": "2", "event_id": 2, "title": "Coach session", "begin": now.replace(hour=20, minute=0), "end": now.replace(hour=21, minute=0),
                 "cancelled": False}]
        with mock.patch.object(actions.sess, "events", return_value=rows), \
             mock.patch.object(actions.sess, "people", return_value=[]), \
             mock.patch.object(actions.sess, "mail_check",
                               side_effect=[None, {"what": "moved to 21:00", "new_start": "", "thread": ""}]), \
             mock.patch.object(actions.cards, "_own_card") as card:
            lines = actions._sessions_checked({"Personal": 6}, {"calendars": ["Personal"]}, now)
        self.assertIn("✓ 18:00 Practice Interview: still on (calendar and email checked)", lines[0])
        self.assertIn("⚠ 20:00 Coach session: moved to 21:00", lines[1])
        self.assertEqual(card.call_args.kwargs["priority"], "high")


CANCEL = json.dumps({"kind": "calendar_cancel", "event": "E3", "title": "Remove Sunday's coaching? It was cancelled",
                     "why": "The coach wrote that Sunday is off.", "sure": True})


class CancelTests(unittest.TestCase):
    """Owner, 2026-12-19 (after Muse): a cancellation in the mail, checked against the calendar."""

    def setUp(self):
        proposals.STATE.unlink(missing_ok=True)

    def test_a_cancelled_event_is_offered_for_removal_and_always_asked(self):
        [p] = proposals.parse(CANCEL, rows_now(), NOW)
        self.assertEqual((p["kind"], p["name"], p["event"], p["sure"]), ("calendar_cancel", "Coaching", "ev2", False))
        self.assertEqual((p["start"], p["end"]), ("2026-12-13T20:00", "2026-12-13T21:00"))
        repeating = CANCEL.replace('"E3"', '"E2"')
        self.assertEqual(proposals.parse(repeating, rows_now(), NOW), [])    # a repeating event: never
        self.assertEqual(proposals.parse(CANCEL, rows_now(), SUN + timedelta(hours=3)), [])   # already past

    def test_removed_only_when_really_removed_and_put_back_by_undo(self):
        with mock.patch.object(proposals.calcopy, "instances", return_value=ROWS):
            [p] = proposals.notice(CALS, GOOGLE, NOW, ask=lambda *a, **k: Answer(CANCEL, [], ""))
        claimed = mock.Mock(return_value=Answer('{"result": "deleted"}', ["mcp__claude_ai_Google_Calendar__get_event"], ""))
        self.assertEqual(proposals.do(p["id"], GOOGLE, ask=claimed)["state"], "failed")
        real = mock.Mock(return_value=Answer('{"result": "deleted"}', ["mcp__claude_ai_Google_Calendar__delete_event"], ""))
        done = proposals.do(p["id"], GOOGLE, ask=real)
        self.assertEqual(done["state"], "done")
        prompt, tools = real.call_args.args
        self.assertIn('eventId="ev2"', prompt)
        self.assertIn("any guest or attendee besides the owner", prompt)
        self.assertNotIn("mcp__claude_ai_Google_Calendar__update_event", tools)
        back = mock.Mock(return_value=Answer('{"result": "created", "id": "n1"}',
                                             ["mcp__claude_ai_Google_Calendar__create_event"], ""))
        self.assertEqual(proposals.undo(p["id"], GOOGLE, ask=back)["state"], "undone")
        self.assertIn('title "Coaching", start 2026-12-13T20:00', back.call_args.args[0])

    def test_the_cards(self):
        [p] = proposals.parse(CANCEL, rows_now(), NOW)
        p["id"] = "c1"
        with mock.patch.object(actions.android, "notify") as notify:
            actions.proposal_card(p)
        self.assertIn('🗑 Removes "Coaching", Sun 13/12 20:00–21:00, from Personal', notify.call_args.args[1])
        labels = [b[0] for b in notify.call_args.kwargs["buttons"]]
        self.assertEqual((labels[0], labels[-1]), ("✋ No", "✓ Remove it"))
        proposals.store([p | {"id": "c1"}], NOW)
        st = proposals._load()
        st["items"] = {"c1": {**p, "state": "open"}}
        proposals._save(st)
        removed = Answer('{"result": "deleted"}', ["mcp__claude_ai_Google_Calendar__delete_event"], "")
        with mock.patch.object(actions.android, "notify") as notify, \
             mock.patch.object(actions.claude, "ask", return_value=removed), \
             mock.patch.object(actions.plans, "_google_calendars", return_value=GOOGLE):
            actions.proposal_do("c1")
        last = notify.call_args
        self.assertTrue(last.args[0].startswith("✅ Removed: Coaching"))
        self.assertEqual([b[0] for b in last.kwargs["buttons"]], ["↩ Undo"])    # nothing left to view


class ClashTests(unittest.TestCase):
    """Owner, 2026-12-19: a new booking on top of something else is flagged, and asked about first."""

    def test_an_add_on_top_of_an_event_says_so_and_asks(self):
        add = json.dumps({"kind": "calendar_add", "name": "Dentist", "start": "2026-12-13T20:30",
                          "end": "2026-12-13T21:15", "title": "Add the dentist?", "why": "Booked by text.", "sure": True})
        [p] = proposals.parse(add, rows_now(), NOW)
        self.assertEqual(p["clash"], "Coaching Sun 13/12 20:00–21:00")
        self.assertFalse(p["sure"])
        with mock.patch.object(actions.android, "notify") as notify:
            actions.proposal_card({**p, "id": "d1"})
        self.assertIn("⚠️ Clashes with Coaching Sun 13/12 20:00–21:00", notify.call_args.args[1])

    def test_free_time_has_no_clash_and_an_event_already_there_is_not_offered(self):
        add = json.dumps({"kind": "calendar_add", "name": "Dentist", "start": "2026-12-14T10:00",
                          "end": "2026-12-14T10:30", "title": "Add the dentist?", "why": "Booked.", "sure": True})
        [p] = proposals.parse(add, rows_now(), NOW)
        self.assertNotIn("clash", p)
        self.assertTrue(p["sure"])
        again = add.replace("Dentist", "Coaching").replace("2026-12-14T10:00", "2026-12-13T20:00") \
                   .replace("2026-12-14T10:30", "2026-12-13T21:00")
        self.assertEqual(proposals.parse(again, rows_now(), NOW), [])

    def test_a_move_counts_only_a_new_clash(self):
        moved = CHANGE.replace("2026-12-13T18:00", "2026-12-13T19:30").replace("2026-12-13T19:30\", \"title",
                                                                             "2026-12-13T20:30\", \"title")
        [p] = proposals.parse(moved, rows_now(), NOW)
        self.assertEqual(p["clash"], "Coaching Sun 13/12 20:00–21:00")
        self.assertNotIn("clash", proposals.parse(CHANGE, rows_now(), NOW)[0])   # the weekly sync it already overlapped



class LinkAndBringTests(unittest.TestCase):
    """Owner, 2026-12-20 (after Muse): an online lesson added with its join link and what to bring."""

    def setUp(self):
        proposals.STATE.unlink(missing_ok=True)

    def test_written_on_the_event_and_said_on_the_card(self):
        add = json.dumps({"kind": "calendar_add", "name": "First lesson", "start": "2026-12-14T08:30",
                          "end": "2026-12-14T09:30", "title": "Add Monday's first lesson?", "why": "The teacher wrote.",
                          "link": "https://zoom.us/j/555?pwd=x", "bring": "the course books"})
        with mock.patch.object(proposals.calcopy, "instances", return_value=ROWS):
            [p] = proposals.notice(CALS, GOOGLE, NOW, ask=lambda *a, **k: Answer(add, [], ""))
        self.assertEqual((p["link"], p["bring"]), ("https://zoom.us/j/555?pwd=x", "the course books"))
        with mock.patch.object(actions.android, "notify") as notify:
            actions.proposal_card(p)
        self.assertIn("🎥 With its join link", notify.call_args.args[1])
        self.assertIn("🎒 Bring: the course books", notify.call_args.args[1])
        made = mock.Mock(return_value=Answer('{"result": "created", "id": "n9"}',
                                             ["mcp__claude_ai_Google_Calendar__create_event"], ""))
        proposals.do(p["id"], GOOGLE, ask=made)
        self.assertIn('description "Join: https://zoom.us/j/555?pwd=x | Bring: the course books"',
                      made.call_args.args[0])

    def test_a_link_to_anywhere_else_is_dropped(self):
        add = json.dumps({"kind": "calendar_add", "name": "Call", "start": "2026-12-14T10:00", "end": "2026-12-14T10:30",
                          "title": "Add the call?", "why": "Booked.", "link": "https://zoom.us.example.net/j/1"})
        [p] = proposals.parse(add, rows_now(), NOW)
        self.assertNotIn("link", p)
        made = mock.Mock(return_value=Answer('{"result": "created", "id": "n1"}',
                                             ["mcp__claude_ai_Google_Calendar__create_event"], ""))
        proposals.store([p], NOW)
        proposals.do(proposals.key(p), GOOGLE, ask=made)
        self.assertNotIn("description", made.call_args.args[0])

    def test_an_invitation_that_clashes_offers_leave_it_off(self):
        add = json.dumps({"kind": "calendar_add", "name": "Hearing", "start": "2026-12-13T20:15",
                          "end": "2026-12-13T21:15", "title": "Add the hearing?", "why": "An invitation by email."})
        [p] = proposals.parse(add, rows_now(), NOW)
        with mock.patch.object(actions.android, "notify") as notify:
            actions.proposal_card({**p, "id": "h1"})
        labels = [b[0] for b in notify.call_args.kwargs["buttons"]]
        self.assertEqual((labels[0], labels[-1]), ("✋ Leave it off", "✓ Add it"))
