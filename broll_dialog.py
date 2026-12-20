"""Find Shots and Propose B-roll (plan v2 Phase C "Semantic media index and B-roll proposals"; semantic_index.py,
broll.py).

    open_find_shots(window)   Auto Edit > Find Shots...: a search box over the Media Bin and the asset library,
                              ranked shots with their scores; Index Pictures looks at every shot once (background)
    open_propose(window)      Auto Edit > Propose B-roll...: the review list for the selected talk clip (anchor word,
                              time, picture, shot, score, how found, source and licence); Place puts the ticked
                              ones on a B-roll track - one undo through the window's one edit path

Neither dialog changes the project by itself; only Place does, through media.add (a library picture) and
broll.apply inside one command group.
"""

from __future__ import annotations

from pathlib import Path
import threading

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton,
                               QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

import command_layer
import semantic_index
import ui_kit

THUMB_HEIGHT = 54
FIND_COLUMNS = ("Picture", "Name", "Time in the media", "Score", "How found", "Licence")
PROPOSE_COLUMNS = ("Use", "Word", "At", "Picture", "Shot", "Score", "How found", "Source and licence")
FIND_INTRO = ("Type what the shot should show (\"mosque at night\", \"hands writing\"). With the picture model, "
              "shots are found by what is seen, in many languages; without it, by names, folders, tags and the words "
              "spoken in them.")
PROPOSE_INTRO = ("B-roll for the key words of the selected talk: only clear matches are offered (fewer rather than "
                 "wrong), never over a protected part (recitation), always without sound. Tick the ones you want "
                 "and press Place: they go on a B-roll track above the talk in one undo step, and each insert is "
                 "recorded with its word, source and licence.")


def _configure(window) -> None:
    semantic_index.configure(data_dir=window.data_dir, cache_dir=Path(window.cache_dir) / "semantic",
                             store=getattr(window, "vision", None))


def _time(ms: int) -> str:
    seconds = max(0, int(ms)) // 1000
    return f"{seconds // 60}:{seconds % 60:02d}"


def _thumbnail(window, hit: dict):
    """A small picture of the shot's key frame, or None (never an error: the list works without pictures)."""
    try:
        if hit.get("still"):
            path = hit["path"]
        else:
            store = getattr(window, "vision", None)
            if store is None:
                return None
            path = store.frames(hit["path"], [int(hit["key_ms"])])[0]
        pixmap = QPixmap(str(path))
        return None if pixmap.isNull() else pixmap.scaledToHeight(THUMB_HEIGHT,
                                                                  Qt.TransformationMode.SmoothTransformation)
    except Exception:  # noqa: BLE001 - a missing file or no FFmpeg: no picture
        return None


def _table(columns) -> QTableWidget:
    table = QTableWidget(0, len(columns))
    table.setHorizontalHeaderLabels(list(columns))
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(THUMB_HEIGHT + 6)
    header = table.horizontalHeader()
    for column in range(len(columns)):
        header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
    header.setSectionResizeMode(len(columns) - 1, QHeaderView.ResizeMode.Stretch)
    return table


def _picture_cell(table, row: int, column: int, pixmap) -> None:
    label = QLabel()
    if pixmap is not None:
        label.setPixmap(pixmap)
    else:
        label.setText("-")
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    table.setCellWidget(row, column, label)


def _licence(hit: dict) -> str:
    if hit.get("origin") == "library":
        text = hit.get("licence") or "licence not recorded"
        return f"Asset library: {text}" + (f" ({hit['credit']})" if hit.get("credit") else "")
    return "Media Bin (your media)"


