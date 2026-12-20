"""The "Watch" pass (plan version 2, Phase C, module "Render audit (the 'Watch' pass)"; decision R21): Cutroom
watches its own export the way a viewer would, after the export audit's other checks (export_audit.audit_file).

What it looks for, on the EXPORTED file:
- a frozen picture: a stretch where the picture does not change while the timeline shows a moving video clip (and
  that clip's own media does move there);
- stray frames at cuts: a frame of the outgoing shot after the cut point, or a flash frame (one frame that differs
  from both sides);
- captions: the text colour against the frame behind it (a WCAG-like contrast ratio) and the reading speed
  (characters per second, the owner's rule "Caption reading speed");
- clipped words: the sound around every cut is measured; where it is not quiet at the cut, Whisper (offline, the
  owner's own speech model) listens to 1.5 s on each side; a word cut in half is a finding with its time. A cut in
  quiet cannot cut a word, so Whisper only listens where the sound says it might have.
Black frames are the export audit's own check (export_audit.file_problems) and are not repeated here.

Every finding is export_audit.problem(...): an id, the time on the timeline, a plain sentence and a fix when one
exists. The pass only warns: it repairs nothing (R21's automatic repair stays the loudness repair).

A frame strip: the frame before and after each cut as small JPEGs in the export's audit folder
("<export name>.audit" beside the file), listed in the audit record for the review.

Speed: the export is decoded at most once and only near what is checked (the cuts, the middle of each caption, the
frozen candidates). Frozen candidates come from the file's packet sizes (a picture that does not change is stored
as almost-empty frames), which costs a read of the file, not a decode. The pass stops at about a quarter of the
video's length (BUDGET_SHARE, at least MIN_BUDGET_S) and says what it did not reach.

No Qt here (export_audit runs inside the export's job); numpy, PyAV and OpenCV are the project's own dependencies.
"""

from __future__ import annotations

import bisect
from collections import deque
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import uuid
import wave

import proc_guard

BUDGET_SHARE = 0.25          # The pass takes at most about a quarter of the video's length...
MIN_BUDGET_S = 15.0          # ... and at least this long (opening the files and the speech model take time).
SOUND_SHARE = 0.45           # The sound checks (Whisper) may use this share of the budget; the picture the rest.
EDGE_FRAMES = 2              # Cuts this close to the start or end of the export are not checked.

FROZEN_MIN_MS = 500          # A picture standing still this long where the timeline moves is a finding.
FROZEN_MAX_CANDIDATES = 12   # The longest still stretches are confirmed by decoding; more are not looked at.
TINY_MIN_BYTES = 120         # A frame stored in at most this many bytes (or TINY_SHARE of the median frame,
TINY_MAX_BYTES = 1500        # at most TINY_MAX_BYTES) repeats the frame before it.
TINY_SHARE = 0.10
EXTEND_MS = 600              # An encoder spends the first frames of a still picture refining it (not tiny): the
#                              decoded frames up to 600 ms before a still stretch are compared to find its start.
STILL_DIFF = 1.5             # Two small grey frames closer than this (mean difference, 0-255) are the same picture,
MOVES_DIFF = 2.5             # and further apart than this they move.

CUT_WINDOW_FRAMES = 3        # Frames looked at on each side of a cut.
CUT_MIN_DIFF = 8.0           # A change between two frames at least this big (mean grey difference) ...
CUT_RATIO = 3.0              # ... and this many times the motion around it is a shot change.
GREY_WIDTH = 64              # Frames are compared as 64 px wide grey pictures.

STRIP_WIDTH = 240            # The frame strip's JPEGs: 240 px wide.
STRIP_QUALITY = 80
STRIP_MAX_CUTS = 400
AUDIT_SUFFIX = ".audit"      # "<export name>.audit" beside the export holds the frame strip.

MIN_CONTRAST = 3.0           # WCAG's minimum for large text (captions are large); below it a caption is hard to read.
CONTRAST_WIDTH = 320         # The frame behind a caption is read at 320 px wide.
COLOUR_NEAR = 48.0           # A pixel this close (RGB distance) to the text or outline colour belongs to the text.
OUTLINE_MIN_PX = 2.0         # An outline at least this wide (or a drop shadow) carries the contrast itself.

HALF_MS = 1500               # Whisper listens to 1.5 s on each side of a cut.
RATE = 16000                 # The sound is read as 16 kHz mono (what Whisper takes).
LEVEL_MS = 10                # Sound levels in 10 ms windows.
EDGE_MS = 20                 # The sound just before and just after the cut: 20 ms each side,
EDGE_SKIP_MS = 5             # leaving out the 5 ms at the cut itself (the encoder smears it).
BODY_MS = 100                # A word's body: the loudest level in the 100 ms before / after the edge.
LOUD_ABOVE_FLOOR_DB = 15.0   # "Loud" at the cut: 15 dB above the quiet around it, at most 25 dB under its loudest,
LOUD_BELOW_PEAK_DB = 25.0    # and never quieter than -50 dBFS.
LOUD_MIN_DB = -50.0
STEP_DB = 12.0               # A sound that stops (or starts) at the cut drops (or rises) by at least 12 dB there,
BODY_NEAR_DB = 4.0           # still within 4 dB of its body (a word that ends by itself fades out first).
FADE_MS = 30                 # A clip edge with a sound fade of at least 30 ms is not a hard cut.
WORD_REACH_MS = 150          # A word that ends or starts this close to an abrupt cut is the word at the cut;
WORD_INSIDE_MS = 60          # where the sound runs on, the word must run this far on both sides of the cut.
CHUNK_MS = 30000             # Whisper hears 30 s at a time: nine 3.2 s slots (3 s of sound and 0.2 s of silence)
SLOT_MS = 3200               # per 30 s, so no 30 s boundary falls inside a window.
SLOTS_PER_CHUNK = 9
CHUNK_COST_S = 4.0           # About what one 30 s piece costs the base model on this laptop (measured 13 Nov),
MODEL_LOAD_S = 3.0           # and loading the model once it is in the disk cache.
BATCH_CHUNKS = 1             # Whisper runs on one piece (9 cuts) at a time: a run cut short loses only those.
PREFERRED_MODELS = ("ggml-base.bin", "ggml-small.bin", "ggml-tiny.bin")

