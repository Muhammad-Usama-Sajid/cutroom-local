"""The Asset Hub panel (PySide6): the docked panel of the extension (docs/ASSET_HUB.md section 5).

Top to bottom: the search box with its Search button; the kind buttons (Photos, Video, Icons, Sounds, Textures,
one at a time); the source chips (the library always on; an online source on when it needs no key or has one;
Keys... opens the key dialog); the results grid (thumbnail, title, creator and the licence badge: green "free",
amber "credit required", grey "NC"); the buttons for the chosen result (Add to Library, Add to Timeline,
Finish..., Generate..., Copy Credits, Import From Browser Download...); the status line.

Everything slow (a search, the thumbnails, a fetch, a finish, a generation, a browser import) runs through
``api.run_job`` on a worker thread; only the finished result touches the widgets, on the UI thread. The logic is
the ``hub`` object (hub.py), built on the same api; the panel takes it in its constructor and never imports it.
Every refusal the hub raises (``hub.HubError``, a ValueError) is shown as its sentence in the status line and
through ``api.show_status``, never as a traceback. The panel stays usable at 320 px wide: it docks beside the
inspector.
"""

from __future__ import annotations

from pathlib import Path
import re

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QColorDialog, QComboBox, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout,
                               QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem, QPlainTextEdit,
                               QPushButton, QToolButton, QVBoxLayout, QWidget)

KIND_BUTTONS = (("Photos", "photo"), ("Video", "video"), ("Icons", "icon"), ("Sounds", "audio"),
                ("Textures", "texture"))
BADGE_FREE = ("free", "#3da35d")
BADGE_CREDIT = ("credit required", "#d8a21a")
BADGE_NC = ("NC", "#8a9099")
ASPECTS = ("none", "16:9", "9:16", "1:1")
ANIMATIONS = ("none", "pop-in", "ken-burns", "icon-spin")
SIZES = ("16:9", "9:16", "1024x1024")
SEARCH_LIMIT = 24
THUMBNAIL_BATCH = 6        # A few thumbnails per job: the first ones show while the rest still load.
ICON_SIZE = QSize(96, 72)
GRID_SIZE = QSize(100, 130)
INDEX_ROLE = Qt.ItemDataRole.UserRole
BADGE_ROLE = Qt.ItemDataRole.UserRole + 1
PLACEHOLDER_NOTE = ("This key cannot make pictures: a placeholder card will be made instead. The card shows the "
                    "prompt's words on a Brand Kit colour, so a plan is never stuck; a key with an image model "
                    "(entered under Keys...) makes real pictures.")
IMPORT_FILTER = ("Pictures, video and sound (*.png *.jpg *.jpeg *.webp *.gif *.svg *.mp4 *.mov *.webm *.mkv "
                 "*.mp3 *.wav *.ogg *.flac *.m4a);;All files (*)")
URL = re.compile(r"https?://[^\s<>\"']+")


def _hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setProperty("role", "caption")
    return label


def _sentence(text: str) -> str:
    """A message as one sentence: trimmed, ending with a full stop."""
    text = str(text or "").strip()
    if text and text[-1] not in ".!?":
        text += "."
    return text


def _linked(text: str) -> str:
    """The help text with every web address made a link (rich text)."""
    return URL.sub(lambda match: f'<a href="{match.group(0)}">{match.group(0)}</a>', str(text or ""))


def badge_of(result: dict) -> tuple[str, str]:
    """The licence badge of a result: (text, colour). "NC" when the item may be used noncommercially only,
    "credit required" when the licence asks for a credit line, "free" otherwise."""
    if str(result.get("use", "")).lower() == "noncommercial":
        return BADGE_NC
    if str(result.get("credit", "")).strip():
        return BADGE_CREDIT
    return BADGE_FREE


def result_key(result: dict) -> tuple[str, str]:
    """What identifies a result across searches: its source and its id there."""
    return str(result.get("source", "")), str(result.get("id", ""))


