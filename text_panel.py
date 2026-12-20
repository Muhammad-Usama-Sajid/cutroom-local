"""The Text panel (UI_GAP_LIST.md row 16, docs/STEP16_BATCH2.md section 4): the words and the look of one title.

It is the new home for text, in the style of Premiere's Essential Graphics. Sections fold open or shut (the panel
remembers which are open):

- Layers (a title in several parts, a composition): its text and shape layers, the top one first, each with an
  eye that shows or hides it. One layer at a time is changed: click its name.
- Text: the words, the font, bold / italic / underline, where the lines sit in the box, the size and the space
  between the letters.
- Appearance: one row per kind - Fill, Stroke, Background, Shadow and Gradient - each with a tick that turns it on
  or off, a colour swatch and a value. The shadow is the clip's Drop Shadow effect, made the first time Shadow is
  ticked.
- Animation (text): the typewriter reveal and the spoken-word colour and motion used by captions.
- Align and Transform: six buttons that put the title's box at the left, centre or right and the top, middle or
  bottom of the frame, and the box's X, Y, width and height.

The panel never changes the project itself. Every finished change - a drag let go, a number typed and Enter, a
tick, a colour chosen, the words left or Ctrl+Enter - asks the window to run ONE existing command
(commandRequested): graphic.update for a title, effect.add / effect.enable / effect.update for its shadow, and
composition.update for a layer of a title in several parts (graphic.update cannot reach inside one). While a number
is dragged the panel only asks for a preview (previewRequested). A change the editor would refuse is not sent: the
panel says why in plain words and shows the project's values again.

The module also holds what the Type tool needs (canvas_tools.CanvasTools.typeRequested): typed_title builds the
title for words typed on the picture with the last text look, free_title_track finds the first free Video track
above the target, and typed_title_name names the clip.
"""

from __future__ import annotations

from copy import deepcopy
import math

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QColorDialog, QComboBox, QFontComboBox, QFormLayout, QFrame, QHBoxLayout, QLabel,
    QPushButton, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from effects import EFFECT_SPECS, Graphic, new_effect, validate_graphic
from hot_number import AngleDial, HotNumber, _DialFace, _wrapped
from properties_panel import DRAG_HINT, _alignment_icon, _Section, _TextBox
from ui_theme import COLORS

EMPTY_TEXT = "Select a title on the timeline to change its words and look here."
NOT_A_TITLE = ("The selected clip is not a title or a shape. Select a title on the timeline, or press T and click "
               "the Program monitor to type one.")
SEVERAL_TEXT = "Select one title to change it here."
NO_LAYERS_TEXT = "This title has no text or shape layers to change here."
LOCKED = "This track is locked. Unlock it before editing."
SHADOW_OFF = "Tick Shadow first; then its values can be changed."
TEMPLATE_HINT = ("This title was made from a template. If its template values are changed later, the changes made "
                 "here are replaced.")
TEXT_KINDS = ("text",)
SHAPE_KINDS = ("rectangle", "ellipse", "path")
DEFAULT_TITLE_MS = 5000  # Preferences "Default title length": how long a typed title lasts.
SECTIONS = (("layers", "Layers"), ("text", "Text"), ("appearance", "Appearance"), ("animation", "Animation"),
            ("transform", "Align and Transform"))
# The look a typed title copies from the last text title shown here (everything but the words and the box).
LOOK_FIELDS = ("font_family", "font_size", "bold", "italic", "underline", "alignment", "letter_spacing", "color",
               "stroke_color", "stroke_width", "background", "gradient_color", "gradient_angle")
SHADOW_DEFAULTS = EFFECT_SPECS["drop_shadow"]["defaults"]
SHADOW_RANGES = EFFECT_SPECS["drop_shadow"]["ranges"]

# name: (label, lowest, highest, decimals, suffix, step per pixel, reset value or None, tooltip)
NUMBERS = {
    "font_size": ("Size", 1, 1000, 0, " px", 1, 64, "The height of the letters, in pixels of the sequence."),
    "letter_spacing": ("Spacing", -100, 1000, 1, " px", 0.5, 0,
                       "Extra space between the letters, in pixels: minus pulls them closer together."),
    "stroke_width": ("Stroke width", 0, 200, 1, " px", 0.5, 0,
                     "How thick the outline around the letters or the shape is, in pixels. 0 is no outline."),
    "shadow_distance": ("Shadow distance", *SHADOW_RANGES["distance"], 0, " px", 1, SHADOW_DEFAULTS["distance"],
                        "How far the shadow falls from the picture, in pixels of the sequence."),
    "shadow_blur": ("Softness", *SHADOW_RANGES["blur"], 1, " px", 0.5, SHADOW_DEFAULTS["blur"],
                    "How soft the shadow's edge is: 0 is a sharp edge."),
    "shadow_opacity": ("Strength", 0, 100, 0, " %", 1, SHADOW_DEFAULTS["opacity"] * 100,
                       "How dark the shadow is: 100 % is solid black, 0 % cannot be seen."),
    "shadow_angle": ("Direction", *SHADOW_RANGES["angle"], 0, "°", 1, SHADOW_DEFAULTS["angle"],
                     "Which way the shadow falls: 0° is to the right, 90° straight down."),
    "gradient_angle": ("Gradient direction", -360, 360, 0, "°", 1, 90,
                       "The way the colour changes: 0° from left to right, 90° from top to bottom."),
    "reveal_cps": ("Typewriter", 0, 200, 1, " /s", 0.5, 0,
                   "The letters appear one by one, this many each second. 0 shows them all at once."),
    "x": ("X", -32768, 32768, 1, " px", 1, None, "The left edge of the title's box, in pixels from the frame's left."),
    "y": ("Y", -32768, 32768, 1, " px", 1, None, "The top edge of the title's box, in pixels from the frame's top."),
    "width": ("W", 1, 16384, 1, " px", 1, None,
              "The width of the title's box, in pixels. Longer lines wrap inside it."),
    "height": ("H", 1, 16384, 1, " px", 1, None,
               "The height of the title's box, in pixels. The lines sit in its middle."),
}
DIALS = ("shadow_angle", "gradient_angle")
SHADOW_NUMBERS = {"shadow_distance": ("distance", 1.0), "shadow_blur": ("blur", 1.0),
                  "shadow_opacity": ("opacity", 100.0), "shadow_angle": ("angle", 1.0)}
