"""The snooze that fits the time a message gives (owner, 2026-12-30: "I ask them something, and they say a time. The
snooze is after that time"). Every name and message here is made up."""

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from automations import actions, android, groups, mail_review, memory, reminders, said, secretary
from automations.actions import cards, chat_cards
from automations.claude import Answer

WED = datetime(2026, 12, 30, 17, 0)               # a Wednesday, 17:00
THU, FRI, SAT = datetime(2026, 12, 31), datetime(2027, 1, 1), datetime(2027, 1, 2)


def when(at, words, kind="from"):
    return {"at": at, "kind": kind, "words": words}


def shabbat(test):
    p = mock.patch.object(reminders.quiet, "_shabbat_place", return_value=(32.08, 34.78))     # a test location
    p.start()
    test.addCleanup(p.stop)


class Read(unittest.TestCase):
    """The assistant's answer is used only when the message bears it out."""

    def ok(self, text, answer, at, sent=WED, around=""):
        got = said.read(answer, text, sent, around)
        self.assertEqual((got or {}).get("at"), at, text)

    def no(self, text, answer, sent=WED, around=""):
        self.assertIsNone(said.read(answer, text, sent, around), text)

    def test_english(self):
        self.ok("Call me at 8", when("2026-12-30T20:00", "at 8"), "2026-12-30T20:00")
        self.ok("Free after 7:30 pm", when("2026-12-30T19:30", "after 7:30 pm"), "2026-12-30T19:30")
        self.ok("Tomorrow after 4 works", when("2026-12-31T16:00", "Tomorrow after 4"), "2026-12-31T16:00")
        self.ok("half past 8 is good", when("2026-12-30T20:30", "half past 8"), "2026-12-30T20:30")
        self.ok("Let's say quarter to nine", when("2026-12-30T20:45", "quarter to nine"), "2026-12-30T20:45")
        self.ok("Can we talk at eight?", when("2026-12-30T20:00", "at eight", "starts"), "2026-12-30T20:00")
        self.ok("Home at one", when("2026-12-30T13:00", "at one"), "2026-12-30T13:00", datetime(2026, 12, 30, 9))
        self.ok("Between 5 and 7 tomorrow", when("2026-12-31T17:00", "Between 5 and 7 tomorrow"), "2026-12-31T17:00")
        self.ok("Not 5, 6", when("2026-12-30T18:00", "Not 5, 6"), "2026-12-30T18:00")
        self.ok("Monday 4/1 at 9:15", when("2027-01-04T09:15", "Monday 4/1 at 9:15", "starts"), "2027-01-04T09:15")
        self.ok("Jan 14 at 10", when("2027-01-14T10:00", "Jan 14 at 10", "starts"), "2027-01-14T10:00")

    def test_hebrew(self):
        self.ok("תתקשר אליי ב-8", when("2026-12-30T20:00", "ב-8"), "2026-12-30T20:00")
        self.ok("אני פנויה מחר אחרי 4", when("2026-12-31T16:00", "מחר אחרי 4"), "2026-12-31T16:00")
        self.ok("בשמונה וחצי בערב", when("2026-12-30T20:30", "בשמונה וחצי בערב"), "2026-12-30T20:30")
        self.ok("רבע ל-9", when("2026-12-30T20:45", "רבע ל-9"), "2026-12-30T20:45")
        self.ok("ביום שני בשבע בערב", when("2027-01-04T19:00", "ביום שני בשבע בערב", "starts"), "2027-01-04T19:00")
        self.ok("אפשר באחת עשרה מחר", when("2026-12-31T11:00", "באחת עשרה מחר"), "2026-12-31T11:00")
        self.ok("\u200fעד 21:30 תשלחי לי\u200f", when("2026-12-30T21:30", "עד 21:30", "ready"), "2026-12-30T21:30")

    def test_how_long_from_when_it_was_sent(self):
        sent = datetime(2026, 12, 30, 17, 3)
        self.ok("in half an hour", when("2026-12-30T17:33", "in half an hour"), "2026-12-30T17:33", sent)
        self.ok("בעוד חצי שעה", when("2026-12-30T17:37", "בעוד חצי שעה"), "2026-12-30T17:33", sent)   # counted late: put right
        self.ok("give me 20 min", when("2026-12-30T17:23", "20 min"), "2026-12-30T17:23", sent)
        self.ok("עוד שעתיים אני בבית", when("2026-12-30T19:03", "עוד שעתיים"), "2026-12-30T19:03", sent)
        self.ok("back in an hour and a half", when("2026-12-30T18:33", "an hour and a half"), "2026-12-30T18:33", sent)
        self.no("back in an hour", when("2026-12-30T21:00", "in an hour"), sent)
        self.no("ok", when("2026-12-30T17:20", "in 20 minutes"), sent, "[12-29 10:00] me: in 20 minutes")   # from yesterday

    def test_a_part_of_the_day_or_a_day_alone(self):
        self.ok("I'll check tomorrow morning", when("2026-12-31T08:00", "tomorrow morning"), "2026-12-31T09:00")
        self.ok("אעדכן מחר בבוקר", when("2026-12-31T09:00", "מחר בבוקר"), "2026-12-31T09:00")
        self.ok("אחרי הצהריים מחר", when("2026-12-31T15:00", "אחרי הצהריים מחר"), "2026-12-31T15:00")
        self.ok("I'll know on Sunday", when("2027-01-03T09:00", "on Sunday"), "2027-01-03T09:00")
        self.no("The trip is on Sunday", when("2027-01-03T09:00", "on Sunday", "starts"))
        self.no("later", when("2026-12-30T20:00", "later"))

    def test_an_answer_read_with_the_question(self):
        asked = "[12-30 16:50] me: when are you free tomorrow?"
        self.ok("After 4", when("2026-12-31T16:00", "After 4"), "2026-12-31T16:00", around=asked)
        self.ok("Yes, perfect", when("2026-12-30T20:00", "talk at 8", "starts"), "2026-12-30T20:00",
                around="me: can we talk at 8?")

    def test_what_does_not_hold_up_is_dropped(self):
        self.no("Call me later", when("2026-12-30T20:00", "at 8"))                    # words that aren't there
        self.no("Call me at 8", when("2026-12-30T19:00", "at 8"))                     # another hour
        self.no("Call me at 8", when("2026-12-30T20:15", "at 8"))                     # minutes nobody said
        self.no("Call me at 8", when("2026-12-31T08:00", "at 8"))                     # tomorrow, with no word of it
        self.no("Call me tomorrow at 8", when("2026-12-30T20:00", "tomorrow at 8"))   # not tomorrow
        self.no("8 בערב", when("2026-12-31T08:00", "8 בערב"))                          # the evening
        self.no("ביום שני ב-8", when("2027-01-05T20:00", "ביום שני ב-8"))              # a Tuesday
        self.no("5/1 at 10", when("2027-01-06T10:00", "5/1 at 10"))
        self.no("I waited until 4", when("2026-12-30T16:00", "until 4"))              # over
        self.no("See you at 2", when("2026-12-31T02:00", "at 2"))                     # the middle of the night
        self.no("Call me at 8", {"at": "soon", "kind": "from", "words": "at 8"})
        self.no("Call me at 8", {"at": "2026-12-30T20:00", "kind": "maybe", "words": "at 8"})
        self.no("Call me at 8", "20:00")

    def test_late_at_night_eight_is_the_morning(self):
        late = datetime(2026, 12, 30, 22, 15)
        self.ok("Call me at 8", when("2026-12-31T08:00", "at 8"), "2026-12-31T08:00", late)
        self.ok("Flight lands 05:30 tomorrow", when("2026-12-31T05:30", "05:30 tomorrow", "ready"), "2026-12-31T05:30", late)

    def test_after_shabbat(self):
        fri = datetime(2027, 1, 1, 11, 0)
        self.ok("נדבר אחרי שבת", when("2027-01-02T20:00", "אחרי שבת"), "2027-01-02T20:00", fri)
        shabbat(self)
        got = datetime.fromisoformat(said.read(when("2027-01-02T20:00", 'מוצ"ש'), 'במוצ"ש', fri)["at"])
        self.assertEqual(got, reminders.outside_quiet(datetime(2027, 1, 2, 12)))            # when it's really out
        self.ok("9 after Shabbat", when("2027-01-02T21:00", "9 after Shabbat"), "2027-01-02T21:00", fri)
        self.ok("Before Shabbat, at 2", when("2027-01-01T14:00", "Before Shabbat, at 2", "ready"), "2027-01-01T14:00", fri)


