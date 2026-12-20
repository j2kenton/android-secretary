"""bin/watchdog starts the daemon again when it isn't running (after Android killed Termux's tmux
server, the daemon stayed down for hours with nothing to start it), and the daemon says so once."""

import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from automations import __main__ as main_mod
from automations import doctor

ROOT = Path(__file__).resolve().parent.parent

# A stand-in for bin/automations: `status` answers from a file, `start` records the call.
FAKE = """#!/usr/bin/env bash
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
case "$1" in
  status) cat "$ROOT/state" ;;
  start) echo start >> "$ROOT/calls"; [ -e "$ROOT/fail" ] && { echo "boom"; exit 1; }; echo started ;;
esac
"""


@unittest.skipUnless(shutil.which("bash"), "needs bash")
class Check(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "bin").mkdir()
        shutil.copy(ROOT / "bin" / "watchdog", self.dir / "bin" / "watchdog")
        (self.dir / "bin" / "automations").write_text(FAKE)
        (self.dir / "bin" / "automations").chmod(0o755)
        self.var = self.dir / "var"
        self.var.mkdir()

    def tearDown(self):
        shutil.rmtree(self.dir, True)

    def _run(self, state: str) -> int:
        (self.dir / "state").write_text(state + "\n")
        return subprocess.run(["bash", str(self.dir / "bin" / "watchdog")], timeout=90,   # the update check runs these on a busy phone
                              capture_output=True).returncode

    def _starts(self) -> int:
        f = self.dir / "calls"
        return len(f.read_text().splitlines()) if f.exists() else 0

    def test_running_is_left_alone_and_noted(self):
        self.assertEqual(self._run("running"), 0)
        self.assertEqual(self._starts(), 0)
        self.assertTrue((self.var / "watchdog.ok").exists())
        self.assertFalse((self.var / "watchdog-restart").exists())

    def test_down_is_started_logged_and_left_for_the_card(self):
        (self.var / "watchdog.ok").touch()
        os.utime(self.var / "watchdog.ok", (time.time() - 3600,) * 2)
        self.assertEqual(self._run("not running"), 0)
        self.assertEqual(self._starts(), 1)
        self.assertIn("wasn't running; starting it", (self.var / "watchdog.log").read_text())
        self.assertIn("started", (self.var / "automations.log").read_text())
        fields = dict(p.split("=") for p in (self.var / "watchdog-restart").read_text().split())
        self.assertAlmostEqual(int(fields["at"]) - int(fields["since"]), 3600, delta=30)
        self.assertFalse((self.var / "watchdog.lock").exists())

    def test_a_failed_start_is_logged_and_tried_again_next_time(self):
        (self.dir / "fail").touch()
        self.assertEqual(self._run("not running"), 1)
        self.assertIn("start failed: boom", (self.var / "watchdog.log").read_text())
        self.assertFalse((self.var / "watchdog-restart").exists())
        (self.dir / "fail").unlink()
        self.assertEqual(self._run("not running"), 0)
        self.assertEqual(self._starts(), 2)

    def test_stopped_on_purpose_stays_stopped(self):
        (self.var / "stopped").touch()
        self.assertEqual(self._run("not running"), 0)
        self.assertEqual(self._starts(), 0)

    def test_one_check_at_a_time_but_an_old_lock_goes(self):
        (self.var / "watchdog.lock").mkdir()
        self._run("not running")
        self.assertEqual(self._starts(), 0)                   # another check is starting it
        os.utime(self.var / "watchdog.lock", (time.time() - 1200,) * 2)
        self._run("not running")
        self.assertEqual(self._starts(), 1)                   # that one died 20 minutes ago

    def test_the_schedule_is_outside_tmux_and_needs_no_network(self):
        text = (ROOT / "bin" / "watchdog").read_text()
        self.assertIn("termux-job-scheduler --job-id", text)
        self.assertIn("--network none", text)
        self.assertIn("--persisted true", text)
        self.assertNotIn("tmux new-session", text)


class StopAndStart(unittest.TestCase):
    def test_stop_marks_it_and_start_clears_it(self):
        text = (ROOT / "bin" / "automations").read_text()
        stop = text.split("\n  stop)", 1)[1].split(";;", 1)[0]
        start = text.split("\n  start)", 1)[1].split(";;", 1)[0]
        self.assertIn('var/stopped"', stop)
        self.assertIn('rm -f "$ROOT/var/stopped"', start)

    def test_setup_schedules_it(self):
        self.assertIn('"$ROOT/bin/watchdog" install', (ROOT / "bin" / "setup").read_text())


class Card(unittest.TestCase):
    def setUp(self):
        self.var = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.var, True)

    def test_says_how_long_it_was_down_once(self):
        at = int(time.time())
        (self.var / "watchdog-restart").write_text(f"since={at - 7 * 3600} at={at}\n")
        with mock.patch.object(main_mod.android, "notify") as notify, self.assertLogs("automations", "WARNING"):
            main_mod.watchdog_card(self.var)
            main_mod.watchdog_card(self.var)
        self.assertEqual(notify.call_count, 1)
        title, text = notify.call_args.args
        self.assertIn("started again", title)
        self.assertIn("(7 hours)", text)
        self.assertIn("didn't run meanwhile", text)
        self.assertEqual(notify.call_args.kwargs["notif_id"], main_mod.WATCHDOG_CARD)
        self.assertFalse((self.var / "watchdog-restart").exists())

    def test_nothing_when_the_watchdog_didnt_start_it(self):
        with mock.patch.object(main_mod.android, "notify") as notify:
            main_mod.watchdog_card(self.var)
        notify.assert_not_called()

    def test_a_failed_card_does_not_stop_the_start(self):
        (self.var / "watchdog-restart").write_text(f"since=0 at={int(time.time())}")
        with mock.patch.object(main_mod.android, "notify", side_effect=OSError("no termux-api")), \
             self.assertLogs("automations", "WARNING"):
            main_mod.watchdog_card(self.var)


class Doctor(unittest.TestCase):
    def test_says_whether_it_is_scheduled(self):
        done = subprocess.CompletedProcess([], 0, "Pending job 4747: script ...", "")
        with mock.patch.object(doctor.subprocess, "run", return_value=done):
            self.assertTrue(doctor.watchdog()[0])
        empty = subprocess.CompletedProcess([], 0, "", "")
        with mock.patch.object(doctor.subprocess, "run", return_value=empty), \
             mock.patch.object(doctor.android, "adb_output", return_value="JOB #u0a1/99: x com.other/.S"):
            self.assertEqual(doctor.watchdog(), (False, "not scheduled: bin/watchdog install"))

    def test_an_empty_termux_list_is_checked_with_androids_own(self):
        """2026-12-19: Termux:API's --pending came back empty while Android held job 4747."""
        empty = subprocess.CompletedProcess([], 0, "", "")
        held = "  JOB #u0a473/4747: c664fe9 com.termux.api/.apis.JobSchedulerAPI$JobSchedulerService"
        with mock.patch.object(doctor.subprocess, "run", return_value=empty):
            with mock.patch.object(doctor.android, "adb_output", return_value=held):
                self.assertTrue(doctor.watchdog()[0])
            with mock.patch.object(doctor.android, "adb_output", return_value=None):
                self.assertIsNone(doctor.scheduled())
                self.assertFalse(doctor.watchdog()[0])


if __name__ == "__main__":
    unittest.main()
