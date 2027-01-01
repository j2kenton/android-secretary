"""The polling loop: ask each needed source for new events, run matching rules."""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from pathlib import Path

from . import android, lanes
from .paths import write_atomic
from .actions import ACTIONS, FAILED, unfinished
from .rules import Rule
from .sources import SOURCES

log = logging.getLogger("automations")


class Engine:
    SOON_PAUSE = 300        # seconds without "soon" runs after a rule's action failed
    # Rules with one of these run on the slow lane (lanes.py), off the main loop: each
    # may wait minutes for the assistant, and urgent alerts mustn't wait with it.
    SLOW = frozenset({"secretary_triage", "group_digest", "ai_news_scan"})

    def __init__(self, rules: list[Rule], state_path: Path, dry_run: bool = False):
        self.rules = rules
        self.state_path = state_path
        self.dry_run = dry_run
        self.state = self._load(state_path)
        self.last_fired: dict[str, float] = {}
        needed = {r.source for r in rules if r.enabled}
        self.sources = [SOURCES[name](self.state) for name in sorted(needed)]
        self.in_use = False
        self.soon_paused: dict[str, float] = {}
        self.in_use_check = android.in_use      # replaced in tests
        self.worker: lanes.Worker | None = None    # the slow lane, once run() starts it

    @staticmethod
    def _load(state_path: Path) -> dict:
        """The saved state; if it can't be read (a damaged file), start afresh rather than not start:
        each source then takes a new baseline and fires nothing for what's already there. The damaged
        copy is kept beside it (.damaged) to look at."""
        if not state_path.exists():
            return {}
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(state, dict):
                return state
            raise ValueError("not a JSON object")
        except (OSError, ValueError) as e:
            log.warning("state %s unreadable (%s): starting afresh, kept as %s.damaged", state_path.name, e,
                        state_path.name)
            try:
                state_path.replace(state_path.with_name(state_path.name + ".damaged"))
            except OSError:
                pass
            return {}

    def save(self) -> None:
        write_atomic(self.state_path, json.dumps(self.state))

    def handle(self, event: dict) -> list[str]:
        fired = []
        for rule in self.rules:
            if not rule.matches(event):
                continue
            now = time.time()
            if now - self.last_fired.get(rule.name, 0) < rule.cooldown_seconds:
                log.info("rule %s matched %s but is cooling down", rule.name, event["id"])
                continue
            self.last_fired[rule.name] = now
            fired.append(rule.name)
            log.info("rule %s fired on %s", rule.name, event["id"])
            if self.dry_run:
                continue
            self._run_actions(rule, event)
        return fired

    def _run_actions(self, rule: Rule, event: dict) -> bool:
        """Run the rule's actions; False if any failed (raised, or said so). A slow rule
        goes to the slow lane while the daemon runs (True: it was queued, or is still
        running from before); it pauses its own `soon` runs if it fails there."""
        if self.worker and any(a["type"] in self.SLOW for a in rule.actions):
            if not self.worker.submit(rule.name, lambda: self._slow(rule, event)) and not event.get("soon"):
                log.info("rule %s: still running from before, not started again", rule.name)
            return True
        return self._run_now(rule, event)

    def _slow(self, rule: Rule, event: dict) -> None:
        if not self._run_now(rule, event) and event.get("soon"):
            self.soon_paused[rule.name] = time.time() + self.SOON_PAUSE

    def _run_now(self, rule: Rule, event: dict) -> bool:
        ok = True
        for action in rule.actions:
            opts = {k: v for k, v in action.items() if k != "type"}
            opts["_state"] = self.state.setdefault("actions", {}).setdefault(action["type"], {})
            try:
                ok = ACTIONS[action["type"]](event, **opts) != FAILED and ok
            except Exception:
                log.exception("rule %s: action %s failed", rule.name, action["type"])
                ok = False
        return ok

    def run_soon(self) -> None:
        """While the phone is in use, the `soon` rules (digests, triage) run
        every tick, right after new notifications were collected, instead of
        waiting for their minute (on the phone, things are handled at once). They do nothing when
        nothing is queued. Not logged as "fired": that would be every tick."""
        soon = [r for r in self.rules if r.enabled and r.soon]
        if not soon:
            return
        was, self.in_use = self.in_use, bool(self.in_use_check())
        if self.in_use != was:
            log.info("phone %s", "in use: acting at once" if self.in_use else "not in use: back to the usual pace")
        if not self.in_use or self.dry_run:
            return
        now = datetime.now()
        event = {"source": "clock", "id": f"soon:{now.isoformat(timespec='seconds')}", "soon": True,
                 "time": now.strftime("%H:%M"), "weekday": now.strftime("%a").lower(),
                 "date": now.strftime("%Y-%m-%d")}
        for rule in soon:
            # After a failure (Claude down, say) only the rule's own schedule
            # retries for a while, not every few seconds.
            if time.time() < self.soon_paused.get(rule.name, 0):
                continue
            if not self._run_actions(rule, event):
                self.soon_paused[rule.name] = time.time() + self.SOON_PAUSE

    def tick(self) -> None:
        for source in self.sources:
            try:
                events = source.poll()
            except Exception as e:
                log.warning("source %s poll failed: %s", source.name, e)
                continue
            for event in events:
                self.handle(event)
        self.run_soon()
        self.save()
        try:
            unfinished()                        # no card looks in progress when nothing is
        except (android.AndroidError, OSError) as e:
            log.warning("couldn't look for unfinished cards: %s", e)

    def run(self, poll_seconds: float, in_use_seconds: float | None = None) -> None:
        """Poll every `poll_seconds`, or every `in_use_seconds` while the phone is in use."""
        log.info("started: %d rule(s), sources %s, every %ss (%ss while the phone is in use)",
                 len(self.rules), [s.name for s in self.sources], poll_seconds, in_use_seconds or poll_seconds)
        self.worker = self.worker or lanes.Worker()
        failures = 0
        while True:
            started = time.monotonic()
            try:
                with lanes.LOCK:                # the slow lane runs only while this waits
                    self.tick()
                failures = 0
            except Exception:
                # One bad event or file must not stop every other rule: log it and go on,
                # waiting a little longer each time it fails in a row (up to a minute).
                failures += 1
                log.exception("tick failed (%d in a row); carrying on", failures)
                time.sleep(min(60.0, 5.0 * failures))
                continue
            wait = in_use_seconds if self.in_use and in_use_seconds else poll_seconds
            time.sleep(max(1.0, wait - (time.monotonic() - started)))
