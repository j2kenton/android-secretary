"""Provider routing and headless protocol checks with no device or account access."""

import io
import json
import signal
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from automations import __main__ as cli, actions, android, assistant, calendar_copy, claude, doctor


class Routing(unittest.TestCase):
    def config(self, content):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "private.toml")
            path.write_text(content, encoding="utf-8")
            with patch.object(assistant.paths, "PRIVATE", path):
                return assistant.settings()

    def test_claude_is_default_for_both_kinds_of_request(self):
        config = self.config("")
        self.assertEqual(config.route(False), "claude")
        self.assertEqual(config.route(True), "claude")

    def test_antigravity_borrows_codexs_connectors(self):
        self.assertEqual(self.config('[assistant]\nprovider = "agy"').route(True), "codex")
        self.assertEqual(self.config('[assistant]\nprovider = "agy"\nconnector_provider = "claude"').route(True), "claude")

    def test_text_uses_the_selected_provider_and_connector_requires_opt_in(self):
        config = self.config('[assistant]\nprovider = "agy"\nconnector_provider = "off"\nmodel = "test-model"')
        with patch.object(assistant, "settings", return_value=config), \
                patch.object(assistant, "ask", return_value="a reply") as text, \
                patch.object(claude, "_ask_once") as connector:
            self.assertEqual(claude.ask("fictional input", [], timeout=10), claude.Answer("a reply", [], ""))
            text.assert_called_once_with(config, "fictional input", assistant.AGY_MIN_TIMEOUT)   # at least that long
            with self.assertRaisesRegex(claude.ClaudeError, "no connectors of its own"):
                claude.ask("fictional input", ["ToolSearch"])
            connector.assert_not_called()
            text.assert_called_once()

    def test_codex_reasoning_effort(self):
        config = self.config('[assistant]\nprovider = "codex"\nmodel = "m1"\nreasoning_effort = "high"')
        argv, _ = assistant.invocation(config, "fictional")
        self.assertIn("--model=m1", argv)
        self.assertIn('model_reasoning_effort="high"', argv)
        tool_argv, _ = assistant.codex_tool_invocation(config, "fictional", ["mcp__claude_ai_Gmail__search_threads"])
        self.assertIn('model_reasoning_effort="high"', tool_argv)
        self.assertNotIn("model_reasoning_effort", " ".join(assistant.invocation(self.config('[assistant]\nprovider = "codex"'), "x")[0]))
        with self.assertRaisesRegex(assistant.AssistantError, "reasoning_effort"):
            self.config('[assistant]\nprovider = "codex"\nreasoning_effort = "max; rm"')

    def test_codex_connector_uses_its_default_model_with_antigravity(self):
        config = assistant.Settings("agy", "codex", "gemini-4-neon-high")
        text_argv, _ = assistant.invocation(config, "fictional")
        connector_argv, _ = assistant.codex_tool_invocation(
            config, "fictional", ["mcp__claude_ai_Gmail__search_threads"])
        self.assertIn("--model=gemini-4-neon-high", text_argv)
        self.assertNotIn("--model=gemini-4-neon-high", connector_argv)

    def test_antigravity_gets_more_time(self):
        config = assistant.Settings("agy", "claude")
        with patch.object(assistant, "settings", return_value=config), \
                patch.object(assistant, "ask", return_value="ok") as text:
            claude.ask("fictional", [], timeout=60)
        self.assertEqual(text.call_args.args[2], assistant.AGY_MIN_TIMEOUT)

    def test_codex_uses_its_own_connectors_by_default(self):
        config = self.config('[assistant]\nprovider = "codex"')
        self.assertEqual(config.route(True), "codex")
        tools = ["ToolSearch", "mcp__claude_ai_Gmail__search_threads", "mcp__claude_ai_Gmail__get_thread"]
        with patch.object(assistant, "settings", return_value=config), \
                patch.object(assistant, "ask_tools", return_value=(
                    "t1 | A: b", ["mcp__claude_ai_Gmail__search_threads"], '{"thread_id": "t1"}')) as run, \
                patch.object(claude, "_ask_once") as claude_run:
            ans = claude.ask("fictional", tools, require_tool="mcp__claude_ai_Gmail__search_threads", timeout=9)
            run.assert_called_once_with(config, "fictional", tools, 9)
            claude_run.assert_not_called()
        self.assertEqual(ans.tool_output, '{"thread_id": "t1"}')
        with patch.object(assistant, "settings", return_value=config), \
                patch.object(assistant, "ask_tools", return_value=("made up", [], "")):
            with self.assertRaisesRegex(claude.ClaudeError, "never called"):
                claude.ask("fictional", tools, require_tool="mcp__claude_ai_Gmail__search_threads")

    def test_codex_connector_run_switches_on_only_the_stand_ins(self):
        argv, prompt = assistant.codex_tool_invocation(
            assistant.Settings("codex", "codex"), "fictional",
            ["ToolSearch", "mcp__claude_ai_Gmail__search_threads", "mcp__claude_ai_Gmail__unlabel_thread"])
        line = " ".join(argv)
        gmail = assistant.CODEX_APPS["gmail"]
        self.assertIn("apps._default.enabled=false", line)
        self.assertIn(f"apps.{gmail}.default_tools_enabled=false", line)
        enabled = sorted(a.split(".tools.")[1].split(".")[0] for a in argv if a.endswith(".enabled=true") and ".tools." in a)
        self.assertEqual(enabled, ["batch_modify_email", "read_email_thread", "search_emails"])
        self.assertNotIn("send", line)
        self.assertNotIn(assistant.CODEX_APPS["google_calendar"], line)
        self.assertNotIn("--disable apps", line)
        self.assertIn("--disable shell_tool", line)
        self.assertIn("a \"thread id\" below always means `thread_id`", prompt)
        _argv, prompt = assistant.codex_tool_invocation(assistant.Settings("codex", "codex"),
                                                        "Search 'label:\"@FE\" newer_than:2d' and 'label:\"My List\"'",
                                                        ["mcp__claude_ai_Gmail__search_threads"])
        self.assertIn("'label:@fe newer_than:2d' and 'label:my-list'", prompt)

    def test_codex_connector_run_refuses_any_other_tool(self):
        allowed = assistant.codex_tools(["mcp__claude_ai_Gmail__search_threads"])
        call = lambda tool: json.dumps({"type": "item.completed", "item": {"type": "mcp_tool_call", "tool": tool,
                                                                         "result": {"emails": [{"thread_id": "abc"}]}}})
        done = [json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "abc | A: b"}}),
                json.dumps({"type": "turn.completed"})]
        text, called, output = assistant.parse_codex_tools("\n".join([call("gmail.search_emails"), *done]), allowed)
        self.assertEqual((text, called), ("abc | A: b", ["mcp__claude_ai_Gmail__search_threads"]))
        self.assertIn('"thread_id": "abc"', output)
        with self.assertRaisesRegex(assistant.AssistantError, "outside this rule's list"):
            assistant.parse_codex_tools("\n".join([call("gmail.send_email"), *done]), allowed)

    def test_connector_opt_in_uses_the_existing_claude_runner(self):
        config = self.config('[assistant]\nprovider = "agy"\nconnector_provider = "claude"')
        answer = claude.Answer("a reply", ["connector"], "result")
        with patch.object(assistant, "settings", return_value=config), \
                patch.object(assistant, "ask") as text, \
                patch.object(claude, "_ask_once", return_value=answer) as connector:
            self.assertIs(claude.ask("fictional input", ["connector"], require_tool="connector"), answer)
            connector.assert_called_once()
            text.assert_not_called()

    def test_invalid_assistant_configuration_fails_before_either_provider(self):
        with self.assertRaises(assistant.AssistantError):
            self.config('[assistant]\nprovider = "typo"')
        with self.assertRaises(assistant.AssistantError):
            self.config('[assistant\nprovider = "agy"')

    def test_card_prefills_selected_session_without_submitting(self):
        config = self.config('[assistant]\nprovider = "antigravity"')
        with patch.object(assistant, "settings", return_value=config):
            command = android.cmd_ask_assistant("fictional\r\ninput")
        self.assertIn("send-keys -t =agy: -l 'fictional input'", command)
        self.assertLess(command.index("=agy:"), command.index("=claude:"))      # another open session if that one isn't
        self.assertIn("termux-toast", command)
        self.assertNotIn("Enter", command)
        self.assertNotRegex(command, r"[\r\n]")

    def test_group_question_uses_the_selected_session(self):
        config = assistant.Settings("codex", "off")
        with patch.object(assistant, "settings", return_value=config), \
                patch.object(actions.grp, "open_questions", return_value=[{"question": "Fictional question?"}]), \
                patch.object(actions.grp, "questions_prompt", return_value="Fictional question?"), \
                patch.object(actions.cards, "_own_card") as card:
            actions._questions_card()
        self.assertEqual(card.call_args.args[3][0][0], "🤖 Ask Codex")
        self.assertIn("send-keys -t =codex: -l 'Fictional question?'", card.call_args.args[3][0][1])

    def test_alternate_provider_error_is_not_retried(self):
        config = self.config('[assistant]\nprovider = "codex"')
        with patch.object(assistant, "settings", return_value=config), \
                patch.object(assistant, "ask", side_effect=assistant.AssistantError("rate limit")) as ask:
            with self.assertRaisesRegex(claude.ClaudeError, "rate limit"):
                claude.ask("fictional input", [])
        ask.assert_called_once()


