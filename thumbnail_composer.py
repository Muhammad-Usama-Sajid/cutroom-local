"""The thumbnail composer (Phase E rank 21; docs/research/deep-2026-11-13/README.md, report 06 section 2.5): three
designed thumbnails of a video from its own frames, for YouTube Studio's "Test & Compare" (up to three thumbnails;
desktop Studio only, not in the Data API) - 1280 x 720 for a landscape video, 1080 x 1920 for a Short's cover.

1. The frames (``pick_frames``): the candidate pictures (the Publish step renders them from the timeline at the
   thumbnail scores' best times) are rated on sharpness (the variance of the Laplacian), contrast and exposure;
   with a face detector (YuNet when its model is on this PC, or a test's stand-in, the rows of vision.VisionStore)
   a face looking at the camera (rules_engine.face_turn: the nose between the eyes, halfway to the mouth) counts
   for the frame, a face turned away less, and closed eyes (a blink: no dark pupil against the white of the eye in
   either eye's patch - a heuristic, ``eye_openness``) against it. Without a detector: sharpness, contrast and
   exposure only. ``no_faces`` (owner question 16: no-face layouts first for recitation) prefers frames without a
   face and leaves the person out of the picture.
2. The picture (``compose``): the subject cut out (subject_isolation.cut_out_still: the person model when this PC
   has it, else the object way - used only when it is a clear subject, 5-60 % of the frame) over the frame blurred
   and darkened, over the Brand Kit's background colour, or over the frame shaded towards the title; the title in
   the kit's thumbnail font and colour with an outline, Urdu / Arabic shaped right to left by graphics_renderer
   (Qt's text layout, the same path as every caption; for Urdu Noto Nastaliq Urdu, which ships with Cutroom, unless
   the kit's font is a Nastaliq; for Arabic a Naskh font when the kit's font has no Arabic letters), fitted to its box; the kit's logo small in a corner. Without a usable cut-out the title
   sits on a panel of the kit's background colour over the shaded frame.
3. Three variants that differ strongly (A / B / C: a different frame, layout and background - near-identical
   variants give Test & Compare no winner): subject left, subject right, a centred title.
4. The readability check (``readability``): the title's letters at least MIN_PREVIEW_TEXT_PX high at the smallest
   preview (168 x 94 for landscape, PREVIEW), a contrast of 4.5:1 (rules_engine.contrast_ratio, WCAG) against the
   picture under the text or against its outline, at most MAX_TITLE_WORDS words, and (landscape) nothing in the
   bottom-right corner where YouTube shows the video's length.
5. Saved as PNG, or JPEG when the PNG is over the platform's limit (``limit_bytes``: the caller passes the
   platform's figure, platforms.YOUTUBE_RULES - 50 MB since 14 September 2026).

The Islamic rules: no picture is generated - every variant is built from the owner's own frames (the Publish step
leaves out the times where a generated Asset Hub picture shows); no generated people. Needs OpenCV (numpy) and the
Qt application for the text.
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import re
import uuid

LABELS = ("A", "B", "C")
LAYOUTS = ("subject_left", "subject_right", "title_centre")
BACKGROUNDS = ("blur", "brand", "shade")
SIZES = {"landscape": (1280, 720), "vertical": (1080, 1920)}
# The smallest place a thumbnail is seen: YouTube's sidebar / search on a desktop (168 x 94, report 06 section 2.5);
# for a Short's cover the shelf tile, about 108 x 192 (Cutroom's own figure, not a platform fact).
PREVIEW = {"landscape": (168, 94), "vertical": (108, 192)}
MIN_PREVIEW_TEXT_PX = 10.0       # The title's font at the preview size (Cutroom's own rule: 76 px at 1280 wide).
CONTRAST_MIN = 4.5               # WCAG AA, as rules_engine's readability rule.
MIN_OUTLINE_PREVIEW_PX = 0.5     # An outline thinner than this at the preview size does not count for contrast.
MAX_TITLE_WORDS = 5
BADGE = (0.80, 0.84)             # Landscape: YouTube's length badge sits right of 80 % and below 84 % of the picture.
FACE_SIZE = 320                  # The face detector sees the frame with its longer side this long (vision.FACE_SIZE).
MAX_TURN, NOD_LOW, NOD_HIGH = 0.12, 0.2, 0.75   # rules_engine's look-away limits (starter.vision.look_away).
BLINK_OPENNESS = 0.22            # Both eyes' openness under this: the eyes look closed.
CUTOUT_SHARE = (0.05, 0.60)      # An object cut-out is used when it covers this share of the frame.
# Noto Nastaliq Urdu (the default Urdu font, decision 43), Noto Naskh Arabic and Amiri ship with Cutroom (fonts.py).
URDU_FONTS = ("Noto Nastaliq Urdu", "Gulzar", "Urdu Typesetting")   # Jameel Noori Nastaleeq's licence: unclear (Q19).
ARABIC_FONTS = ("Noto Naskh Arabic", "Amiri", "Arabic Typesetting", "Traditional Arabic", "Segoe UI")
URDU_LETTERS = set("ٹڈڑںےۓھہۃ")
DEFAULT_COLORS = {"background": "#101418", "text": "#ffffff", "accent": "#ffd400"}   # brand_kit.new_kit's.
_RTL = re.compile(r"[֐-ࣿיִ-﷿ﹰ-ﻼ]")


class ThumbnailError(ValueError):
    """A thumbnail could not be made; safe to show."""


# ----------------------------------------------------------------------------- the title
def short_title(title: str, max_words: int = MAX_TITLE_WORDS) -> str:
    """A thumbnail's short text from the video's title: what comes before " | " / " - " / ":" (a channel name or a
    subtitle), brackets dropped, at most ``max_words`` words. The owner edits it."""
    text = re.sub(r"\s+", " ", str(title or "")).strip()
    text = re.sub(r"[\(\[\{].*?[\)\]\}]", "", text).strip()
    for mark in (" | ", " - ", " – ", ": "):
        head = text.split(mark, 1)[0].strip()
        if len(head.split()) >= 2:
            text = head
    return " ".join(text.split()[:max_words])


def is_rtl(text: str) -> bool:
    """Whether the text holds Urdu, Arabic or Hebrew letters (laid out right to left)."""
    return _RTL.search(str(text or "")) is not None


def _families() -> set[str]:
    """The fonts Qt has, Cutroom's own (fonts.py: Noto Nastaliq Urdu, Noto Naskh Arabic, Amiri ...) included."""
    import fonts
    from PySide6.QtGui import QFontDatabase
    fonts.register()
    return set(QFontDatabase.families())


