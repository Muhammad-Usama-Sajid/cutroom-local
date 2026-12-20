"""Batch I wired into the app (Phase E wave 2 integrator): key-word emphasis drawn by the one text renderer (paused
frame, live preview and export all rasterize through graphics_renderer.render_graphic), right to left too;
captions.restyle keeps each caption's own marks; the window's Translate... runs the video's engine in a background
job (progress, Cancel, ONE undo at the end); Export Captions writes one caption track at a time."""

import os
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
from unittest import mock

os.environ.setdefault("CUTROOM_CHECK_UNDO", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox

import caption_translate
from caption_translate import NO_LOCAL, FakeEngine, ProviderEngine, load_glossary
import command_catalog
import command_layer
from effects import Graphic, validate_graphic
from graphics_renderer import highlight_graphic, raster_digest, render_graphic, text_document, word_boxes
import media_engine as engine
import motion_templates
from project import Editor, Project
import subtitles

command_catalog.install_commands()


def colour_counts(path, box):
    """(red, green, white) pixel counts inside a (left, top, right, bottom) box of a rendered PNG."""
    image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
    red = green = white = 0
    for y in range(max(0, int(box[1])), min(image.height(), int(box[3]) + 1)):
        for x in range(max(0, int(box[0])), min(image.width(), int(box[2]) + 1)):
            value = image.pixel(x, y)
            r, g, b = (value >> 16) & 255, (value >> 8) & 255, value & 255
            if r > 150 and g < 90 and b < 90:
                red += 1
            elif g > 150 and r < 90 and b < 90:
                green += 1
            elif r > 150 and g > 150 and b > 150:
                white += 1
    return red, green, white


def text(**overrides):
    values = dict(text="AA BB CC", x=0, y=60, width=320, height=60, font_size=40, alignment="center",
                  color="#ffffff", bold=False, emphasis_words=["BB"], emphasis_color="#ff0000")
    values.update(overrides)
    graphic = Graphic(**values)
    validate_graphic(graphic)
    return graphic


class EmphasisDrawingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-emphasis-draw-")
        cls.root = Path(cls.directory.name)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def test_the_emphasised_word_carries_its_colour_and_the_others_do_not(self):
        graphic = text()
        boxes = word_boxes(graphic)
        path = render_graphic(graphic, 320, 180, self.root / "marked.png")
        red = [colour_counts(path, box)[0] for box in boxes]
        self.assertGreater(red[1], 20, red)
        self.assertEqual((red[0], red[2]), (0, 0), red)
        self.assertGreater(colour_counts(path, boxes[0])[2], 20, "The other words stay in the text colour")
        plain = render_graphic(text(emphasis_words=[]), 320, 180, self.root / "plain.png")
        self.assertEqual(sum(colour_counts(plain, box)[0] for box in word_boxes(text(emphasis_words=[]))), 0)

    def test_the_emphasised_word_is_bold_in_the_layout_the_word_boxes_use(self):
        from PySide6.QtGui import QFont, QTextCursor
        document, _top = text_document(text())  # The layout word_boxes and the renderer use.
        cursor = QTextCursor(document)
        weights = []
        for position in (1, 4, 7):  # Inside AA, BB and CC.
            cursor.setPosition(position)
            weights.append(cursor.charFormat().fontWeight() >= QFont.Weight.Bold.value)
        self.assertEqual(weights, [False, True, False])
        # No colour: drawn bold in the text colour.
        path = render_graphic(text(emphasis_color=""), 320, 180, self.root / "bold-only.png")
        self.assertEqual(sum(colour_counts(path, box)[0] for box in word_boxes(text(emphasis_color=""))), 0)

    def test_urdu_right_to_left_word_is_marked(self):
        graphic = text(text="صبر بہت اہم ہے", emphasis_words=["اہم"], width=320)
        boxes = word_boxes(graphic)
        self.assertEqual(len(boxes), 4)
        self.assertLess(boxes[2][0], boxes[1][0], "Right to left: the third word sits left of the second")
        path = render_graphic(graphic, 320, 180, self.root / "urdu.png")
        red = [colour_counts(path, box)[0] for box in boxes]
        self.assertGreater(red[2], 10, red)
        self.assertEqual([red[0], red[1], red[3]], [0, 0, 0], red)

    def test_spoken_word_highlight_lights_an_emphasised_word_too_and_the_cache_key_changes(self):
        graphic = text(highlight_color="#00ff00")
        copy = highlight_graphic(graphic)
        self.assertEqual((copy.emphasis_words, copy.emphasis_color), (["BB"], "#00ff00"))
        path = render_graphic(copy, 320, 180, self.root / "highlight.png")
        boxes = word_boxes(graphic)
        self.assertGreater(colour_counts(path, boxes[1])[1], 20)
        self.assertEqual(colour_counts(path, boxes[1])[0], 0)
        self.assertEqual(word_boxes(copy), boxes, "The highlight raster has the same layout")
        self.assertNotEqual(raster_digest(text(), 320, 180), raster_digest(text(emphasis_words=[]), 320, 180))

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
    def test_paused_frame_and_export_draw_the_mark(self):
        project = Project.new()
        project.width, project.height, project.fps = 320, 180, 10
        editor = Editor(project)
        editor.add_graphic(text(), "v1", 0, 1000)
        boxes = word_boxes(text())
        frame = engine.render_frame(editor.project, 500, self.root / "frame.png", overwrite=True)
        self.assertGreater(colour_counts(frame, boxes[1])[0], 20)
        self.assertEqual(colour_counts(frame, boxes[0])[0] + colour_counts(frame, boxes[2])[0], 0)
        movie = self.root / "marked.nut"
        engine.render_project(editor.project, movie, intermediate=True)
        import subprocess
        png = self.root / "movie3.png"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-i", str(movie), "-vf", "select=eq(n\\,3)",
                        "-frames:v", "1", str(png)], check=True, capture_output=True, timeout=60,
                       **engine._process_options())
        self.assertGreater(colour_counts(png, boxes[1])[0], 5)  # Encoded: thin red strokes lose some chroma.
        self.assertEqual(colour_counts(png, boxes[0])[0], 0)


