"""Every update and email card forwards to whom it concerns; tapping an email card or line opens the email."""

import unittest
from unittest import mock

from automations import actions, forward, mail_review


class ForwardTests(unittest.TestCase):
    def test_household_profiles_and_routes_go_to_the_partner_the_rest_to_me(self):
        self.assertEqual(forward.for_profiles("building"), forward.PARTNER)
        self.assertEqual(forward.for_profiles("news,community"), forward.PARTNER)
        for profile in ("shul", "minyan", "microsoft", "updates", "family", "kid_care", None):
            self.assertEqual(forward.for_profiles(profile), forward.ME, profile)
        self.assertEqual(forward.for_route("school"), forward.PARTNER)
        self.assertEqual(forward.for_route("shul"), forward.ME)
        self.assertEqual(forward.for_route("ai"), forward.ME)

    def test_a_long_text_goes_whole_by_the_clipboard_into_the_chat(self):
        import tempfile
        from pathlib import Path
        text = "Round-up:\n" + "news line. " * 200
        with mock.patch.object(forward, "STASH", Path(tempfile.mkdtemp())), \
             mock.patch.object(forward, "target", return_value="+972500000000"):
            label, cmd = forward.button(forward.ME, text)
            files = list(forward.STASH.glob("*.txt"))
            self.assertEqual(files[0].read_text(encoding="utf-8"), text.strip())
        self.assertIn(f"termux-clipboard-set < {files[0]}", cmd)
        self.assertIn("wa.me/972500000000", cmd)
        self.assertNotIn("news line", cmd)                              # the text isn't in the command
        with mock.patch.object(forward, "target", return_value="+972500000000"):
            self.assertIn("text=short", forward.button(forward.ME, "short")[1])

    def test_a_group_of_one_is_found_however_many_repeated_letters(self):
        with mock.patch.object(forward.android, "jid_for", return_value=None), \
             mock.patch.object(forward.android, "whatsapp_jids", return_value={"Meeee!": "1@g.us", "Men": "2@g.us"}), \
             mock.patch.object(forward, "target", return_value="group:Meeeeee!"):
            label, cmd = forward.button(forward.ME, "note")
        self.assertEqual(label, "↪ To Me")
        self.assertIn("--es jid 1@g.us", cmd)

    def test_me_is_the_group_once_known_else_the_owners_own_number(self):
        me = ["group:Meeeeee!", "+972500000000"]
        with mock.patch.object(forward.owner, "setting", side_effect=lambda s, k, d=None: me if k == "me" else d), \
             mock.patch.object(forward.android, "jid_for", return_value=None), \
             mock.patch.object(forward.android, "whatsapp_jids", return_value={}):
            label, cmd = forward.button(forward.ME, "note")
            self.assertEqual(label, "↪ To Me")
            self.assertIn("wa.me/972500000000?text=note", cmd)
            with mock.patch.object(forward.android, "whatsapp_jids", return_value={"Meeeeee!": "1@g.us"}):
                self.assertIn("--es jid 1@g.us", forward.button(forward.ME, "note")[1])

    def test_an_email_card_opens_the_email_when_tapped_and_forwards(self):
        row = {"id": "m1", "thread": "abc123def4567890", "route": "school", "title": "Trip on Sunday",
               "line": "Bring a hat", "sender": "", "session": ""}
        with mock.patch.object(actions.mail_review, "scan", side_effect=lambda cfg, post, live, booked: post(row)), \
             mock.patch.object(actions.android, "notifications", return_value=[]), \
             mock.patch.object(actions.cards, "_approval_button", return_value=None), \
             mock.patch.object(actions.forward, "target", return_value="Dana"), \
             mock.patch.object(actions.forward, "_number", return_value="+972501234567"), \
             mock.patch.object(actions.android, "notify") as notify:
            actions.gmail_review({"test": True}, config={"routes": {"school": {}}})
        buttons = notify.call_args.kwargs["buttons"]
        self.assertEqual(buttons[0][0], "↪ To Dana")                     # no Open button: the tap opens it
        self.assertTrue(all(b[0].startswith("⏰") for b in buttons[1:]) and len(buttons) > 1)   # and it can be snoozed
        self.assertIn("wa.me/972501234567?text=Trip", buttons[0][1])
        self.assertIn("mail.google.com/mail/#all/abc123def4567890", notify.call_args.kwargs["on_tap"])

    def test_an_email_line_opens_its_email_and_goes_to_whom_it_concerns(self):
        meta = mail_review._meta({"route": "neighborhood", "thread": "abc123def4567890"})
        self.assertEqual(meta["to"], forward.PARTNER)
        self.assertIn("mail.google.com/mail/#all/abc123def4567890", meta["open"])
        self.assertEqual(mail_review._meta({"route": "learning", "thread": ""}), {"to": forward.ME})


if __name__ == "__main__":
    unittest.main()
