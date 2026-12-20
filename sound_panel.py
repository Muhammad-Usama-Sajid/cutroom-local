"""The Sound panel, part 1 (UI_GAP_LIST.md row 19, docs/STEP16_BATCH2.md section 6): sound tools by kind of sound.

Select clips with sound and say what they hold: Dialogue, Music, Effects or Ambience. The choice is kept with the
media file (Source.sound_type), so every clip of that file gets it, and the timeline marks those clips D, M, E or A.
The panel then shows the tools for that kind:

- Dialogue: Loudness (the clip's level, and Auto-match to -16 LUFS for talks or -14 LUFS for Shorts: the window
  measures each clip in the background and sets its level; Even Out Speakers: the panel measures the selected clips
  in the background and brings each speaker - each media file, or each clip when they all come from one file - to
  the same loudness, their middle level, as ONE audio.match_loudness), Repair (Reduce noise, Reduce rumble, De-ess
  - FFmpeg's deesser, which turns down only the sharp "s" sounds - and Voice denoise - RNNoise, which needs a
  model file the owner chooses with Model File...; each a tick and one number), Clarity (Dynamics: a gentle speech
  compressor with a safety limiter; EQ: the presence boost), and the presets Clean voice, Phone recording and Noisy
  room. Above the presets, the sound profiles (Phase E rank 6; audio_cleanup.PROFILES), one line each: Talk (the
  ordinary chain, one step at once), Recitation and Bayan in a mosque (measured first in a job of the panel's own -
  the clip's noise, loudness and true peak - then ONE step: profile_plan). A clip holding protected recitation may
  take any profile, since none cuts or changes timing; the panel says so.
- Music: Level, and Duck under dialogue: the music steps back while the dialogue track speaks (the existing
  ducking of the music's track).
- Music also shows the Islamic audio rows (decisions R15, Q14, X13, 27; nasheeds.py): the project's "Islamic video"
  setting (Automatic / On / Off: project.islamic_video), a plain warning when the selected music is ordinary music
  (not in the nasheed library) in an Islamic video - a warning only, nothing is blocked - and Fit
  Nasheed: the nasheed's level under speech (-6 / -12 / -18 dB) and silence under every protected range, written
  as its volume keys by ONE audio.fit_nasheed. Nasheed Folder... indexes a folder of the owner's own nasheeds in
  the nasheed library (the window gives the panel the library: set_nasheed_library).
- Effects and Ambience: Level.

Repair and Clarity are the clip's audio cleanup chain (audio_cleanup.py), the same values as Audio Cleanup..., which
keeps the settings this panel does not show (the measured noise level, the gate, bass and treble). A treble cut
was the panel's De-ess before 13 November 2026: a preset still replaces it.

The panel never changes the project itself. Every finished change asks the window to run ONE existing command
(commandRequested): source.sound_type, audio.clip, audio.processing or track.state. For several clips their
commands come together (commandsRequested) and the window runs them as one undo step too. While a level is dragged
the panel only asks for a preview (previewRequested). Auto-match asks the window to measure (measureRequested); the
window then runs audio.match_loudness, one undo step. Even Out Speakers measures in a background job of its own and
then asks for one audio.match_loudness. Model File... checks the chosen model (audio_cleanup.set_rnnoise_model),
uses it at once, and tells the window (rnnoiseModelChosen) so it can keep the choice. A change the editor would
refuse (a locked track, ducking with no dialogue to duck under) is not sent: the panel says why in plain words.

Reduce Echo on recitation (the owner's answer R36): under Reduce Echo..., one clip holding protected recitation shows
an OFFER - a plain line, Listen: Before and After (a short preview rendered in a job of the panel's own and played:
the recording, then the same seconds with less echo; nothing changes) and Reduce Echo on Recitation (his click is
his choice: the render, then ONE audio.dereverb with recitation_choice). Nothing applies it by itself.
"""

from __future__ import annotations

import math
from pathlib import Path
from statistics import median
import tempfile
from uuid import uuid4

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QGridLayout, QLabel,
    QPushButton, QScrollArea, QSizePolicy,
    QToolButton, QVBoxLayout, QWidget,
)

from audio_cleanup import (
    BAYAN_DEREVERB_HINT, ECHO_OFFER_STRENGTH, LIMITS, NO_MODEL, PANEL_KEYS, PROFILE_VALUES, PROFILES, echo_preview,
    echo_reduced, measure_noise_floor, measure_profile, offers_echo, profile_level, profile_name, profile_values,
    ranges_in_render, rnnoise_model, set_rnnoise_model, takes_recitation, validate as validate_cleanup, with_profile,
)
from background_jobs import Job
from flow_layout import FlowLayout
from hot_number import HotNumber
from nasheeds import DEFAULT_UNDER_SPEECH_DB, UNDER_SPEECH_PRESETS, is_islamic, music_warning
from properties_panel import DRAG_HINT, LOCKED, _Section
from ui_kit import hint
from ui_theme import COLORS

EMPTY_TEXT = "Select a clip with sound on the timeline."
NO_SOUND = "This clip has no sound."
NONE_SOUND = "None of the selected clips has sound."
SOME_SOUND = "Only the {count} selected clips with sound are changed."
ONE_SOUND = "Only the selected clip with sound is changed."
KIND_HINT = ("What does this clip hold? Choose Dialogue for speech, Music, Effects for sound effects, or Ambience "
             "for room tone and background sound. The tools for it then appear here. The choice stays with the "
             "media file, so its other clips get it too.")
MIXED_KINDS = ("The selected clips hold different kinds of sound. Choose one kind for all of them, or select clips "
               "of one kind to see their tools.")
NO_DIALOGUE = ("There is no dialogue to duck under yet. Select the speech clips and press Dialogue first, so the "
               "music knows when to step back.")
SAME_TRACK = "The music is on the same track as the dialogue. Move the music to a track of its own to duck it."
PARENT_LOCKED = "A parent group track is locked. Unlock it before editing its children."

# key, button text, tooltip (the Premiere name goes in the tooltip)
KINDS = (
    ("dialogue", "Dialogue", "Speech: a talk, an interview, a voice-over. Shows loudness matching, repair and "
                             "clarity. (Premiere: Essential Sound > Dialogue)"),
    ("music", "Music", "A song or a music bed. Shows its level and ducking under the dialogue. (Premiere: Essential "
                       "Sound > Music)"),
    ("effects", "Effects", "Sound effects: whooshes, clicks, hits. Shows its level. (Premiere: Essential Sound > "
                           "SFX)"),
    ("ambience", "Ambience", "Background sound: room tone, a street, nature. Shows its level. (Premiere: Essential "
                             "Sound > Ambience)"),
)
KIND_NAMES = {key: text for key, text, _tip in KINDS}
SECTIONS = (("level", "Loudness"), ("repair", "Repair"), ("clarity", "Clarity"), ("presets", "Presets"))
# Which sections each kind of sound shows; "" (no kind yet) and mixed kinds show none.
KIND_SECTIONS = {"dialogue": ("level", "repair", "clarity", "presets"), "music": ("level",), "effects": ("level",),
                 "ambience": ("level",)}
TARGETS = ((-16.0, "-16 LUFS (talks)"), (-14.0, "-14 LUFS (Shorts)"))
DUCK_AMOUNTS = (("Light", 3.0), ("Medium", 6.0), ("Strong", 12.0))  # As in Sequence > Audio Ducking...
LEVEL_TIP = ("The clip's own loudness change in decibels: -6 dB is about half as loud, 0 dB leaves it as "
             "recorded.")
# The ticks with one number: name -> (section, label, cleanup value, lowest, highest, decimals, suffix, step per
# pixel, value when first ticked, tooltip).
REPAIRS = {
    "noise": ("repair", "Reduce noise", "denoise_db", 1, 40, 0, " dB", 0.5, 12,
              "Takes out steady background noise: a fan, the hum of a room, hiss. The number is how strongly: "
              "12 dB suits most rooms; much more can make the voice sound watery. It works from the noise level "
              "measured in Audio Cleanup... (or -45 dBFS)."),
    "rumble": ("repair", "Reduce rumble", "highpass_hz", 20, 400, 0, " Hz", 1, 80,
               "Cuts the deep rumble below this pitch: traffic, wind, a knocked desk. 80 Hz suits most voices; a "
               "phone recording can take 120 Hz."),
    "deess": ("repair", "De-ess", "deess", 1, 100, 0, " %", 1, 50,
              "Softens sharp \"s\" and \"sh\" sounds. It turns the voice down only at those moments and only in "
              "the high sounds, so the other words stay as clear as before. The number is how strongly: 50 % suits "
              "most voices (about 10 dB less hiss on a sharp \"s\"); 100 % is the strongest."),
    "voice": ("repair", "Voice denoise", "voice_denoise", 1, 100, 0, " %", 1, 100,
              "Takes out noise that changes - traffic, keyboard, people in the next room - with RNNoise, a small "
              "neural network made for speech. The number is how much of the cleaned voice you hear: 100 % is fully "
              "cleaned; less mixes some of the original back. It needs an RNNoise model file (Model File...)."),
    "eq": ("clarity", "EQ", "mid_db", -15, 15, 1, " dB", 0.1, 3,
           "Brings the voice forward: a boost around 2.5 kHz, where speech is clearest (below 0, a cut for a harsh "
           "voice). +3 dB suits most voices."),
}
DYNAMICS = {"compress": 1, "limit_db": -1}
DYNAMICS_TIP = ("Evens out loud and quiet words (a gentle speech compressor), with a safety limiter at -1 dBFS so "
                "the loudest moments never crackle.")
