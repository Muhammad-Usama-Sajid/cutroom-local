"""Compare A/B pairs (docs/PHASE_C_SKILLS.md section 4; order of work step 15): the owner's judgement of the skills
and the team.

benchmarks/phase_c_ab.py plans each golden task twice - a skill on and off, or the single planner and the team - and
writes a folder per pair: the two plans as text (A.txt, B.txt), a still of each result (A.jpg, B.jpg) and pair.json
(the critic's findings left, the scores, the skill's own checks, and which variant is A). This dialog shows the
pairs side by side without saying which side is which, records the owner's choice per pair (A, B or about the same)
in <data>/ab_choices.json, and then shows which variant each side was. The step's gate is met when the owner has
chosen on every pair and prefers the skill on / the team on most of them; until then the step is "built, waiting
for the owner's A/B". A choice belongs to the run it was made on: after a new run its pairs wait for a new choice.

show_ab_compare(window) opens it for the main window (its data folder; the pairs folder of the repository, or the
last folder the owner opened).

Revisions (plan v2 B5, section 6.4 row 4): RevisionStore keeps every revision of a plan the owner asked for in the
review dialog (<data>/ab_revisions/<project id>/revision-<n>.json and .txt, a still when there is one) and writes
each pair of consecutive revisions as a pair folder the same dialog shows (kind "revision": A and B are two
revisions, the later one favoured); show_revisions opens it.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import time

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QGridLayout, QHBoxLayout, QLabel,
                               QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QSplitter, QVBoxLayout,
                               QWidget)

CHOICES_FILE = "ab_choices.json"
FORMAT = "cutroom-ab-choices"
DEFAULT_FOLDER = Path(__file__).resolve().parent / "benchmarks" / "phase_c_ab"
CHOICES = ("A", "B", "same")
STILL_WIDTH = 420


def load_pairs(folder) -> list[dict]:
    """The pairs in a folder (each <pair>/pair.json), sorted by id; each record gets "folder" (its path). A pair
    whose pair.json cannot be read is left out."""
    folder = Path(folder)
    pairs = []
    for path in sorted(folder.glob("*/pair.json")) if folder.is_dir() else []:
        try:
            pair = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(pair, dict) and pair.get("id") and isinstance(pair.get("sides"), dict) \
                and set(pair["sides"]) >= {"A", "B"} and isinstance(pair.get("order"), dict):
            pair["folder"] = str(path.parent)
            pairs.append(pair)
    return sorted(pairs, key=lambda pair: pair["id"])


class ChoiceStore:
    """<data>/ab_choices.json: the owner's choice per pair - {"choice": "A" / "B" / "same", "preferred": the
    variant chosen ("skill on", "skill off", "team", "single planner" or "same"), "favoured": whether that is the
    skill on / the team (None for "same"), "run": the pair's run, "date"} - and the last pairs folder opened."""

    def __init__(self, data_dir):
        self.path = Path(data_dir) / CHOICES_FILE

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("format") == FORMAT and isinstance(data.get("pairs"), dict):
                return data
        except (OSError, ValueError):
            pass
        return {"format": FORMAT, "version": 1, "folder": "", "pairs": {}}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(temporary, self.path)

    def choices(self) -> dict:
        return dict(self._read()["pairs"])

    def choice(self, pair: dict) -> dict | None:
        """The owner's choice on this pair - None when there is none or it was made on another run's pair."""
        entry = self._read()["pairs"].get(pair["id"])
        return entry if isinstance(entry, dict) and entry.get("run", "") == pair.get("run", "") else None

    def choose(self, pair: dict, choice: str) -> dict:
        """Record "A", "B" or "same" for a pair; returns the stored entry."""
        if choice not in CHOICES:
            raise ValueError(f"A choice is one of {', '.join(CHOICES)}, not '{choice}'.")
        preferred = "same" if choice == "same" else pair["order"][choice]
        entry = {"choice": choice, "preferred": preferred,
                 "favoured": None if choice == "same" else preferred == pair.get("favoured"),
                 "kind": pair.get("kind", ""), "skill": pair.get("skill", ""), "run": pair.get("run", ""),
                 "date": time.strftime("%Y-%m-%d %H:%M:%S")}
        data = self._read()
        data["pairs"][pair["id"]] = entry
        self._write(data)
        return entry

    def clear(self, pair_id: str) -> None:
        data = self._read()
        if data["pairs"].pop(pair_id, None) is not None:
            self._write(data)

    def folder(self) -> str:
        return str(self._read().get("folder") or "")

    def set_folder(self, folder) -> None:
        data = self._read()
        data["folder"] = str(folder)
        self._write(data)

    def summary(self, pairs: list[dict]) -> dict:
        """How the owner judged these pairs: chosen, favoured (skill on / team preferred), other, same, and whether
        the gate is met (every pair chosen and the skill on / team preferred on most)."""
        chosen = [self.choice(pair) for pair in pairs]
        chosen = [entry for entry in chosen if entry is not None]
        favoured = sum(1 for entry in chosen if entry["favoured"] is True)
        other = sum(1 for entry in chosen if entry["favoured"] is False)
        same = sum(1 for entry in chosen if entry["favoured"] is None)
        return {"pairs": len(pairs), "chosen": len(chosen), "favoured": favoured, "other": other, "same": same,
                "gate_met": bool(pairs) and len(chosen) == len(pairs) and favoured > len(pairs) / 2}


