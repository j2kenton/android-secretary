"""🏷 Entries that don't say whose or where: offered only when an email or message really says so, done only on a
tap, put back by undo. Every name, clinic and address here is made up."""

import json
import unittest
from datetime import datetime, timedelta
from unittest import mock

from automations import actions, calendar_copy, calls, claude, memory, proposals, vague
from automations.claude import Answer

NOW = datetime(2026, 12, 10, 8, 15)
SUN = datetime(2026, 12, 13, 17, 0)
CALS = {"Personal": 6, "Family": 4}
GOOGLE = {"Personal": "me@example.com", "Family": "family@example.com"}
MID, THREAD = "1a2b3c4d5e6f7a8b", "1a2b3c4d5e6f7a00"
UPDATE = "mcp__claude_ai_Google_Calendar__update_event"
SEARCH = "mcp__claude_ai_Gmail__search_threads"


def ms(t):
    return int(t.timestamp() * 1000)


def row(title, begin=SUN, cal=6, sync="ev1", event_id=None, **kw):
    return {"title": title, "begin": ms(begin), "end": ms(begin + timedelta(minutes=30)), "all_day": False,
            "calendar_id": cal, "free": False, "rrule": None, "sync_id": sync, "original": None, "declined": False,
            "cancelled": False, "event_id": event_id, **kw}


BODY = "Hello, a reminder for Noa: Dr Levison, Sunday 13/12 at 17:00, 12 Example Street, Springfield."


def mail(body=BODY, mid=MID, thread=THREAD, date="2026-12-10T06:00:00Z", **kw):
    """What Claude's Gmail returns for get_thread, as claude.py keeps it: JSON as text inside JSON."""
    doc = {"id": thread, "messages": [{"id": mid, "subject": "Appointment reminder", "date": date,
                                       "sender": "Example Clinic <no-reply@clinic.example>",
                                       "toRecipients": ["dana@example.com"], "plaintextBody": body, **kw}]}
    return json.dumps([{"type": "text", "text": json.dumps(doc, ensure_ascii=False)}], ensure_ascii=False)


SAYS = {"event": "E1", "source": MID, "who": "Noa", "who_says": "a reminder for Noa", "start": "2026-12-13T17:00",
        "day_says": "Sunday 13/12", "time_says": "at 17:00", "entry_says": "Dr Levison", "same_says": "Dr Levison",
        "place": ""}


class Assistant:
    """Stands in for claude.ask: the sorting (no tools), then the Gmail look."""

    def __init__(self, says, output=None, missing=("who",), ref="E1"):
        self.says = says if isinstance(says, list) else [says]
        self.output = mail() if output is None else output
        self.missing, self.ref, self.sorted, self.looked = list(missing), ref, [], []

    def __call__(self, prompt, tools, **kw):
        if not tools:
            self.sorted.append(prompt)
            return Answer(json.dumps({"event": self.ref, "missing": self.missing}), [], "")
        self.looked.append((prompt, tools, kw))
        return Answer("\n".join(json.dumps(s, ensure_ascii=False) for s in self.says), [SEARCH], self.output)


class Case(unittest.TestCase):
    def setUp(self):
        for f in (proposals.STATE, vague.STATE):
            f.unlink(missing_ok=True)
        for p in (mock.patch.object(proposals.calcopy, "notes", return_value={}),
                  mock.patch.object(proposals, "zone", return_value="Europe/London"),
                  mock.patch.object(vague.sessions, "people", return_value=[]),
                  mock.patch.object(vague.memory, "_read", return_value=[])):
            p.start()
            self.addCleanup(p.stop)

    def check(self, ask, rows=None, now=NOW):
        with mock.patch.object(proposals.calcopy, "instances", return_value=rows or [row("Dr Levison")]):
            return vague.check(CALS, GOOGLE, now, ask=ask)

    def offer(self, rows=None, output=None, missing=("who",), **says):
        return self.check(Assistant({**SAYS, **says}, output, missing), rows)


