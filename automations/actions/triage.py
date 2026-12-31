"""The secretary: collecting messages, triaging them with Claude and the cards
that come out of it (jobs, email lists, big payments, bookings, matters).
"""

from __future__ import annotations

import logging
import re
import time
from datetime import date, datetime

from .. import paths
from .. import android
from .. import built
from .. import claude
from .. import jobmail
from .. import digest as dg
from .. import groups as grp
from .. import school as sch
from .. import secretary
from .. import memory
from .. import forward
from ..redact import redact
from .. import sessions as sess
from .. import summaries
from .. import mail_review
from .. import reminders
from .. import said as say
from .. import urgent as urg
from .. import calendars as cal
from .. import parcels
from .. import email_list as elist
from .. import meta_templates
from . import cards, chat_cards, group_cards, plans

log = logging.getLogger("automations")


# Nothing but a greeting (Hebrew), punctuation and emoji allowed: "שבת שלום!", "שבוע טוב (:".
GREETING = re.compile(r'^(?:[\W_]*(?:שבת שלום|שבוע טוב|בוקר טוב|לילה טוב|ערב טוב|חג שמח|חג כשר ושמח|פסח כשר ושמח'
                      r'|שנה טובה(?: ומתוקה)?|גמר חתימה טובה|צום קל|מועדים לשמחה|חנוכה שמח|פורים שמח'
                      r'|(?:בוקר )?ל["״]ג בעומר שמח))+[\W_]*$')


def _greeting_only(event, senders) -> bool:
    """An SMS from one of `senders` (private.toml [secretary] greetings_only) that
    is only a greeting (a weekly "have a good weekend", say): marked read with the
    app's button, no card. Anything more, even "sorry I forgot to write", goes
    to the secretary as usual."""
    names = {sch.clean(x).lower() for x in senders or ()}
    if event.get("package") not in cards.SMS_APPS or sch.clean(event.get("title", "")).lower() not in names:
        return False
    return bool(GREETING.match(sch.clean(event.get("body", ""))))


def secretary_collect(event, noise: dict | None = None, school: dict | None = None,
                      email_lists: dict | None = None, secretary_cfg: dict | None = None,
                      clear: dict | None = None, _state: dict | None = None, **_):
    """Queue every (non-noise) notification for the secretary's next triage.
    Messages from school groups and other watched groups are left to their
    digests, and a mailing list's emails (switched on in private.toml
    [email_lists]) to its daily line. Known noise ([clear]) is cleared silently
    by clear_noise: no triage, no line."""
    if clear and dg.is_noise({"packageName": event.get("package", ""), "title": event.get("title", ""),
                              "content": event.get("body", "")}, clear):
        return
    if _greeting_only(event, (secretary_cfg or {}).get("greetings_only")):
        log.info("greeting from %s: marked read", sch.clean(event.get("title", "")))
        chat_cards._clear(event)                            # marked read, or left in the shade; never snoozed
        return
    if meta_templates.category_change(event):   # Meta put a template in Marketing: its own appeal card
        template_appeal_card(event, (secretary_cfg or {}).get("template_reasons"),
                             (secretary_cfg or {}).get("template_appeal"))
        return
    key = elist.list_of(event, {k: v for k, v in (email_lists or {}).items() if v.get("on")})
    if key:
        elist.note(key)
        return
    if event.get("package") in cards.SMS_APPS and parcels.parse(event.get("title", ""), event.get("body", "")):
        return                                   # parcel_watch has it
    if sch.group_of(event.get("title", ""), (school or {}).get("groups", [])):
        return
    if event.get("package") in (school or {}).get("apps", {}):
        return                                   # the school app: school_app_collect has it
    if event.get("package") == cards.TELEGRAM and grp.watched(sch.clean(event.get("title", ""))) \
            and grp.profile_of(sch.clean(event.get("title", ""))) not in grp.TRIAGED:
        return
    if event.get("package") == "com.whatsapp":
        group, _sender, _text = grp.parse(event.get("title", ""), event.get("body", ""), grp.known)
        if group and ((grp.watched(group) and grp.profile_of(group) not in grp.TRIAGED)
                      or sch.group_of(group, group_cards._school_groups(school))):
            return
    if secretary.collect(event, noise, _state) and event.get("package") == "com.whatsapp":
        chat_cards._learn_jid(event.get("title", ""))       # while it's live: a reply card can then open this chat
    if event.get("package") in _line_apps(secretary_cfg):   # Blind: saved, so its own notification goes at once
        android.dismiss(event["package"], event.get("title", ""), event.get("key", ""))


def _line_apps(cfg: dict | None) -> set[str]:
    """The judged apps also named in summary_max (Blind): their own notifications always go, as soon as they're
    saved, and their posts share one line on 🗂 (owner, 2026-12-31)."""
    names = {sch.clean(x).lower() for x in (cfg or {}).get("summary_max", [])}
    return {p for p in (cfg or {}).get("judge", {}) if sch.clean(dg.app_name(p)).lower() in names}


def template_appeal_card(event, reasons: dict | None = None, where: dict | None = None) -> None:
    """⚖ Appeal copies the reason and opens Business Support Home; the owner files it there
    (Meta's API can't). ✋ Not this one just takes the card down. `where` (private.toml
    [secretary.template_appeal]): `url`, the business's own Category Updates page (from Meta's
    email), and `browser`, the app to open it in (Meta's own app refuses it: "on a computer")."""
    where = where or {}
    c = meta_templates.card(event, reasons)
    log.info("template category: %s", c["title"])
    url = where.get("url") or meta_templates.SUPPORT_HOME
    cards._own_card(c["id"], c["title"], c["text"],
              [("✋ Not this one", "true"),
               ("⚖ Appeal", f"{android.cmd_copy(c['reason'])}; {android.cmd_open_in(url, where.get('browser', ''))}")],
              on_tap=android.cmd_open_in(url, where.get("browser", "")))      # the tap: the page, nothing copied


