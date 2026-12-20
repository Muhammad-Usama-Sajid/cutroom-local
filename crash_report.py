"""Crash reports (owner's decision X8, with R01 and R11): found on this PC, reviewed by the owner, never sent.

What it does:
- Capture (CrashGuard, started by main.py): faulthandler writes a native crash (Python itself dying) to
  <data>/crashes/native-<pid>.txt; sys.excepthook and threading.excepthook log every uncaught Python error to
  cutroom.log and <data>/crashes/last-error.txt, and an error in the window shows a plain message with
  "Save a Crash Report..." instead of vanishing; Qt's fatal messages go to the same files. A marker file
  (running-<pid>.json) stays behind when Cutroom does not close normally, so the next start offers the report ONCE.
  An error in a worker thread (a Python thread or a QThread) is recorded with the thread's name; a worker PROCESS
  (the job worker) that dies is recorded by its parent (record_child_crash: its exit code in words and the end of
  its output, where PYTHONFAULTHANDLER puts a native crash's stack).
- The report (collect): a short summary (app, Windows, Python, Qt and FFmpeg versions), the traceback, the native
  crash text, the last lines of cutroom.log, the settings with every secret removed, the open project's SHAPE
  (counts and track names; no media names, no paths, no transcript text), the last worker-process crash and the
  last command-journal lines as sentences (a text argument cut to its first few words, paths and secret-named
  arguments left out). Everything is built in memory from an
  allow-list: the <data>/ai folder (the encrypted keys), extension secrets, media folders, recordings and project
  files are never read. scrub() removes anything that looks like a key (sk-..., AIza..., gsk_..., the key shapes of
  every service in Settings > Connections, bearer tokens, key=value),
  e-mail addresses, the Windows user name in paths (<user>) and media file names.
- The review (CrashReportDialog): every file and its size, each one readable, before anything is written; then a
  ZIP in a folder the owner chooses, and on request a GitHub issue page opened in the browser with a short summary
  in the address (never the ZIP, never a secret). Nothing is uploaded: the owner attaches the ZIP by hand.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import faulthandler
import getpass
import json
import logging
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import threading
import time
import traceback
from urllib.parse import quote, urlencode
import zipfile

from PySide6.QtCore import QObject, QStandardPaths, Qt, QtMsgType, QUrl, Signal, qInstallMessageHandler
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLineEdit, QMessageBox,
                               QPlainTextEdit, QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout)

import proc_guard
import ui_kit

CRASH_FOLDER = "crashes"
ISSUES_URL = "https://github.com/Muhammad-Usama-Sajid/cutroom-local/issues/new"
LOG_LINES = 300
SETTINGS_FILES = ("preferences.json", "shortcuts.json")  # The allow-list; <data>/ai is never read.
BODY_LIMIT = 1800  # Characters of the issue's body in the address (browsers and GitHub cut long addresses).
_NOTIFY_GAP_S = 60.0  # A repeating error (a paint event) shows the message at most once a minute.
_LOG = logging.getLogger("cutroom")

# ----------------------------------------------------------------------------- scrubbing

_REMOVED = "<removed>"
_SECRET_PATTERNS = [
    (re.compile(r"sk-[A-Za-z0-9_\-]{8,}"), _REMOVED),
    (re.compile(r"AIza[0-9A-Za-z_\-]{10,}"), _REMOVED),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=\-]{6,}"), "Bearer " + _REMOVED),
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{10,})"), _REMOVED),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"), _REMOVED),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), _REMOVED),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]*"), _REMOVED),  # A JSON web token.
    # The key shapes of the services in Settings > Connections (connections.py; sk-ant-, sk-or-v1-, sk-proj- and
    # AIza are caught above): Groq gsk_, Replicate r8_, ElevenLabs sk_, DeepL's "<uuid>:fx" and fal's
    # "<uuid>:<secret>", Backblaze B2's application key (K00...) and key id, and the 32-64 character hex keys of
    # Deepgram, Azure Speech and older ElevenLabs keys.
    (re.compile(r"\b(?:gsk|r8|sk)_[A-Za-z0-9]{16,}"), _REMOVED),
    (re.compile(r"(?i)\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}:(?:fx\b|[0-9a-z]{16,})"),
     _REMOVED),
    (re.compile(r"\bK00\d[A-Za-z0-9+/]{27}(?![A-Za-z0-9+/])"), _REMOVED),
    (re.compile(r"\b00\d[0-9a-f]{22}\b"), _REMOVED),
    (re.compile(r"\b(?=[0-9A-Fa-f]*[A-Fa-f])(?=[0-9A-Fa-f]*\d)[0-9A-Fa-f]{32,64}\b"), _REMOVED),
    # key=value, "api_key": "...", Authorization: ..., ?token=... (the name stays, the value goes).
    (re.compile(r"(?i)\b((?:x-)?api[_\-]?key|access[_\-]?token|refresh[_\-]?token|token|secret|client[_\-]?secret|"
                r"password|passwd|pwd|authorization|key|sig|signature)(\"?'?\s*[:=]\s*\"?'?)([^\s\"',;&}]+)"),
     r"\1\2" + _REMOVED),
    # A long opaque value that mixes digits, capitals and small letters (a key without a known prefix).
    (re.compile(r"\b(?=[A-Za-z0-9+_\-]*\d)(?=[A-Za-z0-9+_\-]*[A-Z])(?=[A-Za-z0-9+_\-]*[a-z])"
                r"[A-Za-z0-9+_\-]{32,}={0,2}"), _REMOVED),
    (re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+"), "<email>"),
]
_USER_IN_PATH = re.compile(r"(?i)([A-Za-z]:[\\/]+(?:Users|Documents and Settings)[\\/]+)([^\\/:*?\"<>|\r\n]+)")
_MEDIA_NAME = re.compile(r"(?i)[^\s\"'<>|\\/:*?]+\.(mp4|mov|mkv|avi|webm|m4v|mts|wav|mp3|m4a|aac|flac|ogg|opus|wma|"
                         r"png|jpe?g|heic|tiff?|bmp|gif|webp|srt|vtt)\b")
_COMMON_NAMES = {"user", "users", "admin", "administrator", "owner", "default", "public", "guest"}
_SECRET_FIELD = re.compile(r"(?i)(^|[_\-.\s])(api[_\-]?key|apikey|key|keys|token|tokens|secret|secrets|password|passwd|"
                           r"auth|authorization|credential|credentials|cookie|cookies)($|[_\-.\s])")


def _personal_words() -> list[str]:
    words = []
    for value in (os.environ.get("USERNAME"), os.environ.get("USER"), os.environ.get("COMPUTERNAME")):
        if value:
            words.append(value)
    try:
        words.append(getpass.getuser())
    except Exception:  # noqa: BLE001 - no user name is fine
        pass
    return sorted({word for word in words if len(word) >= 3 and word.lower() not in _COMMON_NAMES}, key=len,
                  reverse=True)


def scrub(text: str) -> str:
    """The text with keys, tokens, passwords, e-mail addresses, the user's name and media file names removed."""
    text = str(text)
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    text = _USER_IN_PATH.sub(r"\1<user>", text)
    for word in _personal_words():
        text = re.sub(rf"(?i)(?<![A-Za-z0-9]){re.escape(word)}(?![A-Za-z0-9])", "<user>", text)
    return _MEDIA_NAME.sub(lambda match: f"<media>.{match.group(1).lower()}", text)


