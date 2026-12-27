"""The simple actions: open an app, a plain notification, a reply, alert or
calendar card, a buzz or a toast, the weather card, and noting the day's first arrival.
"""

from __future__ import annotations

import logging
import shlex
from datetime import datetime

from .. import android
from .. import digest as dg
from .. import weather as wx
from .. import extract as ext
from .. import calendars as cal
from . import cards

log = logging.getLogger("automations")


def open_app(event, package: str, activity: str | None = None,
             fallback_title: str = "Open app", **_):
    """Open an app. If Android refuses, post a notification that opens it on tap."""
    try:
        android.open_app(package, activity)
    except android.AndroidError as e:
        log.warning("open_app %s failed (%s); posting a tap-to-open notification", package, e)
        tap = f"am start --user 0 -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -p {package}"
        android.notify(cards._fmt(fallback_title, event), cards._fmt("{body}", event), on_tap=tap)


def notify(event, title: str, content: str = "{body}", on_tap: str | None = None, **_):
    android.notify(cards._fmt(title, event), cards._fmt(content, event), on_tap=on_tap)


def reply_card(event, title: str = "{contact}", content: str = "{body}",
               replies: list[dict] = (), open_chat_label: str = "💬 Reply",
               extract: str | None = None, fallback_title: str | None = None, **_):
    """Notification for an incoming SMS with one-tap replies.

    Tapping the notification (or the open-chat button) opens the conversation.
    Each reply button texts the sender its fixed message - only when tapped -
    then clears the notification and confirms with a toast.

        { type = "reply_card", replies = [{ label = "✅ Done", text = "Done!" }] }

    `extract` names an extractor (extract.EXTRACTORS) whose fields the title
    may use; if it finds nothing, `fallback_title` is used instead.
    """
    event, matched = cards._enrich(event, extract)
    title = cards._pick(title, fallback_title, event, matched)
    number = event.get("number", "")
    notif_id = f"reply-{event['id']}"
    buttons = []
    for reply in list(replies)[:2]:
        text = cards._fmt(reply["text"], event)
        if event.get("test") or not number:
            command = android.cmd_toast(f"Test only: would text {text!r}")
        else:
            command = android.cmd_send_sms_checked(number, text, notif_id)   # "Sent" only once it's in Sent
        buttons.append((reply["label"], command))
    open_chat = android.cmd_open_sms_thread(number) if number else None
    if open_chat:
        buttons.append((open_chat_label, open_chat))
    android.notify(title, cards._fmt(content, event), notif_id=notif_id,
                   on_tap=open_chat, buttons=buttons)


def alert_card(event, title: str, content: str = "{body}", extract: str | None = None,
               fallback_title: str | None = None, link_label: str = "🔗 Open link", **_):
    """High-priority card that stays until dismissed, for things that need the
    owner's attention (a declined charge, ...). If the message has a link, a
    button opens it. Nothing else happens.
    """
    event, matched = cards._enrich(event, extract)
    notif_id = f"alert-{event['id']}"
    buttons = []
    if url := ext.first_url(event.get("body", "")):
        buttons.append((link_label, f"{android.BIN}/termux-open-url {shlex.quote(url)}"))
    number = event.get("number") or ""
    tap = android.cmd_open_sms_thread(number) if number and event.get("source") == "sms" else None
    android.notify(cards._pick(title, fallback_title, event, matched), cards._fmt(content, event),
                   notif_id=notif_id, buttons=buttons, priority="max", vibrate="300,150,300",
                   on_tap=tap or (buttons[0][1] if buttons else None))     # the message, else its link