class OfferTests(Case):
    def test_whose_it_is_from_a_reminder(self):
        [p] = self.offer()
        self.assertEqual((p["kind"], p["name"], p["new_name"], p["sure"]),
                         ("calendar_detail", "Dr Levison", "Noa: Dr Levison", False))
        self.assertEqual(p["title"], "Sun 17:00 is for Noa. Add the name?")
        self.assertIn('An email from Example Clinic, Thu 10/12, for the same time, says: "a reminder for Noa"', p["why"])
        self.assertEqual(p["source"]["thread"], THREAD)
        self.assertEqual(p["place"], "")                               # not missing: not offered

    def test_mail_outside_the_inbox_is_searched_and_only_read(self):
        ask = Assistant(SAYS)
        self.check(ask)
        prompt, tools, kw = ask.looked[0]
        self.assertIn('"newer_than:90d -in:sent"', prompt)
        self.assertIn("Never add in:inbox", prompt)
        self.assertEqual(kw["require_tool"], SEARCH)
        self.assertFalse([t for t in tools if not any(w in t for w in ("search_threads", "get_thread", "get_message"))])

    def test_a_missing_place_is_offered_too(self):
        [p] = self.offer(missing=("who", "place"), place="12 Example Street, Springfield")
        self.assertEqual((p["new_name"], p["place"]), ("Noa: Dr Levison", "12 Example Street, Springfield"))
        proposals.STATE.unlink()
        vague.STATE.unlink()
        [p] = self.offer(missing=("place",), place="12 Example Street, Springfield")
        self.assertEqual((p["new_name"], p["title"]), ("Dr Levison", "Add the place to Sun 17:00?"))

    def test_hebrew_with_its_quote_marks(self):
        title = 'תור לד"ר לויזון'
        body = "שלום, תזכורת לתור של נועה אצל ד״ר לויזון ביום ראשון 13.12 בשעה 17:00"
        [p] = self.offer([row(title)], mail(body), who="נועה", who_says="לתור של נועה", day_says="ביום ראשון 13.12",
                         time_says="בשעה 17:00", entry_says='ד"ר לויזון', same_says='ד"ר לויזון')
        self.assertEqual(p["new_name"], f"נועה: {title}")
        self.assertEqual(vague._first_name("Noa", title), "")          # the title's own language, or nothing

    def test_codex_mail_reads_the_same(self):
        out = json.dumps({"structured_content": {"messages": [{
            "id": MID, "thread_id": THREAD, "internal_date": str(ms(NOW)), "payload": {
                "headers": [{"name": "Subject", "value": "Reminder"}, {"name": "From", "value": "Example Clinic <x@y.example>"}],
                "parts": [{"mime_type": "text/html", "body": {"content": f"<p>{BODY.replace('Noa', '<b>Noa</b>')}</p>"}}]}}]}})
        [p] = self.offer(output=out)
        self.assertIn("Example Clinic", p["why"])
        self.assertEqual(p["source"]["thread"], THREAD)

    def test_a_text_message_says_it(self):
        text = {"at": "2026-12-12 09:00", "package": "com.google.android.apps.messaging", "title": "Clinic", "kind": "later",
                "text": "Noa has an appointment with Dr Levison tomorrow at 17:00"}
        chat = {**text, "package": "com.whatsapp", "title": "Sam", "text": "private words, 17:00"}
        path = vague.VAR / "secretary" / "triaged.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        self.addCleanup(path.unlink, missing_ok=True)
        path.write_text(json.dumps(text) + "\n" + json.dumps(chat) + "\n", encoding="utf-8")
        ask = Assistant({**SAYS, "source": "M1", "who_says": "Noa has an appointment", "day_says": "tomorrow"}, "")
        [p] = self.check(ask, now=datetime(2026, 12, 12, 13, 15))
        self.assertIn("A message from Clinic", p["why"])
        self.assertEqual(p["source"], {"package": "com.google.android.apps.messaging", "title": "Clinic"})
        self.assertNotIn("private words", ask.looked[0][0])            # a chat not judged safe to keep stays out


