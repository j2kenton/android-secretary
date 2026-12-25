"""Small automations built from a 💡 Ideas card (ideas.py), switched on and off by a tap.

Each is data, never code: which notifications (an app, and words in the title and text) and what
happens to them. An assistant drafts it, but only these fields are read, so nothing a notification
says can become a command or a pattern of its own.

    {"id", "title", "mode", "package", "name": "<exact title, or empty>",
     "is": [...], "starts": [...], "all": [[either, or], [and this]]}     a "#" in a phrase = any number

mode "hide": no card and no summary line; the notification itself is left alone.
     "clear": the same, and it's swiped away. A swipe, never a snooze: an app that reuses one
              notification for everything would have its later messages hidden too.
     "line":  at most a line on the 🗂 summary, never a card (a text message is marked read).
Kept in var/secretary/built.json, read whenever it changes, so switching on needs no restart.
"""

from __future__ import annotations

import json
import re

from . import secretary
from .paths import write_atomic

STATE = secretary.DIR / "built.json"
MODES = ("hide", "clear", "line")
_MARKS = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_cache: tuple = (None, [])


class Invalid(ValueError):
    """A draft that can't be used, and why (shown on the card)."""


def clean(s: str) -> str:
    return re.sub(r"\s+", " ", _MARKS.sub("", s or "")).strip().lower()


def _phrase(p: str) -> str:
    return r"\d+".join(re.escape(part) for part in clean(p).split("#"))


def check(d: dict) -> dict:
    """The draft with only the known fields, each of the right shape. Raises Invalid."""
    def words(key):
        v = d.get(key) or []
        v = [v] if isinstance(v, str) else v
        if not isinstance(v, list) or len(v) > 8 or not all(isinstance(x, str) and 2 < len(clean(x)) <= 120 for x in v):
            raise Invalid(f"its {key!r} words can't be used")
        return v
    groups = d.get("all") or []
    if not isinstance(groups, list) or len(groups) > 5:
        raise Invalid("its words can't be used")
    out = {"mode": d.get("mode"), "package": str(d.get("package") or "").strip(), "name": str(d.get("name") or "").strip()[:80],
           "is": words("is"), "starts": words("starts"), "all": []}
    for g in groups:
        out["all"].append([g] if isinstance(g, str) else g)
        if not out["all"][-1] or not isinstance(out["all"][-1], list) \
                or not all(isinstance(x, str) and 2 < len(clean(x)) <= 120 for x in out["all"][-1]):
            raise Invalid("its words can't be used")
    if out["mode"] not in MODES:
        raise Invalid("it isn't something that can be built as a simple rule")
    if not re.fullmatch(r"[A-Za-z][\w.]+", out["package"]):
        raise Invalid("it doesn't say which app")
    if not (out["is"] or out["starts"] or out["all"]):
        raise Invalid("it would match everything from that app")
    return out


def matches(rule: dict, package: str, title: str, text: str) -> bool:
    if package != rule["package"] or (rule.get("name") and clean(title) != clean(rule["name"])):
        return False
    body = clean(text)
    if rule.get("is") and not any(re.fullmatch(_phrase(p), body) for p in rule["is"]):
        return False
    if rule.get("starts") and not any(re.match(r"\W*" + _phrase(p), body) for p in rule["starts"]):
        return False
    return all(any(re.search(_phrase(p), body) for p in g) for g in rule.get("all", []))


def rules() -> list[dict]:
    """What's switched on. A file that can't be read counts as nothing on."""
    global _cache
    try:
        st = STATE.stat()
        stamp = (str(STATE), st.st_mtime_ns, st.st_size)
        if _cache[0] != stamp:
            _cache = (stamp, [r for r in json.loads(STATE.read_text(encoding="utf-8")) if r.get("mode") in MODES])
        return _cache[1]
    except (OSError, ValueError, AttributeError):
        return []


def mode(package: str, title: str, text: str) -> str | None:
    """What a switched-on build does with this notification, or None."""
    return next((r["mode"] for r in rules() if matches(r, package, title, text)), None)


def switch_on(rule: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(STATE, json.dumps([r for r in rules() if r["id"] != rule["id"]] + [rule], ensure_ascii=False, indent=1))


def switch_off(rid: str) -> None:
    if STATE.exists():
        write_atomic(STATE, json.dumps([r for r in rules() if r["id"] != rid], ensure_ascii=False, indent=1))
