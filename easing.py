"""Validated cubic easing shared by property sampling and FFmpeg expressions, and the motion helpers of plan
version 2 B6 (section 6.5 rows 3-4): overshoot curves (Y handles outside 0..1), the named motion presets (Enter,
Exit, Move, Back-out), a spring generator (stiffness / damping / mass, the closed form of a damped oscillator,
sampled on the sequence's frame grid) and a stagger generator (one offset per layer).

A curve is [x1, y1, x2, y2]: the two handles of a cubic Bezier from (0, 0) to (1, 1). The X handles stay in 0..1
(time only runs forward); the Y handles may leave 0..1, which makes the value pass its target and come back
(a "back-out" landing) or pull back before it goes (a "back-in" anticipation). Keyframes, motion templates,
the curve editor and FFmpeg's expressions all read the same curve through progress() and expression().
"""
from fractions import Fraction
import math
import random

PRESETS = {"Linear": [1/3, 1/3, 2/3, 2/3], "Ease": [.25, .1, .25, 1],
           "Ease In": [.42, 0, 1, 1], "Ease Out": [0, 0, .58, 1],
           "Ease In / Out": [.42, 0, .58, 1]}
# Overshoot curves (row 3). "Back Out" lands 10 % past the target and settles (CSS's ease-out-back); "Back In"
# pulls back first; "Back In / Out" does both. The curve editor's spin boxes stop at 0..1 today, so these are kept
# apart from PRESETS (its combo) until that dialog draws points outside the square.
OVERSHOOT_PRESETS = {"Back Out": [.34, 1.56, .64, 1], "Back In": [.36, 0, .66, -.56],
                     "Back In / Out": [.68, -.6, .32, 1.6]}
Y_REACH = 4.0  # A Y handle may go this far below 0 or above 1 (CSS allows any value; this keeps overshoots sane).
ITERATIONS = 24

# The named motion presets (row 4): a curve and a natural length. Usable on keyframes (Editor.apply_motion_preset,
# command keyframe.motion_preset), in motion templates (motion_templates.preset_transition) and in Draw On.
MOTION_PRESETS = {
    "Enter": {"curve": [.22, 1.2, .36, 1], "duration_ms": 450,
              "words": "comes in fast and lands with a small overshoot (for titles and layers that appear)"},
    "Exit": {"curve": [.6, -.28, .74, .05], "duration_ms": 350,
             "words": "pulls back a little, then leaves fast (for layers that go away)"},
    "Move": {"curve": [.65, 0, .35, 1], "duration_ms": 500,
             "words": "glides: starts and stops softly, fast in the middle (for a layer that changes place or size)"},
    "Back-out": {"curve": [.34, 1.56, .64, 1], "duration_ms": 600,
                 "words": "overshoots clearly and settles back (a playful landing)"},
}
# Spring presets: (stiffness, damping, mass). Stiffness pulls to the target, damping takes the bounce away.
SPRING_PRESETS = {"Gentle": (120.0, 20.0, 1.0), "Snappy": (300.0, 30.0, 1.0), "Bouncy": (180.0, 10.0, 1.0),
                  "Stiff": (500.0, 45.0, 1.0)}
SPRING_SETTLE = 0.001       # The spring has settled when its swing is this share of the start distance.
SPRING_MAX_MS = 10_000      # A very loose spring is cut here.
STAGGER_ORDERS = ("forward", "reverse", "centre", "edges", "random")


def validate_curve(curve):
    if not isinstance(curve, list) or len(curve) != 4 or any(type(v) not in (int, float) or not math.isfinite(v)
                                                             for v in curve):
        raise ValueError("An easing curve needs four finite control coordinates.")
    if not (0 <= curve[0] <= 1 and 0 <= curve[2] <= 1):
        raise ValueError("An easing curve's X handles stay from 0 to 1 (time runs forward).")
    if not (-Y_REACH <= curve[1] <= 1 + Y_REACH and -Y_REACH <= curve[3] <= 1 + Y_REACH):
        raise ValueError(f"An easing curve's Y handles stay from {-Y_REACH:g} to {1 + Y_REACH:g} (overshoot).")


def overshoots(curve) -> bool:
    """True when the curve's value leaves 0..1 somewhere (a Y handle outside 0..1)."""
    return not (0 <= curve[1] <= 1 and 0 <= curve[3] <= 1)


def bezier(t, a, b):
    return 3*(1-t)*(1-t)*t*a + 3*(1-t)*t*t*b + t*t*t


