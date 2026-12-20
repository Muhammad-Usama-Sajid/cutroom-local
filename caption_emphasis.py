"""Automatic key-word emphasis in word-by-word captions (Phase E rank 9; research report 01 R2: the Submagic /
Captions / Descript "Animate Text" look, right-to-left safe).

The command captions.emphasise (Editor.emphasise_captions, attached by attach()) picks the 1-2 key words of each
caption (pick_words) and stores them in the caption's own word data: Graphic.emphasis_words (the words as written)
and Graphic.emphasis_color (the Brand Kit's accent, or DEFAULT_COLOR). ONE undo. ``count=0`` takes the marks away.

How a word is chosen, by fixed rules (no model):
- never: stop words (English and Urdu lists below), words of one or two letters, names of Allah and the honorifics
  (the glossary's never_emphasise entries; the owner's question 23 default: "never Quran text or names of Allah"),
  Arabic quotations (caption_translate.arabic_spans), and any caption that is not on a Captions track (the Quran
  Verses and Quran Translation tracks never are) or that is over a protected part of its recording (recitation);
- best first: numbers (5), names - a capital letter inside an English sentence (4), the glossary's Islamic terms
  (3), topic words - a word found in two or more of the captions (2 and a little more for each caption it is in),
  then the longest words (a small share of the length). A caption of up to four words gets one word, others two.

What the renderer must read (the integrator's part: graphics_renderer / media_engine): for a text graphic,
``emphasised_indices(graphic)`` gives the positions in ``graphic.text.split()`` - the same words Graphic.word_times
times - to draw bold and in ``graphic.emphasis_color`` (the text colour when it is ""). The spoken-word highlight
(highlight_color) still lights the word while it is spoken. A word matches when it is the same after
caption_translate._fold (no surrounding punctuation, no harakat, small letters), so an edit that keeps the word keeps
its mark, and a word taken out loses it.
"""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
import re

DEFAULT_COLOR = "#ffd400"   # brand_kit's default "accent" colour (the kit's own accent replaces it).
# The key word's font (captions.emphasise ``font``): "" = the caption's own font, bold; "serif" = the elegant italic
# serif that 9 of the 55 training-batch Shorts use for one key word (docs/research/training-batch1, 16 Nov 2026).
FONTS = {"": "", "serif": "Instrument Serif"}   # == fonts.SERIF_ACCENT_FONT
MAX_PER_CAPTION = 2
SHORT_CAPTION = 4           # Words: a caption this short gets one emphasised word.

STOP_WORDS = {
    "en": set("""a an and are as at be been but by can could did do does for from had has have he her here him his
        how i if in into is it its just let me more most my no not now of on one or our out over she so some than
        that the their them then there these they this those to too up us very was we were what when where which
        who whom why will with would you your yours also about after again all am any because before being both
        each few further get got going gonna into itself let's like may might must nor off once only other own same
        should such through under until upon while yes yet will shall said say says""".split()),
    "ur": set("""ہے ہیں ہوں ہو ہوا ہوئی ہوئے ہوتا ہوتی ہوتے تھا تھی تھے تھیں گا گی گے کا کی کے کو کہ میں سے نے
        پر اور یا بھی تو ہی یہ وہ اس ان ایک جو جس جن کیا کیے کیوں کیسے کب کہاں کر کرنا کرتے کرتی کرتا کریں کرو
        رہا رہی رہے لیے لئے ساتھ تک جب اب پھر بہت بس اپنا اپنی اپنے آپ ہم تم میرا میری میرے ہمارا ہماری ہمارے
        نہیں نہ مگر لیکن کچھ سب کوئی والا والی والے جا جاتا جاتی جاتے دیا دی دیے گیا گئی گئے بات باتیں""".split()),
}
NUMBER_WORDS = {"two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "hundred", "thousand",
                "million", "first", "second", "third", "دو", "تین", "چار", "پانچ", "چھ", "سات", "آٹھ", "دس", "سو",
                "ہزار", "لاکھ", "کروڑ", "پہلا", "پہلی", "دوسرا", "دوسری"}
