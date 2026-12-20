"""The speech map: ONE cached speech / non-speech map per recording (plan version 2, section 6.3 and the new
module "Speech map").

Find Pauses, the Auto Edit planner and Clean Up Speech all ask the same question - where does somebody speak? -
and used to answer it with a fixed loudness test (FFmpeg silencedetect at -35 dB). That test calls a fan or a crowd
"speech", calls a soft voice "silence", and counts music as speech. The map answers it once per recording:

    get_map(path)            the recording's map, made once and cached (None when it cannot be made)
    SpeechMap.pauses(...)    the stretches with no voice in a range, each with a plain-English "why"
    SpeechMap.speech_runs()  the stretches with a voice in a range
    SpeechMap.loudness()     the loudness of the speech only and of everything (audio_meter.speech_only_loudness)

How a 20 ms frame is judged (model-free, offline, no new dependency - numpy and FFmpeg are already used):
- the level (dBFS) of the frame and the energy in the speech band (250 Hz - 4 kHz);
- the background (noise floor): the level of the quietest tenth of the recording, measured, never fixed;
- "voiced": the speech band is above the floor and the sound is harmonic (a pitch between 80 and 400 Hz shows as
  a peak in the whitened spectrum's autocorrelation), which a fan, a crowd's hiss or a room do not have;
- "steady": the strongest bands do not change for about a second, which a held music note or a hum does and
  speech never does (syllables change four or five times a second). Steady harmonic sound is music, not speech;
- short gaps between syllables are closed, and unvoiced sounds (s, sh, f: many zero crossings) at the edge of a
  voiced run join it.
Each frame gets one class: QUIET (the background), NOISE (louder than the background, no voice), MUSIC (steady
tones) or SPEECH, and its level. A neural detector (Silero) is not used: it needs ONNX Runtime, which this PC does not
have, and the whisper filter runs Silero only inside a full transcription. Nothing is downloaded.

The map is keyed by the file's path, size and modification time and stored under CACHE_DIR (the window sets it to
<data>/cache/speech; tests set a temporary folder or leave it None, which keeps maps in memory only). When the
map cannot be made (no sound, FFmpeg fails, numpy missing) get_map returns None and the callers use the old fixed
-35 dB silence test.
"""

from __future__ import annotations

import base64
from collections import OrderedDict
import hashlib
import json
import os
from pathlib import Path
import subprocess
import threading
import time
import uuid
import zlib

import media_engine as engine
import proc_guard

