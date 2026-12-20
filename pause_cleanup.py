"""Pause cleanup candidates: find long pauses in a talking clip for REVIEW.

Nothing is changed by finding pauses. The recording's speech map (speech_map.py, made once and cached) says
where a voice is: every stretch longer than ``min_pause_ms`` with no voice - silence, a fan, a crowd, steady
music - is a pause, and a soft voice under noise is kept. Without a recognised voice (a test tone) the pauses are
the stretches quieter than a level measured from the recording's background; when no map can be made, FFmpeg
silencedetect at the old fixed -35 dB is the fallback. Each pause is shrunk so speech keeps a natural breath:
a little more is kept before speech starts again (KEEP_BEFORE_SPEECH_MS) than after it stops
(KEEP_AFTER_SPEECH_MS). The result says why each pause was found. The editor shows the list; only the ranges the
person ticks are removed (Editor.extract_ranges, one undo).

Room tone (Phase E wave 3 batch Q, the combined report's rank 24; report 05 section 2.11 "Room-tone fill"). A cut
that is faded on both sides (audio.cut_fades, Vidu's starter rule) dips to digital silence at the join, and a sped
pause's sound ends a little early (atempo drops a tail; time_stretch pads it with silence). "Fill cut pauses with
room tone" (ROOM_TONE_OPTION, on by default for talks: room_tone_default) fills those joins with the recording's
own quiet background:
- learn_room_tone renders a loopable bed (ROOM_TONE_BED_S) from the recording's quietest speech-free stretches (the
  speech map's background frames, never digital silence), joined with equal-power crossfades, to a WAV next to the
  media (blocking: run it in a worker, e.g. in the same job as find_pauses);
- the Editor commands timeline.remove_pauses (remove_pauses: the ticked pauses removed AND the joins filled, ONE
  undo) and audio.room_tone (fill_room_tone: the joins of any cut or speed-up, e.g. joins_after_speed_up) give each
  sound cut at a join at least ROOM_TONE_FADE_MS of fade on both sides and put a short room-tone clip under the
  join, faded in while the talk fades out and out while it fades in (a crossfade into the bed), on an audio track
  named "Room tone" (made when needed). The clip takes the talk's own cleanup and level, so the bed sounds the same.
Generated clips on a track below were chosen over a hook in media_engine's sound chain: they are ordinary clips
(seen, moved, muted, deleted like any other; one undo), and the render engine is not touched.
"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import re
import subprocess
import uuid
import wave

import media_engine as engine
import proc_guard
import speech_map
from speech_map import Pauses

SILENCE_TEST_DB = -35.0       # The old fixed silence test, kept as the fallback.
KEEP_AFTER_SPEECH_MS = 120    # Kept at the start of a pause, after the last word...
KEEP_BEFORE_SPEECH_MS = 200   # ... and a little more at its end, before the next word (a breath in).
SILENCE_START = re.compile(r"silence_start: (-?[\d.]+)")
SILENCE_END = re.compile(r"silence_end: (-?[\d.]+)")


def transcript_lines(project, clip_id: str) -> list[tuple[int, int, str]]:
    """The clip's transcript cues mapped to the timeline (clipped to the clip), in order."""
    clip = project.clip(clip_id)
    source = project.source(clip.source_id)
    if clip.is_group or not getattr(source, "transcript", None):
        raise ValueError("The selected clip's media has no transcript. Attach one with Media Bin > Transcript...")
    speed = getattr(clip, "speed", 1.0)
    lines = []
    for start, end, text in source.transcript:
        first = max(start, clip.in_ms)
        last = min(end, clip.out_ms)
        if last <= first:
            continue
        lines.append((clip.start_ms + round((first - clip.in_ms) / speed),
                      clip.start_ms + round((last - clip.in_ms) / speed), text))
    if not lines:
        raise ValueError("No transcript line falls inside the selected clip.")
    return lines


