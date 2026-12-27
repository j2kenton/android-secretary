import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from automations import travel


NOW = datetime(2026, 12, 14, 9, 0)
DENTIST_EV = {"key": "61@1797256800", "title": "D: DENTIST: CENTRE", "begin": datetime(2026, 12, 14, 12, 0),
          "location": ""}


def ask_trip(minutes=55, sure=True):
    calls = []

    def ask(prompt):
        calls.append(prompt)
        return f'{{"trip": true, "where": "City Centre, Haifa", "label": "Dentist, centre", "minutes": {minutes}, ' \
               f'"sure": {"true" if sure else "false"}}}'
    ask.calls = calls
    return ask


class TravelTests(unittest.TestCase):
    """Owner, 2026-12-14: when to leave for an appointment by bus, cautiously."""

    def setUp(self):
        d = Path(tempfile.mkdtemp())
        self.enterContext(mock.patch.object(travel, "STORE", d / "t.json"))
        self.enterContext(mock.patch.object(travel, "STOPS", d / "stops.json"))
        self.enterContext(mock.patch.object(travel, "MAILED", d / "mail.json"))

    def test_calendar_rows_with_their_location(self):
        out = ("Row: 0 event_id=61, title=D: DENTIST: CENTRE, begin=1797256800000, end=1797260400000, allDay=0, "
               "calendar_id=6, eventLocation=NULL, selfAttendeeStatus=1, eventStatus=1\n"
               "Row: 1 event_id=62, title=Practice, Interview, begin=1797264000000, end=1797267600000, allDay=0, "
               "calendar_id=6, eventLocation=https://start.interviewing.io, selfAttendeeStatus=1, eventStatus=1\n"
               "Row: 2 event_id=63, title=Family thing, begin=1797264000000, end=1797267600000, allDay=0, "
               "calendar_id=4, eventLocation=Somewhere, selfAttendeeStatus=1, eventStatus=1\n")
        rows = travel.parse_rows(out, {6}, datetime.fromtimestamp(1797250000))
        self.assertEqual([(r["title"], r["location"]) for r in rows],
                         [("D: DENTIST: CENTRE", ""), ("Practice, Interview", "https://start.interviewing.io")])

    def test_online_events_are_never_asked_about_and_known_places_need_no_asking(self):
        ask = ask_trip()
        self.assertEqual(travel.judge({**DENTIST_EV, "location": "https://meet.google.com/x"}, {}, ask), {"trip": False})
        v = travel.judge(DENTIST_EV, {"places": {"dentist": {"address": "Clinic St 1, Haifa", "minutes": 40}}}, ask)
        self.assertEqual((v["where"], v["minutes"]), ("Clinic St 1, Haifa", 40))
        self.assertEqual(ask.calls, [])
        v = travel.judge(DENTIST_EV, {}, ask)
        self.assertEqual((v["trip"], v["where"], v["label"]), (True, "City Centre, Haifa", "Dentist, centre"))
        self.assertIsNone(travel.judge(DENTIST_EV, {}, lambda p: "no idea"))

    def test_without_google_the_estimate_is_padded_and_never_under_an_hour(self):
        self.assertEqual(travel.lead_minutes(55), 65)            # 55 + 10
        self.assertEqual(travel.lead_minutes(20), 60)            # the floor
        p = travel.plan(DENTIST_EV, {"where": "City Centre, Haifa", "minutes": 55, "sure": True}, {})
        self.assertEqual(p["leave"], datetime(2026, 12, 14, 10, 55))
        p = travel.plan(DENTIST_EV, {"where": "Centre", "minutes": 20, "sure": False}, {})
        self.assertEqual(p["leave"], datetime(2026, 12, 14, 10, 45))   # unsure: 15 more

    def test_google_routes_are_read_and_the_earlier_bus_is_the_plan(self):
        def step(walk=None, line=None, dep=None, arr=None, stop=""):
            if walk is not None:
                return {"staticDuration": f"{walk * 60}s"}
            z = lambda t: t.astimezone().isoformat()                       # noqa: E731
            return {"staticDuration": "1200s", "transitDetails": {
                "stopDetails": {"departureStop": {"name": stop}, "departureTime": z(dep), "arrivalTime": z(arr)},
                "transitLine": {"nameShort": line, "vehicle": {"type": "BUS"}}}}
        d = lambda h, m: datetime(2026, 12, 14, h, m)                       # noqa: E731
        route = {"legs": [{"steps": [step(walk=6), step(line="34", dep=d(11, 10), arr=d(11, 32), stop="Main Street"),
                                     step(walk=4)]}]}
        s = travel.summarise(route)
        self.assertEqual((s["leave"], s["legs"]), (d(10, 59), "🚌 34 11:10 from Main Street"))
        later = travel.summarise({"legs": [{"steps": [step(walk=6), step(line="34", dep=d(11, 25), arr=d(11, 48),
                                                                           stop="Main Street")]}]})

        def routes(origin, dest, arrive_by, key):
            return [s] if arrive_by <= d(11, 40) else [s, later]
        p = travel.plan(DENTIST_EV, {"where": "City Centre, Haifa"}, {"google_key": "k", "home": "Somewhere"}, routes)
        self.assertEqual(p["leave"], d(10, 59))
        self.assertEqual(p["backup"], "if you miss it: 🚌 34 11:25 from Main Street")

    def test_routes_are_weighed_fewer_changes_rail_and_lines_that_all_do(self):
        d = lambda h, m: datetime(2026, 12, 14, h, m)                       # noqa: E731

        def r(dep, arr, *rides, walk=16):
            rides_ = [{"line": ln, "to": to, "rail": ln == "L1"} for ln, to in rides]
            return {"depart": d(*dep), "arrive": d(*arr), "leave": d(*dep) - timedelta(minutes=walk),
                    "legs": " → ".join(f"{ln} {dep[0]}:{dep[1]:02}" for ln, _ in rides), "rides": rides_,
                    "changes": len(rides_) - 1}
        begin = d(12, 0)
        direct = [r((11, 9), (11, 16), ("516", "North Jn")), r((11, 21), (11, 28), ("516", "North Jn")),
                  r((11, 33), (11, 40), ("516", "North Jn"))]
        change = r((11, 30), (11, 39), ("6", "Herzog"), ("72", "North Jn"))     # leaves later, but a change
        main, backup = travel.pick(direct + [change], begin)
        self.assertEqual((main["depart"], backup["depart"]), (d(11, 21), d(11, 33)))   # the bus before the last
        self.assertIn("(direct)", travel.describe(main, direct))
        # a change that saves 20 minutes is worth it; a later 516 than the last safe one is no backup
        quick = r((11, 45), (11, 58), ("6", "Herzog"), ("72", "North Jn"), walk=10)
        self.assertLess(travel.score(quick, begin, [quick]), travel.score(direct[2], begin, [direct[2]]))
        # three lines to the same stop all do: a bonus, and said on the card
        pool = [r((11, 0), (11, 30), ("6", "Herzog"), ("9", "Centre")), r((11, 2), (11, 30), ("509", "Herzog")),
                r((11, 4), (11, 30), ("92", "Herzog"))]
        self.assertEqual(travel.alternatives(pool[0], pool), ["509", "92"])
        self.assertIn("or any of 509, 92 to Herzog", travel.describe(pool[0], pool))
        self.assertEqual(travel.pick([r((11, 40), (11, 52), ("516", "x"))], begin), (None, None))

    def test_a_card_ahead_then_one_at_the_leave_time_then_none_after_leaving(self):
        posted = []
        post = lambda which, t: posted.append((which, t["key"]))           # noqa: E731
        ask = ask_trip()
        travel.watch(post, NOW, {6}, {}, rows=[DENTIST_EV], ask=ask)
        self.assertEqual(posted, [])
        trip = travel._load()["trips"][DENTIST_EV["key"]]
        self.assertEqual(trip["leave"], "2026-12-14T10:55")
        travel.watch(post, datetime(2026, 12, 14, 10, 36), {6}, {}, rows=[DENTIST_EV], ask=ask)
        self.assertEqual(posted, [("ahead", DENTIST_EV["key"])])
        self.assertEqual(len(ask.calls), 1)                                  # judged once
        title, text = travel.card("ahead", {**trip, "key": DENTIST_EV["key"]}, datetime(2026, 12, 14, 10, 36))
        self.assertEqual(title, "🚌 Leave at 10:55 (in 19 min): Dentist, centre at 12:00")
        travel.watch(post, datetime(2026, 12, 14, 10, 55), {6}, {}, rows=[DENTIST_EV], ask=ask)
        self.assertEqual(posted[-1], ("now", DENTIST_EV["key"]))
        self.assertTrue(travel.left(DENTIST_EV["key"], datetime(2026, 12, 14, 10, 57)))
        travel.watch(post, datetime(2026, 12, 14, 11, 0), {6}, {}, rows=[DENTIST_EV], ask=ask)
        self.assertEqual(len(posted), 2)

    def test_a_moved_event_is_planned_again_and_not_a_trip_gets_no_card(self):
        posted = []
        travel.watch(lambda w, t: posted.append(w), NOW, {6}, {}, rows=[DENTIST_EV], ask=ask_trip())
        moved = {**DENTIST_EV, "key": "61@1797260400", "begin": datetime(2026, 12, 14, 13, 0)}
        travel.watch(lambda w, t: posted.append(w), NOW + timedelta(minutes=5), {6}, {}, rows=[moved],
                     ask=ask_trip())
        self.assertEqual(list(travel._load()["trips"]), [moved["key"]])
        no = {"key": "70@1797260400", "title": "Tenants' meeting", "begin": datetime(2026, 12, 14, 20, 30),
              "location": "The building's shelter"}
        travel.watch(lambda w, t: posted.append(w), NOW + timedelta(minutes=10), {6}, {}, rows=[no],
                     ask=lambda p: '{"trip": false}')
        self.assertNotIn(no["key"], travel._load()["trips"])

    def test_the_way_home_half_an_hour_in_once_even_after_leaving(self):
        posted = []
        post = lambda which, t: posted.append((which, t["key"]))           # noqa: E731
        travel.watch(post, NOW, {6}, {}, rows=[DENTIST_EV], ask=ask_trip())
        travel.left(DENTIST_EV["key"], datetime(2026, 12, 14, 10, 57))
        travel.watch(post, datetime(2026, 12, 14, 12, 29), {6}, {}, rows=[], ask=ask_trip())
        self.assertEqual(posted, [])                                        # not before half an hour in
        travel.watch(post, datetime(2026, 12, 14, 12, 30), {6}, {}, rows=[], ask=ask_trip())
        travel.watch(post, datetime(2026, 12, 14, 12, 31), {6}, {}, rows=[], ask=ask_trip())
        self.assertEqual(posted, [("home", DENTIST_EV["key"])])

    def test_the_home_card_weighs_routes_and_says_when_home(self):
        d = lambda h, m: datetime(2026, 12, 14, h, m)                       # noqa: E731

        def r(dep, arr, *rides):
            return {"depart": d(*dep), "arrive": d(*arr), "leave": d(*dep),
                    "legs": " → ".join(f"🚌 {ln} {dep[0]}:{dep[1]:02} from A" for ln, _ in rides),
                    "rides": [{"line": ln, "to": to, "from": "A", "lat": 31.7, "lon": 35.2} for ln, to in rides],
                    "changes": len(rides) - 1}
        pool = [r((12, 40), (13, 5), ("9", "Home")), r((12, 35), (13, 0), ("18", "Herzog"), ("6", "Home")),
                r((12, 50), (13, 15), ("9", "Home"))]
        t = {"key": "k", "label": "Dentist, centre", "where": "Centre", "leave": "2026-12-14T11:00",
             "begin": "2026-12-14T12:00"}
        title, text = travel.card("home", t, d(12, 30), {"google_key": "k", "home": "Home"},
                                  live=lambda spec: f"live {spec['lines']}", routes=lambda *a, **k: pool)
        self.assertEqual(title, "🏠 Leave 12:40 for home: 🚌 9 12:40")     # when to leave, which bus
        self.assertEqual(text.splitlines(), ["From Dentist, centre: 🚌 9 12:40 from A (direct)",
                                             "or later: 🚌 9 12:50 from A", "Home about 13:05", "live ['9']"])
        title, text = travel.card("home", t, d(12, 30), {}, live=lambda spec: "")
        self.assertEqual(title, "🏠 Home from Dentist, centre")
        self.assertIn("Add home", text)                                    # says why there's no bus
        title, text = travel.card("home", t, d(12, 30), {"google_key": "k", "home": "Home"}, live=lambda spec: "",
                                  routes=lambda *a, **k: [])
        self.assertEqual(text, "When you're ready: 🗺 Routes home")

    def test_live_arrivals_at_the_stop_found_by_position(self):
        now = datetime(2026, 12, 14, 11, 0)
        eta = lambda m: (now + timedelta(minutes=m)).astimezone().isoformat()   # noqa: E731
        calls = []

        def get(url):
            calls.append(url)
            if "nearby" in url:
                return [{"code": "111", "distance": 40}, {"code": "222", "distance": 90}]
            code = url.rsplit("/", 1)[1]
            visits = {"111": [{"line_name": "18", "eta": eta(3)}],
                      "222": [{"line_name": "516", "eta": eta(7)}, {"line_name": "516", "eta": eta(19)},
                              {"line_name": "509", "eta": eta(4)}, {"line_name": "516", "eta": eta(-2)}]}[code]
            return {"visits": {code: visits}}
        spec = {"lines": ["516", "509"], "lat": 31.77, "lon": 35.19, "stop": "Junction"}
        self.assertEqual(travel.live_text(spec, now, get), "📡 Live: 509 in 4 min · 516 in 7, 19 min")
        calls.clear()
        travel.live_text(spec, now, get)
        self.assertEqual([c for c in calls if "nearby" in c], [])            # the stop is remembered
        self.assertEqual(travel.live_text({**spec, "lines": ["99"]}, now, get),
                         "📡 Live: no 99 on its way to the stop yet")
        self.assertEqual(travel.live_text(spec, now, lambda url: 1 / 0), "")    # the feed down: no line
        self.assertEqual(travel.live_text(None, now, get), "")

    def test_routes_button_opens_maps_by_public_transport(self):
        url = travel.maps_url("City Centre, Haifa")
        self.assertIn("travelmode=transit", url)
        self.assertIn("destination=City+Centre%2C+Haifa", url)
        labels = [b[0] for b in travel.buttons({"key": "61@1", "where": "City Centre, Haifa", "label": "x"})]
        self.assertEqual(labels, ["🗺 Routes"])         # no ✓ Leaving (owner, 2026-12-15)


