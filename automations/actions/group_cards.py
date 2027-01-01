"""Group and school chats: collecting them, their digests and their cards.
"""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import date, datetime
from pathlib import Path

from .. import android
from .. import assistant
from .. import claude
from .. import digest as dg
from .. import groups as grp
from .. import school as sch
from .. import secretary
from .. import memory
from .. import forward
from .. import edits
from .. import summaries
from .. import tracking
from .. import working
from .. import mail_review
from .. import calendars as cal
from . import cards, chat_cards

log = logging.getLogger("automations")


def _school_card(r: dict, today=None, forward_to="", label: str = "", school: dict | None = None) -> None:
    """One school item, one button: approve it in the school's app if it needs a
    parent's approval (see _approval_button); open the app for an item that came
    from it (Mashov: register a lateness or absence; its own notification is then
    cleared); else forward it (English summary + class, then the original)."""
    who = " · ".join(x for x in (label or r.get("group", ""), r.get("from", "")) if x)
    app = ((school or {}).get("apps") or {}).get(r.get("package", ""))
    button = (cards._approval_button([r.get("line"), r.get("text"), r.get("group"), r.get("from")], school)
              or ((f"📲 Open {app}", android.cmd_open_app(r["package"])) if app else None)   # e.g. register a lateness
              or cards._forward_button(forward_to, sch.forward_text(r, label, today)))
    if app and r.get("key"):                  # the card replaces the app's own notification
        chat_cards._clear({"key": r["key"], "package": r["package"], "title": ""})
    line = sch.headline(r)
    original = " ".join((r.get("text") or "").split())       # the title is the line: the body shows the message itself
    body = f"{who}\n{original[:220]}{'…' if len(original) > 220 else ''}" if original else f"{line}\n{dg.LTR}{who}"
    cards._card_with_reminders(sch.item_id(r), f"🏫 {sch.label(r['date'], today)}: {line}",
                         body, [button] if button else [], opens=_school_source(r),
                         day=date.fromisoformat(r["date"]), about=f"{line}\n{original}")



def _collect_and_clear(event, groups: list[str], messages: Path, dismiss: bool) -> None:
    """Save a watched group's message, then snooze its notification so it stops
    sitting in the shade (needs adb; if adb isn't up, it just stays)."""
    if not sch.group_of(event.get("title", ""), groups):
        return
    sch.collect(event.get("title", ""), event.get("body", ""), groups, messages)
    chat_cards._learn_jid(event.get("title", ""))           # before clearing: it reads the live notification
    if dismiss:
        chat_cards._clear(event)


def _school_groups(school: dict | None) -> list[str]:
    """Class groups: private.toml [school] groups, plus groups assigned the 'school' profile."""
    assigned = [g for g, a in grp.assignments().items() if a.get("profile") == "school"]
    return [*(school or {}).get("groups", []), *assigned]


def school_collect(event, school: dict | None = None, dismiss: bool = True, **_):
    """Save every message from the class groups for the next school digest, and clear it."""
    _collect_and_clear(event, _school_groups(school), sch.MESSAGES, dismiss)


def school_app_collect(event, school: dict | None = None, **_):
    """The school app ([school] apps = {package = "name"}, e.g. Mashov's absence
    and behaviour notes): save each notification for the school digest. The
    notification stays until the digest has seen it (see school_digest)."""
    name = ((school or {}).get("apps") or {}).get(event.get("package", ""))
    if name:
        sch.collect_app(event, name)


def _school_source(r: dict) -> tuple[str, str] | None:
    """Where a school item came from, for its tap: the school's app, else its class group's chat."""
    if r.get("package") and r.get("package") != "com.whatsapp":
        return ("the app", android.cmd_open_app(r["package"]))
    return _open_group_button(r) if r.get("group") else None


def _school_summary_card(school: dict | None, today=None) -> list[tuple[str, str]]:
    """The school notes of the last week not yet marked seen, oldest first. Tapping one opens its source."""
    rows = reversed(sch.notes(days=7))
    items = [(sch.item_id(r), _note_line(cards._class_label(school, r.get("group", "")), sch.headline(r)),
              {"open": src[1]} if (src := _school_source(r)) else {}) for r in rows]
    return summaries.post("school", "🏫 School summary", items + mail_review.summary_items("school"), nid="school-summary",
                          to=forward.PARTNER)


