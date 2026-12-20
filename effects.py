"""Portable effect and graphic data, validation, and numeric animation.

Only the declared operations are accepted. Project data is never evaluated as
Python, a shell command, or an arbitrary FFmpeg expression.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field, fields
import math
import re
from typing import Any
from uuid import uuid4
from easing import validate_curve, progress as easing_progress


MAX_EFFECT_TIME_MS = 7 * 24 * 60 * 60 * 1000
MAX_EFFECTS = 100
MAX_KEYFRAMES = 10_000
MAX_TIME_MS = 7 * 24 * 60 * 60 * 1000  # Same bound as project timing.
HIGHLIGHT_ANIMATIONS = ("", "pop", "bounce", "grow")  # Spoken-word caption motion (see Graphic).
HIGHLIGHT_STYLES = ("", "box")  # How the spoken word is lit: its colour only, or a rounded box behind it.
BOX_STYLES = ("", "lines", "words")  # Graphic.background: the whole box, a box per line, a box per word.
MAX_EMPHASIS_WORDS = 50  # Graphic.emphasis_words (caption_emphasis.py picks 1-2 a caption).
INTERPOLATIONS = frozenset({"hold", "linear", "ease_in_out", "cubic"})
# FFmpeg xfade transitions Cutroom uses (the "xfade" effect; transitions.XFADE_KINDS names them for people). Each
# is in the bundled FFmpeg 9's xfade list (ffmpeg -h filter=xfade). Left out: squeezev, which crashes FFmpeg 9.0.2 on
# the RGB-with-alpha pictures the renderer gives xfade (segmentation fault, 14 Nov 2026; squeezeh is fine).
XFADE_TRANSITIONS = ("fade", "dissolve", "fadeblack", "fadewhite", "fadegrays", "distance",
                     "wipeleft", "wiperight", "wipeup", "wipedown", "wipetl", "wipebr", "diagtl", "diagbr",
                     "smoothleft", "smoothright", "slideleft", "slideright", "slideup", "slidedown",
                     "coverleft", "coverright", "coverup", "coverdown", "revealleft", "revealright",
                     "circleopen", "circleclose", "circlecrop", "rectcrop", "horzopen", "vertopen", "vertclose",
                     "radial", "hlslice", "zoomin", "pixelize", "hblur", "squeezeh")
# Request 114: Cutroom's own drawn transitions (an xfade base plus native filters, transitions.batch_graph).
BATCH_XFADE_TRANSITIONS = ("cr_slice_glitch", "cr_block_glitch", "cr_shape_morph", "cr_zoom_blur", "cr_whip_left",
                           "cr_whip_right")


@dataclass
class Keyframe:
    time_ms: int
    value: float
    interpolation: str = "linear"
    curve: list[float] = field(default_factory=lambda: [.25, .1, .25, 1.0])


@dataclass
class Effect:
    id: str
    kind: str
    enabled: bool = True
    params: dict[str, Any] = field(default_factory=dict)
    keyframes: dict[str, list[Keyframe]] = field(default_factory=dict)
    # Effect packages, links and baked expressions (effect_packages.py; project schema 18): None, or
    # {"package": {...}, "controls": {name: value}, "expressions": {parameter: {"expression", "link", "span"}}}.
    # The values themselves are always the plain params / keyframes above; older project files load with None.
    rig: dict[str, Any] | None = None


@dataclass
class Graphic:
    kind: str = "text"
    text: str = "Title"
    x: float = 80
    y: float = 80
    width: float = 600
    height: float = 120
    color: str = "#ffffff"
    background: str = ""
    font_family: str = "Segoe UI"
    font_size: float = 64
    bold: bool = False
    alignment: str = "left"
    italic: bool = False
    underline: bool = False
    letter_spacing: float = 0.0
    stroke_color: str = "#000000"
    stroke_width: float = 0.0
    fill_enabled: bool = True
    path_points: list[list[float]] = field(default_factory=list)
    path_closed: bool = True
    composition: dict[str, Any] | None = None
    # Linear gradient fill (shapes and text): from ``color`` to this colour
    # along ``gradient_angle`` degrees (0 = left->right, 90 = top->bottom).
    # Empty = solid fill. Background and stroke stay solid.
    gradient_color: str = ""
    gradient_angle: float = 90.0
    # Typewriter reveal for text: characters appear at this rate (0 = all at once).
    reveal_cps: float = 0.0
    # Spoken-word highlight (karaoke captions): each whitespace-separated word of the
    # text is drawn in ``highlight_color`` while its [start_ms, end_ms] (graphic time,
    # from the clip's In point) is current. Empty colour = off; empty times = the
    # words share the clip evenly.
    highlight_color: str = ""
    word_times: list[list[int]] = field(default_factory=list)
    # How the current word moves while it is spoken (HIGHLIGHT_ANIMATIONS): "" = it only
    # changes colour, "pop" = grows 30 % and settles over 240 ms, "bounce" = rises by a
    # third of its height and settles over 300 ms, "grow" = stays 15 % larger.
    highlight_animation: str = ""
    # Noise texture (kind "noise"): value noise summed over octaves, ``noise_scale`` px
    # per feature, seeded; shaded from ``color`` (dark) to ``gradient_color`` (light).
    noise_scale: float = 120.0
    noise_octaves: int = 4
    noise_seed: int = 1
    # Animated graphics are rendered frame by frame (an image sequence) instead of one
    # picture. Noise: ``noise_speed`` px/s drift (the texture scrolls) and
    # ``noise_evolution`` boils per second (a crossfade through neighbouring seeds).
    noise_speed: float = 0.0
    noise_evolution: float = 0.0
    # Shape-path animation: [[time_ms, nodes], ...] with nodes shaped like path_points
    # (same count); nodes interpolate linearly between keyframes and hold outside them.
    path_keyframes: list[list[Any]] = field(default_factory=list)
    # Particles (kind "particles"): ``particle_count`` dots of ``particle_size`` px born
    # across the top ``particle_spread`` of the box, falling at ``particle_speed`` px/s with
    # ``particle_gravity`` px/s², living ``particle_life`` s each, fading out; the colours
    # alternate between ``color`` and ``gradient_color``; deterministic by ``particle_seed``.
    particle_count: int = 200
    particle_size: float = 6.0
    particle_speed: float = 120.0
    particle_gravity: float = 60.0
    particle_spread: float = 1.0
    particle_life: float = 3.0
    particle_seed: int = 1
    # A template instance (template_format.instance_record: the library template's id and version, the values
    # and the aspect it was made with), on the composition the instance is; None for every other graphic.
    # Older project files have no such key and load with None.
    template: dict[str, Any] | None = None
    # A Lottie animation (kind "lottie", lottie_import.lottie_record): the file's path and SHA-256, its rate,
    # length, size and what is not drawn. The source keeps the file as its path; the animation is fitted into
    # the graphic's box. None for every other kind; older project files load with None.
    lottie: dict[str, Any] | None = None
    # Key-word emphasis in word-by-word captions (caption_emphasis.py, Phase E rank 9): the emphasised words, each
    # one whitespace word of ``text`` as written (at most MAX_EMPHASIS_WORDS), and the colour they are drawn in
    # ("" = the text colour, drawn bold only). The renderer reads caption_emphasis.emphasised_indices(graphic): the
    # positions in text.split() to draw bold in emphasis_color. Words that are no longer in the text are ignored.
    # Older project files have no such keys and load with none.
    emphasis_words: list[str] = field(default_factory=list)
    emphasis_color: str = ""
    # The key words' own font (captions.emphasise font, 16 Nov 2026): "" = the caption's font, drawn bold; a family
    # (the italic serif fonts.SERIF_ACCENT_FONT) draws them in it, in italics; Urdu and Arabic words keep their
    # font. ``emphasis_scale`` draws them that much bigger (1 = the same size). Older project files load with "", 1.
    emphasis_font: str = ""
    emphasis_scale: float = 1.0
    # The caption styles (caption_styles.py, 18 Nov 2026: "caption options are very few and very basic"). Older
    # project files have no such keys and load with these defaults, which draw exactly as before.
    # ``all_caps``: Latin letters drawn as capitals (the words stay as typed; Urdu has no capitals).
    all_caps: bool = False
    # ``stroke_outside``: the outline is drawn around the letters, not over their edges (a thick outline keeps the
    # letters their full weight, the bold-caption look). False draws it as before.
    stroke_outside: bool = False
    # ``box_style``: how ``background`` is drawn: "" fills the whole graphic box (as before); "lines" a rounded box
    # hugging each line of text; "words" a rounded box behind each word. ``box_opacity`` makes it see-through.
    box_style: str = ""
    box_opacity: float = 1.0
    # A soft shadow drawn into the text's own picture (cheap at export: no per-frame filter): ``shadow_color`` ("" =
    # none), blurred by ``shadow_blur`` px, moved by ``shadow_dx`` / ``shadow_dy`` px. A light colour with no move is
    # a glow (the neon look).
    shadow_color: str = ""
    shadow_blur: float = 0.0
    shadow_dx: float = 0.0
    shadow_dy: float = 0.0
    shadow_opacity: float = 0.75
    # ``highlight_style`` (HIGHLIGHT_STYLES): "" lights the spoken word in ``highlight_color``; "box" puts a rounded
    # box in ``highlight_color`` behind it (the word drawn dark or white on it, whichever reads better).
    highlight_style: str = ""
    # A key word filled with a gradient from ``emphasis_color`` to this colour ("" = solid).
    emphasis_gradient: str = ""
    # A soft glow of ``emphasis_color`` around the key words, this many px wide (0 = none; the rule book's glowing
    # accent word). A key word ``emphasis_scale`` 1.5 or more times bigger sits on its own line.
    emphasis_glow: float = 0.0
    # The caption style this caption was made with (caption_styles.STYLES id; "" = none or changed by hand).
    caption_style: str = ""
    # A motion overlay (kind "motion_overlay", motion_overlay.py; docs/OVERLAY.md): the overlay plan that
    # overlay_renderer draws with ThorVG - glowing icons, light sweeps, Lottie assets, titles - in the sequence's
    # pixels, its times from the graphic's own start. None for every other kind; older project files load with None.
    overlay: dict[str, Any] | None = None


EFFECT_SPECS = {
    "crop": {
        "label": "Crop and Reframe",
        "defaults": {"left": 0.0, "top": 0.0, "right": 0.0, "bottom": 0.0},
        "ranges": {name: (0.0, 0.99) for name in ("left", "top", "right", "bottom")},
        "choices": {}, "animatable": frozenset(),
    },
    "transform": {
        "label": "Transform",
        "defaults": {"x": 0.0, "y": 0.0, "scale": 1.0, "rotation": 0.0,
                     "opacity": 1.0, "anchor_x": 0.5, "anchor_y": 0.5},
        "ranges": {"x": (-32768.0, 32768.0), "y": (-32768.0, 32768.0),
                   "scale": (0.01, 5.0), "rotation": (-3600.0, 3600.0),
                   "opacity": (0.0, 1.0), "anchor_x": (0.0, 1.0), "anchor_y": (0.0, 1.0)},
        "choices": {}, "animatable": frozenset({"x", "y", "scale", "rotation", "opacity", "anchor_x", "anchor_y"}),
    },
    "color": {
        "label": "Basic Color",
        "defaults": {"exposure": 0.0, "temperature": 0.0, "contrast": 1.0, "saturation": 1.0},
        "ranges": {"exposure": (-4.0, 4.0), "temperature": (-1.0, 1.0),
                   "contrast": (0.0, 3.0), "saturation": (0.0, 3.0)},
        "choices": {}, "animatable": frozenset(),
    },
    "fade": {
        "label": "Fade",
        "defaults": {"in_ms": 0, "out_ms": 0, "end_ms": 0},
        "ranges": {name: (0, MAX_EFFECT_TIME_MS) for name in ("in_ms", "out_ms", "end_ms")},
        "choices": {}, "animatable": frozenset(),
    },
    "mask": {
        "label": "Rectangle / Ellipse Mask",
        "defaults": {"shape": "rectangle", "x": 0.0, "y": 0.0, "w": 1.0,
                     "h": 1.0, "feather": 0.0, "invert": False, "expand": 0.0,
                     # How this mask combines with the masks directly above it in the
                     # effect list. "intersect" (multiply) is the original behaviour.
                     "combine": "intersect"},
        "ranges": {"x": (-1.0, 1.0), "y": (-1.0, 1.0), "w": (0.001, 2.0),
                   "h": (0.001, 2.0), "feather": (0.0, 200.0), "expand": (-500.0, 500.0)},
        "choices": {"shape": ("rectangle", "ellipse"), "combine": ("intersect", "add", "subtract")},
        "animatable": frozenset({"x", "y", "w", "h", "feather", "expand"}),
    },
    "blur": {
        "label": "Gaussian Blur",
        "defaults": {"radius": 0.0}, "ranges": {"radius": (0.0, 30.0)},
        # The radius may be keyed (16 Nov 2026: a blur-to-sharp opening; media_engine._keyed_blur_filters).
        "choices": {}, "animatable": frozenset({"radius"}),
    },
    "flip": {
        "label": "Mirror / Flip",
        "defaults": {"horizontal": False, "vertical": False}, "ranges": {},
        "choices": {}, "animatable": frozenset(),
    },
    "spotlight": {
        "label": "Spotlight",
        # An elliptical spot (box in canvas fractions, like a mask) keeps full brightness;
        # everything outside is darkened to ``outside`` (0 = black) over ``feather`` px.
        "defaults": {"x": 0.25, "y": 0.2, "w": 0.5, "h": 0.6, "feather": 80.0, "outside": 0.35},
        "ranges": {"x": (-1.0, 1.0), "y": (-1.0, 1.0), "w": (0.05, 2.0), "h": (0.05, 2.0),
                   "feather": (0.0, 500.0), "outside": (0.0, 1.0)},
        "choices": {}, "animatable": frozenset({"x", "y", "w", "h", "feather", "outside"}),
    },
    "white_balance": {
        "label": "White Balance",
        # Per-channel gains; "pick a neutral" on the monitor computes them so that pixel turns grey.
        "defaults": {"red": 1.0, "green": 1.0, "blue": 1.0},
        "ranges": {"red": (0.25, 4.0), "green": (0.25, 4.0), "blue": (0.25, 4.0)},
        "choices": {}, "animatable": frozenset(),
    },
    "transform_3d": {
        "label": "3D Transform (rotate in depth)",
        # The layer as a flat card in 3D: tilt (X), turn (Y) and roll (Z) about the anchor
        # (canvas fractions), pushed back by ``position_z`` px, seen through a camera with
        # this horizontal field of view. Positive tilt sends the top edge away, positive turn
        # the right edge, positive roll turns clockwise. Rendered as a perspective warp of the
        # picture's corners (media_engine.layer_3d_corners).
        "defaults": {"rotation_x": 0.0, "rotation_y": 0.0, "rotation_z": 0.0, "position_z": 0.0,
                     "anchor_x": 0.5, "anchor_y": 0.5, "field_of_view": 50.0},
        "ranges": {"rotation_x": (-360.0, 360.0), "rotation_y": (-360.0, 360.0), "rotation_z": (-3600.0, 3600.0),
                   "position_z": (-20000.0, 100000.0), "anchor_x": (-1.0, 2.0), "anchor_y": (-1.0, 2.0),
                   "field_of_view": (5.0, 150.0)},
        "choices": {},
        "animatable": frozenset({"rotation_x", "rotation_y", "rotation_z", "position_z", "anchor_x", "anchor_y",
                                 "field_of_view"}),
    },
    "subject": {
        "label": "Subject Isolation (person mask)",
        # Uses the clip's person mask (Clip.subject_mask, made by Isolate Subject). It is
        # always applied FIRST, before every other effect of the clip, so the mask lines up
        # with the untouched picture and then moves with Transform / Reframe / Crop.
        # background "keep": the background stays, changed by its blur / dim / desaturate;
        # "remove": transparent (put a new background on a track below).
        "defaults": {"background": "keep", "background_blur": 14.0, "background_dim": 0.0, "background_desaturate": 0.0,
                     "feather": 1.5},
        "ranges": {"background_blur": (0.0, 100.0), "background_dim": (0.0, 1.0), "background_desaturate": (0.0, 1.0),
                   "feather": (0.0, 40.0)},
        "choices": {"background": ("keep", "remove")},
        "animatable": frozenset(),
    },
    # Object Mask (object_mask.py, plan v2 Phase C): both use the clip's mask (Clip.subject_mask, an object or a
    # person mask) and, like Subject Isolation, run before the clip's other effects. Blur Object blurs only inside
    # the mask (a face, a number plate); Recolour Object turns its hue and saturation.
    "blur_object": {
        "label": "Blur Object (inside the mask)",
        "defaults": {"radius": 16.0, "feather": 1.5},
        "ranges": {"radius": (0.0, 100.0), "feather": (0.0, 40.0)},
        "choices": {}, "animatable": frozenset(),
    },
    "recolour_object": {
        "label": "Recolour Object (inside the mask)",
        "defaults": {"hue_shift": 120.0, "sat_shift": 0.0, "feather": 1.5},
        "ranges": {"hue_shift": (-180.0, 180.0), "sat_shift": (-1.0, 1.0), "feather": (0.0, 40.0)},
        "choices": {}, "animatable": frozenset(),
    },
    "stylize": {
        "label": "Stylize",
        "defaults": {"look": "invert", "amount": 1.0, "levels": 4},
        "ranges": {"amount": (0.0, 1.0), "levels": (2, 16)},
        "choices": {"look": ("invert", "sepia", "posterize", "edges", "solarize")},
        "animatable": frozenset({"amount"}),
    },
    "corner_pin": {
        "label": "Corner Pin (perspective)",
        # Canvas fractions of where the picture's corners land: top-left, top-right, bottom-left, bottom-right.
        "defaults": {"x0": 0.0, "y0": 0.0, "x1": 1.0, "y1": 0.0, "x2": 0.0, "y2": 1.0, "x3": 1.0, "y3": 1.0},
        "ranges": {name: (-2.0, 3.0) for name in ("x0", "y0", "x1", "y1", "x2", "y2", "x3", "y3")},
        "choices": {}, "animatable": frozenset({"x0", "y0", "x1", "y1", "x2", "y2", "x3", "y3"}),
    },
    "lut": {
        "label": "LUT (.cube)",
        "defaults": {"path": ""}, "ranges": {},
        "choices": {}, "animatable": frozenset(),
    },
    "chroma_key": {
        "label": "Chroma Key (green / blue screen)",
        "defaults": {"screen": "green", "similarity": 0.35, "softness": 0.1, "spill": 0.5},
        "ranges": {"similarity": (0.01, 0.9), "softness": (0.0, 0.5), "spill": (0.0, 1.0)},
        "choices": {"screen": ("green", "blue")}, "animatable": frozenset(),
    },
    "luma_key": {
        "label": "Luma Key (key out dark or bright)",
        "defaults": {"threshold": 0.1, "softness": 0.05, "key_out": "dark"},
        "ranges": {"threshold": (0.0, 1.0), "softness": (0.0, 0.5)},
        "choices": {"key_out": ("dark", "bright")}, "animatable": frozenset(),
    },
    "color_wheels": {
        "label": "Color Wheels (Lift / Gamma / Gain)",
        "defaults": {f"{stage}_{channel}": (0.0 if stage == "lift" else 1.0)
                     for stage in ("lift", "gamma", "gain") for channel in ("r", "g", "b")},
        "ranges": {**{f"lift_{c}": (-0.5, 0.5) for c in "rgb"}, **{f"gamma_{c}": (0.2, 5.0) for c in "rgb"},
                   **{f"gain_{c}": (0.0, 4.0) for c in "rgb"}},
        "choices": {}, "animatable": frozenset(),
    },
    "curves": {
        "label": "Curves (master + looks)",
        "defaults": {"look": "none", "shadows": 0.25, "midtones": 0.5, "highlights": 0.75},
        "ranges": {"shadows": (0.0, 1.0), "midtones": (0.0, 1.0), "highlights": (0.0, 1.0)},
        "choices": {"look": ("none", "increase_contrast", "medium_contrast", "strong_contrast", "linear_contrast",
                             "lighter", "darker", "vintage", "cross_process", "negative")},
        "animatable": frozenset(),
    },
    "hsl_secondary": {
        "label": "HSL Secondary (adjust one colour range)",
        "defaults": {"colors": "reds", "hue_shift": 0.0, "sat_shift": 0.0, "intensity": 0.0, "strength": 1.0},
        "ranges": {"hue_shift": (-180.0, 180.0), "sat_shift": (-1.0, 1.0), "intensity": (-1.0, 1.0),
                   "strength": (0.0, 100.0)},
        "choices": {"colors": ("reds", "yellows", "greens", "cyans", "blues", "magentas", "skin (reds + yellows)")},
        "animatable": frozenset(),
    },
    "sharpen": {
        "label": "Sharpen",
        "defaults": {"amount": 0.3}, "ranges": {"amount": (0.0, 1.0)},
        "choices": {}, "animatable": frozenset(),
    },
    "vignette": {
        "label": "Vignette",
        "defaults": {"amount": 0.5, "size": 0.6, "softness": 0.4},
        "ranges": {"amount": (0.0, 1.0), "size": (0.0, 1.5), "softness": (0.01, 1.5)},
        "choices": {}, "animatable": frozenset(),
    },
    "grain": {
        "label": "Film Grain",
        "defaults": {"amount": 0.08, "size": 1.0}, "ranges": {"amount": (0.0, 0.5), "size": (1.0, 8.0)},
        "choices": {}, "animatable": frozenset(),
    },
    "glow": {
        "label": "Glow",
        "defaults": {"threshold": 0.7, "radius": 10.0, "intensity": 0.5},
        "ranges": {"threshold": (0.0, 0.95), "radius": (0.0, 30.0), "intensity": (0.0, 1.0)},
        "choices": {}, "animatable": frozenset(),
    },
    "shake": {
        "label": "Camera Shake",
        "defaults": {"amount": 8.0, "frequency": 6.0, "tilt": 0.0, "edges": "zoom"},
        "ranges": {"amount": (0.0, 200.0), "frequency": (0.2, 30.0), "tilt": (0.0, 15.0)},
        "choices": {"edges": ("zoom", "transparent")}, "animatable": frozenset(),
    },
    "denoise": {
        "label": "Video Denoise",
        "defaults": {"amount": 3.0}, "ranges": {"amount": (0.0, 10.0)},
        "choices": {}, "animatable": frozenset(),
    },
    "pixelate": {
        "label": "Pixelate (mosaic)",
        "defaults": {"block": 16.0}, "ranges": {"block": (0.0, 400.0)},
        "choices": {}, "animatable": frozenset(),
    },
    "lens": {
        "label": "Lens Distortion",
        "defaults": {"curvature": 0.2, "zoom": 1.0, "edges": "transparent"},
        "ranges": {"curvature": (-0.9, 0.9), "zoom": (0.5, 3.0)},
        "choices": {"edges": ("transparent", "zoom")}, "animatable": frozenset(),
    },
    "drop_shadow": {
        "label": "Drop Shadow",
        "defaults": {"distance": 12.0, "angle": 45.0, "blur": 8.0, "opacity": 0.6},
        "ranges": {"distance": (0.0, 400.0), "angle": (-180.0, 180.0), "blur": (0.0, 60.0), "opacity": (0.0, 1.0)},
        "choices": {}, "animatable": frozenset(),
    },
    "draw_on": {
        "label": "Draw On (reveal over time)",
        # Plan v2 B6 (section 6.5 row 6): a stroke, line, shape or title draws itself in. The layer's pixels show
        # up to the reveal's front, which moves across the box (canvas fractions, like a mask) in ``direction``
        # as ``progress`` goes 0 -> 1 (keyframe it; Editor.add_draw_on fits the box to the graphic and keys it
        # with a motion preset). "clockwise" / "counterclockwise" sweep around the box's centre (rings, circular
        # callouts); "from_centre" grows a circle out of it (a band opens from its centre line along its long side).
        # ``softness`` px soften the front. The reveal runs on
        # the drawn pixels (a raster trim path): a path's own drawing order is not followed.
        "defaults": {"progress": 1.0, "direction": "left_to_right", "x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0,
                     "softness": 4.0},
        "ranges": {"progress": (0.0, 1.0), "x": (-1.0, 1.0), "y": (-1.0, 1.0), "w": (0.001, 2.0), "h": (0.001, 2.0),
                   "softness": (0.0, 200.0)},
        "choices": {"direction": ("left_to_right", "right_to_left", "top_to_bottom", "bottom_to_top", "clockwise",
                                  "counterclockwise", "from_centre")},
        "animatable": frozenset({"progress"}),
    },
    "remove_logo": {
        "label": "Remove Static Logo",
        # Plan v2 B6 (section 6.5 row 13): FFmpeg's delogo fills the rectangle (canvas fractions) from the pixels
        # around it, so a still station logo or watermark disappears; ``show`` draws the rectangle's outline to
        # place it. Nothing is downloaded. A logo that moves needs a mask that moves with it (not this effect).
        "defaults": {"x": 0.8, "y": 0.05, "w": 0.15, "h": 0.1, "show": False},
        "ranges": {"x": (0.0, 1.0), "y": (0.0, 1.0), "w": (0.001, 1.0), "h": (0.001, 1.0)},
        "choices": {}, "animatable": frozenset(),
    },
    "xfade": {
        "label": "Transition (drawn by FFmpeg xfade)",
        # Plan v2 B4 (section 6.1, "about 30 exact transitions"): put on the INCOMING clip of a transition by
        # transitions.add_transition. From ``start_ms`` on the clip's effect clock (the clip's start when it was
        # added; the clock keeps running when the clip is cut for playback), for ``duration_ms``, the renderer
        # draws FFmpeg's own xfade ``transition`` between everything beneath the clip and the clip over it
        # (media_engine._xfade_layer), so the paused frame, playback and export agree. ``easing`` "ease_in_out"
        # uses an xfade custom expression with a slow start and end (only the kinds in transitions.EASED).
        "defaults": {"transition": "fade", "start_ms": 0, "duration_ms": 1000, "easing": "linear"},
        "ranges": {"start_ms": (-MAX_EFFECT_TIME_MS, MAX_EFFECT_TIME_MS), "duration_ms": (40, 10_000)},
        "choices": {"transition": XFADE_TRANSITIONS + BATCH_XFADE_TRANSITIONS, "easing": ("linear", "ease_in_out")},
        "animatable": frozenset(),
    },
}


def _numeric(value: object, label: str, lower: float, upper: float) -> None:
    if type(value) not in (int, float) or not lower <= value <= upper or not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number between {lower} and {upper}.")


def _identifier(value: object, label: str) -> None:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
        raise ValueError(f"Invalid {label}.")


def new_effect(kind: str) -> Effect:
    if not isinstance(kind, str) or kind not in EFFECT_SPECS:
        raise ValueError("This effect is not supported by this version of Cutroom Local.")
    return Effect(uuid4().hex, kind, params=deepcopy(EFFECT_SPECS[kind]["defaults"]))


def validate_effect(effect: Effect) -> None:
    if not isinstance(effect, Effect):
        raise ValueError("Invalid effect record.")
    _identifier(effect.id, "effect ID")
    if not isinstance(effect.kind, str) or effect.kind not in EFFECT_SPECS:
        raise ValueError("Unsupported effect type. This project requires another editor version.")
    if type(effect.enabled) is not bool:
        raise ValueError("Effect bypass must be on or off.")
    spec = EFFECT_SPECS[effect.kind]
    if not isinstance(effect.params, dict) or set(effect.params) - set(spec["defaults"]):
        raise ValueError("Invalid effect parameters.")
    effective = {**spec["defaults"], **effect.params}
    for name, bounds in spec["ranges"].items():
        _numeric(effective[name], f"{effect.kind}.{name}", *bounds)
    for name, choices in spec["choices"].items():
        if effective[name] not in choices:
            raise ValueError(f"Unsupported {effect.kind}.{name} value.")
    for name, default in spec["defaults"].items():
        if type(default) is bool and type(effective[name]) is not bool:
            raise ValueError(f"{effect.kind}.{name} must be on or off.")
    if effect.kind == "lut":
        path = effective["path"]
        if not isinstance(path, str) or len(path) > 4096 or "\0" in path:
            raise ValueError("The LUT path must be text.")
        if path and (not path.lower().endswith(".cube") or "'" in path):
            raise ValueError("Choose a .cube LUT file whose path has no apostrophe (').")
    if effect.kind == "crop" and (
        effective["left"] + effective["right"] >= 1 or effective["top"] + effective["bottom"] >= 1
    ):
        raise ValueError("Crop edges must leave a nonempty picture.")
    if not isinstance(effect.keyframes, dict) or set(effect.keyframes) - spec["animatable"]:
        raise ValueError("This effect parameter does not support animation.")
    for name, keyframes in effect.keyframes.items():
        if not isinstance(keyframes, list) or len(keyframes) > MAX_KEYFRAMES:
            raise ValueError("Invalid or excessive keyframe list.")
        last_time = -MAX_EFFECT_TIME_MS - 1
        for keyframe in keyframes:
            if not isinstance(keyframe, Keyframe):
                raise ValueError("Invalid keyframe record.")
            if type(keyframe.time_ms) is not int or not -MAX_EFFECT_TIME_MS <= keyframe.time_ms <= MAX_EFFECT_TIME_MS:
                raise ValueError("Keyframe time is outside the supported range.")
            if keyframe.time_ms <= last_time:
                raise ValueError("Keyframes must be ordered with unique timestamps.")
            last_time = keyframe.time_ms
            _numeric(keyframe.value, f"{effect.kind}.{name} keyframe", *spec["ranges"][name])
            if not isinstance(keyframe.interpolation, str) or keyframe.interpolation not in INTERPOLATIONS:
                raise ValueError("Unsupported keyframe interpolation.")
            validate_curve(keyframe.curve)
    if effect.rig is not None:
        from effect_packages import validate_rig  # The package / link / expression record (effect_packages.py).
        validate_rig(effect.rig, effect.kind)


def validate_effects(effects: list[Effect]) -> None:
    if not isinstance(effects, list) or len(effects) > MAX_EFFECTS:
        raise ValueError("A clip can contain at most 100 effects.")
    identifiers = set()
    for effect in effects:
        validate_effect(effect)
        if effect.id in identifiers:
            raise ValueError("Duplicate effect ID on a clip.")
        identifiers.add(effect.id)


GRAPHIC_KINDS = frozenset({"text", "rectangle", "ellipse", "null", "path", "composition", "adjustment", "noise",
                           "particles", "image", "lottie", "motion_overlay"})


def validate_graphic(graphic: Graphic, *, validate_nested=True) -> None:
    if not isinstance(graphic, Graphic) or not isinstance(graphic.kind, str) or graphic.kind not in GRAPHIC_KINDS:
        raise ValueError("Unsupported graphic type.")
    if graphic.kind == "motion_overlay":
        # The plan's own data; its asset files are checked when it is drawn (a moved asset never stops a load).
        from overlay_renderer import OverlayPlanError, validate_plan
        try:
            validate_plan(graphic.overlay, check_files=False)
        except OverlayPlanError as error:
            raise ValueError(f"The motion overlay is not valid: {error}") from None
    elif graphic.overlay is not None:
        raise ValueError("Only a motion overlay graphic carries an overlay plan.")
    if graphic.kind == "lottie":
        from lottie_import import validate_record
        validate_record(graphic.lottie)
    elif graphic.lottie is not None:
        raise ValueError("Only a Lottie graphic carries a Lottie record.")
    if graphic.kind == "image" and (not isinstance(graphic.text, str) or not graphic.text.strip()
                                    or len(graphic.text) > 1024):
        # A picture file drawn in the graphic's box (Brand Kit logos and watermarks): its path is the graphic's text.
        raise ValueError("A picture graphic needs the picture file's path.")
    _numeric(graphic.noise_scale, "Noise scale", 4, 4096)
    if type(graphic.noise_octaves) is not int or not 1 <= graphic.noise_octaves <= 8:
        raise ValueError("Noise octaves must be a whole number from 1 to 8.")
    if type(graphic.noise_seed) is not int or not 0 <= graphic.noise_seed <= 1_000_000_000:
        raise ValueError("Noise seed must be a whole number from 0 to 1,000,000,000.")
    _numeric(graphic.noise_speed, "Noise drift", -4096, 4096)
    _numeric(graphic.noise_evolution, "Noise evolution", 0, 20)
    if type(graphic.particle_count) is not int or not 1 <= graphic.particle_count <= 5000:
        raise ValueError("Particle count must be a whole number from 1 to 5000.")
    _numeric(graphic.particle_size, "Particle size", 0.5, 512)
    _numeric(graphic.particle_speed, "Particle speed", -4096, 4096)
    _numeric(graphic.particle_gravity, "Particle gravity", -4096, 4096)
    _numeric(graphic.particle_spread, "Particle spread", 0, 1)
    _numeric(graphic.particle_life, "Particle life", 0.1, 60)
    if type(graphic.particle_seed) is not int or not 0 <= graphic.particle_seed <= 1_000_000_000:
        raise ValueError("Particle seed must be a whole number from 0 to 1,000,000,000.")
    if not isinstance(graphic.path_keyframes, list) or len(graphic.path_keyframes) > 500:
        raise ValueError("Path keyframes are a list of up to 500 [time_ms, nodes] entries.")
    previous_time = -1
    for entry in graphic.path_keyframes:
        if (not isinstance(entry, list) or len(entry) != 2 or type(entry[0]) is not int
                or not 0 <= entry[0] <= MAX_TIME_MS or entry[0] <= previous_time):
            raise ValueError("Path keyframes are [time_ms, nodes] entries in increasing time order.")
        previous_time = entry[0]
        nodes = entry[1]
        if not isinstance(nodes, list) or len(nodes) != len(graphic.path_points):
            raise ValueError("Every path keyframe needs the same number of nodes as the path.")
        for point in nodes:
            if not isinstance(point, list) or len(point) != 6:
                raise ValueError("Each path node needs X/Y and incoming/outgoing handle X/Y coordinates.")
            for value in point:
                _numeric(value, "Normalized path coordinate", -4, 4)
    if graphic.kind == "null" and (graphic.background or graphic.text):
        raise ValueError("A null layer is transparent and contains no text/background.")
    if graphic.kind == "adjustment" and (graphic.background or graphic.text):
        raise ValueError("An adjustment layer has no text/background; its effects change the layers below.")
    if graphic.kind == "composition":
        if not isinstance(graphic.composition, dict):
            raise ValueError("A composition needs an editable embedded project.")
        if validate_nested:
            from composition_data import checked_project
            checked_project(graphic.composition)
    elif graphic.composition is not None:
        raise ValueError("Only a composition contains an embedded project.")
    if graphic.template is not None:
        record = graphic.template
        if (graphic.kind != "composition" or not isinstance(record, dict) or not isinstance(record.get("id"), str)
                or not record["id"] or not isinstance(record.get("values"), dict)):
            raise ValueError("Only a composition made from a template carries its template record (id and values).")
    if not isinstance(graphic.text, str) or len(graphic.text) > 10_000 or "\0" in graphic.text:
        raise ValueError("Graphic text must contain at most 10,000 characters and no nulls.")
    for name in ("x", "y"):
        _numeric(getattr(graphic, name), f"Graphic {name}", -32768, 32768)
    for name in ("width", "height"):
        _numeric(getattr(graphic, name), f"Graphic {name}", 1, 16384)
    _numeric(graphic.font_size, "Font size", 1, 1000)
    for name in ("color", "background"):
        value = getattr(graphic, name)
        if name == "background" and value == "":
            continue
        if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            raise ValueError(f"Graphic {name} must be an RGB hex color.")
    if not isinstance(graphic.font_family, str) or not graphic.font_family or len(graphic.font_family) > 256 or "\0" in graphic.font_family:
        raise ValueError("Invalid graphic font family.")
    if type(graphic.bold) is not bool or not isinstance(graphic.alignment, str) or graphic.alignment not in {"left", "center", "right"}:
        raise ValueError("Invalid graphic text styling.")
    for value in (graphic.italic, graphic.underline, graphic.fill_enabled, graphic.path_closed):
        if type(value) is not bool:
            raise ValueError("Invalid text/path style flags.")
    _numeric(graphic.letter_spacing, "Letter spacing", -100, 1000)
    _numeric(graphic.stroke_width, "Stroke width", 0, 200)
    if not isinstance(graphic.gradient_color, str) or (
            graphic.gradient_color and not re.fullmatch(r"#[0-9a-fA-F]{6}", graphic.gradient_color)):
        raise ValueError("Gradient color must be empty (solid fill) or an RGB hex color.")
    _numeric(graphic.gradient_angle, "Gradient angle", -360, 360)
    _numeric(graphic.reveal_cps, "Reveal speed", 0, 200)
    if not isinstance(graphic.stroke_color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", graphic.stroke_color):
        raise ValueError("Stroke color must be an RGB hex color.")
    if not isinstance(graphic.highlight_color, str) or (
            graphic.highlight_color and not re.fullmatch(r"#[0-9a-fA-F]{6}", graphic.highlight_color)):
        raise ValueError("Highlight color must be empty (off) or an RGB hex color.")
    if graphic.highlight_animation not in HIGHLIGHT_ANIMATIONS:
        raise ValueError("Spoken-word animation must be none, pop, bounce or grow.")
    if not isinstance(graphic.word_times, list) or len(graphic.word_times) > 2000:
        raise ValueError("Word times are a list of up to 2000 [start_ms, end_ms] pairs.")
    previous = 0
    for pair in graphic.word_times:
        if (not isinstance(pair, list) or len(pair) != 2 or any(type(v) is not int for v in pair)
                or not 0 <= pair[0] <= pair[1] <= MAX_TIME_MS or pair[0] < previous):
            raise ValueError("Word times are whole-millisecond [start, end] pairs in order.")
        previous = pair[0]
    if graphic.word_times and len(graphic.word_times) != len(graphic.text.split()):
        raise ValueError("Give one [start, end] pair per word of the text.")
    if (not isinstance(graphic.emphasis_words, list) or len(graphic.emphasis_words) > MAX_EMPHASIS_WORDS
            or any(not isinstance(word, str) or not word or len(word) > 200 or word.split() != [word]
                   for word in graphic.emphasis_words)):
        raise ValueError(f"Emphasised words are a list of up to {MAX_EMPHASIS_WORDS} single words.")
    if not isinstance(graphic.emphasis_color, str) or (
            graphic.emphasis_color and not re.fullmatch(r"#[0-9a-fA-F]{6}", graphic.emphasis_color)):
        raise ValueError("Emphasis colour must be empty (the text colour) or an RGB hex colour.")
    if not isinstance(graphic.emphasis_font, str) or len(graphic.emphasis_font) > 100:
        raise ValueError("The key words' font must be empty (the caption's font) or a font name.")
    if type(graphic.emphasis_scale) not in (int, float) or not 1.0 <= graphic.emphasis_scale <= 3.0:
        raise ValueError("The key words' size must be from 1 to 3 times the caption's size.")
    _validate_caption_style_fields(graphic)
    if not isinstance(graphic.path_points, list) or len(graphic.path_points) > 256:
        raise ValueError("A vector path supports at most 256 editable nodes.")
    if graphic.kind == "path" and len(graphic.path_points) < 2:
        raise ValueError("A vector path needs at least two nodes.")
    for point in graphic.path_points:
        if not isinstance(point, list) or len(point) != 6:
            raise ValueError("Each path node needs X/Y and incoming/outgoing handle X/Y coordinates.")
        for value in point:
            _numeric(value, "Normalized path coordinate", -4, 4)


def _validate_caption_style_fields(graphic) -> None:
    """The caption-style fields of a Graphic (all_caps, box, shadow, highlight style, key-word gradient)."""
    if type(graphic.all_caps) is not bool or type(graphic.stroke_outside) is not bool:
        raise ValueError("All capitals and the outside outline are on or off.")
    if graphic.box_style not in BOX_STYLES:
        raise ValueError("The box is drawn behind the whole box, each line or each word.")
    _numeric(graphic.box_opacity, "Box opacity", 0.05, 1)
    for name, label in (("shadow_color", "Shadow colour"), ("emphasis_gradient", "Key-word gradient colour")):
        value = getattr(graphic, name)
        if not isinstance(value, str) or (value and not re.fullmatch(r"#[0-9a-fA-F]{6}", value)):
            raise ValueError(f"{label} must be empty (off) or an RGB hex colour.")
    _numeric(graphic.shadow_blur, "Shadow blur", 0, 200)
    _numeric(graphic.emphasis_glow, "Key-word glow", 0, 200)
    _numeric(graphic.shadow_dx, "Shadow move", -500, 500)
    _numeric(graphic.shadow_dy, "Shadow move", -500, 500)
    _numeric(graphic.shadow_opacity, "Shadow opacity", 0, 1)
    if graphic.highlight_style not in HIGHLIGHT_STYLES:
        raise ValueError("The spoken word is lit by its colour or by a box behind it.")
    if not isinstance(graphic.caption_style, str) or len(graphic.caption_style) > 64:
        raise ValueError("A caption style is named by its id (at most 64 characters).")


def white_balance_from_neutral(sample, current=None) -> dict[str, float]:
    """Gains that turn the sampled (r, g, b) - as displayed with the ``current``
    gains applied - into a neutral grey of the same brightness: each channel is
    scaled towards the channels' mean. Clamped to the effect's ranges."""
    low, high = EFFECT_SPECS["white_balance"]["ranges"]["red"]
    current = current or EFFECT_SPECS["white_balance"]["defaults"]
    channels = [max(1.0, float(value)) for value in sample[:3]]
    mean = sum(channels) / 3
    gains = {}
    for name, value in zip(("red", "green", "blue"), channels):
        gains[name] = round(max(low, min(high, float(current[name]) * mean / value)), 4)
    return gains


def effect_value(effect: Effect, parameter: str, time_ms: int | float) -> Any:
    """Sample animation; a key's mode describes its outgoing segment."""
    if effect.kind not in EFFECT_SPECS or parameter not in EFFECT_SPECS[effect.kind]["defaults"]:
        raise ValueError("Unknown effect parameter.")
    keys = effect.keyframes.get(parameter, [])
    if not keys:
        return effect.params.get(parameter, EFFECT_SPECS[effect.kind]["defaults"][parameter])
    if time_ms <= keys[0].time_ms:
        return keys[0].value
    for left, right in zip(keys, keys[1:]):
        if time_ms < right.time_ms:
            if left.interpolation == "hold":
                return left.value
            fraction = (time_ms - left.time_ms) / (right.time_ms - left.time_ms)
            if left.interpolation == "ease_in_out":
                fraction = fraction * fraction * (3 - 2 * fraction)
            elif left.interpolation == "cubic":
                fraction = easing_progress(fraction, left.curve)
            return left.value + (right.value - left.value) * fraction
    return keys[-1].value