class DoubtTests(Case):
    """A wrong name is worse than a vague one."""

    def test_what_the_email_doesnt_say_is_not_offered(self):
        for wrong in ({"who_says": "a reminder for Ari"},               # not in the email
                      {"who": "Ari"},                                   # not in the words quoted
                      {"source": "ffffffffffffffff"},                   # an email that wasn't read
                      {"source": ""},
                      {"start": "2026-12-13T17:30"},                    # another time
                      {"time_says": "17:00 sharp"},
                      {"day_says": "Sunday"},                           # which Sunday?
                      {"same_says": "Springfield"},                     # not the entry's doctor
                      {"entry_says": "Dr Cohen", "same_says": "Dr Levison"},
                      {"who": "Noa http://x.example"}, {"who": ""}):
            with self.subTest(wrong):
                self.assertEqual(self.offer(**wrong), [])
                vague.STATE.unlink(missing_ok=True)

    def test_another_day_or_hour_in_the_email(self):
        self.assertEqual(self.offer(output=mail(BODY.replace("13/12", "20/12")), day_says="Sunday 20/12"), [])
        vague.STATE.unlink()
        self.assertEqual(self.offer(output=mail(BODY.replace("17:00", "18:00")), time_says="at 18:00"), [])

    def test_a_word_any_appointment_has_isnt_a_match(self):
        body = BODY.replace("Dr Levison", "your dentist appointment")
        self.assertEqual(self.offer([row("Dentist appointment")], mail(body), entry_says="Dentist appointment",
                                    same_says="dentist appointment"), [])

    def test_two_people_who_could_fit(self):
        other = "2b2b3c4d5e6f7a8b"
        out = mail() + "\n" + mail(BODY.replace("Noa", "Ari"), mid=other, thread=other)
        ask = Assistant([SAYS, {**SAYS, "source": other, "who": "Ari", "who_says": "a reminder for Ari"}], out)
        self.assertEqual(self.check(ask), [])
        vague.STATE.unlink()                                            # also when only one of the two holds up
        ask = Assistant([SAYS, {**SAYS, "source": other, "who": "Ari", "who_says": "Ari?"}], out)
        self.assertEqual(self.check(ask), [])

    def test_two_entries_for_that_doctor_at_that_time(self):
        rows = [row("Dr Levison"), row("Levison, checkup", sync="ev2")]
        self.assertEqual(self.offer(rows), [])

    def test_who_it_was_addressed_to_is_not_the_emails_words(self):
        out = mail(BODY.replace("Noa", "your child"), toRecipients=["Noa <noa@example.com>"])
        self.assertEqual(self.offer(output=out, who_says="Noa"), [])

    def test_a_place_is_only_a_place(self):
        body = BODY + " Directions: https://maps.example/x"
        self.assertEqual(self.offer(output=mail(body), missing=("place",), place="https://maps.example/x"), [])
        vague.STATE.unlink()
        self.assertEqual(self.offer(missing=("place",), place="99 Other Road"), [])

    def test_times_of_day(self):
        five = datetime(2026, 12, 13, 17, 0)
        for text in ("17:00", "at 17.00", "5:00 PM", "5pm", "5 p.m."):
            self.assertTrue(vague._says_time(text, five), text)
        for text in ("5:00", "17:30", "117:00", "5:00 am", "room 17"):
            self.assertFalse(vague._says_time(text, five), text)
        self.assertTrue(vague._says_time("9:30", datetime(2026, 12, 13, 9, 30)))
        self.assertTrue(vague._says_day("13 December", five, None))
        self.assertFalse(vague._says_day("tomorrow", five, NOW))        # sent three days before
        self.assertTrue(vague._says_day("מחר", five, datetime(2026, 12, 12, 9)))


