"""Small safe expressions that BAKE into keyframes (plan v2 Phase C "Data-only effect packages and baked expressions").

An expression is a short formula such as ``clamp(v * 2 + 0.1, 0, 1)`` or ``50 + 20 * sin(t * 3)``. It is read by
the parser below - never by Python's eval / exec / compile - into a tiny tree of numbers, names and the allowed
operators and functions, and then evaluated once per frame of the sequence's frame grid. The values become ordinary
keyframes (as motion_expressions does), so the renderer, the live preview and the export only ever see plain
keyframes: nothing is evaluated at render time.

The language:
  numbers           1, 2.5, .5, 1e3
  operators         + - * / %   (and unary + -), brackets ( )
  functions         min(a, b, ...), max(a, b, ...), clamp(x, low, high), sin(x), cos(x), abs(x), floor(x)
  names             t   the time in seconds from the start of the baked span
                    f   the frame number from the start of the span (0, 1, 2 ...)
                    v   the linked value (another parameter, or a clip's sound level 0..1); 0 without a link
                    any named control of an effect package, written in lower case with _ for spaces
                    ("Strength" is ``strength``)
Anything else - other names, attributes (a.b), indexing, strings, ``**``, calls to other functions - is refused in
plain words.
"""

from __future__ import annotations

import math
import re

MAX_EXPRESSION_CHARS = 500
MAX_TOKENS = 300
MAX_DEPTH = 40
FUNCTIONS = {"min": (2, 8), "max": (2, 8), "clamp": (3, 3), "sin": (1, 1), "cos": (1, 1), "abs": (1, 1),
             "floor": (1, 1)}
