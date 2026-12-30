"""Cards that come back later: tomorrow's timetable change matters tomorrow, not
now; tomorrow's test, this evening, in time to remind the child.

A card offered with reminders is saved here (title, text, its own buttons).
Its ⏰ buttons ("In an hour", "At 13:15", "Remind me tonight", "Remind me
tomorrow", "Sun eve": which ones depends on when the item is about, see
buttons()) remove it and set when it comes back; when the message itself gives a
time, the first one is about then (said.py); the reminders rule posts it
again then, with all its buttons. A card still up once its earliest ⏰ time has
passed is put up again, quietly and in place, with times that still work
(pop_stale), or with none when it's too late to snooze before the event. "Tonight" is 19:30 and "tomorrow" is 06:10
(with the morning summary). Nothing lands in a quiet time (quiet.py; Shabbat: from Friday
afternoon until it's out): it moves to just after it ends.
"""

from __future__ import annotations

import urllib.parse

import json
import re
import shlex
from datetime import date, datetime, time, timedelta
from pathlib import Path

from .paths import VAR
from . import quiet
from . import said as say

ROOT = Path(__file__).resolve().parent.parent
DIR = VAR / "reminders"
CARDS = DIR / "cards.json"

EVENING = time(19, 30)
MORNING = time(6, 10)
KEEP_DAYS = 7


def outside_quiet(t: datetime) -> datetime:
    """`t`, or just after the quiet time (e.g. Shabbat) it falls in."""
    return quiet.after(t)


TIME = re.compile(r"(?<![\w:/.])([01]?\d|2[0-3])[:.]([0-5]\d)(?:\s*([ap])\.?m\.?)?(?![\d/])", re.I)
DATE = re.compile(r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}(?:/\d{4})?)(?=\b|T\d)")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
WEEKDAY = re.compile(r"\b(?:(next)\s+)?(" + "|".join(WEEKDAYS) + r")\b", re.I)
LATER = timedelta(hours=1)
SHORT = timedelta(minutes=15)
MIN_LEAD = timedelta(minutes=30)
SOON_EVENT = timedelta(hours=3)      # an event starting this soon: ⏰ times just before it (owner, 2026-12-22:
BEFORE = (timedelta(minutes=15), timedelta(minutes=5))   # "Tonight"/"Tomorrow" on an 08:00 interview at 07:00)
LAST_CALL = timedelta(minutes=5)     # too close for the others: a ⏰ this long before it starts (owner, 2026-12-16:
                                     # "the coaching remake card could have had a snooze", at 07:32 for 08:00)


def deadline_in(text: str, now: datetime, day: date | None = None) -> datetime | None:
    """Use the earliest stated time, or the start of a known day with no time."""
    text = re.sub(r"https?://\S+", "", text or "")
    if day is None:
        if named := DATE.search(text):
            try:
                if "/" in named[0]:
                    parts = list(map(int, named[0].split("/")))
                    day = date(parts[2] if len(parts) == 3 else now.year, parts[1], parts[0])
                else:
                    day = date.fromisoformat(named[0])
            except ValueError:
                return None
        elif re.search(r"\btomorrow\b|מחר", text, re.I):
            day = now.date() + timedelta(days=1)
        elif re.search(r"\byesterday\b|אתמול", text, re.I):
            day = now.date() - timedelta(days=1)
        elif named := WEEKDAY.search(text):
            offset = (WEEKDAYS.index(named[2].lower()) - now.weekday()) % 7
            day = now.date() + timedelta(days=offset or (7 if named[1] else 0))
        elif re.search(r"\b(today|tonight)\b|היום|הלילה", text, re.I):
            day = now.date()
    text = re.sub(r"(\d{4}-\d\d-\d\d)T(?=\d\d:)", r"\1 ", text)
    times = []
    for hour, minute, meridiem in TIME.findall(DATE.sub("", text)):
        h = int(hour)
        if meridiem and 1 <= h <= 12:
            h = h % 12 + 12 * (meridiem.lower() == "p")
        times.append(time(h, int(minute)))
    if times or day:
        return datetime.combine(day or now.date(), min(times, default=time.min))
    return None


