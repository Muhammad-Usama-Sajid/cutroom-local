"""The owner's blind pick between two edits of the same video (task EVAL; review VALIDATE-R change #1: the owner is
the honest final judge - no model judges a single edit well).

brain_eval.py plans every golden task with several planners and renders 4 frames of each result. make_pairs()
turns a run into pairs - two planners' results for one task - with the sides in an order that depends only on the
pair's id. The dialog shows the two results' frames side by side as "Left" and "Right" and NEVER says which
planner made which; the owner picks Left, Right or About the Same, with a few words why. The picks are kept in
<data>/brain_ab_picks.json (the planner each side was is stored with the pick, for brain_eval's tally). Only when
every pair is picked does the dialog show how often each planner won.

    python brain_ab_pick.py [PAIRS FOLDER] [--data FOLDER]
    (the data folder: CUTROOM_DATA_DIR, else Cutroom's own data folder)

show_brain_ab_pick(window, folder) opens it for the main window (its data folder).
"""

from __future__ import annotations

import argparse
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import time

PICKS_FILE = "brain_ab_picks.json"
FORMAT = "cutroom-brain-picks"
PAIR_FORMAT = "cutroom-brain-pair"
CHOICES = ("left", "right", "same")
SIDES = ("left", "right")
FRAME_WIDTH = 260


# ----------------------------------------------------------------------------- pairs
def blind_sides(pair_id: str, first: str, second: str) -> tuple[str, str]:
    """(left planner, right planner): fixed by the pair's id, not the same way round for every pair."""
    return (first, second) if hashlib.sha1(pair_id.encode("utf-8")).digest()[0] % 2 == 0 else (second, first)


def _facts(record: dict) -> str:
    """What the viewer may know of a side (nothing that names its planner)."""
    if record.get("error") or "hard" not in record:
        return "This edit could not be made."
    return f"Length {record.get('length_s', 0):.1f} s"


def make_pairs(run: dict, compare, out=None) -> Path:
    """Pair folders from a brain_eval run: for each task and each (planner, planner) in ``compare`` whose two
    results both have frames, <out>/<task>--<a>-vs-<b>/ with pair.json and left-N.jpg / right-N.jpg. ``out``
    defaults to <the run's review folder>/pairs. Returns the folder."""
    review = Path(run.get("review_dir") or ".")
    folder = Path(out) if out else review / "pairs"
    folder.mkdir(parents=True, exist_ok=True)
    records = {(item["task"], item["planner"]): item for item in run.get("records", [])}
    for task in run.get("tasks", []):
        for first, second in compare:
            one, two = records.get((task, first)), records.get((task, second))
            if not one or not two or not one.get("frames") or not two.get("frames"):
                continue
            pair_id = f"{task}--{first}-vs-{second}"
            left, right = blind_sides(pair_id, first, second)
            target = folder / pair_id
            shutil.rmtree(target, ignore_errors=True)
            target.mkdir(parents=True)
            sides = {}
            for side, planner in (("left", left), ("right", right)):
                record = records[(task, planner)]
                frames = []
                for number, name in enumerate(record.get("frames", []), 1):
                    picture = Path(record.get("frames_dir", "")) / name if name else None
                    if picture is not None and picture.is_file():
                        copy = f"{side}-{number}{picture.suffix}"
                        shutil.copyfile(picture, target / copy)
                        frames.append(copy)
                    else:
                        frames.append("")
                sides[side] = {"planner": planner, "frames": frames, "facts": _facts(record)}
            about = next((item.get("about", "") for item in run.get("task_info", []) if item.get("id") == task), "")
            pair = {"format": PAIR_FORMAT, "id": pair_id, "run": run.get("id", ""), "task": task,
                    "question": "Which edit of this video is better?", "about": about,
                    "words": next((item.get("words", "") for item in run.get("task_info", [])
                                   if item.get("id") == task), ""), "sides": sides}
            (target / "pair.json").write_text(json.dumps(pair, indent=1, ensure_ascii=False) + "\n",
                                              encoding="utf-8", newline="\n")
    return folder


def load_pairs(folder) -> list[dict]:
    """The pairs in a folder (each <pair>/pair.json), sorted by id; each gets "folder". Broken ones are left out."""
    folder = Path(folder)
    pairs = []
    for path in sorted(folder.glob("*/pair.json")) if folder.is_dir() else []:
        try:
            pair = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(pair, dict) and pair.get("format") == PAIR_FORMAT and pair.get("id") \
                and isinstance(pair.get("sides"), dict) and set(pair["sides"]) >= set(SIDES):
            pair["folder"] = str(path.parent)
            pairs.append(pair)
    return sorted(pairs, key=lambda pair: pair["id"])


