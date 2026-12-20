"""The edit brain's own crafts (fix prompt Phase 4.4, "automatic crafts"): the finishing touches an editor adds
without being asked - filler words out, the voice cleaned, a basic colour correction, soft transitions at real shot
changes, a few soft sound accents and a quiet music or nasheed bed - each as Cutroom's existing commands, steered by
the playbook ("crafts" in playbooks/<id>.json) and the owner's words (edit_brief.Instruction intents / avoid).

  Fillers     filler_step(): "um", "uh" and the other conservative fillers of speech_cleanup (FILLERS; "یعنی" and
              "मतलब" stay, they carry meaning) out of the transcript words, as ONE timeline.extract_many after the
              brain's other cuts. Each cut passes the cut rule (edit_compile._clean_range: not inside a word, the
              handle beside the kept words), never touches a protected range or the hook. Clean a talk's own planner
              (planner.py) only finds pauses, and the brain's _structure only pauses and repeated sentences, so no
              filler is cut twice.
  Colour      A real correction and a grade on the FOOTAGE (the owner's review of 18 Nov 2026, step e;
              auto_colour.py): the cast judged from white things (his turban) and skin, taken out 90 % when sure,
              half when not (effect.color_match); then a grade when his words, the design or the style ask for
              colour - warm, cool, cinematic, calm, moody, vivid or "natural" - as Color Wheels + Basic Color
              (effect.apply_preset), checked on his skin; else the style's light look (held to LOOK_LIMITS unless
              the playbook says "heavy"). A clip the owner graded keeps his grade.
  Cleaning    audio.processing with the Talk chain (audio_cleanup's offline FFmpeg filters) on speech clips that
              have no cleanup yet; a clip holding any protected recitation gets the gentle Recitation profile
              (decision 62; report 05: recitation is never processed harshly). Enhance Speech (decision 83: on
              talk, never on recitation) needs its model and a rendered file, so it comes in at the apply:
              enhance_targets names the talk clips, speech_enhance.speech_steps switches their sound to the
              enhanced file and gives them the Talk chain without a second noise reduction.
  Transitions transition.add only at real shot changes that are already on the timeline (two clips that touch, a
              different file or a jump in the file) and that survive the brain's cuts with their ids - a cut the plan
              makes gives the piece after it a new id, which no step can name. Those jump cuts get transition.at_cuts
              instead (jump_steps: by their times, the style's jump_kinds, 100-300 ms) - when the style says so or
              the owner's words ask for transitions ("fades", "mix"); an Islamic video only soft mixes.
              The style's kinds only, within its density, never on a protected range.
  Sound       Soft accents (a whoosh or a pop with a graphic's entrance or a punch-in) - never on an Islamic video
              (question 175), at most one per SFX min_gap_ms, never near a protected range: the owner's own sound
              effects (Media Bin, kind "effects") or the soft CC0 sounds Cutroom ships (resources/motion_assets/
              freesound; question 180's default: whooshes, pops, clicks, paper and card sounds; no tonal sound).
              Placed with media.add (a fixed id) + clip.add on an empty sound track, and that track turned down
              (track.state, about -18 dB). A style without accents gets a few when the owner asks for "sound effects".
  Bed         audio.background_nasheed: under the voice at most MUSIC_RULE_DB (-12 dB; -20 by default), paused
              during every recitation. An Islamic video: a nasheed of the owner's library (voice only or unknown -
              never "instruments"), never ordinary music (decisions R15, Q14, 27). Another video: music only when the
              owner's words ask for it (decision 68). With no bed of his in the Media Bin and his words asking for
              music or a nasheed: a bed downloaded earlier from a free online library, else Cutroom's own CC0 bed
              (bed_library, resources/music: music, or a voice-only nasheed on an Islamic video), by the edit's mood.
              (The owner, 20 Nov 2026: no style turns accents, transitions or a bed on by itself yet.)

Every step is an existing command with checked arguments (command_layer.validate) and runs in the plan like the
brain's other steps. Nothing is downloaded while a plan is made (the beds and sounds ship with Cutroom, or were
downloaded earlier by bed_library.fetch_online). Two entry points for edit_compile.compile_plan: filler_step() inside
the structure pass (its cuts change the final timing), crafts() after the graphics.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import re

from auto_plan import Step
import bed_library

# ----------------------------------------------------------------------------- settings
# Every craft is off unless the playbook's "crafts" section (or the owner's words) turns it on; a taught style with
# no "crafts" section gets the sound accent only when its moves name "sfx_accent", the nasheed only when asked.
DEFAULTS = {
    "fillers": False,
    "audio_clean": "none",            # "none", "talk" or "bayan_hall" (audio_cleanup's sound profiles).
    "colour": {"balance": False, "look": {}, "heavy": False},
    # kinds / per_min: at real shot changes. jump_*: at the edit's own cuts (jump cuts: a pause or a filler taken out
    # of one shot) - "asked" (only when the owner's words ask for transitions), "on" or "off".
    "transitions": {"kinds": [], "duration_ms": 0, "per_min": 0, "min_gap_ms": 8000, "jump_cuts": "asked",
                    "jump_kinds": ["cross_dissolve"], "jump_ms": 200, "jump_per_min": 4, "jump_gap_ms": 6000},
    "sfx": {"per_min": 0, "min_gap_ms": 7000, "gain_db": -14.0, "moves": []},
    # mood: the style's own bed mood (bed_library.MOODS) when the owner's words and the design name none.
    "music": {"nasheed": "asked", "music": "asked", "under_speech_db": -20.0, "daff": False, "mood": ""},
}
BED_MODES = ("off", "asked", "long", "auto")   # long: on a long talk (10 minutes or more, decision 51) or asked.
JUMP_MODES = ("off", "asked", "on")
SFX_MOVES = ("title", "card_scene", "lower_third", "chapter", "emphasis_word", "word_pop", "icon_accent", "accent",
             "bubble", "checklist", "photo")
SOUND_OF_MOVE = {"title": "whoosh", "card_scene": "whoosh", "lower_third": "whoosh", "chapter": "whoosh",
                 "emphasis_word": "pop", "word_pop": "pop", "icon_accent": "pop", "accent": "pop",
                 "bubble": "click", "checklist": "click", "photo": "paper", "punch_in": "whoosh"}
# The owner's words for sound accents (the glossary has no id for them): "sound effects", "sfx", "whoosh".
SFX_WORDS = re.compile(r"\b(sound|audio)\s*(effects?|fx|accents?)\b|\bsfx\b|\bs?whoosh\w*|\bsound\s+effect\w*",
                       re.IGNORECASE)
SFX_NO_WORDS = re.compile(r"\b(no|without|bina|bagair|baghair)\s+(any\s+)?((sound|audio)\s*(effects?|fx|accents?)"
                          r"|sfx)\b|\b((sound|audio)\s*(effects?|fx)|sfx)\s+(nahi|nahin|na|mat)\b", re.IGNORECASE)
ASKED_SFX = {"per_min": 6, "gain_db": -18.0}   # Sound accents the owner asked for when the style has none.
SHOWN_SLACK_MS = 400          # A graphic step this near a slot's start is that slot's graphic (it gets the sound).
# The soft CC0 sounds Cutroom ships (resources/motion_assets/freesound, checked by ear-free rules: short, quiet
# kinds of question 180's default), in the order they are used. A playbook may name its own ("sounds").
SHIPPED_SOUNDS = {
    "whoosh": ("freesound:60013", "freesound:389590", "freesound:352719", "freesound:59988"),
    "pop": ("freesound:506546", "freesound:506545", "freesound:258269"),
    "click": ("freesound:467951",),
    "paper": ("freesound:84322", "freesound:648387"),
}
SFX_LONGEST_MS = 1500         # A sound accent longer than this is not an accent (it always plays whole).
SFX_PLAY_MS = 1500            # The time kept clear of a protected range after an accent starts.
SFX_LEAD_MS = 150             # A whoosh starts this much before the graphic comes in.
SFX_GAIN_RANGE = (-30.0, -6.0)
PROTECTED_MARGIN_MS = 1500    # No accent, bed piece or transition this near a protected range (recitation).
CUT_MARGIN_MS = 300           # No filler cut this near a protected range (bayan-etiquette: the pause after it stays).
LOOK_LIMITS = {"exposure": (-0.3, 0.3), "temperature": (-0.15, 0.15), "contrast": (0.9, 1.12),
               "saturation": (0.85, 1.15)}
BALANCE_MIN, BALANCE_MAX = 0.03, 0.25  # A grey-world cast this clear (and no stronger: the scene's own colour).
BALANCE_STRENGTH = 0.5
MAX_MEASURES = 6              # Frames measured for the white balance (one per file; a still is its own file).
MAX_CLIP_STEPS = 200          # Colour or cleaning steps at most (one per clip).
GRADED = {"color", "color_wheels", "lut", "curves", "white_balance", "hsl_secondary"}
FILLER_PAD_MS = 40            # A filler cut starts this much before the filler's own start ...
FILLER_TRAIL_MS = 200         # ... and takes up to this much of the pause after it.
FILLER_SHARE = 0.05           # More "fillers" than this share of the video: a misread transcript, nothing is cut.
MEANINGFUL = ("یعنی", "मतलब")  # Fillers in speech_cleanup that also mean "that is": never cut by themselves.
MIN_BED_MS = 10_000           # A bed needs at least this much time outside the protected ranges.
BACKGROUND_TRACK = "Background Nasheed"
SAFE_ON_CLIP = ("clip.reframe", "effect.apply_preset", "effect.color_match", "audio.processing")
TRANSITION_KINDS_CALM = ("cross_dissolve", "dissolve_black", "fade_grey")


@dataclass
class Crafted:
    """What crafts() adds: ``first`` runs on the clips as they are (before the structure, like the framing: a later
    cut keeps an effect or a cleanup with its pieces), ``last`` on the final timing (after the graphics)."""
    first: list = field(default_factory=list)
    last: list = field(default_factory=list)
    notes: list = field(default_factory=list)


def settings(playbook) -> dict:
    """The playbook's craft settings over DEFAULTS, every value checked and held to its range."""
    given = playbook.get("crafts") if isinstance(playbook.get("crafts"), dict) else {}
    moves = set(playbook.get("moves") or ())
    result = json.loads(json.dumps(DEFAULTS))
    if not given and "sfx_accent" in moves:
        result["sfx"]["per_min"] = 6
    for name in ("colour", "transitions", "sfx", "music"):
        if isinstance(given.get(name), dict):
            result[name].update(given[name])
    result["fillers"] = given.get("fillers", result["fillers"]) is True
    clean = given.get("audio_clean", result["audio_clean"])
    result["audio_clean"] = clean if clean in ("none", "talk", "bayan_hall") else "none"
    colour = result["colour"]
    colour["balance"] = colour.get("balance") is True
    colour["heavy"] = colour.get("heavy") is True
    look = colour.get("look") if isinstance(colour.get("look"), dict) else {}
    colour["look"] = {key: float(value) for key, value in look.items() if key in LOOK_LIMITS
                      and isinstance(value, (int, float)) and not isinstance(value, bool)}
    if not colour["heavy"]:
        colour["look"] = {key: min(max(value, LOOK_LIMITS[key][0]), LOOK_LIMITS[key][1])
                          for key, value in colour["look"].items()}
    import transitions
    shift = result["transitions"]
    shift["kinds"] = [kind for kind in shift.get("kinds") or () if kind in transitions.KINDS]
    shift["per_min"] = _number(shift.get("per_min"), 0, 0, 10)
    shift["min_gap_ms"] = int(_number(shift.get("min_gap_ms"), 8000, 1000, 120_000))
    shift["duration_ms"] = int(_number(shift.get("duration_ms"), 0, 0, 2000))
    shift["jump_cuts"] = shift.get("jump_cuts") if shift.get("jump_cuts") in JUMP_MODES else "asked"
    shift["jump_kinds"] = [kind for kind in shift.get("jump_kinds") or () if kind in transitions.KINDS] \
        or ["cross_dissolve"]
    shift["jump_ms"] = int(_number(shift.get("jump_ms"), 200, transitions.MIN_MS, 600))
    shift["jump_per_min"] = _number(shift.get("jump_per_min"), 4, 0, 10)
    shift["jump_gap_ms"] = int(_number(shift.get("jump_gap_ms"), 6000, 3000, 120_000))
    sfx = result["sfx"]
    sfx["per_min"] = _number(sfx.get("per_min"), 0, 0, 10)
    sfx["min_gap_ms"] = int(_number(sfx.get("min_gap_ms"), 7000, 6000, 120_000))
    sfx["gain_db"] = _number(sfx.get("gain_db"), -14.0, *SFX_GAIN_RANGE)
    sfx["moves"] = [move for move in sfx.get("moves") or SFX_MOVES if move in SOUND_OF_MOVE]
    music = result["music"]
    for name in ("nasheed", "music"):
        music[name] = music.get(name) if music.get(name) in BED_MODES else "asked"
    import style_presets
    music["under_speech_db"] = _number(music.get("under_speech_db"), -20.0, -40.0, style_presets.MUSIC_RULE_DB)
    music["daff"] = music.get("daff") is True
    music["mood"] = music.get("mood") if music.get("mood") in bed_library.MOODS else ""
    return result