def _has_arabic(family: str) -> bool:
    from PySide6.QtGui import QFontDatabase
    return QFontDatabase.WritingSystem.Arabic in QFontDatabase.writingSystems(family)


def title_font(kit: dict | None, text: str) -> str:
    """The title's font family: the Brand Kit's thumbnail font (its file registered), else Segoe UI; for Urdu /
    Arabic text whose kit font has no Arabic letters, the first installed of URDU_FONTS (Urdu letters) or
    ARABIC_FONTS - Qt's own fallback otherwise."""
    family = "Segoe UI"
    if kit:
        role = ((kit.get("styles") or {}).get("thumbnail") or {}).get("font") or "heading"
        font = (kit.get("fonts") or {}).get(role) or {}
        family = str(font.get("family") or family)
        if font.get("file") and Path(str(font["file"])).is_file():
            try:
                import brand_kit
                brand_kit.register_fonts([Path(str(font["file"]))])
            except (ImportError, OSError, RuntimeError):
                pass
    if not is_rtl(text):
        return family
    urdu = bool(set(text) & URDU_LETTERS)
    nastaliq = re.search(r"nasta(li|lee)q", family, re.IGNORECASE) is not None
    if (urdu and not nastaliq) or not _has_arabic(family):
        installed = _families()
        wanted = URDU_FONTS + ARABIC_FONTS if urdu else ARABIC_FONTS + URDU_FONTS
        found = next((name for name in wanted if name in installed), "")
        if found and (urdu or not _has_arabic(family)):
            family = found
    return family


def kit_colors(kit: dict | None) -> dict:
    """{"background", "text", "accent"} of the kit's thumbnail style (brand_kit STYLE_DEFAULTS["thumbnail"])."""
    if not kit:
        return dict(DEFAULT_COLORS)
    colors = kit.get("colors") or {}
    style = (kit.get("styles") or {}).get("thumbnail") or {}
    found = {}
    for key, role in (("background", style.get("background") or "background"), ("text", style.get("color") or "text"),
                      ("accent", style.get("accent") or "accent")):
        value = str(colors.get(role) or DEFAULT_COLORS[key])
        found[key] = value if re.fullmatch(r"#[0-9a-fA-F]{6}", value) else DEFAULT_COLORS[key]
    return found


