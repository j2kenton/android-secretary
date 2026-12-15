"""Is it already in the owner's calendars? Things to schedule are only suggested,
never added by themselves, and first looked for in each calendar that counts
(it may be in one and missing from another).

Read-only: the phone's calendar provider, through adb. Which calendars count
is private.toml [calendars] ({label: calendar id}, ids from the provider).
Nothing here ever writes to a calendar.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
import tomllib
from datetime import datetime, timedelta

from . import android
from . import paths

WINDOW = timedelta(minutes=20)
NEAR = timedelta(minutes=5)             # another event this close: maybe the same one, written by someone else          # an event starting this close to the time counts
STOP = {"with", "and", "the", "for", "session", "meeting", "call", "today", "tomorrow", "tonight",
        "invite", "invitation", "calendar", "add", "event", "של", "עם"}


def _owner_names() -> set[str]:
    """The owner's own names (private.toml [people]): they're in the titles of their own events,
    so they tell nothing about which event it is."""
    try:
        people = tomllib.loads(paths.PRIVATE.read_text(encoding="utf-8")).get("people", {})
    except (AttributeError, OSError, tomllib.TOMLDecodeError):
        return set()
    return {w for name in people for w in re.findall(r"[^\W_]+", name.lower())}


STOP |= _owner_names()


def words(title: str) -> set[str]:
    """Telling words of a title: 'Dentist check-up with Dr Levi (#71869)'
    -> {'dentist', 'check', 'levi', '71869'}."""
    out = set()
    for w in re.findall(r"[^\W_]+", title.lower()):
        if (len(w) >= 4 or w.isdigit() and len(w) >= 3) and w not in STOP:
            out.add(w)
    return out


# The owner's own events are in Personal and Family both (owner, 2026-12-15: "family calendar too as a
# general rule"; the journey planner read only Personal and missed two Family appointments), and many
# Personal ones have a copy in Family (calendar_copy.py).
OWN = ["Personal", "Family"]


def own_ids(calendars: dict, names=None) -> list[int]:
    """The ids of the calendars named (default OWN), in that order: the first one is preferred."""
    return [int(calendars[n]) for n in (names or OWN) if n in calendars]


def one_each(rows: list[dict], order) -> list[dict]:
    """One row per event that's in several of the calendars (the same title and start, e.g. a Personal
    event and its Family copy): the one in the calendar earliest in `order` is kept, the rest dropped."""
    rank = {int(c): i for i, c in enumerate(order)}
    best: dict[tuple, dict] = {}
    for r in rows:
        k = (" ".join(r["title"].casefold().split()), r["begin"])
        if k not in best or rank.get(int(r["calendar_id"]), 99) < rank.get(int(best[k]["calendar_id"]), 99):
            best[k] = r
    keep = {id(r) for r in best.values()}
    return [r for r in rows if id(r) in keep]


def _alike(x: str, y: str) -> bool:
    """The same name spelt two ways: 'Kohen' and 'Cohen' (a Hebrew name in
    English letters has no one spelling)."""
    return x == y or (len(x) >= 5 and len(y) >= 5 and not x.isdigit() and not y.isdigit()
                      and SequenceMatcher(None, x, y).ratio() >= 0.8)


def same(title: str, other: str) -> bool:
    a, b = words(title), words(other)
    nums_a, nums_b = {w for w in a if w.isdigit()}, {w for w in b if w.isdigit()}
    if nums_a and nums_b:                       # booking numbers decide: #71869 isn't #71870
        return bool(nums_a & nums_b)
    return any(_alike(x, y) for x in a for y in b)


def events(begin: datetime, end: datetime) -> list[dict] | None:
    """[{title, begin (datetime), calendar_id}] in a window; None if the phone can't be read."""
    b, e = int(begin.timestamp() * 1000), int(end.timestamp() * 1000)
    out = android.adb_output(f"content query --uri content://com.android.calendar/instances/when/{b}/{e} "
                             "--projection title:begin:calendar_id", timeout=15)
    if out is None:
        return None
    found = []
    for line in out.splitlines():
        m = re.search(r"title=(.*), begin=(\d+), calendar_id=(\d+)\s*$", line)
        if m:
            found.append({"title": m[1], "begin": datetime.fromtimestamp(int(m[2]) / 1000),
                          "calendar_id": int(m[3])})
    return found


def where(start: datetime, title: str, calendars: dict[str, int]) -> dict[str, str] | None:
    """{label: the title of the matching event there, or ""} for each of
    `calendars`; None if the phone can't be read. An event at the same time
    with a title that doesn't match (someone else wrote it: 'D: Dr Cohen',
    'Physio @ Hadassah') is given as "?<its title>": maybe the same,
    the owner can tell."""
    found = events(start - WINDOW, start + WINDOW + timedelta(hours=1))
    if found is None:
        return None
    out = {}
    for label, cid in calendars.items():
        here = sorted((e for e in found if e["calendar_id"] == cid and abs(e["begin"] - start) <= WINDOW),
                      key=lambda e: abs(e["begin"] - start))          # the closest first
        hit = next((e["title"] for e in here if same(title, e["title"])), None)
        near = [e["title"] for e in here if abs(e["begin"] - start) <= NEAR and e["title"].strip()]
        out[label] = hit or (f"?{near[0]}" if near else "")
    return out


def there(found: dict[str, str] | None) -> bool:
    """In every calendar (a maybe doesn't count)."""
    return bool(found) and all(_has(v) for v in found.values())


def _has(v) -> bool:
    return bool(v) and not (isinstance(v, str) and v.startswith("?"))


def note(found: dict[str, str] | None) -> str:
    """Where it is: 'Already in Personal and Family', 'In Family ("D: Dr
    Cohen"); not in Personal', 'Not in your calendars yet; Family has
    "D: Dr Cohen" then: the same?', ''."""
    if not found:
        return ""
    have = {k: v for k, v in found.items() if _has(v)}
    maybe = {k: v[1:] for k, v in found.items() if isinstance(v, str) and v.startswith("?")}
    missing = [k for k in found if k not in have]
    if not missing:
        return f"Already in {' and '.join(have)}"
    named = [k + (' ("' + v + '")' if isinstance(v, str) else "") for k, v in have.items()]
    said = f"In {', '.join(named)}; not in {', '.join(missing)}" if have else "Not in your calendars yet"
    if maybe:
        said += "; " + ", ".join(k + ' has "' + v + '" then' for k, v in maybe.items()) + ": the same?"
    return said
