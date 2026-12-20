"""Reference analysis (OWNER_REQUESTS 109, capability register item 33): a style learned FROM REFERENCE VIDEOS
becomes a playbook the edit brain follows and a motion look, saved as a version of the Learn style.

Before this, Learn measured only the cut rhythm of a reference (style_profiles: shot lengths, cuts a minute), and the
brain planned from a playbook only when the owner taught a style in words (style_teacher). Now each reference video
is measured on this PC, with no model, for what the brain can use:

    pace         the shots (style_profiles' scene cuts: median, spread, cuts a minute), cuts made while someone
                 speaks (speech_map), soft transitions (a sample that is a blend of the one before and after)
    graphics     text seen in the picture (burned_text, every SAMPLE_MS): how often a graphic comes, how long it
                 stays, the gaps between, where it sits (top / middle / bottom, left / centre / right), the size
                 of its letters, whether it sits on a card; text that sits in one place most of the time with no
                 gaps is captions (where, how big, about how many words)
    palette      by role: the stage (a flat colour that fills the picture), the card behind the words, the
                 headline (the words' colour), one accent (a second, strong letter or card colour)
    zooms        punch-ins (one sample is the one before, scaled up) and slow push-ins (a shot's last sample is its
                 first one, a little bigger)
    the rest     the hook (a graphic in the first seconds), the length and shape, the footage's colour (warm,
                 cool, strong), music under the voice (speech_map)

``learn`` measures many videos (the same result as style_profiles.learn_references, every video's numbers under
"brain"); ``pool`` joins the videos into one measured style; ``values`` turns it into the parts of a style
(style_teacher's components: the owner's words always win, the parts the references did not show keep the base
style); ``save`` stores the Learn style (style_profiles), then the taught style (style_teacher.TaughtStyles) - its
playbook in BRAIN's format (edit_compile.load_playbook checks it), its motion look (motion_look.measured_palette) and
the measurements - so "edit like <name>" in the owner's words uses it, and the Teach a Style table can correct any
value. Every measurement runs on this PC; nothing is sent anywhere.
"""

from __future__ import annotations

import bisect
from collections import Counter
import math
import os
from pathlib import Path
import statistics
import subprocess

FORMAT = "cutroom-reference-style"
VERSION = 1
SAMPLE_MS = 250               # A sample of the picture every 250 ms (4 a second) ...
SAMPLE_SIDE = 360             # ... with its shorter side 360 px (burned_text reads letters from about 7 px).
MIN_GRAPHIC_MS = 400          # Text seen for less than this is not a graphic (a flash, a wrong reading).
MATCH_IOU = 0.35              # A block of text in the next sample with this much overlap is the same graphic ...
MATCH_MISS = 1                # ... even when one sample missed it.
CAPTION_COVER = 0.35          # Text in one place this share of the time, with almost no gaps, is captions ...
CAPTION_GAP_MS = 450          # ... (the median gap between its pieces is at most this).
FLAT_SHARE = 0.55             # A sample whose main colour fills this share of it shows a flat stage ...
STAGE_SHARE = 0.10            # ... and a colour that is the stage in this share of the samples is the stage.
COLOUR_NEAR = 48              # Two colours closer than this (RGB distance) are the same colour.
CARD_CHANGE = 40              # The place around the words changed this much when they came: a card came with them.
BLEND_CHANGE = 18             # Two samples this different (mean, 0-255) are a change of picture ...
ZOOM_SCALES = (1.02, 1.03, 1.05, 1.07, 1.1, 1.12, 1.15, 1.18, 1.22, 1.26, 1.3)
PUNCH_MIN = 1.05              # ... and one sample this much bigger than the one before is a punch-in.
ZOOM_FIT = 0.45               # A scale explains a change when it leaves at most this share of it.
CUT_CELLS = 0.4               # A scene cut changes at least this share of a 4 x 4 grid (a big card that comes in
CELL_CHANGE = 12.0            # changes only its own cells); a cell changed when it differs this much (mean, 0-255).
PUSH_MIN_MS = 1500            # A slow push-in is looked for in shots at least this long.
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class ReferenceError(ValueError):
    """A reference video could not be measured (said in plain words)."""


def _np():
    import numpy
    return numpy


# ----------------------------------------------------------------------------- small helpers
def _hex(rgb) -> str:
    return "#{:02x}{:02x}{:02x}".format(*(int(round(min(255.0, max(0.0, float(v))))) for v in rgb))


def _rgb(colour: str) -> tuple[int, int, int]:
    return int(colour[1:3], 16), int(colour[3:5], 16), int(colour[5:7], 16)


def distance(first: str, second: str) -> float:
    """The RGB distance of two #rrggbb colours."""
    return math.dist(_rgb(first), _rgb(second))


def saturation(colour: str) -> float:
    """HSV saturation 0-1 of #rrggbb."""
    values = _rgb(colour)
    high = max(values)
    return 0.0 if high == 0 else (high - min(values)) / high


def _median(values, default=0.0):
    values = [float(value) for value in values if value is not None]
    return statistics.median(values) if values else default


def _percentile(values, share, default=0.0):
    values = sorted(float(value) for value in values if value is not None)
    if not values:
        return default
    return values[min(len(values) - 1, max(0, round(share * (len(values) - 1))))]


def _majority(values, default=""):
    values = [value for value in values if value]
    return Counter(values).most_common(1)[0][0] if values else default


def colour_vote(colours, weights=None) -> tuple[str, float]:
    """(the colour most votes fall near, its share of the votes): colours closer than COLOUR_NEAR are one group,
    the group's colour is the median of its members. ("", 0) without votes."""
    colours = [colour for colour in colours if colour]
    weights = list(weights) if weights is not None else [1.0] * len(colours)
    groups: list[list] = []
    for colour, weight in zip(colours, weights):
        for group in groups:
            if distance(group[0][0], colour) < COLOUR_NEAR:
                group.append((colour, weight))
                break
        else:
            groups.append([(colour, weight)])
    if not groups:
        return "", 0.0
    best = max(groups, key=lambda group: sum(weight for _colour, weight in group))
    total = sum(weights) or 1.0
    channels = [statistics.median(_rgb(colour)[index] for colour, _weight in best) for index in range(3)]
    return _hex(channels), round(sum(weight for _colour, weight in best) / total, 3)


def zone_of(y: float) -> str:
    return "top" if y < 0.36 else "bottom" if y > 0.64 else "middle"


def side_of(x: float) -> str:
    return "left" if x < 0.38 else "right" if x > 0.62 else "centre"


def _iou(first, second) -> float:
    ax, ay, aw, ah = first
    bx, by, bw, bh = second
    width = min(ax + aw, bx + bw) - max(ax, bx)
    height = min(ay + ah, by + bh) - max(ay, by)
    if width <= 0 or height <= 0:
        return 0.0
    inter = width * height
    return inter / (aw * ah + bw * bh - inter)


