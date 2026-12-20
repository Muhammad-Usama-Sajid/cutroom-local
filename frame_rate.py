"""Exact sequence rate; source/timeline/keyframe editing remains milliseconds."""
from fractions import Fraction
import re


def frame_rate(value) -> Fraction:
    if type(value) is int:
        rate = Fraction(value)
    elif isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,6}/[1-9][0-9]{0,6}", value):
        rate = Fraction(value)
    else:
        raise ValueError("Frame rate must be an integer or an exact ratio such as 30000/1001.")
    if not 1 <= rate <= 120:
        raise ValueError("Sequence frame rate must be between 1 and 120 fps.")
    return rate


def canonical_rate(value):
    rate = frame_rate(value)
    return rate.numerator if rate.denominator == 1 else str(rate)
