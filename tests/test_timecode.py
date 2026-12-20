"""Row 5 of UI_GAP_LIST (docs/STEP16_DAILY_TOOLS.md): frame-accurate timecode in every time field.

- frame_of / ms_of agree with the preview's choice of frame (media_engine.sequence_frame_stamp) at every rate the
  project allows, and every frame of the first hour goes to its start and back to the same frame.
- format_tc / parse_tc: every form the contract lists, the refusals, each refusal a sentence.
- TimecodeEdit: typing and Enter, Up / Down one frame (Shift one second), the range, the Time display preference.
"""

from fractions import Fraction
import math
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QFocusEvent, QFont
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

import media_engine
import preferences
import timecode
from timecode import (TimecodeEdit, exact_rate, format_tc, frame_of, ms_of, parse_tc, set_time_display,
                      time_display, timecode_base)
from project import Clip, Project

# 23.976, 24, 25, 29.97, 30, 50, 59.94 and 60 as the project stores them.
RATES = ("24000/1001", 24, 25, "30000/1001", 30, 50, "60000/1001", 60)
HOUR_MS = 3_600_000


def hour_project(fps) -> Project:
    project = Project.new()
    project.fps = fps
    project.clips = [Clip("c", "s", "v1", 0, 0, HOUR_MS + 5_000)]
    return project


class FrameMathTests(unittest.TestCase):
    def test_every_frame_of_the_first_hour_goes_to_its_start_and_back(self):
        for fps in RATES:
            with self.subTest(fps=fps):
                rate = exact_rate(fps)
                frames = math.ceil(HOUR_MS * rate / 1000) + 1
                starts = [ms_of(k, fps) for k in range(frames)]
                self.assertEqual([k for k, ms in enumerate(starts) if frame_of(ms, fps) != k], [])
                self.assertTrue(all(a < b for a, b in zip(starts, starts[1:])), "frame starts must keep rising")
                self.assertGreaterEqual(starts[-1], HOUR_MS)
                # The start is the exact frame time rounded to whole ms, a half up (checked on every 7th frame).
                self.assertEqual([k for k in range(0, frames, 7)
                                  if starts[k] != math.floor(Fraction(k * 1000) / rate + Fraction(1, 2))], [])

    def test_frame_of_is_the_frame_the_preview_shows(self):
        for fps in RATES:
            with self.subTest(fps=fps):
                project = hour_project(fps)
                rate = project.frame_rate
                times = set(range(0, 2_000))                             # every ms of the first two seconds
                times.update(range(HOUR_MS - 2_000, HOUR_MS + 1))        # and of the hour's last two seconds
                period = math.ceil(1000 / rate)
                for k in range(0, math.ceil(HOUR_MS * rate / 1000), 541):   # and both sides of frames across the hour
                    times.update(range(max(0, ms_of(k, fps) - period), ms_of(k, fps) + period + 1))
                wrong = [ms for ms in sorted(times)
                         if frame_of(ms, fps) != media_engine.sequence_frame_stamp(project, ms) * rate / 1000]
                self.assertEqual(wrong, [])

    def test_frame_starts_on_the_clock(self):
        self.assertEqual([ms_of(k, 30) for k in range(4)], [0, 33, 67, 100])
        self.assertEqual(ms_of(30, "30000/1001"), 1001)
        self.assertEqual(ms_of(1800, "30000/1001"), 60060)
        # 12 frames at 23.976 are exactly 500.5 ms: the half rounds up, and 500 and 501 both show frame 12.
        self.assertEqual(ms_of(12, "24000/1001"), 501)
        self.assertEqual((frame_of(500, "24000/1001"), frame_of(501, "24000/1001")), (12, 12))
        # Exactly between two frames the preview takes the even one (25 fps: 20 ms is half of frame 1).
        self.assertEqual([frame_of(ms, 25) for ms in (19, 20, 21, 59, 60, 61)], [0, 0, 1, 1, 2, 2])
        self.assertEqual(frame_of(20, 30), 1)
        self.assertEqual(frame_of(16, 30), 0)
        self.assertEqual([frame_of(-ms, 30) for ms in (0, 16, 17, 50, 1172)], [0, 0, -1, -2, -35])
        self.assertEqual(ms_of(-35, 30), -1167)

    def test_rates_and_times_it_accepts_and_refuses(self):
        self.assertEqual(exact_rate(29.97), Fraction(30000, 1001))
        self.assertEqual(exact_rate("23.976"), Fraction(24000, 1001))
        self.assertEqual(exact_rate(59.94005994), Fraction(60000, 1001))
        self.assertEqual(exact_rate(Fraction(25)), 25)
        self.assertEqual(exact_rate("12.5"), Fraction(25, 2))
        self.assertEqual(timecode_base("30000/1001"), 30)
        self.assertEqual(timecode_base("24000/1001"), 24)
        for bad in (0, -5, "abc", "30/0", True, None, float("nan"), 5000):
            with self.subTest(fps=bad), self.assertRaises(ValueError):
                exact_rate(bad)
        self.assertEqual(frame_of(Fraction(100, 3), 30), 1)
        self.assertEqual(frame_of(33.4, 30), 1)
        for bad in (float("nan"), True, "20", None):
            with self.subTest(ms=bad), self.assertRaises(ValueError):
                frame_of(bad, 30)
        with self.assertRaises(ValueError):
            ms_of(1.5, 30)


