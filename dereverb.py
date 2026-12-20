"""Reduce echo (de-reverb): WPE on a clip's sound, rendered to a new WAV next to the media (render-and-replace).

Phase E wave 3 batch Q (the combined report's rank 24; docs/research/deep-2026-11-13/05-engine-audio-video.md
sections 2.11 and 2.12, read 14 November 2026). Bayans recorded in mosques have hard, echoing halls and far
microphones; the Bayan profile (audio_cleanup) only lowers the echo between words a little with FFmpeg filters.
WPE (weighted prediction error, Nakatani / Yoshioka; the method of the MIT-licensed nara_wpe,
https://github.com/fgnt/nara_wpe) removes the late reverb itself: in every frequency band of the sound's STFT it
predicts the reverb of each moment from the sound a few frames earlier (a prediction delay, so the direct sound and
the early echoes that help speech are left alone) and subtracts the prediction. The filter is found by weighted
least squares, weighted by the de-reverbed sound's own power, a few times over (iterations). No model, no download,
CPU only, NumPy. nara_wpe is not in .venv and was not installed: this is Cutroom's own NumPy code of the same
published method (offline WPE, one channel at a time).

Memory-safe for an hour-long Bayan: FFmpeg decodes the clip's source range to 48 kHz floats through a pipe, and the
sound is processed in SEGMENT_S pieces, each with LEAD_S of the sound before it (the prediction's history) and a
CROSSFADE_S blend into the next piece; the WAV is written as it goes. Progress and cancel between pieces. The new
WAV has exactly as many samples as the clip's source range (duration_ms x 48): the timing never changes.

The recitation rule: de-reverb changes the sound only, never the timing, but the reverb of a recitation is often
wanted (owner question 36: keep the room's sound). A clip holding a protected range (recitation, quotations) or the
Recitation sound profile is refused unless the owner ticks the explicit choice (``recitation_choice``). The owner's
answer R36 (14 November 2026): Reduce Echo may be OFFERED on recitation (the Sound panel's offer: a preview to hear,
then his click; audio_cleanup.echo_preview), never applied by itself - the command refuses a recitation from any
source but the owner's own (OWNER_SOURCES), whatever ``recitation_choice`` says.

The Editor command audio.dereverb (dereverb_clip_sound, attached to project.Editor) switches the clip's sound to the
new WAV in one undo: an audio clip plays the WAV from 0; a video clip's own sound goes off and a new audio clip
plays the WAV under it (as Unlink does). The original media stays in the bin.

The echo measure (measure_echo / echo_of_samples; the owner's decision 48, 14 November 2026, question 144): how
long the room keeps ringing after the voice stops, read from the sound itself (no model). The level of the sound in
short frames shows each place where the voice stops and the sound dies away; the slope of each such fall (dB per
second, a straight line fitted from 5 dB to 35 dB under its start) gives the time the room would take to fall 60 dB
(the RT60 of acoustics). The voice itself can never stop faster than the room lets it, so the faster falls show the
room: the lower quarter of the falls is the answer. STRONG_ECHO_S or longer is a strong echo (a big stone hall); the
window then offers Reduce Echo after an import.
"""

from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import subprocess
import threading
import time
import uuid
import wave

import media_engine as engine
import proc_guard