ALIGNMENTS = (("left", "Left"), ("center", "Centre"), ("right", "Right"))
STYLES = (("bold", "B", "Bold"), ("italic", "I", "Italic"), ("underline", "U", "Underline"))
# Where the six frame buttons put the box: (key, name, tooltip)
FRAME_ALIGN = (("left", "Left", "Put the title's box against the left edge of the frame."),
               ("hcenter", "Centre", "Put the title's box in the middle of the frame, left to right."),
               ("right", "Right", "Put the title's box against the right edge of the frame."),
               ("top", "Top", "Put the title's box against the top edge of the frame."),
               ("vcenter", "Middle", "Put the title's box in the middle of the frame, top to bottom."),
               ("bottom", "Bottom", "Put the title's box against the bottom edge of the frame."))
WORD_MOTIONS = (("Colour only", ""), ("Pop", "pop"), ("Bounce", "bounce"), ("Grow", "grow"))
# Appearance rows: (key, tick label, tooltip of the tick)
APPEARANCE = (
    ("fill", "Fill", "The colour inside the letters or the shape. Untick to leave a shape hollow (its outline only)."),
    ("stroke", "Stroke", "An outline around the letters or the shape: its colour and how thick it is."),
    ("background", "Background", "A solid box of colour behind the title, the size of its box."),
    ("shadow", "Shadow", "A soft black shadow under the title (the clip's Drop Shadow effect, made the first time "
                         "you tick it). Untick to switch it off; its values are kept."),
    ("gradient", "Gradient", "The fill changes from its colour to this one, in the direction of the dial."),
)
# The colour a row starts with when it is turned on for the first time.
FIRST_COLOURS = {"background": "#242830", "highlight_color": "#ffd23f"}
TEXT_FILL_TIP = "Letters are always filled. Hollow letters (the outline only) are planned with the other text extras."
SHADOW_COLOUR_TIP = "The shadow is black. A shadow in another colour is planned with the other text extras."


class _Refused(Exception):
    """A change the editor would refuse; its text is the plain sentence the panel shows."""


# ----- what the Type tool needs ---------------------------------------------------------------------------------
def default_look(project=None) -> Graphic:
    """The look of the first typed title, before any title was shown in the panel: white letters about 6 % of the
    frame's shorter side high (65 px in 1080p, landscape or vertical)."""
    shorter = min(project.width, project.height) if project is not None else 1080
    return Graphic(kind="text", text="", font_size=float(max(12, round(shorter * 0.06))), color="#ffffff")


def look_of(graphic: Graphic) -> Graphic:
    """A text graphic's look (LOOK_FIELDS) on an otherwise new text graphic: what the Type tool copies."""
    look = Graphic(kind="text", text="")
    for name in LOOK_FIELDS:
        setattr(look, name, deepcopy(getattr(graphic, name)))
    return look


def _natural_size(graphic: Graphic) -> tuple[float, float]:
    """The width and height the words need at this look, laid out as the renderer draws them, plus a little room
    for the outline and the letters' overhang."""
    pad = 2 * float(graphic.stroke_width) + float(graphic.font_size) * 0.25
    from PySide6.QtGui import QGuiApplication
    if QGuiApplication.instance() is None:  # No fonts without the application: a fair estimate instead.
        lines = graphic.text.split("\n") or [""]
        width = max(len(line) for line in lines) * float(graphic.font_size) * 0.6
        height = len(lines) * float(graphic.font_size) * 1.3
    else:
        from graphics_renderer import text_document
        probe = deepcopy(graphic)
        probe.width, probe.height = 16384.0, 1.0
        document, _top = text_document(probe)
        width, height = document.idealWidth(), document.size().height()
    return (min(16384.0, max(1.0, float(math.ceil(width + pad)))),
            min(16384.0, max(1.0, float(math.ceil(height + pad)))))


def typed_title(project, text: str, x: float, y: float, look: Graphic | None = None) -> Graphic:
    """The title for words typed on the Program monitor: ``text`` with its box's top-left corner at (x, y) in
    sequence pixels, the box just big enough for the words, in ``look`` (the last text look, TextPanel.last_look)
    or the default look. ValueError with a sentence when the words cannot make a title (too long, a null)."""
    base = look if look is not None else default_look(project)
    graphic = look_of(base)
    graphic.text = str(text)
    graphic.x = min(32768.0, max(-32768.0, round(float(x), 2)))
    graphic.y = min(32768.0, max(-32768.0, round(float(y), 2)))
    graphic.width, graphic.height = _natural_size(graphic)
    validate_graphic(graphic)
    return graphic


def typed_title_name(text: str) -> str:
    """The clip's name for a typed title: its first line, at most 40 characters."""
    line = next((part.strip() for part in str(text).splitlines() if part.strip()), "")
    line = " ".join(line.split())
    return (line[:39] + "…") if len(line) > 40 else (line or "Title")


def free_title_track(project, target_track_id: str, start_ms: int, end_ms: int) -> str:
    """The first Video track above the target track with room from ``start_ms`` to ``end_ms``: not locked, not
    hidden and not a caption track ("Captions..."). With a sound track or no track targeted, the search starts
    above the lowest Video track. "" when there is none: the window then adds a Video track (track.add), which goes
    on top."""
    tracks = project.tracks
    index = next((i for i, track in enumerate(tracks) if track.id == target_track_id), -1)
    if index < 0 or tracks[index].kind != "Video":
        index = next((i for i, track in enumerate(tracks) if track.kind == "Video"), len(tracks))
    for track in tracks[index + 1:]:
        if track.kind != "Video" or track.locked or track.hidden or track.name.startswith("Captions"):
            continue
        if not any(clip.track_id == track.id and clip.start_ms < end_ms and start_ms < clip.end_ms
                   for clip in project.clips):
            return track.id
    return ""


