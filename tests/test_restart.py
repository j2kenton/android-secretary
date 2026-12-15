"""The daemon keeps going: a failed tick is logged and the loop carries on, and if Python
itself stops, bin/automations serve starts it again and says so on one card."""

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from automations import __main__ as main_mod
from automations import engine as engine_mod
from automations.engine import Engine

ROOT = Path(__file__).resolve().parent.parent


class _Stop(BaseException):
    pass


class TickFailures(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.dir, True)

    def test_a_failed_tick_does_not_stop_the_loop(self):
        eng = Engine([], self.dir / "state.json")
        calls = []

        def tick():
            calls.append(1)
            if len(calls) <= 2:
                raise ValueError("bad event")
            if len(calls) == 4:
                raise _Stop()

        sleeps = []
        with mock.patch.object(eng, "tick", side_effect=tick), \
             mock.patch.object(engine_mod.time, "sleep", side_effect=sleeps.append), \
             self.assertLogs("automations", "ERROR") as logs, self.assertRaises(_Stop):
            eng.run(10)
        self.assertEqual(len(calls), 4)                       # it went on after both failures
        self.assertEqual(sleeps[:2], [5.0, 10.0])             # waiting longer each time in a row
        self.assertIn("2 in a row", "\n".join(logs.output))

    def test_the_wait_after_failures_stops_at_a_minute(self):
        eng = Engine([], self.dir / "state.json")
        n = []

        def tick():
            n.append(1)
            if len(n) > 20:
                raise _Stop()
            raise ValueError("still bad")

        sleeps = []
        with mock.patch.object(eng, "tick", side_effect=tick), \
             mock.patch.object(engine_mod.time, "sleep", side_effect=sleeps.append), \
             self.assertLogs("automations", "ERROR"), self.assertRaises(_Stop):
            eng.run(10)
        self.assertEqual(max(sleeps), 60.0)


class CrashCard(unittest.TestCase):
    def test_card_says_how_many_times(self):
        with mock.patch.object(main_mod.android, "notify") as notify, self.assertLogs("automations", "WARNING"):
            main_mod.crash_card(3)
        title, text = notify.call_args.args
        self.assertIn("restarted", title)
        self.assertIn("3 times in a row", text)
        self.assertEqual(notify.call_args.kwargs["notif_id"], main_mod.CRASH_CARD)

    def test_a_failed_card_does_not_stop_the_start(self):
        with mock.patch.object(main_mod.android, "notify", side_effect=OSError("no termux-api")), \
             self.assertLogs("automations", "WARNING"):
            main_mod.crash_card(1)


def _serve_block() -> str:
    text = (ROOT / "bin" / "automations").read_text()
    m = re.search(r"^  serve\)(.*?);;\n", text, re.M | re.S)
    assert m, "no serve) case in bin/automations"
    return m.group(1)


@unittest.skipUnless(shutil.which("bash"), "needs bash")
class ServeLoop(unittest.TestCase):
    """Runs bin/automations' serve case with a stand-in for the daemon."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "var").mkdir()

    def tearDown(self):
        shutil.rmtree(self.dir, True)

    def _serve(self, codes: list[int]) -> tuple[int, list[str]]:
        (self.dir / "codes").write_text("\n".join(map(str, codes)) + "\n")
        script = f"""set -euo pipefail
ROOT={self.dir}
sleep() {{ echo "sleep $1" >> "$ROOT/calls"; }}
py() {{
  echo "py $*" >> "$ROOT/calls"
  local rc; rc=$(head -n 1 "$ROOT/codes"); sed -i 1d "$ROOT/codes"
  [ -n "$rc" ] || rc=0
  return "$rc"
}}
{_serve_block()}
"""
        rc = subprocess.run(["bash", "-c", script], timeout=20).returncode
        return rc, (self.dir / "calls").read_text().splitlines()

    def test_starts_again_after_a_crash_and_counts(self):
        rc, calls = self._serve([1, 137, 0])
        self.assertEqual(rc, 0)
        self.assertEqual(calls, ["py run --after-crash 0", "sleep 10",
                                 "py run --after-crash 1", "sleep 20",
                                 "py run --after-crash 2"])
        self.assertIn("starting again (crash 2)", (self.dir / "var" / "automations.log").read_text())

    def test_config_error_or_refusal_is_not_retried(self):
        for code in (2, 3):
            (self.dir / "calls").unlink(missing_ok=True)
            rc, calls = self._serve([code])
            self.assertEqual((rc, calls), (code, ["py run --after-crash 0"]))

    def test_the_tmux_session_runs_serve(self):
        text = (ROOT / "bin" / "automations").read_text()
        cmd = re.search(r'^CMD="(.*)"$', text, re.M).group(1)
        self.assertIn("bin/automations' serve", cmd)
        self.assertNotIn("automations run", cmd)


if __name__ == "__main__":
    unittest.main()