def _note_line(label: str, line: str) -> str:
    """"Noa · Grade 1: meal today", not "...: Noa: meal today"."""
    name = label.split(" · ")[0]
    if " · " in label and line.startswith(name + ":"):
        line = line[len(name) + 1:].strip()
    return f"{label}: {line}"


def school_digest(event, school: dict | None = None, **_):
    """If school messages came in, pick out what matters. Each action item gets
    a card when the owner needs to hear about it, as Claude judged: now, the
    evening before (something to prepare) or that morning (a timetable change),
    with reminder buttons to push it later. Notes refresh the
    🏫 School summary card. School-app notifications that brought no action are
    then cleared; one with an action stays, to tap through (sign, answer)."""
    try:
        new = sch.digest(kids=(school or {}).get("kids", ""))
    except claude.ClaudeError as e:
        log.warning("school digest failed (messages kept): %s", e)
        return cards.FAILED
    today = datetime.now().date()
    for r in sch.due():                         # each when the owner needs it: now, the evening before, that morning
        g = r.get("group", "")
        _school_card(r, today, cards._forward_target(school, g), cards._class_label(school, g), school)
    if any(r.get("kind") == "note" for r in new):
        _school_summary_card(school, today)
    for m in sch.to_clear():
        chat_cards._clear({"key": m["key"], "package": m.get("package", ""), "title": m.get("title", "")})



def group_collect(event, groups: dict | None = None, school: dict | None = None,
                  dismiss: bool = True, _state: dict | None = None, **_):
    """Every WhatsApp group message (not school groups: school_collect has those).
    A new group is classified once (assigned only when Claude is sure, else the
    owner is asked). Messages from watched groups are saved and snoozed out of
    the shade; 'active' groups and unclassified ones are left alone."""
    telegram = event.get("package") == cards.TELEGRAM
    if telegram and not event.get("title"):
        _clear_pin(event, dismiss, school)
        return
    if telegram:                                  # Telegram channels/groups: the title is the chat
        group, sender, text = sch.clean(event.get("title", "")), "", sch.clean(event.get("body", ""))
        if re.fullmatch(r"\d+ new messages?( from \d+ chats?)?|Telegram|joined Telegram!?", text or group):
            return
    else:
        group, sender, text = grp.parse(event.get("title", ""), event.get("body", ""), grp.known)
    if not group or sch.group_of(group, _school_groups(school)):
        return
    if grp.profile_of(group) in grp.LEFT_ALONE:      # a group the owner is in, or a person's chat
        return
    if grp.profile_of(group) in grp.NATIVE:
        _muted_card(event, group, sender, text, telegram, _state)
        return
    if grp.profile_of(group) in grp.TRIAGED:          # a job channel: secretary_collect queues it for triage
        if dismiss:
            chat_cards._clear(event)
        return
    keep = ((groups or {}).get("keep_unread") or {}).get(group)
    if keep and dismiss and grp.watched(group) and _left_unread(group, text, keep, event.get("key", "")):
        return
    grp.collect(group, sender, text, "telegram" if telegram else "whatsapp")
    if not telegram:
        chat_cards._learn_jid(event.get("title", ""))
    state = _state if _state is not None else {}
    pending = state.setdefault("pending", {})
    if grp.profile_of(group) is None and group not in pending:
        samples = [m["text"] for m in grp._read(grp.MESSAGES) if m["group"] == group][-5:]
        try:
            c = grp.classify(group, samples, (groups or {}).get("profiles", {}))
        except claude.ClaudeError as e:
            log.warning("couldn't classify group %s: %s", group, e)
            return
        if c["sure"]:
            grp.assign(group, c["profile"], by="auto")
            if c["profile"] == "school":           # from now on school_collect has it; hand over this message
                sch.collect(event.get("title", ""), event.get("body", ""), [group])
                return
        else:
            pending[group] = c["profile"]
            guess = f" Looks like '{c['profile']}' ({c['why']})." if c["profile"] else ""
            grp.ask(group, f"Which profile is group \"{group}\"?{guess}")
            _questions_card()
    if dismiss and grp.watched(group):
        chat_cards._clear(event)


