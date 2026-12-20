"""Library image crop/resize copies: exact pixels, transparency kept, provenance inherited,
original untouched, validation, dialog flow."""

import hashlib
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QDialog

from asset_library import AssetLibrary


class LibraryImageEditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        image = QImage(40, 20, QImage.Format.Format_ARGB32)
        image.fill(QColor(0, 0, 0, 0))
        for x in range(20, 40):
            for y in range(20):
                image.setPixelColor(x, y, QColor(255, 0, 0))
        self.original = self.root / "logo.png"
        image.save(str(self.original))
        self.library = AssetLibrary(self.root / "data")
        self.asset = self.library.import_file(self.original, "image", tags=["brand"],
                                              provenance={"license": "CC BY 4.0", "author": "Me"})

    def tearDown(self):
        self.folder.cleanup()

    def test_crop_resize_provenance_and_original(self):
        before = hashlib.sha256(self.library.path(self.asset).read_bytes()).hexdigest()
        cropped = self.library.derive_image(self.asset["id"], crop=(20, 0, 20, 20))
        image = QImage(str(self.library.path(cropped)))
        self.assertEqual((image.width(), image.height()), (20, 20))
        self.assertEqual(image.pixelColor(10, 10).getRgb(), (255, 0, 0, 255), "Only the red half")
        self.assertEqual((cropped["provenance"]["license"], cropped["tags"], cropped["derived_from"]),
                         ("CC BY 4.0", ["brand"], self.asset["id"]))
        both = self.library.derive_image(self.asset["id"], crop=(10, 0, 20, 20), size=(80, 80), name="Big")
        image = QImage(str(self.library.path(both)))
        self.assertEqual((image.width(), image.height(), both["name"]), (80, 80, "Big"))
        self.assertEqual(image.pixelColor(5, 40).alpha(), 0, "Transparent left part stays transparent")
        self.assertEqual(image.pixelColor(75, 40).getRgb(), (255, 0, 0, 255))
        self.assertEqual(hashlib.sha256(self.library.path(self.asset).read_bytes()).hexdigest(), before)
        self.assertTrue(self.original.is_file())
        self.assertEqual(len(self.library.assets()), 3)
        for bad in ({"crop": (30, 0, 20, 20)}, {"crop": (0, 0, 0, 5)}, {"size": (0, 10)}, {}):
            with self.assertRaises(ValueError):
                self.library.derive_image(self.asset["id"], **bad)

    def test_variants_are_linked_and_searchable(self):
        small = self.library.derive_image(self.asset["id"], size=(20, 10), name="Logo small")
        dark = self.library.derive_image(self.asset["id"], crop=(0, 0, 20, 20), name="Logo crop")
        self.assertEqual([a["id"] for a in self.library.variants(self.asset["id"])], [small["id"], dark["id"]])
        results = {r["name"]: r["detail"] for r in self.library.search()}
        self.assertIn("2 variant(s)", results[self.asset["name"]])
        self.assertIn(f"Variant of {self.asset['name']}", results["Logo small"])
        self.assertEqual(sorted(r["name"] for r in self.library.search("variant")),
                         sorted([self.asset["name"], "Logo small", "Logo crop"]))
        self.assertEqual([r["name"] for r in self.library.search("variant small")], ["Logo small"])

    def test_dialog_makes_a_resized_copy(self):
        import main_window
        window = main_window.MainWindow(data_dir=self.root / "data", offer_recovery=False)
        original_exec = QDialog.exec
        try:
            def run(dialog):
                if dialog.windowTitle() == "Asset Library":
                    _listing = dialog.findChild(main_window.QListWidget)
                    _listing.setCurrentRow(next(i for i in range(_listing.count()) if "[image]" in _listing.item(i).text()))
                    button = next(b for b in dialog.findChildren(main_window.QPushButton) if b.text() == "Crop / Resize Copy...")
                    self.assertTrue(button.isEnabled())
                    button.click()
                    return QDialog.DialogCode.Rejected
                _form, spins = window._derive_dialog
                spins["out_width"].setValue(20)
                spins["out_height"].setValue(10)
                return QDialog.DialogCode.Accepted
            QDialog.exec = run
            window.show_asset_library()
            sizes = sorted((QImage(str(window.asset_library().path(a))).width(), QImage(str(window.asset_library().path(a))).height())
                           for a in window.asset_library().assets())
            self.assertEqual(sizes, [(20, 10), (40, 20)])
        finally:
            QDialog.exec = original_exec
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
