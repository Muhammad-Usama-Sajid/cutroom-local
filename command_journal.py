"""The write-ahead command journal (plan version 2, Phase C "Write-ahead command journal"; the owner's decision
37): every command goes into the journal BEFORE it runs and its result after it, so a crash loses at most the
command that was running, and the project since the last save can be rebuilt by replaying the journal.

One file per open project, <data>/journal/commands/<project id>.jsonl, one JSON object per line:

  base     the first line: where the journal starts - the saved file (its path, size and change time) or, for a
           project never saved, the whole project record - with the project's id, name and revision.
  before   written before a command runs: seq, time, the command id, its arguments, where it came from (ui, plan,
           extension:<id>...), the revision before it and the undo group it is in.
  after    written after it: seq, ok or the error, the revision after, whether it changed the project, and the
           ids the command made (a replay hands the same ids out again, so the rebuilt project is identical).
  gap      the journal lost lines (its queue was full): nothing after a gap can be replayed.

The editing thread only puts each line on a bounded queue; one background thread writes the lines in order and
fsyncs each batch, so the editor never waits for the disk. The last line of a crashed journal may be torn: the
reader drops it. On a save (or an open) the journal is truncated to a new base: the saved file plus the journal
since the save is the whole state. replay() rebuilds the project in a scratch editor through command_layer and
writes nothing; the window applies the result as one undo step (restore_checkpoint).

Privacy: no key can be a command argument (keys live in the providers); an argument value over MAX_ARG_BYTES is
replaced by its hash and a note (such a command cannot be replayed). Nothing leaves the PC. This journal is not
merged with edit_journal.py (Complete Edit's stage ledger): that one records the stages of one job, this one every
command of the open project.
"""

from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import inspect
import json
import os
from pathlib import Path
import queue
import re
import threading
import time

import command_layer
from project import plain_data

QUEUE_SIZE = 10_000                 # Lines waiting for the writer; a full queue drops lines and marks a gap.
GATHER_SECONDS = 0.05               # The writer gathers the lines of a burst this long before one fsync.
BATCH_LIMIT = 2000                  # ... or until this many lines are waiting.
MAX_ARG_BYTES = 100 * 1024          # A bigger argument value is written as its hash and a note.
MAX_BASE_BYTES = 8 * 1024 * 1024    # A project never saved is kept whole in the base line up to this size.
FORMAT = "cutroom-command-journal"
VERSION = 1
LIST_LIMIT = 12                     # Commands named in the sentence about what was not replayed.
_NAME = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
# Undo, redo and History jumps are journaled like commands but are not in the registry: replayed by method.
_HISTORY_METHODS = {command_id: method for method, (command_id, _title) in command_layer.HISTORY_ACTIONS.items()}
_RECORD_TYPES = ("Source", "Graphic", "Effect", "Project")


# ----------------------------------------------------------------------------- the ids a command makes
# project.new_id (and effects.new_effect's uuid4) are wrapped once: on the thread that runs a journaled command the
# ids made are recorded; on the thread that replays one they are handed out again in the same order. Any other
# thread, and any command not being journaled, gets a fresh id as before.
# The wrap stays only while something needs it (a journal watching an editor, a replay running): the last one to
# finish puts project.new_id and effects.uuid4 back, so a closed window leaves no wrapped id maker behind.
_IDS = threading.local()
_ORIGINAL_NEW_ID = None
_ORIGINAL_UUID4 = None
_IDS_INSTALLED = False
_ID_USERS = 0
_IDS_LOCK = threading.Lock()


def _new_id() -> str:
    feed = getattr(_IDS, "feed", None)
    if feed:
        return feed.popleft()
    original = _ORIGINAL_NEW_ID
    if original is None:  # Put back meanwhile; a copy of this wrapper taken while it was in place still works.
        import project
        original = project.new_id if project.new_id is not _new_id else (lambda: __import__("uuid").uuid4().hex)
    value = original()
    made = getattr(_IDS, "made", None)
    if made is not None:
        made.append(value)
    return value


class _Uuid:
    """Stands in for uuid4 in effects.py, which reads uuid4().hex."""
    __slots__ = ("hex",)

    def __init__(self) -> None:
        self.hex = _new_id()