def scrub_settings(data):
    """A settings value with every field named like a secret dropped and every text scrubbed."""
    if isinstance(data, dict):
        return {scrub(str(name)): scrub_settings(value) for name, value in data.items()
                if not _SECRET_FIELD.search(str(name))}
    if isinstance(data, list):
        return [scrub_settings(value) for value in data]
    if isinstance(data, str):
        return scrub(data)
    return data


# ----------------------------------------------------------------------------- capture

def crash_folder(data_dir) -> Path:
    return Path(data_dir) / CRASH_FOLDER


def _process_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return kernel32.GetLastError() == 5  # Access denied: it exists.
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, data: dict) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(temporary, path)


def pending_crash(data_dir) -> dict | None:
    """The last run that did not close normally, when it has not been offered yet."""
    info = _read_json(crash_folder(data_dir) / "last-crash.json")
    return info if info and not info.get("offered") else None


def mark_offered(data_dir) -> None:
    path = crash_folder(data_dir) / "last-crash.json"
    info = _read_json(path)
    if info:
        info["offered"] = True
        _write_json(path, info)


def _thread_label(thread) -> str:
    """A thread's name; a Qt thread Python did not start ("Dummy-3") is named by its id instead."""
    name = str(getattr(thread, "name", "") or "")
    if not name or name.startswith("Dummy-"):
        return f"(a Qt thread, id {threading.get_ident()})"
    return name


