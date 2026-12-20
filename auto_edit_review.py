"""Review-only Auto Edit dialogs. Source media and the open timeline stay untouched.

The changes overlay (plan v2 B5, section 6.4 row 3; owner's decision X2: a non-blocking "What changed and why"):
after an AI edit applied directly, build_changes compares the project before the plan (the recovery checkpoint's
state) with the project now (project_diff.timeline_changes), gives each change the reason of the plan step that
acted there (auto_plan.spans) and pins the critic's open findings (open_findings, from the run's trace) to their
times. AIChangesPresenter puts that on the timeline (TimelineWidget.set_changes), shows the small "What changed"
list that seeks on click (ChangesWindow), and clears both at the owner's next edit or on Clear.
"""

from copy import deepcopy
from dataclasses import dataclass, field
import time

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QDoubleSpinBox, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QListWidget, QListWidgetItem, QPushButton, QTableWidget, QTableWidgetItem,
    QTabWidget, QTextEdit, QVBoxLayout, QWidget,
)

from edit_plan import AutoEditPlan, MAX_REVIEW_RANGES, RangeDecision, validate_protected_ranges


class SourceRangeTable(QTableWidget):
    changed = Signal()

    def __init__(self, duration_ms, *, decisions=False, parent=None):
        super().__init__(parent)
        self.duration_ms = duration_ms
        self.has_decisions = decisions
        self._filling = False
        self.setColumnCount(4 if decisions else 2)
        self.setHorizontalHeaderLabels(
            ["Keep", "Source In (s)", "Source Out (s)", "Reason"] if decisions
            else ["Protected In (s)", "Protected Out (s)"]
        )
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setMinimumHeight(110)
        self.setAccessibleName("Proposed source ranges" if decisions else "Protected source ranges")
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.horizontalHeader().setSectionResizeMode(self.columnCount() - 1, QHeaderView.ResizeMode.Stretch)
        self.itemChanged.connect(self._notify)

    def _notify(self, *_):
        if not self._filling:
            self.changed.emit()

    def add_range(self, start_ms=0, end_ms=None, *, accepted=True, reason="Added by reviewer."):
        if self.rowCount() >= MAX_REVIEW_RANGES:
            return
        if end_ms is None:
            end_ms = min(self.duration_ms, start_ms + 1000)
        self._filling = True
        row = self.rowCount()
        self.insertRow(row)
        first = 1 if self.has_decisions else 0
        if self.has_decisions:
            keep = QTableWidgetItem()
            keep.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable)
            keep.setCheckState(Qt.CheckState.Checked if accepted else Qt.CheckState.Unchecked)
            self.setItem(row, 0, keep)
            message = QTableWidgetItem(reason)
            message.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            message.setData(Qt.ItemDataRole.UserRole, (start_ms, end_ms))
            self.setItem(row, 3, message)
        for column, value, label in ((first, start_ms, "Source In"), (first + 1, end_ms, "Source Out")):
            spin = QDoubleSpinBox()
            spin.setDecimals(3)
            spin.setRange(0, self.duration_ms / 1000)
            spin.setSingleStep(0.1)
            spin.setKeyboardTracking(False)
            spin.setAccessibleName(f"{label} seconds, range {row + 1}")
            spin.setValue(value / 1000)
            spin.valueChanged.connect(self._notify)
            self.setCellWidget(row, column, spin)
        self._filling = False
        self.setCurrentCell(row, first)
        self._notify()

    def ranges(self):
        first = 1 if self.has_decisions else 0
        return [[round(self.cellWidget(row, column).value() * 1000)
                 for column in (first, first + 1)] for row in range(self.rowCount())]

    def decisions(self):
        result = []
        for row, (start, end) in enumerate(self.ranges()):
            message = self.item(row, 3)
            reason = message.text()
            original = message.data(Qt.ItemDataRole.UserRole)
            if (start, end) != tuple(original):
                reason = f"Reviewer adjusted original range [{original[0]}, {original[1]}) ms. {reason}"
            result.append(RangeDecision(start, end,
                          self.item(row, 0).checkState() == Qt.CheckState.Checked, reason))
        return result

    def set_ranges(self, ranges):
        self.setRowCount(0)
        for start, end in ranges:
            self.add_range(start, end)
        self._notify()

    def set_decisions(self, decisions):
        self.setRowCount(0)
        for item in decisions:
            self.add_range(item.start_ms, item.end_ms, accepted=item.accepted, reason=item.reason)
        self._notify()

    def remove_selected(self):
        if self.currentRow() >= 0:
            self.removeRow(self.currentRow())
            self._notify()


