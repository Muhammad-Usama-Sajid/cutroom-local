"""One-click transitions at a cut, built from ordinary clips, tracks and keyframes.

``add_transition(project, outgoing_id, incoming_id, kind, duration_ms)`` turns
a straight cut between two adjacent picture clips on one video track into an
editable transition centred on the cut, as ONE undoable Editor change:

- overlap kinds (cross dissolve, slide, push, wipe): the outgoing clip is
  extended by the second half and the incoming clip starts the first half
  earlier, both using real source handles (checked; never invented), and the
  incoming clip moves to a free video track directly above. Its effect clock
  is shifted so existing animation keeps its timeline timing.
- dip to black: no overlap; outgoing fades out over the first half and the
  incoming clip fades in over the second half against the black base.

The first five kinds are expressed as keyframed Transform/Mask effects and audio
fades, which the shared preview/export graph already evaluates exactly. The
other kinds (plan v2 B4, "about 30 exact transitions") overlap like a cross
dissolve and put one "xfade" effect on the incoming clip: the shared graph
(media_engine._xfade_layer) draws FFmpeg's own xfade between everything beneath
the incoming clip and that clip over it, so a transition looks the same in the
paused frame, playback and export. Undo removes the whole transition.
"""

from __future__ import annotations

from effects import Keyframe, new_effect

