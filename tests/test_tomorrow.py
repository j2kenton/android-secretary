"""🌆 Tomorrow, the evening before (owner, 2026-12-29): what the card says, and that Friday has none and
Saturday night only one."""

import json
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from automations import actions, claude, proposals, quiet, school, summaries, tomorrow
from automations.actions import mail_cards, plans

TUE = datetime(2026, 12, 29, 18, 0)
WED = date(2026, 12, 30)
CALS = {"Personal": 6, "Family": 4}
SESSIONS = {"calendars": ["Personal"]}
PLACE = (32.08, 34.78)
FORECAST = {"line": "🌤 17°/9°, 3° colder than yesterday", "new": {}, "all": {}, "day": "2026-12-30"}


def row(title, begin, calendar_id=6, event_id=1, hours=1, all_day=False, **more):
    end = begin + timedelta(days=1) if all_day else begin + timedelta(hours=hours)
    if all_day:
        begin, end = begin.replace(tzinfo=timezone.utc), end.replace(tzinfo=timezone.utc)
    return {"title": title, "begin": int(begin.timestamp() * 1000), "end": int(end.timestamp() * 1000),
            "event_id": event_id, "all_day": all_day, "calendar_id": calendar_id, "free": False, "rrule": None,
            "sync_id": "s", "original": None, "declined": False, "cancelled": False, **more}


ROWS = [row("Practice interview", datetime(2026, 12, 30, 17, 0), event_id=2),
        row("Dentist", datetime(2026, 12, 30, 9, 30), event_id=3),
        row("Dentist", datetime(2026, 12, 30, 9, 30), calendar_id=4, event_id=4),        # its Family copy
        row("Class trip", datetime(2026, 12, 30), calendar_id=4, event_id=5, all_day=True),
        row("Today only", datetime(2026, 12, 29), calendar_id=4, event_id=6, all_day=True),
        row("Late film", datetime(2026, 12, 29, 23, 0), event_id=7, hours=2),
        row("Called off", datetime(2026, 12, 30, 12, 0), event_id=8, cancelled=True)]
NOTES = {3: {"place": "Hilltop Clinic", "notes": ""},
         2: {"place": "https://meet.example.com/x", "notes": "Join: https://meet.example.com/x | Bring: a pen"}}


class Base(unittest.TestCase):
    def setUp(self):
        for f in (tomorrow.STATE, proposals.STATE, school.ITEMS):
            f.unlink(missing_ok=True)

    def evening(self, now=TUE, rows=ROWS, mail=None, shabbat=False, weather=None):
        """Run the 18:00 rule's action; the calls to android.notify. `mail`: what the interview's email says."""
        def mail_check(s, *_, **__):
            if "interview" in s["title"] and isinstance(mail, Exception):
                raise mail
            return mail if "interview" in s["title"] else None
        with mock.patch.object(plans, "datetime", wraps=datetime) as dt, \
             mock.patch.object(proposals.calcopy, "instances", return_value=rows), \
             mock.patch.object(proposals.calcopy, "notes", return_value=NOTES), \
             mock.patch.object(proposals.claude, "ask", return_value=claude.Answer("A steady day.", [], "")) as ask, \
             mock.patch.object(plans.sess, "people", return_value=[]), \
             mock.patch.object(plans.sess, "mail_check", side_effect=mail_check), \
             mock.patch.object(plans.location, "get", return_value=PLACE), \
             mock.patch.object(quiet.location, "get", return_value=PLACE), \
             mock.patch.object(quiet.owner, "setting",
                               side_effect=lambda t, k, d=None: shabbat if (t, k) == ("quiet", "shabbat") else d), \
             mock.patch.object(plans.wx, "check", side_effect=weather or [FORECAST]) as forecast, \
             mock.patch.object(plans.threading, "Thread",
                               side_effect=lambda target, **_: mock.Mock(start=target)), \
             mock.patch.object(actions.android, "notify") as notify:
            dt.now.return_value = now
            actions.evening_summary({}, calendars=CALS, sessions_cfg=SESSIONS)
        self.ask, self.weather = ask, forecast
        return notify.call_args_list


