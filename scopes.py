"""Video scopes for the monitor's current frame: histogram, waveform, RGB parade, vectorscope.

Display-only analysis of the image the monitor shows (paused frame or source
still). BT.709 luma/chroma (full-range RGB from the rendered PNG). The frame is
downscaled to at most 320 px wide (nearest pixels) for interactive cost. Never
changes project data or rendering.

Plan v2 B4 (section 6.1, "scopes with NumPy, and while playing"): the counts are
made with NumPy (bincount) and each scope is drawn as one small image instead of
one point per count, so a 1080p frame costs a few milliseconds (it was about 70 ms
to count and as much again to draw); ``ScopesWidget.update_playing`` takes the
frames of playback at a reduced rate (PLAYBACK_INTERVAL_MS). The vectorscope marks
where the six 75 % colour bars belong (TARGETS_75) and the skin-tone line.
"""

from __future__ import annotations

import time

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QImage, QPainter, QPen
from PySide6.QtWidgets import QDialog, QGridLayout, QLabel, QVBoxLayout, QWidget
from ui_theme import color as theme_color

KR, KB = 0.2126, 0.0722
KG = 1 - KR - KB
VECTOR_SIZE = 128
WAVE_COLUMNS = 160
PLAYBACK_INTERVAL_MS = 125  # While playing, the scopes follow at most 8 frames a second.
# The 75 % colour bars (SMPTE / EBU): where each colour's dot belongs on the vectorscope.
BARS_75 = {"red": (191, 0, 0), "yellow": (191, 191, 0), "green": (0, 191, 0), "cyan": (0, 191, 191),
           "blue": (0, 0, 191), "magenta": (191, 0, 191)}
SKIN_DEGREES = 123.0  # The skin-tone line (the "I" line): 123 degrees on a Cb / Cr scope, counter-clockwise from +Cb.
# Scope inks from the theme tokens (docs/UI_SYSTEM.md).
INK = {"r": "marker.red", "g": "state.ok", "b": "marker.blue", "y": "text.primary"}


def vector_point(red: float, green: float, blue: float) -> tuple[int, int]:
    """(row, column) of a full-range RGB colour on the VECTOR_SIZE x VECTOR_SIZE vectorscope (Cr up, Cb right)."""
    luma = KR * red + KG * green + KB * blue
    half = (VECTOR_SIZE - 1) / 2
    cb = (blue - luma) / (2 * (1 - KB)) / 255
    cr = (red - luma) / (2 * (1 - KR)) / 255
    return int(half - cr * 2 * half + .5), int(half + cb * 2 * half + .5)


TARGETS_75 = {name: vector_point(*rgb) for name, rgb in BARS_75.items()}


def rgb_array(image: QImage, max_width: int = 320) -> np.ndarray:
    """The image as a height x width x 3 uint8 array, downscaled to at most ``max_width`` pixels wide."""
    if image.isNull():
        raise ValueError("No frame to analyse.")
    if image.width() > max_width:
        # Every n-th pixel (nearest), not an average: 0.4 ms instead of 17 ms for 1080p, and no blended colours
        # that the picture does not have.
        image = image.scaledToWidth(max_width, Qt.TransformationMode.FastTransformation)
    image = image.convertToFormat(QImage.Format.Format_RGB888)
    width, height, stride = image.width(), image.height(), image.bytesPerLine()
    data = np.frombuffer(image.constBits(), np.uint8, stride * height).reshape(height, stride)
    return data[:, :width * 3].reshape(height, width, 3).copy()


def analyze(image: QImage, max_width: int = 320) -> dict:
    """Return histograms (r/g/b/luma, 256 bins), waveform, RGB parade (columns x 256) and vectorscope counts
    (NumPy arrays; indexed like the lists they replace)."""
    return analyze_array(rgb_array(image, max_width))