# ----- small widgets ----------------------------------------------------------------------------------------------
class _Swatch(QToolButton):
    """A small box of colour: click to choose another. An empty colour shows as a box with a red line across."""

    def __init__(self, name: str, tip: str, parent=None):
        super().__init__(parent)
        self._colour = ""
        self.setFixedSize(30, 22)
        self.setAccessibleName(f"{name} colour")
        self.setToolTip(tip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def show_colour(self, value: str) -> None:
        self._colour = value or ""
        self.update()

    def colour(self) -> str:
        return self._colour

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(2.5, 2.5, -2.5, -2.5)
        enabled = self.isEnabled()
        border = QColor(COLORS["accent"] if self.hasFocus() else COLORS["border_strong"])
        painter.setPen(QPen(border, 1))
        if self._colour:
            colour = QColor(self._colour)
            if not enabled:
                colour.setAlpha(110)
            painter.setBrush(colour)
            painter.drawRoundedRect(box, 3, 3)
        else:
            painter.setBrush(QColor(COLORS["base"]))
            painter.drawRoundedRect(box, 3, 3)
            painter.setPen(QPen(QColor(COLORS["danger"]), 1.5))
            painter.drawLine(box.bottomLeft() + QPointF(3, -3), box.topRight() + QPointF(-3, 3))


class _DirectionFace(_DialFace):
    """The dial of a DirectionDial: 0 points right and the angle turns clockwise, as the gradient and the shadow
    count it (90 is straight down)."""

    def angle_at(self, position: QPointF):
        angle = super().angle_at(position)
        return None if angle is None else _wrapped(angle - 90.0)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        enabled = self._dial.isEnabled()
        painter.setPen(QPen(QColor(COLORS["border_strong"] if enabled else COLORS["border"]), 1.5))
        painter.setBrush(QColor(COLORS["base"]))
        centre = QPointF(self.width() / 2, self.height() / 2)
        radius = self.SIZE / 2 - 2
        painter.drawEllipse(centre, radius, radius)
        if self._dial.is_mixed():
            return
        angle = math.radians(self._dial.value())
        tip = QPointF(centre.x() + math.cos(angle) * (radius - 2), centre.y() + math.sin(angle) * (radius - 2))
        painter.setPen(QPen(QColor(COLORS["accent_hover"] if enabled else COLORS["placeholder"]), 2))
        painter.drawLine(centre, tip)
        painter.setBrush(QColor(COLORS["accent_hover"] if enabled else COLORS["placeholder"]))
        painter.drawEllipse(tip, 2, 2)


class DirectionDial(AngleDial):
    """An AngleDial whose line points the way the gradient runs or the shadow falls (0 = right, 90 = down)."""

    def __init__(self, parent=None, **settings):
        super().__init__(parent, **settings)
        layout = self.layout()
        old = self.face
        layout.removeWidget(old)
        old.deleteLater()
        self.face = _DirectionFace(self)
        layout.insertWidget(0, self.face)


class _WheelGuard(QObject):
    """A list box changes with the mouse wheel only once it has been clicked: scrolling the panel past the font box
    never changes the font."""

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt API
        if event.type() == QEvent.Type.Wheel and not watched.hasFocus():
            event.ignore()
            return True
        return False


def _eye_icon(open_eye: bool) -> QIcon:
    """An eye (shown) or an eye with a line across (hidden): the picture on a layer's eye button."""
    pixmap = QPixmap(16, 16)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    colour = QColor(COLORS["text"] if open_eye else COLORS["placeholder"])
    painter.setPen(QPen(colour, 1.4))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(QRectF(1.5, 4.5, 13, 7))
    painter.setBrush(colour)
    painter.drawEllipse(QPointF(8, 8), 2, 2)
    if not open_eye:
        painter.setPen(QPen(QColor(COLORS["danger"]), 1.6))
        painter.drawLine(QPointF(2.5, 13.5), QPointF(13.5, 2.5))
    painter.end()
    return QIcon(pixmap)


def _frame_icon(where: str) -> QIcon:
    """A frame with a small box against one of its edges or in its middle: the picture on a frame align button."""
    pixmap = QPixmap(16, 16)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setPen(QPen(QColor(COLORS["muted"]), 1))
    painter.drawRect(0, 0, 15, 15)
    if where in ("left", "hcenter", "right"):  # a tall box at the left, the middle or the right
        box = ({"left": 2, "hcenter": 5, "right": 9}[where], 4, 5, 8)
    else:  # a wide box at the top, the middle or the bottom
        box = (3, {"top": 2, "vcenter": 5, "bottom": 9}[where], 10, 5)
    painter.fillRect(*box, QColor(COLORS["text"]))
    painter.end()
    return QIcon(pixmap)


# ----- the panel ------------------------------------------------------------------------------------------------
class TextPanel(QWidget):
    """The words and the look of one selected title; the window runs the commands it asks for."""
    commandRequested = Signal(str, object)   # command id, its arguments (a dict): ONE undo step
    commandsRequested = Signal(str, object)  # a name for the step, [(command id, arguments), ...]: ONE undo step
    previewRequested = Signal(object)        # [(command id, arguments), ...] while a number is dragged: show only

    def __init__(self, parent=None):
        super().__init__(parent)
        self.project = None
        self.clip_id = ""
        self.playhead_ms = 0
        self.fps = 30
        self._several = False        # more than one clip is selected
        self._child = None           # the inner project of a title in several parts, else None
        self._layer_id = ""          # the layer of that title being changed
        self._building = False
        self._fresh = True           # the selection changed: words still typed in the box belong to the title before
        self._open = {key: True for key, _title in SECTIONS}
        self._look: Graphic | None = None
        self._remembered: dict[str, object] = {}  # a row's value while it is ticked off, to bring back on the tick
        self.numbers: dict[str, HotNumber | AngleDial] = {}
        self.ticks: dict[str, QCheckBox] = {}
        self.swatches: dict[str, _Swatch] = {}
        self.style_buttons: dict[str, QToolButton] = {}
        self.align_buttons: dict[str, QToolButton] = {}
        self.frame_buttons: dict[str, QToolButton] = {}
        self.layer_rows: dict[str, tuple[QToolButton, QPushButton]] = {}  # layer id: (its eye, its name)
        self._wheel_guard = _WheelGuard(self)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(6, 8, 6, 8)
        layout.setSpacing(6)
        self.empty_label = QLabel(EMPTY_TEXT)
        self.empty_label.setProperty("role", "hint")
        self.empty_label.setWordWrap(True)
        layout.addWidget(self.empty_label)
        self.title_label = QLabel("")
        self.title_label.setProperty("role", "section")
        self.title_label.setWordWrap(True)
        layout.addWidget(self.title_label)
        self.message_label = QLabel("")
        self.message_label.setWordWrap(True)
        self.message_label.setStyleSheet(f"color: {COLORS['warning']};")
        self.message_label.setAccessibleName("Why the change was not made")
        self.message_label.hide()
        layout.addWidget(self.message_label)
        self.sections: dict[str, _Section] = {}
        for key, title in SECTIONS:
            self.sections[key] = _Section(key, title, self._open[key], self._section_toggled)
            self.sections[key].form.setContentsMargins(6, 0, 0, 6)  # A narrow column: less indent than Properties.
            self.sections[key].form.setHorizontalSpacing(6)
            layout.addWidget(self.sections[key])
        layout.addStretch(1)
        self.scroll.setWidget(content)
        outer.addWidget(self.scroll)
        self._build_layers()
        self._build_text()
        self._build_appearance()
        self._build_animation()
        self._build_transform()
        self._line_up_labels()
        self._sync()

    # ----- building
    def _number(self, name: str) -> HotNumber | AngleDial:
        label, low, high, decimals, suffix, step, default, tip = NUMBERS[name]
        widget = DirectionDial() if name in DIALS else HotNumber()
        widget.set_range(low, high)
        widget.set_decimals(decimals)
        widget.set_suffix(suffix)
        widget.set_step(step)
        if default is not None:
            widget.set_default(default)
            widget.set_value(default)
        hint = (f"Turn the dial, or drag the number beside it (Shift on the dial: steps of 15°); click the "
                f"number to type; the arrow puts {default:g}° back." if name in DIALS else DRAG_HINT)
        widget.setToolTip(f"{tip} {hint}")
        widget.setAccessibleName(label)
        widget.committed.connect(lambda value, name=name: self._number_committed(name, value))
        widget.valueChanged.connect(lambda value, name=name: self._number_dragged(name, value))
        widget.refused.connect(self._say)
        self.numbers[name] = widget
        return widget

    @staticmethod
    def _row(*widgets, stretch_last=False) -> QWidget:
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(4)
        for widget in widgets:
            line.addWidget(widget, 0 if isinstance(widget, (_Swatch, QToolButton)) else 1)
        if stretch_last:
            line.addStretch(1)
        return row

    def _line_up_labels(self) -> None:
        """One label column for every section, so the fields of all sections start at the same place."""
        labels = []
        for section in self.sections.values():
            for row in range(section.form.rowCount()):
                item = section.form.itemAt(row, QFormLayout.ItemRole.LabelRole)
                if item is not None and item.widget() is not None:
                    labels.append(item.widget())
        width = max(label.sizeHint().width() for label in labels)
        for label in labels:
            label.setMinimumWidth(width)

    def _build_layers(self) -> None:
        form = self.sections["layers"].form
        self.layer_box = QWidget()
        self.layer_list = QVBoxLayout(self.layer_box)
        self.layer_list.setContentsMargins(0, 0, 0, 0)
        self.layer_list.setSpacing(1)
        self.layer_group = QButtonGroup(self)
        self.layer_group.setExclusive(True)
        form.addRow(self.layer_box)
        self.template_label = QLabel(TEMPLATE_HINT)
        self.template_label.setProperty("role", "hint")
        self.template_label.setWordWrap(True)
        form.addRow(self.template_label)

    def _build_text(self) -> None:
        form = self.sections["text"].form
        self.text_edit = _TextBox()
        self.text_edit.setAccessibleName("Title text")
        self.text_edit.setPlaceholderText("Type the title here")
        self.text_edit.setToolTip("The words of the title. Press Ctrl+Enter or click elsewhere to apply them; Esc "
                                  "puts the old words back. Urdu, Hindi and Arabic are written as typed.")
        self.text_edit.setMaximumHeight(72)
        self.text_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.text_edit.committed.connect(self._text_finished)
        form.addRow("Text", self.text_edit)
        self.font_combo = QFontComboBox()
        self.font_combo.setAccessibleName("Font")
        self.font_combo.setToolTip("The font of the letters. Fonts that can write Urdu or Hindi show those letters; "
                                   "a missing font is replaced when the title is drawn.")
        self.font_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.font_combo.setMinimumContentsLength(5)
        self.font_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.font_combo.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.font_combo.installEventFilter(self._wheel_guard)
        self.font_combo.activated.connect(self._font_chosen)
        form.addRow("Font", self.font_combo)
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(2)
        row.setStyleSheet(f"QToolButton:checked {{ background: {COLORS['accent']}; border-radius: 3px; }}")
        for name, glyph, label in STYLES:
            button = QToolButton()
            button.setText(glyph)
            font = button.font()
            font.setBold(name == "bold")
            font.setItalic(name == "italic")
            font.setUnderline(name == "underline")
            button.setFont(font)
            button.setCheckable(True)
            button.setFixedWidth(28)
            button.setAccessibleName(label)
            button.setToolTip(f"{label} letters. Click again to turn it off.")
            button.clicked.connect(lambda checked, name=name: self._change(f"{name.title()} text", {name: checked}))
            self.style_buttons[name] = button
            line.addWidget(button)
        line.addStretch(1)
        self.style_row = row
        form.addRow("Style", row)
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(2)
        row.setStyleSheet(f"QToolButton:checked {{ background: {COLORS['accent']}; border-radius: 3px; }}")
        self.align_group = QButtonGroup(self)
        for value, label in ALIGNMENTS:
            button = QToolButton()
            button.setText(label)
            button.setIcon(_alignment_icon(value))
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            button.setCheckable(True)
            button.setAccessibleName(f"Lines {label.lower()}")
            button.setToolTip(f"Line the text up on the {label.lower()} of its box.")
            button.clicked.connect(lambda _checked=False, value=value: self._change("Alignment", {"alignment": value}))
            self.align_group.addButton(button)
            self.align_buttons[value] = button
            line.addWidget(button)
        line.addStretch(1)
        self.lines_row = row
        form.addRow("Lines", row)
        form.addRow("Size", self._number("font_size"))
        form.addRow("Spacing", self._number("letter_spacing"))

    def _tick(self, key: str, label: str, tip: str) -> QCheckBox:
        tick = QCheckBox(label)
        tick.setAccessibleName(f"{label} on")
        tick.setToolTip(tip)
        tick.clicked.connect(lambda checked, key=key: self._ticked(key, checked))
        self.ticks[key] = tick
        return tick

    def _swatch(self, key: str, field: str, name: str, tip: str) -> _Swatch:
        swatch = _Swatch(name, tip)
        swatch.clicked.connect(lambda _checked=False, key=key, field=field: self._pick_colour(key, field))
        self.swatches[key] = swatch
        return swatch

    def _build_appearance(self) -> None:
        form = self.sections["appearance"].form
        tips = {"fill": "The colour of the letters or the shape. Click to choose another.",
                "stroke": "The outline's colour. Click to choose another; it turns the outline on.",
                "background": "The colour of the box behind the title. Click to choose another; it turns it on.",
                "shadow": SHADOW_COLOUR_TIP,
                "gradient": "The colour the fill changes to. Click to choose another; it turns the gradient on."}
        fields = {"fill": "color", "stroke": "stroke_color", "background": "background", "shadow": "",
                  "gradient": "gradient_color"}
        values = {"stroke": "stroke_width", "shadow": "shadow_distance", "gradient": "gradient_angle"}
        self.appearance_rows: dict[str, QWidget] = {}
        self.shadow_rows = {}
        for key, label, tip in APPEARANCE:
            tick = self._tick(key, label, tip)
            swatch = self._swatch(key, fields[key], label, tips[key])
            widgets = [swatch] + ([self._number(values[key])] if key in values else [])
            row = self._row(*widgets, stretch_last=key not in values)
            self.appearance_rows[key] = row
            form.addRow(tick, row)
            if key != "shadow":
                continue
            for name in ("shadow_blur", "shadow_opacity", "shadow_angle"):  # Right under the Shadow tick.
                detail = QLabel(NUMBERS[name][0])
                detail.setContentsMargins(18, 0, 0, 0)  # Indented: these belong to the shadow.
                widget = self._number(name)
                self.shadow_rows[name] = widget
                form.addRow(detail, widget)
        self.swatches["shadow"].show_colour("#000000")
        self.swatches["shadow"].setEnabled(False)

    def _build_animation(self) -> None:
        form = self.sections["animation"].form
        form.addRow("Typewriter", self._number("reveal_cps"))
        tick = self._tick("highlight", "Highlight",
                          "Captions: the word being said is drawn in this colour (karaoke style), so viewers can "
                          "follow the speaker.")
        swatch = self._swatch("highlight", "highlight_color", "Highlight",
                              "The colour of the word being said. Click to choose another; it turns it on.")
        form.addRow(tick, self._row(swatch, stretch_last=True))
        self.motion_combo = QComboBox()
        for label, value in WORD_MOTIONS:
            self.motion_combo.addItem(label, value)
        self.motion_combo.setAccessibleName("Word motion")
        self.motion_combo.setToolTip("How the word being said moves: Pop grows and settles, Bounce rises and settles, "
                                     "Grow stays larger. It needs Highlight ticked.")
        self.motion_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.motion_combo.setMinimumContentsLength(6)
        self.motion_combo.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.motion_combo.installEventFilter(self._wheel_guard)
        self.motion_combo.activated.connect(
            lambda index: self._change("Word motion", {"highlight_animation": self.motion_combo.itemData(index)}))
        form.addRow("Word motion", self.motion_combo)

    def _build_transform(self) -> None:
        form = self.sections["transform"].form
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(2)
        for index, (key, name, tip) in enumerate(FRAME_ALIGN):
            if index == 3:
                line.addSpacing(6)
            button = QToolButton()
            button.setText(name)
            button.setIcon(_frame_icon(key))
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            button.setAccessibleName(f"Align {name.lower()} of the frame")
            button.setToolTip(tip)
            button.clicked.connect(lambda _checked=False, key=key: self._align_to_frame(key))
            self.frame_buttons[key] = button
            line.addWidget(button)
        line.addStretch(1)
        row.setAccessibleName("Align to the frame")
        form.addRow(row)  # Across both columns: the six buttons need the room, their pictures say what they do.
        form.addRow("Position", self._row(self._number("x"), self._number("y")))
        form.addRow("Box", self._row(self._number("width"), self._number("height")))

    # ----- the context
    @staticmethod
    def can_edit(project, clip_ids) -> bool:
        """True when the selection is one title or shape, or one title in several parts with a text or shape
        layer: what the window opens this panel for."""
        if isinstance(clip_ids, str):
            clip_ids = [clip_ids] if clip_ids else []
        ids = list(dict.fromkeys(clip_ids or ()))
        if project is None or len(ids) != 1:
            return False
        clip = next((item for item in project.clips if item.id == ids[0]), None)
        if clip is None or clip.is_group:
            return False
        source = project.source(clip.source_id)
        graphic = source.graphic if source.media_type == "Graphic" else None
        if graphic is None:
            return False
        if graphic.kind == "composition":
            try:
                return bool(_layers(_inner_project(graphic)))
            except ValueError:
                return False
        return graphic.kind in TEXT_KINDS + SHAPE_KINDS

    def set_context(self, project, clip_ids, playhead_ms: int = 0, fps=None) -> None:
        """Show the title ``clip_ids`` (a list of ids, or one id; empty = nothing selected) of ``project``. The
        playhead and the sequence rate are kept for the window; the title's look does not change over time."""
        if isinstance(clip_ids, str):
            clip_ids = [clip_ids] if clip_ids else []
        known = {clip.id for clip in project.clips} if project is not None else set()
        ids = [clip_id for clip_id in dict.fromkeys(clip_ids or ()) if clip_id in known]
        clip_id = ids[0] if len(ids) == 1 else ""
        if clip_id != self.clip_id:
            self._say("")
            self._fresh = True
            self._layer_id = ""
        self.project, self.clip_id = project, clip_id
        self._several = len(ids) > 1
        self.playhead_ms = int(playhead_ms)
        if fps is not None:
            self.fps = fps
        self._child = None
        graphic = self._clip_graphic()
        if graphic is not None and graphic.kind == "composition":
            try:
                self._child = _inner_project(graphic)
            except ValueError:
                self._child = None
            layers = _layers(self._child) if self._child is not None else []
            if self._layer_id not in {clip.id for clip, _source in layers}:
                texts = [clip.id for clip, source in layers if source.graphic.kind in TEXT_KINDS]
                self._layer_id = (texts or [clip.id for clip, _source in layers] or [""])[0]
        target = self._target()
        if target is not None and target[0].kind in TEXT_KINDS:
            self._look = look_of(target[0])
        self._sync()

    def update_playhead(self, playhead_ms: int) -> None:
        """The playhead moved. Nothing shown here changes with time; it is only kept."""
        self.playhead_ms = int(playhead_ms)

    def select_layer(self, layer_id: str) -> None:
        """Change this layer of the title in several parts (its id in the inner project)."""
        if self._child is None or layer_id not in {clip.id for clip, _source in _layers(self._child)}:
            return
        if layer_id != self._layer_id:
            self._layer_id = layer_id
            self._fresh = True
            self._say("")
        target = self._target()
        if target is not None and target[0].kind in TEXT_KINDS:
            self._look = look_of(target[0])
        self._sync()

    def layer_id(self) -> str:
        """The layer being changed ("" when the title is not in several parts)."""
        return self._layer_id if self._child is not None else ""

    def layers(self) -> list[tuple[str, str, bool]]:
        """The layers listed, top first: (layer id, name, shown)."""
        if self._child is None:
            return []
        return [(clip.id, clip.label or source.name, clip.enabled) for clip, source in _layers(self._child)]

    def last_look(self) -> Graphic:
        """The look of the last text title shown here (the default look before any): what the Type tool uses."""
        return deepcopy(self._look) if self._look is not None else default_look(self.project)

    def set_last_look(self, graphic: Graphic | None) -> None:
        """Bring back a look kept from an earlier session (None forgets it)."""
        self._look = look_of(graphic) if graphic is not None else None

    def section_states(self) -> dict[str, bool]:
        """Which sections are open (to keep with the workspace)."""
        return dict(self._open)

    def restore_section_states(self, states: dict) -> None:
        for key, opened in dict(states or {}).items():
            if key in self.sections:
                self.sections[key].set_open(bool(opened))

    def reveal_section(self, key: str) -> None:
        """Open a section and scroll to it."""
        self.sections[key].set_open(True)
        self.scroll.ensureWidgetVisible(self.sections[key])

    def focus_text(self) -> None:
        """Put the cursor in the words, all selected (a title just typed or double-clicked)."""
        if self.sections["text"].isVisibleTo(self):
            self.reveal_section("text")
            self.text_edit.setFocus(Qt.FocusReason.OtherFocusReason)
            self.text_edit.selectAll()

    def message(self) -> str:
        """The sentence saying why the last change was not made ("" when it was)."""
        return self.message_label.text()

    def _section_toggled(self, key: str, opened: bool) -> None:
        self._open[key] = opened

    def _say(self, text: str) -> None:
        self.message_label.setText(text)
        self.message_label.setVisible(bool(text))

    def _clip(self):
        if self.project is None or not self.clip_id:
            return None
        return next((clip for clip in self.project.clips if clip.id == self.clip_id), None)

    def _clip_graphic(self):
        clip = self._clip()
        if clip is None or clip.is_group:
            return None
        source = self.project.source(clip.source_id)
        return source.graphic if source.media_type == "Graphic" else None

    def _target(self):
        """(graphic, effects, (frame width, frame height)) of what the panel changes, or None."""
        clip = self._clip()
        graphic = self._clip_graphic()
        if graphic is None:
            return None
        if graphic.kind == "composition":
            if self._child is None or not self._layer_id:
                return None
            layer = next((item for item in self._child.clips if item.id == self._layer_id), None)
            if layer is None:
                return None
            return (self._child.source(layer.source_id).graphic, layer.effects,
                    (self._child.width, self._child.height))
        if graphic.kind not in TEXT_KINDS + SHAPE_KINDS:
            return None
        return graphic, clip.effects, (self.project.width, self.project.height)

    # ----- showing values
    def _sync(self) -> None:
        self._building = True
        try:
            target = self._target()
            clip = self._clip()
            graphic = self._clip_graphic()
            composition = graphic is not None and graphic.kind == "composition"
            if target is None:
                if self._several:
                    sentence = SEVERAL_TEXT
                elif clip is None:
                    sentence = EMPTY_TEXT
                elif composition:
                    sentence = NO_LAYERS_TEXT
                else:
                    sentence = NOT_A_TITLE
                self.empty_label.setText(sentence)
                self.empty_label.show()
                self.title_label.hide()
                for section in self.sections.values():
                    section.hide()
                self._clear_layer_rows()
                return
            self.empty_label.hide()
            shown, _effects, _frame = target
            name = clip.label or self.project.source(clip.source_id).name
            if composition:
                layer_name = next((label for layer_id, label, _on in self.layers() if layer_id == self._layer_id), "")
                name = f"{name}: {layer_name}"
            self.title_label.setText(name)
            self.title_label.show()
            is_text = shown.kind in TEXT_KINDS
            self.sections["layers"].setVisible(composition)
            self.sections["text"].setVisible(is_text)
            self.sections["appearance"].show()
            self.sections["animation"].setVisible(is_text)
            self.sections["transform"].show()
            if composition:
                self._sync_layers(graphic)
            else:
                self._clear_layer_rows()
            if is_text:
                self._sync_text(shown)
            self._sync_appearance(target)
            self._sync_transform(shown)
        finally:
            self._fresh = False
            self._building = False

    def _clear_layer_rows(self) -> None:
        for eye, button in self.layer_rows.values():
            self.layer_group.removeButton(button)
            row = eye.parentWidget()
            self.layer_list.removeWidget(row)
            row.hide()
            row.deleteLater()  # Later: the row's own eye may be the button that asked for this change.
        self.layer_rows = {}

    def _sync_layers(self, graphic) -> None:
        self._clear_layer_rows()
        for layer_id, name, shown in self.layers():
            row = QWidget(self.layer_box)
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(2)
            eye = QToolButton()
            eye.setCheckable(True)
            eye.setChecked(shown)
            eye.setAutoRaise(True)
            eye.setIcon(_eye_icon(shown))
            eye.setAccessibleName(f"Show {name}")
            eye.setToolTip(f"{'Hide' if shown else 'Show'} the layer {name} in the title.")
            eye.clicked.connect(lambda checked, layer_id=layer_id: self._layer_shown(layer_id, checked))
            button = QPushButton()  # A push button, as its text can sit on the left.
            button.setCheckable(True)
            button.setFlat(True)
            button.setChecked(layer_id == self._layer_id)
            button.setText(button.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, 200))
            button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            button.setStyleSheet(f"QPushButton {{ text-align: left; padding: 2px 6px; border: none; }} "
                                 f"QPushButton:checked {{ background: {COLORS['accent']}; border-radius: 3px; }}")
            button.setAccessibleName(f"Layer {name}")
            button.setToolTip(f"Change the layer {name}.")
            button.clicked.connect(lambda _checked=False, layer_id=layer_id: self.select_layer(layer_id))
            self.layer_group.addButton(button)
            line.addWidget(eye)
            line.addWidget(button, 1)
            self.layer_list.addWidget(row)
            self.layer_rows[layer_id] = (eye, button)
        self.sections["layers"].form.setRowVisible(self.template_label, graphic.template is not None)

    def _sync_text(self, graphic) -> None:
        if self._fresh or not self.text_edit.hasFocus():  # Never wipe words being typed for this title.
            self.text_edit.show_text(graphic.text)
        self.font_combo.setCurrentFont(QFont(graphic.font_family))
        for name, button in self.style_buttons.items():
            button.setChecked(bool(getattr(graphic, name)))
        for value, button in self.align_buttons.items():
            button.setChecked(value == graphic.alignment)
        self.numbers["font_size"].set_value(float(graphic.font_size))
        self.numbers["letter_spacing"].set_value(float(graphic.letter_spacing))
        self.numbers["reveal_cps"].set_value(float(graphic.reveal_cps))
        self.ticks["highlight"].setChecked(bool(graphic.highlight_color))
        self.swatches["highlight"].show_colour(graphic.highlight_color or self._first_colour("highlight_color"))
        self.motion_combo.setCurrentIndex(max(0, self.motion_combo.findData(graphic.highlight_animation)))
        self.motion_combo.setEnabled(bool(graphic.highlight_color))

    def _first_colour(self, field: str, graphic=None) -> str:
        """The colour a row turns on with: the one it had before it was ticked off, or a first colour."""
        remembered = self._remembered.get(field)
        if remembered:
            return str(remembered)
        if field == "gradient_color" and graphic is not None:
            fill = QColor(graphic.color)
            return fill.darker(300).name() if fill.lightness() >= 128 else "#ffffff"
        return FIRST_COLOURS.get(field, "#000000")

    def _sync_appearance(self, target) -> None:
        graphic, effects, _frame = target
        is_text = graphic.kind in TEXT_KINDS
        self.ticks["fill"].setChecked(True if is_text else bool(graphic.fill_enabled))
        self.ticks["fill"].setEnabled(not is_text)
        self.ticks["fill"].setToolTip(TEXT_FILL_TIP if is_text else APPEARANCE[0][2])
        self.swatches["fill"].show_colour(graphic.color)
        self.ticks["stroke"].setChecked(graphic.stroke_width > 0)
        self.swatches["stroke"].show_colour(graphic.stroke_color)
        self.numbers["stroke_width"].set_value(float(graphic.stroke_width))
        self.ticks["background"].setChecked(bool(graphic.background))
        self.swatches["background"].show_colour(graphic.background or self._first_colour("background"))
        effect = _shadow(effects)
        shadow_on = effect is not None and effect.enabled
        self.ticks["shadow"].setChecked(shadow_on)
        values = {**SHADOW_DEFAULTS, **(effect.params if effect is not None else {})}
        for name, (parameter, factor) in SHADOW_NUMBERS.items():
            self.numbers[name].set_value(float(values[parameter]) * factor)
            self.numbers[name].setEnabled(shadow_on)
        form = self.sections["appearance"].form
        for widget in self.shadow_rows.values():
            form.setRowVisible(widget, shadow_on)
        self.ticks["gradient"].setChecked(bool(graphic.gradient_color))
        self.swatches["gradient"].show_colour(graphic.gradient_color or self._first_colour("gradient_color", graphic))
        self.numbers["gradient_angle"].set_value(float(graphic.gradient_angle))
        self.numbers["gradient_angle"].setEnabled(bool(graphic.gradient_color))

    def _sync_transform(self, graphic) -> None:
        for name in ("x", "y", "width", "height"):
            self.numbers[name].set_value(float(getattr(graphic, name)))

    # ----- changes: each becomes one command
    def _run(self, build, label: str, *, preview: bool = False) -> None:
        if self._target() is None:
            return
        try:
            commands = build()
        except (_Refused, ValueError) as refusal:
            if preview:
                return
            self._say(str(refusal))
            self._fresh = True
            self._sync()  # Every field, the one changed too, shows the project's value again.
            return
        if preview:
            if commands:
                self.previewRequested.emit(commands)
            return
        self._say("")
        if len(commands) == 1:
            self.commandRequested.emit(commands[0][0], commands[0][1])
        elif commands:
            self.commandsRequested.emit(label, commands)

    def _change(self, label: str, values: dict, *, preview: bool = False) -> None:
        if not self._building:
            self._run(lambda: self._graphic_commands(values), label, preview=preview)

    def _check_unlocked(self, layer_id: str = "") -> None:
        clip = self._clip()
        if self.project.track(clip.track_id).locked:
            raise _Refused(LOCKED)
        if clip.parent_id:
            from layer_groups import ancestors
            if any(self.project.track(parent.track_id).locked for parent in ancestors(self.project, clip)):
                raise _Refused("A parent group track is locked. Unlock it before editing its children.")
        if self._child is not None:
            layer = self._child.clip(layer_id or self._layer_id)
            if self._child.track(layer.track_id).locked:
                raise _Refused("This layer's track inside the title is locked. Unlock it there before editing.")

    def _graphic_commands(self, values: dict) -> list:
        graphic, _effects, _frame = self._target()
        values = dict(values)
        if "text" in values and graphic.word_times and len(graphic.word_times) != len(str(values["text"]).split()):
            values["word_times"] = []  # Other words: they share the caption's time evenly until timed again.
        if all(getattr(graphic, name) == value for name, value in values.items()):
            return []
        self._check_unlocked()
        changed = deepcopy(graphic)
        for name, value in values.items():
            setattr(changed, name, value)
        validate_graphic(changed)
        if self._child is None:
            return [("graphic.update", {"clip_id": self.clip_id, "graphic": changed})]

        def change(child, layer):
            source = child.source(layer.source_id)
            if any(other.id != layer.id and other.source_id == source.id for other in child.clips):
                from project import new_id
                source = deepcopy(source)
                source.id = new_id()
                layer.source_id = source.id
                child.sources.append(source)
            source.graphic = changed
        return [self._composition_command(change)]

    def _composition_command(self, change, layer_id: str = "") -> tuple[str, dict]:
        """composition.update with the inner project changed by ``change(child, layer)`` (the layer being changed,
        or ``layer_id``)."""
        from project import Project
        clip = self._clip()
        source = self.project.source(clip.source_id)
        child = Project.from_dict(deepcopy(source.graphic.composition))
        change(child, child.clip(layer_id or self._layer_id))
        child.validate()
        return "composition.update", {"source_id": source.id, "child": child}

    def _text_finished(self, text: str) -> None:
        if not self._building:
            self._run(lambda: self._graphic_commands({"text": text}), "Title text")

    def _font_chosen(self, index: int) -> None:
        family = self.font_combo.itemText(index) or self.font_combo.currentFont().family()
        if family:
            self._change("Font", {"font_family": family})

    def _number_committed(self, name: str, value) -> None:
        if self._building:
            return
        if name in SHADOW_NUMBERS:
            self._run(lambda: self._shadow_value_commands(name, float(value)), "Shadow")
            return
        if name == "stroke_width" and value > 0:
            self._remembered.pop("stroke_width", None)
        self._run(lambda: self._graphic_commands({name: float(round(value, 2))}), NUMBERS[name][0])

    def _number_dragged(self, name: str, value) -> None:
        """While a number is dragged nothing is changed: the window is only asked for a preview."""
        if self._building:
            return
        if name in SHADOW_NUMBERS:
            self._run(lambda: self._shadow_value_commands(name, float(value)), "Shadow", preview=True)
        else:
            self._run(lambda: self._graphic_commands({name: float(round(value, 2))}), NUMBERS[name][0],
                      preview=True)

    def _ticked(self, key: str, on: bool) -> None:
        if self._building or self._target() is None:
            return
        graphic = self._target()[0]
        if key == "shadow":
            self._run(lambda: self._shadow_toggle_commands(on), "Shadow")
            return
        if key == "fill":
            values = {"fill_enabled": bool(on)}
        elif key == "stroke":
            if on:
                width = self._remembered.get("stroke_width") or max(1.0, round(float(graphic.font_size) / 16, 1))
                values = {"stroke_width": float(width)}
            else:
                self._remembered["stroke_width"] = graphic.stroke_width
                values = {"stroke_width": 0.0}
        else:
            field = {"background": "background", "gradient": "gradient_color", "highlight": "highlight_color"}[key]
            if on:
                values = {field: self._first_colour(field, graphic)}
            else:
                self._remembered[field] = getattr(graphic, field)
                values = {field: ""}
        self._change(dict(APPEARANCE_LABELS).get(key, "Highlight"), values)

    def _pick_colour(self, key: str, field: str) -> None:
        target = self._target()
        if target is None or not field:
            return
        graphic = target[0]
        current = getattr(graphic, field) or self.swatches[key].colour() or "#ffffff"
        label = dict(APPEARANCE_LABELS).get(key, "Highlight")
        colour = QColorDialog.getColor(QColor(current), self, f"{label} colour")
        if not colour.isValid():
            return
        values = {field: colour.name()}
        if key == "stroke" and graphic.stroke_width <= 0:  # Choosing the outline's colour turns the outline on.
            values["stroke_width"] = float(self._remembered.get("stroke_width")
                                           or max(1.0, round(float(graphic.font_size) / 16, 1)))
        self._change(f"{label} colour", values)

    def _shadow_toggle_commands(self, on: bool) -> list:
        _graphic, effects, _frame = self._target()
        effect = _shadow(effects)
        if bool(on) == (effect is not None and effect.enabled):
            return []
        self._check_unlocked()
        if self._child is None:
            if effect is None:
                return [("effect.add", {"clip_id": self.clip_id, "kind": "drop_shadow"})]
            return [("effect.enable", {"clip_id": self.clip_id, "effect_id": effect.id, "enabled": bool(on)})]

        def change(_child, layer):
            found = _shadow(layer.effects)
            if found is None:
                layer.effects.append(new_effect("drop_shadow"))
            else:
                found.enabled = bool(on)
        return [self._composition_command(change)]

    def _shadow_value_commands(self, name: str, shown: float) -> list:
        _graphic, effects, _frame = self._target()
        effect = _shadow(effects)
        if effect is None or not effect.enabled:
            raise _Refused(SHADOW_OFF)
        parameter, factor = SHADOW_NUMBERS[name]
        low, high = SHADOW_RANGES[parameter]
        value = min(high, max(low, round(shown / factor, 4)))
        if abs(float(effect.params.get(parameter, SHADOW_DEFAULTS[parameter])) - value) < 1e-9:
            return []
        self._check_unlocked()
        if self._child is None:
            return [("effect.update", {"clip_id": self.clip_id, "effect_id": effect.id, "params": {parameter: value}})]
        effect_id = effect.id

        def change(_child, layer):
            next(item for item in layer.effects if item.id == effect_id).params[parameter] = value
        return [self._composition_command(change)]

    def _align_to_frame(self, key: str) -> None:
        target = self._target()
        if target is None or self._building:
            return
        graphic, _effects, (width, height) = target
        values = {"left": {"x": 0.0}, "hcenter": {"x": round((width - graphic.width) / 2, 2)},
                  "right": {"x": round(width - graphic.width, 2)}, "top": {"y": 0.0},
                  "vcenter": {"y": round((height - graphic.height) / 2, 2)},
                  "bottom": {"y": round(height - graphic.height, 2)}}[key]
        name = dict((item[0], item[1]) for item in FRAME_ALIGN)[key]
        self._change(f"Align {name.lower()}", {field: float(value) for field, value in values.items()})

    def _layer_shown(self, layer_id: str, shown: bool) -> None:
        if self._building or self._child is None:
            return

        def build():
            if self._child.clip(layer_id).enabled == bool(shown):
                return []
            self._check_unlocked(layer_id)

            def change(_child, inner):
                inner.enabled = bool(shown)
            return [self._composition_command(change, layer_id)]
        self._run(build, "Show layer" if shown else "Hide layer")


