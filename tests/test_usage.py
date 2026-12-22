import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from automations import claude, usage

REAL_CODEX_PROBE = usage._codex_probe           # setUp replaces it


class UsageTests(unittest.TestCase):
    """Owner, 2026-12-14: a heads-up when an AI allowance runs low or out."""

    def setUp(self):
        d = Path(tempfile.mkdtemp())
        self.enterContext(mock.patch.object(usage, "STORE", d / "u.json"))
        self.enterContext(mock.patch.object(usage, "_codex_refusing", return_value=0))
        for probe in ("_agy", "_codex_probe", "_claude_probe"):
            self.enterContext(mock.patch.object(usage, probe))
        self.enterContext(mock.patch.object(usage, "_showing", return_value=True))

    def test_claude_figures_come_from_its_runs(self):
        ev = ('{"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "unifiedWindows": '
              '{"five_hour": {"utilization": 0.05, "resetsAt": 1797264600, "status": "allowed"}, '
              '"seven_day": {"utilization": 0.85, "resetsAt": 1797652800, "status": "allowed"}}}}')
        claude.parse_stream(ev + '\n{"type": "result", "result": "ok"}')
        rows = usage._load()["tools"]["Claude Code"]["rows"]
        self.assertEqual([(r["window"], r["used"]) for r in rows], [("5 hours", 0.05), ("week", 0.85)])

    def test_codex_and_antigravity_parsing(self):
        rows = usage.codex_rows({"primary": {"used_percent": 6.0, "window_minutes": 300, "resets_at": 1},
                                 "secondary": {"used_percent": 68.0, "window_minutes": 10080, "resets_at": 2}})
        self.assertEqual([(r["window"], r["used"]) for r in rows], [("5 hours", 0.06), ("week", 0.68)])
        data = {"command": {"data": {"groups": [
            {"name": "Gemini Models", "buckets": [{"id": "gemini-weekly", "window": "weekly",
                                                   "remaining_fraction": 0.96, "reset_time": "2026-12-20T14:28:33Z"}]},
            {"name": "Claude and GPT models", "buckets": [
                {"id": "x-weekly", "window": "weekly", "remaining_fraction": 0.0, "reset_time": "2026-12-16T12:12:53Z"},
                {"id": "x-5h", "window": "5h"}]}]}}}       # "disabled": no fraction
        got = usage.agy_rows(data)
        self.assertAlmostEqual(got["Antigravity Gemini"][0]["used"], 0.04)
        self.assertEqual(got["Antigravity Claude and GPT"][0]["used"], 1.0)
        self.assertEqual(len(got["Antigravity Claude and GPT"]), 1)

    def test_a_card_once_per_window_and_reset_a_line_each(self):
        usage._put("Codex", [{"window": "week", "used": 0.82, "resets": time.time() + 86400},
                             {"window": "5 hours", "used": 0.1, "resets": time.time() + 3600}])
        usage._put("Claude Code", [{"window": "5 hours", "used": 0.11, "resets": 1},
                                   {"window": "week", "used": 0.3, "resets": time.time() + 86400}])
        cards = []
        notify = lambda title, text, buttons, **kw: cards.append((title, text, buttons))
        self.assertEqual(len(usage.check(notify, "agy", {"agy": "gemini-4-neon-high"})), 1)
        self.assertEqual(usage.check(notify), [])                      # told already
        title, text, buttons = cards[0]
        self.assertEqual(title, "🔋 AI allowance running low")
        self.assertEqual(text.splitlines(), ["✅ Claude: 89% (5h) · 70% (wk)", "🔺 Codex: 90% (5h) · 18% (wk)",
                                             "Secretary: Antigravity (AGY Gemini)"])
        self.assertEqual(buttons, [("🔄 Refresh", "usage-card"), ("💤 30 min", "usage-snooze 0.5")])
        usage._put("Codex", [{"window": "week", "used": 1.0, "resets": time.time() + 86400}])
        self.assertEqual(len(usage.check(notify)), 1)                  # used up: a new card
        self.assertEqual(cards[-1][0], "🔋 AI allowance used up:")
        self.assertTrue(cards[-1][1].startswith("⛔ Codex (wk): resets tomorrow"))

    def test_resets_say_tomorrow_or_in_days(self):
        from datetime import datetime
        now = datetime(2026, 12, 14, 16, 0).timestamp()
        at = lambda d, h, m=0: datetime(2026, 12, d, h, m).timestamp()
        self.assertEqual(usage._soon(at(16, 14, 12), now), "in 2D")
        self.assertEqual(usage._soon(at(15, 1), now), "tomorrow")
        self.assertEqual(usage._soon(at(14, 19), now), "in 3h")
        self.assertEqual(usage._soon(at(14, 16, 40), now), "in 40 min")

    def test_colours_by_how_much_is_used(self):
        self.assertEqual([usage.mark(u) for u in (0, 0.5, 0.51, 0.79, 0.8, 0.99, 1.0)],
                         ["✅", "✅", "🟡", "🟡", "🔺", "🔺", "⛔"])
        usage._put("Claude Code", [{"window": "5 hours", "used": 0.11, "resets": 1},
                                   {"window": "week", "used": 0.58, "resets": 1}])
        self.assertIn("🟡 Claude: 89% (5h) · 42% (wk)", usage.card_body(usage._load())[1])

    def test_refresh_posts_anyway_and_a_snooze_holds_it_back_then_brings_it_back(self):
        usage._put("Codex", [{"window": "week", "used": 0.9, "resets": 5}])
        cards = []
        notify = lambda title, text, buttons, **kw: cards.append(title)
        usage.check(notify)
        usage.snooze(3)
        self.assertEqual(usage.check(notify), [])
        self.assertEqual(len(cards), 1)                                 # snoozed
        d = usage._load(); d["snooze_until"] = time.time() - 1; usage._save(d)
        usage.check(notify)
        self.assertEqual(len(cards), 2)                                 # back once the snooze ran out
        usage.check(notify, force=True)
        self.assertEqual(len(cards), 3)                                 # 🔄 Refresh

    def test_the_secretarys_own_running_low_offers_a_switch_instead_of_snooze(self):
        usage._put("Antigravity Gemini", [{"window": "5 hours", "used": 0.9, "resets": time.time() + 3600}])
        usage._put("Codex", [{"window": "week", "used": 0.95, "resets": time.time() + 86400}])
        usage._put("Claude Code", [{"window": "week", "used": 0.4, "resets": time.time() + 86400}])
        cards = []
        usage.check(lambda t, x, b, **kw: cards.append(b), "agy", {"agy": "gemini-4-neon-high"})
        self.assertEqual(cards[0], [("🔄 Refresh", "usage-card"), ("🔀 Switch to Claude Code", "assistant-switch claude")])
        usage._put("Codex", [{"window": "week", "used": 0.2, "resets": time.time() + 86400}])
        self.assertEqual(usage.switch_target("agy", {}, usage._load()), "codex")

    def test_refresh_reads_codex_and_claude_again_and_an_old_reading_says_when(self):
        """Owner, 2026-12-15: Codex "0% used" at 22:30 from a 22:00 reading; 40% had gone since."""
        usage._put("Codex", [{"window": "5 hours", "used": 0.0, "resets": 1}])
        usage._put("Claude Code", [{"window": "5 hours", "used": 0.1, "resets": 1}])
        usage.check(lambda *a, **kw: None)
        usage._codex_probe.assert_not_called()                          # read just now: not again
        usage.check(lambda *a, **kw: None, force=True)                        # 🔄 Refresh
        usage._codex_probe.assert_called_once()
        usage._claude_probe.assert_called_once()
        d = usage._load()
        later = d["tools"]["Codex"]["at"] + 30 * 60
        self.assertRegex(usage.card_body(d, later)[1], r"Codex: 100% \(5h\) \(as of \d\d:\d\d\)")
        self.assertNotIn("as of", usage.card_body(d, d["tools"]["Codex"]["at"] + 60)[1])

    def test_a_codex_refusal_is_noted_and_its_old_figures_arent_shown(self):
        """Owner, 2026-12-16: the card said "✅ Codex" while Codex refused ("You've hit your usage limit")."""
        usage._put("Codex", [{"window": "5 hours", "used": 0.0, "resets": 1}])
        refusal = ('{"type":"error","message":"You\u2019ve hit your usage limit. Upgrade to Pro or try again at '
                   '9:00 AM."}\n')
        with mock.patch.object(usage, "_sh", return_value=refusal), \
             mock.patch("automations.assistant._note_limit") as note:
            REAL_CODEX_PROBE()
        note.assert_called_once()
        with mock.patch.object(usage, "_codex_refusing", return_value=time.time() + 3600):
            body = usage.card_body(usage._load())[1]
        self.assertIn("⛔ Codex: back", body)
        self.assertNotIn("Codex: 100%", body)
        d = Path(tempfile.mkdtemp())
        (d / "codex-limit.json").write_text('{"until": 4102444800, "known": false, "noted": 1}')
        with mock.patch.object(usage, "VAR", d):
            self.assertEqual(usage._codex_back(), "back: not known (it didn't say)")   # never a made-up time

    def test_a_card_that_went_while_something_is_still_out_comes_back_quietly(self):
        """Owner, 2026-12-16: "where's my card for the AI usage?" (still used up, nothing new, so none)."""
        usage._put("Codex", [{"window": "week", "used": 1.0, "resets": time.time() + 86400}])
        cards = []
        notify = lambda title, text, buttons, quiet=False: cards.append(quiet)     # noqa: E731
        usage.check(notify)
        self.assertEqual(cards, [False])                                # new: told, with a sound
        usage.check(notify)
        self.assertEqual(cards, [False])                                # still up: nothing
        usage.check(notify, showing=lambda: False, swiped=lambda at: False)
        self.assertEqual(cards, [False, True])                          # gone, not swiped: back, quietly
        usage.check(notify, showing=lambda: False, swiped=lambda at: True)
        self.assertEqual(len(cards), 2)                                 # swiped: it stays gone (owner, 2026-12-16)
        usage.snooze(0.5)
        usage.check(notify, showing=lambda: False, swiped=lambda at: False)
        self.assertEqual(len(cards), 2)                                 # snoozed: not until it runs out

    def test_swiped_it_comes_back_for_something_new_and_a_snooze_is_kept_even_then(self):
        """Owner, 2026-12-16: "if I swipe it away, it should only come back when something's running low";
        "if we say explicitly 30 minutes, then we should just respect the 30 minutes"."""
        usage._put("Codex", [{"window": "week", "used": 1.0, "resets": time.time() + 86400}])
        cards = []
        notify = lambda title, text, buttons, quiet=False: cards.append(text)       # noqa: E731
        usage.check(notify)
        usage.check(notify, showing=lambda: False, swiped=lambda at: True)
        self.assertEqual(len(cards), 1)                                 # swiped: gone
        usage._put("Claude Code", [{"window": "week", "used": 0.9, "resets": time.time() + 86400}])
        usage.check(notify, showing=lambda: False, swiped=lambda at: True)
        self.assertEqual(len(cards), 2)                                 # something new running low: back
        usage.snooze(0.5)
        usage._put("Antigravity Gemini", [{"window": "week", "used": 0.95, "resets": time.time() + 86400}])
        usage.check(notify, showing=lambda: False, swiped=lambda at: False)
        self.assertEqual(len(cards), 2)                                 # 💤 30 min means 30 min

    def test_every_morning_even_swiped_snoozed_or_with_nothing_low(self):
        """Owner, 2026-12-22: "make the AI usage card come back every morning with my morning update"."""
        cards = []
        notify = lambda title, text, buttons, quiet=False: cards.append((title, quiet))       # noqa: E731
        usage._put("Codex", [{"window": "week", "used": 0.2, "resets": time.time() + 86400}])
        usage.check(notify, showing=lambda: False, swiped=lambda at: True)
        self.assertEqual(cards, [])                                     # nothing low: no card otherwise
        usage.snooze(0.5)
        usage.check(notify, showing=lambda: False, swiped=lambda at: True, morning=True)
        self.assertEqual(cards, [("🔋 AI allowance", True)])           # quiet: the morning summary buzzes
        self.assertNotIn("snooze_until", usage._load())

    def test_the_morning_card_waits_for_a_quiet_time_to_end(self):
        from automations import actions
        with mock.patch.object(actions.plans.urg, "quiet_now", return_value=True), \
             mock.patch.object(usage, "check") as check:
            actions.ai_usage({}, morning=True)
        check.assert_not_called()

    def test_switch_changes_only_the_provider_line(self):
        root = Path(tempfile.mkdtemp())
        (root / "private.toml").write_text('[assistant]\nprovider = "agy"\nconnector_provider = "claude"\n\n'
                                           '[assistant.codex]\nprovider = "x"\n')
        with mock.patch.object(usage.paths, "ROOT", root):
            self.assertEqual(usage.switch("codex"), "Codex")
        self.assertEqual((root / "private.toml").read_text(), '[assistant]\nprovider = "codex"\nconnector_provider '
                         '= "claude"\n\n[assistant.codex]\nprovider = "x"\n')
        with self.assertRaises(ValueError):
            usage.switch("rm -rf")

if __name__ == "__main__":
    unittest.main()
