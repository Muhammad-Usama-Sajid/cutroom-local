"""The Captions panel (UI_GAP_LIST.md row 14, docs/STEP16_BATCH2.md section 2): every caption in one list.

A caption is a text clip on a Video track whose name starts with "Captions". The panel lists the captions of all
those tracks in time order: each row has its number, its In and Out as timecode and its words. Click a caption to
go to it; the caption you clicked opens for editing in place (its In, its Out and its words), and its play button
plays just that line. Urdu and Arabic captions run right to left.

Above the list: + adds a caption at the playhead, Split cuts the open caption at the text cursor, Merge joins it
with the next caption on its track, Find opens find and replace, Look gives every caption one of the project's
caption looks or the Brand Kit's, and the menu exports SRT, WebVTT or ASS files or burns the captions into a video.
Translate... makes a translated caption track (captions.translate, caption_translate.py) and Emphasise key words
marks each caption's key words for the word-by-word style (captions.emphasise, caption_emphasis.py).
With no captions the panel says so and offers Auto Captions and Captions from Transcript.

The panel never changes the project itself. Every finished change asks the window to run ONE command
(commandRequested) or a few together (commandsRequested): one undo step either way. A change the editor would
refuse (an Out before the In, a caption pushed onto its neighbour, a locked track) is not sent: the panel says why
in plain words and shows the project's times again.

A long talk has about 900 captions, so the list is drawn rather than built from widgets: only the caption that is
open has real fields. Building the list takes a small part of a second, and moving the playhead repaints two rows
and never rebuilds it.
"""

from __future__ import annotations

from bisect import bisect_right
from copy import deepcopy
from dataclasses import dataclass, fields
import difflib
import re
import unicodedata

from PySide6.QtCore import (
    QAbstractListModel, QItemSelectionModel, QModelIndex, QPointF, QRect, QRectF, QSize, Qt, Signal,
)
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap, QPolygonF, QTextCursor, QTextOption
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QListView, QMenu, QPlainTextEdit, QPushButton, QSizePolicy, QStyle,
    QStyledItemDelegate, QToolButton, QVBoxLayout, QWidget,
)

from effects import Graphic, validate_graphic
from flow_layout import FlowLayout
from project import MAX_TIME_MS
from subtitles import MAX_CUE_TEXT, speaker_of
from timecode import TimecodeEdit, exact_rate, format_tc, time_display
from ui_theme import COLORS

EMPTY_TEXT = ("There are no captions yet. Make them from the speech, or press + to add one at the playhead and "
              "type its words.")
NO_WORDS = "Type the words here"
LOCKED = "This caption's track is locked. Unlock it before editing."
LOCKED_SOME = "A caption track is locked. Unlock it first: this change touches every caption."
LOCKED_ADD = "The caption track is locked. Unlock it before adding a caption."
NO_ROW = "Click a caption in the list first."
OUT_BEFORE_IN = "The Out must be after the In. Type a later Out."
IN_AFTER_OUT = "The In must be before the Out. Type an earlier In."
TOO_SHORT = "A caption must last at least one frame."
OVERLAP_CAPTION = ("That would run into caption {number} on the same track. Shorten or move that caption first, or "
                   "choose a time in the gap.")
OVERLAP_CLIP = ("That would run into another clip on the caption track. Move that clip first, or choose a time in "
                "the gap.")
NO_ROOM = "There is already a caption at the playhead. Move the playhead to a gap between captions, then press +."
NO_ROOM_BEFORE_NEXT = ("The next caption starts less than a frame after the playhead, so there is no room for a "
                       "caption here. Move the playhead to a wider gap.")
DEFAULT_LENGTH_MS = 2000  # captions.add's own default length.
TOO_SHORT_TO_SPLIT = "This caption is too short to split: each part needs at least one frame."
NOT_A_CAPTION_NEXT = "The next clip on this track is not a caption, so the two cannot be merged."
TOO_LONG = f"A caption's words are at most {MAX_CUE_TEXT} characters."
NO_SPLIT = ("Click in the caption's words where it should be split, then press Split. The text cursor is at the "
            "very start or end now.")
NO_NEXT = "This is the last caption on its track, so there is no next caption to join it with."
FIND_FIRST = "Type the words to find first."
NOT_FOUND = "No caption has those words, so nothing was changed."
NONE_FOUND = "No caption has these words."
SAME_LOOK = "Every caption already has this look."
NO_CAPTIONS_FOR_LOOK = "There are no captions to give a look to yet."
NO_SCRIPT = "Paste or open the script first: the words to time to the recording."
NO_WORDS_TO_TIME = "The open caption has no words to time. Type its words first."
RETIME_TIP = ("Give the open caption's words their exact spoken times, measured from the recording under it (its "
              "transcript and its sound), so the spoken-word highlight follows each word. One undo.")
SCRIPT_TIP = ("Paste a script, or open a text file: its words are timed to the selected recording and become "
              "captions with exact word times on a new Captions track. One undo.")
MAX_LINES = 6  # A caption taller than this scrolls inside its box.
# A Graphic's look is everything but its words and their timings (what captions.restyle copies).
LOOK_FIELDS = tuple(item.name for item in fields(Graphic)
                    if item.name not in ("text", "word_times", "emphasis_words"))
EXPORTS = (("srt", "Export SRT...", "Save the captions as an SRT file, the kind YouTube and most players read."),
           ("vtt", "Export WebVTT...", "Save the captions as a WebVTT file, the kind web players read."),
           ("ass", "Export ASS (styled)...", "Save the captions as an ASS file, which keeps a simple style."),
           ("burn", "Burn In: Export Video with Captions...",
            "Export the video with the captions drawn into the picture, so every player shows them."))


TRANSLATE_TIP = ("Translate the captions into English or Urdu on a new caption track, with the same times and at "
                 "most two lines each. Quran verses are never machine-translated. Uses this video's AI (Local, Paid "
                 "or Mixed). One undo.")
EMPHASISE_TIP = ("Mark the one or two key words of every caption (numbers, names, Islamic terms, the talk's topic "
                 "words) so the word-by-word style draws them bold in the accent colour. Never names of Allah, "
                 "Quran verses or recitation. One undo.")
TRANSLATE_LANGUAGES = (("en", "English"), ("ur", "Urdu"))
TRANSLATE_PLACES = (("above", "Above the captions"), ("below", "Below the captions"), ("same", "In the same place"))


class TranslateDialog(QDialog):
    """Translate...: the language, which captions and where the new captions sit."""

    def __init__(self, parent=None, *, has_open: bool = False, target: str = "en"):
        super().__init__(parent)
        self.setWindowTitle("Translate Captions")
        layout = QGridLayout(self)
        self.language_combo = QComboBox()
        self.language_combo.setAccessibleName("Translate into")
        for code, name in TRANSLATE_LANGUAGES:
            self.language_combo.addItem(name, code)
        self.language_combo.setCurrentIndex(max(0, self.language_combo.findData(target)))
        self.scope_combo = QComboBox()
        self.scope_combo.setAccessibleName("Which captions")
        self.scope_combo.addItem("Every caption", "all")
        if has_open:
            self.scope_combo.addItem("Only the open caption", "open")
        self.place_combo = QComboBox()
        self.place_combo.setAccessibleName("Where the translation shows")
        for code, name in TRANSLATE_PLACES:
            self.place_combo.addItem(name, code)
        note = QLabel("A new caption track named after the language is made; the captions you have stay as they "
                      "are. Quran verses keep the verified text and the Kanzul Iman line.")
        note.setProperty("role", "hint")
        note.setWordWrap(True)
        for row, (label, widget) in enumerate((("Into", self.language_combo), ("Captions", self.scope_combo),
                                               ("Place", self.place_combo))):
            layout.addWidget(QLabel(label), row, 0)
            layout.addWidget(widget, row, 1)
        layout.addWidget(note, 3, 0, 1, 2)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Translate")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons, 4, 0, 1, 2)

    def choice(self) -> dict:
        return {"language": self.language_combo.currentData(), "scope": self.scope_combo.currentData(),
                "position": self.place_combo.currentData()}


STYLE_TIP = ("Choose a caption style: word cards that pop, karaoke, bold capitals, clean Nastaliq, Urdu over "
             "English, a calm bayan look and more, each with a preview. Change its font, size, colours, outline, "
             "shadow, box, place, words a card and motion. One undo.")
LATIN_FONTS = ("Noto Sans", "Anton", "Krona One", "Mr Dafoe", "Instrument Serif", "Segoe UI")
URDU_FONTS = ("Noto Nastaliq Urdu", "Gulzar")
STYLE_PLACES = (("chest", "Chest height"), ("lower", "Lower"), ("middle", "Middle"), ("upper", "Upper"))
STYLE_BOXES = (("none", "No box"), ("lines", "A box per line"), ("words", "A box per word"),
               ("full", "One big box"))
STYLE_ENTERS = (("pop", "Pop in"), ("fade", "Fade in"), ("rise", "Rise in"), ("typewriter", "Type in"),
                ("none", "Just appear"))
STYLE_EXITS = (("none", "Just go"), ("fade", "Fade out"))
_PREVIEWS: dict[tuple[str, str], QPixmap] = {}


def style_preview(style_id: str, language: str) -> QPixmap:
    """The style's preview picture (caption_styles.render_preview), drawn once per run."""
    key = (style_id, language)
    if key not in _PREVIEWS:
        import caption_styles
        # The middle of a 9:16 preview, where the caption sits, so the words can be read in the gallery.
        image = caption_styles.preview_image(style_id, language, 360, 640)
        _PREVIEWS[key] = QPixmap.fromImage(image.copy(0, 180, 360, 300))
    return _PREVIEWS[key]


class _ColourButton(QPushButton):
    """A button that shows a colour and lets the owner pick another (QColorDialog)."""

    changed = Signal(str)

    def __init__(self, name: str, colour: str, parent=None):
        super().__init__(parent)
        self.setAccessibleName(name)
        self.setToolTip(f"Choose the {name.lower()}.")
        self.clicked.connect(self._pick)
        self.set_colour(colour)

    def colour(self) -> str:
        return self._colour

    def set_colour(self, colour: str) -> None:
        self._colour = colour.lower()
        pixmap = QPixmap(16, 16)
        pixmap.fill(QColor(self._colour))  # Data: the caption's own colour.
        self.setIcon(QIcon(pixmap))
        self.setText(self._colour.upper())

    def _pick(self) -> None:
        from PySide6.QtWidgets import QColorDialog
        chosen = QColorDialog.getColor(QColor(self._colour), self, self.accessibleName())
        if chosen.isValid():
            self.set_colour(chosen.name())
            self.changed.emit(self._colour)