def _feedback_label():
    label = QLabel()
    label.setWordWrap(True)
    label.setAccessibleName("Range validation")
    return label


PENDING_CHECK = ("Not yet checked by you on Windows: this editor is switched on (owner's decision of 12 November "
                 "2026), and its hands-on checks in the acceptance checklist are still pending.")


def merge_ranges(ranges) -> list[list[int]]:
    """Overlapping or touching [start, end) ranges joined into one, in time order."""
    merged: list[list[int]] = []
    for start, end in sorted([int(a), int(b)] for a, b in ranges):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def detected_recitation(source) -> list[list[int]]:
    """The Arabic recitation and quotations the transcript shows (rules_engine.quotations), without the ranges
    already marked by hand."""
    from rules_engine import quotations
    probe = deepcopy(source)
    probe.protected_ranges = []
    return merge_ranges(quotations(probe))


class ProtectedRangesDialog(QDialog):
    """Source-level protection editor (recitation, quotations); the caller commits once after acceptance.

    The owner marks, corrects, extends or removes protected parts by hand; "Add Detected Recitation" adds what the
    transcript shows as Arabic recitation, joined with the ranges already there. Nothing that removes several ranges
    (Auto Edit, Find Pauses, Clean Up Speech, Cut by Transcript) cuts a protected part."""

    def __init__(self, source, parent=None):
        super().__init__(parent)
        self.source = deepcopy(source)
        self.setWindowTitle("Protected Source Ranges")
        self.resize(620, 380)
        layout = QVBoxLayout(self)
        note = QLabel(
            f"{source.name}: protected parts (Quran recitation, quotations) are never cut by Auto Edit or by any "
            "tool that removes several ranges. Mark, correct, extend or remove them here. "
            "Times are seconds (three decimal places); the Out time is not included. Manual edits stay possible."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.pending_note = QLabel(PENDING_CHECK)
        self.pending_note.setWordWrap(True)
        self.pending_note.setProperty("role", "hint")
        layout.addWidget(self.pending_note)
        self.ranges_table = SourceRangeTable(source.duration_ms)
        self.ranges_table.set_ranges(source.protected_ranges)
        layout.addWidget(self.ranges_table)
        row = QHBoxLayout()
        self.add_button, self.remove_button = QPushButton("Add Protected Range"), QPushButton("Remove Selected")
        self.detect_button = QPushButton("Add Detected Recitation")
        self.detect_button.setToolTip("Adds the Arabic recitation and quotations the transcript shows; overlapping "
                                      "ranges are joined. Check each range by playing it.")
        self.add_button.clicked.connect(lambda: self.ranges_table.add_range())
        self.remove_button.clicked.connect(self.ranges_table.remove_selected)
        self.detect_button.clicked.connect(self.add_detected)
        row.addWidget(self.add_button)
        row.addWidget(self.detect_button)
        row.addWidget(self.remove_button)
        layout.addLayout(row)
        self.feedback = _feedback_label()
        layout.addWidget(self.feedback)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.ranges_table.changed.connect(self._validate)
        self._validate()

    def ranges(self):
        return self.ranges_table.ranges()

    def add_detected(self) -> int:
        """Adds the recitation the transcript shows; returns how many new ranges the table gained (0: none)."""
        if not getattr(self.source, "transcript_words", None):
            self.feedback.setText("This media has no word-level transcript yet. Transcribe it first (Sequence > "
                                  "Transcribe Media Offline), then press Add Detected Recitation again.")
            return 0
        detected = detected_recitation(self.source)
        if not detected:
            self.feedback.setText("No Arabic recitation was found in the transcript. Mark the parts by hand with "
                                  "Add Protected Range.")
            return 0
        before = merge_ranges(self.ranges())
        after = merge_ranges(before + detected)
        if after == before:
            self.feedback.setText("The detected recitation is already protected.")
            return 0
        self.ranges_table.set_ranges(after)
        self.feedback.setText(f"Added the detected recitation: {len(after)} protected range(s) now. Play each one "
                              "to check its edges.")
        return max(len(after) - len(before), 1)  # A range extended or two joined still counts as a change.

    def _validate(self):
        try:
            validate_protected_ranges(self.ranges(), self.source.duration_ms)
        except ValueError as error:
            self.feedback.setText(str(error))
            self.ok_button.setEnabled(False)
            return False
        self.feedback.setText(f"{len(self.ranges())} protected range(s). No source file will be changed.")
        self.ok_button.setEnabled(True)
        return True

    def accept(self):
        if self._validate():
            super().accept()


class DraftReviewDialog(QDialog):
    """Editable source-time proposal with explicit keep/reject and protection."""

    def __init__(self, draft, report, parent=None):
        super().__init__(parent)
        if len(draft.sources) != 1:
            raise ValueError("A Short review requires exactly one source.")
        self.source = deepcopy(draft.sources[0])
        self.setWindowTitle("Short Draft — Review First")
        self.resize(800, 680)
        layout = QVBoxLayout(self)
        note = QLabel(
            f"{self.source.name} — source {self.source.duration_ms / 1000:.3f} s, "
            f"{self.source.fps:.6g} fps; draft {draft.fps} fps CFR. "
            "Suggestions use audio activity, not speech understanding. Review the content before keeping it. "
            "Times below refer to the source, not the shortened draft; Out is excluded."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        tabs = QTabWidget()
        edit_page = QWidget()
        edit_layout = QVBoxLayout(edit_page)
        self.decisions_table = SourceRangeTable(self.source.duration_ms, decisions=True)
        initial = (deepcopy(draft.auto_edit_plan.decisions) if draft.auto_edit_plan else
                   [RangeDecision(clip.in_ms, clip.out_ms) for clip in draft.clips])
        self.decisions_table.set_decisions(initial)
        edit_layout.addWidget(self.decisions_table, 2)
        row = QHBoxLayout()
        self.add_button = QPushButton("Add Source Range")
        self.full_source_button = QPushButton("Keep Full Source")
        self.add_button.clicked.connect(lambda: self.decisions_table.add_range())
        self.full_source_button.clicked.connect(self.keep_full_source)
        row.addWidget(self.add_button)
        row.addWidget(self.full_source_button)
        edit_layout.addLayout(row)
        group = QGroupBox("Protected source time — must be fully retained")
        protected_layout = QVBoxLayout(group)
        self.protected_table = SourceRangeTable(self.source.duration_ms)
        self.protected_table.set_ranges(self.source.protected_ranges)
        protected_layout.addWidget(self.protected_table)
        protected_row = QHBoxLayout()
        self.protect_button = QPushButton("Add Protected Range")
        self.unprotect_button = QPushButton("Remove Selected Protection")
        self.protect_button.clicked.connect(lambda: self.protected_table.add_range())
        self.unprotect_button.clicked.connect(self.protected_table.remove_selected)
        protected_row.addWidget(self.protect_button)
        protected_row.addWidget(self.unprotect_button)
        protected_layout.addLayout(protected_row)
        edit_layout.addWidget(group, 1)
        tabs.addTab(edit_page, "Review Ranges")
        analysis = QTextEdit()
        analysis.setReadOnly(True)
        analysis.setPlainText(report)
        tabs.addTab(analysis, "Analysis Report")
        layout.addWidget(tabs, 1)
        self.feedback = _feedback_label()
        layout.addWidget(self.feedback)
        warning = QLabel("Saving creates a separate project with accepted/rejected decisions and protection. "
                         "The open project and original media are unchanged. Later manual edits are not locked by this approval.")
        warning.setWordWrap(True)
        layout.addWidget(warning)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.save_button = buttons.addButton("Save Draft As...", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.decisions_table.changed.connect(self._validate)
        self.protected_table.changed.connect(self._validate)
        self._validate()

    def review(self):
        plan = AutoEditPlan(self.source.id, self.source.duration_ms,
                            self.decisions_table.decisions(), self.protected_table.ranges())
        plan.validate()
        return plan

    def _validate(self):
        try:
            review = self.review()
        except ValueError as error:
            self.feedback.setText(str(error))
            self.save_button.setEnabled(False)
            return False
        duration = sum(end - start for start, end in review.accepted_ranges())
        self.feedback.setText(f"{len(review.accepted_ranges())} accepted range(s), {duration / 1000:.3f} s. "
                              "Protection is covered. Content and A/V sync still need playback review.")
        self.save_button.setEnabled(True)
        return True

    def keep_full_source(self):
        decisions = self.decisions_table.decisions()
        if len(decisions) >= MAX_REVIEW_RANGES:
            self.feedback.setText("Too many ranges; reject or edit an existing range instead.")
            return
        for decision in decisions:
            decision.accepted = False
        decisions.append(RangeDecision(0, self.source.duration_ms, True, "Reviewer chose to keep the full source."))
        self.decisions_table.set_decisions(decisions)

    def accept(self):
        if self._validate():
            super().accept()


# ----------------------------------------------------------------------------- the changes overlay (B5, row 3)
@dataclass
class ChangeSet:
    """What one AI edit did: the sequence it changed, the goal's title, project_diff.timeline_changes records and
    the critic's open findings pinned to a time ({"start_ms", "end_ms", "text", "rule_id"})."""
    sequence: str
    title: str
    changes: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    made: str = field(default_factory=lambda: time.strftime("%H:%M"))

    def lines(self) -> list[tuple[int | None, str]]:
        """(the time to seek to, the sentence) per change, then per note, for the list."""
        marks = {"added": "+", "removed": "-", "changed": "~"}
        result = []
        for change in self.changes:
            reason = f" - {change['reason']}" if change.get("reason") else ""
            result.append((change.get("start_ms"), f"{marks.get(change.get('change'), '')} {change['text']}{reason}"))
        from project_diff import clock_text
        for note in self.notes:
            result.append((note.get("start_ms"), f"! Check at {clock_text(note.get('start_ms', 0))}: {note['text']}"))
        return result


def open_findings(trace) -> list[dict]:
    """The critic's findings still open at the end of a run, pinned to their time, from the run's trace: the last
    "observe" step's findings ([rule id, key, at ms] in its inputs; their sentences in its observations, in the same
    order) whose rule still counts in the trace's final findings. [] without a trace or without findings."""
    steps = [step for step in getattr(trace, "steps", None) or []
             if getattr(step, "kind", "") == "observe" and isinstance(getattr(step, "inputs", None), dict)
             and step.inputs.get("findings")]
    if not steps:
        return []
    last = steps[-1]
    texts = list(getattr(last, "observations", None) or [])
    still_open = getattr(trace, "findings", None) or {}
    result = []
    for index, item in enumerate(last.inputs["findings"]):
        try:
            rule_id, key, at_ms = str(item[0]), str(item[1]), int(item[2])
        except (TypeError, ValueError, IndexError):
            continue
        if still_open and rule_id not in still_open:
            continue
        text = texts[index] if index < len(texts) else key
        result.append({"rule_id": rule_id, "key": key, "start_ms": max(0, at_ms), "end_ms": max(0, at_ms) + 1,
                       "text": str(text)})
    return result


def build_changes(before, after, plan, applied, trace, sequence: str) -> ChangeSet:
    """The ChangeSet of an AI edit: ``before`` the project as it was (the checkpoint's state), ``after`` the project
    now, ``plan`` and ``applied`` (the step indexes applied) for the reasons, ``trace`` for the critic's notes."""
    import auto_plan
    from project_diff import timeline_changes
    try:
        reasons = [(start, end, text) for start, end, _sure, text in auto_plan.spans(plan, applied, after)]
    except (AttributeError, KeyError, TypeError, ValueError):
        reasons = []
    title = auto_plan.GOALS.get(getattr(plan, "goal", ""), (getattr(plan, "goal", ""),))[0]
    return ChangeSet(sequence, title, timeline_changes(before, after, reasons=reasons), open_findings(trace))


class ChangesWindow(QDialog):
    """The small "What changed" list beside the work (never modal): one line per change and per note; a click
    seeks the timeline there (seekRequested); Clear takes the overlay away (clearRequested)."""

    seekRequested = Signal(int)
    clearRequested = Signal()
    closed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Auto Edit - What Changed on the Timeline")
        self.setModal(False)
        self.resize(520, 360)
        layout = QVBoxLayout(self)
        self.heading = QLabel()
        self.heading.setWordWrap(True)
        layout.addWidget(self.heading)
        self.note = QLabel("Click a line to go there. The overlay clears at your next edit, or with Clear.")
        self.note.setWordWrap(True)
        self.note.setProperty("role", "hint")
        layout.addWidget(self.note)
        self.list = QListWidget()
        self.list.setAccessibleName("What the AI edit changed")
        self.list.itemClicked.connect(self._clicked)
        layout.addWidget(self.list, 1)
        buttons = QDialogButtonBox()
        self.clear_button = buttons.addButton("Clear", QDialogButtonBox.ButtonRole.ActionRole)
        self.clear_button.clicked.connect(self.clearRequested.emit)
        close = buttons.addButton(QDialogButtonBox.StandardButton.Close)
        close.clicked.connect(self.reject)
        layout.addWidget(buttons)
        self.show_changes(None)

    def show_changes(self, change_set: ChangeSet | None) -> None:
        self.list.clear()
        if change_set is None:
            self.heading.setText("No AI edit to show yet. After Auto Edit changes the timeline, what it added, "
                                 "removed or changed is listed here and shown on the timeline.")
            self.clear_button.setEnabled(False)
            return
        count = len(change_set.changes)
        self.heading.setText(f"{change_set.title} on '{change_set.sequence}' at {change_set.made}: {count} change(s), "
                             f"{len(change_set.notes)} note(s) from the checks.")
        for at_ms, text in change_set.lines():
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, at_ms)
            item.setToolTip(text)
            self.list.addItem(item)
        self.clear_button.setEnabled(True)

    def _clicked(self, item) -> None:
        at_ms = item.data(Qt.ItemDataRole.UserRole)
        if at_ms is not None:
            self.seekRequested.emit(int(at_ms))

    def reject(self) -> None:
        super().reject()
        self.closed.emit()


class AIChangesPresenter(QObject):
    """Keeps the latest AI edit's ChangeSet, draws it on the window's timeline and in the ChangesWindow, and clears
    it at the owner's next edit (any command that changed the project and did not come from Auto Edit) or on
    Clear. toggle(on) shows or hides both (the menu action "Show AI Changes on Timeline")."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.current: ChangeSet | None = None
        self.dialog: ChangesWindow | None = None
        import command_layer
        command_layer.add_listener(self._command_done)

    def shutdown(self) -> None:
        import command_layer
        command_layer.remove_listener(self._command_done)

    # -- the record
    def record(self, before, after, plan, applied, trace, sequence: str) -> ChangeSet:
        """After an AI edit applied: build the ChangeSet and show it."""
        self.current = build_changes(before, after, plan, applied, trace, sequence)
        self._push()
        return self.current

    def clear(self) -> None:
        self.current = None
        self._push()

    def _push(self) -> None:
        timeline = getattr(self.window, "timeline", None)
        if timeline is not None:
            if self.current is None:
                timeline.set_changes("", [], [])
            else:
                timeline.set_changes(self.current.sequence, self.current.changes, self.current.notes)
        if self.dialog is not None:
            try:
                self.dialog.show_changes(self.current)
            except RuntimeError:  # The dialog's C++ object is gone.
                self.dialog = None

    def _command_done(self, record, _before, _after) -> None:
        try:
            if self.current is None or not getattr(record, "changed", False) or record.source == "auto_edit":
                return
            self.clear()
        except RuntimeError:
            pass

    # -- showing
    def shown(self) -> bool:
        timeline = getattr(self.window, "timeline", None)
        return bool(timeline is not None and timeline.view.get("ai_changes"))

    def toggle(self, on: bool) -> None:
        """Show or hide the overlay and the list window together."""
        timeline = getattr(self.window, "timeline", None)
        if timeline is not None:
            timeline.set_view_option("ai_changes", on)
        action = getattr(self.window, "ai_changes_action", None)
        if action is not None and action.isChecked() != bool(on):
            action.blockSignals(True)
            action.setChecked(bool(on))
            action.blockSignals(False)
        if on:
            self.window_dialog().show()
            self.window_dialog().raise_()
        elif self.dialog is not None:
            try:
                self.dialog.hide()
            except RuntimeError:
                self.dialog = None

    def window_dialog(self) -> ChangesWindow:
        if self.dialog is not None:
            try:
                self.dialog.isVisible()
                return self.dialog
            except RuntimeError:
                self.dialog = None
        self.dialog = ChangesWindow(self.window)
        self.dialog.seekRequested.connect(self._seek)
        self.dialog.clearRequested.connect(self.clear)
        self.dialog.closed.connect(lambda: self.toggle(False))
        self.dialog.show_changes(self.current)
        return self.dialog

    def _seek(self, at_ms: int) -> None:
        timeline = getattr(self.window, "timeline", None)
        if timeline is not None:
            timeline.seekRequested.emit(int(at_ms))