def keyframes_from_preset(name: str, from_value: float, to_value: float, start_ms: int,
                          duration_ms: int | None = None) -> list[Keyframe]:
    """Two keyframes that move a parameter with a named motion preset (easing.MOTION_PRESETS: Enter, Exit, Move,
    Back-out; the overshoot and plain presets too): the first key's cubic segment carries the preset's curve."""
    from easing import preset_keys
    return [Keyframe(time_ms, value, interpolation, curve)
            for time_ms, value, interpolation, curve in preset_keys(name, from_value, to_value, start_ms, duration_ms)]


def effect_from_dict(data: dict[str, Any]) -> Effect:
    if not isinstance(data, dict) or set(data) - {item.name for item in fields(Effect)}:
        raise ValueError("Invalid effect data.")
    record = deepcopy(data)
    if "keyframes" in record:
        if not isinstance(record["keyframes"], dict):
            raise ValueError("Invalid effect keyframes.")
        converted = {}
        for name, values in record["keyframes"].items():
            if not isinstance(values, list):
                raise ValueError("Invalid keyframe list.")
            try:
                converted[name] = [Keyframe(**value) for value in values]
            except (TypeError, ValueError) as error:
                raise ValueError("Invalid keyframe data.") from error
        record["keyframes"] = converted
    try:
        effect = Effect(**record)
    except TypeError as error:
        raise ValueError("Incomplete effect data.") from error
    validate_effect(effect)
    return effect


def graphic_from_dict(data: dict[str, Any], *, validate_nested=True) -> Graphic:
    if not isinstance(data, dict) or set(data) - {item.name for item in fields(Graphic)}:
        raise ValueError("Invalid graphic data.")
    try:
        graphic = Graphic(**data)
    except TypeError as error:
        raise ValueError("Invalid graphic data.") from error
    validate_graphic(graphic, validate_nested=validate_nested)
    return graphic
