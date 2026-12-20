"""Numbers you drag to change, with a reset arrow (UI_GAP_LIST row 6, docs/STEP16_DAILY_TOOLS.md).

HotNumber shows a number as blue text. Drag it left or right to change it (hold Shift for ten times faster, Ctrl
for ten times finer), click it to type a number, or use Up / Down while it has the focus. The arrow at the end
puts the default back. While a change is under way valueChanged(float) follows it; committed(float) comes ONCE
when the change is finished (the mouse is let go, Enter, leaving the typing box, the reset arrow, a released
Up / Down key), so the window runs one command, and so one undo, for each change.

AngleDial is the same for a rotation in degrees: a small dial to turn plus the number beside it.

Neither widget changes the project: they only say what the owner chose.
"""

from __future__ import annotations

import math
import re

from PySide6.QtCore import QPoint, QPointF, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QSizePolicy, QToolButton, QToolTip, QWidget

from ui_theme import COLORS

RESET_ARROW = "\u21ba"
MIXED_TEXT = "-"
DRAG_THRESHOLD = 3       # pixels the mouse must travel before a press becomes a drag (a smaller move is a click)
SHIFT_FACTOR = 10.0      # Shift: ten steps per pixel or key press
CTRL_FACTOR = 0.1        # Ctrl: a tenth of a step
DIAL_SNAP = 15.0         # Shift while turning the dial: whole steps of 15 degrees
_NUMBER = re.compile(r"[+-]?(?:\d{1,15}(?:\.\d*)?|\.\d+)")
_TYPE_A_NUMBER = "Type a number, such as 12.5."


def _factor(modifiers) -> float:
    factor = 1.0
    if modifiers & Qt.KeyboardModifier.ShiftModifier:
        factor *= SHIFT_FACTOR
    if modifiers & Qt.KeyboardModifier.ControlModifier:
        factor *= CTRL_FACTOR
    return factor


class _Editor(QLineEdit):
    """The typing box that covers the number after a click: Enter applies, Escape cancels, leaving it applies."""

    def __init__(self, owner: "HotNumber"):
        super().__init__(owner)
        self._owner = owner

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._owner._finish_typing(commit=True, from_key=True)
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape:
            self._owner._finish_typing(commit=False, from_key=True)
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):  # not passed on: the number must not step under the box
            event.accept()
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().focusOutEvent(event)
        if event.reason() != Qt.FocusReason.PopupFocusReason:  # the box's own right-click menu keeps it open
            self._owner._finish_typing(commit=True, from_key=False)