# ----------------------------------------------------------------------------- the picks
class PickStore:
    """<data>/brain_ab_picks.json: per pair id {"choice": "left" / "right" / "same", "winner", "loser" (planner
    names; "same" for both when about the same), "reason", "run", "task", "date"}, and the last folder opened."""

    def __init__(self, data_dir):
        self.path = Path(data_dir) / PICKS_FILE

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("format") == FORMAT and isinstance(data.get("picks"), dict):
                return data
        except (OSError, ValueError):
            pass
        return {"format": FORMAT, "version": 1, "folder": "", "picks": {}}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(temporary, self.path)

    def picks(self) -> dict:
        return dict(self._read()["picks"])

    def pick_for(self, pair: dict) -> dict | None:
        """The owner's pick on this pair; None when there is none or it was made on another run's pair."""
        entry = self._read()["picks"].get(pair["id"])
        return entry if isinstance(entry, dict) and entry.get("run", "") == pair.get("run", "") else None

    def pick(self, pair: dict, choice: str, reason: str = "") -> dict:
        if choice not in CHOICES:
            raise ValueError(f"A pick is one of {', '.join(CHOICES)}, not '{choice}'.")
        sides = pair["sides"]
        if choice == "same":
            winner = loser = "same"
        else:
            other = "right" if choice == "left" else "left"
            winner, loser = sides[choice]["planner"], sides[other]["planner"]
        entry = {"choice": choice, "winner": winner, "loser": loser,
                 "planners": sorted(sides[side]["planner"] for side in SIDES),
                 "reason": " ".join(str(reason or "").split())[:500], "run": pair.get("run", ""),
                 "task": pair.get("task", ""), "date": time.strftime("%Y-%m-%d %H:%M:%S")}
        data = self._read()
        data["picks"][pair["id"]] = entry
        self._write(data)
        return entry

    def clear(self, pair_id: str) -> None:
        data = self._read()
        if data["picks"].pop(pair_id, None) is not None:
            self._write(data)

    def folder(self) -> str:
        return str(self._read().get("folder") or "")

    def set_folder(self, folder) -> None:
        data = self._read()
        data["folder"] = str(folder)
        self._write(data)

    def tally(self, pairs: list[dict]) -> dict:
        """How these pairs were judged: {"pairs", "picked", "same", "wins": {planner: n}, "done"}."""
        entries = [entry for entry in (self.pick_for(pair) for pair in pairs) if entry is not None]
        wins: dict = {}
        for entry in entries:
            if entry["winner"] != "same":
                wins[entry["winner"]] = wins.get(entry["winner"], 0) + 1
        return {"pairs": len(pairs), "picked": len(entries), "same": sum(1 for item in entries
                                                                          if item["winner"] == "same"),
                "wins": dict(sorted(wins.items())), "done": bool(pairs) and len(entries) == len(pairs)}


def tally_text(tally: dict) -> str:
    """The summary line; which planner won is told only when every pair is picked (so later picks stay blind)."""
    if not tally["pairs"]:
        return "No pairs in this folder. Run brain_eval.py run, then brain_eval.py pairs, or open another folder."
    words = f"{tally['picked']} of {tally['pairs']} pairs picked."
    if not tally["done"]:
        return words + " Which planner made which edit is shown only when every pair is picked."
    wins = ", ".join(f"{planner} {count}" for planner, count in tally["wins"].items()) or "none"
    return f"{words} Wins: {wins}; about the same: {tally['same']}."


