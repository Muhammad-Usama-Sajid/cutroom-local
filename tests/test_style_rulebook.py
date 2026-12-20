"""The rule book from the owner's 55 professional training Shorts (style_rulebook.py; his request of 18 Nov 2026:
"convert them in rules, regulation, dos, donts, how, when and why") and what Claude's design request takes from it."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import style_rulebook


class RulebookTests(unittest.TestCase):
    def test_every_rule_and_technique_says_do_dont_how_when_and_why(self):
        book = style_rulebook.load()
        self.assertGreaterEqual(len(book.general), 12)
        for rule in book.general:
            for key in ("do", "dont", "how", "when", "why"):
                self.assertTrue(rule.get(key), (rule["id"], key))
        self.assertEqual(len(book.techniques), 58, "every technique of the study")
        for item in book.techniques:
            for key in ("what", "how", "when", "why", "dont", "when_not"):
                self.assertTrue(item.get(key), (item["id"], key))

    def test_the_design_text_carries_the_numbers_the_donts_and_only_what_cutroom_can_make(self):
        text = style_rulebook.design_text(54000)
        self.assertIn("THE PROFESSIONAL RULE BOOK", text)
        # The count is no order to fill time (the owner, 4 Dec 2026: "things were put in, but not smartly"): the
        # one-line caption cards count as changes, and no piece is added only to reach the number.
        self.assertNotIn("something about every 1.1 s", text)
        self.assertIn("Every new one-line caption card counts as a change", text)
        self.assertIn("never a piece only to reach this count", text)
        self.assertIn("DON'T:", text)
        self.assertIn("This 54 s video needs about 49 changes", text)
        self.assertIn("about 12 s of designed stages", text)
        self.assertIn("Running word captions", text, "a technique Cutroom has")
        self.assertNotIn("Floating info card", text, "one Cutroom cannot make yet is not offered")
        self.assertNotIn("Cartoon", text, "the owner avoids emoji stickers")
        islamic = style_rulebook.design_text(54000, islamic=True)
        self.assertIn("no music", islamic)
        self.assertIn("Never let the same picture stand", islamic)

    def test_the_b1v03_style_playbook_punches_in_as_often_as_the_study(self):
        # A punch-in on a strong word or every second or third cut; a cut about every 1.9 s: about 12 a minute.
        import edit_compile
        playbook = edit_compile.load_playbook("talking_head_motion_short")
        self.assertEqual(playbook["budgets"]["punch_ins_per_min"], 12)
        self.assertEqual(edit_compile.punch_budget(playbook, 60000), 12)

    def test_a_long_still_stretch_zooms_calmly_in_the_pauses_between_words(self):
        # The rule-book edit of IMG_7188 (18 Nov 2026): one punch-in in the middle of a 6.2 s stretch left it still
        # for seconds, so stretches were switched in and out every 1.5 s - and the owner on proof run 4 (2 Dec
        # 2026): "very awkward zoom in zoom out" (100 % <-> 120 % about every second, mid-word). Now: in and out,
        # each zoom held ZOOM_HOLD_MS, at most MOST_PUNCH_TO, changed only in a pause between words.
        import auto_plan
        import edit_brief
        import edit_compile
        from tests.test_edit_design import talk
        project = auto_plan.plan_base(talk().project, "polish")
        brief = edit_brief.build_brief(project, edit_brief.parse_instruction("make it like b1v03"))
        playbook = edit_compile.load_playbook("talking_head_motion_short")
        gaps = edit_compile.word_gaps(project)
        self.assertTrue(gaps, "the talk has pauses between its words")
        steps = edit_compile._quiet_punches(project, brief, playbook, [], [], 0, 20000, [], None, set(), 20)
        self.assertTrue(steps, "a 20 s stretch with nothing new still gets zooms")
        keys = sorted((key for step in steps for key in step.args["keyframes"]["scale"]),
                      key=lambda key: key["time_ms"])
        changes = [key for before, key in zip(keys, keys[1:]) if key["value"] != before["value"]]
        self.assertTrue(changes)
        times = [key["time_ms"] for key in changes]
        self.assertGreaterEqual(min(b - a for a, b in zip([0, *times], times)), edit_compile.ZOOM_HOLD_MS * 3 // 4,
                                times)
        self.assertTrue(all(key["value"] <= edit_compile.MOST_PUNCH_TO for key in keys), keys)
        inside = [at for at in times[:-1] if at < 19000]  # The last one is the stretch's end (back out).
        self.assertTrue(all(at in gaps for at in inside), (inside, gaps))
        values = [key["value"] for key in changes]
        self.assertTrue(all(a != b for a, b in zip(values, values[1:])), "in, out, in ...: never creeping")
        few = edit_compile._quiet_punches(project, brief, playbook, [], [], 0, 20000, [], None, set(), 1)
        switches = [key for step in few for key in step.args["keyframes"]["scale"] if key["value"] > 1.0]
        self.assertLessEqual(len(switches), 1, "an in/out pair is one punch-in of the budget")

    def test_targets_follow_the_study(self):
        targets = style_rulebook.targets(60000)
        self.assertEqual(targets["changes"], 55)
        self.assertEqual(targets["stage_s"], 13)
        self.assertEqual(targets["still_max_s"], 1.5)


if __name__ == "__main__":
    unittest.main()
