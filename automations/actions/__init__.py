"""Actions a rule can run. Each takes the triggering event plus the action's
own options from rules.toml.

To add an action: write a function `(event, **opts)` and register it in ACTIONS.
Text options may use {placeholders} from the event, e.g. "{contact}: {body}".
Actions also receive `_state`, a dict of their own that persists across
restarts (e.g. to remember what was already offered); ignore it via **_.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shlex
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from .. import owner
from .. import paths
from ..paths import VAR, write_atomic
from .. import android
from .. import assistant
from .. import claude
from .. import jobmail
from .. import digest as dg
from .. import ensemble
from .. import groups as grp
from .. import school as sch
from .. import secretary
from .. import memory
from .. import forward
from .. import weather as wx
from .. import quiet
from .. import sessions as sess
from .. import edits
from .. import shabbat
from .. import summaries
from .. import newsletters as newsl
from .. import mail_review
from .. import proposals
from .. import calls
from .. import freetime
from .. import waiting
from .. import script
import subprocess
from .. import reminders
from .. import extract as ext
from .. import urgent as urg
from .. import calendars as cal
from .. import parcels
from .. import ideas
from .. import calendar_copy as calcopy
from .. import email_list as elist
from .. import meta_templates
from .. import backup

from . import cards, basic, chat_cards, group_cards, plans
from .cards import (  # noqa: F401
    _fmt,
    _enrich,
    _pick,
    DIGESTS,
    OPEN_CHAT,
    NO,
    YES,
    _sides,
    _own_card,
    _OPENS,
    _opens,
    _short,
    _CONTACTS,
    _number,
    _forward_target,
    _class_label,
    _forward_button,
    APPROVAL,
    _approval_button,
    _without_times,
    _card_with_reminders,
    SNOOZE,
    FAILED,
    GMAIL,
    ZOHO,
    EMPTY_POST,
    _calendar_button,
    _message_deadline,
    SMS_APPS,
    TELEGRAM,
)
from .basic import (  # noqa: F401
    open_app,
    notify,
    reply_card,
    alert_card,
    calendar_card,
    WEATHER_APP,
    _weather_card,
    weather_watch,
    vibrate,
    toast,
    log_event,
)
from .chat_cards import (  # noqa: F401
    _source_opener,
    CHAT_APPS,
    CALL_APPS,
    MISSED_CALL,
    _person,
    _from_contact,
    _chat_name,
    _chat_nid,
    chat_card,
    _contacts,
    _open_chat_button,
    _chat_jid,
    whatsapp_reply_card,
    offer_times_cmd,
    offer_times,
    _label,
    _learn_jid,
    _clear,
    is_chat_notification,
    _clear_orphan_summary,
    _sms_match,
    spam_dedupe,
    clear_noise,
    RETRY_FILE,
    retry_later,
    retry_clears,
    clear_noise_sweep,
)
from .group_cards import (  # noqa: F401
    _school_card,
    _collect_and_clear,
    _school_groups,
    school_collect,
    school_app_collect,
    _school_summary_card,
    _note_line,
    school_digest,
    group_collect,
    _left_unread,
    PINNED,
    _clear_pin,
    _muted_card,
    sweep_handled,
    _distinct,
    _group_reply_button,
    _questions_card,
    _open_group_button,
    _texted_offers,
    group_digest,
    _family_group_summary,
    _groups_summary,
    _group_opener,
    news_roundup,
)
from .plans import (  # noqa: F401
    calendar_copy,
    _calrow,
    _calcopy_ask,
    _google_calendars,
    proposals_notice,
    waiting_check,
    calls_overnight,
    _span,
    _proposal_opener,
    proposal_card,
    proposal_start,
    _expire_proposals,
    _sessions_checked,
    morning_brief,
    settle,
    proposal_do,
    proposal_undo,
    weekly_ideas,
    ensemble_card,
    _duration,
    _session_ids,
    _sessions_soon,
    _session_card,
    _session_news,
    session_watch,
    travel_watch,
    travel_card,
    reply_habits,
    ai_usage,
    style_reminder,
)

log = logging.getLogger("automations")


def reminders_due(event, **_):
    """Cards whose reminder time has come: posted again, marked ⏰."""
    due = reminders.pop_due()
    live = {n.get("tag") for n in android.notifications() if n.get("packageName") == "com.termux.api"} if due else set()
    for c in due:
        if c["nid"] in live:                        # a chat's newer card is up: it already brings the chat back
            continue
        day = date.fromisoformat(c["day"]) if c.get("day") else None
        title = c["title"] if c["title"].startswith("⏰") else f"⏰ {c['title']}"
        written, today = _written(c), date.today()   # its "today" / "tomorrow" were true then
        if day:                                     # "Tomorrow: …" said yesterday is "Today: …" now
            title = re.sub(r"^(⏰ )?(\S+ )(Today|Tomorrow|\w{3} \d\d/\d\d): ",
                           lambda m: f"⏰ {m[2]}{sch.label(day.isoformat())}: ", title)
        else:
            title = reminders.redate(title, written, today)
        buttons = [(label, reminders.redate_button(cmd, written, today) if label.startswith(("↪", "📋")) else cmd)
                   for label, cmd in c["buttons"]]
        cards._card_with_reminders(c["nid"], title, reminders.redate(c["text"], written, today), buttons, c["priority"], day,
                             c.get("which", ("evening", "morning")),
                             deadline=reminders.local_time(c.get("deadline") or ""),
                             opens=tuple(c["opens"]) if c.get("opens") else None)


def _written(c: dict) -> date:
    """The day a saved card's words were written (it's saved afresh each time it's shown)."""
    try:
        return date.fromisoformat(c.get("saved", "")[:10])
    except ValueError:
        return date.today()


