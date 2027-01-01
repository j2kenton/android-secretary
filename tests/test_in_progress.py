"""Everything under way looks the same (owner, 2027-01-01): "🔄 <doing>: <what>" and the circling arrows; and no
card goes on looking that way when nothing is going on."""

import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from automations import __main__ as cli
from automations import actions, android, tracking, updates, working
from automations.actions import cards, plans

ROOT = Path(__file__).resolve().parent.parent


class InProgressTests(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(working, "DIR", d / "working").start()
        mock.patch.object(tracking, "FILE", d / "tracks.json").start()
        self.notify = mock.patch.object(android, "notify").start()
        self.remove = mock.patch.object(android, "remove").start()
        self.toast = mock.patch.object(android, "toast").start()
        self.shade = mock.patch.object(android, "notifications").start()
        self.up()

    def up(self, *nids):
        self.shade.return_value = [{"packageName": "com.termux", "tag": None}] + [
            {"packageName": "com.termux.api", "tag": n} for n in nids]

    def titles(self):
        return [c.args[0] for c in self.notify.call_args_list]

    def dies(self):
        """The process at work is gone."""
        mock.patch.object(working, "_alive", return_value=False).start()

    def track(self, until=timedelta(hours=1)):
        tracking.FILE.write_text("{}")
        t = {"nid": "grp-1", "title": "Rally", "line": "A rally", "text": "x", "group": "City news", "telegram": False,
             "at": "2027-01-01 10:00", "until": (datetime.now() + until).isoformat(timespec="minutes")}
        tracking.write_atomic(tracking.FILE, tracking.json.dumps({"grp-1": t}))

    def test_one_look_and_the_result_has_the_usual_one(self):
        cards._in_progress("x", "Building", "The idea", "Working it out.")
        cards._own_card("x", "🛠 Ready: The idea", "Done.")
        busy, result = self.notify.call_args_list
        self.assertEqual((busy.args[0], busy.kwargs["icon"]), ("🔄 Building: The idea", "sync"))
        self.assertNotIn("icon", result.kwargs)
        self.assertEqual(list(working.DIR.iterdir()), [])

    def test_the_icon_reaches_termux(self):
        mock.patch.stopall()
        with mock.patch.object(android, "_run") as run:
            android.notify("t", "b", notif_id="x", icon="sync")
            android.notify("t", "b", notif_id="x")
        first, second = (c.args[0] for c in run.call_args_list)
        self.assertEqual(first[first.index("--icon") + 1], "sync")
        self.assertNotIn("--icon", second)

    def test_every_title_with_the_arrows_is_made_in_one_place(self):
        """A new feature's card for work under way goes through _in_progress, so it can't look different."""
        for f in (ROOT / "automations").rglob("*.py"):
            code = f.read_text(encoding="utf-8")
            self.assertNotRegex(code, r'(_own_card|notify)\([^#\n]*f?"(⏳|🔄)', f.name)
            self.assertNotRegex(code, r'f?"⏳[^"\n]*"', f.name)

    def test_while_it_is_being_done_nothing_is_said(self):
        cards._in_progress("x", "Adding", "Gym", "…")
        self.up("x")
        actions.unfinished()
        self.assertEqual(self.titles(), ["🔄 Adding: Gym"])

    def test_work_that_died_says_so_once_and_can_be_tried_again(self):
        cards._in_progress("x", "Adding", "Gym", "…", again="try-it")
        self.up("x")
        self.dies()
        actions.unfinished()
        actions.unfinished()
        self.assertEqual(self.titles(), ["🔄 Adding: Gym", "⚠️ Stopped halfway: Gym"])
        self.assertIn("can't tell", self.notify.call_args.args[1])
        [(label, cmd)] = self.notify.call_args.kwargs["buttons"]
        self.assertEqual((label, cmd.split(" ;")[0]), ("↻ Try again", "try-it"))

    def test_one_swiped_away_or_finished_without_a_card_stays_away(self):
        cards._in_progress("x", "Undoing", "Gym", "…")
        self.dies()
        actions.unfinished()
        self.assertEqual((self.titles(), working.stopped()), (["🔄 Undoing: Gym"], []))

    def test_a_shade_that_cannot_be_read_is_looked_at_again(self):
        cards._in_progress("x", "Adding", "Gym", "…")
        self.dies()
        self.shade.return_value = []
        actions.unfinished()
        self.up("x")
        actions.unfinished()
        self.assertEqual(self.titles()[-1], "⚠️ Stopped halfway: Gym")

    def test_the_shade_is_not_read_when_nothing_is_under_way(self):
        actions.unfinished()
        self.shade.assert_not_called()

    def test_a_check_that_died_is_a_tracked_card_again(self):
        self.track()
        with mock.patch.object(android, "jid_for", return_value="1@g.us"):
            actions._tracked_card(tracking.live()["grp-1"], quiet=True, busy=True)
            self.up("grp-1")
            self.dies()
            actions.unfinished()
        self.assertEqual(self.titles(), ["🔄 Checking: Rally", "🔄 Tracking: Rally"])
        self.assertIn("The check stopped before it finished", self.notify.call_args.args[1])

    def test_tracking_that_ran_out_no_longer_looks_under_way(self):
        self.track(until=timedelta(minutes=-1))
        self.up("grp-1")
        with mock.patch.object(android, "jid_for", return_value="1@g.us"):
            tracking.note("grp-1", "x")                  # another change to the file doesn't lose it
            actions.unfinished()
            actions.unfinished()
        self.assertEqual(self.titles(), ["📌 Tracking ended: Rally"])
        self.assertTrue(self.notify.call_args.kwargs["alert_once"])
        self.assertEqual(tracking._load(), {})

    def test_a_copy_to_family_shows_while_it_is_made_and_how_it_went(self):
        item = {"id": "e1", "title": "Gym", "start": "2027-01-04 17:00", "recurring": False}
        kw = {"calendars": {"Personal": 1, "Family": 2}, "copy_cfg": {"personal": "a", "family": "b"}}
        for outcome, last in (([{**item, "result": "created"}], "📅 Copied to Family: 1 (no reminders)"),
                              ([{**item, "result": "exists"}], "📅 Already in Family"),
                              (plans.claude.ClaudeError("down"), "⚠️ Copying to Family didn't finish")):
            self.notify.reset_mock()
            with mock.patch.object(plans.urg, "quiet_now", return_value=False), \
                 mock.patch.object(plans.assistant, "settings"), \
                 mock.patch.multiple(plans.calcopy, missing=mock.Mock(return_value=([item], [])),
                                     approved=mock.Mock(return_value={"e1"}), never=mock.Mock(return_value=set()),
                                     due=lambda items: items, to_ask=mock.Mock(return_value=[]),
                                     copy=mock.Mock(side_effect=[outcome, outcome])):
                actions.calendar_copy({"test": True}, **kw)
                self.assertEqual(self.titles(), ["🔄 Copying to Family: Gym", last])
                self.notify.reset_mock()
                actions.calendar_copy({}, **kw)          # by itself, on schedule: only news, as before
                self.assertEqual(self.titles(), [last] if "Copied" in last else [])

    def test_an_update_and_a_second_tap_while_it_runs(self):
        with mock.patch.object(updates, "update_codex", side_effect=lambda notify, v: notify("✅ Codex updated", "x") or True):
            self.assertEqual(cli.main(["update", "codex", "1.2.3", "--now"]), 0)
        self.assertEqual(self.titles(), ["🔄 Updating: Codex", "✅ Codex updated"])
        self.notify.reset_mock()
        with updates._one_at_a_time():
            self.assertEqual(cli.main(["update", "codex", "1.2.3", "--now"]), 1)
        self.notify.assert_not_called()                  # the first one's card stays as it is
        self.assertIn("already running", self.toast.call_args.args[0])

    def test_a_text_being_sent(self):
        with mock.patch.object(android, "send_sms_checked", return_value=True):
            self.assertEqual(cli.main(["sms", "0500000000", "1", "--card", "reply-1"]), 0)
        self.assertEqual(self.titles(), ["🔄 Sending: “1”"])
        self.remove.assert_called_once_with("reply-1")
        with mock.patch.object(android, "send_sms_checked", return_value=False), \
             mock.patch.object(android, "open_sms_draft") as draft:
            self.assertEqual(cli.main(["sms", "0500000000", "1", "--card", "reply-1"]), 1)
        self.assertEqual(self.titles()[-1], "⚠️ Not sent: “1”")
        draft.assert_called_once()

    def test_a_card_that_cannot_be_posted_does_not_stop_the_text(self):
        self.notify.side_effect = android.AndroidError("no")
        with mock.patch.object(android, "send_sms_checked", return_value=True) as send:
            self.assertEqual(cli.main(["sms", "0500000000", "1", "--card", "reply-1"]), 0)
        send.assert_called_once()


if __name__ == "__main__":
    unittest.main()
