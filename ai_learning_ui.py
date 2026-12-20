"""Auto Edit > What Auto Edit Learned... (ai_learning.py): the suggestions Auto Edit made from your corrections and
the preferences you accepted. A suggestion is accepted (its text can be edited first) or dismissed; a preference
can be switched off or deleted. Nothing is learned without your approval, and everything here can be undone.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QInputDialog, QLabel, QListWidget,
                               QListWidgetItem, QPushButton, QVBoxLayout)

from auto_plan import GOALS


class LearnedDialog(QDialog):
    def __init__(self, learning, parent=None):
        super().__init__(parent)
        self.learning = learning
        self.setWindowTitle("Auto Edit - What Auto Edit Learned")
        self.setMinimumWidth(600)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Suggestions from your corrections (accept to make Auto Edit follow them):"))
        self.suggestions = QListWidget()
        self.suggestions.setAccessibleName("Suggestions")
        layout.addWidget(self.suggestions, 1)
        row = QHBoxLayout()
        self.accept_button = QPushButton("Accept...")
        self.accept_button.clicked.connect(self._accept)
        self.dismiss_button = QPushButton("Dismiss")
        self.dismiss_button.clicked.connect(self._dismiss)
        row.addWidget(self.accept_button)
        row.addWidget(self.dismiss_button)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addWidget(QLabel("Preferences Auto Edit follows (untick to pause one):"))
        self.preferences = QListWidget()
        self.preferences.setAccessibleName("Preferences")
        self.preferences.itemChanged.connect(self._toggled)
        layout.addWidget(self.preferences, 1)
        row = QHBoxLayout()
        self.delete_button = QPushButton("Delete")
        self.delete_button.clicked.connect(self._delete)
        row.addWidget(self.delete_button)
        row.addStretch(1)
        layout.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.refresh()

    def refresh(self) -> None:
        self.suggestions.clear()
        self._suggestions = self.learning.suggestions()
        for index, suggestion in enumerate(self._suggestions):
            goal = GOALS.get(suggestion["goal"], (suggestion["goal"],))[0]
            item = QListWidgetItem(f"{goal}: {suggestion['text']}  ({suggestion['why']})")
            item.setData(Qt.ItemDataRole.UserRole, index)
            self.suggestions.addItem(item)
        if not self._suggestions:
            self.suggestions.addItem(QListWidgetItem("Nothing yet: suggestions appear after a pattern repeats "
                                                     "(three times)."))
        self.accept_button.setEnabled(bool(self._suggestions))
        self.dismiss_button.setEnabled(bool(self._suggestions))
        self.preferences.blockSignals(True)
        self.preferences.clear()
        for preference in self.learning.preferences():
            goal = GOALS.get(preference["goal"], (preference["goal"],))[0]
            item = QListWidgetItem(f"{goal}: {preference['text']}")
            item.setData(Qt.ItemDataRole.UserRole, preference["id"])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if preference.get("enabled") else Qt.CheckState.Unchecked)
            item.setToolTip(preference.get("why", ""))
            self.preferences.addItem(item)
        self.preferences.blockSignals(False)
        self.delete_button.setEnabled(self.preferences.count() > 0)

    def _current_suggestion(self):
        item = self.suggestions.currentItem() or self.suggestions.item(0)
        index = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        return self._suggestions[index] if index is not None else None

    def _accept(self) -> None:
        suggestion = self._current_suggestion()
        if suggestion is None:
            return
        text, accepted = QInputDialog.getText(self, "Accept Suggestion", "Auto Edit will be told:",
                                              text=suggestion["text"])
        if accepted and text.strip():
            self.learning.accept(suggestion, text)
            self.refresh()

    def _dismiss(self) -> None:
        suggestion = self._current_suggestion()
        if suggestion is not None:
            self.learning.dismiss(suggestion["id"])
            self.refresh()

    def _toggled(self, item: QListWidgetItem) -> None:
        self.learning.set_enabled(item.data(Qt.ItemDataRole.UserRole), item.checkState() == Qt.CheckState.Checked)

    def _delete(self) -> None:
        item = self.preferences.currentItem() or self.preferences.item(0)
        if item is not None:
            self.learning.delete(item.data(Qt.ItemDataRole.UserRole))
            self.refresh()


__all__ = ["LearnedDialog"]
