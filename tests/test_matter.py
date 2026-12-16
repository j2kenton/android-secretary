"""A significant matter gets one card of its own, however many notifications
come about it, never lines on the summary; "🔗 Open" opens the thing itself."""

import unittest
from unittest import mock

from automations import actions, secretary

URL = "https://console.example.com/support/case/123"


def rec(summary, text, kind="act_now", matter="Support case 123", at="2026-11-25 12:49", **kw):
    return {"at": at, "app": "Zoho Mail", "package": "com.zoho.mail", "title": "no-reply@example.com",
            "text": text, "key": summary, "summary": summary, "kind": kind, "suggestion": "", "rule_idea": "",
            "reply": "", "event": None, "matter": matter, **kw}


class MatterTests(unittest.TestCase):
    def test_parse_keeps_matter_and_url(self):
        out = secretary.parse('{"i": 0, "kind": "act_now", "summary": "s", "matter": "Case 1", "url": "%s"}' % URL, 1)
        self.assertEqual((out[0]["matter"], out[0]["url"]), ("Case 1", URL))

    def triage(self, recs, state, live=()):
        with mock.patch.object(actions.secretary, "triage", return_value=recs), \
             mock.patch.object(actions.android, "notifications", return_value=[{"packageName": "com.termux.api",
                                                                               "tag": t} for t in live]), \
             mock.patch.object(actions.android, "dismiss"), \
             mock.patch.object(actions.summaries, "post") as post, \
             mock.patch.object(actions.cards, "_card_with_reminders") as card, \
             mock.patch.object(actions.triage, "secretary_card") as one:
            actions.secretary_triage({}, _state=state)
        return card, one, post

    def test_two_notifications_one_card_not_the_summary(self):
        state = {}
        recs = [rec("Case 123 opened", "opened"), rec("New reply on case 123", f"see {URL}", url=URL)]
        card, one, post = self.triage(recs, state)
        one.assert_not_called()
        post.assert_not_called()
        nid, title, text, buttons = card.call_args.args[:4]
        self.assertEqual(title, "❗ Support case 123 (2)")
        self.assertIn("12:49 Case 123 opened", text)
        self.assertEqual(buttons[0][0], "🔗 Open")
        self.assertIn(URL, buttons[0][1])

        card, _one, _post = self.triage([rec("Case 123 solved", "solved", at="2026-11-25 15:00")], state, live=[nid])
        self.assertEqual(card.call_args.args[0], nid)                     # the same card, now with three
        self.assertEqual(card.call_args.args[1], "❗ Support case 123 (3)")

    def test_a_swiped_card_starts_afresh(self):
        state = {}
        card, _o, _p = self.triage([rec("Case 123 opened", "opened")], state)
        self.assertEqual(card.call_args.args[1], "❗ Case 123 opened")
        card, _o, _p = self.triage([rec("Case 123 solved", "solved")], state, live=())
        self.assertEqual(card.call_args.args[1], "❗ Case 123 solved")

    def test_a_calendar_apps_reminders_for_one_event_are_one_card_whatever_they_are_named(self):
        """Owner, 2026-12-16: the 07:05 and 07:30 reminders for an 08:00 session made two cards."""
        state = {}
        cal = dict(app="Calendar", package="com.google.android.calendar", title="\u200e\u202aTyler : Coaching\u202c\u200e")
        card, _o, _p = self.triage([rec("Coaching at 08:00", "08:00", matter="Coaching with Tyler", **cal)], state)
        nid = card.call_args.args[0]
        card, _o, _p = self.triage([rec("Coaching at 08:00", "08:00", matter="Tyler coaching session",
                                        at="2026-11-25 13:15", **cal)], state, live=[nid])
        self.assertEqual(card.call_args.args[0], nid)
        self.assertEqual(card.call_args.args[1], "❗ 📅 Tyler : Coaching (2)")
        self.assertTrue(card.call_args.kwargs["starts"])                  # a ⏰ just before it starts, too

    def test_a_link_not_in_the_notification_is_dropped(self):
        q = [{"app": "Zoho Mail", "package": "com.zoho.mail", "title": "x", "text": "no link here", "key": "k"}]
        ans = '{"i": 0, "kind": "act_now", "summary": "s", "url": "https://made.up/thing"}'
        with mock.patch.object(secretary, "_read", return_value=q), \
             mock.patch.object(secretary, "_contacts", return_value=set()), \
             mock.patch.object(secretary.claude, "ask", return_value=secretary.claude.Answer(ans, [], "")), \
             mock.patch.object(secretary, "QUEUE"), mock.patch.object(secretary, "TRIAGED"), \
             mock.patch.object(secretary, "write_atomic"), \
             mock.patch("builtins.open", mock.mock_open()):
            [r] = secretary.triage([])
        self.assertNotIn("url", r)


if __name__ == "__main__":
    unittest.main()


class UnseenLinesStayTests(unittest.TestCase):
    """Owner, 2026-12-16: 🗂 lines not yet seen aged out after 12 hours (32 in a week)."""

    def test_an_unseen_line_stays_three_days_a_seen_one_goes_after_the_hold(self):
        import time
        from automations import secretary as sec
        now = time.time()
        line = lambda s, hours: {**rec(s, s, kind="later", matter=None, app="Blind", package="com.blind",  # noqa: E731
                                       title="Blind"), "ts": now - hours * 3600}
        unseen, seen_one, too_old = line("Unseen post", 30), line("Seen post", 30), line("Old post", 80)
        state = {"card": [unseen, seen_one, too_old]}
        with mock.patch.object(actions.secretary, "triage", return_value=[rec("New post", "new", kind="later",
                                                                              matter=None, app="Blind",
                                                                              package="com.blind", title="Blind")]), \
             mock.patch.object(actions.android, "notifications", return_value=[]), \
             mock.patch.object(actions.android, "dismiss"), \
             mock.patch("automations.summaries.seen", return_value={sec.item_id(seen_one)}), \
             mock.patch.object(actions.summaries, "post") as post:
            actions.secretary_triage({}, _state=state)
        lines = [x[1] for x in post.call_args.args[2]]
        self.assertTrue(any("Unseen post" in l for l in lines))
        self.assertFalse(any("Seen post" in l or "Old post" in l for l in lines))