def _install_ids() -> None:
    """One more user of the wrapped id makers (each call is matched by one _uninstall_ids)."""
    global _ORIGINAL_NEW_ID, _ORIGINAL_UUID4, _IDS_INSTALLED, _ID_USERS
    import effects
    import project
    with _IDS_LOCK:
        _ID_USERS += 1
        if _IDS_INSTALLED:
            return
        _ORIGINAL_NEW_ID = project.new_id
        _ORIGINAL_UUID4 = effects.uuid4
        project.new_id = _new_id
        effects.uuid4 = _Uuid
        _IDS_INSTALLED = True


def _uninstall_ids() -> None:
    """One user fewer; the last one puts project.new_id and effects.uuid4 back as they were."""
    global _ORIGINAL_NEW_ID, _ORIGINAL_UUID4, _IDS_INSTALLED, _ID_USERS
    import effects
    import project
    with _IDS_LOCK:
        if _ID_USERS == 0:
            return
        _ID_USERS -= 1
        if _ID_USERS or not _IDS_INSTALLED:
            return
        if project.new_id is _new_id:
            project.new_id = _ORIGINAL_NEW_ID
        if effects.uuid4 is _Uuid:
            effects.uuid4 = _ORIGINAL_UUID4
        _ORIGINAL_NEW_ID = _ORIGINAL_UUID4 = None
        _IDS_INSTALLED = False


def _stamp(seconds: float) -> str:
    return time.strftime("%H:%M", time.localtime(seconds))


# ----------------------------------------------------------------------------- records
@dataclass
class Base:
    """Where a journal starts: a saved file (path, size, change time) or the whole project (never saved)."""
    project_id: str
    name: str
    revision: int
    time: float
    file: str | None = None
    size: int = -1
    mtime_ns: int = -1
    project: dict | None = None
    note: str = ""


@dataclass
class Entry:
    """One command: its before line, and its after line when that was written."""
    seq: int
    time: float
    command: str
    args: dict
    source: str
    revision_before: int
    group: str = ""
    group_new: bool = False     # The first command of a new undo group (a group with the same label may follow).
    finished: bool = False      # Its after line is there.
    ok: bool = False
    error: str = ""
    revision_after: int = -1
    changed: bool = False
    ids: list = field(default_factory=list)
    big: list = field(default_factory=list)   # Arguments written as a hash (too big): not replayable.

    @property
    def replayable(self) -> bool:
        return self.finished and self.ok and self.changed


@dataclass
class Contents:
    base: Base | None
    entries: list
    note: str = ""              # "" / "torn" (the last line dropped) / "damaged" / "gap"


@dataclass(frozen=True)
class Pending:
    """A journal with commands since its base, as offered at start-up."""
    path: Path
    project_id: str
    name: str
    base_file: str | None
    count: int
    since: float
    until: float

    def offer_text(self) -> str:
        where = (f"since your last save of '{Path(self.base_file).name}'" if self.base_file
                 else "since the project was started (it was never saved)")
        plural = "command" if self.count == 1 else "commands"
        return (f"Cutroom stopped before '{self.name}' was saved. The command journal holds {self.count} {plural} "
                f"{where} (until {_stamp(self.until)}).\nReplay them? The result is one undo step; nothing is "
                "written until you save.")


@dataclass
class ReplayResult:
    base: object = None         # The Project the replay started from.
    project: object = None      # The rebuilt Project (the base when nothing could be replayed).
    replayed: list = field(default_factory=list)
    skipped: list = field(default_factory=list)   # Refused at the time, or changed nothing: nothing to replay.
    left: list = field(default_factory=list)      # Not replayed: from the stop on.
    stopped: str = ""           # The plain sentence; "" when every command was replayed.
    until: float = 0.0

    @property
    def count(self) -> int:
        return len(self.replayed)

    def left_text(self) -> str:
        """The commands not replayed, one line each (at most LIST_LIMIT), for the message."""
        lines = [f"- {_stamp(entry.time)} {entry.command}" for entry in self.left[:LIST_LIMIT]]
        if len(self.left) > LIST_LIMIT:
            lines.append(f"- ... and {len(self.left) - LIST_LIMIT} more")
        return "\n".join(lines)


