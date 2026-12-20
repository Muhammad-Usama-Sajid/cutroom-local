"""Scoped, user-configurable editor commands and local JSON shortcut presets."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import json
import os
from pathlib import Path
import tempfile

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QDialog, QDialogButtonBox, QFileDialog,
    QHBoxLayout, QHeaderView, QKeySequenceEdit, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QTableWidget,
    QTableWidgetItem, QTextEdit, QVBoxLayout, QWidget,
)


MAX_PRESET_BYTES = 1024 * 1024
PRESET_FORMAT = "cutroom-local-shortcuts"


def _normal_shortcut(text: str) -> str:
    if not isinstance(text, str) or len(text) > 200:
        raise ValueError("A shortcut must be text with at most 200 characters.")
    sequence = QKeySequence.fromString(text, QKeySequence.SequenceFormat.PortableText)
    result = sequence.toString(QKeySequence.SequenceFormat.PortableText)
    if text.strip() and not result:
        raise ValueError("That is not a valid keyboard shortcut.")
    if any(sequence[index].key() == Qt.Key.Key_unknown for index in range(sequence.count())):
        raise ValueError("That is not a valid keyboard shortcut.")
    return result


@lru_cache(maxsize=1024)
def _chords(text: str) -> tuple[int, ...]:
    # Pure parse of portable text; memoized because registration checks every
    # pair of bindings (measured ~100 ms of window startup before caching).
    sequence = QKeySequence.fromString(text, QKeySequence.SequenceFormat.PortableText)
    return tuple(sequence[index].toCombined() for index in range(sequence.count()))


def _conflict(first: str, second: str) -> bool:
    left, right = _chords(first), _chords(second)
    return bool(left and right and left[:min(len(left), len(right))] == right[:min(len(left), len(right))])


def _atomic_json(path: Path, data: dict) -> None:
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if len(payload.encode("utf-8")) > MAX_PRESET_BYTES:
        raise ValueError("Shortcut presets are limited to 1 MB.")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        temporary = Path(name)
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


@dataclass(frozen=True)
class Command:
    id: str
    action: QAction
    scope: str
    default_shortcut: str

    @property
    def name(self) -> str:
        return self.action.text().replace("&", "")


class CommandManager(QObject):
    """Keep QAction shortcuts visible, filtering unsafe scopes before activation.

    Global commands can run anywhere in this window. Timeline commands require
    focus in the timeline panel, and never run while typing in a text/spin
    editor. Explicit clicks and the command palette still invoke their actions.
    """

    def __init__(self, window: QWidget, timeline_widget: QWidget, settings_path: Path) -> None:
        super().__init__(window)
        self.window = window
        self.timeline_widget = timeline_widget
        self.settings_path = Path(settings_path)
        self._commands: dict[str, Command] = {}
        app = QApplication.instance()
        if app is None:
            raise RuntimeError("Create QApplication before registering commands.")
        app.installEventFilter(self)

    @property
    def commands(self) -> tuple[Command, ...]:
        return tuple(self._commands.values())

    def register(self, command_id: str, action: QAction, scope: str = "global") -> None:
        if not isinstance(command_id, str) or not command_id or len(command_id) > 128:
            raise ValueError("Command IDs must be nonempty text of at most 128 characters.")
        if command_id in self._commands:
            raise ValueError(f"Command already registered: {command_id}")
        if scope not in ("global", "timeline", "playback"):
            raise ValueError("Command scope must be global, timeline or playback.")
        default = action.shortcut().toString(QKeySequence.SequenceFormat.PortableText)
        self._validate_binding(command_id, default)
        self._commands[command_id] = Command(command_id, action, scope, default)
        action.installEventFilter(self)

    def shortcut(self, command_id: str) -> str:
        return self._command(command_id).action.shortcut().toString(QKeySequence.SequenceFormat.PortableText)

    def _command(self, command_id: str) -> Command:
        try:
            return self._commands[command_id]
        except KeyError as error:
            raise ValueError(f"Unknown command: {command_id}") from error

    def _validate_binding(self, command_id: str, shortcut: str, bindings: dict[str, str] | None = None) -> None:
        if not _chords(shortcut):
            return  # An empty binding cannot conflict (_conflict requires both).
        for other in self._commands.values():
            candidate = bindings.get(other.id, self.shortcut(other.id)) if bindings is not None else self.shortcut(other.id)
            if other.id != command_id and _conflict(shortcut, candidate):
                raise ValueError(f"{shortcut} conflicts with {other.name} ({candidate}). Choose another shortcut.")

    def set_shortcut(self, command_id: str, text: str) -> None:
        command = self._command(command_id)
        normalized = _normal_shortcut(text)
        self._validate_binding(command_id, normalized)
        command.action.setShortcut(QKeySequence.fromString(normalized, QKeySequence.SequenceFormat.PortableText))

    def reset_defaults(self) -> None:
        self._apply_bindings({command.id: command.default_shortcut for command in self.commands})

    def _apply_bindings(self, overrides: dict[str, str]) -> None:
        proposed = {command.id: overrides.get(command.id, self.shortcut(command.id)) for command in self.commands}
        proposed = {key: _normal_shortcut(value) for key, value in proposed.items()}
        for command_id, shortcut in proposed.items():
            self._validate_binding(command_id, shortcut, proposed)
        for command_id, shortcut in proposed.items():
            self._command(command_id).action.setShortcut(QKeySequence.fromString(shortcut, QKeySequence.SequenceFormat.PortableText))

    def save(self, path: Path | None = None) -> None:
        _atomic_json(Path(path or self.settings_path), {
            "format": PRESET_FORMAT,
            "schema_version": 1,
            "bindings": {command.id: self.shortcut(command.id) for command in self.commands},
        })

    def load(self, path: Path | None = None) -> bool:
        target = Path(path or self.settings_path)
        if not target.exists():
            return False
        if target.stat().st_size > MAX_PRESET_BYTES:
            raise ValueError("Shortcut presets are limited to 1 MB.")
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (ValueError, UnicodeError) as error:
            raise ValueError("The shortcut preset is not valid UTF-8 JSON.") from error
        if not isinstance(data, dict) or data.get("format") != PRESET_FORMAT or type(data.get("schema_version")) is not int or data["schema_version"] != 1:
            raise ValueError("Unsupported shortcut preset format or version.")
        bindings = data.get("bindings")
        if not isinstance(bindings, dict) or len(bindings) > 10000 or not all(isinstance(key, str) and isinstance(value, str) for key, value in bindings.items()):
            raise ValueError("Invalid shortcut preset bindings.")
        # Unknown future commands are retained by their app version, not run.
        self._apply_bindings({key: value for key, value in bindings.items() if key in self._commands})
        return True

    @staticmethod
    def _text_focus(widget: QWidget | None) -> bool:
        while widget is not None:
            if isinstance(widget, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox)):
                return True
            widget = widget.parentWidget()
        return False

    def _allowed(self, command: Command) -> bool:
        focus = QApplication.focusWidget()
        if focus is not None and not (focus is self.window or self.window.isAncestorOf(focus)):
            return False
        if command.scope == "global":
            return True
        if self._text_focus(focus):
            return False
        if command.scope == "playback":
            return True  # Anywhere but a text field (Space plays / pauses).
        return focus is self.timeline_widget or (focus is not None and self.timeline_widget.isAncestorOf(focus))

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Shortcut and isinstance(watched, QAction):
            command = next((value for value in self._commands.values() if value.action is watched), None)
            if command is not None and not self._allowed(command):
                return True
        elif event.type() == QEvent.Type.ShortcutOverride and isinstance(watched, QWidget):
            if watched is self.window or self.window.isAncestorOf(watched):
                combination = event.keyCombination().toCombined()
                for command in self._commands.values():
                    sequence = _chords(self.shortcut(command.id))
                    if sequence and sequence[0] == combination and not self._allowed(command):
                        # Prevent Qt from consuming a letter/Delete as a native
                        # shortcut, so the text editor receives its key press.
                        event.accept()
                        return True
        return super().eventFilter(watched, event)

    def show_palette(self) -> None:
        dialog = QDialog(self.window)
        dialog.setWindowTitle("Search Commands")
        dialog.resize(620, 420)
        layout = QVBoxLayout(dialog)
        query = QLineEdit()
        query.setPlaceholderText("Search commands by name or shortcut")
        query.setAccessibleName("Command search")
        layout.addWidget(query)
        results = QListWidget()
        layout.addWidget(results)
        layout.addWidget(QLabel("Choose a command and press Enter, or double-click it."))

        def update(text=""):
            results.clear()
            for command in self.commands:
                shortcut = self.shortcut(command.id)
                label = f"{command.name}    {shortcut}    [{command.scope}]"
                if text.casefold() in label.casefold():
                    item = QListWidgetItem(label)
                    item.setData(Qt.ItemDataRole.UserRole, command.id)
                    if not command.action.isEnabled():
                        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
                    results.addItem(item)
            for row in range(results.count()):
                if results.item(row).flags() & Qt.ItemFlag.ItemIsEnabled:
                    results.setCurrentRow(row)
                    break

        def activate():
            item = results.currentItem()
            if item is not None:
                command = self._command(item.data(Qt.ItemDataRole.UserRole))
                if command.action.isEnabled():
                    dialog.accept()
                    command.action.trigger()

        query.textChanged.connect(update)
        query.returnPressed.connect(activate)
        results.itemActivated.connect(lambda _item: activate())
        update()
        query.setFocus()
        dialog.exec()

    def show_shortcut_editor(self) -> None:
        dialog = QDialog(self.window)
        dialog.setWindowTitle("Keyboard Shortcuts")
        dialog.resize(720, 500)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Timeline shortcuts require timeline focus and are disabled while typing."))
        query = QLineEdit()
        query.setPlaceholderText("Filter commands")
        layout.addWidget(query)
        table = QTableWidget(0, 3)
        table.setHorizontalHeaderLabels(["Command", "Scope", "Shortcut"])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(table)
        editor_row = QHBoxLayout()
        key_editor = QKeySequenceEdit()
        key_editor.setAccessibleName("New keyboard shortcut")
        editor_row.addWidget(key_editor, 1)
        assign = QPushButton("Assign")
        clear = QPushButton("Clear")
        editor_row.addWidget(assign)
        editor_row.addWidget(clear)
        layout.addLayout(editor_row)
        feedback = QLabel("")
        feedback.setWordWrap(True)
        layout.addWidget(feedback)

        def refresh(text=None):
            text = query.text() if text is None else text
            selected = table.item(table.currentRow(), 0)
            selected_id = selected.data(Qt.ItemDataRole.UserRole) if selected else None
            table.setRowCount(0)
            for command in self.commands:
                if text.casefold() not in (command.name + " " + self.shortcut(command.id)).casefold():
                    continue
                row = table.rowCount()
                table.insertRow(row)
                for column, value in enumerate((command.name, command.scope, self.shortcut(command.id))):
                    item = QTableWidgetItem(value)
                    item.setData(Qt.ItemDataRole.UserRole, command.id)
                    table.setItem(row, column, item)
                if command.id == selected_id:
                    table.selectRow(row)
            if table.currentRow() < 0 and table.rowCount():
                table.selectRow(0)

        def select():
            item = table.item(table.currentRow(), 0)
            if item:
                key_editor.setKeySequence(QKeySequence(self.shortcut(item.data(Qt.ItemDataRole.UserRole))))

        def apply(clear_binding=False):
            item = table.item(table.currentRow(), 0)
            if not item:
                return
            try:
                text = "" if clear_binding else key_editor.keySequence().toString(QKeySequence.SequenceFormat.PortableText)
                self.set_shortcut(item.data(Qt.ItemDataRole.UserRole), text)
                self.save()
            except (OSError, ValueError) as error:
                feedback.setText(str(error))
            else:
                feedback.setText("Shortcut saved.")
                refresh()

        def preset(save_preset: bool):
            if save_preset:
                filename, _ = QFileDialog.getSaveFileName(dialog, "Export Shortcut Preset", "shortcuts.json", "Shortcut presets (*.json)", options=QFileDialog.Option.DontUseNativeDialog)
            else:
                filename, _ = QFileDialog.getOpenFileName(dialog, "Import Shortcut Preset", "", "Shortcut presets (*.json)", options=QFileDialog.Option.DontUseNativeDialog)
            if not filename:
                return
            path = Path(filename)
            if save_preset and path.suffix.lower() != ".json":
                path = Path(str(path) + ".json")
                if path.exists() and QMessageBox.question(dialog, "Replace Existing Preset", f"Replace {path}?", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                    return
            try:
                if save_preset:
                    self.save(path)
                else:
                    self.load(path)
                    self.save()
                feedback.setText("Preset exported." if save_preset else "Preset imported and saved.")
                refresh()
            except (OSError, ValueError) as error:
                feedback.setText(str(error))

        bottom = QHBoxLayout()
        for title, callback in (("Import Preset...", lambda: preset(False)), ("Export Preset...", lambda: preset(True))):
            button = QPushButton(title)
            button.clicked.connect(callback)
            bottom.addWidget(button)
        reset = QPushButton("Reset to Defaults")
        def defaults():
            try:
                self.reset_defaults()
                self.save()
                feedback.setText("Default shortcuts restored and saved.")
                refresh()
            except (OSError, ValueError) as error:
                feedback.setText(str(error))
        reset.clicked.connect(defaults)
        bottom.addWidget(reset)
        bottom.addStretch()
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dialog.reject)
        bottom.addWidget(close)
        layout.addLayout(bottom)
        query.textChanged.connect(refresh)
        table.itemSelectionChanged.connect(select)
        assign.clicked.connect(lambda: apply(False))
        clear.clicked.connect(lambda: apply(True))
        refresh()
        dialog.exec()
