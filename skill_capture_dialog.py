"""Save My Last Edit as a Skill... (Phase E wave 2 batch N; skill_capture.py): the review dialog.

The draft skill made from the open project's recent edit opens editable - its name, description, goals, the steps
(the Instructions of SKILL.md), the commands to prefer and to avoid - with the owner's recitation and Islamic rules
shown, which are always added and cannot be removed here. Nothing is written until the owner presses Save: the
skill is then installed in the library, switched on, as a new skill or as the next version of the one with the
same name (skill_capture.save_draft). open_for_window() is what the Learn panel's button (and a menu action) runs.
"""

from __future__ import annotations

from typing import Callable

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QVBoxLayout, QWidget)

import ui_kit
from flow_layout import FlowLayout

# The ranges the owner can choose (minutes; 0 = since the project was opened or last saved).
RANGES = (("Since I opened or saved this project", 0), ("The last 20 minutes", 20), ("The last hour", 60))


class SkillCaptureDialog(QDialog):
    """The draft of ``build(minutes)`` (a skill_capture.Draft; ValueError when the range holds no edit), editable,
    saved into ``store`` (skills.SkillStore) only on Save. ``saved`` is the installed skills.Skill after a Save."""

    def __init__(self, store, build: Callable[[int], object], parent=None, *, minutes: int = 0):
        super().__init__(parent)
        import auto_plan
        self.setWindowTitle("Save My Last Edit as a Skill")
        self.store, self.build = store, build
        self.draft = None
        self.saved = None
        layout = QVBoxLayout(self)
        layout.addWidget(ui_kit.hint("Cutroom wrote your edit as steps Auto Edit can follow on later videos. Check "
                                     "and change the words, then press Save. Nothing is saved before that."))
        form = QFormLayout()
        self.range_combo = QComboBox()
        for text, value in RANGES:
            self.range_combo.addItem(text, value)
        values = [value for _text, value in RANGES]
        self.range_combo.setCurrentIndex(values.index(minutes) if minutes in values else 0)
        form.addRow("Which edit", self.range_combo)
        self.name_edit = QLineEdit()
        self.name_edit.setMaxLength(80)
        form.addRow("Name", self.name_edit)
        self.description_edit = QPlainTextEdit()
        self.description_edit.setFixedHeight(56)
        form.addRow("Description", self.description_edit)
        goals = QWidget()
        goal_row = FlowLayout(goals)
        self.goal_boxes = {}
        for goal, (title, _task, _tags) in auto_plan.GOALS.items():
            box = QCheckBox(title)
            self.goal_boxes[goal] = box
            goal_row.addWidget(box)
        form.addRow("Use it for", goals)
        self.instructions_edit = QPlainTextEdit()
        self.instructions_edit.setMinimumHeight(140)
        form.addRow("Steps", self.instructions_edit)
        self.prefer_edit = QLineEdit()
        self.prefer_edit.setToolTip("Command ids, separated by commas: Auto Edit prefers these.")
        form.addRow("Prefer", self.prefer_edit)
        self.avoid_edit = QLineEdit()
        self.avoid_edit.setToolTip("Command ids, separated by commas: Auto Edit proposes these unticked.")
        form.addRow("Avoid", self.avoid_edit)
        layout.addLayout(form)
        from skill_capture import HARD_RULES
        self.rules_label = ui_kit.caption("Always added (your rules win over every step):\n"
                                          + "\n".join(f"- {rule}" for rule in HARD_RULES))
        layout.addWidget(self.rules_label)
        self.notes_label = ui_kit.caption("")
        layout.addWidget(self.notes_label)
        self.message = ui_kit.hint("")
        layout.addWidget(self.message)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.save_button = self.buttons.button(QDialogButtonBox.StandardButton.Save)
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.resize(720, 640)
        self.range_combo.currentIndexChanged.connect(lambda _index: self.load(self.range_combo.currentData()))
        self.load(self.range_combo.currentData())

    def load(self, minutes) -> None:
        """Make the draft of the chosen range and show it (the fields the owner changed are written over)."""
        try:
            self.draft = self.build(int(minutes or 0))
        except ValueError as error:
            self.draft = None
            self.message.setText(str(error))
            self.save_button.setEnabled(False)
            return
        draft = self.draft
        self.message.setText("")
        self.save_button.setEnabled(True)
        self.name_edit.setText(draft.name)
        self.description_edit.setPlainText(draft.description)
        for goal, box in self.goal_boxes.items():
            box.setChecked(goal in draft.goals)
        self.instructions_edit.setPlainText(draft.instructions())
        self.prefer_edit.setText(", ".join(draft.prefer))
        self.avoid_edit.setText(", ".join(draft.avoid))
        self.notes_label.setText("\n".join(draft.notes))

    def edited_draft(self):
        """The draft with the owner's changes from the fields."""
        from dataclasses import replace
        from skill_capture import _command_list
        goals = [goal for goal, box in self.goal_boxes.items() if box.isChecked()]
        return replace(self.draft, name=self.name_edit.text().strip(),
                       description=" ".join(self.description_edit.toPlainText().split()),
                       goals=goals, prefer=_command_list(self.prefer_edit.text()),
                       avoid=_command_list(self.avoid_edit.text()))

    def save(self) -> None:
        """The owner's Save: install the skill (on); a problem is shown and nothing is written."""
        import skills
        from skill_capture import save_draft
        if self.draft is None:
            return
        draft = self.edited_draft()
        if not draft.goals:
            self.message.setText("Tick at least one goal under \"Use it for\".")
            return
        try:
            self.saved = save_draft(self.store, draft, instructions=self.instructions_edit.toPlainText())
        except (skills.SkillError, OSError) as error:
            problems = getattr(error, "problems", [str(error)])
            self.message.setText("Not saved: " + " ".join(problems))
            return
        self.accept()


def open_for_window(window, parent=None):
    """Run the dialog for the window's open project (its editor, skill library and command journal). Returns the
    saved skills.Skill, or None (cancelled, or no skill library here)."""
    import time
    from skill_capture import journal_entries, skill_from_edit
    store = window.skill_store() if callable(getattr(window, "skill_store", None)) else getattr(window, "skill_store",
                                                                                                 None)
    editor = getattr(window, "editor", None)
    if store is None or editor is None:
        return None
    journal = getattr(window, "command_journal", None)
    if journal is not None:
        journal.flush(2.0)  # The last commands on disk before they are read.

    def build(minutes: int):
        entries, _start = journal_entries(store.data_dir, editor.project.id)
        since = time.time() - minutes * 60 if minutes else 0.0
        return skill_from_edit(entries, editor.project, since=since)

    dialog = SkillCaptureDialog(store, build, parent or window)
    if not dialog.exec() or dialog.saved is None:
        return None
    refresh = getattr(window, "_refresh_library_panels", None)
    if callable(refresh):
        refresh()
    status = getattr(window, "statusBar", None)
    if callable(status):
        status().showMessage(f"Saved the skill \"{dialog.saved.name}\" (version {dialog.saved.version}); it is on.")
    return dialog.saved


__all__ = ["RANGES", "SkillCaptureDialog", "open_for_window"]
