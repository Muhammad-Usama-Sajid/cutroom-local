"""Auto Edit > Assemble from Script...: the best take of each script line on the timeline (script_assembly.py; plan
version 2, Phase C "Script and multi-take assembly").

The script on the left, pasted or opened from a text file (one intended line per line or per paragraph; Urdu,
English, Hindi). Find Takes measures the recordings with a transcript on a worker thread (the peak level per 50 ms,
the speech map) and searches them for every line; nothing is changed. On the right one row per line: its ranked
takes in a choice box (the recording, the time, the match), why the chosen one ranks where it does, and a play
button that moves the timeline's playhead to the take once it is on the timeline. Assemble places the chosen take
of every line as ONE undo step ("Assemble from script") through the window's one edit path; after changing a choice,
Assemble again replaces the clips it placed before, in one step again. A recording with sound but no transcript
is named, with a Transcribe button (Sequence > Transcribe Media Offline for those files). The dialog is not modal.
"""

from __future__ import annotations

from pathlib import Path
import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout,
                               QHeaderView, QLabel, QPlainTextEdit, QPushButton, QSpinBox, QSplitter, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

import script_assembly
import ui_kit

COLUMNS = ("#", "Line", "Take", "Why", "")
INTRO = ("Paste the script, or open it from a text file: one line per intended line, or one paragraph per line. "
         "Find Takes looks through every recording in the Media Bin that has a transcript and ranks the takes of "
         "each line: how well the words match, no filler or restart, a steady level, no clipping, a prompt start. "
         "A line nobody said is reported, never invented. Assemble places the chosen take of every line on the "
         "timeline, one after another, as one undo step; change a take and press Assemble again to replace them.")
NO_RECORDINGS = ("No recording in the Media Bin has a transcript yet. Import the recordings, transcribe them "
                 "(Sequence > Transcribe Media Offline), then press Find Takes again.")
NOT_PLACED = "This take is not on the timeline yet: press Assemble, then play it."
DEFAULT_GAP_MS = 200
SCRIPT_FILTER = "Text files (*.txt *.md);;All files (*)"
_RUNNING: set = set()  # Jobs still measuring, kept alive until their thread ends.


