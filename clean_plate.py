"""Remove Object / Clean Plate: the masked object disappears and the background shows through (plan v2 Phase C,
"Remove Object / Clean Plate"; docs/research/clean-plate.md).

No model, so it works today on this PC:
- The mask is the clip's object mask (object_mask.py; stored like a person mask: Clip.subject_mask and one grey PNG
  per frame). It is grown a little (the object's fringe goes too) and feathered at the edge.
- For every frame, each masked pixel is filled from the SAME place in other frames where the mask is empty: the
  median of those samples over a window of frames around it (a temporal clean plate). For a moving camera every
  sample frame is first aligned to the current one with an OpenCV feature homography (ORB corners outside the masks,
  RANSAC), as tracking.py does for planes; a pair whose homography is near identity is used as is.
- Where no frame of the window shows the background, MI-GAN (MIT, when it is installed with its checksum) fills it,
  else OpenCV inpaint (Telea) smooths it in from the edges. The report says how much was invented this way, how,
  and at which times, in plain words.
- Render-and-replace: a new file next to the source media (x264 CRF 14 + the original sound); the clip switches to
  it in one undo (command clip.remove_object); the original file is only read and stays in the Media Bin.
- A still (a picture clip): MI-GAN over a box when it is installed, else OpenCV inpaint. The model is a
  download-on-request flow that refuses until the source and SHA-256 are recorded in INPAINT_MODELS (MI-GAN is;
  LaMa is not). Nothing is ever fetched without the owner pressing a button, and nothing is fetched in tests.

Islamic rule (docs/research/deep-2026-11-13/03-ai-generation.md): this module never generates people or places; it
only continues the background that the footage itself shows (or smooths it in).
"""

from __future__ import annotations

import logging
from collections import deque
from copy import deepcopy
from fractions import Fraction
import math
import os
from pathlib import Path
import shutil
import subprocess
import uuid
import typing
import warnings

from checksums import file_sha256
import media_engine as engine
import proc_guard
import subject_isolation

if typing.TYPE_CHECKING:  # pragma: no cover
    from project import Source

MASK_THRESHOLD = 0.1      # A mask value above this counts as the object.
GROW_SHARE = 0.006        # The mask grows by this share of the picture's longest side (at least 2 px): the fringe.
FEATHER_SHARE = 0.006     # The soft edge, the same share (at least 2 px).
WINDOW_S = 2.0            # Samples come from this many seconds before and after the frame ...
MAX_SAMPLES = 20          # ... at most this many sample frames (every few frames), so memory stays small.
FEATURE_SIDE = 640        # ORB features are found on the frame shrunk to this longest side.
IDENTITY_PX = 0.75        # A homography moving the box's corners less than this is treated as no camera move.
STILL_DIFF = 4.0          # Without features: frames this close (mean grey difference) count as a still camera.
CHECK_SHARE = 0.02        # A frame where more than this share of the mask was invented is named in the report.
CAMERAS = ("auto", "static", "moving")
EFFECTS_USING_MASK = ("blur_object", "recolour_object", "subject")


def available() -> bool:
    try:
        import cv2  # noqa: F401
        import numpy  # noqa: F401
    except ImportError:
        return False
    return True


def _need_opencv():
    try:
        import cv2
        import numpy as np
    except ImportError as error:
        raise engine.MediaError("Remove Object needs the OpenCV add-on (opencv-python-headless and numpy).") from error
    return cv2, np


# ----------------------------------------------------------------------------- the masks
def _sizes(width: int, height: int) -> tuple[int, int]:
    longest = max(width, height)
    return max(2, round(longest * GROW_SHARE)), max(2, round(longest * FEATHER_SHARE))


def _disc(cv2, radius: int):
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1, 2 * radius + 1))


def regions(mask, *, grow: int, feather: int):
    """(fill region bool, alpha float32 0..1) for a soft mask at frame size: the region is the object grown by
    ``grow + feather`` px; alpha is 1 over the object grown by ``grow`` and falls to 0 at the region's edge."""
    cv2, np = _need_opencv()
    binary = (np.asarray(mask, dtype=np.float32) > MASK_THRESHOLD).astype(np.uint8)
    if not binary.any():
        empty = np.zeros(binary.shape, bool)
        return empty, empty.astype(np.float32)
    core = cv2.dilate(binary, _disc(cv2, grow))
    region = cv2.dilate(binary, _disc(cv2, grow + feather)).astype(bool)
    sigma = max(0.5, feather / 2.5)
    alpha = cv2.GaussianBlur(core.astype(np.float32), (0, 0), sigma)
    # 1 over the object itself; it falls off across the grown band and the feather; nothing outside the region.
    alpha[binary.astype(bool)] = 1.0
    alpha[~region] = 0.0
    return region, np.clip(alpha, 0.0, 1.0)