DIGITS = re.compile(r"[0-9٠-٩۰-۹]")


def _fold(word: str) -> str:
    from caption_translate import _fold as fold
    return fold(word)


def _letters(word: str) -> int:
    return sum(1 for ch in word if ch.isalnum())


def _glossary():
    from caption_translate import load_glossary
    try:
        return load_glossary()
    except ValueError:
        return None


def topic_counts(texts) -> Counter:
    """How many of the captions each folded word is in (topic words are in two or more)."""
    counts = Counter()
    for text in texts:
        counts.update({_fold(word) for word in str(text).split()})
    return counts


def pick_words(text: str, *, topics: Counter | None = None, glossary=None, count: int | None = None) -> list[str]:
    """The key words of one caption, as written in it (at most ``count``, else 1 for a short caption and 2), best
    first; [] when no word may be emphasised (see the module)."""
    from caption_translate import arabic_spans
    words = list(re.finditer(r"\S+", str(text)))
    if not words:
        return []
    wanted = count if count is not None else (1 if len(words) <= SHORT_CAPTION else MAX_PER_CAPTION)
    if wanted <= 0:
        return []
    quoted = arabic_spans(str(text))
    blocked = glossary.emphasis_blocked() if glossary is not None else set()
    terms = glossary.topic_words() if glossary is not None else set()
    stops = STOP_WORDS["en"] | STOP_WORDS["ur"]
    scored = []
    for position, match in enumerate(words):
        word = match.group()
        key = _fold(word)
        if not key or key in stops or key in blocked or any(low <= match.start() < high for low, high in quoted):
            continue
        number = bool(DIGITS.search(word)) or key in NUMBER_WORDS
        if not number and _letters(key) < 3:
            continue
        core = word.strip(".,;:!?\"'()[]{}«»“”‘’-–—…،؛؟۔")
        after_stop = position > 0 and words[position - 1].group()[-1:] in ".!?۔؟"
        name = core[:1].isupper() and position > 0 and not after_stop and core.isascii()
        score = 5.0 if number else 4.0 if name else 3.0 if key in terms else 0.0
        seen = (topics or {}).get(key, 0)
        if not score and seen >= 2:
            score = 2.0 + 0.2 * min(seen, 5)
        score += min(len(key), 12) / 20
        scored.append((score, position, word))
    if not scored:
        return []
    best = sorted(scored, key=lambda item: (-item[0], item[1]))
    chosen, keys = [], set()
    for score, _position, word in best:
        if score < 1.0 and chosen:
            break  # A second word only when it is a real key word, not just a long one.
        if _fold(word) in keys:
            continue
        chosen.append(word)
        keys.add(_fold(word))
        if len(chosen) >= wanted:
            break
    return chosen


def emphasised_indices(graphic) -> list[int]:
    """THE RENDERER READS THIS: the positions in graphic.text.split() of the emphasised words (empty for a graphic
    with no marks or not a text)."""
    marks = {_fold(word) for word in getattr(graphic, "emphasis_words", None) or []}
    marks.discard("")
    if not marks or getattr(graphic, "kind", "text") != "text":
        return []
    return [index for index, word in enumerate(str(graphic.text).split()) if _fold(word) in marks]


