"""📅 Offer times: when the owner really is free, ready to send (owner, 2026-12-14).

Someone asks when the owner is free: the card's "📅 Offer times" opens the chat with the free times
typed in (worked out at the tap, from the phone's calendar then). Nothing is sent from here.

Really free means (defaults; private.toml [availability] changes them):
- working days only (Sunday to Thursday), between the hours (08:00 to 22:00), from an hour from now;
- not during anything timed in the owner's calendars, the Family calendar included (when their wife is
  out, the owner is on duty); events marked Free and all-day markers don't count;
- a gap around each event (15 minutes), and travel time around one somewhere in person (an hour);
- the Jewish Holidays calendar: no festival or Chol HaMoed day, Purim or Tisha B'Av; an eve until
  13:00; a minor fast until 15:00;
- only gaps long enough for the meeting (an hour), a few days' worth.
"""

from __future__ import annotations

import re
import tomllib
from datetime import date, datetime, timedelta

DEFAULTS = {"calendars": ["Personal", "Family"], "holidays": "Jewish Holidays", "days": ["Sun", "Mon", "Tue", "Wed", "Thu"],
            "from": "08:00", "until": "22:00", "gap": 15, "travel": 60, "minutes": 60, "offer_days": 5, "look_days": 14}
DAY = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
HE_DAY = ["ב'", "ג'", "ד'", "ה'", "ו'", "ש'", "א'"]
ONLINE = re.compile(r"https?://|\b(zoom|meet|teams|webex|discord|whatsapp|phone|call|online|video)\b", re.I)
OFF = re.compile(r"passover \(day|pesach|sukkot|succot|shmini|shemini|simchat torah|shavuot|rosh hashan|yom kippur"
                 r"|tisha b'?av|purim|yom ha'?atzma", re.I)
EVE = re.compile(r"\beve\b|\berev\b", re.I)
FAST = re.compile(r"asarah b'?tevet|tenth of tevet|fast of esther|ta'?anit esther|gedal|tammuz", re.I)


def _table(name: str) -> dict:
    from . import paths
    try:
        return tomllib.loads(paths.PRIVATE.read_text(encoding="utf-8")).get(name, {})
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def config() -> dict:
    return {**DEFAULTS, **_table("availability")}


def calendar_ids(name: str) -> set[int]:
    """The phone's calendars with this display name (e.g. "Jewish Holidays")."""
    from . import android
    out = android.adb_output("content query --uri content://com.android.calendar/calendars "
                             "--projection _id:calendar_displayName || true", timeout=20) or ""
    return {int(m[1]) for m in re.finditer(r"_id=(\d+), calendar_displayName=(.*)", out) if m[2].strip() == name}


def _at(day: date, hhmm: str) -> datetime:
    h, m = (int(x) for x in hhmm.split(":"))
    return datetime.combine(day, datetime.min.time()) + timedelta(hours=h, minutes=m)


def _up(t: datetime, step: int = 15) -> datetime:
    t = t.replace(second=0, microsecond=0)
    return t + timedelta(minutes=(-t.minute) % step)


def _down(t: datetime, step: int = 15) -> datetime:
    t = t.replace(second=0, microsecond=0)
    return t - timedelta(minutes=t.minute % step)


def day_limit(day: date, holidays: list[str]) -> str | None:
    """The day's last hour by the Jewish calendar: "" = not at all, "13:00" an eve, None = as usual."""
    names = " · ".join(holidays)
    if not names:
        return None
    if OFF.search(re.sub(r"[^·]*\beve\b[^·]*", "", names, flags=re.I)):
        return ""                                   # the festival itself (not just its eve)
    if EVE.search(names):
        return "13:00"
    if FAST.search(names):
        return "15:00"
    return None