def kit_logo(kit: dict | None) -> Path | None:
    """The kit's logo picture (primary, else icon) when it is a picture file on this PC."""
    for role in ("primary", "icon"):
        record = ((kit or {}).get("logos") or {}).get(role)
        if isinstance(record, dict) and record.get("media_type") == "Image" and record.get("file"):
            path = Path(str(record["file"]))
            if path.is_file():
                return path
    return None


# ----------------------------------------------------------------------------- pictures
def read_picture(path, flags=None):
    """A picture file as an OpenCV array (any Windows path); None when unreadable."""
    import cv2
    import numpy as np
    try:
        data = np.fromfile(str(path), dtype=np.uint8)
    except OSError:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR if flags is None else flags) if data.size else None


def save_picture(picture, target, *, limit_bytes: int) -> Path:
    """Write a BGR picture as PNG; over ``limit_bytes`` as JPEG (quality 92 down to 52) instead. Returns the file
    written; ThumbnailError when even the smallest JPEG is over the limit."""
    import cv2
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    ok, data = cv2.imencode(".png", picture)
    suffix = ".png"
    quality = 92
    while ok and len(data) > int(limit_bytes):
        if quality < 52:
            raise ThumbnailError(f"The thumbnail stays over {int(limit_bytes):,} bytes even as a JPEG.")
        ok, data = cv2.imencode(".jpg", picture, [cv2.IMWRITE_JPEG_QUALITY, quality])
        suffix, quality = ".jpg", quality - 10
    if not ok:
        raise ThumbnailError("The thumbnail could not be encoded.")
    final = target.with_suffix(suffix)
    for other in (target.with_suffix(".png"), target.with_suffix(".jpg")):
        if other != final:
            other.unlink(missing_ok=True)
    temporary = final.with_name(f".{final.stem}.{uuid.uuid4().hex}{suffix}")
    temporary.write_bytes(data.tobytes())
    os.replace(temporary, final)
    return final


