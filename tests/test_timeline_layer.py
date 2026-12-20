"""The timeline's layer picture (audit of 14 November 2026, item 7): a playhead move repaints only the strips of the
old and the new playhead line from a kept picture of everything else, and the result is the same, pixel for pixel,
as painting the whole view again."""

import os
from pathlib import Path
import statistics
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QSize
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap, QRegion
from PySide6.QtWidgets import QApplication, QWidget

from effects import Graphic
from project import Editor, Project, Source
from timeline_widget import TimelineWidget

RENDER_FLAGS = QWidget.RenderFlag.DrawChildren


def long_talk(folder: Path, pairs: int):
    """A talk cut into ``pairs`` pieces with a caption over each, a sound kind, markers, an In / Out range, volume
    keys and an effect: most of what the clips draw."""
    media = folder / "talk.mp4"
    media.write_bytes(b"not decoded by the view")
    editor = Editor(Project.new("Layer"))
    talk = editor.add_source(Source(id="src-talk", name="talk.mp4", path=str(media), media_type="Video",
                                    duration_ms=3_600_000, has_video=True, has_audio=True, width=1920,
                                    height=1080, fps=30.0, sound_type="dialogue"))
    editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=3000)
    editor.add_graphic(Graphic(kind="text", text="caption 0"), "v2", 0, 2900, name="cap0")
    data = editor.project.to_dict()
    talk_clip, caption_clip = data["clips"]
    caption_source = next(source for source in data["sources"] if source["id"] == caption_clip["source_id"])
    for n in range(1, pairs):  # Copies in the saved form: adding each through the Editor is slow.
        data["clips"].append({**talk_clip, "id": f"talk-{n}", "start_ms": n * 3000, "in_ms": n * 5000})
        data["sources"].append({**caption_source, "id": f"caption-source-{n}", "name": f"cap{n}"})
        data["clips"].append({**caption_clip, "id": f"caption-{n}", "source_id": f"caption-source-{n}",
                              "start_ms": n * 3000})
    editor = Editor(Project.from_dict(data))
    editor.add_marker(4_000, "point marker", "red")
    editor.add_marker(9_000, "range marker", "cyan", duration_ms=5_000)
    editor.set_volume_key(talk_clip["id"], 500, -6.0)
    editor.set_volume_key(talk_clip["id"], 2_500, 3.0)
    editor.add_effect("talk-1", "blur")
    editor.set_timeline_range(1_000, 20_000)
    return editor.project


class TimelineLayerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="cutroom_timeline_layer_")
        self.project = long_talk(Path(self.folder.name), 12)
        widget = self.widget = TimelineWidget()
        widget.resize(1000, 320)
        widget.set_project(self.project)
        thumb = QPixmap(320, 180)
        thumb.fill(QColor("#336699"))
        widget.thumbnails["src-talk"] = thumb
        widget.set_waveform("src-talk", bytes((i * 37) % 251 for i in range(360_000)))
        widget.set_selection(["talk-1", "caption-3"])
        name = self.project.sequence_name
        widget.set_confidence_spans(name, [(0, 5_000, 0.9, "sure"), (6_000, 8_000, 0.4, "not sure")])
        widget.set_changes(name, [{"change": "added", "start_ms": 2_000, "end_ms": 3_000}],
                           [{"start_ms": 2_500, "text": "a note"}])
        widget.set_playhead(1_500)
        widget.show()
        self.app.processEvents()

    def tearDown(self):
        self.widget.close()
        self.widget.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def render(self, *, cache=True, region=None, onto=None) -> QImage:
        """The view as the screen shows it: all of it, or only ``region`` painted over the image ``onto`` (what Qt
        does with a partial repaint: the rest of the screen keeps its pixels)."""
        viewport = self.widget.viewport()
        if onto is None:
            image = QImage(viewport.size(), QImage.Format.Format_RGB32)
            image.fill(0)
        else:
            image = onto.copy()
        with mock.patch.object(self.widget, "LAYER_CACHE", cache):
            if region is None:
                viewport.render(image, QPoint(), QRegion(), RENDER_FLAGS)
            else:
                viewport.render(image, region.boundingRect().topLeft(), region, RENDER_FLAGS)
        return image

    def assertSameImage(self, first: QImage, second: QImage) -> None:
        self.assertEqual(first.size(), second.size())
        self.assertTrue(first == second, "The pictures differ.")

    def test_the_layer_picture_matches_painting_directly(self):
        self.assertSameImage(self.render(cache=True), self.render(cache=False))

    def test_a_playhead_move_repaints_two_strips_and_matches_a_full_repaint(self):
        screen = self.render()
        builds = self.widget.layer_builds()
        for position in (2_600, 2_633, 7_000):
            self.widget.set_playhead(position)
            strips = self.widget._strips
            area = sum(rect.width() * rect.height() for rect in strips)  # Two strips at most (they may touch).
            self.assertLessEqual(area, 2 * (2 * TimelineWidget.PLAYHEAD_STRIP + 1) * self.widget.viewport().height())
            screen = self.render(region=strips, onto=screen)
            self.assertEqual(self.widget.layer_builds(), builds, "A playhead move drew the layer again.")
            self.assertSameImage(screen, self.render(cache=False))

    def test_a_strip_rounded_out_by_a_scaled_screen_still_uses_the_layer(self):
        screen = self.render()
        builds = self.widget.layer_builds()
        self.widget.set_playhead(4_000)
        grown = QRegion()
        for rect in self.widget._strips:
            grown = grown.united(rect.adjusted(-1, 0, 1, 0))
        screen = self.render(region=grown, onto=screen)
        self.assertEqual(self.widget.layer_builds(), builds)
        self.assertSameImage(screen, self.render(cache=False))

    def test_playback_through_the_event_loop_keeps_the_layer(self):
        builds = self.widget.layer_builds()
        self.assertGreater(builds, 0)
        for frame in range(10):
            self.widget.set_playhead(1_500 + frame * 33)
            self.app.processEvents()
        self.assertEqual(self.widget.layer_builds(), builds)
        self.widget.set_selected("talk-2")  # Anything else repaints all, so the picture is drawn again.
        self.app.processEvents()
        self.assertEqual(self.widget.layer_builds(), builds + 1)

    def test_every_other_change_draws_the_layer_again_and_still_matches(self):
        widget = self.widget
        changes = (
            lambda: widget.set_selected("caption-5"),
            lambda: widget.set_zoom(200.0),
            lambda: widget.horizontalScrollBar().setValue(300),
            lambda: widget.set_view_option("waveforms", False),
            lambda: widget.set_view_option("names", False),
            lambda: widget.set_track_height("v1", 110),
            lambda: widget.set_target("v2"),
            lambda: widget.select_gap("v1", 60_000),
            lambda: widget.set_changes("", []),
            lambda: widget.resize(800, 280),
        )
        for change in changes:
            builds = widget.layer_builds()
            change()
            self.app.processEvents()
            self.assertGreater(widget.layer_builds(), builds)
            widget.set_playhead(widget._playhead + 400)
            screen = self.render(region=widget._strips, onto=self.render())
            self.assertSameImage(screen, self.render(cache=False))

    def test_an_edit_and_a_playhead_move_together_draw_the_layer_again(self):
        builds = self.widget.layer_builds()
        editor = Editor(self.project)
        editor.move_clip("talk-2", 50_000)
        self.widget.set_project(editor.project)
        self.widget.set_playhead(3_000)
        self.app.processEvents()
        self.assertEqual(self.widget.layer_builds(), builds + 1)
        self.assertSameImage(self.widget._layer.toImage().convertToFormat(QImage.Format.Format_RGB32),
                             self.render_layer_directly())

    def render_layer_directly(self) -> QImage:
        """The layer (everything but the playhead) painted straight onto an image, as a check of the picture."""
        viewport = self.widget.viewport()
        image = QImage(viewport.size(), QImage.Format.Format_RGB32)
        image.fill(0)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(viewport.font())
        self.widget._paint_layer(painter, viewport.rect())
        painter.end()
        return image

    def test_a_change_without_a_repaint_is_still_noticed_by_the_strips(self):
        """A caller that changes what the layer shows and only moves the playhead: the strips draw it anew."""
        self.render()
        builds = self.widget.layer_builds()
        self.widget.selected_ids = ["talk-4"]  # No repaint asked for.
        self.widget.set_playhead(2_000)
        self.render(region=self.widget._strips, onto=self.render(cache=False))
        self.assertEqual(self.widget.layer_builds(), builds + 1)

    def test_the_picture_follows_the_screen_pixel_ratio(self):
        viewport = self.widget.viewport()
        with mock.patch.object(viewport, "devicePixelRatioF", return_value=2.0):
            self.render()
        layer = self.widget._layer
        self.assertEqual(layer.size(), QSize(viewport.width() * 2, viewport.height() * 2))
        self.assertEqual(layer.devicePixelRatio(), 2.0)


class TimelineLayerSpeedTests(unittest.TestCase):
    """600 talk pieces + 600 captions zoomed to fit: one playhead move used to repaint everything (about 260-390
    ms on the owner's laptops); now it is two thin strips."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_playhead_move_is_cheap_with_a_long_talk(self):
        with tempfile.TemporaryDirectory(prefix="cutroom_timeline_layer_") as folder:
            widget = TimelineWidget()
            try:
                widget.resize(1600, 420)
                widget.set_project(long_talk(Path(folder), 600))
                widget.show()
                widget.zoom_to_fit()
                widget.set_playhead(60_000)
                self.app.processEvents()
                builds, times = widget.layer_builds(), []
                for frame in range(1, 16):
                    start = time.perf_counter()
                    widget.set_playhead(60_000 + frame * 33)
                    self.app.processEvents()
                    times.append(time.perf_counter() - start)
                self.assertEqual(widget.layer_builds(), builds)
                # Measured about 1 ms; the limit is generous for a busy PC, and far under a full repaint.
                self.assertLess(statistics.median(times), 0.030)
            finally:
                widget.close()
                widget.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
