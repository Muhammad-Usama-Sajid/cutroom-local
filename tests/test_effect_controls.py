"""Effect Controls as one list (UI_GAP row 21) and a keyframe lane per animated property (row 22).

Every effect of the clip is a folding section in one scrolling list: an on / off tick, a reset arrow and a menu
(Save as Preset, Duplicate, Remove), each ONE undo step. Each animated property shows a lane with its keys under its
row, and ◀ ◆ ▶ (previous key, add / remove at the playhead, next key); right-click on a key sets its easing.
"""

import os
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog

from effects import EFFECT_SPECS
from effects_panel import EffectsPanel, KeyframeLane, _EffectSection
from preset_store import PresetStore
from project import Clip, Editor, Project, Source


class EffectControlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        project = Project.new()
        project.sources = [Source("s", "C:/m/a.mp4", "a", "Video", 5000, True, False, 64, 36, 30)]
        project.clips = [Clip("c", "s", "v1", 0, 0, 2000)]
        self.editor = Editor(project)
        self.transform = self.editor.add_effect("c", "transform")
        self.blur = self.editor.add_effect("c", "blur")
        self.editor.set_keyframe("c", self.transform, "opacity", 0, 0.0)
        self.editor.set_keyframe("c", self.transform, "opacity", 1000, 1.0)
        self.editor.set_keyframe("c", self.transform, "opacity", 2000, 0.5)
        self.editor.mark_saved()
        self.base_steps = len(self.editor._undo)
        self.playhead = 500
        self.previews = []
        self.seeks = []
        self.panel = EffectsPanel()
        self.panel.editRequested.connect(self.apply)
        self.panel.previewEditRequested.connect(self.previews.append)
        self.panel.seekRequested.connect(self.seek)
        self.panel.set_context(self.editor.project, "c", self.playhead)
        self.panel.resize(460, 1100)
        self.panel.show()
        self.app.processEvents()

    def tearDown(self):
        self.panel.close()
        self.panel.deleteLater()
        self.app.processEvents()

    def apply(self, operation):
        operation(self.editor)
        self.refresh()

    def refresh(self):
        self.panel.set_context(self.editor.project, "c", self.playhead)
        self.app.processEvents()

    def seek(self, position):
        self.seeks.append(position)
        self.playhead = position
        self.panel.update_playhead(position)

    def steps(self):
        return len(self.editor._undo) - self.base_steps

    def effects(self):
        return self.editor.project.clip("c").effects

    def section(self, effect_id):
        return self.panel._sections[effect_id]

    def undo(self):
        self.editor.undo()
        self.refresh()

    # ----- Row 21
    def test_every_effect_is_a_section_in_one_scrolling_list(self):
        sections = self.panel._sections
        self.assertEqual(list(sections), [self.transform, self.blur], "One section per effect, in the clip's order")
        for effect_id, section in sections.items():
            self.assertIsInstance(section, _EffectSection)
            self.assertTrue(section.isVisibleTo(self.panel))
            self.assertIs(section.parentWidget(), self.panel.parameters, "All in the one scrolling list")
        self.assertIn("radius", sections[self.blur].fields, "The blur's rows show while Transform is current")
        self.assertIn("scale", sections[self.transform].fields)
        self.assertEqual(self.panel.effect_id, self.transform)
        self.assertTrue(sections[self.transform].current)
        self.assertFalse(sections[self.blur].current)
        self.assertIs(self.panel.fields, sections[self.transform].fields, "fields names the current effect's")
        self.assertFalse(self.panel.stack.isVisibleTo(self.panel), "The old one-at-a-time list is gone")
        # Folding a section hides its rows and is remembered when the list is built again.
        sections[self.blur].fold.setChecked(False)
        self.assertFalse(sections[self.blur].body.isVisibleTo(self.panel))
        self.panel.duplicate_effect(self.transform)
        self.assertFalse(self.section(self.blur).is_open(), "The fold survives a rebuild")
        # A clip with no effects says how to add one.
        self.editor.remove_effect("c", self.blur)
        self.editor.remove_effect("c", self.effects()[0].id)
        self.editor.remove_effect("c", self.effects()[0].id)
        self.refresh()
        self.assertEqual(self.panel._sections, {})
        self.assertTrue(self.panel.empty_effects.isVisibleTo(self.panel))

    def test_a_control_in_another_section_commits_to_that_effect_in_one_undo(self):
        blur = self.section(self.blur)
        blur.fields["radius"].setValue(7)
        self.assertEqual(self.panel.effect_id, self.blur, "Touching the blur makes it the current effect")
        self.assertIs(self.panel.fields, blur.fields)
        self.panel.flush_pending_edits()
        self.assertEqual(self.effects()[1].params["radius"], 7)
        self.assertEqual(self.steps(), 1)
        self.assertEqual(self.effects()[0].params["scale"], 1.0, "Transform is untouched")
        # A click on a header makes that effect current too.
        QTest.mouseClick(self.section(self.transform).name_label, Qt.MouseButton.LeftButton)
        self.assertEqual(self.panel.effect_id, self.transform)

    def test_dragging_a_slider_of_another_section_previews_then_commits_once(self):
        slider = self.section(self.blur).sliders["radius"]
        slider.sliderPressed.emit()
        self.assertEqual(self.panel.effect_id, self.blur)
        self.assertTrue(self.panel._slider_gesture)
        slider.setValue(500)
        self.panel._preview_timer.stop()
        self.panel._preview_pending()
        self.assertEqual(len(self.previews), 1, "The live preview while dragging still works")
        self.assertEqual(self.steps(), 0, "Nothing is committed while dragging")
        slider.sliderReleased.emit()
        self.assertEqual(self.steps(), 1)
        low, high = self.panel._slider_ranges["radius"]
        self.assertAlmostEqual(self.effects()[1].params["radius"], low + (high - low) / 2, places=3)

    def test_the_on_off_tick_is_one_undo(self):
        tick = self.section(self.blur).enabled_box
        tick.setChecked(False)
        self.assertFalse(self.effects()[1].enabled)
        self.assertEqual(self.steps(), 1)
        self.assertFalse(self.section(self.blur).enabled_box.isChecked())
        self.undo()
        self.assertTrue(self.effects()[1].enabled)
        self.assertTrue(self.section(self.blur).enabled_box.isChecked(), "The tick follows undo")

    def test_reset_brings_back_the_defaults_and_drops_the_animation_in_one_undo(self):
        self.editor.update_effect("c", self.transform, {"scale": 2.0, "x": 40.0})
        self.refresh()
        steps = self.steps()
        self.section(self.transform).reset_button.click()
        effect = self.effects()[0]
        defaults = EFFECT_SPECS["transform"]["defaults"]
        self.assertEqual(effect.keyframes, {})
        self.assertEqual({name: effect.params[name] for name in defaults}, defaults)
        self.assertEqual(self.steps(), steps + 1, "One undo step")
        self.assertEqual(self.section(self.transform).fields["scale"].value(), 1.0)
        self.undo()
        effect = self.effects()[0]
        self.assertEqual((effect.params["scale"], len(effect.keyframes["opacity"])), (2.0, 3))

    def test_duplicate_puts_a_copy_after_the_effect_and_remove_takes_it_away(self):
        section = self.section(self.transform)
        self.assertEqual([action.text() for action in section.menu.actions()],
                         ["Save as Preset…", "Duplicate", "Remove"])
        section.duplicate_action.trigger()
        kinds = [effect.kind for effect in self.effects()]
        self.assertEqual(kinds, ["transform", "transform", "blur"], "The copy sits right after the original")
        copy = self.effects()[1]
        self.assertNotEqual(copy.id, self.transform)
        self.assertEqual(len(copy.keyframes["opacity"]), 3, "Values and animation are copied")
        self.assertEqual(self.steps(), 1, "One undo step")
        self.assertEqual(self.panel.effect_id, copy.id, "The copy is the current effect")
        self.assertEqual(list(self.panel._sections), [effect.id for effect in self.effects()])
        self.section(copy.id).remove_action.trigger()
        self.assertEqual([effect.id for effect in self.effects()], [self.transform, self.blur])
        self.assertEqual(self.steps(), 2)
        self.undo()
        self.assertEqual(len(self.effects()), 3)
        self.assertEqual(len(self.panel._sections), 3, "The list follows undo")

    def test_save_as_preset_uses_the_effect_preset_store(self):
        with tempfile.TemporaryDirectory(prefix="cutroom_effect_controls_") as folder:
            store = PresetStore(folder)
            self.panel.easing_store = store
            with patch.object(QInputDialog, "getText", return_value=("Soft fade-in", True)):
                self.section(self.transform).save_action.trigger()
            presets = store.list_presets("effect")
            self.assertEqual([preset.name for preset in presets], ["Soft fade-in"])
            payload = presets[0].payload
            self.assertEqual(payload["kind"], "transform")
            self.assertEqual([key["time_ms"] for key in payload["keyframes"]["opacity"]], [0, 1000, 2000])
            self.assertEqual(self.steps(), 0, "Saving a preset does not change the project")
            with patch.object(QInputDialog, "getText", return_value=("", False)):
                self.assertIsNone(self.panel.save_effect_preset(self.blur), "Cancel saves nothing")
            self.assertEqual(len(store.list_presets("effect")), 1)
        fade = self.editor.add_effect("c", "fade")
        self.refresh()
        self.assertFalse(self.section(fade).save_action.isEnabled(), "Fade timing belongs to its clip")

    def test_the_old_controls_still_act_on_the_current_effect(self):
        self.panel.stack.setCurrentRow(1)
        self.assertEqual(self.panel.effect_id, self.blur)
        self.assertIs(self.panel.enabled_box, self.section(self.blur).enabled_box)
        self.panel.move_effect(-1)
        self.assertEqual([effect.kind for effect in self.effects()], ["blur", "transform"])
        self.assertEqual(list(self.panel._sections), [self.blur, self.transform], "Up / Down reorder the list")

    # ----- Row 22
    def lane(self, name="opacity", effect_id=None):
        return self.section(effect_id or self.transform).lanes[name]

    def test_a_lane_shows_for_each_animated_property_with_the_playhead(self):
        lane = self.lane()
        self.assertIsInstance(lane, KeyframeLane)
        self.assertTrue(lane.isVisibleTo(self.panel))
        self.assertFalse(self.lane("x").isVisibleTo(self.panel), "No keys: no lane")
        self.assertEqual([key.time_ms for key in lane.keys], [0, 1000, 2000])
        self.assertEqual((lane.duration_ms, lane.playhead_ms), (2000, 500))
        previous, following = self.section(self.transform).key_steps["opacity"]
        self.assertTrue(previous.isVisibleTo(self.panel) and following.isVisibleTo(self.panel))
        self.assertFalse(self.section(self.transform).key_steps["x"][0].isVisibleTo(self.panel))
        self.seek(1200)
        self.assertEqual(lane.playhead_ms, 1200, "The lane follows the playhead")
        image = lane.grab().toImage()
        self.assertFalse(image.isNull())

    def test_click_selects_a_key_and_drag_moves_it_in_one_undo(self):
        lane = self.lane()
        start = QPoint(round(lane.x_for_time(1000)), lane.height() // 2)
        QTest.mouseClick(lane, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
        self.assertEqual(self.panel._selected_key_time, 1000)
        self.assertEqual(self.panel.key_param.currentData(), "opacity")
        self.assertEqual(self.seeks[-1], 1000, "The playhead goes to the key")
        self.assertEqual(self.lane().selected_time, 1000)
        target = QPoint(round(lane.x_for_time(1500)), lane.height() // 2)
        QTest.mousePress(lane, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
        QTest.mouseMove(lane, target)
        QTest.mouseRelease(lane, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, target)
        times = [key.time_ms for key in self.effects()[0].keyframes["opacity"]]
        self.assertEqual(len(times), 3)
        self.assertNotIn(1000, times)
        self.assertTrue(any(abs(time - 1500) <= 40 for time in times), times)
        self.assertEqual(self.steps(), 1, "One undo step for the move")

    def test_a_lane_in_another_section_makes_its_effect_current(self):
        mask = self.editor.add_effect("c", "mask")
        self.editor.set_keyframe("c", mask, "feather", 200, 2.0)
        self.editor.set_keyframe("c", mask, "feather", 1800, 9.0)
        self.refresh()
        self.assertEqual(self.panel.effect_id, self.transform)
        lane = self.lane("feather", mask)
        self.assertTrue(lane.isVisibleTo(self.panel))
        lane.keySelected.emit(1800)
        self.assertEqual(self.panel.effect_id, mask)
        self.assertEqual((self.panel.key_param.currentData(), self.panel._selected_key_time), ("feather", 1800))
        self.assertEqual(self.lane("feather", mask).selected_time, 1800)
        self.assertIsNone(self.lane().selected_time, "Only the shown property's lane marks a selected key")

    def test_row_buttons_step_between_keys_and_add_or_remove_at_the_playhead(self):
        previous, following = self.section(self.transform).key_steps["opacity"]
        following.click()
        self.assertEqual(self.seeks[-1], 1000, "▶ goes to the next key")
        following.click()
        self.assertEqual(self.seeks[-1], 2000)
        previous.click()
        self.assertEqual(self.seeks[-1], 1000, "◀ goes to the previous key")
        diamond = self.section(self.transform).diamonds["opacity"]
        self.assertEqual(diamond.text(), "\u25c6", "A key at the playhead shows a filled diamond")
        diamond.click()
        self.assertEqual([key.time_ms for key in self.effects()[0].keyframes["opacity"]], [0, 2000],
                         "◆ on a key removes it")
        self.assertEqual(self.steps(), 1)
        self.section(self.transform).diamonds["opacity"].click()
        self.assertEqual([key.time_ms for key in self.effects()[0].keyframes["opacity"]], [0, 1000, 2000],
                         "◇ adds a key at the playhead")
        self.assertEqual(self.steps(), 2)
        self.section(self.transform).diamonds["x"].click()
        self.assertEqual([key.time_ms for key in self.effects()[0].keyframes["x"]], [1000],
                         "◇ on a property without keys starts its animation")
        self.assertTrue(self.lane("x").isVisibleTo(self.panel))

    def test_right_click_easing_uses_the_keyframe_command(self):
        lane = self.lane()
        first, middle, last = lane.keys
        enabled = lambda key: {action.data(): action.isEnabled() for action in lane.key_menu(key).actions()
                               if action.data()}
        self.assertEqual(enabled(first), {"ease_in": False, "ease_out": True, "easy_ease": True, "linear": True,
                                          "hold": True, "delete": True})
        self.assertFalse(enabled(last)["ease_out"], "The last key has no stretch after it")
        self.assertTrue(enabled(last)["ease_in"])
        action = next(action for action in lane.key_menu(middle).actions() if action.data() == "ease_out")
        action.trigger()
        keys = self.effects()[0].keyframes["opacity"]
        self.assertEqual((keys[1].interpolation, keys[1].curve), ("cubic", [0.42, 0.0, 1.0, 1.0]))
        self.assertEqual(self.steps(), 1)
        self.panel.set_key_easing(self.transform, "opacity", 1000, "ease_in")
        keys = self.effects()[0].keyframes["opacity"]
        self.assertEqual((keys[0].interpolation, keys[0].curve), ("cubic", [0.0, 0.0, 0.58, 1.0]),
                         "Ease In shapes the stretch into the key: the key before it")
        self.panel.set_key_easing(self.transform, "opacity", 1000, "hold")
        self.assertEqual(self.effects()[0].keyframes["opacity"][1].interpolation, "hold")
        self.assertEqual([key.value for key in self.effects()[0].keyframes["opacity"]], [0.0, 1.0, 0.5])
        self.assertEqual(self.steps(), 3, "One undo step each")
        delete = next(action for action in self.lane().key_menu(self.lane().keys[2]).actions()
                      if action.data() == "delete")
        self.lane().keySelected.emit(2000)
        delete.trigger()
        self.assertEqual([key.time_ms for key in self.effects()[0].keyframes["opacity"]], [0, 1000])


if __name__ == "__main__":
    unittest.main()
