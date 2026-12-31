"""📌 Track this: a button on a group card the owner wants to hear more about (owner, 2026-12-31: "if a
high-priority notification pops up, there should be a button like 'Track this for me'").

A rally is announced with the place still to come, and the news that gives it would otherwise be one more line
for the round-up, or nothing. While something is tracked, the group digest is told about it (prompt()), and a
message from any watched group that adds something new to it comes back as a card of its own, with an alert, in
place of the one before. "⏹ Stop" on the card ends it; so do two days. Swiping the card away doesn't.

It listens to the groups the secretary reads already: no web searches, and no assistant run of its own.

Kept in var/tracks.json, one entry per card, by its notification id.
"""

from __future__ import annotations

import fcntl
import json
import shlex
from contextlib import contextmanager
from datetime import datetime, timedelta

from . import paths
from .paths import VAR, write_atomic
from .school import _read

FILE = VAR / "tracks.json"
KEEP = timedelta(days=2)

PROMPT = """

The owner is tracking these, and waits for news of them:
{rows}
A message from any group here that adds something new to one of them (its place or time, a change, roads closed for
it, called off, how it ended) is "update" with that ref, even when the group's profile would skip it or leave it for
a summary. "line" starts with what's new. A message that only repeats what the line above says, or is about another
event of the same kind, is not an update of it."""


@contextmanager
def _locked():
    """A tap and the digest are two processes: one change at a time."""
    FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(FILE.with_suffix(".lock"), "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _load() -> dict[str, dict]:
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def live(now: datetime | None = None) -> dict[str, dict]:
    """What's tracked now, by notification id."""
    at = (now or datetime.now()).isoformat(timespec="minutes")
    return {nid: t for nid, t in _load().items() if t.get("until", "") > at}


def start(nid: str, now: datetime | None = None) -> dict | None:
    """Track what the card `nid` told. None when it isn't known any more. Tapped again: two days from now."""
    from . import groups                              # it uses this file too
    now = now or datetime.now()
    row = next((r for r in reversed(_read(groups.SURFACED)) if r.get("nid") == nid), None)
    if not row:
        return None
    with _locked():
        tracks = live(now)                           # what's over goes, words and all
        tracks[nid] = {"nid": nid, "title": row.get("title") or row["line"][:45], "line": row["line"],
                       "text": row.get("text", ""), "group": row["group"], "telegram": bool(row.get("telegram")),
                       "at": row["at"], "until": (now + KEEP).isoformat(timespec="minutes")}
        write_atomic(FILE, json.dumps(tracks, ensure_ascii=False))
        return tracks[nid]


def update(nid: str, line: str) -> None:
    """The latest on it, so the next message is compared with that."""
    with _locked():
        tracks = live()
        if nid in tracks:                            # stopped while the assistant was reading: stays stopped
            tracks[nid].update(line=line, at=datetime.now().strftime("%Y-%m-%d %H:%M"))
            write_atomic(FILE, json.dumps(tracks, ensure_ascii=False))


def stop(nid: str) -> bool:
    with _locked():
        tracks = live()
        found = tracks.pop(nid, None) is not None
        write_atomic(FILE, json.dumps(tracks, ensure_ascii=False))
        return found


def prompt(tracks: dict[str, dict]) -> tuple[str, dict[str, dict]]:
    """The digest prompt's part on what's tracked, and what each ref in it stands for ("" and {} for nothing)."""
    refs = {f"t{n}": t for n, t in enumerate(tracks.values())}
    rows = "\n".join(f"- {k}: [{t['group']}, {t['at']}] {t['line']}" for k, t in refs.items())
    return (PROMPT.format(rows=rows) if refs else ""), refs


def cmd(what: str, nid: str) -> str:
    """The shell command of a card's "📌 Track" (start) or "⏹ Stop" (stop) button."""
    return f"{shlex.quote(str(paths.ROOT / 'bin' / 'automations'))} track {what} {shlex.quote(nid)}"


def until(t: dict) -> str:
    return f"{datetime.fromisoformat(t['until']):%a %H:%M}"