RATE = 48000
N_FFT = 1536                # 32 ms at 48 kHz, 8 ms hop: nara_wpe's 512 / 128 at 16 kHz in time.
HOP = 384
DELAY_FRAMES = 3            # The prediction delay: the first 24 ms after a sound (direct + early echoes) stay.
# Strength: (prediction taps, iterations). More taps reach further back into the reverb; more iterations refine
# the weights. Light suits a slightly echoing room, Strong a large stone hall.
STRENGTHS = {"light": (6, 2), "medium": (10, 3), "strong": (16, 3)}
STRENGTH_LINES = {
    "light": "Light: a little echo taken out. The quickest.",
    "medium": "Medium: most rooms and mosque halls.",
    "strong": "Strong: a very echoing hall. Slower; listen for a dry, thin voice.",
}
SEGMENT_S = 8.0             # The sound is processed in pieces this long...
LEAD_S = 1.0                # ... each with this much of the sound before it (the prediction's history)...
CROSSFADE_S = 0.1           # ... and blended into the next piece over this.
FREQ_BLOCK = 128            # Frequency bands solved together (bounds the memory of the prediction matrices).
POWER_FLOOR = 1e-10
# The weights' power: averaged over POWER_CONTEXT frames on each side (nara_wpe's psd_context) and never under
# POWER_FLOOR_SHARE of the band's mean power. Without the share, the near-silent frames (noise only, or where a tone
# and its echo cancel) got weights a billion times larger and the prediction learnt nothing: measured on a 60 ms
# echo train, the tail dropped 1 dB with an absolute floor only and 45 dB with this one.
POWER_CONTEXT = 1
POWER_FLOOR_SHARE = 1e-3
LOADING = 1e-6              # Diagonal loading of the correlation matrices (silence makes them singular).
EXPLANATION = ("Takes the room's echo out of a voice (WPE, no model): for a Bayan in an echoing mosque hall. It makes "
               "a new sound file next to the media; the original stays, and one undo switches back. The timing does "
               "not change.")
RECITATION_REFUSED = ("This clip holds Quran recitation (a protected range or the Recitation profile). Its echo is "
                      "kept unless you choose otherwise: tick \"De-reverb the recitation too (my choice)\".")
RECITATION_CHOICE = "De-reverb the recitation too (my choice)"
# The owner's answer R36 (14 November 2026): Reduce Echo may be OFFERED on recitation, never applied by itself. Only
# the owner's own click (the Sound panel, a menu: command source "ui"; a direct call) may de-reverb a recitation;
# Auto Edit, Complete Edit, rules, quick commands, agents (MCP) and command-line plans are refused, even with
# recitation_choice (as quran_captions.OWNER_SOURCES).
OWNER_SOURCES = ("", "direct", "ui")
RECITATION_OWNER_ONLY = ("Reduce Echo on Quran recitation is only your own choice: Cutroom never does it by itself. "
                         "The Sound panel offers it on the clip: listen first, then choose.")
_SPEED: dict[str, float] = {}  # Measured seconds of work per minute of mono sound, per strength (this process).
_SPEED_LOCK = threading.Lock()

# The echo measure (see the module's text). Usual rooms ring for 0.3-0.8 s; a large mosque hall 1.5-3 s.
STRONG_ECHO_S = 1.0         # This long or longer (RT60, seconds) is a strong echo: Reduce Echo is offered.
ECHO_RATE = 16000           # The sound is read at this rate for the measure (enough for a voice's level).
ECHO_MEASURE_S = 90.0       # At most this much of the sound is read.
ECHO_FRAME_S = 0.02         # The level in 20 ms frames, every 10 ms...
ECHO_HOP_S = 0.01
ECHO_SMOOTH = 5             # ... averaged over 5 frames.
ECHO_FIT_DB = (5.0, 35.0)   # Each fall is fitted from 5 dB to 35 dB under its start ...
ECHO_FIT_MIN_DB = 10.0      # ... over at least 10 dB ...
ECHO_FIT_MIN_POINTS = 3     # ... and 3 frames.
ECHO_RISE_DB = 3.0          # A fall ends where the level rises more than this over its lowest point (the next word).
ECHO_VOICE_DB = 15.0        # A fall starts at the voice's level: within this of the loud frames (the 90th %).
ECHO_MIN_FALLS = 6          # Fewer falls than this measure nothing (a short or a very busy sound).
ECHO_MIN_RANGE_DB = 15.0    # A sound without 15 dB between its loud and quietest parts (music, noise) is not
ECHO_FLOOR_DB = 3.0         # measured; a fall is followed down to 3 dB over the quietest frames (the 1st %).


def _np():
    import numpy
    return numpy


# ----- the method ----------------------------------------------------------------------------------------------------
def _window():
    np = _np()
    return (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(N_FFT) / N_FFT)).astype(np.float64)  # Periodic Hann.