def summary_text(summary: dict) -> str:
    if not summary["pairs"]:
        return "No pairs in this folder: run python benchmarks/phase_c_ab.py first, or open another folder."
    words = (f"{summary['chosen']} of {summary['pairs']} pairs chosen: the skill on / the team preferred in "
             f"{summary['favoured']}, the other side in {summary['other']}, about the same in {summary['same']}. ")
    if summary["gate_met"]:
        return words + "The gate is met."
    if summary["chosen"] < summary["pairs"]:
        return words + "The gate waits for your choices."
    return words + "The gate is not met: the skill on / the team is not preferred on most pairs."


def side_text(side: dict, *, checks: bool = True) -> str:
    """The scores, the skill's checks (``checks``: they are the skill's own measure, so the dialog shows them only
    after the choice) and the findings left of one side, as shown under its still."""
    scores = side.get("scores", {})
    lines = [f"Findings left: {scores.get('findings_left', '?')}    Steps: {scores.get('steps', '?')}"
             f" ({scores.get('failed_steps', 0)} failed, {scores.get('own_fixes', 0)} by Cutroom)",
             f"Time: {scores.get('seconds', '?')} s    Model requests: {scores.get('requests', '?')}"
             + (f"    Skill checks: {scores.get('checks_passed', '?')} of {scores.get('checks_total', '?')}"
                if checks else "")]
    for check in side.get("checks", []) if checks else []:
        detail = f" ({check['detail']})" if check.get("detail") else ""
        lines.append(f"{'PASS' if check.get('passed') else 'MISS'}  {check.get('name', '')}{detail}")
    findings = side.get("findings", [])
    lines += ["Findings left:"] + [f"- {text}" for text in findings[:12]] if findings else ["No findings left."]
    return "\n".join(lines)


