"""Pieces every card is built from: the button rules, a card of Claude's own, the
forward and approval buttons, and reminders on a card.
"""

from __future__ import annotations

import logging
import re
import shlex
from datetime import datetime

from .. import owner
from .. import paths
from ..paths import VAR
from .. import android
from .. import apps
from .. import digest as dg
from .. import school as sch
from .. import reminders
from .. import said as say
from .. import extract as ext
from .. import working

log = logging.getLogger("automations")


def _fmt(text: str, event: dict) -> str:
    try:
        return text.format(**event)
    except (KeyError, IndexError):
        return text


def _enrich(event: dict, extract_name: str | None) -> tuple[dict, bool]:
    """Add an extractor's fields to the event for templates. Returns (event, matched)."""
    if not extract_name:
        return event, True
    sender = event.get("contact") or event.get("title") or event.get("number", "")
    fields = ext.EXTRACTORS[extract_name](event.get("body", ""), sender)
    return ({**event, **fields}, True) if fields else (event, False)


def _pick(template: str, fallback: str | None, event: dict, matched: bool) -> str:
    """Use the template when the extractor matched and every field resolves, else the fallback."""
    if matched:
        try:
            return template.format(**event)
        except (KeyError, IndexError):
            pass
    return _fmt(fallback or template, event)



DIGESTS = VAR / "digests"

# Card rule: anything with an action, or important, gets a card of its own
# (its own buttons, readable, tappable). Only purely informational lists are
# grouped on one card.


OPEN_CHAT = "💬 Open chat"           # only on a button that goes straight into the chat
NO = ("✋", "↩ Undo", "Not now")      # a card's "no": on the left
YES = ("✓", "✅")                     # its "yes": on the right


def _sides(buttons) -> list[tuple[str, str]]:
    """Android's convention (owner, 2026-12-11): the negative on the left, the affirmative on the right,
    anything else (a snooze, open, forward) between them in its own order."""
    buttons = list(buttons)
    no = [b for b in buttons if b[0].startswith(NO)]
    yes = [b for b in buttons if b[0].startswith(YES) and b not in no]
    return no + [b for b in buttons if b not in no and b not in yes] + yes


def _own_card(nid: str, title: str, text: str, buttons: list[tuple[str, str]] = (),
              priority: str = "high", on_tap: str | None = None, opens: tuple[str, str] | None = None,
              alert_once: bool = False, icon: str | None = None, stays: bool = False) -> None:
    """One item, one card. Each button also removes the card (not with `stays`). No "hide" button:
    a swipe does the same. Tapping opens the most useful place: a chat card its chat, like the app's own
    notification, else what a button that only opens something opens (_opens), and the card goes; that button
    is then left out, since the tap does it. `opens`: what the tap opens when no button does (a group card
    whose buttons forward or reply)."""
    done = android.cmd_remove_notification(nid)
    if on_tap is None:
        opener = next((b for b in buttons if b[0] == OPEN_CHAT), None) \
            or next((b for b in buttons if _opens(*b)), None) or opens
        if opener:
            on_tap = f"{opener[1]}; {done}"
            buttons = [b for b in buttons if b[1] != opener[1]]     # the tap does it: no button for it too
    else:                                       # (owner, 2026-12-14: "remove any button that only does what
        buttons = [b for b in buttons if b[1] != on_tap]           # clicking the notification does")
    buttons = _sides(buttons)
    if len(buttons) >= 3:                       # three share the width: about 9 characters each show
        buttons = [(_short(label), cmd) for label, cmd in buttons]
    # 🔄 refreshes the card in place: it stays up (owner, 2026-12-16: "If I refresh it, I would kind of expect it
    # to stay there and refresh"); so does ↪ forward (owner, 2026-12-22: "I'd still like it to keep the
    # notification on screen"). Every other button takes it away.
    buttons = [(label, cmd if stays or label.startswith(KEEPS) else f"{cmd} {'&&' if label.startswith('⏰') else ';'} {done}")
               for label, cmd in buttons]
    android.notify(title, dg.LTR + text, notif_id=nid, priority=priority, buttons=buttons, on_tap=on_tap,
                   alert_once=alert_once, **({"icon": icon} if icon else {}))
    working.done(nid)                            # whatever was under way on it, this card says what came of it


