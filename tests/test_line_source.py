"""Summary lines say where they came from, and a long line is cut at a word."""

import unittest
from unittest import mock

from automations import actions, groups as grp, secretary


class LineSourceTests(unittest.TestCase):
    def test_clip_cuts_at_a_word(self):
        self.assertEqual(grp.clip("short", 10), "short")
        out = grp.clip("Ninja classes are on Sundays and Tuesdays", 22)
        self.assertEqual(out, "Ninja classes are on…")
        self.assertLessEqual(len(out), 22)

    def test_an_offer_keeps_who_its_for_whole(self):
        line = grp._offer_line(grp.clip("x " * 100, 120), {"fits": "Noa (grade 1)", "deadline": ""})
        self.assertTrue(line.endswith("… (for Noa (grade 1))"))

    def test_groups_summary_names_the_group(self):
        rows = [{"nid": "g1", "at": "2026-11-24 12:23", "line": "Ninja classes", "group": "Neighbours"}]
        with mock.patch.object(grp, "summary", return_value=rows), \
             mock.patch.object(actions.summaries, "post") as post:
            actions._groups_summary()
        [(nid, text, *_)] = post.call_args.args[2]
        self.assertIn("Ninja classes · ⁨Neighbours⁩", text)

    def test_group_updates_open_their_group_and_go_to_whom_they_concern(self):
        rows = [
            {"nid": "g1", "at": "2026-11-24 12:23", "line": "Dinner at six", "group": "Family"},
            {"nid": "g2", "at": "2026-11-24 12:23", "line": "Ninja classes", "group": "Neighbours"},
            {"nid": "g3", "at": "2026-11-24 12:24", "line": "Layoffs at X", "group": "Alumni"},
        ]
        profiles = {"Family": "family", "Neighbours": "community", "Alumni": "microsoft"}
        with mock.patch.object(grp, "summary", return_value=rows), \
             mock.patch.object(grp, "profile_of", side_effect=lambda g: profiles.get(g)), \
             mock.patch.object(actions.android, "jid_for", return_value="123@g.us"), \
             mock.patch.object(actions.summaries, "post") as post:
            actions._groups_summary()
        family, shared = post.call_args_list
        self.assertTrue(family.kwargs["on_tap"].startswith(actions.android.cmd_open_whatsapp_chat("123@g.us") + "; "))
        self.assertIn("chat-read", family.kwargs["on_tap"])          # and reads the group once, once open
        (_a, _l, neighbours), (_b, _m, alumni) = shared.args[2]
        self.assertEqual(neighbours["open"], actions.android.cmd_open_whatsapp_chat("123@g.us"))
        self.assertEqual((neighbours["to"], alumni["to"]), ("partner", "me"))        # community: the partner; work: me

    def test_secretary_updates_go_to_the_partner_when_they_concern_the_household(self):
        def to(**r):
            with mock.patch.object(actions.forward, "target", return_value="Dana"), \
                 mock.patch.object(grp, "profile_of", side_effect=lambda g: {"Class parents": "school",
                                                                           "Alumni": "microsoft"}.get(g)):
                return actions._forward_to(r)
        self.assertEqual(to(package="com.google.android.gm", title="School", household=True), "partner")
        self.assertEqual(to(package="com.whatsapp", title="Class parents"), "partner")     # a household group
        self.assertEqual(to(package="com.whatsapp", title="Alumni"), "me")
        self.assertEqual(to(package="com.whatsapp", title="Dana", household=True), "me")   # her own message
        self.assertEqual(to(package="com.google.android.gm", title="Jobs"), "me")          # in doubt: the owner

    def test_a_message_line_names_the_chat(self):
        r = {"at": "2026-11-24 09:00", "app": "WhatsApp", "package": "com.whatsapp", "title": "Class parents",
             "summary": "trip photos", "kind": "dismiss"}
        self.assertEqual(secretary.line(r, "2026-11-24"), "09:00 👋 WhatsApp · Class parents: trip photos")
        r["summary"] = "Class parents: trip photos"                    # already named: not twice
        self.assertEqual(secretary.line(r, "2026-11-24"), "09:00 👋 WhatsApp · Class parents: trip photos")


    def test_known_noise_never_reaches_the_secretary(self):
        clear = {"by_package": {"com.microsoft.emmx": ["\nPage is ready to view$"]}}
        ev = {"package": "com.microsoft.emmx", "title": "10-day forecast", "body": "Page is ready to view", "key": "k"}
        with mock.patch.object(secretary, "collect") as collect:
            actions.secretary_collect(ev, clear=clear)
            collect.assert_not_called()
            actions.secretary_collect({**ev, "body": "Download complete"}, clear=clear)
            collect.assert_called_once()


if __name__ == "__main__":
    unittest.main()
