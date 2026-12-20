"""Auto colour for the edit's own crafts (the owner's review of 18 Nov 2026, step e): a real correction AND a grade on
the FOOTAGE, not only on the graphics.

Correction - the colour cast is judged from things that should be neutral, as an editor does:
  - the neutral patch: the brightest pixels that are not burnt out and not strongly coloured (his white turban, a
    white cloth or wall). Its colour IS the light's colour, so the gains that make it grey take the cast out.
    It counts only when it is big enough, even (one thing, not a mix), the same in every sampled frame and lies on
    the warm-cool line of real light (a green or purple "white" is not a light's cast, it is a coloured thing).
  - skin confirms it: after the correction his skin must still look like skin (its hue in SKIN_HUE). If it would
    not, the reading is not sure.
  - not sure (no neutral patch, or skin disagrees): the whole frame's average (grey world) is the only clue, and the
    correction is partial (UNSURE_STRENGTH, only for a moderate cast) - a warm wall or a brown coat pulls the
    average, so a full correction from it would turn a white turban blue (measured on IMG_7232: the average asked
    for R 0.93 / B 1.08 while his turban was already neutral).
  - sure: SURE_STRENGTH of the way (a white cloth may itself be a little cream).
Measured 20 Nov 2026 on the owner's clips (frames at 25 / 50 / 75 %): IMG_7230 / 7232 / 7233 have a neutral turban
(R/G/B within 2 %) - nothing to correct; IMG_7188 has a strong warm cast (turban 247/224/168: gains R 0.90, B 1.33).

Grade - a look on the footage, gentle, skin natural (GRADES): warm, cool, cinematic (teal shadows, warm
highlights), calm (soft, a little faded), moody and vivid, plus "natural" (a little more contrast and colour) when
a grade is asked without a look. Chosen from the owner's words first ("cinematic", "warm", "cool", "calm",
"colorgrade"), then the design's mood / energy, then the motion look of the animations. fit_grade() checks the
grade on his skin pixels and halves it when the skin's hue would move more than SKIN_SHIFT degrees.

The pictures are the paused-frame renders of the clip alone with its effects bypassed (shot_match's path), so the
numbers are the ones the Color Wheels / Basic Color effects then work on. NumPy only; Qt's QImage reads the PNG.
"""

from __future__ import annotations

import math
from pathlib import Path
import re
import tempfile

SAMPLE_HEIGHT = 320          # The sampled frames' height (px): enough for a turban, quick to render.
SAMPLE_AT = (0.25, 0.5, 0.75)  # Where in the clip the frames are sampled.
LUMA = (0.2126, 0.7152, 0.0722)
BRIGHT_SHARE = 0.03          # The neutral patch: the brightest 3 % of the usable pixels ...
USABLE_LUMA = 0.5            # ... (at least this bright, not burnt out, not strongly coloured)
BURNT = 0.985
NEUTRAL_SAT = 0.40           # A white thing under a strong cast is at most this saturated (IMG_7188: 0.32).
MIN_PATCH_SHARE = 0.002      # The patch covers at least this share of the frame.
EVEN = 0.06                  # Its pixels' colour (R/G, B/G) varies at most this much: one thing, not a mix.
AGREE = 0.04                 # The frames' patches agree within this (gain).
OFF_AXIS = 0.05              # Green / magenta allowed off the warm-cool line of real light.
MIN_CAST = 0.03              # A smaller cast is left alone (already neutral).
SURE_MAX = 0.45              # A "white" needing more than this is not a cast (a coloured lamp, a painted wall).
SURE_STRENGTH = 0.9
UNSURE_STRENGTH = 0.5        # Not sure: half of the cast taken out ...
UNSURE_RANGE = (0.03, 0.25)  # ... and only a moderate cast (a stronger one is the scene's own colour: a sunset).
SKIN_HUE = (8.0, 38.0)       # Skin under neutral light: measured 21-24 degrees on his IMG_7230 / 7232 / 7233.
SKIN_SHIFT = 6.0             # A grade may move the skin's hue at most this much (degrees; a warm grade on his
                             # face: +4.2, a cool one: -6.9) and keep it in SKIN_HUE, else it is halved.