class FindShotsDialog(QDialog):
    """Auto Edit > Find Shots...: search box, results, Index Pictures."""

    synchronous = False  # Tests: Index Pictures runs at once on the calling thread.

    def __init__(self, window):
        super().__init__(window if isinstance(window, QWidget) else None)
        self.window = window
        self.setWindowTitle("Find Shots")
        self.resize(900, 560)
        self.hits: list = []
        layout = QVBoxLayout(self)
        layout.setSpacing(ui_kit.SPACE[1])
        layout.addWidget(ui_kit.hint(FIND_INTRO))
        row = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText("What should the shot show?")
        self.query.setAccessibleName("What should the shot show")
        self.query.returnPressed.connect(self.search)
        row.addWidget(self.query, 1)
        self.top = QSpinBox()
        self.top.setRange(1, semantic_index.MAX_TOP)
        self.top.setValue(semantic_index.DEFAULT_TOP)
        self.top.setPrefix("Show ")
        self.top.setAccessibleName("How many results")
        row.addWidget(self.top)
        self.search_button = QPushButton("Search")
        self.search_button.setDefault(True)
        self.search_button.clicked.connect(self.search)
        row.addWidget(self.search_button)
        layout.addLayout(row)
        self.table = _table(FIND_COLUMNS)
        layout.addWidget(self.table, 1)
        self.note = ui_kit.hint("")
        layout.addWidget(self.note)
        buttons = QHBoxLayout()
        self.index_button = QPushButton("Index Pictures")
        self.index_button.clicked.connect(self.index_pictures)
        # A quick look only: no file is hashed and nothing is loaded on the window's thread (architecture audit,
        # 17 Nov 2026); the model loads once in the background meanwhile.
        present, why = (True, "") if semantic_index.EMBEDDER is not None else \
            semantic_index.model_present(semantic_index.DATA_DIR)
        if present:
            semantic_index.warm_up()
        if not present:
            self.index_button.setEnabled(False)
            self.index_button.setToolTip(f"{why} Install the picture model for search by what is seen "
                                         "(docs/research/semantic-index.md).")
        else:
            self.index_button.setToolTip("Look at every shot of the Media Bin and the asset library once (in the "
                                         "background), so they can be found by what is seen.")
        buttons.addWidget(self.index_button)
        buttons.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        buttons.addWidget(close)
        layout.addLayout(buttons)

    def search(self) -> None:
        text = self.query.text().strip()
        if not text:
            self.note.setText("Type what the shot should show first.")
            return
        try:
            result = command_layer.run(self.window.editor, "media.search_semantic",
                                       {"text": text, "top": self.top.value()}, source_name="ui")
        except ValueError as error:
            self.note.setText(str(error))
            return
        self.hits = result["hits"]
        self.table.setRowCount(len(self.hits))
        for row, hit in enumerate(self.hits):
            _picture_cell(self.table, row, 0, _thumbnail(self.window, hit))
            values = (hit["name"], f"{_time(hit['start_ms'])} - {_time(hit['end_ms'])}" if not hit["still"]
                      else "picture", f"{hit['score']:.2f}", f"{hit['method']}: {hit['why']}", _licence(hit))
            for column, value in enumerate(values, start=1):
                self.table.setItem(row, column, QTableWidgetItem(value))
        found = f"{len(self.hits)} shot{'s' if len(self.hits) != 1 else ''} found." if self.hits else \
            "Nothing matched clearly."
        self.note.setText(f"{found} {result.get('note', '')}".strip())

    def index_pictures(self) -> None:
        project = self.window.editor.project
        library = semantic_index.library_or_none()

        def work(cancel, progress):
            embedder = semantic_index.current_embedder()  # Loaded (once) on the job's thread, not the window's.
            if embedder is None:
                return 0, 0
            built = semantic_index.build_index(project, embedder=embedder, store=semantic_index.STORE,
                                               cache_dir=semantic_index.CACHE_DIR, library=library, compute=True,
                                               cancel=cancel, progress=progress)
            return len(built), len(built.pending)

        def done(counts) -> None:
            shots, left = counts
            self.note.setText(f"{shots} shots indexed by picture." + (f" {left} files could not be read and are "
                                                                       "searched by words." if left else ""))
        if self.synchronous:
            done(work(threading.Event(), lambda *_values: None))
            return
        self.window._start_job(work, done, "Indexing the pictures for Find Shots", "semantic")


