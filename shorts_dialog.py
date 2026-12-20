"""Auto Edit > Find Shorts...: the Shorts inside the long video (shorts_finder.py; the owner's decisions R17, R18, X2,
X7).

The dialog reads the open sequence (shorts_finder.gather), measures the talk on a worker thread (speech maps,
picture changes) and lists the candidates by heat score - no model is asked until the owner presses Rank with AI,
which asks the models of this video's Local / Paid / Mixed mode (the mode question, consent and the budget come from
Auto Edit, as for its plans). Each row: a tick box, the rank, a title, the length, the score, why in plain words and
a play button that moves the timeline's playhead to the passage and plays it. Make Shorts turns the ticked rows into
new vertical sequences (shorts_finder.make_shorts: one undo step each; the main edit stays as it is).

After Make Shorts the window stays open and shows each made Short's posting note (title, caption, hashtags, why it
works; shorts_finder.posting_note) in plain lines with a Copy posting note button. The notes also go into the
Publishing extension's options of each Short's sequence (shorts_finder.save_posting_notes: only empty fields), so
the Publish panel's package for that Short starts with them.

It never changes the project by itself and does not block the window (it is not modal): when the timeline changes
while it is open, Make Shorts asks the owner to find the Shorts again.
"""

from __future__ import annotations

import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QHBoxLayout, QHeaderView, QLabel,
                               QPushButton, QScrollArea, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

import shorts_finder
import ui_kit

COLUMNS = ("Use", "#", "Title", "Length", "Score", "Why", "")
INTRO = ("Cutroom looks for passages that stand on their own as a Short: one topic, whole sentences, a lively "
         "delivery. Faithful meaning comes first: a Short never cuts a protected part (recitation, quotations), a "
         "sentence or a quotation, and never starts with words that point back to a sentence it leaves out. Tick "
         "the ones you want and press Make Shorts: each becomes a new vertical sequence; the main edit stays as it "
         "is.")
NO_TRANSCRIPT = ("This timeline has no transcript yet. Transcribe the talk first (the Transcript panel), then open "
                 "Find Shorts again.")
_RUNNING: set = set()  # Jobs still measuring or ranking, kept alive until their thread ends.


def _seconds(ms: int) -> str:
    return f"{ms / 1000:.0f} s"


