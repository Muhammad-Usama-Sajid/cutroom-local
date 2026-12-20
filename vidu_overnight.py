"""Edit videos overnight (the owner, 18 Nov 2026: "I need to give collective videos overnight to edit" - "I need that
now").

A queue of videos, each with the words for its edit. Started once, it edits every video the way the Vidu chat does,
one after another and without a question:
  1. a new project, the video put on the timeline;
  2. the words sent to the Vidu chat (the AI chosen there - Claude (CLI) when he chose it), the edit run to its end
     - with the chat's review: Claude watches a preview of the applied edit and orders fixes, up to 3 rounds
     (review_loop; decision 83), so the review always comes BEFORE the export below;
  3. the project saved in the output folder ("<video> - Vidu.cutroom");
  4. the MP4 exported with the loudness pass ("<video> - Vidu.mp4"), then checked: black flashes (every frame) and
     the loudness.
The queue is kept in <data>/overnight_queue.json, so after a restart (a power cut) "Edit Videos Overnight..." goes on
with the videos left. In the morning REPORT.md in the output folder says, for each video, its words, what the edit
did (the edit's own notes), the review, "What Vidu used" (models, pieces, styles, stock and credits, the steps
applied and left out, the Claude requests and their tokens), the files and the checks.

QueueStore   the saved queue (items: id, file, words, status, project, mp4, notes, checks, error)
Runner       the loop (a timer drives it, so the window stays usable): start(), stop(), finished signal
OvernightDialog  choose the videos, the words (one sentence for all, or per video) and the output folder
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import threading
import time
import uuid

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

# The owner's standing order (request 133, 1 Dec 2026: "I will not tell you what to do in it ... I only put the video
# in"): what he asked for in his own words on 20 Nov, used whenever a video comes with no words. Words he does give
# replace it for that video.
# No word of pace in it ("soft fade" read as a calm pace: the first proof run, 1 Dec 2026, kept every pause): the
# edit's design chooses the pace for the video.
STANDING_ORDER = ("Complete professional edit: clean the voice and reduce the noise, cut pauses, fillers and repeated "
                  "takes, short fade or mix transitions on some cuts, captions in the video's own language, a little "
                  "background blur, nothing on my face, colour grade, motion graphics animations, sound effects, "
                  "background music or nasheed, B-roll, high-end quality")


def words_for(words: str) -> str:
    """The words an edit is run with: the owner's own, else his standing order."""
    return " ".join(str(words or "").split()) or STANDING_ORDER


QUEUE_FILE = "overnight_queue.json"
VIDEO_FILTER = "Videos (*.mp4 *.mov *.m4v *.mkv *.avi *.webm *.mts *.m2ts);;All files (*)"
# One video's edit may take at most this long; then it is stopped, marked failed, and the next starts once the window
# is idle. 90 minutes, not 60: the proof run of 1 Dec 2026 lost IMG_7232 at 60 minutes with its plan just made (its
# story alone took 55). The speed target (10 minutes) is stage 4's work, not this safety net's.
EDIT_LIMIT_S = 90 * 60
STOP_WAIT_S = 5 * 60            # A stopped edit that is still not idle after this ends the queue (never the next video).
POLL_MS = 1000
DONE, FAILED, WAITING = "done", "failed", "waiting"


# ----------------------------------------------------------------------------- the saved queue
class QueueStore:
    def __init__(self, data_dir):
        self.path = Path(data_dir) / QUEUE_FILE
        self.output = ""
        self.items: list[dict] = []
        self.load()

    def load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        self.output = str(data.get("output") or "")
        self.items = [item for item in data.get("items") or [] if isinstance(item, dict) and item.get("file")]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        part = self.path.with_name(self.path.name + ".part")
        part.write_text(json.dumps({"output": self.output, "items": self.items}, ensure_ascii=False, indent=1),
                        encoding="utf-8")
        os.replace(part, self.path)

    def set_queue(self, files_and_words, output) -> None:
        """A new queue: [(file, words)] into the folder ``output``."""
        self.output = str(output)
        self.items = [{"id": uuid.uuid4().hex[:10], "file": str(file), "words": " ".join(str(words).split()),
                       "status": WAITING} for file, words in files_and_words]
        self.save()

    def add(self, file, words: str = "", output=None) -> dict:
        """One more video at the end of the queue (the queue stays); ``output``: this video's own output folder."""
        item = {"id": uuid.uuid4().hex[:10], "file": str(file), "words": " ".join(str(words).split()),
                "status": WAITING}
        if output:
            item["output"] = str(output)
        self.items.append(item)
        self.save()
        return item

    def has(self, file) -> bool:
        key = os.path.normcase(os.path.abspath(str(file)))
        return any(os.path.normcase(os.path.abspath(item["file"])) == key for item in self.items)

    def left(self) -> list[dict]:
        """The videos still to edit (one that was being edited when Cutroom stopped starts again)."""
        return [item for item in self.items if item.get("status") not in (DONE, FAILED)]

    def update(self, item_id: str, **values) -> None:
        for item in self.items:
            if item["id"] == item_id:
                item.update(values)
        self.save()


