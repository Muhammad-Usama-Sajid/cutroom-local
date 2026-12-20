"""Per-clip audio cleanup and tone: noise reduction, voice denoise, rumble filter,
gate, EQ, de-esser, compressor and limiter, rendered by the shared preview/export
audio graph.

Values live on the clip (``Clip.audio_processing``, a small validated dict).
Missing keys mean "off", so old projects and untouched clips render exactly as
before. Presets are plain value sets the user can still edit afterwards.

De-ess (plan v2 B3) is FFmpeg's deesser: it turns down only the sharp "s" and
"sh" moments, by up to about 14 dB at 100 %; the rest of the voice is left alone
(the old way, a treble cut with ``high_db``, dulled every word).

Voice denoise is FFmpeg's arnndn (RNNoise, a small neural network for speech).
It needs a model file (.rnnn): Cutroom ships Xiph RNNoise's own model,
resources/models/rnnoise/std.rnnn (BSD-3-Clause, decision 56;
docs/research/rnnoise-models.md), used when the owner picked none
(set_rnnoise_model). Without any model the setting stays on the clip but adds
nothing to the sound; rnnoise_model() is None and the Sound panel says what is
needed.

Sound profiles (Phase E rank 6): Talk is the ordinary chain; Recitation and Bayan in a mosque set ``profile`` and
build their own gentle chain (profile_filters): no gate, held-down settings, a measured level (``level_db``) and a
4x oversampled limiter under -1 dBTP; nothing changes pitch, speed or length (afftdn's 25 ms delay is taken out).
"""

from __future__ import annotations

import os
from pathlib import Path
import sys


class _Limits(dict):
    """The settings table. Iterating it (keys, items, len) lists the settings the Audio Cleanup... dialog shows as
    boxes; ``in`` and ``[]`` also know a sound profile's own settings (PROFILE_LIMITS), so the editor keeps them on
    the clip and validate() accepts them, while the dialog (main_window, not this batch's file) still finds a label
    for every key it lists."""

    def __init__(self, shown: dict, extra: dict) -> None:
        super().__init__(shown)
        self.extra = dict(extra)

    def __contains__(self, key) -> bool:
        return dict.__contains__(self, key) or key in self.extra

    def __getitem__(self, key):
        return dict.__getitem__(self, key) if dict.__contains__(self, key) else self.extra[key]

    def get(self, key, default=None):
        return self[key] if key in self else default


# A sound profile's own settings (Phase E rank 6): which profile shapes the chain, and the level change its
# background measurement found (it comes before the profile's true-peak limiter, so the ceiling holds).
PROFILE_LIMITS = {
    "profile": (0, 0, 2),     # 0 = none (the ordinary chain), 1 = Recitation, 2 = Bayan in a mosque.
    "level_db": (0, -24, 24),  # The profile's level change to the loudness target, measured; 0 = none.
}

# name: (default/off value, minimum, maximum)
LIMITS = _Limits({
    "highpass_hz": (0, 0, 400),        # 0 = off; removes rumble/handling noise below this.
    "denoise_db": (0, 0, 40),          # FFT noise reduction strength (afftdn nr), 0 = off.
    "noise_floor_db": (-45, -80, -20), # Estimated background-noise level (Measure from clip).
    "voice_denoise": (0, 0, 100),      # RNNoise strength in % (arnndn mix), 0 = off; needs a model file.
    "gate_db": (0, -80, 0),            # Noise gate threshold in dBFS, 0 = off.
    "low_db": (0, -15, 15),            # Low shelf at 120 Hz.
    "mid_db": (0, -15, 15),            # Presence peak at 2.5 kHz.
    "high_db": (0, -15, 15),           # High shelf at 8 kHz.
    "deess": (0, 0, 100),              # De-esser strength in %, 0 = off.
    "compress": (0, 0, 1),             # 0 off, 1 gentle speech compressor.
    "limit_db": (0, -12, 0),           # Brick-wall ceiling in dBFS, 0 = off.
}, PROFILE_LIMITS)
# The RNNoise model: the owner's choice (kept in this environment variable, so a render started from here - also
# in another process - uses it), else the first .rnnn file in resources/models/rnnoise: Cutroom ships Xiph RNNoise's
# own model there, std.rnnn (BSD-3-Clause; the owner's decision 56, 14 November 2026; docs/research/rnnoise-models.md).
MODEL_ENV = "CUTROOM_RNNOISE_MODEL"
MODEL_FOLDER = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "resources" / "models" / "rnnoise"
SHIPPED_MODEL = "std.rnnn"
SHIPPED_MODEL_SHA256 = "6b8943dc4a9b6b24425873992a44f29c0577503276456af46a8854774faeb294"
MODEL_HEADER = b"rnnoise-nu model file version 1"
MODEL_MAX_BYTES = 20 * 1024 * 1024
NO_MODEL = ("Voice denoise needs an RNNoise model file (.rnnn), and Cutroom's own (std.rnnn) is missing from this "
            "copy. Press Model File... and choose one; until then Voice denoise changes nothing.")
# The voice model (RNNoise, shipped in resources/models/rnnoise) in the ordinary speech chain. Measured 18 Nov 2026 on
# the owner's IMG_7232 (a quiet room, after a -14 LUFS loudness step): the old chain put the speech 3.4 dB further
# above the room than the source, with the model at 85 % 21.5 dB (his target: at least 15).
TALK_VOICE_DENOISE = 85

