"""Dropdowns stay open after the click that opens them (owner report, 2026-11-04 and 2026-11-06:
"the list closes right after my click").

Two causes, both covered here:
- With Fusion and the app stylesheet the list used to open ON TOP of its box, with the current
  item under the mouse, so the release of the opening click could land on that item, pick it and
  close the list. The theme now opens lists below the box, like Windows does.
- Qt closes a list when the opening click is released outside it after the double-click
  interval (a slow or touchpad click). combo_guard swallows exactly that release, so a slow click
  leaves the list open while picking an item and clicking away still work as before."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QFont, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QStyle, QStyleOptionComboBox, QVBoxLayout, QWidget

import ui_theme


class DropdownPopupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        # The whole application look is changed for these tests, so all of it is put back afterwards: a theme
        # left behind changed the minimum sizes in every later window test (found 2026-11-06 by the docking test).
        cls.saved = (cls.app.style().name(), QFont(cls.app.font()), QPalette(cls.app.palette()), cls.app.styleSheet())
        ui_theme.apply_theme(cls.app)

    @classmethod
    def tearDownClass(cls):
        style, font, palette, sheet = cls.saved
        cls.app.setStyleSheet(sheet)
        cls.app.setStyle(style)
        cls.app.setFont(font)
        cls.app.setPalette(palette)

    def combo(self, editable=False):
        host = QWidget()
        layout = QVBoxLayout(host)
        combo = QComboBox()
        combo.setEditable(editable)
        combo.addItems([f"Choice {n}" for n in range(8)])
        combo.setCurrentIndex(4)
        layout.addWidget(combo)
        layout.addStretch(1)
        host.resize(320, 260)
        host.show()
        self.app.processEvents()
        return host, combo

    def hold(self):
        """Longer than Qt's guard against the opening click's release (the double-click interval)."""
        QTest.qWait(max(700, QApplication.doubleClickInterval() + 200))

    def long_click(self, combo, point=None):
        """Press on the box, hold, release on the same spot. Returns whether the list is still open."""
        point = point or combo.rect().center()
        QTest.mousePress(combo, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
        self.app.processEvents()
        container = combo.view().window()
        self.assertTrue(container.isVisible(), "The press opens the list")
        self.hold()
        target = container.mapFromGlobal(combo.mapToGlobal(point))
        receiver = container.childAt(target) or container
        QTest.mouseRelease(receiver, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                           receiver.mapFrom(container, target) if receiver is not container else target)
        self.app.processEvents()
        return container.isVisible()

    def test_the_theme_opens_lists_below_their_box(self):
        host, combo = self.combo()
        try:
            option = QStyleOptionComboBox()
            self.assertFalse(combo.style().styleHint(QStyle.StyleHint.SH_ComboBox_Popup, option, combo))
            combo.showPopup()
            self.app.processEvents()
            popup = combo.view().window().geometry()
            bottom = combo.mapToGlobal(QPoint(0, combo.height())).y()
            self.assertGreaterEqual(popup.top(), bottom - 2, "The list starts at the box's bottom edge")
            combo.hidePopup()
        finally:
            host.close()

    def test_a_long_click_leaves_the_list_open(self):
        host, combo = self.combo()
        try:
            self.assertTrue(self.long_click(combo), "The list stays open after a slow click")
            self.assertEqual(combo.currentIndex(), 4, "Nothing was picked by the release")
            combo.hidePopup()
        finally:
            host.close()
        # Control: the old look (list over the box) loses the list to the same click.
        self.app.setStyleSheet(ui_theme.STYLESHEET + "\nQComboBox { combobox-popup: 1; }")
        try:
            host, combo = self.combo()
            try:
                self.assertFalse(self.long_click(combo), "With the list over the box the release closes it")
            finally:
                host.close()
        finally:
            self.app.setStyleSheet(ui_theme.STYLESHEET)

    def test_an_editable_dropdown_arrow_keeps_its_list_open(self):
        host, combo = self.combo(editable=True)
        try:
            arrow = QPoint(combo.width() - 6, combo.height() // 2)
            self.assertTrue(self.long_click(combo, arrow), "A slow click on the arrow leaves the list open")
            self.assertEqual(combo.currentIndex(), 4)
            combo.hidePopup()
        finally:
            host.close()

    def test_press_drag_release_still_picks_an_item(self):
        host, combo = self.combo()
        try:
            QTest.mousePress(combo, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, combo.rect().center())
            self.app.processEvents()
            view = combo.view()
            self.assertTrue(view.window().isVisible())
            self.hold()
            item = view.visualRect(combo.model().index(6, 0)).center()
            QTest.mouseMove(view.viewport(), item)
            self.app.processEvents()
            QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, item)
            self.app.processEvents()
            self.assertFalse(view.window().isVisible(), "Releasing on an item picks it and closes the list")
            self.assertEqual(combo.currentIndex(), 6)
        finally:
            host.close()

    def test_a_click_away_still_closes_the_list(self):
        host, combo = self.combo()
        try:
            self.assertTrue(self.long_click(combo))
            container = combo.view().window()
            away = container.mapFromGlobal(host.mapToGlobal(QPoint(8, host.height() - 8)))
            self.assertFalse(container.rect().contains(away), "The test point is outside the list")
            QTest.mouseClick(container, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, away)
            self.app.processEvents()
            self.assertFalse(container.isVisible(), "A click outside the list closes it")
            self.assertEqual(combo.currentIndex(), 4, "Nothing was picked")
        finally:
            host.close()

    def test_a_stale_flag_from_an_empty_box_never_holds_another_list_open(self):
        """A press on an empty box opens nothing but was remembered as an opening click; a release that later
        reached another box's list (opened with the keyboard) was taken for that click and swallowed, so Qt never
        saw it. The guard matches a list to its own box by identity and forgets a flag that is not for it."""
        import combo_guard
        guard = combo_guard.install(self.app)
        host, combo = self.combo()
        empty = QComboBox()
        host.layout().insertWidget(1, empty)  # Below the full box, so its list opens where the other tests' do.
        self.app.processEvents()
        try:
            QTest.mouseClick(empty, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, empty.rect().center())
            self.app.processEvents()
            self.assertIs(guard._opening, empty, "The press on the empty box is remembered; nothing opened")
            # The old guard measured the release against the stale box's hidden list, which sits wherever it was
            # last shown (or nowhere): whether Qt got the release was a matter of that position. Put it far away.
            empty.view().window().setGeometry(-5000, -5000, 10, 10)
            combo.setFocus()
            QTest.keyClick(combo, Qt.Key.Key_F4)
            self.app.processEvents()
            container = combo.view().window()
            self.assertTrue(container.isVisible(), "F4 opens the list without a mouse press")
            self.hold()
            away = container.mapFromGlobal(host.mapToGlobal(QPoint(8, host.height() - 8)))
            self.assertFalse(container.rect().contains(away), "The test point is outside the list")
            QTest.mouseRelease(container, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, away)
            self.app.processEvents()
            self.assertFalse(container.isVisible(), "Qt's own handling of a release outside the list: it closes")
            self.assertIsNone(guard._opening, "The stale flag is forgotten")
            self.assertEqual(combo.currentIndex(), 4, "Nothing was picked")
        finally:
            combo.hidePopup()
            host.close()


if __name__ == "__main__":
    unittest.main()
