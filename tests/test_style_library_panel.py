"""The Style Library panel (style_library_panel.py, wave 2 of decision 84): the owner's styles as a poster grid with a
filter, the preview on a click, "Use for the next edit" reaching the edit design, "Make a story" through the edit's
own story flow (faked) placed in one undo step, and the clone's closest style. A small fake library of three styles
with tiny posters made here - never the owner's folder."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog  # noqa: E402

import agent_runtime  # noqa: E402
import command_fixtures  # noqa: E402
import edit_design  # noqa: E402
from project import Editor  # noqa: E402
import story_maker  # noqa: E402
import style_library  # noqa: E402
import style_library_panel  # noqa: E402
from style_library_panel import StyleLibraryPanel  # noqa: E402

STYLES = (("01-red", "red", "01", "Red Slam", "Kinetic Type", "720x1280", "#c83020", {}),
          ("02-green", "green", "02", "Green Desk", "Edit Overlay", "720x1280", "#30b040", {"footage": True}),
          ("03-blue", "blue", "03", "Blue World", "3D", "1280x720", "#2040c0", {"three": True}))


def write_library(root: Path) -> Path:
    library = root / "library"
    for key, style_id, num, name, family, canvas, colour, extra in STYLES:
        folder = library / key
        folder.mkdir(parents=True)
        card = {"id": style_id, "num": num, "name": name, "family": family, "canvas": canvas,
                "look": f"The {name} look: {style_id} shapes.", "how": f"How {name} explains.", **extra}
        (folder / "style-card.json").write_text(json.dumps(card), encoding="utf-8")
        (folder / "reference-source.html").write_text("<canvas></canvas>", encoding="utf-8")
        width, height = (int(value) // 40 for value in canvas.split("x"))
        poster = QImage(width, height, QImage.Format.Format_RGB32)
        poster.fill(QColor(colour))
        poster.save(str(folder / "poster.jpg"), "JPG")
    (library / "01-red" / "preview.mp4").write_bytes(b"not played in the test")
    return library


def wait(app, done, seconds: float = 20.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if done():
            return True
        time.sleep(0.02)
    return False


class PanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="cutroom-style-panel-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.library = write_library(self.root)
        for patcher in (mock.patch.dict(style_library._DATA, {"dir": self.root / "data"}),
                        mock.patch.dict(style_library._NEXT, {"style": "", "storyboard": False}),
                        mock.patch.dict(os.environ, {style_library.ENV_LIBRARY: str(self.library)}),
                        mock.patch.object(style_library, "OWN_STYLES", self.root / "no-own-styles")):
            patcher.start()
            self.addCleanup(patcher.stop)
        editor, _refs = command_fixtures.basic()
        self.editor = Editor(editor.project)

    def panel(self, folder=None) -> StyleLibraryPanel:
        panel = StyleLibraryPanel(folder=self.library if folder is None else folder, editor=self.editor)
        self.addCleanup(lambda: (panel.shutdown(), panel.deleteLater(), self.app.processEvents()))
        return panel

    def test_the_grid_lists_the_styles_with_their_posters_and_badges(self):
        panel = self.panel()
        self.assertEqual(panel.visible_keys(), ["01-red", "02-green", "03-blue"])
        self.assertEqual(panel.grid.item(1).text(), "Green Desk\nEdit Overlay")
        self.assertEqual(len(panel._pending), 3, "posters load after the panel shows, a few at a time")
        panel.load_all_posters()
        self.assertEqual(panel._pending, [])
        icon = panel.grid.item(0).icon().pixmap(style_library_panel.TILE).toImage()
        middle = icon.pixelColor(icon.width() // 2, icon.height() // 3)
        self.assertGreater(middle.red(), 150)  # The red poster, scaled into the tile
        self.assertLess(middle.green(), 90)
        cards = {card.key: card for card in panel.styles}
        self.assertEqual(style_library_panel.badges(cards["01-red"]), ["720x1280"])
        self.assertEqual(style_library_panel.badges(cards["02-green"]), ["720x1280", "FOOTAGE"])
        self.assertEqual(style_library_panel.badges(cards["03-blue"]), ["1280x720", "3D"])
        self.assertIs(style_library_panel.poster_pixmap(cards["01-red"]),
                      style_library_panel.poster_pixmap(cards["01-red"]), "cached in memory")
        self.assertEqual(panel.count_label.text(), "3 of 3 styles")
        self.assertTrue(panel.missing.isHidden())

    def test_the_filter_box_and_the_family_list(self):
        panel = self.panel()
        panel.filter_box.setText("green")
        self.assertEqual(panel.visible_keys(), ["02-green"])
        panel.filter_box.setText("blue shapes")  # Every word, in the name or the look
        self.assertEqual(panel.visible_keys(), ["03-blue"])
        panel.filter_box.setText("")
        self.assertEqual([panel.family_box.itemText(i) for i in range(panel.family_box.count())],
                         ["All families", "3D", "Edit Overlay", "Kinetic Type"])
        panel.family_box.setCurrentText("Kinetic Type")
        self.assertEqual(panel.visible_keys(), ["01-red"])
        self.assertEqual(panel.count_label.text(), "1 of 3 styles")

    def test_a_missing_folder_says_so_in_plain_words(self):
        panel = self.panel(self.root / "gone")
        self.assertFalse(panel.missing.isHidden())
        self.assertIn("Your Style Library folder was not found", panel.missing.text())
        self.assertEqual(panel.missing.button.text(), "Choose the Folder...")
        self.assertEqual(panel.grid.count(), 0)
        with mock.patch.object(QFileDialog, "getExistingDirectory", return_value=str(self.library)):
            panel.missing.button.click()
        self.assertEqual(panel.grid.count(), 3)
        self.assertTrue(panel.missing.isHidden())
        self.assertEqual(style_library.load_settings()["style_library_folder"], str(self.library))

    def test_a_click_shows_the_look_and_plays_the_preview(self):
        panel = self.panel()
        with mock.patch.object(StyleLibraryPanel, "_start_player") as play:
            panel.select("01-red")
            play.assert_called_once_with(self.library / "01-red" / "preview.mp4")
            self.assertEqual(panel.name_label.text(), "01 Red Slam")
            self.assertIn("The Red Slam look", panel.look_label.text())
            self.assertIn("How Red Slam explains", panel.how_label.text())
            panel.select("02-green")  # No preview: its poster stays
            play.assert_called_once()
        self.assertEqual(panel.preview_source, "")
        self.assertIn("drawn over your own video", panel.meta_label.text())

    def test_use_for_the_next_edit_reaches_the_design_request(self):
        panel = self.panel()
        panel.select("03-blue")  # A wide style: his choice wins over the video's shape
        panel.storyboard_box.setChecked(True)
        panel.use_button.click()
        self.assertEqual(style_library.next_style(), "03-blue")
        self.assertEqual(panel.next_label.text(), "The next Vidu edit uses: Blue World (storyboard first)")
        menu, ids = edit_design.story_menu(tall=True)
        self.assertEqual(ids, ["03-blue"])
        request = edit_design.request(SimpleNamespace(text="make it nice"), SimpleNamespace(text=lambda: "VIDEO"),
                                      stories=menu)
        self.assertIn("THE OWNER CHOSE THIS STYLE for this edit in the Style Library: name \"03-blue\"", request)
        self.assertEqual(edit_design.schema(stories=ids)["properties"]["story"]["properties"]["style"]["enum"],
                         ["", "03-blue"])
        answer = {"explain": "e", "style": "talking_head", "graphics": "light", "energy": "", "mood": "",
                  "captions": True, "colour": True, "voice_clean": True, "transitions": False, "animations": [],
                  "title": "", "motion_look": "", "story": {"style": "03-blue", "beats": []}}
        import auto_plan
        import edit_brief
        with mock.patch.object(edit_brief, "STYLE_IDS", ("talking_head",)), \
                mock.patch.object(auto_plan, "ask", return_value=answer):
            design = edit_design.ask(object(), SimpleNamespace(text="make it nice"),
                                     SimpleNamespace(text=lambda: "VIDEO", kind="talk"), stories=(menu, ids))
        self.assertEqual(design.story["style"], "03-blue")
        self.assertTrue(design.story["storyboard"], "the panel's storyboard choice goes with it")
        self.assertEqual(style_library.next_style(), "", "used up by the edit that took it")
        self.assertEqual(edit_design.story_menu(tall=True)[1], ["01-red", "02-green"])
        panel.select("01-red")
        panel.use_button.click()
        panel.clear_next.click()
        self.assertEqual(style_library.next_style(), "")
        self.assertEqual(panel.next_label.text(), "The next Vidu edit chooses its style itself.")

    def test_the_edit_flow_gets_the_storyboard_choice(self):
        design = SimpleNamespace(story={"style": "01-red", "beats": [], "storyboard": True})
        result = SimpleNamespace(duration_ms=3000, width=720, height=1280, fps=30)
        made = {}
        with mock.patch.object(agent_runtime, "_story_card", return_value=SimpleNamespace(id="red")), \
                mock.patch.object(story_maker, "timeline_words", return_value=[]), \
                mock.patch.object(story_maker, "render_footage", return_value=self.root / "f.mp4"), \
                mock.patch("broll.protected_spans", return_value=[]), \
                mock.patch.object(agent_runtime, "_story_folder", return_value=self.root), \
                mock.patch("story_render.missing", return_value=""), \
                mock.patch.object(story_maker, "make_story", side_effect=lambda *a, **k: made.update(k)):
            agent_runtime.make_story(object(), result, design, SimpleNamespace(cold_open=None, removed=[]), None,
                                     SimpleNamespace(text=""), {}, islamic=False)
        self.assertTrue(made["storyboard"])

    def test_make_a_story_runs_the_edits_story_flow_and_places_it_in_one_undo_step(self):
        panel = self.panel()
        calls = []
        clips = [{"start_ms": 1000, "end_ms": 3000, "path": "C:/cutroom-fixture/story/beat-1.mp4",
                  "has_alpha": False, "words": "three steps"}]

        def fake_make_story(provider, result, design, compiled, brief, instruction, faces, **options):
            calls.append({"provider": provider, "design": design, "instruction": instruction.text,
                          "options": options, "result": result})
            options["progress"]("The storyboard (Claude's plan of the beats):\n1.0-3.0 s: \"three steps\"")
            return story_maker.Story("red", "Red Slam", clips=clips)
        provider = object()
        before_clips, before_tracks = len(self.editor.project.clips), len(self.editor.project.tracks)
        with mock.patch.object(agent_runtime, "make_story", side_effect=fake_make_story), \
                mock.patch.object(StyleLibraryPanel, "provider", return_value=provider), \
                mock.patch.object(StyleLibraryPanel, "_start_player"), \
                mock.patch.object(QInputDialog, "getText", return_value=("calm,  few graphics", True)):
            panel.select("01-red")
            panel.story_button.click()
            self.assertTrue(panel.cancel_button.isVisibleTo(panel))
            self.assertFalse(panel.story_button.isEnabled(), "one story at a time")
            self.assertTrue(wait(self.app, lambda: panel.job is None))
        call = calls[0]
        self.assertIs(call["provider"], provider)
        self.assertEqual(call["design"].story, {"style": "01-red", "beats": []})
        self.assertEqual(call["instruction"], "calm, few graphics")
        self.assertEqual(call["options"]["card"].key, "01-red")
        self.assertTrue(call["options"]["storyboard"], "a full-screen style plans its beats first")
        self.assertEqual(call["options"]["images"], [])
        self.assertIsNot(call["result"], self.editor.project, "made from a copy of the open sequence")
        self.assertTrue(any(line.startswith("The storyboard") for line in panel.lines))
        project = self.editor.project
        self.assertEqual(len(project.clips), before_clips + 1)
        story_track = next(track for track in project.tracks if track.name == "Story")
        placed = [clip for clip in project.clips if clip.track_id == story_track.id]
        self.assertEqual([(clip.start_ms, clip.duration_ms) for clip in placed], [(1000, 2000)])
        self.assertIn("on the timeline", panel.lines[-1])
        self.editor.undo()  # One undo step takes it all out
        self.assertEqual((len(self.editor.project.clips), len(self.editor.project.tracks)),
                         (before_clips, before_tracks))

    def test_a_failed_or_cancelled_story_adds_nothing(self):
        panel = self.panel()
        before = len(self.editor.project.clips)
        with mock.patch.object(agent_runtime, "make_story", side_effect=story_maker.StoryError("no page")), \
                mock.patch.object(StyleLibraryPanel, "provider", return_value=object()), \
                mock.patch.object(StyleLibraryPanel, "_start_player"):
            panel.select("02-green")
            self.assertTrue(panel.start(panel.selected(), words=""))
            self.assertTrue(wait(self.app, lambda: panel.job is None))
        self.assertEqual(panel.lines[-1], "The story was not made: no page")
        self.assertEqual(len(self.editor.project.clips), before)

    def test_clone_from_a_screenshot_builds_on_the_closest_or_the_chosen_style(self):
        panel = self.panel()
        shots = []
        for index, colour in enumerate(("#38b048", "#30a840", "#40b050", "#30b040", "#30b040")):
            shot = QImage(36, 64, QImage.Format.Format_RGB32)
            shot.fill(QColor(colour))
            path = self.root / f"shot-{index}.png"
            shot.save(str(path))
            shots.append(str(path))
        self.assertEqual(style_library_panel.closest_style(shots[:1], panel.styles).key, "02-green")
        with mock.patch.object(StyleLibraryPanel, "start") as start:
            panel.clone_from_screenshot(shots)  # Nothing selected: the closest poster
            card = start.call_args.args[0]
            self.assertEqual(card.key, "02-green")
            self.assertEqual(start.call_args.kwargs, {"images": shots[:4], "storyboard": True})
            self.assertIn("Only the first 4 pictures are used.", panel.lines)
            with mock.patch.object(StyleLibraryPanel, "_start_player"):
                panel.select("03-blue")
            panel.clone_from_screenshot(shots[:1])  # The style he picked
            self.assertEqual(start.call_args.args[0].key, "03-blue")
            with mock.patch.object(QFileDialog, "getOpenFileNames", return_value=([], "")):
                panel.clone_from_screenshot()  # Cancel: nothing
            self.assertEqual(start.call_count, 2)


class MenuTest(unittest.TestCase):
    """Auto Edit > Style Library (Nafay 3D)... and Clone from a Screenshot... in the real window."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        import main_window
        self.root = Path(tempfile.mkdtemp(prefix="cutroom-style-menu-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.library = write_library(self.root)
        for patcher in (mock.patch.dict(style_library._NEXT, {"style": "", "storyboard": False}),
                        mock.patch.dict(os.environ, {style_library.ENV_LIBRARY: str(self.library)}),
                        mock.patch.object(style_library, "OWN_STYLES", self.root / "no-own-styles")):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.window = main_window.MainWindow(data_dir=self.root / f"appdata-{uuid.uuid4().hex[:8]}",
                                             offer_recovery=False)
        self.addCleanup(self._close)
        self.window._error = mock.Mock()

    def _close(self):
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def test_the_menu_opens_the_panel_and_the_clone(self):
        from ui_command_catalog import UI_COMMANDS
        actions = {}
        for top in self.window.menuBar().actions():
            if top.text().replace("&", "") == "Auto Edit":
                actions = {item.text(): item for item in top.menu().actions()}
        library, clone = actions["Style Library (Nafay 3D)..."], actions["Clone from a Screenshot..."]
        self.assertFalse(library.icon().isNull())
        self.assertFalse(clone.icon().isNull())
        self.assertIn("style_library_nafay_3d", UI_COMMANDS)
        self.assertIn("clone_from_a_screenshot", UI_COMMANDS)
        library.trigger()
        panel = self.window.style_library_panel
        self.assertTrue(panel.isVisible())
        self.assertEqual(panel.visible_keys(), ["01-red", "02-green", "03-blue"])
        with mock.patch.object(QFileDialog, "getOpenFileNames", return_value=([], "")) as pick:
            clone.trigger()
            pick.assert_called_once()
        self.assertIs(self.window.style_library_panel, panel, "one panel per window")
        self.assertIsNone(panel.job)
        self.window._error.assert_not_called()
        self.assertEqual(panel.grid.currentItem(), None)
        self.assertTrue(Qt.WindowType.Window & panel.windowFlags())


if __name__ == "__main__":
    unittest.main()
