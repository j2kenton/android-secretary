"""When to leave for an appointment, by bus, allowing plenty of time (owner, 2026-12-14: "not the way they
normally do it, if you're super optimistic... a realistic, allowing plenty of time"; "best effort, and if in
doubt, let's be cautious, allow extra time... we can learn from that and improve as we go").

Every few minutes the next day of the calendars in private.toml [travel] calendars (default: Personal and
Family, an event in both counted once) is read from the phone, with each event's location. A new event is looked at once by the assistant: in person, away
from home? Where, and roughly how long by public transport, cautiously? Online events (a link for a place) never
get that far. For each one that's a trip:

- the leave time: with a Google Maps key ([travel] google_key, the Routes API), of the routes that arrive
  SLACK_EARLY minutes early, the one before the last (the plan), with the last named as the backup;
  without one, the estimate padded (x PAD + EARLY), and never less than FLOOR minutes ("if it seems to be
  somewhere in [the city], just remind me an hour in advance");
- a 🚌 card AHEAD minutes before it, and a 🚶 "leave now" card at it, each with the bus (line, time, stop) and
  🗺 Routes (Google Maps, by public transport). No ✓ Leaving button (owner, 2026-12-15: "I don't know why we
  need the button"): a swipe does as much.

Anything in person gets its first card at least HEADS_UP (an hour) before it starts (owner, 2026-12-15), unless
it's clearly a short walk from home; an event that may or may not be in person (the judge isn't sure, and the mail
doesn't settle it) gets one ⏰ heads-up card an hour before, with no route.

Where trips start: [travel] home_stop, the stop the owner walks to ("lat,lon", or its name), and home_walk,
the minutes on foot to it (owner, 2026-12-15: a bus from a stop a few minutes' walk away; "home" alone is the
neighbourhood's middle, nearer another line's stop, and Google picked that one). Without it, "home".

Places the owner goes often: [travel.places] {"words in the title" = "address", or a table {address, minutes}}.

An event that doesn't say enough on its own (owner, 2026-12-15: "maybe we have stored the information somewhere, or
maybe we can just check my emails about it"): the judge also sees the event's notes (the description) and where
earlier events like it were; if it's still unsure, the assistant searches and reads Gmail (read-only) for the
booking or invitation, in the background, once per event, and the trip is planned again from what it found.

Nothing here writes to a calendar or sends anything. var/travel.json keeps each event's verdict and each trip.
"""

from __future__ import annotations

import json
import logging
import math
import re
import shlex
import threading
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from . import android, paths
from .paths import VAR, write_atomic

log = logging.getLogger("automations")

STORE = VAR / "travel.json"
STOPS = VAR / "travel-stops.json"        # stop position -> its code, for live arrivals
MAILED = VAR / "travel-mail.json"        # what the mail said about unclear events, from the background look
NOTES_MAX = 600                          # characters of an event's description shown to the judge
_MAIL_BUSY = threading.Lock()            # one mail look at a time
LOOK_EVERY = timedelta(minutes=5)
SPAN = timedelta(hours=26)
AHEAD = timedelta(minutes=20)       # the 🚌 card, this long before the leave time
HOME_AFTER = timedelta(minutes=30)  # the 🏠 card, this long after the start
HOME_UNTIL = timedelta(hours=3)
HOME_ALT_BONUS = 5                  # on the way home, other lines that would do count for more (no stranding)
FLOOR = 60                          # minutes: never less (owner: "just remind me an hour in advance")
HEADS_UP = timedelta(hours=1)       # the first card for anything in person, at least this long before it starts
                                    # (owner, 2026-12-15: "a minimum of a 1-hour heads-up... if in doubt, default
                                    # to at least a 1-hour heads-up"), unless it's clearly a short walk away
PAD = 1.0                           # the estimate (already a cautious one: 1.3 on top was 40 minutes earlier than
                                    # the owner really left, 2026-12-14), times this...
EARLY = 10                          # ...plus this: arrive about 10 minutes early
SLACK_EARLY = 20                    # with Google: the plan arrives this early; the backup at least BACKUP_EARLY
BACKUP_EARLY = 5
WALK_PAD = 5                        # with Google: extra minutes before the first walk
# Weighing routes (owner, 2026-12-14): "significantly better to take fewer buses wherever possible... even worth
# walking a bit more"; several lines going the same way "also has some weight... I'm not relying on one specific
# bus"; the light rail "more reliable in terms of time". In minutes, against how early one has to leave:
CHANGE_COST = 15                    # each change
RAIL_BONUS = 5                      # each light rail / train ride
ALT_BONUS = 3                       # each other line to the same stop as the first ride (up to 3)
RAIL = {"LIGHT_RAIL", "TRAM", "RAIL", "HEAVY_RAIL", "SUBWAY", "METRO_RAIL"}
HOME = ""                           # private.toml [travel] home
LIVE = "https://curlbus.app"
RAIN_PCT = 50                       # rain this likely in the hour of leaving ...
RAIN_EARLIER = timedelta(minutes=15)  # ... leaves this much earlier (owner, 2026-12-20, after Muse)
JOIN = timedelta(minutes=10)        # the 🎥 card, this long before an online session (owner, 2026-12-19, after Muse)
MEETING = re.compile(r"https://(?:[\w-]+\.)*(?:zoom\.us|meet\.google\.com|teams\.microsoft\.com|teams\.live\.com|"
                     r"whereby\.com|webex\.com)/[^\s<>\"')\]]+", re.I)   # only these sites' links are opened
ONLINE = re.compile(r"^\s*(https?://|www\.)|meet\.google|zoom\.us|teams\.microsoft", re.I)

FIELDS = "event_id:title:begin:end:allDay:calendar_id:eventLocation:selfAttendeeStatus:eventStatus"
ROW = re.compile(r"event_id=(?P<event>\d+), title=(?P<title>.*), begin=(?P<begin>\d+), end=(?P<end>\d+), "
                 r"allDay=(?P<allDay>\d), calendar_id=(?P<cal>\d+), eventLocation=(?P<loc>.*), "
                 r"selfAttendeeStatus=(?P<self>\d+), eventStatus=(?P<status>\w+)\s*$")

