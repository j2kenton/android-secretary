"""📨 Needs you: the emails that need the owner, ranked, on the morning brief (owner, 2026-12-19, after Muse)."""

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from automations import actions, needs_you, proposals
from automations.claude import Answer

NOW = datetime(2026, 12, 20, 8, 15)
FOUND = "\n".join(json.dumps(d) for d in [
    {"thread": "18c0ffee00aa11", "who": "Dana, Example Co", "what": "Pick an interview slot", "by": "2026-12-22"},
    {"thread": "18c0ffee00aa11", "who": "Dana, Example Co", "what": "the same thread again", "by": ""},
    {"thread": "not-a-thread", "who": "Someone", "what": "a made-up id", "by": ""},
    {"thread": "18c0ffee00bb22", "who": "The school", "what": "Sign the trip form", "by": "soon"},
    {"thread": "18c0ffee00cc33", "who": "Landlord", "what": "Confirm the plumber's visit", "by": ""},
    {"thread": "18c0ffee00dd44", "who": "Fourth", "what": "one too many", "by": ""}])


class NeedsYouTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.enterContext(mock.patch.object(needs_you, "STATE", Path(d.name) / "needs-you.json"))

    def test_at_most_three_real_threads_each_once(self):
        found = needs_you.parse(FOUND)
        self.assertEqual([f["thread"] for f in found], ["18c0ffee00aa11", "18c0ffee00bb22", "18c0ffee00cc33"])
        self.assertEqual(found[1]["by"], "")                       # not a date: left out

    def test_read_only_and_what_is_already_raised_is_left_out(self):
        ask = mock.Mock(return_value=Answer(FOUND, [], ""))
        needs_you.check(["Nudge Sam: the contract"], NOW, ask=ask)
        prompt, tools = ask.call_args.args
        self.assertIn("Nudge Sam: the contract", prompt)
        self.assertIn("Read only: never change anything", prompt)
        self.assertTrue(all("search" in t or "get_" in t for t in tools))   # no send, label, archive or delete

    def test_on_the_brief_and_in_its_pop_up(self):
        proposals.STATE.unlink(missing_ok=True)
        with mock.patch.object(proposals, "calendar_rows", return_value=[]), \
             mock.patch.object(proposals.claude, "ask", return_value=Answer("A quiet Sunday.", [], "")), \
             mock.patch.object(needs_you.claude, "ask", return_value=Answer(FOUND, [], "")), \
             mock.patch.object(actions.android, "notify") as notify:
            actions.morning_brief({"Personal": 6}, {}, inbox=True)
        lines = [l.lstrip("\u200e") for l in notify.call_args.args[1].splitlines()]
        self.assertEqual(lines[-4:], ["📨 Needs you:", "• Dana, Example Co: Pick an interview slot (by Tue 22/12)",
                                      "• The school: Sign the trip form", "• Landlord: Confirm the plumber's visit"])
        tap = notify.call_args.kwargs["on_tap"]                     # not one email: there's a lot on it (owner, 2027-01-01)
        self.assertNotIn("mail.google.com", tap)
        self.assertIn("• The school: Sign the trip form", tap)

    def test_off_unless_asked_for(self):
        proposals.STATE.unlink(missing_ok=True)
        with mock.patch.object(proposals, "calendar_rows", return_value=[]), \
             mock.patch.object(proposals.claude, "ask", return_value=Answer("A quiet Sunday.", [], "")), \
             mock.patch.object(needs_you, "check") as check, \
             mock.patch.object(actions.android, "notify"):
            actions.morning_brief({"Personal": 6}, {})
        check.assert_not_called()


if __name__ == "__main__":
    unittest.main()
