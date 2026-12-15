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

from . import cards, basic, chat_cards, group_cards, plans, triage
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
from .triage import (  # noqa: F401
    GREETING,
    _greeting_only,
    secretary_collect,
    template_appeal_card,
    urgent_watch,
    _contact_book,
    RULES_FILE,
    GLANCE_STAYS,
    ONE_TIME_CODE,
    COUNT_HEADER,
    _glanced,
    _on_summary,
    secretary_triage,
    _forward_to,
    _apps_to_open,
    JOB_DAYS,
    _jobs,
    _one_job_email,
    _jobs_card,
    _mark_jobs_read,
    _email_lists,
    _mark_list_read,
    _email_extra,
    _cap_to_summary,
    CUR,
    AMOUNT,
    PAYMENT,
    big_amount,
    _big_transactions,
    _check_calendars,
    BOOKED_WAIT,
    BOOKED_RECHECK,
    BOOKED_KEEP,
    BOOKED_CARD,
    _same_event,
    _hold_booked,
    _booked_check,
    secretary_card,
    _matter_nid,
    matter_card,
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
            jobs = [job for job in jobs if job.get("ts", 0) >= time.time() - triage.JOB_DAYS * 86400]
            marked = mail_review.post_summaries(weekly=weekly, existing={
                "jobs": ("jobs", lambda: triage._jobs_card(jobs)),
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