def transcript_word_lines(project, clip_id: str) -> list[tuple[int, int, str]]:
    """The clip's per-word transcript cues mapped to the timeline (words outside the clip
    dropped), in order; [] when the transcript carries no word timings."""
    clip = project.clip(clip_id)
    source = project.source(clip.source_id)
    if clip.is_group or not getattr(source, "transcript_words", None):
        return []
    speed = getattr(clip, "speed", 1.0)
    words = []
    for start, end, text in source.transcript_words:
        if start < clip.in_ms or start >= clip.out_ms:
            continue
        last = min(max(end, start), clip.out_ms)
        words.append((clip.start_ms + round((start - clip.in_ms) / speed),
                      clip.start_ms + round((last - clip.in_ms) / speed), text))
    return words


def _silence_test(clip, source, threshold_db: float, min_pause_ms: int, cancel_event) -> list[tuple[float, float]]:
    """FFmpeg silencedetect over the clip's source range: [(start_s, end_s)] clip-local."""
    ffmpeg, _ffprobe = engine.discover_tools()
    result = proc_guard.run(
        [ffmpeg, "-hide_banner", "-nostdin", "-ss", engine._seconds(clip.in_ms),
         "-t", engine._seconds(clip.duration_ms), "-i", source.path, "-map", "0:a:0", "-af",
         f"silencedetect=noise={threshold_db}dB:d={min_pause_ms / 1000:.3f}", "-f", "null", "-"],
        capture_output=True, text=True, timeout=1800, **engine._process_options())
    engine._check_cancel(cancel_event)
    if result.returncode != 0:
        raise engine.MediaError(f"Could not analyse the sound of {source.name}.")
    pauses, start = [], None
    for line in result.stderr.splitlines():
        if (match := SILENCE_START.search(line)):
            start = max(0.0, float(match.group(1)))
        elif (match := SILENCE_END.search(line)) and start is not None:
            pauses.append((start, float(match.group(1))))
            start = None
    if start is not None:
        pauses.append((start, clip.duration_ms / 1000))  # Silence running to the clip end.
    return pauses


def find_pauses(project, clip_id: str, *, threshold_db: float | None = None, min_pause_ms: int = 600,
                keep_ms: int | None = None, keep_after_ms: int = KEEP_AFTER_SPEECH_MS,
                keep_before_ms: int = KEEP_BEFORE_SPEECH_MS, cancel_event=None) -> Pauses:
    """Candidate (timeline_start_ms, timeline_end_ms) ranges to remove, in order (a speech_map.Pauses: ``why`` has
    a plain sentence per range, ``method`` how they were found).

    ``threshold_db`` None (default) uses the speech map; a number runs the plain silence test at that level.
    ``keep_ms`` keeps the same time on both sides (as before); otherwise ``keep_after_ms`` is kept after speech
    stops and ``keep_before_ms`` before it starts again."""
    clip = project.clip(clip_id)
    source = project.source(clip.source_id)
    if clip.is_group or not source.has_audio or source.media_type == "Graphic":
        raise ValueError("Select a clip with sound to find pauses in.")
    if getattr(clip, "speed", 1.0) != 1.0:
        raise ValueError("Find pauses on clips at 100% speed.")
    if keep_ms is not None:
        keep_after_ms = keep_before_ms = keep_ms
    if (threshold_db is not None and not -70 <= threshold_db <= -10) or not 200 <= min_pause_ms <= 10_000 \
            or not 0 <= keep_after_ms <= 1000 or not 0 <= keep_before_ms <= 1000:
        raise ValueError("Pause settings are out of range.")
    engine._check_cancel(cancel_event)
    spans, method = [], ""
    if threshold_db is None:
        found = speech_map.get_map(source.path, cancel_event)
        if found is not None:
            spans, method = speech_map.pause_spans(found, clip.in_ms, clip.duration_ms, min_pause_ms)
    if not method:
        level = SILENCE_TEST_DB if threshold_db is None else threshold_db
        note = ("" if threshold_db is not None
                else " (the fixed silence test: this recording's speech map could not be made)")
        spans = [(round(begin * 1000), round(end * 1000),
                  f"Quieter than {level:g} dB for {end - begin:.1f} s{note}.")
                 for begin, end in _silence_test(clip, source, level, min_pause_ms, cancel_event)]
        method = "silence test"
    ranges, reasons = [], []
    for begin, end, why in spans:
        first = clip.start_ms + begin + (keep_after_ms if begin > 0 else 0)
        last = clip.start_ms + min(clip.duration_ms, end) - (keep_before_ms if end < clip.duration_ms else 0)
        if last - first >= max(100, min_pause_ms - keep_after_ms - keep_before_ms):
            ranges.append((first, last))
            reasons.append(why)
    return Pauses(ranges, reasons, method)