MAP_VERSION = 1
RATE = 16000                  # The sound is analysed as 16 kHz mono.
FRAME_MS = 20                 # One verdict per 20 ms.
HOP = RATE * FRAME_MS // 1000
WINDOW = 1024                 # Each frame is looked at through 64 ms of sound around it (a low voice's pitch fits).
SPEECH_BAND_HZ = (250, 4000)  # Where the energy of speech is.
PITCH_BAND_HZ = (90, 3000)    # Where harmonics are looked for.
PITCH_LAGS = (RATE // 400, RATE // 80)  # A voice's pitch: 80 - 400 Hz.
FLUX_BANDS = 16               # The spectrum in 16 bands, compared with 100 ms earlier for "steady".
FLUX_LAG_FRAMES = 5

DIGITAL_SILENCE_DB = -95.0    # As transcription.DIGITAL_SILENCE_DB: quieter than this is digital silence.
FLOOR_PERCENTILE = 10         # The background is the level of the quietest tenth of the frames.
ACTIVE_ABOVE_FLOOR_DB = 5.0   # A frame's speech band this far above the background has something in it.
VOICED_ABOVE_FLOOR_DB = 2.0   # ... or this far when it is harmonic (a soft voice over a fan).
HARMONIC_MIN = 0.42           # A pitch peak at least this strong: a voice (or a held note).
STEADY_FLUX_DB = 1.5          # The strong bands changing less than this in 100 ms for about a second: a held note.
STEADY_SPAN_FRAMES = 50       # About one second (the frames with sound in it)...
STEADY_NEAR_FRAMES = 10       # ... and the 200 ms around the frame itself, so speech next to music stays speech.
STEADY_MIN_FRAMES = 10        # At least 200 ms of sound is needed to call it steady.
CLOSE_GAP_FRAMES = 10         # Gaps of up to 200 ms between voiced frames are one stretch of speech.
EDGE_FRAMES = 5               # Up to 100 ms of unvoiced sound (s, sh, f) at the edge of speech joins it.
FRICATIVE_ZCR = 0.25          # Zero crossings per sample above this: a hiss-like consonant.
MIN_RUN_FRAMES = 4            # A voiced blip under 80 ms is not speech.
BRIDGE_FRAMES = 30            # Up to 600 ms of sound between two voiced runs is speech too (a husky syllable,
BRIDGE_ACTIVE_SHARE = 0.7     # "st" in "start") when this share of it is louder than the background.
MIN_SPEECH_SHARE = 0.10       # A range where under a tenth of the sounding frames are speech: no voice recognised.

QUIET, NOISE, MUSIC, SPEECH = 0, 1, 2, 3
CLASS_WORDS = {QUIET: "background", NOISE: "noise", MUSIC: "music", SPEECH: "speech"}

CACHE_DIR = None              # Path or None (memory only). The window sets <data>/cache/speech.
CACHE_LIMIT = 300             # Map files kept on disk; the oldest go first.
MEMORY_LIMIT = 6              # Maps kept in memory.
DECODE_TIMEOUT_S = 3600

_memory: "OrderedDict[str, SpeechMap]" = OrderedDict()
_lock = threading.Lock()


class SpeechMapError(RuntimeError):
    """The map could not be made (no sound, FFmpeg failed, numpy missing)."""


def _np():
    try:
        import numpy
    except ImportError as error:  # pragma: no cover - numpy is a dependency
        raise SpeechMapError("numpy is missing") from error
    return numpy


# ----- the frames ----------------------------------------------------------------------------------------------------
class _Analyzer:
    """Measures 16 kHz mono float samples fed in pieces of any size: per 20 ms frame the level (dBFS), the speech
    band level, the pitch strength, the zero-crossing rate, the change of the spectrum since 100 ms earlier, and the
    K-weighted power (for loudness). finish() returns the arrays."""

    def __init__(self):
        np = self.np = _np()
        from audio_meter import _KFilter  # The meters' K-weighting (ITU-R BS.1770), so loudness agrees with them.
        self._kfilter = _KFilter(RATE, 1)
        self._pad = (WINDOW - HOP) // 2
        self._buffer = np.zeros(self._pad, dtype=np.float64)  # The first frame's window starts before the sound.
        self._kbuffer = np.zeros(0, dtype=np.float64)
        self._hann = np.hanning(WINDOW)
        freqs = np.fft.rfftfreq(WINDOW, 1 / RATE)
        self._speech_bins = (freqs >= SPEECH_BAND_HZ[0]) & (freqs <= SPEECH_BAND_HZ[1])
        self._pitch_bins = (freqs >= PITCH_BAND_HZ[0]) & (freqs <= PITCH_BAND_HZ[1])
        edges = np.geomspace(100, 4000, FLUX_BANDS + 1)
        self._flux_bands = [(freqs >= low) & (freqs < high) for low, high in zip(edges[:-1], edges[1:])]
        # A window's energy as a full-scale sine's would read: sum(|X|^2) of a 0 dBFS sine through the window.
        self._norm = float(np.sum(self._hann ** 2)) * WINDOW / 2
        self._history = np.zeros((0, FLUX_BANDS))  # The band spectra of the last FLUX_LAG_FRAMES frames.
        self._out = {name: [] for name in ("level", "band", "harm", "zcr", "flux", "power")}
        self.samples = 0

    def feed(self, samples) -> None:
        np = self.np
        samples = np.asarray(samples, dtype=np.float64)
        self.samples += len(samples)
        self._buffer = np.concatenate([self._buffer, samples])
        weighted = self._kfilter(samples.reshape(1, -1))[0] if len(samples) else samples
        self._kbuffer = np.concatenate([self._kbuffer, weighted])
        count = max(0, (len(self._buffer) - WINDOW) // HOP + 1)
        if count:
            self._frames(count)

    def finish(self) -> dict:
        np = self.np
        total = -(-self.samples // HOP)  # Every started frame gets a verdict.
        remaining = total - sum(len(part) for part in self._out["level"])
        if remaining > 0:  # The last frames' windows reach past the end: silence there.
            need = (remaining - 1) * HOP + WINDOW
            self._buffer = np.concatenate([self._buffer, np.zeros(max(0, need - len(self._buffer)))])
            need = remaining * HOP
            self._kbuffer = np.concatenate([self._kbuffer, np.zeros(max(0, need - len(self._kbuffer)))])
            self._frames(remaining)
        return {name: np.concatenate(parts) if parts else np.zeros(0) for name, parts in self._out.items()}

    def _frames(self, count: int) -> None:
        np = self.np
        view = np.lib.stride_tricks.sliding_window_view(self._buffer[:(count - 1) * HOP + WINDOW], WINDOW)[::HOP]
        hops = view[:, self._pad:self._pad + HOP]
        rms = np.sqrt(np.mean(hops * hops, axis=1))
        with np.errstate(divide="ignore"):
            level = np.maximum(20 * np.log10(rms), -120.0)
        signs = np.signbit(hops)
        zcr = np.mean(signs[:, 1:] != signs[:, :-1], axis=1)
        spectrum = np.fft.rfft((view * self._hann).astype(np.float32), axis=1)  # float32: twice as quick.
        power = spectrum.real ** 2 + spectrum.imag ** 2
        tiny = 1e-20
        band_db = 10 * np.log10(np.sum(power[:, self._speech_bins], axis=1) / self._norm + tiny)
        # Pitch strength: the spectrum divided by its smoothed shape (so a tilt or a formant does not count), the
        # mean removed, then its autocorrelation: harmonics at multiples of a pitch give a peak at that period.
        pitch = power[:, self._pitch_bins]
        width = 21  # About 330 Hz.
        padded = np.pad(pitch, ((0, 0), (width // 2 + 1, width // 2)), mode="edge")
        sums = np.cumsum(padded, axis=1)
        smooth = (sums[:, width:] - sums[:, :-width]) / width
        white = pitch / (smooth + tiny)
        white -= white.mean(axis=1, keepdims=True)
        full = np.zeros(power.shape, dtype=np.float32)
        full[:, self._pitch_bins] = white
        corr = np.fft.irfft(full, n=WINDOW, axis=1)
        # A perfect comb would reach the sum of its parts' sizes at its period: 1.0; noise stays near 0.1.
        most = np.sum(np.abs(white), axis=1) * 2 / WINDOW
        peak = corr[:, PITCH_LAGS[0]:PITCH_LAGS[1] + 1].max(axis=1)
        harm = np.where(most > tiny, peak / np.maximum(most, tiny), 0.0)
        # The change of the strong bands since 100 ms earlier, weighted by where the energy is.
        bands_db = 10 * np.log10(np.stack([np.sum(power[:, mask], axis=1) for mask in self._flux_bands], axis=1)
                                 + tiny)
        history = np.concatenate([self._history, bands_db]) if len(self._history) else bands_db
        known = len(self._history)
        flux = np.full(count, np.nan)  # Not known yet (the first 100 ms).
        positions = np.arange(known, known + count)
        valid = positions >= FLUX_LAG_FRAMES
        if valid.any():
            now, before = history[positions[valid]], history[positions[valid] - FLUX_LAG_FRAMES]
            weights = np.maximum(10 ** (before / 10), 10 ** (now / 10))
            flux[valid] = np.sum(weights * np.abs(now - before), axis=1) / np.sum(weights, axis=1)
        self._history = history[-FLUX_LAG_FRAMES:]
        kpower = np.mean(self._kbuffer[:count * HOP].reshape(count, HOP) ** 2, axis=1)
        for name, values in (("level", level), ("band", band_db), ("harm", harm), ("zcr", zcr), ("flux", flux),
                             ("power", kpower)):
            self._out[name].append(np.asarray(values, dtype=np.float64))
        self._buffer = self._buffer[count * HOP:]
        self._kbuffer = self._kbuffer[count * HOP:]


def _runs(flags) -> list[tuple[int, int]]:
    """[(first, last + 1)] of the True stretches of a boolean sequence."""
    np = _np()
    edges = np.diff(np.concatenate([[0], np.asarray(flags, dtype=np.int8), [0]]))
    return list(zip(np.flatnonzero(edges == 1).tolist(), np.flatnonzero(edges == -1).tolist()))


def _rolling_median(values, half: int):
    """The median of the known (not NaN) values within ``half`` frames of each frame; NaN where fewer than
    STEADY_MIN_FRAMES are known (or ``half`` * 2 + 1 when that is smaller)."""
    np = _np()
    import warnings
    count = len(values)
    padded = np.pad(np.asarray(values, dtype=np.float64), half, constant_values=np.nan)
    out = np.full(count, np.nan)
    needed = min(STEADY_MIN_FRAMES, 2 * half + 1)
    for first in range(0, count, 20000):  # In blocks, so a long recording needs little memory.
        last = min(count, first + 20000)
        view = np.lib.stride_tricks.sliding_window_view(padded[first:last + 2 * half], 2 * half + 1)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)  # A window with no sound: NaN, not steady.
            median = np.nanmedian(view, axis=1)
        median[np.sum(~np.isnan(view), axis=1) < needed] = np.nan
        out[first:last] = median
    return out


def classify(features: dict) -> "SpeechMap":
    """The map from _Analyzer's arrays: each frame QUIET, NOISE, MUSIC or SPEECH (see the module text)."""
    np = _np()
    level, band, harm = features["level"], features["band"], features["harm"]
    zcr, flux, power = features["zcr"], features["flux"], features["power"]
    count = len(level)
    real = level > DIGITAL_SILENCE_DB
    if not real.any():
        return SpeechMap(level, power, np.zeros(count, dtype=np.uint8), None, None)
    floor_band = float(np.percentile(band[real], FLOOR_PERCENTILE))
    floor_level = float(np.percentile(level[real], FLOOR_PERCENTILE))
    active = real & (band > floor_band + ACTIVE_ABOVE_FLOOR_DB)
    # A harmonic frame needs less: a soft voice over a fan lifts the speech band by only a few dB.
    voiced = real & (band > floor_band + VOICED_ABOVE_FLOOR_DB) & (harm >= HARMONIC_MIN)
    # Steady: over about a second, and right around the frame, the sound's middle change is small (a held note, a
    # hum), which is never true of speech. Only the frames with sound in them are counted.
    sounding = active | voiced
    changing = np.where(sounding, flux, np.nan)
    steady = sounding & (_rolling_median(changing, STEADY_SPAN_FRAMES // 2) < STEADY_FLUX_DB) \
        & (_rolling_median(changing, STEADY_NEAR_FRAMES // 2) < STEADY_FLUX_DB)
    speech = voiced & ~steady
    # Close the gaps between syllables, drop blips, then bridge short stretches of sound between two voiced runs
    # (a husky syllable, a consonant cluster: "will st|art"), and let hiss-like consonants at the edges join.
    merged = []
    for first, last in _runs(speech):
        if merged and first - merged[-1][1] <= CLOSE_GAP_FRAMES and not steady[merged[-1][1]:first].any():
            merged[-1] = (merged[-1][0], last)
        else:
            merged.append((first, last))
    bridged = []
    for first, last in (run for run in merged if run[1] - run[0] >= MIN_RUN_FRAMES):
        gap = slice(bridged[-1][1], first) if bridged else None
        if (gap is not None and first - gap.start <= BRIDGE_FRAMES and not steady[gap].any()
                and active[gap].mean() >= BRIDGE_ACTIVE_SHARE):
            bridged[-1] = (bridged[-1][0], last)
        else:
            bridged.append((first, last))
    speech = np.zeros(count, dtype=bool)
    for first, last in bridged:
        speech[first:last] = True
        for step in range(1, EDGE_FRAMES + 1):  # Unvoiced sound just before the voice.
            index = first - step
            if index < 0 or not active[index] or zcr[index] < FRICATIVE_ZCR or steady[index]:
                break
            speech[index] = True
        for step in range(EDGE_FRAMES):  # ... and just after it.
            index = last + step
            if index >= count or not active[index] or zcr[index] < FRICATIVE_ZCR or steady[index]:
                break
            speech[index] = True
    classes = np.full(count, QUIET, dtype=np.uint8)
    classes[active] = NOISE
    classes[active & steady] = MUSIC
    classes[speech] = SPEECH
    speech_level = float(np.median(level[speech])) if speech.any() else None
    return SpeechMap(level, power, classes, floor_level, speech_level)


# ----- the map -------------------------------------------------------------------------------------------------------
class SpeechMap:
    """A recording's frames (FRAME_MS each): ``levels`` (dBFS), ``powers`` (K-weighted mean square, mono),
    ``classes`` (QUIET / NOISE / MUSIC / SPEECH), the measured ``noise_floor_db`` and ``speech_level_db``
    (None when there is none). Ranges are in the recording's own ms."""

    method = "speech map"

    def __init__(self, levels, powers, classes, noise_floor_db, speech_level_db):
        np = _np()
        self.levels = np.asarray(levels, dtype=np.float64)
        self.powers = np.asarray(powers, dtype=np.float64)
        self.classes = np.asarray(classes, dtype=np.uint8)
        self.noise_floor_db = None if noise_floor_db is None else float(noise_floor_db)
        self.speech_level_db = None if speech_level_db is None else float(speech_level_db)
        self.frame_ms = FRAME_MS

    @property
    def duration_ms(self) -> int:
        return len(self.classes) * self.frame_ms

    def _span(self, in_ms: int = 0, duration_ms=None) -> tuple[int, int]:
        first = max(0, int(in_ms) // self.frame_ms)
        end = self.duration_ms if duration_ms is None else int(in_ms) + int(duration_ms)
        return first, max(first, min(len(self.classes), -(-end // self.frame_ms)))

    def speech_share(self, in_ms: int = 0, duration_ms=None) -> float:
        """Speech frames as a share of the frames with sound in them (0 when nothing sounds)."""
        first, last = self._span(in_ms, duration_ms)
        part = self.classes[first:last]
        sounding = int((part != QUIET).sum())
        return float((part == SPEECH).sum()) / sounding if sounding else 0.0

    def has_voice(self, in_ms: int = 0, duration_ms=None) -> bool:
        """True when a voice was recognised in the range (enough of its sound is speech to trust the map)."""
        first, last = self._span(in_ms, duration_ms)
        return (self.classes[first:last] == SPEECH).sum() * self.frame_ms >= 300 \
            and self.speech_share(in_ms, duration_ms) >= MIN_SPEECH_SHARE

    def speech_runs(self, in_ms: int = 0, duration_ms=None) -> list[tuple[int, int]]:
        """[(start_ms, end_ms)] of speech in the range, relative to ``in_ms``, clipped to the range."""
        first, last = self._span(in_ms, duration_ms)
        end_ms = (self.duration_ms if duration_ms is None else int(duration_ms) + int(in_ms))
        out = []
        for start, stop in _runs(self.classes[first:last] == SPEECH):
            begin = max(int(in_ms), (first + start) * self.frame_ms)
            finish = min(end_ms, (first + stop) * self.frame_ms)
            if finish > begin:
                out.append((begin - int(in_ms), finish - int(in_ms)))
        return out

    def quiet_db(self) -> float | None:
        """The level at or below which a frame is quiet in this recording, from its measured background
        (transcription.quiet_level, the rule the transcript's silence checks use); None without enough contrast."""
        from transcription import quiet_level
        return quiet_level([float(value) for value in self.levels])

    def quiet_runs(self, in_ms: int = 0, duration_ms=None, threshold_db=None) -> list[tuple[int, int]]:
        """[(start_ms, end_ms)] at or below ``threshold_db`` (default quiet_db()) in the range, relative to in_ms."""
        threshold = self.quiet_db() if threshold_db is None else threshold_db
        if threshold is None:
            return []
        first, last = self._span(in_ms, duration_ms)
        end_ms = (self.duration_ms if duration_ms is None else int(duration_ms) + int(in_ms))
        out = []
        for start, stop in _runs(self.levels[first:last] <= threshold):
            begin = max(int(in_ms), (first + start) * self.frame_ms)
            finish = min(end_ms, (first + stop) * self.frame_ms)
            if finish > begin:
                out.append((begin - int(in_ms), finish - int(in_ms)))
        return out

    def why(self, start_ms: int, end_ms: int) -> str:
        """A plain sentence for what is in a pause (recording ms)."""
        first, last = self._span(start_ms, end_ms - start_ms)
        part = self.classes[first:last]
        seconds = (end_ms - start_ms) / 1000
        if not len(part):
            return f"No voice for {seconds:.1f} s."
        music = int((part == MUSIC).sum())
        noise = int((part == NOISE).sum())
        level = float(self.levels[first:last].max()) if last > first else -120.0
        if music >= max(noise, 1) and music >= len(part) // 3:
            return f"No voice for {seconds:.1f} s: steady music-like sound, not speech."
        if noise >= len(part) // 3:
            return (f"No voice for {seconds:.1f} s: only noise (a fan, a crowd, the room) up to "
                    f"{_db_text(level)}.")
        floor = self.noise_floor_db
        return (f"No voice for {seconds:.1f} s: only the background"
                + (f" (about {_db_text(floor)})." if floor is not None and floor > DIGITAL_SILENCE_DB else "."))

    def loudness(self, in_ms: int = 0, duration_ms=None) -> dict:
        """The loudness of the speech only and of everything in the range (audio_meter.speech_only_loudness)."""
        from audio_meter import speech_only_loudness
        first, last = self._span(in_ms, duration_ms)
        return speech_only_loudness(self.powers[first:last], self.classes[first:last] == SPEECH, self.frame_ms)

    # ----- the cache file
    def to_dict(self) -> dict:
        np = _np()

        def pack(values) -> str:
            return base64.b64encode(zlib.compress(bytes(values), 6)).decode("ascii")
        levels = np.clip(np.round(-self.levels * 2), 0, 255).astype(np.uint8)
        with np.errstate(divide="ignore"):
            powers = np.clip(np.round(-10 * np.log10(np.maximum(self.powers, 1e-30)) * 2), 0, 255).astype(np.uint8)
        return {"version": MAP_VERSION, "frame_ms": self.frame_ms, "frames": len(self.classes),
                "noise_floor_db": self.noise_floor_db, "speech_level_db": self.speech_level_db,
                "levels": pack(levels), "powers": pack(powers), "classes": pack(self.classes)}

    @classmethod
    def from_dict(cls, data: dict) -> "SpeechMap":
        np = _np()
        if data.get("version") != MAP_VERSION or data.get("frame_ms") != FRAME_MS:
            raise ValueError("old map")

        def unpack(text: str):
            return np.frombuffer(zlib.decompress(base64.b64decode(text)), dtype=np.uint8)
        levels, powers, classes = unpack(data["levels"]), unpack(data["powers"]), unpack(data["classes"])
        if not len(levels) == len(powers) == len(classes) == int(data["frames"]):
            raise ValueError("damaged map")
        return cls(-levels.astype(np.float64) / 2, 10 ** (-powers.astype(np.float64) / 20), classes,
                   data.get("noise_floor_db"), data.get("speech_level_db"))


def _db_text(value) -> str:
    return "silence" if value is None or value <= DIGITAL_SILENCE_DB else f"{value:.0f} dB"


def analyse_samples(samples) -> SpeechMap:
    """The map of 16 kHz mono samples (floats from -1 to 1): the tests' way in, and the decoder's."""
    analyzer = _Analyzer()
    for start in range(0, len(samples), RATE * 10):  # Ten seconds at a time, as the decoder feeds it.
        analyzer.feed(samples[start:start + RATE * 10])
    return classify(analyzer.finish())


# ----- making and caching a recording's map --------------------------------------------------------------------------
def cache_key(path) -> str:
    """The file's path, size and modification time (a changed file gets a new map)."""
    path = Path(path)
    stat = path.stat()
    text = f"{MAP_VERSION}|{os.path.normcase(str(path.resolve()))}|{stat.st_size}|{stat.st_mtime_ns}"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def _cache_file(key: str) -> Path | None:
    return Path(CACHE_DIR) / f"{key}.json" if CACHE_DIR else None


def _read_cache(key: str):
    file = _cache_file(key)
    if file is None or not file.is_file():
        return None
    try:
        return SpeechMap.from_dict(json.loads(file.read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError, zlib.error):
        return None


def _write_cache(key: str, speech_map: SpeechMap) -> None:
    file = _cache_file(key)
    if file is None:
        return
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        temporary = file.parent / f".{file.name}.{uuid.uuid4().hex}.part"
        temporary.write_text(json.dumps(speech_map.to_dict()), encoding="utf-8")
        os.replace(temporary, file)
        maps = sorted(file.parent.glob("*.json"), key=lambda item: item.stat().st_mtime_ns)
        for old in maps[:max(0, len(maps) - CACHE_LIMIT)]:
            old.unlink(missing_ok=True)
    except OSError:
        pass  # A map that cannot be stored is made again next time.


def decode_and_analyse(path, cancel_event=None) -> SpeechMap:
    """Decode the file's first sound stream to 16 kHz mono with FFmpeg, in pieces (a two-hour file never sits in
    memory whole), and make its map. Raises SpeechMapError when there is no sound or FFmpeg fails."""
    np = _np()
    engine._check_cancel(cancel_event)
    ffmpeg, _ffprobe = engine.discover_tools()
    command = [ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-i", str(path), "-map", "0:a:0", "-vn",
               "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"]
    analyzer = _Analyzer()
    process = proc_guard.popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **engine._process_options())
    deadline = time.monotonic() + DECODE_TIMEOUT_S
    try:
        carry = b""
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise engine.RenderCancelled("Operation cancelled.")
            if time.monotonic() > deadline:
                raise SpeechMapError("decoding took too long")
            chunk = process.stdout.read(RATE * 2 * 10)  # Ten seconds at a time.
            if not chunk:
                break
            chunk = carry + chunk
            usable = len(chunk) // 2 * 2
            carry = chunk[usable:]
            analyzer.feed(np.frombuffer(chunk[:usable], dtype="<i2").astype(np.float64) / 32768.0)
        code = process.wait(timeout=30)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        if process.stdout:
            process.stdout.close()
    if code != 0 or analyzer.samples == 0:
        raise SpeechMapError("no sound could be decoded")
    return classify(analyzer.finish())


def get_map(path, cancel_event=None) -> SpeechMap | None:
    """The recording's speech map: from memory, else the cache folder, else made now (and stored). None when it
    cannot be made - the caller then uses the fixed -35 dB silence test. A cancel raises RenderCancelled."""
    try:
        key = cache_key(path)
    except OSError:
        return None
    with _lock:
        if key in _memory:
            _memory.move_to_end(key)
            return _memory[key]
    speech_map = _read_cache(key)
    if speech_map is None:
        try:
            speech_map = decode_and_analyse(path, cancel_event)
        except engine.RenderCancelled:
            raise
        except (SpeechMapError, engine.MediaError, OSError, subprocess.SubprocessError, ValueError, MemoryError):
            return None
        _write_cache(key, speech_map)
    with _lock:
        _memory[key] = speech_map
        while len(_memory) > MEMORY_LIMIT:
            _memory.popitem(last=False)
    return speech_map


def forget(path=None) -> None:
    """Drop maps from memory: one file's, or every one (tests; the disk cache is keyed and needs no clearing)."""
    with _lock:
        if path is None:
            _memory.clear()
            return
        try:
            _memory.pop(cache_key(path), None)
        except OSError:
            pass


# ----- pauses ---------------------------------------------------------------------------------------------------------
class Pauses(list):
    """find_pauses' result: [(start_ms, end_ms)]; ``why`` holds a plain sentence for each range (same order) and
    ``method`` says how they were found ("speech map", "loudness", "silence test")."""
    why: list
    method: str

    def __init__(self, ranges=(), why=(), method=""):
        super().__init__(ranges)
        self.why = list(why)
        self.method = method


def pause_spans(speech_map: SpeechMap, in_ms: int, duration_ms: int, min_pause_ms: int) -> tuple[list, str]:
    """([(start, end, why)] relative to in_ms, method) of the stretches with no voice of at least ``min_pause_ms``.

    With a voice recognised in the range: every stretch the map does not call speech. Without one (a test tone, a
    recording the map cannot read): the stretches at or below the quiet level measured from the background; ([],
    "") when the recording has too little contrast for that either."""
    if speech_map.has_voice(in_ms, duration_ms):
        voiced = speech_map.speech_runs(in_ms, duration_ms)
        spans, cursor = [], 0
        for start, end in voiced + [(duration_ms, duration_ms)]:
            if start - cursor >= min_pause_ms:
                spans.append((cursor, start, speech_map.why(in_ms + cursor, in_ms + start)))
            cursor = max(cursor, end)
        return spans, "speech map"
    threshold = speech_map.quiet_db()
    if threshold is None:
        return [], ""
    def why(start: int, end: int) -> str:
        what = ("Digital silence" if threshold <= DIGITAL_SILENCE_DB
                else f"Quieter than {threshold:.0f} dB (a level measured from the background)")
        return (f"{what} for {(end - start) / 1000:.1f} s. No voice was recognised in this clip, so pauses are "
                "found by loudness.")
    spans = [(start, end, why(start, end))
             for start, end in speech_map.quiet_runs(in_ms, duration_ms, threshold) if end - start >= min_pause_ms]
    return spans, "loudness"

