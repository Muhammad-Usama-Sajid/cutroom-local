"""The durable job journal of Complete Edit (plan version 2, Phase C "Resumable Complete Edit"; the owner's
decisions P16, 37 and X2): after a crash Cutroom offers "Resume Complete Edit..." and runs only the stages that are
not done.

One SQLite file per data folder, <data>/journal.sqlite, with the bigger results under <data>/journal/<job>/:

  jobs     one row per Complete Edit: the project (id, name, file), the goal, the video's AI mode, the finish choice
           (Preview First / Direct Final Export), the stage list, status (running, done, failed, cancelled) and times.
  stages   one row per stage of a job (STAGES: probe, transcribe, vision, plan, check, review, apply) with its input
           hash - what the stage depends on: the media files' path, size and change time, the settings, the earlier
           stage's output hash - its output (a small result in the row itself, a bigger one in
           <data>/journal/<job>/<stage>.json), its output hash, status and times.
  windows  the transcribe stage's finished windows (media, start, end, words): a resumed job goes on from the next
           window instead of the start (transcribe_windows).

Write-ahead: a stage is written "running" before it starts and "done" (with its output) after it, each in its own
committed transaction, so a crash leaves at most one stage "running". On resume a stage whose input hash is unchanged
and whose output is still there is skipped and its output read back (run_stage); every other stage runs again. A
finished job is kept for KEEP_DAYS days, then cleaned (cleanup); Discard removes a job at once.

Privacy: nothing in the journal leaves the PC, and it holds no API key (the key stays in the provider; only the words
sent to the model are kept). The plan stage saves the model's full read prompt (RecordingProvider, PROMPT_FILE): it
may hold the transcript - the owner's own words - and the project's summary. It is kept under the data folder only,
beside the stage's other results, and goes with the job (Discard, or the cleanup of finished jobs).
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import time
from uuid import uuid4

STAGES = ("probe", "transcribe", "vision", "plan", "check", "review", "apply")
STAGE_TITLES = {"probe": "the talk's pauses", "transcribe": "the transcript", "vision": "the pictures",
                "plan": "the plan", "check": "the check", "review": "your review", "apply": "the edit"}
JOB_STATES = ("running", "done", "failed", "cancelled")
STAGE_STATES = ("waiting", "running", "done", "failed")
FINISHED = ("done", "failed", "cancelled")
KEEP_DAYS = 7
INLINE_BYTES = 4096                # A bigger output goes to <data>/journal/<job>/<stage>.json.
WINDOW_MS = 10 * 60 * 1000          # Transcription windows: a crash loses at most this much transcription work.
PROMPT_FILE = "prompt.txt"
DB_ERRORS = (OSError, sqlite3.Error, ValueError)  # What a journal call can raise.

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, project_name TEXT NOT NULL, project_path TEXT NOT NULL,
    goal TEXT NOT NULL, mode TEXT NOT NULL, finish TEXT NOT NULL, stages TEXT NOT NULL, status TEXT NOT NULL,
    started REAL NOT NULL, finished REAL, note TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS stages (
    job_id TEXT NOT NULL, name TEXT NOT NULL, position INTEGER NOT NULL, status TEXT NOT NULL,
    input_hash TEXT NOT NULL DEFAULT '', output_hash TEXT NOT NULL DEFAULT '', output TEXT,
    started REAL, finished REAL, error TEXT NOT NULL DEFAULT '', PRIMARY KEY (job_id, name));
CREATE TABLE IF NOT EXISTS windows (
    job_id TEXT NOT NULL, stage TEXT NOT NULL, media TEXT NOT NULL, start_ms INTEGER NOT NULL,
    end_ms INTEGER NOT NULL, words TEXT NOT NULL, done REAL NOT NULL,
    PRIMARY KEY (job_id, stage, media, start_ms));
"""


