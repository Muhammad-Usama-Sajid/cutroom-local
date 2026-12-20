"""SVG icons in the library: import (scripts refused), recolour to a transparent PNG at any
size (fills/strokes/default fill recoloured, none/gradients kept), provenance, dialog flow."""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QColorDialog, QDialog, QInputDialog

from asset_library import AssetLibrary, recolor_svg

ICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 10">'
        '<rect x="0" y="0" width="10" height="10"/>'                        # default (black) fill
        '<circle cx="15" cy="5" r="4" fill="#123456" stroke="black" stroke-width="1"/></svg>')


class SvgIconTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        (self.root / "icon.svg").write_text(ICON, encoding="utf-8")
        (self.root / "evil.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"><script>x()</script></svg>',
                                            encoding="utf-8")
        self.library = AssetLibrary(self.root / "data")

    def tearDown(self):
        self.folder.cleanup()

    def test_recolour_renders_one_colour_png(self):
        icon = self.library.import_file(self.root / "icon.svg", "icon", provenance={"license": "MIT"})
        with self.assertRaises(ValueError):
            self.library.import_file(self.root / "evil.svg", "icon")
        result = self.library.recolor_icon(icon["id"], "#ff8800", 200)
        image = QImage(str(self.library.path(result)))
        self.assertEqual((image.width(), image.height()), (200, 100), "Aspect kept from the viewBox")
        for x, y in ((50, 50), (150, 50)):
            self.assertEqual(image.pixelColor(x, y).getRgb(), (255, 0x88, 0, 255), (x, y))
        self.assertEqual(image.pixelColor(105, 5).alpha(), 0, "Background transparent")
        self.assertEqual((result["kind"], result["provenance"]["license"], result["derived_from"]),
                         ("image", "MIT", icon["id"]))
        self.assertIn('fill="none"', recolor_svg('<svg><path fill="none" stroke="red"/></svg>', "#00ff00"))
        self.assertIn("url(#g)", recolor_svg('<svg><path style="fill:url(#g)"/></svg>', "#00ff00"))
        for bad in (("red", 64), ("#ff0000", 2), ("#ff0000", 64.0)):
            with self.assertRaises(ValueError):
                self.library.recolor_icon(icon["id"], *bad)

    def test_dialog_recolour_flow(self):
        import main_window
        window = main_window.MainWindow(data_dir=self.root / "data", offer_recovery=False)
        self.library.import_file(self.root / "icon.svg", "icon")
        originals = QDialog.exec, QColorDialog.getColor, QInputDialog.getInt
        try:
            QColorDialog.getColor = staticmethod(lambda *a, **k: QColor("#00aa00"))
            QInputDialog.getInt = staticmethod(lambda *a, **k: (64, True))

            def run(dialog):
                listing = dialog.findChild(main_window.QListWidget)
                listing.setCurrentRow(next(i for i in range(listing.count()) if "[icon]" in listing.item(i).text()))
                next(b for b in dialog.findChildren(main_window.QPushButton) if b.text() == "Recolour Icon...").click()
                return QDialog.DialogCode.Rejected
            QDialog.exec = run
            window.show_asset_library()
            made = [a for a in window.asset_library().assets() if a["kind"] == "image"]
            self.assertEqual(len(made), 1)
            image = QImage(str(window.asset_library().path(made[0])))
            self.assertEqual((image.width(), image.pixelColor(16, 16).getRgb()), (64, (0, 0xaa, 0, 255)))
        finally:
            QDialog.exec, QColorDialog.getColor, QInputDialog.getInt = originals
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
