"""The Templates panel as a thumbnail grid (plan v2 A6; UI_GAP row 47, part 1): one tile per template with its
preview or a card naming it, search and categories that filter the grid and the list alike, one selection shared by
both views, double-click to use, and a sentence when nothing matches.
"""

from collections import namedtuple
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from library_panels import STARTERS, TILE, TemplatesPanel

Preset = namedtuple("Preset", "kind id name")
PRESETS = [Preset("title", "p-title", "Big Title"), Preset("transition", "p-wipe", "Soft Wipe"),
           Preset("caption", "p-caption", "Urdu Caption")]


class TemplatesGridTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="cutroom-templates-grid-")
        preview = Path(self.folder.name) / "preview.png"
        image = QImage(96, 54, QImage.Format.Format_ARGB32)
        image.fill(QColor("#2358a8"))
        image.save(str(preview))
        self.panel = TemplatesPanel()
        self.panel.resize(420, 600)
        self.panel.show()
        self.panel.set_presets(PRESETS, templates=[
            {"id": "tpl-1", "name": "Lower third", "use_when": "Naming a speaker.", "preview": str(preview)}])
        self.app.processEvents()

    def tearDown(self):
        self.panel.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def tile(self, name):
        grid = self.panel.grid
        return next(grid.item(i) for i in range(grid.count()) if grid.item(i).text() == name)

    def test_one_tile_per_template_with_its_preview_or_a_card(self):
        expected = list(STARTERS) + ["Lower third", "Big Title", "Soft Wipe", "Urdu Caption"]
        self.assertEqual(self.panel.visible_names(), expected)
        self.assertEqual(self.panel.views.currentWidget(), self.panel.grid, "The grid is the first view")
        with_preview = self.tile("Lower third").icon().pixmap(TILE).toImage()
        self.assertEqual(with_preview.pixelColor(TILE.width() // 2, TILE.height() // 2).name(), "#2358a8")
        card = self.tile("Soft Wipe").icon().pixmap(TILE)
        self.assertFalse(card.isNull(), "A template without a preview gets a card, never an empty square")
        self.assertEqual(self.tile("Lower third").toolTip(), "Naming a speaker.")
        self.assertEqual(self.tile("Soft Wipe").toolTip(), "Transition: Soft Wipe")

    def test_search_and_categories_filter_the_grid_and_the_list(self):
        self.panel.search.setText("wipe")
        self.assertEqual(self.panel.visible_names(), ["Soft Wipe"])
        shown = [item.text(0) for item in self.panel._items() if not item.isHidden()]
        self.assertEqual(shown, ["Soft Wipe"], "The list hides the same items")
        self.panel.search.setText("speaker")
        self.assertEqual(self.panel.visible_names(), ["Lower third"], "The 'use when' words are searched too")
        self.panel.search.clear()
        self.panel.chips["starter"].click()
        self.assertEqual(self.panel.visible_names(), list(STARTERS))
        self.panel.chips["caption"].click()
        self.assertEqual(self.panel.visible_names(), ["Urdu Caption"])
        self.panel.search.setText("nothing like this")
        self.assertEqual(self.panel.visible_names(), [])
        self.assertTrue(self.panel.empty.isVisible(), "A sentence says nothing matches")
        self.panel.chips[""].click()
        self.panel.search.clear()
        self.assertFalse(self.panel.empty.isVisible())
        self.assertEqual(len(self.panel.visible_names()), 7)

    def test_one_selection_shared_by_both_views_and_double_click_uses(self):
        used, exported = [], []
        self.panel.useRequested.connect(lambda kind, ident: used.append((kind, ident)))
        self.panel.exportTemplateRequested.connect(exported.append)
        self.tile("Lower third").setSelected(True)
        self.assertEqual(self.panel.use_button.text(), "Insert at Playhead")
        self.assertTrue(self.panel.buttons["export"].isEnabled())
        self.assertEqual([item.text(0) for item in self.panel.tree.selectedItems()], ["Lower third"],
                         "The list shows the same selection")
        self.panel.buttons["export"].click()
        self.assertEqual(exported, ["tpl-1"])
        wipe = next(item for item in self.panel._items() if item.text(0) == "Soft Wipe")
        self.panel.tree.clearSelection()
        wipe.setSelected(True)
        self.assertEqual([item.text() for item in self.panel.grid.selectedItems()], ["Soft Wipe"])
        self.assertEqual(self.panel.use_button.text(), "Apply to Selected Clip")
        self.assertFalse(self.panel.buttons["export"].isEnabled())
        rect = self.panel.grid.visualItemRect(self.tile("Big Title"))
        # As a mouse sends it: a press and release, then the double-click (Qt answers a double-click only on the
        # item that was pressed).
        QTest.mouseClick(self.panel.grid.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
        QTest.mouseDClick(self.panel.grid.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
        self.assertEqual(used, [("title", "p-title")])
        caption = self.tile("Urdu Caption")
        caption.setSelected(True)
        self.assertFalse(self.panel.use_button.isEnabled(), "Caption styles are offered when captions are made")

    def test_the_list_button_shows_the_list(self):
        self.panel.list_button.click()
        self.assertEqual(self.panel.views.currentWidget(), self.panel.tree)
        self.assertTrue(self.panel.list_button.isChecked())
        self.assertFalse(self.panel.grid_button.isChecked())
        self.panel.grid_button.click()
        self.assertEqual(self.panel.views.currentWidget(), self.panel.grid)


if __name__ == "__main__":
    unittest.main()