# ----------------------------------------------------------------------------- the dialog
@lru_cache(maxsize=1)
def _dialog_classes():
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPixmap
    from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QGridLayout, QHBoxLayout, QLabel,
                                   QLineEdit, QListWidget, QListWidgetItem, QPushButton, QSplitter, QVBoxLayout,
                                   QWidget)
    import ui_kit

    class SideView(QWidget):
        """One side: its 4 frames (2 x 2) and what may be known of it."""

        def __init__(self, side: str, parent=None):
            super().__init__(parent)
            self.side = side
            layout = QVBoxLayout(self)
            layout.setContentsMargins(0, 0, 0, 0)
            self.title = ui_kit.section_title(side.title())
            layout.addWidget(self.title)
            grid = QGridLayout()
            self.frames = []
            for number in range(4):
                label = QLabel("No frame")
                label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                label.setMinimumSize(FRAME_WIDTH // 2, FRAME_WIDTH // 3)
                label.setAccessibleName(f"{side.title()} frame {number + 1}")
                grid.addWidget(label, number // 2, number % 2)
                self.frames.append(label)
            layout.addLayout(grid, 1)
            self.facts = ui_kit.caption("")
            self.facts.setAccessibleName(f"About the {side} edit")
            layout.addWidget(self.facts)

        def show_side(self, pair: dict | None) -> None:
            data = pair["sides"][self.side] if pair else {"frames": [], "facts": ""}
            folder = Path(pair["folder"]) if pair else Path(".")
            names = list(data.get("frames", [])) + [""] * 4
            for label, name in zip(self.frames, names[:4]):
                picture = QPixmap(str(folder / name)) if name else QPixmap()
                if picture.isNull():
                    label.setPixmap(QPixmap())
                    label.setText("No frame")
                else:
                    label.setText("")
                    label.setPixmap(picture.scaled(FRAME_WIDTH, FRAME_WIDTH, Qt.AspectRatioMode.KeepAspectRatio,
                                                   Qt.TransformationMode.SmoothTransformation))
            self.facts.setText(data.get("facts", ""))

    class BrainPickDialog(QDialog):
        """Two edits of the same video side by side; the owner's blind pick and his reason."""

        def __init__(self, data_dir, folder=None, parent=None):
            super().__init__(parent)
            self.store = PickStore(data_dir)
            remembered = self.store.folder()
            self.folder = Path(folder or remembered or ".")
            self.pairs: list[dict] = []
            self.setWindowTitle("Pick the Better Edit")
            self.resize(1180, 760)
            layout = QVBoxLayout(self)
            top = QHBoxLayout()
            self.folder_label = ui_kit.hint("")
            top.addWidget(self.folder_label, 1)
            self.open_button = QPushButton("Open Pairs Folder...")
            self.open_button.clicked.connect(self._open_folder)
            top.addWidget(self.open_button)
            layout.addLayout(top)
            layout.addWidget(ui_kit.hint("Two edits of the same video. Cutroom does not say how each was made. "
                                         "Pick the one you would publish, and say why in a few words."))
            self.summary = ui_kit.hint("")
            self.summary.setAccessibleName("How many pairs are picked")
            layout.addWidget(self.summary)
            splitter = QSplitter(Qt.Orientation.Horizontal)
            self.list = QListWidget()
            self.list.setAccessibleName("Pairs")
            self.list.setMinimumWidth(220)
            self.list.currentRowChanged.connect(self._show_pair)
            splitter.addWidget(self.list)
            right = QWidget()
            column = QVBoxLayout(right)
            column.setContentsMargins(6, 0, 0, 0)
            self.question = QLabel()
            self.question.setWordWrap(True)
            column.addWidget(self.question)
            sides = QHBoxLayout()
            self.views = {side: SideView(side) for side in SIDES}
            for side in SIDES:
                sides.addWidget(self.views[side], 1)
            column.addLayout(sides, 1)
            self.reason = QLineEdit()
            self.reason.setPlaceholderText("Why? A few words (optional)")
            self.reason.setAccessibleName("Why you picked it")
            column.addWidget(self.reason)
            buttons = QHBoxLayout()
            self.pick_buttons = {}
            for choice, text in (("left", "Left Is Better"), ("same", "About the Same"), ("right", "Right Is Better")):
                button = QPushButton(text)
                button.clicked.connect(lambda _checked=False, value=choice: self.choose(value))
                self.pick_buttons[choice] = button
                buttons.addWidget(button)
            self.clear_button = QPushButton("Clear Pick")
            self.clear_button.clicked.connect(self._clear)
            buttons.addWidget(self.clear_button)
            column.addLayout(buttons)
            self.result = ui_kit.hint("")
            self.result.setAccessibleName("Your pick")
            column.addWidget(self.result)
            splitter.addWidget(right)
            splitter.setStretchFactor(1, 1)
            layout.addWidget(splitter, 1)
            close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
            close.rejected.connect(self.reject)
            layout.addWidget(close)
            self.load(self.folder)

        def load(self, folder) -> None:
            self.folder = Path(folder)
            self.pairs = load_pairs(self.folder)
            self.folder_label.setText(f"Pairs: {self.folder}")
            self.list.blockSignals(True)
            self.list.clear()
            for number, pair in enumerate(self.pairs, 1):
                item = QListWidgetItem(self._label(number, pair))
                item.setData(Qt.ItemDataRole.UserRole, pair["id"])
                self.list.addItem(item)
            self.list.blockSignals(False)
            self._refresh_summary()
            if self.pairs:
                first = next((index for index, pair in enumerate(self.pairs) if self.store.pick_for(pair) is None), 0)
                self.list.setCurrentRow(first)
            self._show_pair()

        def _label(self, number: int, pair: dict) -> str:
            mark = "(picked) " if self.store.pick_for(pair) is not None else ""
            return f"{mark}{number}. {pair.get('task', '')}"

        def current(self) -> dict | None:
            row = self.list.currentRow()
            return self.pairs[row] if 0 <= row < len(self.pairs) else None

        def _show_pair(self, _row: int = -1) -> None:
            pair = self.current()
            for button in (*self.pick_buttons.values(), self.clear_button):
                button.setEnabled(pair is not None)
            for view in self.views.values():
                view.show_side(pair)
            if pair is None:
                self.question.setText("")
                self.result.setText("")
                self.reason.setText("")
                return
            words = f" The owner's words: “{pair['words']}”." if pair.get("words") else ""
            self.question.setText(f"<b>{pair.get('question', 'Which edit is better?')}</b> "
                                  f"{pair.get('about', '')}{words}")
            entry = self.store.pick_for(pair)
            self.reason.setText(entry["reason"] if entry else "")
            self.clear_button.setEnabled(entry is not None)
            self.result.setText(self._result_text(entry))

        @staticmethod
        def _result_text(entry: dict | None) -> str:
            if entry is None:
                return "Not picked yet."
            picked = "about the same" if entry["choice"] == "same" else f"the {entry['choice']} edit"
            return f"You picked {picked}." + (f" Why: {entry['reason']}" if entry.get("reason") else "")

        def _refresh_summary(self) -> None:
            self.summary.setText(tally_text(self.store.tally(self.pairs)))

        def choose(self, choice: str) -> dict | None:
            """Record the pick on the current pair (with the reason typed), then go to the next pair not picked."""
            pair = self.current()
            if pair is None:
                return None
            entry = self.store.pick(pair, choice, self.reason.text())
            row = self.list.currentRow()
            self.list.item(row).setText(self._label(row + 1, pair))
            self._refresh_summary()
            following = [index for index in list(range(row + 1, len(self.pairs))) + list(range(0, row))
                         if self.store.pick_for(self.pairs[index]) is None]
            if following:
                self.list.setCurrentRow(following[0])
            else:
                self._show_pair()
            return entry

        def _clear(self) -> None:
            pair = self.current()
            if pair is None:
                return
            self.store.clear(pair["id"])
            row = self.list.currentRow()
            self.list.item(row).setText(self._label(row + 1, pair))
            self._refresh_summary()
            self._show_pair()

        def _open_folder(self) -> None:
            chosen = QFileDialog.getExistingDirectory(self, "Open Pairs Folder", str(self.folder))
            if chosen:
                self.store.set_folder(chosen)
                self.load(chosen)

    return BrainPickDialog


def BrainPickDialog(data_dir, folder=None, parent=None):  # noqa: N802 - a class made on first use (Qt loads late)
    return _dialog_classes()(data_dir, folder, parent)


def show_brain_ab_pick(window, folder=None):
    """Open (or bring forward) the pick dialog for the main window: its data folder for the picks."""
    dialog = getattr(window, "_brain_ab_pick_dialog", None)
    if dialog is not None:
        try:
            if folder is not None:
                dialog.load(folder)
            dialog.show()
            dialog.raise_()
            return dialog
        except RuntimeError:  # The dialog was deleted with its C++ object.
            pass
    dialog = BrainPickDialog(window.data_dir, folder, parent=window)
    window._brain_ab_pick_dialog = dialog
    dialog.show()
    return dialog


def default_data_dir() -> Path:
    configured = os.environ.get("CUTROOM_DATA_DIR")
    if configured:
        return Path(configured)
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Cutroom Local"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", nargs="?", default=None)
    parser.add_argument("--data", type=Path, default=None)
    args = parser.parse_args(argv)
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv[:1])
    dialog = BrainPickDialog(args.data or default_data_dir(), args.folder)
    dialog.show()
    return app.exec()


__all__ = ["BrainPickDialog", "CHOICES", "PICKS_FILE", "PickStore", "blind_sides", "load_pairs", "make_pairs",
           "show_brain_ab_pick", "tally_text"]


if __name__ == "__main__":
    sys.exit(main())
