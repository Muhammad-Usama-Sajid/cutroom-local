"""Audio level meters: the monitor's small meter and the tall Meters panel.

The monitor's meter (LevelMeter) for a played file: the playing file (a source,
or the prepared timeline preview, which holds the real mix) is decoded once in
the background at 8 kHz stereo; each 50 ms window gets its left/right peak in
dBFS. The monitor shows the window at the player position, so the meter
reflects what is heard rather than an estimate. 8 kHz peaks can read slightly
below true (inter-sample) peaks: it is a level meter, not a true-peak meter.

Live timeline playback (docs/STEP16_BATCH2.md section 5, UI_GAP_LIST row 18)
measures the sound it writes to the sound card instead, so the meters show what
is heard - mute, solo, the mix and the master volume included - and cost no
extra decoding. LevelAnalyzer cuts that 16-bit sound into 50 ms blocks and
measures each one: every channel's peak and RMS, and the block's K-weighted
power (ITU-R BS.1770: a high shelf for the effect of the head, then a high-pass
at about 38 Hz). ShortTermLoudness turns the last 3 s of blocks into LUFS, an
estimate of what the EBU R128 loudness meter reads (Analyze Audio Levels gives
the exact value of a whole render). MetersPanel shows it all: a tall stereo
meter from 0 to -60 dB with ticks every 6 dB, a peak hold and red clip lights,
and the short-term loudness with a target line at -14 or -16 LUFS.

Plan v2 section 6.3 row 10 (B3c): each block also gets its true peak (4 times
oversampled, ITU-R BS.1770-4 annex 2), and LoudnessMeter keeps every EBU R128
meter of what was played - momentary (400 ms), short-term (3 s), integrated
(gated), loudness range (EBU Tech 3342) and the highest true peak - equal to the
export's analysis within 0.5 LU on the same file, plus a noise floor learnt from
the quietest parts heard. The panel shows them under the readout and draws the
floor as a thin line on L and R; audio_cleanup.suggest_denoise turns the floor
into a Reduce noise strength.
"""

from __future__ import annotations

from array import array
from collections import deque
from dataclasses import dataclass
from functools import lru_cache
import math
import subprocess
import time

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPixmap
from PySide6.QtWidgets import QLabel, QSizePolicy, QToolButton, QVBoxLayout, QWidget

import media_engine as engine
import proc_guard
from ui_theme import TOKENS, color as theme_color

RATE = 8000
WINDOW_MS = 50
FLOOR_DB = -60.0
MAX_SECONDS = 3600


def _db(peak: int) -> float:
    return FLOOR_DB if peak <= 0 else max(FLOOR_DB, 20 * math.log10(peak / 32768))


