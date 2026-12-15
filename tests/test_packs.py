"""A fresh install starts from the core rules (rules.example.toml) and switches packs on by name
(packs/*.toml). The owner's own rules.toml, with no packs line, loads exactly as before."""

import logging
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from automations import android, claude, engine, rules
from automations.rules import ConfigError, config, load

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "rules.example.toml"


class PackTests(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def write(self, text: str) -> Path:
        p = self.d / "rules.toml"
        p.write_text(text, encoding="utf-8")
        return p

    def test_every_pack_loads_with_the_core_and_the_example_settings(self):
        names = rules.packs()
        self.assertEqual(names, ["backup", "calls", "ensemble", "google", "groups", "israel", "school", "tasker"])
        text = EXAMPLE.read_text(encoding="utf-8").replace("packs = []", f"packs = {names!r}".replace("'", '"'), 1)
        _, all_rules = load(self.write(text), ROOT / "private.example.toml")
        core = {r["name"] for r in tomllib.loads(EXAMPLE.read_text(encoding="utf-8"))["rule"]}
        self.assertGreater(len(all_rules), len(core) + 15)
        self.assertLessEqual({"morning-summary", "secretary-triage", "group-digest", "school-digest",
                              "calendar-copy", "parcel-waiting", "backup"}, {r.name for r in all_rules})
        self.assertTrue(all(r.enabled for r in all_rules if r.name.startswith("ensemble")))   # on, once picked

    def test_no_rule_is_in_two_places(self):
        seen = {}
        for path in [EXAMPLE, *sorted(rules.PACKS.glob("*.toml"))]:
            for r in tomllib.loads(path.read_text(encoding="utf-8")).get("rule", []):
                self.assertNotIn(r["name"], seen, f"{r['name']} in {path.name} and {seen.get(r['name'])}")
                seen[r["name"]] = path.name

    def test_a_rule_of_the_same_name_takes_the_packs_place(self):
        p = self.write('packs = ["israel"]\n[[rule]]\nname = "parcel-waiting"\nsource = "notification"\n'
                       'enabled = false\nactions = []\n')
        [mine] = [r for r in config(p)["rule"] if r["name"] == "parcel-waiting"]
        self.assertIs(mine["enabled"], False)

    def test_an_unknown_pack_is_refused(self):
        with self.assertRaisesRegex(ConfigError, "unknown pack 'banks'"):
            config(self.write('packs = ["banks"]\n'))
        with self.assertRaisesRegex(ConfigError, "a list of pack names"):
            config(self.write('packs = "israel"\n'))

    def test_without_a_packs_line_nothing_changes(self):
        p = self.write('[[rule]]\nname = "a"\nsource = "sms"\nactions = []\n[noise]\ntitles = ["x"]\n')
        self.assertEqual(config(p), tomllib.loads(p.read_text()))

    def test_an_optional_table_may_be_missing_a_required_one_may_not(self):
        p = self.write('[[rule]]\nname = "a"\nsource = "clock"\nactions = [{ type = "weekly_ideas", '
                       'secretary_cfg = "@secretary?" }]\n')
        [r] = load(p, self.d / "none.toml")[1]
        self.assertEqual(r.actions[0]["secretary_cfg"], {})
        (self.d / "private.toml").write_text('[secretary]\ndecided = ["x"]\n')
        [r] = load(p, self.d / "private.toml")[1]
        self.assertEqual(r.actions[0]["secretary_cfg"], {"decided": ["x"]})
        with self.assertRaisesRegex(ConfigError, r"no \[secretary\] table"):
            load(self.write(p.read_text().replace("@secretary?", "@secretary")), self.d / "none.toml")


class FreshInstallTests(unittest.TestCase):
    """The core rules with the starter private.toml, as on a new phone: they load, and each one's
    actions run once without an error (phone and assistant answering with nothing)."""

    def test_core_rules_run_with_no_private_settings(self):
        d = Path(tempfile.mkdtemp())
        _, core = load(EXAMPLE, ROOT / "private.starter.toml")      # what bin/setup starts a phone with
        self.assertGreaterEqual(len(core), 10)
        samples = {"clock": {"source": "clock", "id": "clock:test", "time": "12:00"},
                   "sms": {"source": "sms", "id": "sms:1", "number": "0500000000", "contact": "",
                           "body": "Your appointment is on 3/1 at 10:00", "test": True},
                   "notification": {"source": "notification", "id": "notification:1", "key": "k1",
                                    "package": "com.whatsapp", "app": "whatsapp", "title": "Dana",
                                    "body": "See you at 5?", "when": ""}}
        errors = []
        with mock.patch.object(android, "_run", return_value="[]"), \
                mock.patch.object(claude, "ask", return_value=claude.Answer("", [], "")), \
                mock.patch("urllib.request.urlopen", side_effect=OSError("offline")), \
                mock.patch("subprocess.run", side_effect=OSError("no programs here")), \
                mock.patch("subprocess.Popen", side_effect=OSError("no programs here")), \
                mock.patch.object(engine.log, "exception", side_effect=lambda *a, **k: errors.append(a)):
            e = engine.Engine(core, d / "state.json")
            for rule in core:
                e._run_now(rule, samples[rule.source])
        self.assertEqual(errors, [])

    def test_core_rules_load_with_no_private_settings_at_all(self):
        self.assertGreaterEqual(len(load(EXAMPLE, Path(tempfile.mkdtemp()) / "none.toml")[1]), 10)


if __name__ == "__main__":
    unittest.main()