# ----------------------------------------------------------------------------- alignment (a moving camera)
class _Features:
    """ORB features of one frame outside its object (found on the frame shrunk to FEATURE_SIDE)."""

    def __init__(self, cv2, np, frame, region):
        height, width = frame.shape[:2]
        self.scale = min(1.0, FEATURE_SIDE / max(width, height))
        size = (max(1, round(width * self.scale)), max(1, round(height * self.scale)))
        grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        self.small = cv2.resize(grey, size, interpolation=cv2.INTER_AREA) if self.scale < 1 else grey
        keep = np.full(self.small.shape, 255, np.uint8)
        if region is not None and region.any():
            shrunk = cv2.resize(region.astype(np.uint8), size, interpolation=cv2.INTER_NEAREST)
            keep[cv2.dilate(shrunk, np.ones((5, 5), np.uint8)) > 0] = 0
        self.keep = keep
        orb = cv2.ORB_create(nfeatures=1500, fastThreshold=7)
        self.points, self.descriptors = orb.detectAndCompute(self.small, keep)


def homography(cv2, np, sample: _Features, current: _Features):
    """The 3x3 homography taking ``sample``'s full-size pixels to ``current``'s, or None when too few features
    match (a flat wall)."""
    if sample.descriptors is None or current.descriptors is None or len(sample.points) < 12 \
            or len(current.points) < 12:
        return None
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
    pairs = matcher.knnMatch(sample.descriptors, current.descriptors, k=2)
    good = [first for first, *rest in (pair for pair in pairs if pair)
            if not rest or first.distance < 0.8 * rest[0].distance]
    if len(good) < 12:
        return None
    origin = np.float32([sample.points[m.queryIdx].pt for m in good]) / sample.scale
    target = np.float32([current.points[m.trainIdx].pt for m in good]) / current.scale
    found, inliers = cv2.findHomography(origin, target, cv2.RANSAC, 2.0)
    if found is None or inliers is None or int(inliers.sum()) < 10:
        return None
    return found


def _corner_move(np, matrix, box) -> float:
    x0, y0, x1, y1 = box
    corners = np.float32([[x0, y0, 1], [x1, y0, 1], [x0, y1, 1], [x1, y1, 1]]).T
    moved = matrix @ corners
    moved = moved[:2] / moved[2:]
    return float(np.abs(moved - corners[:2]).max())


def _alike(cv2, np, sample: _Features, current: _Features) -> bool:
    """No features to match: do the two frames look the same outside their objects (a still camera)?"""
    keep = (sample.keep > 0) & (current.keep > 0)
    if keep.sum() < 50:
        return False
    difference = np.abs(sample.small.astype(np.int16) - current.small.astype(np.int16))
    return float(difference[keep].mean()) <= STILL_DIFF