class SideView(QWidget):
    """One side of a pair: its still, its scores and checks, its plan."""

    def __init__(self, letter: str, parent=None):
        super().__init__(parent)
        self.letter = letter
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.title = QLabel(f"<b>{letter}</b>")
        layout.addWidget(self.title)
        self.still = QLabel("No still")
        self.still.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.still.setMinimumHeight(180)
        self.still.setAccessibleName(f"Still of {letter}")
        layout.addWidget(self.still)
        self.scores = QLabel()
        self.scores.setWordWrap(True)
        self.scores.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.scores.setAccessibleName(f"Scores of {letter}")
        layout.addWidget(self.scores)
        self.plan = QPlainTextEdit()
        self.plan.setReadOnly(True)
        self.plan.setAccessibleName(f"Plan of {letter}")
        layout.addWidget(self.plan, 1)

    def show_side(self, pair: dict, *, revealed: bool) -> None:
        side = pair["sides"][self.letter]
        folder = Path(pair["folder"])
        variant = pair["order"][self.letter]
        self.title.setText(f"<b>{self.letter}</b>" + (f" - {variant}" if revealed else ""))
        still = folder / side["still"] if side.get("still") else None
        picture = QPixmap(str(still)) if still is not None and still.is_file() else QPixmap()
        if picture.isNull():
            self.still.setPixmap(QPixmap())
            self.still.setText("No still")
        else:
            self.still.setText("")
            self.still.setPixmap(picture.scaledToWidth(STILL_WIDTH, Qt.TransformationMode.SmoothTransformation))
        self.scores.setText(side_text(side, checks=revealed))
        try:
            plan = (folder / f"{self.letter}.txt").read_text(encoding="utf-8")
        except OSError:
            plan = side.get("summary", "")
        self.plan.setPlainText(plan)