def urgent_watch(event, urgent: dict | None = None, **_):
    """A clearly urgent message from someone close (private.toml [urgent]): their chat
    opens at once and a loud 🚨 card comes; maybe urgent, the same silently.
    From anyone else the owner knows: only certainly urgent, and silently
    (see urgent.py)."""
    people = (urgent or {}).get("people", {})
    if not urg.check(event, people, book=lambda: {c: cards._number(c) for c in people}):
        urg.check_others(event, people, book=_contact_book)


def _contact_book() -> dict[str, str]:
    """All saved contacts, name -> number (cached for an hour, as _number)."""
    cards._number("-")                      # refreshes the cache when it's old
    return cards._CONTACTS["book"]


RULES_FILE = paths.RULES


GLANCE_STAYS = ("com.google.android.calendar", "com.sec.android.app.clockpackage")   # their timing is the point
ONE_TIME_CODE = re.compile(r"\b(code|OTP|passcode)\b|קוד|סיסמ", re.I)
COUNT_HEADER = re.compile(r"^\s*\d+ new messages?\s*$")


def _glanced(r: dict, kind: str = "dismiss") -> bool:
    """A "dismiss" (glance and clear) item that moves to the 🗂 card, its own
    notification swiped away (e.g. a payment receipt). Not: chats (WhatsApp/Telegram), calendar reminders
    and alarms, one-time codes (needed within minutes), Gmail's count header."""
    text = f"{r.get('title', '')} {r.get('text', '')}"
    return (r.get("kind") == kind and not r.get("judged")
            and r.get("package") not in (*android.NEVER_SNOOZE, *GLANCE_STAYS)
            and not ONE_TIME_CODE.search(text) and not COUNT_HEADER.match(r.get("text") or ""))


UNSEEN_DAYS = 3          # 🗂: how long a line not yet seen waits
CARD_MAX = 60            # 🗂: lines kept at most


def _on_summary(r: dict) -> bool:
    """Whether a record kept for the 🗂 card is shown on it."""
    return r.get("keep") == "summary" or r.get("kind") in ("later", "automate", "list") or _glanced(r)



