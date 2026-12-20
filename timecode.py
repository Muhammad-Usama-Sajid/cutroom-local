"""Frame-accurate time for every time field (UI_GAP_LIST row 5, docs/STEP16_DAILY_TOOLS.md).

The project keeps every time in whole milliseconds; this module turns a time into the frame it shows and back,
writes it as timecode or seconds, and reads what the owner types.

- frame_of(ms, fps) is the frame the preview shows at that time. It uses the same rule as the preview
  (media_engine.sequence_frame_stamp): the nearest frame, and at an exact half the even one. The arithmetic is
  exact, so 29.97 (30000/1001) and 23.976 (24000/1001) never drift.
- ms_of(frame, fps) is where that frame starts on the clock, in whole milliseconds (an exact half rounds up), so
  frame_of(ms_of(n)) == n for every frame.
- Timecode is HH:MM:SS:FF, non-drop: the frames are counted at the sequence rate and the last part runs up to the
  rounded-up rate (0-29 at 29.97, 0-23 at 23.976), as in Premiere's non-drop timecode. At 29.97 an hour of
  timecode is therefore 3.6 seconds longer than an hour on the clock.
- TimecodeEdit is the one time field: it shows the time, takes a typed time on Enter and steps a frame with
  Up / Down. Every TimecodeEdit follows the "Time display" preference (set_time_display).
"""

from __future__ import annotations

from fractions import Fraction
from functools import lru_cache
import math
import re
import weakref

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtWidgets import QLineEdit, QSizePolicy, QToolTip
from shiboken6 import isValid

TIME_DISPLAYS = ("timecode", "seconds")
MAX_MS = 604_800_000  # one week, the same limit as the old seconds boxes
# Decimal rates people type for the NTSC rates (n * 1000 / 1001).
_NTSC_BASES = (24, 30, 48, 60, 120)
_RATE_WORDS = "The frame rate must be a number such as 25 or 30000/1001."
_FORMS = ("Type a time such as 1:02:03:04, 3:04 (seconds:frames), 125f (frames) or 12.5s; "
          "+10f or -1s moves from the current time.")


@lru_cache(maxsize=64, typed=True)
def exact_rate(fps) -> Fraction:
    """The frame rate as an exact fraction: 30, "30000/1001", Fraction(24000, 1001), or a decimal such as 29.97
    (read as the NTSC rate 30000/1001 it stands for)."""
    if isinstance(fps, bool):
        raise ValueError(_RATE_WORDS)
    if isinstance(fps, int):
        rate = Fraction(fps)
    elif isinstance(fps, Fraction):
        rate = fps
    elif isinstance(fps, (float, str)):
        text = fps.strip() if isinstance(fps, str) else None
        if text is not None and re.fullmatch(r"[0-9]{1,7}/[0-9]{1,7}", text):
            numerator, denominator = (int(part) for part in text.split("/"))
            if denominator == 0:
                raise ValueError(_RATE_WORDS)
            rate = Fraction(numerator, denominator)
        else:
            if text is not None and not re.fullmatch(r"[0-9]{1,7}(\.[0-9]{1,9})?", text):
                raise ValueError(_RATE_WORDS)
            value = float(fps)
            if not math.isfinite(value):
                raise ValueError(_RATE_WORDS)
            rate = next((Fraction(base * 1000, 1001) for base in _NTSC_BASES
                         if abs(value - base * 1000 / 1001) < 0.01), None)
            if rate is None:
                rate = Fraction(text) if text is not None else Fraction(value).limit_denominator(1001)
    else:
        raise ValueError(_RATE_WORDS)
    if not 0 < rate <= 1000:
        raise ValueError("The frame rate must be above 0 and at most 1000 frames per second.")
    return rate


def timecode_base(fps) -> int:
    """How many frames one second of timecode holds: the rate rounded up (30 at 29.97, 24 at 23.976)."""
    return math.ceil(exact_rate(fps))


