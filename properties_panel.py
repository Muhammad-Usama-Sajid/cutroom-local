"""The Properties panel (UI_GAP_LIST.md row 9, docs/STEP16_DAILY_TOOLS.md): one simple panel for the selected clip(s).

It takes over from the bottom rows of seconds boxes and Apply buttons. Four sections, each folding open or shut (the
panel remembers which are open):

- Clip: name, track, Start, In, Out and Duration as timecode, Speed.
- Picture: Opacity, Scale, Position X / Y, Rotation - the values of the clip's Transform effect, which the first
  change creates.
- Sound: Gain, Fade in, Fade out and Pan (the track's balance).
- Text (titles only): the words, size, colour and alignment. Everything else about a title stays in the Text / Shape
  section of Picture and Motion.
- Quran (a Kanzul Iman caption only): "Only the recited part" (the owner's decision R22) - the words of the verified
  line with a tick each; Keep Ticked Words runs quran.keep_words (words are only removed, never typed or moved) and
  Whole Line takes it back.
- In an Islamic video the Sound section of a sound file (a nasheed) has Play Under the Talk, which runs
  audio.background_nasheed (decision 51: very low under speech, paused during recitation, cut only at its phrase
  ends, kept up to date by itself).

With several clips selected only what they share shows; a value that differs between them shows as "-" until it is
changed, and a change then applies to all of them.

The panel never changes the project itself. Every finished change - a drag let go, a value typed and Enter, a reset
- asks the window to run ONE existing command (commandRequested), which is one undo step; for several clips the
commands for all of them come together (commandsRequested) and the window runs them as one undo step too. While a
picture value is being dragged the panel only asks for a preview (previewRequested). A value the editor would
refuse (an Out before the In, a clip pushed onto its neighbour, a locked track) is not sent: the panel says why in
plain words and shows the project's value again.
"""

from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QColorDialog, QComboBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from effects import EFFECT_SPECS, effect_value, validate_graphic
from hot_number import AngleDial, HotNumber
from project import MAX_TIME_MS
from timecode import TimecodeEdit, format_tc, time_display
from ui_theme import COLORS
import ui_kit

EMPTY_TEXT = "Select a clip on the timeline."
SECTIONS = (("clip", "Clip"), ("picture", "Picture"), ("sound", "Sound"), ("text", "Text"), ("quran", "Quran"))
LOCKED = "This track is locked. Unlock it before editing."
OVERLAP = "That would overlap another clip on the track. Move it to free space or onto another track."
ANIMATED = ("This value is animated: put the playhead inside the clip to change it there (it becomes a keyframe "
            "at the playhead).")
STILL_KINDS = ("Image", "Graphic")  # Pictures and titles: any length, no media end, no speed.

# name: (section, label, lowest, highest, decimals, suffix, step per pixel, reset value, tooltip)
NUMBERS = {
    "speed": ("clip", "Speed", 25, 400, 0, " %", 1, 100,
              "How fast the clip plays: over 100 % is faster and shorter, under 100 % slower and longer. The same "
              "part of the media plays."),
    "opacity": ("picture", "Opacity", 0, 100, 0, " %", 1, 100,
                "How solid the picture is: 100 % hides what is beneath it, 0 % makes it invisible."),
    "scale": ("picture", "Scale", 1, 500, 1, " %", 1, 100,
              "The picture's size: 100 % is its normal size, 200 % twice as big (a punch-in)."),
    "x": ("picture", "Position X", -32768, 32768, 1, " px", 1, 0,
          "Moves the picture left (minus) or right (plus), in pixels of the sequence."),
    "y": ("picture", "Position Y", -32768, 32768, 1, " px", 1, 0,
          "Moves the picture up (minus) or down (plus), in pixels of the sequence."),
    "rotation": ("picture", "Rotation", -3600, 3600, 1, "°", 1, 0,
                 "Turns the picture, in degrees: plus turns it clockwise, minus the other way."),
    "gain": ("sound", "Gain", -60, 24, 1, " dB", 0.1, 0,
             "The clip's own loudness change in decibels: -6 dB is about half as loud, 0 dB leaves it as recorded."),
    "fade_in": ("sound", "Fade in", 0, MAX_TIME_MS / 1000, 2, " s", 0.01, 0,
                "How long the sound takes to rise from silence at the clip's start, in seconds."),
    "fade_out": ("sound", "Fade out", 0, MAX_TIME_MS / 1000, 2, " s", 0.01, 0,
                 "How long the sound takes to fall to silence at the clip's end, in seconds."),
    "pan": ("sound", "Pan", -100, 100, 0, "", 1, 0,
            "Left (-100) to right (+100), 0 is the middle. Pan belongs to the track, so it moves every clip on "
            "that track."),
    "font_size": ("text", "Size", 1, 1000, 0, " px", 1, 64, "The height of the letters, in pixels of the sequence."),
}
# Picture field: (Transform parameter, shown value per stored value)
PICTURE = {"opacity": ("opacity", 100.0), "scale": ("scale", 100.0), "x": ("x", 1.0), "y": ("y", 1.0),
           "rotation": ("rotation", 1.0)}