def secretary_triage(event, model: str = "sonnet", hold_hours: float = 12,
                     secretary_cfg: dict | None = None, school: dict | None = None,
                     calendars: dict | None = None, email_lists: dict | None = None,
                     groups: dict | None = None, sessions_cfg: dict | None = None,
                     _state: dict | None = None, **_):
    """If notifications are queued, have Claude suggest how to help with each.
    act_now / reply / schedule items get a card each with buttons (open the app,
    open the chat with a reply typed in, add to calendar); the rest are listed
    on one quiet 🗂 card."""
    from ..rules import config
    names = [r["name"] for r in config(RULES_FILE).get("rule", [])
             if r.get("enabled", True) and not r["name"].startswith("secretary")]
    state = _state if _state is not None else {}
    seen = summaries.seen("secretary")
    now = datetime.now().timestamp()
    earlier: dict[str, list[str]] = {}          # a chat's 🗂 lines not hidden yet: its next summary takes them in
    queued = bool(secretary._read(secretary.QUEUE))
    try:                                        # and a chat card still up: its summary so far (owner, 2026-12-14)
        up = {n.get("tag") for n in android.notifications() if n.get("packageName") == "com.termux.api"} \
            if queued and state.get("chats") else set()
    except android.AndroidError:
        up = set()
    for chat, entry in state.get("chats", {}).items():
        if chat in up and entry.get("gist"):
            earlier[chat] = [entry["gist"]]
    for x in reversed(state.get("card", [])):   # oldest first
        chat = chat_cards._chat_nid(x)
        if chat and _on_summary(x) and x.get("ts", 0) >= now - hold_hours * 3600 \
                and secretary.item_id(x) not in seen:
            earlier.setdefault(chat, []).append(x.get("summary", ""))
    soon = plans._sessions_soon(calendars or {}, sessions_cfg) if queued else []
    try:
        records = secretary.triage(names, model, (secretary_cfg or {}).get("decided", []),
                                   (secretary_cfg or {}).get("judge", {}), chat_of=chat_cards._chat_nid, earlier=earlier,
                                   jobs=(secretary_cfg or {}).get("jobs"), extra=sess.soon_text(soon),
                                   lined=_line_apps(secretary_cfg))
    except claude.ClaudeError as e:
        log.warning("secretary triage failed (queue kept): %s", e)
        return cards.FAILED
    memory.run_soon()                            # judge the chat messages kept for context (memory.py)
    if state.get("stripped") != date.today().isoformat():     # once a day: old messages' words go
        state["stripped"] = date.today().isoformat()
        try:
            n = secretary.strip_old_text() + secretary.strip_old_judged() + grp.strip_old_text()
            if n:
                log.info("secretary: removed the words of %d messages older than %d days", n, secretary.TEXT_DAYS)
        except OSError as e:
            log.warning("secretary: couldn't remove old messages' words (%s)", e)
    _booked_check(state, calendars or {})
    listed = _email_lists(email_lists or {}, groups or {}, secretary_cfg or {}, state)
    if not records and not listed:
        return
    _cap_to_summary(records, (secretary_cfg or {}).get("summary_max", []))
    posts = _judged_posts(records, state)
    _apps_to_open(records, (secretary_cfg or {}).get("apps"))
    plans._session_news(records, soon)
    records = _jobs(records, state)
    _mark_jobs_read(state)
    _big_transactions(records)
    _check_calendars(records, calendars or {})
    _hold_booked(records, state)
    capped = {sch.clean(x).lower() for x in (secretary_cfg or {}).get("summary_max", [])}
    for r in records:
        # A capped sender's chat (a neighbourhood channel): marked read with
        # the app's own button, whatever it was. If it can't be, it stays in the shade.
        if r.get("key") and r.get("package") in chat_cards.CHAT_APPS \
                and (r.get("lined") or sch.clean(r.get("title", "")).lower() in capped):
            r["marked"] = True
            chat_cards._clear({"key": r["key"], "package": r["package"], "title": r.get("title", "")})
    live = {n.get("tag") for n in android.notifications() if n.get("packageName") == "com.termux.api"}
    chats = {k: v for k, v in state.get("chats", {}).items() if k in live}   # a card swiped or tapped: start afresh
    # A chat with a card (one already up, or one this batch makes) takes all
    # its messages, whatever their kind: never a card and a 🗂 line both.
    carded = (set(chats) | {chat_cards._chat_nid(r) for r in records if (r["kind"] in secretary.OWN_CARD or chat_cards._from_contact(r, capped))
                            and not r.get("judged") and not r.get("held") and not r.get("lined")}) - {None}
    for r in records:     # "ignore" (spam, promos): swiped too, no line; "later": on 🗂, so swiped
        if r.get("marked"):
            continue
        if any(_glanced(r, k) for k in ("dismiss", "ignore", "later")) and r.get("key") \
                and r.get("package") not in (cards.GMAIL, *cards.SMS_APPS) \
                and chat_cards._chat_nid(r) not in carded:  # Gmail's are left as they are; a text: _texts_read
            android.dismiss(r.get("package", ""), r.get("title", ""), r["key"])
    book: dict = {}
    folded = set()
    matters: dict[str, list[dict]] = {}
    moved = [x for x in reversed(state.get("card", []))       # oldest first
             if chat_cards._chat_nid(x) in carded - set(chats) and secretary.item_id(x) not in seen]
    if moved:                                   # its earlier 🗂 lines move onto the new card
        state["card"] = [x for x in state["card"] if not any(x is m for m in moved)]
        for x in moved:
            chat_cards.chat_card(x, book, chats, school)
    for r in records:
        nid = chat_cards._chat_nid(r)
        if r.get("judged") or r.get("held") or not (r["kind"] in secretary.OWN_CARD or (nid in carded and r["kind"] != "ignore")):
            continue
        if nid:                                # one card per chat, its messages listed
            chat_cards.chat_card(r, book, chats, school)
            folded.add(id(r))
        elif r.get("package") in CALENDAR_APPS and r["kind"] in ("act_now", "reply"):
            matters.setdefault(_event_matter(r), []).append(r)   # one card per event, whatever the model named it
        elif r.get("matter") and r["kind"] in ("act_now", "reply") and r.get("package") != cards.GMAIL:
            matters.setdefault(r["matter"], []).append(r)
        elif r.get("package") == cards.GMAIL and not _email_extra(r, school):
            continue                           # an email stays an email: Gmail's own notification is its card
        else:
            secretary_card(r, book, school)
            if r.get("package") == cards.GMAIL:
                _seen_on_card(r, state, secretary_cfg or {})
    _mark_read(state, "mail_to_mark", "email")
    for entry in chats.values():
        entry.pop("ask", None)                 # this run's question only
    state["chats"] = chats
    state["matters"] = {m: v for m, v in state.get("matters", {}).items() if _matter_nid(m) in live}
    for matter, rs in matters.items():
        matter_card(matter, rs, state["matters"], book, school)
    _texts_read([r for r in records if not r.get("marked")], chats, capped, secretary_cfg or {})

    # Everything else: one informational card, newest first, kept for `hold_hours`.
    rest = [{**r, "ts": now} for r in records if id(r) not in folded and r.get("package") != cards.GMAIL
            and not r.get("judged") and r["kind"] not in secretary.OWN_CARD]       # judged: in state["card"] already
    # One line per chat: its newest line sums up the chat's lines before it (see triage), which go.
    last = {}
    for r in rest:                              # oldest first
        if chat_cards._chat_nid(r) and _on_summary(r):
            last[chat_cards._chat_nid(r)] = id(r)
    rest = [r for r in rest if not (chat_cards._chat_nid(r) in last and _on_summary(r) and id(r) != last[chat_cards._chat_nid(r)])]
    old = [x for x in state.get("card", []) if not (chat_cards._chat_nid(x) in last and _on_summary(x)
                                                     and secretary.item_id(x) not in seen)]
    # A line not yet seen stays up to UNSEEN_DAYS, not hold_hours (owner, 2026-12-16: 32 lines in a week went
    # unseen when the card was swiped and they aged out); a seen one goes after hold_hours as before.
    kept = rest + [r for r in old if r.get("package") != cards.GMAIL       # lines from before email left 🗂 (2026-11-17)
                   and (r.get("ts", 0) >= now - hold_hours * 3600
                        or secretary.item_id(r) not in seen and r.get("ts", 0) >= now - UNSEEN_DAYS * 86400)]
    state["card"] = kept[:CARD_MAX]
    if not rest and not posts and not listed and not moved:
        return
    shown = [r for r in reversed(kept) if _on_summary(r)]                        # oldest first
    summaries.post("secretary", "🗂 Secretary", _summary_items(shown, _line_apps(secretary_cfg)), nid="secretary")


def _judged_posts(records: list[dict], state: dict) -> bool:
    """Judged apps' posts (Blind): "summary" is a line on 🗂, "top" a card of its own (one a day at most, the
    next is a line), and the app's own notification goes, except for a "card", which is that notification left as
    it is. The lines are saved before anything is cleared: if something later fails, the next 🗂 still has them.
    Returns whether there are new lines.

    Swiped, not snoozed (2026-12-31): a snooze needs adb, and ends after a week with the notification back in the
    shade. One still there a few seconds later (Tasker didn't) is snoozed as before."""
    judged = [r for r in records if r.get("judged")]
    today = date.today().isoformat()
    for r in judged:
        if r["keep"] != "top":
            continue
        if state.get("top_post") == today:
            r["keep"] = "summary"
            continue
        try:
            _post_card(r)
            state["top_post"] = today
        except android.AndroidError as e:
            log.warning("couldn't put up a %s card (%s): a line instead", r.get("app", ""), e)
            r["keep"] = "summary"
    now = datetime.now().timestamp()
    lines = [{**r, "ts": now} for r in reversed(judged) if r["keep"] == "summary"]       # state["card"]: newest first
    state["card"] = lines + state.get("card", [])

    def up() -> set:
        return {n.get("key") for n in android.notifications()}
    clear = [r for r in judged if r["keep"] != "card" and r.get("key")]
    left = up() if clear else set()
    if any(r["key"] in left for r in clear):
        for r in clear:
            if r["key"] in left:
                android.dismiss(r["package"], r.get("title", ""), r["key"])
        time.sleep(4)
        left = up()
    for r in judged:
        done = r["keep"] == "card" or bool(r.get("key")) and (r["key"] not in left or android.snooze(r["key"]))
        secretary.log_judged(r, done)
        if not done and r.get("key"):
            chat_cards.retry_later(r["key"])
    return bool(lines)