SKIN_MIN = 300               # Skin pixels needed (of all sampled frames) before skin is used as a check.
SKIN_KEEP = 4000             # Skin pixels kept with a reading (for the grade's check).


def _np():
    import numpy
    return numpy


# ----------------------------------------------------------------------------- pixels
def pixels(path):
    """A PNG as an (h, w, 3) float array 0..1 (sRGB-encoded, as the effects see it)."""
    np = _np()
    from PySide6.QtGui import QImage
    image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
    if image.isNull():
        raise ValueError(f"The frame {Path(path).name} could not be read.")
    raw = np.frombuffer(bytes(image.constBits()), dtype=np.uint8).reshape(image.height(), image.bytesPerLine())
    return raw[:, :image.width() * 3].reshape(image.height(), image.width(), 3).astype(np.float64) / 255.0


def clip_frames(project, clip_id: str, *, cancel_event=None) -> list:
    """The clip alone as shot (effects bypassed) at SAMPLE_AT of its length, as pixel arrays."""
    import media_engine as engine
    import shot_match
    snapshot, clip = shot_match._solo(project, clip_id)
    frames = []
    with tempfile.TemporaryDirectory(prefix="cutroom-colour-") as folder:
        for index, share in enumerate(SAMPLE_AT):
            at = clip.start_ms + min(clip.duration_ms - 1, int(clip.duration_ms * share))
            path = engine.render_frame(snapshot, at, Path(folder) / f"frame{index}.png",
                                       height=min(SAMPLE_HEIGHT, project.height), bypass_effects=True,
                                       cancel_event=cancel_event)
            frames.append(pixels(path))
    return frames


def _flat(frame):
    return _np().asarray(frame, dtype=float).reshape(-1, 3)


def hue_sat(rgb):
    """(hue in degrees, -180..180 around red; saturation 0..1) of (n, 3) pixels."""
    np = _np()
    top, low = rgb.max(axis=1), rgb.min(axis=1)
    spread = np.maximum(top - low, 1e-6)
    red, green, blue = rgb[:, 0], rgb[:, 1], rgb[:, 2]
    hue = np.where(top == red, ((green - blue) / spread) % 6,
                   np.where(top == green, (blue - red) / spread + 2, (red - green) / spread + 4)) * 60.0
    hue = np.where(hue > 180, hue - 360, hue)
    return hue, np.where(top > 0, (top - low) / np.maximum(top, 1e-6), 0.0)


# ----------------------------------------------------------------------------- the cast
def neutral_patch(frame) -> dict | None:
    """The frame's neutral patch: {"rgb", "share", "gains" (r, g, b) that make it grey} or None."""
    np = _np()
    rgb = _flat(frame)
    if not len(rgb):
        return None
    luma = rgb @ np.array(LUMA)
    _hue, sat = hue_sat(rgb)
    usable = (luma >= USABLE_LUMA) & (rgb.max(axis=1) < BURNT) & (sat <= NEUTRAL_SAT)
    if usable.sum() < MIN_PATCH_SHARE * len(rgb):
        return None
    bright = luma[usable]
    top = rgb[usable][bright >= np.percentile(bright, 100 * (1 - BRIGHT_SHARE))]
    if len(top) < MIN_PATCH_SHARE * len(rgb):
        return None
    green = np.maximum(top[:, 1], 1e-6)
    if max(float(np.std(top[:, 0] / green)), float(np.std(top[:, 2] / green))) > EVEN:
        return None
    middle = np.median(top, axis=0)
    gains = (float(middle[1] / max(middle[0], 1e-6)), 1.0, float(middle[1] / max(middle[2], 1e-6)))
    return {"rgb": [round(float(value) * 255, 1) for value in middle], "share": round(len(top) / len(rgb), 4),
            "gains": gains}


def plausible(gains) -> bool:
    """Whether gains are a light's cast: on the warm-cool line (red and blue opposite), little green / magenta."""
    red, blue = gains[0] - 1.0, gains[2] - 1.0
    return red * blue <= 0 or min(abs(red), abs(blue)) <= OFF_AXIS


def cast_of(gains) -> float:
    return max(abs(value - 1.0) for value in gains)