BUILT_IN_NAMES = ("t", "f", "v")
_NUMBER = re.compile(r"(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_OPERATORS = "+-*/%(),"


class ExpressionError(ValueError):
    """An expression that cannot be read or evaluated; the message is in plain words."""


def control_name(label: str) -> str:
    """The name a control has inside an expression: "Glow Strength" -> ``glow_strength``."""
    words = re.findall(r"[A-Za-z0-9]+", str(label).lower())
    name = "_".join(words)
    if not name or name[0].isdigit():
        name = "c_" + name
    return name[:64]


def _tokens(text: str) -> list[tuple[str, object]]:
    if not isinstance(text, str) or not text.strip():
        raise ExpressionError("Write an expression, for example v * 2 or 50 + 20 * sin(t).")
    if len(text) > MAX_EXPRESSION_CHARS:
        raise ExpressionError(f"An expression can be at most {MAX_EXPRESSION_CHARS} characters long.")
    tokens: list[tuple[str, object]] = []
    position = 0
    while position < len(text):
        char = text[position]
        if char in " \t":
            position += 1
            continue
        number = _NUMBER.match(text, position)
        if number:
            end = number.end()
            if end < len(text) and (text[end].isalpha() or text[end] in "_."):
                raise ExpressionError(f"'{text[position:end + 1]}' is not a number.")
            value = float(number.group())
            if not math.isfinite(value):
                raise ExpressionError("A number in the expression is too large.")
            tokens.append(("number", value))
            position = end
        elif char.isalpha() or char == "_":
            name = _NAME.match(text, position).group()
            end = position + len(name)
            if end < len(text) and text[end] == ".":
                raise ExpressionError(f"'{name}.' - attributes (a dot after a name) are not allowed.")
            tokens.append(("name", name))
            position = end
        elif char == "*" and text.startswith("**", position):
            raise ExpressionError("'**' is not allowed. Multiply instead (x * x).")
        elif char in _OPERATORS:
            tokens.append(("op", char))
            position += 1
        else:
            raise ExpressionError(f"'{char}' is not allowed in an expression. Use numbers, names, + - * / %, "
                                  "brackets and the functions min, max, clamp, sin, cos, abs, floor.")
        if len(tokens) > MAX_TOKENS:
            raise ExpressionError("The expression is too long.")
    return tokens


class _Parser:
    """Recursive descent: expression := term (('+'|'-') term)*; term := unary (('*'|'/'|'%') unary)*;
    unary := ('+'|'-') unary | primary; primary := number | name | name '(' args ')' | '(' expression ')'."""

    def __init__(self, tokens, names):
        self.tokens, self.names, self.position, self.depth = tokens, names, 0, 0

    def peek(self):
        return self.tokens[self.position] if self.position < len(self.tokens) else ("end", None)

    def take(self):
        token = self.peek()
        self.position += 1
        return token

    def expect(self, value):
        token = self.take()
        if token != ("op", value):
            raise ExpressionError(f"'{value}' is missing in the expression.")

    def deeper(self):
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise ExpressionError("The expression has too many brackets or nested functions.")

    def expression(self):
        self.deeper()
        node = self.term()
        while self.peek() in (("op", "+"), ("op", "-")):
            operator = self.take()[1]
            node = ("bin", operator, node, self.term())
        self.depth -= 1
        return node

    def term(self):
        node = self.unary()
        while self.peek() in (("op", "*"), ("op", "/"), ("op", "%")):
            operator = self.take()[1]
            node = ("bin", operator, node, self.unary())
        return node

    def unary(self):
        if self.peek() in (("op", "+"), ("op", "-")):
            operator = self.take()[1]
            self.deeper()
            operand = self.unary()
            self.depth -= 1
            return ("neg", operand) if operator == "-" else operand
        return self.primary()

    def primary(self):
        kind, value = self.take()
        if kind == "number":
            return ("num", value)
        if kind == "name":
            if self.peek() == ("op", "("):
                if value not in FUNCTIONS:
                    raise ExpressionError(f"'{value}()' is not an allowed function. Use min, max, clamp, sin, cos, "
                                          "abs or floor.")
                self.take()
                arguments = [self.expression()]
                while self.peek() == ("op", ","):
                    self.take()
                    arguments.append(self.expression())
                self.expect(")")
                low, high = FUNCTIONS[value]
                if not low <= len(arguments) <= high:
                    wanted = str(low) if low == high else f"{low} to {high}"
                    raise ExpressionError(f"{value}() takes {wanted} values, not {len(arguments)}.")
                return ("call", value, arguments)
            if value in FUNCTIONS:
                raise ExpressionError(f"'{value}' is a function: write {value}(...).")
            if value not in self.names:
                known = ", ".join(sorted(self.names))
                raise ExpressionError(f"'{value}' is not a known name. You can use: {known}.")
            return ("name", value)
        if (kind, value) == ("op", "("):
            node = self.expression()
            self.expect(")")
            return node
        if kind == "end":
            raise ExpressionError("The expression ends too early.")
        raise ExpressionError(f"'{value}' is in the wrong place in the expression.")


def parse(text: str, controls=()) -> tuple:
    """The expression's tree; ``controls`` are the extra names allowed (named controls, in expression form)."""
    names = set(BUILT_IN_NAMES) | {str(name) for name in controls}
    parser = _Parser(_tokens(text), names)
    node = parser.expression()
    if parser.peek()[0] != "end":
        raise ExpressionError(f"'{parser.peek()[1]}' is in the wrong place in the expression.")
    return node


def names_in(node) -> set[str]:
    """The names an expression tree uses."""
    if node[0] == "name":
        return {node[1]}
    if node[0] == "bin":
        return names_in(node[2]) | names_in(node[3])
    if node[0] == "neg":
        return names_in(node[1])
    if node[0] == "call":
        return set().union(*(names_in(argument) for argument in node[2]))
    return set()


def evaluate(node, values: dict) -> float:
    """The value of a parsed expression with ``values`` for its names. Division or remainder by zero and results
    that are not finite numbers raise ExpressionError."""
    kind = node[0]
    if kind == "num":
        return node[1]
    if kind == "name":
        return float(values.get(node[1], 0.0))
    if kind == "neg":
        return -evaluate(node[1], values)
    if kind == "bin":
        left, right = evaluate(node[2], values), evaluate(node[3], values)
        operator = node[1]
        if operator == "+":
            result = left + right
        elif operator == "-":
            result = left - right
        elif operator == "*":
            result = left * right
        else:
            if right == 0:
                raise ExpressionError("The expression divides by zero.")
            result = left / right if operator == "/" else math.fmod(left, right)
    else:
        arguments = [evaluate(argument, values) for argument in node[2]]
        name = node[1]
        if name == "min":
            result = min(arguments)
        elif name == "max":
            result = max(arguments)
        elif name == "clamp":
            value, low, high = arguments
            result = max(min(low, high), min(max(low, high), value))
        elif name == "sin":
            result = math.sin(arguments[0])
        elif name == "cos":
            result = math.cos(arguments[0])
        elif name == "abs":
            result = abs(arguments[0])
        else:
            result = float(math.floor(arguments[0]))
    if not math.isfinite(result):
        raise ExpressionError("The expression gives a number that is too large.")
    return result


def frame_times(start_ms: int, duration_ms: int, fps) -> list[int]:
    """Key times (whole milliseconds) on the frame grid from ``start_ms`` to ``start_ms + duration_ms``: frame n is
    at ``start_ms + round(n * 1000 / fps)``, so a 29.97 grid (30000/1001) never drifts."""
    from effects import MAX_KEYFRAMES
    from fractions import Fraction
    rate = Fraction(fps) if not isinstance(fps, float) else Fraction(fps).limit_denominator(1001)
    if rate <= 0:
        raise ExpressionError("The frame rate must be above zero.")
    if duration_ms < 0:
        raise ExpressionError("The span to bake must not be negative.")
    count = int(Fraction(duration_ms) * rate / 1000)
    if count + 1 > MAX_KEYFRAMES:
        raise ExpressionError(f"The span is too long to bake: at most {MAX_KEYFRAMES} frames.")
    times = [start_ms + round(Fraction(1000 * index) / rate) for index in range(count + 1)]
    return times


def bake(text: str, *, start_ms: int, duration_ms: int, fps, low: float, high: float, controls: dict | None = None,
         linked=None) -> list[tuple[int, float]]:
    """[(time_ms, value)] for every frame of the span: the expression evaluated with t (seconds from the span's
    start), f (frame number), v (``linked(time_ms)``, 0 without a link) and the named controls; clamped to the
    parameter's range ``low``..``high``."""
    controls = {control_name(name): float(value) for name, value in (controls or {}).items()}
    node = parse(text, controls)
    uses_link = "v" in names_in(node)
    keys = []
    for frame, time_ms in enumerate(frame_times(start_ms, duration_ms, fps)):
        values = dict(controls)
        values.update(t=(time_ms - start_ms) / 1000, f=float(frame),
                      v=float(linked(time_ms)) if (uses_link and linked is not None) else 0.0)
        try:
            value = evaluate(node, values)
        except ExpressionError as error:
            raise ExpressionError(f"{error} (at {values['t']:.2f} s)") from None
        keys.append((time_ms, round(max(low, min(high, value)), 6)))
    return keys


__all__ = ["BUILT_IN_NAMES", "ExpressionError", "FUNCTIONS", "MAX_EXPRESSION_CHARS", "bake", "control_name",
           "evaluate", "frame_times", "names_in", "parse"]