def _email_card(item: dict, school: dict | None = None) -> bool:
    """An email from the morning Gmail check gets a card only for something Gmail
    can't do: a school approval (opens the school's app). Otherwise it's a line
    on the summary; the email itself stays an email. No
    "open this email" button: this Gmail can't be opened at one email from a
    link (its link handler crashes; its main screen shows the inbox)."""
    approve = cards._approval_button([item["line"]], school)
    if not approve:
        return False
    sender, _, text = item["line"].partition(":")
    cards._own_card(f"mail-{item['thread']}", f"✉️ {sender.strip()}", text.strip(), [approve])
    return True


def ai_newsletter_priority(event, newsletters: dict | None = None, **_):
    """Check the AI newsletter label without blocking the notification loop."""
    config = newsletters or {}
    if not config.get("priority"):
        return

    def post(thread: str, line: str) -> None:
        sender, _, takeaway = line.partition(":")
        url = f"https://mail.google.com/mail/#all/{thread}"
        cards._card_with_reminders(f"ai-mail-{thread}", f"🤖 {sender}", takeaway.strip(),
                             [("🔗 Open in Gmail", android.cmd_open_url(url))], "high", which=cards.SNOOZE, about="")

    def check():
        try:
            counts = newsl.check_priority(config, post)
        except (claude.ClaudeError, android.AndroidError, OSError) as e:
            log.warning("AI newsletter check failed: %s", e)
            return cards.FAILED
        if counts:
            log.info("AI newsletter check: %d classified, %d cards", counts["classified"], counts["posted"])

    if event.get("test"):
        return check()
    threading.Thread(target=check, name="ai-newsletter-check", daemon=True).start()