def badge_icon(colour: str, thumbnail=None) -> QIcon:
    """The item's icon: the thumbnail with a small coloured square (the badge) in its corner, or a dark card with
    the square alone until the thumbnail arrives."""
    pixmap = QPixmap(str(thumbnail)) if thumbnail else QPixmap()
    if pixmap.isNull():
        pixmap = QPixmap(ICON_SIZE)
        pixmap.fill(QColor("#2a2f37"))
    else:
        pixmap = pixmap.scaled(ICON_SIZE, Qt.AspectRatioMode.KeepAspectRatio,
                               Qt.TransformationMode.SmoothTransformation)
    painter = QPainter(pixmap)
    painter.fillRect(2, 2, 12, 12, QColor(colour))
    painter.end()
    return QIcon(pixmap)


def describe(result: dict) -> str:
    """The tooltip of a result: title, creator, licence and what the badge means."""
    badge, _colour = badge_of(result)
    lines = [str(result.get("title", "") or "Untitled")]
    if result.get("creator"):
        lines.append(f"by {result['creator']}")
    licence = str(result.get("licence", "") or "unknown licence")
    meaning = {"free": "no credit needed", "credit required": f"credit required: {result.get('credit', '')}",
               "NC": "noncommercial use only"}[badge]
    lines.append(f"{licence} ({meaning})")
    size = []
    if result.get("width") and result.get("height"):
        size.append(f"{result['width']} x {result['height']}")
    if result.get("duration_ms"):
        size.append(f"{int(result['duration_ms']) / 1000:.1f} s")
    if size:
        lines.append(", ".join(size))
    lines.append(f"From {result.get('source', '')}")
    return "\n".join(lines)


# ----------------------------------------------------------------------------- dialogs
class KeysDialog(QDialog):
    """One box per source that needs a key; the row under it says where the free key comes from."""

    def __init__(self, sources: list, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Asset Hub keys")
        layout = QVBoxLayout(self)
        layout.addWidget(_hint("Each source's free key is kept on this PC, protected like the model keys. Leave a "
                               "box empty to keep that source's key as it is."))
        form = QFormLayout()
        self.edits: dict[str, QLineEdit] = {}
        for source in sources:
            if not source.get("needs_key"):
                continue
            ident = str(source.get("id", ""))
            title = str(source.get("title", ident))
            edit = QLineEdit()
            edit.setEchoMode(QLineEdit.EchoMode.Password)
            edit.setPlaceholderText("a key is stored" if source.get("has_key") else "no key yet")
            edit.setAccessibleName(f"{title} key")
            help_text = str(source.get("key_help", "") or "")
            edit.setToolTip(help_text)
            form.addRow(title, edit)
            if help_text:
                where = QLabel(_linked(help_text))
                where.setOpenExternalLinks(True)
                where.setWordWrap(True)
                where.setProperty("role", "caption")
                form.addRow("", where)
            self.edits[ident] = edit
        if not self.edits:
            layout.addWidget(_hint("No source needs a key."))
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self) -> dict:
        """The keys typed, by source id (empty boxes left out)."""
        return {ident: edit.text().strip() for ident, edit in self.edits.items() if edit.text().strip()}