# ----------------------------------------------------------------------------- one frame
def fill_frame(frame, mask, samples, *, camera: str = "auto", grow: int | None = None, feather: int | None = None,
               features=None, inpainter=None):
    """Remove the masked object from one BGR frame. ``mask``: soft 0..1 (frame size). ``samples``: [(BGR frame,
    soft mask, _Features or None)] of other frames of the shot. Returns (cleaned frame, invented pixels, masked
    pixels): ``invented`` counts the region pixels no sample showed, which ``inpainter`` (MI-GAN, when given)
    filled, or OpenCV inpaint (Telea) smoothed in."""
    cv2, np = _need_opencv()
    if camera not in CAMERAS:
        raise ValueError("The camera is auto, static or moving.")
    height, width = frame.shape[:2]
    default_grow, default_feather = _sizes(width, height)
    grow = default_grow if grow is None else int(grow)
    feather = default_feather if feather is None else int(feather)
    region, alpha = regions(mask, grow=grow, feather=feather)
    if not region.any():
        return frame.copy(), 0, 0
    ys, xs = np.nonzero(region)
    y0, y1, x0, x1 = int(ys.min()), int(ys.max()) + 1, int(xs.min()), int(xs.max()) + 1
    box_region = region[y0:y1, x0:x1]
    count = int(box_region.sum())
    stack = []
    current = features
    if camera != "static" and current is None:
        current = _Features(cv2, np, frame, region)
    shift = np.array([[1, 0, -x0], [0, 1, -y0], [0, 0, 1]], dtype=np.float64)
    for sample_frame, sample_mask, sample_features in samples:
        sample_region, _alpha = regions(sample_mask, grow=grow, feather=feather)
        matrix = None
        if camera != "static":
            if sample_features is None:
                sample_features = _Features(cv2, np, sample_frame, sample_region)
            matrix = homography(cv2, np, sample_features, current)
            if matrix is None:
                if camera == "moving" or not _alike(cv2, np, sample_features, current):
                    continue   # It cannot be lined up: better no sample than a wrong one.
            elif camera == "auto" and _corner_move(np, matrix, (x0, y0, x1, y1)) < IDENTITY_PX:
                matrix = None
        if matrix is None:
            pixels = sample_frame[y0:y1, x0:x1]
            valid = ~sample_region[y0:y1, x0:x1]
        else:
            warp = shift @ matrix
            size = (x1 - x0, y1 - y0)
            pixels = cv2.warpPerspective(sample_frame, warp, size, flags=cv2.INTER_LINEAR,
                                         borderMode=cv2.BORDER_CONSTANT)
            inside = cv2.warpPerspective(np.full(sample_frame.shape[:2], 255, np.uint8), warp, size,
                                         flags=cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
            covered = cv2.warpPerspective(sample_region.astype(np.uint8) * 255, warp, size,
                                          flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=255)
            valid = (inside == 255) & (covered == 0)
        values = pixels[box_region].astype(np.float32)
        values[~valid[box_region]] = np.nan
        stack.append(values)
    result = frame.copy()
    filled = frame[y0:y1, x0:x1].astype(np.float32).copy()
    missing = np.ones(count, bool)
    if stack:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)   # All-NaN columns: the pixels nothing showed.
            median = np.nanmedian(np.stack(stack), axis=0)
        missing = np.isnan(median[:, 0])
        values = filled[box_region]
        values[~missing] = median[~missing]
        filled[box_region] = values
    invented = int(missing.sum())
    if invented:
        hole = np.zeros(box_region.shape, np.uint8)
        hole_ys, hole_xs = np.nonzero(box_region)
        hole[hole_ys[missing], hole_xs[missing]] = 255
        margin = 2 * (grow + feather) + 6
        a0, a1, b0, b1 = max(0, y0 - margin), min(height, y1 + margin), max(0, x0 - margin), min(width, x1 + margin)
        canvas = result[a0:a1, b0:b1].copy()
        canvas[y0 - a0:y1 - a0, x0 - b0:x1 - b0] = np.clip(filled + 0.5, 0, 255).astype(np.uint8)
        hole_canvas = np.zeros(canvas.shape[:2], np.uint8)
        hole_canvas[y0 - a0:y1 - a0, x0 - b0:x1 - b0] = hole
        painted = None
        if inpainter is not None:
            # The model sees the whole frame (it crops around the hole itself) with what the samples showed in place.
            whole = result.copy()
            whole[a0:a1, b0:b1] = canvas
            whole_hole = np.zeros(whole.shape[:2], bool)
            whole_hole[a0:a1, b0:b1] = hole_canvas > 0
            done = _model_fill(inpainter, whole, whole_hole)
            painted = done[a0:a1, b0:b1] if done is not None else None
        if painted is None:
            painted = cv2.inpaint(canvas, hole_canvas, max(3, grow + feather), cv2.INPAINT_TELEA)
        filled = painted[y0 - a0:y1 - a0, x0 - b0:x1 - b0].astype(np.float32)
    weight = alpha[y0:y1, x0:x1, None]
    original = frame[y0:y1, x0:x1].astype(np.float32)
    result[y0:y1, x0:x1] = np.clip(original * (1 - weight) + filled * weight + 0.5, 0, 255).astype(np.uint8)
    return result, invented, count


# ----------------------------------------------------------------------------- the clip
def _reader(path, in_ms: int, duration_ms: int, rate, width: int, height: int, cancel_event=None):
    """(index, BGR frame) of a source range at ``rate``, full size."""
    import numpy as np
    ffmpeg, _ffprobe = engine.discover_tools()
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", engine._seconds(int(in_ms)),
               "-t", engine._seconds(int(duration_ms)), "-i", str(path), "-an",
               "-vf", f"fps={rate},scale={width}:{height},format=bgr24", "-f", "rawvideo", "pipe:1"]
    size = width * height * 3
    process = proc_guard.popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               **engine._process_options())
    index = 0
    try:
        while True:
            engine._check_cancel(cancel_event)
            data = process.stdout.read(size)
            if len(data) < size:
                break
            yield index, np.frombuffer(data, dtype=np.uint8).reshape((height, width, 3)).copy()
            index += 1
    finally:
        if process.poll() is None:
            process.kill()
        process.stdout.close()
        process.wait()