class HomeCardTests(unittest.TestCase):
    """Owner, 2026-12-15: the way-home card gets "⏰ 30 min", and a warning when the bus to an appointment is late."""

    def setUp(self):
        d = Path(tempfile.mkdtemp())
        self.enterContext(mock.patch.object(travel, "STORE", d / "t.json"))
        self.enterContext(mock.patch.object(travel, "STOPS", d / "stops.json"))
        self.enterContext(mock.patch.object(travel, "MAILED", d / "mail.json"))

    def test_the_home_card_has_a_30_minute_snooze_and_maps_to_home(self):
        b = dict(travel.buttons({"key": "61@1", "where": "x", "label": "x"}, "home", {}))
        self.assertIn("travel-snooze", b["⏰ 30 min"])
        self.assertIn("destination=Home", b["🗺 Routes home"])           # the saved Home without an address
        b = dict(travel.buttons({"key": "61@1", "where": "x", "label": "x"}, "home", {"home": "Area, Town"}))
        self.assertIn("destination=Home", b["🗺 Routes home"])           # not the neighbourhood's middle
        b = dict(travel.buttons({"key": "61@1", "where": "x", "label": "x"}, "home",
                                {"home": "Area, Town", "home_address": "Some St 1, Town"}))
        self.assertIn("destination=Some+St+1%2C+Town", b["🗺 Routes home"])

    def test_live_says_what_came_of_it(self):
        """Owner, 2026-12-27: "clicking the live button here doesn't seem to do anything"."""
        labels = lambda t: [x[0] for x in travel.buttons({"key": "61@1", "label": "x", **t}, "home", {})]  # noqa: E731
        self.assertIn("🔄 Live", labels({"where": "x"}))
        self.assertNotIn("🔄 Live", labels({"where": ""}))                # no place: nothing to look up
        spec = {"lines": ["9"], "lat": 31.7, "lon": 35.2, "stop": "A"}
        down = lambda url: 1 / 0                                           # noqa: E731
        self.assertEqual(travel.live_text(spec, NOW, down), "")
        self.assertIn("isn't answering", travel.live_text(spec, NOW, down, asked=True))
        from automations.actions import plans
        travel._save({"trips": {"k": {"label": "Dentist", "begin": "2026-12-14T12:00", "leave": "2026-12-14T11:00",
                                      "where": ""}}})
        with mock.patch.object(travel, "config", return_value={"google_key": "k", "home": "Home"}), \
             mock.patch.object(plans.cards, "_own_card") as card:
            plans.travel_card("k", "home")
        self.assertIn("I don't know where this is", card.call_args.args[2])
        self.assertRegex(card.call_args.args[2], r"🔄 Checked \d\d:\d\d$")

    def test_snoozed_the_card_comes_again_in_30_minutes_and_once(self):
        posted = []
        post = lambda which, t: posted.append((which, t["key"]))           # noqa: E731
        travel.watch(post, NOW, {6}, {}, rows=[DENTIST_EV], ask=ask_trip())
        posted.clear()
        travel.watch(post, datetime(2026, 12, 14, 12, 30), {6}, {}, rows=[], ask=ask_trip())
        self.assertEqual(posted, [("home", DENTIST_EV["key"])])
        travel.snooze(DENTIST_EV["key"], 30, datetime(2026, 12, 14, 12, 31))
        travel.watch(post, datetime(2026, 12, 14, 13, 0), {6}, {}, rows=[], ask=ask_trip())
        self.assertEqual(len(posted), 1)                                    # not yet
        travel.watch(post, datetime(2026, 12, 14, 13, 1), {6}, {}, rows=[], ask=ask_trip())
        travel.watch(post, datetime(2026, 12, 14, 13, 2), {6}, {}, rows=[], ask=ask_trip())
        self.assertEqual(posted, [("home", DENTIST_EV["key"])] * 2)

    def test_a_late_bus_to_an_appointment_is_warned_about_once(self):
        trip = {"label": "Dentist", "begin": "2026-12-14T12:00", "leave": "2026-12-14T11:00", "how": "", "backup": "",
                "live": {"lines": ["9"], "lat": 31.7, "lon": 35.2, "stop": "A", "dep": "2026-12-14T11:10"},
                "where": "x", "told_ahead": "2026-12-14T10:00"}
        travel._save({"trips": {"k": trip}})
        posted, calls = [], []

        def late(spec, now):
            calls.append(now)
            return {"line": "9", "minutes": 3 if len(calls) == 1 else 8, "planned": "11:10", "now": "11:18"}
        post = lambda which, t: posted.append((which, t))                  # noqa: E731
        for m in (10, 12, 16, 22):
            travel.watch(post, datetime(2026, 12, 14, 10, m), set(), {}, late=late)
        self.assertEqual(len(calls), 2)                                     # every 5 minutes, then once warned
        self.assertEqual([w for w, _ in posted], ["delay"])
        title, text = travel.card("delay", posted[0][1], datetime(2026, 12, 14, 10, 16))
        self.assertEqual(title, "⚠️ 9 about 8 min late: Dentist at 12:00")
        self.assertIn("Planned 11:10 from A, now about 11:18.", text)
        self.assertFalse(travel.delay_due(trip, datetime(2026, 12, 14, 9, 0)))        # too early to look

    def test_lateness_from_the_live_feed(self):
        now = datetime(2026, 12, 14, 11, 0)
        eta = lambda m: (now + timedelta(minutes=m)).astimezone().isoformat()   # noqa: E731

        def get(url):
            if "nearby" in url:
                return [{"code": "111", "distance": 40}]
            return {"visits": {"111": [{"line_name": "9", "eta": eta(16)}, {"line_name": "5", "eta": eta(2)}]}}
        spec = {"lines": ["9"], "lat": 31.7, "lon": 35.2, "stop": "A", "dep": "2026-12-14T11:10"}
        self.assertEqual(travel.lateness(spec, now, get),
                         {"line": "9", "minutes": 6, "planned": "11:10", "now": "11:16"})
        self.assertIsNone(travel.lateness(spec, now, lambda url: 1 / 0))


