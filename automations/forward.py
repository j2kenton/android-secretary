"""Who an update is forwarded to, and the "↪ To …" button that does it.

Every summary update and email card offers one forward button (owner,
2026-12-10): to the owner's partner when it's something the household would
want to know (school, the building, the neighbourhood, community events,
news, the weather), else to the owner themselves, e.g. their own "notes to
self" WhatsApp group (work, AI, tech, jobs). If in doubt: to the owner, who
can always forward it on.

private.toml [forward]:
  partner = "<contact name>"        (default: [school] forward_to)
  me = "group:<a group of just you>" or "+972..." (your own number).
A group whose chat id isn't known yet (WhatsApp only reveals it through a
notification, and nobody else posts in a group of one) opens WhatsApp's chat
picker with the text filled in: pick the chat and send.
"""

from __future__ import annotations

import logging
import re
import time

from . import android
from . import owner

log = logging.getLogger("automations")

PARTNER, ME = "partner", "me"

# Group profiles and mail routes whose updates the household shares. Not shul or
# prayer groups, and not groups the partner is already in (family, kid_care).
PARTNER_PROFILES = {"building", "community", "neighbourhood", "shuttle", "news", "school"}
PARTNER_ROUTES = {"school", "neighborhood"}

_BOOK = {"at": 0.0, "numbers": {}}


def for_profiles(profile: str | None) -> str:
    """PARTNER for a group whose profile the household shares, else ME."""
    return PARTNER if set((profile or "").split(",")) & PARTNER_PROFILES else ME


def for_route(route: str) -> str:
    return PARTNER if route in PARTNER_ROUTES else ME


def target(who: str) -> str:
    """The configured contact, group ("group:<name>") or number for PARTNER or ME ("" if none)."""
    if who == PARTNER:
        return str(owner.setting("forward", "partner", "") or owner.setting("school", "forward_to", "") or "")
    return str(owner.setting("forward", "me", "") or "")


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


def label(who: str) -> str:
    t = target(who)
    if who == PARTNER and t and not t.startswith(("group:", "+")):
        return f"↪ To {t}"
    return "↪ To Me" if who == ME else "↪ Forward"


def button(who: str, text: str) -> tuple[str, str]:
    """("↪ To …", command): WhatsApp opens with `text` typed in, ready to send.
    Nothing is sent from here."""
    t, text = target(who), text.strip()
    if t.startswith("group:"):
        jid = _group_jid(t[6:])
        cmd = (f"{android.cmd_copy(text)}; {android.cmd_open_whatsapp_chat(jid)}; "
               f"{android.BIN}/termux-toast 'Copied: paste and send'") if jid \
            else android.cmd_whatsapp_reply(text, None)          # the chat picker, text filled in
    elif t.startswith("+"):
        cmd = android.cmd_whatsapp_reply(text, t)
    else:
        cmd = android.cmd_whatsapp_reply(text, _number(t) if t else None)
    return (label(who), cmd)
