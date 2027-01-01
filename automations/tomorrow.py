"""🌆 Tomorrow, the evening before (owner, 2026-12-29: "a summary of what I have the next day … similar to what
we have in the morning, but the night before").

What's on the next day, a line each: the calendar's all-day and timed events (Personal and Family, a copy once),
what to bring when the event says, the school items for that day and the ✨ suggestions about it. Two cards use
it, never both for the same day: the 18:00 one (actions.evening_summary) and, when a quiet time ends (Saturday
night), a page of the 🌙 summary (actions.after_quiet). The one that told it writes the day down here.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, time, timedelta, timezone

from .paths import VAR, write_atomic
from . import calendars as cal
from . import proposals
from . import school

STATE = VAR / "tomorrow.json"
NID = "evening-summary"
MOST = 12                      # events listed; the rest are counted
BRING = re.compile(r"\bBring: *([^|]+)")      # as proposals.description writes it on an event


def events(day: date, calendars: dict[str, int]) -> list[dict] | None:
    """What's in the calendar on `day`, all-day ones first; None if it can't be read."""
    rows = proposals.calendar_rows(datetime.combine(day, time.min), calendars, {}, days=1)
    if rows is None:
        return None
    return sorted((r for r in cal.one_each(rows, list(calendars.values())) if _on(r, day)),
                  key=lambda r: (not r["all_day"], r["begin"]))


def _on(r: dict, day: date) -> bool:
    """An all-day event is kept as UTC midnights, so by local time today's would seem to reach into tomorrow."""
    if r["all_day"]:
        begin, end = (datetime.fromtimestamp(r[k] / 1000, timezone.utc).date() for k in ("begin", "end"))
        return begin <= day < max(end, begin + timedelta(days=1))
    return begins(r).date() == day


def begins(r: dict) -> datetime:
    return datetime.fromtimestamp(r["begin"] / 1000)


def lines(day: date, rows: list[dict] | None, checked: dict | None = None, ltr: str = "",
          full: bool = False) -> list[str]:
    """The day's lines. `checked`: {(title, begin): a change its email tells of, or ""} for the sessions whose
    email was read. `full`: nothing cut short or left out, for the pop-up, and why for each suggestion."""
    def cut(text: str, most: int) -> str:
        return text if full else text[:most]

    if rows is None:
        out = ["⚠️ Couldn't read your calendar"]
    elif not rows:
        out = ["📅 Nothing in your calendar"]
    else:
        out = []
        for r in rows if full else rows[:MOST]:
            title = cut(" ".join(r["title"].split()), 60)
            if r["all_day"]:
                out.append(f"All day: {title}")
                continue
            place = r.get("place", "")
            text = f"{begins(r):%H:%M} {title}" + (f" · {cut(place, 40)}" if place and "://" not in place else "")
            news = (checked or {}).get((r["title"].strip(), begins(r)))
            out.append(f"⚠ {text}: {news}" if news else f"{text} ✓ still on" if news == "" else text)
            if (bring := BRING.search(r.get("notes", ""))):
                out.append(f"🎒 Bring: {cut(bring[1].strip(), 80)}")
        if len(rows) > MOST and not full:
            out.append(f"+{len(rows) - MOST} more")
    out += [f"🏫 {school.headline(r)}" for r in school.current(day, until=day)]
    found = proposals.on(day)
    out += [f"✨ {p['title']}: {p['why']}" for p in found] if full else [f"✨ {p['title']}" for p in found[:2]]
    return [ltr + l for l in out]


def told(day: date) -> bool:
    """Was `day` already told, on either card?"""
    return _told() == day.isoformat()


def mark_told(day: date) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(STATE, json.dumps({"day": day.isoformat()}))


def over(today: date) -> bool:
    """The day last told has come: a 🌆 card still up is old."""
    return bool(_told()) and _told() <= today.isoformat()


def _told() -> str:
    try:
        return str(json.loads(STATE.read_text(encoding="utf-8")).get("day") or "")
    except (OSError, ValueError, AttributeError):
        return ""
