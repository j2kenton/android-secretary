"""Summary cards you can page through: one update per card (owner, 2026-12-10:
"never combine multiple messages in the same notification"; one update is
easy to read and to forward).

The card shows the first update not yet marked seen: its summary and, where the
whole text is kept, a divider and the whole text under it. "↪ To …" (left) opens
WhatsApp with the same typed in, for the owner's partner or for the owner
(forward.py); "Next ›" (right) marks it seen and shows the next, and on the
last one "✓ Done" removes the card. Tapping the card opens the update's source
when it has one (the email, the app, the group). A stack never goes all at once
(owner, 2026-12-16: "you generally don't want to get rid of all of them at once";
a tap had hidden five): a tap or a swipe takes away only the update shown, and
the card comes back at once, quietly, with the rest; only the last one ends it.

State lives in var/summaries/<name>.json: the ids marked seen, and the updates
waiting (with their forward button and source), so a button's command can show
the next one without redoing the digest.
"""

from __future__ import annotations

import fcntl
import json
import shlex
from contextlib import contextmanager
from pathlib import Path

from .paths import VAR, write_atomic
from . import android
from . import digest as dg
from . import forward

ROOT = Path(__file__).resolve().parent.parent
DIR = VAR / "summaries"

MAX_CHARS = 1200      # an update longer than this is cut (an expanded card shows about this much)


def _path(name: str) -> Path:
    return DIR / f"{name}.json"


