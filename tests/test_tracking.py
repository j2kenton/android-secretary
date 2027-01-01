"""📌 Track: a tap on a group card, and news of it as a card of its own (automations/tracking.py)."""

import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from automations import __main__ as cli
from automations import actions, groups, tracking
from automations.claude import Answer

RALLY = {"i": 0, "do": "card", "title": "Rally at 12:00", "line": "Big rally in town today at 12:00, place not known yet"}


class TrackingTests(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        self.patches = [mock.patch.object(groups, n, d / f) for n, f in (
            ("DIR", ""), ("ASSIGN", "a.json"), ("MESSAGES", "m.jsonl"), ("LOG", "l.jsonl"),
            ("QUESTIONS", "q.jsonl"), ("SURFACED", "s.jsonl"), ("TIMES", "t.json"), ("ROUNDUP", "r.json"),
            ("OFFERS", "o.json"))]
        self.patches += [mock.patch.object(tracking, "FILE", d / "tracks.json"),
                         mock.patch.object(actions.memory, "run_soon"),
                         mock.patch.object(actions.android, "jid_for", return_value="1@g.us"),
                         mock.patch.object(actions.android, "notifications", return_value=[]),
                         mock.patch.object(actions.android, "toast")]
        started = [p.start() for p in self.patches]
        self.toast = started[-1]
        self.addCleanup(mock.patch.stopall)
        groups.assign("City news", "news")
        groups.assign("Building", "building")

    def digest(self, *decisions, group="City news", text="הודעה"):
        """One message from `group`, judged as `decisions`: the cards posted and the prompt."""
        groups.collect(group, "", text)
        ans = Answer("\n".join(json.dumps(d) for d in decisions), [], "")
        with mock.patch.object(groups.claude, "ask", return_value=ans) as ask, \
             mock.patch.object(actions.android, "notify") as notify:
            actions.group_digest({}, groups={"profiles": {}})
        return notify.call_args_list, ask.call_args.args[0]

    def track(self):
        [card], _ = self.digest(RALLY, text="עצרת היום ב-12:00")
        nid = card.kwargs["notif_id"]
        with mock.patch.object(actions.android, "notify") as notify:
            self.assertTrue(actions.track("start", nid))
        return nid, notify.call_args

    def test_a_group_card_has_the_button_and_it_leaves_the_card_up(self):
        [card], prompt = self.digest(RALLY)
        [(label, cmd)] = [b for b in card.kwargs["buttons"] if b[0].startswith("📌")]
        self.assertEqual(label, "📌 Track")
        self.assertTrue(cmd.endswith("track start " + card.kwargs["notif_id"]), cmd)
        self.assertNotIn("is tracking these", prompt)            # nothing tracked: nothing added to the prompt

    def test_a_question_to_answer_has_no_track_button(self):
        [card], _ = self.digest(RALLY | {"replies": ["כן", "לא"]})
        self.assertFalse([b for b in card.kwargs["buttons"] if b[0].startswith("📌")])

    def test_the_tap_turns_the_card_into_the_tracked_one_quietly(self):
        nid, card = self.track()
        self.assertEqual((card.args[0], card.kwargs["icon"]), ("🔄 Tracking: Rally at 12:00", "sync"))   # under way
        self.assertEqual(card.kwargs["notif_id"], nid)
        self.assertTrue(card.kwargs["alert_once"])
        self.assertEqual([b[0] for b in card.kwargs["buttons"]], ["↪ Forward", "🔄 Check", "⏹ Stop"])
        self.assertIn("Tracking until", card.args[1])
        self.assertIn("Tracking", self.toast.call_args.args[0])

    def test_news_of_it_from_another_group_is_a_card_with_an_alert(self):
        nid, _ = self.track()
        [card], prompt = self.digest({"i": 0, "do": "update", "ref": "t0", "title": "Rally: at the main square",
                                      "line": "The rally is at the main square"}, group="Building", text="בכיכר")
        self.assertIn("t0: [City news", prompt)
        self.assertIn("place not known yet", prompt)
        self.assertEqual((card.args[0], card.kwargs["notif_id"]), ("🔄 Tracking: Rally: at the main square", nid))
        self.assertFalse(card.kwargs["alert_once"])
        self.assertIn("was: Big rally in town", card.args[1])
        self.assertEqual(tracking.live()[nid]["line"], "The rally is at the main square")
        [again], prompt = self.digest({"i": 0, "do": "update", "ref": "t0", "title": "Rally over",
                                       "line": "The rally ended"}, text="הסתיימה")
        self.assertIn("The rally is at the main square", prompt)  # compared with the latest, not the first
        self.assertIn("was: The rally is at the main square", again.args[1])

    def test_the_items_own_ref_counts_too(self):
        nid, _ = self.track()
        [card], _ = self.digest({"i": 0, "do": "update", "ref": "s0", "title": "Rally moved", "line": "Now at 13:00"},
                                text="נדחה")
        self.assertEqual((card.args[0], card.kwargs["notif_id"]), ("🔄 Tracking: Rally moved", nid))

    def test_a_line_from_the_round_up_can_be_tracked_and_its_news_is_a_card(self):
        self.digest(RALLY | {"do": "daily"})
        nid = groups._read(groups.SURFACED)[-1]["nid"]
        with mock.patch.object(actions.android, "notify"):
            actions.track("start", nid)
        cards, _ = self.digest({"i": 0, "do": "update", "ref": "t0", "title": "Place", "line": "At the square"}, text="ב")
        self.assertEqual(len(cards), 1)

    def test_stopped_or_over_it_is_an_ordinary_update_again(self):
        nid, _ = self.track()
        self.assertTrue(actions.track("stop", nid))
        self.assertFalse(actions.track("stop", nid))
        [card], prompt = self.digest({"i": 0, "do": "update", "ref": "s0", "title": "Place", "line": "At the square"}, text="ב")
        self.assertNotIn("is tracking these", prompt)
        self.assertEqual(card.args[0], "🆕 Place")                   # not 🔄: nothing is under way

    def test_it_ends_by_itself_after_two_days(self):
        nid, _ = self.track()
        self.assertIn(nid, tracking.live(datetime.now() + timedelta(hours=47)))
        self.assertEqual(tracking.live(datetime.now() + timedelta(hours=49)), {})

    def test_stopping_while_the_assistant_reads_stays_stopped(self):
        nid, _ = self.track()
        tracking.stop(nid)
        tracking.update(nid, "news")
        self.assertEqual(tracking.live(), {})

    def test_an_unknown_card_says_so(self):
        self.assertEqual(cli.main(["track", "start", "grp-gone"]), 1)
        self.assertIn("Can't track", self.toast.call_args.args[0])

    def test_telegram_is_remembered(self):
        groups.collect("City news", "", "עצרת", app="telegram")
        with mock.patch.object(groups.claude, "ask", return_value=Answer(json.dumps(RALLY), [], "")):
            [r] = groups.digest({"news": ".."})
        self.assertTrue(tracking.start(r["nid"])["telegram"])

    # 🔄 Check -----------------------------------------------------------------------------------------------------

    def check(self, nid, groups_say=None, web_says=None, output="https://news.example/a"):
        """Tap 🔄 Check: the cards it posts and the runs it made, by whether they had the web."""
        runs = {}

        def ask(prompt, tools, **_):
            runs["web" if tools else "groups"] = (prompt, tools)
            said = web_says if tools else groups_say
            if isinstance(said, Exception):
                raise said
            return Answer(json.dumps(said or {"new": False}), list(tools), output)
        with mock.patch.object(tracking.claude, "ask", side_effect=ask), \
             mock.patch.object(actions.android, "notify") as notify:
            actions.track("check", nid)
        return notify.call_args_list, runs

    def later(self, group, text):
        """A message that came after the item."""
        at = (datetime.now() + timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M")
        groups.collect(group, "Dana", text)
        rows = groups._read(groups.MESSAGES)
        rows[-1]["at"] = at
        groups._write(groups.MESSAGES, rows)

    def test_a_check_with_nothing_new_says_so_silently(self):
        nid, _ = self.track()
        self.later("Building", "המים חזרו")
        [busy, done], runs = self.check(nid)
        self.assertEqual((busy.args[0], busy.kwargs["icon"]), ("🔄 Checking: Rally at 12:00", "sync"))
        self.assertRegex(done.args[1], r"\d\d:\d\d Checked your groups and the web: nothing new")
        self.assertTrue(done.kwargs["alert_once"])
        self.assertEqual(done.kwargs["priority"], "low")
        self.assertEqual(set(runs), {"web", "groups"})

    def test_the_web_is_told_the_news_item_and_nothing_a_private_group_said(self):
        nid, _ = self.track()
        self.later("Building", "הדוד של דנה התקלקל")
        _, runs = self.check(nid)
        self.assertIn("הדוד", runs["groups"][0])
        self.assertNotIn("הדוד", runs["web"][0])
        self.assertIn("עצרת", runs["web"][0])
        tracking.update(nid, "Dana says it's by her flat", group="Building", text="x")
        _, runs = self.check(nid)
        self.assertNotIn("her flat", runs["web"][0])

    def test_an_item_from_a_private_group_is_never_searched_for(self):
        [card], _ = self.digest(RALLY | {"line": "The boiler is broken"}, group="Building", text="הדוד")
        nid = card.kwargs["notif_id"]
        with mock.patch.object(actions.android, "notify"):
            actions.track("start", nid)
        self.later("Building", "עוד הודעה")
        [_, done], runs = self.check(nid)
        self.assertEqual(set(runs), {"groups"})
        self.assertIn("Checked your groups: nothing new", done.args[1])

    def test_news_from_the_web_alerts_and_opens_its_page(self):
        nid, _ = self.track()
        [_, done], _ = self.check(nid, web_says={"new": True, "title": "At the square", "line": "It's at the square",
                                                 "url": "https://news.example/a"})
        self.assertEqual(done.args[0], "🔄 Tracking: At the square")
        self.assertEqual((done.kwargs["priority"], done.kwargs["alert_once"]), ("high", False))
        self.assertIn("was: Big rally", done.args[1])
        self.assertIn("news.example", done.args[1])
        self.assertIn("https://news.example/a", done.kwargs["on_tap"])
        self.assertEqual(tracking.live()[nid]["line"], "It's at the square")

    def test_a_page_it_never_saw_is_not_news(self):
        nid, _ = self.track()
        [_, done], _ = self.check(nid, web_says={"new": True, "title": "x", "line": "At the square",
                                                 "url": "https://made.up/b"})
        self.assertIn("couldn't check the web", done.args[1])
        self.assertNotIn("At the square", done.args[1])

    def test_what_could_not_be_checked_is_said(self):
        nid, _ = self.track()
        [_, done], _ = self.check(nid, web_says=tracking.claude.ClaudeError("down"))
        self.assertIn("Checked your groups: nothing new; couldn't check the web", done.args[1])

    def test_an_unreadable_answer_is_a_failed_look(self):
        for text in ("", "nothing", "{}", '{"new": "no"}', '{"new": true}'):
            with self.assertRaises(tracking.claude.ClaudeError):
                tracking._found(text)

    def test_stopped_during_the_check_no_card_comes_back(self):
        nid, _ = self.track()
        with mock.patch.object(tracking, "check", side_effect=lambda n: tracking.stop(n) and None), \
             mock.patch.object(actions.android, "notify") as notify:
            actions.track("check", nid)
        self.assertEqual(notify.call_count, 1)               # only "🔄 Checking"

    def test_a_second_tap_while_checking_does_nothing(self):
        nid, _ = self.track()
        with tracking.checking(nid) as free:
            self.assertTrue(free)
            cards, runs = self.check(nid)
        self.assertEqual((cards, runs), ([], {}))

    def test_a_tap_on_the_card_puts_it_back_silently(self):
        nid, card = self.track()
        self.assertIn("track show " + nid, card.kwargs["on_tap"])
        with mock.patch.object(actions.android, "notify") as notify:
            self.assertTrue(actions.track("show", nid))
        self.assertEqual(notify.call_args.kwargs["priority"], "low")
        self.assertTrue(notify.call_args.kwargs["alert_once"])

    def test_the_card_says_when_the_groups_were_last_read_if_it_is_up(self):
        nid, _ = self.track()
        shade = [{"packageName": "com.termux.api", "tag": nid}]
        with mock.patch.object(actions.android, "notifications", return_value=shade):
            [card], _ = self.digest({"i": 0, "do": "skip"}, text="משהו אחר")
            self.assertIn("Your groups: nothing new", card.args[1])
            self.assertEqual(card.kwargs["priority"], "low")
            again, _ = self.digest({"i": 0, "do": "skip"}, text="ועוד משהו")
            self.assertEqual(again, [])                      # not again within the half hour

    def test_swiped_away_it_stays_away_without_news(self):
        self.track()
        cards, _ = self.digest({"i": 0, "do": "skip"}, text="משהו אחר")
        self.assertEqual(cards, [])


class WebRunTests(unittest.TestCase):
    def test_a_web_run_has_no_connectors_and_nothing_else_beside_it(self):
        from automations import claude
        proc = mock.Mock(returncode=0)
        proc.communicate.return_value = ("", "")
        with mock.patch.object(claude.subprocess, "Popen", return_value=proc) as popen:
            claude._ask_once("q", list(claude.WEB_TOOLS), "sonnet", 5, 0)
            cmd = popen.call_args.args[0][-1]
            self.assertIn("--tools ToolSearch,WebSearch,WebFetch", cmd)
            self.assertIn("--strict-mcp-config", cmd)
            claude._ask_once("q", [], "sonnet", 5, 0)
            self.assertNotIn("Web", popen.call_args.args[0][-1])
        with self.assertRaises(claude.ClaudeError):
            claude.ask("q", ["WebSearch", "mcp__claude_ai_Gmail__search_threads"],
                       config=claude.assistant.Settings(provider="claude"))


if __name__ == "__main__":
    unittest.main()