JUDGE = """You help the owner get to appointments on time by public transport. They live in {home} and \
don't drive. An event from their calendar:

Title: {title}
When: {when}
Location field: {location}
Notes (the event's description): {notes}
Places they go to (words in a title -> address): {places}
Earlier events like this one (title -> where they went): {earlier}

Do they have to go somewhere in person for it, away from home? Online calls, interviews, coaching \
sessions with a video link, reminders, deadlines and work blocks are not trips. Anything in person is a trip unless \
it's clearly a short walk from home in their own area (their own building, their street, a few minutes on foot): \
when in doubt, it's a trip.
If it is a trip, say where, as you'd type it into a map (an address if the title or location gives one, else \
the neighbourhood or place and the city: "City Centre, Haifa"), a short label for a card ("Dentist, centre"), and \
a cautious door-to-door estimate in minutes by bus or light rail from home, at that time of day: walking, \
waiting and changes included, not the optimistic app figure. A video link added to an event by the calendar \
doesn't by itself make it online. If unsure where it is, or whether it's in person at all, say so (sure: false);
unsure whether it's in person at all: trip false, sure false.

Answer with one line of JSON and nothing else:
{{"trip": true or false, "where": "...", "label": "...", "minutes": 45, "sure": true or false}}"""

MAIL = """Step 1: call ToolSearch with query "select:mcp__claude_ai_Gmail__search_threads,mcp__claude_ai_Gmail__get_thread".
You may only search and read Gmail: never send, reply, draft, label, archive or delete.
The event below doesn't say clearly enough where it is or whether the owner goes there in person. Search Gmail for \
the email about it: a booking, confirmation, invitation, reminder or change. Start with this query: {query}
You may try up to two other searches (the business, the person, the place). Read the likely matches in full with \
get_thread, forwarded and quoted parts too. Then answer from what the mail says; where it says nothing, from the \
event alone. Never make up an address.

{judge}
Add two fields to the JSON: "found": what the email says about where it is or how it's held, in a few words \
("" if no email is about it), and "thread": the id of that email's thread ("" if none)."""


# --- settings, store --------------------------------------------------------------------------------------

def config() -> dict:
    try:
        return tomllib.loads(paths.PRIVATE.read_text(encoding="utf-8")).get("travel", {}) or {}
    except (AttributeError, OSError, tomllib.TOMLDecodeError):
        return {}


def _load() -> dict:
    try:
        return json.loads(STORE.read_text())
    except (OSError, ValueError):
        return {}


def _save(d: dict) -> None:
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1))
    tmp.replace(STORE)


# --- the calendar -----------------------------------------------------------------------------------------

def events(now: datetime, ids) -> list[dict] | None:
    """Timed events starting in the next SPAN in calendars `ids`: [{key, title, begin, location}]; None if
    the phone can't be read."""
    b, e = int(now.timestamp() * 1000), int((now + SPAN).timestamp() * 1000)
    out = android.adb_output(f"content query --uri content://com.android.calendar/instances/when/{b}/{e} "
                             f"--projection {FIELDS}", timeout=20)
    if out is None:
        return None
    return parse_rows(out, ids, now)


def parse_rows(out: str, ids, now: datetime) -> list[dict]:
    """The timed events to come in calendars `ids` (in order of preference: an event in two is kept once)."""
    from . import calendars
    rows = []
    for line in out.splitlines():
        m = ROW.search(line)
        if not m or int(m["cal"]) not in ids or m["allDay"] == "1" or m["self"] == "2" or m["status"] == "2":
            continue
        begin = datetime.fromtimestamp(int(m["begin"]) / 1000)
        if begin <= now:
            continue
        loc = "" if m["loc"] == "NULL" else m["loc"].strip()
        rows.append({"key": f"{m['event']}@{int(m['begin']) // 1000}", "title": m["title"].strip(),
                     "begin": begin, "location": loc, "calendar_id": int(m["cal"])})
    rows = calendars.one_each(rows, ids if isinstance(ids, (list, tuple)) else sorted(ids))
    return sorted(rows, key=lambda r: r["begin"])


def notes(key: str) -> str:
    """The event's description (often where the address or the video link is); "" if none or unreadable."""
    try:
        event_id = int(key.split("@")[0])
    except ValueError:
        return ""
    out = android.adb_output("content query --uri content://com.android.calendar/events "
                             f"--projection _id:description --where \"_id={event_id}\"", timeout=15) or ""
    m = re.search(r"description=(.*)", out, re.S)
    text = m[1].strip() if m else ""
    text = re.sub(r"-::~[:~]*-", "", "" if text == "NULL" else text)        # Google's "do not edit" fences
    return re.sub(r"\n\s*\n+", "\n", text).strip()[:NOTES_MAX]


# --- is it a trip, and where ------------------------------------------------------------------------------

def places(cfg: dict) -> dict[str, dict]:
    """[travel.places]: {"words": "address"} or {"words": {address, minutes}} -> {"words": {address, minutes}}."""
    out = {}
    for k, v in (cfg.get("places") or {}).items():
        out[k.lower()] = {"address": v, "minutes": 0} if isinstance(v, str) else \
            {"address": str(v.get("address", "")), "minutes": int(v.get("minutes", 0) or 0)}
    return out


def known_place(title: str, cfg: dict) -> dict | None:
    t = title.lower()
    for words, p in places(cfg).items():
        if all(w in t for w in words.split()):
            return {"trip": True, "where": p["address"], "label": title[:40], "minutes": p["minutes"],
                    "sure": True, "known": True}
    return None


def earlier(title: str, d: dict, key: str = "") -> list[str]:
    """Where earlier events like this one were, from the trips kept (30 days): "title -> where", surest first."""
    from . import calendars
    out = []
    for k, t in sorted(d.get("trips", {}).items(), key=lambda kt: not kt[1].get("sure", True)):
        if k != key and t.get("where") and calendars.same(title, t.get("title", "")):
            line = f"{t['title']} -> {t['where']}" + ("" if t.get("sure", True) else " (not sure)")
            if line not in out:
                out.append(line)
    return out[:3]