def _left_unread(group: str, text: str, pattern: str, key: str) -> bool:
    """[groups] keep_unread: a chat where only some posts matter (the Home Front
    Command channel: only posts about where the family lives, owner 2026-11-23). A post matching the
    pattern is left as it is, unread, with its own notification. Marking the
    chat read would mark that post read too, so until the owner has read it
    (its notification is gone) the chat's other posts are left as well. True:
    leave this notification alone."""
    if re.search(pattern, text or "", re.I):
        grp.hold(group, key)
        log.info("left unread for you: %s", group)
        return True
    waiting = grp.held().get(group)
    if waiting:
        if any(n.get("key") == waiting for n in android.notifications()):
            log.info("%s: not marked read, a post for you is still unread there", group)
            return True
        grp.unhold(group)
    return False


PINNED = re.compile(r"^(.+?) pinned ")


def _clear_pin(event, dismiss: bool = True, school: dict | None = None) -> None:
    """Telegram's "<chat> pinned "…"" notice (no title; the pinned text is cut
    short and was posted before, so nothing is saved): marked read like the
    chat's other notifications when the chat is watched. Never snoozed (it's the
    chat's own notification); if it can't be marked read it stays, and the
    chat's next message replaces it."""
    import time
    m = PINNED.match(event.get("body") or "")
    key = event.get("key")
    if not (m and key and dismiss):
        return
    group = sch.clean(m.group(1))
    if not grp.watched(group) or grp.profile_of(group) in grp.NATIVE \
            or sch.group_of(group, _school_groups(school)) or group in grp.held():
        return                     # muted (left as it is), school (school_collect's) or a post left unread: not ours
    if not android.mark_read_pinned(cards.TELEGRAM, group, key):
        log.info("pinned notice in %s: left until its next message replaces it", group)
        return
    time.sleep(4)
    if any(n.get("key") == key for n in android.notifications()):
        log.info("pinned notice in %s: not marked read (Tasker's MARK_READ_TEXT profile set up?)", group)
    else:
        log.info("marked read (pinned notice): %s", group)


def _muted_card(event, group: str, sender: str, text: str, telegram: bool, _state: dict | None) -> None:
    """A muted group only notifies when the owner is replied to or mentioned:
    each such notification is a card of its own, and WhatsApp's notification is
    left exactly as it is. Count headers ("2 new messages")
    and a repeat of the same message are skipped."""
    if not text or re.fullmatch(r"\d+ new messages?( from \d+ chats?)?", text):
        return
    state = _state if _state is not None else {}
    seen = state.setdefault("muted_seen", [])
    mark = f"{group}|{text}"
    if mark in seen:
        return
    seen.append(mark)
    del seen[:-200]
    if not telegram:
        chat_cards._learn_jid(event.get("title", ""))
    label = sender.lstrip("⤷📣 ").strip() if sender.startswith(("⤷", "📣")) else ""
    who, _, said = text.partition(": ") if ": " in text[:40] else ("", "", text)
    title = f"{'⤷' if sender.startswith('⤷') else '💬'} {who + ' · ' if who else ''}{group}"[:60]
    body = f"{said}\n{dg.LTR}{label or (sender + ' in ' + group if sender else group)}"
    nid = "muted-" + hashlib.sha1(mark.encode()).hexdigest()[:10]
    cards._own_card(nid, title, body, [_open_group_button({"group": group, "telegram": telegram})])
    grp.log("card", group=group, line=text[:80], why="muted group")