def emphasise_captions(self, clip_ids: list | None = None, count: int = 2, color: str = "", font: str = "",
                       size: float = 1.0) -> int:
    """Mark the key words of the captions (``clip_ids``, or every caption on the Captions tracks) for the
    word-by-word caption style: at most ``count`` a caption (2; 1 for a caption of up to four words; 0 takes the
    marks away), drawn in ``color`` (a #RRGGBB colour; "" = the default accent). ``font`` "serif": the key word in
    a second font, the elegant italic serif (FONTS; Urdu and Arabic words keep their Nastaliq / Naskh); "" = the
    caption's font, bold. ``size``: the key word that many times the caption's size (1 to 3). Captions over a
    protected part of their recording (recitation) and Quran verse captions are never marked. ONE undo. Returns the
    number of captions with marked words."""
    from caption_translate import _protected_at
    if type(count) is not int or not 0 <= count <= 3:
        raise ValueError("count must be a whole number from 0 to 3.")
    if not isinstance(color, str) or (color and not re.fullmatch(r"#[0-9a-fA-F]{6}", color)):
        raise ValueError("color must be empty or a #RRGGBB colour.")
    colour = color.lower() if color else DEFAULT_COLOR
    if font not in FONTS:
        raise ValueError("font is \"\" (the caption's font, bold) or \"serif\" (an elegant italic serif).")
    if type(size) not in (int, float) or not 1.0 <= size <= 3.0:
        raise ValueError("size must be from 1 to 3 times the caption's size.")
    family, scale = FONTS[font], float(size)
    glossary = _glossary()

    def change(project) -> int:
        tracks = {track.id for track in self._caption_tracks(project)}
        if clip_ids is None:
            chosen = [clip for clip in project.clips if clip.track_id in tracks and not clip.is_group]
        else:
            if not isinstance(clip_ids, list) or not clip_ids or not all(isinstance(i, str) for i in clip_ids):
                raise ValueError("Give the captions as a list of clip ids, or none for every caption.")
            chosen = []
            for clip_id in dict.fromkeys(clip_ids):
                clip = project.clip(clip_id)
                if clip.is_group or clip.track_id not in tracks:
                    raise ValueError("Choose captions: text clips on a Captions track. Quran verse captions are "
                                     "never emphasised.")
                chosen.append(clip)
        captions = []
        for clip in chosen:
            source = project.source(clip.source_id)
            if source.graphic is not None and source.graphic.kind == "text" and source.graphic.text.strip():
                captions.append((clip, source))
        if not captions:
            raise ValueError("There are no captions with words to emphasise.")
        every = [project.source(clip.source_id).graphic for clip in project.clips
                 if clip.track_id in tracks and not clip.is_group]
        topics = topic_counts(graphic.text for graphic in every if graphic is not None and graphic.kind == "text")
        marked = changed = 0
        for clip, source in captions:
            self._unlocked(project, clip.track_id, clip)
            if _protected_at(project, clip.start_ms, clip.end_ms):
                words = []
            else:
                words = pick_words(source.graphic.text, topics=topics, glossary=glossary,
                                   count=None if count == MAX_PER_CAPTION else count)
                if count == MAX_PER_CAPTION:
                    words = words[:MAX_PER_CAPTION]
            new_colour = colour if words else source.graphic.emphasis_color
            new_font = family if words else source.graphic.emphasis_font
            new_scale = scale if words else source.graphic.emphasis_scale
            if (words == source.graphic.emphasis_words and new_colour == source.graphic.emphasis_color
                    and new_font == source.graphic.emphasis_font and new_scale == source.graphic.emphasis_scale):
                marked += bool(words)
                continue
            if any(other.id != clip.id and other.source_id == source.id for other in project.clips):
                from project import new_id
                source = deepcopy(source)  # Shared source: this caption gets its own copy.
                source.id = new_id()
                project.sources.append(source)
                clip.source_id = source.id
            source.graphic.emphasis_words = list(words)
            source.graphic.emphasis_color = new_colour
            source.graphic.emphasis_font = new_font
            source.graphic.emphasis_scale = new_scale
            changed += 1
            marked += bool(words)
        if not changed:
            raise ValueError("The captions already have these key words marked, so nothing was changed."
                             if count else "No caption has marked words, so nothing was changed.")
        return marked

    return self._change(change)


METHODS = {"emphasise_captions": emphasise_captions}


def attach(editor_class) -> None:
    """Give the Editor the captions.emphasise command method."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


__all__ = ["DEFAULT_COLOR", "FONTS", "MAX_PER_CAPTION", "NUMBER_WORDS", "STOP_WORDS", "attach", "emphasise_captions",
           "emphasised_indices", "pick_words", "topic_counts"]