def gmail_review(event, config: dict | None = None, calendars: dict | None = None,
                 school: dict | None = None, **_):
    """Scan the approved Gmail sources in the background."""
    config = config or {}

    def already_booked(row):
        event = secretary._event(row.get("event"))
        if not event or not calendars or not calendars.get("Personal"):
            return False
        start = reminders.local_time(event["start"])
        if start is None:
            return False
        hits = cal.events(start - timedelta(minutes=1), start + timedelta(minutes=1))
        return any(e["calendar_id"] == calendars["Personal"] and e["begin"] == start
                   and e["title"].strip().casefold() == event["title"].strip().casefold()
                   for e in hits or [])

    def post(row):
        name = row["route"]
        key = row["id"]
        if name == "interviews":
            key = f"{row['sender']}|{row['session']}" if row["session"] else row["thread"]
        nid = "mail-review-" + hashlib.sha1(f"{name}|{key}".encode()).hexdigest()[:12]
        title = f"{'🏫' if name == 'school' else '💼' if name == 'jobs' else '✉️'} {row['title']}"
        url = f"https://mail.google.com/mail/#all/{row['thread']}"
        buttons = [forward.button(forward.for_route(name), f"{row['title']}: {row['line']}")]   # tapping opens the email
        if name == "school":
            approve = cards._approval_button([row["title"], row["line"]], school)
            if approve:
                buttons.insert(0, approve)
        event = secretary._event(row.get("event")) if name in ("school", "interviews") else None
        if event:
            start = reminders.local_time(event["start"])
            found = cal.where(start, event["title"], calendars) if start is not None and calendars else None
            status = cal.note(found)
            if status:
                row = {**row, "line": f"{row['line']}\n{dg.LTR}📅 {status}"}
            if not cal.there(found):
                add = cards._calendar_button({"event": event, "text": row["line"]})
                if add:
                    buttons.insert(0, add)
        if row.get("times"):                   # asked when the owner is free: the real free times, copied to paste
            buttons.insert(0, ("📅 Copy free times", chat_cards.offer_times_cmd(copy=True)))
        cards._card_with_reminders(nid, title, row["line"], buttons[:3], "high", which=cards.SNOOZE, about="",
                             opens=("Open email", android.cmd_open_url(url)))      # tapping opens the email

    def run():
        try:
            live = {n.get("tag") for n in android.notifications() if n.get("packageName") == "com.termux.api"}
        except android.AndroidError:
            live = set()
        try:
            counts = mail_review.scan(config, post, live, already_booked)
        except (claude.ClaudeError, assistant.AssistantError, android.AndroidError, OSError) as e:
            log.warning("Gmail review failed: %s", e)
            return cards.FAILED
        if counts:
            log.info("Gmail review: %d processed, %d cards, %d labelled, %d marked read",
                     counts["new"], counts["cards"], counts["labelled"], counts["read"])

    if not config or quiet.active():
        return
    if event.get("test"):
        return run()
    threading.Thread(target=run, name="gmail-review", daemon=True).start()


def gmail_review_summary(event, weekly: bool = False, school: dict | None = None, **_):
    """Post queued Gmail summary lines and acknowledge messages that were shown."""
    def run():
        try:
            jobs = newsl._load(VAR / "state.json").get("actions", {}).get("secretary_triage", {}).get("jobs", [])
            jobs = [job for job in jobs if job.get("ts", 0) >= time.time() - JOB_DAYS * 86400]
            marked = mail_review.post_summaries(weekly=weekly, existing={
                "jobs": ("jobs", lambda: _jobs_card(jobs)),
                "school": ("school", lambda: group_cards._school_summary_card(school)),
            })
        except (claude.ClaudeError, assistant.AssistantError, android.AndroidError, OSError) as e:
            log.warning("Gmail review summary failed: %s", e)
            return cards.FAILED
        log.info("Gmail review summary: %d marked read", marked)

    if event.get("test"):
        return run()
    threading.Thread(target=run, name="gmail-review-summary", daemon=True).start()


