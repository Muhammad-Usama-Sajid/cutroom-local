"""The Style Library panel (decision 84, wave 2 of docs/research/nafay3d-study.md): the owner's 62 Nafay 3D styles
as a grid of their posters, read from HIS folder at run time (never copied into Cutroom).

  - Each tile: the poster (scaled, cached in memory, loaded a few at a time after the panel shows, so it opens at
    once), the name and the family, and badges for the size, "FOOTAGE" (drawn over his own video) and "3D".
  - A filter box (name, family, look, number) and a family list.
  - A click plays the style's preview.mp4 beside its look / how lines: muted (no sound output), looping.
  - "Use for the next edit": the next Vidu edit's design must use this style (style_library.set_next_style;
    edit_design.story_menu then offers only it).
  - "Make a Story with This Style...": the story maker on the open sequence in the background (agent_runtime.
    make_story - the edit's own flow), with progress and Cancel; the result goes on the timeline with story.apply
    (one undo step). A full-screen style needs beats, so Claude plans them first (the storyboard, shown here and in
    the Vidu chat; the build goes on without waiting).
  - "Clone from a Screenshot...": 1-4 pictures of a look he likes; his CLONE prompt of the selected style (none
    selected: the style whose poster looks closest, closest_style) with the pictures attached; the result is a story
    like the others, and the new style's reusable prompt is kept beside it.
  - "Show the storyboard first" (off by default): Claude's storyboard is shown before the build (never waited for).
When his folder is missing, the panel says so in plain words and offers to choose it.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QRect, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QFont, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QInputDialog,
                               QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem, QPlainTextEdit,
                               QProgressBar, QPushButton, QScrollArea, QSplitter, QVBoxLayout, QWidget)

import style_library
import ui_icons
import ui_theme
from ui_kit import SPACE, EmptyState, caption, hint, section_title

TILE = QSize(112, 150)               # The poster's box in the grid (a tall poster fills its height)
GRID = QSize(150, 214)               # One tile with its two lines of words
PREVIEW = QSize(240, 340)            # The preview's box
POSTER_BATCH = 6                     # Posters loaded per turn of the event loop (the panel stays quick to open)
MAX_IMAGES = 4                       # Screenshots for a clone (story_maker.MAX_CLONE_IMAGES)
SIGNATURE_GRID = 6                   # closest_style compares pictures on this many cells a side
SHAPE_PENALTY = 12.0                 # ... and prefers a style of the screenshot's shape (tall or wide)
ALL_FAMILIES = "All families"
MISSING_TEXT = ("Your Style Library folder was not found. Cutroom reads your Nafay 3D styles from {folder} (or the "
                "folder you choose); nothing is copied into Cutroom.")
IMAGE_FILTER = "Pictures (*.png *.jpg *.jpeg *.webp *.bmp)"

_POSTERS: dict[tuple, QPixmap] = {}   # (poster path, its time, the size) -> the scaled poster with its badges


# ----------------------------------------------------------------------------- pictures
def badges(card) -> list[str]:
    """The tile's badges: the size, FOOTAGE (drawn over his own video), 3D."""
    found = [f"{card.width}x{card.height}"]
    if card.footage:
        found.append("FOOTAGE")
    if card.three:
        found.append("3D")
    return found


def _blank(size: QSize) -> QPixmap:
    pixmap = QPixmap(size)
    pixmap.fill(ui_theme.color("surface.raised"))
    return pixmap


def poster_pixmap(card, size: QSize = TILE) -> QPixmap:
    """The style's poster scaled into ``size`` with its badges painted at the bottom (cached in memory; a style
    without a poster gets a plain tile with the badges)."""
    path = style_library.poster_path(card)
    try:
        stamp = path.stat().st_mtime if path is not None else 0.0
    except OSError:
        stamp = 0.0
    key = (str(path or card.key), stamp, size.width(), size.height(), tuple(badges(card)))
    cached = _POSTERS.get(key)
    if cached is not None:
        return cached
    image = QImage(str(path)) if path is not None else QImage()
    if image.isNull():
        picture = _blank(QSize(size.width(), size.height()))
    else:
        picture = QPixmap.fromImage(image.scaled(size, Qt.AspectRatioMode.KeepAspectRatio,
                                                 Qt.TransformationMode.SmoothTransformation))
    painter = QPainter(picture)
    font = QFont(painter.font())
    font.setPointSize(7)
    font.setBold(True)
    painter.setFont(font)
    x, y = SPACE[0], picture.height() - SPACE[0] - 14
    for label in badges(card):
        width = painter.fontMetrics().horizontalAdvance(label) + 2 * SPACE[0]
        if x + width > picture.width():
            x, y = SPACE[0], y - 16
        box = QRect(x, y, width, 14)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ui_theme.color("surface.sunken", 215))
        painter.drawRoundedRect(box, 3, 3)
        painter.setPen(ui_theme.color("accent.line") if label in ("FOOTAGE", "3D") else ui_theme.color("text.primary"))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, label)
        x += width + SPACE[0]
    painter.end()
    _POSTERS[key] = picture
    return picture