def _prompt(ev: dict, cfg: dict, before: list[str] | None = None) -> str:
    places_ = "; ".join(f"{k} -> {v['address']}" for k, v in places(cfg).items()) or "none yet"
    return JUDGE.format(home=cfg.get("home") or "(not given: assume the city the place is in)", title=ev["title"],
                        location=ev["location"] or "(empty)", notes=ev.get("notes") or "(none)",
                        when=ev["begin"].strftime("%A %d %b %H:%M"), places=places_,
                        earlier="; ".join(before or []) or "none")


def _verdict(text: str) -> dict | None:
    for line in reversed(str(text).strip().splitlines()):
        try:
            d = json.loads(line.strip().strip("`"))
        except ValueError:
            continue
        if isinstance(d, dict) and "trip" in d:
            found = str(d.get("found") or "").strip()[:100]
            thread = str(d.get("thread") or "").strip()
            extra = {"found": found, **({"thread": thread} if re.fullmatch(r"[0-9a-f]{12,24}", thread) else {})} \
                if found else {}
            if not d.get("trip"):
                return {"trip": False, "sure": d.get("sure") is not False, **extra}
            return {"trip": True, "where": str(d.get("where") or "").strip()[:120],
                    "label": str(d.get("label") or "").strip()[:40],
                    "minutes": max(0, int(d.get("minutes") or 0)), "sure": bool(d.get("sure")), **extra}
    return None


def judge(ev: dict, cfg: dict, ask=None, before: list[str] | None = None) -> dict | None:
    """The verdict on one event: {trip, where, label, minutes, sure}; None if the assistant couldn't say
    (asked again next time). `before`: where earlier events like it were (earlier())."""
    if ONLINE.search(ev["location"]):
        return {"trip": False}
    if found := known_place(ev["title"], cfg):
        return found
    if ask is None:
        from . import assistant

        def ask(p):
            return assistant.ask(assistant.settings(), p, timeout=120)
    try:
        text = ask(_prompt(ev, cfg, before))
    except Exception as e:                       # noqa: BLE001 - any failure: try again on the next look
        log.warning("travel: couldn't judge %r (%s)", ev["title"], e)
        return None
    v = _verdict(text)
    if v is None:
        log.warning("travel: no verdict on %r", ev["title"])
    elif v.get("trip") and not v["label"]:
        v["label"] = ev["title"][:40]
    return v


def in_doubt(v: dict, ev: dict) -> bool:
    """Not judged a trip, but not sure it isn't one (it may be in person): it gets an hour's heads-up. An online
    link or a known place is sure."""
    return not v.get("trip") and v.get("sure", True) is False and not ONLINE.search(ev.get("location") or "")


def heads_up(ev: dict, now: datetime) -> dict:
    """A heads-up an hour before an event that may be in person (no route: where it is isn't known)."""
    begin = ev["begin"]
    return {"title": ev["title"], "label": ev["title"][:40], "where": ev.get("location") or "", "sure": False,
            "minutes": 0, "begin": begin.isoformat(), "leave": (begin - HEADS_UP).isoformat(timespec="minutes"),
            "how": "", "backup": "", "live": None, "found": "", "heads_up": True,
            "planned_at": now.isoformat(timespec="minutes")}


def join_link(ev: dict, notes: str = "") -> str:
    """The video-call link in the event's place or notes, on a known meeting site; "" if none."""
    for text in (ev.get("location") or "", notes or ""):
        m = MEETING.search(text)
        if m:
            return m[0].rstrip(".,;")
    return ""


def join(ev: dict, link: str, now: datetime) -> dict:
    """A 🎥 card JOIN minutes before an online session, which opens its link (no trip, no way home)."""
    return {**heads_up(ev, now), "heads_up": False, "join": link,
            "leave": (ev["begin"] - JOIN).isoformat(timespec="minutes")}


def rain_at(when: datetime) -> int | None:
    """The chance of rain (%) in the hour of `when` where the phone is ([location]); None if not known."""
    from . import location, weather
    place = location.get()
    if not place:
        return None
    try:
        data = weather.fetch(*place)
    except weather.WeatherError:
        return None
    h = data.get("hourly") or {}
    at = when.strftime("%Y-%m-%dT%H:00")
    return next((int(p or 0) for t, p in zip(h.get("time") or [], h.get("precipitation_probability") or [])
                 if t == at), None)


def unclear(v: dict) -> bool:
    """A verdict worth checking the mail for: the assistant wasn't sure (a known place or an online link is)."""
    return v.get("sure", True) is False and not v.get("known")


def mail_query(title: str) -> str:
    from . import calendars
    words = sorted(calendars.words(title), key=lambda w: (not w.isdigit(), w))[:4]  # a booking number first
    return "newer_than:60d -in:sent -in:drafts " + " ".join(f'"{w}"' for w in words) if words else ""


def mail_judge(ev: dict, cfg: dict, before: list[str] | None = None, ask=None) -> dict | None:
    """The verdict again, after the assistant has read the mail about the event (Gmail, read-only)."""
    query = mail_query(ev["title"])
    if not query:
        return None
    if ask is None:
        from . import claude, digest

        def ask(p):
            return claude.ask(p, ["ToolSearch", *digest.GMAIL_READ_TOOLS], model="sonnet", timeout=180,
                              attempts=1, require_tool=digest.GMAIL_READ_TOOLS[0]).text
    try:
        v = _verdict(ask(MAIL.format(query=query, judge=_prompt(ev, cfg, before))))
    except Exception as e:                       # noqa: BLE001 - no mail look: the first verdict stands
        log.warning("travel: couldn't read the mail about %r (%s)", ev["title"], e)
        return None
    if v and v.get("trip") and not v["label"]:
        v["label"] = ev["title"][:40]
    return v


def _mailed() -> dict:
    try:
        return json.loads(MAILED.read_text())
    except (OSError, ValueError):
        return {}