def analyze_array(pixels: np.ndarray) -> dict:
    height, width = pixels.shape[:2]
    red, green, blue = (pixels[..., channel].astype(np.int64).ravel() for channel in range(3))
    luma = KR * red + KG * green + KB * blue
    level = np.minimum(255, np.floor(luma + .5).astype(np.int64))
    columns = min(WAVE_COLUMNS, width)
    column = np.broadcast_to(np.arange(width) * columns // width, (height, width)).ravel()

    def per_column(values):
        return np.bincount(column * 256 + values, minlength=columns * 256).reshape(columns, 256)

    half = (VECTOR_SIZE - 1) / 2
    cb = (blue - luma) / (2 * (1 - KB)) / 255   # -0.5 .. 0.5
    cr = (red - luma) / (2 * (1 - KR)) / 255
    rows = np.floor(half - cr * 2 * half + .5).astype(np.int64)
    cols = np.floor(half + cb * 2 * half + .5).astype(np.int64)
    vector = np.bincount(rows * VECTOR_SIZE + cols, minlength=VECTOR_SIZE * VECTOR_SIZE).reshape(VECTOR_SIZE,
                                                                                                    VECTOR_SIZE)
    hist = {key: np.bincount(values, minlength=256) for key, values in
            (("r", red), ("g", green), ("b", blue), ("y", level))}
    return {"width": width, "height": height, "histogram": hist, "waveform": per_column(level),
            "vectorscope": vector, "parade": {"r": per_column(red), "g": per_column(green), "b": per_column(blue)},
            "pixels": width * height}


def _density(counts: np.ndarray, ink: str, floor: int = 60) -> QImage:
    """counts (columns x levels or rows x columns) as a see-through image in the ink's colour: alpha grows with
    the count (``floor`` for one, 255 for the most), 0 where nothing is."""
    counts = np.asarray(counts)
    peak = counts.max() or 1
    alpha = np.where(counts > 0, np.minimum(255, floor + (255 - floor) * counts // peak), 0).astype(np.uint8)
    colour = theme_color(ink)
    pixels = np.empty(counts.shape + (4,), np.uint8)
    pixels[..., 0], pixels[..., 1], pixels[..., 2], pixels[..., 3] = colour.red(), colour.green(), colour.blue(), alpha
    data = np.ascontiguousarray(pixels).tobytes()
    image = QImage(data, pixels.shape[1], pixels.shape[0], pixels.shape[1] * 4, QImage.Format.Format_RGBA8888)
    return image.copy()  # Owns its pixels (``data`` goes away).


def _levels_image(columns: np.ndarray, ink: str) -> QImage:
    """A columns x 256 count array as an image: x = column, level 255 at the top."""
    return _density(np.asarray(columns).T[::-1], ink)


def _paint_histogram(painter, area, result):
    hist = result["histogram"]
    peak = max(int(np.asarray(values)[1:-1].max(initial=0)) for values in hist.values()) or 1
    xs = area.left() + np.arange(256) * area.width() / 255
    for key in ("r", "g", "b", "y"):
        painter.setPen(QPen(theme_color(INK[key]), 1))
        ys = area.bottom() - np.minimum(1.0, np.asarray(hist[key]) / peak) * area.height()
        painter.drawPolyline([QPointF(x, y) for x, y in zip(xs.tolist(), ys.tolist())])


def _paint_waveform(painter, area, result):
    painter.drawImage(area, _levels_image(result["waveform"], "state.ok"))
    painter.setPen(QPen(theme_color("line.default"), 1, Qt.PenStyle.DotLine))
    for level in (16, 128, 235):
        y = area.bottom() - level * area.height() / 255
        painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))


def _paint_parade(painter, area, result):
    """R, G and B waveforms side by side (each one third of the width)."""
    parade = result["parade"]
    third = area.width() / 3
    for index, key in enumerate(("r", "g", "b")):
        painter.drawImage(QRectF(area.left() + index * third, area.top(), third - 4, area.height()),
                          _levels_image(parade[key], INK[key]))


def _paint_vectorscope(painter, area, result):
    size = min(area.width(), area.height())
    box = QRectF(area.center().x() - size / 2, area.center().y() - size / 2, size, size)
    painter.setPen(QPen(theme_color("line.default"), 1))
    painter.drawEllipse(box)
    painter.drawLine(QPointF(box.center().x(), box.top()), QPointF(box.center().x(), box.bottom()))
    painter.drawLine(QPointF(box.left(), box.center().y()), QPointF(box.right(), box.center().y()))
    # The skin-tone line, from the centre towards 123 degrees.
    angle = np.radians(SKIN_DEGREES)
    painter.setPen(QPen(theme_color("line.strong"), 1, Qt.PenStyle.DashLine))
    painter.drawLine(box.center(), QPointF(box.center().x() + np.cos(angle) * size / 2,
                                           box.center().y() - np.sin(angle) * size / 2))
    painter.drawImage(box, _density(result["vectorscope"], "text.primary", 70))
    # Small boxes where the 75 % colour bars belong.
    painter.setPen(QPen(theme_color("text.muted"), 1))
    step = size / (VECTOR_SIZE - 1)
    for row, column in TARGETS_75.values():
        painter.drawRect(QRectF(box.left() + column * step - 3, box.top() + row * step - 3, 6, 6))


class _Panel(QWidget):
    def __init__(self, title, painter_fn):
        super().__init__()
        self.title, self.painter_fn, self.result = title, painter_fn, None
        self.setMinimumSize(150, 110)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), theme_color("surface.scope"))
        painter.setPen(theme_color("text.muted"))
        painter.drawText(6, 14, self.title)
        if self.result:
            self.painter_fn(painter, QRectF(6, 20, self.width() - 12, self.height() - 26), self.result)
        else:
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No frame")
        painter.end()


