"""Mail and the daily digests: Gmail review, newsletters, reminders that are due,
the notification digest and parcels.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
from datetime import date, datetime, timedelta
from urllib.parse import quote

from .. import owner
from ..paths import VAR
from .. import android
from .. import assistant
from .. import claude
from .. import digest as dg
from .. import ensemble
from .. import school as sch
from .. import secretary
from .. import forward
from .. import weather as wx
from .. import quiet
from .. import shabbat
from .. import summaries
from .. import newsletters as newsl
from .. import ai_news
from .. import mail_review
from .. import reminders
from .. import said as say
from .. import calendars as cal
from .. import parcels
from .. import location
from .. import tomorrow
from . import cards, basic, chat_cards, group_cards, plans, triage

log = logging.getLogger("automations")


def reminders_due(event, **_):
    """Cards whose reminder time has come: posted again, marked ⏰. And cards still up
    whose ⏰ times have passed (owner, 2026-12-15: "⏰ At 07:21" still showing at 07:33):
    put up again in place, without a sound, with times that still work, or with none
    once it's too late to snooze before the event."""
    due = reminders.pop_due()
    stale = reminders.pop_stale()
    shown = {n.get("tag"): n for n in android.notifications()
             if n.get("packageName") == "com.termux.api"} if due or stale else {}
    for c in due:
        if c["nid"] in shown:                       # a chat's newer card is up: it already brings the chat back
            continue
        _bring_back(c, mark=True)
    for c in stale:
        up = shown.get(c["nid"])
        if not up or (up.get("title") or "").strip() != c["title"].strip():
            continue                                # swiped, tapped, or another card in its place
        if reminders.snoozed(c["nid"]):             # a ⏰ tapped just now: it's away until then
            continue
        _bring_back(c, mark=False, alert_once=True)


def _bring_back(c: dict, mark: bool, alert_once: bool = False) -> None:
    """Post a saved card again, with fresh ⏰ times and its words true today."""
    day = date.fromisoformat(c["day"]) if c.get("day") else None
    title = f"⏰ {c['title']}" if mark and not c["title"].startswith("⏰") else c["title"]
    written, today = _written(c), date.today()       # its "today" / "tomorrow" were true then
    if day:                                         # "Tomorrow: …" said yesterday is "Today: …" now
        title = re.sub(r"^(⏰ )?(\S+ )(Today|Tomorrow|\w{3} \d\d/\d\d): ",
                       lambda m: f"{m[1] or ''}{m[2]}{sch.label(day.isoformat())}: ", title)
    else:
        title = reminders.redate(title, written, today)
    buttons = [(label, reminders.redate_button(cmd, written, today) if label.startswith(("↪", "📋")) else cmd)
               for label, cmd in c["buttons"]]
    cards._card_with_reminders(c["nid"], title, reminders.redate(c["text"], written, today), buttons, c["priority"], day,
                               c.get("which", ("evening", "morning")),
                               deadline=reminders.local_time(c.get("deadline") or ""),
                               opens=tuple(c["opens"]) if c.get("opens") else None, alert_once=alert_once,
                               starts=bool(c.get("starts")), said=c.get("said"))


def _written(c: dict) -> date:
    """The day a saved card's words were written (it's saved afresh each time it's shown)."""
    try:
        return date.fromisoformat(c.get("saved", "")[:10])
    except ValueError:
        return date.today()


def _thread_url(thread: str) -> str:
    return f"https://mail.google.com/mail/u/0/#all/{thread}"


def _notif_opener(n: dict) -> str | None:
    """What a line about a phone notification opens: its chat, the email, else the app it came from."""
    return chat_cards._source_opener({"package": n.get("packageName", ""), "title": n.get("title") or "",
                                      "text": n.get("content") or ""})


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
    cards._own_card(f"mail-{item['thread']}", f"✉️ {sender.strip()}", text.strip(), [approve],
                    on_tap=android.cmd_open_url(_thread_url(item["thread"])))     # the tap: the email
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