def _number(value, default, low, high) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        value = default
    return float(min(max(float(value), low), high))


# "Complete edit" asks for every craft at once (the owner's IMG_7188 words, 17 Nov 2026: "complete edit, coloring,
# voice, aur animation").
COMPLETE_ASKS = frozenset({"color_grade", "audio_cleanup", "captions", "motion_graphics", "transitions"})


def _asked(instruction, intent: str) -> bool:
    intents = getattr(instruction, "intents", None) or ()
    return intent in intents or ("complete_edit" in intents and intent in COMPLETE_ASKS)


def _avoided(instruction, intent: str) -> bool:
    return intent in (getattr(instruction, "avoid", None) or ())


def _family(playbook, instruction, family: str, intent: str, wanted: bool = False) -> bool:
    """Whether a craft of ``family`` may run: the playbook's (slot) families allow it, or its "crafts" section
    wants it (``wanted``) or the owner's words ask for it - but never when the words say "no", and with "simple" /
    "no graphics" words only cuts, captions and sound (edit_compile.families_for)."""
    if _avoided(instruction, intent):
        return False
    families = set(playbook.get("families") or ())
    if family in families:
        return True
    # "Simple" words: the steered families are cuts, captions and sound only (edit_compile.families_for, even when
    # compile_plan was given the families and not the words).
    basic = {"structure", "captions", "sound"}
    simple = (getattr(instruction, "graphics", "") == "none" or (families and families <= basic)) \
        and family not in basic
    return (wanted or _asked(instruction, intent)) and not simple


def _protected_final(brief, removed, cold_ms: int) -> list[tuple[int, int]]:
    from edit_compile import remap
    return [(remap(int(start), removed, cold_ms), remap(int(end), removed, cold_ms))
            for start, end, *_rest in getattr(brief, "protected", ()) or ()]


def _near(start: int, end: int, ranges, margin: int) -> bool:
    return any(start < high + margin and low - margin < end for low, high, *_rest in ranges)


# ----------------------------------------------------------------------------- fillers (inside the structure pass)
def _spoken(project) -> list[tuple[int, int, str]]:
    """Every transcript word of the clips on the timeline as (start, end, word) in timeline ms, in order."""
    found = []
    for clip in project.clips:
        if getattr(clip, "is_group", False) or not getattr(clip, "enabled", True):
            continue
        try:
            source = project.source(clip.source_id)
        except (KeyError, ValueError):
            continue
        speed = abs(float(getattr(clip, "speed", 1.0) or 1.0))
        for item in getattr(source, "transcript_words", None) or ():
            if len(item) >= 3 and clip.in_ms <= item[0] and item[1] <= clip.in_ms + clip.duration_ms * speed:
                found.append((int(round(clip.start_ms + (item[0] - clip.in_ms) / speed)),
                              int(round(clip.start_ms + (item[1] - clip.in_ms) / speed)), str(item[2])))
    return sorted(found)