def grey_world(frames):
    np = _np()
    means = np.mean([_flat(frame).mean(axis=0) for frame in frames], axis=0)
    target = float(means.mean())
    if target < 0.02:
        return None
    return tuple(float(min(4.0, max(0.25, target / max(value, 1e-3)))) for value in means)


def apply_gains(rgb, gains):
    np = _np()
    return np.clip(np.asarray(rgb, dtype=float) * np.asarray(gains, dtype=float), 0.0, 1.0)


def skin(rgb):
    """The skin-like pixels of (n, 3) pixels: warm, moderately saturated, not dark, not burnt."""
    np = _np()
    luma = rgb @ np.array(LUMA)
    hue, sat = hue_sat(rgb)
    keep = ((luma > 0.30) & (luma < 0.90) & (sat > 0.15) & (sat < 0.70) & (hue > -10) & (hue < 50)
            & (rgb[:, 0] > rgb[:, 1]))
    return rgb[keep]


def median_hue(rgb) -> float | None:
    np = _np()
    if len(rgb) < SKIN_MIN:
        return None
    hue, _sat = hue_sat(rgb)
    return round(float(np.median(hue)), 1)


def _scaled(gains, strength: float):
    return tuple(1.0 + (value - 1.0) * strength for value in gains)


def patch_error(rgb, gains=(1.0, 1.0, 1.0)) -> float:
    """How far the neutral patch is from grey (8-bit levels: the largest of |R-G| and |B-G|)."""
    red, green, blue = (min(255.0, value * gain) for value, gain in zip(rgb, gains))
    return round(max(abs(red - green), abs(blue - green)), 1)


def read_frames(frames) -> dict:
    """The cast of a clip from its sampled frames: {"gain_r", "gain_g", "gain_b" (the FULL correction), "source"
    ("neutral" / "grey world" / ""), "sure", "cast", "strength" (the share to take out; 0 = leave it), "why" (one
    plain sentence), "neutral_rgb", "error_before", "error_after", "skin_before", "skin_after", "skin" (pixels
    for the grade's check)}."""
    np = _np()
    frames = [frame for frame in frames if frame is not None]
    reading = {"gain_r": 1.0, "gain_g": 1.0, "gain_b": 1.0, "source": "", "sure": False, "cast": 0.0,
               "strength": 0.0, "why": "The frames could not be read.", "neutral_rgb": None, "error_before": None,
               "error_after": None, "skin_before": None, "skin_after": None, "skin": None}
    if not frames:
        return reading
    everything = np.concatenate([_flat(frame) for frame in frames])
    patches = [neutral_patch(frame) for frame in frames]
    found = [patch for patch in patches if patch is not None]
    gains, source, sure = None, "", False
    people = skin(everything)
    if len(found) * 2 >= len(frames) and found:
        middle = tuple(float(np.median([patch["gains"][index] for patch in found])) for index in range(3))
        agree = all(abs(patch["gains"][index] - middle[index]) <= AGREE for patch in found for index in (0, 2))
        # The "white" must not be the face itself: with no white thing, a bright face can be the brightest calm
        # colour; taking it out would leave no skin at all in the picture.
        face = len(people) >= SKIN_MIN and len(skin(apply_gains(everything, _scaled(middle, SURE_STRENGTH)))) \
            < SKIN_MIN
        if agree and plausible(middle) and cast_of(middle) <= SURE_MAX and not face:
            gains, source, sure = middle, "neutral", True
            rgb = [float(np.median([patch["rgb"][index] for patch in found])) for index in range(3)]
            reading["neutral_rgb"] = [round(value, 1) for value in rgb]
            reading["error_before"] = patch_error(rgb)
    if gains is None:
        gains, source = grey_world(frames), "grey world"
        if gains is None:
            reading["why"] = "The picture is too dark to judge its colour."
            return reading
    cast = cast_of(gains)
    reading.update(gain_r=round(gains[0], 4), gain_g=round(gains[1], 4), gain_b=round(gains[2], 4), source=source,
                   cast=round(cast, 4))
    reading["skin_before"] = median_hue(people)
    if sure and cast < MIN_CAST:
        reading.update(sure=True, strength=0.0, error_after=reading["error_before"],
                       skin_after=reading["skin_before"], skin=_kept(people),
                       why=f"White in the picture is already neutral (cast {cast:.2f}): no correction.")
        return reading
    strength = SURE_STRENGTH if sure else UNSURE_STRENGTH
    corrected = apply_gains(everything, _scaled(gains, strength))
    after = median_hue(skin(corrected))
    if sure and after is not None and not SKIN_HUE[0] <= after <= SKIN_HUE[1]:
        sure, strength = False, UNSURE_STRENGTH  # The skin disagrees: correct partly.
        corrected = apply_gains(everything, _scaled(gains, strength))
        after = median_hue(skin(corrected))
    if not sure and not UNSURE_RANGE[0] <= cast <= UNSURE_RANGE[1]:
        reading.update(strength=0.0, skin_after=reading["skin_before"], skin=_kept(people),
                       why=(f"No white or neutral thing was found and the average colour is "
                            f"{'too strong' if cast > UNSURE_RANGE[1] else 'already close to neutral'} "
                            f"(cast {cast:.2f}): the colour is left as it is."))
        return reading
    if not sure and after is not None and reading["skin_before"] is not None \
            and not SKIN_HUE[0] <= after <= SKIN_HUE[1] and SKIN_HUE[0] <= reading["skin_before"] <= SKIN_HUE[1]:
        reading.update(strength=0.0, skin_after=reading["skin_before"], skin=_kept(people),
                       why="A correction from the average colour would make the skin look wrong: left as it is.")
        return reading
    reading.update(sure=sure, strength=strength, skin_after=after, skin=_kept(skin(corrected)))
    if reading["neutral_rgb"] is not None:
        reading["error_after"] = patch_error(reading["neutral_rgb"], _scaled(gains, strength))
    reading["why"] = (f"White in the picture shows a colour cast of {cast:.2f}: {round(strength * 100)} % of it "
                      "taken out." if sure else
                      f"No sure neutral (white) thing: {round(strength * 100)} % of the average cast ({cast:.2f}) "
                      "taken out. Claude may confirm the colour from the frames.")
    return reading