def stft(samples):
    """(bands, frames) complex spectrum of a 1-D float signal; the signal is padded by N_FFT on both sides so every
    sample is covered by the same number of frames (istft gives exactly ``len(samples)`` back)."""
    np = _np()
    samples = np.asarray(samples, dtype=np.float64)
    padded = np.concatenate([np.zeros(N_FFT), samples, np.zeros(N_FFT + (-len(samples)) % HOP)])
    frames = np.lib.stride_tricks.sliding_window_view(padded, N_FFT)[::HOP]
    return np.fft.rfft(frames * _window(), axis=1).T.astype(np.complex64)


def istft(spectrum, length: int):
    """The signal of ``spectrum`` (from stft), ``length`` samples long (weighted overlap-add)."""
    np = _np()
    frames = np.fft.irfft(np.asarray(spectrum).T, n=N_FFT, axis=1) * _window()
    count = frames.shape[0]
    total = (count - 1) * HOP + N_FFT
    out = np.zeros(total)
    weight = np.zeros(total)
    square = _window() ** 2
    for index in range(count):  # A few thousand frames per piece: cheap next to the prediction.
        start = index * HOP
        out[start:start + N_FFT] += frames[index]
        weight[start:start + N_FFT] += square
    out /= np.maximum(weight, 1e-8)
    return out[N_FFT:N_FFT + length]


def _smoothed(power):
    """Each band's power averaged over POWER_CONTEXT frames on each side (the edge frames repeated)."""
    np = _np()
    if not POWER_CONTEXT:
        return power
    width = 2 * POWER_CONTEXT + 1
    padded = np.pad(power, ((0, 0), (POWER_CONTEXT, POWER_CONTEXT)), mode="edge")
    running = np.concatenate([np.zeros((power.shape[0], 1)), np.cumsum(padded, axis=1)], axis=1)
    return (running[:, width:] - running[:, :-width]) / width


def wpe_spectrum(spectrum, taps: int = 10, delay: int = DELAY_FRAMES, iterations: int = 3):
    """WPE on one channel's spectrum (bands, frames): each band's late reverb, predicted from the frames ``delay``
    to ``delay + taps - 1`` before, is subtracted; the prediction filter is the weighted least-squares solution,
    weighted by the inverse power of the de-reverbed estimate, ``iterations`` times."""
    np = _np()
    observed = np.asarray(spectrum, dtype=np.complex64)
    bands, frames = observed.shape
    result = np.empty_like(observed)
    for first in range(0, bands, FREQ_BLOCK):
        y = observed[first:first + FREQ_BLOCK]                       # (b, t)
        past = np.zeros((y.shape[0], frames, taps), dtype=np.complex64)  # (b, t, k): y[t - delay - k]
        for tap in range(taps):
            shift = delay + tap
            if shift < frames:
                past[:, shift:, tap] = y[:, :frames - shift]
        estimate = y
        for _round in range(iterations):
            power = _smoothed(estimate.real.astype(np.float64) ** 2 + estimate.imag.astype(np.float64) ** 2)
            power = np.maximum(power, POWER_FLOOR_SHARE * power.mean(axis=1, keepdims=True) + POWER_FLOOR
                               ).astype(np.float32)
            weighted = past / power[:, :, None]                       # (b, t, k)
            weighted_t = weighted.transpose(0, 2, 1)                  # (b, k, t)
            correlation = weighted_t @ past.conj()                    # (b, k, k)
            cross = weighted_t @ y.conj()[:, :, None]                 # (b, k, 1)
            scale = np.trace(correlation, axis1=1, axis2=2).real / taps
            correlation += (LOADING * scale + 1e-20)[:, None, None] * np.eye(taps, dtype=np.complex64)
            try:
                filters = np.linalg.solve(correlation, cross)         # (b, k, 1)
            except np.linalg.LinAlgError:  # A band of pure silence: the least-squares answer (zero) instead.
                filters = np.linalg.pinv(correlation) @ cross
            estimate = y - (past @ filters.conj())[:, :, 0]
        result[first:first + FREQ_BLOCK] = estimate
    return result