class ABCompareDialog(QDialog):
    """The pairs side by side; the owner's choice per pair."""

    def __init__(self, data_dir, folder=None, parent=None):
        super().__init__(parent)
        self.store = ChoiceStore(data_dir)
        remembered = self.store.folder()
        self.folder = Path(folder or (remembered if remembered and Path(remembered).is_dir() else DEFAULT_FOLDER))
        self.pairs: list[dict] = []
        self.setWindowTitle("Compare A/B Pairs - Skills and Team")
        self.resize(1180, 820)
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        self.folder_label = QLabel()
        self.folder_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        top.addWidget(self.folder_label, 1)
        self.open_button = QPushButton("Open Pairs Folder...")
        self.open_button.clicked.connect(self._open_folder)
        top.addWidget(self.open_button)
        layout.addLayout(top)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setAccessibleName("Summary of the choices")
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
        sides = QGridLayout()
        self.views = {letter: SideView(letter) for letter in "AB"}
        sides.addWidget(self.views["A"], 0, 0)
        sides.addWidget(self.views["B"], 0, 1)
        column.addLayout(sides, 1)
        buttons = QHBoxLayout()
        self.choice_buttons = {}
        for choice, text in (("A", "A Is Better"), ("same", "About the Same"), ("B", "B Is Better")):
            button = QPushButton(text)
            button.clicked.connect(lambda _checked=False, value=choice: self.choose(value))
            self.choice_buttons[choice] = button
            buttons.addWidget(button)
        self.clear_button = QPushButton("Clear Choice")
        self.clear_button.clicked.connect(self._clear)
        buttons.addWidget(self.clear_button)
        self.next_button = QPushButton("Next Pair")
        self.next_button.clicked.connect(self.next_unchosen)
        buttons.addWidget(self.next_button)
        column.addLayout(buttons)
        self.result = QLabel()
        self.result.setWordWrap(True)
        self.result.setAccessibleName("Your choice")
        column.addWidget(self.result)
        splitter.addWidget(right)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter, 1)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        self.load(self.folder)

    # -- the pairs
    def load(self, folder) -> None:
        self.folder = Path(folder)
        self.pairs = load_pairs(self.folder)
        self.folder_label.setText(f"Pairs: {self.folder}")
        self.list.blockSignals(True)
        self.list.clear()
        for pair in self.pairs:
            item = QListWidgetItem(self._label(pair))
            item.setData(Qt.ItemDataRole.UserRole, pair["id"])
            self.list.addItem(item)
        self.list.blockSignals(False)
        self._refresh_summary()
        if self.pairs:
            first = next((index for index, pair in enumerate(self.pairs) if self.store.choice(pair) is None), 0)
            self.list.setCurrentRow(first)
        self._show_pair(self.list.currentRow())

    def _label(self, pair: dict) -> str:
        kind = pair.get("kind")
        if kind == "revision":
            what = " / ".join(sorted(str(value) for value in pair["order"].values()))
        else:
            what = "skill on / off" if kind == "skill" else "single planner / team"
        mark = "(chosen) " if self.store.choice(pair) is not None else ""
        return f"{mark}{pair.get('skill_name') or pair.get('skill', '')}: {what}"

    def current(self) -> dict | None:
        row = self.list.currentRow()
        return self.pairs[row] if 0 <= row < len(self.pairs) else None

    def _show_pair(self, _row: int = -1) -> None:
        pair = self.current()
        enabled = pair is not None
        for button in (*self.choice_buttons.values(), self.clear_button, self.next_button):
            button.setEnabled(enabled)
        if pair is None:
            self.question.setText("")
            self.result.setText("")
            for view in self.views.values():
                view.title.setText(f"<b>{view.letter}</b>")
                view.still.setPixmap(QPixmap())
                view.still.setText("No still")
                view.scores.setText("")
                view.plan.setPlainText("")
            return
        entry = self.store.choice(pair)
        self.question.setText(f"<b>{pair.get('question', 'Which edit is better?')}</b> Goal: {pair.get('goal', '')}. "
                              f"{pair.get('about', '')}")
        for view in self.views.values():
            view.show_side(pair, revealed=entry is not None)
        self.clear_button.setEnabled(entry is not None)
        self.result.setText(self._result_text(pair, entry))

    @staticmethod
    def _result_text(pair: dict, entry: dict | None) -> str:
        if entry is None:
            return "Choose the better edit; which side had the skill (or the team) shows after you choose."
        chosen = "about the same" if entry["choice"] == "same" else f"{entry['choice']} ({entry['preferred']})"
        proxy = pair.get("proxy", "")
        proxy_words = {"A": f"A ({pair['order']['A']})", "B": f"B ({pair['order']['B']})"}.get(proxy, "about the same")
        return (f"You chose {chosen}. A was {pair['order']['A']}, B was {pair['order']['B']}. Cutroom's proxy "
                f"score (skill checks passed minus findings left) picked {proxy_words}.")

    def _refresh_summary(self) -> None:
        self.summary.setText(summary_text(self.store.summary(self.pairs)))

    # -- choosing
    def choose(self, choice: str) -> dict | None:
        """Record the owner's choice on the current pair and show which variant each side was."""
        pair = self.current()
        if pair is None:
            return None
        entry = self.store.choose(pair, choice)
        row = self.list.currentRow()
        self.list.item(row).setText(self._label(pair))
        self._refresh_summary()
        self._show_pair(row)
        return entry

    def next_unchosen(self) -> None:
        """Select the next pair without a choice (after the current one), if any."""
        row = self.list.currentRow()
        for index in list(range(row + 1, len(self.pairs))) + list(range(0, row)):
            if self.store.choice(self.pairs[index]) is None:
                self.list.setCurrentRow(index)
                return

    def _clear(self) -> None:
        pair = self.current()
        if pair is None:
            return
        self.store.clear(pair["id"])
        row = self.list.currentRow()
        self.list.item(row).setText(self._label(pair))
        self._refresh_summary()
        self._show_pair(row)

    def _open_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Open A/B Pairs Folder", str(self.folder))
        if chosen:
            self.store.set_folder(chosen)
            self.load(chosen)


def show_ab_compare(window, folder=None) -> ABCompareDialog:
    """Open (or bring forward) the compare dialog for the main window: its data folder for the choices."""
    dialog = getattr(window, "_ab_compare_dialog", None)
    if dialog is not None:
        try:
            if folder is not None:
                dialog.load(folder)
            dialog.show()
            dialog.raise_()
            dialog.activateWindow()
            return dialog
        except RuntimeError:  # The dialog was deleted with its C++ object.
            pass
    dialog = ABCompareDialog(window.data_dir, folder, parent=window)
    window._ab_compare_dialog = dialog
    dialog.show()
    return dialog