# ----------------------------------------------------------------------------- export and checks (a thread)
def export_and_check(project, out: Path) -> dict:
    """Export ``project`` to ``out`` with the loudness pass, then check the file: {"mp4", "black_frames",
    "soft_picture" ([start s, end s] where the speaker is blurred and the original is sharp), "lufs", "peak",
    "seconds", "size"}. Runs in a worker thread (no Qt)."""
    import export_audit
    import media_engine
    from project import clone_data
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    import hardware
    made = hardware.render_unattended(clone_data(project), out, fast=True, loudness_target=-14.0)
    result = {"mp4": str(made), "black_frames": export_audit.black_frames(made)}
    facts = {"source_spans": export_audit.source_spans(project), "offset_ms": 0,
             "duration_ms": int(project.duration_ms)}
    result["soft_picture"] = [[round(start / 1000, 1), round(end / 1000, 1)]
                              for start, end in export_audit.soft_picture(made, facts)]
    try:
        measured = media_engine.analyze_loudness(made)
        result.update(lufs=round(float(measured["integrated_lufs"]), 1), peak=round(float(measured["peak_dbfs"]), 1))
    except Exception as error:  # noqa: BLE001 - the report says the loudness was not measured
        result["loudness_error"] = str(error)[:200]
    facts = media_engine.probe_media(made)
    result.update(seconds=round(facts.duration_ms / 1000, 1), size=f"{facts.width} x {facts.height}")
    return result


