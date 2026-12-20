"""Subject isolation: a per-frame person mask from a small downloadable segmentation model.

MediaPipe's selfie segmenter (Apache-2.0, about 250 KB, CPU) runs through OpenCV's
TFLite importer on the clip's frames, letterboxed into its 256 x 256 input (the
landscape model, when it is on this PC, takes 256 x 144 for 16:9 clips). The person
probability is refined against the frame with a guided filter (plan v2 B6, section
6.5 row 1: the model's soft 256 px edge follows the real edge of hair and shoulders),
low-pass filtered over time (a centred 3-, 5- or 7-tap blend, no lag; row 2's edge
stability), its edge tightened with a smoothstep, and written as one grayscale PNG
per frame at a working size of 640 px (the setting; 720 and the old 320 are the other
choices) under MASK_DIR, named by a digest of the source file, range, rate, working
size, model and settings. The clip stores that record (Clip.subject_mask) and the
"subject" effect uses it: the shared graph reads the sequence like a video, fits it
exactly as the picture and merges it into the picture's alpha before every other
effect (so Transform / Reframe / Crop move both). Masks made at 320 px before this
change keep working: the record carries the size. Everything runs locally; a model is
fetched once when the owner asks and its SHA-256 is checked (docs/research/person-masks.md).

Measured on this PC (2026-11-05): the selfie segmenter found a whole head, hair and
shoulders on a portrait photo where OpenCV-zoo's PP-HumanSeg missed half the face;
about 37-53 ms per frame including the letterbox.
"""

from __future__ import annotations

from fractions import Fraction
import hashlib
import math
import time
import os
from pathlib import Path
import shutil
import subprocess
import uuid

from checksums import file_sha256
import media_engine as engine
import proc_guard

MODEL_FILE = "selfie_segmenter.tflite"
# Version 1 of the float16 model, not the moving "latest" path; checked 12 November 2026: "latest" and "1" are
# this same file.
MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/image_segmenter/selfie_segmenter/"
             "float16/1/" + MODEL_FILE)
MODEL_SHA256 = "191ac9529ae506ee0beefa6b2c945a172dab9d07d1e802a290a4e4038226658b"
MODEL_MIN_BYTES = 100_000
MODEL_INPUT = 256
# The landscape person model (row 2): MediaPipe's selfie segmenter trained on 16:9 pictures, input 256 x 144
# (Apache-2.0, the same model card as the square one: "Model Card MediaPipe Selfie Segmentation.pdf"). Version 1 of
# the float16 file, 250 177 bytes, downloaded and checked on 14 November 2026 (Google's MD5 header matched too;
# docs/research/person-masks.md). A file already on this PC is used as it is.
LANDSCAPE_MODEL_FILE = "selfie_segmenter_landscape.tflite"
LANDSCAPE_MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/image_segmenter/selfie_segmenter_landscape/"
                       "float16/1/" + LANDSCAPE_MODEL_FILE)
LANDSCAPE_MODEL_SIZE = 250_177
LANDSCAPE_MODEL_SHA256 = "490e9ea734313e0de10fa0cd9e3c6133e36ea4db2b7a49bde9ef019f72796b8e"
LANDSCAPE_INPUT = (256, 144)   # width, height
MASK_SIZES = (320, 640, 720)   # Longest side of the stored masks; the setting's choices.
WORKING_SIZE = 640             # The default since plan v2 B6 (320 before); CUTROOM_MASK_SIZE overrides it.
EDGE_LOW, EDGE_HIGH = 0.25, 0.75   # Smoothstep that tightens the probability's soft edge.
GUIDED_EPS = 2e-3              # The guided filter's regularisation (guide in 0..1): lower follows edges harder.
GUIDED_DIVISOR = 80            # Guided-filter radius = the mask's longest side / this (8 px at 640).
STABILITY_TAPS = (3, 5, 7)     # Edge stability 0 / 1 / 2: the centred temporal blend's width in frames.
MASK_VERSION = 2               # 2: guided edges and the stability setting (version-1 folders stay until pruned).