class Commands(unittest.TestCase):
    def test_assistant_provider_and_fictional_check(self):
        out = io.StringIO()
        config = assistant.Settings("agy", "off")
        with patch.object(assistant, "settings", return_value=config), redirect_stdout(out), \
                patch.object(claude, "ask", return_value=claude.Answer("ANDROID_SECRETARY_OK", [], "")) as ask:
            self.assertEqual(cli.main(["assistant-provider"]), 0)
            self.assertEqual(cli.main(["assistant-check"]), 0)
        self.assertEqual(out.getvalue().splitlines(), ["agy", "Antigravity answered the test prompt"])
        ask.assert_called_once_with("Reply with exactly ANDROID_SECRETARY_OK", [], timeout=90,
                                    attempts=1, connect_wait=0, config=config)

    def test_invalid_settings_fail_both_doctor_and_validate(self):
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "private.toml")
            path.write_text('[assistant]\nprovider = "typo"\n', encoding="utf-8")
            with patch.object(assistant.paths, "PRIVATE", path), \
                    patch.object(doctor.paths, "ROOT", path.parent), redirect_stderr(err):
                self.assertEqual(cli.main(["validate"]), 2)
                self.assertFalse(doctor.private_settings()[0])
                self.assertFalse(doctor.selected_assistant()[0])
        self.assertIn("provider must be", err.getvalue())

    def test_doctor_reports_connector_problem_with_alternate_provider(self):
        with patch.object(assistant, "settings", return_value=assistant.Settings("codex", "claude")), \
                patch.object(doctor, "_ok", return_value=True), \
                patch.object(doctor, "claude", return_value=(False, "sign in to Claude")):
            ok, message = doctor.selected_assistant()
        self.assertFalse(ok)
        self.assertIn("sign in to Claude", message)

    def test_stale_calendar_approval_leaves_the_card_and_state_alone(self):
        with patch.object(assistant, "settings", return_value=assistant.Settings("agy", "off")), \
                patch.object(android, "toast") as toast, patch.object(android, "remove") as remove, \
                patch.object(calendar_copy, "answer") as answer:
            self.assertEqual(cli.main(["calcopy", "yes", "fictional-event"]), 1)
        toast.assert_called_once()
        remove.assert_not_called()
        answer.assert_not_called()


