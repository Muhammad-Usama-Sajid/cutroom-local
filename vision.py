"""Phase B vision, the core part (docs/PHASE_B_VISION.md section 1): the frame sampler, the caches, the face map.

What the critic sees comes from here, and all of it works on a PC without any vision model:

    content_key(path)          a media file's cache key: sha256 of its size and its first and last MiB
    VisionStore(data_dir)      the caches in <data>/vision/: frames/<key>/<ms>.jpg, faces/<key>.json, shots/<key>.json,
                               scenes/<key>.json (a vision model's descriptions), thumbs/<key>.json (thumbnail
                               measures), info/<key>.json (the file's size and length), luma/<xx>.json (how bright
                               the picture under the graphics is, by rendered-frame identity)
    sample_points(project)     the times worth looking at: shot boundaries, cuts, the middle of every graphic, every
                               4 s of a long shot; at most MAX_POINTS, the ones nearest graphics first
    face_boxes, graphic_boxes  faces and text / graphic boxes in canvas pixels at a timeline time
    frame_luma                 the mean luma of the picture under the graphics (the timeline rendered without them)
    thumbnail_scores           the frames that make the best thumbnails
    contact_sheet, clip_sheets a grid of small frames with their times (one JPEG), one per clip, so a vision check
                               sees 16 moments within a request's 8-picture limit (plan v2 B5, row 11)
    observe                    all of it for the critic (agent_runtime's ctx["vision"]), as one Observations
    fill_caches                the window's background analysis after an import

A second look at the same file runs no FFmpeg: every result is cached by the file's content key (or the rendered
frame's identity). ``store.paused`` (an Event the window sets while anything plays) holds every loop between two
steps, and a cancel event stops every loop with RenderCancelled. Faces need OpenCV and the YuNet model the Reframe
dialog downloads (<data>/models/opencv/face_detection_yunet_2023mar.onnx); without them faces are {} and
``store.available()`` is False - a missing model never raises.
"""

from __future__ import annotations

import logging
import bisect
from dataclasses import dataclass, field, replace
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import uuid

import media_engine as engine
import planner
import proc_guard
import tracking

MAX_POINTS = 400           # Sample points per project.
FRAME_HEIGHT = 360         # Sampled frames are JPEGs this high (never more than the file's own height).
FACE_SIZE = 320            # YuNet sees a frame with its longer side at most this (about 300 px, section 6).
CUT_OFFSET_MS = 100        # A cut's points are this far inside the clip; a shot's this far into the new shot.
STEADY_MS = 4000           # A long shot gets a point every 4 s.
BATCH = 16                 # Frames per FFmpeg call (one fast-seeked input each).
SHOT_CHUNK_MS = 60_000     # Shot detection runs a minute of the file at a time (2.9 s per minute of 1080p here).
SHOT_OVERLAP_MS = 1000     # Each chunk starts a second early, so a cut on a chunk's edge is still seen.
DECODER_THREADS = 2        # Per seeked input: 16 frames of 1080p took 1.05 s, 3.4 s with FFmpeg's automatic count.
BLACK_LUMA = 16.0          # A mean luma (0..255) under this is black.
LUMA_HEIGHT = 72           # The picture under the graphics is rendered this high.
NEAR_MS = 250              # Faces found this near in source time stand for a time between samples.
LUMA_SAMPLES = 5           # observe(): luma samples spread over each title / graphic.
BRIGHT_SEARCH_MS = 10_000  # observe(): how far after a black title's start the first bright frame is looked for.
BRIGHT_STEP_MS = 500
# Contact sheets (plan v2 B5, section 6.4 row 11): a grid of small frames with their times, one picture per clip,
# so a vision check sees 16 moments within the 8-picture limit of a request. 4 x 256 px = 1024 px wide, the most a
# request carries at full size (ai_providers.IMAGE_SIDE).
SHEET_COLUMNS = 4
SHEET_TILE_WIDTH = 256
SHEET_FRAMES = 16
SHEET_LABEL = 16           # px under each tile for its number and time.
CACHE_VERSION = 1
REASONS = ("graphic", "shot", "cut", "steady")   # The first wins when two reasons give the same time.
GRAPHIC_KINDS = ("text", "rectangle", "ellipse", "path", "image")  # And compositions made only of graphics.
COMPOSITION_LAYERS = 200   # A composition with more layers (or nested deeper than 3) counts as its whole canvas.
# Effects after which a picture no longer hides the layers under it everywhere.
SEE_THROUGH = frozenset({"chroma_key", "corner_pin", "crop", "lens", "luma_key", "mask", "shake", "subject",
                         "transform_3d"})
_KEY_BLOCK = 1 << 20
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_BELOW_NORMAL = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)


def _check(cancel) -> None:
    if cancel is not None and cancel.is_set():
        raise engine.RenderCancelled("Operation cancelled.")


# ----------------------------------------------------------------------------- the content key
_KEYS: dict = {}
_KEYS_LOCK = threading.Lock()


def content_key(path) -> str:
    """A media file's cache key: sha256 of its size and its first and last MiB (ContentPolicy.key's idea, by
    content: a renamed or copied file keeps its caches, a changed one gets new ones). Read once per path, size and
    modification time in this process. A missing file is a MediaError naming it."""
    path = Path(path)
    try:
        stat = path.stat()
    except OSError as error:
        raise engine.MediaError(f"{path.name} is missing or cannot be read; relink it, then look again.") from error
    memo = (os.path.normcase(os.path.abspath(path)), stat.st_size, stat.st_mtime_ns)
    with _KEYS_LOCK:
        known = _KEYS.get(memo)
    if known is not None:
        return known
    digest = hashlib.sha256(f"{stat.st_size}|".encode("ascii"))
    try:
        with path.open("rb") as handle:
            digest.update(handle.read(_KEY_BLOCK))
            if stat.st_size > _KEY_BLOCK:
                handle.seek(max(_KEY_BLOCK, stat.st_size - _KEY_BLOCK))
                digest.update(handle.read(_KEY_BLOCK))
    except OSError as error:
        raise engine.MediaError(f"{path.name} cannot be read ({error.strerror or error}); close the program "
                                "using it, then look again.") from error
    key = digest.hexdigest()
    with _KEYS_LOCK:
        if len(_KEYS) > 4096:
            _KEYS.clear()
        _KEYS[memo] = key
    return key


# ----------------------------------------------------------------------------- FFmpeg
class Interrupted(Exception):
    """Playback started while FFmpeg ran: the run was stopped, to run again once playback stops."""


def _run(arguments, cancel=None, *, low_priority=False, timeout=300.0, paused=None) -> tuple[int, str, str]:
    """One FFmpeg run: (return code, its output text, its error text). Output goes to temporary files (no pipe can
    fill up); a cancel stops it at once (RenderCancelled), and so does ``paused`` being set (Interrupted); below-normal
    priority on Windows when ``low_priority`` (the window's background analysis)."""
    _check(cancel)
    options = {}
    if os.name == "nt":
        options["creationflags"] = _NO_WINDOW | (_BELOW_NORMAL if low_priority else 0)
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        process = proc_guard.popen(arguments, stdin=subprocess.DEVNULL, stdout=output, stderr=errors, **options)
        deadline = time.monotonic() + timeout
        try:
            while process.poll() is None:
                _check(cancel)
                if paused is not None and paused.is_set():
                    raise Interrupted()
                if time.monotonic() > deadline:
                    raise engine.MediaError("Reading frames took over five minutes; check the file plays in the "
                                            "monitor, then look again.")
                if cancel is not None:
                    cancel.wait(0.02)
                else:
                    time.sleep(0.02)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
        output.seek(0)
        errors.seek(0)
        return (process.returncode, output.read().decode("utf-8", errors="replace"),
                errors.read().decode("utf-8", errors="replace"))


# ----------------------------------------------------------------------------- the store
_ROOT_LOCKS: dict = {}
_ROOT_LOCKS_LOCK = threading.Lock()


def _lock_for(root: Path):
    """One lock per cache folder in this process, shared by every VisionStore on it (the window's, a critic's)."""
    with _ROOT_LOCKS_LOCK:
        return _ROOT_LOCKS.setdefault(os.path.normcase(os.path.abspath(root)), threading.RLock())


def _picture(path):
    """A picture file as a BGR array (OpenCV), read through numpy so any Windows path works; None if unreadable."""
    import cv2
    import numpy as np
    try:
        data = np.fromfile(str(path), dtype=np.uint8)
    except OSError:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None


MOTION_WIDTH = 160  # Two neighbouring frames are compared this wide for "motion".