# ----------------------------------------------------------------------------- the lines
def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _line(payload: dict) -> str:
    """One JSON line from a queued payload; a before line's big argument values become a hash and a note."""
    if payload.get("phase") == "before":
        args, big = {}, []
        for name, value in payload["args"].items():
            if isinstance(value, (list, tuple, dict)) or (isinstance(value, str) and len(value) * 4 > MAX_ARG_BYTES):
                text = _dumps(value)   # Only a value that could be big is measured (a scalar never is).
                size = len(text.encode("utf-8"))
                if size > MAX_ARG_BYTES:
                    args[name] = {"@too_big": {"sha256": _digest(text), "bytes": size,
                                               "note": "The value was too big for the journal; its hash is kept."}}
                    big.append(name)
                    continue
            args[name] = value
        payload = {**payload, "args": args, "big": big}
    elif payload.get("phase") == "base" and payload.get("project") is not None:
        text = _dumps(payload["project"])
        if len(text.encode("utf-8")) > MAX_BASE_BYTES:
            payload = {**payload, "project": None, "note": "The project was never saved and is too big for the "
                                                             "journal: save it to make its commands replayable."}
    return _dumps(payload) + "\n"


def journal_name(project_id: str) -> str:
    return project_id if _NAME.fullmatch(project_id) else _digest(project_id)[:32]


