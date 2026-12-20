"""Latest-request-wins paused pixels, independent of audiovisual preparation."""

import hashlib
import os
from pathlib import Path
import time
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QGuiApplication

from background_jobs import Job
from cache_ownership import FRAME_NAME, cache_epoch, advance_cache_epoch, frame_destination, is_pinned, pinned_names, protect_paths
from frame_identity import invalidate_fonts, visual_frame_identity
from project import clone_data  # Equivalent to deepcopy for project trees, ~5x faster.
from media_engine import clear_timebase_hints, render_frame


class LivePreview(QObject):
    """Paused frames: newest request wins, in-flight work is never wasted.

    Scheduling (measured fix): a newer request no longer cancels the render in
    flight. Cancelling on every scrub/slider step meant NOTHING finished while
    the user kept moving (baseline: 1 frame presented for 25 events). Now the
    in-flight frame finishes, is published to the cache and offered as an
    ``intermediateReady`` frame (only if nothing newer was presented), and the
    single newest pending request starts immediately afterwards. Idle requests
    start at once (no trailing debounce); cache hits present even while a
    worker is busy. ``frameReady`` is still emitted only for the newest token.
    Explicit cancel()/clear_cache()/stop() still cancel and never publish.
    """
    frameReady = Signal(str, int, float)
    intermediateReady = Signal(str, int, float)
    failed = Signal(str, int)
    busyChanged = Signal(bool)
    MAX_FILES = 128
    MAX_BYTES = 256 * 1024 * 1024
    YOUNG_FRACTION = .3

    def __init__(self, cache_dir: Path, parent=None):
        super().__init__(parent)
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.cache_epoch = cache_epoch(self.cache_dir)
        self.generation = 0
        self.job = None
        self.pending = None
        self.active = None
        self.last_request_time = 0.0
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._start)
        self.metrics = {}
        self._protected_cache_names = pinned_names(self.cache_dir)
        self._clear_requested = False
        self._pin_error = False
        self._presented_token = 0  # Newest token whose pixels were offered.
        self._expected_ms = 500.0  # EWMA of recent worker times.
        self._active_started = 0.0
        self._active_from_cancel = False
        self._next_from_cancel = False
        app = QGuiApplication.instance()
        if app:
            app.fontDatabaseChanged.connect(invalidate_fonts)

    def request(self, project, position_ms, *, height=None, bypass_effects=False, delay_ms=0):
        # A user can explicitly import a generated PNG as source media. Once
        # referenced, it is no longer disposable for this session's eviction.
        self.generation += 1
        token = self.generation
        self.last_request_time = time.perf_counter()
        self.metrics[token] = {"requested_at": self.last_request_time, "position_ms": position_ms,
                               "cache_hit": False, "processes": 0}
        self.metrics = dict(list(self.metrics.items())[-128:])
        try:
            from composition_data import iter_sources
            self.protect_paths(source.path for source in iter_sources(project))
            visual_key, description = visual_frame_identity(project, position_ms, height=height,
                                                     bypass_effects=bypass_effects)
            key = hashlib.sha256((self.cache_epoch + visual_key).encode("ascii")).hexdigest()
        except (OSError, ValueError, RuntimeError) as error:
            self.cancel(increment=False)
            QTimer.singleShot(0, lambda message=str(error): self.failed.emit(message, token)
                              if token == self.generation else None)
            return token
        request = {"token": token, "project": clone_data(project), "position": position_ms,
                   "height": height, "bypass": bypass_effects, "key": key, "visual_key": visual_key,
                   "description": description, "requested": self.last_request_time}
        self.metrics[token]["identity_ms"] = (time.perf_counter() - self.last_request_time) * 1000
        if self.job and self.active["key"] == key and not self.job.cancel_event.is_set():
            # Reuse work, but associate it with the NEW token/label/revision.
            self.active = request
            self.pending = None
            self.timer.stop()
            self.metrics[token]["deduplicated"] = True
        else:
            self.pending = request  # Replaces any older pending request.
            cached = frame_destination(self.cache_dir, key)
            if cached.is_file() or not self.job:
                self.timer.start(0 if cached.is_file() else delay_ms)
            elif (not self.job.cancel_event.is_set() and not self._active_from_cancel
                  and (time.perf_counter() - self._active_started) * 1000 < self.YOUNG_FRACTION * self._expected_ms):
                # A just-started render is cheap to abandon for the newest
                # request; never twice in a row, so scrubbing cannot starve.
                self.job.cancel()
                self._next_from_cancel = True
                self.timer.stop()
            else:
                # Keep the in-flight render: its result is still useful
                # feedback, and finished() starts this pending request.
                self.timer.stop()
        self.busyChanged.emit(True)
        return token

    def cancel(self, *, increment=True):
        if increment:
            self.generation += 1
        self.pending = None
        self.timer.stop()
        if self.job:
            self.job.cancel()
        else:
            self.busyChanged.emit(False)

    def stop(self, wait_ms=3000):
        self.cancel()
        return not self.job or self.job.wait(wait_ms)

    def protect_paths(self, paths):
        try:
            self._protected_cache_names.update(protect_paths(self.cache_dir, paths))
        except OSError:
            self._pin_error = True  # Never evict when source protection failed.
            raise

    def clear_cache(self):
        self.cache_epoch = advance_cache_epoch(self.cache_dir)
        self.cancel()
        clear_timebase_hints()
        self._clear_requested = bool(self.job)
        self._trim_cache(None, clear=True)

    def _present(self, request, path):
        token = request["token"]
        if token <= self._presented_token:
            return  # Never show older pixels after newer ones.
        elapsed = (time.perf_counter() - request["requested"]) * 1000
        if token in self.metrics:
            self.metrics[token]["render_ready_ms"] = elapsed
        self._presented_token = token
        if token == self.generation:
            self.frameReady.emit(str(path), token, elapsed)
        else:
            if token in self.metrics:
                self.metrics[token]["intermediate"] = True
            self.intermediateReady.emit(str(path), token, elapsed)

    def mark_presented(self, token):
        """Called by CanvasView AFTER painting; frameReady is only readiness."""
        if token in self.metrics and "presented_ms" not in self.metrics[token]:
            self.metrics[token]["presented_ms"] = (time.perf_counter() - self.metrics[token]["requested_at"]) * 1000

    def _start(self):
        if self.pending is None:
            return
        destination = frame_destination(self.cache_dir, self.pending["key"])
        if destination.is_file() and destination.stat().st_size:
            # A cache hit needs no worker, so it is shown even while one runs.
            request, self.pending = self.pending, None
            self.metrics[request["token"]]["cache_hit"] = True
            os.utime(destination, None)
            self._present(request, destination)
            if not self.job:
                self.busyChanged.emit(False)
                self._trim_cache(destination)
            return
        if self.job:
            return  # finished() starts the newest pending request.
        request, self.pending = self.pending, None
        self.active = request
        temporary = self.cache_dir / f".pending-frame-{uuid4().hex}.png"
        started = time.perf_counter()
        self._active_started = started
        self._active_from_cancel, self._next_from_cancel = self._next_from_cancel, False
        self.metrics[request["token"]]["queue_ms"] = (started - request["requested"]) * 1000
        self.metrics[request["token"]]["processes"] = 1

        def work(cancel, _progress):
            worker_started = time.perf_counter()
            path = render_frame(request["project"], request["position"], temporary,
                                height=request["height"], bypass_effects=request["bypass"], cancel_event=cancel)
            return path, worker_started, time.perf_counter()

        self.job = job = Job(work, self)

        def ready(result):
            nonlocal destination
            path, worker_started, rendered_at = result
            current = self.active
            if job.cancel_event.is_set():
                return  # Explicit cancel/clear/stop: never publish.
            # A superseded (older-token) result is still published and may
            # be offered as an intermediate frame; _present() orders tokens.
            try:
                # External replacement during decoding must not publish stale pixels.
                key, _ = visual_frame_identity(current["project"], current["position"],
                                                height=current["height"], bypass_effects=current["bypass"])
                if key != current["visual_key"]:
                    if current["token"] == self.generation:
                        self.failed.emit("Source or visual assets changed during preview. Seek again to retry.", current["token"])
                    return
                published = frame_destination(self.cache_dir, current["key"])
                while True:
                    try:
                        if os.name == "nt":
                            os.rename(path, published)
                        else:
                            os.link(path, published)
                            Path(path).unlink()
                        break
                    except FileExistsError:
                        if is_pinned(self.cache_dir, published.name):
                            published = frame_destination(self.cache_dir, current["key"])
                            continue
                        break  # Another worker published this same owned key.
                destination = published
                self._expected_ms = .7 * self._expected_ms + .3 * (rendered_at - worker_started) * 1000
                self.metrics[current["token"]]["worker_ms"] = (rendered_at - worker_started) * 1000
                self.metrics[current["token"]]["delivery_ms"] = (time.perf_counter() - rendered_at) * 1000
                self.metrics[current["token"]]["thread_start_ms"] = (worker_started - started) * 1000
                self._present(current, published)
            except (OSError, ValueError, RuntimeError) as error:
                self.failed.emit(str(error), current["token"])

        def failed(message):
            if self.active["token"] == self.generation:
                self.failed.emit(message, self.active["token"])

        def finished():
            temporary.unlink(missing_ok=True)
            self.job = None
            self.active = None
            job.deleteLater()
            if self._clear_requested:
                self._trim_cache(None, clear=True)
                self._clear_requested = False
            if self.pending is not None:
                if not self.timer.isActive():
                    self.timer.start(0)
            else:
                self.busyChanged.emit(False)
                self._trim_cache(destination)
        job.succeeded.connect(ready)
        job.failed.connect(failed)
        job.finished.connect(finished)
        job.start()

    def _trim_cache(self, keep, *, clear=False):
        if self._pin_error:
            return
        try:
            self._protected_cache_names.update(pinned_names(self.cache_dir))
            files = sorted(self.cache_dir.glob("frame_*.png"), key=lambda path: path.stat().st_mtime_ns, reverse=True)
            total, count = (keep.stat().st_size, 1) if keep and keep.is_file() else (0, 0)
            for path in files:
                if path == keep:
                    continue
                if (path.name in self._protected_cache_names
                        or not FRAME_NAME.fullmatch(path.name)
                        or path.is_symlink() or path.resolve().parent != self.cache_dir.resolve()):
                    continue
                size = path.stat().st_size
                if path != keep and (clear or count >= self.MAX_FILES or total + size > self.MAX_BYTES):
                    path.unlink(missing_ok=True)
                else:
                    total += size
                    count += 1
        except OSError:
            pass
