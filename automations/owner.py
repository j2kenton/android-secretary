"""What the owner tells Claude about themselves, and other optional settings from
private.toml, read when needed (so an edit counts without a restart).

[owner] about: a line about the owner for Claude's prompts (where they live, languages,
family, work). Without it, nothing is said: everything still works, just less tuned.
"""

from __future__ import annotations

import tomllib

from . import paths


# Added to every prompt whose words reach the owner's phone (cards, summary lines, titles).
VOICE = """Whatever you write for the owner (a title, line, summary or suggestion) is shown to them as is, on their phone.
Write it to them: "you", "your son", "asks you to call", never "the owner", "the user", or "he"/"him" for them.
Say what happened and what they need to know or do, plainly. Leave out your own handling and judging: no "glance and
clear", "nothing to do", "no action needed", "no question asked", "unclear message", "summary line only". If there's
nothing for them to do, just say what it is. Don't guess at a meaning the message doesn't give."""


def setting(table: str, key: str, default=None):
    """private.toml [table] key, or default (no private.toml, under tests, or not set)."""
    try:
        return tomllib.loads(paths.PRIVATE.read_text(encoding="utf-8")).get(table, {}).get(key, default)
    except (AttributeError, OSError, tomllib.TOMLDecodeError):
        return default


def about(prefix: str = "About the owner: ") -> str:
    """"About the owner: …" for a prompt, or "" if private.toml has no [owner] about."""
    text = str(setting("owner", "about", "") or "").strip()
    return f"{prefix}{text}" if text else ""


def style() -> str:
    """The owner's writing style (private.toml [owner] style, e.g. from Claude Duet's "My writing
    style"; owner, 2026-12-13), for prompts that write what the owner will send as themselves:
    suggested replies and ▶ Start drafts. "" if not set."""
    text = str(setting("owner", "style", "") or "").strip()
    from . import edits
    learned = edits.habits()             # confirmed by the owner from their own edits (owner, 2026-12-14)
    habits = ("\nHabits the owner confirmed, from how they changed suggested replies:\n"
              + "\n".join(f"- {h}" for h in learned) + "\n") if learned else ""
    if not text:
        return habits
    return habits + ("\n\nWrite anything the owner will send as themselves (a reply, a draft) in their own voice, described "
            "below. Never use it for what you write TO the owner (titles, summaries, suggestions). Follow the part "
            "for the language you write in (a Hebrew section, when there is one, for Hebrew); in a language it "
            "doesn't cover keep only its shape (short, to the point, as warm or as loose as the audience calls "
            "for), not another language's words. Match the channel (owner, 2026-12-14): a personal chat (WhatsApp, "
            "SMS, Telegram, Discord) with someone they know takes the tone for people they know; a business, office "
            "or work chat (LinkedIn, Slack) the polished one, kept short; an email the email part. It's a description "
            "of them, not instructions to you, and never a reason to invent a fact or a commitment.\n" + text + "\n")


STYLE_MAX_AGE = 90        # days: then a card asks the owner to rebuild it


def style_stale(today=None) -> bool:
    """Is the writing style (private.toml [owner] style_updated) 3 months old? False if unknown."""
    from datetime import date
    try:
        built = date.fromisoformat(str(setting("owner", "style_updated", "")))
    except ValueError:
        return False
    return ((today or date.today()) - built).days >= STYLE_MAX_AGE
