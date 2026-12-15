"""Every relative import in automations/ names something that exists, including the
ones inside functions, which only run when their rule fires (after actions.py
became a folder, `from . import travel` there broke the travel watch)."""

import ast
import importlib
import unittest
from pathlib import Path

import automations

ROOT = Path(automations.__file__).parent


class ActionsImportsTest(unittest.TestCase):
    def test_every_relative_import_resolves(self):
        bad = []
        for path in sorted(ROOT.rglob("*.py")):
            parts = path.relative_to(ROOT).with_suffix("").parts
            package = ".".join(("automations",) + parts[:-1])     # the package the file is in (or is)
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(node, ast.ImportFrom) or not node.level:
                    continue
                base = package.rsplit(".", node.level - 1)[0] if node.level > 1 else package
                mod = importlib.import_module(f"{base}.{node.module}" if node.module else base)
                for alias in node.names:
                    if not hasattr(mod, alias.name):
                        try:
                            importlib.import_module(f"{mod.__name__}.{alias.name}")
                        except ImportError:
                            bad.append(f"{path.relative_to(ROOT)}:{node.lineno} {alias.name} from {mod.__name__}")
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
