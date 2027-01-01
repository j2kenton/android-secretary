"""Thin wrappers around Termux:API and Android's `am`, so rules never shell out directly.

Everything here runs natively in Termux (not in the proot distro), which is
where the daemon lives. Each call has a timeout: Termux:API can hang when a
permission is missing.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import urllib.parse
import subprocess
import threading
import time
import logging

from .paths import VAR, TESTING, write_atomic
from . import apps, taps

log = logging.getLogger(__name__)

PREFIX = os.environ.get("PREFIX", "/data/data/com.termux/files/usr")
BIN = os.path.join(PREFIX, "bin")


class AndroidError(RuntimeError):
    pass


def _run(args: list[str], timeout: float = 30) -> str:
    if TESTING:                            # tests never reach the live phone: they patch what they need
        raise AndroidError(f"{args[0]}: not run under tests")
    try:
        out = subprocess.run(
            [os.path.join(BIN, args[0]), *args[1:]],
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired as e:
        raise AndroidError(f"{args[0]} timed out after {timeout}s") from e
    if out.returncode != 0:
        raise AndroidError(f"{args[0]} exited {out.returncode}: {out.stderr.strip()[:300]}")
    return out.stdout


def _json(args: list[str], timeout: float = 30):
    raw = _run(args, timeout)
    data = json.loads(raw) if raw.strip() else []
    if isinstance(data, dict) and "error" in data:
        raise AndroidError(f"{args[0]}: {data['error']}")
    return data


# ---- reading -------------------------------------------------------------

def sms_inbox(limit: int = 20) -> list[dict]:
    """Newest-first inbox messages: _id, number, sender (contact name), body, received."""
    return _json(["termux-sms-list", "-t", "inbox", "-l", str(limit)])


def contacts() -> dict[str, str]:
    """Contact name -> number (needs Termux:API's contacts permission)."""
    return {c.get("name", ""): c.get("number", "") for c in _json(["termux-contact-list"], timeout=60)}


_CONTACT_NAMES: dict = {"at": 0.0, "names": set()}


def contact_names(max_age: float = 3600) -> set[str]:
    """The names saved in the phone's contacts, lower-case (read at most once an
    hour; empty if they can't be read, and under tests, which mustn't depend on
    who is in this phone's contacts)."""
    import time
    if TESTING:
        return set()
    if time.time() - _CONTACT_NAMES["at"] > max_age:
        try:
            names = {n.strip().lower() for n in contacts() if n.strip()}
        except Exception:                      # never stop triage over this
            names = _CONTACT_NAMES["names"]
        _CONTACT_NAMES.update(at=time.time(), names=names)
    return _CONTACT_NAMES["names"]


def notifications() -> list[dict]:
    """Current notifications: id, key, packageName, title, content, when, ongoing."""
    return _json(["termux-notification-list"])


def media_keys() -> set[str]:
    """Keys of media players' notifications (a video or podcast's play/pause
    controls). termux-notification-list can't tell them apart, and a paused
    player isn't 'ongoing', so ask Android which ones are category=transport.
    Empty if adb isn't reachable."""
    out = adb_output("dumpsys notification --noredact | grep 'category=transport' || true")
    return set(re.findall(r"key=(\S+?): Notification\(", out or ""))


def battery() -> dict:
    return _json(["termux-battery-status"])


# ---- acting --------------------------------------------------------------

def open_app(package: str, activity: str | None = None) -> None:
    """Bring an app to the foreground (Termux needs 'display over other apps')."""
    if activity:
        target = ["-n", f"{package}/{activity}"]
    else:
        target = ["-a", "android.intent.action.MAIN",
                  "-c", "android.intent.category.LAUNCHER", "-p", package]
    _run(["am", "start", "--user", "0", *target])


def notify(title: str, content: str, *, notif_id: str | None = None,
           on_tap: str | None = None, buttons: list[tuple[str, str]] = (),
           priority: str = "high", vibrate: str | None = None, alert_once: bool = False,
           on_delete: str | None = None, icon: str | None = None) -> None:
    """Post a notification. `icon`: its small icon, one of Termux:API's (none: its usual one). `on_delete`: a shell command run when the owner swipes it away (or clears all). `on_tap` and each button's command are shell
    commands Termux runs only when the owner taps them (max 3 buttons). Every card can be tapped (owner,
    2026-12-14): one with nothing better to open shows its whole text."""
    # Android trims single-line content to two lines even when expanded; with a
    # line break it shows the whole text when the card is opened.
    if "\n" not in content:
        content += "\n\u200e"
    args = ["termux-notification", "--title", title, "--content", content,
            "--priority", priority]
    if notif_id:
        args += ["--id", notif_id]
    if not on_tap:
        log.info("card without a place to open, its text on a tap: %s %s", notif_id or "-", title[:50])
        on_tap = cmd_show_text(title, content)
    if notif_id:                                 # what the owner does with it, for the weekly ideas (taps.py)
        on_tap = taps.logged(on_tap, notif_id, title, "open")
        buttons = [(label, taps.logged(command, notif_id, title, "button", label)) for label, command in buttons]
        args += ["--on-delete", taps.logged(on_delete, notif_id, title, "swipe")]
    elif on_delete:
        args += ["--on-delete", on_delete]
    args += ["--action", on_tap]
    if vibrate:
        args += ["--vibrate", vibrate]
    if alert_once:                               # an update to a card that's up: no sound, no buzz
        args += ["--alert-once"]
    if icon:
        args += ["--icon", icon]
    for i, (label, command) in enumerate(buttons[:3], start=1):
        args += [f"--button{i}", label, f"--button{i}-action", command]
    _run(args)


# ---- other apps' notifications (needs adb: Wireless debugging) ----

# adb lives in the proot distro. It uses whatever device adb already has; else it
# reconnects to the last one that worked (var/adb-serial: Wireless debugging's
# ip:port, which changes when debugging is toggled or the phone restarts), or to
# 127.0.0.1:5555 if adbd was put on a fixed port with `adb tcpip 5555`.
PROOT_DISTRO = os.path.join(BIN, "proot-distro")
ADB_SERIAL_FILE = str(VAR / "adb-serial")


def in_use() -> bool | None:
    """Is the owner using the phone: screen on and not locked? None if adb isn't
    reachable (callers then keep the slower, screen-off pace)."""
    out = adb_output("dumpsys power | grep -m1 'mWakefulness='; "
                     "dumpsys window policy | grep -m1 -E '^ *showing='", timeout=10)
    if out is None:
        return None
    awake = "mWakefulness=Awake" in out
    locked = re.search(r"^\s*showing=true", out, re.M) is not None
    return awake and not locked


def adb_shell(command: str, timeout: float = 30) -> bool:
    """Run a shell command on the phone as adb's shell user. False if adb isn't reachable."""
    return adb_output(command, timeout) is not None


def adb_output(command: str, timeout: float = 30) -> str | None:
    """Like adb_shell, but returns the command's output (None if adb isn't reachable or it failed).
    Under tests adb is never reachable, so they never reach the live phone; tests that need an
    answer patch this function."""
    if TESTING:
        return None
    first = "adb devices | awk 'NR>1 && $2==\"device\" {print $1; exit}'"
    script = f"""
S=$({first})
if [ -z "$S" ]; then
  for c in $(cat {shlex.quote(ADB_SERIAL_FILE)} 2>/dev/null) 127.0.0.1:5555; do
    adb connect "$c" >/dev/null 2>&1
  done
  # Just connected, the phone shows as "authorizing" or "offline" for a moment (each call starts adb afresh, as
  # proot ends it after each one): wait up to 3s for it to be ready rather than fail (2026-12-14).
  for i in 1 2 3 4 5 6; do
    S=$({first})
    [ -n "$S" ] && break
    adb devices | grep -qE "[[:space:]](authorizing|offline|connecting)$" || break
    sleep 0.5
  done
fi
[ -n "$S" ] || exit 3
echo "$S" > {shlex.quote(ADB_SERIAL_FILE)}
adb -s "$S" shell {shlex.quote(command)}
"""
    try:
        out = subprocess.run([PROOT_DISTRO, "login", "ubuntu", "--", "bash", "-c", script],
                             capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None
    if out.returncode == 3:                   # no device at all: the connection dropped
        heal_adb()
    # adb's own failures go to stderr ("error: device offline"); stdout is the
    # command's output, which can say "error" (a notification's text) and is fine.
    if out.returncode != 0 or re.search(r"^(adb: )?error", out.stderr, re.M | re.I):
        return None
    return out.stdout


HEAL_EVERY = 600                              # seconds between tries
_healing = {"last": -HEAL_EVERY, "busy": False}
_heal_lock = threading.Lock()


def heal_adb() -> bool:
    """adb dropped while Wireless debugging is still on (2026-12-11: down for hours, and the plain
    `adb connect` above never got it back): the full reconnect, in the background, at most every
    HEAL_EVERY seconds. Changes no phone setting; if Wireless debugging is off it just finds nothing.
    True if a try was started."""
    if TESTING:
        return False
    with _heal_lock:
        now = time.monotonic()
        if _healing["busy"] or now - _healing["last"] < HEAL_EVERY:
            return False
        _healing.update(last=now, busy=True)

    def run():
        try:
            serial = adb_reconnect(scan=False)
            if serial:
                log.info("adb had dropped; reconnected (%s)", serial)
            else:
                log.info("adb is down and didn't reconnect: is the phone on Wi-Fi with Wireless debugging on? (next try in %d min)",
                         HEAL_EVERY // 60)
        finally:
            _healing["busy"] = False

    threading.Thread(target=run, name="adb-heal", daemon=True).start()
    return True


# ---- reconnecting adb after a reboot ----
# A reboot turns Wireless debugging off and forgets `adb tcpip 5555`; the pairing
# itself survives. Once the owner turns Wireless debugging back on, its new port
# is found over mDNS (or, failing that, by trying the local ports Android picks it
# from), and adbd is put back on the fixed port 5555 so it stays reachable until
# the next reboot. Nothing is accepted or paired here: a phone that was never
# paired (SETUP.md step 5) just isn't found.

ADB_FIXED = "127.0.0.1:5555"


def _proot_bash(script: str, timeout: float) -> str | None:
    """Run `script` with bash in the proot distro (where adb lives); its stdout, or None."""
    if TESTING:                            # never the live phone's adb from the tests
        return None
    try:
        out = subprocess.run([PROOT_DISTRO, "login", "ubuntu", "--", "bash", "-c", script],
                             capture_output=True, text=True, timeout=timeout)
    except (subprocess.TimeoutExpired, OSError):
        return None
    return out.stdout if out.returncode == 0 else None


def wifi_ip() -> str | None:
    """This phone's address on Wi-Fi (no packets are sent), or None."""
    import socket
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
    except OSError:
        return None
    return None if ip.startswith("127.") else ip


def open_local_ports(lo: int = 30000, hi: int = 50000) -> list[str]:
    """host:port for each port in [lo, hi) open on this phone, on 127.0.0.1 or its
    Wi-Fi address (Wireless debugging picks its port from this range, and some
    phones listen on Wi-Fi only)."""
    import socket
    from concurrent.futures import ThreadPoolExecutor

    hosts = ["127.0.0.1"] + [ip for ip in [wifi_ip()] if ip]
    targets = [(h, p) for h in hosts for p in range(lo, hi)]

    def is_open(t: tuple[str, int]) -> bool:
        with socket.socket() as s:
            s.settimeout(0.3)
            return s.connect_ex(t) == 0
    with ThreadPoolExecutor(max_workers=64) as ex:
        return [f"{h}:{p}" for (h, p), ok in zip(targets, ex.map(is_open, targets)) if ok]


def _reconnect_script(targets: list[str], fixed_port: bool) -> str:
    serial_file = shlex.quote(ADB_SERIAL_FILE)
    candidates = " ".join(shlex.quote(t) for t in targets)     # (no nested quotes: Python 3.11)
    return f"""
first() {{ L=$(adb devices | awk 'NR>1 && $2=="device" {{print $1}}')
  echo "$L" | grep -xF {ADB_FIXED} || echo "$L" | head -n 1; }}
# A failed try is dropped again, so it doesn't linger as an "offline" device.
try() {{ timeout 8 adb connect "$1" 2>&1 | grep -q '^connected\\|already connected' && return
  adb disconnect "$1" >/dev/null 2>&1; return 1; }}
S=$(first)
if [ -z "$S" ]; then
  for c in $(cat {serial_file} 2>/dev/null) {ADB_FIXED}; do try "$c"; done; S=$(first)
fi
if [ -z "$S" ]; then
  for c in $(timeout 10 adb mdns services 2>/dev/null | awk '/_adb-tls-connect/ {{print $NF}}'); do
    try "127.0.0.1:${{c##*:}}" || try "$c"
  done; S=$(first)
fi
if [ -z "$S" ]; then
  for c in {candidates}; do try "$c" && break; done; S=$(first)
fi
[ -n "$S" ] || exit 3
if [ {int(fixed_port)} = 1 ] && [ "$S" != {ADB_FIXED} ]; then
  adb -s "$S" tcpip 5555 >/dev/null 2>&1 && sleep 3
  for i in 1 2 3 4 5; do try {ADB_FIXED} && break; sleep 2; done
  T=$(first); [ "$T" = {ADB_FIXED} ] && S=$T
fi
echo "$S" > {serial_file}
echo "$S"
"""


def adb_reconnect(scan: bool = True, fixed_port: bool = True) -> str | None:
    """Connect adb to this phone if it can be: an existing connection, the last
    serial that worked, the fixed port, then Wireless debugging's port (mDNS,
    then, if `scan`, a scan of local ports). With `fixed_port`, then moves adbd
    to 127.0.0.1:5555. Returns the serial, or None (Wireless debugging is off,
    or this phone was never paired)."""
    out = _proot_bash(_reconnect_script([], fixed_port), timeout=120)
    if out is None and scan:
        out = _proot_bash(_reconnect_script(open_local_ports(), fixed_port), timeout=300)
    return (out or "").strip() or None


def cmd_open_dev_settings() -> str:
    """Open Developer options, where Wireless debugging is (opens it, never changes it)."""
    return f"{BIN}/am start --user 0 -a android.settings.APPLICATION_DEVELOPMENT_SETTINGS"


# Tasker profile "Intent Received: phoneautomations.MARK_READ" runs AutoNotification
# Actions with Button Text Filter %button, Package Name Filter %app, Title Filter %chat.
MARK_READ_BUTTON = {p: a.mark_read for a in apps.APPS.values() if a.mark_read for p in a.packages}


def chat_filter(title: str) -> str:
    """A title filter for AutoNotification: the chat name as it appears in the
    notification title (direction marks dropped, nothing else changed), cut at
    the first character a filter might read as a pattern."""
    t = re.sub("[\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", title)
    t = t.split(": ", 1)[0].lstrip("()[]{}*+?|^$\\. ")     # "+97253…": a number's "+"
    return re.split(r"[()\[\]{}*+?|^$\\.]", t, maxsplit=1)[0].strip()


EXTRA_FIELDS = ("subText", "summaryText", "infoText", "conversationTitle", "bigText")


def notification_extras(key: str) -> dict[str, str]:
    """The extra text of the live notification `key` (dumpsys, via adb):
    {field: value} for the EXTRA_FIELDS that are set (e.g. a forum post's
    community or company in subText, the whole post in bigText). Empty if adb
    isn't reachable or the notification is gone."""
    out = adb_output("dumpsys notification --noredact") if key else None
    if not out:
        return {}
    head = key.split("\n", 1)[0]
    found, inside, field = {}, False, None
    for line in out.splitlines():
        if "NotificationRecord(" in line:
            if found or inside:
                break
            inside = f"key={head}" in line and (head.endswith("=") or f"key={key}" in line)
            continue
        if not inside:
            continue
        m = re.match(r"\s*android\.(\w+)=(?:String|SpannableString) \((.*)$", line)
        if m:
            field = m[1] if m[1] in EXTRA_FIELDS else None
            if field:
                found[field] = m[2]
            continue
        if line[:1].isspace():                 # dumpsys indents fields; a value's own lines aren't
            field = None
        elif field:
            found[field] += "\n" + line.strip()
    return {k: v[:-1].strip() if v.endswith(")") else v.strip() for k, v in found.items() if v.strip(") ")}


def notification_actions(key: str) -> list[str] | None:
    """The button labels of the live notification `key` (dumpsys, via adb);
    None if adb isn't reachable or the notification isn't there."""
    out = adb_output("dumpsys notification --noredact")
    if out is None:
        return None
    head = key.split("\n", 1)[0]
    labels, inside, found = [], False, False
    for line in out.splitlines():
        if "NotificationRecord(" in line:
            if found:
                break
            inside = f"key={head}" in line and (head.endswith("=") or f"key={key}" in line)
            found = inside
            continue
        if inside:
            m = re.match(r'\s*\[\d+\] "(.*)" ->', line)
            if m:
                labels.append(m[1])
    return labels if found else None


_CLEARED: dict[str, float] = {}      # chat filter -> when the secretary itself asked Tasker to clear it


def _cleared(chat: str) -> None:
    now = time.time()
    for k in [k for k, t in _CLEARED.items() if now - t > 300]:
        del _CLEARED[k]
    _CLEARED[chat] = now


def cleared_by_us(title: str, within: float = 120) -> bool:
    """Did the secretary itself just mark this chat read or dismiss it (so its notification leaving the shade
    wasn't the owner tapping it)?"""
    chat = chat_filter(title)
    return any(time.time() - t < within and (chat.startswith(k) or k.startswith(chat))
               for k, t in _CLEARED.items() if k and chat)


def dismiss(package: str, title: str, key: str = "") -> bool:
    """Ask Tasker/AutoNotification to cancel another app's notification, as a
    swipe would (the chat stays unread; the app posts afresh for the next
    message, unlike a snooze). Tasker profile "Intent Received:
    phoneautomations.DISMISS" runs AutoNotification Cancel with Package Name
    Filter %app and Title Filter %chat (set up and tested 2026-11-14). Never
    sent without a usable title: an empty filter would cancel all of that app's
    notifications. Returns whether a request was sent."""
    chat = chat_filter(title)
    if not package or len(chat) < 3:
        return False
    _cleared(chat)
    _run(["am", "broadcast", "--user", "0", "-a", "phoneautomations.DISMISS",
          "--es", "app", package, "--es", "chat", chat, "--es", "key", key])
    return True


def mark_read(package: str, title: str, key: str = "") -> bool:
    """Ask Tasker/AutoNotification to press the notification's own "Mark as read"
    (the chat is marked read in the app, and the notification goes). Only sent
    when that notification really has the button (WhatsApp's summary copy and
    some channels don't; AutoNotification would just post an error). Returns
    whether a request was sent; the caller checks the notification is gone."""
    button, chat = MARK_READ_BUTTON.get(package), chat_filter(title)
    if not button or len(chat) < 3:
        return False
    if key:
        actions = notification_actions(key)
        if actions is not None:
            match = next((a for a in actions if a.strip().lower() == button.lower()), None)
            if not match:                  # says which it has: another wording would show here
                log.info("no \"%s\" button on this %s notification (it has: %s)", button, package,
                         ", ".join(a.strip()[:20] for a in actions[:4]) or "none")
                return False
            button = match
    _cleared(chat)
    _run(["am", "broadcast", "--user", "0", "-a", "phoneautomations.MARK_READ",
          "--es", "app", package, "--es", "chat", chat, "--es", "button", button])
    return True


def mark_read_pinned(package: str, chat: str, key: str) -> bool:
    """Telegram's "<chat> pinned "…"" notice has no title, so the title filter
    above can't find it. Tasker's second profile, "Intent Received:
    phoneautomations.MARK_READ_TEXT", presses its "Mark as read" with Text Filter
    %text = '<chat> pinned' instead (README, Mark as read). Only sent when the
    chat's name survives chat_filter whole, so the filter can't be a stub that
    matches other chats. Returns whether a request was sent."""
    button = MARK_READ_BUTTON.get(package)
    if not button or not chat or len(chat) < 3 or chat_filter(chat) != chat:
        return False
    actions = notification_actions(key)
    if actions is not None:
        match = next((a for a in actions if a.strip().lower() == button.lower()), None)
        if not match:
            return False
        button = match
    _cleared(chat_filter(chat))
    _run(["am", "broadcast", "--user", "0", "-a", "phoneautomations.MARK_READ_TEXT",
          "--es", "app", package, "--es", "text", f"{chat} pinned", "--es", "button", button])
    return True


# Never snoozed: Android keeps a snoozed key snoozed when the app updates it,
# and snoozing a group summary snoozes every notification under it, so a chat's
# later messages would vanish unseen and stay unread (2026-11-14, twice).
NEVER_SNOOZE = apps.packages("snooze", False)


def snooze(key: str, hours: float = 24 * 7) -> bool:
    """Hide another app's notification (by its key) from the shade. Android has no
    shell 'dismiss' or 'mark as read' for other apps; snoozing is the closest.
    Refused (False) for messaging apps, see NEVER_SNOOZE."""
    if key.split("|")[1:2] and key.split("|")[1] in NEVER_SNOOZE:
        return False
    return adb_shell(f"cmd notification snooze --for {int(hours * 3600_000)} {shlex.quote(key)}")


# ---- shell commands for notification taps (run later, by Termux) ----------

LAUNCHERS_FILE = os.path.join(os.path.dirname(ADB_SERIAL_FILE), "launchers.json")
# Known launch screens; others are looked up once via adb and remembered.
LAUNCHERS = {"com.anthropic.claude": "com.anthropic.claude/.mainactivity.MainActivity",
             "com.sec.android.daemonapp": "com.sec.android.daemonapp/com.samsung.android.weather.app.AppLauncherActivity",
             **{p: a.launcher for a in apps.APPS.values() if a.launcher for p in a.packages}}


PACKAGES_FILE = os.path.join(os.path.dirname(ADB_SERIAL_FILE), "packages.json")


def installed_packages(max_age: float = 86400) -> list[str]:
    """The installed apps' package names, read at most once a day. [] if unknown."""
    import time
    try:
        if time.time() - os.path.getmtime(PACKAGES_FILE) < max_age:
            return json.loads(open(PACKAGES_FILE, encoding="utf-8").read())
    except (OSError, ValueError):
        pass
    try:                                      # from Termux itself: over adb the list comes back empty
        out = subprocess.run(["/system/bin/cmd", "package", "list", "packages"], capture_output=True,
                             text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        out = ""
    names = sorted(l.split(":", 1)[1].strip() for l in (out or "").splitlines() if l.startswith("package:"))
    if names:
        write_atomic(PACKAGES_FILE, json.dumps(names))
    return names


def launcher(package: str) -> str | None:
    """An app's launch activity ("pkg/.Activity"). Termux can't see every app by
    package name (Android's package visibility), so `am start -p` fails for some
    (Claude); naming the activity works."""
    if package in LAUNCHERS:
        return LAUNCHERS[package]
    try:
        cache = json.loads(open(LAUNCHERS_FILE, encoding="utf-8").read())
    except (OSError, ValueError):
        cache = {}
    if package not in cache:
        out = adb_output("cmd package resolve-activity --brief -a android.intent.action.MAIN "
                         f"-c android.intent.category.LAUNCHER {shlex.quote(package)}")
        last = (out or "").strip().splitlines()[-1:] or [""]
        if "/" not in last[0]:
            return None                           # not resolvable now; don't cache a miss
        cache[package] = last[0].strip()
        write_atomic(LAUNCHERS_FILE, json.dumps(cache))
    return cache[package]


def cmd_open_app(package: str) -> str:
    component = launcher(package)
    if component:
        return f"{BIN}/am start --user 0 -n {shlex.quote(component)}"
    return (f"{BIN}/am start --user 0 -a android.intent.action.MAIN "
            f"-c android.intent.category.LAUNCHER -p {shlex.quote(package)}")


def cmd_ask_claude(prompt: str, session: str = "claude") -> str:
    """Type `prompt` into the assistant running in Termux's tmux
    session `session` (not sent: the owner reads it and presses Enter), then
    bring Termux up. If that session isn't running, another assistant's that is;
    with none, a toast says so. "=name:" is the exact session: without the
    colon tmux looks for a pane of that name and finds nothing (2026-12-25)."""
    sock = f"$(ls -d {PREFIX}/var/run/tmux-*/default 2>/dev/null | head -n 1)"
    prompt = re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", prompt)  # paste one line without terminal control keys
    first = session.strip("=:")
    names = [first] + [s for s in ("claude", "agy", "codex") if s != first]
    typed = " || ".join(f"{BIN}/tmux -S {sock} send-keys -t {shlex.quote(f'={s}:')} -l {shlex.quote(prompt)} 2>/dev/null"
                        for s in names)
    return (f"{typed} || {BIN}/termux-toast 'No assistant session is open in Termux: nothing was asked'; "
            f"{BIN}/am start --user 0 -n com.termux/.app.TermuxActivity")


def cmd_ask_assistant(prompt: str) -> str:
    from . import assistant
    try:
        return cmd_ask_claude(prompt, "=" + assistant.settings().provider)
    except assistant.AssistantError:
        return f"{BIN}/termux-toast 'Fix the assistant settings in private.toml'"


def cmd_open_url(url: str) -> str:
    return f"{BIN}/termux-open-url {shlex.quote(url)}"


def cmd_open_sms_thread(number: str) -> str:
    return (f"{BIN}/am start --user 0 -a android.intent.action.SENDTO "
            f"-d {shlex.quote('smsto:' + number)}")


GOOGLE_CALENDAR = "com.google.android.calendar"


def cmd_calendar_at(begin_ms: int, app: str | None = GOOGLE_CALENDAR) -> str:
    """Open the calendar at a time (the day of an event just added or moved), to see it's right."""
    generic = f"{BIN}/am start --user 0 -a android.intent.action.VIEW -d content://com.android.calendar/time/{int(begin_ms)}"
    if not app:
        return generic
    return (f'out=$({generic} -p {shlex.quote(app)} 2>&1); '
            f'case "$out" in *Error*) {generic};; esac')


def cmd_calendar_insert(title: str, begin_ms: int, end_ms: int, location: str = "",
                        description: str = "", app: str | None = GOOGLE_CALENDAR) -> str:
    """Open a calendar app's 'new event' screen, prefilled; the owner taps Save.

    Tries `app` (Google Calendar by default) and falls back to whichever
    calendar app Android picks if that one isn't installed.
    """
    parts = [f"{BIN}/am start --user 0 -a android.intent.action.INSERT",
             # Google Calendar only accepts the insert when the type is explicit.
             "-d content://com.android.calendar/events -t vnd.android.cursor.dir/event",
             f"--el beginTime {begin_ms} --el endTime {end_ms}",
             f"--es title {shlex.quote(title)}"]
    if location:
        parts.append(f"--es eventLocation {shlex.quote(location)}")
    if description:
        parts.append(f"--es description {shlex.quote(description)}")
    generic = " ".join(parts)
    if not app:
        return generic
    # `am` reports a missing app as "Error: ..." without a reliable exit code.
    return (f'out=$({generic} -p {shlex.quote(app)} 2>&1); '
            f'case "$out" in *Error*) {generic};; esac')


def cmd_send_sms(number: str, text: str) -> str:
    return f"{BIN}/termux-sms-send -n {shlex.quote(number)} {shlex.quote(text)}"


def _same_number(a: str, b: str) -> bool:
    da, db = re.sub(r"\D", "", a or ""), re.sub(r"\D", "", b or "")
    return bool(da) and bool(db) and da[-9:] == db[-9:]


def send_sms_checked(number: str, text: str, wait: float = 15, _sleep=None) -> bool:
    """Send, then look for it in the phone's sent messages: only that counts as
    sent (a tap could say "Sent" while Android was still asking Termux:API for
    the Phone permission, and nothing went)."""
    import time
    sleep = _sleep or time.sleep
    started = time.time()
    try:
        _run(["termux-sms-send", "-n", number, text], timeout=30)
    except AndroidError:
        pass                                   # the Sent folder decides
    while True:
        try:
            sent = _json(["termux-sms-list", "-t", "sent", "-l", "5"]) or []
        except AndroidError:
            sent = []
        for m in sent:
            if m.get("body", "").strip() == text.strip() and _same_number(m.get("number") or m.get("address", ""), number):
                return True
        if time.time() - started > wait:
            return False
        sleep(2)


def cmd_send_sms_checked(number: str, text: str, notif_id: str) -> str:
    """A tap that sends, checks it went, and only then removes the card (else
    Messages opens with the text typed in)."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return (f"{shlex.quote(os.path.join(root, 'bin', 'automations'))} sms {shlex.quote(number)} "
            f"{shlex.quote(text)} --card {shlex.quote(notif_id)}")


def open_sms_draft(number: str, text: str) -> None:
    subprocess.run([os.path.join(BIN, "am"), "start", "--user", "0", "-a", "android.intent.action.SENDTO",
                    "-d", "smsto:" + number, "--es", "sms_body", text], capture_output=True, timeout=20)


# Dialled-abroad prefixes: 00, and Israel's carrier codes 012-019 (no Israeli
# area code starts 01, so "017 44 7970..." is a UK number dialled via 017).
INTL_PREFIX = re.compile(r"^(00|01[2-9])")


def whatsapp_number(number: str, country: str = "972") -> str:
    """'054-123 4567' / '+972 54...' / '017 44 7970...' -> international digits (what wa.me wants)."""
    digits = re.sub(r"\D", "", number)
    if number.strip().startswith("+"):
        return digits
    m = INTL_PREFIX.match(digits)
    if m:
        return digits[m.end():]
    if digits.startswith(country):
        return digits
    return country + digits.lstrip("0")


def cmd_whatsapp_reply(text: str, number: str | None = None) -> str:
    """Open WhatsApp with `text` typed in, ready for the owner to edit and send.
    With a number, straight into that chat; without (groups), WhatsApp asks which chat."""
    intl = whatsapp_number(number) if number else ""
    if not 10 <= len(intl) <= 15:          # not a number WhatsApp can take: let the owner pick the chat
        number = None
    if number:
        url = f"https://wa.me/{intl}?text={urllib.parse.quote(text)}"
        return f"{BIN}/am start --user 0 -a android.intent.action.VIEW -d {shlex.quote(url)} -p com.whatsapp"
    return (f"{BIN}/am start --user 0 -a android.intent.action.SEND -t text/plain "
            f"--es android.intent.extra.TEXT {shlex.quote(text)} -p com.whatsapp")


JIDS_FILE = os.path.join(os.path.dirname(ADB_SERIAL_FILE), "whatsapp-jids.json")


def whatsapp_jids(refresh: bool = False) -> dict[str, str]:
    """WhatsApp chat name -> chat id ("1203...@g.us" for a group), learned from
    the `shortcut=` of WhatsApp's notifications (dumpsys, via adb) and kept in
    var/whatsapp-jids.json. refresh=True reads the current notifications first."""
    try:
        known = json.loads(open(JIDS_FILE, encoding="utf-8").read())
    except (OSError, ValueError):
        known = {}
    if refresh:
        out = adb_output("dumpsys notification --noredact") or ""
        jid, wa = None, False
        for line in out.splitlines():
            if "NotificationRecord(" in line:
                jid, wa = None, "pkg=com.whatsapp " in line
            # A chat notification's tag holds a line break, so its header (and the
            # shortcut) continues on the next line: look on every line of the record.
            m = wa and re.search(r"shortcut=([\w.@-]+@(?:g\.us|s\.whatsapp\.net|newsletter))", line)
            if m:
                jid = m[1]
            t = re.search(r"android\.(?:conversationTitle|title)=String \((.*)\)\s*$", line)
            if jid and t:
                name = re.sub("[\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", t[1]).replace("׳", "'").strip()
                if jid.endswith("@g.us") and ": " in name:
                    name = name.split(": ", 1)[0].strip()      # "Group: Sender" -> group
                name = re.sub(r"\s*\(\d+ (?:new )?messages?\)$", "", name)
                if name and name != "WhatsApp":         # the app's summary copy names no chat
                    known[name] = jid
        write_atomic(JIDS_FILE, json.dumps(known, ensure_ascii=False, indent=1))
    return known


def jid_for(name: str, *, exact: bool = False) -> str | None:
    """Find a chat by name, with an optional partial match."""
    known = whatsapp_jids()
    n = re.sub("[\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", name).replace("׳", "'").strip()
    jid = known.get(n)
    if jid or exact:
        return jid
    return next((j for k, j in known.items() if n and n in k), None)


def cmd_open_whatsapp_number(number: str) -> str | None:
    """Open a person's WhatsApp chat by phone number (their notifications don't
    carry a chat id, unlike groups'). None if it isn't a usable number."""
    intl = whatsapp_number(number) if number else ""
    if not 10 <= len(intl) <= 15:
        return None
    return f"{BIN}/am start --user 0 -a android.intent.action.VIEW -d {shlex.quote('https://wa.me/' + intl)} -p com.whatsapp"


def cmd_open_whatsapp_chat(jid: str | None) -> str:
    """Open a WhatsApp chat (group, contact) by its id; WhatsApp itself if unknown."""
    if not jid:
        return cmd_open_app("com.whatsapp")
    return (f"{BIN}/am start --user 0 -a android.intent.action.VIEW -n com.whatsapp/.Conversation "
            f"--es jid {shlex.quote(jid)}")


def cmd_open_in(url: str, package: str = "") -> str:
    """Open a link in this app (a browser), so a site with its own app (Meta's) isn't taken by it."""
    if not package:
        return cmd_open_url(url)
    return f"{BIN}/am start --user 0 -a android.intent.action.VIEW -d {shlex.quote(url)} -p {shlex.quote(package)}"


POPUP_MAX = 6000                       # a command carries the text twice, and Termux:API takes 64 KB at most
COPY, DISMISS = "📋 Copy", "✖️ Dismiss"


def cmd_show_text(title: str, text: str) -> str:
    """The whole of a card's text in a pop-up (a card shows only so much), with Copy and Dismiss under it (owner,
    2027-01-01: "Instead of 'yes,' we should say 'copy'"). The buttons of Termux's confirm dialog are always Yes
    and No; its sheet, which slides up from the bottom, takes our own words, so the text is its first row (a sheet
    has no title) and those two are the rest. A tap on the text, outside it, or Back closes it, like Dismiss."""
    body = text.strip().rstrip("\n \u200e")
    if len(body) > POPUP_MAX:
        body = body[:POPUP_MAX] + "…"
    rows = ",".join(r.replace(",", "\\,") for r in (f"{title[:80]}\n\n{body}", COPY, DISMISS))   # commas part the rows
    return (f"case \"$({BIN}/termux-dialog sheet -v {shlex.quote(rows)})\" in "
            f"*'\"{COPY}\"'*) {cmd_copy(body)};; esac")


def cmd_copy(text: str) -> str:
    return f"{BIN}/termux-clipboard-set {shlex.quote(text)} && {BIN}/termux-toast Copied"


def cmd_remove_notification(notif_id: str) -> str:
    return f"{BIN}/termux-notification-remove {shlex.quote(notif_id)}"


def cmd_toast(text: str) -> str:
    return f"{BIN}/termux-toast {shlex.quote(text)}"


def remove(notif_id: str) -> None:
    """Remove one of our own cards."""
    _run(["termux-notification-remove", notif_id])


def vibrate(ms: int = 400) -> None:
    _run(["termux-vibrate", "-d", str(ms), "-f"])


def toast(text: str) -> None:
    _run(["termux-toast", text])