# ----- room tone -----------------------------------------------------------------------------------------------------
ROOM_TONE_OPTION = "Fill cut pauses with room tone"
ROOM_TONE_TIP = ("Where a pause is cut, the join gets a short crossfade into the recording's own quiet background "
                 "(room tone), so the sound never drops to dead silence. It goes on an audio track named Room tone.")
ROOM_TONE_TRACK = "Room tone"
ROOM_TONE_FADE_MS = 40        # The crossfade on each side of a join (at least; longer fades stay).
ROOM_TONE_RATE = 48000
ROOM_TONE_BED_S = 20          # The bed's length; each join plays a different part of it.
ROOM_TONE_MATERIAL_MS = 6000  # Up to this much of the recording's background is used...
ROOM_TONE_PIECES = 12         # ... from at most this many stretches,
ROOM_TONE_MIN_MS = 300        # and at least this much is needed.
ROOM_TONE_STRETCH_FRAMES = 10  # A stretch of background is at least 200 ms long...
ROOM_TONE_EDGE_FRAMES = 2      # ... and 40 ms is left out at each end (away from speech and noises).
ROOM_TONE_CROSSFADE_MS = 30    # Equal-power crossfade between the stretches in the bed.
ROOM_TONE_SPREAD_MS = 2917     # Each join starts this much further into the bed (no two joins sound the same).
NO_ROOM_TONE = ("Cutroom could not find a quiet stretch without speech in this recording to learn its room tone "
                "from. The pauses can still be cut without it.")
SILENT_ROOM = "The background of this recording is digital silence already, so there is no room tone to fill with."


def room_tone_default(project, clip_id: str) -> bool:
    """Whether "Fill cut pauses with room tone" starts ticked for this clip: on for talks (dialogue, or a kind not
    chosen yet), off for music, effects and ambience."""
    clip = project.clip(clip_id)
    source = project.source(clip.source_id)
    return bool(source.has_audio) and getattr(source, "sound_type", "") in ("", "dialogue")


def joins_after_extract(ranges) -> list[int]:
    """The timeline times where the sound joins after these ranges are removed and the gaps closed."""
    joins, removed = [], 0
    for start, end in sorted((int(first), int(last)) for first, last in ranges):
        joins.append(start - removed)
        removed += end - start
    return joins


def joins_after_speed_up(ranges, speed: float) -> list[int]:
    """The timeline times where a sped-up pause meets the speech around it after Speed Up Quiet Parts
    (time_stretch.speed_up_ranges): both edges of each sped part."""
    joins, saved = [], 0
    for start, end in sorted((int(first), int(last)) for first, last in ranges):
        length = end - start
        new_length = max(1, round(length / float(speed)))
        joins += [start - saved, start - saved + new_length]
        saved += length - new_length
    return joins