def _measure(path, neighbour=None) -> dict:
    """A frame's thumbnail measures: "sharpness" (the variance of its Laplacian), "luma" (the mean, 0..255),
    "clipped" (the share of pixels near black or white) and "motion" (the mean difference, 0..255, from the next
    frame ``neighbour``, both MOTION_WIDTH wide: a picture that moves between two frames is one that motion blur
    smears; one frame alone cannot tell motion blur from a picture's own soft or one-way detail, measured
    2026-11-07 on test patterns)."""
    import cv2
    import numpy as np
    picture = _picture(path)
    if picture is None:
        return {"sharpness": 0.0, "luma": 0.0, "clipped": 1.0, "motion": 0.0}
    gray = cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY)
    blue, green, red = (channel.astype(np.float32) for channel in cv2.split(picture))
    luma = 0.0722 * blue + 0.7152 * green + 0.2126 * red
    motion = 0.0
    following = _picture(neighbour) if neighbour is not None else None
    if following is not None:
        size = (MOTION_WIDTH, max(2, round(MOTION_WIDTH * gray.shape[0] / gray.shape[1])))
        first = cv2.resize(gray, size, interpolation=cv2.INTER_AREA).astype(np.float32)
        second = cv2.resize(cv2.cvtColor(following, cv2.COLOR_BGR2GRAY), size,
                            interpolation=cv2.INTER_AREA).astype(np.float32)
        motion = float(np.abs(first - second).mean())
    return {"sharpness": round(float(cv2.Laplacian(gray, cv2.CV_64F).var()), 2), "luma": round(float(luma.mean()), 2),
            "clipped": round(float(((luma < 8) | (luma > 247)).mean()), 4), "motion": round(motion, 3)}


