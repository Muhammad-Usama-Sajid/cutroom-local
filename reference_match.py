"""Edit like a reference video, and the reusable "UI moments" it is built from (the owner's request of 16 November
2026: his own take of a training video's script, edited just like that reference).

Three parts, all plain data in and out:

  1. The scripts aligned   align_words(ref_words, own_words) pairs the reference's words with the same words in the
                           owner's take (forced_aligner's alignment: letters folded, spelling slips allowed);
                           map_time(...) turns a reference time into the owner's time through those pairs.
  2. The talk tightened    voiced_runs(levels) finds where the voice is; keep_ranges(...) keeps the speech with
                           handles and removes dead air, so jump cuts fall in pauses, never inside a word;
                           to_timeline(...) turns a recording time into the tightened timeline's time.
  3. The UI moments        MOMENTS: named, reusable motion pieces with parameters (texts, numbers, counts, colours,
                           timing; Urdu works in every text slot). moment_plan(...) builds an overlay plan
                           (overlay_renderer's layers) that overlay_renderer.validate_plan checks;
                           graphic.insert_ui_moment (Editor.insert_ui_moment) puts one on the timeline as a motion
                           overlay clip, like graphic.insert_motion_overlay. MOMENT_CARDS says for each one when,
                           how, why, where and where not to use it, with use cases and an example.

reference_steps(...) is the "edit like this reference" path: a reference breakdown (events with times and
techniques) + the aligned words -> graphic.insert_ui_moment steps at the owner's matching times.

The pieces are Cutroom's own drawings (generic shapes, no real app's look, logo or name).
"""

from __future__ import annotations

from copy import deepcopy
from fractions import Fraction
import json
import math

# ----------------------------------------------------------------------------- the look (the reference's palette)
STAGE = "#3e5a85"      # Slate blue stage.
ACCENT = "#2f7bf6"     # App blue.
TEXT = "#ffffff"
CREAM = "#f3e3bd"      # The italic serif key words.
GLASS = "#0e1117"      # Dark glass cards (drawn at GLASS_ALPHA).
GLASS_ALPHA = 0.88
LINE = "#ffffff"       # Thin light borders (drawn at 0.14).
MUTED = "#9aa3ae"      # Small grey labels.
WARN = "#e5484d"       # The "bad" state of a number.
SHADOW = "#000000"
SANS = "Noto Sans"
SERIF = "Instrument Serif"   # fonts.SERIF_ACCENT_FONT (Latin only, italic).
URDU = "Noto Nastaliq Urdu"  # fonts.URDU_FONT: every Urdu or Arabic-script text.
ENTER_MS = 250
EXIT_MS = 200
MAX_TEXT = 80
MAX_ITEMS = 12


class MomentError(ValueError):
    """The moment cannot be made; the message says why in plain words."""


# ============================================================================= 1. the scripts aligned
def word_keys(words) -> list[str]:
    """The comparable form of each word ([start, end, text] or text): letters and digits, one case."""
    from forced_aligner import word_key
    return [word_key(item[2] if isinstance(item, (list, tuple)) else item) for item in words]


def align_words(ref_words, own_words) -> list[tuple[int, int]]:
    """[(reference index, own index)] of the words both takes say, in order (forced_aligner.align_pairs: unique
    words anchor the alignment, similar spellings match - "tutorials" / "tutorial", "video" / "videos")."""
    from forced_aligner import _similarity, align_pairs
    ref_keys, own_keys = word_keys(ref_words), word_keys(own_words)
    pairs = align_pairs(ref_keys, own_keys)
    out, last_ref, last_own = [], -1, -1
    for ref_index, own_index, kind in pairs:
        # Two words heard as one ("the tutorials" / "tutorial"): the pair counts when the words are alike.
        alike = kind == "match" or _similarity(ref_keys[ref_index], own_keys[own_index]) > 0
        if alike and ref_index > last_ref and own_index > last_own:
            out.append((ref_index, own_index))
            last_ref, last_own = ref_index, own_index
    return out


def map_time(ref_ms: float, ref_words, own_words, pairs) -> int:
    """The owner's recording time that matches ``ref_ms`` of the reference: the same place inside the same word
    when that word was matched, else the share of the way between the matched words around it."""
    if not pairs:
        raise MomentError("The two scripts share no words, so their times cannot be matched.")
    anchors = []  # (ref start, ref end, own start, own end) of every matched word, in order.
    for ref_index, own_index in pairs:
        r, o = ref_words[ref_index], own_words[own_index]
        anchors.append((float(r[0]), float(r[1]), float(o[0]), float(o[1])))
    for r0, r1, o0, o1 in anchors:
        if r0 <= ref_ms <= r1:
            share = 0.0 if r1 <= r0 else (ref_ms - r0) / (r1 - r0)
            return int(round(o0 + share * (o1 - o0)))
    before = [item for item in anchors if item[1] <= ref_ms]
    after = [item for item in anchors if item[0] >= ref_ms]
    if not before:
        r0, _r1, o0, _o1 = after[0]
        return int(round(max(0.0, o0 - (r0 - ref_ms))))
    if not after:
        _r0, r1, _o0, o1 = before[-1]
        return int(round(o1 + (ref_ms - r1)))
    left, right = before[-1], after[0]
    span = right[0] - left[1]
    share = 0.0 if span <= 0 else (ref_ms - left[1]) / span
    return int(round(left[3] + share * (right[2] - left[3])))


def own_word_at(own_ms: float, own_words) -> int:
    """The index of the owner's word spoken at ``own_ms`` (or the next one after it; the last one at the end)."""
    for index, item in enumerate(own_words):
        if float(item[1]) > own_ms:
            return index
    return len(own_words) - 1


# ============================================================================= 2. the talk tightened
VOICE_DB = -42.0       # A 20 ms window louder than this holds voice (the owner's room sits near -51 dB).
BRIDGE_MS = 140        # Quieter gaps shorter than this are inside a word (stops, breaths between syllables).
MIN_VOICE_MS = 60      # Louder bits shorter than this are clicks, not words.
HEAD_MS = 110          # Kept before the voice starts (the breath in; the cut rule's handle, tightened for a Short).
TAIL_MS = 130          # Kept after the voice stops (the word's tail).
JOIN_MS = 120          # Two kept parts closer than this stay one part (no cut for a tiny pause).


def voiced_runs(levels, *, window_ms: int = 20, threshold_db: float = VOICE_DB, bridge_ms: int = BRIDGE_MS,
                min_ms: int = MIN_VOICE_MS) -> list[list[int]]:
    """[[start, end]] ms where the voice is: windows over ``threshold_db``, gaps under ``bridge_ms`` bridged,
    runs under ``min_ms`` dropped."""
    runs, start = [], None
    for index, level in enumerate(list(levels) + [-200.0]):
        if level > threshold_db and start is None:
            start = index
        elif level <= threshold_db and start is not None:
            runs.append([start * window_ms, index * window_ms])
            start = None
    merged = []
    for run in runs:
        if merged and run[0] - merged[-1][1] < bridge_ms:
            merged[-1][1] = run[1]
        else:
            merged.append(run)
    return [run for run in merged if run[1] - run[0] >= min_ms]


def keep_ranges(runs, duration_ms: int, *, head_ms: int = HEAD_MS, tail_ms: int = TAIL_MS, join_ms: int = JOIN_MS,
                drop=()) -> list[list[int]]:
    """The recording's parts to keep: each voiced run with ``head_ms`` before and ``tail_ms`` after, parts closer
    than ``join_ms`` joined; ``drop`` [[start, end]]: spoken parts to leave out too (a false start, a repeat)."""
    parts = []
    for start, end in runs:
        if any(d0 - 60 <= start and end <= d1 + 60 for d0, d1 in drop):  # word times are tens of ms off
            continue
        part = [max(0, int(start) - head_ms), min(int(duration_ms), int(end) + tail_ms)]
        if parts and part[0] - parts[-1][1] < join_ms:
            parts[-1][1] = max(parts[-1][1], part[1])
        else:
            parts.append(part)
    return parts


def whole_ms_step(fps) -> int:
    """The smallest number of frames whose time is a whole millisecond (30 fps: 3 frames = 100 ms; 25 fps: 1),
    or 1 when that is more than 3 frames (29.97 fps)."""
    rate = Fraction(fps).limit_denominator(1001)
    for step in (1, 2, 3):
        if (step * 1000 * rate.denominator) % rate.numerator == 0:
            return step
    return 1


def find_retakes(words, *, min_words: int = 2, max_words_apart: int = 8, max_seconds: float = 6.0) -> list[list]:
    """The false starts and retakes of a talk: a run of at least ``min_words`` words said again soon after (within
    ``max_words_apart`` words and ``max_seconds``). The LAST take is kept; each earlier one is returned as
    [start, end, text] - from its first word to just before the retake (cut it in the pause there). ``words``:
    [start, end, text] heard phrase by phrase (a whole-talk transcript often hides repeats)."""
    keys = word_keys(words)
    drops, index = [], 0
    while index < len(words):
        best = None
        for later in range(index + min_words, min(len(words), index + max_words_apart + 1)):
            size = 0
            while (later + size < len(words) and index + size < later and keys[index + size]
                   and keys[index + size] == keys[later + size]):
                size += 1
            if size >= min_words and float(words[later][0]) - float(words[index][0]) <= max_seconds * 1000:
                best = later
                break
        if best is None:
            index += 1
            continue
        drops.append([int(words[index][0]), int(words[best][0]),
                      " ".join(str(w[2]) for w in words[index:best])])
        index = best
    return drops


def snap_keep(keep, fps) -> list[list[int]]:
    """The kept parts with both ends on frames whose time is a whole millisecond (a part only grows): an export
    showed a black frame at a join that fell between two milliseconds (16 Nov 2026, 30 fps: frames 41, 122 ...)."""
    rate = Fraction(fps).limit_denominator(1001)
    step = whole_ms_step(fps)
    out = []
    for start, end in keep:
        first = math.floor(Fraction(int(start)) * rate / 1000 / step) * step
        last = math.ceil(Fraction(int(end)) * rate / 1000 / step) * step
        a, b = (int(round(Fraction(frame * 1000) / rate)) for frame in (first, last))
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        elif b > a:
            out.append([a, b])
    return out


def timeline_places(keep, fps) -> list[tuple[int, int, int]]:
    """(timeline start, source in, duration) of each snapped part (snap_keep), laid end to end."""
    places, position = [], 0
    for start, end in keep:
        places.append((position, int(start), int(end) - int(start)))
        position += int(end) - int(start)
    return places


def to_timeline(source_ms: float, keep) -> int:
    """Where ``source_ms`` of the recording lands on the tightened timeline (a removed time: the next kept part's
    start)."""
    position = 0
    for start, end in keep:
        if source_ms < start:
            return int(position)
        if source_ms <= end:
            return int(round(position + source_ms - start))
        position += end - start
    return int(position)


def timeline_words(words, keep) -> list[list]:
    """The words on the tightened timeline [start, end, text] (a word's time is clipped to what was kept)."""
    out = []
    for start, end, text in words:
        a, b = to_timeline(start, keep), to_timeline(end, keep)
        out.append([a, max(a + 1, b), text])
    return out


# ============================================================================= 3. the UI moments
_MEASURED: dict[str, tuple[float, float]] = {}


def _urdu(text: str) -> bool:
    import motion_look
    return motion_look.is_urdu_or_arabic(text)


def _alpha(colour: str, share: float) -> str:
    return colour[:7] + f"{max(0, min(255, round(share * 255))):02x}"


def _keys(points) -> list[dict]:
    out, last = [], -1
    for t, v, ease in points:
        t = int(round(t))
        if t <= last:
            continue
        out.append({"t": t, "v": float(v), "ease": ease})
        last = t
    return out