# ----------------------------------------------------------------------------- the journal
class CommandJournal:
    """The journal of the editor it watches (watch): one file per project under <data>/journal/commands/.
    start() begins a new base (an open, a new project, a save); the watcher appends a before line and an after
    line per outermost command; flush() waits for the writer; stop() ends it."""

    def __init__(self, data_dir, *, queue_size: int = QUEUE_SIZE, fsync: bool = True) -> None:
        self.data_dir = Path(data_dir)
        self.folder = self.data_dir / "journal" / "commands"
        self.fsync = fsync
        self.path: Path | None = None
        self._editor = None
        self._uses_ids = False  # Holds the wrapped id makers from watch() to stop().
        self._base_id: str | None = None
        self._seq = 0
        self._current: int | None = None
        self._paused = 0
        self._gap = False
        self._queue: queue.Queue = queue.Queue(maxsize=queue_size)
        self._pending = 0
        self._written = threading.Condition()
        self._thread = threading.Thread(target=self._run, name="cutroom-command-journal", daemon=True)
        self._thread.start()

    # ----- attaching
    def watch(self, editor) -> None:
        """Journal every command run on ``editor`` (the window's); a project whose id changes under it (reset)
        starts a new journal by itself at its next command."""
        if not self._uses_ids:
            _install_ids()
            self._uses_ids = True
        self._editor = editor
        command_layer.add_watcher(self._watch)

    def start(self, editor, path=None, *, entries=(), group: str = "") -> None:
        """A new base for the editor's project: the saved ``path`` (an open, a save) or the project itself when
        there is no file. ``entries`` (replayed ones) are written again after the base, as one undo group
        ``group`` when given, so the journal still equals the editor's state."""
        project = editor.project
        base = {"phase": "base", "format": FORMAT, "version": VERSION, "time": time.time(),
                "project_id": project.id, "name": project.name, "revision": editor.revision, "file": None,
                "size": -1, "mtime_ns": -1, "project": None}
        if path is not None:
            try:
                stat = os.stat(path)
                base.update(file=str(path), size=stat.st_size, mtime_ns=stat.st_mtime_ns)
            except OSError:
                path = None
        if path is None:
            base["project"] = project.to_dict()
        self.path = self.folder / f"{journal_name(project.id)}.jsonl"
        self._base_id = project.id
        self._seq = 0
        self._current = None
        self._gap = False
        self._put(("reset", self.path, base))
        for index, entry in enumerate(entries):
            self._seq += 1
            label = group or entry.group
            self._put(("line", self.path, {
                "phase": "before", "seq": self._seq, "time": entry.time, "command": entry.command,
                "args": entry.args, "source": entry.source, "revision": entry.revision_before, "group": label,
                "group_new": (index == 0) if group else entry.group_new}))
            self._put(("line", self.path, {
                "phase": "after", "seq": self._seq, "time": entry.time, "ok": entry.ok, "error": entry.error,
                "revision": entry.revision_after, "changed": entry.changed, "ids": list(entry.ids)}))

    @contextmanager
    def paused(self):
        """Commands inside are not journaled (the window applying a replay: the journal is rewritten after it)."""
        self._paused += 1
        try:
            yield self
        finally:
            self._paused -= 1

    def stop(self) -> None:
        command_layer.remove_watcher(self._watch)
        self._editor = None
        if self._uses_ids:
            self._uses_ids = False
            _uninstall_ids()
        try:
            self._queue.put(("stop", None, None), timeout=10)
        except queue.Full:
            return
        self._thread.join(timeout=15)

    def flush(self, timeout: float = 10.0) -> bool:
        """Wait until every queued line is on disk (fsynced); False when the writer did not get there in time."""
        with self._written:
            return self._written.wait_for(lambda: not self._pending, timeout)

    # ----- the watcher (the editing thread)
    def _watch(self, editor, phase: str, record) -> None:
        if editor is not self._editor or self._paused:
            return
        if phase == "before":
            if editor.project.id != self._base_id:
                self.start(editor, None)
            self._seq += 1
            self._current = self._seq
            _IDS.made = []
            self._put(("line", self.path, {
                "phase": "before", "seq": self._seq, "time": time.time(), "command": record.id,
                "args": plain_data(record.args), "source": record.source, "revision": record.revision_before,
                "group": record.group,
                "group_new": bool(record.group) and getattr(editor, "_group_step", None) is None}))
        else:
            made = getattr(_IDS, "made", None)
            _IDS.made = None
            seq, self._current = self._current, None
            if seq is None:
                return
            self._put(("line", self.path, {
                "phase": "after", "seq": seq, "time": time.time(), "ok": not record.error, "error": record.error,
                "revision": record.revision_after, "changed": record.changed, "ids": made or []}))

    def _put(self, item) -> None:
        """Queue one message without ever waiting; a full queue loses the line and the next one is preceded by a
        gap line, so a reader knows the journal stops being whole there."""
        if self._gap and item[0] == "line":
            try:
                self._queue.put_nowait(("line", item[1], {"phase": "gap", "time": time.time()}))
            except queue.Full:
                return
            self._gap = False
            with self._written:
                self._pending += 1
        with self._written:
            self._pending += 1
        try:
            self._queue.put_nowait(item)
        except queue.Full:
            with self._written:
                self._pending -= 1
            if item[0] == "line":
                self._gap = True

    # ----- the writer thread
    def _gather(self) -> list:
        """The next batch: the first waiting line, then every line that arrives within GATHER_SECONDS of it (a
        burst - an Auto Edit apply, a recipe - is one fsync, not one per line), at most BATCH_LIMIT."""
        batch = [self._queue.get()]
        deadline = time.monotonic() + GATHER_SECONDS
        while len(batch) < BATCH_LIMIT and batch[-1][0] != "stop":
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                batch.append(self._queue.get(timeout=remaining))
            except queue.Empty:
                break
        return batch

    def _run(self) -> None:
        """Writes each gathered batch and fsyncs it once. The file is opened per batch and closed after it, so no
        journal file stays open (a truncation or a discard never meets an open handle)."""
        while True:
            batch = self._gather()
            stream, stream_path, done, stop = None, None, 0, False
            for kind, path, payload in batch:
                if kind == "stop":
                    stop = True
                    break
                done += 1
                try:
                    if kind == "reset" or stream is None or stream_path != path:
                        if stream is not None:
                            self._close(stream)
                        path.parent.mkdir(parents=True, exist_ok=True)
                        stream = open(path, "w" if kind == "reset" else "a", encoding="utf-8", newline="\n")
                        stream_path = path
                    stream.write(_line(payload))
                except Exception as error:  # noqa: BLE001 - the journal must never stop the writer
                    from issue_reports import emergency
                    emergency(self.data_dir, f"[command-journal-failed] {type(error).__name__}: {error}")
            if stream is not None:
                self._close(stream)
            with self._written:
                self._pending -= done
                if not self._pending:
                    self._written.notify_all()
            if stop:
                return

    def _close(self, stream) -> None:
        try:
            stream.flush()
            if self.fsync:
                os.fsync(stream.fileno())
        except OSError as error:
            from issue_reports import emergency
            emergency(self.data_dir, f"[command-journal-failed] {type(error).__name__}: {error}")
        finally:
            stream.close()

    # ----- what is there
    def pending(self, exclude=()) -> list[Pending]:
        """Every journal with commands that can be replayed since its base, the most recent first; ``exclude``
        names project ids not to list (the open project)."""
        found = []
        if not self.folder.is_dir():
            return found
        for path in self.folder.glob("*.jsonl"):
            try:
                contents = read(path)
            except (OSError, ValueError):
                continue
            base = contents.base
            if base is None or base.project_id in exclude:
                continue
            replayable = [entry for entry in contents.entries if entry.replayable]
            if not replayable:
                continue
            found.append(Pending(path, base.project_id, base.name, base.file, len(replayable), base.time,
                                 replayable[-1].time))
        return sorted(found, key=lambda item: item.until, reverse=True)

    def discard(self, project_id: str) -> None:
        """Remove a project's journal (the owner let its commands go)."""
        try:
            (self.folder / f"{journal_name(project_id)}.jsonl").unlink(missing_ok=True)
        except OSError:
            pass


