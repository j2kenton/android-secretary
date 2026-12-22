"""How much of each AI allowance is used, and a heads-up card before one runs out (owner, 2026-12-14:
"give me a heads up when running out").

- Claude Code: every run the secretary makes reports it (stream-json "rate_limit_event": the 5-hour and weekly
  windows); claude.parse_stream hands it to note_claude(). With no run for PROBE_HOURS, a tiny prompt asks.
- Codex: the secretary's runs are --ephemeral (nothing kept), and `codex exec --json` doesn't report it, so every
  PROBE_HOURS a tiny prompt with nothing private in it runs, its session record is read for "rate_limits", and
  that record (found by its marker) is deleted. While Codex refuses, var/codex-limit.json says until when.
- Antigravity: `agy usage --json` (uses no allowance), per model group (Gemini; Claude and GPT).

check() runs hourly: a card when a window passes WARN used or runs out, once per window and reset.
`bin/automations usage` prints the table.
"""

from __future__ import annotations

import json
import logging
import shlex
import subprocess
import time
from datetime import datetime

from . import android, paths
from .paths import VAR, write_atomic

log = logging.getLogger("automations")

STORE = VAR / "ai-usage.json"
WARN = 0.8              # used: a heads-up
HALF = 0.5              # used: past this the line turns 🟡 (exactly half used is still ✅: half full)


def mark(used: float) -> str:
    """Colour by how much is used (owner, 2026-12-14): ✅ up to half, 🟡 past half, 🔺 from WARN (red, and a
    warning shape, not just a colour: an ❌ "makes it feel like there's really nothing left"), ⛔ used up."""
    return "⛔" if used >= 0.995 else "🔺" if used >= WARN else "🟡" if used > HALF else "✅"
PROBE_HOURS = 3
MARKER = "android-secretary usage check"
from .android import PROOT_DISTRO
PROOT = [PROOT_DISTRO, "login", "ubuntu", "--", "bash", "-lc"]


def _load() -> dict:
    try:
        return json.loads(STORE.read_text())
    except (OSError, ValueError):
        return {}


def _save(d: dict) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(STORE, json.dumps(d, indent=1))


def _put(tool: str, rows: list[dict]) -> None:
    d = _load()
    d.setdefault("tools", {})[tool] = {"at": time.time(), "rows": rows}
    _save(d)


