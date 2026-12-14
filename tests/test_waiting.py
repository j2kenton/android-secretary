"""⏳ Waiting on others: a nudge card when due, once; it goes once they answer; nothing sent."""

import json
import unittest
from datetime import datetime

from automations import proposals, waiting
from automations.claude import Answer

NOW = datetime(2026, 12, 15, 10, 0)            # a Tuesday


def line(thread="18f0a1b2c3d4e5f6", sent="2026-12-11", nudge="2026-12-15", **kw):
    return json.dumps({"thread": thread, "who": "Tyler Williams", "asked": "Is Wednesday OK instead of Tuesday?",
                       "sent": sent, "nudge": nudge, "urgent": True,
                       "why": "You asked Tyler on Dec 11 whether Wednesday works.", **kw})


class WaitingTests(unittest.TestCase):
    def setUp(self):
        waiting.STATE.unlink(missing_ok=True)
        proposals.STATE.unlink(missing_ok=True)

    def ask(self, *lines):
        return lambda prompt, tools, **kw: Answer("\n".join(lines) or "NONE", [], "")

    def test_a_due_nudge_is_a_follow_up_card_once_and_read_only(self):
        seen = {}

        def ask(prompt, tools, **kw):
            seen.update(prompt=prompt, tools=tools)
            return Answer(line(), [], "")
        new, over = waiting.check(NOW, ask)
        self.assertEqual([(p["kind"], p["title"], p["source"]) for p in new],
                         [("follow_up", "Nudge Tyler Williams: Is Wednesday OK instead of Tuesday?",
                           {"thread": "18f0a1b2c3d4e5f6"})])
        self.assertTrue(all("create" not in t and "send" not in t and "modify" not in t for t in seen["tools"]))
        self.assertIn("from:<their address or domain>", seen["prompt"])      # settled elsewhere counts
        again, _ = waiting.check(NOW, self.ask(line()))
        self.assertEqual(again, [])                                           # not twice
        self.assertIn("18f0a1b2c3d4e5f6: Tyler Williams", waiting.PROMPT.format(
            about="", now="", days=21, known="; ".join(f"{t}: {i['who']}" for t, i in waiting._load()["items"].items())))

    def test_not_before_its_day_and_never_on_a_friday(self):
        new, _ = waiting.check(NOW, self.ask(line(nudge="2026-12-17")))
        self.assertEqual(new, [])
        self.assertEqual(waiting.parse(line(nudge="2026-12-18"), NOW.date())["18f0a1b2c3d4e5f6"]["nudge"],
                         "2026-12-20")                                        # Friday → Sunday

    def test_once_they_answer_the_card_goes(self):
        new, _ = waiting.check(NOW, self.ask(line()))
        pid = new[0]["id"]
        _, over = waiting.check(NOW, self.ask())                             # one run without it: could be a slip
        self.assertEqual(over, [])
        _, over = waiting.check(NOW, self.ask())
        self.assertEqual(over, [pid])

    def test_junk_is_left_out(self):
        bad = [line(thread="not a thread"), line(sent="2026-10-01"), json.dumps({"thread": "18f0a1b2c3d4e5f6"})]
        self.assertEqual(waiting.parse("\n".join(bad), NOW.date()), {})

    def test_start_drafts_the_nudge_in_that_thread(self):
        new, _ = waiting.check(NOW, self.ask(line()))
        seen = {}

        def ask(prompt, tools, **kw):
            seen["prompt"] = prompt
            return Answer('{"result": "nothing", "note": "x"}', [], "")
        proposals.start(new[0]["id"], ask=ask)
        self.assertIn("Email thread: 18f0a1b2c3d4e5f6", seen["prompt"])
        self.assertIn("never the owner", seen["prompt"])
        self.assertIn("never send", seen["prompt"])


if __name__ == "__main__":
    unittest.main()
