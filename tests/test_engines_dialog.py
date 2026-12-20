"""engines_dialog: Picture and Motion > Insert Motion Graphics (Remotion / HyperFrames)... (task ENGINES-UI).

The dialog runs on engines.FakeRunner (no Node): its list and words (Urdu right to left), the render on a worker
thread with progress, Cancel, a failure in plain words, the no-engine message and Change... (engines.json in the
data folder), then engine.render_layer places the render in ONE undo. The window: the menu entry, its UI command and
the editor's engine folders (data folder; "<project folder>/Cutroom Motion" or "<data folder>/motion").
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog  # noqa: E402

import command_catalog  # noqa: E402
import command_layer  # noqa: E402
import engines  # noqa: E402
import engines_dialog  # noqa: E402
from project import Editor  # noqa: E402
import ui_command_catalog  # noqa: E402

command_catalog.install_commands()

URDU = "ساتھ ناشتہ"
MENU_TITLE = "Insert Motion Graphics (Remotion / HyperFrames)..."
COMMAND_ID = "insert_motion_graphics_remotion_hyperframes"


def wait(app, condition, seconds=20.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    app.processEvents()
    return condition()


class ThreadRunner(engines.FakeRunner):
    """A FakeRunner that notes the thread each render runs on."""

    def __init__(self, output_dir, **options):
        super().__init__(output_dir, **options)
        self.threads: list[threading.Thread] = []

    def produce(self, request, progress, cancel_event):
        self.threads.append(threading.current_thread())
        super().produce(request, progress, cancel_event)


class SlowRunner(engines.FakeRunner):
    """A render that runs until it is cancelled (at most 20 s), like a browser busy for half a minute."""

    def __init__(self, output_dir):
        super().__init__(output_dir)
        self.started = threading.Event()

    def produce(self, request, progress, cancel_event):
        self.started.set()
        progress(0.3, "Rendered 27/90")
        if cancel_event.wait(20):
            raise engines.Cancelled("The render was cancelled.")
        super().produce(request, progress, cancel_event)


class DialogCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="cutroom-engines-dialog-"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.editor = Editor()
        self.editor.engine_folder = self.folder / "motion"
        self.editor.engine_data_dir = self.folder / "data"
        self.places: list[dict] = []

    def place(self, args):
        self.places.append(dict(args))
        return command_layer.run(self.editor, "engine.render_layer", args, source_name="ui")

    def dialog(self, runner=None, start_ms=2000) -> engines_dialog.EnginesDialog:
        if runner is not None:
            self.editor.engine_runner = runner
        dialog = engines_dialog.EnginesDialog(None, self.editor, start_ms=start_ms, place=self.place)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(lambda: dialog.job is None or (dialog.job.cancel(), dialog.job.wait(10000)))
        return dialog

    def select(self, dialog, kind):
        row = next(index for index, item in enumerate(dialog.compositions) if item.kind == kind)
        dialog.list.setCurrentRow(row)


class ListTests(DialogCase):
    def test_the_compositions_and_their_words_are_listed_and_urdu_runs_right_to_left(self):
        dialog = self.dialog(engines.FakeRunner(self.folder / "renders"))
        self.assertEqual([dialog.list.item(row).text() for row in range(dialog.list.count())],
                         ["Remotion: LowerThird (lower-third, 3.0 s)", "HyperFrames: lower-third (lower-third, 3.0 s)"])
        self.assertEqual(dialog.current().kind, "remotion")
        self.assertEqual(list(dialog.fields), ["title", "subtitle"])  # Only the words; the colour keeps its value.
        self.assertEqual(dialog.fields["title"].text(), "Haider Ali")
        self.assertFalse(dialog.licence.isHidden())
        self.assertEqual(dialog.licence.text(), "Remotion: " + engines_dialog.REMOTION_NOTE)
        self.assertEqual(dialog.start.value(), 2.0)
        self.assertTrue(dialog.render_button.isEnabled())
        self.assertTrue(dialog.message.isHidden())
        title = dialog.fields["title"]
        self.assertEqual(title.layoutDirection(), Qt.LayoutDirection.LeftToRight)
        self.assertTrue(dialog.urdu_tip.isHidden())
        title.setText(URDU)
        self.assertEqual(title.layoutDirection(), Qt.LayoutDirection.RightToLeft)
        self.assertFalse(dialog.urdu_tip.isHidden(), "Urdu words in Remotion: HyperFrames is suggested")
        self.select(dialog, "hyperframes")
        self.assertEqual(list(dialog.fields), ["title", "subtitle"])
        self.assertTrue(dialog.urdu_tip.isHidden())
        dialog.fields["subtitle"].setText(URDU)
        self.assertEqual(dialog.fields["subtitle"].layoutDirection(), Qt.LayoutDirection.RightToLeft)
        self.assertTrue(dialog.urdu_tip.isHidden(), "HyperFrames already shows Nastaliq")
        self.assertEqual(dialog.values(), {"engine": "hyperframes", "composition": "lower-third/lower-third",
                                           "props": {"title": "Haider Ali", "subtitle": URDU}, "start_ms": 2000})

    def test_field_labels_are_plain_words(self):
        self.assertEqual(engines_dialog.field_label("subtitle"), "Subtitle")
        self.assertEqual(engines_dialog.field_label("lowerText"), "Lower text")
        self.assertEqual(engines_dialog.field_label("speaker_name"), "Speaker name")


class RenderTests(DialogCase):
    def test_render_runs_on_a_worker_then_one_undo_places_it_without_a_second_render(self):
        runner = ThreadRunner(self.folder / "renders")
        dialog = self.dialog(runner)
        dialog.fields["title"].setText(URDU)
        dialog.start.setValue(1.5)
        tracks_before = [track.id for track in self.editor.project.tracks]
        dialog.render_button.click()
        self.assertIsNotNone(dialog.job, "the render runs as a job")
        self.assertFalse(dialog.render_button.isEnabled())
        self.assertTrue(wait(self.app, lambda: dialog.placed is not None))
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(len(runner.renders), 1, "engine.render_layer reused the render the dialog made")
        self.assertIsNot(runner.threads[0], threading.main_thread(), "the window's thread never renders")
        self.assertEqual(self.places, [{"engine": "remotion", "composition": "lower-third/LowerThird",
                                        "props": {"title": URDU, "subtitle": "Editor, Cutroom Local"},
                                        "start_ms": 1500}])
        self.assertEqual(Path(runner.renders[0].output).parent, self.folder / "motion")
        self.assertFalse(dialog.made["cached"])
        self.assertTrue(dialog.placed["cached"])
        clip = self.editor.project.clip(dialog.placed["clip_id"])
        track = next(item for item in self.editor.project.tracks if item.id == clip.track_id)
        self.assertEqual((clip.start_ms, track.name), (1500, engines.TRACK_NAME))
        self.editor.undo()
        self.assertEqual([track.id for track in self.editor.project.tracks], tracks_before, "one undo")

    def test_cancel_stops_a_running_render_and_places_nothing(self):
        runner = SlowRunner(self.folder / "renders")
        dialog = self.dialog(runner)
        dialog.render_button.click()
        self.assertTrue(runner.started.wait(10))
        self.assertTrue(wait(self.app, lambda: dialog.progress.value() == 30))
        self.assertFalse(dialog.progress.isHidden())
        dialog.cancel_button.click()
        self.assertTrue(wait(self.app, lambda: dialog.job is None))
        self.assertIn("cancelled", dialog.status.text())
        self.assertEqual((self.places, dialog.placed, runner.renders), ([], None, []))
        self.assertTrue(dialog.progress.isHidden())
        self.assertTrue(dialog.render_button.isEnabled(), "he may render again")

    def test_closing_while_rendering_stops_the_render_first(self):
        runner = SlowRunner(self.folder / "renders")
        dialog = self.dialog(runner)
        dialog.show()
        dialog.render_button.click()
        self.assertTrue(runner.started.wait(10))
        dialog.reject()
        self.assertTrue(dialog.isVisible(), "it waits for the engine to stop")
        self.assertTrue(wait(self.app, lambda: dialog.job is None and not dialog.isVisible()))
        self.assertEqual((self.places, dialog.result()), ([], QDialog.DialogCode.Rejected))

    def test_a_failed_render_says_why_and_places_nothing(self):
        dialog = self.dialog(engines.FakeRunner(self.folder / "renders", fail="Remotion stopped (exit code 3): boom"))
        dialog.render_button.click()
        self.assertTrue(wait(self.app, lambda: dialog.job is None))
        self.assertEqual(dialog.status.text(), "The render failed: Remotion stopped (exit code 3): boom")
        self.assertEqual((self.places, dialog.placed), ([], None))
        self.assertEqual(len(self.editor.project.clips), 0)


class FolderTests(DialogCase):
    def setUp(self):
        super().setUp()
        home = self.folder / "home"
        home.mkdir()
        environment = mock.patch.dict(os.environ, {"CUTROOM_ENGINES": "", "USERPROFILE": str(home),
                                                   "HOME": str(home)})
        environment.start()
        self.addCleanup(environment.stop)
        node = mock.patch.object(engines, "find_node", return_value=sys.executable)
        node.start()
        self.addCleanup(node.stop)

    def engine_folder(self) -> Path:
        root = self.folder / "CutroomEngines"
        project = root / "hyperframes" / "lower-third"
        project.mkdir(parents=True)
        (project / "index.html").write_text(
            "<html data-composition-variables='[{\"id\":\"title\",\"type\":\"string\",\"default\":\"Bayan\"}]'>"
            "<body><div data-composition-id=\"main\" data-duration=\"2\"></div></body></html>", encoding="utf-8")
        cli = root / "hyperframes" / "node_modules" / "hyperframes" / "bin" / "hyperframes.mjs"
        cli.parent.mkdir(parents=True)
        cli.write_text("", encoding="utf-8")
        return root

    def test_no_engine_says_where_to_point_it_and_change_saves_the_folder(self):
        dialog = self.dialog()
        self.assertEqual(dialog.message.text(), engines_dialog.NO_ENGINE_WORDS)
        self.assertFalse(dialog.message.isHidden())
        self.assertFalse(dialog.render_button.isEnabled())
        self.assertEqual(dialog.list.count(), 0)
        root = self.engine_folder()
        settings = self.folder / "data" / engines.SETTINGS_FILE
        with mock.patch.object(QFileDialog, "getExistingDirectory", return_value=str(root / "hyperframes")):
            dialog.change_button.click()  # He chose the "hyperframes" folder itself: its parent is saved.
        self.assertEqual(json.loads(settings.read_text(encoding="utf-8")), {"folders": [str(root)], "node": ""})
        self.assertEqual(dialog.list.count(), 1)
        self.assertEqual(dialog.list.item(0).text(), "HyperFrames: lower-third (lower-third, 2.0 s)")
        self.assertIn(str(root), dialog.folder_label.text())
        self.assertTrue(dialog.message.isHidden())
        self.assertTrue(dialog.render_button.isEnabled())
        self.assertTrue(dialog.licence.isHidden(), "no Remotion here")

    def test_a_folder_without_an_engine_is_not_saved(self):
        dialog = self.dialog()
        empty = self.folder / "empty"
        empty.mkdir()
        with mock.patch.object(QFileDialog, "getExistingDirectory", return_value=str(empty)):
            dialog.change_button.click()
        self.assertIn("Nothing was saved", dialog.status.text())
        self.assertFalse((self.folder / "data" / engines.SETTINGS_FILE).exists())

    def test_without_node_render_waits_and_says_so(self):
        root = self.engine_folder()
        engines.save_settings(self.folder / "data", [str(root)])
        with mock.patch.object(engines, "find_node", return_value=None):
            dialog = self.dialog()
        self.assertEqual(dialog.list.count(), 1)
        self.assertEqual(dialog.message.text(), engines.NO_NODE)
        self.assertFalse(dialog.render_button.isEnabled())


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="cutroom-engines-window-"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        import main_window
        self.window = main_window.MainWindow(data_dir=self.folder / "appdata", offer_recovery=False)
        self.window._error = mock.Mock()
        self.addCleanup(self._close)

    def _close(self):
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def test_the_menu_entry_and_its_ui_command(self):
        menus = {action.text(): action.menu() for action in self.window.menuBar().actions() if action.menu()}
        titles = [action.text() for action in menus["Picture and Motion"].actions()]
        self.assertIn(MENU_TITLE, titles)
        self.assertEqual(titles.index(MENU_TITLE), titles.index("Map...") + 1, "beside the other generated graphics")
        self.assertIn(COMMAND_ID, [command_id for command_id, _action, _scope in self.window._command_actions])
        description, use_when = ui_command_catalog.UI_COMMANDS[COMMAND_ID]
        self.assertIn("one undo", description)
        self.assertTrue(use_when)

    def test_the_editor_knows_the_data_folder_and_where_renders_go(self):
        window, data = self.window, (self.folder / "appdata").resolve()
        self.assertEqual(window.editor.engine_data_dir, data)
        self.assertEqual(window.editor.engine_folder, data / "motion", "an unsaved project")
        saved = self.folder / "Talks" / "Bayan.cutroom"
        window.project_path = saved
        self.assertEqual(window.project_path, saved)
        self.assertEqual(window.editor.engine_folder, self.folder / "Talks" / "Cutroom Motion")
        window.project_path = None
        self.assertEqual(window.editor.engine_folder, data / "motion")

    def test_the_menu_places_a_render_in_one_undo(self):
        window = self.window
        window.editor = Editor()  # A replaced editor is wired when the dialog opens.
        runner = engines.FakeRunner(self.folder / "renders")
        window.editor.engine_runner = runner
        window._playhead_ms = 1000

        def run_dialog(dialog):
            dialog.fields["title"].setText(URDU)
            dialog.render_button.click()
            self.assertTrue(wait(self.app, lambda: dialog.job is None))
            return dialog.result()

        with mock.patch.object(engines_dialog.EnginesDialog, "exec", run_dialog):
            result = engines_dialog.open_for_window(window)
        self.assertIsNotNone(result)
        self.assertEqual(window.editor.engine_data_dir, (self.folder / "appdata").resolve())
        self.assertEqual(Path(result["path"]).parent, (self.folder / "appdata").resolve() / "motion")
        self.assertEqual(window.editor.project.clip(result["clip_id"]).start_ms, 1000)
        self.assertIn("Motion graphics placed at 1.00 s", window.statusBar().currentMessage())
        self.assertIn("(one undo)", window.statusBar().currentMessage())
        window._error.assert_not_called()
        window.editor.undo()
        self.assertEqual(window.editor.project.clips, [])

    def test_a_busy_window_does_not_open_the_dialog(self):
        with mock.patch.object(self.window, "job", object()), \
                mock.patch.object(engines_dialog, "EnginesDialog") as dialog:
            self.assertIsNone(engines_dialog.open_for_window(self.window))
        dialog.assert_not_called()
        self.assertIn("Wait for the current job", self.window.statusBar().currentMessage())


if __name__ == "__main__":
    unittest.main()
