"""Live timeline playback: the shared graph streams pictures from the playhead.

Nothing is prepared or written to disk. One FFmpeg process renders the
sequence from the playhead on (video as raw RGB over a pipe) and a second one
the mixed sound (16-bit stereo over a pipe); both are read by threads into
small bounded buffers, so FFmpeg is throttled by what the monitor consumes.
The sound clock paces the pictures. When the graph cannot keep up with real
time the pictures are shown as they arrive and the sound is muted ("slow
mode") instead of drifting out of sync. Effects use the live stand-ins of
fast_effects.py; paused frames, prepared previews and exports stay exact.

The meters (docs/STEP16_BATCH2.md section 5): the sound written to the sound
card is measured as it is written (audio_meter.LevelAnalyzer, 50 ms blocks),
and each block's levels are sent when the sound card has played it, so the
meters show what is heard - mute, solo, the mix and the master included -
without decoding anything twice.

Starting mid-sequence: the snapshot is re-based so the playhead is t=0 (clips
before it are dropped, clips across it are cut: In advances, effect clocks keep
their offset), which makes FFmpeg's input seeking do the work. A clip whose
start is off the frame grid may show a neighbouring source frame compared with
the exact renderer; the paused frame and export keep the exact sampling.
"""

from collections import deque
import logging
import math
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices

from audio_meter import SILENT, LevelAnalyzer, LoudnessMeter
import media_engine as engine
import proc_guard
from project import clone_data

AUDIO_RATE = 48000
AUDIO_CHUNK = AUDIO_RATE * 4 // 40          # 25 ms of 16-bit stereo
VIDEO_QUEUE = 6                               # Frames FFmpeg may run ahead of the monitor.
AUDIO_QUEUE_MS = 2000
PREROLL_FRAMES = 2
PREROLL_AUDIO_MS = 160
SLOW_LAG_MS = 300                             # Video behind the sound clock this long...
SLOW_PATIENCE_MS = 900                        # ...for this long: slow mode.
TICK_MS = 4

log = logging.getLogger("cutroom")


LIVE_RASTER_FULL_PIXELS = 1_500_000  # Sequences up to ~1.5 MP raster graphics at full size for live playback.
LIVE_RASTER_WORKERS = 4              # Missing rasters are rendered this many at a time before Play starts.
# The raster cache (PNG files in the live folder) is sized by its bytes on disk, not by a count: 600 rasters
# held a talk of 1 600 captions only in part, so every Play rastered 1 000 of them again (4 s) and then threw
# away rasters that Play still needed. 256 MB holds about 8 000 captions of a 1080p sequence at 540p.
LIVE_RASTER_CACHE_BYTES = 256 * 1024 * 1024


from graphics_renderer import raster_digest  # noqa: E402  (the cache key is shared with export rasters)


def playback_snapshot(project, position_ms: int):
    """A copy of ``project`` whose time zero is ``position_ms`` (a sequence frame).

    Clips that end before it are dropped; clips across it are cut (In advances
    by the cut, scaled by speed; effect clocks keep running through
    ``effect_offset_ms``); later clips move earlier. Markers and the timeline
    range are irrelevant for playback and are cleared."""
    start = round(engine.sequence_frame_stamp(project, position_ms))
    snapshot = clone_data(project)
    snapshot.markers = []
    snapshot.auto_edit_plan = None
    snapshot.timeline_in_ms, snapshot.timeline_out_ms = 0, None
    kept = []
    for clip in snapshot.clips:
        if clip.end_ms <= start:
            continue
        if clip.start_ms >= start:
            clip.start_ms -= start
        else:
            cut = start - clip.start_ms
            clip.start_ms = 0
            clip.duration_ms -= cut
            clip.in_ms += round(cut * getattr(clip, "speed", 1.0))
            clip.effect_offset_ms += cut
            clip.audio_fade_in_ms = max(0, clip.audio_fade_in_ms - cut)
        kept.append(clip)
    snapshot.clips = kept
    return snapshot, start