def look_in_mail(ev: dict, cfg: dict, before: list[str] | None = None, ask=None) -> None:
    """mail_judge() for one event, its answer kept in MAILED for the next watch() ({} when the mail said nothing)."""
    with _MAIL_BUSY:
        v = mail_judge(ev, cfg, before, ask)
        d = _mailed()
        d[ev["key"]] = v if v and v.get("found") else {}
        cutoff = (datetime.now() - timedelta(days=2)).timestamp()
        d = {k: x for k, x in d.items() if k == ev["key"] or int(k.split("@")[1]) >= cutoff}   # this one: kept
        write_atomic(MAILED, json.dumps(d, ensure_ascii=False))
    log.info("travel: mail about %r: %s", ev["title"], (v or {}).get("found") or "nothing")


def _look_in_background(ev: dict, cfg: dict, before: list[str]) -> bool:
    """Start look_in_mail() on its own thread (it takes a minute or two); False if one is still running."""
    if _MAIL_BUSY.locked() or android.TESTING:  # tests pass their own `mail`: never the real Gmail
        return False
    threading.Thread(target=look_in_mail, args=(dict(ev), cfg, before), name="travel-mail", daemon=True).start()
    return True


# --- when to leave ----------------------------------------------------------------------------------------

def lead_minutes(minutes: int, floor: int = FLOOR) -> int:
    """Minutes before the start to leave: the estimate padded (x PAD + EARLY), rounded up to 5, at least `floor`."""
    return max(floor, 5 * math.ceil((minutes * PAD + EARLY) / 5))


def _secs(s) -> int:
    return int(str(s or "0s").rstrip("s") or 0)