def notification_digest(event, title: str = "☀️ Morning", noise: dict | None = None,
                        ignore_packages=(), ignore_titles=(), max_items: int = 8,
                        email: bool = False, email_since_hour: int = 17, email_max: int = 5,
                        ensemble_status: bool = False, school: dict | bool = False,
                        weather: dict | None = None, weather_tomorrow: bool = False,
                        newsletters: dict | list[dict] | None = None, **_):
    """The morning overview, as a summary card you page through like the others,
    one update at a time (summaries.py, "↪ To …" and "Next ›"): the weather (forwarded
    to the partner), then each notification
    on the phone that has no card of its own, one readable line each, then a
    short 🤖 Ensemble line. Each email that matters this morning (Claude reads
    Gmail, read-only, since `email_since_hour` yesterday) is a ✉️ line at the
    top; a card only for a school approval (an email stays an email). Each school item for today/tomorrow gets a card of its own.
    Lines hidden at 05:00 don't come back at 06:10. No card when nothing is
    left. Text is saved to var/digests/<date>.txt."""
    noise = noise or {}
    notifs = android.notifications()
    carded = _carded_keys(notifs) | android.media_keys()   # a secretary card already shows these; players
    headline, lines = dg.summarise([n for n in notifs if n.get("key") not in carded],
                                   [*noise.get("packages", []), *ignore_packages],
                                   [*noise.get("titles", []), *ignore_titles], 0,
                                   noise.get("patterns", []), width=90)
    lines = [l.replace(" · Snoozed: ", " · ⏰ ") for l in lines]     # Gmail: back from snooze
    separate = []
    if email:
        since = datetime.now().replace(hour=email_since_hour, minute=0, second=0, microsecond=0)
        since -= timedelta(days=1)
        try:
            ans = claude.ask(dg.EMAIL_PROMPT.format(since=int(since.timestamp()), max_items=email_max,
                                                    about=owner.about()),
                             dg.GMAIL_READ_TOOLS, require_tool=dg.GMAIL_READ_TOOLS[0])
            mail = []
            for item in dg.parse_email_items(ans.text, ans.tool_output, email_max):
                if _email_card(item, school if isinstance(school, dict) else None):
                    separate.append(f"✉️ {item['line']}")
                else:
                    mail.append(f"✉️ {item['line']}")
            lines = mail + lines                     # most urgent first, above the notifications
        except claude.ClaudeError as e:
            log.warning("email check failed: %s", e)
            lines.insert(0, "✉️ Email check didn't run")
    if school:
        today = datetime.now().date()
        cfg = school if isinstance(school, dict) else {}
        for r in sch.due():                    # those whose time has come (most wait for their own time)
            group_cards._school_card(r, today, cards._forward_target(cfg, r.get("group", "")), cards._class_label(cfg, r.get("group", "")), cfg)
            separate.append(f"🏫 {sch.label(r['date'], today)}: {sch.headline(r)}")
    weather_line = None                             # forwarded to the partner, like other household news
    if weather:
        try:
            when = (datetime.now() + timedelta(days=1)).replace(hour=6, minute=0) if weather_tomorrow else None
            res = wx.check(weather["lat"], weather["lon"], now=when, morning=True)
            if res["new"]:
                basic._weather_card(res, (school if isinstance(school, dict) else {}).get("forward_to", ""))
                separate.append(f"🌦 {'; '.join(res['new'].values())}")
            weather_line = ("Tomorrow " if weather_tomorrow else "") + res["line"]
            lines.insert(0, weather_line)
        except (wx.WeatherError, KeyError) as e:
            log.warning("weather check failed: %s", e)
    newsletter_configs = [newsletters] if isinstance(newsletters, dict) else newsletters or []
    for config in newsletter_configs:
        try:
            lines += newsl.lines(config)
        except claude.ClaudeError as e:
            log.warning("newsletters check failed for %s: %s", config.get("label"), e)
    status = []
    if ensemble_status:                            # only when it needs the owner
        st = ensemble.state()
        if st["kind"] == "needs":
            status = [f"🤖 Ensemble: {st['detail'].splitlines()[0]}"]
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    cards.DIGESTS.mkdir(parents=True, exist_ok=True)
    with open(cards.DIGESTS / f"{stamp[:10]}.txt", "a", encoding="utf-8") as f:
        f.write(f"{stamp}\n" + "".join(f"{l}\n" for l in (separate + lines + status) or ["(nothing)"]) + "\n")
    day = stamp[:10]
    items = [(f"m-{day}-" + hashlib.sha1(l.encode()).hexdigest()[:10], l,
              {"to": forward.PARTNER} if l == weather_line else {}) for l in lines + status]
    if not lines:
        items = []                                 # just the Ensemble line: no card for that
        log.info("morning digest: nothing to show, no card posted")
    summaries.post("morning", cards._fmt(title, event), items, nid="morning-digest", priority="default")
    group_cards.news_roundup()                                  # the morning news round-up, on the 📰 card