def free(now: datetime, events: list[dict], holidays: dict[date, list[str]], cfg: dict | None = None,
         minutes: int | None = None) -> list[tuple[date, list[tuple[datetime, datetime]]]]:
    """[(day, [(start, end)…])…]: the next few days with time free for `minutes`.
    events: {begin, end (ms), all_day, free, place}."""
    cfg = {**DEFAULTS, **(cfg or {})}
    minutes = minutes or int(cfg["minutes"])
    workdays = {DAY.index(d) for d in cfg["days"]}
    busy = []
    for e in events:
        if e.get("all_day") or e.get("free"):
            continue
        b, en = datetime.fromtimestamp(e["begin"] / 1000), datetime.fromtimestamp(e["end"] / 1000)
        place = (e.get("place") or "").strip()
        pad = int(cfg["travel"]) if place and not ONLINE.search(place) else int(cfg["gap"])
        busy.append((b - timedelta(minutes=pad), en + timedelta(minutes=pad)))
    busy.sort()
    out = []
    for i in range(int(cfg["look_days"])):
        day = now.date() + timedelta(days=i)
        if day.weekday() not in workdays:
            continue
        lo, hi = _at(day, cfg["from"]), _at(day, cfg["until"])
        limit = day_limit(day, holidays.get(day, []))
        if limit == "":
            continue
        if limit:
            hi = min(hi, _at(day, limit))
        lo = max(lo, _up(now + timedelta(hours=1)))
        spans, t = [], lo
        for b, en in busy:
            if en <= t or b >= hi:
                continue
            if b > t:
                spans.append((t, b))
            t = max(t, en)
        if t < hi:
            spans.append((t, hi))
        spans = [(_up(s), _down(e)) for s, e in spans]
        spans = [(s, e) for s, e in spans if e - s >= timedelta(minutes=minutes)]
        if spans:
            out.append((day, spans[:3]))
        if len(out) >= int(cfg["offer_days"]):
            break
    return out


def text(slots, hebrew: bool = False, zone: bool = False) -> str:
    """The message: a line a day, in the owner's short style."""
    if not slots:
        return "אין לי זמן פנוי בימים הקרובים, אחזור אליך" if hebrew else \
            "I'm fully booked for the next few days - I'll get back to you with a time."
    rows = []
    for day, spans in slots:
        times = ", ".join(f"{s:%H:%M}–{e:%H:%M}" for s, e in spans)
        rows.append(f"יום {HE_DAY[day.weekday()]} {day:%d/%m}: {times}" if hebrew
                    else f"{DAY[day.weekday()]} {day.day} {day:%b}: {times}")
    if hebrew:
        return "זמנים שנוחים לי:\n" + "\n".join(rows) + "\nמה מתאים לך?"
    head = "Times that work for me" + (" (Israel time)" if zone else "") + ":"
    return head + "\n" + "\n".join(rows) + "\nWhat suits you?"


def read(now: datetime, cfg: dict | None = None) -> tuple[list[dict], dict[date, list[str]]] | None:
    """Events and holidays from the phone's calendars; None if they can't be read."""
    from . import calendar_copy as calcopy
    cfg = {**DEFAULTS, **(cfg or {})}
    cals = _table("calendars")
    mine = {cals[c] for c in cfg["calendars"] if isinstance(cals.get(c), int)}
    span = timedelta(days=int(cfg["look_days"]) + 1)
    rows = calcopy.instances(now - timedelta(days=1), now + span)
    if rows is None or not mine:
        return None
    holiday_ids = calendar_ids(cfg["holidays"]) if cfg.get("holidays") else set()
    places = calcopy.notes(now - timedelta(days=1), now + span)
    events, holidays = [], {}
    for r in rows:
        if r["cancelled"] or r["declined"]:
            continue
        if r["calendar_id"] in holiday_ids:
            day = datetime.utcfromtimestamp(r["begin"] / 1000).date() if r["all_day"] \
                else datetime.fromtimestamp(r["begin"] / 1000).date()
            holidays.setdefault(day, []).append(r["title"])
        elif r["calendar_id"] in mine:
            events.append({**r, "place": places.get(r.get("event_id"), {}).get("place", "")})
    return events, holidays


def offer(now: datetime | None = None, minutes: int | None = None, hebrew: bool = False, zone: bool = False) -> str | None:
    now = now or datetime.now()
    cfg = config()
    got = read(now, cfg)
    if got is None:
        return None
    return text(free(now, *got, cfg=cfg, minutes=minutes), hebrew, zone)