class Buttons(unittest.TestCase):
    def labels(self, at, kind, now=WED):
        return [b[0][2:] for b in reminders.buttons("n", now, said={"at": at, "kind": kind})]

    def test_from_is_never_earlier(self):
        self.assertEqual([b[0] for b in reminders.buttons("n", WED)], ["⏰ Remind me tonight", "⏰ Remind me tomorrow"])   # before
        self.assertEqual(self.labels("2026-12-30T20:00", "from"), ["At 20:00", "Remind me tomorrow"])
        self.assertEqual(self.labels("2026-12-30T17:33", "from"), ["At 17:33", "Remind me tonight"])
        self.assertEqual(self.labels("2026-12-31T16:00", "from"), ["Thu 16:00"])
        self.assertEqual(self.labels("2027-01-14T10:00", "from"), ["14 Jan 10:00"])

    def test_just_before_a_start_and_in_time_for_a_deadline(self):
        self.assertEqual(self.labels("2026-12-30T20:00", "starts")[0], "At 19:45")
        self.assertEqual(self.labels("2026-12-30T17:12", "starts"), ["At 17:07"])
        self.assertEqual(self.labels("2026-12-30T20:00", "ready")[0], "At 19:00")
        self.assertEqual(self.labels("2026-12-30T17:40", "ready")[0], "At 17:25")
        self.assertNotIn("Remind me tomorrow", self.labels("2026-12-30T20:00", "starts"))

    def test_once_it_has_passed_the_usual_ones(self):
        self.assertEqual(self.labels("2026-12-30T16:00", "from"), ["Remind me tonight", "Remind me tomorrow"])

    def test_quiet_time(self):
        shabbat(self)
        fri = datetime(2027, 1, 1, 11, 0)
        out = reminders.outside_quiet(datetime(2027, 1, 2, 12))
        self.assertEqual(self.labels("2027-01-02T11:00", "from", fri)[0], f"Sat {out:%H:%M}")      # moved, and says so
        self.assertFalse([l for l in self.labels("2027-01-02T11:00", "starts", fri) if l.startswith("Sat")])
        self.assertEqual(self.labels("2027-01-01T15:15", "from", fri)[0], "At 15:15")              # before Shabbat is in


