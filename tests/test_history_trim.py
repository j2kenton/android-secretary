"""History files don't keep messages' words for ever: after 30 days the words leave
judged.jsonl, the groups' surfaced.jsonl and log.jsonl (as they already left
triaged.jsonl's chat rows and the groups' messages.jsonl). And secretary.recent()
reads triaged.jsonl from its end, so a long history doesn't slow every card."""

import json
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from automations import groups, secretary

NOW = datetime(2030, 1, 4, 16, 30)
OLD, NEW = "2029-11-01 10:00", "2030-01-03 10:00"


def _write(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")


class Trim(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.patches = [mock.patch.object(secretary, "JUDGED", self.dir / "j.jsonl"),
                        mock.patch.object(secretary, "TRIAGED", self.dir / "t.jsonl"),
                        mock.patch.object(groups, "DIR", self.dir),
                        mock.patch.object(groups, "MESSAGES", self.dir / "m.jsonl"),
                        mock.patch.object(groups, "SURFACED", self.dir / "s.jsonl"),
                        mock.patch.object(groups, "LOG", self.dir / "log.jsonl")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.dir, True)

    def test_judged_words_go_the_decision_and_summary_stay(self):
        _write(secretary.JUDGED, [{"at": OLD, "app": "Blind", "keep": "summary", "done": True, "title": "Post",
                                   "text": "old words", "summary": "A layoff rumour"},
                                  {"at": NEW, "app": "Blind", "keep": "card", "done": True, "title": "Post",
                                   "text": "new words", "summary": "s"}])
        self.assertEqual(secretary.strip_old_judged(now=NOW), 1)
        rows = secretary._read(secretary.JUDGED)
        self.assertEqual([r["text"] for r in rows], ["", "new words"])
        self.assertEqual((rows[0]["keep"], rows[0]["summary"]), ("summary", "A layoff rumour"))
        self.assertEqual(secretary.strip_old_judged(now=NOW), 0)            # nothing more to do

    def test_surfaced_words_and_old_log_entries_go(self):
        _write(groups.SURFACED, [{"at": OLD, "line": "Water cut at 10", "do": "card", "group": "Building",
                                  "nid": "g1", "url": "", "text": "Dov: water cut at 10"},
                                 {"at": NEW, "line": "Lift fixed", "do": "summary", "group": "Building",
                                  "nid": "g2", "url": "", "text": "Rina: lift fixed"}])
        _write(groups.LOG, [{"at": OLD, "what": "card", "group": "Building", "line": "water cut at 10"},
                            {"at": NEW, "what": "summary", "group": "Building", "line": "lift fixed"}])
        self.assertEqual(groups.strip_old_text(now=NOW), 2)
        surfaced = groups._read(groups.SURFACED)
        self.assertEqual([(r["line"], r["text"]) for r in surfaced],
                         [("Water cut at 10", ""), ("Lift fixed", "Rina: lift fixed")])
        self.assertEqual([r["line"] for r in groups._read(groups.LOG)], ["lift fixed"])

    def test_recent_reads_from_the_end_across_blocks(self):
        now = datetime.now()
        at = lambda days: (now - timedelta(days=days)).strftime("%Y-%m-%d %H:%M")
        rows = [{"at": at(d), "title": f"t{d}", "text": "x" * 50} for d in (40, 30, 10, 5, 3.5, 1, 0.5)]
        rows.insert(5, {"at": at(2.5), "title": "late", "text": "triaged later than the row before it"})
        _write(secretary.TRIAGED, rows)
        with open(secretary.TRIAGED, "a", encoding="utf-8") as f:
            f.write("not json\n")
        with mock.patch.object(secretary, "_lines_from_end", side_effect=_small):
            got = secretary.recent(days=3)
        self.assertEqual([r["title"] for r in got], ["late", "t1", "t0.5"])
        self.assertEqual([r["title"] for r in secretary.recent(days=4)], ["t3.5", "late", "t1", "t0.5"])

    def test_recent_stops_reading_a_day_past_the_window(self):
        now = datetime.now()
        at = lambda days: (now - timedelta(days=days)).strftime("%Y-%m-%d %H:%M")
        _write(secretary.TRIAGED, [{"at": at(d), "title": f"t{d}"} for d in (300, 200, 100, 4, 1)])
        read = []
        real = _small

        def counting(path):
            for line in real(path):
                read.append(line)
                yield line
        with mock.patch.object(secretary, "_lines_from_end", side_effect=counting):
            self.assertEqual([r["title"] for r in secretary.recent(days=2)], ["t1"])
        self.assertEqual(len(read), 2)                    # t1, then t4 (past 2 days + 1) ends it

    def test_no_file_no_records(self):
        self.assertEqual(secretary.recent(), [])


_real_lines = secretary._lines_from_end


def _small(path):
    return _real_lines(path, 17)                          # tiny blocks: lines cross block edges


if __name__ == "__main__":
    unittest.main()