# The cleanup values the panel shows: a preset replaces these and keeps the others (the measured noise level, the
# gate, bass, a treble boost). A treble CUT was the panel's De-ess until 13 November 2026, so a preset replaces it
# too (as effects_browser does). Voice denoise is not among them: it needs a model file, so no preset sets it and a
# preset leaves it as it is.
SHOWN = PANEL_KEYS  # ("highpass_hz", "denoise_db", "deess", "mid_db", "compress", "limit_db", "profile", "level_db")
PRESETS = {
    "Clean voice": {"highpass_hz": 80, "denoise_db": 12, "mid_db": 3, **DYNAMICS},
    "Phone recording": {"highpass_hz": 120, "denoise_db": 16, "deess": 50, **DYNAMICS},
    "Noisy room": {"highpass_hz": 100, "denoise_db": 24, "mid_db": 2, **DYNAMICS},
}
PRESET_TIPS = {
    "Clean voice": "For a voice recorded in a quiet room: rumble cut at 80 Hz, noise reduced by 12 dB, presence "
                   "+3 dB, Dynamics on.",
    "Phone recording": "For a voice recorded on a phone: rumble and handling noise cut at 120 Hz, noise reduced by "
                       "16 dB, De-ess 50 %, Dynamics on.",
    "Noisy room": "For a voice with a fan, traffic or a busy room behind it: rumble cut at 100 Hz, noise reduced "
                  "strongly (24 dB), presence +2 dB, Dynamics on.",
}
PRESET_NOTE = "Each preset is one undo step. It sets Repair and Clarity; change any of them afterwards."
# Sound profiles (audio_cleanup.PROFILES; Phase E rank 6): one line each, as the panel shows them.
PROFILE_LINES = {
    "Talk": "For speech: rumble cut, noise reduced, the voice brought forward, even words. Then use Auto-match.",
    "Recitation": "For Quran recitation: gentle only. No gate, light noise reduction, the room's echo kept, peaks "
                  "under -1 dBTP. Never cut, never faster or slower.",
    "Bayan in a mosque": "For a talk in an echoing hall: less boom, clearer words, the echo between words a little "
                         "quieter, peaks under -1 dBTP.",
}
PROFILE_MEASURED = ("Recitation and Bayan in a mosque first measure the clip in the background (its noise and "
                    "loudness), then set its level to the target above. One undo step.")
PROTECTED_LINE = ("This clip holds protected recitation. A sound profile may be used on it: it changes only the "
                  "sound, never the timing. Recitation treats it gently.")
# The owner's decision 62 (question 109): a clip that is mostly protected recitation gets Recitation by itself.
RECITATION_LINE = ("This clip is mostly protected recitation, so Cutroom uses the Recitation profile on it by itself: "
                   "presets, Talk and Repair become Recitation's gentle sound. Bayan in a mosque can still be chosen. "
                   "The timing never changes.")
PROFILE_ON = "{name} is on. The gate, Dynamics and the limiter are the profile's own while it is on."
PROFILE_CHANGED = "The clips changed while they were measured. Press the profile again."
_PROFILE_RUNNING: set = set()  # Profile measuring jobs still running.
OTHER_VALUES = {"gate_db": "noise gate", "low_db": "bass", "high_db": "treble"}
MODEL_TIP = ("Choose the RNNoise model file (.rnnn) that Voice denoise uses. Cutroom includes one (std.rnnn, Xiph "
             "RNNoise's own model); another, such as sh.rnnn for fans and air conditioning, can be chosen here: see "
             "docs/research/rnnoise-models.md for where to get one and its licence. The choice is used at once, for "
             "every clip.")
EVEN_TIP = ("Makes every speaker equally loud: Cutroom measures the selected clips in the background, then sets "
            "each speaker's level so all of them meet at their middle loudness. Each media file counts as one "
            "speaker (one microphone); when every clip comes from one file, each clip is levelled. One undo step.")
EVEN_NEEDS_TWO = "Select the clips of two or more speakers (or two or more clips) to even them out."
EVEN_CHANGED = "The clips changed while they were measured. Press Even Out Speakers again."
EVEN_QUIET = -70.0  # Below this (LUFS) a clip is silence and is left as it is.
_RUNNING: set = set()  # Even Out Speakers' jobs still running (a QThread must outlive its run).
# Islamic audio (nasheeds.py): the project's setting, the nasheed's level under speech, the owner's folders.
ISLAMIC_CHOICES = (("", "Automatic"), ("on", "On"), ("off", "Off"))
ISLAMIC_TIP = ("An Islamic video gets nasheeds instead of ordinary music: Cutroom does not offer ordinary music by "
               "itself and warns when it is placed. Automatic is on when the video has protected recitation or "
               "quotations, or for a Bayan or Quran goal or skill.")
FIT_TIP = ("Sets the nasheed's volume keys for the talk around it: this much lower while someone speaks, silent "
           "under every protected range (Quran recitation, quotations), its own level where nobody speaks. Its "
           "earlier volume keys are replaced. One undo step; the timeline shows the keys.")
FIT_NOTE = "Fit again after you move the talk or the nasheed."
NO_LIBRARY = "The nasheed library is not open in this window."
# Reduce echo (de-reverb)... (dereverb.py, Phase E wave 3 batch Q): one clip, a strength, a render in the background,
# then ONE audio.dereverb. A clip holding protected recitation needs the owner's explicit tick.
DEREVERB_LINE = ("Takes the room's echo out of the voice (WPE, no model), for a Bayan in an echoing hall. Makes a new "
                 "sound file; the original stays. One undo.")
DEREVERB_ONE = "Select one clip with sound to reduce its echo."
DEREVERB_CHANGED = "The clip changed while its echo was being reduced. Press Reduce echo again."
_DEREVERB_RUNNING: set = set()  # De-reverb jobs still running.
# The owner's answer R36 (14 November 2026): on a clip holding protected recitation Reduce Echo is OFFERED, never
# applied by itself (audio_cleanup.offers_echo): a preview to hear, then his own click applies it (one undo).
ECHO_OFFER_LINE = ("This clip is Quran recitation, so its echo is kept. If the room's echo is too strong, you may "
                   "reduce it a little. Listen first: you hear the recording, then the same seconds with less echo. "
                   "Nothing changes until you press Reduce Echo on Recitation.")
ECHO_LISTEN = "Listen: Before and After"
ECHO_APPLY = "Reduce Echo on Recitation"
ECHO_PREVIEW_BUSY = "Making a short preview..."
ECHO_PREVIEW_PLAYING = "Playing: first the recording, then the same seconds with less echo."
ECHO_REDUCED_LINE = ("You reduced the echo of this recitation. Edit > Undo takes it off. Only the sound changed, "
                     "never the timing.")


class _Refused(Exception):
    """A change the editor would refuse; its text is the plain sentence the panel shows."""


def even_out(project, clip_ids, measured: dict) -> tuple[dict | None, str]:
    """Even Out Speakers from measured loudness (LUFS per clip id, as measure_loudness gives it): (the arguments of
    ONE audio.match_loudness, or None when there is nothing to even out; a plain sentence saying what it does).

    Each media file is one speaker; when every clip comes from one file, each clip counts alone. A speaker's
    loudness is the energy average of its clips (weighted by length); the target is the middle (median) of the
    speakers' loudness, so the mix stays as loud as before. Every clip of a speaker gets the same gain (its
    speaker's loudness goes in ``measured``), so the speaker's own louder and softer moments stay. Clips quieter
    than -70 LUFS (silence) are left as they are."""
    by_id = {clip.id: clip for clip in project.clips}
    clips = [by_id[clip_id] for clip_id in dict.fromkeys(clip_ids) if clip_id in by_id]
    by_source = len({clip.source_id for clip in clips}) >= 2
    groups: dict[str, list] = {}
    for clip in clips:
        groups.setdefault(clip.source_id if by_source else clip.id, []).append(clip)
    levels, names, quiet = {}, {}, 0
    for key, members in groups.items():
        heard = [clip for clip in members
                 if isinstance(measured.get(clip.id), (int, float)) and math.isfinite(measured[clip.id])
                 and measured[clip.id] >= EVEN_QUIET]
        quiet += len(members) - len(heard)
        if not heard:
            continue
        energy = sum(clip.duration_ms * 10 ** (measured[clip.id] / 10) for clip in heard)
        levels[key] = (10 * math.log10(energy / sum(clip.duration_ms for clip in heard)), heard)
        first = members[0]
        names[key] = project.source(first.source_id).name if by_source else (first.label or
                                                                             project.source(first.source_id).name)
    if len(levels) < 2:
        return None, ("There is nothing to even out: fewer than two of the selected speakers or clips have sound "
                      "loud enough to measure.")
    target = round(min(-6.0, max(-36.0, median(level for level, _heard in levels.values()))), 1)
    args = {"clip_ids": [], "target_lufs": target, "measured": {}}
    changes = []
    for key, (level, heard) in levels.items():
        for clip in heard:
            args["clip_ids"].append(clip.id)
            args["measured"][clip.id] = round(level, 2)
        changes.append(f"{names[key]} {target - level:+.1f} dB")
    kind = "speakers" if by_source else "clips"
    text = f"Evened out {len(levels)} {kind} at {target:g} LUFS: {', '.join(changes)}. One undo step."
    if quiet:
        text += (f" {quiet} clip{'s were' if quiet != 1 else ' was'} too quiet to measure and left as "
                 f"{'they were' if quiet != 1 else 'it was'}.")
    return args, text


def even_out_plan(project, clip_ids, folder=None, cancel_event=None, progress=None) -> tuple[dict | None, str]:
    """Measure the clips (measure_loudness, in ``folder`` or a temporary folder), then even_out. Blocking. Like
    Auto-match, a talking clip is measured on its speech alone (the speech map), so background music or noise
    does not change a speaker's level; a clip without a speech map is measured on all its sound (the owner's
    decision 62, 14 November; before it, Even Out Speakers measured all the sound)."""
    if folder is not None:
        return even_out(project, clip_ids, measure_loudness(project, clip_ids, folder, cancel_event, progress,
                                                            speech_only=True))
    with tempfile.TemporaryDirectory(prefix="cutroom-evenout-") as temporary:
        return even_out(project, clip_ids, measure_loudness(project, clip_ids, temporary, cancel_event, progress,
                                                            speech_only=True))


