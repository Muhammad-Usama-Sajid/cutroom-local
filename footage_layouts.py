"""Footage layouts from the owner's training batch (request 114; docs/research/training-batch1/README.md): ready,
ONE-undo commands the edit brain names by id. Each moves, copies or masks the speaker's own video clip with what
Cutroom already has - Transform keyframes, the person mask (Isolate Subject, subject_isolation.py), Blur, Crop,
Drop Shadow, track mattes and motion overlays (overlay_renderer) - no new model.

  layout.cutout_sticker  a still of the speaker, cut out by the person mask, with a white stroke and a soft shadow,
                         popped in as a tilted sticker over the footage or a stage; an optional name tag
  layout.new_background  the speaker's background replaced for a time by a picture, a clip or a stage
                         (the speaker's cut-out above it)
  layout.make_room       the speaker glides to one side or down and back; a panel fills the free part; with a
                         person mask the head stays in front of the panel
  layout.split           the frame in 2 or 3 parts: the speaker in one, a picture or a clip in the others
  layout.focus_box       the shot shrinks into a rounded card over a blurred, darker copy of itself
  layout.band            a landscape picture as a band in a tall frame, a stage or its own blurred copy around
                         it, words above and below
  layout.stacked         a tall Short from one wide recording: the face part of the clip on top (it follows the
                         face), the content part (screen, slides) of the same clip below (study row 16)

Moves glide with the "Move" curve (300-500 ms, the README's measured layout moves); masks have soft edges; cards
and stickers have soft shadows. Nothing lands on a protected part (recitation, quotations): the commands refuse.
Words that hold an Arabic quotation are never put in a tag or a panel (motion_presets._check_words).
"""

from __future__ import annotations

from copy import deepcopy
from fractions import Fraction
import hashlib
import json
from pathlib import Path

MOVE_MS = 400              # Layout moves: 300-500 ms (README technique 43).
EASE = "Move"              # Soft start, soft landing (easing.MOTION_PRESETS).
SIDES = ("down", "left", "right", "up")
SPLITS = ("top_bottom", "side_by_side")
BAND_BACKGROUNDS = ("blur", "stage")
STAGES = ("none", "stage")
NEW_BACKGROUNDS = ("stage", "grid")
TRACK = "Layout"
MIN_MS, MAX_MS = 500, 60_000


class LayoutError(ValueError):
    """The layout cannot be made; the message says why in plain words."""


# ----------------------------------------------------------------------------- small helpers
def _check_time(value, name: str, low: int, high: int) -> None:
    if type(value) is not int or not low <= value <= high:
        raise LayoutError(f"{name} must be whole milliseconds from {low} to {high}.")