def quiet_stretches(found, in_ms: int = 0, duration_ms=None) -> list[tuple[int, int]]:
    """The recording's quietest background stretches without speech (recording ms) inside the range, at most
    ROOM_TONE_MATERIAL_MS together, in time order: the speech map's background frames that are not digital silence,
    at least ROOM_TONE_STRETCH_FRAMES long, ROOM_TONE_EDGE_FRAMES left out at each end."""
    first, last = found._span(in_ms, duration_ms)
    classes = found.classes[first:last]
    levels = found.levels[first:last]
    quiet = (classes == speech_map.QUIET) & (levels > speech_map.DIGITAL_SILENCE_DB)
    candidates = []
    for start, stop in speech_map._runs(quiet):
        if stop - start < ROOM_TONE_STRETCH_FRAMES:
            continue
        start, stop = start + ROOM_TONE_EDGE_FRAMES, stop - ROOM_TONE_EDGE_FRAMES
        candidates.append((float(levels[start:stop].mean()), -(stop - start), first + start, first + stop))
    chosen, total = [], 0
    for _level, _length, start, stop in sorted(candidates):
        if total >= ROOM_TONE_MATERIAL_MS or len(chosen) >= ROOM_TONE_PIECES:
            break
        chosen.append((start * found.frame_ms, stop * found.frame_ms))
        total += (stop - start) * found.frame_ms
    return sorted(chosen)


def room_tone_bed(pieces, seconds: float = ROOM_TONE_BED_S):
    """A bed ``seconds`` long from these pieces of background ((n, channels) float arrays), each without its DC
    offset, one after another in turn, joined with equal-power crossfades (ROOM_TONE_CROSSFADE_MS), so its level
    never dips."""
    import numpy as np
    fade = int(ROOM_TONE_RATE * ROOM_TONE_CROSSFADE_MS / 1000)
    usable = [np.asarray(piece, dtype=np.float64) - np.asarray(piece, dtype=np.float64).mean(axis=0)
              for piece in pieces if len(piece) > 3 * fade]
    if not usable:
        raise ValueError(NO_ROOM_TONE)
    target = int(round(seconds * ROOM_TONE_RATE))
    angle = (np.arange(fade) + 0.5) / fade * np.pi / 2
    fade_out, fade_in = np.cos(angle)[:, None], np.sin(angle)[:, None]
    parts, length, index = [usable[0]], len(usable[0]), 1
    while length < target + fade:
        piece = usable[index % len(usable)]
        previous = parts[-1]
        parts[-1] = previous[:-fade]
        parts += [previous[-fade:] * fade_out + piece[:fade] * fade_in, piece[fade:]]
        length += len(piece) - fade
        index += 1
    return np.concatenate(parts)[:target]