def levels(path, cancel_event=None) -> list[tuple[float, float]]:
    """[(left_db, right_db)] per 50 ms of the file's first audio stream ([] when silent/no audio)."""
    engine._check_cancel(cancel_event)
    ffmpeg, _ffprobe = engine.discover_tools()
    result = proc_guard.run([ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-t", str(MAX_SECONDS), "-i", str(path),
                             "-map", "0:a:0?", "-ac", "2", "-ar", str(RATE), "-f", "s16le", "-"],
                            capture_output=True, timeout=1800, **engine._process_options())
    engine._check_cancel(cancel_event)
    if result.returncode != 0:
        return []
    samples = array("h")
    samples.frombytes(result.stdout[:len(result.stdout) // 4 * 4])
    step = RATE * WINDOW_MS // 1000 * 2
    out = []
    for start in range(0, len(samples), step):
        left, right = samples[start:start + step:2], samples[start + 1:start + step:2]
        out.append((_db(max(max(left, default=0), -min(left, default=0))),
                    _db(max(max(right, default=0), -min(right, default=0)))))
    return out


class LevelMeter(QWidget):
    """Two horizontal bars (L, R) from -60 to 0 dBFS; green, yellow above -12, red above -3."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(120, 22)
        self.setAccessibleName("Audio level meter (left / right, dBFS)")
        self.data: list[tuple[float, float]] = []
        self.current = (FLOOR_DB, FLOOR_DB)
        self.setToolTip("Measured level of the playing audio (approximate peak, dBFS).")

    def set_levels(self, data) -> None:
        self.data = list(data)
        self.update()

    def clear(self) -> None:
        self.data = []
        self.current = (FLOOR_DB, FLOOR_DB)
        self.update()

    def set_live(self, left_db: float, right_db: float) -> None:
        """The peaks heard now in live timeline playback (LivePlayback.levels, about 20 a second); -inf is silence."""
        self.current = (max(FLOOR_DB, min(0.0, left_db)), max(FLOOR_DB, min(0.0, right_db)))
        self.update()

    def show_position(self, position_ms: int) -> None:
        index = max(0, position_ms) // WINDOW_MS
        self.current = self.data[index] if 0 <= index < len(self.data) else (FLOOR_DB, FLOOR_DB)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), theme_color("surface.sunken"))
        bar_height = (self.height() - 6) / 2
        for row, value in enumerate(self.current):
            fraction = (value - FLOOR_DB) / -FLOOR_DB
            zone = "meter.over" if value > -3 else "meter.hot" if value > -12 else "meter.ok"
            painter.fillRect(QRectF(2, 2 + row * (bar_height + 2), (self.width() - 4) * fraction, bar_height),
                             theme_color(zone))
        painter.setPen(theme_color("line.subtle"))
        for mark in (-12, -3):
            x = 2 + (self.width() - 4) * (mark - FLOOR_DB) / -FLOOR_DB
            painter.drawLine(round(x), 1, round(x), self.height() - 2)
        painter.end()


# ----- Live meters: measured on the sound live timeline playback writes (docs/STEP16_BATCH2.md section 5)
BLOCK_MS = 50                 # One measurement per 50 ms of sound: about 20 a second.
SHORT_TERM_MS = 3000          # The short-term loudness window (EBU R128).
SILENT = float("-inf")        # The level of digital silence.
CLIP_DBFS = -0.1              # A peak at or above this lights the red clip light.
PEAK_HOLD_MS = 1500           # The peak-hold line stays this long...
HOLD_FALL_DB_PER_S = 20.0     # ...then falls this fast.
BAR_FALL_DB_PER_S = 24.0      # A bar rises at once and falls this fast, so it does not flicker.
REST_AFTER_MS = 500           # No levels for this long (playing stopped, the sound muted): the meters rest.
TARGETS = (-14.0, -16.0)      # Loudness targets: Shorts and streaming sites, then talks and podcasts.
# The four readings under the readout (M, I, LRA, TP) show only while the meter keeps at least this many pixels
# from 0 to -60 dB; in a shorter dock they move to the readout's tooltip, so the meter stays tall.
DETAILS_MIN_METER_PX = 200
TICK_DB = 6                   # A tick on the scale every 6 dB.
K_TAPS = 2048                 # The K filter's impulse response is cut here: the rest holds 1e-10 of its energy.
# The colour zones of a bar, bottom to top (as on LevelMeter): green, yellow above -12 dB, red above -3 dB.
ZONES = ((FLOOR_DB, -12.0, TOKENS["meter.ok"]), (-12.0, -3.0, TOKENS["meter.hot"]), (-3.0, 0.0, TOKENS["meter.over"]))
LOUDNESS_COLOR = TOKENS["accent"]
TARGET_COLOR = TOKENS["state.warning"]


def k_weighting(rate: int):
    """The two stages of the K-weighting filter (ITU-R BS.1770-4) as biquads for a sample rate: a high shelf of
    about +4 dB above 1.7 kHz (the effect of the head), then a high-pass at about 38 Hz. Returns
    (((b0, b1, b2), (1, a1, a2)), ...) for the two stages; at 48 kHz these are the standard's own numbers."""
    f0, gain, q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    k = math.tan(math.pi * f0 / rate)
    vh = 10 ** (gain / 20)
    vb = vh ** 0.4996667741545416
    a0 = 1 + k / q + k * k
    shelf = (((vh + vb * k / q + k * k) / a0, 2 * (k * k - vh) / a0, (vh - vb * k / q + k * k) / a0),
             (1.0, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0))
    f0, q = 38.13547087602444, 0.5003270373238773
    k = math.tan(math.pi * f0 / rate)
    a0 = 1 + k / q + k * k
    high_pass = ((1.0, -2.0, 1.0), (1.0, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0))
    return shelf, high_pass


@lru_cache(maxsize=4)
def _k_impulse(rate: int, taps: int = K_TAPS) -> tuple[float, ...]:
    """The first ``taps`` samples of the two stages' response to one click (computed once per rate)."""
    signal = [1.0] + [0.0] * (taps - 1)
    for (b0, b1, b2), (_one, a1, a2) in k_weighting(rate):
        x1 = x2 = y1 = y2 = 0.0
        out = []
        for x in signal:
            y = b0 * x + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
            x2, x1, y2, y1 = x1, x, y1, y
            out.append(y)
        signal = out
    return tuple(signal)


def _fft_size(length: int) -> int:
    """The smallest 2^n, 3 * 2^n, 5 * 2^n or 9 * 2^n that holds ``length`` samples (all quick sizes for the FFT).
    A 50 ms block at 48 kHz with the K filter's 2047 samples of tail needs 4447: 4608 (9 * 512) costs about a
    third less than 6144 (3 * 2048)."""
    sizes = []
    for odd in (1, 3, 5, 9):
        size = odd
        while size < length:
            size *= 2
        sizes.append(size)
    return min(sizes)


class _KFilter:
    """The K-weighting filter for a stream: its response cut to K_TAPS samples, applied by FFT in pieces
    (overlap-add), so a 50 ms block costs a fraction of a millisecond and the next block carries on seamlessly."""

    def __init__(self, rate: int, channels: int):
        import numpy
        self._np = numpy
        self._response = numpy.array(_k_impulse(int(rate)))
        self._channels = channels
        self._spectra: dict[int, object] = {}
        self.reset()

    def reset(self) -> None:
        self._tail = self._np.zeros((self._channels, K_TAPS - 1))

    def __call__(self, samples):
        """``samples``: an array of (channels, frames) floats; returns the filtered frames, the same shape."""
        np = self._np
        frames = samples.shape[1]
        size = _fft_size(frames + K_TAPS - 1)
        spectrum = self._spectra.get(size)
        if spectrum is None:
            if len(self._spectra) >= 8:
                self._spectra.clear()
            spectrum = self._spectra[size] = np.fft.rfft(self._response, size)
        out = np.fft.irfft(np.fft.rfft(samples, size) * spectrum, size)[:, :frames + K_TAPS - 1]
        out[:, :K_TAPS - 1] += self._tail
        self._tail = out[:, frames:].copy()  # What this piece rings into the next ones.
        return out[:, :frames]


TRUE_PEAK_FACTOR = 4         # True peak (ITU-R BS.1770-4 annex 2): the sound is looked at 4 times oversampled...
TRUE_PEAK_TAPS = 12          # ... through a 48-tap interpolation filter, 12 taps for each of the 4 phases.


@lru_cache(maxsize=2)
def _true_peak_phases(factor: int = TRUE_PEAK_FACTOR, taps: int = TRUE_PEAK_TAPS):
    """The interpolation filter in its ``factor`` phases: a windowed sinc (Kaiser) cut at the original Nyquist
    frequency, each phase with a gain of one, as the numpy rows of a (factor, taps) array."""
    import numpy
    length = factor * taps
    centre = (length - 1) / 2
    n = numpy.arange(length) - centre
    response = numpy.sinc(n / factor) * numpy.kaiser(length, 8.0)
    phases = response.reshape(taps, factor).T.copy()  # phases[p][k] = response[k * factor + p]
    return phases / phases.sum(axis=1, keepdims=True)


class _TruePeak:
    """The true peak of a stream, block by block: each channel oversampled 4 times (polyphase), the highest
    absolute value of the interpolated sound. The last samples of a block carry into the next one."""

    def __init__(self, channels: int):
        import numpy
        self._np = numpy
        # (taps, phases): a window of samples times this gives the 4 values between them (the taps reversed).
        self._kernel = numpy.ascontiguousarray(_true_peak_phases()[:, ::-1].T, dtype=numpy.float32)
        # The same product as two plain matrix products the fast BLAS takes (a sliding window view is not one):
        # the samples cut in rows of TRUE_PEAK_TAPS; the window starting at offset r of row b lies in rows b and
        # b + 1, so row b times _upper plus row b + 1 times _lower gives all 12 windows x 4 phases of that row.
        taps, factor = TRUE_PEAK_TAPS, TRUE_PEAK_FACTOR
        both = numpy.zeros((2 * taps, taps * factor), dtype=numpy.float32)
        for offset in range(taps):
            both[offset:offset + taps, offset * factor:(offset + 1) * factor] = self._kernel
        self._upper, self._lower = numpy.ascontiguousarray(both[:taps]), numpy.ascontiguousarray(both[taps:])
        self._channels = channels
        self.reset()

    def reset(self) -> None:
        self._history = self._np.zeros((self._channels, TRUE_PEAK_TAPS - 1))

    def __call__(self, samples):
        """``samples``: (channels, frames) floats; returns each channel's true peak (linear, 1.0 = full scale)."""
        np = self._np
        joined = np.concatenate([self._history, samples], axis=1)
        self._history = joined[:, -(TRUE_PEAK_TAPS - 1):].copy()
        return self.peaks_of(joined)

    def peaks_of(self, joined):
        """Each channel's highest interpolated value of (channels, TRUE_PEAK_TAPS - 1 + frames) samples: every
        window of 12 samples times the 4 phases (one matrix product), and the samples themselves."""
        np = self._np
        if joined.shape[1] < TRUE_PEAK_TAPS:
            return [0.0] * joined.shape[0]
        # float32 is plenty for a meter (about 1e-6 dB); a 50 ms block costs under 0.1 ms.
        channels, length = joined.shape
        count = length - TRUE_PEAK_TAPS + 1                  # the windows: one per new sample
        rows = -(-count // TRUE_PEAK_TAPS)
        padded = np.zeros((channels, (rows + 1) * TRUE_PEAK_TAPS), dtype=np.float32)
        padded[:, :length] = joined
        cut = padded.reshape(channels, rows + 1, TRUE_PEAK_TAPS)
        out = cut[:, :-1] @ self._upper + cut[:, 1:] @ self._lower  # (channels, rows, windows in a row x phases)
        out = out.reshape(channels, rows * TRUE_PEAK_TAPS, TRUE_PEAK_FACTOR)[:, :count]
        interpolated = np.maximum(out.max(axis=(1, 2)), -out.min(axis=(1, 2)))
        samples = np.abs(joined[:, TRUE_PEAK_TAPS - 1:]).max(axis=1)
        return [float(value) for value in np.maximum(interpolated, samples)]


@dataclass(frozen=True)
class BlockLevels:
    """One block of sound, measured. Levels are in dB below full scale (dBFS); -inf is digital silence."""
    peak_db: tuple[float, ...]   # each channel's highest sample
    rms_db: tuple[float, ...]    # each channel's RMS (a full-scale sine reads -3 dBFS)
    power: float                 # the K-weighted mean square, summed over the channels (BS.1770 weighs L and R by 1)
    true_peak_db: tuple[float, ...] = ()  # each channel's true peak (dBTP, 4 times oversampled); () when not measured

    @property
    def lufs(self) -> float:
        """The block's own loudness (LUFS)."""
        return loudness_of(self.power)


def loudness_of(power: float) -> float:
    """LUFS of a K-weighted mean square summed over the channels (BS.1770: -0.691 + 10 log10)."""
    return -0.691 + 10 * math.log10(power) if power > 0 else SILENT


class LevelAnalyzer:
    """Measures 16-bit PCM (interleaved channels, little-endian) in blocks of 50 ms.

    feed() takes the bytes as they are written to the sound card, in pieces of any size, and returns a
    BlockLevels for every block completed; a part block waits for the next piece. The K filter runs on through
    the pieces, so a stream measures as if it were one piece. reset() starts a new stream."""

    def __init__(self, rate: int = 48000, channels: int = 2, block_ms: int = BLOCK_MS, *, block_frames=None,
                 true_peak: bool = True):
        import numpy
        self._np = numpy
        self.rate, self.channels = int(rate), int(channels)
        self.block_frames = int(block_frames) if block_frames else self.rate * block_ms // 1000
        self._block_bytes = self.block_frames * self.channels * 2
        self._buffer = bytearray()
        self._filter = _KFilter(self.rate, self.channels)
        self._true_peak = _TruePeak(self.channels) if true_peak else None

    def reset(self) -> None:
        self._buffer.clear()
        self._filter.reset()
        if self._true_peak is not None:
            self._true_peak.reset()

    def feed(self, pcm: bytes) -> list[BlockLevels]:
        self._buffer += pcm
        count = len(self._buffer) // self._block_bytes
        if not count:
            return []
        np = self._np
        data = bytes(self._buffer[:count * self._block_bytes])
        del self._buffer[:count * self._block_bytes]
        samples = np.frombuffer(data, dtype="<i2").reshape(-1, self.channels).T / 32768.0
        weighted = self._filter(samples)
        blocks = samples.reshape(self.channels, count, self.block_frames)
        weighted = weighted.reshape(self.channels, count, self.block_frames)
        # One pass each (einsum: no squared copy), and the decibels of all channels and blocks at once.
        squares = np.einsum("cbf,cbf->cb", blocks, blocks) / self.block_frames
        powers = (np.einsum("cbf,cbf->b", weighted, weighted) / self.block_frames).tolist()
        levels = [np.abs(blocks).max(axis=2) ** 2, squares]
        if self._true_peak is not None:
            levels.append(np.array([self._true_peak(blocks[:, index, :]) for index in range(count)]).T ** 2)
        with np.errstate(divide="ignore"):
            decibels = (10 * np.log10(np.stack(levels))).transpose(2, 0, 1).tolist()  # [block][kind][channel]
        return [BlockLevels(tuple(kinds[0]), tuple(kinds[1]), float(powers[index]),
                            tuple(kinds[2]) if len(kinds) > 2 else ())
                for index, kinds in enumerate(decibels)]


def measure_pcm(pcm: bytes, rate: int = 48000, channels: int = 2) -> BlockLevels:
    """The levels of one piece of 16-bit PCM measured as a single block (the filter starting from rest)."""
    frames = len(pcm) // (2 * channels)
    if not frames:
        raise ValueError("There is no sound to measure.")
    return LevelAnalyzer(rate, channels, block_frames=frames).feed(pcm[:frames * 2 * channels])[0]


class ShortTermLoudness:
    """The loudness of the last 3 s of blocks (EBU R128 short-term: no gating), in LUFS; -inf when silent."""

    def __init__(self, window_ms: int = SHORT_TERM_MS, block_ms: int = BLOCK_MS):
        self._powers: deque[float] = deque(maxlen=max(1, window_ms // block_ms))

    def add(self, power: float) -> float:
        self._powers.append(max(0.0, float(power)))
        return self.lufs()

    def lufs(self) -> float:
        if not self._powers:
            return SILENT
        return loudness_of(sum(self._powers) / len(self._powers))

    def reset(self) -> None:
        self._powers.clear()


GATE_BLOCK_MS = 400           # BS.1770 integrated loudness: 400 ms blocks...
GATE_STEP_MS = 100            # ... every 100 ms (75 % overlap),
ABSOLUTE_GATE_LUFS = -70.0    # blocks under -70 LUFS left out,
RELATIVE_GATE_LU = 10.0       # then blocks more than 10 LU under the rest left out.


def gated_loudness(powers, frame_ms: int) -> float:
    """BS.1770 integrated loudness (LUFS) of K-weighted mean squares, one per ``frame_ms`` frame, with the
    absolute and relative gates; -inf when nothing passes them."""
    import numpy
    powers = numpy.asarray(powers, dtype=numpy.float64)
    size, step = max(1, GATE_BLOCK_MS // frame_ms), max(1, GATE_STEP_MS // frame_ms)
    if not len(powers):
        return SILENT
    if len(powers) < size:
        blocks = numpy.array([powers.mean()])
    else:
        sums = numpy.concatenate([[0.0], numpy.cumsum(powers)])
        starts = numpy.arange(0, len(powers) - size + 1, step)
        blocks = (sums[starts + size] - sums[starts]) / size
    with numpy.errstate(divide="ignore"):
        loud = -0.691 + 10 * numpy.log10(blocks)
    kept = blocks[loud > ABSOLUTE_GATE_LUFS]
    if not len(kept):
        return SILENT
    gate = loudness_of(float(kept.mean())) - RELATIVE_GATE_LU
    with numpy.errstate(divide="ignore"):
        kept = kept[-0.691 + 10 * numpy.log10(kept) > gate]
    return loudness_of(float(kept.mean())) if len(kept) else SILENT


def speech_only_loudness(powers, speech, frame_ms: int) -> dict:
    """The loudness of the speech only, next to the loudness of everything (plan version 2, section 6.3: a talk
    with long pauses or music between its parts is matched on its voice). ``powers``: K-weighted mean squares per
    frame (speech_map's); ``speech``: True for the frames with a voice.

    Returns {"speech_lufs", "all_lufs", "offset_db", "speech_seconds"}: offset_db is speech_lufs - all_lufs (None
    when either is silent). To match on speech only, add offset_db to the exact integrated loudness of the clip
    (media_engine.analyze_loudness): both sides are measured the same way, so the map's 16 kHz mono cancels out."""
    import numpy
    powers = numpy.asarray(powers, dtype=numpy.float64)
    speech = numpy.asarray(speech, dtype=bool)[:len(powers)]
    voiced = powers[:len(speech)][speech]
    speech_lufs, all_lufs = gated_loudness(voiced, frame_ms), gated_loudness(powers, frame_ms)
    offset = speech_lufs - all_lufs if math.isfinite(speech_lufs) and math.isfinite(all_lufs) else None
    return {"speech_lufs": speech_lufs, "all_lufs": all_lufs, "offset_db": offset,
            "speech_seconds": len(voiced) * frame_ms / 1000}


MOMENTARY_MS = 400            # EBU R128 momentary loudness: the last 400 ms.
RANGE_GATE_LU = 20.0          # Loudness range (EBU Tech 3342): short-term values more than 20 LU under the rest out,
RANGE_PERCENTILES = (10, 95)  # then the spread from the 10th to the 95th percentile.
FLOOR_WINDOW_S = 60           # The noise floor is learnt from the last minute heard...
FLOOR_PERCENTILE = 10         # ... as the level of its quietest tenth (blocks of digital silence left out),
FLOOR_MIN_S = 2.0             # once at least 2 s of sound were heard.
FLOOR_IGNORE_DB = -95.0       # Quieter than this is digital silence, not a background.
METER_SLOW_EVERY = 10         # Integrated, range and floor are worked out again every 10 blocks (twice a second).


class LoudnessMeter:
    """All the loudness meters of a stream of BlockLevels (EBU R128 / ITU-R BS.1770-4, plan v2 section 6.3 row 10):
    momentary (400 ms), short-term (3 s), integrated (gated, since the start), loudness range (EBU Tech 3342), the
    highest true peak (dBTP) and the noise floor learnt from the quietest parts (the background level, dBFS).

    add(block) returns the reading after that block; reading() works everything out now. The integrated loudness
    and the range of a file fed in whole equal the export's analysis (media_engine.analyze_loudness) within 0.5 LU.
    """

    def __init__(self, block_ms: int = BLOCK_MS):
        from array import array as _array
        self.block_ms = int(block_ms)
        self._momentary_blocks = max(1, MOMENTARY_MS // self.block_ms)
        self._short_blocks = max(1, SHORT_TERM_MS // self.block_ms)
        self._step_blocks = max(1, GATE_STEP_MS // self.block_ms)
        self._floor_blocks = max(1, FLOOR_WINDOW_S * 1000 // self.block_ms)
        self._array = _array
        self.reset()

    def reset(self) -> None:
        self._recent: deque[float] = deque(maxlen=self._short_blocks)
        self._gating = self._array("d")        # 400 ms block powers, every 100 ms (the integrated loudness)
        self._short_terms = self._array("d")   # 3 s powers, every 100 ms (the loudness range)
        self._levels: deque[float] = deque(maxlen=self._floor_blocks)
        self._count = 0
        self._true_peak = SILENT
        self._slow = {"integrated": SILENT, "range": 0.0, "floor": None}

    def add(self, block: BlockLevels) -> dict:
        power = max(0.0, float(block.power))
        self._recent.append(power)
        self._count += 1
        if self._count % self._step_blocks == 0:
            recent = list(self._recent)
            if len(recent) >= self._momentary_blocks:
                self._gating.append(sum(recent[-self._momentary_blocks:]) / self._momentary_blocks)
            if len(recent) >= self._short_blocks:
                self._short_terms.append(sum(recent) / len(recent))
        peaks = block.true_peak_db or block.peak_db
        if peaks:
            self._true_peak = max(self._true_peak, max(peaks))
        squares = [10 ** (value / 10) for value in block.rms_db if math.isfinite(value)]
        level = 10 * math.log10(sum(squares) / len(block.rms_db)) if squares and block.rms_db else SILENT
        if level > FLOOR_IGNORE_DB:
            self._levels.append(level)
        if self._count % METER_SLOW_EVERY == 0:
            self._work_out_slow()
        return self._reading()

    def reading(self) -> dict:
        """{"momentary", "short_term", "integrated" (LUFS; -inf when silent), "range" (LU), "true_peak" (dBTP, the
        highest so far; -inf before any sound), "floor" (dBFS, or None before 2 s of sound)}, worked out now."""
        self._work_out_slow()
        return self._reading()

    def _reading(self) -> dict:
        recent = list(self._recent)
        momentary = recent[-self._momentary_blocks:]
        return {"momentary": loudness_of(sum(momentary) / len(momentary)) if momentary else SILENT,
                "short_term": loudness_of(sum(recent) / len(recent)) if recent else SILENT,
                "integrated": self._slow["integrated"], "range": self._slow["range"],
                "true_peak": self._true_peak, "floor": self._slow["floor"]}

    def _work_out_slow(self) -> None:
        import numpy
        gating = numpy.array(self._gating, dtype=numpy.float64)  # A copy: the array keeps growing.
        if not len(gating) and self._recent:
            gating = numpy.array([sum(self._recent) / len(self._recent)])  # Under 400 ms heard: what there is.
        integrated = _gated(gating, RELATIVE_GATE_LU)
        integrated = loudness_of(float(integrated.mean())) if len(integrated) else SILENT
        spread = 0.0
        shorts = _gated(numpy.array(self._short_terms, dtype=numpy.float64), RANGE_GATE_LU)
        if len(shorts) >= 2:
            with numpy.errstate(divide="ignore"):
                values = -0.691 + 10 * numpy.log10(shorts)
            low, high = numpy.percentile(values, RANGE_PERCENTILES)
            spread = max(0.0, float(high - low))
        floor = None
        if len(self._levels) * self.block_ms >= FLOOR_MIN_S * 1000:
            floor = float(numpy.percentile(numpy.fromiter(self._levels, dtype=numpy.float64), FLOOR_PERCENTILE))
        self._slow = {"integrated": integrated, "range": spread, "floor": floor}


def _gated(powers, relative_lu: float):
    """The powers that pass BS.1770's absolute gate (-70 LUFS) and a relative gate ``relative_lu`` under the
    mean of those (10 LU for the integrated loudness, 20 LU for the range)."""
    import numpy
    if not len(powers):
        return powers
    with numpy.errstate(divide="ignore"):
        loud = -0.691 + 10 * numpy.log10(powers)
    kept = powers[loud > ABSOLUTE_GATE_LUFS]
    if not len(kept):
        return kept
    gate = loudness_of(float(kept.mean())) - relative_lu
    with numpy.errstate(divide="ignore"):
        return kept[-0.691 + 10 * numpy.log10(kept) > gate]


def meter_file(path, cancel_event=None, rate: int = 48000) -> dict:
    """The Meters panel's reading of a whole file (its first sound stream at 48 kHz stereo, decoded in pieces):
    the same meters live playback shows, for the test against the export's analysis and for a file's floor."""
    ffmpeg, _ffprobe = engine.discover_tools()
    wav = ["-f", "wav"] if str(path).lower().endswith(".wav") else []
    process = proc_guard.popen([ffmpeg, "-hide_banner", "-v", "error", "-nostdin", *wav, "-i", str(path),
                                "-map", "0:a:0", "-vn", "-ac", "2", "-ar", str(rate), "-f", "s16le", "-"],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **engine._process_options())
    analyzer, meter = LevelAnalyzer(rate, 2), LoudnessMeter()
    try:
        while True:
            engine._check_cancel(cancel_event)
            chunk = process.stdout.read(rate * 4 * 5)  # Five seconds at a time.
            if not chunk:
                break
            for block in analyzer.feed(chunk):
                meter.add(block)
        process.wait(timeout=30)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        process.stdout.close()
    return meter.reading()


def loudness_text(lufs: float) -> str:
    """The readout: "-15.8", or "-inf" for silence or nothing playing."""
    return f"{lufs:.1f}" if math.isfinite(lufs) else "-inf"


class _MeterCanvas(QWidget):
    """The drawn part of the Meters panel: the dB scale, the left and right bars with their peak-hold lines and
    clip lights, and the short-term loudness bar (S) with its target line. A click resets the clip lights."""

    def __init__(self, panel: "MetersPanel"):
        super().__init__(panel)
        self.panel = panel
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAccessibleName("Sound meters: left, right and the loudness of the last 3 seconds")
        self.setToolTip(
            "L and R: the peak level of the sound you hear, in dB below full scale (0 dB is the most a file can "
            "hold). The thin line keeps the highest peak for 1.5 seconds. A red light at the top means the sound "
            "reached 0 dB and may crackle: lower it, then click the meter to put the lights out.\n"
            "S: the loudness of the last 3 seconds (LUFS), with the target line.")
        self._font = QFont(self.font())
        self._font.setPointSizeF(7.0)
        metrics = QFontMetricsF(self._font)
        self._scale_width = metrics.horizontalAdvance("-60") + 6
        self._text_height = metrics.height()
        self._zones = [(low, high, QColor(color)) for low, high, color in ZONES]
        self._hold_colors = [QColor(color).lighter(140) for _low, _high, color in ZONES]
        self._colors = {"back": theme_color("surface.sunken"), "well": theme_color("meter.well"),
                        "ink": theme_color("text.muted"), "tick": theme_color("line.strong"),
                        "lit": theme_color("meter.clip"), "unlit": theme_color("meter.unlit"),
                        "loudness": QColor(LOUDNESS_COLOR), "target": QColor(TARGET_COLOR),
                        "floor": theme_color("text.muted")}
        self._static = None  # ((size, pixel ratio), QPixmap) of the parts that never move

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt API
        return QSize(72, 320)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt API
        return QSize(44, 120)

    def layout_rects(self) -> dict:
        """Where everything is drawn: "scale", "bars" (L, R, S), "lights" (L, R), and the top and bottom of 0 dB
        and -60 dB."""
        width, height = self.width(), self.height()
        left, right = self._scale_width, width - 2
        bar = max(3.0, (right - left - 6) / 3)
        top = 2 + 7 + 3
        bottom = max(top + 10, height - 3 - self._text_height)
        xs = (left, left + bar + 2, left + 2 * bar + 6)
        return {"scale": QRectF(0, top, left - 2, bottom - top), "top": top, "bottom": bottom,
                "bars": [QRectF(x, top, bar, bottom - top) for x in xs],
                "lights": [QRectF(x, 2, bar, 7) for x in xs[:2]]}

    def y_for(self, db: float, rects=None) -> float:
        rects = rects or self.layout_rects()
        fraction = (min(0.0, max(FLOOR_DB, db)) - 0.0) / FLOOR_DB
        return rects["top"] + fraction * (rects["bottom"] - rects["top"])

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.MouseButton.LeftButton:
            self.panel.reset_clip_lights()
        super().mousePressEvent(event)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._static = None
        super().resizeEvent(event)

    def _static_layer(self, rects) -> QPixmap:
        """The parts that never move - the background, the scale and its numbers, the empty bars and their letters,
        the unlit clip lights - drawn once per size, so a repaint while playing only fills the bars."""
        ratio = self.devicePixelRatioF()
        if self._static is not None and self._static[0] == (self.size(), ratio):
            return self._static[1]
        colors = self._colors
        pixmap = QPixmap(self.size() * ratio)
        pixmap.setDevicePixelRatio(ratio)
        painter = QPainter(pixmap)
        painter.fillRect(QRectF(0, 0, self.width(), self.height()), colors["back"])
        painter.setFont(self._font)
        top, bottom = rects["top"], rects["bottom"]
        spacing = (bottom - top) / (-FLOOR_DB / TICK_DB)
        every = 1 if spacing >= self._text_height + 1 else 2 if 2 * spacing >= self._text_height + 1 else 5
        for index, db in enumerate(range(0, int(FLOOR_DB) - 1, -TICK_DB)):
            y = self.y_for(db, rects)
            painter.setPen(colors["tick"])
            painter.drawLine(round(rects["scale"].right() - 3), round(y), round(rects["scale"].right()), round(y))
            if index % every == 0:
                painter.setPen(colors["ink"])
                painter.drawText(QRectF(0, y - self._text_height / 2, rects["scale"].right() - 4, self._text_height),
                                 Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, str(db))
        for area in rects["bars"]:
            painter.fillRect(area, colors["well"])
        for light in rects["lights"]:
            painter.fillRect(light, colors["unlit"])
        painter.setPen(colors["ink"])
        for letter, area in zip("LRS", rects["bars"]):
            painter.drawText(QRectF(area.left() - 2, bottom + 1, area.width() + 4, self._text_height),
                             Qt.AlignmentFlag.AlignCenter, letter)
        painter.end()
        self._static = ((self.size(), ratio), pixmap)
        return pixmap

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        panel, colors = self.panel, self._colors
        rects = self.layout_rects()
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._static_layer(rects))
        bottom = rects["bottom"]
        for channel in range(2):
            area = rects["bars"][channel]
            level = panel._bars[channel]
            for low, high, color in self._zones:
                if level > low:
                    upper = self.y_for(min(level, high), rects)
                    painter.fillRect(QRectF(area.left(), upper, area.width(), self.y_for(low, rects) - upper), color)
            hold = panel._holds[channel]
            if hold > FLOOR_DB:
                zone = next(index for index, (low, _high, _c) in reversed(list(enumerate(ZONES))) if hold > low)
                y = self.y_for(hold, rects)
                painter.fillRect(QRectF(area.left(), y - 1, area.width(), 2), self._hold_colors[zone])
            if panel._clipped[channel]:
                painter.fillRect(rects["lights"][channel], colors["lit"])
        area = rects["bars"][2]
        if math.isfinite(panel._loudness) and panel._loudness > FLOOR_DB:
            upper = self.y_for(panel._loudness, rects)
            painter.fillRect(QRectF(area.left(), upper, area.width(), bottom - upper), colors["loudness"])
        target = self.y_for(panel._target, rects)
        painter.fillRect(QRectF(area.left() - 2, target - 1, area.width() + 2, 2), colors["target"])
        floor = panel.floor()
        if floor is not None and floor > FLOOR_DB:  # The background learnt from the quietest parts (row 10).
            y = self.y_for(floor, rects)
            left, right = rects["bars"][0].left(), rects["bars"][1].right()
            painter.fillRect(QRectF(left, y - 0.5, right - left, 1), colors["floor"])
        painter.end()


class MetersPanel(QWidget):
    """The Meters panel: tall stereo meters for live timeline playback, and the short-term loudness.

    Connect LivePlayback.levels to set_levels, LivePlayback.loudness to set_loudness and LivePlayback.meters to
    set_meters (momentary, integrated, range, true peak and the floor line). The bars rise at once and
    fall at 24 dB a second; the peak-hold line keeps the highest peak for 1.5 s, then falls at 20 dB a second. A
    peak at or above -0.1 dBFS lights that channel's red clip light until the meter is clicked. With no levels for
    half a second (not playing, or the sound muted) the meters rest: the bars and lines go and the readout says
    "-inf". Nothing runs while resting, and while playing the panel only repaints when levels arrive."""

    targetChanged = Signal(float)   # the loudness target line (LUFS) the owner chose: -14 or -16

    def __init__(self, parent=None, *, target: float = TARGETS[0]):
        super().__init__(parent)
        self._bars = [FLOOR_DB, FLOOR_DB]
        self._holds = [FLOOR_DB, FLOOR_DB]
        self._hold_since = [0.0, 0.0]
        self._clipped = [False, False]
        self._last_ms = None
        self._loudness = SILENT
        self._target = float(target) if target in TARGETS else TARGETS[0]
        self._resting = True
        self._readout_color = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(2)
        self.canvas = _MeterCanvas(self)
        layout.addWidget(self.canvas, 1)
        self.readout = QLabel(loudness_text(SILENT))
        self.readout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        font = QFont(self.readout.font())
        font.setPointSizeF(10.0)
        font.setBold(True)
        self.readout.setFont(font)
        self.readout.setAccessibleName("Loudness of the last 3 seconds (LUFS)")
        self._readout_tip = ("The loudness of the last 3 seconds you heard, in LUFS: an estimate from the sound "
                             "being played. Sequence > Analyze Audio Levels measures the whole mix exactly.")
        self.readout.setToolTip(self._readout_tip)
        layout.addWidget(self.readout)
        self.unit = QLabel("LUFS")
        self.unit.setProperty("role", "caption")
        self.unit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.unit)
        # Plan v2 section 6.3 row 10: momentary, integrated, loudness range and true peak under the readout.
        self._meters = {"momentary": SILENT, "short_term": SILENT, "integrated": SILENT, "range": 0.0,
                        "true_peak": SILENT, "floor": None}
        self.details = QLabel()
        self.details.setStyleSheet(f"color: {TOKENS['text.muted']};")
        # Never widens the 60 px column (about 40 px at 7 pt on Windows; a wide fallback font may clip a digit).
        self.details.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.details.setAlignment(Qt.AlignmentFlag.AlignCenter)
        small = QFont(self.details.font())
        small.setPointSizeF(7.0)
        self.details.setFont(small)
        self.details.setAccessibleName("Momentary loudness, integrated loudness, loudness range and true peak")
        layout.addWidget(self.details)
        self.target_button = QToolButton()
        self.target_button.setAutoRaise(True)
        self.target_button.setAccessibleName("Loudness target")
        self.target_button.clicked.connect(self._next_target)
        self.target_button.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.target_button, 0, Qt.AlignmentFlag.AlignHCenter)
        self._rest_timer = QTimer(self)
        self._rest_timer.setSingleShot(True)
        self._rest_timer.setInterval(REST_AFTER_MS)
        self._rest_timer.timeout.connect(self.rest)
        self._show_target()
        self._show_readout()
        self._show_details()
        self._fit_details()

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt API
        return QSize(52, 200)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._fit_details()

    # ----- what the window sends
    def set_levels(self, left_db: float, right_db: float, now_ms: float | None = None) -> None:
        """The peaks (dBFS) of the sound heard now; -inf is silence. ``now_ms`` is for tests (default: the clock)."""
        now = time.monotonic() * 1000 if now_ms is None else float(now_ms)
        passed = 0.0 if self._last_ms is None or self._resting else max(0.0, now - self._last_ms)
        for channel, value in enumerate((left_db, right_db)):
            value = min(0.0, float(value)) if not math.isnan(value) else SILENT
            if value >= CLIP_DBFS:
                self._clipped[channel] = True
            fallen = self._bars[channel] - BAR_FALL_DB_PER_S * passed / 1000
            self._bars[channel] = max(FLOOR_DB, value, fallen)
            hold = self._holds[channel]
            if value >= hold:
                self._holds[channel], self._hold_since[channel] = max(FLOOR_DB, value), now
            else:
                falling_from = max(self._hold_since[channel] + PEAK_HOLD_MS, now - passed)
                if now > falling_from:
                    hold -= HOLD_FALL_DB_PER_S * (now - falling_from) / 1000
                self._holds[channel] = max(hold, self._bars[channel])
        self._last_ms = now
        self._resting = False
        self._rest_timer.start()
        self.canvas.update()

    def set_loudness(self, lufs: float) -> None:
        """The short-term loudness (LUFS) of the last 3 s heard; -inf when silent."""
        self._loudness = float(lufs) if not math.isnan(lufs) else SILENT
        self._show_readout()
        self.canvas.update()

    def set_meters(self, reading: dict) -> None:
        """LivePlayback.meters: a LoudnessMeter reading - momentary, short-term, integrated, range, true peak and
        the noise floor of the sound played since playing started."""
        if not isinstance(reading, dict):
            return
        changed_floor = reading.get("floor") != self._meters.get("floor")
        self._meters.update({key: reading[key] for key in self._meters if key in reading})
        self._show_details()
        if changed_floor:
            self.canvas.update()

    def rest(self) -> None:
        """Nothing is playing: the bars and peak lines go and the readout says "-inf". The clip lights stay lit
        until the meter is clicked, so a clip is not missed; the integrated loudness, range, true peak and floor
        of what was just played stay, to be read."""
        self._rest_timer.stop()
        self._bars = [FLOOR_DB, FLOOR_DB]
        self._holds = [FLOOR_DB, FLOOR_DB]
        self._loudness = SILENT
        self._meters.update(momentary=SILENT, short_term=SILENT)
        self._resting = True
        self._last_ms = None
        self._show_readout()
        self._show_details()
        self.canvas.update()

    def reset_clip_lights(self) -> None:
        self._clipped = [False, False]
        self.canvas.update()

    def set_target(self, lufs: float) -> None:
        """The loudness target line: -14 LUFS (Shorts, streaming sites) or -16 LUFS (talks, podcasts)."""
        if float(lufs) not in TARGETS:
            raise ValueError("The loudness target is -14 or -16 LUFS.")
        if float(lufs) != self._target:
            self._target = float(lufs)
            self._show_target()
            self._show_readout()
            self.canvas.update()
            self.targetChanged.emit(self._target)

    # ----- what it shows (for the window and the tests)
    def target(self) -> float:
        return self._target

    def bars(self) -> tuple[float, float]:
        """The levels the bars show (dBFS, -60 at the bottom)."""
        return self._bars[0], self._bars[1]

    def holds(self) -> tuple[float, float]:
        """Where the peak-hold lines are (dBFS)."""
        return self._holds[0], self._holds[1]

    def clipped(self) -> tuple[bool, bool]:
        """Whether each channel's red clip light is lit."""
        return self._clipped[0], self._clipped[1]

    def loudness(self) -> float:
        return self._loudness

    def resting(self) -> bool:
        return self._resting

    def meters(self) -> dict:
        """The last reading: momentary, short_term, integrated (LUFS), range (LU), true_peak (dBTP), floor."""
        return dict(self._meters)

    def floor(self) -> float | None:
        """The background level (dBFS) learnt from the quietest parts heard, drawn as a line on L and R."""
        return self._meters.get("floor")

    def denoise_suggestion(self) -> dict:
        """audio_cleanup.suggest_denoise for the floor heard, judged against the integrated loudness."""
        from audio_cleanup import suggest_denoise
        return suggest_denoise(self.floor(), self._meters.get("integrated"))

    def details_shown(self) -> bool:
        """Whether M, I, LRA and TP show under the readout (a tall enough dock) or only in its tooltip."""
        return not self.details.isHidden()

    # ----- inside
    def _meter_height_with_details(self) -> int:
        """How many pixels the meter (0 to -60 dB) would keep at this height with the four readings shown."""
        layout = self.layout()
        margins = layout.contentsMargins()
        others = (self.readout, self.unit, self.details, self.target_button)
        room = (self.height() - margins.top() - margins.bottom() - layout.spacing() * len(others)
                - sum(widget.sizeHint().height() for widget in others))
        return room - (2 + 7 + 3) - 3 - self.canvas._text_height  # _MeterCanvas.layout_rects: lights, letters.

    def _fit_details(self) -> None:
        """The owner's layout rule: the meter stays tall when docked short. The readings hide (and move to the
        readout's tooltip) when showing them would leave the meter under DETAILS_MIN_METER_PX."""
        show = self._meter_height_with_details() >= DETAILS_MIN_METER_PX
        if show != self.details_shown():
            self.details.setVisible(show)
            self._show_details()

    def _show_details(self) -> None:
        values = self._meters
        peak = values["true_peak"]
        text = (f"M {loudness_text(values['momentary'])}\nI {loudness_text(values['integrated'])}\n"
                f"LRA {float(values['range']):.1f}\nTP {loudness_text(peak)}")
        if text != self.details.text():
            self.details.setText(text)
        tip = ("M: the loudness of the last 0.4 seconds (LUFS). I: the loudness of everything played since you "
               "pressed play (LUFS), measured as the export measures it. LRA: how far loud and quiet parts are "
               "apart (LU). TP: the highest true peak (dBTP); keep it under -1 for the streaming sites.")
        if values["floor"] is not None:
            tip += ("\nThe thin grey line on L and R is the background, learnt from the quietest parts. "
                    + self.denoise_suggestion()["text"])
        if tip != self.details.toolTip():
            self.details.setToolTip(tip)
        readout_tip = self._readout_tip
        if not self.details_shown():  # A short dock: the readings are here (make the panel taller to see them).
            readout_tip += "\n\n" + text.replace("\n", "   ") + "\n" + tip
        if readout_tip != self.readout.toolTip():
            self.readout.setToolTip(readout_tip)

    def _next_target(self) -> None:
        self.set_target(TARGETS[(TARGETS.index(self._target) + 1) % len(TARGETS)])

    def _show_target(self) -> None:
        other = TARGETS[(TARGETS.index(self._target) + 1) % len(TARGETS)]
        self.target_button.setText(f"Target\n{self._target:g}")
        self.target_button.setToolTip(
            f"The orange line on S is the loudness target, {self._target:g} LUFS "
            f"({'Shorts and streaming sites' if self._target == -14 else 'talks and podcasts'}). Click for "
            f"{other:g} LUFS ({'Shorts and streaming sites' if other == -14 else 'talks and podcasts'}).")

    def _show_readout(self) -> None:
        """The number and its colour; the label is only touched when they change (20 times a second while
        playing, restyling it each time would cost more than the meters)."""
        text = loudness_text(self._loudness)
        if text != self.readout.text():
            self.readout.setText(text)
        if not math.isfinite(self._loudness):
            color = TOKENS["text.muted"]
        elif abs(self._loudness - self._target) <= 1.0:
            color = TOKENS["state.ok"]        # On target.
        elif self._loudness > self._target:
            color = TOKENS["state.warning"]   # Louder than the target.
        else:
            color = TOKENS["text.primary"]
        if color != self._readout_color:
            self._readout_color = color
            self.readout.setStyleSheet(f"color: {color};")