GROUPS = ("Dissolves", "Wipes", "Slides", "Shapes", "Zoom and blur")
# Kinds drawn by FFmpeg's xfade: key -> (xfade transition, label, group, what it looks like, default length ms).
# The directions were checked on rendered frames of the bundled FFmpeg 9.
XFADE_KINDS = {
    "dissolve_grain": ("dissolve", "Grainy Dissolve", "Dissolves",
                       "The next clip appears in random specks, like film grain.", 1000),
    "dissolve_black": ("fadeblack", "Dissolve through Black", "Dissolves",
                       "Both clips overlap while the picture passes through black.", 1000),
    "dip_to_white": ("fadewhite", "Dip to White", "Dissolves",
                     "The picture passes through white into the next clip.", 1000),
    "fade_grey": ("fadegrays", "Fade through Grey", "Dissolves",
                  "The colour drains to grey, then the next clip's colour comes in.", 1000),
    "dissolve_distance": ("distance", "Colour Distance Dissolve", "Dissolves",
                          "Parts where the two clips look alike change first, very different parts change last.",
                          1000),
    "wipe_right_to_left": ("wipeleft", "Wipe (right to left)", "Wipes",
                           "A straight edge moves from the right edge to the left to show the next clip.", 800),
    "wipe_up": ("wipeup", "Wipe (bottom to top)", "Wipes",
                "A straight edge moves up from the bottom to show the next clip.", 800),
    "wipe_down": ("wipedown", "Wipe (top to bottom)", "Wipes",
                  "A straight edge moves down from the top to show the next clip.", 800),
    "wipe_corner_tl": ("wipetl", "Corner Wipe (to top left)", "Wipes",
                       "The old picture shrinks into its top-left corner, showing the next clip around it.", 800),
    "wipe_corner_br": ("wipebr", "Corner Wipe (to bottom right)", "Wipes",
                       "The old picture shrinks into its bottom-right corner, showing the next clip around it.", 800),
    "wipe_diagonal_tl": ("diagtl", "Diagonal Wipe (to top left)", "Wipes",
                         "A soft diagonal edge moves from the bottom-right corner to the top-left one.", 1000),
    "wipe_diagonal_br": ("diagbr", "Diagonal Wipe (to bottom right)", "Wipes",
                         "A soft diagonal edge moves from the top-left corner to the bottom-right one.", 1000),
    "wipe_soft_left": ("smoothleft", "Soft Wipe (right to left)", "Wipes",
                       "A wide soft edge moves from right to left: half wipe, half dissolve.", 1000),
    "wipe_soft_right": ("smoothright", "Soft Wipe (left to right)", "Wipes",
                        "A wide soft edge moves from left to right: half wipe, half dissolve.", 1000),
    "push_right": ("slideright", "Push (to right)", "Slides",
                   "The next clip pushes the old one out to the right.", 700),
    "push_up": ("slideup", "Push (up)", "Slides", "The next clip pushes the old one out at the top.", 700),
    "push_down": ("slidedown", "Push (down)", "Slides", "The next clip pushes the old one out at the bottom.", 700),
    "slide_from_left": ("coverright", "Slide (from left)", "Slides",
                        "The next clip slides in from the left over the old one.", 700),
    "slide_from_bottom": ("coverup", "Slide (from bottom)", "Slides",
                          "The next clip slides up from the bottom over the old one.", 700),
    "slide_from_top": ("coverdown", "Slide (from top)", "Slides",
                       "The next clip slides down from the top over the old one.", 700),
    "reveal_left": ("revealleft", "Reveal (old clip leaves left)", "Slides",
                    "The old clip slides away to the left and shows the next clip lying under it.", 700),
    "reveal_right": ("revealright", "Reveal (old clip leaves right)", "Slides",
                     "The old clip slides away to the right and shows the next clip lying under it.", 700),
    "circle_open": ("circleopen", "Circle Open", "Shapes",
                    "A soft circle grows from the centre and shows the next clip.", 1000),
    "circle_close": ("circleclose", "Circle Close", "Shapes",
                     "A soft circle shrinks to the centre, the next clip comes in from the edges.", 1000),
    "iris_circle": ("circlecrop", "Iris through Black (circle)", "Shapes",
                    "The old picture closes to a black circle point, then the next one opens from it.", 1200),
    "iris_box": ("rectcrop", "Iris through Black (box)", "Shapes",
                 "The old picture closes to a black box, then the next one opens from its centre.", 1200),
    "barn_door_sideways": ("vertopen", "Barn Door (opens sideways)", "Shapes",
                           "A band in the middle opens to the left and right and shows the next clip.", 1000),
    "barn_door_closing": ("vertclose", "Barn Door (closes from the sides)", "Shapes",
                          "The next clip comes in from the left and right edges and meets in the middle.", 1000),
    "barn_door_vertical": ("horzopen", "Barn Door (opens up and down)", "Shapes",
                           "A band across the middle opens up and down and shows the next clip.", 1000),
    "clock_wipe": ("radial", "Clock Wipe", "Shapes",
                   "A hand sweeps round the centre like a clock and shows the next clip.", 1000),
    "slices": ("hlslice", "Slices (right to left)", "Shapes",
               "Thin vertical slices turn over from right to left, like blinds.", 1000),
    "zoom_in": ("zoomin", "Zoom In", "Zoom and blur",
                "The camera zooms into the old picture while the next clip fades in.", 800),
    "pixelate": ("pixelize", "Pixelate", "Zoom and blur",
                 "The picture breaks into big squares and comes back as the next clip.", 800),
    "blur_sideways": ("hblur", "Sideways Blur", "Zoom and blur",
                      "The picture smears sideways and sharpens again on the next clip.", 800),
    "squeeze_sideways": ("squeezeh", "Squeeze (sideways)", "Zoom and blur",
                         "The old picture is squeezed to a thin line in the middle, the next one opens from it.",
                         800),
}
# ----- request 114 (the training batch's transitions). Drawn by the same "xfade" effect and the same graph
# (media_engine._xfade_layer), so the paused frame and the export draw the same pixels: a fast built-in (or eased)
# xfade base plus native filters that run ONLY on the frames of the transition (batch_graph). An xfade custom
# expression that drew them per pixel was measured at 2-4 s a 1080p frame (16 Nov 2026), so it was not used.
# key -> (the xfade effect's transition name, label, group, what it looks like, default length ms).
BATCH_KINDS = {
    "glitch_slices": ("cr_slice_glitch", "Slice Glitch", "Shapes",
                      "The picture breaks into slices that jump sideways with split colours for a few frames, "
                      "then the next clip settles.", 200),
    "glitch_blocks": ("cr_block_glitch", "Block Glitch", "Shapes",
                      "Blocks of the picture jump and the colours split for a few frames while it turns into the "
                      "next clip.", 240),
    "shape_morph": ("cr_shape_morph", "Shape Morph (card grows)", "Shapes",
                    "The next clip grows out of a small rounded card with a soft shadow in the middle until it "
                    "fills the frame; the old picture dims behind it.", 450),
    "zoom_blur": ("cr_zoom_blur", "Zoom Blur", "Zoom and blur",
                  "A fast zoom into the old picture with a blur that swells and settles on the next clip.", 300),
    "whip_left": ("cr_whip_left", "Whip (to left)", "Zoom and blur",
                  "Both pictures whip to the left with a motion blur (slow, fast, slow); the next clip lands "
                  "from the right.", 280),
    "whip_right": ("cr_whip_right", "Whip (to right)", "Zoom and blur",
                   "Both pictures whip to the right with a motion blur (slow, fast, slow); the next clip lands "
                   "from the left.", 280),
}
# Live playback: the same filters, but a whip slides at an even speed (its eased slide is an xfade expression,
# about 0.3 s a 1080p frame); the paused frame and the export draw the eased slide.
BATCH_STAND_INS = {"cr_whip_left": "slideleft", "cr_whip_right": "slideright"}
BATCH_TRANSITIONS = tuple(value[0] for value in BATCH_KINDS.values())
# A fixed, faint grain on the blurred copies (the colour planes, +-2 levels): an 8-bit blur of a smooth gradient
# showed bands (REPLICA's zoom-whip, 16 Nov); the grain hides them. The same pattern on every frame (no "t" flag), so
# a paused frame and the export stay the same picture.
DITHER = "noise=c0s=2:c0f=u:c1s=2:c1f=u:c2s=2:c2f=u"
LATER = 20   # Seconds the fades' frames are moved later while they fade: fade takes no start before 0, and a
             # paused frame inside a transition has its start before 0 (the transitions are at most 10 s long).
