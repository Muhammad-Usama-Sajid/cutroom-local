"""Rasterize editable graphics data without widgets or changing source media.

QImage and QPainter operate on worker-owned images. The application's GUI
application supplies fonts; a QPixmap or UI object is never used in a worker.
"""

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
import math
import re

import fonts

from PySide6.QtGui import QBrush, QColor, QLinearGradient, QFont, QGuiApplication, QImage, QPainter, QPainterPath, QPen, QTextDocument, QTextCharFormat, QTextCursor, QTextOption


def fill_brush(graphic, rect: QRectF) -> QBrush:
    """Solid ``color``, or a linear gradient to ``gradient_color`` across ``rect``
    along ``gradient_angle`` (0 = left->right, 90 = top->bottom), end to end."""
    if not getattr(graphic, "gradient_color", ""):
        return QBrush(QColor(graphic.color))
    angle = math.radians(graphic.gradient_angle)
    dx, dy = math.cos(angle), math.sin(angle)
    half = (abs(rect.width() * dx) + abs(rect.height() * dy)) / 2
    center = rect.center()
    gradient = QLinearGradient(center.x() - dx * half, center.y() - dy * half,
                               center.x() + dx * half, center.y() + dy * half)
    gradient.setColorAt(0, QColor(graphic.color))
    gradient.setColorAt(1, QColor(graphic.gradient_color))
    return QBrush(gradient)


def text_font(graphic) -> QFont:
    fonts.ensure(graphic.font_family)  # Cutroom's own fonts (Noto Nastaliq Urdu, the Quran font) on every path.
    font = QFont(graphic.font_family)
    font.setPixelSize(max(1, round(graphic.font_size)))
    font.setBold(graphic.bold)
    if graphic.italic:
        font.setItalic(True)
    if graphic.underline:
        font.setUnderline(True)
    if graphic.letter_spacing:
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, graphic.letter_spacing)
    if getattr(graphic, "all_caps", False):
        font.setCapitalization(QFont.Capitalization.AllUppercase)
    return font


# Fonts that draw Urdu as Urdu (Nastaliq) or Arabic as Arabic: a caption in one of them keeps it for every word.
ARABIC_SCRIPT_FAMILIES = frozenset({fonts.URDU_FONT, fonts.NASTALIQ_FONT, fonts.ARABIC_FONT, fonts.NASKH_FONT,
                                    fonts.QURAN_FONT})
_ARABIC_RUN = re.compile("[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]"
                         "(?:[\\s؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿0-9.,!?:;'\"()-]*"
                         "[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿])?")


def _latin_family(family: str) -> bool:
    """Whether ``family`` is a font for Latin letters: the stock font (Segoe UI's Urdu is Naskh, not Nastaliq),
    Cutroom's own Latin fonts, or an installed font with no Arabic letters at all."""
    if family in ARABIC_SCRIPT_FAMILIES:
        return False
    if family == fonts.STOCK_FAMILY or family in fonts.BUNDLED:
        return True
    from PySide6.QtGui import QFontDatabase
    if not QFontDatabase.hasFamily(family):
        return True  # Not installed here: Qt would pick any font for the Urdu words.
    return QFontDatabase.WritingSystem.Arabic not in QFontDatabase.writingSystems(family)


def urdu_runs(graphic, text: str) -> list[tuple[int, int]]:
    """(start, length) in ``text`` of the Urdu words to draw in Noto Nastaliq Urdu although the caption's font is a
    Latin one (a style made for English, a restyle from an English caption, a two-language line): every run of
    Arabic-script letters when the text is Urdu or the run has an Urdu letter. [] when the font draws Urdu itself.
    The owner's rule (decision 43): Urdu is never shown in a Naskh or a Latin fall-back font."""
    if getattr(graphic, "kind", "text") != "text" or not _ARABIC_RUN.search(text):
        return []
    if not _latin_family(graphic.font_family):
        return []
    whole = fonts.is_urdu(text)
    return [(match.start(), match.end() - match.start()) for match in _ARABIC_RUN.finditer(text)
            if whole or fonts.URDU_LETTERS.intersection(match.group())]


def apply_script_fonts(document, graphic) -> bool:
    """Urdu words of a caption in a Latin font are set in Noto Nastaliq Urdu (urdu_runs). True when any were."""
    runs = urdu_runs(graphic, document.toPlainText())
    if not runs:
        return False
    fonts.ensure(fonts.URDU_FONT)
    style = QTextCharFormat()
    style.setFontFamilies([fonts.URDU_FONT])
    style.setFontCapitalization(QFont.Capitalization.MixedCase)
    cursor = QTextCursor(document)
    for start, length in runs:
        cursor.setPosition(start)
        cursor.setPosition(start + length, QTextCursor.MoveMode.KeepAnchor)
        cursor.mergeCharFormat(style)
    return True


def emphasis_ranges(graphic, text: str) -> list[tuple[int, int]]:
    """(start, length) in ``text`` (the graphic's text as the document holds it) of each key word to draw bold in
    ``emphasis_color``: the positions caption_emphasis.emphasised_indices gives (word-by-word captions)."""
    if getattr(graphic, "kind", "text") != "text" or not getattr(graphic, "emphasis_words", None):
        return []
    import re
    from caption_emphasis import emphasised_indices
    wanted = set(emphasised_indices(graphic))
    return [(match.start(), match.end() - match.start())
            for index, match in enumerate(re.finditer(r"\S+", text)) if index in wanted]


def apply_emphasis(document, graphic) -> bool:
    """Draw the graphic's emphasised words bold, in emphasis_color (the text colour when it is ""), in ``document``
    (logical positions, so Urdu and Arabic words are marked right to left too). True when a word was marked."""
    ranges = emphasis_ranges(graphic, document.toPlainText())
    if not ranges:
        return False
    style = QTextCharFormat()
    style.setFontWeight(QFont.Weight.Bold)
    if getattr(graphic, "emphasis_color", ""):
        style.setForeground(QBrush(QColor(graphic.emphasis_color)))
    cursor = QTextCursor(document)
    for start, length in ranges:
        cursor.setPosition(start)
        cursor.setPosition(start + length, QTextCursor.MoveMode.KeepAnchor)
        cursor.mergeCharFormat(_emphasis_style(graphic, style, cursor.selectedText()))
    return True


