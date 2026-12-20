"""Auto Edit > Watch Folders and the review queue (watch_folders.py).

Watch Folders lists the watched folders with what each does with a new file (an Auto Edit goal or a recipe); Add
Folder... chooses a folder and its goal or recipe, Remove forgets it (the folder and its files are not touched),
and a tick turns a watch off for a while. The review queue lists the planned files waiting for review: Open and
Review opens the file's project and its plan; Dismiss takes it off the list; Plan Again has a file that could not
be planned (no model reachable, a read error) tried again at the next look.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QListWidget, QListWidgetItem, QPushButton, QVBoxLayout)

from auto_plan import GOALS


class WatchFoldersDialog(QDialog):
    def __init__(self, store, recipe_names, parent=None):
        super().__init__(parent)
        self.store = store
        self.recipe_names = list(recipe_names)
        self.setWindowTitle("Auto Edit - Watch Folders")
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        intro = QLabel("New video or sound files in a watched folder get their own project and an Auto Edit plan "
                       "while Cutroom runs; they wait in the review queue until you look at them. The files are never "
                       "moved or changed.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.list = QListWidget()
        self.list.setAccessibleName("Watched folders")
        self.list.itemChanged.connect(self._toggled)
        layout.addWidget(self.list, 1)
        row = QHBoxLayout()
        add = QPushButton("Add Folder...")
        add.clicked.connect(self.add_folder)
        self.remove_button = QPushButton("Remove")
        self.remove_button.clicked.connect(self.remove_selected)
        row.addWidget(add)
        row.addWidget(self.remove_button)
        row.addStretch(1)
        layout.addLayout(row)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.refresh()

    def refresh(self) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for watch in self.store.watches():
            does = (f"recipe '{watch['recipe']}'" if watch.get("recipe")
                    else GOALS.get(watch.get("goal"), (watch.get("goal"),))[0])
            item = QListWidgetItem(f"{watch['folder']}  ->  {does}")
            item.setData(Qt.ItemDataRole.UserRole, watch["id"])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if watch.get("enabled", True) else Qt.CheckState.Unchecked)
            self.list.addItem(item)
        self.list.blockSignals(False)
        self.remove_button.setEnabled(self.list.count() > 0)

    def _toggled(self, item: QListWidgetItem) -> None:
        self.store.set_enabled(item.data(Qt.ItemDataRole.UserRole), item.checkState() == Qt.CheckState.Checked)

    def add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Folder to Watch", "",
                                                  QFileDialog.Option.DontUseNativeDialog)
        if not folder:
            return
        chooser = QDialog(self)
        chooser.setWindowTitle("What to Do with New Files")
        form = QFormLayout(chooser)
        what = QComboBox()
        for key, (title, _task, _tags) in GOALS.items():
            what.addItem(f"Auto Edit: {title}", ("goal", key))
        for name in self.recipe_names:
            what.addItem(f"Recipe: {name}", ("recipe", name))
        form.addRow(f"New files in {Path(folder).name}", what)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(chooser.accept)
        buttons.rejected.connect(chooser.reject)
        form.addRow(buttons)
        if not chooser.exec():
            return
        kind, value = what.currentData()
        try:
            if kind == "goal":
                self.store.add(folder, goal=value)
            else:
                self.store.add(folder, goal="", recipe=value)
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.status.setText(f"Watching {folder}. Files already there are left alone; new ones are planned.")
        self.refresh()

    def remove_selected(self) -> None:
        item = self.list.currentItem() or (self.list.item(0) if self.list.count() == 1 else None)
        if item is not None:
            self.store.remove(item.data(Qt.ItemDataRole.UserRole))
            self.refresh()


class ReviewQueueDialog(QDialog):
    """openRequested(queue item id): the window opens the project and the plan's review."""
    openRequested = Signal(str)

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.setWindowTitle("Auto Edit - Review Queue")
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Planned files from the watched folders, waiting for your review:"))
        self.list = QListWidget()
        self.list.setAccessibleName("Review queue")
        self.list.itemDoubleClicked.connect(lambda _item: self._open())
        self.list.currentItemChanged.connect(lambda *_args: self._update_buttons())
        layout.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.open_button = QPushButton("Open and Review")
        self.open_button.clicked.connect(self._open)
        self.dismiss_button = QPushButton("Dismiss")
        self.dismiss_button.clicked.connect(self._dismiss)
        self.again_button = QPushButton("Plan Again")
        self.again_button.setToolTip("A file that could not be planned is tried again at the next look (within "
                                     "half a minute), with the model chosen now.")
        self.again_button.clicked.connect(self._plan_again)
        row.addWidget(self.open_button)
        row.addWidget(self.dismiss_button)
        row.addWidget(self.again_button)
        row.addStretch(1)
        layout.addLayout(row)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.items: dict[str, dict] = {}
        self.refresh()

    def refresh(self) -> None:
        self.list.clear()
        self.items = {}
        for item in self.store.waiting():
            plan = item.get("plan") or {}
            what = (f"{len(plan.get('steps', []))} proposals" if plan else f"could not be planned: {item.get('error')}")
            entry = QListWidgetItem(f"{Path(item['file']).name}  ({item['created']}): {what}")
            entry.setData(Qt.ItemDataRole.UserRole, item["id"])
            self.list.addItem(entry)
            self.items[item["id"]] = item
        has = self.list.count() > 0
        self.open_button.setEnabled(has)
        self.dismiss_button.setEnabled(has)
        if has:
            self.list.setCurrentRow(0)
        self._update_buttons()

    def _update_buttons(self) -> None:
        item = self.items.get(self._selected())
        self.again_button.setEnabled(item is not None and not item.get("plan"))  # Only a failed item.

    def _selected(self) -> str:
        item = self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else ""

    def _open(self) -> None:
        if self._selected():
            self.openRequested.emit(self._selected())

    def _dismiss(self) -> None:
        if self._selected():
            self.store.finish(self._selected(), "dismissed")
            self.refresh()

    def _plan_again(self) -> None:
        item = self.store.plan_again(self._selected()) if self._selected() else None
        if item is not None:
            self.status.setText(f"{Path(item['file']).name} will be planned again at the next look (within half a "
                                "minute).")
            self.refresh()


__all__ = ["ReviewQueueDialog", "WatchFoldersDialog"]