PRESETS = {
    "Off": {},
    "Voice clarity": {"highpass_hz": 80, "voice_denoise": TALK_VOICE_DENOISE, "denoise_db": 12, "mid_db": 3, "compress": 1,
                      "limit_db": -1},
    "Reduce background noise": {"highpass_hz": 60, "denoise_db": 20, "gate_db": -50},
    "Loud and clear (boost)": {"mid_db": 2, "compress": 1, "limit_db": -1},
    "Warm music": {"low_db": 3, "high_db": 2, "limit_db": -1},
}

# ----- Sound profiles (Phase E rank 6, wave 1 batch E): Talk, Recitation, Bayan in a mosque.
# The numbers come from docs/research/deep-2026-11-13/05-engine-audio-video.md sections 2.10 and 2.12 (read
# 13 November 2026) and the Islamic rules in docs/DECISIONS.md (R07, X1, 27: the recitation is protected and never
# cut or sped up; report 05 adds "never processed harshly"). The true-peak ceiling is the one the streaming sites
# ask for: "keep true peak below -1 dBTP" (https://support.spotify.com/us/artists/article/loudness-normalization/,
# fetched 13 November 2026; the same -1 dBTP as media_engine.LOUDNESS_TRUE_PEAK_DB). Section 2.12 is reasoned
# guidance, not measured on real recitations: the owner's ear decides (owner question 36: keep the room's reverb).
PROFILE_NUMBERS_READ = "2026-11-13"
PROFILES = {"Talk": 0, "Recitation": 1, "Bayan in a mosque": 2}
PROFILE_NAMES = {number: name for name, number in PROFILES.items()}
PROFILE_VALUES = {
    # The ordinary speech chain (the same values as the "Voice clarity" preset); no profile of its own.
    "Talk": {"highpass_hz": 80, "voice_denoise": TALK_VOICE_DENOISE, "denoise_db": 12, "mid_db": 3, "compress": 1,
             "limit_db": -1},
    # Gentle only: rumble cut well under a reciter's lowest notes, light noise reduction (6 dB at most at the
    # floor, so the reverb tail above the noise is left alone), a gentle de-esser (the sibilant letters are part of
    # tajweed), no gate, no compressor, no de-reverb; the level and the true-peak limiter come from the profile.
    "Recitation": {"profile": 1, "highpass_hz": 70, "denoise_db": 6, "deess": 15},
    # A talk recorded in a hard, echoing mosque hall: rumble cut, the boom of the room (around 250 Hz) turned down
    # 4 dB, presence +2 dB for the consonants, moderate noise reduction, and a gentle expander that lowers the echo
    # between words by 6 dB at most (no compressor: it would lift the echo against the voice again). FFmpeg filters
    # only; the stronger tool is Reduce echo (de-reverb)... (dereverb.py, WPE), which renders a new sound file.
    "Bayan in a mosque": {"profile": 2, "highpass_hz": 90, "denoise_db": 10, "deess": 25, "mid_db": 2},
}
# The most a profile lets the ordinary settings do, whatever the clip holds (EQ: either way). A gate, the fast
# speech compressor and the plain limiter are left out under a profile: it brings its own dynamics.
PROFILE_CAPS = {
    1: {"highpass_hz": 100, "denoise_db": 10, "voice_denoise": 30, "deess": 30, "low_db": 6, "mid_db": 6,
        "high_db": 6},
    2: {"highpass_hz": 150, "denoise_db": 16, "voice_denoise": 60, "deess": 50, "low_db": 9, "mid_db": 9,
        "high_db": 9},
}
TALK_SHAPED = ("highpass_hz", "voice_denoise", "denoise_db", "deess", "mid_db", "compress",
               "limit_db")  # What Talk sets (or clears).
# The Talk chain AFTER Enhance Speech (speech_enhance.py, DPDFNet at ENHANCED_STRENGTH %): the same rumble cut,
# presence, compressor and limiter, but no second noise reduction (no RNNoise, no afftdn). Measured 20 Nov 2026 on
# the owner's IMG_7232 / 7230 / 7233 (whole files, each chain followed by the same -14 LUFS step, 20 ms windows;
# scratchpad voicecolour/measure_voice2.py), speech above the room against the source, and how much the voice itself
# changed (log-spectral distance of the loud frames, dB, lower is more natural):
#   Talk (RNNoise 85 % + afftdn 12)           +21.6 / +22.6 / +23.6 dB   voice change 6.0 / 6.2 / 6.3   40 ms late
#   Enhance 90 % + this chain                 +17.3 / +18.9 / +19.5 dB   voice change 4.6 / 4.6 / 5.1    5 ms late
#   Enhance 95 % + this chain                 +21.2 / +24.4 / +25.3 dB   voice change 5.2 / 5.2 / 6.0
#   Enhance 100 % (any chain)                 +28 to +87 dB: the room becomes digital silence and the room frames'
#                                             flatness and frame-to-frame change jump ~50 % (a "dead", twinkling room)
#   Enhance 85-95 % + the full Talk chain     +25 to +33 dB but voice change 7.6-8.9 and 3-6 dB duller (double NR)
# 90 % keeps the owner's target (at least +15 dB) with the most natural voice; no chain clipped a sample.
ENHANCED_STRENGTH = 90
ENHANCED_TALK = {"highpass_hz": 80, "mid_db": 3, "compress": 1, "limit_db": -1}