def _emphasis_style(graphic, style, word: str):
    """The key word's format: bold in its colour; with ``emphasis_font`` (the italic serif) that font in italics
    instead, and ``emphasis_scale`` times the caption's size. Urdu and Arabic words keep the caption's font (a
    Nastaliq stays a Nastaliq) and only grow."""
    family = getattr(graphic, "emphasis_font", "") or ""
    scale = float(getattr(graphic, "emphasis_scale", 1.0) or 1.0)
    if not family and scale == 1.0:
        return style
    import re
    own = QTextCharFormat(style)
    if scale != 1.0:
        sized = QFont()  # Only its size is set, so only the size is merged.
        sized.setPixelSize(max(1, round(graphic.font_size * scale)))
        own.setFont(sized, QTextCharFormat.FontPropertiesInheritanceBehavior.FontPropertiesSpecifiedOnly)
    if family and not re.search("[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]", word):
        fonts.ensure(family)
        own.setFontFamilies([family])
        own.setFontItalic(family == fonts.SERIF_ACCENT_FONT)  # The serif's only file is its italic.
        own.setFontWeight(QFont.Weight.Normal)
        own.setFontCapitalization(QFont.Capitalization.AllUppercase if family in CAPITALS_FONTS
                                  else QFont.Capitalization.MixedCase)
    return own


CAPITALS_FONTS = frozenset({"Anton"})  # Key-word fonts made for capitals: a key word in them is drawn in capitals.


def text_document(graphic):
    """The laid-out text exactly as drawn when outlined, revealed or with emphasised key words (drawn bold, so
    the word boxes of the spoken-word highlight follow them): (document, top offset)."""
    document = QTextDocument()
    document.setDocumentMargin(0)
    document.setDefaultFont(text_font(graphic))
    option = QTextOption()
    # Absolute: "right" means the box's right edge for Urdu and Arabic too. Without it a right-to-left paragraph
    # mirrors the alignment and outlined Urdu set to "right" was drawn on the left (the plain path is not mirrored).
    option.setAlignment({"left": Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute,
                         "center": Qt.AlignmentFlag.AlignHCenter,
                         "right": Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute}[graphic.alignment])
    option.setWrapMode(QTextOption.WrapMode.WordWrap)
    document.setDefaultTextOption(option)
    document.setPlainText(laid_out_text(graphic))
    apply_script_fonts(document, graphic)
    apply_emphasis(document, graphic)
    document.setTextWidth(graphic.width)
    return document, max(0, (graphic.height - document.size().height()) / 2)


OWN_LINE_SCALE = 1.5   # A key word this many times bigger sits on its own line (the rule book's key word).


def laid_out_text(graphic) -> str:
    """The text as the document lays it out: the graphic's words, except that a big key word (emphasis_scale of
    OWN_LINE_SCALE or more, in a caption of several words) gets its own line - the space before and after it
    becomes a line break inside the paragraph (U+2028), so every word keeps its place in the text (word boxes,
    word times and the reveal count the same characters)."""
    text = graphic.text
    if float(getattr(graphic, "emphasis_scale", 1.0) or 1.0) < OWN_LINE_SCALE or len(text.split()) < 2:
        return text
    from caption_emphasis import emphasised_indices
    wanted = set(emphasised_indices(graphic))
    if not wanted:
        return text
    characters = list(text)
    for index, match in enumerate(re.finditer(r"\S+", text)):
        if index not in wanted:
            continue
        for place in (match.start() - 1, match.end()):
            if 0 <= place < len(characters) and characters[place] == " ":
                characters[place] = " "
    return "".join(characters)


def needs_document(graphic) -> bool:
    """Whether a text is drawn through its laid-out document (text_document) rather than one plain drawText: an
    outline, a typewriter reveal, key words, Urdu words in a Latin font, a box per line or word, a key-word
    gradient. The word boxes always come from the document, so these all keep the spoken-word highlight on its
    word."""
    return bool(graphic.stroke_width or getattr(graphic, "reveal_cps", 0) or emphasis_ranges(graphic, graphic.text)
                or getattr(graphic, "box_style", "") or urdu_runs(graphic, graphic.text))


def _draw_key_word_glow(painter, graphic, rect: QRectF, size) -> None:
    """The soft glow of emphasis_color around the key words (emphasis_glow px): the key words drawn alone (the
    other letters see-through, the same layout), blurred and tinted, under the text."""
    from copy import deepcopy
    glow = deepcopy(graphic)
    glow.color = "#00000000"  # See-through letters keep the layout; only the key words leave alpha.
    glow.gradient_color = ""
    glow.stroke_width = 0.0
    glow.background = ""
    glow.box_style = ""
    glow.emphasis_gradient = ""
    glow.shadow_color = graphic.emphasis_color
    glow.shadow_blur = float(graphic.emphasis_glow)
    glow.shadow_dx = glow.shadow_dy = 0.0
    glow.shadow_opacity = 1.0
    _draw_shadow(painter, glow, rect, size)


def line_boxes(graphic) -> list[tuple[float, float, float, float]]:
    """(left, top, right, bottom) in canvas pixels of the text on each laid-out line (its letters only), for the
    "lines" box style; right to left lines too (from reveal_boxes)."""
    lines: dict[tuple[float, float], list] = {}
    characters = [ch for ch in graphic.text if ch != "\n"]
    for character, (left, top, right, bottom) in zip(characters, reveal_boxes(graphic)):
        if not character.isspace():  # A line's box ends at its last letter, not at the space after it.
            lines.setdefault((round(top, 2), round(bottom, 2)), []).append((left, right))
    return [(min(a for a, _b in spans), top, max(b for _a, b in spans), bottom)
            for (top, bottom), spans in sorted(lines.items())]


def box_padding(graphic) -> tuple[float, float]:
    """The space a rounded caption box keeps around its words: (sideways, up and down) in pixels."""
    size = float(graphic.font_size)
    return (0.30 * size, 0.06 * size) if getattr(graphic, "box_style", "") == "lines" else (0.10 * size, 0.0)