class Protocol(unittest.TestCase):
    def test_notification_text_is_only_passed_on_stdin(self):
        for provider in ("codex", "agy"):
            with self.subTest(provider=provider):
                argv, stdin = assistant.invocation(assistant.Settings(provider, "off"), "fictional input")
                self.assertNotIn("fictional input", " ".join(argv))
                self.assertIn("fictional input", stdin)

    def test_codex_requires_completed_turn_and_refuses_tool_events(self):
        answer = '{"type":"item.completed","item":{"type":"agent_message","text":"  a reply  "}}\n'
        complete = '{"type":"turn.completed"}\n'
        self.assertEqual(assistant.parse_reply("codex", answer + complete), "a reply")
        warning = '{"type":"item.completed","item":{"type":"error","message":"warning"}}\n'
        self.assertEqual(assistant.parse_reply("codex", warning + answer + complete), "a reply")
        with self.assertRaises(assistant.AssistantError):
            assistant.parse_reply("codex", answer)
        with self.assertRaises(assistant.AssistantError):
            assistant.parse_reply("codex", '{"type":"item.started","item":{"type":"command_execution"}}\n'
                                  + answer + complete)

    def test_antigravity_requires_success_and_refuses_tool_events(self):
        result = {"event": "result", "result": {"status": "SUCCESS", "response": "a reply{}\na reply",
                                                "structured_output": {"answer": "a reply"}}}
        init = {"event": "init", "init": {"agent": assistant.AGY_AGENT_NAME, "permission_mode": "strict"}}
        before = json.dumps(init) + "\n"
        self.assertEqual(assistant.parse_reply("agy", before + json.dumps(result)), "a reply")
        with self.assertRaisesRegex(assistant.AssistantError, "restricted assistant session"):
            assistant.parse_reply("agy", json.dumps(result))
        with self.assertRaises(assistant.AssistantError):
            assistant.parse_reply("agy", before + '{"event":"step_update","step_update":{"step_type":"tool"}}\n'
                                  + json.dumps(result))
        missing_structured = {"event": "result", "result": {"status": "SUCCESS", "response": "plain text"}}
        with self.assertRaisesRegex(assistant.AssistantError, "no completed answer"):
            assistant.parse_reply("agy", before + json.dumps(missing_structured))
        result["result"]["status"] = "ERROR"
        with self.assertRaises(assistant.AssistantError):
            assistant.parse_reply("agy", before + json.dumps(result))

    def test_codex_disables_independent_tools_before_launch(self):
        argv, _ = assistant.invocation(assistant.Settings("codex", "off"), "fictional input")
        disabled = {argv[i + 1] for i, value in enumerate(argv) if value == "--disable"}
        self.assertTrue({"shell_tool", "unified_exec", "view_image", "computer_use", "browser_use",
                         "image_generation"} <= disabled)

    def test_timeout_gives_workspace_cleanup_time_before_killing(self):
        config = assistant.Settings("codex", "off")
        timeout = subprocess.TimeoutExpired("codex", 1)
        with patch.object(subprocess, "Popen") as popen, \
                patch.object(assistant.os, "killpg", create=True) as killpg:
            proc = popen.return_value
            proc.pid = 42
            proc.communicate.side_effect = [timeout, timeout, ("", "")]
            with self.assertRaisesRegex(assistant.AssistantError, "no Codex answer"):
                assistant.ask(config, "fictional input", timeout=1)
        self.assertEqual([call.args for call in killpg.call_args_list],
                         [(42, signal.SIGTERM), (42, signal.SIGKILL)])

    def test_cli_failure_identifies_common_error_without_exposing_stderr(self):
        config = assistant.Settings("agy", "off")
        with patch.object(subprocess, "Popen") as popen:
            proc = popen.return_value
            proc.returncode = 1
            proc.communicate.return_value = ("", "authentication required: fictional input")
            with self.assertRaisesRegex(assistant.AssistantError, r"^Antigravity couldn't authenticate in Ubuntu; check its sign-in$"):
                assistant.ask(config, "fictional input", timeout=5)