def sweep_handled(event, school: dict | None = None, min_age: float = 60,
                  groups: dict | None = None, _state: dict | None = None, **_):
    """Leftover notifications from groups that are handled (watched or school):
    ones that came in before the group was assigned, or while it was being asked
    about. Save the message (repeats are dropped) and clear it like any other.
    Fresh ones (under `min_age` seconds) are left to group/school collect."""
    state = _state if _state is not None else {}
    tried = state.setdefault("tried", [])
    held = set(grp.held().values())
    now = datetime.now()
    for n in android.notifications():
        pkg, title, body = n.get("packageName"), n.get("title", ""), n.get("content", "")
        mark = f"{n.get('key')}|{body[:60]}"
        if pkg not in ("com.whatsapp", cards.TELEGRAM) or mark in tried or n.get("key") in held:
            continue                               # held: left unread for the owner (keep_unread)
        try:
            if (now - datetime.strptime(n.get("when", ""), "%Y-%m-%d %H:%M:%S")).total_seconds() < min_age:
                continue
        except ValueError:
            pass
        if pkg == cards.TELEGRAM:
            group, sender, text = sch.clean(title), "", sch.clean(body)
        else:
            group, sender, text = grp.parse(title, body, grp.known)
        if not group:
            continue
        if sch.group_of(group, _school_groups(school)):
            sch.collect(title, body, _school_groups(school))
        elif grp.watched(group) and grp.profile_of(group) not in grp.NATIVE:
            keep = ((groups or {}).get("keep_unread") or {}).get(group)
            if keep and _left_unread(group, text, keep, n.get("key", "")):
                continue
            grp.collect(group, sender, text, "telegram" if pkg == cards.TELEGRAM else "whatsapp")
        else:
            continue
        tried.append(mark)
        del tried[:-300]
        log.info("sweep: clearing a leftover notification from %s", group)
        chat_cards._clear({"key": n["key"], "package": pkg, "title": title})


def _distinct(texts: list[str]) -> list[str]:
    """What tells replies apart: the leading words they all share left out
    ("Shul A shacharit 9:00", "Shul A shacharit 8:00, then 9:00" -> "9:00",
    "8:00, then 9:00"), so their cut-off button labels don't look the same (2026-11-23)."""
    words = [t.split() for t in texts]
    n = 0
    while len(texts) > 1 and all(len(w) > n + 1 and w[n] == words[0][n] for w in words):
        n += 1
    return [" ".join(w[n:]) for w in words]


def _group_reply_button(group: str, text: str, shown: str | None = None,
                        expires: int | None = None) -> tuple[str, str]:
    """💬 <reply>: copy the reply and open the group (a group chat can't be
    prefilled), or WhatsApp's share sheet with it if the group's chat id isn't known.
    `shown`: the part of it the label shows (see _distinct)."""
    jid = android.jid_for(group)
    shown = shown or text
    label = f"📋 Copy “{shown if len(shown) <= 14 else shown[:13] + '…'}”"
    if jid:
        command = (f"{android.cmd_copy(text)}; {android.cmd_open_whatsapp_chat(jid)}; "
                   f"{android.BIN}/termux-toast 'Copied: paste and send'")
    else:
        command = android.cmd_whatsapp_reply(text, None)
    if expires is not None:
        expired = android.cmd_toast("This prayer timetable has expired")
        command = f'if [ "$(date +%s)" -lt {expires} ]; then {command}; else {expired}; fi'
    return label, command


def _questions_card() -> None:
    qs = grp.open_questions()
    if not qs:
        android.remove("questions")                # all answered: the card goes
        return
    prompt = grp.questions_prompt(qs[-5:])
    plural = "s" * (len(qs) != 1)
    try:
        provider = assistant.settings().provider
    except assistant.AssistantError:
        label, command = f"📋 Copy question{plural}", android.cmd_copy(prompt)
    else:
        if provider == "claude":
            label = f"📋 Copy question{plural}, open Claude"
            command = (f"{android.cmd_copy(prompt)}; {android.cmd_open_app('com.anthropic.claude')}; "
                       f"{android.BIN}/termux-toast 'Copied: paste into the chat and answer'")
        else:
            label = f"🤖 Ask {assistant.NAMES[provider]}"
            command = android.cmd_ask_claude(prompt, "=" + provider)
    cards._own_card("questions", f"❓ {len(qs)} question{plural} for you",
              "\n".join(f"{dg.LTR}• {q['question']}" for q in qs[-5:]), [(label, command)], priority="default")