class CaptionStyleDialog(QDialog):
    """Style...: the caption style library as pictures, and the main options of the chosen style. choice() is the
    captions.apply_style arguments: {"style", "options"} with only the options that differ from the style."""

    def __init__(self, parent=None, *, language: str = "en", current: str = ""):
        super().__init__(parent)
        import caption_styles
        from PySide6.QtWidgets import QDoubleSpinBox, QListWidget, QListWidgetItem, QSpinBox
        from ui_kit import hint, section_title
        self.setWindowTitle("Caption Style")
        self.language = language
        self._spec: dict = {}
        layout = QHBoxLayout(self)
        self.gallery = QListWidget()
        self.gallery.setAccessibleName("Caption styles")
        self.gallery.setViewMode(QListWidget.ViewMode.IconMode)
        self.gallery.setIconSize(QSize(180, 150))
        self.gallery.setGridSize(QSize(196, 186))
        self.gallery.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.gallery.setMovement(QListWidget.Movement.Static)
        self.gallery.setWordWrap(True)
        self.gallery.setMinimumWidth(440)
        from ui_theme import color as theme_color
        waiting = QPixmap(180, 150)
        waiting.fill(theme_color("surface.sunken"))
        self._waiting = []  # Previews are drawn one at a time after the dialog shows (about 0.1 s each).
        for style in caption_styles.STYLES.values():
            ready = _PREVIEWS.get((style["id"], language))
            item = QListWidgetItem(QIcon(ready if ready is not None else waiting), style["name"])
            item.setData(Qt.ItemDataRole.UserRole, style["id"])
            item.setToolTip(style["summary"])
            self.gallery.addItem(item)
            if ready is None:
                self._waiting.append((item, style["id"]))
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self._next_preview)
        layout.addWidget(self.gallery, 3)
        side = QVBoxLayout()
        self.name_label = section_title("")
        self.summary_label = hint("")
        side.addWidget(self.name_label)
        side.addWidget(self.summary_label)
        form = QGridLayout()
        form.setHorizontalSpacing(8)
        self.font_combo = QComboBox()
        self.font_combo.setAccessibleName("English font")
        for family in LATIN_FONTS:
            self.font_combo.addItem(family, family)
        self.urdu_font_combo = QComboBox()
        self.urdu_font_combo.setAccessibleName("Urdu font")
        for family in URDU_FONTS:
            self.urdu_font_combo.addItem(family, family)
        self.size_box = QDoubleSpinBox()
        self.size_box.setAccessibleName("Letter size")
        self.size_box.setRange(2.0, 12.0)
        self.size_box.setSingleStep(0.2)
        self.size_box.setDecimals(1)
        self.size_box.setSuffix(" % of the height")
        self.colour_button = _ColourButton("Letter colour", "#ffffff")
        self.stroke_box = QDoubleSpinBox()
        self.stroke_box.setAccessibleName("Outline width")
        self.stroke_box.setRange(0.0, 20.0)
        self.stroke_box.setSingleStep(1.0)
        self.stroke_box.setDecimals(0)
        self.stroke_box.setSuffix(" % of the letters")
        self.stroke_colour = _ColourButton("Outline colour", "#000000")
        self.shadow_box = QCheckBox("Soft shadow")
        self.box_combo = QComboBox()
        self.box_combo.setAccessibleName("Box")
        for code, label in STYLE_BOXES:
            self.box_combo.addItem(label, code)
        self.box_colour = _ColourButton("Box colour", "#101010")
        self.place_combo = QComboBox()
        self.place_combo.setAccessibleName("Place")
        for code, label in STYLE_PLACES:
            self.place_combo.addItem(label, code)
        self.words_box = QSpinBox()
        self.words_box.setAccessibleName("Words a card")
        self.words_box.setRange(0, 6)
        self.words_box.setSpecialValueText("Keep the lines")
        self.enter_combo = QComboBox()
        self.enter_combo.setAccessibleName("Way in")
        for code, label in STYLE_ENTERS:
            self.enter_combo.addItem(label, code)
        self.exit_combo = QComboBox()
        self.exit_combo.setAccessibleName("Way out")
        for code, label in STYLE_EXITS:
            self.exit_combo.addItem(label, code)
        self.highlight_box = QCheckBox("Light the spoken word")
        self.highlight_colour = _ColourButton("Spoken word colour", "#ffd54a")
        self.caps_box = QCheckBox("Capital letters (English)")
        self.key_box = QCheckBox("One big key word every few seconds")
        self.accent_colour = _ColourButton("Key word colour", "#ffb21e")
        rows = (("English font", self.font_combo), ("Urdu font", self.urdu_font_combo), ("Size", self.size_box),
                ("Colour", self.colour_button), ("Outline", self.stroke_box), ("Outline colour", self.stroke_colour),
                ("", self.shadow_box), ("Box", self.box_combo), ("Box colour", self.box_colour),
                ("Place", self.place_combo), ("Words a card", self.words_box), ("Way in", self.enter_combo),
                ("Way out", self.exit_combo), ("", self.highlight_box), ("Spoken word", self.highlight_colour),
                ("", self.caps_box), ("", self.key_box), ("Key word", self.accent_colour))
        for row, (label, widget) in enumerate(rows):
            if label:
                form.addWidget(QLabel(label), row, 0)
            form.addWidget(widget, row, 1)
        side.addLayout(form)
        side.addWidget(hint("Every caption on the caption tracks takes the style. Words, their times and Quran "
                            "captions are never changed. One undo puts the old look back."))
        side.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Apply Style")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        side.addWidget(buttons)
        layout.addLayout(side, 2)
        self.gallery.currentItemChanged.connect(lambda item, _old: self.show_style(
            item.data(Qt.ItemDataRole.UserRole) if item is not None else ""))
        start = current if current in caption_styles.STYLES else caption_styles.DEFAULT_STYLE
        self.select_style(start)

    def _next_preview(self) -> None:
        if not self._waiting:
            return
        item, style_id = self._waiting.pop(0)
        item.setIcon(QIcon(style_preview(style_id, self.language)))
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self._next_preview)

    def fill_previews(self) -> None:
        """Draw every preview that is still waiting (tests; the dialog draws them one by one by itself)."""
        while self._waiting:
            item, style_id = self._waiting.pop(0)
            item.setIcon(QIcon(style_preview(style_id, self.language)))

    def select_style(self, style_id: str) -> None:
        for row in range(self.gallery.count()):
            if self.gallery.item(row).data(Qt.ItemDataRole.UserRole) == style_id:
                self.gallery.setCurrentRow(row)
                return

    def style_id(self) -> str:
        item = self.gallery.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else ""

    def show_style(self, style_id: str) -> None:
        """Fill the options with the style's own settings."""
        import caption_styles
        if not style_id:
            return
        spec = caption_styles.get(style_id)
        self._spec = spec
        self.name_label.setText(spec["name"])
        self.summary_label.setText(spec["summary"])
        for combo, value in ((self.font_combo, spec["font"]), (self.urdu_font_combo, spec["urdu_font"])):
            if combo.findData(value) < 0:
                combo.addItem(value, value)
            combo.setCurrentIndex(combo.findData(value))
        self.size_box.setValue(round(float(spec["size"]) * 100, 1))
        self.colour_button.set_colour(spec["color"])
        self.stroke_box.setValue(round(float(spec["stroke"]) * 100))
        self.stroke_colour.set_colour(spec["stroke_color"])
        self.shadow_box.setChecked(bool(spec["shadow"]))
        box = spec["box"]
        self.box_combo.setCurrentIndex(self.box_combo.findData(
            "none" if not box else (box.get("style") or "full")))
        self.box_colour.set_colour((box or {}).get("color", "#101010"))
        self.place_combo.setCurrentIndex(self.place_combo.findData(spec["position"]))
        self.words_box.setValue(int(spec["words"]))
        self.enter_combo.setCurrentIndex(self.enter_combo.findData(spec["enter"]))
        self.exit_combo.setCurrentIndex(self.exit_combo.findData(spec["exit"]))
        self.highlight_box.setChecked(bool(spec["highlight"]))
        self.highlight_colour.set_colour((spec["highlight"] or {}).get("color", "#ffd54a"))
        self.caps_box.setChecked(bool(spec["all_caps"]))
        self.key_box.setChecked(bool(spec["emphasis"]))
        self.accent_colour.set_colour((spec["emphasis"] or {}).get("color", "#ffb21e"))

    def choice(self) -> dict:
        """{"style": id, "options": {...}}: the options that differ from the style's own."""
        spec = self._spec
        box = spec["box"]
        own = {"font": spec["font"], "urdu_font": spec["urdu_font"], "size": round(float(spec["size"]) * 100, 1),
               "color": spec["color"], "stroke": round(float(spec["stroke"]) * 100), "stroke_color":
               spec["stroke_color"], "shadow": bool(spec["shadow"]),
               "box": "none" if not box else (box.get("style") or "full"),
               "box_color": (box or {}).get("color", "#101010"), "position": spec["position"],
               "words": int(spec["words"]), "enter": spec["enter"], "exit": spec["exit"],
               "highlight": bool(spec["highlight"]),
               "highlight_color": (spec["highlight"] or {}).get("color", "#ffd54a"), "all_caps": bool(spec["all_caps"]),
               "key_words": bool(spec["emphasis"]), "accent": (spec["emphasis"] or {}).get("color", "#ffb21e")}
        now = {"font": self.font_combo.currentData(), "urdu_font": self.urdu_font_combo.currentData(),
               "size": round(self.size_box.value(), 1), "color": self.colour_button.colour(),
               "stroke": round(self.stroke_box.value()), "stroke_color": self.stroke_colour.colour(),
               "shadow": self.shadow_box.isChecked(), "box": self.box_combo.currentData(),
               "box_color": self.box_colour.colour(), "position": self.place_combo.currentData(),
               "words": self.words_box.value(), "enter": self.enter_combo.currentData(),
               "exit": self.exit_combo.currentData(), "highlight": self.highlight_box.isChecked(),
               "highlight_color": self.highlight_colour.colour(), "all_caps": self.caps_box.isChecked(),
               "key_words": self.key_box.isChecked(), "accent": self.accent_colour.colour()}
        options = {name: value for name, value in now.items() if value != own[name]}
        if "size" in options:
            options["size"] = round(options["size"] / 100, 4)
        if "stroke" in options:
            options["stroke"] = round(options["stroke"] / 100, 3)
        if options.get("box") == "none":
            options.pop("box_color", None)
        for flag, colour in (("highlight", "highlight_color"), ("key_words", "accent")):
            if now[flag] is False:
                options.pop(colour, None)
        return {"style": self.style_id(), "options": options}


class _Refused(Exception):
    """A change the editor would refuse; its text is the plain sentence the panel shows."""