def dereverb_block(samples, strength: str = "medium"):
    """One piece of sound, (n,) or (n, channels) floats, de-reverbed with WPE: the same shape back. Channels that
    are the same (a mono recording in stereo) are worked out once."""
    np = _np()
    taps, iterations = STRENGTHS[strength]
    data = np.asarray(samples, dtype=np.float64)
    flat = data.ndim == 1
    if flat:
        data = data[:, None]
    out = np.empty_like(data)
    done = {}
    for channel in range(data.shape[1]):
        column = data[:, channel]
        same = next((index for index in done if np.array_equal(data[:, index], column)), None)
        if same is not None:
            out[:, channel] = out[:, same]
            continue
        if not np.any(column):
            out[:, channel] = 0.0
        else:
            out[:, channel] = istft(wpe_spectrum(stft(column), taps, DELAY_FRAMES, iterations), len(column))
        done[channel] = True
    return out[:, 0] if flat else out


def process_stream(read, write, total: int, channels: int, strength: str = "medium", *, segment_s: float = SEGMENT_S,
                   cancel_event=None, progress=None) -> int:
    """De-reverb ``total`` samples of ``channels`` channels piece by piece: ``read(n)`` gives up to n more samples as
    a (m, channels) float array (empty at the end; missing samples count as silence), ``write(block)`` takes the
    result in order. Each piece of ``segment_s`` is worked out with LEAD_S of the sound before it and blended into
    the next over CROSSFADE_S, so memory stays bounded by one piece. Returns the samples written: always ``total``."""
    np = _np()
    if strength not in STRENGTHS:
        raise ValueError("The strength is light, medium or strong.")
    piece = max(HOP * 8, int(round(segment_s * RATE)))
    lead, fade = int(LEAD_S * RATE), int(CROSSFADE_S * RATE)
    buffer = np.zeros((0, channels))
    buffer_start, ended, written = 0, False, 0
    tail = None
    start = 0
    while start < total:
        engine._check_cancel(cancel_event)
        end = min(total, start + piece)
        need = min(total, end + fade)
        while buffer_start + len(buffer) < need and not ended:
            block = read(need - buffer_start - len(buffer))
            if block is None or not len(block):
                ended = True
                break
            buffer = np.concatenate([buffer, np.asarray(block, dtype=np.float64).reshape(-1, channels)])
        if buffer_start + len(buffer) < need:
            buffer = np.concatenate([buffer, np.zeros((need - buffer_start - len(buffer), channels))])
        first = max(0, start - lead, buffer_start)
        result = dereverb_block(buffer[first - buffer_start:need - buffer_start], strength)[start - first:]
        if tail is not None:
            count = min(len(tail), len(result))
            ramp = ((np.arange(count) + 0.5) / count)[:, None]
            result[:count] = tail[:count] * (1 - ramp) + result[:count] * ramp
        write(result[:end - start])
        written += end - start
        tail = result[end - start:]
        start = end
        drop = max(0, start - lead - buffer_start)
        buffer, buffer_start = buffer[drop:], buffer_start + drop
        if progress is not None:
            progress(min(99, round(100 * start / max(1, total))))
    return written


def dereverb_samples(samples, strength: str = "medium", *, segment_s: float = SEGMENT_S, cancel_event=None,
                     progress=None):
    """A whole (n,) or (n, channels) float array de-reverbed in pieces (process_stream): the same shape back."""
    np = _np()
    data = np.asarray(samples, dtype=np.float64)
    flat = data.ndim == 1
    data2 = data[:, None] if flat else data
    position = [0]
    pieces = []

    def read(count):
        block = data2[position[0]:position[0] + count]
        position[0] += len(block)
        return block
    process_stream(read, pieces.append, len(data2), data2.shape[1], strength, segment_s=segment_s,
                   cancel_event=cancel_event, progress=progress)
    out = np.concatenate(pieces) if pieces else np.zeros((0, data2.shape[1]))
    return out[:, 0] if flat else out


def seconds_per_minute(strength: str = "medium") -> float:
    """The work for one minute of (mono) sound at ``strength`` on this PC, in seconds: measured once per process on
    3 s of noise (a stereo recording whose two sides differ takes twice as long)."""
    np = _np()
    with _SPEED_LOCK:
        if strength not in _SPEED:
            noise = np.random.default_rng(7).standard_normal(3 * RATE) * 0.05
            began = time.perf_counter()
            dereverb_block(noise, strength)
            _SPEED[strength] = round((time.perf_counter() - began) / 3 * 60, 1)
        return _SPEED[strength]