WORKING = "🔄"                           # in a title: something is going on right now. Never for a card that isn't.


def _in_progress(nid: str, doing: str, what: str, text: str, buttons: list[tuple[str, str]] = (),
                 on_tap: str | None = None, priority: str = "low", alert_once: bool = True, again: str = "",
                 goes_on: bool = False) -> None:
    """A card for something under way: "🔄 Building: <what>", with the circling arrows as its icon. Every one is
    posted here, so they all look the same (owner, 2027-01-01). Post the result on the same `nid`; if this process
    ends without one, the daemon says so there (_stopped), with `again` as its "↻ Try again". `goes_on`: no process
    is at work on it, it just isn't over (📌 tracking)."""
    _own_card(nid, f"{WORKING} {doing}: {what}", text, buttons, priority=priority, on_tap=on_tap,
              alert_once=alert_once, icon="sync")
    if not goes_on:
        working.start(nid, what, again)


def _stopped(up: set[str], found: list[dict]) -> None:
    """Work that ended without saying how it went (working.stopped): its card, if it's still up (`up`), says so
    instead of looking busy for ever."""
    for d in found:
        working.done(d["nid"])
        log.warning("%s: stopped before it finished", d["nid"])
        if d["nid"] in up:
            _own_card(d["nid"], f"⚠️ Stopped halfway: {d['what']}"[:60],
                      "It ended before it could say how it went, so I can't tell whether it was done.",
                      [("↻ Try again", d["again"])] if d["again"] else [], priority="default")


KEEPS = ("🔄", "↪", "📌")                # buttons that leave the card up (📌: it turns into the tracked one)


_OPENS = re.compile(r"(^|\s)Open\b|^(🗺|👁|📧|🔗)|\bView\b|\bRoutes\b", re.I)


def _opens(label: str, cmd: str) -> bool:
    """A button that only opens something (a chat, an email, the calendar, a map, a link), so tapping the card
    can do the same (owner, 2026-12-14: every card clickable, to the most useful place). Not one that does
    something: the secretary's own commands, a copy, a reply or forward typed in."""
    if "bin/automations" in cmd or "termux-clipboard-set" in cmd or ("wa.me" in cmd and "text=" in cmd):
        return False
    return bool(_OPENS.search(label)) or "termux-open-url" in cmd or "android.intent.action.VIEW" in cmd


def _short(label: str) -> str:
    """A label for a card with three buttons, where only about 9 characters
    show: "⏰ Remind me tonight" -> "⏰ Tonight", "↪ Forward to Dana" -> "↪ To Dana"
    (cut off, "Forward…", "Remind…", "Remind…" tell nothing)."""
    for long, short in (("⏰ Remind me tonight", "⏰ Tonight"), ("⏰ Remind me tomorrow", "⏰ Tomorrow"),
                        ("⏰ In an hour", "⏰ In 1h"), ("📄 Open plan", "📄 Plan"),
                        ("↪ Forward to ", "↪ To ")):
        if label.startswith(long):
            return short + label[len(long):]
    return label



_CONTACTS: dict = {"at": 0.0, "book": {}}


def _number(name: str) -> str | None:
    """A contact's number by name (contacts cached for an hour)."""
    if not name:
        return None
    if datetime.now().timestamp() - _CONTACTS["at"] > 3600:
        try:
            _CONTACTS.update(at=datetime.now().timestamp(), book=android.contacts())
        except android.AndroidError as e:
            log.warning("contacts unavailable: %s", e)
    return _CONTACTS["book"].get(name)


def _forward_target(school: dict | None, group: str) -> str:
    """Who a school group's items go to: [school.forward] by group name, else forward_to."""
    school = school or {}
    for key, target in (school.get("forward") or {}).items():
        if sch.clean(key) in sch.clean(group):
            return target
    return school.get("forward_to", "")