def _fade(life: int, enter: int = ENTER_MS, leave: int = EXIT_MS) -> list[dict]:
    """Opacity keys: in over ``enter`` ms, out over the last ``leave`` ms of a ``life`` ms layer."""
    life = max(3, int(life))
    enter = max(1, min(enter, life // 3))
    leave = max(1, min(leave, life // 3))
    return _keys([(0, 0.0, "Ease Out"), (enter, 1.0, "hold"), (life - leave, 1.0, "Exit"), (life, 0.0, "linear")])


def _text(text: str, px: float, fill: str, *, serif: bool = False, bold: bool = True, align: str = "center",
          max_width: float | None = None) -> dict:
    """A text layer (no id, time or place yet): the sans (bold) or the italic serif; Urdu and Arabic-script text in
    Nastaliq, a little larger, with a stroke of its own colour (a thin Nastaliq cannot be read on footage)."""
    urdu = _urdu(text)
    font = URDU if urdu else (SERIF if serif else SANS)
    size = px * (1.1 if urdu else 1.0)
    layer = {"kind": "text", "text": str(text), "font": font, "font_size": round(max(4.0, size), 1), "fill": fill,
             "align": "right" if urdu and align == "left" else align}
    if bold and not serif and not urdu:
        layer["bold"] = True
    if max_width:
        layer["max_width"] = round(max_width, 1)
    if urdu:
        layer["stroke"] = {"color": fill[:7], "width": round(max(1.5, size / 40), 1)}
    return layer


def measure(layer: dict) -> tuple[float, float]:
    """The ink size (w, h) of a text layer as overlay_renderer draws it (Qt shapes it once; kept per text). Qt's
    font list is put back as it was (measuring is not drawing)."""
    import overlay_renderer
    probe = {key: layer[key] for key in ("text", "font", "font_size", "bold", "max_width", "align", "stroke")
             if key in layer}
    key = json.dumps(probe, sort_keys=True, ensure_ascii=False)
    if key not in _MEASURED:
        import fonts
        saved = fonts.state()
        try:
            checked = overlay_renderer.validate_plan({"width": 16, "height": 16, "duration_ms": 1, "layers": [
                {**probe, "id": "measure", "kind": "text", "duration_ms": 1}]})["layers"][0]
            box = overlay_renderer.shape_text(checked)["box"]
        finally:
            if fonts.state() != saved:
                fonts.restore(saved)
        _MEASURED[key] = (float(box[2]), float(box[3]))
    return _MEASURED[key]


def _fit(layer: dict, width: float) -> tuple[dict, float, float]:
    """The text made smaller until it is at most ``width`` wide; (layer, w, h)."""
    w, h = measure(layer)
    if w > width:
        layer = {**layer, "font_size": round(max(4.0, layer["font_size"] * width / w * 0.98), 1)}
        if "stroke" in layer:
            layer["stroke"] = {**layer["stroke"], "width": round(max(1.2, layer["font_size"] / 40), 1)}
        w, h = measure(layer)
    return layer, w, h


def _rect(w: float, h: float, radius: float, fill, **extra) -> dict:
    return {"kind": "shape", "shape": "rect", "width": round(max(0.5, w), 2), "height": round(max(0.5, h), 2),
            "radius": round(max(0.0, min(radius, w / 2, h / 2)), 2), "fill": fill, **extra}


def _ellipse(w: float, h: float, fill, **extra) -> dict:
    return {"kind": "shape", "shape": "ellipse", "width": round(max(0.5, w), 2), "height": round(max(0.5, h), 2),
            "fill": fill, **extra}


def _circle_path(cx: float, cy: float, r: float, start_deg: float = -90.0) -> list:
    """A circle as cubic arcs from ``start_deg`` (-90 = the top), clockwise on the screen."""
    path, k = [], 4 / 3 * math.tan(math.pi / 8)
    for quarter in range(4):
        a0 = math.radians(start_deg + 90 * quarter)
        a1 = math.radians(start_deg + 90 * (quarter + 1))
        p0 = (cx + r * math.cos(a0), cy + r * math.sin(a0))
        p3 = (cx + r * math.cos(a1), cy + r * math.sin(a1))
        c1 = (p0[0] - k * r * math.sin(a0), p0[1] + k * r * math.cos(a0))
        c2 = (p3[0] + k * r * math.sin(a1), p3[1] - k * r * math.cos(a1))
        if not path:
            path.append(["M", round(p0[0], 2), round(p0[1], 2)])
        path.append(["C", *(round(v, 2) for v in (*c1, *c2, *p3))])
    return path


def _glass(w: float, h: float, unit: float, *, radius: float = 0.0, alpha: float = GLASS_ALPHA) -> dict:
    """A dark glass card: dark fill, a thin light border, a soft shadow."""
    return _rect(w, h, radius or 0.032 * unit, _alpha(GLASS, alpha),
                 stroke={"color": _alpha(LINE, 0.16), "width": round(max(1.0, 0.0022 * unit), 1)},
                 glow={"color": SHADOW, "radius": round(max(1.0, 0.03 * unit), 1), "strength": 0.45})


def _shadow(unit: float, strength: float = 0.7) -> dict:
    """A soft dark shadow round words on bright footage (a glow at zero distance)."""
    return {"color": SHADOW, "radius": round(max(1.0, 0.012 * unit), 1), "strength": strength}


def _person(cx: float, cy: float, side: float, fill: str) -> list[dict]:
    """A generic person glyph (a head and shoulders) as two shape layers' plain data, centred at cx, cy."""
    head = {**_ellipse(0.42 * side, 0.42 * side, fill), "_at": (cx, cy - 0.17 * side)}
    w, h = 0.78 * side, 0.36 * side
    top = cy + 0.1 * side
    k = 0.55
    body = {"kind": "shape", "shape": "path", "fill": fill, "_at": None,
            "path": [["M", cx - w / 2, top + h], ["C", cx - w / 2, top + h * (1 - k), cx - w * 0.28, top, cx, top],
                     ["C", cx + w * 0.28, top, cx + w / 2, top + h * (1 - k), cx + w / 2, top + h], ["Z"]]}
    body["path"] = [[item[0], *(round(v, 2) for v in item[1:])] for item in body["path"]]
    return [head, body]


def _play(cx: float, cy: float, side: float, fill: str) -> dict:
    """A play triangle (a path in plan pixels)."""
    return {"kind": "shape", "shape": "path", "fill": fill,
            "path": [["M", round(cx - 0.36 * side, 2), round(cy - 0.5 * side, 2)],
                     ["L", round(cx + 0.5 * side, 2), round(cy, 2)],
                     ["L", round(cx - 0.36 * side, 2), round(cy + 0.5 * side, 2)], ["Z"]]}


def number_text(value: float, decimals: int = 0, prefix: str = "", suffix: str = "", digits: str = "western") -> str:
    """A number with thousands separators, a prefix and a suffix; Urdu / Eastern Arabic digits when asked."""
    text = f"{value:,.{max(0, int(decimals))}f}"
    if digits in ("urdu", "eastern"):
        table = "۰۱۲۳۴۵۶۷۸۹" if digits == "urdu" else "٠١٢٣٤٥٦٧٨٩"
        text = "".join(table[int(ch)] if ch.isdigit() else ("٬" if ch == "," else ch) for ch in text)
    return f"{prefix}{text}{suffix}"


def count_values(start: float, end: float, steps: int, *, decimals: int = 0, prefix: str = "", suffix: str = "",
                 digits: str = "western") -> list[str]:
    """The texts a rolling number shows: ``steps`` values from start to end, eased out (fast first, then
    settling), no value shown twice in a row; counts down when end < start."""
    out = []
    for index in range(max(2, int(steps))):
        share = index / (max(2, int(steps)) - 1)
        eased = 1 - (1 - share) ** 3
        value = start + (end - start) * eased
        if decimals == 0:
            value = round(value)
        text = number_text(value, decimals, prefix, suffix, digits)
        if not out or out[-1] != text:
            out.append(text)
    final = number_text(end, decimals, prefix, suffix, digits)
    if out[-1] != final:
        out.append(final)
    return out


class _Plan:
    """Collects a moment's layers: ``add(layer, ident, cx, cy, start, life, **transform)``; ids stay unique."""

    def __init__(self, width: int, height: int, duration: int):
        self.width, self.height, self.duration = float(width), float(height), int(duration)
        self.unit = float(min(width, height))
        self.layers: list[dict] = []
        self._ids: set[str] = set()

    def add(self, layer: dict, ident: str, x, y, start: int = 0, life: int | None = None, **transform) -> dict:
        start = max(0, int(start))
        life = int(self.duration - start if life is None else life)
        life = max(1, min(life, self.duration - start)) if start < self.duration else 1
        name, number = ident, 2
        while name in self._ids:
            name, number = f"{ident}-{number}", number + 1
        self._ids.add(name)
        item = {key: value for key, value in layer.items() if not key.startswith("_")}
        item.update(id=name, start_ms=start, duration_ms=life)
        moves = {name: value if isinstance(value, list) else round(float(value), 2)
                 for name, value in (("x", x), ("y", y)) if value is not None}
        moves.update(transform)
        item["transform"] = moves
        self.layers.append(item)
        return item

    def counter(self, values: list[str], ident: str, *, px: float, fill: str, x: float, y: float, begin: int,
                spread: int, life_end: int | None = None, align: str = "center", serif: bool = False,
                glow: dict | None = None, opacity=None) -> float:
        """A rolling number: each value its own text layer for its share of ``spread`` ms (the last one holds to
        ``life_end``). ``align`` left: x is the left edge. Returns the widest value's width."""
        end = self.duration if life_end is None else life_end
        step = max(1, spread // max(1, len(values) - 1)) if len(values) > 1 else spread
        widest = 0.0
        for index, value in enumerate(values):
            start = begin + index * step
            stop = end if index == len(values) - 1 else start + step
            if start >= end:
                break
            layer = _text(value, px, fill, serif=serif)
            if glow:
                layer["glow"] = glow
            w, _h = measure(layer)
            widest = max(widest, w)
            cx = x + w / 2 if align == "left" else (x - w / 2 if align == "right" else x)
            # Only the first value fades in and only the last fades out: a value shown for 80 ms with its own
            # fade-in never reaches full opacity (the counter would flicker, half see-through).
            life = stop - start
            last = index == len(values) - 1
            if index == 0 and opacity is not None:
                extra = {"opacity": opacity}
            elif last and opacity is not None and life > 260:
                extra = {"opacity": _keys([(0, 1.0, "hold"), (life - 220, 1.0, "Exit"), (life, 0.0, "linear")])}
            else:
                extra = {}
            self.add(layer, f"{ident}{index}", cx, y, start, stop - start, **extra)
        return widest


def _check_text(value, where: str, *, limit: int = MAX_TEXT) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > limit:
        raise MomentError(f"{where} is too long (at most {limit} letters).")
    from caption_translate import arabic_spans
    if text and arabic_spans(text):
        raise MomentError(f"{where} holds an Arabic quotation (a verse, a hadith or a dua). It is never put in a "
                          "motion piece; show it with Quran captions instead.")
    return text


def _affix(value, where: str) -> str:
    """A number's prefix or suffix ("$", " h", "%", "/5"): short, its spaces kept."""
    text = str(value or "")
    if len(text) > 12 or not text.isprintable():
        raise MomentError(f"{where} is a short prefix or suffix (at most 12 letters).")
    _check_text(text, where, limit=12)
    return text


def _colour(value, default: str, where: str) -> str:
    if value in (None, ""):
        return default
    if not (isinstance(value, str) and len(value) == 7 and value.startswith("#")
            and all(ch in "0123456789abcdefABCDEF" for ch in value[1:])):
        raise MomentError(f"{where} is a colour #RRGGBB.")
    return value.lower()


def _number(value, where: str, low: float, high: float) -> float:
    if type(value) not in (int, float) or not low <= value <= high:
        raise MomentError(f"{where} is a number from {low:g} to {high:g}.")
    return float(value)


def _whole(value, where: str, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise MomentError(f"{where} is a whole number from {low} to {high}.")
    return value


def _texts(value, where: str, low: int = 0, high: int = MAX_ITEMS) -> list[str]:
    if value in (None, ""):
        value = []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not low <= len(value) <= high:
        raise MomentError(f"{where} is a list of {low} to {high} short texts.")
    return [_check_text(item, f"{where} item {number + 1}", limit=60) for number, item in enumerate(value)]


# ----------------------------------------------------------------------------- the moments' builders
def _arc_path(r: float, a0: float, a1: float) -> list:
    """A circular arc (degrees, clockwise on the screen from the +x axis) around 0, 0 as cubic pieces."""
    path, steps = [], max(1, math.ceil(abs(a1 - a0) / 90))
    span = (a1 - a0) / steps
    k = 4 / 3 * math.tan(math.radians(span) / 4)
    for step in range(steps):
        s0, s1 = math.radians(a0 + step * span), math.radians(a0 + (step + 1) * span)
        p0 = (r * math.cos(s0), r * math.sin(s0))
        p3 = (r * math.cos(s1), r * math.sin(s1))
        c1 = (p0[0] - k * r * math.sin(s0), p0[1] + k * r * math.cos(s0))
        c2 = (p3[0] + k * r * math.sin(s1), p3[1] - k * r * math.cos(s1))
        if not path:
            path.append(["M", round(p0[0], 2), round(p0[1], 2)])
        path.append(["C", *(round(v, 2) for v in (*c1, *c2, *p3))])
    return path


# Every size below is a share of the frame's WIDTH (W), measured on training video b1v03 (16 Nov 2026).
def _value_ring(p: _Plan, a: dict) -> None:
    """A big number counting inside a thick ring of segments (one per letter: weekdays, prayers, steps) that fill
    in turn; small letters round it and a small pill. Translucent grey like a pro's HUD. At warn_ms it is the SAME
    ring that turns bad: the segments keep filling while their colour eases from grey to dark red over
    warn_fade_ms, with the blur and the dimming coming in gradually (b1v03 2.8-4.4 s)."""
    W, duration = p.width, p.duration
    cx, cy = p.width * a["x"], p.height * a["y"]
    r = a["size"] * W / 2
    sw = a["thickness"] * W
    count_ms = min(a["count_ms"], duration)
    warn = a["warn_ms"] if 0 < a["warn_ms"] < duration else duration
    fade_ms = max(1, min(a["warn_fade_ms"], duration - warn)) if warn < duration else 1
    n = max(3, len(a["letters"]) or 7)
    gap = 7.0
    step = 360.0 / n
    base = a["start_angle"]  # where the first segment starts (degrees; -90 = the top)
    end_fill = max(count_ms + 1, duration - 300)
    filled = a["ring"] * n

    def progress(t: float) -> float:
        """How many segments are full at t: up to ring*n by count_ms; after warn_ms they go on to all n."""
        if t <= count_ms:
            return filled * t / max(1, count_ms)
        if t <= warn or warn >= duration:
            return filled
        return filled + (n - filled) * min(1.0, (t - warn) / max(1, end_fill - warn))

    def crossing(level: float) -> float | None:
        """When progress reaches level (None: never)."""
        if level <= filled:
            return count_ms * level / max(filled, 1e-6)
        if warn >= duration:
            return None
        return warn + (level - filled) / max(n - filled, 1e-6) * (end_fill - warn)

    grow = _keys([(0, 0.94, "Ease Out"), (400, 1.0, "hold")])
    whole = _fade(duration, 300, 300)
    grey_out = _keys([(0, 0.0, "Ease Out"), (300, 1.0, "hold"), (warn, 1.0, "ease_in_out"), (warn + fade_ms, 0.0,
                                                                                            "hold")]) \
        if warn < duration else whole
    red_in = _keys([(0, 0.0, "hold"), (warn, 0.0, "ease_in_out"), (warn + fade_ms, a["warn_opacity"], "hold"),
                    (max(warn + fade_ms + 1, duration - 250), a["warn_opacity"], "Exit"), (duration, 0.0, "linear")])
    blur = round(0.01 * W, 1)
    for index in range(n):
        a0 = base + index * step + gap / 2
        arc = {"kind": "shape", "shape": "path", "path": _arc_path(r, a0, a0 + step - gap), "fill": None,
               "anchor": [0, 0]}
        p.add({**arc, "stroke": {"color": _alpha(a["track_color"], a["track_alpha"]), "width": round(sw, 1),
                                 "cap": "butt"}}, f"track{index}", cx, cy, 0, duration, scale=grow, opacity=whole)
        begin, finish = crossing(index), crossing(index + 1)
        if begin is None or begin >= duration:
            continue
        moments = {0, count_ms, warn, end_fill, duration, begin} | ({finish} if finish is not None else set())
        draw_keys = _keys([(t, min(1.0, max(0.0, progress(t) - index)), "linear")
                           for t in sorted(int(round(m)) for m in moments if 0 <= m <= duration)])
        p.add({**arc, "stroke": {"color": _alpha(a["color"], a["opacity"]), "width": round(sw, 1), "cap": "butt"}},
              f"seg{index}", cx, cy, 0, duration, scale=grow, opacity=grey_out, draw=draw_keys)
        if warn < duration:
            p.add({**arc, "blur": blur, "stroke": {"color": a["warn_color"], "width": round(sw * 1.05, 1),
                                                   "cap": "butt"}},
                  f"seg{index}-warn", cx, cy, 0, duration, scale=grow, opacity=red_in, draw=draw_keys)
    letter_r = r + sw / 2 + 0.045 * W
    letters_dim = _keys([(0, 0.0, "Ease Out"), (300, 1.0, "hold"), (warn, 1.0, "ease_in_out"),
                         (warn + fade_ms, 0.35, "hold"), (max(warn + fade_ms + 1, duration - 250), 0.35, "Exit"),
                         (duration, 0.0, "linear")]) if warn < duration else whole
    for index, letter in enumerate(a["letters"]):
        angle = math.radians(base + index * step + step / 2)
        layer = _text(letter, 0.026 * W, _alpha(a["letter_color"], 0.75))
        p.add(layer, f"letter{index}", cx + letter_r * math.cos(angle), cy + letter_r * math.sin(angle), 0, duration,
              opacity=letters_dim)
    ny = cy + a["number_dy"] * W
    if a["label"]:
        label = a["label"].upper() if not _urdu(a["label"]) else a["label"]
        p.add(_text(label, 0.022 * W, _alpha(a["letter_color"], 0.8)), "label", cx, ny - a["label_gap"] * W, 0,
              duration, opacity=grey_out)
        if warn < duration:
            layer = _text(label, 0.022 * W, a["warn_color"])
            layer["blur"] = round(0.003 * W, 1)
            p.add(layer, "label-warn", cx, ny - a["label_gap"] * W, 0, duration, opacity=red_in)
    values = count_values(a["from"], a["to"], 18, decimals=a["decimals"], prefix=a["prefix"], suffix=a["suffix"],
                          digits=a["digits"])
    px = a["number_size"] * W
    number_fill = _alpha(a["number_color"], a["opacity"])
    # The rolling number; its last value stays and eases into the red one.
    p.counter(values[:-1], "num", px=px, fill=number_fill, x=cx, y=ny, begin=0,
              spread=int(count_ms * (len(values) - 2) / max(1, len(values) - 1)), life_end=int(count_ms),
              opacity=_keys([(0, 0.0, "Ease Out"), (120, 1.0, "hold")]))
    last_start = int(count_ms)
    if last_start < duration:
        last = _text(values[-1], px, number_fill)
        fade_last = _keys([(0, 1.0, "hold"), (max(1, warn - last_start), 1.0, "ease_in_out"),
                           (max(2, warn - last_start + fade_ms), 0.0, "hold")]) if warn < duration else \
            _fade(duration - last_start, 1, 300)
        p.add(last, "num-last", cx, ny, last_start, duration - last_start, opacity=fade_last)
        if warn < duration:
            red = _text(values[-1], px, a["warn_color"])
            red["blur"] = round(0.006 * W, 1)
            p.add(red, "num-warn", cx, ny, 0, duration, opacity=red_in,
                  scale=_keys([(0, 1.0, "hold"), (warn, 1.0, "Ease Out"), (warn + fade_ms, 1.04, "hold")]))

    def pill(text: str, px_x: float, px_y: float, colour: str, ident: str, opacity):
        words = _text(text, 0.022 * W, colour)
        w, h = measure(words)
        pw, ph = w + 0.035 * W, h + 0.022 * W
        p.add(_rect(pw, ph, ph / 2, _alpha("#141414", 0.55), stroke={"color": _alpha(colour[:7], 0.45),
                                                                      "width": max(1.0, 0.002 * W)}),
              f"{ident}-box", px_x, px_y, 0, duration, opacity=opacity)
        p.add(words, f"{ident}-text", px_x, px_y, 0, duration, opacity=opacity)

    if a["pill"]:
        pill(a["pill"], cx + a["pill_dx"] * W, cy + a["pill_dy"] * W, _alpha(a["letter_color"], 0.95), "pill",
             _keys([(0, 0.0, "hold"), (200, 0.0, "Ease Out"), (400, 1.0, "hold"), (warn, 1.0, "ease_in_out"),
                    (warn + fade_ms, 0.0, "hold")]) if warn < duration else _fade(duration, 300, 300))
    if a["warn_pill"] and warn < duration:
        words = _text(a["warn_pill"], 0.024 * W, a["warn_color"])
        words["blur"] = round(0.002 * W, 1)
        p.add(words, "warn-pill", cx + a["warn_pill_dx"] * W, cy + a["warn_pill_dy"] * W, 0, duration,
              opacity=red_in)


def _media_card(p: _Plan, a: dict) -> None:
    """A translucent dark glass card of a video or lesson (measured on b1v03: 0.70 W wide, 0.44 of that tall): a
    thumbnail with a play button and a progress line, a small kicker, a title that changes with each step and a
    grey line under it; below, two small labels with big numbers - the first counts, the second stays."""
    W, duration = p.width, p.duration
    cw = a["size"] * W
    ch = 0.44 * cw
    cx, cy = p.width * a["x"], p.height * a["y"]
    left, top = cx - cw / 2, cy - ch / 2
    rise = 0.02 * W
    fade = _fade(duration, 280, 260)

    def place(layer, ident, x, y, start=0, life=None, **extra):
        life = duration - start if life is None else life
        moving = _keys([(0, y + rise, "Ease Out"), (320, y, "hold")]) if start == 0 else y
        p.add(layer, ident, x, moving, start, life, opacity=extra.pop("opacity", fade), **extra)

    place(_rect(cw, ch, 0.035 * cw, _alpha(a["fill"], a["opacity"]),
                stroke={"color": _alpha(LINE, 0.13), "width": max(1.0, 0.0018 * W)},
                glow={"color": SHADOW, "radius": round(0.02 * W, 1), "strength": 0.35}), "card", cx, cy)
    tw, th = 0.355 * cw, 0.2 * cw
    tx, ty = left + 0.036 * cw + tw / 2, top + 0.028 * cw + th / 2
    place(_rect(tw, th, 0.022 * cw, {"type": "linear", "x1": 0, "y1": 0, "x2": tw, "y2": th,
                                     "stops": [[0, "#25272c"], [1, "#0c0d10"]]},
                stroke={"color": _alpha(LINE, 0.1), "width": 1.0}), "thumb", tx, ty)
    place(_play(0, 0, 0.045 * cw, _alpha(TEXT, 0.92)), "play", tx + 0.004 * cw, ty)
    bar_y = ty + th / 2 + 0.012 * cw
    place(_rect(tw * 0.94, 0.007 * cw, 0.0035 * cw, _alpha(LINE, 0.18)), "bar", tx, bar_y)
    progress = a["progress"]
    place(_rect(tw * 0.94 * progress, 0.007 * cw, 0.0035 * cw, a["accent"]), "bar-fill",
          tx - tw * 0.47 + tw * 0.47 * progress, bar_y)
    col = left + 0.43 * cw
    room = left + cw - col - 0.04 * cw
    if a["kicker"]:
        layer, w, _h = _fit(_text(a["kicker"].upper() if not _urdu(a["kicker"]) else a["kicker"], 0.026 * cw,
                                  MUTED, bold=False), room)
        place(layer, "kicker", col + w / 2, top + 0.052 * cw)
    titles = a["titles"] or [""]
    steps = len(titles)
    count_start, count_ms = a["count_start_ms"], a["count_ms"]
    for index, title in enumerate(titles):
        start = 0 if index == 0 else count_start + index * count_ms // steps
        end = duration if index == steps - 1 else count_start + (index + 1) * count_ms // steps
        if start >= duration or not title:
            continue
        layer, w, _h = _fit(_text(title, 0.045 * cw, TEXT), room)
        ty_title = top + 0.109 * cw
        opacity = _fade(end - start, 280 if index == 0 else 90, 260 if index == steps - 1 else 80)
        place(layer, f"title{index}", col + w / 2, ty_title, start, end - start, opacity=opacity)
        if a["subtitles"]:
            sub = a["subtitles"][min(index, len(a["subtitles"]) - 1)]
            layer, w, _h = _fit(_text(sub, 0.03 * cw, MUTED, bold=False), room)
            place(layer, f"subtitle{index}", col + w / 2, top + 0.156 * cw, start, end - start, opacity=opacity)
    for index, stat in enumerate(a["stats"][:2]):
        sx = left + (0.055 if index == 0 else 0.55) * cw
        if stat.get("label"):
            label, w, _h = _fit(_text(stat["label"].upper() if not _urdu(stat["label"]) else stat["label"],
                                      0.025 * cw, MUTED, bold=False), 0.4 * cw)
            place(label, f"stat{index}-label", sx + w / 2, top + 0.29 * cw)
        big_y = top + 0.355 * cw
        if "to" in stat:
            values = count_values(float(stat.get("from", 0)), float(stat["to"]), 14, prefix=stat.get("prefix", ""),
                                  suffix=stat.get("suffix", ""), decimals=int(stat.get("decimals", 0)))
            first = _text(values[0], 0.075 * cw, TEXT)
            w0, _h0 = measure(first)
            place(first, f"stat{index}-first", sx + w0 / 2, big_y, 0, max(1, count_start),
                  opacity=_fade(max(3, count_start), 280, 1))
            p.counter(values[1:], f"stat{index}-n", px=0.075 * cw, fill=TEXT, x=sx, y=big_y, begin=count_start,
                      spread=count_ms, align="left", opacity=_fade(duration - count_start, 1, 260))
        else:
            layer = _text(str(stat.get("value", "")) or "0", 0.075 * cw, TEXT)
            w, _h = measure(layer)
            place(layer, f"stat{index}-value", sx + w / 2, big_y)


def _paper_fall(p: _Plan, a: dict) -> None:
    """Things fly across the frame: a keyed stock video (video: a WebM with transparency, e.g. banknotes) or drawn
    paper notes; with wipe, the last wipe_ms grow it huge and blurred to fill the frame (the wipe to the next
    shot)."""
    import random
    W, H, duration = p.width, p.height, p.duration
    wipe_ms = min(a["wipe_ms"], duration // 2) if a["wipe"] else 0
    fly_end = duration - wipe_ms
    if a["video"]:
        vw, vh = a["video_size"] or [1920, 1080]
        scale = a["size"] * W / vw
        size = [round(vw * scale, 1), round(vh * scale, 1)]
        x, y = p.width * a["x"], p.height * a["y"]
        layer = {"kind": "movie", "file": a["video"], "key": "alpha", "size": size, "loop": False,
                 "speed": a["speed"], "blur": a["blur"] * W}
        p.add(layer, "fly", x, y, 0, duration, opacity=_keys([(0, 0.0, "linear"), (60, 1.0, "hold"),
                                                              (max(61, duration - 160), 1.0, "Exit"),
                                                              (duration, 0.0, "linear")]))
        if wipe_ms:
            # The object at wipe_anchor (shares of the video, e.g. the biggest banknote at that moment) grows from
            # where it is to fill the frame, blurred.
            ax, ay = a["wipe_anchor"]
            fill = max(2, int(wipe_ms * 0.6))  # it fills the frame early, then holds while it is cut away
            grow = _keys([(0, 1.0, "Ease In"), (fill, a["wipe_scale"], "hold")])
            from_x, from_y = x - size[0] / 2 + ax * size[0], y - size[1] / 2 + ay * size[1]
            p.add({**layer, "blur": 0.02 * W, "offset_ms": int(fly_end * a["speed"]),
                   "anchor": [round(ax * size[0], 1), round(ay * size[1], 1)]}, "wipe",
                  _keys([(0, from_x, "Ease In"), (fill, W / 2, "hold")]),
                  _keys([(0, from_y, "Ease In"), (fill, H / 2, "hold")]), fly_end, wipe_ms, scale=grow)
        return
    rng = random.Random(a["seed"])
    w0, h0 = 0.32 * W, 0.16 * W

    def note(scale: float) -> list[dict]:
        w, h = w0 * scale, h0 * scale
        return [_rect(w, h, 0.03 * w, {"type": "linear", "x1": 0, "y1": 0, "x2": w, "y2": h,
                                       "stops": [[0, a["color"]], [1, _mix(a["color"], "#6d7466", 0.35)]]},
                      stroke={"color": _alpha("#3d4a3a", 0.5), "width": max(1.0, 0.006 * w)})]

    for index in range(a["count"]):
        start = int(fly_end * 0.6 * index / max(1, a["count"]))
        life = max(200, fly_end - start)
        scale = rng.uniform(0.7, 1.25)
        moves = {"x": _keys([(0, W * rng.uniform(0.75, 1.15), "linear"), (life, W * rng.uniform(-0.25, 0.45),
                                                                          "linear")]),
                 "y": _keys([(0, -0.1 * H - rng.uniform(0, 0.1) * H, "linear"), (life, H * rng.uniform(0.45, 1.1),
                                                                                 "linear")]),
                 "rotation": _keys([(0, rng.uniform(-40, 40), "linear"), (life, rng.uniform(-260, 260), "linear")])}
        for number, part in enumerate(note(scale)):
            p.add({**part, "blur": 5.0}, f"note{index}-{number}", moves["x"], moves["y"], start, life,
                  rotation=moves["rotation"])
    if wipe_ms:
        for number, part in enumerate(note(1.0)):
            p.add({**part, "blur": 12.0}, f"wipe-{number}",
                  _keys([(0, W * 0.85, "Ease In"), (wipe_ms, W * 0.5, "hold")]),
                  _keys([(0, H * 0.15, "Ease In"), (wipe_ms, H * 0.5, "hold")]), fly_end, wipe_ms,
                  scale=_keys([(0, 1.0, "Ease In"), (wipe_ms, 9.0, "hold")]))


def _mix(colour: str, other: str, share: float) -> str:
    a = [int(colour[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(other[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * share):02x}" for x, y in zip(a, b))


def _link_rows(p: _Plan, a: dict) -> None:
    """A person node ("You") with a dotted line drawing from it to 1-5 small rows that pop in one by one (b1v03:
    rows 0.29 W wide, 0.1 W apart; the node 0.5 W to the left of the rows' middle)."""
    W, duration = p.width, p.duration
    rows = a["rows"]
    rw, rh = a["size"] * W, 0.068 * W
    spacing = a["spacing"] * W
    cx, cy = p.width * a["x"], p.height * a["y"]
    node_x, node_y = cx + a["node_dx"] * W, cy + a["node_dy"] * W
    nr = 0.048 * W
    pop = _keys([(0, 0.7, "Back Out"), (260, 1.0, "hold")])
    p.add(_ellipse(2 * nr, 2 * nr, _alpha("#15171c", 0.85), stroke={"color": _alpha(LINE, 0.22), "width": 2}),
          "node", node_x, node_y, 0, duration, scale=pop, opacity=_fade(duration, 200))
    for number, part in enumerate(_person(0, 0, 1.0 * nr, _alpha("#e6e8ec", 0.95))):
        dx, dy = part["_at"] if part.get("_at") else (0, 0)
        extra = {} if part.get("_at") else {"anchor": [0, 0]}
        p.add({**part, **extra}, f"node-person{number}", node_x + dx, node_y + dy, 0, duration, scale=pop,
              opacity=_fade(duration, 200))
    if a["node_label"]:
        p.add(_text(a["node_label"], 0.024 * W, TEXT), "node-label", node_x, node_y + nr + 0.035 * W, 120,
              duration - 120, opacity=_fade(duration - 120, 200))
    rows_left = cx - rw / 2
    end_x, end_y = rows_left - 0.24 * W + rw * 0, node_y + 0.01 * W
    end_x = node_x + nr + (rows_left - node_x - nr) * 0.55
    dots = 12
    for index in range(dots):
        share = (index + 1) / (dots + 1)
        x = node_x + nr + 0.01 * W + share * (end_x - node_x - nr - 0.01 * W)
        y = node_y - 0.012 * W * math.sin(math.pi * share) + share * (end_y - node_y)
        start = 160 + int(a["line_ms"] * share)
        p.add(_ellipse(0.0075 * W, 0.0075 * W, _alpha(TEXT, 0.75)), f"dot{index}", x, y, start, duration - start,
              opacity=_fade(duration - start, 60))
    start = 160 + a["line_ms"]
    p.add(_ellipse(0.016 * W, 0.016 * W, a["accent"], glow={"color": a["accent"], "radius": round(0.01 * W, 1),
                                                           "strength": 0.6}),
          "dot-end", end_x, end_y, start, duration - start, scale=pop, opacity=_fade(duration - start, 80))
    stack = len(rows) * spacing - (spacing - rh)
    first = 160 + a["line_ms"] + 80
    for index, row in enumerate(rows):
        start = first + index * a["step_ms"]
        if start >= duration - 100:
            break
        life = duration - start
        ry = cy - stack / 2 + rh / 2 + index * spacing
        fade = _fade(life, 160)
        grow = _keys([(0, 0.85, "Back Out"), (240, 1.0, "hold")])
        p.add(_rect(rw, rh, 0.016 * W, _alpha("#15171c", 0.84), stroke={"color": _alpha(LINE, 0.14), "width": 1.5}),
              f"row{index}", cx, ry, start, life, opacity=fade, scale=grow)
        badge = 0.04 * W
        bx = rows_left + 0.018 * W + badge / 2
        p.add(_rect(badge, badge, 0.009 * W, _alpha(TEXT, 0.13)), f"row{index}-badge", bx, ry, start, life,
              opacity=fade, scale=grow)
        letter = row.get("badge") or (row.get("title", "?")[:1].upper())
        p.add(_text(letter, 0.02 * W, TEXT), f"row{index}-letter", bx, ry, start, life, opacity=fade, scale=grow)
        text_left = bx + badge / 2 + 0.018 * W
        room = rows_left + rw - text_left - 0.012 * W
        title, w, _h = _fit(_text(row.get("title", ""), 0.022 * W, TEXT), room)
        ty = ry - (0.011 * W if row.get("note") else 0)
        p.add(title, f"row{index}-title", text_left + w / 2, ty, start, life, opacity=fade)
        if row.get("note"):
            note, w2, _h2 = _fit(_text(row["note"], 0.016 * W, MUTED, bold=False), room - 0.014 * W)
            p.add(_ellipse(0.008 * W, 0.008 * W, a["accent"]), f"row{index}-mark", text_left + 0.004 * W,
                  ry + 0.014 * W, start, life, opacity=fade)
            p.add(note, f"row{index}-note", text_left + 0.014 * W + w2 / 2, ry + 0.014 * W, start, life, opacity=fade)


def _count_grid(p: _Plan, a: dict) -> None:
    """A big number counting up (its suffix in the accent) with a small label, over a fine dot grid that fills in
    row by row and a thin axis with labels - straight on the video, no card (b1v03: 0.37 W wide)."""
    W, duration = p.width, p.duration
    gw = a["size"] * W
    cols, rows = a["columns"], a["rows"]
    cell = gw / cols
    gh = rows * cell
    cx, cy = p.width * a["x"], p.height * a["y"]
    left = cx - gw / 2
    head = 0.115 * W
    total = head + gh + 0.07 * W
    top = cy - total / 2
    count_ms = min(a["count_ms"], duration - 200)
    values = count_values(a["from"], a["to"], 20, prefix=a["prefix"], digits=a["digits"])
    num_px = 0.075 * W
    num_y = top + 0.04 * W
    fade = _fade(duration, 220, 260)
    shadow = _shadow(W, 0.45)
    widest = p.counter(values, "num", px=num_px, fill=TEXT, x=left, y=num_y, begin=0, spread=count_ms,
                       align="left", glow=shadow, opacity=fade)
    if a["suffix"]:
        final_w = measure(_text(values[-1], num_px, TEXT))[0]
        layer = _text(a["suffix"], num_px, a["accent"])
        w, _h = measure(layer)
        p.add(layer, "suffix", left + max(widest, final_w) + 0.008 * W + w / 2, num_y, 0, duration, opacity=fade)
    if a["label"]:
        layer, w, _h = _fit(_text(a["label"], 0.017 * W, _alpha(TEXT, 0.7), bold=False), gw)
        p.add(layer, "label", left + w / 2, num_y + 0.05 * W, 0, duration, opacity=fade)
    grid_top = top + head
    fill_ms = min(a["fill_ms"], duration - 200)
    dot = cell * 0.42
    for row in range(rows):
        path = []
        y = grid_top + (rows - 1 - row) * cell + cell / 2
        for column in range(cols):
            x = left + column * cell + cell / 2
            path += [["M", round(x - dot / 2, 2), round(y - dot / 2, 2)], ["L", round(x + dot / 2, 2),
                                                                           round(y - dot / 2, 2)],
                     ["L", round(x + dot / 2, 2), round(y + dot / 2, 2)], ["L", round(x - dot / 2, 2),
                                                                           round(y + dot / 2, 2)], ["Z"]]
        start = int(120 + fill_ms * row / rows)
        p.add({"kind": "shape", "shape": "path", "path": path, "fill": _alpha(a["accent"], a["grid_alpha"])},
              f"grid{row}", None, None, start, duration - start, opacity=_fade(duration - start, 90, 260))
    axis_y = grid_top + gh + 0.02 * W
    p.add(_rect(gw, max(1.5, 0.0028 * W), 1, a["accent"]), "axis", cx, axis_y, 120, duration - 120,
          opacity=_fade(duration - 120, 200, 260), draw=_keys([(0, 0.0, "Move"), (fill_ms, 1.0, "hold")]))
    for index, label in enumerate(a["axis"]):
        share = (index + 0.5) / max(1, len(a["axis"]))
        p.add(_text(label, 0.016 * W, _alpha(TEXT, 0.6), bold=False), f"axis{index}", left + share * gw,
              axis_y + 0.03 * W, 200, duration - 200, opacity=_fade(duration - 200, 200, 260))


def _phone_stage(p: _Plan, a: dict) -> None:
    """A full-screen stage in one colour, a phone sliding in from the side with a generic profile page (avatar,
    three numbers, two buttons, a grid of post tiles) and words above it that build one by one (the newest grey);
    a line marked serif comes in the big cream italic serif."""
    unit, duration, width, height = p.unit, p.duration, p.width, p.height
    stage = a["color"]
    p.add(_rect(width + 4, height + 4, 0, {"type": "linear", "x1": 0, "y1": 0, "x2": 0, "y2": height,
                                           "stops": [[0, _mix(stage, "#ffffff", 0.04)], [1, _mix(stage, "#000000",
                                                                                                 0.12)]]}),
          "stage", width / 2, height / 2, 0, duration)
    pw = a["size"] * width
    ph = pw * 1.62
    cx, cy = width / 2, height * a["y"]
    enter = 320
    slide_x = _keys([(0, -pw, "Enter"), (enter, cx, "hold")])
    push = a["push_ms"]
    slide_y = _keys([(0, cy, "hold"), (push, cy, "Move"), (push + 300, cy - 0.025 * height, "hold")]) \
        if 0 < push < duration - 300 else cy

    def part(layer, ident, dx, dy, start=0, **extra):
        """A phone part placed by its middle at (dx, dy) from the phone's middle, moving with the phone."""
        x = [{**key, "v": round(key["v"] + dx, 2)} for key in slide_x]
        y = ([{**key, "v": round(key["v"] + dy, 2)} for key in slide_y] if isinstance(slide_y, list)
             else slide_y + dy)
        p.add(layer, ident, x, y, start, duration - start, **extra)

    blur = {"blur": 6.0}
    part(_rect(pw, ph, 0.07 * pw, "#000000", stroke={"color": _alpha("#ffffff", 0.18), "width": 2.5},
               glow={"color": SHADOW, "radius": 40, "strength": 0.5}), "phone", 0, 0)
    part({**_rect(pw * 0.9, ph * 0.94, 0.05 * pw, "#07080b"), **blur}, "screen-blur", 0, 0,
         opacity=_keys([(0, 1.0, "hold"), (enter, 0.0, "hold")]))
    top = -ph / 2 + 0.07 * pw
    s = pw  # Every size of the page as a share of the phone's width.
    handle, w, _h = _fit(_text(a["handle"], 0.05 * s, TEXT), 0.6 * s)
    part(handle, "handle", -0.43 * s + w / 2, top)
    part(_rect(0.055 * s, 0.055 * s, 0.012 * s, None, stroke={"color": TEXT, "width": 2.2}), "icon-add", 0.28 * s,
         top)
    for number in range(3):
        part(_rect(0.06 * s, 0.006 * s, 0.003 * s, TEXT), f"icon-menu{number}", 0.4 * s,
             top - 0.016 * s + number * 0.016 * s)
    av_y = top + 0.2 * s
    part(_ellipse(0.22 * s, 0.22 * s, "#8e939b"), "avatar", -0.32 * s, av_y)
    for number, item in enumerate(_person(0, 0, 0.2 * s, "#d9dce1")):
        if item.get("_at"):
            dx, dy = item["_at"]
            part(item, f"avatar-person{number}", -0.32 * s + dx, av_y + dy)
        else:
            body = {**item, "path": [[cmd[0], *(round(v, 2) for v in cmd[1:])] for cmd in item["path"]]}
            part({**body, "anchor": [0, 0]}, f"avatar-person{number}", -0.32 * s, av_y)
    for index, (value, label) in enumerate(a["stats"][:3]):
        x = -0.08 * s + index * 0.21 * s
        layer, w, _h = _fit(_text(value, 0.05 * s, TEXT), 0.2 * s)
        part(layer, f"stat{index}", x, av_y - 0.025 * s)
        layer, w, _h = _fit(_text(label, 0.033 * s, _alpha(TEXT, 0.85), bold=False), 0.2 * s)
        part(layer, f"stat{index}-label", x, av_y + 0.035 * s)
    y = av_y + 0.17 * s
    for index, line in enumerate([a["name"], *a["bio"]][:4]):
        if not line:
            continue
        layer, w, _h = _fit(_text(line, 0.036 * s, TEXT if index == 0 else _alpha(TEXT, 0.8), bold=index == 0),
                            0.86 * s)
        part(layer, f"bio{index}", -0.43 * s + w / 2, y)
        y += 0.05 * s
    y += 0.03 * s
    for index, label in enumerate(a["buttons"][:2]):
        x = -0.215 * s + index * 0.43 * s
        part(_rect(0.4 * s, 0.075 * s, 0.018 * s, "#25282e"), f"button{index}", x, y)
        layer, w, _h = _fit(_text(label, 0.032 * s, TEXT), 0.36 * s)
        part(layer, f"button{index}-text", x, y)
    y += 0.1 * s
    for index in range(3):
        part(_rect(0.07 * s, 0.05 * s, 0.01 * s, None, stroke={"color": _alpha(TEXT, 0.7 if index == 0 else 0.4),
                                                                "width": 2}),
             f"tab{index}", -0.3 * s + index * 0.3 * s, y)
    part(_rect(0.3 * s, 0.006 * s, 0, TEXT), "tab-line", -0.3 * s, y + 0.05 * s)
    tile = 0.3 * s
    grid_top = y + 0.07 * s
    for index in range(9):
        column, row = index % 3, index // 3
        tx = -0.31 * s + column * (tile + 0.01 * s)
        ty = grid_top + row * (tile + 0.01 * s) + tile / 2
        if ty + tile / 2 > ph / 2 - 0.03 * s:
            break
        part(_rect(tile, tile, 0, {"type": "linear", "x1": 0, "y1": 0, "x2": 0, "y2": tile,
                                   "stops": [[0, "#1b2a4a"], [1, "#05070c"]]}), f"tile{index}", tx, ty)
        mark = index % 6
        if mark == 0:
            part(_ellipse(0.12 * s, 0.12 * s, "#e9ecf2"), f"tile{index}-mark", tx, ty - 0.02 * s)
        elif mark == 1:
            for number, item in enumerate(_person(0, 0, 0.17 * s, "#c9ced8")):
                if item.get("_at"):
                    dx, dy = item["_at"]
                    part(item, f"tile{index}-p{number}", tx + dx, ty + dy)
                else:
                    part({**item, "anchor": [0, 0]}, f"tile{index}-p{number}", tx, ty)
        elif mark == 2:
            part(_rect(0.17 * s, 0.1 * s, 0.015 * s, "#e9ecf2"), f"tile{index}-mark", tx, ty - 0.02 * s)
        elif mark == 3:
            part(_text("01", 0.09 * s, TEXT), f"tile{index}-mark", tx - 0.05 * s, ty)
        elif mark == 4:
            part({"kind": "shape", "shape": "path", "fill": a["accent"],
                  "path": [["M", -tile / 2, tile / 2], ["L", -tile / 2, 0], ["L", -0.05 * s, -0.06 * s],
                           ["L", 0.03 * s, 0.0], ["L", tile / 2, -0.07 * s], ["L", tile / 2, tile / 2], ["Z"]]},
                 f"tile{index}-mark", tx, ty + 0.04 * s)
        else:
            for number in range(3):
                part(_rect(0.2 * s, 0.018 * s, 0.009 * s, _alpha("#e9ecf2", 0.9 - 0.25 * number)),
                     f"tile{index}-l{number}", tx - 0.02 * s, ty - 0.04 * s + number * 0.035 * s)
    words_y = cy - ph / 2 - 0.09 * height
    for index, line in enumerate(a["lines"]):
        start = int(line.get("at_ms", 0))
        end = int(a["lines"][index + 1].get("at_ms", duration)) if index + 1 < len(a["lines"]) else duration
        if start >= duration:
            break
        if line.get("serif"):
            layer, w, _h = _fit(_text(line["text"], 0.11 * unit, CREAM, serif=True), 0.9 * width)
            p.add(layer, f"line{index}", width / 2, _keys([(0, words_y + 0.02 * unit, "Enter"), (220, words_y,
                                                                                                "hold")]),
                  start, end - start, opacity=_fade(end - start, 220, 1))
            continue
        words = str(line["text"]).split()
        times = line.get("word_ms") or [start + i * 160 for i in range(len(words))]
        layers = [_text(word, 0.06 * unit, TEXT) for word in words]
        sizes = [measure(layer) for layer in layers]
        space = 0.018 * unit
        total = sum(w for w, _h in sizes) + space * (len(words) - 1)
        x = width / 2 - total / 2
        rtl = _urdu(line["text"])
        order = list(range(len(words)))
        if rtl:
            x = width / 2 + total / 2
        for number in order:
            w = sizes[number][0]
            centre = (x - w / 2) if rtl else (x + w / 2)
            x = (x - w - space) if rtl else (x + w + space)
            at = max(start, min(int(times[number]) if number < len(times) else start, end - 1))
            next_at = int(times[number + 1]) if number + 1 < len(times) else end
            grey = _keys([(0, 0.0, "Ease Out"), (120, 0.55, "hold"), (max(121, next_at - at), 0.55, "linear"),
                          (max(122, next_at - at + 120), 1.0, "hold")])
            p.add(layers[number], f"line{index}-w{number}", centre, words_y, at, end - at, opacity=grey)


def _notice_stack(p: _Plan, a: dict) -> None:
    """An inbox header with a count, then message rows: each new one comes in at the TOP and pushes the others
    down (b1v03: rows 0.62 W wide, 0.08 W tall); a letter badge, a name, a one-line message and a time tag."""
    W, duration = p.width, p.duration
    rw, rh = a["size"] * W, 0.08 * W
    spacing = rh + 0.012 * W
    cx, cy = p.width * a["x"], p.height * a["y"]
    rows = a["rows"]
    left = cx - rw / 2
    head_y = cy
    first_y = cy + 0.035 * W + rh / 2
    step = a["step_ms"]
    starts = [150 + index * step for index in range(len(rows))]
    starts = [s for s in starts if s < duration - 100]
    fade_all = _fade(duration, 200, 260)
    header, w, _h = _fit(_text(a["header"], 0.021 * W, TEXT), 0.5 * rw)
    header["glow"] = _shadow(W, 0.5)
    p.add(header, "header", left + 0.008 * W + w / 2, head_y, 0, duration, opacity=fade_all)
    badge_x = left + 0.008 * W + w + 0.022 * W
    for index, start in enumerate([0] + starts[1:]):
        end = starts[index + 1] if index + 1 < len(starts) else duration
        life = end - start
        last = end >= duration
        op = _fade(life, 120 if index else 200, 260 if last else 1)
        p.add(_ellipse(0.028 * W, 0.028 * W, a["accent"]), f"count-dot{index}", badge_x, head_y, start, life,
              opacity=op, scale=_keys([(0, 1.3 if index else 0.7, "Back Out"), (200, 1.0, "hold")]))
        p.add(_text(number_text(index + 1, digits=a["digits"]), 0.017 * W, TEXT), f"count{index}", badge_x, head_y,
              start, life, opacity=op)
    for index, row in enumerate(rows[:len(starts)]):
        start = starts[index]
        life = duration - start
        keys = [(0, first_y - 0.025 * W, "Ease Out"), (260, first_y, "hold")]
        slot = 0
        for later in starts[index + 1:]:
            slot += 1
            keys += [(later - start, first_y + (slot - 1) * spacing, "Ease Out"),
                     (later - start + 280, first_y + slot * spacing, "hold")]
        ys = _keys(keys)

        def shift(ys_keys, dy):
            return [{**key, "v": round(key["v"] + dy, 2)} for key in ys_keys]

        fade = _fade(life, 220, 260)
        p.add(_rect(rw, rh, 0.016 * W, _alpha("#15171c", 0.86), stroke={"color": _alpha(LINE, 0.14), "width": 1.5}),
              f"row{index}", cx, ys, start, life, opacity=fade)
        badge = 0.045 * W
        bx = left + 0.022 * W + badge / 2
        p.add(_rect(badge, badge, 0.01 * W, _alpha(TEXT, 0.13)), f"row{index}-badge", bx, ys, start, life,
              opacity=fade)
        letter = row.get("badge") or row.get("name", "?")[:1].upper()
        p.add(_text(letter, 0.02 * W, TEXT), f"row{index}-letter", bx, ys, start, life, opacity=fade)
        text_left = bx + badge / 2 + 0.02 * W
        room = left + rw - text_left - 0.07 * W
        name, w, _h = _fit(_text(row.get("name", ""), 0.02 * W, TEXT), room)
        p.add(name, f"row{index}-name", text_left + w / 2, shift(ys, -0.014 * W), start, life, opacity=fade)
        if row.get("text"):
            msg, w, _h = _fit(_text(row["text"], 0.018 * W, _alpha(TEXT, 0.82), bold=False),
                              left + rw - text_left - 0.02 * W)
            p.add(msg, f"row{index}-text", text_left + w / 2, shift(ys, 0.014 * W), start, life, opacity=fade)
        if row.get("tag"):
            tag, w, _h = _fit(_text(row["tag"], 0.014 * W, MUTED, bold=False), 0.06 * W)
            p.add(tag, f"row{index}-tag", left + rw - 0.022 * W - w / 2, shift(ys, -0.014 * W), start, life,
                  opacity=fade)


def _day_grid(p: _Plan, a: dict) -> None:
    """A translucent dark card (b1v03: 0.46 W wide): a title, an n/total count, a thin line that fills and a grid of
    small day tiles that turn the accent colour one by one (a 30-day challenge, Ramadan, a streak)."""
    W, duration = p.width, p.duration
    cw = a["size"] * W
    days, cols = a["days"], a["columns"]
    rows = math.ceil(days / cols)
    pad = 0.065 * cw
    cell = (cw - 2 * pad) / cols
    tile = cell * 0.82
    head = 0.2 * cw
    ch = head + rows * cell + pad * 0.8
    cx, cy = p.width * a["x"], p.height * a["y"]
    left, top = cx - cw / 2, cy - ch / 2
    fade = _fade(duration, 260, 260)
    rise = _keys([(0, cy + 0.02 * W, "Ease Out"), (320, cy, "hold")])
    p.add(_rect(cw, ch, 0.05 * cw, _alpha("#121418", 0.8), stroke={"color": _alpha(LINE, 0.13), "width": 1.5},
                glow={"color": SHADOW, "radius": round(0.02 * W, 1), "strength": 0.3}), "card", cx, rise, 0,
          duration, opacity=fade)
    hy = top + 0.085 * cw
    title, w, _h = _fit(_text(a["title"], 0.05 * cw, TEXT), 0.65 * cw)
    p.add(title, "title", left + pad + w / 2, hy, 0, duration, opacity=fade)
    fill_start = a["fill_start_ms"]
    fill_ms = max(100, min(a["fill_ms"], duration - fill_start - 100))
    filled = min(a["filled"], days)
    step = max(1, fill_ms // max(1, filled))
    for count in range(filled + 1):
        start = 0 if count == 0 else fill_start + (count - 1) * step
        end = duration if count == filled else fill_start + count * step
        if start >= duration:
            break
        text = f"{number_text(count, digits=a['digits'])}/{number_text(days, digits=a['digits'])}"
        layer = _text(text, 0.045 * cw, MUTED if count < filled else a["accent"], bold=False)
        w, _h = measure(layer)
        p.add(layer, f"count{count}", left + cw - pad - w / 2, hy, start, max(1, end - start),
              opacity=_fade(end - start, 260 if count == 0 else 1, 260 if end == duration else 1))
    line_y = hy + 0.06 * cw
    p.add(_rect(cw - 2 * pad, max(1.5, 0.006 * cw), 1, _alpha(LINE, 0.14)), "line", cx, line_y, 0, duration,
          opacity=fade)
    p.add(_rect(cw - 2 * pad, max(1.5, 0.006 * cw), 1, a["accent"]), "line-fill", cx, line_y, fill_start,
          duration - fill_start, opacity=_fade(duration - fill_start, 1, 260),
          draw=_keys([(0, 0.0, "linear"), (fill_ms, filled / days, "hold")]))
    grid_top = top + head
    for day in range(days):
        row, column = day // cols, day % cols
        x = left + pad + column * cell + cell / 2
        y = grid_top + row * cell + cell / 2
        label = number_text(day + 1, digits=a["digits"])
        p.add(_rect(tile, tile, 0.2 * tile, _alpha(TEXT, 0.06)), f"day{day}", x, y, 0, duration, opacity=fade)
        p.add(_text(label, 0.26 * tile, _alpha(TEXT, 0.4), bold=False), f"day{day}-n", x, y, 0, duration,
              opacity=fade)
        if day < filled:
            on = fill_start + day * step
            if on < duration:
                pop = _keys([(0, 0.75, "Back Out"), (180, 1.0, "hold")])
                p.add(_rect(tile, tile, 0.2 * tile, a["accent"]), f"day{day}-on", x, y, on, duration - on,
                      scale=pop, opacity=_fade(duration - on, 70, 260))
                p.add(_text(label, 0.26 * tile, TEXT), f"day{day}-on-n", x, y, on, duration - on, scale=pop,
                      opacity=_fade(duration - on, 70, 260))


def _card_row(p: _Plan, a: dict) -> None:
    """A small label and counter, then a row of small video cards popping in left to right (b1v03: cards 0.088 W
    wide, 0.012 W apart, the row starting at the left); each card has a play icon, two lines and a count under it;
    the last card is lifted and outlined in the accent."""
    W, duration = p.width, p.duration
    count = len(a["captions"]) or a["cards"]
    card_w = a["card"] * W
    card_h = card_w * 1.5
    gap = 0.012 * W
    left = p.width * a["x"]
    cy = p.height * a["y"]
    step = a["step_ms"]
    fade_all = _fade(duration, 200, 240)
    if a["label"]:
        label = _text(a["label"].upper() if not _urdu(a["label"]) else a["label"], 0.015 * W, MUTED, bold=False)
        label["glow"] = _shadow(W, 0.5)
        w, _h = measure(label)
        ly = cy - card_h / 2 - 0.06 * W
        p.add(label, "label", left + w / 2, ly, 0, duration, opacity=fade_all)
        values = count_values(a["from"], a["to"], max(2, int(abs(a["to"] - a["from"])) + 1), digits=a["digits"])
        p.counter(values, "num", px=0.034 * W, fill=TEXT, x=left, y=ly + 0.03 * W, begin=0,
                  spread=min(duration - 200, step * count), align="left", glow=_shadow(W, 0.5), opacity=fade_all)
    for index in range(count):
        start = 80 + index * step
        if start >= duration - 100:
            break
        life = duration - start
        x = left + index * (card_w + gap) + card_w / 2
        pop = _keys([(0, 0.7, "Back Out"), (220, 1.0, "hold")])
        last = index == count - 1
        if last:
            pop = _keys([(0, 0.7, "Back Out"), (220, 1.0, "hold"), (420, 1.0, "Ease Out"), (700, 1.18, "hold")])
        fade = _fade(life, 120, 240)
        border = {"color": a["accent"] if last else _alpha(LINE, 0.16), "width": 2.5 if last else 1.5}
        p.add(_rect(card_w, card_h, 0.012 * W, {"type": "linear", "x1": 0, "y1": 0, "x2": 0, "y2": card_h,
                                                "stops": [[0, "#1d3a6e"], [1, "#0b1220"]]}, stroke=border),
              f"card{index}", x, cy, start, life, scale=pop, opacity=fade)
        p.add(_play(0, 0, 0.022 * W, TEXT), f"card{index}-play", x, cy - 0.06 * card_h, start, life, scale=pop,
              opacity=fade)
        for number, share in enumerate((0.62, 0.4)):
            p.add(_rect(card_w * share, 0.03 * card_h, 0.015 * card_h, _alpha(TEXT, 0.8 - 0.4 * number)),
                  f"card{index}-l{number}", x - card_w * (1 - share) / 2 + 0.1 * card_w,
                  cy + (0.26 + 0.08 * number) * card_h, start, life, scale=pop, opacity=fade)
        if index < len(a["captions"]) and a["captions"][index]:
            words, w, _h = _fit(_text(a["captions"][index], 0.014 * W, a["accent"] if last else _alpha(TEXT, 0.75),
                                      bold=False), card_w + gap)
            words["glow"] = _shadow(W, 0.5)
            p.add(words, f"card{index}-caption", x, cy + card_h / 2 + 0.022 * W, start, life, opacity=fade)


def _inverted_word(p: _Plan, a: dict) -> None:
    """One contrast word (BUT, LEKIN / لیکن, STOP, WAIT): for the first flash_ms dark capitals in a light box, then
    plain bold white with a soft shadow (b1v03: the box shows for two frames on the jump cut)."""
    W, duration = p.width, p.duration
    text = a["text"]
    shown = text.upper() if not _urdu(text) else text
    cx, cy = p.width * a["x"], p.height * a["y"]
    flash = min(a["flash_ms"], duration - 1)
    words = _text(shown, a["size"] * W, a["ink"])
    w, h = measure(words)
    if flash > 0:
        p.add(_rect(w + 0.35 * h, h + 0.3 * h, 0.06 * h, a["box"]), "box", cx, cy, 0, flash)
        p.add(words, "word-boxed", cx, cy, 0, flash)
    plain = _text(shown, a["size"] * W, TEXT)
    plain["glow"] = _shadow(W, 0.8)
    p.add(plain, "word", cx, cy, flash, duration - flash,
          opacity=_keys([(0, 1.0, "hold"), (max(1, duration - flash - 60), 1.0, "linear"),
                         (max(2, duration - flash), 0.0, "linear")]))


def _select_line(p: _Plan, a: dict) -> None:
    """A thin selection line drawn under a phrase: a small diamond at its start, a handle in the accent at its end
    that rides with the drawing front."""
    unit, duration = p.unit, p.duration
    length = a["size"] * p.width
    cx, cy = p.width * a["x"], p.height * a["y"]
    rtl = a["direction"] == "rtl"
    x0, x1 = (cx + length / 2, cx - length / 2) if rtl else (cx - length / 2, cx + length / 2)
    draw_ms = min(a["draw_ms"], duration - 100)
    line_w = max(2.0, 0.004 * unit)
    p.add({"kind": "shape", "shape": "path", "path": [["M", round(x0, 2), round(cy, 2)],
                                                     ["L", round(x1, 2), round(cy, 2)]],
           "fill": None, "stroke": {"color": a["color"], "width": round(line_w, 1)},
           "glow": _shadow(unit, 0.5)}, "line", None, None, 0, duration,
          draw=_keys([(0, 0.0, "Move"), (draw_ms, 1.0, "hold")]), opacity=_fade(duration, 60))
    side = 0.016 * unit
    p.add({"kind": "shape", "shape": "path", "fill": a["color"],
           "path": [["M", 0, -side / 2], ["L", side / 2, 0], ["L", 0, side / 2], ["L", -side / 2, 0], ["Z"]]},
          "diamond", x0, cy, 0, duration, opacity=_fade(duration, 60))
    handle_x = _keys([(0, x0, "Move"), (draw_ms, x1, "hold")])
    p.add(_rect(line_w * 1.2, 0.05 * unit, line_w / 2, a["accent"]), "handle", handle_x, cy, 0, duration,
          opacity=_fade(duration, 60))
    p.add(_ellipse(0.016 * unit, 0.016 * unit, a["accent"]), "handle-dot", handle_x, cy - 0.028 * unit, 0, duration,
          opacity=_fade(duration, 60))


def _word_captions(p: _Plan, a: dict) -> None:
    """Captions of 1-3 words that build word by word at chest height, small bold white sans with a soft shadow;
    each card may have one key word in the big cream italic serif on its own line under (or over) the others."""
    unit, duration = p.unit, p.duration
    y = p.height * a["y"]
    px = a["size"] * unit
    space = 0.27 * px
    for index, card in enumerate(a["cards"]):
        y = p.height * card.get("y", a["y"])  # A card may sit higher or lower (the speaker moved).
        start, end = int(card["start_ms"]), int(card["end_ms"])
        if start >= duration or end <= start:
            continue
        end = min(end, duration)
        words = [(str(word), int(at)) for word, at in card["words"]]
        key = card.get("key", -1)
        keys = [k for k in (key if isinstance(key, list) else [key]) if 0 <= k < len(words)]
        plain = [(n, word, at) for n, (word, at) in enumerate(words) if n not in keys]
        layers = [_text(word if _urdu(word) or not a["lower"] or word == "I" or word.startswith("I'")
                        else word.lower(), px, TEXT) for _n, word, _at in plain]
        for layer in layers:
            layer["glow"] = {"color": SHADOW, "radius": round(0.016 * unit, 1), "strength": 1.0}
        sizes = [measure(layer) for layer in layers]
        total = sum(w for w, _h in sizes) + space * max(0, len(sizes) - 1)
        rtl = _urdu(" ".join(word for word, _at in words))
        x = p.width / 2 + (total / 2 if rtl else -total / 2)
        for (number, word, at), layer, (w, _h) in zip(plain, layers, sizes):
            centre = x - w / 2 if rtl else x + w / 2
            x = x - w - space if rtl else x + w + space
            at = max(start, min(at, end - 1))
            life = end - at
            p.add(layer, f"c{index}-w{number}", centre, _keys([(0, y + 0.012 * unit, "Ease Out"), (120, y, "hold")]),
                  at, life, opacity=_keys([(0, 0.0, "Ease Out"), (100, 1.0, "hold")]))
        if keys:
            # The key words in the big cream italic serif (b1v03: "money" 0.355 W wide, 0.068 H tall with its
            # tail); two or more key words make two lines ("don't" / "give up"), each fading up on its word.
            lines = [[keys[0]]] if len(keys) == 1 else [[keys[0]], keys[1:]]
            below = card.get("key_place", "below") != "above"
            line_layers = []
            for line in lines:
                text = " ".join(words[k][0] for k in line)
                layer = _text(text, a["key_size"] * unit, a["key_color"], serif=True)
                if not _urdu(text) and a["key_weight"] > 0:  # A touch heavier than the hairline italic.
                    layer["stroke"] = {"color": a["key_color"], "width": round(a["key_weight"] * a["key_size"] * unit,
                                                                               2)}
                layer["glow"] = {"color": "#1a120a", "radius": round(0.022 * unit, 1), "strength": 1.0}
                line_layers.append((line, layer, *measure(layer)))
            first_h = line_layers[0][3]
            ky = (y + (0.62 * first_h if below else -0.62 * first_h)) if plain else y
            for number, (line, layer, _kw, kh) in enumerate(line_layers):
                at = max(start, min(words[line[0]][1], end - 1))
                life = end - at
                p.add(layer, f"c{index}-key{number}", p.width / 2,
                      _keys([(0, ky + 0.02 * unit, "Ease Out"), (200, ky, "hold")]), at, life,
                      opacity=_keys([(0, 0.0, "Ease Out"), (200, 1.0, "hold")]))
                ky += 0.78 * kh


# ----------------------------------------------------------------------------- the catalogue of moments
def _rows(value, where: str, keys: tuple[str, ...], low: int, high: int) -> list[dict]:
    if not isinstance(value, list) or not low <= len(value) <= high:
        raise MomentError(f"{where} is a list of {low} to {high} rows.")
    rows = []
    for number, row in enumerate(value):
        if isinstance(row, str):
            row = {keys[0]: row}
        if not isinstance(row, dict) or set(row) - set(keys):
            raise MomentError(f"{where} row {number + 1} is {{{', '.join(keys)}}}.")
        rows.append({key: _check_text(row.get(key, ""), f"{where} row {number + 1} {key}", limit=70) for key in keys})
    return rows


def _stats(value, where: str) -> list[dict]:
    if not isinstance(value, list) or not 1 <= len(value) <= 2:
        raise MomentError(f"{where} is a list of 1 or 2 numbers: {{label, from, to, prefix, suffix}} (it counts) or "
                          "{label, value} (it stays).")
    out = []
    for number, stat in enumerate(value):
        if not isinstance(stat, dict) or set(stat) - {"label", "from", "to", "prefix", "suffix", "decimals", "value"}:
            raise MomentError(f"{where} {number + 1} is {{label, from, to, prefix, suffix, decimals}} or "
                              "{label, value}.")
        item = {"label": _check_text(stat.get("label", ""), f"{where} {number + 1} label", limit=30)}
        if "to" in stat:
            item.update(to=_number(stat["to"], f"{where} {number + 1} to", -1e12, 1e12),
                        **{"from": _number(stat.get("from", 0), f"{where} {number + 1} from", -1e12, 1e12)},
                        prefix=_affix(stat.get("prefix", ""), "prefix"),
                        suffix=_affix(stat.get("suffix", ""), "suffix"),
                        decimals=_whole(stat.get("decimals", 0), "decimals", 0, 3))
        else:
            item["value"] = _check_text(stat.get("value", ""), f"{where} {number + 1} value", limit=16)
        out.append(item)
    return out


def _lines(value, where: str) -> list[dict]:
    if not isinstance(value, list) or len(value) > 6:
        raise MomentError(f"{where} is a list of up to 6 lines {{text, at_ms, serif, word_ms}}.")
    out = []
    for number, line in enumerate(value):
        if isinstance(line, str):
            line = {"text": line}
        if not isinstance(line, dict) or set(line) - {"text", "at_ms", "serif", "word_ms"}:
            raise MomentError(f"{where} {number + 1} is {{text, at_ms, serif, word_ms}}.")
        item = {"text": _check_text(line.get("text", ""), f"{where} {number + 1} text", limit=40),
                "at_ms": _whole(line.get("at_ms", 0), f"{where} {number + 1} at_ms", 0, 600_000),
                "serif": bool(line.get("serif", False))}
        if line.get("word_ms") is not None:
            times = line["word_ms"]
            if not isinstance(times, list) or not all(type(t) is int and t >= 0 for t in times):
                raise MomentError(f"{where} {number + 1} word_ms is a list of whole ms, one per word.")
            item["word_ms"] = list(times)
        if not item["text"]:
            raise MomentError(f"{where} {number + 1} has no words.")
        out.append(item)
    return out


def _cards(value, where: str) -> list[dict]:
    if not isinstance(value, list) or not 1 <= len(value) <= 400:
        raise MomentError(f"{where} is a list of 1 to 400 caption cards {{start_ms, end_ms, words, key, "
                          "key_place}}.")
    out = []
    for number, card in enumerate(value):
        place = f"{where} {number + 1}"
        if not isinstance(card, dict) or set(card) - {"start_ms", "end_ms", "words", "key", "key_place", "y"}:
            raise MomentError(f"{place} is {{start_ms, end_ms, words: [[word, at_ms]], key, key_place}}.")
        start = _whole(card.get("start_ms"), f"{place} start_ms", 0, 3_600_000)
        end = _whole(card.get("end_ms"), f"{place} end_ms", start + 1, 3_600_000)
        words = card.get("words")
        if not isinstance(words, list) or not 1 <= len(words) <= 4:
            raise MomentError(f"{place} words is a list of 1 to 4 [word, at_ms] pairs.")
        clean = []
        for item in words:
            if not isinstance(item, (list, tuple)) or len(item) != 2 or type(item[1]) is not int:
                raise MomentError(f"{place}: each word is [word, at_ms].")
            clean.append([_check_text(item[0], f"{place} word", limit=30) or "-", int(item[1])])
        key = card.get("key", -1)
        listed = key if isinstance(key, list) else [key]
        if not listed or not all(type(k) is int and -1 <= k < len(clean) for k in listed) or (
                isinstance(key, list) and (-1 in key or key != sorted(set(key)))):
            raise MomentError(f"{place} key is the index of the key word (-1: none), or a list of indexes in order "
                              "(two lines in the serif).")
        if card.get("key_place", "below") not in ("below", "above"):
            raise MomentError(f"{place} key_place is below or above.")
        item = {"start_ms": start, "end_ms": end, "words": clean, "key": key,
                "key_place": card.get("key_place", "below")}
        if "y" in card:
            item["y"] = _number(card["y"], f"{place} y", 0, 1)
        out.append(item)
    return out


def _digits(value, where: str) -> str:
    if value not in ("western", "urdu", "eastern"):
        raise MomentError(f"{where} is western, urdu or eastern.")
    return value


# Each moment: its builder, a one-line description and its parameters {name: (default, checker)}; every moment also
# takes x, y (its middle as shares of the frame), size (a share of the frame's width) and the colours.
_COMMON = {"x": (0.5, lambda v, w: _number(v, w, 0, 1)), "y": (0.5, lambda v, w: _number(v, w, 0, 1)),
           "accent": (ACCENT, lambda v, w: _colour(v, ACCENT, w))}
PARAM_ALIASES = ("word", "words")  # Read as "text" by a moment that takes text (moment_args).
MOMENTS = {
    "value_ring": {
        "build": _value_ring,
        "about": "A big number counting inside a thin ring that draws on, with small letters round the ring and a "
                 "pill; optional warn_ms turns it the warn colour, blurred.",
        "params": {"from": (0, lambda v, w: _number(v, w, -1e12, 1e12)),
                   "to": (100, lambda v, w: _number(v, w, -1e12, 1e12)),
                   "prefix": ("", lambda v, w: _affix(v, w)),
                   "suffix": ("", lambda v, w: _affix(v, w)),
                   "decimals": (0, lambda v, w: _whole(v, w, 0, 3)),
                   "digits": ("western", _digits),
                   "label": ("", lambda v, w: _check_text(v, w, limit=24)),
                   "letters": ([], lambda v, w: _texts(v, w, 0, 12)),
                   "pill": ("", lambda v, w: _check_text(v, w, limit=16)),
                   "ring": (1.0, lambda v, w: _number(v, w, 0, 1)),
                   "count_ms": (1800, lambda v, w: _whole(v, w, 100, 60_000)),
                   "warn_ms": (-1, lambda v, w: _whole(v, w, -1, 600_000)),
                   "warn_color": ("#c0161d", lambda v, w: _colour(v, "#c0161d", w)),
                   "warn_opacity": (0.55, lambda v, w: _number(v, w, 0.1, 1)),
                   "warn_fade_ms": (700, lambda v, w: _whole(v, w, 1, 10_000)),
                   "number_dy": (0.027, lambda v, w: _number(v, w, -1, 1)),
                   "label_gap": (0.08, lambda v, w: _number(v, w, 0, 0.5)),
                   "warn_pill": ("", lambda v, w: _check_text(v, w, limit=16)),
                   "warn_pill_dx": (0.28, lambda v, w: _number(v, w, -1, 1)),
                   "warn_pill_dy": (-0.16, lambda v, w: _number(v, w, -1, 1)),
                   "color": ("#d6d6d6", lambda v, w: _colour(v, "#d6d6d6", w)),
                   "number_color": ("#dedede", lambda v, w: _colour(v, "#dedede", w)),
                   "letter_color": ("#a9a9a9", lambda v, w: _colour(v, "#a9a9a9", w)),
                   "track_color": ("#2b2b2b", lambda v, w: _colour(v, "#2b2b2b", w)),
                   "track_alpha": (0.5, lambda v, w: _number(v, w, 0, 1)),
                   "opacity": (0.85, lambda v, w: _number(v, w, 0.1, 1)),
                   "thickness": (0.045, lambda v, w: _number(v, w, 0.005, 0.15)),
                   "start_angle": (-146.7, lambda v, w: _number(v, w, -360, 360)),
                   "pill_dx": (-0.24, lambda v, w: _number(v, w, -1, 1)),
                   "pill_dy": (0.25, lambda v, w: _number(v, w, -1, 1)),
                   "number_size": (0.115, lambda v, w: _number(v, w, 0.03, 0.4)),
                   "size": (0.63, lambda v, w: _number(v, w, 0.2, 1.2)), "x": (0.52, None), "y": (0.2, None)}},
    "media_card": {
        "build": _media_card,
        "about": "A dark glass card of a video or lesson: a thumbnail with a play button, a kicker, a title that "
                 "changes with each step, a line under it, and two numbers (the first counts, the second stays).",
        "params": {"kicker": ("", lambda v, w: _check_text(v, w, limit=24)),
                   "titles": ([], lambda v, w: _texts(v, w, 1, 6)),
                   "subtitles": ([], lambda v, w: _texts(v, w, 0, 6)),
                   "fill": ("#0f1013", lambda v, w: _colour(v, "#0f1013", w)),
                   "opacity": (0.78, lambda v, w: _number(v, w, 0.1, 1)),
                   "progress": (0.35, lambda v, w: _number(v, w, 0, 1)),
                   "stats": ([{"label": "Watched", "from": 0, "to": 10, "suffix": " h"},
                              {"label": "Earned", "value": "0"}], _stats),
                   "count_start_ms": (500, lambda v, w: _whole(v, w, 0, 60_000)),
                   "count_ms": (1500, lambda v, w: _whole(v, w, 100, 60_000)),
                   "size": (0.7, lambda v, w: _number(v, w, 0.3, 1.0)), "y": (0.6875, None)}},
    "paper_fall": {
        "build": _paper_fall,
        "about": "Paper notes tumble across the frame with a motion blur; with wipe the last one grows to fill the "
                 "frame (a wipe to the next shot).",
        "params": {"count": (6, lambda v, w: _whole(v, w, 1, 16)),
                   "color": ("#dfe6cf", lambda v, w: _colour(v, "#dfe6cf", w)),
                   "wipe": (True, lambda v, w: bool(v)),
                   "wipe_ms": (300, lambda v, w: _whole(v, w, 100, 2000)),
                   "seed": (3, lambda v, w: _whole(v, w, 0, 10_000)),
                   "video": ("", lambda v, w: _check_text(v, w, limit=400)),
                   "video_size": ([], lambda v, w: [float(x) for x in v] if isinstance(v, list) and len(v) in (0, 2)
                                  else _bad(w, "[width, height]")),
                   "speed": (1.0, lambda v, w: _number(v, w, 0.1, 4)),
                   "blur": (0.003, lambda v, w: _number(v, w, 0, 0.05)),
                   "wipe_scale": (4.0, lambda v, w: _number(v, w, 1, 12)),
                   "wipe_anchor": ([0.5, 0.5], lambda v, w: [_number(v[0], w, 0, 1), _number(v[1], w, 0, 1)]
                                   if isinstance(v, list) and len(v) == 2 else _bad(w, "[x, y] shares of the video")),
                   "size": (1.4, lambda v, w: _number(v, w, 0.2, 4)), "x": (0.6, None), "y": (0.3, None)}},
    "link_rows": {
        "build": _link_rows,
        "about": "A person node (\"You\") joined by a dotted line to 1-5 rows that pop in one by one: a letter badge, "
                 "a name and a small status line.",
        "params": {"node_label": ("You", lambda v, w: _check_text(v, w, limit=20)),
                   "rows": ([{"title": "First", "note": ""}], lambda v, w: _rows(v, w, ("title", "note", "badge"),
                                                                              1, 5)),
                   "line_ms": (500, lambda v, w: _whole(v, w, 100, 5000)),
                   "step_ms": (300, lambda v, w: _whole(v, w, 50, 5000)),
                   "spacing": (0.1, lambda v, w: _number(v, w, 0.05, 0.3)),
                   "node_dx": (-0.495, lambda v, w: _number(v, w, -1, 1)),
                   "node_dy": (0.0, lambda v, w: _number(v, w, -1, 1)),
                   "size": (0.29, lambda v, w: _number(v, w, 0.15, 0.7)), "x": (0.705, None), "y": (0.7, None)}},
    "count_grid": {
        "build": _count_grid,
        "about": "A card with a big number counting up (its suffix in the accent), a small label and a square dot "
                 "grid that fills in row by row over an axis with labels.",
        "params": {"from": (0, lambda v, w: _number(v, w, -1e12, 1e12)),
                   "to": (1000, lambda v, w: _number(v, w, -1e12, 1e12)),
                   "prefix": ("", lambda v, w: _affix(v, w)),
                   "suffix": ("+", lambda v, w: _affix(v, w)),
                   "digits": ("western", _digits),
                   "label": ("", lambda v, w: _check_text(v, w, limit=40)),
                   "axis": ([], lambda v, w: _texts(v, w, 0, 6)),
                   "columns": (44, lambda v, w: _whole(v, w, 4, 80)),
                   "rows": (28, lambda v, w: _whole(v, w, 2, 60)),
                   "grid_alpha": (0.6, lambda v, w: _number(v, w, 0.1, 1)),
                   "count_ms": (1600, lambda v, w: _whole(v, w, 100, 60_000)),
                   "fill_ms": (1400, lambda v, w: _whole(v, w, 100, 60_000)),
                   "size": (0.37, lambda v, w: _number(v, w, 0.2, 0.9)), "x": (0.515, None), "y": (0.71, None)}},
    "phone_stage": {
        "build": _phone_stage,
        "about": "A full-screen stage in one colour, a phone sliding in with a generic profile page (avatar, three "
                 "numbers, two buttons, post tiles) and words above it that build one by one; a serif line comes in "
                 "big cream italic.",
        "params": {"handle": ("your.profile", lambda v, w: _check_text(v, w, limit=24)),
                   "name": ("Your Profile", lambda v, w: _check_text(v, w, limit=30)),
                   "bio": ([], lambda v, w: _texts(v, w, 0, 3)),
                   "stats": ([["24", "posts"], ["12.3K", "followers"], ["312", "following"]],
                             lambda v, w: [_texts(pair, w, 2, 2) for pair in (v if isinstance(v, list) and len(v) == 3
                                                                             else _bad(w, "three [value, label]"))]),
                   "buttons": (["Edit profile", "Share profile"], lambda v, w: _texts(v, w, 0, 2)),
                   "lines": ([], _lines),
                   "push_ms": (900, lambda v, w: _whole(v, w, 0, 60_000)),
                   "color": (STAGE, lambda v, w: _colour(v, STAGE, w)),
                   "size": (0.54, lambda v, w: _number(v, w, 0.3, 0.8)), "y": (0.56, None)}},
    "notice_stack": {
        "build": _notice_stack,
        "about": "An inbox header with a count, then message rows sliding in one under another: a letter badge, a "
                 "name, a one-line message and a time tag; the count goes up with each row.",
        "params": {"header": ("Inbox", lambda v, w: _check_text(v, w, limit=24)),
                   "rows": ([{"name": "Someone", "text": "A message"}],
                            lambda v, w: _rows(v, w, ("name", "text", "tag", "badge"), 1, 5)),
                   "step_ms": (700, lambda v, w: _whole(v, w, 100, 10_000)),
                   "digits": ("western", _digits),
                   "size": (0.62, lambda v, w: _number(v, w, 0.3, 0.95)), "x": (0.49, None), "y": (0.615, None)}},
    "day_grid": {
        "build": _day_grid,
        "about": "A card with a title and an n/total count, a thin line that fills and a grid of day tiles that turn "
                 "the accent colour one by one.",
        "params": {"title": ("Next 30 days", lambda v, w: _check_text(v, w, limit=30)),
                   "days": (30, lambda v, w: _whole(v, w, 2, 60)),
                   "columns": (6, lambda v, w: _whole(v, w, 2, 10)),
                   "filled": (30, lambda v, w: _whole(v, w, 0, 60)),
                   "fill_start_ms": (500, lambda v, w: _whole(v, w, 0, 60_000)),
                   "fill_ms": (2000, lambda v, w: _whole(v, w, 100, 60_000)),
                   "digits": ("western", _digits),
                   "size": (0.46, lambda v, w: _number(v, w, 0.25, 0.9)), "y": (0.72, None)}},
    "card_row": {
        "build": _card_row,
        "about": "A small label and counter above a row of video cards that pop in left to right, each with a play "
                 "icon and a line under it (views, a part number, a date).",
        "params": {"label": ("", lambda v, w: _check_text(v, w, limit=20)),
                   "from": (0, lambda v, w: _number(v, w, 0, 1e6)), "to": (0, lambda v, w: _number(v, w, 0, 1e6)),
                   "digits": ("western", _digits),
                   "cards": (5, lambda v, w: _whole(v, w, 2, 6)),
                   "captions": ([], lambda v, w: _texts(v, w, 0, 6)),
                   "step_ms": (110, lambda v, w: _whole(v, w, 30, 2000)),
                   "card": (0.088, lambda v, w: _number(v, w, 0.04, 0.2)), "x": (0.22, None), "y": (0.68, None)}},
    "inverted_word": {
        "build": _inverted_word,
        "about": "One contrast word in dark capitals inside a light box, popping in (BUT, LEKIN, STOP, WAIT).",
        "params": {"text": ("BUT", lambda v, w: _check_text(v, w, limit=16) or _bad(w, "a word")),
                   "box": ("#ffffff", lambda v, w: _colour(v, "#ffffff", w)),
                   "ink": ("#000000", lambda v, w: _colour(v, "#000000", w)),
                   "flash_ms": (70, lambda v, w: _whole(v, w, 0, 2000)),
                   "size": (0.085, lambda v, w: _number(v, w, 0.02, 0.2)), "y": (0.6, None)}},
    "select_line": {
        "build": _select_line,
        "about": "A thin selection line drawn under a phrase: a small diamond at its start and an accent handle that "
                 "rides with the drawing front.",
        "params": {"draw_ms": (350, lambda v, w: _whole(v, w, 50, 5000)),
                   "color": (TEXT, lambda v, w: _colour(v, TEXT, w)),
                   "direction": ("ltr", lambda v, w: v if v in ("ltr", "rtl") else _bad(w, "ltr or rtl")),
                   "size": (0.5, lambda v, w: _number(v, w, 0.05, 1.0)), "y": (0.64, None)}},
    "word_captions": {
        "build": _word_captions,
        "about": "Captions of 1-3 words that build word by word at chest height (small bold white sans, a soft "
                 "shadow); a card's key word comes in the big cream italic serif on its own line.",
        "params": {"cards": ([], _cards),
                   "size": (0.047, lambda v, w: _number(v, w, 0.02, 0.12)),
                   "key_size": (0.1, lambda v, w: _number(v, w, 0.03, 0.3)),
                   "key_color": (CREAM, lambda v, w: _colour(v, CREAM, w)),
                   "key_weight": (0.018, lambda v, w: _number(v, w, 0, 0.08)),
                   "lower": (True, lambda v, w: bool(v)), "y": (0.62, None)}},
}


def _bad(where: str, what: str):
    raise MomentError(f"{where} must be {what}.")


def moment_args(moment: str, params: dict | None) -> dict:
    """The moment's parameters checked and filled in with its defaults; MomentError in plain words."""
    if moment not in MOMENTS:
        raise MomentError(f"Choose a moment: {', '.join(MOMENTS)}.")
    spec = MOMENTS[moment]["params"]
    every = {**_COMMON, **{key: value for key, value in spec.items()}}
    params = dict(params or {})
    # A model names a word moment's words "word" (the review of 1 Dec 2026 asked inverted_word for "word": "BUT";
    # it was refused and one review round was lost): read as the moment's text when it takes text and has none.
    for alias in PARAM_ALIASES:
        if alias in params and alias not in every and "text" in every and "text" not in params:
            params["text"] = params.pop(alias)
    unknown = sorted(set(params) - set(every))
    if unknown:
        raise MomentError(f"The {moment} moment takes no {', '.join(unknown)} (it takes {', '.join(sorted(every))}).")
    out = {}
    for name, (default, check) in every.items():
        check = check or _COMMON[name][1]
        value = params.get(name, deepcopy(default))
        out[name] = check(value, f"{moment} {name}")
    return out


def moment_plan(moment: str, width: int, height: int, fps, duration_ms: int, params: dict | None = None) -> dict:
    """The overlay plan (overlay_renderer's plain data) of a moment for a ``width`` x ``height`` frame."""
    args = moment_args(moment, params)
    if type(duration_ms) is not int or not 200 <= duration_ms <= 600_000:
        raise MomentError("duration_ms is whole milliseconds from 200 to 600000.")
    plan = _Plan(width, height, duration_ms)
    MOMENTS[moment]["build"](plan, args)
    rate = Fraction(fps).limit_denominator(1001)
    return {"width": int(width), "height": int(height), "fps": [rate.numerator, rate.denominator],
            "duration_ms": int(duration_ms), "layers": plan.layers}


# ----------------------------------------------------------------------------- the command (Editor method)
def insert_ui_moment(self, moment: str, start_ms: int = 0, duration_ms: int = 2500, params: dict | None = None,
                     track_id: str = "") -> dict:
    """graphic.insert_ui_moment: a named UI moment (MOMENTS) with its ``params`` at ``start_ms`` for
    ``duration_ms`` as a motion overlay clip, in ONE undo (a motion overlay graphic in the Media Bin and its clip on
    a free "Motion overlay" track on top, or ``track_id``). In an Islamic video it is never put over a protected
    part (recitation, a verse, a hadith, a dua)."""
    import motion_overlay
    import overlay_renderer
    from broll import protected_spans
    from effects import Graphic
    from project import Clip, Source, new_id
    for value, name, low, high in ((start_ms, "start_ms", 0, 7 * 24 * 3600 * 1000),
                                   (duration_ms, "duration_ms", 200, 600_000)):
        if type(value) is not int or not low <= value <= high:
            raise MomentError(f"{name} must be whole milliseconds from {low} to {high}.")
    end = start_ms + duration_ms

    def refuse_protected(project) -> None:
        for first, last in protected_spans(project):
            if first < end and start_ms < last:
                raise MomentError("The moment would cover a protected part (recitation or a quotation, "
                                  f"{first / 1000:g} to {last / 1000:g} s on the timeline); it is never covered. "
                                  "Choose another time.")

    refuse_protected(self.project)
    sequence = self.project
    if sequence.width % 2 or sequence.height % 2:
        raise MomentError("Motion overlays need a sequence with an even width and height.")
    plan = moment_plan(moment, sequence.width, sequence.height, sequence.frame_rate, duration_ms, params)
    try:
        overlay_renderer.validate_plan(plan)
    except overlay_renderer.OverlayPlanError as error:
        raise MomentError(f"The {moment} moment could not be made: {error}") from None
    name = f"UI moment: {moment}"

    def change(project) -> dict:
        refuse_protected(project)
        track, _created = motion_overlay._free_track(project, start_ms, end, track_id)
        graphic = Graphic(kind="motion_overlay", text="", x=0, y=0, width=project.width, height=project.height,
                          overlay=deepcopy(plan))
        source = Source(new_id(), "", name, "Graphic", duration_ms, True, False, project.width, project.height,
                        graphic=graphic)
        project.sources.append(source)
        clip = Clip(new_id(), source.id, track.id, start_ms, 0, duration_ms)
        clip.label = name[:80]
        project.clips.append(clip)
        return {"clip_id": clip.id, "track_id": track.id, "source_id": source.id}

    placed = self._change(change)
    return {**placed, "moment": moment, "layers": len(plan["layers"]), "seconds": round(duration_ms / 1000, 3)}


METHODS = {"insert_ui_moment": insert_ui_moment}


def attach(editor_class) -> None:
    """Give the Editor graphic.insert_ui_moment."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


# ============================================================================= 5. keyed asset videos
KEYS = ("green", "blue", "black")
KEYED_CATALOG = "keyed_assets.json"
KEY_TIMEOUT_S = 300   # Keying a clip may take this long, plus 20 s per second of the part keyed.
FRAME_BATCH = 16      # video_frames: frames per FFmpeg run.
FRAME_TIMEOUT_S = 20  # ... and the time each frame may take.


def key_filter(key: str, *, similarity: float = 0.0, blend: float = 0.0, color: str = "") -> str:
    """The FFmpeg filter that makes a stock clip's background see-through: green / blue (chromakey, then the
    colour's spill taken out of the edges) or black (colorkey: black goes, dark edges fade softly)."""
    if key not in KEYS:
        raise MomentError(f"The key is one of {', '.join(KEYS)}.")
    if key == "black":
        sim, mix = similarity or 0.1, blend or 0.18
        return f"format=rgba,colorkey=0x{(color or '#000000')[1:]}:{sim:g}:{mix:g}"
    sim, mix = similarity or 0.13, blend or 0.08
    screen = color or ("#00ff00" if key == "green" else "#0047bb")
    return (f"format=yuv444p,chromakey=0x{screen[1:]}:{sim:g}:{mix:g},format=rgba,"
            f"despill=type={key}:mix=0.6:expand=0.1")


def key_asset_video(source, folder, name: str, *, key: str = "green", start_s: float = 0.0,
                    duration_s: float | None = None, width: int = 0, similarity: float = 0.0, blend: float = 0.0,
                    color: str = "", source_url: str = "", licence: str = "", credit: str = "",
                    feather: float = 0.0) -> dict:
    """Key a stock clip ONCE into a VP9 WebM with transparency in ``folder`` (``name``.webm) and add it to the
    folder's catalogue (keyed_assets.json: file, SHA-256 of the source and the result, where it came from, the
    licence and the credit line). ``start_s`` / ``duration_s`` choose the part, ``width`` the size (0: as it is).
    The result is a "movie" layer's file (key "alpha") for any moment - the owner's own green-screen clips too.
    ``feather`` (0-0.3): the picture fades out softly at its four edges, so nothing ends on a hard border.
    Returns the catalogue entry."""
    import hashlib
    import subprocess
    import time
    from pathlib import Path
    import overlay_renderer
    from media_engine import discover_tools
    source, folder = Path(source), Path(folder)
    slug = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in str(name).strip().lower()).strip("-")
    if not slug:
        raise MomentError("Give the keyed video a name.")
    if not source.is_file():
        raise MomentError(f"The video {source} is not there.")
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{slug}.webm"
    chain = key_filter(key, similarity=similarity, blend=blend, color=color)
    if feather > 0:  # The alpha fades to 0 over ``feather`` (a share) at the clip's four edges.
        f = float(feather)
        chain += (f",geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='alpha(X,Y)*clip(min(min(X,W-X)/({f}*W),"
                  f"min(Y,H-Y)/({f}*H)),0,1)'")
    if width:
        chain = f"scale={int(width)}:-2:flags=lanczos," + chain
    ffmpeg, _probe = discover_tools()
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-ss", f"{float(start_s):.3f}"]
    if duration_s:
        command += ["-t", f"{float(duration_s):.3f}"]
    command += ["-i", str(source), "-an", "-vf", chain + ",format=yuva420p", "-c:v", "libvpx-vp9",
                "-pix_fmt", "yuva420p", "-b:v", "0", "-crf", "30", "-row-mt", "1", "-deadline", "good",
                "-cpu-used", "4", "-auto-alt-ref", "0", "-metadata:s:v:0", "alpha_mode=1", str(out)]
    import proc_guard  # FFmpeg ends with Cutroom and never runs without a limit (architecture audit, 17 Nov 2026).
    limit = KEY_TIMEOUT_S + 20 * float(duration_s) if duration_s else 6 * KEY_TIMEOUT_S
    try:
        result = proc_guard.run(command, capture_output=True, text=True, check=False, timeout=limit)
    except subprocess.TimeoutExpired:
        raise MomentError(f"Keying the video took longer than {limit:.0f} s and was stopped.") from None
    if result.returncode != 0 or not out.is_file():
        raise MomentError(f"The video could not be keyed: {result.stderr.strip()[-300:]}")
    info = overlay_renderer.movie_info(out)

    def digest(path: Path) -> str:
        hashed = hashlib.sha256()
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                hashed.update(block)
        return hashed.hexdigest()

    entry = {"id": f"keyed:{slug}", "name": str(name), "file": out.name, "key": key, "alpha": bool(info["alpha"]),
             "width": info["width"], "height": info["height"], "fps": round(info["fps"], 3),
             "duration_ms": round(info["frames"] * 1000 / max(info["fps"], 1)), "sha256": digest(out),
             "source_file": source.name, "source_sha256": digest(source), "source_url": source_url,
             "licence": licence, "credit": credit, "part_s": [float(start_s), duration_s],
             "made": time.strftime("%Y-%m-%d %H:%M")}
    catalogue = keyed_assets(folder)
    catalogue = [item for item in catalogue if item.get("id") != entry["id"]] + [entry]
    (folder / KEYED_CATALOG).write_text(json.dumps(catalogue, indent=1, ensure_ascii=False), encoding="utf-8")
    return entry


def keyed_assets(folder) -> list[dict]:
    """The catalogue of keyed videos in ``folder`` ([] when there is none)."""
    from pathlib import Path
    path = Path(folder) / KEYED_CATALOG
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


# ============================================================================= 6. colour matched to a reference
def video_frames(video, times_s, width: int = 270):
    """Small RGB frames (float32 0..1, H x W x 3) of ``video`` at ``times_s`` (the picture as shown: rotation
    applied), for colour statistics."""
    import subprocess
    import numpy as np
    import proc_guard
    from media_engine import discover_tools, probe_media
    ffmpeg, _probe = discover_tools()
    source = probe_media(video)
    height = int(round(width * source.height / max(1, source.width) / 2) * 2)
    size = width * height * 3
    times = [float(second) for second in times_s]
    frames = []
    # Up to FRAME_BATCH frames in ONE FFmpeg run (a fast seek per input, one frame each, stacked into one tall
    # picture), through proc_guard with a time limit - not one FFmpeg per frame (architecture audit, 17 Nov 2026).
    for first in range(0, len(times), FRAME_BATCH):
        batch = times[first:first + FRAME_BATCH]
        command = [ffmpeg, "-v", "error", "-nostdin"]
        for second in batch:
            command += ["-ss", f"{second:.3f}", "-i", str(video)]
        parts = "".join(f"[{index}:v:0]trim=end_frame=1,setpts=PTS-STARTPTS,scale={width}:{height}:flags=area,"
                        f"setsar=1,format=rgb24[f{index}];" for index in range(len(batch)))
        joined = "".join(f"[f{index}]" for index in range(len(batch)))
        stack = f"{joined}vstack=inputs={len(batch)}[out]" if len(batch) > 1 else "[f0]null[out]"
        command += ["-filter_complex", parts + stack, "-map", "[out]", "-frames:v", "1", "-f", "rawvideo", "-"]
        try:
            raw = proc_guard.run(command, capture_output=True, check=False,
                                 timeout=FRAME_TIMEOUT_S * len(batch)).stdout
        except subprocess.TimeoutExpired:
            raw = b""
        if len(raw) == size * len(batch):
            for index in range(len(batch)):
                chunk = raw[index * size:(index + 1) * size]
                frames.append(np.frombuffer(chunk, np.uint8).reshape(height, width, 3).astype(np.float32) / 255.0)
    if not frames:
        raise MomentError(f"No frames could be read from {video}.")
    return frames


def _lab(rgb):
    import cv2
    import numpy as np
    return cv2.cvtColor(np.clip(rgb, 0, 1).astype(np.float32), cv2.COLOR_RGB2Lab)


def _rgb(lab):
    import cv2
    import numpy as np
    return np.clip(cv2.cvtColor(lab.astype(np.float32), cv2.COLOR_Lab2RGB), 0, 1)


def colour_match(ref_frames, own_frames, *, strength: float = 0.7, white_balance: float = 1.0,
                 contrast: float = 1.0, saturation: float = 1.0, highlight_cap: float = 94.0,
                 midtones: float = 0.0) -> dict:
    """The grade that makes ``own_frames`` look like ``ref_frames`` (plain numbers, saved with the project):
    1. correct - white balance from the owner's whites (bright, nearly grey pixels: clothes, a wall) to neutral;
    2. match - the lightness distribution mapped onto the reference's (quantiles: its blacks, mid-tones and
       highlights) and the colour's mean and spread moved toward the reference's, both by ``strength`` (0-1).
    ``white_balance`` (0-1): how much of the whites' colour cast is taken out (in Lab, mostly in the light
    tones, so skin keeps its warmth). ``midtones`` lifts (+) or lowers (-) the middle tones (-0.3 to 0.3).
    ``contrast`` / ``saturation`` fine-tune by eye; lightness above ``highlight_cap`` rolls off (a face never
    clips)."""
    import numpy as np
    if not 0 <= strength <= 1:
        raise MomentError("strength is from 0 to 1.")
    own = np.concatenate([frame.reshape(-1, 3) for frame in own_frames])
    ref = np.concatenate([frame.reshape(-1, 3) for frame in ref_frames])
    gains = [1.0, 1.0, 1.0]
    white_ab = [0.0, 0.0]
    if white_balance:
        lab = _lab(own[None])[0]
        chroma = np.hypot(lab[:, 1], lab[:, 2])
        chosen = (lab[:, 0] > 60) & (chroma < 30)
        if int(chosen.sum()) > 200:
            light = lab[chosen]
            light = light[light[:, 0] >= np.quantile(light[:, 0], 0.6)]
            white_ab = [float(white_balance) * float(light[:, 1].mean()),
                        float(white_balance) * float(light[:, 2].mean())]
    params = {"gains": gains, "white_ab": white_ab, "strength": float(strength), "contrast": float(contrast),
              "saturation": float(saturation), "highlight_cap": float(highlight_cap), "midtones": float(midtones)}
    own_lab, ref_lab = _lab(own[None])[0], _lab(ref[None])[0]
    own_lab[:, 1:] -= np.outer(_light_weight(own_lab[:, 0]), white_ab)
    q = np.linspace(0, 1, 65)
    params["l_own"] = [round(float(v), 3) for v in np.quantile(own_lab[:, 0], q)]
    params["l_ref"] = [round(float(v), 3) for v in np.quantile(ref_lab[:, 0], q)]
    for axis, name in ((1, "a"), (2, "b")):
        params[f"{name}_own"] = [float(own_lab[:, axis].mean()), float(own_lab[:, axis].std() + 1e-3)]
        params[f"{name}_ref"] = [float(ref_lab[:, axis].mean()), float(ref_lab[:, axis].std() + 1e-3)]
    return params


def _light_weight(light):
    """0 in the shadows, 1 in the light tones (L 25 -> 85, smooth): where the whites' cast is taken out."""
    import numpy as np
    x = np.clip((light - 25) / 60, 0, 1)
    return (x * x * (3 - 2 * x)).astype(np.float32)


def _balance(rgb, gains):
    import numpy as np
    linear = np.power(np.clip(rgb, 0, 1), 2.2) * np.asarray(gains, np.float32)
    return np.power(np.clip(linear, 0, 1), 1 / 2.2).astype(np.float32)


def apply_colour(params: dict, rgb):
    """The grade of colour_match applied to RGB values (float 0..1, any shape ... x 3)."""
    import numpy as np
    shape = rgb.shape
    flat = _balance(rgb.reshape(-1, 3), params["gains"])
    lab = _lab(flat[None])[0]
    lab[:, 1:] -= np.outer(_light_weight(lab[:, 0]), params.get("white_ab", [0.0, 0.0]))
    strength = params["strength"]
    light = lab[:, 0]
    mapped = np.interp(light, params["l_own"], params["l_ref"])
    new = light + strength * (mapped - light)
    new = 50 + (new - 50) * params["contrast"]
    share = np.clip(new / 100, 0, 1)
    new = new + params.get("midtones", 0.0) * 100 * share * (1 - share)
    cap = params["highlight_cap"]
    over = new > cap - 6  # a soft shoulder: the brightest skin and whites keep their detail
    new[over] = (cap - 6) + 6 * np.tanh((new[over] - (cap - 6)) / 6)
    lab[:, 0] = np.clip(new, 0, 100)
    for axis, name in ((1, "a"), (2, "b")):
        mean_own, std_own = params[f"{name}_own"]
        mean_ref, std_ref = params[f"{name}_ref"]
        spread = float(np.clip(std_ref / std_own, 0.8, 1.25))
        scale = (1 + 0.5 * strength * (spread - 1)) * params["saturation"]
        centre = mean_own + 0.5 * strength * (mean_ref - mean_own)
        lab[:, axis] = centre + (lab[:, axis] - mean_own) * scale
    return _rgb(lab[None])[0].reshape(shape)


def bake_cube(params: dict, path, size: int = 33) -> str:
    """The grade as a .cube 3D LUT (red fastest) for the lut effect (FFmpeg lut3d)."""
    import numpy as np
    from pathlib import Path
    steps = np.linspace(0, 1, size, dtype=np.float32)
    b, g, r = np.meshgrid(steps, steps, steps, indexing="ij")
    grid = np.stack([r.ravel(), g.ravel(), b.ravel()], axis=1)
    out = apply_colour(params, grid)
    lines = ["TITLE \"Cutroom colour match\"", f"LUT_3D_SIZE {size}", "DOMAIN_MIN 0 0 0", "DOMAIN_MAX 1 1 1"]
    lines += [f"{x:.6f} {y:.6f} {z:.6f}" for x, y, z in out]
    Path(path).write_text("\n".join(lines) + "\n", encoding="ascii")
    return str(path)


def match_colour_to_reference(video, reference, cube_path, *, strength: float = 0.7, own_times=None,
                              ref_times=None, **fine) -> dict:
    """ONE call: frames of both videos, colour_match, the .cube written. Returns {"cube", "params"}. Put the cube
    on the clips with the lut effect (effect.add lut, path = the cube)."""
    from media_engine import probe_media
    own_len = probe_media(video).duration_ms / 1000
    ref_len = probe_media(reference).duration_ms / 1000
    own_times = own_times or [own_len * (i + 0.5) / 10 for i in range(10)]
    ref_times = ref_times or [ref_len * (i + 0.5) / 10 for i in range(10)]
    params = colour_match(video_frames(reference, ref_times), video_frames(video, own_times), strength=strength,
                          **fine)
    return {"cube": bake_cube(params, cube_path), "params": params}


def grade_own(video, cube_path, *, times=None, white_balance: float = 1.0, contrast: float = 1.1,
              saturation: float = 1.04, midtones: float = 0.03, highlight_cap: float = 95.0) -> dict:
    """ONE call: a grade for the video ON ITS OWN (no reference): its whites made neutral (mostly in the light
    tones, so skin keeps its warmth), a little contrast and depth, a touch of saturation and mid-tone lift, the
    highlights rolled off so a face never clips. Writes the .cube; returns {"cube", "params"}."""
    from media_engine import probe_media
    length = probe_media(video).duration_ms / 1000
    frames = video_frames(video, times or [length * (i + 0.5) / 10 for i in range(10)])
    params = colour_match(frames, frames, strength=0.0, white_balance=white_balance, contrast=contrast,
                          saturation=saturation, midtones=midtones, highlight_cap=highlight_cap)
    return {"cube": bake_cube(params, cube_path), "params": params}


# ============================================================================= 4. edit like a reference
# The reference breakdown's techniques -> the moment (or command) that rebuilds them on the owner's timeline.
TECHNIQUE_MOMENTS = {"counter_roll": "value_ring", "number_slam": "value_ring", "ui_card": "media_card",
                     "particles_objects": "paper_fall", "chart_card": "count_grid", "phone_mockup": "phone_stage",
                     "background_stage": "phone_stage", "chat_bubble": "notice_stack", "progress_timeline": "day_grid",
                     "keyword_colour": "inverted_word", "underline_draw": "select_line",
                     "word_captions": "word_captions"}


def reference_steps(events, mapper, filled: dict) -> list[dict]:
    """graphic.insert_ui_moment steps for a reference's events. ``events``: the breakdown's events [{t, end,
    technique, ...}] in reference seconds; ``mapper(ref_ms) -> timeline ms`` (map_time, then to_timeline);
    ``filled`` {event index: {"moment", "params", "start_shift_ms", "end_shift_ms"}}: the owner's content for each
    event to rebuild (events without an entry are left to other commands - cuts, zooms, sound)."""
    steps = []
    for index, event in enumerate(events):
        entry = filled.get(index)
        if entry is None:
            continue
        moment = entry.get("moment") or TECHNIQUE_MOMENTS.get(event.get("technique", ""))
        if moment is None:
            raise MomentError(f"Event {index + 1} ({event.get('technique')}) has no moment; name one.")
        start = mapper(float(event["t"]) * 1000) + int(entry.get("start_shift_ms", 0))
        end = mapper(float(event["end"]) * 1000) + int(entry.get("end_shift_ms", 0))
        start = max(0, start)
        steps.append({"cmd": "graphic.insert_ui_moment",
                      "args": {"moment": moment, "start_ms": int(start), "duration_ms": int(max(200, end - start)),
                               "params": deepcopy(entry.get("params") or {})},
                      "event": index, "technique": event.get("technique", "")})
    return steps


# ----------------------------------------------------------------------------- the instruction cards
_ISLAMIC_NOT = "In an Islamic video: never over recitation, a verse, a hadith or a dua (the command refuses it)."
MOMENT_CARDS = {
    "value_ring": {
        "when": "A number is the point of the line: income, a goal reached, a score, a percentage, a countdown.",
        "how": "size 0.6-0.75 of the width, upper middle (y 0.2-0.28), behind the head with a person cut-out above "
               "it; from -> to over count_ms 1500-2000; ring = the share reached; letters = days or steps round "
               "the ring; warn_ms turns it red for a 'bad' turn. In 250 ms, out 200 ms; 2-4 s on screen.",
        "why": "A moving number with a ring makes a claim feel real and measurable in one look.",
        "where": "Hook (first 2 s) or the line with the key number; Shorts, motion Shorts, long videos' intros.",
        "not_when": "Over the face; two numbers at once; a number nobody says; calm, slow parts of a talk. "
                    + _ISLAMIC_NOT,
        "pairs_with": ["title.behind_subject", "graphic.insert_ui_moment word_captions"],
        "use_cases": ["Business: monthly income $163 -> $6,000, then red when the plan fails.",
                      "Fitness: a goal ring 0 -> 85 % with suffix %.",
                      "Islamic: prayers 0 -> 5 with suffix /5 and letters F Z A M I.",
                      "Education: a quiz score 0 -> 92 / 100.",
                      "Events: a countdown 10 -> 0 days (from > to counts down)."],
        "example": {"moment": "value_ring", "start_ms": 0, "duration_ms": 2800,
                    "params": {"from": 163, "to": 6000, "prefix": "$", "label": "Income", "pill": "70 h",
                               "letters": ["S", "M", "T", "W", "T", "F", "S"], "ring": 0.8, "warn_ms": 2000}}},
    "media_card": {
        "when": "Time or effort is spent on something while the result stays the same (hours watched, money 0), or "
                "a lesson, course or video is named.",
        "how": "size 0.7-0.8 of the width, lower middle over the chest (y 0.72-0.8); titles change at each step "
               "while the first number counts from count_start_ms over count_ms; the second number stays. Rises "
               "in 250 ms; 2-3 s.",
        "why": "Shows the problem as a picture: the first number grows, the second does not move.",
        "where": "Middle of a Short or a long video, on the line about wasted effort or a course; tech, education, "
                 "finance, fitness.",
        "not_when": "Over the face or the captions; a real app's screen or brand. " + _ISLAMIC_NOT,
        "pairs_with": ["graphic.insert_ui_moment paper_fall", "graphic.insert_ui_moment value_ring"],
        "use_cases": ["Courses: 'watched 180 h, earned $0'.", "Fitness: 'workouts 40, weight lost 0 kg'.",
                      "Cooking: a recipe video card with 'tried 12 times'.",
                      "Islamic: a lesson card 'Seerah class - part 3' with 'days 1 -> 30'.",
                      "Tech: an app tutorial card with 'hours 2 -> 20, bugs fixed 0'."],
        "example": {"moment": "media_card", "start_ms": 3000, "duration_ms": 2500,
                    "params": {"kicker": "Autoplay", "titles": ["Advanced masking", "Every transition"],
                               "subtitles": ["Tutorial - 42:10"],
                               "stats": [{"label": "Watched", "from": 12, "to": 180, "suffix": " h"},
                                         {"label": "Earned", "value": "$0"}]}}},
    "paper_fall": {
        "when": "A wipe from one point to the next with energy, or 'lots of paper' (notes, letters, bills).",
        "how": "Full frame; 5-8 notes over 0.5-1 s, the last one fills the frame (wipe, 250-350 ms) right on the "
               "cut to the next line.",
        "why": "The flying object itself becomes the transition, so the cut feels planned.",
        "where": "Between two ideas in Shorts and motion Shorts; finance, business, education.",
        "not_when": "Calm talks, sad news, more than once a minute; over a key word on screen. " + _ISLAMIC_NOT,
        "pairs_with": ["graphic.insert_ui_moment media_card"],
        "use_cases": ["Business: bills flying away after 'stop wasting money'.",
                      "Education: exam papers falling at 'too many notes'.",
                      "Family: letters falling for a memories video.", "News: papers as a wipe to the next story.",
                      "Islamic: plain paper notes as a wipe between two parts of a lesson (no money)."],
        "example": {"moment": "paper_fall", "start_ms": 4500, "duration_ms": 900, "params": {"count": 6}}},
    "link_rows": {
        "when": "One person (or thing) linked to several others: clients, team members, steps of a process, "
                "students, branches.",
        "how": "size 0.38-0.46 of the width for the rows, lower half (y 0.7-0.8) beside the speaker; the node "
               "pops, the dotted line draws in line_ms 400-600, rows pop step_ms 250-400 apart. 2-3 s.",
        "why": "Turns 'you and the people you serve' into a simple map the eye reads at once.",
        "where": "Middle of a Short or explainer on the line naming the people or steps; business, education, "
                 "real estate, podcasts.",
        "not_when": "Over the face; more than 5 rows; real people's private details. " + _ISLAMIC_NOT,
        "pairs_with": ["graphic.insert_ui_moment word_captions"],
        "use_cases": ["Business: 'You' -> three client names with 'Needs video edits'.",
                      "Process: 'Start' -> Plan, Film, Edit (rows as steps).",
                      "Real estate: 'Agent' -> buyer, seller, bank.",
                      "Islamic: 'Masjid' -> Quran class, food drive, youth circle.",
                      "Kids / school: 'Teacher' -> three classes."],
        "example": {"moment": "link_rows", "start_ms": 7000, "duration_ms": 2400,
                    "params": {"node_label": "You", "rows": [{"title": "Northfield Coffee", "note": "Needs edits"},
                                                             {"title": "Loop Agency", "note": "Needs edits"}]}}},
    "count_grid": {
        "when": "A count of people or things over time: students taught, members, meals served, days done.",
        "how": "size 0.42-0.5 of the width, lower left beside the speaker (x 0.3-0.4, y 0.72-0.8); the number "
               "counts over count_ms 1200-1800 while the dot grid fills; axis labels = the time span. 2-3 s.",
        "why": "Many dots make a big number feel big; the count gives the exact figure.",
        "where": "Proof lines ('I've coached 1,500 editors'); business, education, charity, fitness.",
        "not_when": "Small numbers (under 20 - use value_ring); over the face. " + _ISLAMIC_NOT,
        "pairs_with": ["graphic.insert_ui_moment word_captions"],
        "use_cases": ["Education: 1,500+ students in two years.", "Charity: 10,000 meals served.",
                      "Fitness: 365 workouts in a year (axis Jan - Dec).",
                      "Islamic: 600 hifz students (axis Year 1, Year 2).", "Apps: 50K downloads."],
        "example": {"moment": "count_grid", "start_ms": 10000, "duration_ms": 2600,
                    "params": {"to": 1500, "suffix": "+", "label": "editors coached", "axis": ["Year 1", "Year 2"]}}},
    "phone_stage": {
        "when": "The talk names a page, profile, brand or online presence; a full-screen break from the face.",
        "how": "Full screen (a stage in one colour) for 2-3.5 s, entered by a hard cut and left by a zoom whip; "
               "the phone (size 0.5-0.58 of the width) slides in from the side in 320 ms; words above it build one "
               "by one (the newest grey), the last idea in the cream serif.",
        "why": "One clear stage once a video resets attention and shows the idea as a real-looking page.",
        "where": "The centre of a Short (about 45-60 % in), once; business, creators, tech, marketing.",
        "not_when": "More than once a video or longer than 4 s; a real app's look, logo or name. "
                    + _ISLAMIC_NOT,
        "pairs_with": ["clip.transform", "graphic.insert_ui_moment word_captions"],
        "use_cases": ["Creators: 'a high-quality personal brand' with a profile page.",
                      "Business: a shop's page with its numbers.", "Education: a course page.",
                      "Islamic: a masjid's or madrasa's page (generic, no real app).",
                      "Real estate: an agent's profile."],
        "example": {"moment": "phone_stage", "start_ms": 14500, "duration_ms": 3000,
                    "params": {"lines": [{"text": "just a high quality", "at_ms": 600},
                                         {"text": "personal brand", "at_ms": 2400, "serif": True}]}}},
    "notice_stack": {
        "when": "People reach out or questions arrive: messages, enquiries, viewer questions, reminders, dua "
                "requests, orders.",
        "how": "size 0.6-0.7 of the width, lower middle (y 0.7-0.8); the header first, rows step_ms 500-900 "
               "apart, sliding up 20 px with a fade. 2-3 s.",
        "why": "Shows demand: the viewer sees the result (messages coming) instead of hearing about it.",
        "where": "The 'they will find you' or 'people ask me' line; business, podcasts, education, Islamic Q&A.",
        "not_when": "Real people's private messages or names; over the face; Quran text in a row. "
                    + _ISLAMIC_NOT,
        "pairs_with": ["graphic.insert_ui_moment link_rows"],
        "use_cases": ["Business: client enquiries ('Loved your reels. Open to a monthly retainer?').",
                      "Podcasts: viewer questions for the next episode.",
                      "Islamic: viewer questions ('How do I pray on a plane?') or dua requests.",
                      "Shops: new orders.", "Health: appointment reminders."],
        "example": {"moment": "notice_stack", "start_ms": 19000, "duration_ms": 2800,
                    "params": {"header": "Inquiries", "rows": [{"name": "Loop Agency", "text": "Rates?",
                                                                "tag": "now"}]}}},
    "day_grid": {
        "when": "A number of days, a challenge, a streak or a plan: 30 days of posting, Ramadan's 30 days, a "
                "40-day habit.",
        "how": "size 0.45-0.5 of the width, lower middle (y 0.72-0.8); tiles fill over fill_ms 1500-2500 from "
               "fill_start_ms; the n/total count follows; 2.5-3.5 s.",
        "why": "The filling grid makes a long effort feel doable, one day at a time.",
        "where": "The promise or challenge line; motivation, fitness, education, Islamic (Ramadan, a hifz plan).",
        "not_when": "Over the face; more than 60 days (use count_grid). " + _ISLAMIC_NOT,
        "pairs_with": ["graphic.insert_ui_moment word_captions"],
        "use_cases": ["Creators: 'post every day for 30 days'.", "Islamic: Ramadan 30 days (title 'Ramadan').",
                      "Fitness: 'a 21-day plan' (days 21, columns 7).", "Learning: '40 days of Urdu'.",
                      "Kids: a reading streak."],
        "example": {"moment": "day_grid", "start_ms": 23000, "duration_ms": 3000,
                    "params": {"title": "Next 30 days", "days": 30, "filled": 24}}},
    "card_row": {
        "when": "A series of videos, posts, lessons or episodes: a playlist, a course's parts, results of posting.",
        "how": "size 0.6-0.7 of the width, lower middle (y 0.72-0.8); cards pop left to right step_ms 100-150 "
               "apart; captions under each (views, Part 1..5, a date); the label counts from -> to. 1.5-2.5 s.",
        "why": "Shows the result of steady work as a row of things already made.",
        "where": "The ending or the results line; creators, education, podcasts, Islamic series.",
        "not_when": "Real thumbnails of other people's videos; over the face. " + _ISLAMIC_NOT,
        "pairs_with": ["graphic.insert_ui_moment day_grid"],
        "use_cases": ["Creators: five posts with view counts.", "Courses: Part 1 - Part 5.",
                      "Podcasts: the last five episodes.", "Islamic: a Seerah series, episode by episode.",
                      "Travel: five days of a trip."],
        "example": {"moment": "card_row", "start_ms": 28000, "duration_ms": 1800,
                    "params": {"label": "Posts", "from": 18, "to": 22,
                               "captions": ["644 views", "332 views", "778 views", "1.2K views", "778 views"]}}},
    "inverted_word": {
        "when": "One contrast word turns the talk: BUT, LEKIN (لیکن), STOP, WAIT, NO, NOW.",
        "how": "size 0.04-0.06 of the width (the caption line, y 0.6-0.66), on a jump cut; 300-600 ms; pops in "
               "120 ms; nothing else new at the same moment.",
        "why": "The inverted box is the loudest caption: it marks the turn without a sound effect.",
        "where": "Once or twice a video, on the turn word; every kind of talk.",
        "not_when": "More than twice a video; ordinary words. " + _ISLAMIC_NOT,
        "pairs_with": ["timeline.extract", "graphic.insert_ui_moment word_captions"],
        "use_cases": ["Business: 'BUT' before the solution.", "Urdu talks: 'لیکن' at the turn.",
                      "Safety / health: 'STOP' before a warning.", "Motivation: 'NOW' on the call to act.",
                      "Kids: 'WAIT' before the surprise."],
        "example": {"moment": "inverted_word", "start_ms": 22300, "duration_ms": 450, "params": {"text": "BUT"}}},
    "select_line": {
        "when": "Two or three words should be marked as THE topic (a job title, a product name) without a colour.",
        "how": "size = the phrase's width (0.3-0.55 of the width), just under the caption line; draws in "
               "draw_ms 250-400; holds until the caption changes.",
        "why": "A drawn line points the eye at the words like a pen would.",
        "where": "The hook's second second, or a named term; education, tech, business.",
        "not_when": "Under every caption; under Quran or hadith text. " + _ISLAMIC_NOT,
        "pairs_with": ["graphic.insert_ui_moment word_captions"],
        "use_cases": ["Tech: under 'video editor'.", "Education: under a new term.",
                      "Islamic: under 'sabr' in an Urdu talk (direction rtl).", "Cooking: under the dish's name.",
                      "News: under a place name."],
        "example": {"moment": "select_line", "start_ms": 1500, "duration_ms": 900, "params": {"size": 0.42}}},
    "word_captions": {
        "when": "Every talking video: captions that build word by word, with one key word per line in a calm serif.",
        "how": "size 0.04-0.05 of the width (small bold sans) at chest height (y 0.58-0.66); 1-3 words a card; "
               "the key word key_size 0.09-0.12 in cream italic serif under (or over) the line; words fade up "
               "100 ms on their spoken time.",
        "why": "Small captions keep the face free; the serif key word gives each line one thing to remember.",
        "where": "The whole talk; Shorts, Reels, podcasts' clips, long videos' best parts.",
        "not_when": "Over Quran verses (use Quran captions); a key word on every card (one in two or three). "
                    + _ISLAMIC_NOT,
        "pairs_with": ["graphic.insert_ui_moment inverted_word"],
        "use_cases": ["Business and creators: Shorts captions.", "Education: lesson clips.",
                      "Islamic: Bayan clips in English or Urdu (Urdu keeps Nastaliq).", "Podcasts: best moments.",
                      "Family and travel: a few soft words."],
        "example": {"moment": "word_captions", "start_ms": 0, "duration_ms": 3000,
                    "params": {"cards": [{"start_ms": 0, "end_ms": 1500, "words": [["make", 0], ["money", 400]],
                                          "key": 1}]}}},
}
CARD_KEYS = ("when", "how", "why", "where", "not_when", "pairs_with", "use_cases", "example")
