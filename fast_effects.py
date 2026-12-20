"""Live-playback stand-ins for the exact per-pixel effects.

The exact renderer evaluates Basic Color, Crop, Transform and Fade with ``geq``
expressions (bit-exact, but 3-7 frames per second at 540p). Live playback needs
real time, so while ``media_engine.fast_effects()`` is active these native
filter chains are used instead. Paused frames, prepared previews and exports
never enter that context, so their pictures and cache identities are unchanged.

Measured against the exact graph on a 960x540 test pattern (scratch prototype,
5 Nov 2026, composited over grey as the viewer shows it):
  color      max 1/255 (8/255 only at +2 stops with contrast 2.5), 15-18x faster
  crop       identical
  transform  identical for translation; scaled/rotated edges anti-aliased
             (differences confined to edge pixels), 10-25x faster
  fade       same linear curve evaluated by FFmpeg's fade filter per frame
Animated transforms (the exact inverse map runs at 0.7-1 fps at 540p; 5 Nov
2026 benchmark, 240 frames): keyframed geometry becomes one perspective warp
per frame (60 fps with the alpha ring that keeps the outside empty) and
keyframed opacity a colorchannelmixer whose alpha gain sendcmd re-evaluates on
every frame (380 fps). sendcmd splits its command text on commas, so the
opacity curve is written as comma-free ramps (cubic easing sampled into
linear pieces); perspective has no time variable and counts input frames
from 1, so its clock is (in-1) x the frame period. Adjacent keyed Transforms (a talk piece's punch-ins) are
ONE warp of their combined map when that gives the same picture (transform_runs; 20 Nov 2026: six punch-ins
were twelve full-frame warps per piece and the export ran out of memory).
Anything else (masks, keys, wheels, curves...) keeps its exact filters.
"""

import math

from easing import progress as easing_progress
from effects import EFFECT_SPECS

LUMA = (0.2126, 0.7152, 0.0722)
GEOMETRY = ("x", "y", "scale", "rotation", "anchor_x", "anchor_y")
POP_SCALE_FLAGS = "bilinear"  # The resize of a scale pop (sprite_layers.pop_index).
CUBIC_PIECES = 16  # linear ramps standing in for one cubic-eased segment (max error ~0.3 % of its span)


def _literal(value: float) -> str:
    return repr(float(value))


def ramp_expression(keys, clock: str, literal=_literal) -> str:
    """The keyframe curve as comma-free arithmetic on ``clock`` (milliseconds).

    value = v0 + sum over segments of delta x f(unit), unit clipped to 0..1 as
    (abs(u) - abs(u-1) + 1) / 2; f is u (linear), u*u*(3-2u) (ease in/out) or
    floor(u) (hold, the jump at the segment end). A cubic segment is sampled
    into CUBIC_PIECES linear ramps. The sum telescopes: before the first key
    the value is v0, after the last it is the last value."""
    keys = sorted(keys, key=lambda key: key.time_ms)
    if not keys:
        raise ValueError("A ramp needs at least one keyframe.")
    pieces = []  # (start_ms, duration_ms, delta, shape)
    for left, right in zip(keys, keys[1:]):
        duration = max(1, right.time_ms - left.time_ms)
        delta = right.value - left.value
        if delta == 0:
            continue
        if left.interpolation == "cubic" and not (left.curve[0] == left.curve[1] and left.curve[2] == left.curve[3]):
            previous = 0.0
            for piece in range(1, CUBIC_PIECES + 1):
                fraction = easing_progress(piece / CUBIC_PIECES, left.curve)
                start = left.time_ms + duration * (piece - 1) / CUBIC_PIECES
                pieces.append((start, duration / CUBIC_PIECES, delta * (fraction - previous), "linear"))
                previous = fraction
        else:
            pieces.append((left.time_ms, duration, delta, left.interpolation))
    terms = [literal(keys[0].value)]
    for start, duration, delta, shape in pieces:
        u = f"(({clock})-({literal(start)}))/{literal(duration)}"
        unit = f"((abs({u})-abs({u}-1)+1)/2)"
        if shape == "hold":
            unit = f"floor({unit})"
        elif shape == "ease_in_out":
            unit = f"({unit}*{unit}*(3-2*{unit}))"
        terms.append(f"({literal(delta)})*{unit}")
    return "+".join(terms)


def fast_filters(effect, values, clip, project, width: int, height: int, label: str, region=None,
                 frame_base: int = 0):
    """Native filters for ``effect`` or None to keep the exact filters. ``region`` (x, y, w, h): the picture is
    only that box of the width x height canvas (sprite_layers.py); only Transform reads it. ``frame_base``:
    the clip-local frames before the chain's first frame (a still placed at a render window), for the warp's
    frame counter."""
    kind = effect.kind
    ratio = width / project.width
    offset = getattr(clip, "effect_offset_ms", 0)
    if kind == "color":
        return color_filters(values)
    if kind == "crop":
        return crop_filters(values, width, height, label)
    if kind == "transform":
        return transform_filters(effect, values, clip, project, width, height, label, region, frame_base)
    if kind == "fade":
        return fade_filters(values, clip)
    if kind == "mask":
        return mask_filters(effect, values, offset, project, width, height, label)
    if kind == "chroma_key":
        return chroma_key_filters(values, label)
    if kind == "luma_key":
        return luma_key_filters(values, label)
    if kind == "vignette":
        return vignette_filters(values, width, height, label)
    if kind == "grain":
        return grain_filters(values)
    if kind == "drop_shadow":
        return drop_shadow_filters(values, ratio, width, height, label)
    if kind == "shake":
        return shake_filters(values, offset, project, ratio, width, height, label)
    if kind == "lens":
        return lens_filters(values, width, height, label)
    if kind == "stylize":
        return stylize_filters(effect, values, offset, label)
    if kind == "denoise":
        return denoise_filters(values, label)
    if kind == "spotlight":
        return spotlight_filters(effect, values, offset, project, width, height, label)
    return None