# ----------------------------------------------------------------------------- child processes
# A worker process Cutroom starts (headless.subprocess_runner's job worker) that dies without its answer is
# recorded here by the parent: what it was, its exit code in words, and the end of its output (with
# PYTHONFAULTHANDLER=1 a native crash's stack is in it). The next crash report includes it (child-crash.txt).
CHILD_CRASH_FILE = "last-child-crash.txt"
CHILD_OUTPUT_CHARS = 6000
_EXIT_CODES = {
    0xC0000005: "an access violation (a native crash)",
    0xC00000FD: "a stack overflow (a native crash)",
    0xC0000409: "a fast fail or a stack buffer overrun (a native crash)",
    0xC0000374: "heap corruption (a native crash)",
    0xC000001D: "an illegal instruction (a native crash)",
    0xC0000094: "a division by zero (a native crash)",
    0xC0000017: "not enough memory",
    0xC000012D: "not enough memory (the paging file is full)",
    0xC0000135: "a DLL it needs was not found",
    0xC0000142: "it could not start (a DLL failed to load)",
    0xC000013A: "stopped with Ctrl+C",
    0x40010004: "stopped by Windows (its console or session closed)",
    1: "it ended with an error",
}


def exit_text(code) -> str:
    """A process's exit code in words (Windows reports a native crash as an NTSTATUS code)."""
    if code is None:
        return "still running or stopped"
    try:
        value = int(code) & 0xFFFFFFFF
    except (TypeError, ValueError):
        return "unknown"
    if value == 0:
        return "it ended normally"
    known = _EXIT_CODES.get(value)
    if known:
        return f"0x{value:08X}, {known}" if value > 0xFFFF else known
    if value >= 0xC0000000:
        return f"0x{value:08X}, a native crash"
    if int(code) < 0:  # Not Windows: killed by a signal.
        return f"stopped by signal {-int(code)}"
    return f"it ended with error code {value}"


def record_child_crash(data_dir, what: str, code, output: str = "") -> Path | None:
    """Called by the parent when a worker process it started ended without its answer: written to
    <data>/crashes/last-child-crash.txt (scrubbed when a report is made) and to the log."""
    folder = crash_folder(data_dir)
    stamp = datetime.now().isoformat(timespec="seconds")
    text = (f"{stamp} {what} ended without its answer: exit code {code} ({exit_text(code)})\n\n"
            f"The end of its output:\n{str(output or '')[-CHILD_OUTPUT_CHARS:]}")
    _LOG.error("A child process ended without its answer: %s, exit code %s (%s)", what, code, exit_text(code))
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / CHILD_CRASH_FILE
        path.write_text(text, encoding="utf-8")
        return path
    except OSError:
        return None


# ----------------------------------------------------------------------------- the command journal's last lines
# command_journal.py writes <data>/journal/commands/<project>.jsonl. A report gets the last JOURNAL_LINES lines of
# the newest journal as plain sentences: the time, the command, where it came from and whether it worked. Argument
# values are cut down: numbers and true / false stay, a text keeps its first JOURNAL_WORDS words (scrubbed), a path
# is "<path>", a list or object only its size; an argument named like a secret is left out; the base line keeps
# only the revision (no project name, no file path, no project content).
JOURNAL_FOLDER = ("journal", "commands")
JOURNAL_LINES = 40
JOURNAL_WORDS = 3
_JOURNAL_TEXT_CHARS = 40
_JOURNAL_ARGS = 12
_ID_TEXT = re.compile(r"^[0-9a-f]{32}$")
_PATH_TEXT = re.compile(r"(^[A-Za-z]:[\\/])|(^\\\\)|(^/)|([\\/].*[\\/])")


def _short_value(value) -> str:
    if value is None or isinstance(value, bool):
        return json.dumps(value)
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        if _ID_TEXT.match(value):
            return f"id {value[:8]}"
        if _PATH_TEXT.search(value):
            return "<path>"
        words = value.split()
        short = " ".join(words[:JOURNAL_WORDS])[:_JOURNAL_TEXT_CHARS]
        more = len(words) > JOURNAL_WORDS or len(short) < len(" ".join(words[:JOURNAL_WORDS]))
        return json.dumps(scrub(short) + ("..." if more else ""), ensure_ascii=False) + (
            f" ({len(value)} characters)" if more else "")
    if isinstance(value, (list, tuple)):
        return f"[{len(value)} items]"
    if isinstance(value, dict):
        return f"{{{len(value)} fields}}"
    return f"<{type(value).__name__}>"