class _Reader(threading.Thread):
    """Reads fixed-size units from FFmpeg pipes into a bounded deque.

    ``commands`` is one command or a list of commands run one after another
    (a long sequence plays in consecutive windows, see LivePlayback._build);
    the next one is started while the current one streams, so its start-up
    (opening inputs, running the clock up to its window) is already done when
    its first unit is needed and the boundary costs no visible pause.
    """

    def __init__(self, commands, unit, limit, error_path, name):
        super().__init__(name=name, daemon=True)
        if commands and isinstance(commands[0], str):
            commands = [commands]
        self.commands, self.unit, self.limit = list(commands), unit, limit
        self.error_path = Path(error_path)
        self.items = deque()
        self.condition = threading.Condition()
        self.finished = False
        self.failed = ""
        self.count = 0
        self.process = None
        self.processes = []
        self._cancel = threading.Event()

    def _spawn(self, command, errors):
        if callable(command):
            command = command()  # A later window: its graph is built only now.
        process = proc_guard.popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=errors, **engine._process_options())
        self.processes.append(process)
        return process

    def run(self):
        try:
            with self.error_path.open("wb") as errors:
                upcoming = list(self.commands)
                following = self._spawn(upcoming.pop(0), errors) if upcoming else None
                while following is not None and not self._cancel.is_set():
                    self.process = process = following
                    following = self._spawn(upcoming.pop(0), errors) if upcoming else None
                    stream = process.stdout
                    while not self._cancel.is_set():
                        data = stream.read(self.unit)
                        if len(data) < self.unit:
                            break
                        with self.condition:
                            while len(self.items) >= self.limit and not self._cancel.is_set():
                                self.condition.wait(0.05)
                            if self._cancel.is_set():
                                break
                            self.items.append(data)
                            self.count += 1
                    returncode = process.wait() if not self._cancel.is_set() else None
                    if returncode and not self.count:
                        tail = self.error_path.read_bytes()[-2000:].decode("utf-8", errors="replace").strip()
                        self.failed = tail or f"FFmpeg exited with code {returncode}"
                    if returncode or self._cancel.is_set():
                        break
        except (OSError, engine.MediaError, ValueError) as error:
            self.failed = f"Could not run FFmpeg for live playback: {error}"
        finally:
            self._stop_processes()
            with self.condition:
                self.finished = True
                self.condition.notify_all()

    def _stop_processes(self):
        for process in self.processes:
            if process.poll() is None:
                try:
                    process.kill()
                except OSError:
                    pass
            if process.stdout is not None:
                try:
                    process.stdout.close()
                except OSError:
                    pass

    def take(self):
        with self.condition:
            if not self.items:
                return None
            item = self.items.popleft()
            self.condition.notify_all()
            return item

    def pending(self) -> int:
        with self.condition:
            return len(self.items)

    def cancel(self):
        self._cancel.set()
        with self.condition:
            self.condition.notify_all()
        self._stop_processes()

    def wait(self, timeout=3.0) -> bool:
        self.join(timeout)
        for process in list(self.processes):
            try:
                process.wait(timeout)
            except subprocess.TimeoutExpired:
                return False
        return not self.is_alive()