class FormatParseTests(unittest.TestCase):
    def test_timecode_text_at_every_rate(self):
        for fps in RATES:
            with self.subTest(fps=fps):
                base = timecode_base(fps)
                self.assertEqual(format_tc(0, fps), "00:00:00:00")
                ms = ms_of(((1 * 60 + 2) * 60 + 3) * base + 4, fps)
                self.assertEqual(format_tc(ms, fps), "01:02:03:04")
                self.assertEqual(format_tc(-ms, fps), "-01:02:03:04")
                self.assertEqual(format_tc(ms_of(base - 1, fps), fps), f"00:00:00:{base - 1:02d}")
        self.assertEqual(format_tc(-1172, 30), "-00:00:01:05")
        self.assertEqual(format_tc(-10, 30), "00:00:00:00")  # no minus on a time that shows frame 0
        # Non-drop at 29.97: one hour on the clock is 3.6 s short of an hour of timecode.
        self.assertEqual(format_tc(HOUR_MS, "30000/1001"), "00:59:56:12")
        self.assertEqual(format_tc(ms_of(119, 120), 120), "00:00:00:119")

    def test_seconds_text(self):
        self.assertEqual(format_tc(12_345, 30, show="seconds"), "12.345 s")
        self.assertEqual(format_tc(0, 30, show="seconds"), "0.000 s")
        self.assertEqual(format_tc(-1_500, 30, show="seconds"), "-1.500 s")
        self.assertEqual(format_tc(3_723_004, 30, show="seconds"), "3723.004 s")
        with self.assertRaises(ValueError):
            format_tc(0, 30, show="frames")

    def test_every_typed_form_at_every_rate(self):
        for fps in RATES:
            with self.subTest(fps=fps):
                base = timecode_base(fps)
                self.assertEqual(parse_tc("01:02:03:04", fps), ms_of(((1 * 60 + 2) * 60 + 3) * base + 4, fps))
                self.assertEqual(parse_tc("2:03:04", fps), ms_of((2 * 60 + 3) * base + 4, fps))
                self.assertEqual(parse_tc("3:04", fps), ms_of(3 * base + 4, fps))
                self.assertEqual(parse_tc("90:00", fps), ms_of(90 * base, fps))
                self.assertEqual(parse_tc("125f", fps), ms_of(125, fps))
                self.assertEqual(parse_tc(" 125 F ", fps), ms_of(125, fps))
                self.assertEqual(parse_tc("12.5s", fps), 12_500)
                self.assertEqual(parse_tc("12.5", fps), 12_500)
                self.assertEqual(parse_tc("12", fps), 12_000)
                self.assertEqual(parse_tc(".25 s", fps), 250)
                now = ms_of(100, fps)
                self.assertEqual(parse_tc("+10f", fps, now_ms=now), ms_of(110, fps))
                self.assertEqual(parse_tc("-10f", fps, now_ms=now), ms_of(90, fps))
                self.assertEqual(parse_tc("-0:05", fps, now_ms=now), ms_of(95, fps))
                self.assertEqual(parse_tc("+1:00", fps, now_ms=now), ms_of(100 + base, fps))
                self.assertEqual(parse_tc("-1s", fps, now_ms=5_000), 4_000)
                self.assertEqual(parse_tc("+2", fps, now_ms=100), 2_100)
                self.assertEqual(parse_tc("\u22122s", fps, now_ms=5_000), 3_000)  # a typographic minus

    def test_what_is_shown_reads_back(self):
        for fps in RATES:
            with self.subTest(fps=fps):
                for ms in list(range(0, 3_000, 7)) + [59_999, 60_060, 599_999, HOUR_MS, HOUR_MS + 1234]:
                    self.assertEqual(parse_tc(format_tc(ms, fps), fps), ms_of(frame_of(ms, fps), fps))
                    self.assertEqual(parse_tc(format_tc(ms, fps, show="seconds"), fps), ms)

    def test_refusals_say_what_to_type(self):
        cases = {"": "Type a time", "   ": "Type a time", "abc": "is not a time", "1e5": "is not a time",
                 "12.5.3": "is not a time", "5 ff": "is not a time", "+": "is not a time", "1:-2": "is not a time",
                 "3:30": "frames part (30) must be 0 to 29 at 30 fps", "1:60:00": "seconds part (60)",
                 "1:60:00:00": "minutes part (60)", "1:2:3:4:5": "at most four parts"}
        for text, words in cases.items():
            with self.subTest(text=text):
                with self.assertRaises(ValueError) as caught:
                    parse_tc(text, 30)
                sentence = str(caught.exception)
                self.assertIn(words, sentence)
                self.assertTrue(sentence[0].isupper() or sentence[0] == '"')
                self.assertTrue(sentence.endswith("."))
        with self.assertRaises(ValueError) as caught:
            parse_tc("1:30", "30000/1001")
        self.assertIn("0 to 29 at 29.97 fps", str(caught.exception))
        with self.assertRaises(ValueError):
            parse_tc(None, 30)


