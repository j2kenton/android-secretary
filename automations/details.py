"""Suggested replies to a request for details (owner, 2026-12-15: "if someone asks me for details, the
secretary should be able to suggest the list filled out if possible").

When a message asks for several personal details (full name, date of birth, ID number, address, email,
phone, health fund), its card gets a "📋 Fill: <who>" button for each person kept in private.toml under
[details.people.<alias>]. The button opens the chat with the answer typed in, in the order the message
asked, for the owner to check and send. Nothing is sent from here.

The values live only in private.toml (git-ignored) and in the button's own command on the phone: they
are never sent to the assistant, never logged and never written anywhere else. A detail a profile
doesn't have is left blank for the owner to fill in."""

from __future__ import annotations

import logging
import re
import shlex
import tomllib

from . import android
from . import apps
from . import paths

log = logging.getLogger(__name__)

# field -> (English label, Hebrew label, how a message asks for it)
FIELDS = {
    "name": ("Full name", "שם מלא",
             r"\bfull name\b|\bname and surname\b|\bfirst and last name\b|שם מלא|שם ושם משפחה|שם פרטי ומשפחה"),
    "birth_date": ("Date of birth", "תאריך לידה", r"\bdate of birth\b|\bbirth ?date\b|\bd\.?o\.?b\b|תאריך לידה"),
    "id_number": ("ID number", "ת.ז.",
                  r"\bid (?:number|no\.?)\b|\bidentity (?:number|card)\b|\bteudat zehut\b|\bpassport (?:number|no\.?)\b"
                  r"|תעודת זהות|ת\.ז\.?|ת\"ז|מספר זהות"),
    "address": ("Address", "כתובת", r"\b(?:home |postal |street )?address\b|כתובת(?! מייל| דוא)"),
    "email": ("Email", "מייל", r"\be-?mail\b|מייל|דוא\"?ל|אימייל"),
    "phone": ("Phone", "טלפון", r"\b(?:cell|mobile|phone|telephone)(?: phone)?(?: number)?\b|טלפון|נייד|פלאפון"),
    "health_fund": ("Health fund", "קופת חולים", r"\bkupat ?cholim\b|\bhealth (?:fund|insurer|maintenance)\b|\bhmo\b"
                    r"|קופת חולים|קופ\"ח"),
}
ASKING = re.compile(r"\bplease (?:send|provide|give|fill)|\bcan you (?:send|provide|give)|\bwe need\b|\bdetails\b|\?"
                    r"|נא לשלוח|אנא שלח|בבקשה|לשלוח|פרטים|צריך|צריכה", re.I)
HEBREW = re.compile(r"[֐-׿]")
MAX_BUTTONS = 2


def requested(text: str) -> list[str]:
    """The details a message asks for, in the order it asks: three or more, or two with a request.
    [] when it isn't a request for details."""
    found = []
    for key, (_en, _he, pattern) in FIELDS.items():
        m = re.search(pattern, text or "", re.I)
        if m:
            found.append((m.start(), key))
    keys = [k for _at, k in sorted(found)]
    if len(keys) >= 3 or (len(keys) == 2 and ASKING.search(text or "")):
        return keys
    return []


def people(data: dict | None = None) -> list[dict]:
    """The profiles in private.toml's [details.people], in the file's order, each with "alias" and "label"."""
    if data is None:
        data = _private()
    table = (data.get("details") or {}).get("people") or {}
    if not isinstance(table, dict):
        return []
    out = []
    for alias, p in table.items():
        if isinstance(p, dict):
            out.append({**{k: str(v) for k, v in p.items() if isinstance(v, (str, int))},
                        "alias": alias, "label": str(p.get("label") or alias)})
    return out


def _private() -> dict:
    if paths.PRIVATE is None:
        return {}
    try:
        with paths.PRIVATE.open("rb") as f:
            return tomllib.load(f)
    except (OSError, ValueError):
        return {}


def filled(keys: list[str], person: dict, hebrew: bool = False) -> str:
    """The answer: one line per detail asked for, in that order; one the profile lacks is left blank."""
    lines = []
    for k in keys:
        en, he, _pattern = FIELDS[k]
        lines.append(f"{he if hebrew else en}: {person.get(k, '').strip()}".rstrip())
    return "\n".join(lines)


def buttons(r: dict, number: str | None = None, data: dict | None = None) -> list[tuple[str, str]]:
    """"📋 Fill: <who>" buttons for a message asking for details (none if it doesn't, or no profile is
    kept). WhatsApp: the chat opens with the answer typed in; a text: the SMS opens with it; else it's copied."""
    keys = requested(r.get("text") or "")
    if not keys:
        return []
    who = people(data)
    if not who:
        log.info("details asked for, but no [details.people] in private.toml")
        return []
    hebrew = bool(HEBREW.search(r.get("text") or ""))
    out = []
    for p in who[:MAX_BUTTONS]:
        text = filled(keys, p, hebrew)
        out.append((f"📋 Fill: {p['label']}"[:30], command(r, text, number)))
    log.info("details asked for (%d): %d fill button(s)", len(keys), len(out))   # never the values
    return out


def command(r: dict, text: str, number: str | None) -> str:
    """Open the reply with `text` typed in, for the owner to check and send."""
    pkg = r.get("package")
    if pkg == "com.whatsapp":
        return android.cmd_whatsapp_reply(text, number)
    if number and pkg in apps.packages("kind", "sms"):
        return (f"{android.BIN}/am start --user 0 -a android.intent.action.SENDTO "
                f"-d {shlex.quote('smsto:' + number)} --es sms_body {shlex.quote(text)}")
    return f"{android.cmd_copy(text)}; {android.cmd_open_app(pkg)}" if pkg else android.cmd_copy(text)
