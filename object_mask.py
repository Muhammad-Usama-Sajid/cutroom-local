"""Object Mask: click any object on the monitor; it is masked and followed through the clip (plan v2 Phase C,
"Object Mask (click any object, tracked)").

Model-free, so it works today on this PC (docs/research/object-masks.md):
- The seed: a click (or a dragged box) on the picture at the playhead. A click grows a box from the colour around it
  (a flood fill with a fixed tolerance, then a margin); OpenCV GrabCut cuts the object out inside that box, with the
  click itself marked as surely the object.
- Between key frames the mask is carried by motion tracking of the object's own pixels: a masked colour template
  match, coarse then fine (tracking.track_region's grey Lucas-Kanade lost a red object on a background of the same
  grey, and it follows a box from its own file forwards only). Every ``every_n`` frames (a key frame) GrabCut runs
  again inside the tracked box, seeded from the carried mask, so the shape follows a turning object.
- Version 2 (18 November 2026, after "the object tracking is completely useless" on the owner's talking-head clip,
  where a face mask grew over the wall and was then empty for 35 s): the key-frame cut uses the object's colour
  models frozen from a cut it trusts (the old cut learned them again from its own last guess and grew), and a new
  cut is kept only when it is close to the carried mask in place and size. A lost object is never an empty mask: the
  last good mask goes on with the track, the lost stretch is named in object.json, and every key frame the object is
  searched for over the whole picture and followed again when found. Only a mask that moved out of the picture is
  empty. For "keep the subject" (the subject effect) a click on a person uses the person model's mask of that
  person on every frame when the model is on this PC (_PersonFollower): the whole man, not only his face.
- Every mask is refined against its own frame with subject_isolation's guided filter and blended over time with its
  centred 3-, 5- or 7-tap blend, then tightened with the same smoothstep: the edges are as clean and steady as a
  person mask's.
- The result is stored EXACTLY like a person mask (one grey PNG per frame under subject_isolation.MASK_DIR, the same
  record on Clip.subject_mask), so every consumer of a person mask works unchanged: the Subject Isolation effect,
  Text Behind, the coverage check, pruning. The folder also holds object.json: kind "object", the seeds, the setting,
  a quality figure per key frame (how much the mask changed; the tracking confidence) and the places where the object
  was lost ("The object was lost at 0:12 - add a point there.").
- A later click ("add a point") is another seed: from its frame on, the mask starts again from it.

An optional promptable segmentation model is a download-on-request flow that refuses until its source, licence, size
and SHA-256 are recorded in PROMPT_MODELS; nothing is ever fetched without the owner pressing a button, and nothing
is fetched in tests. EfficientSAM-Ti (recorded) has a runner (PromptSegmenter): when it is in the data folder with its
checksum, it cuts the object out on the clicked frames (the click, or the box as its two corners) instead of GrabCut;
the following between key frames is unchanged, and GrabCut stays the fallback (no model, or nothing found).
"""

from __future__ import annotations

import logging
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import uuid

from checksums import file_sha256
import media_engine as engine
import proc_guard
import subject_isolation

KIND = "object"
META_FILE = "object.json"
OBJECT_VERSION = 2               # 2 (18 Nov 2026): frozen colour models, believable cuts only, never empty when lost.
EVERY_N = 5                      # GrabCut on every 5th frame by default (the setting: EVERY_N_CHOICES).
EVERY_N_CHOICES = (1, 2, 3, 5, 10, 15)
FLOOD_TOLERANCE = 28             # Colour distance (0-255 per channel) a click's flood fill accepts.
SEED_MARGIN = 0.2                # The grown box: the filled region plus this share of its size on each side.
DEFAULT_BOX = 0.25               # A click that floods too little or too much: a box this share of the frame.
GRABCUT_ITERATIONS = 4
LOST_AREA = 0.25                 # Lost: the mask is smaller than this share of the seed's area ...
LOST_COLOUR = 0.6                # ... or its colours differ this much from the seed's (Bhattacharyya distance 0..1).
LOST_CONFIDENCE = 0.15           # ... or the tracking found almost nothing to follow.
HIST_SPREAD = 2                  # Colour histograms are spread over this many bins (a Gaussian's sigma).
RECUT_MARGIN = 0.15             # A key frame's cut looks this share of the object's size around the carried mask.
RECUT_KEEP = 0.6                 # The new cut is kept only when it overlaps the carried mask this much (IoU) ...
RECUT_AREA = (0.75, 1.33)        # ... and its area is within these shares of the carried mask's.
MODEL_GAP = 0.04                 # The colour models skip this share of the object's size on each side of its edge.
MODEL_SAMPLES = 20000            # At most this many pixels each teach the object's and the background's colours.
DAMPING = 0.85                   # While the match fails the mask keeps its last motion, slowing down by this a frame.
LEAVING = 0.6                    # Less than this share of it left in the picture, at the edge, and no match: it left.
REFIND_ZOOMS = (1.0, 0.8, 1.25)  # A lost object is searched for at these sizes of its last good look ...
REFIND_CONFIDENCE = 0.6          # ... and found at this match confidence ...
REFIND_COLOUR = 0.45             # ... with colours at most this far from its own (Bhattacharyya distance 0..1).
PERSON_SHARE = 0.6               # "Keep the subject": the click is on a person when this share of its object is.
PERSON_GAP = 0.03                # Parts of the person mask this share of the picture apart belong to one person.
PERSON_EDGE = 9                 # The person model's soft edge is kept this many pixels around its mask.
BACK_CHUNK = 90                 # Frames held at once while the part before the first seed is followed backwards.
EFFECT_KINDS = ("blur_object", "recolour_object", "subject")


def available() -> bool:
    try:
        import cv2
        import numpy  # noqa: F401
    except ImportError:
        return False
    return hasattr(cv2, "grabCut") and hasattr(cv2, "calcOpticalFlowPyrLK")


def _need_opencv():
    if not available():
        raise engine.MediaError("Object masks need the OpenCV add-on (opencv-python-headless and numpy).")


# ----------------------------------------------------------------------------- seeds
def _fraction(value, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)             or not 0 <= value <= 1:
        raise ValueError(f"The {label} is a fraction of the picture from 0 to 1.")
    return float(value)


def checked_seed(seed: dict) -> dict:
    """A seed {"time_ms": ms from the range start, "point": [x, y]} or {"time_ms", "box": [x, y, w, h]}, the
    numbers fractions of the picture (0..1). ValueError in plain words for anything else."""
    if not isinstance(seed, dict):
        raise ValueError("A seed is a point or a box on the picture.")
    time_ms = seed.get("time_ms", 0)
    if isinstance(time_ms, bool) or not isinstance(time_ms, int) or time_ms < 0:
        raise ValueError("A seed's time is a whole number of milliseconds from the clip's start.")
    if seed.get("box") is not None:
        box = seed["box"]
        if not isinstance(box, (list, tuple)) or len(box) != 4:
            raise ValueError("A box is [x, y, width, height] as fractions of the picture.")
        x, y, w, h = (_fraction(value, "box") for value in box)
        if w < 0.005 or h < 0.005 or x + w > 1.0001 or y + h > 1.0001:
            raise ValueError("Drag a box inside the picture, at least a few pixels wide and high.")
        return {"time_ms": time_ms, "box": [round(x, 5), round(y, 5), round(w, 5), round(h, 5)]}
    point = seed.get("point")
    if not isinstance(point, (list, tuple)) or len(point) != 2:
        raise ValueError("Click a point on the object (x and y as fractions of the picture) or drag a box.")
    x, y = (_fraction(value, "point") for value in point)
    return {"time_ms": time_ms, "point": [round(x, 5), round(y, 5)]}