if __name__ == "__main__":
    unittest.main()


UNSURE_EV = {"key": "80@1797256800", "title": "Appointment with Dr Levi", "begin": datetime(2026, 12, 14, 12, 0),
             "location": "", "notes": ""}


class NotEnoughOnItsOwnTests(unittest.TestCase):
    """Owner, 2026-12-15: an event that doesn't say enough on its own: "maybe we have stored the information
    somewhere, or maybe we can just check my emails about it"."""

    def setUp(self):
        d = Path(tempfile.mkdtemp())
        self.enterContext(mock.patch.object(travel, "STORE", d / "t.json"))
        self.enterContext(mock.patch.object(travel, "STOPS", d / "stops.json"))
        self.enterContext(mock.patch.object(travel, "MAILED", d / "mail.json"))

    def test_the_event_notes_are_read_without_googles_fences(self):
        out = ("Row: 0 _id=7240, description=-::~:~::~:~:~::~:~::-\nJoin with Google Meet: https://meet.google.com/x"
               "\n\nPlease do not edit this section.\n-::~:~::~:~::-\n")
        with mock.patch.object(travel.android, "adb_output", return_value=out) as adb:
            self.assertEqual(travel.notes("7240@1797400800"),
                             "Join with Google Meet: https://meet.google.com/x\nPlease do not edit this section.")
        self.assertIn('"_id=7240"', adb.call_args[0][0])
        with mock.patch.object(travel.android, "adb_output", return_value="Row: 0 _id=1, description=NULL\n"):
            self.assertEqual(travel.notes("1@1"), "")
        with mock.patch.object(travel.android, "adb_output", return_value=None):
            self.assertEqual(travel.notes("1@1"), "")

    def test_the_judge_sees_the_notes_and_where_earlier_events_like_it_were(self):
        d = {"trips": {"9@1": {"title": "Appointment with Dr Levi", "where": "Herzl St 5, Haifa", "sure": True},
                       "8@1": {"title": "Haircut", "where": "Elsewhere 1"}}}
        before = travel.earlier("Dr Levi appointment", d)
        self.assertEqual(before, ["Appointment with Dr Levi -> Herzl St 5, Haifa"])
        ask = ask_trip()
        travel.judge({**UNSURE_EV, "notes": "Bring your ID card"}, {}, ask, before)
        self.assertIn("Notes (the event's description): Bring your ID card", ask.calls[0])
        self.assertIn("Herzl St 5, Haifa", ask.calls[0])
        self.assertEqual(travel.judge(UNSURE_EV, {}, lambda p: '{"trip": false, "sure": false}'),
                         {"trip": False, "sure": False})

    def test_unsure_looks_in_the_mail_once_and_the_trip_is_planned_again_from_it(self):
        posted, looks = [], []

        def mail(ev, cfg, before):
            looks.append(ev["key"])
            travel.look_in_mail(ev, cfg, before, ask=lambda p: (
                '{"trip": true, "where": "Herzl St 5, Haifa", "label": "Dr Levi", "minutes": 30, "sure": true, '
                '"found": "booking confirmation: Herzl St 5, Haifa", "thread": "19b2c3d4e5f60718"}'))
        post = lambda which, t: posted.append(t)                                   # noqa: E731
        travel.watch(post, NOW, {6}, {}, rows=[UNSURE_EV], ask=ask_trip(sure=False), mail=mail)
        self.assertEqual(looks, [UNSURE_EV["key"]])
        self.assertEqual(travel._load()["trips"][UNSURE_EV["key"]]["where"], "City Centre, Haifa")   # meanwhile
        travel.watch(post, NOW + timedelta(minutes=5), {6}, {}, rows=[UNSURE_EV], ask=ask_trip(sure=False),
                     mail=mail)
        trip = travel._load()["trips"][UNSURE_EV["key"]]
        self.assertEqual((trip["where"], trip["sure"], trip["leave"]), ("Herzl St 5, Haifa", True, "2026-12-14T11:00"))
        travel.watch(post, NOW + timedelta(minutes=10), {6}, {}, rows=[UNSURE_EV], ask=ask_trip(sure=False),
                     mail=mail)
        self.assertEqual(looks, [UNSURE_EV["key"]])                                 # once
        _, text = travel.card("ahead", {**trip, "key": UNSURE_EV["key"]}, datetime(2026, 12, 14, 10, 45))
        self.assertIn("📧 From your email: booking confirmation: Herzl St 5, Haifa", text)
        self.assertNotIn("Not sure", text)

    def test_mail_that_says_nothing_leaves_the_verdict_and_isnt_asked_again(self):
        looks = []

        def mail(ev, cfg, before):
            looks.append(1)
            travel.look_in_mail(ev, cfg, before, ask=lambda p: '{"trip": true, "where": "x", "sure": false, "found": ""}')
        for minutes in (0, 5, 10):
            travel.watch(lambda w, t: None, NOW + timedelta(minutes=minutes), {6}, {}, rows=[UNSURE_EV],
                         ask=ask_trip(sure=False), mail=mail)
        self.assertEqual(len(looks), 1)
        trip = travel._load()["trips"][UNSURE_EV["key"]]
        self.assertEqual((trip["where"], trip["sure"]), ("City Centre, Haifa", False))

    def test_a_sure_verdict_never_looks_in_the_mail_and_a_busy_look_is_tried_later(self):
        looks = []
        travel.watch(lambda w, t: None, NOW, {6}, {}, rows=[UNSURE_EV], ask=ask_trip(),
                     mail=lambda *a: looks.append(1))
        self.assertEqual(looks, [])
        other = {**UNSURE_EV, "key": "81@1797256800"}
        travel.watch(lambda w, t: None, NOW, {6}, {}, rows=[other], ask=ask_trip(sure=False),
                     mail=lambda *a: looks.append(1) and False or False)      # busy
        self.assertNotIn("asked_mail", travel._load()["seen"][other["key"]])
        self.assertEqual(travel.mail_query("Appointment with Dr Levi (#71869)"),
                         'newer_than:60d -in:sent -in:drafts "71869" "appointment" "levi"')