class LivePlayback(QObject):
    """Streams the sequence from a position into the monitor; latest request wins."""

    frameReady = Signal(object, int)       # QImage, sequence position (ms)
    stateChanged = Signal(bool)            # playing
    ended = Signal(int)                    # position where playback ran out
    failed = Signal(str)
    status = Signal(str, str)              # badge text, tone ("ok" / "busy")
    slow = Signal(float)                   # achieved frames per second when sound was muted
    levels = Signal(float, float)          # left / right peak (dBFS) of the sound just heard, ~20 a second; -inf =
                                           # silence (also sent once when the sound stops: pause, slow mode)
    loudness = Signal(float)               # short-term loudness (LUFS, the last 3 s heard), with levels; -inf = none
    meters = Signal(object)                # audio_meter.LoudnessMeter's reading (M / S / I / LRA / true peak / floor)
    _built = Signal(int, object, object)   # worker -> interface thread (token, request, result)

    def __init__(self, directory, parent=None):
        super().__init__(parent)
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.generation = 0
        self.playing = False
        self.position_ms = 0
        self.volume = 0.8
        self._video = None
        self._audio = None
        self._sink = None
        self._sink_io = None
        self._fps = 30.0
        self._width = self._height = 0
        self._start_ms = 0
        self._clock_started = None
        self._clock_mode = "wall"
        self._presented = -1
        self._slow_since = None
        self._slow = False
        self._dropped = 0
        self._shown = 0
        self._shown_since = 0.0
        self._audio_started_at = None
        self._pending = None
        self._prepare_thread = None
        self._temporary = []
        # Graphic rasters reused across starts / edits while playing: content digest -> PNG (or an image-sequence
        # folder), least recently used first, with each one's bytes on disk. A 1080x1920 caption takes ~120 ms to
        # raster; a long talk has hundreds. Pruned to raster_cache_bytes, never below what the sequence being
        # prepared needs (_prune_rasters).
        self._raster_cache: dict[str, Path] = {}
        self._raster_bytes: dict[str, int] = {}
        self.raster_cache_bytes = LIVE_RASTER_CACHE_BYTES
        # The meters: blocks written to the sink wait in _meter_blocks (with the moment, in microseconds of sound
        # played, at which they are heard) until the sink has played them.
        self._meter = None                 # audio_meter.LevelAnalyzer, made when sound is first written
        self._meter_blocks = deque()
        self._meter_frames = 0             # sound frames measured since the sink started
        self._loudness = LoudnessMeter()   # momentary, short-term, integrated, range, true peak, floor
        self._meter_live = False           # levels were sent since the meters last rested
        self.timer = QTimer(self)
        self.timer.setInterval(TICK_MS)
        self.timer.timeout.connect(self._tick)
        self.restart_timer = QTimer(self)
        self.restart_timer.setSingleShot(True)
        self.restart_timer.timeout.connect(self._start_pending)
        self._built.connect(self._prepared)

    # ----- control -----
    def start(self, project, position_ms: int, *, height=None, bypass_effects=False, with_audio=True,
              delay_ms=0) -> int:
        """Begin (or re-begin) streaming at ``position_ms``. Returns the request token."""
        self.generation += 1
        token = self.generation
        self._pending = {"token": token, "project": clone_data(project), "position": int(position_ms),
                         "height": height, "bypass": bypass_effects, "audio": with_audio}
        self._stop_streams()
        if not self.playing:
            self.playing = True
            self.stateChanged.emit(True)
        self.position_ms = int(position_ms)
        self.status.emit("Starting live playback…", "busy")
        self.restart_timer.start(max(0, delay_ms))
        return token

    def restart(self, project, *, height=None, bypass_effects=False, with_audio=True, delay_ms=120) -> int:
        """Continue from the current position with a changed project (edits while playing)."""
        return self.start(project, self.position_ms, height=height, bypass_effects=bypass_effects,
                          with_audio=with_audio, delay_ms=delay_ms)

    def pause(self) -> int:
        """Stop streaming; returns the sequence position of the last shown picture."""
        self.generation += 1
        self._pending = None
        self.restart_timer.stop()
        self._stop_streams()
        self._rest_meters()
        if self.playing:
            self.playing = False
            self.stateChanged.emit(False)
        return self.position_ms

    def stop(self, timeout=3.0) -> bool:
        self.pause()
        thread = self._prepare_thread
        if thread is not None:
            thread.join(timeout)
        self.clear_raster_cache()
        return thread is None or not thread.is_alive()

    def clear_raster_cache(self) -> None:
        cached, self._raster_cache, self._raster_bytes = list(self._raster_cache.values()), {}, {}
        if cached:
            self._discard(cached)

    @staticmethod
    def _bytes_on_disk(path) -> int:
        path = Path(path)
        try:
            if path.is_dir():
                return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())
            return path.stat().st_size
        except OSError:
            return 0

    def _remember_raster(self, digest: str, path) -> None:
        self._raster_cache[digest] = Path(path)
        self._raster_bytes[digest] = self._bytes_on_disk(path)

    def _prune_rasters(self, needed=()) -> None:
        """Drop the least recently used rasters until the cache fits raster_cache_bytes. The rasters of the
        sequence being prepared (``needed`` digests) stay whatever their size: a Play must never lose one of
        its captions (before, a count limit threw away rasters the first window was about to read)."""
        total = sum(self._raster_bytes.values())
        for digest in list(self._raster_cache):
            if total <= self.raster_cache_bytes:
                break
            if digest in needed:
                continue
            total -= self._raster_bytes.pop(digest, 0)
            self._discard([self._raster_cache.pop(digest)])

    def cached_raster_bytes(self) -> int:
        return sum(self._raster_bytes.values())

    def _cached_raster(self, graphic, width: int, height: int, render) -> Path:
        """The PNG for this graphic at this size, rendered once per content; LRU-pruned."""
        digest = raster_digest(graphic, width, height)
        path = self._raster_cache.get(digest)
        if path is not None and path.is_file():
            self._raster_cache[digest] = self._raster_cache.pop(digest)  # Most recently used last.
            return path
        path = self.directory / f".live-raster-{digest}.png"
        render(graphic, width, height, path)
        self._remember_raster(digest, path)
        self._prune_rasters({digest})
        return path

    def _cached_rasters(self, items, width: int, height: int, render, fps=None) -> dict:
        """{key: PNG path or f%06d pattern} for ``[(key, graphic[, frames])]``: cached ones
        reused, the missing ones rendered LIVE_RASTER_WORKERS at a time (QPainter on QImage
        is thread-safe); then the same LRU bookkeeping as _cached_raster. A long talk's 300
        captions rastered one after another took ~4 s before Play started. An animated
        graphic (``frames`` given) is an image-sequence folder, one cache entry."""
        from concurrent.futures import ThreadPoolExecutor
        from graphics_renderer import render_sequence
        results, pending, sequences, needed = {}, {}, [], set()
        for item in items:
            key, graphic = item[0], item[1]
            frames = item[2] if len(item) > 2 else None
            if frames:
                digest = raster_digest(graphic, width, height, fps=fps, frames=frames)
                needed.add(digest)
                folder = self._raster_cache.get(digest)
                if folder is not None and (Path(folder) / ".complete").is_file():
                    self._raster_cache[digest] = self._raster_cache.pop(digest)
                    results[key] = Path(folder) / "f%06d.png"
                else:
                    folder = self.directory / f".live-seq-{digest}"
                    sequences.append((digest, graphic, frames, folder))
                    results[key] = folder / "f%06d.png"
                continue
            digest = raster_digest(graphic, width, height)
            needed.add(digest)
            path = self._raster_cache.get(digest)
            if path is not None and path.is_file():
                self._raster_cache[digest] = self._raster_cache.pop(digest)  # Most recently used last.
                results[key] = path
            elif digest in pending:
                results[key] = pending[digest][1]
            else:
                pending[digest] = (graphic, self.directory / f".live-raster-{digest}.png")
                results[key] = pending[digest][1]
        for digest, graphic, frames, folder in sequences:
            if folder.is_dir():
                self._discard([folder])
            render_sequence(graphic, width, height, folder, fps, frames, LIVE_RASTER_WORKERS)
            (folder / ".complete").write_text("ok", encoding="ascii")
            self._remember_raster(digest, folder)
        if pending:
            workers = max(1, min(LIVE_RASTER_WORKERS, os.cpu_count() or 1, len(pending)))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {digest: pool.submit(render, graphic, width, height, path)
                           for digest, (graphic, path) in pending.items()}
                for digest, future in futures.items():
                    future.result()  # Raises the renderer's ValueError / KeyError here.
                    self._remember_raster(digest, pending[digest][1])
        if pending or sequences:
            self._prune_rasters(needed)
        return results

    def set_volume(self, volume: float):
        self.volume = max(0.0, min(1.0, float(volume)))
        if self._sink is not None:
            self._sink.setVolume(self.volume)

    # ----- preparation (worker thread) -----
    def _start_pending(self):
        request, self._pending = self._pending, None
        if request is None or request["token"] != self.generation:
            return
        thread = threading.Thread(target=self._prepare, args=(request,), name="cutroom-live-prepare", daemon=True)
        self._prepare_thread = thread
        thread.start()

    def _prepare(self, request):
        token = request["token"]
        try:
            result = self._build(request)
        except (engine.MediaError, OSError, ValueError) as error:
            result = error
        self._built.emit(token, request, result)  # Queued onto the interface thread.

    def _build(self, request):
        project = request["project"]
        project.validate()
        snapshot, start = playback_snapshot(project, request["position"])
        remaining = snapshot.duration_ms
        if not snapshot.clips or remaining <= 0:
            return {"empty": True, "start": start}
        from composition_data import iter_sources
        for source in iter_sources(snapshot):
            if source.media_type != "Graphic" and not Path(source.path).is_file():
                raise engine.MediaError(f"Media is missing or unavailable: {source.path}. Relink it, then retry.")
        width, height = engine._dimensions(snapshot, request["height"])
        ffmpeg, _ffprobe = engine.discover_tools()
        temporary = []
        stamp = f"{request['token']}-{os.getpid()}"
        generated = {}
        self._raster_size = (snapshot.width, snapshot.height)
        if any(s.is_composition for s in snapshot.sources):
            from composition_rendering import rasterize
            generated = rasterize(snapshot, self.directory, temporary, None)
        else:
            from composition_rendering import highlighted
            from graphics_renderer import highlight_graphic, is_animated, render_graphic, scaled_graphic, sequence_frames
            used = {clip.source_id for clip in snapshot.clips}
            # Large sequences: rasters at the playback size, not the sequence size (a 1080x1920
            # caption costs ~120 ms to raster, a 304x540 one ~10 ms; the graph fits either to
            # the frame). Small sequences keep full-size rasters, which match paused frames exactly.
            factor = min(1.0, height / snapshot.height) if snapshot.width * snapshot.height > LIVE_RASTER_FULL_PIXELS else 1.0
            raster_w, raster_h = max(2, round(snapshot.width * factor)), max(2, round(snapshot.height * factor))
            self._raster_size = (raster_w, raster_h)
            items = []
            for source in snapshot.sources:
                if source.id not in used or source.media_type != "Graphic" or source.graphic.kind in ("null", "adjustment"):
                    continue
                scaled = scaled_graphic(source.graphic, factor) if factor < 1.0 else source.graphic
                frames = sequence_frames(source.duration_ms, snapshot.fps) if is_animated(source.graphic) else None
                items.append((source.id, scaled, frames))
                if highlighted(source.graphic):
                    items.append((f"{source.id}:highlight", highlight_graphic(scaled), frames))
            try:
                rasters = self._cached_rasters(items, raster_w, raster_h, render_graphic, fps=snapshot.fps)
            except (ValueError, KeyError) as error:
                raise engine.MediaError(f"The editable graphic could not be rendered: {error}") from error
            # Cached: not in ``temporary``, so they outlive this request.
            generated.update({key: str(path) for key, path in rasters.items()})
        video_commands = self._video_commands(snapshot, width, height, generated, request["bypass"], remaining,
                                              ffmpeg, stamp, temporary)
        audible = request["audio"] and any(
            snapshot.source(c.source_id).has_audio and c.sound and engine._audible(snapshot, snapshot.track(c.track_id))
            for c in snapshot.clips if not c.is_group)
        audio_command = None
        if audible:
            audio_command = self._audio_command(snapshot, width, height, generated, request["bypass"], remaining,
                                                ffmpeg, stamp, temporary)
        return {"empty": False, "start": start, "width": width, "height": height, "fps": float(snapshot.frame_rate),
                "video": video_commands, "audio": audio_command, "temporary": temporary, "stamp": stamp,
                "duration": remaining}

    def _video_commands(self, snapshot, width, height, generated, bypass, remaining, ffmpeg, stamp, temporary):
        """One command streaming the whole remaining sequence or, when that command would
        exceed the command-line budget (hundreds of clips or captions), one per consecutive
        frame window; the reader plays them back to back.

        Each later window streams its own re-based snapshot (playback_snapshot at the
        window start, which is a whole millisecond because window lengths are multiples
        of the grain), so its inputs seek straight to the window instead of decoding
        everything from their In points first. Only the first window's graph is built
        now (a graph of hundreds of clips costs 100-300 ms); the others are built by the
        reader just before they are needed."""
        def build(piece, window, spans=None):
            with engine.fast_effects():
                return engine._build_graph(piece, width, height, source_paths=generated, bypass_effects=bypass,
                                           include_audio=False, duration_ms=piece.duration_ms, render_window=window,
                                           input_spans=spans)

        def command(inputs, path):
            return [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
                    "-filter_complex_threads", str(engine.RENDER_FILTER_THREADS), *inputs,
                    "-/filter_complex", str(path), "-map", "[video]", "-an",
                    "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]

        spans = {}
        inputs, graph = build(snapshot, None, spans)
        path = self.directory / f".live-{stamp}-video.filters"
        raster_size = getattr(self, "_raster_size", (snapshot.width, snapshot.height))
        memory = sum(engine._input_memory(snapshot, clip, snapshot.source(clip.source_id), width, height, raster_size=raster_size)
                     for clip in snapshot.clips if not clip.is_group and engine._visible_picture(snapshot, clip))
        if engine.command_length(command(inputs, path)) <= engine.MAX_COMMAND_CHARS and memory <= engine.PART_MEMORY_BYTES:
            path.write_text(graph, encoding="utf-8")
            temporary.append(path)
            return [command(inputs, path)]
        frames = math.ceil(remaining * snapshot.frame_rate / 1000)
        probe = self.directory / f".live-{stamp}-video-0000.filters"
        if spans:
            fits = engine._window_fit(snapshot, spans, engine.command_length(command([], probe)), engine.MAX_COMMAND_CHARS,
                                      render_size=(width, height), raster_size=raster_size)
        else:
            fits = lambda a, b: engine.command_length(command(build(snapshot, (a, b))[0], probe)) <= engine.MAX_COMMAND_CHARS
        windows = engine._fitted_windows(0, frames, engine._window_grain(snapshot), fits, rate=snapshot.frame_rate)
        commands = []
        for number, (first, stop) in enumerate(windows):
            path = self.directory / f".live-{stamp}-video-{number:04d}.filters"
            temporary.append(path)

            def prepare(first=first, stop=stop, path=path):
                piece = snapshot if first == 0 else playback_snapshot(snapshot, round(first * 1000 / snapshot.frame_rate))[0]
                inputs, graph = build(piece, (0, stop - first))
                prepared = command(inputs, path)
                # Priced from the un-rebased snapshot (a few characters may differ); the budget
                # keeps 2 767 characters below Windows' limit for exactly that.
                if engine.command_length(prepared) > 32_000:
                    raise engine.MediaError("The playback window command is longer than planned. Report this sequence.")
                path.write_text(graph, encoding="utf-8")
                return prepared

            commands.append(prepare() if number == 0 else prepare)
        return commands

    def _audio_command(self, snapshot, width, height, generated, bypass, remaining, ffmpeg, stamp, temporary):
        """The sound command; a sequence cut into hundreds of pieces opens each file once."""
        path = self.directory / f".live-{stamp}-audio.filters"

        def command(inputs):
            return [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-filter_complex_threads", "2",
                    *inputs, "-/filter_complex", str(path), "-map", "[audio]", "-vn",
                    "-f", "s16le", "-ar", str(AUDIO_RATE), "-ac", "2", "pipe:1"]

        for merged in (False, True):
            inputs, graph = engine._build_graph(snapshot, width, height, source_paths=generated, bypass_effects=bypass,
                                                include_video=False, duration_ms=remaining, merged_audio=merged)
            if engine.command_length(command(inputs)) <= engine.MAX_COMMAND_CHARS:
                path.write_text(graph, encoding="utf-8")
                temporary.append(path)
                return command(inputs)
        raise engine.MediaError("This sequence plays sound from more different files than one playback can open. "
                                "Mute tracks that are not needed or nest some of them in a composition.")

    # ----- streaming (interface thread) -----
    def _prepared(self, token, request, result):
        if token != self.generation:
            if isinstance(result, dict):
                self._discard(result.get("temporary", ()))
            return
        if isinstance(result, Exception):
            self.pause()
            self.failed.emit(str(result))
            return
        if result["empty"]:
            self.position_ms = result["start"]
            self.pause()
            self.ended.emit(result["start"])
            return
        self._temporary = list(result["temporary"])
        self._width, self._height, self._fps = result["width"], result["height"], result["fps"]
        self._start_ms = result["start"]
        self.position_ms = self._start_ms
        self._presented = -1
        self._clock_started = None
        self._slow_since, self._slow, self._dropped, self._shown = None, False, 0, 0
        frame_bytes = self._width * self._height * 3
        self._video = _Reader(result["video"], frame_bytes, VIDEO_QUEUE,
                              self.directory / f".live-{result['stamp']}-video.log", "cutroom-live-video")
        self._video.start()
        self._audio = None
        self._clock_mode = "wall"
        if result["audio"] is not None:
            self._audio = _Reader(result["audio"], AUDIO_CHUNK, AUDIO_QUEUE_MS // 25,
                                  self.directory / f".live-{result['stamp']}-audio.log", "cutroom-live-audio")
            self._audio.start()
            if self._open_sink():
                self._clock_mode = "audio"
        self.timer.start()

    def _open_sink(self) -> bool:
        device = QMediaDevices.defaultAudioOutput()
        if device.isNull():
            return False
        audio_format = QAudioFormat()
        audio_format.setSampleRate(AUDIO_RATE)
        audio_format.setChannelCount(2)
        audio_format.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not device.isFormatSupported(audio_format):
            return False
        self._sink = QAudioSink(device, audio_format, self)
        self._sink.setBufferSize(AUDIO_RATE * 4 // 4)  # 250 ms
        self._sink.setVolume(self.volume)
        self._sink_io = None
        return True

    def _clock_ms(self) -> float:
        if self._clock_started is None:
            return 0.0
        if self._clock_mode == "audio" and self._sink is not None and self._sink_io is not None:
            return self._sink.processedUSecs() / 1000.0
        return (time.perf_counter() - self._clock_started) * 1000.0

    def _feed_audio(self):
        if self._audio is None or self._sink is None or self._sink_io is None or self._slow:
            return
        free = self._sink.bytesFree()
        while free >= AUDIO_CHUNK:
            chunk = self._audio.take()
            if chunk is None:
                break
            self._sink_io.write(chunk)
            free -= AUDIO_CHUNK
            self._measure(chunk)
        self._send_levels()

    def _measure(self, chunk: bytes) -> None:
        """Measure the sound just written; its levels wait until the sink has played it (~0.4 ms per 50 ms,
        about 0.25 ms more for the true peak, B3c)."""
        if self._meter is None:
            self._meter = LevelAnalyzer(AUDIO_RATE, 2)
        for block in self._meter.feed(chunk):
            self._meter_frames += self._meter.block_frames
            self._meter_blocks.append((self._meter_frames * 1_000_000 // AUDIO_RATE, block))

    def _send_levels(self) -> None:
        """Send the levels of the blocks the sink has played since the last call (the loudest of them)."""
        if not self._meter_blocks:
            return
        heard = self._sink.processedUSecs()
        due = []
        while self._meter_blocks and self._meter_blocks[0][0] <= heard:
            due.append(self._meter_blocks.popleft()[1])
        if not due:
            return
        for block in due:
            reading = self._loudness.add(block)
        self._meter_live = True
        self.levels.emit(max(block.peak_db[0] for block in due), max(block.peak_db[1] for block in due))
        self.loudness.emit(reading["short_term"])
        self.meters.emit(reading)

    def _rest_meters(self) -> None:
        """Nothing is heard any more (paused, stopped, sound off): the meters fall to silence once."""
        self._loudness.reset()  # The next play measures afresh; the panel keeps showing what was played.
        if self._meter_live:
            self._meter_live = False
            self.levels.emit(SILENT, SILENT)
            self.loudness.emit(SILENT)

    def _tick(self):
        video = self._video
        if video is None:
            return
        if video.failed:
            self.pause()
            self.failed.emit(video.failed)
            return
        if self._clock_started is None:
            audio_ready = (self._audio is None or self._clock_mode != "audio"
                           or self._audio.pending() * 25 >= PREROLL_AUDIO_MS or self._audio.finished)
            if not ((video.pending() >= PREROLL_FRAMES or video.finished) and audio_ready):
                return
            self._clock_started = time.perf_counter()
            self._shown_since = self._clock_started
            if self._clock_mode == "audio":
                self._sink_io = self._sink.start()
                if self._sink_io is None:
                    self._clock_mode = "wall"
        self._feed_audio()
        now = self._clock_ms()
        frame_ms = 1000.0 / self._fps
        shown = None
        if self._slow:
            data = video.take()
            if data is not None:
                self._presented += 1
                shown = data
        else:
            while True:
                index = self._presented + 1
                if index * frame_ms > now + 0.5 or not video.pending():
                    break
                data = video.take()
                if shown is not None:
                    self._dropped += 1
                shown, self._presented = data, index
            # Slow-mode detection: nothing to show while the clock runs ahead.
            lag = now - (self._presented + 1) * frame_ms
            if shown is None and not video.finished and lag > SLOW_LAG_MS:
                if self._slow_since is None:
                    self._slow_since = time.perf_counter()
                elif (time.perf_counter() - self._slow_since) * 1000 > SLOW_PATIENCE_MS:
                    self._enter_slow_mode()
            else:
                self._slow_since = None
        if shown is not None:
            self._shown += 1
            image = QImage(shown, self._width, self._height, self._width * 3, QImage.Format.Format_RGB888).copy()
            self.position_ms = self._start_ms + round(self._presented * frame_ms)
            self.frameReady.emit(image, self.position_ms)
            if self._shown == 1:
                self.status.emit("Live playback" + (" · sound off (slow)" if self._slow else ""), "ok")
        if video.finished and not video.pending():
            position = self._start_ms + round((self._presented + 1) * frame_ms)
            self.position_ms = min(position, self._start_ms + 10**9)
            self.pause()
            self.ended.emit(self.position_ms)

    def _enter_slow_mode(self):
        self._slow = True
        achieved = self._shown / max(1e-6, time.perf_counter() - self._shown_since)
        if self._sink is not None:
            self._sink.suspend()
        self._rest_meters()
        self._clock_mode = "wall"
        self.status.emit(f"Live playback · slower than real time ({achieved:.0f} fps) · sound off", "busy")
        self.slow.emit(achieved)

    def achieved_fps(self) -> float:
        if not self._shown_since or not self._shown:
            return 0.0
        return self._shown / max(1e-6, time.perf_counter() - self._shown_since)

    def _stop_streams(self):
        self.timer.stop()
        for reader in (self._video, self._audio):
            if reader is not None:
                reader.cancel()
        if self._sink is not None:
            self._sink.stop()
            self._sink.deleteLater()
        self._sink, self._sink_io = None, None
        self._meter_blocks.clear()  # A new sink counts its played sound from zero.
        self._meter_frames = 0
        if self._meter is not None:
            self._meter.reset()
        readers = [reader for reader in (self._video, self._audio) if reader is not None]
        self._video = self._audio = None
        temporary, self._temporary = self._temporary, []
        if readers or temporary:
            # Files are released once the processes have really gone; never block the interface.
            threading.Thread(target=self._finish, args=(readers, temporary), name="cutroom-live-cleanup",
                             daemon=True).start()
        self._clock_started = None

    def _finish(self, readers, temporary):
        for reader in readers:
            reader.wait(5.0)
        self._discard(temporary)

    @staticmethod
    def _discard(paths):
        import shutil
        for path in paths:
            for _attempt in range(20):
                try:
                    if Path(path).is_dir():
                        shutil.rmtree(path)  # An image-sequence folder.
                    else:
                        Path(path).unlink(missing_ok=True)
                    break
                except OSError:
                    time.sleep(0.05)