def learn_room_tone(project, clip_id: str, folder=None, *, fallback_folder=None, cancel_event=None,
                    progress=None) -> Path:
    """Learn the room tone of a clip's recording and render it to a new WAV (48 kHz, 16-bit, stereo, ROOM_TONE_BED_S
    long) in ``folder`` - by default next to the media, else ``fallback_folder``. The stretches come from the clip's
    own range first, else from the whole recording. ValueError with a plain reason when there is no usable
    background. Blocking (run in a worker)."""
    import numpy as np
    clip = project.clip(clip_id)
    source = project.source(clip.source_id)
    if clip.is_group or not source.has_audio or not source.path or not Path(source.path).is_file():
        raise ValueError("Select a clip whose sound file is on this PC to learn its room tone.")
    engine._check_cancel(cancel_event)
    found = speech_map.get_map(source.path, cancel_event)
    if found is None:
        raise ValueError(NO_ROOM_TONE)
    stretches = quiet_stretches(found, clip.in_ms, clip.out_ms - clip.in_ms)
    if sum(end - start for start, end in stretches) < ROOM_TONE_MIN_MS:
        stretches = quiet_stretches(found)
    if sum(end - start for start, end in stretches) < ROOM_TONE_MIN_MS:
        quiet = (found.classes == speech_map.QUIET)
        if quiet.any() and float(found.levels[quiet].max()) <= speech_map.DIGITAL_SILENCE_DB:
            raise ValueError(SILENT_ROOM)
        raise ValueError(NO_ROOM_TONE)
    ffmpeg, _ffprobe = engine.discover_tools()
    pieces = []
    for number, (start, end) in enumerate(stretches, 1):
        engine._check_cancel(cancel_event)
        result = proc_guard.run(
            [ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-ss", engine._seconds(start),
             "-t", engine._seconds(end - start), "-i", str(source.path), "-map", "0:a:0", "-vn",
             "-ac", "2", "-ar", str(ROOM_TONE_RATE), "-f", "f32le", "-"],
            capture_output=True, timeout=600, **engine._process_options())
        if result.returncode == 0 and result.stdout:
            pieces.append(np.frombuffer(result.stdout[:len(result.stdout) // 8 * 8], dtype="<f4").reshape(-1, 2))
        if progress is not None:
            progress(round(90 * number / len(stretches)))
    bed = room_tone_bed(pieces)
    target = Path(folder) if folder else Path(source.path).parent
    try:
        target.mkdir(parents=True, exist_ok=True)
        stem = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in Path(source.path).stem)[:60] or "sound"
        final = target / f"{stem} room tone {uuid.uuid4().hex[:8]}.wav"
        _write_wav(final, bed)
    except OSError:
        if fallback_folder is None:
            raise ValueError(f"Cutroom cannot write the room tone next to the media ({target}).") from None
        target = Path(fallback_folder)
        target.mkdir(parents=True, exist_ok=True)
        final = target / f"room tone {uuid.uuid4().hex[:8]}.wav"
        _write_wav(final, bed)
    if progress is not None:
        progress(100)
    return final


def _write_wav(path: Path, samples) -> None:
    import numpy as np
    part = path.with_name(f".{path.name}.part")
    try:
        with wave.open(str(part), "wb") as output:
            output.setnchannels(samples.shape[1])
            output.setsampwidth(2)
            output.setframerate(ROOM_TONE_RATE)
            output.writeframes(np.clip(np.round(samples * 32767.0), -32768, 32767).astype("<i2").tobytes())
        part.replace(path)
    except BaseException:
        part.unlink(missing_ok=True)
        raise


def _sounding_at(project, clip) -> bool:
    if clip.is_group or clip.parent_id or not getattr(clip, "enabled", True):
        return False
    track = project.track(clip.track_id)
    source = project.source(clip.source_id)
    return (not track.locked and track.kind in ("Video", "Audio") and source.has_audio
            and (track.kind == "Audio" or clip.sound)
            and getattr(source, "sound_type", "") in ("", "dialogue"))  # Speech: not music, nor room tone itself.


def _fill_joins(project, room_tone, joins, fade_ms: int) -> int:
    """Fade the speech cuts at ``joins`` (sound of a dialogue kind or of no kind chosen; music keeps its cut) and
    put room-tone clips under them (see the module text). Returns the joins filled."""
    from project import CLIP_GAIN_DB, Clip, Track, new_id
    if type(fade_ms) is not int or not 5 <= fade_ms <= 1000:
        raise ValueError("The room tone crossfade must be 5 to 1000 ms.")
    if not getattr(room_tone, "has_audio", False) or room_tone.media_type != "Audio" or room_tone.duration_ms < 100:
        raise ValueError("The room tone must be a sound file.")
    sounding = [clip for clip in project.clips if _sounding_at(project, clip)]
    spans = []
    for join in sorted({int(value) for value in joins}):
        pairs = [(first, second) for first in sounding if abs(first.end_ms - join) <= 1
                 for second in sounding if second.track_id == first.track_id and abs(second.start_ms - join) <= 1
                 and second is not first]
        if not pairs:
            continue
        before = after = fade_ms
        for first, second in pairs:
            first.audio_fade_out_ms = max(first.audio_fade_out_ms, min(fade_ms, first.duration_ms))
            second.audio_fade_in_ms = max(second.audio_fade_in_ms, min(fade_ms, second.duration_ms))
            before = max(before, first.audio_fade_out_ms)
            after = max(after, second.audio_fade_in_ms)
        spans.append([max(0, join - before), join + after, pairs[0][0], join, join])
    if not spans:
        return 0
    merged = [spans[0]]  # [start, end, the talk clip it matches, the first join, the last join]
    for span in spans[1:]:
        if span[0] <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], span[1])
            merged[-1][4] = span[4]
        else:
            merged.append(span)
    source = deepcopy(room_tone)
    if any(item.id == source.id for item in project.sources):
        source.id = new_id()
    source.sound_type = "ambience"
    project.sources.append(source)
    bed = source.duration_ms
    for index, (start, end, reference, first_join, last_join) in enumerate(merged):
        track = next((item for item in project.tracks if item.kind == "Audio" and not item.locked
                      and item.name.startswith(ROOM_TONE_TRACK)
                      and not any(other.track_id == item.id and other.start_ms < end and other.end_ms > start
                                  for other in project.clips)), None)
        if track is None:
            names = {item.name for item in project.tracks}
            name = next(candidate for candidate in
                        [ROOM_TONE_TRACK] + [f"{ROOM_TONE_TRACK} {number}" for number in range(2, 1000)]
                        if candidate not in names)
            track = Track(new_id(), name, "Audio")
            project.tracks.append(track)
        gain = reference.audio_gain_db + project.track(reference.track_id).gain_db - track.gain_db
        gain = round(max(CLIP_GAIN_DB[0], min(CLIP_GAIN_DB[1], gain)), 2)
        position, pieces = start, []
        while position < end:
            length = min(end - position, bed)
            offset = (index * ROOM_TONE_SPREAD_MS) % max(1, bed - length + 1)
            piece = Clip(new_id(), source.id, track.id, position, offset, length, audio_gain_db=gain,
                         audio_processing=deepcopy(reference.audio_processing), label=ROOM_TONE_TRACK)
            project.clips.append(piece)
            pieces.append(piece)
            position += length
        pieces[0].audio_fade_in_ms = min(pieces[0].duration_ms, max(0, first_join - start))
        pieces[-1].audio_fade_out_ms = min(pieces[-1].duration_ms, max(0, end - last_join))
    return len(spans)


