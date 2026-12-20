"""Picture and Motion > Insert Motion Graphics (Remotion / HyperFrames)... (engines.py, docs/ENGINES.md; task
ENGINES-UI).

The owner picks a composition of an engine he installed himself, types its words (an Urdu field runs right to
left) and clicks Render. The render runs on a worker thread (background_jobs.Job) with a progress bar and Cancel in
the dialog, so the window does not freeze. When it is done, engine.render_layer places it: the command finds the
file just made by its content key (nothing renders twice) and puts it on a new top video track at the start time,
as ONE undo. Change... saves the engine folder in "<data folder>/engines.json" (engines.save_settings).
"""

from __future__ import annotations

import os
from pathlib import Path
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QProgressBar, QPushButton, QVBoxLayout, QWidget)

from background_jobs import Job
import engines
import fonts
import ui_icons
import ui_theme
from ui_kit import caption, hint, section_title

TITLE = "Insert Motion Graphics"
INTRO = ("Make an animated title, lower third or name card with Remotion or HyperFrames (you install them "
         "yourself). Cutroom renders it with a see-through background and puts it on a new video track on top. "
         "A render takes about half a minute.")
REMOTION_NOTE = "Free for you as an individual creator (Remotion's licence); never sold with Cutroom."
URDU_TIP = ("Urdu words: choose a HyperFrames composition. HyperFrames shows Urdu in Nastaliq letters; Remotion "
            "shows it in a plain Naskh letter.")
NO_ENGINE_WORDS = ("No Remotion or HyperFrames was found. Click Change... and choose the folder that holds the "
                   "\"remotion\" or \"hyperframes\" folder. docs/ENGINES.md says how to install them.")
OTHER_SETTINGS = "Colours and other settings keep the composition's own values."
NO_WORDS = "This composition has no words to change."


def runner_for(editor) -> engines.BaseRunner:
    """The runner engine.render_layer uses for ``editor``: its engine_runner, else the one engines.json names."""
    return getattr(editor, "engine_runner", None) or engines.EngineRunner.from_settings(
        getattr(editor, "engine_data_dir", None))


def field_label(name: str) -> str:
    """"subtitle" -> "Subtitle", "lowerText" -> "Lower text"."""
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name).replace("_", " ").strip()
    return words[:1].upper() + words[1:].lower() if words else name


def _colour(label: QLabel, token: str) -> None:
    label.setStyleSheet(f"color: {ui_theme.color(token).name()};")