# The clips cross only over the middle 30 %, hidden by the glitch or the blur (a dissolve over the whole length
# showed both faces at once): a short xfade expression, run only on the transition's frames.
_MID_CROSS = "custom:expr='A*clip((P-0.35)/0.3,0,1)+B*(1-clip((P-0.35)/0.3,0,1))'"
_BATCH_BASE = {"cr_slice_glitch": _MID_CROSS, "cr_block_glitch": _MID_CROSS, "cr_shape_morph": "custom:expr='A'",
               "cr_zoom_blur": _MID_CROSS}


def _number(value: float) -> str:
    return f"{value:.6f}".rstrip("0").rstrip(".") if value != int(value) else str(int(value))


def batch_graph(transition: str, offset: float, length: float, rate: float, width: int, height: int,
                label: str, fast: bool = False) -> tuple[str, list[str], bool]:
    """How a request-114 transition is drawn: (the xfade base kind, filter lines that take the xfade's output
    [{label}_bx] - and [{label}_bb], the next clip from the transition on, when the third value is True - and give
    [{label}_by]). ``offset`` / ``length`` are the xfade's (seconds on the re-timed inputs; the offset is negative
    for a paused frame inside the transition). Each effect runs on a copy trimmed to the transition and is laid
    over the base (overlay eof_action=pass): before and after the transition the base passes unchanged, and only
    the transition's own frames cost anything. Times use the frames' own timestamps (t), so a render window and
    a paused frame see the same progress as the export."""
    edge = 0.25 / rate                     # Window edges a quarter frame early: a frame AT the start is inside.
    first, last = _number(offset - edge), _number(offset + length - edge)
    progress = f"clip((t-({_number(offset)}))/{_number(length)},0,1)"
    unit = min(width, height)
    lines: list[str] = []
    window = f"trim=start={first}:end={last}"

    def lay(effect_lines: list[str], over: str, result: str) -> None:
        """Lay [{label}_fx] (made by ``effect_lines`` from [{label}_w]) over [over] as [result]."""
        lines.append(f"[{over}]split[{label}_main][{label}_w0]")
        lines.append(f"[{label}_w0]{window}[{label}_w]")
        lines.extend(effect_lines)
        lines.append(f"[{label}_main][{label}_fx]overlay=x=0:y=0:format=auto:eof_action=pass:repeatlast=0"
                     f"[{result}]")

    def swell(sigma_line: str, peak: float = 1.0, source: str = "w", result: str = "fx") -> list[str]:
        """A blurred copy whose opacity swells 0 -> ``peak`` -> 0 over the transition (fade in, fade out)."""
        half = _number(length / 2)
        return [f"[{label}_{source}]{sigma_line},{DITHER},setpts=PTS+{LATER}/TB,fade=t=in:st={_number(offset + LATER)}:d={half}:"
                f"alpha=1,fade=t=out:st={_number(offset + LATER + length / 2)}:d={half}:alpha=1,"
                f"setpts=PTS-{LATER}/TB"
                + (f",colorchannelmixer=aa={_number(peak)}" if peak != 1.0 else "") + f"[{label}_{result}]"]

    if transition == "cr_slice_glitch":
        # 18 slices jump sideways by their own amounts (changing 6 times: it stutters), strongest in the middle;
        # red and blue split apart.
        bands = 18
        band_h = -(-height // bands)
        step = f"floor({progress}*6+0.001)"
        strength = f"sin(PI*{progress})"
        parts = [f"[{label}_w]split={bands + 1}[{label}_s0]" + "".join(f"[{label}_c{k}]" for k in range(bands))]
        current = f"{label}_s0"
        for k in range(bands):
            y = min(k * band_h, height - band_h)
            seed = k * k * 13 + k * 29 + 7
            shift = f"(mod({seed}+{step}*71,97)/96-0.5)*{_number(0.14 * width)}*{strength}"
            parts.append(f"[{label}_c{k}]crop={width}:{band_h}:0:{y}[{label}_b{k}]")
            parts.append(f"[{current}][{label}_b{k}]overlay=x='{shift}':y={y}:format=auto[{label}_s{k + 1}]")
            current = f"{label}_s{k + 1}"
        split = max(2, round(0.008 * width))
        parts.append(f"[{current}]rgbashift=rh={split}:bh={-split}:edge=smear[{label}_fx]")
        lay(parts, f"{label}_bx", f"{label}_by")
        return _BATCH_BASE[transition], lines, False
    if transition == "cr_block_glitch":
        # Eight blocks of the picture jump to other places (8 times over the transition), the colours split.
        blocks, block_w, block_h = 8, max(8, round(width / 6)), max(8, round(height / 7))
        step = f"floor({progress}*8+0.001)"
        parts = [f"[{label}_w]split={blocks + 1}[{label}_s0]" + "".join(f"[{label}_c{k}]" for k in range(blocks))]
        current = f"{label}_s0"
        for k in range(blocks):
            take_x = f"mod({k * 37 + 11}+{step}*53,97)/96*(iw-ow)"
            take_y = f"mod({k * 61 + 5}+{step}*29,89)/88*(ih-oh)"
            put_x = f"mod({k * 19 + 3}+{step}*41,83)/82*(W-w)"
            put_y = f"mod({k * 43 + 17}+{step}*17,79)/78*(H-h)"
            parts.append(f"[{label}_c{k}]crop={block_w}:{block_h}:x='{take_x}':y='{take_y}'[{label}_b{k}]")
            parts.append(f"[{current}][{label}_b{k}]overlay=x='{put_x}':y='{put_y}':format=auto:"
                         f"enable='gt(sin(PI*{progress}),0.3)'[{label}_s{k + 1}]")
            current = f"{label}_s{k + 1}"
        split = max(2, round(0.01 * width))
        parts.append(f"[{current}]rgbashift=rh={split}:bh={-split}:gv={max(1, split // 2)}:edge=smear[{label}_fx]")
        lay(parts, f"{label}_bx", f"{label}_by")
        return _BATCH_BASE[transition], lines, False
    if transition == "cr_shape_morph":
        # The next clip shows through a rounded card that grows from the middle with an ease-out (fast, then
        # settling); its corners straighten as it grows, a soft shadow and a thin light edge give it depth, and the
        # old picture dims behind it. The card's shape is drawn at a quarter of the size (cheap) and scaled up
        # smoothly, so its edge is soft.
        small_w, small_h = max(2, width // 4 // 2 * 2), max(2, height // 4 // 2 * 2)
        grow = f"(1-pow(1-{progress.replace('(t-', '(T-')},3))"
        scale = f"(0.04+0.96*{grow})"
        radius = f"(0.08*min(W,H)*(1-{grow}))"
        qx = f"(abs(X+0.5-W/2)-(W/2*{scale}-{radius}))"
        qy = f"(abs(Y+0.5-H/2)-(H/2*{scale}-{radius}))"
        distance = f"(hypot(max({qx},0),max({qy},0))+min(max({qx},{qy}),0)-{radius})"
        inside = f"255*clip(0.5-{distance},0,1)"
        ring = f"255*clip(1-abs({distance}+0.6)/0.6,0,1)*0.85*(1-{grow})"
        to_full = f"scale={width}:{height}:flags=bicubic,format=gray"
        shadow = max(1.0, 0.02 * unit)
        lines += [
            f"[{label}_bx]split[{label}_main][{label}_w0]",
            f"[{label}_w0]{window},format=gbrap,split[{label}_dimsrc][{label}_shape]",
            # The old picture dims to 65 % over the first half (a black layer fading in to 35 %).
            f"[{label}_dimsrc]lutrgb=r=0:g=0:b=0,setpts=PTS+{LATER}/TB,fade=t=in:st={_number(offset + LATER)}:"
            f"d={_number(length / 2)}:alpha=1,setpts=PTS-{LATER}/TB,colorchannelmixer=aa=0.35[{label}_dim]",
            f"[{label}_shape]scale={small_w}:{small_h},format=gray,split[{label}_cardsrc][{label}_ringsrc]",
            f"[{label}_cardsrc]geq=lum='{inside}',{to_full},split[{label}_m][{label}_sm]",
            f"[{label}_ringsrc]geq=lum='{ring}',{to_full}[{label}_rm]",
            f"[{label}_bb]{window},format=gbrap,split[{label}_card0][{label}_tint]",
            f"[{label}_card0][{label}_m]alphamerge[{label}_card]",
            f"[{label}_tint]split[{label}_black0][{label}_white0]",
            f"[{label}_black0]lutrgb=r=0:g=0:b=0[{label}_black]",
            f"[{label}_sm]gblur=sigma={_number(shadow)},lut=y='val*0.6'[{label}_shadowm]",
            f"[{label}_black][{label}_shadowm]alphamerge[{label}_shadow]",
            f"[{label}_white0]lutrgb=r=245:g=245:b=245[{label}_white]",
            f"[{label}_white][{label}_rm]alphamerge[{label}_ring]",
            f"[{label}_main][{label}_dim]overlay=x=0:y=0:format=auto:eof_action=pass:repeatlast=0[{label}_l1]",
            f"[{label}_l1][{label}_shadow]overlay=x=0:y=0:format=auto:eof_action=pass:repeatlast=0[{label}_l2]",
            f"[{label}_l2][{label}_card]overlay=x=0:y=0:format=auto:eof_action=pass:repeatlast=0[{label}_l3]",
            f"[{label}_l3][{label}_ring]overlay=x=0:y=0:format=auto:eof_action=pass:repeatlast=0[{label}_by]",
        ]
        return _BATCH_BASE[transition], lines, True
    if transition == "cr_zoom_blur":
        # The picture zooms in (up to 1.6x, a sine: fast in the middle) while the clips cross, then settles on the
        # next clip at its own size; a blur swells and settles with it. perspective has no clock but its input
        # frame counter (from 1); a paused frame inside the transition starts that many frames into it.
        frames = max(1.0, length * rate)
        skipped = max(0, round(-offset * rate))
        zoom = f"(1+0.6*sin(PI*min(1,max(0,(in-1+{skipped})/{_number(frames)}))))"
        corners = []
        for index, (cx, cy) in enumerate(((0, 0), (1, 0), (0, 1), (1, 1))):
            corners.append(f"x{index}='W/2+({cx}-0.5)*W/{zoom}':y{index}='H/2+({cy}-0.5)*H/{zoom}'")
        warp = "perspective=" + ":".join(corners) + ":sense=source:interpolation=linear:eval=frame"
        lines_zoom = [f"[{label}_w]{warp},split[{label}_zs][{label}_zb]"]
        sigma = _number(max(1.0, 0.02 * unit))
        lines_zoom += swell(f"gblur=sigma={sigma}", source="zb", result="zblur")
        lines_zoom.append(f"[{label}_zs][{label}_zblur]overlay=x=0:y=0:format=auto:eof_action=pass:repeatlast=0"
                          f"[{label}_fx]")
        lay(lines_zoom, f"{label}_bx", f"{label}_by")
        return _BATCH_BASE[transition], lines, False
    if transition in ("cr_whip_left", "cr_whip_right"):
        # Both pictures travel one width with a slow start and end; a sideways motion blur swells in the middle.
        direction = "slideleft" if transition == "cr_whip_left" else "slideright"
        base = BATCH_STAND_INS[transition] if fast else f"custom:expr='{xfade_expression(direction)}'"
        lay(swell(f"dblur=angle=0:radius={_number(max(2.0, 0.035 * width))}"), f"{label}_bx", f"{label}_by")
        return base, lines, False
    raise ValueError("This transition is not one of Cutroom's own drawn transitions.")


KINDS = {
    "cross_dissolve": "Cross Dissolve",
    "dip_to_black": "Dip to Black",
    "slide_left": "Slide (from right)",
    "push_left": "Push (to left)",
    "wipe_left": "Wipe (left to right)",
    **{key: value[1] for key, value in XFADE_KINDS.items()},
    **{key: value[1] for key, value in BATCH_KINDS.items()},
}
TIPS = {
    "cross_dissolve": "The outgoing clip melts into the incoming one.",
    "dip_to_black": "The picture fades to black and back up on the next clip.",
    "slide_left": "The incoming clip slides in from the right over the outgoing one.",
    "push_left": "The incoming clip pushes the outgoing one out to the left.",
    "wipe_left": "A straight edge wipes from left to right to show the incoming clip.",
    **{key: value[3] for key, value in XFADE_KINDS.items()},
    **{key: value[3] for key, value in BATCH_KINDS.items()},
}
KIND_GROUPS = {"cross_dissolve": "Dissolves", "dip_to_black": "Dissolves", "slide_left": "Slides",
               "push_left": "Slides", "wipe_left": "Wipes", **{key: value[2] for key, value in XFADE_KINDS.items()},
               **{key: value[2] for key, value in BATCH_KINDS.items()}}
EASINGS = {"linear": "Even speed", "ease_in_out": "Slow start and slow end"}
# The xfade kinds that also have an eased form: an xfade custom expression equal to the built-in kind at even speed
# (tests/test_transitions_30 checks each against FFmpeg's own), with the progress P bent by a smoothstep.
_PLANE = "if(eq(PLANE,0),{p}0({x},{y}),if(eq(PLANE,1),{p}1({x},{y}),if(eq(PLANE,2),{p}2({x},{y}),{p}3({x},{y}))))"


def _at(picture: str, x: str, y: str) -> str:
    return _PLANE.format(p=picture, x=x, y=y)


# No st() / ld() in these: xfade runs a custom expression on several threads at once and its stored variables are
# shared between them (measured: a stored shift gave other pixels than the same shift written out).
# {E} is the (eased) progress, {K} the circle's smoothstep of it.
_EASED_BODIES = {
    "fade": "A*{E}+B*(1-{E})",
    "wipeleft": "if(gt(X,trunc(W*{E})),B,A)",
    "wiperight": "if(gt(X,trunc(W*(1-{E}))),A,B)",
    "wipeup": "if(gt(Y,trunc(H*{E})),B,A)",
    "wipedown": "if(gt(Y,trunc(H*(1-{E}))),A,B)",
    "slideleft": "if(gte(X+trunc(-{E}*W),0),{b_left},{a_left})",
    "slideright": "if(lt(X+trunc({E}*W),W),{b_right},{a_right})",
    "slideup": "if(gte(Y+trunc(-{E}*H),0),{b_up},{a_up})",
    "slidedown": "if(lt(Y+trunc({E}*H),H),{b_down},{a_down})",
    "circleopen": "A*{K}+B*(1-{K})",
    "circleclose": "B*{K}+A*(1-{K})",
}
EASED = frozenset(_EASED_BODIES)


def xfade_expression(transition: str, easing: str = "ease_in_out") -> str:
    """The xfade custom expression for ``transition`` with its progress bent by ``easing`` ("linear" keeps it
    straight: then it draws what the built-in kind draws). P runs from 1 (old clip) to 0 (next clip)."""
    if transition not in _EASED_BODIES:
        raise ValueError("This transition has no eased form; it runs at an even speed.")
    curve = "(P*P*(3-2*P))" if easing == "ease_in_out" else "P"
    # The circles: smoothstep(0, 1, distance from the centre / half diagonal + (progress - 0.5) * 3) as xfade.
    sign = "({E}-0.5)" if transition == "circleopen" else "(0.5-{E})"
    inside = f"clip(hypot(X-trunc(W/2),Y-trunc(H/2))/hypot(trunc(W/2),trunc(H/2))+{sign}*3,0,1)"
    smooth = f"({inside}*{inside}*(3-2*{inside}))"
    left, right = "X+trunc(-{E}*W)", "X+trunc({E}*W)"
    up, down = "Y+trunc(-{E}*H)", "Y+trunc({E}*H)"
    body = _EASED_BODIES[transition].format(
        K=smooth, E="{E}",
        b_left=_at("b", left, "Y"), a_left=_at("a", f"{left}+W", "Y"),
        b_right=_at("b", right, "Y"), a_right=_at("a", f"{right}-W", "Y"),
        b_up=_at("b", "X", up), a_up=_at("a", "X", f"{up}+H"),
        b_down=_at("b", "X", down), a_down=_at("a", "X", f"{down}-H"))
    return body.replace("{E}", curve)


def default_ms(kind: str) -> int:
    """The length a transition of ``kind`` starts with (the Effects & Presets panel uses it)."""
    if kind in BATCH_KINDS:  # Request 114: the training batch's short transitions.
        return BATCH_KINDS[kind][4]
    return XFADE_KINDS[kind][4] if kind in XFADE_KINDS else 1000


MIN_MS, MAX_MS = 40, 10_000
ALIGNMENTS = {"center": "Centred on the cut", "start": "Starts at the cut", "end": "Ends at the cut"}


def adjacent_pair(project, clip_id, playhead_ms=None):
    """The (outgoing, incoming) cut nearest the playhead involving clip_id."""
    clip = project.clip(clip_id)
    same = sorted((c for c in project.clips if c.track_id == clip.track_id and not c.is_group),
                  key=lambda c: c.start_ms)
    pairs = [(a, b) for a, b in zip(same, same[1:]) if a.end_ms == b.start_ms and clip.id in (a.id, b.id)]
    if not pairs:
        raise ValueError("Select a clip that directly touches another clip on the same track (a straight cut).")
    if playhead_ms is None:
        return pairs[0]
    return min(pairs, key=lambda pair: abs(pair[0].end_ms - playhead_ms))


def _handles(project, clip):
    source = project.source(clip.source_id)
    if source.is_still or source.media_type == "Graphic":
        return float("inf"), float("inf")
    before = clip.in_ms
    after = max(0, (source.duration_ms or 0) - (clip.in_ms + clip.duration_ms))
    return before, after


def _free_track_above(project, track_id, start_ms, end_ms):
    from project import Track, new_id
    index = next(i for i, t in enumerate(project.tracks) if t.id == track_id)
    for track in project.tracks[index + 1:]:
        if track.kind != "Video":
            continue
        if track.locked or track.hidden:
            break
        if not any(c.track_id == track.id and c.start_ms < end_ms and start_ms < c.end_ms for c in project.clips):
            return track.id
        break  # Only the directly-next video track; never jump over other layers.
    video_count = sum(1 for t in project.tracks if t.kind == "Video")
    track = Track(new_id(), f"V{video_count + 1}", "Video")
    project.tracks.insert(index + 1, track)
    return track.id


def _keys(effect, parameter, start, end, first, last):
    effect.keyframes[parameter] = [Keyframe(int(start), float(first), "linear"),
                                   Keyframe(int(end), float(last), "linear")]


def add_transition(project, outgoing_id, incoming_id, kind, duration_ms, alignment="center", easing="linear"):
    from project import Editor
    if kind not in KINDS:
        raise ValueError("Choose a supported transition.")
    if easing not in EASINGS:
        raise ValueError("Choose an even speed or a slow start and end for the transition.")
    if type(duration_ms) is not int or not MIN_MS <= duration_ms <= MAX_MS:
        raise ValueError(f"Transition duration must be {MIN_MS} to {MAX_MS} ms.")
    outgoing, incoming = project.clip(outgoing_id), project.clip(incoming_id)
    for clip in (outgoing, incoming):
        Editor._unlocked(project, clip.track_id, clip)
        if clip.is_group or project.track(clip.track_id).kind != "Video":
            raise ValueError("Transitions join two picture clips on a video track.")
    if outgoing.track_id != incoming.track_id or outgoing.end_ms != incoming.start_ms:
        raise ValueError("The two clips must touch at a straight cut on the same track.")
    if alignment not in ALIGNMENTS:
        raise ValueError("Align the transition to the centre, start or end of the cut.")
    # Media needed before the cut (outgoing tail) and after it (incoming head).
    first_half = {"center": duration_ms // 2, "start": 0, "end": duration_ms}[alignment]
    second_half = duration_ms - first_half
    cut = incoming.start_ms
    if outgoing.duration_ms < first_half or incoming.duration_ms < second_half:
        raise ValueError("The clips are shorter than the transition. Choose a shorter duration.")
    if kind == "dip_to_black":
        if outgoing.duration_ms < first_half or incoming.duration_ms < second_half:
            raise ValueError("The clips are shorter than the transition. Choose a shorter duration.")
        if first_half:
            out = new_effect("transform")
            _keys(out, "opacity", outgoing.effect_offset_ms + outgoing.duration_ms - first_half,
                  outgoing.effect_offset_ms + outgoing.duration_ms, 1.0, 0.0)
            outgoing.effects.append(out)
        if second_half:
            inc = new_effect("transform")
            _keys(inc, "opacity", incoming.effect_offset_ms, incoming.effect_offset_ms + second_half, 0.0, 1.0)
            incoming.effects.append(inc)
        outgoing.audio_fade_out_ms = max(outgoing.audio_fade_out_ms, first_half)
        incoming.audio_fade_in_ms = max(incoming.audio_fade_in_ms, second_half)
        return incoming.id
    _before, after = _handles(project, outgoing)
    before, _after = _handles(project, incoming)
    if after < second_half or before < first_half:
        raise ValueError(
            f"Not enough source media for a {duration_ms} ms transition {ALIGNMENTS[alignment].lower()}: the outgoing clip has "
            f"{int(min(after, 1e9))} ms after its Out point (needs {second_half}) and the incoming clip has "
            f"{int(min(before, 1e9))} ms before its In point (needs {first_half}). Trim the clips or shorten the transition.")
    start, end = cut - first_half, cut + second_half
    if kind in BATCH_KINDS:  # Request 114: a glitch, morph or whip never runs over recitation or a quotation.
        from project import refuse_protected_cover
        refuse_protected_cover(project, start, end, "The transition")
    target = _free_track_above(project, incoming.track_id, start, incoming.end_ms)
    Editor._unlocked(project, target)
    outgoing.duration_ms += second_half
    incoming.track_id = target
    incoming.start_ms -= first_half
    if not _handles(project, incoming)[0] == float("inf"):
        incoming.in_ms -= first_half
    incoming.duration_ms += first_half
    incoming.effect_offset_ms -= first_half  # Existing animation keeps its timeline timing.
    local_start = incoming.effect_offset_ms
    local_end = local_start + duration_ms
    if kind in XFADE_KINDS or kind in BATCH_KINDS:  # Request 114: BATCH_KINDS are drawn by the same effect.
        effect = new_effect("xfade")
        transition = (XFADE_KINDS.get(kind) or BATCH_KINDS[kind])[0]
        effect.params.update(transition=transition, start_ms=int(local_start), duration_ms=int(duration_ms),
                             easing=easing if transition in EASED else "linear")
        incoming.effects.append(effect)
    elif kind == "cross_dissolve":
        effect = new_effect("transform")
        _keys(effect, "opacity", local_start, local_end, 0.0, 1.0)
        incoming.effects.append(effect)
    elif kind in ("slide_left", "push_left"):
        effect = new_effect("transform")
        _keys(effect, "x", local_start, local_end, float(project.width), 0.0)
        incoming.effects.append(effect)
        if kind == "push_left":
            push = new_effect("transform")
            out_start = outgoing.effect_offset_ms + outgoing.duration_ms - duration_ms
            _keys(push, "x", out_start, out_start + duration_ms, 0.0, -float(project.width))
            outgoing.effects.append(push)
    elif kind == "wipe_left":
        effect = new_effect("mask")
        effect.params.update(x=0.0, y=0.0, h=1.0)
        _keys(effect, "w", local_start, local_end, 0.001, 1.0)
        incoming.effects.append(effect)
    outgoing.audio_fade_out_ms = max(outgoing.audio_fade_out_ms, duration_ms)
    incoming.audio_fade_in_ms = max(incoming.audio_fade_in_ms, duration_ms)
    return incoming.id
