import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from automations import claude, usage


class UsageTests(unittest.TestCase):
    """Owner, 2026-12-14: a heads-up when an AI allowance runs low or out."""

    def setUp(self):
        d = Path(tempfile.mkdtemp())
        self.enterContext(mock.patch.object(usage, "STORE", d / "u.json"))
        self.enterContext(mock.patch.object(usage, "_codex_refusing", return_value=0))
        for probe in ("_agy", "_codex_probe", "_claude_probe"):
            self.enterContext(mock.patch.object(usage, probe))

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

    def test_a_card_once_per_window_and_reset(self):
        usage._put("Codex", [{"window": "week", "used": 0.82, "resets": time.time() + 86400},
                             {"window": "5 hours", "used": 0.1, "resets": time.time() + 3600}])
        cards = []
        notify = lambda title, text: cards.append((title, text))
        self.assertEqual(len(usage.check(notify, "Antigravity")), 1)
        self.assertEqual(usage.check(notify), [])                      # told already
        self.assertIn("⚠️ Codex, week: 82% used", cards[0][1])
        self.assertNotIn("5 hours", cards[0][1])
        self.assertIn("runs on Antigravity", cards[0][1])
        usage._put("Codex", [{"window": "week", "used": 1.0, "resets": time.time() + 86400}])
        self.assertEqual(len(usage.check(notify)), 1)                  # used up: a new card
        self.assertEqual(cards[-1][0], "🔋 AI allowance used up")


if __name__ == "__main__":
    unittest.main()