def _cover(picture, width: int, height: int):
    """The picture scaled to cover width x height, centred and cropped."""
    import cv2
    rows, columns = picture.shape[:2]
    scale = max(width / columns, height / rows)
    size = (max(width, round(columns * scale)), max(height, round(rows * scale)))
    scaled = cv2.resize(picture, size, interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
    left, top = (size[0] - width) // 2, (size[1] - height) // 2
    return scaled[top:top + height, left:left + width], scale, left, top


def _hex_bgr(colour: str):
    text = colour.lstrip("#")
    return [int(text[4:6], 16), int(text[2:4], 16), int(text[0:2], 16)]


def _bgr_hex(values) -> str:
    blue, green, red = (max(0, min(255, int(round(float(value))))) for value in values[:3])
    return f"#{red:02x}{green:02x}{blue:02x}"


# ----------------------------------------------------------------------------- rating the frames
def measure(picture) -> dict:
    """{"sharpness" (Laplacian variance at 640 px wide), "contrast" (the luma's standard deviation), "luma" (its
    mean), "clipped" (the share near black or white)} of a BGR picture."""
    import cv2
    import numpy as np
    rows, columns = picture.shape[:2]
    if columns > 640:
        picture = cv2.resize(picture, (640, max(2, round(rows * 640 / columns))), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY)
    luma = gray.astype(np.float32)
    return {"sharpness": round(float(cv2.Laplacian(gray, cv2.CV_64F).var()), 2),
            "contrast": round(float(luma.std()), 2), "luma": round(float(luma.mean()), 2),
            "clipped": round(float(((luma < 8) | (luma > 247)).mean()), 4)}


def face_rows(picture, detector_factory=None, face_model=None) -> list[list[float]]:
    """The faces in a BGR picture as YuNet rows in the picture's pixels (x, y, w, h, the five landmarks, the
    score; x, y, w, h, score from a detector without landmarks); [] without a detector. ``detector_factory(model,
    (width, height))`` makes an object with ``detect(frame) -> (count, rows)`` (vision.VisionStore's); else YuNet
    from ``face_model`` when that file exists."""
    import cv2
    if detector_factory is None and not (face_model and Path(str(face_model)).is_file()):
        return []
    rows, columns = picture.shape[:2]
    scale = min(1.0, FACE_SIZE / max(rows, columns))
    size = (max(2, round(columns * scale)), max(2, round(rows * scale)))
    small = cv2.resize(picture, size, interpolation=cv2.INTER_AREA) if scale < 1.0 else picture
    if detector_factory is not None:
        detector = detector_factory(str(face_model or ""), size)
    else:
        detector = cv2.FaceDetectorYN.create(str(face_model), "", size, 0.6, 0.3, 5000)
    _count, found = detector.detect(small)
    faces = []
    for row in ([] if found is None else found):
        values = [float(value) for value in row]
        score = values[14] if len(values) > 14 else values[4] if len(values) > 4 else 1.0
        if score < 0.6:
            continue
        points = values[:14] if len(values) > 14 else values[:4]
        faces.append([value / scale for value in points] + [score])
    return faces


def eye_openness(gray, row) -> tuple[float, float] | None:
    """(right, left) openness of a face's eyes from its landmarks: the spread (90th minus 10th percentile, 0..1) of
    the luma in a patch around each eye - an open eye shows a dark pupil against the white of the eye, a closed one
    only the lid. A heuristic, not a measurement of the lid; None without landmarks."""
    import numpy as np
    if len(row) < 14:
        return None
    width = float(row[2])
    radius = max(2, round(width * 0.09))
    values = []
    for x, y in ((row[4], row[5]), (row[6], row[7])):
        x, y = int(round(x)), int(round(y))
        patch = gray[max(0, y - radius):y + radius + 1, max(0, x - radius):x + radius + 1]
        if patch.size < 4:
            return None
        low, high = np.percentile(patch.astype(np.float32), (10, 90))
        values.append(round(float(high - low) / 255.0, 3))
    return values[0], values[1]


def rate_frame(path, *, detector_factory=None, face_model=None, no_faces: bool = False) -> dict:
    """One candidate picture's rating: {"path", "score", "why", "sharp", "faces", "frontal", "blink"}."""
    import cv2
    from rules_engine import face_turn
    picture = read_picture(path)
    if picture is None:
        return {"path": str(path), "score": -1.0, "why": "The picture could not be read.", "sharp": 0.0,
                "faces": 0, "frontal": False, "blink": False}
    values = measure(picture)
    sharp = min(1.0, math.log10(1 + max(0.0, values["sharpness"])) / 3.0)
    contrast = min(1.0, values["contrast"] / 64.0)
    exposure = max(0.0, 1 - abs(values["luma"] - 120) / 120) * (1 - min(1.0, 2 * values["clipped"]))
    score = 0.5 * sharp + 0.2 * contrast + 0.3 * exposure
    words = ["sharp" if sharp >= 0.75 else "a little soft" if sharp >= 0.45 else "blurred"]
    faces = face_rows(picture, detector_factory, face_model)
    frontal = blink = False
    if faces:
        face = max(faces, key=lambda row: row[2] * row[3])
        pose = face_turn(face)
        frontal = pose is not None and abs(pose[0]) <= MAX_TURN and NOD_LOW <= pose[1] <= NOD_HIGH
        openness = eye_openness(cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY), face)
        blink = openness is not None and max(openness) < BLINK_OPENNESS
        if no_faces:
            score -= 0.5
            words.append("a face (you asked for pictures without faces)")
        elif blink:
            score -= 0.3
            words.append("the eyes look closed")
        elif frontal:
            score += 0.25
            words.append("a face looking at the camera")
        else:
            score += 0.05
            words.append("a face looking away")
    elif no_faces:
        score += 0.1
    return {"path": str(path), "score": round(score, 3), "why": (", ".join(words) + ".").capitalize(),
            "sharp": round(sharp, 3), "faces": len(faces), "frontal": frontal, "blink": blink}


def pick_frames(candidates, count: int = 3, **rating) -> list[dict]:
    """The best ``count`` of the candidates [(time ms, picture path)], best first, each rated (``rate_frame``)
    with its "ms"; fewer candidates than ``count`` repeat the best (the variants then differ by layout)."""
    rated = []
    for ms, path in candidates:
        row = rate_frame(path, **rating)
        if row["score"] >= 0:
            rated.append({**row, "ms": int(ms)})
    rated.sort(key=lambda row: (-row["score"], row["ms"]))
    if not rated:
        raise ThumbnailError("None of the video's frames could be read for a thumbnail.")
    return [rated[index % len(rated)] for index in range(count)]


