"""⬆ Updates: what's offered, the Codex install script (run for real on a fake package), the card, and
the secretary's own update going back when the new version breaks."""

import hashlib
import io
import os
import shutil
import subprocess
import tarfile
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from automations import updates

DAY = 86400
NOW = 1_800_000_000.0


def release(version="0.177.4", days_ago=4, prerelease=False, digest=True, url=None):
    name = f"codex-package-{updates.TARGET}.tar.gz"
    published = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - days_ago * DAY))
    asset = {"name": name, "browser_download_url": url or
             f"https://github.com/openai/codex/releases/download/rust-v{version}/{name}"}
    if digest:
        asset["digest"] = "sha256:" + "a" * 64
    return {"tag_name": f"rust-v{version}", "prerelease": prerelease, "published_at": published,
            "assets": [{"name": "other.zip"}, asset]}


class OfferTest(unittest.TestCase):
    def test_a_stable_package_with_a_digest_is_offered_once_out_three_days(self):
        self.assertEqual(updates.codex_offer("0.174.0", release(), NOW)["version"], "0.177.4")
        self.assertIsNone(updates.codex_offer("0.174.0", release(days_ago=1), NOW))      # too new yet
        self.assertIsNone(updates.codex_offer("0.177.4", release(), NOW))                # already there
        self.assertIsNone(updates.codex_offer("0.174.0", release(prerelease=True), NOW))
        self.assertIsNone(updates.codex_offer("0.174.0", release(digest=False), NOW))    # nothing to check it by
        self.assertIsNone(updates.codex_offer("0.174.0", release(url="https://example.com/x.tar.gz"), NOW))
        self.assertIsNone(updates.codex_offer("", release(), NOW))                       # Codex not installed

    def test_the_log_shows_broken_code_not_a_network_hiccup(self):
        log = ("09:33 ERROR rule travel-watch: action travel_watch failed\nTraceback (most recent call last):\n"
               "ImportError: cannot import name 'travel'\n09:34 WARNING mail: ConnectionError: timed out\n"
               "2026-12-15 10:00:00 daemon exited with 1; starting again (crash 1)\n")
        errors = updates.code_errors(log)
        self.assertEqual(len(errors), 2)
        self.assertTrue(any("ImportError" in e for e in errors) and any("daemon exited" in e for e in errors))
        self.assertEqual(updates.code_errors("ERROR mail: ConnectionError: timed out\nOSError: no route"), [])


class CardTest(unittest.TestCase):
    CODEX = {"version": "0.177.4", "published": NOW - 4 * DAY}
    MINE = {"behind": 4, "head": "abc", "commits": ["One", "Two", "Three"], "blocked": ""}

    def test_buttons_for_what_can_be_tapped_and_a_line_for_packages(self):
        text, buttons = updates.card(self.CODEX, self.MINE, 12, "0.174.0")
        self.assertIn("Codex 0.174.0 → 0.177.4", text)
        self.assertIn("One; Two; Three; …", text)
        self.assertIn("Termux: 12 package update(s)", text)
        self.assertEqual(buttons, [("⬆ Update both", "update all 0.177.4"), ("⏰ Tomorrow", "update remind")])
        _, buttons = updates.card(self.CODEX, None, 0, "0.174.0")         # one thing: its own button
        self.assertEqual(buttons[0], ("⬆ Update Codex", "update codex 0.177.4"))
        _, buttons = updates.card(None, self.MINE, 0, "0.174.0")
        self.assertEqual(buttons[0], ("⬆ Update secretary", "update secretary"))

    def test_a_copy_with_its_own_changes_gets_no_button_and_packages_never_do(self):
        text, buttons = updates.card(None, {**self.MINE, "blocked": "this copy has changes not committed yet"},
                                     3, "0.174.0")
        self.assertIn("ask the assistant", text)
        self.assertEqual(buttons, [])

    def test_the_daily_check_shows_a_card_once_and_packages_once_a_month(self):
        posted = []
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(updates, "STATE", Path(d) / "u.json"), \
                mock.patch.object(updates, "installed_codex", return_value="0.174.0"), \
                mock.patch.object(updates, "self_offer", return_value=None):
            get = lambda url: release()                                   # noqa: E731
            look = lambda now: updates.check(lambda t, b: posted.append(t), now, get, packages=lambda: 5)  # noqa: E731
            self.assertIn("Termux: 5", look(NOW))
            self.assertEqual(look(NOW + DAY), "")                        # the same card: not every day
            self.assertNotIn("Termux", look(NOW + 4 * DAY))               # again after a while, packages said once
            updates.snooze(NOW + 4 * DAY)
            self.assertEqual(look(NOW + 5 * DAY), "")                    # Later: nothing for 3 days
            self.assertEqual(len(posted), 2)
            updates.remind(NOW + 8 * DAY)
            self.assertEqual(look(NOW + 8 * DAY + 3600), "")             # ⏰ Tomorrow: not today
            self.assertIn("Codex", look(NOW + 9 * DAY))
            updates.remind(NOW + 9 * DAY)                                # shown just now, ⏰ Tomorrow again
            self.assertIn("Codex", look(NOW + 10 * DAY))                 # the next day: back, though nothing changed
            self.assertEqual(look(NOW + 11 * DAY), "")                   # and then as usual
            self.assertEqual(len(posted), 4)


