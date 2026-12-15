"""The actions folder: each part of it lives in one file, the package hands out
every name as before, and tests patch a name where it lives.

A patch on the package itself, on actions._own_card say, would only
change the package's copy of the name, which the code never calls, so the test
would pass without testing anything. These checks make that fail loudly."""
import ast
import re
import unittest
from pathlib import Path

from automations import actions

ROOT = Path(__file__).resolve().parent.parent
FOLDER = ROOT / "automations" / "actions"


def _defined(path: Path) -> set[str]:
    names = set()
    for n in ast.parse(path.read_text()).body:
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
            names.add(n.name)
        elif isinstance(n, ast.Assign):
            names.update(t.id for t in n.targets if isinstance(t, ast.Name))
        elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name):
            names.add(n.target.id)
    return names - {"log"}


PARTS = {p.stem: _defined(p) for p in FOLDER.glob("*.py") if p.stem != "__init__"}


class Layout(unittest.TestCase):
    def test_each_name_lives_in_one_file(self):
        seen = {}
        for part, names in PARTS.items():
            for name in names:
                self.assertNotIn(name, seen, f"{name} is in both {seen.get(name)}.py and {part}.py")
                seen[name] = part

    def test_the_package_hands_out_every_name(self):
        for part, names in PARTS.items():
            module = getattr(actions, part)
            for name in names:
                self.assertIs(getattr(actions, name), getattr(module, name), f"actions.{name} isn't {part}.{name}")

    def test_parts_use_each_other_through_the_file(self):
        """cards._own_card(...), never `from .cards import _own_card`: a patch on
        cards._own_card then reaches every caller."""
        for path in FOLDER.glob("*.py"):
            if path.stem == "__init__":
                continue
            for n in ast.parse(path.read_text()).body:
                if isinstance(n, ast.ImportFrom) and n.level == 1:
                    self.assertIsNone(n.module, f"{path.name}: from .{n.module} import ...")

    def test_tests_patch_a_name_where_it_lives(self):
        where = {name: part for part, names in PARTS.items() for name in names}
        wrong = []
        for f in sorted((ROOT / "tests").glob("*.py")):
            text = f.read_text()
            for name in re.findall(r'patch\.object\(\s*actions,\s*"([A-Za-z_]+)"', text):
                if name in where:
                    wrong.append(f'{f.name}: patch.object(actions.{where[name]}, "{name}")')
            for name in re.findall(r'patch\(\s*"automations\.actions\.([A-Za-z_]+)"', text):
                if name in where:
                    wrong.append(f'{f.name}: patch("automations.actions.{where[name]}.{name}")')
        self.assertEqual(wrong, [], "patch these where they live")


if __name__ == "__main__":
    unittest.main()