class CodexUsageLimit(unittest.TestCase):
    """Codex's plan used up: Gmail and Calendar go through Claude until it lifts, then back to Codex."""

    SAID = json.dumps({"type": "error", "message": "You’ve hit your usage limit. Upgrade to Pro (https://example.com), "
                                                   "or try again at Dec 14th, 2026 1:18 PM."})
    CFG = assistant.Settings(provider="agy", connector_provider="codex")

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.enterContext(patch.object(assistant, "LIMIT_FILE", Path(d.name) / "codex-limit.json"))
        self.enterContext(patch.object(assistant, "_cli_offset", return_value=0))      # Ubuntu's clock: UTC

    def test_reads_when_it_lifts(self):
        until = assistant._usage_limit("{\"type\": \"thread.started\"}\n" + self.SAID)
        import time
        self.assertEqual(time.strftime("%Y-%m-%d %H:%M", time.gmtime(until)), "2026-12-14 13:18")   # in Codex's zone
        self.assertIsNone(assistant._usage_limit(json.dumps({"type": "error", "message": "something else"})))

    def test_a_time_alone_is_the_next_one_in_codexs_zone_and_no_time_is_not_known(self):
        """Owner, 2026-12-16: "try again at 9:00 AM" (09:00 UTC, 11:00 in Israel) was shown as "back in 27 min"
        at 11:24, an hour made up. "Don't guess ... If you don't know, you don't know"."""
        import calendar
        said = lambda m: json.dumps({"type": "error", "message": m})                    # noqa: E731
        at_0840 = calendar.timegm((2026, 12, 16, 8, 40, 0))
        nine = calendar.timegm((2026, 12, 16, 9, 0, 0))
        msg = "You've hit your usage limit. Upgrade to Pro or try again at 9:00 AM."
        self.assertEqual(assistant._usage_limit(said(msg), now=at_0840), nine)
        self.assertEqual(assistant._usage_limit(said(msg), now=nine + 60), nine + 86400)   # gone today: tomorrow
        self.assertEqual(assistant._usage_limit(said(msg), now=at_0840 - 7200, offset=lambda: 7200),
                         nine - 7200)                                     # a zone 2h ahead: 07:00 UTC
        self.assertEqual(assistant._usage_limit(said("You've hit your usage limit. Upgrade to Pro.")),
                         assistant.UNKNOWN)
        self.assertEqual(assistant._usage_limit(said(msg), offset=lambda: None), assistant.UNKNOWN)
        assistant._note_limit(assistant.UNKNOWN)
        st = json.loads(assistant.LIMIT_FILE.read_text())
        self.assertIs(st["known"], False)
        self.assertTrue(assistant.codex_limited_until())                   # refusing, tried again in an hour
        self.assertIn("not known", str(assistant.Limited(assistant.UNKNOWN)))

    def test_falls_back_to_claude_and_remembers(self):
        claude_answer = claude.Answer("OK", ["mcp__claude_ai_Gmail__search_threads"], "")
        with patch.object(assistant, "_usage_limit", return_value=4102444800.0), \
             patch.object(assistant, "_run", side_effect=lambda *a: (assistant._note_limit(4102444800.0),
                                                                    (_ for _ in ()).throw(assistant.Limited(4102444800.0)))), \
             patch.object(claude, "_ask_once", return_value=claude_answer) as via_claude:
            ans = claude.ask("p", ["mcp__claude_ai_Gmail__search_threads"], config=self.CFG)
            self.assertEqual(ans.text, "OK")
            self.assertEqual(assistant.codex_limited_until(), 4102444800.0)
            with patch.object(assistant, "ask_tools") as codex:          # the next run doesn't even try Codex
                claude.ask("p", ["mcp__claude_ai_Gmail__search_threads"], config=self.CFG)
                codex.assert_not_called()
        self.assertEqual(via_claude.call_count, 2)

    def test_back_to_codex_once_it_lifts(self):
        assistant._note_limit(1000.0)                                     # long past
        self.assertEqual(assistant.codex_limited_until(), 0)
        with patch.object(assistant, "ask_tools", return_value=("OK", ["x"], "")) as codex:
            claude.ask("p", ["mcp__claude_ai_Gmail__search_threads"], config=self.CFG)
        codex.assert_called_once()

    def test_other_failures_are_not_mistaken_for_it(self):
        with patch.object(assistant, "ask_tools", side_effect=assistant.AssistantError("Codex exited with code 1")), \
             patch.object(claude, "_ask_once") as via_claude:
            with self.assertRaises(claude.ClaudeError):
                claude.ask("p", ["mcp__claude_ai_Gmail__search_threads"], config=self.CFG)
        via_claude.assert_not_called()


