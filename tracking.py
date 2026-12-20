"""Motion tracking for masks and titles: follow a region through a clip.

A Rectangle / Ellipse Mask frames the object at the playhead; from there the
region is followed frame by frame with Lucas-Kanade optical flow on corner
features inside it (OpenCV, headless), falling back to template matching when
features are lost. The result becomes keyframes: on the mask (it follows the
object, e.g. a blur that stays on a face) or on the clip's Transform (a title
attached to the object, After Effects style). Frames are decoded by FFmpeg at
the sequence rate and a working width of 640 px; results are in source pixels.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import subprocess

from checksums import file_sha256
import media_engine as engine
import proc_guard

WORKING_WIDTH = 640
MIN_FEATURES = 8
SEARCH_MARGIN = 1.0   # Template search window = region size x (1 + 2 * margin).


def available() -> bool:
    try:
        import cv2  # noqa: F401
        import numpy  # noqa: F401
    except ImportError:
        return False
    return True


def _median(values):
    ordered = sorted(values)
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2


def track_region(path, *, in_ms: int, duration_ms: int, fps, region, width: int = WORKING_WIDTH,
                 cancel_event=None, progress=None, on_lost: str = "refind") -> list[tuple[float, float, float, float]]:
    """Follow ``region`` = (x, y, w, h) in SOURCE pixels from the first frame of the range.

    Returns one (x, y, w, h) per sequence frame of the range (the first is the input region), in source pixels.
    Where the object is lost (track_region_report says where), the box holds its last trusted place instead of
    drifting, until the object is found again ("refind") - or the list ends there ("stop")."""
    return track_region_report(path, in_ms=in_ms, duration_ms=duration_ms, fps=fps, region=region, width=width,
                               cancel_event=cancel_event, progress=progress, on_lost=on_lost).boxes


# Plan v2 B6 (section 6.5 row 7): a tracker that knows when it lost the object. Every frame the box's picture is
# compared with the object's own look (the first frame and the last frame it was sure of): a normalised match below
# LOST_SCORE for LOST_FRAMES frames in a row is "lost" - from the first of them the box holds its last trusted
# place (it never follows the background); with on_lost="refind" the whole frame is searched for the object every
# frame, and a match of REFIND_SCORE or more puts the box there again.
LOST_SCORE = 0.45
LOST_FRAMES = 2
REFIND_SCORE = 0.7
TRUST_SCORE = 0.7          # A frame this sure updates the "recent look" the next frames are compared with.
ON_LOST = ("refind", "hold", "stop")


@dataclass
class TrackReport:
    """What track_region_report found: one box and one confidence (0..1) per frame read, the lost spans as
    (first index, index where it was found again or None), and whether reading stopped at the loss."""
    boxes: list
    confidence: list
    lost: list
    fps: float
    stopped: bool = False

    def _ms(self, index: int) -> int:
        return int(round(index * 1000 / float(self.fps)))

    @property
    def lost_at_index(self):
        return self.lost[0][0] if self.lost else None

    @property
    def lost_at_ms(self):
        """Milliseconds from the range's start to the first frame where the object was lost (None: never)."""
        return None if not self.lost else self._ms(self.lost[0][0])

    @property
    def refound_at_ms(self):
        return None if not self.lost or self.lost[0][1] is None else self._ms(self.lost[0][1])

    def trusted_count(self) -> int:
        """How many frames from the start hold a box worth keying: all of them, or up to the first loss that
        was never found again."""
        for start, end in self.lost:
            if end is None:
                return start
        return len(self.boxes)

    def trusted_boxes(self) -> list:
        return self.boxes[:self.trusted_count()]

    def message(self, start_clock_ms: int = 0) -> str:
        """The plain sentence for the status bar: where it was lost, and what to do."""
        if not self.lost:
            return ""
        at = clock_text(start_clock_ms + self.lost_at_ms)
        if self.lost[0][1] is not None:
            return (f"Lost the object at {at} and found it again at "
                    f"{clock_text(start_clock_ms + self.refound_at_ms)} - check that part.")
        return f"Lost the object at {at} - move the mask onto it there and add a point (Track Motion again)."


