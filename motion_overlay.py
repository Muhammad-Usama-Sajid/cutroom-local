"""Motion overlays on the timeline (the owner's requests 102-103; docs/OVERLAY.md section 6): glowing icons, light
sweeps, Lottie assets and words that pop, drawn by the fast ThorVG engine (overlay_renderer.py) OVER the real
footage.

  The graphic   A Graphic of kind "motion_overlay" holds an overlay PLAN (overlay_renderer's plain data) in the
                sequence's pixels, its times from the graphic's own start. One clip on a video track (a "Motion
                overlay" track on top by default); trims shift the plan like any graphic's clock.
  The command   graphic.insert_motion_overlay places a READY preset the edit brain names by id - it never designs:
                  icon_glow    an icon of the motion asset library (asset_id) pops in, a soft glow pulses round it
                  light_sweep  a soft band of light sweeps across the picture (asset_id: a light picture instead)
                  asset        a Lottie animation (or an icon / picture) of the library by its id
                  text_pop     a few words pop in with a glow, in the look's headline font
                  and the training batch's ready presets (motion_presets.py): pill_label, info_card, photo_card,
                  message_bubble, grid_stage, device_frame, drawn_underline
                Colours, fonts and timing come from a motion look (motion_look.py). A protected part of the
                recording (recitation, quotations) is never covered: the command refuses it.
  Export        media_engine gathers every motion overlay clip of the sequence into ONE plan (export_overlay) and
                pipes its frames into the same FFmpeg run, composited at the overlay track's place in the layer
                order. Only the frames inside the overlay clips are drawn and sent (the stream's timestamps jump
                over the gaps). A clip with effects, a speed or a blend mode, and every overlay in a sequence with
                groups, track mattes or motion blur, goes through the graphic raster path instead (the same
                pictures, slower).
  Paused frame  graphics_renderer draws the plan's frame (overlay_renderer.render_frame) as the graphic's raster,
  and playback  so paused frames, range renders and live playback show it at the clip's track like any graphic.
  Credits       credit_lines(project): the credit lines of the motion assets the project uses, its overlay plans'
                files included, for Publishing's description.
"""

from __future__ import annotations

from copy import deepcopy
from fractions import Fraction
import math
from pathlib import Path
import threading
from types import SimpleNamespace

PRESETS = {
    "icon_glow": "An icon of the motion asset library (asset_id) pops in; a soft glow pulses round it.",
    "light_sweep": "A soft band of light sweeps across the picture once (asset_id: a light picture instead).",
    "asset": "A Lottie animation (or an icon / picture) of the motion asset library, by its id, over the footage.",
    "text_pop": "A few words (text) pop in with a soft glow, in the look's headline font.",
}
NEEDS_ASSET = ("icon_glow", "asset")
ASSET_FORMATS = {"icon_glow": ("svg", "png", "lottie"), "asset": ("lottie", "svg", "png"), "light_sweep": ("png",)}
# The training batch's ready presets (motion_presets.py, 16 November 2026): pills, cards, photo cards, bubbles,
# stages, a phone frame and a drawn underline - drawn by the same engine, placed by the same command.
import motion_presets as _batch_presets  # noqa: E402 - the presets' own module (it imports this one lazily)

PRESETS.update(_batch_presets.PRESETS)
ASSET_FORMATS.update(_batch_presets.ASSET_FORMATS)
TRACK_NAME = "Motion overlay"
MIN_DURATION_MS = 200
MAX_DURATION_MS = 60_000
MAX_TEXT = 120
PULSE_MS = 700                 # Half a breath of the icon's glow.
PIPE_LABEL = "motionoverlay"   # The overlay stream's picture label in the export graph.
# What the drawing processes send FFmpeg: "rgba" (FFmpeg converts it on its filter thread) or "yuva420p"
# (converted in the drawing processes; 37 % fewer bytes). On the fully loaded PC of 15 Nov 2026 one fam.mp4 export
# took 128 s with rgba and 305 s with yuva420p (docs/OVERLAY.md 6), so rgba stays until a quiet-PC measurement.
PIPE_PIXEL_FORMAT = "rgba"


class MotionOverlayError(ValueError):
    """The overlay cannot be placed or drawn; the message says why in plain words."""


# ----------------------------------------------------------------------------- the presets (plain plans)
def _keys(points) -> list[dict]:
    """[(t, v, ease)] -> keyframes with strictly growing whole-millisecond times (a short clip squeezes them)."""
    out, last = [], -1
    for t, v, ease in points:
        t = int(round(t))
        if t <= last:
            continue
        out.append({"t": t, "v": float(v), "ease": ease})
        last = t
    return out