# Set by the window at start-up (<data>/masks): masks outlive the preview cache.
MASK_DIR: Path | None = None


def available() -> bool:
    try:
        import cv2
        import numpy  # noqa: F401
    except ImportError:
        return False
    return hasattr(cv2, "dnn") and hasattr(cv2.dnn, "readNetFromTFLite")


def model_path(data_dir) -> Path:
    return Path(data_dir) / "models" / "mediapipe" / MODEL_FILE


def landscape_model_path(data_dir) -> Path:
    return Path(data_dir) / "models" / "mediapipe" / LANDSCAPE_MODEL_FILE


def model_available(data_dir):
    """The segmentation model to use (CUTROOM_SEGMENT_MODEL overrides), or None."""
    configured = os.environ.get("CUTROOM_SEGMENT_MODEL")
    if configured and Path(configured).is_file():
        return Path(configured)
    path = model_path(data_dir)
    return path if path.is_file() and path.stat().st_size >= MODEL_MIN_BYTES else None


def landscape_model_available(data_dir):
    """The landscape person model on this PC (CUTROOM_SEGMENT_MODEL_LANDSCAPE overrides), or None."""
    configured = os.environ.get("CUTROOM_SEGMENT_MODEL_LANDSCAPE")
    if configured and Path(configured).is_file():
        return Path(configured)
    path = landscape_model_path(data_dir)
    return path if path.is_file() and path.stat().st_size >= MODEL_MIN_BYTES else None


def model_for(data_dir, width: int, height: int):
    """The person model for a clip of this size: the landscape model for a picture wider than it is tall when
    that model is on this PC, else the portrait (square) model as before; None when nothing is installed."""
    if int(width) > int(height):
        landscape = landscape_model_available(data_dir)
        if landscape is not None:
            return landscape
    return model_available(data_dir)


def is_landscape_model(model) -> bool:
    return Path(str(model)).name == LANDSCAPE_MODEL_FILE


