"""Live property and keyframe controls; every saved edit uses Editor commands."""

from copy import deepcopy

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygon
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QCheckBox, QComboBox, QCompleter, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFontComboBox,
    QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QMenu,
    QPushButton, QScrollArea, QSlider, QTableWidget, QTableWidgetItem, QTextEdit, QToolButton,
    QVBoxLayout, QWidget,
)

from effects import EFFECT_SPECS, Graphic, effect_value
from curve_editor import CurveDialog
from graphic_panel import GraphicPanel
from project import Editor
from ui_kit import SPACE, IconButton, hint
from ui_theme import color as theme_color


EFFECT_NAMES = {
    "crop": "Crop", "transform": "Transform / Opacity", "color": "Basic Color",
    "fade": "Fade In / Out", "mask": "Rectangle / Ellipse Mask", "blur": "Gaussian Blur",
    "lut": "LUT (.cube)", "chroma_key": "Chroma Key (green / blue screen)",
    "luma_key": "Luma Key (dark / bright)", "color_wheels": "Color Wheels (Lift / Gamma / Gain)",
    "curves": "Curves (master + looks)", "hsl_secondary": "HSL Secondary (one colour range)",
    "sharpen": "Sharpen", "vignette": "Vignette", "grain": "Film Grain", "glow": "Glow",
    "drop_shadow": "Drop Shadow", "shake": "Camera Shake", "pixelate": "Pixelate (mosaic)",
    "lens": "Lens Distortion", "denoise": "Video Denoise", "flip": "Mirror / Flip",
    "white_balance": "White Balance (pick a neutral)", "spotlight": "Spotlight (darken around a spot)",
    "stylize": "Stylize (invert / sepia / posterize / edges)", "corner_pin": "Corner Pin (perspective)",
    "subject": "Subject Isolation (person mask)", "transform_3d": "3D Transform (rotate in depth)",
    "draw_on": "Draw On (reveal over time)", "remove_logo": "Remove Static Logo",
    "blur_object": "Blur Object (inside the mask)", "recolour_object": "Recolour Object (inside the mask)",
}
# The effects browser lists effects by family (separators between families); search spans all.
EFFECT_FAMILIES = {
    "Picture": ["transform", "transform_3d", "crop", "corner_pin", "flip", "lens", "shake"],
    "Colour": ["color", "white_balance", "color_wheels", "curves", "hsl_secondary", "lut"],
    "Keying and masks": ["subject", "mask", "chroma_key", "luma_key", "blur_object", "recolour_object"],
    "Looks": ["stylize", "vignette", "spotlight", "grain", "glow", "drop_shadow", "blur", "sharpen", "denoise", "pixelate",
              "remove_logo"],
    "Time": ["fade", "draw_on"],
}
PARAM_NAMES = {
    "x": "Position X", "y": "Position Y", "scale": "Scale", "rotation": "Rotation",
    "opacity": "Opacity", "anchor_x": "Anchor X (0-1)", "anchor_y": "Anchor Y (0-1)",
    "left": "Crop left (0-1)", "top": "Crop top (0-1)", "right": "Crop right (0-1)",
    "bottom": "Crop bottom (0-1)", "exposure": "Exposure",
    "temperature": "Warm / cool (-1 to 1)", "contrast": "Contrast", "saturation": "Saturation",
    "in_ms": "Fade in", "out_ms": "Fade out", "shape": "Shape",
    "w": "Width (0-1)", "h": "Height (0-1)", "feather": "Feather",
    "invert": "Invert mask", "radius": "Blur radius", "combine": "Combine with masks above",
    "screen": "Screen colour", "similarity": "Key similarity (0-1)", "softness": "Edge softness", "spill": "Spill removal",
    "threshold": "Luma threshold (0-1)", "key_out": "Key out",
    "look": "Look preset", "shadows": "Shadows out (in 0.25)", "midtones": "Midtones out (in 0.5)",
    "highlights": "Highlights out (in 0.75)", "colors": "Colour range", "hue_shift": "Hue shift",
    "sat_shift": "Saturation shift (-1 to 1)",
    "intensity": "Intensity", "strength": "Range strength",
    "expand": "Mask expansion (+ grow / - shrink)", "frequency": "Speed (shakes per second)", "tilt": "Tilt (max degrees)", "block": "Block size", "curvature": "Curvature (+ barrel / - pincushion)",
    "zoom": "Zoom", "edges": "Edges", "amount": "Amount", "size": "Size", "distance": "Distance", "angle": "Angle", "blur": "Softness (blur)",
    "horizontal": "Mirror left ↔ right", "vertical": "Flip top ↕ bottom",
    "red": "Red gain", "green": "Green gain", "blue": "Blue gain", "outside": "Outside brightness (0-1)",
    "levels": "Posterize levels",
    "background": "Background", "background_blur": "Background blur", "background_dim": "Background dim (0-1)",
    "background_desaturate": "Background black & white (0-1)",
    "rotation_x": "Tilt (X rotation)", "rotation_y": "Turn (Y rotation)", "rotation_z": "Roll (Z rotation)",
    "position_z": "Depth (+ away)", "field_of_view": "Field of view",
    "progress": "Drawn (0 = nothing, 1 = all)", "direction": "Direction", "show": "Show the rectangle",
    "x0": "Top-left X (0-1)", "y0": "Top-left Y (0-1)", "x1": "Top-right X (0-1)", "y1": "Top-right Y (0-1)",
    "x2": "Bottom-left X (0-1)", "y2": "Bottom-left Y (0-1)", "x3": "Bottom-right X (0-1)", "y3": "Bottom-right Y (0-1)",
    # The "xfade" transition on an incoming clip (transitions.py).
    "transition": "Transition (FFmpeg xfade)", "start_ms": "Starts at (clip clock)", "duration_ms": "Length",
    "easing": "Speed (even, or slow start and end)",
    **{f"{stage}_{channel}": f"{stage.capitalize()} {name}" for stage in ("lift", "gamma", "gain")
       for channel, name in (("r", "red"), ("g", "green"), ("b", "blue"))},
}
UNITS = {"x": " px", "y": " px", "rotation": " \u00b0", "scale": " \u00d7",
         "exposure": " EV", "in_ms": " ms", "out_ms": " ms", "start_ms": " ms", "duration_ms": " ms", "feather": " px", "radius": " px", "expand": " px",
         "distance": " px", "angle": " °", "blur": " px", "background_blur": " px",
         "rotation_x": " °", "rotation_y": " °", "rotation_z": " °", "position_z": " px", "field_of_view": " °"}
SLIDER_RANGES = {"radius": (0, 30), "opacity": (0, 1), "scale": (0.01, 3),
                 "rotation": (-180, 180), "exposure": (-4, 4),
                 "contrast": (0, 3), "saturation": (0, 3)}


class ValueGraph(QWidget):
    """Display-only value graph of one animated parameter over the clip: the curve is
    sampled with the same maths as rendering (effects.effect_value); dots mark keys."""
    CURVE_COLOR = "#5ad1e6"
    MARGIN = 12

    def __init__(self, parent=None):
        super().__init__(parent)
        self.samples = []      # [(local_ms, value)]
        self.points = []       # [(local_ms, value)] at keyframes
        self.duration_ms = 1
        self.low = self.high = 0.0
        self.show_speed = False  # Speed graph: rate of change per second instead of the value.
        self.setMinimumHeight(70)
        self.setMaximumHeight(90)
        self.setAccessibleName("Keyframe value graph")
        self.setToolTip("Value of the selected parameter over the clip (display only).")

    def set_curve(self, effect, parameter, duration_ms, offset_ms, samples=100):
        from effects import effect_value
        self.duration_ms = max(1, duration_ms)
        keys = effect.keyframes.get(parameter, []) if effect else []
        if not keys:
            self.samples, self.points = [], []
            self.update()
            return
        values = [(t, float(effect_value(effect, parameter, t + offset_ms)))
                  for t in (round(self.duration_ms * i / samples) for i in range(samples + 1))]
        if self.show_speed:
            # Central differences (per second) between neighbouring samples.
            self.samples = [(values[i][0], (values[min(i + 1, samples)][1] - values[max(i - 1, 0)][1])
                             / max(1e-9, (values[min(i + 1, samples)][0] - values[max(i - 1, 0)][0]) / 1000))
                            for i in range(samples + 1)]
            self.points = []
        else:
            self.samples = values
            self.points = [(k.time_ms - offset_ms, float(k.value)) for k in keys
                           if 0 <= k.time_ms - offset_ms <= self.duration_ms]
        values = [v for _t, v in self.samples] + [v for _t, v in self.points]
        self.low, self.high = min(values), max(values)
        if self.high - self.low < 1e-9:
            self.low, self.high = self.low - 1, self.high + 1
        self.update()

    def point_for(self, local_ms, value):
        width, height = self.width() - 2 * self.MARGIN, self.height() - 2 * self.MARGIN
        x = self.MARGIN + width * local_ms / self.duration_ms
        y = self.MARGIN + height * (1 - (value - self.low) / (self.high - self.low))
        return QPointF(x, y)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), theme_color("surface.sunken"))
        if self.samples:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(self.CURVE_COLOR), 2))
            for (t0, v0), (t1, v1) in zip(self.samples, self.samples[1:]):
                painter.drawLine(self.point_for(t0, v0), self.point_for(t1, v1))
            painter.setBrush(theme_color("playhead"))
            painter.setPen(QPen(theme_color("playhead"), 1))
            for t, v in self.points:
                painter.drawEllipse(self.point_for(t, v), 4, 4)
            painter.setPen(theme_color("text.muted"))
            painter.drawText(4, 12, f"{self.high:g}")
            painter.drawText(4, self.height() - 3, f"{self.low:g}")
        painter.end()


class KeyframeStrip(QWidget):
    """A clip-relative strip. Painting and drag previews never mutate data."""
    keySelected = Signal(int)
    keyMoved = Signal(int, int)
    deleteRequested = Signal()
    seekRequested = Signal(int)

    MARGIN = 12

    def __init__(self, parent=None):
        super().__init__(parent)
        self.keys = []
        self.duration_ms = 1
        self.offset_ms = 0
        self.playhead_ms = 0
        self.selected_time = None
        self.fps = 30
        self._drag_time = None
        self._drag_target = None
        self._press_x = 0
        self.setMinimumHeight(62)
        self.setMaximumHeight(82)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Clip-relative keyframe strip")
        self.setToolTip("Click a diamond to select it. Drag to move it; Delete removes it. Blank space seeks.")

    def set_keys(self, keys, duration_ms, offset_ms, playhead_ms, selected_time, fps=30):
        self.keys = list(keys)
        self.duration_ms = max(1, duration_ms)
        self.offset_ms = offset_ms
        self.playhead_ms = playhead_ms
        self.selected_time = selected_time
        self.fps = fps
        self.update()

    def x_for_time(self, stored_time):
        local = stored_time - self.offset_ms
        return self.MARGIN + local * max(1, self.width() - 2 * self.MARGIN) / self.duration_ms

    def time_for_x(self, x):
        local = (x - self.MARGIN) * self.duration_ms / max(1, self.width() - 2 * self.MARGIN)
        local = max(0, min(self.duration_ms, round(round(local * self.fps / 1000) * 1000 / self.fps)))
        return local + self.offset_ms

    def _hit(self, x):
        visible = [key for key in self.keys if 0 <= key.time_ms - self.offset_ms <= self.duration_ms]
        return min((key for key in visible if abs(self.x_for_time(key.time_ms) - x) <= 8),
                   key=lambda key: abs(self.x_for_time(key.time_ms) - x), default=None)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), theme_color("surface.graph"))
        width = max(1, self.width() - 2 * self.MARGIN)
        painter.setPen(theme_color("text.faint"))
        painter.drawLine(self.MARGIN, 25, self.MARGIN + width, 25)
        painter.setPen(theme_color("text.muted"))
        painter.drawText(self.MARGIN, 53, "0.000 s")
        end_text = f"{self.duration_ms / 1000:.3f} s"
        painter.drawText(QRect(self.MARGIN, 38, width, 20), Qt.AlignmentFlag.AlignRight, end_text)
        for key in self.keys:
            local = key.time_ms - self.offset_ms
            if not 0 <= local <= self.duration_ms:
                continue
            x = round(self.x_for_time(key.time_ms))
            active = local == self.playhead_ms
            selected = key.time_ms == self.selected_time
            painter.setPen(QPen(QColor("#f3c46a" if active else "#72b4f1" if selected else "#c0c9d8"), 2))
            painter.setBrush(QColor("#f3c46a" if active else "#397ec4" if selected else "#66778d"))
            painter.drawPolygon(QPolygon([QPoint(x, 17), QPoint(x + 7, 25),
                                          QPoint(x, 33), QPoint(x - 7, 25)]))
        if 0 <= self.playhead_ms <= self.duration_ms:
            x = round(self.x_for_time(self.playhead_ms + self.offset_ms))
            painter.setPen(QPen(theme_color("playhead"), 1))
            painter.drawLine(x, 7, x, 38)
        if self._drag_target is not None:
            x = round(self.x_for_time(self._drag_target))
            painter.setPen(QPen(theme_color("text.on_accent"), 2, Qt.PenStyle.DashLine))
            painter.drawLine(x, 7, x, 38)
        if self.hasFocus():
            painter.setPen(QPen(theme_color("accent"), 1))
            painter.drawRect(self.rect().adjusted(0, 0, -1, -1))

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        self.setFocus()
        key = self._hit(event.position().x())
        if key:
            self._drag_time = key.time_ms
            self._drag_target = key.time_ms
            self._press_x = event.position().x()
            self.keySelected.emit(key.time_ms)
        else:
            self.seekRequested.emit(self.time_for_x(event.position().x()) - self.offset_ms)
        event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_time is not None and event.buttons() & Qt.MouseButton.LeftButton:
            if abs(event.position().x() - self._press_x) >= 3:
                self._drag_target = self.time_for_x(event.position().x())
                self.update()
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._drag_time is not None:
            old, new = self._drag_time, self._drag_target
            self._drag_time = self._drag_target = None
            if new != old:
                self.keyMoved.emit(old, new)
            self.update()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self._drag_time is not None:
            self._drag_time = self._drag_target = None
            self.update()
            event.accept()
        elif event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.deleteRequested.emit()
            event.accept()
        else:
            super().keyPressEvent(event)