def _journal_sentence(record: dict) -> str:
    phase = str(record.get("phase", ""))
    try:
        stamp = datetime.fromtimestamp(float(record.get("time", 0))).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError, OverflowError):
        stamp = "?"
    seq = record.get("seq", "")
    if phase == "base":
        return f"{stamp} journal starts (project revision {record.get('revision', '?')})"
    if phase == "before":
        args = record.get("args") if isinstance(record.get("args"), dict) else {}
        shown = [f"{scrub(str(name))}={_short_value(value)}" for name, value in args.items()
                 if not _SECRET_FIELD.search(str(name))][:_JOURNAL_ARGS]
        if len(args) > len(shown):
            shown.append(f"... {len(args) - len(shown)} more")
        command = scrub(str(record.get("command", "")))[:80]
        source = scrub(str(record.get("source", "")))[:40]
        return f"{stamp} #{seq} start {command} from {source or '?'}: {', '.join(shown) or 'no arguments'}"
    if phase == "after":
        if record.get("ok"):
            result = "done" + (", changed the project" if record.get("changed") else ", no change")
        else:
            result = "failed: " + scrub(str(record.get("error", "")))[:200]
        return f"{stamp} #{seq} {result} (revision {record.get('revision', '?')})"
    if phase == "gap":
        return f"{stamp} the journal lost lines here (its queue was full)"
    return f"{stamp} ({scrub(phase)[:20]} line)"


def journal_tail(data_dir, lines: int = JOURNAL_LINES) -> str:
    """The newest command journal's last ``lines`` lines as cleaned sentences ("" when there is none)."""
    folder = Path(data_dir).joinpath(*JOURNAL_FOLDER)
    try:
        journals = sorted(folder.glob("*.jsonl"), key=lambda path: path.stat().st_mtime, reverse=True)
    except OSError:
        return ""
    if not journals:
        return ""
    raw = _tail(journals[0], lines + 1)
    sentences = []
    for line in raw.splitlines()[-lines:]:
        try:
            record = json.loads(line)
        except ValueError:
            sentences.append("(a damaged or unfinished line)")
            continue
        if isinstance(record, dict):
            sentences.append(_journal_sentence(record))
    return "\n".join(sentences)


class _Relay(QObject):
    """Brings an error from any thread to the window's thread (a queued signal) before the message shows."""
    error = Signal(str)