def _carded_keys(notifs: list[dict]) -> set[str]:
    """Keys of notifications that one of the secretary's own cards (still up) is about."""
    live = {n.get("tag") for n in notifs if n.get("packageName") == "com.termux.api"}
    keys = set()
    for r in secretary.recent(days=2):
        if r.get("key") and (secretary.item_id(r) in live or chat_cards._chat_nid(r) in live):
            keys.add(r["key"])
    return keys


def after_quiet(event, lat: float | None = None, lon: float | None = None, depression: float = shabbat.DEPRESSION,
                  _state: dict | None = None, **digest):
    """The summary the owner gets on weekday mornings, once, as soon as a quiet
    time ends (quiet.py; Shabbat: at tzeit, see shabbat.py). Runs from a clock rule
    every few minutes; if the phone was off at the time, it runs at the first
    check after. Weather is tomorrow's. No quiet times set: it never runs."""
    state = _state if _state is not None else {}
    now = datetime.now()
    today = now.date().isoformat()
    if state.get("done") == today:
        return
    out = quiet.ends(now.date(), lat, lon, depression)
    if out is None or now < out:
        return
    state["done"] = today
    log.info("quiet time over at %s: posting the summary", out.strftime("%H:%M"))
    notification_digest(event, **{"title": "🌙 Shavua tov", "weather_tomorrow": True, **digest})