def holds_protected(project, clip) -> bool:
    """Whether the clip plays part of a protected source range (recitation, quotations)."""
    source = project.source(clip.source_id)
    return any(start < clip.out_ms and end > clip.in_ms for start, end in (source.protected_ranges or ()))


def profile_change(values: dict, name: str, *, noise_floor_db=None, level_db: float = 0.0) -> dict:
    """A clip's cleanup values with the sound profile ``name``: it replaces what the panel shows (as a preset
    does, a treble cut too); Recitation and Bayan also drop the gate (their chain leaves it out anyway)."""
    return with_profile(values, name, noise_floor_db=noise_floor_db, level_db=level_db)


def profile_plan(project, clip_ids, name: str, target: float, cancel_event=None, progress=None
                 ) -> tuple[list, str]:
    """Recitation or Bayan in a mosque for these clips, measured: each clip's background noise
    (audio_cleanup.measure_noise_floor) and its loudness and true peak after the profile's cleaning
    (measure_profile) over its source range, then its level to ``target`` LUFS (profile_level). Returns (the
    commands - ONE audio.processing per clip, and an audio.clip back to 0 dB where the clip had its own level, so
    the profile's -1 dBTP ceiling is the last word - and one plain sentence). Blocking (run in a worker). Nothing
    here cuts or moves a clip, so a protected recitation may take it."""
    by_id = {clip.id: clip for clip in project.clips}
    clips = [by_id[clip_id] for clip_id in dict.fromkeys(clip_ids) if clip_id in by_id]
    commands, sentences = [], []
    for number, clip in enumerate(clips, 1):
        source = project.source(clip.source_id)
        floor = measure_noise_floor(source.path, clip.in_ms, clip.out_ms, cancel_event,
                                    highpass_hz=PROFILE_VALUES[name].get("highpass_hz", 0))
        measured = measure_profile(source.path, profile_values(name, noise_floor_db=floor), clip.in_ms, clip.out_ms,
                                   cancel_event)
        level, sentence = profile_level(measured, target)
        values = profile_change(dict(clip.audio_processing), name, noise_floor_db=floor, level_db=level)
        values = {key: round(float(value), 2) for key, value in values.items() if value != LIMITS[key][0]}
        validate_cleanup(values)
        commands.append(("audio.processing", {"clip_id": clip.id, "values": values}))
        if clip.audio_gain_db:
            commands.append(("audio.clip", {"clip_id": clip.id, "gain_db": 0.0}))
        sentences.append(sentence)
        if progress is not None:
            progress(round(100 * number / max(1, len(clips))))
    if len(clips) == 1:
        return commands, f"{name}: {sentences[0]} One undo step."
    return commands, f"{name} on {len(clips)} clips, each levelled to {target:g} LUFS. One undo step."


def sounding(project, clip) -> bool:
    """Whether a clip plays sound of its own: it is not a group, its sound is not separated, its media has sound."""
    return not clip.is_group and clip.sound and project.source(clip.source_id).has_audio


def opens_for(project, clip_ids) -> bool:
    """Whether selecting these clips should bring the Sound panel to the front (row 3): every one plays sound and
    is sound only (on a sound track, or a sound file)."""
    by_id = {clip.id: clip for clip in project.clips} if project is not None else {}
    clips = [by_id[clip_id] for clip_id in ([clip_ids] if isinstance(clip_ids, str) else clip_ids or ())
             if clip_id in by_id]
    return bool(clips) and all(
        sounding(project, clip) and (project.track(clip.track_id).kind == "Audio"
                                     or project.source(clip.source_id).media_type == "Audio")
        for clip in clips)


SPEECH_KINDS = ("dialogue", "")  # Plan v2 section 6.3 row 8: these clips are measured on their speech alone.


def speech_offset(path, in_ms: int = 0, duration_ms=None, cancel_event=None) -> dict | None:
    """How much louder the speech alone is than all the sound in a recording's range (the recording's cached speech
    map, speech_map.get_map, and audio_meter.speech_only_loudness): {"offset_db", "speech_seconds"}, or None when no
    voice is recognised there (a tone, music, silence) or the map cannot be made - the clip is then matched on all
    its sound. Both sides come from the same map, so its 16 kHz mono cancels out."""
    import speech_map
    found = speech_map.get_map(path, cancel_event)
    if found is None or not found.has_voice(in_ms, duration_ms):
        return None
    result = found.loudness(in_ms, duration_ms)
    if result.get("offset_db") is None:
        return None
    return {"offset_db": float(result["offset_db"]), "speech_seconds": float(result["speech_seconds"])}


def measure_loudness(project, clip_ids, folder, cancel_event=None, progress=None, *, notes: dict | None = None,
                     speech_only: bool = True) -> dict[str, float]:
    """The integrated loudness (LUFS) of each clip, as audio.match_loudness expects it in ``measured``: the clip
    alone at 0 dB clip gain after its cleanup chain (project.loudness_probe), rendered to a temporary WAV file in
    ``folder`` and measured with media_engine.analyze_loudness. Blocking: the window runs it in a worker (Job).
    ``progress(percent)`` follows the clips; the temporary files are always removed.

    A talk clip (Dialogue, or no kind chosen yet) where a voice is recognised is measured on its speech alone (plan
    v2 section 6.3 row 8; speech_offset on the recording's cached speech map, over the clip's source range): a talk
    with long pauses, room noise or music between its parts is matched on its voice, not by the quiet parts.
    ``notes`` (a dict) receives per clip {"way": "speech" or "all", "offset_db", "speech_seconds"};
    ``speech_only=False`` measures everything, as before."""
    import media_engine as engine
    from project import loudness_probe
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    ids = list(dict.fromkeys(clip_ids))
    measured = {}
    for number, clip_id in enumerate(ids, 1):
        probe = loudness_probe(project, clip_id)
        path = folder / f"loudness-{uuid4().hex}.wav"
        written = path
        try:
            written = engine.render_project(probe, path, picture=False, audio_codec="wav", cancel_event=cancel_event)
            whole = float(engine.analyze_loudness(written, cancel_event)["integrated_lufs"])
            clip = project.clip(clip_id)
            source = project.source(clip.source_id)
            talk = speech_only and math.isfinite(whole) and whole > EVEN_QUIET and \
                (source.sound_type or "") in SPEECH_KINDS and source.media_type != "Graphic"
            speech = speech_offset(source.path, clip.in_ms, clip.out_ms - clip.in_ms, cancel_event) if talk else None
            measured[clip_id] = whole + speech["offset_db"] if speech else whole
            if notes is not None:
                notes[clip_id] = ({"way": "speech", "offset_db": round(speech["offset_db"], 2),
                                   "speech_seconds": round(speech["speech_seconds"], 1)} if speech
                                  else {"way": "all", "offset_db": 0.0, "speech_seconds": 0.0})
        finally:
            for leftover in {path, Path(written)}:
                leftover.unlink(missing_ok=True)
        if progress is not None:
            progress(round(100 * number / len(ids)))
    return measured


def matched_sentence(target: float, notes: dict | None) -> str:
    """The Auto-match status line: the target, and which clips were matched on their speech alone (row 8)."""
    notes = notes or {}
    speech = sum(1 for note in notes.values() if note.get("way") == "speech")
    text = f"Matched to {target:g} LUFS"
    if speech and speech == len(notes):
        text += (" on the speech alone" if speech == 1 else f" on the speech alone in all {speech} clips")
        text += " (the pauses and the sound between the words do not count)"
    elif speech:
        others = len(notes) - speech
        text += (f": {speech} clip{'s' if speech != 1 else ''} on the speech alone, {others} on all "
                 f"{'their' if others != 1 else 'its'} sound")
    return text + " (one undo step)."


