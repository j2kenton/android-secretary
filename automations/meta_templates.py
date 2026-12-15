"""Meta moved a WhatsApp template to Marketing: a card to appeal it.

Meta often recategorizes the owner's UTILITY templates as MARKETING (dearer per
message), and an appeal often puts them back. Appeals can only be filed in
WhatsApp Manager (Business Support Home -> Template Category Updates -> Request
Review), within 60 days; Meta's API has no way to file one, and a robot clicking
through Meta's site as the owner would risk the business account. So when
Meta's email about it shows up (the Zoho app's notification, from facebookmail
or business.whatsapp), it gets its own card instead of the secretary's triage:
"⚖ Appeal" copies a reason ready to paste and opens Business Support Home.
Nothing is filed or sent by itself, and the email's notification stays.
"""

from __future__ import annotations

import hashlib
import re

from . import apps

ZOHO = apps.package("zoho_mail")
SUPPORT_HOME = "https://business.facebook.com/business-support-home/"
SENDERS = re.compile(r"facebookmail\.com|business\.whatsapp\.com|email\.meta\.com", re.I)   # the Zoho card's title is the sender
TEMPLATE = re.compile(r"templates?|תבנית", re.I)
# "...has been updated from UTILITY to MARKETING" (noreply@email.meta.com, "The category of X was updated");
# "from MARKETING to UTILITY" is good news (an appeal won), not a card.
CHANGE = re.compile(r"\bto\s+(marketing|שיווק)", re.I)
# "Message Template daily_joke", or any template-style name (lower case with an underscore) after "template".
NAME = re.compile(r"category of (?:template )?([a-z0-9_]{3,})"
                  r"|[Mm]essage [Tt]emplate\s+[\"'“]?([a-z0-9_]{3,}(?:\.\.\.|…)?)"
                  r"|[Tt]emplates?\s+[\"'“]?([a-z0-9]+_[a-z0-9_]+(?:\.\.\.|…)?)")
# "Your request for a template category update for X has been rejected ... we have not updated" (Aug-Sep 2026)
OUTCOME = re.compile(r"request for a template category update|have not updated|has been rejected", re.I)
# Names that sound promotional: Meta may well be right about these, so the card says so.
PROMO = re.compile(r"launch|promo|sale|offer|sponsor|upgrade|discount", re.I)

REASON = ("This template is not promotional. It is sent only to subscribers who asked for it (they opted in to "
          "a daily joke on WhatsApp) and it is specific to their own subscription or account, so it fits the "
          "Utility category: requested by the user and specific to them. Please restore the Utility category.")


def category_change(event: dict) -> bool:
    """Meta's email saying a template's category was (or will be) changed."""
    if event.get("package") != ZOHO:
        return False
    text = f"{event.get('title', '')}\n{event.get('body', '')}"
    if OUTCOME.search(text):      # Meta's answer to a review request: news, not a new change to appeal
        return False
    return bool(SENDERS.search(text) and TEMPLATE.search(text) and CHANGE.search(text))


def card(event: dict, reasons: dict | None = None) -> dict:
    """The card's parts: {"id", "title", "text", "reason"}."""
    text = f"{event.get('title', '')}\n{event.get('body', '')}"
    m = NAME.search(text)
    name = next((g for g in m.groups() if g), "") if m else ""
    what = f"“{name}”" if name else "a template"
    title = f"⚖️ Meta put {what} in Marketing"
    lines = ["Appeal within 60 days: tap ⚖ Appeal, tick it under Category updates, Request Review, paste.",
             "The reason is copied, ready to paste. Nothing is sent by itself."]
    if name and PROMO.search(name):
        lines.insert(0, "⚠ Its name sounds promotional: Meta may be right about this one.")
    reason = (reasons or {}).get(name.rstrip(".…"), REASON)
    nid = "appeal-" + hashlib.sha1((name or text).encode()).hexdigest()[:10]
    return {"id": nid, "title": title, "text": "\n".join(lines), "reason": reason, "name": name}