def _t(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone().replace(tzinfo=None)


def summarise(route: dict) -> dict | None:
    """A Routes API route -> {leave (first departure less the walk before it), depart, arrive, legs: text}."""
    steps = [s for leg in route.get("legs", []) for s in leg.get("steps", [])]
    walk, after, parts, rides, first, arrive = 0, 0, [], [], None, None
    for s in steps:
        td = s.get("transitDetails")
        if not td:
            if first is None:
                walk += _secs(s.get("staticDuration"))
            else:
                after += _secs(s.get("staticDuration"))     # the walk at the other end (and between rides)
            continue
        after = 0
        sd = td.get("stopDetails", {})
        dep, arr = _t(sd["departureTime"]), _t(sd["arrivalTime"])
        line = td.get("transitLine", {})
        kind = (line.get("vehicle", {}).get("type") or "BUS").upper()
        name = line.get("nameShort") or line.get("name") or "?"
        what = {"BUS": "🚌", "LIGHT_RAIL": "🚊", "TRAM": "🚊", "RAIL": "🚆", "HEAVY_RAIL": "🚆"}.get(kind, "🚌")
        stop = sd.get("departureStop", {}).get("name", "")
        parts.append(f"{what} {name} {dep:%H:%M} from {stop}".strip())
        ll = sd.get("departureStop", {}).get("location", {}).get("latLng", {})
        rides.append({"line": name, "rail": kind in RAIL, "from": stop, "dep": dep.isoformat(timespec="minutes"),
                      "to": sd.get("arrivalStop", {}).get("name", ""),
                      "lat": ll.get("latitude"), "lon": ll.get("longitude")})
        first = first or dep
        arrive = arr
    if first is None:
        return None
    leave = (first - timedelta(seconds=walk) - timedelta(minutes=WALK_PAD)).replace(second=0, microsecond=0)
    arrive += timedelta(seconds=after)
    return {"leave": leave, "depart": first, "arrive": arrive, "legs": " → ".join(parts),
            "walk": round(walk / 60), "rides": rides, "changes": len(rides) - 1}


LATLON = re.compile(r"\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*")


def _waypoint(place: str) -> dict:
    """A Routes API waypoint: "32.08,34.78" is a point, anything else an address."""
    m = LATLON.fullmatch(place)
    return {"location": {"latLng": {"latitude": float(m[1]), "longitude": float(m[2])}}} if m else {"address": place}


def start(cfg: dict) -> tuple[str, int]:
    """(where routes start and end, minutes on foot from home to it): the home stop if set, else home."""
    stop = str(cfg.get("home_stop") or "").strip()
    if stop:
        return stop, max(0, int(cfg.get("home_walk", 0) or 0))
    return cfg.get("home_address") or cfg.get("home", HOME), 0


def maps_home(cfg: dict) -> str:
    """Where 🗺 Routes home goes: the street address when it's kept, else Google Maps' own saved "Home" (the
    neighbourhood alone would be its middle; owner, 2026-12-15: "home is normally what I search for")."""
    return str(cfg.get("home_address") or "").strip() or "Home"


def google_routes(origin: str, dest: str, when: datetime, key: str, opener=urllib.request.urlopen,
                  depart: bool = False) -> list[dict]:
    """Routes API, by public transport, arriving by `when` (or leaving from it, `depart`): each route
    summarised (summarise)."""
    body = {"origin": _waypoint(origin), "destination": _waypoint(dest), "travelMode": "TRANSIT",
            ("departureTime" if depart else "arrivalTime"): when.astimezone().isoformat(),
            "computeAlternativeRoutes": True, "languageCode": "en", "regionCode": "IL"}
    req = urllib.request.Request(
        "https://routes.googleapis.com/directions/v2:computeRoutes", data=json.dumps(body).encode(), method="POST",
        headers={"Content-Type": "application/json", "X-Goog-Api-Key": key,
                 "X-Goog-FieldMask": "routes.legs.steps.staticDuration,routes.legs.steps.transitDetails"})
    with opener(req, timeout=20) as r:
        data = json.loads(r.read())
    return [s for s in (summarise(rt) for rt in data.get("routes", [])) if s]


def _changes(r: dict) -> int:
    return r.get("changes", r["legs"].count("→"))


def alternatives(r: dict, pool) -> list[str]:
    """Other lines in `pool` whose first ride goes from near the same start to the same stop as `r`'s: any of
    them will do (owner: "whichever comes")."""
    first = (r.get("rides") or [{}])[0]
    if not first.get("to"):
        return []
    return sorted({o["rides"][0]["line"] for o in pool if o.get("rides") and o["rides"][0]["to"] == first["to"]
                   and o["rides"][0]["line"] != first["line"]})


def score(r: dict, begin: datetime, pool) -> float:
    """Lower is better: minutes from leaving to the start, plus CHANGE_COST a change, less RAIL_BONUS a rail
    ride and ALT_BONUS for each other line that would do for the first ride."""
    rail = sum(1 for x in r.get("rides", []) if x.get("rail"))
    return ((begin - r["leave"]).total_seconds() / 60 + CHANGE_COST * _changes(r) - RAIL_BONUS * rail
            - ALT_BONUS * min(3, len(alternatives(r, pool))))


def pick(pool: list[dict], begin: datetime) -> tuple[dict | None, dict | None]:
    """(plan, backup) from all the routes found. Of those arriving SLACK_EARLY early, the best by score(); if
    it's the last of its kind (the same lines), the one before it is the plan and it's the backup ("allowing
    plenty of time"); otherwise the backup is the next later one arriving at least BACKUP_EARLY early, the same
    lines first."""
    uniq = list({r["legs"]: r for r in pool}.values())
    viable = [r for r in uniq if r["arrive"] <= begin - timedelta(minutes=SLACK_EARLY)]
    if not viable:
        return None, None
    best = min(viable, key=lambda r: (score(r, begin, uniq), r["depart"]))
    kind = lambda r: tuple(x["line"] for x in r.get("rides", [])) or r["legs"]     # noqa: E731
    same = sorted((r for r in viable if kind(r) == kind(best)), key=lambda r: r["depart"])
    before = [r for r in same if r["depart"] < best["depart"]]
    if not before and same[-1] is best:
        before = sorted((r for r in uniq if kind(r) == kind(best) and r["depart"] < best["depart"]),
                        key=lambda r: r["depart"])
    if before and best is same[-1]:
        return before[-1], best
    later = sorted((r for r in uniq if r["depart"] > best["depart"]
                    and r["arrive"] <= begin - timedelta(minutes=BACKUP_EARLY)),
                   key=lambda r: (kind(r) != kind(best), r["depart"]))
    return best, (later[0] if later else None)


def live_spec(r: dict, pool) -> dict | None:
    """What the live line watches: the first ride's line (and the others that would do) at its stop."""
    first = (r.get("rides") or [{}])[0]
    if first.get("lat") is None or first.get("rail"):
        return None
    return {"lines": [first["line"], *alternatives(r, pool)], "lat": first["lat"], "lon": first["lon"],
            "stop": first.get("from", ""), "dep": first.get("dep", "")}


def describe(r: dict, pool) -> str:
    n = _changes(r)
    text = r["legs"] + (" (direct)" if n == 0 else f" ({n} change{'s' * (n > 1)})")
    alts = alternatives(r, pool)
    if alts:
        text += f"\nor any of {', '.join(alts)} to {r['rides'][0]['to']}"
    return text


def plan(ev: dict, verdict: dict, cfg: dict, routes=None) -> dict:
    """{leave, how, backup}: with Google, pick() from the routes arriving by SLACK_EARLY and BACKUP_EARLY
    before the start; else the padded estimate, never under FLOOR minutes."""
    begin, (home, walk) = ev["begin"], start(cfg)
    key = cfg.get("google_key", "")
    if key and home and verdict.get("where"):
        routes = routes or google_routes
        try:
            pool = [r for early in (SLACK_EARLY, BACKUP_EARLY)
                    for r in routes(home, verdict["where"], begin - timedelta(minutes=early), key)]
        except Exception as e:                   # noqa: BLE001 - no route: the estimate
            log.warning("travel: no Google route for %r (%s)", ev["title"], e)
            pool = []
        main, backup = pick(pool, begin)
        if main and walk:                        # from the door: the walk to the home stop first
            main = {**main, "leave": main["leave"] - timedelta(minutes=walk)}
        if main:
            return {"leave": main["leave"], "how": describe(main, pool), "live": live_spec(main, pool),
                    "backup": f"if you miss it: {backup['legs'].split(' → ')[0]}" if backup else ""}
    minutes = verdict.get("minutes") or 0
    lead = lead_minutes(minutes, FLOOR if verdict.get("sure", True) else FLOOR + 15)
    how = f"about {minutes} min by bus, plus slack" if minutes else "plenty of time, to be safe"
    return {"leave": begin - timedelta(minutes=lead), "how": how, "backup": "", "live": None}


# --- cards ------------------------------------------------------------------------------------------------

def maps_url(dest: str, origin: str = "") -> str:
    q = {"api": "1", "destination": dest, "travelmode": "transit"}
    if origin:
        q["origin"] = origin
    return "https://www.google.com/maps/dir/?" + urllib.parse.urlencode(q)


def nid(key: str) -> str:
    return "travel-" + re.sub(r"[^0-9A-Za-z]", "-", key)


def cards_due(d: dict, now: datetime) -> list[tuple[str, dict]]:
    """("ahead" | "now" | "home", trip) for each card whose time has come, each once. The way home: not before
    HOME_AFTER into the appointment (owner, 2026-12-14: "don't tell me until the earliest point where it's
    realistic that I might be willing to leave"), and not once it's HOME_UNTIL in."""
    out = []
    for key, t in d.get("trips", {}).items():
        if not t.get("leave"):
            continue
        leave, begin = datetime.fromisoformat(t["leave"]), datetime.fromisoformat(t["begin"])
        if t.get("heads_up") or t.get("join"):  # one card (an hour before / the join link); no way home
            if leave <= now < begin and not t.get("told_now") and not t.get("left"):
                out.append(("now", {**t, "key": key}))
            continue
        if t.get("home_again"):                 # ⏰ 30 min on the way-home card: again then, looked up afresh
            if now >= datetime.fromisoformat(t["home_again"]):
                out.append(("home", {**t, "key": key}))
            continue
        if begin + HOME_AFTER <= now < begin + HOME_UNTIL and not t.get("told_home"):
            out.append(("home", {**t, "key": key}))
            continue
        if t.get("left") or now >= begin - timedelta(minutes=5):
            continue
        if now >= leave and not t.get("told_now"):
            out.append(("now", {**t, "key": key}))
        elif now >= min(leave - AHEAD, begin - HEADS_UP) and not t.get("told_ahead") and not t.get("told_now"):
            out.append(("ahead", {**t, "key": key}))
    return out


def home_route(t: dict, cfg: dict, now: datetime, routes=None) -> dict | None:
    """The way home from trip `t`, leaving from about now: the best by arrival home, CHANGE_COST a change,
    less the rail and HOME_ALT_BONUS for each other line that would do; the backup is the next best that leaves
    later. None without a Google key or a route."""
    key, (home, walk) = cfg.get("google_key", ""), start(cfg)
    if not (key and home and t.get("where")):
        return None
    try:
        pool = (routes or google_routes)(t["where"], home, now + timedelta(minutes=5), key, depart=True)
    except Exception as e:                       # noqa: BLE001
        log.warning("travel: no Google route home from %r (%s)", t["label"], e)
        return None
    pool = list({r["legs"]: r for r in pool}.values())
    if not pool:
        return None

    def cost(r):
        rail = sum(1 for x in r.get("rides", []) if x.get("rail"))
        return ((r["arrive"] - now).total_seconds() / 60 + CHANGE_COST * _changes(r) - RAIL_BONUS * rail
                - HOME_ALT_BONUS * min(3, len(alternatives(r, pool))))
    best = min(pool, key=cost)
    later = sorted((r for r in pool if r["depart"] > best["depart"]), key=cost)
    return {"how": describe(best, pool), "first": best["legs"].split(" → ")[0], "leave": best["leave"],
            "arrive": best["arrive"] + timedelta(minutes=walk),
            "backup": f"or later: {later[0]['legs'].split(' → ')[0]}" if later else "", "live": live_spec(best, pool)}


# --- live arrivals (the Ministry of Transport's feed, through curlbus.app: no key) -------------------------

def _get(url: str, opener=urllib.request.urlopen, wait=None):
    """JSON from the feed; asked too often (429), once more after a few seconds."""
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "android-secretary"})
    for attempt in (1, 2):
        try:
            with opener(req, timeout=15) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == 2:
                raise
            (wait or __import__("time").sleep)(4)