DATA_DIR = None              # The data folder, when a caller sets it; else the window's (see speech_model).
SOUND_FORMATS = ("mp3", "m4a", "wav", "flac")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_NAMED_COLOURS = {"white": (255, 255, 255), "black": (0, 0, 0), "yellow": (255, 255, 0), "red": (255, 0, 0),
                  "green": (0, 128, 0), "blue": (0, 0, 255), "gray": (128, 128, 128), "grey": (128, 128, 128),
                  "orange": (255, 165, 0)}


# ----------------------------------------------------------------------------- what the timeline says
def watch_facts(project, start_ms: int, length_ms: int) -> dict:
    """What the Watch pass needs from the export's frozen project, read on the window's thread (cheap): the picture
    cuts, the sound cuts, where the timeline shows a moving video clip, and the captions. Times are timeline ms
    inside the exported range [start_ms, start_ms + length_ms)."""
    start, end = int(start_ms), int(start_ms) + max(0, int(length_ms))
    try:
        fps = float(project.frame_rate) or 30.0
    except (TypeError, ValueError, ZeroDivisionError):
        fps = 30.0
    frame = 1000.0 / fps
    sources = {source.id: source for source in project.sources}
    tracks = {track.id: track for track in project.tracks}
    order = {track.id: index for index, track in enumerate(project.tracks)}
    soloed = any(getattr(track, "solo", False) for track in project.tracks)
    pictures, sounds = [], []
    for clip in project.clips:
        source, track = sources.get(clip.source_id), tracks.get(clip.track_id)
        if clip.is_group or not getattr(clip, "enabled", True) or clip.duration_ms <= 0 or source is None \
                or track is None:
            continue
        if track.kind == "Video" and not track.hidden and source.media_type in ("Video", "Image"):
            pictures.append((clip, source, track))
        audible = not track.muted and (not soloed or getattr(track, "solo", False))
        if (source.has_audio and not source.is_still and audible and (track.kind == "Audio" or clip.sound)
                and getattr(source, "sound_type", "") not in ("music", "effects", "ambience")):
            sounds.append((clip, source, track))
    margin = EDGE_FRAMES * frame
    keep = [start + margin, end - margin]
    return {"fps": fps, "size": [int(project.width or 0), int(project.height or 0)],
            "cuts": _edit_points(pictures, keep, sound=False),
            "sound_cuts": _edit_points(sounds, keep, sound=True),
            "motion": _motion_spans(pictures, order, start, end),
            "captions": _captions(project, start, end)}


def _continues(before, after) -> bool:
    """A razor split, not a cut: the same media goes on from the same point at the same speed."""
    return (before.source_id == after.source_id and before.end_ms == after.start_ms
            and before.out_ms == after.in_ms and before.speed == after.speed)


def _edit_points(items, keep, *, sound: bool) -> list[int]:
    """The times where a clip starts or ends (razor splits left out; for sound, edges with a fade left out)."""
    by_track: dict[str, list] = {}
    for clip, _source, track in items:
        by_track.setdefault(track.id, []).append(clip)
    points = set()
    for clips in by_track.values():
        clips.sort(key=lambda clip: (clip.start_ms, clip.end_ms))
        for index, clip in enumerate(clips):
            before = clips[index - 1] if index else None
            after = clips[index + 1] if index + 1 < len(clips) else None
            if not (before is not None and _continues(before, clip)) \
                    and not (sound and clip.audio_fade_in_ms >= FADE_MS):
                points.add(int(clip.start_ms))
            if not (after is not None and _continues(clip, after)) \
                    and not (sound and clip.audio_fade_out_ms >= FADE_MS):
                points.add(int(clip.end_ms))
    return sorted(point for point in points if keep[0] < point < keep[1])


def _motion_spans(pictures, order, start: int, end: int) -> list[list]:
    """[timeline start, timeline end, media path, media time at the start, speed, clip name] where the top picture
    is a moving video clip (a still picture or a graphic on top: nothing moves there)."""
    events = sorted({start, end} | {clip.start_ms for clip, _s, _t in pictures if start < clip.start_ms < end}
                    | {clip.end_ms for clip, _s, _t in pictures if start < clip.end_ms < end})
    by_start = sorted(pictures, key=lambda item: item[0].start_ms)
    active: dict[str, tuple] = {}
    position, spans, last_clip = 0, [], None
    for here, there in zip(events, events[1:]):
        while position < len(by_start) and by_start[position][0].start_ms <= here:
            item = by_start[position]
            active[item[0].id] = item
            position += 1
        for ident in [ident for ident, item in active.items() if item[0].end_ms <= here]:
            del active[ident]
        top = max(active.values(), key=lambda item: (order.get(item[2].id, 0), item[0].start_ms), default=None)
        if top is None or top[1].media_type != "Video" or not top[1].has_video:
            last_clip = None
            continue
        clip, source = top[0], top[1]
        if last_clip is clip and spans and spans[-1][1] == here:
            spans[-1][1] = there
            continue
        speed = float(getattr(clip, "speed", 1.0) or 1.0)
        spans.append([int(here), int(there), str(source.path), clip.in_ms + (here - clip.start_ms) * speed, speed,
                      getattr(clip, "label", "") or source.name])
        last_clip = clip
    return spans


def _captions(project, start: int, end: int) -> list[dict]:
    """The visible captions inside the range: text, times, colours and the box as fractions of the frame."""
    import rules_engine
    width, height = float(project.width or 1920), float(project.height or 1080)
    found = []
    for clip, graphic, _role in rules_engine._text_clips(project, captions_only=True):
        if clip.end_ms <= start or clip.start_ms >= end:
            continue
        shadow = any(effect.kind == "drop_shadow" and effect.enabled
                     and float(effect.params.get("opacity", 0.6)) >= 0.5 for effect in clip.effects)
        found.append({"id": clip.id, "start": int(clip.start_ms), "end": int(clip.end_ms), "text": graphic.text,
                      "color": graphic.color, "background": graphic.background or "",
                      "stroke_color": graphic.stroke_color, "stroke_width": float(graphic.stroke_width or 0.0),
                      "shadow": shadow, "box": [graphic.x / width, graphic.y / height, graphic.width / width,
                                                graphic.height / height]})
    return found