# ----------------------------------------------------------------------------- reading
def read(path) -> Contents:
    """The journal's base and entries. A torn last line (a crash while it was written) is dropped; a damaged line
    before the end or a gap line ends what can be trusted (the note says which)."""
    data = Path(path).read_bytes()
    lines = data.splitlines()
    base, entries, open_entry, note = None, [], None, ""
    for index, raw in enumerate(lines):
        if not raw.strip():
            continue
        try:
            record = json.loads(raw.decode("utf-8"))
            if not isinstance(record, dict):
                raise ValueError("not an object")
        except (ValueError, UnicodeDecodeError):
            note = "torn" if index == len(lines) - 1 and not data.endswith(b"\n") else "damaged"
            break
        phase = record.get("phase")
        if phase == "base":
            base = Base(str(record.get("project_id", "")), str(record.get("name", "")),
                        int(record.get("revision", 0)), float(record.get("time", 0)), record.get("file"),
                        int(record.get("size", -1)), int(record.get("mtime_ns", -1)), record.get("project"),
                        str(record.get("note", "")))
            entries, open_entry = [], None
        elif phase == "before":
            args = record.get("args")
            open_entry = Entry(int(record.get("seq", 0)), float(record.get("time", 0)), str(record.get("command", "")),
                               args if isinstance(args, dict) else {}, str(record.get("source", "")),
                               int(record.get("revision", 0)), str(record.get("group", "")),
                               bool(record.get("group_new", False)), big=list(record.get("big") or []))
            entries.append(open_entry)
        elif phase == "after":
            if open_entry is not None and open_entry.seq == record.get("seq"):
                open_entry.finished = True
                open_entry.ok = bool(record.get("ok"))
                open_entry.error = str(record.get("error", ""))
                open_entry.revision_after = int(record.get("revision", -1))
                open_entry.changed = bool(record.get("changed"))
                open_entry.ids = [str(item) for item in record.get("ids") or []]
            open_entry = None
        elif phase == "gap":
            note = "gap"
            break
    return Contents(base, entries, note)


# ----------------------------------------------------------------------------- replaying
def _rebuild(annotation, value):
    """A record argument (a Source, a Graphic, an Effect, a Project) back from its JSON form."""
    if not isinstance(value, dict):
        return value
    name = str(annotation).split("|")[0].strip().strip("'\"")
    if name == "Source":
        from effects import graphic_from_dict
        from project import Source
        record = dict(value)
        if isinstance(record.get("graphic"), dict):
            record["graphic"] = graphic_from_dict(record["graphic"], validate_nested=False)
        return Source(**record)
    if name == "Graphic":
        from effects import graphic_from_dict
        return graphic_from_dict(value, validate_nested=False)
    if name == "Effect":
        from effects import effect_from_dict
        return effect_from_dict(value)
    if name == "Project":
        from project import PROJECT_FORMAT, Project, SCHEMA_VERSION
        return Project.from_dict({"format": PROJECT_FORMAT, "schema_version": SCHEMA_VERSION,
                                  "timebase": "milliseconds", **value})
    return value


def _arguments(spec, editor, args: dict) -> dict:
    method = getattr(type(editor), spec.method)
    original = getattr(method, "__wrapped_command__", method)
    parameters = inspect.signature(original).parameters
    rebuilt = {}
    for name, value in args.items():
        parameter = parameters.get(name)
        annotation = parameter.annotation if parameter is not None else ""
        if isinstance(annotation, str) and annotation.split("|")[0].strip() in _RECORD_TYPES:
            value = _rebuild(annotation, value)
        elif annotation is not inspect.Parameter.empty and getattr(annotation, "__name__", "") in _RECORD_TYPES:
            value = _rebuild(annotation.__name__, value)
        rebuilt[name] = value
    return rebuilt


def _missing_media(value, depth: int = 0):
    """(name, path) of a media record in the arguments whose file is gone, else None."""
    if depth > 4:
        return None
    if isinstance(value, dict):
        path, kind = value.get("path"), value.get("media_type")
        if isinstance(path, str) and path and isinstance(kind, str) and kind != "Graphic":
            if not Path(path).is_file():
                return str(value.get("name") or Path(path).name), path
            return None
        for item in value.values():
            found = _missing_media(item, depth + 1)
            if found:
                return found
    elif isinstance(value, (list, tuple)):
        for item in value:
            found = _missing_media(item, depth + 1)
            if found:
                return found
    else:
        path, kind = getattr(value, "path", None), getattr(value, "media_type", None)
        if isinstance(path, str) and path and isinstance(kind, str) and kind != "Graphic" and not Path(path).is_file():
            return str(getattr(value, "name", "") or Path(path).name), path
    return None


