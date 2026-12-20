"""The owner's b1v03 pieces in Remotion (remotion_pieces.py; his decision 79, 17 Nov 2026): when the Remotion "b1v03"
project is installed, Vidu's step for a piece renders that composition with the same words and numbers; without it
Cutroom draws its own version, as before."""

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import remotion_pieces
from auto_plan import Step


class PropsTests(unittest.TestCase):
    def test_numbers_words_lists_rows_and_the_place_carry_over(self):
        self.assertEqual(remotion_pieces.props_for("value_ring", {"to": 1000.0, "label": "coached editors",
                                                                  "x": 0.5, "y": 0.21}),
                         {"to": 1000.0, "label": "coached editors", "x": 0.5, "y": 0.21})
        self.assertEqual(remotion_pieces.props_for("media_card", {"titles": ["watching tutorials", ""]}),
                         {"titles": "watching tutorials"})
        self.assertEqual(remotion_pieces.props_for("notice_stack", {"rows": [{"name": "Ali", "text": "Rates?"},
                                                                             {"name": "Sara", "text": ""}]}),
                         {"names": "Ali|Sara", "texts": "Rates?|"})
        self.assertEqual(remotion_pieces.props_for("link_rows", {"rows": [{"name": "Ali"}, {"name": "Usman"}]}),
                         {"rows": "Ali|Usman"})
        self.assertEqual(remotion_pieces.props_for("day_grid", {"days": 30, "title": "posting consistently"}),
                         {"days": 30, "title": "posting consistently", "filled": 30})
        self.assertEqual(remotion_pieces.props_for("card_row", {"cards": 4, "captions": []}), {"cards": 4})


class StepTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(remotion_pieces.configure, None)

    def piece(self, moment="day_grid"):
        return Step("graphic.insert_ui_moment", {"moment": moment, "start_ms": 40700, "duration_ms": 2200,
                                                 "params": {"days": 30, "title": "posting", "x": 0.5, "y": 0.2}},
                    "Day grid for the plan", 0.8)

    def test_an_installed_project_renders_the_piece_with_remotion(self):
        with mock.patch.object(remotion_pieces, "ready", return_value=True):
            made = remotion_pieces.step_for(self.piece())
        self.assertEqual(made.cmd, "engine.render_layer")
        self.assertEqual(made.args["engine"], "remotion")
        self.assertEqual(made.args["composition"], "b1v03/DayGrid")
        self.assertEqual(made.args["start_ms"], 40700)
        self.assertEqual(made.args["props"]["filled"], 30)
        self.assertIn("(Remotion)", made.reason)

    def test_each_piece_keeps_the_place_the_owner_approved(self):
        for name, place in remotion_pieces.PLACES.items():
            if name not in remotion_pieces.NO_CARD and name != "ValueRing":
                self.assertAlmostEqual(remotion_pieces.top_of(name, place), 0.68, places=2, msg=name)
        # The approved Remotion sheet (16 Nov 2026): the cards under the captions in front of his chest, the value
        # ring around his head. The brain's own place pushed the cards onto his turban (the natural edits, 17 Nov).
        with mock.patch.object(remotion_pieces, "ready", return_value=True):
            made = remotion_pieces.step_for(self.piece())
            ring = remotion_pieces.step_for(Step("graphic.insert_ui_moment", {
                "moment": "value_ring", "start_ms": 0, "params": {"to": 6000.0, "label": "a month", "y": 0.7}},
                "ring", 0.8))
        # The approved edit with captions (the replica): a card's top at 68 % of the height, the captions above.
        self.assertEqual({key: made.args["props"][key] for key in ("x", "y", "size")}, {"x": 0.5, "y": 0.79,
                                                                                         "size": 0.4})
        self.assertEqual(ring.args["props"]["y"], 0.21)
        self.assertEqual(remotion_pieces.top_of("b1v03/DayGrid", made.args["props"]), 0.68,
                         "its top, measured on a frame: a two-line caption must end above it")
        self.assertIsNone(remotion_pieces.top_of("b1v03/ValueRing", ring.args["props"]), "around the head: no card")

    def test_a_piece_with_small_words_is_placed_larger_and_stays_in_the_frame(self):
        # Proof run 7 (4 Dec 2026): the clients piece (LinkRows) showed its words at 17-26 px; Claude's review removed
        # it twice as "a tiny avatar and 'People' pill ... too small to read".
        from motion_presets import MIN_TEXT_PX
        with mock.patch.object(remotion_pieces, "ready", return_value=True):
            rows = remotion_pieces.step_for(Step("graphic.insert_ui_moment", {
                "moment": "link_rows", "start_ms": 0, "params": {"rows": [{"title": "Clients", "note": "want video"}]}},
                "rows", 0.8))
            grid = remotion_pieces.step_for(self.piece())
        grow = rows.args["grow"]
        words, span = remotion_pieces.SMALL_WORDS["LinkRows"]
        title = 0.022 * 1080 * grow
        self.assertGreaterEqual(title, MIN_TEXT_PX, "its name reads")
        self.assertGreater(words * 1080 * grow, 22, "its status line is no longer 17 px")
        self.assertLessEqual(span * grow, remotion_pieces.GROWN_SPAN, "the whole piece stays inside the frame")
        self.assertNotIn("grow", grid.args, "a piece whose words already read is placed as it is")
        # The captions above the card go up as far as the larger card reaches.
        self.assertLess(remotion_pieces.top_of("b1v03/LinkRows", rows.args["props"], grow),
                        remotion_pieces.top_of("b1v03/LinkRows", rows.args["props"]))

    def test_the_pieces_take_the_colours_of_the_look_the_design_chose(self):
        # Natural edit 3 (17 Nov 2026): "a warm orange look" - every piece stayed blue.
        stage = Step("graphic.insert_ui_moment", {"moment": "phone_stage", "start_ms": 0, "params": {}}, "stage", 0.8)
        with mock.patch.object(remotion_pieces, "ready", return_value=True):
            warm = remotion_pieces.step_for(self.piece(), look="warm_orange")
            phone = remotion_pieces.step_for(stage, look="warm_orange")
            blue = remotion_pieces.step_for(stage, look="glass_blue")
            plain = remotion_pieces.step_for(stage)
        self.assertEqual(warm.args["props"]["accent"], "#ee7f26")
        self.assertEqual((phone.args["props"]["color"], phone.args["props"]["cream"]), ("#2a1206", "#ffe6cc"))
        self.assertEqual((blue.args["props"]["color"], blue.args["props"]["accent"]), ("#3e5a85", "#2f7bf6"),
                         "Glass Blue is the pieces' own look")
        self.assertNotIn("accent", plain.args["props"], "no look: the piece's own colours")

    def test_without_the_project_or_for_another_step_cutroom_draws_its_own(self):
        with mock.patch.object(remotion_pieces, "ready", return_value=False):
            self.assertIsNone(remotion_pieces.step_for(self.piece()))
        with mock.patch.object(remotion_pieces, "ready", return_value=True):
            self.assertIsNone(remotion_pieces.step_for(self.piece("word_captions")))
            self.assertIsNone(remotion_pieces.step_for(Step("title.insert_motion", {}, "", 0.5)))

    def test_ready_looks_for_the_b1v03_project_once(self):
        runner = mock.Mock()
        with mock.patch("engines.EngineRunner.from_settings", return_value=runner) as made:
            remotion_pieces.configure("data")
            self.assertTrue(remotion_pieces.ready())
            self.assertTrue(remotion_pieces.ready())
        made.assert_called_once_with("data")
        runner.find.assert_called_once_with("remotion", "b1v03/ValueRing")
        runner.find.side_effect = RuntimeError("Remotion was not found.")
        with mock.patch("engines.EngineRunner.from_settings", return_value=runner):
            remotion_pieces.configure("data")
            self.assertFalse(remotion_pieces.ready())

    def test_the_brain_s_piece_step_becomes_the_remotion_render(self):
        import edit_compile
        from preset_registry import record  # noqa: F401 - the registry the step names
        slot = edit_compile.Slot("preset", 40700, 42900, words={"": "next 30 days to posting consistently"},
                                 asset="moment.day_grid#days", reason="the plan")
        project = mock.Mock(width=1080, height=1920)
        with mock.patch.object(remotion_pieces, "ready", return_value=True), \
                mock.patch.object(edit_compile, "_shown_text_problem", return_value=""):
            step = edit_compile._preset_step(project, slot, [], ["en"], [], {})
        self.assertEqual(step.cmd, "engine.render_layer")
        self.assertEqual(step.args["composition"], "b1v03/DayGrid")
        self.assertEqual(step.args["props"]["days"], 30)


if __name__ == "__main__":
    unittest.main()