def filler_ranges(project, brief, playbook, removed=(), *, handle: int = 150, hook=None) -> list[tuple[int, int]]:
    """The filler words to take out, as (start, end) on the timeline before any cut: speech_cleanup's fillers in
    the transcript words, each cut with the cut rule's ``handle`` beside the kept words (edit_compile._clean_range),
    never near a protected range, never inside ``hook`` (the cold open's moment) or a range already ``removed``."""
    if (not settings(playbook)["fillers"] or getattr(brief, "talk_share", 0) < 0.3
            or not _family(playbook, getattr(brief, "instruction", None), "structure", "clean_talk")):
        return []
    import edit_compile
    import speech_cleanup
    words = _spoken(project)
    if not words:
        return []
    meaningful = {speech_cleanup.normalize(word) for word in MEANINGFUL}
    fillers = speech_cleanup.filler_words() - meaningful
    found = speech_cleanup.filler_candidates(words, fillers)
    if not found:
        return []
    duration = int(brief.duration_ms)
    filler_spans = [(start, end) for start, end, *_rest in found]
    kept = [(start, end) for start, end, _text in words
            if not any(low <= start and end <= high for low, high in filler_spans)]
    near = [(low - CUT_MARGIN_MS, high + CUT_MARGIN_MS) for low, high, *_rest in brief.protected]
    ranges = []
    for low, high in filler_spans:
        before = [end for start, end in kept if end <= low + 20]
        after = [start for start, end in kept if start >= high - 20]
        start = max(low - FILLER_PAD_MS, (before[-1] + handle) if before else 0, 0)
        end = min(high + FILLER_TRAIL_MS, (after[0] - handle) if after else duration, duration)
        if start > low + 30 or end < high - 30 or end - start < 120:
            continue  # The pause around it is too short for a clean cut: the filler stays.
        if not edit_compile._clean_range((start, end), duration, kept, handle):
            continue
        if edit_compile._hits(start, end, near) or any(start < b and a < end for a, b in removed):
            continue
        if hook is not None and start < hook.end_ms and hook.start_ms < end:
            continue
        ranges.append((int(start), int(end)))
    ranges = edit_compile._merge(ranges)
    if sum(end - start for start, end in ranges) > FILLER_SHARE * max(1, duration):
        return []
    return ranges


def filler_step(project, brief, playbook, removed=(), *, handle: int = 150, hook=None) -> tuple[Step | None, list]:
    """(the timeline.extract_many step, its ranges before any cut) for filler_ranges, or (None, []). The step's
    ranges are moved to the timeline after ``removed`` (the cuts before it), like the repeated sentences' step."""
    from edit_compile import remap
    ranges = filler_ranges(project, brief, playbook, removed, handle=handle, hook=hook)
    if not ranges:
        return None, []
    shifted = [[remap(start, removed), remap(end, removed)] for start, end in ranges]
    total = sum(end - start for start, end in ranges)
    return Step("timeline.extract_many", {"ranges": shifted},
                f"Take out {len(ranges)} filler word(s) (um, uh...), {total / 1000:.1f} s.", 0.7), ranges


# ----------------------------------------------------------------------------- colour (before the structure)
def _graded(clip) -> bool:
    return any(effect.kind in GRADED and effect.enabled for effect in getattr(clip, "effects", ()))


_MEASURED: dict = {}  # (file, its range) -> reading: compile_plan runs again after a refused cut; one read a file.


def _default_measure(project, clip_id: str) -> dict:
    """auto_colour's reading of the clip (its neutral patch, skin and cast; three frames rendered), once per file
    and range."""
    import auto_colour
    clip = project.clip(clip_id)
    key = (project.source(clip.source_id).path, int(clip.in_ms), int(clip.duration_ms))
    if key not in _MEASURED:
        if len(_MEASURED) > 64:
            _MEASURED.clear()
        _MEASURED[key] = auto_colour.read_clip(project, clip_id)
    return dict(_MEASURED[key])


def _correction(reading) -> dict | None:
    """The Color Wheels values that take a reading's cast out: auto_colour's (judged from a neutral patch and the
    skin; partial when not sure), or - for a measure that gives only grey-world gains - the gentle balance."""
    import auto_colour
    if isinstance(reading, dict) and "strength" in reading:
        return auto_colour.correction(reading)
    return gentle_balance(reading)


def gentle_balance(params) -> dict | None:
    """Grey-world gains (shot_match.white_balance_params) made gentle: BALANCE_STRENGTH of the way, and only for a
    cast between BALANCE_MIN and BALANCE_MAX (a stronger one is the scene's own colour: a garden, a sunset)."""
    try:
        gains = [float(params[f"gain_{name}"]) for name in "rgb"]
    except (KeyError, TypeError, ValueError):
        return None
    cast = max(abs(value - 1.0) for value in gains)
    if not BALANCE_MIN <= cast <= BALANCE_MAX:
        return None
    result = {}
    for name, value in zip("rgb", gains):
        result[f"gain_{name}"] = round(1.0 + (value - 1.0) * BALANCE_STRENGTH, 4)
        result[f"lift_{name}"] = 0.0
        result[f"gamma_{name}"] = 1.0
    return result


def colour_steps(project, brief, playbook, notes, *, measure=None, look: str = "") -> list[Step]:
    """The colour of every picture clip the owner has not graded himself: a correction per file (measured once,
    auto_colour: the cast judged from white things and skin; partial when not sure) and a GRADE on the footage
    when his words, the design or the style ask for colour (auto_colour.choose_grade: his words' look, then the
    design's mood, ``look`` - the animations' motion look - and the energy; "natural" otherwise), checked on his
    skin; else the style's light look as before."""
    import auto_colour
    import polish_recipe
    instruction = getattr(brief, "instruction", None)
    chosen = settings(playbook)["colour"]
    text = str(getattr(instruction, "text", "") or "")
    named = auto_colour.grade_asked(text)  # "colorgrade", "cinematic look"... (the glossary misses some of them).
    if not _family(playbook, instruction, "look", "color_grade", chosen["balance"] or bool(chosen["look"]) or named):
        return []
    asked = _asked(instruction, "color_grade") or named
    balance = chosen["balance"] or asked
    motion = look or str((playbook.get("look") or {}).get("motion_look") or "")
    grade, why = auto_colour.choose_grade(text, str(getattr(instruction, "mood", "") or ""),
                                          str(getattr(instruction, "energy", "") or ""), motion, asked=asked,
                                          chosen=str(getattr(instruction, "grade", "") or ""))
    style_look = chosen["look"]
    if not balance and not style_look and not grade:
        return []
    measure = measure or _default_measure
    clips = [clip for clip in polish_recipe.picture_clips(project)
             if not _graded(clip) and not _locked(project, clip.track_id)][:MAX_CLIP_STEPS]
    readings, steps, measured, said, gentler = {}, [], 0, [], False
    for clip in clips:
        source = project.source(clip.source_id)
        key = source.id
        if (balance or grade) and key not in readings and measured < MAX_MEASURES:
            measured += 1
            try:
                readings[key] = measure(project, clip.id)
            except Exception as error:  # noqa: BLE001 - a frame that cannot be measured keeps its colour
                readings[key] = None
                notes.append(f"The colour of {source.name} could not be measured ({str(error)[:80]}).")
        reading = readings.get(key)
        params = _correction(reading) if balance else None
        if params:
            fresh = isinstance(reading, dict) and "strength" in reading
            line = reading.get("why", "") if fresh else ""
            steps.append(Step("effect.color_match", {"clip_id": clip.id, "params": dict(params)},
                              f"Colour correction: {line}" if line else
                              "A gentle white balance: the colour cast taken half out.", 0.6))
            if line and line not in said:
                said.append(line)
        elif isinstance(reading, dict) and reading.get("why") and reading.get("source") and balance \
                and reading["why"] not in said:
            said.append(reading["why"])  # Why the colour was left as it is.
        if grade:
            fitted = auto_colour.fit_grade(grade, reading.get("skin") if isinstance(reading, dict) else None)
            gentler = gentler or fitted["scale"] < 1
            if fitted["wheels"]:
                steps.append(Step("effect.apply_preset", {"clip_id": clip.id, "kind": "color_wheels",
                                                          "params": dict(fitted["wheels"]), "keyframes": {}},
                                  f"Colour grade on the footage: {fitted['title']} (shadows and highlights).", 0.6))
            values = _held({**style_look, **fitted["color"]}, chosen["heavy"])
            steps.append(Step("effect.apply_preset", {"clip_id": clip.id, "kind": "color", "params": values,
                                                      "keyframes": {}},
                              f"Colour grade on the footage: {fitted['title']}. Why this look: {why}.", 0.6))
        elif style_look:
            steps.append(Step("effect.apply_preset", {"clip_id": clip.id, "kind": "color", "params": dict(style_look),
                                                      "keyframes": {}},
                              f"The {playbook.get('title', 'style')}'s light colour look.", 0.6))
    balanced = sum(1 for step in steps if step.cmd == "effect.color_match")
    if balanced:
        notes.append(f"Colour corrected on {balanced} clip(s)" + (f": {' '.join(said)}" if said else "."))
    elif said:
        notes.append(" ".join(said))
    if grade and steps:
        notes.append(f"A colour grade on the footage: {auto_colour.GRADES[grade]['title']}. Why this look: {why}."
                     + (" Made gentler to keep the skin natural." if gentler else ""))
    elif style_look and steps:
        notes.append("The style's light colour look on the picture clips.")
    return steps


