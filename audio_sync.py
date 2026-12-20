"""Sync two clips by their sound (multi-camera, a separate recorder), with clock drift (plan v2 B3, section 6.3).

How it works, in four steps (NumPy; sources are only read):

1. Each clip's used source range (up to 20 minutes) is decoded to 8 kHz mono. A 10 ms loudness envelope (RMS) is
   made of each.
2. The envelopes (as 50 ms averages, which drift does not smear apart) are cross-correlated by FFT at EVERY lag
   where at least half of the shorter recording overlaps (any offset, no +/-30 s limit), as a Pearson correlation
   over each lag's own overlap. The best lag and its value (the "match", 0..1) come out; a second peak almost as
   high elsewhere means the sound repeats, so the answer is "not sure".
3. Drift: the reference is cut into 10 s windows; each window's own lag is found near the global one. A straight
   line through those lags (weighted, outliers dropped) gives how fast the two clocks part (drift). The windows'
   matches on that line become the match when they are higher (a drifting clap track matches well window by
   window, not as a whole).
4. Precision: 4 s windows of the waveforms are compared around that line by GCC-PHAT (a cross-correlation that
   keeps only the timing), with a parabola through the peak: sub-sample (well under 1 ms) lags. A second line
   through these gives the final offset and drift.

sync_by_sound() turns this into the commands that line the target up (clip.speed when the drift is worth
correcting, then clip.move) and a plain sentence ("Moved by 1.234 s; drift 0.05 % - corrected (match 0.93)." or
"Not sure: the two sounds do not match well (match 0.31)."). sync_start_ms() and find_lag_ms() keep their old
names and arguments.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import subprocess

import numpy as np

import media_engine as engine
import proc_guard

RATE = 8000
WINDOW = 80          # 10 ms at 8 kHz: one envelope value.
COARSE = 5           # Kept for callers of the old module (it was the 50 ms coarse step).
MAX_SECONDS = 1200   # The longest stretch of each clip that is read (20 minutes).
MAX_LAG_MS = 30_000  # The old search limit; find_lag_ms now searches every lag unless given one.
MIN_OVERLAP_MS = 2_000
SURE = 0.5           # The lowest match that is trusted.
AMBIGUOUS = 0.03     # A second peak within this much of the best one: the sound repeats.
SMOOTH = 5           # The whole-clip search compares 50 ms averages.
DRIFT_WINDOW_S = 10  # Envelope windows for the drift line.
FINE_WINDOW_S = 4    # Waveform windows for the precise line.
FINE_WINDOWS = 40    # At most this many precise windows.
MAX_DRIFT = 0.01     # Clocks never part by more than 1 %.
SPEED_STEP = 1e-4    # clip.speed keeps four decimals: drift is corrected in steps of 0.01 %.
WORTH_MS = 10        # Drift is corrected when it would move the sound this much over the clip.


def _decode(path, start_ms: int, duration_ms: int, cancel_event=None) -> np.ndarray:
    """The first audio stream over [start, start+duration) as 8 kHz mono samples (float32, -32768..32767)."""
    engine._check_cancel(cancel_event)
    ffmpeg, _ffprobe = engine.discover_tools()
    duration_ms = max(1, min(int(duration_ms), MAX_SECONDS * 1000))
    result = proc_guard.run(
        [ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-ss", engine._seconds(start_ms), "-t",
         engine._seconds(duration_ms), "-i", str(path), "-map", "0:a:0", "-ac", "1", "-ar", str(RATE),
         "-f", "s16le", "-"], capture_output=True, timeout=900, **engine._process_options())
    engine._check_cancel(cancel_event)
    if result.returncode != 0:
        raise engine.MediaError(f"Could not read the sound of {path}.")
    data = result.stdout[:len(result.stdout) // 2 * 2]
    return np.frombuffer(data, dtype="<i2").astype(np.float32)


def _envelope_of(samples: np.ndarray) -> np.ndarray:
    """10 ms RMS values of 8 kHz samples."""
    count = len(samples) // WINDOW
    blocks = np.asarray(samples[:count * WINDOW], dtype=np.float32).reshape(count, WINDOW)
    return np.sqrt(np.mean(np.square(blocks), axis=1, dtype=np.float64))  # 20 minutes: about 40 MB at a time.


def envelope(path, start_ms: int, duration_ms: int, cancel_event=None) -> list[float]:
    """10 ms RMS envelope of the first audio stream over [start, start+duration)."""
    return _envelope_of(_decode(path, start_ms, duration_ms, cancel_event)).tolist()


def _pearson_all(a: np.ndarray, b: np.ndarray, minimum: int) -> tuple[np.ndarray, np.ndarray]:
    """(lags, r): the Pearson correlation of a[i] with b[i + lag] over each lag's own overlap, for every lag whose
    overlap holds at least ``minimum`` values. The products come from one FFT; the means and spreads of each
    overlap from running sums."""
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    na, nb = len(a), len(b)
    minimum = max(1, int(minimum))
    if na < minimum or nb < minimum:
        return np.zeros(0, dtype=np.int64), np.zeros(0)
    a = a - a.mean()
    b = b - b.mean()
    size = 1 << int(np.ceil(np.log2(na + nb)))
    products = np.fft.irfft(np.conj(np.fft.rfft(a, size)) * np.fft.rfft(b, size), size)
    lags = np.arange(-(na - minimum), nb - minimum + 1, dtype=np.int64)
    first = np.maximum(0, -lags)
    last = np.minimum(na, nb - lags)
    count = (last - first).astype(np.float64)
    sum_a, square_a = np.concatenate(([0.0], np.cumsum(a))), np.concatenate(([0.0], np.cumsum(a * a)))
    sum_b, square_b = np.concatenate(([0.0], np.cumsum(b))), np.concatenate(([0.0], np.cumsum(b * b)))
    mean_a = (sum_a[last] - sum_a[first]) / count
    mean_b = (sum_b[last + lags] - sum_b[first + lags]) / count
    var_a = (square_a[last] - square_a[first]) / count - mean_a * mean_a
    var_b = (square_b[last + lags] - square_b[first + lags]) / count - mean_b * mean_b
    product = products[lags % size] / count
    scale = np.sqrt(np.maximum(var_a, 0) * np.maximum(var_b, 0))
    floor = 1e-9 * max(float(np.mean(a * a)), float(np.mean(b * b)), 1e-12)
    r = np.where(scale > floor, (product - mean_a * mean_b) / np.where(scale > floor, scale, 1.0), -1.0)
    return lags, np.clip(r, -1.0, 1.0)


def _parabola(values: np.ndarray, index: int) -> float:
    """Where the peak at ``index`` really lies, between samples (a parabola through it and its neighbours)."""
    if 0 < index < len(values) - 1:
        left, middle, right = float(values[index - 1]), float(values[index]), float(values[index + 1])
        bend = left - 2 * middle + right
        if bend < 0:
            return index + max(-0.5, min(0.5, 0.5 * (left - right) / bend))
    return float(index)


def _global_lag(a, b, max_lag=None) -> tuple[float, float, float, int]:
    """(lag in envelope values with a fraction, match r, the best match more than 0.5 s away, whole lag)."""
    minimum = max(MIN_OVERLAP_MS // 10, min(len(a), len(b)) // 2)
    lags, r = _pearson_all(a, b, minimum)
    if max_lag is not None and len(lags):
        keep = np.abs(lags) <= max_lag
        lags, r = lags[keep], r[keep]
    if not len(lags):
        raise ValueError("The clips do not overlap enough in time to compare their sound.")
    best = int(np.argmax(r))
    away = np.abs(lags - lags[best]) > 50
    second = float(np.max(r[away])) if np.any(away) else -1.0
    return float(lags[0]) + _parabola(r, best), float(r[best]), second, int(lags[best])


def find_lag_ms(reference, target, *, max_lag_ms=None) -> tuple[int, float]:
    """(lag, confidence r): target envelope index = reference index + lag/10 ms for the same sound, searched over
    every lag (or within +/-max_lag_ms). The overlap must cover at least half of the shorter recording (no
    edge-only matches)."""
    limit = None if max_lag_ms is None else int(max_lag_ms) // 10
    _lag, score, _second, whole = _global_lag(reference, target, limit)
    return whole * 10, score


def _fit_line(points, weights, tolerance: float) -> tuple[float, float, int]:
    """(intercept, slope, points kept): a weighted straight line through (x, y), dropping points further than
    ``tolerance`` (or three times the typical miss) from it, twice."""
    x = np.array([p[0] for p in points], dtype=np.float64)
    y = np.array([p[1] for p in points], dtype=np.float64)
    w = np.array(weights, dtype=np.float64)
    keep = np.ones(len(x), dtype=bool)
    intercept, slope = float(np.median(y)), 0.0
    for _round in range(3):
        if keep.sum() >= 2 and np.ptp(x[keep]) > 0:
            slope, intercept = np.polyfit(x[keep], y[keep], 1, w=np.sqrt(w[keep]))
        elif keep.sum() >= 1:
            intercept, slope = float(np.average(y[keep], weights=w[keep])), 0.0
        misses = np.abs(y - (intercept + slope * x))
        typical = float(np.median(misses[keep])) if keep.any() else 0.0
        keep = misses <= max(tolerance, 3 * typical)
    return float(intercept), float(slope), int(keep.sum())


def _gcc_phat(x: np.ndarray, y: np.ndarray, reach: int) -> tuple[float, float]:
    """(k, sharpness): y[j + k] matches x[j] best at k (0..2*reach, with a fraction); y is x's stretch with
    ``reach`` extra samples on each side. Sharpness is the peak against the typical value (above about 8 is a
    clear match)."""
    size = 1 << int(np.ceil(np.log2(len(x) + len(y))))
    spectrum = np.conj(np.fft.rfft(x, size)) * np.fft.rfft(y, size)
    spectrum /= np.abs(spectrum) + 1e-9
    values = np.fft.irfft(spectrum, size)[:2 * reach + 1]
    best = int(np.argmax(values))
    typical = float(np.median(np.abs(values))) + 1e-12
    return _parabola(values, best), float(values[best]) / typical


@dataclass
class Analysis:
    """How the target's sound lines up with the reference's: target time = lag + reference time * (1 + drift),
    both in ms from each clip's In point."""
    lag_ms: float
    drift: float
    confidence: float
    ambiguous: bool
    overlap_ms: tuple[float, float]  # The reference times (ms from its In) both recordings hold.
    precise: int = 0                 # How many waveform windows agreed on the precise line.