# ----------------------------------------------------------------------------- small helpers
def _clock(ms) -> str:
    seconds = max(0, int(ms or 0)) // 1000
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def colour(text) -> tuple | None:
    """(r, g, b, alpha 0-1) of "#rgb", "#rrggbb", Qt's "#aarrggbb" or a few names; None when it is not a colour."""
    value = str(text or "").strip().lower()
    if value in _NAMED_COLOURS:
        return (*_NAMED_COLOURS[value], 1.0)
    if not value.startswith("#"):
        return None
    digits, alpha = value[1:], 1.0
    if len(digits) == 3:
        digits = "".join(character * 2 for character in digits)
    if len(digits) == 8:
        alpha, digits = int(digits[:2], 16) / 255, digits[2:]
    if len(digits) != 6 or not re.fullmatch(r"[0-9a-f]{6}", digits):
        return None
    return int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16), alpha


def luminance(rgb) -> float:
    """WCAG relative luminance of an sRGB colour (0-255 channels)."""
    def linear(channel):
        value = float(channel) / 255
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
    red, green, blue = (linear(channel) for channel in rgb[:3])
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast_ratio(first, second) -> float:
    """WCAG contrast ratio of two colours: 1 (the same) to 21 (black on white)."""
    light, dark = sorted((luminance(first), luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


class _Stop:
    """The owner's cancel and the pass's time limit as one event-like object (``is_set``), for FFmpeg runs."""

    def __init__(self, cancel, deadline: float, clock):
        self.cancel, self.deadline, self.clock = cancel, deadline, clock

    def cancelled(self) -> bool:
        return self.cancel is not None and self.cancel.is_set()

    def out_of_time(self) -> bool:
        return self.clock() > self.deadline

    def is_set(self) -> bool:
        return self.cancelled() or self.out_of_time()


def _raise_if_cancelled(stop: _Stop) -> None:
    if stop.cancelled():
        from media_engine import RenderCancelled
        raise RenderCancelled("Operation cancelled.")


# ----------------------------------------------------------------------------- the picture: one decode, in order
def scan_packets(path) -> dict | None:
    """The picture stream's frames as stored: [(ms, bytes, keyframe)] in time order, the keyframe times and the
    frame rate - read without decoding. None when the file has no picture."""
    import av
    with av.open(str(path)) as container:
        if not container.streams.video:
            return None
        stream = container.streams.video[0]
        base, first = float(stream.time_base), stream.start_time or 0
        rate = stream.average_rate or stream.guessed_rate
        frames = [((packet.pts - first) * base * 1000, packet.size, bool(packet.is_keyframe))
                  for packet in container.demux(stream) if packet.pts is not None and packet.size]
    frames.sort()
    return {"frames": frames, "keys": [ms for ms, _size, key in frames if key],
            "fps": float(rate) if rate else 30.0}


def still_runs(frames, frame_ms: float) -> list[tuple[float, float]]:
    """(start ms, end ms) of the stretches stored as almost-empty frames (each repeats the one before it): the
    candidates for a frozen picture. Keyframes inside a stretch do not end it."""
    sizes = sorted(size for _ms, size, key in frames if not key)
    if not sizes:
        return []
    tiny = max(TINY_MIN_BYTES, min(TINY_MAX_BYTES, TINY_SHARE * sizes[len(sizes) // 2]))
    runs, begin, last = [], None, None
    for index, (ms, size, key) in enumerate(frames):
        if not key and size <= tiny:
            if begin is None:
                begin = frames[index - 1][0] if index else ms  # The frame before is the picture that stands still.
            last = ms
        elif key and begin is not None:
            continue
        else:
            if begin is not None and last + frame_ms - begin >= FROZEN_MIN_MS:
                runs.append((begin, last + frame_ms))
            begin = None
    if begin is not None and last + frame_ms - begin >= FROZEN_MIN_MS:
        runs.append((begin, last + frame_ms))
    return runs


class _Want:
    """Frames wanted from [first, last] (ms in the file), handed to ``handle([(ms, frame), ...])``."""
    __slots__ = ("first", "last", "handle")

    def __init__(self, first: float, last: float, handle):
        self.first, self.last, self.handle = float(first), float(last), handle


def serve(path, wants, *, keys=None, stop=None, counts: dict | None = None) -> int:
    """Decode the picture ONCE, in time order, and hand every want the frames in its range. Between wants it seeks
    only when the keyframe before the next want is nearer than decoding on (``keys``: keyframe times from
    scan_packets; None seeks for every want). Returns how many wants were served; ``stop()`` True ends early.
    ``counts["decoded"]`` (when given) grows by every frame decoded."""
    import av
    pending = deque(sorted(wants, key=lambda want: want.first))
    if not pending:
        return 0
    served = 0
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        stream.thread_type = "AUTO"
        base, origin = float(stream.time_base), stream.start_time or 0
        rate = stream.average_rate or stream.guessed_rate
        frame_ms = 1000.0 / float(rate) if rate else 1000.0 / 30
        half = frame_ms / 2
        opened, held = [], deque()
        decoder, last, sought = None, None, None

        def finish(want, frames):
            nonlocal served
            want.handle([(ms, frame) for ms, frame in frames if want.first - half <= ms <= want.last + half])
            served += 1

        while pending or opened:
            if stop is not None and stop():
                return served
            if not opened and pending[0] is not sought:  # One seek per want at most; then decode on to it.
                target = pending[0].first - half
                behind = held[0][0] if held else last
                key = keys[bisect.bisect_right(keys, target) - 1] if keys and keys[0] <= target else 0.0
                if decoder is None or behind is None or target < behind - 1:
                    jump = True
                else:
                    jump = keys is None or (target - key) + 10 * frame_ms < target - last
                if jump:
                    sought = pending[0]
                    if decoder is None and keys is not None and key <= 0:
                        decoder = container.decode(stream)
                    else:
                        container.seek(max(0, int(target / 1000 / base) + origin), stream=stream, backward=True,
                                       any_frame=False)
                        decoder = container.decode(stream)
                    held.clear()
                    last = None
            try:
                frame = next(decoder)
            except StopIteration:
                frame = None
            except av.FFmpegError:
                frame = None
            if frame is None:
                for want in opened + list(pending):
                    finish(want, held)
                return served
            if counts is not None:
                counts["decoded"] = counts.get("decoded", 0) + 1
            if frame.pts is None:
                continue
            here = (frame.pts - origin) * base * 1000
            last = here
            while pending and pending[0].first - half <= here:
                opened.append(pending.popleft())
            if not opened:
                continue
            held.append((here, frame))
            for want in [want for want in opened if here > want.last + half]:
                opened.remove(want)
                finish(want, held)
            lowest = min([want.first for want in opened] + ([pending[0].first] if pending else [math.inf])) - half
            while held and held[0][0] < lowest:
                held.popleft()
    return served


def grey(frame, width: int = GREY_WIDTH):
    """A small grey picture (float32) of a decoded frame."""
    import numpy as np
    height = max(2, round(width * frame.height / max(1, frame.width) / 2) * 2)
    return frame.reformat(width=width, height=height, format="gray").to_ndarray().astype(np.float32)


def difference(first, second) -> float:
    import numpy as np
    return float(np.mean(np.abs(first - second)))


def _write_jpeg(frame, target: Path) -> bool:
    try:
        import cv2
    except ImportError:
        return False
    height = max(2, round(STRIP_WIDTH * frame.height / max(1, frame.width) / 2) * 2)
    picture = frame.reformat(width=STRIP_WIDTH, height=height, format="bgr24").to_ndarray()
    done, data = cv2.imencode(".jpg", picture, [cv2.IMWRITE_JPEG_QUALITY, STRIP_QUALITY])
    if not done:
        return False
    target.write_bytes(data.tobytes())
    return True


def audit_folder(path) -> Path:
    """Where the frame strip of an export goes: "<export name>.audit" beside the export."""
    path = Path(path)
    return path.with_name(path.stem + AUDIT_SUFFIX)


def judge_cut(greys, first_index: int, aligned: bool) -> tuple[str, int] | None:
    """What the frames around a cut show: ("flash", frame index) for one frame unlike both of its neighbours,
    ("stray", frames) when the shot changes that many frames after the cut point, None when the cut is clean or
    cannot be judged (no clear change: a jump cut between similar pictures, or fast motion).
    ``first_index``: the frame that should be the new shot's first; ``aligned``: the cut falls on a frame."""
    if len(greys) < 3:
        return None
    changes = [difference(greys[index - 1], greys[index]) for index in range(1, len(greys))]
    calm = sorted(changes)[: max(1, len(changes) - 2)]
    threshold = max(CUT_MIN_DIFF, CUT_RATIO * (sum(calm) / len(calm)))
    big = [index + 1 for index, value in enumerate(changes) if value >= threshold]  # boundary before frame i
    for boundary in big:
        if boundary + 1 in big:
            return ("flash", boundary)
    if len(big) != 1:
        return None
    allowed = {first_index} if aligned else {first_index - 1, first_index}
    if big[0] > max(allowed):
        return ("stray", big[0] - max(allowed))
    return None


# ----------------------------------------------------------------------------- the sound: one read, levels, Whisper
def sound_windows(path, centres_ms, stop: _Stop, half_ms: int = HALF_MS) -> dict:
    """{centre: int16 samples of [centre - half_ms, centre + half_ms)} at 16 kHz mono, read in ONE pass of FFmpeg
    over the file (stopping after the last window). {} when the file has no sound."""
    import numpy as np
    from media_engine import discover_tools
    centres = sorted(set(int(centre) for centre in centres_ms))
    if not centres:
        return {}
    per_ms = RATE // 1000
    spans = [((centre - half_ms) * per_ms, (centre + half_ms) * per_ms, centre) for centre in centres]
    windows = {centre: np.zeros(2 * half_ms * per_ms, dtype=np.int16) for centre in centres}
    ffmpeg, _probe = discover_tools()
    process = proc_guard.popen([ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-i", str(path), "-map", "0:a:0",
                                "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"], stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    position, first, got = 0, 0, False
    try:
        while first < len(spans):
            _raise_if_cancelled(stop)
            block = process.stdout.read(1 << 16)
            if not block:
                break
            block = block[: len(block) // 2 * 2]
            samples = np.frombuffer(block, dtype=np.int16)
            got = got or bool(len(samples))
            end = position + len(samples)
            while first < len(spans) and spans[first][1] <= position:
                first += 1
            for begin, finish, centre in spans[first:]:
                if begin >= end:
                    break
                low, high = max(begin, position), min(finish, end)
                if high > low:
                    windows[centre][low - begin: high - begin] = samples[low - position: high - position]
            position = end
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate()
    return windows if got else {}


def levels_db(samples):
    """RMS level (dBFS) of each LEVEL_MS window."""
    import numpy as np
    size = RATE * LEVEL_MS // 1000
    count = len(samples) // size
    blocks = samples[: count * size].astype(np.float64).reshape(count, size) / 32768.0
    return 10 * np.log10(np.mean(blocks * blocks, axis=1) + 1e-12)


def _mean_db(samples, first_ms: float, last_ms: float) -> float:
    import numpy as np
    per_ms = RATE // 1000
    piece = samples[max(0, int(first_ms * per_ms)): max(0, int(last_ms * per_ms))].astype(np.float64) / 32768.0
    if not len(piece):
        return -120.0
    return float(10 * np.log10(np.mean(piece * piece) + 1e-12))


def judge_sound(samples, half_ms: int = HALF_MS) -> dict:
    """Whether the sound is cut while it is loud at the window's middle (the cut): "hard_stop" (it stops dead at
    the cut, still at its full level), "hard_start" (it starts at full level), "through" (loud on both sides) and
    "suspect" (any of them: a word may be cut there)."""
    import numpy as np
    levels = np.maximum(levels_db(samples), -100.0)  # Digital silence counts as the quietest background.
    if not len(levels) or float(levels.max()) <= -100.0:
        return {"suspect": False, "hard_stop": False, "hard_start": False, "through": False}
    floor, peak = float(np.percentile(levels, 10)), float(np.percentile(levels, 95))
    loud = max(floor + LOUD_ABOVE_FLOOR_DB, peak - LOUD_BELOW_PEAK_DB, LOUD_MIN_DB)
    cut = half_ms
    before = _mean_db(samples, cut - EDGE_SKIP_MS - EDGE_MS, cut - EDGE_SKIP_MS)
    after = _mean_db(samples, cut + EDGE_SKIP_MS, cut + EDGE_SKIP_MS + EDGE_MS)
    body_before = max(_mean_db(samples, start, start + EDGE_MS)
                      for start in range(cut - EDGE_SKIP_MS - BODY_MS, cut - EDGE_SKIP_MS - EDGE_MS + 1, 10))
    body_after = max(_mean_db(samples, start, start + EDGE_MS)
                     for start in range(cut + EDGE_SKIP_MS, cut + EDGE_SKIP_MS + BODY_MS - EDGE_MS + 1, 10))
    loud_before, loud_after = before >= loud, after >= loud
    hard_stop = loud_before and before >= body_before - BODY_NEAR_DB and before - after >= STEP_DB
    hard_start = loud_after and after >= body_after - BODY_NEAR_DB and after - before >= STEP_DB
    through = loud_before and loud_after
    return {"suspect": hard_stop or hard_start or through, "hard_stop": hard_stop, "hard_start": hard_start,
            "through": through, "before_db": round(before, 1), "after_db": round(after, 1)}


def speech_model(explicit=None) -> Path | None:
    """The speech model the pass listens with: ``explicit`` (False: never listen), CUTROOM_WHISPER_MODEL, else the
    installed models of the data folder (DATA_DIR, or the window's: it sets subject_isolation.MASK_DIR to
    <data>/masks), the base model first (quick and good enough to hear a cut word). None when there is none."""
    if explicit is False:
        return None
    if explicit:
        return Path(explicit) if Path(explicit).is_file() else None
    configured = os.environ.get("CUTROOM_WHISPER_MODEL")
    if configured and Path(configured).is_file():
        return Path(configured)
    data_dir = DATA_DIR
    if data_dir is None:
        masks = getattr(sys.modules.get("subject_isolation"), "MASK_DIR", None)
        data_dir = Path(masks).parent if masks else None
    if data_dir is None:
        return None
    import transcription
    models = transcription.available_models(data_dir)
    for name in PREFERRED_MODELS:
        for model in models:
            if model.name == name:
                return model
    return models[0] if models else None


def listen(windows: dict, model, stop: _Stop, *, language: str = "auto") -> dict:
    """{centre: [[start, end, word], ...]} - Whisper's words of each window, in ms from the window's start. The
    windows are laid out nine to a 30 s piece (3 s of sound and 0.2 s of silence each), so ONE Whisper run hears
    them all and no 30 s boundary falls inside a window."""
    import numpy as np
    import transcription
    centres = sorted(windows)
    if not centres:
        return {}
    per_ms = RATE // 1000
    chunks = -(-len(centres) // SLOTS_PER_CHUNK)
    pcm = np.zeros(chunks * CHUNK_MS * per_ms, dtype=np.int16)
    starts = {}
    for index, centre in enumerate(centres):
        chunk, slot = divmod(index, SLOTS_PER_CHUNK)
        offset = chunk * CHUNK_MS + slot * SLOT_MS
        samples = windows[centre]
        pcm[offset * per_ms: offset * per_ms + len(samples)] = samples
        starts[offset] = centre
    wav = Path(tempfile.gettempdir()) / f"cutroom-watch-{uuid.uuid4().hex}.wav"
    try:
        with wave.open(str(wav), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(RATE)
            handle.writeframes(pcm.tobytes())
        words = transcription.transcribe(wav, model, language=language, cancel_event=stop, max_len=1, vad=False,
                                         clean=False, queue_seconds=CHUNK_MS // 1000)
    finally:
        wav.unlink(missing_ok=True)
    heard = {centre: [] for centre in centres}
    offsets = sorted(starts)
    for start, end, text in words:
        index = bisect.bisect_right(offsets, start) - 1
        if index < 0:
            continue
        offset = offsets[index]
        if start - offset >= 2 * HALF_MS:
            continue  # In the silence between two windows.
        heard[starts[offset]].append([int(start - offset), int(end - offset), str(text)])
    return heard


def word_at_cut(words, centre: int = HALF_MS, reach: int = WORD_REACH_MS) -> list | None:
    """The word running through the cut, or ending / starting within ``reach`` ms of it (the nearest). A negative
    reach asks for a word that runs on at least that far on BOTH sides of the cut."""
    best, distance = None, None
    for start, end, text in words or ():
        word = text.strip(" .,!?;:'\"()[]«»،؛؟۔")
        if not word or not (start - reach <= centre <= end + reach):
            continue
        away = 0 if start <= centre <= end else min(abs(start - centre), abs(end - centre))
        if distance is None or away < distance:
            best, distance = [start, end, word], away
    return best


# ----------------------------------------------------------------------------- the pass
def run(path, facts: dict, rules=None, *, cancel=None, speech=None, language: str = "auto",
        clock=time.monotonic) -> dict:
    """The Watch pass on the exported file. ``facts``: export_audit.facts_for's (its "watch" part from
    watch_facts). ``speech``: the speech model (None: speech_model() finds one; False: do not listen).
    Returns {"found": [problems], "strip": [{"cut_ms", "before", "after"}], "folder", "seconds", "budget_s",
    "checked": {...}, "notes": [...]}. Raises media_engine.RenderCancelled when cancelled."""
    import export_audit
    started = clock()
    watch = dict(facts.get("watch") or {})
    offset = int(facts.get("offset_ms", 0) or 0)
    duration = int(facts.get("duration_ms", 0) or 0)
    budget = max(MIN_BUDGET_S, BUDGET_SHARE * duration / 1000)
    sound_cuts = [int(cut) for cut in watch.get("sound_cuts") or ()]
    has_picture = str(facts.get("codec") or "h264") not in SOUND_FORMATS
    result = {"found": [], "strip": [], "folder": "", "seconds": 0.0, "budget_s": round(budget, 1),
              "checked": {"cuts": 0, "captions": 0, "frozen": 0, "sound_cuts": 0, "listened": 0, "frames": 0,
                          "decoded": 0}, "notes": []}
    found = result["found"]
    if sound_cuts:  # The sound first, with its share of the time: what it leaves goes to the picture.
        share = SOUND_SHARE if has_picture else 1.0
        _sound(path, sound_cuts, offset, result, export_audit, _Stop(cancel, started + budget * share, clock),
               speech, language)
    if has_picture:
        found += _caption_lengths(watch, rules, export_audit)
        _picture(path, watch, offset, result, export_audit, _Stop(cancel, started + budget, clock))
    found.sort(key=lambda item: (item["at_ms"] if item["at_ms"] is not None else -1, item["id"]))
    result["seconds"] = round(clock() - started, 2)
    return result


def _caption_lengths(watch, rules, export_audit) -> list[dict]:
    """Captions to read faster than the owner's reading-speed rule allows: the one caption speed rule
    (rules_engine.caption_speed - subtitles.too_fast, or the owner's own number when he set one)."""
    import rules_engine
    rule = next((rule for rule in rules or () if rule.active and rule.action.get("check") == "caption_reading_speed"),
                None)
    if rule is None:
        return []
    found = []
    for caption in watch.get("captions") or ():
        text = str(caption["text"])
        duration = caption["end"] - caption["start"]
        if duration <= 0:
            continue
        fast, cps, limit = rules_engine.caption_speed(text, duration, rule)
        if not fast:
            continue
        needed = rules_engine.caption_reading_ms(text, rule) / 1000
        found.append(export_audit.problem(
            "caption_length", f"cps:{caption['id']}", f"The caption at {_clock(caption['start'])} needs "
            f"{cps:.0f} characters a second to read (at most {limit:g}).", repair=False,
            at_ms=caption["start"], fix=f"Show it for at least {needed:.1f} s, or shorten its text."))
    return found


def _picture(path, watch, offset: int, result: dict, export_audit, stop: _Stop) -> None:
    """Frozen pictures, stray frames at cuts, caption contrast and the frame strip: one decode of the file."""
    if not (watch.get("motion") or watch.get("cuts") or watch.get("captions")):
        return
    try:
        scanned = scan_packets(path)
    except Exception as error:  # noqa: BLE001 - an unreadable file: the export audit's other checks say so
        result["notes"].append(f"The picture could not be read ({str(error)[:120]}).")
        return
    if scanned is None:
        return
    frame_ms = 1000.0 / (scanned["fps"] or 30.0)
    wants = []
    candidates = _frozen_candidates(scanned, watch, offset, frame_ms)
    for candidate in candidates:
        first = candidate["from"] - offset
        wants.append(_Want(max(0.0, first - EXTEND_MS), first + frame_ms, lambda frames, candidate=candidate:
                           candidate.__setitem__("lead", [(ms + offset, grey(frame)) for ms, frame in frames])))
        second = candidate["to"] - offset - 2 * frame_ms
        candidate["second_at"] = second + offset
        wants.append(_Want(second, second, lambda frames, candidate=candidate:
                           candidate.__setitem__("second", grey(frames[0][1]) if frames else None)))
    folder = audit_folder(path)
    cuts = [int(cut) for cut in watch.get("cuts") or ()]
    strip_cuts = set(cuts[:STRIP_MAX_CUTS])
    if strip_cuts:
        try:
            folder.mkdir(parents=True, exist_ok=True)
            for old in folder.glob("cut-*.jpg"):
                old.unlink()
            result["folder"] = str(folder)
        except OSError as error:
            result["notes"].append(f"The frame strip could not be written ({error}).")
            strip_cuts = set()
    for number, cut in enumerate(cuts, 1):
        at = cut - offset
        span = (CUT_WINDOW_FRAMES + 0.5) * frame_ms
        wants.append(_Want(at - span, at + span - frame_ms,
                           lambda frames, cut=cut, number=number: _cut_frames(
                               frames, cut, number, offset, frame_ms, folder if cut in strip_cuts else None, result,
                               export_audit)))
    for caption in watch.get("captions") or ():
        middle = (max(caption["start"], offset) + caption["end"]) / 2 - offset
        wants.append(_Want(middle, middle, lambda frames, caption=caption: _caption_contrast(
            frames, caption, result, export_audit)))
    if not wants:
        return
    keys = scanned["keys"] or None
    result["checked"]["frames"] = len(scanned["frames"])
    served = serve(path, wants, keys=keys, stop=lambda: (_raise_if_cancelled(stop), stop.out_of_time())[1],
                   counts=result["checked"])
    if served < len(wants):
        result["notes"].append(f"The Watch pass stopped after {served} of {len(wants)} looks at the picture to stay "
                               "within its time (about a quarter of the video's length).")
    for candidate in candidates:
        _confirm_frozen(candidate, result, export_audit, stop)


def _frozen_candidates(scanned, watch, offset: int, frame_ms: float) -> list[dict]:
    spans = watch.get("motion") or []
    if not spans:
        return []
    candidates = []
    for begin, end in still_runs(scanned["frames"], frame_ms):
        for span in spans:
            low, high = max(begin + offset, span[0]), min(end + offset, span[1])
            if high - low >= FROZEN_MIN_MS:
                candidates.append({"from": low, "to": high, "span": span, "lead": [], "second": None})
    candidates.sort(key=lambda item: item["from"] - item["to"])
    return sorted(candidates[:FROZEN_MAX_CANDIDATES], key=lambda item: item["from"])


def _source_moves(span, first_ms: float, second_ms: float, stop: _Stop) -> bool | None:
    """Whether the clip's own media changes between the two timeline times (None: it could not be read)."""
    start, _end, media, media_at, speed = span[:5]
    times = [media_at + (when - start) * speed for when in (first_ms, second_ms)]
    pictures = {}
    try:
        serve(media, [_Want(at, at, lambda frames, at=at: pictures.__setitem__(at, grey(frames[0][1])
                                                                                if frames else None))
                      for at in times], keys=None, stop=lambda: (_raise_if_cancelled(stop), False)[1])
    except Exception:  # noqa: BLE001 - a missing or unreadable media file: trust the timeline
        return None
    if any(pictures.get(at) is None for at in times):
        return None
    return difference(pictures[times[0]], pictures[times[1]]) > MOVES_DIFF


def _confirm_frozen(candidate, result, export_audit, stop: _Stop) -> None:
    """A still stretch from the packet sizes, confirmed: its first and last frames are the same picture (decoded),
    its start moved back to the first frame of that picture, and the clip's own media moves there."""
    lead, second = candidate.get("lead") or [], candidate.get("second")
    if not lead or second is None or lead[-1][1].shape != second.shape or difference(lead[-1][1], second) >= STILL_DIFF:
        return
    reference = lead[-1][1]
    span = candidate["span"]
    for when, picture in reversed(lead):
        if when < span[0] - 1 or difference(picture, reference) >= STILL_DIFF:
            break
        candidate["from"] = min(candidate["from"], max(span[0], when))
    if candidate["to"] - candidate["from"] < FROZEN_MIN_MS:
        return
    result["checked"]["frozen"] += 1
    moves = _source_moves(span, candidate["from"], candidate["second_at"], stop)
    if moves is False:
        return  # The media itself stands still there (a still screen, a paused recording): nothing is wrong.
    seconds = (candidate["to"] - candidate["from"]) / 1000
    result["found"].append(export_audit.problem(
        "frozen_frames", f"frozen:{int(candidate['from'])}", f"The picture stands still for {seconds:.1f} s from "
        f"{_clock(candidate['from'])} while the clip \"{span[5]}\" should move.", repair=False,
        at_ms=candidate["from"], fix="Check that the clip does not run past the end of its media and that the media "
        "plays in Cutroom; trim the clip or import the media again, then export again."))


def _cut_frames(frames, cut: int, number: int, offset: int, frame_ms: float, folder, result, export_audit) -> None:
    """The frames around one cut: the stray / flash check and the cut's two strip pictures."""
    result["checked"]["cuts"] += 1
    if len(frames) < 2:
        return
    at = cut - offset
    first_index = next((index for index, (ms, _frame) in enumerate(frames) if ms >= at - 1), len(frames) - 1)
    position = at / frame_ms
    aligned = abs(position - round(position)) * frame_ms <= 2
    if folder is not None and first_index >= 1:
        name = f"cut-{number:03d}-{_clock(cut).replace(':', 'm')}s"
        before, after = folder / f"{name}-before.jpg", folder / f"{name}-after.jpg"
        try:
            if _write_jpeg(frames[first_index - 1][1], before) and _write_jpeg(frames[first_index][1], after):
                result["strip"].append({"cut_ms": cut, "before": str(before), "after": str(after)})
        except OSError as error:
            result["notes"].append(f"A frame of the strip could not be written ({error}).")
    if any(later - earlier > 1.5 * frame_ms for (earlier, _a), (later, _b) in zip(frames, frames[1:])):
        return  # A frame is missing around the cut (a damaged file): it cannot be judged frame by frame.
    verdict = judge_cut([grey(frame) for _ms, frame in frames], first_index, aligned)
    if verdict is None:
        return
    kind, value = verdict
    if kind == "flash":
        when = frames[value][0] + offset
        result["found"].append(export_audit.problem(
            "stray_frames", f"flash:{cut}", f"A single frame flashes at the cut at {_clock(cut)} (one frame that "
            "looks like neither side of the cut).", repair=False, at_ms=int(when),
            fix="Zoom in on the timeline at that cut and delete the tiny piece of clip (shorter than two frames)."))
    else:
        result["found"].append(export_audit.problem(
            "stray_frames", f"stray:{cut}", f"{value} frame{'s' if value != 1 else ''} of the outgoing shot "
            f"show{'' if value != 1 else 's'} after the cut at {_clock(cut)}.", repair=False, at_ms=cut,
            fix=f"Trim {value} frame{'s' if value != 1 else ''} off the end of the clip before the cut, then export "
            "again."))


def _caption_contrast(frames, caption, result, export_audit) -> None:
    """The caption's text colour against the frame behind it (or its own box or outline when it has one)."""
    import numpy as np
    text = colour(caption.get("color"))
    if not frames or text is None:
        return
    result["checked"]["captions"] += 1
    rgb = text[:3]
    background = colour(caption.get("background"))
    if background is not None and background[3] >= 0.5:
        behind, own = background[:3], True
    else:
        outline = colour(caption.get("stroke_color"))
        if caption.get("shadow") and contrast_ratio(rgb, (0, 0, 0)) >= MIN_CONTRAST:
            return
        if outline is not None and float(caption.get("stroke_width") or 0) >= OUTLINE_MIN_PX \
                and contrast_ratio(rgb, outline[:3]) >= MIN_CONTRAST:
            return
        frame = frames[0][1]
        height = max(2, round(CONTRAST_WIDTH * frame.height / max(1, frame.width) / 2) * 2)
        picture = frame.reformat(width=CONTRAST_WIDTH, height=height, format="rgb24").to_ndarray()
        left, top, wide, tall = caption["box"]
        x0, y0 = max(0, int(left * CONTRAST_WIDTH)), max(0, int(top * height))
        x1, y1 = min(CONTRAST_WIDTH, int(math.ceil((left + wide) * CONTRAST_WIDTH))), \
            min(height, int(math.ceil((top + tall) * height)))
        if x1 - x0 < 2 or y1 - y0 < 2:
            return
        pixels = picture[y0:y1, x0:x1].reshape(-1, 3).astype(np.float32)
        near = np.linalg.norm(pixels - np.array(rgb, dtype=np.float32), axis=1) < COLOUR_NEAR
        if outline is not None and float(caption.get("stroke_width") or 0) > 0:
            near |= np.linalg.norm(pixels - np.array(outline[:3], dtype=np.float32), axis=1) < COLOUR_NEAR
        rest = pixels[~near]
        # Nearly every pixel looks like the text: the frame behind it has the text's own colour.
        behind = tuple(np.median(rest if len(rest) >= 0.15 * len(pixels) else pixels, axis=0).tolist())
        own = False
    ratio = contrast_ratio(rgb, behind)
    if ratio >= MIN_CONTRAST:
        return
    dark_behind = luminance(behind) < 0.4
    where = "its box" if own else "the picture behind it"
    result["found"].append(export_audit.problem(
        "caption_contrast", f"contrast:{caption['id']}", f"The caption at {_clock(caption['start'])} is hard to read: "
        f"its text stands out from {where} by only {ratio:.1f} to 1 (at least {MIN_CONTRAST:g} to 1 is needed).",
        repair=False, at_ms=caption["start"],
        fix=(f"Use a {'light' if dark_behind else 'dark'} text colour, or give the caption an outline or a "
             "background box.")))


def _sound(path, cuts, offset: int, result, export_audit, stop: _Stop, speech, language: str) -> None:
    """Clipped words: the sound at each cut (one read of the file), then Whisper where it is loud at the cut."""
    from media_engine import RenderCancelled
    centres = {cut: cut - offset for cut in cuts}
    try:
        windows = sound_windows(path, centres.values(), stop)
    except RenderCancelled:
        raise
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        result["notes"].append(f"The sound at the cuts could not be read ({error}).")
        return
    if not windows:
        return
    verdicts = {}
    for cut, centre in centres.items():
        if centre in windows:
            verdicts[cut] = judge_sound(windows[centre])
            result["checked"]["sound_cuts"] += 1
    suspects = sorted(cut for cut, verdict in verdicts.items() if verdict["suspect"])
    # Whisper hears first the cuts the level cannot judge alone (sound on both sides, no abrupt stop or start).
    first = sorted(suspects, key=lambda cut: (verdicts[cut]["hard_stop"] or verdicts[cut]["hard_start"], cut))
    heard = _listen_in_batches(first, centres, windows, speech, language, stop, result) if suspects else {}
    for cut in suspects:
        verdict = verdicts[cut]
        abrupt = verdict["hard_stop"] or verdict["hard_start"]
        fix = (f"Move the cut at {_clock(cut)} into the pause before or after the word (the Transcript shows the "
               "pauses), then export again.")
        if cut in heard:
            # An abrupt stop or start: the word near the cut is the one cut. Sound running on through the cut: only
            # a word that itself runs across the cut (a tight cut between two words is not a cut word).
            word = word_at_cut(heard[cut], reach=WORD_REACH_MS if abrupt else -WORD_INSIDE_MS)
            if word is not None:
                how = ("stops in the middle of it" if verdict["hard_stop"] else
                       "starts in the middle of it" if verdict["hard_start"] else "runs on through the cut")
                result["found"].append(export_audit.problem(
                    "clipped_words", f"clipped:{cut}", f"The word \"{word[2]}\" is cut at {_clock(cut)}: the sound "
                    f"{how}.", repair=False, at_ms=cut, fix=fix))
                continue
        if abrupt:
            way = "stops" if verdict["hard_stop"] else "starts"
            result["found"].append(export_audit.problem(
                "clipped_words", f"clipped:{cut}", f"The sound {way} at full strength at the cut at {_clock(cut)}: a "
                "word may be cut in half there.", repair=False, at_ms=cut, fix=fix))


def _listen_in_batches(suspects, centres, windows, speech, language, stop: _Stop, result) -> dict:
    """{cut: Whisper's words of its window} for the cuts where the sound is loud, in batches of BATCH_CHUNKS
    pieces, so what was heard before the time ran out is kept; a batch starts only when it fits the time left."""
    from media_engine import RenderCancelled
    model = speech_model(speech)
    if model is None:
        return {}
    import transcription
    if not transcription.has_whisper_filter():
        result["notes"].append("This FFmpeg has no Whisper filter; the sound levels alone were used.")
        return {}
    heard = {}
    size = BATCH_CHUNKS * SLOTS_PER_CHUNK
    for first in range(0, len(suspects), size):
        batch = suspects[first:first + size]
        if stop.deadline - stop.clock() < MODEL_LOAD_S + CHUNK_COST_S * -(-len(batch) // SLOTS_PER_CHUNK):
            break
        try:
            words = listen({centres[cut]: windows[centres[cut]] for cut in batch}, model, stop, language=language)
        except RenderCancelled:
            _raise_if_cancelled(stop)
            break  # Out of the time: what was heard so far stands.
        except Exception as error:  # noqa: BLE001 - Whisper failing leaves the level check
            result["notes"].append(f"Whisper could not listen ({str(error)[:160]}).")
            break
        heard.update({cut: words[centres[cut]] for cut in batch if centres[cut] in words})
    result["checked"]["listened"] = len(heard)
    if len(heard) < len(suspects):
        result["notes"].append(f"Whisper listened to {len(heard)} of the {len(suspects)} cuts where the sound is loud "
                               "at the cut, to stay within the pass's time; the others were judged by the sound "
                               "level alone.")
    return heard


__all__ = ["AUDIT_SUFFIX", "BUDGET_SHARE", "MIN_CONTRAST", "audit_folder", "colour", "contrast_ratio", "judge_cut",
           "judge_sound", "listen", "luminance", "run", "scan_packets", "serve", "sound_windows", "speech_model",
           "still_runs", "watch_facts", "word_at_cut"]
