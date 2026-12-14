"""Who an update is forwarded to, and the "↪ To …" button that does it.

Every summary update and email card offers one forward button (owner,
2026-12-10): to the owner's partner when it's something the household would
want to know (school, the building, the neighbourhood, community events,
news, the weather), else to the owner themselves, e.g. their own "notes to
self" WhatsApp group (work, AI, tech, jobs). If in doubt: to the owner, who
can always forward it on.

private.toml [forward]:
  partner = "<contact name>"        (default: [school] forward_to)
  me = "group:<a group of just you>" or "+972..." (your own number), or a list
       of them: the first that can be opened is used.
A group whose chat id isn't known yet (WhatsApp only reveals it through a
notification, and nobody else posts in a group of one) is passed over; with
nothing to open, "↪ Forward" opens WhatsApp's chat picker with the text filled in.
"""

from __future__ import annotations

import hashlib
import logging
import re
import shlex
import time

from . import android
from . import owner
from .paths import VAR

log = logging.getLogger("automations")

PARTNER, ME = "partner", "me"

# Group profiles and mail routes whose updates the household shares. Not shul or
# prayer groups, and not groups the partner is already in (family, kid_care).
PARTNER_PROFILES = {"building", "community", "neighbourhood", "shuttle", "news", "school"}
PARTNER_ROUTES = {"school", "neighborhood"}

_BOOK = {"at": 0.0, "numbers": {}}

# A long text (a news round-up) goes by the clipboard: it's kept in a file the button copies, the chat opens,
# and the owner pastes it (owner, 2026-12-14: "the whole full text, not just what was in my notification").
LONG = 1200
STASH = VAR / "forward"
KEEP_DAYS = 14


def _stash(text: str) -> str:
    STASH.mkdir(parents=True, exist_ok=True)
    cutoff = time.time() - KEEP_DAYS * 86400
    for old in STASH.glob("*.txt"):
        if old.stat().st_mtime < cutoff:
            old.unlink(missing_ok=True)
    path = STASH / (hashlib.sha1(text.encode()).hexdigest()[:12] + ".txt")
    path.write_text(text, encoding="utf-8")
    return str(path)


def for_profiles(profile: str | None) -> str:
    """PARTNER for a group whose profile the household shares, else ME."""
    return PARTNER if set((profile or "").split(",")) & PARTNER_PROFILES else ME


def for_route(route: str) -> str:
    return PARTNER if route in PARTNER_ROUTES else ME


def target(who: str) -> str:
    """The configured contact, group ("group:<name>") or number for PARTNER or ME ("" if none).
    For a list, the first that can be opened: a number, or a group whose chat id is known."""
    if who == PARTNER:
        return str(owner.setting("forward", "partner", "") or owner.setting("school", "forward_to", "") or "")
    me = owner.setting("forward", "me", "") or ""
    options = [str(x) for x in (me if isinstance(me, list) else [me]) if x]
    return next((t for t in options if not t.startswith("group:") or _group_jid(t[6:])), "")


def _number(name: str) -> str | None:
    """A contact's number by name (the contacts read at most once an hour)."""
    if time.time() - _BOOK["at"] > 3600:
        try:
            _BOOK.update(at=time.time(), numbers=android.contacts() or {})
        except android.AndroidError as e:
            log.warning("contacts unavailable (%s): forwards open WhatsApp's chat picker", e)
            _BOOK["at"] = time.time()
    return _BOOK["numbers"].get(name)


def _squash(name: str) -> str:
    """"Meeeeee!" and "Meeee!" alike: lower case, repeated letters once."""
    return re.sub(r"(.)\1+", r"\1", name.strip().lower())


def _group_jid(name: str) -> str | None:
    """A group's chat id by its name, however many repeated letters (None if not known yet)."""
    jid = android.jid_for(name, exact=True)
    if jid:
        return jid
    want = _squash(name)
    return next((j for k, j in android.whatsapp_jids().items() if _squash(k) == want and j.endswith("@g.us")), None)


def label(who: str, t: str | None = None) -> str:
    t = target(who) if t is None else t
    if not t or (t.startswith("group:") and not _group_jid(t[6:])):
        return "↪ Forward"                      # nobody to go straight to: WhatsApp's chat picker
    if who == ME:
        return "↪ To Me"
    return "↪ Forward" if t.startswith(("group:", "+")) else f"↪ To {t}"


def button(who: str, text: str) -> tuple[str, str]:
    """("↪ To …", command): WhatsApp opens with `text` typed in, ready to send.
    Nothing is sent from here."""
    t, text = target(who), text.strip()
    if len(text) > LONG:
        jid = _group_jid(t[6:]) if t.startswith("group:") else None
        number = t if t.startswith("+") else (_number(t) if t and not t.startswith("group:") else None)
        chat = android.cmd_open_whatsapp_chat(jid) if jid else \
            android.cmd_whatsapp_reply("", number) if number else android.cmd_open_app("com.whatsapp")
        cmd = (f"{android.BIN}/termux-clipboard-set < {shlex.quote(_stash(text))}; {chat}; "
               f"{android.BIN}/termux-toast 'Copied the full text: paste and send'")
        return (label(who, t), cmd)
    if t.startswith("group:"):
        jid = _group_jid(t[6:])
        cmd = (f"{android.cmd_copy(text)}; {android.cmd_open_whatsapp_chat(jid)}; "
               f"{android.BIN}/termux-toast 'Copied: paste and send'") if jid \
            else android.cmd_whatsapp_reply(text, None)          # the chat picker, text filled in
    elif t.startswith("+"):
        cmd = android.cmd_whatsapp_reply(text, t)
    else:
        cmd = android.cmd_whatsapp_reply(text, _number(t) if t else None)
    return (label(who, t), cmd)