def _held(values: dict, heavy: bool) -> dict:
    """Basic Color values held to LOOK_LIMITS (unless the playbook says "heavy")."""
    if heavy:
        return dict(values)
    return {key: (min(max(value, LOOK_LIMITS[key][0]), LOOK_LIMITS[key][1]) if key in LOOK_LIMITS else value)
            for key, value in values.items()}


def _locked(project, track_id: str) -> bool:
    try:
        return bool(project.track(track_id).locked)
    except (KeyError, ValueError):
        return True


# ----------------------------------------------------------------------------- audio cleaning (before the structure)
def _speech_clip(project, clip) -> bool:
    try:
        source = project.source(clip.source_id)
    except (KeyError, ValueError):
        return False
    if (getattr(clip, "is_group", False) or not getattr(clip, "sound", True) or not source.has_audio
            or source.media_type not in ("Video", "Audio") or getattr(source, "is_composition", False)):
        return False
    if getattr(source, "sound_type", "") in ("music", "effects", "ambience"):
        return False
    return bool(source.transcript_words or source.transcript or getattr(source, "sound_type", "") == "dialogue")


def cleaning_steps(project, brief, playbook, notes) -> list[Step]:
    """audio.processing with the Talk chain (or Bayan in a mosque) on every speech clip with no cleanup of its own;
    the Recitation profile on a clip that holds protected recitation - in the source's protected ranges or in the
    brief's (the verses the design found, on the timeline before the cuts). A Talk clip's step is where Enhance
    Speech comes in when its model is on this PC (enhance_targets; speech_enhance.speech_steps at the apply)."""
    import audio_cleanup
    instruction = getattr(brief, "instruction", None)
    chosen = settings(playbook)["audio_clean"]
    if chosen == "none" and _asked(instruction, "audio_cleanup"):
        chosen = "talk"
    if chosen == "none" or _avoided(instruction, "audio_cleanup"):
        return []
    profile = "Bayan in a mosque" if chosen == "bayan_hall" else "Talk"
    protected = list(getattr(brief, "protected", None) or ())
    steps, gentle = [], 0
    for clip in sorted(project.clips, key=lambda item: (item.start_ms, item.id)):
        if len(steps) >= MAX_CLIP_STEPS:
            break
        if clip.audio_processing or _locked(project, clip.track_id) or not _speech_clip(project, clip):
            continue
        holds = audio_cleanup.recitation_share(project, clip) > 0 or _near(clip.start_ms, clip.end_ms, protected, 0)
        values = audio_cleanup.profile_values("Recitation" if holds else profile)
        gentle += holds
        steps.append(Step("audio.processing", {"clip_id": clip.id, "values": values},
                          "Clean the voice gently (the Recitation profile: this clip holds recitation)." if holds
                          else f"Clean the voice ({profile}: rumble, light noise reduction, presence, an even level).",
                          0.6))
    if steps:
        notes.append(f"The voice cleaned on {len(steps)} clip(s)"
                     + (f", gently where there is recitation ({gentle})." if gentle else "."))
    return steps


def enhance_targets(project, steps) -> list[tuple[int, str]]:
    """The talk clips whose voice Enhance Speech cleans first (the owner's decision 83: "Vidu uses Enhance Speech on
    talk, never on recitation"): [(index of the clip's audio.processing step, clip id)] for each step of ``steps``
    that gives a speech clip the Talk chain (cleaning_steps' talk step, or a plan's own) - never a clip holding
    protected recitation or quotations (speech_enhance.is_recitation; the Recitation profile stays there), a
    locked clip, a clip whose sound is separated, or a clip another audio step of the plan names (that step would
    then act on the picture's switched-off sound). Each clip once."""
    import audio_cleanup
    import speech_enhance
    found, seen = [], set()
    named_by_audio: dict = {}
    for index, step in enumerate(steps):
        if step.cmd.startswith("audio.") and step.cmd != "audio.processing" and isinstance(step.args, dict):
            clip_id = step.args.get("clip_id")
            if isinstance(clip_id, str):
                named_by_audio.setdefault(clip_id, index)
    for index, step in enumerate(steps):
        if step.cmd != "audio.processing" or step.error or not isinstance(step.args, dict):
            continue
        clip_id, values = step.args.get("clip_id"), step.args.get("values")
        if not isinstance(clip_id, str) or clip_id in seen or clip_id in named_by_audio:
            continue
        if audio_cleanup.profile_name(values) != "Talk":
            continue
        try:
            clip = project.clip(clip_id)
        except (KeyError, ValueError):
            continue
        if (not getattr(clip, "sound", True) or _locked(project, clip.track_id) or not _speech_clip(project, clip)
                or speech_enhance.is_recitation(project, clip) or audio_cleanup.recitation_share(project, clip) > 0):
            continue
        seen.add(clip_id)
        found.append((index, clip_id))
    return found


# ----------------------------------------------------------------------------- transitions (final timing)
def _handles(project, clip) -> tuple[float, float]:
    source = project.source(clip.source_id)
    if source.is_still or source.media_type == "Graphic":
        return math.inf, math.inf
    speed = abs(float(getattr(clip, "speed", 1.0) or 1.0))
    before = clip.in_ms / speed
    after = max(0.0, ((source.duration_ms or 0) - clip.in_ms - clip.duration_ms * speed) / speed)
    return before, after


def _survives(clip, removed, *, outgoing: bool) -> bool:
    """Whether the piece of ``clip`` at the shot change keeps the clip's id after the cuts ``removed``: the clip is
    not taken out whole, and an outgoing clip has no cut strictly inside it (the piece after such a cut - the one
    at the shot change - gets a new id; for the incoming clip the piece before it keeps the id)."""
    for start, end in removed:
        if start <= clip.start_ms and clip.end_ms <= end:
            return False
        if outgoing and clip.start_ms < start and end < clip.end_ms:
            return False
    return True


def shot_changes(project, removed=(), taken=()) -> list[tuple]:
    """(outgoing, incoming) picture clips that touch on one video track at a real shot change (another file, or a
    jump in the same file) and keep their ids through ``removed``; ``taken``: clip ids other steps change."""
    import polish_recipe
    pairs = []
    clips = [clip for clip in polish_recipe.picture_clips(project) if not getattr(clip, "parent_id", "")]
    by_track: dict = {}
    for clip in clips:
        by_track.setdefault(clip.track_id, []).append(clip)
    for track_id in sorted(by_track):
        if _locked(project, track_id):
            continue
        row = sorted(by_track[track_id], key=lambda item: (item.start_ms, item.id))
        for first, second in zip(row, row[1:]):
            if first.end_ms != second.start_ms or first.id in taken or second.id in taken:
                continue
            same = first.source_id == second.source_id and abs(first.out_ms - second.in_ms) <= 40
            if same or not _survives(first, removed, outgoing=True) or not _survives(second, removed,
                                                                                      outgoing=False):
                continue
            pairs.append((first, second))
    return sorted(pairs, key=lambda pair: (pair[1].start_ms, pair[1].id))


