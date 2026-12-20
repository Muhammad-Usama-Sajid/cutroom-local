"""Which pieces a design may use, and how many graphics (the owner, 18-20 Nov 2026). He found the overnight edits'
animations "too bad and too few": 2-4 of each design's animations found no piece, because only the b1v03 pieces were
allowed. Claude now knows every content piece Cutroom has (b1v03's and Cutroom's own templates), never a generic pop.
And (20 Nov, his change "a"): a graphic only where the words call for it - Claude chooses, the style and his words
set how many; "calm, minimal" may have very few - so nothing fills the quiet stretches by itself. 2 Dec 2026 (proof
run 2): the design is asked for about one animation per 4-6 s of a heavy edit, and a heavy or light plan's quiet
stretch gets a ready piece for the words said there (the beat map, tests/test_beat_map.py) - never a generic one."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import edit_brief  # noqa: E402
import edit_compile  # noqa: E402
import edit_design  # noqa: E402
from edit_brief import parse_instruction  # noqa: E402
from tests.test_edit_brain import talk_project  # noqa: E402

ANIMATIONS = [{"at": "0:04", "kind": "number", "words": "He was ill for eighteen years."},
              {"at": "0:08", "kind": "contrast", "words": "But he never complained."}]


def designed(editor, animations, words="talking head short with motion graphics"):
    brief = edit_brief.build_brief(editor.project, parse_instruction(words))
    playbook = edit_compile.load_playbook(brief.style)
    design = edit_design.Design("A talk.", brief.style, "heavy", animations=[dict(item) for item in animations])
    return edit_compile.compile_plan(editor.project, brief, playbook, edit_compile.default_choices(brief, playbook),
                                     design=design)


class DesignPieceTests(unittest.TestCase):
    def test_a_design_animation_without_a_named_piece_gets_a_template_of_its_kind(self):
        made = designed(talk_project(protected=None), ANIMATIONS)
        pieces = [slot.asset.partition("#")[0] for slot in made.slots if slot.move == "preset"
                  and slot.reason.startswith("the plan:")]  # (the beat map's pieces come after the plan's)
        self.assertEqual(len(pieces), 2, [(slot.move, slot.asset) for slot in made.slots])
        self.assertTrue(all(edit_compile.design_piece(piece) for piece in pieces), pieces)
        self.assertFalse(any("had no place or ready piece" in note for note in made.notes), made.notes)

    def test_only_the_designs_graphics_and_pieces_from_the_words_said(self):
        # 2 Dec 2026 (stage 3.7, the beat map): a heavy plan's quiet stretches get a ready piece for the words said
        # there - never a generic pop, echo or icon, never the style's own fill (his change "a" holds).
        made = designed(talk_project(protected=None), ANIMATIONS)
        moves = [slot for slot in made.slots if slot.move not in ("title", "closing_line", "lower_third")]
        planned = [slot for slot in moves if slot.reason.startswith("the plan:")]
        self.assertEqual(len(planned), len(ANIMATIONS), [(slot.move, slot.reason) for slot in moves])
        for slot in moves:
            self.assertIn(slot.reason, [item.reason for item in planned] + [edit_compile.BEAT_REASON])
            self.assertEqual(slot.move, "preset")
            self.assertTrue(edit_compile.design_piece(slot.asset.partition("#")[0]), slot.asset)
        calm = designed(talk_project(protected=None), [], "calm minimal")
        self.assertEqual([slot for slot in calm.slots if slot.move not in ("title", "closing_line", "lower_third")],
                         [], "A calm, minimal design with no animations gets none")

    def test_which_pieces_may_picture_a_moment(self):
        allowed = ("overlay.timer_ring", "overlay.serif_keyword", "overlay.number_ring", "moment.value_ring")
        refused = ("overlay.text_pop", "overlay.echo_stack", "overlay.icon_glow", "overlay.light_sweep",
                   "overlay.hadith_card", "overlay.prayer_times", "moment.word_captions", "layout.split")
        self.assertTrue(all(edit_compile.design_piece(name) for name in allowed))
        self.assertFalse(any(edit_compile.design_piece(name) for name in refused))

    def test_commands_that_only_answer_a_question_are_not_offered_as_steps(self):
        # 20 Nov 2026: motion.assets_search in IMG_7233's design always "changed nothing" and failed.
        tools = edit_design.allowed_tools()
        for name in ("motion.assets_search", "broll.propose", "captions.styles", "template.list"):
            self.assertNotIn(name, tools)
        self.assertIn("captions.apply_style", tools)

    def test_the_design_is_asked_for_enough_animations_and_broll_for_its_length(self):
        # Proof run 2 (2 Dec 2026): "a calm, minimal edit may have very few" - Claude asked for 5 in a 50 s talk.
        editor = talk_project(protected=None)
        instruction = parse_instruction("talking head short with motion graphics")
        brief = edit_brief.build_brief(editor.project, instruction)
        text = edit_design.request(instruction, brief)
        self.assertIn("this video is 60 s: about 10-15 animations and 6-8 B-roll moments", text)
        self.assertIn("with \"light\" about half (about 5-8 animations and 3-5 B-roll moments)", text)
        self.assertIn("A graphic goes only where the words call for it", text)
        self.assertNotIn("very few", text)
        long_talk = edit_design.density_text(type("Brief", (), {"duration_ms": 600000})())
        self.assertIn(f"about {edit_design.MAX_ANIMATIONS} animations and {edit_design.MAX_BROLL} B-roll", long_talk)
        short = edit_design.density_text(type("Brief", (), {"duration_ms": 600000})(),
                                         type("Words", (), {"length_s": 30})())
        self.assertIn("this video is 30 s: about 5-8 animations and 3-5 B-roll moments", short)

    def test_claude_may_make_four_new_animations_for_a_video(self):
        self.assertEqual(edit_design.MAX_MADE, 4)
        self.assertIn("At most 4 new ones", edit_design.MAKE_TEXT.format(limit=edit_design.MAX_MADE))


if __name__ == "__main__":
    unittest.main()