# ----------------------------------------------------------------------------- the loop
class Runner(QObject):
    """Edits the queue's videos one after another in ``window`` (main_window.MainWindow)."""
    progress = Signal(str)
    finished = Signal()

    def __init__(self, window, store: QueueStore, *, poll_ms: int = POLL_MS, clock=time.monotonic):
        super().__init__(window)
        self.window, self.store, self.clock = window, store, clock
        self.timer = QTimer(self)
        self.timer.setInterval(poll_ms)
        self.timer.timeout.connect(self._tick)
        self.item: dict | None = None
        self.stage = ""
        self.started_at = 0.0
        self.stopping_why, self.stopping_since, self.kept_edit = "", 0.0, False
        self.sent_revision, self.sent_traces = -1, 0  # The project's revision and the traces when the words went
        self._thread: threading.Thread | None = None
        self._result: dict | None = None
        self.running = False

    # ----- control
    def start(self) -> bool:
        if self.running or not self.store.left():
            return False
        self.running = True
        self.window.statusBar().showMessage(f"Editing {len(self.store.left())} video(s) overnight...")
        self._next()
        self.timer.start()
        return True

    def stop(self) -> None:
        """Stops after the video now being edited (its edit runs to its end)."""
        self.running = False

    # ----- the steps
    def _say(self, words: str) -> None:
        self.progress.emit(words)
        self.window.statusBar().showMessage(words)

    def _next(self) -> None:
        left = self.store.left()
        if not self.running or not left:
            self._finish()
            return
        self.item = left[0]
        self.stage = "edit"
        self.started_at = self.clock()
        self.store.update(self.item["id"], status="editing", started=time.strftime("%Y-%m-%d %H:%M:%S"))
        try:
            self._open(Path(self.item["file"]))
            chat = self.window.vidu.chat
            self.sent_revision, self.sent_traces = self.window.editor.revision, self._trace_count()
            if chat.send(words_for(self.item["words"])) is None:
                raise RuntimeError("the Vidu chat did not start an edit for these words")
        except Exception as error:  # noqa: BLE001 - this video fails, the next one starts
            self._fail(str(error))
            return
        self._say(f"Editing {Path(self.item['file']).name} "
                  f"({self._number()} of {len(self.store.items)})...")

    def _open(self, path: Path) -> None:
        """A new project with the video on the timeline (the open one was saved or left before the queue)."""
        from project import Project
        window = self.window
        if not path.is_file():
            raise RuntimeError(f"the file is not there: {path}")
        window.project_path = None
        window._replace_project(Project.new(path.stem), saved=True)
        ids = window.import_paths([str(path)])
        if not ids:
            raise RuntimeError("the video could not be imported")
        window.three_point_edit("insert", ids[0])
        window.vidu.show_chat()

    def _idle(self) -> bool:
        window = self.window
        chat = window.vidu.chat
        auto = getattr(window, "auto_edit", None)
        reviewing = getattr(window.vidu, "reviewing", None)  # Claude still watching the edit (review_loop).
        return (not chat.busy and getattr(auto, "job", None) is None
                and getattr(auto, "_complete_job", None) is None and not getattr(window, "job", None)
                and not (callable(reviewing) and reviewing()))

    def _tick(self) -> None:
        if self.item is None:
            return
        if self.stage == "edit":
            if self.clock() - self.started_at > EDIT_LIMIT_S:
                self._stop_edit(f"the edit did not finish within {EDIT_LIMIT_S // 60} minutes")
                return
            if self._idle():
                self._after_edit()
        elif self.stage == "stopping":
            if self._idle() and self.kept_edit:
                self._after_edit()  # The finished edit is saved and exported; only its review was cut short.
                if self.item is not None and self.stage == "export":
                    self.store.update(self.item["id"], review=f"stopped: {self.stopping_why}")
            elif self._idle():
                self._fail(self.stopping_why)
            elif self.clock() - self.stopping_since > STOP_WAIT_S:
                # Never the next video while this edit still runs: it would land in the next video's project.
                self.store.update(self.item["id"], status=FAILED, error=self.stopping_why,
                                  ended=time.strftime("%Y-%m-%d %H:%M:%S"))
                self.item, self.stage = None, ""
                self._say("The edit could not be stopped, so the queue stops here; the videos left wait for the "
                          "next start.")
                self._finish()
        elif self.stage == "export" and self._thread is not None and not self._thread.is_alive():
            self._after_export()

    def _after_edit(self) -> None:
        from project_store import save_new_project
        window, item = self.window, self.item
        folder = Path(item.get("output") or self.store.output)
        base = folder / f"{Path(item['file']).stem} - Vidu"
        project = window.editor.project
        if window.editor.revision == self.sent_revision:
            # Nothing changed: the edit failed (proof run 2, IMG_0012: "The model could not plan") - never saved as
            # done with the previous video's notes.
            self._fail(f"the edit changed nothing: {self._chat_line()[:300] or 'no reason was given'}")
            return
        if self._plan_not_applied():
            # The plan was made but could not go in (proof run 4, IMG_7230: one refused step undid the whole plan;
            # the project still changed outside the plan, so the revision test above did not see it).
            self._fail(f"the edit's plan could not be applied: {self._chat_line()[:300] or 'no reason was given'}")
            return
        notes = self._notes()
        used, review = self._used()
        if not any(clip for clip in project.clips):
            self._fail("the edit left an empty timeline")
            return
        try:
            folder.mkdir(parents=True, exist_ok=True)
            save_new_project(project, base.with_suffix(".cutroom"))
            window.project_path = base.with_suffix(".cutroom")
            window.editor.mark_saved()
        except (OSError, ValueError) as error:
            self._fail(f"the project could not be saved ({error})")
            return
        self.store.update(item["id"], project=str(base.with_suffix(".cutroom")), notes=notes, used=used,
                          review=review, status="exporting")
        self.stage = "export"
        self._result = None
        snapshot = project
        out = base.with_suffix(".mp4")

        def work():
            try:
                self._result = export_and_check(snapshot, out)
            except Exception as error:  # noqa: BLE001 - reported for this video
                self._result = {"error": str(error)[:300]}
        self._thread = threading.Thread(target=work, name="overnight-export", daemon=True)
        self._thread.start()
        self._say(f"Making the video file of {Path(item['file']).name}...")

    def _after_export(self) -> None:
        result, item = self._result or {"error": "the export stopped"}, self.item
        self._thread = None
        if result.get("error"):
            self._fail(f"the export failed: {result['error']}")
            return
        self.store.update(item["id"], status=DONE, mp4=result.get("mp4", ""), checks=result,
                          ended=time.strftime("%Y-%m-%d %H:%M:%S"))
        self._write_report()
        self._next()

    def _stop_edit(self, why: str) -> None:
        """The time is up: the edit is stopped (Auto Edit's job, Claude's review) and the next video waits until
        the window is idle. The proof run of 1 Dec 2026: the next video started while the stopped one still ran, and
        the old edit's result was saved as the next video's (IMG_7233 with IMG_7232's notes)."""
        window = self.window
        auto = getattr(window, "auto_edit", None)
        review = getattr(window.vidu, "review", None)
        reviewing = getattr(window.vidu, "reviewing", None)
        # Only Claude's review still running: the edit is on the timeline already - it is kept, saved and exported
        # (proof run 2, 1 Dec 2026: the edit was applied after 45 minutes; its review would have run past the cap).
        self.kept_edit = bool(callable(reviewing) and reviewing()) and getattr(auto, "job", None) is None \
            and not getattr(window.vidu.chat, "busy", False)
        for stop in (getattr(auto, "cancel_job", None), getattr(review, "stop", None)):
            if callable(stop):
                try:
                    stop()
                except Exception:  # noqa: BLE001 - the wait below still holds the next video back
                    pass
        self.stage, self.stopping_why, self.stopping_since = "stopping", why, self.clock()
        self._say(f"{Path(self.item['file']).name}: {why}; stopping it before the next video...")

    def _fail(self, why: str) -> None:
        if self.item is not None:
            self.store.update(self.item["id"], status=FAILED, error=why, ended=time.strftime("%Y-%m-%d %H:%M:%S"))
            self._say(f"{Path(self.item['file']).name} could not be finished: {why}")
        # No tick may handle the failed video again before the next one starts (it started the next one twice).
        self.item, self.stage, self._thread = None, "", None
        self._write_report()
        QTimer.singleShot(0, self._next)

    def _finish(self) -> None:
        self.timer.stop()
        self.item, self.running = None, False
        self._write_report()
        done = sum(1 for item in self.store.items if item.get("status") == DONE)
        self._say(f"Finished: {done} of {len(self.store.items)} video(s) edited. "
                  f"The report: {Path(self.store.output) / 'REPORT.md'}")
        self.finished.emit()

    # ----- the report
    def _number(self) -> int:
        return next((index for index, item in enumerate(self.store.items, 1) if item is self.item), 0)

    def _trace_count(self) -> int:
        try:
            return len(self.window.vidu.traces.traces())
        except Exception:  # noqa: BLE001 - no traces: the chat's words stand in for the notes
            return 0

    def _chat_line(self) -> str:
        messages = getattr(self.window.vidu.chat, "messages", []) or []
        return str(messages[-1].get("text", "")) if messages else ""

    def _plan_not_applied(self) -> bool:
        """Whether THIS video's edit made a plan (a new Vidu trace) that was never applied (its ``applied`` list is
        empty). No new trace: nothing to judge here (the revision test decides)."""
        try:
            traces = self.window.vidu.traces.traces()
            return len(traces) > self.sent_traces and not list(getattr(traces[-1], "applied", None) or [])
        except Exception:  # noqa: BLE001 - no traces: the revision test decides
            return False

    def _notes(self) -> str:
        """The edit's own notes (the Vidu trace made for THIS video), or the chat's last line - never an earlier
        video's trace (proof run 2: IMG_0012 got IMG_7230's notes)."""
        try:
            traces = self.window.vidu.traces.traces()
            if len(traces) > self.sent_traces:
                return str(getattr(traces[-1], "note", "") or "")[:3000]
        except Exception:  # noqa: BLE001 - the chat's words stand in
            pass
        return self._chat_line()

    def _used(self) -> tuple[list[str], str]:
        """(the chat's "What Vidu used" lines of this edit, the review's outcome in a few words)."""
        vidu = self.window.vidu
        # Every line: the review's fixes are listed one by one now (the owner's proof, 20 Nov 2026).
        used = [str(line) for line in getattr(vidu, "last_used", None) or []][:400]
        review = ""
        try:
            traces = vidu.traces.traces()
            rounds = (getattr(traces[-1], "review", None) or []) if traces else []
            last = rounds[-1] if rounds and isinstance(rounds[-1], dict) else {}
            if last:
                count = len(last.get("rounds") or [])
                review = f"{last.get('outcome', '')}" + (f" ({count} round{'s' if count != 1 else ''})"
                                                         if count else "")
        except Exception:  # noqa: BLE001 - the report says "-" for the review
            review = ""
        vidu.last_used = []  # Read once: the next video's report never shows this one's list.
        return used, review

    def _write_report(self) -> None:
        own = next((item["output"] for item in reversed(self.store.items) if item.get("output")), "")
        folder = Path(self.store.output or own) if (self.store.output or own) else None
        if folder is None:
            return
        lines = ["# Edited overnight", "", f"Written {time.strftime('%Y-%m-%d %H:%M')}.", "",
                 "| # | Video | Words | Result | Review | Length | Size | Black flashes | Blurred speaker | Loudness |",
                 "|---|---|---|---|---|---|---|---|---|---|"]
        for number, item in enumerate(self.store.items, 1):
            checks = item.get("checks") or {}
            flashes = checks.get("black_frames")
            softs = checks.get("soft_picture")
            blurred = ", ".join(f"{start:g}-{end:g} s" for start, end in softs) if softs else                 ("none" if softs == [] else "-")
            result = {DONE: "edited", FAILED: f"FAILED: {item.get('error', '')}"}.get(item.get("status"),
                                                                                    item.get("status", ""))
            lines.append(f"| {number} | {Path(item['file']).name} | {item['words']} | {result} | "
                         f"{item.get('review') or '-'} | {checks.get('seconds', '-')} s | {checks.get('size', '-')} | "
                         f"{'none' if flashes == [] else flashes if flashes else '-'} | {blurred} | "
                         f"{checks.get('lufs', '-')} LUFS, peak {checks.get('peak', '-')} |")
        for number, item in enumerate(self.store.items, 1):
            lines += ["", f"## {number}. {Path(item['file']).name}", "", f"- Words: {item['words']}",
                      f"- Project: {item.get('project', '-')}", f"- Video: {item.get('mp4', '-')}"]
            if item.get("notes"):
                lines.append(f"- What the edit did: {item['notes']}")
            if item.get("used"):
                lines += ["", *[str(line) for line in item["used"]]]
            if item.get("error"):
                lines.append(f"- Why it failed: {item['error']}")
        try:
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            pass


