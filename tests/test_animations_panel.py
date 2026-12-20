"""The Animations panel (OWNER_REQUESTS 118: "these reusable pieces must have an option in the window"): every ready
piece read from the code, search, one click inserts at the playhead as one undo step, the Settings form changes the
placed piece (still one undo step), protected parts refused with the command's words, favourites, My templates
(saved and renamed), thumbnails cached, and the window's menu, toolbar and Window entries."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import animations_panel
from animations_panel import ALL, FAVOURITES, MINE, MORE, AnimationsPanel, AnimationTemplates
import broll
import command_catalog
import fonts
import motion_assets
import motion_overlay
import overlay_renderer
from project import Editor, Project
import reference_match

_SAVED = []


def setUpModule():
    _SAVED.append(fonts.state())


def tearDownModule():
    overlay_renderer.clear_frame_cache()
    fonts.restore(_SAVED.pop())  # Qt's font list as this module found it (the leak guard counts it).


def overlay_clips(editor) -> list:
    return [clip for clip in editor.project.clips
            if getattr(editor.project.source(clip.source_id).graphic, "kind", "") == "motion_overlay"]


class PanelCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-animations-panel-"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.folder, ignore_errors=True)

    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="case-", dir=self.folder))
        self.editor = Editor(Project.new("Animations"))
        self.editor.set_sequence_settings(width=1080, height=1920, fps=30)
        self.editor.motion_asset_library = motion_assets.fixture_library(self.work / "assets")
        self.playhead = 1500
        self.panel = AnimationsPanel(editor=lambda: self.editor, playhead=lambda: self.playhead,
                                     data_dir=self.work / "data", cache_dir=self.work / "cache")

    def tearDown(self):
        import shiboken6
        self.panel.close()
        self.app.processEvents()
        # Deleted now and the reference dropped: unittest keeps every test case alive to the end, and a stand-alone
        # panel's wrapper left for Python's exit made the process crash there (17 Nov 2026; inside the window, as in
        # the app, the panel goes with the window).
        shiboken6.delete(self.panel)
        self.panel = None
        overlay_renderer.clear_frame_cache()

    def select(self, key: str) -> None:
        self.panel.grid.setCurrentItem(self.panel._items[key])


class TimelineGoneTests(PanelCase):
    def test_the_grid_still_works_after_the_timeline_is_deleted(self):
        """A closed window can delete its timeline before this panel; the grid's events must not raise (17 Nov 2026:
        a RuntimeError looped and broke two window tests)."""
        import shiboken6
        from PySide6.QtCore import QEvent
        from timeline_widget import TimelineWidget
        timeline = TimelineWidget()
        self.panel.attach_timeline(timeline)
        shiboken6.delete(timeline)
        QApplication.sendEvent(self.panel.grid.viewport(), QEvent(QEvent.Type.Enter))  # Raised on the old code.
        self.assertTrue(shiboken6.isValid(self.panel.grid))


class ExitTests(unittest.TestCase):
    def test_a_live_panel_is_deleted_before_qt_shuts_down(self):
        """17 Nov 2026: a shown window with this panel, never deleted, crashed Python's exit (an access violation in
        about 3 runs of 4; test_docking_workspaces). The atexit handler deletes every live panel first."""
        import shiboken6
        app = QApplication.instance() or QApplication([])
        editor = Editor(Project.new("Exit"))
        with tempfile.TemporaryDirectory(prefix="cutroom-animations-exit-") as folder:
            panel = AnimationsPanel(editor=lambda: editor, playhead=lambda: 0, data_dir=Path(folder) / "d",
                                    cache_dir=Path(folder) / "c")
            panel.show()
            app.processEvents()
            self.assertIn(panel, animations_panel._LIVE_PANELS)
            animations_panel._before_exit()  # What atexit runs before PySide's own shutdown.
            self.assertFalse(shiboken6.isValid(panel), "deleted while Python still runs")
            self.assertEqual(panel._pictures, {})


class ListingTests(PanelCase):
    def test_every_kind_of_piece_is_listed_from_the_code(self):
        keys = set(self.panel.keys())
        for preset in motion_overlay.PRESETS:
            self.assertIn(f"overlay:{preset}", keys)
        for moment in reference_match.MOMENTS:
            self.assertIn(f"moment:{moment}", keys)
        self.assertIn("speaker:speaker_circle", keys)
        layouts = [entry["id"] for entry in command_catalog.ENTRIES if entry["id"].startswith("layout.")
                   and entry["id"] != "layout.speaker"]
        for command_id in layouts:
            self.assertIn(f"layout:{command_id}", keys)
        piece = self.panel.piece("overlay:pill_label")
        self.assertEqual((piece.name, piece.category), ("Pill label", "Cards"))
        self.assertIn("pill", piece.card["what"].lower())
        self.assertTrue(self.panel.piece("moment:value_ring").card.get("use_cases"), "The moment's own card")

    def test_a_new_preset_appears_without_a_code_change(self):
        self.assertNotIn("overlay:fake_shine", self.panel.keys())
        with mock.patch.dict(motion_overlay.PRESETS, {"fake_shine": "A fake shine across the words."}):
            self.panel.refresh()
            self.assertIn("overlay:fake_shine", self.panel.keys())
            piece = self.panel.piece("overlay:fake_shine")
            self.assertEqual((piece.name, piece.category, piece.about),
                             ("Fake shine", MORE, "A fake shine across the words."))
            self.assertIn(MORE, self.panel.category_names())

    def test_library_titles_and_templates_and_islamic_pieces(self):
        title = mock.Mock(id="t1", payload={"project": {}})
        title.name = "Gold title"
        panel = AnimationsPanel(editor=lambda: self.editor, library=lambda: (
            [title], [{"id": "abc123", "name": "Name strip", "use_when": "A name.", "parameters": [
                {"key": "name", "kind": "text", "label": "Name", "default": "Amina"}]}]))
        try:
            self.assertEqual(panel.piece("title:t1").command, "title.insert_motion")
            self.assertEqual(panel.piece("template:abc123").category, "Templates")
            fields = animations_panel.fields_for(panel.piece("template:abc123"))
            self.assertEqual([item.name for item in fields][:1], ["name"])
            self.assertNotIn("Islamic", panel.category_names(), "Islamic pieces only in an Islamic video")
            self.editor.project.islamic_video = "on"
            panel.refresh()
            self.assertIn("Islamic", panel.category_names())
        finally:
            panel.deleteLater()


class SearchTests(PanelCase):
    def test_search_and_categories_filter_the_tiles(self):
        shown = set(self.panel.keys(visible=True))
        self.assertIn("overlay:pill_label", shown)
        self.panel.search.setText("price")
        shown = set(self.panel.keys(visible=True))
        self.assertIn("overlay:price_tag", shown)
        self.assertNotIn("overlay:pill_label", shown)
        self.assertEqual(self.panel.count.text(), f"{len(shown)} pieces")
        self.panel.search.setText("")
        self.panel.set_category("Numbers")
        shown = set(self.panel.keys(visible=True))
        self.assertIn("overlay:stat_card", shown)
        self.assertNotIn("overlay:pill_label", shown)
        self.panel.set_category(ALL)
        self.assertIn("overlay:pill_label", self.panel.keys(visible=True))


class InsertTests(PanelCase):
    def test_a_click_inserts_the_piece_at_the_playhead_as_one_undo_step(self):
        steps = len(self.editor._undo_labels)
        result = self.panel.insert("overlay:pill_label")
        self.assertIsNotNone(result, self.panel.message.text())
        self.assertEqual(len(self.editor._undo_labels), steps + 1)
        (clip,) = overlay_clips(self.editor)
        self.assertEqual((clip.start_ms, clip.duration_ms), (1500, 3000))
        self.assertIn("Patience", self.editor.project.source(clip.source_id).name)
        self.editor.undo()
        self.assertEqual(overlay_clips(self.editor), [])

    def test_pieces_are_shown_and_placed_in_the_premium_look_unless_the_project_has_its_own(self):
        piece = self.panel.piece("overlay:pill_label")
        self.assertEqual(piece.args["look"], "glass_blue")
        self.assertEqual(self.panel.piece("speaker:speaker_circle").args["look"], "glass_blue")
        self.assertNotIn("look", self.panel.piece("moment:value_ring").args, "A moment takes no look")
        self.select("overlay:pill_label")
        self.assertEqual(self.panel.form.values()["look"], ("arg", "glass_blue"), "The form starts on it")
        blue = animations_panel.thumb_digest(piece, piece.args)
        self.assertNotEqual(blue, animations_panel.thumb_digest(piece, {**piece.args, "look": "clean_cards"}),
                            "A thumbnail of another look is never reused")
        self.assertEqual(self.panel.insert("overlay:pill_label")["look"], "glass_blue")
        self.editor.project.motion_look = "warm_orange"
        self.panel.refresh()
        self.assertEqual(self.panel.piece("overlay:pill_label").args["look"], "warm_orange")

    def test_a_moment_and_a_speaker_layout_without_a_clip(self):
        self.assertIsNotNone(self.panel.insert("moment:value_ring", at_ms=4000), self.panel.message.text())
        self.assertEqual([clip.start_ms for clip in overlay_clips(self.editor)], [4000])
        self.assertIsNone(self.panel.insert("speaker:speaker_circle"))
        self.assertIn("speaker's video clip", self.panel.message.text())

    def test_the_form_changes_the_placed_piece_in_one_undo_step(self):
        self.select("overlay:pill_label")
        steps = len(self.editor._undo_labels)
        self.panel.insert("overlay:pill_label", use_form=True)
        self.assertTrue(self.panel.apply_button.isEnabled())
        self.panel.form.set_value("items", ["Sabr", "Shukr"])
        self.panel.form.set_value("duration_ms", 2.0)
        self.assertIsNotNone(self.panel.apply_changes(), self.panel.message.text())
        self.assertEqual(len(self.editor._undo_labels), steps + 1, "Still one undo step")
        (clip,) = overlay_clips(self.editor)
        self.assertEqual((clip.start_ms, clip.duration_ms), (1500, 2000))
        self.assertIn("Sabr", self.editor.project.source(clip.source_id).name)
        # Another change came after it: the placed piece is replaced in one step of its own.
        self.editor.add_marker(500, "Hook")
        self.panel.form.set_value("items", ["Dua"])
        self.assertIsNotNone(self.panel.apply_changes(), self.panel.message.text())
        (clip,) = overlay_clips(self.editor)
        self.assertIn("Dua", self.editor.project.source(clip.source_id).name)
        self.editor.undo()
        (clip,) = overlay_clips(self.editor)
        self.assertIn("Sabr", self.editor.project.source(clip.source_id).name)

    def test_a_protected_part_is_refused_with_the_commands_own_words(self):
        with mock.patch.object(broll, "protected_spans", return_value=[(0, 10_000)]):
            self.assertIsNone(self.panel.insert("overlay:stat_card"))
        self.assertIn("protected part", self.panel.message.text())
        self.assertEqual(overlay_clips(self.editor), [])


class LibraryTests(PanelCase):
    def test_save_as_my_template_then_rename_it(self):
        self.select("overlay:text_pop")
        self.panel.form.set_value("text", "صبر کا پھل")
        ident = self.panel.save_as_template("My Urdu pop")
        path = self.work / "data" / "animation_templates.json"
        saved = json.loads(path.read_text(encoding="utf-8"))["templates"]
        self.assertEqual([(item["name"], item["piece"], item["args"]["text"]) for item in saved],
                         [("My Urdu pop", "overlay:text_pop", "صبر کا پھل")])
        key = f"mine:{ident}"
        self.assertEqual(self.panel.piece(key).category, MINE)
        self.assertIn(key, self.panel.keys(visible=True), "My templates is shown after saving")
        self.panel.rename_template(key, "Sabr pop")
        self.assertEqual(self.panel.piece(key).name, "Sabr pop")
        self.assertEqual([item["name"] for item in AnimationTemplates(path).list()], ["Sabr pop"])
        self.assertIsNotNone(self.panel.insert(key, at_ms=0), self.panel.message.text())
        (clip,) = overlay_clips(self.editor)
        self.assertIn("صبر", self.editor.project.source(clip.source_id).name)
        with self.assertRaises(ValueError):
            AnimationTemplates(path).rename(ident, "  ")

    def test_favourites(self):
        self.assertTrue(self.panel.toggle_favourite("overlay:bar_chart"))
        self.panel.set_category(FAVOURITES)
        self.assertEqual(self.panel.keys(visible=True), ["overlay:bar_chart"])
        again = AnimationsPanel(editor=lambda: self.editor, data_dir=self.work / "data")
        try:
            self.assertIn("overlay:bar_chart", again.favourites)
        finally:
            again.deleteLater()

    def test_a_thumbnail_is_drawn_from_the_plan_and_cached(self):
        picture = self.panel.make_thumbnail("overlay:pill_label")
        image = picture.toImage()
        self.assertEqual((image.width(), image.height()), (animations_panel.TILE_SIDE,) * 2)
        colours = {image.pixel(x, y) for x in range(0, image.width(), 4) for y in range(0, image.height(), 4)}
        self.assertGreater(len(colours), 40, "The pills are drawn, not an empty tile")
        self.assertEqual(len(list((self.work / "cache").glob("*.png"))), 1)


class WindowTests(unittest.TestCase):
    def test_the_window_has_the_panel_its_menu_entry_and_the_graphics_workspace_tab(self):
        from main_window import MainWindow
        from ui_command_catalog import UI_COMMANDS
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix="cutroom-animations-window-") as folder:
            window = MainWindow(data_dir=Path(folder) / "appdata", offer_recovery=False)
            try:
                window._error = mock.Mock()
                self.assertIn("animations", window.workspaces.docks)
                ids = {command_id for command_id, _action, _scope in window._command_actions}
                self.assertIn("animations", ids)
                self.assertIn("animations", UI_COMMANDS)
                self.assertIn("panel_animations", UI_COMMANDS)
                picture = next(action.menu() for action in window.menuBar().actions()
                               if action.text() == "Picture and Motion")
                self.assertIs(picture.actions()[0], window.animations_action, "First in Picture and Motion")
                window.animations_action.trigger()
                app.processEvents()
                panel = window.workspaces.built("animations")
                self.assertIsInstance(panel, AnimationsPanel)
                self.assertFalse(window.workspaces.dock("animations").isHidden())
                window.switch_workspace("Graphics")
                app.processEvents()
                graphics = window.tabifiedDockWidgets(window.workspaces.dock("text"))
                self.assertIn(window.workspaces.dock("animations"), graphics, "A tab beside Text in Graphics")
                window._playhead_ms = 0
                self.assertIsNotNone(panel.insert("overlay:pill_label"), panel.message.text())
                self.assertEqual(len(overlay_clips(window.editor)), 1)
            finally:
                window.live_playback.stop()
                window.live_preview.stop()
                window.editor.mark_saved()
                window.close()
                app.processEvents()
                import shiboken6
                # Deleted now: deleteLater is never run outside an event loop, and the window left for Python's
                # exit crashed the process there (access violation, 17 Nov 2026).
                shiboken6.delete(window)


if __name__ == "__main__":
    unittest.main()
