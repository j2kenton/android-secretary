import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from automations import actions, built, claude, ideas, secretary, taps


class IdeasTests(unittest.TestCase):
    """Weekly automation ideas, Friday midday; nothing built without them."""

    def setUp(self):
        d = Path(tempfile.mkdtemp())
        mock.patch.object(ideas, "STATE", d / "ideas.json").start()
        mock.patch.object(secretary, "TRIAGED", d / "t.jsonl").start()
        mock.patch.object(taps, "LOG", d / "taps.log").start()
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        rows = [{"at": now, "app": "Gmail", "rule_idea": "Add coaching sessions to the calendar"}] * 3
        (d / "t.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        self.answer = "\n".join(json.dumps(x) for x in [
            {"title": "Coaching sessions → calendar", "idea": "Offer to add each booked session.", "seen": 3},
            {"title": "Clear Maps prompts", "idea": "Clear 'how crowded' prompts.", "seen": 2}])

    def tearDown(self):
        mock.patch.stopall()

    def ask(self, prompt, *a, **k):
        self.prompt = prompt
        return claude.Answer(self.answer, [], "")

    def test_cards_and_a_no_is_not_asked_again(self):
        picked = ideas.pick(["Downloads are left alone"], ask=self.ask)
        self.assertIn("Downloads are left alone", self.prompt)
        self.assertIn("Gmail | Add coaching sessions to the calendar", self.prompt)
        self.assertEqual([d["title"] for d in picked], ["Coaching sessions → calendar", "Clear Maps prompts"])
        ideas.offered(picked)
        ideas.answer(picked[1]["id"], yes=False)
        again = ideas.pick([], ask=self.ask)
        self.assertEqual([d["title"] for d in again], ["Coaching sessions → calendar"])
        self.assertIn("Clear Maps prompts", self.prompt)                 # Claude is told it was turned down

    def test_weekly_cards_have_build_and_no_buttons(self):
        with mock.patch.object(actions.ideas, "pick", return_value=[
                {"id": "idea-1", "title": "Coaching sessions → calendar", "idea": "Offer to add.", "seen": 3}]), \
             mock.patch.object(actions.android, "notify") as notify:
            actions.weekly_ideas({}, secretary_cfg={})
        self.assertEqual(notify.call_args.args[0], "💡 Idea 1/1: Coaching sessions → calendar")
        (l2, c2), (l1, c1) = notify.call_args.kwargs["buttons"]                   # no on the left, yes on the right
        self.assertEqual((l1, l2), ("✅ Build it", "✋ No thanks"))
        self.assertIn("idea yes idea-1", c1)
        self.assertIn("nohup", c1)                                       # built in the background, with a ⏳ card
        self.assertIn("idea no idea-1", c2)