# ----------------------------------------------------------------------------- the layout
def _boxes(shape: str, layout: str, width: int, height: int) -> dict:
    """The title's box (x, y, w, h), its alignment side, the subject's centre x and height share, the logo's
    corner, for a layout."""
    if shape == "vertical":
        if layout == "title_centre":
            return {"title": (0.07 * width, 0.33 * height, 0.86 * width, 0.30 * height), "subject": None,
                    "logo": "bottom_left", "align": "center"}
        centre = 0.40 if layout == "subject_left" else 0.60
        return {"title": (0.07 * width, 0.15 * height, 0.86 * width, 0.26 * height),
                "subject": (centre, 0.60), "logo": "top_left", "align": "center"}
    if layout == "title_centre":
        return {"title": (0.08 * width, 0.22 * height, 0.84 * width, 0.56 * height), "subject": None,
                "logo": "bottom_left", "align": "center"}
    if layout == "subject_left":
        return {"title": (0.50 * width, 0.20 * height, 0.46 * width, 0.62 * height), "subject": (0.27, 0.94),
                "logo": "top_right", "align": "side"}
    return {"title": (0.04 * width, 0.20 * height, 0.46 * width, 0.62 * height), "subject": (0.73, 0.94),
            "logo": "top_left", "align": "side"}


def title_graphic(text: str, box, *, shape: str, kit: dict | None, align: str):
    """The title as an editable text Graphic (effects.Graphic) fitted to ``box``: bold, the kit's font and colour,
    an outline in black or white (whichever stands out from the text), right-aligned for Urdu / Arabic on a side,
    the largest font from 17 % (landscape) / 8.5 % (vertical) of the picture's height down that fits."""
    from effects import Graphic
    from graphics_renderer import text_document
    from rules_engine import relative_luminance
    x, y, w, h = box
    colours = kit_colors(kit)
    rtl = is_rtl(text)
    alignment = "center" if align == "center" else ("right" if rtl else "left")
    canvas_height = SIZES[shape][1]
    largest, smallest = (0.17, 0.11) if shape == "landscape" else (0.085, 0.055)
    graphic = Graphic(kind="text", text=text, x=round(x, 1), y=round(y, 1), width=round(w, 1), height=round(h, 1),
                      color=colours["text"], font_family=title_font(kit, text), bold=True, alignment=alignment,
                      stroke_color="#000000" if relative_luminance(colours["text"]) > 0.35 else "#ffffff")
    size = largest * canvas_height
    while True:
        graphic.font_size = round(size, 1)
        graphic.stroke_width = round(max(3.0, size * 0.07), 1)
        document, _top = text_document(graphic)
        fits = document.size().height() <= h and document.idealWidth() <= w + 0.5
        if fits or size <= smallest * canvas_height:
            return graphic
        size = max(smallest * canvas_height, size * 0.92)


def _render_layer(graphic, width: int, height: int, target: Path):
    """The title drawn by graphics_renderer (its shaping, right to left for Urdu / Arabic) as an RGBA array."""
    import cv2
    from graphics_renderer import render_graphic
    render_graphic(graphic, width, height, target)
    layer = read_picture(target, cv2.IMREAD_UNCHANGED)
    if layer is None or layer.ndim != 3 or layer.shape[2] != 4:
        raise ThumbnailError("The title could not be drawn.")
    return layer


def _blend(base, layer, alpha, left: int = 0, top: int = 0) -> None:
    """``layer`` (BGR float) over ``base`` (BGR float) at (left, top) with ``alpha`` (0..1), clipped to the base."""
    rows, columns = base.shape[:2]
    height, width = layer.shape[:2]
    x0, y0, x1, y1 = max(0, left), max(0, top), min(columns, left + width), min(rows, top + height)
    if x1 <= x0 or y1 <= y0:
        return
    part = layer[y0 - top:y1 - top, x0 - left:x1 - left]
    weight = alpha[y0 - top:y1 - top, x0 - left:x1 - left, None]
    base[y0:y1, x0:x1] = base[y0:y1, x0:x1] * (1 - weight) + part * weight


