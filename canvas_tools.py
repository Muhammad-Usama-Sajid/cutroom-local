"""Direct manipulation on the monitor: move, scale, rotate, crop and text boxes.

Owner request (5 Nov 2026): Premiere / After Effects style handles on the
picture itself instead of only numbers in the side panel. This object attaches
to the monitor's CanvasView viewport and, for the selected timeline clip,
draws handles and turns mouse gestures into the same Editor commands the
Picture and Motion panel issues:

  tool "crop"       the panel's current effect is Crop: 8 handles on the kept
                    rectangle change left / top / right / bottom
  tool "graphic"    an editable text / shape clip: drag the box to move it,
                    corner handles resize it, double-click edits it
  tool "transform"  any other picture: drag inside to move, corner handles
                    scale about the anchor, the handle above the top edge
                    rotates; a Transform effect is created on first use

The Type tool (UI_GAP_LIST row 17, docs/STEP16_BATCH2.md section 4): while
set_type_mode(True) is on, a click on the picture opens a text box there and
you type on the picture itself (Shift+Enter starts a new line). Enter, Esc or
a click outside the box ends typing; the words and the click point in
sequence pixels go out through ``typeRequested`` and the window adds the
title (graphic.add). Nothing typed adds nothing.

While a gesture runs, previews go through ``previewEditRequested`` (scratch
project, no undo history, throttled); the release commits one undoable edit
through ``editRequested``. Escape cancels. Animated parameters are keyed at the
playhead exactly like the panel (auto-key through Editor.set_effect_values).
View zoom never changes project data: every delta is converted from viewport
pixels to sequence pixels with the canvas scale.
"""

import math
from copy import deepcopy

from PySide6.QtCore import QEvent, QObject, QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QFrame, QPlainTextEdit

from effects import EFFECT_SPECS, effect_value
from ui_theme import color as theme_color

HANDLE = 5          # Half size of a square handle in viewport pixels.
GRAB = 9            # Hit radius in viewport pixels.
ROTATE_OFFSET = 28  # Rotation handle distance above the top edge centre.
MIN_BOX = 8.0       # Smallest graphic box / crop size in sequence pixels.
TYPE_HINT = "Type: click on the picture where the words go \u00b7 Enter or Esc ends \u00b7 Shift+Enter: new line"
# Focus leaving for these reasons is not the owner clicking elsewhere: an input method's word list (Urdu, Hindi),
# a menu, or another window coming to the front. Typing goes on.
_KEEP_TYPING = (Qt.FocusReason.PopupFocusReason, Qt.FocusReason.ActiveWindowFocusReason,
                Qt.FocusReason.MenuBarFocusReason)


def _affine(values, project):
    """Forward map of the Transform effect: sequence px -> sequence px."""
    scale = max(0.01, float(values["scale"]))
    angle = math.radians(float(values["rotation"]))
    cosine, sine = math.cos(angle), math.sin(angle)
    anchor = (float(values["anchor_x"]) * project.width, float(values["anchor_y"]) * project.height)
    offset = (float(values["x"]), float(values["y"]))

    def forward(x, y):
        dx, dy = x - anchor[0], y - anchor[1]
        return (offset[0] + anchor[0] + scale * (cosine * dx - sine * dy),
                offset[1] + anchor[1] + scale * (sine * dx + cosine * dy))
    return forward, anchor, scale, angle


