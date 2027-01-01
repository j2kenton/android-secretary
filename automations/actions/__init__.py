"""Actions a rule can run. Each takes the triggering event plus the action's
own options from rules.toml.

To add an action: write a function `(event, **opts)` in the file for its kind
(below), import it here and register it in ACTIONS. Text options may use
{placeholders} from the event, e.g. "{contact}: {body}". Actions also receive
`_state`, a dict of their own that persists across restarts (e.g. to remember
what was already offered); ignore it via **_.

The files: cards.py (pieces every card is built from), basic.py (simple
actions), chat_cards.py (chat cards and clearing), group_cards.py (group and
school chats), plans.py (calendar copies, proposals, the brief, sessions),
triage.py (the secretary) and mail_cards.py (mail and the digests). They use
each other through the file, cards._own_card(...), so a patch on
cards._own_card reaches every caller: patch a name in the file it lives in.
This package hands out every name too, so actions.X still works.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shlex
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

# Kept so actions.android, actions.grp and the rest still name these modules.
from .. import owner
from .. import paths
from ..paths import VAR, write_atomic
from .. import android
from .. import assistant
from .. import claude
from .. import jobmail
from .. import digest as dg
from .. import ensemble
from .. import groups as grp
from .. import school as sch
from .. import secretary
from .. import memory
from .. import forward
from .. import weather as wx
from .. import quiet
from .. import sessions as sess
from .. import edits
from .. import shabbat
from .. import summaries
from .. import newsletters as newsl
from .. import mail_review
from .. import proposals
from .. import calls
from .. import freetime
from .. import waiting
from .. import script
import subprocess
from .. import reminders
from .. import extract as ext
from .. import urgent as urg
from .. import calendars as cal
from .. import parcels
from .. import ideas
from .. import calendar_copy as calcopy
from .. import email_list as elist
from .. import meta_templates
from .. import backup

from . import cards, basic, chat_cards, group_cards, plans, triage, mail_cards
from .cards import (  # noqa: F401
    _fmt,
    _enrich,
    _pick,
    DIGESTS,
    OPEN_CHAT,
    NO,
    YES,
    _sides,
    _own_card,
    WORKING,
    _in_progress,
    _stopped,
    KEEPS,
    _OPENS,
    _opens,
    _short,
    _CONTACTS,
    _number,
    _forward_target,
    _class_label,
    _forward_button,
    APPROVAL,
    _approval_button,
    _without_times,
    _card_with_reminders,
    SNOOZE,
    FAILED,
    GMAIL,
    ZOHO,
    EMPTY_POST,
    calendar_add_cmd,
    _calendar_button,
    _message_deadline,
    _said,
    _times,
    SMS_APPS,
    TELEGRAM,
)
from .basic import (  # noqa: F401
    open_app,
    notify,
    reply_card,
    alert_card,
    calendar_card,
    WEATHER_APP,
    _weather_card,
    weather_watch,
    vibrate,
    toast,
    log_event,
    arrival_log,
)
from .chat_cards import (  # noqa: F401
    _source_opener,
    gmail_search_url,
    _reply_number,
    CHAT_APPS,
    CALL_APPS,
    MISSED_CALL,
    _person,
    _from_contact,
    _chat_name,
    _chat_nid,
    _said_in_chat,
    chat_card,
    _contacts,
    _open_chat_button,
    _chat_jid,
    whatsapp_reply_card,
    offer_times_cmd,
    offer_times,
    _label,
    _learn_jid,
    _clear,
    is_chat_notification,
    _clear_orphan_summary,
    _sms_match,
    spam_dedupe,
    clear_noise,
    RETRY_FILE,
    retry_later,
    retry_clears,
    clear_noise_sweep,
)
from .group_cards import (  # noqa: F401
    _school_card,
    _collect_and_clear,
    _school_groups,
    school_collect,
    school_app_collect,
    _school_source,
    _school_summary_card,
    _note_line,
    school_digest,
    group_collect,
    _left_unread,
    PINNED,
    _clear_pin,
    _muted_card,
    sweep_handled,
    _distinct,
    _group_reply_button,
    _questions_card,
    _open_group_button,
    _texted_offers,
    group_digest,
    track,
    _tracked_card,
    _check_tracked,
    _tracked_looked,
    _tracked_source,
    unfinished,
    _family_group_summary,
    _groups_summary,
    _group_opener,
    news_roundup,
)
from .plans import (  # noqa: F401
    calendar_copy,
    _calendar_at,
    _calrow,
    _calcopy_ask,
    _google_calendars,
    proposals_notice,
    waiting_check,
    updates_check,
    calls_overnight,
    _span,
    _proposal_opener,
    _later,
    PAY_APPS,
    _pay_button,
    proposal_card,
    proposal_start,
    _expire_proposals,
    _sessions_checked,
    morning_brief,
    _proposal_details,
    day_card,
    _day_tap,
    _day_post,
    day_show,
    day_plan,
    evening_summary,
    tomorrow_tap,
    _tomorrow_checked,
    week_ahead,
    settle,
    calendar_add,
    proposal_do,
    proposal_undo,
    HOW,
    _example,
    idea_build,
    idea_on,
    weekly_ideas,
    ensemble_card,
    _duration,
    _session_ids,
    _sessions_soon,
    _session_card,
    _session_news,
    session_watch,
    travel_watch,
    travel_card,
    reply_habits,
    ai_usage,
    style_reminder,
)
from .triage import (  # noqa: F401
    GREETING,
    _greeting_only,
    secretary_collect,
    template_appeal_card,
    urgent_watch,
    _contact_book,
    RULES_FILE,
    GLANCE_STAYS,
    ONE_TIME_CODE,
    COUNT_HEADER,
    _glanced,
    UNSEEN_DAYS,
    CARD_MAX,
    _on_summary,
    CALENDAR_APPS,
    _event_matter,
    secretary_triage,
    _texts_read,
    _has_code,
    _same_text,
    _forward_to,
    _apps_to_open,
    JOB_DAYS,
    _jobs,
    _one_job_email,
    _jobs_card,
    LINKEDIN,
    job_opener,
    job_opener_is_linkedin,
    _mark_jobs_read,
    KEEP_UNREAD,
    _seen_on_card,
    _mark_read,
    _email_lists,
    _mark_list_read,
    _email_extra,
    _cap_to_summary,
    _line_apps,
    _judged_posts,
    _post_card,
    POSTS_A_PAGE,
    _summary_items,
    CUR,
    AMOUNT,
    PAYMENT,
    big_amount,
    _big_transactions,
    _check_calendars,
    BOOKED_WAIT,
    BOOKED_RECHECK,
    BOOKED_KEEP,
    BOOKED_CARD,
    _same_event,
    _hold_booked,
    _booked_check,
    secretary_card,
    _matter_nid,
    matter_card,
)
from .mail_cards import (  # noqa: F401
    reminders_due,
    _written,
    _bring_back,
    _thread_url,
    _notif_opener,
    _email_card,
    ai_newsletter_priority,
    ai_news_scan,
    gmail_review,
    gmail_review_summary,
    notification_digest,
    _carded_keys,
    after_quiet,
    _tomorrow_page,
    parcel_watch,
)

log = logging.getLogger("automations")


ACTIONS = {
    "backup": lambda event, **kw: backup.run(event, **kw),
    "open_app": open_app,
    "notify": notify,
    "style_reminder": style_reminder,
    "ai_usage": ai_usage,
    "session_watch": session_watch,
    "travel_watch": travel_watch,
    "reply_habits": reply_habits,
    "reply_card": reply_card,
    "calendar_card": calendar_card,
    "alert_card": alert_card,
    "notification_digest": notification_digest,
    "ai_newsletter_priority": ai_newsletter_priority,
    "ai_news_scan": ai_news_scan,
    "gmail_review": gmail_review,
    "gmail_review_summary": gmail_review_summary,
    "school_collect": school_collect,
    "school_digest": school_digest,
    "school_app_collect": school_app_collect,
    "spam_dedupe": spam_dedupe,
    "weather_watch": weather_watch,
    "clear_noise_sweep": clear_noise_sweep,
    "sweep_handled": sweep_handled,
    "retry_clears": retry_clears,
    "group_collect": group_collect,
    "ensemble_card": ensemble_card,
    "clear_noise": clear_noise,
    "group_digest": group_digest,
    "secretary_collect": secretary_collect,
    "urgent_watch": urgent_watch,
    "parcel_watch": parcel_watch,
    "weekly_ideas": weekly_ideas,
    "calendar_copy": calendar_copy,
    "proposals_notice": proposals_notice,
    "week_ahead": week_ahead,
    "evening_summary": evening_summary,
    "calls_overnight": calls_overnight,
    "waiting_check": waiting_check,
    "updates_check": updates_check,
    "after_quiet": after_quiet,
    "after_shabbat": after_quiet,          # its old name
    "secretary_triage": secretary_triage,
    "reminders_due": reminders_due,
    "news_roundup": news_roundup,
    "vibrate": vibrate,
    "toast": toast,
    "log": log_event,
    "arrival_log": arrival_log,
}
