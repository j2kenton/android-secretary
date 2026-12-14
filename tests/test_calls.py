"""📞 Calls: read on the phone, secrets blanked first, never the whole archive, transcripts not kept."""

import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from automations import calls, claude, proposals
from automations.claude import Answer

NOW = datetime(2026, 12, 12, 0, 30)


class CallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        calls.STATE.unlink(missing_ok=True)
        proposals.STATE.unlink(missing_ok=True)
        self.p = mock.patch.object(calls, "RECORDINGS", [self.dir])
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def rec(self, name, size=100_000, age=3600):
        f = self.dir / name
        f.write_bytes(b"\0" * size)
        t = time.time() - age
        os.utime(f, (t, t))
        return f

    def test_who_and_when_from_the_name(self):
        name = "Call ‎‫המרפאה‬‎_261202_133954.m4a"
        self.assertEqual(calls.contact(name), "המרפאה")
        self.assertEqual(calls.started(self.rec(name)), datetime(2026, 12, 2, 13, 39, 54))

    def test_only_finished_calls_worth_reading(self):
        today = datetime.now() - timedelta(hours=2)
        stamp = today.strftime("%y%m%d_%H%M%S")
        self.rec(f"Call Dana_{stamp}.m4a")
        self.rec(f"Call Missed_{stamp}.m4a", size=1000)              # nothing in it
        self.rec(f"Call Ongoing_{stamp}.m4a", age=10)                 # still being written
        self.rec("Call Old_201010_101010.m4a")                        # long ago
        found = calls.recordings(datetime.now() - timedelta(days=1), set())
        self.assertEqual([calls.contact(p.name) for p in found], ["Dana"])
        self.assertEqual(calls.recordings(datetime.now() - timedelta(days=1), {f"Call Dana_{stamp}.m4a"}), [])

    def test_the_language_live_call_assistant_knows(self):
        with mock.patch.object(calls, "_lca_config", return_value={"language": "he", "languages": {"School": "he",
                                                                                                    "Sam": "en"}}):
            self.assertEqual(calls.language("Call Sam Cohen_261202_133954.m4a"), "en")
            self.assertEqual(calls.language("Call Unknown_261202_133954.m4a"), "he")

    def test_secrets_are_blanked_and_transcripts_not_kept(self):
        stamp = (NOW - timedelta(hours=3)).strftime("%y%m%d_%H%M%S")
        f = self.rec(f"Call Dana_{stamp}.m4a")
        os.utime(f, ((NOW - timedelta(hours=3)).timestamp(),) * 2)
        said = "OK so the code is 482913, and see you Tuesday at four at the clinic, great, bye"
        ask = mock.Mock(return_value=Answer(json.dumps(
            {"kind": "follow_up", "title": "Book the clinic", "why": "In your call with Dana you said you'd book.",
             "when": "2026-12-13T10:00"}), [], ""))
        with mock.patch.object(calls, "datetime", wraps=datetime) as dt, \
             mock.patch.object(proposals, "calendar_rows", return_value=[]):
            dt.now.return_value = NOW
            n, new = calls.read_calls({"Personal": 6}, {}, now=NOW, ask=ask, listen=lambda p, lang: said)
        self.assertEqual(n, 1)
        prompt = ask.call_args.args[0]
        self.assertNotIn("482913", prompt)
        self.assertIn("with Dana", prompt)
        self.assertEqual(ask.call_args.args[1], [])                      # no tools: it only reads
        self.assertEqual([(p["title"], p["source"]) for p in new], [("Book the clinic", "call")])
        state = calls.STATE.read_text(encoding="utf-8")
        self.assertNotIn("see you Tuesday", state)
        self.assertNotIn("see you Tuesday", proposals.STATE.read_text(encoding="utf-8"))

    def test_a_call_is_read_again_if_the_assistant_didnt_answer(self):
        stamp = (NOW - timedelta(hours=3)).strftime("%y%m%d_%H%M%S")
        f = self.rec(f"Call Dana_{stamp}.m4a")
        os.utime(f, ((NOW - timedelta(hours=3)).timestamp(),) * 2)
        listen = mock.Mock(return_value="we said Tuesday at four for the meeting, fine, see you then bye")
        with mock.patch.object(calls, "datetime", wraps=datetime) as dt, \
             mock.patch.object(proposals, "calendar_rows", return_value=[]):
            dt.now.return_value = NOW
            with self.assertRaises(claude.ClaudeError):
                calls.read_calls({"Personal": 6}, {}, now=NOW, ask=mock.Mock(side_effect=claude.ClaudeError("x")),
                                 listen=listen)
            calls.read_calls({"Personal": 6}, {}, now=NOW, ask=lambda *a, **k: Answer("NONE", [], ""), listen=listen)
            calls.read_calls({"Personal": 6}, {}, now=NOW, ask=lambda *a, **k: Answer("NONE", [], ""), listen=listen)
        self.assertEqual(listen.call_count, 2)            # again after the failure, then never again

    def test_the_first_run_never_reads_the_archive(self):
        self.rec("Call Old_261101_101010.m4a", age=40 * 86400)
        listen = mock.Mock(return_value="x" * 100)
        n, _ = calls.read_calls({"Personal": 6}, {}, now=datetime.now(), ask=lambda *a, **k: Answer("NONE", [], ""),
                                listen=listen)
        self.assertEqual(n, 0)
        listen.assert_not_called()

    def test_coaching_transcripts_from_the_repo_once_each_and_only_new(self):
        files = {"transcripts": [{"type": "file", "name": "2026-12-09-old-session.txt"},
                                 {"type": "file", "name": "2026-12-12-coding-coaching.txt"}],
                 "transcripts/2026-12-12-coding-coaching.txt": "[00:21] Them: send me your times, card 4580123412341234\n"
                                                              + "[01:00] You: I'll send availability tonight",
                 "debriefs/2026-12-12-coding-coaching.md": "# Coding coaching\n- Send the coach availability"}
        def get(path):
            key = path.split("/contents/")[1]
            if key not in files:
                raise RuntimeError("gh: 404")
            v = files[key]
            return json.dumps(v) if isinstance(v, list) else v
        ask = mock.Mock(return_value=Answer(json.dumps(
            {"kind": "follow_up", "title": "Send the coach your availability", "when": "2026-12-12T10:00",
             "why": "In your coaching session you said you'd send times."}), [], ""))
        with mock.patch.object(calls, "datetime", wraps=datetime) as dt, \
             mock.patch.object(proposals, "calendar_rows", return_value=[]):
            dt.now.return_value = NOW
            n, new = calls.read_calls({"Personal": 6}, {}, now=NOW, ask=ask, repo="me/notes", get=get)
            again = calls.read_calls({"Personal": 6}, {}, now=NOW, ask=ask, repo="me/notes", get=get)
        self.assertEqual(n, 1)                                            # the old one is before the first run
        prompt = ask.call_args.args[0]
        self.assertIn("coaching session: coding coaching", prompt)
        self.assertIn("Send the coach availability", prompt)              # its debrief came with it
        self.assertNotIn("4580123412341234", prompt)                      # secrets blanked
        self.assertEqual([p["title"] for p in new], ["Send the coach your availability"])
        self.assertEqual(again, (0, []))                                  # read once
        self.assertNotIn("availability tonight", calls.STATE.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