APPEARANCE_LABELS = tuple((key, label) for key, label, _tip in APPEARANCE)


def _shadow(effects):
    """The clip's first Drop Shadow effect (on or off), or None."""
    return next((effect for effect in effects if effect.kind == "drop_shadow"), None)


def _inner_project(graphic):
    from composition_data import checked_project
    return checked_project(deepcopy(graphic.composition))


def _layers(child) -> list:
    """The text and shape layers of a title in several parts, the top one first: [(clip, source), ...]."""
    if child is None:
        return []
    order = {track.id: index for index, track in enumerate(child.tracks)}
    found = []
    for clip in child.clips:
        if clip.is_group:
            continue
        source = child.source(clip.source_id)
        if source.media_type == "Graphic" and source.graphic is not None and \
                source.graphic.kind in TEXT_KINDS + SHAPE_KINDS:
            found.append((clip, source))
    return sorted(found, key=lambda pair: (-order.get(pair[0].track_id, 0), pair[0].start_ms))


__all__ = ["TextPanel", "DirectionDial", "EMPTY_TEXT", "NOT_A_TITLE", "SEVERAL_TEXT", "NO_LAYERS_TEXT", "LOCKED",
           "SHADOW_OFF", "SECTIONS", "LOOK_FIELDS", "DEFAULT_TITLE_MS", "default_look", "look_of", "typed_title",
           "typed_title_name", "free_title_track"]