class FindShortsDialog(QDialog):
    """The Find Shorts window. ``window``: the main window (its editor, Auto Edit controller, _edit and status
    bar). ``seekRequested(ms)``: a row's play button."""

    seekRequested = Signal(int)
    synchronous = False  # Tests: the work runs at once on the calling thread instead of a background job.

    def __init__(self, window, parent=None):
        if parent is None and isinstance(window, QWidget):
            parent = window
        super().__init__(parent)
        self.window = window
        self.setWindowTitle("Find Shorts")
        self.resize(980, 600)
        self.inputs = shorts_finder.gather(window.editor.project)
        self.revision = window.editor.revision
        self.signals = None
        self.candidates: list = []
        self.report: dict = {}
        self.job = None
        layout = QVBoxLayout(self)
        layout.setSpacing(ui_kit.SPACE[1])
        layout.addWidget(ui_kit.hint(INTRO))
        row = QHBoxLayout()
        row.addWidget(QLabel("Longest Short:"))
        self.longest = QSpinBox()
        self.longest.setRange(shorts_finder.MIN_S + 10, shorts_finder.LONGEST_S)
        self.longest.setValue(shorts_finder.MAX_S)
        self.longest.setSuffix(" s")
        self.longest.setToolTip("Shorts are 20 to 60 seconds long; up to 90 seconds when you need longer ones.")
        self.longest.valueChanged.connect(lambda _value: self.find())
        row.addWidget(self.longest)
        row.addStretch(1)
        layout.addLayout(row)
        self.empty = ui_kit.EmptyState("")
        self.empty.hide()
        layout.addWidget(self.empty)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setWordWrap(True)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        for column in (0, 1, 3, 4, 6):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(2, 240)
        layout.addWidget(self.table, 1)
        # After Make Shorts: each made Short's posting note with its Copy button (in place of the list).
        self.postings: list = []
        self.copy_buttons: list = []
        self.made_words = ""
        self.notes_box = QWidget()
        self.notes_layout = QVBoxLayout(self.notes_box)
        self.notes_layout.setSpacing(ui_kit.SPACE[2])
        self.notes_area = QScrollArea()
        self.notes_area.setWidgetResizable(True)
        self.notes_area.setWidget(self.notes_box)
        self.notes_area.hide()
        layout.addWidget(self.notes_area, 1)
        self.note = ui_kit.caption("")
        layout.addWidget(self.note)
        self.status = ui_kit.hint("")
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        self.rank_button = QPushButton("Rank with AI")
        self.rank_button.setToolTip("Ask the model of this video's AI mode (Local, Paid or Mixed) to rank the best "
                                    "6-10. A paid model asks first and stays within this video's budget.")
        self.rank_button.clicked.connect(self.rank)
        self.stop_button = QPushButton("Stop")
        self.stop_button.clicked.connect(self.stop)
        self.make_button = QPushButton("Make Shorts")
        self.make_button.setDefault(True)
        self.make_button.setToolTip("Each ticked passage becomes a new 9:16 sequence of this project (one undo "
                                    "step each); the main edit stays as it is.")
        self.make_button.clicked.connect(self.make)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        for button in (self.rank_button, self.stop_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        for button in (self.make_button, close):
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.stop_button.hide()
        self._busy(False)
        if not self.inputs.sentences:
            self._show_empty(NO_TRANSCRIPT)
        else:
            self._run(lambda cancel, progress: shorts_finder.measure(self.inputs, cancel, progress), self._measured,
                      "Measuring the talk: pauses, loudness and picture changes...")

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
        job.cancelled.connect(lambda: self.status.setText("Stopped. What was found so far stays."))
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
        made = bool(self.postings) or bool(self.made_words)  # The Shorts are made: the notes stay on show.
        self.rank_button.setEnabled(not busy and bool(self.candidates) and not made)
        self.make_button.setEnabled(not busy and bool(self.candidates) and not made)
        self.longest.setEnabled(not busy and self.signals is not None and not made)

    def stop(self) -> None:
        if self.job is not None:
            self.job.cancel()

    def reject(self) -> None:  # Close, Escape or the window's X: a running job stops.
        self.stop()
        if self.job is not None:
            self.job.wait(3000)
        super().reject()

    # ----------------------------------------------------------------------------- finding and ranking
    def _measured(self, signals) -> None:
        self.signals = signals
        self.find()

    def find(self) -> None:
        """The candidates for the measured talk and the longest length chosen (quick: no measuring, no model)."""
        if self.signals is None:
            return
        found, self.report = shorts_finder.find_candidates(self.inputs, self.signals, max_s=self.longest.value())
        self.candidates = shorts_finder.heat_order(found)
        notes = " ".join(self.report.get("notes", []))
        if not self.candidates:
            left_out = sum(self.report.get("rejected", {}).values())
            self._show_empty("No passage of 20 s or more stands on its own here"
                             + (f" ({left_out} were left out to keep the meaning faithful)" if left_out else "")
                             + ". " + notes)
        else:
            self.empty.hide()
            self.table.show()
            self.note.setText(("Ranked by heat score: no model was asked. Rank with AI asks the model of this "
                               "video's AI mode. " + notes).strip())
        self._fill()
        self.status.setText(f"{len(self.candidates)} Shorts found." if self.candidates else "")
        self._busy(False)

    def rank(self) -> None:
        shortlister, ranker, note = self._providers()
        if ranker is None:
            self.note.setText(f"{note} Ranked by heat score.")
            return
        pool = list(self.candidates)
        islamic = self._islamic()
        self._run(lambda cancel, progress: shorts_finder.rank_candidates(
            pool, ranker=ranker, shortlister=shortlister, cancel_event=cancel, progress=progress, islamic=islamic),
            self._ranked, f"Asking {shorts_finder.model_name(ranker)} to rank the Shorts...")

    def _islamic(self) -> bool:
        """The project's Islamic video setting (nasheeds.is_islamic): its Shorts' notes get no music or trend tags."""
        from nasheeds import is_islamic
        return is_islamic(self.window.editor.project)

    def _providers(self):
        """(shortlister, ranker, note) for this video's mode, through Auto Edit's own question, consent and budget
        (shorts_finder.ranking_providers)."""
        controller = getattr(self.window, "auto_edit", None)
        if controller is None:
            return None, None, "Auto Edit is not ready, so no model was asked."
        chosen = controller.video_mode()
        if chosen is None:
            return None, None, "Choose Local, Paid or Mixed for this video first; no model was asked."
        project = self.window.editor.project
        # Auto Edit's one-time offer: Ollama on the graphics card instead of Cutroom's own model on the processor.
        # Asked about the plan's choice; the ranking follows it unless chosen apart (AISettings.choice).
        from ai_providers import RANK_TASK
        offer, settings = getattr(controller, "offer_ollama", None), controller.settings
        rank = settings.routed_choice(RANK_TASK, chosen[0]) if hasattr(settings, "routed_choice") else None
        offered = offer(choice=rank) if callable(offer) and rank else None

        def guard(provider, choice):
            from ai_budget import Guard, GuardedProvider
            from ai_providers import RANK_TASK
            keeper = Guard(controller.ledger, project.id, ask=controller._ask_budget, name=project.name)
            return GuardedProvider(provider, keeper, choice["provider"], choice["model"], RANK_TASK)
        found = shorts_finder.ranking_providers(controller.settings, chosen[0], consent=controller._consent,
                                                guard=guard)
        if offered and found[1] is not None and getattr(found[1], "id", "") == "local" \
                and not controller.ollama_offer_answer():
            # The offer was closed unanswered: this session ranks with Ollama alone (it is not remembered).
            return None, controller.settings.provider(RANK_TASK, choice=offered), found[2]
        return found

    def _ranked(self, result) -> None:
        self.candidates, words = result
        self.note.setText(words)
        self._fill()
        self.status.setText("")

    # ----------------------------------------------------------------------------- the list
    def _show_empty(self, text: str) -> None:
        self.empty.setText(text.strip())
        self.empty.show()
        self.table.hide()
        self.note.setText("")

    def _fill(self) -> None:
        self.table.setRowCount(0)
        for row, candidate in enumerate(self.candidates):
            self.table.insertRow(row)
            use = QTableWidgetItem()
            use.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            use.setCheckState(Qt.CheckState.Checked if row == 0 else Qt.CheckState.Unchecked)
            use.setToolTip("Tick to make this passage a Short.")
            self.table.setItem(row, 0, use)
            why = f"{candidate.note} {candidate.why}".strip()
            for column, text in ((1, str(candidate.rank) if candidate.rank else "-"), (2, candidate.title),
                                 (3, _seconds(candidate.duration_ms)), (4, str(candidate.heat)), (5, why)):
                item = QTableWidgetItem(text)
                item.setToolTip(candidate.text[:600] if column == 2 else text)
                self.table.setItem(row, column, item)
            play = ui_kit.IconButton("play", "Play this passage on the timeline, from its start.")
            play.clicked.connect(lambda _checked=False, at=candidate.start_ms: self.seekRequested.emit(int(at)))
            self.table.setCellWidget(row, 6, play)
        self.table.resizeRowsToContents()

    def chosen(self) -> list:
        """The ticked candidates, in the list's order."""
        return [candidate for row, candidate in enumerate(self.candidates)
                if self.table.item(row, 0) is not None
                and self.table.item(row, 0).checkState() == Qt.CheckState.Checked]

    # ----------------------------------------------------------------------------- making the Shorts
    def make(self) -> None:
        chosen = self.chosen()
        if not chosen:
            self.status.setText("Tick the Shorts to make first.")
            return
        editor = self.window.editor
        if editor.revision != self.revision or editor.project.sequence_name != self.inputs.sequence_name:
            self.status.setText("The timeline changed since the Shorts were found, so nothing was made. Close "
                                "this window and open Auto Edit > Find Shorts... again.")
            return
        result = {"made": [], "failed": []}
        notes: list[str] = []  # A Short stretched to hold a whole recitation, or made without one (question 48).
        postings: list = []    # Each made Short's posting note.
        islamic = self._islamic()

        def run() -> None:
            result["made"], result["failed"] = shorts_finder.make_shorts(
                editor, chosen, longest_s=self.longest.value(), notes=notes, postings=postings, islamic=islamic)
        if not self.window._edit(run):
            return
        made, failed = result["made"], result["failed"]
        words = ""
        if made:
            words = (f"Made {len(made)} Short{'' if len(made) == 1 else 's'} as new vertical sequences: "
                     f"{', '.join(made)}. The main edit is unchanged and each Short is one undo step. The pictures "
                     "are centred; Editing Tools > Reframe for Vertical / Shorts can follow a face.")
            if notes:
                words = f"{words} {' '.join(notes)}"
        if failed:
            words = (words + " Not made: " + " ".join(failed)).strip()
        self.window.statusBar().showMessage(words)
        if not made:
            self.status.setText(words)
            return
        self.revision = None  # The open sequence is now a Short: finding again starts from the main edit.
        self.made_words = words
        self.status.setText(self._save_postings(editor.project.id, postings))
        self._show_postings(postings)
        # Done (the result is Accepted) but the window stays open to show the posting notes; Close closes it.
        self.setResult(QDialog.DialogCode.Accepted)

    # ----------------------------------------------------------------------------- the posting notes
    def _save_postings(self, project_id: str, postings) -> str:
        """The notes into the Publishing options of each Short's sequence (only empty fields); a sentence."""
        data_dir = getattr(self.window, "data_dir", None)
        if not postings or not data_dir:
            return ""
        try:
            shorts_finder.save_posting_notes(data_dir, project_id, postings)
        except OSError as error:
            return f"The posting notes could not be kept for Publishing ({error}). Copy them from here."
        return ("Each Short's title, caption and hashtags are ready in the Publish panel (Window > Publish) for the "
                "fields you have not filled yet.")

    def _show_postings(self, postings) -> None:
        """Each made Short's posting note in plain lines, with a Copy posting note button, in place of the list."""
        self.postings = list(postings)
        self.copy_buttons = []
        self.table.hide()
        self.empty.hide()
        for note in self.postings:
            self.notes_layout.addWidget(ui_kit.section_title(note.sequence))
            lines = QLabel(note.text())
            lines.setTextFormat(Qt.TextFormat.PlainText)
            lines.setWordWrap(True)
            lines.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.notes_layout.addWidget(lines)
            copy = QPushButton("Copy posting note")
            copy.setToolTip("Copy this Short's title, caption, hashtags and why it works, to paste where you post.")
            copy.clicked.connect(lambda _checked=False, chosen=note: self.copy_note(chosen))
            row = QHBoxLayout()
            row.addWidget(copy)
            row.addStretch(1)
            self.notes_layout.addLayout(row)
            self.copy_buttons.append(copy)
        self.notes_layout.addStretch(1)
        self.notes_area.show()
        self.note.setText(self.made_words)
        self._busy(False)

    def copy_note(self, note) -> None:
        QApplication.clipboard().setText(note.text())
        self.status.setText(f"Copied the posting note of '{note.sequence}'.")


__all__ = ["COLUMNS", "FindShortsDialog", "INTRO", "NO_TRANSCRIPT"]
