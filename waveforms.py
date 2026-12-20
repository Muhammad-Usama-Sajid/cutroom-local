"""Audio waveform peaks for timeline clips: computed off the UI thread, cached.

Peaks are the maximum absolute amplitude of the first audio stream, mixed to
mono at 2 kHz, in 100 buckets per second, scaled to 0..255. They are drawn on
clips only (display); they never affect project data or rendering. The cache
lives in <cache>/waveforms, keyed by the file version (path, file id, ctime,
mtime, size), bounded to MAX_FILES entries; source media is only read.

Plan v2 B4 (section 6.1, "waveform pyramid"): the same pass also keeps each
bucket's signed minimum and maximum (<key>.minmax beside <key>.peaks) and
``Pyramid`` folds them into levels of 10 ms x 4**k per bin, so the timeline
reads at most a few bins per pixel at any zoom and never loses a peak when it
is zoomed out (it used to sample one 10 ms bucket per pixel). The samples are
reduced with NumPy; FFmpeg's decoding is most of the time (a 2-hour AAC talk:
about 12 s in all on the owner's laptop). ``partial`` hands the peaks read so far
to a caller every PARTIAL_SECONDS of sound (the first 5 minutes after about 1 s),
so a long recording can be drawn while it is still being read.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess

import numpy as np

import media_engine as engine
from frame_identity import file_version
import proc_guard

SAMPLE_RATE = 2000
BUCKETS_PER_SECOND = 100
BUCKET_MS = 1000 // BUCKETS_PER_SECOND
MAX_FILES = 512
LEVEL_FACTOR = 4  # Each pyramid level holds the min / max of 4 bins of the level below.
PARTIAL_SECONDS = 300  # ``partial`` is called after every 5 minutes of sound read.
READ_BYTES = 1 << 18  # Read from FFmpeg in pieces of 256 KB (65 s of 2 kHz sound).


class Peaks(bytes):
    """The 0..255 peak bytes (as before: the Source monitor and older callers read them as bytes) carrying their
    ``pyramid`` (signed min / max levels) for the timeline."""

    pyramid: "Pyramid"

    def __new__(cls, peaks: bytes, pyramid: "Pyramid | None" = None):
        value = super().__new__(cls, peaks)
        value.pyramid = pyramid if pyramid is not None else Pyramid.from_peaks(peaks)
        return value


class Pyramid:
    """Signed min / max (-128..127) of the sound in levels: level k has one bin per BUCKET_MS * 4**k ms."""

    def __init__(self, mins, maxs):
        mins, maxs = np.asarray(mins, np.int8), np.asarray(maxs, np.int8)
        if mins.shape != maxs.shape or mins.ndim != 1:
            raise ValueError("The waveform's minimum and maximum lists differ in length.")
        self.levels = [(mins, maxs)]
        while len(self.levels[-1][0]) > 1:
            low, high = self.levels[-1]
            pad = (-len(low)) % LEVEL_FACTOR  # A short last group: padded with values that change nothing.
            if pad:
                low = np.concatenate([low, np.full(pad, 127, np.int8)])
                high = np.concatenate([high, np.full(pad, -128, np.int8)])
            self.levels.append((low.reshape(-1, LEVEL_FACTOR).min(axis=1),
                                high.reshape(-1, LEVEL_FACTOR).max(axis=1)))

    @classmethod
    def from_peaks(cls, peaks: bytes) -> "Pyramid":
        """A symmetric pyramid from 0..255 peak bytes (peaks cached before the min / max were kept)."""
        high = (np.frombuffer(bytes(peaks), np.uint8).astype(np.int16) * 127 + 127) // 255
        return cls(-high, high)

    def __len__(self) -> int:
        return len(self.levels[0][0])

    @staticmethod
    def bin_ms(level: int) -> int:
        return BUCKET_MS * LEVEL_FACTOR ** level

    def level_for(self, ms_per_pixel: float) -> int:
        """The coarsest level whose bins are not wider than one pixel (level 0 when zoomed in further)."""
        level = 0
        while level + 1 < len(self.levels) and self.bin_ms(level + 1) <= ms_per_pixel:
            level += 1
        return level

    def columns(self, start_ms: float, ms_per_pixel: float, count: int, level: int | None = None):
        """(mins, maxs, valid) for ``count`` pixels, pixel i covering source time [start_ms + i*ms_per_pixel,
        start_ms + (i+1)*ms_per_pixel): the min / max of every bin of the level that the pixel touches (a pixel
        narrower than a bin takes its bin). ``valid`` is False for pixels outside the sound."""
        count = max(0, int(count))
        if level is None:
            level = self.level_for(ms_per_pixel)
        low, high = self.levels[level]
        size = len(low)
        if not size or not count:
            empty = np.zeros(count, np.int8)
            return empty, empty.copy(), np.zeros(count, bool)
        edges = start_ms + np.arange(count + 1, dtype=np.float64) * ms_per_pixel
        bins = np.floor(edges / self.bin_ms(level)).astype(np.int64)
        first, last = bins[:-1], np.maximum(bins[1:], bins[:-1] + 1)
        valid = (first >= 0) & (first < size) & (edges[:-1] >= 0)
        first, last = np.clip(first, 0, size - 1), np.clip(last, 1, size)
        last = np.maximum(last, first + 1)
        # reduceat over [first, last) pairs; one extra element so ``last`` may be the end of the list.
        order = np.empty(2 * count, np.int64)
        order[0::2], order[1::2] = first, last
        mins = np.minimum.reduceat(np.append(low, np.int8(0)), order)[0::2]
        maxs = np.maximum.reduceat(np.append(high, np.int8(0)), order)[0::2]
        return np.where(valid, mins, 0), np.where(valid, maxs, 0), valid

    def to_bytes(self) -> bytes:
        """The level-0 min and max, interleaved (the .minmax cache file)."""
        both = np.empty(2 * len(self), np.int8)
        both[0::2], both[1::2] = self.levels[0]
        return both.tobytes()

    @classmethod
    def from_bytes(cls, data: bytes) -> "Pyramid":
        both = np.frombuffer(data, np.int8)
        if len(both) % 2:
            raise ValueError("A damaged waveform cache file.")
        return cls(both[0::2], both[1::2])


def _key(path) -> str:
    return hashlib.sha256(json.dumps(file_version(path)).encode("utf-8")).hexdigest()


def cached_peaks(cache_dir: Path, path) -> bytes | None:
    target = Path(cache_dir) / f"{_key(path)}.peaks"
    try:
        peaks = target.read_bytes()
    except OSError:
        return None
    try:
        pyramid = Pyramid.from_bytes(target.with_suffix(".minmax").read_bytes())
        if len(pyramid) != len(peaks):
            pyramid = None
    except (OSError, ValueError):
        pyramid = None  # Peaks cached before the pyramid: drawn from the peaks (symmetric).
    return Peaks(peaks, pyramid)


def _reduce(samples: np.ndarray, per_bucket: int):
    """Peak bytes, minimums and maximums of whole buckets of int16 samples."""
    buckets = samples.reshape(-1, per_bucket).astype(np.int32)
    low, high = buckets.min(axis=1), buckets.max(axis=1)
    peaks = np.minimum(255, np.maximum(-low, high) * 255 // 32767).astype(np.uint8)
    return peaks, (low >> 8).astype(np.int8), (high >> 8).astype(np.int8)


def compute_pyramid(path, cancel_event=None, partial=None) -> Peaks:
    """Blocking (worker thread): decode audio once and reduce to peaks and their pyramid. ``partial(peaks)`` is
    called with the Peaks read so far after every PARTIAL_SECONDS of sound (not after the last part)."""
    ffmpeg, _ = engine.discover_tools()
    process = proc_guard.popen([ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-i", str(path),
                                "-map", "0:a:0", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-"],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **engine._process_options())
    per_bucket = SAMPLE_RATE // BUCKETS_PER_SECOND
    parts: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
    pending = b""
    buckets = reported = 0
    try:
        while True:
            engine._check_cancel(cancel_event)
            chunk = process.stdout.read(READ_BYTES)
            if not chunk:
                break
            pending += chunk
            usable = len(pending) - len(pending) % (2 * per_bucket)
            if usable:
                parts.append(_reduce(np.frombuffer(pending[:usable], "<i2"), per_bucket))
                buckets += usable // (2 * per_bucket)
            pending = pending[usable:]
            if partial is not None and buckets - reported >= PARTIAL_SECONDS * BUCKETS_PER_SECOND:
                reported = buckets
                partial(_join(parts))
        if process.wait() and not buckets:
            raise engine.MediaError("No audio stream could be read for the waveform.")
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(5)
        process.stdout.close()
    return _join(parts)


def _join(parts) -> Peaks:
    if not parts:
        return Peaks(b"", Pyramid([], []))
    peaks, low, high = (np.concatenate(column) for column in zip(*parts))
    return Peaks(peaks.tobytes(), Pyramid(low, high))


def compute_peaks(path, cancel_event=None) -> bytes:
    """Blocking (worker thread): decode audio once and reduce to peak bytes (with their pyramid)."""
    return compute_pyramid(path, cancel_event)


def load_or_compute(cache_dir: Path, path, cancel_event=None, partial=None) -> bytes:
    cache_dir = Path(cache_dir)
    cached = cached_peaks(cache_dir, path)
    if cached is not None:
        return cached
    key_before = _key(path)
    peaks = compute_pyramid(path, cancel_event, partial)
    if _key(path) != key_before:
        raise engine.RenderCancelled("The media changed while its waveform was read.")
    cache_dir.mkdir(parents=True, exist_ok=True)
    for suffix, data in ((".minmax", peaks.pyramid.to_bytes()), (".peaks", bytes(peaks))):
        temporary = cache_dir / f".{key_before}{suffix}.tmp"
        temporary.write_bytes(data)
        os.replace(temporary, cache_dir / f"{key_before}{suffix}")
    files = sorted(cache_dir.glob("*.peaks"), key=lambda p: p.stat().st_mtime_ns, reverse=True)
    for stale in files[MAX_FILES:]:
        stale.unlink(missing_ok=True)
        stale.with_suffix(".minmax").unlink(missing_ok=True)
    return peaks