class ClaudeConnectorsFirst(unittest.TestCase):
    """Owner, 2026-12-27: Gmail and Calendar through Claude where possible; "failing that, we can use Codex"."""

    SEARCH = "mcp__claude_ai_Gmail__search_threads"
    CREATE = "mcp__claude_ai_Google_Calendar__create_event"
    CFG = assistant.Settings(provider="agy", connector_provider="claude",
                             fallback=assistant.Settings(provider="codex", connector_provider="claude", model="terra"))

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.enterContext(patch.object(assistant, "LIMIT_FILE", Path(d.name) / "codex-limit.json"))
        self.enterContext(patch.object(assistant, "AGY_LIMIT_FILE", Path(d.name) / "agy-limit.json"))
        self.enterContext(patch.object(claude, "BLOCK_FILE", str(Path(d.name) / "blocked.json")))

    def run_with(self, tools, claude_side, codex=("OK", [SEARCH, CREATE], "")):
        with patch.object(claude, "_ask_once", side_effect=claude_side) as via_claude, \
             patch.object(assistant, "ask_tools", return_value=codex) as via_codex:
            try:
                out = claude.ask("p", tools, attempts=1, config=self.CFG).text
            except claude.ClaudeError as e:
                out = e
        return out, via_claude.call_count, via_codex

    def test_claude_does_it_and_codex_is_not_asked(self):
        out, n, codex = self.run_with([self.CREATE], [claude.Answer("OK", [self.CREATE], "")])
        self.assertEqual((out, n), ("OK", 1))
        codex.assert_not_called()

    def test_a_failed_read_goes_to_codex_on_its_own_model(self):
        out, _, codex = self.run_with(["ToolSearch", self.SEARCH], claude.ClaudeError("no answer within 120s"))
        self.assertEqual(out, "OK")
        self.assertEqual(codex.call_args.args[0].model, "terra")

    def test_a_change_is_never_done_twice(self):
        """Claude hung: the event may be there already, so Codex must not add it again."""
        out, _, codex = self.run_with([self.CREATE], claude.ClaudeError("no answer within 120s"))
        self.assertIsInstance(out, claude.ClaudeError)
        codex.assert_not_called()
        out, _, codex = self.run_with([self.CREATE], claude.ClaudeError("You've hit your limit", untouched=True))
        self.assertEqual(out, "OK")                                   # refused before it did anything
        codex.assert_called_once()

    def test_a_tool_codex_lacks_stays_a_failure(self):
        out, _, codex = self.run_with(["mcp__claude_ai_Gmail__list_drafts"], claude.ClaudeError("x", untouched=True))
        self.assertIsInstance(out, claude.ClaudeError)
        codex.assert_not_called()

    def test_what_claudes_gmail_cannot_do_goes_straight_to_codex(self):
        out, n, codex = self.run_with([self.SEARCH, "gmail_read_attachment"], [])
        self.assertEqual((out, n), ("OK", 0))
        codex.assert_called_once()
        assistant._note_limit(4102444800.0)                           # used up: it waits, never a run without the headers
        out, n, codex = self.run_with([self.SEARCH, "gmail_read_attachment"], [])
        self.assertIsInstance(out, claude.ClaudeError)
        self.assertEqual(n, 0)
        codex.assert_not_called()

    def test_codexs_wrapper_is_let_through_but_nothing_else(self):
        """Codex 0.180 (2026-12-27): every app call comes inside a "tool_call" named exec; all of them failed."""
        item = lambda **i: json.dumps({"type": "item.completed", "item": i})           # noqa: E731
        done = [item(type="agent_message", text="1"), json.dumps({"type": "turn.completed"})]
        allowed = assistant.codex_tools(["mcp__claude_ai_Google_Calendar__list_events"])
        call = item(type="mcp_tool_call", tool="google_calendar.search_events", result={})
        text, called, _ = assistant.parse_codex_tools("\n".join([item(type="tool_call", tool="exec"), call, *done]), allowed)
        self.assertEqual((text, called), ("1", ["mcp__claude_ai_Google_Calendar__list_events"]))
        for bad in (item(type="tool_call", tool="shell"), item(type="file_change"), item(type="command_execution"),
                    item(type="mcp_tool_call", tool="google_calendar.create_event", result={})):
            with self.assertRaises(assistant.AssistantError):
                assistant.parse_codex_tools("\n".join([item(type="tool_call", tool="exec"), bad, *done]), allowed)
        with self.assertRaises(assistant.AssistantError):             # a text-only run still has no tools at all
            assistant.parse_reply("codex", "\n".join([item(type="tool_call", tool="exec"), *done]))