class _TypeBox(QPlainTextEdit):
    """The box on the picture the Type tool types in. Enter or Esc ends typing (Shift+Enter starts a new line);
    so does leaving it for another place, but not an input method's word list or another window."""
    finished = Signal(bool)  # True: ended by a click somewhere else (that click must not open another box)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setTabChangesFocus(True)
        self.document().setDocumentMargin(2)
        self.setAccessibleName("Type the title")
        self.setToolTip("Type the words of the title. Enter or Esc ends; Shift+Enter starts a new line.")
        self.textChanged.connect(self.fit)

    def event(self, event):
        # Enter and Esc belong to the box while it is open, never to a window shortcut.
        if event.type() == QEvent.Type.ShortcutOverride and event.key() in (
                Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Escape):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape or (
                event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self.finished.emit(False)
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.insertPlainText("\n")  # Shift+Enter: a new line of the title.
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if event.reason() not in _KEEP_TYPING:
            self.finished.emit(event.reason() == Qt.FocusReason.MouseFocusReason)

    def fit(self):
        """Grow or shrink the box around the words (at least room for a few letters)."""
        metrics = QFontMetricsF(self.font())
        lines = self.toPlainText().split("\n")
        width = max(metrics.horizontalAdvance(line) for line in lines) + metrics.averageCharWidth() * 2
        height = metrics.lineSpacing() * len(lines)
        margin = 2 * (self.document().documentMargin() + 2)
        self.resize(round(max(width, metrics.averageCharWidth() * 4) + margin), round(height + margin))


class CanvasTools(QObject):
    editRequested = Signal(object)         # callable(editor): one undoable commit
    previewEditRequested = Signal(object)  # callable(editor): scratch preview while dragging
    editGraphicRequested = Signal(str)     # clip id (double-click on a text / shape)
    typeRequested = Signal(str, float, float)  # Type tool: the words typed, the click point in sequence pixels
    statusMessage = Signal(str)
    gestureFinished = Signal()

    def __init__(self, canvas, parent=None):
        super().__init__(parent)
        self.canvas = canvas
        self.project = None
        self.clip = None
        self.playhead_ms = 0
        self.tool = ""
        self.enabled = True
        self._handles = []       # [(name, QPointF viewport)]
        self._outline = []       # [QPointF viewport] polygon of the manipulated box
        self._anchor_view = None
        self._drag = None
        self._hover = ""
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(60)
        self._preview_timer.timeout.connect(self._emit_preview)
        self._pending_preview = None
        self._picker = None      # callable((r, g, b)) while an eyedropper pick is pending
        self._type_mode = False  # the Type tool: a click on the picture opens a text box there
        self._type_box = None    # the open text box, while typing
        self._type_point = (0.0, 0.0)  # where it was opened, in sequence pixels
        self._type_look = None   # the Graphic whose font and colour the box shows (the window's last text look)
        self._click_ended_typing = False  # the press that took the focus away ended typing: it opens no new box
        canvas.viewport().installEventFilter(self)
        canvas.viewport().setMouseTracking(True)
        canvas.overlay_painter = self.paint
        canvas.zoomChanged.connect(lambda _scale: self._relayout())
        canvas.horizontalScrollBar().valueChanged.connect(lambda _value: self._relayout())
        canvas.verticalScrollBar().valueChanged.connect(lambda _value: self._relayout())

    def _relayout(self):
        self._place_type_box()  # The words stay on the same place of the picture when the view zooms or pans.
        if self.project is not None and self.clip is not None:
            self._layout()
            self.canvas.viewport().update()

    # ----- context -----
    def set_context(self, project, clip, playhead_ms, *, panel_effect_kind=None):
        """Called whenever the selection, playhead, project or panel effect changes."""
        if self._drag is not None and (clip is None or self.clip is None or clip.id != self.clip.id):
            self._drag = None
        self.project, self.clip, self.playhead_ms = project, clip, playhead_ms
        self.tool = self._choose_tool(panel_effect_kind)
        self._layout()
        self.canvas.viewport().update()

    def _choose_tool(self, panel_effect_kind):
        clip, project = self.clip, self.project
        if clip is None or project is None or clip.is_group or getattr(clip, "parent_id", ""):
            return ""
        track = project.track(clip.track_id)
        source = project.source(clip.source_id)
        if track.kind != "Video" or not source.has_video:
            return ""
        if not clip.start_ms <= self.playhead_ms < clip.end_ms:
            return ""
        if panel_effect_kind == "crop" and self._effect("crop") is not None:
            return "crop"
        if panel_effect_kind == "corner_pin" and self._effect("corner_pin") is not None:
            return "corner_pin"
        if (source.media_type == "Graphic" and source.graphic is not None
                and source.graphic.kind in ("text", "rectangle", "ellipse", "path") and panel_effect_kind != "transform"):
            return "graphic"
        return "transform"

    def _effect(self, kind):
        if self.clip is None:
            return None
        return next((effect for effect in self.clip.effects if effect.enabled and effect.kind == kind), None)

    def _clock(self):
        return self.playhead_ms - self.clip.start_ms + self.clip.effect_offset_ms

    def _transform_values(self):
        effect = self._effect("transform")
        values = dict(EFFECT_SPECS["transform"]["defaults"])
        if effect is not None:
            clock = self._clock()
            values.update({name: effect_value(effect, name, clock) for name in values})
        return values

    def _crop_values(self):
        effect = self._effect("crop")
        values = dict(EFFECT_SPECS["crop"]["defaults"])
        if effect is not None:
            clock = self._clock()
            values.update({name: float(effect_value(effect, name, clock)) for name in values})
        return values

    def _pin_values(self):
        effect = self._effect("corner_pin")
        values = dict(EFFECT_SPECS["corner_pin"]["defaults"])
        if effect is not None:
            clock = self._clock()
            values.update({name: float(effect_value(effect, name, clock)) for name in values})
        return values

    def _pin_corners(self):
        """The pinned corners in sequence px, outline order (TL, TR, BR, BL)."""
        project, pin = self.project, self._pin_values()
        return [(pin[f"x{index}"] * project.width, pin[f"y{index}"] * project.height) for index in (0, 1, 3, 2)]

    def _fitted_rect(self):
        """Where the untransformed picture sits on the canvas (auto-fit, like the renderer)."""
        project, source = self.project, self.project.source(self.clip.source_id)
        if source.media_type == "Graphic":
            return 0.0, 0.0, float(project.width), float(project.height)
        width, height = source.width or project.width, source.height or project.height
        rate = min(project.width / width, project.height / height)
        fitted_w, fitted_h = width * rate, height * rate
        left, top = (project.width - fitted_w) / 2, (project.height - fitted_h) / 2
        return left, top, left + fitted_w, top + fitted_h

    def _box_sequence(self):
        """The manipulated rectangle in sequence px before the transform: (l, t, r, b)."""
        if self.tool == "graphic":
            graphic = self.project.source(self.clip.source_id).graphic
            return graphic.x, graphic.y, graphic.x + graphic.width, graphic.y + graphic.height
        left, top, right, bottom = self._fitted_rect()
        if self.tool == "crop":
            crop = self._crop_values()
            project = self.project
            left = max(left, crop["left"] * project.width)
            top = max(top, crop["top"] * project.height)
            right = min(right, (1 - crop["right"]) * project.width)
            bottom = min(bottom, (1 - crop["bottom"]) * project.height)
        return left, top, right, bottom

    def _layout(self):
        self._handles, self._outline, self._anchor_view = [], [], None
        self.canvas.overlay_active = False
        if not self.tool or not self.enabled or self._type_mode:
            return
        self._layout_box()
        self.canvas.overlay_active = bool(self._outline)

    def _layout_box(self):
        project = self.project
        forward, anchor, _scale, _angle = _affine(self._transform_values(), project)
        if self.tool == "corner_pin":
            corners = self._pin_corners()
        else:
            left, top, right, bottom = self._box_sequence()
            if right <= left or bottom <= top:
                return
            corners = [(left, top), (right, top), (right, bottom), (left, bottom)]
        mapped = [forward(x, y) for x, y in corners]
        view = [self.canvas._point(x, y) for x, y in mapped]
        self._outline = view
        names = ["nw", "ne", "se", "sw"]
        self._handles = list(zip(names, view))
        if self.tool == "crop":
            for index, name in enumerate(("n", "e", "s", "w")):
                a, b = view[index], view[(index + 1) % 4]
                self._handles.append((name, QPointF((a.x() + b.x()) / 2, (a.y() + b.y()) / 2)))
        elif self.tool == "transform":
            top_centre = QPointF((view[0].x() + view[1].x()) / 2, (view[0].y() + view[1].y()) / 2)
            edge = QPointF(view[1].x() - view[0].x(), view[1].y() - view[0].y())
            length = math.hypot(edge.x(), edge.y()) or 1.0
            normal = QPointF(edge.y() / length, -edge.x() / length)  # Outward (up) for an unrotated box.
            self._handles.append(("rotate", QPointF(top_centre.x() + normal.x() * ROTATE_OFFSET,
                                                    top_centre.y() + normal.y() * ROTATE_OFFSET)))
            self._anchor_view = self.canvas._point(anchor[0] + self._transform_values()["x"],
                                                   anchor[1] + self._transform_values()["y"])

    # ----- painting -----
    def paint(self, painter: QPainter):
        if self._picker is not None:
            painter.setPen(theme_color("text.primary"))
            painter.drawText(12, self.canvas.viewport().height() - 10,
                             "Eyedropper: click a neutral grey or white in the picture · Esc cancels")
            return
        if self._type_mode:
            painter.setPen(theme_color("text.secondary"))
            painter.drawText(12, self.canvas.viewport().height() - 10, TYPE_HINT)
            return
        if not self._outline:
            return
        colour = {"crop": "#f6c56c", "graphic": "#7ad0f0", "transform": "#9fe3b4", "corner_pin": "#e39ff0"}[self.tool]
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(colour), 1.5, Qt.PenStyle.SolidLine if self._drag else Qt.PenStyle.DashLine))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPolygon(QPolygonF(self._outline))
        if self.tool == "transform" and self._anchor_view is not None:
            a = self._anchor_view
            painter.drawEllipse(a, 5, 5)
            painter.drawLine(QPointF(a.x() - 9, a.y()), QPointF(a.x() + 9, a.y()))
            painter.drawLine(QPointF(a.x(), a.y() - 9), QPointF(a.x(), a.y() + 9))
        for name, point in self._handles:
            hot = name == self._hover or (self._drag is not None and self._drag["handle"] == name)
            painter.setPen(QPen(QColor("#ffffff" if hot else colour), 1.5))
            painter.setBrush(QColor(colour if hot else "#141922"))
            if name == "rotate":
                top_centre = QPointF((self._outline[0].x() + self._outline[1].x()) / 2,
                                     (self._outline[0].y() + self._outline[1].y()) / 2)
                painter.drawLine(top_centre, point)
                painter.drawEllipse(point, HANDLE + 1, HANDLE + 1)
            else:
                painter.drawRect(point.x() - HANDLE, point.y() - HANDLE, 2 * HANDLE, 2 * HANDLE)
        label = {"crop": "Crop: drag edges / corners", "graphic": "Drag to move · corners resize · double-click edits",
                 "transform": "Drag to move · corners scale · top handle rotates",
                 "corner_pin": "Corner Pin: drag a corner onto the surface · drag inside to move all four"}[self.tool]
        painter.setPen(theme_color("text.secondary"))
        painter.drawText(12, self.canvas.viewport().height() - 10, label)

    # ----- hit testing -----
    def _hit(self, point: QPointF) -> str:
        if not self._outline:
            return ""
        for name, handle in self._handles:
            if math.hypot(handle.x() - point.x(), handle.y() - point.y()) <= GRAB:
                return name
        if QPolygonF(self._outline).containsPoint(point, Qt.FillRule.OddEvenFill):
            return "move"
        return ""

    def _cursor_for(self, name):
        if name == "move":
            return Qt.CursorShape.SizeAllCursor
        if name == "rotate":
            return Qt.CursorShape.CrossCursor
        if name in ("n", "s"):
            return Qt.CursorShape.SizeVerCursor
        if name in ("e", "w"):
            return Qt.CursorShape.SizeHorCursor
        if name in ("nw", "se"):
            return Qt.CursorShape.SizeFDiagCursor
        if name in ("ne", "sw"):
            return Qt.CursorShape.SizeBDiagCursor
        return None

    # ----- eyedropper -----
    def start_picking(self, callback) -> bool:
        """The next left click on the picture hands its colour (mean of a 5x5 area,
        0..255 floats) to ``callback``; Escape cancels. False without a frame."""
        if self.canvas.image.isNull():
            return False
        self._picker = callback
        self.canvas.viewport().setCursor(Qt.CursorShape.CrossCursor)
        self.canvas.viewport().setFocus()
        self.statusMessage.emit("Click a neutral grey or white in the picture (Esc cancels).")
        self.canvas.viewport().update()
        return True

    @property
    def picking(self) -> bool:
        return self._picker is not None

    def cancel_picking(self):
        if self._picker is None:
            return
        self._picker = None
        self.canvas.viewport().unsetCursor()
        self.statusMessage.emit("Pick cancelled; nothing changed.")
        self.canvas.viewport().update()

    def sequence_point(self, point: QPointF):
        """The viewport point in sequence pixels (x, y), at the view's zoom and pan."""
        canvas = self.canvas
        scale = canvas._scale or 1.0
        return ((point.x() - canvas._origin.x() + canvas.horizontalScrollBar().value()) / scale,
                (point.y() - canvas._origin.y() + canvas.verticalScrollBar().value()) / scale)

    def sample_colour(self, point: QPointF, radius: int = 2):
        """Mean (r, g, b) of the displayed frame around a viewport point, or None off the picture."""
        canvas, image = self.canvas, self.canvas.image
        if image.isNull():
            return None
        x, y = self.sequence_point(point)
        if not (0 <= x < canvas.canvas_width and 0 <= y < canvas.canvas_height):
            return None
        px = int(x * image.width() / canvas.canvas_width)
        py = int(y * image.height() / canvas.canvas_height)
        totals, count = [0, 0, 0], 0
        for sy in range(max(0, py - radius), min(image.height(), py + radius + 1)):
            for sx in range(max(0, px - radius), min(image.width(), px + radius + 1)):
                colour = image.pixelColor(sx, sy)
                totals[0] += colour.red()
                totals[1] += colour.green()
                totals[2] += colour.blue()
                count += 1
        return tuple(total / count for total in totals) if count else None

    def _pick(self, point: QPointF):
        sample = self.sample_colour(point)
        if sample is None:
            self.statusMessage.emit("Click inside the picture.")
            return
        callback, self._picker = self._picker, None
        self.canvas.viewport().unsetCursor()
        self.canvas.viewport().update()
        callback(sample)

    # ----- the Type tool -----
    @property
    def type_mode(self) -> bool:
        return self._type_mode

    @property
    def typing(self) -> bool:
        """True while a text box is open on the picture."""
        return self._type_box is not None

    @property
    def type_box(self):
        """The open text box (a QPlainTextEdit on the monitor), or None."""
        return self._type_box

    def set_type_mode(self, on: bool) -> None:
        """The Type tool on or off (the window follows the timeline's T / V / C tools). Turning it off while a box
        is open ends typing as Enter does."""
        on = bool(on)
        if on == self._type_mode:
            return
        if not on:
            self.finish_typing()
        self._type_mode = on
        self._drag = None
        viewport = self.canvas.viewport()
        if on:
            viewport.setCursor(Qt.CursorShape.IBeamCursor)
            self.statusMessage.emit("Type tool: click on the picture where the words go, then type.")
        else:
            viewport.unsetCursor()
        self._layout()
        viewport.update()

    def set_type_look(self, graphic) -> None:
        """The look the text box shows while typing (font, size at the view's zoom, colour): the window passes the
        last text look, so the words look on the picture about as they will in the title. None: white Segoe UI."""
        self._type_look = graphic
        self._place_type_box()

    def finish_typing(self) -> None:
        """End typing: the words (without spaces around them) and the point go out through typeRequested, once.
        No words: nothing is asked for."""
        box, self._type_box = self._type_box, None
        if box is None:
            return
        words = box.toPlainText().strip()
        if box.hasFocus():  # Ended with a key: the monitor keeps the keyboard, so T / V / C work at once.
            self.canvas.setFocus(Qt.FocusReason.OtherFocusReason)
        box.hide()
        box.deleteLater()
        self.canvas.viewport().update()
        if words:
            self.typeRequested.emit(words, *self._type_point)
        else:
            self.statusMessage.emit("Nothing was typed, so no title was added.")

    def _type_font(self):
        """(QFont, QColor) of the text box: the look's font at the view's zoom, and its colour."""
        look = self._type_look
        zoom = self.canvas._scale or 1.0
        font = QFont(getattr(look, "font_family", "Segoe UI") or "Segoe UI")
        size = float(getattr(look, "font_size", 64) or 64)
        font.setPixelSize(max(8, round(size * zoom)))
        font.setBold(bool(getattr(look, "bold", False)))
        font.setItalic(bool(getattr(look, "italic", False)))
        font.setUnderline(bool(getattr(look, "underline", False)))
        spacing = float(getattr(look, "letter_spacing", 0) or 0)
        if spacing:
            font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing * zoom)
        return font, QColor(getattr(look, "color", "#ffffff") or "#ffffff")

    def _place_type_box(self) -> None:
        box = self._type_box
        if box is None:
            return
        font, colour = self._type_font()
        if box.font() != font:
            box.setFont(font)
        box.setStyleSheet(f"QPlainTextEdit {{ color: {colour.name()}; background: rgba(10, 14, 20, 110); "
                          f"border: 1px dashed #7ad0f0; }}")
        box.fit()
        inset = box.document().documentMargin() + 1  # The first letter starts where the click was.
        corner = self.canvas._point(*self._type_point)
        box.move(round(corner.x() - inset), round(corner.y() - inset))

    def _open_type_box(self, point: QPointF) -> None:
        x, y = self.sequence_point(point)
        self._type_point = (round(x, 2), round(y, 2))
        box = _TypeBox(self.canvas.viewport())
        box.finished.connect(self._box_finished)
        self._type_box = box
        self._place_type_box()
        box.show()
        box.setFocus(Qt.FocusReason.MouseFocusReason)
        self.statusMessage.emit("Type the words. Enter or Esc ends; Shift+Enter starts a new line.")

    def _box_finished(self, by_click: bool) -> None:
        if by_click:
            # Qt moves the focus before the monitor sees the press: that press only ends typing. Forgotten on the
            # next turn of the event loop, when the click went to another panel instead.
            self._click_ended_typing = True
            QTimer.singleShot(0, self._forget_click)
        self.finish_typing()

    def _forget_click(self) -> None:
        self._click_ended_typing = False

    def _type_event(self, kind, event) -> bool:
        """Mouse presses on the picture while the Type tool is on (True: handled here)."""
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            if self._click_ended_typing:
                self._click_ended_typing = False
                return True
            if self._type_box is not None:
                self.finish_typing()  # A click outside the box ends typing; it does not open another box.
                return True
            if not self.enabled:
                self.statusMessage.emit("Stop playback, then click on the picture to type.")
                return True
            x, y = self.sequence_point(event.position())
            if not (0 <= x <= self.canvas.canvas_width and 0 <= y <= self.canvas.canvas_height):
                self.statusMessage.emit("Click on the picture itself to place the words.")
                return True
            self._open_type_box(event.position())
            return True
        if kind in (QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick):
            return event.button() == Qt.MouseButton.LeftButton
        return False

    # ----- events -----
    def eventFilter(self, watched, event):
        try:
            viewport = self.canvas.viewport()
        except RuntimeError:  # The monitor is already gone (its window is being taken down): nothing to handle.
            return False
        if watched is not viewport:
            return False
        kind = event.type()
        if self._picker is not None:
            if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._pick(event.position())
                return True
            if kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                self.cancel_picking()
                return True
            if kind in (QEvent.Type.MouseButtonDblClick, QEvent.Type.MouseButtonRelease, QEvent.Type.MouseMove):
                return kind != QEvent.Type.MouseMove
        if self._type_mode and self.canvas.mode == "timeline":  # The Program only; the source view is not typed on.
            return self._type_event(kind, event)
        if not self.tool or not self.enabled:
            return False
        if kind == QEvent.Type.MouseButtonDblClick and event.button() == Qt.MouseButton.LeftButton:
            if self.tool == "graphic" and self._hit(event.position()):
                self._drag = None
                self.editGraphicRequested.emit(self.clip.id)
                return True
            return False
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            handle = self._hit(event.position())
            if not handle:
                return False
            self._begin(handle, event.position())
            return True
        if kind == QEvent.Type.MouseMove:
            if self._drag is not None and event.buttons() & Qt.MouseButton.LeftButton:
                self._update(event.position())
                return True
            hover = self._hit(event.position())
            if hover != self._hover:
                self._hover = hover
                cursor = self._cursor_for(hover)
                if cursor is None:
                    self.canvas.viewport().unsetCursor()
                else:
                    self.canvas.viewport().setCursor(cursor)
                self.canvas.viewport().update()
            return False
        if kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton and self._drag is not None:
            self._finish(event.position())
            return True
        if kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape and self._drag is not None:
            self._cancel()
            return True
        if kind == QEvent.Type.Leave and self._hover:
            self._hover = ""
            self.canvas.viewport().unsetCursor()
            self.canvas.viewport().update()
        return False

    def _begin(self, handle, point):
        self.canvas.setFocus()
        state = {"handle": handle, "press": QPointF(point), "moved": False, "tool": self.tool,
                 "box": self._box_sequence() if self.tool != "corner_pin" else None,
                 "transform": self._transform_values(), "crop": self._crop_values()}
        if self.tool == "corner_pin":
            state["pin"] = self._pin_values()
        if self.tool == "graphic":
            state["graphic"] = deepcopy(self.project.source(self.clip.source_id).graphic)
        if self._anchor_view is not None:
            state["anchor_view"] = QPointF(self._anchor_view)
        self._drag = state

    def _update(self, point):
        drag = self._drag
        if math.hypot(point.x() - drag["press"].x(), point.y() - drag["press"].y()) < 2 and not drag["moved"]:
            return
        drag["moved"] = True
        operation = self._operation(point)
        if operation is None:
            return
        self._pending_preview = operation
        if not self._preview_timer.isActive():
            self._preview_timer.start()

    def _emit_preview(self):
        operation, self._pending_preview = self._pending_preview, None
        if operation is not None and self._drag is not None:
            self.previewEditRequested.emit(operation)

    def _finish(self, point):
        drag, self._drag = self._drag, None
        self._preview_timer.stop()
        self._pending_preview = None
        if drag["moved"]:
            operation = self._operation(point, drag)
            if operation is not None:
                self.editRequested.emit(operation)
        self.gestureFinished.emit()
        self.canvas.viewport().update()

    def _cancel(self):
        self._drag = None
        self._preview_timer.stop()
        self._pending_preview = None
        self.statusMessage.emit("Gesture cancelled; nothing changed.")
        self.gestureFinished.emit()  # The window re-renders the saved state.
        self.canvas.viewport().update()

    # ----- gesture -> Editor command -----
    def _operation(self, point, drag=None):
        drag = drag or self._drag
        scale_view = self.canvas._scale or 1.0
        dx = (point.x() - drag["press"].x()) / scale_view
        dy = (point.y() - drag["press"].y()) / scale_view
        clip_id = self.clip.id
        handle = drag["handle"]
        if drag["tool"] == "transform":
            return self._transform_operation(drag, handle, point, dx, dy, clip_id)
        if drag["tool"] == "crop":
            return self._crop_operation(drag, handle, dx, dy, clip_id)
        if drag["tool"] == "corner_pin":
            return self._corner_pin_operation(drag, handle, dx, dy, clip_id)
        return self._graphic_operation(drag, handle, dx, dy, clip_id)

    def _corner_pin_operation(self, drag, handle, dx, dy, clip_id):
        """A corner handle moves that pinned corner; dragging inside moves all four."""
        project = self.project
        _f, _anchor, tscale, angle = _affine(drag["transform"], project)
        cosine, sine = math.cos(-angle), math.sin(-angle)
        px = (cosine * dx - sine * dy) / tscale / project.width
        py = (sine * dx + cosine * dy) / tscale / project.height
        indices = {"nw": (0,), "ne": (1,), "sw": (2,), "se": (3,), "move": (0, 1, 2, 3)}.get(handle)
        if indices is None:
            return None
        base = drag["pin"]
        low, high = EFFECT_SPECS["corner_pin"]["ranges"]["x0"]
        values = {}
        for index in indices:
            values[f"x{index}"] = max(low, min(high, round(base[f"x{index}"] + px, 4)))
            values[f"y{index}"] = max(low, min(high, round(base[f"y{index}"] + py, 4)))
        values = {name: value for name, value in values.items() if value != base[name]}
        effect = self._effect("corner_pin")
        if not values or effect is None:
            return None
        times = self._keyed(effect, values)
        effect_id = effect.id

        def operation(editor, values=values, times=times):
            editor.set_effect_values(clip_id, effect_id, values, keyframe_times=times)
        return operation

    def _keyed(self, effect, values):
        """Keyframe times for the animated parameters among ``values`` (auto-key)."""
        if effect is None:
            return {}
        clock = self._clock()
        return {name: clock for name in values if effect.keyframes.get(name)}

    def _transform_operation(self, drag, handle, point, dx, dy, clip_id):
        base = drag["transform"]
        values = {}
        if handle == "move":
            values = {"x": base["x"] + dx, "y": base["y"] + dy}
        elif handle == "rotate":
            anchor = drag.get("anchor_view")
            if anchor is None:
                return None
            before = math.atan2(drag["press"].y() - anchor.y(), drag["press"].x() - anchor.x())
            after = math.atan2(point.y() - anchor.y(), point.x() - anchor.x())
            degrees = base["rotation"] + math.degrees(after - before)
            if QObjectShift.active():
                degrees = round(degrees / 15) * 15
            values = {"rotation": max(-3600.0, min(3600.0, degrees))}
        else:  # Corner: uniform scale about the anchor.
            anchor = drag.get("anchor_view")
            if anchor is None:
                return None
            start = math.hypot(drag["press"].x() - anchor.x(), drag["press"].y() - anchor.y())
            now = math.hypot(point.x() - anchor.x(), point.y() - anchor.y())
            if start < 1:
                return None
            values = {"scale": max(0.01, min(5.0, base["scale"] * now / start))}
        effect = self._effect("transform")
        times = self._keyed(effect, values)
        effect_id = effect.id if effect is not None else None

        def operation(editor, values=values, times=times):
            editor.set_transform_values(clip_id, values, effect_id=effect_id, keyframe_times=times)
        return operation

    def _crop_operation(self, drag, handle, dx, dy, clip_id):
        project = self.project
        base = drag["crop"]
        _f, _anchor, tscale, angle = _affine(drag["transform"], project)
        # Undo the transform's rotation / scale so the delta is in picture space.
        cosine, sine = math.cos(-angle), math.sin(-angle)
        px = (cosine * dx - sine * dy) / tscale
        py = (sine * dx + cosine * dy) / tscale
        fitted = self._fitted_rect()
        left, top, right, bottom = drag["box"]
        values = dict(base)
        if "w" in handle:
            left = max(fitted[0], min(right - MIN_BOX, left + px))
            values["left"] = left / project.width
        if "e" in handle:
            right = min(fitted[2], max(left + MIN_BOX, right + px))
            values["right"] = 1 - right / project.width
        if "n" in handle:
            top = max(fitted[1], min(bottom - MIN_BOX, top + py))
            values["top"] = top / project.height
        if "s" in handle:
            bottom = min(fitted[3], max(top + MIN_BOX, bottom + py))
            values["bottom"] = 1 - bottom / project.height
        if handle == "move":
            return None
        low, high = 0.0, 0.99
        values = {name: max(low, min(high, round(value, 4))) for name, value in values.items() if value != base.get(name)}
        if not values:
            return None
        effect = self._effect("crop")
        if effect is None:
            return None
        times = self._keyed(effect, values)
        effect_id = effect.id

        def operation(editor, values=values, times=times):
            editor.set_effect_values(clip_id, effect_id, values, keyframe_times=times)
        return operation

    def _graphic_operation(self, drag, handle, dx, dy, clip_id):
        project = self.project
        _f, _anchor, tscale, angle = _affine(drag["transform"], project)
        cosine, sine = math.cos(-angle), math.sin(-angle)
        px = (cosine * dx - sine * dy) / tscale
        py = (sine * dx + cosine * dy) / tscale
        graphic = deepcopy(drag["graphic"])
        left, top, right, bottom = drag["box"]
        if handle == "move":
            graphic.x, graphic.y = left + px, top + py
        else:
            if "w" in handle:
                left = min(right - MIN_BOX, left + px)
            if "e" in handle:
                right = max(left + MIN_BOX, right + px)
            if "n" in handle:
                top = min(bottom - MIN_BOX, top + py)
            if "s" in handle:
                bottom = max(top + MIN_BOX, bottom + py)
            graphic.x, graphic.y, graphic.width, graphic.height = left, top, right - left, bottom - top
        for name in ("x", "y", "width", "height"):
            setattr(graphic, name, round(float(getattr(graphic, name)), 2))

        def operation(editor, graphic=graphic):
            editor.update_graphic(clip_id, graphic)
        return operation


class QObjectShift:
    """Shift held: rotation snaps to 15 degrees."""

    @staticmethod
    def active() -> bool:
        from PySide6.QtWidgets import QApplication
        return bool(QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier)