class VisionStore:
    """The vision caches of a data folder (<data>/vision/), each keyed by the media file's content key.

    ``paused`` is set by the window while anything plays: every loop here holds between two steps until it clears.
    ``detector_factory`` (tests) makes the face detector instead of YuNet: ``factory(model_path, (width, height))``
    returning an object with ``detect(frame) -> (count, rows)``, a row being x, y, w, h, ten landmark values and
    the score (YuNet's), or x, y, w, h, score. ``face_model`` overrides the model file (else CUTROOM_FACE_MODEL or
    <data>/models/opencv/face_detection_yunet_2023mar.onnx). ``low_priority`` (default: media_engine's
    BACKGROUND_LOW_PRIORITY preference) runs the frame reads below normal priority."""

    def __init__(self, data_dir, *, detector_factory=None, face_model=None, low_priority=None):
        self.data_dir = Path(data_dir)
        self.root = self.data_dir / "vision"
        self.paused = threading.Event()
        self.detector_factory = detector_factory
        self.face_model = Path(face_model) if face_model else None
        self.low_priority = low_priority
        self._lock = _lock_for(self.root)
        self._memory: dict = {}      # (kind, key) -> (file modification time, data)
        self._detectors: dict = {}   # frame size -> detector
        self._detect_lock = threading.Lock()

    # -- state ---------------------------------------------------------------------------------------------------
    def model_path(self):
        """The face model file in use, or None."""
        if self.face_model is not None:
            return self.face_model if self.face_model.is_file() else None
        return tracking.face_model_available(self.data_dir)

    def available(self) -> bool:
        """Whether faces can be looked for: OpenCV is installed and the face model (or a test's detector) is there."""
        return tracking.available() and (self.detector_factory is not None or self.model_path() is not None)

    def wait_if_paused(self, cancel=None) -> None:
        """Hold while ``paused`` is set; a cancel raises RenderCancelled. The interface thread is never held: only it
        can end the pause."""
        _check(cancel)
        if threading.current_thread() is threading.main_thread():
            return
        while self.paused.is_set():
            _check(cancel)
            if cancel is not None:
                cancel.wait(0.05)
            else:
                time.sleep(0.05)
        _check(cancel)

    def _low(self) -> bool:
        return bool(engine.BACKGROUND_LOW_PRIORITY if self.low_priority is None else self.low_priority)

    def _ffmpeg(self, arguments, cancel=None) -> tuple[int, str, str]:
        """An FFmpeg run that playback stops at once: when ``paused`` is set while it runs, it is ended, and run again
        from the start once the pause clears (on the interface thread, which is never held, it simply runs)."""
        holding = threading.current_thread() is not threading.main_thread()
        while True:
            self.wait_if_paused(cancel)
            try:
                return _run(arguments, cancel, low_priority=self._low(), paused=self.paused if holding else None)
            except Interrupted:
                continue

    # -- the JSON caches -----------------------------------------------------------------------------------------
    def _file(self, kind: str, key: str) -> Path:
        return self.root / kind / f"{key}.json"

    def _read(self, kind: str, key: str) -> dict:
        path = self._file(kind, key)
        with self._lock:
            try:
                stamp = path.stat().st_mtime_ns
            except OSError:
                stamp = None
            cached = self._memory.get((kind, key))
            if cached is not None and cached[0] == stamp:
                return cached[1]
            data = {}
            if stamp is not None:
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    data = {}
                if not isinstance(data, dict) or data.get("version") != CACHE_VERSION:
                    data = {}
            self._memory[(kind, key)] = (stamp, data)
            return data

    def _update(self, kind: str, key: str, change) -> dict:
        """Read the cache file afresh, ``change(data)`` it and write it back atomically (two stores on one folder
        add to each other's entries instead of replacing them)."""
        path = self._file(kind, key)
        with self._lock:
            self._memory.pop((kind, key), None)
            data = json.loads(json.dumps(self._read(kind, key)))
            change(data)
            data["version"] = CACHE_VERSION
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(f".{path.stem}.{uuid.uuid4().hex}.tmp")
            temporary.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
            os.replace(temporary, path)
            self._memory.pop((kind, key), None)
            return self._read(kind, key)

    # -- what a file is ------------------------------------------------------------------------------------------
    def info(self, path, cancel=None) -> dict:
        """{"duration_ms", "width", "height", "fps", "still", "video"} of a media file (ffprobe once, cached)."""
        key = content_key(path)
        data = self._read("info", key)
        if "width" in data:
            return data
        _check(cancel)
        source = engine.probe_media(path, cancel_event=cancel)
        values = {"duration_ms": int(source.duration_ms or 0), "width": int(source.width or 0),
                  "height": int(source.height or 0), "fps": float(source.fps or 0.0),
                  "still": source.media_type == "Image", "video": bool(source.has_video)}
        return self._update("info", key, lambda record: record.update(values))

    @staticmethod
    def _clamp(info: dict, ms) -> int:
        """A source time that has a frame: 0 for a still picture, at most two frames before the end."""
        if info.get("still"):
            return 0
        ms = max(0, int(ms))
        duration = int(info.get("duration_ms") or 0)
        if duration <= 0:
            return ms
        frame = 1000.0 / info["fps"] if info.get("fps") else 40.0
        return min(ms, max(0, duration - math.ceil(2 * frame)))

    # -- shots ---------------------------------------------------------------------------------------------------
    def shots(self, path, cancel=None) -> list[int]:
        """A video's shot boundaries in source ms, cached per content key; a still picture has none. The detector is
        planner.scene_changes' (FFmpeg's scene score over its threshold, the same filter and reading), run
        SHOT_CHUNK_MS of the file at a time: playback stops at most one chunk's work (done again after it), the
        chunks done are kept across a cancel, and a long file is not cut off at planner.MAX_WINDOWS shots. The
        decoder skips its deblocking filter: measured 2026-11-07, 17-27 % faster with the very same cuts on the
        sample talk (7 cuts in 5 min 16 s) and a 1080p test pattern."""
        key = content_key(path)
        data = self._read("shots", key)
        if data.get("complete") and isinstance(data.get("shots"), list):
            return [int(ms) for ms in data["shots"]]
        info = self.info(path, cancel)
        if not info["video"] or info["still"]:
            self._update("shots", key, lambda record: record.update(shots=[], complete=True))
            return []
        found = sorted({int(ms) for ms in data.get("shots", [])} if data.get("done_ms") else set())
        done = int(data.get("done_ms") or 0)
        duration = int(info["duration_ms"] or 0)
        ffmpeg, _ffprobe = engine.discover_tools()
        threshold = (planner.scene_changes.__kwdefaults__ or {}).get("threshold", 0.29)
        while True:
            start = max(0, done - SHOT_OVERLAP_MS) if done else 0
            arguments = [ffmpeg, "-hide_banner", "-nostdin", "-skip_loop_filter", "all"]
            if start:
                arguments += ["-ss", engine._seconds(start)]
            if duration:
                arguments += ["-t", engine._seconds(done + SHOT_CHUNK_MS - start)]
            arguments += ["-i", str(path), "-map", "0:v:0", "-vf",
                          f"select='gt(scene,{threshold:g})',metadata=print:file=-", "-an", "-f", "null", "-"]
            code, output, errors = self._ffmpeg(arguments, cancel)
            if code:
                raise engine.MediaError(f"Shot detection in {Path(path).name} failed: {errors.strip()[-300:]}")
            end = done + SHOT_CHUNK_MS
            found = sorted(set(found) | {cut for cut in (start + round(float(value) * 1000) for value in
                                                         planner._SCENE_CUT.findall(output + errors))
                                         if cut > 0 and (done == 0 or cut >= done) and (not duration or cut < end)})
            done = end
            complete = not duration or done >= duration
            self._update("shots", key, lambda record: record.update(shots=found, done_ms=done, complete=complete))
            if complete:
                return found

    # -- frames --------------------------------------------------------------------------------------------------
    def frame_folder(self, path, height: int = FRAME_HEIGHT) -> Path:
        """frames/<key> (the 360 px frames), frames/<key>/<height>p for another height."""
        folder = self.root / "frames" / content_key(path)
        return folder if height == FRAME_HEIGHT else folder / f"{height}p"

    def frames(self, path, times_ms, height: int = FRAME_HEIGHT, cancel=None) -> list[Path]:
        """JPEG frames of a media file at source times, ``height`` pixels high (at most the file's own height), one
        per time in the order given. Cached in frames/<key>/<ms>.jpg; the missing ones are read BATCH at a time, one
        FFmpeg call per batch with a fast accurate seek per frame. A time past the end gives the last frame, every
        time of a still picture the picture."""
        if type(height) is not int or not 16 <= height <= 2160:
            raise ValueError("A frame height is a whole number of pixels from 16 to 2160.")
        times = [int(ms) for ms in times_ms]
        if not times:
            return []
        info = self.info(path, cancel)
        if not info["video"]:
            raise engine.MediaError(f"{Path(path).name} has no picture to look at.")
        folder = self.frame_folder(path, height)
        wanted = [self._clamp(info, ms) for ms in times]
        missing = [ms for ms in dict.fromkeys(wanted) if not (folder / f"{ms}.jpg").is_file()]
        if missing:
            folder.mkdir(parents=True, exist_ok=True)
            for start in range(0, len(missing), BATCH):
                self.wait_if_paused(cancel)
                self._extract(path, info, missing[start:start + BATCH], folder, height, cancel)
        result = [folder / f"{ms}.jpg" for ms in wanted]
        lost = next((ms for ms, item in zip(wanted, result) if not item.is_file()), None)
        if lost is not None:
            raise engine.MediaError(f"The frame at {lost / 1000:.2f} s of {Path(path).name} could not be read; check "
                                    "that the file plays in the monitor.")
        return result

    def _extract(self, path, info: dict, times: list[int], folder: Path, height: int, cancel) -> None:
        ffmpeg, _ffprobe = engine.discover_tools()
        target = max(2, min(height, int(info.get("height") or height)) // 2 * 2)
        arguments = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
        for ms in times:
            arguments += ["-threads", str(DECODER_THREADS)]
            if not info.get("still"):
                arguments += ["-ss", engine._seconds(ms)]
            arguments += ["-i", str(path)]
        stamp = uuid.uuid4().hex[:8]
        outputs = []
        for index, ms in enumerate(times):
            temporary = folder / f".{ms}.{stamp}.jpg"
            arguments += ["-map", f"{index}:v:0", "-frames:v", "1", "-vf", f"scale=-2:{target}", "-q:v", "3",
                          "-update", "1", str(temporary)]
            outputs.append((temporary, folder / f"{ms}.jpg"))
        try:
            code, _output, errors = self._ffmpeg(arguments, cancel)
            for temporary, final in outputs:
                if temporary.is_file() and temporary.stat().st_size:
                    os.replace(temporary, final)
            if code and not any(final.is_file() for _temporary, final in outputs):
                raise engine.MediaError(f"Frames of {Path(path).name} could not be read: {errors.strip()[-300:]}")
        finally:
            for temporary, _final in outputs:
                temporary.unlink(missing_ok=True)

    # -- faces ---------------------------------------------------------------------------------------------------
    def faces(self, path, times_ms, cancel=None) -> dict[int, list[tuple]]:
        """{time: [(x, y, w, h, score)]} - every face YuNet finds (score at least tracking.FACE_SCORE) in the
        sampled frames at those source times, in the file's own pixels; cached in faces/<key>.json. Without OpenCV
        or the face model: {} (never an error)."""
        times = [int(ms) for ms in times_ms]
        if not times or not self.available():
            return {}
        info = self.info(path, cancel)
        if not info["video"]:
            return {}
        key = content_key(path)
        known = dict(self._read("faces", key).get("faces", {}))
        wanted = {ms: self._clamp(info, ms) for ms in times}
        todo = [ms for ms in dict.fromkeys(wanted.values()) if str(ms) not in known]
        found = {}
        try:
            for start in range(0, len(todo), BATCH):
                batch = todo[start:start + BATCH]
                for ms, picture in zip(batch, self.frames(path, batch, cancel=cancel)):
                    self.wait_if_paused(cancel)
                    found[str(ms)] = self._detect(picture, info)
        finally:
            if found:
                self._update("faces", key, lambda record: record.setdefault("faces", {}).update(found))
        known.update(found)
        return {ms: [tuple(face) for face in known.get(str(at), [])] for ms, at in wanted.items()}

    def faces_near(self, path, source_ms: int, cancel=None) -> list[tuple]:
        """The faces at one source time: the cached sample nearest to it within NEAR_MS, else looked for there."""
        if not self.available():
            return []
        info = self.info(path, cancel)
        at = self._clamp(info, source_ms)
        known = self._read("faces", content_key(path)).get("faces", {})
        if str(at) not in known and known:
            nearest = min((int(ms) for ms in known), key=lambda ms: abs(ms - at))
            if abs(nearest - at) <= NEAR_MS:
                return [tuple(face) for face in known[str(nearest)]]
        return self.faces(path, [at], cancel).get(at, [])

    def face_poses(self, path, times_ms, cancel=None) -> dict[int, list[list[float]]]:
        """{time: [face rows]} with the face's landmarks (plan v2 B5, the look-away check): each row is YuNet's
        x, y, w, h, right eye x, y, left eye x, y, nose x, y, right and left mouth corner x, y, score - in the
        file's own pixels (a detector without landmarks gives x, y, w, h, score). Cached in poses/<key>.json;
        {} without OpenCV or the face model."""
        times = [int(ms) for ms in times_ms]
        if not times or not self.available():
            return {}
        info = self.info(path, cancel)
        if not info["video"]:
            return {}
        key = content_key(path)
        known = dict(self._read("poses", key).get("poses", {}))
        wanted = {ms: self._clamp(info, ms) for ms in times}
        todo = [ms for ms in dict.fromkeys(wanted.values()) if str(ms) not in known]
        found = {}
        try:
            for start in range(0, len(todo), BATCH):
                batch = todo[start:start + BATCH]
                for ms, picture in zip(batch, self.frames(path, batch, cancel=cancel)):
                    self.wait_if_paused(cancel)
                    found[str(ms)] = self._pose_rows(picture, info)
        finally:
            if found:
                self._update("poses", key, lambda record: record.setdefault("poses", {}).update(found))
        known.update(found)
        return {ms: [list(row) for row in known.get(str(at), [])] for ms, at in wanted.items()}

    def _pose_rows(self, picture_path, info: dict) -> list[list[float]]:
        """_detect with the landmarks kept (scaled to the file's pixels like the box)."""
        import cv2
        picture = _picture(picture_path)
        if picture is None:
            return []
        height, width = picture.shape[:2]
        scale = min(1.0, FACE_SIZE / max(width, height))
        size = (max(2, round(width * scale)), max(2, round(height * scale)))
        if scale < 1.0:
            picture = cv2.resize(picture, size, interpolation=cv2.INTER_AREA)
        with self._detect_lock:
            _count, rows = self._detector(size).detect(picture)
        across = (info.get("width") or width) / size[0]
        down = (info.get("height") or height) / size[1]
        result = []
        for row in ([] if rows is None else rows):
            values = [float(value) for value in row]
            score = values[14] if len(values) > 14 else values[4] if len(values) > 4 else 1.0
            if score < tracking.FACE_SCORE:
                continue
            points = values[:14] if len(values) > 14 else values[:4]
            result.append([round(value * (across if index % 2 == 0 else down), 1)
                           for index, value in enumerate(points)] + [round(score, 3)])
        return result

    def _detector(self, size: tuple[int, int]):
        if size not in self._detectors:
            model = self.model_path()
            if self.detector_factory is not None:
                self._detectors[size] = self.detector_factory(str(model or ""), size)
            else:
                import cv2
                self._detectors[size] = cv2.FaceDetectorYN.create(str(model), "", size, tracking.FACE_SCORE, 0.3, 5000)
        return self._detectors[size]

    def _detect(self, picture_path, info: dict) -> list[list[float]]:
        import cv2
        picture = _picture(picture_path)
        if picture is None:
            return []
        height, width = picture.shape[:2]
        scale = min(1.0, FACE_SIZE / max(width, height))
        size = (max(2, round(width * scale)), max(2, round(height * scale)))
        if scale < 1.0:
            picture = cv2.resize(picture, size, interpolation=cv2.INTER_AREA)
        with self._detect_lock:
            _count, rows = self._detector(size).detect(picture)
        across = (info.get("width") or width) / size[0]
        down = (info.get("height") or height) / size[1]
        faces = []
        for row in ([] if rows is None else rows):
            values = [float(value) for value in row]
            score = values[14] if len(values) > 14 else values[4] if len(values) > 4 else 1.0
            if score < tracking.FACE_SCORE:
                continue
            x, y, w, h = values[:4]
            faces.append([round(x * across, 1), round(y * down, 1), round(w * across, 1), round(h * down, 1),
                          round(score, 3)])
        return faces

    # -- thumbnails ----------------------------------------------------------------------------------------------
    def measures(self, path, times_ms, cancel=None) -> dict[int, dict]:
        """{time: {"sharpness", "luma", "clipped", "motion"}} of the sampled frames at those source times (see
        _measure; each frame's next one is read in the same batch), cached in thumbs/<key>.json."""
        times = [int(ms) for ms in times_ms]
        if not times:
            return {}
        info = self.info(path, cancel)
        key = content_key(path)
        known = dict(self._read("thumbs", key).get("measures", {}))
        wanted = {ms: self._clamp(info, ms) for ms in times}
        todo = [ms for ms in dict.fromkeys(wanted.values()) if str(ms) not in known]
        step = math.ceil(1000.0 / info["fps"]) if info.get("fps") else 40
        found = {}
        try:
            for start in range(0, len(todo), BATCH // 2):
                batch = todo[start:start + BATCH // 2]
                following = [None if info.get("still") else self._next(info, ms, step) for ms in batch]
                pictures = self.frames(path, batch + [ms for ms in following if ms is not None], cancel=cancel)
                neighbours = iter(pictures[len(batch):])
                for ms, picture, after in zip(batch, pictures, following):
                    self.wait_if_paused(cancel)
                    found[str(ms)] = _measure(picture, None if after is None else next(neighbours))
        finally:
            if found:
                self._update("thumbs", key, lambda record: record.setdefault("measures", {}).update(found))
        known.update(found)
        return {ms: dict(known[str(at)]) for ms, at in wanted.items() if str(at) in known}

    def _next(self, info: dict, ms: int, step: int) -> int:
        """The frame after ``ms`` (the one before, at the very end)."""
        after = self._clamp(info, ms + step)
        return after if after != ms else max(0, ms - step)

    # -- scene descriptions (written by vision_models) -----------------------------------------------------------
    def scenes(self, path) -> list[dict]:
        """The scene descriptions a vision model wrote for a file ([{"start_ms", "end_ms", "description",
        "objects", "tags"}], vision_models.describe_shots), [] when there are none."""
        try:
            key = content_key(path)
        except engine.MediaError:
            return []
        return [dict(item) for item in self._read("scenes", key).get("scenes", []) if isinstance(item, dict)]

    def save_scenes(self, path, scenes) -> None:
        """Keep a file's scene descriptions in scenes/<key>.json (replacing the ones there)."""
        items = [dict(item) for item in scenes]
        self._update("scenes", content_key(path), lambda record: record.update(scenes=items))

    # -- the luma under the graphics -----------------------------------------------------------------------------
    def luma_cached(self, identity: str):
        """A remembered frame_luma by the render's identity, or None."""
        value = self._read("luma", identity[:2]).get("luma", {}).get(identity)
        return None if value is None else float(value)

    def remember_luma(self, identity: str, value: float) -> None:
        self._update("luma", identity[:2], lambda record: record.setdefault("luma", {}).update({identity: value}))


# ----------------------------------------------------------------------------- the project's geometry
@dataclass(frozen=True)
class SamplePoint:
    """A time worth looking at: ``clip_id``'s picture from ``path`` at ``source_ms`` shows at ``timeline_ms``;
    ``reason`` is "shot", "cut", "graphic" or "steady"."""
    clip_id: str
    path: str
    source_ms: int
    timeline_ms: int
    reason: str


def _matte_tracks(project) -> set[str]:
    """Tracks used as a track matte (the Video track directly above one with matte_mode): never shown."""
    videos = [track for track in project.tracks if track.kind == "Video"]
    return {above.id for below, above in zip(videos, videos[1:]) if getattr(below, "matte_mode", "")}


class _Index:
    """The lookups every function here needs, made once per call."""

    def __init__(self, project):
        self.project = project
        self.tracks = {track.id: track for track in project.tracks}
        self.order = {track.id: index for index, track in enumerate(project.tracks)}
        self.sources = {source.id: source for source in project.sources}
        self.clips = {clip.id: clip for clip in project.clips}
        self.mattes = _matte_tracks(project)
        self._files: dict = {}

    def visible(self, clip) -> bool:
        """On a shown Video track (not hidden, not a matte), enabled, not a group, every parent group shown."""
        track = self.tracks.get(clip.track_id)
        if (clip.is_group or not getattr(clip, "enabled", True) or track is None or track.kind != "Video"
                or track.hidden or track.id in self.mattes):
            return False
        if clip.parent_id:
            from layer_groups import ancestors
            try:
                return not any(self.tracks[parent.track_id].hidden
                               for parent in ancestors(self.project, clip, self.clips))
            except (KeyError, ValueError):
                return False
        return True

    def picture(self, clip):
        """The clip's source when it is a visible picture from a file (video or still) that exists, else None."""
        source = self.sources.get(clip.source_id)
        if (source is None or source.media_type not in ("Video", "Image") or not source.has_video
                or not source.path or not self.visible(clip)):
            return None
        if source.path not in self._files:
            self._files[source.path] = Path(source.path).is_file()
        return source if self._files[source.path] else None

    def role(self, clip):
        """The clip's graphic role when it is a visible graphic (see _role), else None."""
        source = self.sources.get(clip.source_id)
        if source is None or not self.visible(clip):
            return None
        return _role(source, self.tracks.get(clip.track_id), clip)


_CHILDREN: dict = {}


def _child(source):
    """A composition's embedded project, parsed once while its record is the same object (kept referenced here, so
    the check by identity cannot be fooled by a reused id)."""
    from composition_data import checked_project
    record = source.graphic.composition
    cached = _CHILDREN.get(source.id)
    if cached is not None and cached[0] is record:
        return cached[1]
    child = checked_project(record)
    if len(_CHILDREN) > 64:
        _CHILDREN.clear()
    _CHILDREN[source.id] = (record, child)
    return child


def _composition_content(source, depth: int = 0):
    """"text" when a composition shows text, "graphic" when it shows only other graphics, None when it shows a
    picture from a file (a nested sequence is a picture, not a graphic)."""
    if depth > 3:
        return "graphic"
    try:
        child = _child(source)
    except ValueError:
        return "graphic"
    sources = {item.id: item for item in child.sources}
    tracks = {track.id: track for track in child.tracks}
    content = "graphic"
    for clip in child.clips:
        inner = sources.get(clip.source_id)
        track = tracks.get(clip.track_id)
        if clip.is_group or inner is None or track is None or track.kind != "Video" or not inner.has_video:
            continue
        if inner.media_type in ("Video", "Image"):
            return None
        if inner.is_composition:
            nested = _composition_content(inner, depth + 1)
            if nested is None:
                return None
            if nested == "text":
                content = "text"
        elif inner.graphic is not None and inner.graphic.kind == "text":
            content = "text"
    return content


def _role(source, track, clip):
    """A clip's graphic role - "caption" (on a Captions track, or a caption template), "title" (text, a motion
    title, a template with text) or "graphic" (shapes, picture graphics, compositions of graphics only) - or None
    for pictures, sound, nulls, adjustment layers and the noise and particle textures."""
    graphic = getattr(source, "graphic", None)
    if source.media_type != "Graphic" or graphic is None:
        return None
    track_name = track.name if track is not None else ""
    caption_track = track_name.casefold().startswith("caption")
    if graphic.kind == "composition":
        content = _composition_content(source)
        if content is None:
            return None
        if content == "text":
            from brand_kit import composition_role
            role = composition_role(track_name, getattr(clip, "label", "") or source.name)
            return "caption" if role == "caption" else "title"
        return "caption" if caption_track else "graphic"
    if graphic.kind not in GRAPHIC_KINDS:
        return None
    if caption_track:
        return "caption"
    return "title" if graphic.kind == "text" else "graphic"


def _source_ms(clip, timeline_ms: int) -> int:
    """The source time a clip shows at a timeline time (its speed included), inside its source range."""
    speed = float(getattr(clip, "speed", 1.0) or 1.0)
    at = clip.in_ms + round((timeline_ms - clip.start_ms) * speed)
    return max(clip.in_ms, min(at, max(clip.in_ms, clip.out_ms - 1)))


def _forward(values: dict, project):
    """The Transform effect's forward map on the canvas (canvas_tools._affine): scale and rotation about the
    anchor, then the position offset."""
    scale = max(0.01, float(values["scale"]))
    angle = math.radians(float(values["rotation"]))
    cosine, sine = math.cos(angle), math.sin(angle)
    anchor_x, anchor_y = float(values["anchor_x"]) * project.width, float(values["anchor_y"]) * project.height
    offset_x, offset_y = float(values["x"]), float(values["y"])

    def forward(x, y):
        dx, dy = x - anchor_x, y - anchor_y
        return (offset_x + anchor_x + scale * (cosine * dx - sine * dy),
                offset_y + anchor_y + scale * (sine * dx + cosine * dy))
    return forward


_TRANSFORM = ("x", "y", "scale", "rotation", "anchor_x", "anchor_y")


def _place(project, clip, corners, at_ms):
    """The canvas box (x, y, w, h) of points on a clip's layer at a timeline time: through its effects in their order
    (each Transform with its values at that time, Mirror / Flip) and its parent groups' transforms. A rotated box
    becomes the box around it."""
    from effects import effect_value
    clock = at_ms - clip.start_ms + clip.effect_offset_ms
    for effect in clip.effects:
        if not effect.enabled:
            continue
        if effect.kind == "transform":
            forward = _forward({name: effect_value(effect, name, clock) for name in _TRANSFORM}, project)
            corners = [forward(x, y) for x, y in corners]
        elif effect.kind == "flip":
            if effect.params.get("horizontal"):
                corners = [(project.width - x, y) for x, y in corners]
            if effect.params.get("vertical"):
                corners = [(x, project.height - y) for x, y in corners]
    if clip.parent_id:
        from layer_groups import parent_bounds
        try:
            corners, _scale, _manual = parent_bounds(project, clip, corners, at_ms)
        except ValueError:
            pass
    xs, ys = [x for x, _y in corners], [y for _x, y in corners]
    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)


def _corners(x, y, w, h):
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


def _on_canvas(project, box):
    """The part of a box on the canvas, rounded to 0.1 px, or None when nothing of it is."""
    x, y, w, h = box
    left, top = max(0.0, x), max(0.0, y)
    right, bottom = min(float(project.width), x + w), min(float(project.height), y + h)
    if right - left < 0.5 or bottom - top < 0.5:
        return None
    return round(left, 1), round(top, 1), round(right - left, 1), round(bottom - top, 1)


def _picture_box(project, clip, source, at_ms):
    """Where a picture clip's whole picture sits on the canvas at a time: its fit (tracking.fitted_rect, the
    renderer's auto-fit) and its effects."""
    left, top, rate = tracking.fitted_rect(project, source)
    width, height = source.width or project.width, source.height or project.height
    return _place(project, clip, _corners(left, top, width * rate, height * rate), at_ms)


def _hides_below(project, clip, at_ms) -> bool:
    """Whether a picture hides what is under it: normal blend, fully opaque, no keying, mask, crop or person mask."""
    from effects import effect_value
    if getattr(clip, "blend_mode", "normal") != "normal" or getattr(clip, "subject_mask", None):
        return False
    clock = at_ms - clip.start_ms + clip.effect_offset_ms
    for effect in clip.effects:
        if not effect.enabled:
            continue
        if effect.kind in SEE_THROUGH:
            return False
        if effect.kind == "transform" and float(effect_value(effect, "opacity", clock)) < 0.99:
            return False
    return True


def _pictures_at(index: _Index, at_ms) -> list:
    """(clip, source) of the visible picture clips at a timeline time, the topmost first."""
    shown = [(clip, source) for clip in index.project.clips if clip.start_ms <= at_ms < clip.end_ms
             for source in [index.picture(clip)] if source is not None]
    shown.sort(key=lambda item: (index.order.get(item[0].track_id, 0), item[0].start_ms), reverse=True)
    return shown


def _inside(point, box) -> bool:
    x, y, w, h = box
    return x <= point[0] <= x + w and y <= point[1] <= y + h


def face_boxes(project, store, at_ms: int, cancel=None) -> list[tuple[float, float, float, float]]:
    """The faces visible at a timeline time as canvas boxes (x, y, w, h): the topmost visible video clip's faces
    through its fit to the canvas and its Transform (scale and position at that time; a rotation gives the box
    around the turned face) and parent groups. A picture-in-picture above a picture that covers the canvas adds its
    faces too, and a face under an opaque picture above it is left out. [] without the face model."""
    if store is None or not store.available():
        return []
    project_box = (0.0, 0.0, float(project.width), float(project.height))
    index = _Index(project)
    covering, boxes = [], []
    for clip, source in _pictures_at(index, at_ms):
        left, top, rate = tracking.fitted_rect(project, source)
        for x, y, w, h, *_score in store.faces_near(source.path, _source_ms(clip, at_ms), cancel):
            box = _on_canvas(project, _place(project, clip, _corners(left + x * rate, top + y * rate, w * rate,
                                                                     h * rate), at_ms))
            if box is not None and not any(_inside((box[0] + box[2] / 2, box[1] + box[3] / 2), cover)
                                           for cover in covering):
                boxes.append(box)
        if _hides_below(project, clip, at_ms):
            picture = _picture_box(project, clip, source, at_ms)
            covering.append(picture)
            if _inside(project_box[:2], picture) and _inside(project_box[2:], picture):
                break
    return boxes


def pose_finder(store):
    """A ctx["face_poses"] function for rules_engine's look-away check: (source, [source ms]) -> {ms: [face rows
    with landmarks]} (VisionStore.face_poses); {} - nothing known - when the file or the face model is missing or
    the frames cannot be read (an unknown frame is never a finding)."""
    def find(source, times_ms):
        try:
            path = getattr(source, "path", "")
            if (store is None or getattr(source, "media_type", "") != "Video" or not path
                    or not Path(path).is_file() or not store.available()):
                return {}
            return store.face_poses(path, [int(ms) for ms in times_ms])
        except Exception:  # noqa: BLE001 - the check never blocks a run
            return {}
    return find


def _union(boxes):
    left = min(box[0] for box in boxes)
    top = min(box[1] for box in boxes)
    right = max(box[0] + box[2] for box in boxes)
    bottom = max(box[1] + box[3] for box in boxes)
    return left, top, right - left, bottom - top


def _graphic_box(index: _Index, clip, source, at_ms, depth: int = 0):
    """A graphic clip's box on its project's canvas at a time, before clipping, or None when it shows nothing then.
    A text / shape / picture graphic: its own box (x, y, width, height) through the clip's effects. A composition:
    the box around its own visible layers at its inner time (each through its own effects), fitted to this canvas
    like any picture of its size and placed by the clip's effects - or its whole canvas when it has more than
    COMPOSITION_LAYERS layers or is nested more than three deep (too costly to look inside)."""
    project = index.project
    graphic = source.graphic
    if graphic.kind != "composition":
        return _place(project, clip, _corners(float(graphic.x), float(graphic.y), float(graphic.width),
                                              float(graphic.height)), at_ms)
    child = _child(source)
    if depth >= 3 or len(child.clips) > COMPOSITION_LAYERS:
        inner = (0.0, 0.0, float(child.width), float(child.height))
    else:
        inner_ms = clip.in_ms + (at_ms - clip.start_ms) * float(getattr(clip, "speed", 1.0) or 1.0)
        inner_index = _Index(child)
        boxes = []
        for inner_clip in child.clips:
            if not inner_clip.start_ms <= inner_ms < inner_clip.end_ms or inner_index.role(inner_clip) is None:
                continue
            box = _graphic_box(inner_index, inner_clip, inner_index.sources[inner_clip.source_id], inner_ms,
                               depth + 1)
            if box is not None and box[2] > 0 and box[3] > 0:
                boxes.append(box)
        if not boxes:
            return None
        inner = _union(boxes)
    left, top, rate = tracking.fitted_rect(project, source)
    x, y, w, h = inner
    return _place(project, clip, _corners(left + x * rate, top + y * rate, w * rate, h * rate), at_ms)


def _graphic_clips(index: _Index):
    """(clip, source, role) of every visible graphic clip, at any time."""
    for clip in index.project.clips:
        role = index.role(clip)
        if role is not None:
            yield clip, index.sources[clip.source_id], role


def graphic_boxes(project, at_ms: int) -> list[tuple[str, tuple[float, float, float, float], str]]:
    """The text / graphic clips shown at a timeline time: (clip_id, (x, y, w, h) on the canvas, role), the bottom
    layer first. The roles: "caption" (a clip on a Captions track - rules_engine._text_clips and
    brand_kit.graphic_role read it so - or a caption template), "title" (text, lower thirds, motion titles and
    templates with text) and "graphic" (shapes, picture graphics, compositions of graphics only). Boxes follow each
    clip's Transform and parent groups at that time (for an untransformed text clip: exactly its graphic's x, y,
    width, height, as rules_engine's safe-zone check reads them); a composition's box is the box around its own
    visible layers (see _graphic_box)."""
    index = _Index(project)
    at_ms = int(at_ms)
    shown = []
    for clip, source, role in _graphic_clips(index):
        if not clip.start_ms <= at_ms < clip.end_ms:
            continue
        box = _graphic_box(index, clip, source, at_ms)
        box = _on_canvas(project, box) if box is not None else None
        if box is not None:
            shown.append((index.order.get(clip.track_id, 0), clip.start_ms, clip.id, box, role))
    shown.sort(key=lambda item: (item[0], item[1]))
    return [(clip_id, box, role) for _order, _start, clip_id, box, role in shown]


# ----------------------------------------------------------------------------- the sampler
def _merged_spans(spans):
    merged = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def _distance(spans, starts, at_ms: int) -> float:
    """How far a time is from the nearest of the merged spans (0 inside one); infinity without any."""
    if not spans:
        return math.inf
    position = bisect.bisect_right(starts, at_ms) - 1
    best = math.inf
    for candidate in (position, position + 1):
        if 0 <= candidate < len(spans):
            start, end = spans[candidate]
            best = min(best, 0 if start <= at_ms < end else min(abs(at_ms - start), abs(at_ms - end)))
    return best


def sample_points(project, store=None, cancel=None) -> list[SamplePoint]:
    """The times worth looking at, for every visible picture clip from a file, by timeline time:

    "cut"      100 ms after the clip's start and 100 ms before its end (its middle when it is shorter)
    "shot"     100 ms into every shot that starts inside the clip (the store's shots; none without a store)
    "graphic"  the middle of every caption / title / graphic clip shown over it (of the part over it, when the
               graphic's middle is outside the clip)
    "steady"   every 4 s inside a long shot

    One point per clip and time (the first reason of REASONS wins). At most MAX_POINTS per project: the ones nearest
    a graphic's time first, then by reason and time."""
    _check(cancel)
    index = _Index(project)
    graphic_spans = [(clip.start_ms, clip.end_ms) for clip, _source, _role in _graphic_clips(index)]
    spans = _merged_spans(graphic_spans)
    starts = [start for start, _end in spans]
    chosen: dict = {}

    def add(clip, source, at_ms, reason):
        at_ms = max(clip.start_ms, min(int(at_ms), clip.end_ms - 1))
        rank = REASONS.index(reason)
        previous = chosen.get((clip.id, at_ms))
        if previous is None or rank < previous[0]:
            chosen[(clip.id, at_ms)] = (rank, SamplePoint(clip.id, str(source.path), _source_ms(clip, at_ms), at_ms,
                                                          reason))

    for clip in project.clips:
        source = index.picture(clip)
        if source is None or clip.duration_ms <= 0:
            continue
        start, end = clip.start_ms, clip.end_ms
        if clip.duration_ms > 2 * CUT_OFFSET_MS:
            add(clip, source, start + CUT_OFFSET_MS, "cut")
            add(clip, source, end - CUT_OFFSET_MS, "cut")
        else:
            add(clip, source, (start + end) // 2, "cut")
        still = source.media_type == "Image"
        boundaries = []
        if not still and store is not None:
            try:
                shots = store.shots(source.path, cancel)
            except engine.RenderCancelled:
                raise
            except engine.MediaError:
                shots = []
            speed = float(getattr(clip, "speed", 1.0) or 1.0)
            boundaries = sorted({start + round((boundary - clip.in_ms) / speed) for boundary in shots
                                 if clip.in_ms < boundary < clip.out_ms})
            boundaries = [at for at in boundaries if start < at < end]
            for at in boundaries:
                add(clip, source, at + CUT_OFFSET_MS, "shot")
        if not still:
            edges = [start, *boundaries, end]
            for first, last in zip(edges, edges[1:]):
                at = first + STEADY_MS
                while at <= last - STEADY_MS // 4:
                    add(clip, source, at, "steady")
                    at += STEADY_MS
        for graphic_start, graphic_end in graphic_spans:
            first, last = max(start, graphic_start), min(end, graphic_end)
            if first < last:
                middle = (graphic_start + graphic_end) // 2
                add(clip, source, middle if start <= middle < end else (first + last) // 2, "graphic")
    points = [point for _rank, point in chosen.values()]
    if len(points) > MAX_POINTS:
        points.sort(key=lambda point: (_distance(spans, starts, point.timeline_ms), REASONS.index(point.reason),
                                       point.timeline_ms))
        points = points[:MAX_POINTS]
    order = {clip.id: index.order.get(clip.track_id, 0) for clip in project.clips}
    points.sort(key=lambda point: (point.timeline_ms, -order.get(point.clip_id, 0), point.clip_id))
    return points


# ----------------------------------------------------------------------------- the picture under the graphics
def _without_graphics(project):
    """A copy of the project whose graphic clips (the ones graphic_boxes reports) are switched off: those clips are
    copied, the rest is shared (nothing renders into it)."""
    index = _Index(project)
    clips = [replace(clip, enabled=False) if index.role(clip) is not None else clip for clip in project.clips]
    return replace(project, clips=clips)


def _shows_picture(project, at_ms) -> bool:
    index = _Index(project)
    for clip in project.clips:
        if clip.start_ms <= at_ms < clip.end_ms and index.visible(clip):
            source = index.sources.get(clip.source_id)
            if source is not None and source.has_video and not (
                    source.graphic is not None and source.graphic.kind in ("null", "adjustment")):
                return True
    return False


def _mean_luma(path) -> float:
    import numpy as np
    picture = _picture(path)
    if picture is None:
        raise engine.MediaError("The picture under the graphics could not be read back.")
    picture = picture.astype(np.float32)
    return float((0.0722 * picture[:, :, 0] + 0.7152 * picture[:, :, 1] + 0.2126 * picture[:, :, 2]).mean())


def frame_luma(project, at_ms: int, store, cancel=None) -> float:
    """The mean luma (0..255, Rec. 709) of the picture UNDER the graphics at a timeline time: the timeline rendered
    without its graphic clips, LUMA_HEIGHT pixels high (media_engine.render_frame), cached by that render's identity
    (frame_identity.visual_frame_identity), so moving a title does not render again. Black is under BLACK_LUMA; a
    time with no picture under the graphics (past the end too) is the black canvas (0, nothing rendered)."""
    from frame_identity import visual_frame_identity
    at_ms = max(0, int(at_ms))
    under = _without_graphics(project)
    if not _shows_picture(under, at_ms):
        return 0.0
    identity, _description = visual_frame_identity(under, at_ms, height=LUMA_HEIGHT)
    known = store.luma_cached(identity)
    if known is not None:
        return known
    store.wait_if_paused(cancel)
    folder = store.root / "under"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{uuid.uuid4().hex}.png"
    try:
        engine.render_frame(under, at_ms, target, height=LUMA_HEIGHT, cancel_event=cancel, overwrite=True)
        value = round(_mean_luma(target), 2)
    finally:
        target.unlink(missing_ok=True)
    store.remember_luma(identity, value)
    return value


def _first_bright(project, store, start_ms: int, cancel=None):
    """The first time from ``start_ms`` (within BRIGHT_SEARCH_MS) whose picture under the graphics is not black, to
    one frame: a 500 ms walk, then halving the step between the last black time and the first bright one."""
    limit = min(project.duration_ms, start_ms + BRIGHT_SEARCH_MS)
    frame = 1000.0 / float(project.frame_rate)
    previous, at = None, start_ms
    while at < limit:
        if frame_luma(project, at, store, cancel) >= BLACK_LUMA:
            if previous is None:
                return at
            low, high = previous, at
            while high - low > frame:
                middle = (low + high) // 2
                if frame_luma(project, middle, store, cancel) >= BLACK_LUMA:
                    high = middle
                else:
                    low = middle
            return high
        previous, at = at, at + BRIGHT_STEP_MS
    return None


def _black_under(project, store, clip, role: str, cancel=None) -> dict:
    span = clip.end_ms - clip.start_ms
    times = sorted({clip.start_ms + round(span * (number + 0.5) / LUMA_SAMPLES) for number in range(LUMA_SAMPLES)})
    samples = [(at, frame_luma(project, at, store, cancel)) for at in times]
    black = sum(1 for _at, value in samples if value < BLACK_LUMA) / len(samples)
    bright = _first_bright(project, store, clip.start_ms, cancel) if black > 0.5 else None
    return {"role": role, "start_ms": clip.start_ms, "end_ms": clip.end_ms, "samples": samples,
            "black_fraction": round(black, 3), "first_bright_ms": bright}


# ----------------------------------------------------------------------------- thumbnails
def _face_score(project, faces) -> float:
    """1 for a face of a good size (2-20 % of the canvas) on a third line, less off it or too small / large."""
    if not faces:
        return 0.0
    x, y, w, h = max(faces, key=lambda box: box[2] * box[3])
    share = w * h / float(project.width * project.height)
    size = 1.0 if 0.02 <= share <= 0.2 else max(0.0, 1 - abs(math.log(share / (0.02 if share < 0.02 else 0.2))))
    centre = (x + w / 2) / project.width
    near = max(0.0, 1 - min(abs(centre - 1 / 3), abs(centre - 2 / 3)) / 0.17)
    return round(size * (0.5 + 0.5 * near), 3)


def _scored(project, measure: dict, faces) -> tuple[float, str]:
    sharp = min(1.0, math.log10(1 + max(0.0, measure["sharpness"])) / 3.0)
    luma = measure["luma"]
    exposure = max(0.0, 1 - abs(luma - 120) / 120) * (1 - min(1.0, 2 * measure["clipped"]))
    face = _face_score(project, faces)
    steady = 1 - max(0.0, min(1.0, (float(measure.get("motion", 0.0)) - 4.0) / 12.0))
    score = 0.45 * sharp + 0.30 * exposure + 0.15 * face + 0.10 * steady
    words = ["sharp" if sharp >= 0.75 else "a little soft" if sharp >= 0.45 else "blurred"]
    words.append("black" if luma < BLACK_LUMA else "dark" if luma < 60 else "too bright" if luma > 200
                 else "well exposed")
    if face >= 0.6:
        words.append("a face near a third line")
    elif face > 0:
        words.append("a face")
    if steady < 0.6:
        words.append("motion blur")
    return round(score, 3), (", ".join(words) + ".").capitalize()


def thumbnail_scores(project, store, count: int = 6, *, provider=None, cancel=None) -> list[dict]:
    """The best thumbnail frames of the timeline, best first: [{"ms" (timeline), "score" (0..1), "why"}]. The frame
    of the topmost picture at every sample point is scored on sharpness (the variance of its Laplacian), exposure
    (a mean luma near the middle, few clipped pixels), a face of a good size near a third line and no motion blur;
    the picks keep a spacing (the timeline over eight times ``count``, at least a second) so they differ. With a
    vision ``provider`` that can see, vision_models.thumbnail_opinion's score (0..1, or 0..10) is mixed in at 30 %
    for the best eight. [] when the timeline shows no picture from a file."""
    _check(cancel)
    if type(count) is not int or count < 1:
        raise ValueError("Ask for one thumbnail or more.")
    if not tracking.available():
        raise engine.MediaError("Scoring thumbnails needs the OpenCV add-on (opencv-python-headless and numpy).")
    index = _Index(project)
    chosen = {}
    for point in sample_points(project, store, cancel):
        if point.timeline_ms not in chosen:
            top = _pictures_at(index, point.timeline_ms)
            if top:
                clip, source = top[0]
                chosen[point.timeline_ms] = (str(source.path), _source_ms(clip, point.timeline_ms))
    if not chosen:
        return []
    by_path: dict = {}
    for path, source_ms in chosen.values():
        by_path.setdefault(path, []).append(source_ms)
    measured = {path: store.measures(path, times, cancel) for path, times in by_path.items()}
    for path, times in by_path.items():
        store.faces(path, times, cancel)  # One batch per file (the frames are there now); {} without a model.
    rows = []
    for at_ms, (path, source_ms) in sorted(chosen.items()):
        measure = measured[path].get(source_ms)
        if measure is None:
            continue
        store.wait_if_paused(cancel)
        score, why = _scored(project, measure, face_boxes(project, store, at_ms, cancel))
        rows.append({"ms": int(at_ms), "score": score, "why": why, "_frame": (path, source_ms)})
    rows.sort(key=lambda row: (-row["score"], row["ms"]))
    if provider is not None and getattr(provider, "supports_images", False) and rows:
        _add_opinion(store, rows[:8], provider, cancel)
        rows.sort(key=lambda row: (-row["score"], row["ms"]))
    spacing = max(1000, project.duration_ms // max(1, count * 8))
    picked = []
    for row in rows:
        if all(abs(row["ms"] - other["ms"]) >= spacing for other in picked):
            picked.append(row)
        if len(picked) == count:
            break
    return [{"ms": row["ms"], "score": row["score"], "why": row["why"]} for row in picked]


def _add_opinion(store, rows, provider, cancel) -> None:
    """vision_models.thumbnail_opinion's scores mixed into ``rows`` (30 %); a frame it gave no score for (None) keeps
    its own, and a model that fails changes nothing."""
    try:
        import vision_models
        frames = [store.frames(path, [source_ms], cancel=cancel)[0] for path, source_ms in
                  (row["_frame"] for row in rows)]
        opinions = list(vision_models.thumbnail_opinion(provider, frames, cancel=cancel))
    except engine.RenderCancelled:
        raise
    # A model's opinion is optional: the measured scores stand without it.
    except Exception as quiet_error:  # noqa: BLE001
        logging.getLogger("cutroom").info("A model's opinion of the thumbnails was left out: %s", quiet_error)
        return
    for row, opinion in zip(rows, opinions):
        try:
            value = float(opinion)
        except (TypeError, ValueError):
            continue
        value = max(0.0, min(1.0, value / 10 if value > 1 else value))
        row["score"] = round(0.7 * row["score"] + 0.3 * value, 3)
        row["why"] += f" The vision model rates it {round(value * 10)}/10."


# ----------------------------------------------------------------------------- what the critic sees
def _clock_text(ms: int) -> str:
    ms = max(0, int(ms))
    return f"{ms // 60000}:{ms % 60000 / 1000:04.1f}"


def contact_sheet(frames, target, *, columns: int = SHEET_COLUMNS, tile_width: int = SHEET_TILE_WIDTH,
                  labels: bool = True) -> Path:
    """One JPEG of several frames in a grid - ``frames``: [(ms, path)] left to right, top to bottom, numbered 1..n
    in that order with the time under each tile (``labels``; the number and time need a running Qt application
    for its fonts, else the tiles come without them) - written at ``target``. The grid is ``columns`` wide (fewer
    with fewer frames); 4 tiles of 256 px keep the sheet within a request's 1024 px."""
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QGuiApplication, QImage, QPainter
    frames = [(int(ms), Path(path)) for ms, path in frames]
    if not frames:
        raise ValueError("A contact sheet needs at least one frame.")
    columns = max(1, min(int(columns), len(frames)))
    rows = (len(frames) + columns - 1) // columns
    first = QImage(str(frames[0][1]))
    if first.isNull():
        raise engine.MediaError(f"The frame {frames[0][1].name} could not be read for the contact sheet.")
    tile_width = max(16, int(tile_width))
    tile_height = max(2, round(tile_width * first.height() / max(1, first.width())))
    label = SHEET_LABEL if labels else 0
    sheet = QImage(columns * tile_width, rows * (tile_height + label), QImage.Format.Format_RGB888)
    sheet.fill(Qt.GlobalColor.black)
    painter = QPainter(sheet)
    try:
        painter.setPen(Qt.GlobalColor.white)
        font = painter.font()
        font.setPixelSize(11)
        painter.setFont(font)
        with_text = labels and QGuiApplication.instance() is not None
        for number, (ms, path) in enumerate(frames):
            picture = QImage(str(path))
            x = (number % columns) * tile_width
            y = (number // columns) * (tile_height + label)
            if not picture.isNull():
                picture = picture.scaled(tile_width, tile_height, Qt.AspectRatioMode.KeepAspectRatio,
                                         Qt.TransformationMode.SmoothTransformation)
                painter.drawImage(x + (tile_width - picture.width()) // 2, y + (tile_height - picture.height()) // 2,
                                  picture)
            if with_text:
                painter.drawText(QRect(x, y + tile_height, tile_width, label), Qt.AlignmentFlag.AlignCenter,
                                 f"{number + 1}  {_clock_text(ms)}")
    finally:
        painter.end()
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not sheet.save(str(target), "JPG", 85):
        raise engine.MediaError(f"The contact sheet could not be written at {target}.")
    return target


def sheet_key(path) -> str:
    """The cache folder name of a file's sheets: its content key when the file can be read, else its name's hash."""
    try:
        return content_key(path)
    except (engine.MediaError, OSError, ValueError):
        return hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:24]


def clip_sheets(project, store, changed=None, cancel=None, *, per_sheet: int = SHEET_FRAMES) -> list[dict]:
    """A contact sheet per picture clip from a file (inside the ``changed`` timeline ranges when given): the clip's
    sample points - one at each cut, one per shot, one every 4 s - as a grid with their timeline times, at most
    ``per_sheet`` frames a sheet (a long clip gets several), kept in <data>/vision/sheets/<key>/<clip>-<hash>.jpg
    and made once. [{"clip_id", "path" (the media), "sheet" (the JPEG), "times" (timeline ms per tile),
    "source_times"}] in timeline order."""
    _check(cancel)
    ranges = _ranges(changed)
    if ranges == []:
        return []
    by_clip: dict[str, list] = {}
    for point in sample_points(project, store, cancel):
        if ranges is None or any(start <= point.timeline_ms < end for start, end in ranges):
            by_clip.setdefault(point.clip_id, []).append(point)
    order = {clip.id: index for index, clip in enumerate(project.clips)}
    result = []
    for clip_id in sorted(by_clip, key=lambda ident: (min(p.timeline_ms for p in by_clip[ident]), order.get(ident, 0))):
        points = sorted(by_clip[clip_id], key=lambda point: point.timeline_ms)
        path = points[0].path
        per_sheet = max(1, int(per_sheet))
        for first in range(0, len(points), per_sheet):
            group = points[first:first + per_sheet]
            digest = hashlib.sha256(",".join(str(point.source_ms) for point in group).encode("ascii")).hexdigest()[:10]
            target = Path(store.root) / "sheets" / sheet_key(path) / f"{clip_id}-{digest}.jpg"
            if not target.is_file():
                store.wait_if_paused(cancel)
                try:
                    frames = store.frames(path, [point.source_ms for point in group], cancel=cancel)
                    contact_sheet([(point.timeline_ms, frame) for point, frame in zip(group, frames)], target)
                except engine.RenderCancelled:
                    raise
                except (engine.MediaError, OSError):
                    break  # This media cannot be read: no sheet of it (observe has noted the file already).
            result.append({"clip_id": clip_id, "path": path, "sheet": target,
                           "times": [point.timeline_ms for point in group],
                           "source_times": [point.source_ms for point in group]})
    return result


@dataclass
class Observations:
    """What the critic sees (agent_runtime's ctx["vision"], docs/PHASE_B_VISION.md section 3), at the sampled times:

    sheets           [{"clip_id", "path", "sheet", "times", "source_times"}] one contact sheet per clip looked at
                     (clip_sheets): the frames as a grid with their times, for a vision check within the 8-picture
                     limit
    points           the SamplePoints looked at
    faces            {timeline ms: [(x, y, w, h)]} faces in canvas pixels (face_boxes); empty lists without a model
    graphics         {timeline ms: [(clip_id, (x, y, w, h), role)]} the text / graphic boxes shown (graphic_boxes)
    black_under      {clip id: {"role", "start_ms", "end_ms", "samples": [(ms, luma)], "black_fraction",
                     "first_bright_ms"}} for every title and graphic (captions are not rendered for it): the share
                     of its samples whose picture underneath is black, and the first non-black time from its start
                     (to a frame, within 10 s; None when there is none or the title is not mostly over black)
    scenes           {media path: [{"start_ms", "end_ms", "description", "objects", "tags"}]} a vision model's
                     descriptions (section 2), only for files that have them
    frames           {timeline ms: [Path]} the 360 px frames looked at (the Why tab's small pictures)
    faces_available  whether faces could be looked for (OpenCV and the face model)
    changed          the timeline ranges [(start, end)] looked at; None for the whole project
    notes            what could not be seen, one sentence each, for the trace
    """
    points: list = field(default_factory=list)
    faces: dict = field(default_factory=dict)
    graphics: dict = field(default_factory=dict)
    black_under: dict = field(default_factory=dict)
    scenes: dict = field(default_factory=dict)
    frames: dict = field(default_factory=dict)
    faces_available: bool = False
    changed: list | None = None
    notes: list = field(default_factory=list)
    sheets: list = field(default_factory=list)

    def times(self) -> list[int]:
        """The sampled timeline times, in order."""
        return sorted(set(self.faces) | set(self.graphics))

    def faces_at(self, at_ms: int) -> list:
        """The faces at the sampled time nearest to ``at_ms`` ([] when nothing was sampled)."""
        return self.faces.get(self._nearest(at_ms), [])

    def graphics_at(self, at_ms: int) -> list:
        """The graphic boxes at the sampled time nearest to ``at_ms``."""
        return self.graphics.get(self._nearest(at_ms), [])

    def _nearest(self, at_ms: int):
        times = self.times()
        return min(times, key=lambda ms: abs(ms - at_ms)) if times else None

    def merged(self, newer: "Observations") -> "Observations":
        """These observations with ``newer``'s inside its changed ranges (observe(..., changed=...) after a fix):
        what lies outside them is kept, what lies inside is replaced. A ``newer`` of the whole project replaces all."""
        if newer.changed is None:
            return newer

        def outside(at_ms):
            return not any(start <= at_ms < end for start, end in newer.changed)

        def apart(record):
            return not any(record["start_ms"] < end and start < record["end_ms"] for start, end in newer.changed)
        points = sorted([point for point in self.points if outside(point.timeline_ms)] + list(newer.points),
                        key=lambda point: (point.timeline_ms, point.clip_id))
        black = {ident: record for ident, record in self.black_under.items()
                 if ident not in newer.black_under and apart(record)}
        newer_clips = {sheet["clip_id"] for sheet in newer.sheets}
        sheets = [sheet for sheet in self.sheets if sheet["clip_id"] not in newer_clips
                  and all(outside(ms) for ms in sheet.get("times", []))] + list(newer.sheets)
        return Observations(
            points=points,
            faces={**{ms: value for ms, value in self.faces.items() if outside(ms)}, **newer.faces},
            graphics={**{ms: value for ms, value in self.graphics.items() if outside(ms)}, **newer.graphics},
            black_under={**black, **newer.black_under}, scenes={**self.scenes, **newer.scenes},
            frames={**{ms: value for ms, value in self.frames.items() if outside(ms)}, **newer.frames},
            faces_available=newer.faces_available,
            changed=None if self.changed is None else sorted(self.changed + newer.changed),
            notes=list(dict.fromkeys(self.notes + newer.notes)),
            sheets=sorted(sheets, key=lambda sheet: min(sheet.get("times") or [0])))

    def summary(self) -> dict:
        """Counts for a trace line: sampled times, faces, graphic boxes, mostly-black titles, files described,
        contact sheets."""
        return {"times": len(self.times()), "faces": sum(len(value) for value in self.faces.values()),
                "graphics": sum(len(value) for value in self.graphics.values()),
                "black_titles": sum(1 for record in self.black_under.values() if record["black_fraction"] > 0.5),
                "described_files": len(self.scenes), "faces_available": self.faces_available,
                "sheets": len(self.sheets)}


def _ranges(changed):
    if changed is None:
        return None
    ranges = []
    for item in changed:
        start, end = (int(value) for value in item)
        if end > start:
            ranges.append((start, end))
    return sorted(ranges)


NO_FACE_MODEL = ("No face model is installed, so faces were not looked for (Reframe's Follow a face downloads the "
                 "small YuNet model once).")


def observe(project, store, changed=None, cancel=None, *, luma: bool = True, sheets: bool = True) -> Observations:
    """What the critic sees, only inside the ``changed`` timeline ranges [(start_ms, end_ms)] when given: the sample
    points there and their frames, the faces visible at each sampled time (the frames of every layer shown there are
    read in batches first, so face_boxes finds them cached), the graphic boxes at those times, how black the picture
    under each title and graphic is (``luma``: rendered, the costliest part), the scene descriptions there are and
    a contact sheet per clip of the frames looked at (``sheets``: clip_sheets, from the cached frames). What
    cannot be seen (no face model, media that cannot be read or rendered) is one note each, never an error; holds
    while ``store.paused`` is set; a cancel raises RenderCancelled."""
    _check(cancel)
    ranges = _ranges(changed)

    def inside(at_ms):
        return ranges is None or any(start <= at_ms < end for start, end in ranges)

    seen = Observations(changed=ranges, faces_available=store.available())
    if ranges == []:
        return seen
    index = _Index(project)
    seen.points = [point for point in sample_points(project, store, cancel) if inside(point.timeline_ms)]
    times = sorted({point.timeline_ms for point in seen.points})
    wanted: dict = {}
    for point in seen.points:
        wanted.setdefault(point.path, set()).add(point.source_ms)
    for at_ms in times:
        for clip, source in _pictures_at(index, at_ms):
            wanted.setdefault(str(source.path), set()).add(_source_ms(clip, at_ms))
    unreadable = set()
    for path, source_times in wanted.items():
        store.wait_if_paused(cancel)
        try:
            store.frames(path, sorted(source_times), cancel=cancel)
            if seen.faces_available:
                store.faces(path, sorted(source_times), cancel)
        except engine.RenderCancelled:
            raise
        except (engine.MediaError, OSError) as error:
            unreadable.add(path)
            seen.notes.append(f"{Path(path).name} could not be looked at ({error}).")
    if not seen.faces_available:
        seen.notes.append(NO_FACE_MODEL)
    for point in seen.points:
        if point.path not in unreadable:
            seen.frames.setdefault(point.timeline_ms, []).append(store.frames(point.path, [point.source_ms])[0])
    for at_ms in times:
        store.wait_if_paused(cancel)
        try:
            seen.faces[at_ms] = face_boxes(project, store, at_ms, cancel) if seen.faces_available else []
        except engine.RenderCancelled:
            raise
        except (engine.MediaError, OSError):
            seen.faces[at_ms] = []
        seen.graphics[at_ms] = graphic_boxes(project, at_ms)
    if luma:
        for clip, _source, role in _graphic_clips(index):
            if role == "caption" or not (ranges is None or any(clip.start_ms < end and start < clip.end_ms
                                                              for start, end in ranges)):
                continue
            try:
                seen.black_under[clip.id] = _black_under(project, store, clip, role, cancel)
            except engine.RenderCancelled:
                raise
            except (engine.MediaError, OSError, ValueError) as error:
                seen.notes.append(f"The picture under the titles could not be rendered ({error}), so black under "
                                  "titles was not checked.")
                break
    for path in wanted:
        scenes = store.scenes(path)
        if scenes:
            seen.scenes[path] = scenes
    if sheets and seen.points:
        try:
            seen.sheets = clip_sheets(project, store, changed, cancel)
        except engine.RenderCancelled:
            raise
        except (engine.MediaError, OSError, ValueError) as error:
            seen.notes.append(f"The contact sheets could not be made ({error}).")
    return seen


# ----------------------------------------------------------------------------- the window's background analysis
def fill_caches(project, store, cancel=None, progress=None, *, skip=()) -> dict:
    """The window's background analysis after an import: the shots of every video file of the project, then the
    frames of the sample points and their faces (with the face model), all into the caches. A file that cannot be
    read is listed in "failed" and skipped (as is every path in ``skip``). Holds while ``store.paused`` is set; a
    cancel raises RenderCancelled. Returns {"files", "points", "faces", "failed"}."""
    _check(cancel)
    skip = set(skip)
    paths = list(dict.fromkeys(str(source.path) for source in project.sources
                               if source.media_type == "Video" and source.has_video and source.path
                               and str(source.path) not in skip and Path(source.path).is_file()))
    failed = []
    for number, path in enumerate(paths):
        store.wait_if_paused(cancel)
        try:
            store.shots(path, cancel)
        except engine.RenderCancelled:
            raise
        except (engine.MediaError, OSError):
            failed.append(path)
        if progress is not None:
            progress(round(50 * (number + 1) / max(1, len(paths))))
    points = [point for point in sample_points(project, store, cancel)
              if point.path not in skip and point.path not in failed]
    by_path: dict = {}
    for point in points:
        by_path.setdefault(point.path, []).append(point.source_ms)
    for number, (path, times) in enumerate(by_path.items()):
        store.wait_if_paused(cancel)
        try:
            store.frames(path, times, cancel=cancel)
            store.faces(path, times, cancel)
        except engine.RenderCancelled:
            raise
        except (engine.MediaError, OSError):
            failed.append(path)
        if progress is not None:
            progress(50 + round(50 * (number + 1) / max(1, len(by_path))))
    return {"files": len(paths), "points": len(points), "faces": store.available(), "failed": failed}