def rate_text(fps) -> str:
    """The rate in words for messages: "30", "29.97", "23.976"."""
    rate = exact_rate(fps)
    if rate.denominator == 1:
        return str(rate.numerator)
    return f"{float(rate):.3f}".rstrip("0").rstrip(".")


def _exact_ms(ms) -> Fraction | int:
    if isinstance(ms, bool) or not isinstance(ms, (int, float, Fraction)):
        raise ValueError("A time must be a number of milliseconds.")
    if isinstance(ms, float) and not math.isfinite(ms):
        raise ValueError("A time must be a finite number of milliseconds.")
    return ms if isinstance(ms, int) else Fraction(ms)


def _nearest(numerator: int, denominator: int) -> int:
    """numerator / denominator (denominator > 0) to the nearest whole number, an exact half to the even one,
    exactly as Python's round() of a Fraction (the preview's rule)."""
    whole, rest = divmod(numerator, denominator)
    if 2 * rest > denominator or (2 * rest == denominator and whole % 2):
        whole += 1
    return whole


def frame_of(ms, fps) -> int:
    """The frame showing at ms: the nearest frame, as the preview picks it (an exact half goes to the even frame).
    Negative times give negative frames, the mirror image of the positive ones."""
    rate = exact_rate(fps)
    value = _exact_ms(ms)
    if isinstance(value, int):
        return _nearest(value * rate.numerator, 1000 * rate.denominator)
    return _nearest(value.numerator * rate.numerator, value.denominator * 1000 * rate.denominator)


def ms_of(frame, fps) -> int:
    """Where the frame starts, in whole milliseconds (an exact half rounds up): frame_of(ms_of(n)) == n."""
    if isinstance(frame, bool) or not isinstance(frame, int):
        raise ValueError("A frame number must be a whole number.")
    rate = exact_rate(fps)
    return (2 * frame * 1000 * rate.denominator + rate.numerator) // (2 * rate.numerator)


def _whole_ms(ms) -> int:
    value = _exact_ms(ms)
    return value if isinstance(value, int) else math.floor(value + Fraction(1, 2))


def format_tc(ms, fps, *, show="timecode") -> str:
    """The time as text. show="timecode": "HH:MM:SS:FF" of the frame showing at ms (non-drop, see the module
    note); show="seconds": "12.345 s". A negative time gets a leading minus: "-00:00:01:05"."""
    if show == "seconds":
        value = _whole_ms(ms)
        sign = "-" if value < 0 else ""
        value = abs(value)
        return f"{sign}{value // 1000}.{value % 1000:03d} s"
    if show != "timecode":
        raise ValueError(f'The time display must be one of {", ".join(TIME_DISPLAYS)}, not "{show}".')
    frame = frame_of(ms, fps)
    sign = "-" if frame < 0 else ""
    frame = abs(frame)
    base = timecode_base(fps)
    seconds, frames = divmod(frame, base)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    width = max(2, len(str(base - 1)))
    return f"{sign}{hours:02d}:{minutes:02d}:{seconds:02d}:{frames:0{width}d}"


_TIMECODE = re.compile(r"\d{1,9}(?::\d{1,9}){1,4}")
_FRAMES = re.compile(r"(\d{1,12})\s*f")
_SECONDS = re.compile(r"(\d{1,12}(?:\.\d{0,9})?|\.\d{1,9})\s*s?")


