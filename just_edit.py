"""Just Edit: the start screen that IS the product (request 133, PLAN_FINISHED_PRODUCT.md stage 5).

The owner (1 Dec 2026): "I only put the video in and it edits it ... I do not have time to tell it every thing." So
this window has only:

    one big drop area ("Drop your videos here") and a Choose Videos... button,
    an optional wish for the videos dropped next (empty: his standing order, vidu_overnight.STANDING_ORDER),
    the list of videos: waiting, being edited, finished (with the time it took) or not finished (why),
    on a finished video: Play, Open Folder, Do It Again (an optional note), Open in Editor, and his mark (1-10),
    Open the Full Editor.

The videos go into the same saved queue as Edit Videos Overnight (vidu_overnight.QueueStore) and are edited one after
another by its Runner in the main window; the results go to Videos\\Cutroom Out. Nothing here changes a project by
itself. The window asks the main window for three things through its callables: ``start`` (start the queue when it
is idle), ``open_project(path)`` and ``show_editor()``.
"""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton, QSizePolicy, QVBoxLayout, QWidget)

import ui_icons
import ui_theme
from ui_kit import RADIUS_CARD, SPACE, EmptyState, caption, hint, section_title
import vidu_overnight

REFRESH_MS = 2000
STATUS_WORDS = {"waiting": "Waiting", "editing": "Being edited...", "exporting": "Making the video file...",
                "done": "Finished", "failed": "Not finished"}
STATUS_TOKENS = {"done": "state.ok", "failed": "state.danger", "editing": "accent", "exporting": "accent"}
MARKS = ["Your mark", *[f"{number} / 10" for number in range(1, 11)]]


def video_paths(urls_or_paths) -> list[str]:
    """The video files among dropped urls / paths (other files are left out)."""
    found = []
    for item in urls_or_paths:
        path = item.toLocalFile() if hasattr(item, "toLocalFile") else str(item)
        if path and Path(path).suffix.lower() in vidu_overnight.VIDEO_SUFFIXES and Path(path).is_file():
            found.append(os.path.normpath(path))  # Qt's "C:/..." and Windows' "C:\..." are one file.
    return found


def _minutes(item: dict) -> str:
    import time
    try:
        began = time.mktime(time.strptime(item["started"], "%Y-%m-%d %H:%M:%S"))
        ended = time.mktime(time.strptime(item["ended"], "%Y-%m-%d %H:%M:%S"))
    except (KeyError, ValueError):
        return ""
    minutes = max(1, round((ended - began) / 60))
    return f" in {minutes} minute{'s' if minutes != 1 else ''}"


class DropArea(QFrame):
    """The big drop target. ``dropped(paths)`` for the video files dropped or chosen."""

    dropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setObjectName("justEditDrop")
        self.setMinimumHeight(190)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE[2] * 2, SPACE[2] * 2, SPACE[2] * 2, SPACE[2] * 2)
        layout.setSpacing(SPACE[1])
        layout.addStretch(1)
        icon = QLabel()
        icon.setPixmap(ui_icons.pixmap("upload", "text.secondary", 36))
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(icon)
        self.title = QLabel("Drop your videos here")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        font = self.title.font()
        font.setPointSizeF(font.pointSizeF() * 1.6)
        font.setWeight(font.Weight.DemiBold)
        self.title.setFont(font)
        layout.addWidget(self.title)
        line = hint("Cutroom edits them for you: voice, cuts, captions, colour, animations, B-roll and sound.")
        line.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(line)
        self.choose = QPushButton("Choose Videos...")
        self.choose.setIcon(ui_icons.icon("folder-open", "text.primary", 16))
        self.choose.clicked.connect(self._choose)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.choose)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addStretch(1)
        self._hover(False)

    def _hover(self, on: bool) -> None:
        border = ui_theme.color("accent" if on else "line.strong").name()
        fill = ui_theme.color("surface.raised" if on else "surface.sunken").name()
        self.setStyleSheet(f"#justEditDrop {{ border: 2px dashed {border}; border-radius: {RADIUS_CARD * 2}px; "
                           f"background: {fill}; }}")

    def dragEnterEvent(self, event):  # noqa: N802 - Qt's name
        if video_paths(event.mimeData().urls()):
            event.acceptProposedAction()
            self._hover(True)

    def dragLeaveEvent(self, event):  # noqa: N802
        self._hover(False)

    def dropEvent(self, event):  # noqa: N802
        self._hover(False)
        paths = video_paths(event.mimeData().urls())
        if paths:
            event.acceptProposedAction()
            self.dropped.emit(paths)

    def _choose(self) -> None:
        paths, _filter = QFileDialog.getOpenFileNames(self, "Choose Videos", "", vidu_overnight.VIDEO_FILTER)
        paths = video_paths(paths)
        if paths:
            self.dropped.emit(paths)


