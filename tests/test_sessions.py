"""Booked sessions and last-minute changes (owner, 2026-12-14): a session that moves or goes is told at once,
a message that changes one is raised, and its email is read once just before it starts."""

import unittest
from datetime import datetime, timedelta
from unittest import mock

from automations import actions, claude, sessions

NOW = datetime(2026, 12, 14, 17, 0)


def ev(key, title, begin, cancelled=False, minutes=60):
    return {"key": key, "event_id": int(key.split("@")[0]), "title": title, "begin": begin,
            "end": begin + timedelta(minutes=minutes), "cancelled": cancelled}


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(sessions, "_ours", return_value=False))

    def test_first_look_tells_nothing_then_a_move_and_a_cancellation(self):
        state = {}
        a, b = ev("1", "Coaching with Coach", NOW + timedelta(hours=1)), ev("2", "Practice Interview", NOW + timedelta(hours=3))
        self.assertEqual(sessions.watch(state, {6}, NOW, [a, b]), [])
        moved = {**a, "begin": NOW + timedelta(hours=1, minutes=30)}
        changes = sessions.watch(state, {6}, NOW, [moved, {**b, "cancelled": True}])
        self.assertEqual({(c["title"], c["now"]) for c in changes},
                         {("Coaching with Coach", NOW + timedelta(hours=1, minutes=30)), ("Practice Interview", None)})
        self.assertEqual(sessions.watch(state, {6}, NOW, [moved]), [])     # told once

    def test_one_of_a_series_moved_is_found_by_its_name(self):
        state = {}
        old = ev("5@100", "Coach session", NOW + timedelta(hours=2))
        later = ev("5@200", "Coach session", NOW + timedelta(days=3))     # the next one, already known
        sessions.watch(state, {6}, NOW, [old, later])
        state["events"][later["key"]] = {"title": later["title"], "begin": later["begin"].isoformat()}
        exception = ev("9", "Coach session", NOW + timedelta(hours=2, minutes=30))
        [c] = sessions.watch(state, {6}, NOW, [exception, later])
        self.assertEqual(c["now"], exception["begin"])

    def test_started_events_and_a_calendar_resync_tell_nothing(self):
        state = {}
        rows = [ev(str(i), f"Event {i}", NOW + timedelta(hours=i)) for i in range(1, 5)]
        sessions.watch(state, {6}, NOW, rows)
        self.assertEqual(sessions.watch(state, {6}, NOW, []), [])          # 4 gone at once: a resync
        self.assertEqual(len(state["events"]), 4)                           # the last look is kept
        self.assertEqual(sessions.watch(state, {6}, NOW + timedelta(hours=1, minutes=5), rows[1:]), [])  # E1 began

    def test_a_change_made_through_a_suggestion_is_not_news(self):
        state = {}
        a = ev("1", "Coaching", NOW + timedelta(hours=1))
        sessions.watch(state, {6}, NOW, [a])
        with mock.patch.object(sessions, "_ours", return_value=True):
            self.assertEqual(sessions.watch(state, {6}, NOW, [{**a, "begin": a["begin"] + timedelta(hours=1)}]), [])


class MailCheckTests(unittest.TestCase):
    S = {**ev("1", "Owner / Coach Interview coaching session", NOW + timedelta(minutes=5)),
         "people": ["coach@example.com"], "words": ["coach", "coaching", "interview"], "ref": "S1"}

    def test_the_query_and_the_answer(self):
        seen = {}
        def ask(p):
            seen["p"] = p
            return claude.Answer('{"change": true, "what": "moved to 18:30", "new_start": "2026-12-14T18:30", '
                                 '"thread": "abcdef1234567890"}', [], "")
        found = sessions.mail_check(self.S, NOW, ask=ask)
        self.assertEqual(found, {"what": "moved to 18:30", "new_start": "2026-12-14T18:30", "thread": "abcdef1234567890"})
        self.assertIn('{from:coach@example.com "coach" "coaching" "interview"}', seen["p"])
        self.assertIn("forward", seen["p"])
        self.assertIsNone(sessions.mail_check(self.S, NOW, ask=lambda p: claude.Answer('{"change": false}', [], "")))

    def test_the_prompt_lists_sessions_soon_only_when_there_are_some(self):
        self.assertEqual(sessions.soon_text([]), "")
        text = sessions.soon_text([self.S])
        self.assertIn("S1 | 17:05–18:05 | Owner / Coach", text)
        self.assertIn("guests: coach@example.com", text)
        self.assertIn("Discord", text)


class ActionTests(unittest.TestCase):
    S = MailCheckTests.S

    def test_five_minutes_before_its_email_is_read_once(self):
        state = {}
        with mock.patch.object(actions.quiet, "active", return_value=False), \
             mock.patch.object(actions.sess, "watch", return_value=[]), \
             mock.patch.object(actions.plans, "_sessions_soon", return_value=[self.S]), \
             mock.patch.object(actions.sess, "mail_check", return_value={"what": "cancelled", "new_start": "",
                                                                          "thread": ""}) as check, \
             mock.patch.object(actions.plans, "datetime", wraps=datetime) as dt, \
             mock.patch.object(actions.cards, "_own_card") as card:
            dt.now.return_value = NOW
            actions.session_watch(None, {"Personal": 6}, {"calendars": ["Personal"]}, _state=state)
            actions.session_watch(None, {"Personal": 6}, {"calendars": ["Personal"]}, _state=state)
        self.assertEqual(check.call_count, 1)
        self.assertEqual(card.call_args.kwargs["priority"], "high")
        self.assertIn("cancelled", card.call_args.args[1])

    def test_a_message_about_a_session(self):
        chat = {"package": "com.discord", "session": "S1", "session_change": "moved to 18:30", "kind": "reply"}
        mail = {"package": actions.GMAIL, "session": "S1", "kind": "later"}
        other = {"package": actions.GMAIL, "kind": "later"}
        with mock.patch.object(actions.sess, "mail_check",
                               return_value={"what": "moved to 18:30", "new_start": "", "thread": "abcdef1234567890"}), \
             mock.patch.object(actions.cards, "_own_card") as card:
            actions._session_news([chat, mail, other], [self.S])
        self.assertEqual((chat["kind"], mail["kind"], other["kind"]), ("act_now", "act_now", "later"))
        self.assertEqual(card.call_count, 1)                                # the email's: the chat has its own card
        self.assertIn("📧 Open email", [b[0] for b in card.call_args.args[3]])


if __name__ == "__main__":
    unittest.main()
