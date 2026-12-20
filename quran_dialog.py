"""Editing Tools > Quran Verse Captions... (plan v2 Phase C; decisions X3, X4).

Run on the selected clip: its sound is transcribed in Arabic (or its transcript is used), the recited verses are
found (quran_match), and the list shows each match with its reference, its time, its confidence and "certain" or
"check". The owner ticks what to apply, can correct a match by choosing the sura and verses himself, or confirm an
uncertain one after listening. Apply runs ONE quran.captions command (one undo): certain matches become captions
with the verified text, the others an orange marker to check, and every range is protected.

The Kanzul Iman line needs the owner's own copy of the translation: Get Kanzul Iman (Urdu)... explains the source and
its non-commercial terms and downloads only after he agrees; Import a Copy... takes a file he has. Both check the
file (quran_text.KanzulIman). Nothing is downloaded without his yes.

Only the recited part (the owner's decision R22): a verse recited in part shows its whole Kanzul Iman line; the
owner chooses one of the Kanzul Iman captions in the clip's time, unticks the words that were not recited and
presses Keep Ticked Words (quran.keep_words, one undo; words are only removed). Show the Whole Line takes it back.
When the Kanzul Iman file is here, opening the dialog compares the captions with it (quran_captions.check_lines).

The English Kanz ul Iman (the owner's decision 63, question 115): English caption tracks show a verse's reference
only until the owner records here who gave the permission and when (Record Permission) and imports the English text
(Import English Copy..., checked like the Urdu file). Then Editor.quran_translation_english is the EnglishKanzulIman
store and captions.translate puts its line above the reference. Nothing is downloaded.

The second ear (quran_asr): when the recitation model is installed, Find Verses asks it too
(quran_asr.match_recitation, in the background job; it loads in 15-30 s the first time) and the list shows its
answer for each match - agrees, disagrees, did not hear it, heard it alone. A verse is certain only when Whisper and
the model agree, or the model alone is strong; the rest stay "check" (orange markers). Its word times go to the
captions (the spoken-word highlight follows the reciter). Without the model the dialog works as before and says so
in one line, with Get the Recitation Model... (downloads only after the owner agrees to quran_asr.agreement_text).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime
import json

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QBrush
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFileDialog,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QProgressBar, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
                               QVBoxLayout)

import quran_asr
from quran_captions import check_lines, line_captions, match_arguments
import quran_text
import ui_kit
import ui_theme
from quran_match import Match

COLUMNS = ("Apply", "Time", "Reference", "Confidence", "Status", "Second ear")
STATUS_COLUMN, SECOND_COLUMN = 4, 5
# What the recitation model said about a match (quran_match.Match.second), in the list's words.
SECOND_WORDS = {"agrees": "agrees", "differs": "disagrees", "missing": "did not hear it", "alone": "heard it alone"}
EAR_MISSING = ("The second listener for recitation (the recitation model) is not installed: verses are found by "
               "Whisper alone, so more of them stay \"check\".")
EAR_READY = ("The recitation model is installed: it checks every match Whisper finds (a verse is certain only when "
             "both agree, or the model alone is sure).")
PART_HINT = ("A verse recited in part shows its whole Kanzul Iman line. To show only the recited part, choose its "
             "caption and untick the words that were not recited. Words can only be removed, never typed or moved.")
# The English Kanz ul Iman (decision 63, question 115): used in English caption tracks only after its permission.
ENGLISH_HINT = ("English caption tracks show a verse's reference only, until you record the permission to use the "
                "English Kanz ul Iman (the translation of Aqib Farid Qadri) and import its text. Write who gave the "
                "permission and when.")
ENGLISH_CREDIT = "English: Kanz ul Iman, rendered into English by Aqib Farid Qadri"


class EnglishKanzulIman(quran_text.KanzulIman):
    """The English Kanz ul Iman in <data>/quran/ (the owner's decision 63): en.kanzuliman.txt with its check record
    (checked like the Urdu file: 114 suras, 6,236 verses, "sura|verse|text", SHA-256 kept) and the permission
    record en.kanzuliman.permission.json {"who", "when", "recorded"}. Its line() gives a verse's English line only
    when both are here - that is what Editor.quran_translation_english reads (caption_translate.english_verse).
    It is never downloaded by Cutroom: the owner imports the copy he was allowed to use."""

    FILE_NAME = "en.kanzuliman.txt"
    RECORD_NAME = "en.kanzuliman.json"
    PERMISSION_NAME = "en.kanzuliman.permission.json"
    MAX_WHO = 200

    def __init__(self, data_dir):
        super().__init__(data_dir)
        self.permission_file = self.folder / self.PERMISSION_NAME

    def permission(self) -> dict | None:
        """The recorded permission {"who", "when", "recorded"}, or None."""
        try:
            data = json.loads(self.permission_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or not str(data.get("who") or "").strip() or not data.get("when"):
            return None
        return data

    def record_permission(self, who: str, when: str) -> dict:
        """Keep who gave the permission and on which day (YYYY-MM-DD, not in the future). Returns the record."""
        who = " ".join(str(who or "").split())
        if not who:
            raise ValueError("Write who gave the permission (a name, or the publisher).")
        if len(who) > self.MAX_WHO:
            raise ValueError(f"Keep the name under {self.MAX_WHO} letters.")
        try:
            day = date.fromisoformat(str(when))
        except ValueError:
            raise ValueError("Write the day of the permission as YYYY-MM-DD.") from None
        if day > date.today():
            raise ValueError("The day of the permission cannot be in the future.")
        record = {"who": who, "when": day.isoformat(), "recorded": datetime.now().isoformat(timespec="seconds"),
                  "for": ENGLISH_CREDIT}
        self.folder.mkdir(parents=True, exist_ok=True)
        quran_text._write_atomic(self.permission_file,
                                 json.dumps(record, indent=1, ensure_ascii=False).encode("utf-8"))
        return record

    def ready(self) -> bool:
        return self.permission() is not None and self.available()

    def line(self, sura: int, verse: int) -> str | None:
        """The English line of a verse, or None until the permission and the checked file are both here."""
        if self.permission() is None:
            return None
        return super().line(sura, verse)

    def status(self) -> str:
        permission = self.permission()
        given = (f"permission from {permission['who']} on {permission['when']}" if permission else
                 "no permission recorded")
        text = "the English text is imported" if self.available() else "the English text is not imported"
        use = ("English caption tracks show the English line." if self.ready() else
               "English caption tracks show a verse's reference only.")
        return f"Kanz ul Iman (English): {given}; {text}. {use}"

    def download(self, *, fetch=None, cancel_event=None) -> dict:
        raise ValueError("The English Kanz ul Iman is not downloaded by Cutroom. Import the copy you may use.")


def english_translation(data_dir):
    """What Editor.quran_translation_english takes: the English Kanz ul Iman when its permission is recorded and
    its text imported, else None (English tracks then show a verse's reference only)."""
    store = EnglishKanzulIman(data_dir)
    return store if store.ready() else None


def clock(ms: int) -> str:
    seconds = max(0, int(ms)) / 1000
    return f"{int(seconds // 60)}:{seconds % 60:04.1f}"


class QuranCaptionsDialog(QDialog):
    """The Quran verse captions dialog for one clip. ``apply`` runs a change the way the window does (its _edit:
    the owner's "ui" source, the refresh) and returns True when it was applied."""

    def __init__(self, parent, editor, clip_id: str, data_dir, *, apply=None, models=None, has_whisper=None):
        super().__init__(parent)
        self.setWindowTitle("Quran Verse Captions")
        self.editor, self.clip_id, self.data_dir = editor, clip_id, data_dir
        self.apply_change = apply or (lambda operation: (operation(), True)[1])
        self.kanzul = quran_text.KanzulIman(data_dir)
        self.quran = quran_text.load()
        self.matches: list[Match] = []
        self.manual: set[int] = set()  # rows the owner chose or confirmed himself
        self.job = None
        clip = editor.project.clip(clip_id)
        self.source = editor.project.source(clip.source_id)
        if models is None or has_whisper is None:
            import transcription
            models = transcription.available_models(data_dir) if models is None else models
            has_whisper = transcription.has_whisper_filter() if has_whisper is None else has_whisper
        self.models, self.has_whisper = list(models), has_whisper

        layout = QVBoxLayout(self)
        layout.setSpacing(ui_kit.SPACE[1])
        layout.addWidget(ui_kit.hint(
            f"Finds recited Quran verses in {self.source.name}. Captions always show the verified text with its "
            "reference; a match that is not certain becomes an orange marker for you to check. Every recited range "
            "is protected from cuts. One undo takes it all back."))
        words = QHBoxLayout()
        self.words_combo = QComboBox()
        for path in self.models:
            self.words_combo.addItem(f"Transcribe in Arabic ({path.name})", ("model", str(path)))
        if self.source.transcript or self.source.transcript_words:
            self.words_combo.addItem("The transcript already on this media", ("transcript", ""))
        self.find_button = QPushButton("Find Verses")
        self.find_button.clicked.connect(self.find_verses)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.cancel_job)
        self.cancel_button.hide()
        words.addWidget(QLabel("Words from"))
        words.addWidget(self.words_combo, 1)
        words.addWidget(self.find_button)
        words.addWidget(self.cancel_button)
        layout.addLayout(words)
        self.progress = QProgressBar()
        self.progress.hide()
        layout.addWidget(self.progress)
        self.status = ui_kit.caption("")
        layout.addWidget(self.status)
        ear = QHBoxLayout()
        self.ear_note = ui_kit.caption("")
        self.ear_note.setToolTip(quran_asr.ATTRIBUTION)
        self.ear_button = QPushButton("Get the Recitation Model...")
        self.ear_button.setToolTip(f"A {quran_asr.SIZE_MB} MB download, only after you agree.")
        self.ear_button.clicked.connect(self.get_recitation_model)
        ear.addWidget(self.ear_note, 1)
        ear.addWidget(self.ear_button)
        layout.addLayout(ear)
        self.ear_ready = False
        self._ear_state()

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(STATUS_COLUMN, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().hide()
        self.table.itemSelectionChanged.connect(self._selection_changed)
        layout.addWidget(self.table, 1)

        layout.addWidget(ui_kit.section_title("Correct the selected match"))
        correct = QHBoxLayout()
        self.sura_combo = QComboBox()
        for sura in range(1, quran_text.SURA_COUNT + 1):
            self.sura_combo.addItem(f"{sura}. {quran_text.sura_name(sura)}  {self.quran.arabic_name(sura)}", sura)
        self.sura_combo.currentIndexChanged.connect(self._sura_changed)
        self.first_spin, self.last_spin = QSpinBox(), QSpinBox()
        for spin, tip in ((self.first_spin, "First verse"), (self.last_spin, "Last verse")):
            spin.setToolTip(tip)
        self._sura_changed()
        self.use_button = QPushButton("Use These Verses")
        self.use_button.setToolTip("The selected match becomes these verses, chosen by you (shown as certain).")
        self.use_button.clicked.connect(self.use_chosen_verses)
        self.confirm_button = QPushButton("This Match Is Right")
        self.confirm_button.setToolTip("You listened and the verses are right: show them as captions.")
        self.confirm_button.clicked.connect(self.confirm_selected)
        self.whole_button = QPushButton("Add for the Whole Clip")
        self.whole_button.setToolTip("No match found? Add the chosen verses over the whole clip; their times are "
                                     "shared by length.")
        self.whole_button.clicked.connect(self.add_for_whole_clip)
        for widget in (QLabel("Sura"), self.sura_combo, QLabel("Verses"), self.first_spin, QLabel("to"),
                       self.last_spin):
            correct.addWidget(widget)
        correct.addStretch(1)
        layout.addLayout(correct)
        actions = QHBoxLayout()
        for button in (self.use_button, self.confirm_button, self.whole_button):
            actions.addWidget(button)
        actions.addStretch(1)
        layout.addLayout(actions)

        layout.addWidget(ui_kit.section_title("Urdu translation (Kanzul Iman)"))
        self.kanzul_status = ui_kit.hint(self.kanzul.status())
        layout.addWidget(self.kanzul_status)
        kanzul = QHBoxLayout()
        self.get_button = QPushButton("Get Kanzul Iman (Urdu)...")
        self.get_button.clicked.connect(self.get_kanzul_iman)
        self.import_button = QPushButton("Import a Copy...")
        self.import_button.clicked.connect(self.import_kanzul_iman)
        kanzul.addWidget(self.get_button)
        kanzul.addWidget(self.import_button)
        kanzul.addStretch(1)
        layout.addLayout(kanzul)
        layout.addWidget(ui_kit.caption(f"{quran_text.TEXT_CREDIT}. {quran_text.KANZUL_IMAN_CREDIT}."))

        # The English Kanz ul Iman (decision 63): its permission (who, when) and its text, then English tracks use it.
        layout.addWidget(ui_kit.section_title("English translation (Kanz ul Iman in English)"))
        layout.addWidget(ui_kit.hint(ENGLISH_HINT))
        self.english = EnglishKanzulIman(data_dir)
        self.english_status = ui_kit.caption(self.english.status())
        self.english_status.setAccessibleName("Whether the English Kanz ul Iman may be used")
        layout.addWidget(self.english_status)
        english = QHBoxLayout()
        self.permission_who = QLineEdit()
        self.permission_who.setAccessibleName("Who gave the permission")
        self.permission_who.setPlaceholderText("Who gave the permission (the translator or the publisher)")
        self.permission_who.setMaxLength(EnglishKanzulIman.MAX_WHO)
        self.permission_date = QDateEdit(QDate.currentDate())
        self.permission_date.setCalendarPopup(True)
        self.permission_date.setDisplayFormat("yyyy-MM-dd")
        self.permission_date.setMaximumDate(QDate.currentDate())
        self.permission_date.setAccessibleName("The day of the permission")
        recorded = self.english.permission()
        if recorded:
            self.permission_who.setText(recorded["who"])
            self.permission_date.setDate(QDate.fromString(recorded["when"], "yyyy-MM-dd"))
        self.permission_button = QPushButton("Record Permission")
        self.permission_button.setToolTip("Keeps who gave the permission and when, on this PC.")
        self.permission_button.clicked.connect(self.record_english_permission)
        self.english_import_button = QPushButton("Import English Copy...")
        self.english_import_button.setToolTip("The English Kanz ul Iman as a \"sura|verse|text\" file; it is "
                                              "checked like the Urdu one.")
        self.english_import_button.clicked.connect(self.import_english)
        for widget in (QLabel("Permission from"), self.permission_who, QLabel("on"), self.permission_date,
                       self.permission_button, self.english_import_button):
            english.addWidget(widget, 1 if widget is self.permission_who else 0)
        layout.addLayout(english)
        self._english_changed()

        # "Only the recited part" (the owner's decision R22): untick the words of a Kanzul Iman line not recited.
        layout.addWidget(ui_kit.section_title("Only the recited part"))
        layout.addWidget(ui_kit.hint(PART_HINT))
        part = QHBoxLayout()
        self.line_combo = QComboBox()
        self.line_combo.setAccessibleName("The Kanzul Iman caption to shorten")
        self.line_combo.currentIndexChanged.connect(self._line_changed)
        self.word_list = QListWidget()
        self.word_list.setFlow(QListWidget.Flow.LeftToRight)
        self.word_list.setWrapping(True)
        self.word_list.setLayoutDirection(Qt.LayoutDirection.RightToLeft)  # Urdu reads right to left.
        self.word_list.setMaximumHeight(90)
        self.word_list.setAccessibleName("The words of the verified line; untick a word to leave it out")
        self.keep_button = QPushButton("Keep Ticked Words")
        self.keep_button.setToolTip("The caption shows only the ticked words, in the verified order. One undo.")
        self.keep_button.clicked.connect(self.keep_ticked_words)
        self.whole_line_button = QPushButton("Show the Whole Line")
        self.whole_line_button.clicked.connect(self.show_whole_line)
        part.addWidget(QLabel("Caption"))
        part.addWidget(self.line_combo, 1)
        part.addWidget(self.keep_button)
        part.addWidget(self.whole_line_button)
        layout.addLayout(part)
        layout.addWidget(self.word_list)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Close)
        self.apply_button = buttons.button(QDialogButtonBox.StandardButton.Apply)
        self.apply_button.setText("Apply Ticked")
        self.apply_button.clicked.connect(self.apply_ticked)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(820, 720)
        self.refresh_lines()
        if self.kanzul.available():  # The captions' words against the verified file (decision R22).
            problems = check_lines(editor.project, self.kanzul)
            if problems:
                self.status.setText(" ".join(problems))
        self._refresh_buttons()
        if not self.words_combo.count():
            self.status.setText("Download a speech model first (Sequence > Transcribe Media Offline > Download "
                                "Model), or attach a transcript to this media. You can still add verses by hand.")

    # ----------------------------------------------------------------------------- finding
    def _clip(self):
        return self.editor.project.clip(self.clip_id)

    def find_verses(self) -> None:
        kind, value = self.words_combo.currentData() or ("", "")
        clip = self._clip()
        from background_jobs import Job
        path, in_ms, span, data_dir = self.source.path, clip.in_ms, clip.out_ms - clip.in_ms, self.data_dir
        ear = self.ear_ready
        loading = "the recitation model checks them (it loads in 15-30 s the first time)"

        def second_ear(cues, cancel, progress, low: int):
            """Whisper's cues matched and checked by the recitation model (quran_asr.match_recitation)."""
            progress(low, f"Found Whisper's words; {loading}...")
            return quran_asr.match_recitation(path, cues, data_dir, start_ms=in_ms, end_ms=in_ms + span,
                                              cancel_event=cancel,
                                              progress=lambda value: progress(low + value * (100 - low) // 100))
        if kind == "transcript":
            cues = self.source.transcript_words or self.source.transcript
            cues = [cue for cue in cues if clip.in_ms <= cue[0] < clip.out_ms]
            if not ear:
                self._found(cues)
                return
            self._start(Job(lambda cancel, progress: second_ear(cues, cancel, progress, 0), self),
                        f"Matching the transcript; {loading}...", self.set_matches)
            return
        if kind != "model":
            return
        if not self.has_whisper:
            self.status.setText("This FFmpeg has no whisper filter. Install the FFmpeg 'full' build, then restart.")
            return
        import transcription
        share = 50 if ear else 100

        def work(cancel, progress):
            import quran_match
            words = transcription.transcribe(path, value, language="ar", cancel_event=cancel,
                                             progress=lambda done: progress(done * share // 100),
                                             max_len=1, in_ms=in_ms, duration_ms=span)
            cues = [[start + in_ms, end + in_ms, text] for start, end, text in words]
            if ear:
                return second_ear(cues, cancel, progress, share)
            return quran_match.match(cues)
        text = "Listening to the recitation (whisper, Arabic)" + (f"; then {loading}..." if ear else "...")
        self._start(Job(work, self), text, self.set_matches)

    def _start(self, job, text: str, done) -> None:
        self.job = job
        self.status.setText(text)
        self.progress.setValue(0)
        self.progress.show()
        self.cancel_button.show()
        self._refresh_buttons()
        job.progress.connect(self.progress.setValue)
        job.note.connect(self.status.setText)
        job.succeeded.connect(done)
        job.failed.connect(lambda message: self.status.setText(f"Could not finish: {message}"))
        job.cancelled.connect(lambda: self.status.setText("Cancelled. Nothing was changed."))
        job.finished.connect(self._job_finished)
        job.start()

    def _job_finished(self) -> None:
        self.job = None
        self.progress.hide()
        self.cancel_button.hide()
        self._refresh_buttons()

    def cancel_job(self) -> None:
        if self.job is not None:
            self.job.cancel()

    def _found(self, cues) -> None:
        import quran_match
        self.set_matches(quran_match.match(cues))

    def set_matches(self, matches) -> None:
        self.matches, self.manual = list(matches), set()
        self._fill()
        certain = sum(1 for item in self.matches if item.certain)
        if not self.matches:
            self.status.setText("No recited verse was found. Choose the verses by hand if there is one.")
        else:
            self.status.setText(f"{len(self.matches)} found: {certain} certain, {len(self.matches) - certain} to "
                                "check. Certain ones become captions; the others become markers to check.")
            asked = [item for item in self.matches if item.second]
            if asked:
                agree = sum(1 for item in asked if item.second == "agrees")
                self.status.setText(f"{self.status.text()} The recitation model agreed on {agree} of "
                                    f"{len(self.matches)}.")
            elif self.ear_ready:
                self.status.setText(f"{self.status.text()} The recitation model could not be used this time "
                                    "(Whisper alone).")

    def _fill(self) -> None:
        self.table.setRowCount(len(self.matches))
        clip = self._clip()
        speed = clip.speed or 1.0
        for row, item in enumerate(self.matches):
            tick = QTableWidgetItem()
            tick.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            tick.setCheckState(Qt.CheckState.Checked)
            start = clip.start_ms + round((max(item.start_ms, clip.in_ms) - clip.in_ms) / speed)
            manual = row in self.manual
            status = "certain (chosen by you)" if manual and item.certain else "certain" if item.certain else \
                f"check - {item.reason or 'not certain'}"
            second = "-" if manual else SECOND_WORDS.get(item.second, "-")
            cells = [tick, QTableWidgetItem(clock(start)), QTableWidgetItem(item.reference),
                     QTableWidgetItem("-" if manual else f"{round(item.confidence * 100)} %"),
                     QTableWidgetItem(status), QTableWidgetItem(second)]
            cells[STATUS_COLUMN].setForeground(QBrush(ui_theme.color("state.ok" if item.certain
                                                                      else "state.warning")))
            if second != "-":
                cells[SECOND_COLUMN].setForeground(QBrush(ui_theme.color(
                    "state.ok" if item.second == "agrees" or (item.second == "alone" and item.certain)
                    else "state.warning")))
                cells[SECOND_COLUMN].setToolTip(item.reason)
            for column, cell in enumerate(cells):
                self.table.setItem(row, column, cell)
        self.table.resizeColumnsToContents()
        self._refresh_buttons()

    # ----------------------------------------------------------------------------- correcting
    def _row(self) -> int:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        return rows[0].row() if rows else -1

    def _selection_changed(self) -> None:
        row = self._row()
        if 0 <= row < len(self.matches):
            item = self.matches[row]
            self.sura_combo.setCurrentIndex(item.sura - 1)
            self.first_spin.setValue(max(1, item.first_verse))
            self.last_spin.setValue(max(1, item.last_verse))
        self._refresh_buttons()

    def _sura_changed(self) -> None:
        count = self.quran.verse_count(self.sura_combo.currentData() or 1)
        for spin in (self.first_spin, self.last_spin):
            spin.setRange(1, count)

    def chosen(self) -> tuple[int, int, int]:
        sura = int(self.sura_combo.currentData() or 1)
        first, last = self.first_spin.value(), self.last_spin.value()
        return sura, min(first, last), max(first, last)

    def use_chosen_verses(self) -> None:
        row = self._row()
        if not 0 <= row < len(self.matches):
            return
        sura, first, last = self.chosen()
        old = self.matches[row]
        self.matches[row] = Match(sura, first, last, old.start_ms, old.end_ms, 1.0, True)  # times shared by length
        self.manual.add(row)
        self._fill()
        self.table.selectRow(row)

    def confirm_selected(self) -> None:
        row = self._row()
        if not 0 <= row < len(self.matches):
            return
        self.matches[row] = replace(self.matches[row], certain=True, reason="")
        self.manual.add(row)
        self._fill()
        self.table.selectRow(row)

    def add_for_whole_clip(self) -> None:
        clip = self._clip()
        sura, first, last = self.chosen()
        self.matches.append(Match(sura, first, last, clip.in_ms, clip.out_ms, 1.0, True))
        self.manual.add(len(self.matches) - 1)
        self._fill()

    def ticked(self) -> list[Match]:
        return [item for row, item in enumerate(self.matches)
                if self.table.item(row, 0) is not None
                and self.table.item(row, 0).checkState() == Qt.CheckState.Checked]

    def apply_ticked(self) -> bool:
        chosen = self.ticked()
        if not chosen:
            self.status.setText("Tick at least one match to apply.")
            return False
        self.editor.quran_translation = self.kanzul if self.kanzul.available() else None
        arguments = [match_arguments(item) for item in chosen]
        applied = self.apply_change(lambda: self.editor.add_quran_captions(self.clip_id, arguments))
        if applied:
            shown = sum(1 for item in chosen if item.certain)
            self.status.setText(f"Applied: {shown} as captions, {len(chosen) - shown} as markers to check. "
                                "Edit > Undo takes it back.")
            self.refresh_lines()
        return bool(applied)

    # ----------------------------------------------------------------------------- only the recited part (R22)
    def refresh_lines(self) -> None:
        """The Kanzul Iman captions in the clip's time, in the list (the chosen one stays chosen)."""
        chosen = self.line_combo.currentData()
        clip = self._clip()
        self.line_combo.blockSignals(True)
        self.line_combo.clear()
        for caption in line_captions(self.editor.project, clip.start_ms, clip.end_ms):
            self.line_combo.addItem(f"{clock(caption.start_ms)}  {caption.label}", caption.id)
        index = self.line_combo.findData(chosen)
        self.line_combo.setCurrentIndex(index if index >= 0 else 0 if self.line_combo.count() else -1)
        self.line_combo.blockSignals(False)
        self._line_changed()

    def _line_changed(self) -> None:
        self.word_list.clear()
        caption_id = self.line_combo.currentData()
        record = self.editor.project.clip(caption_id).quran_line if caption_id else {}
        if record:
            kept = set(record["kept"] or range(record["first"], record["last"] + 1))
            for offset, word in enumerate(record["line"].split()):
                number = record["first"] + offset
                item = QListWidgetItem(word)
                item.setData(Qt.ItemDataRole.UserRole, number)
                item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
                item.setCheckState(Qt.CheckState.Checked if number in kept else Qt.CheckState.Unchecked)
                self.word_list.addItem(item)
        self._refresh_buttons()

    def ticked_words(self) -> list[int]:
        return [self.word_list.item(row).data(Qt.ItemDataRole.UserRole) for row in range(self.word_list.count())
                if self.word_list.item(row).checkState() == Qt.CheckState.Checked]

    def keep_ticked_words(self) -> bool:
        caption_id = self.line_combo.currentData()
        words = self.ticked_words()
        if not caption_id:
            return False
        if not words:
            self.status.setText("Tick at least one word to keep.")
            return False
        applied = self.apply_change(lambda: self.editor.keep_quran_words(caption_id, words))
        if applied:
            self.status.setText("The caption shows only the ticked words of the verified line. Edit > Undo takes "
                                "it back.")
            self.refresh_lines()
        return bool(applied)

    def show_whole_line(self) -> bool:
        caption_id = self.line_combo.currentData()
        if not caption_id:
            return False
        applied = self.apply_change(lambda: self.editor.keep_quran_words(caption_id, []))
        if applied:
            self.status.setText("The caption shows the whole Kanzul Iman line again.")
            self.refresh_lines()
        return bool(applied)

    # ----------------------------------------------------------------------------- the recitation model
    def _ear_state(self) -> None:
        self.ear_ready = quran_asr.installed(self.data_dir) is not None
        self.ear_note.setText(EAR_READY if self.ear_ready else EAR_MISSING)
        self.ear_button.setVisible(not self.ear_ready)

    def get_recitation_model(self) -> None:
        """Get the Recitation Model...: quran_asr.download_model, only after the owner agrees to its text."""
        answer = QMessageBox.question(self, "Get the Recitation Model", quran_asr.agreement_text(),
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        from background_jobs import Job
        data_dir = self.data_dir
        sizes = [(name, size) for name, (size, _sha) in quran_asr.FILES.items()]
        before = {name: sum(size for _name, size in sizes[:index]) for index, (name, _size) in enumerate(sizes)}
        total = max(1, sum(size for _name, size in sizes))

        def work(cancel, progress):
            return quran_asr.download_model(
                data_dir, agreed=True, cancel_event=cancel,
                progress=lambda name, done, _size: progress(min(99, (before.get(name, 0) + done) * 100 // total)))
        self._start(Job(work, self), f"Downloading the recitation model ({quran_asr.SIZE_MB} MB)...",
                    self._ear_downloaded)

    def _ear_downloaded(self, _folder) -> None:
        self._ear_state()
        self.status.setText("The recitation model is ready: Find Verses asks it too." if self.ear_ready else
                            "The recitation model did not install. Try again.")

    # ----------------------------------------------------------------------------- Kanzul Iman
    def get_kanzul_iman(self) -> None:
        answer = QMessageBox.question(self, "Get Kanzul Iman (Urdu)", quran_text.KANZUL_IMAN_TERMS,
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        from background_jobs import Job
        kanzul = self.kanzul
        self._start(Job(lambda cancel, _progress: kanzul.download(cancel_event=cancel), self),
                    "Downloading Kanzul Iman from Tanzil.net...", self._kanzul_ready)

    def import_kanzul_iman(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import a Copy of Kanzul Iman", "",
                                              "Kanzul Iman text (*.txt);;All files (*)")
        if not path:
            return
        try:
            record = self.kanzul.import_file(path)
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "Import a Copy of Kanzul Iman", str(error))
            return
        self._kanzul_ready(record)

    # ----------------------------------------------------------------------------- the English Kanz ul Iman (63)
    def record_english_permission(self) -> bool:
        """Record Permission: who and when, kept on this PC; English tracks use the English line once its text is
        imported too."""
        try:
            self.english.record_permission(self.permission_who.text(),
                                           self.permission_date.date().toString("yyyy-MM-dd"))
        except (ValueError, OSError) as error:
            self.status.setText(str(error))
            return False
        self._english_changed()
        self.status.setText("The permission is recorded. " + (
            "English caption tracks now show the English line." if self.english.ready() else
            "Import the English text too (Import English Copy...)."))
        return True

    def import_english(self) -> bool:
        path, _ = QFileDialog.getOpenFileName(self, "Import the English Kanz ul Iman", "",
                                              "Translation text (*.txt);;All files (*)")
        if not path:
            return False
        try:
            self.english.import_file(path)
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "Import the English Kanz ul Iman", str(error))
            return False
        self._english_changed()
        return True

    def _english_changed(self) -> None:
        """The status line, and Editor.quran_translation_english: the English text only when it may be used."""
        self.english_status.setText(self.english.status())
        self.editor.quran_translation_english = self.english if self.english.ready() else None

    def _kanzul_ready(self, _record) -> None:
        self.kanzul_status.setText(self.kanzul.status())
        self.status.setText("Kanzul Iman is ready: applied captions get the Urdu line.")

    def _refresh_buttons(self) -> None:
        busy = self.job is not None
        has_row = 0 <= self._row() < len(self.matches)
        self.find_button.setEnabled(not busy and self.words_combo.count() > 0)
        self.apply_button.setEnabled(not busy and bool(self.matches))
        self.use_button.setEnabled(not busy and has_row)
        self.confirm_button.setEnabled(not busy and has_row)
        for button in (self.get_button, self.import_button, self.whole_button, self.ear_button,
                       self.permission_button, self.english_import_button):
            button.setEnabled(not busy)
        has_line = self.line_combo.count() > 0 and self.line_combo.currentData() is not None
        for button in (self.keep_button, self.whole_line_button):
            button.setEnabled(not busy and has_line)

    def reject(self) -> None:
        if self.job is not None:
            self.job.cancel()
            self.job.wait(5000)
        super().reject()


__all__ = ["EnglishKanzulIman", "QuranCaptionsDialog", "clock", "english_translation"]