# ----------------------------------------------------------------------------- revisions (B5, row 4)
REVISIONS_FOLDER = "ab_revisions"
_REVISION_NAME = re.compile(r"revision-(\d+)\.json\Z")
_SAFE = re.compile(r"[^A-Za-z0-9_-]+")


def plan_text(plan) -> str:
    """A plan as lines for a pair's A.txt / B.txt: the summary, then "1. command arguments - reason"."""
    steps = getattr(plan, "steps", None)
    if steps is None and isinstance(plan, dict):
        steps = plan.get("steps", [])
    summary = getattr(plan, "summary", None) if not isinstance(plan, dict) else plan.get("summary", "")
    lines = [str(summary or "").strip()] if summary else []
    for number, step in enumerate(steps or [], 1):
        if isinstance(step, dict):
            cmd, args, reason, error = step.get("cmd", ""), step.get("args", {}), step.get("reason", ""), \
                step.get("error", "")
        else:
            cmd, args, reason, error = (getattr(step, "cmd", ""), getattr(step, "args", {}),
                                        getattr(step, "reason", ""), getattr(step, "error", ""))
        note = f" [not applied: {error}]" if error else ""
        lines.append(f"{number}. {cmd} {json.dumps(args, ensure_ascii=False)} - {reason}{note}")
    return "\n".join(lines) + "\n"