def local_time(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.astimezone().replace(tzinfo=None) if parsed.tzinfo else parsed


def target(which: str, now: datetime, day: date | None = None) -> datetime:
    """When to come back. With `day` (what the item is about): "evening" = the
    evening before it, "morning" = that morning. Without: "evening" = tonight,
    "morning" = tomorrow morning. "before" = the evening before `day`; "hour" =
    an hour from now; "HH:MM" = today then. Never earlier than `now`."""
    if which == "evening" or (which == "before" and day):
        t = datetime.combine((day - timedelta(days=1)) if day else now.date(), EVENING)
    elif which == "morning":
        t = datetime.combine(day if day else now.date() + timedelta(days=1), MORNING)
    elif which == "hour":
        t = now + LATER
    elif re.fullmatch(r"\d\d:\d\d", which):          # "⏰ At 12:15": today at that time
        t = datetime.combine(now.date(), time(*map(int, which.split(":"))))
    else:
        return now
    return outside_quiet(max(t, now))


def buttons(nid: str, now: datetime, day: date | None = None,
            which: tuple[str, ...] = ("evening", "morning"), deadline: datetime | None = None,
            starts: bool = False, said: dict | None = None) -> list[tuple[str, str]]:
    """Show at most two reminder options, checking the deadline when known. `said`: the time the message itself
    gives (said.py): the first ⏰ is then about that time, with no other before a "from" or after a start."""
    cmd = f"{shlex.quote(str(ROOT / 'bin' / 'automations'))} remind {shlex.quote(nid)}"
    if not which:
        return []
    if said:
        deadline, starts = say.bounds(said)
    if (when := say.back(said, now)) is not None:
        first = (f"⏰ {say.label(when, now)}", f"{cmd} {when.isoformat(timespec='minutes')}")
        rest = [b for b in buttons(nid, now, None, which, deadline, starts) if b[1] != first[1]]
        if said["kind"] == "from":               # "Tonight" (19:30) for "call me at 8" would be too early
            rest = [b for b in rest if (expires(b[1], now) or now) >= when + MIN_LEAD]
        return [first, *rest[:1]]
    if deadline is None and day:
        deadline = datetime.combine(day, time.min)
    if deadline is not None:
        return _dated_buttons(cmd, now, which, deadline, starts)
    out = []
    tonight = datetime.combine(now.date(), EVENING)
    if "evening" in which and now.time() < time(18, 30) and outside_quiet(tonight) == tonight:
        out.append(("⏰ Remind me tonight", f"{cmd} evening"))
    morning = datetime.combine(now.date() + timedelta(days=1), MORNING)
    if ("morning" in which or not out) and outside_quiet(morning) == morning:
        out.append(("⏰ Remind me tomorrow", f"{cmd} morning"))       # tonight gone: tomorrow is still a snooze
    return out


def _dated_buttons(cmd: str, now: datetime, which: tuple[str, ...], deadline: datetime,
                   starts: bool = False) -> list[tuple[str, str]]:
    """Offer fixed times with room to act, accounting for quiet time. `starts`: the deadline is when an event
    starts (not a time to act by): too close for the others, it gets a ⏰ LAST_CALL before it."""
    day = deadline.date()
    today = now.date()
    if starts and deadline.time() != time.min and now < deadline <= now + SOON_EVENT:
        near = {}                                # an event soon: just before it starts, nothing after it
        for lead in BEFORE:
            when = (deadline - lead).replace(second=0, microsecond=0)
            if when >= now + timedelta(minutes=5) and outside_quiet(when) == when:
                near[when] = f"At {when:%H:%M}"
        return [(f"⏰ {label}", f"{cmd} {when.isoformat(timespec='minutes')}") for when, label in sorted(near.items())]
    tonight = datetime.combine(today, EVENING)
    eve = datetime.combine(day - timedelta(days=1), EVENING)
    cutoff = deadline - LATER
    candidates = []
    if "evening" in which:
        candidates.append((tonight, "Remind me tonight"))
    if "morning" in which and day > today + timedelta(days=1):
        candidates.append((eve, f"{eve:%a} eve"))
    elif "morning" in which and day > today and deadline.time() != time.min:
        candidates.append((datetime.combine(day, MORNING), "Remind me tomorrow"))
    if day == today:
        candidates.insert(0, (now + LATER, "In an hour"))
    if deadline.time() != time.min and day <= today + timedelta(days=1):
        label = f"At {cutoff:%H:%M}" if cutoff.date() == today else f"{cutoff:%a %H:%M}"
        candidates.append((cutoff, label))
    times = {}
    for when, label in candidates:
        when = when.replace(second=0, microsecond=0)
        if now < when <= cutoff and outside_quiet(when) == when:
            times.setdefault(when, label)
    if not times:
        later = (now + LATER).replace(second=0, microsecond=0)
        if later <= cutoff and outside_quiet(later) == later:
            times[later] = "In an hour"
    if not times and deadline - now <= 2 * LATER:
        soon = (now + SHORT).replace(second=0, microsecond=0)
        if soon <= deadline - MIN_LEAD and outside_quiet(soon) == soon:
            times[soon] = f"At {soon:%H:%M}"
    if starts and not times and deadline.time() != time.min and deadline - now >= LAST_CALL + timedelta(minutes=5):
        last = (deadline - LAST_CALL).replace(second=0, microsecond=0)
        if outside_quiet(last) == last:
            times[last] = f"At {last:%H:%M}"
    return [(f"⏰ {label}", f"{cmd} {when.isoformat(timespec='minutes')}")
            for when, label in sorted(times.items())[:2]]


def describe(t: datetime, now: datetime | None = None) -> str:
    """'tonight at 19:30', 'tomorrow at 06:10', 'Sat at 17:25'."""
    now = now or datetime.now()
    if t.date() - now.date() >= timedelta(days=7):
        day = f"{t:%a} {t.day} {t:%b}"
    elif t.date() == now.date():
        day = "tonight" if t.hour >= 17 else "today"
    elif t.date() == now.date() + timedelta(days=1):
        day = "tomorrow"
    else:
        day = t.strftime("%a")
    return f"{day} at {t.strftime('%H:%M')}"


def _load() -> dict:
    try:
        return json.loads(CARDS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(cards: dict) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = CARDS.with_suffix(".tmp")
    tmp.write_text(json.dumps(cards, ensure_ascii=False))
    tmp.replace(CARDS)


def offer(nid: str, title: str, text: str, card_buttons: list[tuple[str, str]],
          priority: str = "high", day: date | None = None, now: datetime | None = None,
          which: tuple[str, ...] = ("evening", "morning"), deadline: datetime | None = None,
          opens: tuple[str, str] | None = None, starts: bool = False, said: dict | None = None) -> None:
    """Remember a card that's up with reminder buttons, so it can come back."""
    now = now or datetime.now()
    cards = {k: v for k, v in _load().items()
             if v.get("due") or v.get("saved", "") >= (now - timedelta(days=KEEP_DAYS)).isoformat()}
    if deadline is None and day:
        deadline = datetime.combine(day, time.min)
    cards[nid] = {"deadline": deadline.isoformat() if deadline else None, "title": title, "text": text, "buttons": [list(b) for b in card_buttons],
                  "priority": priority, "day": day.isoformat() if day else None,
                  "saved": now.isoformat(timespec="minutes"), "due": None, "which": list(which),
                  "opens": list(opens) if opens else None, **({"starts": True} if starts else {}),
                  **({"said": said} if said else {})}
    _save(cards)


def snooze(nid: str, which: str, now: datetime | None = None) -> datetime | None:
    """A reminder button was tapped: the card comes back at its time. None if
    the card isn't known (then nothing is set)."""
    now = now or datetime.now()
    cards = _load()
    c = cards.get(nid)
    if not c:
        return None
    day = date.fromisoformat(c["day"]) if c.get("day") else None
    saved = local_time(c.get("saved") or "") or now
    deadline = local_time(c.get("deadline") or "")
    if "deadline" not in c:
        deadline = deadline_in(c["title"], saved, day)
    if (due := local_time(which)) and due > now and due in say.times(c.get("said")):    # the time the message gave
        c["due"] = due.isoformat(timespec="minutes")
        _save(cards)
        return due
    if re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d", which):
        due = local_time(which)
        if due is None or due != outside_quiet(due):
            return None
    elif which in ("evening", "morning", "before", "hour") or re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", which):
        due = target(which, now if which == "hour" else saved, day if which == "before" else None)
    else:
        return None
    lead = LAST_CALL if c.get("starts") and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d", which) else MIN_LEAD
    if due <= now or (deadline is not None and due > deadline - lead):            # an event's last call
        return None
    c["due"] = due.isoformat(timespec="minutes")
    _save(cards)
    return due


def schedule(nid: str, due: datetime) -> bool:
    """Bring an offered card back at `due` (moved past a quiet time), without a tap."""
    cards = _load()
    if nid not in cards:
        return False
    cards[nid]["due"] = outside_quiet(due).isoformat(timespec="minutes")
    _save(cards)
    return True


def expires(cmd: str, shown: datetime) -> datetime | None:
    """When a ⏰ button's tap stops working (snooze() then does nothing): its own
    time for a dated one ("…T07:21"), tonight's or tomorrow morning's time for
    "evening" / "morning", worked out from when the card was shown."""
    which = cmd.rsplit(" ", 1)[-1].strip("'")
    if re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d", which):
        return local_time(which)
    if which in ("evening", "morning"):
        return target(which, shown)
    return None


def set_check(nid: str, when: datetime | None) -> None:
    """Look at a card again at `when`: its earliest ⏰ time is then gone (pop_stale)."""
    cards = _load()
    if nid in cards:
        cards[nid]["check"] = when.isoformat(timespec="minutes") if when else None
        _save(cards)


def pop_stale(now: datetime | None = None) -> list[dict]:
    """Cards still waiting (no reminder set) whose earliest ⏰ time has passed, each once:
    an "⏰ At 07:21" still showing at 07:33 does nothing when tapped (owner, 2026-12-15),
    so the card is put up again with times that still work."""
    now = now or datetime.now()
    cards = _load()
    stale = [{"nid": k, **v} for k, v in cards.items()
             if not v.get("due") and v.get("check") and v["check"] <= now.isoformat()]
    if stale:
        for c in stale:
            cards[c["nid"]]["check"] = None
        _save(cards)
    return stale


def snoozed(nid: str) -> bool:
    """A ⏰ was tapped (the card is away until its time)."""
    return bool(_load().get(nid, {}).get("due"))


def pop_due(now: datetime | None = None) -> list[dict]:
    """Cards whose time has come ({nid, title, text, buttons, priority, day}), each once."""
    now = now or datetime.now()
    cards = _load()
    due = [{"nid": k, **v} for k, v in cards.items() if v.get("due") and v["due"] <= now.isoformat()]
    if due:
        for c in due:
            cards.pop(c["nid"], None)
        _save(cards)
    return due


# A card's words "today" / "tomorrow" were true the day it was written. Brought
# back on a later day it must say what's true now, in its text and in what its
# ↪ Forward button sends (owner, 2026-12-01: a son's test reminder, snoozed to
# the day itself, still said "tomorrow"). Only English words are changed: the
# original message quoted below stays as it was written.
RELATIVE = re.compile(r"\b(today|tomorrow|tonight|yesterday)\b", re.I)


def _say(d: date, today: date, word: str) -> str:
    if word == "tonight":
        return "tonight" if d == today else "last night" if d == today - timedelta(days=1) \
            else f"the evening of {d.strftime('%a %d/%m')}"
    if d == today:
        return "today"
    if d == today + timedelta(days=1):
        return "tomorrow"
    if d == today - timedelta(days=1):
        return "yesterday"
    return f"on {d.strftime('%a %d/%m')}"


def redate(text: str, written: date, today: date) -> str:
    """'tomorrow' written on Monday reads 'today' on Tuesday."""
    if written == today or not text:
        return text
    shift = {"today": 0, "tonight": 0, "tomorrow": 1, "yesterday": -1}

    def sub(m):
        w = m[0].lower()
        out = _say(written + timedelta(days=shift[w]), today, w)
        return out[0].upper() + out[1:] if m[0][0].isupper() else out
    return RELATIVE.sub(sub, text)


def redate_button(cmd: str, written: date, today: date) -> str:
    """A ↪ Forward / 📋 Copy button's text, redated: in a wa.me link (encoded) or as it is."""
    if written == today:
        return cmd
    if "wa.me/" in cmd and "?text=" in cmd:
        return re.sub(r"(\?text=)([^'\s]+)", lambda m: m[1] + urllib.parse.quote(
            redate(urllib.parse.unquote(m[2]), written, today)), cmd, count=1)
    return redate(cmd, written, today)