class CrashGuard:
    """Started once by main.py; close() at a normal exit removes the marker, so only a crash leaves it behind."""

    def __init__(self, data_dir, *, notify=None):
        self.folder = crash_folder(data_dir)
        self.notify = notify
        self.pid = os.getpid()
        self.marker = self.folder / f"running-{self.pid}.json"
        self.native_path = self.folder / f"native-{self.pid}.txt"
        self.previous: dict | None = None
        self._stream = None
        self._hooks = None
        self._qt_previous = None
        self._qt_installed = False
        self._last_notice = 0.0
        self._relay = _Relay()
        self._relay.error.connect(self._notify, Qt.ConnectionType.QueuedConnection)

    # --- start and stop
    def install(self, *, qt: bool = True) -> "CrashGuard":
        self.folder.mkdir(parents=True, exist_ok=True)
        self.previous = self._find_crashed_runs()
        from version import APP_VERSION
        _write_json(self.marker, {"pid": self.pid, "started": datetime.now().isoformat(timespec="seconds"),
                                  "version": APP_VERSION})
        self._stream = open(self.native_path, "w", encoding="utf-8")
        faulthandler.enable(file=self._stream, all_threads=True)
        self._hooks = (sys.excepthook, threading.excepthook)
        sys.excepthook = self._excepthook
        threading.excepthook = self._thread_excepthook
        if qt:
            self._qt_previous = qInstallMessageHandler(self._qt_message)
            self._qt_installed = True
        return self

    def close(self) -> None:
        """A normal exit: no marker is left, so the next start offers nothing."""
        if self._hooks is not None:
            sys.excepthook, threading.excepthook = self._hooks
            self._hooks = None
        if self._qt_installed:
            qInstallMessageHandler(self._qt_previous)
            self._qt_installed = False
        if self._stream is not None:
            try:
                faulthandler.disable()
            finally:
                self._stream.close()
                self._stream = None
        self.native_path.unlink(missing_ok=True)
        self.marker.unlink(missing_ok=True)

    def _find_crashed_runs(self) -> dict | None:
        found = None
        for marker in sorted(self.folder.glob("running-*.json")):
            info = _read_json(marker)
            try:
                pid = int(info.get("pid") or marker.stem.split("-", 1)[1])
            except (TypeError, ValueError):
                pid = -1
            if pid == self.pid or _process_alive(pid):
                continue  # Another Cutroom window that is still open.
            native = self.folder / f"native-{pid}.txt"
            try:
                dump = native.read_text(encoding="utf-8", errors="replace").strip() if native.exists() else ""
            except OSError:
                dump = ""
            last = self.folder / "native-last-crash.txt"
            if dump:
                last.write_text(dump + "\n", encoding="utf-8")
            else:
                last.unlink(missing_ok=True)  # An older crash's text would describe the wrong run.
            found = {"pid": pid, "started": info.get("started", ""), "version": info.get("version", ""),
                     "found": datetime.now().isoformat(timespec="seconds"), "native": bool(dump), "offered": False}
            _write_json(self.folder / "last-crash.json", found)
            native.unlink(missing_ok=True)
            marker.unlink(missing_ok=True)
        return found

    # --- the hooks
    def record_error(self, text: str, where: str) -> None:
        try:
            stamp = datetime.now().isoformat(timespec="seconds")
            (self.folder / "last-error.txt").write_text(f"{stamp} ({where})\n{text}", encoding="utf-8")
        except OSError:
            pass
        _LOG.error("Uncaught error (%s):\n%s", where, text)

    def _excepthook(self, kind, value, trace) -> None:
        if issubclass(kind, KeyboardInterrupt) and self._hooks:
            self._hooks[0](kind, value, trace)
            return
        text = "".join(traceback.format_exception(kind, value, trace))
        # A QThread's run() that raises comes here too (PySide6 calls sys.excepthook on that thread): say which.
        current = threading.current_thread()
        where = "window" if current is threading.main_thread() else f"worker thread {_thread_label(current)}"
        self.record_error(text, where)
        if sys.__stderr__ is not None:  # A console run still prints it.
            try:
                sys.__stderr__.write(text)
            except Exception:  # noqa: BLE001
                pass
        self._relay.error.emit(text)

    def _thread_excepthook(self, args) -> None:
        if args.exc_type is SystemExit:
            return
        text = "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback))
        name = getattr(args.thread, "name", "a background thread")
        self.record_error(text, f"thread {name}")
        self._relay.error.emit(text)

    def _qt_message(self, mode, context, message) -> None:
        if mode == QtMsgType.QtFatalMsg:
            text = f"Qt fatal message: {message}"
            if self._stream is not None:
                try:
                    self._stream.write(text + "\n")
                    self._stream.flush()
                except Exception:  # noqa: BLE001 - Qt ends the process next
                    pass
            self.record_error(text, "Qt")
        elif mode == QtMsgType.QtCriticalMsg:
            _LOG.error("Qt: %s", message)
        if self._qt_previous is not None:
            self._qt_previous(mode, context, message)
        elif sys.__stderr__ is not None and mode != QtMsgType.QtDebugMsg:
            try:
                sys.__stderr__.write(f"{message}\n")
            except Exception:  # noqa: BLE001
                pass

    def _notify(self, text: str) -> None:
        now = time.monotonic()
        if self.notify is None or now - self._last_notice < _NOTIFY_GAP_S:
            return
        self._last_notice = now
        try:
            self.notify(text)
        except Exception as error:  # noqa: BLE001 - the message must never cause a second error loop
            _LOG.error("The crash message failed: %s", error)


def install(data_dir, *, notify=None, qt: bool = True) -> CrashGuard:
    return CrashGuard(data_dir, notify=notify).install(qt=qt)


# ----------------------------------------------------------------------------- the report

@dataclass
class CrashReport:
    files: list[tuple[str, bytes]] = field(default_factory=list)
    summary: dict = field(default_factory=dict)

    def names(self) -> list[str]:
        return [name for name, _data in self.files]