class EnginesDialog(QDialog):
    """``place(args) -> result or None`` runs engine.render_layer with the dialog's values after the render (the
    window's _edit); ``result`` holds what it returned and ``made`` the render's facts."""

    def __init__(self, parent, editor, *, start_ms: int = 0, place=None, data_dir=None):
        super().__init__(parent)
        self.editor = editor
        self.data_dir = Path(data_dir) if data_dir else (
            Path(editor.engine_data_dir) if getattr(editor, "engine_data_dir", None) else None)
        self.place = place
        self.runner: engines.BaseRunner | None = None
        self.compositions: list[engines.Composition] = []
        self.fields: dict[str, QLineEdit] = {}
        self.job: Job | None = None
        self.made: dict | None = None
        self.placed: dict | None = None
        self._args: dict = {}
        self._blocked = ""
        self._close_after = False
        self.setWindowTitle(TITLE)
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        layout.addWidget(hint(INTRO))

        layout.addWidget(section_title("Engine folder"))
        row = QHBoxLayout()
        self.folder_label = QLabel()
        self.folder_label.setWordWrap(True)
        self.folder_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.change_button = QPushButton("Change...")
        self.change_button.setIcon(ui_icons.icon("folder-open"))
        self.change_button.setToolTip("Choose the folder that holds the \"remotion\" or \"hyperframes\" folder. "
                                      "Cutroom remembers it.")
        row.addWidget(self.folder_label, 1)
        row.addWidget(self.change_button)
        layout.addLayout(row)
        self.message = hint()
        _colour(self.message, "state.warning")
        layout.addWidget(self.message)

        layout.addWidget(section_title("Composition"))
        self.list = QListWidget()
        self.list.setMaximumHeight(120)
        layout.addWidget(self.list)
        self.licence = caption(f"Remotion: {REMOTION_NOTE}")
        layout.addWidget(self.licence)

        layout.addWidget(section_title("Words"))
        self.form_holder = QWidget()
        self.form = QFormLayout(self.form_holder)
        self.form.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.form_holder)
        layout.addWidget(caption(OTHER_SETTINGS))
        self.urdu_tip = hint(URDU_TIP)
        _colour(self.urdu_tip, "state.warning")
        layout.addWidget(self.urdu_tip)

        start_form = QFormLayout()
        self.start = QDoubleSpinBox()
        self.start.setDecimals(2)
        self.start.setRange(0.0, 24 * 60 * 60.0)
        self.start.setSuffix(" s")
        self.start.setValue(max(0, int(start_ms)) / 1000)
        self.start.setToolTip("Where the motion graphics start on the timeline. It starts at the playhead.")
        start_form.addRow("Start (the playhead)", self.start)
        layout.addLayout(start_form)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.status = hint()
        layout.addWidget(self.status)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.render_button = QPushButton("Render")
        self.render_button.setIcon(ui_icons.icon("film"))
        self.render_button.setDefault(True)
        self.render_button.setToolTip("Render the motion graphics and put them on the timeline (one undo).")
        self.cancel_button = QPushButton("Cancel")
        buttons.addWidget(self.render_button)
        buttons.addWidget(self.cancel_button)
        layout.addLayout(buttons)

        self.change_button.clicked.connect(self.change_folder)
        self.list.currentRowChanged.connect(self._composition_changed)
        self.render_button.clicked.connect(self.render)
        self.cancel_button.clicked.connect(self._cancel_clicked)
        self.reload()

    # ----- the engines and their compositions
    def reload(self) -> None:
        """Find the engines again (after Change...) and list their compositions."""
        problem = ""
        try:
            self.runner = runner_for(self.editor)
            self.compositions = list(self.runner.compositions())
        except (OSError, ValueError) as error:
            self.compositions, problem = [], f"The engine folder could not be read: {error}"
        folders = [str(path) for path in getattr(self.runner, "folders", []) if Path(path).is_dir()]
        self.folder_label.setText("\n".join(folders) if folders else "No engine folder yet.")
        if not self.compositions:
            problem = problem or NO_ENGINE_WORDS
        elif isinstance(self.runner, engines.EngineRunner) and not self.runner.node:
            problem = engines.NO_NODE
        self._blocked = problem
        self.message.setText(problem)
        self.message.setVisible(bool(problem))
        self.licence.setVisible(any(item.kind == "remotion" for item in self.compositions))
        self.list.blockSignals(True)
        self.list.clear()
        for composition in self.compositions:
            item = QListWidgetItem(self.describe(composition))
            item.setToolTip(f"{engines.TITLES[composition.kind]} project folder: {composition.project}")
            self.list.addItem(item)
        self.list.blockSignals(False)
        first = next((index for index, item in enumerate(self.compositions) if item.text_props()), 0)
        if self.compositions:
            self.list.setCurrentRow(first)
        self._composition_changed(self.list.currentRow())

    @staticmethod
    def describe(composition: engines.Composition) -> str:
        return (f"{engines.TITLES[composition.kind]}: {composition.id} ({composition.project}, "
                f"{composition.seconds:.1f} s)")

    def current(self) -> engines.Composition | None:
        row = self.list.currentRow()
        return self.compositions[row] if 0 <= row < len(self.compositions) else None

    def _composition_changed(self, _row: int = -1) -> None:
        while self.form.rowCount():
            self.form.removeRow(0)
        self.fields = {}
        composition = self.current()
        names = composition.text_props() if composition else []
        for name in names:
            field = QLineEdit(str(composition.props.get(name, "")))
            field.setMaxLength(engines.MAX_TEXT)
            field.textChanged.connect(lambda _text, field=field: self._text_changed(field))
            self._set_direction(field)
            self.fields[name] = field
            self.form.addRow(field_label(name), field)
        if composition is not None and not names:
            self.form.addRow(hint(NO_WORDS))
        self.refresh()

    @staticmethod
    def _set_direction(field: QLineEdit) -> None:
        """Urdu (and Arabic) words run right to left in the field, other words left to right."""
        urdu = fonts.is_urdu(field.text())
        field.setLayoutDirection(Qt.LayoutDirection.RightToLeft if urdu else Qt.LayoutDirection.LeftToRight)

    def _text_changed(self, field: QLineEdit) -> None:
        self._set_direction(field)
        self.refresh()

    def has_urdu(self) -> bool:
        return any(fonts.is_urdu(field.text()) for field in self.fields.values())

    def refresh(self) -> None:
        composition = self.current()
        busy = self.job is not None
        self.urdu_tip.setVisible(bool(composition) and composition.kind == "remotion" and self.has_urdu())
        self.render_button.setEnabled(composition is not None and not busy and not self._blocked)
        for widget in (self.list, self.change_button, self.form_holder, self.start):
            widget.setEnabled(not busy)

    def values(self) -> dict:
        """engine.render_layer's arguments."""
        composition = self.current()
        return {"engine": composition.kind if composition else "", "composition": composition.name if composition
                else "", "props": {name: field.text() for name, field in self.fields.items()},
                "start_ms": int(round(self.start.value() * 1000))}

    def change_folder(self) -> None:
        """Choose the engines folder; saved first in engines.json when it holds an engine project."""
        folders = [str(path) for path in getattr(self.runner, "folders", []) if Path(path).is_dir()]
        chosen = QFileDialog.getExistingDirectory(self, "Choose the motion graphics engine folder",
                                                  folders[0] if folders else str(Path.home()))
        if not chosen:
            return
        folder = Path(chosen)
        if folder.name.lower() in engines.KINDS:  # He chose the "remotion" or "hyperframes" folder itself.
            folder = folder.parent
        if not engines.find_projects([folder]):
            self._say(f"No Remotion or HyperFrames project is in {folder}. Choose the folder that holds the "
                      "\"remotion\" or \"hyperframes\" folder. Nothing was saved.", "state.warning")
            return
        if self.data_dir is None:
            self._say("Cutroom has no data folder here, so the folder was not saved.", "state.warning")
            return
        settings = engines.load_settings(self.data_dir)
        key = os.path.normcase(str(folder))
        others = [item for item in settings["folders"] if os.path.normcase(str(Path(item))) != key]
        engines.save_settings(self.data_dir, [str(folder), *others], settings["node"])
        self.reload()
        self._say(f"Saved. Cutroom looks for engines in {folder} first.", "text.muted")

    def _say(self, words: str, token: str) -> None:
        self.status.setText(words)
        _colour(self.status, token)

    # ----- the render (a worker thread), then the placing (the window's thread)
    def render(self) -> None:
        composition = self.current()
        if composition is None or self.job is not None or self._blocked:
            return
        args = self.values()
        project = self.editor.project
        runner = self.runner
        try:
            found, request = runner.request(args["engine"], args["composition"], args["props"], project.width,
                                            project.height, project.fps, "", getattr(self.editor, "engine_folder",
                                                                                      None))
        except (OSError, ValueError) as error:
            self._say(str(error), "state.danger")
            return
        self._args, self.made = args, None

        def work(cancel, report):
            def progress(fraction, text):
                report(int(round(max(0.0, min(1.0, fraction)) * 100)), str(text))
            try:
                return runner.render(request, found, progress=progress, cancel_event=cancel)
            except engines.Cancelled as error:
                raise InterruptedError(str(error)) from error

        self.job = Job(work, self)
        self.job.progress.connect(self.progress.setValue)
        self.job.note.connect(self._note)
        self.job.succeeded.connect(self._rendered)
        self.job.failed.connect(self._failed)
        self.job.cancelled.connect(self._cancelled)
        self.job.finished.connect(self._job_finished)
        self.progress.setValue(0)
        self.progress.show()
        self._say(f"Rendering with {engines.TITLES[composition.kind]}. This takes about half a minute. Cancel "
                  "stops it.", "text.muted")
        self.refresh()
        self.job.start()

    def _note(self, text: str) -> None:
        if self.job is not None and not self._close_after and text.strip():
            self._say(f"Rendering: {text.strip()[:100]}", "text.muted")

    def _rendered(self, made) -> None:
        self.made = made

    def _failed(self, message: str) -> None:
        self._say(f"The render failed: {message}", "state.danger")

    def _cancelled(self) -> None:
        self._say("The render was cancelled. Nothing was placed.", "text.muted")

    def _job_finished(self) -> None:
        job, self.job = self.job, None
        if job is not None:
            job.wait(5000)
        self.progress.hide()
        if self._close_after:
            super().reject()
            return
        if self.made is not None:
            self._say("Placing it on the timeline...", "text.muted")
            result = self.place(dict(self._args)) if self.place else None
            if result is not None:
                self.placed = result
                self.accept()
                return
            self._say("The render is ready, but it was not placed on the timeline.", "state.danger")
        self.refresh()

    def _cancel_clicked(self) -> None:
        """Cancel: while a render runs it stops the render (the dialog stays open); otherwise it closes."""
        if self.job is not None:
            self.job.cancel()
            self._say("Stopping the render...", "text.muted")
            return
        self.reject()

    def reject(self) -> None:
        """Esc or the window's X: a running render is stopped first; the dialog closes when the engine has ended."""
        if self.job is not None:
            self.job.cancel()
            self._close_after = True
            self._say("Stopping the render...", "text.muted")
            return
        super().reject()