def speed_line(strength: str = "medium") -> str:
    """One plain sentence with the measured time per minute of sound on this PC."""
    seconds = seconds_per_minute(strength)
    return (f"On this PC it takes about {seconds:.0f} s per minute of sound ({strength}); an hour-long Bayan about "
            f"{seconds:.0f} minutes.")


# ----- the echo measure ----------------------------------------------------------------------------------------------
def echo_of_samples(samples, rate: int = ECHO_RATE) -> dict:
    """How strong the echo of a (mono) sound is: {"rt60": seconds or None, "falls": how many falls were measured,
    "strong": rt60 >= STRONG_ECHO_S}. None when the sound gives fewer than ECHO_MIN_FALLS falls or has no quiet
    parts (see the module's text)."""
    np = _np()
    data = np.asarray(samples, dtype=np.float64).reshape(-1)
    frame, hop = max(1, int(ECHO_FRAME_S * rate)), max(1, int(ECHO_HOP_S * rate))
    nothing = {"rt60": None, "falls": 0, "strong": False}
    if len(data) < frame * 20:
        return nothing
    squares = np.concatenate([[0.0], np.cumsum(data * data)])
    starts = np.arange(0, len(data) - frame + 1, hop)
    power = (squares[starts + frame] - squares[starts]) / frame
    level = 10 * np.log10(power + 1e-12)
    if ECHO_SMOOTH > 1:
        level = np.convolve(level, np.ones(ECHO_SMOOTH) / ECHO_SMOOTH, mode="same")
    loud, quiet = np.percentile(level, 90), np.percentile(level, 1)
    if loud - quiet < ECHO_MIN_RANGE_DB:
        return nothing
    floor = quiet + ECHO_FLOOR_DB
    seconds_per_frame = hop / rate
    falls = []
    count, index = len(level), 1
    while index < count - 1:
        if not (level[index] >= loud - ECHO_VOICE_DB and level[index] >= level[index - 1]
                and level[index + 1] < level[index]):
            index += 1
            continue
        end, lowest = index, level[index]
        while end + 1 < count and level[end + 1] < lowest + ECHO_RISE_DB and lowest > floor:
            end += 1
            lowest = min(lowest, level[end])
        top = level[index]
        part = np.arange(index, end + 1)
        values = level[part]
        chosen = (values <= top - ECHO_FIT_DB[0]) & (values >= max(top - ECHO_FIT_DB[1], floor))
        if chosen.sum() >= ECHO_FIT_MIN_POINTS and np.ptp(values[chosen]) >= ECHO_FIT_MIN_DB:
            slope = np.polyfit(part[chosen] * seconds_per_frame, values[chosen], 1)[0]
            if slope < 0:
                falls.append(60.0 / -slope)
        index = end + 1
    if len(falls) < ECHO_MIN_FALLS:
        return {"rt60": None, "falls": len(falls), "strong": False}
    rt60 = round(float(np.percentile(falls, 25)), 2)
    return {"rt60": rt60, "falls": len(falls), "strong": rt60 >= STRONG_ECHO_S}


def measure_echo(path, *, start_ms: int = 0, seconds: float = ECHO_MEASURE_S, cancel_event=None) -> dict:
    """echo_of_samples of a media file's sound: at most ``seconds`` from ``start_ms``, read by FFmpeg as mono
    ECHO_RATE floats. Blocking (run in a worker); a file without sound measures nothing."""
    np = _np()
    engine._check_cancel(cancel_event)
    ffmpeg, _ffprobe = engine.discover_tools()
    command = [ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-ss", engine._seconds(max(0, int(start_ms))),
               "-t", f"{max(1.0, float(seconds)):.3f}", "-i", str(path), "-map", "0:a:0?", "-vn", "-ac", "1",
               "-ar", str(ECHO_RATE), "-f", "f32le", "-"]
    try:
        result = proc_guard.run(command, capture_output=True, timeout=300, **engine._process_options())
    except (OSError, subprocess.SubprocessError) as error:
        raise engine.MediaError(f"FFmpeg could not read the sound of {Path(path).name}: {error}") from error
    engine._check_cancel(cancel_event)
    if result.returncode != 0:
        raise engine.MediaError(f"FFmpeg could not read the sound of {Path(path).name}.")
    usable = len(result.stdout) // 4 * 4
    return echo_of_samples(np.frombuffer(result.stdout[:usable], dtype="<f4"), ECHO_RATE)