class SoundPanel(QWidget):
    """Sound tools for the selected clip(s), by kind of sound; the window runs the commands it asks for."""
    commandRequested = Signal(str, object)    # command id, its arguments (a dict): ONE undo step
    commandsRequested = Signal(str, object)   # a name for the step, [(command id, arguments), ...]: ONE undo step
    measureRequested = Signal(object, float)  # clip ids (a list), target LUFS: measure, then audio.match_loudness
    previewRequested = Signal(object)         # [(command id, arguments), ...] while a level is dragged: hear only
    rnnoiseModelChosen = Signal(str)          # the RNNoise model now used ("" = none): the window may keep it

    def __init__(self, parent=None):
        super().__init__(parent)
        self.project = None
        self.clip_ids: list[str] = []
        self.playhead_ms = 0
        self.fps = 30
        self._building = False
        self._chosen_target = None  # The target the owner picked; until then it follows the sequence's shape.
        self.nasheed_library = None  # nasheeds.NasheedLibrary, given by the window (set_nasheed_library).
        self._open = {key: True for key, _title in SECTIONS}
        self.repair_ticks: dict[str, QCheckBox] = {}
        self.repair_numbers: dict[str, HotNumber] = {}
        self.even_job = None  # Even Out Speakers' measuring job while it runs.

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        self.empty_label = hint(EMPTY_TEXT)
        layout.addWidget(self.empty_label)
        self.title_label = QLabel("")
        self.title_label.setProperty("role", "section")
        self.title_label.setWordWrap(True)
        layout.addWidget(self.title_label)
        self.message_label = QLabel("")
        self.message_label.setWordWrap(True)
        self.message_label.setStyleSheet(f"color: {COLORS['warning']};")
        self.message_label.setAccessibleName("Why the change was not made")
        self.message_label.hide()
        layout.addWidget(self.message_label)
        self.note_label = hint("")
        layout.addWidget(self.note_label)
        self._build_kinds(layout)
        self.kind_hint = hint(KIND_HINT)
        layout.addWidget(self.kind_hint)
        self.sections: dict[str, _Section] = {}
        for key, title in SECTIONS:
            self.sections[key] = _Section(key, title, self._open[key], self._section_toggled)
            layout.addWidget(self.sections[key])
        layout.addStretch(1)
        self.scroll.setWidget(content)
        outer.addWidget(self.scroll)
        self._build_level()
        self._build_repair()
        import speech_enhance  # Enhance Speech (AI)... under the repairs (plan v2 Phase C C14).
        speech_enhance.add_panel_entry(self, self.sections["repair"].form)
        self._build_clarity()
        self._build_presets()
        self._line_up_labels()
        self._sync()

    # ----- building
    def _build_kinds(self, layout) -> None:
        self.kind_row = QWidget()
        self.kind_row.setStyleSheet(f"QToolButton:checked {{ background: {COLORS['accent']}; color: #ffffff; "
                                    f"border-radius: 3px; }}")
        grid = QGridLayout(self.kind_row)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(4)
        self.kind_buttons: dict[str, QToolButton] = {}
        for index, (key, text, tip) in enumerate(KINDS):
            button = QToolButton()
            button.setText(text)
            button.setCheckable(True)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.setAccessibleName(f"{text} (kind of sound)")
            button.setToolTip(f"{tip} The choice stays with the media file. Click the lit kind again to clear it.")
            button.clicked.connect(lambda _checked=False, key=key: self._kind_clicked(key))
            grid.addWidget(button, index // 2, index % 2)
            self.kind_buttons[key] = button
        layout.addWidget(self.kind_row)

    def _line_up_labels(self) -> None:
        """One label column for Repair and Clarity, so the numbers of every tick start at the same place."""
        labels = []
        for section in (self.sections["repair"], self.sections["clarity"]):
            for row in range(section.form.rowCount()):
                item = section.form.itemAt(row, QFormLayout.ItemRole.LabelRole)
                if item is not None and item.widget() is not None:
                    labels.append(item.widget())
        width = max(label.sizeHint().width() for label in labels)
        for label in labels:
            label.setMinimumWidth(width)

    @staticmethod
    def _narrow(combo: QComboBox) -> None:
        """A list that can be narrower than its longest choice, so the panel fits a 320 px column."""
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(6)

    def _number(self, low, high, decimals, suffix, step, default, tip, name) -> HotNumber:
        widget = HotNumber()
        widget.set_range(low, high)
        widget.set_decimals(decimals)
        widget.set_suffix(suffix)
        widget.set_step(step)
        widget.set_default(default)
        widget.set_value(default)
        widget.setToolTip(f"{tip} {DRAG_HINT}")
        widget.setAccessibleName(name)
        widget.refused.connect(self._say)
        return widget

    def _build_level(self) -> None:
        form = self.sections["level"].form
        self.level = self._number(-60, 24, 1, " dB", 0.1, 0, LEVEL_TIP, "Level")
        self.level.committed.connect(self._level_committed)
        self.level.valueChanged.connect(self._level_dragged)
        form.addRow("Level", self.level)
        self.target_combo = QComboBox()
        self.target_combo.setAccessibleName("Loudness target")
        self.target_combo.setToolTip("The loudness Auto-match aims for: -16 LUFS for talks and podcasts, -14 LUFS for "
                                     "Shorts and streaming sites.")
        for value, text in TARGETS:
            self.target_combo.addItem(text, value)
        self._narrow(self.target_combo)
        self.target_combo.activated.connect(self._target_chosen)
        form.addRow("Target", self.target_combo)
        self.match_button = QPushButton("Auto-match")
        self.match_button.setAccessibleName("Auto-match loudness")
        self.match_button.setToolTip("Measures the loudness of each selected clip (in the background) and sets its "
                                     "level so it reaches the target. One undo step.")
        self.match_button.clicked.connect(self._match_clicked)
        form.addRow(self.match_button)
        self.match_status = hint("")
        self.match_status.setAccessibleName("Auto-match progress")
        form.addRow(self.match_status)
        self.even_button = QPushButton("Even Out Speakers")
        self.even_button.setAccessibleName("Even out speakers")
        self.even_button.setToolTip(EVEN_TIP)
        self.even_button.clicked.connect(self._even_clicked)
        form.addRow(self.even_button)
        self.even_status = hint("")
        self.even_status.setAccessibleName("Even out speakers result")
        form.addRow(self.even_status)
        self.duck_tick = QCheckBox("Duck under dialogue")
        self.duck_tick.setAccessibleName("Duck under dialogue")
        self.duck_tick.setToolTip("The music steps back while the dialogue speaks and comes back in the pauses, in "
                                  "playback and export. It works on the music's whole track, under the track with "
                                  "the most dialogue.")
        self.duck_tick.clicked.connect(self._duck_ticked)
        form.addRow(self.duck_tick)
        self.duck_amount = QComboBox()
        self.duck_amount.setAccessibleName("How much the music steps back")
        self.duck_amount.setToolTip("How far the music steps back while the dialogue speaks.")
        for text, ratio in DUCK_AMOUNTS:
            self.duck_amount.addItem(text, ratio)
        self._narrow(self.duck_amount)
        self.duck_amount.setCurrentIndex(1)
        self.duck_amount.activated.connect(self._duck_amount_chosen)
        form.addRow("Amount", self.duck_amount)
        self.duck_note = hint("")
        form.addRow(self.duck_note)
        self._build_nasheed(form)

    def _build_nasheed(self, form) -> None:
        """The Islamic audio rows under the music's level (shown for music only)."""
        self.islamic_combo = QComboBox()
        self.islamic_combo.setAccessibleName("Islamic video")
        self.islamic_combo.setToolTip(ISLAMIC_TIP)
        for mode, text in ISLAMIC_CHOICES:
            self.islamic_combo.addItem(text, mode)
        self._narrow(self.islamic_combo)
        self.islamic_combo.activated.connect(self._islamic_chosen)
        form.addRow("Islamic video", self.islamic_combo)
        self.islamic_note = hint("")
        self.islamic_note.setAccessibleName("Whether this is an Islamic video now")
        form.addRow(self.islamic_note)
        self.music_warning_label = QLabel("")
        self.music_warning_label.setWordWrap(True)
        self.music_warning_label.setStyleSheet(f"color: {COLORS['warning']};")
        self.music_warning_label.setAccessibleName("Ordinary music warning")
        form.addRow(self.music_warning_label)
        self.under_speech_combo = QComboBox()
        self.under_speech_combo.setAccessibleName("Nasheed level under speech")
        self.under_speech_combo.setToolTip("How much lower the nasheed plays while someone speaks.")
        for value in UNDER_SPEECH_PRESETS:
            self.under_speech_combo.addItem(f"{value:g} dB", value)
        self.under_speech_combo.setCurrentIndex(self.under_speech_combo.findData(DEFAULT_UNDER_SPEECH_DB))
        self._narrow(self.under_speech_combo)
        form.addRow("Under speech", self.under_speech_combo)
        self.fit_button = QPushButton("Fit Nasheed")
        self.fit_button.setAccessibleName("Fit the nasheed to the speech and the recitation")
        self.fit_button.setToolTip(FIT_TIP)
        self.fit_button.clicked.connect(self._fit_clicked)
        form.addRow(self.fit_button)
        self.fit_note = hint(FIT_NOTE)
        form.addRow(self.fit_note)
        self.folder_button = QPushButton("Nasheed Folder...")
        self.folder_button.setAccessibleName("Add a folder of your own nasheeds")
        self.folder_button.setToolTip("Choose a folder of your own nasheeds or voice-only Islamic audio. Cutroom lists "
                                      "its files with the record \"owner's own\"; nothing is copied or moved.")
        self.folder_button.clicked.connect(self._add_folder_clicked)
        form.addRow(self.folder_button)
        self.folder_status = hint("")
        self.folder_status.setAccessibleName("Nasheed library")
        form.addRow(self.folder_status)

    def _nasheed_rows(self) -> tuple:
        return (self.islamic_combo, self.islamic_note, self.music_warning_label, self.under_speech_combo,
                self.fit_button, self.fit_note, self.folder_button, self.folder_status)

    def _add_repair(self, name: str) -> None:
        section, label, _key, low, high, decimals, suffix, step, default, tip = REPAIRS[name]
        tick = QCheckBox(label)
        tick.setAccessibleName(f"{label} on or off")
        tick.setToolTip(tip)
        tick.clicked.connect(lambda _checked=False, name=name: self._repair_ticked(name))
        number = self._number(low, high, decimals, suffix, step, default, tip, label)
        number.committed.connect(lambda value, name=name: self._repair_committed(name, value))
        self.repair_ticks[name], self.repair_numbers[name] = tick, number
        self.sections[section].form.addRow(tick, number)

    def _build_repair(self) -> None:
        for name in ("noise", "rumble", "deess", "voice"):
            self._add_repair(name)
        form = self.sections["repair"].form
        self.model_note = hint("")
        self.model_note.setAccessibleName("Voice denoise model")
        form.addRow(self.model_note)
        self.model_button = QPushButton("Model File...")
        self.model_button.setAccessibleName("Choose the Voice denoise model file")
        self.model_button.setToolTip(MODEL_TIP)
        self.model_button.clicked.connect(self._model_clicked)
        form.addRow(self.model_button)
        self.dereverb_button = QPushButton("Reduce Echo...")
        self.dereverb_button.setAccessibleName("Reduce the room's echo in the selected clip")
        self.dereverb_button.setToolTip(DEREVERB_LINE)
        self.dereverb_button.clicked.connect(self._dereverb_clicked)
        form.addRow(self.dereverb_button)
        self.dereverb_note = hint(DEREVERB_LINE)
        self.dereverb_note.setAccessibleName("Reduce echo")
        form.addRow(self.dereverb_note)
        self.dereverb_job = None  # The de-reverb render while it runs.
        self._dereverb_said = ""
        # R36: the offer on a recitation (shown only for one clip holding protected recitation).
        self.echo_offer_note = hint(ECHO_OFFER_LINE)
        self.echo_offer_note.setAccessibleName("Reduce echo on recitation: your choice")
        form.addRow(self.echo_offer_note)
        self.echo_listen_button = QPushButton(ECHO_LISTEN)
        self.echo_listen_button.setAccessibleName("Listen to the recitation before and after Reduce Echo")
        self.echo_listen_button.setToolTip("Makes a short preview (about 6 seconds from the playhead or from the "
                                           "recitation's start) and plays it. Nothing on the timeline changes.")
        self.echo_listen_button.clicked.connect(lambda _checked=False: self.listen_echo_preview())
        form.addRow(self.echo_listen_button)
        self.echo_apply_button = QPushButton(ECHO_APPLY)
        self.echo_apply_button.setAccessibleName("Reduce the echo of this recitation (your choice)")
        self.echo_apply_button.setToolTip("Reduces the echo of this clip (light strength) in a new sound file. Only "
                                          "the sound changes, never the timing. One undo takes it off.")
        self.echo_apply_button.clicked.connect(lambda _checked=False: self.apply_echo_offer())
        form.addRow(self.echo_apply_button)
        self.echo_status = hint("")
        self.echo_status.setAccessibleName("Reduce echo on recitation")
        form.addRow(self.echo_status)
        self.echo_preview_job = None  # The preview render while it runs.
        self.echo_preview_path = None  # The last preview file (removed when a new one is made).
        self._echo_said = ""
        self._echo_player = None

    def _build_clarity(self) -> None:
        form = self.sections["clarity"].form
        self.dynamics_tick = QCheckBox("Dynamics")
        self.dynamics_tick.setAccessibleName("Dynamics on or off")
        self.dynamics_tick.setToolTip(DYNAMICS_TIP)
        self.dynamics_tick.clicked.connect(self._dynamics_ticked)
        form.addRow(self.dynamics_tick)
        self._add_repair("eq")
        self.other_label = hint("")
        form.addRow(self.other_label)

    def _build_presets(self) -> None:
        form = self.sections["presets"].form
        title = QLabel("Sound profile")
        title.setProperty("role", "section")
        form.addRow(title)
        self.profile_buttons: dict[str, QPushButton] = {}
        for name in PROFILES:
            button = QPushButton(name)
            button.setCheckable(True)
            button.setAccessibleName(f"Sound profile {name}")
            button.setToolTip(f"{PROFILE_LINES[name]} {PROFILE_MEASURED if PROFILES[name] else PRESET_NOTE}")
            button.clicked.connect(lambda _checked=False, name=name: self._profile_clicked(name))
            form.addRow(button)
            form.addRow(hint(PROFILE_LINES[name]))
            self.profile_buttons[name] = button
        self.protected_note = hint(PROTECTED_LINE)
        self.protected_note.setAccessibleName("Protected recitation")
        form.addRow(self.protected_note)
        self.profile_status = hint("")
        self.profile_status.setAccessibleName("Sound profile status")
        form.addRow(self.profile_status)
        self.profile_job = None  # The profile's measuring job while it runs.
        self._profile_said = ""  # The last measuring result, shown until another profile is on.
        row = QWidget()
        flow = FlowLayout(row, spacing=4)
        self.preset_buttons: dict[str, QPushButton] = {}
        for name, tip in PRESET_TIPS.items():
            button = QPushButton(name)
            button.setAccessibleName(f"Preset {name}")
            button.setToolTip(f"{tip} {PRESET_NOTE}")
            button.clicked.connect(lambda _checked=False, name=name: self._preset_clicked(name))
            flow.addWidget(button)
            self.preset_buttons[name] = button
        form.addRow(row)
        form.addRow(hint(PRESET_NOTE))

    # ----- the context
    def set_context(self, project, clip_ids, playhead_ms: int = 0, fps=None) -> None:
        """Show the clips ``clip_ids`` (a list of ids, or one id; empty = nothing selected) of ``project``."""
        if isinstance(clip_ids, str):
            clip_ids = [clip_ids] if clip_ids else []
        known = {clip.id for clip in project.clips} if project is not None else set()
        ids = [clip_id for clip_id in dict.fromkeys(clip_ids or ()) if clip_id in known]
        if ids != self.clip_ids:
            self._say("")
            self._profile_said = ""
            if self.match_button.isEnabled():  # While measuring, the line keeps saying so.
                self.match_status.setText("")
            if self.even_job is None:
                self.even_status.setText("")
        self.project, self.clip_ids = project, ids
        self.playhead_ms = int(playhead_ms)
        if fps is not None:
            self.fps = fps
        self._sync()

    def set_measuring(self, busy: bool, text: str = "") -> None:
        """The window measures for Auto-match: while busy the button waits; ``text`` says what is happening or
        what came of it ("Measuring 2 clips...", "Matched to -16 LUFS.")."""
        self.match_button.setEnabled(not busy)
        self.match_button.setText("Measuring..." if busy else "Auto-match")
        self.match_status.setText(text)

    def kind(self):
        """The kind of sound the selected clips with sound share ("" = none chosen), or None (nothing with sound
        selected, or different kinds)."""
        kinds = {self.project.source(clip.source_id).sound_type for clip in self._sounding()}
        return kinds.pop() if len(kinds) == 1 else None

    def target(self) -> float:
        """The loudness Auto-match aims for (LUFS)."""
        return float(self.target_combo.currentData())

    def set_target(self, lufs: float) -> None:
        index = self.target_combo.findData(float(lufs))
        if index < 0:
            raise ValueError("The loudness target is -16 or -14 LUFS.")
        self._chosen_target = float(lufs)
        self.target_combo.setCurrentIndex(index)

    def section_states(self) -> dict[str, bool]:
        """Which sections are open (to keep with the workspace)."""
        return dict(self._open)

    def restore_section_states(self, states: dict) -> None:
        for key, opened in dict(states or {}).items():
            if key in self.sections:
                self.sections[key].set_open(bool(opened))

    def message(self) -> str:
        """The sentence saying why the last change was not made ("" when it was)."""
        return self.message_label.text()

    def _section_toggled(self, key: str, opened: bool) -> None:
        self._open[key] = opened

    def _clips(self) -> list:
        if self.project is None:
            return []
        by_id = {clip.id: clip for clip in self.project.clips}
        return [by_id[clip_id] for clip_id in self.clip_ids if clip_id in by_id]

    def _sounding(self) -> list:
        return [clip for clip in self._clips() if sounding(self.project, clip)]

    def _say(self, text: str) -> None:
        self.message_label.setText(text)
        self.message_label.setVisible(bool(text))

    # ----- showing values
    def _sync(self) -> None:
        self._building = True
        try:
            clips = self._clips()
            sound = [clip for clip in clips if sounding(self.project, clip)]
            self.empty_label.setText(EMPTY_TEXT if not clips else NO_SOUND if len(clips) == 1 else NONE_SOUND)
            self.empty_label.setVisible(not sound)
            self.title_label.setVisible(bool(sound))
            self.kind_row.setVisible(bool(sound))
            partly = bool(sound) and len(sound) < len(clips)
            self.note_label.setText((ONE_SOUND if len(sound) == 1 else SOME_SOUND.format(count=len(sound))) if partly
                                    else "")
            self.note_label.setVisible(bool(self.note_label.text()))
            kind = self.kind() if sound else None
            for key, button in self.kind_buttons.items():
                button.setChecked(kind == key)
            self.kind_hint.setText(KIND_HINT if kind == "" else MIXED_KINDS)
            self.kind_hint.setVisible(bool(sound) and kind not in KIND_SECTIONS)
            shown = KIND_SECTIONS.get(kind, ()) if sound else ()
            for key, section in self.sections.items():
                section.setVisible(key in shown)
            if not sound:
                return
            first = sound[0]
            self.title_label.setText((first.label or self.project.source(first.source_id).name) if len(sound) == 1
                                     else f"{len(sound)} clips selected")
            self._sync_level(sound, kind)
            if kind == "dialogue":
                self._sync_repairs(sound)
        finally:
            self._building = False

    def _show_number(self, widget: HotNumber, values: list) -> None:
        widget.set_value(float(values[0]))  # No signal: only the owner's changes emit one.
        if any(abs(float(value) - float(values[0])) > 1e-6 for value in values):
            widget.set_mixed(True)

    @staticmethod
    def _show_tick(tick: QCheckBox, states: list) -> None:
        tick.setTristate(False)
        if all(states):
            tick.setCheckState(Qt.CheckState.Checked)
        elif any(states):
            tick.setCheckState(Qt.CheckState.PartiallyChecked)  # Some of the clips: "-".
        else:
            tick.setCheckState(Qt.CheckState.Unchecked)

    def _sync_level(self, clips, kind) -> None:
        section = self.sections["level"]
        title = "Loudness" if kind == "dialogue" else "Level"
        section.header.setText(title)
        section.header.setAccessibleName(f"{title} section")
        section.header.setToolTip(f"Show or hide the {title} settings. The panel remembers which sections are open.")
        self._show_number(self.level, [clip.audio_gain_db for clip in clips])
        form = section.form
        for widget in (self.target_combo, self.match_button, self.match_status, self.even_button):
            form.setRowVisible(widget, kind == "dialogue")
        form.setRowVisible(self.even_status, kind == "dialogue" and bool(self.even_status.text()))
        if self._chosen_target is None:
            vertical = self.project.height > self.project.width  # A Short: -14 LUFS; a talk: -16 LUFS.
            self.target_combo.setCurrentIndex(self.target_combo.findData(-14.0 if vertical else -16.0))
        for widget in (self.duck_tick, self.duck_amount, self.duck_note) + self._nasheed_rows():
            form.setRowVisible(widget, kind == "music")
        if kind == "music":
            self._sync_duck(clips)
            self._sync_nasheed(clips)

    def _sync_nasheed(self, clips) -> None:
        form = self.sections["level"].form
        mode = getattr(self.project, "islamic_video", "")
        self.islamic_combo.setCurrentIndex(max(0, self.islamic_combo.findData(mode)))
        islamic = is_islamic(self.project)
        self.islamic_note.setText(f"Now {'on' if islamic else 'off'}." if mode == "" else "")
        form.setRowVisible(self.islamic_note, mode == "")
        warning = music_warning(self.project, {clip.source_id for clip in clips}, self.nasheed_library)
        self.music_warning_label.setText(warning)
        form.setRowVisible(self.music_warning_label, bool(warning))
        form.setRowVisible(self.folder_status, bool(self.folder_status.text()))

    def set_nasheed_library(self, library) -> None:
        """The nasheed library (nasheeds.NasheedLibrary) the warning and Nasheed Folder... use."""
        self.nasheed_library = library
        self._sync()

    def islamic_warning(self) -> str:
        """The ordinary-music warning the panel shows now ("" when none)."""
        return self.music_warning_label.text() if self.music_warning_label.isVisibleTo(self) else ""

    def _sync_duck(self, clips) -> None:
        tracks = self._tracks(clips)
        self._show_tick(self.duck_tick, [bool(track.duck_ratio and track.duck_under) for track in tracks])
        ducked = [track for track in tracks if track.duck_ratio and track.duck_under]
        if ducked:
            ratio = ducked[0].duck_ratio
            index = min(range(len(DUCK_AMOUNTS)), key=lambda i: abs(DUCK_AMOUNTS[i][1] - ratio))
            self.duck_amount.setCurrentIndex(index)
            key = self.project.track(ducked[0].duck_under)
            self.duck_note.setText(f"It steps back while {key.name} speaks.")
        else:
            self.duck_note.setText("The music steps back while the dialogue speaks, and comes back in the pauses.")

    def _tracks(self, clips) -> list:
        return [self.project.track(track_id) for track_id in dict.fromkeys(clip.track_id for clip in clips)]

    @staticmethod
    def _repair_value(clip, name: str):
        """The repair's value on a clip as the panel shows it, or None when it is off."""
        value = clip.audio_processing.get(REPAIRS[name][2], 0)
        return value if value else None

    def _sync_model(self) -> None:
        """The line under Voice denoise: which model it uses, or plainly what it needs."""
        model = rnnoise_model()
        self.model_note.setText(f"Voice denoise model: {model.name}." if model is not None else NO_MODEL)

    def _sync_repairs(self, clips) -> None:
        for name, tick in self.repair_ticks.items():
            values = [self._repair_value(clip, name) for clip in clips]
            self._show_tick(tick, [value is not None for value in values])
            on = [value for value in values if value is not None]
            self._show_number(self.repair_numbers[name], on or [REPAIRS[name][8]])
        self._sync_model()
        self._show_tick(self.dynamics_tick, [clip.audio_processing.get("compress", 0) == 1 for clip in clips])
        others = []
        for key, name in OTHER_VALUES.items():
            if any(clip.audio_processing.get(key, 0) for clip in clips):
                others.append(name)
        self.other_label.setText(f"Also on, from Audio Cleanup...: {', '.join(others)}." if others else "")
        self.sections["clarity"].form.setRowVisible(self.other_label, bool(others))
        self._sync_profiles(clips)
        self._sync_dereverb(clips)

    def _sync_dereverb(self, clips) -> None:
        """Reduce echo: one clip at a time, never while it renders; the line says what it does, the time it takes
        on this PC once measured, and how the last render went."""
        import dereverb
        self.dereverb_button.setEnabled(len(clips) == 1 and self.dereverb_job is None)
        measured = dereverb._SPEED.get("medium")
        speed = f" About {measured:.0f} s per minute of sound on this PC." if measured is not None else ""
        self.dereverb_note.setText(" ".join(text for text in (DEREVERB_LINE + speed, self._dereverb_said) if text))
        self._sync_echo_offer(clips)

    def _sync_echo_offer(self, clips) -> None:
        """R36: the offer line and its two buttons for one clip holding protected recitation whose echo is still
        kept; after his choice, one line that says how to take it off."""
        import dereverb
        form = self.sections["repair"].form
        one = clips[0] if len(clips) == 1 else None
        offered = one is not None and offers_echo(self.project, one)
        reduced = (one is not None and not offered and echo_reduced(self.project, one)
                   and dereverb.is_recitation(self.project, one))
        for widget in (self.echo_offer_note, self.echo_listen_button, self.echo_apply_button):
            form.setRowVisible(widget, offered)
        free = self.dereverb_job is None and self.echo_preview_job is None
        self.echo_listen_button.setEnabled(offered and free)
        self.echo_apply_button.setEnabled(offered and free)
        status = ECHO_REDUCED_LINE if reduced else (self._echo_said if offered else "")
        self.echo_status.setText(status)
        form.setRowVisible(self.echo_status, bool(status))

    def _sync_profiles(self, clips) -> None:
        """The lit profile (when every clip follows the same one), the protected-recitation line, and the status."""
        names = {profile_name(clip.audio_processing) for clip in clips}
        current = names.pop() if len(names) == 1 else ""
        for name, button in self.profile_buttons.items():
            button.setChecked(name == current)
            button.setEnabled(self.profile_job is None)
        form = self.sections["presets"].form
        by_itself = any(takes_recitation(self.project, clip) for clip in clips)
        self.protected_note.setText(RECITATION_LINE if by_itself else PROTECTED_LINE)
        form.setRowVisible(self.protected_note, any(holds_protected(self.project, clip) for clip in clips))
        if self.profile_job is None:
            on = PROFILE_ON.format(name=current) if PROFILES.get(current) else ""
            echo = BAYAN_DEREVERB_HINT if current == "Bayan in a mosque" else ""
            self.profile_status.setText(" ".join(text for text in (on, echo, self._profile_said) if text))
        form.setRowVisible(self.profile_status, bool(self.profile_status.text()))

    # ----- changes: each becomes one command (or one group of commands for several clips)
    def _run(self, build, label: str) -> None:
        clips = self._sounding()
        if not clips or self._building:
            return
        try:
            commands = build(clips)
        except (_Refused, ValueError) as refusal:
            self._say(str(refusal))
            self._sync()  # Every field shows the project's value again.
            return
        self._say("")
        if len(commands) == 1:
            self.commandRequested.emit(commands[0][0], commands[0][1])
        elif commands:
            self.commandsRequested.emit(f"{label} of {len(clips)} clips", commands)

    def _check_unlocked(self, clip) -> None:
        if self.project.track(clip.track_id).locked:
            raise _Refused(LOCKED)
        if clip.parent_id:
            from layer_groups import ancestors
            if any(self.project.track(parent.track_id).locked for parent in ancestors(self.project, clip)):
                raise _Refused(PARENT_LOCKED)

    def _kind_clicked(self, key: str) -> None:
        if self._building:
            return

        def build(clips):
            sources = [self.project.source(source_id) for source_id in dict.fromkeys(c.source_id for c in clips)]
            kind = "" if all(source.sound_type == key for source in sources) else key  # The lit one: cleared.
            return [("source.sound_type", {"source_ids": [source.id for source in sources], "kind": kind})]
        self._run(build, "Kind of sound")

    def _gain_commands(self, clips, value: float) -> list:
        value = round(float(value), 2)
        if not -60 <= value <= 24:
            raise _Refused("The level can be from -60 dB to +24 dB.")
        commands = []
        for clip in clips:
            if abs(clip.audio_gain_db - value) < 1e-9:
                continue
            self._check_unlocked(clip)
            commands.append(("audio.clip", {"clip_id": clip.id, "gain_db": value}))
        return commands

    def _level_committed(self, value: float) -> None:
        self._run(lambda clips: self._gain_commands(clips, value), "Level")

    def _level_dragged(self, value: float) -> None:
        """While a level is dragged nothing is changed: the window may let it be heard (previewRequested)."""
        if self._building:
            return
        try:
            commands = self._gain_commands(self._sounding(), value)
        except (_Refused, ValueError):
            return
        if commands:
            self.previewRequested.emit(commands)

    def _target_chosen(self, _index: int) -> None:
        self._chosen_target = self.target()

    def _match_clicked(self) -> None:
        clips = self._sounding()
        if not clips or self._building:
            return
        try:
            for clip in clips:
                self._check_unlocked(clip)
        except _Refused as refusal:
            self._say(str(refusal))
            return
        self._say("")
        self.measureRequested.emit([clip.id for clip in clips], self.target())

    def _processing_commands(self, clips, change) -> list:
        """One audio.processing per clip whose cleanup chain ``change(values)`` alters; the values it does not touch
        (the measured noise level, the gate...) stay as they are."""
        commands = []
        for clip in clips:
            before = {key: value for key, value in clip.audio_processing.items() if value != LIMITS[key][0]}
            values = dict(before)
            change(values)
            values = {key: round(float(value), 2) for key, value in values.items() if value != LIMITS[key][0]}
            if values == before:
                continue
            self._check_unlocked(clip)
            validate_cleanup(values)
            commands.append(("audio.processing", {"clip_id": clip.id, "values": values}))
        return commands

    @staticmethod
    def _set_repair(values: dict, name: str, value) -> None:
        """Turn one repair on with ``value`` (as the panel shows it), or off (None)."""
        key = REPAIRS[name][2]
        if value is None or not value:
            values.pop(key, None)
        else:
            values[key] = float(value)

    def _repair_ticked(self, name: str) -> None:
        clips = self._sounding()
        turn_on = not all(self._repair_value(clip, name) is not None for clip in clips)
        value = self.repair_numbers[name].value() if turn_on else None
        self._run(lambda clips: self._processing_commands(clips, lambda values: self._set_repair(values, name, value)),
                  REPAIRS[name][1])

    def _repair_committed(self, name: str, value: float) -> None:
        self._run(lambda clips: self._processing_commands(clips, lambda values: self._set_repair(values, name, value)),
                  REPAIRS[name][1])

    def _dynamics_ticked(self) -> None:
        clips = self._sounding()
        turn_on = not all(clip.audio_processing.get("compress", 0) == 1 for clip in clips)

        def change(values):
            if turn_on:
                values["compress"] = 1
                values.setdefault("limit_db", DYNAMICS["limit_db"])  # A ceiling set in Audio Cleanup... stays.
            else:
                values.pop("compress", None)
                values.pop("limit_db", None)
        self._run(lambda clips: self._processing_commands(clips, change), "Dynamics")

    def _preset_clicked(self, name: str) -> None:
        def change(values):
            for key in [key for key in values if key in SHOWN or (key == "high_db" and values[key] < 0)]:
                del values[key]
            values.update(PRESETS[name])
        self._run(lambda clips: self._processing_commands(clips, change), name)

    def _profile_clicked(self, name: str) -> None:
        """Talk: ONE audio.processing per clip at once, as a preset. Recitation, Bayan in a mosque: measured in a job
        of the panel's own (profile_plan), then ONE step. A protected recitation may take any of them: nothing here
        cuts a clip or changes its timing."""
        if self._building:
            return
        self._profile_said = ""
        if not PROFILES[name]:
            def change(values):
                replaced = profile_change(values, name)
                values.clear()
                values.update(replaced)
            self._run(lambda clips: self._processing_commands(clips, change), name)
            self._sync()
            return
        clips = self._sounding()
        if not clips or self.profile_job is not None:
            self._sync()
            return
        try:
            for clip in clips:
                self._check_unlocked(clip)
        except _Refused as refusal:
            self._say(str(refusal))
            self._sync()
            return
        self._say("")
        from project import clone_data
        snapshot, ids, target = clone_data(self.project), [clip.id for clip in clips], self.target()
        before = self._fingerprint(ids)
        job = Job(lambda cancel, progress: profile_plan(snapshot, ids, name, target, cancel, progress))
        self.profile_job = job
        self._profile_busy(f"Measuring for {name}...")
        job.progress.connect(lambda percent: self._profile_busy(f"Measuring for {name}... {percent} %"))
        job.succeeded.connect(lambda result: self._profile_done(result, ids, before, name))
        job.failed.connect(lambda message: self._profile_ended(f"Could not measure: {message}"))
        job.cancelled.connect(lambda: self._profile_ended(f"{name} was cancelled."))
        job.finished.connect(self._profile_finished)
        _PROFILE_RUNNING.add(job)
        job.finished.connect(lambda: _PROFILE_RUNNING.discard(job))
        job.start()

    def _profile_busy(self, text: str) -> None:
        for button in self.profile_buttons.values():
            button.setEnabled(False)
        self.profile_status.setText(text)
        self.sections["presets"].form.setRowVisible(self.profile_status, True)

    def _profile_ended(self, text: str) -> None:
        self._profile_said = text
        self.profile_job = None
        self._sync()

    def _profile_done(self, result, ids, before, name: str) -> None:
        commands, text = result
        if self._fingerprint(ids) != before:
            self._profile_ended(PROFILE_CHANGED)
            return
        self._profile_ended(text)
        if len(commands) == 1:
            self.commandRequested.emit(*commands[0])
        elif commands:
            self.commandsRequested.emit(f"{name} on {len(ids)} clip{'s' if len(ids) != 1 else ''}", commands)

    def _profile_finished(self) -> None:
        if self.profile_job is not None:
            self.profile_job = None
            self._sync()

    def _model_clicked(self) -> None:
        start = str(rnnoise_model().parent) if rnnoise_model() is not None else ""
        path, _filter = QFileDialog.getOpenFileName(self, "Voice Denoise Model", start,
                                                    "RNNoise model (*.rnnn);;All files (*)")
        if path:
            self.choose_model(path)

    def choose_model(self, path: str) -> bool:
        """Use this RNNoise model for Voice denoise (checked first); the window is told so it can keep it."""
        try:
            model = set_rnnoise_model(path)
        except (OSError, ValueError) as error:
            self._say(str(error))
            return False
        self._say("")
        self._sync_model()
        self.rnnoiseModelChosen.emit(str(model) if model is not None else "")
        return True

    def _even_clicked(self) -> None:
        """Even Out Speakers: measure the selected clips in a job of the panel's own, then ONE audio.match_loudness."""
        clips = self._sounding()
        if not clips or self._building or self.even_job is not None:
            return
        try:
            if len(clips) < 2:
                raise _Refused(EVEN_NEEDS_TWO)
            for clip in clips:
                self._check_unlocked(clip)
        except _Refused as refusal:
            self._say(str(refusal))
            return
        self._say("")
        from project import clone_data
        snapshot, ids = clone_data(self.project), [clip.id for clip in clips]
        before = self._fingerprint(ids)
        job = Job(lambda cancel, progress: even_out_plan(snapshot, ids, None, cancel, progress))
        self.even_job = job
        self._even_busy(True, f"Measuring {len(ids)} clips...")
        job.progress.connect(lambda percent: self._even_busy(True, f"Measuring {len(ids)} clips... {percent} %"))
        job.succeeded.connect(lambda result: self._even_done(result, ids, before))
        job.failed.connect(lambda message: self._even_busy(False, f"Could not measure: {message}"))
        job.cancelled.connect(lambda: self._even_busy(False, "Even Out Speakers was cancelled."))
        job.finished.connect(self._even_finished)
        _RUNNING.add(job)  # Kept until it ends, even if the panel goes first.
        job.finished.connect(lambda: _RUNNING.discard(job))
        job.start()

    def _fingerprint(self, ids) -> list:
        """What a measurement depends on, for the clips ``ids`` (a change while measuring makes it stale)."""
        by_id = {clip.id: clip for clip in self.project.clips} if self.project is not None else {}
        return [(by_id[i].source_id, by_id[i].in_ms, by_id[i].duration_ms, by_id[i].speed,
                 dict(by_id[i].audio_processing), by_id[i].sound) if i in by_id else None for i in ids]

    def _even_busy(self, busy: bool, text: str) -> None:
        self.even_button.setEnabled(not busy)
        self.even_button.setText("Measuring..." if busy else "Even Out Speakers")
        self.even_status.setText(text)
        if self.project is not None:
            self.sections["level"].form.setRowVisible(self.even_status, bool(text) and self.kind() == "dialogue")

    def _even_done(self, result, ids, before) -> None:
        args, text = result
        if self._fingerprint(ids) != before:
            self._even_busy(False, EVEN_CHANGED)
            return
        self._even_busy(False, text)
        if args is not None:
            self.commandRequested.emit("audio.match_loudness", args)

    def _even_finished(self) -> None:
        self.even_job = None

    def _islamic_chosen(self, _index: int) -> None:
        if self._building or self.project is None:
            return
        mode = self.islamic_combo.currentData()
        if mode != getattr(self.project, "islamic_video", ""):
            self._say("")
            self.commandRequested.emit("project.islamic_video", {"mode": mode})

    def _fit_clicked(self) -> None:
        def build(clips):
            for clip in clips:
                self._check_unlocked(clip)
            return [("audio.fit_nasheed", {"clip_ids": [clip.id for clip in clips],
                                           "under_speech_db": float(self.under_speech_combo.currentData())})]
        self._run(build, "Fit nasheed")

    def _add_folder_clicked(self) -> None:
        if self.nasheed_library is None:
            self._say(NO_LIBRARY)
            return
        folder = QFileDialog.getExistingDirectory(self, "Add Nasheed Folder")
        if not folder:
            return
        try:
            counts = self.nasheed_library.add_folder(folder)
        except (OSError, ValueError) as error:
            self._say(str(error))
            return
        self._say("")
        total = len(self.nasheed_library.tracks())
        self.folder_status.setText(f"{counts['added']} new nasheed file{'s' if counts['added'] != 1 else ''} added. "
                                   f"The library has {total}.")
        self._sync()

    def _dialogue_track(self, music_track_id: str) -> str:
        """The track the music ducks under: the one with the most dialogue, other than the music's own."""
        weights: dict[str, int] = {}
        for clip in self.project.clips:
            if sounding(self.project, clip) and self.project.source(clip.source_id).sound_type == "dialogue":
                weights[clip.track_id] = weights.get(clip.track_id, 0) + clip.duration_ms
        if not weights:
            raise _Refused(NO_DIALOGUE)
        weights.pop(music_track_id, None)
        if not weights:
            raise _Refused(SAME_TRACK)
        order = {track.id: index for index, track in enumerate(self.project.tracks)}
        return max(weights, key=lambda track_id: (weights[track_id], -order.get(track_id, 0)))

    def _duck_commands(self, clips, ratio) -> list:
        """track.state for each music track: ducked under the dialogue at ``ratio``, or not at all (None)."""
        commands = []
        for track in self._tracks(clips):
            if ratio is None:
                if track.duck_under or track.duck_ratio:
                    commands.append(("track.state", {"track_id": track.id, "duck_under": "", "duck_ratio": 0.0}))
                continue
            under = self._dialogue_track(track.id)
            if track.duck_under != under or track.duck_ratio != ratio:
                commands.append(("track.state", {"track_id": track.id, "duck_under": under, "duck_ratio": ratio}))
        return commands

    def _duck_ticked(self) -> None:
        clips = self._sounding()
        turn_on = not all(track.duck_ratio and track.duck_under for track in self._tracks(clips))
        ratio = float(self.duck_amount.currentData()) if turn_on else None
        self._run(lambda clips: self._duck_commands(clips, ratio), "Duck under dialogue")

    def _duck_amount_chosen(self, _index: int) -> None:
        clips = self._sounding()
        if self._building or not clips:
            return
        if all(track.duck_ratio and track.duck_under for track in self._tracks(clips)):
            ratio = float(self.duck_amount.currentData())
            self._run(lambda clips: self._duck_commands(clips, ratio), "Ducking amount")

    # ----- Reduce echo (de-reverb)
    def _dereverb_clicked(self) -> None:
        """Reduce echo (de-reverb)...: ask the strength (and, for a recitation, the owner's explicit choice), then
        render in the background (start_dereverb)."""
        clips = self._sounding()
        if len(clips) != 1 or self.dereverb_job is not None:
            self._say(DEREVERB_ONE if len(clips) != 1 else "")
            return
        import dereverb
        dialog = DereverbDialog(dereverb.is_recitation(self.project, clips[0]), self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.start_dereverb(dialog.strength(), dialog.recitation_choice())
        dialog.deleteLater()

    def start_dereverb(self, strength: str = "medium", recitation_choice: bool = False, *, folder=None,
                       fallback_folder=None) -> bool:
        """Render the selected clip's de-reverbed sound in a job of the panel's own, then ask the window for ONE
        audio.dereverb. Refused (the panel says why) for a locked clip or a recitation without the owner's choice.
        Returns whether the job started."""
        import dereverb
        clips = self._sounding()
        if len(clips) != 1 or self.dereverb_job is not None:
            self._say(DEREVERB_ONE if len(clips) != 1 else "")
            return False
        clip = clips[0]
        try:
            self._check_unlocked(clip)
            if dereverb.is_recitation(self.project, clip) and not recitation_choice:
                raise _Refused(dereverb.RECITATION_REFUSED)
        except _Refused as refusal:
            self._say(str(refusal))
            return False
        self._say("")
        from project import clone_data
        snapshot, clip_id = clone_data(self.project), clip.id
        before = self._fingerprint([clip_id])
        fallback = fallback_folder or Path(tempfile.gettempdir()) / "Cutroom de-reverb"

        def work(cancel, progress):
            import media_engine
            path = dereverb.dereverb_clip_media(snapshot, clip_id, folder, strength=strength,
                                                recitation_choice=recitation_choice, fallback_folder=fallback,
                                                cancel_event=cancel, progress=progress)
            return path, media_engine.probe_media(path)
        job = Job(work)
        self.dereverb_job = job
        self._dereverb_said = "Reducing the echo..."
        job.progress.connect(lambda percent: self._dereverb_busy(f"Reducing the echo... {percent} %"))
        job.succeeded.connect(lambda result: self._dereverb_done(result, clip_id, before, recitation_choice))
        job.failed.connect(lambda message: self._dereverb_ended(f"Could not reduce the echo: {message}"))
        job.cancelled.connect(lambda: self._dereverb_ended("Reduce echo was cancelled. Nothing changed."))
        job.finished.connect(self._dereverb_finished)
        _DEREVERB_RUNNING.add(job)
        job.finished.connect(lambda: _DEREVERB_RUNNING.discard(job))
        self._sync()
        job.start()
        return True

    def cancel_dereverb(self) -> None:
        if self.dereverb_job is not None:
            self.dereverb_job.cancel()

    def _dereverb_busy(self, text: str) -> None:
        self._dereverb_said = text
        self.dereverb_note.setText(f"{DEREVERB_LINE} {text}")

    def _dereverb_ended(self, text: str) -> None:
        self._dereverb_said = text
        self.dereverb_job = None
        self._sync()

    def _dereverb_done(self, result, clip_id: str, before, recitation_choice: bool) -> None:
        path, source = result
        if self._fingerprint([clip_id]) != before:
            self._dereverb_ended(f"{DEREVERB_CHANGED} (The file {path.name} was kept.)")
            return
        # The protected recitation stays protected on the new file's clock (its WAV starts at the clip's In), and the
        # new file keeps the kind of sound, so this panel still shows its tools.
        clip = self.project.clip(clip_id)
        source.protected_ranges = ranges_in_render(self.project, clip)
        source.sound_type = self.project.source(clip.source_id).sound_type
        self._dereverb_ended(f"Echo reduced: the clip now plays {path.name}. One undo switches back.")
        self.commandRequested.emit("audio.dereverb", {"clip_id": clip_id, "new_source": source,
                                                      "recitation_choice": bool(recitation_choice)})

    def _dereverb_finished(self) -> None:
        if self.dereverb_job is not None:
            self.dereverb_job = None
            self._sync()

    # ----- R36: Reduce Echo offered on a recitation (listen, then the owner chooses)
    def listen_echo_preview(self, *, folder=None) -> bool:
        """Listen: Before and After: render a short preview of the selected recitation clip in a job of the panel's
        own (audio_cleanup.echo_preview) and play it. Nothing on the timeline changes. Returns whether it started."""
        clips = self._sounding()
        if (len(clips) != 1 or self.echo_preview_job is not None or self.dereverb_job is not None
                or not offers_echo(self.project, clips[0])):
            return False
        from project import clone_data
        snapshot, clip_id, playhead = clone_data(self.project), clips[0].id, self.playhead_ms
        target = Path(folder) if folder else Path(tempfile.gettempdir()) / "Cutroom de-reverb"

        def work(cancel, _progress):
            return echo_preview(snapshot, clip_id, target, playhead_ms=playhead, cancel_event=cancel)
        job = Job(work)
        self.echo_preview_job = job
        self._echo_said = ECHO_PREVIEW_BUSY
        job.succeeded.connect(self._echo_preview_ready)
        job.failed.connect(lambda message: self._echo_preview_said(f"Could not make the preview: {message}"))
        job.cancelled.connect(lambda: self._echo_preview_said(""))
        job.finished.connect(self._echo_preview_finished)
        _DEREVERB_RUNNING.add(job)
        job.finished.connect(lambda: _DEREVERB_RUNNING.discard(job))
        self._sync()
        job.start()
        return True

    def _echo_preview_ready(self, path) -> None:
        old, self.echo_preview_path = self.echo_preview_path, Path(path)
        if old is not None and old != self.echo_preview_path:
            try:
                old.unlink(missing_ok=True)
            except OSError:  # Still open in the player: the temporary folder keeps it.
                pass
        self._echo_said = ECHO_PREVIEW_PLAYING
        self._play_echo_preview(self.echo_preview_path)

    def _play_echo_preview(self, path) -> None:
        """Play the preview file once (Qt Multimedia, as Review Cuts plays its files)."""
        from PySide6.QtCore import QUrl
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        if self._echo_player is None:
            self._echo_player = QMediaPlayer(self)
            self._echo_output = QAudioOutput(self)
            self._echo_player.setAudioOutput(self._echo_output)
        self._echo_player.stop()
        self._echo_player.setSource(QUrl.fromLocalFile(str(path)))
        self._echo_player.play()

    def _echo_preview_said(self, text: str) -> None:
        self._echo_said = text

    def _echo_preview_finished(self) -> None:
        self.echo_preview_job = None
        self._sync()

    def apply_echo_offer(self, *, folder=None, fallback_folder=None) -> bool:
        """Reduce Echo on Recitation: the owner's own click is his choice, so the clip is rendered at the offer's
        gentle strength and ONE audio.dereverb follows (start_dereverb with recitation_choice). Returns whether the
        render started."""
        clips = self._sounding()
        if len(clips) != 1 or not offers_echo(self.project, clips[0]):
            return False
        self._echo_said = ""
        return self.start_dereverb(ECHO_OFFER_STRENGTH, True, folder=folder, fallback_folder=fallback_folder)


class DereverbDialog(QDialog):
    """Reduce echo (de-reverb): the strength, the time it takes on this PC, and - only for a clip holding protected
    recitation - the owner's explicit choice, unticked."""

    def __init__(self, recitation: bool = False, parent=None):
        super().__init__(parent)
        import dereverb
        self.setWindowTitle("Reduce Echo (De-reverb)")
        layout = QVBoxLayout(self)
        layout.addWidget(hint(dereverb.EXPLANATION))
        self.strength_box = QComboBox()
        self.strength_box.setAccessibleName("De-reverb strength")
        for key, line in dereverb.STRENGTH_LINES.items():
            self.strength_box.addItem(line, key)
        self.strength_box.setCurrentIndex(list(dereverb.STRENGTHS).index("medium"))
        layout.addWidget(self.strength_box)
        self.speed_label = hint(dereverb.speed_line("medium"))
        self.speed_label.setAccessibleName("Time on this PC")
        layout.addWidget(self.speed_label)
        self.strength_box.currentIndexChanged.connect(
            lambda _index: self.speed_label.setText(dereverb.speed_line(self.strength())))
        self.recitation_tick = QCheckBox(dereverb.RECITATION_CHOICE)
        self.recitation_tick.setToolTip(dereverb.RECITATION_REFUSED)
        self.recitation_tick.setVisible(recitation)
        layout.addWidget(self.recitation_tick)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Reduce echo")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if recitation:  # The recitation keeps its echo unless the owner ticks the choice himself.
            self.ok_button.setEnabled(False)
            self.recitation_tick.toggled.connect(self.ok_button.setEnabled)

    def strength(self) -> str:
        return str(self.strength_box.currentData())

    def recitation_choice(self) -> bool:
        return not self.recitation_tick.isHidden() and self.recitation_tick.isChecked()


__all__ = ["SoundPanel", "DereverbDialog", "EMPTY_TEXT", "KIND_HINT", "NO_DIALOGUE", "PRESETS", "even_out",
           "even_out_plan",
           "measure_loudness", "opens_for", "PROFILE_LINES", "RECITATION_LINE", "holds_protected", "profile_change",
           "profile_plan", "ECHO_APPLY", "ECHO_LISTEN", "ECHO_OFFER_LINE", "ECHO_REDUCED_LINE"]