def arrivals(code: str, get=_get) -> list[tuple[str, datetime]]:
    """(line, expected time) of the buses on their way to stop `code`."""
    data = get(f"{LIVE}/{code}")
    out = []
    for v in (data.get("visits") or {}).get(str(code), []):
        try:
            out.append((str(v["line_name"]), datetime.fromisoformat(v["eta"]).astimezone().replace(tzinfo=None)))
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(out, key=lambda x: x[1])


def stop_code(spec: dict, get=_get) -> tuple[str, list | None]:
    """The stop's code, from its position: the nearest stop within 150 m that one of the lines calls at
    (remembered), and the arrivals there if they were fetched on the way. Few requests: the feed limits them."""
    where = f"{spec['lat']:.4f},{spec['lon']:.4f}"
    try:
        stops = json.loads(STOPS.read_text())
    except (OSError, ValueError):
        stops = {}
    if where in stops:
        return stops[where], None
    near = sorted((s for s in get(f"{LIVE}/nearby?lat={spec['lat']}&lon={spec['lon']}")
                   if float(s.get("distance", 1e9)) <= 150), key=lambda s: float(s["distance"]))
    code, found = "", None
    for s in near[:2]:
        try:
            got = arrivals(s["code"], get)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                raise
            continue                             # the feed fails for some stops (500): try the next
        if any(line in spec["lines"] for line, _ in got):
            code, found = str(s["code"]), got
            break
    if not code and near and float(near[0]["distance"]) <= 60:
        code = str(near[0]["code"])
    if code:
        stops[where] = code
        write_atomic(STOPS, json.dumps(stops))
    return code, found


def live_text(spec: dict | None, now: datetime, get=_get, asked: bool = False) -> str:
    """"📡 Live: 516 in 7, 19 min · 509 in 4 min" for the lines in `spec` at its stop; "" if it can't be had,
    or, when the owner `asked` (🔄 Live), a line that says so."""
    if not spec:
        return ""
    try:
        code, got = stop_code(spec, get)
        if not code:
            return ""
        due: dict[str, list[int]] = {}
        for line, eta in (got if got is not None else arrivals(code, get)):
            mins = round((eta - now).total_seconds() / 60)
            if line in spec["lines"] and mins >= 0:
                due.setdefault(line, []).append(mins)
    except Exception as e:                       # noqa: BLE001 - live is a bonus: none, quietly
        log.warning("travel: no live arrivals (%s)", e)
        return "📡 Live: the live bus service isn't answering, so these are timetable times" if asked else ""
    if not due:
        return f"📡 Live: no {'/'.join(spec['lines'][:3])} on its way to the stop yet"
    parts = [f"{line} in {', '.join(str(m) for m in sorted(set(ms))[:2])} min"     # one bus, two reports: once
             for line, ms in sorted(due.items(), key=lambda x: min(x[1]))]
    return "📡 Live: " + " · ".join(parts[:3])


