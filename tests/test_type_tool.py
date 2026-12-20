"""The Type tool on the Program monitor (canvas_tools.CanvasTools; UI_GAP_LIST.md row 17, docs/STEP16_BATCH2.md
section 4).

With the Type tool on, a click on the picture opens a text box at that point and the owner types on the picture.
Enter, Esc or a click outside the box ends typing, and the words go out ONCE through typeRequested with the click
point in sequence pixels - right at any zoom and with the view panned. Nothing typed sends nothing. With the tool
off, a click does nothing new. The monitor here is a real CanvasView in a small window, without the editor.
"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget

from canvas_tools import CanvasTools
from canvas_view import CanvasView
from effects import Graphic


class TypeToolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = QWidget()
        layout = QVBoxLayout(self.window)
        self.canvas = CanvasView()
        self.elsewhere = QLineEdit()  # another place in the window to click
        layout.addWidget(self.canvas, 1)
        layout.addWidget(self.elsewhere)
        self.window.resize(800, 560)
        self.window.show()
        self.canvas.set_context(1920, 1080, mode="timeline")
        self.tools = CanvasTools(self.canvas)
        self.typed, self.messages = [], []
        self.tools.typeRequested.connect(lambda words, x, y: self.typed.append((words, x, y)))
        self.tools.statusMessage.connect(self.messages.append)
        self.app.processEvents()

    def tearDown(self):
        QTest.keyRelease(self.window, Qt.Key.Key_Shift)  # Qt keeps a pressed modifier for the whole application.
        self.viewport.removeEventFilter(self.tools)  # The tools outlive this test's monitor: let go of it first.
        self.tools.deleteLater()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    @property
    def viewport(self):
        return self.canvas.viewport()

    def click(self, x, y, widget=None):
        QTest.mouseClick(widget or self.viewport, Qt.MouseButton.LeftButton, pos=QPoint(x, y))
        self.app.processEvents()

    def zoom_and_pan(self):
        """50 % zoom with the view scrolled 100 px right and 40 px down: one viewport pixel is two sequence pixels."""
        self.canvas.set_zoom(0.5)
        self.app.processEvents()
        self.assertEqual((self.canvas._origin.x(), self.canvas._origin.y()), (24.0, 24.0),
                         "The picture is bigger than the view, so it starts at the 24 px margin")
        self.canvas.horizontalScrollBar().setValue(100)
        self.canvas.verticalScrollBar().setValue(40)
        self.app.processEvents()
        self.assertEqual((self.canvas.horizontalScrollBar().value(), self.canvas.verticalScrollBar().value()),
                         (100, 40))

    def open_box(self, x=300, y=200):
        self.tools.set_type_mode(True)
        self.click(x, y)
        self.assertTrue(self.tools.typing, "A click on the picture opens a text box")
        return self.tools.type_box

    def focus_window(self):
        self.window.activateWindow()
        self.assertTrue(QTest.qWaitForWindowActive(self.window, 2000))

    # ----- where the words go
    def test_a_click_gives_sequence_pixels_at_any_zoom_and_pan(self):
        self.zoom_and_pan()
        box = self.open_box(300, 200)
        self.assertEqual(self.tools.sequence_point(QPoint(300, 200).toPointF()),
                         ((300 - 24 + 100) / 0.5, (200 - 24 + 40) / 0.5))
        inset = box.document().documentMargin() + 1
        self.assertEqual((box.x(), box.y()), (round(300 - inset), round(200 - inset)),
                         "The box opens where the click was")
        QTest.keyClicks(box, "Hello")
        self.assertEqual(self.typed, [], "Typing alone sends nothing")
        QTest.keyClick(box, Qt.Key.Key_Return)
        self.assertEqual(self.typed, [("Hello", 752.0, 432.0)])
        self.assertFalse(self.tools.typing)
        self.assertTrue(box.isHidden(), "The box goes when typing ends")

    def test_the_box_stays_on_the_same_place_of_the_picture_when_the_view_zooms(self):
        self.zoom_and_pan()
        self.tools.set_type_look(Graphic(font_size=64, color="#ffcc00", font_family="Arial"))
        box = self.open_box(300, 200)
        self.assertEqual(box.font().pixelSize(), 32, "64 px letters at 50 % show 32 px high")
        self.assertIn("#ffcc00", box.styleSheet(), "In the look's colour")
        self.canvas.set_zoom(0.25)
        self.app.processEvents()
        corner = self.canvas._point(752.0, 432.0)
        inset = box.document().documentMargin() + 1
        self.assertEqual((box.x(), box.y()), (round(corner.x() - inset), round(corner.y() - inset)))
        self.assertEqual(box.font().pixelSize(), 16)
        QTest.keyClicks(box, "Still here")
        QTest.keyClick(box, Qt.Key.Key_Enter)
        self.assertEqual(self.typed, [("Still here", 752.0, 432.0)], "The point is the click's, not the new view's")

    def test_a_click_at_full_size_without_panning(self):
        self.canvas.set_zoom(1.0)
        self.app.processEvents()
        self.canvas.horizontalScrollBar().setValue(0)
        self.canvas.verticalScrollBar().setValue(0)
        box = self.open_box(124, 74)
        QTest.keyClicks(box, "A")
        QTest.keyClick(box, Qt.Key.Key_Return)
        self.assertEqual(self.typed, [("A", 100.0, 50.0)])

    # ----- how typing ends
    def test_enter_sends_the_words_once(self):
        box = self.open_box()
        QTest.keyClicks(box, "Once")
        QTest.keyClick(box, Qt.Key.Key_Return)
        QTest.keyClick(box, Qt.Key.Key_Return)
        self.tools.finish_typing()
        self.tools.set_type_mode(False)
        self.app.processEvents()
        self.assertEqual([words for words, _x, _y in self.typed], ["Once"])

    def test_esc_with_words_sends_them_and_esc_with_none_sends_nothing(self):
        box = self.open_box()
        QTest.keyClicks(box, "Kept")
        QTest.keyClick(box, Qt.Key.Key_Escape)
        self.assertEqual([words for words, _x, _y in self.typed], ["Kept"])
        self.assertFalse(self.tools.typing)
        box = self.open_box(320, 220)
        QTest.keyClick(box, Qt.Key.Key_Escape)
        self.assertEqual(len(self.typed), 1, "An empty box adds nothing")
        self.assertFalse(self.tools.typing)
        self.assertIn("Nothing was typed, so no title was added.", self.messages)
        box = self.open_box(340, 240)
        QTest.keyClicks(box, "   ")
        QTest.keyClick(box, Qt.Key.Key_Return)
        self.assertEqual(len(self.typed), 1, "Spaces only are nothing too")

    def test_shift_enter_starts_a_new_line_and_spaces_around_are_dropped(self):
        box = self.open_box()
        QTest.keyClicks(box, "  First line")
        QTest.keyClick(box, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        self.assertTrue(self.tools.typing, "Shift+Enter does not end typing")
        QTest.keyClicks(box, "Second line ")
        QTest.keyClick(box, Qt.Key.Key_Return)
        self.assertEqual([words for words, _x, _y in self.typed], ["First line\nSecond line"])

    def test_urdu_from_an_input_method(self):
        box = self.open_box()
        event = QInputMethodEvent("", [])
        event.setCommitString("سلام دنیا")
        QApplication.sendEvent(box, event)
        QTest.keyClick(box, Qt.Key.Key_Return)
        self.assertEqual([words for words, _x, _y in self.typed], ["سلام دنیا"], "Written as typed")

    def test_a_click_outside_the_box_ends_typing_and_opens_no_second_box(self):
        self.focus_window()
        box = self.open_box(300, 200)
        self.app.processEvents()
        QTest.keyClicks(box, "Clicked away")
        self.click(500, 300)
        self.assertEqual([words for words, _x, _y in self.typed], ["Clicked away"])
        self.assertFalse(self.tools.typing, "That click only ended typing")
        self.click(500, 300)
        self.assertTrue(self.tools.typing, "The next click opens a new box")
        self.assertEqual(len(self.typed), 1)

    def test_leaving_for_another_panel_ends_typing(self):
        self.focus_window()
        box = self.open_box()
        self.app.processEvents()
        self.assertTrue(box.hasFocus(), "The box takes the keyboard")
        QTest.keyClicks(box, "Left behind")
        self.click(5, 5, self.elsewhere)
        self.assertEqual([words for words, _x, _y in self.typed], ["Left behind"])
        self.assertFalse(self.tools.typing)
        self.click(300, 200)
        self.assertTrue(self.tools.typing, "Back on the monitor a click opens a box at once")

    # ----- when a click does nothing
    def test_with_the_type_tool_off_clicks_are_ignored(self):
        self.click(300, 200)
        self.assertFalse(self.tools.typing)
        self.assertFalse(self.tools.type_mode)
        box = self.open_box()
        QTest.keyClicks(box, "Switched off")
        self.tools.set_type_mode(False)  # Pressing V while typing ends typing as Enter does.
        self.assertEqual([words for words, _x, _y in self.typed], ["Switched off"])
        self.click(300, 200)
        self.assertFalse(self.tools.typing, "Off again: no box")
        self.assertEqual(len(self.typed), 1)

    def test_no_box_off_the_picture_while_playing_or_on_the_source_view(self):
        self.canvas.set_zoom(0.25)  # The picture (480 x 270) sits in the middle of the view.
        self.app.processEvents()
        self.tools.set_type_mode(True)
        self.click(3, 3)
        self.assertFalse(self.tools.typing)
        self.assertIn("Click on the picture itself to place the words.", self.messages)
        middle = self.canvas.canvas_rect().center().toPoint()
        self.tools.enabled = False  # The window does this while playing.
        self.click(middle.x(), middle.y())
        self.assertFalse(self.tools.typing)
        self.assertIn("Stop playback, then click on the picture to type.", self.messages)
        self.tools.enabled = True
        self.canvas.set_context(1920, 1080, mode="source")
        self.click(middle.x(), middle.y())
        self.assertFalse(self.tools.typing, "The source view is not typed on")
        self.canvas.set_context(1920, 1080, mode="timeline")
        self.click(middle.x(), middle.y())
        self.assertTrue(self.tools.typing)
        self.assertEqual(self.typed, [])

    def test_the_type_tool_hides_the_handles_and_brings_them_back(self):
        from command_fixtures import basic
        editor, refs = basic()
        project = editor.project
        clip = project.clip(refs["title"])
        self.tools.set_context(project, clip, 1000)
        self.assertEqual(self.tools.tool, "graphic")
        self.assertTrue(self.tools._handles)
        self.tools.set_type_mode(True)
        self.assertEqual(self.tools._handles, [], "Typing, not moving: no handles to catch the click")
        self.tools.set_type_mode(False)
        self.assertTrue(self.tools._handles)


if __name__ == "__main__":
    unittest.main()
