"""A zoomable monitor canvas; view geometry never changes project geometry."""

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QAbstractScrollArea
from ui_theme import color as theme_color


class _SeedPick(QObject):
    """Object Mask's click-to-seed mode on the monitor (object_mask.py): the next click, or a dragged box, on the
    picture goes to the callback as ("point", x, y) or ("box", x, y, w, h) in fractions of the canvas; Escape cancels.
    Installed on the viewport while it waits, after the canvas tools, so it sees the click first."""

    def __init__(self, canvas, callback):
        super().__init__(canvas)
        self.canvas, self.callback = canvas, callback
        self.start = self.end = None

    def fraction(self, point):
        canvas = self.canvas
        scale = canvas._scale or 1.0
        x = (point.x() - canvas._origin.x() + canvas.horizontalScrollBar().value()) / scale / canvas.canvas_width
        y = (point.y() - canvas._origin.y() + canvas.verticalScrollBar().value()) / scale / canvas.canvas_height
        return min(1.0, max(0.0, x)), min(1.0, max(0.0, y))

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.canvas.cancel_seed_pick()
            return True
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self.start = self.end = event.position()
            return True
        if kind == QEvent.Type.MouseMove and self.start is not None:
            self.end = event.position()
            self.canvas.viewport().update()
            return True
        released = kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton
        if released and self.start is not None:
            start, end = self.start, event.position()
            callback = self.callback
            self.canvas.cancel_seed_pick(quiet=True)
            x0, y0 = self.fraction(start)
            if abs(end.x() - start.x()) < 5 and abs(end.y() - start.y()) < 5:
                callback(("point", x0, y0))
            else:
                x1, y1 = self.fraction(end)
                callback(("box", min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0)))
            return True
        return kind in (QEvent.Type.MouseButtonDblClick, QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease)


