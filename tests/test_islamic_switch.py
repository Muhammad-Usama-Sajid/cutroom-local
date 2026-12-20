"""Vidu switches on "Islamic video" by itself when a Quran verse, hadith or dua is found, BEFORE the plan is made,
and says so (the owner, 20 Nov 2026, decision 6 of his reply: "do this before sound effects, transitions or music
are switched on anywhere"). In IMG_7230 (18 Nov) a verse was found but the switch stayed off and nobody was told."""
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import agent_runtime  # noqa: E402
import edit_brief  # noqa: E402
import edit_design  # noqa: E402
from agent_runtime import Context  # noqa: E402
from edit_brief import parse_instruction  # noqa: E402
from tests.test_edit_brain import talk_project  # noqa: E402


def brief_for(editor):
    return edit_brief.build_brief(editor.project, parse_instruction("captions"))


class IslamicSwitchTests(unittest.TestCase):
    def test_a_found_verse_switches_it_on_and_says_so(self):
        editor = talk_project()  # A protected recitation from 20 to 28 s; "Islamic video" left automatic.
        notes, step = agent_runtime._islamic_switch(editor.project, brief_for(editor), "polish")
        self.assertEqual((step.cmd, step.args), ("project.islamic_video", {"mode": "on"}))
        self.assertIn("\"Islamic video\" switched on", notes[0])
        self.assertIn("0:20.0", notes[0])
        ctx = Context(rules=[], placeholders={}, known=None)
        result, _judged = agent_runtime.validate_steps(editor.project, [step], ctx,
                                                       agent_runtime._check_context(editor.project, ctx, "polish"))
        self.assertEqual((step.error, result.islamic_video), ("", "on"))

    def test_his_own_off_stays_and_nothing_found_changes_nothing(self):
        editor = talk_project()
        editor.set_islamic_video("off")
        notes, step = agent_runtime._islamic_switch(editor.project, brief_for(editor), "polish")
        self.assertIsNone(step)
        self.assertIn("stays off", notes[0])
        plain = talk_project(protected=None)
        self.assertEqual(agent_runtime._islamic_switch(plain.project, brief_for(plain), "polish"), ([], None))

    def test_a_hadith_claude_heard_is_protected_and_switches_it_on(self):
        editor = talk_project(protected=None)
        design = edit_design.Design("x", "calm_bayan", "light",
                                    sacred=[{"at": "0:12", "kind": "hadith", "words": "..."}])
        with mock.patch.object(agent_runtime, "_design_tools", return_value=[]):
            brief = agent_runtime._with_design_verses(editor.project, brief_for(editor), design)
        hadith = [(low, high) for low, high, what in brief.protected if "hadith" in what]
        self.assertEqual(hadith, [(12000, 15500)], brief.protected)
        notes, step = agent_runtime._islamic_switch(editor.project, brief, "polish")
        self.assertIsNotNone(step)
        self.assertIn("a hadith (the design heard it) at 0:12.0", notes[0])

    def test_the_design_reads_what_claude_heard(self):
        found = edit_design.read_sacred([{"at": "0:23", "kind": "verse", "words": "fa inna ma'al usri yusra"},
                                         {"at": "0:40", "kind": "poem", "words": "x"}, {"at": "", "kind": "dua"}])
        self.assertEqual([item["kind"] for item in found], ["verse"])
        self.assertIn("sacred", edit_design.schema()["properties"])


if __name__ == "__main__":
    unittest.main()
