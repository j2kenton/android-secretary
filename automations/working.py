"""What's under way right now (owner, 2027-01-01: "make sure that all in-progress notifications look the same").

A card for work that's going on is posted by cards._in_progress: 🔄 and what's being done in its title, and the
circling arrows as its icon. The card that says how it went takes its place. When the work never gets that far (it
failed in a way nobody foresaw, or Android ended it), nothing would: the card would say "🔄 Adding" for ever. So each
is noted here with the process doing the work, and the daemon looks (stopped()) for notes whose process is gone.

Kept in var/working/, a file per card, because a tap's work and the daemon are separate processes.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from .paths import VAR, write_atomic

DIR = VAR / "working"


def _file(nid: str) -> Path:
    return DIR / hashlib.sha1(nid.encode()).hexdigest()[:16]


def start(nid: str, what: str, again: str = "") -> None:
    """This process is at work on what the card `nid` shows. `again`: the command that tries it once more."""
    DIR.mkdir(parents=True, exist_ok=True)
    write_atomic(_file(nid), json.dumps({"nid": nid, "what": what, "again": again, "pid": os.getpid()},
                                        ensure_ascii=False))


def done(nid: str) -> None:
    """Another card took its place."""
    _file(nid).unlink(missing_ok=True)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:                              # gone, or its number is another app's by now
        return False
    return True


def stopped() -> list[dict]:
    """Work whose process is gone with its card still noted: {nid, what, again}. done() once it's dealt with."""
    out = []
    for f in DIR.glob("[0-9a-f]*") if DIR.is_dir() else ():
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            if not _alive(int(d["pid"])):
                out.append({"nid": d["nid"], "what": d["what"], "again": d.get("again", "")})
        except FileNotFoundError:                # finished just now
            pass
        except (OSError, ValueError, KeyError, TypeError):
            f.unlink(missing_ok=True)            # a damaged note says nothing
    return out
