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
        self.assertEqual(card.args[0], "📌 Rally at 12:00")
        self.assertEqual(card.kwargs["notif_id"], nid)
        self.assertTrue(card.kwargs["alert_once"])
        self.assertEqual([b[0] for b in card.kwargs["buttons"]], ["↪ Forward", "⏹ Stop"])
        self.assertIn("Tracking until", card.args[1])
        self.assertIn("Tracking", self.toast.call_args.args[0])

    def test_news_of_it_from_another_group_is_a_card_with_an_alert(self):
        nid, _ = self.track()
        [card], prompt = self.digest({"i": 0, "do": "update", "ref": "t0", "title": "Rally: at the main square",
                                      "line": "The rally is at the main square"}, group="Building", text="בכיכר")
        self.assertIn("t0: [City news", prompt)
        self.assertIn("place not known yet", prompt)
        self.assertEqual((card.args[0], card.kwargs["notif_id"]), ("📌 Rally: at the main square", nid))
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
        self.assertEqual((card.args[0], card.kwargs["notif_id"]), ("📌 Rally moved", nid))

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
        self.assertEqual(card.args[0], "🔄 Place")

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


if __name__ == "__main__":
    unittest.main()
