"""Cutroom Local's Core Editor interface; project and edit data live elsewhere."""

from collections.abc import Iterable
from copy import deepcopy
from datetime import datetime
import atexit
import hashlib
import json
import logging
import threading
from logging.handlers import RotatingFileHandler
import math
import os
from pathlib import Path
import sys
import time
import types
from uuid import uuid4
import weakref

from PySide6.QtCore import QObject, QProcess, QSize, Qt, QStandardPaths, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QDesktopServices, QKeySequence, QIcon
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QInputDialog, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QProgressBar, QPushButton,
    QScrollArea, QSizePolicy, QSlider, QSpinBox, QSplitter, QTabBar, QTableWidget, QTableWidgetItem, QToolBar,
    QToolButton,
    QTabWidget, QTextEdit, QVBoxLayout, QWidget,
)

from background_jobs import Job
from cache_ownership import PLAYBACK_NAME, cache_epoch, advance_cache_epoch, is_pinned, pinned_names, protect_paths
from auto_edit_review import DraftReviewDialog, ProtectedRangesDialog
from capabilities import inspect_capabilities
from commands import CommandManager
from effects import EFFECT_SPECS, Graphic, effect_value
from effects_panel import EffectsPanel, GraphicDialog
from export_dialog import ExportDialog
from flow_layout import FlowLayout
from canvas_tools import CanvasTools
from live_playback import LivePlayback
from live_preview import LivePreview
from frame_identity import playback_cache_key
from frame_rate import canonical_rate
from render_ranges import FrameRange, prepare_range, range_identity, trim_segments
from layer_dialogs import GroupDialog, ParentDialog
from media_bin import (
    AUDIO_EXTENSIONS, IMAGE_EXTENSIONS, LOTTIE_EXTENSIONS, VIDEO_EXTENSIONS,
    ImportIssue, ImportResult, MediaBin, MediaEntry,
)
from media_bin_view import MediaBinTable
from media_engine import (MediaError, RenderCancelled, RENDER_CACHE_VERSION, SOUND_EXPORTS, analyze_loudness, discover_tools,
                          probe_media, render_project, sequence_frame_stamp)
from planner import apply_draft_review, draft_from_source, proposal_report, propose_short, read_duration_ms, scene_changes, speech_segments
from subtitles import markers_to_sidecar, parse_sidecar, sidecar_statistics
from preview_widget import PreviewWidget, time_text
from project import Editor, Project, clone_data, normalized_path
from project_store import RecoveryStore, load_project, save_new_project, save_project
from preset_store import PresetStore
from preferences import GPU_MODES, PREVIEW_QUALITIES, Preferences, load_preferences, save_preferences
from timeline_widget import TimelineWidget
from ui_theme import color as theme_color
from timecode import TimecodeEdit
from workspace_settings import WorkspaceSettings
import command_catalog
import command_layer

# Every Editor change goes through the command layer (owner's Continue Build Instructions, section 1): registered,
# timed, recorded and logged, with behaviour unchanged.
command_catalog.install_commands()


def _file_filter(label: str, extensions: frozenset[str]) -> str:
    return f"{label} ({' '.join('*' + ext for ext in sorted(extensions))})"


MEDIA_FILE_FILTER = ";;".join((
    _file_filter("Supported media", VIDEO_EXTENSIONS | AUDIO_EXTENSIONS | IMAGE_EXTENSIONS | LOTTIE_EXTENSIONS),
    _file_filter("Video files", VIDEO_EXTENSIONS),
    _file_filter("Audio files", AUDIO_EXTENSIONS),
    _file_filter("Image files", IMAGE_EXTENSIONS),
    _file_filter("Lottie animations", LOTTIE_EXTENSIONS), "All files (*)",
))
PROJECT_FILTER = "Cutroom Local projects (*.cutroom.json);;JSON files (*.json)"
ZOOM_SLIDER_STEPS = 1000  # The zoom slider's steps, logarithmic over the timeline's MIN_ZOOM to MAX_ZOOM.
DIALOG_OPTIONS = QFileDialog.Option.DontUseNativeDialog
CACHE_LIMIT = 1024 * 1024 * 1024
_ECHO_RUNNING: set = set()  # The echo measures running (kept here so a closing window never drops a live thread).


def _stop_echo_measures() -> None:
    """At exit: the echo measures still running are cancelled and waited for (a few seconds at most)."""
    for job in list(_ECHO_RUNNING):
        job.cancel()
        job.wait(5000)


atexit.register(_stop_echo_measures)

# ----------------------------------------------------------------------------- the window's settings
# A window's settings belong to its own Editor (instance attributes: the content gate, the template, effect package,
# nasheed and skill libraries of its data folder). Code without that editor in hand - a scratch Editor made from a
# project, an AI plan's dry run, an extension - reads the same names from the Editor class, and some modules read a
# global (ai_local._FOLDER, the cache folders). An open window sets those too, as the process default; when it
# closes it puts back what was there before it (or the values of the most recent window still open). Before, a
# closed window's libraries, gate and data folder stayed for the next window, headless job or test module.
EDITOR_SETTINGS = ("content_gate", "nasheed_library", "template_store", "effect_package_store",
                   "audio_envelope_reader", "skill_store")
_NOT_SET = object()
_HOLDERS: list = []  # Weak references to the open windows holding process defaults, in the order they set them.
_BEFORE_WINDOWS: dict = {}  # (owner, name) -> its value before the first open window set it.


def _current_default(owner, name):
    return vars(owner).get(name, _NOT_SET)


def _put_default(owner, name, value) -> None:
    if value is not _NOT_SET:
        setattr(owner, name, value)
    elif name in vars(owner):
        delattr(owner, name)


def _same_default(a, b) -> bool:
    a = a.__func__ if isinstance(a, staticmethod) else a
    b = b.__func__ if isinstance(b, staticmethod) else b
    return a is b or (isinstance(a, types.MethodType) and a == b)  # A gate read back from the class and set again.


def _open_holders() -> list:
    return [window for window in (ref() for ref in _HOLDERS) if window is not None]


def hold_default(window, owner, name, value) -> None:
    """Set ``owner.name`` (the Editor class or a module) to ``value`` while ``window`` is open; release_defaults
    puts it back when the window closes."""
    key = (owner, name)
    if not any(key in holder.__dict__.get("_held_defaults", {}) for holder in _open_holders()):
        _BEFORE_WINDOWS[key] = _current_default(owner, name)
    window.__dict__.setdefault("_held_defaults", {})[key] = value
    if not any(ref() is window for ref in _HOLDERS):
        _HOLDERS.append(weakref.ref(window))
    _put_default(owner, name, value)


def release_defaults(window) -> None:
    """What ``window`` set with hold_default goes back to the value of the most recent other open window that set
    it, or to the value before the first window. A value someone else set since (a headless run, a test) stays."""
    held = window.__dict__.pop("_held_defaults", {})
    _HOLDERS[:] = [ref for ref in _HOLDERS if ref() is not None and ref() is not window]
    others = _open_holders()
    for (owner, name), value in held.items():
        later = [other.__dict__["_held_defaults"][(owner, name)] for other in others
                 if (owner, name) in other.__dict__.get("_held_defaults", {})]
        fallback = later[-1] if later else _BEFORE_WINDOWS.pop((owner, name), _NOT_SET)
        if _same_default(_current_default(owner, name), value):
            _put_default(owner, name, fallback)


class _PolicySignals(QObject):
    """Content checks of an opened project's files run on a thread; this hands the result back to the window."""
    checked = Signal(list)


class _WaveformSignals(QObject):
    """A long recording's waveform read so far (waveforms' ``partial``), handed from the worker to the window."""
    partial = Signal(str, object)  # source id, the Peaks read so far


class _UiCalls(QObject):
    """A worker thread's request to run a function on the window's thread (MainWindow._on_ui_thread)."""
    call = Signal(object)


FAST_EXPORT_FALLBACK = "The graphics chip could not encode this; exported with the processor instead."
# The picture is smaller than the graphics card's encoder takes (hardware.MIN_SIZE): the processor encodes it.
FAST_EXPORT_TOO_SMALL = ("The picture is too small for the graphics chip ({width} x {height}; it needs at least "
                         "{min_width} x {min_height}); exported with the processor instead.")
# FFmpeg stopped while it built the picture recipe (the filter graph), before any encoder ran: the processor would
# fail the same way, so the export stops at once with this message (no second, software render).
from hardware import FILTER_GRAPH_SIGNS  # noqa: E402 - one list for Export Media and Cutroom's own renders
FILTER_GRAPH_FAILED = ("The export stopped: FFmpeg could not build this video's effects (its filter graph). This is a "
                       "fault in Cutroom, not in your media or the graphics chip. Please report it with the details "
                       "below.")


def filter_graph_failed(error, encoder) -> bool:
    """Whether a failed render stopped at the filter graph and not at ``encoder`` (FFmpeg's log in the error)."""
    import hardware
    return hardware.graph_failed(error, encoder)


def export_work(snapshot, destination: Path, settings: dict, *, overwrite: bool, content_policy, encoder=None):
    """Export Media's work for a frozen snapshot: (work(cancel, progress) -> the written path, sound only). One
    function for Export Media (its job), the extensions' api.export (MainWindow.export_project, on the extension's
    own thread) and the Self-Test's extension host. ``settings`` are the Export dialog's values; ``encoder(cancel)``
    names the verified hardware H.264 encoder (None: software). The dialog's "video_encoder" (Fast export, an
    encoder this PC's test confirmed) comes first; "upload_master" ("1080" / "1440") renders with
    export_defaults.upload_master_args in software, "whatsapp" writes the files of export_defaults.whatsapp_renders
    (work.notes["parts"] lists them; the work returns the first); "true_peak_db" is the loudness pass's ceiling. A
    failed hardware encode is exported once more in software (work.notes["fallback"]). An In / Out range that cannot
    be exported is
    refused here, before anything renders, with a ValueError to show; the content policy's final check of the rendered
    picture removes a blocked file and raises the policy's sentence (a MediaError)."""
    codec = settings.get("codec", "h264")
    sound_only = codec in SOUND_EXPORTS  # Export > Format "Sound only: MP3 / M4A / WAV / FLAC".
    # A custom frame rate applies to this snapshot copy only; the editor's sequence settings and preview stay
    # untouched. A sound-only file has no picture: the dialog's size and frame rate (kept for a later video
    # export) do not reach it, and the In / Out range is counted at the sequence's own rate.
    fps = snapshot.fps if sound_only else settings.get("fps", snapshot.fps)
    snapshot.fps = canonical_rate(fps)
    frame_window = None
    if settings.get("range") == "in-out":
        # Frames are counted at the OUTPUT rate, after any custom fps.
        try:
            window = FrameRange.from_ms(snapshot, snapshot.timeline_in_ms,
                                        snapshot.timeline_out_ms or snapshot.duration_ms)
        except (ValueError, MediaError) as error:
            raise ValueError(str(error)) from error
        frame_window = (window.first, window.stop)

    loudness = {}  # The export's loudness pass (plan v2 6.3 row 6): its before / after report, for the audit's record.
    notes = {}  # "fallback": the sentence for the status line when the graphics chip failed and software exported.
    # Phase E wave 1 (combined report ranks 7, 20): the dialog's Upload master and Fast export. Neither on: the
    # render's arguments are exactly as before (the dialog's usual true_peak_db is the engine's default).
    upload = str(settings.get("upload_master") or "off") if codec == "h264" else "off"
    upload = upload if upload in ("1080", "1440", "whatsapp") else "off"
    extra = {}
    if upload in ("1080", "1440"):
        import export_defaults
        master = export_defaults.upload_master_args(settings.get("width") or snapshot.width,
                                                    settings.get("height") or snapshot.height, snapshot.fps)
        extra.update(video_args_override=master["video_args"], audio_args_override=master["audio_args"])
    peak = settings.get("true_peak_db")
    if isinstance(peak, (int, float)) and not isinstance(peak, bool) and math.isfinite(peak):
        extra["true_peak_db"] = float(peak)
    chosen = settings.get("video_encoder") if not sound_only and upload == "off" else None

    def pick_encoder(cancel):
        """The hardware encoder for this export, or None for software. The Upload master is always software; Fast
        export's encoder (one this PC's test confirmed, H.264 or H.265) comes before Preferences' H.264 one."""
        if sound_only or codec in ("prores4444", "prores422hq") or upload != "off":
            return None
        if chosen:
            picked = str(chosen)
        elif codec == "hevc" or encoder is None:
            return None
        else:
            picked = encoder(cancel)
        import hardware
        width, height = settings.get("width") or snapshot.width, settings.get("height") or snapshot.height
        if picked and not hardware.fits(picked, width, height):
            low = hardware.MIN_SIZE[picked]
            notes["fallback"] = FAST_EXPORT_TOO_SMALL.format(width=width, height=height, min_width=low[0],
                                                             min_height=low[1])
            return None
        return picked

    def whatsapp(options, progress):
        """WhatsApp groups (decision 52, R17): each file under WhatsApp's size limit, a long talk in parts, never cut
        inside protected recitation (export_defaults.whatsapp_renders); software H.264 only. Every file is checked
        by the content policy; one blocked part removes them all. Returns the first file; notes["parts"] has all."""
        import export_defaults
        renders = export_defaults.whatsapp_renders(snapshot, settings, destination)
        files = []
        try:
            for number, part in enumerate(renders, 1):
                if callable(progress) and len(renders) > 1:
                    progress(f"WhatsApp part {number} of {len(renders)}...")
                frames = FrameRange.from_ms(snapshot, part["start_ms"], part["end_ms"])
                part_options = dict(options, frame_window=(frames.first, frames.stop),
                                    video_args_override=part["video_args"], audio_args_override=part["audio_args"],
                                    overwrite=overwrite if len(renders) == 1 else False)
                files.append(render_project(snapshot, Path(part["path"]), video_encoder=None, **part_options))
        except BaseException:
            for other in files:  # Cancelled or failed: no half set of parts is left behind.
                Path(other).unlink(missing_ok=True)
            raise
        for path, part in zip(files, renders):
            verdict = content_policy.check_file(path, media_type="Video", duration_ms=part["end_ms"] - part["start_ms"])
            if verdict.status == "blocked":
                for other in files:
                    Path(other).unlink(missing_ok=True)
                raise MediaError("The export was stopped and its files removed: the content check found nude or "
                                 "sexually explicit content, which Cutroom does not export (content policy).")
        notes["parts"] = [str(path) for path in files]
        return files[0]

    def work(cancel, progress):
        if not sound_only:
            # The final content check's model loads beside the render instead of after it.
            threading.Thread(target=content_policy.warm, name="cutroom-content-warm", daemon=True).start()
        options = dict(
            cancel_event=cancel, progress=progress,
            overwrite=overwrite, quality=settings.get("quality", "High"),
            width=None if sound_only else settings.get("width"),
            height=None if sound_only else settings.get("height"),
            video_codec="h264" if sound_only else codec, frame_window=frame_window,
            picture=not sound_only, audio_codec=codec if sound_only else None,
            fast=not settings.get("reference", False),  # Fast export path unless Reference quality (request 77).
            loudness_target=settings.get("loudness_target"), loudness_report=loudness, **extra,
        )
        # EXPORTFAST (15 Nov 2026): the owner waits for this export - its FFmpeg runs at normal priority, not below
        # normal like previews (media_engine.render_project foreground).
        options["foreground"] = True
        if upload == "whatsapp":
            return whatsapp(options, progress)
        hardware_encoder = pick_encoder(cancel)
        try:
            written = render_project(snapshot, destination, video_encoder=hardware_encoder, **options)
        except RenderCancelled:
            raise
        except MediaError as error:
            if not hardware_encoder:
                raise
            if filter_graph_failed(error, hardware_encoder):
                raise MediaError(f"{FILTER_GRAPH_FAILED}\n{error}") from error
            # A driver can pass the six-frame test and still fail on a real export: once more in software.
            logging.getLogger("cutroom").warning("The hardware encoder %s failed; exporting in software: %s",
                                                 hardware_encoder, error)
            loudness.clear()
            notes["fallback"] = FAST_EXPORT_FALLBACK
            if callable(progress):
                progress("The graphics chip could not encode this; exporting with the processor...")
            written = render_project(snapshot, destination, video_encoder=None, **options)
        if written and not sound_only:
            # Content policy: a final sampled check of the rendered picture before the export is complete.
            verdict = content_policy.check_file(written, media_type="Video", duration_ms=snapshot.duration_ms)
            if verdict.status == "blocked":
                Path(written).unlink(missing_ok=True)
                raise MediaError("The export was stopped and its file removed: the content check found nude or "
                                 "sexually explicit content, which Cutroom does not export (content policy).")
        return written
    work.loudness = loudness  # Filled while the work runs; _audited_work hands it to the audit as facts["loudness"].
    work.notes = notes  # Filled while the work runs; the window adds notes["fallback"] to "Export complete".
    return work, sound_only


class MainWindow(QMainWindow):
    # Phase B vision (step 14): the background analysis starts this long after an import or an edit settles.
    VISION_DELAY_MS = 2000

    @property
    def _mode(self) -> str:
        return self.__dict__.get("_mode_value", "source")

    @_mode.setter
    def _mode(self, value: str) -> None:
        self.__dict__["_mode_value"] = value
        # Row 8: the Source In / Out row lives in the Source monitor panel now, so it no longer comes and goes here.
        # Premiere's layout (owner, 1 Dec 2026): the Program monitor's buttons are its one bar, always shown.

    @property
    def project_path(self) -> Path | None:
        return self.__dict__.get("_project_path_value")

    @project_path.setter
    def project_path(self, value) -> None:
        self.__dict__["_project_path_value"] = value
        self._wire_engines()  # Each open, save-as, new or close moves where motion graphics renders go.

    def _wire_engines(self) -> None:
        """engine.render_layer's folders (engines.py): engines.json in this window's data folder; renders go to
        "<project folder>/Cutroom Motion", or "<data folder>/motion" while the project is not saved."""
        editor, data_dir = self.__dict__.get("editor"), self.__dict__.get("data_dir")
        if editor is None or data_dir is None:
            return
        path = self.__dict__.get("_project_path_value")
        editor.engine_data_dir = data_dir
        editor.engine_folder = (Path(path).parent / "Cutroom Motion") if path else (Path(data_dir) / "motion")
        import engines
        import remotion_pieces
        engines.configure(data_dir, editor.engine_folder)  # And the private copies Vidu checks its plans on.
        remotion_pieces.configure(data_dir)  # Vidu's b1v03 pieces in Remotion, when its project is installed.

    def __init__(self, *, data_dir: Path | None = None, offer_recovery: bool = True) -> None:
        super().__init__()
        self.editor = Editor()
        self.media_bin = MediaBin()
        self.project_path: Path | None = None
        self.job: Job | None = None
        self._job_kind = ""
        self._close_when_idle = False
        self._mode = "source"
        self._preview_revision = -1
        self._prepared_window = None
        self._playhead_ms = 0
        self._loop_playback = False  # Sequence > Loop Timeline In to Out (the monitor's Loop button).
        self._selected_source = ""
        self._last_snapshot_revision = -1
        self._auto_height = 540
        self._last_export = None
        self._export_settings: dict = {}
        self._live_token = None
        self._refreshing = False
        self._command_actions = []
        self._shuttle_rate = 0
        self._workspace_defaults_applied = False
        self._composition_workspace = None
        self._waveform_job = None
        self._waveform_failed: set[str] = set()
        self._waveform_reading = ""  # The source whose waveform the job reads now (its first minutes may show).
        self._waveform_signals = _WaveformSignals(self)
        self._waveform_signals.partial.connect(self._waveform_partial)
        # Module 8 / decisions P16, Q21: the job queue (<data>/queue.json, read on first use; see job_queue.py).
        from job_queue import KeepAwake
        self._job_queue = None
        self._queue_running = False
        self._queue_item = None
        self._queue_awake = KeepAwake()  # Windows stays awake only while queued items run.
        self._queue_when_done = "nothing"  # Or "close" (close Cutroom). Never shut down or sleep the PC.
        self._queue_cancel_only_item = False  # Cancel Item (the queue goes on) or the status bar's Cancel (it stops).
        self._queue_label = None
        QTimer.singleShot(0, self._announce_job_queue)
        self._thumbnails: dict[str, str] = {}
        self._thumb_job = None
        self._thumb_failed: set[str] = set()
        self._proxy_job = None
        self._proxy_failed: set[str] = set()
        self._sequence_playheads: dict[str, int] = {}
        # Row heights of the timeline per sequence (step 16 batch 2, track headers): a view setting, not the project.
        self._sequence_track_heights: dict[str, dict[str, int]] = {}
        self._heights_sequence: str | None = None
        self._captions_stale = True  # The Captions panel refreshes when it shows (a long list costs time).
        self._transcript_stale = True  # So does the Transcript panel.
        self._closing_waveforms = False
        # Extensions' panels and background jobs (API v2 host): id -> [(panel key, dock, Window menu toggle)].
        # Set before the workspaces: the Graphics layout reads the panel keys when it arranges.
        self._extension_panels: dict[str, list] = {}
        self._extension_jobs: list = []

        configured = os.environ.get("CUTROOM_DATA_DIR")
        self.data_dir = Path(data_dir or configured or QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.AppLocalDataLocation
        )).resolve()
        self._wire_engines()  # Motion graphics engines: engines.json here, renders beside the project.
        import ai_local
        # The local model's install is this data folder's (<data>/ai, what ai_local.configure sets), until it closes.
        hold_default(self, ai_local, "_FOLDER", self.data_dir / "ai")
        # Phase E wave 1 (rank 3): a retired AI model saved in <data>/ai/settings.json is replaced once, at start-up,
        # before anything reads it; the sentences go to the status bar (model_catalog.migrate_settings_file).
        self.model_migration_messages = self._migrate_model_settings()
        if self.model_migration_messages:
            QTimer.singleShot(0, self._announce_model_migration)
        self.cache_dir = self.data_dir / "cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        import media_engine as _engine
        hold_default(self, _engine, "RASTER_CACHE_DIR", self.cache_dir / "rasters")  # Title / caption rasters reused.
        import speech_map as _speech_map
        hold_default(self, _speech_map, "CACHE_DIR", self.cache_dir / "speech")  # One speech map per recording.
        import watch_pass as _watch_pass
        hold_default(self, _watch_pass, "DATA_DIR", self.data_dir)  # The Watch pass finds the speech model here.
        import subject_isolation as _subject_isolation
        hold_default(self, _subject_isolation, "MASK_DIR", self.data_dir / "masks")  # Person masks: kept apart.
        # The motion asset library's cache (<data>/motion-assets) and the Video Map's cache and models: what
        # motion_assets.configure(data) and video_map.configure(cache_dir=, data_dir=) set, put back at close.
        import motion_assets as _motion_assets
        import video_map as _video_map
        hold_default(self, _motion_assets, "DATA_DIR", self.data_dir)
        hold_default(self, _video_map, "CACHE_DIR", self.cache_dir / "video_map")
        hold_default(self, _video_map, "DATA_DIR", self.data_dir)
        self._cache_epoch = cache_epoch(self.cache_dir)
        self._cache_pin_error = False
        self.recovery = RecoveryStore(self.data_dir / "recovery")
        self.presets = PresetStore(self.data_dir / "presets")
        self._ack_path = self.data_dir / "recovery_acknowledged.json"
        try:
            self._acknowledged = json.loads(self._ack_path.read_text(encoding="utf-8"))
            if not isinstance(self._acknowledged, dict):
                self._acknowledged = {}
            self._acknowledged = {
                key: value for key, value in self._acknowledged.items()
                if isinstance(key, str) and type(value) in (int, float) and 0 <= value < 1e20
            }
        except (OSError, ValueError):
            self._acknowledged = {}
        self._setup_logging()
        from command_log import CommandLog
        self.command_log = CommandLog(self.data_dir)  # <data>/logs/commands-*.jsonl and <data>/ISSUES
        # The write-ahead command journal (command_journal.py, decision 37): every command of the open project on
        # disk before it runs, <data>/journal/commands/<project>.jsonl; truncated at each save; replayed at start-up.
        from command_journal import CommandJournal
        self.command_journal = CommandJournal(self.data_dir)
        self.command_journal.watch(self.editor)
        # The command catalog every AI model reads, refreshed at start-up when its version changed (off the UI thread).
        threading.Thread(target=self._write_command_catalog, name="cutroom-catalog", daemon=True).start()
        self._self_test: dict | None = None  # The running Self-Test process, if any.
        # Content policy (owner's addendum r3 section 8): no nude or sexually explicit content; no setting turns it off.
        from content_policy import ContentPolicy
        self.content_policy = ContentPolicy(self.data_dir)
        self._set_editor_setting("content_gate", self.content_policy.gate)
        # Decision 63: the English Kanz ul Iman (permission recorded, text imported) for captions.translate from the
        # menu, Auto Edit or MCP, without opening Quran Verse Captions first (the dialog keeps it current after that).
        import quran_dialog
        self.editor.quran_translation_english = quran_dialog.english_translation(self.data_dir)
        # Phase B vision (step 14, docs/PHASE_B_VISION.md): the shots, frames and faces of the open project's media,
        # read in the background after an import (held while anything plays) for the critic and thumbnails.
        from vision import VisionStore
        self.vision = VisionStore(self.data_dir)
        self._vision_job = None
        self._vision_failed: set[str] = set()
        self._vision_revision = -1  # The edit's revision the last background analysis finished for.
        self._vision_armed = False  # Set by an import into the open project; another project starts unset.
        self._vision_timer = QTimer(self)
        self._vision_timer.setSingleShot(True)
        self._vision_timer.timeout.connect(self._start_vision_fill)
        # The core template library (step 11, docs/TEMPLATE_FORMAT_V2.md): the editor's template_store (and the
        # Editor class's while the window is open), so the template.* commands and extensions reach it. The window
        # runs without the module (built beside this).
        try:
            import template_format
            store = template_format.TemplateStore(self.data_dir / "templates")
            store.kit_lookup = self._template_kit  # Brand Kit roles filled when a template is inserted.
            store.seed_examples()  # A new library starts with the two built-in examples.
        except (ImportError, OSError) as error:
            logging.getLogger("cutroom").warning("Template library not available: %s", error)
            store = None
        self._set_editor_setting("template_store", store)
        # Effect packages (effect_packages.py): the installed .cutroomfx library in <data>/effect_packages; a link to
        # a clip's sound reads the timeline's waveform cache (read-only).
        import effect_packages
        effect_packages.attach(Editor)
        self._set_editor_setting("effect_package_store",
                                 effect_packages.PackageStore(self.data_dir / "effect_packages"))
        self._set_editor_setting(
            "audio_envelope_reader",
            lambda path, cache=self.cache_dir / "waveforms": __import__("waveforms").load_or_compute(cache, path))
        # Phase C skills (step 15, docs/PHASE_C_SKILLS.md sections 1 and 5): the owner's skill library in
        # <data>/skills, Cutroom's own skills (skills/ beside the app) installed on the first start and never over an
        # edited copy. skill_store() hands it to the Skills panel, the planner's context and extensions (api.skills).
        self._skill_library = None
        self._open_skills()
        self._policy_signals = _PolicySignals()
        self._policy_signals.checked.connect(self._policy_checks_done)
        self._content_checks: list[threading.Thread] = []  # Running checks of an opened project's files (close waits).
        self._content_checks_stop = threading.Event()  # Set at close: a running check stops after its current file.
        self._ui_calls = _UiCalls()  # An extension's job reads the open project on this thread (_on_ui_thread).
        self._ui_calls.call.connect(self._run_ui_call)
        # Brand Kit (owner's addendum r3 section 6; brand_kit.py, brand_kit_panel.py, brand_kit_window.py).
        from brand_kit_window import BrandKitController
        self.brand_kit = BrandKitController(self)
        # Auto Edit on commands (order of work step 9; auto_plan.py, ai_providers.py, auto_edit_window.py).
        from auto_edit_window import AutoEditController
        self.auto_edit = AutoEditController(self)
        # Vidu, the Auto Edit agent (order of work step 10, Phase A; addendum r3 sections 2.1, 2.4, 12): its rules,
        # memory, suggestions and traces (vidu_window.py); every plan runs through agent_runtime with them.
        from vidu_window import ViduController
        self.vidu = ViduController(self, learning=self.auto_edit.learning, tools=self.auto_edit.tools)
        self.resize(1320, 860)
        # Fits a 1280 x 720 laptop at 150 % scaling (about 650 px inside the window); was 720 px (found 2026-11-06).
        self.setMinimumSize(960, 600)
        self._build_actions()
        self._build_workspace()
        self._build_status()
        self._build_extension_actions()
        self.commands = CommandManager(self, self.timeline, self.data_dir / "shortcuts.json")
        for command_id, action, scope in self._command_actions:
            self.commands.register(command_id, action, scope)
        try:
            self.commands.load()
        except (OSError, ValueError) as error:
            logging.getLogger("cutroom").warning("Shortcut settings: %s", error)
        self.preferences_path = self.data_dir / "preferences.json"
        self.preferences = load_preferences(self.preferences_path)
        if self.preferences.rnnoise_model:  # The Voice denoise model the owner chose (B3b), kept between runs.
            import audio_cleanup
            try:
                audio_cleanup.set_rnnoise_model(self.preferences.rnnoise_model)
            except (OSError, ValueError):
                pass  # The file moved or was deleted: Voice denoise says again that it needs a model.
        from recent_projects import RecentProjects
        self.recent_projects = RecentProjects(self.data_dir)  # Row 4: File > Open Recent and the Home page.
        self.workspace_settings = WorkspaceSettings(self.data_dir / "workspace.json")
        # The Editing arrangement depends on the Media Bin layout preference, so read it before arranging.
        self._side_layout = self.preferences.workspace_layout == "side"
        self.workspaces.apply_default()
        self._workspace_restored = self.workspace_settings.restore(self, workspaces=self.workspaces)
        self.shuttle_timer = QTimer(self)
        self.shuttle_timer.setInterval(40)
        self.shuttle_timer.timeout.connect(self._reverse_tick)
        self.live_preview = LivePreview(self.cache_dir / "frames", self)
        self.live_preview.frameReady.connect(self._live_frame_ready)
        self.live_preview.intermediateReady.connect(self._live_frame_intermediate)
        self.live_preview.busyChanged.connect(self._live_busy_changed)
        self.live_preview.failed.connect(self._live_frame_failed)
        self.preview.framePresented.connect(self.live_preview.mark_presented)
        self.preview.player.playbackStateChanged.connect(self._transport_state_changed)
        self.live_playback = LivePlayback(self.cache_dir / "live", self)
        self.live_playback.frameReady.connect(self._live_playback_frame)
        self.live_playback.stateChanged.connect(self._live_playback_state)
        self.live_playback.ended.connect(self._live_playback_ended)
        self.live_playback.levels.connect(self.meters_panel.set_levels)  # Step 16 batch 2: the meters (row 18).
        self.live_playback.loudness.connect(self.meters_panel.set_loudness)
        self.live_playback.meters.connect(self.meters_panel.set_meters)  # B3c: M / S / I / LRA / true peak / floor.
        self.live_playback.levels.connect(self.preview.meter.set_live)  # The monitor's small meter follows too.
        self.live_playback.failed.connect(self._live_playback_failed)
        self.live_playback.status.connect(self.preview.set_badge)
        self.live_playback.slow.connect(self._live_playback_slow)
        self.live_playback.set_volume(self.preview.volume.value() / 100)
        self.preview.volume.valueChanged.connect(lambda value: self.live_playback.set_volume(value / 100))
        self.preview.playRequested.connect(self.toggle_timeline_play)
        self.preview.stopRequested.connect(self.stop_timeline_play)
        self._apply_preferences(startup=True)
        from extensions import ExtensionManager
        # Extension host (API v2, docs/EXTENSION_API_V2.md section 3): the manager calls the host methods
        # run_command, add_extension_panel, import_paths, start_background and the others defined with show_status.
        self.extensions = ExtensionManager(self.data_dir / "extensions", host=self)
        self.extensions.activate_enabled()
        QTimer.singleShot(0, self._offer_new_extensions)  # An installer's copy: trusted by the owner, or not.
        self._rebuild_extensions_menu()
        for record in self.extensions.incompatible():  # Declared versions exclude this Cutroom: not activated.
            logging.getLogger("cutroom").warning("Extension not activated: %s", record.version_error)
            self.statusBar().showMessage(f"Extension not started: {record.version_error}", 15000)
        # Auto Edit's "What's new": commands added by an update or an extension since it last looked (step 9).
        QTimer.singleShot(0, self.auto_edit.announce_new_tools)
        # (The review queue's count is shown by the Auto Edit panel when it is built - it is built when it shows.)
        self.autosave_timer = QTimer(self)
        self.autosave_timer.setInterval(60_000)
        self.autosave_timer.timeout.connect(self.autosave)
        self.autosave_timer.start()
        self.autosave_interval.valueChanged.connect(
            lambda value: self.autosave_timer.setInterval(value * 1000)
        )
        self._refresh()
        self._trim_cache()
        try:
            discover_tools()
        except MediaError as error:
            self.statusBar().showMessage(str(error))
        if offer_recovery:  # The real start (tests pass offer_recovery=False): recovery first, then the Home page.
            QTimer.singleShot(0, self._start_screens)
            QTimer.singleShot(0, self._restore_in_folder)  # 'Cutroom In' stays on once he turned it on.

    def _write_command_catalog(self) -> None:
        try:
            command_catalog.write_catalog(self.data_dir / "commands")
        except Exception as error:  # noqa: BLE001 - never blocks start-up; recorded for the fix loop
            from issue_reports import emergency
            emergency(self.data_dir, f"[catalog] {type(error).__name__}: {error}")

    # ----- Self-Test (owner's Build Addendum r3, section 1)
    def run_self_test(self) -> None:
        """Test every feature in a separate, windowless process; progress in the status bar, the report opens at the
        end. Editing goes on meanwhile and the test waits while the timeline plays."""
        if self._self_test is not None:
            self.statusBar().showMessage("The Self-Test is already running.")
            return
        process = QProcess(self)
        script = [] if getattr(sys, "frozen", False) else [str(Path(__file__).resolve().parent / "main.py")]
        pause = self.data_dir / "selftest.pause"
        pause.unlink(missing_ok=True)
        self._self_test = {"process": process, "pause": pause, "report": None, "counts": None, "last": ""}
        process.readyReadStandardOutput.connect(self._self_test_output)
        process.finished.connect(self._self_test_finished)
        process.start(sys.executable, [*script, "--self-test", "--progress-json", "--data-dir", str(self.data_dir),
                                       "--pause-file", str(pause)])
        # The Self-Test (and the FFmpeg it starts) ends with Cutroom, also when Cutroom crashes (plan v2 B1).
        import proc_guard
        proc_guard.guard_pid(process.processId())
        self.statusBar().showMessage("Self-Test started: keep working; it waits while you play the timeline.")

    def _self_test_output(self) -> None:
        state = self._self_test
        if state is None:
            return
        for line in bytes(state["process"].readAllStandardOutput()).decode("utf-8", "replace").splitlines():
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if "report" in message:
                state["report"], state["counts"] = message["report"], message.get("counts")
            elif "done" in message:
                state["last"] = message.get("text", "")
                self.statusBar().showMessage(f"Self-Test: {state['last']} ({message['done'] + 1} of "
                                             f"{max(1, message.get('total', 1))})")

    def _self_test_finished(self, _code=0, _status=None) -> None:
        state, self._self_test = self._self_test, None
        if state is None:
            return
        state["pause"].unlink(missing_ok=True)
        report = Path(state["report"]) if state["report"] else None
        if report is None:
            from issue_reports import IssueReports
            IssueReports(self.data_dir).report(
                category="self-test", title="The Self-Test process ended without a report", where="self-test process",
                what_ran={"last_step": state["last"]}, what_happened={"exit_code": _code},
                next_step="Run python self_test.py in a terminal to see where it stops.")
            self.statusBar().showMessage(f"The Self-Test stopped early (last step: {state['last'] or 'start'}). "
                                         "Help > Issue Reports has the details.")
            return
        counts = state["counts"] or {}
        self.statusBar().showMessage(f"Self-Test finished: {counts.get('passed', 0)} passed, {counts.get('failed', 0)} "
                                     f"failed, {counts.get('slow', 0)} slow. The report is open in your browser.")
        page = report.with_name("REPORT.html")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(page if page.exists() else report)))

    def _self_test_playback(self, playing: bool) -> None:
        """The Self-Test waits while the timeline plays (it reads a pause file between steps)."""
        state = self._self_test
        if state is not None:
            if playing:
                state["pause"].touch()
            else:
                state["pause"].unlink(missing_ok=True)

    def open_self_test_reports(self) -> None:
        folder = self.data_dir / "TEST_REPORTS"
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def export_last_self_test(self) -> None:
        reports = sorted((self.data_dir / "TEST_REPORTS").glob("*/report.json"))
        if not reports:
            self.statusBar().showMessage("No Self-Test report yet: run one from Help > Run Self-Test.")
            return
        import self_test
        bundle = self_test.export_zip(reports[-1].parent, self.data_dir)
        self.statusBar().showMessage(f"Saved {bundle.name}: give this one file to Claude Code.")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(bundle.parent)))

    def open_issue_reports(self) -> None:
        folder = self.data_dir / "ISSUES"
        folder.mkdir(parents=True, exist_ok=True)
        index = folder / "INDEX.md"
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(index if index.exists() else folder)))

    def show_what_cutroom_can_do(self) -> None:
        """Help > What Cutroom Can Do: a plain page made from the edit brain's knowledge cards (brain_knowledge)."""
        import brain_knowledge
        page = brain_knowledge.write_capabilities_page(self.data_dir / "HELP")
        self.statusBar().showMessage(f"Opened {page.name}: every tool, what it does and when to use it.")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(page)))

    def save_crash_report(self, traceback_text: str = "") -> None:
        """Help > Save a Crash Report... (owner's decision X8): a sanitized ZIP the owner reads before saving."""
        import crash_report
        report = crash_report.collect(self.data_dir, project=self.editor.project, traceback_text=traceback_text)
        crash_report.CrashReportDialog(report, data_dir=self.data_dir, parent=self).exec()

    def _setup_logging(self) -> None:
        logger = logging.getLogger("cutroom")
        logger.setLevel(logging.INFO)
        log_path = self.data_dir / "cutroom.log"
        self._log_handler = None
        if not any(getattr(handler, "baseFilename", None) == str(log_path) for handler in logger.handlers):
            handler = RotatingFileHandler(log_path, maxBytes=1024 * 1024, backupCount=2, encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
            logger.addHandler(handler)
            self._log_handler = handler

    def _action(self, title, callback, shortcut=None, *, scope="global") -> QAction:
        action = QAction(title, self)
        action.triggered.connect(lambda _checked=False: callback())
        if shortcut:
            action.setShortcut(shortcut)
        command_id = "_".join("".join(char if char.isalnum() else " " for char in title.lower()).split())
        self._command_actions.append((command_id, action, scope))
        return action

    def _build_actions(self) -> None:
        file_menu = self.menuBar().addMenu("File")
        self.new_action = self._action("New Project", self.new_project, QKeySequence.StandardKey.New)
        self.new_branded_action = self._action("New Project with Brand Kit...", lambda: self.brand_kit.new_project())
        self.new_branded_action.setToolTip("A new project whose captions, titles and export watermark follow a "
                                           "Brand Kit (Window > Brand Kit).")
        self.open_action = self._action("Open Project...", self.open_project, QKeySequence.StandardKey.Open)
        self.home_action = self._action("Home...", self.show_home)
        self.home_action.setToolTip("Start a new landscape, Shorts or square video, or open a recent project.")
        self.recent_menu = QMenu("Open Recent", self)
        self.recent_menu.aboutToShow.connect(self._fill_recent_menu)
        self.save_action = self._action("Save Project", self.save, QKeySequence.StandardKey.Save)
        self.save_as_action = self._action("Save Project As...", lambda: self.save(save_as=True), QKeySequence.StandardKey.SaveAs)
        self.import_action = self._action("Import Media...", self.choose_media, "Ctrl+I")
        self.export_action = self._action("Export Media (video, or sound only: MP3 / WAV)...", self.export_mp4, "Ctrl+E")
        # The toolbar shows the action as text (no icon): the long menu title was cut at the button's width.
        self.export_action.setIconText("Export Media...")
        self.export_action.setToolTip("Render the sequence to a video file, or only its sound (MP3, M4A, WAV, FLAC).")
        self.recovery_action = self._action("Recovery Snapshots...", self.show_recovery)
        self.collect_action = self._action("Collect Project...", self.collect_project_files)
        self.queue_add_action = self._action("Add Export to Render Queue...", self.queue_export)
        self.queue_action = self._action("Render Queue...", self.show_render_queue)
        self.collect_action.setToolTip("Copy the project and every media/LUT file it uses into one new folder.")
        self.archive_action = self._action("Archive Project (.zip)...", self.archive_project_zip)
        self.archive_action.setToolTip("Collect the project and every file it uses into one new .zip that opens on another PC.")
        self.restore_action = self._action("Restore Project Archive...", self.restore_project_zip)
        self.restore_action.setToolTip("Unpack a Cutroom .zip archive into a new folder and open it.")
        self.export_frame_action = self._action("Export Frame as PNG...", lambda: self.export_frame_png(False),
                                                "Ctrl+Shift+E")
        self.export_frame_alpha_action = self._action("Export Frame as PNG (transparent)...",
                                                      lambda: self.export_frame_png(True))
        self.export_frame_alpha_action.setToolTip("Areas with no layer stay transparent (for thumbnails, titles, overlays).")
        self.export_sequence_action = self._action("Export PNG Sequence (transparent)...", self.export_png_sequence)
        self.confirm_content_action = self._action("Confirm Held Media Content...", self.confirm_held_media)
        self.confirm_content_action.setToolTip("A file held by the content check (borderline score) can be used after "
                                               "you look at it and confirm it has no nudity or sexual content.")
        for action in (self.new_action, self.new_branded_action, self.open_action, self.save_action, self.save_as_action,
                       self.import_action, self.confirm_content_action, self.export_action, self.export_frame_action,
                       self.export_frame_alpha_action, self.export_sequence_action,
                       self.queue_add_action, self.queue_action,
                       self.collect_action, self.archive_action, self.restore_action, self.recovery_action):
            file_menu.addAction(action)
        file_menu.insertAction(self.new_action, self.home_action)
        # Request 133: the start screen that is the product - drop videos, get them back edited.
        self.just_edit_action = self._action("Just Edit (Drop Videos)...", self.show_just_edit, "Ctrl+Shift+J")
        self.just_edit_action.setToolTip("Drop videos; Cutroom edits them completely, with no words needed.")
        file_menu.insertAction(self.home_action, self.just_edit_action)
        file_menu.insertMenu(self.save_action, self.recent_menu)
        file_menu.insertAction(self.confirm_content_action, self._action(  # Plan v2 Phase C "Interchange import".
            "Import Timeline (OTIO, XML, FCPXML, EDL, auto-editor)...", self.import_timeline_dialog))
        file_menu.addSeparator()
        file_menu.addAction(self._action("Exit", self.close))
        edit_menu = self.menuBar().addMenu("Edit")
        self.undo_action = self._action("Undo", lambda: self._edit(self.editor.undo), QKeySequence.StandardKey.Undo, scope="timeline")
        self.redo_action = self._action("Redo", lambda: self._edit(self.editor.redo), QKeySequence.StandardKey.Redo, scope="timeline")
        self.split_action = self._action("Split at Playhead", self.split_selected, "Ctrl+B", scope="timeline")
        self.delete_action = self._action("Delete Clip", lambda: self.delete_selected(False), "Delete", scope="timeline")
        self.ripple_action = self._action("Ripple Delete", lambda: self.delete_selected(True), "Shift+Delete", scope="timeline")
        self.copy_clips_action = self._action("Copy Clips", self.copy_selected_clips, QKeySequence.StandardKey.Copy, scope="timeline")
        self.cut_clips_action = self._action("Cut Clips", self.cut_selected_clips, QKeySequence.StandardKey.Cut, scope="timeline")
        self.paste_clips_action = self._action("Paste Clips at Playhead", self.paste_clips, QKeySequence.StandardKey.Paste, scope="timeline")
        self.duplicate_action = self._action("Duplicate Clips", self.duplicate_selected_clips, "Ctrl+Shift+D", scope="timeline")
        self._clip_clipboard: list[dict] = []
        for action in (self.undo_action, self.redo_action, self.split_action, self.delete_action, self.ripple_action):
            edit_menu.addAction(action)
        edit_menu.addSeparator()
        for action in (self.copy_clips_action, self.cut_clips_action, self.paste_clips_action, self.duplicate_action):
            edit_menu.addAction(action)
        edit_menu.addSeparator()  # Phase E wave 3 batch M (voice_generate.py): a paid Gemini voice, "$" in the tip.
        edit_menu.addAction(self._action("Generate Voice-over...", self.generate_voice_over))
        edit_menu.addAction(self._action("Record Voice-over...", self.record_voice_over))  # R44: voice_record.py
        sequence_menu = self.menuBar().addMenu("Sequence")
        sequence_menu.addAction(self._action("Sequence Settings...", self.sequence_settings))
        sequence_menu.addAction(self._action("Analyze Audio Levels...", self.analyze_audio_levels))
        sequence_menu.addAction(self._action("Normalize Loudness...", self.normalize_loudness))
        sequence_menu.addAction(self._action("Audio Ducking...", self.audio_ducking))
        sequence_menu.addSeparator()
        sequence_menu.addAction(self._action("Export Captions as SRT...", lambda: self.export_sidecar("srt")))
        sequence_menu.addAction(self._action("Export Captions as WebVTT...", lambda: self.export_sidecar("vtt")))
        sequence_menu.addAction(self._action("Export Captions as ASS (styled subtitles)...", lambda: self.export_sidecar("ass")))
        sequence_menu.addAction(self._action("Export EDL (CMX 3600)...", self.export_edl))
        sequence_menu.addAction(self._action("Export OpenTimelineIO (.otio)...", self.export_otio))
        sequence_menu.addAction(self._action("Export XML for Premiere / Resolve (FCP 7 XML)...", self.export_xml))
        sequence_menu.addAction(self._action("Export Audio Stems (WAV per track)...", self.export_stems))
        sequence_menu.addAction(self._action("Audio Mixer...", self.show_audio_mixer))
        sequence_menu.addAction(self._action("Import Captions from Sidecar...", self.import_sidecar))
        sequence_menu.addAction(self._action("Transcribe Media Offline (Whisper)...", self.transcribe_dialog))
        sequence_menu.addAction(self._action("Clear Preview Cache", self.clear_cache))
        sequence_menu.addAction(self._action("Clear Unused Person Masks...", self.clear_unused_masks))
        sequence_menu.addAction(self._action("Create Preview Proxies (heavy video)...", self.create_proxies))
        sequence_menu.addAction(self._action("Zoom to Fit Sequence", lambda: self.timeline.zoom_to_fit(), "\\", scope="timeline"))
        sequence_menu.addSeparator()
        for text, callback in (("Create Visual Layer Group…", self.create_visual_group),
                               ("Set Visual Layer Parent…", self.set_visual_parent),
                               ("Ungroup (Keep Local Animation)", self.ungroup_selected),
                               ("Raise Target Track Layer", lambda: self._edit(lambda: self.editor.move_track_order(self.track_combo.currentData(), 1))),
                               ("Lower Target Track Layer", lambda: self._edit(lambda: self.editor.move_track_order(self.track_combo.currentData(), -1)))):
            sequence_menu.addAction(self._action(text, callback, scope="timeline"))
        self._range_actions: dict[str, QAction] = {}
        for title, callback, key in (("Mark Timeline In", lambda: self.mark_timeline_range(True), "I"),
                                     ("Mark Timeline Out", lambda: self.mark_timeline_range(False), "O"),
                                     ("Clear Timeline Range", lambda: self._edit(lambda: self.editor.set_timeline_range()), "Alt+X"),
                                     ("Lift Timeline Range (leave gap)", lambda: self._edit(self.editor.lift_range), ";"),
                                     ("Extract Timeline Range (close gap)", lambda: self._edit(self.editor.extract_range), "'"),
                                     ("Render Selected Range", lambda: self.prepare_selected_range(autoplay=True), "Ctrl+Shift+R")):
            action = self._action(title, callback, key, scope="timeline")
            self._range_actions[title] = action  # The monitor's buttons reuse Mark In / Out, Lift and Extract.
            sequence_menu.addAction(action)
        # Step 16 (UI_GAP_LIST rows 7 and 10, docs/STEP16_DAILY_TOOLS.md): keys for cutting talks, the marks and the
        # loop. The Program monitor's button row reuses these actions.
        sequence_menu.addSeparator()
        self.trim_start_action = self._action("Ripple Trim Start to Playhead",
                                              lambda: self.ripple_trim_to_playhead("start"), "Q", scope="timeline")
        self.trim_end_action = self._action("Ripple Trim End to Playhead",
                                            lambda: self.ripple_trim_to_playhead("end"), "W", scope="timeline")
        self.cut_all_action = self._action("Cut All Tracks at Playhead", self.cut_all_at_playhead, "Ctrl+Shift+K",
                                           scope="timeline")
        self.close_gap_action = self._action("Close Gap", self.close_gap, scope="timeline")
        self.close_gaps_action = self._action("Close All Gaps", self.close_all_gaps, scope="timeline")
        for action, tip in (
                (self.trim_start_action, "Remove from the cut before the playhead to the playhead; everything after "
                                         "moves left (Q)."),
                (self.trim_end_action, "Remove from the playhead to the next cut; everything after moves left (W)."),
                (self.cut_all_action, "Cut every clip under the playhead on the unlocked, visible tracks "
                                      "(Ctrl+Shift+K)."),
                (self.close_gap_action, "Close the gap you clicked on the timeline (or the target track's gap at "
                                        "the playhead); the clips after it move left."),
                (self.close_gaps_action, "Remove every empty stretch where all tracks are empty, in one step.")):
            action.setToolTip(tip)
            sequence_menu.addAction(action)
        sequence_menu.addSeparator()
        self.add_marker_now_action = self._action("Add Marker at Playhead", self.add_marker_at_playhead, "M",
                                                  scope="playback")
        # Row 25: Shift+M / Ctrl+Shift+M move the playhead to the next / previous marker.
        self.next_marker_action = self._action("Go to Next Marker", lambda: self.go_to_marker(True), "Shift+M",
                                               scope="playback")
        self.previous_marker_action = self._action("Go to Previous Marker", lambda: self.go_to_marker(False),
                                                   "Ctrl+Shift+M", scope="playback")
        self.next_marker_action.setToolTip("Move the playhead to the next marker (Shift+M).")
        self.previous_marker_action.setToolTip("Move the playhead to the previous marker (Ctrl+Shift+M).")
        self.go_to_in_action = self._action("Go to Timeline In", lambda: self.go_to_timeline_mark(True), "Shift+I",
                                            scope="playback")
        self.go_to_out_action = self._action("Go to Timeline Out", lambda: self.go_to_timeline_mark(False),
                                             "Shift+O", scope="playback")
        self.loop_action = self._action("Loop Timeline In to Out",
                                        lambda: self.set_loop_playback(self.loop_action.isChecked()), scope="playback")
        self.loop_action.setCheckable(True)
        for action in (self.add_marker_now_action, self.next_marker_action, self.previous_marker_action,
                       self.go_to_in_action, self.go_to_out_action, self.loop_action):
            sequence_menu.addAction(action)
        # Premiere's layout (owner, 1 Dec 2026): the timeline's and the monitor's old text rows are gone; what they
        # did is here (and in the right-click menus), with its key.
        sequence_menu.addSeparator()
        self.render_preview_action = self._action("Render Preview", lambda: self.prepare_timeline(autoplay=False),
                                                  scope="timeline")
        self.render_preview_action.setToolTip("Render the sequence to a cached file for perfectly smooth playback "
                                              "of heavy effects. Live play works without it.")
        self.add_video_track_action = self._action("Add Video Track", lambda: self.add_track_of("Video"),
                                                   scope="timeline")
        self.add_audio_track_action = self._action("Add Audio Track", lambda: self.add_track_of("Audio"),
                                                   scope="timeline")
        self.type_range_action = self._action("Type Timeline In and Out...", self.type_timeline_range,
                                              scope="timeline")
        self.type_range_action.setToolTip("Type the timeline's In and Out as timecode (I / O mark the playhead).")
        self.snap_action = self._action("Snap in Timeline",
                                        lambda: self.snap_box.setChecked(self.snap_action.isChecked()), "S",
                                        scope="timeline")
        self.snap_action.setCheckable(True)
        self.snap_action.setChecked(True)
        self.snap_action.setToolTip("Snapping (S): clips, the playhead and markers pull to each other when dragged "
                                    "close.")
        for action in (self.render_preview_action, self.type_range_action, self.snap_action,
                       self.add_video_track_action, self.add_audio_track_action):
            sequence_menu.addAction(action)
        edit_menu.addSeparator()
        self.move_earlier_action = self._action("Move Clip Earlier", lambda: self.reorder_selected(-1),
                                                scope="timeline")
        self.move_later_action = self._action("Move Clip Later", lambda: self.reorder_selected(1), scope="timeline")
        for action in (self.move_earlier_action, self.move_later_action):
            action.setToolTip("Swap the selected clip with the clip before (or after) it on its track.")
            edit_menu.addAction(action)
        # The Project toolbar is gone (Premiere has none); its actions are in File, Edit and Help with their keys.
        # Owner's Build Addendum r3 section 1: the Self-Test is in Help.
        self.self_test_action = self._action("Run Self-Test", self.run_self_test)
        self.self_test_action.setIconText("Self-Test")
        for action in (self.new_action, self.open_action, self.save_action, self.import_action, self.export_action,
                       self.undo_action, self.redo_action, self.self_test_action):
            keys = action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
            if action.text():
                action.setToolTip(action.text().replace("...", "") + (f"  ({keys})" if keys else ""))
        # The File menu keeps the long Export name (its command id comes from it); the formats go to the tooltip.
        # These two tooltips say more than the name and the shortcut, so they are set after the loop above.
        self.export_action.setIconText("Export Media")
        self.export_action.setToolTip("Export Media (Ctrl+E): the sequence as a video (MP4 / MOV), or its sound only "
                                      "(MP3 / M4A / WAV / FLAC).")
        self.self_test_action.setToolTip("Test every feature automatically on sample media (a few minutes, in the "
                                         "background) and open one report of bugs, errors and slowness.")

    def _build_workspace(self) -> None:
        """The program monitor in the middle; every other tool is a docked panel (see _build_panels)."""
        from ui_kit import SPACE, IconButton
        media_panel = QWidget()
        media_layout = QVBoxLayout(media_panel)
        media_layout.setContentsMargins(SPACE[1], SPACE[1], SPACE[1], SPACE[1])
        media_layout.setSpacing(SPACE[0])
        # Premiere's Project panel (owner, 1 Dec 2026): the search, a few icons and the list. Every other action is
        # in the items' right-click menu (_media_context_menu) and the File menu.
        header = QHBoxLayout()
        header.setSpacing(SPACE[0])
        self.media_search = QLineEdit()
        self.media_search.setPlaceholderText("Search media name or path")
        self.media_search.setClearButtonEnabled(True)
        self.media_search.textChanged.connect(self._filter_media)
        header.addWidget(self.media_search, 1)
        self.import_button = IconButton("import", "Import Media: video, sound and pictures (Ctrl+I). You can also "
                                                  "drag files here.")
        self.import_button.setText("Import Media…")
        self.import_button.clicked.connect(self.choose_media)
        self.new_bin_button = IconButton("folder", "Put the selected media in a bin (a new or an existing folder).")
        self.new_bin_button.clicked.connect(self.move_selected_to_bin)
        header.addWidget(self.new_bin_button)
        header.addWidget(self.import_button)
        media_layout.addLayout(header)
        self.bin_filter = QComboBox()
        self.bin_filter.setAccessibleName("Media Bin folder")
        self.bin_filter.setToolTip("Show one bin and its sub-bins.")
        self.bin_filter.addItem("All media", None)
        self.bin_filter.currentIndexChanged.connect(self._filter_media)
        self.bin_filter.hide()  # Shown only while the project has bins (_refresh_bins).
        media_layout.addWidget(self.bin_filter)
        self.media_table = MediaBinTable(0, 2)
        self.media_table.setAccessibleName("Media Bin")
        # UI_GAP row 23: every field has a column; the columns button or a right-click on a title chooses which
        # show, a click on a title sorts (the window fills the list again in that order: _resort_media).
        self.media_table.setup_columns()
        self.media_table.sortChanged.connect(self._resort_media)
        self.media_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.media_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.media_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.media_table.verticalHeader().setVisible(False)
        self.media_table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.media_table.setIconSize(QSize(64, 36))
        self.media_table.filesDropped.connect(self._explorer_files_dropped)
        self.media_table.feedbackRequested.connect(self.statusBar().showMessage)
        self.media_table.itemSelectionChanged.connect(self._source_selected)
        # Row 8: a double-click opens the item in the Source monitor (Add to Timeline and dragging still place it).
        self.media_table.itemDoubleClicked.connect(lambda _item: self.preview_source())
        # UI_GAP rows 23 and 24: a header with the selected item's picture and facts, and the list / pictures switch.
        from media_bin_grid import MediaBinBrowser
        self.media_browser = MediaBinBrowser(self.media_table)
        self.media_browser.activated.connect(self.preview_source)  # A picture's double-click = a row's.
        # The selected item's picture and facts: Premiere's preview area is off unless asked for. The facts are
        # each row's tooltip and columns.
        self.media_browser.header.hide()
        for view in (self.media_table, self.media_browser.grid):
            view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            view.customContextMenuRequested.connect(
                lambda point, view=view: self._media_context_menu(view.viewport().mapToGlobal(point)))
        media_layout.addWidget(self.media_browser, 1)
        self.track_combo = QComboBox()
        self.track_combo.setAccessibleName("Target track")
        self.track_combo.setToolTip("Track that Add to Timeline places media on.")
        self.track_combo.currentIndexChanged.connect(self._track_selected)
        target = QHBoxLayout()
        self.target_label = QLabel("Target track")
        target.addWidget(self.target_label)
        target.addWidget(self.track_combo, 1)
        # Step 16 batch 2 (row 11): the timeline's track headers have the target tab (V1 / A1); the combo stays,
        # hidden, as the value the window reads and scripts set.
        self.target_label.hide()
        self.track_combo.hide()
        media_layout.addLayout(target)
        # The old button rows: kept for scripts and tests, not shown; the right-click menu runs the same methods.
        self.media_buttons = QWidget(media_panel)
        self.media_buttons.hide()
        actions = FlowLayout(self.media_buttons)
        self.add_button = QPushButton("Add to Timeline")
        self.add_button.setToolTip("Add the selected media at the end of the target track (or drag it). A double-click "
                                   "opens it in the Source monitor.")
        self.add_button.clicked.connect(self.add_selected_media)
        actions.addWidget(self.add_button)
        self.relink_button = QPushButton("Relink…")
        self.relink_button.setToolTip("Point the selected item at a moved or renamed file, keeping clip timing.")
        self.relink_button.clicked.connect(self.relink_selected)
        actions.addWidget(self.relink_button)
        transcript_button = QPushButton("Transcript…")
        transcript_button.setToolTip("Attach an SRT/VTT transcript to the selected media, or search transcripts.")
        transcript_button.clicked.connect(self.transcript_search)
        actions.addWidget(transcript_button)
        rename_button = QPushButton("Rename…")
        rename_button.setToolTip("Rename the selected item in this project (the file is not renamed).")
        rename_button.clicked.connect(self.rename_selected_source)
        actions.addWidget(rename_button)
        label_button = QPushButton("Label…")
        label_button.setToolTip("Give the selected media a colour label (also colours its clips on the timeline).")
        label_button.clicked.connect(self.label_selected_media)
        actions.addWidget(label_button)
        bin_button = QPushButton("Bin…")
        bin_button.setToolTip("Move the selected media into a bin (folder), e.g. Interviews/Day 1.")
        bin_button.clicked.connect(self.move_selected_to_bin)
        actions.addWidget(bin_button)
        placement = actions
        self.insert_button = QPushButton("Insert at Playhead")
        self.insert_button.setToolTip("Insert the selected media's In/Out at the playhead on the target track; "
                                      "later clips move right on unlocked tracks (,).")
        self.insert_button.clicked.connect(lambda: self.three_point_edit("insert", self._bin_source_id()))
        self.overwrite_button = QPushButton("Overwrite at Playhead")
        self.overwrite_button.setToolTip("Place the selected media at the playhead over what is there on the target track (.).")
        self.overwrite_button.clicked.connect(lambda: self.three_point_edit("overwrite", self._bin_source_id()))
        placement.addWidget(self.insert_button)
        placement.addWidget(self.overwrite_button)
        self.file_count = QLabel("Files in Media Bin: 0")
        self.file_count.setProperty("role", "caption")
        media_layout.addWidget(self.file_count)
        self.media_panel = media_panel
        self.effects_panel = EffectsPanel()
        self.effects_panel.picture_check = self._checked_image  # A picture chosen for a template instance is checked.
        self.effects_panel.easing_store = self.presets
        self.effects_panel.editRequested.connect(lambda operation: self._edit(lambda: operation(self.editor)))
        self.effects_panel.previewEditRequested.connect(self._preview_edit)
        self.effects_panel.editGraphicRequested.connect(self.edit_graphic_dialog)
        self.effects_panel.trackRequested.connect(self.track_effect_motion)
        self.effects_panel.pickRequested.connect(self.pick_white_balance)
        self.effects_panel.isolateRequested.connect(lambda clip_id: self.isolate_subject_dialog(clip_id))
        effects_scroll = QScrollArea()
        effects_scroll.setWidgetResizable(True)
        effects_scroll.setWidget(self.effects_panel)
        self.effects_tab = effects_scroll
        history_panel = QWidget()
        history_layout = QVBoxLayout(history_panel)
        history_hint = QLabel("Every change is listed here. Click any step to go back (or forward) to it; "
                              "nothing is lost until you make a new change from an earlier step.")
        history_hint.setWordWrap(True)
        history_hint.setProperty("role", "caption")
        history_layout.addWidget(history_hint)
        self.history_list = QListWidget()
        self.history_list.setAccessibleName("Edit history")
        self.history_list.itemClicked.connect(self._history_clicked)
        history_layout.addWidget(self.history_list, 1)
        self.history_panel = history_panel

        monitor = QWidget()
        monitor_layout = QVBoxLayout(monitor)
        monitor_layout.setContentsMargins(0, 0, 0, 0)
        monitor_layout.setSpacing(0)
        # Premiere's Program monitor (owner, 1 Dec 2026): its tab, the picture, one slim bar. The old row of
        # buttons and boxes above the picture stays for scripts and tests, not shown: Play is the bar's, Render
        # Preview is in the Sequence menu, Fast Preview / Proxies / Quality / Loop are in the bar's wrench menu.
        self.program_title = QLabel("Program")
        self.program_title.setAccessibleName("Program monitor")
        self.program_title.setToolTip("The Program monitor: the sequence at the playhead. A Media Bin item "
                                      "double-clicked opens in the Source monitor.")
        self.program_title.setStyleSheet(
            f"background: {theme_color('surface.panel').name()}; padding: 4px 8px;"
            f" border-bottom: 1px solid {theme_color('line.default').name()};")
        monitor_layout.addWidget(self.program_title)
        self.monitor_tools_row = QWidget(monitor)
        self.monitor_tools_row.hide()
        monitor_tools = FlowLayout(self.monitor_tools_row)
        self.source_button = QPushButton("Open in Source")
        self.source_button.setToolTip("Open the selected Media Bin item in the Source monitor beside this one (or "
                                      "double-click it). This monitor keeps showing the sequence.")
        self.source_button.clicked.connect(self.preview_source)
        self.timeline_button = QPushButton("Play Timeline")
        self.timeline_button.setProperty("primary", True)
        self.timeline_button.setToolTip("Play the sequence from the playhead with every effect and sound, at once (Space). "
                                        "Pause with the same button.")
        self.timeline_button.clicked.connect(self.toggle_timeline_play)
        self.prepare_button = QPushButton("Render Preview")
        self.prepare_button.setToolTip("Optional: render the sequence to a cached file for perfectly smooth playback "
                                       "of heavy effects. Live play works without it; seeks and edits stay live.")
        self.prepare_button.clicked.connect(lambda: self.prepare_timeline(autoplay=False))
        for button in (self.source_button, self.timeline_button, self.prepare_button):
            monitor_tools.addWidget(button)
        # Was a separate row; kept in the tools row so the picture gets the space.
        self.fast_preview = QCheckBox("Fast Preview")
        self.fast_preview.setToolTip("Bypass clip effects in the preview only. Export always uses full effects.")
        self.fast_preview.toggled.connect(lambda _checked: self._quality_changed(0))
        monitor_tools.addWidget(self.fast_preview)
        self.use_proxies = QCheckBox("Proxies")
        self.use_proxies.setChecked(True)
        self.use_proxies.setToolTip("Preview heavy video from its proxy (Sequence > Create Preview Proxies). "
                                    "Export always reads the original files.")
        self.use_proxies.toggled.connect(lambda _checked: self._quality_changed(0))
        monitor_tools.addWidget(self.use_proxies)
        quality_label = QLabel("Quality")
        quality_label.setToolTip("Preview resolution. Export always uses the sequence resolution.")
        monitor_tools.addWidget(quality_label)
        self.quality_combo = QComboBox()
        self.quality_combo.addItems(["Auto (540p)", "360p", "540p", "720p", "Full"])
        self.quality_combo.setToolTip("Preview resolution. Export always uses the sequence resolution.")
        self.quality_combo.currentIndexChanged.connect(self._quality_changed)
        monitor_tools.addWidget(self.quality_combo)
        self.preview = PreviewWidget()
        self.preview.positionChanged.connect(self._preview_position)
        self.preview.playbackError.connect(lambda message: self.statusBar().showMessage(message))
        self.preview.slowPlayback.connect(self._lower_auto_quality)
        self.canvas_tools = CanvasTools(self.preview.canvas, self)
        self.canvas_tools.editRequested.connect(lambda operation: self._edit(lambda: operation(self.editor)))
        self.canvas_tools.previewEditRequested.connect(self._preview_edit)
        self.canvas_tools.editGraphicRequested.connect(self.edit_graphic)
        self.canvas_tools.statusMessage.connect(self.statusBar().showMessage)
        self.canvas_tools.gestureFinished.connect(self._request_live_frame)
        self.canvas_tools.typeRequested.connect(self._type_title)
        self.effects_panel.selectionChanged.connect(self._update_canvas_context)
        self.effects_panel.seekRequested.connect(self._seek_timeline)  # A key chosen in a lane or by ◀ ▶ (rows 21-22).
        monitor_layout.addWidget(self.preview, 1)
        self.monitor_buttons = self._monitor_button_row()
        self.preview.add_settings(self._program_settings_entries)
        self.source_range_row = QWidget()
        source_range = FlowLayout(self.source_range_row)
        source_range.setContentsMargins(0, 0, 0, 0)
        self.source_in_spin = self._seconds_spin("Source import in point")
        self.source_out_spin = self._seconds_spin("Source import out point")
        self.source_in_edit = self._timecode_twin(self.source_in_spin, self.source_range_row)
        self.source_out_edit = self._timecode_twin(self.source_out_spin, self.source_range_row)
        source_range.addWidget(QLabel("Source In / Out"))
        source_range.addWidget(self.source_in_edit)
        source_range.addWidget(self.source_out_edit)
        apply_range = QPushButton("Apply Source Range")
        apply_range.setToolTip("Use the typed In and Out (one undo step). Mark In / Mark Out (I / O) use the frame "
                               "shown.")
        apply_range.clicked.connect(self.apply_source_range)
        source_range.addWidget(apply_range)
        # UI_GAP row 8: the Source monitor - its own player for a Media Bin item, docked beside this (Program)
        # monitor, which then always shows the sequence. The typed In / Out row moved into it.
        from source_monitor import SourceMonitor
        self.source_monitor = SourceMonitor()
        self.source_monitor.add_row(self.source_range_row)
        self.source_monitor.rangeRequested.connect(self._source_monitor_range)
        self.source_monitor.insertRequested.connect(lambda source_id: self.three_point_edit("insert", source_id))
        self.source_monitor.overwriteRequested.connect(lambda source_id: self.three_point_edit("overwrite", source_id))
        self.source_monitor.statusMessage.connect(self.statusBar().showMessage)
        self.source_monitor.preview.playbackError.connect(self.statusBar().showMessage)
        self.preview.mode_label.setText("TIMELINE")  # The Program monitor: the sequence, never a bin item.
        self.preview.title.setText("Program - the sequence (double-click a Media Bin item to see it in Source)")
        self.monitor_panel = monitor

        lower = QWidget()
        lower_layout = QVBoxLayout(lower)
        lower_layout.setContentsMargins(SPACE[0], SPACE[0], SPACE[0], SPACE[0])
        lower_layout.setSpacing(SPACE[0])
        sequence_row = QHBoxLayout()
        self.sequence_tabs = QTabBar()
        self.sequence_tabs.setExpanding(False)
        self.sequence_tabs.setDocumentMode(True)
        self.sequence_tabs.setAccessibleName("Sequences")
        self.sequence_tabs.setToolTip("The sequences of this project (one shared Media Bin). Double-click to rename; "
                                      "right-click to rename or delete.")
        self.sequence_tabs.currentChanged.connect(self._sequence_tab_changed)
        self.sequence_tabs.tabBarDoubleClicked.connect(
            lambda index: self.rename_sequence_dialog(self.sequence_tabs.tabText(index)) if index >= 0 else None)
        self.sequence_tabs.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.sequence_tabs.customContextMenuRequested.connect(self._sequence_tab_menu)
        sequence_row.addWidget(self.sequence_tabs, 1)
        self.new_sequence_button = IconButton("plus", "New sequence: another timeline (its own size, frame rate "
                                                      "and clips) in this project.")
        self.new_sequence_button.setText("+ Sequence")
        self.new_sequence_button.clicked.connect(self.new_sequence_dialog)
        sequence_row.addWidget(self.new_sequence_button)
        lower_layout.addLayout(sequence_row)
        # Premiere's Timeline panel (owner, 1 Dec 2026): the tool strip on the left, the playhead's timecode and a
        # few icon toggles above the tracks, the zoom on the right. The old rows (+ Video / Audio Track, Timeline
        # In / Out, Render Selected Range, Split / Delete / Move) stay for scripts and tests, not shown: the
        # Sequence and Edit menus, the right-click menus and the keys do what they did.
        self.timeline_rows = QWidget(lower)
        self.timeline_rows.hide()
        tools = FlowLayout(self.timeline_rows)
        for text, kind in (("+ Video Track", "Video"), ("+ Audio Track", "Audio")):
            button = QPushButton(text)
            button.clicked.connect(lambda _checked=False, kind=kind: self._edit(lambda: self.editor.add_track(kind)))
            tools.addWidget(button)
        self.select_button = IconButton("mouse-pointer-2", "Selection tool (V): click, Ctrl/Shift-click, marquee, "
                                                           "drag to move or trim.", checkable=True)
        self.select_button.setText("Select (V)")
        self.select_button.setChecked(True)
        self.razor_button = IconButton("scissors", "Razor tool (C): click a clip to cut it at that frame. V returns "
                                                   "to the selection tool.", checkable=True)
        self.razor_button.setText("Razor (C)")
        self.type_button = IconButton("type", "Type tool (T): click the picture in the monitor and type a title "
                                              "there. Enter or Esc finishes; V returns to the selection tool.",
                                      checkable=True)
        self.type_button.setText("Type (T)")
        # UI_GAP row 13: the other editing tools, as icon buttons with their keys in the tooltips.
        self.tool_buttons = {}
        for tool, icon_name, tip in (
                ("track_select", "arrow-right-from-line", "Track Select (A): click to select a clip and every clip "
                                                          "after it on its track; Shift+click for every track."),
                ("ripple", "move-horizontal", "Ripple Edit (B): drag a clip's edge and the clips after it follow."),
                ("roll", "columns-2", "Rolling Edit (N): drag the cut between two clips to move it; the total "
                                      "length stays the same."),
                ("hand", "hand", "Hand (H): drag to move the timeline view."),
                ("zoom", "zoom-in", "Zoom (Z): click to zoom in where you click; Alt+click zooms out.")):
            button = IconButton(icon_name, tip, checkable=True)
            button.clicked.connect(lambda _checked=False, tool=tool: self.timeline.set_tool(tool))
            self.tool_buttons[tool] = button
        from ui_kit import ToolStrip
        self.tool_strip = ToolStrip()  # Premiere's order: select, track select, ripple, rolling, razor, hand, ...
        for button in (self.select_button, self.tool_buttons["track_select"], self.tool_buttons["ripple"],
                       self.tool_buttons["roll"], self.razor_button, self.tool_buttons["hand"],
                       self.tool_buttons["zoom"], self.type_button):
            self.tool_strip.add(button)
        self.snap_box = QCheckBox("Snapping")
        self.snap_box.setChecked(True)
        tools.addWidget(self.snap_box)
        self.snap_button = IconButton("magnet", "Snapping (S): clips, the playhead and markers pull to each other "
                                                "when dragged close.", checkable=True)
        self.snap_button.setChecked(True)
        self.snap_button.toggled.connect(self.snap_box.setChecked)
        self.snap_box.toggled.connect(self.snap_button.setChecked)
        self.snap_box.toggled.connect(self.snap_action.setChecked)
        self.marker_button = IconButton("bookmark", "Add a marker at the playhead (M).")
        self.marker_button.clicked.connect(self.add_marker_now_action.trigger)
        # Row 12: what clips show (thumbnails, names, waveforms, fx badges, volume keys, markers).
        self.clip_view_button = IconButton("wrench", "What clips show: thumbnails, names, waveforms, fx badges, "
                                                     "volume keys and markers.")
        self.clip_view_button.clicked.connect(self._show_clip_view_menu)
        self.lock_box = QCheckBox("Lock Track")
        self.mute_box = QCheckBox("Mute Track")
        self.solo_box = QCheckBox("Solo")
        self.solo_box.setToolTip("Hear only soloed tracks (preview and export). Mute still silences.")
        self.hide_box = QCheckBox("Hide Picture")
        for box, field in ((self.lock_box, "locked"), (self.mute_box, "muted"), (self.solo_box, "solo"),
                           (self.hide_box, "hidden")):
            box.toggled.connect(lambda value, field=field: self._set_track(field, value))
            tools.addWidget(box)
            box.hide()  # Step 16 batch 2: each track header has its lock, eye, M and S (kept for scripts and tests).
        self.track_gain_spin = QDoubleSpinBox()
        self.track_gain_spin.setRange(-60.0, 24.0)
        self.track_gain_spin.setDecimals(1)
        self.track_gain_spin.setSingleStep(0.5)
        self.track_gain_spin.setSuffix(" dB")
        self.track_gain_spin.setKeyboardTracking(False)
        self.track_gain_spin.setAccessibleName("Track gain")
        self.track_gain_spin.setToolTip("Target track level, added to each clip's gain.")
        self.track_gain_spin.editingFinished.connect(self._apply_track_mix)
        self.track_pan_spin = QDoubleSpinBox()
        self.track_pan_spin.setRange(-1.0, 1.0)
        self.track_pan_spin.setDecimals(2)
        self.track_pan_spin.setSingleStep(0.1)
        self.track_pan_spin.setKeyboardTracking(False)
        self.track_pan_spin.setAccessibleName("Track pan")
        self.track_pan_spin.setToolTip("Balance: -1 left, 0 centre, +1 right.")
        self.track_pan_spin.editingFinished.connect(self._apply_track_mix)
        for label, widget in (("Gain", self.track_gain_spin), ("Pan", self.track_pan_spin)):
            caption = QLabel(label)
            tools.addWidget(caption)
            tools.addWidget(widget)
            caption.hide()  # Step 16 batch 2: the Audio Track Mixer and the Properties panel's Pan hold these.
            widget.hide()
        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setRange(0, ZOOM_SLIDER_STEPS)  # Logarithmic over the timeline's 0.5-300 px/s.
        self.zoom_slider.setToolTip("Timeline zoom (Ctrl+wheel over the timeline zooms where the mouse is; "
                                    "\\ fits the whole sequence).")
        self.zoom_slider.setAccessibleName("Timeline zoom")
        self.zoom_slider.setMaximumWidth(140)
        self.timeline_range_row = QWidget(self.timeline_rows)  # Sequence > Type Timeline In and Out... shows it.
        selection_tools = FlowLayout(self.timeline_range_row)
        selection_tools.addWidget(QLabel("Timeline In / Out"))
        self.timeline_in_spin = self._seconds_spin("Timeline selection In, separate from Source In")
        self.timeline_out_spin = self._seconds_spin("Timeline selection Out, separate from Source Out")
        self.timeline_in_edit = self._timecode_twin(self.timeline_in_spin, lower)
        self.timeline_out_edit = self._timecode_twin(self.timeline_out_spin, lower)
        for spin, edit in ((self.timeline_in_spin, self.timeline_in_edit),
                           (self.timeline_out_spin, self.timeline_out_edit)):
            selection_tools.addWidget(edit)
            spin.editingFinished.connect(self.apply_timeline_range)
        self.range_button = QPushButton("Render Selected Range")
        self.range_button.setToolTip("Prepare and play Timeline In to Out with audio (Ctrl+Shift+R). I / O mark the playhead.")
        self.range_button.clicked.connect(lambda: self.prepare_selected_range(autoplay=True))
        tools.addWidget(self.range_button)
        self.range_status = QLabel("Timeline range: not prepared")
        self.range_status.setWordWrap(True)
        tools.addWidget(self.range_status)
        self.timeline = TimelineWidget()
        # The ruler and part of a track (the tracks scroll): small enough for a laptop screen at 150 % scaling.
        self.timeline.setMinimumHeight(64)
        self.timeline.selectionChanged.connect(self._clip_selected)
        self.timeline.seekRequested.connect(self._seek_timeline)
        self.timeline.moveRequested.connect(self._timeline_move)
        self.timeline.moveManyRequested.connect(self._timeline_move_many)
        self.timeline.splitRequested.connect(lambda clip_id, at_ms: self._edit(lambda: self.editor.split_clip(clip_id, at_ms)))
        self.timeline.toolChanged.connect(self._tool_changed)
        self.select_button.clicked.connect(lambda: self.timeline.set_tool("select"))
        self.razor_button.clicked.connect(lambda: self.timeline.set_tool("razor"))
        self.type_button.clicked.connect(lambda: self.timeline.set_tool("type"))
        self.timeline.trimRequested.connect(self._timeline_trim)
        self.timeline.rippleTrimRequested.connect(  # Row 13: the Ripple Edit tool's drag.
            lambda clip_id, new_in, new_out: self._run_panel_command(
                "clip.ripple_trim", {"clip_id": clip_id, "new_in": int(new_in), "new_out": int(new_out)}))
        self.timeline.rollRequested.connect(  # Row 13: the Rolling Edit tool's drag.
            lambda clip_id, boundary: self._run_panel_command("clip.roll", {"clip_id": clip_id,
                                                                            "boundary_ms": int(boundary)}))
        self.timeline.sourcesDropRequested.connect(self._timeline_sources_dropped)
        self.timeline.statusMessage.connect(self.statusBar().showMessage)
        self.timeline.trackStateRequested.connect(self._track_header_toggle)
        self.timeline.trackChosen.connect(self._choose_target_track)
        # Step 16 batch 2 (row 11): the track headers.
        self.timeline.renameRequested.connect(
            lambda track_id: QTimer.singleShot(0, lambda: self.rename_track_dialog(track_id)))
        self.timeline.masterGainRequested.connect(
            lambda gain_db: self._run_panel_command("audio.master_gain", {"gain_db": float(gain_db)}))
        self.timeline.heightsChanged.connect(self._remember_track_heights)
        self.timeline.clipDoubleClicked.connect(self._clip_double_clicked)
        self.timeline.effectsBadgeClicked.connect(self._open_clip_effects)
        self.timeline.effectDropped.connect(  # Row 20: an Effects & Presets item dropped on a clip.
            lambda clip_id, key: self.apply_browser_item(key, [clip_id]))
        self.timeline.markerDoubleClicked.connect(  # Row 25: a marker double-clicked in the ruler is edited.
            lambda marker_id: QTimer.singleShot(0, lambda: self.edit_marker(marker_id)))
        self.timeline.contextMenuRequested.connect(self._timeline_context_menu)
        self.timeline.trackMenuRequested.connect(self._track_context_menu)
        self.timeline.zoomChanged.connect(self._sync_zoom_slider)
        self.preview.seekRequested.connect(self._seek_timeline)
        self.snap_box.toggled.connect(self.timeline.set_snapping)
        self.zoom_slider.valueChanged.connect(lambda step: self.timeline.set_zoom(self._zoom_for_slider(step)))
        self.timeline.set_zoom(70)
        edits = tools
        self.playhead_spin = self._seconds_spin("Timeline playhead")
        self.playhead_spin.valueChanged.connect(lambda value: self._seek_timeline(round(value * 1000)))
        # Step 16 (UI_GAP_LIST row 5): the playhead in timecode (or seconds, Preferences > Time display). The seconds
        # box stays for scripts and the Self-Test, hidden.
        self.playhead_spin.setParent(lower)
        self.playhead_spin.hide()
        self.playhead_edit = TimecodeEdit(fps=30)
        self.playhead_edit.setAccessibleName("Timeline playhead")
        self.playhead_edit.valueChanged.connect(self._seek_timeline)
        self.playhead_edit.refused.connect(self.statusBar().showMessage)
        # The playhead's timecode, large, above the track headers (Premiere).
        self.playhead_edit.setToolTip("The playhead. Type a time and press Enter to go there.")
        self.playhead_edit.setFrame(False)
        self.playhead_edit.setStyleSheet(f"color: {theme_color('accent.line').name()}; font-size: 13pt;"
                                         " background: transparent; border: none; padding: 0;")
        self.playhead_edit.setMinimumWidth(self.playhead_edit.fontMetrics().horizontalAdvance("00:00:00:00") * 2)
        for action in (self.split_action, self.delete_action, self.ripple_action):
            button = QPushButton(action.text())
            button.clicked.connect(lambda _checked=False, action=action: action.trigger())
            edits.addWidget(button)
        for title, direction in (("Move Earlier", -1), ("Move Later", 1)):
            button = QPushButton(title)
            button.clicked.connect(lambda _checked=False, direction=direction: self.reorder_selected(direction))
            edits.addWidget(button)
        # Widgets, not nested layouts: a layout three deep inside the panel's layout was found to trip the
        # application's event filters while Python shut down (diagnosed 1 Dec 2026).
        self.timeline_header = QWidget()
        header = QHBoxLayout(self.timeline_header)
        header.setContentsMargins(SPACE[0], 0, SPACE[0], 0)
        header.setSpacing(SPACE[0])
        header.addWidget(self.playhead_edit)
        header.addSpacing(SPACE[2])
        for button in (self.snap_button, self.marker_button, self.clip_view_button):
            header.addWidget(button)
        header.addStretch(1)
        zoom_out = IconButton("zoom-out", "Zoom out the timeline (or Ctrl+wheel over it).")
        zoom_out.clicked.connect(lambda: self.zoom_slider.setValue(self.zoom_slider.value() - ZOOM_SLIDER_STEPS // 12))
        zoom_in = IconButton("zoom-in", "Zoom in the timeline (or Ctrl+wheel over it).")
        zoom_in.clicked.connect(lambda: self.zoom_slider.setValue(self.zoom_slider.value() + ZOOM_SLIDER_STEPS // 12))
        header.addWidget(zoom_out)
        header.addWidget(self.zoom_slider)
        header.addWidget(zoom_in)
        tracks_area = QWidget()
        tracks = QVBoxLayout(tracks_area)
        tracks.setContentsMargins(0, 0, 0, 0)
        tracks.setSpacing(SPACE[0])
        tracks.addWidget(self.timeline_header)
        tracks.addWidget(self.timeline, 1)
        body_area = QWidget()
        body = QHBoxLayout(body_area)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(SPACE[0])
        body.addWidget(self.tool_strip)
        body.addWidget(tracks_area, 1)
        lower_layout.addWidget(body_area, 1)
        inspector = FlowLayout()
        self.selection_label = QLabel("No clip selected")
        self.selection_label.setMaximumWidth(180)
        inspector.addWidget(self.selection_label)
        self.clip_track = QComboBox()
        self.clip_track.setAccessibleName("Clip track")
        inspector.addWidget(self.clip_track)
        self.start_spin = self._seconds_spin("Clip timeline start")
        self.in_spin = self._seconds_spin("Clip source in")
        self.out_spin = self._seconds_spin("Clip source out")
        for label, spin in (("Start (s)", self.start_spin), ("In (s)", self.in_spin), ("Out (s)", self.out_spin)):
            inspector.addWidget(QLabel(label))
            inspector.addWidget(spin)
        move_button = QPushButton("Apply Move")
        move_button.clicked.connect(self.move_selected)
        trim_button = QPushButton("Apply Trim")
        trim_button.clicked.connect(self.trim_selected)
        self.audio_gain_spin = QDoubleSpinBox()
        self.audio_gain_spin.setRange(-60.0, 24.0)
        self.audio_gain_spin.setDecimals(1)
        self.audio_gain_spin.setSingleStep(0.5)
        self.audio_gain_spin.setSuffix(" dB")
        self.audio_gain_spin.setAccessibleName("Clip audio gain")
        self.audio_gain_spin.setToolTip("Applies to this clip's own sound in preview and export.")
        self.audio_gain_spin.setKeyboardTracking(False)
        self.audio_gain_spin.editingFinished.connect(self.apply_clip_audio)
        self.audio_fade_in_spin = self._seconds_spin("Audio fade-in length")
        self.audio_fade_spin_out = self._seconds_spin("Audio fade-out length")
        self.audio_fade_in_spin.setKeyboardTracking(False)
        self.audio_fade_spin_out.setKeyboardTracking(False)
        self.audio_fade_in_spin.editingFinished.connect(self.apply_clip_audio)
        self.audio_fade_spin_out.editingFinished.connect(self.apply_clip_audio)
        self.audio_gain_spin.setMaximumWidth(96)
        self.audio_fade_in_spin.setMaximumWidth(96)
        self.audio_fade_spin_out.setMaximumWidth(96)
        for label, widget in (
            ("Gain", self.audio_gain_spin),
            ("Fade In (s)", self.audio_fade_in_spin),
            ("Fade Out (s)", self.audio_fade_spin_out),
        ):
            inspector.addWidget(QLabel(label))
            inspector.addWidget(widget)
        inspector.addWidget(move_button)
        inspector.addWidget(trim_button)
        # Step 16 (UI_GAP_LIST row 9): the Properties panel replaces these seconds boxes and Apply buttons. They stay,
        # hidden, for scripts and the tests that drive them.
        self.legacy_clip_row = QWidget(lower)
        self.legacy_clip_row.setLayout(inspector)
        self.legacy_clip_row.hide()
        self.timeline_panel = lower
        self.setCentralWidget(monitor)
        self._build_panels()

    # ----- docking panels and workspaces (owner, 2026-11-06: Premiere-style docking) -----
    def _build_panels(self) -> None:
        """Every tool in its own dockable panel; the workspace tabs switch arrangements (workspaces.py). Panels the
        starting workspace does not show are built the first time they show (add_lazy_panel; their attributes -
        self.learn_panel and the others - build them when asked for): start-up stays as fast as the baseline."""
        from workspaces import BOTTOM, LEFT, RIGHT, PanelTabs, WorkspaceManager
        self.workspaces = manager = WorkspaceManager(self)
        # The Media Bin's button rows wrap in a narrow column (297 px of height): when cramped it scrolls, as panels do
        # in Premiere, instead of making the window taller than a laptop screen (found 2026-11-06).
        media_scroll = QScrollArea()
        media_scroll.setWidget(self.media_panel)
        media_scroll.setWidgetResizable(True)
        media_scroll.setFrameShape(QFrame.Shape.NoFrame)
        media_scroll.setMinimumHeight(96)
        manager.add_panel("project", "Media Bin", media_scroll, area=LEFT)
        manager.add_panel("source", "Source", self.source_monitor, area=LEFT)  # Row 8: left of the Program monitor.
        manager.dock("source").setToolTip("The Source monitor: a Media Bin item double-clicked plays here; I / O "
                                          "mark its In and Out, then Insert, Overwrite or drag it to the timeline.")
        manager.add_panel("inspector", "Picture and Motion", self.effects_tab, area=LEFT)
        # Step 16 (UI_GAP_LIST row 9): one simple panel for the selected clips; the window runs its commands.
        from properties_panel import PropertiesPanel
        self.properties_panel = PropertiesPanel()
        self.properties_panel.commandRequested.connect(self._run_panel_command)
        self.properties_panel.commandsRequested.connect(self._run_panel_commands)
        self.properties_panel.previewRequested.connect(self._preview_panel_commands)
        manager.add_panel("properties", "Properties", self.properties_panel, area=RIGHT)
        # Step 16 batch 2 (rows 14, 16, 17): the Captions panel and the Text panel.
        from captions_panel import CaptionsPanel
        from text_panel import TextPanel
        self.captions_panel = CaptionsPanel()
        self.captions_panel.video_languages = lambda: self.auto_edit.video_languages()  # R14: Translate's default
        self.captions_panel.commandRequested.connect(self._run_panel_command)
        self.captions_panel.commandsRequested.connect(self._run_panel_commands)
        self.captions_panel.seekRequested.connect(self._seek_timeline)
        self.captions_panel.playRangeRequested.connect(self.play_range)
        self.captions_panel.exportRequested.connect(
            lambda fmt: self.export_mp4() if fmt == "burn" else self.export_sidecar(fmt))
        self.captions_panel.autoCaptionsRequested.connect(self.auto_captions_dialog)
        self.captions_panel.transcriptCaptionsRequested.connect(self.captions_from_transcript)
        self.captions_panel.retimeWordsRequested.connect(lambda clip_id: self.retime_caption_words([clip_id]))
        self.captions_panel.scriptImportRequested.connect(lambda text: self.retime_caption_words(script=text))
        manager.add_panel("captions", "Captions", self.captions_panel, area=RIGHT)
        manager.dock("captions").visibilityChanged.connect(
            lambda visible: self._refresh_captions_panel(force=True) if visible and self._captions_stale else None)
        # Step 16 batch 2 wave 2 (row 15): the Transcript panel - the talk's words, edited like a document.
        from transcript_panel import TranscriptPanel
        self.transcript_panel = TranscriptPanel()
        self.transcript_panel.commandRequested.connect(self._run_panel_command)
        self.transcript_panel.seekRequested.connect(self._seek_timeline)
        self.transcript_panel.makeCaptionsRequested.connect(self._captions_from_transcript_ranges)
        self.transcript_panel.transcribeRequested.connect(lambda source_id: self.transcribe_dialog([source_id]))
        manager.add_panel("transcript", "Transcript", self.transcript_panel, area=RIGHT)
        manager.dock("transcript").setToolTip("The talk's words: click one to go there, select words and press Delete "
                                              "to cut them out (Premiere: Text > Transcript).")
        manager.dock("transcript").visibilityChanged.connect(
            lambda visible: self._refresh_transcript_panel(force=True) if visible and self._transcript_stale else None)
        self.text_panel = TextPanel()
        self.text_panel.commandRequested.connect(self._run_panel_command)
        self.text_panel.commandsRequested.connect(self._run_panel_commands)
        self.text_panel.previewRequested.connect(self._preview_panel_commands)
        manager.add_panel("text", "Text", self.text_panel, area=RIGHT)
        # Step 16 batch 2 wave 2 (rows 18, 19): the Meters panel (fed by live playback) and the Sound panel.
        from audio_meter import MetersPanel
        from sound_panel import SoundPanel
        self.meters_panel = MetersPanel()  # Fed by live playback (connected where live playback is made).
        manager.add_panel("meters", "Meters", self.meters_panel, area=BOTTOM)
        manager.dock("meters").setToolTip("Sound levels while the timeline plays: left, right and the loudness of the "
                                          "last 3 seconds (Premiere: Audio Meters).")
        self.sound_panel = SoundPanel()
        from nasheeds import NasheedLibrary
        self.nasheed_library = NasheedLibrary(self.data_dir)  # B14: the owner's nasheed folders (never copied).
        self.sound_panel.set_nasheed_library(self.nasheed_library)
        self._set_editor_setting("nasheed_library", self.nasheed_library)  # AI plans tell nasheeds from music.
        self.sound_panel.commandRequested.connect(self._run_panel_command)
        self.sound_panel.commandsRequested.connect(self._run_panel_commands)
        self.sound_panel.measureRequested.connect(self._match_loudness)
        self.sound_panel.previewRequested.connect(self._preview_sound_commands)
        self.sound_panel.rnnoiseModelChosen.connect(self._keep_rnnoise_model)
        manager.add_panel("sound", "Sound", self.sound_panel, area=RIGHT)
        manager.dock("sound").setToolTip("Sound tools by kind: dialogue, music, effects, ambience (Premiere: "
                                         "Essential Sound).")
        manager.dock("text").setToolTip("Titles: words, font, fill, stroke, background, shadow, position "
                                        "(Premiere: Essential Graphics).")
        manager.add_panel("history", "History", self.history_panel, area=LEFT)
        manager.add_panel("timeline", "Timeline", self.timeline_panel, area=BOTTOM)
        def scopes():
            from scopes import ScopesWidget
            return ScopesWidget()
        manager.add_lazy_panel("scopes", "Scopes", scopes, area=LEFT)
        manager.dock("scopes").visibilityChanged.connect(lambda visible: self._update_scopes("Current frame") if visible else None)

        def auto_edit():
            from auto_edit_panel import AutoEditPanel
            panel = AutoEditPanel()
            panel.actionRequested.connect(self._auto_edit_action)
            panel.planRequested.connect(self.auto_edit.plan)
            panel.rulesRequested.connect(lambda: self.auto_edit.rules())
            panel.modelSettingsRequested.connect(self.auto_edit.model_settings)
            panel.localSetupRequested.connect(self.auto_edit.setup_local)
            panel.watchRequested.connect(self.auto_edit.watch_folders)
            panel.queueRequested.connect(self.auto_edit.review_queue)
            panel.learnedRequested.connect(self.auto_edit.learned)
            panel.stepRequested.connect(self.auto_edit.step)            # Vidu's numbered steps (step 10)
            # Owner's request 73; Vidu and Complete Edit are one (17 Nov 2026): the chat, with the goal's words.
            panel.completeRequested.connect(lambda goal: self.vidu.show_chat(goal=goal))
            try:
                panel.set_queue_count(len(self.auto_edit.watch.waiting()))
                panel.set_inbox_count(len(self.vidu.data.suggestions.inbox()))
            except (OSError, ValueError):
                pass
            return panel
        manager.add_lazy_panel("auto_edit", "Auto Edit", auto_edit, area=RIGHT)
        # Its tools live in the Vidu panel now: a saved layout or a workspace that shows it opens Vidu instead.
        manager.dock("auto_edit").visibilityChanged.connect(
            lambda visible: self._auto_edit_into_vidu() if visible else None)

        def learn():
            from learn_panel import LearnPanel
            panel = LearnPanel(self._style_store)
            panel.learnVideoRequested.connect(self.learn_style_from_video)
            panel.learnTimelineRequested.connect(self.learn_style_from_timeline)
            panel.learnFolderRequested.connect(self.learn_style_from_folder)
            panel.learnReferencesRequested.connect(self.learn_style_from_references)
            panel.compareRequested.connect(lambda name: self.compare_to_style(name or None))
            panel.logRequested.connect(self.show_style_profiles)
            panel.exportRequested.connect(lambda name: self.export_style_package(name or None))
            panel.importRequested.connect(self.import_style_package)
            panel.fontsRequested.connect(self.show_font_licences)
            panel.readNotesRequested.connect(lambda name, notes: self.read_style_notes_with_ai(name or None, notes))
            panel.statusMessage.connect(self.statusBar().showMessage)
            return panel
        manager.add_lazy_panel("learn", "Learn", learn, area=RIGHT)

        # Order of work step 6: Templates, Recipes, Skills and Memory panels (library_panels.py).
        def templates():
            from library_panels import TemplatesPanel
            panel = TemplatesPanel()
            panel.useRequested.connect(self._use_template)
            panel.exportTemplateRequested.connect(self.export_library_template)
            panel.importTemplateRequested.connect(self.import_library_template)
            panel.deleteTemplateRequested.connect(self.delete_library_template)
            # Built behind a tab: filled now, not on a later show.
            panel.set_presets(self._presets_for_panel(), templates=self._library_templates())
            return panel
        manager.add_lazy_panel("templates", "Templates", templates, area=RIGHT)

        def recipes():
            from library_panels import RecipesPanel
            panel = RecipesPanel()
            panel.saveRequested.connect(self.save_recipe_from_history)
            panel.runRequested.connect(self.run_recipe)
            panel.previewRequested.connect(self.preview_recipe)
            panel.importRequested.connect(self.import_recipe)
            panel.exportRequested.connect(self.export_recipe)
            panel.deleteRequested.connect(self.delete_recipe)
            descriptions = self._recipes_for_panel()
            panel.set_recipes(sorted(descriptions), descriptions)
            return panel
        manager.add_lazy_panel("recipes", "Recipes", recipes, area=RIGHT)

        def skills():
            from library_panels import SkillsPanel
            panel = SkillsPanel()
            panel.enabledChanged.connect(self.set_skill_enabled)
            panel.installRequested.connect(self.install_skill)
            panel.exportRequested.connect(self.export_skill)
            panel.removeRequested.connect(self.remove_skill)
            panel.openRequested.connect(self.open_skill_text)
            panel.set_skills(self._skills_for_panel())  # Built behind a tab: filled now, not on a later show.
            return panel
        manager.add_lazy_panel("skills", "Skills", skills, area=RIGHT)

        # Order of work step 10: the Vidu panel (Inbox, Rules, Memory, Improving, Why) takes the place of the
        # Memory placeholder of step 6 (the addendum: "the existing Memory panel becomes one of its tabs").
        def vidu():
            from vidu_panel import ViduPanel
            panel = ViduPanel()
            self.vidu.attach(panel)
            # Vidu and Auto Edit are one panel (the owner, 17 Nov 2026): Auto Edit's tools are its Tools tab.
            tools = self.workspaces.build("auto_edit")
            tools.inside_vidu()
            panel.add_tools(tools)
            self.workspaces.dock("auto_edit").hide()
            return panel
        from vidu import AGENT_NAME
        manager.add_lazy_panel("vidu", AGENT_NAME, vidu, area=RIGHT)

        # Order of work step 7: the Brand Kit panel (create, edit, duplicate, delete, import / export, use).
        def brand_kit():
            from brand_kit_panel import BrandKitPanel
            panel = BrandKitPanel(self.brand_kit.store)
            self.brand_kit.connect(panel)
            return panel
        manager.add_lazy_panel("brand_kit", "Brand Kit", brand_kit, area=RIGHT)

        # UI_GAP row 20: the Effects & Presets panel (effects_browser.py); the window runs what it names.
        def effects_browser():
            from effects_browser import FAVOURITES_FILE, EffectsBrowser, Favourites
            panel = EffectsBrowser(Favourites(self.data_dir / FAVOURITES_FILE))
            panel.applyRequested.connect(self.apply_browser_item)
            panel.installRequested.connect(self.install_effect_package_dialog)
            panel.set_presets(self._presets_for_panel())
            panel.set_packages(self.editor.effect_package_store.packages() if self.editor.effect_package_store else ())
            return panel
        manager.add_lazy_panel("effects_browser", "Effects & Presets", effects_browser, area=LEFT)
        manager.dock("effects_browser").setToolTip("Effects, your presets, transitions and sound clean-ups: "
                                                   "double-click or drag onto a clip (Premiere: Effects).")

        # OWNER_REQUESTS 118 (animations_panel.py): every ready piece - motion overlays, UI moments, layouts, motion
        # titles, text templates - with a picture and its card; one click or a drag places it (one undo step).
        def animations():
            from animations_panel import AnimationsPanel

            def run(operation):
                revision, clips = self.editor.revision, len(self.editor.project.clips)
                try:
                    with command_layer.source(self.editor, "ui"):
                        return operation()
                finally:
                    if self.editor.revision != revision:
                        self._after_edit(revision, clips)
            panel = AnimationsPanel(
                editor=lambda: self.editor, playhead=lambda: self._playhead_ms, run=run,
                selected=lambda: self.timeline.selected_clip_id or "", data_dir=self.data_dir,
                library=lambda: (self.presets.list_presets("motion_title"), self._library_templates()),
                cache_dir=self.cache_dir / "animations")
            panel.statusMessage.connect(self.statusBar().showMessage)
            panel.inserted.connect(lambda placed: self.timeline.set_selected(placed["clip_id"])
                                   if isinstance(placed, dict) and placed.get("clip_id") else None)
            panel.attach_timeline(self.timeline)
            return panel
        manager.add_lazy_panel("animations", "Animations", animations, area=RIGHT)
        manager.dock("animations").setToolTip("Ready animations: cards, numbers, lists, icons, layouts, titles. "
                                              "Double-click or drag one onto the timeline (CapCut: Text templates).")
        for key in ("templates", "recipes", "skills", "effects_browser"):
            manager.dock(key).visibilityChanged.connect(
                lambda visible: self._refresh_library_panels() if visible else None)
        self._side_layout = False  # "side": the Media Bin above Picture and Motion (Settings > Workspace).
        self.left_tabs = PanelTabs(manager, [("project", "Media Bin"), ("inspector", "Picture and Motion"),
                                             ("history", "History")], side=lambda: self._side_layout)
        for name, arrange in self._workspace_layouts().items():
            manager.define(name, arrange)
        bar = QToolBar("Workspaces", self)
        bar.setObjectName("WorkspaceToolbar")
        bar.setMovable(False)
        bar.setFloatable(False)
        bar.toggleViewAction().setVisible(False)  # Always there, as in Premiere: no "hide the workspaces" item.
        # Premiere's header bar: the workspace tabs alone, centred (no text toolbar beside them).
        for index in range(2):
            spacer = QWidget()
            spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            bar.addWidget(spacer)
            if index == 0:
                bar.addWidget(manager.tab_bar)
        self.addToolBar(bar)
        self.workspace_toolbar = bar
        manager.workspaceChanged.connect(self._workspace_changed)

    # Panels built when they first show (add_lazy_panel): asking for one builds it.
    scopes_widget = property(lambda self: self.workspaces.build("scopes"))
    auto_edit_panel = property(lambda self: self.workspaces.build("auto_edit"))

    def _auto_edit_into_vidu(self) -> None:
        """The Auto Edit panel is Vidu's Tools tab (one panel, 17 Nov 2026): never a dock of its own."""
        self.workspaces.dock("auto_edit").hide()
        self.vidu.show("tools")
    learn_panel = property(lambda self: self.workspaces.build("learn"))
    templates_panel = property(lambda self: self.workspaces.build("templates"))
    recipes_panel = property(lambda self: self.workspaces.build("recipes"))
    skills_panel = property(lambda self: self.workspaces.build("skills"))
    vidu_panel = property(lambda self: self.workspaces.build("vidu"))
    brand_kit_panel = property(lambda self: self.workspaces.build("brand_kit"))
    effects_browser_panel = property(lambda self: self.workspaces.build("effects_browser"))
    animations_panel = property(lambda self: self.workspaces.build("animations"))

    def _workspace_layouts(self) -> dict:
        """Default arrangement of each workspace (Window > Workspaces > Reset brings it back)."""
        from workspaces import BOTTOM, HORIZONTAL, LEFT, RIGHT, VERTICAL

        def left_column(m, *, history=True, beside=None):
            m.place("project", LEFT)
            if beside:  # Split before the tabs: Qt adds a panel split off a tabbed one as another tab.
                m.split("project", beside, HORIZONTAL)
            if self._side_layout:
                m.split("project", "inspector", VERTICAL)
                if history:
                    m.tab(["inspector", "history"], front="inspector")
            else:
                m.tab(["project", "inspector", *(["history"] if history else [])], front="project")

        def editing(m):
            m.place("timeline", BOTTOM)
            m.split("timeline", "meters", HORIZONTAL)  # The meters beside the timeline, narrow (row 18).
            m.size(["meters"], [72], HORIZONTAL)
            left_column(m, beside="source")  # Row 8: Source | Program, as in Premiere.
            m.place("properties", RIGHT)  # Premiere 25: the Properties panel right of the Program monitor.
            m.place("text", RIGHT)
            m.place("transcript", RIGHT)
            m.tab(["properties", "text", "transcript"], front="properties")
            width = self.width()  # The Media Bin and the Source monitor share the left area: sized together.
            m.size(["project", "source"], [max(64, round(width * 0.26)), max(64, round(width * 0.22))], HORIZONTAL)
            m.proportion("properties", 0.20, HORIZONTAL)
            m.proportion("timeline", 0.43, VERTICAL)

        def color(m):
            m.place("timeline", BOTTOM)
            m.place("scopes", LEFT)
            m.place("inspector", RIGHT)
            m.proportion("scopes", 0.30, HORIZONTAL)
            m.proportion("inspector", 0.27, HORIZONTAL)
            m.proportion("timeline", 0.32, VERTICAL)

        def audio(m):
            beside_monitor("sound", share=0.26, timeline=0.50, extra=("properties", "inspector"))(m)
            m.split("timeline", "meters", HORIZONTAL)
            m.size(["meters"], [84], HORIZONTAL)

        def beside_monitor(panel, *, share=0.30, timeline=0.40, extra=(), more=None):
            def arrange(m):
                m.place("timeline", BOTTOM)
                m.place("project", LEFT)
                m.tab(["project", "history"], front="project")
                m.place(panel, RIGHT)
                # More panels as tabs beside the main one (step 6: Templates, Recipes, Skills, Memory); ``more``
                # is read when arranging, for panels that come and go (extensions' panels, step 11).
                tabs = tuple(extra) + (tuple(more()) if more is not None else ())
                if tabs:
                    for key in tabs:
                        m.place(key, RIGHT)
                    m.tab([panel, *tabs], front=panel)
                m.proportion("project", 0.22, HORIZONTAL)
                m.proportion(panel, share, HORIZONTAL)
                m.proportion("timeline", timeline, VERTICAL)
            return arrange

        def effects(m):
            beside_monitor("inspector", share=0.30, extra=("properties",))(m)
            m.split("project", "effects_browser", VERTICAL)  # Row 20: Effects & Presets below the Media Bin.

        return {"Editing": editing, "Color": color,
                "Effects": effects,
                "Audio": audio,
                "Graphics": beside_monitor("text", share=0.32, extra=("inspector", "properties", "templates",
                                                                      "brand_kit", "animations"),
                                           more=self._extension_panel_keys),
                "Captions": beside_monitor("captions", share=0.34, timeline=0.45,
                                           extra=("transcript", "properties", "inspector", "text", "templates")),
                "Auto Edit": beside_monitor("vidu", share=0.36, extra=("recipes", "skills", "brand_kit")),
                "Learn": beside_monitor("learn", share=0.45, timeline=0.32, extra=("vidu",))}

    def _build_window_menu(self) -> None:
        """Window: every panel (shown / hidden) and the workspaces, as in Premiere."""
        from workspaces import WORKSPACES
        window_menu = self.menuBar().addMenu("Window")
        self.window_menu = window_menu
        chooser = window_menu.addMenu("Workspaces")
        group = QActionGroup(self)
        group.setExclusive(True)
        self._workspace_actions = {}
        for index, name in enumerate(WORKSPACES):
            action = self._action(f"{name} Workspace", lambda name=name: self.switch_workspace(name), f"Alt+Shift+{index + 1}")
            action.setCheckable(True)
            action.setData(name)
            action.setChecked(name == self.workspaces.current)
            group.addAction(action)
            chooser.addAction(action)
            self._workspace_actions[name] = action
        chooser.addSeparator()
        chooser.addAction(self._action("Reset This Workspace", self.reset_workspace))
        chooser.addAction(self._action("Reset All Workspaces", lambda: self.reset_workspace(everything=True)))
        window_menu.addSeparator()
        for key in ("project", "source", "inspector", "properties", "captions", "transcript", "text", "sound", "meters",
                    "history", "timeline", "scopes", "learn", "templates", "recipes", "skills", "vidu",
                    "brand_kit", "effects_browser", "animations"):
            toggle = self.workspaces.dock(key).toggleViewAction()
            toggle.setProperty("cutroom_command", f"panel_{key}")  # Documented in ui_command_catalog.
            window_menu.addAction(toggle)

    def switch_workspace(self, name: str) -> None:
        self.workspaces.switch(name)

    def reset_workspace(self, *, everything: bool = False) -> None:
        if everything:
            self.workspaces.reset_all()
        else:
            self.workspaces.reset()
        self.statusBar().showMessage("All workspaces reset to their arrangements." if everything else
                                     f"{self.workspaces.current} workspace reset to its arrangement.")

    def _workspace_changed(self, name: str) -> None:
        for action in getattr(self, "_workspace_actions", {}).values():
            action.setChecked(action.data() == name)
        if name == "Learn":
            self.learn_panel.refresh()
        self.statusBar().showMessage(f"{name} workspace. Drag a panel's title to move it; Window > Workspaces > "
                                     "Reset brings the arrangement back.")

    def _auto_edit_action(self, key: str) -> None:
        """Auto Edit panel buttons run the same commands as their menu entries."""
        actions = {"pauses": self.find_pauses_dialog, "speech_cleanup": self.speech_cleanup_dialog,
                   "transcript_cut": self.cut_by_transcript_dialog, "auto_captions": self.auto_captions_dialog,
                   "transcribe": self.transcribe_dialog, "captions_from_transcript": self.captions_from_transcript,
                   "reframe": self.reframe_dialog, "isolate": self.isolate_subject_dialog,
                   "loudness": self.normalize_loudness, "ducking": self.audio_ducking,
                   "audio_cleanup": self.audio_cleanup_selected}
        action = actions.get(key)
        if action is not None:
            action()

    def _build_extension_actions(self) -> None:
        picture = self.menuBar().addMenu("Picture and Motion")
        for text, callback, key in (
            ("Clip Properties", self.show_inspector, None),
            ("Scopes...", self.show_scopes, None),
            ("Asset Library...", self.show_asset_library, None),
            ("Replace Fonts...", self.replace_fonts_dialog, None),
            ("Blend Mode...", self.blend_mode_dialog, None),
            ("Add Text / Lower Third...", lambda: self.add_graphic("text"), None),
            ("Add Rectangle...", lambda: self.add_graphic("rectangle"), None),
            ("Add Bezier Path…", lambda: self.add_graphic("path"), None),
            ("Add Ellipse...", lambda: self.add_graphic("ellipse"), None),
            ("Add Noise Texture Background...", lambda: self.add_graphic("noise"), None),
            ("Add Particles (snow / sparkles)...", lambda: self.add_graphic("particles"), None),
            # Plan v2 Phase C, the generators (generator_dialogs.py): data-only template instances the engine draws.
            ("Chart...", self.chart_dialog, None),
            ("Counter...", self.counter_dialog, None),
            ("Callout...", self.callout_dialog, None),
            ("Kinetic Type...", self.kinetic_type_dialog, None),
            ("Map...", self.map_dialog, None),  # Plan v2 Phase C "Animated documentary maps" (maps.py).
            # X5 / R20 (engines.py, engines_dialog.py): Remotion or HyperFrames, installed by the owner himself.
            ("Insert Motion Graphics (Remotion / HyperFrames)...", self.insert_motion_graphics, None),
            ("Isolate Subject (blur / remove background)...", self.isolate_subject_dialog, None),
            ("Put Behind the Speaker", self.put_title_behind_speaker, None),
            # Plan v2 Phase C "Object Mask" (object_mask.py): click an object on the monitor; it is followed.
            ("Mask an Object...", self.mask_object_dialog, None),
            ("Add a Point to the Object Mask", lambda: self.mask_object_dialog(add_point=True), None),
            # Plan v2 Phase C "Remove Object / Clean Plate" (clean_plate.py): render-and-replace, no model.
            ("Remove Masked Object...", self.remove_masked_object, None),
            # Phase E wave 3 batch R (generate.py): the generation gate, then Gemini; Paid or Mixed videos only.
            ("Generate B-roll Picture...", self.generate_broll_picture, None),
            # Plan v2 B6 (section 6.5 rows 3-4, 6, 13): motion presets, springs, Draw On, static logo removal.
            ("Draw On (reveal over time)...", self.draw_on_dialog, None),
            ("Motion Preset (Enter / Exit / Move / Back-out)...", self.motion_preset_dialog, None),
            ("Spring Motion...", self.spring_dialog, None),
            # Plan v2 B6 (section 6.5 rows 11-12): motion personalities, cue on word, still cut-outs.
            ("Motion Personality...", self.motion_personality_dialog, None),
            ("Cue on Word...", self.cue_on_word_dialog, None),
            ("Cut Out Picture Subject (transparent PNG)", self.cut_out_picture_subject, None),
            ("Remove Static Logo...", self.remove_logo_dialog, None),
            ("Keyframe Shape Path at Playhead", self.keyframe_shape_path, None),
            ("Clear Shape Path Keyframes", self.clear_shape_path_keyframes, None),
            ("Add Adjustment Layer", self.add_adjustment_layer, None),
            ("Track Matte...", self.track_matte_dialog, None),
            ("Match Colour to Reference Clip...", self.match_colour_dialog, None),
            ("Auto White Balance (grey world)", self.auto_white_balance, None),
        ):
            picture.addAction(self._action(text, callback, key))
        # OWNER_REQUESTS 118: the Animations panel, first in this menu (the main toolbar has no room left: a button
        # there cut off Self-Test at 1 400 px, tests/test_docking_workspaces).
        self.animations_action = self._action("Animations...", lambda: (self.workspaces.show_panel("animations"),
                                                                        self.workspaces.build("animations")))
        self.animations_action.setIconText("Animations")
        self.animations_action.setToolTip("Ready animations: cards, numbers, lists, icons, layouts and titles to put "
                                          "on the timeline with one click.")
        picture.insertAction(picture.actions()[0], self.animations_action)
        picture.addSeparator()
        picture.addAction(self._action("Nest Selected Layers...", self.nest_selected_layers, scope="timeline"))
        picture.addAction(self._action("Open Selected Composition", self.open_selected_composition, scope="timeline"))
        picture.addAction(self._action("Sequence Motion Blur...", self.configure_motion_blur, scope="timeline"))
        for text, mode, key in (
            ("Fit to Canvas", "fit", None),
            ("Fill Canvas", "fill", None),
            ("Reset Transform", "reset", None),
        ):
            picture.addAction(self._action(
                text, lambda _checked=False, mode=mode: self.apply_clip_framing(mode), key, scope="timeline"
            ))
        picture.addSeparator()
        preset_menu = picture.addMenu("Presets")
        for text, callback, key, scope in (
            ("Save Selected Graphic as Title Preset...", self.save_title_preset, None, "timeline"),
            ("Save Selected Effect as Preset...", self.save_effect_preset, None, "timeline"),
            ("Install Effect Package...", self.install_effect_package_dialog, None, "global"),
            ("Save as Effect Package...", self.save_effect_package_dialog, None, "timeline"),
            ("Link or Expression for Value...", self.link_expression_dialog, None, "timeline"),
            ("Re-bake Links and Expressions", self.rebake_expressions_action, None, "timeline"),
            ("Apply Title Preset...", self.apply_title_preset, None, "global"),
            ("Apply Effect Preset...", self.apply_effect_preset, None, "timeline"),
            ("Manage Presets...", self.manage_presets, None, "global"),
            ("Insert Starter Motion Title...", self.insert_starter_title, None, "global"),
            ("Save Selection as Motion Title Template...", lambda: self.save_motion_template("motion_title"), None, "timeline"),
            ("Save Selection as Library Template...", self.save_library_template, None, "timeline"),
            ("Insert Motion Title Template...", self.insert_motion_template, None, "global"),
            ("Create Transition Template...", self.create_transition_template, None, "global"),
            ("Apply Transition Template...", self.apply_transition_template, None, "timeline"),
            ("Save Text as Caption Template...", lambda: self.save_motion_template("caption"), None, "timeline"),
            ("Create Editable Captions from Sidecar...", self.create_editable_captions, None, "global"),
            ("Restyle All Captions from Selected", self.restyle_captions_from_selected, None, "timeline"),
        ):
            preset_menu.addAction(self._action(text, callback, key, scope=scope))
        auto_menu = self.menuBar().addMenu("Auto Edit")
        auto_menu.addAction(self._action("Protected Source Ranges...", self.manage_source_protection, None,
                                         scope="timeline"))  # Switched on: owner's answer X1, 12 Nov 2026.
        for title, callback in (
            ("Analyze Selected Source Activity...", self.analyze_source_activity),
            ("Draft a Short from Selected Source...", self.draft_short),
        ):
            action = self._action(title, callback, None, scope="timeline")
            action.setEnabled(False)
            action.setToolTip("Under development; unavailable until analysis and draft saving are verified.")
            auto_menu.addAction(action)
        auto_menu.addAction(self._action("Plan an Edit with AI...", lambda: self.auto_edit.ask_goal()))
        # Owner's request 73: one Complete Edit (the numbered steps stay in the Auto Edit panel).
        # Vidu and Complete Edit are one (the owner, 17 Nov 2026): the Vidu chat is the one way in.
        auto_menu.addAction(self._action("Complete Edit...", lambda: self.vidu.show_chat()))
        # Plan v2 Phase C "Resumable Complete Edit" (P16, 37): a Complete Edit a crash or a close left unfinished.
        auto_menu.addAction(self._action("Resume Complete Edit...", lambda: self.auto_edit.resume_complete_edit()))
        # The owner, 18 Nov 2026: "I need to give collective videos over night to edit" (vidu_overnight.py).
        auto_menu.addAction(self._action("Edit Videos Overnight...", self.edit_overnight))
        # Request 133 (1 Dec 2026): a video put in Videos\Cutroom In comes out edited in Videos\Cutroom Out.
        self.in_folder_action = self._action("Edit Every Video Put in 'Cutroom In'", self.toggle_in_folder)
        self.in_folder_action.setCheckable(True)
        auto_menu.addAction(self.in_folder_action)
        # Decision 84 (21 Nov 2026): his three Nafay 3D skills, run as they are (skill_runner; the Vidu chat too).
        import ui_icons
        skills_menu = auto_menu.addMenu("Vidu Skills (Nafay 3D)")
        for title, skill, icon in (("Faceless Short from a Topic...", "faceless-shorts", "sparkles"),
                                   ("Clips from a Stream or Long Video...", "stream-clips", "scissors"),
                                   ("Edit with the AI Video Editor Skill...", "ai-video-editor", "wand-sparkles")):
            action = self._action(title, lambda skill=skill: self.vidu.menu_skill(skill))
            action.setIcon(ui_icons.icon(icon))
            skills_menu.addAction(action)
        stop_skill = self._action("Stop the Skill Run",
                                  lambda: self.statusBar().showMessage(f"Vidu: {self.vidu.cancel_skill()}"))
        stop_skill.setIcon(ui_icons.icon("circle-stop"))
        skills_menu.addAction(stop_skill)
        # Wave 2 of decision 84 (style_library_panel.py): his 62 styles with their previews; a story or a clone.
        def open_styles(clone: bool) -> None:
            import style_library_panel
            style_library_panel.open_panel(self, clone=clone)
        for title, clone, icon in (("Style Library (Nafay 3D)...", False, "gallery-thumbnails"),
                                   ("Clone from a Screenshot...", True, "image")):
            action = self._action(title, lambda clone=clone: open_styles(clone))
            action.setIcon(ui_icons.icon(icon))
            auto_menu.addAction(action)
        auto_menu.addAction(self._action("Clean a Talk with Rules (no model)", lambda: self.auto_edit.rules()))
        # Plan v2 Phase C, the Highlight and hook finder (R17, R18, X2): the Shorts inside the long video.
        auto_menu.addAction(self._action("Find Shorts...", self.find_shorts))
        # Plan v2 Phase C, "Script and multi-take assembly": the best take of each script line on the timeline.
        auto_menu.addAction(self._action("Assemble from Script...", self.assemble_from_script))
        # Plan v2 Phase C "Semantic media index and B-roll proposals" (semantic_index.py, broll.py, broll_dialog.py).
        auto_menu.addAction(self._action("Find Shots...", self.find_shots_dialog))
        auto_menu.addAction(self._action("Propose B-roll...", self.propose_broll_dialog, scope="timeline"))
        # Phase E wave 1, batch D (chapters.py): chapters from the transcript and the recognised verses.
        auto_menu.addAction(self._action("Make Chapters...", self.make_chapters_dialog, scope="timeline"))
        auto_menu.addAction(self._action("Auto Edit Model Settings...", lambda: self.auto_edit.model_settings()))
        local_setup = self._action("Set Up Local AI...", lambda: self.auto_edit.setup_local())
        local_setup.setVisible(False)  # Cutroom's own llama.cpp model is hidden (the owner, 17 Nov 2026).
        auto_menu.addAction(local_setup)
        auto_menu.addAction(self._action("Watch Folders...", lambda: self.auto_edit.watch_folders()))
        auto_menu.addAction(self._action("Review Queue...", lambda: self.auto_edit.review_queue()))
        auto_menu.addAction(self._action("What Auto Edit Learned...", lambda: self.auto_edit.learned()))
        # AI edits apply directly (owner's decisions P18, Q5, X2): what the latest one changed, and the way back.
        auto_menu.addAction(self._action("What Changed and Why...", lambda: self.auto_edit.what_changed()))
        # Plan v2 Phase C "Review player" (review_player.py): every cut at full speed from the source files.
        auto_menu.addAction(self._action("Review Cuts (Fast)...", self.review_cuts, scope="timeline"))
        # Plan v2 B5 (section 6.4 row 3): the changes overlay on the timeline, with the "What changed" list.
        self.ai_changes_action = self._action("Show AI Changes on Timeline",
                                              lambda: self.ai_changes().toggle(self.ai_changes_action.isChecked()))
        self.ai_changes_action.setCheckable(True)
        self.ai_changes_action.setChecked(True)
        self.ai_changes_action.setToolTip("What the latest AI edit added, removed or changed, drawn over the "
                                          "timeline with the reason of each step and the checks' open notes; the "
                                          "list beside it seeks on click.")
        auto_menu.addAction(self.ai_changes_action)
        auto_menu.addAction(self._action("Restore AI Checkpoint...", self.restore_ai_checkpoint))
        auto_menu.addAction(self._action("Remember This...", lambda: self.vidu.handle("memory_new")))
        auto_menu.addSeparator()
        recipes_menu = auto_menu.addMenu("Recipes")  # Saved command chains (recipes.py; the Recipes panel too).
        for title, callback in (("Save Latest Changes as Recipe...", self.save_recipe_from_history),
                                ("Run Recipe...", self.run_recipe), ("Import Recipe...", self.import_recipe),
                                ("Run Recipe on Files...", lambda: self.auto_edit.run_recipe_on_files())):
            recipes_menu.addAction(self._action(title, callback))
        editing = self.menuBar().addMenu("Editing Tools")
        for text, callback in (("Slip Selected...", self.slip_selected),
                               ("Roll to Playhead", self.roll_selected),
                               ("Slide Selected...", self.slide_selected),
                               ("Ripple Trim to In / Out...", self.ripple_trim_selected),
                               ("Add Marker...", self.add_marker),
                               ("Manage Markers...", self.manage_markers),
                               ("Rename Clip...", self.rename_selected_clip)):
            editing.addAction(self._action(text, callback, scope="timeline"))
        editing.addSeparator()
        editing.addAction(self._action("Add Transition at Cut...", self.add_transition_at_cut, "Ctrl+D", scope="timeline"))
        editing.addAction(self._action("Clip Speed...", self.set_selected_speed, "Ctrl+R", scope="timeline"))
        editing.addAction(self._action("Speed Ramp (stepped)...", self.speed_ramp_dialog, scope="timeline"))
        editing.addAction(self._action("Smooth Speed Ramp (render new media)...", self.smooth_ramp_dialog, scope="timeline"))
        editing.addAction(self._action("Enable / Disable Clip", self.toggle_selected_enabled, "Shift+E", scope="timeline"))
        editing.addAction(self._action("Multicam: Cut to Angle at Playhead...", self.cut_to_angle_dialog, scope="timeline"))
        editing.addAction(self._action("Multicam: Show Angles at Playhead...", self.show_angles_dialog, scope="timeline"))
        # Speaker detection (speakers.py): who speaks when, captions per speaker, a multicam edit that follows them.
        editing.addAction(self._action("Detect Speakers...", self.detect_speakers_dialog, scope="timeline"))
        editing.addAction(self._action("Show Speakers on Captions...", self.speaker_captions_dialog, scope="timeline"))
        editing.addAction(self._action("Multicam: Follow Speakers...", self.follow_speakers_dialog, scope="timeline"))
        editing.addAction(self._action("Nudge Clip Left One Frame", lambda: self.nudge_selected(-1), "Alt+Left", scope="timeline"))
        editing.addAction(self._action("Nudge Clip Right One Frame", lambda: self.nudge_selected(1), "Alt+Right", scope="timeline"))
        editing.addAction(self._action("Sync Clip to Reference by Sound...", self.sync_by_sound_dialog, scope="timeline"))
        editing.addAction(self._action("Sync Clip to Reference by Timecode...", self.sync_by_timecode_dialog, scope="timeline"))
        editing.addAction(self._action("Find Pauses in Selected Clip...", self.find_pauses_dialog, scope="timeline"))
        # Plan v2 B5 row 8: a screen recording's first pass without a model (planner.first_pass).
        editing.addAction(self._action("Cut Black and Speed Up Frozen Parts...", self.first_pass_dialog,
                                       scope="timeline"))
        editing.addAction(self._action("Speed Up Quiet Parts...", self.speed_up_quiet_parts_dialog, scope="timeline"))
        editing.addAction(self._action("Clean Up Speech (fillers, repeats, noise)...", self.speech_cleanup_dialog, scope="timeline"))
        editing.addAction(self._action("Create Editable Captions from Transcript", self.captions_from_transcript, scope="timeline"))
        editing.addAction(self._action("Auto Captions (transcribe + word-highlighted captions)...", self.auto_captions_dialog,
                                       "Ctrl+Shift+C", scope="timeline"))
        editing.addAction(self._action("Quran Verse Captions...", self.quran_captions_dialog, scope="timeline"))
        editing.addAction(self._action("Re-time Caption Words", self.retime_caption_words, scope="timeline"))
        editing.addAction(self._action("Reframe for Vertical / Shorts (fill the frame, follow the subject)...",
                                       self.reframe_dialog, "Ctrl+Alt+V", scope="timeline"))
        editing.addAction(self._action("Stabilize Clip (render new media)...", self.stabilize_selected, scope="timeline"))
        editing.addAction(self._action("Reverse Clip (render new media)", self.reverse_selected, scope="timeline"))
        editing.addAction(self._action("Cut by Transcript...", self.cut_by_transcript_dialog, scope="timeline"))
        editing.addAction(self._action("Insert Source at Playhead", lambda: self.three_point_edit("insert"), ",", scope="timeline"))
        editing.addAction(self._action("Freeze Frame at Playhead", self.freeze_frame_at_playhead, "Shift+F", scope="timeline"))
        self.unlink_action = self._action("Separate Audio from Video (Unlink)", self.unlink_selected_audio, "Ctrl+L",
                                          scope="timeline")
        self.link_action = self._action("Join Audio and Video Again (Link)", self.link_selected_audio, "Ctrl+Shift+L",
                                        scope="timeline")
        editing.addAction(self.unlink_action)
        editing.addAction(self.link_action)
        editing.addAction(self._action("Add Volume Key at Playhead...", self.add_volume_key, scope="timeline"))
        editing.addAction(self._action("Clear Volume Keys", self.clear_volume_keys, scope="timeline"))
        editing.addAction(self._action("Overwrite Source at Playhead", lambda: self.three_point_edit("overwrite"), ".", scope="timeline"))
        editing.addAction(self._action("Audio Cleanup...", self.audio_cleanup_selected, scope="timeline"))
        editing.addAction(self._action("Reduce Echo (De-reverb)...", self.reduce_echo_selected, scope="timeline"))
        editing.addAction(self._action("Remove Background Music...", self.remove_background_music, scope="timeline"))
        editing.addAction(self._action("Play / Pause", self._play_pause_focused, "Space", scope="playback"))
        editing.addAction(self._action("Selection Tool", lambda: self.timeline.set_tool("select"), "V", scope="timeline"))
        editing.addAction(self._action("Razor Tool", lambda: self.timeline.set_tool("razor"), "C", scope="timeline"))
        editing.addAction(self._action("Type Tool", lambda: self.timeline.set_tool("type"), "T", scope="playback"))
        for title, tool, key in (("Track Select Tool", "track_select", "A"), ("Ripple Edit Tool", "ripple", "B"),
                                 ("Rolling Edit Tool", "roll", "N"), ("Hand Tool", "hand", "H"),
                                 ("Zoom Tool", "zoom", "Z")):
            editing.addAction(self._action(title, lambda _checked=False, tool=tool: self.timeline.set_tool(tool), key,
                                           scope="timeline"))
        for text, callback, shortcut in (
            ("Shuttle Backward", lambda: self.shuttle(-1), "J"),
            ("Pause Playback", self.pause_playback, "K"),
            ("Play Forward", lambda: self.shuttle(1), "L"),
        ):
            editing.addAction(self._action(text, callback, shortcut, scope="timeline"))
        learn = self.menuBar().addMenu("Learn")
        learn.addAction(self._action("Learn Style from Many References...", self.learn_style_from_references))
        learn.addAction(self._action("Learn Style from Reference Video...", self.learn_style_from_video))
        learn.addAction(self._action("Learn Style from This Timeline...", self.learn_style_from_timeline))
        learn.addAction(self._action("Learn Creator Style from Folder of Videos...", self.learn_style_from_folder))
        learn.addAction(self._action("Teach a Style...", lambda: self.learn_panel.teach_style()))
        learn.addAction(self._action("Edit Style Notes and Rules...", self.edit_style_notes))
        learn.addAction(self._action("Read Style Notes with AI...", self.read_style_notes_with_ai))
        learn.addAction(self._action("Compare Timeline to Style...", self.compare_to_style))
        learn.addAction(self._action("Export Style Package...", self.export_style_package))
        learn.addAction(self._action("Import Style Package...", self.import_style_package))
        learn.addAction(self._action("Fonts and Their Licences...", self.show_font_licences))
        learn.addAction(self._action("Export Style as Skill...", self.export_style_as_skill))
        # Phase E wave 2 batch N (skill_capture.py): the owner's own recent edit as a reviewed skill.
        learn.addAction(self._action("Save My Last Edit as a Skill...", self.save_last_edit_as_skill))
        learn.addAction(self._action("Compare Skill and Team Results (A/B)...", self.compare_ab_results))
        learn.addAction(self._action("Style Profiles and Decision Log...", self.show_style_profiles))
        self.extensions_menu = self.menuBar().addMenu("Extensions")
        self._build_window_menu()
        settings = self.menuBar().addMenu("Settings")
        settings.addAction(self._action("Search Commands...", lambda: self.commands.show_palette(), "Ctrl+Shift+P"))
        settings.addAction(self._action("Keyboard Shortcuts...", lambda: self.commands.show_shortcut_editor()))
        settings.addAction(self._action("Preferences...", self.show_preferences, "Ctrl+,"))
        self.side_by_side_action = self._action("Workspace: Media Bin Above Picture and Motion",
                                                lambda: self.set_workspace_layout("side" if self.side_by_side_action.isChecked() else "tabs"))
        self.side_by_side_action.setCheckable(True)
        self.side_by_side_action.setToolTip("Show the Media Bin and Picture and Motion at the same time (like Premiere's "
                                            "Project and Effect Controls) instead of tabs.")
        settings.addAction(self.side_by_side_action)
        settings.addAction(self._action("System Capabilities...", self.show_capabilities))
        settings.addAction(self._action("Connections...", self.show_connections))
        help_menu = self.menuBar().addMenu("Help")
        help_menu.addAction(self.self_test_action)
        help_menu.addAction(self._action("Open Self-Test Reports", self.open_self_test_reports))
        help_menu.addAction(self._action("Export Last Self-Test for Claude Code", self.export_last_self_test))
        help_menu.addSeparator()
        help_menu.addAction(self._action("Issue Reports", self.open_issue_reports))
        self.crash_report_action = self._action("Save a Crash Report...", self.save_crash_report)
        self.crash_report_action.setToolTip("A ZIP for fixing a problem: you see every file in it first; no keys, "
                                            "recordings or media, and nothing is sent anywhere.")
        help_menu.addAction(self.crash_report_action)
        help_menu.addSeparator()
        help_menu.addAction(self._action("What Cutroom Can Do", self.show_what_cutroom_can_do))

    @staticmethod
    def _seconds_spin(name: str) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setDecimals(3)
        spin.setRange(0, 604800)
        spin.setSingleStep(1 / 30)
        spin.setMaximumWidth(115)
        spin.setAccessibleName(name)
        return spin

    def _timecode_twin(self, spin: QDoubleSpinBox, holder: QWidget) -> TimecodeEdit:
        """UI_GAP_LIST row 5: a timecode field shown in place of a seconds box. The box stays, hidden, as the value
        the window reads and scripts set; each follows the other, and a typed time with Enter acts as finishing
        the box."""
        edit = TimecodeEdit(fps=30)
        edit.setAccessibleName(spin.accessibleName())
        edit.set_range(0, round(spin.maximum() * 1000))
        edit.set_ms(round(spin.value() * 1000))
        spin.valueChanged.connect(lambda value: edit.set_ms(round(value * 1000)))

        def typed(ms: int) -> None:
            spin.setValue(ms / 1000)
            spin.editingFinished.emit()
        edit.valueChanged.connect(typed)
        edit.refused.connect(self.statusBar().showMessage)
        spin.setParent(holder)
        spin.hide()
        return edit

    def _show_source_range(self, source) -> None:
        """The Source In / Out fields show this source's range, in frames of its own rate."""
        rate = source.fps if source.fps and source.fps > 0 else self.editor.project.fps
        for edit in (self.source_in_edit, self.source_out_edit):
            try:
                edit.set_fps(rate)
            except ValueError:
                edit.set_fps(self.editor.project.fps)
        self.source_in_spin.setValue(source.source_in_ms / 1000)
        self.source_out_spin.setValue((source.source_out_ms or source.duration_ms) / 1000)

    def _build_status(self) -> None:
        self.job_label = QLabel("")
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setMaximumWidth(150)
        self.cancel_button = QPushButton("Cancel Job")
        self.cancel_button.clicked.connect(lambda: self.job.cancel() if self.job else None)
        self.retry_button = QPushButton("Retry Export")
        self.retry_button.clicked.connect(self.retry_export)
        self.retry_button.hide()
        self.open_folder_button = QPushButton("Open Folder")
        self.open_folder_button.setToolTip("Open the folder of the completed export.")
        self.open_folder_button.clicked.connect(self._open_export_folder)
        self.open_folder_button.hide()
        for widget in (self.job_label, self.progress_bar, self.cancel_button, self.retry_button, self.open_folder_button):
            self.statusBar().addPermanentWidget(widget)
        self.progress_bar.hide()
        self.cancel_button.hide()
        self.proxy_label = QLabel("")
        self.proxy_label.setToolTip("Preview proxies being made in the background for heavy video (Settings > Preferences).")
        self.statusBar().addPermanentWidget(self.proxy_label)
        self.gpu_label = QLabel("GPU: not tested yet")
        self.gpu_label.setToolTip("Hardware video encoding for preview playback. Settings > Preferences.")
        self.statusBar().addPermanentWidget(self.gpu_label)
        self.last_save_label = QLabel("Not saved")
        self.statusBar().addPermanentWidget(self.last_save_label)
        self.statusBar().addPermanentWidget(QLabel("Autosave (s)"))
        self.autosave_interval = QSpinBox()
        self.autosave_interval.setRange(15, 3600)
        self.autosave_interval.setValue(60)
        self.autosave_interval.setAccessibleName("Autosave interval in seconds")
        self.statusBar().addPermanentWidget(self.autosave_interval)
        self.statusBar().showMessage("Ready. Import media or open a project.")

    def _refresh(self) -> None:
        self._refreshing = True
        self._echo_wanted_check()  # Decision 48: Reduce Echo for a file the owner chose before it was placed.
        project = self.editor.project
        for spin, edit, value in ((self.timeline_in_spin, self.timeline_in_edit, project.timeline_in_ms),
                                  (self.timeline_out_spin, self.timeline_out_edit,
                                   project.timeline_out_ms or project.duration_ms)):
            spin.blockSignals(True)
            spin.setValue(value/1000)
            spin.blockSignals(False)
            edit.set_fps(project.fps)
            edit.set_ms(value)
        if self._preview_revision != self.editor.revision:
            self.range_status.setText("Timeline range: not prepared / changed")
        try:
            from composition_data import iter_sources
            paths = [source.path for source in iter_sources(project) if source.path]
            protect_paths(self.cache_dir, paths)
            self.live_preview.protect_paths(paths)
        except OSError:
            self._cache_pin_error = True
            logging.getLogger("cutroom").exception("Cache-source protection failed; eviction is disabled")
        self.setWindowTitle(f"{'* ' if self.editor.dirty else ''}{project.name} - Cutroom Local")
        selected_source = self._selected_source
        # The bin lists the files: media and imported Lottie animations (graphics with a file), not titles.
        external_sources = [source for source in project.sources if source.media_type != "Graphic" or source.is_lottie]
        self._fill_media_table(external_sources, [selected_source])
        self.media_bin.restore_entries(MediaEntry(Path(s.path), s.media_type) for s in external_sources)
        self.file_count.setText(f"Files in Media Bin: {len(external_sources)}")
        self._refresh_bins(external_sources)
        self._filter_media()
        shown = self.source_monitor.source_id
        in_source = next((source for source in external_sources if source.id == shown), None) if shown else None
        if shown and in_source is None:
            self.source_monitor.clear()  # Its item left the project (another project, a deletion, an undo).
        elif in_source is not None:
            self.source_monitor.show_range(in_source)  # The marks as the project has them (undo, redo, typed).
        range_id = self._range_source_id()
        selected = next((source for source in external_sources if source.id == range_id), None)
        if selected:
            self._show_source_range(selected)
        entries = [(f"{track.name} ({track.kind})", track.id) for track in project.tracks]
        for combo in (self.track_combo, self.clip_track):
            if [(combo.itemText(i), combo.itemData(i)) for i in range(combo.count())] == entries:
                continue  # Unchanged tracks: an open list is not reset by an unrelated refresh.
            previous = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            for text, track_id in entries:
                combo.addItem(text, track_id)
            index = combo.findData(previous)
            if index >= 0:
                combo.setCurrentIndex(index)
            combo.blockSignals(False)
        if project.sequence_name != self._heights_sequence:  # Another sequence: its own row heights.
            self._heights_sequence = project.sequence_name
            self.timeline.restore_heights(self._sequence_track_heights.get(project.sequence_name, {}))
        self.timeline.set_project(project)
        self.timeline.set_playhead(self._playhead_ms)
        self.timeline.set_master_gain(getattr(project, "master_gain_db", 0.0))
        self._refresh_captions_panel()
        self._refresh_transcript_panel()
        self._refresh_sequence_tabs()
        self._clip_selected(self.timeline.selected_clip_id)
        self._track_selected()
        self.preview.fps = project.frame_rate
        self.playhead_edit.set_fps(project.fps)
        self.playhead_edit.set_range(0, max(0, project.duration_ms))
        for spin in (self.playhead_spin, self.start_spin, self.in_spin, self.out_spin):
            spin.setSingleStep(float(1 / project.frame_rate))
        self.undo_action.setEnabled(self.editor.can_undo)
        self.redo_action.setEnabled(self.editor.can_redo)
        self._refresh_history()
        if self._mode == "timeline" and self._preview_revision != self.editor.revision:
            if self.editor.project.clips:
                # Keep the paused frame visible while an updated frame renders;
                # preparing playback remains a separate asynchronous action.
                self.preview.invalidate_timeline(self.editor.project.duration_ms, self._playhead_ms)
                if not self.live_playback.playing:
                    self.statusBar().showMessage(
                        "Timeline changed. Showing the paused frame at the playhead; Play (Space) streams it live."
                    )
            else:
                self.preview.clear("Timeline changed. Add media to view the current edit.")
        self._refreshing = False
        self._queue_waveforms()
        self._queue_thumbnails()
        self._queue_auto_proxies()
        self._queue_vision()
        self._update_canvas_context()
        if self._mode == "timeline" and self._preview_revision != self.editor.revision and self.editor.project.clips:
            self._request_live_frame()

    def showEvent(self, event) -> None:
        """First show arranges the panels in proportion to the real window size when nothing was restored."""
        super().showEvent(event)
        if self._workspace_restored or self._workspace_defaults_applied:
            return
        self._workspace_defaults_applied = True
        self.workspaces.apply_default()

    def _fill_media_table(self, external_sources, selected_ids) -> None:
        """The Media Bin's rows (in the list's sort order, every column) and the grid's pictures, row for row."""
        from PySide6.QtCore import QItemSelectionModel
        from media_bin_grid import MediaTile
        from media_bin_view import COLUMN_KEYS, colour_line, column_text, short_duration, source_summary, used_counts
        from project import MEDIA_LABELS
        used = used_counts(self.editor.project)
        ordered = self.media_table.order_sources(external_sources, used)
        tiles = []
        self.media_table.blockSignals(True)
        self.media_table.clearSelection()
        self.media_table.setRowCount(len(ordered))
        for row, source in enumerate(ordered):
            missing = not Path(source.path).is_file()
            verdict = None if missing else self.content_policy.verdict(source.path)
            policy = "" if verdict is None or verdict.usable else verdict.status
            name = source.name + {"held": "  (held: confirm before use)", "blocked": "  (blocked: content policy)"}.get(
                policy, "")
            tooltip = source.path
            if missing:
                tooltip += "\nMissing media - use Relink Selected Media."
            else:
                tooltip += f"\nDuration: {time_text(source.duration_ms)}"
            if source.warning:
                tooltip += "\n" + source.warning
            colour = colour_line(source)  # C20: "Colour: Sony S-Log3 ... (chosen by you)", and why it cannot be.
            if colour:
                tooltip += "\n" + colour
            if policy:
                tooltip += ("\nHeld by the content check (borderline score): look at it, then File > Confirm Held "
                            "Media Content." if policy == "held" else
                            "\nBlocked: Cutroom does not edit nude or sexually explicit content.")
            if source.label:
                tooltip += f"\nLabel: {source.label.capitalize()}"
            if source.bin:
                tooltip += f"\nBin: {source.bin}"
            count = used.get(source.id, 0)
            texts = [name, source.media_type] + [column_text(key, source, count) for key in COLUMN_KEYS[2:]]
            for column, text in enumerate(texts):
                item = QTableWidgetItem(text)
                if source.label:
                    tint = QColor(MEDIA_LABELS[source.label])
                    tint.setAlpha(70)
                    item.setBackground(tint)
                item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                item.setData(Qt.ItemDataRole.UserRole, source.id)
                if missing:
                    item.setForeground(theme_color("state.danger"))
                if policy:
                    item.setForeground(theme_color("state.warning" if policy == "held" else "state.danger"))
                item.setToolTip(tooltip)
                if column == 0 and source.id in self._thumbnails:
                    item.setIcon(QIcon(self._thumbnails[source.id]))
                self.media_table.setItem(row, column, item)
            if source.id in selected_ids:
                flags = QItemSelectionModel.SelectionFlag
                index = self.media_table.model().index(row, 0)
                if not self.media_table.selectionModel().hasSelection():
                    self.media_table.selectionModel().setCurrentIndex(index, flags.NoUpdate)
                self.media_table.selectionModel().select(index, flags.Select | flags.Rows)
            tiles.append(MediaTile(
                source.id, name, source.media_type, "" if source.media_type == "Image" else
                short_duration(source.duration_ms), MEDIA_LABELS[source.label] if source.label else "",
                self._thumbnails.get(source.id, ""), "missing" if missing else policy, tooltip,
                source_summary(source, count)))
        self.media_table.blockSignals(False)
        if hasattr(self, "media_browser"):
            self.media_browser.set_tiles(tiles)

    def _resort_media(self) -> None:
        """A column title was clicked: the same media in the new order, the selection kept."""
        selected = self.media_table.selected_source_ids() or [self._selected_source]
        self._fill_media_table([s for s in self.editor.project.sources if s.media_type != "Graphic" or s.is_lottie],
                               selected)
        self._filter_media()

    def _refresh_bins(self, sources) -> None:
        """Bin filter entries: every bin and its parent folders, indented by depth."""
        paths = set()
        for source in sources:
            parts = source.bin.split("/") if source.bin else []
            paths.update("/".join(parts[:depth]) for depth in range(1, len(parts) + 1))
        current = self.bin_filter.currentData()
        self.bin_filter.blockSignals(True)
        self.bin_filter.clear()
        self.bin_filter.addItem("All media", None)
        self.bin_filter.addItem("(top level only)", "")
        for path in sorted(paths, key=str.casefold):
            depth = path.count("/")
            self.bin_filter.addItem("    " * depth + path.split("/")[-1], path)
        index = self.bin_filter.findData(current)
        self.bin_filter.setCurrentIndex(index if index >= 0 else 0)
        self.bin_filter.blockSignals(False)
        self.bin_filter.setVisible(bool(paths) or self.bin_filter.currentIndex() > 0)  # Only while there are bins.

    def _filter_media(self, _text=None) -> None:
        query = self.media_search.text().casefold().strip()
        folder = self.bin_filter.currentData() if hasattr(self, "bin_filter") else None
        for row in range(self.media_table.rowCount()):
            item = self.media_table.item(row, 0)
            if item:
                text = (item.text() + " " + item.toolTip()).casefold()
                hidden = bool(query and query not in text)
                if folder is not None:
                    source = self.editor.project.source(item.data(Qt.ItemDataRole.UserRole))
                    inside = source.bin == folder if folder == "" else (
                        source.bin == folder or source.bin.startswith(folder + "/"))
                    hidden = hidden or not inside
                self.media_table.setRowHidden(row, hidden)
        if hasattr(self, "media_browser"):
            self.media_browser.sync_hidden()  # The grid hides the same media; the header counts what shows.

    def _edit(self, operation) -> bool:
        revision = self.editor.revision
        clips_before = len(self.editor.project.clips)
        try:
            with command_layer.source(self.editor, "ui"):  # Commands from menus, panels and the timeline.
                operation()
        except (ValueError, OSError) as error:
            self._error("Edit could not be applied", str(error))
            return False
        self._after_edit(revision, clips_before)
        return True

    def _after_edit(self, revision: int, clips_before: int) -> None:
        """After an applied edit (a menu's, an extension's): a preview job of the old state is cancelled, the views
        refresh, and new clips (media, titles, inserts) show at the playhead at once."""
        if self.editor.revision != revision and self.job and self._job_kind in ("range", "preview"):
            self.job.cancel()
        self._refresh()
        if len(self.editor.project.clips) > clips_before:
            self._enter_timeline_mode()

    def _error(self, title: str, message: str) -> None:
        logging.getLogger("cutroom").warning("%s: %s", title, message)
        QMessageBox.warning(self, title, message)

    def choose_media(self) -> None:
        if self.job:
            return
        paths, _filter = QFileDialog.getOpenFileNames(
            self, "Import Media", "", MEDIA_FILE_FILTER, options=DIALOG_OPTIONS
        )
        if paths:
            self.import_files(paths)

    def import_files(self, paths: Iterable[str | os.PathLike[str]]) -> ImportResult:
        if self.job:
            raise ValueError("Wait for the current media job or cancel it before importing.")
        result = self.media_bin.import_files(paths)
        try:
            imported_paths = [entry.path for entry in result.added]
            protect_paths(self.cache_dir, imported_paths)
            self.live_preview.protect_paths(imported_paths)
        except OSError as error:
            self._cache_pin_error = True
            self._refresh()  # Roll back unprobed bin reservations.
            issues = (*result.issues, ImportIssue("Cache media", f"Could not protect cache media as a source: {error}"))
            self._import_feedback(0, len(result.duplicates), issues)
            return ImportResult((), result.duplicates, issues)
        if not result.added:
            self._import_feedback(0, len(result.duplicates), result.issues)
            return result
        if len(result.added) > 1:
            self.autosave(checkpoint=True)
        canvas = (self.editor.project.width, self.editor.project.height)  # A Lottie is fitted into the sequence.

        def work(cancel, progress):
            from content_policy import PolicyError
            sources = []
            held = []
            issues = list(result.issues)
            with self.content_policy.batch():  # One loaded model for all the files; released afterwards.
                for index, entry in enumerate(result.added):
                    if cancel.is_set():
                        raise RenderCancelled("Import cancelled.")
                    try:
                        source, status = self._probe_entry(entry, cancel, canvas)
                    except (MediaError, PolicyError, ValueError) as error:
                        issues.append(ImportIssue(str(entry.path), str(error)))
                        continue
                    if status == "blocked":
                        issues.append(ImportIssue(str(entry.path), "Not imported: Cutroom does not edit nude or "
                                                                   "sexually explicit content (content policy)."))
                        continue
                    sources.append(source)
                    if status == "held":
                        held.append(source.name)
                    progress(round((index + 1) * 100 / len(result.added)))
            if cancel.is_set():
                raise RenderCancelled("Import cancelled.")
            return sources, tuple(issues), tuple(held)

        def finished(payload):
            sources, issues, held = payload
            issues = list(issues)
            imported = 0
            for source in sources:
                try:
                    self.editor.add_source(source)
                    imported += 1
                except ValueError as error:
                    issues.append(ImportIssue(source.path, str(error)))
            self._vision_armed = self._vision_armed or bool(imported)  # Step 14: the vision caches fill after it.
            self._refresh()
            self._import_feedback(imported, len(result.duplicates), issues)
            self.measure_echo_after_import(sources)  # Decision 48: a strong echo offers Reduce Echo.
            self.ask_sound_origins_after_import(sources)  # OWNER_REQUESTS 94: where a sound is from, once a file.
            if held:
                self._error("Content check", f"Held until you confirm: {', '.join(held)}. The content check scored "
                            "them as borderline. Look at each one and, if it is fine, select it and use File > "
                            "Confirm Held Media Content.")

        self._start_job(work, finished, "Reading media", "import")
        return result

    def _probe_entry(self, entry, cancel=None, canvas=None):
        """(source, content-policy status) of one bin entry: a Lottie animation (lottie_import) is read by Cutroom
        itself and has no content check (nothing is decoded by FFmpeg); everything else is probed with ffprobe and
        checked (sampled frames, cached). Raises MediaError / PolicyError / ValueError in plain words."""
        if entry.media_type == "Lottie":
            from lottie_import import probe_lottie
            return probe_lottie(entry.path, canvas=canvas, cancel_event=cancel), ""
        source = probe_media(entry.path, entry.media_type, cancel_event=cancel)
        verdict = self.content_policy.check_file(entry.path, media_type=source.media_type,
                                                 duration_ms=source.duration_ms)
        return source, verdict.status

    def _import_feedback(self, added: int, duplicates: int, issues) -> None:
        self.statusBar().showMessage(
            f"Imported: {added}. Duplicates skipped: {duplicates}. Files rejected: {len(issues)}."
        )
        if issues:
            details = [f"{issue.path}\n{issue.reason}" for issue in issues]
            message = QMessageBox(self)
            message.setWindowTitle("Import Media")
            message.setIcon(QMessageBox.Icon.Warning)
            message.setTextFormat(Qt.TextFormat.PlainText)
            message.setText("Some files could not be imported.")
            message.setInformativeText("\n\n".join(details[:3]))
            message.setDetailedText("\n\n".join(details))
            message.exec()

    # ----- Templates and Recipes panels (order of work step 6)
    def _presets_for_panel(self) -> list:
        try:
            return self.presets.list_presets()
        except (OSError, ValueError):
            return []

    def _recipes_for_panel(self) -> dict:
        store = self._recipe_store()
        descriptions = {}
        for name in store.names():
            try:
                descriptions[name] = store.load(name).get("description", "")
            except ValueError:
                descriptions[name] = "This recipe file could not be read."
        return descriptions

    def _refresh_library_panels(self) -> None:
        """Fill the Templates, Recipes and Skills panels that exist (a panel not built yet fills itself when it is
        built)."""
        templates, recipes = self.workspaces.built("templates"), self.workspaces.built("recipes")
        if templates is not None:
            templates.set_presets(self._presets_for_panel(), templates=self._library_templates())
        if recipes is not None:
            descriptions = self._recipes_for_panel()
            recipes.set_recipes(sorted(descriptions), descriptions)
        skills = self.workspaces.built("skills")
        if skills is not None:
            skills.set_skills(self._skills_for_panel())
        browser = self.workspaces.built("effects_browser")
        if browser is not None:
            browser.set_presets(self._presets_for_panel())

    # ----- the template library (order of work step 11, docs/TEMPLATE_FORMAT_V2.md)
    def _template_kit(self, kit_id: str):
        """The resolved Brand Kit a template's brand roles are filled from (None when it is gone)."""
        try:
            return self.brand_kit.store.resolved(kit_id)
        except (ValueError, OSError, KeyError):
            return None

    def _library_templates(self) -> list:
        store = getattr(self.editor, "template_store", None)
        if store is None:
            return []
        try:
            store.ensure_previews()  # The seeded examples get their thumbnails the first time the panel lists them.
            return store.list()
        except (OSError, ValueError) as error:
            self.statusBar().showMessage(f"Templates: {error}")
            return []

    def export_library_template(self, template_id: str) -> None:
        store = getattr(self.editor, "template_store", None)
        if store is None or not template_id:
            return
        try:
            name = store.get(template_id).get("name", template_id)
        except ValueError as error:
            self._error("Export Template", str(error))
            return
        path, _filter = QFileDialog.getSaveFileName(self, "Export Template", f"{name}.zip", "Template (*.zip)",
                                                    options=DIALOG_OPTIONS)
        if not path:
            return
        try:
            written = store.export_zip(template_id, path)
        except (OSError, ValueError) as error:
            self._error("Export Template", str(error))
            return
        self.statusBar().showMessage(f"Template exported to {written} (its fonts and pictures inside).")

    def import_library_template(self) -> None:
        store = getattr(self.editor, "template_store", None)
        if store is None:
            return
        path, _filter = QFileDialog.getOpenFileName(self, "Import Template", "", "Template (*.zip)",
                                                    options=DIALOG_OPTIONS)
        if not path:
            return
        try:
            template_id = store.import_zip(path)
        except (OSError, ValueError) as error:
            self._error("Import Template", str(error))
            return
        self.effects_panel.forget_template()
        self._refresh_library_panels()
        self._refresh()
        self.statusBar().showMessage(f"Template imported ({template_id}): Templates panel > Library templates.")

    def delete_library_template(self, template_id: str) -> None:
        store = getattr(self.editor, "template_store", None)
        if store is None or not template_id:
            return
        try:
            name = store.get(template_id).get("name", template_id)
        except ValueError as error:
            self._error("Delete Template", str(error))
            return
        answer = QMessageBox.question(
            self, "Delete Template", f"Delete the template '{name}' from the library? Instances already placed stay "
            "editable as ordinary layers; their Template section can no longer change them.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            with command_layer.source(self.editor, "ui"):
                self.editor.delete_template(template_id)
        except (OSError, ValueError) as error:
            self._error("Delete Template", str(error))
            return
        self.effects_panel.forget_template()
        self._refresh_library_panels()
        self._refresh()
        self.statusBar().showMessage(f"Template '{name}' deleted from the library.")

    def save_library_template(self) -> None:
        """Save Selection as Library Template: the selected composition clip (a motion title, a starter title, a
        layer group) with its parameters declared from its layers - text, colour and font of every text layer, the
        colour of every filled shape, every picture, the duration (template format v2)."""
        clip = self._selected_clip()
        if not clip:
            self.statusBar().showMessage("Select a title or layer group on the timeline first.")
            return
        from motion_templates import title_from_clip
        from template_format import TemplateError, template_from_composition
        source = self.editor.project.source(clip.source_id)
        try:
            if source.is_composition:  # A motion title, a starter title: its own layers, not wrapped once more.
                payload = {"project": deepcopy(source.graphic.composition)}
            else:
                payload = title_from_clip(self.editor.project, clip.id)
        except ValueError as error:
            self._error("Save Library Template", str(error))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Save Selection as Library Template")
        form = QFormLayout(dialog)
        name = QLineEdit(self.editor.project.source(clip.source_id).name)
        use_when = QLineEdit("A title like this one.")
        use_when.setToolTip("When Auto Edit should use it, in plain words (the planner reads this).")
        tags = QLineEdit()
        form.addRow("Name", name)
        form.addRow("Use when", use_when)
        form.addRow("Tags (comma separated)", tags)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            template = template_from_composition(name.text().strip() or "Template", payload["project"],
                                                 use_when=use_when.text().strip() or "A title like this one.",
                                                 tags=[tag.strip() for tag in tags.text().split(",") if tag.strip()])
            with command_layer.source(self.editor, "ui"):
                template_id = self.editor.save_template(template)
        except (TemplateError, ValueError, OSError) as error:
            self._error("Save Library Template", str(error))
            return
        self._refresh_library_panels()
        self.statusBar().showMessage(f"Saved as library template '{template['name']}' ({template_id}) with "
                                     f"{len(template.get('parameters', []))} parameter(s); Templates panel > Library templates.")

    def _use_template(self, kind: str, ident: str) -> None:
        if kind == "template":  # A library template (format v2): an instance at the playhead; the Brand Kit's roles filled.
            try:
                from template_format import TemplateError
            except ImportError:
                self._error("Templates", "The template library is not part of this Cutroom.")
                return
            created = []
            try:
                if not self._edit(lambda: created.append(self.editor.insert_template(ident, start_ms=self._playhead_ms))):
                    return
            except TemplateError as error:
                self._error("Templates", str(error))
                return
            if created:
                self.timeline.set_selected(created[0])
                self._refresh()
            self.statusBar().showMessage("Template placed at the playhead as an instance (one undo). Its values are "
                                         "in Picture and Motion > Template; double-click it to edit its layers.")
            return
        if kind == "starter":
            from motion_templates import starter_title
            self._insert_title_data(self.brand_kit.title_payload(starter_title(self.editor.project, ident), ident))
            return
        try:
            preset = next((p for p in self.presets.list_presets(kind) if p.id == ident), None)
        except (OSError, ValueError) as error:
            self._error("Templates", str(error))
            return
        if preset is None:
            self._refresh_library_panels()
            return
        if kind == "motion_title":
            self._insert_title_data(preset.payload)
            return
        if kind == "title":
            from effects import graphic_from_dict
            track = next((t for t in self.editor.project.tracks if t.kind == "Video" and not t.locked), None)
            if track is None:
                self._error("Templates", "No unlocked video track is available for the title.")
                return
            graphic = graphic_from_dict(deepcopy(preset.payload))
            if self._edit(lambda: self.editor.add_graphic(graphic, track.id, start_ms=self._playhead_ms,
                                                          name=preset.name)):
                self.statusBar().showMessage(f"Title '{preset.name}' placed at the playhead. One undo step.")
            return
        clip = self._selected_clip()
        if clip is None:
            self.statusBar().showMessage("Select a clip on the timeline first, then use the template.")
            return
        if kind == "transition":
            self._edit(lambda: self.editor.apply_transition_template(clip.id, preset.payload))
        elif kind == "effect":
            payload = preset.payload
            if self._edit(lambda: self.editor.apply_effect_preset(clip.id, payload["kind"], payload.get("params", {}),
                                                                  payload.get("keyframes", {}))):
                self.statusBar().showMessage(f"Effect preset '{preset.name}' applied. One undo step.")

    def _recipe_store(self):
        from recipes import RecipeStore
        return RecipeStore(self.data_dir / "recipes")

    def _choose_recipe(self, title: str) -> str:
        names = self._recipe_store().names()
        if not names:
            self.statusBar().showMessage("No recipes yet: make some changes, then Save Latest Changes as Recipe.")
            return ""
        name, accepted = QInputDialog.getItem(self, title, "Recipe", names, 0, False)
        return name if accepted else ""

    def save_recipe_from_history(self) -> None:
        from recipes import RecipeError, steps_from_history
        count, accepted = QInputDialog.getInt(self, "Save Recipe", "How many of your latest changes?", 3, 1, 50)
        if not accepted:
            return
        steps = steps_from_history(self.editor.command_history, count)
        if not steps:
            self.statusBar().showMessage("No recorded changes to save yet.")
            return
        name, accepted = QInputDialog.getText(self, "Save Recipe", f"Name for these {len(steps)} step(s):")
        if not accepted or not name.strip():
            return
        from recipe_params import parameterize
        steps, params = parameterize(steps, self.editor.project)  # Clip / track ids become parameters.
        try:
            self._recipe_store().save(name, " -> ".join(step["cmd"] for step in steps), steps, params)
        except (RecipeError, OSError) as error:
            self._error("Save Recipe", str(error))
            return
        self._refresh_library_panels()
        self.statusBar().showMessage(f"Recipe '{name.strip()}' saved with {len(steps)} step(s).")

    def run_recipe(self, name: str = "") -> None:
        from recipes import apply_steps
        name = name or self._choose_recipe("Run Recipe")
        if not name:
            return
        try:
            data = self._recipe_store().load(name)
        except ValueError as error:
            self._error("Run Recipe", str(error))
            return
        steps = self._bound_recipe_steps(data)
        if steps is None:
            return
        if self._edit(lambda: apply_steps(self.editor, steps, label=f"Recipe: {data.get('name', name)}")):
            self.statusBar().showMessage(f"Recipe '{name}' ran: {len(data['steps'])} step(s), one undo step.")

    def _bound_recipe_steps(self, data: dict):
        """The recipe's steps with its parameters filled: defaults that fit this project, the rest chosen here
        (the selected clip first). None when the owner cancels."""
        from recipe_params import bind, defaults
        values, missing = defaults(data.get("params", []), self.editor.project)
        project = self.editor.project
        selected = self._selected_clip()
        for param in missing:
            if param.get("kind") == "clip":
                clips = sorted((c for c in project.clips if not c.is_group), key=lambda c: (c.start_ms, c.track_id))
                if selected is not None and not selected.is_group:
                    clips = [selected] + [c for c in clips if c.id != selected.id]
                labels = [f"{c.label or project.source(c.source_id).name} ({project.track(c.track_id).name}, "
                          f"{c.start_ms / 1000:.1f} s)" for c in clips]
                choices = [c.id for c in clips]
            else:
                tracks = list(project.tracks)
                labels, choices = [t.name for t in tracks], [t.id for t in tracks]
            if not choices:
                self.statusBar().showMessage(f"This recipe needs a {param.get('kind')}, and the sequence has none.")
                return None
            label, accepted = QInputDialog.getItem(self, "Run Recipe", f"{param.get('title', param['name'])}:",
                                                   labels, 0, False)
            if not accepted:
                return None
            values[param["name"]] = choices[labels.index(label)]
        return bind(data["steps"], values)

    def preview_recipe(self, name: str = "") -> None:
        from recipes import preview_steps
        name = name or self._choose_recipe("Preview Recipe")
        if not name:
            return
        try:
            steps = self._bound_recipe_steps(self._recipe_store().load(name))
            if steps is None:
                return
            changes = preview_steps(self.editor.project, steps)
        except ValueError as error:
            self._error("Preview Recipe", str(error))
            return
        QMessageBox.information(self, f"Recipe '{name}'", "It would change:\n\n" + ("\n".join(changes[:30]) or
                                                                                   "nothing in this project."))

    def import_recipe(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(self, "Import Recipe", "", "Cutroom recipes (*.cutroom-recipe.json)",
                                                    options=DIALOG_OPTIONS)
        if not path:
            return
        try:
            name = self._recipe_store().import_file(path)
        except (ValueError, OSError) as error:
            self._error("Import Recipe", str(error))
            return
        self._refresh_library_panels()
        self.statusBar().showMessage(f"Recipe '{name}' imported.")

    def export_recipe(self, name: str = "") -> None:
        name = name or self._choose_recipe("Export Recipe")
        if not name:
            return
        path, _filter = QFileDialog.getSaveFileName(self, "Export Recipe", f"{name}.cutroom-recipe.json",
                                                    "Cutroom recipes (*.cutroom-recipe.json)", options=DIALOG_OPTIONS)
        if path:
            try:
                written = self._recipe_store().export_file(name, path)
            except (ValueError, OSError) as error:
                self._error("Export Recipe", str(error))
                return
            self.statusBar().showMessage(f"Recipe saved to {written}.")

    def delete_recipe(self, name: str = "") -> None:
        if not name:
            return
        answer = QMessageBox.question(self, "Delete recipe", f"Delete the recipe '{name}'? This cannot be undone.",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self._recipe_store().delete(name)
            self._refresh_library_panels()

    # ----- skills (order of work step 15, docs/PHASE_C_SKILLS.md sections 1 and 5)
    def _open_skills(self) -> None:
        """Open the data folder's skill library and install Cutroom's own skills into it (the store keeps an edited
        copy). It is also the editor's skill_store (like template_store), so the skill.* commands reach
        it. Without the module, or when the folder cannot be written, the window runs without skills and says why in
        the log."""
        try:
            import skills
            # A skill's templates go into the window's own template library (the one the Templates panel shows).
            self._skill_library = skills.SkillStore(self.data_dir, template_store=self.editor.template_store)
        except (ImportError, OSError, ValueError) as error:
            logging.getLogger("cutroom").warning("Skills not available: %s", error)
            self._skill_library = None
            return
        self._set_editor_setting("skill_store", self._skill_library)
        try:
            self._skill_library.first_party()
        except (OSError, ValueError) as error:
            logging.getLogger("cutroom").warning("Cutroom's own skills could not be installed: %s", error)

    _FUNCTION_SETTINGS = ("content_gate", "audio_envelope_reader")  # Kept on the Editor class as staticmethods.

    def _set_editor_setting(self, name: str, value) -> None:
        """One of EDITOR_SETTINGS for this window's editor (an instance attribute: the editor reads it first) and,
        while the window is open, for the editors made without it (the Editor class; put back when it closes)."""
        setattr(self.editor, name, value)
        wrapped = staticmethod(value) if name in self._FUNCTION_SETTINGS and value is not None else value
        hold_default(self, Editor, name, wrapped)

    def _scratch_editor(self, project) -> Editor:
        """An Editor of ``project`` (a scratch copy: previews, an extension's edit) with this window's settings."""
        scratch = Editor(project)
        for name in (*EDITOR_SETTINGS, "vidu"):  # vidu: Vidu's rules and memory (vidu_window.ViduController).
            if name in vars(self.editor):
                setattr(scratch, name, getattr(self.editor, name))
        return scratch

    def _release_editor_settings(self) -> None:
        """At close: the window's editor and the Editor class keep none of this window's settings (release_defaults
        puts back the class's and the module folders' values from before it)."""
        for name in (*EDITOR_SETTINGS, "vidu"):
            vars(self.editor).pop(name, None)
        release_defaults(self)

    def skill_store(self):
        """The data folder's skill library (skills.SkillStore), or None when this Cutroom runs without it: the Skills
        panel's, the planner's (skills.for_plan) and the host service of api.skills."""
        return self._skill_library

    def skills_changed(self) -> None:
        """Host service for extensions (api.skills): an extension installed or removed a skill, so the Skills panel
        shows the library again (on the window's thread, also when the call came from an extension's job)."""
        self._on_ui_thread(self._refresh_library_panels)

    def _skills_for_panel(self) -> list:
        """The installed skills as the Skills panel lists them: Cutroom's own first, then by name."""
        store = self.skill_store()
        if store is None:
            return []
        from extensions import skill_rows
        try:
            return skill_rows(store)
        except (OSError, ValueError) as error:
            self.statusBar().showMessage(f"Skills: {error}")
            return []

    def _skill_name(self, skill_id: str) -> str:
        return next((row["name"] for row in self._skills_for_panel() if row["id"] == skill_id), skill_id)

    def set_skill_enabled(self, skill_id: str, on: bool) -> None:
        """The Skills panel's on / off box: the owner's choice, kept in <data>/skills/state.json."""
        store = self.skill_store()
        if store is None or not skill_id:
            return
        try:
            store.set_enabled(skill_id, bool(on))
        except (OSError, ValueError, KeyError) as error:
            self._error("Skills", str(error))
            self._refresh_library_panels()
            return
        self.statusBar().showMessage(f"Skill '{self._skill_name(skill_id)}' is {'on' if on else 'off'}: Auto Edit's "
                                     f"planner {'reads' if on else 'no longer reads'} it.")

    def install_skill(self, kind: str = "zip") -> None:
        """Install... in the Skills panel: a skill folder (``kind`` "folder") or a .zip of one. The store's checks
        refuse a skill with code, a file over 2 MB or a command Cutroom does not have, and the reason is shown; a
        skill installed already is replaced only when the owner says so (its on / off choice kept)."""
        store = self.skill_store()
        if store is None:
            self._error("Install Skill", "Skills are not available in this Cutroom (see the log).")
            return
        if kind == "folder":
            path = QFileDialog.getExistingDirectory(self, "Install Skill from a Folder", "",
                                                    QFileDialog.Option.DontUseNativeDialog)
        else:
            path, _filter = QFileDialog.getOpenFileName(self, "Install Skill", "", "Skill (*.zip)",
                                                        options=DIALOG_OPTIONS)
        if not path:
            return
        from extensions import skill_package_id
        ident = skill_package_id(path)
        installed = {row["id"]: row for row in self._skills_for_panel()}
        replace = False
        if ident in installed:
            row = installed[ident]
            answer = QMessageBox.question(
                self, "Install Skill", f"The skill '{row['name']}' (version {row['version'] or '-'}) is installed "
                "already. Replace it with this one? Changes made to the installed copy are lost.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
            replace = True
        try:
            skill = store.install(path, replace=replace, enable=installed[ident]["enabled"] if replace else True)
        except (OSError, ValueError, KeyError) as error:
            self._error("Install Skill", str(error))
            return
        self._refresh_library_panels()
        panel = self.workspaces.built("skills")
        if panel is not None:
            panel.select(skill.id)
        self.statusBar().showMessage(f"Skill '{skill.name}' installed, {'on' if skill.enabled else 'off'} (Skills "
                                     "panel).")

    def export_skill(self, skill_id: str) -> None:
        """Export... in the Skills panel: the skill's folder as one .zip to share or keep."""
        store = self.skill_store()
        if store is None or not skill_id:
            return
        path, _filter = QFileDialog.getSaveFileName(self, "Export Skill", f"{skill_id}.zip", "Skill (*.zip)",
                                                    options=DIALOG_OPTIONS)
        if not path:
            return
        if not path.lower().endswith(".zip"):
            path += ".zip"
        try:
            written = store.export_zip(skill_id, path)
        except (OSError, ValueError, KeyError) as error:
            self._error("Export Skill", str(error))
            return
        self.statusBar().showMessage(f"Skill saved to {written or path}.")

    def remove_skill(self, skill_id: str) -> None:
        """Remove in the Skills panel, after a question: the skill's folder goes from the data folder."""
        store = self.skill_store()
        if store is None or not skill_id:
            return
        row = next((row for row in self._skills_for_panel() if row["id"] == skill_id), None)
        name = row["name"] if row else skill_id
        note = (" It ships with Cutroom and does not come back by itself once removed; switching it off keeps it at "
                "hand." if row and row.get("first_party") else " This cannot be undone; Export... keeps a copy first.")
        answer = QMessageBox.question(self, "Remove Skill", f"Remove the skill '{name}'?{note}",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            store.remove(skill_id)
        except (OSError, ValueError, KeyError) as error:
            self._error("Remove Skill", str(error))
            return
        self._refresh_library_panels()
        self.statusBar().showMessage(f"Skill '{name}' removed.")

    def open_skill_text(self, skill_id: str) -> None:
        """Open SKILL.md in the Skills panel: the skill's text in the PC's own editor or viewer."""
        store = self.skill_store()
        if store is None or not skill_id:
            return
        import skills
        try:
            text = store.get(skill_id).folder / skills.TEXT_FILE
        except (OSError, ValueError, KeyError) as error:
            self._error("Open SKILL.md", str(error))
            return
        if not text.is_file():
            self._error("Open SKILL.md", f"The skill '{skill_id}' has no SKILL.md at {text}.")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(text))):
            self._error("Open SKILL.md", f"Windows could not open {text}.")

    # ----- content policy (owner's addendum r3 section 8)
    def confirm_held_media(self) -> None:
        """The owner confirms the selected held file (or, with none selected, is told which files are held)."""
        held = []
        for source in self.editor.project.sources:
            if source.media_type != "Graphic" and Path(source.path).is_file():
                verdict = self.content_policy.verdict(source.path)
                if verdict is not None and verdict.status == "held":
                    held.append(source)
        if not held:
            self.statusBar().showMessage("No media is held by the content check.")
            return
        chosen = next((source for source in held if source.id == self._selected_source), None)
        if chosen is None:
            self._error("Content check", "Held until you confirm: " + ", ".join(s.name for s in held) + ". Select one "
                        "in the Media Bin, look at it, then choose File > Confirm Held Media Content again.")
            return
        verdict = self.content_policy.verdict(chosen.path)
        answer = QMessageBox.question(
            self, "Confirm held media",
            f"{chosen.name} scored {verdict.score:.2f} on the content check (borderline; blocked from 0.85). Confirm "
            "that it contains no nudity or sexual content? Then it can be used like any other file.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self.content_policy.confirm(chosen.path)
            self._refresh()
            self.statusBar().showMessage(f"Confirmed: {chosen.name} can be used.")

    CONTENT_CHECK_WAIT_S = 60.0  # At close: the longest wait for the content check's current file.

    def _check_project_sources(self) -> None:
        """Files of an opened project that were never checked are checked on a background thread."""
        pending = [(source.path, source.media_type, source.duration_ms) for source in self.editor.project.sources
                   if source.media_type in ("Video", "Image") and Path(source.path).is_file()
                   and self.content_policy.verdict(source.path) is None]
        if not pending:
            return
        policy, signals, stop = self.content_policy, self._policy_signals, self._content_checks_stop

        def run():
            problems = []
            with policy.batch():  # One loaded model for the whole project; released when the checks are done.
                for path, media_type, duration in pending:
                    if stop.is_set():  # The window closed: the rest is checked when the project opens again.
                        return
                    try:
                        verdict = policy.check_file(path, media_type=media_type, duration_ms=duration)
                    # An unreadable file is reported by the import / export paths.
                    except Exception as quiet_error:  # noqa: BLE001
                        logging.getLogger("cutroom").warning(
                            'The content check could not read %s; the import and export paths check it again: '
                            '%s', path, quiet_error)
                        continue
                    if not verdict.usable:
                        problems.append(f"{Path(path).name} ({verdict.status})")
            signals.checked.emit(problems)
        thread = threading.Thread(target=run, name="cutroom-content-check", daemon=True)
        self._content_checks = [*(alive for alive in self._content_checks if alive.is_alive()), thread]
        thread.start()

    def _policy_checks_done(self, problems: list) -> None:
        if self._closing_waveforms:  # The check ended while the window closed (its signal was already queued).
            return
        try:
            self._refresh()
        except RuntimeError:  # The window closed while the check ran.
            return
        if problems:
            self.statusBar().showMessage("Content check: " + ", ".join(problems) + ". Held files need File > Confirm "
                                         "Held Media Content; blocked files cannot be used.")

    def _source_selected(self) -> None:
        rows = self.media_table.selectionModel().selectedRows()
        if rows:
            self._selected_source = self.media_table.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole)
            # Row 8: a click only selects (the bin's header shows the item); the Program monitor keeps the sequence.
            # The typed In / Out row follows the selection while the Source monitor is empty.
            if not self.source_monitor.source_id:
                try:
                    self._show_source_range(self.editor.project.source(self._selected_source))
                except ValueError:
                    pass

    def preview_source(self) -> None:
        """Open the selected Media Bin item in the Source monitor (row 8) and give it the keyboard, so I / O mark
        it at once. The Program monitor keeps showing the sequence."""
        if not self._selected_source:
            return
        try:
            source = self.editor.project.source(self._selected_source)
        except ValueError:
            return
        self.workspaces.show_panel("source")
        self._open_in_source_monitor(source)
        self.source_monitor.setFocus(Qt.FocusReason.OtherFocusReason)

    def _open_in_source_monitor(self, source) -> None:
        monitor = self.source_monitor
        if not Path(source.path).is_file():
            monitor.clear("Missing source. Select Relink Selected Media to locate it.")
            return
        verdict = self.content_policy.verdict(source.path)
        if verdict is not None and verdict.status == "blocked":
            monitor.clear("Blocked by the content policy: Cutroom does not show or edit nude or sexually "
                          "explicit content.")
            return
        # A sound-only file shows its waveform: the timeline's peaks when it has them, else the waveform queue
        # reads them (and gives them to the timeline too).
        peaks = self.timeline.waveforms.get(source.id)
        if peaks is None and source.id in self._waveform_failed:
            peaks = b""
        monitor.open(source, peaks=peaks)
        self._show_source_range(source)
        if peaks is None and monitor.sound_only:
            self._queue_waveforms()

    def _bin_source_id(self) -> str:
        """The Media Bin's selected item (the first selected row), else the last one selected."""
        rows = self.media_table.selectionModel().selectedRows()
        return self.media_table.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole) if rows else self._selected_source

    def _range_source_id(self) -> str:
        """Whose In / Out the typed row shows and Apply Source Range sets: the Source monitor's item, else the bin's."""
        return self.source_monitor.source_id or self._selected_source

    def _source_monitor_range(self, source_id: str, in_ms: int, out_ms: int) -> None:
        """Mark In / Mark Out (I / O) in the Source monitor: one undo step. An Out of 0 is "to the end" (None)."""
        if self._edit(lambda: self.editor.set_source_range(source_id, in_ms, out_ms or None)):
            source = self.editor.project.source(source_id)
            end = source.source_out_ms or source.duration_ms
            self.statusBar().showMessage(f"Source In / Out of {source.name}: {time_text(source.source_in_ms)} to "
                                         f"{time_text(end)}. Undo restores the old marks.")

    def _play_pause_focused(self) -> None:
        """Space plays the monitor that has the keyboard: the Source monitor's item, else the sequence."""
        if self.source_monitor.has_keyboard() and self.source_monitor.source_id:
            if self.live_playback.playing:
                self._pause_live_playback()
            self.source_monitor.toggle_play()
            return
        self.source_monitor.pause()
        self.toggle_timeline_play()

    def freeze_frame_at_playhead(self) -> None:
        """Extract the exact frame under the playhead and insert a 2 s hold."""
        clip = self._selected_clip()
        if not clip or self.job:
            self.statusBar().showMessage("Select a picture clip under the playhead (and wait for any job).")
            return
        source = self.editor.project.source(clip.source_id)
        position = self._playhead_ms
        if source.media_type != "Video" or not clip.start_ms <= position < clip.end_ms:
            self.statusBar().showMessage("Place the playhead inside a selected video clip to freeze a frame.")
            return
        from three_point import extract_frame, frame_source_time
        folder = (self.project_path.parent / "Cutroom Frames") if self.project_path else (self.data_dir / "frames")
        target = folder / f"{Path(source.name).stem} frame {frame_source_time(clip, position)} ms {uuid4().hex[:6]}.png"
        clip_id = clip.id

        def done(path):
            try:
                image = probe_media(path, "Image")
            except MediaError as error:
                self._error("Freeze Frame", str(error))
                return
            if self._edit(lambda: self.editor.freeze_frame(clip_id, position, image)):
                self.statusBar().showMessage(f"Freeze frame added (2 s hold). Still saved as {Path(path).name}.")
        self._start_job(lambda cancel, _progress: extract_frame(source.path, frame_source_time(clip, position), target, cancel),
                        done, "Extracting frame", "freeze")

    def attach_transcript(self, source_id: str, path: str) -> int:
        cues = parse_sidecar(Path(path).read_text(encoding="utf-8-sig"))
        cues, _words, _note = self.vidu.spell_transcript(cues, None)  # Names as the owner taught Vidu.
        self._edit(lambda: self.editor.set_source_transcript(source_id, cues))
        return len(self.editor.project.source(source_id).transcript)

    def transcript_matches(self, query: str):
        """(source_id, start_ms, end_ms, text) for cues containing every query word.
        'speaker:Name' (no spaces in the filter) keeps only that speaker's lines."""
        from subtitles import speaker_of
        words, speaker = [], None
        for word in query.split():
            if word.casefold().startswith("speaker:"):
                speaker = word.split(":", 1)[1].replace("_", " ").casefold()
            elif word:
                words.append(word.casefold())
        results = []
        for source in self.editor.project.sources:
            for start, end, text in source.transcript:
                if speaker is not None and speaker_of(text)[0].casefold() != speaker:
                    continue
                if (words or speaker is not None) and all(w in text.casefold() for w in words):
                    results.append((source.id, start, end, text))
        return results

    def insert_transcript_range(self, source_id: str, start_ms: int, end_ms: int) -> bool:
        """Set the source In/Out to the lines and insert them at the playhead (two undo steps)."""
        track_id = self.track_combo.currentData()
        position = self._playhead_ms
        if not self._edit(lambda: self.editor.set_source_range(source_id, start_ms, end_ms)):
            return False
        return self._edit(lambda: self.editor.insert_edit(source_id, track_id, position))

    def transcript_search(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("Transcript Search")
        dialog.resize(680, 440)
        layout = QVBoxLayout(dialog)
        attach = QPushButton("Attach SRT/VTT to Selected Media...")
        attach.setToolTip("Source-time captions/transcript for the media selected in the Media Bin.")
        layout.addWidget(attach)
        transcribe = QPushButton("Transcribe Selected Media Offline (Whisper)...")
        transcribe.setToolTip("Speech-to-text on this PC with a whisper.cpp model; Urdu, Hindi, English and more.")
        layout.addWidget(transcribe)
        query = QLineEdit()
        query.setPlaceholderText("Search spoken words in all transcripts (any language)")
        query.setClearButtonEnabled(True)
        layout.addWidget(query)
        results = QListWidget()
        results.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        layout.addWidget(results, 1)
        insert = QPushButton("Insert Selected Lines at Playhead")
        insert.setProperty("primary", True)
        insert.setToolTip("Inserts the source range from the first to the last selected line on the target track.")
        layout.addWidget(insert)
        found = []

        def refill():
            found[:] = self.transcript_matches(query.text())
            results.clear()
            for source_id, start, end, text in found:
                name = self.editor.project.source(source_id).name
                results.addItem(f"{name}  {time_text(start)}-{time_text(end)}  {text}")

        def do_attach():
            source_id = self._selected_source
            if not source_id:
                self.statusBar().showMessage("Select media in the Media Bin first.")
                return
            path, _filter = QFileDialog.getOpenFileName(dialog, "Attach Transcript", "", self.SIDECAR_FILTER, options=DIALOG_OPTIONS)
            if path:
                try:
                    count = self.attach_transcript(source_id, path)
                    self.statusBar().showMessage(f"Transcript attached: {count} lines.")
                except (OSError, ValueError) as error:
                    self._error("Transcript", str(error))
                refill()

        def do_insert():
            rows = sorted({results.row(item) for item in results.selectedItems()})
            if not rows:
                return
            chosen = [found[row] for row in rows]
            if len({c[0] for c in chosen}) > 1:
                self.statusBar().showMessage("Select lines from one media file at a time.")
                return
            if self.insert_transcript_range(chosen[0][0], min(c[1] for c in chosen), max(c[2] for c in chosen)):
                self.statusBar().showMessage("Transcript selection inserted at the playhead.")
        attach.clicked.connect(do_attach)
        transcribe.clicked.connect(lambda: (self.transcribe_dialog(), refill()))
        query.textChanged.connect(lambda _text: refill())
        insert.clicked.connect(do_insert)
        results.itemDoubleClicked.connect(lambda _item: do_insert())
        self._transcript_dialog = dialog
        dialog.exec()

    def transcribe_dialog(self, source_ids: list[str] | None = None) -> None:
        """Sequence > Transcribe Media Offline: whisper.cpp through FFmpeg, no service.

        Works on the Media Bin selection (or the previewed source). The cues
        land on the source like an attached SRT, so transcript search, Cut by
        Transcript, Find Pauses and captions all use them."""
        if self.job:
            self.statusBar().showMessage("Wait for the current job before transcribing.")
            return
        import transcription
        if not source_ids:  # From the menu: the Media Bin selection; the Transcript panel names its media.
            rows = self.media_table.selectionModel().selectedRows()
            source_ids = [self.media_table.item(row.row(), 0).data(Qt.ItemDataRole.UserRole) for row in rows]
        if not source_ids and self._selected_source:
            source_ids = [self._selected_source]
        sources = []
        for source_id in source_ids:
            try:
                source = self.editor.project.source(source_id)
            except ValueError:
                continue
            if source.has_audio and source.media_type != "Graphic" and Path(source.path).is_file():
                sources.append(deepcopy(source))
        if not sources:
            self.statusBar().showMessage("Select media with sound in the Media Bin first.")
            return
        if not transcription.has_whisper_filter():
            self._error("Transcribe Offline", "This FFmpeg has no whisper filter. Install the FFmpeg 'full' build "
                        "(gyan.dev) or the shipped one, then restart Cutroom Local.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Transcribe Offline (Whisper)")
        dialog.setMinimumWidth(520)
        form = QFormLayout(dialog)
        names = ", ".join(source.name for source in sources[:4]) + ("…" if len(sources) > 4 else "")
        form.addRow(QLabel(f"{len(sources)} file(s): {names}"))
        model_combo = QComboBox()
        model_combo.setAccessibleName("Speech model")

        def refresh_models(select=None):
            model_combo.clear()
            for path in transcription.available_models(self.data_dir):
                model_combo.addItem(f"{path.name} ({path.stat().st_size // 1_000_000} MB)", str(path))
            if select is not None:
                index = model_combo.findData(str(select))
                if index >= 0:
                    model_combo.setCurrentIndex(index)
            if not model_combo.count():
                model_combo.addItem("No model yet - download one below", "")
        refresh_models()
        # Draft or Accurate (owner's decision R04): each picks its pinned model; one not downloaded yet is chosen
        # in "Get a model" below, so one press of Download Model fetches it (nothing downloads by itself).
        mode_combo = QComboBox()
        mode_combo.setAccessibleName("Transcription quality")
        mode_combo.addItem("Choose a model myself", "")
        for mode, words in transcription.MODE_WORDS.items():
            mode_combo.addItem(words, mode)
        mode_note = QLabel("")
        mode_note.setWordWrap(True)
        mode_note.setProperty("role", "caption")
        form.addRow("Quality", mode_combo)
        form.addRow(mode_note)
        form.addRow("Model", model_combo)
        download_row = QHBoxLayout()
        download_combo = QComboBox()
        for name, (_file, size, note) in transcription.MODELS.items():
            download_combo.addItem(f"{name} ({size} MB) - {note}", name)
        download_combo.setCurrentIndex(download_combo.findData("small"))
        download_button = QPushButton("Download Model")
        download_button.setToolTip("Fetches the model once from the public whisper.cpp store into the app's model folder.")
        download_row.addWidget(download_combo, 1)
        download_row.addWidget(download_button)
        form.addRow("Get a model", download_row)

        def mode_chosen():
            mode = mode_combo.currentData()
            if not mode:
                mode_note.setText("")
                return
            name = transcription.MODES[mode]
            installed = transcription.model_for_mode(mode, self.data_dir)
            if installed is not None:
                refresh_models(select=installed)
                mode_note.setText(f"Uses the {name} model, already on this PC.")
            else:
                download_combo.setCurrentIndex(download_combo.findData(name))
                size = transcription.MODELS[name][1]
                mode_note.setText(f"Needs the {name} model ({size} MB), not on this PC yet: press Download Model "
                                  "(once). Nothing is downloaded until you press it.")
        mode_combo.currentIndexChanged.connect(lambda _index: mode_chosen())
        if transcription.model_for_mode("accurate", self.data_dir) is not None:
            # The best for this PC when it is here (the owner, 17 Nov 2026: "install the best one for me"): turbo.
            mode_combo.setCurrentIndex(mode_combo.findData("accurate"))
        vad_button = QPushButton("Get the Speech Finder (0.9 MB)")
        vad_button.setToolTip("A small model that finds where people speak before Whisper listens, so silence, naat "
                              "and music are not written down as words. Downloaded once, checked against its pinned "
                              "SHA-256.")
        installed = transcription.available_models(self.data_dir)
        # Shown to someone who has a speech model from before the speech finder existed; a new download brings both.
        vad_button.setVisible(bool(installed) and transcription.vad_model_for(installed[0]) is None)
        form.addRow(vad_button)

        def get_vad():
            if self.job:
                self.statusBar().showMessage("Wait for the current job first.")
                return

            def done(_path):
                vad_button.setVisible(False)
                self.statusBar().showMessage("The speech finder is ready: transcription now skips silence and music.")
            self._start_job(lambda cancel, _progress: transcription.download_vad_model(self.data_dir,
                                                                                       cancel_event=cancel),
                            done, "Downloading the speech finder", "download")
        vad_button.clicked.connect(get_vad)
        self._transcribe_modes = (mode_combo, mode_note, vad_button)
        language_combo = QComboBox()
        for code, label in transcription.LANGUAGES.items():
            language_combo.addItem(label, code)
        form.addRow("Language", language_combo)
        words_box = QCheckBox("Time each word (spoken-word captions; caption-length lines)")
        words_box.setChecked(True)
        words_box.setToolTip("One pass with per-word timings: captions made from this transcript can light up each "
                             "word as it is spoken, and lines break at sentence ends, pauses or 42 characters. "
                             "Untick to keep whisper's own segments.")
        form.addRow(words_box)
        note = QLabel("Everything runs on this PC. Speed depends on the model: base is about real time, small slower.")
        note.setWordWrap(True)
        note.setProperty("role", "caption")
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Transcribe")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)

        def download():
            if self.job:
                self.statusBar().showMessage("Wait for the current job first.")
                return
            name = download_combo.currentData()

            def done(path):
                refresh_models(select=path)
                vad_button.setVisible(transcription.vad_model_for(path) is None)
                if mode_combo.currentData():
                    mode_chosen()
                self.statusBar().showMessage(f"Speech model downloaded: {Path(path).name}.")
            self._start_job(lambda cancel, progress: transcription.download_model(name, self.data_dir, cancel_event=cancel,
                                                                                 progress=progress),
                            done, f"Downloading the {name} speech model", "download")
        download_button.clicked.connect(download)
        self._transcribe_dialog = (dialog, model_combo, language_combo, download_combo, download_button)
        self._transcribe_words_box = words_box
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        model = model_combo.currentData()
        if not model:
            self.statusBar().showMessage("Download a speech model first (Transcribe Offline dialog).")
            return
        language = language_combo.currentData()
        timed_words = words_box.isChecked()
        if self.job:
            self.statusBar().showMessage("Wait for the current job before transcribing.")
            return

        def work(cancel, progress):
            results = []
            for number, source in enumerate(sources):
                def step(value, number=number):
                    progress(min(99, (number * 100 + value) // len(sources)))
                if timed_words:
                    words = transcription.transcribe(source.path, model, language=language, cancel_event=cancel,
                                                     progress=step, max_len=1)
                    results.append((source.id, source.name, transcription.group_words(words), words))
                else:
                    results.append((source.id, source.name, transcription.transcribe(
                        source.path, model, language=language, cancel_event=cancel, progress=step), []))
            return results

        def done(results):
            lines, empty, spelled, left_out = 0, [], "", []
            for source_id, name, cues, words in results:
                lost = getattr(words, "left_out", None) or getattr(cues, "left_out", None) or []
                left_out += [(source_id, name, entry) for entry in lost]  # Lines whisper seemed to invent.
                if not cues:
                    empty.append(name)
                    continue
                cues, words, note = self.vidu.spell_transcript(cues, words)  # Names as the owner taught Vidu.
                spelled = spelled or note
                if self._edit(lambda source_id=source_id, cues=cues, words=words: self.editor.set_source_transcript(
                        source_id, cues, words)):
                    lines += len(cues)
            message = f"Transcribed {len(results) - len(empty)} file(s): {lines} lines" \
                      + (" with word timings" if timed_words else "") + ". Search them in Media Bin > " \
                      "Transcript..., cut with Editing Tools > Cut by Transcript, or make captions from them." + spelled
            if empty:
                message += f" No speech found in: {', '.join(empty)}."
            if left_out:
                message += (f" {len(left_out)} line(s) were left out because nobody seems to speak there: the "
                            "Lines Left Out window lists them, and you can restore any.")
            self.statusBar().showMessage(message)
            if left_out:
                self._show_left_out_lines(left_out)
        self._start_job(work, done, "Transcribing offline (whisper)", "transcribe")

    def _show_left_out_lines(self, left_out) -> None:
        """The lines a transcription left out as invented (transcription.filter_hallucinations): (source id, file
        name, [start, end, text, reason, words]) each, listed with its time and reason in a window that stays open
        beside the editor; the ticked lines go back into their media's transcript, with their word timings (one
        undo)."""
        from timecode import format_tc
        dialog = QDialog(self)
        dialog.setWindowTitle("Lines Left Out")
        layout = QVBoxLayout(dialog)
        intro = QLabel("Whisper wrote these lines where nobody seems to speak (silence, a sound, a sign-off), so they "
                       "were left out of the transcript. Tick any line that was really said, then press Restore Ticked.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        listing = QListWidget()
        for _source_id, name, entry in left_out:
            item = QListWidgetItem(f"{format_tc(int(entry[0]), self.editor.project.fps)}  {name}: \"{entry[2]}\""
                                   f" - {entry[3]}")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            listing.addItem(item)
        layout.addWidget(listing)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        restore = buttons.addButton("Restore Ticked", QDialogButtonBox.ButtonRole.ActionRole)
        buttons.rejected.connect(dialog.close)
        layout.addWidget(buttons)
        waiting = list(left_out)

        def restore_ticked():
            rows = [row for row in range(listing.count()) if listing.item(row).checkState() == Qt.CheckState.Checked]
            if not rows:
                self.statusBar().showMessage("Tick the lines to restore first.")
                return
            by_source: dict[str, list] = {}
            for row in rows:
                by_source.setdefault(waiting[row][0], []).append(waiting[row][2])

            def change():
                with command_layer.group(self.editor, "Restore Left-out Lines"):
                    for source_id, entries in by_source.items():
                        source = self.editor.project.source(source_id)
                        cues = [list(cue) for cue in source.transcript] + [list(entry[:3]) for entry in entries]
                        words = [list(word) for word in source.transcript_words] + [
                            list(word) for entry in entries for word in entry[4]]
                        self.editor.set_source_transcript(source_id, cues, words or None)
            if self._edit(change):
                for row in reversed(rows):
                    listing.takeItem(row)
                    del waiting[row]
                self.statusBar().showMessage(f"{len(rows)} line(s) restored to the transcript. One undo removes "
                                             "them again.")
        restore.clicked.connect(restore_ticked)
        self._left_out_dialog = (dialog, listing, restore)
        dialog.show()

    # Sequence settings a new project starts with; while they are unchanged and the timeline is empty, the first
    # video added gives the timeline its shape and frame rate (owner's request of 12 November 2026).
    UNTOUCHED_SEQUENCE = (1920, 1080, 30)
    COMMON_RATES = ((23.976, "24000/1001"), (24.0, 24), (25.0, 25), (29.97, "30000/1001"), (30.0, 30), (48.0, 48),
                    (50.0, 50), (59.94, "60000/1001"), (60.0, 60), (100.0, 100), (119.88, "120000/1001"), (120.0, 120))

    def _first_video_shape(self, source_ids) -> tuple | None:
        """(width, height, fps) of the first video among ``source_ids`` when the open timeline is empty and still
        has a new project's settings; None otherwise (a size chosen on purpose is never changed)."""
        project = self.editor.project
        if project.clips:
            return None
        try:
            from frame_rate import frame_rate
            if (project.width, project.height, frame_rate(project.fps)) != self.UNTOUCHED_SEQUENCE:
                return None
        except ValueError:
            return None
        for source_id in source_ids:
            try:
                source = project.source(source_id)
            except ValueError:
                continue
            if source.media_type == "Video" and source.has_video and source.width > 0 and source.height > 0:
                width, height = source.width - source.width % 2, source.height - source.height % 2
                rate = min(self.COMMON_RATES, key=lambda pair: abs(pair[0] - (source.fps or 30.0)))
                fps = rate[1] if abs(rate[0] - (source.fps or 30.0)) < 0.05 else max(1, min(120, round(source.fps)))
                if width >= 16 and height >= 16:
                    return width, height, fps
        return None

    def _with_first_video_shape(self, source_ids, operation):
        """``operation`` (it puts media on the timeline), preceded - in the SAME undo step - by giving an empty new
        timeline the first video's shape; returns operation's result."""
        shape = self._first_video_shape(list(source_ids))
        if shape is None:
            return operation()
        width, height, fps = shape
        with command_layer.group(self.editor, "Add to Timeline"):
            self.editor.set_sequence_settings(width=width, height=height, fps=fps)
            result = operation()
        self._shape_note = f" The timeline took the video's shape: {width} x {height}."
        return result

    def _shape_message(self) -> str:
        note, self._shape_note = getattr(self, "_shape_note", ""), ""
        return note

    def three_point_edit(self, mode: str, source_id: str | None = None) -> None:
        """Insert/Overwrite a source's In/Out at the playhead: ``source_id`` (the Source monitor's buttons, the Media
        Bin's), else - for Sequence's "," and "." - the Source monitor's item, else the Media Bin's selection."""
        if source_id is None:
            source_id = self.source_monitor.source_id or self._bin_source_id()
        track_id = self.track_combo.currentData()
        if not source_id or not track_id:
            self.statusBar().showMessage("Select media in the Media Bin and a target track first.")
            return
        try:  # A sound-only item goes to the first sound track when the target is a picture track (and back).
            source, track = self.editor.project.source(source_id), self.editor.project.track(track_id)
        except ValueError:
            source = track = None
        if source is not None and track is not None and source.media_type != "Image":
            wanted = "Audio" if not source.has_video else "Video" if not source.has_audio else track.kind
            if wanted != track.kind:
                track_id = next((t.id for t in self.editor.project.tracks if t.kind == wanted and not t.locked),
                                track_id)
        operation = self.editor.insert_edit if mode == "insert" else self.editor.overwrite_edit
        position = self._playhead_ms
        if self._edit(lambda: self._with_first_video_shape([source_id],
                                                          lambda: operation(source_id, track_id, position))):
            self.statusBar().showMessage(("Inserted" if mode == "insert" else "Overwrote")
                                         + f" at {time_text(position)}. Undo restores the timeline."
                                         + self._shape_message())

    def add_selected_media(self) -> None:
        rows = sorted(self.media_table.selectionModel().selectedRows(), key=lambda item: item.row())
        if not rows:
            self.statusBar().showMessage("Select media in the Media Bin first.")
            return
        track_id = self.track_combo.currentData()
        for row in rows:
            source_id = self.media_table.item(row.row(), 0).data(Qt.ItemDataRole.UserRole)
            source = self.editor.project.source(source_id)
            in_ms = source.source_in_ms
            out_ms = source.source_out_ms or source.duration_ms
            if not self._edit(lambda source_id=source_id, in_ms=in_ms, out_ms=out_ms: self._with_first_video_shape(
                    [source_id], lambda: self.editor.add_clip(source_id, track_id, in_ms=in_ms,
                                                              duration_ms=out_ms - in_ms))):
                break

    def _clip_selected(self, clip_id: str) -> None:
        self.effects_panel.set_context(self.editor.project, clip_id, self._playhead_ms)
        selected = self._selected_clip_ids() if clip_id else []
        self.properties_panel.set_context(self.editor.project, selected, self._playhead_ms, self.editor.project.fps)
        self.text_panel.set_context(self.editor.project, selected, self._playhead_ms, self.editor.project.fps)
        self.sound_panel.set_context(self.editor.project, selected, self._playhead_ms, self.editor.project.fps)
        if clip_id and not self._refreshing:
            self._enter_timeline_mode()  # Clicking a clip: the monitor shows the sequence.
            self._auto_open_panels()
        self._update_canvas_context()
        if not clip_id:
            self.selection_label.setText("No clip selected")
            for widget in (self.audio_gain_spin, self.audio_fade_in_spin, self.audio_fade_spin_out):
                widget.blockSignals(True)
                widget.setEnabled(False)
            self.audio_gain_spin.blockSignals(False)
            return
        try:
            clip = self.editor.project.clip(clip_id)
            source = self.editor.project.source(clip.source_id)
        except ValueError:
            return
        self.selection_label.setText(source.name)
        self.selection_label.setToolTip(source.path or "Editable generated graphic")
        self.start_spin.setValue(clip.start_ms / 1000)
        self.in_spin.setValue(clip.in_ms / 1000)
        self.out_spin.setValue(clip.out_ms / 1000)
        self.clip_track.setCurrentIndex(self.clip_track.findData(clip.track_id))
        for widget in (self.audio_gain_spin, self.audio_fade_in_spin, self.audio_fade_spin_out):
            widget.blockSignals(True)
        self.audio_gain_spin.setValue(clip.audio_gain_db)
        self.audio_fade_in_spin.setValue(clip.audio_fade_in_ms / 1000)
        self.audio_fade_spin_out.setValue(clip.audio_fade_out_ms / 1000)
        for widget in (self.audio_gain_spin, self.audio_fade_in_spin, self.audio_fade_spin_out):
            widget.setEnabled(bool(source.has_audio))
            widget.blockSignals(False)

    def _auto_open_panels(self) -> None:
        """UI_GAP_LIST row 3: a selected clip brings the Properties panel to the front when it is docked behind
        another tab - not when Picture and Motion is in front (it shows the clip too), and never when the panel is
        closed: panels are never moved. A title opens its Text part, a sound clip its Sound part. Preferences >
        Open panels automatically switches this off."""
        preferences = getattr(self, "preferences", None)
        if preferences is None or not preferences.auto_open_panels:
            return
        # Step 16 batch 2: a caption opens the Captions panel (on its row), a title the Text panel, anything else
        # the Properties panel.
        from captions_panel import is_caption_clip
        from sound_panel import opens_for
        from text_panel import TextPanel
        project, clip_id = self.editor.project, self.timeline.selected_clip_id
        if clip_id and is_caption_clip(project, clip_id):
            if self._bring_forward("captions"):
                self._refresh_captions_panel(force=True)
                self.captions_panel.select_caption(clip_id)
        elif TextPanel.can_edit(project, self._selected_clip_ids()):
            self._bring_forward("text")
        elif opens_for(project, self._selected_clip_ids()):
            self._bring_forward("sound")  # A sound-only clip: the Sound panel.
        else:
            self._bring_forward("properties")
        panel = self.properties_panel
        if not panel.sections["text"].isHidden():
            panel.reveal_section("text")
        elif panel.sections["picture"].isHidden() and not panel.sections["sound"].isHidden():
            panel.reveal_section("sound")

    def _bring_forward(self, key: str) -> bool:
        """Row 3: bring a docked panel to the front when it is behind another tab - not over Picture and Motion when
        that is in front (it shows the clip too). A closed panel stays closed and nothing moves: False then."""
        dock = self.workspaces.dock(key)
        if dock.isHidden():
            return False
        inspector = self.workspaces.dock("inspector")
        inspector_in_front = not inspector.isHidden() and not inspector.visibleRegion().isEmpty()
        if dock.visibleRegion().isEmpty() and not inspector_in_front:
            dock.raise_()
        return True

    def _show_clip_view_menu(self) -> None:
        """The wrench under the timeline: tick what clips show."""
        menu = self.timeline.view_menu(self)
        menu.exec(self.clip_view_button.mapToGlobal(self.clip_view_button.rect().bottomLeft()))

    def _open_clip_effects(self, clip_id: str) -> None:
        """A clip's fx badge clicked: the clip is selected and Picture and Motion shows its effects."""
        self.timeline.set_selection([clip_id], clip_id)
        self._clip_selected(clip_id)
        self.workspaces.show_panel("inspector")

    def _clip_double_clicked(self, clip_id: str) -> None:
        """A clip double-clicked on the timeline: its panel shows (shown again if it was closed - the owner asked),
        a caption on its row with the words ready to edit, a title with its words."""
        from captions_panel import is_caption_clip
        from sound_panel import opens_for
        from text_panel import TextPanel
        project = self.editor.project
        if is_caption_clip(project, clip_id):
            self.workspaces.show_panel("captions")
            self._refresh_captions_panel(force=True)
            self.captions_panel.select_caption(clip_id, edit=True)
        elif TextPanel.can_edit(project, [clip_id]):
            self.workspaces.show_panel("text")
            self.text_panel.focus_text()
        elif opens_for(project, [clip_id]):
            self.workspaces.show_panel("sound")
        else:
            self.workspaces.show_panel("properties")

    def _refresh_captions_panel(self, *, force: bool = False) -> None:
        """The Captions panel follows the project while it shows; hidden, it refreshes when it shows again."""
        dock = self.workspaces.dock("captions") if hasattr(self, "workspaces") else None
        if dock is None:
            return
        if not force and (dock.isHidden() or dock.visibleRegion().isEmpty()):
            self._captions_stale = True
            return
        self._captions_stale = False
        project = self.editor.project
        self.captions_panel.set_context(project, self._playhead_ms, project.fps)
        try:
            self.captions_panel.set_brand_kit(self.brand_kit.project_kit())
        except (OSError, ValueError):
            self.captions_panel.set_brand_kit(None)

    def _keep_rnnoise_model(self, path: str) -> None:
        """The Sound panel's Voice denoise model (Model File...), kept for the next start."""
        self.preferences.rnnoise_model = str(path or "")
        try:
            save_preferences(self.preferences_path, self.preferences)
        except OSError as error:
            self.statusBar().showMessage(f"The Voice denoise model is used now but could not be kept for the next "
                                         f"start: {error}")

    def _match_loudness(self, clip_ids, target) -> None:
        """Sound panel > Auto-match: each clip's loudness is measured in the background (a render of the clip alone
        at 0 dB, project.loudness_probe), then the gains are set to reach the target - one undo step."""
        if self.job:
            self.sound_panel.set_measuring(False, "Another task is running. Press Auto-match when it ends.")
            return
        from sound_panel import matched_sentence, measure_loudness
        snapshot, revision, ids = clone_data(self.editor.project), self.editor.revision, list(clip_ids)
        self.sound_panel.set_measuring(True, f"Measuring the loudness of {len(ids)} clip{'s' if len(ids) != 1 else ''}"
                                             "...")
        notes = {}  # Per clip: measured on the speech alone (the speech map), or on everything (B3c, row 8).

        def done(measured):
            if self.editor.revision != revision:
                self.sound_panel.set_measuring(False, "The timeline changed while measuring. Press Auto-match again.")
                return
            self._run_panel_command("audio.match_loudness",
                                    {"clip_ids": ids, "target_lufs": float(target), "measured": dict(measured)})
            self.sound_panel.set_measuring(False, matched_sentence(float(target), notes))
        self._start_job(lambda cancel, progress: measure_loudness(snapshot, ids, self.cache_dir / "loudness", cancel,
                                                                   progress, notes=notes),
                        done, "Measuring loudness", "analyze")
        if self.job is not None:
            self.job.failed.connect(lambda message: self.sound_panel.set_measuring(False, f"Could not measure: "
                                                                                          f"{message}"))
            self.job.cancelled.connect(lambda: self.sound_panel.set_measuring(False, "Auto-match cancelled."))

    def _preview_sound_commands(self, commands) -> None:
        """A sound Level being dragged in the Sound panel: heard at once while the timeline plays (a paused frame has
        no sound, so nothing happens then)."""
        if not self.live_playback.playing:
            return
        scratch = self._scratch_editor(self.editor.project)
        try:
            for command_id, args in commands:
                command_layer.run(scratch, command_id, dict(args), source_name="ui")
        except (ValueError, TypeError):
            return
        self._start_live_playback(scratch.project, delay_ms=120)

    def _refresh_transcript_panel(self, *, force: bool = False) -> None:
        """The Transcript panel follows the project while it shows; hidden, it refreshes when it shows again."""
        dock = self.workspaces.dock("transcript") if hasattr(self, "workspaces") else None
        if dock is None:
            return
        if not force and (dock.isHidden() or dock.visibleRegion().isEmpty()):
            self._transcript_stale = True
            return
        self._transcript_stale = False
        project = self.editor.project
        self.transcript_panel.set_context(project, self._playhead_ms, project.fps)

    def _captions_from_transcript_ranges(self, ranges) -> None:
        """Transcript panel > Make captions: the spoken words in the ranges become captions with the saved caption
        template (or the Brand Kit's / the default look) - one undo."""
        from motion_templates import default_caption
        from transcript_panel import caption_cues
        cues = caption_cues(self.editor.project, ranges)
        if not cues:
            self.statusBar().showMessage("There are no spoken words there, so no captions were made.")
            return
        saved = self.presets.list_presets("caption")
        preset = self._choose_motion_template("caption", "Caption Template") if saved else None
        if saved and preset is None:
            return
        payload = preset.payload if preset else self.brand_kit.caption_payload(default_caption(self.editor.project))
        self._run_panel_command("captions.insert_template", {"payload": payload, "cues": cues})

    def _remember_track_heights(self, heights: dict) -> None:
        """The rows' heights the owner set, kept per sequence for this session (a view setting)."""
        self._sequence_track_heights[self.editor.project.sequence_name] = dict(heights)

    def _type_title(self, words: str, x: float, y: float) -> None:
        """Type tool: the words typed on the monitor become a title at the playhead on the first free picture track
        above the target (a new one when none is free), lasting Preferences > Default title length, with the last
        look used. One undo."""
        from text_panel import free_title_track, typed_title, typed_title_name
        if not words:
            return
        project = self.editor.project
        start = self._playhead_ms
        duration = getattr(self.preferences, "default_title_ms", 5000)
        try:
            graphic = typed_title(project, words, x, y, self.text_panel.last_look())
        except ValueError as error:
            self.statusBar().showMessage(str(error))
            return
        created: list[str] = []

        def run():
            revision = self.editor.revision
            try:
                with command_layer.group(self.editor, "Type a title"):
                    track_id = free_title_track(self.editor.project, self.track_combo.currentData() or "", start,
                                                start + duration)
                    if not track_id:
                        track_id = command_layer.run(self.editor, "track.add", {"kind": "Video"}, source_name="ui")
                    created.append(command_layer.run(self.editor, "graphic.add", {
                        "graphic": graphic, "track_id": track_id, "start_ms": start, "duration_ms": duration,
                        "name": typed_title_name(words)}, source_name="ui"))
            except (ValueError, OSError):
                if self.editor.revision != revision:
                    self.editor.discard_last_step()
                raise
        if self._edit(run) and created:
            self.timeline.set_selected(created[0])
            self._bring_forward("text")
            self.statusBar().showMessage("Title added at the playhead. Click again to type another; V returns to "
                                         "the selection tool.")

    def play_range(self, start_ms: int, end_ms: int) -> None:
        """Play from start_ms and stop at end_ms (a caption's line, from the Captions panel)."""
        if not self.editor.project.clips or end_ms <= start_ms:
            return
        if self.live_playback.playing:
            self.live_playback.pause()
        self._seek_timeline(start_ms)
        self._range_stop_ms = end_ms
        self._start_live_playback()

    def _run_panel_command(self, command_id: str, args) -> None:
        """A finished change in the Properties panel: one registered command, one undo step."""
        if self._translate_in_background([(command_id, args)]):
            return
        self._edit(lambda: command_layer.run(self.editor, command_id, dict(args), source_name="ui"))

    def _run_panel_commands(self, label: str, commands) -> None:
        """Several selected clips changed together: their commands as ONE undo step. If one is refused, the others
        are taken back too (and not left on Redo)."""
        if self._translate_in_background(list(commands)):
            return

        def run_all():
            revision = self.editor.revision
            try:
                with command_layer.group(self.editor, label):
                    for command_id, args in commands:
                        command_layer.run(self.editor, command_id, dict(args), source_name="ui")
            except (ValueError, OSError):
                if self.editor.revision != revision:
                    self.editor.discard_last_step()
                raise
        self._edit(run_all)

    def apply_browser_item(self, key: str, clip_ids: list | None = None) -> bool:
        """Effects & Presets (row 20): an item double-clicked goes on EVERY selected clip, one dropped on the
        timeline on that clip; one undo step. Subject Isolation opens its dialog (its person mask comes first)."""
        from effects_browser import commands_for
        if key == "effect:subject":
            self.isolate_subject_dialog(clip_ids[0] if clip_ids else None)
            return False
        ids = self._selected_clip_ids() if clip_ids is None else list(clip_ids)
        try:
            label, commands = commands_for(self.editor.project, key, ids, presets=self._presets_for_panel(),
                                           playhead_ms=self._playhead_ms, packages=(
                                               self.editor.effect_package_store.packages()
                                               if key.startswith("package:") and self.editor.effect_package_store
                                               else ()))
        except ValueError as error:
            self.statusBar().showMessage(str(error))
            return False
        revision = self.editor.revision
        self._run_panel_commands(label, commands)
        if self.editor.revision == revision:
            return False
        count = len(commands)
        self.statusBar().showMessage(f"{label}: {count} {'change' if count == 1 else 'changes'}. One undo step.")
        return True

    def _preview_panel_commands(self, commands) -> None:
        """A picture value being dragged in the Properties panel: shown on the monitor, nothing changed yet."""
        def apply(editor):
            for command_id, args in commands:
                command_layer.run(editor, command_id, dict(args), source_name="ui")
        self._preview_edit(apply)

    def add_volume_key(self, gain_db: float | None = None) -> None:
        """Keyframe the selected clip's volume at the playhead (dB, linear ramps between keys)."""
        clip = self._selected_clip()
        if not clip:
            return
        local = self._playhead_ms - clip.start_ms
        if not 0 <= local <= clip.duration_ms:
            self.statusBar().showMessage("Move the playhead inside the selected clip to add a volume key.")
            return
        if gain_db is None:
            gain_db, accepted = QInputDialog.getDouble(self, "Volume Key", "Clip volume at the playhead (dB):",
                                                       0.0, -60.0, 24.0, 1)
            if not accepted:
                return
        if self._edit(lambda: self.editor.set_volume_key(clip.id, local, gain_db)):
            count = len(self.editor.project.clip(clip.id).volume_keys)
            self.statusBar().showMessage(f"Volume key {gain_db:+.1f} dB set ({count} on this clip). "
                                         "Volume ramps linearly between keys.")

    def clear_volume_keys(self) -> None:
        clip = self._selected_clip()
        if clip and self._edit(lambda: self.editor.clear_volume_keys(clip.id)):
            self.statusBar().showMessage("Volume keys cleared. Undo restores them.")

    def unlink_selected_audio(self) -> None:
        clip = self._selected_clip()
        if clip and self._edit(lambda: self.editor.unlink_audio(clip.id)):
            self.statusBar().showMessage("Audio separated onto its own Audio-track clip (in sync). Move, trim or delete "
                                         "either one; Join Audio and Video Again re-joins them while aligned.")

    def _can_unlink(self, clip) -> bool:
        """Whether Separate Audio from Video applies to ``clip`` (a video clip still carrying its sound)."""
        if clip is None or clip.is_group or clip.parent_id or not clip.sound:
            return False
        project = self.editor.project
        try:
            track = project.track(clip.track_id)
            return track.kind == "Video" and not track.locked and project.source(clip.source_id).has_audio
        except ValueError:
            return False

    def _link_pair(self, clip):
        """The (picture, sound) clips Join Audio and Video would re-join for ``clip``, or None."""
        if clip is None:
            return None
        project = self.editor.project
        try:
            track = project.track(clip.track_id)
        except ValueError:
            return None
        if track.locked:
            return None

        def same_span(other) -> bool:
            # Only a pair the engine (Editor.link_audio) joins: same source, start, In, length and speed, on
            # unlocked tracks. A J/L cut or a moved sound clip gets no Join entry that would fail when clicked.
            return ((other.source_id, other.start_ms, other.in_ms, other.duration_ms, other.speed)
                    == (clip.source_id, clip.start_ms, clip.in_ms, clip.duration_ms, clip.speed)
                    and not project.track(other.track_id).locked)
        if track.kind == "Video" and not clip.sound:
            picture = clip
            sound = next((c for c in project.clips if same_span(c) and project.track(c.track_id).kind == "Audio"), None)
        elif track.kind == "Audio":
            sound = clip
            picture = next((c for c in project.clips if same_span(c) and not c.sound
                            and project.track(c.track_id).kind == "Video"), None)
        else:
            return None
        return (picture, sound) if picture is not None and sound is not None else None

    def link_selected_audio(self) -> None:
        clip = self._selected_clip()
        if not clip:
            return
        pair = self._link_pair(clip)
        if pair is None:
            self.statusBar().showMessage("Select a separated clip whose picture and sound start at the same time.")
            return
        picture, sound = pair
        if self._edit(lambda: self.editor.link_audio(picture.id, sound.id)):
            self.statusBar().showMessage("Audio and video joined again (one clip). Undo separates them.")

    def _selected_clip(self):
        if not self.timeline.selected_clip_id:
            self.statusBar().showMessage("Select a timeline clip first.")
            return None
        return self.editor.project.clip(self.timeline.selected_clip_id)

    def _clip_framing_info(self, project, clip, position_ms):
        """Display framing values mirroring media_engine's real geometry.

        The engine scales the source by ``min(cw/sw, ch/sh)`` (decrease), pads it
        centered onto the project canvas, then applies crop and transform on the
        full canvas: scale/x/y are canvas-based, the anchor is a fraction of the
        canvas, and a transform with default values and no keyframes is a no-op.
        """
        source = project.source(clip.source_id)
        if not source.has_video:
            return {"bounds": [], "manual": False, "scale": 1.0, "fit_rate": 1.0}
        width, height = (
            (project.width, project.height) if source.media_type == "Graphic" and not source.is_composition
            else (source.width, source.height)
        )
        if width <= 0 or height <= 0:
            return {"bounds": [], "manual": False, "scale": 1.0, "fit_rate": 1.0}
        fit_rate = min(project.width / width, project.height / height)
        fitted = (width * fit_rate, height * fit_rate)
        drawn_left = (project.width - fitted[0]) / 2
        drawn_top = (project.height - fitted[1]) / 2
        stamp = sequence_frame_stamp(project, position_ms)
        period = 1000/project.frame_rate
        offset = (max(0, stamp-clip.start_ms) if clip.is_group else
                  max(0, math.floor((stamp-clip.start_ms)/period)*period)) + clip.effect_offset_ms
        scale, x, y, angle = 1.0, 0.0, 0.0, 0.0
        anchor_x = anchor_y = 0.5
        crop = (0.0, 0.0, 1.0, 1.0)
        manual = False
        for effect in clip.effects:
            if not effect.enabled:
                continue
            if effect.kind == "crop" and any(effect.params.get(name) for name in ("left", "top", "right", "bottom")):
                crop = (
                    float(effect_value(effect, "left", offset)),
                    float(effect_value(effect, "top", offset)),
                    1.0 - float(effect_value(effect, "right", offset)),
                    1.0 - float(effect_value(effect, "bottom", offset)),
                )
                manual = True
            elif effect.kind == "transform" and (
                effect.keyframes or any(
                    effect.params.get(name, default) != default
                    for name, default in EFFECT_SPECS["transform"]["defaults"].items()
                )
            ):
                manual = True
                scale = max(0.01, float(effect_value(effect, "scale", offset)))
                x = float(effect_value(effect, "x", offset))
                y = float(effect_value(effect, "y", offset))
                angle = math.radians(float(effect_value(effect, "rotation", offset)))
                anchor_x = float(effect_value(effect, "anchor_x", offset))
                anchor_y = float(effect_value(effect, "anchor_y", offset))
        visible = (
            max(drawn_left, crop[0] * project.width),
            max(drawn_top, crop[1] * project.height),
            min(drawn_left + fitted[0], crop[2] * project.width),
            min(drawn_top + fitted[1], crop[3] * project.height),
        )
        if visible[2] <= visible[0] or visible[3] <= visible[1]:
            return {"bounds": [], "manual": manual, "scale": fit_rate * scale, "fit_rate": fit_rate}
        anchor = (anchor_x * project.width, anchor_y * project.height)
        cosine, sine = math.cos(angle), math.sin(angle)
        bounds = []
        for corner_x, corner_y in ((visible[0], visible[1]), (visible[2], visible[1]),
                                   (visible[2], visible[3]), (visible[0], visible[3])):
            delta_x, delta_y = corner_x - anchor[0], corner_y - anchor[1]
            bounds.append(
                (x + anchor[0] + scale * (cosine * delta_x - sine * delta_y),
                 y + anchor[1] + scale * (sine * delta_x + cosine * delta_y))
            )
        if clip.parent_id:
            from layer_groups import parent_bounds
            bounds, inherited_scale, inherited_manual = parent_bounds(project, clip, bounds, stamp)
            scale *= inherited_scale
            manual = manual or inherited_manual
        return {"bounds": bounds, "manual": manual, "scale": fit_rate * scale, "fit_rate": fit_rate}

    @staticmethod
    def motion_path(project, clip, samples: int = 120):
        """(path, keys) of the clip's anchor point in sequence pixels from its first enabled
        Transform with position keyframes; ([], []) when it does not move."""
        if clip.is_group or clip.parent_id:
            return [], []
        transform = next((e for e in clip.effects if e.enabled and e.kind == "transform"
                          and (e.keyframes.get("x") or e.keyframes.get("y"))), None)
        if transform is None:
            return [], []

        def anchor_at(clock):
            return (effect_value(transform, "x", clock) + effect_value(transform, "anchor_x", clock) * project.width,
                    effect_value(transform, "y", clock) + effect_value(transform, "anchor_y", clock) * project.height)
        offset = clip.effect_offset_ms
        path = [anchor_at(offset + clip.duration_ms * step / samples) for step in range(samples + 1)]
        times = sorted({k.time_ms for name in ("x", "y") for k in transform.keyframes.get(name, [])
                        if offset <= k.time_ms <= offset + clip.duration_ms})
        return path, [anchor_at(time) for time in times]

    def _update_canvas_context(self) -> None:
        """Show canvas/source dims, clip scale and bounds from project data only."""
        if self._mode == "timeline" or self.timeline.selected_clip_id:
            project = self.editor.project
            clip = None
            if self.timeline.selected_clip_id:
                try:
                    clip = project.clip(self.timeline.selected_clip_id)
                except ValueError:
                    clip = None
            bounds = []
            path, keys = [], []
            source_label, scale_label, fit_label = "", "", ""
            if clip:
                path, keys = self.motion_path(project, clip)
                info = self._clip_framing_info(project, clip, self._playhead_ms)
                if info["manual"]:
                    scale_label = f"{info['scale']:.2f} (Manual)"
                    fit_label = "Manual"
                else:
                    scale_label = f"{info['scale']:.2f} (Auto-fit)"
                    fit_label = "Auto"
                source_label = project.source(clip.source_id).name
                bounds = info["bounds"]
            self.preview.set_timeline_context(
                project.width, project.height,
                source=source_label, clip_scale=scale_label, fit=fit_label, bounds=bounds,
                motion_path=path, motion_keys=keys,
            )
            self.canvas_tools.set_context(project, clip, self._playhead_ms,
                                          panel_effect_kind=self.effects_panel.current_effect_kind())
        elif self._selected_source:
            self.canvas_tools.set_context(None, None, 0)
            preview_source = self.editor.project.source(self._selected_source)
            if preview_source.has_video:
                self.preview.canvas.set_context(
                    preview_source.width, preview_source.height, mode="source"
                )

    def split_selected(self) -> None:
        clip = self._selected_clip()
        if clip:
            self._edit(lambda: self.editor.split_clip(clip.id, self._playhead_ms))

    def apply_clip_framing(self, mode: str) -> None:
        clip = self._selected_clip()
        if clip:
            label = {"fit": "Fit to Canvas", "fill": "Fill Canvas", "reset": "Transform reset"}.get(mode, "Framing")
            if self._edit(lambda: self.editor.set_clip_framing(clip.id, mode)):
                self.statusBar().showMessage(f"{label} was saved for this clip. Export matches the preview.")

    def apply_clip_audio(self) -> None:
        if not self.timeline.selected_clip_id:
            return
        clip_id = self.timeline.selected_clip_id
        gain = float(self.audio_gain_spin.value())
        fade_in = round(self.audio_fade_in_spin.value() * 1000)
        fade_out = round(self.audio_fade_spin_out.value() * 1000)

        def change():
            current = self.editor.project.clip(clip_id)
            if (
                abs(current.audio_gain_db - gain) > 1e-9
                or current.audio_fade_in_ms != fade_in
                or current.audio_fade_out_ms != fade_out
            ):
                self.editor.set_clip_audio(
                    clip_id, gain_db=gain, fade_in_ms=fade_in, fade_out_ms=fade_out,
                )
        if self._edit(change):
            source = self.editor.project.clip(clip_id)
            self.statusBar().showMessage(
                f"Audio saved: gain {source.audio_gain_db:+.1f} dB, "
                f"fade in {source.audio_fade_in_ms} ms, fade out {source.audio_fade_out_ms} ms."
            )

    def trim_selected(self) -> None:
        clip = self._selected_clip()
        if clip:
            self._edit(lambda: self.editor.trim_clip(
                clip.id, round(self.in_spin.value() * 1000), round(self.out_spin.value() * 1000)
            ))

    def move_selected(self) -> None:
        clip = self._selected_clip()
        if clip:
            self._edit(lambda: self.editor.move_clip(
                clip.id, round(self.start_spin.value() * 1000), self.clip_track.currentData(),
                snap_ms=round(8000 / self.timeline.zoom()) if self.snap_box.isChecked() else 0,
            ))

    def reorder_selected(self, direction: int) -> None:
        clip = self._selected_clip()
        if clip:
            self._edit(lambda: self.editor.reorder_clip(clip.id, direction))

    def delete_selected(self, ripple: bool) -> None:
        ids = list(self.timeline.selected_ids)
        if not ids and self.timeline.selected_gap is not None:
            self.close_gap()  # A clicked gap and Delete (UI_GAP_LIST row 10).
            return
        if len(ids) > 1:
            self.autosave(checkpoint=True)
            if self._edit(lambda: self.editor.remove_clips(ids)):
                self.timeline.set_selected(None)
                self.statusBar().showMessage(f"{len(ids)} clips deleted" + (" (ripple works on one clip at a time)." if ripple else "."))
            return
        clip = self._selected_clip()
        if clip:
            if ripple:
                self.autosave(checkpoint=True)
            self._edit(lambda: self.editor.remove_clip(clip.id, ripple=ripple))

    def _selected_clip_ids(self) -> list[str]:
        ids = list(self.timeline.selected_ids)
        if not ids:
            clip = self._selected_clip()
            ids = [clip.id] if clip else []
        return ids

    def copy_selected_clips(self) -> bool:
        """Edit > Copy Clips (Ctrl+C on the timeline): the selection's clips, effects included."""
        ids = self._selected_clip_ids()
        if not ids:
            self.statusBar().showMessage("Select clips to copy.")
            return False
        try:
            self._clip_clipboard = self.editor.copy_clips(ids)
        except ValueError as error:
            self.statusBar().showMessage(str(error))
            return False
        count = len(self._clip_clipboard)
        self.statusBar().showMessage(f"{count} clip{'s' if count != 1 else ''} copied. Move the playhead and press Ctrl+V to paste.")
        return True

    def cut_selected_clips(self) -> None:
        """Edit > Cut Clips (Ctrl+X): copy, then delete (no ripple), one undo."""
        ids = self._selected_clip_ids()
        if not self.copy_selected_clips():
            return
        self.autosave(checkpoint=True)
        if self._edit(lambda: self.editor.remove_clips(ids)):
            self.timeline.set_selected(None)
            self.statusBar().showMessage(f"{len(ids)} clip{'s' if len(ids) != 1 else ''} cut. Press Ctrl+V at the playhead to paste.")

    def paste_clips(self) -> None:
        """Edit > Paste Clips (Ctrl+V): the copied clips start at the playhead on their own tracks."""
        if not self._clip_clipboard:
            self.statusBar().showMessage("Nothing to paste: select clips and press Ctrl+C first.")
            return
        records, position = list(self._clip_clipboard), self._playhead_ms
        created: list[str] = []
        if self._edit(lambda: created.extend(self.editor.paste_clips(records, position))):
            if created:
                self.timeline.set_selection(created, created[0])
            self.statusBar().showMessage(f"{len(created)} clip{'s' if len(created) != 1 else ''} pasted at the playhead. "
                                         "Undo removes them.")

    def duplicate_selected_clips(self) -> None:
        """Edit > Duplicate Clips (Ctrl+Shift+D): copies right after the selection, same tracks."""
        ids = self._selected_clip_ids()
        if not ids:
            self.statusBar().showMessage("Select clips to duplicate.")
            return
        created: list[str] = []
        if self._edit(lambda: created.extend(self.editor.duplicate_clips(ids))):
            if created:
                self.timeline.set_selection(created, created[0])
            self.statusBar().showMessage(f"{len(created)} clip{'s' if len(created) != 1 else ''} duplicated after the selection. "
                                         "Undo removes them.")

    def _timeline_move(self, clip_id: str, start: int, track_id: str) -> None:
        self._edit(lambda: self.editor.move_clip(clip_id, start, track_id))

    def _timeline_move_many(self, moves) -> None:
        if self._edit(lambda: self.editor.move_clips(list(moves))):
            self.statusBar().showMessage(f"{len(moves)} clips moved together. Undo restores them.")

    def _timeline_trim(self, clip_id: str, source_in: int, source_out: int) -> None:
        self._edit(lambda: self.editor.trim_clip(clip_id, source_in, source_out, keep_end=True))

    def _explorer_files_dropped(self, paths) -> None:
        if self.job:
            self.statusBar().showMessage("Wait for the current media job before dropping files.")
            return
        try:
            self.import_files([Path(str(path)) for path in paths])
        except (ValueError, OSError) as error:
            self._error("Import Media", str(error))

    # ----- everyday timeline tools (owner request 2026-11-05) -----
    def _tool_changed(self, name: str) -> None:
        for button, tool in ((self.select_button, "select"), (self.razor_button, "razor"), (self.type_button, "type"),
                             *((button, tool) for tool, button in getattr(self, "tool_buttons", {}).items())):
            button.blockSignals(True)
            button.setChecked(name == tool)
            button.blockSignals(False)
        # Step 16 batch 2 (row 17): the Type tool types on the Program monitor; the Text panel comes forward.
        typing = name == "type"
        self.canvas_tools.set_type_mode(typing)
        if typing:
            self.canvas_tools.set_type_look(self.text_panel.last_look())
            if self.editor.project.clips or self.editor.project.tracks:
                self._enter_timeline_mode()
            self._bring_forward("text")
            self.statusBar().showMessage("Type tool: click the picture in the monitor and type; Enter or Esc "
                                         "finishes. V returns to the selection tool.")

    def _choose_target_track(self, track_id: str) -> None:
        index = self.track_combo.findData(track_id)
        if index >= 0:
            self.track_combo.setCurrentIndex(index)

    def _track_header_toggle(self, track_id: str, field: str, value: bool) -> None:
        self._choose_target_track(track_id)
        if self._edit(lambda: self.editor.set_track_state(track_id, **{field: value})):
            track = self.editor.project.track(track_id)
            state = {"locked": "locked" if value else "unlocked", "hidden": "hidden" if value else "shown",
                     "muted": "muted" if value else "unmuted", "solo": "soloed" if value else "solo off"}[field]
            self.statusBar().showMessage(f"{track.name} {state}.")

    def _zoom_for_slider(self, step: int) -> float:
        """The zoom slider is logarithmic: step 0 is the timeline's MIN_ZOOM, the last step its MAX_ZOOM."""
        low, high = self.timeline.MIN_ZOOM, self.timeline.MAX_ZOOM
        return low * (high / low) ** (step / ZOOM_SLIDER_STEPS)

    def _sync_zoom_slider(self, zoom: float) -> None:
        low, high = self.timeline.MIN_ZOOM, self.timeline.MAX_ZOOM
        zoom = min(high, max(low, zoom))
        self.zoom_slider.blockSignals(True)
        self.zoom_slider.setValue(round(ZOOM_SLIDER_STEPS * math.log(zoom / low) / math.log(high / low)))
        self.zoom_slider.blockSignals(False)

    def flip_selected(self, axis: str) -> None:
        """Mirror / Flip from the clip menu: toggles the axis on the clip's flip effect (one undo)."""
        clip = self._selected_clip()
        if not clip or axis not in ("horizontal", "vertical"):
            return
        effect = next((e for e in clip.effects if e.kind == "flip"), None)
        if effect is None:
            done = self._edit(lambda: self.editor.apply_effect_preset(clip.id, "flip", {axis: True}, {}))
        else:
            done = self._edit(lambda: self.editor.update_effect(clip.id, effect.id, {axis: not effect.params.get(axis, False)}))
        if done:
            self.statusBar().showMessage(f"Mirror / Flip {axis} toggled (Picture and Motion lists the effect; Undo restores).")

    def _timeline_context_menu(self, clip_id: str, global_pos) -> None:
        menu = QMenu(self)
        if clip_id:
            for action in (self.split_action, self.delete_action, self.ripple_action):
                menu.addAction(action)
            menu.addSeparator()
            for action in (self.copy_clips_action, self.cut_clips_action, self.paste_clips_action, self.duplicate_action):
                menu.addAction(action)
            menu.addSeparator()
            menu.addAction("Enable / Disable Clip\tShift+E", self.toggle_selected_enabled)
            menu.addAction("Clip Speed...\tCtrl+R", self.set_selected_speed)
            menu.addAction("Freeze Frame at Playhead\tShift+F", self.freeze_frame_at_playhead)
            flip = menu.addMenu("Mirror / Flip")
            flip.addAction("Horizontal (left ↔ right)", lambda: self.flip_selected("horizontal"))
            flip.addAction("Vertical (top ↕ bottom)", lambda: self.flip_selected("vertical"))
            menu.addAction("Nest Selected Layers...", self.nest_selected_layers)
            menu.addSeparator()
            try:
                clip = self.editor.project.clip(clip_id)
            except ValueError:
                clip = None
            separate = menu.addAction("Separate Audio from Video (Unlink)\tCtrl+L", self.unlink_selected_audio)
            separate.setEnabled(self._can_unlink(clip))
            join = menu.addAction("Join Audio and Video Again (Link)\tCtrl+Shift+L", self.link_selected_audio)
            join.setEnabled(self._link_pair(clip) is not None)
            menu.addSeparator()
            menu.addAction("Auto Captions (transcribe + word highlight)...\tCtrl+Shift+C", self.auto_captions_dialog)
            menu.addAction("Reframe for Vertical / Shorts...\tCtrl+Alt+V", self.reframe_dialog)
            menu.addAction("Isolate Subject (blur / remove background)...", self.isolate_subject_dialog)
            menu.addAction("Put Behind the Speaker", self.put_title_behind_speaker)
            menu.addSeparator()
            menu.addAction(self.move_earlier_action)
            menu.addAction(self.move_later_action)
            menu.addSeparator()
            menu.addAction("Edit in Picture and Motion", self.show_inspector)
        else:
            menu.addAction(self.paste_clips_action)
            menu.addAction("Add Marker at Playhead...", self.add_marker)
            if self.timeline.selected_gap is not None:
                menu.addAction(self.close_gap_action)
            menu.addAction(self.close_gaps_action)
            menu.addAction(self.cut_all_action)
            menu.addAction("Zoom to Fit Sequence\t\\", self.timeline.zoom_to_fit)
            menu.addAction("Paste Effects to Selected", self.effects_panel.paste_effects) if self.timeline.selected_clip_id else None
            # What the timeline's old rows held (Premiere keeps these in the Sequence menu and here).
            menu.addSeparator()
            for action in (self._range_actions["Mark Timeline In"], self._range_actions["Mark Timeline Out"],
                           self.type_range_action, self._range_actions["Render Selected Range"],
                           self.render_preview_action):
                menu.addAction(action)
            menu.addSeparator()
            menu.addAction(self.add_video_track_action)
            menu.addAction(self.add_audio_track_action)
        self._context_menu = menu  # Kept alive while shown; popup() never blocks the event loop.
        menu.popup(global_pos)

    def _track_context_menu(self, track_id: str, global_pos) -> None:
        """Right-click on a track header: add / rename / reorder / delete tracks."""
        try:
            track = self.editor.project.track(track_id)
        except ValueError:
            return
        menu = QMenu(self)
        menu.addAction("Add Video Track Above", lambda: self.add_track_of("Video", above=track_id))
        menu.addAction("Add Audio Track", lambda: self.add_track_of("Audio"))
        menu.addSeparator()
        menu.addAction(f"Rename {track.name}...", lambda: self.rename_track_dialog(track_id))
        menu.addAction("Move Track Up", lambda: self._move_track(track_id, 1))
        menu.addAction("Move Track Down", lambda: self._move_track(track_id, -1))
        menu.addSeparator()
        menu.addAction(f"Delete {track.name} (empty tracks only)", lambda: self.delete_track(track_id))
        menu.addSeparator()
        self.timeline.fill_height_menu(menu)
        self._context_menu = menu
        menu.popup(global_pos)

    def add_track_of(self, kind: str, *, above: str | None = None) -> None:
        """A new track of ``kind``; a video track lands right above ``above`` when given."""
        created: list[str] = []
        if not self._edit(lambda: created.append(self.editor.add_track(kind))):
            return
        if above and created:
            project = self.editor.project
            order = [t.id for t in project.tracks]
            steps = order.index(created[0]) - order.index(above) - 1
            for _step in range(steps):
                if not self._edit(lambda: self.editor.move_track_order(created[0], -1)):
                    break
        name = self.editor.project.track(created[0]).name if created else kind
        self.statusBar().showMessage(f"{name} added. Undo removes it.")

    def rename_track_dialog(self, track_id: str) -> None:
        try:
            track = self.editor.project.track(track_id)
        except ValueError:
            return
        name, accepted = QInputDialog.getText(self, "Rename Track", "Track name:", text=track.name)
        if accepted and name.strip() and self._edit(lambda: self.editor.rename_track(track_id, name.strip())):
            self.statusBar().showMessage(f"Track renamed to {name.strip()}.")

    def _move_track(self, track_id: str, direction: int) -> None:
        if self._edit(lambda: self.editor.move_track_order(track_id, direction)):
            self.statusBar().showMessage("Track moved. Undo restores the order.")

    def delete_track(self, track_id: str) -> None:
        try:
            name = self.editor.project.track(track_id).name
        except ValueError:
            return
        if self._edit(lambda: self.editor.remove_track(track_id)):
            self.statusBar().showMessage(f"{name} deleted. Undo restores it.")

    def _timeline_sources_dropped(self, source_ids, start_ms: int, track_id: str) -> None:
        self.autosave(checkpoint=True)
        created: list[str] = []
        def insert() -> None:
            created.extend(self._with_first_video_shape(
                source_ids, lambda: self.editor.add_sources_at(list(source_ids), track_id, int(start_ms))))
        if self._edit(insert) and created:
            self.timeline.set_selected(created[0])
            count = len(created)
            self.statusBar().showMessage(
                f"Placed {count} clip{'s' if count != 1 else ''}. One undo step removes them all." + self._shape_message()
                + self._music_note(source_ids)
            )

    def _music_note(self, source_ids) -> str:
        """B14: " " + the plain warning when ordinary music was put into an Islamic video ("" otherwise). A warning
        only: the owner's choice is never blocked."""
        from nasheeds import music_warning
        try:
            warning = music_warning(self.editor.project, list(source_ids), getattr(self, "nasheed_library", None))
        except (OSError, ValueError):
            return ""
        return f" {warning}" if warning else ""

    def _track_selected(self, _index=None) -> None:
        track_id = self.track_combo.currentData()
        if not track_id:
            return
        track = self.editor.project.track(track_id)
        self.timeline.set_target(track_id)
        for box, value in ((self.lock_box, track.locked), (self.mute_box, track.muted),
                           (self.solo_box, track.solo), (self.hide_box, track.hidden)):
            box.blockSignals(True)
            box.setChecked(value)
            box.blockSignals(False)
        for spin, value in ((self.track_gain_spin, track.gain_db), (self.track_pan_spin, track.pan)):
            spin.blockSignals(True)
            spin.setValue(value)
            spin.blockSignals(False)
        self.hide_box.setEnabled(track.kind == "Video")

    def _apply_track_mix(self) -> None:
        track_id = self.track_combo.currentData()
        if self._refreshing or not track_id:
            return
        track = self.editor.project.track(track_id)
        gain, pan = self.track_gain_spin.value(), self.track_pan_spin.value()
        if (round(gain, 2), round(pan, 3)) != (track.gain_db, track.pan):
            self._edit(lambda: self.editor.set_track_state(track_id, gain_db=gain, pan=pan))

    def _set_track(self, field: str, value: bool) -> None:
        if not self._refreshing and self.track_combo.currentData():
            self._edit(lambda: self.editor.set_track_state(self.track_combo.currentData(), **{field: value}))

    def _enter_timeline_mode(self, *, request: bool = True) -> None:
        """The monitor follows the sequence (paused frames, live playback) until Source Preview is chosen.

        Owner report (5 Nov 2026): a title added to the timeline only appeared after
        "preparing" playback, because the monitor stayed in source mode until then."""
        if self._mode == "timeline" or not self.editor.project.clips:
            return
        self._mode = "timeline"
        self._preview_revision = -1
        self.preview.monitor_auto = False
        self.preview.invalidate_timeline(self.editor.project.duration_ms, self._playhead_ms)
        self._update_canvas_context()
        if request:
            self._request_live_frame()

    def _seek_timeline(self, position: int) -> None:
        if self._refreshing:
            return
        self._enter_timeline_mode(request=False)
        self._playhead_ms = max(0, min(position, self.editor.project.duration_ms))
        self.timeline.set_playhead(self._playhead_ms)
        self.effects_panel.update_playhead(self._playhead_ms)
        self._update_canvas_context()
        self._show_playhead_fields(self._playhead_ms)
        if self.live_playback.playing:
            self._start_live_playback(delay_ms=80)  # Keep playing from the new position (latest wins).
            return
        if self._mode == "timeline" and self._preview_revision == self.editor.revision:
            if self._prepared_window is not None and not (
                    self._prepared_window.start_ms(self.editor.project) <= self._playhead_ms < self._prepared_window.end_ms(self.editor.project)):
                self._preview_revision = -1
                self.preview.invalidate_timeline(self.editor.project.duration_ms, self._playhead_ms)
                self._request_live_frame()
                return
            # The cached preview matches the edit; move the (paused) player.
            self.preview.set_position(self._playhead_ms, seek_player=True)
            return
        if not self.editor.project.clips:
            return
        if self.preview.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.preview.player.pause()
            self.statusBar().showMessage("Paused while the edited frame prepares. Play Timeline re-renders playback.")
        self._request_live_frame()

    def _request_live_frame(self, project=None) -> None:
        """Show the current paused frame from the shared graph; playback prep stays separate.

        Deliberately NOT gated on ``self.job``: imports, playback preparation,
        range renders and exports run on immutable snapshots, so the monitor
        keeps following seeks and edits while they run (previously it stayed
        stale for the whole job).
        """
        if self._refreshing or self._mode != "timeline" or self._composition_workspace or self._closing_waveforms:
            return  # A closed window renders no paused frame into its cache (suite of 15 Nov).
        if not self.editor.project.clips:
            if self.live_playback.playing:
                self.live_playback.pause()
            return
        if self.live_playback.playing:
            # Edits and slider gestures while playing: continue from here with the change applied.
            self._start_live_playback(project, delay_ms=120)
            return
        if self.preview.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            return
        target = self._preview_project(project if project is not None else self.editor.project)
        self._live_token = self.live_preview.request(
            target,
            self._playhead_ms,
            height=self._preview_height(),
            bypass_effects=self.fast_preview.isChecked(),
        )

    def _live_frame_ready(self, path: str, token: int, elapsed_ms: float) -> None:
        if (token != self._live_token or self._mode != "timeline" or
                self._preview_revision == self.editor.revision or self.live_playback.playing or
                self.preview.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState):
            return  # A current prepared playback preview (or live playback) owns the monitor.
        try:
            self.preview.show_frame(path, self._playhead_ms, self.editor.project.duration_ms, token)
        except (OSError, ValueError):
            self.statusBar().showMessage("The paused frame could not be loaded. Clear Preview Cache, then seek to retry.")
            return
        self._update_scopes("Paused frame")
        if self._live_token == token:
            cached = self.live_preview.metrics.get(token, {}).get("cache_hit")
            self.preview.set_badge(f"Paused frame · {self._quality_badge()} · "
                                   + ("cached" if cached else f"{elapsed_ms:.0f} ms"), "ok")
            bypassed = " (effects bypassed)" if self.fast_preview.isChecked() else ""
            current = self.statusBar().currentMessage()
            # The monitor's badge shows the timing; the status bar keeps the result of the last action (paused
            # frames arrive within ~0.1 s now and used to replace messages such as "Removed 1 range").
            if not current or current.startswith(("Paused frame", "Updating paused frame", "Timeline changed.")):
                self.statusBar().showMessage(
                    f"Paused frame{bypassed} updated in {elapsed_ms:.0f} ms. Export always uses full effects."
                )

    def _quality_badge(self) -> str:
        return self.quality_combo.currentText() + (" · effects bypassed" if self.fast_preview.isChecked() else "")

    def _live_busy_changed(self, busy: bool) -> None:
        if self.live_playback.playing:
            return
        if busy and self._mode == "timeline" and self._preview_revision != self.editor.revision:
            self.preview.set_badge(f"Rendering paused frame · {self._quality_badge()}", "busy")

    def _live_frame_intermediate(self, path: str, token: int, _elapsed_ms: float) -> None:
        """While scrubbing/dragging, show the newest FINISHED frame at once.

        LivePreview guarantees it is older than the newest request and newer
        than anything already shown; the final frame replaces it.
        """
        if (self._live_token is None or token >= self._live_token or self._mode != "timeline"
                or self._preview_revision == self.editor.revision or self.live_playback.playing
                or self.preview.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState):
            return
        try:
            self.preview.show_frame(path, self._playhead_ms, self.editor.project.duration_ms, token)
        except (OSError, ValueError):
            return
        self.preview.set_badge("Updating… showing last finished frame", "busy")
        self.statusBar().showMessage("Updating paused frame… (showing the last finished frame)")

    def _queue_thumbnails(self) -> None:
        """Media Bin thumbnails, one at a time in the background (cached). None once the window closes (a refresh
        still queued then started one that wrote into the closed window's cache: suite of 15 Nov)."""
        if self._thumb_job is not None or not hasattr(self, "media_table") or self._closing_waveforms:
            return
        waiting = [s for s in self.editor.project.sources if s.media_type in ("Video", "Image")
                   and s.id not in self._thumbnails and s.id not in self._thumb_failed and Path(s.path).is_file()]
        if not waiting:
            return
        source = waiting[0]
        from thumbnails import load_or_create
        cache = self.cache_dir / "thumbnails"
        job = Job(lambda cancel, _progress, source=source: load_or_create(cache, source, cancel), self)
        self._thumb_job = job

        def ready(path, source_id=source.id):
            if not path:
                self._thumb_failed.add(source_id)
                return
            self._thumbnails[source_id] = str(path)
            self.timeline.set_thumbnail(source_id, path)  # Row 12: the head of its clips shows it too.
            for row in range(self.media_table.rowCount()):
                item = self.media_table.item(row, 0)
                if item and item.data(Qt.ItemDataRole.UserRole) == source_id:
                    item.setIcon(QIcon(str(path)))
            self.media_browser.set_thumbnail(source_id, str(path))  # The picture grid and the header too.

        def finished():
            self._thumb_job = None
            job.deleteLater()
            if not self._closing_waveforms:
                QTimer.singleShot(0, self._queue_thumbnails)
        job.succeeded.connect(ready)
        job.failed.connect(lambda _message, source_id=source.id: self._thumb_failed.add(source_id))
        job.cancelled.connect(lambda source_id=source.id: self._thumb_failed.add(source_id))
        job.finished.connect(finished)
        job.start()

    def _queue_auto_proxies(self) -> None:
        """Preview proxies for heavy video (owner's 4K phone footage), one at a time in
        the background as soon as it is in the bin. Never blocks jobs; export reads originals."""
        if self._proxy_job is not None or not hasattr(self, "media_table") or self._closing_waveforms:
            return
        preferences = getattr(self, "preferences", None)
        if preferences is None or not preferences.auto_proxies:
            return
        from proxies import make_proxy, proxy_dimensions, ready_proxy
        folder = self.data_dir / "proxies"
        waiting = [source for source in self.editor.project.sources
                   if source.media_type == "Video" and not source.is_composition and source.id not in self._proxy_failed
                   and (int(source.height or 0) >= preferences.auto_proxy_min_height or source.is_hdr)
                   and Path(source.path).is_file()
                   and proxy_dimensions(int(source.width or 0), int(source.height or 0)) is not None
                   and ready_proxy(folder, source) is None]
        if not waiting:
            return
        source = deepcopy(waiting[0])
        remaining = len(waiting) - 1
        job = Job(lambda cancel, progress: make_proxy(source, folder, cancel_event=cancel, progress=progress), self)
        self._proxy_job = job
        self.proxy_label.setText(f"Proxy: {source.name} 0%")
        job.progress.connect(lambda value: self.proxy_label.setText(f"Proxy: {source.name} {value}%"))

        def ready(_path):
            self.proxy_label.setText(f"Proxy ready: {source.name}")
            self.statusBar().showMessage(
                f"Preview proxy made for {source.name}" + (f"; {remaining} more to go." if remaining else
                ". Playback reads it while Proxies is on; export always reads the original."))
            if self.use_proxies.isChecked() and any(clip.source_id == source.id for clip in self.editor.project.clips):
                self._quality_changed(0)  # The paused frame / live playback switch to the proxy.

        def failed(message):
            self._proxy_failed.add(source.id)
            self.proxy_label.setText("")
            logging.getLogger("cutroom").warning("Automatic proxy for %s skipped: %s", source.name, message)

        def finished():
            self._proxy_job = None
            job.deleteLater()
            if not self._closing_waveforms:
                QTimer.singleShot(0, self._queue_auto_proxies)
        job.succeeded.connect(ready)
        job.failed.connect(failed)
        job.cancelled.connect(lambda: self._proxy_failed.add(source.id))
        job.finished.connect(finished)
        job.start()

    def _queue_vision(self) -> None:
        """Phase B (step 14): after media is imported into the open project, its vision caches are filled in the
        background a moment after the import - and each later edit - settles (VISION_DELAY_MS): the shots of every
        video, the frames of the sample points and their faces with the face model (vision.fill_caches). Cached by
        content, so a later run reads only what is new; it holds while anything plays (self.vision.paused). A
        project opened without an import is looked at when the critic needs it, never behind the owner's back."""
        if (self._closing_waveforms or not getattr(self, "_vision_armed", False) or not hasattr(self, "_vision_timer")
                or self._vision_job is not None):
            return
        if self.editor.revision == self._vision_revision:
            return
        if not any(source.media_type == "Video" for source in self.editor.project.sources):
            self._vision_revision = self.editor.revision
            return
        self._vision_timer.start(self.VISION_DELAY_MS)  # Restarted by every edit: it runs once things settle.

    def _start_vision_fill(self) -> None:
        if self._closing_waveforms or self._vision_job is not None:
            return
        if self.job is not None:  # A media job the owner started goes first; look again after it.
            self._vision_timer.start(self.VISION_DELAY_MS)
            return
        from PySide6.QtCore import QThread
        from vision import fill_caches
        revision, store, skip = self.editor.revision, self.vision, frozenset(self._vision_failed)
        project = clone_data(self.editor.project)
        job = Job(lambda cancel, progress: fill_caches(project, store, cancel, progress, skip=skip), self)
        self._vision_job = job

        def ready(report):
            self._vision_failed.update(report.get("failed", ()))
            self._vision_revision = revision

        def failed(message):
            logging.getLogger("cutroom").warning("The background vision analysis stopped: %s", message)
            self._vision_revision = revision

        def finished():
            self._vision_job = None
            job.deleteLater()
            if not self._closing_waveforms:
                QTimer.singleShot(0, self._queue_vision)
        job.succeeded.connect(ready)
        job.failed.connect(failed)
        job.finished.connect(finished)
        job.start(QThread.Priority.LowPriority)

    def _vision_playback(self, playing: bool) -> None:
        """The background vision analysis (and a critic's look) holds while the timeline or the source plays."""
        if playing:
            self.vision.paused.set()
        else:
            self.vision.paused.clear()

    def _queue_waveforms(self) -> None:
        """Compute missing clip waveforms one at a time in the background (none once the window closes)."""
        if (getattr(self, "_waveform_job", None) is not None or not hasattr(self, "timeline")
                or getattr(self, "_closing_waveforms", False)):
            return
        from composition_data import iter_sources
        used = {clip.source_id for clip in self.editor.project.clips}
        shown = self.source_monitor.source_id if self.source_monitor.sound_only else ""
        used.add(shown)  # Row 8: the Source monitor's sound-only item shows its waveform too (it goes first).
        waiting = [source for source in iter_sources(self.editor.project)
                   if source.id in used and source.has_audio and source.media_type != "Graphic"
                   and source.id not in self.timeline.waveforms and source.id not in self._waveform_failed
                   and Path(source.path).is_file()]
        if not waiting:
            return
        source = next((source for source in waiting if source.id == shown), waiting[0])
        from waveforms import load_or_compute
        cache = self.cache_dir / "waveforms"
        # Plan v2 B4: a long recording shows its first minutes while the rest is read (``partial``, every 5 minutes
        # of sound, the first after about 1 s); a cached waveform comes back whole at once.
        emit = self._waveform_signals.partial.emit
        job = Job(lambda cancel, _progress, path=source.path, source_id=source.id: load_or_compute(
            cache, path, cancel, partial=lambda peaks: emit(source_id, peaks)), self)
        self._waveform_job = job
        self._waveform_reading = source.id

        def ready(peaks, source_id=source.id):
            self._waveform_reading = ""
            self.timeline.set_waveform(source_id, peaks)
            self.source_monitor.set_peaks(source_id, peaks)

        def failed(_message, source_id=source.id):
            self._waveform_stopped(source_id)
            self.source_monitor.set_peaks(source_id, b"")

        def finished():
            self._waveform_job = None
            self._waveform_reading = ""
            job.deleteLater()
            if not self._closing_waveforms:
                QTimer.singleShot(0, self._queue_waveforms)
        job.succeeded.connect(ready)
        job.failed.connect(failed)
        job.cancelled.connect(lambda source_id=source.id: self._waveform_stopped(source_id))
        job.finished.connect(finished)
        job.start()

    def _waveform_partial(self, source_id: str, peaks) -> None:
        """The first minutes of a long recording's waveform (more each 5 minutes read): the timeline draws them."""
        if source_id == self._waveform_reading and not self._closing_waveforms:
            self.timeline.set_waveform(source_id, peaks)

    def _waveform_stopped(self, source_id: str) -> None:
        """A waveform read that failed or was cancelled: not tried again, and a part shown so far is taken away (a
        waveform that ends early would look like silence)."""
        self._waveform_reading = ""
        self._waveform_failed.add(source_id)
        if source_id in self.timeline.waveforms:
            del self.timeline.waveforms[source_id]
            self.timeline.viewport().update()

    def _refresh_history(self) -> None:
        labels, current = self.editor.history()
        commands = self.editor.history_commands()  # The registered commands each step holds (undo is built on them).
        self.history_list.blockSignals(True)
        self.history_list.clear()
        for index, label in enumerate(labels):
            item = QListWidgetItem(f"{index}. {label}" if index else label)
            tip = ""
            if index > current:
                item.setForeground(theme_color("text.faint"))
                tip = "Undone step - click to redo up to here."
            elif index == current:
                font = item.font()
                font.setBold(True)
                item.setFont(font)
                tip = "Current state"
            if index < len(commands) and commands[index]:
                tip = "\n".join(filter(None, [tip, "Commands: " + ", ".join(commands[index])]))
            if tip:
                item.setToolTip(tip)
            self.history_list.addItem(item)
        self.history_list.setCurrentRow(current)
        self.history_list.scrollToItem(self.history_list.item(current))
        self.history_list.blockSignals(False)

    def _history_clicked(self, item) -> None:
        row = self.history_list.row(item)
        if row != self.editor.history()[1]:
            self._edit(lambda: self.editor.go_to_history(row))
            self.statusBar().showMessage("Moved through History. Make a new change to continue from here.")

    def show_scopes(self) -> None:
        """The Scopes panel (histogram / waveform / RGB parade / vectorscope of the monitor's frame)."""
        self.workspaces.show_panel("scopes")
        self._update_scopes("Current frame")

    def _update_scopes(self, label: str) -> None:
        scopes = self._visible_scopes()
        if scopes is not None and not self.preview.canvas.image.isNull():
            scopes.update_image(self.preview.canvas.image, label)

    def _visible_scopes(self):
        """The Scopes panel when it is built (never built just for this) and can be seen, else None. isVisible() is
        also True for a dock behind another panel's tab; its visible region is empty then, and the per-pixel analysis
        is skipped for a panel nobody can see."""
        workspaces = getattr(self, "workspaces", None)
        scopes = workspaces.built("scopes") if workspaces is not None else None
        if scopes is not None and scopes.isVisible() and not scopes.visibleRegion().isEmpty():
            return scopes
        return None

    def _update_scopes_playing(self, image) -> None:
        """Live playback's frame (plan v2 B4): the open scopes follow at most 8 frames a second
        (scopes.update_playing skips the rest). The frame is the one playback already shows: nothing extra is
        decoded. Paused, the scopes read the paused frame as before (_update_scopes)."""
        scopes = self._visible_scopes()
        if scopes is not None and image is not None and not image.isNull():
            scopes.update_playing(image)

    def _live_frame_failed(self, message: str, token: int) -> None:
        if token == self._live_token:
            self.statusBar().showMessage(f"Paused frame unavailable: {message}")

    def _preview_edit(self, operation) -> None:
        """Show a slider-gesture value immediately without committing or creating undo history."""
        if not self.editor.project.clips:
            return
        # The Editor works on its own copy (its constructor clones the project, since 5c42eef): the frame shows
        # THAT copy. Showing a separate clone, as before, showed the picture without the dragged value.
        scratch = self._scratch_editor(self.editor.project)
        try:
            operation(scratch)
        except (ValueError, TypeError):
            return
        self._request_live_frame(scratch.project)

    def _preview_position(self, position: int) -> None:
        if self._mode == "timeline" and self._preview_revision == self.editor.revision:
            self._playhead_ms = position
            self.timeline.set_playhead(position)
            self.effects_panel.update_playhead(position)
            self._show_playhead_fields(position)

    def _show_playhead_fields(self, position: int) -> None:
        """The playhead fields (the timecode, the hidden seconds box) and the Properties panel follow the playhead;
        no signal goes back."""
        self.playhead_spin.blockSignals(True)
        self.playhead_spin.setValue(position / 1000)
        self.playhead_spin.blockSignals(False)
        self.playhead_edit.set_ms(position)
        self.properties_panel.update_playhead(position)
        self.captions_panel.update_playhead(position)
        self.text_panel.update_playhead(position)
        self.transcript_panel.update_playhead(position)

    def _preview_height(self) -> int | None:
        return [self._auto_height, 360, 540, 720, None][self.quality_combo.currentIndex()]

    def _quality_changed(self, _index: int) -> None:
        if self._refreshing:
            return
        self._preview_revision = -1
        self._request_live_frame()

    def _lower_auto_quality(self) -> None:
        if self.quality_combo.currentIndex() == 0 and self._auto_height > 360:
            self._auto_height = 360
            self.quality_combo.setItemText(0, "Auto (360p)")
            self.statusBar().showMessage("Playback is falling behind. Auto preview is switching to 360p.")
            if not self.job:
                self.prepare_timeline(autoplay=True)

    # ----- live playback (owner request 2026-11-05: play at once, every effect, no preparing) -----
    def toggle_timeline_play(self) -> None:
        """Play / Pause: live streaming from the playhead, or the prepared file when it is current."""
        if self._mode != "timeline":
            if not self.preview.player.source().isEmpty():
                self.preview.toggle_play()  # Source monitor.
            return
        if self.live_playback.playing:
            self._pause_live_playback()
            return
        loop = self._loop_bounds()
        if loop is None and self._preview_revision == self.editor.revision and self.preview.playback_ready:
            self.preview.toggle_play()  # The prepared (smooth) file matches the edit.
            return
        if not self.editor.project.clips:
            self.statusBar().showMessage("Add clips to the timeline to play it.")
            return
        if loop is not None and not loop[0] <= self._playhead_ms < loop[1]:
            self._playhead_ms = loop[0]  # Loop: playing starts at the In.
        elif self._playhead_ms >= self.editor.project.duration_ms:
            self._playhead_ms = 0
        self._start_live_playback()

    def _start_live_playback(self, project=None, *, delay_ms: int = 0) -> None:
        if self.preview.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.preview.player.pause()
        self.live_preview.cancel()
        self._live_token = None
        target = self._preview_project(project if project is not None else self.editor.project)
        self.live_playback.start(target, self._playhead_ms, height=self._preview_height(),
                                 bypass_effects=self.fast_preview.isChecked(), delay_ms=delay_ms)

    def _pause_live_playback(self) -> None:
        position = self.live_playback.pause()
        self._seek_timeline(min(position, self.editor.project.duration_ms))  # Exact paused frame follows.

    def stop_timeline_play(self) -> None:
        if self.live_playback.playing:
            self.live_playback.pause()
        self._seek_timeline(0)

    def _live_playback_frame(self, image, position: int) -> None:
        if self._mode != "timeline":
            return
        loop = self._loop_bounds()
        if loop is not None and position >= loop[1] and self.live_playback.playing:
            self._seek_timeline(loop[0])  # Loop: back to the In; playing restarts from there.
            return
        stop = getattr(self, "_range_stop_ms", None)
        if stop is not None and position >= stop and self.live_playback.playing:
            self._range_stop_ms = None  # A caption's line played (Captions panel): stop at its end.
            self.live_playback.pause()
            self._seek_timeline(stop)
            return
        self._playhead_ms = position
        self.preview.show_live_image(image, position, self.editor.project.duration_ms)
        self._update_scopes_playing(image)
        self.timeline.set_playhead(position)
        self.effects_panel.update_playhead(position)
        self._show_playhead_fields(position)

    def _live_playback_state(self, playing: bool) -> None:
        if not playing:
            self._range_stop_ms = None
        self._self_test_playback(playing)  # A running Self-Test waits while the timeline plays.
        self.vidu.playback(playing)  # Vidu's runs pause while the timeline plays (addendum section 2.1).
        self._vision_playback(playing)  # So does the vision analysis (step 14).
        self.preview.set_live_playing(playing)
        self.timeline_button.setText("Pause Timeline" if playing else "Play Timeline")
        self.canvas_tools.enabled = not playing  # Handles return with the paused frame.
        self.canvas_tools.set_context(self.canvas_tools.project, self.canvas_tools.clip, self._playhead_ms,
                                      panel_effect_kind=self.effects_panel.current_effect_kind())
        if playing:
            self.statusBar().showMessage("Live playback: every effect and title from the playhead. "
                                         "Edits apply while playing; Space pauses.")

    def _live_playback_ended(self, position: int) -> None:
        loop = self._loop_bounds()
        if loop is not None:  # The range reaches the sequence's end: play it again from the In.
            self._playhead_ms = loop[0]
            self.timeline.set_playhead(loop[0])
            self._start_live_playback()
            return
        self._seek_timeline(min(position, self.editor.project.duration_ms))
        self.statusBar().showMessage("Reached the end of the sequence.")

    def _live_playback_failed(self, message: str) -> None:
        logging.getLogger("cutroom").warning("Live playback failed: %s", message)
        self.preview.set_badge("Live playback failed", "busy")
        self.statusBar().showMessage("Live playback failed: " + message.splitlines()[-1][:200] if message else
                                     "Live playback failed.")
        self._request_live_frame()

    def _live_playback_slow(self, fps: float) -> None:
        if self.quality_combo.currentIndex() == 0 and self._auto_height > 360:
            self._auto_height = 360
            self.quality_combo.setItemText(0, "Auto (360p)")
            self.statusBar().showMessage(f"Playback managed {fps:.0f} fps. Auto preview is switching to 360p.")
            if self.live_playback.playing:
                self._start_live_playback()
            return
        self.statusBar().showMessage(
            f"Playback is slower than real time ({fps:.0f} fps), so sound is off. Use Fast Preview, a lower "
            "Quality, or Render Preview for a smooth file. Export is unaffected.")

    def prepare_timeline(self, *, autoplay: bool = False) -> None:
        if self.job or not self.editor.project.clips:
            self.statusBar().showMessage("Add clips to the timeline, or wait for the current job.")
            return
        if self.live_playback.playing:
            self._playhead_ms = self.live_playback.pause()
        snapshot = Project.from_dict(self.editor.project.to_dict())
        self.live_preview.cancel()
        self._live_token = None
        for source_id in {clip.source_id for clip in snapshot.clips}:
            source = snapshot.source(source_id)
            if source.media_type != "Graphic" and not Path(source.path).is_file():
                self._error("Missing media", "Relink the missing Media Bin files before preparing or exporting this sequence.")
                return
        snapshot, proxied = self._preview_project(snapshot, counted=True)
        use_proxies = self.use_proxies.isChecked()
        height = self._preview_height()
        bypass_effects = self.fast_preview.isChecked()
        quality_label = self.quality_combo.currentText() + (f" · {proxied} proxied" if proxied else "")
        key = playback_cache_key(snapshot, height=height, bypass_effects=bypass_effects, cache_epoch=self._cache_epoch)
        destination = self.cache_dir / f"preview_{key}_{height or 'full'}.mp4"
        while is_pinned(self.cache_dir, destination.name):
            key = hashlib.sha256((key + ":source").encode("ascii")).hexdigest()
            destination = self.cache_dir / f"preview_{key}_{height or 'full'}.mp4"
        revision = self.editor.revision
        position = self._playhead_ms

        def show(path):
            if (revision != self.editor.revision or height != self._preview_height()
                    or bypass_effects != self.fast_preview.isChecked() or use_proxies != self.use_proxies.isChecked()):
                self.statusBar().showMessage("The timeline changed during rendering. Prepare the updated preview.")
                return
            self.live_preview.cancel()  # Paused frames requested during prep are superseded.
            self._live_token = None
            self._mode = "timeline"
            self._prepared_window = None
            self._preview_revision = revision
            self.preview.monitor_auto = self.quality_combo.currentIndex() == 0 and self._auto_height > 360
            qualifier = " - effects bypassed" if bypass_effects else ""
            self.preview.load(str(path), f"Timeline Preview - {quality_label}{qualifier}", position_ms=position, autoplay=autoplay)
            self.preview.set_badge(f"Playback prepared · {quality_label}{qualifier}", "ok")
            self.statusBar().showMessage("Timeline preview ready. Export uses the sequence's full resolution.")
            self._trim_cache(keep=Path(path))

        if destination.is_file() and destination.stat().st_size:
            show(destination)
            return
        self.preview.player.pause()
        self._start_job(
            lambda cancel, progress: prepare_range(snapshot,
                FrameRange(0, math.ceil(snapshot.duration_ms*snapshot.frame_rate/1000)), self.cache_dir,
                height=height, cancel_event=cancel, progress=progress, bypass_effects=bypass_effects,
                video_encoder=self._preview_encoder(cancel, snapshot, height)),
            lambda result: show(result.path), "Preparing preview", "preview",
        )

    def apply_timeline_range(self):
        if not self._refreshing:
            self._edit(lambda: self.editor.set_timeline_range(
                round(self.timeline_in_spin.value()*1000), round(self.timeline_out_spin.value()*1000)))

    def create_visual_group(self):
        dialog = GroupDialog(self.editor.project, self.timeline.selected_clip_id, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            result = []
            if self._edit(lambda: result.append(self.editor.create_layer_group(dialog.name.text().strip(), dialog.clip_ids()))):
                self.timeline.set_selected(result[0])
                self.show_inspector()

    def nest_selected_layers(self):
        dialog = GroupDialog(self.editor.project, self.timeline.selected_clip_id, self, include_audio=True)
        dialog.setWindowTitle("Nest Layers in Editable Composition")
        dialog.name.setText("Composition")
        if dialog.exec() == QDialog.DialogCode.Accepted:
            result = []
            if self._edit(lambda: result.append(self.editor.nest_layers(dialog.name.text().strip(), dialog.clip_ids()))):
                self.timeline.set_selected(result[0])

    def configure_motion_blur(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Sequence Motion Blur")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Average actual subframe samples over a trailing shutter. Higher quality increases render time.\n"
                               "Off uses the normal renderer. Effects-bypassed preview also bypasses motion blur."))
        quality = QComboBox()
        for label, samples in (("Off", 1), ("Draft - 2 samples", 2), ("Balanced - 4 samples", 4), ("High - 8 samples", 8)):
            quality.addItem(label, samples)
        quality.setCurrentIndex(quality.findData(self.editor.project.motion_blur_samples))
        shutter = QComboBox()
        for angle in (90, 180, 360):
            shutter.addItem(f"{angle} degrees", angle)
        shutter.setCurrentIndex(shutter.findData(self.editor.project.motion_blur_angle))
        layout.addWidget(QLabel("Quality"))
        layout.addWidget(quality)
        layout.addWidget(QLabel("Shutter angle"))
        layout.addWidget(shutter)
        layout.addWidget(QLabel("Temporal ranges use the direct render path. Prepared results can still be reused."))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._edit(lambda: self.editor.set_motion_blur(quality.currentData(), shutter.currentData()))

    def open_selected_composition(self):
        clip = self._selected_clip()
        if not clip:
            return
        source = self.editor.project.source(clip.source_id)
        if not source.is_composition:
            self.statusBar().showMessage("Select a nested composition to open its editable sequence.")
            return
        if self.job:
            self.statusBar().showMessage("Finish or cancel the current job before opening a composition.")
            return
        self.preview.player.pause()
        self.live_playback.pause()
        self.live_preview.cancel()
        from composition_workspace import CompositionWorkspace
        self._composition_workspace = CompositionWorkspace(self, source.id)
        self._composition_workspace.show()

    def set_visual_parent(self):
        clip_id = self.timeline.selected_clip_id
        if not clip_id:
            self.statusBar().showMessage("Select a visual layer first.")
            return
        dialog = ParentDialog(self.editor.project, self.editor.project.clip(clip_id), self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._edit(lambda: self.editor.set_layer_parent(clip_id, dialog.parent_combo.currentData(),
                                                          keep_world=dialog.mode.currentData()))

    def ungroup_selected(self):
        clip_id = self.timeline.selected_clip_id
        if clip_id:
            self._edit(lambda: self.editor.ungroup_layer(clip_id))

    def _monitor_button_row(self) -> QWidget:
        """The Program monitor's buttons (UI_GAP_LIST row 7; Premiere's layout, owner 1 Dec 2026): icon buttons
        centred in the monitor's one bar around Step Back / Play / Step Forward - the marks before, Lift / Extract
        and saving the frame after. Each is the Sequence or File menu's own action (its tooltip names the key).
        Loop is in the bar's wrench menu. Returns the centre group of the bar."""
        from ui_kit import action_button
        ranges = self._range_actions
        buttons = []
        for action, icon, short, tip in (
                (self.add_marker_now_action, "bookmark", "Marker", "Add a marker at the playhead (M)."),
                (ranges["Mark Timeline In"], "arrow-right-from-line", "Mark In",
                 "Mark In: the timeline range starts at the playhead (I)."),
                (ranges["Mark Timeline Out"], "arrow-left-from-line", "Mark Out",
                 "Mark Out: the timeline range ends at the playhead (O)."),
                (self.go_to_in_action, "skip-back", "Go to In", "Move the playhead to the timeline In (Shift+I)."),
                (self.go_to_out_action, "skip-forward", "Go to Out",
                 "Move the playhead to the timeline Out (Shift+O)."),
                (ranges["Lift Timeline Range (leave gap)"], "upload", "Lift",
                 "Lift: remove the part between In and Out and leave a gap (;)."),
                (ranges["Extract Timeline Range (close gap)"], "minimize-2", "Extract",
                 "Extract: remove the part between In and Out and close the gap (')."),
                (self.export_frame_action, "camera", "Save Frame",
                 "Save the frame at the playhead as a PNG picture (Ctrl+Shift+E).")):
            action.setIconText(short)
            action.setToolTip(tip)
            buttons.append(action_button(action, icon))
        self.loop_action.setIconText("Loop")
        self.loop_action.setToolTip("Play the part between In and Out over and over (choose again to stop "
                                    "looping).")
        self.preview.add_buttons(before=buttons[:4], after=buttons[4:])
        return self.preview.buttons

    def _program_settings_entries(self, menu: QMenu) -> None:
        """The Program monitor's own lines of its wrench menu: the preview's quality and the loop (they were boxes
        and a list above the picture)."""
        def toggle(text: str, box: QCheckBox) -> None:
            action = menu.addAction(text)
            action.setCheckable(True)
            action.setChecked(box.isChecked())
            action.setEnabled(box.isEnabled())
            action.setToolTip(box.toolTip())
            action.toggled.connect(box.setChecked)
        quality = menu.addMenu("Playback Quality")
        quality.setToolTipsVisible(True)
        quality.setEnabled(self.quality_combo.isEnabled())
        group = QActionGroup(quality)
        for index in range(self.quality_combo.count()):
            action = quality.addAction(self.quality_combo.itemText(index))
            action.setCheckable(True)
            action.setChecked(index == self.quality_combo.currentIndex())
            action.setActionGroup(group)
            action.setToolTip(self.quality_combo.toolTip())
            action.triggered.connect(lambda _checked=False, index=index: self.quality_combo.setCurrentIndex(index))
        toggle("Fast Preview (no clip effects)", self.fast_preview)
        toggle("Use Proxies", self.use_proxies)
        menu.addSeparator()
        menu.addAction(self.loop_action)
        render = menu.addAction("Render Preview", lambda: self.prepare_timeline(autoplay=False))
        render.setEnabled(self.prepare_button.isEnabled())
        render.setToolTip(self.render_preview_action.toolTip())

    def _media_context_menu(self, global_pos) -> None:
        """Right-click on Media Bin items (Premiere's Project panel): what the bin's button rows did."""
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        chosen = bool(self.media_table.selected_source_ids() or self._selected_source)
        for entry in (
                ("Open in Source Monitor", self.preview_source, "Play it in the Source monitor (or double-click).",
                 True),
                ("Add to Timeline", self.add_selected_media, self.add_button.toolTip(), True),
                ("Insert at Playhead\t,", lambda: self.three_point_edit("insert", self._bin_source_id()),
                 self.insert_button.toolTip(), True),
                ("Overwrite at Playhead\t.", lambda: self.three_point_edit("overwrite", self._bin_source_id()),
                 self.overwrite_button.toolTip(), True),
                None,
                ("Rename...", self.rename_selected_source, "Rename the item in this project (the file keeps its "
                                                           "name).", True),
                ("Label...", self.label_selected_media, "Give the media a colour label (its clips take it too).",
                 True),
                ("Move to Bin...", self.move_selected_to_bin, "Put the media in a bin (folder), e.g. Interviews/Day "
                                                              "1.", True),
                None,
                ("Relink...", self.relink_selected, self.relink_button.toolTip(), True),
                ("Transcript...", self.transcript_search, "Attach an SRT/VTT transcript to the media, or search "
                                                          "transcripts.", False),
                None,
                ("Import Media...\tCtrl+I", self.choose_media, "Add video, sound and picture files.", False)):
            if entry is None:
                menu.addSeparator()
                continue
            text, callback, tip, needs = entry
            action = menu.addAction(text, callback)
            action.setToolTip(tip)
            action.setEnabled(chosen or not needs)
        self._context_menu = menu  # Kept alive while shown; popup() never blocks the event loop.
        menu.popup(global_pos)

    def type_timeline_range(self) -> None:
        """Sequence > Type Timeline In and Out...: the typed In / Out fields in a small window of their own."""
        dialog = QDialog(self)
        dialog.setWindowTitle("Timeline In and Out")
        layout = QVBoxLayout(dialog)
        row = self.timeline_range_row
        row.setParent(dialog)
        layout.addWidget(row)
        row.show()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        try:
            dialog.exec()
        finally:
            row.setParent(self.timeline_rows)
            dialog.deleteLater()

    def _key_edit(self, operation) -> bool:
        """A one-key edit (Q, W, Ctrl+Shift+K, Delete on a gap, M): applied like any edit, but a refusal shows
        in the status bar - a key pressed in the wrong place needs no dialog."""
        revision = self.editor.revision
        clips_before = len(self.editor.project.clips)
        try:
            with command_layer.source(self.editor, "ui"):
                operation()
        except (ValueError, OSError) as error:
            self.statusBar().showMessage(str(error))
            return False
        self._after_edit(revision, clips_before)
        return True

    def ripple_trim_to_playhead(self, side: str) -> None:
        """Q (side "start") and W (side "end"): the part from the cut before the playhead to it (Q), or from it to
        the next cut (W), goes from every unlocked track and the rest moves left. After Q the playhead moves to the
        new cut, so it stays on the same picture."""
        position = self._playhead_ms
        removed: list[int] = []
        if not self._key_edit(lambda: removed.append(self.editor.ripple_trim_to_playhead(side, at_ms=position))):
            return
        if side == "start":
            self._seek_timeline(max(0, position - removed[0]))
        where = "before" if side == "start" else "after"
        self.statusBar().showMessage(f"Removed {removed[0] / 1000:.2f} s {where} the playhead; the rest moved left.")

    def cut_all_at_playhead(self) -> None:
        """Ctrl+Shift+K: every clip under the playhead on the unlocked, visible tracks is cut there."""
        pieces: list[str] = []
        if self._key_edit(lambda: pieces.extend(self.editor.cut_all(self._playhead_ms))):
            self.statusBar().showMessage(f"Cut {len(pieces)} clip{'s' if len(pieces) != 1 else ''} at the playhead.")

    def close_gap(self) -> None:
        """Close the gap clicked on the timeline (Delete), or - with none clicked - the target track's gap at the
        playhead (Sequence > Close Gap). The clips after it on that track move left."""
        gap = self.timeline.selected_gap
        if gap is not None:
            track_id, start, end = gap
            at_ms = (start + end) // 2
        else:
            track_id, at_ms = self.track_combo.currentData(), self._playhead_ms
        if not track_id:
            self.statusBar().showMessage("Click a gap on the timeline first.")
            return
        removed: list[int] = []
        if self._key_edit(lambda: removed.append(self.editor.remove_gap(at_ms, track_id))):
            self.timeline.selected_gap = None
            self.timeline.viewport().update()
            self.statusBar().showMessage(f"Gap closed: {removed[0] / 1000:.2f} s; the clips after it moved left.")

    def close_all_gaps(self) -> None:
        """Sequence > Close All Gaps: every stretch where all the unlocked tracks are empty goes, in one step."""
        removed: list[int] = []
        if self._key_edit(lambda: removed.append(self.editor.close_gaps())):
            self.statusBar().showMessage(f"Closed gaps: {removed[0] / 1000:.1f} s removed." if removed[0]
                                         else "No gaps to close.")

    def add_marker_at_playhead(self) -> None:
        """M: a marker at the playhead at once, numbered (Editing Tools > Add Marker... asks for a name). With a clip
        selected it is still a sequence marker: clip markers are not built yet (UI_GAP row 25)."""
        name = f"Marker {len(self.editor.project.markers) + 1}"
        if self._key_edit(lambda: self.editor.add_marker(self._playhead_ms, name)):
            self.statusBar().showMessage(f"{name} added at the playhead. Double-click it in the ruler to edit it.")

    def go_to_marker(self, forward: bool) -> None:
        """Shift+M / Ctrl+Shift+M: the playhead to the next / previous marker of the sequence."""
        from project import nearest_marker
        marker = nearest_marker(self.editor.project.markers, self._playhead_ms, forward)
        if marker is None:
            self.statusBar().showMessage(f"No marker {'after' if forward else 'before'} the playhead.")
            return
        self._seek_timeline(marker.position_ms)
        self.statusBar().showMessage(f"Marker: {marker.name}")

    def go_to_timeline_mark(self, is_in: bool) -> None:
        """Shift+I / Shift+O: the playhead to the timeline In or Out (the start or end when none is marked)."""
        project = self.editor.project
        self._seek_timeline(project.timeline_in_ms if is_in else (project.timeline_out_ms or project.duration_ms))

    def set_loop_playback(self, on: bool) -> None:
        """Loop Timeline In to Out: playing repeats the marked range (the whole sequence when none is marked)."""
        self._loop_playback = bool(on)
        self.loop_action.setChecked(self._loop_playback)
        if on:
            self.statusBar().showMessage("Loop on: playing repeats the part between In and Out (mark them with I and "
                                         "O); without marks the whole sequence repeats.")
        else:
            self.statusBar().showMessage("Loop off.")

    def _loop_bounds(self) -> tuple[int, int] | None:
        """The range playing repeats (start, end) while Loop is on; None when it is off or the range is shorter
        than a frame."""
        if not self._loop_playback:
            return None
        project = self.editor.project
        start = project.timeline_in_ms
        end = project.timeline_out_ms or project.duration_ms
        if end - start < 1000 / project.frame_rate:
            return None
        return start, end

    def mark_timeline_range(self, is_in):
        project = self.editor.project
        # An integer label rounded UP must not skip its actual rational sample.
        boundary = math.floor(sequence_frame_stamp(project, self._playhead_ms))
        self._edit(lambda: self.editor.set_timeline_range(
            boundary if is_in else project.timeline_in_ms,
            project.timeline_out_ms if is_in else boundary))

    def prepare_selected_range(self, *, autoplay=False):
        if self.job:
            self.statusBar().showMessage("Wait for the current job or cancel it before rendering a range.")
            return
        if self.live_playback.playing:
            self._playhead_ms = self.live_playback.pause()
        snapshot = self._preview_project(deepcopy(self.editor.project))
        height, bypass = self._preview_height(), self.fast_preview.isChecked()
        try:
            window = FrameRange.from_ms(snapshot, snapshot.timeline_in_ms,
                                        snapshot.timeline_out_ms or snapshot.duration_ms)
            identity = range_identity(snapshot, window, height=height, bypass_effects=bypass, epoch=self._cache_epoch)
        except (OSError, ValueError, MediaError) as error:
            self.range_status.setText(f"Timeline range: {error}")
            return
        self.live_preview.cancel()
        self._live_token = None
        self.preview.player.pause()
        self.range_status.setText("Timeline range: rendering… Cancel Job stops preparation.")
        def show(result):
            try:
                current = range_identity(self._preview_project(self.editor.project), window, height=self._preview_height(),
                    bypass_effects=self.fast_preview.isChecked(), epoch=self._cache_epoch)
            except (OSError, ValueError, MediaError):
                current = None
            if current != identity or (snapshot.timeline_in_ms, snapshot.timeline_out_ms) != (
                    self.editor.project.timeline_in_ms, self.editor.project.timeline_out_ms):
                self.range_status.setText("Timeline range: changed during rendering; prepare again.")
                return
            self.live_preview.cancel()  # Paused frames requested during the render are superseded.
            self._live_token = None
            self._mode, self._preview_revision = "timeline", self.editor.revision
            self._prepared_window = window
            start, end = round(window.start_ms(snapshot)), round(window.end_ms(snapshot))
            self._playhead_ms = start
            self.preview.load(str(result.path), "Timeline Range Preview", timeline=True,
                position_ms=start, autoplay=autoplay, timeline_range=(start, end, snapshot.duration_ms))
            self.preview.set_badge(f"Range prepared · {time_text(start)}–{time_text(end)}"
                                   + (" · reused" if result.cache_hit else ""), "ok")
            self.range_status.setText(f"Timeline range: ready {time_text(start)} – {time_text(end)}"
                                     + (" (reused)" if result.cache_hit else ""))
            self._trim_cache(keep=result.path)
        self._start_job(lambda cancel, progress: prepare_range(snapshot, window, self.cache_dir,
            height=height, bypass_effects=bypass, cancel_event=cancel, progress=progress,
            video_encoder=self._preview_encoder(cancel, snapshot, height)),
            show, "Rendering selected timeline range", "range")

    def _start_job(self, work, succeeded, label: str, kind: str) -> None:
        if self.job:
            return
        self._job_kind = kind
        self.job = Job(work, self)
        self.open_folder_button.hide()
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.cancel_button.show()
        self.job_label.setText(label)
        self.retry_button.hide()
        for control in (self.import_button, self.new_action, self.open_action,
                        self.import_action, self.export_action, self.timeline_button,
                        self.prepare_button, self.relink_button, self.quality_combo, self.fast_preview):
            control.setEnabled(False)
        self.range_button.setEnabled(False)
        self.job.progress.connect(self.progress_bar.setValue)
        self.job.succeeded.connect(succeeded)
        self.job.failed.connect(self._job_failed)
        self.job.cancelled.connect(self._job_cancelled)
        self.job.finished.connect(self._job_finished)
        self.job.start()

    def _job_failed(self, message: str) -> None:
        if self._queue_item is not None and self._job_kind == "export":
            self.job_queue.fail(self._queue_item, message)
            self.statusBar().showMessage("A queued export failed; the queue continues.")
            return  # No modal dialog: the queue keeps going and shows the reason.
        if self._job_kind == "range":
            self.range_status.setText(f"Timeline range: failed — {message}")
        if self._job_kind == "translate":  # translate_captions_job: the engine's own sentence.
            self.statusBar().showMessage("The captions were not translated. Nothing was changed.")
            self._error("Translate Captions", message)
            return
        self.statusBar().showMessage("Media job failed. Correct the problem and retry.")
        if self._job_kind == "export":
            self.retry_button.show()
        self._error("Media job failed", message + "\n\nCheck the source files and output folder, then retry.")

    def _job_cancelled(self) -> None:
        if self._queue_item is not None and self._job_kind == "export":
            self._queue_item_cancelled()
        if self._job_kind == "range":
            self.range_status.setText("Timeline range: cancelled; previous results preserved.")
        self.statusBar().showMessage("Operation cancelled. Existing project and output files were preserved.")
        if self._job_kind == "export":
            self.retry_button.show()

    def _job_finished(self) -> None:
        finished_job = self.job
        self.job = None
        self._update_gpu_label()
        self.progress_bar.hide()
        self.cancel_button.hide()
        self.job_label.setText("")
        for control in (self.import_button, self.new_action, self.open_action,
                        self.import_action, self.export_action, self.timeline_button,
                        self.prepare_button, self.relink_button, self.quality_combo, self.fast_preview):
            control.setEnabled(True)
        self.range_button.setEnabled(True)
        range_message = self.range_status.text() if self._job_kind == "range" else None
        outcome = self.statusBar().currentMessage()  # "cancelled" / "failed": keep it over the refresh notice.
        self._refresh()
        if range_message is not None:
            self.range_status.setText(range_message)
        if outcome:
            self.statusBar().showMessage(outcome)
        if finished_job:
            finished_job.deleteLater()
        if self._queue_item is not None:
            self._queue_item = None
            if self._queue_running:
                QTimer.singleShot(0, self._run_next_in_queue)
            else:
                self._queue_stopped()
        if self._close_when_idle:
            self._close_when_idle = False
            QTimer.singleShot(0, self.close)

    # ----- Preferences / hardware acceleration (owner request 2026-11-04) -----
    def _preview_encoder(self, cancel, snapshot=None, height=None):
        """Worker thread only: verified hardware encoder for preview MP4s, or None. The first one also tests H.265 (in
        the background) and saves this PC's record for Export Media (hardware.preview_encoder's record_path). With
        ``snapshot`` (and the preview ``height``): None when the preview picture is smaller than the encoder takes
        (hardware.fits: NVENC needs at least 145 x 49)."""
        from hardware import RECORD_NAME, fits, preview_encoder
        try:
            encoder = preview_encoder(self.preferences.gpu_mode, cancel, record_path=self.data_dir / RECORD_NAME)
            if encoder and snapshot is not None:
                import media_engine
                if not fits(encoder, *media_engine._dimensions(snapshot, height)):
                    return None
            return encoder
        except MediaError:
            raise
        except Exception:  # A broken driver probe must never block previews.
            logging.getLogger("cutroom").exception("Hardware encoder probe failed; using software")
            return None

    def _export_encoder(self, cancel):
        """Worker thread only: hardware export only when explicitly enabled."""
        if not self.preferences.use_gpu_for_export or self.preferences.gpu_mode == "off":
            return None
        return self._preview_encoder(cancel)

    def _hardware_record(self) -> dict | None:
        """The per-PC encoder test for Export Media's Fast export: the record saved by an earlier session's test
        (<data>/hardware-encoders.json, hardware.load_record: same PC, same FFmpeg, at most 30 days old) with this
        session's own test rows on top. None when nothing was tested (the export then uses software)."""
        import hardware
        saved = hardware.load_record(self.data_dir / hardware.RECORD_NAME)
        current = hardware.cached_probe()
        if not saved:
            return current
        if not current:
            return saved
        rows = {row.get("encoder"): row for row in saved.get("tested") or () if isinstance(row, dict)}
        rows.update({row.get("encoder"): row for row in current.get("tested") or () if isinstance(row, dict)})
        return dict(saved, tested=list(rows.values()))

    def _starting_record(self, record):
        """``record`` (this PC's encoder test) for the starting encoder of Export Media and Direct Final Export, or
        None when Preferences > GPU video encoding is Off (then exports start with the software encoder)."""
        return None if self.preferences.gpu_mode == "off" else record

    def _playback_cache_limit(self) -> int:
        return self.preferences.playback_cache_mb * 1024 * 1024

    def _update_gpu_label(self) -> None:
        from hardware import cached_probe
        probe = cached_probe()
        if self.preferences.gpu_mode == "off":
            text = "GPU: off (CPU encoding)"
        elif probe is None:
            text = "GPU: auto (tested at first preview)" if self.preferences.gpu_mode == "auto" else "GPU: on (tested at first preview)"
        else:
            text = f"GPU: {probe['label']}" if probe["encoder"] else "GPU: none verified (CPU encoding)"
        self.gpu_label.setText(text)
        if probe:
            import export_defaults
            exports = (self.preferences.use_gpu_for_export
                       or export_defaults.default_fast_export(self._starting_record(probe), "h264"))
            self.gpu_label.setToolTip(probe["detail"] + ". Effects always render on the CPU graph; the GPU encodes "
                                      "preview playback" + (" and export." if exports else "."))

    def _apply_preferences(self, *, startup=False) -> None:
        import media_engine
        p = self.preferences
        cpus = os.cpu_count() or 1
        media_engine.BACKGROUND_FILTER_THREADS = max(1, min(16, p.background_workers or min(8, cpus)))
        media_engine.RENDER_FILTER_THREADS = max(1, min(16, p.interactive_workers or min(4, cpus)))
        media_engine.BACKGROUND_LOW_PRIORITY = p.low_priority_background
        self.live_preview.MAX_BYTES = p.paused_cache_mb * 1024 * 1024
        import frame_graph
        import frame_server
        frame_server.ENABLED = frame_graph.ENABLED = p.instant_paused_frames
        if not p.instant_paused_frames:
            frame_server.POOL.close_all()
        if startup and p.default_preview_quality in PREVIEW_QUALITIES:
            self.quality_combo.blockSignals(True)
            self.quality_combo.setCurrentIndex(PREVIEW_QUALITIES.index(p.default_preview_quality))
            self.quality_combo.blockSignals(False)
        if startup:
            self.set_workspace_layout(p.workspace_layout, remember=False)
        import timecode
        timecode.set_time_display(p.time_display)  # Every time field and the monitor follow it.
        import onnx_runtime
        onnx_runtime.set_device("cpu" if p.ai_cpu_only else "auto")  # R42: AI models and whisper on the card.
        self.preview.refresh_time()
        self._update_gpu_label()

    def show_preferences(self) -> None:
        from hardware import RECORD_NAME, cached_probe, probe
        dialog = QDialog(self)
        dialog.setWindowTitle("Preferences")
        dialog.setMinimumWidth(540)
        outer = QVBoxLayout(dialog)
        p = self.preferences

        gpu_title = QLabel("Hardware acceleration")
        gpu_title.setProperty("role", "section")
        outer.addWidget(gpu_title)
        gpu_form = QFormLayout()
        gpu_mode = QComboBox()
        gpu_mode.setObjectName("gpu_mode")
        for label, value in (("Automatic - use a verified GPU encoder when present (recommended)", "auto"),
                             ("On - prefer the GPU encoder; tell me if none works", "on"),
                             ("Off - CPU only", "off")):
            gpu_mode.addItem(label, value)
        gpu_mode.setCurrentIndex(GPU_MODES.index(p.gpu_mode))
        gpu_form.addRow("GPU video encoding", gpu_mode)
        gpu_export = QCheckBox("Also use the GPU encoder for Export (faster; software x264 gives the best quality per size)")
        gpu_export.setObjectName("gpu_export")
        gpu_export.setChecked(p.use_gpu_for_export)
        gpu_form.addRow("", gpu_export)
        ai_cpu_only = QCheckBox("Run AI models on the processor only "
                                "(slower; use it if the graphics card gives errors)")
        ai_cpu_only.setObjectName("ai_cpu_only")
        ai_cpu_only.setChecked(p.ai_cpu_only)
        gpu_form.addRow("", ai_cpu_only)
        status = QLabel()
        status.setWordWrap(True)
        status.setProperty("role", "hint")
        current = cached_probe()
        status.setText(current["detail"] if current else "Not tested yet in this session.")
        test_button = QPushButton("Test hardware now")
        test_button.setToolTip("Encodes six synthetic frames with each GPU encoder FFmpeg lists. No media is touched.")
        gpu_form.addRow(test_button, status)
        outer.addLayout(gpu_form)
        note = QLabel("Effects always render on the shared CPU graph, so preview and export pictures stay identical "
                      "before encoding. The GPU speeds up video encoding (and so preparation of long timelines); "
                      "it cannot accelerate the expression-based effects.")
        note.setWordWrap(True)
        note.setProperty("role", "caption")
        outer.addWidget(note)

        def run_test():
            test_button.setEnabled(False)
            status.setText("Testing...")
            # Saved as this PC's record: Export Media's Fast export trusts it in later sessions (hardware.load_record).
            record_path = self.data_dir / RECORD_NAME
            job = Job(lambda cancel, _progress: probe(cancel, refresh=True, record_path=record_path), dialog)
            job.succeeded.connect(lambda result: status.setText(
                result["detail"] + "".join(f"\n- {row['encoder']}: {'OK' if row['ok'] else 'failed'} ({row['elapsed_ms']} ms)"
                                           for row in result["tested"])))
            job.failed.connect(lambda message: status.setText(f"Test failed: {message}"))
            job.finished.connect(lambda: (test_button.setEnabled(True), self._update_gpu_label()))
            dialog._probe_job = job
            job.start()
        test_button.clicked.connect(run_test)

        render_title = QLabel("Rendering and preview")
        render_title.setProperty("role", "section")
        outer.addWidget(render_title)
        form = QFormLayout()
        background = QSpinBox()
        background.setRange(0, 16)
        background.setSpecialValueText("Automatic (up to 8)")
        background.setValue(p.background_workers)
        background.setToolTip("FFmpeg filter workers for playback preparation and export. Output is identical for any value.")
        form.addRow("Background render workers", background)
        interactive = QSpinBox()
        interactive.setRange(0, 16)
        interactive.setSpecialValueText("Automatic (up to 4)")
        interactive.setValue(p.interactive_workers)
        interactive.setToolTip("Workers for paused frames while editing. Output is identical for any value.")
        form.addRow("Paused-frame workers", interactive)
        low_priority = QCheckBox("Run background renders at lower priority (keeps editing responsive)")
        low_priority.setChecked(p.low_priority_background)
        form.addRow("", low_priority)
        quality = QComboBox()
        quality.addItems(list(PREVIEW_QUALITIES))
        quality.setCurrentIndex(PREVIEW_QUALITIES.index(p.default_preview_quality))
        quality.setToolTip("Preview quality selected when the app starts. Export always uses the sequence resolution.")
        form.addRow("Default preview quality", quality)
        paused_cache = QSpinBox()
        paused_cache.setRange(32, 8192)
        paused_cache.setSuffix(" MB")
        paused_cache.setValue(p.paused_cache_mb)
        form.addRow("Paused-frame cache", paused_cache)
        instant = QCheckBox("Decode and draw paused frames inside Cutroom (faster scrubbing, identical pictures; "
                            "FFmpeg takes over by itself when needed)")
        instant.setChecked(p.instant_paused_frames)
        form.addRow("", instant)
        playback_cache = QSpinBox()
        playback_cache.setRange(128, 65536)
        playback_cache.setSuffix(" MB")
        playback_cache.setValue(p.playback_cache_mb)
        form.addRow("Playback preview cache", playback_cache)
        auto_proxies = QCheckBox("Make preview proxies automatically for heavy video in the background "
                                 "(playback reads them; export always reads the originals)")
        auto_proxies.setChecked(p.auto_proxies)
        form.addRow("", auto_proxies)
        proxy_height = QSpinBox()
        proxy_height.setRange(600, 8640)
        proxy_height.setSuffix(" px tall or more")
        proxy_height.setValue(p.auto_proxy_min_height)
        proxy_height.setToolTip("1440 = 4K and 2.7K phone footage only; 1080 also proxies Full HD.")
        form.addRow("Proxy videos", proxy_height)
        outer.addLayout(form)
        editing_title = QLabel("Editing")
        editing_title.setProperty("role", "section")
        outer.addWidget(editing_title)
        editing_form = QFormLayout()
        time_choice = QComboBox()
        time_choice.setObjectName("time_display")
        for label, value in (("Timecode - hours:minutes:seconds:frames (01:02:03:04)", "timecode"),
                             ("Seconds (12.345 s)", "seconds")):
            time_choice.addItem(label, value)
        time_choice.setCurrentIndex(max(0, time_choice.findData(p.time_display)))
        time_choice.setToolTip("How the playhead, the monitor and the Properties panel show times. You can type a "
                               "time in either form.")
        editing_form.addRow("Time display", time_choice)
        auto_open = QCheckBox("Open panels automatically: selecting a clip brings the Properties panel to the front "
                              "(its Text part for a title) when it is behind another tab")
        auto_open.setObjectName("auto_open_panels")
        auto_open.setChecked(p.auto_open_panels)
        editing_form.addRow("", auto_open)
        title_length = QDoubleSpinBox()
        title_length.setObjectName("default_title_length")
        title_length.setRange(0.5, 600.0)
        title_length.setDecimals(1)
        title_length.setSuffix(" s")
        title_length.setValue(p.default_title_ms / 1000)
        title_length.setToolTip("How long a title typed with the Type tool (T) lasts on the timeline.")
        editing_form.addRow("Default title length", title_length)
        outer.addLayout(editing_form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
                                   | QDialogButtonBox.StandardButton.RestoreDefaults)

        def restore():
            d = Preferences()
            gpu_mode.setCurrentIndex(GPU_MODES.index(d.gpu_mode))
            gpu_export.setChecked(d.use_gpu_for_export)
            ai_cpu_only.setChecked(d.ai_cpu_only)
            background.setValue(d.background_workers)
            interactive.setValue(d.interactive_workers)
            low_priority.setChecked(d.low_priority_background)
            quality.setCurrentIndex(PREVIEW_QUALITIES.index(d.default_preview_quality))
            paused_cache.setValue(d.paused_cache_mb)
            instant.setChecked(d.instant_paused_frames)
            playback_cache.setValue(d.playback_cache_mb)
            auto_proxies.setChecked(d.auto_proxies)
            proxy_height.setValue(d.auto_proxy_min_height)
            time_choice.setCurrentIndex(max(0, time_choice.findData(d.time_display)))
            auto_open.setChecked(d.auto_open_panels)
            title_length.setValue(d.default_title_ms / 1000)
        buttons.button(QDialogButtonBox.StandardButton.RestoreDefaults).clicked.connect(restore)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        outer.addWidget(buttons)
        self._preferences_dialog = dialog
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.preferences = Preferences(
            gpu_mode=gpu_mode.currentData(), use_gpu_for_export=gpu_export.isChecked(),
            background_workers=background.value(), interactive_workers=interactive.value(),
            low_priority_background=low_priority.isChecked(), default_preview_quality=quality.currentText(),
            paused_cache_mb=paused_cache.value(), playback_cache_mb=playback_cache.value(),
            auto_proxies=auto_proxies.isChecked(), auto_proxy_min_height=proxy_height.value(),
            # Kept as chosen in Settings > Workspace (saving Preferences used to reset it to "tabs").
            workspace_layout=self.preferences.workspace_layout,
            instant_paused_frames=instant.isChecked(),
            time_display=time_choice.currentData(), auto_open_panels=auto_open.isChecked(),
            default_title_ms=round(title_length.value() * 1000),
            show_home_at_start=self.preferences.show_home_at_start,  # Set on the Home page.
            ai_cpu_only=ai_cpu_only.isChecked(),
            rnnoise_model=self.preferences.rnnoise_model).validated()  # Set in the Sound panel (Model File...).
        try:
            save_preferences(self.preferences_path, self.preferences)
        except OSError as error:
            self._error("Preferences", f"Preferences could not be saved: {error}")
        self._apply_preferences()
        self.statusBar().showMessage("Preferences saved. Changes apply to the next preview, render or export.")

    # ----- Extensions (owner request 2026-11-04) -----
    def project_copy(self):
        """Extension host: a private copy of the open project."""
        return clone_data(self.editor.project)

    def apply_edit(self, operation) -> bool:
        """Extension host: run operation(editor) and commit it as ONE undo step."""
        ran: list[str] = []

        def change():
            def transform(project):
                scratch = self._scratch_editor(project)
                with command_layer.source(scratch, "extension"):  # The log shows which commands it ran.
                    operation(scratch)
                ran[:] = [record.id for record in scratch.command_history if record.changed]
                project.__dict__.update(clone_data(scratch.project).__dict__)
            revision = self.editor.revision
            self.editor._change(transform)
            if self.editor.revision != revision:
                self.editor.note_commands(ran)  # The History entry lists the commands the extension ran.
        return self._edit(change)

    def show_status(self, text: str) -> None:
        self.statusBar().showMessage(text)

    # Extension host, API v2 (order of work step 11, docs/EXTENSION_API_V2.md section 3). The manager checks each
    # call's permission before it reaches these; they do the app's part and raise ValueError for a refusal.
    def run_command(self, ident: str, command_id: str, args: dict):
        """One registered command through the command layer with source extension:<id>: validated, logged, one
        undo step. A refusal is the command's own ValueError (shown by the extension, not here)."""
        revision = self.editor.revision
        clips_before = len(self.editor.project.clips)
        result = command_layer.run(self.editor, command_id, args, source_name=f"extension:{ident}")
        self._after_edit(revision, clips_before)
        return result

    def provider_consent(self, provider_id: str, what: str = "text") -> bool:
        """Consent for a paid provider, asked once per kind ("text" or "frames") through Auto Edit's own question
        and remembered by it."""
        return self.auto_edit._consent(provider_id, what)

    def budget_guard(self, provider, provider_id: str, model: str, task: str):
        """Host service for api.providers.make: a paid ``provider`` held to the open video's budget (each request
        estimated and checked first, counted after; past the budget it asks, as Auto Edit does). A refusal is a
        ValueError."""
        from ai_budget import GuardedProvider
        return GuardedProvider(provider, self._video_guard(), provider_id, model, task)

    def _video_guard(self):
        """The open video's budget Guard for an extension's paid work; a video set to Local AI refuses (ValueError):
        nothing leaves the PC for it."""
        from ai_budget import Guard
        controller = self.auto_edit
        project = self.editor.project
        if controller.ledger.read(project.id).get("mode") == "local":
            raise ValueError("This video uses Local AI only; nothing was sent to a paid service.")
        return Guard(controller.ledger, project.id, ask=controller._ask_budget, name=project.name)

    def budget_units(self, provider_id: str, model: str, unit: str, amount: float, task: str):
        """Host service for api.providers.spend: unit-priced paid work (a picture...) checked against the open
        video's budget BEFORE it is sent (over it: asks, as Auto Edit does; a stop is a ValueError). Returns done():
        call it after the work succeeded to count its cost."""
        from ai_budget import BudgetStop, estimate_units
        guard = self._video_guard()
        guess = estimate_units(provider_id, model, unit, amount, task=task)
        try:
            guard.before(guess)
        except BudgetStop as stop:
            raise ValueError(str(stop)) from None
        return lambda: guard.after(guess, None)

    def video_provider(self, task: str) -> dict:
        """Host service for extensions (api.providers.for_video, API v2.5): ``task``'s provider for the open video's
        Local / Paid / Mixed mode (asked once per video, as Auto Edit asks it), a paid one asked for consent and held
        to the video's budget. On the window's thread. {"provider", "choice", "mode"}; a refusal is a ValueError."""
        from ai_budget import Guard, GuardedProvider
        from ai_providers import PROVIDERS
        controller = self.auto_edit
        chosen = controller.video_mode()
        if chosen is None:
            raise ValueError("Choose Local, Paid or Mixed for this video first; nothing was sent.")
        choice = controller.settings.routed_choice(task, chosen[0])
        if choice is None:
            raise ValueError("This video uses paid AI, but no paid AI is connected; nothing was sent.")
        info = PROVIDERS[choice["provider"]]
        if info.leaves_pc and not controller._consent(info.id):
            raise ValueError(f"You did not allow sending text to {info.title}; nothing was sent.")
        provider = controller._raw(task, choice)
        if info.leaves_pc:
            project = self.editor.project
            guard = Guard(controller.ledger, project.id, ask=controller._ask_budget, name=project.name)
            provider = GuardedProvider(provider, guard, info.id, choice["model"], task)
        return {"provider": provider, "choice": dict(choice), "mode": chosen[0]}

    def brand_kit_payload(self) -> dict | None:
        return self.brand_kit.project_kit()

    def selected_clip_ids(self) -> list[str]:
        """Host service for extensions (api.selected_clip_ids): the timeline selection."""
        return self._selected_clip_ids()

    def playhead_ms(self) -> int:
        """Host service for extensions (api.playhead_ms): where the owner is on the timeline."""
        return int(self._playhead_ms)

    def check_media(self, path):
        """Host service for extensions (api.check_media): the content policy's verdict on one file, cached per
        file like every check of the app's; a sound file needs no pictures sampled."""
        audio = Path(path).suffix.lower() in (".mp3", ".wav", ".ogg", ".oga", ".flac", ".m4a", ".aac", ".wma")
        return self.content_policy.check_file(path, media_type="Audio" if audio else None)

    # Extension host, API v2.2 (step 13, docs/PUBLISHING.md section 1). An extension may call these from its
    # background job: what reads the open project runs on the window's thread, the rendering on the caller's.
    def _on_ui_thread(self, function, cancel=None):
        """``function()`` on the window's thread: at once when called there, else queued to it while the calling
        thread waits for the answer (or the exception). A cancel - the event given or the calling job's own - stops
        the wait, so a closing window never hangs on it."""
        if threading.current_thread() is threading.main_thread():
            return function()
        from PySide6.QtCore import QThread
        job_cancel = getattr(QThread.currentThread(), "cancel_event", None)
        box, ready = {}, threading.Event()

        def run():
            try:
                box["value"] = function()
            except BaseException as error:  # noqa: BLE001 - handed to the waiting thread, raised there
                box["error"] = error
            finally:
                ready.set()
        self._ui_calls.call.emit(run)
        while not ready.wait(0.05):
            if any(event is not None and event.is_set() for event in (cancel, job_cancel)):
                raise RenderCancelled("Operation cancelled.")
        if "error" in box:
            raise box["error"]
        return box["value"]

    def _run_ui_call(self, function) -> None:
        function()

    def export_project(self, settings: dict, out_path, progress=None, cancel=None) -> Path:
        """Host service for extensions (api.export): the open project exported through Export Media's own work
        (export_work: the same options, the In / Out window, the content policy's final check) on the calling
        thread; the snapshot and the checks before rendering are made on the window's thread. ``settings`` are
        Export Media's values (quality, width, height, fps, codec, range, reference, watermark, overwrite). A
        refusal is a ValueError, the final check's a MediaError, each with the sentence to show."""
        destination = Path(out_path)

        def prepare():
            if not self.editor.project.clips:
                raise ValueError("Add timeline clips before exporting.")
            if normalized_path(destination) in self._protected_outputs():
                raise ValueError("The output would replace a source or the project file. Choose another export "
                                 "filename.")
            return export_work(self._export_snapshot(settings), destination, settings,
                               overwrite=bool(settings.get("overwrite")), content_policy=self.content_policy,
                               encoder=self._export_encoder)
        work, _sound_only = self._on_ui_thread(prepare, cancel)
        return work(cancel, progress)

    def markers(self) -> list[dict]:
        """Host service for extensions (api.markers): the open sequence's markers."""
        from extensions import project_markers
        return self._on_ui_thread(lambda: project_markers(self.editor.project))

    def sequence_shape(self) -> dict:
        """Host service for extensions (api.sequence): the open sequence's name, size, rate, length, In / Out."""
        from extensions import sequence_shape
        return self._on_ui_thread(lambda: sequence_shape(self.editor.project))

    def transcript_text(self, max_chars: int = 6000) -> str:
        """Host service for extensions (api.transcript): the timeline's transcript, as Auto Edit reads it."""
        from extensions import transcript_text
        return self._on_ui_thread(lambda: transcript_text(self.editor.project, max_chars))

    def caption_texts(self) -> list[dict]:
        """Host service for extensions (api.caption_texts): the caption tracks' texts."""
        from extensions import caption_texts
        return self._on_ui_thread(lambda: caption_texts(self.editor.project))

    def spelling_flags(self, texts) -> list[dict]:
        """Host service for extensions (api.spelling_flags): the misspellings Vidu's memory knows for this project
        (the owner's own and the project's) in ``texts``; [] when the memory cannot be read."""
        from extensions import spelling_flags

        def memories():
            try:
                return self.vidu.data.memory.spellings(self.editor.project.id)
            except (OSError, ValueError, AttributeError):
                return []
        return spelling_flags(texts, self._on_ui_thread(memories))

    def frame_at(self, at_ms: int, out_png, height: int | None = 720) -> Path:
        """Host service for extensions (api.frame): one paused frame of the open project as a PNG (the snapshot made
        on the window's thread, the frame rendered on the caller's); a time past the end gives the last frame."""
        from media_engine import render_frame

        def snapshot():
            if not self.editor.project.clips:
                raise ValueError("Add timeline clips before taking a frame.")
            return Project.from_dict(self.editor.project.to_dict())
        project = self._on_ui_thread(snapshot)
        position = min(max(0, int(at_ms)), max(0, project.duration_ms - 1))
        return render_frame(project, position, Path(out_png), height=height, overwrite=True)

    def thumbnail_scores(self, count: int = 6) -> list[dict]:
        """Host service for extensions (api.thumbnail_scores, API v2.3): the open project's best thumbnail frames,
        best first (vision.thumbnail_scores with the window's vision caches); the snapshot is made on the window's
        thread, the frames are read and scored on the caller's (a cancel of the calling job stops it)."""
        from PySide6.QtCore import QThread
        from extensions import thumbnail_scores
        project = self._on_ui_thread(lambda: Project.from_dict(self.editor.project.to_dict()))
        cancel = getattr(QThread.currentThread(), "cancel_event", None)
        return thumbnail_scores(project, self.vision, count, cancel=cancel)

    def open_url(self, url: str) -> None:
        """Host service for extensions (api.open_url, which allows http(s) pages only): the page in the owner's
        browser."""
        if not self._on_ui_thread(lambda: QDesktopServices.openUrl(QUrl(url))):
            raise ValueError("Windows could not open that page in a browser.")

    def _extension_panel_keys(self) -> list[str]:
        """The extensions' panel keys that exist now (the Graphics workspace tabs them beside the inspector)."""
        return [key for entries in self._extension_panels.values() for key, _dock, _toggle in entries
                if key in self.workspaces.docks]

    def add_extension_panel(self, ident: str, key: str, title: str, factory) -> None:
        """A lazy docked panel ext_<id>_<key> (the factory builds its widget the first time it shows) with a Window
        menu toggle. A saved arrangement that knows the panel wins; otherwise it joins the Graphics workspace's tabs
        and stays hidden in the others. A factory that fails shows its reason in the panel instead of crashing."""
        panel_key = f"ext_{ident}_{key}"
        if panel_key in self.workspaces.docks:
            raise ValueError(f"The panel '{key}' exists already.")

        def build():
            try:
                widget = factory()
                if not isinstance(widget, QWidget):
                    raise TypeError("the panel factory must return a QWidget")
                return widget
            except Exception as error:  # Extension code: its failure stays inside its panel.
                logging.getLogger("cutroom").exception("Extension %s panel %s could not be built", ident, key)
                label = QLabel(f"This panel could not be built: {type(error).__name__}: {error}")
                label.setWordWrap(True)
                return label
        from workspaces import RIGHT
        dock = self.workspaces.add_lazy_panel(panel_key, title, build, area=RIGHT)
        toggle = dock.toggleViewAction()
        toggle.setProperty("cutroom_command", f"extension:{ident}:panel:{key}")  # Documented by its manifest.
        self.window_menu.addAction(toggle)
        self._extension_panels.setdefault(ident, []).append((panel_key, dock, toggle))
        if not self.restoreDockWidget(dock):
            inspector = self.workspaces.dock("inspector")
            if self.workspaces.current == "Graphics" and not inspector.isHidden() and not inspector.isFloating():
                self.tabifyDockWidget(inspector, dock)
                dock.show()
            else:
                dock.hide()

    def remove_extension_panels(self, ident: str) -> None:
        """The extension's panels and their Window menu toggles go (deactivation, disabling, removal)."""
        for panel_key, dock, toggle in self._extension_panels.pop(ident, []):
            self.window_menu.removeAction(toggle)
            self.workspaces.docks.pop(panel_key, None)
            self.removeDockWidget(dock)
            dock.setParent(None)
            dock.deleteLater()

    def show_extension_panel(self, ident: str, key: str) -> None:
        self.workspaces.show_panel(f"ext_{ident}_{key}")

    def import_paths(self, paths) -> list[str]:
        """Extension host: import files now through the same steps as File > Import (the bin's checks, a probe,
        the content policy) and return their source ids (a file already in the project gives its existing id). It
        runs on the UI thread, as an extension's command does. A file that cannot be read or that the content
        policy blocks refuses the whole call, so an extension never gets a part of its files in by halves; a held
        file is imported and waits for File > Confirm Held Media Content, as always."""
        if self.job:
            raise ValueError("Wait for the current media job or cancel it before importing.")
        from content_policy import PolicyError
        existing = {normalized_path(source.path): source.id for source in self.editor.project.sources}
        result = self.media_bin.import_files(paths)
        problems = [f"{issue.path}: {issue.reason}" for issue in result.issues]
        sources, held = [], []
        canvas = (self.editor.project.width, self.editor.project.height)
        with self.content_policy.batch():  # One loaded model for all the files; released afterwards.
            for entry in result.added:
                try:
                    source, status = self._probe_entry(entry, None, canvas)
                except (MediaError, PolicyError, ValueError) as error:
                    problems.append(f"{entry.path}: {error}")
                    continue
                if status == "blocked":
                    problems.append(f"{entry.path}: not imported, Cutroom does not edit nude or sexually explicit "
                                    "content (content policy).")
                    continue
                sources.append(source)
                if status == "held":
                    held.append(source.name)
        if problems:
            self._refresh()  # Rolls back the bin's unprobed reservations.
            raise ValueError("Not imported:\n" + "\n".join(problems))
        ids = []
        for source in sources:
            self.editor.add_source(source)
            ids.append(source.id)
        self._vision_armed = self._vision_armed or bool(sources)  # Step 14: the vision caches fill after it.
        for path in result.duplicates:
            try:
                ids.append(existing[normalized_path(path)])
            except (KeyError, ValueError):
                pass
        try:
            imported = [source.path for source in sources]
            protect_paths(self.cache_dir, imported)
            self.live_preview.protect_paths(imported)
        except OSError as error:
            self._cache_pin_error = True
            logging.getLogger("cutroom").warning("Could not protect cache media as a source: %s", error)
        self._refresh()
        self._import_feedback(len(sources), len(result.duplicates), ())
        if held:
            self.statusBar().showMessage(f"Held until you confirm: {', '.join(held)} (File > Confirm Held Media "
                                         "Content).")
        return ids

    def start_background(self, work, done, failed, label: str) -> None:
        """Extension host: ``work(cancel_event, progress)`` on its own worker (not the app's one media job, which
        the Import and Export buttons wait for); done / failed run on the UI thread through the job's signals."""
        job = Job(work, self)
        self._extension_jobs.append(job)
        job.succeeded.connect(done)
        job.failed.connect(failed)
        job.cancelled.connect(lambda: failed("Cancelled."))
        job.finished.connect(lambda: self._extension_job_finished(job))
        job.note.connect(lambda words: self.statusBar().showMessage(f"{label}: {words}"))  # Words the work reports.
        self.statusBar().showMessage(f"{label}...")
        job.start()

    def _extension_job_finished(self, job) -> None:
        if job in self._extension_jobs:
            self._extension_jobs.remove(job)
        job.deleteLater()

    def _offer_new_extensions(self) -> None:
        """An extension copied into the extensions folder by its own installer (Template Studio's) has not been
        trusted yet: ask once, showing its permissions as Install from Folder does, and keep the answer either way."""
        import shiboken6
        from extensions import permission_lines
        if not shiboken6.isValid(self):
            return  # The window was closed before its first event (a short-lived test window).
        undecided = list(getattr(self.extensions, "undecided", []))
        if not undecided:
            return  # Nothing to ask: the menu stays as it is (a rebuild here would delete actions in use).
        for ident in undecided:
            record = self.extensions.records.get(ident)
            if record is None:
                continue
            manifest = record.manifest
            lines = permission_lines(manifest.permissions) or ["no permissions"]
            answer = QMessageBox.question(
                self, "New extension found",
                f"The extension '{manifest.name}' {manifest.version} was installed beside Cutroom by its own "
                "installer. Switch it on?\n\nIt asks for:\n- " + "\n- ".join(lines)
                + "\n\nYou can change this later in Extensions > Manage Extensions.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            try:
                self.extensions.set_enabled(ident, answer == QMessageBox.StandardButton.Yes)
            except (OSError, ValueError) as error:
                self.statusBar().showMessage(f"Extension {manifest.name}: {error}")
        self._rebuild_extensions_menu()

    def _rebuild_extensions_menu(self) -> None:
        menu = self.extensions_menu
        menu.clear()
        manage = QAction("Manage Extensions...", self)
        manage.setToolTip("Install, enable, disable or remove extensions")
        manage.setProperty("cutroom_command", "manage_extensions")  # Documented in ui_command_catalog.
        manage.triggered.connect(lambda _checked=False: self.manage_extensions())
        menu.addAction(manage)
        active = [(ident, record) for ident, record in self.extensions.records.items()
                  if record.enabled and record.commands]
        if active:
            menu.addSeparator()
        for ident, record in active:
            for title, callback, shortcut in record.commands:
                action = QAction(f"{record.manifest.name}: {title}", self)
                action.setProperty("cutroom_command", f"extension:{ident}:{title}")  # Documented by its manifest.
                if shortcut:
                    action.setShortcut(shortcut)
                action.triggered.connect(lambda _checked=False, ident=ident, callback=callback: self._run_extension(ident, callback))
                menu.addAction(action)

    def _run_extension(self, ident, callback) -> None:
        if not self.extensions.run_command(ident, callback):
            self._rebuild_extensions_menu()

    def manage_extensions(self) -> None:
        from extensions import ExtensionError, permission_lines, version_words
        from version import APP_VERSION
        dialog = QDialog(self)
        dialog.setWindowTitle("Extensions")
        dialog.resize(640, 420)
        layout = QVBoxLayout(dialog)
        intro = QLabel("Extensions add commands and tools. They are Python code that runs with your user "
                       "permissions, so install only extensions you trust.")
        intro.setWordWrap(True)
        intro.setProperty("role", "hint")
        layout.addWidget(intro)
        listing = QListWidget()
        listing.setAccessibleName("Installed extensions")
        layout.addWidget(listing, 1)
        details = QLabel()
        details.setWordWrap(True)
        layout.addWidget(details)
        row = QHBoxLayout()
        install_folder = QPushButton("Install from Folder...")
        install_zip = QPushButton("Install from .zip...")
        toggle = QPushButton("Disable")
        remove = QPushButton("Remove")
        close = QPushButton("Close")
        for button in (install_folder, install_zip, toggle, remove):
            row.addWidget(button)
        row.addStretch()
        row.addWidget(close)
        layout.addLayout(row)

        def selected():
            item = listing.currentItem()
            return self.extensions.records.get(item.data(Qt.ItemDataRole.UserRole)) if item else None

        def refill(select=None):
            listing.clear()
            for ident, record in self.extensions.records.items():
                state = "enabled" if record.enabled else "disabled"
                if record.error:
                    state += " - error"
                listing.addItem(f"{record.manifest.name} {record.manifest.version}  ({state})")
                listing.item(listing.count() - 1).setData(Qt.ItemDataRole.UserRole, ident)
                if ident == select:
                    listing.setCurrentRow(listing.count() - 1)
            if listing.count() and listing.currentRow() < 0:
                listing.setCurrentRow(0)
            describe()
            self._rebuild_extensions_menu()

        def describe():
            record = selected()
            toggle.setEnabled(record is not None)
            remove.setEnabled(record is not None)
            if record is None:
                details.setText("No extensions installed. Use Install from Folder or .zip.")
                return
            toggle.setText("Disable" if record.enabled else "Enable")
            m = record.manifest
            # The permissions screen (API v2): every declared permission with what it allows, per extension.
            text = (f"{m.name} {m.version}" + (f" by {m.author}" if m.author else "") + f"\n{m.description}\n"
                    + "Permissions:\n" + ("\n".join(f"- {line}" for line in permission_lines(m.permissions)) or "- none"))
            if m.cutroom_versions:
                text += f"\nNeeds Cutroom {version_words(m.cutroom_versions)} (this is {APP_VERSION})."
            if record.error:
                text += f"\nLast error: {record.error}"
            elif record.version_error:
                text += f"\nNot started: {record.version_error}"
            details.setText(text)

        def install(path):
            if not path:
                return
            try:
                manifest, _folder, staging = self.extensions.inspect_package(Path(path))
                if staging is not None:
                    staging.cleanup()
                exists = manifest.id in self.extensions.records
                # The permissions screen (API v2): each declared permission with what it allows, before trust.
                answer = QMessageBox.question(
                    dialog, "Install extension",
                    f"Install '{manifest.name}' {manifest.version}" + (f" by {manifest.author}" if manifest.author else "")
                    + "?\n\nIt asks for:\n- " + ("\n- ".join(permission_lines(manifest.permissions)) or "no permissions")
                    + (f"\n\nIt supports Cutroom {version_words(manifest.cutroom_versions)} (this is {APP_VERSION})."
                       if manifest.cutroom_versions else "")
                    + "\n\nExtensions are Python code that runs with your user permissions. "
                      "Install only extensions from people you trust."
                    + ("\n\nThis replaces the installed version; the extension's data is kept." if exists else ""),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
                if answer != QMessageBox.StandardButton.Yes:
                    return
                record = self.extensions.install(Path(path), replace=exists)
                self.statusBar().showMessage(f"Installed extension {record.manifest.name}."
                                             + (f" It failed to start: {record.error}" if record.error else ""))
                refill(record.manifest.id)
            except (ExtensionError, OSError) as error:
                self._error("Install extension", str(error))

        install_folder.clicked.connect(lambda: install(QFileDialog.getExistingDirectory(
            dialog, "Choose an extension folder", "", QFileDialog.Option.DontUseNativeDialog)))
        install_zip.clicked.connect(lambda: install(QFileDialog.getOpenFileName(
            dialog, "Choose an extension .zip", "", "Extension packages (*.zip)", options=DIALOG_OPTIONS)[0]))

        def toggle_selected():
            record = selected()
            if record is not None:
                self.extensions.set_enabled(record.manifest.id, not record.enabled)
                refill(record.manifest.id)
        toggle.clicked.connect(toggle_selected)

        def remove_selected():
            record = selected()
            if record is None:
                return
            question = QMessageBox(QMessageBox.Icon.Question, "Remove extension",
                                   f"Remove '{record.manifest.name}'? Its files are deleted from the extensions "
                                   "folder, and its own data and settings unless you keep them. Your projects are "
                                   "not changed.", QMessageBox.StandardButton.NoButton, dialog)
            remove_all = question.addButton("Remove", QMessageBox.ButtonRole.AcceptRole)
            keep = question.addButton("Remove, Keep Its Data", QMessageBox.ButtonRole.AcceptRole)
            question.addButton(QMessageBox.StandardButton.Cancel)
            question.setDefaultButton(QMessageBox.StandardButton.Cancel)
            question.exec()
            if question.clickedButton() in (remove_all, keep):
                try:
                    self.extensions.remove(record.manifest.id, keep_data=question.clickedButton() is keep)
                except (ExtensionError, OSError) as error:
                    self._error("Remove extension", str(error))
                refill()
        remove.clicked.connect(remove_selected)
        listing.currentRowChanged.connect(lambda _row: describe())
        close.clicked.connect(dialog.accept)
        refill()
        self._extensions_dialog = dialog
        dialog.exec()

    def audio_ducking(self) -> None:
        """Lower a music track automatically while a dialogue track speaks."""
        tracks = self.editor.project.tracks
        if len(tracks) < 2:
            self.statusBar().showMessage("Ducking needs a music track and a dialogue track.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Audio Ducking")
        form = QFormLayout(dialog)
        music, dialogue, amount = QComboBox(), QComboBox(), QComboBox()
        for track in tracks:
            music.addItem(f"{track.name} ({track.kind})", track.id)
            dialogue.addItem(f"{track.name} ({track.kind})", track.id)
        current = next((t for t in tracks if t.duck_ratio), None)
        if current:
            music.setCurrentIndex(music.findData(current.id))
            dialogue.setCurrentIndex(dialogue.findData(current.duck_under))
        elif len(tracks) > 1:
            dialogue.setCurrentIndex(1)
        for label, ratio in (("Off", 0.0), ("Light", 3.0), ("Medium", 6.0), ("Strong", 12.0)):
            amount.addItem(label, ratio)
        amount.setCurrentIndex(max(0, amount.findData(current.duck_ratio)) if current else 2)
        form.addRow("Lower this track (music)", music)
        form.addRow("While this track sounds (dialogue)", dialogue)
        form.addRow("Amount", amount)
        note = QLabel("Applied in playback and export. The music returns smoothly when the dialogue pauses.")
        note.setWordWrap(True)
        note.setProperty("role", "caption")
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        self._ducking_dialog = dialog
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        music_id, dialogue_id, ratio = music.currentData(), dialogue.currentData(), amount.currentData()
        if ratio and music_id == dialogue_id:
            self._error("Audio Ducking", "Choose two different tracks.")
            return
        if self._edit(lambda: self.editor.set_track_state(music_id, duck_under=dialogue_id if ratio else "",
                                                           duck_ratio=ratio)):
            self.statusBar().showMessage("Ducking updated. Play Timeline to listen." if ratio else "Ducking turned off.")

    def remove_background_music(self) -> None:
        """Editing Tools > Remove Background Music... (the owner's decision 60): tick the talk clips (the selected ones
        start ticked; "Find the Clips with Music" ticks those with music under the speech in an Islamic video); their
        voice is rendered on this PC in the background, then one undo switches them all (vocal_separator.py,
        audio.remove_music). Protected recitation keeps its recorded sound."""
        import vocal_separator
        vocal_separator.open_dialog(self)

    def reduce_echo_selected(self) -> None:
        """Editing Tools > Reduce Echo (De-reverb)...: the Sound panel's Reduce Echo... for the selected clip - the
        strength (and for a recitation the owner's own tick), a render in the background shown in the Sound panel,
        then one undo (dereverb.py, audio.dereverb)."""
        from sound_panel import DEREVERB_ONE
        ids = self._selected_clip_ids()
        if len(ids) != 1:
            self.statusBar().showMessage(DEREVERB_ONE)
            return
        panel = self.sound_panel
        if panel.dereverb_job is not None:
            self.statusBar().showMessage("The echo of a clip is being reduced already. Wait for it to finish.")
            return
        panel.set_context(self.editor.project, ids, self._playhead_ms, self.editor.project.fps)
        self.show_panel("sound")
        panel._dereverb_clicked()
        if panel.dereverb_job is not None:
            self.statusBar().showMessage("Reducing the echo. The Sound panel shows the progress.")
        elif panel.message_label.text():
            self.statusBar().showMessage(panel.message_label.text())

    # ----- where a sound is from (OWNER_REQUESTS 94, docs/research/youtube-audio-library-credits.md)
    # None: asked in a real window, never on the offscreen platform (tests, the Self-Test), where a question would
    # wait for an answer nobody gives. A test that wants the question sets True.
    ASK_SOUND_ORIGINS = None

    def ask_sound_origins_after_import(self, sources) -> None:
        """After an import: each new sound file (Audio, not a video's own sound) whose origin is not remembered yet
        asks "Where is this sound from?" once (asset_library.ask_sound_origin); the file's SHA-256 is worked out in
        the background, and the answer is remembered by it in <data>/library/sound_credits.json. Publishing adds the
        credits to the description and blocks a used sound whose credit is missing or whose licence is not allowed."""
        from PySide6.QtGui import QGuiApplication
        ask = self.ASK_SOUND_ORIGINS
        if ask is None:
            ask = QGuiApplication.platformName() != "offscreen"
        files = [(source.name, source.path) for source in sources
                 if source.media_type == "Audio" and source.path and Path(source.path).is_file()]
        if not ask or not files or not getattr(self, "data_dir", None):
            return
        from asset_library import SoundCredits, needs_origin
        credits = SoundCredits(self.data_dir)

        def work(_cancel, _progress):
            found = []
            for name, path in files:
                digest = credits.sha_of(path)
                if needs_origin(credits.get(digest)):
                    found.append((name, digest))
            return found
        job = Job(work)
        _ECHO_RUNNING.add(job)
        job.succeeded.connect(lambda found: self._ask_sound_origins(credits, found))
        job.finished.connect(lambda job=job: _ECHO_RUNNING.discard(job))
        job.start()

    def _ask_sound_origins(self, credits, found) -> None:
        import asset_library
        asked = set()
        for name, digest in found:
            if digest in asked or not asset_library.needs_origin(credits.get(digest)):
                continue  # The same file twice in one import: asked once.
            asked.add(digest)
            answer = asset_library.ask_sound_origin(self, name)
            if answer is None:
                self.statusBar().showMessage(f"Where {name} is from was not recorded; Cutroom asks again when you "
                                             "import it.")
                continue
            record = credits.remember(digest, answer["origin"], credit=answer.get("credit", ""),
                                      licence=answer.get("licence", ""), name=name)
            refusal = asset_library.licence_refusal(record)
            if refusal:
                QMessageBox.warning(self, "This Sound Cannot Be Used", refusal)
            elif asset_library.credit_needed(record) and not record["credit"]:
                self.statusBar().showMessage(f"{name} needs a credit line: Publishing stops until it has one. To "
                                             "paste it, import the file again (in a new project, or after removing "
                                             "it from the Media Bin).")
            else:
                self.statusBar().showMessage(f"Remembered where {name} is from.")

    # ----- strong echo found at import (the owner's decision 48, 14 November 2026, question 144)
    def _echo_state(self) -> dict:
        """This window's echo checks: the files measured (once each), the queue, the running job, and the files
        whose echo the owner wants reduced once they are on the timeline."""
        return self.__dict__.setdefault("_echo_checks", {"checked": set(), "queue": [], "job": None, "wanted": {}})

    def measure_echo_after_import(self, sources) -> None:
        """After an import: each new video or sound file's echo is measured in the background (dereverb.measure_echo,
        one file at a time, never holding up the import), once per file. A strong echo asks offer_reduce_echo. The
        question is asked for any file, a recitation too (R36): the fix only runs when the owner presses Reduce Echo."""
        state = self._echo_state()
        for source in sources:
            if (not getattr(source, "has_audio", False) or source.media_type not in ("Video", "Audio")
                    or not source.path):
                continue
            key = normalized_path(source.path)
            if key in state["checked"]:
                continue
            state["checked"].add(key)
            state["queue"].append((source.id, source.name, source.path, int(source.duration_ms or 0)))
        self._next_echo_measure()

    def _next_echo_measure(self) -> None:
        state = self._echo_state()
        if state["job"] is not None or not state["queue"]:
            return
        source_id, name, path, duration = state["queue"].pop(0)
        start = min(60000, max(0, duration // 10))  # Past the start of a recording (often silence or an intro).

        def work(cancel, _progress):
            import dereverb
            return source_id, name, dereverb.measure_echo(path, start_ms=start, cancel_event=cancel)
        job = Job(work)
        state["job"] = job
        _ECHO_RUNNING.add(job)
        job.succeeded.connect(self._echo_measured)
        job.finished.connect(self._echo_job_finished)
        job.finished.connect(lambda job=job: _ECHO_RUNNING.discard(job))
        job.start()

    def _echo_job_finished(self) -> None:
        self._echo_state()["job"] = None
        self._next_echo_measure()

    def _echo_measured(self, result) -> None:
        source_id, name, found = result
        if not found.get("strong") or not any(item.id == source_id for item in self.editor.project.sources):
            return
        self.offer_reduce_echo(source_id, name, found.get("rt60"))

    def offer_reduce_echo(self, source_id: str, name: str, rt60=None) -> bool:
        """"Strong echo found in <name>. Reduce Echo now?" - Reduce Echo / Not now. Reduce Echo opens the Sound
        panel's Reduce Echo for the file's clip (the strength, a recitation's own tick); a file not on the timeline
        yet gets it as soon as it is put there. Returns whether the owner chose Reduce Echo."""
        box = QMessageBox(QMessageBox.Icon.Question, "Strong Echo", f"Strong echo found in {name}. Reduce Echo now?",
                          QMessageBox.StandardButton.NoButton, self)
        ringing = f"The room keeps ringing for about {float(rt60):.1f} s after the voice stops. " if rt60 else ""
        box.setInformativeText(f"{ringing}Reduce Echo takes the room's echo out of the voice in a new sound file; "
                               "the original file stays, and one undo switches back.")
        reduce = box.addButton("Reduce Echo", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Not now", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not reduce:
            self.statusBar().showMessage(f"The echo of {name} was kept. Editing Tools > Reduce Echo (De-reverb)... "
                                         "works on its clip at any time.")
            return False
        self._reduce_echo_of(source_id, name)
        return True

    def _echo_clip_of(self, source_id: str):
        return next((clip for clip in self.editor.project.clips
                     if clip.source_id == source_id and not clip.is_group and clip.sound), None)

    def _reduce_echo_of(self, source_id: str, name: str) -> None:
        clip = self._echo_clip_of(source_id)
        if clip is None:
            self._echo_state()["wanted"][source_id] = name
            self.statusBar().showMessage(f"Put {name} on the timeline: Reduce Echo then opens for its clip.")
            return
        self.timeline.set_selected(clip.id)
        self.reduce_echo_selected()

    def _echo_wanted_check(self) -> None:
        """From _refresh: a file the owner wants de-echoed has reached the timeline - open Reduce Echo for it."""
        wanted = self.__dict__.get("_echo_checks", {}).get("wanted")
        if not wanted:
            return
        sources = {source.id for source in self.editor.project.sources}
        for source_id in list(wanted):
            if source_id not in sources:
                wanted.pop(source_id)
            elif self._echo_clip_of(source_id) is not None:
                name = wanted.pop(source_id)
                QTimer.singleShot(0, lambda source_id=source_id, name=name: self._reduce_echo_of(source_id, name))
                return

    def audio_cleanup_selected(self) -> None:
        """Noise reduction, rumble filter, gate, EQ, compressor, limiter (one undo)."""
        from audio_cleanup import LIMITS, PRESETS
        clip = self._selected_clip()
        if not clip or not self.editor.project.source(clip.source_id).has_audio:
            self.statusBar().showMessage("Select a clip with sound to clean up its audio.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Audio Cleanup")
        form = QFormLayout(dialog)
        preset = QComboBox()
        preset.addItem("Custom (current values)")
        preset.addItems(list(PRESETS))
        form.addRow("Preset", preset)
        labels = {"highpass_hz": ("Rumble filter (high-pass)", " Hz", "Removes rumble/handling noise below this. 0 = off."),
                  "denoise_db": ("Noise reduction", " dB", "Steady background noise reduction strength. 0 = off."),
                  "noise_floor_db": ("Noise level", " dBFS", "Level of the background noise. Use Measure from clip."),
                  "gate_db": ("Noise gate threshold", " dBFS", "Silences pauses quieter than this. 0 = off."),
                  "low_db": ("Bass (120 Hz)", " dB", "Boost (+) or cut (-) low frequencies."),
                  "mid_db": ("Presence (2.5 kHz)", " dB", "Boost (+) for voice clarity, cut (-) for harshness."),
                  "high_db": ("Treble (8 kHz)", " dB", "Boost (+) air/brightness or cut (-) hiss."),
                  "compress": ("Speech compressor", "", "1 = on: evens out loud and quiet words."),
                  "limit_db": ("Limiter ceiling", " dBFS", "Prevents clipping above this level. 0 = off."),
                  "voice_denoise": ("Voice denoise (RNNoise)", " %", "Neural noise reduction for speech, 0 = off. "
                                    "Needs a model file: Sound panel > Repair > Model File..."),
                  "deess": ("De-ess", " %", "Turns down only the sharp s and sh sounds, 0 = off. 50 % suits most "
                            "voices.")}
        spins = {}
        current = dict(clip.audio_processing)
        for name, (default, low, high) in LIMITS.items():
            label, suffix, tip = labels[name]
            spin = QDoubleSpinBox()
            spin.setRange(low, high)
            spin.setDecimals(0 if name in ("highpass_hz", "compress", "deess", "voice_denoise") else 1)
            spin.setSingleStep(1)
            spin.setSuffix(suffix)
            spin.setValue(current.get(name, default))
            spin.setToolTip(tip)
            spins[name] = spin
            form.addRow(label, spin)

        measure = QPushButton("Measure noise level from clip")
        measure.setToolTip("Measures the background level in the quietest moments of this clip (full-band RMS).")
        source_path = self.editor.project.source(clip.source_id).path

        def measure_noise():
            from audio_cleanup import measure_noise_floor
            measure.setEnabled(False)
            measure.setText("Measuring...")
            job = Job(lambda cancel, _progress: measure_noise_floor(source_path, clip.in_ms, clip.out_ms, cancel), dialog)
            job.succeeded.connect(lambda level: spins["noise_floor_db"].setValue(level))
            job.failed.connect(lambda message: self.statusBar().showMessage(f"Noise measurement failed: {message}"))
            job.finished.connect(lambda: (measure.setEnabled(True), measure.setText("Measure noise level from clip")))
            dialog._measure_job = job
            job.start()
        measure.clicked.connect(measure_noise)
        form.addRow("", measure)

        def apply_preset(index):
            if index > 0:
                values = PRESETS[preset.itemText(index)]
                for name, (default, _low, _high) in LIMITS.items():
                    spins[name].setValue(values.get(name, default))
        preset.currentIndexChanged.connect(apply_preset)
        note = QLabel("Applied in preview playback and export (same audio graph). Play Timeline to listen.")
        note.setWordWrap(True)
        note.setProperty("role", "caption")
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        self._audio_cleanup_dialog = dialog
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        values = {name: spin.value() for name, spin in spins.items()}
        if self._edit(lambda: self.editor.set_clip_audio_processing(clip.id, values)):
            self.statusBar().showMessage("Audio cleanup applied. Play Timeline to listen; Undo restores the original.")

    def set_selected_speed(self) -> None:
        """Constant speed for the selected clip (keeps its source span)."""
        clip = self._selected_clip()
        if not clip:
            self.statusBar().showMessage("Select a video or audio clip to change its speed (Ctrl+R).")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Clip Speed")
        form = QFormLayout(dialog)
        spin = QDoubleSpinBox()
        spin.setRange(25, 400)
        spin.setDecimals(1)
        spin.setSuffix(" %")
        spin.setValue(getattr(clip, "speed", 1.0) * 100)
        form.addRow("Speed", spin)
        combo = self._speed_interpolation_combo(getattr(clip, "speed_interpolation", "sampling"))
        form.addRow("Slow motion", combo)
        note = QLabel("100 = normal, 200 = twice as fast, 50 = half speed. The clip keeps the same source media; its "
                      "timeline length changes. Below 100 %, Frame blending and Optical flow invent the frames in "
                      "between (optical flow renders slowly; live playback shows repeated frames).")
        note.setWordWrap(True)
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        self._speed_dialog = (dialog, spin, combo)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        value, interpolation = spin.value(), combo.currentData()
        if self._edit(lambda: self.editor.set_clip_speed(clip.id, round(value / 100, 4), interpolation)):
            between = {"sampling": "repeated frames", "blend": "frame blending", "flow": "optical flow"}[interpolation]
            self.statusBar().showMessage(f"Clip speed {value:.0f}%" + (f", {between}" if value < 100 else "")
                                         + ". Audio keeps its pitch. Undo restores it.")

    def _speed_interpolation_combo(self, current: str = "sampling") -> QComboBox:
        combo = QComboBox()
        for label, value in (("Frame sampling (repeat frames)", "sampling"), ("Frame blending (soft)", "blend"),
                             ("Optical flow (smooth, slow to render)", "flow")):
            combo.addItem(label, value)
        combo.setCurrentIndex(max(0, combo.findData(current)))
        combo.setToolTip("How slow motion fills the frames in between: repeat the nearest source frame, blend the two "
                         "neighbours, or build motion-compensated frames (export and prepared previews; live playback "
                         "always repeats frames).")
        return combo

    def reverse_selected(self) -> None:
        """Editing Tools > Reverse Clip: render the clip's range backwards (picture and sound) and switch to it."""
        clip = self._selected_clip()
        if self.job:
            self.statusBar().showMessage("Wait for the current job before reversing.")
            return
        if not clip:
            self.statusBar().showMessage("Select a clip to reverse.")
            return
        snapshot = Project.from_dict(self.editor.project.to_dict())
        clip_id, revision = clip.id, self.editor.revision
        folder = self.data_dir / "reversed"
        from reverse_media import reverse_clip_media

        def done(path):
            if revision != self.editor.revision:
                self.statusBar().showMessage(f"Reversed media saved ({path.name}) but the timeline changed; import it manually.")
                return
            try:
                new_source = probe_media(path)
            except MediaError as error:
                self._error("Reverse Clip", str(error))
                return
            if self._edit(lambda: self.editor.replace_clip_media(clip_id, new_source)):
                self.statusBar().showMessage(f"Clip reversed: now plays {path.name}. Split, trim and effects work as usual; "
                                             "one undo switches back.")
        self._start_job(lambda cancel, progress: reverse_clip_media(snapshot, clip_id, folder, cancel_event=cancel,
                                                                    progress=progress),
                        done, "Reversing clip", "reverse")

    def _preview_project(self, project, *, counted=False):
        """The project as the PREVIEW reads it: video sources with a verified proxy
        read the proxy when Proxies is on. Export never calls this."""
        from proxies import proxied_project
        result, count = (proxied_project(project, self.data_dir / "proxies") if self.use_proxies.isChecked()
                         else (project, 0))
        return (result, count) if counted else result

    def create_proxies(self) -> None:
        """Sequence > Create Preview Proxies: smaller all-intra copies of the timeline's
        heavy video, verified frame-for-frame in timing; the originals are only read."""
        if self.job:
            self.statusBar().showMessage("Wait for the current job before creating proxies.")
            return
        from proxies import make_proxy, proxy_dimensions, ready_proxy
        folder = self.data_dir / "proxies"
        used = {clip.source_id for clip in self.editor.project.clips}
        sources = [source for source in self.editor.project.sources
                   if source.id in used and source.media_type == "Video" and not source.is_composition
                   and Path(source.path).is_file() and ready_proxy(folder, source) is None
                   and proxy_dimensions(int(source.width or 0), int(source.height or 0)) is not None]
        if not sources:
            self.statusBar().showMessage("No timeline video needs a proxy (already small, missing, or done).")
            return
        sources = [deepcopy(source) for source in sources]  # The worker never sees later edits.

        def work(cancel, progress):
            made, skipped = [], []
            for number, source in enumerate(sources):
                def step(value, number=number):
                    progress(min(99, (number * 100 + value) // len(sources)))
                try:
                    make_proxy(source, folder, cancel_event=cancel, progress=step)
                    made.append(source.name)
                except (ValueError, MediaError) as error:
                    if cancel.is_set():
                        raise
                    skipped.append(f"{source.name}: {error}")
            return made, skipped

        def done(result):
            made, skipped = result
            text = f"Preview proxies: {len(made)} made" + (f", {len(skipped)} skipped" if skipped else "") + \
                   ". Preview reads them while Proxies is on; export always reads the originals."
            self.statusBar().showMessage(text)
            if skipped:
                QMessageBox.information(self, "Preview Proxies", "\n".join(skipped))
            self._preview_revision = -1
            self._request_live_frame()
        self._start_job(work, done, "Creating preview proxies", "proxies")

    def stabilize_selected(self) -> None:
        """Editing Tools > Stabilize Clip: render a stabilized copy of the clip's range and switch the clip to it."""
        clip = self._selected_clip()
        if self.job:
            self.statusBar().showMessage("Wait for the current job before stabilizing.")
            return
        if not clip:
            self.statusBar().showMessage("Select a shaky video clip to stabilize.")
            return
        smoothing, accepted = QInputDialog.getInt(
            self, "Stabilize Clip", "Smoothing (frames; higher = steadier, more zoom):", 20, 2, 120)
        if not accepted:
            return
        snapshot = Project.from_dict(self.editor.project.to_dict())
        clip_id, revision = clip.id, self.editor.revision
        folder = self.data_dir / "stabilized"
        from stabilize import stabilize_clip_media

        def done(path):
            if revision != self.editor.revision:
                self.statusBar().showMessage(f"Stabilized media saved ({path.name}) but the timeline changed; import it manually.")
                return
            try:
                new_source = probe_media(path)
            except MediaError as error:
                self._error("Stabilize Clip", str(error))
                return
            if self._edit(lambda: self.editor.replace_clip_media(clip_id, new_source)):
                self.statusBar().showMessage(f"Clip stabilized: now plays {path.name}. The original stays in the Media Bin; "
                                             "one undo switches back.")
        self._start_job(lambda cancel, progress: stabilize_clip_media(snapshot, clip_id, folder, smoothing=smoothing,
                                                                      cancel_event=cancel, progress=progress),
                        done, "Stabilizing clip", "stabilize")

    def find_pauses_dialog(self) -> None:
        """Editing Tools > Find Pauses: list long pauses for review; only ticked ones are removed (one undo). The same
        job learns the recording's room tone for the review's "Fill cut pauses with room tone" tick."""
        clip = self._selected_clip()
        if self.job:
            self.statusBar().showMessage("Wait for the current job before finding pauses.")
            return
        if not clip:
            self.statusBar().showMessage("Select a talking clip with sound to find its pauses.")
            return
        snapshot = Project.from_dict(self.editor.project.to_dict())
        clip_id, revision = clip.id, self.editor.revision
        from time_stretch_dialog import ROOM_TONE_FOLDER, pauses_and_room_tone
        folder = self.data_dir / ROOM_TONE_FOLDER
        self._start_job(lambda cancel, progress: pauses_and_room_tone(snapshot, clip_id, folder, cancel, progress),
                        lambda found: self._review_pauses(found[0], revision, clip_id=clip_id, room=found[1]),
                        "Finding pauses", "pauses")

    def first_pass_dialog(self, speed: float = 4.0) -> None:
        """Editing Tools > Cut Black and Speed Up Frozen Parts: the selected video clip's black stretches are cut and
        its frozen ones (a screen recording's dead time) play ``speed`` times faster, without a model (planner.
        still_parts in a job, then planner.first_pass; asked once, one undo)."""
        clip = self._selected_clip()
        if self.job:
            self.statusBar().showMessage("Wait for the current job before the first pass.")
            return
        project = self.editor.project
        source = project.source(clip.source_id) if clip and not getattr(clip, "is_group", False) else None
        if source is None or source.media_type != "Video":
            self.statusBar().showMessage("Select a video clip to cut its black parts and speed up its frozen parts.")
            return
        import planner
        clip_id, revision, path = clip.id, self.editor.revision, source.path

        def found(parts) -> None:
            if revision != self.editor.revision:
                self.statusBar().showMessage("The timeline changed while the clip was analysed. Run it again.")
                return
            try:
                plan = planner.first_pass(self.editor.project, clip_id, parts)
            except ValueError as error:
                self._error("Cut Black and Speed Up Frozen Parts", str(error))
                return
            cuts, faster = plan.get("cut", []), plan.get("speed_up", [])
            if not cuts and not faster:
                self.statusBar().showMessage("No black or frozen parts long enough to change were found.")
                return
            cut_s = sum(end - start for start, end, *_why in cuts) / 1000
            slow_s = sum(end - start for start, end, *_why in faster) / 1000
            question = (f"Cut {len(cuts)} black part(s) ({cut_s:.1f} s) and play {len(faster)} frozen part(s) "
                        f"({slow_s:.1f} s) {speed:g} times faster? One undo restores everything.")
            if QMessageBox.question(self, "Cut Black and Speed Up Frozen Parts", question) != QMessageBox.Yes:
                self.statusBar().showMessage("Nothing was changed.")
                return
            result = []
            if self._edit(lambda: result.append(planner.apply_first_pass(self.editor, plan, speed=speed))):
                done = result[0]
                notes = " ".join(done.get("notes", []))
                self.statusBar().showMessage(f"First pass: {done['removed_ms'] / 1000:.1f} s cut, "
                                             f"{done['saved_ms'] / 1000:.1f} s saved by speed-ups. {notes}".strip())

        self._start_job(lambda cancel, _progress: planner.still_parts(path, cancel), found,
                        "Finding black and frozen parts", "first_pass")

    def speed_up_quiet_parts_dialog(self) -> None:
        """Editing Tools > Speed Up Quiet Parts: the selected talk clip's pauses play faster instead of being cut
        (time_stretch_dialog; one undo)."""
        from time_stretch_dialog import speed_up_quiet_parts
        speed_up_quiet_parts(self)

    def track_effect_motion(self, clip_id: str, effect_id: str) -> None:
        """Picture and Motion > Track Motion: follow the object framed by the clip's mask from the
        playhead to the clip end; keys go on the mask (follow) or the Transform (attach)."""
        import tracking
        if self.job:
            self.statusBar().showMessage("Wait for the current job before tracking.")
            return
        if not tracking.available():
            self._error("Track Motion", "Motion tracking needs the OpenCV add-on (opencv-python-headless and numpy).")
            return
        project = self.editor.project
        try:
            clip = project.clip(clip_id)
            effect = next(e for e in clip.effects if e.id == effect_id)
        except (ValueError, StopIteration):
            return
        if clip.is_group or not clip.start_ms <= self._playhead_ms < clip.end_ms:
            self.statusBar().showMessage("Place the playhead inside the clip where the tracking should start.")
            return
        if effect.kind == "corner_pin":
            # The flat surface lives in the shot on a track below; this clip gets pinned to it.
            tracked = self._surface_clip_below(clip)
            if tracked is None:
                self.statusBar().showMessage("Put the shot with the flat surface (a screen, a wall) on a track below this clip, "
                                             "overlapping it at the playhead, and place the four corners on the surface first.")
                return
        elif effect.kind in ("mask", "transform"):
            tracked = clip
        else:
            self.statusBar().showMessage("Tracking works from a Rectangle / Ellipse Mask, a Transform or a Corner Pin.")
            return
        source = project.source(tracked.source_id)
        if source.media_type != "Video" or not Path(source.path).is_file():
            self.statusBar().showMessage("Track a video clip backed by a local file.")
            return
        if getattr(tracked, "speed", 1.0) != 1.0:
            self.statusBar().showMessage("Track clips at 100% speed (the keys follow sequence frames).")
            return
        start_local = self._playhead_ms - clip.start_ms
        clock = start_local + clip.effect_offset_ms
        fps = project.fps
        snapshot_source = deepcopy(source)
        revision = self.editor.revision
        if effect.kind == "corner_pin":
            values = {name: float(effect_value(effect, name, clock)) for name in tracking.PIN_CORNERS}
            quad = tracking.quad_to_source(project, source, values)
            duration = min(clip.end_ms, tracked.end_ms) - self._playhead_ms
            source_start = tracked.in_ms + (self._playhead_ms - tracked.start_ms)

            def done_pin(track):
                if revision != self.editor.revision:
                    self.statusBar().showMessage("The timeline changed during tracking. Track again.")
                    return
                keys = tracking.corner_pin_keyframes(project, snapshot_source, track, start_clock_ms=clock, fps=fps)
                if self._edit(lambda: self.editor.replace_keyframes(clip_id, effect_id, keys)):
                    every = max(1, round(len(track) / max(1, len(keys["x0"]))))
                    self.statusBar().showMessage(
                        f"Tracked the surface over {len(track)} frames; {len(keys['x0'])} keys"
                        + (f" (every {every} frames)" if every > 1 else "")
                        + " on the Corner Pin. Play to check; one undo removes them.")
            self._start_job(lambda cancel, progress: tracking.track_plane(
                source.path, in_ms=source_start, duration_ms=duration, fps=fps, quad=quad,
                cancel_event=cancel, progress=progress), done_pin, "Tracking the surface", "tracking")
            return
        mask = effect if effect.kind == "mask" else next((e for e in clip.effects if e.enabled and e.kind == "mask"), None)
        if mask is None:
            self.statusBar().showMessage("Add a Rectangle / Ellipse Mask around the object first; tracking follows that rectangle.")
            return
        values = {name: float(effect_value(mask, name, clock)) for name in ("x", "y", "w", "h")}
        region = tracking.mask_region_to_source(project, source, values)
        duration = clip.duration_ms - start_local
        base = {name: float(effect_value(effect, name, clock)) for name in ("x", "y")} if effect.kind == "transform" else {}

        started_at = self._playhead_ms

        def done(report):
            if revision != self.editor.revision:
                self.statusBar().showMessage("The timeline changed during tracking. Track again.")
                return
            # Plan v2 B6 (row 7): only the frames the tracker was sure of get keys; a loss is named with its time.
            track = report.trusted_boxes()
            lost = report.message(started_at)
            if len(track) < 2:
                self.statusBar().showMessage(lost or "The object could not be followed; no keys were added.")
                return
            if effect.kind == "mask":
                keys = tracking.mask_keyframes(project, snapshot_source, track, start_clock_ms=clock, fps=fps)
            else:
                keys = tracking.transform_keyframes(project, snapshot_source, track, start_clock_ms=clock, fps=fps,
                                                    base_x=base["x"], base_y=base["y"])
            if self._edit(lambda: self.editor.replace_keyframes(clip_id, effect_id, keys)):
                every = max(1, round(len(track) / max(1, len(keys["x"]))))
                self.statusBar().showMessage(
                    (lost + " " if lost else "")
                    + f"Tracked {len(track)} frames; {len(keys['x'])} keys"
                    + (f" (every {every} frames)" if every > 1 else "")
                    + f" on the {'mask' if effect.kind == 'mask' else 'Transform'}. Play to check; one undo removes them.")
        self._start_job(lambda cancel, progress: tracking.track_region_report(
            source.path, in_ms=clip.in_ms + start_local, duration_ms=duration, fps=fps, region=region,
            cancel_event=cancel, progress=progress), done, "Tracking motion", "tracking")

    def pick_white_balance(self, clip_id: str, effect_id: str) -> None:
        """Picture and Motion > White Balance > Pick a Neutral: the next click on the monitor samples
        the displayed frame and sets the gains so that spot turns grey (one undo)."""
        from effects import white_balance_from_neutral
        project = self.editor.project
        try:
            clip = project.clip(clip_id)
            effect = next(e for e in clip.effects if e.id == effect_id and e.kind == "white_balance")
        except (ValueError, StopIteration):
            return
        if self._mode != "timeline" or not clip.start_ms <= self._playhead_ms < clip.end_ms:
            self.statusBar().showMessage("Place the playhead inside the clip so its frame is on the monitor, then pick.")
            return

        def picked(sample):
            current = dict(EFFECT_SPECS["white_balance"]["defaults"])
            current.update({name: float(effect.params.get(name, current[name])) for name in current})
            gains = white_balance_from_neutral(sample, current)
            if self._edit(lambda: self.editor.set_effect_values(clip_id, effect_id, gains)):
                self.statusBar().showMessage(
                    f"Neutral picked at RGB {sample[0]:.0f} / {sample[1]:.0f} / {sample[2]:.0f}: gains "
                    f"R {gains['red']:.2f} · G {gains['green']:.2f} · B {gains['blue']:.2f}. Undo restores the old balance.")
        if not self.canvas_tools.start_picking(picked):
            self.statusBar().showMessage("Wait for the paused frame to appear on the monitor, then pick again.")

    def _surface_clip_below(self, clip):
        """The nearest video clip on a lower track that is under the playhead (the shot a Corner Pin tracks)."""
        project = self.editor.project
        order = {track.id: index for index, track in enumerate(project.tracks)}
        level = order.get(clip.track_id, 0)
        candidates = []
        for other in project.clips:
            if other.id == clip.id or other.is_group or getattr(other, "parent_id", ""):
                continue
            track = project.track(other.track_id)
            if track.kind != "Video" or getattr(track, "hidden", False) or order.get(other.track_id, 0) >= level:
                continue
            if not other.start_ms <= self._playhead_ms < other.end_ms:
                continue
            if project.source(other.source_id).media_type != "Video":
                continue
            candidates.append((order[other.track_id], other))
        return max(candidates, key=lambda item: item[0])[1] if candidates else None

    def captions_from_transcript(self) -> None:
        """Editing Tools > Create Editable Captions from Transcript: the selected clip's transcript
        lines (attached SRT or offline transcription) become caption clips on a caption track."""
        from pause_cleanup import transcript_lines
        clip = self._selected_clip()
        if not clip:
            return
        try:
            lines = transcript_lines(self.editor.project, clip.id)
        except ValueError as error:
            self.statusBar().showMessage(str(error))
            return
        from motion_templates import default_caption
        saved = self.presets.list_presets("caption")
        preset = self._choose_motion_template("caption", "Caption Template") if saved else None
        if saved and preset is None:
            return
        payload = preset.payload if preset else self.brand_kit.caption_payload(default_caption(self.editor.project))
        from pause_cleanup import transcript_word_lines
        words = transcript_word_lines(self.editor.project, clip.id)
        from subtitles import tidy_caption_timing  # Readable timing: minimum and reading time, 2-frame gaps.
        cues = tidy_caption_timing([(start, end, text, [w for w in words if start <= w[0] < end])
                                    for start, end, text in lines], self.editor.project.fps)
        created = []
        if self._edit(lambda: created.append(self.editor.insert_caption_template(payload, cues))):
            count = len(created[0]) if created and created[0] is not None else len(cues)
            timed = sum(1 for cue in cues if cue[3])
            self.statusBar().showMessage(f"{count} caption clips created from the transcript on a caption track"
                                         + (f" ({timed} with word timings: set a Spoken word colour in Text / Shape "
                                            "to light up each word)" if timed else "")
                                         + ". Edit any caption in Picture and Motion; one undo removes them all.")

    HIGHLIGHT_CHOICES = (("Yellow", "#ffd54a"), ("Green", "#7ef29a"), ("Cyan", "#6fe3ff"), ("White on grey", "#ffffff"),
                         ("No highlight", ""))

    def reframe_dialog(self) -> None:
        """Editing Tools > Reframe for Vertical / Shorts: scale the selected clip to fill the
        canvas (optionally switching the sequence to 1080x1920 first) and pan so the subject
        framed by a Rectangle / Ellipse Mask stays centred - tracked through the clip when
        asked, otherwise a fixed framing. The mask is removed afterwards; one undo per step.
        Modes (tracking.reframe_track): the speaker's face, two speakers stacked top and bottom,
        a screen recording's mouse / changing area, or Auto; the framing jumps at shot changes."""
        import tracking
        clip = self._selected_clip()
        if self.job:
            self.statusBar().showMessage("Wait for the current job before reframing.")
            return
        if not clip or clip.is_group:
            self.statusBar().showMessage("Select the clip to reframe (Ctrl+Alt+V).")
            return
        project = self.editor.project
        source = project.source(clip.source_id)
        if not source.has_video or source.media_type == "Graphic":
            self.statusBar().showMessage("Reframe a video or image clip.")
            return
        mask = next((e for e in clip.effects if e.enabled and e.kind == "mask"), None)
        trackable = (source.media_type == "Video" and Path(source.path).is_file() and getattr(clip, "speed", 1.0) == 1.0
                     and clip.start_ms <= self._playhead_ms < clip.end_ms and tracking.available())
        face_model = tracking.face_model_available(self.data_dir)
        can_track = mask is not None and trackable
        dialog = QDialog(self)
        dialog.setWindowTitle("Reframe for Vertical / Shorts")
        form = QFormLayout(dialog)
        vertical = project.height > project.width
        switch_box = QCheckBox("Switch the sequence to Vertical 1080 x 1920 first")
        switch_box.setChecked(not vertical)
        switch_box.setEnabled(not vertical)
        form.addRow(switch_box)
        subject = QComboBox()
        subject.addItem("The subject inside my Rectangle / Ellipse Mask", "mask")
        subject.addItem("The speaker: the largest face (face model)", "face")
        subject.addItem("Two speakers side by side: stack them, top and bottom (face model)", "two")
        subject.addItem("Screen recording: follow the mouse and what changes", "screen")
        subject.addItem("Auto: choose by what the picture shows", "auto")
        for row in (1, 2):
            subject.model().item(row).setEnabled(bool(face_model and trackable))
        for row in (3, 4):
            subject.model().item(row).setEnabled(bool(trackable))
        subject.setCurrentIndex(1 if (face_model and trackable and mask is None) else 0)
        subject.setToolTip("Mask: draw a Rectangle / Ellipse Mask around the person first. Speaker: the downloaded "
                           "face model finds the largest face in every frame. Two speakers: the left person goes to "
                           "the top half, the right person to the bottom half (a silent copy of the clip on a new "
                           "track). Screen recording: follows the part of the screen that changes, such as the "
                           "mouse. Auto: looks at the clip and chooses. All need a local video clip at 100 % speed.")
        form.addRow("Subject", subject)
        if face_model is None:
            download_button = QPushButton("Download Face Model (230 KB)")
            download_button.setToolTip("Fetches OpenCV's YuNet face detector (Apache-2.0) once from the public "
                                       "opencv_zoo store into the app's model folder; nothing else leaves this PC.")

            def download():
                if self.job:
                    self.statusBar().showMessage("Wait for the current job first.")
                    return
                dialog.reject()

                def done(path):
                    self.statusBar().showMessage(f"Face model ready ({Path(path).name}). Open Reframe again to use it.")
                self._start_job(lambda cancel, progress: tracking.download_face_model(
                    self.data_dir, cancel_event=cancel, progress=progress), done, "Downloading the face model", "download")
            download_button.clicked.connect(download)
            form.addRow(download_button)
        follow_box = QCheckBox("Follow the subject from the playhead to the clip end (tracking)")
        follow_box.setToolTip("Needs the playhead inside the clip, 100 % speed and the OpenCV add-on. Without it the "
                              "framing stays fixed on the mask (or the picture centre).")

        def can_follow(kind) -> bool:
            if kind == "mask":
                return can_track
            if kind in ("face", "two"):
                return bool(face_model is not None and trackable)
            return bool(trackable)

        def subject_changed(_index=None) -> None:
            follow_box.setEnabled(can_follow(subject.currentData()))
            follow_box.setChecked(can_follow(subject.currentData()))
        subject_changed()
        subject.currentIndexChanged.connect(subject_changed)
        form.addRow(follow_box)
        shots_box = QCheckBox("Jump with the cut at shot changes (no glide across a cut)")
        shots_box.setChecked(True)
        shots_box.setToolTip("Finds the shot changes in the clip; the framing starts fresh after each one.")
        form.addRow(shots_box)
        remove_box = QCheckBox("Remove the mask afterwards (it only marked the subject)")
        remove_box.setChecked(mask is not None)
        remove_box.setEnabled(mask is not None)
        form.addRow(remove_box)
        smoothing = QSpinBox()
        smoothing.setRange(0, 3000)
        smoothing.setValue(400)
        smoothing.setSuffix(" ms")
        smoothing.setToolTip("Averages the pan over this much time so small moves do not jitter the frame.")
        form.addRow("Smoothing", smoothing)
        note = QLabel("The picture is scaled to fill the frame and panned so the subject stays in view; the pan never "
                      "shows the edge. The result is an ordinary Transform (scale, position keyframes) you can edit.")
        note.setWordWrap(True)
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Reframe")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        self._reframe_dialog = (dialog, switch_box, follow_box, remove_box, smoothing)
        self._reframe_subject, self._reframe_shots = subject, shots_box
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        kind = subject.currentData()
        mode = {"mask": "subject", "face": "speaker", "two": "two speakers", "screen": "screen recording",
                "auto": "auto"}[kind]
        reset_at_shots = shots_box.isChecked()
        if switch_box.isChecked() and not vertical:
            if not self._edit(lambda: self.editor.set_sequence_settings(width=1080, height=1920, fps=project.fps)):
                return
        clip_id, mask_id = clip.id, (mask.id if mask and remove_box.isChecked() else None)
        start_local = self._playhead_ms - clip.start_ms if clip.start_ms <= self._playhead_ms < clip.end_ms else 0
        clock = start_local + clip.effect_offset_ms
        fps, smooth_ms = self.editor.project.fps, smoothing.value()
        snapshot_source = deepcopy(source)
        width, height = source.width or project.width, source.height or project.height
        if mask is not None:
            values = {name: float(effect_value(mask, name, clock)) for name in ("x", "y", "w", "h")}
            region = tracking.mask_region_to_source(self.editor.project, source, values)
        else:
            region = (0.0, 0.0, float(width), float(height))

        def finish(result):
            current = self.editor.project

            def keys_for(track, half=""):
                return tracking.reframe_keyframes(current, snapshot_source, track, start_clock_ms=clock, fps=fps,
                                                  smoothing_ms=smooth_ms, cuts=result.cuts, half=half)
            if result.mode == "two speakers":
                keys, lower = keys_for(result.tracks[0], "top"), keys_for(result.tracks[1], "bottom")
            else:
                keys, lower = keys_for(result.tracks[0]), None
            if self._edit(lambda: self.editor.reframe_clip(clip_id, keys, remove_effect_id=mask_id,
                                                           lower_values=lower)):
                moving = len(keys["x"]) > 1 or len(keys["y"]) > 1
                follows = {"speaker": "the speaker", "two speakers": "each speaker",
                           "screen recording": "the mouse and what changes"}.get(result.mode, "the subject")
                self.statusBar().showMessage(
                    "Reframed" + (f" (Auto chose: {result.mode})" if result.chosen else "")
                    + f": scale {keys['scale'][0][1]:.2f}"
                    + (f", {len(keys['x'])} position keys follow {follows}" if moving else ", fixed framing")
                    + (f", a fresh framing after {len(result.cuts)} shot change(s)" if result.cuts else "")
                    + (". The left speaker is on top, the right one below (a silent copy of the clip on a new "
                       "video track shows the lower half)" if lower is not None else "")
                    + ". Play to check; the Transform in Picture and Motion holds it; Undo restores the clip.")
        if not follow_box.isChecked() or not can_follow(kind):
            finish(tracking.ReframeTrack("fixed", [[region]], []))
            return
        revision = self.editor.revision

        def done(result):
            if revision != self.editor.revision:
                self.statusBar().showMessage("The timeline changed during tracking. Reframe again.")
                return
            finish(result)
        duration = clip.duration_ms - start_local
        title = {"subject": "Tracking the subject for the reframe", "speaker": "Finding the face for the reframe",
                 "two speakers": "Finding the two speakers for the reframe",
                 "screen recording": "Following the screen for the reframe",
                 "auto": "Looking at the clip for the reframe"}[mode]
        self._start_job(lambda cancel, progress: tracking.reframe_track(
            source.path, mode=mode, in_ms=clip.in_ms + start_local, duration_ms=duration, fps=fps, model=face_model,
            region=region, reset_at_shots=reset_at_shots, cancel_event=cancel, progress=progress), done, title,
            "tracking")

    SUBJECT_BACKGROUNDS = (
        ("Blur the background", {"background": "keep", "background_blur": 14.0, "background_dim": 0.0,
                                 "background_desaturate": 0.0}),
        ("Blur and dim the background", {"background": "keep", "background_blur": 14.0, "background_dim": 0.4,
                                         "background_desaturate": 0.0}),
        ("Black & white background", {"background": "keep", "background_blur": 0.0, "background_dim": 0.0,
                                      "background_desaturate": 1.0}),
        ("Remove the background (transparent)", {"background": "remove", "background_blur": 0.0,
                                                 "background_dim": 0.0, "background_desaturate": 0.0}),
    )

    def isolate_subject_dialog(self, clip_id: str | None = None) -> None:
        """Picture and Motion > Isolate Subject: find the person in every frame of the selected
        video clip with the downloadable person model (offline), then blur, dim or remove the
        background around them. The mask is stored with the clip and applied before its other
        effects, so Transform / Reframe / Crop move the subject and background together."""
        import subject_isolation
        clip = self.editor.project.clip(clip_id) if clip_id else self._selected_clip()
        if self.job:
            self.statusBar().showMessage("Wait for the current job before isolating the subject.")
            return
        if not clip or clip.is_group:
            self.statusBar().showMessage("Select the video clip with the person (Isolate Subject).")
            return
        project = self.editor.project
        source = project.source(clip.source_id)
        if source.media_type != "Video" or not source.has_video or not Path(source.path).is_file():
            self.statusBar().showMessage("Isolate the subject of a video clip whose media file is available.")
            return
        if not subject_isolation.available():
            self._error("Isolate Subject", "This needs the OpenCV add-on (opencv-python-headless 4.8 or newer and numpy).")
            return
        # The landscape person model serves a 16:9 clip when it is on this PC (plan v2 B6 row 2); else the
        # portrait model, as before.
        model = subject_isolation.model_for(self.data_dir, source.width, source.height)
        dialog = QDialog(self)
        dialog.setWindowTitle("Isolate Subject")
        form = QFormLayout(dialog)
        background = QComboBox()
        for label, values in self.SUBJECT_BACKGROUNDS:
            background.addItem(label, values)
        form.addRow("Background", background)
        quality = QComboBox()
        quality.addItem("Best (every frame)", 1)
        quality.addItem("Faster (every 2nd frame, the ones between blended)", 2)
        source_ms = clip.out_ms - clip.in_ms
        quality.setCurrentIndex(0 if source_ms <= 120_000 else 1)
        form.addRow("Quality", quality)
        # Plan v2 B6 row 1: the mask's size (640 px by default, 320 before) and the guided edge refinement; row 2:
        # the temporal blend's width. The dialog keeps them on itself (dialog.detail / dialog.stability).
        detail = QComboBox()
        detail.addItem("Sharp (640 px, edges refined against the picture)", 640)
        detail.addItem("Sharper (720 px, edges refined)", 720)
        detail.addItem("Fast (320 px, as before)", 320)
        detail.setCurrentIndex(max(0, detail.findData(subject_isolation.mask_size_setting())))
        form.addRow("Mask detail", detail)
        stability = QComboBox()
        stability.addItem("Normal (3 frames blended)", 0)
        stability.addItem("More (5 frames: for a flickering edge)", 1)
        stability.addItem("Most (7 frames)", 2)
        form.addRow("Edge stability", stability)
        dialog.detail, dialog.stability = detail, stability
        if source.width > source.height and model is not None and not subject_isolation.is_landscape_model(model):
            landscape_note = QLabel("The landscape person model (better on 16:9 talks) is not on this PC; the "
                                    "portrait model finds the person. docs/research/person-masks.md says how to add it.")
            landscape_note.setWordWrap(True)
            form.addRow(landscape_note)
            if len(subject_isolation.LANDSCAPE_MODEL_SHA256) == 64:
                landscape_button = QPushButton("Download Landscape Person Model (250 KB)")

                def download_landscape():
                    if self.job:
                        self.statusBar().showMessage("Wait for the current job first.")
                        return
                    dialog.reject()

                    def landscape_done(path):
                        self.statusBar().showMessage(f"Landscape person model ready ({Path(path).name}). Open Isolate "
                                                     "Subject again.")
                    self._start_job(lambda cancel, progress: subject_isolation.download_landscape_model(
                        self.data_dir, cancel_event=cancel, progress=progress), landscape_done,
                        "Downloading the landscape person model", "download")
                landscape_button.clicked.connect(download_landscape)
                form.addRow(landscape_button)
        frames = math.ceil(source_ms * float(subject_isolation.analysis_rate(project.fps, clip.speed)) / 1000)
        estimate = QLabel(f"About {max(1, round(frames * 0.05 / 60))} min for {frames} frames on this PC "
                          "(best quality); it runs in the background with progress.")
        estimate.setWordWrap(True)
        form.addRow(estimate)
        if model is None:
            download_button = QPushButton("Download Person Model (250 KB)")
            download_button.setToolTip("Fetches Google's MediaPipe selfie segmenter (Apache-2.0) once into the app's "
                                       "model folder; the video never leaves this PC.")

            def download():
                if self.job:
                    self.statusBar().showMessage("Wait for the current job first.")
                    return
                dialog.reject()

                def done(path):
                    self.statusBar().showMessage(f"Person model ready ({Path(path).name}). Open Isolate Subject again.")
                self._start_job(lambda cancel, progress: subject_isolation.download_model(
                    self.data_dir, cancel_event=cancel, progress=progress), done, "Downloading the person model", "download")
            download_button.clicked.connect(download)
            form.addRow(download_button)
        note = QLabel("The background treatment is the Subject Isolation effect afterwards: change the blur, dim or black "
                      "& white amounts, or switch to Remove and put a new background on a track below.")
        note.setWordWrap(True)
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Find the Person")
        buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(model is not None)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        self._isolate_dialog = (dialog, background, quality)
        if dialog.exec() != QDialog.DialogCode.Accepted or model is None:
            return
        values = dict(background.currentData())
        stride = int(quality.currentData())
        size, blend = int(detail.currentData()), int(stability.currentData())
        clip_id, path = clip.id, source.path
        rate = subject_isolation.analysis_rate(project.fps, clip.speed)
        in_ms, span_ms = clip.in_ms, source_ms
        revision = self.editor.revision

        def work(cancel, progress):
            record = subject_isolation.mask_record(path, in_ms=in_ms, duration_ms=span_ms, rate=rate, model=model,
                                                   stride=stride, size=size, stability=blend)
            subject_isolation.segment_clip(path, record, model=model, stride=stride, cancel_event=cancel,
                                           progress=progress, stability=blend)
            return record

        def done(record):
            if revision != self.editor.revision:
                try:
                    current = self.editor.project.clip(clip_id)
                except ValueError:
                    self.statusBar().showMessage("The clip was removed while its person mask was made.")
                    return
                if (current.in_ms, current.out_ms - current.in_ms) != (in_ms, span_ms):
                    self.statusBar().showMessage("The clip was trimmed while its person mask was made; run Isolate "
                                                 "Subject again (the frames made so far are kept).")
                    return
            if self._edit(lambda: self.editor.isolate_subject(clip_id, record, values)):
                self.timeline.set_selected(clip_id)
                self.show_inspector()
                self.statusBar().showMessage("Person isolated. Play to check; adjust the background in the Subject "
                                             "Isolation effect; one undo removes it.")
        self._start_job(work, done, "Finding the person in every frame", "tracking")

    # ------------------------------------------------------------------ plan v2 B6: Draw On, motion presets, springs, logo
    def draw_on_dialog(self, clip_id: str | None = None) -> None:
        """Picture and Motion > Draw On: the selected title, shape, line or picture clip draws itself in over time
        (plan v2 B6 row 6; command effect.draw_on, one undo). The reveal's front crosses the graphic's box in the
        chosen direction from the clip's start, eased with a motion preset."""
        from easing import MOTION_PRESETS
        clip = self.editor.project.clip(clip_id) if clip_id else self._selected_clip()
        if not clip or clip.is_group or self.editor.project.track(clip.track_id).kind != "Video":
            self.statusBar().showMessage("Select the title, shape, line or picture clip that should draw itself in.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Draw On")
        form = QFormLayout(dialog)
        direction = QComboBox()
        for label, value in (("Left to right", "left_to_right"), ("Right to left", "right_to_left"),
                             ("Top to bottom", "top_to_bottom"), ("Bottom to top", "bottom_to_top"),
                             ("Clockwise (rings, circular callouts)", "clockwise"), ("Counterclockwise", "counterclockwise"),
                             ("From the centre out", "from_centre")):
            direction.addItem(label, value)
        form.addRow("Direction", direction)
        duration = QSpinBox()
        duration.setRange(1, 600_000)
        duration.setSingleStep(100)
        duration.setSuffix(" ms")
        duration.setValue(min(800, max(1, clip.duration_ms)))
        form.addRow("Takes", duration)
        easing = QComboBox()
        for name, item in MOTION_PRESETS.items():
            easing.addItem(f"{name}: {item['words']}", name)
        easing.addItem("Ease In / Out: smooth", "Ease In / Out")
        easing.addItem("Linear: even speed", "Linear")
        easing.setCurrentIndex(max(0, easing.findData("Move")))
        form.addRow("Easing", easing)
        softness = QDoubleSpinBox()
        softness.setRange(0, 200)
        softness.setDecimals(1)
        softness.setSuffix(" px")
        softness.setValue(4.0)
        form.addRow("Front softness", softness)
        note = QLabel("The reveal runs across the graphic's box on the drawn pixels. Afterwards, keyframe Drawn in the "
                      "Draw On effect (Picture and Motion) to change its timing.")
        note.setWordWrap(True)
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Draw On")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        self._draw_on_dialog = (dialog, direction, duration, easing, softness)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        target, takes = clip.id, int(duration.value())
        if self._edit(lambda: self.editor.add_draw_on(target, takes, direction=direction.currentData(),
                                                      preset=easing.currentData(), softness=float(softness.value()))):
            self.timeline.set_selected(target)
            self.show_inspector()
            self.statusBar().showMessage(f"Draw On added: {takes / 1000:.2f} s, {direction.currentText().lower()}. "
                                         "Play to check; one undo removes it.")

    def motion_preset_dialog(self, clip_id: str | None = None) -> None:
        """Picture and Motion > Motion Preset: one value of the selected clip's Transform (added when it has none)
        moves from a start value to an end value with a named easing - Enter, Exit, Move, Back-out, the overshoot
        and plain curves - from the playhead for the preset's own length (plan v2 B6 rows 3-4; command
        keyframe.motion_preset; one undo)."""
        from easing import MOTION_PRESETS, OVERSHOOT_PRESETS, PRESETS
        clip = self.editor.project.clip(clip_id) if clip_id else self._selected_clip()
        if not clip or self.editor.project.track(clip.track_id).kind != "Video":
            self.statusBar().showMessage("Select the clip or layer group whose Transform should move with a preset.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Motion Preset")
        form = QFormLayout(dialog)
        preset = QComboBox()
        for name, item in MOTION_PRESETS.items():
            preset.addItem(f"{name}: {item['words']}", name)
        for name in (*OVERSHOOT_PRESETS, *PRESETS):
            preset.addItem(name, name)
        form.addRow("Preset", preset)
        parameters = (("Opacity", "opacity", 0.0, 1.0), ("Scale", "scale", 0.6, 1.0), ("Position X", "x", -200.0, 0.0),
                      ("Position Y", "y", 200.0, 0.0), ("Rotation", "rotation", -15.0, 0.0))
        parameter = QComboBox()
        for label, name, _first, _last in parameters:
            parameter.addItem(label, name)
        form.addRow("Value", parameter)
        start_value, end_value = QDoubleSpinBox(), QDoubleSpinBox()
        for spin in (start_value, end_value):
            spin.setDecimals(3)

        def choose(index: int) -> None:
            _label, name, first, last = parameters[index]
            low, high = EFFECT_SPECS["transform"]["ranges"][name]
            for spin, value in ((start_value, first), (end_value, last)):
                spin.setRange(low, high)
                spin.setValue(value)
        parameter.currentIndexChanged.connect(choose)
        choose(0)
        form.addRow("From", start_value)
        form.addRow("To", end_value)
        duration = QSpinBox()
        duration.setRange(0, 600_000)
        duration.setSingleStep(50)
        duration.setSuffix(" ms")
        duration.setSpecialValueText("the preset's own length")
        form.addRow("Takes", duration)
        note = QLabel("The move starts at the playhead (or at the clip's start when the playhead is before it).")
        note.setWordWrap(True)
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Animate")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        self._motion_preset_dialog = (dialog, preset, parameter, start_value, end_value, duration)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        target = clip.id
        start_ms = max(0, int(self._playhead_ms) - clip.start_ms) + clip.effect_offset_ms
        name, chosen = preset.currentData(), parameter.currentData()
        first, last = float(start_value.value()), float(end_value.value())
        length = int(duration.value()) or None
        transform = next((effect for effect in clip.effects if effect.kind == "transform"), None)

        def animate():
            with command_layer.group(self.editor, "Motion preset"):
                effect_id = transform.id if transform is not None else self.editor.add_effect(target, "transform")
                self.editor.apply_motion_preset(target, effect_id, chosen, name, first, last, start_ms, length)
        if self._edit(animate):
            self.timeline.set_selected(target)
            self.show_inspector()
            self.statusBar().showMessage(f"{parameter.currentText()} moves {first:g} -> {last:g} with '{name}' from "
                                         f"{time_text(clip.start_ms + start_ms - clip.effect_offset_ms)}. One undo.")

    def motion_personality_dialog(self, name: str | None = None) -> None:
        """Picture and Motion > Motion Personality: the selected titles and graphics move in one style - Calm,
        Energetic, Documentary, Playful, Premium or Corporate (plan v2 B6 row 12; keyframe.motion_personality;
        one undo). ``name`` (tests) skips the question."""
        from easing import MOTION_PERSONALITIES
        project = self.editor.project
        ids = [ident for ident in self._selected_clip_ids()
               if project.track(project.clip(ident).track_id).kind == "Video" and not project.clip(ident).is_group]
        if not ids:
            self.statusBar().showMessage("Select the titles or graphics that should move in one style.")
            return
        if name is None:
            choices = [f"{key}: {item['words']}" for key, item in MOTION_PERSONALITIES.items()]
            chosen, accepted = QInputDialog.getItem(self, "Motion Personality",
                                                    f"How should the {len(ids)} selected clip(s) move?", choices, 0,
                                                    False)
            if not accepted:
                return
            name = chosen.split(":", 1)[0]
        result = []
        if self._edit(lambda: result.append(self.editor.apply_motion_personality(ids, name))):
            self.statusBar().showMessage(f"'{result[0]['personality']}' motion on {result[0]['clips']} clip(s), "
                                         f"{result[0]['keys']} keys. Play to see it; one undo.")

    def cue_on_word_dialog(self, word: str | None = None) -> None:
        """Picture and Motion > Cue on Word: the selected title or callout starts when a word is spoken - its next
        time after the playhead, else its first time (plan v2 B6 row 12; clip.cue_on_word; one undo). ``word``
        (tests) skips the question."""
        import motion_templates
        clip = self._selected_clip()
        if not clip:
            return
        if word is None:
            word, accepted = QInputDialog.getText(self, "Cue on Word", "Start the selected clip when this word (or "
                                                  "these words) is spoken, next after the playhead:")
            if not accepted:
                return
        word = word.strip()
        if not word:
            return
        after = int(self._playhead_ms) if motion_templates.word_times(self.editor.project, word,
                                                                       int(self._playhead_ms)) else 0
        result = []
        if self._edit(lambda: result.append(self.editor.cue_on_word(clip.id, word, after_ms=after))):
            self.statusBar().showMessage(f"The clip now starts at {time_text(result[0])}, when '{word}' is spoken. "
                                         "One undo.")

    def cut_out_picture_subject(self) -> None:
        """Picture and Motion > Cut Out Picture Subject: the selected picture's person (the person model, when
        this PC has it) or main object (no model) as a transparent PNG, made once in the app's cut-out folder and
        added to the Media Bin (plan v2 B6 row 11; subject_isolation.cut_out_still)."""
        import subject_isolation
        clip = self._selected_clip()
        if not clip:
            return
        if self.job:
            self.statusBar().showMessage("Wait for the current job before cutting out a picture.")
            return
        source = self.editor.project.source(clip.source_id)
        if source.media_type != "Image" or not Path(source.path).is_file():
            self.statusBar().showMessage("Select a picture (photo) clip whose file is on this PC.")
            return
        if not subject_isolation.available():
            self._error("Cut Out Picture Subject", "This needs the OpenCV add-on (opencv-python-headless and numpy).")
            return
        model = subject_isolation.model_available(self.data_dir) or Path(self.data_dir) / "models" / "none.tflite"
        folder = Path(self.data_dir) / "cutouts"

        def add(result, tries=0):
            if self.job is not None and tries < 400:   # The job is still finishing: import right after it.
                QTimer.singleShot(25, lambda: add(result, tries + 1))
                return
            self.import_files([Path(result["path"])])
            how = "the person" if result["method"] == "person" else "the main object"
            self.statusBar().showMessage(f"Cut out {how} of {source.name} as a transparent PNG"
                                         + (" (made before)" if result["cached"] else "") + "; it is in the Media Bin.")

        def done(result):
            QTimer.singleShot(0, lambda: add(result))
        self._start_job(lambda cancel, progress: subject_isolation.cut_out_still(source.path, folder, model=model),
                        done, "Cutting out the picture's subject", "cutout")

    def spring_dialog(self, clip_id: str | None = None) -> None:
        """Picture and Motion > Spring Motion: one value of the selected clip's Transform (added when it has none)
        springs from a start value to an end value - stiffness pulls to the target, damping takes the bounce
        away, mass slows it - one key per frame from the playhead until it settles (plan v2 B6 row 4; command
        keyframe.spring; one undo)."""
        from easing import SPRING_PRESETS
        clip = self.editor.project.clip(clip_id) if clip_id else self._selected_clip()
        if not clip or self.editor.project.track(clip.track_id).kind != "Video":
            self.statusBar().showMessage("Select the clip or layer group whose Transform should spring.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Spring Motion")
        form = QFormLayout(dialog)
        parameters = (("Scale", "scale", 0.6, 1.0), ("Opacity", "opacity", 0.0, 1.0), ("Position X", "x", -200.0, 0.0),
                      ("Position Y", "y", 200.0, 0.0), ("Rotation", "rotation", -15.0, 0.0))
        parameter = QComboBox()
        for label, name, _first, _last in parameters:
            parameter.addItem(label, name)
        form.addRow("Value", parameter)
        start_value, end_value = QDoubleSpinBox(), QDoubleSpinBox()
        for spin in (start_value, end_value):
            spin.setDecimals(3)

        def choose(index: int) -> None:
            _label, name, first, last = parameters[index]
            low, high = EFFECT_SPECS["transform"]["ranges"][name]
            for spin, value in ((start_value, first), (end_value, last)):
                spin.setRange(low, high)
                spin.setValue(value)
        parameter.currentIndexChanged.connect(choose)
        choose(0)
        form.addRow("From", start_value)
        form.addRow("To", end_value)
        preset = QComboBox()
        for name in SPRING_PRESETS:
            preset.addItem(name, name)
        form.addRow("Spring", preset)
        stiffness, damping, mass = QDoubleSpinBox(), QDoubleSpinBox(), QDoubleSpinBox()
        stiffness.setRange(1, 10_000)
        damping.setRange(0, 1000)
        mass.setRange(0.01, 100)
        mass.setDecimals(2)

        def choose_spring(index: int) -> None:
            values = SPRING_PRESETS[preset.itemData(index)]
            for spin, value in zip((stiffness, damping, mass), values):
                spin.setValue(value)
        preset.currentIndexChanged.connect(choose_spring)
        choose_spring(0)
        form.addRow("Stiffness (pull to the target)", stiffness)
        form.addRow("Damping (less bounce)", damping)
        form.addRow("Mass (slower)", mass)
        note = QLabel("The spring starts at the playhead (or at the clip's start) and keys every frame until it settles.")
        note.setWordWrap(True)
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Spring")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        self._spring_dialog = (dialog, parameter, start_value, end_value, preset, stiffness, damping, mass)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        target = clip.id
        start_ms = max(0, int(self._playhead_ms) - clip.start_ms) + clip.effect_offset_ms
        chosen = parameter.currentData()
        first, last = float(start_value.value()), float(end_value.value())
        k, c, m = float(stiffness.value()), float(damping.value()), float(mass.value())
        transform = next((effect for effect in clip.effects if effect.kind == "transform"), None)
        made = []

        def spring():
            with command_layer.group(self.editor, "Spring motion"):
                effect_id = transform.id if transform is not None else self.editor.add_effect(target, "transform")
                made.append(self.editor.apply_spring(target, effect_id, chosen, first, last, start_ms, k, c, m))
        if self._edit(spring):
            self.timeline.set_selected(target)
            self.show_inspector()
            self.statusBar().showMessage(f"{parameter.currentText()} springs {first:g} -> {last:g} over {made[0]} frames. "
                                         "One undo.")

    def remove_logo_dialog(self, clip_id: str | None = None) -> None:
        """Picture and Motion > Remove Static Logo: a Remove Static Logo effect over a rectangle (fractions of the
        frame) on the selected picture clip; FFmpeg's delogo fills it from the pixels around it (plan v2 B6 row 13;
        command effect.apply_preset; one undo). Tick "show" to see the rectangle while placing it."""
        clip = self.editor.project.clip(clip_id) if clip_id else self._selected_clip()
        if not clip or clip.is_group or self.editor.project.track(clip.track_id).kind != "Video":
            self.statusBar().showMessage("Select the picture clip whose still logo or watermark should go.")
            return
        defaults = EFFECT_SPECS["remove_logo"]["defaults"]
        dialog = QDialog(self)
        dialog.setWindowTitle("Remove Static Logo")
        form = QFormLayout(dialog)
        spins = {}
        for name, label in (("x", "Left (0 = left edge, 1 = right edge)"), ("y", "Top (0 = top, 1 = bottom)"),
                            ("w", "Width (share of the frame)"), ("h", "Height (share of the frame)")):
            spin = QDoubleSpinBox()
            spin.setRange(0.0, 1.0)
            spin.setDecimals(3)
            spin.setSingleStep(0.01)
            spin.setValue(float(defaults[name]))
            spins[name] = spin
            form.addRow(label, spin)
        show = QCheckBox("Show the rectangle (to place it; untick when it sits on the logo)")
        form.addRow(show)
        note = QLabel("Works for a logo that stays still. Fine-tune the rectangle in the effect afterwards "
                      "(Picture and Motion).")
        note.setWordWrap(True)
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Remove the Logo")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        self._remove_logo_dialog = (dialog, spins, show)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        target = clip.id
        params = {name: round(float(spin.value()), 4) for name, spin in spins.items()}
        params["w"], params["h"] = max(0.001, params["w"]), max(0.001, params["h"])
        params["show"] = bool(show.isChecked())
        if self._edit(lambda: self.editor.apply_effect_preset(target, "remove_logo", params, {})):
            self.timeline.set_selected(target)
            self.show_inspector()
            self.statusBar().showMessage("Remove Static Logo added. Play to check; move the rectangle in the effect; "
                                         "one undo removes it.")

    def generate_broll_picture(self) -> None:
        """Picture and Motion > Generate B-roll Picture... (generate_dialog.py): the gate and the price as the owner
        types, Gemini on a worker, the result placed at the playhead through media.generate in ONE undo."""
        from generate_dialog import open_for_window
        open_for_window(self)

    def remove_masked_object(self, clip_id: str | None = None, box: list | None = None) -> None:
        """Picture and Motion > Remove Masked Object (plan v2 Phase C, clean_plate.py): the selected clip's object
        mask is removed by a clean plate from the other frames (inpaint where none shows it), rendered as new media
        in the background (progress, Cancel); the clip switches to it in ONE undo (command clip.remove_object). A
        picture clip asks for a box (``box``, tests: [x, y, w, h] fractions)."""
        import clean_plate
        project = self.editor.project
        clip = project.clip(clip_id) if clip_id else self._selected_clip()
        if self.job:
            self.statusBar().showMessage("Wait for the current job before removing an object.")
            return
        if not clip or clip.is_group:
            self.statusBar().showMessage("Select the clip with the object (Remove Masked Object).")
            return
        source = project.source(clip.source_id)
        if source.media_type not in ("Video", "Image") or not Path(source.path).is_file():
            self.statusBar().showMessage("Remove an object from a video or picture clip whose file is available.")
            return
        if not clean_plate.available():
            self._error("Remove Masked Object", "This needs the OpenCV add-on (opencv-python-headless and numpy).")
            return
        still = source.media_type == "Image"
        if not still and not clip.subject_mask:
            self.statusBar().showMessage("Mask the object first: Picture and Motion > Mask an Object...")
            return
        if still and box is None:
            text, accepted = QInputDialog.getText(
                self, "Remove Masked Object", "The area to remove as x, y, width, height (fractions of the picture, "
                "0 to 1), for example 0.7, 0.05, 0.2, 0.1:")
            if not accepted:
                return
            try:
                box = [float(part) for part in text.replace(";", ",").split(",")]
            except ValueError:
                self.statusBar().showMessage("Write four numbers between 0 and 1, separated by commas.")
                return
        folder = Path(source.path).parent  # The new file goes next to the source media ...
        if not os.access(folder, os.W_OK):
            folder = self.data_dir / "clean plates"  # ... or into Cutroom's data folder when that is read-only.
        snapshot = Project.from_dict(project.to_dict())
        clip_id, revision, path = clip.id, self.editor.revision, source.path

        def work(cancel, progress):
            if still:
                return clean_plate.remove_object_image(path, folder, box=box)
            return clean_plate.remove_object_media(snapshot, clip_id, folder, cancel_event=cancel, progress=progress)

        def done(report):
            made = report["path"]
            if revision != self.editor.revision:
                self.statusBar().showMessage(f"The clean media is saved ({made.name}) but the timeline changed; "
                                             "import it manually.")
                return
            try:
                new_source = probe_media(made)
            except MediaError as error:
                self._error("Remove Masked Object", str(error))
                return
            if self._edit(lambda: self.editor.remove_object(clip_id, new_source=new_source)):
                self.statusBar().showMessage(f"Object removed: the clip now plays {made.name}. {report['text']} "
                                             "The original stays in the Media Bin; one undo switches back.")
        self._start_job(work, done, "Removing the object", "clean_plate")

    def mask_object_dialog(self, clip_id: str | None = None, *, add_point: bool = False, seed=None) -> None:
        """Picture and Motion > Mask an Object (plan v2 Phase C, object_mask.py): choose what to do with the object,
        then click it (or drag a box around it) on the Program monitor at the playhead; it is masked and followed
        through the clip in the background (progress, Cancel) and the mask and its effect arrive in ONE undo (command
        mask.object). ``add_point``: Add a Point to the Object Mask - the click at the playhead starts the mask again
        from there on (the earlier seeds are kept). ``seed`` (tests): the click as ("point", x, y) or ("box", x, y, w,
        h) in canvas fractions, instead of waiting for one."""
        import object_mask
        import subject_isolation
        import tracking
        project = self.editor.project
        clip = project.clip(clip_id) if clip_id else self._selected_clip()
        if self.job:
            self.statusBar().showMessage("Wait for the current job before masking an object.")
            return
        if not clip or clip.is_group:
            self.statusBar().showMessage("Select the video clip with the object (Mask an Object).")
            return
        source = project.source(clip.source_id)
        if source.media_type != "Video" or not source.has_video or not Path(source.path).is_file():
            self.statusBar().showMessage("Mask an object in a video clip whose media file is available.")
            return
        if not object_mask.available():
            self._error("Mask an Object", "This needs the OpenCV add-on (opencv-python-headless and numpy).")
            return
        if self._mode != "timeline" or not clip.start_ms <= self._playhead_ms < clip.end_ms:
            self.statusBar().showMessage("Place the playhead inside the clip so its frame is on the Program monitor, "
                                         "then mask the object.")
            return
        known = object_mask.meta(clip.subject_mask) if clip.subject_mask else {}
        if add_point:
            if not known:
                self.statusBar().showMessage("This clip has no object mask yet: use Mask an Object first.")
                return
            seeds, every_n = list(known["seeds"]), int(known.get("every_n", object_mask.EVERY_N))
            kind = next((e.kind for e in clip.effects if e.kind in object_mask.EFFECT_KINDS), "blur_object")
        else:
            dialog = QDialog(self)
            dialog.setWindowTitle("Mask an Object")
            form = QFormLayout(dialog)
            effect = QComboBox()
            effect.addItem("Blur the object (a face, a number plate)", "blur_object")
            effect.addItem("Recolour the object", "recolour_object")
            effect.addItem("Keep the object, blur or remove what is around it", "subject")
            form.addRow("Then", effect)
            keys = QComboBox()
            for count in object_mask.EVERY_N_CHOICES:
                keys.addItem(f"Cut it out again every {count} frames" if count > 1 else "Cut it out on every frame",
                             count)
            keys.setCurrentIndex(object_mask.EVERY_N_CHOICES.index(object_mask.EVERY_N))
            form.addRow("Key frames", keys)
            note = QLabel("After OK, click the object on the Program monitor, or drag a box around it. It is "
                          "followed through the whole clip without a model; where it is lost the status bar says "
                          "where to add a point.")
            note.setWordWrap(True)
            form.addRow(note)
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Click the Object")
            buttons.accepted.connect(dialog.accept)
            buttons.rejected.connect(dialog.reject)
            form.addRow(buttons)
            self._object_mask_dialog = dialog
            if seed is None and dialog.exec() != QDialog.DialogCode.Accepted:
                return
            seeds, every_n, kind = [], int(keys.currentData()), str(effect.currentData())
        clip_id, path, in_ms, span_ms = clip.id, source.path, clip.in_ms, clip.out_ms - clip.in_ms
        speed, start_ms = float(clip.speed), clip.start_ms
        time_ms = max(0, round((self._playhead_ms - clip.start_ms) * speed))
        rate = subject_isolation.analysis_rate(project.fps, clip.speed)
        left, top, scale = tracking.fitted_rect(project, source)
        width, height = source.width or project.width, source.height or project.height

        def to_picture(x, y):
            return (x * project.width - left) / scale / width, (y * project.height - top) / scale / height

        def picked(click):
            if click[0] == "point":
                x, y = to_picture(click[1], click[2])
                if not (0 <= x <= 1 and 0 <= y <= 1):
                    self.statusBar().showMessage("Click inside the clip's picture.")
                    return
                new_seed = {"time_ms": time_ms, "point": [x, y]}
            else:
                x0, y0 = to_picture(click[1], click[2])
                x1, y1 = to_picture(click[1] + click[3], click[2] + click[4])
                x0, y0, x1, y1 = max(0.0, x0), max(0.0, y0), min(1.0, x1), min(1.0, y1)
                if x1 - x0 < 0.005 or y1 - y0 < 0.005:
                    self.statusBar().showMessage("Drag the box over the clip's picture.")
                    return
                new_seed = {"time_ms": time_ms, "box": [x0, y0, x1 - x0, y1 - y0]}
            all_seeds = seeds + [new_seed]
            revision = self.editor.revision

            def work(cancel, progress):
                return object_mask.track_object(path, in_ms=in_ms, duration_ms=span_ms, rate=rate, seeds=all_seeds,
                                                every_n=every_n, cancel_event=cancel, progress=progress,
                                                whole_person=kind == "subject")  # A person: the person mask.

            def done(result):
                if revision != self.editor.revision:
                    try:
                        current = self.editor.project.clip(clip_id)
                    except ValueError:
                        self.statusBar().showMessage("The clip was removed while its object was followed.")
                        return
                    if (current.in_ms, current.out_ms - current.in_ms) != (in_ms, span_ms):
                        self.statusBar().showMessage("The clip was trimmed while its object was followed; mask it "
                                                     "again.")
                        return
                if self._edit(lambda: self.editor.mask_object(clip_id, record=result["record"], effect=kind)):
                    self.timeline.set_selected(clip_id)
                    lost = [object_mask.lost_warning(start_ms + ms / speed) for ms in result["lost_ms"]]
                    self.statusBar().showMessage(" ".join(lost) if lost else
                                                 "Object masked and followed through the clip. Play to check; one "
                                                 "undo removes it.")
            self._start_job(work, done, "Following the object through the clip", "tracking")

        if seed is not None:
            picked(seed)
        elif not self.preview.canvas.start_seed_pick(picked):
            self.statusBar().showMessage("Wait for the paused frame to appear on the monitor, then try again.")
        else:
            self.statusBar().showMessage("Click the object on the Program monitor, or drag a box around it (Esc "
                                         "cancels).")

    def put_title_behind_speaker(self, clip_id: str | None = None) -> None:
        """Picture and Motion > Put Behind the Speaker (also the title's right-click menu): the selected title goes
        behind the person of the video clip under it (text_behind.py, command title.behind_subject, one undo). The
        speaker's clip needs its person mask: when it has none and the person model is on this PC, the mask is made
        first in a job; without the model it says so and changes nothing. Afterwards the status bar says how much
        of the title the person covers (a warning when it is too much)."""
        import subject_isolation
        import text_behind
        title = self.editor.project.clip(clip_id) if clip_id else self._selected_clip()
        if not title:
            return
        if self.job:
            self.statusBar().showMessage("Wait for the current job before putting a title behind the speaker.")
            return
        project = self.editor.project
        try:
            speaker = text_behind.speaker_under(project, title)
        except ValueError as error:
            self.statusBar().showMessage(str(error))
            return
        if speaker is None:
            self.statusBar().showMessage("No video clip plays under this title. Put the title on a track above the "
                                         "speaker's clip, at the same time, then try again.")
            return
        title_id, speaker_id = title.id, speaker.id

        def finish(record=None):
            created: list[str] = []
            if self._edit(lambda: created.append(
                    self.editor.put_title_behind_subject(title_id, speaker_id, record=record))):
                self.timeline.set_selected(created[0])
                check = text_behind.coverage(self.editor.project, created[0], title_id)
                self.statusBar().showMessage(f"Title put behind the speaker (one undo). {check['words']}")
        if speaker.subject_mask:
            finish()
            return
        source = project.source(speaker.source_id)
        model = subject_isolation.model_available(self.data_dir) if subject_isolation.available() else None
        if model is None or not Path(source.path).is_file():
            self._error("Put Behind the Speaker",
                        "The speaker's clip has no person mask yet, and the person model is not on this PC (or the "
                        "clip's media file is missing). Open Picture and Motion > Isolate Subject, press Download "
                        "Person Model (250 KB), run it on the speaker's clip, then try again. Nothing was changed.")
            return
        path, in_ms, span_ms = source.path, speaker.in_ms, speaker.out_ms - speaker.in_ms
        rate = subject_isolation.analysis_rate(project.fps, speaker.speed)
        stride = 1 if span_ms <= 120_000 else 2

        def work(cancel, progress):
            record = subject_isolation.mask_record(path, in_ms=in_ms, duration_ms=span_ms, rate=rate, model=model,
                                                   stride=stride)
            subject_isolation.segment_clip(path, record, model=model, stride=stride, cancel_event=cancel,
                                           progress=progress)
            return record
        self._start_job(work, finish, "Finding the speaker in every frame", "tracking")

    def retime_caption_words(self, caption_ids=None, script: str = "") -> None:
        """Editing Tools > Re-time Caption Words, the Captions panel's Re-time Words (``caption_ids``: one caption)
        and its Import Script... (``script``): exact word times measured from the recording under each caption -
        its transcript words and its sound, refined by the alignment model when the owner installed one
        (forced_aligner.align_in_media) - then caption.retime_words per caption as one undo step, or, for a
        script, captions with those times on a new Captions track (one undo). With ONNX Runtime and no model yet,
        the model is offered once per session; it is downloaded only on Yes and checked against its SHA-256."""
        import forced_aligner
        if self.job:
            self.statusBar().showMessage("Wait for the current job before timing words.")
            return
        project = self.editor.project
        tasks, lines = [], []
        if script:
            clip = self._selected_clip()
            if not clip:
                return
            source = project.source(clip.source_id)
            if clip.is_group or source.media_type not in ("Video", "Audio") or not source.has_audio:
                self.statusBar().showMessage("Select the recording the script was read from (a video or sound clip "
                                             "with sound), then Import Script again.")
                return
            lines = forced_aligner.script_lines(script)
            words = [word for line in lines for word in line]
            if not words:
                return
            start, end = clip.in_ms, clip.out_ms
            tasks.append((clip, None, words, start, end, forced_aligner.heard_in(source.transcript_words, start, end)))
        else:
            from captions_panel import is_caption_clip
            ids = [clip_id for clip_id in (caption_ids or self._selected_clip_ids())
                   if is_caption_clip(project, clip_id)]
            if not ids and self.captions_panel.current_caption():
                ids = [self.captions_panel.current_caption()]
            if not ids:
                self.statusBar().showMessage("Select a caption on the timeline, or open one in the Captions panel, "
                                             "then Re-time Caption Words.")
                return
            for clip_id in ids:
                caption = project.clip(clip_id)
                recording = forced_aligner.recording_under(project, caption)
                if recording is None:
                    self.statusBar().showMessage("No recording with sound lies under that caption on the timeline, "
                                                 "so its words cannot be timed.")
                    return
                source = project.source(recording.source_id)
                words = project.source(caption.source_id).graphic.text.split()
                if not words:
                    continue
                start, end = forced_aligner.media_range(recording, caption.start_ms, caption.end_ms)
                tasks.append((recording, caption, words, start, end,
                              forced_aligner.heard_in(source.transcript_words, start, end)))
            if not tasks:
                self.statusBar().showMessage("The caption has no words to time.")
                return
        model_key = None
        if forced_aligner.installed_model(self.data_dir) is None and not getattr(self, "_aligner_offered", False):
            import onnx_runtime
            if onnx_runtime.available():
                self._aligner_offered = True  # Asked once per session; the DTW engine works without a model.
                answer = QMessageBox.question(self, "Download the alignment model?",
                                              forced_aligner.agreement_text(),
                                              QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                              QMessageBox.StandardButton.No)
                if answer == QMessageBox.StandardButton.Yes:
                    model_key = forced_aligner.DEFAULT_MODEL
        revision = self.editor.revision
        paths = {recording.id: project.source(recording.source_id).path for recording, *_rest in tasks}
        data_dir = self.data_dir

        def work(cancel, progress):
            if model_key:
                forced_aligner.download_model(model_key, data_dir, agreed=True, cancel_event=cancel,
                                              progress=lambda _name, done, total: progress(min(9, done * 9 // max(1, total))))
            results = []
            for index, (recording, _caption, words, start, end, heard) in enumerate(tasks):
                results.append(forced_aligner.align_in_media(
                    paths[recording.id], words, heard, start_ms=start, end_ms=end, data_dir=data_dir,
                    cancel_event=cancel,
                    progress=lambda value, index=index: progress(10 + (index * 100 + value) * 90 // (100 * len(tasks)))))
            return results

        def done(results):
            if revision != self.editor.revision:
                self.statusBar().showMessage("The timeline changed while the words were timed; run it again.")
                return
            engines = {"ctc": "the alignment model", "dtw": "the transcript and the sound",
                       "letters": "the caption's time only (no transcript and no usable sound)"}
            used = engines[max((used for _times, used in results), key=lambda name: list(engines).index(name))]
            if script:
                from motion_templates import default_caption
                clip = tasks[0][0]
                cues = forced_aligner.script_cues(lines, results[0][0], clip, self.editor.project.fps)
                payload = self.brand_kit.caption_payload(default_caption(self.editor.project))
                created = []
                if self._edit(lambda: created.append(self.editor.insert_caption_template(payload, cues))):
                    count = len(created[0]) if created and created[0] is not None else len(cues)
                    self.statusBar().showMessage(f"{count} captions made from the script, their words timed by "
                                                 f"{used}. One undo removes them all.")
                return
            commands = [("caption.retime_words", {"clip_id": recording.id, "caption_id": caption.id, "words": times})
                        for (recording, caption, *_rest), (times, _used) in zip(tasks, results)]
            self._run_panel_commands("Re-time words", commands)
            self.statusBar().showMessage(f"{len(commands)} caption{'s' if len(commands) != 1 else ''} re-timed by "
                                         f"{used}. One undo puts the old times back.")
        self._start_job(work, done, "Timing the words from the sound", "align")

    def quran_captions_dialog(self) -> None:
        """Editing Tools > Quran Verse Captions...: find the recited verses in the selected clip and show them with the
        verified text, its reference and the Kanzul Iman line; uncertain ones become markers to check, and every
        recited range is protected (quran_dialog.py; decisions X3, X4). One undo."""
        clip = self._selected_clip()
        if not clip:
            return
        source = self.editor.project.source(clip.source_id)
        if clip.is_group or source.media_type not in ("Video", "Audio") or not source.has_audio:
            self.statusBar().showMessage("Select the clip of the recitation (a video or sound clip with sound).")
            return
        if self.job:
            self.statusBar().showMessage("Wait for the current job before looking for Quran verses.")
            return
        from quran_dialog import QuranCaptionsDialog
        try:
            dialog = QuranCaptionsDialog(self, self.editor, clip.id, self.data_dir, apply=self._edit)
        except ValueError as error:  # The shipped Quran text is missing or changed: it is never used then.
            self._error("Quran Verse Captions", str(error))
            return
        self._quran_dialog = dialog
        dialog.exec()

    def auto_captions_dialog(self) -> None:
        """Editing Tools > Auto Captions: one step from a talking clip to styled, word-highlighted
        captions - transcribes offline with word timings when the media has no transcript yet,
        then creates caption clips whose words light up as spoken."""
        clip = self._selected_clip()
        if self.job:
            self.statusBar().showMessage("Wait for the current job before making captions.")
            return
        if not clip or clip.is_group:
            self.statusBar().showMessage("Select the talking clip to caption (Ctrl+Shift+C).")
            return
        source = self.editor.project.source(clip.source_id)
        if not source.has_audio or source.media_type == "Graphic":
            self.statusBar().showMessage("Select a clip with speech to caption.")
            return
        import transcription
        needs_transcript = not source.transcript
        dialog = QDialog(self)
        dialog.setWindowTitle("Auto Captions")
        form = QFormLayout(dialog)
        model_combo, language_combo = QComboBox(), QComboBox()
        if needs_transcript:
            if not transcription.has_whisper_filter():
                self._error("Auto Captions", "This FFmpeg has no whisper filter. Install the FFmpeg 'full' build "
                            "(gyan.dev) or the shipped one, then restart Cutroom Local.")
                return
            for path in transcription.available_models(self.data_dir):
                model_combo.addItem(f"{path.name} ({path.stat().st_size // 1_000_000} MB)", str(path))
            if not model_combo.count():
                self.statusBar().showMessage("Download a speech model first: Sequence > Transcribe Media Offline > Download Model.")
                return
            for code, label in transcription.LANGUAGES.items():
                language_combo.addItem(label, code)
            form.addRow("Model", model_combo)
            form.addRow("Language", language_combo)
        else:
            form.addRow(QLabel(f"Using the transcript already on {source.name}"
                               + (" (with word timings)" if source.transcript_words else " (words shared evenly per line)")))
        colour_combo = QComboBox()
        for label, value in self.HIGHLIGHT_CHOICES:
            colour_combo.addItem(label, value)
        colour_combo.setToolTip("The colour each word takes while it is spoken; the caption's other words keep the style's colour.")
        form.addRow("Spoken word", colour_combo)
        from graphic_panel import HIGHLIGHT_ANIMATION_LABELS
        animation_combo = QComboBox()
        for label, value in HIGHLIGHT_ANIMATION_LABELS:
            animation_combo.addItem(label, value)
        animation_combo.setCurrentIndex(1)  # Pop: the Shorts caption look.
        animation_combo.setToolTip("How the spoken word moves: pop (grows and settles), bounce (rises and settles) "
                                   "or grow (stays larger). Colour only keeps the words still.")
        form.addRow("Word animation", animation_combo)
        self._auto_captions_animation = animation_combo
        note = QLabel("Captions land on a new Captions track as editable text (Text / Shape panel). Pick a caption style "
                      "first with Presets > Caption Template if you saved one; the default caption style is used otherwise.")
        note.setWordWrap(True)
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Make Captions")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        self._auto_captions_dialog = (dialog, model_combo, language_combo, colour_combo)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        colour = colour_combo.currentData() or ""
        animation = (animation_combo.currentData() or "") if colour else ""
        clip_id, source_id, path = clip.id, source.id, source.path
        if not needs_transcript:
            self._build_auto_captions(clip_id, colour, animation)
            return
        model, language = model_combo.currentData(), language_combo.currentData()
        revision = self.editor.revision

        def work(cancel, progress):
            words = transcription.transcribe(path, model, language=language, cancel_event=cancel, progress=progress, max_len=1)
            return transcription.group_words(words), words

        def done(result):
            cues, words = result
            if revision != self.editor.revision:
                self.statusBar().showMessage("The timeline changed while transcribing; run Auto Captions again.")
                return
            lost = [(source_id, Path(path).name, entry) for entry in getattr(words, "left_out", None) or []]
            if not cues:
                self.statusBar().showMessage(f"No speech was found in {Path(path).name}.")
            else:
                cues, words, _note = self.vidu.spell_transcript(cues, words)  # Names as the owner taught Vidu.
                if self._edit(lambda: self.editor.set_source_transcript(source_id, cues, words)):
                    self._build_auto_captions(clip_id, colour, animation)
            if lost:
                self._show_left_out_lines(lost)  # Lines whisper seemed to invent: listed, never silently lost.
        self._start_job(work, done, "Transcribing for captions (whisper)", "transcribe")

    def _build_auto_captions(self, clip_id: str, colour: str, animation: str = "") -> None:
        """Caption clips from the clip's transcript with word windows, the highlight colour and
        the spoken-word animation (pop / bounce / grow)."""
        from pause_cleanup import transcript_lines, transcript_word_lines
        try:
            lines = transcript_lines(self.editor.project, clip_id)
        except ValueError as error:
            self.statusBar().showMessage(str(error))
            return
        from motion_templates import default_caption
        saved = self.presets.list_presets("caption")
        preset = self._choose_motion_template("caption", "Caption Template") if saved else None
        if saved and preset is None:
            return
        payload = deepcopy(preset.payload if preset else
                           self.brand_kit.caption_payload(default_caption(self.editor.project)))
        payload["graphic"]["highlight_color"] = colour
        payload["graphic"]["highlight_animation"] = animation if colour else ""
        payload["graphic"]["word_times"] = []
        words = transcript_word_lines(self.editor.project, clip_id)
        from subtitles import tidy_caption_timing  # Readable timing: minimum and reading time, 2-frame gaps.
        cues = tidy_caption_timing([(start, end, text, [w for w in words if start <= w[0] < end])
                                    for start, end, text in lines], self.editor.project.fps)
        created = []
        if self._edit(lambda: created.append(self.editor.insert_caption_template(payload, cues))):
            count = len(created[0]) if created and created[0] is not None else len(cues)
            self.statusBar().showMessage(
                f"{count} captions created on a Captions track" + (f", words light up in {colour}" if colour else "")
                + ". Play to check; edit any caption in Text / Shape; one undo removes them all.")

    def speech_cleanup_dialog(self) -> None:
        """Editing Tools > Clean Up Speech: fillers, repeated takes and noise bursts in the selected
        clip are listed for review (whisper word timings + loudness); only ticked ones are removed."""
        clip = self._selected_clip()
        if self.job:
            self.statusBar().showMessage("Wait for the current job before cleaning up speech.")
            return
        if not clip:
            self.statusBar().showMessage("Select a talking clip with sound to clean up.")
            return
        import transcription
        models = transcription.available_models(self.data_dir)
        if not models:
            self.statusBar().showMessage("Download a speech model first: Sequence > Transcribe Media Offline (Whisper)...")
            return
        if not transcription.has_whisper_filter():
            self._error("Clean Up Speech", "This FFmpeg has no whisper filter. Install the FFmpeg 'full' build and restart.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Clean Up Speech (review first)")
        dialog.setMinimumWidth(480)
        form = QFormLayout(dialog)
        model_combo = QComboBox()
        for path in models:
            model_combo.addItem(f"{path.name} ({path.stat().st_size // 1_000_000} MB)", str(path))
        form.addRow("Model", model_combo)
        language_combo = QComboBox()
        for code, label in transcription.LANGUAGES.items():
            language_combo.addItem(label, code)
        form.addRow("Language", language_combo)
        extra_edit = QLineEdit()
        extra_edit.setPlaceholderText("basically, you know, یعنی")
        form.addRow("Extra filler words", extra_edit)
        note = QLabel("Finds filler words, immediate restarts (\"I want to, I want to say\") and loud moments with no "
                      "speech (coughs, bangs). Nothing is removed until you tick it in the list that follows.")
        note.setWordWrap(True)
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Find")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        self._cleanup_options_dialog = (dialog, model_combo, language_combo, extra_edit)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        model, language = model_combo.currentData(), language_combo.currentData()
        extra = [word.strip() for word in extra_edit.text().split(",") if word.strip()]
        snapshot = Project.from_dict(self.editor.project.to_dict())
        clip_id, revision = clip.id, self.editor.revision
        from speech_cleanup import find_candidates
        self._start_job(lambda cancel, progress: find_candidates(snapshot, clip_id, model, language=language,
                                                                 extra_fillers=extra, cancel_event=cancel, progress=progress),
                        lambda candidates: self._review_cleanup(candidates, revision),
                        "Finding fillers, repeats and noise", "cleanup")

    def _review_cleanup(self, candidates, revision) -> None:
        if revision != self.editor.revision:
            self.statusBar().showMessage("The timeline changed during the analysis. Run Clean Up Speech again.")
            return
        if not candidates:
            self.statusBar().showMessage("Nothing to clean up was found in the selected clip.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Clean Up Speech (review)")
        dialog.resize(640, 440)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Ticked ranges are removed from every unlocked track and the gaps closed. Fillers and "
                                "restarts start ticked; noise bursts and fillers heard with no word start unticked "
                                "(listen first). One undo restores all."))
        listing = QListWidget()
        import speech_cleanup
        for start, end, kind, text in candidates:
            item = QListWidgetItem(f"{time_text(start)}  {speech_cleanup.KIND_LABELS.get(kind, kind)}: "
                                   f"{text or '(no words)'}   ({(end - start) / 1000:.2f} s)")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if speech_cleanup.STARTS_TICKED.get(kind, False)
                               else Qt.CheckState.Unchecked)
            item.setData(Qt.ItemDataRole.UserRole, (start, end))
            listing.addItem(item)
        listing.itemDoubleClicked.connect(lambda item: self._seek_timeline(item.data(Qt.ItemDataRole.UserRole)[0]))
        layout.addWidget(listing)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Remove ticked")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        self._cleanup_dialog = (dialog, listing)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self.statusBar().showMessage("Nothing was changed.")
            return
        chosen = sorted(listing.item(i).data(Qt.ItemDataRole.UserRole) for i in range(listing.count())
                        if listing.item(i).checkState() == Qt.CheckState.Checked)
        if not chosen:
            self.statusBar().showMessage("Nothing ticked. Nothing was changed.")
            return
        merged = []
        for start, end in chosen:
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        removed = []
        if self._edit(lambda: removed.append(self.editor.extract_ranges(merged))):
            self.statusBar().showMessage(f"Removed {len(merged)} range(s), {removed[0] / 1000:.2f} s in all. One undo restores them.")

    def cut_by_transcript_dialog(self) -> None:
        """Editing Tools > Cut by Transcript: tick spoken lines to remove them from the edit (one undo)."""
        from pause_cleanup import transcript_lines
        clip = self._selected_clip()
        if not clip:
            self.statusBar().showMessage("Select a clip whose media has a transcript.")
            return
        try:
            lines = transcript_lines(self.editor.project, clip.id)
        except ValueError as error:
            self.statusBar().showMessage(str(error))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Cut by Transcript")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Tick the lines to REMOVE from the edit (all unlocked tracks, gaps closed). "
                                "Nothing is ticked at first. One undo restores them."))
        listing = QListWidget()
        for start, end, text in lines:
            item = QListWidgetItem(f"{time_text(start)}  {text}")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            item.setData(Qt.ItemDataRole.UserRole, (start, end))
            listing.addItem(item)
        layout.addWidget(listing)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Remove ticked lines")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        self._transcript_cut_dialog = (dialog, listing)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        chosen = [listing.item(i).data(Qt.ItemDataRole.UserRole) for i in range(listing.count())
                  if listing.item(i).checkState() == Qt.CheckState.Checked]
        if not chosen:
            self.statusBar().showMessage("No lines ticked. Nothing was changed.")
            return
        merged = []
        for start, end in sorted(chosen):  # Adjacent/overlapping cues become one range.
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        removed = []
        if self._edit(lambda: removed.append(self.editor.extract_ranges(merged))):
            self.statusBar().showMessage(f"Removed {len(chosen)} transcript lines ({removed[0] / 1000:.1f} s). One undo restores them.")

    def _review_pauses(self, ranges, revision, *, clip_id: str | None = None, room=None) -> None:
        """Find Pauses' review: tick the pauses to remove and whether their joins get room tone (``room``: the
        Source time_stretch_dialog.pauses_and_room_tone learnt, or why none was). Ticked: timeline.remove_pauses
        cuts and fills in ONE undo; unticked: extract_ranges as before, and the unused room-tone WAV is deleted."""
        from time_stretch_dialog import discard_room_tone, room_tone_box
        if revision != self.editor.revision:
            discard_room_tone(room)
            self.statusBar().showMessage("The timeline changed while pauses were analysed. Run Find Pauses again.")
            return
        if not ranges:
            self.statusBar().showMessage("No pauses longer than 0.6 s were found in the selected clip.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Remove Pauses (review)")
        layout = QVBoxLayout(dialog)
        import pause_cleanup
        layout.addWidget(QLabel(f"Ticked pauses will be removed from every unlocked track and the gaps closed "
                                f"({pause_cleanup.KEEP_AFTER_SPEECH_MS} ms is kept after speech and "
                                f"{pause_cleanup.KEEP_BEFORE_SPEECH_MS} ms before it). Untick any you want to keep. "
                                f"One undo restores all."))
        listing = QListWidget()
        reasons = list(getattr(ranges, "why", []))  # pause_cleanup.find_pauses says why each pause was found.
        for index, (start, end) in enumerate(ranges):
            why = reasons[index] if index < len(reasons) else ""
            item = QListWidgetItem(f"{time_text(start)}  to  {time_text(end)}   ({(end - start) / 1000:.2f} s)"
                                   + (f"   {why}" if why else ""))
            item.setToolTip(why)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            item.setData(Qt.ItemDataRole.UserRole, (start, end))
            listing.addItem(item)
        listing.itemDoubleClicked.connect(lambda item: self._seek(item.data(Qt.ItemDataRole.UserRole)[0])
                                          if hasattr(self, "_seek") else None)
        layout.addWidget(listing)
        room_box, room_note = room_tone_box(self.editor.project, clip_id, room)
        layout.addWidget(room_box)
        if room_note is not None:
            layout.addWidget(room_note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Remove ticked pauses")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        self._pause_dialog = (dialog, listing)
        self._pause_room_tone = room_box
        if dialog.exec() != QDialog.DialogCode.Accepted:
            discard_room_tone(room)
            self.statusBar().showMessage("Pauses kept. Nothing was changed.")
            return
        chosen = [listing.item(i).data(Qt.ItemDataRole.UserRole) for i in range(listing.count())
                  if listing.item(i).checkState() == Qt.CheckState.Checked]
        if not chosen:
            discard_room_tone(room)
            self.statusBar().showMessage("No pauses ticked. Nothing was changed.")
            return
        fill = room if room_box.isEnabled() and room_box.isChecked() else None
        removed = []
        if fill is None:
            discard_room_tone(room)
            if self._edit(lambda: removed.append(self.editor.extract_ranges(chosen))):
                self.statusBar().showMessage(f"Removed {len(chosen)} pauses ({removed[0] / 1000:.1f} s). "
                                             "One undo restores them.")
            return
        from pause_cleanup import ROOM_TONE_TRACK
        before = {clip.id for clip in self.editor.project.clips}
        if not self._edit(lambda: removed.append(self.editor.remove_pauses(chosen, room_tone=fill))):
            discard_room_tone(fill)
            return
        tones = sum(1 for clip in self.editor.project.clips if clip.id not in before and clip.label == ROOM_TONE_TRACK)
        if not tones:
            discard_room_tone(fill)
        filled = (f" Room tone fills the joins ({tones} short clip{'s' if tones != 1 else ''} on the "
                  f"{ROOM_TONE_TRACK} track)." if tones else " No join needed room tone.")
        self.statusBar().showMessage(f"Removed {len(chosen)} pauses ({removed[0] / 1000:.1f} s).{filled} "
                                     "One undo restores them.")

    def sync_by_timecode_dialog(self) -> None:
        """Editing Tools > Sync by Timecode: line up the selected clip with a reference by camera timecode."""
        clip = self._selected_clip()
        project = self.editor.project
        if not clip or clip.is_group:
            self.statusBar().showMessage("Select the clip to sync (camera B), then choose the reference clip.")
            return
        candidates = [c for c in sorted(project.clips, key=lambda c: c.start_ms)
                      if c.id != clip.id and not c.is_group and project.source(c.source_id).media_type != "Graphic"]
        if not candidates:
            self.statusBar().showMessage("Add the reference camera clip to the timeline first.")
            return
        names = [f"{c.label or project.source(c.source_id).name}  ({time_text(c.start_ms)}, "
                 f"{project.track(c.track_id).name})" for c in candidates]
        choice, accepted = QInputDialog.getItem(self, "Sync by Timecode", "Line up the selected clip with:",
                                                names, 0, False)
        if not accepted:
            return
        from timecode_sync import sync_start_by_timecode
        reference = candidates[names.index(choice)]
        try:
            start = sync_start_by_timecode(project, reference.id, clip.id)
        except (ValueError, MediaError) as error:
            self.statusBar().showMessage(str(error))
            return
        if self._edit(lambda: self.editor.move_clip(clip.id, start)):
            self.statusBar().showMessage(f"Synced by timecode: clip moved to {time_text(start)}. One undo restores it.")

    def sync_by_sound_dialog(self) -> None:
        """Editing Tools > Sync by Sound: move the selected clip so its sound lines up with a reference clip."""
        clip = self._selected_clip()
        project = self.editor.project
        if self.job:
            self.statusBar().showMessage("Wait for the current job before syncing clips.")
            return
        if not clip or clip.is_group or not project.source(clip.source_id).has_audio:
            self.statusBar().showMessage("Select a clip with sound (e.g. camera B or the recorder audio) to sync.")
            return
        candidates = [c for c in sorted(project.clips, key=lambda c: c.start_ms)
                      if c.id != clip.id and not c.is_group and project.source(c.source_id).has_audio]
        if not candidates:
            self.statusBar().showMessage("Add the reference clip (with sound) to the timeline first.")
            return
        names = [f"{c.label or project.source(c.source_id).name}  ({time_text(c.start_ms)}, "
                 f"{project.track(c.track_id).name})" for c in candidates]
        choice, accepted = QInputDialog.getItem(self, "Sync by Sound", "Line up the selected clip's sound with:",
                                                names, 0, False)
        if not accepted:
            return
        reference = candidates[names.index(choice)]
        snapshot = Project.from_dict(project.to_dict())
        target_id = clip.id
        from audio_sync import sync_by_sound

        def done(result):
            if not result.sure:
                self.statusBar().showMessage(result.message)
                return
            if result.commands:
                revision = self.editor.revision
                self._run_panel_commands("Sync by sound", result.commands)  # clip.speed + clip.move, one undo.
                if self.editor.revision == revision:
                    return  # Refused: _edit already said why.
            self.statusBar().showMessage(f"Synced by sound: {result.message}"
                                         + (" One undo restores it." if result.commands else ""))
        self._start_job(lambda cancel, _progress: sync_by_sound(snapshot, reference.id, target_id, cancel),
                        done, "Syncing by sound", "sync")

    def toggle_selected_enabled(self) -> None:
        """Editing Tools > Enable / Disable Clip (Shift+E): a disabled clip stays but is not rendered."""
        clip = self._selected_clip()
        if not clip:
            self.statusBar().showMessage("Select a clip to enable or disable it (Shift+E).")
            return
        enabled = not clip.enabled
        ids = list(self.timeline.selected_ids) or [clip.id]
        if self._edit(lambda: self.editor.set_clips_enabled(ids, enabled)):
            self.statusBar().showMessage("Clip enabled." if enabled else
                                         "Clip disabled: it stays on the timeline but is not shown or heard.")

    def show_angles_dialog(self) -> None:
        """Editing Tools > Multicam: Show Angles: every stacked angle's frame at the playhead, with Cut buttons."""
        if self.job:
            self.statusBar().showMessage("Wait for the current job before previewing angles.")
            return
        project = Project.from_dict(self.editor.project.to_dict())
        at = self._playhead_ms
        folder = self.cache_dir / "angles"
        folder.mkdir(parents=True, exist_ok=True)
        from shot_match import angle_frames

        def show(frames):
            if len(frames) < 2:
                self.statusBar().showMessage("Stack two or more synced camera angles under the playhead first.")
                return
            from PySide6.QtGui import QPixmap
            dialog = QDialog(self)
            dialog.setWindowTitle(f"Multicam Angles at {time_text(at)}")
            grid = QHBoxLayout(dialog)
            for track_id, path in frames:
                column = QVBoxLayout()
                picture = QLabel()
                picture.setPixmap(QPixmap(path).scaledToWidth(280))
                picture.setAccessibleName(f"Angle {self.editor.project.track(track_id).name}")
                column.addWidget(picture)
                button = QPushButton(f"Cut to {self.editor.project.track(track_id).name}")
                button.clicked.connect(lambda _=False, t=track_id: (
                    self._edit(lambda: self.editor.cut_to_angle(t, at)), dialog.accept()))
                column.addWidget(button)
                grid.addLayout(column)
            self._angles_dialog = dialog
            dialog.exec()
        self._start_job(lambda cancel, _progress: angle_frames(project, at, folder, cancel_event=cancel),
                        show, "Rendering angles", "angles")

    def cut_to_angle_dialog(self) -> None:
        """Editing Tools > Multicam: Cut to Angle at Playhead (stacked, synced angles on video tracks)."""
        project = self.editor.project
        at = self._playhead_ms
        angles = [c for c in project.clips if not c.is_group and not c.parent_id
                  and project.track(c.track_id).kind == "Video" and c.start_ms <= at < c.end_ms
                  and project.source(c.source_id).media_type != "Graphic"]
        if len(angles) < 2:
            self.statusBar().showMessage("Stack two or more synced camera angles on video tracks under the playhead "
                                         "(Sync Clip to Reference by Sound helps).")
            return
        angles.sort(key=lambda c: [t.id for t in project.tracks].index(c.track_id))
        names = [f"{project.track(c.track_id).name}: {c.label or project.source(c.source_id).name}" for c in angles]
        dialog = QDialog(self)
        dialog.setWindowTitle("Cut to Angle")
        form = QFormLayout(dialog)
        choice = QComboBox()
        choice.addItems(names)
        form.addRow("Show from the playhead", choice)
        picture_only = QCheckBox("Picture only (keep sound from audio tracks)")
        form.addRow(picture_only)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        self._angle_dialog = (dialog, choice, picture_only)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        track_id = angles[choice.currentIndex()].track_id
        if self._edit(lambda: self.editor.cut_to_angle(track_id, at, picture_only=picture_only.isChecked())):
            self.statusBar().showMessage(f"Cut to {project.track(track_id).name} at {time_text(at)}. "
                                         "Other angles are disabled from here (not deleted). One undo.")

    def detect_speakers_dialog(self) -> None:
        """Editing Tools > Detect Speakers...: who speaks when in the selected clip's recording (how many: automatic,
        2, 3 or 4), found in the background (speakers.detect_file, cached by the file's content), then speakers.detect
        stores the turns on the media - one undo. The Transcript panel then shows a paragraph per speaker turn."""
        import speakers
        if self.job:
            self.statusBar().showMessage("Wait for the current job before detecting speakers.")
            return
        clip = self._selected_clip()
        if not clip:
            return
        source = self.editor.project.source(clip.source_id)
        if clip.is_group or source.media_type not in ("Video", "Audio") or not source.has_audio:
            self.statusBar().showMessage("Select a clip of a recording with sound (a video or sound file), then "
                                         "Detect Speakers again.")
            return
        choices = ["Automatic", "2", "3", "4"]
        choice, accepted = QInputDialog.getItem(self, "Detect Speakers", "How many people speak in it?", choices, 0,
                                                False)
        if not accepted:
            return
        count = None if choice == choices[0] else int(choice)
        clip_id, path, name = clip.id, source.path, source.name
        cache_dir, data_dir = self.cache_dir / "speakers", self.data_dir

        def work(cancel, progress):
            return speakers.detect_file(path, count, cache_dir=cache_dir, data_dir=data_dir, cancel_event=cancel,
                                        progress=progress)

        def done(result):
            if not any(item.id == clip_id for item in self.editor.project.clips):
                self.statusBar().showMessage("The clip was removed while its speakers were found; select it and run "
                                             "Detect Speakers again.")
                return
            args = {"clip_id": clip_id, "turns": result["turns"], **({"count": count} if count else {})}
            found = []
            if self._edit(lambda: found.append(command_layer.run(self.editor, "speakers.detect", args,
                                                                 source_name="ui"))):
                total, turns = found[0], len(result["turns"])
                self.statusBar().showMessage(
                    f"{total} speaker{'s' if total != 1 else ''} found in {name}, in {turns} turn"
                    f"{'s' if turns != 1 else ''}. The Transcript panel shows a paragraph per turn (Rename speaker "
                    "names them). One undo takes them away.")
        self._start_job(work, done, "Listening for the speakers", "speakers")

    def speaker_captions_dialog(self) -> None:
        """Editing Tools > Show Speakers on Captions...: the captions show who speaks, from the detected speaker turns
        under each one - "Name: " before the words, a colour per speaker (the Brand Kit's colours first), or plain
        again (speakers.label_captions, one undo)."""
        import speakers
        styles = ["Name before the words (Host: ...)", "A colour for each speaker", "Plain (take the names away)"]
        choice, accepted = QInputDialog.getItem(self, "Show Speakers on Captions", "How should the captions show who "
                                                "speaks?", styles, 0, False)
        if not accepted:
            return
        style = speakers.CAPTION_STYLES[styles.index(choice)]
        args = {"style": style}
        if style == "colors":
            args["colors"] = speakers.speaker_colors(self.brand_kit.project_kit())
        changed = []
        if self._edit(lambda: changed.append(command_layer.run(self.editor, "speakers.label_captions", args,
                                                               source_name="ui"))):
            self.statusBar().showMessage(f"{changed[0]} caption{'s' if changed[0] != 1 else ''} now show who speaks. "
                                         "One undo puts them back.")

    def follow_speakers_dialog(self) -> None:
        """Editing Tools > Multicam: Follow Speakers...: choose each detected speaker's camera angle (a video track),
        a wide angle for when two speak at once and the shortest shot; multicam.follow_speakers then cuts to each
        speaker's angle at their turns through Cut to Angle - one undo."""
        import speakers
        project = self.editor.project
        selected = [item for item in project.clips if item.id == self.timeline.selected_clip_id]
        candidates = selected + list(project.clips)
        clip = next((item for item in candidates
                     if speakers.record_of(project.source(item.source_id)).get("turns")), None)
        if clip is None:
            self.statusBar().showMessage("Detect the speakers first (Editing Tools > Detect Speakers...), then "
                                         "Follow Speakers.")
            return
        names = speakers.names_of(project.source(clip.source_id))
        captions = {track.id for track in self.editor._caption_tracks(project)}
        tracks = [track for track in project.tracks if track.kind == "Video" and track.id not in captions
                  and any(item.track_id == track.id and project.source(item.source_id).media_type != "Graphic"
                          for item in project.clips)]
        if len(tracks) < 2:
            self.statusBar().showMessage("Stack two or more synced camera angles on video tracks first (Sync Clip to "
                                         "Reference by Sound helps).")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Follow Speakers")
        form = QFormLayout(dialog)
        combos = []
        for index, speaker in enumerate(names):
            combo = QComboBox()
            combo.addItem("No angle of their own", "")
            for track in tracks:
                combo.addItem(track.name, track.id)
            combo.setCurrentIndex(index + 1 if index < len(tracks) else 0)
            combo.setAccessibleName(f"{speaker}'s camera")
            form.addRow(f"{speaker}'s camera", combo)
            combos.append(combo)
        wide = QComboBox()
        wide.addItem("None", "")
        for track in tracks:
            wide.addItem(track.name, track.id)
        wide.setToolTip("Shown when two people speak at once, or a speaker has no angle of their own.")
        form.addRow("Wide shot", wide)
        shortest = QDoubleSpinBox()
        shortest.setRange(0.0, 10.0)
        shortest.setSingleStep(0.5)
        shortest.setValue(2.0)
        shortest.setSuffix(" s")
        shortest.setToolTip("No shot is shorter than this: a cut that would come sooner waits.")
        form.addRow("Shortest shot", shortest)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        self._follow_speakers_dialog = (dialog, combos, wide, shortest)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        angles = {str(index + 1): combo.currentData() for index, combo in enumerate(combos) if combo.currentData()}
        if not angles:
            self.statusBar().showMessage("Choose a camera angle for at least one speaker.")
            return
        args = {"clip_id": clip.id, "angles": angles, "wide_track_id": wide.currentData() or "",
                "min_shot_ms": int(round(shortest.value() * 1000))}
        cuts = []
        if self._edit(lambda: cuts.append(command_layer.run(self.editor, "multicam.follow_speakers", args,
                                                            source_name="ui"))):
            self.statusBar().showMessage(f"{len(cuts[0])} camera cut{'s' if len(cuts[0]) != 1 else ''} follow the "
                                         "speakers. The other angles are switched off there, not deleted. One undo.")

    def nudge_selected(self, frames: int) -> None:
        """Editing Tools > Nudge: move the selected clip(s) one frame (fine manual sync)."""
        ids = list(self.timeline.selected_ids)
        if len(ids) > 1:
            if self._edit(lambda: self.editor.nudge_clips(ids, frames)):
                self.statusBar().showMessage(f"{len(ids)} clips nudged {'left' if frames < 0 else 'right'} one frame.")
            return
        clip = self._selected_clip()
        if not clip:
            self.statusBar().showMessage("Select a clip to nudge it (Alt+Left / Alt+Right).")
            return
        moved = []
        if self._edit(lambda: moved.append(self.editor.nudge_clip(clip.id, frames))):
            self.statusBar().showMessage(f"Clip nudged {'left' if frames < 0 else 'right'} one frame to {time_text(moved[0])}.")

    def speed_ramp_dialog(self) -> None:
        """Editing Tools > Speed Ramp: start/end speed and number of steps for the selected clip."""
        clip = self._selected_clip()
        if not clip:
            self.statusBar().showMessage("Select a clip to ramp its speed.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Speed Ramp (stepped)")
        form = QFormLayout(dialog)
        start, end, steps = QDoubleSpinBox(), QDoubleSpinBox(), QSpinBox()
        for spin, value in ((start, 100.0), (end, 300.0)):
            spin.setRange(25, 400)
            spin.setSuffix(" %")
            spin.setValue(value)
        steps.setRange(2, 24)
        steps.setValue(6)
        form.addRow("Start speed", start)
        form.addRow("End speed", end)
        form.addRow("Steps", steps)
        note = QLabel("The clip is split into equal parts of its source; each part plays at a constant speed "
                      "stepping from start to end (audio keeps its pitch). One undo removes the ramp.")
        note.setWordWrap(True)
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        self._speed_ramp_dialog = (dialog, start, end, steps)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if self._edit(lambda: self.editor.speed_ramp(clip.id, round(start.value() / 100, 4),
                                                     round(end.value() / 100, 4), steps.value())):
            self.statusBar().showMessage(f"Speed ramp {start.value():.0f}% -> {end.value():.0f}% in {steps.value()} steps.")

    def smooth_ramp_dialog(self) -> None:
        """Editing Tools > Smooth Speed Ramp: speed changes continuously from start to end;
        renders new media for the clip's range (original untouched) and switches the clip to it."""
        clip = self._selected_clip()
        if self.job:
            self.statusBar().showMessage("Wait for the current job before ramping.")
            return
        if not clip:
            self.statusBar().showMessage("Select a video clip to ramp its speed smoothly.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Smooth Speed Ramp")
        form = QFormLayout(dialog)
        start, end = QDoubleSpinBox(), QDoubleSpinBox()
        for spin, value in ((start, 100.0), (end, 30.0)):
            spin.setRange(25, 400)
            spin.setSuffix(" %")
            spin.setValue(value)
        sound = QCheckBox("Keep sound (pitch kept, follows the same curve)")
        sound.setChecked(True)
        form.addRow("Start speed", start)
        form.addRow("End speed", end)
        between = self._speed_interpolation_combo(getattr(clip, "speed_interpolation", "sampling"))
        form.addRow("Slow motion", between)
        form.addRow(sound)
        note = QLabel("Speed glides evenly from start to end. A new file is rendered for the clip's range and the "
                      "clip switches to it (its length changes); the original stays in the Media Bin. One undo "
                      "switches back.")
        note.setWordWrap(True)
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        self._smooth_ramp_dialog = (dialog, start, end, sound)
        self._smooth_ramp_interpolation = between
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        speeds = round(start.value() / 100, 4), round(end.value() / 100, 4)
        snapshot = Project.from_dict(self.editor.project.to_dict())
        clip_id, revision, keep = clip.id, self.editor.revision, sound.isChecked()
        interpolation = between.currentData()
        from speed_curve import speed_curve_media

        def done(result):
            path, length = result
            if revision != self.editor.revision:
                self.statusBar().showMessage(f"Ramped media saved ({path.name}) but the timeline changed; import it manually.")
                return
            try:
                new_source = probe_media(path)
            except MediaError as error:
                self._error("Smooth Speed Ramp", str(error))
                return
            if self._edit(lambda: self.editor.retime_clip_media(clip_id, new_source, length)):
                self.statusBar().showMessage(f"Smooth ramp {speeds[0]:.0%} -> {speeds[1]:.0%}: the clip now plays "
                                             f"{path.name}. One undo switches back.")
        self._start_job(lambda cancel, progress: speed_curve_media(snapshot, clip_id, self.data_dir / "ramped",
                                                                   start_speed=speeds[0], end_speed=speeds[1],
                                                                   keep_sound=keep, interpolation=interpolation,
                                                                   cancel_event=cancel, progress=progress),
                        done, "Rendering smooth speed ramp", "ramp")

    def add_transition_at_cut(self) -> None:
        """Dialog: transition at the cut nearest the playhead on the selected clip's track."""
        from transitions import ALIGNMENTS, EASED, EASINGS, KINDS, MAX_MS, MIN_MS, XFADE_KINDS, adjacent_pair
        eased_kinds = {key for key, value in XFADE_KINDS.items() if value[0] in EASED}
        clip_id = self.timeline.selected_clip_id
        if not clip_id:
            self.statusBar().showMessage("Select a clip next to a cut, then add a transition (Ctrl+D).")
            return
        try:
            outgoing, incoming = adjacent_pair(self.editor.project, clip_id, self._playhead_ms)
        except ValueError as error:
            self.statusBar().showMessage(str(error))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Add Transition at Cut")
        layout = QFormLayout(dialog)
        out_name = self.editor.project.source(outgoing.source_id).name
        in_name = self.editor.project.source(incoming.source_id).name
        cut_label = QLabel(f"Cut at {time_text(incoming.start_ms)}:  {out_name}  →  {in_name}")
        cut_label.setWordWrap(True)
        layout.addRow("Cut", cut_label)
        kind = QComboBox()
        for key, label in KINDS.items():
            kind.addItem(label, key)
        layout.addRow("Transition", kind)
        duration = QDoubleSpinBox()
        duration.setDecimals(2)
        duration.setRange(MIN_MS / 1000, MAX_MS / 1000)
        duration.setSingleStep(0.25)
        duration.setValue(1.0)
        duration.setSuffix(" s")
        layout.addRow("Duration", duration)
        alignment = QComboBox()
        for key, label in ALIGNMENTS.items():
            alignment.addItem(label, key)
        layout.addRow("Alignment", alignment)
        self._transition_alignment = alignment
        # Plan v2 B4: the kinds with an eased form (transitions.EASED, 11 of them) may start and end slowly.
        easing = QComboBox()
        for key, label in EASINGS.items():
            easing.addItem(label, key)
        easing.setToolTip("Slow start and slow end: the transition starts gently, speeds up, then settles. "
                          "Only some transitions have it.")
        layout.addRow("Speed", easing)
        self._transition_easing = easing
        self._transition_kind = kind

        def easing_fits(_index=0):
            fits = kind.currentData() in eased_kinds
            if not fits:
                easing.setCurrentIndex(easing.findData("linear"))
            easing.setEnabled(fits)
        kind.currentIndexChanged.connect(easing_fits)
        easing_fits()
        note = QLabel("Uses real source handles; the incoming clip moves to the video track "
                      "above for overlapping transitions. Undo removes the whole transition.")
        note.setWordWrap(True)
        note.setProperty("role", "caption")
        layout.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        self._transition_dialog = dialog
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        chosen = kind.currentData()
        eased = easing.currentData() if chosen in eased_kinds else "linear"
        duration_ms = round(duration.value() * 1000)

        def add_transition():  # Its name is the History label ("Add transition"), as the Editor method's.
            if eased == "linear":
                self.editor.add_transition(outgoing.id, incoming.id, chosen, duration_ms, alignment.currentData())
                return
            # Editor.add_transition has no easing parameter: the same change with it, still one undo step.
            from transitions import add_transition as build
            revision = self.editor.revision
            self.editor._change(lambda project: build(project, outgoing.id, incoming.id, chosen, duration_ms,
                                                      alignment.currentData(), easing=eased))
            if self.editor.revision != revision:
                self.editor.note_commands(["transition.add"])
        if self._edit(add_transition):
            slow = ", slow start and end" if eased != "linear" else ""
            self.statusBar().showMessage(f"{kind.currentText()} added ({duration.value():.2f} s{slow}). "
                                         "Undo removes it.")

    def collect_project_files(self) -> None:
        """File > Collect Project: copy project + used media + LUTs into a new folder."""
        if self.job:
            self.statusBar().showMessage("Wait for the current job before collecting the project.")
            return
        if not self.editor.project.sources:
            self.statusBar().showMessage("Import media before collecting a project.")
            return
        parent = QFileDialog.getExistingDirectory(self, "Collect Project Into Folder", "",
                                                  QFileDialog.Option.DontUseNativeDialog)
        if not parent:
            return
        name, accepted = QInputDialog.getText(self, "Collect Project", "New folder name:",
                                              text=f"{self.editor.project.name} (collected)")
        if not accepted or not name.strip():
            return
        snapshot = Project.from_dict(self.editor.project.to_dict())
        from collect import collect_project

        def done(path):
            self.statusBar().showMessage(f"Project collected: {path}. Originals were not changed.")
        self._start_job(lambda cancel, progress: collect_project(snapshot, Path(parent), name.strip(),
                                                                  cancel_event=cancel, progress=progress),
                        done, "Collecting project", "collect")

    def archive_project_zip(self) -> None:
        """File > Archive Project: collect everything into one new .zip (never overwrites)."""
        if self.job:
            self.statusBar().showMessage("Wait for the current job before archiving the project.")
            return
        if not self.editor.project.sources:
            self.statusBar().showMessage("Import media before archiving a project.")
            return
        path, _filter = QFileDialog.getSaveFileName(self, "Archive Project", f"{self.editor.project.name}.zip",
                                                    "Zip archive (*.zip)", options=DIALOG_OPTIONS)
        if not path:
            return
        path = Path(path) if Path(path).suffix.lower() == ".zip" else Path(f"{path}.zip")
        snapshot = Project.from_dict(self.editor.project.to_dict())
        from collect import archive_project

        def done(result):
            self.statusBar().showMessage(f"Archive written: {result}. Originals were not changed.")
        self._start_job(lambda cancel, progress: archive_project(snapshot, path, cancel_event=cancel, progress=progress),
                        done, "Archiving project", "archive")

    def restore_project_zip(self) -> None:
        """File > Restore Project Archive: safe unzip into a new folder, then open it."""
        if self.job or not self._confirm_unsaved():
            return
        archive, _filter = QFileDialog.getOpenFileName(self, "Restore Project Archive", "", "Zip archive (*.zip)",
                                                       options=DIALOG_OPTIONS)
        if not archive:
            return
        parent = QFileDialog.getExistingDirectory(self, "Restore Into Folder", "", QFileDialog.Option.DontUseNativeDialog)
        if not parent:
            return
        from collect import restore_archive

        def done(project_file):
            self._open_project_path(project_file)
        self._start_job(lambda cancel, progress: restore_archive(archive, parent, cancel_event=cancel),
                        done, "Restoring archive", "restore")

    # ----- Module 7: learn from references (measurable style profiles) -----
    def _style_store(self):
        from style_profiles import StyleProfileStore
        return StyleProfileStore(self.data_dir / "style_profiles")

    def _report(self, title, lines):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(620, 360)
        layout = QVBoxLayout(dialog)
        text = QTextEdit()
        text.setReadOnly(True)
        text.setPlainText("\n".join(lines))
        layout.addWidget(text)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dialog.reject)
        close.accepted.connect(dialog.accept)
        layout.addWidget(close)
        self._report_dialog = dialog
        dialog.exec()

    @staticmethod
    def _profile_lines(profile):
        shots = profile.get("shots", {})
        lines = [f"Source: {profile.get('source')} ({profile.get('kind')})",
                 f"Cuts per minute: {profile.get('cuts_per_minute')}",
                 f"Shots: {shots.get('count', 0)}  median {shots.get('median_ms', 0) / 1000:.2f} s  mean "
                 f"{shots.get('mean_ms', 0) / 1000:.2f} s  p10 {shots.get('p10_ms', 0) / 1000:.2f} s  p90 "
                 f"{shots.get('p90_ms', 0) / 1000:.2f} s  variety {shots.get('spread', 0)}"]
        for key, value in profile.get("usage", {}).items():
            lines.append(f"{key.replace('_', ' ')}: {value}")
        return lines

    def learn_style_from_video(self):
        if self.job:
            self.statusBar().showMessage("Wait for the current job before learning a style.")
            return
        path, _filter = QFileDialog.getOpenFileName(self, "Reference Video", "", MEDIA_FILE_FILTER, options=DIALOG_OPTIONS)
        if not path:
            return
        name, accepted = QInputDialog.getText(self, "Learn Style", "Style profile name:", text=Path(path).stem[:60])
        if not accepted or not name.strip():
            return
        from style_profiles import profile_from_video

        def learned(profile):
            version = self._style_store().learn(name.strip(), profile, note="reference video")
            self.learn_panel.refresh(name.strip())
            self._report(f"Learned '{name.strip()}' (version {version})", self._profile_lines(profile) +
                         ["", "Measured with FFmpeg scene detection; soft dissolves can be missed."])
        self._start_job(lambda cancel, _progress: profile_from_video(path, cancel), learned, "Learning style", "learn")

    def learn_style_from_folder(self):
        """Decode every video of one creator separately, then build a combined style."""
        if self.job:
            self.statusBar().showMessage("Wait for the current job before learning a style.")
            return
        folder = QFileDialog.getExistingDirectory(self, "Folder of one creator's videos", "",
                                                  QFileDialog.Option.DontUseNativeDialog)
        if not folder:
            return
        name, accepted = QInputDialog.getText(self, "Learn Creator Style", "Creator / style name:", text=Path(folder).name[:60])
        if not accepted or not name.strip():
            return
        from style_profiles import learn_folder, reference_note, video_words

        def learned(payload):
            per_video, failures = payload
            try:
                version, combined, library = self._style_store().learn_library(name.strip(), per_video, failures)
            except ValueError as error:
                self._error("Learn Creator Style", str(error))
                return
            self.learn_panel.refresh(name.strip())
            lines = [f"Library folder: {library}", f"Videos measured: {len(per_video)}"
                     + (f"  (not used: {len(failures)})" if failures else "")]
            note = reference_note(len(per_video))
            lines += [note, ""] if note else [""]
            lines += self._profile_lines(combined)
            lines += [f"Consistency across videos: {combined['consistency']} (0 = every video cut the same way)", "",
                      "What was measured in each video:"]
            lines += [f"  {file}: {video_words(profile)}" for file, profile in per_video.items()]
            lines += [f"  {file}: {reason}" for file, reason in failures.items()]
            self._report(f"Learned creator style '{name.strip()}' (version {version})", lines)
        self._start_job(lambda cancel, progress: learn_folder(folder, cancel, progress), learned,
                        "Learning creator style", "learn")
        if self.job is not None:  # Which video is measured now, and what it showed.
            self.job.note.connect(lambda words: self.statusBar().showMessage(f"Learning creator style: {words}"))

    def learn_style_from_references(self):
        """Learn > Learn Style from Many References...: one style from 10-15 reference videos (up to 25; fewer is
        allowed with a note), optional pictures for the look and optional written instructions (P07 / P09). Every
        file is measured on this PC in one job with progress and Cancel; the report says what each one showed."""
        if self.job:
            self.statusBar().showMessage("Wait for the current job before learning a style.")
            return
        from learn_panel import ReferencesDialog
        store = self._style_store()
        dialog = ReferencesDialog(self, existing=store.names())
        self._references_dialog = dialog
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        name, videos, pictures, instructions = dialog.values()
        if not name or not videos:
            return
        showcase = dialog.showcase()
        import style_references
        from style_profiles import reference_note

        def learned(result):
            # The Learn style, then the playbook the edit brain follows (style_references: request 109).
            try:
                saved = style_references.save(name, result, self.data_dir, instructions=instructions)
            except (OSError, ValueError) as error:
                self._error("Learn Style", str(error))
                return
            version, combined = saved["profile_version"], saved["profile"]
            self.learn_panel.refresh(name)
            lines = [f"Videos measured: {len(result['per_video'])} of {len(videos)}"
                     + (f"; pictures measured: {len(result['looks'])} of {len(pictures)}" if pictures else "")]
            note = reference_note(len(result["per_video"]))
            lines += [note] if note else []
            if instructions:
                lines.append("Your written instructions are the style's notes: they win over what the videos show.")
            lines += [""] + self._profile_lines(combined)
            lines += [f"Consistency across videos: {combined['consistency']} (0 = every video cut the same way)"]
            if combined.get("look"):
                from style_profiles import look_words
                lines.append(look_words(combined["look"]))
            lines += ["", "What was measured in each file (on this PC; nothing was sent anywhere):"]
            lines += [f"  {row['file']} ({row['kind']}): {row['measured']}" for row in result["report"]]
            if saved["playbook"]:
                lines += ["", f"The edit brain can now use this style: say 'edit like {name}'."]
            self._report(f"Learned '{name}' (version {version})", lines)
        self._start_job(lambda cancel, progress: style_references.learn(videos, pictures, cancel, progress,
                                                                        showcase=showcase), learned,
                        "Learning style", "learn")
        if self.job is not None:
            self.job.note.connect(lambda words: self.statusBar().showMessage(f"Learning style: {words}"))

    def _choose_style(self, title: str, name: str | None = None) -> str | None:
        """The style to act on: ``name`` when it exists, else the owner's choice (None: none or cancelled)."""
        names = self._style_store().names()
        if not names:
            self.statusBar().showMessage("Learn a style first (Learn menu).")
            return None
        if name in names:
            return name
        name, accepted = QInputDialog.getItem(self, title, "Style profile:", names, 0, False)
        return name if accepted and name in names else None

    def export_style_package(self, name: str | None = None):
        """Learn > Export Style Package...: the style as one .cutroomstyle file (P11): its versions, Style DNA, notes,
        the reference measurements (never the videos) and only the fonts whose licence allows sharing."""
        name = self._choose_style("Export Style Package", name)
        if name is None:
            return
        import style_package
        path, _filter = QFileDialog.getSaveFileName(self, "Export Style Package", f"{name}{style_package.EXTENSION}",
                                                    f"Cutroom style (*{style_package.EXTENSION})",
                                                    options=DIALOG_OPTIONS)
        if not path:
            return
        try:
            summary = style_package.export_style(self._style_store(), name, path, presets=self.presets)
        except (OSError, ValueError) as error:
            self._error("Export Style Package", str(error))
            return
        lines = [f"Written: {summary['path']}", f"Versions: {summary['versions']}; reference measurements: "
                 f"{summary['references']} (the videos themselves are not in it).", ""]
        if not summary["fonts"]:
            lines.append("The style names no caption look with its own font, so no font was needed.")
        for font in summary["fonts"]:
            lines.append(f"Font '{font['family']}': " + (
                "included - its licence allows sharing." if font["included"] else
                f"NOT included - {font['why']} The package names it and suggests '{font['alternative']}'."))
        self._report(f"Exported the style '{name}'", lines)

    def import_style_package(self):
        """Learn > Import Style Package...: a .cutroomstyle file as a NEW style (an existing one never changes - P10).
        Fonts that are neither in the package nor on this PC are named, with the alternative offered for the
        style's caption looks; fonts the package carries go to Cutroom's fonts folder and are usable at once."""
        import style_package
        from font_check import installed_families
        path, _filter = QFileDialog.getOpenFileName(self, "Import Style Package", "",
                                                    f"Cutroom style (*{style_package.EXTENSION})",
                                                    options=DIALOG_OPTIONS)
        if not path:
            return
        try:
            package = style_package.read_package(path)
        except (OSError, ValueError) as error:
            self._error("Import Style Package", str(error))
            return
        store = self._style_store()
        name = str(package["manifest"].get("name") or Path(path).stem).strip()[:80]
        while name in store.names() or not name:
            name, accepted = QInputDialog.getText(
                self, "Import Style Package", f"A style named '{name}' exists already and is not changed. Name for "
                "the imported style:", text=f"{name} (imported)"[:80])
            name = name.strip()
            if not accepted:
                return
        replace = {}
        rows = style_package.font_check(package, installed_families())
        for row in rows:
            if not row["missing"]:
                continue
            offer = (f"Use '{row['alternative']}' instead in this style's caption looks?"
                     if row["alternative_installed"] else f"The alternative '{row['alternative']}' is not on this PC either; install it (it is "
                          "free) or another font. Use it in this style's caption looks anyway?")
            answer = QMessageBox.question(
                self, "Missing Font", f"The style uses the font '{row['family']}'. It is not on this PC and it is not "
                f"in the package ({row['why'] or 'its licence does not allow sharing'}).\n\n{offer}",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes)
            if answer == QMessageBox.StandardButton.Yes:
                replace[row["family"]] = row["alternative"]
        try:
            result = style_package.import_style(store, path, name=name, fonts_folder=self._style_fonts_folder(),
                                                presets=self.presets, replace_fonts=replace)
        except (OSError, ValueError) as error:
            self._error("Import Style Package", str(error))
            return
        if result["fonts_added"]:
            import brand_kit
            brand_kit.register_fonts(result["fonts_added"])
        self.learn_panel.refresh(result["name"])
        lines = [f"Imported as the style '{result['name']}'."]
        lines += [f"Font added to Cutroom: {Path(font).name}" for font in result["fonts_added"]]
        for row in rows:
            if row["missing"]:
                lines.append(f"Missing font '{row['family']}': " + (
                    f"replaced by '{replace[row['family']]}' in the caption looks." if row["family"] in replace
                    else "kept by name; text in it shows in another font until you install it."))
        lines += [f"Caption look added: {look}" for look in result["presets_added"]]
        lines += [f"Caption look '{look}' exists here already and was kept as it is."
                  for look in result["presets_kept"]]
        self._report("Import Style Package", lines)

    def _style_fonts_folder(self) -> Path:
        """Cutroom's own folder for fonts that came in style packages (registered when a package is imported and
        when the Fonts list opens)."""
        return self.data_dir / "style_profiles" / "fonts"

    def show_font_licences(self):
        """Learn > Fonts and Their Licences...: every installed font (Qt's list) with what its licence allows; a font
        not known to allow embedding and sharing carries a warning (Q19, font_licences.py)."""
        import font_licences
        from learn_panel import FontsDialog
        from PySide6.QtGui import QFontDatabase
        folder = self._style_fonts_folder()
        extra = [folder] if folder.is_dir() else []
        if extra:
            import brand_kit
            brand_kit.register_fonts(sorted(p for p in folder.iterdir() if p.suffix.lower() in
                                            font_licences.FONT_SUFFIXES))
        index = dict(font_licences.installed_fonts())
        for family, faces in (font_licences.installed_fonts(extra).items() if extra else ()):
            index.setdefault(family, []).extend(faces)
        dialog = FontsDialog(font_licences.font_rows(QFontDatabase.families(), index), self)
        self._fonts_dialog = dialog
        dialog.exec()

    def read_style_notes_with_ai(self, name: str | None = None, notes: str | None = None):
        """Learn > Read Style Notes with AI...: an AI turns the style's written notes into Style DNA settings, shown
        marked in the Learn panel and NOT saved (the owner saves). It follows the open video's Local / Paid / Mixed
        choice (Q18: paid only in Paid; Local and Mixed read on this PC); only the notes are sent, never a
        measurement. Without a local model the notes are read by Cutroom's word rules (which settings they decide)."""
        if self.job:
            self.statusBar().showMessage("Wait for the current job before reading the notes.")
            return
        name = self._choose_style("Read Style Notes with AI", name)
        if name is None:
            return
        store = self._style_store()
        notes = (store.notes(name) if notes is None else notes).strip()
        if not notes:
            self.statusBar().showMessage(f"Write notes for '{name}' first (Learn panel), then read them with AI.")
            return
        from ai_providers import PROVIDERS
        from style_dna import apply_instructions, comment_overrides
        from style_profiles import STYLE_TASK, read_instructions
        controller = self.auto_edit
        video = controller.video_mode()
        if video is None:
            return
        choice = controller.settings.routed_choice(STYLE_TASK, video[0])
        if choice is None:
            self._error("Read Style Notes with AI", "This video uses Paid AI, but no paid provider has a key yet. In "
                        "Auto Edit > Model Settings enter a key, or set this video to Local.")
            return
        info = PROVIDERS[choice["provider"]]
        if info.leaves_pc and not controller._consent(choice["provider"]):
            return
        if choice["provider"] == "local":
            import ai_local
            if ai_local.installed() is None:
                self.learn_panel.refresh(name)
                self.learn_panel.dna_editor.set_overrides(comment_overrides(notes))
                self.learn_panel.dna_editor.say(
                    "No local AI model is installed, so Cutroom read the notes with its word rules: the marked "
                    "settings are the ones your notes decide. Set their values yourself, then save.")
                return
        if info.leaves_pc:
            controller._new_guard()  # One budget check for this request.
        provider = controller._made(STYLE_TASK, choice)

        def done(answer):
            try:
                dna, changed = apply_instructions(self._style_store().style_dna(name), answer)
            except (OSError, ValueError) as error:
                self._error("Read Style Notes with AI", str(error))
                return
            self.learn_panel.show_proposal(name, dna, changed)
            self.statusBar().showMessage(f"{info.title} read the notes of '{name}': {len(changed)} settings proposed "
                                         "(not saved yet).")
        self._start_job(lambda _cancel, _progress: read_instructions(provider, notes), done,
                        "Reading the style notes", "learn")

    def edit_style_notes(self):
        store = self._style_store()
        names = store.names()
        if not names:
            self.statusBar().showMessage("Learn a style first (Learn menu).")
            return
        name, accepted = QInputDialog.getItem(self, "Style Notes", "Style profile:", names, 0, False)
        if not accepted:
            return
        text, accepted = QInputDialog.getMultiLineText(
            self, f"Notes and rules for '{name}'",
            "Your own rules for this style (e.g. 'jump cut every sentence', 'zoom 110% on punchlines'):",
            store.notes(name))
        if accepted:
            store.set_notes(name, text)
            self.learn_panel.refresh(name)
            self.statusBar().showMessage(f"Notes saved for '{name}' (logged in the decision log).")

    def learn_style_from_timeline(self):
        if not self.editor.project.clips:
            self.statusBar().showMessage("Add clips before learning a style from this timeline.")
            return
        name, accepted = QInputDialog.getText(self, "Learn Style", "Style profile name:", text=self.editor.project.name[:60])
        if not accepted or not name.strip():
            return
        from style_profiles import profile_from_project
        profile = profile_from_project(self.editor.project)
        version = self._style_store().learn(name.strip(), profile, note="timeline")
        self.learn_panel.refresh(name.strip())
        self._report(f"Learned '{name.strip()}' (version {version})", self._profile_lines(profile))

    def compare_to_style(self, name: str | None = None):
        store = self._style_store()
        names = store.names()
        if not names:
            self.statusBar().showMessage("Learn a style first (Learn menu).")
            return
        if name not in names:  # The Learn panel passes its selection; the menu asks.
            name, accepted = QInputDialog.getItem(self, "Compare to Style", "Style profile:", names, 0, False)
            if not accepted:
                return
        from style_profiles import compare
        findings = compare(store.active(name)["profile"], self.editor.project)
        store.record_comparison(name, findings)
        self._report(f"Timeline vs '{name}'", [f["message"] for f in findings] +
                     ["", "Suggestions only; nothing was changed. Logged in the decision log."])

    def compare_ab_results(self) -> None:
        """Learn > Compare Skill and Team Results (A/B)...: the pairs benchmarks/phase_c_ab.py prepared (each skill on /
        off, single planner / team), side by side and blind; the owner's choice per pair is kept (Phase C's gate)."""
        from ab_compare import show_ab_compare
        try:
            show_ab_compare(self)
        except (OSError, ValueError) as error:
            self._error("Compare A/B Results", str(error))

    def export_style_as_skill(self, name: str | None = None) -> None:
        """Learn > Export Style as Skill...: the chosen style profile (its active version and the owner's notes and
        rules for it) as a skill (skills.from_style_profile) installed into the Skills panel, on, so Auto Edit's
        planner follows the style; Export... in the panel makes a .zip of it to share. Exporting the same style
        again replaces its skill after a question, its on / off choice kept."""
        store = self._style_store()
        names = store.names()
        if not names:
            self.statusBar().showMessage("Learn a style first (Learn menu).")
            return
        library = self.skill_store()
        if library is None:
            self._error("Export Style as Skill", "Skills are not available in this Cutroom (see the log).")
            return
        if name not in names:
            name, accepted = QInputDialog.getItem(self, "Export Style as Skill", "Style profile:", names, 0, False)
            if not accepted:
                return
        import tempfile
        import skills
        from extensions import skill_package_id
        with tempfile.TemporaryDirectory(prefix="cutroom-style-skill-") as scratch:
            try:
                folder = skills.from_style_profile(store.active(name), name=name, notes=store.notes(name),
                                                   folder=Path(scratch) / "skill")
            except (OSError, ValueError) as error:
                self._error("Export Style as Skill", str(error))
                return
            ident = skill_package_id(folder)
            installed = {row["id"]: row for row in self._skills_for_panel()}
            if ident in installed:
                answer = QMessageBox.question(
                    self, "Export Style as Skill", f"The skill '{installed[ident]['name']}' is installed already. "
                    f"Replace it with the style '{name}' as it is now? Changes made to the installed copy are lost.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
                if answer != QMessageBox.StandardButton.Yes:
                    return
            try:
                skill = library.install(folder, replace=ident in installed,
                                        enable=installed[ident]["enabled"] if ident in installed else True)
            except (OSError, ValueError) as error:
                self._error("Export Style as Skill", str(error))
                return
        self._refresh_library_panels()
        self.statusBar().showMessage(f"Style '{name}' is now the skill '{skill.name}' (Skills panel; Export... there "
                                     "makes a .zip).")

    def save_last_edit_as_skill(self) -> None:
        """Learn > Save My Last Edit as a Skill...: the open project's recent edit (its command journal) as a skill
        the owner reviews before Save (skill_capture_dialog; the Learn panel's Share button does the same)."""
        if self.skill_store() is None:
            self._error("Save My Last Edit as a Skill", "Skills are not available in this Cutroom (see the log).")
            return
        from skill_capture_dialog import open_for_window
        open_for_window(self)

    def show_style_profiles(self):
        store = self._style_store()
        dialog = QDialog(self)
        dialog.setWindowTitle("Style Profiles and Decision Log")
        dialog.resize(680, 460)
        layout = QVBoxLayout(dialog)
        versions = QListWidget()
        for name in store.names():
            active = store.active(name)["number"]
            for version in store.versions(name):
                item = QListWidgetItem(f"{name}  v{version['number']}  ({version['created']}, {version['note']})"
                                       + ("  - ACTIVE" if version["number"] == active else ""))
                item.setData(Qt.ItemDataRole.UserRole, (name, version["number"]))
                versions.addItem(item)
        layout.addWidget(QLabel("Versions (select one and Roll Back to make it active):"))
        layout.addWidget(versions, 1)
        rollback = QPushButton("Roll Back to Selected Version")
        layout.addWidget(rollback)
        log = QTextEdit()
        log.setReadOnly(True)
        log.setPlainText("\n".join(f"{e['time']}  {e['action']}  {e['profile']}: {e['detail']}" for e in reversed(store.decision_log())))
        layout.addWidget(QLabel("Decision log (newest first):"))
        layout.addWidget(log, 1)

        def do_rollback():
            item = versions.currentItem()
            if item:
                name, number = item.data(Qt.ItemDataRole.UserRole)
                store.rollback(name, number)
                self.learn_panel.refresh(name)
                dialog.accept()
                self.statusBar().showMessage(f"Style '{name}' now uses version {number}.")
        rollback.clicked.connect(do_rollback)
        self._styles_dialog = dialog
        dialog.exec()

    # ----- Module 4: searchable asset library -----
    def asset_library(self):
        from asset_library import AssetLibrary
        return AssetLibrary(self.data_dir)

    def apply_library_asset(self, entry) -> bool:
        """LUT -> effect on the selected clip; image, video and audio -> Media Bin; effect preset -> clip."""
        from asset_library import MEDIA_KINDS
        library = self.asset_library()
        if entry["type"] == "asset":
            asset = next((a for a in library.assets() if a["id"] == entry["id"]), None)
            if asset is None or not library.path(asset).is_file():
                self.statusBar().showMessage("That library file is missing. Re-import it.")
                return False
            if asset["kind"] in MEDIA_KINDS or asset["kind"] == "lottie":
                self.import_files([library.path(asset)])  # The app's import: probe, content policy, Media Bin.
                return True
            if asset["kind"] == "icon":
                self.statusBar().showMessage("Use Recolour Icon... to make a PNG of this icon, then insert that.")
                return False
            clip = self._selected_clip()
            if not clip:
                self.statusBar().showMessage("Select a timeline clip to apply the LUT.")
                return False
            path = str(library.path(asset))
            return self._edit(lambda: self.editor.apply_effect_preset(clip.id, "lut", {"path": path}, {}))
        preset = self.presets.load_preset(entry["id"])
        if preset.kind == "effect":
            clip = self._selected_clip()
            if not clip:
                self.statusBar().showMessage("Select a timeline clip to apply the effect preset.")
                return False
            payload = preset.payload
            return self._edit(lambda: self.editor.apply_effect_preset(clip.id, payload["kind"], payload.get("params", {}),
                                                                      payload.get("keyframes", {})))
        self.statusBar().showMessage("Use Picture and Motion > Presets to insert titles and templates.")
        return False

    def _warn_missing_fonts(self) -> None:
        from font_check import missing_fonts
        missing = missing_fonts(self.editor.project)
        if missing:
            self.statusBar().showMessage("Missing fonts on this PC: " + ", ".join(sorted(missing))
                                         + ". Use Picture and Motion > Replace Fonts.")

    def blend_mode_dialog(self) -> None:
        from project import BLEND_MODES
        clip = self._selected_clip()
        if not clip or self.editor.project.track(clip.track_id).kind != "Video":
            self.statusBar().showMessage("Select a picture clip on a higher video track to set its blend mode.")
            return
        labels = [mode.capitalize() for mode in BLEND_MODES]
        current = BLEND_MODES.index(getattr(clip, "blend_mode", "normal"))
        choice, accepted = QInputDialog.getItem(self, "Blend Mode", "How this layer combines with the layers beneath:",
                                                labels, current, False)
        if accepted:
            mode = BLEND_MODES[labels.index(choice)]
            if self._edit(lambda: self.editor.set_clip_blend_mode(clip.id, mode)):
                self.statusBar().showMessage(f"Blend mode: {choice}. Preview and export use the same blend.")

    def replace_fonts_dialog(self) -> None:
        from PySide6.QtWidgets import QFontComboBox
        from font_check import _text_layers, missing_fonts
        used = sorted({g.get("font_family", "") for _n, g in _text_layers(self.editor.project.to_dict()) if g.get("font_family")})
        if not used:
            self.statusBar().showMessage("This project has no text layers.")
            return
        missing = missing_fonts(self.editor.project)
        dialog = QDialog(self)
        dialog.setWindowTitle("Replace Fonts")
        form = QFormLayout(dialog)
        family = QComboBox()
        for name in used:
            family.addItem(name + ("   (missing on this PC)" if name in missing else ""), name)
        replacement = QFontComboBox()
        form.addRow("Font used in project", family)
        form.addRow("Replace with", replacement)
        hint = QLabel("Changes only the font family on every text layer that uses it (including nested "
                      "compositions). One undo. Check Urdu/Arabic shaping after replacing.")
        hint.setWordWrap(True)
        hint.setProperty("role", "caption")
        form.addRow(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        self._fonts_dialog = dialog
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        old, new = family.currentData(), replacement.currentFont().family()
        if self._edit(lambda: self.editor.replace_font(old, new)):
            self.statusBar().showMessage(f"Replaced '{old}' with '{new}'. Undo restores it.")

    def show_asset_library(self) -> None:
        library = self.asset_library()
        dialog = QDialog(self)
        dialog.setWindowTitle("Asset Library")
        dialog.resize(720, 480)
        layout = QVBoxLayout(dialog)
        top = QHBoxLayout()
        search = QLineEdit()
        search.setPlaceholderText("Search names, tags, author, licence...")
        search.setClearButtonEnabled(True)
        kind = QComboBox()
        for label, kinds in (("All", None), ("LUTs", {"lut"}), ("Images", {"image"}), ("Icons (SVG)", {"icon"}),
                             ("Effect presets", {"effect"}),
                             ("Titles & templates", {"title", "motion_title", "transition", "caption"})):
            kind.addItem(label, kinds)
        top.addWidget(search, 1)
        top.addWidget(kind)
        layout.addLayout(top)
        listing = QListWidget()
        listing.setAccessibleName("Library items")
        layout.addWidget(listing, 1)
        details = QLabel("")
        details.setWordWrap(True)
        details.setProperty("role", "caption")
        layout.addWidget(details)
        buttons = QHBoxLayout()
        import_lut, import_image = QPushButton("Import LUT..."), QPushButton("Import Image...")
        edit_info, apply, remove = QPushButton("Edit Info / Licence..."), QPushButton("Apply / Insert"), QPushButton("Remove")
        import_icon, recolor = QPushButton("Import Icon (SVG)..."), QPushButton("Recolour Icon...")
        recolor.setToolTip("Make a one-colour PNG of the selected SVG icon at any size (the SVG stays).")
        derive = QPushButton("Crop / Resize Copy...")
        derive.setToolTip("Make a new cropped and/or resized copy of the selected image; the original stays.")
        apply.setProperty("primary", True)
        for button in (import_lut, import_image, import_icon, edit_info, derive, recolor, remove):
            buttons.addWidget(button)
        buttons.addStretch()
        buttons.addWidget(apply)
        layout.addLayout(buttons)
        entries = []

        def refill():
            entries.clear()
            entries.extend(library.search(search.text(), self.presets.list_presets(), kind.currentData()))
            listing.clear()
            for entry in entries:
                listing.addItem(f"{entry['name']}   [{entry['kind']}]" + ("   (missing file)" if entry["missing"] else ""))
            show()

        def current():
            row = listing.currentRow()
            return entries[row] if 0 <= row < len(entries) else None

        def show():
            entry = current()
            details.setText(entry["detail"] if entry else f"{len(entries)} items. Imported files are copies; originals are untouched.")
            for button in (edit_info, remove):
                button.setEnabled(bool(entry and entry["type"] == "asset"))
            derive.setEnabled(bool(entry and entry["type"] == "asset" and entry["kind"] == "image"))
            recolor.setEnabled(bool(entry and entry["type"] == "asset" and entry["kind"] == "icon"))
            apply.setEnabled(entry is not None)

        def do_import(asset_kind, pattern):
            path, _filter = QFileDialog.getOpenFileName(dialog, f"Import {asset_kind}", "", pattern, options=DIALOG_OPTIONS)
            if not path:
                return
            licence, accepted = QInputDialog.getText(dialog, "Licence / source",
                                                     "Licence or source (e.g. 'CC BY 4.0, freepik.com, author X'):")
            try:
                library.import_file(path, asset_kind, provenance={"license": licence if accepted else ""})
            except (ValueError, OSError) as error:
                self._error("Asset Library", str(error))
            refill()

        def do_edit():
            entry = current()
            if not entry or entry["type"] != "asset":
                return
            asset = next(a for a in library.assets() if a["id"] == entry["id"])
            values = {}
            for key in ("source", "author", "license", "url"):
                text, accepted = QInputDialog.getText(dialog, "Edit Info", f"{key.title()}:",
                                                      text=asset["provenance"].get(key, ""))
                if not accepted:
                    return
                values[key] = text
            tags, accepted = QInputDialog.getText(dialog, "Edit Info", "Tags (comma separated):", text=", ".join(asset["tags"]))
            library.update(asset["id"], provenance=values, tags=tags.split(",") if accepted else None)
            refill()

        def do_derive():
            entry = current()
            if not entry or entry["type"] != "asset" or entry["kind"] != "image":
                return
            from PySide6.QtGui import QImage
            asset = next(a for a in library.assets() if a["id"] == entry["id"])
            picture = QImage(str(library.path(asset)))
            form_dialog = QDialog(dialog)
            form_dialog.setWindowTitle("Crop / Resize Copy")
            form = QFormLayout(form_dialog)
            spins = {}
            for key, value, maximum in (("x", 0, picture.width() - 1), ("y", 0, picture.height() - 1),
                                        ("width", picture.width(), picture.width()), ("height", picture.height(), picture.height()),
                                        ("out_width", picture.width(), 16384), ("out_height", picture.height(), 16384)):
                spin = QSpinBox()
                spin.setRange(0 if key in ("x", "y") else 1, max(1, maximum))
                spin.setValue(value)
                spin.setSuffix(" px")
                spins[key] = spin
                form.addRow({"x": "Crop left", "y": "Crop top", "width": "Crop width", "height": "Crop height",
                             "out_width": "Output width", "out_height": "Output height"}[key], spin)
            form_buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            form_buttons.accepted.connect(form_dialog.accept)
            form_buttons.rejected.connect(form_dialog.reject)
            form.addRow(form_buttons)
            self._derive_dialog = (form_dialog, spins)
            if form_dialog.exec() != QDialog.DialogCode.Accepted:
                return
            v = {key: spin.value() for key, spin in spins.items()}
            crop = (v["x"], v["y"], v["width"], v["height"])
            full = crop == (0, 0, picture.width(), picture.height())
            try:
                library.derive_image(asset["id"], crop=None if full else crop,
                                     size=(v["out_width"], v["out_height"]) if (v["out_width"], v["out_height"]) != crop[2:] else None)
            except ValueError as error:
                self._error("Asset Library", str(error))
            refill()

        def do_recolor():
            entry = current()
            if not entry or entry["type"] != "asset" or entry["kind"] != "icon":
                return
            from PySide6.QtWidgets import QColorDialog
            color = QColorDialog.getColor(QColor(Qt.GlobalColor.white), dialog, "Icon colour",  # The starting choice.
                                          QColorDialog.ColorDialogOption.DontUseNativeDialog)
            if not color.isValid():
                return
            size, accepted = QInputDialog.getInt(dialog, "Icon size", "Width in pixels:", 256, 8, 4096)
            if not accepted:
                return
            try:
                library.recolor_icon(entry["id"], color.name(), size)
            except (ValueError, OSError) as error:
                self._error("Asset Library", str(error))
            refill()

        def do_remove():
            entry = current()
            if entry and entry["type"] == "asset":
                library.remove(entry["id"])
                refill()

        def do_apply():
            entry = current()
            if entry and self.apply_library_asset(entry):
                self.statusBar().showMessage(f"Applied '{entry['name']}' from the Asset Library.")

        search.textChanged.connect(lambda _text: refill())
        kind.currentIndexChanged.connect(lambda _index: refill())
        listing.currentRowChanged.connect(lambda _row: show())
        listing.itemDoubleClicked.connect(lambda _item: do_apply())
        import_lut.clicked.connect(lambda: do_import("lut", "3D LUT (*.cube)"))
        import_image.clicked.connect(lambda: do_import("image", "Images (*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff)"))
        edit_info.clicked.connect(do_edit)
        derive.clicked.connect(do_derive)
        recolor.clicked.connect(do_recolor)
        import_icon.clicked.connect(lambda: do_import("icon", "SVG icon (*.svg)"))
        remove.clicked.connect(do_remove)
        apply.clicked.connect(do_apply)
        refill()
        self._asset_dialog = dialog
        dialog.exec()

    # ----- Module 8: render queue -----
    def queue_export(self) -> None:
        """Export dialog, but the frozen snapshot waits in the render queue."""
        if not self.editor.project.clips:
            self.statusBar().showMessage("Add timeline clips before queuing an export.")
            return
        record = self._hardware_record()
        dialog = ExportDialog(self.editor.project, initial=self._export_initial(record), parent=self,
                              brand_kit_name=self.brand_kit.export_kit_name(), project_path=self.project_path,
                              hardware_record=record)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        values = dict(dialog.settings(), owner=self._export_owner())
        try:
            snapshot = self._export_snapshot(values)
        except ValueError as error:
            self._error("Export", str(error))
            return
        try:
            self.enqueue_export(snapshot, values)
        except ValueError as error:
            self._error("Render Queue", str(error))

    def _export_owner(self) -> str:
        """The project the remembered Export settings belong to (its file, or "" while unsaved, and its name)."""
        return f"{normalized_path(self.project_path) if self.project_path else ''}|{self.editor.project.name}"

    def _export_initial(self, hardware_record=None) -> dict | None:
        """Export Media's remembered values, or None for the starting values (decision X9): another project, or
        this one after its first save, starts from its own name, folder, size and frame rate. The starting values
        tick Fast export when this PC's test ``hardware_record`` confirmed NVENC (export_defaults.starting_encoder)."""
        settings = self._export_settings
        if not settings or settings.get("owner", self._export_owner()) != self._export_owner():
            import export_defaults
            return export_defaults.starting_encoder(self._starting_record(hardware_record))
        return settings

    def _export_snapshot(self, values: dict):
        """The frozen copy an export renders: with the Brand Kit watermark when Export asked for it (the project
        itself never changes)."""
        snapshot = Project.from_dict(self.editor.project.to_dict())
        if values.get("watermark") and values.get("codec", "h264") not in SOUND_EXPORTS:
            snapshot = self.brand_kit.watermarked(snapshot)
        return snapshot

    @property
    def job_queue(self):
        """The job queue (decisions P16 and Q21; job_queue.py), read from <data>/queue.json on first use."""
        if self._job_queue is None:
            from job_queue import JobQueue
            self._job_queue = JobQueue(self.data_dir / "queue.json")
        return self._job_queue

    @property
    def render_queue(self) -> list[dict]:
        """The queued items in order (dicts with status, title, progress, message ...; see job_queue.py)."""
        return self.job_queue.items

    def _migrate_model_settings(self) -> list:
        """model_catalog.migrate_settings_file on this data folder: the status-bar sentences for each retired model
        that was replaced (or must be chosen again). A failure never stops the start-up."""
        try:
            import model_catalog
            return list(model_catalog.migrate_settings_file(self.data_dir))
        except Exception:  # noqa: BLE001 - a damaged table or file must not stop Cutroom from opening.
            logging.getLogger("cutroom").exception("The AI model settings could not be checked for retired models")
            return []

    def _announce_model_migration(self) -> None:
        """At start-up: say which saved AI model stopped working and what Cutroom uses now."""
        try:
            self.statusBar().showMessage(" ".join(self.model_migration_messages))
        except RuntimeError:  # The window was closed before the start-up timer ran.
            return

    def _announce_job_queue(self) -> None:
        """At start-up: say that queued work waits, and what was interrupted. The queue never starts by itself."""
        try:
            queue = self.job_queue
            waiting = queue.count("waiting", "paused")
            if not waiting:
                return
            interrupted = (f" Cutroom closed while '{queue.interrupted[0]['title']}' was running; it waits again."
                           if queue.interrupted else "")
            self.statusBar().showMessage(f"{waiting} queued job(s) wait in File > Render Queue.{interrupted}")
        except RuntimeError:  # The window was closed before the start-up timer ran.
            return

    def enqueue_export(self, snapshot, values) -> dict:
        destination = Path(values["path"])
        if self.project_path and normalized_path(destination) == normalized_path(self.project_path):
            raise ValueError("Choose an output filename separate from your project file.")
        if any(item["kind"] == "export"
               and normalized_path(Path(item["settings"]["values"]["path"])) == normalized_path(destination)
               for item in self.render_queue if item["status"] in ("waiting", "running", "paused")):
            raise ValueError("That output file is already in the queue.")
        # Saved as JSON (queue.json), so the queue and its frozen project survive a restart.
        settings = {"values": json.loads(json.dumps(dict(values), default=str)), "project": snapshot.to_dict()}
        item = self.job_queue.add("export", f"{snapshot.name} -> {destination.name}", settings)
        self.statusBar().showMessage(f"Queued: {item['title']} ({self.job_queue.count('waiting')} waiting).")
        return item

    def start_render_queue(self) -> None:
        """Start, or resume, the queue: paused items wait again, then the first waiting item runs (decision P16)."""
        queue = self.job_queue
        queue.resume()
        if self._queue_running:
            self._update_queue_status()
            return
        if self.job:
            self.statusBar().showMessage("Wait for the current job; the queue starts after it.")
            return
        if not queue.has("waiting"):
            self.statusBar().showMessage("Nothing waits in the render queue.")
            return
        self._queue_running = True
        self._run_next_in_queue()

    def pause_render_queue(self) -> None:
        """Pause: the running item finishes, then the queue waits; the waiting items wait for Resume."""
        paused = self.job_queue.pause()
        running = self._queue_item is not None
        self._queue_running = False
        if running:
            self.statusBar().showMessage("The render queue pauses after the running item.")
            self._update_queue_status()
        else:
            self.statusBar().showMessage("The render queue is paused." if paused else "Nothing waits in the queue.")
            self._queue_stopped()

    def cancel_queue_item(self, item_id: str) -> bool:
        """Cancel one item: the running one stops (the queue goes on with the next), a waiting one never runs."""
        item = self.job_queue.find(item_id)
        if item is None:
            return False
        if item is self._queue_item and self.job:
            self._queue_cancel_only_item = True
            self.job.cancel()
            return True
        if item["status"] in ("waiting", "paused"):
            self.job_queue.cancel(item)
            return True
        return False

    def remove_queue_item(self, item_id: str) -> bool:
        """Take an item out of the queue (never the running one: cancel it first)."""
        return self.job_queue.remove(item_id)

    def move_queue_item(self, item_id: str, step: int) -> bool:
        """Move an item up (step -1) or down (step 1): the queue runs from the top."""
        return self.job_queue.move(item_id, step)

    def retry_queue_item(self, item_id: str) -> bool:
        """A failed or cancelled item waits again; it runs when its turn comes (start the queue if it is stopped)."""
        return self.job_queue.retry(item_id)

    def clear_finished_queue_items(self) -> int:
        return self.job_queue.clear_finished()

    def set_queue_when_done(self, choice: str) -> None:
        """What happens when the whole queue has run: "nothing" or "close" (close Cutroom). Never a shutdown."""
        from job_queue import WHEN_DONE
        if choice not in WHEN_DONE:
            raise ValueError(f"When done must be one of: {', '.join(WHEN_DONE)}.")
        self._queue_when_done = choice

    def _run_next_in_queue(self) -> None:
        if not self._queue_running or self.job:
            return
        queue = self.job_queue
        while True:  # An item refused before it starts fails at once; the next one gets its turn.
            item = queue.next_waiting()
            if item is None:
                self._queue_running = False
                self.statusBar().showMessage(f"Render queue finished: {queue.count('done')} done, "
                                             f"{queue.count('failed')} failed.")
                self._queue_stopped(finished=True)
                return
            if self._start_queue_item(item):
                return

    def _start_queue_item(self, item: dict) -> bool:
        """Start one export item as the window's one active job. False when it was refused (and marked failed)."""
        from job_queue import FINISHED
        queue = self.job_queue
        queue.start(item)
        self._queue_item = item
        values = dict(item["settings"]["values"])
        destination = Path(values["path"])
        try:
            snapshot = Project.from_dict(item["settings"]["project"])
            if normalized_path(destination) in self._protected_outputs():
                raise ValueError("The output is now a source or project file. Choose another export filename.")
            work, sound_only = export_work(snapshot, destination, values, overwrite=bool(values.get("overwrite")),
                                           content_policy=self.content_policy, encoder=self._export_encoder)
            import export_audit  # R21: a queued project is frozen, so its project part is checked, not repaired.
            before = (export_audit.project_report(snapshot, self._export_audit_rules())
                      if export_audit.audited(values) else None)
            notes = getattr(work, "notes", {})  # The hardware fallback's sentence, filled while the work runs.
            work = self._audited_work(work, snapshot, values, before)
        except Exception as error:  # A broken item never stops the rest (decision P16).
            logging.getLogger("cutroom").warning("Queued export refused: %s", error)
            queue.fail(item, f"Refused before rendering: {error}")
            self._queue_item = None
            return False
        self._export_settings = values
        self._last_export = (snapshot, destination, bool(values.get("overwrite")))
        self._queue_awake.hold()
        place = queue.count(*FINISHED) + 1
        self._start_job(work, lambda result: self._export_succeeded(destination, result, source="queue",
                                                                    note=notes.get("fallback", ""),
                                                                    parts=notes.get("parts")),
                        f"Queue {place} of {len(queue.items)}: "
                        + ("exporting the sound" if sound_only else "exporting") + f" {item['title']}", "export")
        if self.job is None:
            queue.fail(item, "Refused before rendering.")
            self._queue_item = None
            return False
        self.job.progress.connect(self._queue_progress)
        self._update_queue_status()
        return True

    def _queue_progress(self, value: int) -> None:
        item = self._queue_item
        if item is not None and self.job_queue.set_progress(item, value):
            self._update_queue_status()

    def _queue_item_cancelled(self) -> None:
        """The running item's job was cancelled: by Cancel Item (the queue goes on) or the status bar (it stops)."""
        if self._queue_cancel_only_item:
            self._queue_cancel_only_item = False
            self.job_queue.cancel(self._queue_item, "Cancelled; the queue goes on with the next item.")
        else:
            self.job_queue.cancel(self._queue_item, "Cancelled; the queue was stopped.")
            self._queue_running = False

    def _queue_stopped(self, finished: bool = False) -> None:
        """The queue stopped, paused or ran out: Windows may sleep again (decision Q21)."""
        self._queue_awake.release()
        self._update_queue_status()
        if finished and self._queue_when_done == "close":
            self._queue_when_done = "nothing"
            QTimer.singleShot(0, self.close)  # The usual close: unsaved changes are still asked about.

    def _update_queue_status(self) -> None:
        """The status bar's "Queue: 2 of 5, 40 %" while a queued item runs; hidden otherwise."""
        text = self.job_queue.summary() if self._job_queue is not None else ""
        if text and not self._queue_running:
            text += " (the queue pauses after this one)"
        if self._queue_label is None:
            if not text:
                return
            self._queue_label = QLabel()
            self.statusBar().addPermanentWidget(self._queue_label)
        self._queue_label.setText(text)
        self._queue_label.setVisible(bool(text))

    def show_render_queue(self) -> None:
        from ui_kit import hint
        queue = self.job_queue
        dialog = QDialog(self)
        dialog.setWindowTitle("Render Queue")
        dialog.resize(760, 420)
        layout = QVBoxLayout(dialog)
        note = hint("")
        layout.addWidget(note)
        listing = QListWidget()
        layout.addWidget(listing, 1)
        edit_row, run_row = QHBoxLayout(), QHBoxLayout()
        up, down = QPushButton("Move Up"), QPushButton("Move Down")
        retry, cancel = QPushButton("Retry"), QPushButton("Cancel Item")
        remove, clear = QPushButton("Remove"), QPushButton("Clear Finished")
        for button in (up, down, retry, cancel, remove, clear):
            edit_row.addWidget(button)
        edit_row.addStretch()
        when_done = QComboBox()
        when_done.addItem("Do nothing", "nothing")
        when_done.addItem("Close Cutroom", "close")
        when_done.setCurrentIndex(max(0, when_done.findData(self._queue_when_done)))
        when_done.setToolTip("What happens when every item has run. Cutroom never shuts down or sleeps the PC.")
        pause, start = QPushButton("Pause"), QPushButton("Start Queue")
        pause.setToolTip("The running item finishes, then the queue waits until you press Resume.")
        start.setProperty("primary", True)
        run_row.addWidget(QLabel("When done:"))
        run_row.addWidget(when_done)
        run_row.addStretch()
        run_row.addWidget(pause)
        run_row.addWidget(start)
        layout.addLayout(edit_row)
        layout.addLayout(run_row)

        def selected() -> dict | None:
            entry = listing.currentItem()
            return queue.find(entry.data(Qt.ItemDataRole.UserRole)) if entry else None

        def line(number: int, item: dict) -> str:
            text = f"{number}. [{item['status']}] {item['title']}"
            if item["status"] == "running":
                text += f" - {item['progress']} %"
            return text + (f"  - {item['message']}" if item["message"] else "")

        filling = [False]  # Rebuilding the list moves its current row, which asks for another refill.

        def refill():
            if filling[0]:
                return
            filling[0] = True
            try:
                fill()
            finally:
                filling[0] = False

        def fill():
            chosen = selected()
            ids = [item["id"] for item in queue.items]
            if [listing.item(row).data(Qt.ItemDataRole.UserRole) for row in range(listing.count())] != ids:
                listing.clear()
                for item_id in ids:
                    entry = QListWidgetItem()
                    entry.setData(Qt.ItemDataRole.UserRole, item_id)
                    listing.addItem(entry)
                if chosen is not None and chosen["id"] in ids:
                    listing.setCurrentRow(ids.index(chosen["id"]))
            for row, item in enumerate(queue.items):
                listing.item(row).setText(line(row + 1, item))
            chosen = selected()
            status = chosen["status"] if chosen else ""
            index = queue.items.index(chosen) if chosen else -1
            up.setEnabled(index > 0)
            down.setEnabled(0 <= index < len(queue.items) - 1)
            retry.setEnabled(status in ("failed", "cancelled"))
            cancel.setEnabled(status in ("waiting", "paused", "running"))
            remove.setEnabled(bool(status) and status != "running")
            clear.setEnabled(queue.has("done", "failed", "cancelled"))
            start.setText("Resume" if queue.has("paused") else "Start Queue")
            start.setEnabled(queue.has("waiting", "paused") and not self._queue_running)
            pause.setEnabled(self._queue_running or queue.has("waiting"))
            words = []
            interrupted = [item["title"] for item in queue.interrupted if item in queue.items]
            if interrupted:
                words.append("Cutroom closed while this was running; it waits to run again: "
                             + ", ".join(interrupted) + ".")
            if queue.has("paused"):
                words.append("The queue is paused: press Resume to go on.")
            if not queue.items:
                words.append("Nothing is queued. Use File > Add Export to Render Queue.")
            words.append("Items run one at a time, in order; a failed item never stops the rest. "
                         "The PC stays awake while the queue runs.")
            note.setText(" ".join(words))

        def act(action):
            def run():
                item = selected()
                if item is not None:
                    action(item["id"])
                refill()
            return run
        up.clicked.connect(act(lambda item_id: self.move_queue_item(item_id, -1)))
        down.clicked.connect(act(lambda item_id: self.move_queue_item(item_id, 1)))
        retry.clicked.connect(act(self.retry_queue_item))
        cancel.clicked.connect(act(self.cancel_queue_item))
        remove.clicked.connect(act(self.remove_queue_item))
        clear.clicked.connect(lambda: (self.clear_finished_queue_items(), refill()))
        start.clicked.connect(lambda: (self.start_render_queue(), refill()))
        pause.clicked.connect(lambda: (self.pause_render_queue(), refill()))
        when_done.currentIndexChanged.connect(lambda _index: self.set_queue_when_done(when_done.currentData()))
        listing.currentRowChanged.connect(lambda _row: refill())
        timer = QTimer(dialog)
        timer.timeout.connect(refill)
        timer.start(500)
        refill()
        self._queue_dialog = dialog
        dialog.exec()

    def export_png_sequence(self) -> None:
        """File > Export PNG Sequence: numbered RGBA PNGs of the whole timeline in a NEW folder."""
        from image_sequence import export_png_sequence
        if self.job:
            self.statusBar().showMessage("Wait for the current job before exporting.")
            return
        if not self.editor.project.clips:
            self.statusBar().showMessage("Add timeline clips before exporting.")
            return
        parent = QFileDialog.getExistingDirectory(self, "Export PNG Sequence into folder", "", options=DIALOG_OPTIONS)
        if not parent:
            return
        base = f"{self.editor.project.name} frames"
        name, number = base, 2
        while (Path(parent) / name).exists():
            name, number = f"{base} ({number})", number + 1
        snapshot = Project.from_dict(self.editor.project.to_dict())

        def done(folder):
            count = len(list(Path(folder).glob("*.png")))
            self.statusBar().showMessage(f"{count} transparent PNG frames written to {folder}.")
        self._start_job(lambda cancel, progress: export_png_sequence(snapshot, parent, name, cancel_event=cancel,
                                                                     progress=progress),
                        done, "Exporting PNG sequence", "sequence")

    def export_frame_png(self, transparent: bool) -> None:
        """File > Export Frame as PNG: the frame at the playhead at full sequence size."""
        from media_engine import render_frame
        if self.job:
            self.statusBar().showMessage("Wait for the current job before exporting a frame.")
            return
        if not self.editor.project.clips:
            self.statusBar().showMessage("Add timeline clips before exporting a frame.")
            return
        path, _filter = QFileDialog.getSaveFileName(self, "Export Frame as PNG",
                                                    f"{self.editor.project.name} {time_text(self._playhead_ms).replace(':', '-')}.png",
                                                    "PNG image (*.png)", options=DIALOG_OPTIONS)
        if not path:
            return
        target = Path(path) if Path(path).suffix.lower() == ".png" else Path(f"{path}.png")
        overwrite = False
        if target.exists():
            if QMessageBox.question(self, "Replace PNG", f"'{target.name}' exists. Replace it?",
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                self.statusBar().showMessage("Frame export cancelled. The existing file was kept.")
                return
            overwrite = True
        snapshot = Project.from_dict(self.editor.project.to_dict())
        position = min(self._playhead_ms, max(0, snapshot.duration_ms - 1))

        def done(result):
            self.statusBar().showMessage(f"Frame saved{' with transparency' if transparent else ''}: {result}")
        self._start_job(lambda cancel, _progress: render_frame(snapshot, position, target, cancel_event=cancel,
                                                               overwrite=overwrite, transparent=transparent),
                        done, "Exporting frame", "frame")

    def export_mp4(self) -> None:
        if self.job:
            self.statusBar().showMessage("Wait for the current media job before exporting.")
            return
        if not self.editor.project.clips:
            self.statusBar().showMessage("Add timeline clips before exporting.")
            return
        record = self._hardware_record()
        dialog = ExportDialog(self.editor.project, initial=self._export_initial(record), parent=self,
                              brand_kit_name=self.brand_kit.export_kit_name(), project_path=self.project_path,
                              hardware_record=record)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        values = dialog.settings()
        self._export_settings = dict(values, owner=self._export_owner())
        destination = Path(values["path"])
        if self.project_path and normalized_path(destination) == normalized_path(self.project_path):
            self._error("Export", "Choose an output filename separate from your project file.")
            return
        before = self._audit_before_export(values)  # R21: may move text, as one undo step.
        # The fixed snapshot keeps retry identical even while editing continues.
        try:
            snapshot = self._export_snapshot(values)
        except ValueError as error:
            self._error("Export", str(error))
            return
        self._export_pre_audit = before
        self._last_export = (snapshot, destination, bool(values["overwrite"]))
        self._render_export()

    def edit_overnight(self) -> None:
        """Auto Edit > Edit Videos Overnight...: a queue of videos, each edited the way the Vidu chat does, saved,
        exported and checked one after another; REPORT.md in the output folder (vidu_overnight.py)."""
        import vidu_overnight
        runner = getattr(self, "_overnight", None)
        if runner is not None and runner.running:
            self.statusBar().showMessage("The overnight queue is already running.")
            return
        if self.job or not self._confirm_unsaved():
            return
        store = vidu_overnight.QueueStore(self.data_dir)
        dialog = vidu_overnight.OvernightDialog(store, vidu_overnight.default_output_folder(), self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._overnight = vidu_overnight.Runner(self, store)
        self._overnight.start()

    IN_FOLDER_FILE = "in_folder.json"

    def toggle_in_folder(self, on: bool | None = None) -> None:
        """Auto Edit > Edit Every Video Put in 'Cutroom In' (request 133): while on, Cutroom looks at
        Videos\\Cutroom In every 30 seconds; each new video is edited with no words (his standing order), saved and
        exported into Videos\\Cutroom Out, one after another (vidu_overnight.InFolder + Runner). The choice is kept."""
        import vidu_overnight
        on = self.in_folder_action.isChecked() if on is None else bool(on)
        self.in_folder_action.setChecked(on)
        try:
            (Path(self.data_dir) / self.IN_FOLDER_FILE).write_text(json.dumps({"on": on}), encoding="utf-8")
        except OSError:
            pass
        timer = getattr(self, "_in_timer", None)
        if not on:
            if timer is not None:
                timer.stop()
            self.statusBar().showMessage("Cutroom no longer edits the videos put in 'Cutroom In'.")
            return
        folder = vidu_overnight.in_folder()
        folder.mkdir(parents=True, exist_ok=True)
        vidu_overnight.out_folder().mkdir(parents=True, exist_ok=True)
        if timer is None:
            self._in_timer = timer = QTimer(self)
            timer.setInterval(vidu_overnight.IN_LOOK_MS)
            timer.timeout.connect(self._look_in_folder)
        self._in_watch = vidu_overnight.InFolder(folder, vidu_overnight.QueueStore(self.data_dir))
        timer.start()
        self.statusBar().showMessage(f"Put videos in {folder}; the edits come out in {vidu_overnight.out_folder()}.")
        self._look_in_folder()

    def _look_in_folder(self) -> None:
        import vidu_overnight
        watch = getattr(self, "_in_watch", None)
        if watch is None:
            return
        watch.store.load()  # The overnight dialog may have changed the queue meanwhile.
        added = watch.take()
        if not self.start_queue() and added:
            self.statusBar().showMessage(f"{len(added)} new video(s) wait in 'Cutroom In'. Save your project "
                                         "and Vidu starts on them.")

    def start_queue(self) -> bool:
        """Start editing the saved queue's videos left (vidu_overnight.Runner) when Cutroom is free: no edit or job
        running and no unsaved changes (each video replaces the open project). True when it runs (or already ran)."""
        import vidu_overnight
        runner = getattr(self, "_overnight", None)
        if runner is not None and runner.running:
            return True  # It takes the new videos when it comes to them.
        store = vidu_overnight.QueueStore(self.data_dir)
        if not store.left() or self.job or self.editor.dirty:
            return False
        self._overnight = vidu_overnight.Runner(self, store)
        page = getattr(self, "_just_edit", None)
        if page is not None:
            self._overnight.progress.connect(page.progress_line.emit)
        return bool(self._overnight.start())

    def show_just_edit(self) -> None:
        """File > Just Edit (request 133, the start screen): drop videos, get them back edited (just_edit.py)."""
        import just_edit
        import vidu_overnight
        page = getattr(self, "_just_edit", None)
        if page is None:
            page = self._just_edit = just_edit.JustEditWindow(
                vidu_overnight.QueueStore(self.data_dir), start=self.start_queue,
                open_project=self._open_from_just_edit, show_editor=self._show_editor_window, parent=self)
            runner = getattr(self, "_overnight", None)
            if runner is not None:
                runner.progress.connect(page.progress_line.emit)
        page.refresh(force=True)
        page.show()
        page.raise_()
        page.activateWindow()

    def _open_from_just_edit(self, path: str) -> None:
        if path and Path(path).is_file():
            self.open_recent_project(path)
        self._show_editor_window()

    def _show_editor_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _restore_in_folder(self) -> None:
        try:
            on = json.loads((Path(self.data_dir) / self.IN_FOLDER_FILE).read_text(encoding="utf-8")).get("on")
        except (OSError, ValueError, AttributeError):
            on = False
        if on:
            self.toggle_in_folder(True)

    def export_direct(self, reason: str = "Complete Edit", *, _tries: int = 0) -> bool:
        """Direct Final Export (the owner's decision P12): the open sequence exported at once with Export Media's
        starting values (decision X9: export_defaults.direct_settings - "Project Name - date.mp4" beside the project,
        1080p or 2K, the source frame rate, never over another file) and the export audit (R21). The project is
        saved first when it has a file (an unsaved one keeps its recovery copy and stays open). While another media
        job runs it waits for it (a preview job is stopped). False when nothing can be exported."""
        import export_defaults
        if not self.editor.project.clips:
            self.statusBar().showMessage(f"{reason}: nothing to export (the timeline is empty).")
            return False
        if self.job:
            if self._job_kind in ("range", "preview"):
                self.job.cancel()  # A preview of the state before the edit is not worth waiting for.
            if _tries >= 7200:  # About an hour of waiting: stop and say so.
                self.statusBar().showMessage(f"{reason}: the final export did not start because another job is still "
                                             "running. Use File > Export Media when it ends.")
                return False
            if _tries == 0:
                self.statusBar().showMessage(f"{reason}: the final export starts when the current job ends.")
            QTimer.singleShot(500, lambda: self.export_direct(reason, _tries=_tries + 1))
            return True
        values = export_defaults.direct_settings(  # The video's platform (the Publish panel's choice) sets the target.
            self.editor.project, self.project_path,
            platforms=export_defaults.video_platforms(self.data_dir, getattr(self.editor.project, "id", "")),
            hardware_record=self._starting_record(self._hardware_record()))  # NVENC that passed the test, as Export.
        before = self._audit_before_export(values)
        if self.project_path is not None:
            saved = " The project was saved." if self.save() else " The project could not be saved."
        else:
            saved = " The project is not saved yet (File > Save keeps it; the recovery copy holds it meanwhile)."
        self._export_settings = dict(values, owner=self._export_owner())
        destination = Path(values["path"])
        try:
            snapshot = self._export_snapshot(values)
        except ValueError as error:
            self._error("Export", str(error))
            return False
        self._export_pre_audit, self._export_source = before, "direct"
        self._last_export = (snapshot, destination, False)
        self._render_export()
        if self.job is None:
            return False
        self.statusBar().showMessage(f"{reason}: the final export started - {destination}.{saved}")
        return True

    def retry_export(self) -> None:
        if self._last_export and not self.job:
            self._export_settings["error"] = ""
            self._render_export()

    # ----- The export audit (the owner's decision R21; export_audit.py) -----
    def _export_audit_rules(self) -> list:
        """The audit reads the owner's own rules (Vidu's rule store), else the starter rules."""
        import export_audit
        vidu = getattr(self, "vidu", None)
        try:
            return export_audit.audit_rules(vidu.data.rules.effective() if vidu is not None else None)
        except (AttributeError, OSError, ValueError):
            return export_audit.audit_rules()

    def _audit_before_export(self, values: dict) -> dict | None:
        """The audit's project part on the open project, before the snapshot: one repair round as ONE undo step
        (text moved out of the platform buttons), then one recheck. None for a format the audit leaves alone."""
        import export_audit
        if not export_audit.audited(values):
            return None
        revision = self.editor.revision
        try:
            report = export_audit.repair_project(self.editor, self._export_audit_rules())
        except (OSError, ValueError) as error:
            logging.getLogger("cutroom").warning("The export audit's project check failed: %s", error)
            return None
        if self.editor.revision != revision:
            self._refresh()
        return report

    def _audited_work(self, work, snapshot, settings: dict, before: dict | None):
        """The export's work followed, in the same job, by the audit's file part (one repair, one recheck). The
        job's result becomes the audit's report (a dict) when a file was written."""
        import export_audit
        facts = export_audit.facts_for(snapshot, settings)
        rules = self._export_audit_rules()

        def audited(cancel, progress):
            written = work(cancel, progress)
            if not written or not Path(written).is_file():
                return written
            if callable(progress):
                progress("The export audit is checking the file...")
            loudness = getattr(work, "loudness", None)  # The export's own loudness pass: the audit reads its report.
            after = export_audit.audit_file(written, dict(facts, loudness=loudness) if loudness else facts, rules,
                                            cancel=cancel)
            return export_audit.combine(before, after)
        return audited

    def _protected_outputs(self) -> set:
        """The files no export may write over: the project's sources and the project file (normalized paths)."""
        protected = [source.path for source in self.editor.project.sources if source.path]
        if self.project_path:
            protected.append(str(self.project_path))
        return {normalized_path(path) for path in protected}

    def _render_export(self) -> None:
        snapshot, destination, overwrite = self._last_export
        before = self.__dict__.pop("_export_pre_audit", None)  # Used once: a retry does not repeat its sentence.
        source = self.__dict__.pop("_export_source", "export")
        if normalized_path(destination) in self._protected_outputs():
            self._error("Export", "The output is now a source or project file. Choose another export filename.")
            return
        try:  # The same work as the extensions' api.export (export_project).
            work, sound_only = export_work(snapshot, destination, self._export_settings, overwrite=overwrite,
                                           content_policy=self.content_policy, encoder=self._export_encoder)
        except ValueError as error:
            self._error("Export", str(error))
            return
        notes = getattr(work, "notes", {})  # The hardware fallback's sentence, filled while the work runs.
        work = self._audited_work(work, snapshot, self._export_settings, before)
        self._start_job(
            work,
            lambda result: self._export_succeeded(destination, result, source=source, note=notes.get("fallback", ""),
                                                  parts=notes.get("parts")),
            "Exporting the sequence's sound" if sound_only else "Exporting sequence snapshot", "export",
        )

    def _export_succeeded(self, path: Path, result=None, *, source: str = "export", note: str = "",
                          parts=None) -> None:
        """The export is written. With the audit's report (``result``): the status line says what it repaired,
        the record goes to <data>/export_audits.jsonl, and what is left is a warning beside the work (non-modal)
        offering to keep the export anyway (recorded) or delete it. A queued export never asks: its item says it.
        ``note``: one more sentence (FAST_EXPORT_FALLBACK when the graphics chip failed and software exported).
        ``parts``: every file of an export written in parts (WhatsApp, R17); the message names each one and the
        audit's record is the first file's (the audit checked it)."""
        import export_audit
        report = result if isinstance(result, dict) and "status" in result else None
        queued = self._queue_item is not None
        words = export_audit.summary(report)
        if note:
            words = f"{note} {words}".strip()
        files = [str(part) for part in parts or ()]
        if len(files) > 1:
            path = Path(files[0])
            written = f"{len(files)} files in {path.parent}: " + "; ".join(Path(file).name for file in files)
        else:
            path = Path(files[0]) if files else path
            written = str(path)
        if queued:
            self.job_queue.finish(self._queue_item, written + (f" - {words}" if words else ""))
        self.open_folder_button.show()
        self.statusBar().showMessage(f"Export complete: {written}" + (f". {words}" if words else ""))
        if report is None or report["status"] == "not_checked":
            return
        try:
            record = export_audit.AuditLog(self.data_dir).add(report, project=self.editor.project, file=path,
                                                              source="queue" if queued else source)
        except OSError as error:
            logging.getLogger("cutroom").warning("The export audit could not be recorded: %s", error)
            record = None
        if report["left"] and not queued and record is not None:
            self._warn_export_audit(record, Path(path))

    def _warn_export_audit(self, record: dict, path: Path) -> None:
        """The problems the audit could not repair, in a box that does not block the work: Keep It Anyway (the
        override is recorded) or Delete the Export. Closing it keeps the file without an override."""
        left = record.get("left") or []
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Export Audit")
        box.setText(f"The export has {len(left)} problem(s) the audit could not repair:\n"
                    + "\n".join(f"- {item['text']}" + (f"\n    Fix: {item['fix']}" if item.get("fix") else "")
                                for item in left[:8])
                    + (f"\n... and {len(left) - 8} more." if len(left) > 8 else ""))
        box.setInformativeText(f"{path.name}\n\nKeep it anyway (Cutroom records that you chose this), or delete it, "
                               "correct the project and export again.")
        keep = box.addButton("Keep It Anyway", QMessageBox.ButtonRole.AcceptRole)
        delete = box.addButton("Delete the Export", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Close)
        box.setWindowModality(Qt.WindowModality.NonModal)

        def clicked(button):
            if button is keep:
                self._answer_export_audit(record, path, "anyway")
            elif button is delete:
                self._answer_export_audit(record, path, "deleted")
        box.buttonClicked.connect(clicked)
        self._export_audit_box = box
        box.show()

    def _answer_export_audit(self, record: dict, path: Path, answer: str) -> None:
        """The owner's answer to the audit's warning: "anyway" records the override (export / publish anyway);
        "deleted" removes the exported file (the project is untouched)."""
        import export_audit
        if answer == "deleted":
            try:
                Path(path).unlink(missing_ok=True)
            except OSError as error:
                self._error("Export Audit", f"The export could not be deleted: {error}")
                return
            import shutil
            import watch_pass
            shutil.rmtree(watch_pass.audit_folder(path), ignore_errors=True)  # The Watch pass's frame strip.
        try:
            export_audit.AuditLog(self.data_dir).answer(record, answer)
        except OSError as error:
            logging.getLogger("cutroom").warning("The export audit's answer could not be recorded: %s", error)
        self.statusBar().showMessage(
            f"Kept anyway: {Path(path).name}. Your choice is recorded with the audit." if answer == "anyway" else
            f"Deleted: {Path(path).name}. Correct the project, then export again.")

    def _open_export_folder(self) -> None:
        if self._last_export:
            destination = self._last_export[1]
            folder = destination.parent if destination.parent.is_dir() else Path.cwd()
            try:
                os.startfile(str(folder))  # Local folder only; no URL is accepted.
            except OSError as error:
                self.statusBar().showMessage(f"Could not open the folder: {error}")

    def _confirm_unsaved(self) -> bool:
        if not self.editor.dirty:
            return True
        answer = QMessageBox.question(
            self, "Unsaved project", "Save your project changes before continuing?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self.save()
        if answer == QMessageBox.StandardButton.Discard:
            self._acknowledge_recovery()
            return True
        return False

    def new_project(self) -> None:
        if self.job or not self._confirm_unsaved():
            return
        self.project_path = None
        self._replace_project(Project.new(), saved=True)
        self.last_save_label.setText("Not saved")

    def open_project(self) -> None:
        if self.job or not self._confirm_unsaved():
            return
        path, _filter = QFileDialog.getOpenFileName(self, "Open Project", "", PROJECT_FILTER, options=DIALOG_OPTIONS)
        if path:
            self._open_project_path(path)

    def _open_project_path(self, path) -> None:
        if path:
            try:
                project = load_project(path)
            except (OSError, ValueError) as error:
                self._error("Open Project", str(error))
                return
            self.project_path = Path(path).resolve()
            self._replace_project(project, saved=True)
            self.last_save_label.setText("Opened saved project")
            self._remember_recent(self.project_path)
            missing = sum(s.media_type != "Graphic" and not Path(s.path).is_file() for s in project.sources)
            if missing:
                self.statusBar().showMessage(f"Opened project. Missing media: {missing}. Select each file and use Relink Selected Media.")

    def _replace_project(self, project: Project, *, saved: bool) -> None:
        self.preview.clear()
        self.source_monitor.clear()
        self.live_preview.cancel()
        self._live_token = None
        self.shuttle_timer.stop()
        self._update_canvas_context()
        self._mode = "source"
        self._preview_revision = -1
        self._playhead_ms = 0
        self._sequence_playheads = {}
        self._sequence_track_heights = {}
        self._heights_sequence = None
        self._selected_source = ""
        self._last_snapshot_revision = -1
        self._last_export = None
        self.retry_button.hide()
        self._vision_armed = False  # Another project: its vision caches fill after an import into it.
        self._vision_timer.stop()
        self.editor.reset(project, saved=saved)
        self.command_journal.start(self.editor, self.project_path)  # A new base: the opened file or the project.
        import frame_server
        frame_server.POOL.close_all()  # Another project: its decoders open on its first paused frame.
        try:  # Person masks nobody references and older than a week go (item 80; question 21 holds the default).
            import subject_isolation
            subject_isolation.prune_masks(subject_isolation.mask_keys(project))
        except (OSError, ValueError):
            pass
        self.timeline.set_selected(None)
        self.timeline.selected_gap = None  # A gap clicked in the project before.
        self.playhead_spin.blockSignals(True)
        self.playhead_spin.setValue(0)
        self.playhead_spin.blockSignals(False)
        self.playhead_edit.set_ms(0)
        self._refresh()
        self._warn_missing_fonts()
        self._check_project_sources()  # Content policy: files never checked (older projects) are checked now.
        self.brand_kit.offer_update()  # A newer version of the project's Brand Kit is offered, never applied silently.
        self.vidu.project_changed()  # The Why tab shows this project's runs.

    def save(self, *, save_as: bool = False) -> bool:
        path = self.project_path
        if path is None or save_as:
            filename, _filter = QFileDialog.getSaveFileName(
                self, "Save Project", str(path or (self.editor.project.name + ".cutroom.json")),
                PROJECT_FILTER, options=DIALOG_OPTIONS,
            )
            if not filename:
                return False
            chosen_path = Path(filename).resolve()
            if not filename.lower().endswith(".json"):
                filename += ".cutroom.json"
            path = Path(filename).resolve()
            if path != chosen_path and path.exists() and not self._confirm_replace(path):
                return False
        try:
            save_project(self.editor.project, path)
        except (OSError, ValueError) as error:
            self._error("Project could not be saved", str(error) + "\nThe previous valid save has been kept.")
            return False
        self.project_path = path
        self._remember_recent(path)
        self.vidu.project_saved()  # Traces of a project saved for the first time move beside its file.
        self.editor.mark_saved()
        self.command_journal.start(self.editor, path)  # Truncated to this save: the file plus the journal = the state.
        self._acknowledge_recovery()
        self.last_save_label.setText("Saved " + datetime.now().strftime("%H:%M:%S"))
        self.statusBar().showMessage(f"Project saved: {path}")
        self._refresh()
        return True

    def _confirm_replace(self, path: Path) -> bool:
        return QMessageBox.question(
            self, "Replace Existing File", f"Replace the existing file?\n{path}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) == QMessageBox.StandardButton.Yes

    def autosave(self, *, checkpoint: bool = False) -> None:
        if self._composition_workspace:
            return self._composition_workspace.autosave(checkpoint=checkpoint)
        if not self.editor.dirty or (not checkpoint and self._last_snapshot_revision == self.editor.revision):
            return
        try:
            self.recovery.snapshot(self.editor.project, str(self.project_path) if self.project_path else None)
            self._last_snapshot_revision = self.editor.revision
            self.statusBar().showMessage("Recovery snapshot saved at " + datetime.now().strftime("%H:%M:%S"))
        except (OSError, ValueError) as error:
            logging.getLogger("cutroom").exception("Autosave failed")
            self.statusBar().showMessage(f"Autosave failed: {error}. Save manually to another writable folder.")

    def _acknowledge_recovery(self) -> None:
        self._acknowledged[self.editor.project.id] = time.time()
        temporary = self._ack_path.with_suffix(".tmp")
        try:
            temporary.write_text(json.dumps(self._acknowledged), encoding="utf-8")
            os.replace(temporary, self._ack_path)
        except OSError:
            logging.getLogger("cutroom").exception("Could not record recovery acknowledgement")

    def _start_screens(self) -> None:
        self._offer_recovery()
        self._offer_resume_complete_edit()
        if self.preferences.show_home_at_start and self.project_path is None and not self.editor.project.sources:
            # Request 133 (1 Dec 2026): the start screen is Just Edit (drop videos, get them back edited); the
            # old Home page stays in File > Home....
            self.show_just_edit()

    def _offer_resume_complete_edit(self) -> None:
        """At start-up, after the recovery offer: a Complete Edit that did not finish (a crash or a close while it
        ran; edit_journal.py) is offered once - Resume, Discard or Later; Auto Edit > Resume Complete Edit... offers
        it again any time. A damaged journal never stops the start."""
        try:
            jobs = self.auto_edit.unfinished_complete_edits()
        except RuntimeError:  # The window was closed before the start-up timer ran.
            return
        if jobs:
            self.auto_edit.resume_complete_edit(jobs[0])

    def show_home(self) -> None:
        """File > Home...: a new video by shape, or a recent project. A separate window; it never blocks."""
        from home_page import HomePage
        page = getattr(self, "_home_page", None)
        if page is None:
            page = self._home_page = HomePage(self.recent_projects.list(),
                                              show_at_start=self.preferences.show_home_at_start, parent=self)
            page.newRequested.connect(self.new_project_shaped)
            page.openRequested.connect(self.open_project)
            page.recentRequested.connect(self.open_recent_project)
            page.showAtStartChanged.connect(self._set_show_home)
        else:
            page.set_recent(self.recent_projects.list())
        page.show()
        page.raise_()
        page.activateWindow()

    def _set_show_home(self, on: bool) -> None:
        from dataclasses import replace
        self.preferences = replace(self.preferences, show_home_at_start=bool(on))
        try:
            save_preferences(self.preferences_path, self.preferences)
        except OSError as error:
            self.statusBar().showMessage(f"The choice could not be saved: {error}")

    def new_project_shaped(self, width: int, height: int) -> None:
        """A new project whose sequence is ``width`` x ``height`` (the Home page's three shapes)."""
        if self.job or not self._confirm_unsaved():
            return
        editor = Editor(Project.new())
        editor.set_sequence_settings(width=int(width), height=int(height), fps=editor.project.fps)
        self.project_path = None
        self._replace_project(editor.project, saved=True)
        self.last_save_label.setText("Not saved")
        self.statusBar().showMessage(f"New project: {width} x {height}. Import media with Ctrl+I.")

    def _fill_recent_menu(self) -> None:
        menu = self.recent_menu
        menu.clear()
        entries = self.recent_projects.list()
        for number, entry in enumerate(entries, start=1):
            action = menu.addAction(f"&{number % 10}  {entry.name}" + ("" if entry.exists else "  (file not found)"))
            action.setToolTip(str(entry.path))
            action.setEnabled(entry.exists)
            action.triggered.connect(lambda _checked=False, path=str(entry.path): self.open_recent_project(path))
        if not entries:
            menu.addAction("No recent projects").setEnabled(False)
        menu.addSeparator()
        clear = menu.addAction("Clear Recent Projects")
        clear.setEnabled(bool(entries))
        clear.triggered.connect(self.recent_projects.clear)

    def open_recent_project(self, path: str) -> None:
        if self.job or not self._confirm_unsaved():
            return
        if not Path(path).is_file():
            self.recent_projects.remove(path)
            self.statusBar().showMessage(f"That project is no longer there: {path}")
            return
        self._open_project_path(path)

    def _remember_recent(self, path) -> None:
        try:
            self.recent_projects.add(path, self.editor.project.name)
        except OSError:
            pass  # The list is a convenience: a full disk never stops an open or a save.

    def _offer_recovery(self) -> None:
        """At start-up: the newest recovery snapshot, or - when it is newer than the snapshot - the command
        journal's commands since the last save (command_journal.py, decision 37): "Replay N commands since your
        last save (until HH:MM)" rebuilds the project from the saved file and the journal as one undo step. A
        snapshot or a journal older than the project's last save or discard is not offered."""
        candidates = [item for item in self.recovery.candidates()
                      if item.modified_time > self._acknowledged.get(item.project_id, 0)]
        snapshot = candidates[0] if candidates else None
        try:
            journals = [item for item in self.command_journal.pending(exclude=(self.editor.project.id,))
                        if item.until > self._acknowledged.get(item.project_id, 0)]
        except (OSError, ValueError):
            journals = []
        journal = journals[0] if journals else None
        if journal is not None and (snapshot is None or journal.until > snapshot.modified_time):
            box = QMessageBox(self)
            box.setWindowTitle("Recover Project")
            box.setText(journal.offer_text())
            replay = box.addButton("Replay", QMessageBox.ButtonRole.AcceptRole)
            restore = (box.addButton("Restore snapshot", QMessageBox.ButtonRole.ActionRole)
                       if snapshot is not None and snapshot.project_id == journal.project_id else None)
            box.addButton("Not now", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is replay:
                self._replay_journal(journal)
            elif restore is not None and box.clickedButton() is restore:
                self.restore_snapshot(snapshot.path)
            return
        if snapshot is not None and QMessageBox.question(
            self, "Recover Project", f"A recovery snapshot is available for {snapshot.name}.\nRestore it as a new "
            "unsaved copy? The manual save will be kept.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        ) == QMessageBox.StandardButton.Yes:
            self.restore_snapshot(snapshot.path)

    def _replay_journal(self, journal) -> bool:
        """Rebuild the journal's project (command_journal.replay: a scratch editor, nothing written) and put the
        result in the window as ONE undo step on top of the saved file; the journal is rewritten so the file plus
        the journal still equal the editor. A command that cannot be replayed stops the replay with its sentence
        and the rest is listed."""
        import command_journal
        try:
            result = command_journal.replay(journal.base_file, journal.path)
        except (OSError, ValueError) as error:
            self._error("Replay commands", str(error))
            return False
        if result.base is None:
            self._error("Replay commands", result.stopped)
            return False
        label = f"Replay {result.count} command{'' if result.count == 1 else 's'}"
        self.project_path = Path(journal.base_file).resolve() if journal.base_file else None
        with self.command_journal.paused():
            self._replace_project(result.base, saved=journal.base_file is not None)
            if result.count:
                with command_layer.source(self.editor, "recovery"), command_layer.group(self.editor, label):
                    self.editor.restore_checkpoint(result.project)
        self.command_journal.start(self.editor, self.project_path, entries=result.replayed, group=label)
        if self.project_path is not None:
            self._remember_recent(self.project_path)
        self.last_save_label.setText(f"Replayed {result.count} - unsaved" if result.count else "Opened saved project")
        until = f" (until {datetime.fromtimestamp(result.until).strftime('%H:%M')})" if result.count else ""
        self.statusBar().showMessage(f"{label}{until}. Save to keep them; Undo takes them all back.")
        if result.stopped:
            QMessageBox.information(self, "Replay stopped", result.stopped + (
                f"\n\nNot replayed ({len(result.left)}):\n{result.left_text()}" if result.left else ""))
        self._refresh()
        return True

    def show_recovery(self) -> None:
        if self.job:
            return
        candidates = self.recovery.candidates()
        if not candidates:
            QMessageBox.information(self, "Recovery Snapshots", "No valid recovery snapshots are available yet.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Restore Recovery Copy")
        dialog.resize(650, 330)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Restore a snapshot as a new unsaved copy. Manual project files are kept."))
        choices = QListWidget()
        for item in candidates:
            stamp = datetime.fromtimestamp(item.modified_time).strftime("%Y-%m-%d %H:%M:%S")
            choices.addItem(f"{stamp} - {item.name}")
        choices.setCurrentRow(0)
        layout.addWidget(choices)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.restore_snapshot(candidates[choices.currentRow()].path)

    def restore_snapshot(self, path: Path) -> bool:
        if self.job or not self._confirm_unsaved():
            return False
        try:
            project, _original_path = self.recovery.load_snapshot(path)
        except (OSError, ValueError) as error:
            self._error("Recover Project", str(error))
            return False
        self.project_path = None
        self._replace_project(project, saved=False)
        self.last_save_label.setText("Recovered copy - use Save As")
        self.statusBar().showMessage("Recovery restored as an unsaved copy. The original manual save is unchanged.")
        return True

    def relink_selected(self) -> None:
        if self.job or not self._selected_source:
            self.statusBar().showMessage("Select a Media Bin file to relink.")
            return
        source_id = self._selected_source
        original = self.editor.project.source(source_id)
        path, _filter = QFileDialog.getOpenFileName(self, f"Relink {original.name}", "", MEDIA_FILE_FILTER, options=DIALOG_OPTIONS)
        if not path:
            return

        def finished(payload):
            source, held = payload
            if self._edit(lambda: self.editor.relink_source(source_id, source)):
                self.statusBar().showMessage("Media relinked. Existing clip positions and source ranges were preserved.")
                if self.source_monitor.source_id == source_id:  # Row 8: the Source monitor plays the new file.
                    self._open_in_source_monitor(self.editor.project.source(source_id))
                if held:
                    self._error("Content check", f"Held until you confirm: {Path(path).name}. The content check "
                                "scored the replacement as borderline. Look at it and, if it is fine, select it "
                                "and use File > Confirm Held Media Content.")

        def work(cancel, _progress):
            from content_policy import PolicyError
            replacement = probe_media(path, original.media_type, cancel_event=cancel)
            if cancel.is_set():
                raise RenderCancelled("Relinking cancelled.")
            # Content policy: the replacement is checked like an import. The relinked source keeps its id, so the
            # clips already placed would otherwise carry the new file past the timeline gate unchecked.
            verdict = self.content_policy.check_file(path, media_type=replacement.media_type,
                                                     duration_ms=replacement.duration_ms)
            if verdict.status == "blocked":
                raise PolicyError("Not relinked: Cutroom does not edit nude or sexually explicit content (content "
                                  "policy).")
            return replacement, verdict.status == "held"
        self._start_job(work, finished, "Checking replacement media", "relink")

    def move_selected_to_bin(self) -> None:
        """Media Bin > Bin: move every selected media item into a (new or existing) bin. One undo."""
        rows = self.media_table.selectionModel().selectedRows()
        ids = [self.media_table.item(row.row(), 0).data(Qt.ItemDataRole.UserRole) for row in rows]
        if not ids:
            self.statusBar().showMessage("Select media in the Media Bin to move it into a bin.")
            return
        existing = sorted({s.bin for s in self.editor.project.sources if s.bin}, key=str.casefold)
        current = self.editor.project.source(ids[0]).bin
        path, accepted = QInputDialog.getItem(self, "Move to Bin", "Bin (use / for sub-bins, empty = top level):",
                                              [current] + [p for p in existing if p != current], 0, True)
        if not accepted:
            return
        moved = []
        if self._edit(lambda: moved.append(self.editor.move_to_bin(ids, path))):
            self.statusBar().showMessage(f"{len(ids)} item(s) moved to {moved[0] or 'the top level'}.")

    def label_selected_media(self) -> None:
        """Media Bin > Label: colour label for every selected media item (one undo)."""
        from project import MEDIA_LABELS
        rows = self.media_table.selectionModel().selectedRows()
        ids = [self.media_table.item(row.row(), 0).data(Qt.ItemDataRole.UserRole) for row in rows]
        if not ids:
            self.statusBar().showMessage("Select media in the Media Bin to label it.")
            return
        names = [("None" if key == "" else key.capitalize()) for key in MEDIA_LABELS]
        choice, accepted = QInputDialog.getItem(self, "Media Label", "Colour label:", names, 0, False)
        if accepted:
            label = list(MEDIA_LABELS)[names.index(choice)]
            if self._edit(lambda: self.editor.set_source_label(ids, label)):
                self.statusBar().showMessage(f"Label {choice} on {len(ids)} media item(s). Search the bin by label name.")

    def rename_selected_clip(self) -> None:
        """Editing Tools > Rename Clip: name this clip instance (media and other clips keep theirs)."""
        clip = self._selected_clip()
        if not clip:
            self.statusBar().showMessage("Select a timeline clip to rename it.")
            return
        source = self.editor.project.source(clip.source_id)
        name, accepted = QInputDialog.getText(self, "Rename Clip", f"Clip name (empty = media name '{source.name}'):",
                                              text=clip.label)
        if accepted and self._edit(lambda: self.editor.rename_clip(clip.id, name)):
            self.statusBar().showMessage("Clip renamed on the timeline. The media item keeps its name.")

    def rename_selected_source(self) -> None:
        if not self._selected_source:
            return
        source = self.editor.project.source(self._selected_source)
        name, accepted = QInputDialog.getText(self, "Rename Media", "Display name (the source path is kept)", text=source.name)
        if accepted:
            self._edit(lambda: self.editor.rename_source(source.id, name))

    def apply_source_range(self) -> None:
        if self._range_source_id():
            source_id = self._range_source_id()
            start, end = round(self.source_in_spin.value() * 1000), round(self.source_out_spin.value() * 1000)
            self._edit(lambda: self.editor.set_source_range(source_id, start, end))

    def add_graphic(self, kind: str = "text") -> None:
        project = self.editor.project
        if kind == "noise":
            # A full-frame textured background (dark -> light shading) behind titles.
            graphic = Graphic(kind="noise", text="", x=0, y=0, width=project.width, height=project.height,
                              color="#1b2230", gradient_color="#4a5878", noise_scale=max(16.0, project.width * 0.12))
        elif kind == "particles":
            # Full-frame falling particles (snow by default; raise the speed / gravity for sparks).
            graphic = Graphic(kind="particles", text="", x=0, y=0, width=project.width, height=project.height,
                              color="#ffffff", gradient_color="#cfe6ff", particle_count=250,
                              particle_size=max(2.0, project.height * 0.006), particle_speed=project.height * 0.08,
                              particle_gravity=project.height * 0.02, particle_spread=1.0, particle_life=6.0)
        else:
            graphic = Graphic(
                kind=kind, text="Name / Lower third" if kind == "text" else "",
                x=project.width * 0.06, y=project.height * 0.75,
                width=project.width * 0.88, height=project.height * 0.16,
                font_size=max(12, project.height * 0.055), color="#ffffff" if kind == "text" else "#397ec4",
                background="#242830" if kind == "text" else "",
            )
        dialog = GraphicDialog(graphic, name="Lower Third" if kind == "text" else ("Noise background" if kind == "noise" else kind.title()),
                               start_ms=self._playhead_ms, tracks=project.tracks, parent=self)
        if kind == "particles":
            dialog.duration.setValue(max(dialog.duration.value(), 10.0))
        if dialog.exec() == QDialog.DialogCode.Accepted:
            clip_id = None
            def create():
                nonlocal clip_id
                clip_id = self.editor.add_graphic(
                    dialog.graphic(), dialog.track.currentData(), start_ms=round(dialog.start.value() * 1000),
                    duration_ms=round(dialog.duration.value() * 1000), name=dialog.name.text(),
                )
            if self._edit(create):
                self.timeline.set_selected(clip_id)
                self.show_inspector()

    def _selected_path_graphic(self):
        """(clip, graphic) of the selected Bezier path clip, else (None, None) with a status message."""
        clip = self._selected_clip()
        if clip and not clip.is_group:
            source = self.editor.project.source(clip.source_id)
            if source.media_type == "Graphic" and source.graphic is not None and source.graphic.kind == "path":
                return clip, source.graphic
        self.statusBar().showMessage("Select a Bezier path clip (Add Bezier Path) to keyframe its shape.")
        return None, None

    def keyframe_shape_path(self) -> None:
        """Picture and Motion > Keyframe Shape Path at Playhead: the path's current nodes become
        a keyframe at the playhead's time on the clip's own clock; the shape then moves from
        keyframe to keyframe (After Effects path animation), rendered frame by frame."""
        clip, graphic = self._selected_path_graphic()
        if clip is None:
            return
        if not clip.start_ms <= self._playhead_ms < clip.end_ms:
            self.statusBar().showMessage("Put the playhead inside the path clip, then keyframe its shape.")
            return
        import dataclasses
        time_ms = clip.in_ms + round((self._playhead_ms - clip.start_ms) * getattr(clip, "speed", 1.0))
        # path_points are the nodes being edited (dialog / handles); each keyframe stores a copy
        # of them at a time of the path's own clock, replacing one already at that time.
        keyframes = [entry for entry in graphic.path_keyframes if entry[0] != time_ms]
        keyframes.append([time_ms, [list(map(float, node)) for node in graphic.path_points]])
        keyframes.sort(key=lambda entry: entry[0])
        updated = dataclasses.replace(graphic, path_keyframes=keyframes)
        if self._edit(lambda: self.editor.update_graphic(clip.id, updated)):
            count = len(keyframes)
            self.statusBar().showMessage(f"Shape keyframe at {time_ms / 1000:.2f} s of the path ({count} keyframe{'s' if count != 1 else ''}). "
                                         "Move the nodes (More… in Text / Shape), move the playhead and keyframe again; "
                                         "the shape glides between them.")

    def clear_shape_path_keyframes(self) -> None:
        clip, graphic = self._selected_path_graphic()
        if clip is None:
            return
        if not graphic.path_keyframes:
            self.statusBar().showMessage("This path has no shape keyframes.")
            return
        import dataclasses
        if self._edit(lambda: self.editor.update_graphic(clip.id, dataclasses.replace(graphic, path_keyframes=[]))):
            self.statusBar().showMessage("Shape keyframes removed; the path keeps its current nodes.")

    MATTE_CHOICES = (("Off", ""), ("Alpha matte (track above)", "alpha"), ("Alpha inverted", "alpha_inverted"),
                     ("Luma matte (brightness of track above)", "luma"), ("Luma inverted", "luma_inverted"))

    def track_matte_dialog(self) -> None:
        """Picture and Motion > Track Matte: the selected clip's track uses the video track above as its matte."""
        clip = self._selected_clip()
        if not clip or self.editor.project.track(clip.track_id).kind != "Video":
            self.statusBar().showMessage("Select a picture clip; its track will use the video track above as a matte.")
            return
        track = self.editor.project.track(clip.track_id)
        labels = [label for label, _mode in self.MATTE_CHOICES]
        current = [mode for _label, mode in self.MATTE_CHOICES].index(track.matte_mode)
        choice, accepted = QInputDialog.getItem(
            self, "Track Matte", f"{track.name} shows only where the video track directly above it allows. "
            "The matte track itself is not shown.", labels, current, False)
        if accepted:
            mode = dict(self.MATTE_CHOICES)[choice]
            if self._edit(lambda: self.editor.set_track_matte(track.id, mode)):
                self.statusBar().showMessage(f"Track matte on {track.name}: {choice}. One undo step.")

    def auto_white_balance(self) -> None:
        """Picture and Motion > Auto White Balance: neutralise the selected clip's colour cast."""
        clip = self._selected_clip()
        if self.job:
            self.statusBar().showMessage("Wait for the current job before balancing colour.")
            return
        if not clip or self.editor.project.track(clip.track_id).kind != "Video":
            self.statusBar().showMessage("Select a picture clip to white-balance.")
            return
        snapshot = Project.from_dict(self.editor.project.to_dict())
        clip_id = clip.id
        from shot_match import auto_white_balance_params

        def done(params):
            if self._edit(lambda: self.editor.apply_color_match(clip_id, params)):
                self.statusBar().showMessage("Auto white balance added as a Color Wheels effect (first in the stack). "
                                             "Adjust or bypass it; one undo removes it.")
        self._start_job(lambda cancel, _progress: auto_white_balance_params(snapshot, clip_id, cancel_event=cancel),
                        done, "Balancing colour", "match")

    def match_colour_dialog(self) -> None:
        """Picture and Motion > Match Colour: grade the selected clip to look like a chosen reference clip."""
        clip = self._selected_clip()
        project = self.editor.project
        if self.job:
            self.statusBar().showMessage("Wait for the current job before matching colour.")
            return
        if not clip or project.track(clip.track_id).kind != "Video":
            self.statusBar().showMessage("Select the picture clip to correct, then choose its colour reference.")
            return
        candidates = [c for c in sorted(project.clips, key=lambda c: c.start_ms)
                      if c.id != clip.id and not c.is_group and project.track(c.track_id).kind == "Video"
                      and project.source(c.source_id).media_type in ("Video", "Image")]
        if not candidates:
            self.statusBar().showMessage("Add another picture clip to use as the colour reference.")
            return
        names = [f"{c.label or project.source(c.source_id).name}  ({time_text(c.start_ms)}, "
                 f"{project.track(c.track_id).name})" for c in candidates]
        choice, accepted = QInputDialog.getItem(self, "Match Colour", "Make the selected clip look like:",
                                                names, 0, False)
        if not accepted:
            return
        reference = candidates[names.index(choice)]
        snapshot = Project.from_dict(project.to_dict())
        target_id = clip.id
        from shot_match import match_params

        def done(params):
            if self._edit(lambda: self.editor.apply_color_match(target_id, params)):
                self.statusBar().showMessage("Colour matched: a Color Wheels effect was added first in the stack. "
                                             "Adjust or bypass it in Picture and Motion; one undo removes it.")
        self._start_job(lambda cancel, _progress: match_params(snapshot, target_id, reference.id, cancel_event=cancel),
                        done, "Matching colour", "match")

    def add_adjustment_layer(self) -> None:
        """Picture and Motion > Add Adjustment Layer: 5 s at the playhead on a new top track."""
        created = []
        if self._edit(lambda: created.append(self.editor.add_adjustment_layer(self._playhead_ms, 5000))):
            self.timeline.set_selected(created[0])
            self.statusBar().showMessage("Adjustment layer added (5 s). Add effects to it; they change every "
                                         "layer below while it lasts. Trim it like any clip.")

    def edit_graphic(self, clip_id: str) -> None:
        """Double-click on the monitor: edit the title in the Picture and Motion panel (no dialog)."""
        if not self._graphic_editable(clip_id):
            return
        self.timeline.set_selected(clip_id)
        self.show_inspector()
        self.effects_panel.focus_graphic_text()
        self.statusBar().showMessage("Edit the title in Picture and Motion: text, font, size, position and colours apply "
                                     "as you change them. Drag it on the monitor to move it.")

    def _graphic_editable(self, clip_id: str) -> bool:
        clip = self.editor.project.clip(clip_id)
        if clip.is_group:
            self.show_inspector()
            self.statusBar().showMessage("Edit or animate the visual group's Transform in Picture and Motion.")
            return False
        source = self.editor.project.source(clip.source_id)
        if source.is_composition:
            self.timeline.set_selected(clip_id)
            self.open_selected_composition()
            return False
        if source.graphic is None:
            return False
        if source.graphic.kind == "adjustment":
            self.statusBar().showMessage("An adjustment layer has no text or shape. Add effects to it in Picture and Motion.")
            return False
        return True

    def edit_graphic_dialog(self, clip_id: str) -> None:
        """The panel's dialog button: the full form (name, vector path nodes)."""
        if not self._graphic_editable(clip_id):
            return
        source = self.editor.project.source(self.editor.project.clip(clip_id).source_id)
        dialog = GraphicDialog(source.graphic, name=source.name, parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._edit(lambda: self.editor.update_graphic(clip_id, dialog.graphic(), name=dialog.name.text()))

    def slip_selected(self) -> None:
        clip = self._selected_clip()
        if clip:
            delta, accepted = QInputDialog.getDouble(self, "Slip Clip", "Source offset change (seconds)", 0, -604800, 604800, 3)
            if accepted:
                self._edit(lambda: self.editor.slip_clip(clip.id, round(delta * 1000)))

    def roll_selected(self) -> None:
        clip = self._selected_clip()
        if clip:
            self._edit(lambda: self.editor.roll_edit(clip.id, self._playhead_ms))

    def slide_selected(self) -> None:
        clip = self._selected_clip()
        if clip:
            delta, accepted = QInputDialog.getDouble(self, "Slide Clip", "Timeline position change (seconds)", 0, -604800, 604800, 3)
            if accepted:
                self._edit(lambda: self.editor.slide_clip(clip.id, round(delta * 1000)))

    def ripple_trim_selected(self) -> None:
        """Editing Tools > Ripple Trim to In / Out...: type the selected clip's media In and Out as timecode; the
        clip keeps its start and the clips after it move to close (or open) the space - one undo. (It read the
        bottom row's In / Out boxes, which the Properties panel replaced in step 16.)"""
        clip = self._selected_clip()
        if not clip:
            self.statusBar().showMessage("Select a clip to ripple-trim.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Ripple Trim to In / Out")
        form = QFormLayout(dialog)
        fields = {}
        for key, label, value in (("in", "Media In", clip.in_ms), ("out", "Media Out", clip.out_ms)):
            edit = TimecodeEdit(fps=self.editor.project.fps, ms=value)
            edit.setObjectName(f"ripple_{key}")
            edit.setAccessibleName(label)
            form.addRow(label, edit)
            fields[key] = edit
        note = QLabel("The clip keeps its start; the clips after it move with its new end.")
        note.setProperty("role", "hint")
        note.setWordWrap(True)
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        in_ms, out_ms = fields["in"].ms(), fields["out"].ms()
        self.autosave(checkpoint=True)
        self._edit(lambda: self.editor.ripple_trim(clip.id, in_ms, out_ms))

    def add_marker(self) -> None:
        """Editing Tools > Add Marker...: a marker at the playhead with its name, colour, length and comment."""
        self.edit_marker("")

    def edit_marker(self, marker_id: str = "") -> bool:
        """The marker dialog (UI_GAP row 25): name, colour, length (0 = a point, more = a range) and comment, applied
        as ONE undo step (marker.update). An empty ``marker_id`` adds a new marker at the playhead (marker.add)."""
        from PySide6.QtGui import QPixmap
        from project import MARKER_COLORS, Marker
        import ui_theme
        marker = next((item for item in self.editor.project.markers if item.id == marker_id), None)
        if marker_id and marker is None:
            self.statusBar().showMessage("The marker no longer exists.")
            return False
        shown = marker or Marker("", self._playhead_ms, f"Marker {len(self.editor.project.markers) + 1}")
        dialog = QDialog(self)
        dialog.setWindowTitle("Edit Marker" if marker else "Add Marker")
        form = QFormLayout(dialog)
        name = QLineEdit(shown.name)
        name.setObjectName("marker_name")
        colour = QComboBox()
        colour.setObjectName("marker_color")
        for key in MARKER_COLORS:
            swatch = QPixmap(14, 14)
            swatch.fill(ui_theme.color(f"marker.{key}"))
            colour.addItem(QIcon(swatch), key.capitalize(), key)
        colour.setCurrentIndex(max(0, colour.findData(shown.color)))
        length = TimecodeEdit(fps=self.editor.project.fps, ms=shown.duration_ms)
        length.setObjectName("marker_duration")
        length.setToolTip("0 makes a point in time; a longer length makes a range that starts at the marker.")
        comment = QTextEdit()
        comment.setObjectName("marker_comment")
        comment.setAcceptRichText(False)
        comment.setPlainText(shown.comment)
        comment.setFixedHeight(72)
        form.addRow("At", QLabel(time_text(shown.position_ms)))
        for label, widget in (("Name", name), ("Colour", colour), ("Length", length), ("Comment", comment)):
            widget.setAccessibleName(f"Marker {label.lower()}")
            form.addRow(label, widget)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        values = {"name": name.text().strip(), "color": colour.currentData(), "duration_ms": length.ms(),
                  "comment": comment.toPlainText().strip()}
        if marker is None:
            return self._edit(lambda: self.editor.add_marker(self._playhead_ms, **values))
        return self._edit(lambda: self.editor.update_marker(marker.id, **values))

    def _choose_preset(self, store, kind: str, title: str):
        try:
            presets = store.list_presets(kind)
        except (OSError, ValueError) as error:
            self._error("Preset Library", str(error))
            return None
        if not presets:
            self.statusBar().showMessage("The preset library has no entries of this kind yet.")
            return None
        labels = [preset.label for preset in presets]
        chosen, accepted = QInputDialog.getItem(self, title, "Choose a preset:", labels, 0, False)
        if not accepted:
            return None
        return presets[labels.index(chosen)]

    def _preset_name_input(self, title: str, default: str) -> str | None:
        name, accepted = QInputDialog.getText(self, title, "Preset name", text=default)
        if not accepted:
            return None
        name = name.strip()
        if not name or len(name) > 128 or "\0" in name:
            self._error("Save Preset", "Preset names must be 1-128 visible characters.")
            return None
        return name

    def save_title_preset(self) -> None:
        clip = self._selected_clip()
        if not clip:
            return
        try:
            source = self.editor.project.source(clip.source_id)
        except ValueError:
            return
        if source.media_type != "Graphic" or source.graphic is None:
            self._error("Save Preset", "Select an editable Text, Rectangle or Ellipse clip first.")
            return
        name = self._preset_name_input("Save Title Preset", source.name)
        if not name:
            return
        from dataclasses import asdict
        try:
            self.presets.save_preset("title", name, asdict(source.graphic))
        except (OSError, ValueError) as error:
            self._error("Save Preset", f"The title preset could not be saved: {error}")
            return
        self.statusBar().showMessage(
            f"Title preset '{name}' saved. It is available to all projects."
        )

    def install_effect_package_dialog(self, path: str | None = None) -> bool:
        """Install a .cutroomfx effect package (effect_packages.py); its effects show under Effects & Presets >
        Packages."""
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "Install Effect Package", "",
                                                  "Cutroom effect packages (*.cutroomfx);;All files (*)")
        if not path:
            return False
        try:
            package_id = command_layer.run(self.editor, "effect.install_package", {"path": path}, source_name="ui")
        except (ValueError, OSError) as error:
            self._error("Install Effect Package", f"The package was not installed: {error}")
            return False
        browser = self.workspaces.built("effects_browser")
        if browser is not None:
            browser.set_packages(self.editor.effect_package_store.packages())
        self.statusBar().showMessage(f"Effect package {package_id} installed: Effects & Presets > Packages.")
        return True

    def save_effect_package_dialog(self) -> bool:
        """Save as Effect Package...: the selected clip's switched-on effects as a .cutroomfx package, with the
        values the owner ticks as named controls."""
        from effect_package_dialogs import SavePackageDialog, save_package
        clip = self._selected_clip()
        if not clip:
            return False
        if not any(effect.enabled for effect in clip.effects):
            self.statusBar().showMessage("The selected clip has no switched-on effects to save.")
            return False
        dialog = SavePackageDialog(clip, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        try:
            data = dialog.package()
            path, _ = QFileDialog.getSaveFileName(self, "Save as Effect Package", f"{data['id']}.cutroomfx",
                                                  "Cutroom effect packages (*.cutroomfx)")
            if not path:
                return False
            saved = save_package(data, path)
        except (ValueError, OSError) as error:
            self._error("Save as Effect Package", f"The package was not saved: {error}")
            return False
        self.statusBar().showMessage(f"Effect package saved: {saved}. Install it to use it on other clips.")
        return True

    def link_expression_dialog(self) -> bool:
        """Link or Expression for the value shown in Effect Controls' keyframe row: baked into keyframes."""
        from effect_package_dialogs import LinkExpressionDialog
        from effects import EFFECT_SPECS as specs
        clip = self._selected_clip()
        panel = self.effects_panel
        effect = next((item for item in clip.effects if item.id == panel.effect_id), None) if clip else None
        parameter = panel.key_param.currentData() if effect else None
        if not effect or parameter not in specs[effect.kind]["animatable"]:
            self.statusBar().showMessage("Select an effect and an animatable value in Effect Controls first.")
            return False
        dialog = LinkExpressionDialog(self.editor.project, clip, effect, parameter, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        command_id, args = dialog.command()
        revision = self.editor.revision
        self._run_panel_commands("Link or Expression", [(command_id, args)])
        return self.editor.revision != revision

    def rebake_expressions_action(self) -> bool:
        """Bake the selected clip's links and expressions again (one undo step)."""
        clip = self._selected_clip()
        if not clip:
            return False
        revision = self.editor.revision
        self._run_panel_commands("Re-bake Links and Expressions", [("effect.rebake", {"clip_id": clip.id})])
        return self.editor.revision != revision

    def save_effect_preset(self) -> None:
        clip = self._selected_clip()
        if not clip:
            return
        effects = [effect for effect in clip.effects if effect.enabled and effect.kind != "fade"]
        if not effects:
            self.statusBar().showMessage(
                "Select a clip with a picture effect; Fade timing is clip-specific and is saved per clip instead."
            )
            return
        effect = effects[-1]
        name = self._preset_name_input("Save Effect Preset", EFFECT_SPECS[effect.kind]["label"])
        if not name:
            return
        payload = {
            "kind": effect.kind,
            "params": deepcopy(effect.params),
            "keyframes": {
                parameter: [
                    {"time_ms": key.time_ms, "value": key.value, "interpolation": key.interpolation, "curve": list(key.curve)}
                    for key in values
                ]
                for parameter, values in effect.keyframes.items()
            },
        }
        try:
            self.presets.save_preset("effect", name, payload)
        except (OSError, ValueError) as error:
            self._error("Save Preset", f"The effect preset could not be saved: {error}")
            return
        self.statusBar().showMessage(
            f"Effect preset '{name}' saved. It is available to all projects."
        )

    def apply_title_preset(self) -> None:
        preset = self._choose_preset(self.presets, "title", "Apply Title Preset")
        if not preset:
            return
        from effects import graphic_from_dict  # imported here to keep the dialog path local
        graphic = graphic_from_dict(deepcopy(preset.payload))
        track = next((track for track in self.editor.project.tracks
                      if track.kind == "Video" and not track.locked), None)
        if track is None:
            self._error("Apply Preset", "No unlocked video track is available for the title.")
            return
        if self._edit(lambda: self.editor.add_graphic(
            graphic, track.id, start_ms=self._playhead_ms, name=preset.name,
        )):
            self.statusBar().showMessage(
                f"Title preset '{preset.name}' placed on {track.name} at the playhead. One undo step."
            )

    def insert_starter_title(self):
        style, accepted = QInputDialog.getItem(self, "Starter Motion Title", "Editable layout",
            ["Lower Third", "Quote Card", "Vertical Caption"], 0, False)
        if accepted:
            from motion_templates import starter_title
            self._insert_title_data(self.brand_kit.title_payload(starter_title(self.editor.project, style), style))

    def _fill_template(self, payload):
        """Fill In Template dialog (texts, colours, logos, duration); None = cancelled."""
        from template_fields import TemplateFieldsDialog, apply_fields
        try:
            dialog = TemplateFieldsDialog(payload, self)
        except ValueError as error:
            self._error("Fill In Template", str(error))
            return None
        while dialog.exec() == QDialog.DialogCode.Accepted:
            try:
                values, note = self.vidu.spell_values(dialog.values(), {key for key in dialog.values()
                                                                        if str(key).startswith("text:")})
                if note:
                    self.statusBar().showMessage(note)
                return apply_fields(payload, values, probe_image=self._checked_image)
            except (ValueError, MediaError) as error:
                self._error("Fill In Template", str(error))
        return None

    def _checked_image(self, path):
        """A picture chosen for a template's logo, probed and content-checked like an import: it goes into the
        composition's own sources, which the timeline gate never sees. PolicyError (a ValueError, shown by the
        caller) for a blocked or unconfirmed held picture."""
        from content_policy import PolicyError
        source = probe_media(path, "Image")
        verdict = self.content_policy.check_file(path, media_type=source.media_type, duration_ms=source.duration_ms)
        if verdict.status == "blocked":
            raise PolicyError(f"{source.name} cannot be used: Cutroom does not edit nude or sexually explicit "
                              "content (content policy).")
        if not verdict.usable:
            raise PolicyError(f"{source.name} is held by the content check: import it into the Media Bin, look at "
                              "it, then File > Confirm Held Media Content; after that it can be used in a template.")
        return source

    def _insert_title_data(self, payload):
        payload = self._fill_template(payload)
        if payload is None:
            self.statusBar().showMessage("Template not inserted.")
            return
        created = []
        if self._edit(lambda: created.append(self.editor.insert_motion_title(payload, self._playhead_ms))):
            self.timeline.set_selected(created[0])
            self.statusBar().showMessage("Motion title inserted. Open the composition to edit its layers, text and animation.")

    def _choose_motion_template(self, kind, title):
        try:
            presets = self.presets.list_presets(kind)
        except (OSError, ValueError) as error:
            self._error(title, str(error))
            return None
        if not presets:
            self.statusBar().showMessage("Save or create a template of this kind first.")
            return None
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(620, 400)
        layout = QVBoxLayout(dialog)
        search = QLineEdit()
        search.setPlaceholderText("Search names and tags")
        layout.addWidget(search)
        choices = QListWidget()
        for preset in presets:
            choices.addItem(preset.label+(" - "+", ".join(preset.tags) if preset.tags else ""))
            item = choices.item(choices.count()-1)
            item.setData(Qt.ItemDataRole.UserRole, preset.id)
            thumbnail = self.presets.directory / ("thumb-"+preset.id+".png")
            if thumbnail.is_file():
                item.setIcon(QIcon(str(thumbnail)))
        choices.setCurrentRow(0)
        search.textChanged.connect(lambda text: [choices.item(i).setHidden(text.casefold() not in choices.item(i).text().casefold()) for i in range(choices.count())])
        layout.addWidget(choices)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted and choices.currentItem() and not choices.currentItem().isHidden():
            return next(p for p in presets if p.id == choices.currentItem().data(Qt.ItemDataRole.UserRole))
        return None

    def save_motion_template(self, kind):
        if self.job:
            self.statusBar().showMessage("Finish or cancel the media job before saving a template preview.")
            return
        clip = self._selected_clip()
        if not clip:
            return
        from motion_templates import title_from_clip, caption_from_clip
        try:
            payload = (title_from_clip if kind == "motion_title" else caption_from_clip)(self.editor.project, clip.id)
        except ValueError as error:
            self._error("Save Template", str(error))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Save Editable Template")
        form = QFormLayout(dialog)
        name = QLineEdit(self.editor.project.source(clip.source_id).name)
        tags = QLineEdit()
        form.addRow("Name", name)
        form.addRow("Tags (comma separated)", tags)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            preset_id = self.presets.save_preset(kind, name.text().strip(), payload,
                tags=[tag.strip() for tag in tags.text().split(",") if tag.strip()])
        except (OSError, ValueError) as error:
            self._error("Save Template", str(error))
            return
        if kind == "motion_title":
            from composition_data import checked_project
            from media_engine import render_frame
            snapshot = checked_project(payload["project"])
            thumbnail = self.presets.directory / ("thumb-"+preset_id+".png")
            self.live_preview.cancel()
            self._start_job(lambda cancel, _progress: render_frame(snapshot, min(500, snapshot.duration_ms-1),
                thumbnail, height=180, cancel_event=cancel, overwrite=True),
                lambda _result: self.statusBar().showMessage("Editable template and browsing preview saved."),
                "Preparing template preview", "template")
        else:
            self.statusBar().showMessage("Caption template saved with editable text styling and animation.")

    def insert_motion_template(self):
        preset = self._choose_motion_template("motion_title", "Insert Motion Title Template")
        if preset:
            self._insert_title_data(preset.payload)

    def create_transition_template(self):
        from easing import PRESETS as BUILTIN_CURVES  # Found by the Self-Test: the old name no longer existed.
        dialog = QDialog(self)
        dialog.setWindowTitle("Create Transition Template")
        form = QFormLayout(dialog)
        name = QLineEdit("Dissolve")
        style = QComboBox()
        for label, value in (("Cross Dissolve (matching overlap)", "dissolve"), ("Fade In", "fade_in"), ("Fade Out", "fade_out")):
            style.addItem(label, value)
        duration = QSpinBox()
        duration.setRange(1, 60000)
        duration.setValue(500)
        duration.setSuffix(" ms")
        audio = QCheckBox("Include audio fades")
        audio.setChecked(True)
        curve = QComboBox()
        for label, values in BUILTIN_CURVES.items():
            curve.addItem(label, list(values))
        for preset in self.presets.list_presets("easing"):
            curve.addItem(preset.name, preset.payload["curve"])
        for label, field in (("Name", name), ("Style", style), ("Duration", duration), ("Easing", curve), ("Audio", audio)):
            form.addRow(label, field)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            try:
                self.presets.save_preset("transition", name.text().strip(), {"style": style.currentData(),
                    "duration_ms": duration.value(), "audio": audio.isChecked(), "curve": curve.currentData()})
            except (OSError, ValueError) as error:
                self._error("Save Transition", str(error))

    def apply_transition_template(self):
        clip = self._selected_clip()
        if not clip:
            return
        preset = self._choose_motion_template("transition", "Apply Transition Template")
        if preset:
            self._edit(lambda: self.editor.apply_transition_template(clip.id, preset.payload))

    def restyle_captions_from_selected(self) -> None:
        """Give every caption the look of the selected caption (texts are kept). One undo."""
        clip = self._selected_clip()
        if not clip:
            self.statusBar().showMessage("Select the caption whose look (font, colour, outline, box) all captions should use.")
            return
        count = []
        if self._edit(lambda: count.append(self.editor.restyle_captions(clip.id))):
            self.statusBar().showMessage(f"{count[0]} captions restyled like the selected one. One undo restores them.")

    def create_editable_captions(self):
        path, _filter = QFileDialog.getOpenFileName(self, "Create Editable Captions", "", self.SIDECAR_FILTER, options=DIALOG_OPTIONS)
        if not path:
            return
        from motion_templates import default_caption
        try:
            if Path(path).stat().st_size > 5*1024*1024:
                raise ValueError("Choose a caption sidecar below 5 MB.")
            cues = parse_sidecar(Path(path).read_text(encoding="utf-8-sig"))
            saved = self.presets.list_presets("caption")
            preset = self._choose_motion_template("caption", "Caption Template") if saved else None
            if saved and preset is None:
                return
            payload = (preset.payload if preset else
                       self.brand_kit.caption_payload(default_caption(self.editor.project)))
            self._edit(lambda: self.editor.insert_caption_template(payload, cues))
        except (OSError, ValueError) as error:
            self._error("Create Editable Captions", str(error))

    def apply_effect_preset(self) -> None:
        clip = self._selected_clip()
        preset = self._choose_preset(self.presets, "effect", "Apply Effect Preset")
        if not clip or not preset:
            return
        payload = preset.payload
        if self._edit(lambda: self.editor.apply_effect_preset(
            clip.id, payload["kind"], payload.get("params", {}), payload.get("keyframes", {}),
        )):
            self.statusBar().showMessage(
                f"Effect preset '{preset.name}' applied. One undo step."
            )

    def manage_presets(self) -> None:
        try:
            presets = self.presets.list_presets()
        except (OSError, ValueError) as error:
            self._error("Preset Library", str(error))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Preset Library")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Presets live with the app data and work in every project."))
        items = QListWidget()
        for preset in presets:
            items.addItem(preset.label)
            items.item(items.count() - 1).setData(Qt.ItemDataRole.UserRole, preset.id)
        items.setCurrentRow(0)
        layout.addWidget(items)
        row = QHBoxLayout()
        remove = QPushButton("Delete Preset")
        close = QPushButton("Close")
        row.addWidget(remove)
        row.addWidget(close)
        layout.addLayout(row)
        def selected_id():
            item = items.currentItem()
            return item.data(Qt.ItemDataRole.UserRole) if item else None
        def delete():
            preset_id = selected_id()
            if not preset_id:
                return
            try:
                self.presets.delete_preset(preset_id)
            except (OSError, ValueError) as error:
                self._error("Delete Preset", str(error))
                return
            items.takeItem(items.currentRow())
        remove.clicked.connect(delete)
        close.clicked.connect(dialog.reject)
        dialog.exec()

    def manage_markers(self) -> None:
        """Editing Tools > Manage Markers...: every marker with its time, length, colour and name; go to, edit or
        remove one."""
        from PySide6.QtGui import QPixmap
        import ui_theme
        dialog = QDialog(self)
        dialog.setWindowTitle("Timeline Markers")
        layout = QVBoxLayout(dialog)
        items = QListWidget()
        items.setObjectName("marker_list")

        def fill(current_id: str = "") -> None:
            items.clear()
            for marker in sorted(self.editor.project.markers, key=lambda marker: marker.position_ms):
                length = f" (range, {marker.duration_ms / 1000:.1f} s)" if marker.duration_ms else ""
                swatch = QPixmap(12, 12)
                swatch.fill(ui_theme.color(TimelineWidget.marker_token(marker)))
                item = QListWidgetItem(QIcon(swatch), f"{time_text(marker.position_ms)}{length} - {marker.name}")
                item.setData(Qt.ItemDataRole.UserRole, marker.id)
                item.setToolTip(f"Colour: {marker.color}" + (f"\n{marker.comment}" if marker.comment else ""))
                items.addItem(item)
                if marker.id == current_id:
                    items.setCurrentItem(item)
            if items.currentRow() < 0:
                items.setCurrentRow(0)
        fill()
        layout.addWidget(items)
        row = QHBoxLayout()
        go = QPushButton("Go to Marker")
        edit = QPushButton("Edit Marker...")
        remove = QPushButton("Remove Marker")
        close = QPushButton("Close")
        for button in (go, edit, remove, close):
            row.addWidget(button)
        layout.addLayout(row)
        def selected_marker():
            item = items.currentItem()
            return next((marker for marker in self.editor.project.markers
                         if item and marker.id == item.data(Qt.ItemDataRole.UserRole)), None)
        def seek():
            marker = selected_marker()
            if marker:
                dialog.accept()
                self._seek_timeline(marker.position_ms)
        def change():
            marker = selected_marker()
            if marker and self.edit_marker(marker.id):
                fill(marker.id)
        def delete():
            marker = selected_marker()
            if marker and self._edit(lambda: self.editor.remove_marker(marker.id)):
                items.takeItem(items.currentRow())
        go.clicked.connect(seek)
        edit.clicked.connect(change)
        items.itemDoubleClicked.connect(lambda _item: change())
        remove.clicked.connect(delete)
        close.clicked.connect(dialog.reject)
        dialog.exec()

    def pause_playback(self) -> None:
        self.shuttle_timer.stop()
        self._shuttle_rate = 0
        if self.live_playback.playing:
            self._pause_live_playback()
        self.preview.player.pause()
        self.preview.player.setPlaybackRate(1)

    def _transport_state_changed(self, state) -> None:
        self._self_test_playback(state == QMediaPlayer.PlaybackState.PlayingState)
        self._vision_playback(state == QMediaPlayer.PlaybackState.PlayingState)
        if state != QMediaPlayer.PlaybackState.PausedState:
            self.shuttle_timer.stop()
        if state == QMediaPlayer.PlaybackState.StoppedState:
            self._shuttle_rate = 0

    def shuttle(self, direction: int) -> None:
        if self.live_playback.playing:
            if direction < 0:
                self._pause_live_playback()
                self.statusBar().showMessage("Live playback runs forward at 1x. Render Preview enables J shuttle speeds.")
            return
        if self.preview.player.source().isEmpty() or (self._mode == "timeline" and not self.preview.playback_ready):
            if self.editor.project.clips and self._mode == "timeline":
                if direction > 0:
                    self.toggle_timeline_play()
                else:
                    self.statusBar().showMessage("Backward shuttle needs a rendered preview (Render Preview).")
            return
        if direction < 0:
            self._shuttle_rate = max(-4, self._shuttle_rate * 2 if self._shuttle_rate < 0 else -1)
            self.preview.player.pause()
            self.shuttle_timer.start()
            self.statusBar().showMessage(f"Backward shuttle {abs(self._shuttle_rate)}x (silent). K pauses; L plays forward.")
        else:
            self.shuttle_timer.stop()
            self._shuttle_rate = min(4, self._shuttle_rate * 2 if self._shuttle_rate > 0 else 1)
            self.preview.player.setPlaybackRate(self._shuttle_rate)
            if self.preview.player.duration() and self.preview.player.position() >= self.preview.player.duration():
                self.preview.player.setPosition(0)
            self.preview.player.play()

    def _reverse_tick(self) -> None:
        position = self.preview.player.position() + self._shuttle_rate * self.shuttle_timer.interval()
        self.preview.seek(max(0, position))
        if position <= 0:
            self.pause_playback()

    def show_connections(self) -> None:
        """Settings > Connections...: the paid add-ons, each with its free path, Connect / Test / Disconnect and the
        month's spending (connections_panel; deep research of 13 November, report 07)."""
        import connections_panel
        connections_panel.show_dialog(self)

    def show_capabilities(self) -> None:
        if self.job:
            return
        def show(report):
            dialog = QDialog(self)
            dialog.setWindowTitle("Local System Capabilities")
            dialog.resize(700, 520)
            layout = QVBoxLayout(dialog)
            layout.addWidget(QLabel("Software rendering remains the default. Listed GPU paths need operation tests before use."))
            text = QTextEdit()
            text.setReadOnly(True)
            text.setPlainText(json.dumps(report, indent=2, ensure_ascii=False))
            layout.addWidget(text)
            close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
            close.rejected.connect(dialog.reject)
            layout.addWidget(close)
            dialog.exec()
        self._start_job(lambda cancel, progress: inspect_capabilities(self.cache_dir, cancel_event=cancel, progress=progress),
                        show, "Checking local capabilities", "capabilities")

    # ----- workspace layouts -----
    def show_inspector(self) -> None:
        """Bring the Picture and Motion panel to the front in any workspace (shown again if it was closed)."""
        self.left_tabs.setCurrentIndex(self.left_tabs.indexOf(self.effects_tab))

    def show_panel(self, key: str) -> None:
        self.workspaces.show_panel(key)

    def workspace_layout(self) -> str:
        return "side" if self._side_layout else "tabs"

    def set_workspace_layout(self, name: str, *, remember: bool = True) -> None:
        """'tabs' (Media Bin / Picture and Motion / History stacked as tabs) or 'side' (the Media Bin panel
        above Picture and Motion, like Premiere's Project + Effect Controls). Re-arranges the Editing workspace."""
        if name not in ("tabs", "side") or name == self.workspace_layout():
            self._sync_layout_action()
            return
        self._side_layout = name == "side"
        self.workspaces.reset("Editing")
        if self.workspaces.current != "Editing":
            self.workspaces.switch("Editing")
        self._sync_layout_action()
        if remember:
            self.preferences.workspace_layout = name
            try:
                save_preferences(self.preferences_path, self.preferences)
            except OSError as error:
                logging.getLogger("cutroom").warning("Workspace layout not saved: %s", error)
        self.statusBar().showMessage("Workspace: Media Bin above Picture and Motion." if name == "side"
                                     else "Workspace: tabs.")

    def _sync_layout_action(self) -> None:
        action = getattr(self, "side_by_side_action", None)
        if action is not None:
            action.blockSignals(True)
            action.setChecked(self.workspace_layout() == "side")
            action.blockSignals(False)

    # ----- several sequences per project (owner: Premiere parity) -----
    def _refresh_sequence_tabs(self) -> None:
        names = self.editor.project.sequence_names
        tabs = self.sequence_tabs
        tabs.blockSignals(True)
        if [tabs.tabText(i) for i in range(tabs.count())] != names:
            while tabs.count():
                tabs.removeTab(0)
            for name in names:
                tabs.addTab(name)
        tabs.setCurrentIndex(names.index(self.editor.project.sequence_name))
        tabs.blockSignals(False)
        self.program_title.setText(f"Program: {self.editor.project.sequence_name}")  # Premiere's monitor tab.

    def _sequence_tab_changed(self, index: int) -> None:
        if self._refreshing or index < 0:
            return
        self._switch_sequence(self.sequence_tabs.tabText(index))

    def _switch_sequence(self, name: str) -> None:
        project = self.editor.project
        if name == project.sequence_name:
            return
        if self.live_playback.playing:
            self.live_playback.pause()
        self._sequence_playheads[project.sequence_name] = self._playhead_ms
        self.timeline.set_selected(None)
        if not self._edit(lambda: self.editor.switch_sequence(name)):
            self._refresh_sequence_tabs()
            return
        self._preview_revision = -1
        self._playhead_ms = 0
        self._seek_timeline(self._sequence_playheads.get(name, 0))
        if not self.editor.project.clips:
            self.preview.clear(f"{name}: add media to this sequence")
        project = self.editor.project
        self.statusBar().showMessage(f"Sequence '{name}' ({project.width} x {project.height}, {project.fps} fps).")

    def new_sequence_dialog(self) -> None:
        project = self.editor.project
        dialog = QDialog(self)
        dialog.setWindowTitle("New Sequence")
        layout = QFormLayout(dialog)
        name = QLineEdit(f"Sequence {len(project.sequence_names) + 1}")
        presets = QComboBox()
        presets.addItems(["Same as current", "Landscape 1920 x 1080", "Vertical 1080 x 1920 (Shorts / Reels)",
                          "Square 1080 x 1080", "Custom"])
        width, height, fps = QSpinBox(), QSpinBox(), QComboBox()
        for spin, value in ((width, project.width), (height, project.height)):
            spin.setRange(16, 7680)
            spin.setSingleStep(2)
            spin.setValue(value)
        fps.setEditable(True)
        fps.addItems(["24", "25", "30", "50", "60", "24000/1001", "30000/1001", "60000/1001"])
        fps.setCurrentText(str(project.fps))

        def preset_changed(index):
            dimensions = {0: (project.width, project.height), 1: (1920, 1080), 2: (1080, 1920), 3: (1080, 1080)}.get(index)
            if dimensions:
                width.setValue(dimensions[0])
                height.setValue(dimensions[1])
        presets.currentIndexChanged.connect(preset_changed)
        for title, widget in (("Name", name), ("Preset", presets), ("Width", width), ("Height", height), ("Frames per second", fps)):
            layout.addRow(title, widget)
        layout.addRow(QLabel("The new sequence shares this project's Media Bin and opens empty."))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        self._new_sequence_dialog = (dialog, name, width, height, fps)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        rate = canonical_rate(int(fps.currentText()) if fps.currentText().isdigit() else fps.currentText())
        title = name.text().strip()
        if self.live_playback.playing:
            self.live_playback.pause()
        self._sequence_playheads[project.sequence_name] = self._playhead_ms
        self.timeline.set_selected(None)
        if self._edit(lambda: self.editor.add_sequence(title, width=width.value(), height=height.value(), fps=rate)):
            self._preview_revision = -1
            self._playhead_ms = 0
            self._seek_timeline(0)
            self.preview.clear(f"{title}: add media to this sequence")
            self.statusBar().showMessage(f"Sequence '{title}' created ({width.value()} x {height.value()}, {rate} fps). "
                                         "Add media from the shared Media Bin; the tabs switch between sequences.")

    def rename_sequence_dialog(self, name: str) -> None:
        new_name, accepted = QInputDialog.getText(self, "Rename Sequence", "Sequence name", text=name)
        if not accepted or not new_name.strip() or new_name.strip() == name:
            return
        if self._edit(lambda: self.editor.rename_sequence(name, new_name.strip())):
            if name in self._sequence_playheads:
                self._sequence_playheads[new_name.strip()] = self._sequence_playheads.pop(name)
            if name in self._sequence_track_heights:
                self._sequence_track_heights[new_name.strip()] = self._sequence_track_heights.pop(name)
            if self._heights_sequence == name:
                self._heights_sequence = new_name.strip()

    def delete_sequence(self, name: str) -> None:
        if self.live_playback.playing:
            self.live_playback.pause()
        active = name == self.editor.project.sequence_name
        if active:
            self.timeline.set_selected(None)
        if self._edit(lambda: self.editor.delete_sequence(name)):
            self._sequence_playheads.pop(name, None)
            self._sequence_track_heights.pop(name, None)
            if active:
                self._preview_revision = -1
                self._seek_timeline(self._sequence_playheads.get(self.editor.project.sequence_name, 0))
            self.statusBar().showMessage(f"Sequence '{name}' deleted. Undo restores it.")

    def _sequence_tab_menu(self, point) -> None:
        index = self.sequence_tabs.tabAt(point)
        menu = QMenu(self)
        if index >= 0:
            name = self.sequence_tabs.tabText(index)
            menu.addAction("Rename Sequence...", lambda: self.rename_sequence_dialog(name))
            menu.addAction("Delete Sequence", lambda: self.delete_sequence(name))
            menu.addSeparator()
        menu.addAction("New Sequence...", self.new_sequence_dialog)
        self._context_menu = menu
        menu.popup(self.sequence_tabs.mapToGlobal(point))

    def sequence_settings(self) -> None:
        project = self.editor.project
        dialog = QDialog(self)
        dialog.setWindowTitle("Sequence Settings")
        layout = QFormLayout(dialog)
        name = QLineEdit(project.name)
        presets = QComboBox()
        presets.addItems(["Landscape 1920 x 1080", "Vertical 1080 x 1920", "Square 1080 x 1080", "Custom"])
        presets.setCurrentIndex(3)
        width, height, fps = QSpinBox(), QSpinBox(), QComboBox()
        for spin, value in ((width, project.width), (height, project.height)):
            spin.setRange(16, 7680)
            spin.setSingleStep(2)
            spin.setValue(value)
        fps.setEditable(True)
        fps.addItems(["24", "25", "30", "50", "60", "24000/1001", "30000/1001", "60000/1001"])
        fps.setCurrentText(str(project.fps))
        fps.setToolTip("Integer fps or an exact ratio, for example 30000/1001")
        def preset_changed(index):
            if index < 3:
                dimensions = [(1920, 1080), (1080, 1920), (1080, 1080)][index]
                width.setValue(dimensions[0])
                height.setValue(dimensions[1])
        presets.currentIndexChanged.connect(preset_changed)
        for title, widget in (("Name", name), ("Preset", presets), ("Width", width), ("Height", height), ("Frames per second", fps)):
            layout.addRow(title, widget)
        layout.addRow(QLabel("Output: H.264/AAC MP4, 48 kHz sound, Rec.709 SDR (HDR footage is tone-mapped automatically)."))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._edit(lambda: self.editor.set_sequence_settings(width=width.value(), height=height.value(), fps=canonical_rate(int(fps.currentText()) if fps.currentText().isdigit() else fps.currentText()), name=name.text()))

    def _trim_cache(self, *, keep: Path | None = None, clear: bool = False) -> None:
        if self._cache_pin_error:
            return
        try:
            trim_segments(self.cache_dir, clear=clear)
            protected = pinned_names(self.cache_dir)
            files = sorted((p for p in self.cache_dir.glob("preview_*.mp4")
                            if PLAYBACK_NAME.fullmatch(p.name) and p.name not in protected and not p.is_symlink()),
                           key=lambda p: p.stat().st_mtime)
            total = sum(p.stat().st_size for p in files)
            for path in files:
                if (clear or total > self._playback_cache_limit()) and path != keep and path.resolve().parent == self.cache_dir:
                    size = path.stat().st_size
                    try:
                        path.unlink()
                        total -= size
                    except OSError:
                        pass  # A preview still held by the player can be cleared later.
        except OSError:
            logging.getLogger("cutroom").exception("Preview cache cleanup failed")

    def clear_unused_masks(self) -> None:
        """Remove every person mask no clip of the open project uses, whatever its age (item 80); the open
        project's masks stay. Other projects that used a removed mask ask for a remake when opened."""
        import subject_isolation
        keys = subject_isolation.mask_keys(self.editor.project)
        folders, size = subject_isolation.unused_masks(keys)
        if not folders:
            self.statusBar().showMessage("No unused person masks.")
            return
        answer = QMessageBox.question(
            self, "Clear Unused Person Masks",
            f"Remove {folders} person mask folder(s), {size / 1e6:.0f} MB, that no clip of the open project uses?\n\n"
            "Another project that used one will ask to remake its mask when it is opened.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        removed = subject_isolation.prune_masks(keys, max_age_days=0)
        self.statusBar().showMessage(f"Removed {len(removed)} unused person mask folder(s).")

    def clear_cache(self) -> None:
        if self.job:
            self.statusBar().showMessage("Wait for the current job before clearing previews.")
            return
        try:
            self._cache_epoch = advance_cache_epoch(self.cache_dir)
            self.live_preview.clear_cache()
            from composition_rendering import prune_raster_cache
            prune_raster_cache(self.cache_dir / "rasters", limit=0)
            self.live_playback.clear_raster_cache()
        except OSError as error:
            self._error("Preview cache", f"The preview cache could not be reset: {error}")
            return
        self._live_token = None
        if self._mode == "timeline":
            self.preview.clear("Preview cache cleared. Press Space or Play to play the sequence.")
            # Premiere's layout has no "Play Timeline" button: the monitor's own Play stays usable (it asks for the
            # sequence's live playback, toggle_play) - after the clear it was grey until the playhead moved.
            self.preview.play_button.setEnabled(bool(self.preview.timeline_mode))
            self._preview_revision = -1
        self._trim_cache(clear=True)
        self.statusBar().showMessage("Preview cache cleared. Projects, media, and recovery snapshots were kept.")

    def analyze_audio_levels(self) -> None:
        """Render the timeline once and report EBU R128 loudness of the result."""
        if self.job:
            return
        if not self.editor.project.clips:
            self.statusBar().showMessage("Add a timeline clip before analyzing audio levels.")
            return
        snapshot = deepcopy(self.editor.project)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        destination = self.cache_dir / f"analyze-{uuid4().hex}.mp4"

        def work(cancel_event, progress):
            render_project(snapshot, destination, cancel_event=cancel_event, progress=progress)
            try:
                return analyze_loudness(destination, cancel_event, progress=progress)  # Long mixes: progress, cancel.
            finally:
                destination.unlink(missing_ok=True)

        self._start_job(work, self._show_loudness, "Analyzing audio levels", "analyze")

    LOUDNESS_TARGETS = {
        "-14 LUFS (YouTube / web video)": -14.0,
        "-16 LUFS (podcasts / mobile)": -16.0,
        "-23 LUFS (EBU R128 broadcast)": -23.0,
    }

    def normalize_loudness(self) -> None:
        """Measure the timeline mix, then shift track gains to a loudness target (one undo)."""
        if self.job:
            return
        if not self.editor.project.clips:
            self.statusBar().showMessage("Add a timeline clip before normalizing loudness.")
            return
        choice, accepted = QInputDialog.getItem(self, "Normalize Loudness", "Target loudness:",
                                                list(self.LOUDNESS_TARGETS), 0, False)
        if not accepted:
            return
        target = self.LOUDNESS_TARGETS[choice]
        snapshot = deepcopy(self.editor.project)
        revision = self.editor.revision
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        destination = self.cache_dir / f"normalize-{uuid4().hex}.mp4"

        def work(cancel_event, progress):
            render_project(snapshot, destination, cancel_event=cancel_event, progress=progress)
            try:
                return analyze_loudness(destination, cancel_event, progress=progress)  # Long mixes: progress, cancel.
            finally:
                destination.unlink(missing_ok=True)

        self._start_job(work, lambda report: self._apply_loudness(report, target, revision),
                        "Measuring loudness", "analyze")

    def _apply_loudness(self, report: dict, target: float, revision: int) -> None:
        if self.editor.revision != revision:
            self.statusBar().showMessage("The timeline changed while measuring; run Normalize Loudness again.")
            return
        try:
            offset = self.editor.normalize_loudness(report["integrated_lufs"], target)
        except ValueError as error:
            self.statusBar().showMessage(f"Normalize Loudness: {error}")
            return
        self._refresh()
        peak = report["peak_dbfs"] + offset
        note = " Peaks above -1 dBFS are caught by the safety limiter." if peak > -1 else ""
        self.statusBar().showMessage(
            f"Loudness {report['integrated_lufs']:.1f} -> {target:.0f} LUFS: track gain {offset:+.1f} dB "
            f"(one undo step).{note} Use Analyze Audio Levels to confirm.")

    def _show_loudness(self, report: dict) -> None:
        values = (
            f"Integrated loudness: {report['integrated_lufs']:.1f} LUFS\n"
            f"Loudness range: {report['loudness_range_lu']:.1f} LU\n"
            f"Gating threshold: {report['threshold_lufs']:.1f} LUFS\n"
            f"Peak level: {report['peak_dbfs']:.1f} dBFS\n\n"
            "Measured with EBU R128 on a temporary render of this timeline. "
            "Broadcast targets are typically -23 LUFS (EBU) or -14 LUFS (web).\n"
            "Adjust per-clip gain in the Inspector, then analyze again."
        )
        self.statusBar().showMessage(
            f"Audio analysis: {report['integrated_lufs']:.1f} LUFS, "
            f"range {report['loudness_range_lu']:.1f} LU, peak {report['peak_dbfs']:.1f} dBFS."
        )
        QMessageBox.information(self, "Audio Levels", values, DIALOG_OPTIONS)

    SIDECAR_FILTER = "Caption sidecar (*.srt *.vtt *.ass *.ssa);;All files (*.*)"

    def export_edl(self) -> None:
        from edl import project_to_edl
        if not self.editor.project.clips:
            self.statusBar().showMessage("Add timeline clips before exporting an EDL.")
            return
        path, _filter = QFileDialog.getSaveFileName(self, "Export EDL", f"{self.editor.project.name}.edl",
                                                    "CMX 3600 EDL (*.edl)", options=DIALOG_OPTIONS)
        if not path:
            return
        target = Path(path) if Path(path).suffix.lower() == ".edl" else Path(f"{path}.edl")
        if target.exists() and QMessageBox.question(
                self, "Replace EDL", f"'{target.name}' exists. Replace it?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            self.statusBar().showMessage("EDL export cancelled. The existing file was kept.")
            return
        text, skipped = project_to_edl(self.editor.project)
        try:
            target.write_text(text, encoding="ascii", errors="replace")
        except OSError as error:
            self._error("Export EDL", f"Could not write the EDL: {error}")
            return
        note = "; skipped " + ", ".join(f"{n} {why}" for why, n in skipped.items()) if skipped else ""
        self.statusBar().showMessage(f"EDL written: {target}{note}.")

    def export_xml(self) -> None:
        """Sequence > Export XML: Final Cut Pro 7 XML (xmeml) for Premiere Pro, Resolve and others."""
        from xml_export import project_to_xml
        if not self.editor.project.clips:
            self.statusBar().showMessage("Add timeline clips before exporting XML.")
            return
        path, _filter = QFileDialog.getSaveFileName(self, "Export XML", f"{self.editor.project.name}.xml",
                                                    "Final Cut Pro 7 XML (*.xml)", options=DIALOG_OPTIONS)
        if not path:
            return
        target = Path(path) if Path(path).suffix.lower() == ".xml" else Path(f"{path}.xml")
        if target.exists() and QMessageBox.question(
                self, "Replace XML", f"'{target.name}' exists. Replace it?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            self.statusBar().showMessage("XML export cancelled. The existing file was kept.")
            return
        text, skipped = project_to_xml(self.editor.project)
        try:
            target.write_text(text, encoding="utf-8")
        except OSError as error:
            self._error("Export XML", f"Could not write the file: {error}")
            return
        note = "; left out: " + ", ".join(f"{n} {why}" for why, n in skipped.items()) if skipped else ""
        self.statusBar().showMessage(f"XML written: {target}{note}.")

    def import_timeline_dialog(self) -> None:
        """File > Import Timeline: a timeline from another editor into a NEW sequence (interchange_import.py). The
        file is read first (no media opened); after the owner confirms, the media files that exist are probed and
        content-checked like Import Media, then sequence.import_timeline runs (one undo) and the report is shown."""
        from interchange_import import FILE_FILTER, read_timeline
        from media_bin import AUDIO_EXTENSIONS, IMAGE_EXTENSIONS, MediaEntry
        if self.job:
            self.statusBar().showMessage("Wait for the current job to finish before importing a timeline.")
            return
        path, _filter = QFileDialog.getOpenFileName(self, "Import Timeline", "", FILE_FILTER, options=DIALOG_OPTIONS)
        if not path:
            return
        if Path(path).name.lower() == "info.fcpxml" and Path(path).parent.suffix.lower() == ".fcpxmld":
            path = str(Path(path).parent)  # The bundle: its name becomes the sequence's name.
        folder = ""
        if Path(path).suffix.lower() == ".edl":
            folder = QFileDialog.getExistingDirectory(self, "Folder with the EDL's media (Cancel: search none)",
                                                      str(Path(path).parent), options=DIALOG_OPTIONS)
        try:
            timeline = read_timeline(path, folder or None, self.editor.project.frame_rate)
        except (ValueError, OSError) as error:
            self._error("Import Timeline", str(error))
            return
        files = timeline.media_files()
        found = [file for file in files if Path(file).is_file()]
        if QMessageBox.question(
                self, "Import Timeline",
                f"'{Path(path).name}' has {len(timeline.clips)} clips using {len(files)} media files "
                f"({len(found)} found on this computer). Cutroom will read the files it found and make a new "
                "sequence. Continue?") != QMessageBox.StandardButton.Yes:
            return

        def work(cancel, progress):
            probed = {}
            with self.content_policy.batch():
                for index, file in enumerate(found):
                    if cancel.is_set():
                        raise RenderCancelled("Import cancelled.")
                    suffix = Path(file).suffix.lower()
                    kind = "Audio" if suffix in AUDIO_EXTENSIONS else "Image" if suffix in IMAGE_EXTENSIONS \
                        else "Video"
                    try:
                        source, status = self._probe_entry(MediaEntry(Path(file), kind), cancel)
                        probed[file] = source if status in ("", "ok", "confirmed") else (
                            "held or refused by the content check; confirm it in the Media Bin, then import again")
                    except (MediaError, ValueError, OSError) as error:
                        probed[file] = str(error)
                    progress(round((index + 1) * 100 / max(1, len(found))))
            return probed

        def finished(probed):
            def probe(file):
                result = probed.get(file)
                if result is None or isinstance(result, str):
                    raise ValueError(result or "not read")
                return result
            names = []
            self.editor.media_probe = probe
            try:
                applied = self._edit(lambda: names.append(self.editor.import_timeline(path, folder)))
            finally:
                del self.editor.media_probe
            if not applied:
                return
            report = list(getattr(self.editor, "last_import_report", []))
            message = QMessageBox(self)
            message.setWindowTitle("Import Timeline")
            message.setIcon(QMessageBox.Icon.Information)
            message.setTextFormat(Qt.TextFormat.PlainText)
            message.setText(f"The new sequence '{names[0]}' is open.")
            message.setInformativeText("\n".join(report[:6]))
            message.setDetailedText("\n".join(report))
            message.exec()

        self._start_job(work, finished, "Reading the timeline's media", "import")

    def export_otio(self) -> None:
        """Sequence > Export OpenTimelineIO: cuts, speeds, gaps and markers for Resolve and other NLEs."""
        from otio_export import project_to_otio
        if not self.editor.project.clips:
            self.statusBar().showMessage("Add timeline clips before exporting OpenTimelineIO.")
            return
        path, _filter = QFileDialog.getSaveFileName(self, "Export OpenTimelineIO", f"{self.editor.project.name}.otio",
                                                    "OpenTimelineIO (*.otio)", options=DIALOG_OPTIONS)
        if not path:
            return
        target = Path(path) if Path(path).suffix.lower() == ".otio" else Path(f"{path}.otio")
        if target.exists() and QMessageBox.question(
                self, "Replace OTIO", f"'{target.name}' exists. Replace it?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            self.statusBar().showMessage("OTIO export cancelled. The existing file was kept.")
            return
        text, skipped = project_to_otio(self.editor.project)
        try:
            target.write_text(text, encoding="utf-8")
        except OSError as error:
            self._error("Export OpenTimelineIO", f"Could not write the file: {error}")
            return
        note = "; written as gaps: " + ", ".join(f"{n} {why}" for why, n in skipped.items()) if skipped else ""
        self.statusBar().showMessage(f"OpenTimelineIO written: {target}{note}.")

    def mixer_tracks(self):
        """Tracks that carry sound (audio tracks, and video tracks whose clips have sound)."""
        project = self.editor.project
        return [t for t in project.tracks if t.kind == "Audio" or any(
            c.track_id == t.id and not c.is_group and c.sound and project.source(c.source_id).has_audio
            for c in project.clips)]

    def show_audio_mixer(self) -> None:
        """Sequence > Audio Mixer: one strip per sound track (gain fader, pan, mute, solo). Each change is one undo."""
        tracks = self.mixer_tracks()
        if not tracks:
            self.statusBar().showMessage("Add clips with sound to use the mixer.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Audio Mixer")
        outer = QVBoxLayout(dialog)
        row = QHBoxLayout()
        outer.addLayout(row)
        strips = {}
        bus_names = list(self.editor.project.audio_buses)
        for track in tracks:
            column = QVBoxLayout()
            column.addWidget(QLabel(track.name))
            bus_combo = QComboBox()
            bus_combo.addItem("Master", "")
            for name in bus_names:
                bus_combo.addItem(name, name)
            bus_combo.setCurrentIndex(max(0, bus_combo.findData(getattr(track, "bus", ""))))
            bus_combo.setToolTip("Where this track's sound goes: straight to the master, or through a bus (submix) "
                                 "whose fader, pan and mute apply to every track routed to it.")
            bus_combo.setAccessibleName(f"{track.name} bus")
            bus_combo.currentIndexChanged.connect(lambda _index, track_id=track.id, combo=bus_combo: self._edit(
                lambda: self.editor.set_track_bus(track_id, combo.currentData() or "")))
            column.addWidget(bus_combo)
            fader = QSlider(Qt.Orientation.Vertical)
            fader.setRange(-600, 240)  # Tenths of a dB.
            fader.setValue(round(track.gain_db * 10))
            fader.setMinimumHeight(160)
            fader.setAccessibleName(f"{track.name} gain")
            readout = QLabel(f"{track.gain_db:+.1f} dB")
            pan = QSlider(Qt.Orientation.Horizontal)
            pan.setRange(-100, 100)
            pan.setValue(round(track.pan * 100))
            pan.setAccessibleName(f"{track.name} pan")
            mute, solo = QCheckBox("Mute"), QCheckBox("Solo")
            mute.setChecked(track.muted)
            solo.setChecked(track.solo)

            def commit(track_id=track.id, fader=fader, pan=pan, readout=readout):
                gain, balance = fader.value() / 10, pan.value() / 100
                readout.setText(f"{gain:+.1f} dB")
                current = self.editor.project.track(track_id)
                if (round(current.gain_db, 1), round(current.pan, 2)) != (round(gain, 1), round(balance, 2)):
                    self._edit(lambda: self.editor.set_track_state(track_id, gain_db=gain, pan=balance))
            fader.sliderReleased.connect(commit)
            pan.sliderReleased.connect(commit)
            fader.valueChanged.connect(lambda value, readout=readout: readout.setText(f"{value / 10:+.1f} dB"))
            mute.toggled.connect(lambda on, track_id=track.id: self._edit(
                lambda: self.editor.set_track_state(track_id, muted=on)))
            solo.toggled.connect(lambda on, track_id=track.id: self._edit(
                lambda: self.editor.set_track_state(track_id, solo=on)))
            for widget in (fader, readout, QLabel("Pan"), pan, mute, solo):
                column.addWidget(widget)
            row.addLayout(column)
            strips[track.id] = {"fader": fader, "pan": pan, "mute": mute, "solo": solo, "commit": commit, "bus": bus_combo}
        # Bus strips: one per audio bus (submix) in front of the master.
        bus_row = QHBoxLayout()
        buses = {}
        for name in bus_names:
            settings = self.editor.project.audio_buses[name]
            column = QVBoxLayout()
            column.addWidget(QLabel(f"Bus: {name}"))
            fader = QSlider(Qt.Orientation.Vertical)
            fader.setRange(-600, 240)
            fader.setValue(round(float(settings["gain_db"]) * 10))
            fader.setMinimumHeight(120)
            fader.setAccessibleName(f"Bus {name} gain")
            readout = QLabel(f"{float(settings['gain_db']):+.1f} dB")
            pan = QSlider(Qt.Orientation.Horizontal)
            pan.setRange(-100, 100)
            pan.setValue(round(float(settings["pan"]) * 100))
            pan.setAccessibleName(f"Bus {name} pan")
            mute = QCheckBox("Mute")
            mute.setChecked(bool(settings["muted"]))

            def commit_bus(name=name, fader=fader, pan=pan, readout=readout):
                gain, balance = fader.value() / 10, pan.value() / 100
                readout.setText(f"{gain:+.1f} dB")
                current = self.editor.project.audio_buses.get(name, {})
                if (round(float(current.get("gain_db", 0.0)), 1), round(float(current.get("pan", 0.0)), 2)) != (round(gain, 1), round(balance, 2)):
                    self._edit(lambda: self.editor.set_bus_state(name, gain_db=gain, pan=balance))
            fader.sliderReleased.connect(commit_bus)
            pan.sliderReleased.connect(commit_bus)
            fader.valueChanged.connect(lambda value, readout=readout: readout.setText(f"{value / 10:+.1f} dB"))
            mute.toggled.connect(lambda on, name=name: self._edit(lambda: self.editor.set_bus_state(name, muted=on)))
            remove = QPushButton("Remove Bus")
            remove.clicked.connect(lambda _checked=False, name=name: (self._edit(lambda: self.editor.remove_audio_bus(name)),
                                                                      dialog.accept(), self.show_audio_mixer()))
            for widget in (fader, readout, QLabel("Pan"), pan, mute, remove):
                column.addWidget(widget)
            bus_row.addLayout(column)
            buses[name] = {"fader": fader, "pan": pan, "mute": mute, "commit": commit_bus}
        add_bus = QPushButton("Add Bus...")
        add_bus.setToolTip("A submix: route several tracks (dialogue, music, effects) through one fader, pan and mute.")

        def add_bus_dialog():
            name, accepted = QInputDialog.getText(dialog, "Add Audio Bus", "Bus name (e.g. Dialogue, Music, Effects):")
            if accepted and name.strip() and self._edit(lambda: self.editor.add_audio_bus(name.strip())):
                dialog.accept()
                self.show_audio_mixer()
        add_bus.clicked.connect(add_bus_dialog)
        bus_row.addWidget(add_bus)
        bus_row.addStretch()
        outer.addLayout(bus_row)
        self._mixer = (dialog, strips)
        self._mixer_buses = buses
        dialog.exec()

    def export_stems(self) -> None:
        """Sequence > Export Audio Stems: one WAV per audible track in a NEW folder."""
        from stems import render_stems, stem_tracks
        if self.job:
            self.statusBar().showMessage("Wait for the current job before exporting stems.")
            return
        tracks = stem_tracks(self.editor.project)
        if not tracks:
            self.statusBar().showMessage("No audible track has sound to export (check mute/solo).")
            return
        parent = QFileDialog.getExistingDirectory(self, "Export Audio Stems into folder", "", options=DIALOG_OPTIONS)
        if not parent:
            return
        base = f"{self.editor.project.name} stems"
        name, number = base, 2
        while (Path(parent) / name).exists():
            name, number = f"{base} ({number})", number + 1
        snapshot = Project.from_dict(self.editor.project.to_dict())

        def done(folder):
            self.statusBar().showMessage(f"{len(tracks)} WAV stems (48 kHz, 24-bit) written to {folder}.")
        self._start_job(lambda cancel, progress: render_stems(snapshot, parent, name, cancel_event=cancel,
                                                              progress=progress),
                        done, "Exporting audio stems", "stems")

    def _translate_in_background(self, commands) -> bool:
        """The Captions panel's Translate... (captions.translate without finished texts) runs as a background job
        (translate_captions_job); the commands before it (the open caption's unsaved words) run first, as their
        own step. True when it was taken here."""
        if not commands:
            return False
        command_id, args = commands[-1]
        if command_id != "captions.translate" or not isinstance(args, dict) or "translations" in args \
                or args.get("engine", "auto") != "auto":
            return False
        if len(commands) > 1:
            self._run_panel_commands("Caption words", list(commands[:-1]))
        self.translate_captions_job(dict(args))
        return True

    def caption_translation_engine_for_video(self):
        """(engine or None, note): the translation engine of the open video's AI mode (caption_translate.
        engine_for_video): Paid / Mixed - the connected paid provider after the one-time consent, held to the
        video's budget; Local - the local model when it is on this PC. The editor keeps it
        (Editor.caption_translation_engine), so captions.translate from an agent uses the same engine. None and no
        note: the owner cancelled the Local / Paid / Mixed question."""
        import caption_translate
        from ai_budget import Guard, GuardedProvider
        controller = self.auto_edit
        video = controller.video_mode()
        if video is None:
            return None, ""

        def guard(provider, choice):
            project = self.editor.project
            budget = Guard(controller.ledger, project.id, ask=controller._ask_budget, name=project.name)
            return GuardedProvider(provider, budget, choice["provider"], choice["model"], caption_translate.TASK)

        engine, note = caption_translate.engine_for_video(controller.settings, video[0], consent=controller._consent,
                                                          guard=guard, models_dir=self.data_dir / "models")
        self.editor.caption_translation_engine = engine
        return engine, note

    def translate_captions_job(self, args: dict) -> bool:
        """Translate... (captions.translate ``args``): the engine of this video's AI mode translates the captions in
        a background job with progress and Cancel; a paid engine shows its cost first. At the end the new caption
        track is ONE undo (captions.translate with the finished texts). Quran verses, protected and Arabic captions
        never reach the engine (caption_translate.gather). False when nothing started."""
        import caption_translate as ct
        title = "Translate Captions"
        if self.job:
            self.statusBar().showMessage("Wait for the current job to finish, then translate the captions.")
            return False
        language = args.get("language", "en")
        try:
            if language not in ct.TARGETS:
                raise ValueError("Translate into English or Urdu.")
            glossary = ct.load_glossary(getattr(self.editor, "caption_glossary_path", None))
            items = ct.gather(self.editor.project, args.get("clip_ids"),
                              lines=getattr(self.editor, "quran_translation", None))
        except (ValueError, KeyError, OSError) as error:
            self._error(title, str(error))
            return False
        speech = [item for item in items if item.kind == "speech"]
        if not speech:  # Only verses and kept captions: no engine is needed, the track is made at once.
            return self._edit(lambda: command_layer.run(self.editor, "captions.translate", dict(args)))
        source = args.get("source_language") or ct.guess_language(item.text for item in speech)
        if source == language:
            self._error(title, f"These captions are already in {ct.LANGUAGES[language]}. Choose the other language.")
            return False
        engine, note = self.caption_translation_engine_for_video()
        if engine is None:
            if note:
                self._error(title, note)
            return False
        if isinstance(engine, ct.ProviderEngine):
            from ai_budget import usd
            try:
                texts = [ct.protect(item.text, glossary, source, language).text for item in speech]
                cost = engine.estimate(texts, source, language)
            except (ValueError, KeyError) as error:
                self._error(title, f"The cost of the translation could not be worked out: {error} Nothing was sent.")
                return False
            answer = QMessageBox.question(
                self, title, f"Translate {len(speech)} captions with the paid AI? It costs about "
                f"{usd(cost.likely_usd)} (at most {usd(cost.most_usd)}) from this video's budget. Only the caption "
                "words are sent; Quran verses are never sent.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                self.statusBar().showMessage(ct.NOT_SENT)
                return False

        def work(cancel, progress):
            progress(5, f"Translating {len(speech)} captions...")
            texts = ct.translations_for(items, None, glossary, source, language, engine)
            if cancel.is_set():
                raise RenderCancelled("Operation cancelled.")
            progress(100)
            return texts

        def done(texts):
            final = dict(args, translations=texts, source_language=source)
            outcome = {}

            def run():
                outcome["result"] = command_layer.run(self.editor, "captions.translate", final)
            if not self._edit(run):
                return
            result = outcome["result"]
            words = f"{result['captions']} captions on the {result['track']} track (one undo)."
            if result["notes"]:
                words += " " + " ".join(result["notes"][:3])
            self.statusBar().showMessage(words)

        self._start_job(work, done, f"Translating the captions into {ct.LANGUAGES[language]}", "translate")
        return True

    def record_voice_over(self) -> bool:
        """Edit > Record Voice-over... (voice_record.py, the owner's answer R44): his own voice from a microphone,
        placed at the playhead on a Voice-over track as ONE undo (audio.place_recorded_voice); asks before it plays
        over recitation. False when nothing was placed."""
        import voice_record
        return voice_record.run_from_window(self)

    def generate_voice_over(self) -> bool:
        """Edit > Generate Voice-over... (voice_generate.py): a Paid or Mixed video with a Gemini key only. The
        dialog checks the script (no Quran verses, no one's voice) and shows the cost; Gemini reads it in a
        background job held to this video's budget; the WAV (in "<project folder>/Cutroom Voice", marked as a
        synthetic voice) goes on a Voice-over track at the playhead as ONE undo (audio.generate_voice, which finds
        the file just made, so nothing is sent or paid twice). False when nothing started."""
        import voice_generate as vg
        from ai_budget import Guard, usd
        from voice_dialog import VoiceOverDialog
        title = "Generate Voice-over"
        if self.job:
            self.statusBar().showMessage("Wait for the current job to finish, then generate the voice-over.")
            return False
        controller = self.auto_edit
        video = controller.video_mode()
        if video is None:
            return False
        project = self.editor.project
        guard = Guard(controller.ledger, project.id, ask=controller._ask_budget, name=project.name)
        engine, note = vg.engine_for_video(controller.settings, video[0], guard=guard)
        if engine is None:
            self._error(title, note)
            return False
        spent = controller.ledger.read(project.id)["spent_usd"]
        dialog = VoiceOverDialog(self, model=engine.model, mode_words=f"{video[0].capitalize()}, budget "
                                                                     f"{usd(video[1])}, {usd(spent)} spent")
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self.statusBar().showMessage("No voice-over was made. Nothing was sent.")
            return False
        values = dialog.values()
        folder = (self.project_path.parent / "Cutroom Voice") if self.project_path else (self.data_dir / "voice")
        self.editor.voice_engine, self.editor.voice_folder = engine, folder
        start = int(self._playhead_ms)

        def work(cancel, progress):
            progress(5, "Gemini is reading the script...")
            try:  # Every refusal or failure in plain words (VoiceRefused, the budget's stop, the service's error).
                return engine.make(values["script"], values["language"], values["voice"], values["style"], folder)
            except (ValueError, InterruptedError, RuntimeError, OSError) as error:
                return {"error": str(error)}

        def done(made):
            if made.get("error"):
                self.statusBar().showMessage("No voice-over was placed.")
                self._error(title, made["error"])
                return
            outcome = {}

            def run():
                outcome["result"] = command_layer.run(self.editor, "audio.generate_voice",
                                                      {**values, "start_ms": start, "engine": "auto"})
            if self._edit(run):
                result = outcome["result"]
                self.statusBar().showMessage(
                    f"Voice-over placed at the playhead: {result['seconds']:.1f} s, cost {usd(made['usd'])}, marked "
                    "as a synthetic voice (one undo).")

        self._start_job(work, done, "Generating the voice-over", "voice")
        return True

    def export_sidecar(self, fmt: str) -> None:
        from subtitles import cues_to_sidecar, sidecar_track_choice
        by_track, first = sidecar_track_choice(self.editor.project)
        caption_cues = by_track.get(first, [])
        if len(by_track) > 1:
            # One caption track a file (a translation is its own language's file); the original is offered first.
            names = list(by_track)
            name, accepted = QInputDialog.getItem(
                self, f"Export Captions ({fmt.upper()})", "This project has more than one caption track. Which "
                "track goes in the file?", names, names.index(first), False)
            if not accepted:
                self.statusBar().showMessage("Export cancelled. Nothing was written.")
                return
            first, caption_cues = name, by_track[name]
        several = len(by_track) > 1
        if not caption_cues and not self.editor.project.markers:
            self.statusBar().showMessage(
                "Add a caption track (Presets > Create Editable Captions) or timeline markers first."
            )
            return
        suggested = f"{self.editor.project.name} - {first}.{fmt}" if several else f"{self.editor.project.name}.{fmt}"
        path, _filter = QFileDialog.getSaveFileName(
            self, f"Export Captions ({fmt.upper()})", suggested, self.SIDECAR_FILTER,
            options=DIALOG_OPTIONS,
        )
        if not path:
            return
        target = Path(path)
        # Prefer the editable caption track; fall back to markers as before.
        project = self.editor.project
        text = (cues_to_sidecar(caption_cues, fmt, width=project.width, height=project.height) if caption_cues
                else markers_to_sidecar(project, fmt))
        if target.exists() and (
            QMessageBox.question(
                self, "Replace Sidecar",
                f"'{target.name}' exists. Replace it?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            ) != QMessageBox.StandardButton.Yes
        ):
            self.statusBar().showMessage("Export cancelled. The existing sidecar was kept.")
            return
        try:
            target.write_text(text, encoding="utf-8")
        except OSError as error:
            self._error("Export Captions", f"Could not write the sidecar: {error}")
            return
        self.statusBar().showMessage(
            f"Captions exported as {fmt.upper()} ({len(caption_cues) if caption_cues else len(self.editor.project.markers)} cues"
            f" from {('the caption track ' + first) if caption_cues else 'markers'}): {target.name}"
        )

    def import_sidecar(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self, "Import Captions", "", self.SIDECAR_FILTER, options=DIALOG_OPTIONS,
        )
        if not path:
            return
        try:
            cues = parse_sidecar(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError) as error:
            self._error("Import Sidecar", f"'{Path(path).name}' could not be imported: {error}")
            return
        stats = sidecar_statistics(cues)
        if self._edit(lambda: self.editor.add_markers_from_cues(cues)):
            self.statusBar().showMessage(
                f"Imported {len(cues)} caption cues as timeline markers "
                f"({stats['cps_mean']:.1f} characters/second average). One undo step."
            )

    def _selected_source_media(self):
        """File path for the selected timeline clip's source, or None + status."""
        clip = self._selected_clip()
        if not clip:
            return None
        source = self.editor.project.source(clip.source_id)
        if not source.path or not Path(source.path).is_file():
            self.statusBar().showMessage(
                "Select a timeline clip backed by a local media file to analyze."
            )
            return None
        return source

    def analyze_source_activity(self) -> None:
        """Rules-based activity facts: speech spans and scene changes (no models)."""
        if not getattr(self, "_auto_edit_verified", False):
            self.statusBar().showMessage("Source activity analysis is not yet available.")
            return
        if self.job:
            return
        source = self._selected_source_media()
        if not source:
            return
        media = source.path

        def work(cancel_event, progress):
            speech = speech_segments(media, cancel_event)
            scenes = scene_changes(media, cancel_event)
            return speech, scenes

        self._start_job(work, self._show_activity, f"Analyzing activity: {source.name}", "analyze")

    def _show_activity(self, report: tuple) -> None:
        speech, scenes = report
        lines = [
            "Audio activity spans (not speech detection):" if speech else "No audio activity was detected:",
            *(f"  {start / 1000:.2f}s - {end / 1000:.2f}s" for start, end in speech),
            f"Scene changes: {len(scenes)}",
            *(f"  {cue / 1000:.2f}s" for cue in scenes[:20]),
        ]
        self.statusBar().showMessage(
            f"Activity analysis: {len(speech)} audio activity span(s), {len(scenes)} scene change(s)."
        )
        QMessageBox.information(self, "Source Activity", "\n".join(lines), DIALOG_OPTIONS)

    def draft_short(self) -> None:
        if not getattr(self, "_auto_edit_verified", False):
            self.statusBar().showMessage("Short draft planning is not yet available.")
            return
        if self.job:
            return
        source = self._selected_source_media()
        if not source:
            return
        if source.media_type != "Video" or not source.has_video:
            self.statusBar().showMessage("Short drafts require a video source.")
            return
        source = deepcopy(source)
        media = source.path
        duration_ms = source.duration_ms

        def work(cancel_event, progress):
            speech = speech_segments(media, cancel_event)
            scenes = scene_changes(media, cancel_event)
            total = duration_ms or read_duration_ms(media, cancel_event)
            plan = propose_short(speech, total)
            report = proposal_report(source.name, speech, scenes, plan)
            draft = draft_from_source(f"{source.name} - Short draft", source, plan) if plan else None
            return report, draft

        self._start_job(work, self._offer_draft, "Planning a Short draft", "analyze")

    def _offer_draft(self, result: tuple) -> None:
        report, draft = result
        if draft is None:
            QMessageBox.information(self, "Short Draft Proposal", report + "\nNo draft was generated. Nothing was written.")
            return
        dialog = DraftReviewDialog(draft, report, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self.statusBar().showMessage("Draft proposal closed. Nothing was written.")
            return
        try:
            reviewed = apply_draft_review(draft, dialog.review())
            path, _filter = QFileDialog.getSaveFileName(
                self, "Save Short Draft", "", PROJECT_FILTER, options=DIALOG_OPTIONS,
            )
            if not path:
                self.statusBar().showMessage("Draft save cancelled. Nothing was written.")
                return
            save_new_project(reviewed, path)
        except FileExistsError:
            self._error("Save Short Draft", "That file already exists. Choose a new filename; no existing file was changed.")
            return
        except (OSError, ValueError) as error:
            self._error("Save Short Draft", f"The draft could not be saved: {error}")
            return
        self.statusBar().showMessage(
            "Short draft saved as a separate project. Neither the original project nor the source media changed."
        )

    def find_shorts(self) -> None:
        """Auto Edit > Find Shorts...: the Shorts inside the long video (shorts_dialog.FindShortsDialog, not modal).
        A row's play button moves the playhead to the passage and plays it; Make Shorts makes new vertical
        sequences, one undo step each, and the main edit stays as it is."""
        if self.job or self._composition_workspace:
            self.statusBar().showMessage("Finish the current job (or close the composition) first.")
            return
        from shorts_dialog import FindShortsDialog
        previous = getattr(self, "_shorts_dialog", None)
        if previous is not None:
            previous.reject()  # One Find Shorts window at a time; its measuring stops.
        dialog = FindShortsDialog(self)

        def play(position: int) -> None:
            self._seek_timeline(position)
            if not self.live_playback.playing:
                self.toggle_timeline_play()
        dialog.seekRequested.connect(play)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        dialog.destroyed.connect(lambda _object=None: setattr(self, "_shorts_dialog", None))
        self._shorts_dialog = dialog
        dialog.show()

    def find_shots_dialog(self) -> None:
        """Auto Edit > Find Shots...: search the Media Bin and the asset library for shots by what they show (the
        picture model) or by names, folders, tags and spoken words (broll_dialog.FindShotsDialog, not modal)."""
        import broll_dialog
        broll_dialog.open_find_shots(self)

    def propose_broll_dialog(self) -> None:
        """Auto Edit > Propose B-roll...: the review list for the selected talk clip; Place puts the ticked pictures
        on a B-roll track above it, sound off, never over recitation - one undo (broll_dialog.ProposeBrollDialog)."""
        if self.job or self._composition_workspace:
            self.statusBar().showMessage("Finish the current job (or close the composition) first.")
            return
        import broll_dialog
        broll_dialog.open_propose(self)

    def make_chapters_dialog(self) -> None:
        """Auto Edit > Make Chapters...: the chapters of the open sequence (chapters.py: topic changes of the
        transcript, each recognised recitation named by its verses, YouTube's rules) shown as "0:00 Title" lines;
        Make writes them as blue markers through the window's one edit path (one undo). Titles come from the topic
        words, without a model. When the owner's own markers already make the chapters (chapters.decide: chapter
        markers, or named markers that look like sections - question 110) it says so, with the markers used and
        skipped, and OK makes them from the transcript instead."""
        if self.job or self._composition_workspace:
            self.statusBar().showMessage("Finish the current job (or close the composition) first.")
            return
        import chapters
        project = self.editor.project
        found = chapters.from_project(project)
        if chapters.markers_decide(project):
            decision = chapters.decide(project)
            text = ("Your markers already make the chapters. Publishing writes them into the description:\n\n"
                    + chapters.description_text(decision.chapters) + "\n\n" + decision.summary())
            if not found:
                QMessageBox.information(self, "Make Chapters", text)
                return
            answer = QMessageBox.question(
                self, "Make Chapters", text + "\n\nOK makes chapters from the transcript instead (blue markers; "
                "they are then used). Cancel keeps your markers as the chapters.",
                QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
            if answer == QMessageBox.StandardButton.Ok and self._edit(
                    lambda: self.editor.make_chapters(from_transcript=True)):
                self.statusBar().showMessage(f"{len(found)} chapters added as blue markers (one undo).")
            return
        own = [marker for marker in project.markers if chapters.MARKER_TAG not in str(marker.comment or "")]
        mine = chapters.from_markers(own, project.duration_ms) if own else None
        skipped = f"\n\nYour markers are not used as chapters:\n{mine.summary()}" if mine and not mine.chapters else ""
        if not found:
            QMessageBox.information(
                self, "Make Chapters", "This sequence does not make chapters yet. YouTube needs at least three, the "
                "first at 0:00 and each 10 seconds or longer, and the transcript did not give that many topics. "
                "Transcribe the talk first (Sequence > Transcribe Media Offline), or add markers by hand." + skipped)
            return
        made_before = len(chapters.chapter_markers(project))
        replaced = (f"\n\nThe {made_before} chapter markers made before will be replaced; your own markers stay."
                    if made_before else "")
        answer = QMessageBox.question(
            self, "Make Chapters", "These chapters go on the timeline as blue markers. Rename or move them there; "
            "Publishing writes them into the description.\n\n" + chapters.description_text(found) + replaced
            + skipped, QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Ok:
            return
        if self._edit(lambda: self.editor.make_chapters()):
            self.statusBar().showMessage(f"{len(found)} chapters added as blue markers (one undo).")

    def assemble_from_script(self) -> None:
        """Auto Edit > Assemble from Script...: the best take of each script line placed on the timeline
        (script_dialog.AssembleFromScriptDialog, not modal). A row's play button moves the playhead to the take once
        it is on the timeline and plays it; Assemble is one undo step through the window's one edit path."""
        if self.job or self._composition_workspace:
            self.statusBar().showMessage("Finish the current job (or close the composition) first.")
            return
        from script_dialog import AssembleFromScriptDialog
        previous = getattr(self, "_script_dialog", None)
        if previous is not None:
            previous.reject()  # One Assemble from Script window at a time; its measuring stops.
        rows = self.media_table.selectionModel().selectedRows()
        selected = [self.media_table.item(row.row(), 0).data(Qt.ItemDataRole.UserRole) for row in rows]
        dialog = AssembleFromScriptDialog(self, selected_source_ids=[item for item in selected if item])

        def play(position: int) -> None:
            self._seek_timeline(position)
            if not self.live_playback.playing:
                self.toggle_timeline_play()
        dialog.seekRequested.connect(play)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        dialog.destroyed.connect(lambda _object=None: setattr(self, "_script_dialog", None))
        self._script_dialog = dialog
        dialog.show()

    # ----- the generators (plan v2 Phase C "Chart, counter, callout and kinetic-type generators"): each dialog
    # (generator_dialogs.py) collects the values and generator_dialogs.run places the instance at the playhead
    # through the window's one edit path (one undo), or replaces the selected instance of the same kind.
    def chart_dialog(self) -> None:
        """Picture and Motion > Chart...: a bar, line or pie chart from pasted numbers or a CSV (the data shown as
        a table first) as a template instance at the playhead; its words in Picture and Motion > Template."""
        import generator_dialogs
        generator_dialogs.run(self, "chart")

    def counter_dialog(self) -> None:
        """Picture and Motion > Counter...: an animated number from one value to another (separators, prefix /
        suffix, Urdu or Eastern Arabic digits, easing) as a template instance at the playhead."""
        import generator_dialogs
        generator_dialogs.run(self, "counter")

    def callout_dialog(self) -> None:
        """Picture and Motion > Callout...: a circle, box or arrow with a label pointing at a place on the picture
        (x, y, size in pixels), fading in, as a template instance at the playhead."""
        import generator_dialogs
        generator_dialogs.run(self, "callout")

    def kinetic_type_dialog(self) -> None:
        """Picture and Motion > Kinetic Type...: the words of a text, or of the selected caption, entering one by
        one or line by line with a motion, timed to the spoken words when the caption has their times."""
        import generator_dialogs
        generator_dialogs.run(self, "kinetic")

    def map_dialog(self) -> None:
        """Picture and Motion > Map... (plan v2 Phase C "Animated documentary maps", maps.py): countries, routes
        that draw themselves, pins with Urdu / Arabic / English labels and a camera move, as a template instance at
        the playhead; a selected map reopens with its places and is replaced in one undo."""
        import generator_dialogs
        generator_dialogs.run(self, "map")

    def insert_motion_graphics(self) -> None:
        """Picture and Motion > Insert Motion Graphics (Remotion / HyperFrames)... (engines_dialog.py): a
        composition of an engine the owner installed, its words, a render on a worker with progress and Cancel,
        then engine.render_layer puts it on a new top video track at the playhead (one undo)."""
        import engines_dialog
        engines_dialog.open_for_window(self)

    def review_cuts(self) -> None:
        """Auto Edit > Review Cuts (Fast)... (plan v2 Phase C "Review player"; review_player.py): the open sequence's
        main track played cut after cut straight from the source files - nothing rendered, no effects - with the
        latest AI edit's reason at each cut (the changes overlay's records, when they are about this sequence).
        Enter in that window moves the playhead here to the cut just heard."""
        import review_player
        project = self.editor.project
        current = getattr(getattr(self, "_ai_changes_presenter", None), "current", None)
        changes = current.changes if current is not None and current.sequence == project.sequence_name else ()
        model = review_player.build_model(project, changes)
        if not model.segments:
            self.statusBar().showMessage("Review Cuts: the timeline has no clips to play yet.")
            return
        if self.live_playback.playing:
            self._pause_live_playback()  # One sound at a time.
        old = getattr(self, "_review_cuts_window", None)
        if old is not None:
            try:
                old.close()
            except RuntimeError:  # Its C++ object is gone.
                pass
        # It plays at once - except with no screen (the Self-Test's interface pass): nobody would hear it.
        from PySide6.QtGui import QGuiApplication
        heard = QGuiApplication.platformName() != "offscreen"
        window = self._review_cuts_window = review_player.ReviewCutsWindow(model, self, seek=self._seek_timeline,
                                                                           autoplay=heard)
        window.show()
        window.raise_()
        window.activateWindow()

    def ai_changes(self):
        """The changes overlay's presenter (auto_edit_review.AIChangesPresenter; plan v2 B5, section 6.4 row 3):
        Auto Edit records each applied plan on it, the menu action Show AI Changes on Timeline toggles it, and the
        owner's next edit clears it. Made on first use."""
        presenter = getattr(self, "_ai_changes_presenter", None)
        if presenter is None:
            from auto_edit_review import AIChangesPresenter
            presenter = self._ai_changes_presenter = AIChangesPresenter(self)
        return presenter

    def restore_ai_checkpoint(self) -> None:
        """Auto Edit > Restore AI Checkpoint...: the checkpoints Auto Edit saved before its edits of this project,
        newest first; Restore brings the whole project back to that moment as one undo step (Ctrl+Z undoes it)."""
        if self.job or self._composition_workspace:
            self.statusBar().showMessage("Finish the current job (or close the composition) first.")
            return
        try:
            checkpoints = self.auto_edit.checkpoints.list(self.editor.project.id)
        except (OSError, ValueError) as error:
            self._error("Restore AI Checkpoint", str(error))
            return
        if not checkpoints:
            self.statusBar().showMessage("This project has no AI checkpoints yet: Auto Edit saves one before each "
                                         "of its edits.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Restore AI Checkpoint")
        dialog.resize(640, 360)
        layout = QVBoxLayout(dialog)
        note = QLabel("Auto Edit saved the project before each of its edits. Restoring brings the WHOLE project back "
                      "to that moment - every sequence and the Media Bin included - and your changes since then go "
                      "with it. It is one step: Ctrl+Z undoes the restore.")
        note.setWordWrap(True)
        layout.addWidget(note)
        choices = QListWidget()
        for item in checkpoints:
            stamp = datetime.fromtimestamp(item.created).strftime("%Y-%m-%d %H:%M:%S")
            choices.addItem(f"{stamp} - {item.label} (sequence '{item.sequence}')")
        choices.setCurrentRow(0)
        layout.addWidget(choices)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Restore")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        self._checkpoint_dialog = dialog
        if dialog.exec() != QDialog.DialogCode.Accepted or choices.currentRow() < 0:
            return
        chosen = checkpoints[choices.currentRow()]
        try:
            project = self.auto_edit.checkpoints.load(chosen)
        except ValueError as error:
            self._error("Restore AI Checkpoint", str(error))
            return
        if self._edit(lambda: self.editor.restore_checkpoint(project)):
            stamp = datetime.fromtimestamp(chosen.created).strftime("%H:%M:%S")
            self.statusBar().showMessage(f"The project is back as it was at {stamp} ({chosen.label}). Ctrl+Z undoes "
                                         "the restore.")

    def manage_source_protection(self) -> None:
        """Auto Edit > Protected Source Ranges...: mark, correct, extend or remove the protected parts (Quran
        recitation, quotations) of the selected clip's media - one undo. Switched on by the owner's decision of
        12 November 2026; its hands-on checks stay pending (the dialog says so)."""
        if self.job:
            return
        source = self._selected_source_media()
        if not source:
            return
        if source.media_type not in ("Video", "Audio") or not source.has_audio:
            self.statusBar().showMessage("Protected ranges are for a recording with sound (a video or a sound "
                                         "file).")
            return
        dialog = ProtectedRangesDialog(source, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            ranges = dialog.ranges()
            if self._edit(lambda: self.editor.set_source_protected_ranges(source.id, ranges)):
                self.statusBar().showMessage("Protected source ranges saved as one undoable edit.")

    def closeEvent(self, event) -> None:
        if self.job:
            if QMessageBox.question(self, "Running media job", "Cancel the running job and close when it stops?", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
                self._close_when_idle = True
                self.job.cancel()
            event.ignore()
            return
        if not self._confirm_unsaved():
            event.ignore()
            return
        self._queue_running = False  # Waiting items stay in queue.json for the next start.
        self._queue_awake.release()  # Windows may sleep again (decision Q21).
        self.autosave_timer.stop()
        self.shuttle_timer.stop()
        self.live_playback.stop()
        if not self.live_preview.stop():
            logging.getLogger("cutroom").warning("The paused-frame worker did not stop before closing.")
        import frame_server
        frame_server.POOL.close_all()  # The persistent paused-frame decoders (step 8).
        import onnx_runtime
        onnx_runtime.set_device("cpu")  # As a process starts (R42): later work in this process keeps the CPU's results.
        self.auto_edit.shutdown()  # Watch folders and the local model server (step 9).
        self.vidu.shutdown()  # Stops listening for corrections; releases the Editor's default data (step 10).
        if getattr(self, "style_library_panel", None) is not None:
            self.style_library_panel.shutdown()  # A story being made stops first (its thread is the panel's).
        self._closing_waveforms = True
        self._vision_timer.stop()
        self.vision.paused.clear()  # A held analysis sees its cancel at once.
        for background in (self._waveform_job, self._thumb_job, self._proxy_job, self._vision_job,
                           *self._extension_jobs):
            if background is not None:
                background.cancel()
                background.wait(3000)
        # A content check of the project's files writes its verdicts into the data folder: it stops after the file
        # it is on, and the window waits for it, so no closed window's thread writes there later (suite of 15 Nov).
        self._content_checks_stop.set()
        for check in self._content_checks:
            check.join(self.CONTENT_CHECK_WAIT_S)
            if check.is_alive():
                logging.getLogger("cutroom").warning("A content check did not stop before closing.")
        try:
            self.commands.save()
            self.workspace_settings.save(self, workspaces=self.workspaces)
        except (OSError, ValueError):
            logging.getLogger("cutroom").exception("Could not persist workspace settings")
        self.preview.clear()
        self.source_monitor.clear()  # Its player and its level-meter job stop too (row 8).
        try:
            self._policy_signals.checked.disconnect(self._policy_checks_done)  # A content check may still be running.
        except (RuntimeError, TypeError):
            pass
        if self._self_test is not None:  # A Self-Test still running is stopped with the editor.
            state, self._self_test = self._self_test, None
            state["process"].kill()
            state["process"].waitForFinished(3000)
            state["pause"].unlink(missing_ok=True)
        self.command_log.stop()  # Writes what is still queued, then stops listening.
        self.command_journal.stop()  # The same for the command journal.
        if self._log_handler is not None:
            logging.getLogger("cutroom").removeHandler(self._log_handler)
            self._log_handler.close()
            self._log_handler = None
        # The Editor class, ai_local and the cache folders get back what they had before this window: a later window,
        # a headless job or the MCP server in this process finds no closed window's libraries, gate or data folder.
        self._release_editor_settings()
        event.accept()