class CanvasView(QAbstractScrollArea):
    MOTION_PATH_COLOR = "#5ad1e6"
    framePresented = Signal(object)
    zoomChanged = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("Preview canvas")
        self.setMinimumSize(192, 72)  # Small screens: the window must fit a 1280 x 720 laptop at 150 % scaling.
        self.image = QImage()
        self.canvas_width, self.canvas_height = 1920, 1080
        self.bounds = []
        self.mode = "source"
        self.placeholder = "Select media or a timeline clip"
        self._zoom = None
        self._scale = 1.0
        self._origin = QPointF()
        self._token = None
        self._presented = None
        self._badge = ("", "info")
        self.show_safe_guides = False
        self.motion_path = []   # [(x, y)] anchor path in sequence pixels (display only)
        self.motion_keys = []   # [(x, y)] positions at position keyframes
        self.overlay_painter = None  # canvas_tools draws handles through this hook
        self.overlay_active = False  # True while the tools show their own outline
        self._seed_pick = None       # Object Mask's click-to-seed mode while it waits (_SeedPick)
        self.horizontalScrollBar().valueChanged.connect(lambda _value: self.viewport().update())
        self.verticalScrollBar().valueChanged.connect(lambda _value: self.viewport().update())

    def set_context(self, width, height, *, bounds=(), mode="timeline"):
        self.canvas_width, self.canvas_height = max(1, width), max(1, height)
        self.bounds = list(bounds)
        self.mode = mode
        self._layout_canvas()
        self.viewport().update()

    def set_motion_path(self, path=(), keys=()):
        self.motion_path, self.motion_keys = list(path), list(keys)
        self.viewport().update()

    def set_zoom(self, value):
        self._zoom = None if value is None else max(0.1, min(4.0, float(value)))
        self._layout_canvas()
        self.viewport().update()

    def start_seed_pick(self, callback) -> bool:
        """Object Mask: the next click (or dragged box) on the picture is handed to ``callback`` as ("point", x, y)
        or ("box", x, y, w, h) in canvas fractions. False when no picture is shown."""
        if self.image.isNull():
            return False
        self.cancel_seed_pick(quiet=True)
        self._seed_pick = _SeedPick(self, callback)
        self.viewport().installEventFilter(self._seed_pick)
        self.viewport().setCursor(Qt.CursorShape.CrossCursor)
        self.viewport().setFocus()
        self.viewport().update()
        return True

    @property
    def seed_picking(self) -> bool:
        return self._seed_pick is not None

    def cancel_seed_pick(self, quiet=False):
        pick, self._seed_pick = self._seed_pick, None
        if pick is None:
            return
        self.viewport().removeEventFilter(pick)
        pick.deleteLater()
        self.viewport().unsetCursor()
        self.viewport().update()

    def set_badge(self, text, tone="info"):
        """Small status pill in the top-right corner (display only)."""
        if (text, tone) != self._badge:
            self._badge = (text or "", tone)
            self.viewport().update()

    def set_image(self, image, token=None):
        self.image = image
        self._token = token
        self.placeholder = "" if not image.isNull() else "Frame unavailable"
        self.viewport().update()

    def clear(self, text="No media selected"):
        self.image = QImage()
        self.placeholder = text
        self._token = None
        self.viewport().update()

    def _layout_canvas(self):
        available_w, available_h = max(1, self.viewport().width() - 48), max(1, self.viewport().height() - 48)
        self._scale = self._zoom or min(available_w / self.canvas_width, available_h / self.canvas_height)
        content = QRectF(0, 0, self.canvas_width, self.canvas_height)
        if self.bounds:
            content = content.united(QPolygonF([QPointF(x, y) for x, y in self.bounds]).boundingRect())
        content_width = content.width() * self._scale + 48
        content_height = content.height() * self._scale + 48
        self.horizontalScrollBar().setRange(0, max(0, round(content_width - self.viewport().width())))
        self.verticalScrollBar().setRange(0, max(0, round(content_height - self.viewport().height())))
        self.horizontalScrollBar().setPageStep(self.viewport().width())
        self.verticalScrollBar().setPageStep(self.viewport().height())
        self._origin = QPointF(
            24 - content.left() * self._scale + max(0, (self.viewport().width() - content_width) / 2),
            24 - content.top() * self._scale + max(0, (self.viewport().height() - content_height) / 2),
        )
        self.zoomChanged.emit(self._scale)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_canvas()

    def scrollContentsBy(self, _dx, _dy):
        self.viewport().update()

    def _point(self, x, y):
        return QPointF(
            self._origin.x() - self.horizontalScrollBar().value() + x * self._scale,
            self._origin.y() - self.verticalScrollBar().value() + y * self._scale,
        )

    def canvas_rect(self):
        return QRectF(self._point(0, 0), self._point(self.canvas_width, self.canvas_height))

    def paintEvent(self, _event):
        painter = QPainter(self.viewport())
        painter.fillRect(self.viewport().rect(), theme_color("surface.canvas"))
        canvas = self.canvas_rect()
        painter.fillRect(canvas, theme_color("surface.picture_well"))
        if not self.image.isNull():
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(canvas, self.image)
        else:
            painter.setPen(theme_color("text.muted"))
            painter.drawText(canvas.adjusted(12, 12, -12, -12), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.placeholder)
        painter.setPen(QPen(QColor("#687d95" if self.mode == "timeline" else "#5cb6b4"), 1.5))
        painter.drawRect(canvas)
        if self.show_safe_guides:
            # Display only: action safe 90 %, title safe 80 %, centre mark.
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for fraction, color in ((0.9, "#7cc59a"), (0.8, "#f0b45c")):
                inset_x = canvas.width() * (1 - fraction) / 2
                inset_y = canvas.height() * (1 - fraction) / 2
                painter.setPen(QPen(QColor(color), 1, Qt.PenStyle.DashLine))
                painter.drawRect(canvas.adjusted(inset_x, inset_y, -inset_x, -inset_y))
            centre = canvas.center()
            painter.setPen(QPen(theme_color("text.muted"), 1))
            painter.drawLine(QPointF(centre.x() - 8, centre.y()), QPointF(centre.x() + 8, centre.y()))
            painter.drawLine(QPointF(centre.x(), centre.y() - 8), QPointF(centre.x(), centre.y() + 8))
        if self.bounds and self.mode == "timeline" and not self.overlay_active:
            polygon = QPolygonF([self._point(x, y) for x, y in self.bounds])
            painter.setPen(QPen(theme_color("handle"), 1.5, Qt.PenStyle.DashLine))
            painter.drawPolygon(polygon)
            painter.setBrush(theme_color("handle"))
            for point in polygon:
                painter.drawRect(QRectF(point.x() - 3, point.y() - 3, 6, 6))
        if self.motion_path and self.mode == "timeline":
            # Display only: where the selected layer's anchor travels; dots = position keys.
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(self.MOTION_PATH_COLOR), 1.5, Qt.PenStyle.DashLine))
            painter.drawPolyline(QPolygonF([self._point(x, y) for x, y in self.motion_path]))
            painter.setPen(QPen(QColor(self.MOTION_PATH_COLOR), 1))
            painter.setBrush(QColor(self.MOTION_PATH_COLOR))
            for x, y in self.motion_keys:
                point = self._point(x, y)
                painter.drawEllipse(point, 4, 4)
        painter.setPen(theme_color("text.muted"))
        label = "SEQUENCE CANVAS" if self.mode == "timeline" else "SOURCE"
        painter.drawText(round(canvas.left()), round(canvas.top() - 7), f"{label}  {self.canvas_width} x {self.canvas_height}")
        text, tone = self._badge
        if text:
            colors = {"busy": ("#f0b45c", "#2b2416"), "ok": ("#7cc59a", "#17271e"), "info": ("#a7b0bd", "#1c2027")}
            foreground, background = colors.get(tone, colors["info"])
            metrics = painter.fontMetrics()
            box = QRectF(0, 0, metrics.horizontalAdvance(text) + 16, metrics.height() + 6)
            box.moveTopRight(QPointF(self.viewport().width() - 8, 8))
            painter.setPen(QPen(QColor(foreground), 1))
            painter.setBrush(QColor(background))
            painter.drawRoundedRect(box, 4, 4)
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
        if self.overlay_painter is not None and self.mode == "timeline":
            self.overlay_painter(painter)
        if self._seed_pick is not None:
            painter.setPen(theme_color("text.primary"))
            painter.drawText(12, self.viewport().height() - 10,
                             "Mask an Object: click the object, or drag a box around it · Esc cancels")
            if self._seed_pick.start is not None and self._seed_pick.end is not None:
                painter.setPen(QPen(theme_color("handle"), 1.5, Qt.PenStyle.DashLine))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(QRectF(self._seed_pick.start, self._seed_pick.end).normalized())
        painter.end()
        if self._token is not None and self._token != self._presented and not self.image.isNull():
            self._presented = self._token
            self.framePresented.emit(self._token)
