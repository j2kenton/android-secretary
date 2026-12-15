import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from automations import android, claude, ideas, secretary, taps


class TapsTests(unittest.TestCase):
    """What the owner does with cards is noted on the phone and, once a week, offered back as ideas."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        mock.patch.object(taps, "LOG", self.d / "taps.log").start()
        mock.patch.object(taps, "BIN", "/bin" if Path("/bin/date").exists() else "/usr/bin").start()

    def tearDown(self):
        mock.patch.stopall()

    def note(self, nid, card, what, label="", ago_days=1, times=1):
        at = int(time.time() - ago_days * 86400)
        row = {"nid": nid, "card": card, "what": what, **({"label": label} if label else {})}
        with taps.LOG.open("a") as f:
            f.write(f"{at} {json.dumps(row)}\n" * times)

    def test_a_tap_notes_itself_then_runs_its_command(self):
        out = self.d / "ran"
        line = taps.logged(f"touch {out}", "chat-1", "Dana's \"quote\" $HOME `x`", "button", "✓ Done")
        subprocess.run(["sh", "-c", line], check=True)
        self.assertTrue(out.exists())
        (row,) = taps.read()
        self.assertEqual((row["nid"], row["card"], row["what"], row["label"]),
                         ("chat-1", "Dana's \"quote\" $HOME `x`", "button", "✓ Done"))
        self.assertAlmostEqual(row["at"], time.time(), delta=60)
        subprocess.run(["sh", "-c", taps.logged(None, "chat-1", "Dana", "swipe")], check=True)
        self.assertEqual([r["what"] for r in taps.read()], ["button", "swipe"])

    def test_every_card_with_an_id_notes_taps_buttons_and_swipes(self):
        with mock.patch.object(android, "_run") as run:
            android.notify("Bank: 3 new", "text", notif_id="bank", on_tap="open-it", buttons=[("✓ Paid", "paid")])
        args = run.call_args.args[0]
        tap, button, swipe = (args[args.index(k) + 1] for k in ("--action", "--button1-action", "--on-delete"))
        self.assertTrue(tap.endswith("; open-it") and '"what": "open"' in tap)
        self.assertTrue(button.endswith("; paid") and '"label": "✓ Paid"' in button)
        self.assertIn('"what": "swipe"', swipe)
        with mock.patch.object(android, "_run") as run:          # no id: nothing to group by, nothing noted
            android.notify("Hi", "text", on_tap="open-it")
        args = run.call_args.args[0]
        self.assertNotIn("--on-delete", args)
        self.assertEqual(args[args.index("--action") + 1], "open-it")

    def test_review_offers_cards_always_swiped_and_buttons_always_pressed(self):
        for n in range(5):                                       # titles that differ only by numbers are one kind
            self.note(f"promo-{n}", f"Shop: {n + 2} offers", "swipe")
        self.note("chat-x", "Rina", "button", "↪ To Mum", times=5)
        self.note("chat-x", "Rina", "open")
        self.note("chat-y", "Dov", "swipe", times=4)
        self.note("chat-y", "Dov", "open")                       # opened once: not "never opened"
        self.note("old", "Old card", "swipe", ago_days=40, times=9)  # outside the four weeks
        got = taps.review()
        self.assertEqual(len(got), 2, got)
        self.assertTrue(any('"Shop: offers": cleared 5 times' in g for g in got))
        self.assertTrue(any('"Rina": "↪ To Mum" pressed 5 of 6' in g for g in got))

    def test_old_lines_go(self):
        self.note("a", "A", "swipe", ago_days=100, times=3)
        self.note("b", "B", "open")
        with taps.LOG.open("a") as f:
            f.write("not a line\n")
            f.write(f"{int(time.time())} [1, 2]\n{int(time.time())} {{\"nid\": 5, \"what\": \"open\"}}\n")
        self.assertEqual([r["nid"] for r in taps.read()], ["b"])     # lines not written by us are skipped
        self.assertEqual(taps.trim(), 4)
        self.assertEqual([r["nid"] for r in taps.read()], ["b"])

    def test_tap_patterns_reach_the_weekly_ideas_even_in_a_quiet_week(self):
        mock.patch.object(ideas, "STATE", self.d / "ideas.json").start()
        mock.patch.object(secretary, "TRIAGED", self.d / "t.jsonl").start()   # no notes this week
        self.note("chat-x", "Rina", "button", "↪ To Mum", times=5)
        seen = {}

        def ask(prompt, *a, **k):
            seen["prompt"] = prompt
            return claude.Answer(json.dumps({"title": "Forward Rina to Mum", "idea": "Forward by itself?", "seen": 5}), [], "")

        picked = ideas.pick([], ask=ask)
        self.assertIn('- Cards "Rina": "↪ To Mum" pressed 5 of 5', seen["prompt"])
        self.assertEqual([d["title"] for d in picked], ["Forward Rina to Mum"])
        taps.LOG.write_text("")
        self.assertEqual(ideas.pick([], ask=ask), [])            # nothing at all: Claude isn't asked


if __name__ == "__main__":
    unittest.main()