class RestyleKeepsMarksTests(unittest.TestCase):
    def setUp(self):
        project = Project.new()
        project.width, project.height = 320, 180
        self.editor = Editor(project)
        payload = motion_templates.default_caption(self.editor.project)
        self.ids = self.editor.insert_caption_template(
            payload, [[0, 1500, "Pray five times every day"], [1500, 3000, "We visited Madinah with Ahmed"]])

    def graphic(self, clip_id):
        return self.editor.project.source(self.editor.project.clip(clip_id).source_id).graphic

    def test_each_caption_keeps_its_own_key_words(self):
        command_layer.run(self.editor, "captions.emphasise", {"color": "#00ff00"})
        first, second = list(self.graphic(self.ids[0]).emphasis_words), list(self.graphic(self.ids[1]).emphasis_words)
        self.assertTrue(first and second and first != second, (first, second))
        self.assertEqual(self.editor.restyle_captions(self.ids[0]), 1)
        self.assertEqual(self.graphic(self.ids[1]).emphasis_words, second)
        self.assertEqual(self.graphic(self.ids[1]).emphasis_color, "#00ff00")

    def test_a_model_without_marks_leaves_the_others_marks_and_colour(self):
        command_layer.run(self.editor, "captions.emphasise", {"clip_ids": [self.ids[1]], "color": "#00ff00"})
        self.assertEqual(self.graphic(self.ids[0]).emphasis_words, [])
        marks = list(self.graphic(self.ids[1]).emphasis_words)
        self.editor.restyle_captions(self.ids[0])
        self.assertEqual((self.graphic(self.ids[1]).emphasis_words, self.graphic(self.ids[1]).emphasis_color),
                         (marks, "#00ff00"))


class SlowEngine(FakeEngine):
    """Waits until the test lets it go, so the job can be cancelled while it runs."""

    def __init__(self):
        super().__init__()
        self.started, self.go = threading.Event(), threading.Event()

    def translate(self, texts, source, target, instructions=""):
        self.started.set()
        self.go.wait(10)
        return super().translate(texts, source, target, instructions)


class CountingProvider:
    id, model = "claude", "claude-opus-5-5"

    def __init__(self):
        self.calls = 0

    def complete_json(self, *args, **options):
        self.calls += 1
        raise AssertionError("Nothing may be sent")


class WindowWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from main_window import MainWindow
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-caption-wiring-")
        cls.root = Path(cls.directory.name)
        cls.window = MainWindow(data_dir=cls.root / "appdata", offer_recovery=False)

    @classmethod
    def tearDownClass(cls):
        cls.window.live_preview.stop()
        cls.window.editor.mark_saved()
        cls.window.close()
        cls.window.deleteLater()
        cls.app.processEvents()
        cls.directory.cleanup()

    def setUp(self):
        project = Project.new()
        project.width, project.height = 320, 180
        editor = Editor(project)
        self.ids = editor.insert_caption_template(motion_templates.default_caption(editor.project),
                                                  [[0, 1500, "صبر بہت اہم ہے"], [1500, 3000, "آج نماز پڑھو"]])
        self.window.editor.reset(editor.project, saved=True)
        self.window.editor.caption_translation_engine = None
        self.window._refresh()
        patcher = mock.patch.object(self.window, "_error")
        self.error = patcher.start()
        self.addCleanup(patcher.stop)
        mode = mock.patch.object(self.window.auto_edit, "video_mode", return_value=("local", 1.0))
        mode.start()
        self.addCleanup(mode.stop)

    def wait_idle(self, limit_ms=15000):
        waited = 0
        while self.window.job is not None and waited < limit_ms:
            self.app.processEvents()
            QTest.qWait(10)
            waited += 10
        self.app.processEvents()
        self.assertIsNone(self.window.job)

    def english(self):
        return subtitles.caption_cues_by_track(self.window.editor.project).get("Captions (English)", [])

    def test_translate_runs_the_videos_engine_in_a_job_and_is_one_undo(self):
        fake = FakeEngine()
        revision = self.window.editor.revision
        with mock.patch("caption_translate.engine_for_video", return_value=(fake, "")) as chosen:
            self.window._run_panel_command("captions.translate", {"language": "en", "position": "above"})
            self.assertIsNotNone(self.window.job, "The translation runs in the background")
            self.assertTrue(self.window.cancel_button.isVisibleTo(self.window))
            self.wait_idle()
        self.assertEqual(chosen.call_args.args[1], "local", "The engine of the video's AI mode")
        self.assertIs(self.window.editor.caption_translation_engine, fake)
        self.assertEqual(fake.calls, 1, "One batch")
        self.error.assert_not_called()
        self.assertEqual(self.window.editor.revision, revision + 1, "ONE undo")
        self.assertEqual([cue[2] for cue in self.english()], ["patience very important is", "today salah pray"])
        self.assertIn("Captions (English) track", self.window.statusBar().currentMessage())
        self.window._edit(self.window.editor.undo)
        self.assertEqual(self.english(), [])

    def test_cancel_changes_nothing(self):
        slow = SlowEngine()
        before = self.window.editor.project.to_dict()
        with mock.patch("caption_translate.engine_for_video", return_value=(slow, "")):
            self.window._run_panel_command("captions.translate", {"language": "en", "position": "above"})
            self.assertTrue(slow.started.wait(5))
            self.window.job.cancel()
            slow.go.set()
            self.wait_idle()
        self.assertEqual(self.window.editor.project.to_dict(), before)
        self.error.assert_not_called()

    def test_no_engine_says_what_is_needed_and_starts_nothing(self):
        before = self.window.editor.project.to_dict()
        with mock.patch("caption_translate.engine_for_video", return_value=(None, NO_LOCAL)):
            self.window._run_panel_command("captions.translate", {"language": "en", "position": "above"})
        self.assertIsNone(self.window.job)
        self.assertEqual(self.error.call_args.args[1], NO_LOCAL)
        self.assertEqual(self.window.editor.project.to_dict(), before)

    def test_paid_engine_shows_the_cost_first_and_no_sends_nothing(self):
        provider = CountingProvider()
        paid = ProviderEngine(provider, load_glossary(), provider_id="claude", model="claude-opus-5-5")
        with mock.patch("caption_translate.engine_for_video", return_value=(paid, "")), \
                mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as asked:
            self.window._run_panel_commands("Translate captions",
                                            [("captions.translate", {"language": "en", "position": "same"})])
        self.assertIsNone(self.window.job)
        self.assertIn("$", asked.call_args.args[2])
        self.assertEqual(provider.calls, 0)
        self.assertEqual(self.english(), [])

    def test_export_offers_one_track_at_a_time_and_the_original_first(self):
        self.window.editor.translate_captions("en", engine="fake")
        by_track, first = subtitles.sidecar_track_choice(self.window.editor.project)
        self.assertEqual((sorted(by_track), first), (["Captions", "Captions (English)"], "Captions"))
        target = self.root / "english.srt"
        with mock.patch.object(QInputDialog, "getItem", return_value=("Captions (English)", True)) as asked, \
                mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            self.window.export_sidecar("srt")
        names, default = asked.call_args.args[3], asked.call_args.args[4]
        self.assertEqual(names[default], "Captions", "The original language is offered first")
        written = target.read_text(encoding="utf-8")
        self.assertIn("patience very important is", written)
        self.assertNotIn("صبر", written)
        original = self.root / "original.srt"
        with mock.patch.object(QInputDialog, "getItem", return_value=("Captions", True)), \
                mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(original), "")):
            self.window.export_sidecar("srt")
        self.assertNotIn("patience", original.read_text(encoding="utf-8"))
        skipped = self.root / "skipped.srt"
        with mock.patch.object(QInputDialog, "getItem", return_value=("", False)), \
                mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(skipped), "")):
            self.window.export_sidecar("srt")
        self.assertFalse(skipped.exists())

    def test_one_caption_track_exports_without_a_question(self):
        target = self.root / "only.srt"
        with mock.patch.object(QInputDialog, "getItem") as asked, \
                mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            self.window.export_sidecar("srt")
        asked.assert_not_called()
        self.assertIn("صبر", target.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
