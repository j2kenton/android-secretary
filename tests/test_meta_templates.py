import unittest
from unittest import mock

from automations import actions, meta_templates as mt


def zoho(title, body):
    return {"id": "z1", "package": "com.zoho.mail", "title": title, "body": body}


MOVED = zoho("noreply@email.meta.com",          # as Meta sent it on 2026-12-10
             "The category of daily_joke was updated\nThe category of template daily_joke under the WhatsApp "
             "Business account My Daily Dad Joke has been updated from UTILITY to MARKETING . If you believe that")
WON = zoho("noreply@email.meta.com",
           "The category of pause_notice was updated\nThe category of template pause_notice under the WhatsApp "
           "Business account My Daily Dad Joke has been updated from MARKETING to UTILITY . If you believe that")
APPROVED = zoho("notification@facebookmail.com",
                "Your WhatsApp message template state has been changed\nThe English (US) version of your WhatsApp "
                "Message Template extra_jokes_tip has been approved.  See template")


class Matching(unittest.TestCase):
    def test_meta_moving_a_template_to_marketing(self):
        self.assertTrue(mt.category_change(MOVED))

    def test_plain_approvals_and_others_are_not(self):
        self.assertFalse(mt.category_change(APPROVED))
        self.assertFalse(mt.category_change(WON))           # back to Utility: good news, no card
        self.assertFalse(mt.category_change({**MOVED, "package": "com.whatsapp"}))
        self.assertFalse(mt.category_change(zoho("deals@shop.com", "Our marketing template sale")))
        rejected = zoho("notification@facebookmail.com",
                        "Your request for a template category update for pause_notice has been rejected\nYour WhatsApp "
                        "message template pause_notice does not meet our guidelines of the MARKETING category that you "
                        "requested. Thus, we have not updated message template's category.")
        self.assertFalse(mt.category_change(rejected))      # an answer to a review, left to the secretary

    def test_card_names_it_and_warns_on_promotional_names(self):
        c = mt.card(MOVED)
        self.assertEqual(c["title"], "⚖️ Meta put “daily_joke” in Marketing")
        self.assertNotIn("promotional", c["text"])
        self.assertIn("Utility", c["reason"])
        promo = mt.card(zoho(MOVED["title"], MOVED["body"].replace("daily_joke", "premium_launch")))
        self.assertIn("may be right", promo["text"])
        own = mt.card(MOVED, {"daily_joke": "The joke they subscribed to."})
        self.assertEqual(own["reason"], "The joke they subscribed to.")


class Collect(unittest.TestCase):
    def test_gets_the_appeal_card_not_triage(self):
        with mock.patch.object(actions.android, "notify") as notify, \
             mock.patch.object(actions.secretary, "collect") as triage:
            actions.secretary_collect(MOVED)
        triage.assert_not_called()
        title, _text = notify.call_args.args[:2]
        buttons = notify.call_args.kwargs["buttons"]
        self.assertIn("daily_joke", title)
        self.assertEqual([b[0] for b in buttons], ["✋ Not this one", "⚖ Appeal"])     # yes on the right
        self.assertIn("termux-clipboard-set", buttons[1][1])
        self.assertIn(mt.SUPPORT_HOME, buttons[1][1])
        self.assertNotIn("send", buttons[1][1].lower().replace("termux-toast", ""))

    def test_opens_the_business_page_in_the_browser(self):
        where = {"url": "https://business.facebook.com/business-support-home/1/2/?templates_tab=category_updates",
                 "browser": "com.microsoft.emmx"}
        with mock.patch.object(actions.android, "notify") as notify:
            actions.secretary_collect(MOVED, secretary_cfg={"template_appeal": where})
        appeal = notify.call_args.kwargs["buttons"][1][1]
        self.assertIn("templates_tab=category_updates", appeal)
        self.assertIn("-p com.microsoft.emmx", appeal)

    def test_approval_email_still_goes_to_triage(self):
        with mock.patch.object(actions.android, "notify"), \
             mock.patch.object(actions.secretary, "collect", return_value=False) as triage:
            actions.secretary_collect(APPROVED)
        triage.assert_called_once()


if __name__ == "__main__":
    unittest.main()
