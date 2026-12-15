"""Loading rules.toml and matching events against rules.

A rule:
    [[rule]]
    name = "..."                 # unique
    source = "sms"               # see sources.SOURCES
    enabled = true               # optional
    from = ["@child"]            # optional: numbers, or @aliases from private.toml [contacts]
    package = "com.whatsapp"     # optional: notification source only
    app = "whatsapp"             # optional: notification source only, any of the app's packages
                                 # (the file names in automations/apps/); or a list: ["whatsapp", "telegram"]
    contains_any = ["time"]      # optional: case-insensitive, matched against title + body
    regex = "..."                # optional
    cooldown_seconds = 60        # optional: don't fire again within this window
    at = ["05:00", "06:10"]      # optional: clock source only, local time (one or a list)
    days = ["sun", "mon"]        # optional: clock source only (sun mon tue wed thu fri sat)
    every = 15                   # optional: clock source only, every N minutes (from midnight)
    soon = true                  # optional: clock source only; while the phone is in use
                                 # (screen on, unlocked) it also runs every poll, so it acts at once
    actions = [{ type = "open_app", package = "..." }]

An action's option "@table" takes that table from private.toml (or rules.toml); "@table?" may be
left out, and the action then gets an empty table. rules.toml can switch on packs, more rules
kept in packs/*.toml: packs = ["groups", "school"] (config() below).
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import apps
from .actions import ACTIONS
from .sources import SOURCES


def _digits(number: str) -> str:
    """Last 9 digits, so +972 58-..., 058-... and 58... all compare equal."""
    return re.sub(r"\D", "", number)[-9:]


@dataclass
class Rule:
    name: str
    source: str
    actions: list[dict]
    enabled: bool = True
    numbers: set[str] = field(default_factory=set)
    package: str | None = None
    app: tuple[str, ...] = ()  # apps' keys (automations/apps/): any of their packages
    contains_any: list[str] = field(default_factory=list)
    regex: re.Pattern | None = None
    cooldown_seconds: float = 0
    at: list[str] = field(default_factory=list)
    days: list[str] = field(default_factory=list)
    every: int = 0
    soon: bool = False      # clock rules: while the owner is using the phone, also run every tick

    def matches(self, event: dict) -> bool:
        if not self.enabled or event.get("source") != self.source:
            return False
        if self.numbers and _digits(event.get("number", "")) not in self.numbers:
            return False
        if self.at and event.get("time") not in self.at:
            return False
        if self.days and event.get("weekday") not in self.days:
            return False
        if self.every:
            h, _, m = event.get("time", "").partition(":")
            if not (h.isdigit() and m.isdigit()) or (int(h) * 60 + int(m)) % self.every:
                return False
        if self.package and event.get("package") != self.package:
            return False
        if self.app and apps.key_of(event.get("package", "")) not in self.app:
            return False
        text = f"{event.get('title', '')}\n{event.get('body', '')}"
        if self.contains_any and not any(w.lower() in text.lower() for w in self.contains_any):
            return False
        if self.regex and not self.regex.search(text):
            return False
        return True


WEEKDAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")


class ConfigError(ValueError):
    pass


PACKS = Path(__file__).resolve().parent.parent / "packs"


def packs() -> list[str]:
    """The packs there are (packs/*.toml): optional sets of rules a rules.toml switches on by name."""
    return sorted(p.stem for p in PACKS.glob("*.toml"))


def config(rules_path: Path) -> dict:
    """rules.toml with the rules of the packs it names (`packs = ["groups", "school"]`) after its own.
    A rule of the same name in rules.toml takes the place of the pack's, so a pack rule is changed by
    copying it there. A table a pack has and rules.toml doesn't is taken from the pack."""
    cfg = tomllib.loads(rules_path.read_text(encoding="utf-8"))
    names = cfg.get("packs", [])
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise ConfigError(f"packs = {names!r}: a list of pack names (have {packs()})")
    own = {r.get("name") for r in cfg.get("rule", [])}
    for name in names:
        path = PACKS / f"{name}.toml"
        if name not in packs():
            raise ConfigError(f"unknown pack {name!r} (have {packs()})")
        pack = tomllib.loads(path.read_text(encoding="utf-8"))
        cfg["rule"] = cfg.get("rule", []) + [r for r in pack.get("rule", []) if r.get("name") not in own]
        own |= {r.get("name") for r in pack.get("rule", [])}
        for key, value in pack.items():
            if key not in ("rule", "packs"):
                cfg.setdefault(key, value)
    return cfg


def load(rules_path: Path, private_path: Path) -> tuple[dict, list[Rule]]:
    cfg = config(rules_path)
    private = tomllib.loads(private_path.read_text(encoding="utf-8")) if private_path.exists() else {}
    contacts = private.get("contacts", {})
    settings = {"poll_seconds": 10, **cfg.get("settings", {})}

    rules, names = [], set()
    for raw in cfg.get("rule", []):
        name = raw.get("name")
        if not name:
            raise ConfigError("a rule has no name")
        if name in names:
            raise ConfigError(f"duplicate rule name {name!r}")
        names.add(name)
        if raw.get("source") not in SOURCES:
            raise ConfigError(f"{name}: unknown source {raw.get('source')!r} (have {sorted(SOURCES)})")
        for a in raw.get("actions", []):
            if a.get("type") not in ACTIONS:
                raise ConfigError(f"{name}: unknown action {a.get('type')!r} (have {sorted(ACTIONS)})")
            # An option written "@table" takes that table from private.toml,
            # or else from rules.toml itself (shared settings like [noise]).
            # A list of "@table"s becomes a list of tables.
            def table(opt, ref):
                key, optional = ref[1:].removesuffix("?"), ref.endswith("?")
                t = private.get(key, cfg.get(key))
                if t is None and optional:            # "@table?": may be left out, the action gets {}
                    return {}
                if not isinstance(t, dict):
                    raise ConfigError(f"{name}: {opt} = {ref}, but there is no [{key}] table "
                                      "in private.toml or rules.toml")
                return t
            for opt, val in list(a.items()):
                if opt == "type":
                    continue
                if isinstance(val, str) and val.startswith("@"):
                    a[opt] = table(opt, val)
                elif isinstance(val, list) and val and all(isinstance(v, str) and v.startswith("@") for v in val):
                    a[opt] = [table(opt, v) for v in val]
        at = raw.get("at", [])
        at = [at] if isinstance(at, str) else at
        days = [d.lower()[:3] for d in raw.get("days", [])]
        app = raw.get("app", ())
        app = (app,) if isinstance(app, str) else app
        if not isinstance(app, (list, tuple)) or (bad := [a for a in app if a not in apps.APPS]):
            raise ConfigError(f"{name}: unknown app {raw.get('app')!r} (have {sorted(apps.APPS)})")
        if app and raw.get("source") != "notification":
            raise ConfigError(f"{name}: app is for notification rules")
        if raw.get("soon") and raw.get("source") != "clock":
            raise ConfigError(f"{name}: soon = true is for clock rules (they run on a schedule)")
        if bad := [t for t in at if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(t))]:
            raise ConfigError(f"{name}: at = {bad}, expected HH:MM (24-hour)")
        if bad := [d for d in days if d not in WEEKDAYS]:
            raise ConfigError(f"{name}: unknown day(s) {bad} (use {' '.join(WEEKDAYS)})")
        numbers = set()
        for f in raw.get("from", []):
            if f.startswith("@"):
                if f[1:] not in contacts:
                    raise ConfigError(f"{name}: alias {f} is not in private.toml [contacts]")
                vals = contacts[f[1:]]
                numbers |= {_digits(v) for v in ([vals] if isinstance(vals, str) else vals)}
            else:
                numbers.add(_digits(f))
        rules.append(Rule(
            name=name, source=raw["source"], actions=raw.get("actions", []),
            enabled=raw.get("enabled", True), numbers=numbers, package=raw.get("package"), app=tuple(app),
            contains_any=raw.get("contains_any", []),
            regex=re.compile(raw["regex"], re.I) if raw.get("regex") else None,
            cooldown_seconds=raw.get("cooldown_seconds", 0), at=at, days=days,
            every=int(raw.get("every", 0)), soon=bool(raw.get("soon", False)),
        ))
    return settings, rules