class VideoRow(QWidget):
    """One video of the queue: its name, its state, and on a finished video its buttons and mark."""

    def __init__(self, item: dict, owner: "JustEditWindow"):
        super().__init__()
        self.item_id = item["id"]
        layout = QHBoxLayout(self)
        layout.setContentsMargins(SPACE[1], SPACE[0], SPACE[1], SPACE[0])
        layout.setSpacing(SPACE[1])
        text = QVBoxLayout()
        text.setSpacing(0)
        name = QLabel(Path(item["file"]).name)
        font = name.font()
        font.setWeight(font.Weight.DemiBold)
        name.setFont(font)
        text.addWidget(name)
        status = item.get("status", "waiting")
        words = STATUS_WORDS.get(status, status)
        if status == "done":
            words += _minutes(item)
        elif status == "failed" and item.get("error"):
            words += f": {str(item['error'])[:140]}"
        if item.get("words"):
            words += f'   (your wish: "{item["words"][:80]}")'
        self.status = caption(words)
        self.status.setWordWrap(True)  # A long reason wraps; the buttons always stay in the row.
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        if status in STATUS_TOKENS:
            self.status.setStyleSheet(f"color: {ui_theme.color(STATUS_TOKENS[status]).name()};")
        text.addWidget(self.status)
        layout.addLayout(text, 1)
        self.buttons = {}
        done = status == "done" and item.get("mp4")
        for key, label, icon in (("play", "Play", "play"), ("folder", "Open Folder", "folder"),
                                 ("again", "Do It Again", "refresh-cw"), ("editor", "Open in Editor", "film")):
            if key in ("play", "folder", "editor") and not done:
                continue
            if key == "again" and status not in ("done", "failed"):
                continue
            button = QPushButton(label)
            button.setIcon(ui_icons.icon(icon, "text.primary", 16))
            button.clicked.connect(lambda _checked=False, k=key: owner.row_action(self.item_id, k))
            layout.addWidget(button)
            self.buttons[key] = button
        self.mark = None
        if done:
            self.mark = QComboBox()
            self.mark.setAccessibleName("Your mark out of 10")
            self.mark.addItems(MARKS)
            self.mark.setCurrentIndex(int(item.get("mark") or 0))
            self.mark.currentIndexChanged.connect(lambda index: owner.set_mark(self.item_id, index))
            layout.addWidget(self.mark)