class AdbHeals(unittest.TestCase):
    def test_a_dropped_adb_is_reconnected_but_not_hammered(self):
        android._healing.update(last=-android.HEAL_EVERY, busy=False)
        with patch.object(android, "TESTING", False), \
             patch.object(android, "adb_reconnect", return_value="127.0.0.1:5555") as reconnect, \
             patch.object(android.threading, "Thread") as thread:
            thread.side_effect = lambda target, **kw: type("T", (), {"start": lambda self: target()})()
            self.assertTrue(android.heal_adb())
            self.assertFalse(android.heal_adb())                 # not again within ten minutes
        reconnect.assert_called_once_with(scan=False)
        self.assertFalse(android._healing["busy"])


class ClaudeModelChoice(unittest.TestCase):
    CFG = assistant.Settings(provider="claude", connector_provider="claude", model="claude-sonnet-5-5",
                             reasoning_effort="medium", heavy_model="claude-opus-5-5", heavy_effort="high",
                             small_model="claude-haiku-5-5", small_effort="low")

    def used(self, cfg, **kw):
        with patch.object(claude, "_ask_once", return_value=claude.Answer("OK", [], "")) as once:
            claude.ask("p", [], config=cfg, **kw)
        return once.call_args.args[2], once.call_args.kwargs["effort"]

    def test_each_tier_gets_its_model_and_effort(self):
        self.assertEqual(self.used(self.CFG), ("claude-sonnet-5-5", "medium"))                  # everyday
        self.assertEqual(self.used(self.CFG, model="sonnet"), ("claude-sonnet-5-5", "medium"))
        self.assertEqual(self.used(self.CFG, model="opus"), ("claude-opus-5-5", "high"))         # careful
        self.assertEqual(self.used(self.CFG, model="haiku"), ("claude-haiku-5-5", "low"))        # tiny

    def test_unset_keeps_each_rules_own_model(self):
        plain = assistant.Settings(provider="claude")
        self.assertEqual(self.used(plain), ("opus", ""))
        self.assertEqual(self.used(plain, model="haiku"), ("haiku", ""))

    def test_settings_are_read_and_checked(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "private.toml"
            f.write_text('[assistant]\nprovider = "claude"\nheavy_model = "claude-opus-5-5"\nheavy_effort = "high"\n')
            with patch.object(assistant.paths, "PRIVATE", f):
                self.assertEqual(assistant.settings().claude_tier("opus"), ("claude-opus-5-5", "high"))
                f.write_text('[assistant]\nheavy_effort = "loud"\n')
                with self.assertRaises(assistant.AssistantError):
                    assistant.settings()


class AntigravityTiers(unittest.TestCase):
    TOML = """[assistant]
provider = "agy"
connector_provider = "claude"
model = "claude-sonnet-5-5"
heavy_model = "claude-opus-5-5"

[assistant.agy]
model = "gemini-4-hydrogen-medium"
heavy_model = "gemini-4-carbon-high"
small_model = "gemini-4-hydrogen-low"
"""

    def cfg(self, text):
        import tomllib
        return assistant.parse_settings(tomllib.loads(text))

    def test_each_tier_gets_its_antigravity_model(self):
        cfg = self.cfg(self.TOML)
        seen = []
        with patch.object(assistant, "ask", side_effect=lambda c, p, t: seen.append(c.model) or "OK"):
            for tier in ("", "sonnet", "opus", "haiku"):
                claude.ask("p", [], model=tier, config=cfg)
        self.assertEqual(seen, ["gemini-4-hydrogen-medium", "gemini-4-hydrogen-medium",
                                "gemini-4-carbon-high", "gemini-4-hydrogen-low"])

    def test_effort_flag_only_when_set(self):
        cfg = self.cfg(self.TOML)
        argv, _ = assistant.invocation(cfg.agy_tier("opus"), "p")
        self.assertIn("--model=gemini-4-carbon-high", argv)
        self.assertFalse(any(a.startswith("--effort") for a in argv))
        argv, _ = assistant.invocation(assistant.replace(cfg, reasoning_effort="low"), "p")
        self.assertIn("--effort=low", argv)

    def test_connectors_never_get_a_gemini_model(self):
        cfg = self.cfg(self.TOML)
        with patch.object(claude, "_ask_once", return_value=claude.Answer("OK", ["t"], "")) as once:
            claude.ask("p", ["t"], model="opus", config=cfg)
        self.assertEqual((once.call_args.args[2], once.call_args.kwargs["effort"]), ("opus", ""))

    def test_switching_back_to_claude_uses_the_top_keys(self):
        cfg = self.cfg(self.TOML.replace('provider = "agy"', 'provider = "claude"'))
        self.assertEqual(cfg.claude_tier("opus")[0], "claude-opus-5-5")
        self.assertEqual(cfg.claude_tier("")[0], "claude-sonnet-5-5")


class StreamParsing(unittest.TestCase):
    def test_events_with_plain_text_messages_are_skipped(self):
        out = "\n".join(json.dumps(e) for e in (
            {"type": "system", "message": "Connector reconnecting"}, "just a string", [1, 2],
            {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "t"}]}},
            {"type": "result", "result": "OK"}))
        ans = claude.parse_stream(out)
        self.assertEqual((ans.text, ans.tools_called), ("OK", ["t"]))