def _times(look, duration: int) -> tuple[int, int, str, str]:
    """(entrance ms, exit start ms, entrance preset, exit preset) from the look's card_rise and exit motions."""
    rise, leave = look.timing["card_rise"], look.timing["exit"]
    entrance = max(1, min(rise.duration_ms, duration // 3))
    exit_ms = max(1, min(leave.duration_ms, duration // 3))
    return entrance, max(entrance + 1, duration - exit_ms), rise.preset, leave.preset


def _pop(look, duration: int, low: float = 0.6, high: float = 1.0) -> dict:
    """Scale up with the look's entrance (it overshoots and settles), a quick fade in, and the look's exit."""
    entrance, leave, rise, out = _times(look, duration)
    return {"scale": _keys([(0, low, rise), (entrance, high, "hold"), (leave, high, out), (duration, high * 0.9,
                                                                                            "linear")]),
            "opacity": _keys([(0, 0.0, "Ease Out"), (min(150, entrance), 1.0, "hold"), (leave, 1.0, out),
                              (duration, 0.0, "linear")])}


def _pulse(look, duration: int) -> list[dict]:
    """The halo's opacity: in with the icon, then breathing (0.95 / 0.4) until the exit, then out."""
    entrance, leave, _rise, out = _times(look, duration)
    points, t, bright = [(0, 0.0, "Ease Out"), (entrance, 0.95, "ease_in_out")], entrance, False
    while t + PULSE_MS < leave:
        t += PULSE_MS
        points.append((t, 0.95 if bright else 0.4, "ease_in_out"))
        bright = not bright
    points += [(leave, points[-1][1], out), (duration, 0.0, "linear")]
    return _keys(points)


def _asset_layer(ident: str, asset: dict, side: float, color: str) -> dict:
    """An asset as a layer ``side`` pixels on its longer side: an SVG icon in ``color``, a PNG sprite, a Lottie."""
    import overlay_renderer
    path, kind = asset["path"], asset["format"]
    if kind == "svg":
        text = Path(path).read_text(encoding="utf-8", errors="replace")
        w, h = overlay_renderer.svg_size(text)
        return {"id": ident, "kind": "svg", "file": path, "color": color, "size": _fit(w, h, side)}
    if kind == "png":
        import motion_assets
        with open(path, "rb") as handle:
            w, h = motion_assets.png_size(handle.read(32))
        return {"id": ident, "kind": "sprite", "file": path, "size": _fit(w or 1, h or 1, side)}
    info = overlay_renderer._lottie_info(Path(path), f"The asset {asset.get('id', '')}")
    layer = {"id": ident, "kind": "lottie", "file": path, "size": _fit(info["w"], info["h"], side),
             "loop": "loop" in (asset.get("flags") or ())}
    if "currentColor" in (asset.get("colour_slots") or {}).values():
        layer["recolor"] = {"#000000": color}  # A line icon drawn in black (useAnimations): the look's colour.
    return layer


def _fit(width: float, height: float, side: float) -> list[float]:
    scale = side / max(float(width), float(height), 1.0)
    return [round(max(1.0, width * scale), 2), round(max(1.0, height * scale), 2)]


def build_plan(preset: str, width: int, height: int, fps, duration_ms: int, *, look=None, asset: dict | None = None,
               text: str = "", x: float = -1.0, y: float = -1.0, size: float = 0.0, color: str = "",
               items=None, title: str = "", picture: dict | None = None, mode: str = "", assets=None,
               value: float = -1.0, blur: float = 0.0) -> dict:
    """The overlay plan of a preset (overlay_renderer's plain data) for a ``width`` x ``height`` sequence at
    ``fps``, ``duration_ms`` long. ``asset`` {"path", "format", "id", "flags"} (motion_assets fetch), ``x`` / ``y``
    the middle as shares of the frame (-1: the preset's own place), ``size`` the size as a share of the shorter
    side (0: the preset's), ``color`` the main colour (#RRGGBB; "" = the look's). The training batch's presets
    (motion_presets.PRESETS) also take ``items``, ``title``, ``picture`` {"path", "width", "height"} and ``mode``."""
    import motion_look
    look = motion_look.look(look or motion_look.DEFAULT_LOOK)
    palette = look.palette
    unit = float(min(width, height))
    rate = Fraction(fps).limit_denominator(1001)
    duration = int(duration_ms)
    glow = palette["ring"]
    layers: list[dict] = []
    if preset == "icon_glow":
        side = (size or 0.26) * unit
        cx, cy = width * (x if x >= 0 else 0.5), height * (y if y >= 0 else 0.4)
        main = color or palette["text"]
        base = _asset_layer("halo", asset, side, main)
        halo = {**base, "start_ms": 0, "duration_ms": duration,
                "glow": {"color": glow, "radius": min(200.0, round(0.07 * unit, 1)), "strength": 1.0},
                "transform": {"x": cx, "y": cy, "scale": _pop(look, duration, 0.6, 1.06)["scale"],
                              "opacity": _pulse(look, duration)}}
        icon = {**deepcopy(base), "id": "icon", "start_ms": 0, "duration_ms": duration,
                "glow": {"color": glow, "radius": max(1.0, round(0.018 * unit, 1)), "strength": 0.9},
                "transform": {"x": cx, "y": cy, **_pop(look, duration)}}
        layers += [halo, icon]
    elif preset == "light_sweep":
        light = color or palette["cream"]
        cy = height * (y if y >= 0 else 0.5)
        band = (size or 0.2) * max(width, height)
        length = math.hypot(width, height) * 1.3
        entrance, leave, _rise, out = _times(look, duration)
        moving = _keys([(0, -band, look.timing["block_wipe"].preset), (duration, width + band, "linear")])
        fade = _keys([(0, 0.0, "Ease Out"), (entrance, 1.0, "hold"), (leave, 1.0, out), (duration, 0.0, "linear")])
        if asset is not None:
            layers.append({**_asset_layer("light", asset, band * 2, light), "blend": "screen", "start_ms": 0,
                           "duration_ms": duration, "transform": {"x": moving, "y": cy, "opacity": fade}})
        else:
            for ident, share, peak in (("glow-band", 1.0, "70"), ("core", 0.28, "D8")):
                w = round(band * share, 2)
                layers.append({"id": ident, "kind": "shape", "shape": "rect", "width": w, "height": round(length, 2),
                               "fill": {"type": "linear", "x1": 0, "y1": 0, "x2": w, "y2": 0,
                                        "stops": [[0, light + "00"], [0.5, light + peak], [1, light + "00"]]},
                               "start_ms": 0, "duration_ms": duration,
                               "transform": {"x": moving, "y": cy, "rotation": 18, "opacity": fade}})
            layers[-1]["glow"] = {"color": glow, "radius": max(1.0, round(0.03 * unit, 1)), "strength": 0.6}
    elif preset == "asset":
        side = (size or 0.4) * unit
        cx, cy = width * (x if x >= 0 else 0.5), height * (y if y >= 0 else 0.4)
        layer = _asset_layer("asset", asset, side, color or palette["text"])
        layers.append({**layer, "start_ms": 0, "duration_ms": duration,
                       "transform": {"x": cx, "y": cy, **_pop(look, duration, 0.85)}})
    elif preset == "text_pop":
        role = motion_look.role_for(text, "headline")
        spec = look.type[role]
        font_size = round((size or spec.size) * unit, 1)
        words = text.upper() if spec.caps and not motion_look.is_urdu_or_arabic(text) else text
        main = color or palette["text"]
        layer = {"id": "words", "kind": "text", "text": words, "font": motion_look.family(look, "headline", text),
                 "font_size": font_size, "max_width": round(width * 0.86, 1), "fill": main,
                 "glow": {"color": glow, "radius": max(1.0, round(0.02 * unit, 1)), "strength": 0.85},
                 "start_ms": 0, "duration_ms": duration,
                 "transform": {"x": width * (x if x >= 0 else 0.5), "y": height * (y if y >= 0 else 0.72),
                               **_pop(look, duration, 0.4)}}
        if role == "urdu":  # A thin Nastaliq cannot be read on footage (OWNER_REQUESTS 100): a stroke of its colour.
            layer["stroke"] = {"color": main, "width": round(max(2.0, font_size / 40), 1)}
        layers.append(layer)
    elif preset in _batch_presets.PRESETS:
        try:
            layers += _batch_presets.build_layers(preset, width, height, duration, look, text=text, items=items,
                                                  title=title, asset=asset, picture=picture, x=x, y=y, size=size,
                                                  color=color, mode=mode, assets=assets, value=value, blur=blur)
        except _batch_presets.PresetError as error:
            raise MotionOverlayError(str(error)) from None
    else:
        raise MotionOverlayError(f"Unknown motion overlay preset {preset!r}. Choose one of {', '.join(PRESETS)}.")
    return {"width": int(width), "height": int(height), "fps": [rate.numerator, rate.denominator],
            "duration_ms": duration, "layers": layers}


# ----------------------------------------------------------------------------- the command (Editor method)
def _free_track(project, start: int, end: int, track_id: str):
    """The track the overlay goes on: ``track_id``, else the lowest "Motion overlay" track free at that time, else
    a new one on top of the video tracks. Returns (track, created). A named track that already holds a clip at that
    time gives way to a free one (proof run 4, 2 Dec 2026: the self-check's replacement piece named a busy track and
    was refused - "a check repairs, it never throws the work away")."""
    from project import Track, new_id
    if track_id:
        track = project.track(track_id)
        if track.kind != "Video":
            raise MotionOverlayError("A motion overlay goes on a video track.")
        if track.locked:
            raise MotionOverlayError("This track is locked. Unlock it before editing.")
        if not any(clip.track_id == track.id and clip.start_ms < end and clip.end_ms > start
                   for clip in project.clips):
            return track, False
    for track in project.tracks:
        if track.kind == "Video" and not track.locked and track.name.startswith(TRACK_NAME) and not any(
                clip.track_id == track.id and clip.start_ms < end and clip.end_ms > start for clip in project.clips):
            return track, False
    taken = {track.name for track in project.tracks}
    number, title = 1, TRACK_NAME
    while title in taken:
        number += 1
        title = f"{TRACK_NAME} {number}"
    track = Track(new_id(), title, "Video")
    videos = [index for index, item in enumerate(project.tracks) if item.kind == "Video"]
    project.tracks.insert((videos[-1] + 1) if videos else 0, track)
    return track, True


def _fetch(editor, preset: str, asset_id: str) -> dict | None:
    if not asset_id:
        if preset in NEEDS_ASSET:
            raise MotionOverlayError(f"The {preset} overlay needs an asset_id from motion.assets_search (for example "
                                     "tabler:star).")
        return None
    if preset not in ASSET_FORMATS:
        raise MotionOverlayError(f"The {preset} overlay takes no asset_id.")
    import motion_assets
    library = motion_assets.library_of(editor)
    record = library.entry(asset_id.strip())
    fetched = library.fetch(asset_id.strip())
    if fetched["format"] not in ASSET_FORMATS[preset]:
        raise MotionOverlayError(f"The {preset} overlay takes a {' or '.join(ASSET_FORMATS[preset])} asset; "
                                 f"{asset_id} is {fetched['format'] or 'another kind'}.")
    return {"path": fetched["path"], "format": fetched["format"], "id": fetched["id"],
            "flags": list(record.get("flags", [])), "colour_slots": dict(record.get("colour_slots", {}))}


def _batch_options(preset: str, words: str, items, title, image, image_ms, mode) -> tuple[list[str], str]:
    """The training batch presets' own arguments checked: (the items, the title). The older presets take none."""
    heading = str(title or "").strip()
    batch = preset in _batch_presets.PRESETS
    if preset in _batch_presets.UI_PRESETS:  # The UI animations (OWNER_REQUESTS 114) check their own options.
        try:
            return _batch_presets.ui_options(preset, words, items, heading, image, image_ms, mode)
        except _batch_presets.PresetError as error:
            raise MotionOverlayError(str(error)) from None
    if not batch:
        if items or heading or image or mode or image_ms:
            raise MotionOverlayError(f"The {preset} overlay takes no items, title, image, image_ms or mode.")
        return [], ""
    labels = _batch_presets._clean_items(items)
    if len(heading) > _batch_presets.MAX_TITLE:
        raise MotionOverlayError(f"Keep the title short (at most {_batch_presets.MAX_TITLE} letters).")
    if mode and mode not in _batch_presets.MODES[preset]:
        raise MotionOverlayError(f"The {preset} overlay's mode is one of {', '.join(_batch_presets.MODES[preset])}.")
    if type(image_ms) is not int or not 0 <= image_ms <= 7 * 24 * 3600 * 1000:
        raise MotionOverlayError("image_ms is whole milliseconds into the video (0 or more).")
    if image and preset not in _batch_presets.NEEDS_IMAGE:
        raise MotionOverlayError(f"The {preset} overlay takes no image.")
    if preset == "pill_label" and not (labels or words):
        raise MotionOverlayError("The pill_label overlay needs its words: text (one pill) or items (a stack).")
    if preset == "pill_label" and len(labels) > 4:
        raise MotionOverlayError("A stack holds at most 4 pills.")
    if preset == "info_card" and not (labels or heading or words):
        raise MotionOverlayError("The info_card overlay needs a title and its rows (items).")
    if preset in _batch_presets.NEEDS_TEXT and not words:
        raise MotionOverlayError(f"The {preset} overlay needs the words to show (text).")
    if preset == "drawn_underline":
        return labels, heading
    try:
        for value, where in ((words, "The text"), (heading, "The title"),
                             *((label, "An item") for label in labels)):
            _batch_presets._check_words(value, where)
    except _batch_presets.PresetError as error:
        raise MotionOverlayError(str(error)) from None
    return labels, heading


# ------------------------------------------------- the UI animations' own values (OWNER_REQUESTS 114, 16 Nov 2026)
def _ui_values(editor, preset: str, asset_id: str, asset_ids, value, blur, mode: str = "") -> dict:
    """{"assets" (fetched icons), "value", "blur", "asset" (falling_assets' own video when none is named)} of a UI
    animation; {} for the other presets, which take none of them."""
    if preset not in _batch_presets.UI_PRESETS:
        if asset_ids or value != -1 or blur:
            raise MotionOverlayError(f"The {preset} overlay takes no asset_ids, value or blur.")
        return {}
    try:
        checked = _batch_presets.ui_values(preset, asset_id, asset_ids, value, blur)
    except _batch_presets.PresetError as error:
        raise MotionOverlayError(str(error)) from None
    assets = [_library_asset(editor, ident, _batch_presets.UI_ICON_FORMATS, preset) for ident in checked["asset_ids"]]
    found = {"assets": assets, "value": checked["value"], "blur": checked["blur"]}
    if preset == "falling_assets" and not asset_id:
        default = _batch_presets.FALLING_ASSETS[mode or _batch_presets.UI_MODES[preset][0]]
        found["asset"] = _library_asset(editor, default, _batch_presets.UI_ASSET_FORMATS[preset], preset)
    return found


def _library_asset(editor, asset_id: str, formats, preset: str) -> dict:
    """An asset of the library as motion_overlay's fetch gives it; a file that ships with Cutroom is used where it
    is when no data folder is known (offline, no cache needed)."""
    import motion_assets
    library = motion_assets.library_of(editor)
    record = library.entry(asset_id)
    if record.get("format") not in formats:
        raise MotionOverlayError(f"The {preset} overlay takes a {' or '.join(formats)} asset; {asset_id} is "
                                 f"{record.get('format') or 'another kind'}.")
    source = motion_assets.SOURCES.get(record["source"], {})
    if library.root is None and source.get("kind") == "bundled":
        path = str(motion_assets.BUNDLED_ROOT / record["file"])
    else:
        path = library.fetch(asset_id)["path"]
    return {"path": path, "format": record["format"], "id": record["id"], "flags": list(record.get("flags", [])),
            "colour_slots": dict(record.get("colour_slots", {}))}


def insert_motion_overlay(self, preset: str = "icon_glow", start_ms: int = 0, duration_ms: int = 2500,
                          asset_id: str = "", text: str = "", x: float = -1.0, y: float = -1.0, size: float = 0.0,
                          look: str = "", color: str = "", track_id: str = "", items: list | None = None,
                          title: str = "", image: str = "", image_ms: int = 0, mode: str = "",
                          asset_ids: list | None = None, value: float = -1.0, blur: float = 0.0) -> dict:
    """graphic.insert_motion_overlay: a ready motion overlay (PRESETS) at ``start_ms`` for ``duration_ms``, in ONE
    undo: a motion overlay graphic in the Media Bin and its clip on a "Motion overlay" track on top (or
    ``track_id``). Never over a protected part (recitation, quotations). The training batch's presets
    (motion_presets.py) also take ``items`` (pills, card rows), ``title``, ``image`` (a picture file or a Media
    Bin picture / video by its source id; ``image_ms``: the still's time in a video) and ``mode``; the UI
    animations (motion_presets.UI_PRESETS) ``asset_ids`` (icons), ``value`` and ``blur``."""
    import motion_look
    import overlay_renderer
    from broll import protected_spans
    from effects import Graphic
    from project import Clip, Source, new_id
    ui_value = value  # The checks below reuse the name "value" for their loops.
    if preset not in PRESETS:
        raise MotionOverlayError(f"Choose a motion overlay preset: {', '.join(PRESETS)}.")
    for value, name, low, high in ((start_ms, "start_ms", 0, 7 * 24 * 3600 * 1000),
                                   (duration_ms, "duration_ms", MIN_DURATION_MS, MAX_DURATION_MS)):
        if type(value) is not int or not low <= value <= high:
            raise MotionOverlayError(f"{name} must be whole milliseconds from {low} to {high}.")
    for value, name in ((x, "x"), (y, "y")):
        if type(value) not in (int, float) or not (value == -1 or 0 <= value <= 1):
            raise MotionOverlayError(f"{name} is a share of the frame from 0 to 1 (-1: the preset's own place).")
    if type(size) not in (int, float) or not 0 <= size <= 2:
        raise MotionOverlayError("size is a share of the frame's shorter side from 0 to 2 (0: the preset's own).")
    if color and not (isinstance(color, str) and len(color) == 7 and color.startswith("#")
                      and all(ch in "0123456789abcdefABCDEF" for ch in color[1:])):
        raise MotionOverlayError("color is #RRGGBB, or empty for the look's colour.")
    words = str(text or "").strip()
    if preset == "text_pop" and not words:
        raise MotionOverlayError("The text_pop overlay needs the words to show (text).")
    if len(words) > MAX_TEXT:
        raise MotionOverlayError(f"Keep the overlay's words short (at most {MAX_TEXT} letters).")
    labels, heading = _batch_options(preset, words, items, title, image, image_ms, mode)
    try:
        chosen = motion_look.look(look or motion_look.DEFAULT_LOOK)
    except ValueError as error:
        raise MotionOverlayError(str(error)) from None
    end = start_ms + duration_ms

    def refuse_protected(project) -> None:
        for first, last in protected_spans(project):
            if first < end and start_ms < last:
                raise MotionOverlayError("The motion overlay would cover a protected part (recitation or a "
                                         f"quotation, {first / 1000:g} to {last / 1000:g} s on the timeline); it is "
                                         "never covered. Choose another time.")

    refuse_protected(self.project)
    sequence = self.project
    if sequence.width % 2 or sequence.height % 2:
        raise MotionOverlayError("Motion overlays need a sequence with an even width and height.")
    ui = _ui_values(self, preset, str(asset_id or ""), asset_ids, ui_value, blur, mode)
    asset = _fetch(self, preset, str(asset_id or "")) or ui.pop("asset", None)
    picture = None
    if preset in _batch_presets.NEEDS_IMAGE:
        try:
            picture = _batch_presets.picture_for(self, image, image_ms)
        except _batch_presets.PresetError as error:
            raise MotionOverlayError(str(error)) from None
    plan = build_plan(preset, sequence.width, sequence.height, sequence.frame_rate, duration_ms, look=chosen,
                      asset=asset, text=words, x=float(x), y=float(y), size=float(size), color=color.lower(),
                      items=labels, title=heading, picture=picture, mode=mode, **ui)
    try:
        overlay_renderer.validate_plan(plan)  # Every file and slot checked now, in plain words.
    except overlay_renderer.OverlayPlanError as error:
        raise MotionOverlayError(f"The motion overlay could not be made: {error}") from None
    shown = words or heading or (labels[0] if labels else "")
    name = f"Motion overlay: {preset}" + (f" - {shown}" if shown else f" - {asset['id']}" if asset else "")

    def change(project) -> dict:
        refuse_protected(project)
        track, _created = _free_track(project, start_ms, end, track_id)
        graphic = Graphic(kind="motion_overlay", text="", x=0, y=0, width=project.width, height=project.height,
                          overlay=deepcopy(plan))
        source = Source(new_id(), "", name[:120], "Graphic", duration_ms, True, False, project.width,
                        project.height, graphic=graphic)
        project.sources.append(source)
        clip = Clip(new_id(), source.id, track.id, start_ms, 0, duration_ms)
        clip.label = name[:80]
        project.clips.append(clip)
        return {"clip_id": clip.id, "track_id": track.id, "source_id": source.id}

    placed = self._change(change)
    if preset in _batch_presets.UI_PRESETS:
        _batch_presets.after_place(self, preset, words, heading)  # The name tag also goes into the library.
    return {**placed, "preset": preset, "look": chosen.key, "layers": len(plan["layers"]),
            "asset": asset["id"] if asset else "", "seconds": round(duration_ms / 1000, 3)}


METHODS = {"insert_motion_overlay": insert_motion_overlay}


def attach(editor_class) -> None:
    """Give the Editor graphic.insert_motion_overlay (the asset library: motion_assets.library_of)."""
    import motion_assets
    motion_assets.attach(editor_class)
    _batch_presets.attach(editor_class)  # layout.speaker (the speaker layouts of the training batch)
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


# ----------------------------------------------------------------------------- export: one plan, one pipe
def is_overlay(source) -> bool:
    return (getattr(source, "media_type", "") == "Graphic" and getattr(source, "graphic", None) is not None
            and source.graphic.kind == "motion_overlay")


def pipe_clips(project) -> list:
    """The motion overlay clips Export pipes (docs/OVERLAY.md 6.2): enabled, not grouped, no effects, speed or
    blend mode, a plan of the sequence's size. [] in a sequence with groups, track mattes or motion blur (those
    draw every overlay through the raster path, which composites like any graphic)."""
    if (getattr(project, "motion_blur_samples", 1) > 1 or any(clip.is_group for clip in project.clips)
            or any(getattr(track, "matte_mode", "") for track in project.tracks)):
        return []
    found = []
    for clip in project.clips:
        if not getattr(clip, "enabled", True) or clip.parent_id or clip.effects or clip.speed != 1.0:
            continue
        if getattr(clip, "blend_mode", "normal") != "normal":
            continue
        source = project.source(clip.source_id)
        plan = source.graphic.overlay if is_overlay(source) else None
        if plan and plan.get("width") == project.width and plan.get("height") == project.height:
            found.append(clip)
    return found


def merged_plan(project, clips) -> dict:
    """ONE plan for ``clips`` on the timeline's clock: each clip's layers shifted by its start (and its In point),
    shown only inside the clip, in the tracks' order (lower tracks first)."""
    order = {track.id: index for index, track in enumerate(project.tracks)}
    rate = Fraction(project.frame_rate)
    layers = []
    for clip in sorted(clips, key=lambda item: (order[item.track_id], item.start_ms, item.id)):
        plan = project.source(clip.source_id).graphic.overlay
        offset = clip.start_ms - clip.in_ms
        for number, original in enumerate(plan["layers"]):
            layer = deepcopy(original)
            layer["id"] = f"{clip.id}:{number}:{original.get('id', '')}"[:200]
            start = int(original.get("start_ms", 0)) + offset
            skip = int(original.get("skip_ms", 0) or 0)
            if start < 0:
                skip, start = skip - start, 0
            low, high = clip.start_ms, clip.end_ms
            if original.get("window"):
                low, high = max(low, original["window"][0] + offset), min(high, original["window"][1] + offset)
            if high <= low or skip >= int(original["duration_ms"]):
                continue
            layer.update(start_ms=start, window=[low, high])
            if skip:
                layer["skip_ms"] = skip
            layers.append(layer)
    duration = max([clip.end_ms for clip in clips] + [1])
    return {"width": project.width, "height": project.height, "fps": [rate.numerator, rate.denominator],
            "duration_ms": duration, "layers": layers}


def clip_frames(project, clip) -> range:
    """The sequence frames a clip shows (as media_engine._visible_picture counts them)."""
    rate = Fraction(project.frame_rate)
    return range(math.ceil(clip.start_ms * rate / 1000), math.ceil(clip.end_ms * rate / 1000))


def frame_runs(project, clips, window) -> list[tuple[int, int]]:
    """[(first, stop)] sequence frames to send for the render ``window`` (first, stop): the frames inside the
    clips, each run with one more frame after it (nothing is drawn there, so the held frame of the gap that
    follows is empty)."""
    first, stop = window
    wanted = set()
    for clip in clips:
        frames = clip_frames(project, clip)
        wanted.update(range(max(first, frames.start), min(stop, frames.stop)))
    runs = []
    for frame in sorted(wanted):
        if runs and frame == runs[-1][1]:
            runs[-1][1] += 1
        else:
            runs.append([frame, frame + 1])
    return [(low, min(stop, high + 1)) for low, high in runs]


def pts_expression(runs) -> str:
    """setpts: the stream's n-th frame at its sequence frame (in frames): N plus each run's jump over the gap."""
    terms, position, shift = [], 0, 0
    for low, high in runs:
        jump = low - position - shift
        if jump:
            terms.append(f"{jump}" if position == 0 else f"gte(N\\,{position})*{jump}")
        shift += jump
        position += high - low
    return "+".join(["N", *terms])


class ExportOverlay:
    """The motion overlays of one render (or one render part): the graph's hook (media_engine._build_graph's
    ``motion_overlay``) and the feed that pipes the frames into FFmpeg's standard input."""

    def __init__(self, project, clips, window, render_size, *, workers=None):
        import overlay_renderer
        self.runs = frame_runs(project, clips, window)
        self.indices = [frame for low, high in self.runs for frame in range(low, high)]
        self.plan = overlay_renderer.compile_plan(merged_plan(project, clips))  # Text shaped here (Qt's thread).
        self.plan = drawn_at(self.plan, render_size)  # EXPORTFAST: drawn at the export's size (decision 66 a).
        self.workers = workers
        self.pixel_format = PIPE_PIXEL_FORMAT
        top = max(clips, key=lambda clip: [track.id for track in project.tracks].index(clip.track_id))
        rate = Fraction(project.frame_rate)
        clock = math.lcm(rate.numerator, 1000)
        num, den = self.plan["fps"]
        width, height = self.plan["width"], self.plan["height"]
        fit = "" if tuple(render_size) == (width, height) else f",scale={render_size[0]}:{render_size[1]}"
        self.hook = {
            "arguments": ["-thread_queue_size", "64", "-f", "rawvideo", "-pix_fmt", self.pixel_format,
                          "-s", f"{width}x{height}", "-framerate", f"{num}/{den}", "-i", "pipe:0"],
            "chain": f"setpts={pts_expression(self.runs)},settb=1/{clock}{fit}",
            "track_id": top.track_id,
            "start_ms": min(clip.start_ms for clip in clips), "end_ms": max(clip.end_ms for clip in clips),
        }

    @property
    def empty(self) -> bool:
        return not self.indices

    def feed(self, cancel_event=None) -> OverlayFeed:
        return OverlayFeed(self.plan, self.indices, workers=self.workers, cancel_event=cancel_event,
                           pixel_format=self.pixel_format)


def export_overlay(project, window, render_size, *, workers=None):
    """(ExportOverlay or None, clip ids it pipes) for a render of ``window`` (sequence frames first, stop)."""
    clips = [clip for clip in pipe_clips(project) if not project.track(clip.track_id).hidden]
    every = {clip.id for clip in pipe_clips(project)}
    if not clips:
        return None, every
    overlay = ExportOverlays(project, clips, window, render_size, workers=workers)  # One stream per track.
    return (None if overlay.empty else overlay), every


def without_piped(project, clip_ids):
    """A shallow copy of ``project`` whose piped overlay clips are disabled (kept for the timeline's length;
    the graph draws them from the pipe instead)."""
    from copy import copy
    from dataclasses import replace
    if not clip_ids:
        return project
    snapshot = copy(project)
    snapshot.clips = [replace(clip, enabled=False) if clip.id in clip_ids else clip for clip in project.clips]
    return snapshot


def graph_picture(hook: dict, input_index: int, track_order: dict):
    """(graph line, picture entry, stand-in clip) of the overlay stream for media_engine._build_graph."""
    label = hook.get("label", PIPE_LABEL)  # Each overlay track's stream has its own (ExportOverlays).
    line = f"[{input_index}:v:0]{hook['chain']}[{label}]"
    entry = (track_order[hook["track_id"]], hook["start_ms"], label, hook["start_ms"], hook["end_ms"])
    stand_in = SimpleNamespace(id=label, track_id=hook["track_id"], parent_id="", effects=[],
                               start_ms=hook["start_ms"], effect_offset_ms=0, blend_mode="normal")
    return line, entry, stand_in


class OverlayFeed:
    """Writes the overlay's frames into a running FFmpeg's standard input on a thread. ``error`` holds what went
    wrong (the render must then fail: FFmpeg would otherwise finish without the overlay)."""

    def __init__(self, plan, indices, *, workers=None, cancel_event=None, pixel_format="rgba"):
        self.plan, self.indices, self.workers = plan, list(indices), workers
        self.pixel_format = pixel_format
        self.cancel_event = cancel_event
        self.stopped = threading.Event()
        self.error: str = ""
        self.report: dict = {}
        self.thread: threading.Thread | None = None

    def is_set(self) -> bool:  # The stream's cancel: the render's cancel, or stop().
        return self.stopped.is_set() or (self.cancel_event is not None and self.cancel_event.is_set())

    def start(self, stream) -> None:
        def run():
            import overlay_renderer

            def sink(_index, view):
                try:
                    stream.write(view)
                except (BrokenPipeError, OSError, ValueError):
                    return False  # FFmpeg stopped reading (it ended, failed or was stopped): seen by the caller.
                return True
            try:
                self.report = overlay_renderer.stream_frames(self.plan, sink, workers=self.workers, cancel=self,
                                                             time_limit_s=None, indices=self.indices,
                                                             pixel_format=self.pixel_format)
            except overlay_renderer.OverlayCancelled:
                pass
            except Exception as error:  # noqa: BLE001 - reported by the render in plain words
                self.error = f"The motion overlay could not be drawn: {error}"
            finally:
                try:
                    stream.close()
                except (OSError, ValueError):
                    pass
        self.thread = threading.Thread(target=run, name="cutroom-motion-overlay", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.stopped.set()
        if self.thread is not None:
            self.thread.join(timeout=30)


# ------------------------------------------------- export: each track at its place, drawn at the export's size
# EXPORTFAST, 16 Nov 2026 (the coordinator's items 1 and 3; helper PRESETS found the first):
# - Every motion overlay track is its own stream, composited at ITS place in the track order: before, all of them
#   were drawn at the highest overlay track's place, so a stage on a low overlay track could cover the captions
#   above it. The first stream comes on FFmpeg's standard input, every other one on a named pipe of its own.
# - The plan is drawn at the export's size (decision 66 a: animated graphics drawn at the export size): before,
#   every frame was drawn at the sequence's size (2160 x 4096 for the owner's 4K clips), piped at 35 MB a frame
#   and shrunk by FFmpeg. Only for a uniform size change (the same factor across and down); the glow's radius is
#   left as it is (ThorVG scales a scene's effect with its transform: measured closer to the shrunk picture).
DRAW_AT_EXPORT_SIZE = True  # Tests turn it off to draw at the sequence's size and shrink, as before.
TRACK_STREAMS = True        # Tests turn it off to draw every overlay track in one stream at the highest one's place.
_PIPE_OUTBOUND = 0x00000002  # PIPE_ACCESS_OUTBOUND (CreateNamedPipe; not in _winapi's names)
_PIPE_CONNECTED = 535        # ERROR_PIPE_CONNECTED: FFmpeg opened the pipe before it was waited for.


def drawn_at(compiled: dict, render_size) -> dict:
    """A compiled plan drawn at ``render_size`` (w, h): the canvas that size, each layer's place and scale times the
    factor (the very picture, drawn at the smaller size). The plan itself when the size is the same or does not
    change by one factor across and down (FFmpeg then shrinks it as before)."""
    width, height = compiled["width"], compiled["height"]
    target_w, target_h = int(render_size[0]), int(render_size[1])
    if (not DRAW_AT_EXPORT_SIZE or (target_w, target_h) == (width, height)
            or Fraction(target_w, width) != Fraction(target_h, height)):
        return compiled
    factor = target_w / width
    plan = dict(compiled, width=target_w, height=target_h)
    layers = []
    for original in compiled["layers"]:
        layer = dict(original)
        props = dict(layer.get("transform", {}))
        anchor_x, anchor_y = layer["anchor"]
        for name, default in (("x", anchor_x), ("y", anchor_y), ("scale", 1.0)):
            keys = props.get(name) or [(0, default, "hold", None)]
            props[name] = [(key[0], key[1] * factor, *key[2:]) for key in keys]
        layer["transform"] = props
        layers.append(layer)
    plan["layers"] = layers
    return plan


class _OverlayPipe:
    """A Windows named pipe one overlay stream is written into (FFmpeg opens it as an input file)."""

    def __init__(self):
        import _winapi
        from uuid import uuid4
        self.name = rf"\\.\pipe\cutroom-overlay-{uuid4().hex}"
        self.handle = _winapi.CreateNamedPipe(self.name, _PIPE_OUTBOUND, 0, 1, 1 << 20, 1 << 20, 0, _winapi.NULL)
        self.lock = threading.Lock()
        self.state = "new"  # new -> waiting -> open | closed

    def connect(self):
        """Wait for FFmpeg to open the pipe; its stream to write into, or None when released meanwhile."""
        import _winapi
        import msvcrt
        import os
        with self.lock:
            if self.state != "new":
                return None
            self.state = "waiting"
        try:
            _winapi.ConnectNamedPipe(self.handle, False)
        except OSError as error:
            if getattr(error, "winerror", None) != _PIPE_CONNECTED:
                self.close()
                raise
        with self.lock:
            if self.state == "closed":
                _winapi.CloseHandle(self.handle)
                return None
            self.state = "open"
        return os.fdopen(msvcrt.open_osfhandle(self.handle, 0), "wb", buffering=0)

    def close(self) -> None:
        """Release a pipe nobody writes into (the render failed or was cancelled first): a waiting connect is
        woken by a client that opens and closes it."""
        import _winapi
        with self.lock:
            state, self.state = self.state, ("open" if self.state == "open" else "closed")
        if state == "new":
            _winapi.CloseHandle(self.handle)
        elif state == "waiting":
            try:
                client = _winapi.CreateFile(self.name, _winapi.GENERIC_READ, 0, _winapi.NULL,
                                            _winapi.OPEN_EXISTING, 0, _winapi.NULL)
                _winapi.CloseHandle(client)
            except OSError:
                pass


class _TrackFeeds:
    """The feeds of every overlay track's stream behind OverlayFeed's interface (start, error, stop)."""

    def __init__(self, feeds, pipes):
        self.feeds, self.pipes = feeds, pipes
        self.threads: list[threading.Thread] = []
        self._error = ""

    @property
    def error(self) -> str:
        return self._error or next((feed.error for feed in self.feeds if feed.error), "")

    def start(self, stream) -> None:
        self.feeds[0].start(stream)
        for feed, pipe in zip(self.feeds[1:], self.pipes[1:]):
            def run(feed=feed, pipe=pipe):
                try:
                    opened = pipe.connect()
                except OSError as error:
                    self._error = f"The motion overlay could not be sent: {error}"
                    return
                if opened is not None:
                    feed.start(opened)
            thread = threading.Thread(target=run, name="cutroom-motion-overlay-pipe", daemon=True)
            thread.start()
            self.threads.append(thread)

    def stop(self) -> None:
        for pipe in self.pipes[1:]:
            pipe.close()
        for thread in self.threads:
            thread.join(timeout=10)
        for feed in self.feeds:
            feed.stop()


class ExportOverlays:
    """The motion overlays of one render (or one render part), one stream per overlay track (ExportOverlay each):
    ``hook`` for media_engine._build_graph (one hook, or a list), ``feed`` for its FFmpeg run, ``empty``."""

    def __init__(self, project, clips, window, render_size, *, workers=None):
        import os
        from overlay_renderer import physical_cores
        order = [track.id for track in project.tracks]
        tracks = sorted({clip.track_id for clip in clips}, key=order.index)
        if not TRACK_STREAMS or os.name != "nt" or len(tracks) == 1:
            groups = [clips]
        else:
            groups = [[clip for clip in clips if clip.track_id == track] for track in tracks]
        each = workers if len(groups) == 1 else max(1, (workers or physical_cores()) // len(groups))
        self.parts = [part for part in (ExportOverlay(project, group, window, render_size, workers=each)
                                        for group in groups) if not part.empty]
        self.pipes: list = [None]
        hooks = []
        for number, part in enumerate(self.parts):
            hook = dict(part.hook)
            if number:
                pipe = _OverlayPipe()
                self.pipes.append(pipe)
                hook["arguments"] = [pipe.name if value == "pipe:0" else value for value in hook["arguments"]]
                hook["label"] = f"{PIPE_LABEL}{number}"
            hooks.append(hook)
        self.hook = hooks[0] if len(hooks) == 1 else hooks
        self.plan = self.parts[0].plan if self.parts else None

    @property
    def empty(self) -> bool:
        return not self.parts

    def feed(self, cancel_event=None):
        feeds = [part.feed(cancel_event) for part in self.parts]
        return feeds[0] if len(feeds) == 1 else _TrackFeeds(feeds, self.pipes)

    def close(self) -> None:
        """Release named pipes of a render that never ran."""
        for pipe in self.pipes[1:]:
            pipe.close()


# ----------------------------------------------------------------------------- credits
def overlay_files(project) -> list[str]:
    """The asset files (Lottie, icons, pictures) the project's motion overlays draw."""
    files = []
    for source in getattr(project, "sources", []):
        if is_overlay(source):
            for layer in (source.graphic.overlay or {}).get("layers", []):
                path = str(layer.get("file", "") or "")
                if path and path not in files:
                    files.append(path)
    return files


def credit_lines(project, folder=None) -> list[str]:
    """The credit lines of the motion assets the project uses - its media files and its motion overlays' files -
    for Publishing's description (motion_assets.credit_lines); [] when the data folder is unknown."""
    import motion_assets
    lines = motion_assets.credit_lines(project, folder)
    root = Path(folder) if folder is not None else motion_assets.data_dir()
    if root is None:
        return lines
    for line in motion_assets.MotionAssets(root, http=motion_assets.OfflineHttp()).credit_lines(overlay_files(project)):
        if line not in lines:
            lines.append(line)
    return lines


# ------------------------------------------------- the animation library (OWNER_REQUESTS 117; anim_library.py)
# Its presets join this command here, in this one block: the three names below are wrapped so a library preset is
# checked and planned by anim_library, and every other preset goes on exactly as before.
import anim_library as _anim_library  # noqa: E402 - it imports motion_presets, which imports this module lazily

PRESETS.update(_anim_library.PRESETS)
_BEFORE_ANIM = {"build_plan": build_plan, "_batch_options": _batch_options, "_ui_values": _ui_values}


def build_plan(preset: str, width: int, height: int, fps, duration_ms: int, **options) -> dict:  # noqa: F811
    if preset not in _anim_library.PRESETS:
        return legible(_BEFORE_ANIM["build_plan"](preset, width, height, fps, duration_ms, **options))
    try:
        return legible(_anim_library.plan(preset, width, height, fps, duration_ms, **options))
    except _batch_presets.PresetError as error:
        raise MotionOverlayError(str(error)) from None


# Light words on light clothes (the first proof run, 1 Dec 2026: the review removed a thin white serif keyword and a
# white "BUT" because they melted into his white turban and kurta). Every light text gets a soft dark shade under
# it - a blurred dark copy of the same words, the way editors make white titles read on any footage. On a dark card
# the shade cannot be seen; on a light picture it carries the words.
SHADE_LIGHTNESS = 0.55    # Text lighter than this (relative luminance) gets the shade.
SHADE_OPACITY = 0.9       # The shade's strength (times the words' own opacity).
SHADE_BLUR = 0.16         # Its softness, as a share of the font size.


def _lightness(colour) -> float | None:
    """Relative luminance of a "#rgb" / "#rrggbb(aa)" colour, or the average of a gradient's stops; None when not
    known."""
    if isinstance(colour, dict):
        values = [_lightness(stop[1]) for stop in colour.get("stops") or []
                  if isinstance(stop, (list, tuple)) and len(stop) > 1]
        values = [value for value in values if value is not None]
        return sum(values) / len(values) if values else None
    if not isinstance(colour, str) or not colour.startswith("#") or len(colour) not in (4, 7, 9):
        return None
    try:
        text = colour[1:]
        if len(text) == 3:
            text = "".join(ch * 2 for ch in text)
        channels = [int(text[index:index + 2], 16) / 255 for index in (0, 2, 4)]
    except ValueError:
        return None
    linear = [value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _faded(value, share: float):
    if isinstance(value, (int, float)):
        return round(float(value) * share, 4)
    if isinstance(value, list):
        return [{**key, "v": round(float(key.get("v", 1.0)) * share, 4)} if isinstance(key, dict) else key
                for key in value]
    return share


def legible(plan: dict) -> dict:
    """``plan`` with a soft dark shade drawn under each light text layer (see SHADE_*); a plan that already has a
    shade is returned as it is."""
    layers = plan.get("layers") if isinstance(plan, dict) else None
    if not isinstance(layers, list) or any(str(layer.get("id", "")).endswith("-shade") for layer in layers
                                           if isinstance(layer, dict)):
        return plan
    out = []
    for layer in layers:
        light = (_lightness(layer.get("fill")) if isinstance(layer, dict) and layer.get("kind") == "text"
                 and not layer.get("blur") else None)  # A blurred copy is itself a soft glow: no shade under it.
        if light is not None and light >= SHADE_LIGHTNESS:
            shade = {key: value for key, value in layer.items() if key not in ("glow", "id")}
            shade["id"] = f"{layer.get('id', 'text')}-shade"
            shade["fill"] = "#000000"
            if isinstance(shade.get("stroke"), dict):
                shade["stroke"] = {**shade["stroke"], "color": "#000000"}
            size = float(layer.get("font_size") or 40)
            shade["blur"] = round(min(100.0, max(1.5, SHADE_BLUR * size)), 1)
            transform = dict(layer.get("transform") or {})
            transform["opacity"] = _faded(transform.get("opacity", 1.0), SHADE_OPACITY)
            shade["transform"] = transform
            out.append(shade)
        out.append(layer)
    return {**plan, "layers": out}


def _batch_options(preset: str, words: str, items, title, image, image_ms, mode):  # noqa: F811
    if preset not in _anim_library.PRESETS:
        return _BEFORE_ANIM["_batch_options"](preset, words, items, title, image, image_ms, mode)
    try:
        return _anim_library.options(preset, words, items, str(title or "").strip(), image, image_ms, mode)
    except _batch_presets.PresetError as error:
        raise MotionOverlayError(str(error)) from None


def _ui_values(editor, preset: str, asset_id: str, asset_ids, value, blur, mode: str = "") -> dict:  # noqa: F811
    if preset not in _anim_library.PRESETS:
        return _BEFORE_ANIM["_ui_values"](editor, preset, asset_id, asset_ids, value, blur, mode)
    try:
        return _anim_library.values(editor, preset, asset_ids, value, blur)
    except _batch_presets.PresetError as error:
        raise MotionOverlayError(str(error)) from None


__all__ = ["ExportOverlay", "MotionOverlayError", "OverlayFeed", "PRESETS", "TRACK_NAME", "attach", "build_plan",
           "clip_frames", "credit_lines", "export_overlay", "frame_runs", "graph_picture", "insert_motion_overlay",
           "is_overlay", "merged_plan", "overlay_files", "pipe_clips", "pts_expression", "without_piped"]