def _cutout(frame_path, work: Path, *, model=None, segmenter_factory=None):
    """(BGRA cut-out, method) of the frame's subject, or (None, why) when there is no clear subject."""
    import cv2
    import media_engine as engine
    import subject_isolation
    if not subject_isolation.available():
        return None, "OpenCV is missing"
    try:
        made = subject_isolation.cut_out_still(frame_path, work, model=model, segmenter_factory=segmenter_factory)
    except (engine.MediaError, OSError, ValueError) as error:
        return None, str(error)
    picture = read_picture(made["path"], cv2.IMREAD_UNCHANGED)
    if picture is None or picture.ndim != 3 or picture.shape[2] != 4:
        return None, "the cut-out could not be read"
    share = float((picture[:, :, 3] >= 128).mean())
    if made["method"] != "person" and not CUTOUT_SHARE[0] <= share <= CUTOUT_SHARE[1]:
        return None, "no clear subject"
    if share < 0.01:
        return None, "no subject"
    return picture, made["method"]


def _place_subject(base, cutout, shape: str, place) -> tuple[int, int, int, int]:
    """Draw the cut-out's subject on ``base``: its height ``place[1]`` of the picture, its centre at ``place[0]`` of
    the width, its bottom on the picture's bottom when the subject reaches its own frame's bottom. Returns the
    subject's box on the base (x, y, w, h)."""
    import cv2
    import numpy as np
    rows, columns = base.shape[:2]
    alpha = cutout[:, :, 3]
    ys, xs = np.nonzero(alpha >= 128)
    left, right, top, bottom = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
    scale = place[1] * rows / max(1, bottom - top)
    scale = min(scale, 0.58 * columns / max(1, right - left))
    resized = cv2.resize(cutout, (max(1, round(cutout.shape[1] * scale)), max(1, round(cutout.shape[0] * scale))),
                         interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
    sub_w, sub_h = (right - left) * scale, (bottom - top) * scale
    at_bottom = bottom >= cutout.shape[0] - 2
    target_x = place[0] * columns - sub_w / 2
    target_y = rows - sub_h if at_bottom else rows * 0.97 - sub_h
    offset_x, offset_y = round(target_x - left * scale), round(target_y - top * scale)
    _blend(base, resized[:, :, :3].astype(np.float32), resized[:, :, 3].astype(np.float32) / 255.0,
           offset_x, offset_y)
    return round(target_x), round(target_y), round(sub_w), round(sub_h)


def _place_logo(base, logo_path: Path, corner: str, shape: str) -> tuple[int, int, int, int] | None:
    import cv2
    import numpy as np
    logo = read_picture(logo_path, cv2.IMREAD_UNCHANGED)
    if logo is None:
        return None
    if logo.ndim == 2:
        logo = cv2.cvtColor(logo, cv2.COLOR_GRAY2BGRA)
    elif logo.shape[2] == 3:
        logo = np.dstack([logo, np.full(logo.shape[:2], 255, np.uint8)])
    rows, columns = base.shape[:2]
    width = round((0.09 if shape == "landscape" else 0.16) * columns)
    height = max(1, round(logo.shape[0] * width / max(1, logo.shape[1])))
    height = min(height, round(0.13 * rows))
    width = max(1, round(logo.shape[1] * height / max(1, logo.shape[0])))
    logo = cv2.resize(logo, (width, height), interpolation=cv2.INTER_AREA)
    margin = round(0.03 * columns)
    x = margin if corner.endswith("left") else columns - margin - width
    y = round(0.04 * rows) if corner.startswith("top") else rows - round(0.04 * rows) - height
    _blend(base, logo[:, :, :3].astype(np.float32), 0.95 * logo[:, :, 3].astype(np.float32) / 255.0, x, y)
    return x, y, width, height


def _background(frame, kind: str, shape: str, colours: dict, title_box):
    """The background (BGR float): the frame blurred and darkened, the kit's colour, or the frame shaded darker
    towards the title."""
    import cv2
    import numpy as np
    width, height = SIZES[shape]
    if kind == "brand":
        return np.full((height, width, 3), _hex_bgr(colours["background"]), np.float32)
    covered = _cover(frame, width, height)[0].astype(np.float32)
    if kind == "blur":
        return cv2.GaussianBlur(covered, (0, 0), max(width, height) / 70.0) * 0.5
    x, _y, w, _h = title_box
    centre = (x + w / 2) / width
    across = np.linspace(0.0, 1.0, width, dtype=np.float32)
    shade = 0.75 - 0.45 * np.clip(1 - np.abs(across - centre) / 0.6, 0, 1)
    return covered * shade[None, :, None]


def compose(frame_path, out_path, *, shape: str = "landscape", layout: str = "subject_left",
            background: str = "blur", title: str = "", kit: dict | None = None, work_dir=None,
            limit_bytes: int, people: bool = True, model=None, segmenter_factory=None) -> dict:
    """One thumbnail from one frame: {"path", "layout", "background", "title", "graphic" (the title's Graphic),
    "title_box", "subject" (its box, or None), "subject_method", "logo" (its box, or None), "layer" (the title
    drawn alone, a PNG in ``work_dir``), "checks" (``readability``)}. ``people`` False leaves any cut-out out (the
    owner's no-faces choice)."""
    import numpy as np
    if shape not in SIZES or layout not in LAYOUTS or background not in BACKGROUNDS:
        raise ThumbnailError(f"Unknown thumbnail shape, layout or background: {shape}, {layout}, {background}.")
    width, height = SIZES[shape]
    frame = read_picture(frame_path)
    if frame is None:
        raise ThumbnailError(f"The frame {Path(frame_path).name} could not be read.")
    work = Path(work_dir) if work_dir else Path(out_path).parent / "thumbnail-work"
    work.mkdir(parents=True, exist_ok=True)
    boxes = _boxes(shape, layout, width, height)
    colours = kit_colors(kit)
    cutout, method = (None, "")
    if boxes["subject"] is not None and people:
        cutout, method = _cutout(frame_path, work, model=model, segmenter_factory=segmenter_factory)
    kind = background if (cutout is not None or background != "brand") else "shade"
    base = _background(frame, kind, shape, colours, boxes["title"])
    subject = None
    if cutout is not None:
        subject = _place_subject(base, cutout, shape, boxes["subject"])
    elif boxes["subject"] is not None:   # No clear subject: the title on a panel of the kit's colour.
        x, y, w, h = boxes["title"]
        pad = 0.03 * width
        panel = np.zeros((height, width), np.float32)
        panel[max(0, round(y - pad)):round(y + h + pad), max(0, round(x - pad)):round(x + w + pad)] = 0.82
        _blend(base, np.full((height, width, 3), _hex_bgr(colours["background"]), np.float32), panel)
    logo_path = kit_logo(kit)
    logo = _place_logo(base, logo_path, boxes["logo"], shape) if logo_path is not None else None
    under = base.copy()
    text = re.sub(r"\s+", " ", str(title or "")).strip()
    graphic = layer_path = None
    if text:
        graphic = title_graphic(text, boxes["title"], shape=shape, kit=kit, align=boxes["align"])
        layer_path = work / f"title-{uuid.uuid4().hex[:8]}.png"
        layer = _render_layer(graphic, width, height, layer_path)
        _blend(base, layer[:, :, :3].astype(np.float32), layer[:, :, 3].astype(np.float32) / 255.0)
        checks = readability(graphic, layer[:, :, 3], under, shape=shape)
    else:
        checks = [{"check": "title", "ok": False, "message": "The thumbnail has no title text."}]
    written = save_picture(np.clip(base, 0, 255).astype(np.uint8), out_path, limit_bytes=limit_bytes)
    return {"path": str(written), "layout": layout, "background": kind, "title": text, "graphic": graphic,
            "title_box": [round(value, 1) for value in boxes["title"]], "subject": subject,
            "subject_method": method if cutout is not None else "", "logo": logo,
            "layer": str(layer_path) if layer_path else "", "checks": checks, "colors": colours}


# ----------------------------------------------------------------------------- readability
def readability(graphic, ink, under, *, shape: str) -> list[dict]:
    """The title's readability: {"check", "ok", "message"} for text_size (its font at the PREVIEW size), contrast
    (4.5:1 against the mean of the picture under its letters, or against its outline when the outline is thick
    enough to see there), words (at most MAX_TITLE_WORDS) and, landscape, the length badge's corner."""
    import numpy as np
    from rules_engine import contrast_ratio
    width, height = SIZES[shape]
    scale = PREVIEW[shape][0] / width
    found = []
    preview = graphic.font_size * scale
    found.append({"check": "text_size", "ok": preview >= MIN_PREVIEW_TEXT_PX,
                  "message": (f"The title's letters are {preview:.1f} px high at the {PREVIEW[shape][0]} x "
                              f"{PREVIEW[shape][1]} preview" + ("." if preview >= MIN_PREVIEW_TEXT_PX else
                              f", under {MIN_PREVIEW_TEXT_PX:.0f} px: use fewer words."))})
    letters = ink >= 128
    if letters.any():
        mean = under[letters].mean(axis=0)
    else:
        x, y, w, h = (int(round(value)) for value in (graphic.x, graphic.y, graphic.width, graphic.height))
        mean = under[max(0, y):y + h, max(0, x):x + w].reshape(-1, 3).mean(axis=0)
    backdrop = _bgr_hex(mean)
    against_picture = contrast_ratio(graphic.color, backdrop)
    outline_seen = graphic.stroke_width * scale >= MIN_OUTLINE_PREVIEW_PX
    against_outline = contrast_ratio(graphic.color, graphic.stroke_color) if outline_seen else 0.0
    best = max(against_picture, against_outline)
    words = (f"The title's contrast is {against_picture:.1f}:1 against the picture under it"
             + (f" and {against_outline:.1f}:1 against its outline" if outline_seen else " (no outline)"))
    found.append({"check": "contrast", "ok": best >= CONTRAST_MIN, "ratio": round(best, 2),
                  "message": words + ("." if best >= CONTRAST_MIN else
                                      f": under {CONTRAST_MIN}:1, choose another text colour or an outline.")})
    count = len(str(graphic.text).split())
    found.append({"check": "words", "ok": count <= MAX_TITLE_WORDS,
                  "message": f"The title has {count} word{'s' if count != 1 else ''}"
                             + ("." if count <= MAX_TITLE_WORDS else
                                f"; at most {MAX_TITLE_WORDS} read at a glance.")})
    if shape == "landscape":
        corner = letters[round(BADGE[1] * height):, round(BADGE[0] * width):]
        clear = not bool(np.asarray(corner).any())
        found.append({"check": "badge", "ok": clear,
                      "message": "The bottom-right corner is clear for YouTube's length badge." if clear else
                      "The title reaches the bottom-right corner, where YouTube shows the video's length."})
    return found


# ----------------------------------------------------------------------------- the three variants
def compose_variants(candidates, out_dir, stem: str, *, shape: str = "landscape", title: str = "", titles=None,
                     kit: dict | None = None, limit_bytes: int, no_faces: bool = False, detector_factory=None,
                     face_model=None, model=None, segmenter_factory=None, progress=None,
                     work_dir=None) -> list[dict]:
    """Three thumbnails A / B / C from the candidate frames [(time ms, picture path)]: each a different frame
    (``pick_frames``), layout (subject left, subject right, a centred title) and background (blurred frame, the
    kit's colour, shaded frame), saved as ``<out_dir>/<stem>-thumbnail-<label>.png`` (or .jpg over the limit).
    ``titles`` gives each variant its own text (else ``title`` for all). Each result: compose's dict with "label",
    "ms" and "frame_why"."""
    if shape not in SIZES:
        raise ThumbnailError(f"A thumbnail is landscape or vertical, not {shape}.")
    picked = pick_frames(list(candidates), len(LABELS), detector_factory=detector_factory, face_model=face_model,
                         no_faces=no_faces)
    texts = list(titles or [])
    out_dir = Path(out_dir)
    made = []
    for index, (label, layout, background) in enumerate(zip(LABELS, LAYOUTS, BACKGROUNDS)):
        if progress is not None:
            progress(round(100 * index / len(LABELS)))
        frame = picked[index]
        text = texts[index] if index < len(texts) and str(texts[index]).strip() else title
        result = compose(frame["path"], out_dir / f"{stem}-thumbnail-{label}.png", shape=shape, layout=layout,
                         background=background, title=text, kit=kit,
                         work_dir=Path(work_dir) if work_dir else out_dir / f"{stem}-thumbnail-work",
                         limit_bytes=limit_bytes, people=not no_faces, model=model,
                         segmenter_factory=segmenter_factory)
        made.append({**result, "label": label, "ms": frame["ms"], "frame_why": frame["why"]})
    if progress is not None:
        progress(100)
    return made


__all__ = ["BACKGROUNDS", "LABELS", "LAYOUTS", "PREVIEW", "SIZES", "ThumbnailError", "compose", "compose_variants",
           "eye_openness", "face_rows", "is_rtl", "kit_colors", "kit_logo", "measure", "pick_frames", "rate_frame",
           "readability", "save_picture", "short_title", "title_font", "title_graphic"]