def transition_steps(project, brief, playbook, removed, cold_ms: int, final_ms: int, notes,
                     taken=()) -> list[Step]:
    """transition.add at the style's real shot changes: its kinds in turn, within per_min and min_gap_ms on the
    final timing, never on a protected range, only where both clips have the media the overlap needs."""
    import transitions
    from edit_compile import remap
    instruction = getattr(brief, "instruction", None)
    chosen = settings(playbook)["transitions"]
    if not _family(playbook, instruction, "transitions", "transitions", bool(chosen["kinds"] and chosen["per_min"])):
        return []
    kinds = list(chosen["kinds"])
    per_min = chosen["per_min"]
    if not kinds and _asked(instruction, "transitions"):
        kinds, per_min = ["cross_dissolve"], max(per_min, 2)
    if not kinds or per_min <= 0:
        return []
    budget = max(1, int(per_min * final_ms / 60_000))
    protected = _protected_final(brief, removed, cold_ms)
    steps, last = [], None
    for outgoing, incoming in shot_changes(project, removed, taken):
        if len(steps) >= budget:
            break
        kind = kinds[len(steps) % len(kinds)]
        length = chosen["duration_ms"] or transitions.default_ms(kind)
        length = int(min(max(length, transitions.MIN_MS), 2000))
        half = length // 2
        cut = incoming.start_ms
        at = remap(cut, removed, cold_ms)
        if last is not None and at - last < chosen["min_gap_ms"]:
            continue
        if _near(cut - half, cut + length - half, brief.protected, PROTECTED_MARGIN_MS // 3) or \
                _near(at - half, at + length - half, protected, PROTECTED_MARGIN_MS // 3):
            continue
        if outgoing.duration_ms < half or incoming.duration_ms < length - half:
            continue
        if _handles(project, outgoing)[1] < length - half or _handles(project, incoming)[0] < half:
            continue
        steps.append(Step("transition.add", {"outgoing_id": outgoing.id, "incoming_id": incoming.id, "kind": kind,
                                             "duration_ms": length, "alignment": "center"},
                          f"A {transitions.KINDS[kind].lower()} at the shot change ({at / 1000:.1f} s).", 0.55))
        last = at
    if steps:
        notes.append(f"{len(steps)} transition(s) at shot changes; the cuts inside the talk stay hard cuts.")
    return steps


JUMP_COMMAND = "transition.at_cuts"
CALM_JUMP_KINDS = ("cross_dissolve", "dissolve_black", "fade_grey")  # An Islamic video: soft mixes only.


def jump_cut_times(removed, cold_ms: int, final_ms: int, duration_ms: int) -> list[int]:
    """The final-timeline times of the edit's own cuts: where a removed range (a pause, a filler, a repeat) closed
    inside the video, and the end of a cold open (the hook put first)."""
    from edit_compile import remap
    times = {remap(start, removed, cold_ms) for start, end in removed if 0 < start and end < duration_ms}
    if cold_ms:
        times.add(int(cold_ms))
    return sorted(at for at in times if 0 < at < final_ms)


def _command_known(name: str) -> bool:
    import command_layer
    try:
        command_layer.get(name)
    except Exception:  # noqa: BLE001 - not installed here (an older catalog): the step is left out
        return False
    return True


def jump_steps(project, brief, playbook, removed, cold_ms: int, final_ms: int, notes, *, islamic: bool,
               shot_steps=()) -> list[Step]:
    """One transition.at_cuts step for the edit's own cuts (jump cuts): the style's jump_kinds in turn,
    jump_ms long, at most jump_per_min and one per jump_gap_ms, never near a protected range or a shot-change
    transition (``shot_steps``). Only when the style says "on", or "asked" and the owner's words ask for transitions
    ("fades", "mix transitions"); never when they say no. An Islamic video gets soft mixes only (CALM_JUMP_KINDS)."""
    instruction = getattr(brief, "instruction", None)
    chosen = settings(playbook)["transitions"]
    mode = chosen["jump_cuts"]
    asked = _asked(instruction, "transitions")
    if mode == "off" or (mode == "asked" and not asked) or chosen["jump_per_min"] <= 0:
        return []
    if not _family(playbook, instruction, "transitions", "transitions", mode == "on"):
        return []
    times = jump_cut_times(removed, cold_ms, final_ms, int(brief.duration_ms))
    if not times:
        return []
    if not _command_known(JUMP_COMMAND):
        notes.append("The cuts inside the talk stay hard cuts: this Cutroom has no transition.at_cuts command yet.")
        return []
    kinds = list(chosen["jump_kinds"])
    if islamic:
        kinds = [kind for kind in kinds if kind in CALM_JUMP_KINDS] or ["cross_dissolve"]
    length = chosen["jump_ms"]
    protected = _protected_final(brief, removed, cold_ms)
    shots = []
    for step in shot_steps or ():
        clip = next((item for item in project.clips if item.id == step.args.get("incoming_id")), None)
        if clip is not None:
            from edit_compile import remap
            shots.append(remap(clip.start_ms, removed, cold_ms))
    budget = max(1, int(chosen["jump_per_min"] * final_ms / 60_000))
    picked, last = [], None
    for at in times:
        if len(picked) >= budget:
            break
        if last is not None and at - last < chosen["jump_gap_ms"]:
            continue
        if at < length or at > final_ms - length or _near(at - length, at + length, protected, PROTECTED_MARGIN_MS):
            continue
        if any(abs(at - other) < chosen["jump_gap_ms"] // 2 for other in shots):
            continue
        picked.append(int(at))
        last = at
    if not picked:
        return []
    import transitions
    names = " / ".join(dict.fromkeys(transitions.KINDS[kind].lower() for kind in kinds))
    notes.append(f"A short {names} ({length} ms) on {len(picked)} of the {len(times)} cuts inside the talk"
                 + (" (you asked for transitions)" if asked else "") + "; the others stay hard cuts.")
    return [Step(JUMP_COMMAND, {"times_ms": picked, "kinds": kinds, "duration_ms": length},
                 f"Soft {names} on {len(picked)} jump cut(s) ({length} ms each).", 0.55)]


def transitions_at_cuts(self, times_ms: list, kinds: list | None = None, duration_ms: int = 200) -> int:
    """Editor method of transition.at_cuts: a short transition (``kinds`` in turn, ``duration_ms``, centred) at each
    of ``times_ms`` where two picture clips of a video file touch on one video track - the edit's jump cuts, whose
    clip ids a plan cannot know before its cuts run. A cut that cannot take one is left as it is: too near a
    protected range (recitation), too little media on either side, a clip on a locked track, or no cut there. ONE
    undo. Returns how many transitions were added; refused (ValueError) when none could be."""
    import transitions
    if not isinstance(times_ms, (list, tuple)) or not times_ms or len(times_ms) > 500 or any(
            isinstance(value, bool) or not isinstance(value, (int, float)) for value in times_ms):
        raise ValueError("Give the times of the cuts (a list of ms on the timeline).")
    kinds = list(kinds or ["cross_dissolve"])
    if any(kind not in transitions.KINDS for kind in kinds):
        raise ValueError("Choose supported transitions (transitions.KINDS).")
    if isinstance(duration_ms, bool) or not isinstance(duration_ms, int) or not \
            transitions.MIN_MS <= duration_ms <= 2000:
        raise ValueError(f"A cut's transition is {transitions.MIN_MS} to 2000 ms long.")

    def change(project) -> int:
        import nasheeds
        protected = nasheeds.recitation_spans(project)
        added, skipped = 0, []
        for at in sorted({int(round(value)) for value in times_ms}):
            pair = _cut_at(project, at)
            if pair is None:
                skipped.append(at)
                continue
            outgoing, incoming = pair
            half = duration_ms // 2
            if _near(at - half, at + duration_ms - half, protected, PROTECTED_MARGIN_MS // 3):
                skipped.append(at)
                continue
            kind = kinds[added % len(kinds)]
            try:
                transitions.add_transition(project, outgoing.id, incoming.id, kind, duration_ms, "center")
            except ValueError:
                skipped.append(at)
                continue
            added += 1
        if not added:
            raise ValueError("No cut at those times could take a transition (no two picture clips touch there, too "
                             "little media beside the cut, or recitation is near).")
        return added
    return self._change(change)


def _cut_at(project, at: int):
    """(outgoing, incoming): two picture clips of a video file that touch at ``at`` (within 20 ms) on one unlocked
    video track, the lowest such track first; None when there is none."""
    order = {track.id: index for index, track in enumerate(project.tracks)}
    found = []
    for track in project.tracks:
        if track.kind != "Video" or track.locked:
            continue
        row = sorted((clip for clip in project.clips if clip.track_id == track.id and not clip.is_group
                      and not clip.parent_id and getattr(clip, "enabled", True)), key=lambda item: item.start_ms)
        for first, second in zip(row, row[1:]):
            if first.end_ms != second.start_ms or abs(second.start_ms - at) > 20:
                continue
            try:
                sources = [project.source(first.source_id), project.source(second.source_id)]
            except (KeyError, ValueError):
                continue
            if all(item.media_type == "Video" and item.has_video and not item.is_still for item in sources):
                found.append((order[track.id], first, second))
    if not found:
        return None
    _index, first, second = min(found, key=lambda item: item[0])
    return first, second


METHODS = {"transitions_at_cuts": transitions_at_cuts}


def attach(editor_class) -> None:
    """Give the Editor transition.at_cuts (command_catalog calls this, like nasheeds.attach)."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


# ----------------------------------------------------------------------------- sound accents (final timing)
def _catalog() -> dict:
    import motion_assets
    try:
        data = json.loads(Path(motion_assets.CATALOG_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {item.get("id"): item for item in data.get("assets") or () if isinstance(item, dict)}


def shipped_sound(asset_id: str, catalog=None) -> Path | None:
    """The file of one of Cutroom's own shipped sounds (resources/motion_assets), None when it is not there or is a
    tonal ("borderline") sound."""
    import motion_assets
    record = (catalog if catalog is not None else _catalog()).get(asset_id)
    if not record or record.get("category", "sfx") != "sfx" or "borderline" in (record.get("flags") or ()):
        return None
    path = Path(motion_assets.BUNDLED_ROOT) / str(record.get("file") or "")
    return path if record.get("file") and path.is_file() else None


def _sound_source(asset_id: str, path: Path, probe) -> dict:
    """The Media Bin record of a shipped sound with a fixed id (so clip.add can name it in the same plan)."""
    from dataclasses import asdict
    found = probe(str(path))
    record = asdict(found)
    record.update(id="sfx-" + asset_id.replace(":", "-"), path=str(path.resolve()), media_type="Audio",
                  has_video=False, sound_type="effects")
    record["name"] = record.get("name") or path.name
    return record


def _default_probe(path: str):
    import media_engine
    return media_engine.probe_media(path, "Audio")


def _free_sound_track(project):
    """An empty, unlocked, sounding audio track for the accents (its gain is then the accents' own), or None."""
    used = {clip.track_id for clip in project.clips}
    for track in project.tracks:
        if (track.kind == "Audio" and track.id not in used and not track.locked and not track.muted
                and not getattr(track, "hidden", False) and track.name != BACKGROUND_TRACK):
            return track
    return None


def sfx_asked(instruction) -> bool:
    """Whether the owner's words ask for sound effects ("sound effects", "sfx", "whoosh") and do not refuse them."""
    text = str(getattr(instruction, "text", "") or "")
    return bool(SFX_WORDS.search(text)) and not sfx_refused(instruction)


def sfx_refused(instruction) -> bool:
    text = str(getattr(instruction, "text", "") or "")
    return bool(SFX_NO_WORDS.search(text)) or _avoided(instruction, "sound_effects")


def punch_marks(project, steps, removed=(), cold_ms: int = 0) -> list[int]:
    """The final-timeline times where a framing step (effect.apply_preset with scale keys: a punch-in) zooms IN
    quickly - a rise within 300 ms or a held step - for a sound accent; slow push-ins and zooms back out are left
    out, and so is a time inside a removed range."""
    from edit_compile import remap
    clips = {clip.id: clip for clip in project.clips}
    marks = set()
    for step in steps or ():
        args = step.args if isinstance(step.args, dict) else {}
        clip = clips.get(args.get("clip_id"))
        keys = (args.get("keyframes") or {}).get("scale") if isinstance(args.get("keyframes"), dict) else None
        if step.cmd != "effect.apply_preset" or clip is None or not isinstance(keys, list):
            continue
        offset = int(getattr(clip, "effect_offset_ms", 0) or 0)
        ordered = sorted((key for key in keys if isinstance(key, dict) and isinstance(key.get("time_ms"), (int, float))
                          and isinstance(key.get("value"), (int, float))), key=lambda key: key["time_ms"])
        for before, after in zip(ordered, ordered[1:]):
            if float(after["value"]) <= float(before["value"]) + 0.01:
                continue
            held = before.get("interpolation") == "hold"
            if not held and after["time_ms"] - before["time_ms"] > 300:
                continue
            at = clip.start_ms + int(after["time_ms"] if held else before["time_ms"]) - offset
            if clip.start_ms <= at < clip.end_ms and not any(start <= at < end for start, end in removed):
                marks.add(remap(at, removed, cold_ms))
    return sorted(marks)


def sfx_steps(project, brief, playbook, slots, removed, cold_ms: int, final_ms: int, notes, *, islamic: bool,
              probe=None, catalog=None, punches=(), graphics=None) -> list[Step]:
    """A soft sound with the entrance of the style's graphics (slots on the final timing) and, when the style names
    "punch_in", with its punch-ins (``punches``: final-timeline times, punch_marks): never on an Islamic video, one
    per min_gap_ms at most, within per_min, never near a protected range. ``graphics``: the compiled graphic steps -
    when given, a slot whose graphic was left out (no step starts there) gets no sound. A style without accents gets
    ASKED_SFX when the owner's words ask for sound effects."""
    from project import normalized_path
    instruction = getattr(brief, "instruction", None)
    chosen = dict(settings(playbook)["sfx"])
    if sfx_refused(instruction):
        return []
    asked = sfx_asked(instruction)
    if chosen["per_min"] <= 0 and asked:
        given = ((playbook.get("crafts") or {}).get("sfx") or {}) if isinstance(playbook.get("crafts"), dict) else {}
        moves = list(chosen["moves"]) if given.get("moves") else [*SFX_MOVES, "punch_in"]
        chosen.update(per_min=float(ASKED_SFX["per_min"]), gain_db=min(chosen["gain_db"], ASKED_SFX["gain_db"]),
                      moves=moves)
    if chosen["per_min"] <= 0 or not _family(playbook, instruction, "sound", "sound_effects", True):
        return []
    if islamic:
        notes.append("No sound accents: this is an Islamic video (question 175).")
        return []
    if graphics is not None:
        from edit_compile import _span
        shown = [span[0] for span in (_span(step) for step in graphics) if span]
        slots = [slot for slot in slots if any(abs(int(slot.start_ms) - at) <= SHOWN_SLACK_MS for at in shown)]
    entrances = sorted([(int(slot.start_ms), slot.move) for slot in slots if slot.move in chosen["moves"]]
                       + ([(int(at), "punch_in") for at in punches or ()] if "punch_in" in chosen["moves"] else []))
    if not entrances:
        return []
    track = _free_sound_track(project)
    if track is None:
        notes.append("No sound accents: there is no empty sound track for them.")
        return []
    protected = _protected_final(brief, removed, cold_ms)
    budget = max(1, int(chosen["per_min"] * final_ms / 60_000))
    times, last = [], None
    for start, move in entrances:
        kind = SOUND_OF_MOVE[move]
        at = max(0, start - (SFX_LEAD_MS if kind == "whoosh" else 0))
        if last is not None and at - last < chosen["min_gap_ms"]:
            continue
        if at >= final_ms or _near(at, at + SFX_PLAY_MS, protected, PROTECTED_MARGIN_MS):
            continue
        times.append((at, kind, move))
        last = at
        if len(times) >= budget:
            break
    if not times:
        return []
    own = sorted((source for source in project.sources if getattr(source, "sound_type", "") == "effects"
                  and source.has_audio and source.media_type == "Audio" and not source.protected_ranges
                  and 0 < source.duration_ms <= SFX_LONGEST_MS), key=lambda item: (item.name.casefold(), item.id))
    steps, sounds, used = [], {}, {}
    probe = probe or _default_probe
    catalog = catalog if catalog is not None else _catalog()
    paths = {normalized_path(source.path): source for source in project.sources if source.path}
    for at, kind, move in times:
        if own:
            source = own[len(used) % len(own)]
            sound_id, length = source.id, source.duration_ms
        else:
            picked = _pick_shipped(kind, len(steps), sounds, catalog, probe, paths, notes)
            if picked is None:
                continue
            sound_id, length, record = picked
            if record is not None and sound_id not in used:
                steps.append(Step("media.add", {"source": record}, "Bring Cutroom's own soft sound into the Media "
                                  "Bin (CC0, shipped with Cutroom).", 0.6))
        used[sound_id] = True
        play = int(min(length, SFX_PLAY_MS, max(1, final_ms - at)))
        steps.append(Step("clip.add", {"source_id": sound_id, "track_id": track.id, "start_ms": int(at),
                                       "in_ms": 0, "duration_ms": play},
                          f"A soft {kind} " + ("with the punch-in" if move == "punch_in" else "as the graphic comes in")
                          + f" ({at / 1000:.1f} s).", 0.55))
    placed = sum(1 for step in steps if step.cmd == "clip.add")
    if not placed:
        return []
    if abs(float(track.gain_db) - chosen["gain_db"]) > 0.01:
        steps.append(Step("track.state", {"track_id": track.id, "gain_db": chosen["gain_db"]},
                          f"The sound accents quiet under the voice ({chosen['gain_db']:g} dB).", 0.6))
    what = "the graphics and punch-ins" if any(move == "punch_in" for _at, _kind, move in times) else "the graphics"
    notes.append(f"{placed} soft sound accent(s) with {what}, {chosen['gain_db']:g} dB under the voice"
                 + (" (your own sounds)." if own else " (Cutroom's own CC0 sounds)."))
    return steps


def _pick_shipped(kind: str, index: int, sounds: dict, catalog, probe, paths, notes):
    """(source id, length, the media.add record or None when it is in the Media Bin already) of a shipped sound of
    ``kind``, the kind's sounds in turn; None when none can be used."""
    from project import normalized_path
    if kind not in sounds:
        usable = []
        # The shipped sounds of the kind, then any downloaded from a free online library (bed_library.fetch_online).
        root = bed_library._online_root()
        online = [("online:" + item["id"], root / item["file"]) for item in bed_library.online_beds()
                  if item.get("kind") == "sound" and item.get("sound") == kind] if root is not None else []
        for asset_id in [*(SHIPPED_SOUNDS.get(kind) or SHIPPED_SOUNDS["whoosh"]), *online]:
            if isinstance(asset_id, tuple):
                asset_id, path = asset_id
            else:
                path = shipped_sound(asset_id, catalog)
            if path is None:
                continue
            existing = paths.get(normalized_path(str(path)))
            if existing is not None:
                if 0 < existing.duration_ms <= SFX_LONGEST_MS:
                    usable.append((existing.id, existing.duration_ms, None))
                continue
            try:
                record = _sound_source(asset_id, path, probe)
            except Exception as error:  # noqa: BLE001 - a sound that cannot be read is skipped
                notes.append(f"A shipped sound could not be read ({str(error)[:80]}).")
                continue
            if 0 < int(record.get("duration_ms") or 0) <= SFX_LONGEST_MS and record.get("has_audio"):
                usable.append((record["id"], int(record["duration_ms"]), record))
        sounds[kind] = usable
    usable = sounds[kind]
    return usable[index % len(usable)] if usable else None


# ----------------------------------------------------------------------------- the music / nasheed bed (final timing)
def _library(library):
    if library is not None:
        return library
    from project import Editor
    return getattr(Editor, "nasheed_library", None)


def nasheed_sources(project, library, *, daff: bool = False) -> list:
    """Media Bin nasheeds the bed may use: in the owner's nasheed library, heard as voice only (or not noted for a
    file of his own folders; "voice and daff" only when the style allows it), never "instruments"; then Cutroom's
    own voice-only beds already in the Media Bin (bed_library), after his."""
    allowed = {"voice only", ""} | ({"voice and daff"} if daff else set())
    found = []
    for source in project.sources:
        if not _bed_media(source):
            continue
        if bed_library.is_shipped_nasheed(source.path):
            found.append(source)
            continue
        if library is None:
            continue
        try:
            track = library.find(source.path)
        except Exception:  # noqa: BLE001 - an unreadable library knows no nasheed
            track = None
        if not track or track.get("missing"):
            continue
        voice = str(track.get("voice") or "")
        if voice not in allowed or (voice == "" and track.get("origin") != "owner"):
            continue
        found.append(source)
    return sorted(found, key=lambda item: (_shipped_bed(item), item.name.casefold(), item.id))


def _bed_media(source) -> bool:
    return (bool(source.path) and source.has_audio and source.media_type in ("Audio", "Video")
            and not source.protected_ranges and int(source.duration_ms or 0) >= 2000)


def bed_steps(project, brief, playbook, removed, cold_ms: int, final_ms: int, notes, *, islamic: bool,
              library=None, phrases=None, probe=None) -> list[Step]:
    """audio.background_nasheed with a nasheed (or, on a video that is not Islamic and only when the owner's words
    ask, music) from the Media Bin: under the voice at the style's level (at most MUSIC_RULE_DB), paused during
    every recitation, cut only at its phrase ends (``phrases``: path -> phrase ends in its own time,
    nasheeds.measure_phrase_ends by default). Never when the timeline has a bed or music already. With no bed of
    the owner's in the Media Bin, Cutroom's own CC0 bed (bed_library.pick, its mood from the words, the design or
    the style) is brought in first with media.add (``probe``: path -> Source) - music on another video when he asks
    for music, a voice-only nasheed on an Islamic video or when he asks for a nasheed."""
    import nasheeds
    instruction = getattr(brief, "instruction", None)
    chosen = settings(playbook)["music"]
    if not _family(playbook, instruction, "sound", "music", chosen["nasheed"] in ("auto", "long")) \
            or _avoided(instruction, "nasheed"):
        return []
    wants_music = _asked(instruction, "music") and not _avoided(instruction, "music")
    long_talk = final_ms >= nasheeds.LONG_TALK_MS
    mode = chosen["nasheed"]
    wants_nasheed = (mode == "auto" or (mode == "long" and long_talk) or _asked(instruction, "nasheed")
                     or (wants_music and islamic)) and mode != "off"
    if not wants_nasheed and not wants_music:
        return []
    playing = {clip.source_id for clip in project.clips}
    bed_track = next((track for track in project.tracks if track.kind == "Audio" and track.name == BACKGROUND_TRACK),
                     None)
    music_on = [source for source in project.sources if source.id in playing
                and getattr(source, "sound_type", "") == "music"]
    if (bed_track is not None and any(clip.track_id == bed_track.id for clip in project.clips)) or music_on:
        notes.append("The music or nasheed already on the timeline stays as it is.")
        return []
    protected = _protected_final(brief, removed, cold_ms)
    free = final_ms - sum(max(0, min(high, final_ms) - max(low, 0)) for low, high in protected)
    if free < MIN_BED_MS:
        return []
    library = _library(library)
    found = nasheed_sources(project, library, daff=chosen["daff"])
    what = "nasheed"
    music_ok = wants_music and not islamic and chosen["music"] != "off"
    if islamic and wants_music and not found:
        notes.append("No ordinary music: this is an Islamic video, so only a voice-only nasheed may be its bed.")
    elif music_ok:
        ordinary = sorted((source for source in project.sources if _bed_media(source)
                           and getattr(source, "sound_type", "") == "music"
                           and not bed_library.is_shipped_nasheed(source.path)),
                          key=lambda item: (_shipped_bed(item), item.name.casefold(), item.id))
        if ordinary:
            found, what = ordinary, "music"
    steps = []
    if not found:
        # Nothing of the owner's (decision 68: his own bed always wins): Cutroom's own CC0 bed, only when his own
        # words ask for music or a nasheed (the owner, 20 Nov 2026: no bed by default yet); on an Islamic video a
        # voice-only nasheed, never music.
        if not (wants_music or _asked(instruction, "nasheed")):
            return []
        kind = "music" if music_ok else "nasheed"
        mood, why = bed_library.mood_for(instruction, chosen["mood"], str(playbook.get("title") or ""))
        # A music bed downloaded for this mood from a free online library (bed_library.fetch_online, before the
        # plan) first, then the one Cutroom ships.
        online = bed_library.online_pick(kind, mood) if not islamic else None
        bed = online if online and online.get("phrase_ends_ms") else bed_library.pick(kind, mood)
        if bed is None:
            notes.append("No " + ("music or nasheed" if wants_music and not islamic else "nasheed")
                         + " in the Media Bin, so the edit has no bed. Add one (mark music as Music) and run it again.")
            return []
        source, step = _shipped_source(project, bed, probe, notes)
        if source is None:
            return []
        if step is not None:
            steps.append(step)
        found, what = [source], "music" if kind == "music" else "nasheed"
        where = "a free online library's" if bed is online else "Cutroom's own"
        notes.append(f"No {'music' if kind == 'music' else 'nasheed'} of yours in the Media Bin, so {where} "
                     f"{bed_library.describe(bed)} was used: a {mood} bed for {why}."
                     + (f" Credit it in the video's description: {bed['credit']}" if bed.get("credit") else ""))
    # Without its phrase ends a nasheed is only played whole (never cut inside a phrase): it must fit between the
    # recitations, or no bed is laid (the command would find no time for it).
    longest = _longest_gap(protected, final_ms)
    phrases = phrases or _default_phrases
    for source in found:
        own_bed = source.bed if isinstance(source, _Bed) else bed_library.known(source.path)
        try:
            given = own_bed.get("phrase_ends_ms") if own_bed else phrases(source.path)
            ends = sorted({int(value) for value in given or ()
                           if isinstance(value, (int, float)) and 0 < value < source.duration_ms})
        except Exception:  # noqa: BLE001 - phrase ends that cannot be measured: the nasheed plays whole
            ends = []
        if ends or source.duration_ms <= longest:
            break
    else:
        notes.append(f"No {what} bed: {found[0].name} is longer than the video between recitations, and its phrase "
                     "ends could not be measured, so it could only be cut inside a phrase.")
        return []
    level = chosen["under_speech_db"]
    args = {"source_id": source.id, "under_speech_db": level}
    if ends:
        args["phrase_ends_ms"] = ends
    notes.append(f"A quiet {what} bed ({source.name}) at {level:g} dB under the voice"
                 + (", paused during every recitation." if protected else "."))
    return steps + [Step("audio.background_nasheed", args, f"Lay {source.name} quietly under the whole video "
                         f"({level:g} dB under speech" + (", paused during recitation)." if protected else ")."),
                         0.6)]


class _Bed:
    """A shipped bed that is not in the Media Bin yet (its media.add step comes first): what bed_steps reads."""

    def __init__(self, record: dict, bed: dict):
        self.id, self.path, self.name = record["id"], record["path"], record["name"]
        self.duration_ms = int(record.get("duration_ms") or 0)
        self.bed = bed


def _shipped_bed(source) -> bool:
    return bed_library.known(source.path) is not None


def _shipped_source(project, bed: dict, probe, notes):
    """(the source to lay, its media.add step or None when the bed is in the Media Bin already) of a shipped bed;
    (None, None) when its file cannot be read."""
    from project import normalized_path
    path = bed_library.path_of(bed)
    for source in project.sources:
        if source.path and normalized_path(source.path) == normalized_path(str(path)) and _bed_media(source):
            return source, None
    try:
        record = bed_library.source_record(bed, probe or _default_probe)
    except Exception as error:  # noqa: BLE001 - a bed that cannot be read: no bed, said plainly
        notes.append(f"Cutroom's own bed {bed.get('title')} could not be read ({str(error)[:80]}), so the edit has no "
                     "bed.")
        return None, None
    if not record.get("has_audio") or int(record.get("duration_ms") or 0) < 2000:
        notes.append(f"Cutroom's own bed {bed.get('title')} has no usable sound, so the edit has no bed.")
        return None, None
    where = "shipped with Cutroom" if bed_library.shipped(record["path"]) else "from a free online library"
    step = Step("media.add", {"source": record}, f"Bring the bed \"{record['name']}\" into the Media Bin "
                f"({bed.get('licence') or 'CC0-1.0'}, {where}).", 0.6)
    return _Bed(record, bed), step


def _longest_gap(protected, final_ms: int) -> int:
    """The longest stretch of the final timeline outside the protected ranges."""
    longest, cursor = 0, 0
    for low, high in sorted(protected):
        longest = max(longest, min(low, final_ms) - cursor)
        cursor = max(cursor, high)
    return max(longest, final_ms - cursor)


def _default_phrases(path) -> list[int]:
    import nasheeds
    return nasheeds.measure_phrase_ends(path)


# ----------------------------------------------------------------------------- the one call after the graphics
def crafts(project, brief, playbook, slots, removed, *, islamic: bool, cold_ms: int, final_ms: int, steps=(),
           library=None, measure=None, probe=None, catalog=None, phrases=None, graphics=None,
           look: str = "") -> Crafted:
    """Every craft but the fillers, for edit_compile.compile_plan: ``project`` and ``removed`` as the structure
    pass saw them (the timeline before the cuts), ``slots`` the graphics on the final timing, ``steps`` the steps
    compiled so far (a clip another step lays out gets no transition; its punch-ins get a sound), ``graphics`` the
    compiled graphic steps (a slot left out gets no sound; None: every slot counts). ``library``: the nasheed library
    (project.Editor.nasheed_library when None); ``measure`` (project, clip id) -> grey-world gains, ``probe`` (path)
    -> Source, ``catalog`` and ``phrases`` (path) -> phrase ends stand in for the frame render, the media probe,
    the shipped asset catalog and the nasheed's measured phrase ends. ``look``: the design's motion look (the
    animations' colours), which the footage's grade follows when nothing else names one."""
    made = Crafted()
    notes = made.notes
    made.first += colour_steps(project, brief, playbook, notes, measure=measure, look=look)
    made.first += cleaning_steps(project, brief, playbook, notes)
    taken = {step.args.get(name) for step in steps or () if step.cmd not in SAFE_ON_CLIP
             for name in ("clip_id", "outgoing_id", "incoming_id") if isinstance(step.args, dict)}
    removed = list(removed or ())
    shots = transition_steps(project, brief, playbook, removed, cold_ms, final_ms, notes, taken)
    made.last += shots
    made.last += jump_steps(project, brief, playbook, removed, cold_ms, final_ms, notes, islamic=islamic,
                            shot_steps=shots)
    made.last += sfx_steps(project, brief, playbook, slots, removed, cold_ms, final_ms, notes, islamic=islamic,
                           probe=probe, catalog=catalog, punches=punch_marks(project, steps, removed, cold_ms),
                           graphics=graphics)
    made.last += bed_steps(project, brief, playbook, removed, cold_ms, final_ms, notes, islamic=islamic,
                           library=library, phrases=phrases, probe=probe)
    return made


__all__ = ["Crafted", "DEFAULTS", "JUMP_COMMAND", "SHIPPED_SOUNDS", "attach", "bed_steps", "cleaning_steps",
           "colour_steps", "crafts", "enhance_targets", "filler_ranges", "filler_step", "gentle_balance",
           "jump_cut_times", "jump_steps",
           "nasheed_sources", "punch_marks", "settings", "sfx_asked", "sfx_refused", "sfx_steps", "shipped_sound",
           "shot_changes", "transition_steps", "transitions_at_cuts"]