# Right-click easing on a lane's key (UI_GAP row 22). Each is ONE existing Editor.set_keyframe call. A key's mode
# shapes the stretch AFTER it (effects.effect_value), so "Ease In" (slow into this key) changes the key before it.
LANE_EASINGS = (
    ("ease_in", "Ease In (slow into this key)"),
    ("ease_out", "Ease Out (slow out of this key)"),
    ("easy_ease", "Easy Ease (slow at both ends, to the next key)"),
    ("linear", "Linear (to the next key)"),
    ("hold", "Hold (jump at the next key)"),
)
EASING_MODES = {  # easing -> (interpolation, cubic curve or None to keep the key's curve)
    "ease_in": ("cubic", [0.0, 0.0, 0.58, 1.0]),
    "ease_out": ("cubic", [0.42, 0.0, 1.0, 1.0]),
    "easy_ease": ("ease_in_out", None),
    "linear": ("linear", None),
    "hold": ("hold", None),
}


class KeyframeLane(KeyframeStrip):
    """One animated property's keys in a thin lane under its row in Effect Controls (UI_GAP row 22): the clip span,
    the playhead and the keys as diamonds. Click selects a key, drag moves it (one undo), blank space moves the
    playhead, Delete removes the selected key, right-click offers the easing (LANE_EASINGS) and Delete Key."""
    easingRequested = Signal(int, str)  # the key's stored time, an easing name from LANE_EASINGS

    MARGIN = 7

    def __init__(self, label: str = "", parent=None):
        super().__init__(parent)
        self.setMinimumHeight(18)
        self.setMaximumHeight(18)
        self.setAccessibleName(f"{label} keyframe lane".strip())
        self.setToolTip("This property's keys over the clip. Click a diamond to select it, drag to move it, Delete "
                        "removes it, right-click for easing. A click on empty space moves the playhead there.")

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), theme_color("surface.sunken"))
        left = round(self.x_for_time(self.offset_ms))
        right = round(self.x_for_time(self.offset_ms + self.duration_ms))
        painter.fillRect(QRect(left, 3, max(1, right - left), self.height() - 6), theme_color("surface.raised"))
        middle = self.height() // 2
        if 0 <= self.playhead_ms <= self.duration_ms:
            x = round(self.x_for_time(self.playhead_ms + self.offset_ms))
            painter.setPen(QPen(theme_color("playhead"), 1))
            painter.drawLine(x, 0, x, self.height())
        for key in self.keys:
            local = key.time_ms - self.offset_ms
            if not 0 <= local <= self.duration_ms:
                continue
            x = round(self.x_for_time(key.time_ms))
            active, selected = local == self.playhead_ms, key.time_ms == self.selected_time
            outline = "playhead" if active else "accent.line" if selected else "text.secondary"
            painter.setPen(QPen(theme_color(outline), 1))
            painter.setBrush(theme_color("playhead" if active else "accent" if selected else "text.muted"))
            painter.drawPolygon(QPolygon([QPoint(x, middle - 5), QPoint(x + 5, middle),
                                          QPoint(x, middle + 5), QPoint(x - 5, middle)]))
        if self._drag_target is not None:
            x = round(self.x_for_time(self._drag_target))
            painter.setPen(QPen(theme_color("text.on_accent"), 1, Qt.PenStyle.DashLine))
            painter.drawLine(x, 0, x, self.height())
        if self.hasFocus():
            painter.setPen(QPen(theme_color("focus"), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        painter.end()

    def key_menu(self, key) -> QMenu:
        """The right-click menu of one key: the easings that apply to it, then Delete Key."""
        menu = QMenu(self)
        times = [other.time_ms for other in self.keys]
        index = times.index(key.time_ms) if key.time_ms in times else -1
        for name, label in LANE_EASINGS:
            action = menu.addAction(label)
            action.setData(name)
            # Ease In shapes the stretch before the key; the others the stretch after it.
            action.setEnabled(index > 0 if name == "ease_in" else 0 <= index < len(times) - 1)
            action.triggered.connect(lambda _checked=False, name=name, time_ms=key.time_ms:
                                     self.easingRequested.emit(time_ms, name))
        menu.addSeparator()
        delete = menu.addAction("Delete Key")
        delete.setData("delete")
        delete.triggered.connect(self.deleteRequested.emit)
        return menu

    def contextMenuEvent(self, event):
        key = self._hit(event.pos().x())
        if key is None:
            return super().contextMenuEvent(event)
        self.keySelected.emit(key.time_ms)
        self.key_menu(key).exec(event.globalPos())
        event.accept()


class _EffectSection(QWidget):
    """One effect in Effect Controls (UI_GAP row 21): a header - fold arrow, on / off tick, name, reset arrow and a
    menu (Save as Preset, Duplicate, Remove) - over the effect's property rows. A click on the section makes it the
    current effect (the monitor's handles and the Keyframes box follow it); the current one has a bar on its left."""
    activated = Signal(str)

    def __init__(self, effect, opened: bool = True, parent=None):
        super().__init__(parent)
        self.effect_id, self.kind = effect.id, effect.kind
        self.current = False
        # Per-effect controls by property name (the panel's fields / sliders / ... point at the current section's).
        self.fields, self.sliders, self.diamonds, self.animation_buttons = {}, {}, {}, {}
        self.slider_ranges, self.lanes, self.key_steps = {}, {}, {}
        title = EFFECT_NAMES.get(effect.kind, effect.kind)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE[1], 0, 0, SPACE[0])
        layout.setSpacing(2)
        header = QHBoxLayout()
        header.setSpacing(SPACE[0])
        self.fold = QToolButton()
        self.fold.setCheckable(True)
        self.fold.setChecked(opened)
        self.fold.setAutoRaise(True)
        self.fold.setAccessibleName(f"Show or hide {title}")
        self.fold.setToolTip(f"Show or hide the properties of {title}.")
        self.enabled_box = QCheckBox()
        self.enabled_box.setChecked(effect.enabled)
        self.enabled_box.setAccessibleName(f"{title} on")
        self.enabled_box.setToolTip("On / off. An effect that is off is skipped (bypassed). One undo.")
        self.name_label = QLabel(title)
        self.name_label.setToolTip(f"{title}. Click to make it the current effect.")
        self.reset_button = IconButton("rotate-ccw", f"Reset {title} to its default values (one undo)", size=14)
        self.menu_button = IconButton("ellipsis-vertical", f"More for {title}: Save as Preset, Duplicate, Remove",
                                      size=14)
        self.menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu_button.setStyleSheet("QToolButton::menu-indicator { image: none; }")
        self.menu = QMenu(self.menu_button)
        self.save_action = self.menu.addAction("Save as Preset…")
        self.duplicate_action = self.menu.addAction("Duplicate")
        self.remove_action = self.menu.addAction("Remove")
        self.menu_button.setMenu(self.menu)
        header.addWidget(self.fold)
        header.addWidget(self.enabled_box)
        header.addWidget(self.name_label, 1)
        header.addWidget(self.reset_button)
        header.addWidget(self.menu_button)
        layout.addLayout(header)
        self.body = None
        self.form = None
        self.fold.toggled.connect(self._show)
        self._show(opened)

    def new_body(self, retire) -> QFormLayout:
        """An empty body for the property rows; the old one is handed to ``retire`` (out of the tree at once)."""
        if self.body is not None:
            self.layout().removeWidget(self.body)
            retire(self.body)
        self.body = QWidget()
        self.form = QFormLayout(self.body)
        self.form.setContentsMargins(SPACE[2], 0, 0, SPACE[0])
        self.form.setVerticalSpacing(SPACE[0])
        self.layout().addWidget(self.body)
        self.body.setVisible(self.fold.isChecked())
        return self.form

    def _show(self, opened: bool) -> None:
        self.fold.setArrowType(Qt.ArrowType.DownArrow if opened else Qt.ArrowType.RightArrow)
        if self.body is not None:
            self.body.setVisible(opened)

    def is_open(self) -> bool:
        return self.fold.isChecked()

    def set_open(self, opened: bool) -> None:
        self.fold.setChecked(bool(opened))

    def set_current(self, current: bool) -> None:
        if current != self.current:
            self.current = current
            font = self.name_label.font()
            font.setBold(current)
            self.name_label.setFont(font)
            self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.activated.emit(self.effect_id)
            event.accept()
        else:
            super().mousePressEvent(event)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setPen(theme_color("line.subtle"))
        painter.drawLine(0, self.height() - 1, self.width(), self.height() - 1)
        if self.current:
            painter.fillRect(QRect(0, 0, 3, self.height() - 1), theme_color("accent"))
        painter.end()


class _ReturnAdds(QObject):
    """Return / Enter in the effects search box adds the matched effect (exactly once)."""

    def __init__(self, callback, parent=None):
        super().__init__(parent)
        self.callback = callback

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.callback()
            return True
        return False


class _WheelGuard(QObject):
    """Wheel over an unfocused combo/spin box scrolls the panel instead of
    silently changing an effect type or value (click first to edit)."""

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Wheel and not watched.hasFocus():
            parent = watched.parentWidget()
            while parent is not None and not isinstance(parent, QScrollArea):
                parent = parent.parentWidget()
            if parent is not None:
                QApplication.sendEvent(parent.verticalScrollBar(), event)
            return True
        return False


def _picture_fields(template: dict) -> dict:
    """{key: None} for image parameters, {key: {item key: None}} for a repeater's image items."""
    fields = {}
    for parameter in template.get("parameters", []):
        if parameter.get("kind") == "image":
            fields[parameter["key"]] = None
        elif parameter.get("kind") == "repeater":
            inner = {item["key"]: None for item in parameter.get("item", []) if item.get("kind") == "image"}
            if inner:
                fields[parameter["key"]] = inner
    return fields


def _new_pictures(values: dict, before: dict, fields: dict) -> list:
    """The picture paths in ``values`` that were not in ``before`` (a newly chosen file)."""
    found = []
    for key, inner in fields.items():
        if inner is None:
            path = values.get(key)
            if path and path != before.get(key):
                found.append(path)
            continue
        old = {(index, item_key): item.get(item_key) for index, item in enumerate(before.get(key) or [])
               for item_key in inner}
        for index, item in enumerate(values.get(key) or []):
            for item_key in inner:
                path = item.get(item_key) if isinstance(item, dict) else None
                if path and path != old.get((index, item_key)):
                    found.append(path)
    return found


class EffectsPanel(QWidget):
    editRequested = Signal(object)
    previewEditRequested = Signal(object)
    editGraphicRequested = Signal(str)
    seekRequested = Signal(int)
    validationFailed = Signal(str)
    selectionChanged = Signal()  # The highlighted effect changed (monitor handles follow it).
    trackRequested = Signal(str, str)  # clip id, effect id: motion tracking for a mask / transform
    pickRequested = Signal(str, str)   # clip id, effect id: pick a neutral on the monitor (White Balance)
    isolateRequested = Signal(str)     # clip id: make (or remake) the person mask (Isolate Subject)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.project = None
        self.clip_id = ""
        self.effect_id = ""
        self.playhead_ms = 0
        self._clipboard = None
        self.fields = {}
        self.diamonds = {}
        self.animation_buttons = {}
        self.sliders = {}
        self._slider_ranges = {}
        self._field_widgets = []
        self._form_identity = None
        self._building = False
        self._pending = {}
        self._slider_gesture = False
        self._selected_key_time = None
        self._commit_timer = QTimer(self)
        self._commit_timer.setSingleShot(True)
        self._commit_timer.setInterval(85)
        self._commit_timer.timeout.connect(self.flush_pending_edits)
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(65)
        self._preview_timer.timeout.connect(self._preview_pending)
        self._wheel_guard = _WheelGuard(self)

        layout = QVBoxLayout(self)
        self.title = QLabel("Select a timeline clip")
        self.title.setWordWrap(True)
        layout.addWidget(self.title)
        self.playhead_label = QLabel("")
        self.playhead_label.setWordWrap(True)
        layout.addWidget(self.playhead_label)
        self.feedback_label = QLabel("")
        self.feedback_label.setWordWrap(True)
        self.feedback_label.setStyleSheet("color: #efb66c;")
        layout.addWidget(self.feedback_label)
        self.graphic_panel = GraphicPanel()
        self.graphic_panel.editRequested.connect(lambda operation: self._validated_request(operation))
        self.graphic_panel.previewEditRequested.connect(lambda operation: self._validated_request(operation, preview=True))
        self.graphic_panel.dialogRequested.connect(lambda: self.editGraphicRequested.emit(self.clip_id))
        layout.addWidget(self.graphic_panel)
        self.edit_graphic_button = QPushButton("Edit Text / Shape in a dialog...")
        self.edit_graphic_button.setToolTip("The full form (name, vector path nodes). Everyday edits live in the panel above.")
        self.edit_graphic_button.clicked.connect(lambda: self.editGraphicRequested.emit(self.clip_id))
        layout.addWidget(self.edit_graphic_button)
        # Template (order of work step 11): a template instance's parameters, one control each; a change runs
        # template.values (one undo). Hidden for everything else.
        self.template_box = QGroupBox("Template")
        self.template_layout = QVBoxLayout(self.template_box)
        self.template_layout.setContentsMargins(6, 4, 6, 4)
        self.template_widget = None
        self._template_identity = None
        self.picture_check = None  # Set by the window: a picture chosen here goes through the content policy.
        self.template_box.hide()
        layout.addWidget(self.template_box)
        add_row = QHBoxLayout()
        self.kind_combo = QComboBox()
        self.kind_combo.setAccessibleName("Effects browser")
        self.kind_combo.setToolTip("Effects by family; type to search (for example 'blur', 'key', 'sepia', 'pin') and press "
                                   "Enter or Add.")
        listed = set()
        for number, (family, kinds) in enumerate(EFFECT_FAMILIES.items()):
            if number:
                self.kind_combo.insertSeparator(self.kind_combo.count())
            for kind in kinds:
                if kind in EFFECT_NAMES:
                    self.kind_combo.addItem(EFFECT_NAMES[kind], kind)
                    listed.add(kind)
        for kind, label in EFFECT_NAMES.items():  # Anything a family forgot still shows.
            if kind not in listed:
                self.kind_combo.addItem(label, kind)
        self.kind_combo.setEditable(True)
        self.kind_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.kind_combo.lineEdit().setPlaceholderText("Search effects...")
        # Enter adds once: a key filter consumes Return before the completer and the
        # line edit each report it (returnPressed fires twice with a completer).
        self._return_adds = _ReturnAdds(self.add_effect, self)
        self.kind_combo.lineEdit().installEventFilter(self._return_adds)
        self.kind_completer = QCompleter(self.kind_combo.model(), self.kind_combo)
        self.kind_completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.kind_completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self.kind_completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.kind_combo.setCompleter(self.kind_completer)
        add_row.addWidget(self.kind_combo, 1)
        self.add_button = QPushButton("Add")
        self.add_button.clicked.connect(self.add_effect)
        add_row.addWidget(self.add_button)
        layout.addLayout(add_row)
        # The clip's effects in order. Effect Controls shows them as sections in one list (below); this hidden list
        # stays as the model of the CURRENT effect (Up / Down / Remove act on it, the monitor's handles follow it).
        self.stack = QListWidget(self)
        self.stack.setAccessibleName("Ordered clip effect stack")
        self.stack.currentRowChanged.connect(self._effect_selected)
        self.stack.hide()
        # Two rows (was one) so the panel never needs a horizontal scrollbar.
        tools = QGridLayout()
        tools.setHorizontalSpacing(4)
        self.move_buttons = []  # Up / Down: off for Subject Isolation, which always merges first whatever its place.
        for index, (text, tip, callback) in enumerate((
                ("Up", "Move the selected effect earlier in the stack", lambda: self.move_effect(-1)),
                ("Down", "Move the selected effect later in the stack", lambda: self.move_effect(1)),
                ("Remove", "Remove the selected effect", self.remove_effect),
                ("Copy", "Copy this clip's effect stack", self.copy_effects),
                ("Paste", "Paste a copied effect stack onto this clip", self.paste_effects))):
            button = QPushButton(text)
            button.setToolTip(tip)
            button.setMinimumWidth(0)
            button.clicked.connect(callback)
            if text in ("Up", "Down"):
                self.move_buttons.append((button, tip))
            tools.addWidget(button, index // 3, index % 3)
        layout.addLayout(tools)
        # The current effect's on / off tick is the one in its section header; this stands in when there is none.
        self._no_effect_box = QCheckBox("Effect enabled", self)
        self._no_effect_box.setEnabled(False)
        self._no_effect_box.hide()
        self.enabled_box = self._no_effect_box
        self.track_button = QPushButton("Track Motion Forward from Playhead")
        self.track_button.setToolTip("Follow the object inside the Rectangle / Ellipse Mask from the playhead to the clip "
                                     "end. On a Mask the mask follows it; on Transform the picture / title is attached to it.")
        self.track_button.clicked.connect(lambda: self.trackRequested.emit(self.clip_id, self.effect_id))
        self.track_button.hide()
        layout.addWidget(self.track_button)
        self.pick_button = QPushButton("Pick a Neutral Grey / White on the Monitor")
        self.pick_button.setToolTip("Then click something that should be colourless in the picture (a white wall, a grey "
                                    "card, paper): the gains are set so it turns neutral. Esc cancels.")
        self.pick_button.clicked.connect(lambda: self.pickRequested.emit(self.clip_id, self.effect_id))
        self.pick_button.hide()
        layout.addWidget(self.pick_button)
        self.isolate_button = QPushButton("Make the Person Mask Again…")
        self.isolate_button.setToolTip("Find the person in every frame of this clip again (after trimming it longer, "
                                       "or with the other quality setting).")
        self.isolate_button.clicked.connect(lambda: self.isolateRequested.emit(self.clip_id))
        self.isolate_button.hide()
        layout.addWidget(self.isolate_button)
        # Effect Controls (UI_GAP rows 21 and 22): every effect of the clip is a folding section in this one
        # scrolling list, each property row with its keyframe lane.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumHeight(145)
        self.effects_scroll = scroll
        self.parameters = QWidget()
        self.sections_layout = QVBoxLayout(self.parameters)
        self.sections_layout.setContentsMargins(0, 0, 0, 0)
        self.sections_layout.setSpacing(SPACE[0])
        self.empty_effects = hint("No effects on this clip yet. Search above and press Add.")
        self.empty_effects.hide()
        self.sections_layout.addWidget(self.empty_effects)
        self.sections_layout.addStretch(1)
        self._sections = {}       # effect id -> _EffectSection, in the clip's order
        self._open_sections = {}  # effect id -> open (remembered while the panel lives)
        self._graveyard = QWidget()  # Retired rows wait here for deleteLater, outside the panel's tree.
        scroll.setWidget(self.parameters)
        layout.addWidget(scroll, 1)
        self.apply_button = QPushButton("Apply Parameters")
        self.apply_button.setToolTip("Optional precision/batch fallback. Property values otherwise apply automatically.")
        self.apply_button.clicked.connect(self.apply_parameters)
        layout.addWidget(self.apply_button)
        self.key_controls = QWidget()
        key_layout = QVBoxLayout(self.key_controls)
        key_layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        row.addWidget(QLabel("Keyframes"))
        self.key_param = QComboBox()
        self.key_param.currentIndexChanged.connect(self._show_keys)
        row.addWidget(self.key_param, 1)
        self.previous_key_button = QPushButton("Previous")
        self.previous_key_button.clicked.connect(lambda: self.navigate_key(-1))
        self.next_key_button = QPushButton("Next")
        self.next_key_button.clicked.connect(lambda: self.navigate_key(1))
        row.addWidget(self.previous_key_button)
        row.addWidget(self.next_key_button)
        key_layout.addLayout(row)
        self.key_strip = KeyframeStrip()
        self.key_strip.keySelected.connect(lambda time_ms: self._select_key(time_ms, seek=True))
        self.key_strip.keyMoved.connect(self.move_selected_key)
        self.key_strip.deleteRequested.connect(self.remove_keyframe)
        self.key_strip.seekRequested.connect(self._seek_local)
        key_layout.addWidget(self.key_strip)
        self.value_graph = ValueGraph()
        key_layout.addWidget(self.value_graph)
        self.speed_toggle = QCheckBox("Show speed (change per second)")
        self.speed_toggle.setAccessibleName("Show speed graph")
        self.speed_toggle.toggled.connect(self._speed_toggled)
        key_layout.addWidget(self.speed_toggle)
        interpolation_row = QHBoxLayout()
        interpolation_row.addWidget(QLabel("Interpolation"))
        self.interpolation = QComboBox()
        for label, value in (("Linear", "linear"), ("Hold", "hold"), ("Ease In / Out", "ease_in_out"), ("Cubic Bezier", "cubic")):
            self.interpolation.addItem(label, value)
        self.interpolation.currentIndexChanged.connect(self._interpolation_changed)
        interpolation_row.addWidget(self.interpolation)
        self.curve_button = QPushButton("Edit Curve…")
        self.curve_button.setToolTip("Edit the selected keyframe's outgoing cubic curve and reuse easing presets.")
        self.curve_button.clicked.connect(self.edit_curve)
        interpolation_row.addWidget(self.curve_button)
        interpolation_row.addStretch()
        key_layout.addLayout(interpolation_row)
        precision_row = QHBoxLayout()
        precision_row.addWidget(QLabel("Key time (clip-relative)"))
        self.key_time = QDoubleSpinBox()
        self.key_time.setRange(-604800, 604800)
        self.key_time.setDecimals(3)
        self.key_time.setSuffix(" s")
        self.key_time.setToolTip("Precision fallback. Negative times retain animation before a trimmed clip.")
        precision_row.addWidget(self.key_time)
        key_layout.addLayout(precision_row)
        key_buttons = QHBoxLayout()
        self.add_key_button = QPushButton("Add / Update Keyframe")
        self.add_key_button.setToolTip("Precision fallback using the clip-relative key time above.")
        self.add_key_button.clicked.connect(self.add_keyframe)
        self.remove_key_button = QPushButton("Remove Keyframe")
        self.remove_key_button.clicked.connect(self.remove_keyframe)
        key_buttons.addWidget(self.add_key_button)
        key_buttons.addWidget(self.remove_key_button)
        self.generate_button = QPushButton("Generate Motion…")
        self.generate_button.setToolTip("Wiggle, bounce or repeat the selected property as ordinary keyframes "
                                        "(After Effects expression stand-ins; one undo).")
        self.generate_button.clicked.connect(self.generate_motion)
        key_buttons.addWidget(self.generate_button)
        key_layout.addLayout(key_buttons)
        self.key_table = QTableWidget(0, 3)
        self.key_table.setHorizontalHeaderLabels(["Clip time (s)", "Value", "Interpolation"])
        self.key_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.key_table.setMaximumHeight(100)
        self.key_table.horizontalHeader().setStretchLastSection(True)
        self.key_table.itemSelectionChanged.connect(self._key_selected)
        key_layout.addWidget(self.key_table)
        layout.addWidget(self.key_controls)
        self.set_context(None, "", 0)
        self._guard_wheel()

    def set_context(self, project, clip_id, playhead_ms):
        changed = (clip_id or "") != self.clip_id
        if changed:
            self.cancel_pending_edits()
            self._selected_key_time = None
        self.project = project
        self.clip_id = clip_id or ""
        self.playhead_ms = playhead_ms
        clip = self._clip()
        self.setEnabled(clip is not None)
        self.stack.blockSignals(True)
        self.stack.clear()
        if clip:
            source = project.source(clip.source_id)
            self.title.setText(source.name)
            self.edit_graphic_button.setVisible(source.media_type == "Graphic" and not clip.is_group
                                                and source.graphic.kind != "adjustment")
            self.graphic_panel.set_context(project, clip_id)
            self._show_template(project, clip)
            for effect in clip.effects:
                name = EFFECT_NAMES.get(effect.kind) or ("Transition" if effect.kind == "xfade" else effect.kind)
                self.stack.addItem(("" if effect.enabled else "[Bypassed] ") + name)  # xfade: not in the Add list.
                self.stack.item(self.stack.count() - 1).setData(Qt.ItemDataRole.UserRole, effect.id)
            index = next((i for i, effect in enumerate(clip.effects) if effect.id == self.effect_id), 0)
            if clip.effects:
                self.stack.setCurrentRow(index)
        else:
            self.title.setText("Select a timeline clip")
            self.edit_graphic_button.hide()
            self.graphic_panel.set_context(None, "")
            self._show_template(project, None)
        self.stack.blockSignals(False)
        self._effect_selected(self.stack.currentRow())
        self._sync_fields()
        self._update_clock_labels()
        if changed:
            self.key_time.setValue(max(0, playhead_ms - clip.start_ms) / 1000 if clip else 0)

    def update_playhead(self, position):
        changed = position != self.playhead_ms
        self.playhead_ms = position
        clip = self._clip()
        if changed:
            if not clip or position - clip.start_ms + clip.effect_offset_ms != self._selected_key_time:
                self._selected_key_time = None  # A playhead moved ONTO the selected key (Go to key) keeps it.
            if clip and not self.key_time.hasFocus():
                self.key_time.setValue((position - clip.start_ms) / 1000)
            self._sync_fields(animated_only=True)  # Only animated values depend on the playhead.
            self._show_keys()
        self._update_clock_labels()

    def _clip(self):
        if self.project and self.clip_id:
            return next((clip for clip in self.project.clips if clip.id == self.clip_id), None)
        return None

    def _effect(self):
        clip = self._clip()
        return next((effect for effect in clip.effects if effect.id == self.effect_id), None) if clip else None

    def _inside_clip(self):
        clip = self._clip()
        return bool(clip and clip.start_ms <= self.playhead_ms <= clip.end_ms)

    def _animation_time(self):
        clip = self._clip()
        return self.playhead_ms - clip.start_ms + clip.effect_offset_ms if clip else 0

    def _update_clock_labels(self):
        clip = self._clip()
        if clip:
            local = (self.playhead_ms - clip.start_ms) / 1000
            state = "" if self._inside_clip() else " - PLAYHEAD OUTSIDE SELECTED CLIP"
            self.playhead_label.setText(f"Playhead {local:.3f} s clip-relative / {self.playhead_ms / 1000:.3f} s timeline{state}")
        else:
            self.playhead_label.setText("")
        if clip:
            clock, inside = self._animation_time(), self._inside_clip()
            local = self.playhead_ms - clip.start_ms
            shown_param = self.key_param.currentData()
            for each in clip.effects:
                section = self._sections.get(each.id)
                if section is None:
                    continue
                for name, button in section.diamonds.items():
                    keys = each.keyframes.get(name, [])
                    active = inside and any(key.time_ms == clock for key in keys)
                    button.setText("\u25c6" if active else "\u25c7")
                    button.setToolTip("Remove this property's keyframe at the playhead." if active
                                      else "Add a keyframe for this property at the playhead.")
                    button.setEnabled(inside)
                    style = (f"color: {theme_color('playhead' if active else 'accent.line').name()};"
                             if keys else "")
                    if button.styleSheet() != style:
                        button.setStyleSheet(style)
                    animation = section.animation_buttons[name]
                    animation.blockSignals(True)
                    animation.setChecked(bool(keys))
                    animation.setText("\u25cf" if keys else "\u25cb")
                    animation.blockSignals(False)
                    section.fields[name].setEnabled(not keys or inside)
                    if name in section.sliders:
                        section.sliders[name].setEnabled(not keys or inside)
                    # Row 22: the lane and the previous / next key buttons show only for an animated property.
                    seen = [key for key in keys if 0 <= key.time_ms - clip.effect_offset_ms <= clip.duration_ms]
                    previous, following = section.key_steps[name]
                    previous.setVisible(bool(keys))
                    following.setVisible(bool(keys))
                    previous.setEnabled(any(key.time_ms < clock for key in seen))
                    following.setEnabled(any(key.time_ms > clock for key in seen))
                    lane = section.lanes[name]
                    lane.setVisible(bool(keys))
                    if keys:
                        chosen = self._selected_key_time if each.id == self.effect_id and name == shown_param else None
                        lane.set_keys(keys, clip.duration_ms, clip.effect_offset_ms, local, chosen,
                                      self.project.fps if self.project else 30)
        self._update_strip()

    def _request(self, operation):
        self.editRequested.emit(operation)

    # ----- Template (an instance of a library template, docs/TEMPLATE_FORMAT_V2.md)
    def _clear_template_box(self) -> None:
        while self.template_layout.count():
            item = self.template_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.template_widget = None

    def forget_template(self) -> None:
        """The library changed (a template deleted or imported): the next context builds the section afresh."""
        self._template_identity = None

    def _show_template(self, project, clip) -> None:
        """The Template section for a composition clip that carries Graphic.template: the library template's
        parameters with the instance's values; after undo / redo the controls follow; a template that left the
        library leaves the instance as plain layers (said so)."""
        record = None
        if clip is not None and project is not None:
            try:
                source = project.source(clip.source_id)
            except ValueError:
                source = None
            graphic = source.graphic if source is not None and source.media_type == "Graphic" else None
            record = getattr(graphic, "template", None) if graphic is not None else None
        if not record:
            self.template_box.hide()
            self._clear_template_box()
            self._template_identity = None
            return
        identity = (clip.id, record.get("id"), record.get("version"))
        if identity == self._template_identity and self.template_widget is not None:
            self.template_widget.set_values(dict(record.get("values") or {}))
            self.template_box.show()
            return
        self._clear_template_box()
        store = getattr(Editor, "template_store", None)
        template = None
        try:
            template = store.get(record["id"]) if store is not None else None
        except (ValueError, OSError, KeyError):
            template = None
        if template is None:
            note = QLabel("This template has left the library; the instance stays an editable composition "
                          "(double-click it to edit its layers).")
            note.setWordWrap(True)
            self.template_layout.addWidget(note)
        else:
            from template_panel import TemplateValuesWidget
            widget = TemplateValuesWidget(template, dict(record.get("values") or {}))
            clip_id, before = clip.id, dict(record.get("values") or {})
            pictures = _picture_fields(template)

            def changed(values, clip_id=clip_id, before=before, pictures=pictures):
                check = self.picture_check

                def apply(editor):
                    if check is not None:  # New pictures go through the content policy, like an import.
                        for path in _new_pictures(values, before, pictures):
                            check(path)
                    editor.set_template_values(clip_id, values)
                self._request(apply)
            widget.valuesChanged.connect(changed)
            self.template_layout.addWidget(widget)
            self.template_widget = widget
        self._template_identity = identity
        self.template_box.show()

    def _validated_request(self, operation, *, preview=False):
        try:
            if self.project is None:
                return False
            trial = Editor(self.project)
            operation(trial)
        except (ValueError, TypeError) as error:
            self.feedback_label.setText(str(error))
            self.validationFailed.emit(str(error))
            return False
        self.feedback_label.setText("")
        if preview:
            self.previewEditRequested.emit(operation)
        else:
            self._request(operation)
        return True

    def add_effect(self):
        self.flush_pending_edits()
        clip_id, kind = self.clip_id, self.searched_effect_kind()
        if kind is None:
            self.feedback_label.setText(f"No effect matches '{self.kind_combo.currentText().strip()}'. "
                                        "Try a word like blur, key, colour, pin or text.")
            return
        if kind == "subject":
            # Its person mask has to be made first: Isolate Subject adds the effect when it is ready.
            self.isolateRequested.emit(clip_id)
            return

        def add(editor):
            self.effect_id = editor.add_effect(clip_id, kind)
        self._request(add)

    def searched_effect_kind(self):
        """The effect kind the browser names: its selected item, or the only item whose
        name contains the typed text (case-insensitive); None when nothing matches."""
        text = self.kind_combo.currentText().strip()
        index = self.kind_combo.findText(text, Qt.MatchFlag.MatchFixedString)
        if index >= 0 and self.kind_combo.itemData(index):
            return self.kind_combo.itemData(index)
        if not text:
            return self.kind_combo.currentData()
        matches = [self.kind_combo.itemData(i) for i in range(self.kind_combo.count())
                   if self.kind_combo.itemData(i) and text.lower() in self.kind_combo.itemText(i).lower()]
        return matches[0] if len(matches) == 1 else None

    def remove_effect(self):
        self.cancel_pending_edits()
        if self._effect():
            clip_id, effect_id = self.clip_id, self.effect_id
            self._request(lambda editor: editor.remove_effect(clip_id, effect_id))

    def move_effect(self, direction):
        self.flush_pending_edits()
        if self._effect():
            clip_id, effect_id = self.clip_id, self.effect_id
            self._request(lambda editor: editor.move_effect(clip_id, effect_id, direction))

    def copy_effects(self):
        self.flush_pending_edits()
        if self._clip():
            self._clipboard = deepcopy(self._clip().effects)

    def paste_effects(self):
        self.flush_pending_edits()
        if self._clip() and self._clipboard is not None:
            clip_id, effects = self.clip_id, deepcopy(self._clipboard)
            self._request(lambda editor: editor.paste_effects(clip_id, effects))

    def set_enabled(self, enabled):
        self.flush_pending_edits()
        if self._effect() and not self._building:
            clip_id, effect_id = self.clip_id, self.effect_id
            self._request(lambda editor: editor.set_effect_enabled(clip_id, effect_id, enabled))

    # ----- Effect Controls: one section per effect (UI_GAP row 21)
    def _section_effect(self, effect_id):
        clip = self._clip()
        return next((effect for effect in clip.effects if effect.id == effect_id), None) if clip else None

    def _stack_row(self, effect_id):
        return next((row for row in range(self.stack.count())
                     if self.stack.item(row).data(Qt.ItemDataRole.UserRole) == effect_id), -1)

    def _focus_property(self, effect_id, name=None):
        """Make ``effect_id`` the current effect (another effect's waiting edits are committed first) and, with
        ``name``, show that property in the Keyframes box. False when the effect is not on the clip."""
        if effect_id != self.effect_id:
            self.flush_pending_edits()
            row = self._stack_row(effect_id)
            if row < 0:
                return False
            self.stack.setCurrentRow(row)
            if self.effect_id != effect_id:
                return False
        if name is not None:
            index = self.key_param.findData(name)
            if index >= 0 and index != self.key_param.currentIndex():
                self.key_param.setCurrentIndex(index)
        return True

    def _section_activated(self, effect_id):
        self._focus_property(effect_id)

    def _set_effect_enabled(self, effect_id, enabled):
        """A section's on / off tick: one Editor.set_effect_enabled (one undo)."""
        if self._building or self._section_effect(effect_id) is None:
            return
        self.flush_pending_edits()
        clip_id = self.clip_id
        self._request(lambda editor: editor.set_effect_enabled(clip_id, effect_id, enabled))

    def reset_effect(self, effect_id):
        """The section's reset arrow: every property back to the effect's defaults and its animation removed, in ONE
        undo step (a group of existing commands). Fade keeps its clip-specific end."""
        effect = self._section_effect(effect_id)
        if effect is None:
            return False
        self.cancel_pending_edits()
        defaults = {name: deepcopy(value) for name, value in EFFECT_SPECS[effect.kind]["defaults"].items()
                    if name != "end_ms"}
        animated = sorted(name for name, keys in effect.keyframes.items() if keys)
        clip_id, clock, label = self.clip_id, self._animation_time(), EFFECT_NAMES.get(effect.kind, effect.kind)

        def reset(editor):
            editor.begin_group(f"Reset {label}")
            try:
                for name in animated:
                    editor.clear_property_animation(clip_id, effect_id, name, clock)
                editor.update_effect(clip_id, effect_id, defaults)
            finally:
                editor.end_group()
        self._selected_key_time = None
        return self._validated_request(reset)

    def duplicate_effect(self, effect_id):
        """Menu > Duplicate: a copy (values and animation) right after the effect, made current; ONE undo step."""
        clip, effect = self._clip(), self._section_effect(effect_id)
        if effect is None:
            return False
        if effect.kind == "subject":
            self.feedback_label.setText("Subject Isolation works once per clip; it cannot be duplicated.")
            return False
        self.flush_pending_edits()
        clip_id, copy, label = self.clip_id, deepcopy(effect), EFFECT_NAMES.get(effect.kind, effect.kind)
        steps = len(clip.effects) - 1 - clip.effects.index(effect)  # From the end to just after the original.

        def duplicate(editor):
            editor.begin_group(f"Duplicate {label}")
            try:
                editor.paste_effects(clip_id, [copy])
                new_id = editor.project.clip(clip_id).effects[-1].id
                for _step in range(steps):
                    editor.move_effect(clip_id, new_id, -1)
            finally:
                editor.end_group()
            self.effect_id = new_id
        return self._validated_request(duplicate)

    def remove_effect_id(self, effect_id):
        """Menu > Remove: one Editor.remove_effect (one undo)."""
        if self._section_effect(effect_id) is None:
            return False
        if effect_id == self.effect_id:
            self.cancel_pending_edits()
        else:
            self.flush_pending_edits()
        clip_id = self.clip_id
        self._request(lambda editor: editor.remove_effect(clip_id, effect_id))
        return True

    def preset_payload(self, effect_id):
        """An effect as an effect preset: its values and animation (the same shape as Effects > Save Selected
        Effect as Preset). None for Fade, whose timing belongs to its clip."""
        effect = self._section_effect(effect_id)
        if effect is None or effect.kind == "fade":
            return None
        return {"kind": effect.kind, "params": deepcopy(effect.params),
                "keyframes": {name: [{"time_ms": key.time_ms, "value": key.value, "interpolation": key.interpolation,
                                      "curve": list(key.curve)} for key in keys]
                              for name, keys in effect.keyframes.items()}}

    def save_effect_preset(self, effect_id):
        """Menu > Save as Preset…: the existing effect presets (the store the window gives as easing_store)."""
        effect = self._section_effect(effect_id)
        store = getattr(self, "easing_store", None)
        payload = self.preset_payload(effect_id)
        if effect is None:
            return None
        if payload is None:
            self.feedback_label.setText("Fade timing belongs to its clip, so it is not saved as a preset.")
            return None
        if store is None:
            self.feedback_label.setText("Effect presets are not available here.")
            return None
        self.flush_pending_edits()
        name, accepted = QInputDialog.getText(self, "Save Effect Preset", "Preset name",
                                              text=EFFECT_SPECS[effect.kind]["label"])
        name = name.strip() if accepted else ""
        if not name:
            return None
        if len(name) > 128 or "\0" in name:
            self.feedback_label.setText("Preset names must be 1-128 visible characters.")
            return None
        try:
            store.save_preset("effect", name, payload)
        except (OSError, ValueError) as error:
            self.feedback_label.setText(f"The effect preset could not be saved: {error}")
            return None
        self.feedback_label.setText(f"Effect preset '{name}' saved. It is available to all projects.")
        return name

    def _retire(self, widget):
        """Take a widget out of the panel at once (a search no longer finds it) and delete it when Qt is idle -
        never in the middle of a signal of one of its own buttons."""
        widget.hide()
        widget.setParent(self._graveyard)
        widget.deleteLater()

    def _build_sections(self, clip):
        """One section per effect of the clip, in its order. Built again only when the effects or their order
        change; values follow through _sync_fields."""
        identity = (self.clip_id, tuple((effect.id, effect.kind) for effect in clip.effects)) if clip else None
        if identity == self._form_identity:
            return False
        self._form_identity = identity
        building, self._building = self._building, True
        for section in self._sections.values():
            self.sections_layout.removeWidget(section)
            self._retire(section)
        self._sections = {}
        for effect in clip.effects if clip else []:
            section = _EffectSection(effect, self._open_sections.get(effect.id, True))
            effect_id = effect.id
            section.activated.connect(self._section_activated)
            section.fold.toggled.connect(lambda opened, effect_id=effect_id:
                                         self._open_sections.__setitem__(effect_id, opened))
            section.enabled_box.toggled.connect(lambda on, effect_id=effect_id: self._set_effect_enabled(effect_id, on))
            section.reset_button.clicked.connect(lambda _checked=False, effect_id=effect_id:
                                                 self.reset_effect(effect_id))
            section.save_action.triggered.connect(lambda _checked=False, effect_id=effect_id:
                                                  self.save_effect_preset(effect_id))
            section.duplicate_action.triggered.connect(lambda _checked=False, effect_id=effect_id:
                                                       self.duplicate_effect(effect_id))
            section.remove_action.triggered.connect(lambda _checked=False, effect_id=effect_id:
                                                    self.remove_effect_id(effect_id))
            section.save_action.setEnabled(effect.kind != "fade")
            section.duplicate_action.setEnabled(effect.kind != "subject")
            self._fill_section(section, effect)
            self.sections_layout.insertWidget(self.sections_layout.count() - 1, section)
            section.show()  # At once, not on Qt's next turn (a refresh right after a rebuild sees it).
            self._sections[effect.id] = section
        self.empty_effects.setVisible(bool(clip) and not clip.effects)
        self._building = building
        self._guard_wheel()
        return True

    def _alias_current(self):
        """fields / sliders / diamonds / ... and enabled_box name the CURRENT effect's controls (as when the panel
        showed one effect at a time)."""
        current = self._sections.get(self.effect_id)
        for section in self._sections.values():
            section.set_current(section is current)
        if current is None:
            self.fields, self.sliders, self.diamonds, self.animation_buttons = {}, {}, {}, {}
            self._slider_ranges = {}
            self.enabled_box = self._no_effect_box
        else:
            self.fields, self.sliders = current.fields, current.sliders
            self.diamonds, self.animation_buttons = current.diamonds, current.animation_buttons
            self._slider_ranges = current.slider_ranges
            self.enabled_box = current.enabled_box

    def _effect_selected(self, row):
        item = self.stack.item(row)
        selected = item.data(Qt.ItemDataRole.UserRole) if item else ""
        if selected != self.effect_id:
            self.cancel_pending_edits()
            self._selected_key_time = None
        self.effect_id = selected
        effect = self._effect()
        self._build_sections(self._clip())
        self._alias_current()
        self.apply_button.setEnabled(effect is not None)
        previous_param = self.key_param.currentData()
        wanted = sorted(EFFECT_SPECS[effect.kind].get("animatable", ())) if effect else []
        current = [self.key_param.itemData(i) for i in range(self.key_param.count())]
        if wanted != current:
            # Only rebuild when the parameter list really changes; clearing an
            # open dropdown on every window refresh can close it under the cursor.
            self.key_param.blockSignals(True)
            self.key_param.clear()
            for param in wanted:
                self.key_param.addItem(PARAM_NAMES.get(param, param), param)
            index = self.key_param.findData(previous_param)
            if index >= 0:
                self.key_param.setCurrentIndex(index)
            self.key_param.blockSignals(False)
        self.key_controls.setVisible(bool(effect and self.key_param.count()))
        self.track_button.setVisible(bool(effect and effect.kind in ("mask", "transform", "corner_pin")))
        self.pick_button.setVisible(bool(effect and effect.kind == "white_balance"))
        self.isolate_button.setVisible(bool(effect and effect.kind == "subject"))
        pinned = bool(effect and effect.kind == "subject")
        for button, tip in self.move_buttons:  # The person mask is applied before every other effect, always.
            button.setEnabled(bool(effect) and not pinned)
            button.setToolTip("Subject Isolation always comes first in the stack; it cannot be moved." if pinned else tip)
        if effect and effect.kind == "corner_pin":
            self.track_button.setText("Track Surface Forward from Playhead (shot below)")
            self.track_button.setToolTip("Follow the flat surface (a screen, a wall, a sign) in the video on the track below "
                                         "this clip, from the playhead to the end: the four corners get keyframes so this "
                                         "picture stays pinned to it. Place the corners on the surface first.")
        else:
            self.track_button.setText("Track Motion Forward from Playhead")
            self.track_button.setToolTip("Follow the object inside the Rectangle / Ellipse Mask from the playhead to the clip "
                                         "end. On a Mask the mask follows it; on Transform the picture / title is attached to it.")
        self._sync_fields()
        self._show_keys()
        self.selectionChanged.emit()

    def current_effect_kind(self):
        effect = self._effect()
        return effect.kind if effect else None

    def focus_graphic_text(self):
        """Double-click on the monitor: edit the title's text right here."""
        if self.graphic_panel.isVisible():
            self.graphic_panel.focus_text()

    def _slider_range_for(self, effect, name):
        """Every numeric property gets a slider; huge spec ranges are shown at a useful span."""
        if name in SLIDER_RANGES:
            return SLIDER_RANGES[name]
        low, high = EFFECT_SPECS[effect.kind]["ranges"][name]
        if effect.kind == "transform" and name in ("x", "y") and self.project is not None:
            size = self.project.width if name == "x" else self.project.height
            return (-float(size), float(size))
        if name in ("in_ms", "out_ms"):
            return (0, 5000)
        if high - low > 2000:
            return (low, min(high, low + 2000))
        return (low, high)

    def _build_fields(self, effect):
        """Build one effect's property rows again (the list of sections is built by _build_sections)."""
        section = self._sections.get(effect.id) if effect else None
        if section is None:
            return
        self._fill_section(section, effect)
        self._alias_current()
        self._guard_wheel()
        self._sync_fields()

    def _fill_section(self, section, effect):
        """The property rows of one effect: its control, ○ animation, ◀ ◆ ▶ keys, a slider and the keyframe lane."""
        building, self._building = self._building, True
        for store in (section.fields, section.sliders, section.diamonds, section.animation_buttons,
                      section.slider_ranges, section.lanes, section.key_steps):
            store.clear()
        form = section.new_body(self._retire)
        effect_id = effect.id
        spec = EFFECT_SPECS[effect.kind]
        for name, default in spec["defaults"].items():
            if name == "end_ms":
                continue
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(2)
            value = effect.params.get(name, default)
            choices = spec.get("choices", {}).get(name)
            if isinstance(default, bool):
                control = QCheckBox()
                control.setChecked(value)
                control.toggled.connect(lambda value, name=name, effect_id=effect_id:
                                        self._queue_value(name, value, effect_id))
            elif choices:
                control = QComboBox()
                control.addItems(list(choices))
                control.setCurrentText(value)
                control.currentTextChanged.connect(lambda value, name=name, effect_id=effect_id:
                                                   self._queue_value(name, value, effect_id))
            elif isinstance(default, str):
                control = QLineEdit(value)
                control.setReadOnly(True)
                control.setPlaceholderText("No LUT file chosen")
                control.setToolTip(value or "Choose a .cube 3D LUT file")
                browse = QPushButton("Browse...")
                browse.setToolTip("Choose a .cube 3D LUT. The file is read, never modified.")
                browse.clicked.connect(lambda _checked=False, name=name, effect_id=effect_id:
                                       self._browse_lut(name, effect_id))
                row_layout.addWidget(browse)
            else:
                control = QDoubleSpinBox()
                minimum, maximum = spec["ranges"][name]
                control.setRange(minimum, maximum)
                control.setDecimals(3 if not isinstance(default, int) else 0)
                control.setSingleStep(0.1 if maximum <= 10 else 1)
                control.setKeyboardTracking(False)
                control.setSuffix("" if effect.kind == "mask" and name in ("x", "y") else UNITS.get(name, ""))
                control.setValue(value)
                control.valueChanged.connect(lambda value, name=name, effect_id=effect_id:
                                             self._queue_value(name, value, effect_id))
                control.editingFinished.connect(self.flush_pending_edits)
            control.setAccessibleName(PARAM_NAMES.get(name, name))
            section.fields[name] = control
            row_layout.addWidget(control, 1)
            animatable = name in spec.get("animatable", ())
            if animatable:
                label = PARAM_NAMES[name]
                animation = QToolButton()
                animation.setCheckable(True)
                animation.setText("○")
                animation.setAccessibleName(f"Toggle {label} animation")
                animation.setToolTip("Enable animation at the playhead, or turn it off and keep the evaluated value.")
                animation.clicked.connect(lambda _checked=False, name=name, effect_id=effect_id:
                                          self._toggle_animation_for(effect_id, name))
                section.animation_buttons[name] = animation
                row_layout.addWidget(animation)
                previous = QToolButton()
                previous.setText("◀")
                previous.setAccessibleName(f"Previous {label} keyframe")
                previous.setToolTip("Go to this property's previous keyframe.")
                previous.clicked.connect(lambda _checked=False, name=name, effect_id=effect_id:
                                         self.step_key(effect_id, name, -1))
                diamond = QToolButton()
                diamond.setText("◇")
                diamond.setAccessibleName(f"Add or remove {label} keyframe at playhead")
                diamond.setToolTip("Add a keyframe for this property at the playhead.")
                diamond.clicked.connect(lambda _checked=False, name=name, effect_id=effect_id:
                                        self.toggle_playhead_keyframe(effect_id, name))
                following = QToolButton()
                following.setText("▶")
                following.setAccessibleName(f"Next {label} keyframe")
                following.setToolTip("Go to this property's next keyframe.")
                following.clicked.connect(lambda _checked=False, name=name, effect_id=effect_id:
                                          self.step_key(effect_id, name, 1))
                previous.hide()
                following.hide()
                section.diamonds[name] = diamond
                section.key_steps[name] = (previous, following)
                for button in (previous, diamond, following):
                    row_layout.addWidget(button)
            container = QWidget()
            container_layout = QVBoxLayout(container)
            container_layout.setContentsMargins(0, 0, 0, 0)
            container_layout.setSpacing(2)
            container_layout.addWidget(row)
            if isinstance(control, QDoubleSpinBox) and name in spec["ranges"]:
                section.slider_ranges[name] = self._slider_range_for(effect, name)
                slider = QSlider(Qt.Orientation.Horizontal)
                slider.setRange(0, 1000)
                slider.setAccessibleName(f"{PARAM_NAMES.get(name, name)} slider")
                slider.sliderPressed.connect(lambda effect_id=effect_id: self._slider_pressed(effect_id))
                slider.sliderReleased.connect(self.flush_pending_edits)
                slider.valueChanged.connect(lambda value, name=name, effect_id=effect_id:
                                            self._slider_value(name, value, effect_id))
                section.sliders[name] = slider
                container_layout.addWidget(slider)
            if animatable:  # Row 22: the property's keys, under its row; shown once it has keys.
                lane = KeyframeLane(PARAM_NAMES[name])
                lane.keySelected.connect(lambda time_ms, name=name, effect_id=effect_id:
                                         self._lane_key_selected(effect_id, name, time_ms))
                lane.keyMoved.connect(lambda old, new, name=name, effect_id=effect_id:
                                      self._lane_key_moved(effect_id, name, old, new))
                lane.deleteRequested.connect(lambda name=name, effect_id=effect_id:
                                             self._lane_delete(effect_id, name))
                lane.seekRequested.connect(self._seek_local)
                lane.easingRequested.connect(lambda time_ms, easing, name=name, effect_id=effect_id:
                                             self.set_key_easing(effect_id, name, time_ms, easing))
                lane.hide()
                section.lanes[name] = lane
                container_layout.addWidget(lane)
            mask_xy = effect.kind == "mask" and name in ("x", "y")
            form.addRow(f"Mask {name.upper()} (canvas fraction)" if mask_xy else PARAM_NAMES.get(name, name), container)
        self._fill_package_rows(section, form, effect)
        self._building = building

    def _fill_package_rows(self, section, form, effect):
        """An effect package's named controls (on its first layer) and which values follow a link or an expression
        (effect_packages.py). Changing a control builds the package's effects again, one undo step."""
        rig = effect.rig or {}
        section.package_controls = {}
        package = rig.get("package") or {}
        definition = package.get("definition")
        if definition:
            form.addRow(hint(f"From the package {package.get('id', '')}: {definition.get('name', '')}"))
            for control in definition.get("controls", []):
                box = QDoubleSpinBox()
                box.setRange(control["min"], control["max"])
                box.setDecimals(2)
                box.setKeyboardTracking(False)
                box.setValue(rig.get("controls", {}).get(control["name"], control["default"]))
                box.setAccessibleName(f"Package control {control['name']}")
                box.setToolTip("A named control of the package: it changes several values of its effects at once.")
                box.valueChanged.connect(lambda value, name=control["name"], group=package["group"]:
                                         self.set_package_control(group, name, value))
                section.package_controls[control["name"]] = box
                form.addRow(control["name"], box)
        for parameter, record in (rig.get("expressions") or {}).items():
            link = record.get("link")
            source = "" if not link else (" - follows a clip's sound" if link["source"] == "audio"
                                          else " - follows another value")
            form.addRow(hint(f"{PARAM_NAMES.get(parameter, parameter)} = {record['expression']}{source} (baked into "
                             "keyframes; Picture and Motion > Presets > Re-bake Links and Expressions)"))

    def set_package_control(self, group_id, name, value):
        if self._building or not self.clip_id:
            return
        clip_id = self.clip_id
        self._validated_request(lambda editor: editor.set_package_controls(clip_id, group_id, {name: value}))

    # ----- Keyframe lanes and ◀ ◆ ▶ (UI_GAP row 22): each acts on its own property, through the same commands
    def _toggle_animation_for(self, effect_id, name):
        if self._focus_property(effect_id, name):
            self.toggle_animation(name)

    def step_key(self, effect_id, name, direction):
        """◀ / ▶ on a row: the property's previous / next key (selected, the playhead moves to it)."""
        if self._focus_property(effect_id, name):
            self.navigate_key(direction)

    def toggle_playhead_keyframe(self, effect_id, name):
        """◆ on a row: remove the property's key at the playhead, or add one there (one undo either way)."""
        if not self._focus_property(effect_id, name):
            return
        effect, clock = self._effect(), self._animation_time()
        if self._inside_clip() and any(key.time_ms == clock for key in effect.keyframes.get(name, [])):
            self.cancel_pending_edits()
            clip_id = self.clip_id
            self._selected_key_time = None
            self._validated_request(lambda editor: editor.remove_keyframe(clip_id, effect_id, name, clock))
        else:
            self.add_playhead_keyframe(name)

    def _lane_key_selected(self, effect_id, name, time_ms):
        if self._focus_property(effect_id, name):
            self._select_key(time_ms, seek=True)

    def _lane_key_moved(self, effect_id, name, old_time, new_time):
        if self._focus_property(effect_id, name):
            self.move_selected_key(old_time, new_time)

    def _lane_delete(self, effect_id, name):
        """Delete on a lane (or its menu's Delete Key): the selected key of that property, one undo."""
        if not self._focus_property(effect_id, name) or self._selected_key_time is None:
            return
        time_ms = self._selected_key_time
        if any(key.time_ms == time_ms for key in self._effect().keyframes.get(name, [])):
            self.cancel_pending_edits()
            clip_id = self.clip_id
            self._selected_key_time = None
            self._validated_request(lambda editor: editor.remove_keyframe(clip_id, effect_id, name, time_ms))

    def set_key_easing(self, effect_id, name, time_ms, easing):
        """A lane's right-click easing (LANE_EASINGS): one Editor.set_keyframe. Ease In shapes the stretch into
        the key, which belongs to the key before it; the others shape the stretch after the key."""
        if easing not in EASING_MODES or not self._focus_property(effect_id, name):
            return False
        keys = self._effect().keyframes.get(name, [])
        index = next((i for i, key in enumerate(keys) if key.time_ms == time_ms), None)
        if index is None:
            return False
        if easing == "ease_in":
            if index == 0:
                self.feedback_label.setText("The first key has no stretch before it to ease in.")
                return False
            target = keys[index - 1]
        else:
            if index == len(keys) - 1:
                self.feedback_label.setText("Easing shapes the stretch to the next key; the last key has none.")
                return False
            target = keys[index]
        interpolation, curve = EASING_MODES[easing]
        self.cancel_pending_edits()
        clip_id, key_time, value = self.clip_id, target.time_ms, target.value
        self._selected_key_time = time_ms
        return self._validated_request(lambda editor: editor.set_keyframe(
            clip_id, effect_id, name, key_time, value, interpolation, curve=deepcopy(curve)))

    def _guard_wheel(self):
        for widget in [*self.findChildren(QComboBox), *self.findChildren(QAbstractSpinBox)]:
            if not widget.property("wheelGuarded"):
                widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                widget.installEventFilter(self._wheel_guard)
                widget.setProperty("wheelGuarded", True)

    def _browse_lut(self, name, effect_id=None):
        from PySide6.QtWidgets import QFileDialog
        if effect_id is not None and not self._focus_property(effect_id):
            return
        path, _filter = QFileDialog.getOpenFileName(self, "Choose a 3D LUT", "", "3D LUT (*.cube)",
                                                    options=QFileDialog.Option.DontUseNativeDialog)
        if path:
            self.fields[name].setText(path)
            self._queue_value(name, path)
            self.flush_pending_edits()

    def _control_value(self, name):
        control = self.fields[name]
        if isinstance(control, QCheckBox):
            return control.isChecked()
        if isinstance(control, QComboBox):
            return control.currentText()
        if isinstance(control, QLineEdit):
            return control.text()
        value = control.value()
        if isinstance(EFFECT_SPECS[self._effect().kind]["defaults"][name], int):
            value = round(value)
        return value

    def _set_control(self, control, value):
        control.blockSignals(True)
        if isinstance(control, QCheckBox):
            control.setChecked(value)
        elif isinstance(control, QComboBox):
            control.setCurrentText(value)
        elif isinstance(control, QLineEdit):
            control.setText(value)
            control.setToolTip(value or "Choose a .cube 3D LUT file")
        else:
            control.setValue(value)
        control.blockSignals(False)

    def _sync_fields(self, animated_only=False):
        """Every section's controls show the project's values at the playhead (not one being typed or dragged,
        nor one waiting to be committed). ``animated_only``: only animated properties (a playhead move)."""
        clip = self._clip()
        if not clip:
            return
        building, self._building = self._building, True
        clock = self._animation_time()
        for effect in clip.effects:
            section = self._sections.get(effect.id)
            if section is None:
                continue
            if section.enabled_box.isChecked() != effect.enabled:
                section.enabled_box.blockSignals(True)
                section.enabled_box.setChecked(effect.enabled)
                section.enabled_box.blockSignals(False)
            gesture = self._slider_gesture and effect.id == self.effect_id
            for name, control in section.fields.items():
                if animated_only and not effect.keyframes.get(name):
                    continue
                pending = (self.clip_id, effect.id, name) in self._pending
                typed = isinstance(control, QDoubleSpinBox) and control.hasFocus() and control.lineEdit().isModified()
                if not pending and not typed and not gesture:
                    self._set_control(control, effect_value(effect, name, clock))
                if name in section.sliders and not gesture:
                    low, high = section.slider_ranges[name]
                    value = control.value()
                    section.sliders[name].blockSignals(True)
                    section.sliders[name].setValue(round(max(0, min(1, (value - low) / (high - low))) * 1000))
                    section.sliders[name].blockSignals(False)
        self._building = building
        self._update_clock_labels()

    def _queue_value(self, name, value, effect_id=None):
        if self._building:
            return
        if effect_id is not None and not self._focus_property(effect_id):
            return  # A control of another section: that effect becomes the current one first.
        if not self._effect() or name not in self.fields:
            return
        effect = self._effect()
        if effect.keyframes.get(name) and not self._inside_clip():
            self.feedback_label.setText("Place the playhead inside the selected clip to edit this animated property.")
            return
        if isinstance(EFFECT_SPECS[effect.kind]["defaults"][name], int):
            value = round(value)
        key = (self.clip_id, self.effect_id, name)
        animation_time = self._animation_time() if effect.keyframes.get(name) else None
        self._pending[key] = (value, animation_time)
        if name in self.diamonds:
            self.key_param.setCurrentIndex(self.key_param.findData(name))
        if name in self.sliders and not self._slider_gesture:
            low, high = self._slider_ranges[name]
            self.sliders[name].blockSignals(True)
            self.sliders[name].setValue(round(max(0, min(1, (value - low) / (high - low))) * 1000))
            self.sliders[name].blockSignals(False)
        if self._slider_gesture:
            self._preview_timer.start()
        else:
            self._commit_timer.start()

    def _slider_pressed(self, effect_id=None):
        if effect_id is not None and not self._focus_property(effect_id):
            return
        self.flush_pending_edits()
        self._slider_gesture = True

    def _slider_value(self, name, value, effect_id=None):
        if self._building:
            return
        if effect_id is not None and not self._focus_property(effect_id):
            return
        if name not in self.fields:
            return
        low, high = self._slider_ranges[name]
        numeric = low + value * (high - low) / 1000
        self._set_control(self.fields[name], numeric)
        self._queue_value(name, numeric)

    def _pending_operations(self):
        grouped = {}
        for (clip_id, effect_id, name), (value, time_ms) in self._pending.items():
            values, times = grouped.setdefault((clip_id, effect_id), ({}, {}))
            values[name] = value
            if time_ms is not None:
                times[name] = time_ms
        interpolation = self.interpolation.currentData()
        operations = []
        for (clip_id, effect_id), (values, times) in grouped.items():
            def operation(editor, clip_id=clip_id, effect_id=effect_id, values=deepcopy(values), times=dict(times)):
                editor.set_effect_values(clip_id, effect_id, values, keyframe_times=times, interpolation=interpolation)
            operations.append(operation)
        return operations

    def _preview_pending(self):
        for operation in self._pending_operations():
            self._validated_request(operation, preview=True)

    def flush_pending_edits(self):
        self._commit_timer.stop()
        self._preview_timer.stop()
        operations = self._pending_operations()
        self._pending.clear()
        self._slider_gesture = False
        for operation in operations:
            self._validated_request(operation)

    def cancel_pending_edits(self):
        self._commit_timer.stop()
        self._preview_timer.stop()
        self._pending.clear()
        self._slider_gesture = False

    def apply_parameters(self):
        if not self._effect():
            return
        self._commit_timer.stop()
        self._preview_timer.stop()
        self._pending.clear()
        self._slider_gesture = False
        values = {name: self._control_value(name) for name in self.fields}
        times = {name: self._animation_time() for name in values
                 if self._effect().keyframes.get(name) and self._inside_clip()}
        clip_id, effect_id = self.clip_id, self.effect_id
        interpolation = self.interpolation.currentData()
        self._validated_request(lambda editor: editor.set_effect_values(
            clip_id, effect_id, values, keyframe_times=times, interpolation=interpolation))

    def add_playhead_keyframe(self, name):
        if not self._inside_clip() or not self._effect():
            self.feedback_label.setText("Place the playhead inside the selected clip before adding a keyframe.")
            return
        self._commit_timer.stop()
        self._preview_timer.stop()
        self._pending.clear()
        self._slider_gesture = False
        self.key_param.setCurrentIndex(self.key_param.findData(name))
        clip_id, effect_id = self.clip_id, self.effect_id
        time_ms, value = self._animation_time(), self._control_value(name)
        interpolation = self.interpolation.currentData()
        self._selected_key_time = time_ms
        self._validated_request(lambda editor: editor.set_keyframe(clip_id, effect_id, name, time_ms, value, interpolation))

    def toggle_animation(self, name):
        effect = self._effect()
        if not effect:
            return
        if effect.keyframes.get(name):
            self.cancel_pending_edits()
            clip_id, effect_id, time_ms = self.clip_id, self.effect_id, self._animation_time()
            self._selected_key_time = None
            self._validated_request(lambda editor: editor.clear_property_animation(clip_id, effect_id, name, time_ms))
        else:
            self.add_playhead_keyframe(name)

    def generate_motion(self):
        """Keyframe generators (wiggle / bounce / repeat) for the keyframe parameter shown."""
        from motion_expressions import bounce_keys, repeat_keys, wiggle_keys
        effect, clip = self._effect(), self._clip()
        param = self.key_param.currentData()
        if not effect or not clip or not param:
            self.feedback_label.setText("Select an effect and an animatable property first.")
            return
        self.flush_pending_edits()
        spec = EFFECT_SPECS[effect.kind]
        low, high = spec["ranges"][param]
        span = high - low
        px_like = param in ("x", "y", "distance", "expand") and effect.kind != "mask"
        dialog = QDialog(self)
        dialog.setWindowTitle(f"Generate Motion: {PARAM_NAMES.get(param, param)}")
        form = QFormLayout(dialog)
        kind = QComboBox()
        kind.addItem("Wiggle (random, smooth)", "wiggle")
        kind.addItem("Bounce (drop and rebound)", "bounce")
        kind.addItem("Repeat the existing keyframes", "repeat")
        form.addRow("Motion", kind)
        span_combo = QComboBox()
        span_combo.addItem("Whole clip", "clip")
        span_combo.addItem("From the playhead to the clip end", "playhead")
        form.addRow("Span", span_combo)
        amplitude = QDoubleSpinBox()
        amplitude.setRange(0, max(1.0, span))
        amplitude.setDecimals(3 if span <= 10 else 1)
        amplitude.setValue(30.0 if px_like else (10.0 if param == "rotation" else min(span, 0.2)))
        frequency = QDoubleSpinBox()
        frequency.setRange(0.1, 60)
        frequency.setValue(2.0)
        frequency.setSuffix(" per second")
        seed = QDoubleSpinBox()
        seed.setRange(0, 9999)
        seed.setDecimals(0)
        seed.setValue(1)
        form.addRow("Wiggle amount", amplitude)
        form.addRow("Wiggle speed", frequency)
        form.addRow("Wiggle seed", seed)
        drop = QDoubleSpinBox()
        drop.setRange(-span if low < 0 else -high, span)
        drop.setDecimals(3 if span <= 10 else 1)
        drop.setValue(-200.0 if param == "y" and px_like else (200.0 if px_like else min(span, 0.5)))
        bounces = QDoubleSpinBox()
        bounces.setRange(0, 12)
        bounces.setDecimals(0)
        bounces.setValue(4)
        damping = QDoubleSpinBox()
        damping.setRange(0.05, 0.95)
        damping.setSingleStep(0.05)
        damping.setValue(0.55)
        form.addRow("Bounce drop (offset to fall from)", drop)
        form.addRow("Bounces", bounces)
        form.addRow("Bounce damping", damping)
        times = QDoubleSpinBox()
        times.setRange(1, 200)
        times.setDecimals(0)
        times.setValue(3)
        pingpong = QCheckBox("Alternate direction (ping-pong)")
        form.addRow("Repeat times", times)
        form.addRow("", pingpong)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Generate")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        self._motion_dialog = {"dialog": dialog, "kind": kind, "span": span_combo, "amplitude": amplitude,
                               "frequency": frequency, "seed": seed, "drop": drop, "bounces": bounces,
                               "damping": damping, "times": times, "pingpong": pingpong}
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        fps = self.project.frame_rate if self.project else 30
        offset = clip.effect_offset_ms
        if span_combo.currentData() == "playhead" and self._inside_clip():
            start_clock = self.playhead_ms - clip.start_ms + offset
            duration = clip.end_ms - self.playhead_ms
        else:
            start_clock, duration = offset, clip.duration_ms
        if duration <= 0:
            self.feedback_label.setText("The span is empty; move the playhead inside the clip.")
            return
        base = float(effect_value(effect, param, start_clock))
        clip_id, effect_id = self.clip_id, self.effect_id
        try:
            choice = kind.currentData()
            if choice == "wiggle":
                keys = wiggle_keys(effect.kind, param, base, start_ms=start_clock, duration_ms=duration, fps=fps,
                                   amplitude=amplitude.value(), frequency=frequency.value(), seed=int(seed.value()))
            elif choice == "bounce":
                keys = bounce_keys(effect.kind, param, base, start_ms=start_clock, duration_ms=duration, fps=fps,
                                   drop=drop.value(), bounces=int(bounces.value()), damping=damping.value())
            else:
                existing = [(key.time_ms, key.value) for key in effect.keyframes.get(param, [])]
                keys = repeat_keys(existing, times=int(times.value()), pingpong=pingpong.isChecked())
        except ValueError as error:
            self.feedback_label.setText(str(error))
            return
        self._selected_key_time = None
        self._validated_request(lambda editor: editor.replace_keyframes(clip_id, effect_id, {param: keys}))

    def add_keyframe(self):
        effect, clip = self._effect(), self._clip()
        param = self.key_param.currentData()
        if effect and clip and param in self.fields:
            self._commit_timer.stop()
            self._preview_timer.stop()
            self._pending.clear()
            self._slider_gesture = False
            clip_id, effect_id = self.clip_id, self.effect_id
            time_ms = round(self.key_time.value() * 1000) + clip.effect_offset_ms
            value = self._control_value(param)
            interpolation = self.interpolation.currentData()
            self._selected_key_time = time_ms
            self._validated_request(lambda editor: editor.set_keyframe(clip_id, effect_id, param, time_ms, value, interpolation))

    def _show_keys(self, _index=None):
        self.key_table.blockSignals(True)
        self.key_table.setRowCount(0)
        effect, clip = self._effect(), self._clip()
        if effect and clip:
            keys = effect.keyframes.get(self.key_param.currentData(), [])
            self.key_table.setRowCount(len(keys))
            for row, key in enumerate(keys):
                values = ((key.time_ms - clip.effect_offset_ms) / 1000, key.value, key.interpolation)
                for column, value in enumerate(values):
                    item = QTableWidgetItem(f"{value:g}" if isinstance(value, (int, float)) else value)
                    item.setData(Qt.ItemDataRole.UserRole, key.time_ms)
                    self.key_table.setItem(row, column, item)
                if key.time_ms == self._selected_key_time:
                    self.key_table.selectRow(row)
        self.key_table.blockSignals(False)
        self._update_strip()

    def _speed_toggled(self, on):
        self.value_graph.show_speed = on
        self._update_strip()

    def _update_strip(self):
        clip, effect = self._clip(), self._effect()
        keys = effect.keyframes.get(self.key_param.currentData(), []) if effect else []
        self.curve_button.setEnabled(any(key.time_ms == self._selected_key_time for key in keys))
        if clip:
            local = self.playhead_ms - clip.start_ms
            self.key_strip.set_keys(keys, clip.duration_ms, clip.effect_offset_ms, local,
                                    self._selected_key_time, self.project.fps)
            self.value_graph.set_curve(effect, self.key_param.currentData(), clip.duration_ms, clip.effect_offset_ms)
            visible = [key for key in keys if 0 <= key.time_ms - clip.effect_offset_ms <= clip.duration_ms]
            clock = self._animation_time()
            self.previous_key_button.setEnabled(any(key.time_ms < clock for key in visible))
            self.next_key_button.setEnabled(any(key.time_ms > clock for key in visible))
        else:
            self.value_graph.set_curve(None, None, 1, 0)
            self.key_strip.set_keys([], 1, 0, 0, None)

    def _select_key(self, time_ms, *, seek=False):
        clip, effect = self._clip(), self._effect()
        if not clip or not effect:
            return
        param = self.key_param.currentData()
        key = next((key for key in effect.keyframes.get(param, []) if key.time_ms == time_ms), None)
        if key is None:
            return
        self.cancel_pending_edits()
        self._selected_key_time = time_ms
        self.key_time.setValue((time_ms - clip.effect_offset_ms) / 1000)
        self._set_control(self.fields[param], key.value)
        self.interpolation.blockSignals(True)
        self.interpolation.setCurrentIndex(self.interpolation.findData(key.interpolation))
        self.interpolation.blockSignals(False)
        self._show_keys()
        if seek and 0 <= time_ms - clip.effect_offset_ms <= clip.duration_ms:
            self.seekRequested.emit(clip.start_ms + time_ms - clip.effect_offset_ms)

    def _key_selected(self):
        row = self.key_table.currentRow()
        if row >= 0 and self.key_table.item(row, 0):
            self._select_key(self.key_table.item(row, 0).data(Qt.ItemDataRole.UserRole))

    def _seek_local(self, local_ms):
        clip = self._clip()
        if clip:
            self.seekRequested.emit(clip.start_ms + local_ms)

    def navigate_key(self, direction):
        clip, effect = self._clip(), self._effect()
        if not clip or not effect:
            return
        keys = [key for key in effect.keyframes.get(self.key_param.currentData(), [])
                if 0 <= key.time_ms - clip.effect_offset_ms <= clip.duration_ms]
        clock = self._animation_time()
        candidates = [key for key in keys if key.time_ms < clock] if direction < 0 else [key for key in keys if key.time_ms > clock]
        if candidates:
            key = max(candidates, key=lambda key: key.time_ms) if direction < 0 else min(candidates, key=lambda key: key.time_ms)
            self._select_key(key.time_ms, seek=True)

    def move_selected_key(self, old_time, new_time):
        if self._effect():
            self.cancel_pending_edits()
            clip_id, effect_id, param = self.clip_id, self.effect_id, self.key_param.currentData()
            self._selected_key_time = new_time
            self._validated_request(lambda editor: editor.move_keyframe(clip_id, effect_id, param, old_time, new_time))

    def _interpolation_changed(self, _index):
        if self._building or self._selected_key_time is None or not self._effect():
            return
        param = self.key_param.currentData()
        key = next((key for key in self._effect().keyframes.get(param, []) if key.time_ms == self._selected_key_time), None)
        if key:
            clip_id, effect_id, time_ms = self.clip_id, self.effect_id, key.time_ms
            value, interpolation = key.value, self.interpolation.currentData()
            self._validated_request(lambda editor: editor.set_keyframe(clip_id, effect_id, param, time_ms, value, interpolation))

    def edit_curve(self):
        effect = self._effect()
        parameter = self.key_param.currentData()
        key = next((k for k in effect.keyframes.get(parameter, []) if k.time_ms == self._selected_key_time), None) if effect else None
        if key is None:
            return
        dialog = CurveDialog(key.curve, getattr(self, "easing_store", None), self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            clip_id, effect_id, time_ms, value, curve = self.clip_id, effect.id, key.time_ms, key.value, dialog.values()
            self._validated_request(lambda editor: editor.set_keyframe(
                clip_id, effect_id, parameter, time_ms, value, "cubic", curve=curve))

    def remove_keyframe(self):
        if not self._effect():
            return
        time_ms = self._selected_key_time
        row = self.key_table.currentRow()
        if row >= 0 and self.key_table.item(row, 0):
            time_ms = self.key_table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        if time_ms is not None:
            self.cancel_pending_edits()
            clip_id, effect_id, param = self.clip_id, self.effect_id, self.key_param.currentData()
            self._selected_key_time = None
            self._validated_request(lambda editor: editor.remove_keyframe(clip_id, effect_id, param, time_ms))


class GraphicDialog(QDialog):
    def __init__(self, graphic: Graphic, *, name="Title", duration_ms=5000,
                 start_ms=0, tracks=(), parent=None):
        super().__init__(parent)
        from copy import deepcopy as _deepcopy
        self._base = _deepcopy(graphic)  # Fields the form does not show (noise, highlight, word timings) survive.
        self.setWindowTitle("Editable Text / Shape")
        self.resize(620, 700)
        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QFormLayout(content)
        scroll.setWidget(content)
        outer.addWidget(scroll)
        self.name = QLineEdit(name)
        self.kind = QComboBox()
        self.kind.addItems(["text", "rectangle", "ellipse", "path", "noise", "particles"])
        self.kind.setCurrentText(graphic.kind)
        self.text = QTextEdit()
        self.text.setAcceptRichText(False)
        self.text.setPlainText(graphic.text)
        self.text.setMaximumHeight(90)
        self.font_combo = QFontComboBox()
        self.font_combo.setCurrentFont(QFont(graphic.font_family))
        self.bold = QCheckBox("Bold")
        self.bold.setChecked(graphic.bold)
        self.italic = QCheckBox("Italic")
        self.italic.setChecked(graphic.italic)
        self.underline = QCheckBox("Underline")
        self.underline.setChecked(graphic.underline)
        self.alignment = QComboBox()
        self.alignment.addItems(["left", "center", "right"])
        self.alignment.setCurrentText(graphic.alignment)
        self.color = QLineEdit(graphic.color)
        self.background = QLineEdit(graphic.background)
        self.background.setPlaceholderText("Empty = transparent; or #RRGGBB")
        self.numbers = {}
        layout.addRow("Name", self.name)
        layout.addRow("Kind", self.kind)
        layout.addRow("Text", self.text)
        layout.addRow("Font", self.font_combo)
        for field, label in (("font_size", "Font size (pixels)"), ("x", "X (pixels)"),
                             ("y", "Y (pixels)"), ("width", "Width (pixels)"), ("height", "Height (pixels)")):
            spin = QDoubleSpinBox()
            spin.setRange(1 if field in ("font_size", "width", "height") else -7680,
                          1000 if field == "font_size" else 15360)
            spin.setValue(getattr(graphic, field))
            self.numbers[field] = spin
            layout.addRow(label, spin)
        layout.addRow(self.bold)
        layout.addRow(self.italic)
        layout.addRow(self.underline)
        for field, label, maximum in (("letter_spacing", "Text tracking (pixels)", 1000), ("stroke_width", "Outline / stroke (pixels)", 200)):
            spin = QDoubleSpinBox()
            spin.setRange(-100 if field == "letter_spacing" else 0, maximum)
            spin.setValue(getattr(graphic, field))
            self.numbers[field] = spin
            layout.addRow(label, spin)
        self.stroke_color = QLineEdit(graphic.stroke_color)
        layout.addRow("Outline / stroke color", self.stroke_color)
        self.fill_enabled = QCheckBox("Fill vector shapes")
        self.fill_enabled.setChecked(graphic.fill_enabled)
        layout.addRow(self.fill_enabled)
        layout.addRow("Alignment", self.alignment)
        layout.addRow("Fill / text color", self.color)
        self.gradient_color = QLineEdit(graphic.gradient_color)
        self.gradient_color.setPlaceholderText("Empty = solid; or #RRGGBB to blend the fill into this colour")
        layout.addRow("Gradient to color", self.gradient_color)
        gradient_angle = QDoubleSpinBox()
        gradient_angle.setRange(-360, 360)
        gradient_angle.setSuffix(" °")
        gradient_angle.setValue(graphic.gradient_angle)
        gradient_angle.setToolTip("0 = left to right, 90 = top to bottom")
        self.numbers["gradient_angle"] = gradient_angle
        layout.addRow("Gradient angle", gradient_angle)
        reveal = QDoubleSpinBox()
        reveal.setRange(0, 200)
        reveal.setSuffix(" chars/s")
        reveal.setValue(graphic.reveal_cps)
        reveal.setToolTip("Typewriter: characters appear one by one at this speed (0 = all at once).")
        self.numbers["reveal_cps"] = reveal
        layout.addRow("Typewriter reveal", reveal)
        layout.addRow("Text background", self.background)
        self.path_panel = QWidget()
        path_layout = QVBoxLayout(self.path_panel)
        path_layout.setContentsMargins(0, 0, 0, 0)
        path_layout.addWidget(QLabel("Bezier nodes and handles, relative to the shape box (0–1 spans the box)."))
        self.path_table = QTableWidget(0, 6)
        self.path_table.setHorizontalHeaderLabels(["X", "Y", "In X", "In Y", "Out X", "Out Y"])
        self.path_table.setMinimumHeight(160)
        self.path_table.setAccessibleName("Editable vector path nodes and control handles")
        path_layout.addWidget(self.path_table)
        self.path_closed = QCheckBox("Close path")
        self.path_closed.setChecked(graphic.path_closed)
        path_layout.addWidget(self.path_closed)
        node_buttons = QHBoxLayout()
        add_node, remove_node = QPushButton("Add Node"), QPushButton("Delete Selected Node")
        add_node.clicked.connect(lambda: self.append_node([.5, .5, .5, .5, .5, .5]))
        remove_node.clicked.connect(lambda: self.path_table.removeRow(self.path_table.currentRow()) if self.path_table.currentRow() >= 0 else None)
        node_buttons.addWidget(add_node)
        node_buttons.addWidget(remove_node)
        path_layout.addLayout(node_buttons)
        layout.addRow(self.path_panel)
        for node in graphic.path_points:
            self.append_node(node)
        self.kind.currentTextChanged.connect(self._path_kind)
        self._path_kind(self.kind.currentText())
        self.track = QComboBox()
        for track in tracks:
            if track.kind == "Video":
                self.track.addItem(track.name, track.id)
        self.track.setCurrentIndex(self.track.count() - 1)
        self.start = QDoubleSpinBox()
        self.start.setRange(0, 604800)
        self.start.setDecimals(3)
        self.start.setValue(start_ms / 1000)
        self.duration = QDoubleSpinBox()
        self.duration.setRange(0.034, 604800)
        self.duration.setDecimals(3)
        self.duration.setValue(duration_ms / 1000)
        if tracks:
            layout.addRow("Video track", self.track)
            layout.addRow("Start (seconds)", self.start)
            layout.addRow("Duration (seconds)", self.duration)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

    def append_node(self, values):
        if self.path_table.rowCount() >= 256:
            return
        row = self.path_table.rowCount()
        self.path_table.insertRow(row)
        for column, value in enumerate(values):
            self.path_table.setItem(row, column, QTableWidgetItem(f"{value:.6g}"))

    def _path_kind(self, kind):
        self.path_panel.setVisible(kind == "path")
        if kind == "path" and not self.path_table.rowCount():
            for x, y in ((0, 0), (1, 0), (1, 1), (0, 1)):
                self.append_node([x, y, x, y, x, y])

    def graphic(self) -> Graphic:
        from dataclasses import replace
        return replace(
            self._base,
            kind=self.kind.currentText(), text=self.text.toPlainText(),
            color=self.color.text(), background=self.background.text(),
            font_family=self.font_combo.currentFont().family(), bold=self.bold.isChecked(),
            italic=self.italic.isChecked(), underline=self.underline.isChecked(),
            stroke_color=self.stroke_color.text(), fill_enabled=self.fill_enabled.isChecked(),
            gradient_color=self.gradient_color.text().strip(),
            path_closed=self.path_closed.isChecked(),
            path_points=[[float(self.path_table.item(row, column).text()) for column in range(6)]
                         for row in range(self.path_table.rowCount())],
            alignment=self.alignment.currentText(),
            **{name: spin.value() for name, spin in self.numbers.items()},
        )