@dataclass(frozen=True)
class Job:
    id: str
    project_id: str
    project_name: str
    project_path: str   # "" for a project that was never saved.
    goal: str
    mode: str           # The video's AI mode: local / paid / mixed.
    finish: str         # "preview" or "export" (P12).
    stages: tuple
    status: str
    started: float
    finished: float | None
    note: str


@dataclass(frozen=True)
class StageRow:
    job_id: str
    name: str
    status: str
    input_hash: str
    output_hash: str
    has_output: bool
    started: float | None
    finished: float | None
    error: str


# ----------------------------------------------------------------------------- hashes
def hash_of(*parts) -> str:
    """One SHA-256 over any JSON-able parts (the settings a stage depends on, an earlier output hash...)."""
    text = json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def media_hash(paths) -> str:
    """The hash of media files as inputs: each path with its size and change time (a missing file counts as
    missing, so a file that comes back unchanged gives the old hash again)."""
    found = []
    for path in sorted(str(item) for item in paths):
        try:
            stat = os.stat(path)
            found.append([path, stat.st_size, stat.st_mtime_ns])
        except OSError:
            found.append([path, -1, -1])
    return hash_of("media", found)


def project_hash(project) -> str:
    """The hash of a project as a stage's input (its whole record: clips, transcripts, settings)."""
    return hash_of("project", project.to_dict())


def _now() -> float:
    return time.time()