def parse_tc(text, fps, *, now_ms=0) -> int:
    """What the owner typed, as whole milliseconds. The forms:

    - "01:02:03:04" hours:minutes:seconds:frames; shorter forms fill from the right: "2:03:04" is 2 minutes 3
      seconds 4 frames, "3:04" is 3 seconds 4 frames. The first part may be large ("90:00" is 90 seconds).
    - "125f": a frame count. "12.5s" or "12.5": seconds (a number without a unit is seconds).
    - A leading + or - moves from now_ms: "+10f", "-1s", "+2" (seconds), "-0:05" (5 frames back).
    Frame forms land on the start of their frame. Anything else raises ValueError with a sentence that says what
    to type."""
    if not isinstance(text, str):
        raise ValueError(_FORMS)
    body = text.strip().lower().replace("\u2212", "-")
    if not body:
        raise ValueError(_FORMS)
    sign = 0
    if body[0] in "+-":
        sign = 1 if body[0] == "+" else -1
        body = body[1:].strip()
    base = timecode_base(fps)
    frames = None
    seconds = None
    if _TIMECODE.fullmatch(body):
        parts = [int(part) for part in body.split(":")]
        if len(parts) > 4:
            raise ValueError("A timecode has at most four parts: hours:minutes:seconds:frames.")
        *clock, frame_part = parts
        if frame_part >= base:
            raise ValueError(f"The frames part ({frame_part}) must be 0 to {base - 1} at {rate_text(fps)} fps.")
        names = ("seconds", "minutes")
        for position, value in enumerate(reversed(clock[1:])):
            if value >= 60:
                raise ValueError(f"The {names[position]} part ({value}) must be 0 to 59.")
        total = 0
        for value in clock:
            total = total * 60 + value
        frames = total * base + frame_part
    elif match := _FRAMES.fullmatch(body):
        frames = int(match.group(1))
    elif match := _SECONDS.fullmatch(body):
        seconds = Fraction(match.group(1).rstrip(".") or "0")
    else:
        raise ValueError(f'"{text.strip()}" is not a time. {_FORMS}')
    if frames is not None:
        if sign:
            return ms_of(frame_of(_whole_ms(now_ms), fps) + sign * frames, fps)
        return ms_of(frames, fps)
    offset = math.floor(seconds * 1000 + Fraction(1, 2))
    return _whole_ms(now_ms) + sign * offset if sign else offset


# ----- The "Time display" preference, shared by every TimecodeEdit -----

_display = "timecode"
_edits: "weakref.WeakSet[TimecodeEdit]" = weakref.WeakSet()


def time_display() -> str:
    """The current time display: "timecode" (the default) or "seconds"."""
    return _display


def set_time_display(show: str) -> None:
    """Switch every time field, open now or made later, to timecode or seconds (Preferences > Time display)."""
    global _display
    if show not in TIME_DISPLAYS:
        raise ValueError(f'The time display must be one of {", ".join(TIME_DISPLAYS)}, not "{show}".')
    _display = show
    for edit in list(_edits):
        if isValid(edit):
            edit._render(keep_typing=True)