class CodexTiers(unittest.TestCase):
    TOML = """[assistant]
provider = "codex"
model = "claude-sonnet-5-5"

[assistant.agy]
model = "gemini-4-neon-medium"
heavy_model = "gemini-4-neon-high"

[assistant.codex]
model = "gpt-6.1-terra"
reasoning_effort = "medium"
heavy_model = "gpt-6.2-sol"
heavy_effort = "high"
small_model = "gpt-6-luna"
small_effort = "low"
"""

    def setUp(self):
        import tomllib
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.enterContext(patch.object(assistant, "LIMIT_FILE", Path(d.name) / "codex-limit.json"))
        self.enterContext(patch.object(assistant, "_cli_offset", return_value=0))
        self.cfg = assistant.parse_settings(tomllib.loads(self.TOML))

    def test_each_tier_gets_its_codex_model_and_effort(self):
        seen = []
        with patch.object(assistant, "ask", side_effect=lambda c, p, t: seen.append(c.codex_model_args()) or "OK"):
            for tier in ("", "opus", "haiku"):
                claude.ask("p", [], model=tier, config=self.cfg)
        self.assertEqual(seen, [["--model=gpt-6.1-terra", "-c", 'model_reasoning_effort="medium"'],
                                ["--model=gpt-6.2-sol", "-c", 'model_reasoning_effort="high"'],
                                ["--model=gpt-6-luna", "-c", 'model_reasoning_effort="low"']])

    def test_connector_runs_use_the_tier_too(self):
        with patch.object(assistant, "ask_tools", return_value=("OK", ["t"], "")) as tools:
            claude.ask("p", ["mcp__claude_ai_Gmail__search_threads"], model="opus", config=self.cfg)
        self.assertIn("--model=gpt-6.2-sol", tools.call_args.args[0].codex_model_args())

    def test_while_codex_is_out_antigravity_and_claude_stand_in(self):
        assistant._note_limit(4102444800.0)
        with patch.object(assistant, "ask", side_effect=lambda c, p, t: f"{c.provider}:{c.model}") as text, \
             patch.object(claude, "_ask_once", return_value=claude.Answer("OK", ["t"], "")) as connectors:
            self.assertEqual(claude.ask("p", [], model="opus", config=self.cfg).text, "agy:gemini-4-neon-high")
            claude.ask("p", ["t"], config=self.cfg)
        connectors.assert_called_once()                    # Gmail/Calendar through Claude meanwhile

    def test_limit_found_mid_run_retries_on_the_stand_in(self):
        calls = []

        def run(c, p, t):
            calls.append(c.provider)
            if c.provider == "codex":
                raise assistant.Limited(4102444800.0)
            return "OK"
        with patch.object(assistant, "ask", side_effect=run):
            self.assertEqual(claude.ask("p", [], config=self.cfg).text, "OK")
        self.assertEqual(calls, ["codex", "agy"])


