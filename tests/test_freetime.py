"""📅 Offer times: only when the owner really is free; the chat opened with them typed in, nothing sent."""

import unittest
from datetime import date, datetime
from unittest import mock

from automations import actions, freetime

SUN = datetime(2026, 12, 13, 7, 0)                     # a Sunday morning


def ev(day, start, end, place="", **kw):
    b = datetime.combine(day, datetime.min.time()).replace(hour=start[0], minute=start[1])
    e = datetime.combine(day, datetime.min.time()).replace(hour=end[0], minute=end[1])
    return {"begin": b.timestamp() * 1000, "end": e.timestamp() * 1000, "all_day": False, "free": False,
            "place": place, **kw}


class FreeTests(unittest.TestCase):
    def test_gaps_around_events_and_travel_for_in_person_ones(self):
        mon = date(2026, 12, 14)
        events = [ev(mon, (12, 0), (13, 0), place="Clinic, Main St"),          # in person: an hour each side
                  ev(mon, (18, 0), (19, 0), place="https://meet.example/x"),     # online: 15 minutes
                  ev(mon, (9, 0), (10, 0), free=True),                           # marked Free: not busy
                  {**ev(mon, (0, 0), (23, 59)), "all_day": True}]                # an all-day marker
        days = dict(freetime.free(SUN, events, {}, minutes=60))
        self.assertEqual([(f"{s:%H:%M}", f"{e:%H:%M}") for s, e in days[mon]],
                         [("08:00", "11:00"), ("14:00", "17:45"), ("19:15", "22:00")])

    def test_working_days_only_and_not_before_an_hour_from_now(self):
        days = [d for d, _ in freetime.free(datetime(2026, 12, 17, 20, 30), [], {})]   # Thursday evening
        self.assertEqual(days[0], date(2026, 12, 20))                                # 21:30–22:00: too short
        self.assertNotIn(date(2026, 12, 18), days)                                    # never Friday or Shabbat
        self.assertNotIn(date(2026, 12, 19), days)
        thu = dict(freetime.free(datetime(2026, 12, 17, 20, 30), [], {}, minutes=30))
        self.assertEqual(f"{thu[date(2026, 12, 17)][0][0]:%H:%M}", "21:30")

    def test_jewish_calendar(self):
        hol = {date(2026, 12, 13): ["Asarah B'Tevet (Tenth of Tevet)"], date(2026, 12, 14): ["Passover (Day 3)"],
               date(2026, 12, 15): ["Passover Eve"], date(2026, 12, 16): ["Tu Bishvat"]}
        days = dict(freetime.free(SUN, [], hol))
        self.assertEqual(f"{days[date(2026, 12, 13)][-1][1]:%H:%M}", "15:00")        # a minor fast
        self.assertNotIn(date(2026, 12, 14), days)                                   # Chol HaMoed: not offered
        self.assertEqual(f"{days[date(2026, 12, 15)][-1][1]:%H:%M}", "13:00")        # an eve
        self.assertEqual(f"{days[date(2026, 12, 16)][-1][1]:%H:%M}", "22:00")        # an ordinary day

    def test_the_message_in_english_or_hebrew(self):
        slots = freetime.free(SUN, [], {}, cfg={"offer_days": 2})
        self.assertEqual(freetime.text(slots).splitlines(),
                         ["Times that work for me:", "Sun 13 Dec: 08:00–22:00", "Mon 14 Dec: 08:00–22:00",
                          "What suits you?"])
        self.assertIn("(Israel time)", freetime.text(slots, zone=True))
        self.assertIn("יום א' 13/12: 08:00–22:00", freetime.text(slots, hebrew=True))
        self.assertIn("fully booked", freetime.text([]))


class ButtonTests(unittest.TestCase):
    def test_asked_when_free_gets_offer_times_and_nothing_is_sent(self):
        r = {"title": "Dana", "text": "When are you free this week?", "summary": "Dana asks when you're free",
             "reply": "Let me check", "kind": "reply", "key": "k", "package": "com.whatsapp", "times": True}
        with mock.patch.object(actions.cards, "_card_with_reminders") as card, \
                mock.patch.object(actions.chat_cards, "_chat_jid", return_value="972500000000@s.whatsapp.net"):
            actions.whatsapp_reply_card(r, {})
        buttons = card.call_args.args[3]
        label, cmd = buttons[1]
        self.assertEqual(label, "📅 Offer times")
        self.assertIn("offer-times --to +972500000000", cmd)

    def test_the_tap_types_the_times_into_the_chat(self):
        with mock.patch.object(actions.freetime, "offer", return_value="Times that work for me:\nSun 13 Dec: 08:00–22:00"), \
                mock.patch.object(actions.subprocess, "run") as run:
            self.assertEqual(actions.offer_times(to="+972500000000"), 0)
        cmd = run.call_args.args[0][2]
        self.assertIn("wa.me/972500000000?text=Times%20that%20work", cmd)
        self.assertNotIn("send", cmd.lower().replace("android.intent.action.send", ""))


if __name__ == "__main__":
    unittest.main()
