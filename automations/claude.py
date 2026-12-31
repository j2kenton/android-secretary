"""Ask the configured assistant a one-off question, headless.

The daemon runs natively in Termux, so this goes through `proot-distro login`.
Only the tools named in `tools` are available (the run is non-interactive and
anything else is denied), so a caller can keep it read-only. claude.ai
connectors (Gmail, Calendar) connect in the background after startup, and a
prompt sent straight away can find them missing (the model then may answer
without them). So the prompt goes in over stream-json input only after
`connect_wait` seconds, and it should load the tools it needs with
ToolSearch, which is always allowed.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import signal
import subprocess
import time
from dataclasses import dataclass
import logging

from . import assistant, lanes
from .paths import VAR, write_atomic

CLAUDE = "/root/.local/bin/claude"
WEB_TOOLS = ("WebSearch", "WebFetch")      # Claude's own; a run with them has nothing else (see ask)
DISTRO = assistant.DISTRO
PROOT_DISTRO = assistant.PROOT_DISTRO


class ClaudeError(RuntimeError):
    """No usable answer. `untouched`: the run is known to have changed nothing, so another assistant may do it."""

    def __init__(self, *args, untouched: bool = False):
        super().__init__(*args)
        self.untouched = untouched


class Blocked(ClaudeError):
    """The API refused us (e.g. Cloudflare's 403 "Attention Required"): not a
    logout. Claude Code shows it as "Please run /login", but logging in again
    doesn't help; it lifts by itself after a few minutes."""


# Seen 2026-11-13: "Failed to authenticate. API Error: 403 Attention Required! | Cloudflare"
# for about 4 minutes, in the daemon and the interactive session alike, with valid credentials.
BLOCK_RE = re.compile(r"API Error: 40[13]|Failed to authenticate|Attention Required|Cloudflare")
log = logging.getLogger(__name__)
BLOCK_FILE = str(VAR / "claude-blocked.json")
BACKOFF = 300            # while blocked, don't call at all for this long (retries make it worse)
WARN_AFTER = 15 * 60     # blocked this long: tell the owner, once


def _block_state() -> dict:
    try:
        with open(BLOCK_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _set_blocked(detail: str, now: float | None = None) -> dict:
    now = now or time.time()
    st = _block_state()
    st.setdefault("since", now)
    st.update(until=now + BACKOFF, detail=detail[-200:])
    if now - st["since"] >= WARN_AFTER and not st.get("warned"):
        st["warned"] = True
        try:
            from . import android
            android.notify("⚠️ Claude is being refused (not a logout)",
                           f"Since {time.strftime('%H:%M', time.localtime(st['since']))}: {st['detail'][-90:]}\n"
                           "No need to /login. Digests wait and catch up when it lifts.",
                           notif_id="claude-blocked", priority="default")
        except Exception:                       # the warning is a nicety; never fail the caller on it
            pass
    write_atomic(BLOCK_FILE, json.dumps(st))
    return st


def _clear_blocked() -> None:
    st = _block_state()
    if not st:
        return
    os.remove(BLOCK_FILE)
    if st.get("warned"):
        try:
            from . import android
            android.remove("claude-blocked")
        except Exception:
            pass


@dataclass
class Answer:
    text: str                 # the final answer
    tools_called: list[str]   # names of tools actually run, in order
    tool_output: str          # everything those tools returned, for checking the answer against


@lanes.unlocked                     # the main loop runs while a slow-lane call waits
def ask(prompt: str, tools: list[str], model: str = "", timeout: float = 120,
        attempts: int = 3, require_tool: str | None = None, connect_wait: float = 10,
        *, config: assistant.Settings | None = None) -> Answer:
    """Run the prompt. For Claude, retry a try that hangs (startup sometimes stalls in
    plugin sync), answers with a tool call written out as text, or never ran
    `require_tool` (a model that couldn't reach a connector may otherwise
    answer from imagination). A good run takes about 20-40s."""
    try:
        config = config if config is not None else assistant.settings()
        if config.provider == "agy" and config.fallback and assistant.agy_limited_until():
            config = config.fallback          # Antigravity's quota is used up: Codex until it's back
        if config.provider == "codex" and config.fallback and assistant.codex_limited_until():
            config = config.fallback          # Codex's plan is used up: the stand-in until it lifts
        provider = config.route(bool(tools or require_tool))
    except assistant.AssistantError as e:
        raise ClaudeError(str(e)) from e
    connectors = bool(tools or require_tool)
    only_codex = any(t in assistant.CODEX_ONLY for t in tools)      # Claude's Gmail has no equal for it
    if any(t in WEB_TOOLS for t in tools):
        if any(t not in WEB_TOOLS for t in tools):      # pages are strangers' text: never next to mail or calendar
            raise ClaudeError("a run that reads the web can't have other tools", untouched=True)
        provider = "claude"
    if connectors and only_codex:
        provider = "codex"
        if until := assistant.codex_limited_until():
            raise ClaudeError(f"Only Codex's Gmail can do this one: {assistant.Limited(until)}")
    if provider == "codex" and connectors and assistant.codex_limited_until():
        provider = "claude"           # Codex's plan is used up: Claude's own connectors until it lifts
    if provider == "codex" and connectors:                 # Codex's own Gmail / Calendar
        try:
            return _ask_codex(config, prompt, tools, model, timeout, require_tool)
        except assistant.Limited as e:
            if only_codex:
                raise ClaudeError(str(e)) from e
            log.warning("%s; Gmail and Calendar go through Claude until then", e)
            provider = "claude"
        except assistant.AssistantError as e:
            raise ClaudeError(str(e)) from e
    if provider != "claude":
        if provider == "agy":                    # its run times vary a lot (a group round-up: 25s to 3 min)
            timeout = max(timeout, assistant.AGY_MIN_TIMEOUT)
        tiered = config.agy_tier(model)          # the rule's tier: Antigravity's or Codex's model and effort
        try:
            return Answer(assistant.ask(tiered, prompt, timeout), [], "")
        except assistant.Limited as e:
            if not config.fallback:
                raise ClaudeError(str(e)) from e
            log.warning("%s; the secretary's work goes to %s until then", e, assistant.NAMES[config.fallback.provider])
            return ask(prompt, tools, model, timeout, attempts, require_tool, connect_wait, config=config.fallback)
        except assistant.AssistantError as e:
            raise ClaudeError(str(e)) from e
    try:
        return _ask_claude(config, prompt, tools, model, timeout, attempts, require_tool, connect_wait)
    except ClaudeError as e:
        if not (connectors and _codex_can_stand_in(config, tools, e)):
            raise
        log.warning("Claude couldn't reach Gmail or Calendar (%s); through Codex this time", str(e)[-120:])
        try:
            return _ask_codex(config, prompt, tools, model, timeout, require_tool)
        except assistant.AssistantError as e2:
            raise ClaudeError(f"{e}; and Codex: {e2}") from e2


def _ask_codex(config: assistant.Settings, prompt: str, tools: list[str], model: str, timeout: float,
               require_tool: str | None) -> Answer:
    """A connector run through Codex's own apps, on Codex's own model tiers where they're set up."""
    if config.provider == "agy" and config.fallback:
        config = config.fallback
    text, called, output = assistant.ask_tools(config.agy_tier(model), prompt, tools, timeout)
    if require_tool and require_tool not in called:
        raise ClaudeError(f"Codex never called the stand-in for {require_tool} (called {called})")
    return Answer(text, called, output)


def _codex_can_stand_in(config: assistant.Settings, tools: list[str], e: ClaudeError) -> bool:
    """Whether Codex may do a connector run Claude failed at (owner, 2026-12-27: Claude where possible, "failing
    that, we can use Codex"): Codex is the text side's stand-in too, has every tool, isn't used up, and nothing
    can happen twice (the run only reads or takes a label off, or Claude never got as far as a change)."""
    return (config.provider == "agy" and config.fallback is not None and config.fallback.provider == "codex"
            and bool(assistant.codex_tools(tools))
            and all(t == "ToolSearch" or t in assistant.CODEX_TOOLS for t in tools)
            and (e.untouched or all(t in assistant.REPEATABLE for t in tools))
            and not assistant.codex_limited_until())


def _changed_nothing(called: list[str]) -> bool:
    return all(t in assistant.REPEATABLE for t in called)


def _ask_claude(config: assistant.Settings, prompt: str, tools: list[str], model: str, timeout: float,
                attempts: int, require_tool: str | None, connect_wait: float) -> Answer:
    st = _block_state()
    if st.get("until", 0) > time.time():
        raise Blocked(f"API refusing us since {time.strftime('%H:%M', time.localtime(st['since']))}; "
                      f"next try after {time.strftime('%H:%M', time.localtime(st['until']))}", untouched=True)
    if config.provider == "claude":                  # the rule's tier, mapped by [assistant]
        model, effort = config.claude_tier(model)
    else:                                            # Claude only for connectors: the rule's own model
        model, effort = model or "opus", ""
    effort = effort if effort in CLAUDE_EFFORTS else ""
    problem, untouched = "", True
    for _ in range(attempts):
        try:
            ans = _ask_once(prompt, tools, model, timeout, connect_wait, effort=effort)
        except ClaudeError as e:
            problem = str(e)
            untouched = untouched and e.untouched
            if BLOCK_RE.search(problem):        # retrying straight away only adds to it
                _set_blocked(problem)
                raise Blocked(f"API refused: {problem[-120:]}", untouched=untouched) from e
            continue
        untouched = untouched and _changed_nothing(ans.tools_called)
        if re.match(r"(Failed to authenticate|API Error: 40[13]|Please run /login)", ans.text):  # not a real answer
            _set_blocked(ans.text)
            raise Blocked(f"API refused: {ans.text[-120:]}", untouched=untouched)
        _clear_blocked()
        if any(tag in ans.text for tag in ("<invoke", "<parameter", "</invoke")):
            problem = f"garbled answer {ans.text[:80]!r}"
        elif require_tool and require_tool not in ans.tools_called:
            problem = f"never called {require_tool} (called {ans.tools_called})"
        else:
            return ans
    raise ClaudeError(f"no usable answer after {attempts} tries: {problem}", untouched=untouched)


CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh", "max")


def _ask_once(prompt: str, tools: list[str], model: str, timeout: float,
              connect_wait: float, effort: str = "") -> Answer:
    allowed = ["ToolSearch", *tools]
    web = [t for t in tools if t in WEB_TOOLS]
    cmd = " ".join([
        "cd /tmp && DISABLE_AUTOUPDATER=1", CLAUDE, "-p", "--input-format stream-json",
        "--tools", ",".join(["ToolSearch", *web]), "--allowedTools", shlex.quote(" ".join(allowed)),
        *(["--strict-mcp-config"] if web else []),       # no connectors loaded at all
        "--permission-mode dontAsk", "--model", shlex.quote(model),
        *(["--effort", shlex.quote(effort)] if effort else []),
        "--no-session-persistence", "--disable-slash-commands",
        "--output-format stream-json --verbose",
    ])
    # Own process group, so a hung try is killed whole (proot, bash, claude).
    proc = subprocess.Popen([PROOT_DISTRO, "login", DISTRO, "--", "bash", "-lc", cmd],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, start_new_session=True)
    time.sleep(connect_wait)                      # let claude.ai connectors connect
    message = {"type": "user", "message": {"role": "user", "content": prompt}}
    try:
        stdout, stderr = proc.communicate(json.dumps(message) + "\n", timeout=timeout)
    except subprocess.TimeoutExpired as e:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()
        raise ClaudeError(f"no answer within {timeout:.0f}s") from e
    if proc.returncode != 0:
        ans = parse_stream(stdout)               # its text: the CLI's own one-line reason, if it gave one
        raise ClaudeError(ans.text[:300] if ans.text else (stderr or stdout).strip()[-300:] or f"exit {proc.returncode}",
                          untouched=_changed_nothing(ans.tools_called))
    return parse_stream(stdout)


def parse_stream(stdout: str) -> Answer:
    """stream-json events -> Answer: tool_use names, tool_result text, final result."""
    text, called, outputs = "", [], []
    for line in stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        if ev.get("type") == "result":
            text = ev.get("result") or ""
        if ev.get("type") == "rate_limit_event" and isinstance(ev.get("rate_limit_info"), dict):
            from . import usage                  # how much of Claude's allowance is used (usage.py)
            usage.note_claude(ev["rate_limit_info"])
        message = ev.get("message")             # some events carry plain text here (a notice, a warning)
        for c in (message.get("content") or [] if isinstance(message, dict) else []):
            if not isinstance(c, dict):
                continue
            if c.get("type") == "tool_use":
                called.append(c.get("name", ""))
            elif c.get("type") == "tool_result":
                content = c.get("content")
                outputs.append(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False))
    return Answer(text.strip(), called, "\n".join(outputs))