def _kept(rgb):
    np = _np()
    if rgb is None or not len(rgb):
        return None
    step = max(1, len(rgb) // SKIN_KEEP)
    return np.asarray(rgb[::step][:SKIN_KEEP])


def read_clip(project, clip_id: str, *, cancel_event=None) -> dict:
    """read_frames() of the clip's sampled frames (renders: run on a worker)."""
    return read_frames(clip_frames(project, clip_id, cancel_event=cancel_event))


def correction(reading) -> dict | None:
    """The Color Wheels values (effect.color_match) for a reading: its strength of the full gains; None when there
    is nothing to correct."""
    try:
        strength = float(reading.get("strength", 0.0))
        gains = [float(reading[f"gain_{name}"]) for name in "rgb"]
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    if strength <= 0 or not all(math.isfinite(value) for value in gains):
        return None
    result = {}
    for name, value in zip("rgb", gains):
        result[f"gain_{name}"] = round(1.0 + (value - 1.0) * strength, 4)
        result[f"lift_{name}"] = 0.0
        result[f"gamma_{name}"] = 1.0
    return result


# ----------------------------------------------------------------------------- the grade
# Each grade: Color Wheels values (split toning: lift = the shadows, gain = the highlights) and Basic Color values
# (held to craft_steps.LOOK_LIMITS). Gentle on purpose: the face stays natural; looked at on the owner's frames.
GRADES = {
    "natural": {"title": "a clean, richer picture (more contrast and colour)",
                "wheels": {"gamma_r": 1.03, "gamma_g": 1.03, "gamma_b": 1.03},
                "color": {"contrast": 1.1, "saturation": 1.12}},
    "warm": {"title": "a warm, golden look",
             "wheels": {"lift_b": -0.02, "gain_b": 0.96},
             "color": {"temperature": 0.12, "contrast": 1.04, "saturation": 1.06}},
    "cool": {"title": "a cool, clean look",
             "wheels": {"lift_b": 0.03, "lift_r": -0.015, "gain_b": 1.02},
             "color": {"temperature": -0.12, "contrast": 1.05, "saturation": 0.97}},
    "cinematic": {"title": "a cinematic look (teal shadows, warm highlights, more contrast)",
                  "wheels": {"lift_r": -0.03, "lift_g": 0.005, "lift_b": 0.05, "gain_r": 1.02, "gain_b": 0.95},
                  "color": {"contrast": 1.1, "saturation": 0.92}},
    "calm": {"title": "a calm, soft look (gentle contrast, softer colour)",
             "wheels": {"lift_r": 0.045, "lift_g": 0.045, "lift_b": 0.05},
             "color": {"temperature": 0.04, "contrast": 0.93, "saturation": 0.88}},
    "moody": {"title": "a moody, serious look (deeper shadows, less colour)",
              "wheels": {"lift_b": 0.02, "gamma_r": 0.94, "gamma_g": 0.94, "gamma_b": 0.94},
              "color": {"exposure": -0.08, "temperature": -0.04, "contrast": 1.12, "saturation": 0.85}},
    "vivid": {"title": "a bright, vivid look",
              "wheels": {}, "color": {"exposure": 0.03, "temperature": 0.03, "contrast": 1.06, "saturation": 1.15}},
}
# The owner's words for a look (English, Roman Urdu, Urdu), first match in this order wins.
LOOK_WORDS = (
    ("cinematic", r"cinemat\w*|\bfilm(ic|y)?\b|movie\s*(look|style)|teal\s*(and|&|-)?\s*orange|سینمیٹک|فلمی"),
    ("warm", r"\bwarm\w*|golden|garam|گرم"),
    ("cool", r"\bcool(er)?\s+(tone\w*|look|colou?rs?|grade|blue)|\bcold\b|\bbluish\b|\bblue\s+(tone\w*|look|grade)"
             r"|thanda|ٹھنڈ\w*"),
    ("moody", r"\bmoody\b|dramatic|\bdark\s+(look|grade|tone\w*)"),
    ("vivid", r"vivid|vibrant|colou?rful|punchy\s+colou?rs?|bright\s+colou?rs?|pop(ping)?\s+colou?rs?|rangeen|رنگین"),
    ("calm", r"\bcalm\w*|\bsoft\s+(colou?rs?|look)|pastel|peaceful|sukoon|پرسکون|سکون"),
)
_LOOK_WORDS = tuple((name, re.compile(pattern, re.IGNORECASE)) for name, pattern in LOOK_WORDS)
# The owner's words asking for a grade ("colorgrade the videos" was read by nothing before, 20 Nov 2026).
GRADE_WORDS = re.compile(r"colou?r\s*-?\s*grad\w*|\bgrad(e|ed|ing)\b|colou?r\s*correct\w*|colou?ring|\bluts?\b"
                         r"|\brang(at)?\b|رنگ", re.IGNORECASE)
MOOD_GRADES = {"warm": "warm", "joyful": "vivid", "serious": "moody"}
ENERGY_GRADES = {"calm": "calm", "high": "vivid"}
# The animations' motion look (motion_look.LOOKS) -> the grade that sits with it.
LOOK_GRADES = {"warm_orange": "warm", "glass_blue": "cool", "mono_gold": "cinematic", "fresh_green": "calm",
               "clean_cards": "vivid"}


def look_in_words(text: str) -> str:
    """The look the owner's words name ("" for none)."""
    for name, pattern in _LOOK_WORDS:
        if pattern.search(str(text or "")):
            return name
    return ""


def grade_asked(text: str) -> bool:
    """Whether the owner's words ask for a colour grade (or name a look)."""
    return bool(GRADE_WORDS.search(str(text or ""))) or bool(look_in_words(text))


def choose_grade(text: str = "", mood: str = "", energy: str = "", look: str = "", *, asked: bool = False,
                 chosen: str = "") -> tuple[str, str]:
    """(grade name, why) - the owner's words first, then the grade the editor ``chosen`` for this footage (the
    design's), then the design's mood, the animations' motion look, the energy; "natural" when a grade is asked
    without a look; ("", "") when nothing asks for one."""
    named = look_in_words(text)
    if named:
        return named, "your words name it"
    if not asked:
        return "", ""
    if chosen in GRADES:
        return chosen, "the editor chose it for this footage"
    if mood in MOOD_GRADES:
        return MOOD_GRADES[mood], f"the edit's mood is {mood}"
    if look in LOOK_GRADES:
        return LOOK_GRADES[look], "it suits the animations' colours"
    if energy in ENERGY_GRADES:
        return ENERGY_GRADES[energy], f"the edit's energy is {energy}"
    return "natural", "no look was named, so a clean, natural grade"


def wheels_values(partial: dict) -> dict:
    """Full Color Wheels values from a grade's partial ones (lift 0, gamma 1, gain 1 elsewhere)."""
    values = {f"{stage}_{channel}": (0.0 if stage == "lift" else 1.0)
              for stage in ("lift", "gamma", "gain") for channel in "rgb"}
    values.update({key: float(value) for key, value in (partial or {}).items()})
    return values


def simulate(rgb, wheels=None, color=None):
    """(n, 3) pixels through Color Wheels then Basic Color, as media_engine renders them (its formulas)."""
    np = _np()
    out = np.asarray(rgb, dtype=float).copy()
    if wheels:
        values = wheels_values(wheels)
        for index, channel in enumerate("rgb"):
            graded = np.clip(out[:, index] * values[f"gain_{channel}"]
                             + values[f"lift_{channel}"] * (1 - out[:, index]), 0, 1)
            out[:, index] = graded ** (1 / values[f"gamma_{channel}"])
    if color:
        exposure = float(color.get("exposure", 0.0))
        temperature = float(color.get("temperature", 0.0))
        contrast = float(color.get("contrast", 1.0))
        saturation = float(color.get("saturation", 1.0))
        gain = 2 ** exposure
        gains = (gain * (1 + temperature * 0.25), gain, gain * (1 - temperature * 0.25))
        rows, biases = [], []
        for output in range(3):
            weights = [(saturation if index == output else 0) + (1 - saturation) * LUMA[index] for index in range(3)]
            rows.append([weight * contrast * channel for weight, channel in zip(weights, gains)])
            biases.append(sum(weight * channel * 0.5 * (1 - contrast) for weight, channel in zip(weights, gains)))
        out = np.clip(out @ np.array(rows).T + np.array(biases), 0, 1)
    return out


def fit_grade(name: str, skin_rgb=None) -> dict | None:
    """{"name", "title", "wheels" (full values or {}), "color", "scale", "skin_shift"} for a grade, halved when its
    hue shift on the skin pixels (a reading's "skin") would be more than SKIN_SHIFT degrees. None for no grade."""
    if name not in GRADES:
        return None
    grade = GRADES[name]
    scale, shift = 1.0, None
    if skin_rgb is not None and len(skin_rgb) >= SKIN_MIN:
        before = median_hue(skin_rgb)
        for trial in (1.0, 0.5):
            after = median_hue(simulate(skin_rgb, _toward(grade["wheels"], trial, wheels=True),
                                        _toward(grade["color"], trial)))
            shift = None if before is None or after is None else round(after - before, 1)
            scale = trial
            if shift is None or (abs(shift) <= SKIN_SHIFT and SKIN_HUE[0] <= after <= SKIN_HUE[1]):
                break
    wheels = _toward(grade["wheels"], scale, wheels=True)
    return {"name": name, "title": grade["title"], "wheels": wheels_values(wheels) if wheels else {},
            "color": _toward(grade["color"], scale), "scale": scale, "skin_shift": shift}


def _toward(values: dict, scale: float, *, wheels: bool = False) -> dict:
    """Values moved ``scale`` of the way from neutral (0 for exposure / temperature / lift, 1 for the rest)."""
    result = {}
    for key, value in (values or {}).items():
        neutral = 0.0 if key in ("exposure", "temperature") or key.startswith("lift_") else 1.0
        result[key] = round(neutral + (float(value) - neutral) * scale, 4)
    return result


__all__ = ["GRADES", "GRADE_WORDS", "LOOK_GRADES", "choose_grade", "clip_frames", "correction", "fit_grade",
           "grade_asked", "look_in_words", "neutral_patch", "pixels", "read_clip", "read_frames", "simulate"]