def analyse(reference: np.ndarray, target: np.ndarray, cancel_event=None) -> Analysis:
    """Line up two 8 kHz recordings of the same moment (see the module's description)."""
    a, b = _envelope_of(reference), _envelope_of(target)
    # The whole-clip search uses 50 ms averages: with drift a short sound (a clap) lands a little later each time,
    # and the averages still overlap where single 10 ms values would not.
    smooth = np.ones(SMOOTH) / SMOOTH
    lag, score, second, _whole = _global_lag(np.convolve(a, smooth, "same"), np.convolve(b, smooth, "same"))
    ambiguous = second >= score - AMBIGUOUS
    first_u, last_u = max(0.0, -lag), min(float(len(a)), len(b) - lag)
    span = last_u - first_u
    intercept, slope = lag, 0.0
    # Step 3: the drift line through the envelope windows; their matches (drift no longer smears them) are the
    # match of the whole when there are enough of them.
    window = DRIFT_WINDOW_S * 100
    if span >= 2 * window:
        reach = int(MAX_DRIFT * span) + 20
        points, weights, curves = [], [], []
        for start in range(int(np.ceil(first_u)), int(last_u) - window + 1, window // 2):
            engine._check_cancel(cancel_event)
            low = max(0, int(round(start + lag)) - reach)
            high = min(len(b), int(round(start + lag)) + window + reach)
            lags, r = _pearson_all(a[start:start + window], b[low:high], window)
            if not len(lags):
                continue
            curves.append((start, low + int(lags[0]) - start, r))
            best = int(np.argmax(r))
            if r[best] >= SURE:
                points.append((start + window / 2, low + lags[0] + _parabola(r, best) - start))
                weights.append(float(r[best]))
        if len(points) >= 3:
            intercept, slope, _kept = _fit_line(points, weights, 2.0)
            if abs(slope) > MAX_DRIFT:
                intercept, slope = lag, 0.0
        # Each window's match ON the line (+/-10 ms): high only when the windows agree on one drifting offset.
        on_line = []
        for start, first_lag, r in curves:
            index = int(round(intercept + slope * (start + window / 2))) - first_lag
            if 0 <= index < len(r):
                on_line.append(float(np.max(r[max(0, index - 1):index + 2])))
        if len(on_line) >= 3:
            score = max(score, float(np.median(on_line)))
    # Step 4: the precise line through 4 s waveform windows, around the envelope line.
    fine, reach = FINE_WINDOW_S * RATE, int(0.03 * RATE)
    first_s, last_s = int(np.ceil(first_u * WINDOW)), int(last_u * WINDOW) - fine
    precise = 0
    if last_s >= first_s and score >= SURE:
        count = max(1, min(FINE_WINDOWS, (last_s - first_s) // fine + 1))
        starts = np.linspace(first_s, last_s, count).astype(np.int64) if count > 1 else np.array([first_s])
        points, weights = [], []
        for start in starts:
            engine._check_cancel(cancel_event)
            centre = start + fine / 2
            expected = (intercept + slope * centre / WINDOW) * WINDOW
            low = int(round(start + expected)) - reach
            if low < 0 or low + fine + 2 * reach > len(target):
                continue
            x = reference[start:start + fine].astype(np.float64)
            y = target[low:low + fine + 2 * reach].astype(np.float64)
            if not x.any() or not y.any():
                continue
            k, sharpness = _gcc_phat(x, y, reach)
            if sharpness >= 8:
                points.append((centre, low + k - start))
                weights.append(min(sharpness, 100.0))
        if points:
            if len(points) >= 3:
                fine_intercept, fine_slope, precise = _fit_line(points, weights, 0.002 * RATE)
            else:  # Too few for a line: the precise offset, the envelope's drift.
                fine_intercept = float(np.average([p[1] - slope * p[0] for p in points], weights=weights))
                fine_slope, precise = slope, len(points)
            if abs(fine_slope) <= MAX_DRIFT:
                intercept, slope = fine_intercept / WINDOW, fine_slope
    return Analysis(intercept * 10.0, slope, score, ambiguous, (first_u * 10.0, last_u * 10.0), precise)


@dataclass
class SyncResult:
    """What Sync by Sound found and what it would change. ``commands`` (clip.speed, then clip.move) are run as
    ONE undo step; they are empty when the answer is not sure or nothing needs to change."""
    sure: bool
    message: str
    confidence: float
    start_ms: int = 0
    speed: float = 1.0
    offset_ms: float = 0.0
    drift: float = 0.0
    lag_ms: float = 0.0
    commands: list = field(default_factory=list)


def _clips(project, reference_id: str, target_id: str):
    if reference_id == target_id:
        raise ValueError("Choose two different clips.")
    clips = [project.clip(reference_id), project.clip(target_id)]
    for clip in clips:
        source = project.source(clip.source_id)
        if clip.is_group or not source.has_audio:
            raise ValueError(f"'{clip.label or source.name}' has no sound to sync by.")
    if getattr(clips[0], "speed", 1.0) != 1.0:
        raise ValueError("Sync by sound needs the reference clip at 100% speed.")
    if abs(getattr(clips[1], "speed", 1.0) - 1.0) > MAX_DRIFT:
        raise ValueError("Sync by sound needs clips at 100% speed.")
    return clips


def _measure(project, reference, target, cancel_event=None) -> Analysis:
    recordings = [_decode(project.source(clip.source_id).path, clip.in_ms, clip.out_ms - clip.in_ms, cancel_event)
                  for clip in (reference, target)]
    return analyse(*recordings, cancel_event=cancel_event)


def _not_sure(analysis: Analysis) -> str:
    if analysis.ambiguous and analysis.confidence >= SURE:
        return (f"Not sure: the sound repeats, so it matches in more than one place (match "
                f"{analysis.confidence:.2f}). Nothing was moved. Choose clips with speech or a clap in them.")
    return (f"Not sure: the two sounds do not match well (match {analysis.confidence:.2f}). Nothing was moved. "
            "Check that both clips recorded the same moment.")


def _start_for(reference, analysis: Analysis, speed: float) -> float:
    """The target's timeline start (ms, with a fraction) at ``speed`` that lines the sound up best in the middle of
    the part both recordings hold."""
    middle = sum(analysis.overlap_ms) / 2
    target_time = analysis.lag_ms + middle * (1 + analysis.drift)
    return reference.start_ms + middle - target_time / speed


def sync_by_sound(project, reference_id: str, target_id: str, cancel_event=None) -> SyncResult:
    """Line the target clip's sound up with the reference clip's, correcting clock drift with the clip's speed
    when it would matter. Blocking (the window runs it in a worker); nothing is changed here."""
    reference, target = _clips(project, reference_id, target_id)
    analysis = _measure(project, reference, target, cancel_event)
    if analysis.confidence < SURE or analysis.ambiguous:
        return SyncResult(False, _not_sure(analysis), analysis.confidence, target.start_ms, target.speed, 0.0,
                          analysis.drift, analysis.lag_ms)
    span = target.out_ms - target.in_ms
    worth = abs(analysis.drift) * span >= WORTH_MS and abs(analysis.drift) >= SPEED_STEP / 2
    speed = round(1 + analysis.drift, 4) if worth else 1.0
    precise_start = _start_for(reference, analysis, speed)
    start = int(round(precise_start))
    if start < 0:
        raise ValueError(f"The target would start {-start} ms before the timeline start. Move the reference "
                         "later first.")
    offset = precise_start - target.start_ms
    percent = analysis.drift * 100
    if worth:
        drift_text = f"drift {percent:.2f} % - corrected"
    elif abs(percent) >= 0.005:
        drift_text = f"drift {percent:.2f} % - too small to matter"
    else:
        drift_text = "no drift"
    commands = []
    if abs(speed - target.speed) > 1e-9:
        commands.append(("clip.speed", {"clip_id": target.id, "speed": speed}))
    if start != target.start_ms:
        commands.append(("clip.move", {"clip_id": target.id, "start_ms": start}))
    if commands:
        message = f"Moved by {offset / 1000:.3f} s; {drift_text} (match {analysis.confidence:.2f})."
    else:
        message = f"Already in sync; {drift_text} (match {analysis.confidence:.2f})."
    return SyncResult(True, message, analysis.confidence, start, speed, offset, analysis.drift, analysis.lag_ms,
                      commands)


def sync_start_ms(project, reference_id: str, target_id: str, cancel_event=None) -> tuple[int, float]:
    """New timeline start for the target (at its present speed) so its sound lines up with the reference, and the
    match. Refused when the answer is not sure."""
    reference, target = _clips(project, reference_id, target_id)
    analysis = _measure(project, reference, target, cancel_event)
    if analysis.confidence < SURE or analysis.ambiguous:
        raise ValueError(_not_sure(analysis).replace("Nothing was moved.", "No clear common sound was found."))
    start = int(round(_start_for(reference, analysis, target.speed)))
    if start < 0:
        raise ValueError(f"The target would start {-start} ms before the timeline start. Move the reference "
                         "later first.")
    return start, analysis.confidence