def remove_pauses(self, ranges: list, room_tone=None, fade_ms: int = ROOM_TONE_FADE_MS) -> int:
    """Remove the ticked pauses (as timeline.extract_many: every unlocked track, the gaps closed, a protected range
    never cut) and, with ``room_tone`` (a sound file from learn_room_tone), fill each join with room tone: the sound
    on both sides fades over ``fade_ms`` into a short room-tone clip on the Room tone track, so the background never
    drops to digital silence. ONE undo for all of it. Returns the ms removed."""
    def change(project) -> int:
        cleaned = sorted((int(first), int(last)) for first, last in ranges)
        if not cleaned:
            raise ValueError("Tick at least one range to remove.")
        previous_end = -1
        for start, end in cleaned:
            if start < 0 or end <= start or start < previous_end:
                raise ValueError("Ranges must be positive, in order and not overlapping.")
            previous_end = end
            self._range_for_lift(project, start, end)
            if not self.derived_build:
                self._refuse_protected_cut(project, start, end)
        for start, end in reversed(cleaned):
            self._delete_range(project, start, end)
        if room_tone is not None:
            _fill_joins(project, room_tone, joins_after_extract(cleaned), fade_ms)
        return sum(end - start for start, end in cleaned)
    return self._change(change)


def fill_room_tone(self, new_source, joins_ms: list, fade_ms: int = ROOM_TONE_FADE_MS) -> int:
    """Fill the sound cuts at these timeline times (joins_after_extract, joins_after_speed_up, or any cut) with room
    tone from ``new_source`` (learn_room_tone): both sides fade over ``fade_ms`` into a short room-tone clip on the
    Room tone track. A time with no sound cut is skipped. One undo. Returns the joins filled."""
    def change(project) -> int:
        if not isinstance(joins_ms, (list, tuple)) or not joins_ms:
            raise ValueError("Give at least one cut time to fill.")
        filled = _fill_joins(project, new_source, joins_ms, fade_ms)
        if not filled:
            raise ValueError("No sound cut was found at those times.")
        return filled
    return self._change(change)


METHODS = {"remove_pauses": remove_pauses, "fill_room_tone": fill_room_tone}


def attach(editor_class) -> None:
    """Give the Editor the timeline.remove_pauses and audio.room_tone command methods (command_catalog.specs calls
    this and wraps them)."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


def _attach_at_import() -> None:
    from project import Editor
    attach(Editor)


_attach_at_import()