def ai_news_scan(event, config: dict | None = None, **_):
    """Look for AI news on the web, ahead of the morning summary, which shows the headlines (ai_news.py). On the
    slow lane. Run by hand (`bin/automations fire ai-news-scan`), it scans again and shows them at once."""
    test = bool(event.get("test"))
    try:
        found = ai_news.scan(config or {}, again=test)
    except (claude.ClaudeError, OSError) as e:
        log.warning("AI headlines: the scan failed: %s", e)
        if test:
            android.notify("🤖 AI headlines", f"The scan didn't work: {str(e)[:200]}", notif_id="ai-news",
                           priority="default")
        return cards.FAILED
    if found is None:
        return
    log.info("AI headlines: %d sources read, %d new items, %d headlines", found["sources"], found["new"],
             len(found["lines"]))
    if test:
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        items = [(f"ai-{stamp}-" + hashlib.sha1(p["line"].encode()).hexdigest()[:10], p["line"],
                  {"open": android.cmd_open_url(p["url"])}) for p in found["lines"]]
        if items:
            summaries.post("ai-news", "🤖 AI headlines", items, priority="default")
        else:
            android.notify("🤖 AI headlines", f"Nothing worth a headline right now, out of {found['new']} new items.",
                           notif_id="ai-news", priority="default")