class RevisionStore:
    """<data>/ab_revisions/<project id>/: every revision of a plan, in order (keep), and the pairs of consecutive
    revisions as pair folders for the compare dialog (pairs_folder)."""

    def __init__(self, data_dir):
        self.root = Path(data_dir) / REVISIONS_FOLDER

    def folder(self, project_id: str) -> Path:
        safe = _SAFE.sub("_", str(project_id or "project"))[:64] or "project"
        return self.root / safe

    def revisions(self, project_id: str) -> list[dict]:
        """The kept revisions, oldest first (each with "folder" and "number")."""
        folder = self.folder(project_id)
        found = []
        for path in folder.glob("revision-*.json") if folder.is_dir() else []:
            match = _REVISION_NAME.match(path.name)
            if not match:
                continue
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(record, dict):
                record["number"] = int(match.group(1))
                record["folder"] = str(folder)
                found.append(record)
        return sorted(found, key=lambda record: record["number"])

    def keep(self, project_id: str, plan, *, words: str = "", notes=(), findings=(), still=None) -> dict:
        """Keep a plan as the next revision: its goal, summary and steps (as text too), the owner's words and
        notes that asked for it, the findings left, and a still (a JPEG path) when there is one."""
        folder = self.folder(project_id)
        folder.mkdir(parents=True, exist_ok=True)
        number = max([record["number"] for record in self.revisions(project_id)] + [0]) + 1
        steps = []
        for step in getattr(plan, "steps", None) or []:
            steps.append({"cmd": getattr(step, "cmd", ""), "args": getattr(step, "args", {}),
                          "reason": getattr(step, "reason", ""), "confidence": getattr(step, "confidence", 0.5),
                          "error": getattr(step, "error", ""), "beat": getattr(step, "beat", "")})
        record = {"number": number, "goal": getattr(plan, "goal", ""), "summary": getattr(plan, "summary", ""),
                  "provider": getattr(plan, "provider", ""), "model": getattr(plan, "model", ""), "steps": steps,
                  "plan_notes": list(getattr(plan, "notes", None) or []), "words": str(words or ""),
                  "notes": [{"at_ms": int(at_ms), "text": str(text)} for at_ms, text in notes],
                  "findings": [str(item) for item in findings], "still": "",
                  "time": time.strftime("%Y-%m-%d %H:%M:%S")}
        if still and Path(still).is_file():
            target = folder / f"revision-{number}.jpg"
            shutil.copyfile(still, target)
            record["still"] = target.name
        (folder / f"revision-{number}.txt").write_text(plan_text(record), encoding="utf-8")
        (folder / f"revision-{number}.json").write_text(json.dumps(record, ensure_ascii=False, indent=1) + "\n",
                                                         encoding="utf-8")
        record["folder"] = str(folder)
        return record

    def pairs_folder(self, project_id: str) -> Path:
        """Write (or refresh) one pair folder per two consecutive revisions of the same goal - A and B in an order
        that depends on the numbers, so the dialog stays blind; the later revision is the favoured side - and
        return the folder the dialog loads. A pair already chosen on is written again unchanged (same id, same
        run), so the choice stays."""
        folder = self.folder(project_id)
        pairs = folder / "pairs"
        revisions = self.revisions(project_id)
        for earlier, later in zip(revisions, revisions[1:]):
            if earlier.get("goal") != later.get("goal"):
                continue
            first, second = f"revision {earlier['number']}", f"revision {later['number']}"
            swapped = earlier["number"] % 2 == 1  # The later revision on A, then on B, then on A...
            order = {"A": second if swapped else first, "B": first if swapped else second}
            sides = {}
            for letter, record in (("A", later if swapped else earlier), ("B", earlier if swapped else later)):
                sides[letter] = {"variant": f"revision {record['number']}", "summary": plan_text(record),
                                 "still": f"{letter}.jpg" if record.get("still") else "",
                                 "findings": list(record.get("findings", [])), "checks": [], "steps": [],
                                 "scores": {"findings_left": len(record.get("findings", [])),
                                            "steps": len(record.get("steps", [])),
                                            "failed_steps": sum(1 for step in record.get("steps", [])
                                                                if step.get("error")),
                                            "own_fixes": 0, "seconds": "-", "requests": "-"}}
            pair_id = f"{earlier.get('goal', 'plan')}-r{earlier['number']}-r{later['number']}"
            asked = "; ".join(([later["words"]] if later.get("words") else [])
                              + [f"at {note['at_ms'] / 1000:.1f} s: {note['text']}" for note in later.get("notes", [])])
            pair = {"id": pair_id, "run": f"r{earlier['number']}-r{later['number']}", "kind": "revision",
                    "skill": "", "skill_name": f"Revisions of {earlier.get('goal', 'the plan')}",
                    "task": "", "goal": earlier.get("goal", ""),
                    "about": f"Revision {later['number']} was asked for with: {asked or 'no words kept'}.",
                    "question": "Which revision of the plan is better?", "order": order,
                    "favoured": second, "favoured_side": "A" if order["A"] == second else "B", "proxy": "",
                    "sides": sides}
            target = pairs / pair_id
            target.mkdir(parents=True, exist_ok=True)
            (target / "pair.json").write_text(json.dumps(pair, ensure_ascii=False, indent=1) + "\n",
                                              encoding="utf-8")
            for letter in "AB":
                record = later if order[letter] == second else earlier
                (target / f"{letter}.txt").write_text(plan_text(record), encoding="utf-8")
                still = folder / record["still"] if record.get("still") else None
                if still is not None and still.is_file():
                    shutil.copyfile(still, target / f"{letter}.jpg")
        pairs.mkdir(parents=True, exist_ok=True)
        return pairs


def show_revisions(window, project_id: str) -> ABCompareDialog | None:
    """Open the compare dialog on a project's revision pairs; None (and a status line) when there are fewer than
    two revisions to compare."""
    store = RevisionStore(window.data_dir)
    if len(store.revisions(project_id)) < 2:
        bar = getattr(window, "statusBar", None)
        if callable(bar):
            bar().showMessage("Revise the plan at least once first: the comparison needs two revisions of it.")
        return None
    return show_ab_compare(window, store.pairs_folder(project_id))


__all__ = ["ABCompareDialog", "CHOICES_FILE", "ChoiceStore", "DEFAULT_FOLDER", "REVISIONS_FOLDER", "RevisionStore",
           "load_pairs", "plan_text", "show_ab_compare", "show_revisions", "side_text", "summary_text"]
