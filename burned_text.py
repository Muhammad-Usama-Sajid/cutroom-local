"""Text burned into the picture (plan v2 B6, section 6.5 row 8): where the footage already shows words - a
lower third of the original broadcast, a sign, a slide, a channel's own captions - so Cutroom's captions and
titles are not placed over them.

No model and no download. (OpenCV's MSER finds no regions at all in this OpenCV 5.0 build, so the classic
gradient method is used.) The picture's morphological gradient is thresholded and closed along the rows, which
joins the letters of a line into one blob; a blob is a line of text when it is wider than tall, dense with edges,
and holds at least MIN_LETTERS letters: connected parts of one brightness (Otsu inside the blob) of a similar
height and an even stroke width (the distance transform), the way a letter differs from a leaf or an edge.
boxes_under() renders the picture UNDER the graphics at a timeline time (the timeline without its graphic clips,
as vision.frame_luma does) and gives the lines in canvas pixels.
"""

from __future__ import annotations

from pathlib import Path
import uuid

import media_engine as engine

RENDER_HEIGHT = 540           # The picture under the graphics is rendered this high for the search.
MIN_LETTER_PX = 7             # Letters smaller than this (at the search size) are not read as text ...
MAX_LETTER_SHARE = 0.2        # ... nor letters taller than this share of the picture.
MIN_LETTERS = 3               # A line holds at least this many letters.
MIN_EDGE_FILL = 0.2           # A line's box is at least this full of edges.
STROKE_SPREAD = 0.5           # Letters' stroke widths vary at most this much (std / mean) along a line.
_CACHE: dict = {}             # (visual frame identity, canvas size) -> boxes in canvas pixels


def available() -> bool:
    try:
        import cv2  # noqa: F401
        import numpy  # noqa: F401
    except ImportError:
        return False
    return True


def _gray(picture):
    import cv2
    import numpy as np
    array = np.asarray(picture)
    if array.ndim == 3:
        array = cv2.cvtColor(np.ascontiguousarray(array[:, :, :3]), cv2.COLOR_BGR2GRAY)
    return np.ascontiguousarray(array.astype(np.uint8))


