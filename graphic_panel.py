"""Inspector section for editable titles and shapes: every property live, no dialog.

Owner request (5 Nov 2026): text needs a proper side panel with sliders for
position and size, applied as you change them, like Premiere's Essential
Graphics. Each control edits a working copy of the clip's Graphic; a commit
timer turns the change into ONE Editor.update_graphic call (one undo step).
Slider drags preview through the scratch path and commit on release. The
old dialog stays reachable for the rare things (vector path nodes).
"""

from copy import deepcopy

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFontComboBox, QGridLayout, QHBoxLayout, QLabel,
    QPushButton, QSlider, QTextEdit, QToolButton, QVBoxLayout, QWidget,
)

from effects import Graphic, validate_graphic

GRAPHIC_KINDS = ("text", "rectangle", "ellipse", "path", "noise", "particles")
NOISE_FIELDS = ("noise_scale", "noise_octaves", "noise_seed", "noise_speed", "noise_evolution")
PARTICLE_FIELDS = ("particle_count", "particle_size", "particle_speed", "particle_gravity", "particle_spread",
                   "particle_life", "particle_seed")
WHOLE_NUMBER_FIELDS = ("noise_octaves", "noise_seed", "particle_count", "particle_seed")
# name: (label, spin low, spin high, slider low, slider high, decimals, suffix); None = sequence size.
NUMBERS = {
    "font_size": ("Size", 1, 1000, 8, 300, 0, " px"),
    "noise_scale": ("Noise size", 4, 4096, 8, 600, 0, " px"),
    "noise_octaves": ("Noise detail", 1, 8, 1, 8, 0, ""),
    "noise_seed": ("Noise seed", 0, 1_000_000_000, 0, 1000, 0, ""),
    "noise_speed": ("Noise drift", -4096, 4096, -300, 300, 0, " px/s"),
    "noise_evolution": ("Noise boil", 0, 20, 0, 4, 2, " /s"),
    "particle_count": ("Particles", 1, 5000, 1, 1000, 0, ""),
    "particle_size": ("Particle size", 0.5, 512, 1, 60, 1, " px"),
    "particle_speed": ("Particle speed", -4096, 4096, -600, 600, 0, " px/s"),
    "particle_gravity": ("Gravity", -4096, 4096, -600, 600, 0, " px/s²"),
    "particle_spread": ("Spread", 0, 1, 0, 1, 2, ""),
    "particle_life": ("Particle life", 0.1, 60, 0.5, 12, 1, " s"),
    "particle_seed": ("Particle seed", 0, 1_000_000_000, 0, 1000, 0, ""),
    "x": ("X", -7680, 15360, 0, None, 0, " px"),
    "y": ("Y", -7680, 15360, 0, None, 0, " px"),
    "width": ("Width", 1, 16384, 10, None, 0, " px"),
    "height": ("Height", 1, 16384, 10, None, 0, " px"),
    "letter_spacing": ("Tracking", -100, 1000, -20, 100, 1, " px"),
    "stroke_width": ("Outline", 0, 200, 0, 40, 1, " px"),
    "gradient_angle": ("Gradient angle", -360, 360, -180, 180, 0, " °"),
    "reveal_cps": ("Typewriter", 0, 200, 0, 60, 1, " chars/s"),
}
COLOURS = {"color": ("Fill / text", False), "stroke_color": ("Outline", False),
           "background": ("Background", True), "gradient_color": ("Gradient to", True),
           "highlight_color": ("Spoken word", True)}
HIGHLIGHT_ANIMATION_LABELS = (("Colour only", ""), ("Pop", "pop"), ("Bounce", "bounce"), ("Grow", "grow"))