TIMES = {
    "start": ("Start", "Where the clip starts on the timeline."),
    "in": ("In", "The first moment of the media the clip shows (media time). The clip keeps its start, so its end "
                 "moves."),
    "out": ("Out", "Where the clip's part of the media ends (media time). The clip's end moves with it."),
    "duration": ("Duration", "How long the clip lasts on the timeline. Its start stays; its end (and Out) move."),
}
START_SEVERAL_TIP = "Where the first selected clip starts. Changing it moves all the selected clips together."
DRAG_HINT = ("Drag left or right to change it (Shift: faster, Ctrl: finer), click to type a number, Up / Down to "
             "step; the arrow puts the default back.")
DIAL_HINT = ("Turn the dial, or drag the number beside it (Shift on the dial: steps of 15°); click the number to "
             "type; the arrow puts 0° back.")
ALIGNMENTS = (("left", "Left"), ("center", "Centre"), ("right", "Right"))
# "Only the recited part" (the owner's decision R22) and the long talk's background nasheed (decision 51).
RECITED_HINT = ("Only the recited part: untick the words of the Kanzul Iman line that were not recited. Words can "
                "only be removed, never typed or moved.")
NO_WORD = "Tick at least one word to keep."
NASHEED_TIP = ("Plays this nasheed on the Background Nasheed track from the start of the talk to its end, very low "
               "under speech. It pauses during recitation and is cut only where a phrase ends; it stays up to date "
               "when the talk is edited. One undo.")


class _Refused(Exception):
    """A change the editor would refuse; its text is the plain sentence the panel shows."""


def _alignment_icon(alignment: str) -> QIcon:
    """Four lines of text lined up left, in the centre or right: the picture on an alignment button."""
    pixmap = QPixmap(16, 16)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setPen(QPen(QColor(COLORS["text"]), 2))
    for row, length in enumerate((14, 9, 12, 7)):
        left = {"left": 1, "center": (16 - length) // 2, "right": 15 - length}[alignment]
        painter.drawLine(left, 2 + row * 4, left + length - 1, 2 + row * 4)
    painter.end()
    return QIcon(pixmap)


class _Section(QWidget):
    """A titled group of rows that folds open or shut when its title is clicked."""

    def __init__(self, key: str, title: str, opened: bool, on_toggle, parent=None):
        super().__init__(parent)
        self.key = key
        self._on_toggle = on_toggle
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self.header = QToolButton()
        self.header.setText(title)
        self.header.setCheckable(True)
        self.header.setChecked(opened)
        self.header.setAutoRaise(True)
        self.header.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.header.setStyleSheet("QToolButton { font-weight: 600; }")
        self.header.setAccessibleName(f"{title} section")
        self.header.setToolTip(f"Show or hide the {title} settings. The panel remembers which sections are open.")
        self.body = QWidget()
        self.form = QFormLayout(self.body)
        self.form.setContentsMargins(12, 0, 0, 6)
        self.form.setHorizontalSpacing(8)
        self.form.setVerticalSpacing(4)
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.DontWrapRows)
        self.form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.header)
        layout.addWidget(self.body)
        self.header.toggled.connect(self._toggled)
        self._show(opened)

    def _show(self, opened: bool) -> None:
        self.header.setArrowType(Qt.ArrowType.DownArrow if opened else Qt.ArrowType.RightArrow)
        self.body.setVisible(opened)

    def _toggled(self, opened: bool) -> None:
        self._show(opened)
        self._on_toggle(self.key, opened)

    def is_open(self) -> bool:
        return self.header.isChecked()

    def set_open(self, opened: bool) -> None:
        self.header.setChecked(bool(opened))


