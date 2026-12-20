"""Volume keys are drawn on timeline clips: line at the gain height, held before/after, key
markers at key times (display only; the project is not changed)."""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from project import Clip, Editor, Project, Source
from timeline_widget import TimelineWidget


class VolumeKeyDrawingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_ramp_drawn_at_gain_heights(self):
        with tempfile.TemporaryDirectory() as folder:
            media = Path(folder) / "music.wav"
            media.write_bytes(b"")
            project = Project.new()
            project.sources = [Source("m", str(media), "music", "Audio", 10_000, False, True)]
            project.clips = [Clip("c", "m", "a1", 0, 0, 8000)]
            editor = Editor(project)
            editor.set_volume_key("c", 2000, 0.0)
            editor.set_volume_key("c", 6000, -60.0)
            before = editor.project.to_dict()
            widget = TimelineWidget()
            try:
                widget.resize(1200, 400)
                widget.set_project(editor.project)
                widget._zoom = 100.0  # 100 px per second.
                widget.show()
                self.app.processEvents()
                image = widget.grab().toImage()
                clip = editor.project.clip("c")
                rect = widget._clip_rect(clip)
                key = QColor(TimelineWidget.VOLUME_KEY_COLOR)

                def is_key(x, y):
                    c = image.pixelColor(round(x), round(y))
                    return max(abs(c.red() - key.red()), abs(c.green() - key.green()), abs(c.blue() - key.blue())) < 40

                def line_y(x):
                    hits = [y for y in range(int(rect.top()), int(rect.bottom()) + 1) if is_key(x, y)]
                    return sum(hits) / len(hits) if hits else None

                zero, floor = TimelineWidget.volume_key_y(rect, 0.0), TimelineWidget.volume_key_y(rect, -60.0)
                for time_ms, expected in ((500, zero), (1500, zero), (4000, (zero + floor) / 2), (7500, floor)):
                    y = line_y(widget._x_for_time(time_ms))
                    self.assertIsNotNone(y, time_ms)
                    self.assertLessEqual(abs(y - expected), 2.5, (time_ms, y, expected))
                self.assertLess(zero, floor, "0 dB is drawn above -60 dB")
                diamond = widget._x_for_time(2000)
                self.assertTrue(is_key(diamond + 3, zero) or is_key(diamond - 3, zero), "Key marker drawn")
                self.assertEqual(editor.project.to_dict(), before, "Drawing never changes the project")
            finally:
                widget.close()
                widget.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