# ----------------------------------------------------------------------------- one picture
def lines_and_blocks(boxes) -> list[dict]:
    """Text boxes (burned_text: one per word or line) joined into lines (same height band, small gaps), then lines
    into blocks (one graphic: lines close above each other). Each block: {"box", "lines": [[x, y, w, h, parts]
    ...]} - ``parts``: how many boxes a line was joined from (it shows at least that many words)."""
    lines: list[list] = []
    for box in sorted(boxes, key=lambda item: (item[1], item[0])):
        x, y, w, h = box[:4]
        for line in lines:
            lx, ly, lw, lh = line[:4]
            overlap = min(y + h, ly + lh) - max(y, ly)
            gap = max(x - (lx + lw), lx - (x + w))
            if overlap >= 0.5 * min(h, lh) and gap <= 1.2 * max(h, lh):
                left, top = min(x, lx), min(y, ly)
                line[:] = [left, top, max(x + w, lx + lw) - left, max(y + h, ly + lh) - top, line[4] + 1]
                break
        else:
            lines.append([x, y, w, h, 1])
    blocks: list[dict] = []
    for line in sorted(lines, key=lambda item: item[1]):
        x, y, w, h = line[:4]
        for block in blocks:
            bx, by, bw, bh = block["box"]
            last = block["lines"][-1]
            horizontal = min(x + w, bx + bw) - max(x, bx)
            if 0 <= y - (last[1] + last[3]) <= 1.0 * max(h, last[3]) and horizontal > 0:
                left, top = min(x, bx), min(y, by)
                block["box"] = [left, top, max(x + w, bx + bw) - left, max(y + h, by + bh) - top]
                block["lines"].append(line)
                break
        else:
            blocks.append({"box": list(line[:4]), "lines": [line]})
    return blocks


def _ring(picture, box, pad_share=0.4):
    """The pixels just around a box (a band ``pad_share`` of its line height wide), as an (n, 3) array, or None."""
    np = _np()
    height, width = picture.shape[:2]
    x, y, w, h = box
    pad = max(2, int(round(pad_share * min(h, 60))))
    left, top = max(0, x - pad), max(0, y - pad)
    right, bottom = min(width, x + w + pad), min(height, y + h + pad)
    mask = np.zeros((bottom - top, right - left), dtype=bool)
    mask[:, :] = True
    mask[y - top:y - top + h, x - left:x - left + w] = False
    pixels = picture[top:bottom, left:right][mask]
    return pixels if len(pixels) >= 8 else None


def block_colours(picture, block) -> dict:
    """The colours of one block: "around" (the median just around it) and how even that is ("even": the mean
    channel spread), "text" (the letters: inside the lines, the pixels far from the colour around), "accent" (a
    second letter colour - one word in another colour - or "")."""
    np = _np()
    import cv2
    around_pixels = _ring(picture, block["box"])
    if around_pixels is None:
        return {"around": "", "even": 99.0, "text": "", "accent": ""}
    around = np.median(around_pixels, axis=0)
    even = float(np.mean(np.std(around_pixels.astype(np.float32), axis=0)))
    letters = []
    for x, y, w, h, *_parts in block["lines"]:
        crop = picture[y:y + h, x:x + w].reshape(-1, 3).astype(np.float32)
        if not len(crop):
            continue
        far = np.linalg.norm(crop - around[None, :].astype(np.float32), axis=1)
        letters.append(crop[far > max(60.0, float(np.percentile(far, 60)))])
    letters = np.concatenate(letters) if letters else np.zeros((0, 3), np.float32)
    text, accent = "", ""
    if len(letters) >= 12:
        if len(letters) >= 40:
            criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0)
            _compact, labels, centres = cv2.kmeans(letters, 2, None, criteria, 2, cv2.KMEANS_PP_CENTERS)
            counts = np.bincount(labels.ravel(), minlength=2)
            major = int(np.argmax(counts))
            text = _hex(centres[major][::-1])
            minor = 1 - major
            if counts[minor] >= 0.15 * counts.sum() and np.linalg.norm(centres[0] - centres[1]) > 70:
                accent = _hex(centres[minor][::-1])
        else:
            text = _hex(np.median(letters, axis=0)[::-1])
    return {"around": _hex(around[::-1]), "even": round(even, 1), "text": text, "accent": accent}


def flat_colour(picture) -> tuple[str, float]:
    """(the picture's main colour, the share of the picture it fills), by 8-level colour bins."""
    np = _np()
    import cv2
    small = cv2.resize(picture, (64, max(1, round(64 * picture.shape[0] / picture.shape[1]))),
                       interpolation=cv2.INTER_AREA).reshape(-1, 3).astype(np.int32)
    bins = (small[:, 0] // 32) * 64 + (small[:, 1] // 32) * 8 + small[:, 2] // 32
    counts = np.bincount(bins, minlength=512)
    top = int(np.argmax(counts))
    share = counts[top] / len(bins)
    return _hex(small[bins == top].mean(axis=0)[::-1]), round(float(share), 3)


def zoom_between(before, after) -> tuple[float, float]:
    """(the scale that best turns ``before`` into ``after`` - 1.0 when none does -, how much of the change it
    leaves: 0 all explained, 1 nothing). Both are small grey pictures of one size."""
    np = _np()
    import cv2
    height, width = before.shape[:2]

    def cells(difference):
        """The mean difference in each cell of a 4 x 4 grid."""
        return np.array([np.mean(difference[row * height // 4:(row + 1) * height // 4,
                                            column * width // 4:(column + 1) * width // 4])
                         for row in range(4) for column in range(4)])
    changes = cells(np.abs(after - before))
    moving = changes > 3.0
    # A zoom moves almost the whole picture; a card or a caption that came changes only its own cells (and a flat
    # part of the picture looks the same at any scale, so it proves nothing). The cells that moved are compared.
    if int(moving.sum()) < 10:
        return 1.0, 1.0
    change = float(np.median(changes[moving]))
    best, left = 1.0, 1.0
    for scale in ZOOM_SCALES:
        crop_w, crop_h = width / scale, height / scale
        x0, y0 = (width - crop_w) / 2, (height - crop_h) / 2
        matrix = np.float32([[1 / scale, 0, x0], [0, 1 / scale, y0]])
        scaled = cv2.warpAffine(before, matrix, (width, height), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                                borderMode=cv2.BORDER_REPLICATE)
        error = float(np.median(cells(np.abs(after - scaled))[moving])) / change
        if error < left:
            best, left = scale, error
    return best, round(left, 3)


def blend_share(before, middle, after) -> float | None:
    """How much ``middle`` is ``before`` in a mix of ``before`` and ``after`` (0-1), or None when it is not a mix
    (a dissolve's middle frame is one; a hard cut's frames are one side or the other)."""
    np = _np()
    difference = after - before
    total = float(np.mean(np.abs(difference)))
    if total < BLEND_CHANGE:
        return None
    norm = float(np.sum(difference * difference))
    share = float(np.sum((after - middle) * difference)) / norm if norm else 0.0
    residual = float(np.mean(np.abs(middle - (share * before + (1 - share) * after))))
    if 0.2 <= share <= 0.8 and residual < 0.25 * total:
        return round(share, 3)
    return None


# ----------------------------------------------------------------------------- the samples of one video
def crop_box(crop, width: int, height: int) -> tuple[int, int, int, int] | None:
    """The part of a frame to measure, in the video's pixels (x, y, w, h; even sizes), or None for the whole frame.
    ``crop``: {"x", "y", "w", "h"} or (x, y, w, h), as shares of the frame (0-1) or as pixels. A showcase video
    (the raw clip small on the left and the edit large on the right, a collage of phone frames, a timeline strip
    below) is measured on its edited panel only."""
    if not crop:
        return None
    if isinstance(crop, dict):
        values = [crop.get(key) for key in ("x", "y", "w", "h")]
    else:
        values = list(crop)[:4]
    if len(values) != 4 or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
                               for v in values):
        raise ReferenceError("A crop box is four numbers: x, y, width and height.")
    if all(0 <= v <= 1 for v in values):
        values = [values[0] * width, values[1] * height, values[2] * width, values[3] * height]
    x, y = max(0, int(round(values[0]))), max(0, int(round(values[1])))
    w = min(width - x, int(round(values[2]))) // 2 * 2
    h = min(height - y, int(round(values[3]))) // 2 * 2
    if w < 32 or h < 32:
        raise ReferenceError("The crop box is too small or outside the picture.")
    return x, y, w, h


def _crop_filter(box) -> str:
    return f"crop={box[2]}:{box[3]}:{box[0]}:{box[1]}," if box else ""


def scene_cuts(path, box=None, cancel_event=None) -> list[int]:
    """The cuts (ms) as planner.scene_changes finds them (FFmpeg's scene score, the adaptive level, flashes left
    out, every real cut counted), inside ``box`` only when one is given (a showcase's edited panel)."""
    import planner
    if box is None:
        return planner.scene_changes(path, cancel_event, threshold=0.2, limit=None, min_shot_ms=0)
    import media_engine as engine
    ffmpeg, _ffprobe = engine.discover_tools()
    arguments = [ffmpeg, "-hide_banner", "-nostdin", "-i", str(path), "-map", "0:v:0", "-vf",
                 f"{_crop_filter(box)}select='gte(scene,0)',metadata=print:file=-", "-an", "-f", "null", "-"]
    result = planner._run_analysis(arguments, cancel_event)
    if result.returncode:
        raise ReferenceError(f"{Path(path).name}: the cuts could not be measured.")
    text = result.stdout.decode("utf-8", errors="replace") + result.stderr.decode("utf-8", errors="replace")
    scores = sorted({round(float(when) * 1000): float(score)
                     for when, score in planner._SCENE_SCORE.findall(text)}.items())
    return planner.pick_cuts(scores, threshold=0.2, min_shot_ms=0)


def _decode(path, width: int, height: int, cancel_event=None, box=None):
    """(ms, BGR picture) every SAMPLE_MS from one FFmpeg run (frames read from its pipe, never kept); only ``box``
    of the frame when one is given."""
    np = _np()
    import media_engine as engine
    import proc_guard
    ffmpeg, _ffprobe = engine.discover_tools()
    rate = 1000 / SAMPLE_MS
    arguments = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(path), "-an", "-sn", "-vf",
                 f"{_crop_filter(box)}fps={rate:g}:round=near,scale={width}:{height}:flags=area", "-f", "rawvideo",
                 "-pix_fmt", "bgr24",
                 "-"]
    options = {"creationflags": _NO_WINDOW} if os.name == "nt" else {}
    process = proc_guard.popen(arguments, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, **options)
    size = width * height * 3
    index = 0
    try:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise engine.RenderCancelled("Learning cancelled.")
            data = process.stdout.read(size)
            if len(data) < size:
                break
            yield index * SAMPLE_MS, np.frombuffer(data, dtype=np.uint8).reshape(height, width, 3)
            index += 1
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=10)
        process.stdout.close()


