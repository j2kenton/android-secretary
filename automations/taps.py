"""What the owner does with the cards: opens one, presses a button, or swipes it away.

Every card with an id says so on its own, in var/taps.log: each tap and button runs a
shell line that appends one line first (no Python on a tap, so the button is as quick
as before), and a swipe runs one too (termux-notification --on-delete). Removing a
card from the code doesn't count as a swipe: Android only says so when the owner clears it.

A line is the time, then {"nid", "card" (its title), "what": open | button | swipe,
"label" (a button's)}: no message text. It stays on the phone (var/ is git-ignored) and
lines older than KEEP_DAYS go.

Once a week, review() turns patterns into ideas for the 💡 Ideas card (ideas.py):
a card always swiped away and never opened, or one whose same button is pressed nearly
every time. Each idea is only offered: "✅ Build it" hands it to the assistant session,
where the owner reads it and decides. Nothing here changes a rule by itself.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import time
from collections import defaultdict

from .paths import VAR, write_atomic

LOG = VAR / "taps.log"
KEEP_DAYS = 90
BIN = os.path.join(os.environ.get("PREFIX", "/data/data/com.termux/files/usr"), "bin")


def logged(command: str | None, nid: str, title: str, what: str, label: str = "") -> str:
    """The shell line that notes this tap in var/taps.log, then runs `command`."""
    entry = json.dumps({"nid": nid, "card": title[:80], "what": what, **({"label": label[:40]} if label else {})},
                       ensure_ascii=False)
    note = f"printf '%s %s\\n' \"$({BIN}/date +%s)\" {shlex.quote(entry)} >> {shlex.quote(str(LOG))}"
    return f"{note}; {command}" if command else note


def read(days: float = 28, now: float | None = None) -> list[dict]:
    """The taps of the last `days` days, oldest first, each with "at" (epoch seconds)."""
    since = (now or time.time()) - days * 86400
    out = []
    try:
        lines = LOG.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in lines:
        at, _, raw = line.partition(" ")
        try:
            row = {**json.loads(raw), "at": int(at)}
        except (ValueError, TypeError):            # not a line of ours: skipped
            continue
        if row["at"] >= since and row.get("what") in ("open", "button", "swipe") \
                and all(isinstance(row.get(k, ""), str) for k in ("nid", "card", "label")):
            out.append(row)
    return out


def trim(now: float | None = None) -> int:
    """Lines older than KEEP_DAYS go. Returns how many went."""
    try:
        lines = LOG.read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    since = (now or time.time()) - KEEP_DAYS * 86400
    kept = [l for l in lines if l.split(" ", 1)[0].isdigit() and int(l.split(" ", 1)[0]) >= since]
    if len(kept) < len(lines):
        write_atomic(LOG, "".join(l + "\n" for l in kept))
    return len(lines) - len(kept)


def kind(title: str) -> str:
    """A card's title without what changes from one to the next (counts, times, numbers)."""
    t = re.sub(r"\(\d+\)|\d+/\d+|\d{1,2}:\d{2}|\d+", "", title)
    return re.sub(r"\s+", " ", t).strip(" :·-")


def review(days: float = 28, times: int = 4, share: float = 0.8, now: float | None = None) -> list[str]:
    """Ideas from the last `days` days of taps, one line each (ideas.pick reads them):
    a card swiped `times` times or more and never opened, and a card whose one button
    took `share` of what was done with it, `times` times or more."""
    rows = read(days, now)
    weeks = max(1, round(days / 7))
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:                               # by card id (a chat's card keeps one), and by kind of card
        groups["nid:" + r.get("nid", "")].append(r)
        if kind(r.get("card", "")):
            groups["kind:" + kind(r.get("card", ""))].append(r)
    out, said = [], set()
    for key, rs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        card = kind(rs[-1].get("card", "")) or rs[-1].get("card", "")
        if not card or card in said:
            continue
        swipes = sum(r["what"] == "swipe" for r in rs)
        used = [r for r in rs if r["what"] != "swipe"]
        if swipes >= times and not used:
            out.append(f"Cards \"{card}\": cleared {swipes} times in {weeks} weeks, never opened and no button "
                       "pressed (maybe only read in the shade). A line on a summary card instead, or not at all")
            said.add(card)
            continue
        buttons = defaultdict(int)
        for r in rs:
            if r["what"] == "button" and r.get("label"):
                buttons[r["label"]] += 1
        if buttons:
            label, n = max(buttons.items(), key=lambda kv: kv[1])
            if n >= times and n >= share * len(rs):
                out.append(f"Cards \"{card}\": \"{label}\" pressed {n} of {len(rs)} times in {weeks} weeks. "
                           "Do that without the card, or make it what a tap on the card does")
                said.add(card)
    return out