def _open_group_button(r: dict) -> tuple[str, str]:
    """Open the group the item came from: its WhatsApp chat, or Telegram for a
    Telegram channel (it has no WhatsApp chat; the button used to open
    WhatsApp's home screen, 2026-11-16)."""
    jid = android.jid_for(r["group"])
    if r.get("telegram") and not jid:
        return ("💬 Open in Telegram", android.cmd_open_app(cards.TELEGRAM))
    if not jid:                                 # chat id not known yet: only WhatsApp itself; if they go into the
        return ("Open WhatsApp", android.cmd_open_whatsapp_chat(None)    # group soon after, it's read then
                + edits.look(r["group"], memory.group_key(r["group"]), True, looks=15))
    return (cards.OPEN_CHAT, android.cmd_open_whatsapp_chat(jid)   # once open, read once for the chat memory (owner)
            + edits.look(r["group"], memory.group_key(r["group"]), True))


def _texted_offers(senders) -> list[str]:
    """What senders like a kids' programme's marketing texted lately, so a
    group post of the same programme counts as heard before."""
    names = {s.lower() for s in senders or ()}
    if not names:
        return []
    out = []
    for r in secretary.recent(days=21):
        if re.sub("[\u2066-\u2069\u200e\u200f]", "", r.get("title", "")).strip().lower() in names and r.get("summary"):
            line = f"{r['at'][:10]} {r['summary']}"
            if line not in out:
                out.append(line)
    return out


def _tracked_card(t: dict, quiet: bool = False, busy: bool = False) -> None:
    """📌 What the owner tracks (tracking.py), as it's kept there: the latest on it, to forward to anyone, when it
    was last looked for, "🔄 Check" to look now, and "⏹ Stop". A tap opens where the latest came from and the card
    stays (owner, 2026-12-31). It looks in progress for as long as it's tracked (owner, 2027-01-01).
    `quiet`: no alert, for a card without news; `busy`: a check is running."""
    who = " · ".join(x for x in (t["group"], t.get("sender")) if x)
    if t.get("url"):
        who = re.sub(r"^https?://(www\.)?|/.*$", "", t["url"])
    looked = "Looking now, about a minute…" if busy else f"🕒 {t['checked']}" if t.get("checked") else ""
    body = "\n".join([t["line"]] + ([f"{dg.LTR}was: {t['was']}"] if t.get("was") else [])
                     + [f"{dg.LTR}{who}"] + [f"{dg.LTR}{looked}"] * bool(looked)
                     + [f"{dg.LTR}📌 Tracking until {tracking.until(t)}"])
    source = _tracked_source(t)
    cards._in_progress(t["nid"], "Checking" if busy else "Tracking", t["title"], body,
                    [("↪ Forward", android.cmd_whatsapp_reply(f"{t['line']}\n\n{t.get('text', '')}".strip(), None)),
                     ("🔄 Check", f"(nohup {tracking.cmd('check', t['nid'])} >/dev/null 2>&1 &)"),
                     ("⏹ Stop", tracking.cmd("stop", t["nid"]))],
                    # Android takes a tapped card away: put back, silently
                    on_tap=f"{source}; (nohup {tracking.cmd('show', t['nid'])} >/dev/null 2>&1 &)",
                    priority="low" if quiet else "high", alert_once=quiet, goes_on=not busy)


def _tracked_source(t: dict) -> str:
    """Opens where the latest on it came from."""
    return android.cmd_open_url(t["url"]) if t.get("url") else _open_group_button(t)[1]


def unfinished() -> None:
    """Every few seconds (engine.py): no card goes on looking in progress when nothing is. Work that ended without
    a word says so, a check that did is a tracked card again, and one whose two days are over says that. One that
    was swiped away stays away."""
    halfway = working.stopped()
    if not halfway and not tracking.over():
        return
    shade = android.notifications()
    if not shade:                                    # a failed read: again in a few seconds
        return
    up = {n.get("tag") for n in shade if n.get("packageName") == "com.termux.api"}
    for t in tracking.ended():
        halfway = [d for d in halfway if d["nid"] != t["nid"]]
        working.done(t["nid"])
        if t["nid"] in up:
            cards._own_card(t["nid"], f"📌 Tracking ended: {t['title']}", f"{t['line']}\n{dg.LTR}Its two days are over: "
                            "nothing new is looked for any more.", on_tap=_tracked_source(t), priority="low",
                            alert_once=True)
    for d in [d for d in halfway if d["nid"] in tracking.live()]:
        halfway.remove(d)
        working.done(d["nid"])
        t = tracking.note(d["nid"], f"{datetime.now():%H:%M} The check stopped before it finished")
        if t and d["nid"] in up:
            _tracked_card(t, quiet=True)
    cards._stopped(up, halfway)