class _TextBox(QPlainTextEdit):
    """The words of a title: Ctrl+Enter or leaving the box applies them (one change), Esc puts the old words back."""
    committed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._shown = ""
        self.setTabChangesFocus(True)

    def show_text(self, text: str) -> None:
        self._shown = text
        self.setPlainText(text)

    def keyPressEvent(self, event) -> None:
        if (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            self._finish()
            return
        if event.key() == Qt.Key.Key_Escape:
            self.setPlainText(self._shown)
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self._finish()

    def _finish(self) -> None:
        text = self.toPlainText()
        if text != self._shown:
            self._shown = text  # Sent once: leaving the box after Ctrl+Enter does not send it again.
            self.committed.emit(text)


class PropertiesPanel(QWidget):
    """One simple panel for the selected clip(s); the window runs the commands it asks for."""
    commandRequested = Signal(str, object)   # command id, its arguments (a dict): ONE undo step
    commandsRequested = Signal(str, object)  # a name for the step, [(command id, arguments), ...]: ONE undo step
    previewRequested = Signal(object)        # [(command id, arguments), ...] while a value is dragged: show only

    def __init__(self, parent=None):
        super().__init__(parent)
        self.project = None
        self.clip_ids: list[str] = []
        self.playhead_ms = 0
        self.fps = 30
        self._building = False
        self._fresh = True  # The selection changed: typed text still in a box belongs to the clips before.
        self._mixed: set[str] = set()
        self._open = {key: True for key, _title in SECTIONS}
        self.numbers: dict[str, HotNumber] = {}
        self.times: dict[str, TimecodeEdit] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(8, 8, 8, 8)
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
            layout.addWidget(self.sections[key])
        layout.addStretch(1)
        self.scroll.setWidget(content)
        outer.addWidget(self.scroll)
        self._build_clip()
        self._build_picture()
        self._build_sound()
        self._build_text()
        self._build_quran()
        self._line_up_labels()
        self._sync()

    # ----- building
    def _number(self, name: str, kind=HotNumber) -> HotNumber:
        _section, label, low, high, decimals, suffix, step, default, tip = NUMBERS[name]
        widget = kind()
        widget.set_range(low, high)
        widget.set_decimals(decimals)
        widget.set_suffix(suffix)
        widget.set_step(step)
        widget.set_default(default)
        widget.set_value(default)
        widget.setToolTip(f"{tip} {DIAL_HINT if kind is AngleDial else DRAG_HINT}")
        widget.setAccessibleName(label)
        widget.committed.connect(lambda value, name=name: self._number_committed(name, value))
        widget.valueChanged.connect(lambda value, name=name: self._number_dragged(name, value))
        widget.refused.connect(self._say)  # A typed number it cannot read: the sentence shows here too.
        self.numbers[name] = widget
        return widget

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

    def _add_number(self, name: str) -> None:
        self.sections[NUMBERS[name][0]].form.addRow(NUMBERS[name][1], self._number(name))

    def _build_clip(self) -> None:
        form = self.sections["clip"].form
        self.name_edit = QLineEdit()
        self.name_edit.setMaxLength(200)
        self.name_edit.setAccessibleName("Clip name")
        self.name_edit.setToolTip("The clip's name on the timeline. Leave it empty to show the media's name; other "
                                  "clips of the same media keep theirs.")
        self.name_edit.editingFinished.connect(self._name_finished)
        form.addRow("Name", self.name_edit)
        self.track_combo = QComboBox()
        self.track_combo.setAccessibleName("Clip track")
        self.track_combo.setToolTip("Move the clip to another track of the same kind, at the same time.")
        self.track_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.track_combo.setMinimumContentsLength(6)
        self.track_combo.activated.connect(self._track_chosen)
        form.addRow("Track", self.track_combo)
        for name, (label, tip) in TIMES.items():
            edit = TimecodeEdit()
            edit.set_range(0, MAX_TIME_MS)
            edit.setAccessibleName(f"Clip {label}")
            self._time_hint = edit.toolTip()  # The time field's own line: what can be typed, the keys.
            edit.setToolTip(f"{tip} {self._time_hint}")
            edit.valueChanged.connect(lambda ms, name=name: self._time_entered(name, ms))
            edit.refused.connect(self._say)
            self.times[name] = edit
            form.addRow(label, edit)
        self._add_number("speed")

    @staticmethod
    def _row(*widgets) -> QWidget:
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(4)
        for widget in widgets:
            line.addWidget(widget, 1)
        return row

    def _build_picture(self) -> None:
        form = self.sections["picture"].form
        for name in ("opacity", "scale"):
            self._add_number(name)
        self.position_row = self._row(self._number("x"), self._number("y"))
        form.addRow("Position", self.position_row)
        self.rotation_dial = self._number("rotation", AngleDial)  # The dial to turn and the number beside it.
        form.addRow(NUMBERS["rotation"][1], self.rotation_dial)

    def _build_sound(self) -> None:
        for name in ("gain", "fade_in", "fade_out", "pan"):
            self._add_number(name)
        self.nasheed_button = QPushButton("Play Under the Talk")
        self.nasheed_button.setAccessibleName("Background nasheed: play it very low under the whole talk")
        self.nasheed_button.setToolTip(NASHEED_TIP)
        self.nasheed_button.clicked.connect(self._background_nasheed)
        self.sections["sound"].form.addRow(self.nasheed_button)  # The whole row: it fits a 320 px column.

    def _build_quran(self) -> None:
        """The Quran section (a Kanzul Iman caption): "Only the recited part" (R22)."""
        form = self.sections["quran"].form
        form.addRow(ui_kit.hint(RECITED_HINT))
        self.word_list = QListWidget()
        self.word_list.setFlow(QListWidget.Flow.LeftToRight)
        self.word_list.setWrapping(True)
        self.word_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.word_list.setLayoutDirection(Qt.LayoutDirection.RightToLeft)  # Urdu reads right to left.
        self.word_list.setMaximumHeight(96)
        self.word_list.setAccessibleName("The words of the verified line; untick a word to leave it out")
        form.addRow(self.word_list)
        self.keep_words_button = QPushButton("Keep Ticked Words")
        self.keep_words_button.setToolTip("The caption shows only the ticked words, in the verified order. One undo.")
        self.keep_words_button.clicked.connect(self._keep_words)
        self.whole_line_button = QPushButton("Whole Line")
        self.whole_line_button.setToolTip("The caption shows the whole Kanzul Iman line again. One undo.")
        self.whole_line_button.clicked.connect(self._whole_line)
        form.addRow(self.keep_words_button)  # One under the other: both fit a 320 px column.
        form.addRow(self.whole_line_button)

    def _build_text(self) -> None:
        form = self.sections["text"].form
        self.text_edit = _TextBox()
        self.text_edit.setAccessibleName("Title text")
        self.text_edit.setPlaceholderText("Type the title here")
        self.text_edit.setToolTip("The words of the title. Press Ctrl+Enter or click elsewhere to apply them; Esc "
                                  "puts the old words back.")
        self.text_edit.setMaximumHeight(64)
        self.text_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.text_edit.committed.connect(self._text_finished)
        form.addRow("Text", self.text_edit)
        self._add_number("font_size")
        self.colour_button = QPushButton("")
        self.colour_button.setAccessibleName("Text colour")
        self.colour_button.setToolTip("The colour of the letters. Click to choose another.")
        self.colour_button.clicked.connect(self._pick_colour)
        form.addRow("Colour", self.colour_button)
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(2)
        row.setStyleSheet(f"QToolButton:checked {{ background: {COLORS['accent']}; border-radius: 3px; }}")
        self.align_group = QButtonGroup(self)
        self.align_buttons: dict[str, QToolButton] = {}
        for value, label in ALIGNMENTS:
            button = QToolButton()
            button.setText(label)
            button.setIcon(_alignment_icon(value))
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            button.setCheckable(True)
            button.setAccessibleName(f"Align {label.lower()}")
            button.setToolTip(f"Line the text up on the {label.lower()} of its box.")
            button.clicked.connect(lambda _checked=False, value=value: self._align_chosen(value))
            self.align_group.addButton(button)
            self.align_buttons[value] = button
            line.addWidget(button)
        line.addStretch(1)
        self.align_row = row
        form.addRow("Align", row)

    # ----- the context
    def set_context(self, project, clip_ids, playhead_ms: int, fps) -> None:
        """Show the clips ``clip_ids`` (a list of ids, or one id; empty = nothing selected) of ``project`` at the
        playhead, with times in frames of ``fps`` (the sequence rate)."""
        if isinstance(clip_ids, str):
            clip_ids = [clip_ids] if clip_ids else []
        known = {clip.id for clip in project.clips} if project is not None else set()
        ids = [clip_id for clip_id in dict.fromkeys(clip_ids or ()) if clip_id in known]
        if ids != self.clip_ids:
            self._say("")
            self._fresh = True
        self.project, self.clip_ids = project, ids
        self.playhead_ms, self.fps = int(playhead_ms), fps
        self._sync()

    def update_playhead(self, playhead_ms: int) -> None:
        """The playhead moved: animated picture values show their value at the new time."""
        if int(playhead_ms) == self.playhead_ms:
            return
        self.playhead_ms = int(playhead_ms)
        clips = self._clips()
        if clips and self.sections["picture"].isVisibleTo(self):
            self._building = True
            try:
                self._sync_picture(clips)
            finally:
                self._building = False

    def section_states(self) -> dict[str, bool]:
        """Which sections are open (to keep with the workspace)."""
        return dict(self._open)

    def restore_section_states(self, states: dict) -> None:
        for key, opened in dict(states or {}).items():
            if key in self.sections:
                self.sections[key].set_open(bool(opened))

    def reveal_section(self, key: str) -> None:
        """Open a section and scroll to it (a title selected: the Text section)."""
        self.sections[key].set_open(True)
        self.scroll.ensureWidgetVisible(self.sections[key])

    def mixed_fields(self) -> set[str]:
        """The fields whose value differs between the selected clips (shown as "-")."""
        return set(self._mixed)

    def message(self) -> str:
        """The sentence saying why the last change was not made ("" when it was)."""
        return self.message_label.text()

    def _section_toggled(self, key: str, opened: bool) -> None:
        self._open[key] = opened

    def _clips(self) -> list:
        if self.project is None:
            return []
        by_id = {clip.id: clip for clip in self.project.clips}
        return [by_id[clip_id] for clip_id in self.clip_ids if clip_id in by_id]

    def _say(self, text: str) -> None:
        self.message_label.setText(text)
        self.message_label.setVisible(bool(text))

    # ----- showing values
    def _sync(self) -> None:
        self._building = True
        try:
            self._mixed.clear()
            clips = self._clips()
            self.empty_label.setVisible(not clips)
            self.title_label.setVisible(bool(clips))
            if not clips:
                for section in self.sections.values():
                    section.hide()
                return
            if len(clips) == 1:
                clip = clips[0]
                self.title_label.setText(clip.label or self.project.source(clip.source_id).name)
            else:
                self.title_label.setText(f"{len(clips)} clips selected")
            self._sync_clip(clips)
            self._sync_picture(clips)
            self._sync_sound(clips)
            self._sync_text(clips)
            self._sync_quran(clips)
        finally:
            self._fresh = False
            self._building = False

    def _show_number(self, name: str, values: list) -> None:
        widget = self.numbers[name]
        same = all(abs(float(value) - float(values[0])) < 1e-6 for value in values)
        widget.set_value(float(values[0]))  # No signal: only the owner's changes emit one.
        if not same:
            widget.set_mixed(True)
            self._mixed.add(name)

    def _show_time(self, name: str, ms: int) -> None:
        edit = self.times[name]
        edit.set_fps(self.fps)  # Neither emits a signal: only the owner's changes do.
        edit.set_ms(int(ms))

    def _sync_clip(self, clips) -> None:
        section = self.sections["clip"]
        section.show()
        form, one, clip = section.form, len(clips) == 1, clips[0]
        source = self.project.source(clip.source_id)
        form.setRowVisible(self.name_edit, one)
        form.setRowVisible(self.track_combo, one)
        if one:
            if self._fresh or not self.name_edit.hasFocus():  # Never wipe a name being typed for this clip.
                self.name_edit.setText(clip.label)
            self.name_edit.setPlaceholderText(source.name)
            kind = self.project.track(clip.track_id).kind
            self.track_combo.clear()
            for track in self.project.tracks:
                if track.kind == kind:
                    self.track_combo.addItem(track.name + (" (locked)" if track.locked else ""), track.id)
            self.track_combo.setCurrentIndex(self.track_combo.findData(clip.track_id))
        self._show_time("start", min(item.start_ms for item in clips))
        self.times["start"].setToolTip(f"{TIMES['start'][1] if one else START_SEVERAL_TIP} {self._time_hint}")
        timed = one and not clip.is_group
        for name in ("in", "out", "duration"):
            form.setRowVisible(self.times[name], timed)
        if timed:
            self._show_time("in", clip.in_ms)
            self._show_time("out", clip.out_ms)
            self._show_time("duration", clip.duration_ms)
        speedable = all(not item.is_group and self.project.source(item.source_id).media_type not in STILL_KINDS
                        for item in clips)
        form.setRowVisible(self.numbers["speed"], speedable)
        if speedable:
            self._show_number("speed", [item.speed * 100 for item in clips])

    @staticmethod
    def _transform(clip):
        """The Transform effect clip.transform changes (the first one that is on), or None before the first change."""
        return next((effect for effect in clip.effects if effect.enabled and effect.kind == "transform"), None)

    def _transform_value(self, clip, effect, parameter: str) -> float:
        if effect is None:
            return float(EFFECT_SPECS["transform"]["defaults"][parameter])
        return float(effect_value(effect, parameter, self.playhead_ms - clip.start_ms + clip.effect_offset_ms))

    def _pictured(self, clip) -> bool:
        graphic = self._graphic(clip)
        adjustment = graphic is not None and graphic.kind == "adjustment"
        return self.project.track(clip.track_id).kind == "Video" and not adjustment

    def _sync_picture(self, clips) -> None:
        section = self.sections["picture"]
        shown = all(self._pictured(clip) for clip in clips)
        section.setVisible(shown)
        if not shown:
            return
        for name, (parameter, factor) in PICTURE.items():
            self._mixed.discard(name)
            self._show_number(name, [self._transform_value(clip, self._transform(clip), parameter) * factor
                                     for clip in clips])

    def _sounding(self, clip) -> bool:
        return not clip.is_group and clip.sound and self.project.source(clip.source_id).has_audio

    def _sync_sound(self, clips) -> None:
        section = self.sections["sound"]
        shown = all(self._sounding(clip) for clip in clips)
        section.setVisible(shown)
        if not shown:
            return
        self._show_number("gain", [clip.audio_gain_db for clip in clips])
        shortest = min(clip.duration_ms for clip in clips) / 1000  # A fade is at most the clip long.
        for name in ("fade_in", "fade_out"):
            self.numbers[name].set_range(0, shortest)
            self._show_number(name, [getattr(clip, f"audio_{name}_ms") / 1000 for clip in clips])
        self._show_number("pan", [self.project.track(clip.track_id).pan * 100 for clip in clips])
        self.sections["sound"].form.setRowVisible(self.nasheed_button, self._nasheed_source(clips) is not None)

    def _nasheed_source(self, clips):
        """The sound file of the one selected clip when it can be the long talk's background nasheed (decision 51):
        a sound file in an Islamic video, not holding recitation, not already on the Background Nasheed track."""
        import nasheeds
        if len(clips) != 1:
            return None
        clip = clips[0]
        source = self.project.source(clip.source_id)
        if source.media_type != "Audio" or not source.has_audio or source.protected_ranges:
            return None
        if self.project.track(clip.track_id).name == nasheeds.BACKGROUND_TRACK:
            return None
        return source if nasheeds.is_islamic(self.project) else None

    def _quran_record(self, clips) -> dict:
        """The selected Kanzul Iman caption's verified line record (Clip.quran_line), or {}."""
        return dict(clips[0].quran_line or {}) if len(clips) == 1 and not clips[0].is_group else {}

    def _sync_quran(self, clips) -> None:
        section = self.sections["quran"]
        record = self._quran_record(clips)
        section.setVisible(bool(record))
        if not record:
            return
        kept = set(record.get("kept") or range(record["first"], record["last"] + 1))
        self.word_list.clear()
        for offset, word in enumerate(str(record["line"]).split()):
            number = record["first"] + offset
            item = QListWidgetItem(word)
            item.setData(Qt.ItemDataRole.UserRole, number)
            item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            item.setCheckState(Qt.CheckState.Checked if number in kept else Qt.CheckState.Unchecked)
            self.word_list.addItem(item)
        self.whole_line_button.setEnabled(bool(record.get("kept")))

    def _graphic(self, clip):
        source = self.project.source(clip.source_id)
        return source.graphic if source.media_type == "Graphic" else None

    def _sync_text(self, clips) -> None:
        section = self.sections["text"]
        graphics = [self._graphic(clip) for clip in clips]
        shown = all(graphic is not None and graphic.kind == "text" and not clip.is_group
                    for clip, graphic in zip(clips, graphics))
        section.setVisible(shown)
        if not shown:
            return
        texts = {graphic.text for graphic in graphics}
        if self._fresh or not self.text_edit.hasFocus():
            self.text_edit.show_text(graphics[0].text if len(texts) == 1 else "")
        self.text_edit.setPlaceholderText("Type the title here" if len(texts) == 1 else "-")
        if len(texts) > 1:
            self._mixed.add("text")
        self._show_number("font_size", [graphic.font_size for graphic in graphics])
        colours = {graphic.color.lower() for graphic in graphics}
        if len(colours) == 1:
            value = graphics[0].color
            dark = QColor(value).lightness() < 110
            self.colour_button.setText(value)
            self.colour_button.setStyleSheet(f"background: {value}; color: {'#ffffff' if dark else '#000000'}; "
                                             f"border: 1px solid {COLORS['border_strong']};")
        else:
            self._mixed.add("color")
            self.colour_button.setText("-")
            self.colour_button.setStyleSheet("")
        alignments = {graphic.alignment for graphic in graphics}
        self.align_group.setExclusive(False)
        for value, button in self.align_buttons.items():
            button.setChecked(len(alignments) == 1 and value in alignments)
        self.align_group.setExclusive(True)
        if len(alignments) > 1:
            self._mixed.add("alignment")

    # ----- changes: each becomes one command (or one group of commands for several clips)
    def _run(self, build, label: str) -> None:
        clips = self._clips()
        if not clips:
            return
        try:
            commands = build(clips)
        except (_Refused, ValueError) as refusal:
            self._say(str(refusal))
            self._fresh = True
            self._sync()  # Every field, the one typed in too, shows the project's value again.
            return
        self._say("")
        if len(commands) == 1:
            self.commandRequested.emit(commands[0][0], commands[0][1])
        elif commands:
            self.commandsRequested.emit(f"{label} of {len(clips)} clips", commands)

    def _check_unlocked(self, clip) -> None:
        if self.project.track(clip.track_id).locked:
            raise _Refused(LOCKED)
        if clip.parent_id:
            from layer_groups import ancestors
            if any(self.project.track(parent.track_id).locked for parent in ancestors(self.project, clip)):
                raise _Refused("A parent group track is locked. Unlock it before editing its children.")

    def _check_free(self, clip, track_id: str, start_ms: int, end_ms: int, moving=()) -> None:
        """Refuse when [start_ms, end_ms) on ``track_id`` would overlap a clip that stays where it is."""
        moving = set(moving) | {clip.id}
        for other in self.project.clips:
            if (other.track_id == track_id and other.id not in moving
                    and other.start_ms < end_ms and start_ms < other.end_ms):
                raise _Refused(OVERLAP)

    def _name_finished(self) -> None:
        if self._building or len(self.clip_ids) != 1:
            return
        name = self.name_edit.text().strip()

        def build(clips):
            clip = clips[0]
            if name == clip.label:
                return []
            self._check_unlocked(clip)
            return [("clip.rename", {"clip_id": clip.id, "name": name})]
        self._run(build, "Name")

    def _track_chosen(self, index: int) -> None:
        if self._building or len(self.clip_ids) != 1:
            return
        track_id = self.track_combo.itemData(index)

        def build(clips):
            clip = clips[0]
            if not track_id or track_id == clip.track_id:
                return []
            self._check_unlocked(clip)
            if self.project.track(track_id).locked:
                raise _Refused("That track is locked. Unlock it before moving a clip onto it.")
            self._check_free(clip, track_id, clip.start_ms, clip.end_ms)
            return [("clip.move", {"clip_id": clip.id, "start_ms": clip.start_ms, "track_id": track_id})]
        self._run(build, "Track")

    def _time_entered(self, name: str, ms: int) -> None:
        if self._building:
            return
        self._run(lambda clips: self._time_commands(clips, name, int(ms)), TIMES[name][0])

    def _time_commands(self, clips, name: str, ms: int) -> list:
        if name == "start":
            return self._start_commands(clips, ms)
        clip = clips[0]  # In, Out and Duration show for one clip only.
        if name == "in":
            in_ms, out_ms = ms, clip.out_ms
        elif name == "out":
            in_ms, out_ms = clip.in_ms, ms
        else:
            in_ms, out_ms = clip.in_ms, clip.in_ms + ms
        if (in_ms, out_ms) == (clip.in_ms, clip.out_ms):
            return []
        self._check_unlocked(clip)
        if clip.speed != 1.0:
            raise _Refused("Set this clip's speed back to 100 % before changing its In, Out or Duration here.")
        if name == "duration" and ms <= 0:
            raise _Refused("A clip needs a duration longer than zero.")
        if in_ms < 0:
            raise _Refused("The In point cannot be before the start of the media.")
        if name == "in" and in_ms >= out_ms:
            raise _Refused("The In point must be before the Out point.")
        if out_ms <= in_ms:
            raise _Refused("The Out point must be after the In point.")
        source = self.project.source(clip.source_id)
        if source.media_type not in STILL_KINDS and out_ms > source.duration_ms:
            length = format_tc(source.duration_ms, self.fps, show=time_display())
            raise _Refused(f"The media is only {length} long, so the clip cannot end later in it.")
        self._check_free(clip, clip.track_id, clip.start_ms, clip.start_ms + out_ms - in_ms)
        return [("clip.trim", {"clip_id": clip.id, "in_ms": in_ms, "out_ms": out_ms})]

    def _start_commands(self, clips, ms: int) -> list:
        if ms < 0:
            raise _Refused("A clip cannot start before the beginning of the timeline.")
        delta = ms - min(clip.start_ms for clip in clips)
        if not delta:
            return []
        from layer_groups import descendants
        moving = {clip.id for clip in clips}
        for clip in clips:
            if clip.is_group:
                moving.update(child.id for child in descendants(self.project, clip.id))
        for clip in clips:
            self._check_unlocked(clip)
            self._check_free(clip, clip.track_id, clip.start_ms + delta, clip.end_ms + delta, moving)
        if len(clips) == 1:
            return [("clip.move", {"clip_id": clips[0].id, "start_ms": ms})]
        return [("clip.move_many", {"moves": [[clip.id, clip.start_ms + delta, clip.track_id] for clip in clips]})]

    def _number_committed(self, name: str, value) -> None:
        if self._building:
            return
        self._run(lambda clips: self._number_commands(clips, name, float(value)), NUMBERS[name][1])

    def _number_dragged(self, name: str, value) -> None:
        """While dragging nothing is changed: picture values only ask the window for a preview."""
        if self._building or NUMBERS[name][0] != "picture":
            return
        try:
            commands = self._picture_commands(self._clips(), name, float(value))
        except (_Refused, ValueError):
            return
        if commands:
            self.previewRequested.emit(commands)

    def _number_commands(self, clips, name: str, value: float) -> list:
        if name == "speed":
            return [command for clip in clips if (command := self._speed_command(clip, value))]
        if name in PICTURE:
            return self._picture_commands(clips, name, value)
        if name in ("gain", "fade_in", "fade_out"):
            return self._sound_commands(clips, name, value)
        if name == "pan":
            return self._pan_commands(clips, value)
        return self._graphic_commands(clips, "font_size", float(round(value, 2)))

    def _speed_command(self, clip, percent: float):
        speed = round(percent / 100, 4)
        if abs(speed - clip.speed) < 1e-9:
            return None
        self._check_unlocked(clip)
        if not 0.25 <= speed <= 4:
            raise _Refused("Speed can be from 25 % to 400 %.")
        span = clip.out_ms - clip.in_ms
        duration = max(1, round(span / speed))
        if (round(duration * speed) if speed != 1.0 else duration) > span:  # As the editor rounds it.
            duration -= 1
        self._check_free(clip, clip.track_id, clip.start_ms, clip.start_ms + duration)
        return ("clip.speed", {"clip_id": clip.id, "speed": speed})

    def _picture_commands(self, clips, name: str, shown: float) -> list:
        parameter, factor = PICTURE[name]
        low, high = EFFECT_SPECS["transform"]["ranges"][parameter]
        stored = min(high, max(low, round(shown / factor, 6)))
        commands = []
        for clip in clips:
            effect = self._transform(clip)
            if abs(self._transform_value(clip, effect, parameter) - stored) < 1e-9:
                continue
            self._check_unlocked(clip)
            args = {"clip_id": clip.id, "values": {parameter: stored}}
            if effect is not None:
                args["effect_id"] = effect.id
                if effect.keyframes.get(parameter):
                    if not clip.start_ms <= self.playhead_ms <= clip.end_ms:
                        raise _Refused(ANIMATED)
                    args["keyframe_times"] = {parameter: self.playhead_ms - clip.start_ms + clip.effect_offset_ms}
            commands.append(("clip.transform", args))
        return commands

    def _sound_commands(self, clips, name: str, shown: float) -> list:
        if name == "gain":
            key, value = "gain_db", round(shown, 2)
            if not -60 <= value <= 24:
                raise _Refused("Gain can be from -60 dB to +24 dB.")
        else:
            key, value = f"{name}_ms", max(0, round(shown * 1000))
        commands = []
        for clip in clips:
            if abs(getattr(clip, f"audio_{key}") - value) < 1e-9:
                continue
            self._check_unlocked(clip)
            commands.append(("audio.clip", {"clip_id": clip.id, key: value}))
        return commands

    def _pan_commands(self, clips, shown: float) -> list:
        value = min(1.0, max(-1.0, round(shown / 100, 3)))
        tracks = [self.project.track(track_id) for track_id in dict.fromkeys(clip.track_id for clip in clips)]
        return [("track.state", {"track_id": track.id, "pan": value}) for track in tracks
                if abs(track.pan - value) > 1e-9]

    def _graphic_commands(self, clips, attribute: str, value) -> list:
        commands = []
        for clip in clips:
            graphic = self._graphic(clip)
            if getattr(graphic, attribute) == value:
                continue
            self._check_unlocked(clip)
            changed = deepcopy(graphic)
            setattr(changed, attribute, value)
            validate_graphic(changed)
            commands.append(("graphic.update", {"clip_id": clip.id, "graphic": changed}))
        return commands

    def _text_finished(self, text: str) -> None:
        if not self._building:
            self._run(lambda clips: self._graphic_commands(clips, "text", text), "Text")

    def _pick_colour(self) -> None:
        clips = self._clips()
        if not clips or self._graphic(clips[0]) is None:
            return
        colour = QColorDialog.getColor(QColor(self._graphic(clips[0]).color), self, "Text colour")
        if colour.isValid():
            self._run(lambda clips: self._graphic_commands(clips, "color", colour.name()), "Text colour")

    def ticked_words(self) -> list[int]:
        """The numbers of the ticked words of the Kanzul Iman line, in the verified order."""
        return [self.word_list.item(row).data(Qt.ItemDataRole.UserRole) for row in range(self.word_list.count())
                if self.word_list.item(row).checkState() == Qt.CheckState.Checked]

    def _keep_words(self) -> None:
        words = self.ticked_words()

        def build(clips):
            record = self._quran_record(clips)
            if not record:
                return []
            if not words:
                raise _Refused(NO_WORD)
            whole = list(range(record["first"], record["last"] + 1))
            wanted = [] if words == whole else words
            if wanted == list(record.get("kept") or []):
                return []
            self._check_unlocked(clips[0])
            return [("quran.keep_words", {"clip_id": clips[0].id, "words": wanted})]
        self._run(build, "Only the recited part")

    def _whole_line(self) -> None:
        def build(clips):
            record = self._quran_record(clips)
            if not record or not record.get("kept"):
                return []
            self._check_unlocked(clips[0])
            return [("quran.keep_words", {"clip_id": clips[0].id, "words": []})]
        self._run(build, "Whole line")

    def _background_nasheed(self) -> None:
        def build(clips):
            source = self._nasheed_source(clips)
            return [("audio.background_nasheed", {"source_id": source.id})] if source is not None else []
        self._run(build, "Background nasheed")

    def _align_chosen(self, value: str) -> None:
        if not self._building:
            self._run(lambda clips: self._graphic_commands(clips, "alignment", value), "Alignment")


__all__ = ["PropertiesPanel", "EMPTY_TEXT", "SECTIONS"]