def _word_padding(graphic) -> float:
    """Sideways space around a spoken word's box (the "box" highlight style draws its box that wide)."""
    return 0.10 * float(graphic.font_size) if getattr(graphic, "highlight_style", "") == "box" else 0.0


def draw_boxes(painter, graphic) -> None:
    """The rounded boxes of the "lines" and "words" box styles, in ``background`` at ``box_opacity``."""
    style = getattr(graphic, "box_style", "")
    if not graphic.background or style not in ("lines", "words"):
        return
    colour = QColor(graphic.background)
    colour.setAlphaF(max(0.0, min(1.0, float(getattr(graphic, "box_opacity", 1.0)))))
    pad_x, pad_y = box_padding(graphic)
    radius = 0.22 * float(graphic.font_size)
    painter.save()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(colour)
    boxes = line_boxes(graphic) if style == "lines" else word_boxes(graphic, padded=False)
    shape = QPainterPath()
    for left, top, right, bottom in _ink_rows(graphic, boxes):
        box = QRectF(left - pad_x, top - pad_y, right - left + 2 * pad_x, bottom - top + 2 * pad_y)
        one = QPainterPath()
        one.addRoundedRect(box, min(radius, box.height() / 2), min(radius, box.height() / 2))
        shape = shape.united(one)  # Touching line boxes become one shape (no darker band where they meet).
    painter.drawPath(shape)
    painter.restore()


def reveal_boxes(graphic) -> list[tuple[float, float, float, float]]:
    """(left, top, right, bottom) of each character in reading order, in canvas pixels,
    from the same layout the renderer draws (bidi: right-to-left lines grow leftwards)."""
    if QGuiApplication.instance() is None:
        raise ValueError("Start the desktop application before laying out text.")
    document, top = text_document(graphic)
    document.documentLayout()  # Ensure layout.
    boxes = []
    block = document.begin()
    while block.isValid():
        layout = block.layout()
        origin = document.documentLayout().blockBoundingRect(block).topLeft()
        for position in range(block.length() - 1):
            line = layout.lineForTextPosition(position)
            if not line.isValid():
                continue
            a, b = line.cursorToX(position), line.cursorToX(position + 1)
            if isinstance(a, tuple):
                a, b = a[0], b[0]
            left, right = sorted((a, b))
            boxes.append((graphic.x + origin.x() + left, graphic.y + top + origin.y() + line.y(),
                          graphic.x + origin.x() + right, graphic.y + top + origin.y() + line.y() + line.height()))
        block = block.next()
    return boxes


def line_ink(graphic) -> dict[tuple[float, float], tuple[float, float]]:
    """{(line top, line bottom): (box top, box bottom)} in canvas pixels for each laid-out line: the height a
    caption box needs there - the letters' own ink, and at least from a capital's top to a descender's foot of the
    caption's font. Nastaliq's lines are very tall (room for stacked letters), so a box the line's height looked
    clumsy on Urdu; Latin boxes keep one height whatever the letters."""
    document, top = text_document(graphic)
    document.documentLayout()
    size = float(graphic.font_size)
    found: dict[tuple[float, float], tuple[float, float]] = {}
    block = document.begin()
    while block.isValid():
        layout = block.layout()
        origin = document.documentLayout().blockBoundingRect(block).topLeft()
        for number in range(layout.lineCount()):
            line = layout.lineAt(number)
            line_top = graphic.y + top + origin.y() + line.y()
            baseline = line_top + line.ascent()
            ink_top, ink_bottom = baseline - 0.80 * size, baseline + 0.26 * size
            for run in line.glyphRuns():
                raw = run.rawFont()  # The glyphs' own outlines: their ink (a run's bounding box is the font's).
                for index, place in zip(run.glyphIndexes(), run.positions()):
                    bounds = raw.pathForGlyph(index).boundingRect()
                    if bounds.isValid() and not bounds.isEmpty():
                        ink_top = min(ink_top, graphic.y + top + origin.y() + place.y() + bounds.top())
                        ink_bottom = max(ink_bottom, graphic.y + top + origin.y() + place.y() + bounds.bottom())
            key = (round(line_top, 2), round(line_top + line.height(), 2))
            found[key] = (max(key[0], ink_top), min(key[1], ink_bottom))
        block = block.next()
    return found


def _ink_rows(graphic, boxes):
    """``boxes`` (line-tall) with the top and bottom of their line's ink (line_ink)."""
    rows = line_ink(graphic)
    fitted = []
    for left, top, right, bottom in boxes:
        key = (round(top, 2), round(bottom, 2))
        ink = rows.get(key) or next((value for (a, b), value in rows.items()
                                     if abs(a - top) < 1 and abs(b - bottom) < 1), (top, bottom))
        fitted.append((left, ink[0], right, ink[1]))
    return fitted


def word_boxes(graphic, padded: bool = True) -> list[tuple[float, float, float, float]]:
    """(left, top, right, bottom) of each whitespace-separated word of the text, in
    canvas pixels, from the same layout the renderer draws (reveal_boxes per character).
    With the "box" highlight style each box is ``padded`` sideways by the box's margin, so the spoken word's
    crop holds its whole box."""
    pad = _word_padding(graphic) if padded else 0.0
    if pad:
        return [(left - pad, top, right + pad, bottom) for left, top, right, bottom in word_boxes(graphic, False)]
    boxes = reveal_boxes(graphic)
    words, current = [], []
    characters = [ch for ch in graphic.text if ch != "\n"]
    for ch, box in zip(characters, boxes):
        if ch.isspace():
            if current:
                words.append(current)
                current = []
        else:
            current.append(box)
    if current:
        words.append(current)
    return [(min(b[0] for b in word), min(b[1] for b in word), max(b[2] for b in word), max(b[3] for b in word))
            for word in words]