def track(what: str, nid: str) -> bool:
    """A group card's "📌 Track", and what the card it becomes can do: check, show (again), stop."""
    if what == "stop":
        found = tracking.stop(nid)
        android.toast("Stopped tracking it" if found else "It wasn't tracked any more")
        return found
    if what == "start":
        t = tracking.start(nid)
        if not t:
            android.toast("Can't track this one: its message isn't kept any more")
            return False
        _tracked_card(t, quiet=True)
        android.toast(f"📌 Tracking: news of it comes as a card, until {tracking.until(t)}")
        return True
    t = tracking.live().get(nid)
    if not t:
        android.remove(nid)
        android.toast("It isn't tracked any more")
        return False
    if what == "show":
        _tracked_card(t, quiet=True)
        return True
    return _check_tracked(t)


def _check_tracked(t: dict) -> bool:
    """🔄 Check: the card says it's looking, then what came of it, with an alert only for news."""
    with tracking.checking(t["nid"]) as free:
        if not free:
            android.toast("Already checking")
            return False
        _tracked_card(t, quiet=True, busy=True)
        done = None
        try:
            done = tracking.check(t["nid"])
        finally:
            left = done[0] if done else tracking.live().get(t["nid"])
            if left:                                 # not when it was stopped meanwhile
                _tracked_card(left, quiet=not (done and done[1]))
    return bool(done)


def _tracked_looked() -> None:
    """The groups were just read with nothing new: a tracked card that's up says so now and then, silently. One
    that was swiped away stays away until there's news."""
    stale = tracking.stale()
    if not stale:
        return
    up = {n.get("tag") for n in android.notifications() if n.get("packageName") == "com.termux.api"}
    for nid in stale:
        t = tracking.note(nid, f"{datetime.now():%H:%M} Your groups: nothing new")
        if t and nid in up:
            _tracked_card(t, quiet=True)


def group_digest(event, groups: dict | None = None, secretary_cfg: dict | None = None,
                 calendars: dict | None = None, **_):
    """New messages from watched groups -> important ones get a card each,
    still-worth-knowing ones go on one 📰 summary card, unsure ones become
    questions. Nothing worth anything -> nothing shown."""
    try:
        decided = grp.digest((groups or {}).get("profiles", {}), kids=(groups or {}).get("kids", ""),
                             texted=_texted_offers((secretary_cfg or {}).get("summary_max")))
    except claude.ClaudeError as e:
        log.warning("group digest failed (messages kept): %s", e)
        return cards.FAILED
    memory.run_soon()                            # judge the group messages kept for context (memory.py)
    for r in decided:
        if r["do"] == "update":
            who = " · ".join(x for x in (r["group"], r["sender"]) if x)
            cards._own_card(r["nid"], f"🆕 {r['title']}", f"{r['line']}\n{dg.LTR}was: {r['was']}\n{dg.LTR}{who}",
                      [_open_group_button(r)], priority="default")
        t = tracking.live().get(r["nid"]) if r.get("tracked") else None
        if t:
            _tracked_card(t)
        elif r["do"] == "card":
            buttons = [("🔗 Open link", android.cmd_open_url(r["url"]))] if r["url"] else []
            target = next((t for p, t in ((groups or {}).get("forward") or {}).items()
                           if p in (grp.profile_of(r["group"]) or "").split(",")), None)
            forward = cards._forward_button(target, f"{r['line']}\n\n{r['text']}") if target else None
            if r.get("replies") and not r.get("telegram"):     # someone asked; the likely answers, ready to paste
                replies = r["replies"][:3 - len(buttons)]
                buttons += [_group_reply_button(r["group"], text, shown, expires=r.get("times_until"))
                            for text, shown in zip(replies, _distinct(replies))]
            elif forward:                          # forward or reply, not both: this profile forwards
                buttons.append(forward)
                if "news" in (grp.profile_of(r["group"]) or "").split(","):
                    buttons.append(_open_group_button(r))   # news keeps "Open" too, next to its "↪ To …" button
            else:
                buttons.append(_open_group_button(r))
            who = " · ".join(x for x in (r["group"], r["sender"]) if x)
            body = f"{r['line']}\n{dg.LTR}{who}"
            if r.get("times_from") and buttons:      # say where the ready answer comes from, so it can be checked
                body += "".join(f"\n{dg.LTR}↪ {t}" for t in r["replies"]) + f"\n{dg.LTR}🕒 From {r['times_from']}"
            ev = secretary._event(r.get("event")) if r.get("event") else None
            if ev:                                 # a date and time: add it from the card (checked first)
                try:
                    found = cal.where(datetime.fromisoformat(ev["start"]), ev["title"], calendars) if calendars else None
                except ValueError:
                    found = None
                if found:
                    body += f"\n{dg.LTR}📅 {cal.note(found)}"
                if not cal.there(found):
                    buttons.insert(0, cards._calendar_button({"event": ev, "text": r["text"]}))
            said, deadline = cards._times(r)
            if ev or r.get("todo") or said:        # something to do or attend: "⏰ Remind me" too, where there's room
                cards._card_with_reminders(r["nid"], f"📣 {r['title']}", body, buttons, "high", which=("evening", "morning"),
                                     opens=_open_group_button(r), deadline=deadline, said=said)
            else:
                # 📌 for news that may go on (not a question to answer), where there's room: one opener is the tap
                if not r.get("replies") and len(buttons) - any(cards._opens(*b) for b in buttons) < 3:
                    buttons.append(("📌 Track", tracking.cmd("start", r["nid"])))
                cards._own_card(r["nid"], f"📣 {r['title']}", body, buttons, opens=_open_group_button(r))
    _tracked_looked()
    if any(r["do"] == "summary" for r in decided):
        _groups_summary()
    if any(r["do"] == "ask" for r in decided):
        _questions_card()