def _run_entry(editor, entry: Entry) -> None:
    if entry.group and (entry.group_new or not editor._command_group):
        editor.begin_group(entry.group)
    elif not entry.group and editor._command_group:
        editor.end_group()
    _install_ids()  # The recorded ids are handed out again also when no window's journal is watching.
    _IDS.feed = deque(entry.ids)
    try:
        method = _HISTORY_METHODS.get(entry.command)
        if method is not None:
            getattr(editor, method)(**entry.args)
            return
        spec = command_layer.get(entry.command)
        command_layer.run(editor, entry.command, _arguments(spec, editor, entry.args), source_name="replay")
    finally:
        _IDS.feed = None
        _uninstall_ids()


def load_base(base: Base, project_file=None):
    """The Project a journal starts from: the saved file (checked against the size and change time the base
    recorded) or the record kept in the base line. Raises ValueError with a plain sentence."""
    from project import Project
    if base.file:
        path = Path(project_file or base.file)
        try:
            stat = path.stat()
        except OSError as error:
            raise ValueError(f"The saved file is missing: {path}") from error
        if stat.st_size != base.size or stat.st_mtime_ns != base.mtime_ns:
            raise ValueError(f"The saved file '{path.name}' changed after the journal was written "
                             f"({_stamp(base.time)}), so its commands cannot be replayed on it.")
        from project_store import load_project
        project = load_project(path)
    elif base.project is not None:
        project = Project.from_dict(base.project)
    else:
        raise ValueError(base.note or "The journal has no starting point to replay from.")
    if project.id != base.project_id:
        raise ValueError("The saved file holds another project than the journal.")
    return project


def replay(project_file, journal_path, *, contents: Contents | None = None) -> ReplayResult:
    """Rebuild the project from its saved file (or the base line) and the commands since, in a scratch editor:
    nothing is written. The replay stops, with a plain sentence, at a command that cannot be run again (a media
    file that is gone, an argument too big for the journal, a command without its result, a refusal); the
    commands from there on are listed in ``left``."""
    from project import Editor
    contents = contents or read(journal_path)
    result = ReplayResult()
    if contents.base is None:
        result.stopped = "The journal has no starting point to replay from."
        result.left = list(contents.entries)
        return result
    try:
        result.base = load_base(contents.base, project_file)
    except (OSError, ValueError) as error:
        result.stopped = str(error)
        result.left = list(contents.entries)
        return result
    result.project = result.base
    scratch = Editor(result.base)
    scratch.content_gate = None  # The files were checked when the commands ran the first time.
    entries = contents.entries
    total = len(entries)
    for index, entry in enumerate(entries):
        position = f"command {index + 1} of {total} ({entry.command}, {_stamp(entry.time)})"
        if not entry.finished:
            result.stopped = (f"The journal has no result for {position}: Cutroom may have stopped during it, "
                              "so it was not replayed.")
        elif not entry.replayable:
            result.skipped.append(entry)
            continue
        elif entry.big:
            result.stopped = f"An argument of {position} was too big for the journal, so it cannot be replayed."
        else:
            missing = _missing_media(entry.args)
            if missing:
                result.stopped = (f"The media file {missing[0]} is missing ({missing[1]}), so the replay stopped "
                                  f"before {position}.")
            else:
                try:
                    _run_entry(scratch, entry)
                except Exception as error:  # noqa: BLE001 - one plain sentence, the rest listed
                    result.stopped = f"{position} could not be replayed: {error}"
        if result.stopped:
            result.left = entries[index:]
            break
        result.replayed.append(entry)
        result.until = entry.time
    if scratch._command_group:
        scratch.end_group()
    if contents.note == "gap" and not result.stopped:
        result.stopped = "The journal lost lines after these commands (its queue was full), so it ends here."
    result.project = scratch.project
    return result


__all__ = ["BATCH_LIMIT", "Base", "CommandJournal", "Contents", "Entry", "FORMAT", "GATHER_SECONDS", "LIST_LIMIT",
           "MAX_ARG_BYTES", "MAX_BASE_BYTES", "Pending", "QUEUE_SIZE", "ReplayResult", "journal_name", "load_base",
           "read", "replay"]