def word_windows(graphic, duration_ms: int) -> list[tuple[int, int]]:
    """[start, end] of each word in graphic time: the stored word_times, or the words
    sharing ``duration_ms`` in proportion to their length when none are stored."""
    words = graphic.text.split()
    if not words:
        return []
    if graphic.word_times and len(graphic.word_times) == len(words):
        return [(int(start), int(end)) for start, end in graphic.word_times]
    total = sum(len(word) + 1 for word in words)
    windows, cursor = [], 0.0
    for word in words:
        span = duration_ms * (len(word) + 1) / total
        windows.append((round(cursor), round(cursor + span)))
        cursor += span
    return windows


def noise_values(width: int, height: int, scale: float, octaves: int, seed: int, offset_px: float = 0.0,
                 logical=None):
    """Value noise in 0..1 (numpy array height x width): per octave a seeded random
    grid of ``scale / 2**octave`` px cells, bilinearly interpolated, summed with
    halving amplitudes and normalised to the full range. Deterministic by seed.
    ``offset_px`` shifts the sampling window along x (the texture drifts) on a grid
    that wraps, so any offset stays inside the seeded random field. ``logical`` (w, h): the same field as a
    texture of that size, sampled at the centres of width x height pixels (a texture drawn at the export size,
    decision 66: the very field, fewer points)."""
    try:
        import numpy as np
    except ImportError as error:
        raise ValueError("Noise textures need the numpy add-on (installed with opencv-python-headless).") from error
    total = np.zeros((height, width), dtype=np.float64)
    amplitude, weight = 1.0, 0.0
    field_w, field_h = logical if logical is not None else (width, height)
    step_x, step_y = field_w / width, field_h / height
    points_x = np.arange(width) * step_x + (step_x - 1) / 2 if logical is not None else np.arange(width)
    points_y = np.arange(height) * step_y + (step_y - 1) / 2 if logical is not None else np.arange(height)
    for octave in range(max(1, int(octaves))):
        cell = max(2.0, float(scale) / (2 ** octave))
        cells_x, cells_y = int(field_w / cell) + 2, int(field_h / cell) + 2
        grid = np.random.default_rng(int(seed) * 1000 + octave).random((cells_y, cells_x))
        xs = (points_x + float(offset_px)) / cell
        ys = points_y / cell
        x0, y0 = np.floor(xs).astype(int), np.floor(ys).astype(int)
        fx, fy = xs - x0, ys - y0
        x0 = np.mod(x0, cells_x - 1)  # Wrap the drift inside the random field (period = the field width).
        fx, fy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)  # Smoothstep between grid values.
        top = grid[y0[:, None], x0[None, :]] * (1 - fx)[None, :] + grid[y0[:, None], x0[None, :] + 1] * fx[None, :]
        bottom = grid[y0[:, None] + 1, x0[None, :]] * (1 - fx)[None, :] + grid[y0[:, None] + 1, x0[None, :] + 1] * fx[None, :]
        total += (top * (1 - fy)[:, None] + bottom * fy[:, None]) * amplitude
        weight += amplitude
        amplitude /= 2
    total /= weight
    low, high = float(total.min()), float(total.max())
    return (total - low) / (high - low) if high > low else total * 0


def is_animated(graphic) -> bool:
    """Whether the graphic changes over time and is rendered as an image sequence."""
    if graphic is None:
        return False
    if graphic.kind == "noise":
        return bool(getattr(graphic, "noise_speed", 0.0) or getattr(graphic, "noise_evolution", 0.0))
    if graphic.kind == "path":
        return bool(getattr(graphic, "path_keyframes", None))
    return graphic.kind in ("particles", "lottie", "motion_overlay")


def path_nodes_at(graphic, time_ms: float) -> list:
    """The path's nodes at ``time_ms`` of the graphic's own clock: linear between the
    surrounding keyframes, the first / last held outside them, path_points when none."""
    keyframes = getattr(graphic, "path_keyframes", None) or []
    if not keyframes:
        return graphic.path_points
    if time_ms <= keyframes[0][0]:
        return keyframes[0][1]
    for (left_time, left), (right_time, right) in zip(keyframes, keyframes[1:]):
        if time_ms < right_time:
            fraction = (time_ms - left_time) / (right_time - left_time)
            return [[a + (b - a) * fraction for a, b in zip(node_a, node_b)] for node_a, node_b in zip(left, right)]
    return keyframes[-1][1]


def particles_at(graphic, time_ms: float) -> list[tuple[float, float, float, int]]:
    """(x, y, alpha 0..1, colour index) of each live particle at ``time_ms``, in the
    graphic's box coordinates. Births are staggered over one life so the stream is
    steady; each particle repeats its own path every life (deterministic by seed).
    The stream is already running at time 0 (the owner's report, 15 Nov: the field
    started empty), and ``particle_spread`` is only the width of the field the
    particles are born across, at the top edge (it also moved their start down)."""
    import random
    count = max(1, int(graphic.particle_count))
    life = max(0.1, float(graphic.particle_life))
    generator = random.Random(int(graphic.particle_seed) * 7919 + count)
    seconds = time_ms / 1000.0
    out = []
    for index in range(count):
        birth = (index / count) * life
        spread = max(0.0, min(1.0, float(graphic.particle_spread)))
        start_x = (0.5 - spread / 2 + spread * generator.random()) * graphic.width
        generator.random()  # Was the start height (spread < 1 moved it down); kept so each path stays the same.
        start_y = 0.0
        drift = (generator.random() - 0.5) * float(graphic.particle_speed) * 0.5
        speed = float(graphic.particle_speed) * (0.6 + 0.8 * generator.random())
        size_jitter = 0.6 + 0.8 * generator.random()
        colour_index = index % 2
        age = (seconds - birth) % life  # Before its first birth a particle is on its previous round: no empty start.
        x = start_x + drift * age
        y = start_y + speed * age + 0.5 * float(graphic.particle_gravity) * age * age
        alpha = 1.0 - age / life
        out.append((graphic.x + x, graphic.y + y, alpha, colour_index, size_jitter))
    return out