def parcel_watch(event, **_):
    """A post office "parcel waiting" text: a 📦 card with the estimated last
    day to collect it, the post office app and "📅 Add last day"; it comes
    back two working days before."""
    if event.get("package") not in cards.SMS_APPS:
        return
    p = parcels.parse(event.get("title", ""), event.get("body", ""))
    if not p:
        return
    rec = parcels.seen(p)
    last = date.fromisoformat(rec["last"])
    nid = "parcel-" + hashlib.sha1((p["id"] or p["branch"]).encode()).hexdigest()[:10]
    begin = int(datetime.combine(last, datetime.min.time().replace(hour=9)).timestamp() * 1000)
    buttons = [("📦 Post office app", android.cmd_open_app(parcels.APP)),
               ("📅 Add last day", android.cmd_calendar_insert(
                   f"📦 Last day to collect parcel ({p['branch']})", begin, begin + 15 * 60_000,
                   p["address"], f"Parcel {p['id']} at {p['branch']}. Estimated: check the post office app."))]
    where = "pickup point" if p["pickup_point"] else "post office"
    text = (f"Collect by {last.strftime('%a %d/%m')} (estimate: about 14 working days from the first notice"
            + (", less at a pickup point" if p["pickup_point"] else "") + ")\n"
            + dg.LTR + " · ".join(x for x in (p["address"], p["id"]) if x))
    title = f"📦 Parcel waiting at the {where}: {p['branch']}"[:60]
    reminders.offer(nid, title, text, buttons, "default", day=last, which=())
    due = parcels.come_back(last)
    if due:
        reminders.schedule(nid, due)
    cards._own_card(nid, title, text, buttons, priority="default")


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
               ("⚖ Appeal", f"{android.cmd_copy(c['reason'])}; {android.cmd_open_in(url, where.get('browser', ''))}")])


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
    import tomllib
    names = [r["name"] for r in tomllib.loads(RULES_FILE.read_text(encoding="utf-8")).get("rule", [])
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
                                   jobs=(secretary_cfg or {}).get("jobs"), extra=sess.soon_text(soon))
    except claude.ClaudeError as e:
        log.warning("secretary triage failed (queue kept): %s", e)
        return cards.FAILED
    memory.run_soon()                            # judge the chat messages kept for context (memory.py)
    if state.get("stripped") != date.today().isoformat():     # once a day: old messages' words go
        state["stripped"] = date.today().isoformat()
        try:
            n = secretary.strip_old_text() + grp.strip_old_text()
            if n:
                log.info("secretary: removed the words of %d messages older than %d days", n, secretary.TEXT_DAYS)
        except OSError as e:
            log.warning("secretary: couldn't remove old messages' words (%s)", e)
    _booked_check(state, calendars or {})
    listed = _email_lists(email_lists or {}, groups or {}, secretary_cfg or {}, state)
    if not records and not listed:
        return
    for r in records:                            # judged apps (Blind): clear / summary / leave
        if r.get("judged"):
            done = r["keep"] == "card" or (bool(r.get("key")) and android.snooze(r["key"]))
            secretary.log_judged(r, bool(done))
            if not done and r.get("key"):
                chat_cards.retry_later(r["key"])
    _apps_to_open(records, (secretary_cfg or {}).get("apps"))
    plans._session_news(records, soon)
    records = _jobs(records, state)
    _mark_jobs_read(state)
    _cap_to_summary(records, (secretary_cfg or {}).get("summary_max", []))
    _big_transactions(records)
    _check_calendars(records, calendars or {})
    _hold_booked(records, state)
    capped = {sch.clean(x).lower() for x in (secretary_cfg or {}).get("summary_max", [])}
    for r in records:
        # A capped sender's chat (a neighbourhood channel): marked read with
        # the app's own button, whatever it was. If it can't be, it stays in the shade.
        if r.get("key") and r.get("package") in chat_cards.CHAT_APPS and sch.clean(r.get("title", "")).lower() in capped:
            r["marked"] = True
            chat_cards._clear({"key": r["key"], "package": r["package"], "title": r.get("title", "")})
    live = {n.get("tag") for n in android.notifications() if n.get("packageName") == "com.termux.api"}
    chats = {k: v for k, v in state.get("chats", {}).items() if k in live}   # a card swiped or tapped: start afresh
    # A chat with a card (one already up, or one this batch makes) takes all
    # its messages, whatever their kind: never a card and a 🗂 line both.
    carded = (set(chats) | {chat_cards._chat_nid(r) for r in records if (r["kind"] in secretary.OWN_CARD or chat_cards._from_contact(r, capped))
                            and not r.get("judged") and not r.get("held")}) - {None}
    for r in records:     # "ignore" (spam, promos): swiped too, no line; "later": on 🗂, so swiped
        if r.get("marked"):
            continue
        if any(_glanced(r, k) for k in ("dismiss", "ignore", "later")) and r.get("key") \
                and r.get("package") != cards.GMAIL \
                and chat_cards._chat_nid(r) not in carded:  # Gmail's are left as they are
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
        elif r.get("matter") and r["kind"] in ("act_now", "reply") and r.get("package") != cards.GMAIL:
            matters.setdefault(r["matter"], []).append(r)
        elif r.get("package") == cards.GMAIL and not _email_extra(r, school):
            continue                           # an email stays an email: Gmail's own notification is its card
        else:
            secretary_card(r, book, school)
    for entry in chats.values():
        entry.pop("ask", None)                 # this run's question only
    state["chats"] = chats
    state["matters"] = {m: v for m, v in state.get("matters", {}).items() if _matter_nid(m) in live}
    for matter, rs in matters.items():
        matter_card(matter, rs, state["matters"], book, school)

    # Everything else: one informational card, newest first, kept for `hold_hours`.
    rest = [{**r, "ts": now} for r in records if id(r) not in folded and r.get("package") != cards.GMAIL and
            (r.get("keep") == "summary" if r.get("judged") else r["kind"] not in secretary.OWN_CARD)]
    # One line per chat: its newest line sums up the chat's lines before it (see triage), which go.
    last = {}
    for r in rest:                              # oldest first
        if chat_cards._chat_nid(r) and _on_summary(r):
            last[chat_cards._chat_nid(r)] = id(r)
    rest = [r for r in rest if not (chat_cards._chat_nid(r) in last and _on_summary(r) and id(r) != last[chat_cards._chat_nid(r)])]
    old = [x for x in state.get("card", []) if not (chat_cards._chat_nid(x) in last and _on_summary(x)
                                                     and secretary.item_id(x) not in seen)]
    kept = rest + [r for r in old if r.get("ts", 0) >= now - hold_hours * 3600
                   and r.get("package") != cards.GMAIL]          # lines from before email left 🗂 (2026-11-17)
    state["card"] = kept[:30]
    if not rest and not listed and not moved:
        return
    shown = [r for r in reversed(kept) if _on_summary(r)]                        # oldest first
    summaries.post("secretary", "🗂 Secretary",
                   [(secretary.item_id(r), secretary.card_lines([r])[0],
                     {"to": _forward_to(r), "open": chat_cards._source_opener(r), "full": r.get("full") or r.get("text")})
                    for r in shown], nid="secretary")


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
            jobs.append({"id": jid, "tier": r["job"], "company": company, "role": role, "why": r.get("why", ""),
                         "app": r.get("app", ""), "ts": now})
            if r["job"] == "focus":
                text = "\n".join(x for x in (r.get("why", ""), f"{dg.LTR}{r.get('app', '')} · {r.get('title', '')}") if x)
                cards._card_with_reminders(jid, f"🟢 {company}: {role or 'new openings'}", text,
                                     [(f"Open {r.get('app') or 'app'}", android.cmd_open_app(r.get("package", cards.GMAIL)))],
                                     "default", which=cards.SNOOZE, about="")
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