class WhichEntriesTests(Case):
    def test_repeating_shared_and_guest_entries_are_left_alone(self):
        ask = Assistant(SAYS)
        self.assertEqual(self.check(ask, [row("Dr Levison", rrule="FREQ=WEEKLY")]), [])
        self.assertEqual(self.check(ask, [row("Dr Levison", cal=9)]), [])
        with mock.patch.object(vague.sessions, "people", return_value=["someone@example.org"]):
            self.assertEqual(self.check(ask, [row("Dr Levison", event_id=7)]), [])
        self.assertEqual((ask.sorted, ask.looked), ([], []))             # not even asked about
        with mock.patch.object(vague.sessions, "people", return_value=["family@example.com"]):
            self.assertEqual(len(self.check(ask, [row("Dr Levison", event_id=7)])), 1)    # the calendar itself

    def test_gmail_is_read_only_for_an_entry_that_lacks_something(self):
        ask = Assistant(SAYS, missing=())
        self.assertEqual(self.check(ask), [])
        self.check(ask, now=NOW + timedelta(hours=5))
        self.assertEqual((len(ask.sorted), len(ask.looked)), (1, 0))     # and it's sorted once

    def test_once_a_day_then_every_pass_in_the_last_two_days(self):
        ask = Assistant([])
        for now, looks in ((NOW, 1), (NOW + timedelta(hours=5), 1), (NOW + timedelta(days=1), 2),
                           (NOW + timedelta(days=2), 3), (NOW + timedelta(days=2, hours=5), 4)):
            self.check(ask, now=now)
            self.assertEqual(len(ask.looked), looks, now)
        self.assertIn('"newer_than:2d', ask.looked[-1][0])               # only what's new since
        self.assertEqual(len(ask.sorted), 1)

    def test_offered_once_whatever_the_answer(self):
        [p] = self.offer()
        proposals.answer_no(p["id"])
        ask = Assistant({**SAYS, "who_says": "for Noa"})
        self.assertEqual(self.check(ask, now=NOW + timedelta(days=1)), [])
        self.assertEqual(ask.looked, [])                                  # nor looked up again

    def test_the_noticing_pass_and_calls_cant_raise_one(self):
        d = json.dumps({"kind": "calendar_detail", "event": "E1", "title": "t", "why": "w", "when": "2026-12-12T10:00"})
        with mock.patch.object(proposals.calcopy, "instances", return_value=[row("Dr Levison")]):
            rows = proposals.calendar_rows(NOW, CALS, GOOGLE)
        self.assertEqual(proposals.parse(d, rows, NOW), [])


PAIR = [row("Dr Levison", cal=4, sync="fam1"), row("Dr Levison", sync="per1")]


class DoingTests(Case):
    def do(self, p, *results, undo=False):
        ask = mock.Mock(side_effect=[Answer(json.dumps(r), [UPDATE], "") for r in results])
        return (proposals.undo if undo else proposals.do)(p["id"], GOOGLE, ask=ask), \
            [c.args[0] for c in ask.call_args_list]

    def test_only_the_title_changes_in_both_copies_and_undo_puts_it_back(self):
        [p] = self.offer(PAIR)
        done, prompts = self.do(p, {"result": "changed"}, {"result": "changed"})
        self.assertEqual((done["state"], len(prompts)), ("done", 2))
        self.assertIn('eventId="fam1"', prompts[0])
        self.assertIn('title (summary) "Noa: Dr Levison"', prompts[0])
        self.assertNotIn("location \"", prompts[0])
        for guard in ("it repeats", "any guest or attendee", "someone else's invitation", "2026-12-13 17:00", "NONE"):
            self.assertIn(guard, prompts[0])
        back, prompts = self.do(p, {"result": "changed"}, {"result": "failed", "note": "no answer"}, undo=True)
        self.assertEqual(back["state"], "done")                          # one is still changed
        self.assertIn('title (summary) "Dr Levison"', prompts[0])
        back, prompts = self.do(p, {"result": "changed"}, undo=True)     # tried again: only that one
        self.assertEqual((back["state"], len(prompts)), ("undone", 1))
        self.assertIn('eventId="per1"', prompts[0])

    def test_a_title_with_quote_marks_goes_exactly(self):
        prompt = proposals.complete_prompt("me@example.com", {"event": "e", "name": 'ד"ר לויזון', "new_name": 'נועה: ד"ר לויזון',
                                                              "place": "Example St 1"}, "2026-12-13T17:00", "Europe/London")
        self.assertIn('"נועה: ד\\"ר לויזון"', prompt)
        self.assertIn('location "Example St 1" (one with another location by now keeps it)', prompt)

    def test_claimed_without_the_tool_is_a_failure_and_already_done_is_done(self):
        [p] = self.offer()
        ask = mock.Mock(return_value=Answer('{"result": "changed"}', [], ""))
        self.assertEqual(proposals.do(p["id"], GOOGLE, ask=ask)["state"], "failed")
        ask.return_value = Answer('{"result": "already"}', [], "")       # the try before had done it after all
        self.assertEqual(proposals.do(p["id"], GOOGLE, ask=ask)["state"], "done")

    def test_a_copy_that_already_says_it_or_has_guests_is_left(self):
        rows = [row("Noa: Dr Levison", cal=4, sync="fam1"), row("Dr Levison", sync="per1")]
        ask = Assistant(SAYS, ref="E2")
        with mock.patch.object(vague, "candidates", side_effect=lambda rows, *a: [r for r in rows if r["sync_id"] == "per1"]):
            [p] = self.check(Assistant({**SAYS, "event": "E2"}, ref="E2"), rows)
        self.assertEqual([t["event"] for t in p["targets"]], ["per1"])

    def test_a_renamed_entry_still_matches_its_copy(self):
        self.assertTrue(calendar_copy.matches("Noa: Dr Fox", "Dr Fox"))
        self.assertFalse(calendar_copy.matches("Noa: Dr Fox", "Dr Cox"))