def noise_image(graphic, width: int, height: int, time_ms: float = 0.0, logical=None):
    """A QImage of the graphic's noise texture, ``width`` x ``height``, dark colour -> light
    colour. Animated noise drifts ``noise_speed`` px/s and boils ``noise_evolution``
    cycles/s (a smooth crossfade between the seed's field and the next seed's)."""
    import numpy as np
    seconds = time_ms / 1000.0
    offset = float(getattr(graphic, "noise_speed", 0.0)) * seconds
    values = noise_values(width, height, graphic.noise_scale, graphic.noise_octaves, graphic.noise_seed, offset,
                          logical)
    evolution = float(getattr(graphic, "noise_evolution", 0.0))
    if evolution:
        phase = (seconds * evolution) % 1.0
        step = int(seconds * evolution)
        first = noise_values(width, height, graphic.noise_scale, graphic.noise_octaves, graphic.noise_seed + step, offset,
                             logical)
        second = noise_values(width, height, graphic.noise_scale, graphic.noise_octaves, graphic.noise_seed + step + 1,
                              offset, logical)
        weight = phase * phase * (3 - 2 * phase)
        values = first * (1 - weight) + second * weight
    dark = QColor(graphic.color)
    light = QColor(graphic.gradient_color or "#ffffff")
    pixels = np.empty((height, width, 4), dtype=np.uint8)
    for channel, (a, b) in enumerate(((dark.blue(), light.blue()), (dark.green(), light.green()),
                                      (dark.red(), light.red()))):
        pixels[:, :, channel] = np.clip(a + (b - a) * values, 0, 255).astype(np.uint8)
    pixels[:, :, 3] = 255
    image = QImage(pixels.data, width, height, width * 4, QImage.Format.Format_ARGB32)
    return image.copy()  # Own the memory after the numpy buffer goes away.


def raster_digest(graphic, width: int, height: int, *, fps=None, frames=None, time_ms=None) -> str:
    """Content digest of a graphic at a raster size: the raster cache key (live and export).
    An image sequence adds its rate and frame count, a single animated frame its time."""
    import hashlib
    import json
    from project import plain_data
    payload = json.dumps([plain_data(graphic), width, height, str(fps) if fps is not None else None, frames,
                          None if time_ms is None else round(float(time_ms), 3)], sort_keys=True, default=str)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:24]