def _jobs_card(jobs: list[dict]) -> list[tuple[str, str]]:
    def line(j: dict) -> str:
        what = f"{j['company']} · {j['role']}" if j.get("role") else f"{j['company']}: new openings"
        return what + (f": {j['why']}" if j.get("why") else "")
    items = [(j["id"], line(j)) for j in jobs if j["tier"] == "maybe"]
    return summaries.post("jobs", "💼 Jobs", items + mail_review.summary_items("jobs"), nid="jobs")


def _mark_jobs_read(state: dict) -> None:
    """Mark the unlikely job emails read in Gmail, then take their notifications
    away. One that isn't found or fails is tried at the next two triages, then left."""
    todo = state.get("jobs_to_mark", [])
    if not todo:
        return
    try:
        done = set(jobmail.mark_read(todo))
    except claude.ClaudeError as e:
        log.warning("job emails: couldn't mark %d read (tried again later): %s", len(todo), e)
        done = set()
    for i in sorted(done):
        android.dismiss(cards.GMAIL, todo[i]["sender"], todo[i]["key"])
    left = []
    for i, a in enumerate(todo):
        if i not in done and a.get("tries", 0) < 2:
            left.append({**a, "tries": a.get("tries", 0) + 1})
    state["jobs_to_mark"] = left
    log.info("job emails: %d marked read, %d left", len(done), len(left))


