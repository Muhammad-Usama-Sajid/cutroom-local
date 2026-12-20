"""Exact independent-channel LUT fast path and a rejected matrix prototype.

Production uses exact 8-bit per-channel expression tables. The retained 16-bit
matrix prototype is for measurements only: raw still/alpha tolerance was not
sufficient to pass the animated encoded-sequence comparison. No gamma, YUV,
premultiplication or color operation order is changed by the production path.
"""


def native_color_filters(rows, biases, literal):
    # Cross-channel mixing is kept on geq: the 16-bit prototype passes raw
    # still tolerances but failed the stricter animated encoded-sequence gate.
    if any(value != 0 for out, row in enumerate(rows) for inp, value in enumerate(row) if inp != out):
        return None
    channels = []
    for index, (row, bias) in enumerate(zip(rows, biases)):
        # Same operation order, literals, clipping and integer truncation as
        # the expression evaluator; evaluated once per possible 8-bit input.
        expr = f"({literal(row[index])})*(val)"
        if bias:
            expr += f"+({literal(bias)})"
        channels.append(f"{'rgb'[index]}='clip({expr},0,255)'")
    return ["lutrgb=" + ":".join(channels)]


def prototype_color_filters(rows, biases, literal):
    """Measurement/reference only; NOT selected by the production renderer."""
    if any(not -2 <= coefficient <= 2 for row in rows for coefficient in row):
        return None
    # Native mixer clips before the LUT. With a bias we may only use it when
    # its pre-bias matrix cannot clip for ANY input RGB triplet.
    if any(biases) and any(any(value < 0 for value in row) or sum(row) > 1 for row in rows):
        return None
    channels = "rgb"
    matrix = ":".join(f"{channels[out]}{channels[inp]}={literal(coefficient)}"
                      for out, row in enumerate(rows) for inp, coefficient in enumerate(row))
    quantize = ":".join(f"{channel}='floor(clip(val/257+({literal(bias)}),0,255))*257'"
                        for channel, bias in zip(channels, biases))
    return ["format=gbrap16le", "colorchannelmixer=" + matrix, "lutrgb=" + quantize, "format=gbrap"]
