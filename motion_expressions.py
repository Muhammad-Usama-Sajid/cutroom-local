"""Keyframe generators that stand in for After Effects expressions: wiggle, bounce, repeat.

Nothing is evaluated at render time; each generator writes ordinary keyframes
(Editor.replace_keyframes, one undo), so the exact renderer, the live preview,
exports and the keyframe strip all see plain animation. Times are effect-clock
milliseconds (clip-local time + effect_offset_ms), like every other key.
"""

from __future__ import annotations

import math
import random

from effects import EFFECT_SPECS, MAX_KEYFRAMES


def _grid(start_ms: int, duration_ms: int, fps) -> list[int]:
    """Key times on the sequence frame grid from start to start + duration (inclusive end)."""
    period = 1000 / float(fps)
    count = max(1, int(round(duration_ms / period)))
    step = max(1, math.ceil((count + 1) / (MAX_KEYFRAMES - 1)))
    times = [start_ms + round(index * period) for index in range(0, count + 1, step)]
    if times[-1] != start_ms + round(count * period):
        times.append(start_ms + round(count * period))
    return times


def _clamp(kind: str, parameter: str, value: float) -> float:
    low, high = EFFECT_SPECS[kind]["ranges"][parameter]
    return max(low, min(high, value))


def wiggle_keys(kind: str, parameter: str, base: float, *, start_ms: int, duration_ms: int, fps, amplitude: float,
                frequency: float, seed: int = 1, octaves: int = 2) -> list[tuple[int, float]]:
    """AE-style wiggle(frequency, amplitude): smooth random motion around ``base``.

    Summed smooth noise (cosine-interpolated random values at ``frequency`` per
    second plus a half-amplitude octave at double frequency), deterministic per
    seed, clamped to the parameter's range."""
    if amplitude < 0 or frequency <= 0:
        raise ValueError("Wiggle needs a positive frequency and a non-negative amplitude.")
    generator = random.Random(int(seed))
    layers = []
    octaves = max(1, int(octaves))
    total_gain = sum(0.5 ** octave for octave in range(octaves))  # The octaves together never exceed the amplitude.
    for octave in range(octaves):
        rate = frequency * (2 ** octave)
        count = int(math.ceil(duration_ms / 1000 * rate)) + 3
        layers.append((rate, amplitude * (0.5 ** octave) / total_gain, [generator.uniform(-1, 1) for _ in range(count)]))
    keys = []
    for time_ms in _grid(start_ms, duration_ms, fps):
        seconds = (time_ms - start_ms) / 1000
        value = base
        for rate, gain, noise in layers:
            position = seconds * rate
            index = int(position)
            fraction = position - index
            smooth = (1 - math.cos(fraction * math.pi)) / 2
            value += gain * (noise[index] * (1 - smooth) + noise[index + 1] * smooth)
        keys.append((time_ms, round(_clamp(kind, parameter, value), 4)))
    return keys


def bounce_keys(kind: str, parameter: str, rest: float, *, start_ms: int, duration_ms: int, fps, drop: float,
                bounces: int = 4, damping: float = 0.55) -> list[tuple[int, float]]:
    """A drop onto ``rest`` with ``bounces`` rebounds, each ``damping`` times the last.

    ``drop`` is the starting offset (e.g. -300 px above for y); the bounces
    share the duration in proportion to sqrt(height) like a real ball. Keys
    hold ``rest`` after the last bounce."""
    if bounces < 0 or not 0 < damping < 1 or duration_ms <= 0:
        raise ValueError("Bounce needs a duration, 0 or more bounces and damping between 0 and 1.")
    heights = [abs(drop)] + [abs(drop) * damping ** number for number in range(1, bounces + 1)]
    weights = [math.sqrt(height) for height in heights]
    weights[0] /= 2  # The first fall is half a bounce (no rise).
    total_weight = sum(weights) or 1.0
    spans = [duration_ms * weight / total_weight for weight in weights]
    sign = 1 if drop >= 0 else -1
    keys = []
    for time_ms in _grid(start_ms, duration_ms, fps):
        elapsed = time_ms - start_ms
        value = rest
        cursor = 0.0
        for number, (height, span) in enumerate(zip(heights, spans)):
            if elapsed <= cursor + span or number == len(spans) - 1 and elapsed <= cursor + span + 1e-9:
                local = (elapsed - cursor) / span if span else 1.0
                if number == 0:
                    value = rest + sign * height * (1 - local * local)        # Falling: ease in.
                else:
                    value = rest + sign * height * 4 * local * (1 - local)   # Arc: up and down.
                break
            cursor += span
        keys.append((time_ms, round(_clamp(kind, parameter, value), 4)))
    keys[-1] = (keys[-1][0], round(_clamp(kind, parameter, rest), 4))
    return keys


def repeat_keys(keys: list, *, times: int, pingpong: bool = False) -> list[tuple[int, float]]:
    """Loop a keyframe span ``times`` more times after itself (optionally alternating direction)."""
    if not keys or len(keys) < 2:
        raise ValueError("Repeat needs at least two keyframes.")
    if times < 1 or times > 200:
        raise ValueError("Repeat between 1 and 200 times.")
    ordered = sorted((int(time_ms), float(value)) for time_ms, value in keys)
    first, last = ordered[0][0], ordered[-1][0]
    span = last - first
    if span <= 0:
        raise ValueError("The keyframes must cover a span of time.")
    merged = dict(ordered)
    for cycle in range(1, times + 1):
        offset = first + cycle * span
        backwards = pingpong and cycle % 2 == 1
        for time_ms, value in ordered:
            local = (last - time_ms) if backwards else (time_ms - first)
            merged.setdefault(offset + local, value)  # Shared boundary keys are kept once.
    result = sorted(merged.items())
    if len(result) > MAX_KEYFRAMES:
        raise ValueError("Too many keyframes; repeat fewer times.")
    return result