# ----- a clip --------------------------------------------------------------------------------------------------------
def is_recitation(project, clip) -> bool:
    """Whether the clip holds protected recitation: part of a protected source range (recitation, quotations) or
    the Recitation sound profile."""
    source = project.source(clip.source_id)
    ranges = getattr(source, "protected_ranges", None) or ()
    if any(start < clip.out_ms and end > clip.in_ms for start, end in ranges):
        return True
    return int((getattr(clip, "audio_processing", None) or {}).get("profile", 0) or 0) == 1


def _check_clip(project, clip, recitation_choice: bool) -> None:
    source = project.source(clip.source_id)
    if (clip.is_group or not source.has_audio or source.media_type not in ("Video", "Audio")
            or getattr(source, "is_composition", False)):
        raise ValueError("Select a video or audio clip with sound to reduce its echo.")
    if not clip.sound:
        raise ValueError("This clip's sound is separated: select its sound clip on the audio track.")
    if is_recitation(project, clip) and not recitation_choice:
        raise ValueError(RECITATION_REFUSED)


def _channels(path) -> int:
    """1 for a mono recording, else 2 (Cutroom mixes in stereo)."""
    try:
        _ffmpeg, ffprobe = engine.discover_tools()
        result = proc_guard.run([ffprobe, "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=channels",
                                 "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=60,
                                **engine._process_options())
        return 1 if result.stdout.strip().split(",")[0] == "1" else 2
    except (OSError, ValueError, subprocess.SubprocessError, engine.MediaError):
        return 2


def _writable_folder(folder: Path) -> bool:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / f".cutroom-write-{uuid.uuid4().hex}"
        probe.write_bytes(b"")
        probe.unlink()
        return True
    except OSError:
        return False


def dereverb_clip_media(project, clip_id: str, folder=None, *, strength: str = "medium",
                        recitation_choice: bool = False, fallback_folder=None, segment_s: float = SEGMENT_S,
                        cancel_event=None, progress=None) -> Path:
    """Render the de-reverbed sound of a clip's source range to a new WAV (48 kHz, 16-bit, mono or stereo as the
    media) in ``folder`` - by default next to the media, else ``fallback_folder`` when that folder cannot be written.
    Exactly as many samples as the range. Blocking (run in a worker); a cancel removes the part written and raises
    RenderCancelled."""
    np = _np()
    clip = project.clip(clip_id)
    _check_clip(project, clip, recitation_choice)
    if strength not in STRENGTHS:
        raise ValueError("The strength is light, medium or strong.")
    source = project.source(clip.source_id)
    if not source.path or not Path(source.path).is_file():
        raise ValueError(f"The media file of {source.name} is missing. Relink it first.")
    span_ms = max(1, clip.out_ms - clip.in_ms)
    total = span_ms * RATE // 1000
    target = Path(folder) if folder else Path(source.path).parent
    if not _writable_folder(target):
        if fallback_folder is None or not _writable_folder(Path(fallback_folder)):
            raise ValueError(f"Cutroom cannot write next to the media ({target}). Copy it to a folder you can "
                             "write to.")
        target = Path(fallback_folder)
    stem = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in Path(source.path).stem)[:60] or "sound"
    final = target / f"{stem} de-reverb {strength} {uuid.uuid4().hex[:8]}.wav"
    part = target / f".{final.name}.part"
    channels = _channels(source.path)
    ffmpeg, _ffprobe = engine.discover_tools()
    command = [ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-ss", engine._seconds(clip.in_ms),
               "-t", f"{span_ms / 1000 + 1:.3f}", "-i", str(source.path), "-map", "0:a:0", "-vn",
               "-af", f"aresample={RATE},apad=whole_len={total},atrim=end_sample={total}",
               "-ac", str(channels), "-ar", str(RATE), "-f", "f32le", "-"]
    process = proc_guard.popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               **engine._process_options())
    carry = [b""]

    def read(count):
        wanted = count * channels * 4
        data = carry[0]
        while len(data) < wanted:
            chunk = process.stdout.read(min(wanted - len(data), 1 << 20))
            if not chunk:
                break
            data += chunk
        usable = len(data) // (channels * 4) * channels * 4
        carry[0] = data[usable:]
        return np.frombuffer(data[:usable], dtype="<f4").reshape(-1, channels)

    try:
        with wave.open(str(part), "wb") as output:
            output.setnchannels(channels)
            output.setsampwidth(2)
            output.setframerate(RATE)

            def write(block):
                pcm = np.clip(np.round(np.asarray(block) * 32767.0), -32768, 32767).astype("<i2")
                output.writeframes(pcm.tobytes())
            process_stream(read, write, total, channels, strength, segment_s=segment_s, cancel_event=cancel_event,
                           progress=progress)
        engine._check_cancel(cancel_event)
        if process.wait(timeout=120) != 0:
            raise engine.MediaError(f"FFmpeg could not read the sound of {source.name}.")
        os.replace(part, final)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=30)
        if process.stdout:
            process.stdout.close()
    if progress is not None:
        progress(100)
    return final


