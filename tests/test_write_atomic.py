"""State files are swapped in whole (paths.write_atomic), and a damaged state file doesn't stop the daemon."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from automations import paths
from automations.engine import Engine
from automations.rules import Rule


class WriteAtomicTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.dir, True)

    def test_writes_and_replaces(self):
        f = self.dir / "state.json"
        paths.write_atomic(f, '{"a": 1}')
        paths.write_atomic(str(f), '{"a": 2}')               # a str path too
        self.assertEqual(json.loads(f.read_text(encoding="utf-8")), {"a": 2})
        self.assertEqual(os.listdir(self.dir), ["state.json"])   # no temporary file left behind

    def test_a_failed_write_keeps_the_old_copy(self):
        f = self.dir / "state.json"
        f.write_text('{"a": 1}', encoding="utf-8")
        with mock.patch.object(paths.os, "fsync", side_effect=OSError("disk full")), self.assertRaises(OSError):
            paths.write_atomic(f, '{"a": 2}')
        self.assertEqual(json.loads(f.read_text(encoding="utf-8")), {"a": 1})
        self.assertEqual(os.listdir(self.dir), ["state.json"])

    def test_keeps_unicode(self):
        f = self.dir / "groups.json"
        paths.write_atomic(f, json.dumps({"קבוצה": "news"}, ensure_ascii=False))
        self.assertEqual(json.loads(f.read_text(encoding="utf-8")), {"קבוצה": "news"})


class DamagedStateTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.dir, True)

    def test_starts_afresh_and_keeps_the_damaged_copy(self):
        f = self.dir / "state.json"
        f.write_text('{"sms": {"last_id": 4', encoding="utf-8")   # cut off mid-write
        eng = Engine([Rule(name="r", source="clock", actions=[])], f, dry_run=True)
        self.assertEqual(eng.state, {"clock": {}})
        self.assertEqual((self.dir / "state.json.damaged").read_text(encoding="utf-8"), '{"sms": {"last_id": 4')
        eng.save()
        self.assertEqual(json.loads(f.read_text(encoding="utf-8")), {"clock": {}})

    def test_a_good_state_is_read_as_before(self):
        f = self.dir / "state.json"
        f.write_text('{"clock": {"last_minute": "2026-12-15T06:00"}}', encoding="utf-8")
        eng = Engine([Rule(name="r", source="clock", actions=[])], f, dry_run=True)
        self.assertEqual(eng.state["clock"]["last_minute"], "2026-12-15T06:00")


if __name__ == "__main__":
    unittest.main()