class CardTests(Case):
    def test_the_card_and_what_a_tap_does(self):
        rows = [row("Dr Levison"), row("Piano", SUN - timedelta(hours=6), sync="ev2"),
                row("Dinner", SUN + timedelta(hours=3), cal=4, sync="ev3")]
        ask = Assistant({**SAYS, "event": "E2", "place": "12 Example Street"}, missing=("who", "place"), ref="E2")
        [p] = self.check(ask, rows)
        with mock.patch.object(actions.android, "notify") as notify:
            actions.proposal_card(p)
        title, text = notify.call_args.args[:2]
        self.assertEqual(title, "✨ Sun 17:00 is for Noa. Add name and place?")
        for line in ('🏷 "Dr Levison" → "Noa: Dr Levison"', "📍 Adds the place: 12 Example Street",
                     "🗓 Also that day: 11:00 Piano, 20:00 Dinner", "📎 Tap for the email"):
            self.assertIn(line, text)
        labels = [b[0] for b in notify.call_args.kwargs["buttons"]]
        self.assertEqual((labels[0], labels[-1]), ("✋ Leave it", "✓ Add both"))
        with mock.patch.object(actions.android, "notify") as notify, \
             mock.patch.object(actions.claude, "ask", return_value=Answer('{"result": "changed"}', [UPDATE], "")), \
             mock.patch.object(actions.plans, "_google_calendars", return_value=GOOGLE):
            actions.proposal_do(p["id"])
        first, last = notify.call_args_list[0], notify.call_args
        self.assertIn("Completing the entry", first.args[1])
        self.assertEqual(last.args[0], "✅ Completed: Noa: Dr Levison")
        self.assertIn("📍 12 Example Street", last.args[1])
        self.assertIn("↩ Undo", [b[0] for b in last.kwargs["buttons"]])

    def test_it_runs_with_the_proposals_pass_and_its_failure_stops_nothing(self):
        with mock.patch.object(actions.plans.urg, "quiet_now", return_value=False), \
             mock.patch.object(actions.plans.proposals, "notice", return_value=[]), \
             mock.patch.object(actions.plans.vague, "check", side_effect=claude.ClaudeError("down")) as check, \
             mock.patch.object(actions.plans, "morning_brief") as brief:
            actions.proposals_notice({"test": True}, calendars=CALS, copy_cfg={"personal": "me@example.com"}, brief=True)
        check.assert_called_once()
        brief.assert_called_once()


if __name__ == "__main__":
    unittest.main()