def _load(name: str) -> dict:
    try:
        return json.loads(_path(name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"seen": [], "pending": [], "title": name, "nid": name, "priority": "low"}


def _save(name: str, st: dict) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    write_atomic(_path(name), json.dumps(st, ensure_ascii=False))


@contextmanager
def _locked():
    """One change at a time: a "Next ›" tap and a digest posting at the same moment
    mustn't undo each other (the seen update coming back)."""
    DIR.mkdir(parents=True, exist_ok=True)
    with open(DIR / ".lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _same(line: str) -> str:
    return " ".join(str(line).casefold().split())


DIVIDER = "─" * 12    # between the summary, the whole text and the original (owner, 2026-12-15)


def layers(*parts: str | None) -> str:
    """The summary first, then the whole text, then the original, each once: a part the
    same as one before it (a short message is its own summary), or a longer part
    already inside another (the notification's start, inside the whole text), is left out."""
    parts = [p.strip() for p in parts if p and str(p).strip()]

    def inside(p: str, q: str, before: bool) -> bool:
        a, b = _same(p), _same(q)
        return (a == b and before) or (a != b and len(a) >= 20 and a in b)
    kept = [p for k, p in enumerate(parts)
            if not any(inside(p, q, j < k) for j, q in enumerate(parts) if j != k)]
    return f"\n{DIVIDER}\n".join(kept)


def page(pending: list[list]) -> list[tuple[str, str]]:
    """What the card shows: the first update waiting, as [(id, line)] (empty if none)."""
    return [(pending[0][0], pending[0][1])] if pending else []


def post(name: str, title: str, items, nid: str | None = None, priority: str = "low",
         on_tap: str | None = None, to: str = forward.ME) -> list[tuple[str, str]]:
    """Show the unseen `items`, oldest first: (id, line) or (id, line, {"to":
    forward.PARTNER | forward.ME, "open": a command opening its source, "full": the
    whole text, "summary": the summary alone (the line without its time and source),
    "original": the text as it came, when it isn't part of the whole text, "ids": the
    ids of the lines it brings together, all seen once it is}). With a whole
    text, the card and what ↪ sends are the summary, a divider, then the whole text
    (owner, 2026-12-15: "now the summary, then the whole thing, and then the original").
    `to`: who an update without its own "to" is forwarded to. on_tap: what tapping
    the card opens for an update without its own "open". Returns the unseen (id, line)s."""
    with _locked():
        return _post(name, title, items, nid, priority, on_tap, to)


def _post(name, title, items, nid, priority, on_tap, to):
    st = _load(name)
    seen = set(st.get("seen", []))
    before = {p[0]: p[2] for p in st.get("pending", []) if len(p) > 2}
    pending, targets, lines = [], {}, set()
    for item in items:
        i, line, meta = item[0], item[1], dict(item[2]) if len(item) > 2 and item[2] else {}
        if i in seen:
            continue
        if _same(line) in lines:                # the identical update twice: shown once, and the
            st["seen"] = (st.get("seen", []) + [i])[-3000:]    # copy never comes back after it
            continue
        lines.add(_same(line))
        who = meta.get("to") or to
        via = targets.setdefault(who, forward.target(who))
        old = before.get(i) or {}
        summary, full, original = meta.pop("summary", None), meta.pop("full", None), meta.pop("original", None)
        sent = layers(summary or line, full, original) if full or original else line
        body = layers(line, full, original) if full or original else line
        if (old.get("line"), old.get("to"), old.get("via"), old.get("sent", line)) == (line, who, via, sent) \
                and old.get("fwd"):
            meta["fwd"] = old["fwd"]            # worked out already: no contacts lookup again
        else:
            meta["fwd"] = list(forward.button(who, sent))
        if sent != line:
            meta["sent"] = sent
        if body != line:
            meta["body"] = body
        meta.update(to=who, line=line, via=via)
        pending.append([i, line, meta])
    st.update(pending=pending, title=title, nid=nid or name, priority=priority, on_tap=on_tap)
    st.pop("buttons", None)
    _save(name, st)
    render(name)
    return [(p[0], p[1]) for p in pending]


def seen(name: str) -> set[str]:
    """The ids of the lines the owner already hid."""
    return set(_load(name).get("seen", []))


def render(name: str, quiet: bool = False) -> None:
    """Show the first update waiting (`quiet`: no sound, as an update to the card that's up)."""
    st = _load(name)
    pending, nid = st.get("pending", []), st.get("nid", name)
    if not pending:
        android.remove(nid)
        return
    i, line = pending[0][0], pending[0][1]
    meta = pending[0][2] if len(pending[0]) > 2 else {}
    line = whole = meta.get("body") or line     # the summary, then the whole text
    if len(line) > MAX_CHARS:
        line = line[:MAX_CHARS - 8] + "… (cut)"
    cmd = f"{shlex.quote(str(ROOT / 'bin' / 'automations'))} seen {shlex.quote(name)} {shlex.quote(i)}"
    buttons = [tuple(meta["fwd"])] if meta.get("fwd") else []
    buttons.append(("Next ›" if len(pending) > 1 else "✓ Done", cmd))     # only this update; the originals are untouched
    title = f"{st.get('title', name)} ({len(pending)})"
    # Every tap marks this one seen and brings the rest back: Android takes a tapped card away, and one with no
    # source to open (a channel whose chat isn't known) had no such step, so a tap hid 17 (owner, 2026-12-31).
    # That one shows its text; the rest come back first, since the dialog waits until it's closed.
    back = f"({cmd} >/dev/null 2>&1 &)"
    opener = meta.get("open") or st.get("on_tap")
    on_tap = f"{opener}; {back}" if opener else f"{back}; {android.cmd_show_text(title, dg.LTR + whole)}"
    android.notify(title, dg.LTR + line,
                   notif_id=nid, priority=st.get("priority", "low"), on_tap=on_tap, buttons=buttons,
                   on_delete=back, alert_once=quiet)


def mark_seen(name: str, ids: list[str]) -> None:
    """The owner saw these lines: drop them, show the next page (or nothing)."""
    with _locked():
        st = _load(name)
        ids = [*ids, *(i for p in st.get("pending", []) if p[0] in ids and len(p) > 2 for i in p[2].get("ids", []))]
        gone = set(ids)
        st["seen"] = (st.get("seen", []) + [i for i in ids if i not in st.get("seen", [])])[-3000:]
        st["pending"] = [p for p in st.get("pending", []) if p[0] not in gone]
        _save(name, st)
        render(name, quiet=True)
