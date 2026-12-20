"""The job queue (decisions P16 and Q21): long jobs wait in a list and run one at a time, in order.

Exports are the first kind ("export"); transcription, Auto Edit runs and recipes on files can be added later as new
kinds, because an item only carries a kind, a title and its own settings. This module has no Qt: the main window
runs the items (one active job at a time) and tells the queue what happened.

Each item is a plain dict (so it is saved as JSON as it is):
    id, kind, title, settings, status, progress (0-100), message, error, added, started, finished, interrupted.
status is one of STATES. A "paused" item waits until the owner resumes the queue; a "waiting" one runs when its
turn comes. The queue is written to <data>/queue.json after every change, so it survives a restart; an item that
was running when Cutroom closed is "waiting" again on the next start and is marked interrupted.

While items run, Windows is kept awake (KeepAwake: SetThreadExecutionState with ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
and allowed to sleep again when the queue stops. Cutroom never puts the PC to sleep and never shuts it down.
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

STATES = ("waiting", "running", "paused", "done", "failed", "cancelled")
FINISHED = ("done", "failed", "cancelled")
KINDS = ("export",)  # Later: "transcription", "auto_edit", "recipe".
WHEN_DONE = ("nothing", "close")  # Never "shut down" or "sleep" (decision Q21).
QUEUE_VERSION = 1
PROGRESS_SAVE_STEP = 5  # Progress is written to queue.json in steps of 5 %, every other change at once.

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


def set_thread_execution_state(flags: int) -> int:
    """Windows' SetThreadExecutionState (0 elsewhere or when it fails). Tests patch this function."""
    if sys.platform != "win32":
        return 0
    try:
        function = ctypes.windll.kernel32.SetThreadExecutionState
        function.argtypes = [ctypes.c_uint32]
        function.restype = ctypes.c_uint32
        return int(function(flags))
    except (AttributeError, OSError):
        return 0