def progress(unit, curve):
    if curve[0] == curve[1] and curve[2] == curve[3]:
        return min(1.0, max(0.0, unit))
    if unit <= 0:
        return 0.0
    if unit >= 1:
        return 1.0
    low, high = 0.0, 1.0
    for _ in range(ITERATIONS):
        middle = (low+high)/2
        value = bezier(middle, curve[0], curve[2])
        if value == unit:
            return bezier(middle, curve[1], curve[3])
        if value < unit:
            low = middle
        else:
            high = middle
    return bezier((low+high)/2, curve[1], curve[3])


def expression(unit, curve, literal):
    """Bounded AVExpr loop, not an unbounded/unrolled user expression.

    Registers 2..6 are scratch. Transform coordinate registers 0/1 remain intact.
    Each call initializes all scratch state; no pixels/threads share curve state.
    """
    if curve[0] == curve[1] and curve[2] == curve[3]:
        return unit
    def b(a, c):
        return f"(3*(1-ld(4))*(1-ld(4))*ld(4)*({literal(a)})+3*(1-ld(4))*ld(4)*ld(4)*({literal(c)})+ld(4)*ld(4)*ld(4))"
    solve = (f"st(2,0);st(3,1);st(5,0);while(lt(ld(5),{ITERATIONS}),"
             f"st(4,(ld(2)+ld(3))/2);st(6,{b(curve[0],curve[2])});"
             f"if(eq(ld(6),{unit}),st(2,ld(4));st(3,ld(4));st(5,{ITERATIONS}),"
             f"if(lt(ld(6),{unit}),st(2,ld(4)),st(3,ld(4))));"
             f"st(5,ld(5)+1));st(4,(ld(2)+ld(3))/2);{b(curve[1],curve[3])}")
    return f"if(lte({unit},0),0,if(gte({unit},1),1,({solve})))"


# ----------------------------------------------------------------------------- named motion presets (row 4)
def preset_curve(name: str) -> list[float]:
    """The curve of a motion preset (MOTION_PRESETS), an overshoot preset or a plain preset, by name."""
    for table in (MOTION_PRESETS, OVERSHOOT_PRESETS, PRESETS):
        if name in table:
            item = table[name]
            return list(item["curve"] if isinstance(item, dict) else item)
    raise ValueError(f"Unknown easing preset: {name!r}. Choose one of "
                     f"{', '.join([*MOTION_PRESETS, *OVERSHOOT_PRESETS, *PRESETS])}.")


def preset_duration(name: str, duration_ms=None) -> int:
    """The preset's natural length, or ``duration_ms`` when given (a whole number of milliseconds, 1 or more)."""
    if duration_ms is None:
        if name not in MOTION_PRESETS:
            raise ValueError("Give a duration for this easing (only the motion presets have one of their own).")
        return int(MOTION_PRESETS[name]["duration_ms"])
    if type(duration_ms) is not int or not 1 <= duration_ms <= 600_000:
        raise ValueError("The motion's duration is a whole number of milliseconds from 1 to 600000.")
    return duration_ms


def preset_keys(name: str, from_value: float, to_value: float, start_ms: int, duration_ms=None) -> list[tuple]:
    """Two keyframes [(time_ms, value, interpolation, curve), ...] that move from ``from_value`` to ``to_value``
    with the preset's easing: the first key's cubic segment carries the curve; the second key ends the move."""
    curve = preset_curve(name)
    length = preset_duration(name, duration_ms)
    return [(int(start_ms), float(from_value), "cubic", curve),
            (int(start_ms) + length, float(to_value), "cubic", list(curve))]


# ----------------------------------------------------------------------------- the spring generator (row 4)
def frame_times(start_ms: int, duration_ms: int, fps) -> list[int]:
    """Whole-millisecond key times on the sequence's frame grid from ``start_ms`` to the first frame at or after
    ``start_ms + duration_ms`` (exact for 29.97 = 30000/1001: frame n sits at round(n * 1001 / 30) ms)."""
    rate = Fraction(str(fps))
    if rate <= 0:
        raise ValueError("The frame rate must be positive.")
    period = Fraction(1000) / rate
    count = math.ceil(Fraction(max(0, int(duration_ms))) / period)
    return [int(start_ms) + math.floor(index * period + Fraction(1, 2)) for index in range(count + 1)]