class _Graphic:
    """One graphic followed through the samples."""

    def __init__(self, ms, block, colours, before):
        self.start_ms, self.last_ms = ms, ms
        self.boxes, self.lines = [block["box"]], [len(block["lines"])]
        self.heights = [statistics.median(line[3] for line in block["lines"])]
        self.widths = [max(line[2] for line in block["lines"])]
        self.parts = [max(line[4] for line in block["lines"])]
        self.colours = [colours]
        self.before, self.after = before, ""
        self.missed = 0

    def add(self, ms, block, colours):
        self.last_ms = ms
        self.boxes.append(block["box"])
        self.lines.append(len(block["lines"]))
        self.heights.append(statistics.median(line[3] for line in block["lines"]))
        self.widths.append(max(line[2] for line in block["lines"]))
        self.parts.append(max(line[4] for line in block["lines"]))
        self.colours.append(colours)
        self.missed, self.after = 0, ""

    @property
    def end_ms(self) -> int:
        return self.last_ms + SAMPLE_MS

    def box(self):
        return [statistics.median(box[index] for box in self.boxes) for index in range(4)]


def _shot_of(cuts, ms) -> int:
    return bisect.bisect_right(cuts, ms)


def measure_samples(samples, *, duration_ms: int, cuts=(), speech=None, name: str = "") -> dict:
    """The measured style of one video from its samples ((ms, BGR picture), every SAMPLE_MS), its cut times (ms)
    and its speech map (speech_map.SpeechMap or None). Pure apart from OpenCV: the tests feed it pictures."""
    np = _np()
    import cv2
    import burned_text
    cuts = sorted(int(cut) for cut in cuts)
    open_graphics: list[_Graphic] = []
    done: list[_Graphic] = []
    previous = None                        # (ms, picture, small colour, small grey, shot)
    older = None
    soft, punches, pushes, push_shots = [], [], [], 0
    shot_start = None                      # (shot, ms, small grey) of the shot's first sample
    stage_votes, flat_samples, samples_seen = [], 0, 0
    footage = {"saturation": [], "warmth": [], "brightness": []}
    size = None
    smalls: list = []                      # (ms, the sample at 48 px wide, 0-255) for the cut check
    for ms, picture in samples:
        samples_seen += 1
        height, width = picture.shape[:2]
        size = (width, height)
        short = min(width, height)
        small = cv2.resize(picture, (48, max(1, round(48 * height / width))), interpolation=cv2.INTER_AREA)
        smalls.append((ms, small))
        small = small.astype(np.float32)
        grey = cv2.resize(cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY), (96, max(1, round(96 * height / width))),
                          interpolation=cv2.INTER_AREA).astype(np.float32)
        shot = _shot_of(cuts, ms)
        colour, share = flat_colour(picture)
        if share >= FLAT_SHARE:
            flat_samples += 1
            stage_votes.append(colour)
        else:
            hsv = cv2.cvtColor(picture, cv2.COLOR_BGR2HSV)
            footage["saturation"].append(float(hsv[..., 1].mean()) / 255 * 100)
            footage["warmth"].append(float(picture[..., 2].astype(np.float32).mean()
                                           - picture[..., 0].astype(np.float32).mean()) / 255 * 100)
            footage["brightness"].append(float(hsv[..., 2].mean()) / 255 * 100)
        # Soft transitions: the sample before this one is a mix of the one before it and this one.
        if older is not None and previous is not None:
            mix = blend_share(older[2], previous[2], small)
            if mix is not None and not any(abs(previous[0] - at) < 600 for at in soft):
                soft.append(previous[0])
        # Punch-ins: this sample is the one before, scaled up.
        if previous is not None:
            change = float(np.mean(np.abs(grey - previous[3])))
            if change >= 3.0:
                scale, left = zoom_between(previous[3], grey)
                if scale >= PUNCH_MIN and left <= ZOOM_FIT:
                    punches.append((ms, scale))
        # Slow push-ins: a long shot's last sample is its first one, a little bigger.
        if shot_start is None or shot_start[0] != shot:
            if shot_start is not None and previous is not None and previous[0] - shot_start[1] >= PUSH_MIN_MS:
                pushes.append(_push(shot_start, previous, punches))
            shot_start = (shot, ms, grey)
        # The text in the picture, joined into blocks, followed from sample to sample.
        blocks = lines_and_blocks(burned_text.text_boxes(picture)) if burned_text.available() else []
        seen = set()
        for block in blocks:
            x, y, w, h = block["box"]
            if w < 0.04 * width or h < 0.012 * short:
                continue
            colours = block_colours(picture, block)
            match = None
            for graphic in open_graphics:
                if id(graphic) in seen:
                    continue
                if _iou(graphic.boxes[-1], block["box"]) >= MATCH_IOU:
                    match = graphic
                    break
            if match is not None:
                match.add(ms, block, colours)
                seen.add(id(match))
                continue
            before = ""
            if previous is not None and previous[4] == shot:
                ring = _ring(previous[1], block["box"])
                before = _hex(np.median(ring, axis=0)[::-1]) if ring is not None else ""
            graphic = _Graphic(ms, block, colours, before)
            open_graphics.append(graphic)
            seen.add(id(graphic))
        for graphic in list(open_graphics):
            if id(graphic) in seen:
                continue
            graphic.missed += 1
            if graphic.missed == 1 and _shot_of(cuts, graphic.last_ms) == shot:
                ring = _ring(picture, [int(v) for v in graphic.boxes[-1]])
                graphic.after = _hex(np.median(ring, axis=0)[::-1]) if ring is not None else ""
            if graphic.missed > MATCH_MISS:
                open_graphics.remove(graphic)
                done.append(graphic)
        older, previous = previous, (ms, picture, small, grey, shot)
    if previous is not None and shot_start is not None and previous[0] - shot_start[1] >= PUSH_MIN_MS:
        pushes.append(_push(shot_start, previous, punches))
    done += open_graphics
    if size is None:
        raise ReferenceError(f"{name or 'The video'} has no pictures Cutroom can read.")
    # A scene cut just where a graphic came or went may be the graphic itself (a big card on a flat stage): it
    # stays a cut only when most of the picture changed. Every other cut stays (a jump cut on a talking head
    # changes little of the picture and is still a cut).
    edges = [at for graphic in done for at in (graphic.start_ms, graphic.end_ms)]
    cuts = [cut for cut in cuts if not any(abs(cut - at) <= SAMPLE_MS for at in edges)
            or whole_change(smalls, cut)]
    return _assemble(done, duration_ms=duration_ms, cuts=cuts, size=size, soft=soft, punches=punches,
                     pushes=pushes, stage_votes=stage_votes, flat_share=flat_samples / max(1, samples_seen),
                     footage=footage, speech=speech, name=name)