class ScopesWidget(QWidget):
    """Histogram, waveform, RGB parade and vectorscope of the monitor's current frame. Lives in the docked
    Scopes panel (Color workspace), so the scopes sit beside the picture and follow it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 6)
        self.caption = QLabel("Shows the monitor's current frame (BT.709). Display only.")
        self.caption.setProperty("role", "caption")
        self.caption.setWordWrap(True)
        layout.addWidget(self.caption)
        self.grid = QGridLayout()
        self.panels = [_Panel("Histogram (R G B Luma)", _paint_histogram),
                       _Panel("Luma waveform (16 / 128 / 235)", _paint_waveform),
                       _Panel("RGB parade", _paint_parade),
                       _Panel("Vectorscope (Cb/Cr)", _paint_vectorscope)]
        self._columns = 0
        self._arrange(4)
        layout.addLayout(self.grid, 1)
        self.result = None
        self._played_at = 0.0  # time.monotonic() of the last frame taken while playing.

    def _arrange(self, columns: int) -> None:
        """Four scopes in a row when wide, 2 x 2 in a side panel, one column when very narrow."""
        if columns == self._columns:
            return
        self._columns = columns
        for panel in self.panels:
            self.grid.removeWidget(panel)
        for index, panel in enumerate(self.panels):
            self.grid.addWidget(panel, index // columns, index % columns)
        for column in range(4):
            self.grid.setColumnStretch(column, 1 if column < columns else 0)
        for row in range(4):
            self.grid.setRowStretch(row, 1 if row < -(-4 // columns) else 0)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        width = event.size().width()
        self._arrange(4 if width >= 4 * 200 else 2 if width >= 2 * 160 else 1)
        super().resizeEvent(event)

    def minimumSizeHint(self):  # noqa: N802 - Qt API
        """The narrowest arrangement (one column), so a side panel can shrink and the scopes re-flow."""
        from PySide6.QtCore import QSize
        return QSize(170, 160)

    def update_playing(self, image: QImage, label: str = "Playing") -> bool:
        """A frame of playback: analysed only when PLAYBACK_INTERVAL_MS have passed since the last one taken (the
        scopes follow at a reduced rate and playback keeps its time). True when it was taken."""
        now = time.monotonic()
        if (now - self._played_at) * 1000 < PLAYBACK_INTERVAL_MS:
            return False
        self._played_at = now
        self.update_image(image, label)
        return True

    def update_image(self, image: QImage, label: str = "") -> None:
        try:
            self.result = analyze(image)
        except ValueError:
            self.result = None
        for panel in self.panels:
            panel.result = self.result
            panel.update()
        if label:
            self.caption.setText(f"{label} — {self.result['width']}x{self.result['height']} analysed (BT.709). Display only."
                                 if self.result else label)


class ScopesDialog(QDialog):
    """The scopes as a separate window (kept for scripts; the app shows them in the docked Scopes panel)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Scopes")
        self.resize(1040, 300)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.scopes = ScopesWidget(self)
        layout.addWidget(self.scopes)

    @property
    def caption(self):
        return self.scopes.caption

    @property
    def panels(self):
        return self.scopes.panels

    @property
    def result(self):
        return self.scopes.result

    def update_image(self, image: QImage, label: str = "") -> None:
        self.scopes.update_image(image, label)