def calendar_card(event, _state: dict | None = None, duration_minutes: int = 30,
                  title_prefixes: dict | None = None, calendar_app: str | None = android.GOOGLE_CALENDAR,
                  now: datetime | None = None, calendars: dict | None = None, **_):
    """For a booked-appointment text: a card whose button adds it to the calendar
    (cards.calendar_add_cmd), and whose tap opens the calendar's new-event screen,
    prefilled (title, time, place, original text), to look it over first. Nothing
    is added without one of them. Skips past and cancelled
    appointments, and offers each appointment time only once, however many
    reminders arrive for it.

    title_prefixes maps a name to a prefix ({"Dana": "D"}): when the text is
    addressed to that name, the title becomes "J: ...". No match, no prefix.
    """
    body = event.get("body", "")
    sender = event.get("contact") or event.get("title") or event.get("number", "")
    appt = ext.appointment(body, sender)
    if not appt:
        log.info("calendar_card: no appointment found in %s", event["id"])
        return
    if appt.cancelled or appt.start <= (now or datetime.now()):
        log.info("calendar_card: skipping %s (%s)", event["id"],
                 "cancelled" if appt.cancelled else "in the past")
        return
    offered = _state.setdefault("offered", []) if _state is not None else []
    key = appt.start.isoformat()
    if key in offered and not event.get("test"):
        log.info("calendar_card: %s at %s already offered", appt.title, key)
        return
    offered.append(key)
    del offered[:-200]

    title = appt.title
    for name, prefix in (title_prefixes or {}).items():
        if name in body:
            title = f"{prefix}: {title}"
            break

    begin = int(appt.start.timestamp() * 1000)
    end = begin + duration_minutes * 60_000
    notif_id = f"cal-{key}"
    screen, add = ("; ".join([cmd, android.cmd_remove_notification(notif_id)]) for cmd in (
        android.cmd_calendar_insert(title, begin, end, appt.location, body, app=calendar_app),
        cards.calendar_add_cmd(title, appt.start.isoformat(timespec="minutes"), duration_minutes, appt.location, body)))
    when = appt.start.strftime("%a %d/%m %H:%M")
    found = cal.where(appt.start, appt.title, calendars) if calendars else None
    if cal.there(found):                # already in both: no card
        log.info("calendar_card: %s at %s already in %s", appt.title, key, ", ".join(found))
        return
    where = f"\n{dg.LTR}📅 {cal.note(found)}" if found else ""
    android.notify(f"📅 {title}", f"{when}" + (f" · {appt.location}" if appt.location else "") + where,
                   notif_id=notif_id, on_tap=screen,
                   buttons=[("📅 Add to calendar", add)])



WEATHER_APP = "com.sec.android.daemonapp"


def _weather_card(res: dict, forward_to: str = "") -> None:
    """Out-of-the-ordinary weather: its own card; tap (or 🌤) opens the weather
    app. forward_to (private.toml [school] forward_to, e.g. a partner): a
    "↪ Forward to …" button with the weather typed in."""
    new = list(res["new"].values())
    open_app = android.cmd_open_app(WEATHER_APP)
    when = "today" if res["day"] == datetime.now().strftime("%Y-%m-%d") else "tomorrow"
    buttons = [("🌤 Weather", open_app)]
    fwd = cards._forward_button(forward_to, f"Weather {when}: " + "; ".join(new) + f"\n{res['line']}")
    if fwd:
        buttons.append(fwd)
    cards._own_card(f"weather-{res['day']}", f"{res['line'].split()[0]} {new[0]}"[:40],
              "\n".join(dg.LTR + r for r in new[1:] + [f"{when.capitalize()}: {res['line']}"]),
              buttons, priority="default", on_tap=open_app)
    wx.mark_shown(res["day"], res["new"].keys())


def weather_watch(event, lat: float, lon: float, from_hour: int = 7, to_hour: int = 21,
                  school: dict | None = None, **_):
    """During the day: a card only for something new and significant (see weather.py)."""
    if not from_hour <= datetime.now().hour <= to_hour:
        return
    try:
        res = wx.check(lat, lon)
    except wx.WeatherError as e:
        log.warning("weather check failed: %s", e)
        return
    if res["new"]:
        _weather_card(res, (school or {}).get("forward_to", ""))



def vibrate(event, ms: int = 400, **_):
    android.vibrate(ms)


def toast(event, text: str, **_):
    android.toast(cards._fmt(text, event))


def log_event(event, **_):
    log.info("event %s", event)


def arrival_log(event, label: str = "", **_):
    """Keep the day's first arrival (a Family Link "has arrived at" notification) in var/arrivals.json.
    Nothing is shown; `bin/automations arrivals` prints the record (automations/arrivals.py)."""
    from .. import arrivals
    name = label or event.get("title", "") or "arrival"
    if arrivals.note(name, f"{event.get('title', '')}\n{event.get('body', '')}"):
        log.info("arrival noted: %s", name)