# ----------------------------------------------------------------------------- one frame
def _largest_component(cv2, np, binary, prefer=None):
    """The connected part of ``binary`` (uint8 0/1) holding ``prefer`` (x, y) when given and inside, else the
    largest one."""
    count, labels, stats, _centres = cv2.connectedComponentsWithStats(binary.astype(np.uint8), connectivity=8)
    if count <= 1:
        return binary.astype(np.uint8)
    if prefer is not None:
        px, py = prefer
        if 0 <= py < labels.shape[0] and 0 <= px < labels.shape[1] and labels[py, px] > 0:
            return (labels == labels[py, px]).astype(np.uint8)
    best = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    return (labels == best).astype(np.uint8)


def _grown_box(cv2, np, frame, px: int, py: int):
    """The box a click grows to: the flood fill of the colour around the click with a margin; a default box when
    the fill is a speck or most of the picture."""
    height, width = frame.shape[:2]
    blurred = cv2.GaussianBlur(frame, (5, 5), 0)
    fill = np.zeros((height + 2, width + 2), dtype=np.uint8)
    tolerance = (FLOOD_TOLERANCE,) * 3
    cv2.floodFill(blurred, fill, (px, py), (0, 0, 0), tolerance, tolerance,
                  4 | cv2.FLOODFILL_MASK_ONLY | cv2.FLOODFILL_FIXED_RANGE | (1 << 8))
    region = fill[1:-1, 1:-1]
    share = float(region.mean())
    if 0.0005 <= share <= 0.5:
        ys, xs = np.nonzero(region)
        x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
        margin_x = max(4, round((x1 - x0) * SEED_MARGIN))
        margin_y = max(4, round((y1 - y0) * SEED_MARGIN))
        box = (x0 - margin_x, y0 - margin_y, x1 + margin_x, y1 + margin_y)
    else:
        region = None
        half = max(8, round(min(width, height) * DEFAULT_BOX / 2))
        box = (px - half, py - half, px + half, py + half)
    x0, y0, x1, y1 = box
    return (max(0, int(x0)), max(0, int(y0)), min(width, int(x1)), min(height, int(y1))), region


def _grabcut(cv2, np, frame, labels, roi):
    """GrabCut with ``labels`` (cv2.GC_* per pixel of the frame) inside ``roi`` (x0, y0, x1, y1): a uint8 0/1 mask
    of the frame's size, or None when GrabCut cannot run (no background or no object pixels in the box)."""
    x0, y0, x1, y1 = roi
    if x1 - x0 < 4 or y1 - y0 < 4:
        return None
    part = np.ascontiguousarray(labels[y0:y1, x0:x1])
    sure_or_likely = (part == cv2.GC_FGD) | (part == cv2.GC_PR_FGD)
    if not sure_or_likely.any() or sure_or_likely.all():
        return None
    background, foreground = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
    try:
        cv2.grabCut(np.ascontiguousarray(frame[y0:y1, x0:x1]), part, None, background, foreground,
                    GRABCUT_ITERATIONS, cv2.GC_INIT_WITH_MASK)
    except cv2.error:
        return None
    result = np.zeros(frame.shape[:2], dtype=np.uint8)
    result[y0:y1, x0:x1] = ((part == cv2.GC_FGD) | (part == cv2.GC_PR_FGD)).astype(np.uint8)
    return result


def _soft(cv2, np, frame, binary, refine: bool = True):
    """A 0/1 mask made soft (a 1 px blur) and refined against the frame by the guided filter: float32 0..1."""
    soft = cv2.GaussianBlur(binary.astype(np.float32), (0, 0), 1.0)
    return subject_isolation.refine_mask(frame, soft) if refine else soft


