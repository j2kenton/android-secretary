"""The apps the secretary reads are one file each in automations/apps/, in one shape:
a new app is one file, found by itself, and every table the code keeps (names, chat
apps, urgent apps, never-snoozed apps, Mark as read buttons, launch screens) comes from
those files."""

import re
import tempfile
import unittest
from pathlib import Path

from automations import android, apps, digest, secretary, urgent
from automations.actions import cards, chat_cards
from automations.rules import ConfigError, Rule, load

ROOT = Path(__file__).resolve().parent.parent


class AppFiles(unittest.TestCase):
    def test_every_file_has_one_app_with_a_unique_key_and_packages(self):
        files = sorted(p.stem for p in (ROOT / "automations" / "apps").glob("*.py") if p.stem != "__init__")
        self.assertEqual(sorted(a.key for a in apps.APPS.values()), files)       # key = file name
        every = [p for a in apps.APPS.values() for p in a.packages]
        self.assertEqual(len(every), len(set(every)), "a package in two app files")
        for a in apps.APPS.values():
            self.assertIn(a.kind, ("chat", "sms", "email", "other"), a.key)
            self.assertTrue(a.name and a.packages, a.key)
            if a.launcher:
                self.assertTrue(a.launcher.split("/")[0] in a.packages, a.key)

    def test_the_tables_come_from_the_files(self):
        self.assertEqual(set(chat_cards.CHAT_APPS), {p for a in apps.APPS.values() if a.chat_card for p in a.packages})
        self.assertEqual(set(secretary.CHAT_APPS), {p for a in apps.APPS.values() if a.chat_words for p in a.packages})
        self.assertEqual(set(urgent.APPS), {p for a in apps.APPS.values() if a.urgent for p in a.packages})
        self.assertEqual(set(android.NEVER_SNOOZE), {p for a in apps.APPS.values() if not a.snooze for p in a.packages})
        self.assertEqual(set(cards.SMS_APPS), {p for a in apps.APPS.values() if a.kind == "sms" for p in a.packages})
        for a in apps.APPS.values():
            for p in a.packages:
                self.assertEqual(digest.app_name(p), a.name)
                self.assertEqual(android.MARK_READ_BUTTON.get(p, ""), a.mark_read)
                if a.launcher:
                    self.assertEqual(android.LAUNCHERS[p], a.launcher)

    def test_what_each_app_does_today(self):
        """The split kept every app's behaviour: these are the tables as they were."""
        self.assertEqual(set(chat_cards.CHAT_APPS), {"com.whatsapp", "com.whatsapp.w4b", "org.telegram.messenger",
                                                     "com.samsung.android.messaging", "com.google.android.apps.messaging"})
        self.assertEqual(set(secretary.CHAT_APPS), {"com.whatsapp", "org.telegram.messenger", "com.samsung.android.messaging",
                                                    "com.google.android.apps.messaging", "com.linkedin.android"})
        self.assertEqual(set(urgent.APPS), {"com.whatsapp", "com.samsung.android.messaging",
                                            "com.google.android.apps.messaging"})
        self.assertEqual(set(android.NEVER_SNOOZE), {"com.whatsapp", "com.whatsapp.w4b", "org.telegram.messenger"})
        self.assertEqual((cards.GMAIL, cards.ZOHO, cards.TELEGRAM),
                         ("com.google.android.gm", "com.zoho.mail", "org.telegram.messenger"))

    def test_no_table_of_messaging_packages_outside_the_app_files(self):
        """A list or dict naming two or more of the apps' packages belongs in their files."""
        known = set(apps.packages())
        for f in (ROOT / "automations").rglob("*.py"):
            if "apps" in f.relative_to(ROOT / "automations").parts[:1]:
                continue
            for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                named = {p for p in re.findall(r'"([a-z0-9_.]+)"', line) if p in known}
                self.assertLess(len(named), 2, f"{f.name}:{n} lists apps' packages: move it into automations/apps/")


class AppRules(unittest.TestCase):
    def _load(self, rule: str):
        d = Path(tempfile.mkdtemp())
        (d / "rules.toml").write_text(rule, encoding="utf-8")
        return load(d / "rules.toml", d / "none.toml")[1]

    def test_a_rule_can_name_an_app(self):
        [r] = self._load('[[rule]]\nname = "tg"\nsource = "notification"\napp = "telegram"\n'
                         'actions = [{ type = "log" }]\n')
        self.assertTrue(r.matches({"source": "notification", "package": "org.telegram.messenger"}))
        self.assertFalse(r.matches({"source": "notification", "package": "com.whatsapp"}))
        [r] = self._load('[[rule]]\nname = "chats"\nsource = "notification"\napp = ["telegram", "whatsapp_business"]\n'
                         'actions = [{ type = "log" }]\n')
        self.assertTrue(r.matches({"source": "notification", "package": "com.whatsapp.w4b"}))
        self.assertFalse(r.matches({"source": "notification", "package": "com.whatsapp"}))
        self.assertFalse(r.matches({"source": "notification"}))

    def test_an_unknown_app_or_a_non_notification_rule_is_refused(self):
        with self.assertRaisesRegex(ConfigError, "unknown app 'signal'"):
            self._load('[[rule]]\nname = "x"\nsource = "notification"\napp = "signal"\nactions = []\n')
        with self.assertRaisesRegex(ConfigError, "app is for notification rules"):
            self._load('[[rule]]\nname = "x"\nsource = "sms"\napp = "whatsapp"\nactions = []\n')
        for bad in ('["whatsapp", "signal"]', '3'):
            with self.assertRaisesRegex(ConfigError, "unknown app"):
                self._load(f'[[rule]]\nname = "x"\nsource = "notification"\napp = {bad}\nactions = []\n')

    def test_rule_without_app_matches_as_before(self):
        r = Rule(name="any", source="notification", actions=[])
        self.assertTrue(r.matches({"source": "notification", "package": "com.example"}))


if __name__ == "__main__":
    unittest.main()
