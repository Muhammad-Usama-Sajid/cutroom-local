"""Row 6 of UI_GAP_LIST (docs/STEP16_DAILY_TOOLS.md): numbers you drag, type or step, with a reset arrow.

The window runs one command for each committed value, so these tests hold the widget to one committed signal per
gesture (mouse let go, Enter, leaving the typing box, the reset arrow, a released key), and none while dragging.
"""

import math
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QFont, QKeyEvent, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from hot_number import MIXED_TEXT, AngleDial, HotNumber

LEFT = Qt.MouseButton.LeftButton
NONE = Qt.KeyboardModifier.NoModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier
CTRL = Qt.KeyboardModifier.ControlModifier


def move(widget, x, y, modifiers=NONE):
    """A mouse move with the left button held and the given keys down (QTest.mouseMove cannot carry keys)."""
    point = QPointF(x, y)
    event = QMouseEvent(QEvent.Type.MouseMove, point, widget.mapToGlobal(point), Qt.MouseButton.NoButton, LEFT,
                        modifiers)
    QApplication.sendEvent(widget, event)


def drag(widget, start_x, end_x, modifiers=NONE, steps=5):
    y = widget.height() // 2
    QTest.mousePress(widget, LEFT, modifiers, QPoint(start_x, y))
    for index in range(1, steps + 1):
        move(widget, start_x + (end_x - start_x) * index / steps, y, modifiers)
    QTest.mouseRelease(widget, LEFT, modifiers, QPoint(end_x, y))


class Recorder:
    def __init__(self, widget):
        self.live, self.committed, self.refused = [], [], []
        widget.valueChanged.connect(self.live.append)
        widget.committed.connect(self.committed.append)
        widget.refused.connect(self.refused.append)


class HotNumberTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.host = QWidget()
        layout = QVBoxLayout(self.host)
        self.number = HotNumber(value=10, lo=0, hi=100, decimals=0)
        self.other = QLineEdit()
        layout.addWidget(self.number)
        layout.addWidget(self.other)
        self.host.resize(300, 80)
        self.host.show()
        self.host.activateWindow()
        QTest.qWaitForWindowActive(self.host)
        self.signals = Recorder(self.number)

    def tearDown(self):
        self.host.close()
        self.host.deleteLater()
        self.app.processEvents()

    def test_dragging_right_changes_it_live_and_commits_once_on_release(self):
        drag(self.number, 10, 30)
        self.assertEqual(self.number.value(), 30.0)
        self.assertEqual(self.signals.committed, [30.0])
        self.assertGreater(len(self.signals.live), 1)
        self.assertEqual(self.signals.live, sorted(self.signals.live))
        self.assertEqual(self.signals.live[-1], 30.0)
        drag(self.number, 40, 15)  # left makes it smaller
        self.assertEqual(self.signals.committed, [30.0, 5.0])

    def test_nothing_is_committed_while_the_button_is_held(self):
        y = self.number.height() // 2
        QTest.mousePress(self.number, LEFT, NONE, QPoint(10, y))
        QTest.mouseMove(self.number, QPoint(25, y))
        QTest.mouseMove(self.number, QPoint(40, y))
        self.assertEqual((self.number.value(), self.signals.committed), (40.0, []))
        self.assertEqual(self.signals.live[-1], 40.0)
        QTest.mouseRelease(self.number, LEFT, NONE, QPoint(40, y))
        self.assertEqual(self.signals.committed, [40.0])

    def test_shift_is_ten_times_faster_and_ctrl_ten_times_finer(self):
        drag(self.number, 10, 15, SHIFT)
        self.assertEqual(self.signals.committed, [60.0])
        self.number.set_decimals(1)
        drag(self.number, 10, 30, CTRL)
        self.assertEqual(self.signals.committed, [60.0, 62.0])
        self.number.set_step(0.5)
        drag(self.number, 30, 10)
        self.assertEqual(self.signals.committed, [60.0, 62.0, 52.0])

    def test_fine_steps_add_up_even_when_fewer_decimals_are_shown(self):
        drag(self.number, 10, 40, CTRL, steps=30)  # 30 px x 0.1: each pixel alone would round away
        self.assertEqual(self.signals.committed, [13.0])

    def test_a_drag_stops_at_the_range_and_turns_back_at_once(self):
        drag(self.number, 10, 500)
        self.assertEqual(self.signals.committed, [100.0])
        y = self.number.height() // 2
        QTest.mousePress(self.number, LEFT, NONE, QPoint(10, y))
        move(self.number, 400, y)
        move(self.number, 390, y)
        QTest.mouseRelease(self.number, LEFT, NONE, QPoint(390, y))
        self.assertEqual(self.signals.committed, [100.0, 90.0])

    def test_a_drag_that_comes_back_to_where_it_started_commits_nothing(self):
        y = self.number.height() // 2
        QTest.mousePress(self.number, LEFT, NONE, QPoint(10, y))
        move(self.number, 30, y)
        move(self.number, 10, y)
        QTest.mouseRelease(self.number, LEFT, NONE, QPoint(10, y))
        self.assertEqual((self.signals.live, self.signals.committed), ([30.0, 10.0], []))

    def test_a_click_opens_the_typing_box_and_enter_commits(self):
        y = self.number.height() // 2
        QTest.mousePress(self.number, LEFT, NONE, QPoint(10, y))
        move(self.number, 12, y)  # under the drag threshold: still a click
        QTest.mouseRelease(self.number, LEFT, NONE, QPoint(12, y))
        self.assertTrue(self.number.editor.isVisible())
        self.assertEqual(self.number.editor.text(), "10")
        self.assertEqual((self.signals.live, self.signals.committed), ([], []))
        self.number.editor.selectAll()
        QTest.keyClicks(self.number.editor, "42")
        QTest.keyClick(self.number.editor, Qt.Key.Key_Return)
        self.assertFalse(self.number.editor.isVisible())
        self.assertEqual((self.number.value(), self.signals.live, self.signals.committed), (42.0, [42.0], [42.0]))

    def test_typing_takes_the_suffix_clamps_and_refuses_words(self):
        self.number.set_suffix(" %")
        self.assertEqual(self.number.text(), "10 %")
        for typed, expected in (("50 %", 50.0), ("50%", 50.0), ("250", 100.0), ("-4", 0.0), ("\u221215", 0.0)):
            with self.subTest(typed=typed):
                self.number.set_value(20)
                self.number._start_typing()
                self.number.editor.setText(typed)
                QTest.keyClick(self.number.editor, Qt.Key.Key_Return)
                self.assertEqual(self.number.value(), expected)
        before = list(self.signals.committed)
        self.number._start_typing()
        self.number.editor.setText("abc")
        QTest.keyClick(self.number.editor, Qt.Key.Key_Return)
        self.assertTrue(self.number.editor.isVisible())  # left open to correct
        self.assertEqual(self.signals.refused, ["Type a number, such as 12.5."])
        QTest.keyClick(self.number.editor, Qt.Key.Key_Escape)
        self.assertFalse(self.number.editor.isVisible())
        self.assertEqual(self.signals.committed, before)

    def test_leaving_the_typing_box_commits_once(self):
        self.number._start_typing()
        self.number.editor.setText("7")
        self.other.setFocus()
        self.app.processEvents()
        self.assertFalse(self.number.editor.isVisible())
        self.assertEqual(self.signals.committed, [7.0])
        self.number._start_typing()
        self.number.editor.setText("nonsense")
        self.other.setFocus()
        self.app.processEvents()
        self.assertEqual((self.number.value(), self.signals.committed), (7.0, [7.0]))
        self.assertEqual(len(self.signals.refused), 1)

    def test_up_and_down_step_and_commit_when_the_key_is_let_go(self):
        self.number.setFocus()
        QTest.keyClick(self.number, Qt.Key.Key_Up)
        QTest.keyClick(self.number, Qt.Key.Key_Up, SHIFT)
        QTest.keyClick(self.number, Qt.Key.Key_Down)
        self.assertEqual(self.signals.committed, [11.0, 21.0, 20.0])
        # A held key repeats its press: one change, one commit when it is let go.
        for repeat in (False, True, True, True):
            QApplication.sendEvent(self.number, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Up, NONE, "", repeat))
            if repeat:
                QApplication.sendEvent(self.number,
                                       QKeyEvent(QEvent.Type.KeyRelease, Qt.Key.Key_Up, NONE, "", True))
        self.assertEqual(self.number.value(), 24.0)
        self.assertEqual(self.signals.committed, [11.0, 21.0, 20.0])
        QApplication.sendEvent(self.number, QKeyEvent(QEvent.Type.KeyRelease, Qt.Key.Key_Up, NONE, "", False))
        self.assertEqual(self.signals.committed, [11.0, 21.0, 20.0, 24.0])
        QTest.keyClick(self.number, Qt.Key.Key_Return)  # Enter opens the typing box
        self.assertTrue(self.number.editor.isVisible())

    def test_the_reset_arrow_puts_the_default_back_once(self):
        self.assertTrue(self.number.reset_button.isHidden())  # no default yet: no arrow
        self.number.set_default(0)
        self.assertFalse(self.number.reset_button.isHidden())
        self.assertTrue(self.number.reset_button.isEnabled())
        self.assertIn("(0)", self.number.reset_button.toolTip())
        QTest.mouseClick(self.number.reset_button, LEFT)
        self.assertEqual((self.number.value(), self.signals.live, self.signals.committed), (0.0, [0.0], [0.0]))
        self.assertFalse(self.number.reset_button.isEnabled())
        self.number.reset()  # already at the default: nothing
        self.assertEqual(self.signals.committed, [0.0])

    def test_mixed_values_show_a_dash_until_changed(self):
        self.number.set_default(0)
        self.number.set_value(5)
        self.number.set_mixed(True)
        self.assertEqual((self.number.text(), self.number.value(), self.number.is_mixed()), (MIXED_TEXT, 5.0, True))
        self.assertEqual(self.signals.live, [])
        # Clicking and pressing Enter on the empty box changes nothing.
        self.number._start_typing()
        self.assertEqual((self.number.editor.text(), self.number.editor.placeholderText()), ("", MIXED_TEXT))
        QTest.keyClick(self.number.editor, Qt.Key.Key_Return)
        self.assertEqual((self.number.is_mixed(), self.signals.committed), (True, []))
        drag(self.number, 10, 13)
        self.assertEqual((self.number.is_mixed(), self.number.text(), self.signals.committed), (False, "8", [8.0]))
        # The reset arrow commits even when the hidden value already is the default: every clip gets it.
        self.number.set_value(0)
        self.number.set_mixed(True)
        self.assertTrue(self.number.reset_button.isEnabled())
        self.number.reset_button.click()
        self.assertEqual((self.number.is_mixed(), self.signals.committed), (False, [8.0, 0.0]))
        self.number.set_mixed(True)
        self.number.set_value(3)  # set_value shows one value again
        self.assertFalse(self.number.is_mixed())

    def test_settings_and_refusals(self):
        self.number.set_range(20, 50)
        self.assertEqual(self.number.value(), 20.0)  # moved inside, silently
        self.assertEqual(self.signals.live, [])
        number = HotNumber(value=1.25, decimals=2, suffix=" px", default=0)
        self.assertEqual(number.text(), "1.25 px")
        self.assertEqual(number.step(), 1.0)  # one whole unit per pixel unless set_step says otherwise
        number.set_value(-0.001)
        self.assertEqual(number.text(), "0.00 px")  # never "-0.00"
        for call in (lambda: number.set_range(5, 1), lambda: number.set_decimals(9), lambda: number.set_step(0),
                     lambda: number.set_value(math.nan), lambda: number.set_value("4")):
            with self.assertRaises(ValueError):
                call()

    def test_a_disabled_number_ignores_the_mouse(self):
        self.number.setEnabled(False)
        drag(self.number, 10, 40)
        self.assertEqual((self.number.value(), self.signals.live, self.signals.committed), (10.0, [], []))
        self.assertFalse(self.number.editor.isVisible())

    def test_it_fits_a_320_px_panel_row(self):
        panel = QWidget()
        font = QFont(panel.font())
        font.setPixelSize(7)  # offscreen characters are boxes as wide as the font is tall; 7 px is like Segoe UI
        panel.setFont(font)
        row = QHBoxLayout(panel)  # the widest row a Properties panel has: Position X and Y side by side
        row.addWidget(QLabel("Position"))
        numbers = [HotNumber(value=value, lo=-32768, hi=32768, decimals=1, suffix=" px", default=0)
                   for value in (-1920.5, 1080.0)]
        for number in numbers:
            row.addWidget(number)
        panel.resize(320, 40)
        panel.show()
        self.app.processEvents()
        for number in numbers:
            text_width = number.fontMetrics().horizontalAdvance(number.text())
            self.assertGreaterEqual(number._text_rect().width(), text_width + 4)
            self.assertLessEqual(number.sizeHint().width(), number.fontMetrics().horizontalAdvance("0" * 10) + 40)
        panel.close()
        panel.deleteLater()


class AngleDialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.dial = AngleDial()
        self.dial.resize(160, 30)
        self.dial.show()
        self.app.processEvents()
        self.signals = Recorder(self.dial)
        size = self.dial.face.width()
        centre = size // 2
        self.points = {"right": QPoint(size - 2, centre), "bottom": QPoint(centre, size - 2),
                       "left": QPoint(2, centre), "top": QPoint(centre, 2)}

    def tearDown(self):
        self.dial.close()
        self.dial.deleteLater()
        self.app.processEvents()

    def test_turning_follows_the_mouse_past_a_full_circle_and_commits_once(self):
        face = self.dial.face
        QTest.mousePress(face, LEFT, NONE, self.points["right"])
        self.assertEqual(self.dial.value(), 90.0)  # the line jumps to point at the click
        for name in ("bottom", "left", "top"):
            move(face, self.points[name].x(), self.points[name].y())
        self.assertEqual(self.signals.committed, [])
        QTest.mouseRelease(face, LEFT, NONE, self.points["top"])
        self.assertEqual(self.dial.value(), 360.0)  # a whole turn and a quarter is not folded back
        self.assertEqual(self.signals.live, [90.0, 180.0, 270.0, 360.0])
        self.assertEqual(self.signals.committed, [360.0])
        self.assertEqual(self.dial.text(), "360.0\u00b0")

    def test_shift_turns_in_steps_of_15_degrees(self):
        face = self.dial.face
        centre = face.width() // 2
        point = QPoint(centre + 10, centre - 8)  # 51.3 degrees from straight up
        QTest.mousePress(face, LEFT, NONE, point)
        QTest.mouseRelease(face, LEFT, NONE, point)
        self.assertEqual(self.signals.committed, [round(math.degrees(math.atan2(10, 8)), 1)])
        self.dial.set_value(0)
        QTest.mousePress(face, LEFT, SHIFT, point)
        QTest.mouseRelease(face, LEFT, SHIFT, point)
        self.assertEqual(self.signals.committed[-1], 45.0)

    def test_the_number_beside_it_drags_types_and_resets(self):
        number = self.dial.number
        drag(number, 10, 40)
        self.assertEqual(self.signals.committed, [30.0])
        self.dial.reset()
        self.assertEqual((self.dial.value(), self.signals.committed), (0.0, [30.0, 0.0]))
        self.dial.set_value(12.5)
        self.dial.set_mixed(True)
        self.assertEqual((self.dial.text(), self.dial.is_mixed()), (MIXED_TEXT, True))
        QTest.mousePress(self.dial.face, LEFT, NONE, self.points["bottom"])
        QTest.mouseRelease(self.dial.face, LEFT, NONE, self.points["bottom"])
        self.assertEqual((self.dial.is_mixed(), self.signals.committed[-1]), (False, 180.0))
        self.dial.set_range(-90, 90)
        self.assertEqual(self.dial.value(), 90.0)

    def test_the_range_holds_the_turn(self):
        self.dial.set_range(0, 100)
        face = self.dial.face
        QTest.mousePress(face, LEFT, NONE, self.points["right"])
        move(face, self.points["bottom"].x(), self.points["bottom"].y())
        QTest.mouseRelease(face, LEFT, NONE, self.points["bottom"])
        self.assertEqual(self.signals.committed, [100.0])


if __name__ == "__main__":
    unittest.main()
