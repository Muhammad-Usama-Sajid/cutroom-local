"""The Effects & Presets panel (UI_GAP_LIST row 20): a searchable tree of favourites, your presets, video effects by
family, transitions and sound clean-ups; double-click puts an item on every selected clip as ONE undo step, a drop
on a timeline clip puts it on that clip, right-click stars it (remembered in the data folder)."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import QApplication

import command_catalog
import command_layer
from command_fixtures import basic
import effects_browser
from effects_browser import EFFECT_MIME, EffectsBrowser, Favourites, catalogue, commands_for, flat_entries
from effects_panel import EFFECT_NAMES
from preset_store import PresetStore
from sound_panel import PRESETS as SOUND_PRESETS
import timeline_widget
from timeline_widget import TimelineWidget
from transitions import KINDS


def run_group(editor, label, commands):
    """As the window's _run_panel_commands: every command inside one group."""
    with command_layer.group(editor, label):
        for command_id, args in commands:
            command_layer.run(editor, command_id, dict(args), source_name="ui")


class CatalogueAndCommandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        command_catalog.install_commands()

    def setUp(self):
        self.editor, self.refs = basic()
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_effects_browser_")
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def test_every_item_has_a_tooltip_and_every_effect_transition_and_sound_preset_is_listed(self):
        everything = flat_entries(catalogue())
        for kind in EFFECT_NAMES:
            self.assertIn(f"effect:{kind}", everything)
        for kind in KINDS:
            self.assertIn(f"transition:{kind}", everything)
        for name in SOUND_PRESETS:
            self.assertIn(f"sound:{name}", everything)
        for key, (name, tip) in everything.items():
            with self.subTest(key=key):
                self.assertTrue(name)
                self.assertGreater(len(tip), 15, "Each item's tooltip says what it does")

    def test_an_effect_goes_on_every_selected_picture_clip_as_one_undo_step(self):
        ids = [self.refs["v1a"], self.refs["v1b"], self.refs["a1clip"]]  # The music clip is not a picture.
        label, commands = commands_for(self.editor.project, "effect:blur", ids)
        self.assertEqual(label, "Add Gaussian Blur")
        self.assertEqual(commands, [("effect.add", {"clip_id": self.refs["v1a"], "kind": "blur"}),
                                    ("effect.add", {"clip_id": self.refs["v1b"], "kind": "blur"})])
        run_group(self.editor, label, commands)
        kinds = lambda name: [e.kind for e in self.editor.project.clip(self.refs[name]).effects]  # noqa: E731
        self.assertIn("blur", kinds("v1a"))
        self.assertIn("blur", kinds("v1b"))
        self.editor.undo()  # ONE undo takes both away.
        self.assertNotIn("blur", kinds("v1a"))
        self.assertNotIn("blur", kinds("v1b"))

    def test_items_that_suit_no_selected_clip_are_refused_in_plain_words(self):
        with self.assertRaisesRegex(ValueError, "video track"):
            commands_for(self.editor.project, "effect:blur", [self.refs["a1clip"]])
        with self.assertRaisesRegex(ValueError, "Select one or more clips"):
            commands_for(self.editor.project, "effect:blur", [])
        with self.assertRaisesRegex(ValueError, "plays sound"):
            commands_for(self.editor.project, "sound:Clean voice", [self.refs["title"]])
        with self.assertRaisesRegex(ValueError, "at a cut"):
            commands_for(self.editor.project, "transition:cross_dissolve", [self.refs["title"]])
        with self.assertRaisesRegex(ValueError, "no longer"):
            commands_for(self.editor.project, "preset:gone-1234", [self.refs["v1a"]])
        with self.assertRaisesRegex(ValueError, "not known"):
            commands_for(self.editor.project, "effect:no_such_effect", [self.refs["v1a"]])

    def test_a_transition_goes_at_the_cut_once_even_when_both_of_its_clips_are_selected(self):
        ids = [self.refs["v1a"], self.refs["v1b"]]
        label, commands = commands_for(self.editor.project, "transition:cross_dissolve", ids, playhead_ms=9000)
        self.assertEqual(label, "Add Cross Dissolve")
        self.assertEqual(commands, [("transition.add", {
            "outgoing_id": self.refs["v1a"], "incoming_id": self.refs["v1b"], "kind": "cross_dissolve",
            "duration_ms": 1000, "alignment": "center"})])
        before = self.editor.project.to_dict()
        run_group(self.editor, label, commands)
        self.assertNotEqual(self.editor.project.to_dict(), before)
        self.editor.undo()
        self.assertEqual(self.editor.project.to_dict(), before)

    def test_a_sound_preset_cleans_the_clips_with_sound_and_keeps_their_other_values(self):
        music = self.refs["a1clip"]
        self.editor.set_clip_audio_processing(music, {"noise_floor_db": -50, "denoise_db": 30, "low_db": 2})
        label, commands = commands_for(self.editor.project, "sound:Clean voice",
                                       [music, self.refs["title"]])  # The title has no sound: left out.
        self.assertEqual(label, "Clean voice")
        self.assertEqual([args["clip_id"] for _command, args in commands], [music])
        run_group(self.editor, label, commands)
        values = self.editor.project.clip(music).audio_processing
        self.assertEqual(values["noise_floor_db"], -50, "The measured noise level stays")
        self.assertEqual(values["low_db"], 2, "Bass stays")
        for key, value in SOUND_PRESETS["Clean voice"].items():
            self.assertEqual(values[key], value)
        with self.assertRaisesRegex(ValueError, "already use"):
            commands_for(self.editor.project, "sound:Clean voice", [music])

    def test_my_presets_and_saved_transition_templates_apply_through_their_commands(self):
        store = PresetStore(self.root / "presets")
        effect_id = store.save_preset("effect", "Warm look", {"kind": "color", "params": {"temperature": 0.4},
                                                              "keyframes": {}})
        presets = store.list_presets()
        listed = flat_entries(catalogue(presets))
        self.assertEqual(listed[f"preset:{effect_id}"][0], "Warm look")
        label, commands = commands_for(self.editor.project, f"preset:{effect_id}",
                                       [self.refs["v1a"], self.refs["v1b"]], presets=presets)
        self.assertEqual([command for command, _args in commands], ["effect.apply_preset"] * 2)
        run_group(self.editor, label, commands)
        last = self.editor.project.clip(self.refs["v1b"]).effects[-1]
        self.assertEqual((last.kind, last.params["temperature"]), ("color", 0.4))
        template = mock.Mock(id="tpl-1234", kind="transition", payload={"style": "fade_in"})
        template.name = "Soft in"
        label, commands = commands_for(self.editor.project, "template:tpl-1234", [self.refs["v1b"]],
                                       presets=[template])
        self.assertEqual(commands, [("transition.apply_template", {"clip_id": self.refs["v1b"],
                                                                   "payload": {"style": "fade_in"}})])

    def test_favourites_are_remembered_in_their_file_and_a_damaged_file_starts_empty(self):
        path = self.root / "data" / effects_browser.FAVOURITES_FILE
        favourites = Favourites(path)
        favourites.add("effect:blur")
        favourites.add("sound:Clean voice")
        favourites.add("effect:blur")
        self.assertEqual(Favourites(path).keys(), ["effect:blur", "sound:Clean voice"])
        favourites.remove("effect:blur")
        self.assertEqual(Favourites(path).keys(), ["sound:Clean voice"])
        path.write_text("{not json", encoding="utf-8")
        self.assertEqual(Favourites(path).keys(), [])

    def test_the_drag_format_is_the_same_text_in_the_panel_and_the_timeline(self):
        self.assertEqual(effects_browser.EFFECT_MIME, timeline_widget.EFFECT_MIME)


class BrowserWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_effects_browser_")
        self.path = Path(self.temporary.name) / effects_browser.FAVOURITES_FILE
        self.panel = EffectsBrowser(Favourites(self.path))
        self.panel.resize(320, 700)
        self.panel.show()
        self.app.processEvents()

    def tearDown(self):
        self.panel.close()
        self.panel.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def test_the_tree_has_its_five_sections_with_tooltips(self):
        titles = [self.panel.tree.topLevelItem(i).text(0) for i in range(self.panel.tree.topLevelItemCount())]
        self.assertEqual(titles, ["Favourites", "My presets", "Packages", "Video effects", "Transitions",
                                  "Sound effects"])  # Packages: effect packages (effect_packages.py).
        blur = self.panel.item("effect:blur")
        self.assertEqual(blur.parent().text(0), "Looks", "Video effects are grouped by family")
        self.assertIn("Softens", blur.toolTip(0))

    def test_search_shows_only_the_matching_items_and_their_sections(self):
        self.panel.search.setText("noise")
        shown = self.panel.visible_keys()
        self.assertIn("effect:denoise", shown)
        self.assertIn("sound:Noisy room", shown, "The search reads the tooltips too")
        self.assertNotIn("effect:blur", shown)
        self.assertTrue(self.panel.sections["transitions"].isHidden(), "A section without a match hides")
        self.panel.search.setText("")
        self.assertIn("effect:blur", self.panel.visible_keys())

    def test_double_click_asks_to_apply_the_item(self):
        asked = []
        self.panel.applyRequested.connect(asked.append)
        item = self.panel.item("transition:dip_to_black")
        self.panel.tree.itemDoubleClicked.emit(item, 0)
        self.panel.tree.itemDoubleClicked.emit(self.panel.sections["video"], 0)  # A section applies nothing.
        self.assertEqual(asked, ["transition:dip_to_black"])

    def test_favourites_add_and_remove_from_the_right_click_menu_words(self):
        self.assertEqual(self.panel.favourite_actions("effect:vignette"), ["Add to Favourites"])
        self.panel.set_favourite("effect:vignette", True)
        self.assertIsNotNone(self.panel.item("effect:vignette", "favourites"))
        self.assertEqual(self.panel.favourite_actions("effect:vignette"), ["Remove from Favourites"])
        self.assertEqual(Favourites(self.path).keys(), ["effect:vignette"], "Remembered in the data folder")
        again = EffectsBrowser(Favourites(self.path))  # The next session shows it too.
        try:
            self.assertIsNotNone(again.item("effect:vignette", "favourites"))
        finally:
            again.deleteLater()
        self.panel.set_favourite("effect:vignette", False)
        self.assertIsNone(self.panel.item("effect:vignette", "favourites"))

    def test_an_item_drags_out_with_its_key_and_a_section_does_not(self):
        data = self.panel.tree.mimeData([self.panel.item("effect:glow")])
        self.assertEqual(bytes(data.data(EFFECT_MIME)).decode(), "effect:glow")
        self.assertIsNone(self.panel.tree.mimeData([self.panel.sections["video"]]))
        self.assertFalse(self.panel.sections["video"].flags() & Qt.ItemFlag.ItemIsDragEnabled)

    def test_saved_presets_show_under_my_presets(self):
        preset = mock.Mock(id="abcd-1", kind="effect", payload={"kind": "blur"})
        preset.name = "Soft background"
        self.panel.set_presets([preset])
        item = self.panel.item("preset:abcd-1", "presets")
        self.assertEqual(item.text(0), "Soft background")
        self.assertIn("Gaussian Blur", item.toolTip(0))


class TimelineDropTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_an_item_dropped_on_a_clip_names_that_clip(self):
        editor, refs = basic()
        timeline = TimelineWidget()
        timeline.resize(1000, 380)
        timeline.set_project(editor.project)
        timeline.show()
        self.app.processEvents()
        dropped = []
        timeline.effectDropped.connect(lambda clip_id, key: dropped.append((clip_id, key)))
        mime = QMimeData()
        mime.setData(EFFECT_MIME, b"effect:vignette")
        try:
            point = timeline._clip_rect(editor.project.clip(refs["v1b"])).center().toPoint()
            for event_type in (QDragEnterEvent, QDragMoveEvent):
                event = event_type(point, Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                                   Qt.KeyboardModifier.NoModifier)
                QApplication.sendEvent(timeline.viewport(), event)
                self.assertTrue(event.isAccepted())
            drop = QDropEvent(QPointF(point), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                              Qt.KeyboardModifier.NoModifier)
            QApplication.sendEvent(timeline.viewport(), drop)
            self.assertEqual(dropped, [(refs["v1b"], "effect:vignette")])
            empty = QPoint(timeline.HEADER_WIDTH + 5, timeline.viewport().height() - 4)  # Below every track.
            miss = QDropEvent(QPointF(empty), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                              Qt.KeyboardModifier.NoModifier)
            QApplication.sendEvent(timeline.viewport(), miss)
            self.assertFalse(miss.isAccepted())
            self.assertEqual(len(dropped), 1, "Nothing is applied off a clip")
        finally:
            timeline.close()
            timeline.deleteLater()
            self.app.processEvents()


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_effects_window_")
        from main_window import MainWindow
        self.window = MainWindow(data_dir=Path(self.temporary.name) / "appdata", offer_recovery=False)
        self.window._error = mock.Mock()
        self.window.resize(1400, 860)
        self.window.show()
        editor, self.refs = basic()
        self.window.editor.reset(editor.project, saved=True)
        self.window._refresh()
        self.app.processEvents()

    def tearDown(self):
        self.window.live_playback.stop()
        self.window.live_preview.stop()
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def kinds(self, name):
        return [effect.kind for effect in self.window.editor.project.clip(self.refs[name]).effects]

    def test_the_effects_workspace_shows_the_panel_and_the_window_menu_lists_it(self):
        self.window.switch_workspace("Effects")
        self.app.processEvents()
        dock = self.window.workspaces.dock("effects_browser")
        self.assertFalse(dock.isHidden())
        self.assertIsInstance(self.window.effects_browser_panel, EffectsBrowser)
        texts = [action.text() for action in self.window.window_menu.actions()]
        self.assertIn("Effects & Presets", texts)
        self.window.switch_workspace("Editing")
        self.app.processEvents()
        self.assertTrue(dock.isHidden(), "Editing does not show it")

    def test_double_click_puts_it_on_every_selected_clip_and_one_undo_takes_it_back(self):
        with mock.patch.object(self.window, "_selected_clip_ids", return_value=[self.refs["v1a"], self.refs["v1b"]]):
            self.window.effects_browser_panel.applyRequested.emit("effect:vignette")
        self.assertIn("vignette", self.kinds("v1a"))
        self.assertIn("vignette", self.kinds("v1b"))
        self.window.editor.undo()
        self.assertNotIn("vignette", self.kinds("v1a"))
        self.assertNotIn("vignette", self.kinds("v1b"))

    def test_a_drop_on_a_timeline_clip_puts_it_on_that_clip_only(self):
        self.window.timeline.effectDropped.emit(self.refs["v1b"], "effect:glow")
        self.assertIn("glow", self.kinds("v1b"))
        self.assertNotIn("glow", self.kinds("v1a"))

    def test_an_item_that_suits_no_clip_says_so_in_the_status_bar_and_changes_nothing(self):
        revision = self.window.editor.revision
        self.assertFalse(self.window.apply_browser_item("effect:blur", [self.refs["a1clip"]]))
        self.assertEqual(self.window.editor.revision, revision)
        self.assertIn("video track", self.window.statusBar().currentMessage())
        self.window._error.assert_not_called()


if __name__ == "__main__":
    unittest.main()
