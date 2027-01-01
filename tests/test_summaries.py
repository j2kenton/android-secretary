"""Summary cards, one update at a time; Claude backing off when the API refuses us."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from automations import claude, summaries


class SummaryTests(unittest.TestCase):
    def setUp(self):
        self.p = mock.patch.object(summaries, "DIR", Path(tempfile.mkdtemp()))
        self.p.start()
        self.notify = mock.patch.object(summaries.android, "notify").start()
        self.remove = mock.patch.object(summaries.android, "remove").start()

    def tearDown(self):
        mock.patch.stopall()

    def shown(self):
        content = self.notify.call_args.args[1]
        return [l.strip("‎") for l in content.split("\n")]

    def test_one_update_per_card_next_shows_the_next_and_done_ends(self):
        items = [(f"id{n}", f"line {n}") for n in range(3)]
        summaries.post("t", "Title", items)
        self.assertEqual(self.shown(), ["line 0"])
        self.assertEqual(self.notify.call_args.args[0], "Title (3)")
        (fwd, _), (label, cmd) = self.notify.call_args.kwargs["buttons"]
        self.assertEqual((fwd, label), ("↪ Forward", "Next ›"))          # forward left, Next right (nobody set: Forward)
        self.assertIn("seen t id0", cmd)
        summaries.mark_seen("t", ["id0"])
        self.assertEqual(self.shown(), ["line 1"])
        summaries.mark_seen("t", ["id1"])
        self.assertEqual(self.notify.call_args.kwargs["buttons"][-1][0], "✓ Done")
        summaries.post("t", "Title", items + [("id3", "new one")])          # seen ones don't come back
        self.assertEqual(self.notify.call_args.args[0], "Title (2)")
        summaries.mark_seen("t", ["id2"])
        summaries.mark_seen("t", ["id3"])
        self.remove.assert_called_with("t")

    def test_the_identical_update_twice_is_shown_once_and_never_comes_back(self):
        summaries.post("t", "Title", [("a", "Road closed"), ("b", "road  closed"), ("c", "Other")])
        self.assertEqual(self.notify.call_args.args[0], "Title (2)")
        summaries.mark_seen("t", ["a"])
        summaries.post("t", "Title", [("a", "Road closed"), ("b", "road  closed"), ("c", "Other")])
        self.assertEqual(self.shown(), ["Other"])
        self.assertEqual(self.notify.call_args.args[0], "Title (1)")

    def test_each_update_forwards_itself_to_whom_it_concerns(self):
        with mock.patch.object(summaries.forward, "target",
                               side_effect=lambda who: {"partner": "Dana", "me": "group:Notes"}[who]), \
             mock.patch.object(summaries.forward.android, "contacts", return_value={"Dana": "+972501234567"}), \
             mock.patch.object(summaries.forward.android, "jid_for", return_value=None):
            summaries.forward._BOOK["at"] = 0
            summaries.post("t", "Title", [("w", "Rain at 16:00", {"to": "partner"}), ("x", "New AI model out")])
            fwd, cmd = self.notify.call_args.kwargs["buttons"][0]
            self.assertEqual(fwd, "↪ To Dana")
            self.assertIn("wa.me/972501234567?text=Rain", cmd)
            summaries.mark_seen("t", ["w"])
            fwd, cmd = self.notify.call_args.kwargs["buttons"][0]
            self.assertEqual(fwd, "↪ Forward")
            self.assertIn("android.intent.action.SEND", cmd)                  # its chat id unknown: the picker

    def test_the_summary_first_then_the_whole_text(self):
        """Owner, 2026-12-15: "now the summary, then the whole thing, and then the original text":
        on the card and in what ↪ sends, with a divider between."""
        D = summaries.DIVIDER
        with mock.patch.object(summaries.forward, "button", side_effect=lambda who, text: ("↪ To Me", text)):
            summaries.post("news", "📰 News", [("a", "07:12 Lunch moved to 13:00 · Dana's group",
                                               {"full": "Hi all, lunch moves to 13:00 because of the rain.",
                                                "summary": "Lunch moved to 13:00"}),
                                              ("b", "Only a line")])
            summaries.render("news")
            self.assertEqual(self.shown(), ["07:12 Lunch moved to 13:00 · Dana's group", D,
                                            "Hi all, lunch moves to 13:00 because of the rain."])
            self.assertEqual(self.notify.call_args.kwargs["buttons"][0][1],
                             f"Lunch moved to 13:00\n{D}\nHi all, lunch moves to 13:00 because of the rain.")
            summaries.mark_seen("news", ["a"])
            self.assertEqual(self.shown(), ["Only a line"])                   # nothing more: the line alone
            self.assertEqual(self.notify.call_args.kwargs["buttons"][0][1], "Only a line")

    def test_each_layer_once(self):
        D = summaries.DIVIDER
        self.assertEqual(summaries.layers("Rina: ok", "ok"), f"Rina: ok\n{D}\nok")
        self.assertEqual(summaries.layers("Running late", "running late"), "Running late")       # its own summary
        self.assertEqual(summaries.layers("Test moved", "Dov's test moved to Sunday. Bring a pen.",
                                          "Dov's test moved to Sunday."),
                         f"Test moved\n{D}\nDov's test moved to Sunday. Bring a pen.")         # the original is in it
        self.assertEqual(summaries.layers("Test moved", "Dov's test moved to Sunday.", "Mum: Dov's test moved"),
                         f"Test moved\n{D}\nDov's test moved to Sunday.\n{D}\nMum: Dov's test moved")
        self.assertEqual(summaries.layers("Line", None, ""), "Line")

    def test_tapping_opens_the_updates_own_source_else_the_cards(self):
        summaries.post("t", "Family chat", [("a", "one", {"open": "open email"}), ("b", "two")], on_tap="open group")
        self.assertTrue(self.notify.call_args.kwargs["on_tap"].startswith("open email; ("))
        summaries.mark_seen("t", ["a"])
        self.assertTrue(self.notify.call_args.kwargs["on_tap"].startswith("open group; ("))

    def test_a_tap_or_a_swipe_takes_away_only_the_update_shown_and_the_rest_come_back(self):
        """Owner, 2026-12-16: a tap on "📰 Worth knowing (5)" hid all five."""
        summaries.post("t", "News", [("a", "one", {"open": "open a"}), ("b", "two"), ("c", "three")])
        kw = self.notify.call_args.kwargs
        self.assertIn(" seen t a ", kw["on_tap"] + " ")
        self.assertIn(" seen t a ", kw["on_delete"] + " ")
        self.assertFalse(kw["alert_once"])                              # new: it may ring
        summaries.mark_seen("t", ["a"])                                 # what the swipe runs
        self.assertEqual(self.notify.call_args.args[0], "News (2)")
        self.assertTrue(self.notify.call_args.kwargs["alert_once"])     # back at once, quietly
        self.assertIn(" seen t b ", self.notify.call_args.kwargs["on_delete"] + " ")

    def test_a_tap_on_one_with_no_source_shows_its_text_and_the_rest_come_back_first(self):
        summaries.post("t", "Title", [("a", "one"), ("b", "two")])
        tap = self.notify.call_args.kwargs["on_tap"]
        self.assertIn(" seen t a >", tap.partition("termux-dialog")[0])     # not after: the dialog waits to be closed
        self.assertIn("one", tap.partition("termux-dialog")[2])

    def test_a_huge_update_is_cut_and_page_gives_the_one_shown(self):
        summaries.post("t", "Title", [("a", "x" * 5000), ("b", "y")])
        self.assertTrue(self.shown()[0].endswith("… (cut)"))
        self.assertIn("x" * 5000, self.notify.call_args.kwargs["on_tap"])          # its pop-up has all of it
        self.assertEqual(summaries.page([["a", "x", {}], ["b", "y", {}]]), [("a", "x")])
        self.assertEqual(summaries.page([]), [])


class BlockedTests(unittest.TestCase):
    def setUp(self):
        self.f = Path(tempfile.mkdtemp()) / "b.json"
        mock.patch.object(claude, "BLOCK_FILE", str(self.f)).start()
        mock.patch("automations.android.notify").start()

    def tearDown(self):
        mock.patch.stopall()

    def test_cloudflare_403_stops_retries_and_backs_off(self):
        err = claude.ClaudeError('"result":"Failed to authenticate. API Error: 403 Attention Required! | Cloudflare"')
        with mock.patch.object(claude, "_ask_once", side_effect=err) as once:
            with self.assertRaises(claude.Blocked):
                claude.ask("q", [])
            self.assertEqual(once.call_count, 1)                    # no retries
            with self.assertRaises(claude.Blocked):
                claude.ask("q", [])                                 # backing off: not even tried
            self.assertEqual(once.call_count, 1)

    def test_success_clears_the_block(self):
        self.f.write_text(json.dumps({"since": time.time() - 999, "until": time.time() - 1}))
        with mock.patch.object(claude, "_ask_once", return_value=claude.Answer("ok", [], "")):
            self.assertEqual(claude.ask("q", []).text, "ok")
        self.assertFalse(self.f.exists())

    def test_warns_once_after_a_long_block(self):
        with mock.patch("automations.android.notify") as notify:
            claude._set_blocked("403", now=1000)
            claude._set_blocked("403", now=1000 + claude.WARN_AFTER)
            claude._set_blocked("403", now=1000 + claude.WARN_AFTER + 300)
        self.assertEqual(notify.call_count, 1)