class HeadsUpTests(unittest.TestCase):
    """Owner, 2026-12-15: anything in person gets at least an hour's heads-up; if in doubt, an hour."""

    def setUp(self):
        d = Path(tempfile.mkdtemp())
        self.enterContext(mock.patch.object(travel, "STORE", d / "t.json"))
        self.enterContext(mock.patch.object(travel, "STOPS", d / "stops.json"))
        self.enterContext(mock.patch.object(travel, "MAILED", d / "mail.json"))

    def test_a_short_trip_still_gets_its_first_card_an_hour_before(self):
        posted = []
        near = lambda p: '{"trip": true, "where": "Herzl St 5", "label": "Barber", "minutes": 5, "sure": true}'  # noqa: E731
        cfg = {"google_key": "k", "home": "Home St 1"}

        def routes(o, d, when, key, **kw):
            return [{"leave": datetime(2026, 12, 14, 11, 30), "depart": datetime(2026, 12, 14, 11, 35),
                     "arrive": datetime(2026, 12, 14, 11, 38), "legs": "Bus 1 from A → B", "walk": 3,
                     "rides": [], "changes": 0}]
        for at in (NOW, datetime(2026, 12, 14, 10, 59)):
            travel.watch(lambda w, t: posted.append(w), at, {6}, cfg, rows=[DENTIST_EV], ask=near, routes=routes)
        self.assertEqual(travel._load()["trips"][DENTIST_EV["key"]]["leave"], "2026-12-14T11:30")
        self.assertEqual(posted, [])
        travel.watch(lambda w, t: posted.append(w), datetime(2026, 12, 14, 11, 0), {6}, cfg, rows=[DENTIST_EV],
                     ask=near, routes=routes)
        self.assertEqual(posted, ["ahead"])                     # 12:00 less an hour, not 11:30 less 20 minutes

    def test_maybe_in_person_gets_one_heads_up_an_hour_before(self):
        posted = []
        unsure = lambda p: '{"trip": false, "sure": false}'     # noqa: E731
        ev = {**UNSURE_EV, "title": "Meeting with Avi"}
        travel.watch(lambda w, t: posted.append((w, t)), NOW, {6}, {}, rows=[ev], ask=unsure, mail=lambda *a: True)
        trip = travel._load()["trips"][ev["key"]]
        self.assertTrue(trip["heads_up"])
        self.assertEqual(trip["leave"], "2026-12-14T11:00")
        travel.watch(lambda w, t: posted.append((w, t)), datetime(2026, 12, 14, 11, 0), {6}, {}, rows=[ev],
                     ask=unsure, mail=lambda *a: True)
        self.assertEqual([w for w, _ in posted], ["now"])
        title, text = travel.card("now", posted[0][1], datetime(2026, 12, 14, 11, 0))
        self.assertEqual(title, "⏰ Meeting with Avi at 12:00")
        self.assertIn("in case it's in person", text)
        for minutes in (5, 60, 90):                             # once, and no "way home" card
            travel.watch(lambda w, t: posted.append((w, t)), datetime(2026, 12, 14, 11, 0) + timedelta(minutes=minutes),
                         {6}, {}, rows=[ev] if minutes < 60 else [], ask=unsure, mail=lambda *a: True)
        self.assertEqual(len(posted), 1)

    def test_clearly_nearby_or_online_gets_nothing_and_the_mail_can_settle_it(self):
        travel.watch(lambda w, t: None, NOW, {6}, {}, ask=lambda p: '{"trip": false, "sure": true}',
                     rows=[{**UNSURE_EV, "key": "90@1797256800", "title": "Tenants' meeting"}])
        travel.watch(lambda w, t: None, NOW, {6}, {}, ask=lambda p: '{"trip": false, "sure": false}',
                     rows=[{**UNSURE_EV, "key": "91@1797256800", "location": "https://zoom.us/j/1"}])
        trips = travel._load().get("trips")
        self.assertEqual(list(trips), ["91@1797256800"])          # online: only its 🎥 join card
        self.assertEqual((trips["91@1797256800"]["join"], trips["91@1797256800"]["heads_up"]), ("https://zoom.us/j/1", False))
        del trips["91@1797256800"]
        d = travel._load(); d["trips"] = {}; travel._save(d)

        def mail(ev, cfg, before):
            travel.look_in_mail(ev, cfg, before, ask=lambda p: '{"trip": false, "sure": true, "found": "a video call"}')
        travel.watch(lambda w, t: None, NOW, {6}, {}, rows=[UNSURE_EV], ask=lambda p: '{"trip": false, "sure": false}',
                     mail=mail)
        self.assertTrue(travel._load()["trips"][UNSURE_EV["key"]]["heads_up"])
        travel.watch(lambda w, t: None, NOW + timedelta(minutes=5), {6}, {}, rows=[UNSURE_EV],
                     ask=lambda p: '{"trip": false, "sure": false}', mail=mail)
        self.assertNotIn(UNSURE_EV["key"], travel._load()["trips"])

    def test_an_online_session_gets_its_join_link_ten_minutes_before(self):
        """Owner, 2026-12-19 (after Muse): "connect early", with the link to hand."""
        posted = []
        online = lambda p: '{"trip": false, "sure": true}'     # noqa: E731
        ev = {**UNSURE_EV, "title": "Coaching call", "location": "",
              "notes": "Join: https://us02web.zoom.us/j/123?pwd=abc. See you!"}
        travel.watch(lambda w, t: posted.append((w, t)), NOW, {6}, {}, rows=[ev], ask=online)
        trip = travel._load()["trips"][ev["key"]]
        self.assertEqual((trip["join"], trip["leave"]), ("https://us02web.zoom.us/j/123?pwd=abc", "2026-12-14T11:50"))
        travel.watch(lambda w, t: posted.append((w, t)), datetime(2026, 12, 14, 11, 49), {6}, {}, rows=[ev], ask=online)
        self.assertEqual(posted, [])
        for minute in (50, 55):                                   # once
            travel.watch(lambda w, t: posted.append((w, t)), datetime(2026, 12, 14, 11, minute), {6}, {}, rows=[ev],
                         ask=online)
        self.assertEqual([w for w, _ in posted], ["now"])
        title, text = travel.card("now", posted[0][1], datetime(2026, 12, 14, 11, 50))
        self.assertEqual(title, "🎥 Coaching call at 12:00 (in 10 min)")
        [(label, cmd)] = travel.buttons(posted[0][1])
        self.assertEqual(label, "🎥 Join")
        self.assertIn("us02web.zoom.us/j/123", cmd)

    def test_rain_when_leaving_makes_it_fifteen_minutes_earlier(self):
        """Owner, 2026-12-20 (after Muse): "Rain starts around pickup today. I'd leave about 15 minutes earlier." """
        near = lambda p: '{"trip": true, "where": "Herzl St 5", "label": "Barber", "minutes": 5, "sure": true}'  # noqa: E731
        cfg = {"google_key": "k", "home": "Home St 1"}

        def routes(o, d, when, key, **kw):
            return [{"leave": datetime(2026, 12, 14, 11, 30), "depart": datetime(2026, 12, 14, 11, 35),
                     "arrive": datetime(2026, 12, 14, 11, 38), "legs": "Bus 1 from A → B", "walk": 3,
                     "rides": [], "changes": 0}]
        asked = []
        travel.watch(lambda w, t: None, NOW, {6}, cfg, rows=[DENTIST_EV], ask=near, routes=routes,
                     wet=lambda t: asked.append(t) or 70)
        trip = travel._load()["trips"][DENTIST_EV["key"]]
        self.assertEqual(asked, [datetime(2026, 12, 14, 11, 30)])        # the hour of leaving
        self.assertEqual((trip["leave"], trip["rain"]), ("2026-12-14T11:15", 70))
        _, text = travel.card("ahead", {**trip, "key": DENTIST_EV["key"]}, datetime(2026, 12, 14, 10, 55))
        self.assertIn("🌧 Rain likely then (70%), so I made it 15 minutes earlier.", text)
        d = travel._load(); d["trips"] = {}; d["seen"] = {}; travel._save(d)
        travel.watch(lambda w, t: None, NOW, {6}, cfg, rows=[DENTIST_EV], ask=near, routes=routes, wet=lambda t: 20)
        trip = travel._load()["trips"][DENTIST_EV["key"]]
        self.assertEqual(trip["leave"], "2026-12-14T11:30")
        self.assertNotIn("rain", trip)

    def test_only_known_meeting_sites_are_joined(self):
        self.assertEqual(travel.join_link({"location": "https://zoom.us.example.net/j/1"}), "")
        self.assertEqual(travel.join_link({"location": ""}, "http://meet.google.com/abc"), "")   # https only
        self.assertEqual(travel.join_link({"location": "meet https://meet.google.com/abc-defg-hij."}),
                         "https://meet.google.com/abc-defg-hij")

    def test_the_judge_is_told_that_in_doubt_in_person_is_a_trip(self):
        self.assertIn("when in doubt, it's a trip", travel.JUDGE.replace("\\\n", ""))

    def test_a_card_already_out_is_put_up_again_once_the_mail_says_where(self):
        """Owner, 2026-12-15: the 🚶 card said "I took ." and no bus: the mail's answer came 24s after it."""
        posted, answer = [], {}

        def mail(ev, cfg, before):
            answer.update(ev=ev, cfg=cfg, before=before)
        late = {**UNSURE_EV, "begin": NOW + timedelta(minutes=30)}
        ask = lambda p: '{"trip": true, "where": "", "label": "Meeting", "minutes": 35, "sure": false}'   # noqa: E731
        travel.watch(lambda w, t: posted.append((w, t)), NOW, {6}, {}, rows=[late], ask=ask, mail=mail)
        self.assertEqual([w for w, _ in posted], ["now"])
        _, text = travel.card("now", posted[0][1], NOW)
        self.assertIn("I couldn't tell where it is from the calendar", text)
        self.assertNotIn("I took .", text)
        travel.look_in_mail(answer["ev"], answer["cfg"], answer["before"], ask=lambda p: (
            '{"trip": true, "where": "Oak School, Haifa", "label": "Meeting", "minutes": 35, "sure": true, '
            '"found": "the school\'s email: Oak School"}'))
        travel.watch(lambda w, t: posted.append((w, t)), NOW + timedelta(minutes=1), {6}, {}, rows=[late], ask=ask,
                     mail=mail)                                     # a minute later, not at the 5-minute look
        self.assertEqual([w for w, _ in posted], ["now", "now"])
        self.assertEqual(posted[1][1]["where"], "Oak School, Haifa")
        _, text = travel.card("now", posted[1][1], NOW + timedelta(minutes=1))
        self.assertIn("📧 From your email: the school's email: Oak School", text)
        travel.watch(lambda w, t: posted.append((w, t)), NOW + timedelta(minutes=2), {6}, {}, rows=[late], ask=ask,
                     mail=mail)
        self.assertEqual(len(posted), 2)                            # once