class HotNumber(QWidget):
    """A number shown as text that you drag, click to type, or step with Up / Down; the arrow resets it.

    set_value / set_mixed / set_default / set_range never emit a signal: only the owner's changes do."""

    valueChanged = Signal(float)
    committed = Signal(float)
    refused = Signal(str)

    def __init__(self, parent=None, *, value=0.0, default=None, lo=-1_000_000.0, hi=1_000_000.0, decimals=0,
                 step=None, suffix=""):
        super().__init__(parent)
        if lo > hi:
            raise ValueError("The lowest value of a number cannot be above its highest value.")
        self._lo, self._hi = float(lo), float(hi)
        self._decimals = self._checked_decimals(decimals)
        self._step = None
        self._suffix = str(suffix)
        self._default = None
        self._mixed = False
        self._value = self._clean(value)
        self._press_x = None     # where the left button went down, while it is held
        self._last_x = 0.0
        self._dragging = False
        self._raw = self._value  # the unrounded value while dragging or stepping, so fine steps add up
        self._gesture = None     # (value, mixed) when the current drag or held key began
        self._typing = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.SizeHorCursor)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setToolTip("Drag left or right to change (Shift: faster, Ctrl: finer). Click to type a number. "
                        "Up / Down step it.")
        self.reset_button = QToolButton(self)
        self.reset_button.setText(RESET_ARROW)
        self.reset_button.setAutoRaise(True)
        self.reset_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.reset_button.setCursor(Qt.CursorShape.ArrowCursor)
        self.reset_button.setAccessibleName("Reset to default")
        self.reset_button.clicked.connect(self.reset)
        self.reset_button.hide()
        self.editor = _Editor(self)
        self.editor.hide()
        if step is not None:
            self.set_step(step)
        if default is not None:
            self.set_default(default)
        self._changed_look(resized=True)

    # ----- settings -----
    @staticmethod
    def _checked_decimals(decimals) -> int:
        if isinstance(decimals, bool) or not isinstance(decimals, int) or not 0 <= decimals <= 6:
            raise ValueError("A number shows 0 to 6 decimals.")
        return decimals

    def _clean(self, value) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError("A number must be a finite number.")
        value = min(self._hi, max(self._lo, float(value)))
        return round(value, self._decimals) + 0.0  # + 0.0 turns -0.0 into 0.0

    def set_range(self, lo, hi) -> None:
        """The lowest and highest value; the shown value is moved inside (no signal)."""
        if lo > hi:
            raise ValueError("The lowest value of a number cannot be above its highest value.")
        self._lo, self._hi = float(lo), float(hi)
        self._value = self._clean(self._value)
        if self._default is not None:
            self._default = self._clean(self._default)
        self._changed_look(resized=True)

    def range(self) -> tuple[float, float]:
        return self._lo, self._hi

    def set_decimals(self, decimals: int) -> None:
        self._decimals = self._checked_decimals(decimals)
        self._value = self._clean(self._value)
        self._changed_look(resized=True)

    def decimals(self) -> int:
        return self._decimals

    def set_suffix(self, text: str) -> None:
        """Text after the number, such as " %", " dB" or " px"."""
        self._suffix = str(text)
        self._changed_look(resized=True)

    def suffix(self) -> str:
        return self._suffix

    def set_step(self, step) -> None:
        """How much one pixel of dragging, or one Up / Down press, changes the number (before Shift / Ctrl)."""
        if isinstance(step, bool) or not isinstance(step, (int, float)) or not math.isfinite(step) or step <= 0:
            raise ValueError("The step of a number must be above 0.")
        self._step = float(step)

    def step(self) -> float:
        """The step: as set, or 1 (one whole unit per pixel, as in Premiere; Ctrl gives tenths)."""
        return self._step if self._step is not None else 1.0

    def set_default(self, value) -> None:
        """The value the reset arrow puts back; the arrow appears once a default is set."""
        self._default = self._clean(value)
        self.reset_button.show()
        self._changed_look(resized=True)

    def default(self):
        return self._default

    def set_value(self, value) -> None:
        """Show this value. It also ends the mixed state: for several clips call set_mixed(True) after it."""
        self._value = self._clean(value)
        self._raw = self._value
        self._mixed = False
        self._changed_look()

    def value(self) -> float:
        """The value shown; while mixed, the value set last (dragging or stepping starts from it)."""
        return self._value

    def set_mixed(self, mixed: bool = True) -> None:
        """Several clips with different values: shows "-" until the owner changes it."""
        self._mixed = bool(mixed)
        self._changed_look()

    def is_mixed(self) -> bool:
        return self._mixed

    def text(self) -> str:
        """The text shown: the number with its decimals and suffix, or "-" when mixed."""
        return MIXED_TEXT if self._mixed else self._format(self._value)

    def _format(self, value: float) -> str:
        return f"{value:.{self._decimals}f}{self._suffix}"

    # ----- changes -----
    def reset(self) -> None:
        """Put the default back (the arrow): one valueChanged and one committed, nothing when already there."""
        if self._default is None or (not self._mixed and self._value == self._default):
            return
        if self._typing:
            self._finish_typing(commit=False, from_key=False)
        self._press_x, self._dragging, self._gesture = None, False, None
        self._begin()
        self._raw = self._default
        self._set_live(self._default)
        self._finish()

    def _begin(self) -> None:
        self._gesture = (self._value, self._mixed)
        self._raw = self._value

    def _set_live(self, value) -> None:
        value = self._clean(value)
        if value == self._value and not self._mixed:
            return
        self._value = value
        self._mixed = False
        self._changed_look()
        self.valueChanged.emit(value)

    def _finish(self) -> None:
        """End of a gesture: committed once if the value is not what it was when the gesture began."""
        if self._gesture is None:
            return
        start_value, start_mixed = self._gesture
        self._gesture = None
        if self._value != start_value or (start_mixed and not self._mixed):
            self.committed.emit(self._value)

    def _changed_look(self, *, resized: bool = False) -> None:
        """Redraw after a change; resized: a setting changed how wide the text can be, so measure again."""
        enabled = self._default is not None and (self._mixed or self._value != self._default)
        self.reset_button.setEnabled(enabled)
        if self._default is not None:
            self.reset_button.setToolTip(f"Back to the default ({self._format(self._default)})")
        self.setAccessibleDescription(self.text())
        if resized:
            self.updateGeometry()
            self._place_children()
        self.update()

    # ----- the mouse: drag to change, click to type -----
    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() != Qt.MouseButton.LeftButton or self._typing:
            super().mousePressEvent(event)
            return
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self._press_x = self._last_x = event.position().x()
        self._dragging = False
        self._begin()
        event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._press_x is None or not event.buttons() & Qt.MouseButton.LeftButton:
            super().mouseMoveEvent(event)
            return
        x = event.position().x()
        if not self._dragging:
            if abs(x - self._press_x) < DRAG_THRESHOLD:
                return
            self._dragging = True
        self._raw = min(self._hi, max(self._lo, self._raw + (x - self._last_x) * self.step()
                                      * _factor(event.modifiers())))
        self._last_x = x
        self._set_live(self._raw)
        event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() != Qt.MouseButton.LeftButton or self._press_x is None:
            super().mouseReleaseEvent(event)
            return
        dragged = self._dragging
        self._press_x, self._dragging = None, False
        if dragged:
            self._finish()
        else:
            self._gesture = None
            self._start_typing()
        event.accept()

    # ----- keys: Up / Down step, Enter or F2 types -----
    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        key = event.key()
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Down) and self._press_x is None:
            if self._gesture is None:
                self._begin()
            direction = 1.0 if key == Qt.Key.Key_Up else -1.0
            self._raw = min(self._hi, max(self._lo, self._raw + direction * self.step()
                                          * _factor(event.modifiers())))
            self._set_live(self._raw)
            event.accept()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_F2):
            self._start_typing()
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event) -> None:  # noqa: N802 - Qt API
        # A held key repeats its press; only the real release ends the change, so holding Up is one undo.
        if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down) and not event.isAutoRepeat():
            if self._press_x is None:
                self._finish()
            event.accept()
            return
        super().keyReleaseEvent(event)

    def focusInEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().focusOutEvent(event)
        if self._press_x is None:
            self._finish()
        self.update()

    def changeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().changeEvent(event)
        self.update()

    # ----- typing -----
    def _start_typing(self) -> None:
        if self._typing or not self.isEnabled():
            return
        self._typing = True
        self.editor.setText("" if self._mixed else f"{self._value:.{self._decimals}f}")
        self.editor.setPlaceholderText(MIXED_TEXT if self._mixed else "")
        self.editor.setGeometry(self._text_rect())
        self.editor.show()
        self.editor.setFocus(Qt.FocusReason.OtherFocusReason)
        self.editor.selectAll()
        self.update()

    def parse(self, text: str) -> float:
        """A typed number (its suffix may be typed too: "50 %"), kept inside the range; ValueError when it is not
        a number."""
        body = str(text).strip().replace("\u2212", "-").replace(" ", "")
        unit = self._suffix.strip()
        if unit and body.lower().endswith(unit.lower()):
            body = body[:-len(unit)]
        if not _NUMBER.fullmatch(body):
            raise ValueError(_TYPE_A_NUMBER)
        return self._clean(float(body))

    def _finish_typing(self, *, commit: bool, from_key: bool) -> None:
        if not self._typing:
            return
        value = None
        text = self.editor.text()
        if commit and not (self._mixed and not text.strip()):
            try:
                value = self.parse(text)
            except ValueError as error:
                self._refuse(str(error))
                if from_key:  # Enter on a wrong number: the box stays open to correct it
                    self.editor.selectAll()
                    return
        self._typing = False
        if from_key:
            self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.editor.hide()
        self.update()
        if value is not None:  # last: the window's answer to committed may rebuild its panel
            self._begin()
            self._set_live(value)
            self._finish()

    def _refuse(self, sentence: str) -> None:
        if self.isVisible():
            QToolTip.showText(self.mapToGlobal(QPoint(0, self.height())), sentence, self)
        self.refused.emit(sentence)

    # ----- drawing and size -----
    def _button_side(self) -> int:
        return max(16, min(22, self.height()))

    def _text_rect(self) -> QRect:
        rect = self.rect()
        if not self.reset_button.isHidden():
            rect.setRight(rect.right() - self._button_side() - 2)
        return rect

    def _place_children(self) -> None:
        side = self._button_side()
        self.reset_button.setGeometry(self.width() - side, (self.height() - side) // 2, side, side)
        if self._typing:
            self.editor.setGeometry(self._text_rect())

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._place_children()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._typing:
            return
        painter = QPainter(self)
        rect = self._text_rect().adjusted(3, 0, -2, 0)
        if not self.isEnabled():
            color = QColor(COLORS["placeholder"])
        elif self._mixed:
            color = QColor(COLORS["muted"])
        else:
            color = QColor(COLORS["accent_hover"])
        metrics = self.fontMetrics()
        text = metrics.elidedText(self.text(), Qt.TextElideMode.ElideRight, max(0, rect.width()))
        painter.setPen(color)
        painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
        if self.isEnabled():  # a dotted underline says "this number can be dragged"
            baseline = rect.top() + (rect.height() - metrics.height()) // 2 + metrics.ascent() + 2
            painter.setPen(QPen(color, 1, Qt.PenStyle.DotLine))
            painter.drawLine(rect.left(), baseline, rect.left() + metrics.horizontalAdvance(text), baseline)
        if self.hasFocus():
            painter.setPen(QPen(QColor(COLORS["accent"]), 1))
            painter.drawRoundedRect(self._text_rect().adjusted(0, 0, -1, -1), 3, 3)

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt API
        metrics = self.fontMetrics()
        cap = metrics.horizontalAdvance("0" * 10)
        samples = [self._value, self._lo, self._hi] + ([self._default] if self._default is not None else [])
        width = max(min(cap, metrics.horizontalAdvance(self._format(v))) for v in samples)
        width = max(width, metrics.horizontalAdvance("-000" + self._suffix)) + 10
        if not self.reset_button.isHidden():
            width += 24
        return QSize(width, max(22, metrics.height() + 8))

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt API
        metrics = self.fontMetrics()
        width = metrics.horizontalAdvance("-00") + 8 + (24 if not self.reset_button.isHidden() else 0)
        return QSize(width, max(22, metrics.height() + 8))


class _DialFace(QWidget):
    """The round dial of an AngleDial: the line points at the angle (0 is straight up, clockwise is positive)."""

    SIZE = 26

    def __init__(self, dial: "AngleDial"):
        super().__init__(dial)
        self._dial = dial
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setToolTip("Click or drag around the dial to turn (Shift: steps of 15 degrees). Turning past a full "
                        "circle keeps counting.")

    def angle_at(self, position: QPointF):
        """The direction of a point from the centre in degrees (0 up, 90 right), or None at the very centre."""
        dx = position.x() - self.width() / 2
        dy = position.y() - self.height() / 2
        if math.hypot(dx, dy) < 3:
            return None
        return math.degrees(math.atan2(dx, -dy))

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.MouseButton.LeftButton and self._dial.isEnabled():
            self._dial._turn_start(event.position(), event.modifiers())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._dial._turn_move(event.position(), event.modifiers())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.MouseButton.LeftButton:
            self._dial._turn_end()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        enabled = self._dial.isEnabled()
        ring = QColor(COLORS["border_strong"] if enabled else COLORS["border"])
        painter.setPen(QPen(ring, 1.5))
        painter.setBrush(QColor(COLORS["base"]))
        centre = QPointF(self.width() / 2, self.height() / 2)
        radius = self.SIZE / 2 - 2
        painter.drawEllipse(centre, radius, radius)
        if self._dial.is_mixed():
            return
        angle = math.radians(self._dial.value())
        tip = QPointF(centre.x() + math.sin(angle) * (radius - 2), centre.y() - math.cos(angle) * (radius - 2))
        painter.setPen(QPen(QColor(COLORS["accent_hover"] if enabled else COLORS["placeholder"]), 2))
        painter.drawLine(centre, tip)


class AngleDial(QWidget):
    """A rotation in degrees: a dial to turn and a HotNumber beside it, with the same signals and settings as
    HotNumber (valueChanged while turning or dragging, committed once per change)."""

    valueChanged = Signal(float)
    committed = Signal(float)
    refused = Signal(str)

    def __init__(self, parent=None, *, value=0.0, default=0.0, lo=-3600.0, hi=3600.0, decimals=1):
        super().__init__(parent)
        self.face = _DialFace(self)
        self.number = HotNumber(self, value=value, default=default, lo=lo, hi=hi, decimals=decimals, step=1.0,
                                suffix="\u00b0")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(self.face)
        layout.addWidget(self.number, 1)
        self.setFocusProxy(self.number)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.number.valueChanged.connect(self._number_changed)
        self.number.committed.connect(self.committed)
        self.number.refused.connect(self.refused)
        self._turn = None       # (value, mixed) when the current turn began
        self._turn_raw = 0.0    # the unsnapped angle while turning
        self._last_angle = None

    # ----- the same settings as HotNumber -----
    def set_range(self, lo, hi) -> None:
        self.number.set_range(lo, hi)
        self.face.update()

    def range(self) -> tuple[float, float]:
        return self.number.range()

    def set_decimals(self, decimals: int) -> None:
        self.number.set_decimals(decimals)

    def set_suffix(self, text: str) -> None:
        self.number.set_suffix(text)

    def set_step(self, step) -> None:
        self.number.set_step(step)

    def set_default(self, value) -> None:
        self.number.set_default(value)

    def default(self):
        return self.number.default()

    def set_value(self, value) -> None:
        self.number.set_value(value)
        self.face.update()

    def value(self) -> float:
        return self.number.value()

    def set_mixed(self, mixed: bool = True) -> None:
        self.number.set_mixed(mixed)
        self.face.update()

    def is_mixed(self) -> bool:
        return self.number.is_mixed()

    def text(self) -> str:
        return self.number.text()

    def reset(self) -> None:
        self.number.reset()

    def _number_changed(self, value: float) -> None:
        self.face.update()
        self.valueChanged.emit(value)

    # ----- turning the dial -----
    def _turn_start(self, position: QPointF, modifiers) -> None:
        self._turn = (self.number.value(), self.number.is_mixed())
        self._turn_raw = self.number.value()
        angle = self.face.angle_at(position)
        self._last_angle = angle
        if angle is not None:  # the line jumps to point at the click (the nearest way round)
            self._turn_to(self._turn_raw + _wrapped(angle - self._turn_raw), modifiers)

    def _turn_move(self, position: QPointF, modifiers) -> None:
        if self._turn is None:
            return
        angle = self.face.angle_at(position)
        if angle is None:
            return
        if self._last_angle is None:
            self._last_angle = angle
            return
        delta = _wrapped(angle - self._last_angle)
        self._last_angle = angle
        self._turn_to(self._turn_raw + delta, modifiers)

    def _turn_to(self, raw: float, modifiers) -> None:
        lo, hi = self.number.range()
        self._turn_raw = min(hi, max(lo, raw))
        value = self._turn_raw
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            value = round(value / DIAL_SNAP) * DIAL_SNAP
        before = (self.number.value(), self.number.is_mixed())
        self.number.set_value(value)
        if (self.number.value(), self.number.is_mixed()) != before:
            self.face.update()
            self.valueChanged.emit(self.number.value())

    def _turn_end(self) -> None:
        if self._turn is None:
            return
        start_value, start_mixed = self._turn
        self._turn, self._last_angle = None, None
        if self.number.value() != start_value or (start_mixed and not self.number.is_mixed()):
            self.committed.emit(self.number.value())


def _wrapped(degrees: float) -> float:
    """An angle difference brought into -180..180, the short way round."""
    return (degrees + 180.0) % 360.0 - 180.0