class ScriptImportDialog(QDialog):
    """Import Script...: the script's text, pasted or opened from a text file (forced_aligner times it)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Import Script")
        self.setMinimumSize(420, 320)
        layout = QVBoxLayout(self)
        note = QLabel("Paste the script of the selected recording, one line per caption or paragraph. Every word is "
                      "timed to the sound and the lines become captions with exact word times.")
        note.setWordWrap(True)
        note.setProperty("role", "hint")
        layout.addWidget(note)
        self.text_box = QPlainTextEdit()
        self.text_box.setAccessibleName("Script")
        self.text_box.setPlaceholderText("Paste the script here")
        layout.addWidget(self.text_box, 1)
        row = QHBoxLayout()
        self.open_button = QPushButton("Open Text File...")
        self.open_button.setToolTip("Read the script from a .txt file.")
        self.open_button.clicked.connect(self._open_file)
        row.addWidget(self.open_button)
        row.addStretch(1)
        layout.addLayout(row)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Time the Script")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def _open_file(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(self, "Open Script", "", "Text files (*.txt *.md);;All files (*)")
        if path:
            try:
                self.text_box.setPlainText(open(path, encoding="utf-8-sig", errors="replace").read())
            except OSError as error:
                self.text_box.setPlainText("")
                self.text_box.setPlaceholderText(f"The file could not be read: {error}")

    def text(self) -> str:
        return self.text_box.toPlainText()


# ----- captions in the project

def is_caption_track(track) -> bool:
    """A caption track is a Video track whose name starts with "Captions" (any case), as everywhere else."""
    return track.kind == "Video" and track.name.casefold().startswith("caption")


def is_caption_clip(project, clip_id: str) -> bool:
    """True when the clip is a caption: a text clip on a caption track (the window's double-click asks this)."""
    try:
        clip = project.clip(clip_id)
        track = project.track(clip.track_id)
        source = project.source(clip.source_id)
    except ValueError:
        return False
    graphic = source.graphic if source.media_type == "Graphic" else None
    return (is_caption_track(track) and not clip.is_group and graphic is not None
            and graphic.kind == "text")


def text_direction(text: str) -> Qt.LayoutDirection:
    """Right to left when the first letter with a direction is Urdu, Arabic, Persian or Hebrew; left to right
    otherwise. A speaker's name in front ("Amina: ...") does not count, the words do."""
    words = speaker_of(text)[1] if text else ""
    for character in words or text:
        kind = unicodedata.bidirectional(character)
        if kind in ("R", "AL"):
            return Qt.LayoutDirection.RightToLeft
        if kind == "L":
            return Qt.LayoutDirection.LeftToRight
    return Qt.LayoutDirection.LeftToRight


URDU_LOOK_FONT = "(the Urdu font)"  # An Urdu caption's font is the script's (caption_restyle), not the look's.


def look_of(graphic) -> tuple:
    """The caption's look as one comparable value: everything but its words and their timings. An Urdu caption
    drawn in a Nastaliq has URDU_LOOK_FONT for its font: a restyle keeps that font (caption_restyle), so it matches
    a look in any font (same_look)."""
    from caption_restyle import keeps_urdu_font
    values = []
    for name in LOOK_FIELDS:
        value = getattr(graphic, name)
        if name == "font_family" and keeps_urdu_font(graphic):
            value = URDU_LOOK_FONT
        values.append(repr(value) if isinstance(value, (list, dict)) else value)
    return tuple(values)


_FONT_SLOT = LOOK_FIELDS.index("font_family")


def same_look(first: tuple, second: tuple) -> bool:
    """Whether two looks (look_of) are the same; an Urdu caption's Nastaliq matches any font."""
    if first == second:
        return True
    if URDU_LOOK_FONT not in (first[_FONT_SLOT], second[_FONT_SLOT]):
        return False
    return first[:_FONT_SLOT] + first[_FONT_SLOT + 1:] == second[:_FONT_SLOT] + second[_FONT_SLOT + 1:]


def describe_look(graphic) -> str:
    """A look in a few words: "Segoe UI, 59 px, #FFFFFF, outline, box"."""
    parts = [graphic.font_family, f"{round(graphic.font_size)} px", graphic.color.upper()]
    if graphic.bold:
        parts.append("bold")
    if graphic.stroke_width > 0:
        parts.append("outline")
    if graphic.background:
        parts.append("box")
    if graphic.highlight_color:
        parts.append("spoken-word colour")
    style = getattr(graphic, "caption_style", "")
    if style:
        import caption_styles
        if style in caption_styles.STYLES:
            parts.insert(0, caption_styles.STYLES[style]["name"])
    return ", ".join(parts)


@dataclass(slots=True)
class CaptionRow:
    """One caption as the list shows it (taken from the project at set_context)."""
    clip_id: str
    track_id: str
    track_name: str
    start_ms: int
    end_ms: int
    text: str
    locked: bool
    enabled: bool
    direction: Qt.LayoutDirection
    look: tuple
    number: int = 0


def caption_rows(project) -> list[CaptionRow]:
    """Every caption on every caption track, in time order (then in track order), numbered from 1."""
    tracks = {track.id: track for track in project.tracks if is_caption_track(track)}
    if not tracks:
        return []
    order = {track.id: position for position, track in enumerate(project.tracks)}
    sources = {source.id: source for source in project.sources}
    rows = []
    for clip in project.clips:
        track = tracks.get(clip.track_id)
        if track is None or clip.is_group:
            continue
        source = sources.get(clip.source_id)
        graphic = source.graphic if source is not None and source.media_type == "Graphic" else None
        if graphic is None or graphic.kind != "text":
            continue
        rows.append(CaptionRow(clip.id, track.id, track.name, clip.start_ms, clip.end_ms, graphic.text,
                               track.locked, clip.enabled, text_direction(graphic.text), look_of(graphic)))
    rows.sort(key=lambda row: (row.start_ms, row.end_ms, order[row.track_id]))
    for number, row in enumerate(rows, start=1):
        row.number = number
    return rows


# ----- words

def _word_character(character: str) -> bool:
    """Part of a word: letters, digits and "_", the vowel signs and marks written on letters (Urdu zer and zabar,
    Hindi matras), and the zero-width joiners Urdu and Hindi words use - the rule captions.replace_text uses."""
    return (character.isalnum() or character == "_" or character in "\u200c\u200d"
            or unicodedata.category(character) in ("Mn", "Mc", "Me"))


def match_spans(text: str, find: str, *, match_case: bool = False, whole_words: bool = False) -> list:
    """Where ``find`` is in the caption's words: [(start, end), ...] character offsets, as replace_in_caption
    finds them."""
    if not find:
        return []
    if match_case:
        pattern = re.compile(re.escape(find))
    else:
        # Not "match case": also across Urdu / Arabic spelling variants (Arabic or Urdu yeh, kaf and heh, with or
        # without harakat) - the offsets stay offsets in the caption's own words (text_fold.variant_pattern).
        from text_fold import variant_pattern
        source = variant_pattern(find)
        if not source:
            return []
        pattern = re.compile(source, re.IGNORECASE)
    # With whole words, an end of ``find`` that is part of a word must not touch another word character.
    check_before = whole_words and _word_character(find[0])
    check_after = whole_words and _word_character(find[-1])
    spans = []
    match = pattern.search(text, 0)
    while match is not None:
        start, end = match.span()
        if ((check_before and start > 0 and _word_character(text[start - 1]))
                or (check_after and end < len(text) and _word_character(text[end]))):
            match = pattern.search(text, start + 1)
            continue
        spans.append((start, end))
        match = pattern.search(text, end if end > start else end + 1)
    return spans


def replace_in_caption(text: str, find: str, replace: str, *, match_case: bool = False,
                       whole_words: bool = False) -> tuple[str, int]:
    """The caption's words with every match of ``find`` replaced, and how many matches there were. Without
    match_case, capital and small letters match each other; Urdu and Hindi have none, so they are compared as
    written. With whole_words a match must not start or end inside a word (Hindi vowel signs count as part of
    their word)."""
    pieces, count, last = [], 0, 0
    for start, end in match_spans(text, find, match_case=match_case, whole_words=whole_words):
        pieces.append(text[last:start])
        pieces.append(replace)
        last = end
        count += 1
    pieces.append(text[last:])
    return "".join(pieces), count


def _shared(low: int, high: int, count: int) -> list[list[int]]:
    """``count`` words sharing the time from low to high evenly."""
    return [[low + (high - low) * step // count, low + (high - low) * (step + 1) // count] for step in range(count)]


def retimed_words(old_text: str, old_times, new_text: str, duration_ms: int) -> list[list[int]]:
    """Word timings for edited words: words that stay keep their times, changed words share the time of the words
    they replace, words typed in a pause share the pause, words typed where there is no pause share the time of
    the word beside them, and removed words take theirs with them. No timings (the words then share the caption
    evenly) when there were none or they no longer matched."""
    old_words, new_words = old_text.split(), new_text.split()
    if not old_times or len(old_times) != len(old_words) or not new_words:
        return []
    times = [[int(start), int(end)] for start, end in old_times]
    result: list = []
    matcher = difflib.SequenceMatcher(None, old_words, new_words, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            result.extend([list(pair) for pair in times[i1:i2]])
        elif tag == "replace":
            result.extend(_shared(times[i1][0], times[i2 - 1][1], j2 - j1))
        elif tag == "insert":
            low = times[i1 - 1][1] if i1 > 0 else 0
            high = times[i1][0] if i1 < len(times) else max(low, duration_ms)
            # No pause there: the words are filled in below from the word beside them.
            result.extend(_shared(low, high, j2 - j1) if high > low else [None] * (j2 - j1))
    position = 0
    while position < len(result):
        if result[position] is not None:
            position += 1
            continue
        end = position
        while end < len(result) and result[end] is None:
            end += 1
        first, last = (position - 1, end - 1) if position > 0 else (position, end)  # The word before, or after.
        neighbour = result[position - 1] if position > 0 else result[end]
        result[first:last + 1] = _shared(neighbour[0], neighbour[1], last - first + 1)
        position = last + 1
    previous = 0
    for pair in result:  # In order, as the renderer and the validator want them.
        pair[0] = min(MAX_TIME_MS, max(pair[0], previous))
        pair[1] = min(MAX_TIME_MS, max(pair[1], pair[0]))
        previous = pair[0]
    return result


def caption_name(text: str) -> str:
    """A caption's name in the Media Bin: its first line of words, or "Caption" while it has none (as the
    captions.* commands name it)."""
    line = next((line.strip() for line in text.splitlines() if line.strip()), "")
    return line[:80] or "Caption"


def _python_index(text: str, utf16_position: int) -> int:
    """A Qt text position (UTF-16 units) as an index into the Python string (an emoji is one character here)."""
    return len(text.encode("utf-16-le")[:utf16_position * 2].decode("utf-16-le", errors="ignore"))


def _utf16_position(text: str, index: int) -> int:
    return len(text[:index].encode("utf-16-le")) // 2


# ----- the open caption: the one row with real fields

class _CaptionText(QPlainTextEdit):
    """A caption's words. Ctrl+Enter or leaving the box applies them (one change), Esc puts the old words back.
    The box runs right to left for Urdu and Arabic, following the words as they are typed."""
    committed = Signal(str)
    linesChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._shown = ""
        self.setTabChangesFocus(True)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.document().setDocumentMargin(2)
        self.setPlaceholderText(NO_WORDS)
        self.setAccessibleName("Caption words")
        self.setToolTip("The caption's words. Ctrl+Enter or clicking elsewhere applies them; Esc puts the old words "
                        "back. To split the caption, click where it should break and press Split.")
        self.textChanged.connect(self._follow_text)

    def show_text(self, text: str, *, force: bool = False) -> None:
        """Show the caption's words. Words being typed stay, unless force."""
        if self.unsaved() and not force:
            return
        if self.toPlainText() != text:
            self.setPlainText(text)
        self._shown = self.toPlainText()
        self._follow_text()

    def unsaved(self) -> bool:
        return self.toPlainText() != self._shown

    def shown(self) -> str:
        """The words as the project has them (what Esc puts back)."""
        return self._shown

    def cursor_char(self) -> int:
        """Where the text cursor is, as a character offset into the words."""
        return _python_index(self.toPlainText(), self.textCursor().position())

    def set_cursor_char(self, index: int, length: int = 0) -> None:
        text = self.toPlainText()
        cursor = self.textCursor()
        cursor.setPosition(_utf16_position(text, index))
        if length:
            cursor.setPosition(_utf16_position(text, index + length), QTextCursor.MoveMode.KeepAnchor)
        self.setTextCursor(cursor)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            self._finish()
            return
        if event.key() == Qt.Key.Key_Escape and self.unsaved():
            self.setPlainText(self._shown)
            self.moveCursor(QTextCursor.MoveOperation.End)
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().focusOutEvent(event)
        if event.reason() != Qt.FocusReason.PopupFocusReason:  # The box's own right-click menu (Paste...).
            self._finish()

    def _finish(self) -> None:
        text = self.toPlainText()
        if text != self._shown:
            self._shown = text  # Sent once: leaving the box after Ctrl+Enter does not send it again.
            self.committed.emit(text)

    def _follow_text(self) -> None:
        direction = text_direction(self.toPlainText())
        if self.layoutDirection() != direction:
            self.setLayoutDirection(direction)
        # A plain text box lines its words up on the left even when they run right to left, so the side is set too.
        right_to_left = direction == Qt.LayoutDirection.RightToLeft
        side = Qt.AlignmentFlag.AlignRight if right_to_left else Qt.AlignmentFlag.AlignLeft
        option = self.document().defaultTextOption()
        if option.textDirection() != direction or option.alignment() != side:
            option.setTextDirection(direction)
            option.setAlignment(side)
            self.document().setDefaultTextOption(option)
        self.linesChanged.emit()


class _RowEditor(QFrame):
    """The open caption: its number, the play button, the In and Out as timecode, and its words."""

    def __init__(self, panel: "CaptionsPanel", parent=None):
        super().__init__(parent)
        self.panel = panel
        self.clip_id = ""
        metrics = panel.metrics
        self.setObjectName("CaptionRowEditor")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(metrics.margin, metrics.margin_v, metrics.margin, metrics.margin_v)
        layout.setSpacing(metrics.gap)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(metrics.spacing)
        self.number_label = QLabel("")
        self.number_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.number_label.setStyleSheet(f"color: {COLORS['muted']};")
        self.number_label.setAccessibleName("Caption number")
        self.play_button = QToolButton()
        self.play_button.setAutoRaise(True)
        self.play_button.setIcon(panel.style().standardIcon(QStyle.StandardPixmap.SP_MediaPlay))
        self.play_button.setFixedSize(metrics.play_w, metrics.header_h)
        self.play_button.setAccessibleName("Play this caption")
        self.play_button.setToolTip("Play this caption's line, from its In to its Out.")
        self.in_edit = TimecodeEdit()
        self.out_edit = TimecodeEdit()
        for edit, name, tip in ((self.in_edit, "Caption In", "When the caption appears. Its Out stays."),
                                (self.out_edit, "Caption Out", "When the caption goes. Its In stays.")):
            edit.set_range(0, MAX_TIME_MS)
            edit.setAccessibleName(name)
            edit.setToolTip(f"{tip} {edit.toolTip()}")
        self.track_label = QLabel("")
        self.track_label.setStyleSheet(f"color: {COLORS['muted']};")
        self.track_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.track_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        for widget in (self.number_label, self.play_button, self.in_edit, self.out_edit):
            header.addWidget(widget)
        header.addWidget(self.track_label, 1)
        self.text_box = _CaptionText()
        self.text_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout.addLayout(header)
        layout.addWidget(self.text_box)
        self.in_edit.valueChanged.connect(lambda ms: panel._time_entered(self.clip_id, "in", ms))
        self.out_edit.valueChanged.connect(lambda ms: panel._time_entered(self.clip_id, "out", ms))
        self.in_edit.refused.connect(panel._say)
        self.out_edit.refused.connect(panel._say)
        self.play_button.clicked.connect(lambda: panel._play(self.clip_id))
        self.text_box.committed.connect(lambda text: panel._text_committed(self.clip_id, text))
        self.text_box.linesChanged.connect(self._fit_text)

    def show_row(self, row: CaptionRow, fps, several_tracks: bool) -> None:
        """Show the caption; a time or words being typed stay where they are."""
        self.clip_id = row.clip_id
        self.number_label.setFixedWidth(self.panel.metrics.number_w)
        self.number_label.setText(str(row.number))
        for edit, ms in ((self.in_edit, row.start_ms), (self.out_edit, row.end_ms)):
            edit.set_fps(fps)
            edit.set_ms(ms)
            edit.setReadOnly(row.locked)
        self.text_box.setReadOnly(row.locked)
        self.text_box.show_text(row.text)
        label = row.track_name if several_tracks else ""
        if row.locked:
            label = f"{label} (locked)".strip()
        self.track_label.setText(label)
        self.track_label.setToolTip(f"On the track {row.track_name}." + (f" {LOCKED}" if row.locked else ""))
        self._fit_text()

    def show_times(self, row: CaptionRow) -> None:
        """Put the project's times back after a refused change."""
        self.in_edit.set_ms(row.start_ms)
        self.out_edit.set_ms(row.end_ms)

    def typing(self) -> bool:
        return any(widget.hasFocus() for widget in (self.text_box, self.in_edit, self.out_edit))

    def text_width(self) -> int:
        return self.panel.text_width(self.width() or self.panel.view.viewport().width())

    def wanted_height(self) -> int:
        metrics = self.panel.metrics
        lines = self.panel.lines_of(self.text_box.toPlainText(), self.text_width())
        return 2 * metrics.margin_v + metrics.header_h + metrics.gap + metrics.text_height(lines)

    def _fit_text(self) -> None:
        metrics = self.panel.metrics
        lines = self.panel.lines_of(self.text_box.toPlainText(), self.text_width())
        height = metrics.text_height(lines)
        if self.text_box.height() != height or self.text_box.minimumHeight() != height:
            self.text_box.setFixedHeight(height)
            self.panel._editor_resized(self)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        if event.oldSize().width() != event.size().width():
            self._fit_text()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        """The open caption stands out: a lighter row with an accent bar on its left."""
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(COLORS["alternate"]))
        painter.fillRect(QRect(0, 0, 3, self.height()), QColor(COLORS["accent"]))
        painter.setPen(QColor(COLORS["border"]))
        painter.drawLine(0, self.height() - 1, self.width(), self.height() - 1)
        painter.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        """A click on the open caption's own row (not in a field) goes to its In again."""
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            self.panel._seek_caption(self.clip_id)
            return
        super().mousePressEvent(event)


# ----- the list

class _Metrics:
    """The sizes rows are drawn with; the open caption's fields use the same ones, so it does not jump."""

    def __init__(self, panel: QWidget):
        probe = TimecodeEdit()
        probe.ensurePolished()
        metrics = panel.fontMetrics()
        self.font_metrics = metrics
        self.margin, self.margin_v, self.spacing, self.gap = 6, 3, 4, 2
        self.header_h = max(probe.sizeHint().height(), metrics.height() + 6)
        self.time_w = probe.sizeHint().width()
        self.time_pad = 7  # Where a line edit starts its text.
        self.play_w = self.header_h
        self.number_w = metrics.horizontalAdvance("000") + 4
        self.line_h = metrics.lineSpacing()
        self.text_pad_x, self.text_pad_y = 9, 6  # The text box's border, padding and document margin.
        probe.deleteLater()

    def text_height(self, lines: int) -> int:
        return min(MAX_LINES, max(1, lines)) * self.line_h + 2 * self.text_pad_y + 2

    def set_count(self, count: int) -> None:
        self.number_w = self.font_metrics.horizontalAdvance("0" * max(3, len(str(count)))) + 4


class _CaptionModel(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[CaptionRow] = []

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802 - Qt API
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self.rows):
            return None
        row = self.rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return row.text
        if role == Qt.ItemDataRole.AccessibleTextRole:
            return f"Caption {row.number}: {row.text or 'no words yet'}"
        return None

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEditable

    def replace(self, rows: list[CaptionRow]) -> None:
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def refresh(self, rows: list[CaptionRow]) -> None:
        """The same captions with new times or words: repaint, keep the open caption and the scroll place."""
        self.rows = rows
        if rows:
            self.dataChanged.emit(self.index(0), self.index(len(rows) - 1))


class _RowDelegate(QStyledItemDelegate):
    """Draws a caption row and makes the open caption's fields."""

    def __init__(self, panel: "CaptionsPanel"):
        super().__init__(panel)
        self.panel = panel

    def paint(self, painter, option, index) -> None:
        panel = self.panel
        if not 0 <= index.row() < len(panel.model.rows):
            return
        row = panel.model.rows[index.row()]
        metrics = panel.metrics
        rect = option.rect
        painter.save()
        painter.setClipRect(rect)
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(rect, QColor(COLORS["alternate"]))
        if index.row() == panel._lit:
            tint = QColor(COLORS["accent"])
            tint.setAlpha(46)
            painter.fillRect(rect, tint)
            painter.fillRect(QRect(rect.left(), rect.top(), 3, rect.height()), QColor(COLORS["accent"]))
        left = rect.left() + metrics.margin
        top = rect.top() + metrics.margin_v
        middle = Qt.AlignmentFlag.AlignVCenter
        painter.setPen(QColor(COLORS["muted"]))
        painter.drawText(QRect(left, top, metrics.number_w, metrics.header_h), Qt.AlignmentFlag.AlignRight | middle,
                         str(row.number))
        play = panel.play_rect(rect)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(COLORS["muted"]))
        centre, size = QPointF(play.center()), metrics.header_h * 0.22
        painter.drawPolygon(QPolygonF([centre + QPointF(-size * 0.8, -size), centre + QPointF(-size * 0.8, size),
                                       centre + QPointF(size, 0)]))
        painter.setPen(QColor(COLORS["text"] if row.enabled else COLORS["placeholder"]))
        show = time_display()
        times_left = play.right() + 1 + metrics.spacing
        for position, ms in enumerate((row.start_ms, row.end_ms)):
            box = QRect(times_left + position * (metrics.time_w + metrics.spacing), top, metrics.time_w,
                        metrics.header_h)
            painter.drawText(box.adjusted(metrics.time_pad, 0, 0, 0), Qt.AlignmentFlag.AlignLeft | middle,
                             format_tc(ms, panel.fps, show=show))
        label = row.track_name if panel._several_tracks else ""
        if row.locked:
            label = f"{label} (locked)".strip()
        label_left = times_left + 2 * (metrics.time_w + metrics.spacing)
        room = rect.right() - metrics.margin - label_left
        if label and room > 20:
            painter.setPen(QColor(COLORS["muted"]))
            painter.drawText(QRect(label_left, top, room, metrics.header_h), Qt.AlignmentFlag.AlignRight | middle,
                             metrics.font_metrics.elidedText(label, Qt.TextElideMode.ElideRight, room))
        width = rect.width() - 2 * metrics.margin
        lines = panel.lines_of(row.text, panel.text_width(rect.width()))
        box = QRect(left, top + metrics.header_h + metrics.gap, width, metrics.text_height(lines))
        inner = QRectF(box.adjusted(metrics.text_pad_x, metrics.text_pad_y, -metrics.text_pad_x, -metrics.text_pad_y))
        text_option = QTextOption(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        text_option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        text_option.setTextDirection(row.direction)
        if row.text:
            painter.setPen(QColor(COLORS["text"] if row.enabled else COLORS["placeholder"]))
            painter.drawText(inner, row.text, text_option)
        else:
            painter.setPen(QColor(COLORS["placeholder"]))
            painter.drawText(inner, NO_WORDS, text_option)
        painter.setPen(QColor(COLORS["border"]))
        painter.drawLine(rect.left(), rect.bottom(), rect.right(), rect.bottom())
        painter.restore()

    def sizeHint(self, option, index) -> QSize:  # noqa: N802 - Qt API
        panel = self.panel
        if not 0 <= index.row() < len(panel.model.rows):
            return QSize(0, 0)
        row = panel.model.rows[index.row()]
        editor = panel._row_editor
        if editor is not None and editor.clip_id == row.clip_id:
            return QSize(100, max(editor.wanted_height(), editor.sizeHint().height()))
        return QSize(100, panel.row_height(row.text))

    def createEditor(self, parent, option, index):  # noqa: N802 - Qt API
        editor = _RowEditor(self.panel, parent)
        self.panel._row_editor = editor
        return editor

    def setEditorData(self, editor, index) -> None:  # noqa: N802 - Qt API
        rows = self.panel.model.rows
        if 0 <= index.row() < len(rows):
            editor.show_row(rows[index.row()], self.panel.fps, self.panel._several_tracks)

    def setModelData(self, editor, model, index) -> None:  # noqa: N802 - Qt API
        """Nothing: the open caption sends its own commands through the panel."""

    def updateEditorGeometry(self, editor, option, index) -> None:  # noqa: N802 - Qt API
        editor.setGeometry(option.rect)

    def destroyEditor(self, editor, index) -> None:  # noqa: N802 - Qt API
        if self.panel._row_editor is editor:
            self.panel._row_editor = None
        super().destroyEditor(editor, index)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt API
        """The open caption handles its own keys and focus (Tab moves between its fields, not to the next row)."""
        return False


class _CaptionList(QListView):
    """The list of captions: a click on a row's play triangle plays it, a click elsewhere goes to its In."""

    def __init__(self, panel: "CaptionsPanel"):
        super().__init__(panel)
        self.panel = panel

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        position = event.position().toPoint()
        index = self.indexAt(position)
        if (event.button() == Qt.MouseButton.LeftButton and index.isValid()
                and self.panel.play_rect(self.visualRect(index)).contains(position)):
            event.accept()
            self.panel._play_row(index.row())
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        """Enter or F2 on the open caption puts the cursor in its words, all selected, ready to type over."""
        editor = self.panel._row_editor
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_F2) and editor is not None:
            event.accept()
            editor.text_box.setFocus(Qt.FocusReason.OtherFocusReason)
            editor.text_box.selectAll()
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event) -> None:  # noqa: N802 - Qt API
        """Coming into the list opens its first caption (Qt's own rule) without moving the playhead."""
        self.panel._quiet += 1
        try:
            super().focusInEvent(event)
        finally:
            self.panel._quiet -= 1


# ----- the panel

class CaptionsPanel(QWidget):
    """Every caption of the sequence in one list; the window runs the commands it asks for."""
    commandRequested = Signal(str, object)       # command id, its arguments (a dict): ONE undo step
    commandsRequested = Signal(str, object)      # a name for the step, [(command id, arguments), ...]: ONE undo step
    seekRequested = Signal(int)                  # go to this sequence time (ms)
    playRangeRequested = Signal(int, int)        # play the sequence from start_ms to end_ms, then stop
    exportRequested = Signal(str)                # "srt", "vtt", "ass" or "burn"
    autoCaptionsRequested = Signal()             # the window's Auto Captions... (auto_captions_dialog)
    transcriptCaptionsRequested = Signal()       # the window's Captions from Transcript (captions_from_transcript)
    retimeWordsRequested = Signal(str)           # Re-time Words: this caption's words timed from the sound (window)
    scriptImportRequested = Signal(str)          # Import Script...: this script timed to the selected recording

    def __init__(self, parent=None):
        super().__init__(parent)
        self.project = None
        self.playhead_ms = 0
        self.fps = 30
        self.build_count = 0  # How often the list was built anew (moving the playhead never does it).
        self._serial = 0  # Counts set_context calls: did the window take a change and show the result?
        self._building = False
        self._quiet = 0  # Programmatic row changes: no seek.
        self._lit = -1  # The row under the playhead.
        self._current_id = ""
        self._row_editor: _RowEditor | None = None
        self._several_tracks = False
        self._starts: list[int] = []
        self._latest_end: list[int] = []
        self._by_id: dict[str, int] = {}
        self._track_clips: dict[str, list] = {}
        self._first_track = None
        self._looks: list[tuple[tuple, str, int, object]] = []
        self._brand_kit = None
        self._pending_add: set[str] | None = None
        self._pending_replace: dict[str, str] | None = None
        self._height_cache: dict[tuple[str, int], int] = {}
        self._script_dialog: ScriptImportDialog | None = None
        self._translate_dialog: TranslateDialog | None = None
        self._style_dialog: CaptionStyleDialog | None = None
        self.metrics = _Metrics(self)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)
        self._build_tools(layout)
        self._build_find(layout)
        self.message_label = QLabel("")
        self.message_label.setWordWrap(True)
        self.message_label.setStyleSheet(f"color: {COLORS['warning']};")
        self.message_label.setAccessibleName("Why the change was not made")
        self.message_label.hide()
        layout.addWidget(self.message_label)
        self._build_empty(layout)
        self.model = _CaptionModel(self)
        self.delegate = _RowDelegate(self)
        self.view = _CaptionList(self)
        self.view.setModel(self.model)
        self.view.setItemDelegate(self.delegate)
        self.view.setAccessibleName("Captions")
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view.setUniformItemSizes(False)
        self.view.setResizeMode(QListView.ResizeMode.Adjust)
        self.view.setLayoutMode(QListView.LayoutMode.SinglePass)
        self.view.setMinimumWidth(0)
        self.view.setToolTip("Click a caption to go to it and edit it here. The triangle plays its line.")
        self.view.selectionModel().currentChanged.connect(self._current_changed)
        layout.addWidget(self.view, 1)
        self._sync()

    # ----- building
    def _tool(self, text: str, name: str, tip: str, slot) -> QToolButton:
        button = QToolButton()
        button.setText(text)
        button.setAccessibleName(name)
        button.setToolTip(tip)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        button.clicked.connect(slot)
        return button

    def _build_tools(self, layout) -> None:
        tools = QWidget()
        # The app's style sheet colours every widget's text, so a switched-off button needs its grey said here.
        tools.setStyleSheet(f"QToolButton:disabled {{ color: {COLORS['placeholder']}; }}")
        flow = FlowLayout(tools, spacing=4, line_spacing=4)
        self.add_button = self._tool("+", "Add caption", "Add a caption at the playhead (2 seconds, or up to the "
                                     "next caption) and type its words.", self._add_at_playhead)
        self.split_button = self._tool("Split", "Split caption", "Split the open caption at the text cursor: the "
                                       "words after the cursor become the next caption. Word timings go with their "
                                       "words.", self._split)
        self.merge_button = self._tool("Merge", "Merge with next", "Join the open caption with the next one on its "
                                       "track: one caption with both lines' words.", self._merge)
        self.find_button = self._tool("Find", "Find and replace", "Find words in every caption, and replace them.",
                                      self._toggle_find)
        self.find_button.setCheckable(True)
        self.menu_button = QToolButton()
        self.menu_button.setText("≡")
        self.menu_button.setAccessibleName("Captions menu")
        self.menu_button.setToolTip("Export the captions (SRT, WebVTT, ASS) or burn them into a video, make captions "
                                    "from the speech, or give every caption the open caption's look.")
        self.menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu = QMenu(self.menu_button)
        self.export_actions = {}
        for fmt, label, tip in EXPORTS:
            action = self.menu.addAction(label)
            action.setToolTip(tip)
            action.triggered.connect(lambda _checked=False, fmt=fmt: self.exportRequested.emit(fmt))
            self.export_actions[fmt] = action
            if fmt == "ass":
                self.menu.addSeparator()
        self.menu.addSeparator()
        self.menu.addAction("Auto Captions...").triggered.connect(lambda: self.autoCaptionsRequested.emit())
        self.menu.addAction("Captions from Transcript").triggered.connect(
            lambda: self.transcriptCaptionsRequested.emit())
        self.menu.addSeparator()
        self.restyle_action = self.menu.addAction("Give Every Caption This Look")
        self.restyle_action.setToolTip("Every caption takes the open caption's font, colours, outline, box and place. "
                                       "Their words stay.")
        self.restyle_action.triggered.connect(self._restyle_from_current)
        self.menu.addSeparator()
        self.retime_action = self.menu.addAction("Re-time Words")
        self.retime_action.setToolTip(RETIME_TIP)
        self.retime_action.triggered.connect(self._retime_words)
        self.script_action = self.menu.addAction("Import Script...")
        self.script_action.setToolTip(SCRIPT_TIP)
        self.script_action.triggered.connect(self._import_script)
        self.menu.setToolTipsVisible(True)
        self.menu_button.setMenu(self.menu)
        self.translate_button = self._tool("Translate...", "Translate captions", TRANSLATE_TIP, self._translate)
        self.emphasise_button = self._tool("Emphasise key words", "Emphasise key words", EMPHASISE_TIP,
                                           self._emphasise)
        self.style_button = self._tool("Style...", "Caption style", STYLE_TIP, self._choose_style)
        for widget in (self.add_button, self.split_button, self.merge_button, self.find_button, self.menu_button,
                       self.style_button, self.translate_button, self.emphasise_button):
            flow.addWidget(widget)
        layout.addWidget(tools)
        look_row = QWidget()
        line = QHBoxLayout(look_row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(6)
        look_label = QLabel("Look")
        self.look_combo = QComboBox()
        self.look_combo.setAccessibleName("Caption look")
        self.look_combo.setToolTip("Give every caption one look: one of the looks the captions have now, or the "
                                   "Brand Kit's caption look. Their words and times stay. One undo.")
        self.look_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.look_combo.setMinimumContentsLength(8)
        self.look_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.look_combo.activated.connect(self._look_chosen)
        look_label.setBuddy(self.look_combo)
        line.addWidget(look_label)
        line.addWidget(self.look_combo, 1)
        self.look_row = look_row
        layout.addWidget(look_row)

    def _build_find(self, layout) -> None:
        self.find_bar = QWidget()
        grid = QGridLayout(self.find_bar)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(4)
        self.find_edit = QLineEdit()
        self.find_edit.setPlaceholderText("Words to find")
        self.find_edit.setAccessibleName("Find")
        self.find_edit.setToolTip("The words to find in every caption. Enter goes to the next caption that has them.")
        self.find_edit.setClearButtonEnabled(True)
        self.replace_edit = QLineEdit()
        self.replace_edit.setPlaceholderText("Replace with")
        self.replace_edit.setAccessibleName("Replace with")
        self.replace_edit.setToolTip("What the found words become. Leave it empty to take them out.")
        self.case_box = QCheckBox("Match case")
        self.case_box.setToolTip("Capital and small letters must match. Urdu and Hindi are always compared as "
                                 "written.")
        self.words_box = QCheckBox("Whole words")
        self.words_box.setToolTip("Only whole words match: finding \"in\" does not change \"inside\".")
        self.next_button = QPushButton("Next")
        self.next_button.setToolTip("Go to the next caption that has the words.")
        self.replace_button = QPushButton("Replace all")
        self.replace_button.setToolTip("Replace the words in every caption. One undo puts them all back.")
        self.find_count = QLabel("")
        self.find_count.setProperty("role", "hint")
        self.find_count.setWordWrap(True)
        self.find_count.setAccessibleName("How many captions have the words")
        grid.addWidget(QLabel("Find"), 0, 0)
        grid.addWidget(self.find_edit, 0, 1)
        grid.addWidget(QLabel("Replace"), 1, 0)
        grid.addWidget(self.replace_edit, 1, 1)
        ticks = QWidget()
        flow = FlowLayout(ticks, spacing=8, line_spacing=2)
        for widget in (self.case_box, self.words_box, self.next_button, self.replace_button):
            flow.addWidget(widget)
        grid.addWidget(ticks, 2, 0, 1, 2)
        grid.addWidget(self.find_count, 3, 0, 1, 2)
        grid.setColumnStretch(1, 1)
        self.find_edit.textChanged.connect(self._find_changed)
        self.case_box.toggled.connect(self._find_changed)
        self.words_box.toggled.connect(self._find_changed)
        self.find_edit.returnPressed.connect(self._find_next)
        self.next_button.clicked.connect(self._find_next)
        self.replace_button.clicked.connect(self._replace_all)
        self.find_bar.hide()
        layout.addWidget(self.find_bar)

    def _build_empty(self, layout) -> None:
        self.empty_box = QWidget()
        column = QVBoxLayout(self.empty_box)
        column.setContentsMargins(0, 8, 0, 0)
        column.setSpacing(6)
        self.empty_label = QLabel(EMPTY_TEXT)
        self.empty_label.setProperty("role", "hint")
        self.empty_label.setWordWrap(True)
        column.addWidget(self.empty_label)
        self.auto_button = QPushButton("Auto Captions...")
        self.auto_button.setToolTip("Listen to the talk and write captions, with each spoken word lit as it is said "
                                    "(the same as Auto Captions in the Edit menu, Ctrl+Shift+C).")
        self.auto_button.clicked.connect(lambda: self.autoCaptionsRequested.emit())
        self.transcript_button = QPushButton("Captions from Transcript")
        self.transcript_button.setToolTip("Turn the selected clip's transcript into captions, one line each. Select "
                                          "the talk clip on the timeline first.")
        self.transcript_button.clicked.connect(lambda: self.transcriptCaptionsRequested.emit())
        self.script_button = QPushButton("Import Script...")
        self.script_button.setToolTip(SCRIPT_TIP)
        self.script_button.clicked.connect(self._import_script)
        for button in (self.auto_button, self.transcript_button, self.script_button):
            button.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            column.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
        column.addStretch(1)
        layout.addWidget(self.empty_box, 1)

    # ----- the context
    def set_context(self, project, playhead_ms: int, fps) -> None:
        """Show the captions of ``project`` with the playhead at ``playhead_ms`` and times in frames of ``fps`` (the
        sequence rate). The open caption, the place in the list and words being typed stay."""
        self._serial += 1
        old_ids = [row.clip_id for row in self.model.rows]
        old_texts = [row.text for row in self.model.rows]
        rows = caption_rows(project) if project is not None else []
        ids = [row.clip_id for row in rows]
        typed = self._typed()
        self.project, self.playhead_ms, self.fps = project, int(playhead_ms), fps
        self._index(project, rows)
        self._building = True
        try:
            if ids == old_ids and rows:
                self.model.refresh(rows)  # The view gives the open caption its new times and words.
                if [row.text for row in rows] != old_texts:
                    self.delegate.sizeHintChanged.emit(self.model.index(0))
            else:
                self._rebuild(rows, typed)
            self._lit = self._row_at(self.playhead_ms)
            self._sync()
        finally:
            self._building = False
        self._after_change(set(old_ids), ids)

    def update_playhead(self, playhead_ms: int) -> None:
        """The playhead moved: light the caption under it and scroll to it (not while a caption is being typed).
        Nothing is rebuilt; two rows are repainted."""
        self.playhead_ms = int(playhead_ms)
        lit = self._row_at(self.playhead_ms)
        if lit == self._lit:
            return
        old, self._lit = self._lit, lit
        for row in (old, lit):
            if 0 <= row < len(self.model.rows):
                self.view.update(self.model.index(row))
        editor = self._row_editor
        if lit >= 0 and not (editor is not None and editor.typing()):
            self.view.scrollTo(self.model.index(lit), QAbstractItemView.ScrollHint.EnsureVisible)

    def set_brand_kit(self, kit: dict | None) -> None:
        """The project's Brand Kit (BrandKitStore.resolved, or None): its caption look joins the Look list."""
        self._brand_kit = kit
        self._sync_looks()

    def select_caption(self, clip_id: str, *, edit: bool = False) -> bool:
        """Open the caption ``clip_id`` and scroll to it (a caption double-clicked on the timeline). With edit, the
        cursor goes into its words, all selected. False when it is not a caption in the list."""
        row = self._by_id.get(clip_id)
        if row is None:
            return False
        self._set_current(row)
        self.view.scrollTo(self.model.index(row), QAbstractItemView.ScrollHint.PositionAtCenter)
        editor = self._row_editor
        if edit and editor is not None:
            editor.text_box.setFocus(Qt.FocusReason.OtherFocusReason)
            editor.text_box.selectAll()
        return True

    def current_caption(self) -> str:
        """The open caption's clip id ("" when none is open)."""
        return self._current_id if self._current_id in self._by_id else ""

    def lit_caption(self) -> str:
        """The clip id of the caption under the playhead ("" when there is none)."""
        return self.model.rows[self._lit].clip_id if 0 <= self._lit < len(self.model.rows) else ""

    def rows(self) -> list[CaptionRow]:
        """The captions as listed, in order."""
        return list(self.model.rows)

    def row_editor(self) -> _RowEditor | None:
        """The open caption's fields (None when no caption is open)."""
        return self._row_editor

    def message(self) -> str:
        """The sentence saying why the last change was not made ("" when it was)."""
        return self.message_label.text()

    def looks(self) -> list[tuple[str, int]]:
        """The looks the captions have now: (a few words describing it, how many captions have it)."""
        return [(describe_look(graphic), count) for _key, _clip_id, count, graphic in self._looks]

    # ----- sizes
    def text_width(self, row_width: int) -> int:
        metrics = self.metrics
        return max(20, row_width - 2 * metrics.margin - 2 * metrics.text_pad_x)

    def lines_of(self, text: str, width: int) -> int:
        """How many lines the words take at this width (the drawn row and the text box agree)."""
        key = (text, width)
        lines = self._height_cache.get(key)
        if lines is None:
            if len(self._height_cache) > 20000:
                self._height_cache.clear()
            metrics = self.metrics.font_metrics
            flags = Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft
            height = metrics.boundingRect(QRect(0, 0, width, 1 << 20), flags, text or NO_WORDS).height()
            lines = max(1, round((height + metrics.leading()) / metrics.lineSpacing()))
            self._height_cache[key] = lines
        return lines

    def row_height(self, text: str) -> int:
        metrics = self.metrics
        width = self.view.viewport().width()
        return (2 * metrics.margin_v + metrics.header_h + metrics.gap
                + metrics.text_height(self.lines_of(text, self.text_width(width))))

    def play_rect(self, row_rect: QRect) -> QRect:
        """Where a row's play triangle is (the open caption's play button sits in the same place)."""
        metrics = self.metrics
        left = row_rect.left() + metrics.margin + metrics.number_w + metrics.spacing
        return QRect(left, row_rect.top() + metrics.margin_v, metrics.play_w, metrics.header_h)

    def _editor_resized(self, editor: _RowEditor) -> None:
        row = self._by_id.get(editor.clip_id)
        if row is not None:
            self.delegate.sizeHintChanged.emit(self.model.index(row))

    # ----- the list's state
    def _index(self, project, rows: list[CaptionRow]) -> None:
        self._by_id = {row.clip_id: position for position, row in enumerate(rows)}
        self._starts = [row.start_ms for row in rows]
        self._latest_end, latest = [], -1
        for row in rows:
            latest = max(latest, row.end_ms)
            self._latest_end.append(latest)
        self._several_tracks = len({row.track_id for row in rows}) > 1
        self.metrics.set_count(len(rows))
        self._track_clips, self._first_track = {}, None
        if project is None:
            return
        tracks = [track for track in project.tracks if is_caption_track(track)]
        self._first_track = tracks[0] if tracks else None
        wanted = {track.id for track in tracks}
        for clip in project.clips:
            if clip.track_id in wanted:
                self._track_clips.setdefault(clip.track_id, []).append(clip)
        for clips in self._track_clips.values():
            clips.sort(key=lambda clip: clip.start_ms)

    def _row_at(self, ms: int) -> int:
        """The caption under the time: the latest one that started and has not ended (-1 for none)."""
        position = bisect_right(self._starts, ms) - 1
        while position >= 0 and self._latest_end[position] > ms:
            if self.model.rows[position].end_ms > ms:
                return position
            position -= 1
        return -1

    def _typed(self):
        """Words being typed in the open caption, kept across a rebuild: (clip id, the words shown before, the words
        typed, the cursor, focus)."""
        editor = self._row_editor
        if editor is None or not editor.text_box.unsaved():
            return None
        box = editor.text_box
        return editor.clip_id, box.shown(), box.toPlainText(), box.textCursor().position(), box.hasFocus()

    def _rebuild(self, rows: list[CaptionRow], typed) -> None:
        self.build_count += 1
        self.model.replace(rows)  # Closes the open caption's fields; they reopen below.
        row = self._by_id.get(self._current_id)
        if row is None:
            return
        self._set_current(row)
        editor = self._row_editor
        # The typed words come back unless the command changed this caption's words (a Split or Merge used them).
        if typed and editor is not None and typed[0] == editor.clip_id and typed[1] == self.model.rows[row].text:
            _clip_id, _shown, text, position, focused = typed
            editor.text_box.setPlainText(text)  # Still unsaved: leaving the box sends it.
            cursor = editor.text_box.textCursor()
            cursor.setPosition(min(position, len(text.encode("utf-16-le")) // 2))
            editor.text_box.setTextCursor(cursor)
            if focused:
                editor.text_box.setFocus(Qt.FocusReason.OtherFocusReason)

    def _set_current(self, row: int) -> None:
        """Open a caption without going to it (the window or the panel chose it, not a click)."""
        self._quiet += 1
        try:
            index = self.model.index(row)
            if self.view.currentIndex() == index:
                self._open_editor(index)
            else:
                self.view.selectionModel().setCurrentIndex(index, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        finally:
            self._quiet -= 1

    def _open_editor(self, index) -> None:
        if not self.view.isPersistentEditorOpen(index):
            self.view.openPersistentEditor(index)
        self.delegate.sizeHintChanged.emit(index)

    def _current_changed(self, current, previous) -> None:
        if previous.isValid() and self.view.isPersistentEditorOpen(previous):
            self.view.closePersistentEditor(previous)
            self.delegate.sizeHintChanged.emit(previous)
        if not current.isValid() or not 0 <= current.row() < len(self.model.rows):
            self._current_id = ""
            return
        row = self.model.rows[current.row()]
        if row.clip_id != self._current_id:
            self._say("")
        self._current_id = row.clip_id
        self._open_editor(current)
        if not self._quiet and not self._building:
            self.seekRequested.emit(row.start_ms)

    def _after_change(self, old_ids: set[str], ids: list[str]) -> None:
        """After the window ran a command: open the caption + just made, report what Replace all changed."""
        pending, self._pending_add = self._pending_add, None
        if pending is not None:
            first = self._first_track.id if self._first_track is not None else ""
            made = [clip_id for clip_id in ids if clip_id not in old_ids
                    and self.model.rows[self._by_id[clip_id]].track_id == first]
            if len(made) == 1:
                self.select_caption(made[0], edit=True)
        replaced, self._pending_replace = self._pending_replace, None
        if replaced:
            texts = {row.clip_id: row.text for row in self.model.rows}
            if all(texts.get(clip_id) == text for clip_id, text in replaced.items()):
                count = len(replaced)
                self.find_count.setText(f"Replaced the words in {count} caption{'s' if count != 1 else ''}. "
                                        "One undo puts them back.")

    # ----- showing
    def _sync(self) -> None:
        has_rows = bool(self.model.rows)
        self.empty_box.setVisible(not has_rows)
        self.view.setVisible(has_rows)
        self.add_button.setEnabled(self.project is not None)
        for widget in (self.split_button, self.merge_button, self.find_button, self.look_combo,
                       self.translate_button, self.emphasise_button):
            widget.setEnabled(has_rows)
        if not has_rows and self.find_button.isChecked():
            self.find_button.setChecked(False)
            self.find_bar.hide()
        worded = any(row.text.strip() for row in self.model.rows)
        for action in self.export_actions.values():
            action.setEnabled(worded)
        self.restyle_action.setEnabled(len(self.model.rows) > 1)
        self._sync_looks()
        self._count_matches()

    def _sync_looks(self) -> None:
        looks: dict[tuple, list] = {}
        if self.project is not None:
            for row in self.model.rows:
                key = next((known for known in looks if same_look(known, row.look)), None)
                if key is None:
                    looks[row.look] = [row.clip_id, 1]
                elif key[_FONT_SLOT] == URDU_LOOK_FONT and row.look[_FONT_SLOT] != URDU_LOOK_FONT:
                    looks[row.look] = [row.clip_id, looks.pop(key)[1] + 1]  # Named by an English caption's look.
                else:
                    looks[key][1] += 1
        self._looks = []
        for key, (clip_id, count) in looks.items():
            self._looks.append((key, clip_id, count, self._graphic(clip_id)))
        combo = self.look_combo
        combo.blockSignals(True)
        combo.clear()
        if len(self._looks) != 1:
            combo.addItem("Several looks: choose one for every caption" if self._looks else "No captions yet", None)
        for number, (_key, clip_id, count, graphic) in enumerate(self._looks, start=1):
            plural = "s" if count != 1 else ""
            combo.addItem(self._swatch(graphic), f"Look {number}: {describe_look(graphic)} ({count} caption{plural})",
                          ("look", clip_id))
        if self._brand_kit and self._looks:
            combo.addItem(f"Brand Kit: {self._brand_kit.get('name') or 'caption look'}", ("brand", ""))
        combo.setCurrentIndex(0)
        combo.blockSignals(False)

    @staticmethod
    def _swatch(graphic) -> QIcon:
        pixmap = QPixmap(14, 14)
        pixmap.fill(QColor(graphic.background or COLORS["base"]))
        painter = QPainter(pixmap)
        painter.fillRect(3, 3, 8, 8, QColor(graphic.color))
        painter.setPen(QColor(COLORS["border_strong"]))
        painter.drawRect(0, 0, 13, 13)
        painter.end()
        return QIcon(pixmap)

    def _say(self, text: str) -> None:
        self.message_label.setText(text)
        self.message_label.setVisible(bool(text))

    # ----- looking things up
    def _row(self, clip_id: str) -> CaptionRow | None:
        position = self._by_id.get(clip_id)
        return self.model.rows[position] if position is not None else None

    def _current_row(self) -> CaptionRow:
        row = self._row(self._current_id)
        if row is None:
            raise _Refused(NO_ROW)
        return row

    def _graphic(self, clip_id: str):
        clip = self.project.clip(clip_id)
        return self.project.source(clip.source_id).graphic

    def _under_frames(self, length_ms: int, frames: int = 1) -> bool:
        """True when ``length_ms`` is shorter than ``frames`` frames of the sequence (exact, as the commands
        count them: one frame at 30 fps is 33.3 ms)."""
        return length_ms * exact_rate(self.fps) < 1000 * frames

    def _run(self, build, label: str = "") -> bool:
        """Ask for the commands ``build`` makes, or show why they cannot be made. False when it was refused."""
        if self.project is None:
            return True
        try:
            commands = build()
        except (_Refused, ValueError) as refusal:
            self._say(str(refusal))
            return False
        self._say("")
        if not commands:
            return True
        if len(commands) == 1:
            self.commandRequested.emit(commands[0][0], commands[0][1])
        else:
            self.commandsRequested.emit(label, commands)
        return True

    def _text_command(self, row: CaptionRow, text: str):
        """graphic.update with the caption's own graphic and new words (its word timings follow their words), or
        None when the words did not change."""
        graphic = self._graphic(row.clip_id)
        if graphic.text == text:
            return None
        if row.locked:
            raise _Refused(LOCKED)
        if len(text) > MAX_CUE_TEXT:
            raise _Refused(TOO_LONG)
        changed = deepcopy(graphic)
        changed.text = text
        changed.word_times = retimed_words(graphic.text, graphic.word_times, text, row.end_ms - row.start_ms)
        validate_graphic(changed)
        args = {"clip_id": row.clip_id, "graphic": changed}
        source = self.project.source(self.project.clip(row.clip_id).source_id)
        if source.name in (graphic.text[:80], caption_name(graphic.text)):
            args["name"] = caption_name(text)  # The Media Bin name was the old words: it follows them.
        return "graphic.update", args

    def _typed_command(self, row: CaptionRow) -> list:
        """The open caption's unsaved words as a command to run first (Split and Merge use the words on screen)."""
        editor = self._row_editor
        if editor is None or editor.clip_id != row.clip_id or not editor.text_box.unsaved():
            return []
        command = self._text_command(row, editor.text_box.toPlainText())
        return [command] if command else []

    # ----- changes
    def _seek_caption(self, clip_id: str) -> None:
        row = self._row(clip_id)
        if row is not None:
            self.seekRequested.emit(row.start_ms)

    def _play(self, clip_id: str) -> None:
        row = self._row(clip_id)
        if row is not None:
            self.playRangeRequested.emit(row.start_ms, row.end_ms)

    def _play_row(self, position: int) -> None:
        """The play triangle of a row in the list: open that caption and play its line."""
        self._set_current(position)
        self._play(self.model.rows[position].clip_id)

    def _text_committed(self, clip_id: str, text: str) -> None:
        if self._building:
            return
        row = self._row(clip_id)
        if row is None:
            return

        def build():
            command = self._text_command(row, text)
            return [command] if command else []
        serial = self._serial
        self._run(build)
        editor = self._row_editor
        if serial == self._serial and editor is not None and editor.clip_id == clip_id:
            # Refused here or by the window (which then shows nothing new): the project's words show again.
            editor.text_box.show_text(row.text, force=True)

    def _time_entered(self, clip_id: str, which: str, ms: int) -> None:
        if self._building:
            return
        row = self._row(clip_id)
        if row is None:
            return

        def build():
            start, end = (int(ms), row.end_ms) if which == "in" else (row.start_ms, int(ms))
            if (start, end) == (row.start_ms, row.end_ms):
                return []
            if row.locked:
                raise _Refused(LOCKED)
            if end <= start:
                raise _Refused(IN_AFTER_OUT if which == "in" else OUT_BEFORE_IN)
            if self._under_frames(end - start):
                raise _Refused(TOO_SHORT)
            for other in self._track_clips.get(row.track_id, ()):
                if other.id != clip_id and other.start_ms < end and start < other.end_ms:
                    neighbour = self._row(other.id)
                    raise _Refused(OVERLAP_CAPTION.format(number=neighbour.number) if neighbour else OVERLAP_CLIP)
            return [("captions.set_times", {"clip_id": clip_id, "start_ms": start, "end_ms": end})]
        serial = self._serial
        self._run(build)
        editor = self._row_editor
        if serial == self._serial and editor is not None and editor.clip_id == clip_id:
            editor.show_times(row)  # Refused here or by the window: the project's times show again.

    def _add_at_playhead(self) -> None:
        at = self.playhead_ms

        def build():
            track = self._first_track
            if track is not None:
                if track.locked:
                    raise _Refused(LOCKED_ADD)
                lane = self._track_clips.get(track.id, ())
                if any(clip.start_ms <= at < clip.end_ms for clip in lane):
                    raise _Refused(NO_ROOM)
                end = min([at + DEFAULT_LENGTH_MS, *(clip.start_ms for clip in lane if clip.start_ms > at)])
                if self._under_frames(end - at):
                    raise _Refused(NO_ROOM_BEFORE_NEXT)
            return [("captions.add", {"at_ms": at})]
        self._pending_add = set(self._by_id)  # Set first: the window answers before emit returns.
        if not self._run(build):
            self._pending_add = None

    def _split(self) -> None:
        def build():
            row = self._current_row()
            if row.locked:
                raise _Refused(LOCKED)
            editor = self._row_editor
            text = editor.text_box.toPlainText() if editor is not None else row.text
            at = editor.text_box.cursor_char() if editor is not None else 0
            if not text[:at].strip() or not text[at:].strip():
                raise _Refused(NO_SPLIT)
            if self._under_frames(row.end_ms - row.start_ms, 2):
                raise _Refused(TOO_SHORT_TO_SPLIT)
            return self._typed_command(row) + [("captions.split", {"clip_id": row.clip_id, "at_char": at})]
        self._run(build, "Split caption")

    def _merge(self) -> None:
        def build():
            row = self._current_row()
            later = [clip for clip in self._track_clips.get(row.track_id, ())
                     if clip.id != row.clip_id and clip.start_ms >= row.end_ms]
            if not later:
                raise _Refused(NO_NEXT)
            if row.locked:
                raise _Refused(LOCKED)
            if self._row(min(later, key=lambda clip: (clip.start_ms, clip.id)).id) is None:
                raise _Refused(NOT_A_CAPTION_NEXT)
            return self._typed_command(row) + [("captions.merge", {"clip_id": row.clip_id})]
        self._run(build, "Merge captions")

    def _restyle_from_current(self) -> None:
        def build():
            row = self._current_row()
            if any(other.locked for other in self.model.rows):
                raise _Refused(LOCKED_SOME)
            if all(same_look(other.look, row.look) for other in self.model.rows):
                raise _Refused(SAME_LOOK)
            return [("captions.restyle", {"from_clip_id": row.clip_id})]
        self._run(build)

    # ----- the forced aligner (forced_aligner.py): the window listens to the sound and runs the command
    def _retime_words(self) -> None:
        """Re-time Words: the open caption's words get exact spoken times. Words typed but not saved go first (one
        command), then the window measures the times and runs caption.retime_words."""
        try:
            row = self._current_row()
            if row.locked:
                raise _Refused(LOCKED)
            if not row.text.split():
                raise _Refused(NO_WORDS_TO_TIME)
            typed = self._typed_command(row)
        except (_Refused, ValueError) as refusal:
            self._say(str(refusal))
            return
        self._say("")
        if typed:
            self.commandRequested.emit(typed[0][0], typed[0][1])
        self.retimeWordsRequested.emit(row.clip_id)

    def _import_script(self) -> None:
        """Import Script...: the pasted script goes to the window, which times it to the selected recording."""
        dialog = ScriptImportDialog(self)
        self._script_dialog = dialog
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            text = dialog.text()
        finally:
            self._script_dialog = None
            dialog.deleteLater()
        if not text.split():
            self._say(NO_SCRIPT)
            return
        self._say("")
        self.scriptImportRequested.emit(text)

    def _look_chosen(self, index: int) -> None:
        choice = self.look_combo.itemData(index)
        if not choice:
            return

        def build():
            rows = self.model.rows
            if not rows:
                raise _Refused(NO_CAPTIONS_FOR_LOOK)
            if any(row.locked for row in rows):
                raise _Refused(LOCKED_SOME)
            kind, clip_id = choice
            if kind == "look":
                model = self._row(clip_id)
                if model is None or all(same_look(row.look, model.look) for row in rows):
                    raise _Refused(SAME_LOOK)
                return [("captions.restyle", {"from_clip_id": clip_id})]
            import brand_kit
            first = rows[0]
            graphic = deepcopy(self._graphic(first.clip_id))
            brand_kit.style_graphic(self._brand_kit, graphic, "caption")
            validate_graphic(graphic)
            look = look_of(graphic)
            if all(same_look(row.look, look) for row in rows):
                raise _Refused(SAME_LOOK)
            commands = []
            if look != first.look:
                commands.append(("graphic.update", {"clip_id": first.clip_id, "graphic": graphic}))
            if len(rows) > 1:
                commands.append(("captions.restyle", {"from_clip_id": first.clip_id}))
            return commands
        self._run(build, "Caption look")
        self._sync_looks()  # The list shows the project's looks again (the window's answer updates it).

    # ----- translation and key-word emphasis (caption_translate.py, caption_emphasis.py)
    def _typed_first(self) -> list:
        """The open caption's unsaved words as a command to run first, or nothing."""
        row = self._row(self._current_id)
        return self._typed_command(row) if row is not None else []

    def _translate(self) -> None:
        """Translate...: the dialog's choice becomes ONE captions.translate command (the window runs it with this
        video's translation engine)."""
        if self.project is None or not self.model.rows:
            return
        open_id = self.current_caption()
        source = "ur" if any(row.direction == Qt.LayoutDirection.RightToLeft for row in self.model.rows) else "en"
        # R14: the first of this video's caption languages (the window sets video_languages) that is not the source.
        chosen = self.video_languages() if callable(getattr(self, "video_languages", None)) else {}
        from caption_translate import default_target
        target = default_target(source, (chosen or {}).get("caption"))
        dialog = TranslateDialog(self, has_open=bool(open_id), target=target)
        self._translate_dialog = dialog
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            choice = dialog.choice()
        finally:
            self._translate_dialog = None
            dialog.deleteLater()
        self.send_translate(choice)

    def send_translate(self, choice: dict) -> bool:
        """Ask for captions.translate with ``choice`` ({"language", "scope": "all" / "open", "position"})."""
        def build():
            args = {"language": choice.get("language", "en"), "position": choice.get("position", "above")}
            if choice.get("scope") == "open":
                args["clip_ids"] = [self._current_row().clip_id]
            return self._typed_first() + [("captions.translate", args)]
        return self._run(build, "Translate captions")

    def _emphasise(self) -> None:
        """Emphasise key words: ONE captions.emphasise command, in the Brand Kit's accent colour when there is one."""
        def build():
            rows = self.model.rows
            if not rows:
                raise _Refused(NO_CAPTIONS_FOR_LOOK)
            if any(row.locked for row in rows):
                raise _Refused(LOCKED_SOME)
            args = {}
            accent = ((self._brand_kit or {}).get("colors") or {}).get("accent", "")
            if isinstance(accent, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", accent):
                args["color"] = accent.lower()
            return self._typed_first() + [("captions.emphasise", args)]
        self._run(build, "Emphasise key words")

    # ----- the caption style library (caption_styles.py)
    def _choose_style(self) -> None:
        """Style...: the dialog's choice becomes ONE captions.apply_style command."""
        if self.project is None or not self.model.rows:
            self._say(NO_CAPTIONS_FOR_LOOK)
            return
        language = "ur" if any(row.direction == Qt.LayoutDirection.RightToLeft for row in self.model.rows) else "en"
        current = ""
        row = self._row(self._current_id) or self.model.rows[0]
        graphic = self._graphic(row.clip_id)
        if graphic is not None:
            current = getattr(graphic, "caption_style", "")
        dialog = CaptionStyleDialog(self, language=language, current=current)
        self._style_dialog = dialog
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            choice = dialog.choice()
        finally:
            self._style_dialog = None
            dialog.deleteLater()
        self.send_style(choice)

    def send_style(self, choice: dict) -> bool:
        """Ask for captions.apply_style with ``choice`` ({"style", "options"}) on every caption."""
        def build():
            rows = self.model.rows
            if not rows:
                raise _Refused(NO_CAPTIONS_FOR_LOOK)
            if any(row.locked for row in rows):
                raise _Refused(LOCKED_SOME)
            args = {"style": choice["style"]}
            if choice.get("options"):
                args["options"] = dict(choice["options"])
            return self._typed_first() + [("captions.apply_style", args)]
        return self._run(build, "Caption style")

    # ----- find and replace
    def _toggle_find(self, opened: bool) -> None:
        self.find_bar.setVisible(bool(opened))
        if opened:
            self.find_edit.setFocus(Qt.FocusReason.OtherFocusReason)
            self.find_edit.selectAll()

    def open_find(self) -> None:
        """Open find and replace with the cursor in the Find box."""
        self.find_button.setChecked(True)
        self._toggle_find(True)

    def _options(self) -> dict:
        return {"match_case": self.case_box.isChecked(), "whole_words": self.words_box.isChecked()}

    def _find_changed(self, *_args) -> None:
        self._count_matches()

    def _count_matches(self) -> None:
        find = self.find_edit.text()
        if not find:
            self.find_count.setText("")
            return
        options = self._options()
        matches = captions = 0
        for row in self.model.rows:
            count = len(match_spans(row.text, find, **options))
            if count:
                matches += count
                captions += 1
        if not matches:
            self.find_count.setText(NONE_FOUND)
            return
        self.find_count.setText(f"{matches} match{'es' if matches != 1 else ''} in {captions} "
                                f"caption{'s' if captions != 1 else ''}.")

    def _find_next(self) -> None:
        find = self.find_edit.text()
        if not find:
            self._say(FIND_FIRST)
            return
        rows = self.model.rows
        start = self._by_id.get(self._current_id, -1) + 1
        for step in range(len(rows)):
            row = rows[(start + step) % len(rows)]
            spans = match_spans(row.text, find, **self._options())
            if not spans:
                continue
            self._say("")
            self.select_caption(row.clip_id)
            self.seekRequested.emit(row.start_ms)
            editor = self._row_editor
            if editor is not None:
                editor.text_box.set_cursor_char(spans[0][0], spans[0][1] - spans[0][0])
            return
        self._say(NONE_FOUND)

    def _replace_all(self) -> None:
        find, replace = self.find_edit.text(), self.replace_edit.text()

        def build():
            if not find:
                raise _Refused(FIND_FIRST)
            changes = {}
            for row in self.model.rows:
                text, count = replace_in_caption(row.text, find, replace, **self._options())
                if count and text != row.text:
                    changes[row.clip_id] = text
            if not changes:
                raise _Refused(NOT_FOUND)
            if any(self._row(clip_id).locked for clip_id in changes):
                raise _Refused(LOCKED_SOME)
            self._pending_replace = changes  # Set first: the window answers before emit returns.
            return [("captions.replace_text", {"find": find, "replace": replace, **self._options()})]
        if not self._run(build):
            self._pending_replace = None


__all__ = ["CaptionsPanel", "CaptionRow", "EMPTY_TEXT", "ScriptImportDialog", "TranslateDialog", "caption_rows",
           "is_caption_clip", "is_caption_track", "match_spans", "replace_in_caption", "retimed_words", "text_direction"]