def _post_card(r: dict) -> None:
    """A "top" post's card. Its own notification is gone, so the card holds its words too."""
    words = (r.get("full") or r.get("text") or "").strip()
    text = "\n".join(x for x in (r.get("suggestion"), f"{dg.LTR}{r['app']} · {r['title']}", words[:600]) if x)
    src = chat_cards._source_opener(r)
    cards._card_with_reminders(secretary.item_id(r), f"📰 {secretary.bare_summary(r)}", text, [], "default",
                               which=cards.SNOOZE, about="", opens=("its source", src) if src else None)


POSTS_A_PAGE = 8         # 🗂: an app's posts on one page (about what an opened card shows)


def _summary_items(shown: list[dict], together: set[str]) -> list[tuple]:
    """The 🗂 updates for summaries.post, oldest first: one page each, but the posts of a judged app in
    `together` share a page, a bullet each, after the rest (owner, 2026-12-31: "we can also combine various Blind
    notifications"). A page seen is all its posts seen (ids); one post alone keeps its whole text."""
    import hashlib

    def one(r: dict) -> tuple:
        return (secretary.item_id(r), secretary.card_lines([r])[0],
                {"to": _forward_to(r), "open": chat_cards._source_opener(r), "summary": r.get("summary"),
                 "full": r.get("full") or r.get("text"), "original": r.get("text") if r.get("full") else None})
    items, posts = [], {}
    seen = summaries.seen("secretary")
    for r in shown:
        if not (r.get("judged") and r.get("package") in together):
            items.append(one(r))
        elif secretary.item_id(r) not in seen:
            posts.setdefault(r["package"], {})[secretary.item_id(r)] = r
    for mine in posts.values():
        ids = list(mine)
        for page in (ids[k:k + POSTS_A_PAGE] for k in range(0, len(ids), POSTS_A_PAGE)):
            if len(page) == 1:
                items.append(one(mine[page[0]]))
                continue
            last = mine[page[-1]]
            line = "\n".join([secretary.line({**last, "summary": f"{len(page)} posts"}),
                              *(f"• {secretary.bare_summary(mine[i])}" for i in page)])
            items.append(("sec-" + hashlib.sha1("|".join(page).encode()).hexdigest()[:10], line,
                          {"open": android.cmd_open_app(last["package"]), "ids": page}))
    return items


def _texts_read(records: list[dict], chats: dict, capped: set[str], cfg: dict) -> None:
    """Text messages (SMS) dealt with are marked read in the Messages app, with their notification's own
    "Mark as read" (owner, 2026-12-31: they were only swiped away, so they stayed unread there).

    On 🗂, or of no value: marked read; if that doesn't work, swiped as before. On a card of its own: marked read
    like an email (_seen_on_card), but not while anything on that card needs the owner (act now, an answer), not
    with the words an email stays unread for, and not from a contact: a person's text stays unread until the owner
    opens it, like their WhatsApp. One-time codes and bookings still being checked are left alone."""
    texts: dict[str, list[dict]] = {}
    for r in records:
        if r.get("package") in cards.SMS_APPS and r.get("key"):
            texts.setdefault(r["key"], []).append(r)        # one notification per conversation
    if not texts:
        return
    live = {n.get("key"): n for n in android.notifications()}
    for key, rs in texts.items():
        r, entry = rs[-1], chats.get(chat_cards._chat_nid(rs[-1]))
        if key not in live or not _same_text(live[key], r):          # read already, or a newer text: its turn comes
            continue
        if any(x.get("judged") or x.get("held") or _has_code(x) for x in rs):
            continue
        if entry and (cfg.get("read_after_card", True) is False or entry.get("needs")
                      or any(chat_cards._from_contact(x, capped) for x in rs)
                      or any(KEEP_UNREAD.search(f"{x.get('summary', '')}\n{x.get('text', '')}") for x in rs)):
            continue
        if not entry and any(x["kind"] in secretary.OWN_CARD for x in rs):      # its card isn't a chat's: left as it is
            continue
        name = android.chat_filter(r.get("title", "")).lower()
        others = {android.chat_filter(n.get("title", "")).lower() for k, n in live.items()
                  if k != key and n.get("packageName") == r["package"]} - {name}
        if any(name in o for o in others):
            log.info("text not marked read: another conversation's name holds this one's, Tasker would press both")
            continue
        if not chat_cards._clear({"key": key, "package": r["package"], "title": r.get("title", "")}) \
                and not entry and any(_glanced(r, k) for k in ("dismiss", "ignore", "later")):
            android.dismiss(r["package"], r.get("title", ""), key)


def _has_code(r: dict) -> bool:
    """A text with a one-time code: redact.py found one, or it speaks of a code and has such a number. The word
    alone isn't enough (a shop's coupon, Hebrew "points")."""
    text = f"{r.get('title', '')} {r.get('text', '')}"
    return "[code]" in text or bool(ONE_TIME_CODE.search(text) and re.search(r"\b\d{4,8}\b", text))


def _same_text(n: dict, r: dict) -> bool:
    """Whether the live notification still shows the text that was triaged (a conversation's is updated in place)."""
    def plain(s: str) -> str:
        return re.sub(r"[\W_]+", "", redact(s or ""))
    return plain(n.get("content", ""))[:60] in plain(r.get("text", ""))