def spring_position(t: float, distance: float, *, stiffness: float, damping: float, mass: float,
                    velocity: float = 0.0) -> float:
    """The spring's offset from its target ``t`` seconds after it was released ``distance`` away with
    ``velocity`` (units per second, positive = away from the target): the closed form of
    m x'' + c x' + k x = 0 for the under-, critically and over-damped cases."""
    if t <= 0:
        return distance
    omega = math.sqrt(stiffness / mass)
    zeta = damping / (2 * math.sqrt(stiffness * mass))
    if zeta < 1:
        damped = omega * math.sqrt(1 - zeta * zeta)
        envelope = math.exp(-zeta * omega * t)
        swing = (velocity + zeta * omega * distance) / damped
        return envelope * (distance * math.cos(damped * t) + swing * math.sin(damped * t))
    if zeta == 1:
        return math.exp(-omega * t) * (distance + (velocity + omega * distance) * t)
    root = omega * math.sqrt(zeta * zeta - 1)
    slow, fast = -zeta * omega + root, -zeta * omega - root
    a = (velocity - fast * distance) / (slow - fast)
    b = distance - a
    return a * math.exp(slow * t) + b * math.exp(fast * t)


def spring_settle_ms(*, stiffness: float, damping: float, mass: float, settle: float = SPRING_SETTLE) -> int:
    """How long the spring takes until its swing is ``settle`` of the start distance (capped at SPRING_MAX_MS)."""
    omega = math.sqrt(stiffness / mass)
    zeta = damping / (2 * math.sqrt(stiffness * mass))
    if zeta < 1:
        rate = zeta * omega
    else:
        rate = omega * (zeta - math.sqrt(zeta * zeta - 1)) if zeta > 1 else omega
    if rate <= 0:
        return SPRING_MAX_MS
    seconds = math.log(1 / settle) / rate
    return int(min(SPRING_MAX_MS, max(1, math.ceil(seconds * 1000))))


def validate_spring(stiffness, damping, mass) -> None:
    for name, value, low, high in (("stiffness", stiffness, 1.0, 10_000.0), ("damping", damping, 0.0, 1000.0),
                                   ("mass", mass, 0.01, 100.0)):
        if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
            raise ValueError(f"The spring's {name} is a number from {low:g} to {high:g}.")


def spring_keys(from_value: float, to_value: float, *, start_ms: int, fps, stiffness: float = 170.0,
                damping: float = 26.0, mass: float = 1.0, velocity: float = 0.0, duration_ms=None) -> list[tuple[int, float]]:
    """[(time_ms, value), ...] on the frame grid: the value springs from ``from_value`` to ``to_value`` and holds it
    at the last key (the spring's own settle time, or ``duration_ms``). Keys are linear between frames, so the
    renderer, the live preview and the keyframe strip show exactly these values on the frames."""
    validate_spring(stiffness, damping, mass)
    if type(velocity) not in (int, float) or not math.isfinite(velocity):
        raise ValueError("The spring's start velocity is a number (units per second).")
    length = spring_settle_ms(stiffness=stiffness, damping=damping, mass=mass) if duration_ms is None else int(duration_ms)
    if length < 1:
        raise ValueError("The spring needs a duration of at least 1 ms.")
    distance = float(from_value) - float(to_value)
    keys = []
    for time_ms in frame_times(start_ms, length, fps):
        seconds = (time_ms - int(start_ms)) / 1000
        offset = spring_position(seconds, distance, stiffness=stiffness, damping=damping, mass=mass,
                                 velocity=float(velocity))
        keys.append((time_ms, round(float(to_value) + offset, 6)))
    keys[-1] = (keys[-1][0], float(to_value))
    return keys


