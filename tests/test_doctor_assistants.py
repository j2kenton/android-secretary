"""The doctor lists the other assistants ready to switch to, and says when a
newer Codex is out (it doesn't update itself)."""

import unittest
from unittest import mock

from automations import doctor


class OtherAssistantsTests(unittest.TestCase):
    def check(self, versions, latest):
        with mock.patch.object(doctor, "_version", side_effect=lambda p: versions.get(p, "")), \
             mock.patch.object(doctor, "_latest_codex", return_value=latest):
            return doctor.other_assistants()

    def test_up_to_date(self):
        self.assertEqual(self.check({"codex": "0.173.0", "agy": "1.5.21"}, "0.173.0"),
                         (True, "Codex 0.173.0, Antigravity 1.5.21"))

    def test_a_newer_codex_is_flagged(self):
        self.assertEqual(self.check({"codex": "0.173.0"}, "0.180.1"), (False, "Codex 0.173.0 (update: 0.180.1 is out)"))

    def test_offline_or_none(self):
        self.assertEqual(self.check({"codex": "0.173.0"}, ""), (True, "Codex 0.173.0"))
        self.assertFalse(self.check({}, "")[0])


if __name__ == "__main__":
    unittest.main()
