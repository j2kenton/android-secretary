"""Cards are in English whatever the message's language (owner, 2026-12-01:
a recruiter's Hebrew WhatsApp got a Hebrew summary). Replies keep the
message's language."""

import unittest

from automations import secretary
from automations.claude import Answer, ClaudeError


class EnglishTests(unittest.TestCase):
    def test_the_prompt_says_so(self):
        self.assertIn('"summary", "suggestion", "matter" and the event\'s "title" are ALWAYS in English', secretary.PROMPT)

    def test_hebrew_lines_are_translated_and_replies_kept(self):
        r = {"summary": "תמר מ-Gotfriends: האם תנאי החיפוש עדיין נכונים?", "suggestion": "Reply to Tamar",
             "reply": "היי תמר, הכול אותו דבר"}
        seen = {}
        secretary._in_english([r], ask=lambda p, *a, **k: seen.update(p=p) or Answer(
            "1. Tamar (Gotfriends): are your search terms still right?", [], ""))
        self.assertEqual(r["summary"], "Tamar (Gotfriends): are your search terms still right?")
        self.assertEqual(r["suggestion"], "Reply to Tamar")
        self.assertEqual(r["reply"], "היי תמר, הכול אותו דבר")
        self.assertNotIn("Reply to Tamar", seen["p"])          # only what needs it is sent

    def test_english_needs_no_call_and_a_failure_keeps_the_text(self):
        secretary._in_english([{"summary": "Meta: interview", "suggestion": ""}],
                              ask=lambda *a, **k: self.fail("called"))
        r = {"summary": "שלום", "suggestion": ""}

        def boom(*a, **k):
            raise ClaudeError("down")
        secretary._in_english([r], ask=boom)
        self.assertEqual(r["summary"], "שלום")


if __name__ == "__main__":
    unittest.main()