def _forward_to(r: dict) -> str:
    """Who a 🗂 update's "↪ To …" goes to: the partner when it concerns the household (the assistant's
    judgement, or a WhatsApp group the household shares), else the owner. Never the partner's own message."""
    partner = forward.target(forward.PARTNER)
    title = (r.get("title") or "").strip()
    if partner and (title == partner or title.startswith(partner + ":")):
        return forward.ME
    if r.get("household"):
        return forward.PARTNER
    if r.get("package") == "com.whatsapp":
        return forward.for_profiles(grp.profile_of(title))
    return forward.ME


def _apps_to_open(records: list[dict], apps: dict | None) -> None:
    """A suggestion to do it in another app (a text from Healthfund saying the results
    are in its app; owner, 2026-12-13): that app's package, as "open_package",
    for the tap and the card's button. Only an app that's installed or listed."""
    installed = None
    for r in records:
        if not r.get("app_named"):
            continue
        if installed is None:
            installed = android.installed_packages()
        pkg = secretary.app_package(r["app_named"], apps, installed)
        if pkg and pkg != r.get("package") and (pkg in installed or pkg in (apps or {}).values()):
            r["open_package"] = pkg



JOB_DAYS = 3          # a job opening stays on 💼 this long (unless hidden with ✓)


def _jobs(records: list[dict], state: dict) -> list[dict]:
    """Job openings (a "job" tier from triage; see [secretary.jobs]) leave the
    usual flow. focus: a 🟢 card of its own; maybe: a line on the 💼 Jobs card;
    unlikely (clearly not for the owner): cleared, its email marked read
    (_mark_jobs_read). The same company and role again within JOB_DAYS
    (LinkedIn's email and its app both say it), or an alert naming no role
    from a company already there, adds nothing. Their LinkedIn notifications
    are swiped; Gmail's stay, except an unlikely one's once it's read. Returns the rest."""
    import hashlib
    now = datetime.now().timestamp()
    jobs = [j for j in state.get("jobs", []) if j.get("ts", 0) >= now - JOB_DAYS * 86400]
    rest, changed = [], False
    for r in records:
        if not r.get("job") or r.get("judged") or r["kind"] in secretary.OWN_CARD:
            rest.append(r)
            continue
        company, role = r["company"], r.get("role", "")
        same = [j for j in jobs if j["company"].lower() == company.lower()
                and (not role or j.get("role", "").lower() == role.lower())]
        if not same:
            jid = "job-" + hashlib.sha1(f"{company}|{role}".lower().encode()).hexdigest()[:10]
            job = {"id": jid, "tier": r["job"], "company": company, "role": role, "why": r.get("why", ""),
                   "app": r.get("app", ""), "package": r.get("package", ""), "sender": r.get("title", ""),
                   "url": r.get("url", ""), "ts": now}
            jobs.append(job)
            if r["job"] == "focus":
                text = "\n".join(x for x in (r.get("why", ""), f"{dg.LTR}{r.get('app', '')} · {r.get('title', '')}") if x)
                where = "LinkedIn" if job_opener_is_linkedin(job) else (r.get("app") or "app")
                cards._card_with_reminders(jid, f"🟢 {company}: {role or 'new openings'}", text,
                                     [(f"Open in {where}", job_opener(job))],
                                     "default", which=cards.SNOOZE, about="", on_tap=job_opener(job))
            changed = True
        if r.get("key") and r.get("package") not in (cards.GMAIL, *chat_cards.CHAT_APPS):   # a job channel's: marked read already
            android.dismiss(r.get("package", ""), r.get("title", ""), r["key"])
        elif r["job"] == "unlikely" and r.get("key") and _one_job_email(r):
            state.setdefault("jobs_to_mark", []).append(
                {"sender": r.get("title", ""), "start": (r.get("text") or "").split("\n")[0][:120], "key": r["key"]})
    if len(jobs) != len(state.get("jobs", [])) or changed:
        state["jobs"] = jobs
        _jobs_card(jobs)
    return rest


def _one_job_email(r: dict) -> bool:
    """An email about one job, not the owner's own snoozed one: marking it read loses nothing
    ("Via Front-End Engineer and 7 other jobs…" holds jobs triage never saw)."""
    return not r.get("title", "").startswith("Snoozed:") and not re.search(r"\bother jobs?\b", r.get("text", ""), re.I)


LINKEDIN = "com.linkedin.android"


def job_opener_is_linkedin(j: dict) -> bool:
    return j.get("package") in ("", LINKEDIN) and not j.get("url") or "linkedin.com" in (j.get("url") or "")


def job_opener(j: dict) -> str:
    """What tapping a job opens (owner, 2026-12-15: it should take me to that posting): the posting's
    own link when the notification had one; for a LinkedIn alert (or one with no source), LinkedIn's
    job search for the company and role, in the LinkedIn app; for an email, that email in Gmail;
    else the app it came from."""
    from urllib.parse import quote
    if j.get("url"):
        pkg = LINKEDIN if "linkedin.com" in j["url"] else ""
        return android.cmd_open_in(j["url"], pkg)
    if j.get("package") == cards.GMAIL:
        url = chat_cards.gmail_search_url(j.get("sender", ""), words=" ".join(
            x for x in (j.get("company", ""), j.get("role", "")) if x))
        if url:
            return android.cmd_open_url(url)
    if j.get("package") and j["package"] != LINKEDIN:
        return android.cmd_open_app(j["package"])
    keywords = " ".join(x for x in (j.get("company", ""), j.get("role", "")) if x)
    return android.cmd_open_in("https://www.linkedin.com/jobs/search/?keywords=" + quote(keywords), LINKEDIN)


def _jobs_card(jobs: list[dict]) -> list[tuple[str, str]]:
    """The 💼 Jobs card: one page per opening, and tapping a page opens that opening (job_opener)."""
    def line(j: dict) -> str:
        what = f"{j['company']} · {j['role']}" if j.get("role") else f"{j['company']}: new openings"
        return what + (f": {j['why']}" if j.get("why") else "")
    items = [(j["id"], line(j), {"open": job_opener(j)}) for j in jobs if j["tier"] == "maybe"]
    return summaries.post("jobs", "💼 Jobs", items + mail_review.summary_items("jobs"), nid="jobs")