def card(which: str, t: dict, now: datetime, cfg: dict | None = None, live=None, routes=None) -> tuple[str, str]:
    """A card's title and text. "home" looks up the way home now; `live` gives the live line (live_text)."""
    leave, begin = datetime.fromisoformat(t["leave"]), datetime.fromisoformat(t["begin"])
    spec = t.get("live")
    if which == "home":
        r = home_route(t, cfg or {}, now, routes)
        spec = r and r["live"]
        if r:                                    # when to leave and which bus (owner, 2026-12-15: "it was handy
            title = f"🏠 Leave {r['leave']:%H:%M} for home: {r['first'].split(' from ')[0]}"   # when it did give
            lines = [f"From {t['label']}: {r['how']}", r["backup"], f"Home about {r['arrive']:%H:%M}"]  # me an idea")
        else:
            title = f"🏠 Home from {t['label']}"
            known = "" if t.get("where") else " (I don't know where this is, so I can't look up the bus)"
            lines = [f"When you're ready: 🗺 Routes home{known}" if start(cfg or {})[0] and (cfg or {}).get("google_key")
                     else "Add home (and google_key) under [travel] in private.toml to see the bus home here."]
    elif which == "delay":
        late = t.get("late") or {}
        title = f"⚠️ {late.get('line', 'Your bus')} about {late.get('minutes', '?')} min late: {t['label']} at {begin:%H:%M}"
        lines = [f"Planned {late.get('planned', '')} from {spec.get('stop', '') if spec else ''}, now about "
                 f"{late.get('now', '')}.", t.get("backup") or ""]
    elif t.get("join"):
        mins = max(1, round((begin - now).total_seconds() / 60))
        title = f"🎥 {t['label']} at {begin:%H:%M} (in {mins} min)"
        lines = ["Tap to join: the link from the calendar event."]
    elif t.get("heads_up"):
        title = f"⏰ {t['label']} at {begin:%H:%M}"
        lines = ["Heads-up an hour before, in case it's in person: I couldn't tell where it is."]
    else:
        if which == "now":
            title = f"🚶 Time to leave: {t['label']} at {begin:%H:%M}"
        else:
            mins = max(1, round((leave - now).total_seconds() / 60))
            title = f"🚌 Leave at {leave:%H:%M} (in {mins} min): {t['label']} at {begin:%H:%M}"
        lines = [t.get("how") or ""] + ([t["backup"]] if t.get("backup") else [])
        if not t.get("where"):
            lines.append("I couldn't tell where it is from the calendar: I'm looking in your email.")
        elif not t.get("sure", True):
            lines.append(f"Not sure exactly where: I took {t['where']}.")
        if t.get("found"):
            lines.append(f"📧 From your email: {t['found']}")
        if t.get("rain"):
            lines.append(f"🌧 Rain likely then ({t['rain']}%), so I made it {RAIN_EARLIER.seconds // 60} minutes earlier.")
    if live:
        lines.append(live(spec))
    return title, "\n".join(x for x in lines if x)


def watch(post, now: datetime | None = None, ids: set[int] | None = None, cfg: dict | None = None,
          rows=None, ask=None, routes=None, mail=None, late=None, wet=None) -> list[str]:
    """One tick (every minute): every LOOK_EVERY the calendar is read and new events judged and planned; then
    any card whose time has come is posted, `post(which, trip)`. An unclear verdict starts one look in the
    mail, `mail(ev, cfg, before)` (default: on its own thread), and its answer replaces the verdict on a later
    look. The keys of the cards posted."""
    now = now or datetime.now()
    cfg = config() if cfg is None else cfg
    d = _load()
    trips, seen = d.setdefault("trips", {}), d.setdefault("seen", {})
    answered = [k for k in _mailed() if k in seen and unclear(seen[k]) and not seen[k].get("mailed")
                and int(k.split("@")[1]) > now.timestamp()]       # the mail's answer: looked at now, not in 5 min
    again: dict[str, dict] = {}                  # trips whose card is out, planned again from the mail
    if ids and (rows is not None or answered or now.isoformat() >= d.get("next_look", "")):
        rows = rows if rows is not None else events(now, ids)
        if rows is not None:
            d["next_look"] = (now + LOOK_EVERY).isoformat(timespec="seconds")
            keys = {ev["key"] for ev in rows}
            for k in [k for k, t in trips.items() if k not in keys and t["begin"] > now.isoformat()
                      and not t.get("told_ahead") and not t.get("told_now")]:
                del trips[k]                     # moved (a new key) or gone: its plan goes too
            mailed = _mailed()
            for ev in rows:
                if ev["key"] not in seen:
                    ev = {**ev, "notes": ev["notes"] if "notes" in ev else notes(ev["key"])}
                    v = judge(ev, cfg, ask, earlier(ev["title"], d, ev["key"]))
                    if v is None:
                        continue
                    seen[ev["key"]] = {**v, "title": ev["title"], "notes": ev["notes"]}
                v = seen[ev["key"]]
                if unclear(v) and not v.get("mailed") and ev["key"] in mailed:
                    found = mailed[ev["key"]]
                    v = seen[ev["key"]] = {**(found or v), "title": ev["title"], "mailed": True}
                    if found and ev["key"] in trips and not trips[ev["key"]].get("heads_up"):
                        old = trips.pop(ev["key"])  # planned again from what the mail said; a card that's
                        again[ev["key"]] = {k: old[k] for k in ("told_ahead", "told_now") if old.get(k)}  # out: again
                elif unclear(v) and not v.get("asked_mail"):
                    if (mail or _look_in_background)({**ev, "notes": v.get("notes", "")}, cfg,
                                                     earlier(ev["title"], d, ev["key"])) is not False:
                        v["asked_mail"] = now.isoformat(timespec="minutes")
                t = trips.get(ev["key"])
                if not v.get("trip"):
                    link = join_link(ev, v.get("notes", ""))
                    if link:                     # online: its link, ten minutes before (owner, 2026-12-19)
                        if t is None or (t.get("join") != link and not t.get("told_now")):
                            trips[ev["key"]] = join(ev, link, now)
                        continue
                    if in_doubt(v, ev):          # maybe in person: an hour's heads-up all the same (owner, 2026-12-15)
                        if t is None:
                            trips[ev["key"]] = heads_up(ev, now)
                        continue
                    if t and t.get("heads_up") and not t.get("told_now"):
                        del trips[ev["key"]]     # the mail settled it: not in person after all
                elif t and t.get("heads_up") and not t.get("told_now"):
                    del trips[ev["key"]]         # the mail found where it is: a real trip now
                if not v.get("trip") or ev["key"] in trips and trips[ev["key"]].get("planned_at", "") > \
                        (now - timedelta(hours=1)).isoformat():
                    continue
                if (ev["key"] in trips and (trips[ev["key"]].get("told_ahead") or trips[ev["key"]].get("told_now"))):
                    continue                     # its card is out: keep its times
                p = plan(ev, v, cfg, routes)
                rain = (wet or rain_at)(p["leave"]) if p["leave"] - now < timedelta(hours=36) else None
                if rain is not None and rain >= RAIN_PCT:   # wet: leave a little earlier (owner, 2026-12-20)
                    p["leave"] -= RAIN_EARLIER
                trips[ev["key"]] = {"title": ev["title"], "label": v.get("label") or ev["title"][:40],
                                    "where": v.get("where", ""), "sure": v.get("sure", True),
                                    "minutes": v.get("minutes", 0), "begin": ev["begin"].isoformat(),
                                    "leave": p["leave"].isoformat(timespec="minutes"), "how": p["how"],
                                    "backup": p["backup"], "live": p.get("live"), "found": v.get("found", ""),
                                    "planned_at": now.isoformat(timespec="minutes"),
                                    **({"rain": rain} if rain is not None and rain >= RAIN_PCT else {})}
                trips[ev["key"]].update(again.get(ev["key"], {}))
                log.info("travel: %s at %s: leave %s (%s)", trips[ev["key"]]["label"], ev["begin"].strftime("%H:%M"),
                         p["leave"].strftime("%H:%M"), p["how"])
    posted = []
    for k, told in again.items():               # the card that's up, put up again with the bus and the place
        if told and k in trips and trips[k]["begin"] > now.isoformat():
            post("now" if told.get("told_now") else "ahead", {**trips[k], "key": k})
            posted.append(k)
    for which, t in cards_due(d, now):
        post(which, t)
        trips[t["key"]][f"told_{which}"] = now.isoformat(timespec="minutes")
        trips[t["key"]].pop("home_again", None) if which == "home" else None
        posted.append(t["key"])
    for k, t in trips.items():                  # the bus to it running late: a warning, once
        if delay_due(t, now):
            t["delay_checked"] = now.isoformat(timespec="minutes")
            found = (late or lateness)(t["live"], now)
            if found and found["minutes"] >= DELAY_WARN:
                t["late"] = found
                t["told_delay"] = now.isoformat(timespec="minutes")
                post("delay", {**t, "key": k})
                posted.append(k)
    month_ago = (now - timedelta(days=30)).isoformat()
    for k in [k for k, t in trips.items() if t["begin"] < month_ago]:
        del trips[k]
    for k in [k for k in seen if k not in trips and int(k.split("@")[1]) < (now - timedelta(days=2)).timestamp()]:
        del seen[k]
    _save(d)
    return posted