def _seed_binary(frame, point=None, box=None, segmenter=None):
    """The object's 0/1 mask on one BGR frame from a click ``point`` (x, y) or a ``box`` (x, y, w, h), both in
    fractions of the frame: the promptable model's when ``segmenter`` is given and finds the object, else GrabCut's."""
    import cv2
    import numpy as np
    if segmenter is not None:
        try:
            found = segmenter(frame, point=point, box=box)
        except Exception:  # noqa: BLE001 - a model that fails on one frame: GrabCut does this seed
            found = None
        if found is not None and found.any():
            return found
    height, width = frame.shape[:2]
    labels = np.full((height, width), cv2.GC_BGD, dtype=np.uint8)
    prefer = None
    if box is not None:
        bx, by, bw, bh = box
        x0, y0 = int(round(bx * width)), int(round(by * height))
        x1, y1 = int(round((bx + bw) * width)), int(round((by + bh) * height))
        x0, y0, x1, y1 = max(0, x0), max(0, y0), min(width, max(x0 + 2, x1)), min(height, max(y0 + 2, y1))
        labels[y0:y1, x0:x1] = cv2.GC_PR_FGD
        rect = (x0, y0, x1, y1)
        centre = ((x0 + x1) // 2, (y0 + y1) // 2)
        prefer = centre
    else:
        px = min(width - 1, max(0, int(point[0] * width)))
        py = min(height - 1, max(0, int(point[1] * height)))
        rect, region = _grown_box(cv2, np, frame, px, py)
        x0, y0, x1, y1 = rect
        labels[y0:y1, x0:x1] = cv2.GC_PR_BGD
        if region is not None:
            labels[(region > 0)] = cv2.GC_PR_FGD
        radius = max(2, round(min(width, height) * 0.01))
        cv2.circle(labels, (px, py), radius, int(cv2.GC_FGD), -1)
        prefer = (px, py)
    # GrabCut needs background beside the object: a ring around the box when the box fills the picture's edge.
    x0, y0, x1, y1 = rect
    pad_x, pad_y = max(6, (x1 - x0) // 2), max(6, (y1 - y0) // 2)
    roi = (max(0, x0 - pad_x), max(0, y0 - pad_y), min(width, x1 + pad_x), min(height, y1 + pad_y))
    if roi == (0, 0, width, height) and (labels == cv2.GC_BGD).sum() == 0:
        labels[0, :] = labels[-1, :] = labels[:, 0] = labels[:, -1] = cv2.GC_BGD
    binary = _grabcut(cv2, np, frame, labels, roi)
    if binary is None or not binary.any():
        binary = (labels == cv2.GC_FGD).astype(np.uint8) | (labels == cv2.GC_PR_FGD).astype(np.uint8)
    return _largest_component(cv2, np, binary, prefer)


def mask_from_click(frame, point=None, box=None, *, refine: bool = True, segmenter="auto"):
    """The object under a click on one BGR frame (a NumPy array): a soft mask (float32 0..1, the frame's size).
    ``point`` (x, y) or ``box`` (x, y, w, h) are fractions of the frame (0..1). The promptable model (EfficientSAM-Ti)
    cuts it out when it is installed (``segmenter`` "auto": prompt_segmenter(); or a PromptSegmenter; None: never);
    otherwise, or when the model finds nothing, GrabCut cuts it out of a box grown from the click's colour (or the
    box given). The guided filter puts the edge on the picture's own edge."""
    _need_opencv()
    import cv2
    import numpy as np
    if point is None and box is None:
        raise ValueError("Click a point on the object or drag a box around it.")
    frame = np.ascontiguousarray(np.asarray(frame)[:, :, :3])
    if segmenter == "auto":
        segmenter = prompt_segmenter()
    binary = _seed_binary(frame, point=point, box=box, segmenter=segmenter)
    return _soft(cv2, np, frame, binary, refine)


# ----------------------------------------------------------------------------- following it
def _colour_histogram(cv2, np, frame, binary):
    """The hue-saturation histogram of the mask's pixels, spread over the neighbouring bins (hue wraps round): a
    plain histogram of a one-coloured object sits in one or two bins, so a slight change of shade jumped its
    distance from 0.2 to 0.9 and the object was called lost."""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    histogram = cv2.calcHist([hsv], [0, 1], binary.astype(np.uint8), [30, 32], [0, 180, 0, 256])
    padded = np.pad(histogram, ((HIST_SPREAD * 2, HIST_SPREAD * 2), (0, 0)), mode="wrap")
    padded = cv2.GaussianBlur(padded, (0, 0), HIST_SPREAD, borderType=cv2.BORDER_REPLICATE)
    histogram = np.ascontiguousarray(padded[HIST_SPREAD * 2:-HIST_SPREAD * 2])
    cv2.normalize(histogram, histogram, 1.0, 0.0, cv2.NORM_L1)
    return histogram


MATCH_SIDE = 48        # The coarse match works on the object shrunk to this many pixels on its longest side.
MATCH_RMS = 60.0       # Colour difference (RMS, 0-255) at which the match confidence reaches 0.


def _match(cv2, np, previous, current, mask, box, centre, reach):
    """Find the masked colour patch previous[box] in ``current`` with its top-left within ``reach`` pixels of
    ``centre`` (the patch's expected top-left): (x, y, rms) of the best place, or None when nothing fits."""
    x0, y0, x1, y1 = box
    template, weights = previous[y0:y1, x0:x1], mask[y0:y1, x0:x1].astype(np.uint8)
    pw, ph = x1 - x0, y1 - y0
    height, width = current.shape[:2]
    left, top = max(0, int(centre[0]) - reach), max(0, int(centre[1]) - reach)
    right, bottom = min(width, int(centre[0]) + reach + pw), min(height, int(centre[1]) + reach + ph)
    if right - left < pw or bottom - top < ph or not weights.any():
        return None
    scores = cv2.matchTemplate(current[top:bottom, left:right], template, cv2.TM_SQDIFF, mask=weights * 255)
    scores[~np.isfinite(scores)] = np.inf
    lowest, _high, at, _high_at = cv2.minMaxLoc(scores)
    if not math.isfinite(lowest):
        return None
    rms = math.sqrt(max(0.0, lowest) / (3 * int(weights.sum())))
    return left + at[0], top + at[1], rms


def _motion(cv2, np, previous, current, binary):
    """(dx, dy, confidence 0..1) of the object between two colour frames: a masked colour template match of the
    object's own pixels (its background left out), first on the object shrunk to MATCH_SIDE pixels over a wide
    reach, then at full size within a few pixels. (Lucas-Kanade on grey corners, as tracking.track_region uses,
    lost a red object on a background of the same grey - measured on the test clip.)"""
    if not binary.any():
        return 0.0, 0.0, 0.0
    ys, xs = np.nonzero(binary)
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
    if x1 - x0 < 3 or y1 - y0 < 3:
        return 0.0, 0.0, 0.0
    reach = max(8, round(0.6 * max(x1 - x0, y1 - y0)))
    scale = min(1.0, MATCH_SIDE / max(x1 - x0, y1 - y0))
    dx = dy = 0.0
    if scale < 1.0:
        small = (max(1, round(current.shape[1] * scale)), max(1, round(current.shape[0] * scale)))
        before = cv2.resize(previous, small, interpolation=cv2.INTER_AREA)
        after = cv2.resize(current, small, interpolation=cv2.INTER_AREA)
        weights = cv2.resize(binary.astype(np.float32), small, interpolation=cv2.INTER_AREA) >= 0.5
        box = (int(x0 * scale), int(y0 * scale), max(int(x0 * scale) + 2, math.ceil(x1 * scale)),
               max(int(y0 * scale) + 2, math.ceil(y1 * scale)))
        coarse = _match(cv2, np, before, after, weights, box, box[:2], max(2, round(reach * scale)))
        if coarse is not None:
            dx, dy = (coarse[0] - box[0]) / scale, (coarse[1] - box[1]) / scale
        fine_reach = math.ceil(1 / scale) + 1
    else:
        fine_reach = reach
    fine = _match(cv2, np, previous, current, binary, (x0, y0, x1, y1), (x0 + dx, y0 + dy), fine_reach)
    if fine is None:
        return dx, dy, 0.0
    return float(fine[0] - x0), float(fine[1] - y0), max(0.0, 1.0 - fine[2] / MATCH_RMS)


def _shifted(cv2, np, binary, dx: float, dy: float):
    if not dx and not dy:
        return binary
    matrix = np.float32([[1, 0, dx], [0, 1, dy]])
    moved = cv2.warpAffine(binary.astype(np.float32), matrix, (binary.shape[1], binary.shape[0]),
                           flags=cv2.INTER_LINEAR, borderValue=0)
    return (moved >= 0.5).astype(np.uint8)


def _box_of(np, binary):
    """(x0, y0, x1, y1) of a 0/1 mask's pixels, or None when it is empty."""
    ys, xs = np.nonzero(binary)
    if not len(xs):
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _on_border(np, binary) -> bool:
    return bool(binary[0].any() or binary[-1].any() or binary[:, 0].any() or binary[:, -1].any())


def _iou(np, a, b) -> float:
    union = int(np.count_nonzero(a | b))
    return int(np.count_nonzero(a & b)) / union if union else 1.0


def _colour_models(cv2, np, frame, binary):
    """GrabCut's two colour models learned from a mask on its frame: the object from the mask, the background from
    a band around it with a gap between (the pixels just outside its edge, which may belong to it, teach neither).
    None when the mask is too small to learn from. The key frames cut with these models frozen:
    the old way learned them again on every key frame from its own last cut, so a cut that took in a bit of
    background learned the background's colours and took in more - a face mask grew over the wall and the jacket
    (IMG_7232, 18 November 2026)."""
    box = _box_of(np, binary)
    if box is None:
        return None
    size = max(box[2] - box[0], box[3] - box[1])
    gap = max(1, round(size * MODEL_GAP))
    kernel = np.ones((2 * gap + 1,) * 2, np.uint8)
    # The whole mask teaches the object's colours: with only its eroded core, the soft (mixed) pixels at a blurred
    # edge counted as background and every key frame cut a little inside the edge (a soft face lost a quarter).
    core = binary
    near = cv2.dilate(binary, kernel)
    band = cv2.dilate(binary, np.ones((6 * gap + 1,) * 2, np.uint8)) & (1 - near)
    inside, around = frame[core > 0], frame[band > 0]
    if len(inside) < 50 or len(around) < 50:
        return None
    # A fixed stride keeps it quick and the same on every run.
    inside, around = inside[::max(1, len(inside) // MODEL_SAMPLES)], around[::max(1, len(around) // MODEL_SAMPLES)]
    strip = np.ascontiguousarray(np.concatenate([inside, around])[None])
    labels = np.concatenate([np.full(len(inside), cv2.GC_FGD, np.uint8),
                             np.full(len(around), cv2.GC_BGD, np.uint8)])[None]
    background, foreground = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
    try:
        cv2.grabCut(strip, np.ascontiguousarray(labels), None, background, foreground, 0, cv2.GC_INIT_WITH_MASK)
    except cv2.error:
        return None
    return background, foreground


def _recut(cv2, np, frame, carried, models):
    """GrabCut again on a key frame with the object's frozen colour ``models``, seeded from the carried mask inside
    its box: the eroded core is surely the object, the mask likely the object, a ring around it likely background,
    the rest of the box surely background. One pass (the models are not learned again). None when it cannot run."""
    box = _box_of(np, carried)
    if box is None or models is None:
        return None
    height, width = carried.shape
    x0, y0, x1, y1 = box
    size = max(x1 - x0, y1 - y0)
    margin = max(6, round(RECUT_MARGIN * size))
    x0, y0, x1, y1 = max(0, x0 - margin), max(0, y0 - margin), min(width, x1 + margin), min(height, y1 + margin)
    part = carried[y0:y1, x0:x1]
    labels = np.full(part.shape, cv2.GC_BGD, dtype=np.uint8)
    labels[cv2.dilate(part, np.ones((2 * (margin // 2) + 1,) * 2, np.uint8)) > 0] = cv2.GC_PR_BGD
    labels[part > 0] = cv2.GC_PR_FGD
    erode = max(2, round(size * MODEL_GAP))
    core = cv2.erode(part, np.ones((2 * erode + 1,) * 2, np.uint8))
    if int(core.sum()) > 0.2 * int(part.sum()):
        labels[core > 0] = cv2.GC_FGD
    background, foreground = models[0].copy(), models[1].copy()
    try:
        cv2.grabCut(np.ascontiguousarray(frame[y0:y1, x0:x1]), labels, None, background, foreground, 1,
                    cv2.GC_EVAL_FREEZE_MODEL)
    except cv2.error:
        return None
    result = np.zeros(carried.shape, dtype=np.uint8)
    result[y0:y1, x0:x1] = ((labels == cv2.GC_FGD) | (labels == cv2.GC_PR_FGD)).astype(np.uint8)
    if not result.any():
        return None
    # The part that overlaps the carried mask most (a stray island elsewhere in the box is not the object).
    count, parts = cv2.connectedComponents(result, connectivity=8)
    if count > 2:
        overlap = np.bincount(parts[carried > 0].ravel(), minlength=count)
        overlap[0] = 0
        result = (parts == int(np.argmax(overlap))).astype(np.uint8)
    return result


def _refind(cv2, np, frame, look_frame, look_mask):
    """Search the whole picture for the object as it last looked (``look_mask`` on ``look_frame``): a masked colour
    match of its pixels at three sizes, on the picture shrunk so the object is MATCH_SIDE pixels. The look's mask
    moved (and sized) to the best place, or None when nothing matches well enough in shape and colour."""
    box = _box_of(np, look_mask)
    if box is None:
        return None
    x0, y0, x1, y1 = box
    height, width = frame.shape[:2]
    scale = min(1.0, MATCH_SIDE / max(x1 - x0, y1 - y0))
    small = (max(1, round(width * scale)), max(1, round(height * scale)))
    picture = cv2.resize(frame, small, interpolation=cv2.INTER_AREA) if scale < 1 else frame
    best = None
    for zoom in REFIND_ZOOMS:
        factor = scale * zoom
        tw, th = max(3, round((x1 - x0) * factor)), max(3, round((y1 - y0) * factor))
        if tw >= small[0] or th >= small[1]:
            continue
        template = cv2.resize(look_frame[y0:y1, x0:x1], (tw, th), interpolation=cv2.INTER_AREA)
        weights = cv2.resize(look_mask[y0:y1, x0:x1].astype(np.float32), (tw, th), interpolation=cv2.INTER_AREA) >= 0.5
        if not weights.any():
            continue
        scores = cv2.matchTemplate(picture, template, cv2.TM_SQDIFF, mask=weights.astype(np.uint8) * 255)
        scores[~np.isfinite(scores)] = np.inf
        lowest, _high, at, _high_at = cv2.minMaxLoc(scores)
        if not math.isfinite(lowest):
            continue
        confidence = 1.0 - math.sqrt(max(0.0, lowest) / (3 * int(weights.sum()))) / MATCH_RMS
        if best is None or confidence > best[0]:
            best = (confidence, zoom, at[0] / scale, at[1] / scale)
    if best is None or best[0] < REFIND_CONFIDENCE:
        return None
    _confidence, zoom, left, top = best
    matrix = np.float32([[zoom, 0, left - x0 * zoom], [0, zoom, top - y0 * zoom]])
    placed = cv2.warpAffine(look_mask.astype(np.float32), matrix, (width, height), flags=cv2.INTER_LINEAR,
                            borderValue=0) >= 0.5
    placed = placed.astype(np.uint8)
    if int(placed.sum()) < LOST_AREA * int(look_mask.sum()):
        return None
    distance = cv2.compareHist(_colour_histogram(cv2, np, look_frame, look_mask),
                               _colour_histogram(cv2, np, frame, placed), cv2.HISTCMP_BHATTACHARYYA)
    return placed if distance <= REFIND_COLOUR else None


class _Follower:
    """One direction of following an object (the model-free way). Each frame the mask is moved with the object's
    own pixels (_motion); while the match fails it keeps its last motion, slowing down. On a key frame GrabCut cuts
    it again with the object's colour models (learned from a cut it trusts, never from its own last guess), and the
    new cut is kept only when it is believable: close to the carried mask in place and size. Lost (the match failed
    for a whole key-frame stretch, or the colours are no longer the object's): the last good mask goes on moving
    with the track - never an empty mask - and every key frame the object is searched for, where it is and then over
    the whole picture; found, it is followed again. Only a mask that has moved out of the picture is empty."""

    def __init__(self, cv2, np, frame, binary, every_n: int):
        self.cv2, self.np = cv2, np
        self.previous = frame
        self.binary = binary
        self.every_n = every_n
        self.since_key = 0
        self.velocity = (0.0, 0.0)
        self.weak = 0                # Frames in a row whose match failed.
        self.lost = False            # Lost in the picture: the last good mask moves with the track.
        self.gone = False            # Moved out of the picture: empty until it is found again.
        self._trust(frame, binary)

    def _trust(self, frame, binary):
        """``binary`` on ``frame`` is the object: its look, size and colours are what it is compared with."""
        cv2, np = self.cv2, self.np
        self.look_frame, self.look_mask = frame, binary
        self.area = max(1, int(binary.sum()))
        histogram = _colour_histogram(cv2, np, frame, binary)
        if getattr(self, "histogram", None) is None:
            self.histogram = histogram
        else:   # Slowly, so a lighting change is followed but one doubtful cut does not change what it looks like.
            self.histogram = cv2.normalize(0.7 * self.histogram + 0.3 * histogram, None, 1.0, 0.0, cv2.NORM_L1)
        models = _colour_models(cv2, np, frame, binary)
        if models is not None or getattr(self, "models", None) is None:
            self.models = models

    def copy(self):
        twin = _Follower.__new__(_Follower)
        twin.__dict__.update(self.__dict__)
        twin.since_key = 0
        return twin

    def _colour(self, frame, binary) -> float:
        cv2 = self.cv2
        return float(cv2.compareHist(self.histogram, _colour_histogram(cv2, self.np, frame, binary),
                                     cv2.HISTCMP_BHATTACHARYYA))

    def step(self, frame):
        """The next frame's 0/1 mask and, on a key frame or when it is lost or found, its quality {"changed",
        "confidence", "colour", "lost", ...} (else None)."""
        cv2, np = self.cv2, self.np
        self.since_key += 1
        key = self.since_key >= self.every_n
        if key:
            self.since_key = 0
        if self.gone:
            self.previous = frame
            found = _refind(cv2, np, frame, self.look_frame, self.look_mask) if key else None
            if found is None:
                return np.zeros_like(self.binary), None
            return self._found(frame, found, 0.0)
        dx, dy, confidence = _motion(cv2, np, self.previous, frame, self.binary)
        if confidence < LOST_CONFIDENCE:
            self.weak += 1
            dx, dy = self.velocity[0] * DAMPING, self.velocity[1] * DAMPING
        else:
            self.weak = 0
        self.velocity = (dx, dy)
        carried = _shifted(cv2, np, self.binary, dx, dy)
        self.previous = frame
        visible = int(carried.sum())
        leaving = visible < LEAVING * self.area and _on_border(np, carried)
        if visible < LOST_AREA * 0.5 * self.area or (leaving and (self.lost or self.weak)):
            # It moved out of the picture (or is half out and the match failed): nothing to mask until it is
            # found again.
            self.gone = True
            was_lost, self.lost = self.lost, True
            self.binary = np.zeros_like(carried)
            quality = {"changed": 1.0, "confidence": round(confidence, 3), "colour": 1.0, "lost": not was_lost,
                       "left": True}
            return self.binary, quality
        if not key:
            self.binary = carried
            return carried, None
        if self.lost:
            return self._search(frame, carried, confidence)
        cut = _recut(cv2, np, frame, carried, self.models)
        kept = False
        changed = 1.0
        if cut is not None:
            changed = 1.0 - _iou(np, cut, carried)
            ratio = int(cut.sum()) / max(1, int(carried.sum()))
            kept = changed <= 1.0 - RECUT_KEEP and RECUT_AREA[0] <= ratio <= RECUT_AREA[1]
        result = cut if kept else carried
        colour = self._colour(frame, result)
        lost = colour > LOST_COLOUR or self.weak >= self.every_n
        quality = {"changed": round(changed, 3), "confidence": round(confidence, 3), "colour": round(colour, 3),
                   "lost": lost, "kept": kept}
        if lost:
            self.lost = True
            self.binary = carried    # Never empty: the last good mask goes on with the track.
            return carried, quality
        if kept:
            self._trust(frame, cut)
        self.binary = result
        return result, quality

    def _search(self, frame, carried, confidence):
        """A key frame while lost: is the object back where the mask is, or somewhere else in the picture?"""
        cv2, np = self.cv2, self.np
        if self.weak == 0:
            cut = _recut(cv2, np, frame, carried, self.models)
            here = cut if cut is not None and _iou(np, cut, carried) >= RECUT_KEEP else carried
            if self._colour(frame, here) <= REFIND_COLOUR:
                return self._found(frame, here, confidence)
        found = _refind(cv2, np, frame, self.look_frame, self.look_mask)
        if found is not None:
            return self._found(frame, found, confidence)
        self.binary = carried
        return carried, None

    def _found(self, frame, binary, confidence):
        cv2, np = self.cv2, self.np
        cut = _recut(cv2, np, frame, binary, self.models)
        if cut is not None and _iou(np, cut, binary) >= RECUT_KEEP:
            binary = cut
        self.lost = self.gone = False
        self.weak = 0
        self.velocity = (0.0, 0.0)
        self.binary = binary
        quality = {"changed": 0.0, "confidence": round(confidence, 3), "colour": round(self._colour(frame, binary), 3),
                   "lost": False, "found": True}
        return binary, quality


class _PersonFollower:
    """For "keep the subject" when the click is on a person and the person model is on this PC: every frame's mask
    is the person model's (subject_isolation, the same model as Isolate Subject), the part of it that holds the
    person followed so far. A frame where the model finds nothing there keeps the last mask (lost, never empty)."""

    def __init__(self, cv2, np, people, frame, binary, probability=None):
        self.cv2, self.np, self.people = cv2, np, people
        probability = self._probability(frame) if probability is None else probability
        chosen = self._part(probability, binary)
        self.binary = chosen if chosen is not None else binary
        self.soft = probability * self._near(self.binary) if chosen is not None else None
        self.area = max(1, int(self.binary.sum()))
        self.lost = False

    def copy(self):
        twin = _PersonFollower.__new__(_PersonFollower)
        twin.__dict__.update(self.__dict__)
        return twin

    def _probability(self, frame):
        return self.np.clip(self.people.mask(frame).astype(self.np.float32), 0.0, 1.0)

    def _near(self, binary):
        return self.cv2.dilate(binary, self.np.ones((PERSON_EDGE,) * 2, self.np.uint8)).astype(self.np.float32)

    def _part(self, probability, reference):
        """The connected parts of the person mask that overlap ``reference``, and the parts close to those (a hand
        or the body the model split off at the neck); None when none overlaps. Another person further away is
        left out."""
        cv2, np = self.cv2, self.np
        person = (probability >= 0.5).astype(np.uint8)
        count, parts = cv2.connectedComponents(person, connectivity=8)
        if count <= 1:
            return None
        overlap = np.bincount(parts[reference > 0].ravel(), minlength=count)
        overlap[0] = 0
        chosen = np.flatnonzero(overlap >= max(1, 0.02 * int(reference.sum())))
        if not len(chosen):
            return None
        mask = np.isin(parts, chosen).astype(np.uint8)
        reach = max(3, round(PERSON_GAP * max(mask.shape)))
        near = np.unique(parts[cv2.dilate(mask, np.ones((2 * reach + 1,) * 2, np.uint8)) > 0])
        return np.isin(parts, near[near > 0]).astype(np.uint8)

    def step(self, frame):
        probability = self._probability(frame)
        chosen = self._part(probability, self.binary)
        if chosen is not None and int(chosen.sum()) >= LOST_AREA * self.area:
            self.binary, self.soft = chosen, probability * self._near(chosen)
            self.area = max(1, int(chosen.sum()))
            found, self.lost = self.lost, False
            return self.soft, ({"changed": 0.0, "confidence": 1.0, "colour": 0.0, "lost": False, "found": True}
                               if found else None)
        first, self.lost = not self.lost, True
        return (self.soft if self.soft is not None else self.binary), (
            {"changed": 1.0, "confidence": 0.0, "colour": 1.0, "lost": True} if first else None)


# ----------------------------------------------------------------------------- the record and the frames
def object_record(path, *, in_ms: int, duration_ms: int, rate, seeds: list, every_n: int = EVERY_N,
                  size: int | None = None, stability: int = 0, seeder: str = "", person: str = "") -> dict:
    """The Clip.subject_mask record of an object mask: the same keys as a person mask (subject_isolation.mask_record)
    so every mask consumer reads it unchanged; its key also names the seeds, the setting, the model that cut the
    seeds (``seeder``; empty for GrabCut) and the person model of "keep the subject" (``person``; empty when not
    used)."""
    if type(every_n) is not int or every_n not in EVERY_N_CHOICES:
        raise engine.MediaError(f"Key frames come every {', '.join(str(n) for n in EVERY_N_CHOICES)} frames.")
    checked = [checked_seed(seed) for seed in seeds]
    if not checked:
        raise ValueError("Click the object first (a point or a box).")
    stamp = engine._media_stamp(path)
    source = engine.probe_media(path)
    width, height = subject_isolation.working_size(source.width, source.height, size)
    rate_text = str(Fraction(str(rate)))
    payload = "|".join(str(item) for item in (KIND, OBJECT_VERSION, stamp, in_ms, duration_ms, rate_text, width,
                                               height, every_n, json.dumps(checked, sort_keys=True),
                                               subject_isolation._stability(stability)))
    if seeder:
        payload += f"|seeder:{seeder}"
    if person:
        payload += f"|person:{person}"
    key =hashlib.sha1(payload.encode("utf-8")).hexdigest()[:24]
    return {"key": key, "in_ms": int(in_ms), "duration_ms": int(duration_ms), "rate": rate_text,
            "width": width, "height": height}


def _frames(path, record: dict, first: int, stop: int, cancel_event=None):
    """(index, BGR frame) for the record's frames first <= index < stop, numbered exactly as segment_clip numbers
    them (the same FFmpeg command), so the masks line up with the renderer's frames."""
    import numpy as np
    width, height = int(record["width"]), int(record["height"])
    rate = Fraction(record["rate"])
    ffmpeg, _ffprobe = engine.discover_tools()
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", engine._seconds(int(record["in_ms"])),
               "-t", engine._seconds(int(record["duration_ms"])), "-i", str(path), "-an",
               "-vf", f"fps={rate},scale={width}:{height}:flags=area,format=bgr24", "-f", "rawvideo", "pipe:1"]
    frame_bytes = width * height * 3
    process = proc_guard.popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               **engine._process_options())
    index = 0
    try:
        while index < stop:
            engine._check_cancel(cancel_event)
            data = process.stdout.read(frame_bytes)
            if len(data) < frame_bytes:
                break
            if index >= first:
                yield index, np.frombuffer(data, dtype=np.uint8).reshape((height, width, 3)).copy()
            index += 1
    finally:
        if process.poll() is None:
            process.kill()
        process.stdout.close()
        process.wait()


def time_text(ms: float) -> str:
    seconds = max(0, int(ms // 1000))
    return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}" if seconds >= 3600 else \
        f"{seconds // 60}:{seconds % 60:02d}"


def lost_warning(ms: float) -> str:
    return f"The object was lost at {time_text(ms)} - add a point there."


def meta(record: dict) -> dict:
    """The object.json of a mask folder ({} for a person mask or a missing folder)."""
    try:
        data = json.loads((subject_isolation.mask_folder(record["key"]) / META_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError, engine.MediaError):
        return {}
    return data if isinstance(data, dict) and data.get("kind") == KIND else {}


def is_object_mask(record: dict) -> bool:
    return bool(record) and bool(meta(record))


def track_object(path, *, in_ms: int, duration_ms: int, rate, seeds: list, every_n: int = EVERY_N,
                 size: int | None = None, stability: int = 0, refine: bool = True, cancel_event=None,
                 progress=None, segmenter="auto", whole_person: bool = False, people="auto") -> dict:
    """Mask and follow an object through a source range. ``seeds``: [{"time_ms": ms from ``in_ms``, "point": [x, y]}
    or {"time_ms", "box": [x, y, w, h]}] in fractions of the picture; the first is followed backwards to the start
    and forwards to the next seed, each later one forwards from its time. The clicked frames are cut out by the
    promptable model when it is installed (``segmenter``: as mask_from_click), else by GrabCut; the following
    between them is the same either way (_Follower). ``whole_person`` (the "subject" effect: keep the object, blur
    what is around it): when the clicked object is on a person and the person model is on this PC (``people``:
    "auto" finds it in the data folder; or anything with mask(frame) -> probability), the person model's mask of
    that person is used on every frame - a click on the face keeps the whole man, turban and body too. Writes the
    mask PNGs like a person mask's and returns {"record": the Clip.subject_mask record, "quality": [per key frame],
    "lost_ms": [ms from in_ms], "warnings": [plain sentences]}. Where the object is lost the last good mask moves on
    with it (object.json "lost_spans_ms"); only a mask that left the picture is empty. A finished folder is
    reused."""
    _need_opencv()
    import cv2
    import numpy as np
    if segmenter == "auto":
        segmenter = prompt_segmenter()
    seeder = getattr(segmenter, "name", "model") if segmenter is not None else ""
    if not whole_person:
        people = None
    elif people == "auto":
        people = person_segmenter(path, size)
    person = (getattr(people, "name", "person") or "person") if people is not None else ""
    record = object_record(path, in_ms=in_ms, duration_ms=duration_ms, rate=rate, seeds=seeds, every_n=every_n,
                           size=size, stability=stability, seeder=seeder, person=person)
    folder = subject_isolation.mask_folder(record["key"])
    if subject_isolation.mask_frames(record):
        known = meta(record)
        return {"record": record, "quality": known.get("quality", []), "lost_ms": known.get("lost_ms", []),
                "warnings": known.get("warnings", [])}
    rate_value = Fraction(record["rate"])
    expected = max(1, math.ceil(Fraction(int(duration_ms)) * rate_value / 1000))
    by_frame = {}
    for seed in (checked_seed(item) for item in seeds):
        index = min(expected - 1, max(0, math.floor(Fraction(seed["time_ms"]) * rate_value / 1000 + Fraction(1, 2))))
        by_frame[index] = seed   # A later seed on the same frame replaces the earlier one.
    starts = sorted(by_frame)
    part = folder.with_name(f".{folder.name}.{uuid.uuid4().hex}.part")
    part.mkdir(parents=True, exist_ok=True)
    quality, lost_ms, seed_methods, follow_methods = [], [], [], []
    done = [0]

    def ms_of(index: int) -> int:
        return int(Fraction(index * 1000) / rate_value)

    def tick():
        done[0] += 1
        if progress:
            progress(min(97, done[0] * 100 // (expected * 2)))

    lost_frames = set()

    def keep(index, frame, mask, key_quality=None, lost=False):
        if mask.dtype == np.uint8:   # A 0/1 mask: made soft and refined. The person model's mask is soft already.
            soft = _soft(cv2, np, frame, mask, refine) if mask.any() else np.zeros(mask.shape, np.float32)
        else:
            soft = subject_isolation.refine_mask(frame, mask) if refine else mask
        cv2.imwrite(str(part / f"raw{index:06d}.png"), np.clip(soft * 255, 0, 255).astype(np.uint8))
        if key_quality is not None:
            quality.append({"frame": index, "time_ms": ms_of(index), **key_quality})
            if key_quality.get("lost"):
                lost_ms.append(ms_of(index))
        if lost:
            lost_frames.add(index)
        tick()

    def start(frame, binary):
        """The follower for a seed: the person model's when "keep the subject" was asked, the model is here and
        the clicked object is on a person; else the model-free one."""
        if people is not None:
            probability = np.clip(people.mask(frame).astype(np.float32), 0.0, 1.0)
            if binary.any() and np.count_nonzero(probability[binary > 0] >= 0.5) >= PERSON_SHARE * int(binary.sum()):
                follower = _PersonFollower(cv2, np, people, frame, binary, probability)
                if follower.soft is not None:
                    return follower, follower.soft, "person"
        return _Follower(cv2, np, frame, binary, every_n), binary, "object"

    try:
        # Forwards: from the first seed to the end; each later seed starts the mask again from its own click.
        first_follower = None
        follower = None
        for index, frame in _frames(path, record, starts[0], expected, cancel_event):
            if index in by_frame:
                seed = by_frame[index]
                binary = _seed_binary(frame, point=seed.get("point"), box=seed.get("box"), segmenter=segmenter)
                seed_methods.append(seeder if segmenter is not None and getattr(segmenter, "last_used", True)
                                    else "grabcut")
                follower, mask, method = start(frame, binary)
                follow_methods.append(method)
                if first_follower is None:
                    first_follower = follower.copy()
                keep(index, frame, mask, {"changed": 0.0, "confidence": 1.0, "colour": 0.0, "lost": False,
                                          "seed": True})
                continue
            mask, key_quality = follower.step(frame)
            keep(index, frame, mask, key_quality, follower.lost)
        if first_follower is None:
            raise engine.MediaError("No frames could be read to find the object.")
        # Backwards: from the first seed to the range's start, a chunk of frames at a time.
        follower = first_follower
        stop = starts[0]
        while stop > 0:
            begin = max(0, stop - BACK_CHUNK)
            chunk = list(_frames(path, record, begin, stop, cancel_event))
            for index, frame in reversed(chunk):
                mask, key_quality = follower.step(frame)
                keep(index, frame, mask, key_quality, follower.lost)
            stop = begin
        # The temporal blend in frame order, then the edge tightening: the same steps as a person mask.
        written = [0]

        def write(mask):
            cv2.imwrite(str(part / f"f{written[0]:06d}.png"),
                        np.clip(subject_isolation._tighten(mask) * 255, 0, 255).astype(np.uint8))
            written[0] += 1

        blend = subject_isolation._TemporalBlend(subject_isolation.STABILITY_TAPS[stability], write)
        last = np.zeros((int(record["height"]), int(record["width"])), np.float32)
        for index in range(expected):
            engine._check_cancel(cancel_event)
            raw = part / f"raw{index:06d}.png"
            picture = cv2.imread(str(raw), cv2.IMREAD_GRAYSCALE) if raw.is_file() else None
            if picture is not None:
                last = picture.astype(np.float32) / 255.0
            # A frame FFmpeg did not deliver (a short read at the very end) holds the last mask, as a person mask
            # does; it was an empty mask before (IMG_7233's last frame).
            blend.push(last)
            if raw.is_file():
                raw.unlink()
            if progress:
                progress(min(99, 50 + (index + 1) * 50 // expected))
        blend.finish()
        lost_ms.sort()
        warnings = [lost_warning(ms) for ms in lost_ms]
        quality.sort(key=lambda item: item["frame"])
        spans = []
        for index in sorted(lost_frames):
            if spans and spans[-1][1] == index - 1:
                spans[-1][1] = index
            else:
                spans.append([index, index])
        info = {"kind": KIND, "version": OBJECT_VERSION, "seeds": [by_frame[index] for index in starts],
                "every_n": every_n, "stability": stability, "quality": quality, "lost_ms": lost_ms,
                "lost_spans_ms": [[ms_of(first), ms_of(last + 1)] for first, last in spans],
                "warnings": warnings, "seed_methods": seed_methods, "follow_methods": follow_methods}
        (part / META_FILE).write_text(json.dumps(info, indent=1), encoding="utf-8")
        (part / ".complete").write_text(f"{written[0]}\n", encoding="ascii")
        if folder.is_dir():
            shutil.rmtree(folder, ignore_errors=True)
        os.replace(part, folder)
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise
    if progress:
        progress(100)
    return {"record": record, "quality": quality, "lost_ms": lost_ms, "warnings": warnings}


def frame_at(path, record: dict, index: int):
    """One BGR frame of the record's range (index as the masks count), or None."""
    for _index, frame in _frames(path, record, index, index + 1):
        return frame
    return None


# ----------------------------------------------------------------------------- the optional promptable model
# Download-on-request only. Each entry: the file, its URL, licence, size and SHA-256. An empty SHA-256 means it
# could not be known offline (it comes from the file itself): download_model then refuses in plain words and
# docs/research/object-masks.md says how to record it. Nothing here is ever fetched in tests.
# EfficientSAM-Ti was recorded on 14 November 2026: the single-graph ONNX export (image + click points in, mask
# logits and IoU out) in the EfficientSAM repository (Apache-2.0), pinned to commit d525f622. EfficientSAM-S has no
# ONNX export there and MobileSAM's is two graphs, so both stay unrecorded.
_EFFICIENTSAM_COMMIT = "d525f622e6f640acf5a0fc37c7ca1f243da5bde0"
PROMPT_MODELS = {
    "efficientsam_s": {"file": "efficientsam_s.onnx", "url": "", "licence": "Apache-2.0", "size": 0, "sha256": ""},
    "mobilesam": {"file": "mobile_sam.onnx", "url": "", "licence": "Apache-2.0", "size": 0, "sha256": ""},
    "efficientsam_ti": {"file": "efficient_sam_vitt.onnx",
                        "url": ("https://raw.githubusercontent.com/yformer/EfficientSAM/"
                                f"{_EFFICIENTSAM_COMMIT}/weights/efficient_sam_vitt.onnx"),
                        "licence": "Apache-2.0", "size": 41_365_520,
                        "sha256": "143c3198a7b2a15f23c21cdb723432fb3fbcdbabbdad3483cf3babd8b95c1397"},
}
MODEL_MIN_BYTES = 1_000_000


def model_path(data_dir, name: str = "efficientsam_s") -> Path:
    return Path(data_dir) / "models" / "object-mask" / PROMPT_MODELS[name]["file"]


def model_status(data_dir, name: str = "efficientsam_s") -> str:
    """"ready" (the file is here and matches its recorded SHA-256), "missing", "unrecorded" (no SHA-256 recorded yet:
    never used) or "mismatch" (a file whose checksum differs: never used)."""
    if name not in PROMPT_MODELS:
        raise ValueError(f"Unknown object model: {name}.")
    entry = PROMPT_MODELS[name]
    if len(entry["sha256"]) != 64:
        return "unrecorded"
    path = model_path(data_dir, name)
    if not path.is_file():
        return "missing"
    return "ready" if file_sha256(path) == entry["sha256"] else "mismatch"


def load_model(data_dir, name: str = "efficientsam_s"):
    """The promptable model's file, only when it is on this PC and matches its recorded checksum; else MediaError
    in plain words. (prompt_segmenter runs it; only EfficientSAM-Ti has a runner.)"""
    status = model_status(data_dir, name)
    if status == "unrecorded":
        raise engine.MediaError("The object model's checksum is not recorded yet, so Cutroom does not use or fetch "
                                "it (docs/research/object-masks.md says how). Object masks use GrabCut meanwhile.")
    if status == "missing":
        raise engine.MediaError(f"The object model is not on this PC ({model_path(data_dir, name)}).")
    if status == "mismatch":
        raise engine.MediaError("The object model on this PC does not match its recorded checksum, so it is not "
                                "used. Remove it and download it again.")
    return model_path(data_dir, name)


def download_model(data_dir, name: str = "efficientsam_s", *, cancel_event=None, progress=None) -> Path:
    """Fetch the promptable model when the owner asks - refused until its URL and SHA-256 are recorded."""
    entry = PROMPT_MODELS.get(name)
    if entry is None:
        raise ValueError(f"Unknown object model: {name}.")
    if len(entry["sha256"]) != 64 or not entry["url"]:
        raise engine.MediaError("The object model's source and checksum are not recorded yet, so Cutroom does not "
                                "fetch it (docs/research/object-masks.md says how to add them).")
    return subject_isolation._download(entry["url"], model_path(data_dir, name), entry["sha256"], "object model",
                                       cancel_event=cancel_event, progress=progress)


# ----------------------------------------------------------------------------- running the model
# Where the models are read from: configure(data_dir), else the open window's data folder. Tests and scripts that set
# neither never use a model (and never read the owner's data folder).
DATA_DIR = None
MODEL_NAME = "efficientsam_ti"   # The promptable model with a runner.
MODEL_SIDE = 1024                # The model sees the frame shrunk to at most this many pixels on its longest side.
MODEL_MAX_SHARE = 0.9            # A model mask over more of the picture than this is not believed (GrabCut instead).
MODEL_IN_BOX = 0.8               # For a dragged box: at least this share of the model's mask lies inside the box.
_CHECKED: dict = {}              # (path, size, mtime) -> True when the file's SHA-256 matched (checked once).
_SESSIONS: dict = {}             # (path, size, mtime) -> ONNX Runtime session (loading takes seconds).


def configure(data_dir) -> None:
    """The data folder whose models/ folder the object model (and clean_plate's inpainting model) is read from."""
    global DATA_DIR
    DATA_DIR = Path(data_dir) if data_dir is not None else None


def data_dir() -> Path | None:
    """configure()'s folder, else the open window's data folder (the window holds ai_local's install folder at
    <data>/ai while it is open); None when neither is set."""
    if DATA_DIR is not None:
        return Path(DATA_DIR)
    import ai_local
    folder = getattr(ai_local, "_FOLDER", None)
    return Path(folder).parent if folder is not None else None


def checked_session(path, sha256: str):
    """An ONNX Runtime session for a model file whose SHA-256 is ``sha256`` (computed once per version of the
    file, the session kept); None when the file is missing or different, ONNX Runtime is missing, or it fails to
    load. Shared with clean_plate."""
    path = Path(path)
    try:
        stat = path.stat()
    except OSError:
        return None
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    if key in _SESSIONS:
        return _SESSIONS[key]
    if key not in _CHECKED:
        _CHECKED[key] = len(sha256) == 64 and file_sha256(path) == sha256
    if not _CHECKED[key]:
        return None
    import onnx_runtime
    if not onnx_runtime.available():
        return None
    try:
        session = onnx_runtime.session(path)
    # A damaged file or an unknown graph: the model-free way works alone.
    except Exception as quiet_error:  # noqa: BLE001
        logging.getLogger("cutroom").warning(
            'The object mask model could not be loaded; the model-free way is used: %s', quiet_error)
        return None
    _SESSIONS.clear()   # One model of a kind in memory at a time (8 GB laptops).
    _SESSIONS[key] = session
    return session


class PromptSegmenter:
    """EfficientSAM-Ti through ONNX Runtime (or anything with the same run): one BGR frame and a click point or a box
    in fractions of the frame in, a uint8 0/1 mask of the frame's size out (None when it finds nothing believable).
    The graph: ``batched_images`` [1, 3, H, W] RGB 0..1, ``batched_point_coords`` [1, 1, N, 2] in pixels,
    ``batched_point_labels`` [1, 1, N] (1 = the object, 2 / 3 = a box's top-left / bottom-right corner); out
    ``output_masks`` [1, 1, 3, H, W] logits (> 0 is the object) and ``iou_predictions`` [1, 1, 3]. Of the three
    masks the one the model rates best is taken, among those that hold the click (or lie MODEL_IN_BOX inside the
    box) and cover at most MODEL_MAX_SHARE of the picture. ``last_used``: whether the last call gave a mask."""

    def __init__(self, session, name: str = MODEL_NAME):
        self.session = session
        self.name = name
        self.last_used = False

    def __call__(self, frame, point=None, box=None):
        import cv2
        import numpy as np
        self.last_used = False
        height, width = frame.shape[:2]
        scale = min(1.0, MODEL_SIDE / max(width, height))
        size = (max(1, round(width * scale)), max(1, round(height * scale)))
        small = frame if scale == 1.0 else cv2.resize(frame, size, interpolation=cv2.INTER_AREA)
        if box is not None:
            bx, by, bw, bh = box
            points = [[bx * size[0], by * size[1]], [(bx + bw) * size[0], (by + bh) * size[1]]]
            labels = [2, 3]
            click = (int((bx + bw / 2) * size[0]), int((by + bh / 2) * size[1]))
            corner = (max(0, int(points[0][0])), max(0, int(points[0][1])), int(math.ceil(points[1][0])),
                      int(math.ceil(points[1][1])))
        else:
            points = [[point[0] * size[0], point[1] * size[1]]]
            labels = [1]
            click = (int(point[0] * size[0]), int(point[1] * size[1]))
        click = (min(size[0] - 1, max(0, click[0])), min(size[1] - 1, max(0, click[1])))
        image = cv2.cvtColor(np.ascontiguousarray(small), cv2.COLOR_BGR2RGB).transpose(2, 0, 1)[None]
        masks, scores = self.session.run(None, {
            "batched_images": image.astype(np.float32) / 255.0,
            "batched_point_coords": np.asarray(points, np.float32)[None, None],
            "batched_point_labels": np.asarray(labels, np.float32)[None, None]})[:2]
        masks = np.asarray(masks)[0, 0] > 0
        scores = np.asarray(scores, np.float32).reshape(-1)
        best = None
        for number in np.argsort(-scores):
            mask = masks[number]
            share = float(mask.mean())
            if share <= 0 or share > MODEL_MAX_SHARE:
                continue
            if box is None and not mask[click[1], click[0]]:
                continue   # A click names the object under it ...
            if box is not None and mask[corner[1]:corner[3], corner[0]:corner[2]].sum() < MODEL_IN_BOX * mask.sum():
                continue   # ... and a box the object inside it.
            best = mask
            break
        if best is None:
            return None
        binary = best.astype(np.uint8)
        if binary.shape != (height, width):
            binary = (cv2.resize(binary * 255, (width, height), interpolation=cv2.INTER_LINEAR) > 127).astype(np.uint8)
        prefer = (min(width - 1, int(click[0] / scale)), min(height - 1, int(click[1] / scale)))
        binary = _largest_component(cv2, np, binary, prefer if box is None else None)
        self.last_used = bool(binary.any())
        return binary if self.last_used else None


def prompt_segmenter(folder=None):
    """A PromptSegmenter when EfficientSAM-Ti is installed in the data folder (``folder``, else data_dir()) with its
    recorded checksum and ONNX Runtime is here; None otherwise (GrabCut does the clicked frames)."""
    folder = data_dir() if folder is None else Path(folder)
    if folder is None:
        return None
    session = checked_session(model_path(folder, MODEL_NAME), PROMPT_MODELS[MODEL_NAME]["sha256"])
    return PromptSegmenter(session) if session is not None else None


class _People:
    """The person model (subject_isolation's MediaPipe segmenter) for "keep the subject": mask(frame) is the
    person probability (float32 0..1) of a BGR frame; ``name`` the model file's name (part of the mask's key)."""

    def __init__(self, model):
        self.model = Path(model)
        self.name = self.model.name
        self._segmenter = None

    def mask(self, frame):
        if self._segmenter is None:
            self._segmenter = subject_isolation._Segmenter(self.model)
        return self._segmenter.mask(frame)


def person_segmenter(path, size: int | None = None, folder=None):
    """The person model for a clip's frames when it is in the data folder (``folder``, else data_dir(); the
    landscape model for a wide picture when it is there) and OpenCV can run it; None otherwise (the object is
    followed the model-free way). Tests and scripts that set no data folder never use it."""
    folder = data_dir() if folder is None else Path(folder)
    if folder is None or not subject_isolation.available():
        return None
    source = engine.probe_media(path)
    width, height = subject_isolation.working_size(source.width, source.height, size)
    model = subject_isolation.model_for(folder, width, height)
    return _People(model) if model is not None else None


# ----------------------------------------------------------------------------- the editor command
def mask_object(self, clip_id: str, time_ms: int | None = None, x: float | None = None, y: float | None = None,
                box: list | None = None, record: dict | None = None, effect: str = "blur_object",
                every_n: int = EVERY_N) -> str:
    """Mask an object of a video clip and follow it through the clip, then attach the mask (the clip's
    subject_mask, like a person mask) and an effect that uses it: "blur_object" (blur inside - a face, a number
    plate), "recolour_object" (hue / saturation inside) or "subject" (the Subject Isolation effect: blur, dim or
    remove what is around it). ``time_ms``: the sequence time of the click (the clip's start when omitted); ``x`` /
    ``y``: the click as fractions of the clip's picture (0..1), or ``box`` [x, y, w, h]. ``record``: a mask record
    already made (Picture and Motion > Mask an Object makes it in the background); without it the clip is followed
    now. Returns the effect's id (the existing one when the clip already has it). One undo."""
    from effects import new_effect
    if effect not in EFFECT_KINDS:
        raise ValueError("The effect is blur_object, recolour_object or subject.")
    clip = self.project.clip(clip_id)
    source = self.project.source(clip.source_id)
    if clip.is_group or source.media_type != "Video" or not source.has_video:
        raise ValueError("Mask an object in a video clip.")
    if record is None:
        when = clip.start_ms if time_ms is None else time_ms
        if isinstance(when, bool) or not isinstance(when, int) or not clip.start_ms <= when < clip.end_ms:
            raise ValueError("The click's time must be inside the clip.")
        seed = {"time_ms": max(0, round((when - clip.start_ms) * float(clip.speed))),
                **({"box": box} if box is not None else {"point": [x, y]})}
        if box is None and (x is None or y is None):
            raise ValueError("Give the click's x and y (fractions of the picture) or a box.")
        rate = subject_isolation.analysis_rate(self.project.fps, clip.speed)
        try:
            result = track_object(source.path, in_ms=clip.in_ms, duration_ms=clip.out_ms - clip.in_ms, rate=rate,
                                  seeds=[seed], every_n=every_n, whole_person=effect == "subject")
        except engine.MediaError as error:
            raise ValueError(str(error)) from error
        record = result["record"]
    if not isinstance(record, dict):
        raise ValueError("The object mask record is invalid.")

    def change(project) -> str:
        target = project.clip(clip_id)
        self._unlocked(project, target.track_id, target)
        target.subject_mask = dict(record)
        existing = next((item for item in target.effects if item.kind == effect), None)
        if existing is not None:
            existing.enabled = True
            return existing.id
        added = new_effect(effect)
        if effect == "subject":
            target.effects.insert(0, added)
        else:
            # Right after a leading Subject Isolation effect (it stays first); the engine applies both before the
            # other effects, so the mask lines up with the untouched picture.
            position = 1 if target.effects and target.effects[0].kind == "subject" else 0
            target.effects.insert(position, added)
        return added.id
    return self._change(change)


METHODS = {"mask_object": mask_object}


def attach(editor_class) -> None:
    """Give the Editor the mask.object command method."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


__all__ = ["EVERY_N", "EVERY_N_CHOICES", "KIND", "PROMPT_MODELS", "PromptSegmenter", "attach", "available",
           "checked_seed", "checked_session", "configure", "data_dir", "download_model", "frame_at", "is_object_mask",
           "load_model", "lost_warning", "mask_from_click", "mask_object", "meta", "model_path", "model_status",
           "object_record", "prompt_segmenter", "time_text", "track_object"]