def _mark_jobs_read(state: dict) -> None:
    """Mark the unlikely job emails read in Gmail, then take their notifications
    away. One that isn't found or fails is tried at the next two triages, then left."""
    _mark_read(state, "jobs_to_mark", "job")


# An email the secretary showed a card for is marked read and Gmail's own notification goes, so only
# the secretary's card is left (owner, 2026-12-15: "mark it as read, but maybe not for high-priority
# emails"). Not for act_now (high priority), and not with [secretary] read_after_card = false.
KEEP_UNREAD = re.compile(r"\b(?:urgent|security|verification|password|overdue|declined|failed|suspended|locked|"
                         r"action required)\b|דחוף|אבטחה|קוד אימות|נדרש אישור", re.I)


def _seen_on_card(r: dict, state: dict, cfg: dict) -> None:
    """Queue an email whose card is up to be marked read (by _mark_read, at the end of this triage)."""
    if cfg.get("read_after_card", True) is False or not r.get("key") or r.get("kind") == "act_now":
        return
    if r.get("title", "").startswith("Snoozed:") or KEEP_UNREAD.search(f"{r.get('summary', '')}\n{r.get('text', '')}"):
        return
    state.setdefault("mail_to_mark", []).append(
        {"sender": r.get("title", ""), "start": (r.get("text") or "").split("\n")[0][:120], "key": r["key"]})


def _mark_read(state: dict, queue: str, what: str) -> None:
    """Mark the emails in state[queue] read in Gmail, then take their notifications away. One that isn't
    found or fails is tried at the next two triages, then left."""
    todo = state.get(queue, [])
    if not todo:
        return
    try:
        done = set(jobmail.mark_read(todo, what=what))
    except claude.ClaudeError as e:
        log.warning("%s emails: couldn't mark %d read (tried again later): %s", what, len(todo), e)
        done = set()
    for i in sorted(done):
        android.dismiss(cards.GMAIL, todo[i]["sender"], todo[i]["key"])
    left = []
    for i, a in enumerate(todo):
        if i not in done and a.get("tries", 0) < 2:
            left.append({**a, "tries": a.get("tries", 0) + 1})
    state[queue] = left
    log.info("%s emails: %d marked read, %d left", what, len(done), len(left))


