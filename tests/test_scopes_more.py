"""Plan v2 B4 (section 6.1): scopes with NumPy, fast enough to follow playback at a reduced rate.

Colour bars give the expected parade levels and vectorscope points (on the 75 % targets); the NumPy counts equal
the old per-pixel loop; drawing makes images (no point per count); a 1080p frame is analysed in a few
milliseconds; while playing, the scopes take frames at most every PLAYBACK_INTERVAL_MS."""

import os
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

import scopes
from scopes import BARS_75, KB, KG, KR, TARGETS_75, VECTOR_SIZE, WAVE_COLUMNS, ScopesWidget, analyze, vector_point

ORDER = ("white", "yellow", "cyan", "green", "magenta", "red", "blue")  # The SMPTE bars from left to right.


def bars(width=140, height=40):
    colours = {"white": (191, 191, 191), **BARS_75}
    image = QImage(width, height, QImage.Format.Format_RGB888)
    painter = QPainter(image)
    step = width // len(ORDER)
    for index, name in enumerate(ORDER):
        painter.fillRect(index * step, 0, step, height, QColor(*colours[name]))
    painter.end()
    return image, step, colours


def old_analyze(image):
    """The per-pixel loop scopes.analyze used before the NumPy counts (kept here as the reference)."""
    image = image.convertToFormat(QImage.Format.Format_RGB888)
    width, height, stride = image.width(), image.height(), image.bytesPerLine()
    data = bytes(image.constBits())
    hist = {key: [0] * 256 for key in ("r", "g", "b", "y")}
    columns = min(WAVE_COLUMNS, width)
    waveform = [[0] * 256 for _ in range(columns)]
    parade = {key: [[0] * 256 for _ in range(columns)] for key in ("r", "g", "b")}
    vector = [[0] * VECTOR_SIZE for _ in range(VECTOR_SIZE)]
    half = (VECTOR_SIZE - 1) / 2
    for y in range(height):
        row = data[y * stride: y * stride + width * 3]
        for x in range(width):
            r, g, b = row[3 * x], row[3 * x + 1], row[3 * x + 2]
            luma = KR * r + KG * g + KB * b
            level = min(255, int(luma + .5))
            for key, value in (("r", r), ("g", g), ("b", b), ("y", level)):
                hist[key][value] += 1
            column = x * columns // width
            waveform[column][level] += 1
            parade["r"][column][r] += 1
            parade["g"][column][g] += 1
            parade["b"][column][b] += 1
            cb = (b - luma) / (2 * (1 - KB)) / 255
            cr = (r - luma) / (2 * (1 - KR)) / 255
            vector[int(half - cr * 2 * half + .5)][int(half + cb * 2 * half + .5)] += 1
    return {"histogram": hist, "waveform": waveform, "parade": parade, "vectorscope": vector}


class ScopesMoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_colour_bars_give_the_expected_parade_levels_and_vectorscope_points(self):
        image, step, colours = bars()
        result = analyze(image)
        for index, name in enumerate(ORDER):
            red, green, blue = colours[name]
            for column in range(index * step, (index + 1) * step):
                with self.subTest(bar=name, column=column):
                    for key, value in (("r", red), ("g", green), ("b", blue)):
                        counts = result["parade"][key][column]
                        self.assertEqual(int(counts[value]), 40, "Every pixel of the column at the bar's level")
                        self.assertEqual(int(counts.sum()), 40)
        vector = result["vectorscope"]
        lit = {(int(row), int(column)) for row, column in zip(*np.nonzero(vector))}
        centre = vector_point(191, 191, 191)
        self.assertEqual(lit, set(TARGETS_75.values()) | {centre})
        for name in BARS_75:
            self.assertEqual(int(vector[TARGETS_75[name]]), step * 40, name)
        self.assertEqual(int(vector[centre]), step * 40, "White sits in the centre")
        # Red is up and a little left of the top; blue to the right; cyan opposite red.
        half = (VECTOR_SIZE - 1) / 2
        self.assertLess(TARGETS_75["red"][0], half)
        self.assertGreater(TARGETS_75["blue"][1], half)
        self.assertGreater(TARGETS_75["cyan"][0], half)
        luma = result["waveform"]
        self.assertEqual(int(np.argmax(luma[0])), round(KR * 191 + KG * 191 + KB * 191))

    def test_the_numpy_counts_equal_the_old_per_pixel_loop(self):
        generator = np.random.default_rng(11)
        pixels = generator.integers(0, 256, (45, 200, 3), dtype=np.uint8)
        image = QImage(pixels.tobytes(), 200, 45, 600, QImage.Format.Format_RGB888).copy()
        new, old = analyze(image), old_analyze(image)
        for key in ("r", "g", "b", "y"):
            self.assertEqual(new["histogram"][key].tolist(), old["histogram"][key])
        self.assertEqual(new["waveform"].tolist(), old["waveform"])
        for key in ("r", "g", "b"):
            self.assertEqual(new["parade"][key].tolist(), old["parade"][key])
        self.assertEqual(new["vectorscope"].tolist(), old["vectorscope"])

    def test_a_1080p_frame_is_analysed_and_drawn_fast_enough_to_follow_playback(self):
        generator = np.random.default_rng(5)
        pixels = generator.integers(0, 256, (1080, 1920, 3), dtype=np.uint8)
        frame = QImage(pixels.tobytes(), 1920, 1080, 1920 * 3, QImage.Format.Format_RGB888).copy()
        widget = ScopesWidget()
        widget.resize(900, 260)
        widget.show()
        self.app.processEvents()
        widget.update_image(frame, "warm-up")
        analysed, drawn = [], []
        for _ in range(5):
            started = time.perf_counter()
            result = analyze(frame)
            analysed.append(time.perf_counter() - started)
            for panel in widget.panels:
                panel.result = result
            started = time.perf_counter()
            for panel in widget.panels:
                panel.repaint()
            drawn.append(time.perf_counter() - started)
        widget.close()
        # Measured about 4 ms + 3 ms on the owner's laptop; generous for a loaded test PC. PLAYBACK_INTERVAL_MS
        # (125 ms) is the budget a playing frame may spend at most every eighth of a second.
        self.assertLess(min(analysed) * 1000, 40)
        self.assertLess(min(drawn) * 1000, 40)

    def test_drawing_makes_images_not_a_point_per_count(self):
        image, _step, _colours = bars()
        widget = ScopesWidget()
        widget.resize(800, 240)
        widget.show()
        with patch.object(QPainter, "drawPoint", side_effect=AssertionError("one point per count")):
            widget.update_image(image, "Bars")
            for panel in widget.panels:
                panel.repaint()
        self.assertIn("Bars", widget.caption.text())
        widget.close()

    def test_while_playing_the_scopes_take_frames_at_a_reduced_rate(self):
        image, _step, _colours = bars()
        widget = ScopesWidget()
        clock = [100.0]
        with patch.object(scopes.time, "monotonic", side_effect=lambda: clock[0]):
            self.assertTrue(widget.update_playing(image))
            clock[0] += 0.05
            self.assertFalse(widget.update_playing(image), "50 ms later: skipped")
            clock[0] += scopes.PLAYBACK_INTERVAL_MS / 1000
            self.assertTrue(widget.update_playing(image))
        self.assertIsNotNone(widget.result)
        self.assertIn("Playing", widget.caption.text())
        widget.close()


if __name__ == "__main__":
    unittest.main()