def clock_text(ms) -> str:
    """0:12 / 1:05:07 style time for messages."""
    seconds = max(0, int(float(ms) // 1000))
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def _look(frame, x, y, w, h):
    """The box's picture (None when less than 60 % of it lies inside the frame)."""
    height, width = frame.shape
    left, top = int(round(x)), int(round(y))
    right, bottom = int(round(x + w)), int(round(y + h))
    inner_w = min(width, right) - max(0, left)
    inner_h = min(height, bottom) - max(0, top)
    if inner_w < 4 or inner_h < 4 or inner_w * inner_h < 0.6 * max(1, (right - left) * (bottom - top)):
        return None
    return frame[max(0, top):min(height, bottom), max(0, left):min(width, right)]


def _similarity(cv2, np, crop, reference) -> float:
    """0..1: how much ``crop`` looks like ``reference`` (normalised correlation; a flat pair by brightness)."""
    if crop is None or reference is None:
        return 0.0
    resized = cv2.resize(crop, (reference.shape[1], reference.shape[0]), interpolation=cv2.INTER_AREA)
    if float(reference.std()) < 2.0 or float(resized.std()) < 2.0:
        if float(reference.std()) < 2.0 and float(resized.std()) < 2.0:
            return max(0.0, 1.0 - abs(float(resized.mean()) - float(reference.mean())) / 64.0)
        return 0.0
    score = float(cv2.matchTemplate(resized, reference, cv2.TM_CCOEFF_NORMED)[0, 0])
    return max(0.0, min(1.0, score)) if score == score else 0.0


def _refind(cv2, np, frame, references, w, h):
    """(x, y, score) of the best place for the object anywhere in the frame, or None (each reference scaled to the
    box's current size)."""
    best = None
    height, width = frame.shape
    tw, th = max(4, int(round(w))), max(4, int(round(h)))
    if tw >= width or th >= height:
        return None
    for reference in references:
        if reference is None or float(reference.std()) < 2.0:
            continue
        template = cv2.resize(reference, (tw, th), interpolation=cv2.INTER_AREA)
        scores = cv2.matchTemplate(frame, template, cv2.TM_CCOEFF_NORMED)
        _low, score, _low_at, at = cv2.minMaxLoc(scores)
        if score == score and (best is None or score > best[2]):
            best = (float(at[0]), float(at[1]), float(score))
    return best


def track_region_report(path, *, in_ms: int, duration_ms: int, fps, region, width: int = WORKING_WIDTH,
                        cancel_event=None, progress=None, on_lost: str = "refind") -> TrackReport:
    """track_region with its report: the boxes (SOURCE pixels), a confidence per frame and where the object was
    lost and found again. ``on_lost``: "refind" (hold the last trusted box and search the frame for the object),
    "hold" (hold it to the end) or "stop" (stop reading at the loss: the boxes end there)."""
    if on_lost not in ON_LOST:
        raise ValueError("on_lost is one of: " + ", ".join(ON_LOST) + ".")
    if not available():
        raise engine.MediaError("Motion tracking needs the OpenCV add-on (opencv-python-headless and numpy).")
    import cv2
    import numpy as np
    source = engine.probe_media(path)
    if not source.has_video or source.width <= 0:
        raise engine.MediaError("Track a video clip.")
    scale = min(1.0, width / source.width)
    frame_w = max(2, int(round(source.width * scale)) // 2 * 2)
    frame_h = max(2, int(round(source.height * scale)) // 2 * 2)
    sx, sy = frame_w / source.width, frame_h / source.height
    x, y, w, h = (region[0] * sx, region[1] * sy, max(4.0, region[2] * sx), max(4.0, region[3] * sy))
    ffmpeg, _ffprobe = engine.discover_tools()
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", engine._seconds(in_ms),
               "-t", engine._seconds(duration_ms), "-i", str(path), "-an",
               "-vf", f"fps={fps},scale={frame_w}:{frame_h},format=gray", "-f", "rawvideo", "pipe:1"]
    expected = max(1, math.ceil(duration_ms * float(fps) / 1000))
    frame_bytes = frame_w * frame_h
    results = []
    scores = []
    lost = []                 # [[first index, found-again index or None]]
    previous = None
    points = None
    patch = None
    first_look = recent_look = None
    trusted = None            # (x, y, w, h) of the last frame the tracker was sure of (working pixels)
    weak = 0                  # Frames in a row below LOST_SCORE.
    is_lost = False
    stopped = False
    process = proc_guard.popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               **engine._process_options())
    try:
        index = 0
        while True:
            engine._check_cancel(cancel_event)
            data = process.stdout.read(frame_bytes)
            if len(data) < frame_bytes:
                break
            frame = np.frombuffer(data, dtype=np.uint8).reshape(frame_h, frame_w)
            if previous is None:
                points = _features(cv2, np, frame, x, y, w, h)
                patch = _crop(frame, x, y, w, h)
                look = _look(frame, x, y, w, h)
                first_look = recent_look = None if look is None else look.copy()
                trusted = (x, y, w, h)
            elif is_lost:
                found = _refind(cv2, np, frame, (first_look, recent_look), w, h) if on_lost == "refind" else None
                if found is not None and found[2] >= REFIND_SCORE:
                    x, y = found[0], found[1]
                    is_lost, weak = False, 0
                    lost[-1][1] = index
                    points = _features(cv2, np, frame, x, y, w, h)
                    patch = _crop(frame, x, y, w, h)
                    trusted = (x, y, w, h)
                else:
                    x, y, w, h = trusted
            else:
                moved = False
                if points is not None and len(points) >= 3:
                    following, status, _error = cv2.calcOpticalFlowPyrLK(previous, frame, points, None, winSize=(21, 21), maxLevel=3)
                    good = status.reshape(-1) == 1
                    if good.sum() >= 3:
                        before, after = points.reshape(-1, 2)[good], following.reshape(-1, 2)[good]
                        dx = float(np.median(after[:, 0] - before[:, 0]))
                        dy = float(np.median(after[:, 1] - before[:, 1]))
                        spread_before = float(np.std(before, axis=0).mean())
                        spread_after = float(np.std(after, axis=0).mean())
                        growth = 1.0
                        if spread_before > 2.0 and len(before) >= 6:
                            growth = max(0.9, min(1.1, spread_after / spread_before))
                        x, y = x + dx + w * (1 - growth) / 2, y + dy + h * (1 - growth) / 2
                        w, h = w * growth, h * growth
                        points = after.reshape(-1, 1, 2).astype(np.float32)
                        moved = True
                if not moved and patch is not None:
                    shift = _template_shift(cv2, np, frame, patch, x, y, w, h)
                    if shift is not None:
                        x, y = x + shift[0], y + shift[1]
                        moved = True
                    points = None
                if points is None or len(points) < MIN_FEATURES:
                    points = _features(cv2, np, frame, x, y, w, h)
                patch = _crop(frame, x, y, w, h)
            x = min(max(x, -w / 2), frame_w - w / 2)
            y = min(max(y, -h / 2), frame_h - h / 2)
            if previous is None:
                score = 1.0
            else:
                crop = _look(frame, x, y, w, h)
                score = 0.0 if is_lost else max(_similarity(cv2, np, crop, first_look),
                                                _similarity(cv2, np, crop, recent_look))
                if not is_lost and score < LOST_SCORE:
                    weak += 1
                    if weak >= LOST_FRAMES:
                        # Lost from the first weak frame: those boxes go back to the last trusted place.
                        is_lost, start = True, index - weak + 1
                        lost.append([start, None])
                        held = (trusted[0] / sx, trusted[1] / sy, trusted[2] / sx, trusted[3] / sy)
                        results[start:] = [held] * (len(results) - start)
                        x, y, w, h = trusted
                        if on_lost == "stop":
                            del results[start:]
                            del scores[start:]
                            stopped = True
                            break
                elif not is_lost:
                    weak = 0
                    trusted = (x, y, w, h)
                    if score >= TRUST_SCORE and crop is not None:
                        recent_look = crop.copy()
            results.append((x / sx, y / sy, w / sx, h / sy))
            scores.append(round(score, 3))
            previous = frame
            index += 1
            if progress and index % 5 == 0:
                progress(min(99, index * 100 // expected))
        if not stopped:
            process.wait(timeout=30)
    finally:
        if process.poll() is None:
            process.kill()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        if process.stdout is not None:
            process.stdout.close()
        if process.stderr is not None:
            process.stderr.close()
    if not results:
        raise engine.MediaError("No frames could be read for tracking.")
    if progress:
        progress(100)
    return TrackReport(results, scores, [tuple(span) for span in lost], float(fps), stopped)


def track_plane(path, *, in_ms: int, duration_ms: int, fps, quad, width: int = WORKING_WIDTH,
                cancel_event=None, progress=None) -> list[list[tuple[float, float]]]:
    """Follow a flat surface (a screen, a wall, a sign) through the range.

    ``quad`` = four (x, y) corners in SOURCE pixels, in Corner Pin order
    (top-left, top-right, bottom-left, bottom-right), on the first frame.
    Corner features inside the surface are followed with Lucas-Kanade optical
    flow; every frame a homography (RANSAC) from the features' positions WHEN
    THEY WERE DETECTED to their current positions moves the corners recorded at
    detection time, so frame-to-frame errors do not compound. With too few
    features the corners keep the median translation (and the features are
    re-based); an implausible estimate (area changing more than 2x in one
    frame) or lost features hold the last corners. Returns one list of four
    corners per sequence frame, in source pixels (the first is the input quad)."""
    if not available():
        raise engine.MediaError("Surface tracking needs the OpenCV add-on (opencv-python-headless and numpy).")
    import cv2
    import numpy as np
    source = engine.probe_media(path)
    if not source.has_video or source.width <= 0:
        raise engine.MediaError("Track a video clip.")
    scale = min(1.0, width / source.width)
    frame_w = max(2, int(round(source.width * scale)) // 2 * 2)
    frame_h = max(2, int(round(source.height * scale)) // 2 * 2)
    sx, sy = frame_w / source.width, frame_h / source.height
    corners = np.array([[x * sx, y * sy] for x, y in quad], dtype=np.float32)
    if _quad_area(corners) < 16:
        raise engine.MediaError("Place the four corners on the surface first (the quad is too small to track).")
    ffmpeg, _ffprobe = engine.discover_tools()
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", engine._seconds(in_ms),
               "-t", engine._seconds(duration_ms), "-i", str(path), "-an",
               "-vf", f"fps={fps},scale={frame_w}:{frame_h},format=gray", "-f", "rawvideo", "pipe:1"]
    expected = max(1, math.ceil(duration_ms * float(fps) / 1000))
    frame_bytes = frame_w * frame_h
    results = []
    previous = None
    points = None           # current feature positions (N x 1 x 2)
    base_points = None      # the same features where they were detected
    base_corners = corners  # the corners at that time
    process = proc_guard.popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               **engine._process_options())
    try:
        index = 0
        while True:
            engine._check_cancel(cancel_event)
            data = process.stdout.read(frame_bytes)
            if len(data) < frame_bytes:
                break
            frame = np.frombuffer(data, dtype=np.uint8).reshape(frame_h, frame_w)
            if previous is None:
                points = _plane_features(cv2, np, frame, corners)
                base_points, base_corners = points, corners
            else:
                moved = False
                if points is not None and len(points) >= 4:
                    following, status, _error = cv2.calcOpticalFlowPyrLK(previous, frame, points, None, winSize=(21, 21), maxLevel=3)
                    good = status.reshape(-1) == 1
                    before, after = points.reshape(-1, 2)[good], following.reshape(-1, 2)[good]
                    origin = base_points.reshape(-1, 2)[good]
                    if len(before) >= 4:
                        homography, inliers = cv2.findHomography(origin, after, cv2.RANSAC, 2.0)
                        kept = inliers.reshape(-1) == 1 if inliers is not None else np.zeros(len(before), dtype=bool)
                        if homography is not None and kept.sum() >= 4:
                            candidate = cv2.perspectiveTransform(base_corners.reshape(-1, 1, 2), homography).reshape(-1, 2)
                            ratio = _quad_area(candidate) / max(1e-6, _quad_area(corners))
                            if 0.5 <= ratio <= 2.0 and np.isfinite(candidate).all():
                                corners = candidate.astype(np.float32)
                                points = after[kept].reshape(-1, 1, 2).astype(np.float32)
                                base_points = origin[kept].reshape(-1, 1, 2).astype(np.float32)
                                moved = True
                    if not moved and len(before) >= 1:
                        dx = float(np.median(after[:, 0] - before[:, 0]))
                        dy = float(np.median(after[:, 1] - before[:, 1]))
                        corners = corners + np.array([dx, dy], dtype=np.float32)
                        points = after.reshape(-1, 1, 2).astype(np.float32)
                        base_points, base_corners = points, corners  # Re-base: the homography chain restarts here.
                        moved = True
                if not moved:
                    points = None
                if points is None or len(points) < MIN_FEATURES:
                    points = _plane_features(cv2, np, frame, corners)
                    base_points, base_corners = points, corners
            results.append([(float(x) / sx, float(y) / sy) for x, y in corners])
            previous = frame
            index += 1
            if progress and index % 5 == 0:
                progress(min(99, index * 100 // expected))
        process.wait(timeout=30)
    finally:
        if process.poll() is None:
            process.kill()
        if process.stdout is not None:
            process.stdout.close()
        if process.stderr is not None:
            process.stderr.close()
    if not results:
        raise engine.MediaError("No frames could be read for tracking.")
    if progress:
        progress(100)
    return results


def _quad_area(corners) -> float:
    """Area of the quad given in Corner Pin order (TL, TR, BL, BR) via the shoelace formula."""
    tl, tr, bl, br = (tuple(map(float, point)) for point in corners)
    ring = (tl, tr, br, bl)
    return abs(sum(ring[i][0] * ring[(i + 1) % 4][1] - ring[(i + 1) % 4][0] * ring[i][1] for i in range(4))) / 2


def _plane_features(cv2, np, frame, corners):
    """Corner features inside the surface's quad (Corner Pin order -> polygon ring)."""
    tl, tr, bl, br = corners
    ring = np.array([tl, tr, br, bl], dtype=np.int32)
    mask = np.zeros_like(frame)
    cv2.fillConvexPoly(mask, ring, 255)
    # Stay clear of the surface's own outline: edge points slide along it (aperture problem).
    inset = max(3, int(round(math.sqrt(max(1.0, _quad_area(corners))) * 0.04)))
    mask = cv2.erode(mask, np.ones((2 * inset + 1, 2 * inset + 1), dtype=np.uint8))
    found = cv2.goodFeaturesToTrack(frame, maxCorners=200, qualityLevel=0.01, minDistance=3, mask=mask, blockSize=3)
    if found is None or len(found) < 4:
        return None
    return found.astype(np.float32)


def _bounds(frame, x, y, w, h, margin=0.0):
    """Integer crop bounds of the region grown by ``margin`` of its size, inside the frame."""
    height, width = frame.shape
    grow_x, grow_y = max(4.0, w * margin), max(4.0, h * margin)
    left, top = int(max(0, round(x - grow_x))), int(max(0, round(y - grow_y)))
    right, bottom = int(min(width, round(x + w + grow_x))), int(min(height, round(y + h + grow_y)))
    return left, top, right, bottom


def _crop(frame, x, y, w, h):
    """The region plus a 25 % border (so a flat object keeps its edges in the template)
    as (patch, offset of the patch's top-left from the region's top-left)."""
    left, top, right, bottom = _bounds(frame, x, y, w, h, margin=0.25)
    if right - left < 6 or bottom - top < 6:
        return None
    return frame[top:bottom, left:right].copy(), (left - x, top - y)


def _features(cv2, np, frame, x, y, w, h):
    """Corner features inside the region (grown 20 % so corners on its edge count)."""
    left, top, right, bottom = _bounds(frame, x, y, w, h, margin=0.2)
    if right - left < 6 or bottom - top < 6:
        return None
    mask = np.zeros_like(frame)
    mask[top:bottom, left:right] = 255
    found = cv2.goodFeaturesToTrack(frame, maxCorners=80, qualityLevel=0.01, minDistance=2, mask=mask, blockSize=3)
    if found is None or len(found) < 3:
        return None
    return found.astype(np.float32)


def _template_shift(cv2, np, frame, patch, x, y, w, h):
    """Where the previous patch reappears near its old place, as (dx, dy); None if unsure."""
    if patch is None:
        return None
    template, (offset_x, offset_y) = patch
    if float(template.std()) < 2.0:
        return None  # A flat template matches everywhere.
    height, width = frame.shape
    ph, pw = template.shape
    anchor_x, anchor_y = x + offset_x, y + offset_y
    margin_x, margin_y = int(w * SEARCH_MARGIN), int(h * SEARCH_MARGIN)
    left, top = int(max(0, round(anchor_x) - margin_x)), int(max(0, round(anchor_y) - margin_y))
    right, bottom = int(min(width, round(anchor_x + pw) + margin_x)), int(min(height, round(anchor_y + ph) + margin_y))
    window = frame[top:bottom, left:right]
    if window.shape[0] <= ph or window.shape[1] <= pw:
        return None
    scores = cv2.matchTemplate(window, template, cv2.TM_CCOEFF_NORMED)
    _min, best, _min_loc, best_loc = cv2.minMaxLoc(scores)
    if not best == best or best < 0.5:  # NaN or weak.
        return None
    return left + best_loc[0] - anchor_x, top + best_loc[1] - anchor_y


def fitted_rect(project, source):
    """Where the untransformed picture sits on the canvas (same auto-fit as the renderer)."""
    width, height = source.width or project.width, source.height or project.height
    rate = min(project.width / width, project.height / height)
    return (project.width - width * rate) / 2, (project.height - height * rate) / 2, rate


def mask_region_to_source(project, source, values):
    """A mask's rectangle (canvas fractions) -> (x, y, w, h) in source pixels."""
    left, top, rate = fitted_rect(project, source)
    return ((values["x"] * project.width - left) / rate, (values["y"] * project.height - top) / rate,
            values["w"] * project.width / rate, values["h"] * project.height / rate)


PIN_CORNERS = ("x0", "y0", "x1", "y1", "x2", "y2", "x3", "y3")


def quad_to_source(project, source, values) -> list[tuple[float, float]]:
    """Corner Pin values (canvas fractions) -> four (x, y) corners in the SURFACE source's pixels."""
    left, top, rate = fitted_rect(project, source)
    return [((float(values[f"x{index}"]) * project.width - left) / rate,
             (float(values[f"y{index}"]) * project.height - top) / rate) for index in range(4)]


def corner_pin_keyframes(project, source, track, *, start_clock_ms: int, fps) -> dict:
    """Keyframes {x0..y3: [(time, value)]} pinning the picture to the tracked surface each frame."""
    left, top, rate = fitted_rect(project, source)
    step = _thinned(len(track))
    keys = {name: [] for name in PIN_CORNERS}
    for index, corners in enumerate(track):
        if index % step and index != len(track) - 1:
            continue
        time_ms = start_clock_ms + round(index * 1000 / float(fps))
        for number, (x, y) in enumerate(corners):
            keys[f"x{number}"].append((time_ms, round((left + x * rate) / project.width, 5)))
            keys[f"y{number}"].append((time_ms, round((top + y * rate) / project.height, 5)))
    return keys


FACE_MODEL_FILE = "face_detection_yunet_2023mar.onnx"
# YuNet (MIT licence, Shiqi Yu - the model folder's LICENSE), about 230 KB, fetched only when the owner asks;
# pinned to one opencv_zoo commit and its SHA-256 (checked 12 November 2026: main and this commit give the same file).
FACE_MODEL_COMMIT = "48b10fa505aeb51fbd127fc60a5c660040e823b7"
FACE_MODEL_URL = (f"https://github.com/opencv/opencv_zoo/raw/{FACE_MODEL_COMMIT}/models/face_detection_yunet/"
                  + FACE_MODEL_FILE)
FACE_MODEL_SHA256 = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
FACE_MODEL_MIN_BYTES = 100_000
FACE_SCORE = 0.6


def face_model_path(data_dir) -> Path:
    return Path(data_dir) / "models" / "opencv" / FACE_MODEL_FILE


def face_model_available(data_dir):
    """The face model file to use (CUTROOM_FACE_MODEL overrides), or None."""
    import os
    configured = os.environ.get("CUTROOM_FACE_MODEL")
    if configured and Path(configured).is_file():
        return Path(configured)
    path = face_model_path(data_dir)
    return path if path.is_file() and path.stat().st_size >= FACE_MODEL_MIN_BYTES else None


def download_face_model(data_dir, *, cancel_event=None, progress=None) -> Path:
    """Fetch the YuNet face model into the app's model folder (user-initiated)."""
    import os
    import urllib.request
    import uuid
    target = face_model_path(data_dir)
    if target.is_file() and file_sha256(target) == FACE_MODEL_SHA256:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{FACE_MODEL_FILE}.{uuid.uuid4().hex}.part")
    request = urllib.request.Request(FACE_MODEL_URL, headers={"User-Agent": "Cutroom-Local/0.4"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response, temporary.open("wb") as handle:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            while True:
                engine._check_cancel(cancel_event)
                chunk = response.read(1 << 16)
                if not chunk:
                    break
                handle.write(chunk)
                done += len(chunk)
                if progress and total:
                    progress(min(99, done * 100 // total))
        if temporary.stat().st_size < FACE_MODEL_MIN_BYTES:
            raise engine.MediaError("The downloaded face model is too small to be valid.")
        if file_sha256(temporary) != FACE_MODEL_SHA256:
            raise engine.MediaError("The downloaded face model did not match its published checksum, so it "
                                    "was removed. Try again.")
        os.replace(temporary, target)
    finally:
        try:
            temporary.unlink()
        except OSError:
            pass
    if progress:
        progress(100)
    return target


def detect_faces(path, *, in_ms: int, duration_ms: int, fps, model, width: int = WORKING_WIDTH,
                 cancel_event=None, progress=None, detector_factory=None) -> list[tuple[float, float, float, float]]:
    """The largest face per sequence frame of the range as (x, y, w, h) in SOURCE pixels
    (YuNet through onnx_runtime.face_detector: ONNX Runtime when installed, else OpenCV's FaceDetectorYN, with
    the same faces). Frames without a face hold the last face;
    before the first face the middle third of the picture stands in. ``detector_factory``
    (tests) builds an object with detect(frame) -> (count, faces) instead of the model."""
    if not available():
        raise engine.MediaError("Face detection needs the OpenCV add-on (opencv-python-headless and numpy).")
    import numpy as np
    source = engine.probe_media(path)
    if not source.has_video or source.width <= 0:
        raise engine.MediaError("Detect faces in a video clip.")
    scale = min(1.0, width / source.width)
    frame_w = max(2, int(round(source.width * scale)) // 2 * 2)
    frame_h = max(2, int(round(source.height * scale)) // 2 * 2)
    sx, sy = frame_w / source.width, frame_h / source.height
    if detector_factory is not None:
        detector = detector_factory(str(model), (frame_w, frame_h))
    else:
        if not Path(str(model)).is_file():
            raise engine.MediaError("The face model is missing; download it from the Reframe dialog.")
        import onnx_runtime  # ONNX Runtime where it was measured faster with the same faces (R19), else OpenCV.
        detector = onnx_runtime.face_detector(model, (frame_w, frame_h), FACE_SCORE, 0.3, 5000)
    ffmpeg, _ffprobe = engine.discover_tools()
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", engine._seconds(in_ms),
               "-t", engine._seconds(duration_ms), "-i", str(path), "-an",
               "-vf", f"fps={fps},scale={frame_w}:{frame_h},format=bgr24", "-f", "rawvideo", "pipe:1"]
    expected = max(1, math.ceil(duration_ms * float(fps) / 1000))
    frame_bytes = frame_w * frame_h * 3
    results, last = [], None
    process = proc_guard.popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               **engine._process_options())
    try:
        index = 0
        while True:
            engine._check_cancel(cancel_event)
            data = process.stdout.read(frame_bytes)
            if len(data) < frame_bytes:
                break
            frame = np.frombuffer(data, dtype=np.uint8).reshape(frame_h, frame_w, 3)
            _count, faces = detector.detect(frame)
            if faces is not None and len(faces):
                x, y, w, h = max((tuple(map(float, face[:4])) for face in faces), key=lambda box: box[2] * box[3])
                last = (x / sx, y / sy, w / sx, h / sy)
            results.append(last if last is not None else (source.width / 3, source.height / 3, source.width / 3, source.height / 3))
            index += 1
            if progress and index % 5 == 0:
                progress(min(99, index * 100 // expected))
        process.wait(timeout=30)
    finally:
        if process.poll() is None:
            process.kill()
        if process.stdout is not None:
            process.stdout.close()
        if process.stderr is not None:
            process.stderr.close()
    if not results:
        raise engine.MediaError("No frames could be read for face detection.")
    if progress:
        progress(100)
    return results


def fill_scale(project, source) -> float:
    """The Transform scale that makes the auto-fitted picture cover the whole canvas
    (a 16:9 shot in a 9:16 sequence grows to fill the height)."""
    width, height = source.width or project.width, source.height or project.height
    _left, _top, rate = fitted_rect(project, source)
    return max(project.width / (width * rate), project.height / (height * rate))


HALVES = ("", "top", "bottom")


def _half_region(project, half: str) -> tuple[float, float, float, float]:
    """The part of the canvas a reframed clip fills: all of it, or its top / bottom half (two speakers)."""
    if half not in HALVES:
        raise ValueError("A reframe fills the whole frame, its top half or its bottom half.")
    if half == "top":
        return 0.0, 0.0, float(project.width), project.height / 2
    if half == "bottom":
        return 0.0, project.height / 2, float(project.width), project.height / 2
    return 0.0, 0.0, float(project.width), float(project.height)


def reframe_keyframes(project, source, track, *, start_clock_ms: int, fps, smoothing_ms: int = 400,
                      cuts=(), half: str = "") -> dict:
    """Transform values that fill the canvas and keep the tracked region centred:
    {scale: [(t, s)], x: [(t, px)], y: [(t, px)]} on the clip's animation clock, the
    pan clamped so the picture always covers the frame and smoothed over
    +-smoothing_ms. A single-entry list means a constant value.

    ``cuts``: frame indices of the track where a new shot starts (shot_frames). The smoothing never reaches across
    one and the frames on both sides keep their own keys, so the framing jumps with the cut instead of gliding
    across it. ``half`` "top" / "bottom" fills only that half of the canvas and centres the subject in it (the
    two-speaker stack: a crop after the Transform hides the rest)."""
    width, height = source.width or project.width, source.height or project.height
    _left, _top, rate = fitted_rect(project, source)
    rx, ry, rw, rh = _half_region(project, half)
    scale = fill_scale(project, source) if not half else max(rw / (width * rate), rh / (height * rate))
    picture_w, picture_h = width * rate * scale, height * rate * scale
    # The pan keeps the picture over the whole region: its left edge at or before rx, its right edge at or after
    # rx + rw (the same for y). For the whole canvas this is +-(picture - canvas) / 2.
    low_x, high_x = rx + rw - project.width / 2 - picture_w / 2, rx - project.width / 2 + picture_w / 2
    low_y, high_y = ry + rh - project.height / 2 - picture_h / 2, ry - project.height / 2 + picture_h / 2
    if low_x > high_x:
        low_x = high_x = (low_x + high_x) / 2
    if low_y > high_y:
        low_y = high_y = (low_y + high_y) / 2
    offsets = []
    for x, y, w, h in track:
        centre_x, centre_y = x + w / 2, y + h / 2
        pan_x = rx + rw / 2 - project.width / 2 - (centre_x - width / 2) * rate * scale
        pan_y = ry + rh / 2 - project.height / 2 - (centre_y - height / 2) * rate * scale
        offsets.append((max(low_x, min(high_x, pan_x)), max(low_y, min(high_y, pan_y))))
    radius = max(0, round(float(smoothing_ms) * _rate(fps) / 1000))
    shots = sorted({0, len(offsets)} | {int(cut) for cut in cuts if 0 < int(cut) < len(offsets)})
    smoothed = []
    for first, end in zip(shots, shots[1:]):
        for index in range(first, end):
            window = offsets[max(first, index - radius):min(end, index + radius + 1)]
            smoothed.append((sum(o[0] for o in window) / len(window), sum(o[1] for o in window) / len(window)))
    keys = {"scale": [(start_clock_ms, round(scale, 4))], "x": [], "y": []}
    kept = _kept_frames(len(smoothed), shots[1:-1])
    for index, (pan_x, pan_y) in enumerate(smoothed):
        if index not in kept:
            continue
        time_ms = start_clock_ms + round(index * 1000 / _rate(fps))
        keys["x"].append((time_ms, round(pan_x, 2)))
        keys["y"].append((time_ms, round(pan_y, 2)))
    for name in ("x", "y"):
        values = {value for _time, value in keys[name]}
        if len(values) <= 1:
            keys[name] = [(start_clock_ms, keys[name][0][1] if keys[name] else 0.0)]
    return keys


def _thinned(count: int) -> int:
    from effects import MAX_KEYFRAMES
    return max(1, math.ceil(count / (MAX_KEYFRAMES - 1)))


def _rate(fps) -> float:
    """A frame rate as a number (30, 29.97 or "30000/1001")."""
    from fractions import Fraction
    return float(Fraction(str(fps))) if isinstance(fps, str) else float(fps)


def _kept_frames(count: int, cuts) -> set[int]:
    """The frame indices that get a key: every step-th one and the last (_thinned), plus the frame before and the
    frame at each shot change (the jump), within the keyframe limit."""
    from effects import MAX_KEYFRAMES
    if count <= 0:
        return set()
    step = _thinned(count)
    edges = {index for cut in cuts for index in (cut - 1, cut) if 0 <= index < count}
    while True:
        kept = {index for index in range(0, count, step)} | {count - 1} | edges
        if len(kept) <= MAX_KEYFRAMES or step >= count:
            break
        step += 1
    if len(kept) > MAX_KEYFRAMES:  # More shot changes than keys: the jumps come first, then the ends.
        kept = set(sorted(edges)[:MAX_KEYFRAMES - 2]) | {0, count - 1}
    return kept


def mask_keyframes(project, source, track, *, start_clock_ms: int, fps) -> dict:
    """Keyframes {x, y, w, h: [(time, value)]} putting the mask on the tracked region each frame."""
    left, top, rate = fitted_rect(project, source)
    step = _thinned(len(track))
    keys = {"x": [], "y": [], "w": [], "h": []}
    for index, (x, y, w, h) in enumerate(track):
        if index % step and index != len(track) - 1:
            continue
        time_ms = start_clock_ms + round(index * 1000 / float(fps))
        keys["x"].append((time_ms, round((left + x * rate) / project.width, 5)))
        keys["y"].append((time_ms, round((top + y * rate) / project.height, 5)))
        keys["w"].append((time_ms, round(w * rate / project.width, 5)))
        keys["h"].append((time_ms, round(h * rate / project.height, 5)))
    return keys


def transform_keyframes(project, source, track, *, start_clock_ms: int, fps, base_x: float, base_y: float) -> dict:
    """Keyframes {x, y} moving the clip's Transform by the region's travel (title attached to the object)."""
    _left, _top, rate = fitted_rect(project, source)
    step = _thinned(len(track))
    first_x, first_y = track[0][0] + track[0][2] / 2, track[0][1] + track[0][3] / 2
    keys = {"x": [], "y": []}
    for index, (x, y, w, h) in enumerate(track):
        if index % step and index != len(track) - 1:
            continue
        time_ms = start_clock_ms + round(index * 1000 / float(fps))
        keys["x"].append((time_ms, round(base_x + (x + w / 2 - first_x) * rate, 3)))
        keys["y"].append((time_ms, round(base_y + (y + h / 2 - first_y) * rate, 3)))
    return keys


# ----------------------------------------------------------------------------- Reframe modes (plan v2 B5, 6.4 row 11)
# What Reframe follows: "speaker" (the largest face, detect_faces), "two speakers" (two faces side by side become a
# vertical stack, each half following its face), "screen recording" (the mouse cursor / the part of the screen
# that changes, by frame differencing, no model), "subject" (the masked region, track_region) and "auto", which
# chooses by what the picture shows. Every mode resets the smoothing at shot changes (planner.scene_changes).
REFRAME_MODES = ("auto", "speaker", "two speakers", "screen recording", "subject")
CHANGE_LEVEL = 24            # A pixel changed between two frames when its grey level moved this much (0-255).
MAX_CHANGE_SHARE = 0.3       # A frame where more than this share changed is a scroll or a new shot, not a cursor.
SCREEN_STILL_SHARE = 0.04    # A screen recording: on a typical frame less than this share of the picture changes ...
SCREEN_ACTIVE_SHARE = 0.1    # ... and something changes on at least this share of the frames.
FOLLOW_BOX_SHARE = 1 / 3     # The box a cursor-follow keeps centred: a third of the picture each way.
FACE_FRAME_SHARE = 0.3       # A speaker: faces on at least this share of the frames.
TWO_FACE_SHARE = 0.5         # Two speakers: two faces on at least half of the frames that show a face, ...
TWO_FACE_GAP = 0.25          # ... their centres at least a quarter of the picture's width apart ...
TWO_FACE_SIZE = 0.4          # ... and the smaller at least this share of the larger's area.


@dataclass
class ReframeTrack:
    """What a reframe follows: ``mode`` as done ("speaker", "two speakers", "screen recording", "subject" or
    "fixed"), ``tracks`` one list of (x, y, w, h) per frame in source pixels (two for two speakers: the left one,
    then the right one), ``cuts`` the frame indices where a new shot starts, ``chosen`` True when auto chose."""
    mode: str
    tracks: list
    cuts: list
    chosen: bool = False


def _middle_third(width: float, height: float) -> tuple[float, float, float, float]:
    return width / 3, height / 3, width / 3, height / 3


def largest_face_track(frames_faces, width: float, height: float) -> list[tuple[float, float, float, float]]:
    """The largest face per frame (detect_faces' rule): a frame without one holds the last; before the first face
    the middle third of the picture stands in."""
    track, last = [], None
    for faces in frames_faces:
        if faces:
            last = tuple(map(float, max(faces, key=lambda box: float(box[2]) * float(box[3]))[:4]))
        track.append(last if last is not None else _middle_third(width, height))
    return track


def _centre(box) -> tuple[float, float]:
    return float(box[0]) + float(box[2]) / 2, float(box[1]) + float(box[3]) / 2


def _two_apart(faces, width: float) -> bool:
    """Whether a frame shows two speakers: its two largest faces of a similar size, side by side."""
    if len(faces) < 2:
        return False
    first, second = sorted(faces, key=lambda box: float(box[2]) * float(box[3]), reverse=True)[:2]
    small, large = float(second[2]) * float(second[3]), float(first[2]) * float(first[3])
    return large > 0 and small >= TWO_FACE_SIZE * large and abs(_centre(first)[0] - _centre(second)[0]) >= \
        TWO_FACE_GAP * width


def speaker_pair(frames_faces, width: float, height: float) -> tuple[list, list]:
    """(the left speaker's track, the right speaker's track): per frame the two largest faces, the left one by its
    centre; a frame with one face gives it to the side whose last face was nearer (before any, by the half of the
    picture it is in) and the other side holds; frames before a side's first face take that first face (none at
    all: the middle of that half of the picture)."""
    left, right, last_left, last_right = [], [], None, None
    for faces in frames_faces:
        faces = sorted(faces or [], key=lambda box: float(box[2]) * float(box[3]), reverse=True)[:2]
        boxes = [tuple(map(float, box[:4])) for box in faces]
        if len(boxes) == 2:
            last_left, last_right = sorted(boxes, key=lambda box: _centre(box)[0])
        elif len(boxes) == 1:
            box, x = boxes[0], _centre(boxes[0])[0]
            if last_left is not None and last_right is not None:
                to_left = abs(x - _centre(last_left)[0]) <= abs(x - _centre(last_right)[0])
            elif last_left is not None:   # Near the left speaker's last place: still him; well right of it: the other.
                to_left = x < _centre(last_left)[0] + TWO_FACE_GAP * width / 2
            elif last_right is not None:
                to_left = x < _centre(last_right)[0] - TWO_FACE_GAP * width / 2
            else:
                to_left = x < width / 2
            if to_left:
                last_left = box
            else:
                last_right = box
        left.append(last_left)
        right.append(last_right)
    defaults = ((width / 4 - width / 12, height / 3, width / 6, height / 3),
                (3 * width / 4 - width / 12, height / 3, width / 6, height / 3))
    result = []
    for track, default in zip((left, right), defaults):
        first = next((box for box in track if box is not None), default)
        result.append([box if box is not None else first for box in track])
    return result[0], result[1]


def frame_changes(frames) -> list[tuple[float, float, float] | None]:
    """Per frame (grey pictures of one size, as numpy arrays) where the picture changed from the frame before:
    (centre x, centre y, changed share) in the frames' pixels; (nan, nan, share) when the whole picture moved (a
    scroll or a new shot: more than MAX_CHANGE_SHARE changed); None when nothing changed (and for the first)."""
    import numpy as np
    result, previous = [], None
    for frame in frames:
        current = np.asarray(frame, dtype=np.int16)
        if current.ndim == 3:
            current = current.mean(axis=2).astype(np.int16)
        if previous is None or previous.shape != current.shape:
            result.append(None)
        else:
            changed = np.abs(current - previous) > CHANGE_LEVEL
            share = float(changed.mean())
            if share <= 0:
                result.append(None)
            elif share > MAX_CHANGE_SHARE:
                result.append((math.nan, math.nan, share))
            else:
                ys, xs = np.nonzero(changed)
                result.append((float(xs.mean()), float(ys.mean()), share))
        previous = current
    return result


def change_track(changes, width: float, height: float, *, scale_x: float = 1.0,
                 scale_y: float = 1.0) -> list[tuple[float, float, float, float]]:
    """The cursor-follow: a box of FOLLOW_BOX_SHARE of the picture around the latest small change (frame_changes,
    in frame pixels; ``scale_x`` / ``scale_y`` turn them into source pixels), held while nothing (or everything)
    changes; the picture's middle before the first change."""
    box_w, box_h = width * FOLLOW_BOX_SHARE, height * FOLLOW_BOX_SHARE
    centre, track = None, []
    for change in changes:
        if change is not None and not math.isnan(change[0]):
            centre = (change[0] * scale_x, change[1] * scale_y)
        x, y = centre if centre is not None else (width / 2, height / 2)
        track.append((x - box_w / 2, y - box_h / 2, box_w, box_h))
    return track


def choose_mode(frames_faces, shares, width: float) -> str:
    """Auto: "two speakers" when faces show on at least FACE_FRAME_SHARE of the frames and two side by side on at
    least TWO_FACE_SHARE of those; "speaker" when one does; else "screen recording" when the picture is mostly
    still (the typical frame changes less than SCREEN_STILL_SHARE) and small parts change (on at least
    SCREEN_ACTIVE_SHARE of the frames); else "speaker" if any face showed, "fixed" (the picture's middle) if none.
    ``frames_faces``: the faces per frame ([] without the face model); ``shares``: the changed share per frame."""
    frames_faces = list(frames_faces or [])
    with_face = [faces for faces in frames_faces if faces]
    if frames_faces and len(with_face) >= FACE_FRAME_SHARE * len(frames_faces):
        pairs = sum(1 for faces in with_face if _two_apart(faces, width))
        return "two speakers" if pairs >= TWO_FACE_SHARE * len(with_face) else "speaker"
    shares = [float(share) for share in shares or []]
    if shares:
        typical = sorted(shares)[len(shares) // 2]
        active = sum(1 for share in shares if 0 < share <= MAX_CHANGE_SHARE)
        if typical < SCREEN_STILL_SHARE and active >= SCREEN_ACTIVE_SHARE * len(shares):
            return "screen recording"
    return "speaker" if with_face else "fixed"


def shot_frames(path, *, in_ms: int, duration_ms: int, fps, shots=None, cancel_event=None) -> list[int]:
    """The frame indices of a range (from in_ms at fps) where a new shot starts: planner.scene_changes of the file
    (``shots``: source ms instead, tests); [] when the shots cannot be found (the framing then simply glides)."""
    if shots is None:
        import planner
        try:
            shots = planner.scene_changes(path, cancel_event, limit=None)
        except engine.RenderCancelled:
            raise
        except Exception:  # noqa: BLE001 - no shot changes known is not an error
            shots = []
    rate = _rate(fps)
    return sorted({round((int(ms) - in_ms) * rate / 1000) for ms in shots if in_ms < int(ms) < in_ms + duration_ms}
                  - {0})


def _frames(path, *, in_ms: int, duration_ms: int, fps, width: int = WORKING_WIDTH, cancel_event=None):
    """(the source, (frame width, frame height), a generator of BGR frames at the sequence rate) of a range, read
    from FFmpeg at the working width - the same reading as detect_faces."""
    import numpy as np
    source = engine.probe_media(path)
    if not source.has_video or source.width <= 0:
        raise engine.MediaError("Reframe a video clip.")
    scale = min(1.0, width / source.width)
    frame_w = max(2, int(round(source.width * scale)) // 2 * 2)
    frame_h = max(2, int(round(source.height * scale)) // 2 * 2)
    ffmpeg, _ffprobe = engine.discover_tools()
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", engine._seconds(in_ms),
               "-t", engine._seconds(duration_ms), "-i", str(path), "-an",
               "-vf", f"fps={fps},scale={frame_w}:{frame_h},format=bgr24", "-f", "rawvideo", "pipe:1"]
    frame_bytes = frame_w * frame_h * 3

    def read():
        process = proc_guard.popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, **engine._process_options())
        try:
            while True:
                engine._check_cancel(cancel_event)
                data = process.stdout.read(frame_bytes)
                if len(data) < frame_bytes:
                    break
                yield np.frombuffer(data, dtype=np.uint8).reshape(frame_h, frame_w, 3)
            process.wait(timeout=30)
        finally:
            if process.poll() is None:
                process.kill()
            for stream in (process.stdout, process.stderr):
                if stream is not None:
                    stream.close()
    return source, (frame_w, frame_h), read()


def reframe_track(path, *, mode: str, in_ms: int, duration_ms: int, fps, model=None, region=None,
                  detector_factory=None, shots=None, reset_at_shots: bool = True, cancel_event=None,
                  progress=None) -> ReframeTrack:
    """Follow what ``mode`` says through a clip's range (see REFRAME_MODES): "subject" tracks ``region`` (source
    pixels), "speaker" the largest face (detect_faces), "two speakers" the left and right faces, "screen recording"
    what changes, "auto" chooses from the same pass (faces when the face model is there, the changed share of
    every frame). The shot changes come from planner.scene_changes (``shots``: source ms, tests) unless
    ``reset_at_shots`` is off. Raises MediaError when a mode cannot run here."""
    if mode not in REFRAME_MODES:
        raise ValueError(f"Reframe follows one of: {', '.join(REFRAME_MODES)}.")
    if not available():
        raise engine.MediaError("Reframe modes need the OpenCV add-on (opencv-python-headless and numpy).")
    rate = _rate(fps)
    expected = max(1, math.ceil(duration_ms * rate / 1000))
    chosen = mode == "auto"
    if mode == "subject":
        if region is None:
            raise ValueError("Mark the subject with a Rectangle / Ellipse Mask first.")
        tracks = [track_region(path, in_ms=in_ms, duration_ms=duration_ms, fps=fps, region=region,
                               cancel_event=cancel_event, progress=progress)]
    elif mode == "speaker":
        tracks = [detect_faces(path, in_ms=in_ms, duration_ms=duration_ms, fps=fps, model=model,
                               cancel_event=cancel_event, progress=progress, detector_factory=detector_factory)]
    else:
        with_faces = detector_factory is not None or (model is not None and Path(str(model)).is_file())
        if mode == "two speakers" and not with_faces:
            raise engine.MediaError("Two speakers need the face model; download it from the Reframe dialog.")
        source, (frame_w, frame_h), frames = _frames(path, in_ms=in_ms, duration_ms=duration_ms, fps=fps,
                                                     cancel_event=cancel_event)
        sx, sy = source.width / frame_w, source.height / frame_h
        detector = None
        if with_faces and mode in ("two speakers", "auto"):
            if detector_factory is not None:
                detector = detector_factory(str(model or ""), (frame_w, frame_h))
            else:
                import onnx_runtime
                detector = onnx_runtime.face_detector(model, (frame_w, frame_h), FACE_SCORE, 0.3, 5000)
        frames_faces, seen = [], [0]

        def looked_at():
            """The frames once, the faces found on the way; the green channel stands in for the brightness."""
            for index, frame in enumerate(frames):
                if detector is not None:
                    _count, rows = detector.detect(frame)
                    frames_faces.append([(float(row[0]) * sx, float(row[1]) * sy, float(row[2]) * sx,
                                          float(row[3]) * sy) for row in ([] if rows is None else rows)])
                seen[0] = index + 1
                if progress and index % 5 == 4:
                    progress(min(90, (index + 1) * 90 // expected))
                yield frame[:, :, 1]
        if mode in ("screen recording", "auto"):
            changes = frame_changes(looked_at())  # Only the frame before is kept, never the whole clip.
        else:
            changes = []
            for _frame in looked_at():
                pass
        count = seen[0]
        if not count:
            raise engine.MediaError("No frames could be read for the reframe.")
        if mode == "auto":
            mode = choose_mode(frames_faces, [0.0 if item is None else item[2] for item in changes], source.width)
        if mode == "two speakers":
            tracks = list(speaker_pair(frames_faces, source.width, source.height))
        elif mode == "speaker":
            tracks = [largest_face_track(frames_faces, source.width, source.height)]
        elif mode == "screen recording":
            tracks = [change_track(changes, source.width, source.height, scale_x=sx, scale_y=sy)]
        else:
            tracks = [[(0.0, 0.0, float(source.width), float(source.height))] * count]
    cuts = (shot_frames(path, in_ms=in_ms, duration_ms=duration_ms, fps=fps, shots=shots, cancel_event=cancel_event)
            if reset_at_shots else [])
    if progress:
        progress(100)
    return ReframeTrack(mode, tracks, cuts, chosen)