class HomeStopTests(unittest.TestCase):
    """Owner, 2026-12-15 (with Maps' route from a stop a few minutes' walk away): routes start at the stop
    the owner walks to, not the neighbourhood's middle, and the walk to it comes first."""

    def test_routes_start_at_the_home_stop_and_leave_allows_the_walk(self):
        seen = []

        def routes(origin, dest, when, key, depart=False):
            seen.append(origin)
            dep = when - timedelta(minutes=20)
            return [{"leave": dep - timedelta(minutes=travel.WALK_PAD), "depart": dep, "arrive": when,
                     "legs": f"🚌 18 {dep:%H:%M} from Junction", "walk": 0, "changes": 0,
                     "rides": [{"line": "18", "rail": False, "from": "Junction", "to": "School",
                                "dep": dep.isoformat(timespec="minutes"), "lat": None, "lon": None}]}]
        cfg = {"home": "Neighbourhood, City", "home_stop": "32.1, 34.8", "home_walk": 5, "google_key": "k"}
        p = travel.plan(DENTIST_EV, {"where": "School, City", "minutes": 30, "sure": True}, cfg, routes)
        self.assertEqual(seen[0], "32.1, 34.8")
        self.assertIn("🚌 18", p["how"])
        plain = travel.plan(DENTIST_EV, {"where": "School, City", "minutes": 30, "sure": True},
                            {**cfg, "home_stop": ""}, routes)
        self.assertEqual(seen[-1], "Neighbourhood, City")
        self.assertEqual(plain["leave"] - p["leave"], timedelta(minutes=5))
        self.assertEqual(travel._waypoint("32.1, 34.8"),
                         {"location": {"latLng": {"latitude": 32.1, "longitude": 34.8}}})
        self.assertEqual(travel._waypoint("Neighbourhood, City"), {"address": "Neighbourhood, City"})


