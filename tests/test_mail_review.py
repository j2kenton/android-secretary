"""Targeted Gmail review tests, with connector and phone calls captured."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from automations import claude, mail_review, newsletters


ID = "abcdef1234567890"
OTHER = "abcdef1234567891"
ROUTES = {"school": {"query": "from:school@example.com", "senders": ["school@example.com"],
                     "description": "School updates"}}


def answer(tier="card", subject="Change of room", *, safe=True, attachment=False, read=True):
    doc = {"id": ID, "thread_id": OTHER, "label_ids": ["UNREAD"],
           "payload": {"mime_type": "text/plain", "headers": [{"name": "From", "value": "School <school@example.com>"},
                                                               {"name": "Subject", "value": subject}],
                       "body": {"content": "A class meets in room B."}}}
    search = {"emails": [{"id": ID, "has_attachment": attachment}]}
    results = [search, doc] if read else [search]
    decision = {"id": ID, "route": "school", "title": "Class update", "line": "A class meets in room B.",
                "safe_read": safe, "tier": tier}
    return claude.Answer(json.dumps(decision), [], "\n".join(json.dumps({"structured_content": x}) for x in results))


class GmailReviewTests(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.enterContext(patch.object(mail_review, "STATE", root / "review.json"))
        self.enterContext(patch.object(mail_review.quiet, "active", return_value=False))

    def test_the_same_email_twice_is_shown_once(self):
        def row(mid, thread, title, received, **kw):
            return {"id": mid, "thread": thread, "route": "interviews", "tier": "summary", "title": title,
                    "sender": "interviewing.io", "received": received, "safe": True, **kw}
        items = {r["id"]: r for r in (
            row("a2", "t1", "AI-assisted mock interviews", 100, delivered=True, marked=True),   # shown already
            row("a1", "t1", "AI-assisted mock interviews", 100),            # the copy to a second address
            row("b1", "t2", "AI-assisted  Mock interviews", 400),           # same sender and title, minutes later
            row("c1", "t3", "AI-assisted mock interviews", 100 + 86400),    # the next day: news again
            row("d1", "t4", "Coaching at 9", 100, safe=False),
            row("d2", "t4", "Coaching at 9", 100))}
        mail_review._copies(items)
        self.assertEqual({k for k, r in items.items() if r.get("duplicate")}, {"a1", "b1", "d2"})
        self.assertTrue(items["a1"]["delivered"] and items["a1"]["safe"])      # read along with the first
        self.assertFalse(items["d2"]["safe"])                                  # the first stays unread: so does the copy

    def test_a_later_correction_in_a_thread_is_shown_and_the_earlier_notice_is_not(self):
        def row(mid, title, received, **kw):
            return {"id": mid, "thread": "t1", "route": "interviews", "tier": "card", "title": title,
                    "sender": "interviewing.io", "received": received, "safe": False, **kw}
        items = {r["id"]: r for r in (row("e1", "Coaching moved to 7:00 pm", 100),
                                      row("e2", "Coaching moved to 6:00 pm", 100 + 420))}
        mail_review._copies(items)
        self.assertTrue(items["e1"].get("duplicate"))                          # superseded, never shown
        self.assertFalse(items["e2"].get("duplicate"))
        items = {r["id"]: r for r in (row("f1", "Coaching moved to 7:00 pm", 100, delivered=True),
                                      row("f2", "Coaching moved to 6:00 pm", 100 + 420))}
        mail_review._copies(items)
        self.assertFalse(items["f2"].get("duplicate"))                         # already shown: the update still is

    def test_search_without_a_full_read_is_insufficient(self):
        self.assertEqual(list(mail_review._match_mail(answer(read=False), ROUTES, set())), [])

    def test_sensitive_notice_or_attachment_stays_unread(self):
        for result in (answer(subject="Action required: permission slip"), answer(attachment=True)):
            [row] = mail_review._match_mail(result, ROUTES, set())
            self.assertFalse(row["safe"])

    def test_mark_read_depends_on_successful_card_delivery(self):
        post = Mock(side_effect=[OSError("notify failed"), None])
        with patch.object(claude, "ask", side_effect=[answer(), claude.Answer("NONE", [], "")]), \
             patch.object(newsletters, "_modify_messages") as modify:
            with self.assertRaises(OSError):
                mail_review.scan({"routes": ROUTES}, post, set(), Mock())
            modify.assert_not_called()
            counts = mail_review.scan({"routes": ROUTES}, post, set(), Mock())
            self.assertEqual(counts["read"], 1)
            modify.assert_called_once_with([ID], remove=["UNREAD"])

    def test_a_card_marks_its_email_read_unless_it_is_high_priority(self):
        """Owner, 2026-12-15: once the secretary's card is up, the email is marked read (Gmail's own
        notification goes with it), but not a high-priority one; read_after_card = false turns it off."""
        cases = ((answer(safe=False), {}, 1),                                         # not safe on its own: read anyway
                 (answer(safe=False, subject="Action required: permission slip"), {}, 0),
                 (answer(safe=False, attachment=True), {}, 1),
                 (answer(safe=False), {"read_after_card": False}, 0))
        for result, extra, read in cases:
            mail_review.STATE.unlink(missing_ok=True)
            with patch.object(claude, "ask", return_value=result), \
                 patch.object(newsletters, "_modify_messages"):
                counts = mail_review.scan({"routes": ROUTES, **extra}, Mock(), set(), Mock())
            self.assertEqual((counts["cards"], counts["read"]), (1, read), extra)
        urgent = json.loads(answer(safe=False).text)
        urgent["urgent"] = True
        [row] = mail_review._match_mail(claude.Answer(json.dumps(urgent), [], answer().tool_output), ROUTES, set())
        self.assertTrue(row["high"])

    def test_a_job_alert_is_read_once_its_card_is_up(self):
        jobs = {"jobs": {"query": "from:alerts@example.com", "senders": ["alerts@example.com"],
                         "description": "Job alerts"}}

        def alert(bulk):
            headers = [{"name": "From", "value": "Jobs <alerts@example.com>"},
                       {"name": "Subject", "value": "Senior Frontend Engineer at Example"}]
            if bulk:
                headers.append({"name": "List-Unsubscribe", "value": "<https://example.com/u>"})
            doc = {"id": ID, "thread_id": OTHER, "label_ids": ["UNREAD"],
                   "payload": {"mime_type": "text/plain", "headers": headers,
                               "body": {"content": "Senior Frontend Engineer, React and TypeScript."}}}
            decision = {"id": ID, "route": "jobs", "title": "Frontend at Example", "tier": "card", "safe_read": False,
                        "line": "A strong match.", "jobs": [{"company": "Example", "role": "Senior Frontend Engineer",
                                                              "tier": "focus"}]}
            return claude.Answer(json.dumps(decision), [], "\n".join(json.dumps({"structured_content": x}) for x in
                                                                     ({"emails": [{"id": ID}]}, doc)))

        for bulk, read in ((True, 1), (False, 0)):
            mail_review.STATE.unlink(missing_ok=True)
            with patch.object(claude, "ask", return_value=alert(bulk)), \
                 patch.object(newsletters, "_modify_messages") as modify, \
                 patch.object(mail_review, "_jobs_already_shown", return_value=False):
                counts = mail_review.scan({"routes": jobs}, Mock(), set(), Mock())
            self.assertEqual((counts["cards"], counts["read"]), (1, read))        # a personal email stays unread

    def test_summary_is_acknowledged_after_render(self):
        post = Mock()
        with patch.object(claude, "ask", return_value=answer("summary")), \
             patch.object(newsletters, "_modify_messages") as modify, \
             patch.object(mail_review.summaries, "post", return_value=[(ID, "A class meets in room B.")]), \
             patch.object(mail_review.summaries, "seen", return_value=set()):
            mail_review.scan({"routes": ROUTES}, post, set(), Mock())
            modify.assert_not_called()
            post.assert_not_called()
            self.assertEqual(mail_review.post_summaries(), 1)
            modify.assert_called_once_with([ID], remove=["UNREAD"])


class PerksRouteTests(unittest.TestCase):
    """A notice-only route from any sender (owner, 2026-12-13): it only feeds the ✨ suggestions."""
    ROUTES = {"school": {"query": "x", "any_sender": True, "notice_only": True, "subject": "expir|gift card",
                         "description": "Perks"}}

    def test_any_sender_by_subject_only_and_never_a_card_or_read(self):
        for tier in ("card", "summary", "skip"):
            [row] = mail_review._match_mail(answer(tier, "Your gift card expires soon"), self.ROUTES, set())
            self.assertEqual(row["tier"], "skip")
            self.assertFalse(row["safe"])
        for tier in ("keep", "label"):
            [row] = mail_review._match_mail(answer(tier, "Your gift card expires soon"), self.ROUTES, set())
            self.assertEqual(row["tier"], "keep")
        self.assertEqual(list(mail_review._match_mail(answer("card", "Change of room"), self.ROUTES, set())), [])
        no_subject = {"school": {**self.ROUTES["school"], "subject": ""}}
        self.assertEqual(list(mail_review._match_mail(answer("card", "Your gift card expires"), no_subject, set())), [])


class JobLineTest(unittest.TestCase):
    def test_an_indeed_alert_names_the_company_from_the_email_when_the_model_left_it_out(self):
        """Owner, 2026-12-16: "still no company name"."""
        routes = {"jobs": {"query": "from:alert@indeed.example", "senders": ["alert@indeed.example"],
                           "description": "Job alerts"}}
        page = ("<html><body><table><tr><td><a href='https://indeed.example/rc/clk?jk=1'>"
                "<b>Staff Full Stack Engineer</b></a></td></tr><tr><td>Easily apply</td></tr>"
                "<tr><td>Example Co</td></tr><tr><td>Tel Aviv&ndash;Yafo</td></tr></table></body></html>")

        def alert(jobs):
            doc = {"id": ID, "thread_id": OTHER, "label_ids": ["UNREAD"],
                   "payload": {"mime_type": "text/html", "body": {"content": page},
                               "headers": [{"name": "From", "value": "Indeed <alert@indeed.example>"},
                                           {"name": "Subject", "value": "Staff Full Stack Engineer and 2 more jobs"},
                                           {"name": "List-Unsubscribe", "value": "<https://indeed.example/u>"}]}}
            decision = {"id": ID, "route": "jobs", "title": "Indeed job alert", "tier": "summary", "safe_read": True,
                        "line": "Indeed suggests a Staff Full Stack Engineer role in Tel Aviv–Yafo. The email gives "
                                "no stack or responsibilities, so the fit needs checking.", **jobs}
            return claude.Answer(json.dumps(decision), [], "\n".join(json.dumps({"structured_content": x}) for x in
                                                                     ({"emails": [{"id": ID}]}, doc)))

        for jobs in ({}, {"jobs": [{"company": "", "role": "Staff Full Stack Engineer", "tier": "maybe"}]}):
            [row] = mail_review._match_mail(alert(jobs), routes, set())
            self.assertTrue(row["line"].startswith("Example Co: Staff Full Stack Engineer. Indeed suggests"), row["line"])
        self.assertEqual(row["jobs"], [{"company": "Example Co", "role": "Staff Full Stack Engineer", "tier": "maybe"}])
        self.assertEqual(mail_review.board_company("", "Staff Engineer", "Staff Engineer @ Example Co"), "Example Co")
        self.assertEqual(mail_review.board_company("Staff Engineer\nExample Co · Tel Aviv (Hybrid)", "Staff Engineer"),
                         "Example Co")
        self.assertEqual(mail_review.board_company("Staff Engineer", "Staff Engineer"), "")     # none given: none made up

    def test_a_job_line_names_the_company_even_when_the_takeaway_names_only_the_board(self):
        jobs = [{"company": "Acme", "role": "Staff Full Stack Engineer", "tier": "maybe"}]
        self.assertEqual(mail_review.job_line("Indeed suggests a Staff Full Stack Engineer role in Tel Aviv.", jobs),
                         "Acme: Staff Full Stack Engineer. Indeed suggests a Staff Full Stack Engineer role in Tel Aviv.")
        self.assertEqual(mail_review.job_line("Acme is hiring a staff engineer.", jobs), "Acme is hiring a staff engineer.")