def _clock(ms: int) -> str:
    seconds = max(0, int(ms // 1000))
    return f"{seconds // 60}:{seconds % 60:02d}"


def take_words(take) -> str:
    """The choice box's words for a take: the recording, its time and the match."""
    return f"{take.source_name} {_clock(take.in_ms)}-{_clock(take.out_ms)} ({round(take.match * 100)} %)"


class AssembleFromScriptDialog(QDialog):
    """The Assemble from Script window. ``window``: the main window (its editor, _edit, transcribe_dialog and
    status bar); ``selected_source_ids``: the Media Bin selection, for the "only the selected" switch.
    ``seekRequested(ms)``: a row's play button."""

    seekRequested = Signal(int)
    synchronous = False  # Tests: the work runs at once on the calling thread instead of a background job.

    def __init__(self, window, selected_source_ids=(), parent=None):
        if parent is None and isinstance(window, QWidget):
            parent = window
        super().__init__(parent)
        self.window = window
        self.selected_source_ids = [str(item) for item in selected_source_ids]
        self.setWindowTitle("Assemble from Script")
        self.resize(1100, 640)
        self.lines: list = []
        self.recordings: list = []
        self.missing: list = []
        self.placed_ids: list = []
        self.placed_start = None
        self.job = None
        layout = QVBoxLayout(self)
        layout.setSpacing(ui_kit.SPACE[1])
        layout.addWidget(ui_kit.hint(INTRO))
        splitter = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(splitter, 1)
        # ----- the script
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(ui_kit.SPACE[1])
        left_layout.addWidget(ui_kit.section_title("Script"))
        self.script = QPlainTextEdit()
        self.script.setPlaceholderText("Paste the script here, one line per intended line...")
        self.script.setAccessibleName("The script")
        left_layout.addWidget(self.script, 1)
        self.only_selected = QCheckBox(f"Only the {len(self.selected_source_ids)} selected in the Media Bin")
        self.only_selected.setVisible(bool(self.selected_source_ids))
        self.only_selected.setToolTip("Search only the recordings selected in the Media Bin, not every recording "
                                      "with a transcript.")
        left_layout.addWidget(self.only_selected)
        script_buttons = QHBoxLayout()
        self.open_button = QPushButton("Open Script...")
        self.open_button.setToolTip("Open a text file holding the script.")
        self.open_button.clicked.connect(self.open_script)
        self.find_button = QPushButton("Find Takes")
        self.find_button.setProperty("primary", "true")
        self.find_button.setToolTip("Look through the recordings for every line of the script and rank the takes.")
        self.find_button.clicked.connect(self.find)
        self.stop_button = QPushButton("Stop")
        self.stop_button.clicked.connect(self.stop)
        self.stop_button.hide()
        for button in (self.open_button, self.find_button, self.stop_button):
            script_buttons.addWidget(button)
        script_buttons.addStretch(1)
        left_layout.addLayout(script_buttons)
        splitter.addWidget(left)
        # ----- the takes
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(ui_kit.SPACE[1])
        right_layout.addWidget(ui_kit.section_title("Takes"))
        missing_row = QHBoxLayout()
        self.missing_note = ui_kit.caption("")
        self.transcribe_button = QPushButton("Transcribe...")
        self.transcribe_button.setToolTip("Write down what is said in these recordings, on this PC (Sequence > "
                                          "Transcribe Media Offline). Then press Find Takes again.")
        self.transcribe_button.clicked.connect(self.transcribe)
        missing_row.addWidget(self.missing_note, 1)
        missing_row.addWidget(self.transcribe_button)
        right_layout.addLayout(missing_row)
        self.missing_note.hide()
        self.transcribe_button.hide()
        self.empty = ui_kit.EmptyState("")
        self.empty.hide()
        right_layout.addWidget(self.empty)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setWordWrap(True)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        for column in (0, 4):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(1, 220)
        self.table.setColumnWidth(2, 220)
        right_layout.addWidget(self.table, 1)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        # ----- the bottom
        self.status = ui_kit.hint("")
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        buttons.addWidget(QLabel("Gap between lines:"))
        self.gap = QSpinBox()
        self.gap.setRange(0, script_assembly.MAX_GAP_MS)
        self.gap.setSingleStep(50)
        self.gap.setValue(DEFAULT_GAP_MS)
        self.gap.setSuffix(" ms")
        self.gap.setToolTip("The silence left between one line's take and the next on the timeline.")
        buttons.addWidget(self.gap)
        buttons.addStretch(1)
        self.assemble_button = QPushButton("Assemble")
        self.assemble_button.setDefault(True)
        self.assemble_button.setToolTip("Place the chosen take of every line on the timeline, one after another, "
                                        "as one undo step. Pressed again, it replaces the clips it placed before.")
        self.assemble_button.clicked.connect(self.assemble)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        buttons.addWidget(self.assemble_button)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        self._busy(False)

    # ----------------------------------------------------------------------------- the script
    def open_script(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(self, "Open Script", "", SCRIPT_FILTER)
        if path:
            self.load_script(path)

    def load_script(self, path) -> None:
        """Put a text file's words into the script box (UTF-8; unreadable bytes are replaced)."""
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError as error:
            self.status.setText(f"The script could not be read: {error}")
            return
        self.script.setPlainText(text)
        self.status.setText(f"Opened {Path(path).name}: {len(script_assembly.parse_script(text))} lines.")

    def script_lines(self) -> list[str]:
        return script_assembly.parse_script(self.script.toPlainText())

    # ----------------------------------------------------------------------------- jobs
    def _run(self, work, done, words: str) -> None:
        self.status.setText(words)
        self._busy(True)
        if self.synchronous:
            try:
                result = work(threading.Event(), lambda *values: None)
            except Exception as error:  # noqa: BLE001 - shown like a job's failure
                self._failed(str(error) or type(error).__name__)
            else:
                done(result)
            self._busy(False)
            return
        from background_jobs import Job
        job = Job(work)  # No parent: a closed (deleted) dialog never takes a running thread with it.
        _RUNNING.add(job)
        job.succeeded.connect(done)
        job.failed.connect(self._failed)
        job.cancelled.connect(lambda: self.status.setText("Stopped."))
        job.note.connect(self.status.setText)
        job.finished.connect(self._job_done)
        job.finished.connect(lambda: (_RUNNING.discard(job), job.deleteLater()))
        self.job = job
        job.start()

    def _job_done(self) -> None:
        self.job = None
        self._busy(False)

    def _failed(self, message: str) -> None:
        self.status.setText(f"It did not work: {message}")

    def _busy(self, busy: bool) -> None:
        self.stop_button.setVisible(busy)
        self.find_button.setEnabled(not busy)
        self.open_button.setEnabled(not busy)
        self.assemble_button.setEnabled(not busy and any(line.take is not None for line in self.lines))

    def stop(self) -> None:
        if self.job is not None:
            self.job.cancel()

    def reject(self) -> None:  # Close, Escape or the window's X: a running job stops.
        self.stop()
        if self.job is not None:
            self.job.wait(3000)
        super().reject()

    # ----------------------------------------------------------------------------- finding the takes
    def find(self) -> None:
        """Measure the recordings and look for every line (a background job; nothing is changed)."""
        lines = self.script_lines()
        if not lines:
            self.status.setText("Paste or open the script first.")
            return
        chosen = self.selected_source_ids if self.only_selected.isChecked() and self.selected_source_ids else None
        self.recordings, self.missing = script_assembly.recordings_of(self.window.editor.project, chosen)
        self._show_missing()
        if not self.recordings:
            self._show_empty(NO_RECORDINGS)
            self.lines = []
            self._busy(False)
            return
        recordings = self.recordings

        def work(cancel, progress):
            script_assembly.measure(recordings, cancel, progress)
            return script_assembly.plan(lines, recordings, cancel_event=cancel, progress=progress)
        self._run(work, self._planned, "Measuring the recordings and looking for every line...")

    def _show_missing(self) -> None:
        if not self.missing:
            self.missing_note.hide()
            self.transcribe_button.hide()
            return
        names = ", ".join(name for _id, name in self.missing[:4]) + ("…" if len(self.missing) > 4 else "")
        count = len(self.missing)
        self.missing_note.setText(f"{count} recording{'' if count == 1 else 's'} with sound but no transcript yet "
                                  f"(not searched): {names}.")
        self.missing_note.show()
        self.transcribe_button.show()

    def transcribe(self) -> None:
        """Sequence > Transcribe Media Offline for the recordings without a transcript (the window's own dialog)."""
        if self.missing:
            self.window.transcribe_dialog([source_id for source_id, _name in self.missing])

    def _planned(self, lines) -> None:
        self.lines = list(lines)
        self.empty.hide()
        self.table.show()
        self._fill()
        found = sum(1 for line in self.lines if line.takes)
        none = len(self.lines) - found
        words = (f"{found} of {len(self.lines)} lines found in {len(self.recordings)} recording"
                 f"{'' if len(self.recordings) == 1 else 's'}.")
        if none:
            words += f" {none} line{'' if none == 1 else 's'} nobody said (see the Why column)."
        self.status.setText(words)
        self._busy(False)

    # ----------------------------------------------------------------------------- the list
    def _show_empty(self, text: str) -> None:
        self.empty.setText(text.strip())
        self.empty.show()
        self.table.hide()
        self.table.setRowCount(0)

    def _fill(self) -> None:
        self.table.setRowCount(0)
        for row, line in enumerate(self.lines):
            self.table.insertRow(row)
            number = QTableWidgetItem(str(line.number))
            self.table.setItem(row, 0, number)
            text = QTableWidgetItem(line.text)
            text.setToolTip(line.text)
            self.table.setItem(row, 1, text)
            if line.takes:
                box = QComboBox()
                box.setAccessibleName(f"Take of line {line.number}")
                for index, take in enumerate(line.takes):
                    box.addItem(f"{index + 1}. {take_words(take)}")
                    box.setItemData(index, take.why, Qt.ItemDataRole.ToolTipRole)
                box.setCurrentIndex(max(0, min(line.chosen, len(line.takes) - 1)))
                box.currentIndexChanged.connect(lambda index, at=row: self._choose(at, index))
                self.table.setCellWidget(row, 2, box)
            else:
                none = QTableWidgetItem("No take")
                none.setToolTip(line.note)
                self.table.setItem(row, 2, none)
            self.table.setItem(row, 3, QTableWidgetItem(self._why(line)))
            play = ui_kit.IconButton("play", "Play this take on the timeline (once it is placed there).")
            play.setEnabled(bool(line.takes))
            play.clicked.connect(lambda _checked=False, at=row: self.play(at))
            self.table.setCellWidget(row, 4, play)
        self.table.resizeRowsToContents()

    @staticmethod
    def _why(line) -> str:
        take = line.take
        if take is None:
            return line.note
        return f"{take.why} ({take.text[:120]}{'…' if len(take.text) > 120 else ''})"

    def _choose(self, row: int, index: int) -> None:
        if 0 <= row < len(self.lines) and index >= 0:
            self.lines[row].chosen = index
            item = self.table.item(row, 3)
            if item is not None:
                item.setText(self._why(self.lines[row]))
                self.table.resizeRowToContents(row)

    def chosen_takes(self) -> list:
        """The chosen take of every line that has one, in the script's order."""
        return [line.take for line in self.lines if line.take is not None]

    def play(self, row: int) -> None:
        """A row's play button: the playhead goes to the take if a clip on the timeline shows it."""
        if not 0 <= row < len(self.lines) or self.lines[row].take is None:
            return
        position = script_assembly.timeline_position(self.window.editor.project, self.lines[row].take,
                                                     self.placed_ids)
        if position is None:
            self.status.setText(NOT_PLACED)
            return
        self.seekRequested.emit(int(position))

    # ----------------------------------------------------------------------------- assembling
    def assemble(self) -> None:
        if not any(line.take is not None for line in self.lines):
            self.status.setText("No line has a take yet. Press Find Takes first.")
            return
        editor = self.window.editor
        lines, gap_ms, start, replace = self.lines, self.gap.value(), self.placed_start, list(self.placed_ids)
        result: dict = {}

        def run() -> None:
            result.update(script_assembly.assemble(editor, lines, gap_ms=gap_ms, start_ms=start, replace=replace))
        if not self.window._edit(run):
            return
        self.placed_ids, self.placed_start = list(result["clip_ids"]), result["start_ms"]
        placed, skipped = result["placed"], result["skipped"]
        words = (f"Placed {placed} line{'' if placed == 1 else 's'} on the timeline from {_clock(result['start_ms'])}"
                 f" as one undo step ({script_assembly.LABEL}).")
        if skipped:
            words += (f" {len(skipped)} line{'' if len(skipped) == 1 else 's'} had no take and "
                      f"{'was' if len(skipped) == 1 else 'were'} left out: "
                      f"{', '.join(str(number) for number in skipped)}.")
        if replace:
            words += " The clips placed before were replaced."
        words += " Change a take and press Assemble again to replace them."
        self.window.statusBar().showMessage(words)
        self.status.setText(words)


__all__ = ["COLUMNS", "AssembleFromScriptDialog", "DEFAULT_GAP_MS", "INTRO", "NOT_PLACED", "NO_RECORDINGS",
           "take_words"]