def open_for_window(window) -> dict | None:
    """Show the dialog for ``window``; after a render, engine.render_layer places it through the window's _edit (ONE
    undo). The command's result, or None when nothing was placed."""
    import command_layer
    if getattr(window, "job", None):
        window.statusBar().showMessage("Wait for the current job to finish, then insert motion graphics.")
        return None
    wire = getattr(window, "_wire_engines", None)
    if wire is not None:
        wire()
    editor = window.editor

    def place(args):
        outcome = {}

        def run():
            outcome["result"] = command_layer.run(editor, "engine.render_layer", args, source_name="ui")
        return outcome.get("result") if window._edit(run) else None

    dialog = EnginesDialog(window, editor, start_ms=int(window.playhead_ms()), place=place)
    try:
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        result, made, start_s = dialog.placed, dialog.made, dialog.start.value()
    finally:
        dialog.deleteLater()
    if not accepted or not result:
        window.statusBar().showMessage("No motion graphics were placed.")
        return None
    how = ("The same render was used again." if made and made.get("cached")
           else f"Rendered in {made.get('render_seconds', 0):g} s." if made else "")
    words = (f"Motion graphics placed at {start_s:.2f} s on a new top track: "
             f"{result['composition']} ({engines.TITLES.get(result['engine'], result['engine'])}), "
             f"{result['seconds']:.1f} s long (one undo). {how}")
    notes = " ".join(str(note) for note in result.get("notes") or [])
    window.statusBar().showMessage((words + " " + notes).strip())
    return result


__all__ = ["EnginesDialog", "NO_ENGINE_WORDS", "REMOTION_NOTE", "URDU_TIP", "field_label", "open_for_window",
           "runner_for"]