def _class_label(school: dict | None, group: str) -> str:
    """[school.labels]: "Grade 10 (Ofek)" for a class group, else the group name."""
    for key, label in ((school or {}).get("labels") or {}).items():
        if sch.clean(key) in sch.clean(group):
            return label
    return group


def _forward_button(target, text: str) -> tuple[str, str] | None:
    """↪ button. target: a contact name, or {contact, label} (its chat opens with
    `text` typed in), or "group:<name>" (copy `text` and open that group if its
    chat id is known, else WhatsApp's chat picker). The owner sends."""
    if not target:
        return None
    if isinstance(target, dict):
        contact, name = target.get("contact", ""), target.get("label") or target.get("contact", "")
        return (f"↪ Forward to {name}", android.cmd_whatsapp_reply(text, _number(contact)))
    if target.startswith("group:"):
        name = target[6:]
        jid = android.jid_for(name)
        if jid:
            return (f"↪ Forward to {name}", f"{android.cmd_copy(text)}; {android.cmd_open_whatsapp_chat(jid)}; "
                                 f"{android.BIN}/termux-toast 'Copied: paste and send'")
        return (f"↪ Forward to {name}", android.cmd_whatsapp_reply(text, None))
    return (f"↪ Forward to {target}", android.cmd_whatsapp_reply(text, _number(target)))


APPROVAL = re.compile(r"אישור\s*הורים|parent(al)?\s*(approval|consent)|permission slip", re.I)


def _approval_button(texts, school: dict | None) -> tuple[str, str] | None:
    """A school item that needs a parent's approval, from a school listed in
    private.toml [school.approval] match (approvals that are given in the school app): a
    button that opens that app. None otherwise."""
    cfg = (school or {}).get("approval") or {}
    blob = " ".join(t for t in texts if t)
    if not cfg.get("app") or not APPROVAL.search(blob):
        return None
    if not any(m.lower() in blob.lower() for m in cfg.get("match", [])):
        return None
    return (cfg.get("label", "📲 Approve in app"), android.cmd_open_app(cfg["app"]))



def _without_times(text: str) -> str:
    """A card's text without the time each listed message came ("‎12:24 Dana: …"):
    what's left says what it's about (a time in it is a deadline)."""
    return "\n".join(re.sub(r"^[\u200e\u200f\u2066-\u2069]*\d{1,2}:\d\d\s", "", l) for l in text.splitlines())


def _card_with_reminders(nid: str, title: str, text: str, buttons: list[tuple[str, str]],
                         priority: str = "high", day=None, which=("evening", "morning"),
                         about: str | None = None, opens: tuple[str, str] | None = None,
                         deadline: datetime | None = None, on_tap: str | None = None,
                         alert_once: bool = False, starts: bool = False, said: dict | None = None) -> None:
    """A card with "⏰ Remind me tonight / tomorrow" after its own buttons (as
    many as fit in three: a reminder never pushes out the card's own button).
    A reminder takes the card away and brings it back then, with the same
    buttons and the same tap (reminders.py). Only this card is snoozed: the
    app's own notification is never touched (a snoozed chat hides its next messages).
    `said`: the time the message gives (said.py): the first ⏰ is about then, and stands for the deadline."""
    now = datetime.now()
    if said and said.get("at"):
        deadline, starts = say.bounds(said)
    elif deadline is None:
        deadline = reminders.deadline_in(about if about is not None else _without_times(f"{title}\n{text}"), now, day)
        if deadline and deadline <= now and day is None:       # a time that's over is no deadline
            deadline = None
    reminders.offer(nid, title, text, buttons, priority, day, now, which=tuple(which), deadline=deadline, opens=opens,
                    starts=starts, said=said)      # starts: the deadline is an event's start (a last-call ⏰)
    # A button the tap stands for isn't shown (_own_card), so it doesn't take the place of the ⏰ the message asked for.
    room = 3 + (say.ahead(said, now) and on_tap is None and any(l == OPEN_CHAT or _opens(l, c) for l, c in buttons))
    shown = (list(buttons) + reminders.buttons(nid, now, day, which, deadline=deadline, starts=starts, said=said))[:room]
    gone = [t for label, cmd in shown if label.startswith("⏰") and (t := reminders.expires(cmd, now))]
    reminders.set_check(nid, min(gone, default=None))     # then offer times that still work (pop_stale)
    _own_card(nid, title, text, shown, priority=priority, opens=opens, on_tap=on_tap, alert_once=alert_once)


