"""The apps the secretary reads, one file each, all in one shape (App below).

Every Android notification reaches the daemon the same way (sources.NotificationSource);
what differs per app is in its file here: its name, its package names, whether people
write to the owner there (one card per chat, the chat memory), whether its words count as
chat messages (they leave the history after 30 days), whether the urgent watch reads it,
whether it may be snoozed, its own "Mark as read" button and its launch screen.

To add an app: copy a file here, change its fields, and that's all: it's found by itself,
rules can name it (`app = "telegram"`), and the cards, the secretary and the history
already treat it by its fields. Anything an app needs beyond these fields (WhatsApp's chat
ids, say) stays in the code that does it, through automations/android.py.
"""

from __future__ import annotations

import importlib
import pkgutil
from dataclasses import dataclass


@dataclass(frozen=True)
class App:
    key: str                         # the name rules use: app = "whatsapp"
    name: str                        # what cards and summaries call it
    packages: tuple[str, ...]        # its Android package names
    kind: str = "other"              # "chat", "sms", "email" or "other"
    chat_card: bool = False          # one card per chat or person, its messages listed (chat_cards.py)
    chat_words: bool = False         # its messages are people talking: their words leave triaged.jsonl
    #                                  after 30 days, and they feed the chat memory
    urgent: bool = False             # the urgent watch (urgent.py) reads it
    snooze: bool = True              # False: never snoozed (Android would hide the chat's later messages)
    mark_read: str = ""              # the label of its notification's own "Mark as read" button
    launcher: str = ""               # its launch screen ("pkg/.Activity"), when it's known


def _load() -> dict[str, App]:
    found: dict[str, App] = {}
    for info in pkgutil.iter_modules(__path__):
        app = getattr(importlib.import_module(f"{__name__}.{info.name}"), "APP", None)
        if isinstance(app, App):
            found[app.key] = app
    return dict(sorted(found.items()))


APPS: dict[str, App] = _load()
_BY_PACKAGE = {p: a for a in APPS.values() for p in a.packages}


def by_package(package: str) -> App | None:
    return _BY_PACKAGE.get(package or "")


def key_of(package: str) -> str:
    """The app's key for a package name ("" for an app with no file here)."""
    app = by_package(package)
    return app.key if app else ""


def packages(field: str = "", value=True) -> tuple[str, ...]:
    """The package names of the apps whose `field` is `value` (all of them without a field),
    in the order of their files."""
    return tuple(p for a in APPS.values() if not field or getattr(a, field) == value for p in a.packages)


def package(key: str) -> str:
    """An app's (first) package name, by its key."""
    return APPS[key].packages[0]


def names() -> dict[str, str]:
    return {p: a.name for a in APPS.values() for p in a.packages}