def sequence_frames(graphic_duration_ms: int, fps) -> int:
    """Frames an animated graphic's sequence needs to cover its source duration."""
    from fractions import Fraction
    rate = Fraction(fps)
    return max(1, int(-(-Fraction(int(graphic_duration_ms)) * rate // 1000)))


CANVAS_KEY = b"CutroomCanvas"  # PNG text entry of a cropped raster: "x,y,canvas width,canvas height".


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    import struct
    import zlib
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def write_png(image: QImage, path, *, crop: bool = False) -> None:
    """Write ``image`` as an 8-bit RGBA PNG with straight (not premultiplied) alpha - the pixels Qt's own PNG
    writer stores (the same conversion, checked by tests/test_sprite_layers.py) - with zlib level 1 and no row
    filters. ``crop`` keeps only the box of pixels with any alpha (a fully transparent picture keeps 2 x 2 pixels
    at the top left) and records the box's place on the canvas in a CutroomCanvas text entry."""
    import struct
    import zlib
    import numpy as np
    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    width, height, stride = rgba.width(), rgba.height(), rgba.bytesPerLine()
    pixels = np.frombuffer(rgba.constBits(), np.uint8, count=stride * height).reshape(height, stride)[:, :width * 4]
    extra = b""
    if crop:
        alpha = pixels[:, 3::4]
        rows, columns = np.flatnonzero(alpha.any(axis=1)), np.flatnonzero(alpha.any(axis=0))
        if len(rows):
            left, top, right, bottom = int(columns[0]), int(rows[0]), int(columns[-1]) + 1, int(rows[-1]) + 1
        else:
            left, top, right, bottom = 0, 0, min(2, width), min(2, height)
        pixels = pixels[top:bottom, left * 4:right * 4]
        extra = _png_chunk(b"tEXt", CANVAS_KEY + b"\0" + f"{left},{top},{width},{height}".encode("ascii"))
    box_h, box_w = pixels.shape[0], pixels.shape[1] // 4
    rows = np.zeros((box_h, box_w * 4 + 1), np.uint8)  # Each row: filter type 0 (none), then its bytes.
    rows[:, 1:] = pixels
    header = struct.pack(">IIBBBBB", box_w, box_h, 8, 6, 0, 0, 0)
    data = (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", header) + extra
            + _png_chunk(b"IDAT", zlib.compress(rows.tobytes(), 1)) + _png_chunk(b"IEND", b""))
    try:
        Path(path).write_bytes(data)
    except OSError as error:
        raise ValueError("The temporary graphic image could not be written.") from error


def read_canvas_box(path) -> tuple[int, int, int, int, int, int] | None:
    """(x, y, box width, box height, canvas width, canvas height) of a raster written with crop=True, or None for
    any other picture (a whole-canvas raster). Reads only the PNG's first chunks."""
    import struct
    try:
        with open(path, "rb") as handle:
            if handle.read(8) != b"\x89PNG\r\n\x1a\n":
                return None
            size = None
            for _chunk in range(8):
                head = handle.read(8)
                if len(head) < 8:
                    return None
                length, kind = struct.unpack(">I", head[:4])[0], head[4:]
                if kind == b"IDAT" or length > 1 << 20:
                    return None
                body = handle.read(length)
                handle.read(4)
                if kind == b"IHDR":
                    size = struct.unpack(">II", body[:8])
                elif kind == b"tEXt" and body.startswith(CANVAS_KEY + b"\0") and size is not None:
                    x, y, width, height = (int(v) for v in body[len(CANVAS_KEY) + 1:].decode("ascii").split(","))
                    return x, y, size[0], size[1], width, height
    except (OSError, ValueError, struct.error):
        return None
    return None


def render_sequence(graphic, width: int, height: int, directory: str | Path, fps, frames: int, workers: int = 4,
                    cancel_event=None, fast_write: bool = False, logical=None) -> str:
    """Render an animated graphic's frames 0..frames-1 as ``f%06d.png`` into ``directory``
    (``workers`` at a time) and return the image2 pattern. Frame n is the graphic at
    n / fps seconds of its own clock. ``fast_write``: render_graphic's faster writer (the same pixels);
    ``logical``: render_graphic's logical canvas."""
    from concurrent.futures import ThreadPoolExecutor
    from fractions import Fraction
    import os
    folder = Path(directory)
    folder.mkdir(parents=True, exist_ok=True)
    period_ms = 1000 / Fraction(fps)

    def one(index):
        if cancel_event is not None and cancel_event.is_set():
            return
        if fast_write or logical is not None:
            render_graphic(graphic, width, height, folder / f"f{index:06d}.png", float(index * period_ms),
                           fast_write=fast_write, logical=logical)
        else:
            render_graphic(graphic, width, height, folder / f"f{index:06d}.png", float(index * period_ms))

    with ThreadPoolExecutor(max_workers=max(1, min(workers, os.cpu_count() or 1))) as pool:
        for future in [pool.submit(one, index) for index in range(frames)]:
            future.result()
    return str(folder / "f%06d.png")


def scaled_graphic(graphic, factor: float):
    """The same graphic laid out for a canvas ``factor`` times the sequence size (live
    rasters at the playback size): positions, box, font, tracking, outline and noise
    cells scale; normalised path nodes and colours do not."""
    from copy import deepcopy
    copy = deepcopy(graphic)
    for name in ("x", "y", "width", "height", "font_size", "letter_spacing", "stroke_width", "noise_scale",
                 "noise_speed", "particle_size", "particle_speed", "particle_gravity", "shadow_blur", "shadow_dx",
                 "shadow_dy", "emphasis_glow"):
        setattr(copy, name, float(getattr(graphic, name)) * factor)
    copy.width, copy.height = max(1.0, copy.width), max(1.0, copy.height)
    copy.font_size = max(1.0, copy.font_size)
    return copy


def highlight_graphic(graphic):
    """The same text drawn in the highlight colour: solid fill, no background. Emphasised words stay bold (the same
    layout) and light up in the highlight colour too while spoken."""
    from copy import deepcopy
    copy = deepcopy(graphic)
    copy.color = graphic.highlight_color
    if getattr(graphic, "emphasis_words", None):
        copy.emphasis_color = graphic.highlight_color
    copy.gradient_color = ""
    copy.background = ""
    copy.highlight_color = ""
    copy.reveal_cps = 0.0
    copy.emphasis_gradient = ""
    copy.emphasis_glow = 0.0
    copy.shadow_color = ""  # The plain picture already has the shadow; a second one would darken the word's box.
    if getattr(graphic, "highlight_style", "") == "box":
        # The "box" style: each word on a rounded box in the highlight colour (the spoken word's crop takes its
        # own), the letters dark or white on it, whichever reads better; no outline.
        copy.background = graphic.highlight_color
        copy.box_style = "words"
        copy.box_opacity = 1.0
        copy.color = contrast_text(graphic.highlight_color)
        if getattr(graphic, "emphasis_words", None):
            copy.emphasis_color = copy.color
        copy.stroke_width = 0.0
    return copy


def contrast_text(colour: str) -> str:
    """Near-black or white: the letter colour that reads best on ``colour`` (a #rrggbb box)."""
    value = QColor(colour)
    light = 0.2126 * value.redF() + 0.7152 * value.greenF() + 0.0722 * value.blueF()
    return "#111111" if light > 0.55 else "#ffffff"


def _apply_emphasis_gradient(document, graphic, top: float) -> None:
    """A key word filled with a gradient from emphasis_color to emphasis_gradient, top to bottom of its own line
    (document coordinates; the document is laid out)."""
    second = getattr(graphic, "emphasis_gradient", "")
    if not second or not graphic.emphasis_color:
        return
    cursor = QTextCursor(document)
    for start, length in emphasis_ranges(graphic, document.toPlainText()):
        block = document.findBlock(start)
        line = block.layout().lineForTextPosition(start - block.position())
        if not line.isValid():
            continue
        origin = document.documentLayout().blockBoundingRect(block).topLeft()
        y0 = origin.y() + line.y()
        gradient = QLinearGradient(0, y0 + line.height() * 0.15, 0, y0 + line.height() * 0.85)
        gradient.setColorAt(0, QColor(graphic.emphasis_color))
        gradient.setColorAt(1, QColor(second))
        style = QTextCharFormat()
        style.setForeground(QBrush(gradient))
        cursor.setPosition(start)
        cursor.setPosition(start + length, QTextCursor.MoveMode.KeepAnchor)
        cursor.mergeCharFormat(style)


def _draw_text(painter, graphic, rect: QRectF) -> None:
    """A text graphic's boxes and letters on ``painter`` (logical canvas coordinates)."""
    font = text_font(graphic)  # The same font as the laid-out document (Cutroom's own fonts registered).
    painter.setFont(font)
    painter.setPen(QPen(fill_brush(graphic, rect), 1))
    alignment = {
        "left": Qt.AlignmentFlag.AlignLeft,
        "center": Qt.AlignmentFlag.AlignHCenter,
        "right": Qt.AlignmentFlag.AlignRight,
    }[graphic.alignment]
    if not needs_document(graphic):
        painter.drawText(rect, alignment | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap, graphic.text)
        return
    # Revealed text, key words, boxes and Urdu words in a Latin font use this layout too, so reveal and word
    # boxes match the pixels (one path for the paused frame, the live preview and the export).
    draw_boxes(painter, graphic)
    document, top = text_document(graphic)
    cursor = QTextCursor(document)
    cursor.select(QTextCursor.SelectionType.Document)
    style = QTextCharFormat()
    # Document coordinates: the box's top-left is (0, -top).
    style.setForeground(fill_brush(graphic, QRectF(0, -top, graphic.width, graphic.height)))
    outside = bool(graphic.stroke_width and getattr(graphic, "stroke_outside", False))
    if graphic.stroke_width and not outside:
        style.setTextOutline(QPen(QColor(graphic.stroke_color), graphic.stroke_width))
    cursor.mergeCharFormat(style)
    apply_emphasis(document, graphic)  # The key words' colour over the whole text's fill.
    _apply_emphasis_gradient(document, graphic, top)
    pad_x, pad_y = box_padding(graphic) if getattr(graphic, "box_style", "") else (0.0, 0.0)
    pad_x = max(pad_x, _word_padding(graphic))
    painter.save()
    painter.setClipRect(rect.adjusted(-pad_x, -pad_y, pad_x, pad_y))
    painter.translate(graphic.x, graphic.y+top)
    if outside:
        # The outline first, twice as wide and in the outline colour, then the letters over it: the outline shows
        # only outside them.
        ring = document.clone()
        every = QTextCursor(ring)
        every.select(QTextCursor.SelectionType.Document)
        outline = QTextCharFormat()
        outline.setForeground(QBrush(QColor(graphic.stroke_color)))
        outline.setTextOutline(QPen(QColor(graphic.stroke_color), 2 * graphic.stroke_width, Qt.PenStyle.SolidLine,
                                    Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        every.mergeCharFormat(outline)
        ring.drawContents(painter)
    document.drawContents(painter)
    painter.restore()


def _blurred(alpha, radius: float):
    """``alpha`` (a float numpy array) blurred about like a Gaussian of ``radius`` px: three box blurs each way."""
    import numpy as np
    size = max(1, int(round(radius / 2)))
    window = 2 * size + 1
    for axis in (0, 1):
        for _ in range(3):
            pad = [(0, 0), (0, 0)]
            pad[axis] = (size + 1, size)
            total = np.cumsum(np.pad(alpha, pad), axis=axis)
            count = total.shape[axis]
            alpha = (np.take(total, range(window, count), axis=axis)
                     - np.take(total, range(0, count - window), axis=axis)) / window
    return alpha


def _draw_shadow(painter, graphic, rect: QRectF, size) -> None:
    """The text's soft shadow (or glow) under it: the letters (and boxes) drawn alone, their alpha blurred by
    shadow_blur, tinted shadow_color at shadow_opacity, moved by shadow_dx / shadow_dy. Drawn into the picture once,
    so an export pays nothing per frame."""
    import numpy as np
    width, height = int(size[0]), int(size[1])
    layer = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    if layer.isNull():
        return
    layer.fill(Qt.GlobalColor.transparent)
    scale_x, scale_y = painter.transform().m11() or 1.0, painter.transform().m22() or 1.0
    inner = QPainter(layer)
    inner.setRenderHint(QPainter.RenderHint.Antialiasing)
    inner.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    inner.setTransform(painter.transform())
    _draw_text(inner, graphic, rect)
    inner.end()
    stride = layer.bytesPerLine()
    pixels = np.frombuffer(layer.constBits(), np.uint8, count=stride * height).reshape(height, stride // 4, 4)
    alpha = pixels[:, :width, 3]
    rows, columns = np.flatnonzero(alpha.any(axis=1)), np.flatnonzero(alpha.any(axis=0))
    if not len(rows):
        return
    radius = max(0.0, float(graphic.shadow_blur)) * (scale_x + scale_y) / 2
    reach = int(math.ceil(radius * 1.5)) + 2
    top, left = max(0, rows[0] - reach), max(0, columns[0] - reach)
    bottom, right = min(height, rows[-1] + 1 + reach), min(width, columns[-1] + 1 + reach)
    part = alpha[top:bottom, left:right].astype(np.float32) / 255.0
    if radius >= 0.5:
        part = _blurred(part, radius)
    part = np.clip(part * float(graphic.shadow_opacity), 0.0, 1.0)
    colour = QColor(graphic.shadow_color)
    shadow = np.empty(part.shape + (4,), np.uint8)
    level = (part * 255.0 + 0.5).astype(np.uint8)
    # Premultiplied BGRA in memory (Format_ARGB32_Premultiplied on a little-endian PC).
    shadow[:, :, 0] = (part * colour.blue() + 0.5).astype(np.uint8)
    shadow[:, :, 1] = (part * colour.green() + 0.5).astype(np.uint8)
    shadow[:, :, 2] = (part * colour.red() + 0.5).astype(np.uint8)
    shadow[:, :, 3] = level
    shadow = np.ascontiguousarray(shadow)
    picture = QImage(shadow.data, shadow.shape[1], shadow.shape[0], shadow.shape[1] * 4,
                     QImage.Format.Format_ARGB32_Premultiplied).copy()
    painter.save()
    painter.resetTransform()
    painter.drawImage(QPointF(left + float(graphic.shadow_dx) * scale_x, top + float(graphic.shadow_dy) * scale_y),
                      picture)
    painter.restore()


def draw_motion_overlay(painter, graphic, time_ms: float, canvas) -> None:
    """A motion overlay (motion_overlay.py): the plan's frame at ``time_ms`` of its own clock, drawn by ThorVG
    (overlay_renderer.render_frame, straight alpha) over the whole ``canvas`` (the logical canvas, w x h). Paused
    frames, range renders and live playback take this path at the clip's track; Export pipes the frames instead."""
    from overlay_renderer import OverlayError, render_frame
    try:
        pixels = render_frame(graphic.overlay, time_ms)
    except (OverlayError, ValueError) as error:
        raise ValueError(f"The motion overlay could not be drawn: {error}") from None
    height, width = pixels.shape[:2]
    frame = QImage(pixels.data, width, height, width * 4, QImage.Format.Format_RGBA8888)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    painter.drawImage(QRectF(0, 0, float(canvas[0]), float(canvas[1])), frame)
    painter.restore()


def render_graphic(graphic, width: int, height: int, destination: str | Path, time_ms: float = 0.0, *,
                   crop: bool = False, fast_write: bool = False, logical=None) -> Path:
    """Render the logical full-resolution canvas to a transparent PNG.

Text is always plain text. Qt's text layout supplies bidi and shaping for
mixed English, Arabic and Urdu, using the installed font/fallbacks.
    ``time_ms`` (the graphic's own clock) picks the frame of an animated graphic.

    ``crop``: the PNG holds only the box of pixels with any alpha, and a "CutroomCanvas" text entry says where
    that box sits on the width x height canvas (read_canvas_box; media_engine pads it back to the canvas, the same
    pixels). Saving a mostly empty 2160 x 4096 canvas was most of a caption's 1.5 s raster (14 Nov 2026 audit).
    ``fast_write``: the same pixels written by write_png (light zlib, no row filters), about 3 times faster
    than Qt's PNG writer on a full canvas. Both are for exports' rasters; the defaults are unchanged.
    ``logical`` (canvas width, height): the graphic's coordinates are on that canvas and the picture is drawn
    width x height, scaled (decision 66: titles drawn at the export size, not drawn large and shrunk). The layout,
    fonts and line breaks are those of the logical canvas; only the drawing is scaled.
    """
    image = render_image(graphic, width, height, time_ms, logical=logical)
    path = Path(destination)
    if crop or fast_write:
        write_png(image, path, crop=crop)
        return path
    # Quality 80 = light zlib compression: lossless, ~20 % faster to write than the default
    # (measured 96 vs 122 ms for a 1080x1920 caption; the file stays small).
    if not image.save(str(path), "PNG", 80):
        raise ValueError("The temporary graphic image could not be written.")
    return path


def render_image(graphic, width: int, height: int, time_ms: float = 0.0, *, logical=None) -> QImage:
    """The graphic drawn on a transparent width x height canvas in memory (render_graphic writes it to a PNG;
    the caption style previews draw it straight into their picture)."""
    if QGuiApplication.instance() is None:
        raise ValueError("Start the desktop application before rendering editable graphics.")
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    if image.isNull():
        raise ValueError("Not enough memory to render this graphic. Use a smaller sequence.")
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    if not painter.isActive():
        raise ValueError("The graphic canvas could not be created.")
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        if logical is not None and tuple(logical) != (width, height):
            painter.scale(width / logical[0], height / logical[1])
        rect = QRectF(graphic.x, graphic.y, graphic.width, graphic.height)
        painter.setPen(Qt.PenStyle.NoPen)
        if graphic.background and not (graphic.kind == "text" and getattr(graphic, "box_style", "")):
            fill = QColor(graphic.background)
            if float(getattr(graphic, "box_opacity", 1.0)) < 1.0:
                fill.setAlphaF(float(graphic.box_opacity))
            painter.fillRect(rect, fill)
        if graphic.kind in ("null", "adjustment"):
            pass
        elif graphic.kind == "image":
            # A picture file (Brand Kit logo / watermark) fitted into the box, centred, on the transparent canvas.
            picture = QImage(graphic.text)
            if picture.isNull():
                raise ValueError(f"The picture {Path(graphic.text).name} could not be read.")
            fitted = picture.scaled(max(1, round(graphic.width)), max(1, round(graphic.height)),
                                    Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            painter.drawImage(QPointF(graphic.x + (graphic.width - fitted.width()) / 2,
                                      graphic.y + (graphic.height - fitted.height()) / 2), fitted)
        elif graphic.kind == "noise":
            texture_w, texture_h = max(1, round(graphic.width)), max(1, round(graphic.height))
            if logical is not None and tuple(logical) != (width, height):
                # Drawn at the export size: the same field at the pixels the picture has there (the full-size field
                # cost 5.4 s a frame at 2160 x 4096).
                small_w = max(1, round(texture_w * width / logical[0]))
                small_h = max(1, round(texture_h * height / logical[1]))
                texture = noise_image(graphic, small_w, small_h, time_ms, logical=(texture_w, texture_h))
            else:
                texture = noise_image(graphic, texture_w, texture_h, time_ms)
            painter.drawImage(rect, texture)
        elif graphic.kind == "lottie":
            # An imported Lottie animation (lottie_import): the frame at time_ms of its own clock, fitted into the box.
            from lottie_import import draw_graphic
            draw_graphic(painter, graphic, time_ms)
        elif graphic.kind == "motion_overlay":
            draw_motion_overlay(painter, graphic, time_ms, logical or (width, height))
        elif graphic.kind == "particles":
            painter.save()
            painter.setClipRect(rect)
            colours = (QColor(graphic.color), QColor(graphic.gradient_color or graphic.color))
            size = float(graphic.particle_size)
            for x, y, alpha, colour_index, jitter in particles_at(graphic, time_ms):
                colour = QColor(colours[colour_index])
                colour.setAlphaF(max(0.0, min(1.0, alpha)))
                painter.setBrush(colour)
                radius = size * jitter / 2
                painter.drawEllipse(QRectF(x - radius, y - radius, radius * 2, radius * 2))
            painter.restore()
        elif graphic.kind in ("rectangle", "ellipse", "path"):
            painter.setBrush(fill_brush(graphic, rect) if graphic.fill_enabled else Qt.BrushStyle.NoBrush)
            if graphic.stroke_width:
                painter.setPen(QPen(QColor(graphic.stroke_color), graphic.stroke_width, Qt.PenStyle.SolidLine,
                                    Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            if graphic.kind == "ellipse":
                painter.drawEllipse(rect)
            elif graphic.kind == "path":
                def point(node, offset=0):
                    return graphic.x+node[offset]*graphic.width, graphic.y+node[offset+1]*graphic.height
                nodes = path_nodes_at(graphic, time_ms)
                path = QPainterPath()
                path.moveTo(*point(nodes[0]))
                pairs = list(zip(nodes, nodes[1:]))
                if graphic.path_closed:
                    pairs.append((nodes[-1], nodes[0]))
                for previous, current in pairs:
                    path.cubicTo(*point(previous, 4), *point(current, 2), *point(current))
                if graphic.path_closed:
                    path.closeSubpath()
                painter.drawPath(path)
            else:
                painter.drawRect(rect)
        elif graphic.kind == "text":
            if getattr(graphic, "shadow_color", "") and float(getattr(graphic, "shadow_opacity", 0)) > 0:
                _draw_shadow(painter, graphic, rect, (width, height))
            if (float(getattr(graphic, "emphasis_glow", 0) or 0) > 0 and getattr(graphic, "emphasis_color", "")
                    and emphasis_ranges(graphic, graphic.text)):
                _draw_key_word_glow(painter, graphic, rect, (width, height))
            _draw_text(painter, graphic, rect)
        else:
            raise ValueError("Unsupported editable graphic type.")
    finally:
        painter.end()
    return image