def gmail_review(event, config: dict | None = None, calendars: dict | None = None,
                 school: dict | None = None, **_):
    """Scan the approved Gmail sources in the background."""
    config = config or {}

    def already_booked(row):
        event = secretary._event(row.get("event"))
        mine = cal.own_ids(calendars or {})                 # Personal or Family (owner, 2026-12-15)
        if not event or not mine:
            return False
        start = reminders.local_time(event["start"])
        if start is None:
            return False
        hits = cal.events(start - timedelta(minutes=1), start + timedelta(minutes=1))
        return any(e["calendar_id"] in mine and e["begin"] == start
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
        start = None
        if event:
            start = reminders.local_time(event["start"])
            found = cal.where(start, event["title"], calendars) if start is not None and calendars else None
            same = next((v for v in (found or {}).values() if isinstance(v, str) and v and not v.startswith("?")), "")
            if same:      # one card per event: the calendar's own reminder for it replaces this one, and back
                nid = triage._matter_nid(triage._event_matter({"title": same}))
            status = cal.note(found)
            if status:
                row = {**row, "line": f"{row['line']}\n{dg.LTR}📅 {status}"}
            if not cal.there(found):
                add = cards._calendar_button({"event": event, "text": row["line"]})
                if add:
                    buttons.insert(0, add)
        if row.get("times"):                   # asked when the owner is free: the real free times, copied to paste
            buttons.insert(0, ("📅 Copy free times", chat_cards.offer_times_cmd(copy=True)))
        said = next((s for s in (row.get("when"), say.of_event(event, datetime.now()))    # the time it gives
                     if say.ahead(s, datetime.now())), None)
        soon = start is not None and start > datetime.now()     # an event: ⏰ times before it starts, not "tonight"
        cards._card_with_reminders(nid, title, row["line"], buttons[:3], "high", which=cards.SNOOZE, about="",
                             opens=("Open email", android.cmd_open_url(url)),      # tapping opens the email
                             deadline=start if soon else None, starts=soon,
                             said=said)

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
                        newsletters: dict | list[dict] | None = None, email_from: datetime | None = None,
                        first: tuple[str, str] | None = None, **_):
    """The morning overview, as a summary card you page through like the others,
    one update at a time (summaries.py, "↪ To …" and "Next ›"): the weather (forwarded
    to the partner), then each notification
    on the phone that has no card of its own, one readable line each, then a
    short 🤖 Ensemble line. Each email that matters this morning (Claude reads
    Gmail, read-only, since `email_since_hour` yesterday) is a ✉️ line at the
    top; a card only for a school approval (an email stays an email). Each school item for today/tomorrow gets a card of its own.
    Lines hidden at 05:00 don't come back at 06:10. No card when nothing is
    left. `first`: a page before the rest, and what its tap opens. Text is saved to var/digests/<date>.txt."""
    if tomorrow.over(date.today()):                # last evening's 🌆 card, about today: this takes over
        android.remove(tomorrow.NID)
    noise = noise or {}
    notifs = android.notifications()
    carded = _carded_keys(notifs) | android.media_keys()   # a secretary card already shows these; players
    headline, lines, came = dg.summarise_items([n for n in notifs if n.get("key") not in carded],
                                               [*noise.get("packages", []), *ignore_packages],
                                               [*noise.get("titles", []), *ignore_titles], 0,
                                               noise.get("patterns", []), width=90)
    # Tapping a line opens where it came from (owner, 2026-12-22: not a pop-up that only copies the text):
    # its chat, the email, else its app.
    opens = {l.replace(" · Snoozed: ", " · ⏰ "): _notif_opener(n) for l, n in came.items()}
    lines = [l.replace(" · Snoozed: ", " · ⏰ ") for l in lines]     # Gmail: back from snooze
    separate = []
    if email:
        since = datetime.now().replace(hour=email_since_hour, minute=0, second=0, microsecond=0)
        since -= timedelta(days=1)
        prompt = dg.EMAIL_PROMPT
        if email_from:                                 # after a quiet time: what came in during it
            since, prompt = email_from, dg.AFTER_QUIET_PROMPT
        try:
            ans = claude.ask(prompt.format(since=int(since.timestamp()), max_items=email_max,
                                           about=owner.about()),
                             dg.GMAIL_READ_TOOLS, require_tool=dg.GMAIL_READ_TOOLS[0])
            mail = []
            for item in dg.parse_email_items(ans.text, ans.tool_output, email_max):
                if _email_card(item, school if isinstance(school, dict) else None):
                    separate.append(f"✉️ {item['line']}")
                else:
                    mail.append(f"✉️ {item['line']}")
                    opens[f"✉️ {item['line']}"] = android.cmd_open_url(_thread_url(item["thread"]))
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
    if first:                                       # e.g. tomorrow, after a quiet time
        lines.insert(0, first[0])
        opens[first[0]] = first[1]
    newsletter_configs = [newsletters] if isinstance(newsletters, dict) else newsletters or []
    for config in newsletter_configs:
        try:
            found = newsl.lines(config)
            lines += found
            if config.get("label"):                 # the tap: that label in Gmail
                for l in found:
                    opens[l] = android.cmd_open_url("https://mail.google.com/mail/u/0/#search/"
                                                    + quote(f'label:"{config["label"]}"', safe=""))
        except claude.ClaudeError as e:
            log.warning("newsletters check failed for %s: %s", config.get("label"), e)
    for l, url in ai_news.lines([l for l in lines if l not in came]):     # 🤖 what the scan kept (ai_news.py)
        lines.append(l)
        opens[l] = android.cmd_open_url(url)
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
              {"to": forward.PARTNER} if l == weather_line else {"open": opens[l]} if opens.get(l) else {})
             for l in lines + status]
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
                  _state: dict | None = None, calendars: dict | None = None, **digest):
    """The summary the owner gets on weekday mornings, once, as soon as a quiet
    time ends (quiet.py; Shabbat: at tzeit, see shabbat.py). Runs from a clock rule
    every few minutes; if the phone was off at the time, it runs at the first
    check after. Weather is tomorrow's. No quiet times set: it never runs.
    With email = true, the mail is what came in during it (from Friday's candle lighting), and with
    calendars, its first page is what's on tomorrow, instead of the 🌆 evening card (tomorrow.py; owner,
    2026-12-20 and 2026-12-29)."""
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
    place = (lat, lon) if lat is not None and lon is not None else location.get()
    began = shabbat.candle_lighting(now.date() - timedelta(days=1), *place) if place else out - timedelta(hours=26)
    notification_digest(event, **{"title": "🌙 Shavua tov", "weather_tomorrow": True, "email_from": began,
                                  "first": _tomorrow_page(calendars or {}, now), **digest})


def _tomorrow_page(calendars: dict, now: datetime) -> tuple[str, str] | None:
    """Tomorrow as one page of the 🌙 summary, and its tap; None with no calendars, or if the 🌆 card told it.
    No assistant here (this waits on the main loop): changes come from the summary's own look at the mail."""
    cals = {k: v for k, v in calendars.items() if isinstance(v, int)}
    day = now.date() + timedelta(days=1)
    if not cals or tomorrow.told(day):
        return None
    rows = tomorrow.events(day, cals)
    if rows is not None:
        tomorrow.mark_told(day)
    return "\n".join([f"📅 Tomorrow, {day:%a %d/%m}", *tomorrow.lines(day, rows, ltr=dg.LTR)]), plans.tomorrow_tap(day, rows)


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
    buttons = [("📦 Post office app", android.cmd_open_app(parcels.APP)),
               ("📅 Add last day", cards.calendar_add_cmd(
                   f"📦 Last day to collect parcel ({p['branch']})", f"{last.isoformat()}T09:00", 15,
                   p["address"], f"Parcel {p['id']} at {p['branch']}. Estimated: check the post office app.",
                   calendar="Personal"))]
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
    chat_cards._clear(event)                     # its card is up, and comes back: the text is marked read