def whole_change(smalls, cut_ms: int) -> bool:
    """Whether the picture really changed at a scene cut: the samples just before and after it differ in at least
    CUT_CELLS of a 4 x 4 grid (a big card coming in changes only its own cells). True when there are no samples."""
    np = _np()
    times = [ms for ms, _small in smalls]
    index = bisect.bisect_left(times, cut_ms)
    if index == 0 or index >= len(smalls):
        return True
    before, after = smalls[index - 1][1].astype(np.float32), smalls[index][1].astype(np.float32)
    height, width = before.shape[:2]
    changed = 0
    for row in range(4):
        for column in range(4):
            part = (slice(row * height // 4, (row + 1) * height // 4), slice(column * width // 4,
                                                                         (column + 1) * width // 4))
            changed += float(np.mean(np.abs(after[part] - before[part]))) > CELL_CHANGE
    return changed >= CUT_CELLS * 16


def _push(shot_start, last, punches) -> float:
    """The slow push-in of one shot (its scale, 1.0 for none); a shot with a punch-in has none."""
    _shot, start_ms, first = shot_start
    if any(start_ms < at <= last[0] for at, _scale in punches):
        return 1.0
    scale, left = zoom_between(first, last[3])
    return scale if 1.02 <= scale < 1.2 and left <= 0.6 else 1.0


def _card_of(graphic: _Graphic) -> str:
    """The card colour behind a graphic's words, or "" when the words sit on the picture itself: the place around
    the words is even and it changed when they came (or went)."""
    arounds = [colours["around"] for colours in graphic.colours if colours["around"]]
    evens = [colours["even"] for colours in graphic.colours if colours["around"]]
    if not arounds or _median(evens, 99.0) > 22.0:
        return ""
    around, _share = colour_vote(arounds)
    others = [colour for colour in (graphic.before, graphic.after) if colour]
    if not others:
        return around if _median(evens, 99.0) <= 8.0 else ""
    return around if max(distance(around, colour) for colour in others) >= CARD_CHANGE else ""


def _assemble(graphics, *, duration_ms, cuts, size, soft, punches, pushes, stage_votes, flat_share, footage, speech,
              name) -> dict:
    width, height = size
    short = min(width, height)
    minutes = max(1, duration_ms) / 60000
    graphics = [graphic for graphic in graphics if graphic.end_ms - graphic.start_ms >= MIN_GRAPHIC_MS]
    # Punch-ins that FFmpeg's scene score took for cuts are not cuts.
    cuts = [cut for cut in cuts if not any(abs(cut - at) <= SAMPLE_MS for at, _scale in punches)]
    # Dissolves the scene score missed are changes of shot too.
    shots_at = sorted(set(cuts) | {at for at in soft if all(abs(at - cut) > 700 for cut in cuts)})
    import style_profiles
    profile = style_profiles.profile_from_cuts(shots_at, duration_ms, source=name)
    # Captions: text that sits in one place most of the time, its pieces back to back.
    caption_zone, caption_items = "", []
    for zone in ("bottom", "middle", "top"):
        items = sorted((graphic for graphic in graphics
                        if zone_of((graphic.box()[1] + graphic.box()[3] / 2) / height) == zone),
                       key=lambda graphic: graphic.start_ms)
        if not items:
            continue
        cover = sum(graphic.end_ms - graphic.start_ms for graphic in items) / max(1, duration_ms)
        gaps = [later.start_ms - earlier.end_ms for earlier, later in zip(items, items[1:])]
        if cover >= CAPTION_COVER and (_median(gaps, 0.0) <= CAPTION_GAP_MS or len(items) == 1):
            caption_zone, caption_items = zone, items
            break
    others = sorted((graphic for graphic in graphics if graphic not in caption_items), key=lambda g: g.start_ms)

    def words(graphic) -> float:
        """About how many words a graphic shows: its letters (a letter about half as wide as tall, a word about
        5.5 letters with its space), at least the pieces its line was joined from, times its lines."""
        height_px = _median(graphic.heights, 1.0)
        letters = _median(graphic.widths, 0.0) / max(1.0, 0.5 * height_px)
        return max(1.0, letters / 5.5, _median(graphic.parts, 1.0)) * max(1.0, _median(graphic.lines, 1.0))
    holds = [graphic.end_ms - graphic.start_ms for graphic in others]
    gaps = [max(0, later.start_ms - earlier.end_ms) for earlier, later in zip(others, others[1:])]
    centres = [((box := graphic.box())[0] + box[2] / 2, box[1] + box[3] / 2) for graphic in others]
    cards = [_card_of(graphic) for graphic in others]
    texts = [colour_vote([c["text"] for c in graphic.colours])[0] for graphic in others]
    accents = [colour_vote([c["accent"] for c in graphic.colours if c["accent"]])[0] for graphic in others]
    stage, stage_share = colour_vote(stage_votes)
    stage = stage if flat_share >= STAGE_SHARE and stage_share >= 0.5 else ""
    card, _ = colour_vote([colour for colour in cards if colour])
    text, _ = colour_vote([colour for colour in texts if colour])
    accent = _accent([colour for colour in accents if colour] + [colour for colour in cards if colour], card, text,
                     stage, len(others))
    graphics_part = {
        "count": len(others), "per_min": round(len(others) / minutes, 2),
        "hold_ms": round(_median(holds)), "hold_p90_ms": round(_percentile(holds, 0.9)),
        "gap_ms": round(_median(gaps)) if gaps else 0, "gap_p10_ms": round(_percentile(gaps, 0.1)) if gaps else 0,
        "gap_p90_ms": round(_percentile(gaps, 0.9)) if gaps else 0,
        "zones": dict(Counter(zone_of(y / height) for _x, y in centres)),
        "sides": dict(Counter(side_of(x / width) for x, _y in centres)),
        "zone": _majority([zone_of(y / height) for _x, y in centres]),
        "side": _majority([side_of(x / width) for x, _y in centres]),
        "size": round(_median([_median(graphic.heights) / short for graphic in others]), 4),
        "lines": round(_median([_median(graphic.lines, 1.0) for graphic in others], 0.0), 1),
        "words": round(_median([words(graphic) for graphic in others], 0.0), 1),
        "with_card": round(sum(1 for colour in cards if colour) / len(others), 3) if others else 0.0,
        "first_ms": others[0].start_ms if others else None,
    }
    captions = {"present": bool(caption_items)}
    if caption_items:
        captions.update(zone=caption_zone, size=round(_median([_median(g.heights) / short for g in caption_items]), 4),
                        words=round(_median([words(graphic) for graphic in caption_items]), 1),
                        cover=round(sum(g.end_ms - g.start_ms for g in caption_items) / max(1, duration_ms), 3))
    events = sorted(set(shots_at) | {graphic.start_ms for graphic in others} | {graphic.end_ms for graphic in others}
                    | {at for at, _scale in punches})
    edges = [0, *[at for at in events if 0 < at < duration_ms], duration_ms]
    quiet = [later - earlier for earlier, later in zip(edges, edges[1:]) if later > earlier]
    transitions = len(shots_at)
    sound = _sound(speech, shots_at, duration_ms)
    shape = "vertical" if height > width * 1.1 else "landscape" if width > height * 1.1 else "square"
    return {
        "format": FORMAT, "version": VERSION, "source": name, "duration_ms": int(duration_ms),
        "width": int(width), "height": int(height), "orientation": shape,
        "shots": {**profile["shots"], "cuts_per_minute": profile["cuts_per_minute"]},
        "cut_ms": shots_at[:2000],
        "graphics": graphics_part, "captions": captions,
        "palette": {"stage": stage, "card": card, "text": text, "accent": accent},
        "zoom": {"punch_ins_per_min": round(len(punches) / minutes, 2),
                 "zoom_percent": round((_median([scale for _at, scale in punches], 1.0) - 1) * 100, 1),
                 "push_in_share": round(sum(1 for scale in pushes if scale > 1.0) / len(pushes), 3)
                 if pushes else 0.0, "punch_ms": [int(at) for at, _scale in punches][:500]},
        "transitions": {"soft": len([at for at in soft if any(abs(at - cut) <= 700 for cut in shots_at)]),
                        "all": transitions,
                        "soft_share": round(min(1.0, len(soft) / transitions), 3) if transitions else 0.0},
        # A change on screen: a cut, a graphic coming in, a punch-in (what style_teacher's pace counts).
        "changes_per_min": round((len(shots_at) + len(others) + len(punches)) / minutes, 2),
        "change_ms": round(_median(quiet)) if quiet else int(duration_ms),
        "quiet_p90_ms": round(_percentile(quiet, 0.9)) if quiet else int(duration_ms),
        "footage": {key: round(_median(values), 1) for key, values in footage.items()} if footage["saturation"]
        else {},
        "flat_share": round(flat_share, 3),
        "hook": {"text_ms": others[0].start_ms if others and others[0].start_ms <= 3000 else None,
                 "first_cut_ms": shots_at[0] if shots_at else None},
        "sound": sound,
    }


def _accent(candidates, card, text, stage, count) -> str:
    """One loud accent: a strong colour (saturation at least 0.45) that is not the card, the words or the stage,
    seen on at least a tenth of the graphics."""
    strong = [colour for colour in candidates if saturation(colour) >= 0.45 and
              all(not other or distance(colour, other) >= COLOUR_NEAR for other in (card, text, stage))]
    if not strong:
        return ""
    colour, _share = colour_vote(strong)
    near = sum(1 for item in strong if distance(item, colour) < COLOUR_NEAR)
    return colour if near >= max(1, 0.1 * count) else ""


def _sound(speech, cuts, duration_ms) -> dict:
    """Speech and music shares and the share of cuts made while someone speaks (speech_map's classes)."""
    if speech is None:
        return {}
    import speech_map
    classes = getattr(speech, "classes", None)
    classes = [int(value) for value in classes] if classes is not None else []  # A list or a numpy array.
    if not classes:
        return {}
    frame = speech_map.FRAME_MS
    talk = sum(1 for value in classes if value == speech_map.SPEECH) / len(classes)
    music = sum(1 for value in classes if value == speech_map.MUSIC) / len(classes)
    found = {"speech_share": round(talk, 3), "music_share": round(music, 3)}
    if talk >= 0.1 and cuts:
        inside = 0
        for cut in cuts:
            index = int(cut // frame)
            near = classes[max(0, index - 2):index + 3]
            inside += bool(near) and all(value == speech_map.SPEECH for value in near)
        found["cuts_in_speech"] = round(inside / len(cuts), 3)
    return found


def measure_video(path, *, cancel_event=None, crop=None) -> dict:
    """The measured style of one reference video (worker thread; three FFmpeg reads: the scene cuts, the pictures
    every SAMPLE_MS, the sound); only the ``crop`` box of the frame when one is given (crop_box: a showcase's
    edited panel). Raises ReferenceError in plain words."""
    from media_engine import MediaError, probe_media
    path = Path(path)
    try:
        info = probe_media(path, cancel_event=cancel_event)
    except MediaError as error:
        raise ReferenceError(f"{path.name} could not be read: {error}") from error
    if not info.has_video or not info.width or not info.height:
        raise ReferenceError(f"{path.name} has no picture to measure.")
    duration = int(info.duration_ms or 0)
    box = crop_box(crop, int(info.width), int(info.height))
    full_w, full_h = (box[2], box[3]) if box else (int(info.width), int(info.height))
    scale = SAMPLE_SIDE / min(full_w, full_h)
    width = max(2, int(round(full_w * min(1.0, scale) / 2)) * 2)
    height = max(2, int(round(full_h * min(1.0, scale) / 2)) * 2)
    # As style_profiles.profile_from_video: every real cut counts, a flash is not one.
    cuts = scene_cuts(path, box, cancel_event)
    speech = None
    if info.has_audio:
        try:
            import speech_map
            speech = speech_map.decode_and_analyse(path, cancel_event)
        except Exception as error:  # noqa: BLE001 - the style without the sound
            from media_engine import RenderCancelled
            if isinstance(error, RenderCancelled):
                raise
            speech = None
    measured = measure_samples(_decode(path, width, height, cancel_event, box), duration_ms=duration, cuts=cuts,
                               speech=speech, name=path.name)
    if box:
        measured["crop"] = list(box)
    return measured


# ----------------------------------------------------------------------------- many videos
def learn(videos, pictures=(), cancel_event=None, progress=None, crops=None, showcase: bool = False) -> dict:
    """Measure many reference videos (and pictures) for ONE style on this PC (worker thread), each separately: the
    result of style_profiles.learn_references (StyleProfileStore.learn_references takes it), every video's profile
    with its measured style under "brain". ``crops``: {video path or file name: crop box} for showcase videos
    (measure_video's crop); ``showcase``: the videos without a crop box are showcases, each measured on its edited
    panel (edited_panel). One unreadable file does not stop the rest; Cancel stops between files and inside a
    video."""
    crops = dict(crops or {})
    import style_profiles
    videos, pictures = [Path(v) for v in videos], [Path(p) for p in pictures]
    if len(videos) > style_profiles.MAX_REFERENCE_VIDEOS:
        raise ValueError(f"A style takes at most {style_profiles.MAX_REFERENCE_VIDEOS} reference videos "
                         f"({len(videos)} were chosen).")
    if len(pictures) > style_profiles.MAX_REFERENCE_PICTURES:
        raise ValueError(f"A style takes at most {style_profiles.MAX_REFERENCE_PICTURES} pictures "
                         f"({len(pictures)} were chosen).")
    if not videos:
        raise ValueError("Choose at least one reference video.")
    result = {"per_video": {}, "failures": {}, "looks": {}, "picture_failures": {}, "report": []}
    total = len(videos) + len(pictures)
    from media_engine import RenderCancelled
    for index, path in enumerate(videos + pictures):
        style_profiles._cancelled(cancel_event)
        is_video = index < len(videos)
        taken = set(result["per_video"]) | set(result["failures"]) if is_video else \
            set(result["looks"]) | set(result["picture_failures"])
        name = style_profiles._unique(path.name, taken)
        kind = "video" if is_video else "picture"
        try:
            if is_video:
                crop = crops.get(str(path), crops.get(path.name))
                if crop is None and showcase:
                    crop = edited_panel(path, cancel_event)
                measured = measure_video(path, cancel_event=cancel_event, crop=crop)
                measured["source"] = name
                profile = {"kind": "reference_video", "source": name, "duration_ms": measured["duration_ms"],
                           "cuts_per_minute": measured["shots"]["cuts_per_minute"],
                           "shots": {key: value for key, value in measured["shots"].items()
                                     if key != "cuts_per_minute"},
                           "shot_lengths_ms": _lengths(measured["cut_ms"], measured["duration_ms"]),
                           "brain": measured}
                result["per_video"][name] = profile
                words = style_profiles.video_words(profile) + "; " + short_words(measured)
            else:
                measured = style_profiles.measure_picture(path)
                measured["source"] = name
                result["looks"][name] = measured
                words = style_profiles.look_words(measured, heading=False)
            result["report"].append({"file": name, "kind": kind, "ok": True, "measured": words})
        except Exception as error:  # One unreadable file must not stop the rest.
            if isinstance(error, (RenderCancelled, InterruptedError)):
                raise
            reason = str(error)[:200] or type(error).__name__
            result["failures" if is_video else "picture_failures"][name] = reason
            words = f"could not be read: {reason}"
            result["report"].append({"file": name, "kind": kind, "ok": False, "measured": words})
        if progress:
            label = (f"Video {index + 1} of {len(videos)}" if is_video
                     else f"Picture {index - len(videos) + 1} of {len(pictures)}")
            progress(round((index + 1) * 100 / total), f"{label} ({name}): {words}.")
    return result


def _lengths(cuts, duration_ms) -> list[int]:
    edges = [0, *[cut for cut in cuts if 0 < cut < duration_ms], duration_ms]
    return [int(later - earlier) for earlier, later in zip(edges, edges[1:]) if later > earlier][:5000]


def pool(measures) -> dict:
    """One measured style from many videos' (measure_video): medians of the numbers, the majority of the places,
    the colours most videos share; "consistency" is how much the videos differ (0 = alike)."""
    measures = [item for item in measures if isinstance(item, dict) and item.get("format") == FORMAT]
    if not measures:
        raise ReferenceError("None of the videos could be measured.")

    def part(key, name, default=0.0):
        return _median([(item.get(key) or {}).get(name) for item in measures], default)
    weights_zone = Counter()
    weights_side = Counter()
    for item in measures:
        weights_zone.update(item["graphics"].get("zones") or {})
        weights_side.update(item["graphics"].get("sides") or {})
    with_captions = [item for item in measures if item["captions"].get("present")]
    medians = [item["shots"].get("median_ms") or 0 for item in measures if item["shots"].get("count")]
    rates = [item["graphics"]["per_min"] for item in measures]
    palette = {}
    for role in ("stage", "card", "text", "accent"):
        votes = [item["palette"].get(role) for item in measures]
        colour, share = colour_vote([vote for vote in votes if vote])
        shown = sum(1 for vote in votes if vote) / len(measures)
        palette[role] = colour if colour and shown >= 0.5 and share >= 0.5 else ""
    sounds = [item.get("sound") or {} for item in measures]
    in_speech = [sound.get("cuts_in_speech") for sound in sounds if sound.get("cuts_in_speech") is not None]
    footage = [item.get("footage") or {} for item in measures if item.get("footage")]
    return {
        "format": FORMAT, "version": VERSION, "videos": len(measures),
        "sources": [str(item.get("source") or "") for item in measures][:25],
        "duration_ms": round(_median(item["duration_ms"] for item in measures)),
        "orientation": _majority(item.get("orientation") for item in measures),
        "shots": {"median_ms": round(_median(medians)) if medians else 0,
                  "p10_ms": round(part("shots", "p10_ms")), "p90_ms": round(part("shots", "p90_ms")),
                  "spread": round(part("shots", "spread"), 3),
                  "cuts_per_minute": round(part("shots", "cuts_per_minute"), 2)},
        "graphics": {"per_min": round(_median(rates), 2), "hold_ms": round(part("graphics", "hold_ms")),
                     "hold_p90_ms": round(part("graphics", "hold_p90_ms")),
                     "gap_ms": round(part("graphics", "gap_ms")), "gap_p10_ms": round(part("graphics", "gap_p10_ms")),
                     "gap_p90_ms": round(part("graphics", "gap_p90_ms")),
                     "zone": weights_zone.most_common(1)[0][0] if weights_zone else "",
                     "side": weights_side.most_common(1)[0][0] if weights_side else "",
                     "size": round(part("graphics", "size"), 4), "words": round(part("graphics", "words"), 1),
                     "with_card": round(part("graphics", "with_card"), 3),
                     "title_early": round(sum(1 for item in measures if item["hook"].get("text_ms") is not None)
                                          / len(measures), 3)},
        "captions": ({"present": True, "zone": _majority(item["captions"]["zone"] for item in with_captions),
                      "size": round(_median(item["captions"]["size"] for item in with_captions), 4),
                      "words": round(_median(item["captions"]["words"] for item in with_captions), 1)}
                     if len(with_captions) * 2 > len(measures) else {"present": False}),
        "palette": palette,
        "zoom": {"punch_ins_per_min": round(part("zoom", "punch_ins_per_min"), 2),
                 "zoom_percent": round(part("zoom", "zoom_percent"), 1),
                 "push_in_share": round(part("zoom", "push_in_share"), 3)},
        "transitions": {"soft_share": round(part("transitions", "soft_share"), 3)},
        "changes_per_min": round(_median(item["changes_per_min"] for item in measures), 2),
        "change_ms": round(_median(item["change_ms"] for item in measures)),
        "quiet_p90_ms": round(_median(item["quiet_p90_ms"] for item in measures)),
        "footage": {key: round(_median(item.get(key) for item in footage), 1)
                    for key in ("saturation", "warmth", "brightness")} if footage else {},
        "hook": {"title_early": round(sum(1 for item in measures if item["hook"].get("text_ms") is not None)
                                      / len(measures), 3)},
        "sound": ({"speech_share": round(_median(sound.get("speech_share") for sound in sounds if sound), 3),
                   "music_share": round(_median(sound.get("music_share") for sound in sounds if sound), 3),
                   **({"cuts_in_speech": round(_median(in_speech), 3)} if in_speech else {})}
                  if any(sounds) else {}),
        "consistency": {"shots": round(statistics.pstdev(medians) / statistics.fmean(medians), 3)
                        if len(medians) > 1 and statistics.fmean(medians) else 0.0,
                        "graphics": round(statistics.pstdev(rates) / statistics.fmean(rates), 3)
                        if len(rates) > 1 and statistics.fmean(rates) else 0.0},
    }


# ----------------------------------------------------------------------------- the parts of a style
def sure(measured: dict, spread: float = 0.0) -> float:
    """How sure a measured part is: 3 or more alike videos "sure" (0.85), 2 or a mixed set "fairly sure" (0.7),
    one video 0.6."""
    videos = int(measured.get("videos") or 1)
    if videos >= 3 and spread <= 0.35:
        return 0.85
    return 0.7 if videos >= 2 else 0.6


def _size_word(share: float) -> str:
    return "small" if share < 0.045 else "medium" if share < 0.075 else "large"


def values(measured: dict) -> tuple[dict, dict, dict]:
    """(component -> {field: value} in style_teacher's SPECS, component -> how sure, component -> a note in plain
    words) from a measured style (pool or measure_video). Only what the references really show is given; every
    other part keeps the base style."""
    if "videos" not in measured:  # One video's numbers: pooled alone.
        measured = pool([measured])
    found, confidence, notes = {}, {}, {}
    count = int(measured.get("videos") or 1)
    videos = f"{count} reference video{'s' if count != 1 else ''}"
    spread = (measured.get("consistency") or {}).get("shots", 0.0)
    graphic_spread = (measured.get("consistency") or {}).get("graphics", 0.0)
    shots, graphics = measured.get("shots") or {}, measured.get("graphics") or {}
    changes = float(measured.get("changes_per_min") or 0)
    if changes > 0:
        found["pace"] = {"change_ms": int(max(300, min(60000, round(60000 / changes / 50) * 50)))}
        confidence["pace"] = sure(measured, spread)
        line = f"The {videos} change something on screen about {changes:.0f} times a minute"
        if shots.get("median_ms"):
            line += f"; a typical shot lasts {shots['median_ms'] / 1000:.1f} s"
        speech = (measured.get("sound") or {}).get("cuts_in_speech")
        if speech is not None:
            line += f"; {speech:.0%} of the cuts are made while someone speaks"
        notes["pace"] = line + "."
    per_min = float(graphics.get("per_min") or 0)
    kinds = []
    if per_min > 0:
        if graphics.get("with_card", 0) >= 0.4:
            kinds.append("cards")
        if 0 < graphics.get("words", 0) <= 3.5:
            kinds.append("key_words")
        if graphics.get("title_early", 0) >= 0.5:
            kinds.append("title")
        if graphics.get("zone") == "bottom" and graphics.get("side") in ("left", "right"):
            kinds.append("lower_third")
        density = "heavy" if per_min >= 12 else "medium" if per_min >= 6 else "light"
        found["graphics"] = {"kinds": kinds, "density": density}
        found["text"] = {"position": graphics.get("zone") or "auto", "side": graphics.get("side") or "auto",
                         "size": _size_word(float(graphics.get("size") or 0)),
                         "per_min": int(max(0, min(60, round(per_min)))),
                         "hold_ms": int(max(0, min(20000, graphics.get("hold_ms") or 0)))}
        for key in ("graphics", "text"):
            confidence[key] = sure(measured, graphic_spread)
        notes["text"] = (f"Measured in the {videos}: about {per_min:.0f} graphics a minute, each on screen about "
                         f"{(graphics.get('hold_ms') or 0) / 1000:.1f} s, mostly at the {graphics.get('zone')} "
                         f"({graphics.get('side')}).")
    elif measured.get("graphics") is not None:
        found["graphics"] = {"kinds": [], "density": "none"}
        confidence["graphics"] = sure(measured, graphic_spread)
        notes["graphics"] = f"The {videos} show no text graphics."
    palette = measured.get("palette") or {}
    look = {}
    for role, field_name in (("stage", "stage"), ("card", "paper"), ("text", "headline_colour"),
                             ("accent", "accent")):
        if palette.get(role):
            look[field_name] = palette[role]
    if look:
        look["base"] = "clean_cards"
        found["look"] = look
        confidence["look"] = sure(measured)
        notes["look"] = "Colours measured in the references: " + ", ".join(
            f"{words} {palette[role]}" for role, words in (("stage", "background"), ("card", "cards"),
                                                           ("text", "words"), ("accent", "accent"))
            if palette.get(role)) + ". The fonts keep the base style's (a font cannot be measured)."
    captions = measured.get("captions") or {}
    talk = float((measured.get("sound") or {}).get("speech_share") or 0)
    if captions.get("present"):
        words = float(captions.get("words") or 0)
        found["captions"] = {"style": "word" if words <= 1.5 else "phrase" if words <= 5 else "sentence",
                             "position": {"top": "upper", "middle": "middle"}.get(captions.get("zone"), "lower"),
                             "size": _size_word(float(captions.get("size") or 0))}
        confidence["captions"] = sure(measured)
    elif talk >= 0.3:
        found["captions"] = {"style": "none"}
        confidence["captions"] = sure(measured)
        notes["captions"] = f"The {videos} have speech but no captions."
    zoom = measured.get("zoom") or {}
    if zoom:
        punch = float(zoom.get("punch_ins_per_min") or 0)
        found["framing"] = {"per_min": int(max(0, min(12, round(punch)))),
                            "zoom_percent": int(max(0, min(30, round(zoom.get("zoom_percent") or 0))))
                            if punch else 0,
                            "push_in": float(zoom.get("push_in_share") or 0) >= 0.3}
        confidence["framing"] = sure(measured) - 0.05  # A zoom is harder to see than a cut.
    transitions = measured.get("transitions") or {}
    if "soft_share" in transitions and shots.get("median_ms"):
        found["transitions"] = {"kind": "soft" if transitions["soft_share"] >= 0.3 else "cut"}
        confidence["transitions"] = sure(measured, spread)
    footage = measured.get("footage") or {}
    if footage:
        sat, warm = float(footage.get("saturation", 30)), float(footage.get("warmth", 0))
        found["colour"] = {"grade": "black_white" if sat < 6 else "warm" if warm > 8 else "cool" if warm < -8
                           else "vivid" if sat > 50 else "natural"}
        confidence["colour"] = 0.6
    if (measured.get("hook") or {}).get("title_early", 0) >= 0.5:
        found["hook"] = {"kind": "title_text", "seconds": 3}
        confidence["hook"] = sure(measured)
    length = int(round((measured.get("duration_ms") or 0) / 1000))
    if length:
        shape = measured.get("orientation")
        platform = "shorts" if shape == "vertical" and length <= 180 else "youtube_long" \
            if shape == "landscape" and length >= 180 else "any"
        found["structure"] = {"platform": platform, "length_s": int(min(7200, length))}
        confidence["structure"] = sure(measured)
    music = float((measured.get("sound") or {}).get("music_share") or 0)
    if music >= 0.25:
        found["sound"] = {"bed": "nasheed"}
        confidence["sound"] = 0.6
        notes["sound"] = ("The references have music under the voice. Your rule: no ordinary music, so a nasheed "
                          "(voice only) is used instead; correct this line for natural sound.")
    return found, confidence, notes


def words(measured: dict) -> list[str]:
    """The measured style in plain lines (the report after learning)."""
    shots, graphics = measured.get("shots") or {}, measured.get("graphics") or {}
    palette, zoom = measured.get("palette") or {}, measured.get("zoom") or {}
    lines = [f"Measured in {measured.get('videos', 1)} video(s), about {(measured.get('duration_ms') or 0) / 1000:.0f}"
             f" s each, {measured.get('orientation') or '?'}."]
    if shots.get("median_ms"):
        lines.append(f"Pace: a typical shot {shots['median_ms'] / 1000:.1f} s, {shots.get('cuts_per_minute', 0):.0f} "
                     f"cuts a minute; something changes on screen {measured.get('changes_per_min', 0):.0f} times a "
                     "minute.")
    if graphics.get("per_min"):
        lines.append(f"Graphics: {graphics['per_min']:.0f} a minute, each about {graphics['hold_ms'] / 1000:.1f} s, "
                     f"at the {graphics.get('zone')} ({graphics.get('side')}), "
                     f"{_size_word(float(graphics.get('size') or 0))} letters"
                     + (", on cards" if graphics.get("with_card", 0) >= 0.4 else "") + ".")
    else:
        lines.append("Graphics: none found.")
    colours = [f"{words_} {palette[role]}" for role, words_ in (("stage", "background"), ("card", "cards"),
                                                                ("text", "words"), ("accent", "accent"))
               if palette.get(role)]
    if colours:
        lines.append("Colours: " + ", ".join(colours) + ".")
    captions = measured.get("captions") or {}
    lines.append(f"Captions: at the {captions.get('zone')}, about {captions.get('words', 0):.0f} words."
                 if captions.get("present") else "Captions: none found.")
    if zoom:
        lines.append(f"Zooms: {zoom.get('punch_ins_per_min', 0):.1f} punch-ins a minute"
                     + (", slow push-ins" if zoom.get("push_in_share", 0) >= 0.3 else "") + ".")
    share = (measured.get("transitions") or {}).get("soft_share")
    if share is not None:
        lines.append("Transitions: " + ("soft fades." if share >= 0.3 else "clean cuts."))
    return lines


def short_words(measured: dict) -> str:
    """One video's graphics in a few words (the Learn report's line for each file)."""
    graphics = measured.get("graphics") or {}
    if not graphics.get("count"):
        return "no text graphics"
    return (f"{graphics['per_min']:.0f} graphics a minute, about {graphics['hold_ms'] / 1000:.1f} s each, at the "
            f"{graphics.get('zone')}")


# ----------------------------------------------------------------------------- saving
def breakdown(measured: dict, description: str = "", *, model=None):
    """The measured style as a style_teacher.Breakdown: the owner's words first (they win), the measurements for
    every part they did not speak about, the base style for the rest."""
    import style_teacher
    return style_teacher.teach(description, measured=measured, model=model)


def save(name: str, result: dict, data_dir, *, instructions: str = "", model=None) -> dict:
    """Learn the style ``name`` from learn()'s result in the data folder: the Learn style (style_profiles, a new
    version with every reference's measurements in its library folder), then the taught style (style_teacher:
    the playbook, the motion look, the Style DNA and the measurements; a new version, the Learn style gets it too).
    Returns {"name", "version", "playbook", "path", "profile_version", "profile" (the combined Learn profile),
    "measured", "breakdown"}; without measured videos (an older result) only the Learn style is made and
    "playbook" is ""."""
    import style_profiles
    import style_teacher
    data_dir = Path(data_dir)
    store = style_profiles.StyleProfileStore(data_dir / "style_profiles")
    profile_version, combined = store.learn_references(name, result, instructions)
    measures = [profile.get("brain") for profile in (result.get("per_video") or {}).values()]
    measures = [item for item in measures if isinstance(item, dict) and item.get("format") == FORMAT]
    found = {"name": name, "version": 0, "playbook": "", "path": "", "profile_version": profile_version,
             "profile": combined, "measured": {}, "breakdown": None}
    if not measures:
        return found
    measured = pool(measures)
    taught = breakdown(measured, instructions or "", model=model)
    saved = style_teacher.TaughtStyles(data_dir / "styles").save(name, taught, profiles=store)
    return {**found, **saved, "measured": measured, "breakdown": taught}


# ----------------------------------------------------------------------------- showcase videos
def edited_panel(path, cancel_event=None, *, seconds: int = 40) -> tuple[int, int, int, int] | None:
    """The edited panel of a showcase video (the raw clip small beside the edit, a collage of phone frames, a
    timeline strip below), in the video's pixels (x, y, w, h): the biggest part of the picture that moves in the
    first ``seconds``. None when that is (nearly) the whole frame - an ordinary video."""
    np = _np()
    import cv2
    from media_engine import probe_media
    info = probe_media(Path(path), cancel_event=cancel_event)
    if not info.width or not info.height:
        return None
    scale = 160 / min(info.width, info.height)
    width = max(2, int(round(info.width * scale / 2)) * 2)
    height = max(2, int(round(info.height * scale / 2)) * 2)
    greys = []
    for ms, picture in _decode(path, width, height, cancel_event):
        if ms > seconds * 1000:
            break
        greys.append(cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY).astype(np.float32))
    if len(greys) < 4:
        return None
    moving = (np.stack(greys).std(axis=0) > 6).astype(np.uint8) * 255
    moving = cv2.morphologyEx(moving, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    moving = cv2.morphologyEx(moving, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    count, _labels, stats, _centres = cv2.connectedComponentsWithStats(moving)
    parts = [stats[index] for index in range(1, count) if stats[index][4] > 0.03 * width * height]
    if not parts:
        return None
    x, y, w, h, _area = max(parts, key=lambda part: part[4])
    if w * h >= 0.85 * width * height:
        return None
    return crop_box((x / width, y / height, w / width, h / height), int(info.width), int(info.height))


__all__ = ["FORMAT", "ReferenceError", "block_colours", "blend_share", "breakdown", "colour_vote", "crop_box",
           "edited_panel", "learn",
           "lines_and_blocks", "measure_samples", "measure_video", "pool", "save", "short_words", "values", "words",
           "zoom_between"]