def _download(url: str, target: Path, sha256: str, label: str, *, cancel_event=None, progress=None) -> Path:
    """Fetch one model file (user-initiated) into ``target``; the size and SHA-256 are checked before it may be
    used, and a wrong file is removed."""
    import urllib.request
    if target.is_file() and file_sha256(target) == sha256:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.part")
    request = urllib.request.Request(url, headers={"User-Agent": "Cutroom-Local/0.5"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response, temporary.open("wb") as handle:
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
        if temporary.stat().st_size < MODEL_MIN_BYTES:
            raise engine.MediaError(f"The downloaded {label} is too small to be valid.")
        if file_sha256(temporary) != sha256:
            raise engine.MediaError(f"The downloaded {label} did not match its published checksum, so it "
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


def download_model(data_dir, *, cancel_event=None, progress=None) -> Path:
    """Fetch the selfie segmenter into the app's model folder (user-initiated)."""
    return _download(MODEL_URL, model_path(data_dir), MODEL_SHA256, "person model", cancel_event=cancel_event,
                     progress=progress)


def download_landscape_model(data_dir, *, cancel_event=None, progress=None) -> Path:
    """Fetch the landscape person model (user-initiated); a file that does not match LANDSCAPE_MODEL_SHA256 is
    removed, never used. Without a recorded checksum it refuses in plain words (the portrait model serves 16:9)."""
    if len(LANDSCAPE_MODEL_SHA256) != 64:
        raise engine.MediaError("The landscape person model's checksum is not recorded yet, so Cutroom does not "
                                "fetch it (docs/research/person-masks.md says how to add it). The portrait model "
                                f"is used for 16:9 clips meanwhile; a file put at {landscape_model_path(data_dir)} "
                                "by hand is used as it is.")
    return _download(LANDSCAPE_MODEL_URL, landscape_model_path(data_dir), LANDSCAPE_MODEL_SHA256,
                     "landscape person model", cancel_event=cancel_event, progress=progress)


def mask_size_setting(size=None) -> int:
    """The working size to use: ``size`` when given, else CUTROOM_MASK_SIZE, else WORKING_SIZE; one of MASK_SIZES."""
    if size is None:
        configured = os.environ.get("CUTROOM_MASK_SIZE", "")
        size = int(configured) if configured.isdigit() else WORKING_SIZE
    if type(size) is not int or size not in MASK_SIZES:
        raise engine.MediaError(f"The person mask size is one of {', '.join(str(s) for s in MASK_SIZES)} pixels.")
    return size


def working_size(width: int, height: int, target: int | None = None) -> tuple[int, int]:
    """Mask size: the source divided by the smallest whole factor that brings its longer
    side to ``target`` (the mask size setting, 640 by default) or below while keeping both
    sides whole (1920x1080 -> 640x360, 1080x1920 -> 360x640), so the mask has exactly the
    picture's aspect ratio and fits the frame like the picture. Sizes without such a factor
    are scaled and rounded."""
    width, height = int(width), int(height)
    target = mask_size_setting(target)
    longest = max(width, height)
    if longest <= target:
        return width, height
    smallest = math.ceil(longest / target)
    for factor in range(smallest, smallest + 64):
        if width % factor == 0 and height % factor == 0:
            return width // factor, height // factor
    scale = target / longest
    return max(2, round(width * scale)), max(2, round(height * scale))


def analysis_rate(sequence_rate, speed: float = 1.0) -> Fraction:
    """Source frames per second the mask is sampled at: one mask per sequence frame on the
    clip's timeline, i.e. the sequence rate divided by the speed in source time (at half
    speed every source second fills two timeline seconds, so it needs twice the masks;
    multiplying by the speed, as before 2026-11-06, left the mask up to 6 px behind)."""
    rate = Fraction(str(sequence_rate))
    if speed != 1.0:
        rate /= Fraction(speed).limit_denominator(1000)
    return rate


def _stability(stability) -> int:
    if type(stability) is not int or not 0 <= stability < len(STABILITY_TAPS):
        raise engine.MediaError(f"Edge stability is 0, 1 or 2 (a blend over {', '.join(str(t) for t in STABILITY_TAPS)} "
                                "frames).")
    return stability


def mask_record(path, *, in_ms: int, duration_ms: int, rate, model, stride: int = 1, size: int | None = None,
                refine: bool = True, stability: int = 0) -> dict:
    """The Clip.subject_mask record for a source range (its key names the folder). ``size`` is the mask size
    setting (MASK_SIZES; the default or CUTROOM_MASK_SIZE when None), ``refine`` the guided-filter edge refinement
    and ``stability`` the temporal blend's width (0-2): all three are part of the key, so a different setting
    makes a different mask folder, and segment_clip takes the same values."""
    stamp = engine._media_stamp(path)
    source = engine.probe_media(path)
    width, height = working_size(source.width, source.height, size)
    model_stat = Path(str(model)).stat()
    rate_text = str(Fraction(str(rate)))
    payload = "|".join(str(item) for item in (MASK_VERSION, stamp, in_ms, duration_ms, rate_text, width, height,
                                               stride, Path(str(model)).name, model_stat.st_size, int(bool(refine)),
                                               _stability(stability)))
    key = hashlib.sha1(payload.encode("utf-8")).hexdigest()[:24]
    return {"key": key, "in_ms": int(in_ms), "duration_ms": int(duration_ms), "rate": rate_text,
            "width": width, "height": height}


def mask_folder(key: str) -> Path:
    if MASK_DIR is None:
        raise engine.MediaError("Person masks have no folder yet (the application sets it at start-up).")
    return Path(MASK_DIR) / f"mask-{key}"


def mask_frames(record: dict) -> int:
    """Frames of a complete mask sequence (0 when it is missing or unfinished)."""
    try:
        marker = mask_folder(record["key"]) / ".complete"
        return int(marker.read_text(encoding="ascii").strip() or 0)
    except (OSError, ValueError, KeyError, engine.MediaError):
        return 0


def mask_pattern(record: dict) -> str:
    """The f%06d.png pattern of the record's complete mask sequence."""
    if not mask_frames(record):
        raise engine.MediaError("The person mask of this clip is missing. Select the clip and run "
                                "Picture and Motion > Isolate Subject again.")
    return str(mask_folder(record["key"]) / "f%06d.png")


class _Segmenter:
    """MediaPipe selfie segmenter through cv2.dnn: BGR frame -> person probability (float32). The square model
    takes 256 x 256, the landscape one 256 x 144; the frame is letterboxed into that input."""

    def __init__(self, model):
        import cv2
        if not available():
            raise engine.MediaError("Person masks need OpenCV 4.8 or newer with numpy.")
        self.net = cv2.dnn.readNetFromTFLite(str(model))
        self.input = LANDSCAPE_INPUT if is_landscape_model(model) else (MODEL_INPUT, MODEL_INPUT)

    def mask(self, frame):
        import cv2
        import numpy as np
        height, width = frame.shape[:2]
        in_w, in_h = self.input
        scale = min(in_w / width, in_h / height)
        new_w, new_h = max(1, round(width * scale)), max(1, round(height * scale))
        x, y = (in_w - new_w) // 2, (in_h - new_h) // 2
        canvas = np.zeros((in_h, in_w, 3), dtype=np.uint8)
        canvas[y:y + new_h, x:x + new_w] = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB), (new_w, new_h),
                                                      interpolation=cv2.INTER_AREA)
        # OpenCV's TFLite importer takes planar NCHW input and converts the layout itself.
        self.net.setInput(cv2.dnn.blobFromImage(canvas.astype(np.float32) / 255.0))
        person = np.squeeze(self.net.forward()).astype(np.float32)  # A sigmoid confidence already.
        return cv2.resize(person[y:y + new_h, x:x + new_w], (width, height), interpolation=cv2.INTER_LINEAR)


def _tighten(mask):
    import numpy as np
    value = np.clip((mask - EDGE_LOW) / (EDGE_HIGH - EDGE_LOW), 0.0, 1.0)
    return value * value * (3 - 2 * value)


# ----------------------------------------------------------------------------- edge refinement (B6 rows 1-2)
def _box_mean(image, radius: int):
    """The mean over a (2r+1) x (2r+1) window at every pixel, edges reflected: cv2.boxFilter when OpenCV is here,
    else a NumPy integral image (the same numbers within float rounding)."""
    import numpy as np
    size = 2 * radius + 1
    try:
        import cv2
        return cv2.boxFilter(image, -1, (size, size), normalize=True, borderType=cv2.BORDER_REFLECT_101)
    except ImportError:
        pass
    padded = np.pad(image.astype(np.float64), radius, mode="reflect")
    integral = np.zeros((padded.shape[0] + 1, padded.shape[1] + 1), dtype=np.float64)
    integral[1:, 1:] = padded.cumsum(axis=0).cumsum(axis=1)
    height, width = image.shape
    total = (integral[size:size + height, size:size + width] - integral[:height, size:size + width]
             - integral[size:size + height, :width] + integral[:height, :width])
    return (total / (size * size)).astype(np.float32)


def guided_filter(guide, source, radius: int, eps: float = GUIDED_EPS):
    """He, Sun and Tang's guided filter with a grey guide (both float32 in 0..1): the output is locally a linear
    function of the guide, so the soft mask takes the guide's edges (hair against a wall) while flat areas stay
    smooth. ``radius`` is the window's half size, ``eps`` how much the guide's small variations are ignored."""
    import numpy as np
    guide = np.asarray(guide, dtype=np.float32)
    source = np.asarray(source, dtype=np.float32)
    mean_guide = _box_mean(guide, radius)
    mean_source = _box_mean(source, radius)
    variance = _box_mean(guide * guide, radius) - mean_guide * mean_guide
    covariance = _box_mean(guide * source, radius) - mean_guide * mean_source
    a = covariance / (variance + eps)
    b = mean_source - a * mean_guide
    return _box_mean(a, radius) * guide + _box_mean(b, radius)


def guided_radius(width: int, height: int) -> int:
    return max(2, round(max(int(width), int(height)) / GUIDED_DIVISOR))


def refine_mask(frame, probability, *, radius: int | None = None, eps: float = GUIDED_EPS):
    """The person probability (float32, the frame's size) refined against the BGR frame: the guided filter with
    the frame's luma as the guide, clipped to 0..1. The model's 256 px edge is soft and a little off; after this
    it sits on the picture's own edge (measured in tests/test_masks_edges.py)."""
    import numpy as np
    frame = np.asarray(frame)
    luma = (0.114 * frame[:, :, 0] + 0.587 * frame[:, :, 1] + 0.299 * frame[:, :, 2]).astype(np.float32) / 255.0
    radius = guided_radius(frame.shape[1], frame.shape[0]) if radius is None else int(radius)
    return np.clip(guided_filter(luma, probability, radius, eps), 0.0, 1.0).astype(np.float32)


def edge_width(mask, row: int, low: float = 0.1, high: float = 0.9) -> int:
    """How many pixels of ``row`` hold values between ``low`` and ``high`` (0..1 scale): the width of the mask's
    soft edges on that row - the measure the edge tests use."""
    import numpy as np
    values = np.asarray(mask, dtype=np.float32)[row]
    if values.max() > 1.5:   # A stored (uint8) mask.
        values = values / 255.0
    return int(np.count_nonzero((values > low) & (values < high)))


class _TemporalBlend:
    """A centred binomial blend over ``taps`` masks (3, 5 or 7 frames: edge stability 0, 1, 2) with no lag: a
    mask is written once the masks after it have arrived; at the ends the missing neighbours are the edge mask
    itself (so 3 taps give the first frame 3/4 of itself and 1/4 of the next, as before). Holds ``taps`` masks."""

    def __init__(self, taps: int, write):
        self.half = taps // 2
        row = [math.comb(taps - 1, index) for index in range(taps)]
        self.weights = [value / sum(row) for value in row]
        self.write = write
        self.masks: list = []   # masks[i] is mask number first + i
        self.first = 0
        self.count = 0

    def push(self, mask) -> None:
        self.masks.append(mask)
        self.count += 1
        centre = self.count - 1 - self.half
        if centre >= 0:
            self._emit(centre)

    def _emit(self, centre: int) -> None:
        result = None
        for offset, weight in enumerate(self.weights, start=-self.half):
            index = min(self.count - 1, max(0, centre + offset))
            mask = self.masks[index - self.first]
            result = mask * weight if result is None else result + mask * weight
        self.write(result)
        keep_from = centre + 1 - self.half
        while self.first < keep_from and self.masks:
            self.masks.pop(0)
            self.first += 1

    def finish(self) -> None:
        for centre in range(max(0, self.count - self.half), self.count):
            self._emit(centre)


def default_model():
    """The person model of this PC without a data folder at hand (step 12, the Asset Hub's remove_background):
    CUTROOM_SEGMENT_MODEL, else the app's data folder (MASK_DIR's parent once the window set it, otherwise the
    usual <LOCALAPPDATA>/Cutroom Local), or None when it was never downloaded."""
    if MASK_DIR is not None:
        found = model_available(Path(MASK_DIR).parent)
        if found is not None:
            return found
    return model_available(Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Cutroom Local")


def segment_image(path_or_array, *, model=None, segmenter_factory=None, refine: bool = True):
    """The person mask of ONE still picture (step 12): a uint8 array of the picture's height x width, 255 where
    the person is, through the same model, guided edge refinement (``refine``) and edge tightening as
    segment_clip. ``path_or_array`` is a picture file or a BGR array; ``model`` defaults to this PC's downloaded
    model (default_model). MediaError "no person found ..." when the model is not installed or the mask holds no
    person at all, and the OpenCV add-on's message when OpenCV is missing. ``segmenter_factory`` (tests) builds an
    object with mask(frame) instead of the model."""
    if not available() and segmenter_factory is None:
        raise engine.MediaError("Person masks need the OpenCV add-on (opencv-python-headless and numpy).")
    import cv2
    import numpy as np
    if isinstance(path_or_array, np.ndarray):
        frame = path_or_array
    else:
        frame = cv2.imread(str(path_or_array), cv2.IMREAD_COLOR) if Path(str(path_or_array)).is_file() else None
        if frame is None:
            raise engine.MediaError(f"The picture could not be read: {path_or_array}")
    if frame.ndim != 3 or frame.shape[2] < 3:
        raise engine.MediaError("segment_image needs a colour picture (a BGR array).")
    frame = np.ascontiguousarray(frame[:, :, :3])
    height, width = frame.shape[:2]
    if segmenter_factory is None:
        model = Path(model) if model else default_model()
        if model is None or not Path(model).is_file():
            raise engine.MediaError("no person found: the person model is not installed on this PC "
                                    "(Picture and Motion > Isolate Subject downloads it once).")
        segmenter = _Segmenter(model)
    else:
        segmenter = segmenter_factory(str(model or ""), (width, height))
    person = np.clip(segmenter.mask(frame).astype(np.float32), 0.0, 1.0)
    if refine:
        person = refine_mask(frame, person)
    mask = np.clip(_tighten(person) * 255, 0, 255).astype(np.uint8)
    if not (mask >= 128).any():
        raise engine.MediaError("no person found in this picture.")
    return mask


# ----------------------------------------------------------------------------- still cut-outs (plan v2 B6 row 11)
CUTOUT_VERSION = 1
CUTOUT_BOX = (0.04, 0.04, 0.92, 0.92)   # Without a click: the object is what fills the picture inside this box.


def cut_out_still(path, out_dir, *, point=None, box=None, model=None, segmenter_factory=None,
                  person: bool = True) -> dict:
    """A picture's subject cut out as a transparent PNG, made once: {"path", "method" ("person" / "object"),
    "cached"}. With no ``point`` / ``box`` the person model (when this PC has it, or ``segmenter_factory`` in
    tests) is tried first; a picture without a person - or no model - goes the object way: GrabCut from a click
    ``point`` (x, y fractions), a ``box`` (x, y, w, h fractions) or, without either, the box of CUTOUT_BOX, its
    edge on the picture's own edge (object_mask.mask_from_click). The PNG is named by the file's content and the
    choices, so asking again returns the same file without work."""
    import cv2
    import numpy as np
    path = Path(path)
    if not path.is_file():
        raise engine.MediaError(f"The picture could not be found: {path}")
    frame = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if frame is None:
        raise engine.MediaError(f"The picture could not be read: {path.name}")
    clicked = point is not None or box is not None
    choice = {"version": CUTOUT_VERSION, "point": list(point) if point is not None else None,
              "box": list(box) if box is not None else None, "person": bool(person and not clicked)}
    digest = hashlib.sha256((file_sha256(path) + repr(sorted(choice.items()))).encode("utf-8")).hexdigest()[:16]
    out_dir = Path(out_dir)
    target = out_dir / f"{path.stem[:40]}-cutout-{digest}.png"
    if target.is_file():
        method = "person" if target.with_suffix(".person").is_file() else "object"
        return {"path": target, "method": method, "cached": True}
    alpha, method = None, "object"
    if choice["person"]:
        try:
            alpha = segment_image(frame, model=model, segmenter_factory=segmenter_factory)
            method = "person"
        except engine.MediaError as error:
            if "no person" not in str(error).lower():
                raise
    if alpha is None:
        import object_mask
        soft = object_mask.mask_from_click(frame, point=point,
                                           box=None if point is not None else (box or CUTOUT_BOX))
        alpha = np.clip(np.asarray(soft, dtype=np.float32) * 255.0, 0, 255).astype(np.uint8)
        if not (alpha >= 128).any():
            raise engine.MediaError("Nothing could be cut out of this picture; click on the object or drag a box.")
    out_dir.mkdir(parents=True, exist_ok=True)
    picture = np.dstack([frame, alpha])
    temporary = target.with_name(f".{target.stem}.{uuid.uuid4().hex}.png")
    if not cv2.imwrite(str(temporary), picture):
        raise engine.MediaError("The cut-out could not be written.")
    os.replace(temporary, target)
    if method == "person":
        target.with_suffix(".person").write_text("person", encoding="utf-8")
    return {"path": target, "method": method, "cached": False}


def segment_clip(path, record: dict, *, model, stride: int = 1, cancel_event=None, progress=None,
                 segmenter_factory=None, refine: bool = True, stability: int = 0) -> Path:
    """Write the record's mask sequence (grayscale f%06d.png, one per analysis-rate frame of
    the source range) and return its folder; a complete folder is reused. Every
    ``stride``-th frame goes through the model and the frames between are interpolated;
    with ``refine`` every mask (interpolated ones too) is refined against its own frame by
    the guided filter; a centred binomial blend over 3, 5 or 7 frames (``stability`` 0-2)
    then removes flicker without lag. ``segmenter_factory`` (tests) builds an object with
    mask(frame) instead of the model."""
    if not available() and segmenter_factory is None:
        raise engine.MediaError("Person masks need the OpenCV add-on (opencv-python-headless and numpy).")
    import cv2
    import numpy as np
    folder = mask_folder(record["key"])
    if mask_frames(record):
        return folder
    width, height = int(record["width"]), int(record["height"])
    rate = Fraction(record["rate"])
    expected = max(1, math.ceil(Fraction(int(record["duration_ms"])) * rate / 1000))
    segmenter = segmenter_factory(str(model), (width, height)) if segmenter_factory is not None else _Segmenter(model)
    ffmpeg, _ffprobe = engine.discover_tools()
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", engine._seconds(int(record["in_ms"])),
               "-t", engine._seconds(int(record["duration_ms"])), "-i", str(path), "-an",
               "-vf", f"fps={rate},scale={width}:{height}:flags=area,format=bgr24", "-f", "rawvideo", "pipe:1"]
    frame_bytes = width * height * 3
    part = folder.with_name(f".{folder.name}.{uuid.uuid4().hex}.part")
    part.mkdir(parents=True, exist_ok=True)
    stride = max(1, int(stride))
    taps = STABILITY_TAPS[_stability(stability)]
    written = 0
    previous_key = None        # (index, mask) of the last analysed frame.
    pending: list = []         # (index, frame) read since the last analysed one (interpolated later).

    def write(mask):
        nonlocal written
        cv2.imwrite(str(part / f"f{written:06d}.png"), np.clip(_tighten(mask) * 255, 0, 255).astype(np.uint8))
        written += 1

    blend = _TemporalBlend(taps, write)

    def finished(frame, mask):
        return refine_mask(frame, mask) if refine else mask

    process = proc_guard.popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               **engine._process_options())
    index = 0
    try:
        while True:
            engine._check_cancel(cancel_event)
            data = process.stdout.read(frame_bytes)
            if len(data) < frame_bytes:
                break
            frame = np.frombuffer(data, dtype=np.uint8).reshape((height, width, 3))
            if index % stride == 0:
                mask = np.clip(segmenter.mask(frame).astype(np.float32), 0.0, 1.0)
                if previous_key is not None:
                    start_index, start_mask = previous_key
                    for between_index, between_frame in pending:
                        fraction = (between_index - start_index) / (index - start_index)
                        blend.push(finished(between_frame, start_mask * (1 - fraction) + mask * fraction))
                pending = []
                blend.push(finished(frame, mask))
                previous_key = (index, mask)
            else:
                pending.append((index, frame.copy() if refine else None))
            index += 1
            if progress:
                progress(min(98, index * 100 // expected))
        process.stdout.close()
        returncode = process.wait()
        if previous_key is None:
            error = process.stderr.read().decode("utf-8", errors="replace").strip()[-300:]
            raise engine.MediaError(f"No frames could be read to find the person: {error or returncode}")
        for _between_index, between_frame in pending:   # Frames after the last analysed one hold its mask.
            blend.push(finished(between_frame, previous_key[1]) if between_frame is not None else previous_key[1])
        while index < expected:           # A short read at the very end: hold the last mask.
            blend.push(previous_key[1])
            index += 1
        blend.finish()
        (part / ".complete").write_text(f"{written}\n", encoding="ascii")
        if folder.is_dir():
            shutil.rmtree(folder, ignore_errors=True)
        os.replace(part, folder)
    except BaseException:
        if process.poll() is None:
            process.kill()
            process.wait()
        shutil.rmtree(part, ignore_errors=True)
        raise
    finally:
        if process.stderr is not None:
            process.stderr.close()
    if progress:
        progress(100)
    return folder


def mask_frame_index(record: dict, clip, sequence_rate, local_frame: int, in_ms: int | None = None) -> int:
    """The mask frame shown at the clip's ``local_frame`` (sequence frames from its start).
    ``in_ms`` overrides the clip's In point: a paused-frame snapshot has already moved
    it forward by its input seek, while ``local_frame`` still counts from the original."""
    rate = Fraction(record["rate"])
    speed = Fraction(getattr(clip, "speed", 1.0)).limit_denominator(1000)
    start = int(clip.in_ms if in_ms is None else in_ms)
    source_ms = Fraction(start - int(record["in_ms"])) + Fraction(local_frame * 1000) / Fraction(str(sequence_rate)) * speed
    index = math.floor(source_ms * rate / 1000 + Fraction(1, 2))
    return max(0, min(mask_frames(record) - 1, index))


# ----------------------------------------------------------------------------- housekeeping (OWNER_REQUESTS 80)
PRUNE_AFTER_DAYS = 7  # Question 21's default: a mask no project references is removed after this many days.


def mask_keys(project) -> set[str]:
    """The mask keys a project references: its clips, the clips of its other sequences and the clips inside its
    compositions (any depth). These are never pruned while the project is open."""
    from composition_data import checked_project
    keys = {str(clip.subject_mask.get("key")) for clip in project.clips if clip.subject_mask.get("key")}
    for record in getattr(project, "other_sequences", {}).values():
        for clip in record.get("clips", []):
            key = (clip.get("subject_mask") or {}).get("key")
            if key:
                keys.add(str(key))
    for source in project.sources:
        if getattr(source, "is_composition", False):
            try:
                keys |= mask_keys(checked_project(source.graphic.composition))
            except ValueError:
                continue
    return keys


def unused_masks(referenced: set[str]) -> tuple[int, int]:
    """(folders, bytes) of the masks under MASK_DIR that ``referenced`` does not name."""
    if MASK_DIR is None or not Path(MASK_DIR).is_dir():
        return 0, 0
    folders = size = 0
    for folder in Path(MASK_DIR).glob("mask-*"):
        if folder.is_dir() and folder.name[5:] not in referenced:
            folders += 1
            size += sum(path.stat().st_size for path in folder.rglob("*") if path.is_file())
    return folders, size


def prune_masks(referenced: set[str], *, max_age_days: float = PRUNE_AFTER_DAYS, now: float | None = None) -> list[str]:
    """Remove the mask folders under MASK_DIR that no key in ``referenced`` names and whose newest file is older
    than ``max_age_days`` (0: whatever their age - the "Clear Unused Person Masks" action); an unfinished folder (no
    .complete marker, a run that was cancelled or crashed) goes after a day. Returns the removed keys. Masks are never
    removed on Remove Subject Isolation: undo needs the folder, which is why pruning waits for the age."""
    if MASK_DIR is None or not Path(MASK_DIR).is_dir():
        return []
    now = time.time() if now is None else now
    removed = []
    for folder in sorted(Path(MASK_DIR).glob("mask-*")):
        key = folder.name[5:]
        if key in referenced or not folder.is_dir():
            continue
        try:
            newest = max((path.stat().st_mtime for path in folder.iterdir()), default=folder.stat().st_mtime)
        except OSError:
            continue
        limit = (max_age_days if (folder / ".complete").is_file() else min(max_age_days, 1.0)) * 86400
        if now - newest >= limit:
            shutil.rmtree(folder, ignore_errors=True)
            if not folder.exists():
                removed.append(key)
    return removed