class Snooze(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        for p in (mock.patch.object(reminders, "DIR", d), mock.patch.object(reminders, "CARDS", d / "cards.json")):
            p.start()
            self.addCleanup(p.stop)

    def test_every_time_offered_is_taken(self):
        shabbat(self)
        fri = datetime(2027, 1, 1, 11, 0)
        for now, at, kind in ((WED, "2026-12-30T20:00", "from"), (WED, "2026-12-30T20:00", "starts"),
                              (WED, "2026-12-30T17:12", "starts"), (WED, "2026-12-30T17:40", "ready"),
                              (fri, "2027-01-01T15:15", "from"), (fri, "2027-01-02T11:00", "from")):
            s = {"at": at, "kind": kind}
            deadline = None if kind == "from" else said.moment(s)
            for label, cmd in reminders.buttons("n", now, deadline=deadline, starts=kind == "starts", said=s):
                reminders.offer("n", "💬 Dana", "t", [], now=now, deadline=deadline, starts=kind == "starts", said=s)
                due = reminders.snooze("n", cmd.rsplit(" ", 1)[1], now)
                self.assertIsNotNone(due, (at, kind, label))
                if label.startswith("⏰ At"):
                    self.assertEqual(label, f"⏰ At {due:%H:%M}")

    def test_a_time_that_was_not_offered_is_not(self):
        reminders.offer("n", "💬 Dana", "t", [], now=WED, said={"at": "2026-12-30T20:00", "kind": "from"})
        self.assertIsNone(reminders.snooze("n", "2026-12-30T16:00", WED))                       # past


class _Now(datetime):
    at = WED

    @classmethod
    def now(cls, tz=None):
        return cls.at


class Cards(unittest.TestCase):
    """From the message to the card's buttons."""

    def setUp(self):
        d = Path(tempfile.mkdtemp())
        for p in (mock.patch.object(reminders, "DIR", d), mock.patch.object(reminders, "CARDS", d / "cards.json"),
                  mock.patch.object(cards, "datetime", _Now), mock.patch.object(chat_cards, "datetime", _Now),
                  mock.patch.object(actions.triage, "datetime", _Now),
                  mock.patch.object(android, "jid_for", return_value=None),
                  mock.patch.object(android, "contacts", return_value={"Dana": "+972500000000"})):
            p.start()
            self.addCleanup(p.stop)
        self.notify = mock.patch.object(android, "notify").start()
        self.addCleanup(mock.patch.stopall)
        _Now.at = WED

    def record(self, text, w=None, at="2026-12-30 17:00", **kw):
        return {"at": at, "app": "WhatsApp", "package": "com.whatsapp", "title": "Dana", "text": text, "key": "k",
                "summary": "Dana answers", "kind": "reply", "suggestion": "", "reply": "", "event": None,
                **({"when": w} if w else {}), **kw}

    def snoozes(self):
        return [label for label, _ in self.notify.call_args.kwargs["buttons"] if label.startswith("⏰")]

    def test_a_chat_card(self):
        chat_cards.chat_card(self.record("Call me at 8"), {}, {})
        self.assertEqual(self.snoozes(), ["⏰ Remind me tonight", "⏰ Remind me tomorrow"])             # with no time read
        chat_cards.chat_card(self.record("Call me at 8", {"at": "2026-12-30T20:00", "kind": "from"}), {}, {})
        self.assertEqual(self.snoozes(), ["⏰ At 20:00", "⏰ Remind me tomorrow"])

    def test_with_a_reply_to_offer(self):
        r = self.record("Talk at 8?", {"at": "2026-12-30T20:00", "kind": "starts"}, reply="Yes, talk then")
        chat_cards.chat_card(r, {}, {})
        self.assertEqual(self.snoozes()[0], "⏰ At 19:45")

    def test_shown_even_when_the_chat_button_would_take_its_place(self):
        r = self.record("When can you? I'm free after 8", {"at": "2026-12-30T20:00", "kind": "from"},
                        reply="Sure", times=True)
        chat_cards.chat_card(r, {}, {})
        self.assertEqual(self.snoozes(), ["⏰ At 20:00"])
        self.assertEqual(len(self.notify.call_args.kwargs["buttons"]), 3)

    def test_the_chat_goes_on(self):
        chats = {}
        post = lambda *a, **k: (chat_cards.chat_card(self.record(*a, **k), {}, chats), self.snoozes()[:1])[1]
        self.assertEqual(post("At 8", {"at": "2026-12-30T20:00", "kind": "from"}), ["⏰ At 20:00"])
        self.assertEqual(post("Thanks!"), ["⏰ At 20:00"])                                       # it still stands
        self.assertEqual(post("Make it 9", {"at": "2026-12-30T21:00", "kind": "from"}), ["⏰ At 21:00"])
        self.assertEqual(post("Can't today after all", {"kind": "off"}), ["⏰ Remind me tonight"])
        post("At 6", {"at": "2026-12-30T18:00", "kind": "from"})
        _Now.at = datetime(2026, 12, 30, 18, 20)
        self.assertEqual(post("You there?", at="2026-12-30 18:20"), ["⏰ Remind me tonight"])    # 18:00 has passed

    def test_an_old_or_past_deadline_leaves_the_usual_times(self):
        chats = {}
        chat_cards.chat_card(self.record("Sorry I missed you at 15:00"), {}, chats)
        self.assertEqual(self.snoozes()[0], "⏰ Remind me tonight")
        chat_cards.chat_card(self.record("Can you get milk today?", summary="Milk today?"), {}, chats)
        self.assertEqual(self.snoozes()[0], "⏰ Remind me tonight")

    def test_an_event_and_other_cards(self):
        e = {"title": "Call with Dana", "start": "2026-12-30T20:00", "minutes": 30, "location": ""}
        chat_cards.chat_card(self.record("Call at 20:00", kind="schedule", event=e), {}, {})
        self.assertEqual(self.snoozes()[0], "⏰ At 19:45")
        chat_cards.chat_card(self.record("Clinic 20:00", kind="schedule", event={**e, "location": "Clinic"}), {}, {})
        self.assertEqual(self.snoozes()[0], "⏰ At 19:00")
        r = self.record("Send it by 9 tonight", {"at": "2026-12-30T21:00", "kind": "ready"}, app="Forum",
                        package="com.example.forum", kind="act_now", suggestion="Send the form")
        actions.triage.secretary_card(r, {})
        self.assertEqual(self.snoozes()[0], "⏰ At 20:00")
        actions.triage.matter_card("The form", [r], {}, {})
        self.assertEqual(self.snoozes()[0], "⏰ At 20:00")

    def test_a_calendar_reminder_is_a_start(self):
        r = self.record("20:00 – 20:30", {"at": "2026-12-30T20:00", "kind": "from"}, app="Calendar", title="Call with Dana",
                        package="com.google.android.calendar", kind="act_now")
        actions.triage.matter_card("📅 Call with Dana", [r], {}, {})
        self.assertEqual(self.snoozes()[0], "⏰ At 19:45")

    def test_put_up_again_it_keeps_the_time(self):
        chat_cards.chat_card(self.record("Talk at 8", {"at": "2026-12-30T20:00", "kind": "starts"}), {}, {})
        saved = reminders._load()[chat_cards._chat_nid(self.record(""))]
        _Now.at = datetime(2026, 12, 30, 19, 45)
        actions.mail_cards._bring_back({"nid": "n", **saved}, mark=True)
        self.assertEqual(self.snoozes(), ["⏰ At 19:55"])


class Triage(unittest.TestCase):
    def test_read_in_the_call_that_already_runs(self):
        d = Path(tempfile.mkdtemp())
        rows = [{"at": "2026-12-30 16:50", "text": "When are you free tomorrow?"}, {"at": "2026-12-30 17:00", "text": "After 4"}]
        queue = d / "queue.jsonl"
        queue.write_text("".join(json.dumps({"app": "WhatsApp", "package": "com.whatsapp", "title": "Dana", "key": "k", **r})
                                 + "\n" for r in rows))
        line = {"summary": "s", "kind": "reply", "suggestion": ""}
        ans = Answer("\n".join(json.dumps(x) for x in (
            {"i": 0, **line, "when": when("2026-12-30T23:00", "at 11")},                                  # not in it
            {"i": 1, **line, "when": when("2026-12-31T16:00", "After 4")})), [], "")
        with mock.patch.multiple(secretary, DIR=d, QUEUE=queue, TRIAGED=d / "triaged.jsonl"), \
             mock.patch.object(secretary, "_contacts", return_value=set()), \
             mock.patch.object(memory, "history", return_value=[]), mock.patch.object(memory, "note", return_value=""), \
             mock.patch.object(secretary, "remember"), \
             mock.patch.object(secretary.claude, "ask", return_value=ans) as ask:
            first, second = secretary.triage([], chat_of=lambda r: "c")
        ask.assert_called_once()
        self.assertIn('"at": "2026-12-30 17:00"', ask.call_args.args[0])
        self.assertIn('"kind": "from" | "starts" | "ready" | "off"', ask.call_args.args[0])
        self.assertNotIn("when", first)
        self.assertEqual(second["when"], {"at": "2026-12-31T16:00", "kind": "from"})       # the words aren't kept


class Groups(unittest.TestCase):
    def test_a_group_post(self):
        d = Path(tempfile.mkdtemp())
        messages = d / "messages.jsonl"
        messages.write_text(json.dumps({"at": "2026-12-30 17:00", "group": "Class", "sender": "Dana",
                                        "text": "נא לשלוח את הטופס עד 9 בערב"}) + "\n")
        ans = Answer(json.dumps({"i": 0, "do": "card", "title": "Form", "line": "Send the form by 21:00", "todo": True,
                                 "when": when("2026-12-30T21:00", "עד 9 בערב", "ready")}), [], "")
        with mock.patch.multiple(groups, DIR=d, MESSAGES=messages, SURFACED=d / "s.jsonl", OFFERS=d / "o.json"), \
             mock.patch.object(groups, "watched", return_value=True), mock.patch.object(groups, "profile_of", return_value="family"), \
             mock.patch.object(groups, "paused_until", return_value=None), mock.patch.object(groups, "remembered", return_value=False), \
             mock.patch.object(groups, "note_of", return_value=""), mock.patch.object(groups, "log"), \
             mock.patch.object(groups.claude, "ask", return_value=ans):
            [r] = groups.digest({"family": "x"})
        self.assertEqual(r["when"], {"at": "2026-12-30T21:00", "kind": "ready"})


class Email(unittest.TestCase):
    def test_counted_from_the_day_it_was_sent(self):
        mid, sent = "abcdef1234567890", datetime(2026, 12, 29, 21, 0)
        doc = {"id": mid, "thread_id": "abcdef1234567891", "label_ids": ["UNREAD"],
               "internal_date": str(int(sent.timestamp() * 1000)),
               "payload": {"mime_type": "text/plain", "body": {"content": "Please answer by tomorrow at 20:00."},
                           "headers": [{"name": "From", "value": "School <school@example.com>"},
                                       {"name": "Subject", "value": "Trip"}]}}
        routes = {"school": {"query": "q", "senders": ["school@example.com"], "description": "d"}}
        for at, kept in (("2026-12-30T20:00", {"at": "2026-12-30T20:00", "kind": "ready"}), ("2026-12-31T20:00", None)):
            decision = {"id": mid, "route": "school", "title": "Trip", "line": "Answer about the trip", "tier": "card",
                        "when": when(at, "by tomorrow at 20:00", "ready")}
            ans = Answer(json.dumps(decision), [], "\n".join(
                json.dumps({"structured_content": x}) for x in ({"emails": [{"id": mid}]}, doc)))
            [row] = mail_review._match_mail(ans, routes, set())
            self.assertEqual(row.get("when"), kept)

    def test_its_card(self):
        row = {"route": "school", "id": "m1", "thread": "t1", "title": "Trip", "line": "Answer about the trip", "session": "",
               "sender": "example.com", "event": None, "when": {"at": "2026-12-30T20:00", "kind": "ready"}}
        _Now.at = WED
        with mock.patch.object(mail_review, "scan", side_effect=lambda c, post, *a: post(row)), \
             mock.patch.object(actions.android, "notifications", return_value=[]), \
             mock.patch.object(actions.mail_cards, "datetime", _Now), \
             mock.patch.object(cards, "_card_with_reminders") as card:
            actions.gmail_review({"test": True}, config={"routes": {"school": {}}})
        self.assertEqual(card.call_args.kwargs["said"], row["when"])


class Proposal(unittest.TestCase):
    def test_no_snooze_past_the_time_it_is_about(self):
        p = {"id": "p1", "kind": "calendar_add", "title": "Add the lesson?", "why": "Dana wrote", "name": "Lesson",
             "start": "2026-12-30T18:30", "end": "2026-12-30T19:00", "calendar": "Family"}
        _Now.at = WED
        with mock.patch.object(actions.plans, "datetime", _Now), mock.patch.object(cards, "datetime", _Now), \
             mock.patch.object(android, "notify") as notify:
            actions.proposal_card(p)
        self.assertEqual([b[0] for b in notify.call_args.kwargs["buttons"] if b[0].startswith("⏰")], ["⏰ At 18:15"])


if __name__ == "__main__":
    unittest.main()