DELAY_WARN = 5                      # minutes late before the bus to an appointment is worth a warning
DELAY_FROM = timedelta(minutes=45)  # checked from this long before leaving ...
DELAY_EVERY = timedelta(minutes=5)  # ... this often (the feed limits requests), until the bus is due


def delay_due(t: dict, now: datetime) -> bool:
    """Time to check whether the bus to it is late (owner, 2026-12-15: "a heads-up if there are delays to my
    route"): a planned bus with a live feed, from DELAY_FROM before leaving until its planned time, not yet
    warned, not left."""
    spec = t.get("live") or {}
    if not spec.get("dep") or t.get("told_delay") or t.get("left") or t.get("heads_up"):
        return False
    leave, dep = datetime.fromisoformat(t["leave"]), datetime.fromisoformat(spec["dep"])
    if not (leave - DELAY_FROM <= now <= dep):
        return False
    last = t.get("delay_checked")
    return not last or now - datetime.fromisoformat(last) >= DELAY_EVERY


def lateness(spec: dict, now: datetime, get=_get) -> dict | None:
    """How late the planned bus is: the live arrival of its line at the stop nearest its planned time (from a
    few minutes before it). None if the feed can't tell."""
    try:
        code, got = stop_code(spec, get)
        if not code:
            return None
        got = got if got is not None else arrivals(code, get)
    except Exception as e:                       # noqa: BLE001 - a bonus: nothing, quietly
        log.warning("travel: no live arrivals for the delay check (%s)", e)
        return None
    dep, line = datetime.fromisoformat(spec["dep"]), spec["lines"][0]
    etas = [eta for ln, eta in got if ln == line and eta >= dep - timedelta(minutes=3)]
    if not etas:
        return None
    eta = min(etas)
    return {"line": line, "minutes": round((eta - dep).total_seconds() / 60),
            "planned": f"{dep:%H:%M}", "now": f"{eta:%H:%M}"}


def snooze(key: str, minutes: int = 30, now: datetime | None = None) -> bool:
    """⏰ 30 min on the way-home card: the card again in `minutes`, with the bus looked up then."""
    now = now or datetime.now()
    d = _load()
    t = d.get("trips", {}).get(key)
    if not t:
        return False
    t["home_again"] = (now + timedelta(minutes=minutes)).isoformat(timespec="minutes")
    _save(d)
    return True


def left(key: str, now: datetime | None = None) -> bool:
    """✓ Leaving: no more cards for it, and when kept (what the next estimates learn from)."""
    now = now or datetime.now()
    d = _load()
    t = d.get("trips", {}).get(key)
    if not t:
        return False
    t["left"] = now.isoformat(timespec="minutes")
    _save(d)
    log.info("travel: left for %s at %s (planned %s, starts %s)", t["label"], now.strftime("%H:%M"),
             t["leave"][11:16], t["begin"][11:16])
    return True


def buttons(t: dict, which: str = "now", cfg: dict | None = None) -> list[tuple[str, str]]:
    run = shlex.quote(str(paths.ROOT / "bin" / "automations"))
    key = shlex.quote(t["key"])
    again = ("🔄 Live", f"(nohup sh -c 'sleep 2; {run} travel-card {key} {which}' >/dev/null 2>&1 &)")
    if which == "home":                          # Maps from where the phone is to home; the saved "Home" without one
        later = ("⏰ 30 min", f"{run} travel-snooze {key}")
        out = [("🗺 Routes home", android.cmd_open_url(maps_url(maps_home(cfg or {})))), later]
        return [*out, again] if t.get("where") else out    # no place, nothing to look up (owner, 2026-12-27)
    if t.get("join"):
        return [("🎥 Join", android.cmd_open_url(t["join"]))]
    out = [("🗺 Routes", android.cmd_open_url(maps_url(t["where"] or t["label"])))]   # from where the phone is
    if t.get("live"):
        out.append(again)
    return out


def trip(key: str) -> dict | None:
    t = _load().get("trips", {}).get(key)
    return {**t, "key": key} if t else None
