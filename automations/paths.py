"""Where the automations keep what they remember: var/, next to the code.

Tests never touch it: when unittest is running (or AUTOMATIONS_VAR is set), it's a
temporary folder instead, so running the tests can't change the live state.
"""

from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _var() -> Path:
    if os.environ.get("AUTOMATIONS_VAR"):
        return Path(os.environ["AUTOMATIONS_VAR"])
    if "unittest" in sys.modules:
        d = tempfile.mkdtemp(prefix="automations-test-var-")
        os.environ["AUTOMATIONS_VAR"] = d          # the same folder for anything started from the tests
        atexit.register(shutil.rmtree, d, True)
        return Path(d)
    return ROOT / "var"


VAR = _var()
# The owner's private settings and rules (both git-ignored). Tests don't read them, so they pass
# on any clone: no private settings, and the public example rules.
TESTING = "unittest" in sys.modules
PRIVATE = None if TESTING else ROOT / "private.toml"
RULES = ROOT / ("rules.example.toml" if TESTING else "rules.toml")

# The tests' dates and times (Shabbat, reminders, quiet hours) are Israel wall-clock times, as on
# the phone: pin that time zone under tests, so they pass on a laptop or a CI runner elsewhere too.
TEST_TZ = "IST-2IDT,M3.4.4/26,M10.5.0"          # Israel time, as a POSIX TZ string
if TESTING and hasattr(time, "tzset"):
    os.environ["TZ"] = TEST_TZ
    time.tzset()


def write_atomic(path: str | os.PathLike, text: str) -> None:
    """Write `text` to `path` so that a crash, a kill or a full disk mid-write leaves the old copy
    whole, never half a file: write a temporary file beside it, then swap it in. The new file is
    readable by this user only (what's kept here is personal)."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