def enhanced_talk_values() -> dict:
    """The cleanup values for a talk clip whose sound Enhance Speech has cleaned (ENHANCED_TALK)."""
    return dict(ENHANCED_TALK)
PROFILE_TARGET_LUFS = -16.0   # Talks and recitations (audio_meter's -16); the Sound panel passes its own target.
TRUE_PEAK_DB = -1.0           # The ceiling every profile keeps (dBTP).
LIMITER_CEILING_DB = -1.3     # The limiter's ceiling at 4x oversampling: a little under -1 dBTP for the way back.
LIMITER_MOST_DB = 3.0         # The measured level is never set so high that the limiter takes more than this off
LIMITER_RELEASE_MS = 400      # the loudest peak; with a slow release it only catches peaks, so it never pumps.
# FFmpeg's afftdn (9.0.2) gives its sound 1200 samples (25 ms) late at 48 kHz and drops as much at the end (measured
# 13 November 2026 with a click; tests/test_recitation_profile.py checks it). The ordinary chain still has this
# 25 ms shift; the profiles take it back out.
AFFTDN_DELAY_SAMPLES = 1200
BAYAN_BOOM = "equalizer=f=250:t=q:w=1:g=-4"
BAYAN_EXPANDER = "agate=threshold=0.02:ratio=1.5:range=0.5:attack=10:release=300:knee=4"  # -34 dBFS, -6 dB at most.
# Owner question 37 (default: a button plus a suggestion): what the Sound panel says under Bayan in a mosque.
BAYAN_DEREVERB_HINT = ("Still too much echo? Reduce Echo... in Repair (a de-reverb) takes the room's echo out of "
                       "the voice itself.")


