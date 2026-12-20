"""The Home page (UI_GAP_LIST row 4): start a new video in the right shape, or open a recent project.

File > Home... shows it, and Cutroom shows it when it starts (unless "Show this page when Cutroom starts" is
unticked). It never blocks: it is a separate window that closes itself after a choice.

    New Landscape 16:9   1920 x 1080
    New Shorts 9:16      1080 x 1920 (Shorts, Reels, TikTok)
    New Square 1:1       1080 x 1080
    Open Project...      the usual dialog
    Recent projects      double-click (or Open) one; a file that is gone is shown greyed with a note

The page only asks: newRequested(width, height), openRequested(), recentRequested(path), and showAtStartChanged.
"""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QListWidget, QListWidgetItem, QPushButton,
                               QVBoxLayout)

import ui_icons
from ui_kit import EmptyState, caption, section_title

SHAPES = (("New Landscape 16:9", "YouTube and long videos", 1920, 1080, "monitor"),
          ("New Shorts 9:16", "Shorts, Reels and TikTok", 1080, 1920, "proportions"),
          ("New Square 1:1", "Feed posts", 1080, 1080, "square"))


class HomePage(QDialog):
    newRequested = Signal(int, int)
    openRequested = Signal()
    recentRequested = Signal(str)
    showAtStartChanged = Signal(bool)

    def __init__(self, recent, *, show_at_start: bool = True, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Home - Cutroom Local")
        self.setModal(False)
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(8)
        layout.addWidget(section_title("Start a new video"))
        shapes = QHBoxLayout()
        self.shape_buttons = []
        for title, use, width, height, icon_name in SHAPES:
            button = QPushButton(f"{title}\n{use}")
            button.setIcon(ui_icons.icon(icon_name, "text.primary", 24))
            button.setIconSize(QSize(24, 24))
            button.setMinimumHeight(64)
            button.setToolTip(f"A new project whose sequence is {width} x {height}.")
            button.clicked.connect(lambda _checked=False, w=width, h=height: self._choose_new(w, h))
            shapes.addWidget(button)
            self.shape_buttons.append(button)
        layout.addLayout(shapes)
        open_row = QHBoxLayout()
        open_row.addWidget(section_title("Recent projects"), 1)
        self.open_button = QPushButton("Open Project...")
        self.open_button.clicked.connect(self._choose_open)
        open_row.addWidget(self.open_button)
        layout.addLayout(open_row)
        self.list = QListWidget()
        self.list.setAccessibleName("Recent projects")
        self.list.itemDoubleClicked.connect(self._choose_recent)
        layout.addWidget(self.list, 1)
        self.empty = EmptyState("No recent projects yet. Projects you open or save appear here.")
        layout.addWidget(self.empty)
        self.show_box = QCheckBox("Show this page when Cutroom starts")
        self.show_box.setChecked(show_at_start)
        self.show_box.toggled.connect(self.showAtStartChanged.emit)
        layout.addWidget(self.show_box)
        layout.addWidget(caption("File > Home... opens this page again; File > Open Recent lists the same projects."))
        self.set_recent(recent)

    def set_recent(self, recent) -> None:
        self.list.clear()
        for entry in recent:
            when = datetime.fromtimestamp(entry.when).strftime("%d %b %Y, %H:%M") if entry.when else ""
            item = QListWidgetItem(f"{entry.name}    {when}" + ("" if entry.exists else "    (file not found)"))
            item.setData(Qt.ItemDataRole.UserRole, str(entry.path))
            item.setToolTip(str(entry.path))
            if not entry.exists:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            self.list.addItem(item)
        self.list.setVisible(self.list.count() > 0)
        self.empty.setVisible(self.list.count() == 0)

    def _choose_new(self, width: int, height: int) -> None:
        self.close()
        self.newRequested.emit(width, height)

    def _choose_open(self) -> None:
        self.close()
        self.openRequested.emit()

    def _choose_recent(self, item) -> None:
        if not item.flags() & Qt.ItemFlag.ItemIsEnabled:
            return
        self.close()
        self.recentRequested.emit(item.data(Qt.ItemDataRole.UserRole))


__all__ = ["HomePage", "SHAPES"]