class BuildTests(unittest.TestCase):
    """✅ Build it: a ⏳ card, a rule drafted and tried on past notifications, on only after ✅ Switch on."""

    TIPS = {"id": "idea-t", "title": "Clear Helper tips", "idea": "Clear the Helper app's numbered tips."}

    def setUp(self):
        d = Path(tempfile.mkdtemp())
        for obj, name, value in ((ideas, "STATE", d / "ideas.json"), (built, "STATE", d / "built.json"),
                                 (secretary, "TRIAGED", d / "t.jsonl")):
            mock.patch.object(obj, name, value).start()
        self.cards = mock.patch.object(actions.cards, "_own_card").start()
        self.toast = mock.patch.object(actions.android, "toast").start()
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        def row(app, title, text, kind="ignore"):
            return {"at": now, "app": app, "package": f"com.example.{app.lower()}", "title": title, "text": text, "kind": kind}
        rows = [row("Helper", "Helper", "💡 Tip 4: Try ideas"), row("Helper", "Helper", "✅ Tip 12: Set goals"),
                row("Helper", "Helper", "Helper needs approval", "act_now"),
                row("Threads", "garden", "2 threads waiting"), row("Threads", "garden: Dana", "The plan is ready", "act_now")]
        (d / "t.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        ideas.offered([self.TIPS])
        self.rule = {"mode": "clear", "package": "com.example.helper", "name": "Helper", "starts": ["Tip #:"]}

    def tearDown(self):
        mock.patch.stopall()

    def build(self, answer):
        text = answer if isinstance(answer, str) else json.dumps(answer)
        with mock.patch.object(claude, "ask", return_value=claude.Answer(text, [], "")):
            return actions.idea_build("idea-t")

    def titles(self):
        return [c.args[1] for c in self.cards.call_args_list]

    def test_a_card_at_once_then_the_result_and_nothing_on_until_the_tap(self):
        self.assertEqual(self.build(self.rule), 0)
        self.assertEqual(self.titles(), ["⏳ Building: Clear Helper tips", "🛠 Ready: Clear Helper tips"])
        self.assertIn("matched 2", self.cards.call_args.args[2])
        self.assertIsNone(built.mode("com.example.helper", "Helper", "Tip 4: Try ideas"))
        actions.idea_on("idea-t")
        self.assertEqual(built.mode("com.example.helper", "Helper", "💡 Tip 5: More"), "clear")
        self.assertIsNone(built.mode("com.example.helper", "Helper", "Helper needs approval"))
        built.switch_off("idea-t")
        self.assertIsNone(built.mode("com.example.helper", "Helper", "💡 Tip 5: More"))

    def test_the_assistant_sees_only_what_the_idea_is_about(self):
        asked = []
        ideas.build(self.TIPS, ask=lambda p, *a, **k: asked.append(p) or claude.Answer(json.dumps(self.rule), [], ""))
        self.assertIn("Tip 4: Try ideas", asked[0])
        self.assertIn("Helper needs approval", asked[0])         # the same app's others, to tell them apart
        self.assertNotIn("The plan is ready", asked[0])

    def test_a_groups_header_is_hidden_never_swiped(self):
        rule, found = ideas.build(self.TIPS, ask=lambda *a, **k: claude.Answer(json.dumps(
            {"mode": "clear", "package": "com.example.threads", "is": ["# threads waiting"]}), [], ""))
        self.assertEqual((rule["mode"], len(found)), ("hide", 1))

    def test_more_than_a_simple_rule_goes_to_a_session(self):
        self.assertEqual(self.build({"mode": "session", "why": "it needs the calendar"}), 1)
        self.assertEqual(self.titles()[-1], "✋ Not built: Clear Helper tips")
        self.assertIn("it needs the calendar", self.cards.call_args.args[2])
        self.assertIn("send-keys", self.cards.call_args.args[3][0][1])

    def test_a_rule_for_a_whole_app_or_matching_nothing_is_refused(self):
        for bad in ({"mode": "clear", "package": "com.example.helper"}, {**self.rule, "starts": ["Offer #"]}):
            self.assertEqual(self.build(bad), 1)
            self.assertIsNone(ideas.draft("idea-t"))

    def test_what_is_never_noise_stays_so(self):
        with mock.patch.object(ideas.owner, "setting", return_value=["set goals"]):
            self.assertEqual(self.build(self.rule), 1)
        self.assertIsNone(ideas.draft("idea-t"))

    def test_a_failed_build_says_so_with_try_again(self):
        self.assertEqual(self.build("sorry"), 1)
        self.assertEqual(self.titles()[-1], "⚠️ Not built: Clear Helper tips")
        self.assertEqual(self.cards.call_args.args[3][0][0], "↻ Try again")

    def test_words_are_words_not_patterns(self):
        rule = {**built.check({**self.rule, "starts": ["Tip (.*)"]}), "id": "x"}
        self.assertFalse(built.matches(rule, "com.example.helper", "Helper", "Tip 4: Try"))

    def test_a_swipe_only_if_it_is_still_that_notification(self):
        built.switch_on({**built.check(self.rule), "id": "idea-t", "title": "t"})
        event = {"key": "k", "package": "com.example.helper", "title": "Helper", "body": "Tip 4: Try"}
        for showing, swipes in (("Tip 4: Try", 1), ("Helper needs approval", 0)):
            with mock.patch.object(actions.android, "notifications", return_value=[
                    {"key": "k", "title": "Helper", "content": showing}]), \
                 mock.patch.object(actions.android, "snooze") as snooze, \
                 mock.patch.object(actions.android, "dismiss", return_value=True) as dismiss:
                actions.clear_noise(event, clear={})
            self.assertEqual(dismiss.call_count, swipes)
            snooze.assert_not_called()

    def test_a_line_is_never_a_card_and_never_lost(self):
        built.switch_on({**built.check({"mode": "line", "package": "com.example.sms", "name": "CLINIC",
                                        "all": [["shortage", "short of"], ["donate"]]}), "id": "x", "title": "t"})
        rows = [{"package": "com.example.sms", "title": "\u2068CLINIC\u2069", "text": t, "kind": k} for t, k in (
            ("We are short of blood, come and donate", "act_now"), ("A shortage: donate today", "ignore"),
            ("Your appointment is at 10:00", "act_now"))]
        actions._cap_to_summary(rows, [])
        self.assertEqual([r["kind"] for r in rows], ["later", "dismiss", "act_now"])


if __name__ == "__main__":
    unittest.main()