# ----- the Editor command (attached to project.Editor) ----------------------------------------------------------------
def dereverb_clip_sound(self, clip_id: str, new_source, recitation_choice: bool = False) -> str:
    """Switch a clip's sound to its de-reverbed WAV (dereverb_clip_media), in one undo: an audio clip plays the WAV
    from 0 (same start, length, speed, level, fades, cleanup and volume keys); a video clip's own sound goes off and
    a new audio clip on a free audio track plays the WAV under it. The original media stays in the bin. A clip
    holding protected recitation is refused unless ``recitation_choice`` (the owner's explicit choice). Returns the
    id of the clip that now plays the sound."""
    from project import Clip, Track, new_id

    def change(project) -> str:
        clip = project.clip(clip_id)
        self._unlocked(project, clip.track_id, clip)
        if is_recitation(project, clip) and (getattr(self, "_command_source", "") or "") not in OWNER_SOURCES:
            raise ValueError(RECITATION_OWNER_ONLY)  # R36: never by itself, whatever recitation_choice says.
        _check_clip(project, clip, recitation_choice)
        span = clip.out_ms - clip.in_ms
        if not getattr(new_source, "has_audio", False) or new_source.media_type != "Audio":
            raise ValueError("The de-reverbed media must be a sound file.")
        if new_source.duration_ms + 50 < span:
            raise ValueError("The de-reverbed sound is shorter than the clip.")
        source = deepcopy(new_source)
        if any(item.id == source.id for item in project.sources):
            source.id = new_id()
        project.sources.append(source)
        if project.track(clip.track_id).kind == "Audio":
            clip.source_id = source.id
            clip.in_ms = 0
            return clip.id
        target = next((track for track in project.tracks if track.kind == "Audio" and not track.locked
                       and not any(other.track_id == track.id and other.start_ms < clip.end_ms
                                   and other.end_ms > clip.start_ms for other in project.clips)), None)
        if target is None:
            target = Track(new_id(), f"A{1 + sum(track.kind == 'Audio' for track in project.tracks)}", "Audio")
            project.tracks.append(target)
        sound = Clip(new_id(), source.id, target.id, clip.start_ms, 0, clip.duration_ms,
                     audio_gain_db=clip.audio_gain_db, audio_fade_in_ms=clip.audio_fade_in_ms,
                     audio_fade_out_ms=clip.audio_fade_out_ms, speed=clip.speed,
                     audio_processing=deepcopy(clip.audio_processing), effect_offset_ms=clip.effect_offset_ms,
                     volume_keys=deepcopy(clip.volume_keys))
        clip.sound = False
        project.clips.append(sound)
        return sound.id
    return self._change(change)


METHODS = {"dereverb_clip_sound": dereverb_clip_sound}


def attach(editor_class) -> None:
    """Give the Editor the audio.dereverb command method (command_catalog.specs calls this and wraps it)."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


def _attach_at_import() -> None:
    from project import Editor
    attach(Editor)


_attach_at_import()