class JustEditWindow(QWidget):
    """The start screen: drop videos, get them back edited."""

    progress_line = Signal(str)

    def __init__(self, store: vidu_overnight.QueueStore, *, start, open_project, show_editor, parent=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle("Cutroom - Just Edit")
        self.setObjectName("justEdit")
        self.store, self._start, self._open_project, self._show_editor = store, start, open_project, show_editor
        self.setStyleSheet(f"#justEdit {{ background: {ui_theme.color('surface.window').name()}; }}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE[2] * 2, SPACE[2] * 2, SPACE[2] * 2, SPACE[2])
        layout.setSpacing(SPACE[2])
        self.drop = DropArea()
        self.drop.dropped.connect(self.add_videos)
        layout.addWidget(self.drop)
        self.wish = QLineEdit()
        self.wish.setPlaceholderText("A wish for the next videos (optional), for example: no music, English captions")
        self.wish.setAccessibleName("A wish for the next videos")
        layout.addWidget(self.wish)
        layout.addWidget(section_title("Your videos"))
        self.list = QListWidget()
        self.list.setAccessibleName("Your videos")
        self.list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list.setSpacing(SPACE[0])
        layout.addWidget(self.list, 1)
        self.empty = EmptyState("No videos yet. Drop a video above; the finished edit appears here and in "
                                f"{vidu_overnight.out_folder()}.")
        layout.addWidget(self.empty)
        self.working = caption("")
        layout.addWidget(self.working)
        footer = QHBoxLayout()
        self.out_button = QPushButton("Open the Finished Videos Folder")
        self.out_button.setIcon(ui_icons.icon("folder-open", "text.primary", 16))
        self.out_button.clicked.connect(self._open_out)
        self.editor_button = QPushButton("Open the Full Editor")
        self.editor_button.setIcon(ui_icons.icon("panel-left", "text.primary", 16))
        self.editor_button.clicked.connect(self._show_editor)
        footer.addWidget(self.out_button)
        footer.addStretch(1)
        footer.addWidget(self.editor_button)
        layout.addLayout(footer)
        self.progress_line.connect(self._progress)
        self.timer = QTimer(self)
        self.timer.setInterval(REFRESH_MS)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self._shown = None
        self.resize(QSize(900, 680))
        self.refresh()

    # ----- the queue
    def add_videos(self, paths) -> list[dict]:
        """The videos go to the end of the queue with the wish (if any); the queue starts when Cutroom is free."""
        self.store.load()
        wish = " ".join(self.wish.text().split())
        added = [self.store.add(path, words=wish, output=vidu_overnight.out_folder()) for path in paths]
        self.wish.clear()
        self.refresh(force=True)
        self._start()
        return added

    def refresh(self, force: bool = False) -> None:
        self.store.load()
        shown = [(item["id"], item.get("status"), item.get("mark"), item.get("mp4"))
                 for item in self.store.items]
        if shown == self._shown and not force:
            return
        self._shown = shown
        self.list.clear()
        for item in reversed(self.store.items):  # The newest first.
            row = VideoRow(item, self)
            entry = QListWidgetItem()
            hint_size = row.sizeHint()
            entry.setSizeHint(QSize(0, max(hint_size.height(), 52)))  # The row takes the list's width, never more.
            self.list.addItem(entry)
            self.list.setItemWidget(entry, row)
        self.list.setVisible(bool(self.store.items))
        self.empty.setVisible(not self.store.items)

    def item(self, item_id: str) -> dict | None:
        return next((item for item in self.store.items if item["id"] == item_id), None)

    def row(self, item_id: str) -> VideoRow | None:
        for index in range(self.list.count()):
            widget = self.list.itemWidget(self.list.item(index))
            if isinstance(widget, VideoRow) and widget.item_id == item_id:
                return widget
        return None

    def row_action(self, item_id: str, key: str) -> None:
        item = self.item(item_id)
        if item is None:
            return
        if key == "play":
            QDesktopServices.openUrl(QUrl.fromLocalFile(item["mp4"]))
        elif key == "folder":
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(item["mp4"]).parent)))
        elif key == "editor":
            self._open_project(item.get("project", ""))
        elif key == "again":
            note, ok = QInputDialog.getText(self, "Do It Again", "What should be different? (optional)")
            if ok:
                self.again(item_id, note)

    def again(self, item_id: str, note: str = "") -> dict | None:
        """The same video once more, with the note as its wish (empty: the standing order again)."""
        item = self.item(item_id)
        if item is None:
            return None
        made = self.store.add(item["file"], words=note, output=item.get("output") or vidu_overnight.out_folder())
        self.refresh(force=True)
        self._start()
        return made

    def set_mark(self, item_id: str, index: int) -> None:
        """His mark (1-10; 0 = none) on a finished video, kept in the queue (the proof's scorecard reads it)."""
        self.store.load()
        self.store.update(item_id, mark=int(index))

    def _progress(self, words: str) -> None:
        self.working.setText(words)

    def _open_out(self) -> None:
        folder = vidu_overnight.out_folder()
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.fspath(folder)))


__all__ = ["DropArea", "JustEditWindow", "VideoRow", "video_paths"]