class ProposeBrollDialog(QDialog):
    """Auto Edit > Propose B-roll...: the review list for one talk clip; Place applies the ticked rows."""

    def __init__(self, window, clip_id: str, topics=()):
        super().__init__(window if isinstance(window, QWidget) else None)
        self.window = window
        self.clip_id = clip_id
        self.setWindowTitle("Propose B-roll")
        self.resize(1000, 560)
        layout = QVBoxLayout(self)
        layout.setSpacing(ui_kit.SPACE[1])
        layout.addWidget(ui_kit.hint(PROPOSE_INTRO))
        self.table = _table(PROPOSE_COLUMNS)
        layout.addWidget(self.table, 1)
        self.note = ui_kit.hint("")
        layout.addWidget(self.note)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.place_button = QPushButton("Place")
        self.place_button.setDefault(True)
        self.place_button.setToolTip("Put the ticked pictures on a B-roll track above the talk (one undo).")
        self.place_button.clicked.connect(self.place)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        buttons.addWidget(self.place_button)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        args = {"clip_id": clip_id, **({"topics": list(topics)} if topics else {})}
        try:
            self.result = command_layer.run(window.editor, "broll.propose", args, source_name="ui")
        except ValueError as error:
            self.result = {"proposals": [], "note": str(error), "method": "", "anchors": 0}
        self.proposals = list(self.result["proposals"])
        self._fill()

    def _fill(self) -> None:
        self.table.setRowCount(len(self.proposals))
        for row, item in enumerate(self.proposals):
            use = QTableWidgetItem()
            use.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            use.setCheckState(Qt.CheckState.Unchecked)   # Nothing is placed without the owner's tick.
            self.table.setItem(row, 0, use)
            _picture_cell(self.table, row, 3, _thumbnail(self.window, item))
            values = {1: item["anchor"], 2: _time(item["at_ms"]),
                      4: f"{item['name']} ({item['duration_ms'] / 1000:g} s)", 5: f"{item['score']:.2f}",
                      6: f"{item['method']}: {item['why']}", 7: _licence(item)}
            for column, value in values.items():
                self.table.setItem(row, column, QTableWidgetItem(value))
        if self.proposals:
            text = (f"{len(self.proposals)} proposal{'s' if len(self.proposals) != 1 else ''} for "
                    f"{self.result['anchors']} key words.")
        else:
            text = "No clear match was found, so nothing is offered."
        self.note.setText(f"{text} {self.result.get('note', '')}".strip())
        self.place_button.setEnabled(bool(self.proposals))

    def ticked(self) -> list[dict]:
        return [self.proposals[row] for row in range(self.table.rowCount())
                if self.table.item(row, 0).checkState() == Qt.CheckState.Checked]

    def tick_all(self) -> None:
        for row in range(self.table.rowCount()):
            self.table.item(row, 0).setCheckState(Qt.CheckState.Checked)

    def place(self) -> bool:
        chosen = [dict(item) for item in self.ticked()]
        if not chosen:
            self.note.setText("Tick at least one proposal first.")
            return False
        probed = {}
        for item in chosen:   # A library picture comes into the Media Bin first (the app's probe and checks).
            if not item.get("source_id"):
                try:
                    import media_engine
                    probed[item["path"]] = probed.get(item["path"]) or media_engine.probe_media(item["path"])
                except Exception as error:  # noqa: BLE001 - shown in plain words
                    self.note.setText(f"{item['name']} could not be read: {error}")
                    return False
        created = []

        def operation() -> None:
            editor = self.window.editor
            with command_layer.group(editor, "Place B-roll"):
                added = {}
                for path, source in probed.items():
                    added[path] = command_layer.run(editor, "media.add", {"source": source}, source_name="ui")
                for item in chosen:
                    if not item.get("source_id"):
                        item["source_id"] = added[item["path"]]
                records = [{key: item.get(key) for key in ("anchor", "at_ms", "duration_ms", "source_id", "in_ms",
                                                           "score", "method", "origin", "licence", "credit",
                                                           "asset_id")} for item in chosen]
                created.extend(command_layer.run(editor, "broll.apply", {"clip_id": self.clip_id,
                                                                         "proposals": records}, source_name="ui"))
        if not self.window._edit(operation):
            return False
        self.window.statusBar().showMessage(f"{len(created)} B-roll insert{'s' if len(created) != 1 else ''} placed "
                                            "above the talk, sound off. One undo takes them away.")
        self.accept()
        return True


def open_find_shots(window) -> FindShotsDialog:
    _configure(window)
    previous = getattr(window, "_find_shots_dialog", None)
    if previous is not None:
        previous.reject()
    dialog = FindShotsDialog(window)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    dialog.destroyed.connect(lambda _object=None: setattr(window, "_find_shots_dialog", None))
    window._find_shots_dialog = dialog
    dialog.show()
    return dialog


def open_propose(window):
    """The review list for the selected talk clip (or the longest clip with a transcript when none is selected)."""
    _configure(window)
    project = window.editor.project
    clip_id = getattr(window.timeline, "selected_clip_id", "") or ""
    if not clip_id:
        talks = [clip for clip in project.clips if not clip.is_group
                 and project.source(clip.source_id).media_type == "Video"
                 and (project.source(clip.source_id).transcript_words or project.source(clip.source_id).transcript)]
        clip_id = max(talks, key=lambda clip: clip.duration_ms).id if talks else ""
    if not clip_id:
        window.statusBar().showMessage("Select the talk's clip (with a transcript) on the timeline first.")
        return None
    dialog = ProposeBrollDialog(window, clip_id)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    window._broll_dialog = dialog
    dialog.show()
    return dialog


__all__ = ["FindShotsDialog", "ProposeBrollDialog", "open_find_shots", "open_propose"]

