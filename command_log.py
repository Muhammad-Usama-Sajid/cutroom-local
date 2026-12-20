"""Execution log of every command and issue reports for failures (owner's Continue Build Instructions, section 9).

One JSON line per executed command in <data>/logs/commands-YYYYMMDD.jsonl: id, arguments, where it came from (ui,
auto_edit, recipe, extension, cli...), time taken, whether it changed the project (with the revisions) and any
error. A command that fails with an unexpected exception (a bug, not a refusal such as "this track is locked") also
writes an issue report with the last commands before it, so the owner can hand it to Claude Code.

The UI thread only puts the record on a queue (well under the 1 ms dispatch budget); the file writes and the issue
reports happen on one background thread. The change itself is not described here: describing it walks the whole
project, which cost the editing thread about 1 ms per command through Python's interpreter lock (measured
2026-11-06); dry runs and Auto Edit reviews describe changes when they are asked for (project_diff).
"""

from __future__ import annotations

from collections import deque
from datetime import datetime
import json
from pathlib import Path
import queue
import threading

import command_layer
from issue_reports import IssueReports, emergency

RECENT = 20      # Commands kept for "how to reproduce".
_MAX_TEXT = 300  # Characters kept from one argument in the log.


def _plain(value, depth=0):
    """JSON-safe, short form of an argument (objects become their type and id)."""
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    if isinstance(value, str):
        return value if len(value) <= _MAX_TEXT else value[:_MAX_TEXT] + "…"
    if depth > 3:
        return f"<{type(value).__name__}>"
    if isinstance(value, (list, tuple)):
        items = [_plain(item, depth + 1) for item in list(value)[:50]]
        return items + ([f"... {len(value) - 50} more"] if len(value) > 50 else [])
    if isinstance(value, dict):
        return {str(key): _plain(item, depth + 1) for key, item in list(value.items())[:50]}
    identifier = getattr(value, "id", None)
    return f"<{type(value).__name__}{' ' + str(identifier) if identifier else ''}>"


class CommandLog:
    def __init__(self, data_dir: Path | str):
        self.data_dir = Path(data_dir)
        self.folder = self.data_dir / "logs"
        self.issues = IssueReports(self.data_dir)
        self._queue: queue.SimpleQueue = queue.SimpleQueue()
        self._recent: deque = deque(maxlen=RECENT)
        # Records queued and not yet written, counted under one lock: flush() waits for the count to reach zero.
        # (An "idle" flag the writer set after finding the queue empty could be set between a listener's clear
        # and its put, so flush() said "written" with a record still unwritten.)
        self._pending = 0
        self._written = threading.Condition()
        self._thread = threading.Thread(target=self._run, name="cutroom-command-log", daemon=True)
        self._thread.start()
        command_layer.add_listener(self._listen)

    def _listen(self, record, before, after) -> None:
        # The record alone is queued: the projects before and after are never written, and holding them would pin
        # two whole projects in memory per queued record.
        with self._written:
            self._pending += 1
        self._queue.put(record)

    def _run(self) -> None:
        while True:
            record = self._queue.get()
            if record is None:
                return
            try:
                self._write(record)
            except Exception as error:  # noqa: BLE001 - logging must never stop
                emergency(self.data_dir, f"[command-log-failed] {type(error).__name__}: {error}")
            finally:
                with self._written:
                    self._pending -= 1
                    if not self._pending:
                        self._written.notify_all()

    def _write(self, record) -> None:
        entry = {"time": datetime.fromtimestamp(record.started).isoformat(timespec="milliseconds"), "command": record.id,
                 "args": _plain(record.args), "source": record.source, "group": record.group,
                 "duration_ms": round(record.duration_ms, 3), "changed": record.changed,
                 "revisions": [record.revision_before, record.revision_after], "error": record.error}
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / f"commands-{datetime.now():%Y%m%d}.jsonl"
        with open(path, "a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
        if record.error and not record.error.startswith(("ValueError", "CommandError")):
            spec = command_layer.REGISTRY.get(record.id)
            self.issues.report(
                category="command", severity="error", title=f"{record.id} failed: {record.error}", where=record.id,
                what_ran={"command": record.id, "title": spec.title if spec else "", "args": entry["args"],
                          "source": record.source, "group": record.group, "time": entry["time"]},
                what_happened={"error": record.error, "trace": record.trace[-4000:]},
                reproduce={"commands_before": list(self._recent)},
                next_step="The command was stopped; the project stayed as it was before it (every change is atomic).")
        self._recent.append({"command": record.id, "args": entry["args"], "source": record.source,
                             "error": record.error})

    def flush(self, timeout: float = 10.0) -> bool:
        """Wait until every queued command is written (tests, closing the app); False when the writer did not
        get there within ``timeout``."""
        with self._written:
            return self._written.wait_for(lambda: not self._pending, timeout)

    def stop(self) -> None:
        command_layer.remove_listener(self._listen)
        self._queue.put(None)
        self._thread.join(timeout=10)


__all__ = ["CommandLog"]