def ffmpeg_version() -> str:
    try:
        from media_engine import discover_tools
        ffmpeg, _ffprobe = discover_tools()
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        result = proc_guard.run([ffmpeg, "-version"], capture_output=True, text=True, timeout=10, creationflags=flags)
        first = (result.stdout or "").splitlines()
        return first[0].strip() if first else "unknown"
    except Exception as error:  # noqa: BLE001 - a missing FFmpeg is itself worth reporting
        return f"not found ({type(error).__name__})"


def system_info(*, ffmpeg: bool = True) -> dict:
    from PySide6 import __version__ as pyside_version
    from PySide6.QtCore import qVersion
    from version import APP_NAME, APP_VERSION
    release, build, _service, _kind = platform.win32_ver() if os.name == "nt" else ("", "", "", "")
    return {"app": f"{APP_NAME} {APP_VERSION}", "windows": f"{platform.system()} {release} (build {build})".strip(),
            "machine": platform.machine(), "python": platform.python_version(),
            "qt": f"Qt {qVersion()}, PySide6 {pyside_version}",
            "ffmpeg": ffmpeg_version() if ffmpeg else "not checked",
            "frozen": bool(getattr(sys, "frozen", False))}


def _tail(path: Path, lines: int) -> str:
    try:
        with open(path, "rb") as stream:
            stream.seek(0, os.SEEK_END)
            size = stream.tell()
            stream.seek(max(0, size - 512 * 1024))
            data = stream.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(data.splitlines()[-lines:])


def project_shape(project) -> dict:
    """Counts and track names only: no media names, paths, transcript text, titles or the project's name."""
    sources = list(getattr(project, "sources", []) or [])
    kinds: dict[str, int] = {}
    for source in sources:
        kinds[str(source.media_type)] = kinds.get(str(source.media_type), 0) + 1
    clips = list(getattr(project, "clips", []) or [])
    tracks = []
    for track in getattr(project, "tracks", []) or []:
        tracks.append({"name": scrub(track.name), "kind": track.kind,
                       "clips": sum(1 for clip in clips if clip.track_id == track.id),
                       "locked": bool(track.locked), "muted": bool(track.muted), "hidden": bool(track.hidden)})
    return {"width": project.width, "height": project.height, "fps": str(project.fps),
            "sequences": len(project.sequence_names), "tracks": tracks, "clips": len(clips),
            "groups": sum(1 for clip in clips if clip.is_group), "markers": len(getattr(project, "markers", []) or []),
            "media": len(sources), "media_by_kind": kinds,
            "media_with_transcript": sum(1 for source in sources if source.transcript or source.transcript_words),
            "duration_ms": max((clip.end_ms for clip in clips), default=0)}


def _headline(trace: str) -> str:
    lines = [line.strip() for line in trace.strip().splitlines() if line.strip()]
    return scrub(lines[-1])[:200] if lines else ""


def collect(data_dir, *, project=None, traceback_text: str = "", log_lines: int = LOG_LINES,
            info: dict | None = None, journal_lines: int = JOURNAL_LINES) -> CrashReport:
    """The report's files, in memory, built from the allow-list (nothing is copied from the data folder)."""
    data_dir = Path(data_dir)
    folder = crash_folder(data_dir)
    info = dict(info) if info is not None else system_info()
    if not traceback_text:
        try:
            last = folder / "last-error.txt"
            traceback_text = last.read_text(encoding="utf-8", errors="replace") if last.exists() else ""
        except OSError:
            traceback_text = ""
    crash = _read_json(folder / "last-crash.json")
    native = ""
    try:
        path = folder / "native-last-crash.txt"
        native = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
    except OSError:
        pass
    summary = {key: scrub(str(value)) for key, value in info.items()}
    summary["created"] = datetime.now().isoformat(timespec="seconds")
    summary["error"] = _headline(traceback_text) or ("Cutroom closed unexpectedly (native crash)" if native else "")
    if crash:
        summary["last_unclean_exit"] = scrub(f"{crash.get('started', '')} (version {crash.get('version', '')})")
    files: list[tuple[str, bytes]] = []

    def add(name: str, text: str) -> None:
        files.append((name, text.encode("utf-8")))

    add("README.txt", "A Cutroom Local crash report, made on this PC and reviewed before saving.\n\n"
        "In it: versions, the error, the last lines of the log, the settings without secrets, the open "
        "project's shape (counts and track names), the last commands from the command journal (their names and "
        "short argument values: at most a few words of any text), and the last crash of a worker process.\n"
        "Never in it: API keys or passwords (the <data>/ai folder is never read), recordings, media, project files, "
        "transcript text beyond a few words. Anything that looks like a key, an e-mail address or the Windows "
        "user name was replaced.\n")
    add("summary.txt", "\n".join(f"{key}: {value}" for key, value in summary.items()) + "\n")
    if traceback_text.strip():
        add("traceback.txt", scrub(traceback_text))
    if native.strip():
        add("native-crash.txt", scrub(native))
    try:
        child = folder / CHILD_CRASH_FILE
        child_text = child.read_text(encoding="utf-8", errors="replace") if child.exists() else ""
    except OSError:
        child_text = ""
    if child_text.strip():
        add("child-crash.txt", scrub(child_text))
    log = _tail(data_dir / "cutroom.log", log_lines)
    if log.strip():
        add("log-tail.txt", scrub(log) + "\n")
    journal = journal_tail(data_dir, journal_lines)
    if journal.strip():
        add("journal-tail.txt", journal + "\n")
    settings = {}
    for name in SETTINGS_FILES:
        path = data_dir / name
        if path.exists():
            data = _read_json(path)
            settings[name] = scrub_settings(data) if data else "(unreadable)"
    add("settings.json", json.dumps(settings, indent=1, ensure_ascii=False) + "\n")
    if project is not None:
        try:
            add("project-shape.json", json.dumps(project_shape(project), indent=1) + "\n")
        except Exception as error:  # noqa: BLE001 - a report is still useful without it
            add("project-shape.json", json.dumps({"error": scrub(f"{type(error).__name__}: {error}")}) + "\n")
    return CrashReport(files, summary)