def _check_share(value, name: str, low: float = 0.0, high: float = 1.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise LayoutError(f"{name} is a number from {low:g} to {high:g}.")
    return float(value)


def _check_colour(color: str) -> str:
    if color and not (isinstance(color, str) and len(color) == 7 and color.startswith("#")
                      and all(ch in "0123456789abcdefABCDEF" for ch in color[1:])):
        raise LayoutError("color is #RRGGBB, or empty for the look's colour.")
    return (color or "").lower()


def _look(name: str):
    import motion_look
    try:
        return motion_look.look(name or motion_look.DEFAULT_LOOK)
    except ValueError as error:
        raise LayoutError(str(error)) from None


def _speaker(project, clip_id: str, *, video_only: bool = False):
    clip = project.clip(clip_id)
    source = project.source(clip.source_id)
    allowed = ("Video",) if video_only else ("Video", "Image")
    if clip.is_group or clip.parent_id or project.track(clip.track_id).kind != "Video" \
            or source.media_type not in allowed:
        raise LayoutError("Choose the speaker's video clip (on a video track, not a group).")
    return clip, source


def _span(clip, start_ms: int, duration_ms: int) -> tuple[int, int]:
    """(start, end) on the timeline, inside the clip; duration 0 = to the clip's end."""
    _check_time(start_ms, "start_ms", 0, 7 * 24 * 3600 * 1000)
    if duration_ms == 0:
        duration_ms = clip.end_ms - start_ms
    _check_time(duration_ms, "duration_ms", MIN_MS, max(MIN_MS, 24 * 3600 * 1000))
    end = start_ms + duration_ms
    if not (clip.start_ms <= start_ms and end <= clip.end_ms):
        raise LayoutError(f"The layout must lie inside the clip ({clip.start_ms / 1000:g} to {clip.end_ms / 1000:g} s "
                          "on the timeline).")
    return start_ms, end


def _refuse_protected(project, start: int, end: int, what: str) -> None:
    from project import refuse_protected_cover
    refuse_protected_cover(project, start, end, what)


def _track_above(project, track_id: str, name: str):
    """A new video track right above ``track_id`` (a free name like "Layout 2")."""
    from project import Track, new_id
    taken = {track.name for track in project.tracks}
    label, number = name, 1
    while label in taken:
        number += 1
        label = f"{name} {number}"
    track = Track(new_id(), label, "Video")
    index = next(i for i, item in enumerate(project.tracks) if item.id == track_id)
    project.tracks.insert(index + 1, track)
    return track


def _copy(editor, project, speaker, start: int, end: int, track_id: str, label: str):
    """A silent copy of the speaker's clip for [start, end) on ``track_id`` with its effects (new ids), its
    animation clock and its person mask kept (text_behind's copy)."""
    from project import new_id
    editor._anchor_fades(speaker)
    copy = deepcopy(speaker)
    copy.id, copy.track_id = new_id(), track_id
    copy.parent_id, copy.is_group, copy.sound, copy.enabled = "", False, False, True
    copy.label = label
    offset = start - speaker.start_ms
    copy.start_ms = start
    copy.in_ms += offset if speaker.speed == 1.0 else round(offset * speaker.speed)
    copy.duration_ms = end - start
    copy.effect_offset_ms += offset
    for effect in copy.effects:
        effect.id = new_id()
    project.clips.append(copy)
    return copy


def _clock(clip, at_ms: int) -> int:
    """The clip's effect clock at timeline time ``at_ms``."""
    return at_ms - clip.start_ms + int(getattr(clip, "effect_offset_ms", 0) or 0)


def _move_keys(start: int, end: int, rest: float, moved: float, move_ms: int = MOVE_MS):
    """Effect keyframes on a clip's clock: ``rest`` until ``start``, to ``moved`` in ``move_ms`` (the Move curve),
    held, back to ``rest`` by ``end``. ``move_ms`` 0: it jumps there and back."""
    import easing
    from effects import Keyframe
    if move_ms <= 0:
        return [Keyframe(start - 1, rest, "hold"), Keyframe(start, moved, "hold"), Keyframe(end - 1, moved, "hold"),
                Keyframe(end, rest, "hold")]
    curve = list(easing.preset_curve(EASE))
    move = min(move_ms, max(1, (end - start) // 3))
    return [Keyframe(start, rest, "cubic", curve), Keyframe(start + move, moved, "hold"),
            Keyframe(end - move, moved, "cubic", list(curve)), Keyframe(end, rest, "hold")]


def _transform(keys: dict):
    from effects import new_effect
    effect = new_effect("transform")
    effect.keyframes = keys
    return effect


def _fitted(project, source) -> tuple[float, float]:
    """The size the renderer draws a source at: fitted inside the frame, centred."""
    width, height = float(project.width), float(project.height)
    sw, sh = float(source.width or width), float(source.height or height)
    scale = min(width / sw, height / sh)
    return sw * scale, sh * scale


def _cover(project, source, box) -> tuple[float, float, float, dict]:
    """(scale, dx, dy, crop shares) that make ``source`` cover ``box`` (x, y, w, h in frame pixels) and show only
    the box: the Transform scales about the frame's middle and moves; the Crop (before it) cuts the rest away."""
    width, height = float(project.width), float(project.height)
    dw, dh = _fitted(project, source)
    x, y, w, h = box
    scale = max(w / dw, h / dh) * 1.002
    dx, dy = x + w / 2 - width / 2, y + h / 2 - height / 2

    def back(px, py):
        return width / 2 + (px - width / 2 - dx) / scale, height / 2 + (py - height / 2 - dy) / scale
    left, top = back(x, y)
    right, bottom = back(x + w, y + h)
    crop = {"left": max(0.0, left / width), "top": max(0.0, top / height),
            "right": max(0.0, 1 - right / width), "bottom": max(0.0, 1 - bottom / height)}
    return scale, dx, dy, {key: round(min(0.99, value), 5) for key, value in crop.items()}


def _aim(project, source, scale: float, face, target, window) -> tuple[float, float]:
    """The move that puts the face (frame pixels) at ``target`` after scaling about the frame's middle, kept so
    the scaled picture still covers ``window`` (x, y, w, h) - no empty edge in the speaker's part."""
    width, height = float(project.width), float(project.height)
    ax, ay = width / 2, height / 2
    dw, dh = _fitted(project, source)
    rx, ry = ax - dw / 2, ay - dh / 2
    dx = target[0] - ax - scale * (face[0] - ax)
    dy = target[1] - ay - scale * (face[1] - ay)
    wx, wy, ww, wh = window
    low_x, high_x = wx + ww - ax - scale * (rx + dw - ax), wx - ax - scale * (rx - ax)
    low_y, high_y = wy + wh - ay - scale * (ry + dh - ay), wy - ay - scale * (ry - ay)
    dx = min(max(dx, low_x), high_x) if low_x <= high_x else (low_x + high_x) / 2
    dy = min(max(dy, low_y), high_y) if low_y <= high_y else (low_y + high_y) / 2
    return round(dx, 2), round(dy, 2)


def _overlay_clip(project, plan: dict, name: str, start: int, duration: int, track_id: str):
    import overlay_renderer
    from effects import Graphic
    from project import Clip, Source, new_id
    try:
        overlay_renderer.validate_plan(plan)
    except overlay_renderer.OverlayPlanError as error:
        raise LayoutError(f"The layout's graphics could not be made: {error}") from None
    graphic = Graphic(kind="motion_overlay", text="", x=0, y=0, width=project.width, height=project.height,
                      overlay=json.loads(json.dumps(plan)))
    source = Source(new_id(), "", name[:120], "Graphic", duration, True, False, project.width, project.height,
                    graphic=graphic)
    project.sources.append(source)
    clip = Clip(new_id(), source.id, track_id, start, 0, duration)
    clip.label = name[:80]
    project.clips.append(clip)
    return clip


def _plan(project, duration: int, layers: list) -> dict:
    rate = Fraction(project.frame_rate).limit_denominator(1001)
    return {"width": int(project.width), "height": int(project.height), "fps": [rate.numerator, rate.denominator],
            "duration_ms": int(duration), "layers": layers}


def _ov_keys(points):
    from motion_overlay import _keys
    return _keys(points)


def _glide(duration: int, rest: float, moved: float) -> list[dict]:
    """Overlay keys that follow _move_keys exactly (the same curve, the same times) from the layout's start."""
    move = min(MOVE_MS, max(1, duration // 3))
    return _ov_keys([(0, rest, EASE), (move, moved, "hold"), (duration - move, moved, EASE), (duration, rest, "hold")])


def _mask_of(speaker, record) -> dict:
    mask = deepcopy(record) if record else deepcopy(getattr(speaker, "subject_mask", {}) or {})
    if not isinstance(mask, dict) or not mask:
        raise LayoutError("The speaker's clip has no person mask yet. Run Picture and Motion > Isolate Subject on it "
                          "first (about 2 s of work for each second of 1080p video), or give a mask record.")
    return mask


def _cutout(copy, mask: dict, feather: float, shadow: bool = True) -> None:
    """Make ``copy`` the speaker's cut-out: the person mask with the background removed (soft edge), its own
    Subject effect first, and a soft drop shadow for depth."""
    from effects import new_effect
    copy.subject_mask = deepcopy(mask)
    copy.effects = [effect for effect in copy.effects if effect.kind != "subject"]
    cut = new_effect("subject")
    cut.params.update(background="remove", feather=float(feather))
    copy.effects.insert(0, cut)
    if shadow:
        drop = new_effect("drop_shadow")
        drop.params.update(distance=6.0, angle=90.0, blur=14.0, opacity=0.35)
        copy.effects.append(drop)


def _words(look, role, text, px, fill, **options):
    from motion_presets import _words as words
    return words(look, role, text, px, fill, **options)


def _check_text(*pairs) -> None:
    from motion_presets import _check_words
    for value, where in pairs:
        if value:
            _check_words(value, where)


# ----------------------------------------------------------------------------- 1. the cut-out sticker
def sticker_png(picture, alpha, folder, *, stroke: float = 0.03, black_and_white: bool = False) -> dict:
    """A sticker PNG from a BGR ``picture`` and its person ``alpha`` (uint8, the same size): the person cut out,
    a white stroke ``stroke`` x the person's height wide (round, soft edge), a soft shadow below it, cropped to
    the sticker, optionally black and white. Written once into ``folder`` (named by its content). Returns
    {"path", "width", "height"}."""
    import cv2
    import numpy as np
    picture = np.ascontiguousarray(picture[:, :, :3])
    alpha = np.asarray(alpha, dtype=np.uint8)
    if not (alpha >= 128).any():
        raise LayoutError("No person was found in that frame; choose another moment or make the person mask again.")
    rows, columns = np.where(alpha >= 128)
    person_h = float(rows.max() - rows.min() + 1)
    width = max(2, int(round(stroke * person_h)))
    soft = cv2.GaussianBlur(alpha, (0, 0), 1.0)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * width + 1, 2 * width + 1))
    outline = cv2.GaussianBlur(cv2.dilate((soft >= 110).astype(np.uint8) * 255, kernel), (0, 0), 1.2)
    shadow = cv2.GaussianBlur(outline, (0, 0), max(2.0, width * 1.5))
    lift = max(2, width)
    shadow = np.roll(shadow, lift, axis=0)
    shadow[:lift] = 0
    shadow = (shadow.astype(np.float32) * 0.45)
    colour = picture.astype(np.float32)
    if black_and_white:
        grey = cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY).astype(np.float32)
        colour = np.dstack([grey, grey, grey])
    a_person = soft.astype(np.float32) / 255.0
    a_outline = outline.astype(np.float32) / 255.0
    a_shadow = shadow / 255.0
    # Person over white stroke over black shadow ("over" with straight alpha).
    out_a = a_person + a_outline * (1 - a_person)
    out_c = colour * a_person[..., None] + 250.0 * (a_outline * (1 - a_person))[..., None]
    total_a = out_a + a_shadow * (1 - out_a)
    total_c = out_c  # The shadow is black: it adds alpha, no colour.
    safe = np.maximum(total_a, 1e-6)[..., None]
    rgba = np.dstack([np.clip(total_c / safe, 0, 255), np.clip(total_a * 255, 0, 255)]).astype(np.uint8)
    rows, columns = np.where(rgba[:, :, 3] > 2)
    margin = 2
    top, bottom = max(0, rows.min() - margin), min(rgba.shape[0], rows.max() + margin + 1)
    left, right = max(0, columns.min() - margin), min(rgba.shape[1], columns.max() + margin + 1)
    rgba = np.ascontiguousarray(rgba[top:bottom, left:right])
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(rgba.tobytes() + repr(rgba.shape).encode()).hexdigest()[:24]
    path = folder / f"sticker-{digest}.png"
    if not path.is_file():
        part = folder / f".sticker-{digest}.part.png"
        if not cv2.imwrite(str(part), rgba):
            raise LayoutError("The sticker picture could not be written.")
        part.replace(path)
    return {"path": str(path.resolve()), "width": int(rgba.shape[1]), "height": int(rgba.shape[0]),
            "box": [int(left), int(top), int(right - left), int(bottom - top)]}


def _sticker_folder(editor) -> Path:
    import motion_assets
    library = motion_assets.library_of(editor)
    if library.root is None:
        raise LayoutError("A sticker needs Cutroom's data folder; open the project in the window.")
    return Path(library.root) / "stickers"


def _frame_and_mask(editor, project, speaker, source, at_ms: int, record):
    """(BGR picture, uint8 person alpha) of the speaker at timeline time ``at_ms``: the still of the video and
    the person mask - the clip's mask frame (or ``record``'s) when it is on this PC, else the person model on
    the still."""
    import cv2
    import numpy as np
    import motion_presets
    import subject_isolation
    local = at_ms - speaker.start_ms
    source_ms = speaker.in_ms + round(local * float(getattr(speaker, "speed", 1.0) or 1.0))
    still = motion_presets._still(editor, Path(source.path), int(source_ms))
    picture = cv2.imread(str(still), cv2.IMREAD_COLOR)
    if picture is None:
        raise LayoutError("The still of the video could not be read.")
    mask = deepcopy(record) if record else deepcopy(getattr(speaker, "subject_mask", {}) or {})
    if mask and subject_isolation.mask_frames(mask):
        frame = round(local * float(project.frame_rate) / 1000)
        index = subject_isolation.mask_frame_index(mask, speaker, project.frame_rate, frame)
        alpha = cv2.imread(str(subject_isolation.mask_folder(mask["key"]) / f"f{index:06d}.png"),
                           cv2.IMREAD_GRAYSCALE)
        if alpha is None:
            raise LayoutError("The person mask's frame could not be read; make the person mask again.")
        alpha = cv2.resize(alpha, (picture.shape[1], picture.shape[0]), interpolation=cv2.INTER_LINEAR)
        return picture, np.asarray(alpha, dtype=np.uint8)
    import media_engine
    try:
        alpha = subject_isolation.segment_image(picture)
    except media_engine.MediaError as error:
        raise LayoutError(f"The speaker could not be cut out: {error} Run Isolate Subject on the clip first.") \
            from None
    return picture, alpha


def _image_sticker(image: str, project):
    """(BGR, alpha) of a picture the owner gave (a PNG with transparency: its own alpha is the cut-out)."""
    import cv2
    import numpy as np
    source = next((item for item in project.sources if item.id == image), None)
    path = Path(source.path) if source is not None and source.path else Path(str(image))
    if path.suffix.lower() != ".png" or not path.is_file():
        raise LayoutError("image is a PNG with a transparent background (a cut-out), a file or a Media Bin picture.")
    data = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if data is None or data.ndim != 3 or data.shape[2] != 4:
        raise LayoutError("image must be a PNG cut-out with a transparent background.")
    return np.ascontiguousarray(data[:, :, :3]), np.ascontiguousarray(data[:, :, 3])


def sticker_plan(project, look, sticker: dict, duration: int, *, x: float, y: float, size: float, tilt: float,
                 stage: str, name: str = "", name_title: str = "", name_tag_preset: str = "", color: str = ""):
    """The overlay plan of a sticker: an optional stage, the sticker popping in (scale 0.55 -> 1 with a small
    overshoot, from double its tilt), floating a little and leaving with a quick shrink; a name tag under it."""
    from motion_presets import EXIT_MS, PRESETS, _fade, _stage_fill, build_layers
    width, height = float(project.width), float(project.height)
    unit = min(width, height)
    tall = size * height
    sw = tall * sticker["width"] / max(1, sticker["height"])
    if sw > 0.94 * width:
        sw = 0.94 * width
        tall = sw * sticker["height"] / max(1, sticker["width"])
    cx, cy = x * width, y * height
    layers = []
    if stage == "stage":
        layers.append({"id": "stage", "kind": "shape", "shape": "rect", "width": width, "height": height, "radius": 0,
                       "fill": _stage_fill(look, width, height), "anchor": [0, 0], "start_ms": 0,
                       "duration_ms": duration, "transform": {"x": 0, "y": 0, "opacity": _fade(160, duration - 160,
                                                                                               duration)}})
    enter, leave = 420, max(421, duration - EXIT_MS)
    layers.append({"id": "sticker", "kind": "sprite", "file": sticker["path"], "size": [round(sw, 2), round(tall, 2)],
                   "start_ms": 0, "duration_ms": duration,
                   "transform": {"x": round(cx, 2),
                                 "y": _ov_keys([(0, cy + 0.03 * unit, "Enter"), (enter, cy, "ease_in_out"),
                                                (leave, cy - 0.008 * unit, "Exit"), (duration, cy + 0.01 * unit,
                                                                                     "linear")]),
                                 "scale": _ov_keys([(0, 0.55, "Enter"), (enter, 1.0, "linear"),
                                                    (leave, 1.02, "Exit"), (duration, 0.85, "linear")]),
                                 "rotation": _ov_keys([(0, 2.2 * tilt, "Enter"), (enter, tilt, "ease_in_out"),
                                                       (duration, tilt * 0.6, "linear")]),
                                 "opacity": _fade(120, leave, duration)}})
    if name:
        preset = name_tag_preset or ("name_tag_sticker" if "name_tag_sticker" in PRESETS else "pill_label")
        if preset not in PRESETS:
            raise LayoutError(f"The name tag preset {preset!r} is not known.")
        later = 260
        tag_y = min(0.92, (cy + tall * 0.42) / height)
        tag = build_layers(preset, int(width), int(height), duration - later, look, text=name, title=name_title,
                           x=x, y=tag_y, color=color)
        for layer in tag:
            layer["id"] = f"tag-{layer['id']}"
            layer["start_ms"] = int(layer.get("start_ms", 0)) + later
        layers += tag
    return _plan(project, duration, layers)


def cutout_sticker(self, clip_id: str, start_ms: int, duration_ms: int = 1800, at_ms: int = -1, x: float = 0.5,
                   y: float = 0.45, size: float = 0.62, tilt: float = -4.0, stage: str = "none",
                   stroke: float = 0.03, black_and_white: bool = False, name: str = "", name_title: str = "",
                   name_tag_preset: str = "", image: str = "", record: dict | None = None, look: str = "",
                   color: str = "") -> dict:
    """layout.cutout_sticker: a still of the speaker (at ``at_ms``, the layout's start when -1) cut out by the
    person mask, a white stroke and a soft shadow round it, popped in as a tilted sticker at (x, y) ``size`` of
    the frame's height high, from ``start_ms`` for ``duration_ms``, over the footage (stage "none") or a stage.
    ``name``: a name tag under it (``name_tag_preset``: the overlay preset; name_tag_sticker when Cutroom has it).
    ``image``: a PNG cut-out to use instead of the still. ONE undo; never over a protected part."""
    project = self.project
    speaker, source = _speaker(project, clip_id, video_only=not image)
    start, end = _span(speaker, start_ms, duration_ms)
    at = start if at_ms == -1 else at_ms
    _check_time(at, "at_ms", speaker.start_ms, max(speaker.start_ms, speaker.end_ms - 1))
    for value, label, low, high in ((x, "x", 0, 1), (y, "y", 0, 1), (size, "size", 0.1, 1.0),
                                    (tilt, "tilt", -20, 20), (stroke, "stroke", 0.0, 0.08)):
        _check_share(value, label, low, high)
    if stage not in STAGES:
        raise LayoutError(f"stage is one of {', '.join(STAGES)}.")
    _check_text((name, "The name tag"), (name_title, "The name tag's small line"))
    if len(name) > 40 or len(name_title) > 60:
        raise LayoutError("Keep the name tag short (name at most 40 letters, its small line 60).")
    chosen, accent = _look(look), _check_colour(color)
    _refuse_protected(project, start, end, "The sticker")
    picture, alpha = _image_sticker(image, project) if image else _frame_and_mask(self, project, speaker, source,
                                                                                   at, record)
    gate = getattr(self, "content_gate", None)
    sticker = sticker_png(picture, alpha, _sticker_folder(self), stroke=float(stroke),
                          black_and_white=bool(black_and_white))
    if gate is not None:  # The content policy sees the picture as it sees every placed file.
        from project import Source, new_id
        gate(Source(new_id(), sticker["path"], Path(sticker["path"]).name, "Image", 5000, True, False,
                    sticker["width"], sticker["height"]))
    plan = sticker_plan(project, chosen, sticker, end - start, x=float(x), y=float(y), size=float(size),
                        tilt=float(tilt), stage=stage, name=name.strip(), name_title=name_title.strip(),
                        name_tag_preset=name_tag_preset, color=accent)

    def change(project):
        _refuse_protected(project, start, end, "The sticker")
        target = project.clip(clip_id)
        self._unlocked(project, target.track_id, target)
        track = _track_above(project, target.track_id, "Sticker")
        placed = _overlay_clip(project, plan, "Sticker" + (f": {name}" if name else ""), start, end - start, track.id)
        return {"clip_id": placed.id, "track_id": track.id, "source_id": placed.source_id}

    return {**self._change(change), "sticker": sticker["path"], "look": chosen.key}


# ----------------------------------------------------------------------------- 2. a new background
def _stage_layers(project, look, duration: int, mode: str, accent: str) -> list:
    from motion_presets import _alpha, _fade, _grid_path, _stage_fill
    width, height = float(project.width), float(project.height)
    unit = min(width, height)
    fade = _fade(200, duration - 200, duration)
    layers = [{"id": "stage", "kind": "shape", "shape": "rect", "width": width, "height": height, "radius": 0,
               "fill": _stage_fill(look, width, height), "anchor": [0, 0], "start_ms": 0, "duration_ms": duration,
               "transform": {"x": 0, "y": 0, "opacity": fade}}]
    glow = 1.1 * width
    layers.append({"id": "light", "kind": "shape", "shape": "ellipse", "width": glow, "height": glow,
                   "fill": {"type": "radial", "cx": glow / 2, "cy": glow / 2, "r": glow / 2,
                            "stops": [[0, _alpha(accent or look.palette["accent"], 0.28)],
                                      [1, _alpha(accent or look.palette["accent"], 0.0)]]},
                   "start_ms": 0, "duration_ms": duration,
                   "transform": {"x": round(width / 2, 2), "y": round(0.4 * height, 2), "opacity": fade}})
    if mode == "grid":
        layers.append({"id": "grid", "kind": "shape", "shape": "path", "fill": None,
                       "path": _grid_path((0, 0, width, height), 8), "start_ms": 0, "duration_ms": duration,
                       "stroke": {"color": _alpha(look.palette["line"], 0.14), "width": round(max(1.5, 0.0018 * unit),
                                                                                              1), "cap": "butt"},
                       "transform": {"opacity": fade, "draw": _ov_keys([(0, 0.0, "Move"), (400, 1.0, "hold")])}})
    return layers


def new_background(self, clip_id: str, start_ms: int, duration_ms: int = 3000, background: str = "",
                   backgrounds: list | None = None, stage: str = "stage", record: dict | None = None,
                   feather: float = 2.0, look: str = "", color: str = "") -> dict:
    """layout.new_background: from ``start_ms`` for ``duration_ms`` the speaker stands in front of a new
    background - a picture or a clip of the Media Bin (``background``; ``backgrounds``: up to 6 that take turns,
    each an equal share of the time) or a stage in the look's colours (``stage`` "stage" or "grid") - while the
    speaker's cut-out (the person mask, soft edge ``feather`` px, a soft shadow) stays on top. ONE undo; never
    over a protected part. The speaker's clip needs a person mask (Isolate Subject) unless ``record`` is given."""
    project = self.project
    speaker, _source = _speaker(project, clip_id, video_only=True)
    start, end = _span(speaker, start_ms, duration_ms)
    chosen = [item for item in ([background] if background else []) + list(backgrounds or []) if item]
    if backgrounds is not None and (not isinstance(backgrounds, list) or len(backgrounds) > 6
                                    or not all(isinstance(item, str) for item in backgrounds)):
        raise LayoutError("backgrounds is a list of at most 6 Media Bin ids.")
    for item in chosen:
        media = next((source for source in project.sources if source.id == item), None)
        if media is None or media.media_type not in ("Video", "Image"):
            raise LayoutError("A background is a picture or a video of the Media Bin (its source id).")
    if not chosen and stage not in NEW_BACKGROUNDS:
        raise LayoutError(f"stage is one of {', '.join(NEW_BACKGROUNDS)} (or give a background picture).")
    _check_share(feather, "feather", 0, 40)
    mask = _mask_of(speaker, record)
    look_used, accent = _look(look), _check_colour(color)
    _refuse_protected(project, start, end, "The new background")

    def change(project):
        from effects import new_effect
        from project import Clip, new_id
        _refuse_protected(project, start, end, "The new background")
        target = project.clip(clip_id)
        self._unlocked(project, target.track_id, target)
        ground = _track_above(project, target.track_id, "Background")
        placed = []
        if chosen:
            share = (end - start) // len(chosen)
            for index, item in enumerate(chosen):
                media = project.source(item)
                first = start + index * share
                last = end if index == len(chosen) - 1 else first + share
                clip = Clip(new_id(), media.id, ground.id, first, 0, last - first)
                clip.sound = False
                if media.media_type == "Video":
                    clip.in_ms = 0
                    clip.duration_ms = min(clip.duration_ms, max(1, int(media.duration_ms or clip.duration_ms)))
                scale, dx, dy, _crop = _cover(project, media, (0, 0, project.width, project.height))
                move = new_effect("transform")
                move.params.update(scale=round(scale, 5), x=round(dx, 2), y=round(dy, 2))
                clip.effects.append(move)
                project.clips.append(clip)
                placed.append(clip.id)
        else:
            plan = _plan(project, end - start, _stage_layers(project, look_used, end - start, stage, accent))
            placed.append(_overlay_clip(project, plan, f"New background: {stage}", start, end - start, ground.id).id)
        cut_track = _track_above(project, ground.id, "Speaker cut-out")
        copy = _copy(self, project, target, start, end, cut_track.id, "Speaker cut-out")
        _cutout(copy, mask, feather)
        return {"cutout_clip_id": copy.id, "background_clip_ids": placed, "track_id": ground.id}

    return self._change(change)


# ----------------------------------------------------------------------------- 3. make room
def make_room(self, clip_id: str, start_ms: int, duration_ms: int = 2500, side: str = "down", amount: float = 0.35,
              panel: str = "stage", record: dict | None = None, masked: bool = True, look: str = "",
              color: str = "") -> dict:
    """layout.make_room: the speaker glides ``side`` ("down", "left", "right", "up") by ``amount`` of the frame
    in 400 ms (the Move curve), stays while words go in the free part, and glides back at the end. ``panel``
    "stage": a panel in the look's colours with an accent edge slides into the free part with it ("none": the
    free part stays empty). With a person mask (the clip's, or ``record``) and ``masked`` the head stays in front
    of the panel (a cut-out copy above it). ONE undo; never over a protected part."""
    project = self.project
    speaker, _source = _speaker(project, clip_id)
    start, end = _span(speaker, start_ms, duration_ms)
    if side not in SIDES:
        raise LayoutError(f"side is one of {', '.join(SIDES)}.")
    if panel not in STAGES and panel != "stage":
        raise LayoutError("panel is stage or none.")
    amount = _check_share(amount, "amount", 0.1, 0.6)
    mask = (deepcopy(record) if record else deepcopy(speaker.subject_mask or {})) if masked else {}
    if mask and project.source(speaker.source_id).media_type != "Video":
        mask = {}
    look_used, accent = _look(look), _check_colour(color) or _look(look).palette["accent"]
    _refuse_protected(project, start, end, "The move")
    width, height = float(project.width), float(project.height)
    duration = end - start
    dx = {"left": -amount * width, "right": amount * width}.get(side, 0.0)
    dy = {"down": amount * height, "up": -amount * height}.get(side, 0.0)
    layers = []
    if panel == "stage":
        from motion_presets import _stage_fill
        line = max(3.0, 0.006 * min(width, height))
        if side in ("down", "up"):
            pw, ph = width, abs(dy) + 2
            anchor = [width / 2, ph] if side == "down" else [width / 2, 0]
            rest = 0.0 if side == "down" else height
            moved = ph if side == "down" else height - ph
            axis, at = "y", width / 2
            edge = {**_rect(width, line, accent), "anchor": [width / 2, line if side == "down" else 0]}
        else:
            pw, ph = abs(dx) + 2, height
            anchor = [pw, height / 2] if side == "right" else [0, height / 2]
            rest = 0.0 if side == "right" else width
            moved = pw if side == "right" else width - pw
            axis, at = "x", height / 2
            edge = {**_rect(line, height, accent), "anchor": [line if side == "right" else 0, height / 2]}
        other = "x" if axis == "y" else "y"
        from motion_presets import _shadow
        edge_anchor = edge.pop("anchor")
        panel_shape = {**_rect(pw, ph, _stage_fill(look_used, pw, ph)),
                       "glow": _shadow(min(width, height), look_used, 0.6)}  # Depth: a soft shadow on the footage.
        for ident, shape, the_anchor in (("panel", panel_shape, anchor), ("edge", edge, edge_anchor)):
            layers.append({**shape, "id": ident, "anchor": [round(v, 2) for v in the_anchor], "start_ms": 0,
                           "duration_ms": duration,
                           "transform": {other: round(at, 2), axis: _glide(duration, rest, moved)}})

    def change(project):
        _refuse_protected(project, start, end, "The move")
        target = project.clip(clip_id)
        self._unlocked(project, target.track_id, target)
        first, last = _clock(target, start), _clock(target, end)
        move = _transform({"x": _move_keys(first, last, 0.0, round(dx, 2)),
                           "y": _move_keys(first, last, 0.0, round(dy, 2))})
        target.effects.append(move)
        result = {"effect_id": move.id, "panel_clip_id": "", "cutout_clip_id": ""}
        above = target.track_id
        if layers:
            track = _track_above(project, target.track_id, "Make room")
            result["panel_clip_id"] = _overlay_clip(project, _plan(project, duration, layers), f"Make room: {side}",
                                                    start, duration, track.id).id
            above = track.id
        if mask:
            cut_track = _track_above(project, above, "Speaker cut-out")
            copy = _copy(self, project, target, start, end, cut_track.id, "Speaker cut-out")
            _cutout(copy, mask, 2.0, shadow=False)
            result["cutout_clip_id"] = copy.id
        return result

    return {**self._change(change), "side": side, "move": {"x": round(dx, 2), "y": round(dy, 2)}}


def _rect(w, h, fill, **extra):
    from motion_presets import _rect as rect
    return rect(w, h, 0, fill, **extra)


# ----------------------------------------------------------------------------- 4. split screen
def split(self, clip_id: str, start_ms: int, duration_ms: int = 3000, other: str = "", other_2: str = "",
          direction: str = "top_bottom", speaker_first: bool = True, other_in_ms: int = 0, face_x: float = 0.5,
          face_y: float = 0.36, line: bool = True, pop_out: bool = False, record: dict | None = None,
          look: str = "", color: str = "") -> dict:
    """layout.split: from ``start_ms`` for ``duration_ms`` the frame is split ``direction`` ("top_bottom" or
    "side_by_side") into 2 parts (3 with ``other_2``): the speaker in the first part (``speaker_first``; else the
    last) with the face (face_x / face_y, shares of the frame) in its middle, and ``other`` (and ``other_2``) - a
    picture or a clip of the Media Bin, from ``other_in_ms`` - filling the others, sliding in (400 ms) and out.
    ``line``: a thin line between the parts. ``pop_out``: the speaker's cut-out (person mask) on top so the head
    overlaps the line. The layout holds while cards change above it. ONE undo; never over a protected part."""
    project = self.project
    speaker, speaker_source = _speaker(project, clip_id)
    start, end = _span(speaker, start_ms, duration_ms)
    if direction not in SPLITS:
        raise LayoutError(f"direction is one of {', '.join(SPLITS)}.")
    names = [item for item in (other, other_2) if item]
    if not other:
        raise LayoutError("other is the picture or clip of the Media Bin for the second part (its source id).")
    for item in names:
        media = next((source for source in project.sources if source.id == item), None)
        if media is None or media.media_type not in ("Video", "Image"):
            raise LayoutError("other / other_2 are pictures or videos of the Media Bin (their source ids).")
    _check_time(other_in_ms, "other_in_ms", 0, 7 * 24 * 3600 * 1000)
    face = (_check_share(face_x, "face_x") * project.width, _check_share(face_y, "face_y") * project.height)
    mask = _mask_of(speaker, record) if pop_out else {}
    look_used, accent = _look(look), _check_colour(color)
    _refuse_protected(project, start, end, "The split screen")
    width, height = float(project.width), float(project.height)
    count = 1 + len(names)
    parts = []
    for index in range(count):
        if direction == "top_bottom":
            parts.append((0.0, height * index / count, width, height / count))
        else:
            parts.append((width * index / count, 0.0, width / count, height))
    speaker_part = parts[0] if speaker_first else parts[-1]
    other_parts = parts[1:] if speaker_first else parts[:-1]
    dw, dh = _fitted(project, speaker_source)
    scale = max(1.0, speaker_part[2] / dw, speaker_part[3] / dh)
    target = (speaker_part[0] + speaker_part[2] / 2, speaker_part[1] + 0.45 * speaker_part[3])
    sdx, sdy = _aim(project, speaker_source, scale, face, target, speaker_part)
    duration = end - start
    line_layers = []
    if line and count > 1:
        thick = max(2.0, 0.004 * min(width, height))
        fill = accent or "#ffffff"
        for index in range(1, count):
            if direction == "top_bottom":
                shape, place = _rect(width, thick, fill), (width / 2, height * index / count)
            else:
                shape, place = _rect(thick, height, fill), (width * index / count, height / 2)
            line_layers.append({**shape, "id": f"line{index}", "start_ms": 0, "duration_ms": duration,
                                "glow": {"color": "#000000", "radius": round(max(1.0, 0.012 * min(width, height)), 1),
                                         "strength": 0.35},
                                "transform": {"x": round(place[0], 2), "y": round(place[1], 2),
                                              "scale": _ov_keys([(0, 0.0, "hold"), (MOVE_MS // 2, 0.0, EASE),
                                                                 (MOVE_MS + 200, 1.0, "hold")]),
                                              "opacity": _ov_keys([(0, 1.0, "hold"), (duration - 200, 1.0, "Exit"),
                                                                   (duration, 0.0, "linear")])}})

    def change(project):
        from effects import new_effect
        from project import Clip, new_id
        _refuse_protected(project, start, end, "The split screen")
        target = project.clip(clip_id)
        self._unlocked(project, target.track_id, target)
        first, last = _clock(target, start), _clock(target, end)
        move = _transform({"scale": _move_keys(first, last, 1.0, round(scale, 4)),
                           "x": _move_keys(first, last, 0.0, sdx), "y": _move_keys(first, last, 0.0, sdy)})
        target.effects.append(move)
        below = target.track_id
        placed = []
        for item, part in zip(names, other_parts):
            media = project.source(item)
            track = _track_above(project, below, "Split")
            below = track.id
            clip = Clip(new_id(), media.id, track.id, start, 0, duration)
            clip.sound = False
            if media.media_type == "Video":
                available = int(media.duration_ms or duration) - other_in_ms
                if available < MIN_MS:
                    raise LayoutError("The other clip is shorter than the time asked from other_in_ms.")
                clip.in_ms, clip.duration_ms = other_in_ms, min(duration, available)
            cover, dx, dy, crop = _cover(project, media, part)
            cut = new_effect("crop")
            cut.params.update(crop)
            clip.effects.append(cut)
            # It slides in from its own side (the side away from the speaker) and out again.
            away_x = (width if part[0] + part[2] / 2 > width / 2 else -width) if direction == "side_by_side" else 0
            away_y = (height if part[1] + part[3] / 2 > height / 2 else -height) if direction == "top_bottom" else 0
            span = clip.duration_ms
            clip.effects.append(_transform({"scale": _move_keys(0, span, round(cover, 5), round(cover, 5)),
                                            "x": _move_keys(0, span, round(dx + away_x, 2), round(dx, 2)),
                                            "y": _move_keys(0, span, round(dy + away_y, 2), round(dy, 2))}))
            project.clips.append(clip)
            placed.append(clip.id)
        result = {"effect_id": move.id, "other_clip_ids": placed, "line_clip_id": "", "cutout_clip_id": ""}
        if line_layers:
            track = _track_above(project, below, "Split line")
            below = track.id
            result["line_clip_id"] = _overlay_clip(project, _plan(project, duration, line_layers), "Split line",
                                                   start, duration, track.id).id
        if mask:
            cut_track = _track_above(project, below, "Speaker cut-out")
            copy = _copy(self, project, target, start, end, cut_track.id, "Speaker cut-out")
            _cutout(copy, mask, 2.0)
            result["cutout_clip_id"] = copy.id
        return result

    return {**self._change(change), "direction": direction, "parts": count,
            "speaker_move": {"scale": round(scale, 4), "x": sdx, "y": sdy}}


# ----------------------------------------------------------------------------- 5. focus box (card on a blurred copy)
def focus_box(self, clip_id: str, start_ms: int, duration_ms: int = 2500, size: float = 0.8, x: float = 0.5,
              y: float = 0.4, blur: float = 26.0, dim: float = 0.35, text: str = "", face_x: float = 0.5,
              look: str = "", color: str = "") -> dict:
    """layout.focus_box: from ``start_ms`` for ``duration_ms`` the shot glides (400 ms, the Move curve) into a
    rounded card ``size`` of the frame's width at (x, y) over a blurred (``blur`` px), darker (``dim``) copy of
    itself, with a soft shadow and a thin light edge; ``text``: a line under the card. In a wide frame the card has
    the frame's shape; in a tall frame it is a little taller than wide (the training batch's cards) and the picture
    is scaled to fill it with the face (``face_x``, a share of the frame) in the middle. It glides back to the full
    frame at the end. ONE undo; never over a protected part."""
    from motion_presets import _alpha, _fade, _shadow
    project = self.project
    speaker, _source = _speaker(project, clip_id)
    start, end = _span(speaker, start_ms, duration_ms)
    size = _check_share(size, "size", 0.4, 0.95)
    cx, cy = _check_share(x, "x") * project.width, _check_share(y, "y") * project.height
    blur = _check_share(blur, "blur", 0, 30)
    dim = _check_share(dim, "dim", 0, 0.8)
    words = str(text or "").strip()
    _check_text((words, "The text"))
    if len(words) > 80:
        raise LayoutError("Keep the line under the card short (at most 80 letters).")
    look_used, accent = _look(look), _check_colour(color)
    _refuse_protected(project, start, end, "The focus box")
    width, height = float(project.width), float(project.height)
    unit = min(width, height)
    duration = end - start
    face = _check_share(face_x, "face_x")
    dx, dy = round(cx - width / 2, 2), round(cy - height / 2, 2)
    card_w = size * width
    card_h = size * height if width >= height else min(size * height, 1.1 * card_w)
    # The matte: a rounded rectangle of the card's shape that starts as large as the frame (it covers it) and
    # glides down to the card, with the picture (the same curve, the same times).
    matte_w = max(width, height * card_w / card_h)
    matte_h = matte_w * card_h / card_w
    end_scale = card_w / matte_w - 1.5 / matte_w                # Half a pixel inside the card's edge.
    radius = 0.035 * unit
    matte = [{**_rect(matte_w, matte_h, "#ffffff"), "radius": round(radius * matte_w / card_w, 2), "id": "card",
              "start_ms": 0, "duration_ms": duration,
              "transform": {"x": _glide(duration, width / 2, width / 2 + dx), "y": _glide(duration, height / 2,
                                                                                          height / 2 + dy),
                            "scale": _glide(duration, 1.0, end_scale)}}]
    fitted_w, fitted_h = _fitted(project, project.source(speaker.source_id))
    picture_scale = round(min(5.0, max(size, card_w / fitted_w, card_h / fitted_h) * 1.002), 4)
    # The face in the card's middle, kept so the picture still covers the card.
    shift = (0.5 - face) * width * picture_scale
    spare = max(0.0, (fitted_w * picture_scale - card_w) / 2)
    picture_dx = round(dx + max(-spare, min(spare, shift)), 2)
    shadow = [{**_rect(card_w, card_h, "#000000"), "radius": round(radius, 2), "id": "shadow",
               "glow": _shadow(unit, look_used, 0.7), "start_ms": 0, "duration_ms": duration,
               "transform": {"x": round(cx, 2), "y": round(cy + 0.006 * unit, 2),
                             "opacity": _ov_keys([(0, 0.0, "hold"), (MOVE_MS // 2, 0.0, EASE), (MOVE_MS, 0.55, "hold"),
                                                  (duration - MOVE_MS, 0.55, EASE),
                                                  (duration - MOVE_MS // 2, 0.0, "hold")])}}]
    edge = {**_rect(card_w, card_h, None, stroke={"color": _alpha("#ffffff", 0.55),
                                                  "width": round(max(1.5, 0.0025 * unit), 1)}),
            "radius": round(radius, 2), "id": "edge", "start_ms": 0, "duration_ms": duration,
            "transform": {"x": round(cx, 2), "y": round(cy, 2),
                          "opacity": _ov_keys([(0, 0.0, "hold"), (MOVE_MS, 0.0, EASE), (MOVE_MS + 200, 1.0, "hold"),
                                               (duration - MOVE_MS - 100, 1.0, EASE),
                                               (duration - MOVE_MS + 50, 0.0, "hold")])}}
    top = [edge]
    if words:
        layer, tw, th = _words(look_used, "headline", words, 0.055 * unit, look_used.palette["text"],
                               max_width=0.9 * width)
        layer["glow"] = {"color": look_used.palette["shadow"], "radius": round(max(1.0, 0.02 * unit), 1),
                         "strength": 0.8}
        begin = MOVE_MS + 80
        if duration - begin > 400:
            top.append({**layer, "id": "words", "start_ms": begin, "duration_ms": duration - begin,
                        "transform": {"x": round(cx, 2), "y": _ov_keys([(0, cy + card_h / 2 + 0.06 * unit + th / 2
                                                                         + 0.02 * unit, "Ease Out"),
                                                                        (300, cy + card_h / 2 + 0.06 * unit + th / 2,
                                                                         "hold")]),
                                      "opacity": _fade(200, duration - begin - 250, duration - begin - 80)}})

    def change(project):
        from effects import new_effect
        _refuse_protected(project, start, end, "The focus box")
        target = project.clip(clip_id)
        self._unlocked(project, target.track_id, target)
        back_track = _track_above(project, target.track_id, "Focus box")
        back = _copy(self, project, target, start, end, back_track.id, "Blurred copy")
        enlarge = new_effect("transform")  # It covers the frame (a wide picture in a tall frame too).
        enlarge.params.update(scale=round(min(5.0, max(width / fitted_w, height / fitted_h) * 1.08), 4))
        soft = new_effect("blur")
        soft.params.update(radius=float(blur))
        darker = new_effect("color")
        darker.params.update(exposure=round(max(-4.0, -dim * 2.2), 3), saturation=0.85)
        back.effects += [soft, darker, enlarge]
        shadow_track = _track_above(project, back_track.id, "Focus box shadow")
        _overlay_clip(project, _plan(project, duration, shadow), "Focus box shadow", start, duration, shadow_track.id)
        card_track = _track_above(project, shadow_track.id, "Focus box card")
        card_track.matte_mode = "alpha"
        card = _copy(self, project, target, start, end, card_track.id, "Card")
        first, last = 0 + card.effect_offset_ms, duration + card.effect_offset_ms
        # The picture fills the card (a wide picture in a tall frame is scaled up: no black bar shows in it).
        card.effects.append(_transform({"scale": _move_keys(first, last, 1.0, picture_scale),
                                        "x": _move_keys(first, last, 0.0, picture_dx),
                                        "y": _move_keys(first, last, 0.0, dy)}))
        matte_track = _track_above(project, card_track.id, "Focus box matte")
        _overlay_clip(project, _plan(project, duration, matte), "Focus box matte", start, duration, matte_track.id)
        top_track = _track_above(project, matte_track.id, "Focus box edge")
        placed = _overlay_clip(project, _plan(project, duration, top), "Focus box" + (f": {words}" if words else ""),
                               start, duration, top_track.id)
        return {"card_clip_id": card.id, "blurred_clip_id": back.id, "edge_clip_id": placed.id,
                "track_id": back_track.id}

    return self._change(change)


# ----------------------------------------------------------------------------- 6. band
def band(self, clip_id: str, start_ms: int = -1, duration_ms: int = 0, background: str = "blur",
         band_y: float = 0.5, size: float = 1.0, title: str = "", text: str = "", look: str = "",
         color: str = "") -> dict:
    """layout.band: a landscape picture as a band across a tall frame (or any frame), from ``start_ms`` (-1: the
    clip's start) for ``duration_ms`` (0: to the clip's end): the band ``size`` x the picture's fitted size, its
    middle at ``band_y``; around it ``background`` "blur" (its own copy, enlarged, blurred and darker) or "stage"
    (the look's colours); ``title`` above the band and ``text`` under it. Used when a landscape talk becomes a
    Short without cropping. ONE undo; never over a protected part."""
    from motion_presets import _alpha, _fade, _rounded_hole, _stage_fill
    project = self.project
    speaker, source = _speaker(project, clip_id)
    start, end = _span(speaker, speaker.start_ms if start_ms == -1 else start_ms, duration_ms)
    if background not in BAND_BACKGROUNDS:
        raise LayoutError(f"background is one of {', '.join(BAND_BACKGROUNDS)}.")
    band_y, size = _check_share(band_y, "band_y", 0.2, 0.8), _check_share(size, "size", 0.6, 1.4)
    heading, words = str(title or "").strip(), str(text or "").strip()
    _check_text((heading, "The title"), (words, "The text"))
    if len(heading) > 60 or len(words) > 80:
        raise LayoutError("Keep the words short (title at most 60 letters, text 80).")
    look_used, accent = _look(look), _check_colour(color) or _look(look).palette["accent"]
    _refuse_protected(project, start, end, "The band")
    width, height = float(project.width), float(project.height)
    unit = min(width, height)
    dw, dh = _fitted(project, source)
    bw, bh = dw * size, dh * size
    if bw > width * 1.001 and size > 1:
        bw, bh = width, dh * width / dw
        size = width / dw
    if bh > 0.8 * height:
        raise LayoutError("This picture is too tall for a band in this frame; a band is for a wide picture.")
    bx, by = (width - bw) / 2, band_y * height - bh / 2
    dx, dy = 0.0, round(band_y * height - height / 2, 2)
    duration = end - start
    radius = 0.012 * unit if bw < width - 1 else 0.0
    layers = []
    if background == "stage":
        frame = [["M", 0, 0], ["L", width, 0], ["L", width, height], ["L", 0, height], ["Z"]]
        hole = _rounded_hole(bx, by, bw, bh, radius) if radius else [["M", bx, by + bh], ["L", bx + bw, by + bh],
                                                                     ["L", bx + bw, by], ["L", bx, by], ["Z"]]
        path = [[item[0], *(round(v, 2) for v in item[1:])] for item in frame + hole]
        layers.append({"id": "stage", "kind": "shape", "shape": "path", "path": path,
                       "fill": _stage_fill(look_used, width, height), "start_ms": 0, "duration_ms": duration,
                       "transform": {"opacity": _fade(150, duration - 150, duration)}})
        layers.append({**_rect(bw + 2, bh + 2, None, stroke={"color": _alpha(accent, 0.9),
                                                            "width": round(max(2.0, 0.004 * unit), 1)}),
                       "radius": round(radius, 2), "id": "band-edge", "start_ms": 0, "duration_ms": duration,
                       "transform": {"x": round(width / 2, 2), "y": round(band_y * height, 2),
                                     "opacity": _fade(150, duration - 150, duration)}})
    for ident, value, role, px, centre in (("title", heading, "headline", 0.075, by / 2),
                                           ("text", words, "kicker", 0.05, by + bh + (height - by - bh) / 2)):
        if not value:
            continue
        layer, tw, th = _words(look_used, role, value, px * unit, look_used.palette["text"], bold=role != "headline",
                               max_width=0.88 * width)
        layer["glow"] = {"color": look_used.palette["shadow"], "radius": round(max(1.0, 0.018 * unit), 1),
                         "strength": 0.7}
        layers.append({**layer, "id": ident, "start_ms": 0, "duration_ms": duration,
                       "transform": {"x": round(width / 2, 2), "y": _ov_keys([(0, centre + 0.02 * unit, "Ease Out"),
                                                                              (350, centre, "hold")]),
                                     "opacity": _fade(250, duration - 200, duration)}})

    def change(project):
        from effects import new_effect
        _refuse_protected(project, start, end, "The band")
        target = project.clip(clip_id)
        self._unlocked(project, target.track_id, target)
        result = {"band_clip_id": target.id, "blurred_clip_id": "", "words_clip_id": ""}
        above = target.track_id
        whole = start == target.start_ms and end == target.end_ms
        keys = (lambda first, last, rest, moved: _move_keys(first, last, rest, moved, 0 if whole else MOVE_MS))
        if background == "blur":
            back_track = _track_above(project, target.track_id, "Band background")
            back = _copy(self, project, target, start, end, back_track.id, "Blurred copy")
            cover = max(width / dw, height / dh) * 1.06
            fill = new_effect("transform")
            fill.params.update(scale=round(cover, 4))
            soft = new_effect("blur")
            soft.params.update(radius=30.0)
            darker = new_effect("color")
            darker.params.update(exposure=-0.8, saturation=0.8)
            back.effects += [fill, soft, darker]
            band_track = _track_above(project, back_track.id, "Band")
            sharp = _copy(self, project, target, start, end, band_track.id, "Band")
            first, last = _clock(sharp, start), _clock(sharp, end)
            edges = new_effect("crop")  # Only the picture: the black bars the fit adds would hide the copy.
            edges.params.update(left=round(max(0.0, (width - dw) / 2 / width), 5),
                                right=round(max(0.0, (width - dw) / 2 / width), 5),
                                top=round(max(0.0, (height - dh) / 2 / height), 5),
                                bottom=round(max(0.0, (height - dh) / 2 / height), 5))
            sharp.effects.append(edges)
            sharp.effects.append(_transform({"scale": keys(first, last, 1.0, round(size, 4)),
                                             "y": keys(first, last, 0.0, dy)}))
            result.update(band_clip_id=sharp.id, blurred_clip_id=back.id)
            above = band_track.id
        else:
            first, last = _clock(target, start), _clock(target, end)
            target.effects.append(_transform({"scale": keys(first, last, 1.0, round(size, 4)),
                                              "x": keys(first, last, 0.0, dx), "y": keys(first, last, 0.0, dy)}))
        if layers:
            track = _track_above(project, above, "Band words")
            result["words_clip_id"] = _overlay_clip(project, _plan(project, duration, layers), "Band", start,
                                                    duration, track.id).id
        return result

    return {**self._change(change), "band": [round(bx, 1), round(by, 1), round(bw, 1), round(bh, 1)]}


# ----------------------------------------------------------------------------- 7. stacked (face on top, content below)
STACK_TOP = 0.4             # The face part's share of the frame's height (the study's 40 / 60).
STACK_TOP_RANGE = (0.25, 0.6)
FACE_ROOM = 2.5             # The face part shows this many face heights (head and shoulders).
FACE_ROOM_RANGE = (1.5, 6.0)
FACE_AT = 0.45              # The face's middle sits at this share of the face part's height.
STACK_PAD = 3.0             # Px each picture reaches past its part's edges (no dark line from pixel rounding).
STACK_FITS = ("cover", "whole")
MAX_FACE_SAMPLES = 2000
MIN_CONTENT_SHARE = 0.15    # "auto" needs a side away from the face with at least this share of the picture.
FRAMING_KINDS = ("transform", "crop")


def _check_box(value, name: str) -> tuple[float, float, float, float]:
    """A box [x, y, w, h] as shares of the picture, inside it, not empty."""
    message = f"{name} is a box [x, y, w, h] as shares of the picture (0 to 1), inside the picture and not empty."
    if not isinstance(value, (list, tuple)) or len(value) != 4 \
            or any(isinstance(item, bool) or not isinstance(item, (int, float)) for item in value):
        raise LayoutError(message)
    x, y, w, h = (float(item) for item in value)
    if not (0 <= x < 1 and 0 <= y < 1 and 0.01 <= w and 0.01 <= h and x + w <= 1.0001 and y + h <= 1.0001):
        raise LayoutError(message)
    return x, y, min(w, 1 - x), min(h, 1 - y)


def _face_samples(face, faces, start: int, end: int) -> list[tuple[int, tuple]]:
    """[(timeline ms, box)] in time order: the face samples inside [start, end], or the one fixed face box."""
    if faces:
        if not isinstance(faces, (list, tuple)) or len(faces) > MAX_FACE_SAMPLES:
            raise LayoutError(f"faces is a list of at most {MAX_FACE_SAMPLES} face samples [at_ms, x, y, w, h].")
        found = {}
        for item in faces:
            if not isinstance(item, (list, tuple)) or len(item) != 5 or type(item[0]) is not int:
                raise LayoutError("Each face sample is [at_ms, x, y, w, h]: a time on the timeline (whole ms) and "
                                  "the face box as shares of the picture.")
            if start <= item[0] <= end:
                found[item[0]] = _check_box(list(item[1:]), "A face sample's box")
        if not found:
            raise LayoutError("None of the face samples falls inside the layout's time. Give samples from "
                              f"{start} to {end} ms on the timeline.")
        return sorted(found.items())
    if face:
        return [(start, _check_box(face, "face"))]
    raise LayoutError("Give the face: face [x, y, w, h] (a box, shares of the picture) or faces (face samples over "
                      "time, [at_ms, x, y, w, h] each, from the face map).")


def content_side(face_boxes) -> tuple[float, float, float, float]:
    """"auto" content: the picture minus the face - the largest side away from every box given (shares of the
    picture; the faces and what the top part shows round them): left of, right of, above or below them."""
    left = min(box[0] for box in face_boxes)
    top = min(box[1] for box in face_boxes)
    right = max(box[0] + box[2] for box in face_boxes)
    bottom = max(box[1] + box[3] for box in face_boxes)
    sides = [(left, (0.0, 0.0, left, 1.0)), (1 - right, (right, 0.0, 1 - right, 1.0)),
             (top, (0.0, 0.0, 1.0, top)), (1 - bottom, (0.0, bottom, 1.0, 1 - bottom))]
    share, box = max(sides, key=lambda item: item[0])
    if share < MIN_CONTENT_SHARE:
        raise LayoutError("The face fills most of the picture: there is no content beside it. Give content as a box "
                          "[x, y, w, h], or use clip.reframe or layout.band for a plain talk.")
    return tuple(round(value, 5) for value in box)


def samples_from_track(clip, source, track, *, in_ms: int, fps, every_ms: int = 500) -> list[list]:
    """Face samples for layout.stacked from a face track (tracking.detect_faces / reframe_track: one source-pixel
    box per frame from source time ``in_ms``): [timeline ms, x, y, w, h shares] about every ``every_ms``."""
    rate = float(Fraction(str(fps)) if not isinstance(fps, (int, float)) else fps) or 30.0
    width, height = float(source.width or 1), float(source.height or 1)
    speed = float(getattr(clip, "speed", 1.0) or 1.0)
    step = max(1, round(every_ms * rate / 1000))
    samples, last = [], None
    for index in list(range(0, len(track), step)) + ([len(track) - 1] if track else []):
        x, y, w, h = (float(value) for value in track[index][:4])
        at = clip.start_ms + round((in_ms + index * 1000 / rate - clip.in_ms) / speed)
        if not clip.start_ms <= at <= clip.end_ms or at == last:
            continue
        box = [max(0.0, x / width), max(0.0, y / height)]
        box += [max(0.01, min(w / width, 1 - box[0])), max(0.01, min(h / height, 1 - box[1]))]
        samples.append([int(at), *(round(value, 5) for value in box)])
        last = at
    return samples


def stacked(self, clip_id: str, start_ms: int = -1, duration_ms: int = 0, top: float = STACK_TOP,
            face: list | None = None, faces: list | None = None, content: str | list = "auto",
            face_room: float = FACE_ROOM, fit: str = "cover", line: bool = True, color: str = "") -> dict:
    """layout.stacked: a tall Short from ONE wide recording with a person (a webcam corner, a podcast, a talk with
    slides): the face area of the clip in the top part (``top`` of the frame's height; 0.4), the content area of
    the SAME clip below, both filling their part (nothing stretched), from ``start_ms`` (-1: the clip's start) for
    ``duration_ms`` (0: to the clip's end). ``face``: the face box [x, y, w, h] (shares of the picture), or
    ``faces``: face samples [at_ms, x, y, w, h] over time (the face map / reframe face track) - the top part
    follows the face. ``face_room``: how many face heights the top part shows. ``content``: a box [x, y, w, h] or
    "auto" (the largest side away from the face and the room the top part shows round it). ``fit``: "cover" (the content fills its part; the sides of a
    wide box are cut) or "whole" (all of the content box shows, a blurred, darker copy of it fills the rest -
    for slides and screens that must be read whole). ``line``: a thin line between the parts (``color``, white).
    On the whole clip the clip itself becomes the top part (its own Transform and Crop are replaced); on a part of
    it a silent copy does. ONE undo; never over a protected part."""
    project = self.project
    speaker, source = _speaker(project, clip_id)
    start, end = _span(speaker, speaker.start_ms if start_ms == -1 else start_ms, duration_ms)
    if project.height <= project.width:
        raise LayoutError("The stacked layout is for a tall frame (such as 1080 x 1920). Switch the sequence to "
                          "vertical first (sequence.settings).")
    top = _check_share(top, "top", *STACK_TOP_RANGE)
    face_room = _check_share(face_room, "face_room", *FACE_ROOM_RANGE)
    if not isinstance(line, bool):
        raise LayoutError("line is true or false.")
    if fit not in STACK_FITS:
        raise LayoutError(f"fit is one of {', '.join(STACK_FITS)}.")
    accent = _check_colour(color)
    samples = _face_samples(face, faces, start, end)
    if isinstance(content, str) and content != "auto":
        raise LayoutError("content is \"auto\" or a box [x, y, w, h] as shares of the picture.")
    content_box = None if isinstance(content, str) else _check_box(content, "content")
    _refuse_protected(project, start, end, "The stacked layout")
    width, height = float(project.width), float(project.height)
    split_y = round(top * height)
    face_part = (0.0, 0.0, width, float(split_y))
    content_part = (0.0, float(split_y), width, height - split_y)
    # The pictures cover their part with STACK_PAD px to spare on every side: the renderer's pixel rounding
    # would leave a dark line where a picture's edge meets the frame's edge exactly.
    face_cover = (-STACK_PAD, -STACK_PAD, width + 2 * STACK_PAD, split_y + 2 * STACK_PAD)
    content_cover = (-STACK_PAD, split_y - STACK_PAD, width + 2 * STACK_PAD, height - split_y + 2 * STACK_PAD)
    sw, sh = float(source.width or width), float(source.height or height)
    dw, dh = _fitted(project, source)
    rate = dw / sw
    left, upper = (width - dw) / 2, (height - dh) / 2

    def on_frame(u, v):  # A point of the picture (shares) on the fitted frame, before the Transform.
        return left + u * dw, upper + v * dh

    def covering(part) -> float:
        return max(part[2] / dw, part[3] / dh)

    # The face part: one zoom for the whole layout (the middle face height), so it never pumps; the move follows.
    heights = sorted(box[3] for _at, box in samples)
    face_h = heights[len(heights) // 2] * sh * rate
    face_scale = round(min(5.0, max(covering(face_cover), face_part[3] / (face_room * face_h))), 4)
    target = (face_part[0] + face_part[2] / 2, face_part[1] + FACE_AT * face_part[3])
    moves = [(at, _aim(project, source, face_scale, on_frame(box[0] + box[2] / 2, box[1] + box[3] / 2), target,
                       face_cover)) for at, box in samples]
    if content_box is None:
        # "auto": away from what the top part shows (the face and the room around it), so nothing shows twice.
        def seen(move) -> tuple[float, float, float, float]:
            def back(px, py):
                return (((width / 2 + (px - width / 2 - move[0]) / face_scale) - left) / dw,
                        ((height / 2 + (py - height / 2 - move[1]) / face_scale) - upper) / dh)
            (u0, v0), (u1, v1) = back(0.0, 0.0), back(width, float(split_y))
            u0, v0, u1, v1 = max(0.0, u0), max(0.0, v0), min(1.0, u1), min(1.0, v1)
            return u0, v0, max(0.0, u1 - u0), max(0.0, v1 - v0)
        content_box = content_side([box for _at, box in samples] + [seen(move) for _at, move in moves])
    # The content part: the content box covers it, its middle in the part's middle.
    bx, by, bw, bh = content_box
    content_scale = round(min(5.0, max(covering(content_cover), content_part[2] / (bw * dw),
                                       content_part[3] / (bh * dh))), 4)
    content_middle = (content_part[0] + content_part[2] / 2, content_part[1] + content_part[3] / 2)
    content_move = _aim(project, source, content_scale, on_frame(bx + bw / 2, by + bh / 2), content_middle,
                        content_cover)
    content_crop = {"top": round(split_y / height, 6)}
    sharp = (content_scale, content_move, content_crop)
    if fit == "whole":
        # All of the box, as large as fits the part, its middle in the part's middle; a Crop keeps only the box.
        scale = round(min(5.0, content_part[2] / (bw * dw), content_part[3] / (bh * dh)), 4)
        centre = on_frame(bx + bw / 2, by + bh / 2)
        move = tuple(round(content_middle[axis] - (width, height)[axis] / 2
                           - scale * (centre[axis] - (width, height)[axis] / 2), 2) for axis in (0, 1))

        def shown(u, v):
            point = on_frame(u, v)
            return (width / 2 + scale * (point[0] - width / 2) + move[0],
                    height / 2 + scale * (point[1] - height / 2) + move[1])
        (x0, y0), (x1, y1) = shown(bx, by), shown(bx + bw, by + bh)
        sharp = (scale, move, {"left": round(min(0.99, max(0.0, x0 / width)), 6),
                               "right": round(min(0.99, max(0.0, 1 - x1 / width)), 6),
                               "top": round(min(0.99, max(split_y, y0) / height), 6),
                               "bottom": round(min(0.99, max(0.0, 1 - y1 / height)), 6)})
    duration = end - start
    line_layers = []
    if line:
        thick = max(2.0, 0.004 * min(width, height))
        line_layers.append({**_rect(width, thick, accent or "#ffffff"), "id": "line", "start_ms": 0,
                            "duration_ms": duration,
                            "glow": {"color": "#000000", "radius": round(max(1.0, 0.012 * min(width, height)), 1),
                                     "strength": 0.35},
                            "transform": {"x": round(width / 2, 2), "y": float(split_y)}})

    def framed(clip, scale: float, points, crop: dict) -> None:
        """The clip's own Transform and Crop replaced by the layout's: the Transform (keys on the clip's clock
        when it moves), then a Crop in frame shares that keeps only its part."""
        from effects import Keyframe, new_effect
        clip.effects = [effect for effect in clip.effects if effect.kind not in FRAMING_KINDS]
        move = new_effect("transform")
        move.params.update(scale=scale, x=points[0][1][0], y=points[0][1][1])
        if len({place for _at, place in points}) > 1:
            for index, name in enumerate(("x", "y")):
                move.keyframes[name] = [Keyframe(_clock(clip, at), place[index], "linear") for at, place in points]
        cut = new_effect("crop")
        cut.params.update(crop)
        clip.effects += [move, cut]

    face_crop = {"bottom": round(1 - split_y / height, 6)}

    def change(project):
        from effects import new_effect
        _refuse_protected(project, start, end, "The stacked layout")
        target_clip = project.clip(clip_id)
        self._unlocked(project, target_clip.track_id, target_clip)
        whole = start == target_clip.start_ms and end == target_clip.end_ms
        below = target_clip.track_id
        if whole:
            face_clip = target_clip
        else:
            track = _track_above(project, below, "Stacked face")
            below = track.id
            face_clip = _copy(self, project, target_clip, start, end, track.id, "Stacked face")
        framed(face_clip, face_scale, moves, face_crop)
        result = {"face_clip_id": face_clip.id, "content_clip_id": "", "backing_clip_id": "", "line_clip_id": ""}
        if fit == "whole":  # The content's own blurred, darker copy fills its part behind the whole box.
            track = _track_above(project, below, "Stacked backing")
            below = track.id
            backing = _copy(self, project, target_clip, start, end, track.id, "Stacked backing")
            soft, darker = new_effect("blur"), new_effect("color")
            soft.params.update(radius=24.0)
            darker.params.update(exposure=-0.8, saturation=0.8)
            backing.effects += [soft, darker]
            framed(backing, content_scale, [(start, content_move)], content_crop)
            result["backing_clip_id"] = backing.id
        track = _track_above(project, below, "Stacked content")
        below = track.id
        content_clip = _copy(self, project, target_clip, start, end, track.id, "Stacked content")
        framed(content_clip, sharp[0], [(start, sharp[1])], sharp[2])
        result["content_clip_id"] = content_clip.id
        if line_layers:
            track = _track_above(project, below, "Stacked line")
            result["line_clip_id"] = _overlay_clip(project, _plan(project, duration, line_layers), "Stacked line",
                                                   start, duration, track.id).id
        return result

    return {**self._change(change), "top": round(top, 4), "split_y": split_y,
            "content": [round(value, 5) for value in content_box], "fit": fit,
            "face_keys": len({m for _a, m in moves}),
            "face_move": {"scale": face_scale, "x": moves[0][1][0], "y": moves[0][1][1]},
            "content_move": {"scale": sharp[0], "x": sharp[1][0], "y": sharp[1][1]}}


METHODS = {"cutout_sticker": cutout_sticker, "new_background": new_background, "make_room": make_room,
           "split_layout": split, "focus_box": focus_box, "band_layout": band}
# Whole-Short framings: commands, but not graphic presets the edit brain places at moments (preset_registry reads
# METHODS only).
FRAMINGS = {"stacked_layout": stacked}


def attach(editor_class) -> None:
    """Give the Editor the layout.* commands of request 114 and the stacked layout (study row 16)."""
    for name, function in {**METHODS, **FRAMINGS}.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


__all__ = ["FRAMINGS", "LayoutError", "METHODS", "attach", "band", "content_side", "cutout_sticker", "focus_box",
           "make_room", "new_background", "samples_from_track", "split", "stacked", "sticker_png", "sticker_plan"]