class KeepAwake:
    """Keeps the PC from sleeping while the queue runs. Call hold() and release() from the same (interface) thread."""

    def __init__(self) -> None:
        self.active = False

    def hold(self) -> None:
        if not self.active:
            set_thread_execution_state(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
            self.active = True

    def release(self) -> None:
        if self.active:
            set_thread_execution_state(ES_CONTINUOUS)  # Sleep is allowed again.
            self.active = False


def _export_settings_valid(settings: dict) -> bool:
    """An export item holds the export values (with the output path) and the frozen project it renders."""
    values = settings.get("values")
    return (isinstance(values, dict) and isinstance(values.get("path"), str)
            and isinstance(settings.get("project"), dict))


_VALID_SETTINGS = {"export": _export_settings_valid}  # One check per kind in KINDS: a broken item is dropped on load.


def _now() -> float:
    return round(time.time(), 3)


class JobQueue:
    """The ordered list of jobs and its file. Every change goes through a method here, and each one saves."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else None
        self.items: list[dict] = []
        self.interrupted: list[dict] = []  # Items that were running when Cutroom closed (shown by the dialog).
        self.load_error = ""
        self._saved_progress: dict[str, int] = {}
        self.load()

    # ----- the file -----
    def load(self) -> None:
        if self.path is None or not self.path.is_file():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            items = data.get("items", []) if isinstance(data, dict) else []
        except (OSError, ValueError) as error:
            self.load_error = f"The saved queue could not be read: {error}"
            logging.getLogger("cutroom").warning(self.load_error)
            return
        changed = False
        for raw in items:
            item = self._clean(raw)
            if item is None:
                changed = True
                continue
            if item["status"] == "running":
                item.update(status="waiting", progress=0, interrupted=True, started=None,
                            message="Cutroom closed while this was running; it waits to run again.")
                self.interrupted.append(item)
                changed = True
            self.items.append(item)
        if changed:
            self.save()

    @staticmethod
    def _clean(raw) -> dict | None:
        if not isinstance(raw, dict) or not isinstance(raw.get("id"), str) or raw.get("kind") not in KINDS:
            return None
        settings = raw.get("settings")
        if not isinstance(settings, dict) or not _VALID_SETTINGS[raw["kind"]](settings):
            return None
        status = raw.get("status") if raw.get("status") in STATES else "waiting"
        progress = raw.get("progress")
        return {
            "id": raw["id"], "kind": raw["kind"], "title": str(raw.get("title", ""))[:300],
            "settings": raw["settings"], "status": status,
            "progress": int(progress) if type(progress) in (int, float) and 0 <= progress <= 100 else 0,
            "message": str(raw.get("message", ""))[:500], "error": str(raw.get("error", ""))[:500],
            "added": raw.get("added"), "started": raw.get("started"), "finished": raw.get("finished"),
            "interrupted": bool(raw.get("interrupted")),
        }

    def save(self) -> None:
        if self.path is None:
            return
        payload = json.dumps({"version": QUEUE_VERSION, "items": self.items}, ensure_ascii=False, default=str)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            descriptor, name = tempfile.mkstemp(prefix=".queue.", suffix=".tmp", dir=self.path.parent)
            temporary = Path(name)
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        except OSError:
            logging.getLogger("cutroom").exception("Could not save the job queue")
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    # ----- reading -----
    def find(self, item_id: str) -> dict | None:
        return next((item for item in self.items if item["id"] == item_id), None)

    def running(self) -> dict | None:
        return next((item for item in self.items if item["status"] == "running"), None)

    def next_waiting(self) -> dict | None:
        return next((item for item in self.items if item["status"] == "waiting"), None)

    def has(self, *statuses: str) -> bool:
        return any(item["status"] in statuses for item in self.items)

    def count(self, *statuses: str) -> int:
        return sum(item["status"] in statuses for item in self.items)

    def summary(self) -> str:
        """The status bar's words, e.g. "Queue: 2 of 5, 40 %" (the running item's place and its own progress)."""
        item = self.running()
        if item is None:
            return ""
        place = self.count(*FINISHED) + 1
        return f"Queue: {place} of {len(self.items)}, {item['progress']} %"

    # ----- changes (each one saves) -----
    def add(self, kind: str, title: str, settings: dict) -> dict:
        if kind not in KINDS:
            raise ValueError(f"Unknown job kind: {kind}")
        item = {"id": uuid4().hex, "kind": kind, "title": title, "settings": settings, "status": "waiting",
                "progress": 0, "message": "", "error": "", "added": _now(), "started": None, "finished": None,
                "interrupted": False}
        self.items.append(item)
        self.save()
        return item

    def start(self, item: dict) -> None:
        item.update(status="running", progress=0, message="", error="", started=_now(), finished=None,
                    interrupted=False)
        self._saved_progress[item["id"]] = 0
        self.save()

    def set_progress(self, item: dict, value: int) -> bool:
        """Returns True when the value changed (the window then repaints its words)."""
        value = max(0, min(100, int(value)))
        if item["status"] != "running" or value == item["progress"]:
            return False
        item["progress"] = value
        if abs(value - self._saved_progress.get(item["id"], 0)) >= PROGRESS_SAVE_STEP or value == 100:
            self._saved_progress[item["id"]] = value
            self.save()
        return True

    def finish(self, item: dict, message: str = "") -> None:
        item.update(status="done", progress=100, message=message[:500], error="", finished=_now())
        self.save()

    def fail(self, item: dict, error: str) -> None:
        item.update(status="failed", message=error[:500], error=error[:500], finished=_now())
        self.save()

    def cancel(self, item: dict, message: str = "Cancelled.") -> None:
        item.update(status="cancelled", message=message[:500], finished=_now())
        self.save()

    def remove(self, item_id: str) -> bool:
        item = self.find(item_id)
        if item is None or item["status"] == "running":
            return False
        self.items.remove(item)
        self.save()
        return True

    def move(self, item_id: str, step: int) -> bool:
        item = self.find(item_id)
        if item is None:
            return False
        index = self.items.index(item)
        target = index + step
        if not 0 <= target < len(self.items):
            return False
        self.items[index], self.items[target] = self.items[target], self.items[index]
        self.save()
        return True

    def retry(self, item_id: str) -> bool:
        item = self.find(item_id)
        if item is None or item["status"] not in ("failed", "cancelled"):
            return False
        item.update(status="waiting", progress=0, message="", error="", started=None, finished=None)
        self.save()
        return True

    def pause(self) -> int:
        """Every waiting item waits for Resume; the running one finishes. Returns how many were paused."""
        paused = 0
        for item in self.items:
            if item["status"] == "waiting":
                item["status"] = "paused"
                paused += 1
        if paused:
            self.save()
        return paused

    def resume(self) -> int:
        resumed = 0
        for item in self.items:
            if item["status"] == "paused":
                item["status"] = "waiting"
                resumed += 1
        if resumed:
            self.save()
        return resumed

    def clear_finished(self) -> int:
        before = len(self.items)
        self.items[:] = [item for item in self.items if item["status"] not in FINISHED]
        if len(self.items) != before:
            self.save()
        return before - len(self.items)