# ----------------------------------------------------------------------------- the dialog
class OvernightDialog(QDialog):
    """Choose the videos and their words, and the output folder; Start runs the queue."""

    def __init__(self, store: QueueStore, default_output: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit Videos Overnight")
        self.store = store
        layout = QVBoxLayout(self)
        intro = QLabel("Add the videos. Words are not needed: with none, Vidu makes a complete edit (clean voice, "
                       "cuts, captions, colour, animations, B-roll, sound). Vidu edits them one after another, saves "
                       "each project, exports each MP4 and writes REPORT.md in the output folder. Leave Cutroom "
                       "open; if the PC switches off, open this again to go on.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Video", "Words for this video (empty: the words for all)"])
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.add_button = QPushButton("Add Videos...")
        self.add_button.clicked.connect(self._choose_videos)
        self.remove_button = QPushButton("Remove")
        self.remove_button.clicked.connect(self._remove)
        row.addWidget(self.add_button)
        row.addWidget(self.remove_button)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addWidget(QLabel("Words for all the videos (optional):"))
        self.words = QPlainTextEdit()
        self.words.setPlaceholderText("Empty: a complete edit. Or add a wish, for example: no music, English captions")
        self.words.setFixedHeight(60)
        layout.addWidget(self.words)
        out_row = QHBoxLayout()
        out_row.addWidget(QLabel("Output folder:"))
        self.output = QLineEdit(store.output or default_output)
        browse = QPushButton("Choose...")
        browse.clicked.connect(self._choose_output)
        out_row.addWidget(self.output, 1)
        out_row.addWidget(browse)
        layout.addLayout(out_row)
        self.left_label = QLabel("")
        layout.addWidget(self.left_label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.start_button = buttons.addButton("Start", QDialogButtonBox.ButtonRole.AcceptRole)
        self.resume_button = buttons.addButton("Go On With the Videos Left", QDialogButtonBox.ButtonRole.ActionRole)
        self.resume_button.setVisible(bool(store.left()))
        self.resume_button.clicked.connect(self._resume)
        buttons.accepted.connect(self._start)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resumed = False
        if store.left():
            self.left_label.setText(f"{len(store.left())} video(s) are left from the last queue.")
        self.resize(820, 520)

    def add_videos(self, paths) -> None:
        for path in paths:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(str(path)))
            self.table.setItem(row, 1, QTableWidgetItem(""))

    def _choose_videos(self) -> None:
        paths, _filter = QFileDialog.getOpenFileNames(self, "Add Videos", "", VIDEO_FILTER)
        self.add_videos(paths)

    def _choose_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Output Folder", self.output.text())
        if folder:
            self.output.setText(folder)

    def _remove(self) -> None:
        for row in sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(row)

    def queue(self) -> list[tuple[str, str]]:
        """[(file, words)]: each video's own words, else the words for all."""
        common = " ".join(self.words.toPlainText().split())
        found = []
        for row in range(self.table.rowCount()):
            file = (self.table.item(row, 0).text() if self.table.item(row, 0) else "").strip()
            own = " ".join((self.table.item(row, 1).text() if self.table.item(row, 1) else "").split())
            if file:
                found.append((file, own or common))
        return found

    def _start(self) -> None:
        queue = self.queue()
        if not queue:
            self.left_label.setText("Add at least one video.")
            return
        if not self.output.text().strip():
            self.left_label.setText("Choose the output folder.")
            return
        self.store.set_queue(queue, self.output.text().strip())
        self.accept()

    def _resume(self) -> None:
        self.resumed = True
        self.accept()