def _mask_loader(record: dict, clip_in_ms: int, rate: Fraction, width: int, height: int):
    """index -> the clip frame's soft mask (0..1, frame size) from the record's PNGs."""
    cv2, np = _need_opencv()
    frames = subject_isolation.mask_frames(record)
    if not frames:
        raise engine.MediaError("The object mask of this clip is missing. Select the clip and run "
                                "Picture and Motion > Mask an Object again.")
    folder = subject_isolation.mask_folder(record["key"])
    mask_rate = Fraction(record["rate"])
    offset = Fraction(int(clip_in_ms) - int(record["in_ms"]))

    def load(index: int):
        ms = offset + Fraction(index * 1000) / rate
        number = max(0, min(frames - 1, math.floor(ms * mask_rate / 1000 + Fraction(1, 2))))
        picture = cv2.imread(str(folder / f"f{number:06d}.png"), cv2.IMREAD_GRAYSCALE)
        if picture is None:
            return np.zeros((height, width), np.float32)
        if picture.shape != (height, width):
            picture = cv2.resize(picture, (width, height), interpolation=cv2.INTER_LINEAR)
        return picture.astype(np.float32) / 255.0
    return load


def time_text(ms: float) -> str:
    seconds = max(0, int(ms // 1000))
    return f"{seconds // 60}:{seconds % 60:02d}"


def report_text(invented_share: float, check_ms: list, method: str = "") -> str:
    """The report in plain words; ``method`` "migan" when the inpainting model filled what no frame showed."""
    percent = round(invented_share * 100)
    how = "by the inpainting model (MI-GAN)" if method == "migan" else "by smoothing"
    if not check_ms:
        if percent < 1:
            return "The object was removed with the background from other frames; nothing had to be invented."
        return (f"{percent} % of the masked area had to be invented {how}, spread thinly; "
                "play the clip to check it.")
    times = ", ".join(time_text(ms) for ms in check_ms[:8]) + (" ..." if len(check_ms) > 8 else "")
    return f"{max(1, percent)} % of the masked area had to be invented {how} - check those frames ({times})."


def _stem(path) -> str:
    return "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in Path(path).stem)[:60] or "clip"


def remove_object_media(project, clip_id: str, folder=None, *, record: dict | None = None, camera: str = "auto",
                        cancel_event=None, progress=None, inpainter="auto") -> dict:
    """Render the clip's range with its masked object removed, as a NEW file in ``folder`` (the source's own folder
    when None). ``record``: the mask (the clip's subject_mask when None). What no frame shows is filled by MI-GAN
    when it is installed (``inpainter`` "auto": model_inpainter(); a ModelInpainter; None: never), else smoothed in
    by OpenCV inpaint. Returns the report: {"path", "frames", "masked_frames", "invented_share", "check_ms",
    "method", "text"}. The source file is only read."""
    cv2, np = _need_opencv()
    if inpainter == "auto":
        inpainter = model_inpainter()
    if camera not in CAMERAS:
        raise ValueError("The camera is auto, static or moving.")
    clip = project.clip(clip_id)
    source = project.source(clip.source_id)
    if clip.is_group or source.media_type != "Video" or not source.has_video or not source.path:
        raise ValueError("Select a video clip to remove an object from.")
    if getattr(clip, "speed", 1.0) != 1.0:
        raise ValueError("Remove objects from clips at 100% speed (set the speed afterwards).")
    record = clip.subject_mask if record is None else record
    if not isinstance(record, dict) or not record.get("key"):
        raise ValueError("Mask the object first (Picture and Motion > Mask an Object...).")
    if not Path(source.path).is_file():
        raise ValueError(f"The clip's media file is missing: {source.path}")
    probed = engine.probe_media(source.path)
    width, height = int(probed.width or source.width), int(probed.height or source.height)
    width, height = width - width % 2, height - height % 2
    rate = subject_isolation.analysis_rate(project.fps, 1.0)
    try:
        load_mask = _mask_loader(record, clip.in_ms, rate, width, height)
    except engine.MediaError as error:
        raise ValueError(str(error)) from error
    expected = max(1, math.ceil(Fraction(clip.duration_ms) * rate / 1000))
    radius = max(1, round(WINDOW_S * float(rate)))
    step = max(1, math.ceil(2 * radius / MAX_SAMPLES))
    grow, feather = _sizes(width, height)
    folder = Path(source.path).parent if folder is None else Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    final = folder / f"{_stem(source.path)} object removed {uuid.uuid4().hex[:8]}.mp4"
    staging = folder / f".clean-plate-{uuid.uuid4().hex}"
    staging.mkdir()
    ffmpeg, _ffprobe = engine.discover_tools()
    sound = bool(source.has_audio)
    command = [ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
               "-s", f"{width}x{height}", "-r", str(rate), "-i", "pipe:0"]
    if sound:
        command += ["-ss", engine._seconds(clip.in_ms), "-t", engine._seconds(clip.duration_ms), "-i", source.path,
                    "-map", "0:v:0", "-map", "1:a:0?", "-c:a", "aac", "-b:a", "320k"]
    command += ["-t", engine._seconds(clip.duration_ms), "-c:v", "libx264", "-preset", "medium", "-crf", "14",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(staging / "out.mp4")]
    log = open(staging / "log.txt", "wb")
    writer = proc_guard.popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log,
                              **engine._process_options())
    ahead = _reader(source.path, clip.in_ms, clip.duration_ms, rate, width, height, cancel_event)
    samples: dict[int, tuple] = {}
    order: deque = deque()
    next_ahead = [0]
    exhausted = [False]
    masked_total = invented_total = masked_frames = 0
    check_ms = []

    def pull(until: int):
        """Read the sample frames up to index ``until`` from the second reader."""
        while not exhausted[0] and next_ahead[0] <= until:
            try:
                index, picture = next(ahead)
            except StopIteration:
                exhausted[0] = True
                return
            next_ahead[0] = index + 1
            if index % step == 0:
                sample_mask = load_mask(index)
                features = None
                if camera != "static":
                    sample_region, _alpha = regions(sample_mask, grow=grow, feather=feather)
                    features = _Features(cv2, np, picture, sample_region)
                samples[index] = (picture, sample_mask, features)
                order.append(index)

    written = 0
    try:
        for index, frame in _reader(source.path, clip.in_ms, clip.duration_ms, rate, width, height, cancel_event):
            pull(index + radius)
            while order and order[0] < index - radius:
                samples.pop(order.popleft(), None)
            mask = load_mask(index)
            if (mask > MASK_THRESHOLD).any():
                window = [samples[item] for item in order if item != index]
                cleaned, invented, count = fill_frame(frame, mask, window, camera=camera, grow=grow, feather=feather,
                                                      inpainter=inpainter)
                masked_frames += 1
                masked_total += count
                invented_total += invented
                if count and invented / count > CHECK_SHARE:
                    check_ms.append(int(Fraction(index * 1000) / rate))
            else:
                cleaned = frame
            try:
                writer.stdin.write(cleaned.tobytes())
            except OSError as error:
                raise engine.MediaError("Writing the new video failed: "
                                        + (staging / "log.txt").read_text("utf-8", "replace")[-300:]) from error
            written += 1
            if progress:
                progress(min(97, written * 100 // expected))
        writer.stdin.close()
        if writer.wait(timeout=7200) != 0:
            raise engine.MediaError("Writing the new video failed: "
                                    + (staging / "log.txt").read_text("utf-8", "replace")[-300:])
        if not written:
            raise engine.MediaError("No frames could be read from the clip.")
        engine._check_cancel(cancel_event)
        os.rename(staging / "out.mp4", final)   # Unique name: never replaces an existing file.
    finally:
        ahead.close()
        if writer.poll() is None:
            try:
                writer.stdin.close()
            except OSError:
                pass
            writer.kill()
            writer.wait()
        log.close()
        shutil.rmtree(staging, ignore_errors=True)
    if progress:
        progress(100)
    share = invented_total / masked_total if masked_total else 0.0
    method = "migan" if inpainter is not None and invented_total and inpainter.used else "smoothing"
    return {"path": final, "frames": written, "masked_frames": masked_frames, "invented_share": round(share, 4),
            "check_ms": check_ms, "method": method, "text": report_text(share, check_ms, method)}


# ----------------------------------------------------------------------------- a still
# Download-on-request only. Each entry: the file, its URL, licence, size and SHA-256. An empty SHA-256 means it is
# not recorded yet: the model is never used or fetched (docs/research/clean-plate.md says how to record it).
# MI-GAN was recorded on 14 November 2026: the authors' pre-converted MI-GAN-512-Places2 ONNX pipeline (uint8 image
# and mask in, uint8 picture out; the code and the weights are MIT: LICENSE and LICENSE-WEIGHTS), the file the
# MI-GAN README links, pinned to a revision of its Hugging Face repository. LaMa stays unrecorded (about 200 MB).
_MIGAN_REVISION = "406830d0fa60666da0071c342ad2fbc8f30c5c64"
INPAINT_MODELS = {
    "lama": {"file": "big-lama.onnx", "url": "", "licence": "Apache-2.0", "size": 0, "sha256": ""},
    "migan": {"file": "migan_512.onnx",
              "url": f"https://huggingface.co/andraniksargsyan/migan/resolve/{_MIGAN_REVISION}/migan_pipeline_v2.onnx",
              "licence": "MIT", "size": 28_079_181,
              "sha256": "6f1f3530a1a2324b19752018ce756088b07973cda8d7d890034ace5c8a48c40b"},
}


def model_path(data_dir, name: str = "lama") -> Path:
    return Path(data_dir) / "models" / "inpaint" / INPAINT_MODELS[name]["file"]


def model_status(data_dir, name: str = "lama") -> str:
    """"ready" (here and matching its recorded SHA-256), "missing", "unrecorded" (no SHA-256 recorded: never used)
    or "mismatch" (a file whose checksum differs: never used)."""
    if name not in INPAINT_MODELS:
        raise ValueError(f"Unknown inpainting model: {name}.")
    entry = INPAINT_MODELS[name]
    if len(entry["sha256"]) != 64:
        return "unrecorded"
    path = model_path(data_dir, name)
    if not path.is_file():
        return "missing"
    return "ready" if file_sha256(path) == entry["sha256"] else "mismatch"


def load_model(data_dir, name: str = "lama") -> Path:
    status = model_status(data_dir, name)
    if status == "unrecorded":
        raise engine.MediaError("The inpainting model's checksum is not recorded yet, so Cutroom does not use or "
                                "fetch it (docs/research/clean-plate.md says how). Stills use OpenCV inpaint.")
    if status == "missing":
        raise engine.MediaError(f"The inpainting model is not on this PC ({model_path(data_dir, name)}).")
    if status == "mismatch":
        raise engine.MediaError("The inpainting model on this PC does not match its recorded checksum, so it is "
                                "not used. Remove it and download it again.")
    return model_path(data_dir, name)


def download_model(data_dir, name: str = "lama", *, cancel_event=None, progress=None) -> Path:
    """Fetch an inpainting model when the owner asks - refused until its URL and SHA-256 are recorded."""
    entry = INPAINT_MODELS.get(name)
    if entry is None:
        raise ValueError(f"Unknown inpainting model: {name}.")
    if len(entry["sha256"]) != 64 or not entry["url"]:
        raise engine.MediaError("The inpainting model's source and checksum are not recorded yet, so Cutroom does "
                                "not fetch it (docs/research/clean-plate.md says how to add them).")
    return subject_isolation._download(entry["url"], model_path(data_dir, name), entry["sha256"], "inpainting model",
                                       cancel_event=cancel_event, progress=progress)


INPAINT_MODEL = "migan"   # The inpainting model with a runner.
REUSE_DIFF = 2.0          # A frame this close (mean levels around the hole) to the last one reuses its fill.


class ModelInpainter:
    """MI-GAN's pipeline through ONNX Runtime (or anything with the same run): ``image`` [1, 3, H, W] uint8 RGB and
    ``mask`` [1, 1, H, W] uint8 (255 = keep, 0 = fill) in, ``result`` [1, 3, H, W] uint8 RGB out; the pipeline
    crops around the hole, works at 512 px and blends back by itself. Called with a BGR picture and a hole (True =
    fill); returns the BGR picture, or None when the model's answer cannot be used. ``used``: whether any call
    gave a picture. A video frame with the same hole as the last one and the same picture around it (at most
    REUSE_DIFF levels apart: a still camera, an object that does not move) gets the last fill again: no second model
    call (seconds each on a laptop) and no flicker between frames; ``reused`` counts those."""

    name = INPAINT_MODEL

    def __init__(self, session):
        self.session = session
        self.used = False
        self.reused = 0
        self._last = None   # (hole, picture, filled picture) of the last model call

    def _same_as_last(self, np, image, hole) -> bool:
        if self._last is None:
            return False
        last_hole, last_image, _filled = self._last
        if last_hole.shape != hole.shape or not np.array_equal(last_hole, hole):
            return False
        ys, xs = np.nonzero(hole)
        if not len(ys):
            return False
        margin = max(8, (ys.max() - ys.min() + xs.max() - xs.min()) // 4)
        y0, y1 = max(0, ys.min() - margin), ys.max() + margin + 1
        x0, x1 = max(0, xs.min() - margin), xs.max() + margin + 1
        around = ~hole[y0:y1, x0:x1]
        difference = np.abs(image[y0:y1, x0:x1].astype(np.int16) - last_image[y0:y1, x0:x1].astype(np.int16))
        return bool(around.any()) and float(difference[around].mean()) <= REUSE_DIFF

    def __call__(self, image, hole):
        cv2, np = _need_opencv()
        image = np.ascontiguousarray(image[:, :, :3])
        hole = np.asarray(hole, bool)
        if self._same_as_last(np, image, hole):
            self.reused += 1
            out = image.copy()
            out[hole] = self._last[2][hole]
            return out
        rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB).transpose(2, 0, 1)[None]
        keep = np.where(hole, 0, 255).astype(np.uint8)[None, None]
        result = np.asarray(self.session.run(None, {"image": np.ascontiguousarray(rgb), "mask": keep})[0])
        if result.shape != rgb.shape:
            return None
        self.used = True
        filled = cv2.cvtColor(np.ascontiguousarray(result[0].transpose(1, 2, 0).astype(np.uint8)), cv2.COLOR_RGB2BGR)
        self._last = (hole.copy(), image.copy(), filled)
        return filled


def _model_fill(inpainter, image, hole):
    """``image`` with ``hole`` filled by the model, or None (it failed or answered in another shape): the caller
    then smooths it in with OpenCV inpaint."""
    try:
        return inpainter(image, hole)
    except Exception as quiet_error:  # noqa: BLE001 - a model that fails on one picture: OpenCV inpaint does it
        logging.getLogger("cutroom").info('The fill model failed on a picture; OpenCV inpaint is used: %s', quiet_error)
        return None


def model_inpainter(folder=None):
    """A ModelInpainter when MI-GAN is in the data folder (``folder``, else object_mask.data_dir(): configure()'s
    or the open window's) with its recorded checksum and ONNX Runtime is here; None otherwise (OpenCV inpaint)."""
    import object_mask
    folder = object_mask.data_dir() if folder is None else Path(folder)
    if folder is None:
        return None
    session = object_mask.checked_session(model_path(folder, INPAINT_MODEL), INPAINT_MODELS[INPAINT_MODEL]["sha256"])
    return ModelInpainter(session) if session is not None else None


def box_mask(box, width: int, height: int):
    """A float mask (1 inside) of a box [x, y, w, h] given as fractions of the picture."""
    _cv2, np = _need_opencv()
    if not isinstance(box, (list, tuple)) or len(box) != 4 or any(
            isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in box):
        raise ValueError("The box is [x, y, w, h] as fractions of the picture (0..1).")
    x, y, w, h = (float(v) for v in box)
    if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 and 0 < h <= 1):
        raise ValueError("The box is [x, y, w, h] as fractions of the picture (0..1).")
    mask = np.zeros((height, width), np.float32)
    x0, y0 = int(x * width), int(y * height)
    x1, y1 = max(x0 + 1, min(width, math.ceil((x + w) * width))), max(y0 + 1, min(height, math.ceil((y + h) * height)))
    mask[y0:y1, x0:x1] = 1.0
    return mask


def inpaint_still(image, mask, inpainter=None):
    """The picture with the masked area filled by ``inpainter`` (MI-GAN) when given and it works, else smoothed in
    from around it (OpenCV inpaint, Telea); feathered edges either way."""
    cv2, np = _need_opencv()
    height, width = image.shape[:2]
    if mask.shape != (height, width):
        mask = cv2.resize(np.asarray(mask, np.float32), (width, height), interpolation=cv2.INTER_LINEAR)
    grow, feather = _sizes(width, height)
    region, alpha = regions(mask, grow=grow, feather=feather)
    if not region.any():
        return image.copy()
    painted = _model_fill(inpainter, image, region) if inpainter is not None else None
    if painted is None:
        painted = cv2.inpaint(image, region.astype(np.uint8) * 255, max(3, grow + feather), cv2.INPAINT_TELEA)
    weight = alpha[:, :, None]
    return np.clip(image.astype(np.float32) * (1 - weight) + painted.astype(np.float32) * weight + 0.5,
                   0, 255).astype(np.uint8)


def remove_object_image(path, folder=None, *, mask=None, box=None, use_model: str | None = None,
                        data_dir=None, inpainter="auto") -> dict:
    """A NEW picture file (PNG, in ``folder``; the picture's own folder when None) with the area of ``mask`` (a
    0..1 array, any size) or ``box`` ([x, y, w, h] fractions) removed: by MI-GAN when it is installed (``inpainter``
    "auto": model_inpainter(); a ModelInpainter; None: never), else by OpenCV inpaint. ``use_model`` ("migan"):
    insist on the model in ``data_dir`` - refused in plain words when it is missing, unrecorded or cannot run."""
    cv2, np = _need_opencv()
    if use_model is not None:
        if data_dir is None:
            raise ValueError("The model needs Cutroom's data folder.")
        load_model(data_dir, use_model)
        if use_model != INPAINT_MODEL:
            raise engine.MediaError(f"Cutroom has no runner for the {use_model} model; stills use MI-GAN or "
                                    "OpenCV inpaint.")
        inpainter = model_inpainter(data_dir)
        if inpainter is None:
            raise engine.MediaError("The inpainting model could not be started (ONNX Runtime is missing or the file "
                                    "is damaged); stills use OpenCV inpaint meanwhile.")
    elif inpainter == "auto":
        inpainter = model_inpainter()
    data = np.fromfile(str(path), dtype=np.uint8)
    image = cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None
    if image is None:
        raise ValueError(f"The picture could not be read: {path}")
    height, width = image.shape[:2]
    if mask is None:
        if box is None:
            raise ValueError("Give the area to remove: a mask or a box [x, y, w, h].")
        mask = box_mask(box, width, height)
    result = inpaint_still(image, np.asarray(mask, np.float32), inpainter)
    folder = Path(path).parent if folder is None else Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    final = folder / f"{_stem(path)} object removed {uuid.uuid4().hex[:8]}.png"
    ok, encoded = cv2.imencode(".png", result)
    if not ok:
        raise engine.MediaError("The new picture could not be written.")
    part = final.with_name(final.name + ".part")
    encoded.tofile(str(part))
    os.replace(part, final)
    if inpainter is not None and inpainter.used:
        return {"path": final, "frames": 1, "masked_frames": 1, "invented_share": 1.0, "check_ms": [],
                "method": "migan", "text": "The area was filled by the inpainting model (MI-GAN); check the picture."}
    return {"path": final, "frames": 1, "masked_frames": 1, "invented_share": 1.0, "check_ms": [],
            "method": "smoothing",
            "text": "The area was smoothed in from around it (OpenCV inpaint); check the picture."}


# ----------------------------------------------------------------------------- the editor command
def remove_object(self, clip_id: str, new_source: Source | None = None, box: list | None = None,
                  camera: str = "auto") -> str:
    """Remove the masked object from a clip by render-and-replace. A video clip uses its object mask (Picture and
    Motion > Mask an Object; command mask.object); a picture clip takes ``box`` [x, y, w, h] (fractions of the
    picture). ``new_source``: media already rendered (Picture and Motion > Remove Masked Object renders it in the
    background); without it the new file is rendered now, next to the source media. The clip switches to the new
    media; its mask and the effects that used it are switched off; the original stays in the Media Bin. One undo.
    Returns the new source's id."""
    from project import new_id
    clip = self.project.clip(clip_id)
    source = self.project.source(clip.source_id)
    if clip.is_group or source.media_type not in ("Video", "Image") or not source.has_video:
        raise ValueError("Remove an object from a video or picture clip.")
    still = source.media_type == "Image"
    if not still:
        if getattr(clip, "speed", 1.0) != 1.0:
            raise ValueError("Remove objects from clips at 100% speed (set the speed afterwards).")
        if not clip.subject_mask:
            raise ValueError("Mask the object first (Picture and Motion > Mask an Object...).")
    if new_source is None:
        try:
            if still:
                if box is None:
                    raise ValueError("Give the box [x, y, w, h] of what to remove from the picture.")
                made = remove_object_image(source.path, box=box)
            else:
                made = remove_object_media(self.project, clip_id, camera=camera)
            new_source = engine.probe_media(made["path"])
        except engine.MediaError as error:
            raise ValueError(str(error)) from error
    if new_source.media_type != source.media_type:
        raise ValueError("The new media must be the same kind as the clip's (video or picture).")

    def change(project) -> str:
        target = project.clip(clip_id)
        self._unlocked(project, target.track_id, target)
        if not still and new_source.duration_ms + 50 < target.duration_ms:
            raise ValueError("The new media is shorter than the clip.")
        added = deepcopy(new_source)
        if any(item.id == added.id for item in project.sources):
            added.id = new_id()
        project.sources.append(added)
        target.source_id = added.id
        if not still:
            target.in_ms = 0
            target.duration_ms = min(target.duration_ms, added.duration_ms)
            target.subject_mask = {}
            for effect in target.effects:
                if effect.kind in EFFECTS_USING_MASK:
                    effect.enabled = False   # Their mask is gone with the object (Undo brings both back).
        return added.id
    return self._change(change)


METHODS = {"remove_object": remove_object}


def attach(editor_class) -> None:
    """Give the Editor the clip.remove_object command method."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


__all__ = ["CAMERAS", "INPAINT_MODEL", "INPAINT_MODELS", "ModelInpainter", "attach", "available", "box_mask",
           "download_model", "fill_frame", "homography", "inpaint_still", "load_model", "model_inpainter",
           "model_path", "model_status", "regions", "remove_object", "remove_object_image", "remove_object_media",
           "report_text"]