class TimecodeEdit(QLineEdit):
    """A time field. It shows the time as timecode or seconds (the Time display preference); type a time and press
    Enter to change it; Up / Down step one frame, with Shift one second. Escape puts the shown time back.

    valueChanged(int ms) is emitted once for each change the owner makes (Enter, a step, leaving the field with a
    new time); set_ms never emits it. refused(str) carries the sentence when a typed time cannot be read."""

    valueChanged = Signal(int)
    refused = Signal(str)

    def __init__(self, parent=None, *, fps=30, ms=0):
        super().__init__(parent)
        self._fps = fps
        self._rate = exact_rate(fps)
        self._lo, self._hi = 0, MAX_MS
        self._ms = self._clamp(_whole_ms(ms))
        self._shown = ""
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setToolTip(f"{_FORMS} Up / Down: one frame (Shift: one second). Enter applies, Escape cancels.")
        _edits.add(self)
        self._render()

    # ----- values -----
    def fps(self):
        return self._fps

    def set_fps(self, fps) -> None:
        """Count frames at this rate (the sequence's, or the source's in the Source monitor)."""
        self._rate = exact_rate(fps)
        self._fps = fps
        self._render(keep_typing=True)

    def ms(self) -> int:
        return self._ms

    def set_ms(self, ms) -> None:
        """Show this time (kept inside the range). No signal: only the owner's changes emit valueChanged. A time
        the owner is typing stays in the field (a playhead moving during playback must not wipe it)."""
        self._ms = self._clamp(_whole_ms(ms))
        self._render(keep_typing=True)

    def set_range(self, lo, hi) -> None:
        """The earliest and latest time this field accepts, in ms; the shown time is moved inside (no signal)."""
        lo, hi = _whole_ms(lo), _whole_ms(hi)
        if lo > hi:
            raise ValueError("The earliest time of a time field cannot be after its latest time.")
        self._lo, self._hi = lo, hi
        self._ms = self._clamp(self._ms)
        self._render(keep_typing=True)

    def range(self) -> tuple[int, int]:
        return self._lo, self._hi

    def _clamp(self, value: int) -> int:
        return min(self._hi, max(self._lo, value))

    def _render(self, *, keep_typing: bool = False) -> None:
        """Show the time; keep_typing leaves a time the owner is typing in place."""
        typing = keep_typing and self.hasFocus() and self.text().strip() != self._shown
        self._shown = format_tc(self._ms, self._rate, show=_display)
        if typing:
            return
        if self.text() != self._shown:
            self.setText(self._shown)
        self._mark_invalid(False)

    def _change(self, value: int) -> None:
        value = self._clamp(value)
        changed = value != self._ms
        self._ms = value
        self._render()
        if changed:
            self.valueChanged.emit(value)

    def _commit_text(self) -> bool:
        """Apply the typed text; False (with the sentence sent out) when it cannot be read."""
        text = self.text().strip()
        if text == self._shown:
            self._render()
            return True
        try:
            value = parse_tc(text, self._rate, now_ms=self._ms)
        except ValueError as error:
            self._refuse(str(error))
            return False
        self._change(value)
        return True

    def _refuse(self, sentence: str) -> None:
        self._mark_invalid(True)
        if self.isVisible():
            QToolTip.showText(self.mapToGlobal(QPoint(0, self.height())), sentence, self)
        self.refused.emit(sentence)

    def _mark_invalid(self, invalid: bool) -> None:
        if bool(self.property("invalid")) != invalid:
            self.setProperty("invalid", invalid)
            self.style().unpolish(self)
            self.style().polish(self)

    def step(self, frames: int) -> None:
        """Move by whole frames from the frame now showing, as Up / Down do (emits valueChanged when it moves)."""
        self._change(ms_of(frame_of(self._ms, self._rate) + frames, self._rate))

    # ----- keys and focus -----
    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        key = event.key()
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            frames = timecode_base(self._rate) if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
            event.accept()
            self.step(frames if key == Qt.Key.Key_Up else -frames)
            if isValid(self):  # the window's answer to valueChanged may have closed the field
                self.selectAll()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()
            if self._commit_text() and isValid(self):
                self.selectAll()
            return
        if key == Qt.Key.Key_Escape and self.text().strip() != self._shown:
            self._render()
            self.selectAll()
            event.accept()
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().focusInEvent(event)
        # A click puts the cursor where it lands; selecting on the next turn lets typing replace the whole time.
        QTimer.singleShot(0, lambda: isValid(self) and self.hasFocus() and self.selectAll())

    def focusOutEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().focusOutEvent(event)
        if event.reason() == Qt.FocusReason.PopupFocusReason:  # the field's own right-click menu (Paste...)
            return
        if self.text().strip() != self._shown and not self._commit_text() and isValid(self):
            self._render()

    # ----- size: a compact field, two fit side by side in a 320 px panel -----
    def sizeHint(self):  # noqa: N802 - Qt API
        hint = super().sizeHint()
        metrics = self.fontMetrics()
        sample = max(metrics.horizontalAdvance("-00:00:00:00"), metrics.horizontalAdvance("-0000.000 s"))
        hint.setWidth(sample + 18)
        return hint

    def minimumSizeHint(self):  # noqa: N802 - Qt API
        hint = super().minimumSizeHint()
        hint.setWidth(self.fontMetrics().horizontalAdvance("00:00:00:00") + 12)
        return hint
