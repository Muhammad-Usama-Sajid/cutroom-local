"""Scopes analysis (BT.709) and display-only safe guides."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from scopes import KB, KR, VECTOR_SIZE, ScopesDialog, analyze


class ScopesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def solid(self, color, width=64, height=36):
        image = QImage(width, height, QImage.Format.Format_RGB888)
        image.fill(QColor(*color))
        return image

    def test_histogram_luma_and_vectorscope_of_known_colours(self):
        red = analyze(self.solid((255, 0, 0)))
        self.assertEqual(red["histogram"]["r"][255], red["pixels"])
        self.assertEqual(red["histogram"]["g"][0], red["pixels"])
        expected_luma = round(KR * 255)
        self.assertEqual(red["histogram"]["y"][expected_luma], red["pixels"])
        grey = analyze(self.solid((128, 128, 128)))
        centre = round((VECTOR_SIZE - 1) / 2)
        self.assertEqual(grey["vectorscope"][centre][centre], grey["pixels"], "Neutral grey sits at the centre")
        row = next(i for i, values in enumerate(red["vectorscope"]) if any(values))
        self.assertLess(row, centre, "Red has positive Cr (upper half)")
        blue = analyze(self.solid((0, 0, 255)))
        column = next(j for values in blue["vectorscope"] for j, v in enumerate(values) if v)
        self.assertGreater(column, centre, "Blue has positive Cb (right half)")
        self.assertEqual(blue["histogram"]["y"][round(KB * 255)], blue["pixels"])

    def test_waveform_tracks_a_horizontal_gradient_and_dialog_updates(self):
        image = QImage(256, 8, QImage.Format.Format_RGB888)
        for x in range(256):
            for y in range(8):
                image.setPixelColor(x, y, QColor(x, x, x))
        result = analyze(image)
        levels = [max(range(256), key=lambda level: column[level]) for column in result["waveform"]]
        self.assertEqual(levels, sorted(levels), "Luma rises left to right")
        self.assertLess(levels[0], 5)
        self.assertGreater(levels[-1], 250)
        red = analyze(self.solid((255, 0, 0)))
        self.assertTrue(all(column[255] for column in red["parade"]["r"]), "Red channel at 255 in every column")
        self.assertTrue(all(column[0] for column in red["parade"]["b"]))
        dialog = ScopesDialog()
        dialog.update_image(image, "Test frame")
        self.assertIsNotNone(dialog.result)
        self.assertIn("Test frame", dialog.caption.text())
        dialog.update_image(QImage(), "Nothing")
        self.assertIsNone(dialog.result)

    def test_safe_guides_are_display_only(self):
        from preview_widget import PreviewWidget
        widget = PreviewWidget()
        widget.show()
        self.assertFalse(widget.canvas.show_safe_guides)
        widget.safe_guides.setChecked(True)
        self.assertTrue(widget.canvas.show_safe_guides)
        widget.canvas.grab()  # Paints the overlay without error.
        widget.close()


if __name__ == "__main__":
    unittest.main()
