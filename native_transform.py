"""Exact alpha lookup for a constant opacity-only transform.

Geometry/animation keep the reference inverse-map evaluator. No interpolation,
premultiplication, matrix color path or operation reordering is introduced.
"""
from effects import EFFECT_SPECS


def native_transform_filters(values, keyframes, literal):
    defaults = EFFECT_SPECS["transform"]["defaults"]
    if any(keyframes.values()) or any(values[name] != default for name, default in defaults.items() if name != "opacity"):
        return None
    # lutrgb and geq both use the same AVExpr double expression followed by
    # 8-bit truncation. RGB is identity; alpha remains straight, not premultiplied.
    return [f"lutrgb=a='val*({literal(values['opacity'])})'"]