# ----------------------------------------------------------------------------- the stagger generator (row 4)
def stagger_offsets(count: int, step_ms: int, *, order: str = "forward", seed: int = 1, curve=None) -> list[int]:
    """One start offset (ms) per layer so ``count`` layers move one after another ``step_ms`` apart: "forward"
    (the first layer first), "reverse", "centre" (the middle layers first), "edges" (the outer layers first) or
    "random" (a seeded order). ``curve`` (an easing curve or preset name) bends the spacing: the offsets follow
    the curve over the whole span, so with "Ease Out" the first layers come close together and the last spread."""
    if type(count) is not int or not 1 <= count <= 10_000:
        raise ValueError("Stagger 1 to 10000 layers.")
    if type(step_ms) is not int or not 0 <= step_ms <= 600_000:
        raise ValueError("The stagger step is a whole number of milliseconds from 0 to 600000.")
    if order not in STAGGER_ORDERS:
        raise ValueError(f"The stagger order is one of {', '.join(STAGGER_ORDERS)}.")
    if isinstance(curve, str):
        curve = preset_curve(curve)
    if curve is not None:
        validate_curve(curve)
    if order == "forward":
        ranks = list(range(count))
    elif order == "reverse":
        ranks = list(range(count - 1, -1, -1))
    elif order == "random":
        ranks = list(range(count))
        random.Random(int(seed)).shuffle(ranks)
    else:
        middle = (count - 1) / 2
        distance = [abs(index - middle) for index in range(count)]
        # The same distance from the middle gives the same rank (a pair starts together).
        steps = sorted(set(distance))
        ranks = [steps.index(value) for value in distance]
        if order == "edges":
            ranks = [len(steps) - 1 - rank for rank in ranks]
    span = max(ranks) * step_ms if ranks else 0
    offsets = []
    for rank in ranks:
        if curve is None or span == 0 or max(ranks) == 0:
            offsets.append(rank * step_ms)
        else:
            offsets.append(int(round(span * progress(rank / max(ranks), curve))))
    return offsets


def shifted_keys(keys, offset_ms: int) -> list:
    """The keys [(time_ms, value, ...), ...] moved later by ``offset_ms``."""
    return [(int(key[0]) + int(offset_ms), *key[1:]) for key in keys]


# ----------------------------------------------------------------------------- motion personalities (row 12)
# A personality is one way of moving for a whole video: the curve things come in with, the curve they leave with,
# a tempo (how long a move takes against the presets' own lengths: 1.3 = 30 % slower) and the stagger between
# layers. Editor.apply_motion_personality puts one on a title's or graphic's keyframes in one undo.
MOTION_PERSONALITIES = {
    "Calm": {"enter": [.4, 0, .2, 1], "exit": [.4, 0, 1, 1], "tempo": 1.4, "stagger_ms": 220,
             "words": "slow, soft starts and stops; nothing bounces (talks, reflections, recitation)"},
    "Energetic": {"enter": list(MOTION_PRESETS["Enter"]["curve"]), "exit": list(MOTION_PRESETS["Exit"]["curve"]),
                  "tempo": 0.7, "stagger_ms": 60,
                  "words": "fast moves that land with a small overshoot (Shorts, hooks, highlights)"},
    "Documentary": {"enter": list(PRESETS["Ease Out"]), "exit": list(PRESETS["Ease In"]), "tempo": 1.2,
                    "stagger_ms": 250, "words": "plain, unhurried moves that never draw attention to themselves"},
    "Playful": {"enter": list(OVERSHOOT_PRESETS["Back Out"]), "exit": list(OVERSHOOT_PRESETS["Back In"]),
                "tempo": 0.9, "stagger_ms": 90, "words": "clear overshoots and pull-backs: bouncy and friendly"},
    "Premium": {"enter": [.16, 1, .3, 1], "exit": [.7, 0, .84, 0], "tempo": 1.15, "stagger_ms": 140,
                "words": "a quick start that glides a long way into place (brands, product titles)"},
    "Corporate": {"enter": list(PRESETS["Ease In / Out"]), "exit": list(PRESETS["Ease In / Out"]), "tempo": 1.0,
                  "stagger_ms": 120, "words": "even, symmetric moves at the presets' own pace"},
}
PERSONALITY_ENTER_MS = 450   # A layer with no animation gets a fade in of this length times the tempo ...
PERSONALITY_EXIT_MS = 350    # ... and a fade out of this length, when it is long enough for both.


def personality(name: str) -> dict:
    """A motion personality by name (MOTION_PERSONALITIES; any case)."""
    for key, value in MOTION_PERSONALITIES.items():
        if key.casefold() == str(name).strip().casefold():
            return {"name": key, **value}
    raise ValueError(f"Unknown motion personality: {name!r}. Choose one of {', '.join(MOTION_PERSONALITIES)}.")


__all__ = ["ITERATIONS", "MOTION_PERSONALITIES", "MOTION_PRESETS", "OVERSHOOT_PRESETS", "PRESETS", "SPRING_PRESETS",
           "STAGGER_ORDERS", "Y_REACH", "bezier", "expression", "frame_times", "overshoots", "personality",
           "preset_curve", "preset_duration", "preset_keys", "progress", "shifted_keys", "spring_keys",
           "spring_position", "spring_settle_ms", "stagger_offsets", "validate_curve", "validate_spring"]