def measure_noise_floor(path, in_ms: int = 0, out_ms: int | None = None, cancel_event=None,
                        highpass_hz: float = 0) -> float:
    """Background level (dBFS) of a clip's source range: full-band RMS over 50 ms
    windows, quietest 10 %, +3 dB headroom. ``highpass_hz`` measures after that rumble cut, as the noise reduction
    behind it hears the sound (a sound profile). Blocking (run in a worker)."""
    import math
    import subprocess
    import proc_guard
    import media_engine as engine
    ffmpeg, _ = engine.discover_tools()
    command = [ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-ss", f"{in_ms / 1000:.3f}"]
    if out_ms is not None:
        command += ["-t", f"{max(1, out_ms - in_ms) / 1000:.3f}"]
    command += ["-i", str(path), "-map", "0:a:0", "-af",
                (f"highpass=f={highpass_hz:g}," if highpass_hz else "") +
                "asetnsamples=n=2400,astats=metadata=1:reset=1,ametadata=mode=print:key=lavfi.astats.Overall.RMS_level:file=-",
                "-f", "null", "-"]
    engine._check_cancel(cancel_event)
    result = proc_guard.run(command, capture_output=True, text=True, timeout=600, **engine._process_options())
    engine._check_cancel(cancel_event)
    levels = sorted(float(line.split("=", 1)[1]) for line in result.stdout.splitlines()
                    if line.startswith("lavfi.astats.Overall.RMS_level=") and "inf" not in line)
    if not levels:
        return LIMITS["noise_floor_db"][0]
    quiet = levels[max(0, len(levels) // 10 - 1)] + 3
    low, high = LIMITS["noise_floor_db"][1:]
    return round(max(low, min(high, quiet)), 1) if math.isfinite(quiet) else LIMITS["noise_floor_db"][0]


# Plan v2 section 6.3 row 10: the denoise strength suggested from the noise floor the Meters panel learnt (the
# quietest parts heard), judged against the sound's loudness when it is known: (the gap in dB up to, strength dB).
DENOISE_STEPS = ((12.0, 30), (20.0, 20), (30.0, 12), (40.0, 6))
DENOISE_CLEAN_FLOOR_DB = -60.0   # A background this quiet needs no noise reduction, whatever the loudness.
DENOISE_FLOOR_ONLY_LEVEL = -20.0  # Without a loudness, the voice is taken to be about this loud (dBFS).


def suggest_denoise(floor_db, loudness_lufs=None) -> dict:
    """The noise reduction to suggest for a background at ``floor_db`` (dBFS, the Meters panel's floor line) under
    sound of ``loudness_lufs``: {"denoise_db" (0 = none needed), "noise_floor_db" (for the clip's settings),
    "gap_db", "text" (one plain sentence)}. The quieter the background next to the voice, the gentler the
    reduction; never more than 30 dB, which starts to sound like water."""
    import math
    if floor_db is None or not math.isfinite(float(floor_db)):
        return {"denoise_db": 0, "noise_floor_db": LIMITS["noise_floor_db"][0], "gap_db": None,
                "text": "Play a few seconds with a pause in them, so the background can be measured."}
    floor = float(floor_db)
    level = float(loudness_lufs) if loudness_lufs is not None and math.isfinite(float(loudness_lufs)) \
        else DENOISE_FLOOR_ONLY_LEVEL
    gap = level - floor
    low, high = LIMITS["noise_floor_db"][1:]
    setting = round(max(low, min(high, floor + 3)), 1)
    strength = 0 if floor <= DENOISE_CLEAN_FLOOR_DB else next(
        (value for limit, value in DENOISE_STEPS if gap < limit), 0)
    if not strength:
        text = f"The background is quiet (about {floor:.0f} dBFS): no noise reduction is needed."
    else:
        text = (f"The background is about {floor:.0f} dBFS, {gap:.0f} dB under the sound: Reduce noise at "
                f"{strength} dB would suit it.")
    return {"denoise_db": strength, "noise_floor_db": setting, "gap_db": round(gap, 1), "text": text}


# What "on" means for a setting a model sends as true (20 Nov 2026: Claude's voice step sent "deess": true and
# "compress": true, and the whole step failed "must be between 0 and 100" twice): the setting's usual strength - the
# Talk chain's, else the gentle profile's. A setting with no on and off (the noise floor, the profile, its level)
# has none: true stays an error there.
ON_VALUES = {"highpass_hz": 80, "denoise_db": 12, "voice_denoise": TALK_VOICE_DENOISE, "gate_db": -50, "low_db": 3,
             "mid_db": 3, "high_db": 2, "deess": 25, "compress": 1, "limit_db": -1}


def on_off(values: dict) -> dict:
    """``values`` with each true / false of a setting that can be switched on turned into its number: true its
    usual strength (ON_VALUES), false off (its default). Other values are left as they are."""
    return {name: ((ON_VALUES[name] if value else LIMITS[name][0])
                   if isinstance(value, bool) and name in ON_VALUES else value)
            for name, value in values.items()}


def validate(values) -> None:
    """Checks audio cleanup settings. A true / false strength is accepted and written back into ``values`` as its
    number (on_off): the command's own checking, so a model's true means on."""
    if not isinstance(values, dict) or any(name not in LIMITS for name in values):
        raise ValueError("Invalid audio cleanup settings.")
    if any(isinstance(value, bool) for value in values.values()):
        values.update(on_off(values))
    for name, value in values.items():
        _default, low, high = LIMITS[name]
        if type(value) not in (int, float) or not low <= value <= high:
            raise ValueError(f"Audio cleanup '{name}' must be between {low} and {high}.")
    if "profile" in values and values["profile"] != int(values["profile"]):
        raise ValueError("Audio cleanup 'profile' is 0 (none), 1 (Recitation) or 2 (Bayan in a mosque).")


def filters(values, *, limiter: bool = True) -> list[str]:
    """FFmpeg audio filters (empty when everything is off). A sound profile (``profile`` 1 or 2) builds its own
    chain (profile_filters); ``limiter=False`` leaves out its true-peak limiter."""
    if not values:
        return []
    if values.get("profile"):
        return profile_filters(values, limiter=limiter)
    result = []
    if values.get("highpass_hz"):
        result.append(f"highpass=f={values['highpass_hz']:g}")
    if values.get("voice_denoise"):
        model = rnnoise_model()
        if model is not None:  # No model: nothing is added (the panel says what is needed).
            from media_engine import lut_filter_path  # The same two-level escaping as a .cube path.
            result.append(f"arnndn=m={lut_filter_path(str(model))}:mix={values['voice_denoise'] / 100:.3f}")
    if values.get("denoise_db"):
        # afftdn only removes noise at/below its floor estimate; the floor must
        # match the recording (measured from the clip's quietest moments).
        result.append(f"afftdn=nr={values['denoise_db']:g}:nf={values.get('noise_floor_db', -45):g}")
    if values.get("gate_db"):
        result.append(f"agate=threshold={10 ** (values['gate_db'] / 20):.6f}:ratio=4:attack=5:release=120")
    if values.get("low_db"):
        result.append(f"bass=g={values['low_db']:g}:f=120")
    if values.get("mid_db"):
        result.append(f"equalizer=f=2500:t=q:w=1:g={values['mid_db']:g}")
    if values.get("high_db"):
        result.append(f"treble=g={values['high_db']:g}:f=8000")
    if values.get("deess"):
        result.append(deesser(values["deess"]))
    if values.get("compress"):
        result.append("acompressor=threshold=0.125:ratio=3:attack=10:release=200:makeup=2")
    if values.get("limit_db"):
        result.append(f"alimiter=limit={10 ** (values['limit_db'] / 20):.6f}:attack=5:release=50:level=false")
    return result


def deesser(strength) -> str:
    """FFmpeg's deesser for a strength of 1-100 %. Measured on a 5-9 kHz hiss burst over a low tone (FFmpeg 9):
    25 % turns the burst down about 6 dB, 50 % about 10 dB, 100 % about 14 dB; the tone between the bursts is not
    touched. ``i`` is how readily it reacts, ``m`` how far it may turn down (lower is further)."""
    share = max(0.0, min(100.0, float(strength))) / 100
    return f"deesser=i={0.7 + 0.3 * share:.3f}:m={0.95 - 0.5 * share:.3f}:f=0.5:s=o"


def profile_values(name: str, *, noise_floor_db=None, level_db: float = 0.0) -> dict:
    """The cleanup values of a sound profile by name (PROFILES), with the measured noise level and level change
    when known. Talk is the ordinary chain (no ``profile`` key)."""
    if name not in PROFILE_VALUES:
        raise ValueError(f"The sound profile is one of {', '.join(PROFILES)}.")
    values = dict(PROFILE_VALUES[name])
    if noise_floor_db is not None and values.get("denoise_db"):
        low, high = LIMITS["noise_floor_db"][1:]
        values["noise_floor_db"] = round(max(low, min(high, float(noise_floor_db))), 1)
    if values.get("profile") and level_db:
        low, high = LIMITS["level_db"][1:]
        values["level_db"] = round(max(low, min(high, float(level_db))), 1)
    return values


def profile_name(values) -> str:
    """The sound profile a clip's values follow: "Recitation", "Bayan in a mosque", "Talk" (the ordinary chain
    whose rumble cut, noise reduction, de-ess, presence and dynamics are exactly Talk's; a gate, bass or treble
    from Audio Cleanup... may be on too) or "" (none of them)."""
    number = int((values or {}).get("profile", 0) or 0)
    if number:
        return PROFILE_NAMES.get(number, "")
    shaped = {key: value for key, value in (values or {}).items() if key in TALK_SHAPED and value}
    return "Talk" if shaped == PROFILE_VALUES["Talk"] else ""


def with_profile(values, name: str, *, noise_floor_db=None, level_db: float = 0.0) -> dict:
    """A clip's cleanup values with the sound profile ``name``: it replaces what the Sound panel shows (PANEL_KEYS;
    as a preset does, a treble cut too); Recitation and Bayan also drop the gate (their chain leaves it out
    anyway) and the voice model's strength (their chain has its own, gentle one - recitation is never treated like
    talk). The measured noise level and the bass stay."""
    kept = {key: value for key, value in (values or {}).items()
            if key not in PANEL_KEYS and not (key == "high_db" and value < 0)
            and not (key in ("gate_db", "voice_denoise") and PROFILES[name])}
    return {**kept, **profile_values(name, noise_floor_db=noise_floor_db, level_db=level_db)}


# ----- The Recitation profile by itself (the owner's decision 62, question 109, 14 November 2026): protected
# recitation is treated gently without a button. A clip's cleanup is one chain for the whole clip, so a clip takes
# it when at least RECITATION_SHARE of what it plays is protected recitation (QUESTIONS/OPEN.md has the question);
# a clip with less keeps its own chain (the Sound panel says so). Only the sound changes, never the timing.
PANEL_KEYS = ("highpass_hz", "denoise_db", "deess", "mid_db", "compress", "limit_db", "profile", "level_db")
RECITATION_SHARE = 0.5


def recitation_share(project, clip) -> float:
    """How much of what the clip plays (its source range) lies in protected ranges (recitation, quotations): 0-1."""
    try:
        source = project.source(clip.source_id)
    except (KeyError, ValueError):
        return 0.0
    span = clip.out_ms - clip.in_ms
    if span <= 0:
        return 0.0
    parts = sorted((max(int(start), clip.in_ms), min(int(end), clip.out_ms))
                   for start, end in (getattr(source, "protected_ranges", None) or ())
                   if int(start) < clip.out_ms and int(end) > clip.in_ms)
    covered, reached = 0, clip.in_ms
    for start, end in parts:
        start = max(start, reached)
        if end > start:
            covered += end - start
            reached = end
    return covered / span


def takes_recitation(project, clip) -> bool:
    """Whether Cutroom gives this clip the Recitation profile by itself: an Islamic video (nasheeds.is_islamic), a
    clip that plays its own sound from a video or sound file, and at least RECITATION_SHARE of it is protected."""
    from nasheeds import is_islamic
    try:
        source = project.source(clip.source_id)
    except (KeyError, ValueError):
        return False
    if (clip.is_group or not clip.sound or not source.has_audio or source.media_type not in ("Video", "Audio")
            or getattr(source, "is_composition", False)):
        return False
    return recitation_share(project, clip) >= RECITATION_SHARE and is_islamic(project)


def recitation_cleanup(project, clip, values: dict) -> dict:
    """The cleanup ``values`` asked for this clip, under decision 62: a clip that takes recitation
    (takes_recitation) and is cleaned with the ordinary chain (a preset, Talk, Repair, Audio Cleanup..., a plan's
    audio.processing) gets the Recitation profile instead. Cleanup switched off ({}) and a profile the owner chose
    (Recitation measured, Bayan in a mosque) stay as asked."""
    if not values or values.get("profile") or not takes_recitation(project, clip):
        return values
    return with_profile(values, "Recitation")


def apply_recitation_profile(project, source_id: str) -> list[str]:
    """When protected ranges are set on a media file (decision 62): every clip of it on the timeline that takes
    recitation and has no profile of its own gets the Recitation profile (its other cleanup replaced as a preset
    replaces it). Changes ``project`` in place (the Editor's copy, inside its one undo step); the ids changed."""
    changed = []
    for clip in project.clips:
        if clip.source_id != source_id or (clip.audio_processing or {}).get("profile"):
            continue
        if takes_recitation(project, clip):
            clip.audio_processing = with_profile(dict(clip.audio_processing or {}), "Recitation")
            changed.append(clip.id)
    return changed


# ----- Reduce Echo OFFERED on recitation (the owner's answer R36, 14 November 2026: "Reduce Echo may be offered on
# recitation, never by itself; he listens and chooses"). On a clip holding protected recitation the Sound panel
# offers it: a short preview to hear (the recording, a short pause, then the same seconds with less echo) and a
# button that applies it. Only that click applies it (audio.dereverb with recitation_choice, from the panel). The
# Recitation profile has no de-reverb in its chain; Complete Edit, Clean with Rules, AI plans and agents cannot run
# audio.dereverb on recitation (auto_plan.NOT_FOR_MODELS, and the command refuses every source but the owner's own:
# dereverb.OWNER_SOURCES).
ECHO_PREVIEW_S = 6.0            # The preview: this much of the recitation as recorded ...
ECHO_PREVIEW_GAP_S = 0.6        # ... a short silence ...
ECHO_OFFER_STRENGTH = "light"   # ... then the same seconds with less echo, at the gentle strength the offer uses.
ECHO_PREVIEW_RATE = 48000
ECHO_PREVIEW_LEAD_S = 1.0       # The sound before the preview, the de-reverb's history (as dereverb.LEAD_S).
_ECHO_REDUCED_NAME = (" de-reverb light ", " de-reverb medium ", " de-reverb strong ")


def echo_reduced(project, clip) -> bool:
    """Whether the clip plays a sound file Reduce Echo rendered (dereverb.dereverb_clip_media names it
    "<media> de-reverb <strength> <code>.wav")."""
    try:
        source = project.source(clip.source_id)
    except (KeyError, ValueError):
        return False
    name = Path(source.path or "").name.lower()
    return name.endswith(".wav") and any(part in name for part in _ECHO_REDUCED_NAME)


def offers_echo(project, clip) -> bool:
    """Whether the Sound panel offers Reduce Echo on this clip (R36): a clip that plays its own sound from a video or
    sound file, holds protected recitation (dereverb.is_recitation: a protected range or the Recitation profile),
    and whose echo was not reduced yet."""
    import dereverb
    try:
        source = project.source(clip.source_id)
    except (KeyError, ValueError):
        return False
    if (clip.is_group or not clip.sound or not source.has_audio or source.media_type not in ("Video", "Audio")
            or getattr(source, "is_composition", False)):
        return False
    return dereverb.is_recitation(project, clip) and not echo_reduced(project, clip)


def ranges_in_render(project, clip) -> list[list[int]]:
    """The clip's protected ranges on the clock of its rendered sound file (Reduce Echo's WAV starts at the clip's In
    and is out_ms - in_ms long), so a recitation whose echo was reduced stays protected from cuts."""
    source = project.source(clip.source_id)
    span = clip.out_ms - clip.in_ms
    result = []
    for start, end in getattr(source, "protected_ranges", None) or ():
        first, last = max(0, int(start) - clip.in_ms), min(span, int(end) - clip.in_ms)
        if last > first:
            result.append([first, last])
    return result


def echo_preview_start(project, clip, playhead_ms=None, seconds: float = ECHO_PREVIEW_S) -> int:
    """Where the preview starts on the media's clock: at the playhead when it is on the clip, else where the clip's
    first protected recitation starts (else its In); never so late that the preview runs past the clip's Out."""
    if playhead_ms is not None and clip.start_ms <= int(playhead_ms) < clip.end_ms:
        start = clip.in_ms + round((int(playhead_ms) - clip.start_ms) * clip.speed)
    else:
        source = project.source(clip.source_id)
        starts = [max(int(first), clip.in_ms) for first, last in getattr(source, "protected_ranges", None) or ()
                  if int(first) < clip.out_ms and int(last) > clip.in_ms]
        start = min(starts) if starts else clip.in_ms
    return max(clip.in_ms, min(start, clip.out_ms - int(seconds * 1000)))


def echo_preview_samples(samples, lead: int, strength: str = ECHO_OFFER_STRENGTH):
    """(before, after) of a preview: ``samples`` (mono floats) hold ``lead`` samples of history and then the part to
    hear; after is that part de-reverbed with the history in front of it, as the full render does it."""
    import numpy as np
    import dereverb
    data = np.asarray(samples, dtype=np.float64).reshape(-1)
    after = dereverb.dereverb_samples(data, strength)
    return data[lead:], np.asarray(after)[lead:]


def echo_preview(project, clip_id: str, folder, *, playhead_ms=None, strength: str = ECHO_OFFER_STRENGTH,
                 seconds: float = ECHO_PREVIEW_S, cancel_event=None) -> Path:
    """A short WAV to hear before choosing (R36): the recording, ECHO_PREVIEW_GAP_S of silence, then the same
    seconds with less echo; 48 kHz mono, written in ``folder``. Nothing in the project changes. Blocking (run in a
    worker); the clip's other cleanup is not in it, so the two halves differ only by the echo."""
    import subprocess
    import uuid
    import wave
    import numpy as np
    import dereverb
    import media_engine as engine
    import proc_guard
    if strength not in dereverb.STRENGTHS:
        raise ValueError("The strength is light, medium or strong.")
    clip = project.clip(clip_id)
    source = project.source(clip.source_id)
    if not source.path or not Path(source.path).is_file():
        raise ValueError(f"The media file of {source.name} is missing. Relink it first.")
    length_ms = max(100, min(int(seconds * 1000), clip.out_ms - clip.in_ms))
    start = echo_preview_start(project, clip, playhead_ms, length_ms / 1000)
    first = max(0, start - int(ECHO_PREVIEW_LEAD_S * 1000))
    rate = ECHO_PREVIEW_RATE
    lead = (start - first) * rate // 1000
    total = lead + length_ms * rate // 1000
    ffmpeg, _ffprobe = engine.discover_tools()
    command = [ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-ss", f"{first / 1000:.3f}",
               "-t", f"{(start - first + length_ms) / 1000 + 1:.3f}", "-i", str(source.path), "-map", "0:a:0", "-vn",
               "-af", f"aresample={rate},apad=whole_len={total},atrim=end_sample={total}",
               "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"]
    engine._check_cancel(cancel_event)
    try:
        result = proc_guard.run(command, capture_output=True, timeout=300, **engine._process_options())
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError(f"FFmpeg could not read the sound of {source.name}: {error}") from error
    engine._check_cancel(cancel_event)
    if result.returncode != 0:
        raise ValueError(f"FFmpeg could not read the sound of {source.name}.")
    usable = len(result.stdout) // 4 * 4
    data = np.frombuffer(result.stdout[:usable], dtype="<f4").astype(np.float64)
    data = np.concatenate([data, np.zeros(max(0, total - len(data)))])[:total]
    before, after = echo_preview_samples(data, lead, strength)
    engine._check_cancel(cancel_event)
    joined = np.concatenate([before, np.zeros(int(ECHO_PREVIEW_GAP_S * rate)), after])
    target = Path(folder)
    target.mkdir(parents=True, exist_ok=True)
    path = target / f"echo preview {uuid.uuid4().hex[:8]}.wav"
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(rate)
        output.writeframes(np.clip(np.round(joined * 32767.0), -32768, 32767).astype("<i2").tobytes())
    return path


def _profile_stages(values) -> tuple[list[str], list[str]]:
    """A profile's chain in two parts: the cleaning before its level change (measured for the level), and the
    dynamics after it (Bayan's expander, judged at the levelled sound). The ordinary gate, fast compressor and
    plain limiter are left out; every other setting is held to the profile's caps."""
    profile = int(values.get("profile", 0))
    caps = PROFILE_CAPS[profile]

    def capped(name):
        value = float(values.get(name, 0) or 0)
        most = caps.get(name)
        return value if most is None else max(-most, min(most, value))
    clean = []
    if capped("highpass_hz"):
        clean.append(f"highpass=f={capped('highpass_hz'):g}")
    if capped("voice_denoise"):
        model = rnnoise_model()
        if model is not None:
            from media_engine import lut_filter_path
            clean.append(f"arnndn=m={lut_filter_path(str(model))}:mix={capped('voice_denoise') / 100:.3f}")
    if capped("denoise_db"):
        # afftdn delays the sound by AFFTDN_DELAY_SAMPLES and drops as much at the end: padded first and trimmed
        # after, so the profile keeps the clip's timing to the sample (the sound starts at 0 here, as media_engine
        # and measure_profile give it).
        clean += ["asetpts=PTS-STARTPTS", f"apad=pad_len={AFFTDN_DELAY_SAMPLES}",
                  f"afftdn=nr={capped('denoise_db'):g}:nf={values.get('noise_floor_db', -45):g}",
                  f"atrim=start_sample={AFFTDN_DELAY_SAMPLES}", "asetpts=PTS-STARTPTS"]
    if profile == 2:
        clean.append(BAYAN_BOOM)
    if capped("low_db"):
        clean.append(f"bass=g={capped('low_db'):g}:f=120")
    if capped("mid_db"):
        clean.append(f"equalizer=f=2500:t=q:w=1:g={capped('mid_db'):g}")
    if capped("high_db"):
        clean.append(f"treble=g={capped('high_db'):g}:f=8000")
    if capped("deess"):
        clean.append(deesser(capped("deess")))
    dynamics = [BAYAN_EXPANDER] if profile == 2 else []
    return clean, dynamics


def true_peak_limiter() -> list[str]:
    """The profiles' limiter: 4x oversampled (so it sees the peaks between samples), a 5 ms look-ahead whose delay
    is compensated (``latency``: the sound keeps its timing and length), a slow release, no auto level."""
    return ["aresample=192000",
            f"alimiter=limit={10 ** (LIMITER_CEILING_DB / 20):.6f}:attack=5:release={LIMITER_RELEASE_MS}"
            ":level=false:latency=true",
            "aresample=48000"]


def profile_filters(values, *, limiter: bool = True) -> list[str]:
    """The FFmpeg filters of a profile clip: cleaning, its measured level, its dynamics, the true-peak limiter. No
    filter here changes pitch, speed or length."""
    clean, dynamics = _profile_stages(values)
    level = [f"volume={float(values['level_db']):+.2f}dB"] if values.get("level_db") else []
    return clean + level + dynamics + (true_peak_limiter() if limiter else [])


def measure_profile(path, values, in_ms: int = 0, out_ms: int | None = None, cancel_event=None) -> dict:
    """The integrated loudness (LUFS) and true peak (dBTP) of a clip's source range after a profile's cleaning (the
    part before its level change): {"integrated_lufs", "true_peak_db"}. Blocking (run in a worker)."""
    import re
    import subprocess
    import proc_guard
    import media_engine as engine
    ffmpeg, _ = engine.discover_tools()
    clean, _dynamics = _profile_stages(values)
    command = [ffmpeg, "-hide_banner", "-nostdin", "-nostats", "-ss", f"{in_ms / 1000:.3f}"]
    if out_ms is not None:
        command += ["-t", f"{max(1, out_ms - in_ms) / 1000:.3f}"]
    chain = ",".join(["aresample=48000", "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo",
                      *clean, "ebur128=peak=true:framelog=quiet"])
    command += ["-i", str(path), "-map", "0:a:0", "-af", chain, "-f", "null", "-"]
    engine._check_cancel(cancel_event)
    result = proc_guard.run(command, capture_output=True, text=True, timeout=1800, **engine._process_options())
    engine._check_cancel(cancel_event)
    summary = result.stderr[result.stderr.rfind("Summary:"):] if "Summary:" in result.stderr else ""
    if result.returncode or not summary:
        raise ValueError("The sound could not be measured for the profile: " + result.stderr.strip()[-300:])

    def number(label, unit):
        found = re.search(rf"{label}:\s*(-?\d+(?:\.\d+)?|-inf)\s*{unit}", summary)
        return -999.0 if found is None or found.group(1) == "-inf" else float(found.group(1))
    return {"integrated_lufs": number("I", "LUFS"), "true_peak_db": number("Peak", "dBFS")}


def profile_level(measured: dict, target_lufs: float = PROFILE_TARGET_LUFS) -> tuple[float, str]:
    """The level change (dB) that brings a profile clip to ``target_lufs``, and one plain sentence. The level is
    held down so the limiter never takes more than LIMITER_MOST_DB off the loudest peak (it only catches peaks, so
    it never pumps); such a clip stays a little under the target, and the sentence says so."""
    import math
    loudness = float(measured.get("integrated_lufs", -999.0))
    peak = float(measured.get("true_peak_db", -999.0))
    if not math.isfinite(loudness) or loudness < -70.0:
        return 0.0, "The sound is silent or too quiet to measure, so its level is left as it is."
    level = target_lufs - loudness
    most = TRUE_PEAK_DB + LIMITER_MOST_DB - peak if math.isfinite(peak) and peak > -900 else level
    held = level > most
    low, high = LIMITS["level_db"][1:]
    level = round(max(low, min(high, min(level, most))), 1)
    if held:
        return level, (f"Level {level:+.1f} dB: about {target_lufs - loudness - level:.1f} dB under {target_lufs:g} "
                       f"LUFS, so the loudest peaks are not squashed.")
    return level, f"Level {level:+.1f} dB to {target_lufs:g} LUFS, peaks under {TRUE_PEAK_DB:g} dBTP."


def rnnoise_model() -> Path | None:
    """The RNNoise model Voice denoise uses: the chosen file if it is still there, else the first .rnnn file in
    resources/models/rnnoise (Cutroom's own std.rnnn), else None (Voice denoise then changes nothing)."""
    chosen = os.environ.get(MODEL_ENV, "")
    if chosen and Path(chosen).is_file():
        return Path(chosen)
    try:
        return next(iter(sorted(MODEL_FOLDER.glob("*.rnnn"))), None)
    except OSError:
        return None


def check_rnnoise_model(path) -> Path:
    """The model file as a Path, or ValueError with a plain reason: it must exist, end in .rnnn, be an RNNoise
    (rnnoise-nu) model as FFmpeg's arnndn reads it, and load in FFmpeg (a 50 ms test run)."""
    import subprocess
    import proc_guard
    import media_engine as engine
    model = Path(path)
    if not model.is_file():
        raise ValueError(f"The model file {model.name} was not found.")
    if model.suffix.lower() != ".rnnn":
        raise ValueError("Choose an RNNoise model file: its name ends in .rnnn.")
    if "'" in str(model.resolve()):
        raise ValueError("The model file's folder name has an apostrophe ('), which FFmpeg cannot read. Move the "
                         "file to another folder.")
    if model.stat().st_size > MODEL_MAX_BYTES:
        raise ValueError("That file is too large to be an RNNoise model (they are about 300 KB).")
    with model.open("rb") as handle:
        if handle.read(len(MODEL_HEADER)) != MODEL_HEADER:
            raise ValueError("That file is not an RNNoise model for FFmpeg (it does not start with "
                             "\"rnnoise-nu model file version 1\").")
    ffmpeg, _ffprobe = engine.discover_tools()
    result = proc_guard.run(
        [ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono",
         "-t", "0.05", "-af", f"arnndn=m={engine.lut_filter_path(str(model))}", "-f", "null", "-"],
        capture_output=True, text=True, timeout=60, **engine._process_options())
    if result.returncode != 0:
        raise ValueError("FFmpeg could not load that RNNoise model: the file is damaged or of another kind.")
    return model


def set_rnnoise_model(path) -> Path | None:
    """Use this RNNoise model for Voice denoise from now on in this session (None or "" = no chosen model); the
    window keeps the choice in its preferences. Checked first (check_rnnoise_model)."""
    if not path:
        os.environ.pop(MODEL_ENV, None)
        return rnnoise_model()
    model = check_rnnoise_model(path).resolve()
    os.environ[MODEL_ENV] = str(model)
    return model