# ----------------------------------------------------------------------------- the journal
class Journal:
    """The ledger. Every call opens its own connection (any thread may call), does one committed transaction and
    closes; the file is made on first use."""

    def __init__(self, data_dir, *, now=_now) -> None:
        self.path = Path(data_dir) / "journal.sqlite"
        self.folder = Path(data_dir) / "journal"
        self._now = now

    # ----- the file
    @contextmanager
    def _db(self):
        """One connection for one committed transaction (rolled back on an error), closed afterwards."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(self.path), timeout=10)
        try:
            connection.row_factory = sqlite3.Row
            connection.executescript(_SCHEMA)
            with connection:
                yield connection
        finally:
            connection.close()

    def job_folder(self, job_id: str) -> Path:
        if not job_id or not job_id.isalnum():
            raise ValueError("Invalid job id.")
        return self.folder / job_id

    # ----- jobs
    def start_job(self, *, project_id: str, project_name: str, project_path: str, goal: str, mode: str,
                  finish: str, stages) -> Job:
        """A new job with a waiting row per stage (each must be one of STAGES)."""
        stages = tuple(stages)
        unknown = [name for name in stages if name not in STAGES]
        if unknown or not stages:
            raise ValueError(f"Unknown stage(s): {', '.join(unknown) or '(none)'}")
        job = Job(uuid4().hex[:12], str(project_id), str(project_name)[:300], str(project_path or ""), str(goal),
                  str(mode), str(finish), stages, "running", self._now(), None, "")
        with self._db() as connection:
            connection.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                               (job.id, job.project_id, job.project_name, job.project_path, job.goal, job.mode,
                                job.finish, json.dumps(list(stages)), job.status, job.started, None, ""))
            connection.executemany("INSERT INTO stages (job_id, name, position, status) VALUES (?,?,?,?)",
                                   [(job.id, name, position, "waiting") for position, name in enumerate(stages)])
        return job

    @staticmethod
    def _job(row) -> Job:
        return Job(row["id"], row["project_id"], row["project_name"], row["project_path"], row["goal"], row["mode"],
                   row["finish"], tuple(json.loads(row["stages"])), row["status"], row["started"], row["finished"],
                   row["note"])

    def job(self, job_id: str) -> Job | None:
        with self._db() as connection:
            row = connection.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return self._job(row) if row is not None else None

    def jobs(self) -> list[Job]:
        """Every job, the newest first."""
        with self._db() as connection:
            rows = connection.execute("SELECT * FROM jobs ORDER BY started DESC, id").fetchall()
        return [self._job(row) for row in rows]

    def unfinished(self) -> list[Job]:
        """The jobs left running (a crash, a close, a failed or paused stage), the newest first."""
        return [job for job in self.jobs() if job.status == "running"]

    def finish_job(self, job_id: str, status: str = "done", note: str = "") -> None:
        if status not in FINISHED:
            raise ValueError(f"Not a finished status: {status}")
        with self._db() as connection:
            connection.execute("UPDATE jobs SET status = ?, finished = ?, note = ? WHERE id = ?",
                               (status, self._now(), str(note)[:500], job_id))

    def discard(self, job_id: str) -> None:
        """Remove a job, its stages, its windows and its folder."""
        folder = self.job_folder(job_id)
        with self._db() as connection:
            connection.execute("DELETE FROM windows WHERE job_id = ?", (job_id,))
            connection.execute("DELETE FROM stages WHERE job_id = ?", (job_id,))
            connection.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
        shutil.rmtree(folder, ignore_errors=True)

    def cleanup(self, keep_days: float = KEEP_DAYS) -> int:
        """Remove the finished jobs older than ``keep_days`` (done, failed or cancelled). Returns how many."""
        limit = self._now() - keep_days * 86400
        old = [job for job in self.jobs() if job.status in FINISHED and (job.finished or job.started) < limit]
        for job in old:
            self.discard(job.id)
        return len(old)

    # ----- stages
    @staticmethod
    def _stage(row) -> StageRow:
        return StageRow(row["job_id"], row["name"], row["status"], row["input_hash"], row["output_hash"],
                        row["output"] is not None, row["started"], row["finished"], row["error"])

    def stages(self, job_id: str) -> list[StageRow]:
        with self._db() as connection:
            rows = connection.execute("SELECT * FROM stages WHERE job_id = ? ORDER BY position", (job_id,)).fetchall()
        return [self._stage(row) for row in rows]

    def stage(self, job_id: str, name: str) -> StageRow | None:
        with self._db() as connection:
            row = connection.execute("SELECT * FROM stages WHERE job_id = ? AND name = ?", (job_id, name)).fetchone()
        return self._stage(row) if row is not None else None

    def begin_stage(self, job_id: str, name: str, input_hash: str) -> None:
        """Write-ahead: the stage is "running" with its input hash before any work. A changed input hash drops the
        stage's old output and its transcription windows (they belong to other inputs); an unchanged one keeps the
        windows, so a stage that was running at a crash goes on from where it was."""
        with self._db() as connection:
            row = connection.execute("SELECT input_hash FROM stages WHERE job_id = ? AND name = ?",
                                     (job_id, name)).fetchone()
            if row is None:
                raise ValueError(f"The job has no stage '{name}'.")
            if row["input_hash"] != input_hash:
                connection.execute("DELETE FROM windows WHERE job_id = ? AND stage = ?", (job_id, name))
                self._drop_output_file(job_id, name)
            connection.execute("UPDATE stages SET status = 'running', input_hash = ?, output = NULL, "
                               "output_hash = '', started = ?, finished = NULL, error = '' "
                               "WHERE job_id = ? AND name = ?", (input_hash, self._now(), job_id, name))

    def finish_stage(self, job_id: str, name: str, output) -> str:
        """The stage is done with ``output`` (anything JSON can hold; a big one goes to the job folder). Returns the
        output hash, which the next stage's input hash may include."""
        text = json.dumps(output, ensure_ascii=False, sort_keys=True, default=str)
        output_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        stored = text
        if len(text.encode("utf-8")) > INLINE_BYTES:
            folder = self.job_folder(job_id)
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / f"{name}.json"
            temporary = folder / f".{name}.{uuid4().hex[:8]}.tmp"
            with temporary.open("w", encoding="utf-8", newline="\n") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
            stored = json.dumps({"file": target.name})
        with self._db() as connection:
            connection.execute("UPDATE stages SET status = 'done', output = ?, output_hash = ?, finished = ?, "
                               "error = '' WHERE job_id = ? AND name = ?",
                               (stored, output_hash, self._now(), job_id, name))
        return output_hash

    def fail_stage(self, job_id: str, name: str, error: str) -> None:
        with self._db() as connection:
            connection.execute("UPDATE stages SET status = 'failed', finished = ?, error = ? "
                               "WHERE job_id = ? AND name = ?", (self._now(), str(error)[:1000], job_id, name))

    def reset_stage(self, job_id: str, name: str) -> None:
        """Back to waiting (a cancelled stage): the next run starts it again; its windows stay."""
        with self._db() as connection:
            connection.execute("UPDATE stages SET status = 'waiting', finished = NULL WHERE job_id = ? AND name = ?",
                               (job_id, name))

    def can_skip(self, job_id: str, name: str, input_hash: str) -> bool:
        """True when the stage is done, its input hash is ``input_hash`` and its output is still there."""
        row = self.stage(job_id, name)
        if row is None or row.status != "done" or row.input_hash != input_hash or not row.has_output:
            return False
        try:
            return self.output(job_id, name) is not None
        except DB_ERRORS:
            return False

    def output(self, job_id: str, name: str):
        """The stage's stored output (None when it has none or its file is gone)."""
        with self._db() as connection:
            row = connection.execute("SELECT output FROM stages WHERE job_id = ? AND name = ?",
                                     (job_id, name)).fetchone()
        if row is None or row["output"] is None:
            return None
        stored = json.loads(row["output"])
        if isinstance(stored, dict) and set(stored) == {"file"}:
            target = self.job_folder(job_id) / str(stored["file"])
            if not target.is_file():
                return None
            return json.loads(target.read_text(encoding="utf-8"))
        return stored

    def _drop_output_file(self, job_id: str, name: str) -> None:
        try:
            (self.job_folder(job_id) / f"{name}.json").unlink(missing_ok=True)
        except OSError:
            pass

    # ----- transcription windows
    def record_window(self, job_id: str, stage: str, media: str, start_ms: int, end_ms: int, words) -> None:
        with self._db() as connection:
            connection.execute("INSERT OR REPLACE INTO windows VALUES (?,?,?,?,?,?,?)",
                               (job_id, stage, str(media), int(start_ms), int(end_ms),
                                json.dumps(words, ensure_ascii=False), self._now()))

    def windows(self, job_id: str, stage: str, media: str) -> list[dict]:
        """The finished windows of ``media`` in time order: {"start_ms", "end_ms", "words"}."""
        with self._db() as connection:
            rows = connection.execute("SELECT start_ms, end_ms, words FROM windows WHERE job_id = ? AND stage = ? "
                                      "AND media = ? ORDER BY start_ms", (job_id, stage, str(media))).fetchall()
        return [{"start_ms": row["start_ms"], "end_ms": row["end_ms"], "words": json.loads(row["words"])}
                for row in rows]

    # ----- text files beside a job (the plan stage's prompt)
    def save_text(self, job_id: str, name: str, text: str, *, append: bool = False) -> Path:
        folder = self.job_folder(job_id)
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / name
        with target.open("a" if append else "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        return target

    def text(self, job_id: str, name: str) -> str:
        target = self.job_folder(job_id) / name
        return target.read_text(encoding="utf-8") if target.is_file() else ""


# ----------------------------------------------------------------------------- running stages
def run_stage(journal: Journal, job_id: str, name: str, input_hash: str, run, *, skippable: bool = True):
    """One stage through the journal: (output, skipped). Skipped when its input hash is unchanged and its output
    is still there (the output is read back); otherwise written "running", ``run()`` called, and its result written
    as the output - or the failure written and raised again. ``skippable`` False (the apply stage: it changes the
    project, so it never counts as done for a later run) always runs."""
    if skippable and journal.can_skip(job_id, name, input_hash):
        return journal.output(job_id, name), True
    journal.begin_stage(job_id, name, input_hash)
    try:
        output = run()
    except BaseException as error:
        try:  # A cancel (media_engine.RenderCancelled, by name: no engine import here) is no failure: back to waiting.
            if type(error).__name__ == "RenderCancelled" or isinstance(error, (InterruptedError, KeyboardInterrupt)):
                journal.reset_stage(job_id, name)
            else:
                journal.fail_stage(job_id, name, f"{type(error).__name__}: {error}")
        except DB_ERRORS:
            pass
        raise
    journal.finish_stage(job_id, name, output)
    return output, False


def transcribe_windows(journal: Journal, job_id: str, path, model, duration_ms: int, *, transcribe,
                       window_ms: int = WINDOW_MS, stage: str = "transcribe", cancel_event=None, progress=None,
                       **options) -> tuple[list, list]:
    """Transcribe ``path`` in windows of ``window_ms`` through ``transcribe`` (transcription.transcribe's shape:
    ``transcribe(path, model, in_ms=, duration_ms=, cancel_event=, **options)`` returning cues relative to in_ms,
    with ``left_out``), recording each finished window in the journal; a window the journal already holds is not
    transcribed again, so a resumed stage goes on from the next window. Returns (words, left_out) in source time.
    A word spoken across a window edge may be split in two (the price of resuming; the windows are long)."""
    media = str(path)
    done = {window["start_ms"]: window for window in journal.windows(job_id, stage, media)}
    total = max(1, int(duration_ms))
    edges = list(range(0, total, max(1000, int(window_ms)))) + [total]
    words, left_out = [], []
    for number, (start, end) in enumerate(zip(edges, edges[1:])):
        if progress is not None:
            progress(round(100 * number / max(1, len(edges) - 1)))
        window = done.get(start)
        if window is not None and window["end_ms"] == end:
            part, lines = window["words"], []
            if isinstance(part, dict):
                part, lines = part.get("words", []), part.get("left_out", [])
        else:
            cues = transcribe(path, model, in_ms=start, duration_ms=end - start, cancel_event=cancel_event, **options)
            part = [[int(cue[0]) + start, int(cue[1]) + start, cue[2]] for cue in cues]
            lines = [[int(line[0]) + start, int(line[1]) + start, *line[2:]] for line in getattr(cues, "left_out", [])]
            journal.record_window(job_id, stage, media, start, end, {"words": part, "left_out": lines})
        words.extend(part)
        left_out.extend(lines)
    return words, left_out


class RecordingProvider:
    """A provider whose every request (the system text and the full read prompt) is appended to the job's
    PROMPT_FILE before it is sent; the answer and everything else are the provider's own (id, model...). No key is
    in the text: the key lives in the provider's headers."""

    def __init__(self, provider, journal: Journal, job_id: str, name: str = PROMPT_FILE) -> None:
        self._provider = provider
        self._journal = journal
        self._job_id = job_id
        self._name = name

    def __getattr__(self, name):
        if name == "_provider":
            raise AttributeError(name)
        return getattr(self._provider, name)

    def complete_json(self, system, prompt, schema, **options):
        try:
            stamp = time.strftime("%Y-%m-%d %H:%M:%S")
            self._journal.save_text(self._job_id, self._name,
                                    f"=== request at {stamp} ===\n--- system ---\n{system}\n--- prompt ---\n{prompt}"
                                    "\n\n", append=True)
        except OSError:
            pass  # The prompt is a record, never a reason not to plan.
        return self._provider.complete_json(system, prompt, schema, **options)


def stage_words(stages) -> tuple[str, str]:
    """(done, still to do) of a job's stages in plain words, for the resume question."""
    done = [STAGE_TITLES.get(row.name, row.name) for row in stages if row.status == "done"]
    left = [STAGE_TITLES.get(row.name, row.name) for row in stages if row.status != "done"]
    return ", ".join(done), ", ".join(left)


__all__ = ["DB_ERRORS", "FINISHED", "INLINE_BYTES", "Job", "Journal", "KEEP_DAYS", "PROMPT_FILE",
           "RecordingProvider", "STAGES", "STAGE_TITLES", "StageRow", "WINDOW_MS", "hash_of", "media_hash",
           "project_hash", "run_stage", "stage_words", "transcribe_windows"]
