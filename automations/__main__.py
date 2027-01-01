"""phone-automations CLI.

    python -m automations run                  # the daemon (bin/automations start runs this in tmux)
    python -m automations validate             # check rules.toml / private.toml
    python -m automations doctor               # is everything in place? (read-only)
    python -m automations replay [--limit N]   # dry-run rules over past SMS: which would have fired
    python -m automations fire RULE            # run a rule's actions now, with a sample event
    python -m automations groups [--log N]     # WhatsApp groups: profiles, open questions, what was done
    python -m automations assign GROUP PROFILE # set a group's profile (answers a question about it)
    python -m automations resolve N            # close open question N (after handling it in chat)
    python -m automations adb [--wait MIN]     # after a reboot: reconnect adb (Wireless debugging on)
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import replace
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import assistant, owner, paths
from .paths import VAR
from . import android
from .engine import Engine
from .rules import ConfigError, load

ROOT = Path(__file__).resolve().parent.parent
# VAR (var/, where state is kept) comes from paths.py


def setup_logging(to_file: bool) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if to_file:
        VAR.mkdir(exist_ok=True)
        handlers.append(RotatingFileHandler(VAR / "automations.log", maxBytes=512_000, backupCount=2))
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S")


def under_proot() -> bool:
    """Whether this process runs under proot (Ubuntu's proot-distro), not in Termux itself."""
    try:
        with open("/proc/self/status") as f:
            tracer = next((int(l.split()[1]) for l in f if l.startswith("TracerPid:")), 0)
        if not tracer:
            return False
        with open(f"/proc/{tracer}/status") as f:
            return any(l.startswith("Name:") and "proot" in l for l in f)
    except (OSError, ValueError):
        return False


CRASH_CARD = "automations-crash"


def crash_card(times: int) -> None:
    """After bin/automations serve started the daemon again: say so, once, on one card."""
    log = logging.getLogger("automations")
    log.warning("started again after it stopped unexpectedly (%d in a row)", times)
    again = "" if times == 1 else f" ({times} times in a row)"
    try:
        android.notify("⚠️ Automations restarted", f"The daemon stopped unexpectedly and started again{again}. "
                       "The reason is in var/automations.log (bin/automations logs).",
                       notif_id=CRASH_CARD, priority="default")
    except Exception as e:                  # the card is a courtesy: never stop the start for it
        log.warning("crash card not posted: %s", e)


WATCHDOG_CARD = "automations-watchdog"


def watchdog_card(var: Path = VAR) -> None:
    """After bin/watchdog found the daemon down and started it: say so, once, with how long it was
    down, since jobs that run at set times were missed meanwhile (owner, 2026-12-16)."""
    f = var / "watchdog-restart"
    try:
        fields = dict(part.split("=", 1) for part in f.read_text().split())
        f.unlink()
    except (OSError, ValueError):
        return
    log = logging.getLogger("automations")
    try:
        since, at = int(fields.get("since", 0)), int(fields["at"])
    except (KeyError, ValueError):
        return
    when = lambda t: datetime.fromtimestamp(t).strftime("%H:%M")
    if since and 0 < at - since < 7 * 86400:
        down = f"It wasn't running from about {when(since)} until {when(at)}"
        hours = (at - since) / 3600
        down += f" ({hours:.0f} hours)" if hours >= 1.5 else ""
    else:
        down = f"It wasn't running until {when(at)}"
    log.warning("started again by the watchdog: %s", down)
    try:
        android.notify("🔁 Secretary started again", f"{down}, when the watchdog started it. Checks that run at "
                       "set times, like the hourly ones, didn't run meanwhile. Notifications still in your shade "
                       "are picked up now.", notif_id=WATCHDOG_CARD, priority="default")
    except Exception as e:                  # a courtesy: never stop the start for it
        log.warning("watchdog card not posted: %s", e)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="automations")
    sub = p.add_subparsers(dest="cmd", required=True)
    rn = sub.add_parser("run")
    rn.add_argument("--after-crash", type=int, default=0, metavar="N",
                    help="set by bin/automations serve: the daemon stopped N times in a row; post a card")
    sub.add_parser("validate")
    sub.add_parser("doctor", help="is everything in place? read-only checks, each with what to do")
    sub.add_parser("assistant-provider", help="print the configured assistant CLI name")
    sub.add_parser("assistant-check", help="send a fictional text prompt to check the selected assistant")
    r = sub.add_parser("replay")
    r.add_argument("--limit", type=int, default=200)
    g = sub.add_parser("groups")
    g.add_argument("--log", type=int, default=15)
    asg = sub.add_parser("assign")
    asg.add_argument("group")
    asg.add_argument("profile", help='one profile, or several: "community,news"')
    asg.add_argument("--note", default="", help="the owner's own word on this group")
    sn = sub.add_parser("seen", help="a summary card's ✓ button: mark those lines seen")
    sn.add_argument("name")
    sn.add_argument("ids", help="comma-separated line ids")
    rm = sub.add_parser("remind", help="a card's ⏰ button: bring the card back tonight (evening) or tomorrow (morning)")
    rm.add_argument("nid")
    rm.add_argument("when", help="evening, morning, before (the evening before its day), hour, HH:MM today, or a local ISO date and time")
    sm = sub.add_parser("sms", help="a card's send button: text, check it went, then remove the card")
    sm.add_argument("number")
    sm.add_argument("text")
    sm.add_argument("--card", default="")
    ide = sub.add_parser("idea", help="a 💡 Ideas card's button: yes (build it), on, off, or no (don't suggest it again)")
    ide.add_argument("answer", choices=("yes", "no", "on", "off"))
    ide.add_argument("nid")
    cc = sub.add_parser("calcopy", help="a 📅 Copy to Family? card's button: yes (copy it) or no (never)")
    cc.add_argument("answer", choices=("yes", "no"))
    cc.add_argument("event_id", help="one event id, or several separated by commas")
    ew = sub.add_parser("edit-watch", help="after ✏️ Open with reply: keep what the owner sends next to the suggestion")
    ew.add_argument("token")
    tl = sub.add_parser("travel-left", help="from a 🚌 card's ✓ Leaving: no more cards for that trip")
    tl.add_argument("key")
    tc = sub.add_parser("travel-card", help="from a 🚌 / 🏠 card's 🔄 Live: post it again with the live arrivals")
    tc.add_argument("key")
    tc.add_argument("which", choices=("ahead", "now", "home", "delay"))
    ts = sub.add_parser("travel-snooze", help="from a 🏠 card's ⏰ 30 min: that card again then, with the bus then")
    ts.add_argument("key")
    ts.add_argument("minutes", nargs="?", type=int, default=30)
    ot = sub.add_parser("offer-times", help="from a card's 📅 Offer times: the free times into the chat (nothing sent)")
    ot.add_argument("--to", default="")
    ot.add_argument("--jid", default="")
    ot.add_argument("--he", action="store_true")
    ot.add_argument("--copy", action="store_true")
    ot.add_argument("--minutes", type=int)
    ot.add_argument("--show", action="store_true", help="just print them")
    up = sub.add_parser("update", help="from the ⬆ Updates card: update all of it, Codex or the secretary (tested, "
                                       "undone on failure), 'remind' (tomorrow), 'later', or 'check' to look now")
    up.add_argument("what", choices=("all", "codex", "secretary", "remind", "later", "check"))
    up.add_argument("version", nargs="?", default="")
    up.add_argument("--now", action="store_true", help="run here and wait (a tap starts it in the background)")
    sub.add_parser("usage", help="how much of each AI allowance is used (Claude Code, Codex, Antigravity)")
    sub.add_parser("usage-card", help="from the 🔋 card's 🔄: refresh the figures and post the card again")
    sn = sub.add_parser("usage-snooze", help="from the 🔋 card's 💤: no 🔋 card for N hours")
    sn.add_argument("hours", type=float, nargs="?", default=0.5)
    sw = sub.add_parser("assistant-switch", help="from a 🔋 card: run the secretary on agy, codex or claude")
    sw.add_argument("provider", choices=["agy", "codex", "claude"])
    cr = sub.add_parser("chat-read", help="after 💬 Open chat: read that chat once, for the chat memory")
    cr.add_argument("token")
    hb = sub.add_parser("habit", help="a ✍️ habit card's button: use it in suggested replies, or never ask again")
    hb.add_argument("answer", choices=("yes", "no"))
    hb.add_argument("id")
    pr = sub.add_parser("propose", help="a ✨ proposal card's button: do it, no (never again), undo it, or start it (a draft)")
    pr.add_argument("answer", choices=("do", "no", "undo", "start"))
    pr.add_argument("id")
    ca = sub.add_parser("calendar-add", help="a card's 📅 Add to calendar button: straight in, with View and Undo")
    ca.add_argument("--title", required=True)
    ca.add_argument("--start", required=True, metavar="YYYY-MM-DDTHH:MM")
    ca.add_argument("--minutes", type=int, default=30)
    ca.add_argument("--location", default="")
    ca.add_argument("--calendar", choices=("Personal", "Family"), default="", help="unset: judged from the event")
    dc = sub.add_parser("day-card", help="the ☀️ or 🌆 card's 📝 Plan (a Google Doc with the background), or the card again")
    dc.add_argument("what", choices=("plan", "show"))
    dc.add_argument("nid")
    sub.add_parser("claude-last", help="the Claude Code conversation bin/claude-session resumes: folder and id")
    es = sub.add_parser("ensemble-snooze", help="the Ensemble card's 💤 button: no card until then; then a card only if still needed")
    es.add_argument("minutes", type=float, nargs="?", default=60)
    tk = sub.add_parser("track", help="a group card's 📌 Track button (news of it comes as a card), or that card's 🔄 Check and ⏹ Stop")
    tk.add_argument("what", choices=("start", "check", "show", "stop"))
    tk.add_argument("nid")
    ar = sub.add_parser("arrivals", help="the record of each day's first arrival (rule action arrival_log)")
    ar.add_argument("label", nargs="?", help="only labels containing this")
    ar.add_argument("--days", type=int, help="only the last N days")
    mm = sub.add_parser("memory", help="the chat memory (memory.py): what's kept, or forget a chat")
    mm.add_argument("forget", nargs="?", choices=("forget",))
    mm.add_argument("name", nargs="?", help="the chat's name, as on its card")
    sub.add_parser("ai-news", help="🤖 AI headlines: which sources can be read, what's new, and the last scan's lines")
    rs = sub.add_parser("resolve")
    rs.add_argument("n", type=int)
    f = sub.add_parser("fire")
    f.add_argument("rule")
    f.add_argument("--body", default="(manual test)", help="sample message text for the test event")
    ad = sub.add_parser("adb", help="after a reboot: reconnect adb once Wireless debugging is on")
    ad.add_argument("--wait", type=float, default=0, metavar="MINUTES",
                    help="keep trying this long, with a card saying what to turn on")
    a = p.parse_args(argv)

    setup_logging(to_file=a.cmd == "run")
    if a.cmd == "run" and under_proot():
        msg = ("The daemon was started inside Ubuntu (proot), where it can't launch the assistant and stops with "
               "that session. Start it in Termux itself: bin/automations start")
        logging.getLogger("automations").error(msg)
        from . import android
        android.notify("⚠️ Automations not started", msg, notif_id="automations-proot", priority="default")
        return 3                                # bin/automations serve: don't start it again
    if a.cmd == "doctor":                      # works before anything is set up
        from . import doctor
        return 1 if doctor.run() else 0
    if a.cmd in ("assistant-provider", "assistant-check"):
        from . import claude
        try:
            config = assistant.settings()
            if a.cmd == "assistant-provider":
                print(config.provider)
                return 0
            result = claude.ask("Reply with exactly ANDROID_SECRETARY_OK", [], timeout=90,
                                attempts=1, connect_wait=0, config=config)
            if result.text != "ANDROID_SECRETARY_OK":
                raise assistant.AssistantError("the test prompt got an unexpected answer")
        except (assistant.AssistantError, claude.ClaudeError, OSError) as e:
            print(f"assistant check failed: {e}", file=sys.stderr)
            return 1
        print(f"{assistant.NAMES[config.provider]} answered the test prompt")
        return 0
    if a.cmd == "adb":                         # after a reboot: no config needed
        from . import adbwait
        return adbwait.run(a.wait)
    if a.cmd == "seen":                        # from a tap: no config needed
        from . import summaries
        summaries.mark_seen(a.name, [i for i in a.ids.split(",") if i])
        return 0
    if a.cmd == "calcopy":                     # from a tap: approvals require a connector
        from . import android, calendar_copy
        import hashlib
        if a.answer == "yes":
            try:
                assistant.settings().route(True)
            except assistant.AssistantError:
                android.toast("Calendar copy needs Claude's or Codex's connectors. Check [assistant] in private.toml.")
                return 1
        ids = [i for i in a.event_id.split(",") if i]          # several: the batch card
        for i in ids:
            calendar_copy.answer(i, a.answer == "yes")
            android.remove("calcopy-" + hashlib.sha1(i.encode()).hexdigest()[:10])
        if len(ids) > 1:
            android.remove("calcopy-batch")
        return 0
    if a.cmd == "edit-watch":                  # from a tap, in the background: no config needed
        from . import edits
        edits.watch(a.token)
        return 0
    if a.cmd == "travel-snooze":               # from a tap: no config needed
        from . import travel
        return 0 if travel.snooze(a.key, a.minutes) else 1
    if a.cmd == "travel-card":                 # from a tap
        from . import actions
        return actions.travel_card(a.key, a.which)
    if a.cmd == "update":                      # from a tap: no config needed
        from . import updates
        from . import android
        if a.what == "later":
            updates.snooze()
            return 0
        if a.what == "remind":
            updates.remind()
            return 0
        if a.what == "check":
            text = updates.check(lambda text, buttons: None, record=False)
            print(text or "nothing new (or the card was shown lately)")
            return 0
        if not a.now:                          # the button returns at once; the update runs on its own
            import subprocess
            subprocess.Popen([str(ROOT / "bin" / "automations"), "update", a.what, a.version, "--now"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
            return 0

        from .actions import cards             # before an update changes the files

        def notify(title, text):
            cards._own_card("updates-result", title, text, priority="default")
        with updates._one_at_a_time() as mine:
            if not mine:
                android.toast("An update is already running: this one wasn't started")
                return 1
            name = {"codex": "Codex", "all": "Codex and the secretary"}.get(a.what, "the secretary")
            cards._in_progress("updates-result", "Updating", name, "Checking it as it goes; a card says how it went.",
                               priority="default")
            if a.what == "all":                # Codex first: the secretary's update restarts it
                codex_card = lambda title, text: android.notify(title, text, notif_id="updates-result-codex",   # noqa: E731
                                                                 priority="default")    # each says how it went
                ok = updates.update_codex(codex_card, a.version) if a.version else True
                ok = updates.update_self(notify) and ok
            else:
                ok = updates.update_codex(notify, a.version) if a.what == "codex" else updates.update_self(notify)
        return 0 if ok else 1
    if a.cmd == "offer-times":                 # from a tap
        if a.show:
            from . import freetime
            print(freetime.offer(minutes=a.minutes, hebrew=a.he) or "the calendar can't be read")
            return 0
        from . import actions
        return actions.offer_times(a.to, a.jid, a.he, a.copy, a.minutes)
    if a.cmd == "travel-left":                 # from a tap: no config needed
        from . import travel
        travel.left(a.key)
        return 0
    if a.cmd == "usage-card":                  # from a tap
        from . import actions
        actions.ai_usage(None, force=True)
        return 0
    if a.cmd == "usage-snooze":                # from a tap: no config needed
        from . import usage
        usage.snooze(a.hours)
        return 0
    if a.cmd == "assistant-switch":            # from a tap: no config needed
        from . import usage
        print(f"the secretary now runs on {usage.switch(a.provider)}")
        return 0
    if a.cmd == "usage":
        from . import usage
        print(usage.report())
        return 0
    if a.cmd == "chat-read":                   # from a tap, in the background: no config needed
        from . import edits
        edits.read_chat(a.token)
        return 0
    if a.cmd == "habit":                       # from a tap: no config needed
        from . import android, edits
        edits.answer(a.id, a.answer == "yes")
        android.remove("habit-" + a.id)
        return 0
    if a.cmd == "calendar-add":                # from a tap
        from . import actions
        return actions.calendar_add(a.title, a.start, a.minutes, a.location, a.calendar)
    if a.cmd == "propose":                     # from a tap
        from . import actions, android, proposals
        if a.answer == "no":
            proposals.answer_no(a.id)
            android.remove(proposals.nid(a.id))
            return 0
        if a.answer == "start":
            return actions.proposal_start(a.id)
        return actions.proposal_do(a.id) if a.answer == "do" else actions.proposal_undo(a.id)
    if a.cmd == "day-card":                    # from a tap: no config needed
        from . import actions
        return actions.day_plan(a.nid) if a.what == "plan" else actions.day_show(a.nid)
    if a.cmd == "idea":                        # from a tap: no config needed
        from . import actions, android, built, ideas
        if a.answer == "yes":
            return actions.idea_build(a.nid)
        if a.answer == "on":
            return actions.idea_on(a.nid)
        if a.answer == "off":
            built.switch_off(a.nid)
            android.toast("Switched off again")
        else:
            ideas.answer(a.nid, False)
        android.remove(a.nid)
        return 0
    if a.cmd == "sms":                         # from a tap: no config needed
        from . import android
        from .actions import cards
        thread = android.cmd_open_sms_thread(a.number)

        def show(post, *args, **kw):
            try:
                if a.card:
                    post(a.card, *args, on_tap=thread, **kw)
            except android.AndroidError as e:   # the text matters more than the card
                logging.getLogger("automations").warning("sms: no card (%s)", e)
        show(cards._in_progress, "Sending", f"“{a.text}”", "By text message, then checked in Sent.")
        if android.send_sms_checked(a.number, a.text):
            if a.card:
                android.remove(a.card)
            android.toast(f"Sent: {a.text}")
            return 0
        show(cards._own_card, f"⚠️ Not sent: “{a.text}”"[:60], "It isn't in Sent. Messages has it typed in.",
             priority="default")
        android.toast("Not sent. Opening Messages with it typed in")
        android.open_sms_draft(a.number, a.text)
        return 1
    if a.cmd == "claude-last":                 # for bin/claude-session: no config needed
        from . import claude_last
        return claude_last.main()
    if a.cmd == "ensemble-snooze":             # from a tap: no config needed
        from . import android, ensemble
        from datetime import datetime
        until = ensemble.snooze(a.minutes)
        android.remove("ensemble")
        android.toast(f"Ensemble: I'll check again at {datetime.fromtimestamp(until):%H:%M}")
        return 0
    if a.cmd == "track":                       # from a tap: no config needed
        from . import actions
        return 0 if actions.track(a.what, a.nid) else 1
    if a.cmd == "arrivals":                    # no config needed
        from . import arrivals
        print(arrivals.report(a.label, a.days))
        return 0
    if a.cmd == "memory":                      # no config needed
        from . import memory
        if a.forget:
            if not a.name:
                print("Which chat? e.g. memory forget \"Dana\"")
                return 2
            print(f"Forgot {memory.forget(a.name)} entries about {a.name}.")
            return 0
        print(memory.overview())
        return 0
    if a.cmd == "ai-news":                     # read only: no assistant, nothing marked seen
        from . import ai_news
        print(ai_news.report({k: owner.setting("ai_news", k, []) for k in ("places", "regions", "skip")}
                             | {"feeds": owner.setting("ai_news", "feeds", {})}))
        return 0
    if a.cmd == "remind":                      # from a tap: no config needed
        from . import android, reminders
        due = reminders.snooze(a.nid, a.when)
        android.toast(f"I'll remind you {reminders.describe(due)}" if due else "That reminder time is no longer available")
        return 0 if due else 1
    try:
        if not paths.RULES.exists():
            raise SystemExit(f"No {paths.RULES.name}: copy rules.example.toml to rules.toml and make it yours "
                             "(and private.example.toml to private.toml).")
        if a.cmd in ("validate", "run"):
            assistant.settings()
        settings, rules = load(paths.RULES, ROOT / "private.toml")
    except (assistant.AssistantError, ConfigError, OSError, ValueError) as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2

    if a.cmd in ("groups", "assign", "resolve"):
        from . import groups as grp
        if a.cmd == "assign":
            grp.assign(a.group, a.profile, note=a.note)
            qs = grp._read(grp.QUESTIONS)
            for q in qs:
                if q["status"] == "open" and q["group"] == grp.clean(a.group) and "profile" in q["question"]:
                    q["status"] = f"answered: {a.profile}"
            grp._write(grp.QUESTIONS, qs)
            from .actions import _questions_card
            _questions_card()                      # answered: the ❓ card shrinks or goes
            print(f"{a.group} -> {a.profile}")
            return 0
        if a.cmd == "resolve":
            qs = grp._read(grp.QUESTIONS)
            open_ = [q for q in qs if q["status"] == "open"]
            if not 1 <= a.n <= len(open_):
                print(f"no open question {a.n}", file=sys.stderr)
                return 2
            open_[a.n - 1]["status"] = "resolved"
            grp._write(grp.QUESTIONS, qs)
            from .actions import _questions_card
            _questions_card()
            return 0
        print("Groups:")
        for name, v in sorted(grp.assignments().items(), key=lambda kv: kv[1]["profile"]):
            print(f"  {v['profile']:<16} {name}  ({v['by']}, {v['at']})" + (f"\n{'':<20}note: {v['note']}" if v.get("note") else ""))
        print("Open questions:")
        for i, q in enumerate(grp.open_questions(), 1):
            print(f"  {i}. [{q['group']}] {q['question']}  ({q['at']})")
        print(f"Last {a.log} decisions:")
        for r in (grp._read(grp.LOG)[-a.log:] if a.log > 0 else []):
            print(f"  {r['at']}  {r['what']:<8} {r.get('group', '')}: {r.get('line') or r.get('profile') or r.get('question', '')}")
        return 0

    if a.cmd == "validate":
        for rule in rules:
            print(f"ok  {rule.name}  ({rule.source}, {'on' if rule.enabled else 'off'}, "
                  f"{len(rule.actions)} action(s))")
        return 0

    if a.cmd == "replay":
        eng = Engine(rules, VAR / "replay-state.json", dry_run=True)
        msgs = android.sms_inbox(limit=a.limit)
        for m in reversed(msgs):
            event = {"source": "sms", "id": f"sms:{m['_id']}", "number": m.get("number", ""),
                     "contact": m.get("sender") or "", "body": m.get("body", ""),
                     "received": m.get("received", "")}
            eng.last_fired.clear()          # judge each message on its own
            for name in eng.handle(event):
                print(f"{m.get('received')}  {name}  <- {m.get('body', '')[:70]!r}")
        return 0

    if a.cmd == "fire":
        rule = next((x for x in rules if x.name == a.rule), None)
        if not rule:
            print(f"no rule {a.rule!r}", file=sys.stderr)
            return 2
        # Same actions, no filters, so the sample event always matches.
        unfiltered = replace(rule, enabled=True, numbers=set(), package=None,
                             contains_any=[], regex=None, cooldown_seconds=0,
                             at=[], days=[], every=0)
        # test=True: reply buttons only show a toast instead of texting anyone.
        sample = {"source": rule.source, "id": "manual", "number": "0000000000", "contact": "Test",
                  "body": a.body, "title": "test", "package": "", "test": True}
        Engine([unfiltered], VAR / "fire-state.json").handle(sample)
        return 0

    VAR.mkdir(exist_ok=True)
    if a.after_crash:
        crash_card(a.after_crash)
    watchdog_card()
    Engine(rules, VAR / "state.json").run(settings["poll_seconds"], settings.get("in_use_poll_seconds"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
