"""Giving captions a new look without breaking them (captions.restyle and captions.apply_style).

A caption's look is everything but its words, their spoken times and its key-word marks. Copying one caption's
look to another must keep what belongs to the other caption (the owner, 18 Nov 2026: "sometimes they do not work
properly"):

- its script's font: an Urdu caption keeps a Nastaliq when the look comes from an English caption (before, the
  Urdu words fell back to Segoe UI's Naskh letters), and an English caption does not take a Nastaliq font from an
  Urdu one;
- its own place when it was moved on its own (a line moved up off the speaker's face by Auto Edit or by hand):
  only the captions that sit at the track's usual height follow the new place.

``restyled(model, own, keep_y=...)`` gives the new Graphic; ``moved_alone(graphics, height)`` finds the captions
that were placed on their own. project.Editor.restyle_captions and caption_styles.apply_caption_style use both.
"""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
import re

import fonts

# Fonts that draw Urdu or Arabic letters as such (graphics_renderer.ARABIC_SCRIPT_FAMILIES has the same set).
ARABIC_SCRIPT_FAMILIES = frozenset({fonts.URDU_FONT, fonts.NASTALIQ_FONT, fonts.ARABIC_FONT, fonts.NASKH_FONT,
                                    fonts.QURAN_FONT})
_ARABIC_LETTER = re.compile("[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]")
# Fonts that cannot draw Urdu as Urdu: the stock font (Segoe UI's Urdu is Naskh) and Cutroom's Latin fonts. A look
# in one of them never reaches an Urdu caption's font. Any other font was chosen by the owner or his Brand Kit and
# wins (fonts.default_family's rule); the renderer still draws Urdu words in Nastaliq when it has no Arabic letters.
LATIN_ONLY = frozenset({fonts.STOCK_FAMILY, fonts.ENGLISH_FONT, "Anton", "Mr Dafoe", "Krona One",
                        fonts.SERIF_ACCENT_FONT})
MOVED_SHARE = 0.02   # A caption more than this share of the frame's height off its track's usual height was moved.


def script_family(model_family: str, text: str, own_family: str) -> str:
    """The font a caption with ``text`` takes from a look whose font is ``model_family`` (its own was
    ``own_family``): the look's font when it can draw the caption's letters as they should be; otherwise the
    caption keeps its own font, or gets Noto Nastaliq Urdu (Urdu) / the stock font (English)."""
    urdu = fonts.is_urdu(text)
    arabic_script = bool(_ARABIC_LETTER.search(str(text or "")))
    if urdu and model_family in LATIN_ONLY:
        return own_family if own_family in (fonts.URDU_FONT, fonts.NASTALIQ_FONT) else fonts.URDU_FONT
    if not arabic_script and model_family in ARABIC_SCRIPT_FAMILIES:
        return own_family if own_family not in ARABIC_SCRIPT_FAMILIES else fonts.STOCK_FAMILY
    return model_family


def keeps_urdu_font(graphic) -> bool:
    """Whether a caption's font is its script's own: Urdu words in a Nastaliq (a restyle keeps it)."""
    return graphic.font_family in (fonts.URDU_FONT, fonts.NASTALIQ_FONT) and fonts.is_urdu(graphic.text)


def restyled(model, own, *, keep_y: bool = False):
    """``model``'s look with ``own``'s words, word times and key-word marks (their colour is the look's when it has
    one), in a font that draws its script (script_family); ``keep_y``: it stays at its own height."""
    graphic = deepcopy(model)
    graphic.text = own.text
    graphic.word_times = deepcopy(getattr(own, "word_times", []))  # Word timings belong to each caption's words.
    graphic.emphasis_words = list(own.emphasis_words)
    if not graphic.emphasis_color:
        graphic.emphasis_color = own.emphasis_color
    graphic.font_family = script_family(model.font_family, own.text, own.font_family)
    if keep_y:
        graphic.y = float(own.y)
    return graphic


def usual_y(graphics) -> float | None:
    """The height most of these captions sit at (None for none)."""
    counts = Counter(round(float(graphic.y), 1) for graphic in graphics)
    return counts.most_common(1)[0][0] if counts else None


def moved_alone(graphics, height: float) -> list[bool]:
    """For each caption graphic: True when it sits away from the usual height of the others (it was placed on its
    own, off a face). A track whose captions all sit at different heights has no usual height: none counts."""
    usual = usual_y(graphics)
    counts = Counter(round(float(graphic.y), 1) for graphic in graphics)
    if usual is None or counts[usual] < 2:
        return [False] * len(graphics)
    limit = MOVED_SHARE * float(height)
    return [abs(float(graphic.y) - usual) > limit for graphic in graphics]


__all__ = ["ARABIC_SCRIPT_FAMILIES", "LATIN_ONLY", "MOVED_SHARE", "keeps_urdu_font", "moved_alone", "restyled",
           "script_family", "usual_y"]