def _signature(path) -> tuple[list[float], bool] | None:
    """A picture's colours on a small grid, and whether it is tall; None when it cannot be read."""
    image = QImage(str(path))
    if image.isNull():
        return None
    small = image.scaled(SIGNATURE_GRID, SIGNATURE_GRID, Qt.AspectRatioMode.IgnoreAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
    values = []
    for row in range(SIGNATURE_GRID):
        for column in range(SIGNATURE_GRID):
            colour = small.pixelColor(column, row)
            values += [colour.redF(), colour.greenF(), colour.blueF()]
    return values, image.height() > image.width()


def closest_style(images, styles):
    """The style whose poster looks most like the screenshots (colours on a small grid; one of the screenshots'
    shape first); None when no picture can be read."""
    shots = [found for found in (_signature(path) for path in images or ()) if found]
    if not shots:
        return None
    tall = sum(1 for _values, is_tall in shots if is_tall) * 2 >= len(shots)
    best, best_distance = None, None
    for card in styles:
        poster = style_library.poster_path(card)
        found = _signature(poster) if poster is not None else None
        if found is None:
            continue
        distance = min(sum((a - b) ** 2 for a, b in zip(values, found[0])) for values, _tall in shots)
        if card.tall != tall:
            distance += SHAPE_PENALTY
        if best_distance is None or distance < best_distance:
            best, best_distance = card, distance
    return best


def matches(card, words: str, family: str = "") -> bool:
    """The filter: every word of ``words`` in the style's name, id, number, family or look; the family when given."""
    if family and family != ALL_FAMILIES and card.family != family:
        return False
    text = " ".join([card.name, card.id, card.key, card.num, card.family, card.look]).casefold()
    return all(word in text for word in str(words or "").casefold().split())


# ----------------------------------------------------------------------------- the panel
class StyleLibraryPanel(QDialog):
    """See the module's text. ``window``: Cutroom's main window (its editor, data, vision, auto edit settings and the
    Vidu chat); ``folder``: a library folder in place of his (tests); ``editor``: in place of the window's."""

    def __init__(self, window=None, *, folder=None, editor=None, parent=None):
        super().__init__(parent if parent is not None else window)
        self.window = window
        self._editor = editor
        self.setWindowTitle("Style Library (Nafay 3D)")
        self.setWindowFlag(Qt.WindowType.Window, True)
        self.resize(1080, 720)
        self.styles: list = []
        self.folder: Path | None = None
        self._wanted_folder = Path(folder) if folder is not None else None
        self._pending: list = []
        self.job = None
        self._job_sequence = None
        self.player = None
        self.sink = None
        self.preview_source = ""
        self.last_story = None
        self.lines: list[str] = []
        self._poster_timer = QTimer(self)
        self._poster_timer.setInterval(0)
        self._poster_timer.timeout.connect(self._load_some_posters)
        self._build()
        self.reload()

    # -- building
    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE[1], SPACE[1], SPACE[1], SPACE[1])
        layout.setSpacing(SPACE[1])
        layout.addWidget(caption("Your Nafay 3D styles. Click one to see it move. Use it for the next Vidu edit, make "
                                 "a story with it on this sequence, or clone a look from a screenshot."))
        self.missing = EmptyState("", "Choose the Folder...")
        self.missing.clicked.connect(self.choose_folder)
        self.missing.setVisible(False)
        layout.addWidget(self.missing)
        row = QHBoxLayout()
        self.filter_box = QLineEdit()
        self.filter_box.setPlaceholderText("Filter by name, family, look or number")
        self.filter_box.setClearButtonEnabled(True)
        self.filter_box.textChanged.connect(self.apply_filter)
        self.family_box = QComboBox()
        self.family_box.currentTextChanged.connect(self.apply_filter)
        self.count_label = caption("")
        row.addWidget(self.filter_box, 1)
        row.addWidget(self.family_box)
        row.addWidget(self.count_label)
        layout.addLayout(row)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.grid = QListWidget()
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setIconSize(TILE)
        self.grid.setGridSize(GRID)
        self.grid.setWordWrap(True)
        self.grid.currentItemChanged.connect(lambda item, _old: self.show_style(item))
        splitter.addWidget(self.grid)
        side = QScrollArea()  # On a small screen the details scroll; nothing overlaps
        side.setWidgetResizable(True)
        side.setFrameShape(QFrame.Shape.NoFrame)
        side.setWidget(self._details())
        splitter.addWidget(side)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)

    def _details(self) -> QWidget:
        side = QWidget()
        layout = QVBoxLayout(side)
        layout.setContentsMargins(SPACE[1], 0, 0, 0)
        layout.setSpacing(SPACE[1])
        self.preview = QLabel()
        self.preview.setFixedSize(PREVIEW)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setAccessibleName("The style's moving preview")
        layout.addWidget(self.preview, 0, Qt.AlignmentFlag.AlignHCenter)
        self.name_label = section_title("Choose a style")
        self.meta_label = caption("")
        self.look_label = hint("")
        self.how_label = hint("")
        for label in (self.name_label, self.meta_label, self.look_label, self.how_label):
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(label)
        self.next_label = caption("")
        self.clear_next = QPushButton("Clear")
        self.clear_next.setToolTip("The next Vidu edit chooses its style itself again.")
        self.clear_next.clicked.connect(self.clear_next_style)
        next_row = QHBoxLayout()
        next_row.addWidget(self.next_label, 1)
        next_row.addWidget(self.clear_next)
        layout.addLayout(next_row)
        self.use_button = QPushButton("Use for the Next Edit")
        self.use_button.setIcon(ui_icons.icon("check"))
        self.use_button.setToolTip("The next Vidu edit's animation (the story) is made in this style.")
        self.use_button.clicked.connect(self.use_for_next_edit)
        self.story_button = QPushButton("Make a Story with This Style...")
        self.story_button.setIcon(ui_icons.icon("sparkles"))
        self.story_button.setToolTip("Claude writes this sequence's animation in this style; it goes on the timeline "
                                     "as a Story track (one undo step).")
        self.story_button.clicked.connect(self.make_story)
        self.clone_button = QPushButton("Clone from a Screenshot...")
        self.clone_button.setIcon(ui_icons.icon("image"))
        self.clone_button.setToolTip("Pick 1 to 4 pictures of a look you like; Claude rebuilds that look for this "
                                     "sequence on the selected style's engine (none selected: the closest poster).")
        self.clone_button.clicked.connect(self.clone_from_screenshot)
        self.storyboard_box = QCheckBox("Show the storyboard first")
        self.storyboard_box.setToolTip("Claude first lists the beats (shown here and in the Vidu chat), then builds "
                                       "at once - nothing waits for you.")
        for widget in (self.use_button, self.story_button, self.clone_button, self.storyboard_box):
            layout.addWidget(widget)
        job_row = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setIcon(ui_icons.icon("circle-stop"))
        self.cancel_button.setVisible(False)
        self.cancel_button.clicked.connect(self.cancel)
        job_row.addWidget(self.progress, 1)
        job_row.addWidget(self.cancel_button)
        layout.addLayout(job_row)
        self.status = caption("")
        layout.addWidget(self.status)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(400)
        self.log.setPlaceholderText("The story's steps and the storyboard show here.")
        self.log.setMinimumHeight(120)
        layout.addWidget(self.log, 1)
        self._update_buttons()
        return side

    # -- the styles
    def reload(self) -> None:
        """Read the cards again (his folder, or the panel's), fill the grid with plain tiles, then load the posters
        a few at a time."""
        self.folder = self._wanted_folder or style_library.library_folder()
        found = self.folder is not None and self.folder.is_dir()
        self.missing.setText(MISSING_TEXT.format(folder=self._wanted_folder or style_library.DEFAULT_LIBRARY))
        self.missing.setVisible(not found)
        try:
            self.styles = style_library.load_styles(self.folder) if found else []
        except OSError:
            self.styles = []
        families = sorted({card.family for card in self.styles if card.family})
        self.family_box.blockSignals(True)
        self.family_box.clear()
        self.family_box.addItems([ALL_FAMILIES, *families])
        self.family_box.blockSignals(False)
        self.grid.clear()
        self._pending = []
        for card in self.styles:
            item = QListWidgetItem(QPixmap(_blank(TILE)), f"{card.name}\n{card.family}")
            item.setData(Qt.ItemDataRole.UserRole, card.key)
            item.setToolTip(f"{card.num} {card.name} ({card.family})\n{card.look}")
            self.grid.addItem(item)
            self._pending.append((item, card))
        self.apply_filter()
        self._update_next()
        if self._pending:
            self._poster_timer.start()

    def _load_some_posters(self) -> None:
        for _ in range(POSTER_BATCH):
            if not self._pending:
                self._poster_timer.stop()
                return
            item, card = self._pending.pop(0)
            item.setIcon(poster_pixmap(card))

    def load_all_posters(self) -> None:
        """Every poster now (a test, or the screenshot)."""
        while self._pending:
            self._load_some_posters()

    def card(self, key: str):
        return next((card for card in self.styles if card.key == key), None)

    def visible_keys(self) -> list[str]:
        return [self.grid.item(row).data(Qt.ItemDataRole.UserRole) for row in range(self.grid.count())
                if not self.grid.item(row).isHidden()]

    def apply_filter(self, _value=None) -> None:
        words, family = self.filter_box.text(), self.family_box.currentText()
        shown = 0
        for row in range(self.grid.count()):
            item = self.grid.item(row)
            card = self.card(item.data(Qt.ItemDataRole.UserRole))
            hide = card is None or not matches(card, words, family)
            item.setHidden(hide)
            shown += 0 if hide else 1
        self.count_label.setText(f"{shown} of {len(self.styles)} styles")

    def selected(self):
        item = self.grid.currentItem()
        return self.card(item.data(Qt.ItemDataRole.UserRole)) if item is not None and not item.isHidden() else None

    def select(self, key: str) -> None:
        for row in range(self.grid.count()):
            if self.grid.item(row).data(Qt.ItemDataRole.UserRole) == key:
                self.grid.setCurrentRow(row)
                return

    def show_style(self, item) -> None:
        card = self.card(item.data(Qt.ItemDataRole.UserRole)) if item is not None else None
        self._update_buttons()
        if card is None:
            return
        self.name_label.setText(f"{card.num} {card.name}".strip())
        where = "drawn over your own video" if card.footage else "full-screen graphics in beats"
        self.meta_label.setText(f"{card.family} - {card.width}x{card.height} ({'tall' if card.tall else 'wide'}) - "
                                f"{where}{' - 3D' if card.three else ''}")
        self.look_label.setText(f"Look: {card.look}")
        self.how_label.setText(f"How it explains: {card.how}" if card.how else "")
        self.preview.setPixmap(poster_pixmap(card, PREVIEW))
        path = style_library.preview_path(card)
        self.preview_source = str(path) if path is not None else ""
        if path is not None:
            self._start_player(path)
        else:
            self._stop_player()

    # -- the preview (muted, looping)
    def _start_player(self, path: Path) -> None:
        from PySide6.QtMultimedia import QMediaPlayer, QVideoSink
        if self.player is None:
            self.player = QMediaPlayer(self)  # No sound output: the preview is muted.
            self.sink = QVideoSink(self)
            self.player.setVideoSink(self.sink)
            self.player.setLoops(QMediaPlayer.Loops.Infinite)
            self.sink.videoFrameChanged.connect(self._frame)
        self.player.stop()
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        self.player.play()

    def _frame(self, frame) -> None:
        image = frame.toImage()
        if not image.isNull():
            self.preview.setPixmap(QPixmap.fromImage(image.scaled(PREVIEW, Qt.AspectRatioMode.KeepAspectRatio,
                                                                  Qt.TransformationMode.SmoothTransformation)))

    def _stop_player(self) -> None:
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl())

    # -- his folder
    def choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Your Style Library folder (the style-library-prompts "
                                                        "folder with the 62 styles)")
        if not folder:
            return
        try:
            style_library.save_settings({style_library.SETTING: folder})
        except (OSError, style_library.StyleError) as error:
            self.status.setText(f"The folder could not be kept: {error}")
        self._wanted_folder = Path(folder)
        self.reload()

    # -- the next edit
    def use_for_next_edit(self) -> None:
        card = self.selected()
        if card is None:
            self.status.setText("Click a style first.")
            return
        style_library.set_next_style(card.key, storyboard=self.storyboard_box.isChecked())
        self._update_next()
        self._say(f"The next Vidu edit makes its animation in {card.name}.")

    def clear_next_style(self) -> None:
        style_library.set_next_style("")
        self._update_next()

    def _update_next(self) -> None:
        key = style_library.next_style()
        card = self.card(key)
        name = card.name if card is not None else key
        self.next_label.setText(f"The next Vidu edit uses: {name}" + (" (storyboard first)" if
                                                                     style_library.next_storyboard() else "")
                                if key else "The next Vidu edit chooses its style itself.")
        self.clear_next.setVisible(bool(key))

    # -- a story on the open sequence
    @property
    def editor(self):
        return self._editor if self._editor is not None else getattr(self.window, "editor", None)

    def make_story(self) -> None:
        card = self.selected()
        if card is None:
            self.status.setText("Click a style first.")
            return
        words, accepted = QInputDialog.getText(self, f"Make a story in {card.name}", "Your wishes for the animation "
                                               "(optional; for example \"calm, few graphics\"):")
        if not accepted:
            return
        self.start(card, words=" ".join(words.split()), storyboard=self.storyboard_box.isChecked() or not card.footage)

    def clone_from_screenshot(self, images=None) -> None:
        """Pick 1-4 pictures (or ``images``), then make a story in the cloned look on the selected style's engine
        (none selected: closest_style)."""
        if images is None:
            images, _filter = QFileDialog.getOpenFileNames(self, "Clone a look: pick 1 to 4 screenshots", "",
                                                           IMAGE_FILTER)
        images = [str(path) for path in images or () if str(path).strip()]
        if not images:
            return
        if len(images) > MAX_IMAGES:
            self._say(f"Only the first {MAX_IMAGES} pictures are used.")
            images = images[:MAX_IMAGES]
        card = self.selected() or closest_style(images, self.styles)
        if card is None:
            self.status.setText("No style to build on: the Style Library has no styles with posters.")
            return
        self._say(f"Cloning the look of {len(images)} picture(s) on the engine of {card.name}.")
        self.start(card, images=images, storyboard=True)

    def start(self, card, *, words: str = "", storyboard: bool = False, images=()) -> bool:
        """Make the story in the background: agent_runtime.make_story (the edit's own flow) on a copy of the open
        sequence; the result is placed by story.apply (one undo step). False when it cannot start."""
        from background_jobs import Job
        from project import clone_data
        editor = self.editor
        if self.job is not None:
            self.status.setText("A story is being made; wait for it or press Cancel.")
            return False
        if editor is None or not editor.project.clips:
            self.status.setText("Open a sequence with your video first: the story is made for the open sequence.")
            return False
        project = clone_data(editor.project)
        provider = self.provider()
        if provider is None:
            return False
        import nasheeds
        islamic = nasheeds.is_islamic(editor.project)
        vision = getattr(self.window, "vision", None)

        def work(cancel, report):
            import agent_runtime
            import polish_recipe
            try:
                faces = polish_recipe.face_map(project, vision, cancel)
            except Exception:  # noqa: BLE001 - without faces the story keeps to the style's own places
                if cancel.is_set():
                    raise
                faces = {}
            design = SimpleNamespace(story={"style": card.key, "beats": []})
            compiled = SimpleNamespace(cold_open=None, removed=[], notes=[])
            import story_maker
            try:
                return agent_runtime.make_story(provider, project, design, compiled, None,
                                                SimpleNamespace(text=words), faces, islamic=islamic,
                                                cancel_event=cancel, progress=report, card=card,
                                                storyboard=storyboard, images=list(images))
            except story_maker.StoryError as error:  # A plain refusal (no traceback in the log)
                raise ValueError(str(error)) from error
        job = Job(work, self)
        job.note.connect(self._progress)
        job.succeeded.connect(lambda story: self._done(story, islamic))
        job.failed.connect(self._failed)
        job.cancelled.connect(self._cancelled)
        job.finished.connect(job.deleteLater)
        self.job, self._job_sequence = job, (editor.project.id, editor.project.sequence_name)
        self._busy(True)
        what = "cloned look" if images else card.name
        self._say(f"Making a story in the {what} for this sequence. Claude Code writes it on your Claude plan; it can "
                  "take a while.")
        job.start()
        return True

    def provider(self):
        """Claude Code on this PC (the story needs a whole page written: claude_cli's complete_text), with the plan
        model the owner chose for it in Auto Edit when that is Claude Code."""
        import ai_providers
        settings = getattr(getattr(self.window, "auto_edit", None), "settings", None)
        model = ""
        try:
            choice = settings.choice("plan") if settings is not None else None
            if choice and choice.get("provider") == "claude_cli":
                model = str(choice.get("model") or "")
            return ai_providers.make("claude_cli", model=model)
        except Exception as error:  # noqa: BLE001 - said in plain words
            self.status.setText(f"Claude Code is not ready: {error}")
            return None

    def cancel(self) -> None:
        if self.job is not None:
            self.job.cancel()
            self.status.setText("Stopping...")

    def shutdown(self) -> None:
        """The window closes: the story's work stops first (Claude Code and the render end with it)."""
        self._poster_timer.stop()
        self._stop_player()
        job = self.job
        if job is not None:
            job.cancel()
            try:
                job.blockSignals(True)
                job.wait(30000)
            except RuntimeError:  # Its thread already ended.
                pass
            self.job = None

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt's name
        self._stop_player()  # A story being made goes on in the background; reopening the panel shows it.
        super().closeEvent(event)

    def _busy(self, busy: bool) -> None:
        self.progress.setVisible(busy)
        self.cancel_button.setVisible(busy)
        self._update_buttons()

    def _update_buttons(self) -> None:
        idle = self.job is None
        chosen = self.grid.currentItem() is not None if hasattr(self, "grid") else False
        self.use_button.setEnabled(chosen)
        self.story_button.setEnabled(chosen and idle)
        self.clone_button.setEnabled(idle)

    def _say(self, text: str, *, chat: bool = True, kind: str = "") -> None:
        """A line in the panel's log; the important ones also in the Vidu chat and the status bar."""
        text = str(text or "").strip()
        if not text:
            return
        self.lines.append(text)
        self.log.appendPlainText(text)
        self.status.setText(text.splitlines()[0][:200])
        if not chat or self.window is None:
            return
        vidu_chat = getattr(getattr(self.window, "vidu", None), "chat", None)
        if vidu_chat is not None:
            vidu_chat.add("vidu", text, kind=kind)
        bar = getattr(self.window, "statusBar", None)
        if callable(bar):
            bar().showMessage(f"Style Library: {text.splitlines()[0][:200]}")

    def _progress(self, line: str) -> None:
        line = str(line or "").strip()
        if line:
            # The storyboard (several lines) also goes to the Vidu chat; the step lines stay here.
            self._say(line, chat="\n" in line)

    def _finish(self) -> None:
        self.job = None
        self._busy(False)

    def _failed(self, message: str) -> None:
        self._finish()
        self._say(f"The story was not made: {message}", kind="failed")

    def _cancelled(self) -> None:
        self._finish()
        self._say("Stopped. Nothing was added.")

    def _done(self, story, islamic: bool) -> None:
        """Put the story on the open sequence with story.apply - one undo step."""
        import command_layer
        self._finish()
        self.last_story = story
        editor = self.editor
        if editor is None or (editor.project.id, editor.project.sequence_name) != self._job_sequence:
            self._say(f"The story is ready, but the open sequence changed while it was made, so it was not placed. "
                      f"Its files are in {Path(story.page).parent if story.page else 'the stories folder'}.",
                      kind="failed")
            return
        revision, clips_before = editor.revision, len(editor.project.clips)
        try:
            with command_layer.source(editor, "ui"):
                command_layer.run(editor, "story.apply", story.args(islamic=islamic), source_name="ui")
        except (ValueError, OSError) as error:
            self._say(f"The story was made but could not be placed: {error}", kind="failed")
            return
        after = getattr(self.window, "_after_edit", None)
        if callable(after):
            after(revision, clips_before)
        extra = f" The new style's reusable prompt: {story.style_prompt}." if story.style_prompt else ""
        self._say(f"Done: the story in {story.style_name} is on the timeline ({len(story.clips)} part(s)). Ctrl+Z "
                  f"takes it out again.{extra}", kind="done")


def open_panel(window, *, clone: bool = False) -> StyleLibraryPanel:
    """Auto Edit > Style Library (Nafay 3D)... (one panel per window, shown again when it exists); ``clone``: the
    panel's "Clone from a Screenshot..." at once (Auto Edit > Clone from a Screenshot...)."""
    panel = getattr(window, "style_library_panel", None)
    if panel is None:
        panel = StyleLibraryPanel(window)
        window.style_library_panel = panel
    panel.show()
    panel.raise_()
    if clone:
        panel.grid.setCurrentItem(None)
        panel.clone_from_screenshot()
    return panel


__all__ = ["StyleLibraryPanel", "badges", "closest_style", "matches", "open_panel", "poster_pixmap"]