def _family_group_summary(group: str, rows: list[dict], today: str) -> None:
    nid = "family-group-" + hashlib.sha1(group.encode()).hexdigest()[:12]
    jid = android.jid_for(group, exact=True)
    on_tap = android.cmd_open_whatsapp_chat(jid if jid and jid.endswith("@g.us") else None) \
        + edits.look(group, memory.group_key(group), True)
    lines = [(s["nid"], f"{s['at'][11:] if s['at'][:10] == today else s['at'][5:]} {s['line']}",
              {"full": s.get("text"), "summary": s["line"]}) for s in rows]
    summaries.post(nid, f"👨‍👩‍👧 {group} · Updates", lines, nid=nid, on_tap=on_tap)


def _groups_summary() -> None:
    today = datetime.now().strftime("%Y-%m-%d")
    items = grp.summary(hours=36)
    family_groups = {}
    for item in items:
        group = item.get("group", "")
        if "family" in (grp.profile_of(group) or "").split(","):
            family_groups.setdefault(group, []).append(item)
    for group, rows in family_groups.items():
        _family_group_summary(group, rows, today)
    other_groups = [s for s in items if s.get("group", "") not in family_groups]
    summaries.post("groups", "📰 Worth knowing",
                   [(s["nid"], f"{s['at'][11:] if s['at'][:10] == today else s['at'][5:]} {s['line']}"
                               f"{grp.source(s.get('group', ''))}",
                     {"to": forward.for_profiles(grp.profile_of(s.get("group", ""))), "open": _group_opener(s),
                      "full": s.get("text"), "summary": s["line"]})
                    for s in other_groups], nid="groups-summary")


def _group_opener(s: dict) -> str | None:
    """What tapping a group update opens: the link it gave, else the group's chat (when its id is known)."""
    if s.get("url"):
        return android.cmd_open_url(s["url"])
    jid = android.jid_for(s.get("group", ""), exact=True)
    return android.cmd_open_whatsapp_chat(jid) if jid and jid.endswith("@g.us") else None


def news_roundup(event=None, **_):
    """News held for the round-up (groups "daily" lines) goes on the 📰 card:
    with each morning summary, and at 18:00."""
    grp.release()
    _groups_summary()
