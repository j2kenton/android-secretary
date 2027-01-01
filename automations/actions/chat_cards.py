"""Chat cards and their buttons, and clearing a notification once it's handled
(or queueing the clear to try again when adb is back).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shlex
import subprocess
import time
from datetime import datetime

from .. import paths
from ..paths import VAR, write_atomic
from .. import android
from .. import apps
from .. import built
from .. import digest as dg
from .. import groups as grp
from .. import school as sch
from .. import secretary
from .. import edits
from .. import freetime
from .. import script
from .. import reminders
from .. import said as say
from .. import details
from . import cards

log = logging.getLogger("automations")


def _source_opener(r: dict) -> str | None:
    """What tapping an update opens (owner, 2026-12-15: "if I click on a notification, it should take me
    to that posting"): the app its suggestion names (open_package), else the link the notification
    carries (a posting), else its chat for a chat app, else the email itself in Gmail (a search for
    its sender and subject), else the app it came from."""
    if r.get("open_package"):
        return android.cmd_open_app(r["open_package"])
    if r.get("url"):
        return android.cmd_open_url(r["url"])
    if r.get("package") == "com.whatsapp":
        jid = _chat_jid(r.get("title", ""))
        if jid:
            return android.cmd_open_whatsapp_chat(jid)
    if r.get("package") == cards.GMAIL:
        url = gmail_search_url(r.get("title", ""), (r.get("text") or "").split("\n")[0])
        if url:
            return android.cmd_open_url(url)
    return android.cmd_open_app(r["package"]) if r.get("package") else None




def gmail_search_url(sender: str, subject: str = "", words: str = "") -> str | None:
    """A Gmail link that finds one email by its sender and subject (or by some words): Android hands
    mail.google.com links to the Gmail app."""
    from urllib.parse import quote
    sender = re.sub(r"^Snoozed:\s*", "", sender or "").strip()
    parts = []
    if sender:
        parts.append(f'from:"{sender}"')
    if subject.strip():
        parts.append(f'subject:"{subject.strip()[:80]}"')
    if words.strip():
        parts.append(words.strip()[:80])
    if not parts:
        return None
    return "https://mail.google.com/mail/u/0/#search/" + quote(" ".join(parts), safe="")



CHAT_APPS = apps.packages("chat_card")      # one card per chat or person (automations/apps/)


CALL_APPS = ("com.truecaller",)         # its "Missed call" notification names the caller
MISSED_CALL = re.compile(r"^missed call\b", re.I)


def _person(r: dict) -> str | None:
    """Who a private message or a missed call is from (the contact's name);
    None for groups and for other apps."""
    pkg, title = r.get("package"), sch.clean(r.get("title", ""))
    if pkg in CALL_APPS and MISSED_CALL.match(title):
        return sch.clean((r.get("text") or "").split("\n")[0]) or None
    if pkg in CHAT_APPS and not grp.parse(r.get("title", ""), "", lambda t: False)[0]:
        return re.sub(r"\s*\(\d+ (?:new )?messages?\)$", "", title) or None
    return None


def _from_contact(r: dict, capped: set[str] = frozenset()) -> bool:
    """A message from someone in the phone's contacts: always a card of its
    own, never a 🗂 line, even a "good night" (owner, 2026-12-02). Not spam or
    promos ("ignore"), not missed calls, not senders kept to the summary."""
    who = _person(r)
    return bool(who) and r.get("kind") != "ignore" and r.get("package") not in CALL_APPS \
        and who.lower() not in capped and who.lower() in android.contact_names()


def _chat_name(r: dict) -> str:
    """The chat a message is from: a WhatsApp group ("Group: Sender") or the person."""
    group, _s, _t = grp.parse(r.get("title", ""), "", lambda t: False)
    return group or _person(r) or sch.clean(r.get("title", ""))


def _chat_nid(r: dict) -> str | None:
    """One card per group chat, and one per person across WhatsApp, SMS,
    Telegram and missed calls (one card per person); None for other apps."""
    group = grp.parse(r.get("title", ""), "", lambda t: False)[0]
    if r.get("package") in CHAT_APPS and group:
        return "chat-" + hashlib.sha1(f"{r['package']}|{group}".encode()).hexdigest()[:10]
    person = _person(r)
    return "person-" + hashlib.sha1(person.encode()).hexdigest()[:10] if person else None


def chat_card(r: dict, book: dict, chats: dict, school: dict | None = None) -> None:
    """A chat's card, posted afresh with each message: the messages since the
    card was last cleared (newest last, up to 6), the latest suggestion, and one
    button (reply if there's a reply to offer, else open the chat). `chats` maps
    a live card's id to its lines and updates."""
    nid = _chat_nid(r)
    entry = chats.setdefault(nid, {"lines": [], "urgent": False})
    call = r.get("package") in CALL_APPS
    icon = "📞 " if call else ""
    line = f"{r.get('at', '')[11:16]} {icon}{r['summary']}".strip()
    if cards.EMPTY_POST.match((r.get("text") or "").strip()):    # "3 new messages", "📷 Photo": a stand-in for want of words
        if not entry["lines"] or entry.get("empty"):
            entry["lines"] = (entry["lines"] + [line])[-6:]
            entry["empty"] = True
    else:
        if entry.pop("empty", False):          # words at last: the stand-ins go
            entry["lines"] = []
        if call:
            entry["lines"] = (entry["lines"] + [line])[-6:]
        else:                                  # one summary of the conversation, replaced as it grows (owner, 2026-12-14)
            at = r.get("at", "")[11:16]
            first = entry.setdefault("first", at)
            entry["gist"] = r["summary"]
            span = f"{first}–{at}" if first and first != at else at
            calls = [l for l in entry["lines"] if l in entry.get("call_lines", [])]
            entry["lines"] = calls[-5:] + [f"{span} {r['summary']}".strip()]
        if call:
            entry.setdefault("call_lines", []).append(line)
            entry["call_lines"] = entry["call_lines"][-6:]
    entry["urgent"] = entry["urgent"] or r["kind"] == "act_now"
    entry["needs"] = entry.get("needs") or r["kind"] in ("act_now", "reply")     # while it's up: its texts stay unread
    if call:
        entry["called"] = True
    else:                                      # where they last wrote: "Open chat" goes there
        entry["via"] = {k: r.get(k, "") for k in ("package", "title", "app")}
    n = entry["count"] = entry.get("count", len(entry["lines"]) - 1) + 1      # all of them, not just the 6 shown
    what = "updates" if entry.get("called") else "messages"
    head = f"{'❗' if entry['urgent'] else '💬'} {_chat_name(r)}" + (f" · {n} {what}" if n > 1 else "")
    body = "\n".join(dg.LTR + l for l in entry["lines"])
    if r["kind"] in secretary.OWN_CARD:
        entry["ask"] = r
    said, deadline = _said_in_chat(r, entry)
    ask = entry.get("ask") or r                # a "later" message after a question keeps the question
    if ask.get("suggestion") and ask["kind"] in secretary.OWN_CARD:
        body += f"\n{dg.LTR}→ {ask['suggestion']}"
    if ask["kind"] == "schedule" and ask.get("calendar"):
        body += f"\n{dg.LTR}📅 {ask['calendar']}"
    fill = details.buttons(r, _reply_number(r, book)) if not call else []
    if fill:                                   # asked for details: the answer filled in, for the owner to check
        body += f"\n{dg.LTR}📋 Asks for details: tap Fill to open the reply with them typed in."
    elif ask["kind"] == "reply" and (ask.get("reply") or ask.get("replies")) and ask.get("package") == "com.whatsapp":
        whatsapp_reply_card(ask, _contacts(book), nid=nid, head=head, body=body, deadline=deadline,
                            said=said)
        return
    buttons = fill + ([_open_chat_button(entry["via"], book)] if entry.get("via") else [])
    add = cards._calendar_button(ask) if ask["kind"] == "schedule" else None
    if add:                                    # an appointment sent by text or WhatsApp (a clinic's): add it from here
        buttons.insert(0, add)
    if entry.get("called"):
        number = _contacts(book).get(_chat_name(r), "") or (
            _chat_name(r) if re.fullmatch(r"\+?[\d -]{7,}", _chat_name(r)) else "")
        if number:
            buttons.append(("📞 Call back", f"{android.BIN}/termux-telephony-call {shlex.quote(number)}"))
    if r.get("open_package"):                  # "check it in the Healthfund app": that app, not the text
        buttons.append((f"📲 Open {r['app_named']}",
                        android.cmd_open_app(r["open_package"])))
    if not buttons:
        buttons = [(f"Open {r['app']}", android.cmd_open_app(r["package"]))]
    cards._card_with_reminders(nid, head, body, buttons, "high" if entry["urgent"] else "default", which=cards.SNOOZE,
                         about="", deadline=deadline, said=said)


def _said_in_chat(r: dict, entry: dict) -> tuple[dict | None, datetime | None]:
    """(the time the chat last gave, else the deadline its messages state) for the card's ⏰ times, kept in the
    card's `entry`. The newest message to give a time wins ("make it 9"), one that gives none leaves it, and one
    that calls it off ends it. A time that has passed is dropped, so an old one never leaves the card with no ⏰."""
    now = datetime.now()
    said = cards._said(r)
    if said and said["kind"] == say.OFF:
        entry.pop("said", None)
        entry.pop("deadline", None)
        return None, None
    if said is None and say.ahead(entry.get("said"), now):
        return entry["said"], None
    entry.pop("said", None)
    if said and say.ahead(said, now):
        entry["said"] = said
        entry.pop("deadline", None)
        return said, None
    before = reminders.local_time(entry.pop("deadline", None) or "")
    deadlines = (cards._message_deadline(r), before if before and before > now else None)
    deadline = min((d for d in deadlines if d is not None), default=None)
    if deadline:
        entry["deadline"] = deadline.isoformat()
    return None, deadline


def _reply_number(r: dict, book: dict) -> str | None:
    """The number a person's chat replies go to: WhatsApp's own id first, else the contacts book. None for a group."""
    title = (r.get("title") or "").strip()
    if grp.parse(title, "", lambda t: False)[0]:
        return None
    if r.get("package") == "com.whatsapp":
        jid = _chat_jid(title)
        if jid and jid.endswith("@s.whatsapp.net"):
            return "+" + jid.split("@")[0]
    number = _contacts(book).get(title)
    if not number and re.fullmatch(r"\+?[\d -]{7,}", title):
        number = title
    return number or None


def _contacts(book: dict) -> dict:
    """The contacts (name -> number), read once per run into `book`."""
    if not book:
        try:
            book.update(android.contacts() or {"": ""})
        except android.AndroidError as e:
            log.warning("contacts unavailable (%s); chat buttons will open the app", e)
            book[""] = ""
    return book


def _open_chat_button(r: dict, book: dict) -> tuple[str, str]:
    """💬 Open chat, straight into the chat: a WhatsApp group by its id, a
    person by their number from the contacts. The app itself only when neither
    is known (the label says so)."""
    if r.get("package") == "com.whatsapp":
        jid = _chat_jid(r["title"])
        group = grp.parse(r["title"], "", lambda t: False)[0]
        look = edits.look(group or sch.clean(r["title"]), _chat_nid(r) or "", bool(group))   # read once, once open
        if jid:
            return ("💬 Open chat", android.cmd_open_whatsapp_chat(jid) + look)
        if not group:
            cmd = android.cmd_open_whatsapp_number(_contacts(book).get(sch.clean(r["title"]), ""))
            if cmd:
                return ("💬 Open chat", cmd + look)
    if r.get("package") in cards.SMS_APPS:
        number = _contacts(book).get(sch.clean(r["title"]), "") or (sch.clean(r["title"]) if re.fullmatch(r"\+?[\d -]{7,}", sch.clean(r["title"])) else "")
        if number:
            return ("💬 Open chat", android.cmd_open_sms_thread(number))
    return (f"Open {r['app']}", android.cmd_open_app(r["package"]))


def _chat_jid(title: str) -> str | None:
    """The WhatsApp chat id for a notification title ("Group: Sender" or a contact)."""
    group, _s, _t = grp.parse(title, "", lambda t: False)
    return android.jid_for(group or sch.clean(title))


def whatsapp_reply_card(r: dict, book: dict[str, str], nid: str | None = None,
                        head: str | None = None, body: str | None = None,
                        deadline: datetime | None = None, said: dict | None = None) -> None:
    """A suggested WhatsApp reply. "✏️ Open with reply" opens that chat: a
    contact's with the reply typed in, a group's (which can't be prefilled)
    with the reply copied, to paste. "💬 Open chat" just opens it. Either
    removes the card. Nothing is sent from here."""
    if nid is None:                             # a card of its own, not a chat's: its own time
        nid = "reply-" + secretary.item_id(r)
        said, deadline = cards._times(r)
    title = r["title"].strip()
    name = dg.LTR + title
    _learn_jid(title)
    jid = _chat_jid(title)
    group = grp.parse(title, "", lambda t: False)[0]
    number = None
    if not group:
        number = ("+" + jid.split("@")[0]) if jid and jid.endswith("@s.whatsapp.net") else book.get(title)  # WhatsApp's own id first

    def typed(text: str) -> str:
        """Open the chat with `text` typed in (a group's: copied, to paste); then what the owner really
        sends there is kept next to it, to learn from (edits.py, owner, 2026-12-14)."""
        learn = edits.offer(title, r.get("summary", ""), text, key=_chat_nid(r) or "", group=bool(group))
        if group:
            return (f"{android.cmd_copy(text)}; {android.cmd_open_whatsapp_chat(jid)}; "
                    f"{android.BIN}/termux-toast 'Reply copied: paste and send'{learn}") if jid \
                else android.cmd_whatsapp_reply(text, None) + learn       # chat unknown: WhatsApp asks which chat
        return android.cmd_whatsapp_reply(text, number) + learn

    options = [] if r.get("reply") else (r.get("replies") or [])[:2]
    if options:                                 # only the owner knows which: one button each, either opens the chat
        suggested = " / ".join(options)
        buttons = [(f"✏️ {_label(o)}", typed(o)) for o in options]
    else:
        suggested = r["reply"]
        look = edits.look(title, _chat_nid(r) or "", bool(group))   # once open, read once for the chat memory
        second = ("💬 Open chat", android.cmd_open_whatsapp_chat(jid) + look) if jid \
            else ("📋 Copy reply", android.cmd_copy(r["reply"]))
        if not jid and not group and android.cmd_open_whatsapp_number(number or ""):
            second = ("💬 Open chat", android.cmd_open_whatsapp_number(number) + look)
        buttons = [("✏️ Open with reply", typed(r["reply"])), second]
    if r.get("times"):                        # asked when the owner is free: the real free times, worked out at the tap
        buttons.insert(1, ("📅 Offer times", offer_times_cmd(number=number, jid=jid if group else None,
                                                            hebrew=script.dominant(r.get("text", "")) == "HEBREW")))
    cards._card_with_reminders(nid, head or f"💬 {name}", f"{body or r['summary']}\nSuggested: {suggested}",
                         buttons, "default", which=cards.SNOOZE,
                         about="", deadline=deadline, said=said)


def offer_times_cmd(number: str | None = None, jid: str | None = None, hebrew: bool = False,
                    copy: bool = False) -> str:
    """📅 Offer times (freetime.py): the chat opened with the owner's free times typed in (a group's: copied,
    to paste; `copy`: just copied, e.g. for an email). Nothing is sent."""
    run = shlex.quote(str(paths.ROOT / "bin" / "automations"))
    args = (["--to", number] if number else []) + (["--jid", jid] if jid else []) + (["--he"] if hebrew else []) \
        + (["--copy"] if copy else [])
    return f"{android.cmd_toast('Working out your free times…')}; {run} offer-times {' '.join(map(shlex.quote, args))}"


def offer_times(to: str = "", jid: str = "", hebrew: bool = False, copy: bool = False, minutes: int | None = None) -> int:
    """From a 📅 Offer times tap: the free times now, into the chat (or the clipboard)."""
    msg = freetime.offer(minutes=minutes, hebrew=hebrew, zone=copy)
    if msg is None:
        android.toast("Couldn't read the calendar: no free times")
        return 1
    if jid:
        cmd = f"{android.cmd_copy(msg)}; {android.cmd_open_whatsapp_chat(jid)}; {android.cmd_toast('Free times copied: paste and send')}"
    elif copy:
        cmd = f"{android.cmd_copy(msg)}; {android.cmd_toast('Free times copied: paste them in')}"
    else:
        cmd = android.cmd_whatsapp_reply(msg, to or None)
    subprocess.run(["sh", "-c", cmd], timeout=60)
    log.info("offer-times: offered %d line(s)", msg.count("\n") - 1)
    return 0


def _label(text: str, n: int = 22) -> str:
    """A reply as a button label: short enough to fit."""
    text = " ".join(text.split())
    if len(text) <= n:
        return text
    cut = text[:n + 1]                         # a word ending right at n stays whole
    return (cut.rsplit(" ", 1)[0] if " " in cut[n // 2:] else cut[:n - 1]).rstrip(" ,.") + "…"


def _learn_jid(title: str) -> None:
    group, _s, _t = grp.parse(title, "", lambda t: False)
    name = group or sch.clean(title)
    if name and not android.jid_for(name):
        android.whatsapp_jids(refresh=True)


def _clear(event) -> bool:
    """Get a watched message out of the way: mark it read via Tasker (the app's
    own button), and if the notification is still there a few seconds later,
    snooze it (adb). Either can be missing; then it just stays.

    A chat's own notification (WhatsApp's per-chat one, any Telegram one) is
    never snoozed: Android keeps a snoozed notification snoozed when the app
    updates it, so every later message in that chat would vanish unseen and
    stay unread. Nor is it
    dismissed: if it can't be marked read (tried twice), it stays in the shade
    and the log says so. Only a notification that went once its "Mark as read"
    was pressed counts as cleared (better a notification left up than a chat
    left unread with nothing to show for it).

    Returns whether it went because its "Mark as read" was pressed."""
    import time
    key, pkg, title = event.get("key"), event.get("package", ""), event.get("title", "")
    if not key:
        return False
    name = android.chat_filter(title) or key
    if pkg in android.NEVER_SNOOZE and not is_chat_notification(pkg, key):
        return False    # WhatsApp's summary: clearing it would take the chats under it too

    def gone(wait: float) -> bool:
        time.sleep(wait)
        return not any(n.get("key") == key for n in android.notifications())

    if gone(0):         # already gone (read, swiped): "marked read" would be a guess
        return False

    for _attempt in range(2):                    # a second try: most misses were timing
        if not android.mark_read(pkg, title, key):
            break
        if gone(4):
            log.info("marked read: %s", name)
            _clear_orphan_summary(pkg)
            return True
    if is_chat_notification(pkg, key):
        # Never a snooze or a dismiss (see above): it stays where it can be seen.
        log.warning("couldn't mark read %s: left in the shade", name)
        return False
    if not android.snooze(key):
        log.info("couldn't clear %s (Tasker didn't, adb not reachable): retried once adb is back", key)
        retry_later(key)
        return False
    _clear_orphan_summary(pkg)
    return False


def is_chat_notification(pkg: str, key: str) -> bool:
    """A notification the app keeps updating with each new message in one chat.
    WhatsApp's summary ("…|1|null|…") isn't one. Neither is Telegram's: its id
    is the account number + 1 (chat ids are large hashes); it carries one
    chat's title but no "Mark as read", and swiping it takes the chat
    notifications under it along, unread."""
    if pkg == cards.TELEGRAM:
        return key.split("|")[2:3] not in (["1"], ["2"], ["3"])
    if pkg in cards.SMS_APPS:
        # One notification per conversation (its tag is the thread), updated with
        # each SMS: a snoozed promo from the card company would hide its next transaction
        # alert. Marked read, or left.
        return True
    return pkg == "com.whatsapp" and key.split("|")[3:4] != ["null"]


def _clear_orphan_summary(pkg: str) -> None:
    """WhatsApp/Telegram keep a summary ("2 messages from 2 chats") over their
    chat notifications. Once no chat notification of that app is left, the
    summary is an empty header: dismiss it too (Tasker, like a swipe). Never a
    snooze: a snoozed summary hides every chat notification posted under it."""
    if pkg != "com.whatsapp":                   # Telegram's chat notifications look like summaries
        return
    mine = [n for n in android.notifications() if n.get("packageName") == pkg]
    chats = [n for n in mine if n["key"].split("|")[3:4] != ["null"]]
    if not chats:
        for n in mine:
            android.dismiss(pkg, n.get("title", ""), n["key"])



def _sms_match(n: dict) -> tuple[str, str]:
    """(last 9 digits of the sender, the first 30 letters/digits of the text)."""
    body = re.sub(r"^\W*(likely )?spam\W*", "", n.get("content", ""), flags=re.I)
    return re.sub(r"\D", "", n.get("title", ""))[-9:], re.sub(r"\W", "", body)[:30]


def spam_dedupe(event, **_):
    """Truecaller warns about a spam SMS and the Messages app shows the same SMS:
    keep the warning (it's the protection), mark the plain copy read. Runs on
    either one arriving, since either can come first."""
    if event.get("package") not in ("com.truecaller", *cards.SMS_APPS):
        return
    live = android.notifications()
    warned = [_sms_match(n) for n in live if n.get("packageName") == "com.truecaller"
              and "spam" in n.get("content", "")[:25].lower()]
    for n in live:
        if n.get("packageName") not in cards.SMS_APPS:
            continue
        num, text = _sms_match(n)
        if any((num and num == w[0]) or (len(text) >= 12 and text == w[1]) for w in warned):
            log.info("spam SMS from %s: Truecaller's warning kept, the Messages copy marked read", num or "?")
            _clear({"key": n["key"], "package": n["packageName"], "title": n.get("title", "")})



def clear_noise(event, clear: dict | None = None, **_):
    """Clear (snooze) a notification that matches the [clear] table: a short,
    exact list of known noise. Comes back -> cleared again."""
    n = {"packageName": event.get("package", ""), "title": event.get("title", ""), "content": event.get("body", "")}
    how = built.mode(n["packageName"], n["title"], n["content"])
    if how == "clear" and event.get("key"):          # built from an idea: swiped, never snoozed (built.py)
        live = next((x for x in android.notifications() if x.get("key") == event["key"]), None)
        if live and built.mode(n["packageName"], live.get("title") or "", live.get("content") or "") == "clear" \
                and android.dismiss(n["packageName"], n["title"], event["key"]):    # still that one, not a newer message
            log.info("swiped (built from an idea): %s", n["title"][:40])
    if how in ("clear", "hide"):
        return
    # A whole app of promotions: swiped (Tasker), which works with Wireless debugging off and doesn't come back after
    # a week as a snooze does. One whose title can't be used for that is snoozed below.
    swipe = n["packageName"] in (clear or {}).get("swipe", [])
    if swipe and event.get("key") and n["packageName"] not in android.NEVER_SNOOZE \
            and android.dismiss(n["packageName"], n["title"], event["key"]):
        log.info("swiped (its app is never news): %s", n["title"][:40])
        return
    # A blank one is only cleared from a whole-app entry (some apps post blank ones).
    whole_app = swipe or n["packageName"] in (clear or {}).get("packages", [])
    if not event.get("key") or not (whole_app or n["title"] or n["content"]) or not dg.is_noise(n, clear):
        return
    if n["packageName"] in android.NEVER_SNOOZE:      # would hide the chats' later messages
        return
    if n["packageName"] in cards.SMS_APPS:                  # a conversation: marked read, never snoozed
        _clear(event)
        return
    if n["packageName"] == cards.ZOHO:                      # an email: its "Mark as read", else snoozed
        _clear(event)
        return
    if android.snooze(event["key"]):
        log.info("cleared noise: %s", (n["title"] or n["content"])[:40])


# Clears that failed because adb wasn't reachable (after a reboot, until Wireless
# debugging is back on), tried again by the retry-clears rule once it is. Only
# snoozable notifications are queued (never a chat's own: see NEVER_SNOOZE).
RETRY_FILE = VAR / "retry-clears.json"


def retry_later(key: str) -> None:
    if key.split("|")[1:2] and key.split("|")[1] in android.NEVER_SNOOZE:
        return
    try:
        pending = json.loads(RETRY_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pending = {}
    pending.setdefault(key, time.time())
    VAR.mkdir(parents=True, exist_ok=True)
    write_atomic(RETRY_FILE, json.dumps(pending))


def retry_clears(event, max_age_hours: float = 24, **_):
    """Snooze what couldn't be cleared while adb was down, once adb is back.
    Dropped when it's gone from the shade by itself, or after `max_age_hours`."""
    try:
        pending = json.loads(RETRY_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not pending or android.adb_output("echo ok", timeout=20) != "ok\n":
        return                                   # nothing queued, or adb still down: next time
    live = {n.get("key") for n in android.notifications()}
    for key, since in list(pending.items()):
        if key not in live or time.time() - since > max_age_hours * 3600:
            del pending[key]
        elif android.snooze(key):
            log.info("cleared once adb was back: %s", key)
            del pending[key]
    write_atomic(RETRY_FILE, json.dumps(pending))


def clear_noise_sweep(event, clear: dict | None = None, **_):
    """The same as clear_noise, for what's already on the phone: noise posted
    before the daemon started (boot), or that comes back when a snooze runs out
    without being posted again."""
    for n in android.notifications():
        if n.get("key") and not n["key"].startswith("0|com.termux.api|"):   # never our own cards
            clear_noise({"key": n["key"], "package": n.get("packageName", ""), "title": n.get("title", ""),
                         "body": n.get("content", "")}, clear=clear)