class TimeDisplayPreferenceTests(unittest.TestCase):
    def test_preference_defaults_to_timecode_and_is_saved(self):
        self.assertEqual(preferences.Preferences().time_display, "timecode")
        self.assertEqual(preferences.TIME_DISPLAYS, timecode.TIME_DISPLAYS)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "preferences.json"
            preferences.save_preferences(path, preferences.Preferences(time_display="seconds"))
            self.assertEqual(preferences.load_preferences(path).time_display, "seconds")
        self.assertEqual(preferences.Preferences(time_display="frames").validated().time_display, "timecode")


class TimecodeEditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        set_time_display("timecode")
        self.host = QWidget()
        layout = QVBoxLayout(self.host)
        self.edit = TimecodeEdit(fps=30)
        self.other = QLineEdit()
        layout.addWidget(self.edit)
        layout.addWidget(self.other)
        self.host.show()
        self.host.activateWindow()
        QTest.qWaitForWindowActive(self.host)
        self.values, self.refusals = [], []
        self.edit.valueChanged.connect(self.values.append)
        self.edit.refused.connect(self.refusals.append)

    def tearDown(self):
        set_time_display("timecode")
        # A key click with Shift leaves Qt's application-wide modifier state at Shift (the release carries it);
        # a plain release resets it, so a later test's clicks and selections are not Shift-clicks.
        QTest.keyRelease(self.edit, Qt.Key.Key_Shift)
        self.host.close()
        self.host.deleteLater()
        self.app.processEvents()

    def type_text(self, text, key=Qt.Key.Key_Return):
        self.edit.setFocus()
        self.edit.selectAll()
        QTest.keyClicks(self.edit, text)
        if key is not None:
            QTest.keyClick(self.edit, key)

    def test_typing_a_timecode_and_enter_changes_it_once(self):
        self.type_text("1:02:03:04")
        expected = ms_of(((1 * 60 + 2) * 60 + 3) * 30 + 4, 30)
        self.assertEqual(self.values, [expected])
        self.assertEqual((self.edit.ms(), self.edit.text()), (expected, "01:02:03:04"))
        QTest.keyClick(self.edit, Qt.Key.Key_Return)  # Enter again with nothing new: nothing happens
        self.assertEqual(self.values, [expected])
        self.type_text("125f")
        self.assertEqual(self.values, [expected, ms_of(125, 30)])
        self.assertEqual(self.edit.text(), "00:00:04:05")

    def test_up_and_down_step_one_frame_and_shift_one_second(self):
        self.edit.set_fps("30000/1001")
        self.edit.set_ms(ms_of(10, "30000/1001"))
        self.assertEqual(self.values, [])  # set_ms never emits
        QTest.keyClick(self.edit, Qt.Key.Key_Up)
        QTest.keyClick(self.edit, Qt.Key.Key_Down)
        QTest.keyClick(self.edit, Qt.Key.Key_Down)
        QTest.keyClick(self.edit, Qt.Key.Key_Up, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.values, [ms_of(k, "30000/1001") for k in (11, 10, 9, 39)])
        self.assertEqual(self.edit.text(), "00:00:01:09")

    def test_a_time_between_frames_is_kept_until_changed(self):
        self.edit.set_ms(20)  # between frame starts: shows the frame the preview shows
        self.assertEqual(self.edit.text(), "00:00:00:01")
        self.edit.setFocus()
        QTest.keyClick(self.edit, Qt.Key.Key_Return)
        self.assertEqual((self.values, self.edit.ms()), ([], 20))
        QTest.keyClick(self.edit, Qt.Key.Key_Up)
        self.assertEqual(self.values, [67])

    def test_typing_relative_times(self):
        self.edit.set_ms(ms_of(100, 30))
        self.type_text("+10f")
        self.type_text("-1s")
        self.assertEqual(self.values, [ms_of(110, 30), ms_of(110, 30) - 1000])

    def test_a_time_it_cannot_read_is_refused_with_the_reason(self):
        self.edit.set_ms(1000)
        self.type_text("3:45")
        self.assertEqual(self.values, [])
        self.assertEqual(len(self.refusals), 1)
        self.assertIn("frames part (45) must be 0 to 29", self.refusals[0])
        self.assertEqual((self.edit.ms(), self.edit.text()), (1000, "3:45"))  # left to correct
        self.assertTrue(self.edit.property("invalid"))
        QTest.keyClick(self.edit, Qt.Key.Key_Escape)
        self.assertEqual(self.edit.text(), "00:00:01:00")
        self.assertFalse(self.edit.property("invalid"))
        self.type_text("nonsense", key=None)
        self.other.setFocus()  # leaving the field with a wrong time puts the shown time back
        self.assertEqual((self.values, self.edit.text(), len(self.refusals)), ([], "00:00:01:00", 2))

    def test_a_time_being_typed_survives_the_playhead_moving(self):
        self.type_text("5s", key=None)
        self.edit.set_ms(2_000)  # the window follows playback while the owner types
        self.assertEqual((self.edit.text(), self.edit.ms()), ("5s", 2_000))
        QTest.keyClick(self.edit, Qt.Key.Key_Return)
        self.assertEqual((self.values, self.edit.text()), ([5_000], "00:00:05:00"))
        self.type_text("+1s", key=None)
        self.edit.set_ms(3_000)
        QTest.keyClick(self.edit, Qt.Key.Key_Return)  # relative to where the playhead is now
        self.assertEqual(self.values, [5_000, 4_000])

    def test_leaving_the_field_applies_a_typed_time(self):
        self.type_text("125f", key=None)
        # The field's own right-click menu takes the focus for a moment: nothing is applied yet.
        QApplication.sendEvent(self.edit, QFocusEvent(QEvent.Type.FocusOut, Qt.FocusReason.PopupFocusReason))
        self.assertEqual((self.values, self.edit.text()), ([], "125f"))
        self.other.setFocus()
        self.assertEqual(self.values, [ms_of(125, 30)])

    def test_the_range_holds_the_time(self):
        self.edit.set_range(1000, 5000)
        self.assertEqual((self.edit.ms(), self.values), (1000, []))
        self.type_text("10s")
        self.assertEqual(self.values, [5000])
        self.edit.set_ms(1000)
        QTest.keyClick(self.edit, Qt.Key.Key_Down)
        self.type_text("-2s")
        self.assertEqual(self.values, [5000])  # already at the earliest time: nothing to change
        with self.assertRaises(ValueError):
            self.edit.set_range(5, 1)

    def test_changing_the_rate_redraws_the_frames(self):
        self.edit.set_ms(500)
        self.assertEqual(self.edit.text(), "00:00:00:15")
        self.edit.set_fps(25)
        self.assertEqual(self.edit.text(), "00:00:00:12")  # 12.5 frames: the preview shows frame 12
        self.assertEqual(self.values, [])

    def test_every_time_field_follows_the_time_display(self):
        second = TimecodeEdit(self.host, fps=25, ms=12_345)
        self.edit.set_ms(1_500)
        set_time_display("seconds")
        self.assertEqual(time_display(), "seconds")
        self.assertEqual((self.edit.text(), second.text()), ("1.500 s", "12.345 s"))
        later = TimecodeEdit(fps=30, ms=250)
        self.assertEqual(later.text(), "0.250 s")
        self.type_text("3:04")  # a timecode typed while seconds are shown still means seconds:frames
        self.assertEqual((self.values[-1], self.edit.text()), (ms_of(94, 30), "3.133 s"))
        set_time_display("timecode")
        self.assertEqual((self.edit.text(), second.text(), later.text()), ("00:00:03:04", "00:00:12:09",
                                                                           "00:00:00:08"))
        with self.assertRaises(ValueError):
            set_time_display("frames")
        later.deleteLater()

    def test_two_fields_fit_side_by_side_in_a_320_px_panel(self):
        panel = QWidget()
        # The offscreen test font draws every character as wide as the font is tall; 7 px boxes are about as wide
        # as the digits of Segoe UI 9 pt, the app's font.
        font = QFont(panel.font())
        font.setPixelSize(7)
        panel.setFont(font)
        row = QHBoxLayout(panel)
        first, second = TimecodeEdit(fps=30, ms=HOUR_MS), TimecodeEdit(fps=30, ms=HOUR_MS)
        for label, field in (("Start", first), ("In", second)):
            row.addWidget(QLabel(label))
            row.addWidget(field)
        panel.resize(320, 40)
        panel.show()
        self.app.processEvents()
        for field in (first, second):
            metrics = field.fontMetrics()
            self.assertLessEqual(field.sizeHint().width(), metrics.horizontalAdvance("-00:00:00:00") + 24)
            self.assertGreaterEqual(field.width(), metrics.horizontalAdvance(field.text()) + 8)
        panel.close()
        panel.deleteLater()


if __name__ == "__main__":
    unittest.main()