# Cards for one person, one thing to do or one email can be snoozed (owner, 2026-12-11:
# "text messages could be snoozeable", the Zoho card "could have another one for snoozing").
SNOOZE = ("evening", "morning")



# Returned by an action whose Claude call failed (its input is kept for the
# next run): the engine then holds off its "soon" runs for a while.
FAILED = "failed"



GMAIL = apps.package("gmail")
ZOHO = apps.package("zoho_mail")



# A post that says nothing by itself (a channel's "2 new messages", "📷 Sent a photo"): no 🗂 line.
EMPTY_POST = re.compile(r"^(\d+ new messages?|(📷|🎥|🎤|🖼️?)?\s*(sent an? )?(photo|video|image|sticker|gif|voice message)"
                        r"( was sent)?|📷|🎥)$", re.I)



def _calendar_button(r: dict) -> tuple[str, str] | None:
    """📅 Add to calendar, for a record with an event (its start, length and place).
    Nothing is ever added without this tap."""
    e = r.get("event")
    if not e:
        return None
    try:
        datetime.fromisoformat(e["start"])
    except (KeyError, TypeError, ValueError):
        return None
    return ("📅 Add to calendar", calendar_add_cmd(e["title"], e["start"], int(e.get("minutes") or 30),
                                               e.get("location", ""), r.get("text", "")))


def calendar_add_cmd(title: str, start: str, minutes: int, location: str = "", text: str = "", calendar: str = "") -> str:
    """An add button's command: the event goes straight into the calendar (plans.calendar_add: a card with 📅 View
    event and ↩ Undo; owner, 2026-12-27, after Google Calendar's own screen kept saying "No calendars have been
    synchronised"). `calendar`: "Personal" or "Family", else it's judged at the tap. That screen, prefilled, for
    an event with no time of day and where no [calendar_copy] calendars are set up. `text` (the message) is only
    for the screen: a stranger's words stay out of a run that can write to the calendar."""
    if len(start) > 10 and (owner.setting("calendar_copy", "personal") or owner.setting("calendar_copy", "family")):
        args = [f"--title={title}", f"--start={start}", f"--minutes={minutes}"]
        args += [f"--location={location}"] if location else []
        args += [f"--calendar={calendar}"] if calendar else []
        run = shlex.quote(str(paths.ROOT / "bin" / "automations"))
        return f"(nohup {run} calendar-add {' '.join(shlex.quote(a) for a in args)} >/dev/null 2>&1 &)"
    begin = int(datetime.fromisoformat(start).timestamp() * 1000)
    return android.cmd_calendar_insert(title, begin, begin + minutes * 60_000, location, text)


def _said(r: dict) -> dict | None:
    """The time a message gives, for its card's first ⏰: the one read from its words, else an event's start."""
    return r.get("when") or say.of_event(r.get("event"), datetime.now())


def _message_deadline(r: dict) -> datetime | None:
    """Use a calendar start or a deadline stated in the message. A time already over when it was written ("sorry I
    missed you at 15:00"), or a bare "today", is no deadline: the card keeps its usual ⏰ times."""
    event = r.get("event") or {}
    start = reminders.local_time(event.get("start") or "")
    written = reminders.local_time(r.get("at") or "") or datetime.now()
    summary = r.get("summary") or r.get("line") or ""
    if start:
        return start
    found = reminders.deadline_in(summary, written) or reminders.deadline_in(r.get("text", ""), written)
    return found if found and found > written else None



def _times(r: dict) -> tuple[dict | None, datetime | None]:
    """(the time a message gives, else the deadline it states) for the ⏰ times of a card of its own."""
    said = _said(r)
    if said and said["kind"] == say.OFF:
        return None, None
    return (said, None) if say.ahead(said, datetime.now()) else (None, _message_deadline(r))



SMS_APPS = apps.packages("kind", "sms")



TELEGRAM = apps.package("telegram")