class CodexRecheck(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.enterContext(patch.object(assistant, "LIMIT_FILE", Path(d.name) / "codex-limit.json"))

    def test_tried_again_an_hour_later_not_before(self):
        import time
        assistant._note_limit(time.time() + 86400)
        self.assertTrue(assistant.codex_limited_until())                # just refused: stand-in
        st = json.loads(assistant.LIMIT_FILE.read_text())
        assistant.LIMIT_FILE.write_text(json.dumps({**st, "noted": time.time() - assistant.RECHECK}))
        self.assertEqual(assistant.codex_limited_until(), 0)            # an hour on: this run tries Codex
        self.assertTrue(assistant.codex_limited_until())                # the rest wait for its answer


class AntigravityBackup(unittest.TestCase):
    """Owner, 2026-12-20: on Neon, with Codex covering while Antigravity's quota is used up."""
    TOML = CodexTiers.TOML.replace('provider = "codex"', 'provider = "agy"\nconnector_provider = "codex"')

    def setUp(self):
        import tomllib
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.enterContext(patch.object(assistant, "LIMIT_FILE", Path(d.name) / "codex-limit.json"))
        self.enterContext(patch.object(assistant, "AGY_LIMIT_FILE", Path(d.name) / "agy-limit.json"))
        self.enterContext(patch.object(assistant, "_cli_offset", return_value=0))
        self.cfg = assistant.parse_settings(tomllib.loads(self.TOML))

    def test_codex_with_its_own_tiers_is_the_backup(self):
        self.assertEqual(self.cfg.fallback.provider, "codex")
        self.assertEqual(self.cfg.fallback.agy_tier("opus").model, "gpt-6.2-sol")
        self.assertIsNone(self.cfg.fallback.fallback)          # no loop between the two

    def test_a_quota_refusal_is_noted_without_a_made_up_time(self):
        proc = unittest.mock.MagicMock(returncode=1)
        proc.communicate.return_value = ("", "RESOURCE_EXHAUSTED: quota exceeded")
        with patch.object(subprocess, "Popen", return_value=proc):
            with self.assertRaises(assistant.Limited) as e:
                assistant._run(["agy"], "", 10, assistant.NAMES["agy"])
        self.assertIn("Antigravity", str(e.exception))
        self.assertIn("not known", str(e.exception))
        self.assertTrue(assistant.agy_limited_until())
        self.assertIs(json.loads(assistant.AGY_LIMIT_FILE.read_text())["known"], False)
        self.assertEqual(assistant.codex_limited_until(), 0)   # Codex's own note untouched

    def test_other_antigravity_failures_are_not_a_limit(self):
        proc = unittest.mock.MagicMock(returncode=1)
        proc.communicate.return_value = ("", "something else broke")
        with patch.object(subprocess, "Popen", return_value=proc):
            with self.assertRaises(assistant.AssistantError) as e:
                assistant._run(["agy"], "", 10, assistant.NAMES["agy"])
        self.assertNotIsInstance(e.exception, assistant.Limited)
        self.assertEqual(assistant.agy_limited_until(), 0)

    def test_refused_mid_run_the_work_goes_to_codex_then_straight_there(self):
        calls = []

        def run(c, p, t):
            calls.append(c.provider)
            if c.provider == "agy":
                assistant._note_limit(assistant.UNKNOWN, assistant.AGY_LIMIT_FILE)
                raise assistant.Limited(assistant.UNKNOWN, "Antigravity")
            return f"{c.provider}:{c.model}"
        with patch.object(assistant, "ask", side_effect=run):
            self.assertEqual(claude.ask("p", [], model="haiku", config=self.cfg).text, "codex:gpt-6-luna")
            claude.ask("p", [], config=self.cfg)
        self.assertEqual(calls, ["agy", "codex", "codex"])

    def test_both_out_fails_plainly(self):
        def run(c, p, t):
            raise assistant.Limited(assistant.UNKNOWN, assistant.NAMES[c.provider])
        with patch.object(assistant, "ask", side_effect=run):
            with self.assertRaises(claude.ClaudeError):
                claude.ask("p", [], config=self.cfg)

    def test_gmail_and_calendar_stay_on_codex(self):
        with patch.object(assistant, "ask_tools", return_value=("OK", ["t"], "")) as tools:
            claude.ask("p", ["mcp__claude_ai_Gmail__search_threads"], config=self.cfg)
        tools.assert_called_once()