class FamilyCalendarTooTests(unittest.TestCase):
    """Owner, 2026-12-15: two Family-calendar appointments were missed ("Journey Planner, you let me down!"):
    "yes family calendar too as a general rule"."""

    OUT = ("Row: 0 event_id=6924, title=Speech therapist, begin=1797336900000, end=1797340500000, allDay=0, "
           "calendar_id=4, eventLocation=, selfAttendeeStatus=0, eventStatus=1\n"
           "Row: 1 event_id=7212, title=Coaching session (#72694), begin=1797314400000, end=1797318000000, allDay=0, "
           "calendar_id=4, eventLocation=, selfAttendeeStatus=0, eventStatus=1\n"
           "Row: 2 event_id=7211, title=Coaching  session (#72694), begin=1797314400000, end=1797318000000, "
           "allDay=0, calendar_id=6, eventLocation=, selfAttendeeStatus=1, eventStatus=1\n")

    def test_both_calendars_are_read_and_a_copy_counts_once_the_personal_one_kept(self):
        from automations import calendars
        ids = calendars.own_ids({"Personal": 6, "Family": 4, "Other": 9})
        self.assertEqual(ids, [6, 4])
        rows = travel.parse_rows(self.OUT, ids, datetime.fromtimestamp(1797300000))
        self.assertEqual([(r["key"], r["calendar_id"]) for r in rows],
                         [("7211@1797314400", 6), ("6924@1797336900", 4)])

    def test_the_watch_reads_personal_and_family_by_default(self):
        from automations import actions
        with mock.patch.object(travel, "config", return_value={}), \
             mock.patch.object(travel, "watch") as watch:
            actions.travel_watch(calendars={"Personal": 6, "Family": 4})
        self.assertEqual(watch.call_args.kwargs["ids"], [6, 4])

    def test_sessions_count_a_copy_once(self):
        from automations import sessions
        row = {"event_id": 1, "title": "Coaching", "begin": 1797314400000, "end": 1797318000000, "rrule": "",
               "original": "", "all_day": False, "declined": False, "free": False, "cancelled": False}
        rows = [{**row, "calendar_id": 4, "event_id": 2}, {**row, "calendar_id": 6}]
        with mock.patch.object(sessions.calendar_copy, "instances", return_value=rows):
            got = sessions.events(datetime.fromtimestamp(1797300000), [6, 4], timedelta(days=1))
        self.assertEqual([(e["event_id"], e["calendar_id"]) for e in got], [(1, 6)])