def _email_lists(lists: dict, groups: dict, secretary_cfg: dict, state: dict) -> bool:
    """Mailing lists with new emails (see email_list.py): their posts join the
    day's line on 🗂 (True if it changed), those for the owner get a card, and
    then the emails are marked read in Gmail. A failed read is tried again at
    the next triage; a failed mark-read every 30 minutes."""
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
            log.warning("email list %s: couldn't read it (tried again next time): %s", key, e)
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
    line, and Gmail's notification is left as it is (it can't be marked read
    from here, so swiping it would only lose it)."""
    return bool((r["kind"] == "schedule" and r.get("event"))
                or cards._approval_button([r.get("title"), r.get("text"), r.get("summary")], school))



def _cap_to_summary(records: list[dict], senders) -> None:
    """Senders the owner never wants a card from (private.toml [secretary]
    summary_max, e.g. a programme's marketing SMS): at most a line on 🗂, so a
    card-worthy verdict becomes "later". Another app's copy of the same
    message (Truecaller's spam warning) is swiped without a line."""
    names = {sch.clean(x).lower() for x in senders}
    for r in records:
        if sch.clean(r.get("title", "")).lower() not in names:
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
        begin = int(start.timestamp() * 1000)
        buttons.append(("📅 Add to calendar" if len(due) == 1 else f"📅 {start.strftime('%-d %b')}",
                        android.cmd_calendar_insert(e["title"], begin, begin + e["minutes"] * 60_000,
                                                    e.get("location", ""), h.get("text", ""))))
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
    if r["kind"] == "schedule":                 # the calendar does the reminding
        cards._own_card(secretary.item_id(r), title, text, buttons, priority=priority)
    else:
        cards._card_with_reminders(secretary.item_id(r), title, text, buttons, priority, which=cards.SNOOZE,
                             deadline=cards._message_deadline(r))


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
    deadlines = [cards._message_deadline(r) for r in rs] + [reminders.local_time(prev.get("deadline") or "")]
    deadline = min((d for d in deadlines if d is not None), default=None)
    matters[matter] = {"lines": lines, "url": url, "kind": kind, "deadline": deadline.isoformat() if deadline else None}
    last = rs[-1]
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
                         "high" if kind == "act_now" else "default", which=cards.SNOOZE, deadline=deadline)



ACTIONS = {
    "backup": lambda event, **kw: backup.run(event, **kw),
    "open_app": open_app,
    "notify": notify,
    "style_reminder": style_reminder,
    "ai_usage": ai_usage,
    "session_watch": session_watch,
    "travel_watch": travel_watch,
    "reply_habits": reply_habits,
    "reply_card": reply_card,
    "calendar_card": calendar_card,
    "alert_card": alert_card,
    "notification_digest": notification_digest,
    "ai_newsletter_priority": ai_newsletter_priority,
    "gmail_review": gmail_review,
    "gmail_review_summary": gmail_review_summary,
    "school_collect": school_collect,
    "school_digest": school_digest,
    "school_app_collect": school_app_collect,
    "spam_dedupe": spam_dedupe,
    "weather_watch": weather_watch,
    "clear_noise_sweep": clear_noise_sweep,
    "sweep_handled": sweep_handled,
    "retry_clears": retry_clears,
    "group_collect": group_collect,
    "ensemble_card": ensemble_card,
    "clear_noise": clear_noise,
    "group_digest": group_digest,
    "secretary_collect": secretary_collect,
    "urgent_watch": urgent_watch,
    "parcel_watch": parcel_watch,
    "weekly_ideas": weekly_ideas,
    "calendar_copy": calendar_copy,
    "proposals_notice": proposals_notice,
    "calls_overnight": calls_overnight,
    "waiting_check": waiting_check,
    "after_quiet": after_quiet,
    "after_shabbat": after_quiet,          # its old name
    "secretary_triage": secretary_triage,
    "reminders_due": reminders_due,
    "news_roundup": news_roundup,
    "vibrate": vibrate,
    "toast": toast,
    "log": log_event,
}