def _email_lists(lists: dict, groups: dict, secretary_cfg: dict, state: dict) -> bool:
    """Mailing lists with new emails (see email_list.py): their posts join the
    day's line on 🗂 (True if it changed), those for the owner get a card, and
    then the emails are marked read in Gmail. A failed read is tried again
    after 15 minutes; a failed mark-read every 30 minutes."""
    changed = False
    for key in elist.pending():
        cfg = lists.get(key)
        if not cfg or not cfg.get("on"):
            elist.finish(key, [])
            continue
        label = cfg.get("label") or key
        try:
            posts = elist.read(key, cfg, cfg.get("owner", ""), kids=groups.get("kids", ""),
                               texted=group_cards._texted_offers(secretary_cfg.get("summary_max")))
        except claude.ClaudeError as e:
            log.warning("email list %s: couldn't read it (tried again in %d min): %s", key,
                        elist.RETRY.seconds // 60, e)
            elist.failed(key)
            continue
        for p in posts:
            if p["card"]:
                cards._card_with_reminders(elist.card_id(p), f"📣 {p['title'] or p['short']}",
                                     f"{p['line']}\n{dg.LTR}📧 {label}", [("Open Gmail", android.cmd_open_app(cards.GMAIL))],
                                     "high", which=cards.SNOOZE, about="")
        if posts:
            rec = elist.day_line(label, posts)
            now = datetime.now()
            state["card"] = [{"at": now.strftime("%Y-%m-%d %H:%M"), "app": label, "package": "email-list",
                              "kind": "list", "list": label, "title": label, "text": rec["text"],
                              "summary": rec["text"], "ts": now.timestamp()}] + \
                [r for r in state.get("card", []) if not (r.get("list") == label and r["at"][:10] == rec["day"])]
            changed = True
        log.info("email list %s: %d posts, %d cards", key, len(posts), sum(1 for p in posts if p["card"]))
        elist.finish(key, sorted({p["thread"] for p in posts}))
        if posts:
            _mark_list_read()
    if not changed and elist.mark_due():
        _mark_list_read()
    return changed


def _mark_list_read() -> None:
    threads = elist.to_mark()
    try:
        done = elist.mark_read(threads)
    except claude.ClaudeError as e:
        log.warning("email list: couldn't mark %d emails read (tried again later): %s", len(threads), e)
        done = []
    elist.marked(done)


def _email_extra(r: dict, school: dict | None) -> bool:
    """Whether a card adds something to Gmail's own notification: an event to
    put in the calendar, or a school approval to give in the school's app.
    Otherwise the email stays an email: no card, no 🗂
    line, and Gmail's notification is left as it is. An email that does get a
    card is marked read and its notification goes (_seen_on_card)."""
    return bool((r["kind"] == "schedule" and r.get("event"))
                or cards._approval_button([r.get("title"), r.get("text"), r.get("summary")], school))



def _cap_to_summary(records: list[dict], senders) -> None:
    """Senders or apps the owner never wants a card from (private.toml [secretary]
    summary_max, e.g. a programme's marketing SMS, or an app by name: "Blind", owner,
    2026-12-15: "all Blind notifications should be in summary at best"): at most a
    line on 🗂, so a card-worthy verdict becomes "later", and a judged app's "card"
    (left in the shade) becomes "summary"; only its rare "top" stays a card (owner,
    2026-12-31; see _judged_posts). Another app's copy of the same message
    (Truecaller's spam warning) is swiped without a line."""
    names = {sch.clean(x).lower() for x in senders}
    for r in records:
        if built.mode(r.get("package", ""), r.get("title", ""), r.get("text") or "") == "line":
            r["lined"] = True                  # switched on from a 💡 idea: always a line, never a card
            r["kind"] = "later" if r["kind"] in secretary.OWN_CARD else "dismiss" if r["kind"] == "ignore" else r["kind"]
            continue
        app = sch.clean(r.get("app", "")).lower()
        if app in names and r.get("judged"):
            if r.get("keep") == "card":
                r["keep"] = "summary"
            continue
        if sch.clean(r.get("title", "")).lower() not in names and app not in names:
            continue
        if r.get("package") == "com.truecaller" or cards.EMPTY_POST.match((r.get("text") or "").strip()):
            r["kind"] = "ignore"               # Truecaller's copy, or "2 new messages" / "📷 Sent a photo": no line
        elif r["kind"] in secretary.OWN_CARD:
            r["kind"] = "later"


# A payment or charge of four figures or more, any currency: its own card.
CUR = r'(?:₪|\$|€|£|ש"ח|ש״ח|שח|NIS|ILS|USD|EUR|GBP|shekels?|dollars?)'
AMOUNT = re.compile(rf'{CUR}\s?(\d{{1,3}}(?:,\d{{3}})+|\d{{4,}})(?:\.\d+)?(?!\d)'
                    rf'|(?<![\d,.])(\d{{1,3}}(?:,\d{{3}})+|\d{{4,}})(?:\.\d+)?\s?{CUR}'
                    r'|(?:בסך|בסכום|בגובה|סך של)\s*(\d{1,3}(?:,\d{3})+|\d{4,})(?:\.\d+)?', re.I)
PAYMENT = re.compile(r"עסק[הא]|חיוב|חויב|תשלום|שולם|העברה|transaction|charged?|paid|payment|purchase|debit|transfer", re.I)


def big_amount(text: str) -> bool:
    """A transaction of 1,000 or more in any currency ("3,499.00 USD", "₪1200",
    "בסך 1,500"); a card's last four digits alone don't count."""
    return bool(PAYMENT.search(text or "")) and any(
        int((m[1] or m[2] or m[3]).replace(",", "")) >= 1000 for m in AMOUNT.finditer(text or ""))


def _big_transactions(records: list[dict]) -> None:
    """A big transaction is a card of its own, not a 🗂 line (an email stays an email)."""
    for r in records:
        if r.get("package") != cards.GMAIL and r["kind"] not in secretary.OWN_CARD \
                and big_amount(f"{r.get('title', '')}\n{r.get('text', '')}"):
            r["kind"] = "act_now"
            r["suggestion"] = r.get("suggestion") or "A large amount: check it's yours"


def _check_calendars(records: list[dict], calendars: dict[str, int]) -> None:
    """Something to put in the calendar: look in the owner's calendars first
    (private.toml [calendars]; read only, nothing is ever added by itself).
    In all of them: no card, just a 🗂 line (an email: not
    even that, its own notification stays). Otherwise the card says where it's
    missing."""
    if not calendars:
        return
    for r in records:
        e = r.get("event")
        if r["kind"] != "schedule" or not e:
            continue
        try:
            found = cal.where(datetime.fromisoformat(e["start"]), e["title"], calendars)
        except (ValueError, KeyError):
            continue
        r["calendar"] = cal.note(found)
        if cal.there(found):
            r["kind"], r["suggestion"] = "later", r["calendar"]


# A confirmation of something the owner booked themselves is a receipt, not
# news (owner, 2026-11-23: three bookings, six emails, six cards). The calendar
# invite that comes with it takes a while to sync (and to be copied to Family),
# so it's held, with no card, and looked for again after BOOKED_WAIT. Found in
# every calendar: nothing is shown. Still missing: one card for all of them.
BOOKED_WAIT = 30 * 60
BOOKED_RECHECK = 10 * 60
BOOKED_KEEP = 24 * 3600
BOOKED_CARD = "booked"


def _same_event(a: dict, b: dict) -> bool:
    """Two emails about one booking (the shop's confirmation, the calendar invitation)."""
    try:
        close = abs(datetime.fromisoformat(a["start"]) - datetime.fromisoformat(b["start"])) <= cal.WINDOW
    except (KeyError, TypeError, ValueError):
        return False
    return close and cal.same(a.get("title", ""), b.get("title", ""))


def _hold_booked(records: list[dict], state: dict) -> None:
    """Booked, and not (yet) in every calendar: held, no card of its own."""
    held = state.setdefault("booked", [])
    for r in records:
        if r["kind"] != "schedule" or not r.get("booked") or not r.get("event"):
            continue
        r["held"] = True
        if not any(_same_event(r["event"], h["event"]) for h in held):
            held.append({"event": r["event"], "app": r.get("app", ""), "title": r.get("title", ""),
                         "text": (r.get("text") or "")[:300], "at": time.time()})


def _booked_check(state: dict, calendars: dict[str, int]) -> None:
    """Held bookings, once BOOKED_WAIT has passed: in every calendar → dropped;
    still missing → one 📅 card listing them, with an add button each (up to 3).
    The buttons leave the card up (each adds one booking); it's updated as they
    turn up in the calendar, and a swipe means done with all of them."""
    held = state.get("booked") or []
    if not held:
        return
    now = time.time()
    if state.get("booked_card") and BOOKED_CARD not in {
            n.get("tag") for n in android.notifications() if n.get("packageName") == "com.termux.api"}:
        held = [h for h in held if not h.get("shown")]            # the card was swiped
        state["booked_card"] = ""
    left = []
    for h in held:
        if now - h["at"] > BOOKED_KEEP:
            continue
        if now - h["at"] >= BOOKED_WAIT and now - h.get("checked", 0) >= BOOKED_RECHECK:
            h["checked"] = now
            try:
                found = cal.where(datetime.fromisoformat(h["event"]["start"]), h["event"]["title"], calendars) \
                    if calendars else None
            except (KeyError, ValueError):
                continue
            if cal.there(found):
                continue
            h["calendar"] = cal.note(found)
        left.append(h)
    state["booked"] = left
    due = sorted((h for h in left if "checked" in h), key=lambda h: h["event"]["start"])
    lines, buttons = [], []
    for h in due:
        e, h["shown"] = h["event"], True
        start = datetime.fromisoformat(e["start"])
        lines.append(f"{dg.LTR}{start.strftime('%a %-d %b %H:%M')} {e['title']}"
                     + (f" · {h['calendar']}" if h.get("calendar") else ""))
        buttons.append(("📅 Add to calendar" if len(due) == 1 else f"📅 {start.strftime('%-d %b')}",
                        cards.calendar_add_cmd(e["title"], e["start"], e["minutes"], e.get("location", ""),
                                           h.get("text", ""))))
    title = "" if not due else f"📅 Booked: {due[0]['event']['title']}" if len(due) == 1 \
        else f"📅 {len(due)} bookings not in your calendar"
    card = "\n".join([title, *lines])
    if card == state.get("booked_card", ""):
        return                                                   # the card already says this
    if due:
        android.notify(title, "\n".join(lines), notif_id=BOOKED_CARD, priority="default", buttons=buttons[:3])
    else:
        android.remove(BOOKED_CARD)
    state["booked_card"] = card if due else ""



def secretary_card(r: dict, book: dict, school: dict | None = None) -> None:
    """The card for one act_now / reply / schedule record. `book` caches the
    contacts (filled on first need)."""
    if r["kind"] == "reply" and (r.get("reply") or r.get("replies")) and r.get("package") == "com.whatsapp":
        if not book:
            try:
                book.update(android.contacts() or {"": ""})
            except android.AndroidError as e:
                log.warning("contacts unavailable (%s); reply buttons will ask which chat", e)
                book[""] = ""
        chat_cards.whatsapp_reply_card(r, book)
        return
    icon = {"act_now": "❗", "reply": "💬", "schedule": "📅"}[r["kind"]]
    add = cards._calendar_button(r) if r["kind"] == "schedule" else None
    buttons = [add] if add else []
    approve = cards._approval_button([r.get("title"), r.get("text"), r.get("summary")], school)
    if approve:
        buttons.append(approve)
    elif not (r.get("package") == cards.GMAIL and buttons):   # Gmail's notification opens the email; this would only open the inbox
        buttons.append(chat_cards._open_chat_button(r, book))
    suggestion = f"📅 {r['calendar']}" if r.get("calendar") else r["suggestion"]
    title, text = f"{icon} {r['summary']}", "\n".join(x for x in (suggestion, f"{dg.LTR}{r['app']} · {r['title']}") if x)
    priority = "high" if r["kind"] == "act_now" else "default"
    src = chat_cards._source_opener(r)          # owner, 2026-12-22: the tap opens where it came from, always
    opens = ("its source", src) if src else None
    if r["kind"] == "schedule":                 # the calendar does the reminding
        cards._own_card(secretary.item_id(r), title, text, buttons, priority=priority, opens=opens)
    else:
        said, deadline = cards._times(r)
        cards._card_with_reminders(secretary.item_id(r), title, text, buttons, priority, which=cards.SNOOZE,
                             deadline=deadline, opens=opens, said=said)


# A calendar app's reminders for one event (at 07:05 and 07:30 for an 08:00 session) were named two ways by the
# model ("Coaching with Tyler", "Tyler coaching session"), so they made two cards (owner, 2026-12-16: "I even
# received it twice"). They're one matter: the event's title.
CALENDAR_APPS = {"com.google.android.calendar", "com.samsung.android.calendar"}


def _event_matter(r: dict) -> str:
    title = re.sub(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", r.get("title") or "").strip()
    return f"📅 {title}" if title else (r.get("matter") or "📅 event")


def _matter_nid(matter: str) -> str:
    import hashlib
    return "sec-m-" + hashlib.sha1(matter.lower().encode()).hexdigest()[:10]


def matter_card(matter: str, rs: list[dict], matters: dict, book: dict, school: dict | None = None) -> None:
    """One card per matter (an AWS support case, a bill), not per notification:
    several about it at once, or one more while its card is up, are listed on the
    same card. "🔗 Open" opens the thing itself when a notification links to it."""
    prev = matters.get(matter, {})
    lines = (prev.get("lines", []) + [f"{r['at'][11:16]} {r['summary']}" for r in rs])[-6:]
    url = next((r["url"] for r in reversed(rs) if r.get("url")), prev.get("url", ""))
    kind = "act_now" if any(r["kind"] == "act_now" for r in rs) or prev.get("kind") == "act_now" else rs[-1]["kind"]
    last = rs[-1]
    now, before = datetime.now(), reminders.local_time(prev.get("deadline") or "")
    times = [cards._times(r) for r in rs]
    said = next((s for s, _ in reversed(times) if s), None)       # the newest to give a time
    if any((r.get("when") or {}).get("kind") == say.OFF for r in rs):
        before = None
    elif said is None and say.ahead(prev.get("said"), now):
        said = prev["said"]
    if said and said["kind"] == "from" and last.get("package") in CALENDAR_APPS:
        said = {**said, "kind": "starts"}                         # a calendar's own reminder: its time is a start
    deadline = None if said else min((d for d in [*(d for _, d in times), before if before and before > now else None]
                                      if d is not None), default=None)
    matters[matter] = {"lines": lines, "url": url, "kind": kind, "deadline": deadline.isoformat() if deadline else None,
                       **({"said": said} if said else {})}
    icon = {"act_now": "❗", "reply": "💬"}[kind]
    title = f"{icon} {last['summary']}" if len(lines) == 1 else f"{icon} {matter} ({len(lines)})"
    body = [] if len(lines) == 1 else [f"{dg.LTR}{l}" for l in lines]
    if last.get("suggestion"):
        body.append(last["suggestion"])
    body.append(f"{dg.LTR}{last['app']} · {last['title']}")
    buttons = [("🔗 Open", android.cmd_open_url(url))] if url else []
    buttons.append(cards._approval_button([last.get("title"), last.get("text"), last.get("summary")], school)
                   or chat_cards._open_chat_button(last, book))
    cards._card_with_reminders(_matter_nid(matter), title, "\n".join(body), buttons,
                         "high" if kind == "act_now" else "default", which=cards.SNOOZE, deadline=deadline, said=said,
                         starts=last.get("package") in CALENDAR_APPS)   # an event: a ⏰ just before it, too
