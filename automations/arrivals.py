"""The first arrival of each day, kept as a record (owner, 2026-12-23: "log every day the first time in
the day that I get a notification from Family Link that my son arrives at school ... just keep a record
of it ... if I ask for it, it'll be available").

A rule in rules.toml matches the arrival notification (its words and the place stay there, private) and
runs the action arrival_log with a label, e.g. "Dana at school". Only the day's first arrival is kept:
later arrivals that day, and leaving, change nothing. Nothing is shown; `bin/automations arrivals`
prints the record.

The time is the one the notification gives ("23 Dec at 09:18"): it can come in late, so when it was
seen is kept too. If its text has no time, the time it was seen is used, and the record says so.

Kept in var/arrivals.json: {label: {"YYYY-MM-DD": {"at": "HH:MM", "seen": "YYYY-MM-DD HH:MM",
"from": "notification" | "seen" | "triage log"}}}.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

from .paths import VAR, write_atomic

FILE = VAR / "arrivals.json"
_WHEN = re.compile(r"\b(\d{1,2}) ([A-Za-z]{3})[a-z]*\.? at (\d{1,2}):(\d{2})\b")
_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                       "nov", "dec"), 1)}


def when_of(text: str, seen: datetime) -> datetime | None:
    """The time in "23 Dec at 09:18", in the year that puts it at or before when it was seen."""
    m = _WHEN.search(text or "")
    if not m or m.group(2).lower() not in _MONTHS:
        return None
    day, month, hour, minute = int(m.group(1)), _MONTHS[m.group(2).lower()], int(m.group(3)), int(m.group(4))
    for year in (seen.year, seen.year - 1):
        try:
            at = datetime(year, month, day, hour, minute)
        except ValueError:
            return None
        if at <= seen + timedelta(days=1):          # a little slack for the phone's clock
            return at
    return None


def load(file=None) -> dict:
    try:
        data = json.loads((file or FILE).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def note(label: str, text: str, seen: datetime | None = None, file=None, source: str = "notification") -> bool:
    """Keep this arrival if it's the first of its day for this label (or earlier than the one kept).
    True if the record changed."""
    file = file or FILE
    seen = seen or datetime.now()
    at = when_of(text, seen)
    how = source
    if at is None:
        at, how = seen, "seen"
    data = load(file)
    days = data.setdefault(label, {})
    day = at.strftime("%Y-%m-%d")
    old = days.get(day)
    if old and old.get("at", "99:99") <= at.strftime("%H:%M"):
        return False
    days[day] = {"at": at.strftime("%H:%M"), "seen": seen.strftime("%Y-%m-%d %H:%M"), "from": how}
    data[label] = dict(sorted(days.items()))
    write_atomic(file, json.dumps(data, ensure_ascii=False, indent=1))
    return True


def report(label: str | None = None, days: int | None = None, file=None, today=None) -> str:
    """The record as lines, newest last: "Sun 20 Dec 2026  12:37"."""
    data = load(file)
    if not data:
        return "No arrivals recorded yet."
    since = None
    if days:
        since = ((today or datetime.now()) - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    out = []
    for name in sorted(data):
        if label and label.lower() not in name.lower():
            continue
        rows = [(d, r) for d, r in data[name].items() if not since or d >= since]
        out.append(f"{name}: {len(rows)} day(s), first arrival of each day")
        for d, r in rows:
            how = r.get("from")
            extra = {"notification": "", "seen": "  (when it was seen: the notification gave no time)"}.get(
                how, f"  (from the {how})")
            out.append(f"  {datetime.strptime(d, '%Y-%m-%d'):%a %-d %b %Y}  {r.get('at')}{extra}")
    return "\n".join(out) if out else "No arrivals recorded for that."
