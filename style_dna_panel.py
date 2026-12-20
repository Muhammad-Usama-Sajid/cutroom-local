"""The Style DNA editor inside the Learn panel (style_dna.py; plan version 2, A6).

Each setting shows the value the style asks for; "From the reference" fills them from what the style measured;
"Save as New Version" keeps the edit as a new version of the style (never a silent change); "Save as Style" keeps it
as a new style with its own name (P10); a setting the owner's notes decide is marked "notes decide" (P08); "Auto
Edit follows this
style" makes Auto Edit plan with it. A plain-words summary shows what Auto Edit will be told.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSlider, QSpinBox,
    QVBoxLayout, QWidget,
)

import style_dna
import style_presets
from flow_layout import FlowLayout

CHOICE_WORDS = {
    "fillers": {"keep": "Keep them", "review": "Find them for review", "remove": "Remove them"},
    "caption_position": {"lower": "Lower part", "middle": "Middle", "upper": "Upper part"},
    "zoom_on": {"emphasis": "Emphasis", "sentence": "Sentence starts"},
    "transitions": {"cut": "Straight cuts", "soft": "Soft (dissolves, fades)", "punchy": "Punchy (quick moves)"},
}
SUFFIX = {"pauses_ms": " ms", "zoom_percent": " %", "broll_share": " %"}


class StyleDnaEditor(QGroupBox):
    """The controls; ``set_dna`` shows a DNA, ``dna()`` reads it back (validated)."""

    saveRequested = Signal(dict)          # the edited DNA: save it as a new version of the style
    saveAsStyleRequested = Signal(dict)   # the edited DNA: save it as a NEW style with its own name (P10)
    deriveRequested = Signal()            # fill the controls from the style's measurements
    followChanged = Signal(bool)          # Auto Edit follows this style (True) or no style (False)
    reelRequested = Signal(str)           # "Edit mine like this reel": the chosen look ("" = none) - the window
    #                                       measures one reel and saves it as a new style (style_presets.learn_reel)

    def __init__(self, parent=None):
        super().__init__("Style DNA", parent)
        self.setToolTip("What Auto Edit aims for when it follows this style.")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)  # Fits a narrow dock (560 px).
        self.controls: dict[str, QWidget] = {}
        self.labels: dict[str, QLabel] = {}   # Each setting's label: marked when the notes decide it (P08)
        self.overrides: dict[str, str] = {}
        self.overrides_note = QLabel()
        self.overrides_note.setWordWrap(True)
        self.overrides_note.setProperty("role", "caption")
        self.overrides_note.hide()
        layout.addWidget(self.overrides_note)
        # Shorts looks (style_presets.py): one-word presets that fill the controls; saving stays the owner's step.
        looks = QHBoxLayout()
        look_label = QLabel("Look")
        look_label.setToolTip("One-word Shorts looks: clean, editorial, cinematic, energetic, calm, documentary.")
        looks.addWidget(look_label)
        self.look_combo = QComboBox()
        self.look_combo.setAccessibleName("Shorts look")
        self.look_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.look_combo.setMinimumContentsLength(10)
        self.look_combo.setToolTip("Apply Look fills the settings below with the look; nothing is saved until "
                                   "Save as Style (a new style) or Save as New Version.")
        self.look_combo.addItem("Choose a look…", "")
        for look_name in style_presets.names():
            self.look_combo.addItem(look_name.capitalize(), look_name)
            self.look_combo.setItemData(self.look_combo.count() - 1, style_presets.describe(look_name),
                                        Qt.ItemDataRole.ToolTipRole)
        looks.addWidget(self.look_combo, 1)
        self.apply_look_button = QPushButton("Apply Look")
        self.apply_look_button.setToolTip("Fill the settings with the chosen look. This changes nothing until you "
                                          "save; a look never changes a saved style by itself.")
        self.apply_look_button.clicked.connect(self._apply_look)
        looks.addWidget(self.apply_look_button)
        self.reel_button = QPushButton("Edit Mine Like This Reel…")
        self.reel_button.setToolTip("Choose one reel you like: it is measured on this PC and saved as a NEW style "
                                    "(its rhythm, the chosen look, a hook); Auto Edit follows it.")
        self.reel_button.clicked.connect(lambda: self.reelRequested.emit(self.look_combo.currentData() or ""))
        looks.addWidget(self.reel_button)
        layout.addLayout(looks)
        for name, (kind, default, low, high) in style_dna.FIELDS.items():
            widget = self._control(name, kind, default, low, high)
            self.controls[name] = widget
            label = QLabel(style_dna.LABELS[name])
            self.labels[name] = label
            if name == "pace":
                row = QHBoxLayout()
                row.addWidget(widget, 1)
                self.pace_words = QLabel()
                self.pace_words.setWordWrap(True)
                self.pace_words.setProperty("role", "caption")
                row.addWidget(self.pace_words)
                form.addRow(label, row)
            elif name == "music_level":
                row = QHBoxLayout()
                row.addWidget(widget, 1)
                self.music_words = QLabel()
                self.music_words.setWordWrap(True)
                self.music_words.setProperty("role", "caption")
                row.addWidget(self.music_words)
                form.addRow(label, row)
            else:
                form.addRow(label, widget)
        layout.addLayout(form)
        never = QLabel("Never, whatever the settings: B-roll, zooms or music over Quran recitation or a dua.")
        never.setWordWrap(True)
        never.setProperty("role", "hint")
        layout.addWidget(never)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setProperty("role", "caption")
        self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.summary)
        buttons = FlowLayout()
        self.derive_button = QPushButton("From the Reference")
        self.derive_button.setToolTip("Fill the settings from what this style measured (you can change them after).")
        self.save_button = QPushButton("Save as New Version")
        self.save_button.setToolTip("Keeps these settings as a new version of the style; the old versions stay.")
        self.save_as_button = QPushButton("Save as Style…")
        self.save_as_button.setToolTip("Keeps these settings and the notes as a NEW style with its own name; this "
                                       "style does not change.")
        self.save_as_button.clicked.connect(self._save_as)
        self.follow_box = QCheckBox("Use in Auto Edit")
        self.follow_box.setToolTip("Auto Edit plans with this style's active version (its Style DNA and notes).")
        self.derive_button.clicked.connect(self.deriveRequested)
        self.save_button.clicked.connect(self._save)
        self.follow_box.toggled.connect(self.followChanged)
        for widget in (self.derive_button, self.save_button, self.save_as_button, self.follow_box):
            buttons.addWidget(widget)
        layout.addLayout(buttons)
        self.message = QLabel()
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.set_dna(style_dna.defaults())

    def _control(self, name, kind, default, low, high) -> QWidget:
        if kind == "int" and name in ("pace", "music_level"):
            widget = QSlider(Qt.Orientation.Horizontal)
            widget.setMinimumWidth(80)
            widget.setRange(low, high)
            widget.valueChanged.connect(self._changed)
        elif kind == "int":
            widget = QSpinBox()
            widget.setRange(low, high)
            widget.setSuffix(SUFFIX.get(name, ""))
            if name == "pauses_ms":
                widget.setSingleStep(50)
            widget.valueChanged.connect(self._changed)
        elif kind == "choice":
            widget = QComboBox()
            widget.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            widget.setMinimumContentsLength(6)
            for value in low:
                widget.addItem(CHOICE_WORDS.get(name, {}).get(value, value), value)
            widget.currentIndexChanged.connect(self._changed)
        elif kind == "bool":
            widget = QCheckBox()
            widget.toggled.connect(self._changed)
        else:
            widget = QLineEdit()
            widget.setPlaceholderText("The Brand Kit's or the default look")
            widget.setMaxLength(80)
            widget.textChanged.connect(self._changed)
        widget.setAccessibleName(style_dna.LABELS[name])
        return widget

    # ----- reading and writing the controls
    def set_dna(self, dna: dict) -> None:
        dna = style_dna.validate(dna)
        for name, widget in self.controls.items():
            widget.blockSignals(True)
            value = dna[name]
            if isinstance(widget, (QSlider, QSpinBox)):
                widget.setValue(int(value))
            elif isinstance(widget, QComboBox):
                widget.setCurrentIndex(max(0, widget.findData(value)))
            elif isinstance(widget, QCheckBox):
                widget.setChecked(bool(value))
            else:
                widget.setText(value)
            widget.blockSignals(False)
        self._changed()

    def dna(self) -> dict:
        values = {}
        for name, widget in self.controls.items():
            if isinstance(widget, (QSlider, QSpinBox)):
                values[name] = widget.value()
            elif isinstance(widget, QComboBox):
                values[name] = widget.currentData()
            elif isinstance(widget, QCheckBox):
                values[name] = widget.isChecked()
            else:
                values[name] = widget.text()
        return style_dna.validate(values)

    def set_following(self, following: bool) -> None:
        self.follow_box.blockSignals(True)
        self.follow_box.setChecked(following)
        self.follow_box.blockSignals(False)

    def say(self, text: str) -> None:
        self.message.setText(text)

    def _changed(self, *_args) -> None:
        dna = self.dna()
        seconds = style_dna.target_shot_ms(dna["pace"]) / 1000
        self.pace_words.setText(f"{dna['pace']}: shots of about {seconds:.1f} s")
        self.music_words.setText(f"{style_dna.music_db(dna['music_level']):g} dB under speech")
        self.summary.setText(style_dna.describe(dna))

    def _save(self) -> None:
        try:
            self.saveRequested.emit(self.dna())
        except ValueError as error:
            self.say(str(error))

    def _save_as(self) -> None:
        try:
            self.saveAsStyleRequested.emit(self.dna())
        except ValueError as error:
            self.say(str(error))

    def _apply_look(self) -> None:
        """Fill the controls with the chosen look over the current settings (the caption look stays); nothing is
        saved - Save as Style keeps it as a new style, so the open style never changes by itself (P10)."""
        look = self.look_combo.currentData() or ""
        if not look:
            self.say("Choose a look first (clean, editorial, cinematic, energetic, calm or documentary).")
            return
        try:
            self.set_dna(style_presets.apply(look, self.dna()))
        except ValueError as error:
            self.say(str(error))
            return
        self.say(f"{style_presets.describe(look)} Nothing is saved yet: Save as Style keeps these settings as a "
                 "new style; this style does not change.")

    def set_overrides(self, overrides: dict) -> None:
        """Mark the settings the owner's written notes decide ({setting: the note's words}): written notes win over
        what the videos show (P08), and Auto Edit is told so."""
        self.overrides = {name: str(words) for name, words in (overrides or {}).items() if name in self.labels}
        for name, label in self.labels.items():
            words = self.overrides.get(name)
            font = label.font()
            font.setBold(bool(words))
            label.setFont(font)
            label.setText(f"{style_dna.LABELS[name]} (notes decide)" if words else style_dna.LABELS[name])
            label.setToolTip(f"Your notes say: \"{words}\"\nWritten notes win over what the videos show, so Auto "
                             "Edit follows the notes here." if words else "")
        count = len(self.overrides)
        self.overrides_note.setText(f"Your notes decide {count} setting{'s' if count != 1 else ''} (marked "
                                    "\"notes decide\"): where they disagree with the value here, the notes win."
                                    if count else "")
        self.overrides_note.setVisible(bool(count))