@unittest.skipUnless(shutil.which("bash") and shutil.which("curl") and shutil.which("sha256sum"), "needs a shell")
class InstallScriptTest(unittest.TestCase):
    """The script that installs a Codex package, run for real on a fake one in a temporary home."""

    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home, True)
        old = self.home / ".local/share/codex/0.174.0/bin"
        old.mkdir(parents=True)
        for name in updates.LINKS:
            self._exe(old / name, "0.174.0")
        (self.home / ".local/bin").mkdir(parents=True)
        for name in updates.LINKS:
            os.symlink(old / name, self.home / ".local/bin" / name)

    def _exe(self, path, version):
        path.write_text(f"#!/bin/sh\necho codex-cli {version}\n")
        path.chmod(0o755)

    def _package(self, version):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            for name in updates.LINKS:
                data = f"#!/bin/sh\necho codex-cli {version}\n".encode()
                info = tarfile.TarInfo(f"bin/{name}")
                info.size, info.mode = len(data), 0o755
                tar.addfile(info, io.BytesIO(data))
        path = self.home / "pkg.tar.gz"
        path.write_bytes(buf.getvalue())
        return {"version": version, "url": path.as_uri(), "sha256": hashlib.sha256(buf.getvalue()).hexdigest()}

    def _run(self, script):
        env = {**os.environ, "HOME": str(self.home), "PATH": f"{self.home}/.local/bin:{os.environ['PATH']}"}
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, timeout=60)

    def test_a_checked_package_goes_next_to_the_old_one_and_can_be_undone(self):
        out = self._run(updates.install_script(self._package("0.177.4")))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("codex-cli 0.177.4", out.stdout)
        self.assertTrue(os.readlink(self.home / ".local/bin/codex").endswith("/0.177.4/bin/codex"))
        self.assertTrue((self.home / ".local/share/codex/0.174.0/bin/codex").exists())     # the old one is kept
        old = {m.split()[1]: m.split()[2] for m in out.stdout.splitlines() if m.startswith("OLD ")}
        self.assertEqual(set(old), set(updates.LINKS))
        back = self._run(updates.restore_script(old))
        self.assertIn("codex-cli 0.174.0", back.stdout)

    def test_a_package_that_fails_its_check_changes_nothing(self):
        r = {**self._package("0.177.4"), "sha256": "0" * 64}
        out = self._run(updates.install_script(r))
        self.assertNotEqual(out.returncode, 0)
        self.assertTrue(os.readlink(self.home / ".local/bin/codex").endswith("/0.174.0/bin/codex"))
        self.assertFalse((self.home / ".local/share/codex/0.177.4").exists())

    def test_a_link_that_isnt_the_codex_packages_is_left_alone(self):
        (self.home / ".local/bin/codex-code-mode-host").unlink()
        self._exe(self.home / ".local/bin/codex-code-mode-host", "mine")
        out = self._run(updates.install_script(self._package("0.177.4")))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertFalse(os.path.islink(self.home / ".local/bin/codex-code-mode-host"))

    def test_only_a_plain_version_and_digest_get_into_the_script(self):
        with self.assertRaises(AssertionError):
            updates.install_script({"version": "1.0.0; rm -rf ~", "url": "x", "sha256": "a" * 64})


class SelfUpdateTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        self.log = Path(d) / "automations.log"
        self.log.write_text("before\n")
        for name, value in (("STATE", Path(d) / "u.json"), ("LOG", self.log)):
            mock.patch.object(updates, name, value).start()
        mock.patch.object(updates, "self_offer", return_value={
            "behind": 2, "head": "new", "commits": ["x"], "blocked": ""}).start()
        self.git = mock.patch.object(updates, "_git", side_effect=self._git).start()
        self.restart = mock.patch.object(updates, "_restart").start()
        mock.patch.object(updates, "_running", return_value=True).start()
        self.addCleanup(mock.patch.stopall)
        self.notes = []

    def _git(self, *args, **_):
        return subprocess.CompletedProcess(args, 0, "old\n" if args[0] == "rev-parse" else "", "")

    def calls(self):
        return [c.args for c in self.git.call_args_list]

    def test_failing_tests_change_nothing(self):
        with mock.patch.object(updates, "_run_tests", return_value=(False, "2 test(s) fail: a, b")):
            self.assertFalse(updates.update_self(lambda t, x: self.notes.append(t + x), sleep=lambda s: None))
        self.assertFalse(any(c[0] == "merge" for c in self.calls()))
        self.restart.assert_not_called()
        self.assertIn("Nothing changed", self.notes[-1])

    def test_a_code_error_after_the_restart_goes_back(self):
        def broken(_):
            with open(self.log, "a") as f:
                f.write("ImportError: cannot import name 'travel'\n")
        with mock.patch.object(updates, "_run_tests", return_value=(True, "600")):
            self.assertFalse(updates.update_self(lambda t, x: self.notes.append(t + x), sleep=broken))
        self.assertIn(("merge", "-q", "--ff-only", "new"), self.calls())
        self.assertIn(("reset", "-q", "--keep", "old"), self.calls())
        self.assertEqual(self.restart.call_count, 2)
        self.assertIn("undone", self.notes[-1])

    def test_a_clean_run_stays(self):
        with mock.patch.object(updates, "_run_tests", return_value=(True, "600")):
            self.assertTrue(updates.update_self(lambda t, x: self.notes.append(t + x), sleep=lambda s: None))
        self.assertFalse(any(c[0] == "reset" for c in self.calls()))
        self.assertIn("600 tests passed", self.notes[-1])


if __name__ == "__main__":
    unittest.main()