class FinishDialog(QDialog):
    """The finishing steps for one result: recolour, crop, match the colour at the playhead, remove the
    background, and an animation. ``ops(playhead_ms)`` is the list asset.finish takes; ``animation()`` its name."""

    def __init__(self, result: dict, default_colour: str = "#ffffff", icon: QIcon | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Finish the asset")
        self.colour = default_colour or "#ffffff"
        layout = QVBoxLayout(self)
        preview = QHBoxLayout()
        picture = QLabel()
        picture.setAccessibleName("Finish preview")
        if icon is not None and not icon.isNull():
            picture.setPixmap(icon.pixmap(ICON_SIZE))
        preview.addWidget(picture)
        preview.addWidget(_hint(f"{result.get('title', '') or 'Untitled'}: a finished copy goes into the library; "
                                "the original stays as it is."), 1)
        layout.addLayout(preview)
        form = QFormLayout()
        self.recolour = QCheckBox("Recolour to")
        self.colour_button = QPushButton()
        self.colour_button.setAccessibleName("Recolour colour")
        self.colour_button.setToolTip("The Brand Kit's accent colour when the project has a kit.")
        self.colour_button.clicked.connect(self._choose_colour)
        self._paint_colour()
        form.addRow(self.recolour, self.colour_button)
        self.aspect = QComboBox()
        self.aspect.addItems(ASPECTS)
        self.aspect.setAccessibleName("Crop aspect")
        form.addRow("Crop to", self.aspect)
        self.match = QCheckBox("Match the colour of the frame at the playhead")
        self.match.setToolTip("Tints the asset a fifth of the way toward the frame's mean colour.")
        form.addRow("", self.match)
        self.remove_background = QCheckBox("Remove the background")
        self.remove_background.setToolTip("Keeps the person and makes the rest transparent; refused when no person "
                                          "is found.")
        form.addRow("", self.remove_background)
        self.animate = QComboBox()
        self.animate.addItems(ANIMATIONS)
        self.animate.setAccessibleName("Animation")
        self.animate.setToolTip("Puts the finished asset on the timeline at the playhead with this motion.")
        form.addRow("Animate", self.animate)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Finish")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _paint_colour(self) -> None:
        self.colour_button.setText(self.colour)
        self.colour_button.setStyleSheet(f"background: {self.colour}; color: "
                                         f"{'#000000' if QColor(self.colour).lightness() > 140 else '#ffffff'};")

    def _choose_colour(self) -> None:
        chosen = QColorDialog.getColor(QColor(self.colour), self, "Recolour")
        if chosen.isValid():
            self.colour = chosen.name()
            self.recolour.setChecked(True)
            self._paint_colour()

    def ops(self, playhead_ms: int = 0) -> list:
        """The finishing steps in the order they run."""
        ops = []
        if self.recolour.isChecked():
            ops.append({"op": "recolor", "color": self.colour})
        if self.aspect.currentText() != "none":
            ops.append({"op": "crop", "aspect": self.aspect.currentText()})
        if self.match.isChecked():
            ops.append({"op": "match_color", "at_ms": int(playhead_ms)})
        if self.remove_background.isChecked():
            ops.append({"op": "remove_background"})
        return ops

    def animation(self) -> str:
        text = self.animate.currentText()
        return "" if text == "none" else text


class GenerateDialog(QDialog):
    """A prompt and a size; the note says when the key cannot make pictures and a placeholder card comes instead."""

    def __init__(self, capabilities: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Generate a picture")
        layout = QVBoxLayout(self)
        self.prompt = QPlainTextEdit()
        self.prompt.setPlaceholderText("What the picture shows, for example: a calm blue card with soft light")
        self.prompt.setAccessibleName("Picture prompt")
        self.prompt.setMaximumHeight(90)
        layout.addWidget(self.prompt)
        row = QHBoxLayout()
        row.addWidget(QLabel("Size"))
        self.size = QComboBox()
        self.size.addItems(SIZES)
        self.size.setAccessibleName("Picture size")
        row.addWidget(self.size, 1)
        layout.addLayout(row)
        self.note = _hint("")
        if not (capabilities or {}).get("image"):
            self.note.setText(PLACEHOLDER_NOTE)
        else:
            self.note.setText("The key can make pictures; every picture passes the content check before it is "
                              "saved.")
        layout.addWidget(self.note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Generate")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self) -> tuple[str, str]:
        return self.prompt.toPlainText().strip(), self.size.currentText()


class ImportDialog(QDialog):
    """Where a browser download came from: source, author, licence and the page's address, for the credit."""

    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Import a browser download")
        layout = QVBoxLayout(self)
        layout.addWidget(_hint(f"{Path(path).name}: say where it came from, so the credit the licence asks for "
                               "can be written at export."))
        form = QFormLayout()
        self.source = QLineEdit("Flaticon")
        self.source.setAccessibleName("Download source")
        self.author = QLineEdit()
        self.author.setAccessibleName("Download author")
        self.licence = QLineEdit()
        self.licence.setPlaceholderText("for example: Flaticon licence, CC BY 4.0, CC0")
        self.licence.setAccessibleName("Download licence")
        self.url = QLineEdit()
        self.url.setPlaceholderText("https://")
        self.url.setAccessibleName("Download page")
        form.addRow("Source", self.source)
        form.addRow("Author", self.author)
        form.addRow("Licence", self.licence)
        form.addRow("Page", self.url)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Import")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self) -> dict:
        return {"source": self.source.text().strip(), "author": self.author.text().strip(),
                "licence": self.licence.text().strip(), "url": self.url.text().strip()}


# ----------------------------------------------------------------------------- the panel
class AssetHubPanel(QWidget):
    """The panel; ``hub`` is the extension's hub.Hub built on the same api (taken, never imported)."""

    def __init__(self, api, hub, parent=None):
        super().__init__(parent)
        self.api = api
        self.hub = hub
        self.results: list[dict] = []           # The results of the latest search, in grid order.
        self.fetched: dict[tuple, str] = {}     # result key -> the project source id of its fetched copy.
        self.generation = 0                     # Goes up per search; late thumbnails of an older one are dropped.
        self.chips: dict[str, QCheckBox] = {}
        self.source_records: list[dict] = []
        self.setAccessibleName("Asset Hub")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)

        search_row = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText("What to look for")
        self.query.setAccessibleName("Asset search")
        self.query.returnPressed.connect(self.search)
        self.search_button = QPushButton("Search")
        self.search_button.setToolTip("Searches the library and every source that is on; results are classified "
                                      "before they are shown.")
        self.search_button.clicked.connect(self.search)
        search_row.addWidget(self.query, 1)
        search_row.addWidget(self.search_button)
        layout.addLayout(search_row)

        kinds_row = QHBoxLayout()
        kinds_row.setSpacing(2)
        self.kind_group = QButtonGroup(self)
        self.kind_group.setExclusive(True)
        self.kind_buttons: dict[str, QToolButton] = {}
        for title, kind in KIND_BUTTONS:
            button = QToolButton()
            button.setText(title)
            button.setCheckable(True)
            button.setProperty("kind", kind)
            button.setAccessibleName(f"{title} kind")
            button.setMinimumWidth(44)  # Five in a row stay under 320 px; a layout cannot shrink below the hint.
            self.kind_group.addButton(button)
            kinds_row.addWidget(button)
            self.kind_buttons[kind] = button
        self.kind_buttons[KIND_BUTTONS[0][1]].setChecked(True)
        kinds_row.addStretch(1)
        layout.addLayout(kinds_row)

        sources_box = QGroupBox("Sources")
        sources_layout = QVBoxLayout(sources_box)
        sources_layout.setContentsMargins(6, 4, 6, 4)
        self.sources_grid = QGridLayout()
        self.sources_grid.setHorizontalSpacing(8)
        self.sources_grid.setVerticalSpacing(2)
        sources_layout.addLayout(self.sources_grid)
        keys_row = QHBoxLayout()
        keys_row.addStretch(1)
        self.keys_button = QPushButton("Keys...")
        self.keys_button.setToolTip("The free keys of the online sources, kept on this PC.")
        self.keys_button.clicked.connect(self.edit_keys)
        keys_row.addWidget(self.keys_button)
        sources_layout.addLayout(keys_row)
        layout.addWidget(sources_box)

        self.grid = QListWidget()
        self.grid.setAccessibleName("Asset results")
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setIconSize(ICON_SIZE)
        self.grid.setGridSize(GRID_SIZE)
        self.grid.setSpacing(2)
        self.grid.setWordWrap(True)
        self.grid.setUniformItemSizes(True)
        self.grid.currentItemChanged.connect(self._current_changed)
        self.grid.itemDoubleClicked.connect(lambda _item: self.add_to_library())
        layout.addWidget(self.grid, 1)

        actions = QGridLayout()
        actions.setSpacing(4)
        self.library_button = QPushButton("Add to Library")
        self.library_button.setToolTip("Downloads the item into the asset library with its licence and puts it "
                                       "in the Media Bin.")
        self.library_button.clicked.connect(self.add_to_library)
        self.timeline_button = QPushButton("Add to Timeline")
        self.timeline_button.setToolTip("Downloads the item and places it at the playhead on the first free track.")
        self.timeline_button.clicked.connect(self.add_to_timeline)
        self.finish_button = QPushButton("Finish...")
        self.finish_button.setToolTip("Recolour, crop, match the colour at the playhead, remove the background, "
                                      "animate.")
        self.finish_button.clicked.connect(self.finish)
        self.generate_button = QPushButton("Generate...")
        self.generate_button.setToolTip("Makes a picture from a prompt, or a placeholder card when no key allows "
                                        "pictures.")
        self.generate_button.clicked.connect(self.generate)
        self.credits_button = QPushButton("Copy Credits")
        self.credits_button.setToolTip("Copies the credit lines the project's assets require.")
        self.credits_button.clicked.connect(self.copy_credits)
        self.import_button = QPushButton("Import From Browser Download...")
        self.import_button.setToolTip("A file saved by the browser (Flaticon and the like) with its source, author "
                                      "and licence, so the credit is recorded.")
        self.import_button.clicked.connect(self.import_download)
        actions.addWidget(self.library_button, 0, 0)
        actions.addWidget(self.timeline_button, 0, 1)
        actions.addWidget(self.finish_button, 1, 0)
        actions.addWidget(self.generate_button, 1, 1)
        actions.addWidget(self.credits_button, 2, 0, 1, 2)
        actions.addWidget(self.import_button, 3, 0, 1, 2)
        layout.addLayout(actions)
        self.result_buttons = (self.library_button, self.timeline_button, self.finish_button)
        self.action_buttons = self.result_buttons + (self.generate_button, self.credits_button, self.import_button)
        for button in self.action_buttons:
            button.setMinimumWidth(72)  # Two per row at 320 px; the style's hint alone would ask for more.

        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setAccessibleName("Asset Hub status")
        layout.addWidget(self.status)
        self._busy: set = set()
        self._fill_sources()
        self._update_buttons()

    # -- messages ------------------------------------------------------------------------------
    def _say(self, text: str, host: bool = True) -> None:
        """One sentence in the status line and, unless ``host`` is False, in the window's status bar."""
        text = _sentence(text)
        self.status.setText(text)
        if host:
            try:
                self.api.show_status(text)
            except ValueError:
                pass

    # -- running work ----------------------------------------------------------------------------
    def _run(self, label: str, work, done, buttons=(), announce: bool = True) -> None:
        """``work(cancel, progress)`` on the host's worker thread; ``done(result)`` on the UI thread. The buttons
        given are off until the job ends; a failure's message becomes the status line."""
        for button in buttons:
            self._busy.add(button)
            button.setEnabled(False)
        if announce:
            self._say(f"{label}...", host=False)

        def finished(result):
            self._release(buttons)
            done(result)

        def failed(message):
            self._release(buttons)
            message = str(message or "").strip()
            self._say(message if message.endswith((".", "!", "?")) else f"{label} failed: {message}")

        try:
            self.api.run_job(work, finished, failed, label=label)
        except ValueError as error:
            failed(str(error))

    def _release(self, buttons) -> None:
        for button in buttons:
            self._busy.discard(button)
        self._update_buttons()

    def _update_buttons(self) -> None:
        has_result = self.current_result() is not None
        for button in self.action_buttons:
            if button in self._busy:
                continue
            button.setEnabled(has_result if button in self.result_buttons else True)

    def _playhead(self) -> int:
        try:
            return int(getattr(self.api, "playhead_ms", 0) or 0)
        except (TypeError, ValueError):
            return 0

    # -- sources --------------------------------------------------------------------------------
    def _sources(self) -> list:
        try:
            self.source_records = [dict(record) for record in (self.hub.sources() or [])]
        except ValueError as error:
            self.source_records = []
            self._say(str(error))
        return self.source_records

    def _fill_sources(self) -> None:
        """One chip per source. The library is always on; an online source is on when it needs no key or has one,
        and off (with where to get the key) otherwise. Chips the owner turned off stay off."""
        previous = {ident: chip.isChecked() for ident, chip in self.chips.items() if chip.isEnabled()}
        for chip in self.chips.values():
            self.sources_grid.removeWidget(chip)
            chip.deleteLater()
        self.chips = {}
        for index, source in enumerate(self._sources()):
            ident = str(source.get("id", ""))
            chip = QCheckBox(str(source.get("title", ident)))
            chip.setAccessibleName(f"{source.get('title', ident)} source")
            kinds = ", ".join(str(kind) for kind in source.get("kinds", []) or [])
            if ident == "library":
                chip.setChecked(True)
                chip.setEnabled(False)
                chip.setToolTip("Your asset library is always searched.")
            else:
                ready = (not source.get("needs_key")) or bool(source.get("has_key"))
                chip.setEnabled(ready)
                chip.setChecked(ready and previous.get(ident, True))
                if ready:
                    chip.setToolTip(f"{kinds}." if kinds else "")
                else:
                    chip.setToolTip(f"Needs a free key: Keys... {source.get('key_help', '')}".strip())
            self.sources_grid.addWidget(chip, index // 2, index % 2)
            self.chips[ident] = chip

    def chosen_sources(self) -> list:
        """The source ids a search goes to: the library and every chip that is on."""
        return [ident for ident, chip in self.chips.items() if chip.isChecked() and (chip.isEnabled()
                                                                                    or ident == "library")]

    def edit_keys(self, keys: dict | None = None) -> None:
        """The Keys... dialog; ``keys`` given skips it (source id -> key). Each key is saved through the hub and the
        chips are read again, so a source with a new key comes on."""
        if keys is None:
            dialog = KeysDialog(self._sources(), self)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            keys = dialog.values()
        saved = []
        for ident, key in (keys or {}).items():
            if not str(key or "").strip():
                continue
            try:
                self.hub.set_key(ident, str(key).strip())
            except ValueError as error:
                self._say(str(error))
                self._fill_sources()
                return
            saved.append(ident)
        self._fill_sources()
        if saved:
            titles = ", ".join(self.chips[ident].text() if ident in self.chips else ident for ident in saved)
            self._say(f"Saved the key for {titles}; the source is on.")

    # -- searching -------------------------------------------------------------------------------
    def chosen_kind(self) -> str:
        button = self.kind_group.checkedButton()
        return str(button.property("kind")) if button is not None else KIND_BUTTONS[0][1]

    def search(self, query: str | None = None) -> None:
        if query is not None:
            self.query.setText(query)
        text = self.query.text().strip()
        if not text:
            self._say("Type what to look for first.")
            return
        kinds = [self.chosen_kind()]
        sources = self.chosen_sources()
        hub = self.hub
        self.generation += 1
        generation = self.generation

        def work(cancel, progress):
            progress("Searching...")
            return hub.search(text, kinds=kinds, sources=sources, limit=SEARCH_LIMIT)

        def done(results):
            if generation != self.generation:
                return
            self._show_results(list(results or []))
            self._load_thumbnails(generation)

        self._run("Searching", work, done, buttons=(self.search_button,))

    def _show_results(self, results: list) -> None:
        self.results = results
        self.grid.clear()
        for index, result in enumerate(results):
            badge, colour = badge_of(result)
            text = "\n".join(part for part in (str(result.get("title", "") or "Untitled"),
                                               str(result.get("creator", "") or ""), badge) if part)
            item = QListWidgetItem(badge_icon(colour), text)
            item.setData(INDEX_ROLE, index)
            item.setData(BADGE_ROLE, badge)
            item.setToolTip(describe(result))
            self.grid.addItem(item)
        if results:
            self.grid.setCurrentRow(0)
            count = len(results)
            self._say(f"Found {count} result{'s' if count != 1 else ''}. Badges: green free, amber credit "
                      "required, grey noncommercial only.", host=False)
        else:
            self._say("Nothing found. Try other words, another kind, or more sources.")
        self._update_buttons()

    def _item_of(self, index: int):
        for row in range(self.grid.count()):
            item = self.grid.item(row)
            if item.data(INDEX_ROLE) == index:
                return item
        return None

    def _load_thumbnails(self, generation: int) -> None:
        """Thumbnails arrive in small batches on worker threads; each is classified by the hub first. A thumbnail
        that must not be shown (hub.HubError) takes its item out of the grid; one that could not be downloaded
        leaves the item with its badge card."""
        folder = Path(self.api.data_dir) / "thumbnails"
        hub = self.hub
        refusal = getattr(hub, "HubError", ValueError)
        log = getattr(self.api, "log", None)
        pending = [(index, result) for index, result in enumerate(self.results) if result.get("thumbnail")]
        for start in range(0, len(pending), THUMBNAIL_BATCH):
            batch = pending[start:start + THUMBNAIL_BATCH]

            def work(cancel, progress, batch=batch):
                outcomes = []
                for index, result in batch:
                    if cancel.is_set():
                        break
                    try:
                        outcomes.append((index, hub.thumbnail(result, folder), ""))
                    except refusal as error:
                        outcomes.append((index, None, str(error) or "This item must not be shown."))
                    except Exception as error:  # A failed download is cosmetic: the badge card stays.
                        if log is not None:
                            log.info("Thumbnail of %s/%s not loaded: %s", result.get("source"), result.get("id"),
                                     error)
                        outcomes.append((index, None, ""))
                return outcomes

            def done(outcomes, generation=generation):
                if generation != self.generation:
                    return
                for index, path, refused in outcomes:
                    item = self._item_of(index)
                    if item is None:
                        continue
                    if refused:
                        self.grid.takeItem(self.grid.row(item))
                    elif path:
                        item.setIcon(badge_icon(badge_of(self.results[index])[1], path))
                self._update_buttons()

            self._run("Loading thumbnails", work, done, announce=False)

    # -- the chosen result -----------------------------------------------------------------------
    def current_result(self) -> dict | None:
        item = self.grid.currentItem()
        if item is None:
            return None
        index = item.data(INDEX_ROLE)
        if isinstance(index, int) and 0 <= index < len(self.results):
            return self.results[index]
        return None

    def _current_changed(self, current, _previous) -> None:
        self._update_buttons()
        result = self.current_result()
        if result is not None:
            self._say(describe(result).replace("\n", " - "), host=False)

    def add_to_library(self) -> None:
        self._fetch("bin")

    def add_to_timeline(self) -> None:
        self._fetch("timeline")

    def _fetch(self, to: str) -> None:
        result = self.current_result()
        if result is None:
            self._say("Choose a result first.")
            return
        hub = self.hub
        key = result_key(result)
        title = str(result.get("title", "") or "the item")
        where = "the timeline at the playhead" if to == "timeline" else "the Media Bin"

        def work(cancel, progress):
            progress(f"Downloading {title}...")
            return hub.fetch(result, to=to)

        def done(outcome):
            self.fetched[key] = str((outcome or {}).get("source_id", "") or "")
            self._say(f"Added '{title}' to {where}; it is in the library with its licence.")

        self._run("Adding to the timeline" if to == "timeline" else "Adding to the library", work, done,
                  buttons=self.result_buttons)

    def finish_dialog(self, result: dict) -> FinishDialog:
        """The Finish... dialog for a result, not yet shown (the default colour is the Brand Kit's accent)."""
        colour = "#ffffff"
        try:
            kit = self.api.brand_kit()
        except ValueError:
            kit = None
        if isinstance(kit, dict):
            colour = str((kit.get("colors") or {}).get("accent") or colour)
        item = self.grid.currentItem()
        return FinishDialog(result, colour, item.icon() if item is not None else None, self)

    def finish(self, ops: list | None = None, animate: str | None = None) -> None:
        """Finish the chosen result; ``ops`` and ``animate`` given skip the dialog. A result not in the project yet
        is fetched to the bin first; then hub.finish runs on its source."""
        result = self.current_result()
        if result is None:
            self._say("Choose a result first.")
            return
        if ops is None:
            dialog = self.finish_dialog(result)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            ops, animate = dialog.ops(self._playhead()), dialog.animation()
        ops = list(ops or [])
        animate = str(animate or "")
        if not ops and not animate:
            self._say("Choose at least one finishing step or an animation.")
            return
        hub = self.hub
        key = result_key(result)
        known = self.fetched.get(key, "")
        title = str(result.get("title", "") or "the item")

        def work(cancel, progress):
            source_id = known
            if not source_id:
                progress(f"Adding {title} to the library first...")
                source_id = str(hub.fetch(result, to="bin")["source_id"])
            progress("Finishing...")
            return source_id, hub.finish(source_id, ops, animate=animate)

        def done(outcome):
            source_id, finished = outcome
            self.fetched[key] = source_id
            steps = ", ".join(str(op.get("op", "")).replace("_", " ") for op in ops) or "no step"
            placed = " and placed it on the timeline" if animate and (finished or {}).get("clip_id") else ""
            self._say(f"Finished '{title}' ({steps}): the new picture is in the library{placed}.")

        self._run("Finishing", work, done, buttons=self.result_buttons)

    def generate_dialog(self, capabilities: dict) -> GenerateDialog:
        """The Generate... dialog for what the key allows, not yet shown."""
        return GenerateDialog(capabilities or {}, self)

    def generate(self, prompt: str | None = None, size: str | None = None) -> None:
        """Generate a picture from a prompt; without a prompt the dialog asks (after a job reads what the key
        allows, so the note about placeholder cards is right)."""
        if prompt is None:
            hub = self.hub

            def work(cancel, progress):
                progress("Reading what the key allows...")
                return hub.capabilities()

            def done(capabilities):
                dialog = self.generate_dialog(capabilities)
                if dialog.exec() != QDialog.DialogCode.Accepted:
                    return
                text, chosen = dialog.values()
                self.generate(text, chosen)

            self._run("Checking the key", work, done, buttons=(self.generate_button,))
            return
        prompt = str(prompt).strip()
        if not prompt:
            self._say("Describe the picture first.")
            return
        size = str(size or SIZES[0])
        hub = self.hub

        def work(cancel, progress):
            progress("Generating...")
            return hub.generate(prompt, kind="image", size=size, to="bin")

        def done(outcome):
            outcome = outcome or {}
            if outcome.get("placeholder"):
                reason = _sentence(outcome.get("reason", "")) or "No key allows pictures."
                self._say(f"Made a placeholder card instead of a picture: {reason} It is in the Media Bin.")
            else:
                self._say("Generated the picture; it passed the content check and is in the Media Bin.")

        self._run("Generating", work, done, buttons=(self.generate_button,))

    def copy_credits(self) -> None:
        try:
            text = str(self.hub.credits(fmt="text") or "")
        except ValueError as error:
            self._say(str(error))
            return
        lines = [line for line in text.strip().splitlines() if line.strip()]
        if not lines:
            self._say("No asset in this project needs a credit line.")
            return
        QApplication.clipboard().setText(text)
        self._say(f"Copied {len(lines)} credit line{'s' if len(lines) != 1 else ''} to the clipboard; paste them "
                  "into the description.")

    def import_download(self, path: str | None = None, fields: dict | None = None) -> None:
        """Import a file the browser saved; ``path`` and ``fields`` (source, author, licence, url) given skip the
        two dialogs."""
        if not path:
            path, _filter = QFileDialog.getOpenFileName(self, "Import a browser download", "", IMPORT_FILTER)
        if not path:
            return
        if fields is None:
            dialog = ImportDialog(path, self)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            fields = dialog.values()
        fields = {name: str((fields or {}).get(name, "") or "").strip() for name in ("source", "author", "licence",
                                                                                      "url")}
        hub = self.hub

        def work(cancel, progress):
            progress("Checking and importing the file...")
            return hub.browser_import(path, source=fields["source"], author=fields["author"],
                                      licence=fields["licence"], url=fields["url"])

        def done(record):
            record = record or {}
            name = str(record.get("name", "") or Path(path).name)
            credit = str(record.get("credit", "") or "")
            ending = f" with the credit \"{credit}\"." if credit else "."
            self._say(f"Imported '{name}' into the library{ending}")

        self._run("Importing the download", work, done, buttons=(self.import_button,))


__all__ = ["AssetHubPanel", "FinishDialog", "GenerateDialog", "ImportDialog", "KeysDialog", "PLACEHOLDER_NOTE",
           "badge_of"]