def text(call):
    return [l.lstrip("\u200e") for l in call.args[1].splitlines()]


class EveningTests(Base):
    def test_the_card(self):
        school.DIR.mkdir(parents=True, exist_ok=True)
        school.ITEMS.write_text("".join(json.dumps({"kind": "action", "date": d, "line": l, "added": "x"}) + "\n"
                                        for d, l in (("2026-12-29", "today's"), ("2026-12-30", "maths test"),
                                                     ("2026-12-31", "later"))))
        proposals._save({"items": {"a": {"id": "a", "state": "open", "title": "Call the bank", "why": "They close at 13:00", "when": "2026-12-30T10:00"},
                                   "b": {"id": "b", "state": "open", "title": "Another day", "when": "2026-12-31T10:00"},
                                   "c": {"id": "c", "state": "declined", "title": "No", "when": "2026-12-30T10:00"}}})
        [call] = self.evening()
        self.assertEqual(call.args[0], "🌆 Tomorrow, Wed 30/12")
        self.assertEqual(text(call), [
            "A steady day.", "🌤 17°/9°, 3° colder than today", "All day: Class trip",
            "09:30 Dentist · Hilltop Clinic ✓ still on", "17:00 Practice interview ✓ still on", "🎒 Bring: a pen",
            "🏫 maths test", "✨ Call the bank"])
        buttons = dict(call.kwargs["buttons"])
        self.assertEqual(list(buttons), ["📅 Calendar", "📋 Copy", "📝 Plan"])
        self.assertIn(str(ROWS[1]["begin"]), buttons["📅 Calendar"])                    # the first timed event
        self.assertIn("✨ Call the bank: They close at 13:00", call.kwargs["on_tap"])    # the pop-up says why too
        self.assertEqual(self.weather.call_args.kwargs["now"].date(), WED)
        self.assertIn("tomorrow (Wednesday 30 December)", self.ask.call_args.args[0])
        self.assertNotIn("Today only", self.ask.call_args.args[0])

    def test_a_session_its_email_moves_is_on_its_line_and_on_a_card_of_its_own(self):
        own, card = self.evening(mail={"what": "moved to 18:30", "new_start": "", "thread": ""})
        self.assertEqual(own.kwargs["priority"], "high")
        self.assertIn("⚠ 17:00 Practice interview: moved to 18:30", text(card))

    def test_an_email_that_couldnt_be_read_isnt_called_checked(self):
        [card] = self.evening(mail=claude.ClaudeError("no answer"))
        self.assertIn("17:00 Practice interview", text(card))

    def test_an_empty_day_says_so_and_an_unreadable_calendar_isnt_called_empty(self):
        [card] = self.evening(rows=[])
        self.assertEqual(text(card)[-1], "📅 Nothing in your calendar")
        self.assertEqual(card.kwargs["buttons"], [])                    # nothing to copy or plan: a tap opens the calendar
        self.assertNotIn("termux-dialog", card.kwargs["on_tap"])
        self.ask.assert_not_called()
        tomorrow.STATE.unlink()
        [card] = self.evening(rows=None)
        self.assertEqual(text(card)[-1], "⚠️ Couldn't read your calendar")
        self.assertFalse(tomorrow.told(WED))

    def test_the_weather_can_fail(self):
        [card] = self.evening(weather=plans.wx.WeatherError("offline"))
        self.assertEqual(text(card)[:2], ["A steady day.", "All day: Class trip"])

    def test_the_old_card_goes_with_the_next_mornings_summary(self):
        self.evening()
        self.assertFalse(tomorrow.over(TUE.date()))
        self.assertTrue(tomorrow.over(WED))
        with mock.patch.object(mail_cards, "date", wraps=date) as d, \
             mock.patch.object(actions.android, "notifications", return_value=[]), \
             mock.patch.object(actions.android, "remove") as remove:
            d.today.return_value = WED
            mail_cards.notification_digest({"source": "clock"})
        self.assertIn(mock.call(tomorrow.NID), remove.call_args_list)


    def test_the_pop_up_leaves_nothing_out(self):
        long = "A very long title that goes on well past the sixty letters a line on the card has room for"
        rows = [row(f"{long} {n}", datetime(2026, 12, 30, 8 + n // 2, 30 * (n % 2)), event_id=100 + n) for n in range(14)]
        [card] = self.evening(rows=rows)
        self.assertIn("+2 more", text(card))
        self.assertNotIn(f"{long} 1", card.args[1])
        self.assertIn(f"{long} 13", card.kwargs["on_tap"])
        self.assertNotIn("+2 more", card.kwargs["on_tap"])


class ShabbatTests(Base):
    """With [quiet] shabbat = true."""

    def test_none_on_friday_winter_or_summer(self):
        self.assertEqual(self.evening(now=datetime(2027, 1, 1, 18, 0), shabbat=True), [])     # Shabbat already
        self.assertEqual(self.evening(now=datetime(2027, 7, 2, 18, 0), shabbat=True), [])     # not yet: tomorrow is
        self.assertEqual(self.evening(now=datetime(2027, 7, 3, 18, 0), shabbat=True), [])     # Saturday, still on

    def test_thursday_and_a_friday_without_quiet_times_have_one(self):
        self.assertEqual(len(self.evening(now=datetime(2026, 12, 31, 18, 0), rows=[], shabbat=True)), 1)
        self.assertEqual(len(self.evening(now=datetime(2027, 1, 1, 18, 0), rows=[])), 1)

    def saturday(self, calendars):
        """The 🌙 summary as Shabbat ends (17:20), with the real digest; the pages it posted."""
        now = datetime(2027, 1, 2, 17, 30)
        rows = [row("Coaching", datetime(2027, 1, 3, 20, 0)), row("Dentist", datetime(2027, 1, 3, 9, 0), event_id=9)]
        self.rows = rows
        with mock.patch.object(mail_cards, "datetime", wraps=datetime) as dt, \
             mock.patch.object(mail_cards.quiet, "ends", return_value=datetime(2027, 1, 2, 17, 20)), \
             mock.patch.object(mail_cards.location, "get", return_value=PLACE), \
             mock.patch.object(proposals.calcopy, "instances", return_value=rows), \
             mock.patch.object(proposals.calcopy, "notes", return_value={}), \
             mock.patch.object(actions.android, "notifications", return_value=[]), \
             mock.patch.object(summaries, "post") as post:
            dt.now.return_value = now
            mail_cards.after_quiet({}, _state={}, calendars=calendars)
        return post.call_args_list[0].args[2]

    def test_saturday_night_tomorrow_is_one_page_of_the_after_quiet_summary_and_no_second_card(self):
        [(_, page, meta)] = self.saturday(CALS)
        self.assertEqual([l.lstrip("\u200e") for l in page.splitlines()],
                         ["📅 Tomorrow, Sun 03/01", "09:00 Dentist", "20:00 Coaching"])
        self.assertIn(str(self.rows[1]["begin"]), meta["open"])
        self.assertEqual(self.evening(now=datetime(2027, 1, 2, 18, 0), rows=self.rows, shabbat=True), [])

    def test_saturday_at_18_00_when_the_after_quiet_summary_has_no_calendars(self):
        self.assertEqual(self.saturday(None), [])
        self.assertEqual(len(self.evening(now=datetime(2027, 1, 2, 18, 0), rows=self.rows, shabbat=True)), 1)
        self.assertEqual(self.saturday(CALS), [])                       # and the other way round: told already


if __name__ == "__main__":
    unittest.main()