def _candidates(cv2, np, gray):
    """Boxes (x, y, w, h) of edge-dense blobs that could be lines of text."""
    height, width = gray.shape
    gradient = cv2.morphologyEx(gray, cv2.MORPH_GRADIENT, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
    _level, edges = cv2.threshold(gradient, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    if _level < 24:   # A nearly flat picture: Otsu would split its noise.
        _level, edges = cv2.threshold(gradient, 24, 255, cv2.THRESH_BINARY)
    reach = max(5, height // 60)
    joined = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (reach, 1)))
    # Outer boundaries only (two-level hierarchy): a line inside a dark band is its own blob, a letter's hole not.
    contours, hierarchy = cv2.findContours(joined, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    boxes = []
    for index, contour in enumerate(contours):
        if hierarchy is not None and int(hierarchy[0][index][3]) != -1:
            continue
        x, y, w, h = cv2.boundingRect(contour)
        if not MIN_LETTER_PX <= h <= MAX_LETTER_SHARE * height * 1.3 or w < 2 * h:
            continue
        if float(edges[y:y + h, x:x + w].mean()) / 255.0 < MIN_EDGE_FILL:
            continue
        boxes.append((x, y, w, h))
    return boxes


def _letters_in(cv2, np, crop):
    """The letters of a candidate line: (x, y, w, h, stroke) inside the crop, of the polarity with more of them."""
    height = crop.shape[0]
    _level, binary = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    best = []
    for image in (binary, 255 - binary):
        count, labels, stats, _centres = cv2.connectedComponentsWithStats(image, connectivity=8)
        letters = []
        for label in range(1, count):
            x, y, w, h, area = (int(value) for value in stats[label])
            if not max(MIN_LETTER_PX, 0.35 * height) <= h <= height or w > 1.6 * h or w < 1:
                continue
            if x == 0 and w == crop.shape[1]:
                continue   # The line's own background band.
            fill = area / float(w * h)
            if not 0.12 <= fill <= 0.9:
                continue
            blob = (labels[y:y + h, x:x + w] == label).astype(np.uint8) * 255
            blob = cv2.copyMakeBorder(blob, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0)
            stroke = 2.0 * float(cv2.distanceTransform(blob, cv2.DIST_L2, 3).max())
            if stroke <= 0 or stroke > 0.45 * h:
                continue   # A filled blob (a dot, a ball, a face) is no letter.
            letters.append((x, y, w, h, stroke))
        if len(letters) > len(best):
            best = letters
    return best


def text_boxes(picture) -> list[tuple[int, int, int, int]]:
    """The lines of text in a picture (a BGR or grey array) as (x, y, w, h) in its pixels, top to bottom."""
    import cv2
    import numpy as np
    gray = _gray(picture)
    boxes = []
    for x, y, w, h in _candidates(cv2, np, gray):
        pad = max(1, h // 6)
        top, left = max(0, y - pad), max(0, x - pad)
        crop = gray[top:y + h + pad, left:x + w + pad]
        letters = _letters_in(cv2, np, crop)
        if len(letters) < MIN_LETTERS:
            continue
        heights = np.array([item[3] for item in letters], dtype=np.float32)
        strokes = np.array([item[4] for item in letters], dtype=np.float32)
        if float(heights.max()) > 2.5 * float(np.median(heights)):
            continue
        if float(strokes.std()) > STROKE_SPREAD * float(strokes.mean()):
            continue
        x0 = min(item[0] for item in letters) + left
        y0 = min(item[1] for item in letters) + top
        x1 = max(item[0] + item[2] for item in letters) + left
        y1 = max(item[1] + item[3] for item in letters) + top
        boxes.append((int(x0), int(y0), int(x1 - x0), int(y1 - y0)))
    return sorted(boxes, key=lambda box: (box[1], box[0]))


def boxes_under(project, at_ms: int, *, folder=None, height: int = RENDER_HEIGHT, cancel_event=None):
    """The burned-in text of the picture UNDER the graphics at a timeline time, as canvas boxes (x, y, w, h): the
    timeline rendered without its graphic clips (media_engine.render_frame), searched with text_boxes, cached by
    that render's identity. [] where no picture shows (or OpenCV is missing)."""
    if not available():
        return []
    import cv2
    import vision
    from frame_identity import visual_frame_identity
    at_ms = max(0, int(at_ms))
    under = vision._without_graphics(project)
    if not vision._shows_picture(under, at_ms):
        return []
    identity, _description = visual_frame_identity(under, at_ms, height=height)
    key = (identity, int(project.width), int(project.height))
    if key in _CACHE:
        return list(_CACHE[key])
    import tempfile
    folder = Path(folder) if folder else Path(tempfile.gettempdir()) / "cutroom-burned-text"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{uuid.uuid4().hex}.png"
    try:
        engine.render_frame(under, at_ms, target, height=height, cancel_event=cancel_event, overwrite=True)
        picture = cv2.imread(str(target), cv2.IMREAD_COLOR)
    finally:
        target.unlink(missing_ok=True)
    if picture is None:
        raise engine.MediaError("The picture under the graphics could not be read back.")
    rate = float(project.height) / picture.shape[0]
    boxes = [(round(x * rate, 1), round(y * rate, 1), round(w * rate, 1), round(h * rate, 1))
             for x, y, w, h in text_boxes(picture)]
    if len(_CACHE) > 512:
        _CACHE.clear()
    _CACHE[key] = boxes
    return list(boxes)


def finder(folder=None):
    """A ctx["burned_text"] function for rules_engine: (project, at_ms) -> canvas boxes, None when the frame could
    not be rendered (an unknown frame is not a finding)."""
    def find(project, at_ms):
        try:
            return boxes_under(project, at_ms, folder=folder)
        except Exception:  # noqa: BLE001 - the check never blocks a run
            return None
    return find