def _sh(script: str, timeout: float) -> str | None:
    try:
        out = subprocess.run([*PROOT, script], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout if out.returncode == 0 else None


# ---- Claude Code ------------------------------------------------------------

def claude_rows(info: dict) -> list[dict]:
    names = {"five_hour": "5 hours", "seven_day": "week"}
    rows = []
    for key, w in (info.get("unifiedWindows") or {}).items():
        if key in names and isinstance(w, dict) and "utilization" in w:
            used = 1.0 if w.get("status") == "rejected" else float(w["utilization"])
            rows.append({"window": names[key], "used": used, "resets": w.get("resetsAt")})
    return rows


def note_claude(info: dict) -> None:
    """From a Claude Code run's rate_limit_event. Never raises: a run must not fail over this."""
    try:
        rows = claude_rows(info)
        if rows:
            _put("Claude Code", rows)
    except Exception as e:                       # noqa: BLE001
        log.debug("usage: couldn't keep Claude's figures: %s", e)


def _claude_probe() -> None:
    out = _sh("cd /tmp && DISABLE_AUTOUPDATER=1 claude -p --model claude-haiku-5-5 --tools '' "
              "--no-session-persistence --disable-slash-commands --output-format stream-json --verbose "
              f"{shlex.quote('Reply with just: ok (' + MARKER + ')')} </dev/null", 120)
    for line in (out or "").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if isinstance(ev, dict) and ev.get("type") == "rate_limit_event":
            note_claude(ev.get("rate_limit_info") or {})


# ---- Codex -------------------------------------------------------------------

def codex_rows(limits: dict) -> list[dict]:
    rows = []
    for key in ("primary", "secondary"):
        w = limits.get(key)
        if isinstance(w, dict) and "used_percent" in w:
            mins = w.get("window_minutes") or 0
            name = "5 hours" if mins == 300 else "week" if mins == 10080 else f"{mins // 60} hours"
            rows.append({"window": name, "used": float(w["used_percent"]) / 100, "resets": w.get("resets_at")})
    return rows


def _find(obj, key):
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for v in obj.values():
            if (got := _find(v, key)) is not None:
                return got
    elif isinstance(obj, list):
        for v in obj:
            if (got := _find(v, key)) is not None:
                return got
    return None


def _codex_probe() -> None:
    model = _codex_small_model()
    prompt = shlex.quote(f"Reply with just: ok ({MARKER})")
    script = (
        "cd /tmp && codex --ask-for-approval never exec --json --skip-git-repo-check --ignore-user-config "
        "--ignore-rules --sandbox read-only -c 'web_search=\"disabled\"' "
        + (f"-m {shlex.quote(model)} " if model else "") + f"{prompt} </dev/null 2>/dev/null "
        "| grep -m1 'usage limit'; "             # a refusal: its event, read below (owner, 2026-12-16)
        # only the probe's own record: the newest one holding the marker (never one of the owner's sessions)
        f"f=$(grep -l {shlex.quote(MARKER)} $(find ~/.codex/sessions -name '*.jsonl' -mmin -5 2>/dev/null) "
        "/dev/null 2>/dev/null | head -1); [ -n \"$f\" ] && grep rate_limits \"$f\" | tail -1; "
        "[ -n \"$f\" ] && rm -f \"$f\"; true")
    out = _sh(script, 180)
    from . import assistant
    if until := assistant._usage_limit(out or ""):  # Codex refuses: the card says so, not the last figures
        assistant._note_limit(until)
        log.info("AI usage: Codex is at its usage limit")
        return
    for line in reversed((out or "").splitlines()):
        try:
            limits = _find(json.loads(line), "rate_limits")
        except ValueError:
            continue
        if isinstance(limits, dict) and (rows := codex_rows(limits)):
            _put("Codex", rows)
            return


def _codex_small_model() -> str:
    try:
        import tomllib
        with open(paths.ROOT / "private.toml", "rb") as f:
            return str(tomllib.load(f).get("assistant", {}).get("codex", {}).get("small_model", ""))
    except (OSError, ValueError):
        return ""


def _codex_refusing() -> float:
    try:
        until = float(json.loads((VAR / "codex-limit.json").read_text()).get("until", 0))
    except (OSError, ValueError):
        return 0
    return until if until > time.time() else 0


def _codex_back() -> str:
    """When Codex is back, for the card: "back in 40 min", or "back: not known" when it didn't say
    (owner, 2026-12-16: "If you don't know, you don't know")."""
    try:
        st = json.loads((VAR / "codex-limit.json").read_text())
    except (OSError, ValueError):
        st = {}
    if st.get("known") is False:
        return "back: not known (it didn't say)"
    return f"back {_soon(_codex_refusing())}"


# ---- Antigravity -------------------------------------------------------------

def agy_rows(data: dict) -> dict[str, list[dict]]:
    tools = {}
    for g in (_find(data, "groups") or []):
        name = str(g.get("name", ""))
        label = "Antigravity Gemini" if "gemini" in name.lower() else f"Antigravity {name.replace(' models', '')}"
        rows = []
        for b in g.get("buckets") or []:
            if "remaining_fraction" not in b:
                continue                          # "disabled"
            window = "week" if b.get("window") == "weekly" or "weekly" in str(b.get("id")) else "5 hours"
            try:
                resets = datetime.fromisoformat(str(b.get("reset_time")).replace("Z", "+00:00")).timestamp()
            except ValueError:
                resets = None
            rows.append({"window": window, "used": 1 - float(b["remaining_fraction"]), "resets": resets})
        if any(r["window"] == "week" and r["used"] >= 0.995 for r in rows):   # its 5 hours shows "disabled"
            rows = [r for r in rows if r["window"] == "week"]
        if rows:
            tools[label] = rows
    return tools


def _agy() -> None:
    out = _sh("agy usage --json </dev/null", 60)
    try:
        data = json.loads(out or "")
    except ValueError:
        return
    for tool, rows in agy_rows(data).items():
        _put(tool, rows)


# ---- the check ---------------------------------------------------------------

def refresh(now: float | None = None, force: bool = False) -> dict:
    """Read the allowances again: Antigravity each time; Codex and Claude (a small run each) every PROBE_HOURS,
    or now with `force` (🔄 Refresh: owner, 2026-12-15, Codex shown "0% used" at 22:30 from a 22:00 reading,
    when 40% had gone since)."""
    now = now or time.time()
    tools = _load().get("tools", {})
    _agy()
    if (force or now - tools.get("Codex", {}).get("at", 0) > PROBE_HOURS * 3600) and not _codex_refusing():
        _codex_probe()
    if force or now - tools.get("Claude Code", {}).get("at", 0) > PROBE_HOURS * 3600:
        _claude_probe()
    return _load()


def _when(ts) -> str:
    if not ts:
        return ""
    t = datetime.fromtimestamp(float(ts))
    return t.strftime("%H:%M") if t.date() == datetime.now().date() else t.strftime("%a %d %b %H:%M")


def _soon(ts, now: float | None = None) -> str:
    """When, for the card (owner, 2026-12-14): "tomorrow" or "in ND" (days) by the calendar; later today "in 3h"
    (or "in 40 min")."""
    if not ts:
        return ""
    now = time.time() if now is None else now
    days = (datetime.fromtimestamp(float(ts)).date() - datetime.fromtimestamp(now).date()).days
    if days >= 2:
        return f"in {days}D"                     # owner, 2026-12-14: "D", not "days"
    if days == 1:
        return "tomorrow"
    mins = max(1, round((float(ts) - now) / 60))
    return f"in {round(mins / 60)}h" if mins >= 90 else f"in {mins} min"


def lines(d: dict, only_alerts: bool = False) -> list[tuple[str, str]]:
    """(alert key or "", text) per window, worst first."""
    out = []
    tools = dict(d.get("tools", {}))
    if until := _codex_refusing():
        out.append((f"Codex|limit|{int(until)}|out", f"⛔ Codex: refusing, {_codex_back()}"))
    for tool, t in sorted(tools.items()):
        for r in t.get("rows", []):
            used = r.get("used", 0)
            level = "out" if used >= 0.995 else "warn" if used >= WARN else ""
            if only_alerts and not level:
                continue
            what = "used up" if level == "out" else f"{round((1 - used) * 100)}% left"
            resets = f", resets {_when(r.get('resets'))}" if r.get("resets") else ""
            key = f"{tool}|{r['window']}|{int(r.get('resets') or 0)}|{level}" if level else ""
            out.append((key, f"{mark(used)} {tool}, {r['window']}: {what}{resets}"))
    out.sort(key=lambda x: (not x[1].startswith("⛔"), not x[1].startswith("🔺")))
    return out


TOOL_OF = {"codex": "Codex", "claude": "Claude Code"}
NAMES = {"agy": "Antigravity", "codex": "Codex", "claude": "Claude Code"}
SWITCH_ORDER = {"agy": ("codex", "claude"), "codex": ("agy", "claude"), "claude": ("agy", "codex")}   # owner


def tool_of(provider: str, model: str = "") -> str:
    """The allowance a provider's runs come out of."""
    if provider == "agy":
        return "Antigravity Gemini" if "gemini" in model.lower() or not model else "Antigravity Claude and GPT"
    return TOOL_OF.get(provider, provider)


def low(tool: str, d: dict) -> bool:
    if tool == "Codex" and _codex_refusing():
        return True
    return any(r.get("used", 0) >= WARN for r in d.get("tools", {}).get(tool, {}).get("rows", []))


def switch_target(provider: str, models: dict[str, str], d: dict) -> str:
    """Where to move the secretary: Antigravity <-> Codex, failing that Claude Code (owner, 2026-12-14); the
    first whose allowance isn't low too. "" if none."""
    return next((p for p in SWITCH_ORDER.get(provider, ()) if not low(tool_of(p, models.get(p, "")), d)), "")


SHORT = {"Antigravity Gemini": "AGY Gemini", "Antigravity Claude and GPT": "AGY 3rd-pty", "Claude Code": "Claude"}
WIN = {"5 hours": "5h", "week": "wk"}
SNOOZE_HOURS = 0.5      # owner, 2026-12-15: 30 minutes, not 3 hours


STALE = 20 * 60          # a reading older than this says when it was taken


def card_body(d: dict, now: float | None = None) -> tuple[list[str], str]:
    """The card, condensed to a line each (owner, 2026-12-14: it was cut off): (alert keys, text). The used-up
    windows first (the title says "used up:"), with when they reset; then "% left:" and one line per tool for
    the rest, low ones included ("Codex can be with the other Codex in a single line"), marked by its fuller
    window (mark). The share left, not used (owner, 2026-12-15: "0%" read as nothing left)."""
    now = time.time() if now is None else now
    keys, top, rest, worst, at = [], [], {}, {}, {}
    if until := _codex_refusing():
        keys.append(f"Codex|limit|{int(until)}|out")
        top.append(f"⛔ Codex: {_codex_back()}")
    for tool, t in sorted(d.get("tools", {}).items()):
        if tool == "Codex" and until:                # refusing: its last figures would read as fine
            continue
        name = SHORT.get(tool, tool)
        if now - float(t.get("at") or now) > STALE:
            at[name] = f" (as of {_when(t['at'])})"
        for r in sorted(t.get("rows", []), key=lambda r: r["window"] != "5 hours"):    # always 5h, then wk
            used, win = r.get("used", 0), WIN.get(r["window"], r["window"])
            level = "out" if used >= 0.995 else "warn" if used >= WARN else ""
            if level:
                keys.append(f"{tool}|{r['window']}|{int(r.get('resets') or 0)}|{level}")
            if level == "out":                     # "⛔ AGY 3rd-pty (wk): resets in 2D"
                resets = f"resets {_soon(r.get('resets'))}" if r.get("resets") else ""
                top.append(f"{mark(used)} {name} ({win})" + (f": {resets}" if resets else ""))
                continue
            rest.setdefault(name, []).append(f"{round((1 - used) * 100)}% ({win})")
            worst[name] = max(worst.get(name, 0), used)
    lines_ = top + (["% left:"] if top and rest else []) + [f"{mark(worst[n])} {n}: {' · '.join(v)}{at.get(n, '')}"
                                                                     for n, v in rest.items()]
    return keys, "\n".join(lines_)


def _showing() -> bool:
    """Whether the 🔋 card is up (it may have been swiped, or cleared with the rest)."""
    try:
        return any(n.get("tag") == "ai-usage" for n in android.notifications())
    except Exception:                            # noqa: BLE001 - can't tell: as if it were
        return True


def _swiped_since(at: float) -> bool:
    """Whether the owner swiped the 🔋 card away (or cleared it) since `at` (taps.py logs it)."""
    from . import taps
    return any(t.get("nid") == "ai-usage" and t.get("what") == "swipe" and t.get("at", 0) >= at
               for t in taps.read(days=8))


def check(notify, provider: str = "", models: dict[str, str] | None = None, force: bool = False,
          showing=None, swiped=None, morning: bool = False) -> list[str]:
    """Refresh, then a card for any window newly past WARN or used up (or, `force`, the 🔄 Refresh button: the
    card anyway; or a 💤 snooze that ran out with something still low; or `morning`, with the morning update:
    the card every morning, fresh figures, whether it was swiped or snoozed the day before; owner, 2026-12-22). Buttons: 🔄 Refresh, and 💤 (snooze
    SNOOZE_HOURS), which a 🔀 Switch replaces when the secretary's own allowance is the low one: Antigravity <->
    Codex, failing that Claude Code. Each button is (label, the automations command to run)."""
    models = models or {}
    d = refresh(force=force or morning)
    keys, body = card_body(d)
    told = set(d.get("told", []))
    new = [k for k in keys if k not in told]
    now = time.time()
    snoozed = d.get("snooze_until", 0)
    if not (force or morning) and now < snoozed:
        return []
    woke = bool(snoozed) and keys                 # a snooze ran out, something still low: back
    # Gone without a swipe (owner, 2026-12-16: "where's my card for the AI usage?"; and "I don't mean any card I
    # swipe should come back"): put back, quietly. A swiped one waits for something new.
    gone = bool(keys) and not (new or force or woke or morning) and not (showing or _showing)() \
        and not (swiped or _swiped_since)(d.get("posted_at", 0))
    if not (new or force or woke or gone or morning):
        return []
    buttons = [("🔄 Refresh", "usage-card")]
    if provider:
        mine = tool_of(provider, models.get(provider, ""))
        body += f"\nSecretary: {NAMES.get(provider, provider)} ({SHORT.get(mine, mine)})"
        if low(mine, d) and (to := switch_target(provider, models, d)):
            body += f": low, switch to {NAMES[to]}?"
            buttons.append((f"🔀 Switch to {NAMES[to]}", f"assistant-switch {to}"))
    if len(buttons) == 1:
        buttons.append(("💤 30 min" if SNOOZE_HOURS == 0.5 else f"💤 {SNOOZE_HOURS:g}h", f"usage-snooze {SNOOZE_HOURS:g}"))
    title = "🔋 AI allowance used up:" if any(k.endswith("|out") for k in keys) else \
        "🔋 AI allowance running low" if keys else "🔋 AI allowance"
    notify(title, body, buttons, quiet=bool(gone) or (morning and not new))   # the morning card buzzes once
    d["posted_at"] = now
    d["told"] = sorted(told | set(keys))[-200:]
    d.pop("snooze_until", None)
    _save(d)
    return new


def snooze(hours: float = SNOOZE_HOURS) -> None:
    d = _load()
    d["snooze_until"] = time.time() + hours * 3600
    _save(d)


def switch(provider: str) -> str:
    """Point the secretary at another assistant: [assistant] provider in private.toml (read on every run, so no
    restart). Only "agy", "codex" or "claude"; the connectors setting is left as it is."""
    import re
    if provider not in NAMES:
        raise ValueError(f"unknown assistant {provider!r}")
    path = paths.ROOT / "private.toml"
    text = path.read_text(encoding="utf-8")
    start = text.find("\n[assistant]\n") + 1 if not text.startswith("[assistant]\n") else 0
    if start < 0 or "[assistant]" not in text:
        raise ValueError("no [assistant] table in private.toml")
    nxt = text.find("\n[", start + 1)
    nxt = len(text) if nxt < 0 else nxt
    section, n = re.subn(r'(?m)^provider = "[^"]*"', f'provider = "{provider}"', text[start:nxt], count=1)
    if not n:
        raise ValueError("no provider line under [assistant]")
    tmp = path.with_suffix(".toml.tmp")
    tmp.write_text(text[:start] + section + text[nxt:], encoding="utf-8")
    tmp.replace(path)
    log.info("assistant switched to %s (from a 🔋 card)", NAMES[provider])
    return NAMES[provider]


def report() -> str:
    d = refresh()
    rows = lines(d)
    if not rows:
        return "No figures yet."
    stamp = {t: datetime.fromtimestamp(v["at"]).strftime("%H:%M") for t, v in d.get("tools", {}).items()}
    return "\n".join(text for _k, text in rows) + "\n(as of " + ", ".join(f"{t} {s}" for t, s in sorted(stamp.items())) + ")"