def save_zip(report: CrashReport, folder) -> Path:
    """Write exactly the reviewed files into a new ZIP in ``folder``; returns its path."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"cutroom-crash-report-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    target, number = folder / f"{stem}.zip", 2
    while target.exists():
        target, number = folder / f"{stem}-{number}.zip", number + 1
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as bundle:
        for name, data in report.files:
            bundle.writestr(name, data)
    return target


def issue_url(summary: dict) -> str:
    """The GitHub "new issue" page with a short title and body in the address (no ZIP, no secret)."""
    version = scrub(str(summary.get("app", "Cutroom Local")))
    error = scrub(str(summary.get("error", "")))
    title = f"Crash: {error[:80]}" if error else f"Crash report from {version}"
    lines = ["**What happened** (please describe what you were doing):", "", "",
             "**Details from Cutroom's crash report**", ""]
    for key in ("app", "windows", "python", "qt", "ffmpeg", "error", "last_unclean_exit"):
        if summary.get(key):
            lines.append(f"- {key}: {scrub(str(summary[key]))}")
    lines += ["", "The full crash report is a ZIP saved on my PC; I will attach it here by hand after checking it."]
    body = "\n".join(lines)[:BODY_LIMIT]
    return f"{ISSUES_URL}?{urlencode({'title': scrub(title), 'body': body}, quote_via=quote)}"


def default_folder(data_dir) -> Path:
    documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
    return Path(documents) if documents and Path(documents).is_dir() else crash_folder(data_dir)


def _size_text(size: int) -> str:
    return f"{size} bytes" if size < 1024 else f"{size / 1024:.1f} KB"


class CrashReportDialog(QDialog):
    """Shows every file of the report and its size, each one readable, before the ZIP is written."""

    def __init__(self, report: CrashReport, *, data_dir, parent=None, folder=None):
        super().__init__(parent)
        self.report = report
        self.data_dir = Path(data_dir)
        self.saved: Path | None = None
        self.setWindowTitle("Save a Crash Report")
        self.resize(820, 560)
        layout = QVBoxLayout(self)
        layout.addWidget(ui_kit.section_title("What is in the crash report"))
        layout.addWidget(ui_kit.hint(
            "Nothing is sent anywhere. These files go into one ZIP on this PC, and you can read each one first. "
            "API keys, passwords, your recordings, media and project files are never included."))
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.table = QTableWidget(len(report.files), 2)
        self.table.setHorizontalHeaderLabels(["File", "Size"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        for row, (name, data) in enumerate(report.files):
            self.table.setItem(row, 0, QTableWidgetItem(name))
            self.table.setItem(row, 1, QTableWidgetItem(_size_text(len(data))))
        self.viewer = QPlainTextEdit()
        self.viewer.setReadOnly(True)
        self.viewer.setAccessibleName("The selected file's text")
        splitter.addWidget(self.table)
        splitter.addWidget(self.viewer)
        splitter.setSizes([260, 560])
        layout.addWidget(splitter, 1)
        total = sum(len(data) for _name, data in report.files)
        layout.addWidget(ui_kit.caption(f"{len(report.files)} files, {_size_text(total)} in all."))
        row = QHBoxLayout()
        self.folder_edit = QLineEdit(str(folder or default_folder(data_dir)))
        self.folder_edit.setAccessibleName("Folder for the ZIP")
        choose = QPushButton("Choose Folder...")
        choose.clicked.connect(self.choose_folder)
        row.addWidget(self.folder_edit, 1)
        row.addWidget(choose)
        layout.addLayout(row)
        layout.addWidget(ui_kit.caption(
            "Open a GitHub Issue... opens the issue page in your browser with a short summary only. Save the ZIP "
            "first and attach it to the issue by hand. The repository is private: issues there are visible only to "
            "the repository's members."))
        self.status = ui_kit.hint("")
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        self.issue_button = QPushButton("Open a GitHub Issue...")
        self.issue_button.clicked.connect(self.open_issue)
        self.save_button = QPushButton("Save ZIP")
        self.save_button.setProperty("primary", True)
        self.save_button.clicked.connect(self.save)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        buttons.addWidget(self.issue_button)
        buttons.addStretch(1)
        buttons.addWidget(close)
        buttons.addWidget(self.save_button)
        layout.addLayout(buttons)
        self.table.currentCellChanged.connect(lambda current, *_rest: self.show_file(current))
        if report.files:
            self.table.selectRow(0)
            self.show_file(0)

    def show_file(self, row: int) -> None:
        if 0 <= row < len(self.report.files):
            self.viewer.setPlainText(self.report.files[row][1].decode("utf-8", errors="replace"))

    def choose_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Folder for the crash report", self.folder_edit.text())
        if chosen:
            self.folder_edit.setText(chosen)

    def save(self) -> Path | None:
        try:
            self.saved = save_zip(self.report, self.folder_edit.text().strip() or default_folder(self.data_dir))
        except OSError as error:
            self.status.setText(f"The ZIP could not be saved: {error}. Choose another folder.")
            return None
        self.status.setText(f"Saved {self.saved}. Nothing was sent anywhere.")
        return self.saved

    def open_issue(self) -> None:
        QDesktopServices.openUrl(QUrl(issue_url(self.report.summary)))
        self.status.setText("The issue page opened in your browser. Attach the saved ZIP to it by hand.")


def show_error(parent, open_report) -> None:
    """The message for an uncaught error in the window (instead of a silent stop)."""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setWindowTitle("Something went wrong")
    box.setText("Cutroom hit an unexpected problem and stopped what it was doing.")
    box.setInformativeText("Your project is still open: save it now to be safe. A crash report helps fix the "
                           "problem; you see everything in it first, and nothing is sent anywhere.")
    save = box.addButton("Save a Crash Report...", QMessageBox.ButtonRole.AcceptRole)
    box.addButton("Close", QMessageBox.ButtonRole.RejectRole)
    box.exec()
    if box.clickedButton() is save:
        open_report()


def offer_previous_crash(parent, data_dir, open_report) -> bool:
    """Once after a run that did not close normally: offer the crash report. True when it was offered."""
    if pending_crash(data_dir) is None:
        return False
    mark_offered(data_dir)  # Once: "Not Now" is an answer too.
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Information)
    box.setWindowTitle("Cutroom closed unexpectedly")
    box.setText("Cutroom did not close normally last time.")
    box.setInformativeText("You can save a crash report to help fix it. You see everything in it first, and "
                           "nothing is sent anywhere. Help > Save a Crash Report... makes one at any time.")
    save = box.addButton("Save a Crash Report...", QMessageBox.ButtonRole.AcceptRole)
    box.addButton("Not Now", QMessageBox.ButtonRole.RejectRole)
    box.exec()
    if box.clickedButton() is save:
        open_report()
    return True


__all__ = ["CrashGuard", "CrashReport", "CrashReportDialog", "collect", "crash_folder", "exit_text", "install",
           "issue_url", "journal_tail", "mark_offered", "offer_previous_crash", "pending_crash", "project_shape",
           "record_child_crash", "save_zip", "scrub", "scrub_settings", "show_error", "system_info"]
