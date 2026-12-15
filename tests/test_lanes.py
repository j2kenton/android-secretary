"""The slow lane (lanes.py): the secretary's triage and the group round-up run on a
worker thread, so the main loop (and urgent alerts) never waits minutes for the assistant."""

import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from automations import actions, engine as engine_mod, lanes
from automations.actions import FAILED
from automations.engine import Engine
from automations.rules import Rule


def _rule(name, action, soon=False):
    return Rule(name=name, source="clock", actions=[{"type": action}], soon=soon)


class Released(unittest.TestCase):
    def test_the_main_loop_runs_while_the_worker_waits(self):
        worker = lanes.Worker("test-lane")
        waiting, main_ran = threading.Event(), threading.Event()

        def job():
            with lanes.released():                   # what claude.ask does
                waiting.set()
                self.assertTrue(main_ran.wait(5))
        worker.submit("job", job)
        self.assertTrue(waiting.wait(5))
        with lanes.LOCK:                             # the main loop gets in during the wait
            main_ran.set()
        worker.wait()
        self.assertFalse(lanes.LOCK.locked())

    def test_otherwise_the_two_never_run_at_once(self):
        worker = lanes.Worker("test-lane")
        started = threading.Event()
        order = []

        def job():
            started.set()
            time.sleep(0.2)
            order.append("job")
        with lanes.LOCK:
            worker.submit("job", job)
            time.sleep(0.1)
            self.assertFalse(started.is_set())      # waits for the main loop to let go
            order.append("main")
        worker.wait()
        self.assertEqual(order, ["main", "job"])

    def test_released_does_nothing_on_the_main_loop(self):
        with lanes.LOCK:
            with lanes.released():
                self.assertTrue(lanes.LOCK.locked())

    def test_a_failed_job_frees_its_key(self):
        worker = lanes.Worker("test-lane")
        with self.assertLogs("automations", "ERROR"):
            worker.submit("job", lambda: 1 / 0)
            worker.wait()
        self.assertFalse(worker.busy("job"))
        self.assertFalse(lanes.LOCK.locked())

    def test_claude_ask_waits_outside_the_lock(self):
        from automations import claude
        self.assertTrue(hasattr(claude.ask, "__wrapped__"))


class EngineLanes(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.dir, True)

    def _engine(self, rules):
        eng = Engine(rules, self.dir / "state.json")
        eng.worker = lanes.Worker("test-lane")
        return eng

    def test_a_slow_rule_runs_on_the_lane_once_at_a_time(self):
        gate, ran = threading.Event(), []

        def slow(event, **_):
            ran.append(event["id"])
            gate.wait(5)
        eng = self._engine([_rule("secretary-triage", "secretary_triage")])
        with mock.patch.dict(actions.ACTIONS, {"secretary_triage": slow}), \
             mock.patch.dict(engine_mod.ACTIONS, {"secretary_triage": slow}):
            self.assertTrue(eng._run_actions(eng.rules[0], {"id": "a"}))      # queued, not run here
            for _ in range(50):
                if ran:
                    break
                time.sleep(0.02)
            with self.assertLogs("automations", "INFO") as logs:
                eng._run_actions(eng.rules[0], {"id": "b"})                   # still running: not again
            gate.set()
            eng.worker.wait()
        self.assertEqual(ran, ["a"])
        self.assertIn("still running from before", "\n".join(logs.output))

    def test_a_failed_soon_run_pauses_the_rule(self):
        eng = self._engine([_rule("group-digest", "group_digest", soon=True)])
        failed = lambda event, **_: FAILED
        with mock.patch.dict(engine_mod.ACTIONS, {"group_digest": failed}):
            eng._run_actions(eng.rules[0], {"id": "soon:x", "soon": True})
            eng.worker.wait()
        self.assertGreater(eng.soon_paused["group-digest"], time.time())

    def test_other_rules_and_runs_without_the_daemon_stay_on_the_main_loop(self):
        calls = []
        quick = lambda event, **_: calls.append(threading.current_thread().name)
        eng = self._engine([_rule("note", "notify")])
        with mock.patch.dict(engine_mod.ACTIONS, {"notify": quick, "secretary_triage": quick}):
            eng._run_actions(eng.rules[0], {"id": "a"})
            Engine([_rule("t", "secretary_triage")], self.dir / "s2.json")._run_actions(
                _rule("t", "secretary_triage"), {"id": "b"})          # `fire`, `replay`, tests: no lane
        self.assertEqual(calls, [threading.current_thread().name] * 2)


if __name__ == "__main__":
    unittest.main()