class GraphicPanel(QWidget):
    editRequested = Signal(object)          # callable(editor): one undoable commit
    previewEditRequested = Signal(object)   # callable(editor): scratch preview during a slider drag
    dialogRequested = Signal()              # "More options" (path nodes etc.)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.project = None
        self.clip_id = ""
        self.graphic = None
        self._building = False
        self._gesture = False
        self._commit_timer = QTimer(self)
        self._commit_timer.setSingleShot(True)
        self._commit_timer.setInterval(120)
        self._commit_timer.timeout.connect(self._commit)
        self._text_timer = QTimer(self)
        self._text_timer.setSingleShot(True)
        self._text_timer.setInterval(400)
        self._text_timer.timeout.connect(self._commit)
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(65)
        self._preview_timer.timeout.connect(self._preview)
        self.spins, self.sliders, self.colour_buttons, self.checks, self.labels = {}, {}, {}, {}, {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        title = QLabel("Text / Shape")
        title.setProperty("role", "section")
        layout.addWidget(title)
        self.feedback = QLabel("")
        self.feedback.setWordWrap(True)
        self.feedback.setStyleSheet("color: #efb66c;")
        layout.addWidget(self.feedback)
        top = QHBoxLayout()
        self.kind = QComboBox()
        self.kind.addItems(list(GRAPHIC_KINDS))
        self.kind.setAccessibleName("Graphic kind")
        self.kind.currentTextChanged.connect(lambda value: self._change("kind", value))
        top.addWidget(QLabel("Kind"))
        top.addWidget(self.kind, 1)
        self.more_button = QPushButton("More…")
        self.more_button.setToolTip("Vector path nodes, name and the full form in a dialog.")
        self.more_button.clicked.connect(self.dialogRequested)
        top.addWidget(self.more_button)
        layout.addLayout(top)
        self.text = QTextEdit()
        self.text.setAcceptRichText(False)
        self.text.setMaximumHeight(72)
        self.text.setAccessibleName("Title text")
        self.text.setPlaceholderText("Type the title here")
        self.text.textChanged.connect(self._text_changed)
        layout.addWidget(self.text)
        font_row = QHBoxLayout()
        self.font_combo = QFontComboBox()
        self.font_combo.setAccessibleName("Font")
        self.font_combo.currentFontChanged.connect(lambda font: self._change("font_family", font.family()))
        font_row.addWidget(self.font_combo, 1)
        for name, glyph, tip in (("bold", "B", "Bold"), ("italic", "I", "Italic"), ("underline", "U", "Underline")):
            button = QToolButton()
            button.setText(glyph)
            button.setCheckable(True)
            button.setToolTip(tip)
            button.setAccessibleName(tip)
            button.toggled.connect(lambda checked, name=name: self._change(name, bool(checked)))
            self.checks[name] = button
            font_row.addWidget(button)
        self.alignment = QComboBox()
        self.alignment.addItems(["left", "center", "right"])
        self.alignment.setAccessibleName("Alignment")
        self.alignment.currentTextChanged.connect(lambda value: self._change("alignment", value))
        font_row.addWidget(self.alignment)
        layout.addLayout(font_row)
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(2)
        for row, (name, (label, low, high, _slow, _shigh, decimals, suffix)) in enumerate(NUMBERS.items()):
            self.labels[name] = QLabel(label)
            grid.addWidget(self.labels[name], row, 0)
            spin = QDoubleSpinBox()
            spin.setRange(low, high)
            spin.setDecimals(decimals)
            spin.setSuffix(suffix)
            spin.setKeyboardTracking(False)
            spin.setAccessibleName(f"Graphic {label}")
            spin.valueChanged.connect(lambda value, name=name: self._spin_changed(name, value))
            self.spins[name] = spin
            grid.addWidget(spin, row, 1)
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(0, 1000)
            slider.setAccessibleName(f"Graphic {label} slider")
            slider.sliderPressed.connect(self._slider_pressed)
            slider.sliderReleased.connect(self._slider_released)
            slider.valueChanged.connect(lambda value, name=name: self._slider_changed(name, value))
            self.sliders[name] = slider
            grid.addWidget(slider, row, 2)
        grid.setColumnStretch(2, 1)
        layout.addLayout(grid)
        colours = QGridLayout()
        colours.setHorizontalSpacing(6)
        for index, (name, (label, clearable)) in enumerate(COLOURS.items()):
            colours.addWidget(QLabel(label), index // 2, (index % 2) * 3)
            button = QPushButton("")
            button.setAccessibleName(f"{label} colour")
            button.setToolTip(f"Choose the {label.lower()} colour")
            button.clicked.connect(lambda _checked=False, name=name: self._pick_colour(name))
            self.colour_buttons[name] = button
            colours.addWidget(button, index // 2, (index % 2) * 3 + 1)
            if clearable:
                clear = QToolButton()
                clear.setText("×")
                clear.setToolTip(f"No {label.lower()}")
                clear.setAccessibleName(f"Clear {label.lower()}")
                clear.clicked.connect(lambda _checked=False, name=name: self._change(name, ""))
                colours.addWidget(clear, index // 2, (index % 2) * 3 + 2)
        layout.addLayout(colours)
        animation_row = QHBoxLayout()
        self.animation_label = QLabel("Spoken word animation")
        animation_row.addWidget(self.animation_label)
        self.highlight_animation = QComboBox()
        for label, value in HIGHLIGHT_ANIMATION_LABELS:
            self.highlight_animation.addItem(label, value)
        self.highlight_animation.setAccessibleName("Spoken word animation")
        self.highlight_animation.setToolTip("How the current word moves while it is spoken: pop (grows and settles), "
                                            "bounce (rises and settles) or grow (stays larger). Needs a Spoken word colour.")
        self.highlight_animation.currentIndexChanged.connect(
            lambda index: self._change("highlight_animation", self.highlight_animation.itemData(index) or ""))
        animation_row.addWidget(self.highlight_animation, 1)
        layout.addLayout(animation_row)
        self.fill_enabled = QCheckBox("Fill vector shapes")
        self.fill_enabled.toggled.connect(lambda checked: self._change("fill_enabled", bool(checked)))
        self.checks["fill_enabled"] = self.fill_enabled
        layout.addWidget(self.fill_enabled)
        self.hide()

    # ----- context -----
    def set_context(self, project, clip_id):
        graphic = None
        if project is not None and clip_id:
            clip = next((c for c in project.clips if c.id == clip_id), None)
            if clip is not None and not clip.is_group:
                source = project.source(clip.source_id)
                if source.media_type == "Graphic" and source.graphic is not None and source.graphic.kind in GRAPHIC_KINDS:
                    graphic = source.graphic
        if graphic is None:
            self.project, self.clip_id, self.graphic = None, "", None
            self._commit_timer.stop()
            self._text_timer.stop()
            self._preview_timer.stop()
            self.hide()
            return
        same_clip = clip_id == self.clip_id
        self.project = project
        self.clip_id = clip_id
        if same_clip and (self._gesture or self._commit_timer.isActive() or self._text_timer.isActive()):
            self.show()
            return  # A change of ours is still on its way; keep the working copy.
        self.graphic = deepcopy(graphic)
        self.show()
        self._sync()

    def focus_text(self):
        self.text.setFocus(Qt.FocusReason.OtherFocusReason)
        self.text.selectAll()

    def _slider_bounds(self, name):
        _label, _low, _high, slider_low, slider_high, _decimals, _suffix = NUMBERS[name]
        if slider_high is None:
            size = (self.project.width if name in ("x", "width") else self.project.height) if self.project else 1920
            slider_high = float(size)
        return float(slider_low), float(slider_high)

    def _sync(self):
        graphic = self.graphic
        if graphic is None:
            return
        self._building = True
        try:
            self.kind.setCurrentText(graphic.kind)
            if not self.text.hasFocus():
                self.text.setPlainText(graphic.text)
            self.font_combo.setCurrentFont(QFont(graphic.font_family))
            for name, button in self.checks.items():
                button.setChecked(bool(getattr(graphic, name)))
            self.alignment.setCurrentText(graphic.alignment)
            for name, spin in self.spins.items():
                value = float(getattr(graphic, name))
                if not (spin.hasFocus() and spin.lineEdit().isModified()):
                    spin.setValue(value)
                low, high = self._slider_bounds(name)
                self.sliders[name].setValue(round(max(0.0, min(1.0, (value - low) / (high - low))) * 1000))
            for name, button in self.colour_buttons.items():
                self._paint_colour(button, getattr(graphic, name))
            self.highlight_animation.setCurrentIndex(max(0, self.highlight_animation.findData(graphic.highlight_animation)))
            is_text = graphic.kind == "text"
            self.animation_label.setVisible(is_text)
            self.highlight_animation.setVisible(is_text)
            self.highlight_animation.setEnabled(bool(graphic.highlight_color))
            for widget in (self.text, self.font_combo, self.alignment):
                widget.setVisible(is_text)
            for name in ("bold", "italic", "underline"):
                self.checks[name].setVisible(is_text)
            for name in ("font_size", "letter_spacing", "reveal_cps"):
                self.spins[name].setEnabled(is_text)
                self.sliders[name].setEnabled(is_text)
            for name in NOISE_FIELDS:
                self.spins[name].setVisible(graphic.kind == "noise")
                self.sliders[name].setVisible(graphic.kind == "noise")
                self.labels[name].setVisible(graphic.kind == "noise")
            for name in PARTICLE_FIELDS:
                self.spins[name].setVisible(graphic.kind == "particles")
                self.sliders[name].setVisible(graphic.kind == "particles")
                self.labels[name].setVisible(graphic.kind == "particles")
            self.fill_enabled.setVisible(not is_text and graphic.kind not in ("noise", "particles"))
        finally:
            self._building = False

    @staticmethod
    def _paint_colour(button, value):
        if value:
            colour = QColor(value)
            dark = colour.lightness() < 110
            button.setText(value)
            button.setStyleSheet(f"background: {value}; color: {'#ffffff' if dark else '#000000'}; border: 1px solid #4b5563;")
        else:
            button.setText("none")
            button.setStyleSheet("")

    # ----- changes -----
    def _change(self, name, value, *, gesture=False):
        if self._building or self.graphic is None:
            return
        if getattr(self.graphic, name) == value:
            return
        setattr(self.graphic, name, value)
        if name == "kind":
            if value == "path" and not self.graphic.path_points:
                self.graphic.path_points = [[x, y, x, y, x, y] for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))]
            self._sync()
        if name in self.colour_buttons:
            self._paint_colour(self.colour_buttons[name], value)
            if name == "highlight_color":
                self.highlight_animation.setEnabled(bool(value))
        if gesture:
            if not self._preview_timer.isActive():
                self._preview_timer.start()
        else:
            self._commit_timer.start()

    def _text_changed(self):
        if self._building or self.graphic is None:
            return
        self.graphic.text = self.text.toPlainText()
        self._text_timer.start()

    def _spin_changed(self, name, value):
        if self._building:
            return
        low, high = self._slider_bounds(name)
        self.sliders[name].blockSignals(True)
        self.sliders[name].setValue(round(max(0.0, min(1.0, (value - low) / (high - low))) * 1000))
        self.sliders[name].blockSignals(False)
        self._change(name, self._typed(name, round(float(value), NUMBERS[name][5])))

    @staticmethod
    def _typed(name, value):
        """Whole-number fields (noise detail / seed, particle count / seed) are stored as ints."""
        return int(round(value)) if name in WHOLE_NUMBER_FIELDS else value

    def _slider_changed(self, name, position):
        if self._building:
            return
        low, high = self._slider_bounds(name)
        value = round(low + position * (high - low) / 1000, NUMBERS[name][5])
        self.spins[name].blockSignals(True)
        self.spins[name].setValue(value)
        self.spins[name].blockSignals(False)
        self._change(name, self._typed(name, value), gesture=self._gesture)

    def _slider_pressed(self):
        self._commit_timer.stop()
        self._gesture = True

    def _slider_released(self):
        self._gesture = False
        self._preview_timer.stop()
        self._commit()

    def _pick_colour(self, name):
        current = getattr(self.graphic, name) if self.graphic is not None else ""
        colour = QColorDialog.getColor(QColor(current or "#ffffff"), self, f"{COLOURS[name][0]} colour")
        if colour.isValid():
            self._change(name, colour.name())

    def _operation(self):
        clip_id, graphic = self.clip_id, deepcopy(self.graphic)
        return lambda editor: editor.update_graphic(clip_id, graphic)

    def _valid(self) -> bool:
        try:
            validate_graphic(self.graphic)
        except ValueError as error:
            self.feedback.setText(str(error))
            return False
        self.feedback.setText("")
        return True

    def _preview(self):
        if self.graphic is not None and self._valid():
            self.previewEditRequested.emit(self._operation())

    def _commit(self):
        self._commit_timer.stop()
        self._text_timer.stop()
        if self.graphic is not None and self._valid():
            self.editRequested.emit(self._operation())
