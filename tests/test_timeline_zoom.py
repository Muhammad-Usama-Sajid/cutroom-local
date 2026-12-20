"""Timeline zoom that never gets stuck (11 November 2026 research, R6 item 1; UI_GAP row 51).

Ctrl+wheel rounded the zoom to whole pixels per second, so after Zoom to Fit on any sequence longer than about
12 minutes (under 1.5 px/s) zooming in gave round(1.2) = 1 again and again: stuck. Now the zoom is a float, each
wheel notch multiplies it by 1.2 (a touchpad's smaller steps by less), the time under the mouse stays under the
mouse, and the zoom slider covers the whole range 0.5-300 px/s on a logarithmic scale.
"""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication

from command_fixtures import _source
from main_window import MainWindow
from project import Editor, Project

MINUTES_40 = 40 * 60 * 1000


def wheel(timeline, x, y, delta, modifiers=Qt.KeyboardModifier.ControlModifier):
    """A wheel turn over the timeline at viewport position (x, y), as Qt hands it to the scroll area."""
    position = QPointF(x, y)
    event = QWheelEvent(position, timeline.viewport().mapToGlobal(position.toPoint()), QPoint(0, 0),
                        QPoint(0, delta), Qt.MouseButton.NoButton, modifiers, Qt.ScrollPhase.NoScrollPhase, False)
    timeline.wheelEvent(event)


class TimelineZoomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_zoom_")
        self.window = MainWindow(data_dir=Path(self.temporary.name) / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window.resize(1400, 860)
        self.window.show()
        editor = Editor(Project.new("Long Bayan"))
        editor.set_sequence_settings(width=1920, height=1080, fps=30)
        talk = editor.add_source(_source("src-bayan", "bayan.mp4", "Video", MINUTES_40, True, True, 1920, 1080, 30.0))
        editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=MINUTES_40)
        self.window._replace_project(editor.project, saved=True)
        self.app.processEvents()
        self.timeline = self.window.timeline

    def tearDown(self):
        self.window.live_playback.stop()
        self.window.live_preview.stop()
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def test_ctrl_wheel_keeps_zooming_in_after_zoom_to_fit_on_a_40_minute_bayan(self):
        timeline = self.timeline
        timeline.zoom_to_fit()
        fit = timeline.zoom()
        self.assertLess(fit, 1.5, "A 40-minute sequence is shown below 1.5 px/s, where rounding gave 1 again")
        for _notch in range(5):
            wheel(timeline, 400, 40, 120)
        self.assertAlmostEqual(timeline.zoom(), fit * 1.2 ** 5, delta=fit * 0.01, msg="Five notches: 1.2^5, not stuck")
        for _notch in range(5):
            wheel(timeline, 400, 40, -120)
        self.assertAlmostEqual(timeline.zoom(), fit, delta=fit * 0.01)

    def test_the_time_under_the_mouse_stays_under_the_mouse(self):
        timeline = self.timeline
        timeline.set_zoom(5.0)
        timeline.horizontalScrollBar().setValue(3000)
        self.app.processEvents()
        x = 600
        before = timeline._time_for_x(x)
        wheel(timeline, x, 40, 120)
        self.assertAlmostEqual(timeline._time_for_x(x), before, delta=1000 / timeline.zoom() + 1)
        self.assertAlmostEqual(timeline.zoom(), 6.0, delta=0.01)

    def test_a_touchpad_step_zooms_by_less_than_a_wheel_notch(self):
        timeline = self.timeline
        timeline.set_zoom(10.0)
        wheel(timeline, 400, 40, 30)  # A quarter notch.
        self.assertAlmostEqual(timeline.zoom(), 10.0 * 1.2 ** 0.25, delta=0.01)

    def test_the_slider_covers_the_whole_range_and_follows_the_zoom(self):
        slider, timeline = self.window.zoom_slider, self.timeline
        slider.setValue(slider.maximum())
        self.assertAlmostEqual(timeline.zoom(), timeline.MAX_ZOOM, delta=0.01)
        slider.setValue(slider.minimum())
        self.assertAlmostEqual(timeline.zoom(), timeline.MIN_ZOOM, delta=0.01)
        timeline.set_zoom(1.0)
        low = slider.value()
        timeline.set_zoom(100.0)
        self.assertGreater(slider.value(), low, "The slider follows the zoom")
        self.assertGreater(low, slider.minimum(), "1 px/s is above the slider's bottom (0.5 px/s)")
        self.window._error.assert_not_called()


if __name__ == "__main__":
    unittest.main()
