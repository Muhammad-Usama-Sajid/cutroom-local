"""The editor's menu (the owner, 20 Nov 2026, decision 83 e: "find out why the tools are never chosen, then fix that;
do not force them in"). In 28 Claude edits 22 used no tool: the request called tools "more steps ... when the crafts
and animations do not". The design now gets a short menu of the techniques a professional weighs per moment, by
purpose, and no "last resort" wording; choosing none stays allowed."""
import re
import unittest

import edit_brief
import edit_design
from edit_brief import parse_instruction
from tests.test_edit_design import WORDS, talk


class EditorMenuTests(unittest.TestCase):
    def test_every_technique_on_the_menu_is_a_tool_claude_may_use(self):
        named = set(re.findall(r"\b([a-z_]+\.[a-z_]+)\b", edit_design.EDITOR_MENU))
        self.assertGreaterEqual(len(named), 20)
        self.assertEqual(sorted(named - set(edit_design.allowed_tools())), [])

    def test_the_request_weighs_the_menu_per_moment_and_allows_none(self):
        project = talk().project
        brief = edit_brief.build_brief(project, parse_instruction(WORDS))
        text = edit_design.request(parse_instruction(WORDS), brief, tools="Tools that fit: layout.split",
                                   timeline="TIMELINE: V1 clip c1 0-20000 ms")
        self.assertIn("THE EDITOR'S MENU", text)
        self.assertIn("for each moment that one serves better than a plain shot", text)
        self.assertIn("choose none where the speaker alone is strongest", text)
        self.assertNotIn("the crafts and animations do not", text, "No longer a last resort")


if __name__ == "__main__":
    unittest.main()