def spotlight_filters(effect, values, offset: int, project, width: int, height: int, label: str) -> list[str]:
    """The exact brightness factor on ONE plane (static: once at half resolution;
    animated: per frame at quarter resolution, geq reads T), scaled up and multiplied
    into RGB with blend; alpha is the layer's own."""
    from media_engine import spotlight_factor
    animated = any(effect.keyframes.values())
    divisor = 4 if animated else 2
    plane_w, plane_h = max(2, width // divisor), max(2, height // divisor)
    prefix, factor = spotlight_factor(effect, values, offset, plane_w / project.width, plane_w, plane_h)
    once = "" if animated else "trim=end_frame=1,"
    return [f"split[{label}a][{label}b];[{label}b]{once}scale={plane_w}:{plane_h}:flags=bilinear,"
            f"geq=r='{prefix}255*({factor})':g='{prefix}255*({factor})':b='{prefix}255*({factor})':a=255,"
            f"scale={width}:{height}:flags=bilinear[{label}f];"
            f"[{label}a][{label}f]blend=c0_mode=multiply:c1_mode=multiply:c2_mode=multiply:c3_mode=normal"]


def denoise_filters(values, label: str) -> list[str]:
    """The bilateral filter (42 fps at 540p) stands in for the exact non-local
    means (2.7 fps). Calibrated on a uniformly noisy test pattern (5 Nov 2026):
    noise rms 6.35 -> nlmeans amount 3: 4.29, bilateral sigmaR 0.1: 4.22 (hqdn3d's
    spatial pass only reached 5.6). The spatial radius grows with the amount;
    alpha is left alone (planes=7)."""
    amount = float(values["amount"])
    if amount == 0:
        return []
    return [f"bilateral=sigmaS={_literal(1 + amount * 2 / 3)}:sigmaR=0.1:planes=7"]


def _plane_product(label: str, picture: str, coverage: str) -> str:
    """Multiply the picture's alpha by a coverage plane (0..255) and merge it back."""
    return (f"[{label}b]alphaextract[{label}A];{coverage}[{label}C];"
            f"[{label}A][{label}C]blend=all_mode=multiply[{label}P];[{picture}][{label}P]alphamerge")


def _animated_mask(effect) -> bool:
    members = getattr(effect, "members", None) or (effect,)
    return any(any(member.keyframes.values()) for member in members)


def mask_filters(effect, values, offset: int, project, width: int, height: int, label: str) -> list[str]:
    """The exact coverage expression evaluated on ONE plane instead of four
    and multiplied into the alpha. A static mask is evaluated ONCE at full
    resolution (trim keeps the first carrier frame; blend repeats it for every
    picture frame), so it costs nothing per frame and keeps its exact edges.
    An animated mask is evaluated per frame (geq reads T, so the clock is
    kept) at quarter resolution, scaled up bilinearly: feathered edges are
    unchanged, hard edges soften by a couple of pixels."""
    from media_engine import mask_coverage_expression
    if _animated_mask(effect):
        plane_w, plane_h = max(2, width // 4), max(2, height // 4)
        prefix, coverage = mask_coverage_expression(effect, values, offset, plane_w / project.width, plane_w, plane_h)
        plane = (f"[{label}c]alphaextract,scale={plane_w}:{plane_h}:flags=bilinear,geq=lum='{prefix}255*({coverage})',"
                 f"scale={width}:{height}:flags=bilinear")
    else:
        prefix, coverage = mask_coverage_expression(effect, values, offset, width / project.width, width, height)
        plane = f"[{label}c]alphaextract,trim=end_frame=1,geq=lum='{prefix}255*({coverage})'"
    return [f"split=3[{label}a][{label}b][{label}c];" + _plane_product(label, f"{label}a", plane)]


def chroma_key_filters(values, label: str) -> list[str]:
    """FFmpeg's colorkey computes the same matte as the exact expression
    (RGB distance below similarity, ramp over softness) but replaces alpha, so
    its matte is multiplied into the layer's own alpha; despill as exact."""
    key = {"green": "0x00FF00", "blue": "0x0000FF"}[values["screen"]]
    matte = (f"[{label}c]colorkey={key}:{_literal(float(values['similarity']))}:{_literal(float(values['softness']))},"
             f"format=gbrap,alphaextract")
    filters = [f"split=3[{label}a][{label}b][{label}c];" + _plane_product(label, f"{label}a", matte)]
    if float(values["spill"]) > 0:
        filters.append(f"despill=type={values['screen']}:mix={_literal(float(values['spill']))}:alpha=0")
        filters.append("format=gbrap")
    return filters


def luma_key_filters(values, label: str) -> list[str]:
    """Rec.709 luma into one plane (channel mixer, exact coefficients), the
    key ramp as a lookup table, multiplied into the alpha."""
    threshold, softness = float(values["threshold"]), float(values["softness"])
    signed = f"(val/255-{_literal(threshold)})" if values["key_out"] == "dark" else f"({_literal(threshold)}-val/255)"
    ramp = f"clip({signed}/{_literal(softness)},0,1)*255" if softness > 0 else f"gt({signed},0)*255"
    matte = (f"[{label}c]colorchannelmixer=rr={LUMA[0]}:rg={LUMA[1]}:rb={LUMA[2]}:gr=0:gg=0:gb=0:br=0:bg=0:bb=0,"
             f"extractplanes=r,lut=y='{ramp}'")
    return [f"split=3[{label}a][{label}b][{label}c];" + _plane_product(label, f"{label}a", matte)]


def vignette_filters(values, width: int, height: int, label: str) -> list[str]:
    """The exact darkening factor evaluated ONCE at quarter resolution (it is a
    smooth, static function of the canvas fraction; trim keeps one carrier
    frame and blend repeats it), scaled up and multiplied into RGB; alpha is
    the layer's own (blend's normal mode keeps the top input)."""
    amount = float(values["amount"])
    if amount == 0:
        return []
    quarter_w, quarter_h = max(2, width // 4), max(2, height // 4)
    distance = "hypot((X-W/2)/(W/2),(Y-H/2)/(H/2))/sqrt(2)"
    ramp = f"clip(({distance}-{_literal(float(values['size']))})/{_literal(float(values['softness']))},0,1)"
    factor = f"255*(1-{_literal(amount)}*{ramp}*{ramp}*(3-2*{ramp}))"
    return [f"split[{label}a][{label}b];[{label}b]trim=end_frame=1,scale={quarter_w}:{quarter_h}:flags=bilinear,"
            f"geq=r='{factor}':g='{factor}':b='{factor}':a=255,scale={width}:{height}:flags=bilinear[{label}f];"
            f"[{label}a][{label}f]blend=c0_mode=multiply:c1_mode=multiply:c2_mode=multiply:c3_mode=normal"]


def grain_filters(values) -> list[str]:
    """FFmpeg's noise filter: uniform temporal noise of the same amplitude as
    the exact hash grain (+-amount x 255 per channel, strength capped at 100).
    The pattern differs frame by frame, as grain does."""
    amount = float(values["amount"])
    if amount == 0:
        return []
    strength = min(100, round(amount * 510))
    return [":".join(f"c{plane}s={strength}:c{plane}f=t+u" for plane in range(3)).join(("noise=", ""))]


def drop_shadow_filters(values, ratio: float, width: int, height: int, label: str) -> list[str]:
    """A black copy with scaled alpha, shifted by crop + pad (whole pixels),
    blurred on its alpha and composited under the layer, as the exact path."""
    opacity = float(values["opacity"])
    if opacity == 0:
        return []
    angle = math.radians(float(values["angle"]))
    dx = round(float(values["distance"]) * ratio * math.cos(angle))
    dy = round(float(values["distance"]) * ratio * math.sin(angle))
    if abs(dx) >= width or abs(dy) >= height:
        return None
    shadow = f"colorchannelmixer=rr=0:gg=0:bb=0:aa={_literal(opacity)}"
    if dx or dy:
        shadow += (f",crop={width - abs(dx)}:{height - abs(dy)}:{max(0, -dx)}:{max(0, -dy)},"
                   f"pad={width}:{height}:{max(0, dx)}:{max(0, dy)}:color=black@0")
    sigma = float(values["blur"]) * ratio
    if sigma:
        shadow += f",gblur=sigma={_literal(sigma)}:planes=8"
    return [f"split[{label}a][{label}b];[{label}b]{shadow}[{label}s];[{label}s][{label}a]overlay=x=0:y=0:format=auto"]


def shake_filters(values, offset: int, project, ratio: float, width: int, height: int, label: str) -> list[str]:
    """The same smooth deterministic motion as the exact inverse map (sum of
    sines of the clip clock), as a perspective warp per frame: corners =
    centre + offset(t) + zoom x R(angle(t)) x (corner - centre)."""
    from media_engine import SHAKE_WAVES, SHAKE_WEIGHTS, _literal as exact_literal
    amount = float(values["amount"]) * ratio
    tilt = math.radians(float(values["tilt"]))
    if amount == 0 and tilt == 0:
        return []
    period = 1000 / float(project.frame_rate)
    seconds = f"(((in-1)*{exact_literal(period)}+({offset}))/1000)"
    phase = f"(2*PI*{exact_literal(float(values['frequency']))}*{seconds})"

    def noise(waves):
        return "(" + "+".join(f"{exact_literal(w)}*sin({phase}*{exact_literal(m)}+{exact_literal(p)})"
                              for w, (m, p) in zip(SHAKE_WEIGHTS, waves)) + ")"

    zoom = 1.0
    if values["edges"] == "zoom":
        shortest, longest = min(width, height), max(width, height)
        zoom = 1 + 2 * amount / shortest + 2 * math.sin(tilt) * longest / shortest
    move_x, move_y = f"{exact_literal(amount)}*{noise(SHAKE_WAVES[0])}", f"{exact_literal(amount)}*{noise(SHAKE_WAVES[1])}"
    angle = f"({exact_literal(tilt)}*{noise(SHAKE_WAVES[2])})" if tilt else "0"
    centre_x, centre_y = width / 2, height / 2
    parts = []
    for index, (corner_x, corner_y) in enumerate(((0, 0), (width, 0), (0, height), (width, height))):
        ux, uy = exact_literal(corner_x - centre_x), exact_literal(corner_y - centre_y)
        parts.append(f"x{index}='{exact_literal(centre_x)}+{move_x}+{exact_literal(zoom)}*(({ux})*cos({angle})-({uy})*sin({angle}))'")
        parts.append(f"y{index}='{exact_literal(centre_y)}+{move_y}+{exact_literal(zoom)}*(({ux})*sin({angle})+({uy})*cos({angle}))'")
    warp = "perspective=" + ":".join(parts) + ":sense=destination:interpolation=linear:eval=frame"
    if values["edges"] != "transparent":
        return [warp]  # Zoomed in: the quadrilateral covers the canvas, edges replicate as the exact sampling does.
    return [f"split[{label}c][{label}m];[{label}c]{warp}[{label}w];"
            f"[{label}m]crop=iw-2:ih-2:1:1,pad=iw+2:ih+2:1:1:color=black@0,alphaextract,{warp}[{label}ma];"
            f"[{label}w][{label}ma]alphamerge"]


def lens_filters(values, width: int, height: int, label: str) -> list[str]:
    """The exact radial inverse map as two 16-bit coordinate planes (evaluated
    ONCE at half resolution and scaled up; remap repeats its last map frames)
    feeding FFmpeg's remap filter."""
    from media_engine import _lens_zoom, _literal as exact_literal
    curvature, zoom = float(values["curvature"]), _lens_zoom(values)
    if curvature == 0 and zoom == 1:
        return []
    half_w, half_h = max(2, width // 2), max(2, height // 2)
    # Half-plane pixel (X, Y) stands for full-resolution (2X, 2Y).
    nx, ny = f"((2*X-{width / 2})/{width / 2})", f"((2*Y-{height / 2})/{height / 2})"
    factor = f"((1+{exact_literal(curvature)}*({nx}*{nx}+{ny}*{ny})/2)/{exact_literal(zoom)})"
    source_x = f"{width / 2}+(2*X-{width / 2})*{factor}"
    source_y = f"{height / 2}+(2*Y-{height / 2})*{factor}"
    if values["edges"] == "transparent":
        outside = f"(lt({source_x},0)+gt({source_x},{width - 1})+lt({source_y},0)+gt({source_y},{height - 1}))"
        source_x = f"if({outside},65535,{source_x})"  # Off the picture: remap fills transparent black.
        source_y = f"if({outside},65535,{source_y})"
    else:
        source_x = f"clip({source_x},0,{width - 1})"
        source_y = f"clip({source_y},0,{height - 1})"

    def plane(expression, name):
        return (f"[{label}{name}]alphaextract,trim=end_frame=1,scale={half_w}:{half_h}:flags=bilinear,format=gray16le,"
                f"geq=lum='round({expression})',scale={width}:{height}:flags=bilinear[{label}{name}m]")

    return [f"split=3[{label}a][{label}x][{label}y];{plane(source_x, 'x')};{plane(source_y, 'y')};"
            f"[{label}a][{label}xm][{label}ym]remap=fill=black@0"]


def stylize_filters(effect, values, offset: int, label: str) -> list[str] | None:
    """Only an animated amount needs a stand-in: the exact per-pixel blend
    expression becomes blend's native opacity re-set by sendcmd every frame."""
    if not effect.keyframes.get("amount"):
        return None  # The exact filters are already native.
    from media_engine import _stylize_look
    curve = ramp_expression(effect.keyframes["amount"], f"(T*1000+({offset}))")
    return [f"split[{label}o][{label}s];[{label}s]{_stylize_look(values)},"
            f"sendcmd=c='0-1000000000 [expr] blend@{label} all_opacity {curve}'[{label}st];"
            f"[{label}st][{label}o]blend@{label}=all_mode=normal:all_opacity=1"]


def color_filters(values) -> list[str] | None:
    """Exposure/temperature/contrast per channel in 16 bits with headroom, then
    the saturation mix (channel sums are exactly 1), then back to 8 bits."""
    if values == EFFECT_SPECS["color"]["defaults"]:
        return []
    gain = 2 ** values["exposure"]
    temperature, contrast, saturation = values["temperature"], values["contrast"], values["saturation"]
    gains = (gain * (1 + temperature * 0.25), gain, gain * (1 - temperature * 0.25))
    # Per-channel results range within +-gain*255*max(contrast,1): keep them as
    # (y + lift) * 257 / scale so negatives and overshoots survive until the mix.
    scale = max(16.0, 1.5 * max(gains) * max(1.0, contrast))
    lift = 255 * scale / 4
    tone = ":".join(
        f"{channel}='clip(({_literal(channel_gain * contrast)}*val/257+{_literal(channel_gain * 127.5 * (1 - contrast))}"
        f"+{_literal(lift)})*257/{_literal(scale)},0,65535)'"
        for channel, channel_gain in zip("rgb", gains))
    weights = [[(saturation if column == row else 0.0) + (1 - saturation) * LUMA[column] for column in range(3)]
               for row in range(3)]
    divisor = max(1, math.ceil(max(abs(weight) for row in weights for weight in row) / 2))  # mixer range is +-2
    mix = ":".join(f"{'rgb'[row]}{'rgb'[column]}={_literal(weights[row][column] / divisor)}"
                   for row in range(3) for column in range(3))
    restore = ":".join(f"{channel}='clip((val*{_literal(scale * divisor)}/257-{_literal(lift)})*257,0,65535)'"
                       for channel in "rgb")
    return ["format=gbrap16le", f"lutrgb={tone}", f"colorchannelmixer={mix}", f"lutrgb={restore}", "format=gbrap"]


def crop_filters(values, width: int, height: int, label: str) -> list[str] | None:
    """Alpha outside the kept rectangle becomes 0; colour is left untouched, as
    the exact expression does (pixel X kept iff X >= left and X < right)."""
    if not any(values.values()):
        return []
    left, right = math.ceil(values["left"] * width), math.ceil((1 - values["right"]) * width)
    top, bottom = math.ceil(values["top"] * height), math.ceil((1 - values["bottom"]) * height)
    if right <= left or bottom <= top:
        return None
    return [f"split[{label}a][{label}b];[{label}b]alphaextract,crop={right - left}:{bottom - top}:{left}:{top},"
            f"pad={width}:{height}:{left}:{top}:color=black[{label}c];[{label}a][{label}c]alphamerge"]


def transform_filters(effect, values, clip, project, width: int, height: int, label: str,
                      region=None, frame_base: int = 0) -> list[str] | None:
    """Static scale/rotate/move as scale + rotate + crop + pad (bilinear edges);
    animated geometry as a per-frame perspective warp; animated opacity as a
    sendcmd-driven alpha gain. Static opacity is a plain alpha gain. With ``region``
    (a sprite box, sprite_layers.py) the warp maps that box of the canvas; a still
    geometry chain needs the whole canvas (sprite_layers never asks for it)."""
    if not effect.keyframes and all(values[key] == default for key, default in EFFECT_SPECS["transform"]["defaults"].items()):
        return []
    offset = getattr(clip, "effect_offset_ms", 0)
    if any(effect.keyframes.get(name) for name in GEOMETRY):
        frames = math.ceil(clip.duration_ms * float(project.frame_rate) / 1000) + 2
        chain = animated_geometry_filters(effect, values, offset, project, width, height, label, region,
                                          frame_base, frame_count=frames)
    elif still_identity(values):
        # No move, scale 1, no turn: the anchor changes nothing (static_geometry_filters gives no filter either).
        chain = []
    elif region is not None:
        raise ValueError("A still Transform's geometry is built for the whole canvas, not a sprite box.")
    else:
        chain = static_geometry_filters(values, project, width, height)
        if chain is None:
            return None
    if effect.keyframes.get("opacity"):
        clock = f"(T*1000+({offset}))"
        curve = ramp_expression(effect.keyframes["opacity"], clock)
        chain.append(f"sendcmd=c='0-1000000000 [expr] colorchannelmixer@{label} aa {curve}'")
        chain.append(f"colorchannelmixer@{label}=aa=1")
    elif values["opacity"] != 1.0:
        chain.append(f"colorchannelmixer=aa={_literal(values['opacity'])}")
    return chain


def still_identity(values) -> bool:
    """True when a still Transform's geometry maps every point to itself: no move, scale 1, no turn (any anchor)."""
    return (float(values["x"]) == 0.0 and float(values["y"]) == 0.0 and float(values["scale"]) == 1.0
            and float(values["rotation"]) == 0.0)


IDENTITY_GATE = True  # Tests turn it off to build the old graph (the warp run on every frame).
IDENTITY_GATE_RANGES = 64  # More separate moving stretches than this keep the warp on every frame.
IDENTITY_VALUES = {"x": 0.0, "y": 0.0, "scale": 1.0, "rotation": 0.0}


def _literal_at(keys, clock: float):
    """The keyed curve's value at ``clock`` (ms) when the warp's expression gives a constant written as a literal
    there (a hold, a stretch between two equal keys, before the first key or after the last), else None. A clock
    within a microsecond of a key's time answers None: the expression's comparison there is left to FFmpeg."""
    from media_engine import _literal as engine_literal
    if any(abs(clock - key.time_ms) < 1e-3 for key in keys):
        return None
    if clock >= keys[-1].time_ms:
        return float(engine_literal(keys[-1].value))
    for left, right in zip(keys, keys[1:]):
        if clock < right.time_ms:
            if left.interpolation == "hold" or float(engine_literal(right.value - left.value)) == 0.0:
                return float(engine_literal(left.value))
            if clock < left.time_ms and left.interpolation in ("linear", "ease_in_out"):
                return float(engine_literal(left.value))  # The unit is clipped to 0: left + delta x 0.
            return None
    return None


def moving_frames(effect, values, offset: int, project, frame_count: int) -> list[tuple[int, int]] | None:
    """The clip-local frame ranges [(first, last)] in which a keyed Transform's warp is NOT the identity map. On
    the other frames every geometry term is a literal 0 move, scale 1 and no turn, so the warp maps each pixel to
    itself (perspective rounds its sample places: the same picture as no warp, tests/test_export_speed.py) and is
    skipped there. None: no frame is known to be the identity, or too many stretches (the warp runs everywhere)."""
    from media_engine import _literal as exact
    period = float(exact(1000 / float(project.frame_rate)))  # As the warp's clock writes it.
    keyed = {name: effect.keyframes.get(name) for name in IDENTITY_VALUES if effect.keyframes.get(name)}
    for name, identity in IDENTITY_VALUES.items():
        if name not in keyed and float(values[name]) != identity:
            return None
    ranges, start, still_frames = [], None, 0
    for frame in range(frame_count):
        clock = frame * period + offset
        same = all(_literal_at(keys, clock) == IDENTITY_VALUES[name] for name, keys in keyed.items())
        still_frames += same
        if not same and start is None:
            start = frame
        elif same and start is not None:
            ranges.append((start, frame - 1))
            start = None
    if start is not None:
        ranges.append((start, 1 << 30))  # Every later frame (the counter never reaches the end).
    if not still_frames or len(ranges) > IDENTITY_GATE_RANGES:
        return None
    return ranges


def _geometry_terms(effect, values, offset: int, project, width: int, height: int, frame_base: int = 0):
    """(anchor x, anchor y, move x, move y, scale, angle) of a Transform as expressions on the warp's input frame
    counter (perspective has no time variable), in render pixels and radians."""
    from media_engine import _animated_expression, _literal as exact_literal
    period = 1000 / float(project.frame_rate)
    counter = f"(in-1+{int(frame_base)})" if frame_base else "(in-1)"  # The same integer as the whole render's.
    clock = f"({counter}*{exact_literal(period)})"

    def term(name, factor=1.0):
        if effect.keyframes.get(name):
            return f"(({_animated_expression(effect, name, offset).replace('T*1000', clock)})*{exact_literal(factor)})"
        return exact_literal(float(values[name]) * factor)

    return (term("anchor_x", width), term("anchor_y", height), term("x", width / project.width),
            term("y", height / project.height), term("scale"), term("rotation", math.pi / 180))


def animated_geometry_filters(effect, values, offset: int, project, width: int, height: int, label: str,
                              region=None, frame_base: int = 0, frame_count: int | None = None) -> list[str]:
    """The picture's corners (anchor + offset + scale x R(angle) x (corner - anchor))
    as perspective expressions on the input frame counter; the alpha is warped
    with a one-pixel transparent ring so the outside stays empty. With ``region``
    (x, y, w, h) the picture is that box of the width x height canvas: its corners
    are the box's corners on the canvas, mapped the same way and written relative
    to the box (the same map, restricted to the box)."""
    anchor_x, anchor_y, move_x, move_y, scale, angle = _geometry_terms(effect, values, offset, project, width,
                                                                       height, frame_base)
    parts = []
    left, top, right, bottom = (0, 0, width, height) if region is None else (
        region[0], region[1], region[0] + region[2], region[1] + region[3])
    back_x = f"-{left}" if region is not None and left else ""
    back_y = f"-{top}" if region is not None and top else ""
    for index, (corner_x, corner_y) in enumerate(((left, top), (right, top), (left, bottom), (right, bottom))):
        dx, dy = f"({corner_x}-{anchor_x})", f"({corner_y}-{anchor_y})"
        parts.append(f"x{index}='{anchor_x}+{move_x}+{scale}*({dx}*cos({angle})-{dy}*sin({angle})){back_x}'")
        parts.append(f"y{index}='{anchor_y}+{move_y}+{scale}*({dx}*sin({angle})+{dy}*cos({angle})){back_y}'")
    moving = (moving_frames(effect, values, offset, project, frame_count)
              if IDENTITY_GATE and frame_count is not None else None)
    return _warp_chain(parts, moving, label, frame_base)


MERGE_TRANSFORMS = True  # Tests turn it off to build the old graph (one warp per keyed Transform).


def _keyed_geometry(effect) -> bool:
    return effect.kind == "transform" and any(effect.keyframes.get(name) for name in GEOMETRY)


def _never_below_one(effect, values) -> bool:
    """True when the Transform's scale is 1 or more on every frame: every key is, and no segment's easing curve
    overshoots its two keys (hold, linear and ease in / out stay between them; a cubic curve whose handles stay
    within 0..1 too)."""
    keys = effect.keyframes.get("scale") or []
    if not keys:
        return float(values["scale"]) >= 1.0
    if any(float(key.value) < 1.0 for key in keys):
        return False
    return all(key.interpolation != "cubic" or (0.0 <= key.curve[1] <= 1.0 and 0.0 <= key.curve[3] <= 1.0)
               for key in keys[:-1])


def _zooms_in_place(effect, fading: bool = False) -> bool:
    """A keyed Transform that only scales about a still anchor on the canvas, never below 1 (no move, no turn): it
    maps every point outside the canvas to a point outside it, so what an earlier Transform pushed off the canvas
    never comes back into view. Its opacity must be 1 unless ``fading`` (the last of a run: it follows the warp)."""
    if not _keyed_geometry(effect):
        return False
    values = {**EFFECT_SPECS["transform"]["defaults"], **effect.params}
    if any(effect.keyframes.get(name) for name in ("x", "y", "rotation", "anchor_x", "anchor_y")):
        return False
    if float(values["x"]) or float(values["y"]) or float(values["rotation"]) % 360:
        return False
    if not fading and (effect.keyframes.get("opacity") or float(values["opacity"]) != 1.0):
        return False
    if not (0.0 <= float(values["anchor_x"]) <= 1.0 and 0.0 <= float(values["anchor_y"]) <= 1.0):
        return False
    return _never_below_one(effect, values)


def _fades(effect) -> bool:
    values = {**EFFECT_SPECS["transform"]["defaults"], **effect.params}
    return bool(effect.keyframes.get("opacity")) or float(values["opacity"]) != 1.0


def transform_runs(effects) -> dict[int, int]:
    """{first index: end index} of the runs of two or more adjacent keyed Transforms that are drawn as ONE warp
    (merged_geometry_filters). The proof run of 20 Nov 2026: each talk piece carried six punch-ins (six keyed
    Transforms, each two full-frame perspective warps); a part of the export held 48 warps (about 85 MB each)
    and FFmpeg ran out of memory. A run starts at any keyed Transform whose opacity is 1 and not keyed (its map is
    applied first, then the next one's: the same map); each later one only zooms in about a still anchor
    (_zooms_in_place: what an earlier one pushed off the canvas never comes back, so the canvas edge between the
    steps cuts nothing that shows); only the last may change the opacity (it follows the warp)."""
    runs: dict[int, int] = {}
    if not MERGE_TRANSFORMS:
        return runs
    index = 0
    while index < len(effects):
        effect = effects[index]
        end = index + 1
        if getattr(effect, "enabled", True) and _keyed_geometry(effect) and not _fades(effect):
            while (end < len(effects) and getattr(effects[end], "enabled", True)
                   and _zooms_in_place(effects[end], fading=True)):
                end += 1
                if _fades(effects[end - 1]):
                    break
            if end - index >= 2:
                runs[index] = end
        index = end
    return runs


def merged_geometry_filters(effects, clip, project, width: int, height: int, label: str, frame_base: int = 0,
                            frame_count: int | None = None) -> list[str]:
    """A run of keyed Transforms (transform_runs) as one warp: the picture's corners mapped by each Transform in
    turn (p -> anchor + move + scale x (p - anchor), the first one with its turn too), so two perspective filters
    instead of two per Transform. The warp is skipped on the frames where every Transform is the identity
    (moving_frames). The last Transform's opacity follows, as in transform_filters."""
    offset = getattr(clip, "effect_offset_ms", 0)
    corners = [(0, 0), (width, 0), (0, height), (width, height)]
    places = [(str(x), str(y)) for x, y in corners]
    for number, effect in enumerate(effects):
        values = {**EFFECT_SPECS["transform"]["defaults"], **effect.params}
        anchor_x, anchor_y, move_x, move_y, scale, angle = _geometry_terms(effect, values, offset, project, width,
                                                                           height, frame_base)
        moved = []
        for place_x, place_y in places:
            dx, dy = f"(({place_x})-{anchor_x})", f"(({place_y})-{anchor_y})"
            if number == 0:
                moved.append((f"{anchor_x}+{move_x}+{scale}*({dx}*cos({angle})-{dy}*sin({angle}))",
                              f"{anchor_y}+{move_y}+{scale}*({dx}*sin({angle})+{dy}*cos({angle}))"))
            else:  # No turn (transform_runs).
                moved.append((f"{anchor_x}+{move_x}+{scale}*{dx}", f"{anchor_y}+{move_y}+{scale}*{dy}"))
        places = moved
    parts = []
    for index, (place_x, place_y) in enumerate(places):
        parts.append(f"x{index}='{place_x}'")
        parts.append(f"y{index}='{place_y}'")
    moving = None
    if IDENTITY_GATE and frame_count is not None:
        spans = []
        for effect in effects:
            values = {**EFFECT_SPECS["transform"]["defaults"], **effect.params}
            ranges = moving_frames(effect, values, offset, project, frame_count)
            if ranges is None:
                spans = None
                break
            spans.extend(ranges)
        if spans is not None:
            moving = []
            for first, last in sorted(spans):
                if moving and first <= moving[-1][1] + 1:
                    moving[-1] = (moving[-1][0], max(moving[-1][1], last))
                else:
                    moving.append((first, last))
            if len(moving) > IDENTITY_GATE_RANGES:
                moving = None
    chain = _warp_chain(parts, moving, label, frame_base)
    last = effects[-1]
    if last.keyframes.get("opacity"):
        curve = ramp_expression(last.keyframes["opacity"], f"(T*1000+({offset}))")
        chain.append(f"sendcmd=c='0-1000000000 [expr] colorchannelmixer@{label} aa {curve}'")
        chain.append(f"colorchannelmixer@{label}=aa=1")
    elif float({**EFFECT_SPECS["transform"]["defaults"], **last.params}["opacity"]) != 1.0:
        chain.append(f"colorchannelmixer=aa={_literal(last.params['opacity'])}")
    return chain


def _warp_chain(parts, moving, label: str, frame_base: int = 0) -> list[str]:
    """The perspective warp of ``parts`` (corner expressions) on the picture and, with a one-pixel transparent
    ring, on its alpha; enabled only on the ``moving`` frame ranges when they are known."""
    warp = "perspective=" + ":".join(parts) + ":sense=destination:interpolation=linear:eval=frame"
    if moving is not None:
        # Only on the frames that move: elsewhere the warp is the identity map (the same picture) and is skipped.
        # n is the warp's own input frame count, the (in-1) of its clock.
        frame = f"n+{int(frame_base)}" if frame_base else "n"
        # No moving frame at all (a punch-in's clip piece after a cut): the warp is off on every frame. An empty
        # enable='' stopped FFmpeg ("Error when evaluating the expression '' for enable"; helper BRAIN, 16 Nov).
        gate = "+".join(f"between({frame},{first},{last})" for first, last in moving) or "0"
        warp += f":enable='{gate}'"
    return [f"split[{label}c][{label}m];[{label}c]{warp}[{label}w];"
            f"[{label}m]crop=iw-2:ih-2:1:1,pad=iw+2:ih+2:1:1:color=black@0,alphaextract,{warp}[{label}ma];"
            f"[{label}w][{label}ma]alphamerge"]


def pop_filters(effect, values, clip, project, width: int, height: int, region,
                label: str) -> tuple[list[str], str, str]:
    """A keyed Transform that only moves and scales (sprite_layers.pop_index), on a sprite box (x, y, w, h):
    the box is resized every frame (scale, bilinear) and its overlay place (x, y expressions on the overlay's own
    clock t, the sequence time) follows anchor + move + scale x (box corner - anchor) - the warp's map without
    the warp (decision 66: edges may differ by a pixel). Returns (filters, overlay x, overlay y); the opacity
    follows as in transform_filters."""
    from media_engine import _animated_expression, _literal as exact_literal
    offset = getattr(clip, "effect_offset_ms", 0)

    def term(name, factor, clock):
        if effect.keyframes.get(name):
            curve = _animated_expression(effect, name, offset).replace("T*1000", clock)
            return f"(({curve})*{exact_literal(factor)})"
        return exact_literal(float(values[name]) * factor)

    left, top, box_w, box_h = region
    here = term("scale", 1.0, "t*1000")  # The box's own frame time (the clip clock).
    # The warp's one-pixel transparent ring (the box's border keeps its colour, its alpha 0), then the resize.
    chain = [f"split[{label}c][{label}m];[{label}m]crop=iw-2:ih-2:1:1,pad=iw+2:ih+2:1:1:color=black@0,"
             f"alphaextract[{label}a];[{label}c][{label}a]alphamerge",
             f"scale=w='max(2,round({box_w}*{here}))':h='max(2,round({box_h}*{here}))':eval=frame:"
             f"flags={POP_SCALE_FLAGS}"]
    clock = f"(t-{exact_literal(clip.start_ms / 1000)})*1000"  # The overlay's sequence time on the clip clock.
    scale = term("scale", 1.0, clock)
    anchor_x, anchor_y = float(values["anchor_x"]) * width, float(values["anchor_y"]) * height
    move_x, move_y = term("x", width / project.width, clock), term("y", height / project.height, clock)
    # The box's centre lands where the warp puts it; the resized box (w x h, whole pixels) is centred there and
    # its corner rounded to the nearest pixel (the overlay itself would cut the fraction off). The warp samples
    # at whole pixel places and the resize at pixel centres: + (1 - scale) / 2 lines the two up.
    centre_x, centre_y = left + box_w / 2, top + box_h / 2
    place_x = (f"floor({exact_literal(anchor_x)}+{move_x}+{scale}*({exact_literal(centre_x)}-{exact_literal(anchor_x)})"
               f"-w/2+(1-{scale})/2+0.5)")
    place_y = (f"floor({exact_literal(anchor_y)}+{move_y}+{scale}*({exact_literal(centre_y)}-{exact_literal(anchor_y)})"
               f"-h/2+(1-{scale})/2+0.5)")
    if effect.keyframes.get("opacity"):
        curve = ramp_expression(effect.keyframes["opacity"], f"(T*1000+({offset}))")
        chain.append(f"sendcmd=c='0-1000000000 [expr] colorchannelmixer@{label} aa {curve}'")
        chain.append(f"colorchannelmixer@{label}=aa=1")
    elif values["opacity"] != 1.0:
        chain.append(f"colorchannelmixer=aa={_literal(values['opacity'])}")
    return chain, place_x, place_y


def static_geometry_filters(values, project, width: int, height: int) -> list[str] | None:
    """Static scale/rotate/move as scale + rotate + crop + pad (bilinear edges)."""
    scale, angle = values["scale"], math.radians(values["rotation"])
    anchor_x, anchor_y = values["anchor_x"] * width, values["anchor_y"] * height
    offset_x = values["x"] * width / project.width
    offset_y = values["y"] * height / project.height
    scaled_w, scaled_h = max(2, round(width * scale)), max(2, round(height * scale))
    chain = []
    if (scaled_w, scaled_h) != (width, height):
        chain.append(f"scale={scaled_w}:{scaled_h}:flags=bilinear")
    box_w, box_h = scaled_w, scaled_h
    if values["rotation"] % 360:
        cosine, sine = abs(math.cos(angle)), abs(math.sin(angle))
        box_w = math.ceil(scaled_w * cosine + scaled_h * sine) // 2 * 2 + 2
        box_h = math.ceil(scaled_w * sine + scaled_h * cosine) // 2 * 2 + 2
        chain.append(f"rotate={_literal(angle)}:ow={box_w}:oh={box_h}:c=black@0:bilinear=1")
    # The picture centre lands at anchor + offset + scale * R(angle) * (centre - anchor).
    centre_x, centre_y = width / 2 - anchor_x, height / 2 - anchor_y
    landed_x = anchor_x + offset_x + scale * (math.cos(angle) * centre_x - math.sin(angle) * centre_y)
    landed_y = anchor_y + offset_y + scale * (math.sin(angle) * centre_x + math.cos(angle) * centre_y)
    box_x, box_y = round(landed_x - box_w / 2), round(landed_y - box_h / 2)
    left, top = max(0, -box_x), max(0, -box_y)
    right, bottom = min(box_w, width - box_x), min(box_h, height - box_y)
    if right <= left or bottom <= top:
        return None  # Entirely off canvas: the exact path produces the empty picture.
    if (left, top, right, bottom) != (0, 0, box_w, box_h):
        chain.append(f"crop={right - left}:{bottom - top}:{left}:{top}")
    if (box_x + left, box_y + top, right - left, bottom - top) != (0, 0, width, height):
        chain.append(f"pad={width}:{height}:{box_x + left}:{box_y + top}:color=black@0")
    return chain


def fade_filters(values, clip) -> list[str] | None:
    """FFmpeg's fade on the alpha plane, driven by the clip's effect clock."""
    offset = getattr(clip, "effect_offset_ms", 0)
    filters = []
    if values["in_ms"]:
        filters.append(f"fade=t=in:st=0:d={_literal(values['in_ms'] / 1000)}:alpha=1")
    if values["out_ms"]:
        end = values.get("end_ms") or (clip.duration_ms + offset)
        if end - values["out_ms"] < 0:
            return None
        filters.append(f"fade=t=out:st={_literal((end - values['out_ms']) / 1000)}:"
                       f"d={_literal(values['out_ms'] / 1000)}:alpha=1")
    if not filters:
        return []
    if offset:
        # fade reads the frame clock; shift it onto the effect clock and back.
        filters = [f"setpts=PTS+{_literal(offset / 1000)}/TB", *filters, f"setpts=PTS-{_literal(offset / 1000)}/TB"]
    return filters