def default_output_folder() -> str:
    return str(Path.home() / "Videos" / "Cutroom Overnight" / time.strftime("%Y-%m-%d"))


# ----------------------------------------------------------------------------- the "Cutroom In" folder
# Request 133 (1 Dec 2026), plan stage 2.3: he puts a video in a folder and finds the finished edit in another one -
# no words, no dialog. The videos are edited with his standing order, one after another, by the Runner above.
VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm", ".mts", ".m2ts"}
IN_LOOK_MS = 30_000             # The folder is looked at every 30 seconds.


def in_folder() -> Path:
    return Path.home() / "Videos" / "Cutroom In"


def out_folder() -> Path:
    return Path.home() / "Videos" / "Cutroom Out"


class InFolder:
    """New videos in ``folder``: a file is new when the queue does not have it, and ready when its size is the same
    at two looks (a video still being copied is left alone). The videos are never moved or changed."""

    def __init__(self, folder, store: QueueStore):
        self.folder, self.store = Path(folder), store
        self.sizes: dict[str, int] = {}

    def ready(self) -> list[Path]:
        if not self.folder.is_dir():
            return []
        found = []
        for path in sorted(self.folder.iterdir()):
            if not path.is_file() or path.suffix.lower() not in VIDEO_SUFFIXES or self.store.has(path):
                continue
            try:
                size = path.stat().st_size
            except OSError:
                continue
            key = os.path.normcase(str(path))
            if size > 0 and self.sizes.get(key) == size:
                found.append(path)
                self.sizes.pop(key, None)
            else:
                self.sizes[key] = size
        return found

    def take(self) -> list[dict]:
        """The ready videos, added to the queue with no words (the standing order) and the Out folder as their
        output."""
        return [self.store.add(path, output=out_folder()) for path in self.ready()]


__all__ = ["DONE", "FAILED", "InFolder", "OvernightDialog", "QueueStore", "Runner", "STANDING_ORDER", "WAITING",
           "default_output_folder", "export_and_check", "in_folder", "out_folder", "words_for"]
