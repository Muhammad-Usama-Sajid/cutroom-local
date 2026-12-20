"""Polish on a video with little or no talk: motion graphics from a small recipe (the owner's request 100 of 14
November 2026: words that fit the video and "something moving every 2 seconds").

A 4B model asked to invent the animation command by command planned an opening "Title" and a slow zoom on the
owner's family clip. Here the model only chooses - the words, in the video's title languages (R14), and which proven
layouts carry them - and Cutroom builds every command itself:

  title_band     the opening title on a dark band that springs open; its words pop in, the second language types in
                 under them, a gold line draws itself between, two small stars pop and turn
  kinetic_words  a short line on a dark band whose words pop in one by one (right to left for Urdu)
  lower_third    a short label in a gold box that slides in low on the picture, a white bar drawing under it
  closing_line   the last words, with gold lines drawing above and below them
  particles      light gold sparkles rising over the whole video
  zoom           a slow zoom on every picture clip

Each layout is ONE motion title (title.insert_motion: a composition on a track of its own) built through Cutroom's own
commands in a scratch editor - graphic.add, effect.add / effect.update, keyframe.spring, keyframe.motion_preset,
keyframe.set, effect.draw_on - so it is one step of the plan, one undo with the rest, and editable afterwards. The
layouts follow one another to fill the video; inside each, something new moves about every 2 s (BEAT_MS). They stay
in the safe area (the 5 % margins and a Short's button areas, rules_engine) and away from the faces vision found at
their times (rules_engine.head_box). Urdu is set in Gulzar (a bold Nastaliq, thickened with a stroke of its own
colour), Latin in white bold Noto Sans.

When the planning model can see (Provider.supports_images; Ollama's /api/show "vision"; Cutroom's own server when its
install has an image encoder) and the window allowed it (``frames_allowed``: always for a model on this PC, never off
the PC in Local mode, after the frames notice for a paid one), the request carries a few frames of the video
(vision.VisionStore.frames, cached), so the words describe what is seen.

Content (docs/DECISIONS.md; skills/bayan-etiquette): never Quran text or a verse, no hadith and no religious claim;
only simple greetings and duas (ALLOWED_PHRASES) may name Allah. A text that breaks this, or is in the wrong script,
is refused (check_text), asked again once, and otherwise left out.
"""

from __future__ import annotations

import logging
import contextvars
from dataclasses import dataclass, field
import json
import math
import re

import fonts
from auto_plan import Step

GOAL = "polish"
LAYOUTS = ("title_band", "kinetic_words", "lower_third", "closing_line")
LAYOUT_WORDS = {
    "title_band": "the opening title (2-5 words) on a dark band; put it first",
    "kinetic_words": "a short line (3-7 words) whose words pop in one by one",
    "lower_third": "a short label (1-3 words) low on the picture: the place, the moment or the occasion",
    "closing_line": "the last words (2-6 words) at the end; put it last",
}
LAYOUT_TITLES = {"title_band": "Opening title", "kinetic_words": "Words one by one", "lower_third": "Label",
                 "closing_line": "Closing line", "particles": "Sparkles"}
MAX_CHARS = {"title_band": 40, "kinetic_words": 60, "lower_third": 30, "closing_line": 50}
MAX_WORDS = 9               # Words of one item in one language (kinetic_type takes 36; a 4B model rambles).
SLOT_MS = 4500              # One layout for about this much of the video...
MIN_SLOT_MS = 2500          # ... never shorter (its entrance, a beat and its exit)...
MAX_SLOT_MS = 7000          # ... nor longer (a long video gets them spread over it).
MAX_ITEMS = 8
BEAT_MS = 2000              # Something new moves at least this often inside a layout.
EXIT_MS = 450
FRAMES = 4                  # Pictures the model sees.
FRAME_HEIGHT = 720          # Their height (never more than the file's own); 4 such frames are about 1 500 pieces.
FACE_STEP_MS = 1000         # The faces are looked for this often (at most FACE_POINTS times).
FACE_POINTS = 40
FACE_GRID_MS = 500          # As video_map.SAMPLE_MS: face times on the grid of the samples the Video Map files.
DEFAULT_LANGUAGES = ("ur", "en")
LANGUAGE_NAMES = {"ur": "Urdu", "en": "English", "ar": "Arabic"}
URDU_FONT, LATIN_FONT, ARABIC_FONT = fonts.NASTALIQ_FONT, fonts.ENGLISH_FONT, fonts.ARABIC_FONT
GOLD, GOLD_DEEP, GOLD_LINE = "#FFD873", "#E9A93A", "#F4C25B"
DARK, DARK_EDGE, WHITE, INK = "#140C03", "#2A1A08", "#FFFFFF", "#2B1704"
BAND_OPACITY = 0.62
SPARKLE, SPARKLE_LIGHT = "#FFE6A0", "#FFFFFF"
# The layouts' own look (gold words and lines on a dark band). A motion look (motion_look.polish_palette) replaces it
# for one build_steps call: the values are read through _p while the layouts are built.
PALETTE = {"band": DARK, "band_edge": DARK_EDGE, "band_opacity": BAND_OPACITY, "words": WHITE, "words_deep": "",
           "urdu_words": GOLD, "urdu_words_deep": GOLD_DEEP, "rule": GOLD_LINE, "rule_deep": GOLD, "star": GOLD,
           "star_deep": GOLD_DEEP, "label_box": GOLD, "label_box_deep": GOLD_DEEP, "label_ink": INK,
           "label_bar": WHITE, "sparkle": SPARKLE, "sparkle_light": SPARKLE_LIGHT, "latin_font": LATIN_FONT,
           "latin_bold": True, "latin_scale": 0.72}
_PALETTE: contextvars.ContextVar[dict] = contextvars.ContextVar("polish_palette", default=PALETTE)
ZOOM_TO = 1.06
SHRINK = (1.0, 0.85, 0.72)  # A layout covering a head in every zone is tried smaller before the least-covering place.

# The greetings and duas that may name Allah (question 168: the owner's list replaces this default). Compared without
# spaces, hyphens, apostrophes, vowel marks or case; Urdu and Arabic spellings of a letter count as one.
ALLOWED_PHRASES = (
    "bismillah", "alhamdulillah", "mashallah", "mashaallah", "subhanallah", "inshallah", "inshaallah",
    "jazakallah", "jazakallahkhair", "barakallah", "barakallahufeek", "assalamualaikum", "assalamualaykum",
    "assalamoalaikum", "eidmubarak", "ramadanmubarak", "ramzanmubarak", "jummamubarak", "jumuahmubarak",
    "mayallahblessyou", "mayallahbless", "allahblessyou",
    "بسماللہ", "الحمدللہ", "ماشاءاللہ", "ماشااللہ", "سبحاناللہ", "انشاءاللہ", "انشااللہ", "جزاکاللہ",
    "جزاکاللہخیر", "بارکاللہ", "السلامعلیکم", "عیدمبارک", "رمضانمبارک", "جمعہمبارک", "اللہبرکتدے",
    "اللہآپکوبرکتدے")
ALLOWED_WORDS = ("MashaAllah, Alhamdulillah, SubhanAllah, Bismillah, InshaAllah, JazakAllah, Assalamu alaikum, "
                 "Eid Mubarak, May Allah bless (and the same in Urdu)")
# Words of a religious claim, a verse or a hadith (outside the allowed phrases): the text is refused.
_RELIGIOUS = re.compile(
    r"\b(allah\w*|god|lord|quran\w*|qur'?an\w*|koran|surah?|ayah?|ayat|verses?|hadith\w*|prophet\w*|rasul\w*|"
    r"nabi|sunnah?|jannah?|paradise|heaven|islam(?!abad)\w*|deen|iman|imaan|sahaba\w*|sahih)\b"
    r"|\b(اللہ|قرآن\w*|آیت\w*|آیات|سورہ|سورت|حدیث\w*|نبی|رسول\w*|جنت\w*|اسلام(?! آباد)\w*|ایمان|صحابہ\w*)")
# Vowel marks and the Quran's own signs: Urdu is written without them, a verse with them.
_QURAN_MARKS = re.compile("[\u064b-\u065f\u0670\u06d6-\u06ed\u08d3-\u08ff]")
_ARABIC_SCRIPT = re.compile("[\u0600-\u06ff\u0750-\u077f\ufb50-\ufdff\ufe70-\ufeff]")
_LATIN = re.compile("[A-Za-z]")
_SAME_LETTER = str.maketrans({"ي": "ی", "ى": "ی", "ك": "ک", "ه": "ہ", "ة": "ہ", "ۃ": "ہ", "أ": "ا", "إ": "ا",
                              "ٱ": "ا", "ۓ": "ے", "ـ": ""})
SYSTEM = ("You write the words for the motion graphics of a short video that has no talk. Cutroom builds the "
          "animation, the timing and the places itself: you only choose the layouts and write their words. Look at "
          "the pictures when they are given. Answer with one JSON object that follows the schema.")


# ----------------------------------------------------------------------------- when the recipe is used
def picture_clips(project) -> list:
    """The clips that show a picture from a file (a video or still on a Video track), in timeline order."""
    tracks = {track.id: track for track in getattr(project, "tracks", ())}
    found = []
    for clip in getattr(project, "clips", ()):
        track = tracks.get(clip.track_id)
        if getattr(clip, "is_group", False) or track is None or track.kind != "Video":
            continue
        try:
            source = project.source(clip.source_id)
        except (KeyError, ValueError):
            continue
        if source.media_type in ("Video", "Image") and source.has_video:
            found.append(clip)
    return sorted(found, key=lambda clip: (clip.start_ms, clip.id))


def word_share(project) -> float:
    """The share (0-1) of the timeline covered by transcript words of its clips (0.0 without words)."""
    duration = int(getattr(project, "duration_ms", 0) or 0)
    if duration <= 0:
        return 0.0
    spans = []
    for clip in project.clips:
        try:
            source = project.source(clip.source_id)
        except (KeyError, ValueError):
            continue
        speed = abs(float(getattr(clip, "speed", 1.0) or 1.0))
        used = clip.duration_ms * speed
        # The words with their times; a transcript of cues only (no word times) counts by its cues.
        for item in getattr(source, "transcript_words", None) or getattr(source, "transcript", None) or ():
            if len(item) < 2:
                continue
            start, end = max(0.0, item[0] - clip.in_ms), min(used, item[1] - clip.in_ms)
            if end > start:
                spans.append((clip.start_ms + start / speed, clip.start_ms + end / speed))
    total, reach = 0.0, None
    for start, end in sorted(spans):
        if reach is None or start > reach:
            total, reach = total + end - start, end
        elif end > reach:
            total, reach = total + end - reach, end
    return min(1.0, total / duration)


LITTLE_TALK = 0.30  # As Complete Edit's TALK_MIN_SHARE: words under this share of the video are little talk.


def applies(goal: str, project) -> bool:
    """Whether Polish uses the recipe: the goal is Polish, a picture is on the timeline and the words of a transcript
    cover under LITTLE_TALK of it (none at all: a video with no talk). Anything unreadable: no."""
    try:
        return goal == GOAL and bool(picture_clips(project)) and word_share(project) < LITTLE_TALK
    except (TypeError, AttributeError, ValueError):
        return False


def languages_of(codes) -> list[str]:
    """The video's title languages (R14: ai_budget's ledger, the first is the main one) Cutroom writes in: at most
    two of Urdu, English and Arabic; Urdu and English when none is given."""
    chosen = [code for code in dict.fromkeys(codes or ()) if code in LANGUAGE_NAMES][:2]
    return chosen or list(DEFAULT_LANGUAGES)


def item_count(duration_ms: int) -> int:
    """How many layouts the video holds: one for about every SLOT_MS, from 1 to MAX_ITEMS."""
    return max(1, min(MAX_ITEMS, round(max(0, int(duration_ms)) / SLOT_MS)))


# ----------------------------------------------------------------------------- what the model sees and answers
def can_see(provider) -> bool:
    """Whether the planning model can look at pictures. Ollama is asked once what the model can do (/api/show, kept),
    so its answer - not the model's name - decides."""
    try:
        if getattr(provider, "id", "") == "ollama":
            from ai_providers import ollama_facts
            ollama_facts(provider.endpoint, provider.model)
        return getattr(provider, "supports_images", False) is True
    except Exception as quiet_error:  # noqa: BLE001 - a model that cannot be asked plans without pictures
        logging.getLogger("cutroom").info('The model could not be asked whether it sees pictures: %s', quiet_error)
        return False


def _clock(ms) -> str:
    seconds = max(0, round(int(ms) / 1000))
    return f"{seconds // 60}:{seconds % 60:02d}"


def _picture_at(project, at_ms: int):
    """(media path, source ms) of the top picture clip at a timeline time, or None."""
    order = {track.id: index for index, track in enumerate(project.tracks)}
    shown = [clip for clip in picture_clips(project) if clip.start_ms <= at_ms < clip.end_ms]
    if not shown:
        return None
    clip = max(shown, key=lambda item: order.get(item.track_id, 0))
    speed = abs(float(getattr(clip, "speed", 1.0) or 1.0))
    return project.source(clip.source_id).path, int(clip.in_ms + (at_ms - clip.start_ms) * speed)


def frame_times(project, count: int = FRAMES) -> list[int]:
    """Timeline times spread over the video (the middles of ``count`` equal parts) that show a picture."""
    duration = int(project.duration_ms)
    times = [round(duration * (index + 0.5) / count) for index in range(count)] if duration > 0 else []
    return [at for at in times if _picture_at(project, at) is not None]


def sample_frames(project, store, cancel=None, count: int = FRAMES, *, height: int = FRAME_HEIGHT,
                  snap_ms: int = 0) -> list[tuple[int, object]]:
    """[(timeline ms, JPEG path)] of a few frames spread over the video, through the vision store's frame cache (one
    FFmpeg call per file; ``height`` high at most). ``snap_ms``: source times moved to this grid, so the samples
    the Video Map's one decode filed (video_map.SAMPLE_MS, 360 px) are read instead of seeking the file again."""
    found = []
    for at in frame_times(project, count):
        path, source_ms = _picture_at(project, at)
        if snap_ms > 0:
            source_ms = int(round(source_ms / snap_ms) * snap_ms)
        frame = store.frames(path, [source_ms], height=height, cancel=cancel)[0]
        found.append((at, frame))
    return found


# The whole video before the design (the owner, 20 Nov 2026, decision 83: Claude saw 4 frames of a 60 s Short).
SHEET_EVERY_MS = 2500        # A frame this often ...
SHEET_SHOT_MS = 1200         # ... and one inside every shot of at least this length that has none yet.
SHEET_PER_IMAGE = 16         # Tiles of one contact sheet (two rows of 8 upright frames, four rows of 4 wide ones).
SHEET_IMAGES = 2             # Contact sheets at most (tokens matter: two pictures, not thirty).


def whole_video_times(duration_ms: int, shots=(), *, every_ms: int = SHEET_EVERY_MS,
                      limit: int = SHEET_PER_IMAGE * SHEET_IMAGES) -> list[int]:
    """Timeline times that show the whole video: one every ``every_ms`` (the first at half of it) and the middle of
    each shot ((start, end) timeline ms) longer than SHEET_SHOT_MS with no time in it yet, in order; when there are
    more than ``limit``, ``limit`` of them spread evenly (the first and the last kept)."""
    duration = int(duration_ms or 0)
    if duration <= 0:
        return []
    times = set(range(min(every_ms // 2, duration // 2), duration, max(250, int(every_ms))))
    for start, end in shots or ():
        start, end = max(0, int(start)), min(duration, int(end))
        if end - start >= SHEET_SHOT_MS and not any(start <= at < end for at in times):
            times.add((start + end) // 2)
    ordered = sorted(times)
    if len(ordered) <= limit:
        return ordered
    if limit <= 1:
        return ordered[:max(0, limit)]
    return sorted({ordered[round(index * (len(ordered) - 1) / (limit - 1))] for index in range(limit)})


def whole_video_frames(project, store, cancel=None, *, shots=(), height: int = 360, snap_ms: int = 0,
                       every_ms: int = SHEET_EVERY_MS) -> list[tuple[int, object]]:
    """[(timeline ms, JPEG path)] at whole_video_times that show a picture, through the vision store's frame cache
    (``snap_ms``: on the Video Map's sample grid, so its one decode's samples are read, no new seek)."""
    wanted = []
    for at in whole_video_times(int(project.duration_ms), shots, every_ms=every_ms):
        shown = _picture_at(project, at)
        if shown is None:
            continue
        path, source_ms = shown
        if snap_ms > 0:
            source_ms = int(round(source_ms / snap_ms) * snap_ms)
        wanted.append((at, path, source_ms))
    by_file: dict = {}
    for at, path, source_ms in wanted:  # One batch of frames per file.
        by_file.setdefault(path, []).append((at, source_ms))
    found = []
    for path, items in by_file.items():
        frames = store.frames(path, [source_ms for _at, source_ms in items], height=height, cancel=cancel)
        found.extend((at, frame) for (at, _source_ms), frame in zip(items, frames))
    return sorted(found, key=lambda item: item[0])


def contact_sheets(frames, folder, *, upright: bool, per_sheet: int = SHEET_PER_IMAGE) -> list:
    """One to SHEET_IMAGES contact sheets (vision.contact_sheet: numbered tiles with their time) of ``frames``
    [(ms, path)] in ``folder``: 8 upright tiles of 192 px a row, or 4 wide ones of 384 px (1536 px wide)."""
    import vision
    from pathlib import Path
    frames = list(frames)
    columns, width = (8, 192) if upright else (4, 384)
    sheets = []
    for number, first in enumerate(range(0, len(frames), per_sheet), 1):
        part = frames[first:first + per_sheet]
        sheets.append(vision.contact_sheet(part, Path(folder) / f"whole_video_{number}.jpg", columns=columns,
                                           tile_width=width))
    return sheets


def face_map(project, store, cancel=None) -> dict[int, list]:
    """{timeline ms: [face boxes on the canvas]} every FACE_STEP_MS (at most FACE_POINTS times), from vision's face
    map; {} when this PC has no face model (store.available) or no store."""
    if store is None or not callable(getattr(store, "available", None)) or not store.available():
        return {}
    import vision
    duration = int(project.duration_ms)
    step = max(FACE_STEP_MS, math.ceil(duration / FACE_POINTS)) if duration > 0 else FACE_STEP_MS
    # On the Video Map's sample grid (FACE_GRID_MS): the faces are then found on the samples its one decode filed.
    step = math.ceil(step / FACE_GRID_MS) * FACE_GRID_MS
    first = max(FACE_GRID_MS, (step // 2) // FACE_GRID_MS * FACE_GRID_MS)
    times = list(range(first, duration, step))
    wanted: dict = {}
    for at in times:  # The frames of each file are read in batches first (vision.BATCH a call), then looked up.
        shown = _picture_at(project, at)
        if shown is not None:
            wanted.setdefault(shown[0], []).append(shown[1])
    for path, source_times in wanted.items():
        store.faces(path, source_times, cancel)
    return {at: list(vision.face_boxes(project, store, at, cancel)) for at in times}


def answer_schema(languages, *, short_text: bool = False) -> dict:
    """The model's answer: what it sees, the items (a layout and its words in every title language), sparkles, zoom
    and a summary - in the order a model writes them. ``short_text`` caps the texts (a model on this PC)."""
    def text(limit):
        return {"type": "string", "maxLength": limit} if short_text else {"type": "string"}
    item = {"type": "object", "additionalProperties": False, "required": ["layout", *languages],
            "properties": {"layout": {"type": "string", "enum": list(LAYOUTS)},
                           **{code: text(80) for code in languages}}}
    return {"type": "object", "additionalProperties": False,
            "required": ["seen", "items", "particles", "zoom", "summary"],
            "properties": {"seen": text(300), "items": {"type": "array", "items": item},
                           "particles": {"type": "boolean"}, "zoom": {"type": "boolean"}, "summary": text(300)}}


GOAL_LINE = ("Goal: Polish. This video has no talk and no transcript: that is fine. Make it look finished with "
             "motion graphics, from the pictures alone.")


def request_text(project, languages, count: int, *, pictures=(), why_not: str = "", extra: str = "") -> str:
    """The request: the goal, what to look at, the layouts, the languages, the content rules and the video."""
    names = " and ".join(f"{LANGUAGE_NAMES[code]} (\"{code}\"" + (", in Urdu script)" if code == "ur" else
                                                                  ", in Arabic script)" if code == "ar" else ")")
                         for code in languages)
    seconds = round(project.duration_ms / 1000, 1)
    shape = "vertical" if project.height > project.width else "landscape"
    clips = ", ".join(dict.fromkeys(project.source(clip.source_id).name for clip in picture_clips(project)))
    lines = [GOAL_LINE]
    if pictures:
        times = ", ".join(_clock(at) for at, _path in pictures)
        lines.append(f"The {len(pictures)} pictures are frames of this video in time order (at {times}).")
        lines.append("First, in \"seen\", say in one short sentence what the pictures show: the people, the place, "
                     "what they do. Never guess who anyone is.")
    else:
        lines.append("You cannot see the pictures" + (f" ({why_not.rstrip('.')})" if why_not else "")
                     + ": write warm, simple words that fit the video's name; in \"seen\" write \"not seen\".")
    lines.append(f"Then choose 1 to {count} items in the order they appear (Cutroom times them to fill the "
                 f"{seconds} s and places them away from faces):")
    lines += [f"- {layout}: {words}" for layout, words in LAYOUT_WORDS.items()]
    lines.append(f"Write every item in {names}, with the same meaning in each: natural, warm and simple words about "
                 "what is seen - never a word-for-word translation.")
    lines.append("Never write Quran text, a verse, a hadith or a religious claim. Only these may name Allah: "
                 f"{ALLOWED_WORDS}. Never name a person.")
    lines.append("\"particles\": true for light gold sparkles over the whole video (warm, happy moments). \"zoom\": "
                 "true for a slow zoom on the pictures. \"summary\": one sentence about what you made.")
    lines.append(f"Video: \"{project.name}\", {seconds} s, {project.width} x {project.height} ({shape})"
                 + (f"; clips: {clips}." if clips else "."))
    if extra.strip():
        lines += ["", extra.strip()]
    return "\n".join(lines)


# ----------------------------------------------------------------------------- the words
def _plain(text: str) -> str:
    """Text for comparing: no vowel marks, one spelling per letter, lower case, single spaces."""
    text = _QURAN_MARKS.sub("", str(text)).translate(_SAME_LETTER).casefold()
    return " ".join(re.sub(r"[^\w\s]", " ", text).split())


_ALLOWED = sorted({_plain(phrase).replace(" ", "") for phrase in ALLOWED_PHRASES}, key=len, reverse=True)
_ALLOWED_RE = re.compile("|".join("[\\s'\\-]*".join(map(re.escape, phrase)) for phrase in _ALLOWED))


def check_text(text: str, language: str, *, project=None, data_dir=None) -> str:
    """Why ``text`` cannot be shown as words in ``language`` ("" when it can): Quran text (vowel marks or Quran
    signs), a religious claim (a religious word outside ALLOWED_PHRASES), Arabic other than an allowed phrase, the
    wrong script for the language, too many words, an Urdu word Cutroom does not know (urdu_words.why_unknown: the
    word lists, the video's own words, the owner's list; question 183: never corrected by itself)."""
    text = " ".join(str(text or "").split())
    if not text:
        return "it is empty"
    if _QURAN_MARKS.search(text):
        return "it looks like Quran text (vowel marks): never write a verse"
    plain = _plain(text)
    rest = _ALLOWED_RE.sub(" ", plain)
    if _RELIGIOUS.search(rest):
        return f"it makes a religious claim: only {ALLOWED_WORDS} may name Allah"
    if language == "ar" and rest.strip():
        return "Arabic words are only the greetings and duas allowed"
    if language in ("ur", "ar") and not _ARABIC_SCRIPT.search(text):
        return f"{LANGUAGE_NAMES[language]} words must be in {LANGUAGE_NAMES[language]} script"
    if language not in ("ur", "ar") and (_ARABIC_SCRIPT.search(text) or not _LATIN.search(text)):
        return f"{LANGUAGE_NAMES.get(language, language)} words must be in Latin letters"
    if len(text.split()) > MAX_WORDS:
        return f"it has more than {MAX_WORDS} words"
    if language == "ur":
        try:
            import urdu_words
        except ImportError:  # The word lists are helper CRAFT's; without them only the rules above apply.
            return ""
        return urdu_words.why_unknown(text, project=project, extra=ALLOWED_PHRASES, data_dir=data_dir)
    return ""


@dataclass
class Item:
    layout: str
    texts: dict           # {language code: words}; the first title language is always there.


@dataclass
class Recipe:
    items: list = field(default_factory=list)
    particles: bool = False
    zoom: bool = False
    languages: list = field(default_factory=lambda: list(DEFAULT_LANGUAGES))
    summary: str = ""
    seen: str = ""


def read_answer(answer, languages, count: int) -> tuple[Recipe, list[str]]:
    """(the recipe, the problems) from the model's answer. An item keeps the texts that pass check_text (cut to
    MAX_CHARS); an item whose main-language text fails is left out. At most one title_band (moved first) and one
    closing_line (moved last); a second one becomes kinetic_words; at most ``count`` items."""
    languages = list(languages)
    if not isinstance(answer, dict):
        return Recipe(languages=languages), ["the answer is not a JSON object"]
    problems, items = [], []
    for number, raw in enumerate(answer.get("items") or [], 1):
        if not isinstance(raw, dict):
            continue
        layout = str(raw.get("layout", ""))
        if layout not in LAYOUTS:
            problems.append(f"item {number}: '{layout}' is not one of the layouts")
            continue
        texts = {}
        for code in languages:
            words = " ".join(str(raw.get(code) or "").split())[:MAX_CHARS[layout]].strip()
            why = check_text(words, code)
            if why:
                if words or code == languages[0]:
                    problems.append(f"item {number} ({layout}), {LANGUAGE_NAMES[code]} \"{words}\": {why}")
                continue
            texts[code] = words
        if languages[0] in texts:
            items.append(Item(layout, texts))
    titles = [item for item in items if item.layout == "title_band"]
    closings = [item for item in items if item.layout == "closing_line"]
    for extra in titles[1:] + closings[:-1]:
        extra.layout = "kinetic_words"
    middle = [item for item in items if item.layout in ("kinetic_words", "lower_third")]
    ordered = titles[:1] + middle + closings[-1:]
    if len(ordered) > count:
        ordered = ordered[:count - 1] + ordered[-1:] if closings else ordered[:count]
    return Recipe(ordered, answer.get("particles") is True, answer.get("zoom") is True, languages,
                  " ".join(str(answer.get("summary") or "").split())[:300],
                  " ".join(str(answer.get("seen") or "").split())[:300]), problems


def retry_text(request: str, answer, problems) -> str:
    """The request again with the model's previous answer and the words Cutroom could not use."""
    return (f"{request}\n\nYour previous answer:\n{json.dumps(answer, ensure_ascii=False)}\n\nCutroom could not use "
            "these words:\n" + "\n".join(f"- {problem}" for problem in problems) + "\nReturn the whole answer again.")


# ----------------------------------------------------------------------------- time and place
def _frame_ms(project) -> float:
    try:
        return 1000.0 / float(project.frame_rate)
    except (TypeError, ValueError, ZeroDivisionError):
        return 1000.0 / 30


def schedule(duration_ms: int, count: int, frame_ms: float = 1000 / 30) -> list[tuple[int, int]]:
    """[(start, end)] of ``count`` layouts in order: one after another over the whole video when that gives each
    MIN_SLOT_MS to MAX_SLOT_MS (fewer layouts fit a short video: the list is shorter); on a longer video the first
    starts at 0, the last ends at the end and the others sit in the middles of equal parts. On the frame grid."""
    duration = int(duration_ms)
    count = min(int(count), duration // MIN_SLOT_MS)
    if count <= 0:
        return []

    def grid(value):
        return int(round(round(value / frame_ms) * frame_ms))
    part = duration / count
    if part <= MAX_SLOT_MS:
        edges = [grid(part * index) for index in range(count)] + [duration]
        return [(edges[index], edges[index + 1]) for index in range(count)]
    slots = []
    for index in range(count):
        if index == 0:
            start = 0
        elif index == count - 1:
            start = duration - MAX_SLOT_MS
        else:
            start = part * (index + 0.5) - MAX_SLOT_MS / 2
        slots.append((grid(start), min(duration, grid(start + MAX_SLOT_MS))))
    return slots


def _vertical(project) -> bool:
    return project.height > project.width


# Where a taught style puts its words (edit_compile sets it for one build from the playbook's placement:
# style_teacher's text_zone / text_side / text_size): {"zone": "top" | "middle" | "bottom", "side": "left" |
# "centre" | "right", "scale": a font size factor}; {} keeps the layouts' own places and sizes.
TEXT_PLACE: contextvars.ContextVar[dict] = contextvars.ContextVar("polish_text_place", default={})


def _zones(project, layout: str) -> list[float]:
    """The centres (fractions of the height) a layout's block may sit at, preferred first (a taught style's zone
    first when TEXT_PLACE names one)."""
    if _vertical(project):
        top, upper, lower = 0.17, 0.36, 0.62
    else:
        top, upper, lower = 0.2, 0.5, 0.76
    zones = {"title_band": [top, upper, lower], "kinetic_words": [upper, top, lower],
             "lower_third": [lower, upper, top], "closing_line": [top, upper, lower]}[layout]
    wanted = {"top": top, "middle": upper, "bottom": lower}.get(TEXT_PLACE.get().get("zone", ""))
    return [wanted, *[zone for zone in zones if zone != wanted]] if wanted is not None else zones


# A platform's safe area for one build (edit_compile sets it from brain_knowledge's platforms): the shares of the
# frame kept clear at each side {"top", "bottom", "left", "right"}; the layouts' own margins stay the least.
SAFE: contextvars.ContextVar[dict] = contextvars.ContextVar("polish_safe", default={})


def _limits(project) -> tuple[float, float]:
    """(top, bottom) a block stays between: the 6 % margin, and above a Short's button area (its bottom fifth) -
    or the platform's own safe area (SAFE) where that is larger."""
    height = float(project.height)
    safe = SAFE.get()
    top = max(0.06, float(safe.get("top", 0.0)))
    bottom = min(0.78 if _vertical(project) else 0.94, 1.0 - float(safe.get("bottom", 0.0)))
    return top * height, bottom * height


def _x_range(project, top: float, bottom: float) -> tuple[float, float]:
    """(left, right) a block stays between: 6 % margins; on a Short, below 30 % of the height, clear of the right
    edge's buttons (the right 12 %); the platform's safe area (SAFE) where that is larger."""
    width = float(project.width)
    safe = SAFE.get()
    if _vertical(project) and bottom > 0.30 * project.height:
        left, right = 0.07, 0.86
    else:
        left, right = 0.06, 0.94
    left = max(left, float(safe.get("left", 0.0)))
    if bottom > 0.30 * project.height or not _vertical(project):
        right = min(right, 1.0 - float(safe.get("right", 0.0)))
    return left * width, right * width


def _overlap(box, other) -> float:
    width = min(box[0] + box[2], other[0] + other[2]) - max(box[0], other[0])
    height = min(box[1] + box[3], other[1] + other[3]) - max(box[1], other[1])
    return width * height if width > 0 and height > 0 else 0.0


def _heads(faces: dict, start: int, end: int) -> list:
    import rules_engine
    return [rules_engine.head_box(box) for at, boxes in (faces or {}).items() if start <= at < end for box in boxes]


# ----------------------------------------------------------------------------- the look of the words
def _p(key: str):
    """A value of the look the layouts are built in (PALETTE, or a motion look's for this build_steps call)."""
    return _PALETTE.get()[key]


def _bold(family: str) -> bool:
    return family == _p("latin_font") and bool(_p("latin_bold"))


def _family(language: str, text: str) -> str:
    if language == "ur" or (language != "ar" and _ARABIC_SCRIPT.search(text)):
        return URDU_FONT
    return ARABIC_FONT if language == "ar" else _p("latin_font")


def _rtl(text: str) -> bool:
    import kinetic_type
    return kinetic_type.is_rtl(text)


def _measure(text: str, family: str, size: float) -> float:
    import kinetic_type
    return kinetic_type.measure(text, family, size, _bold(family))


def _line_height(family: str, size: float) -> float:
    import kinetic_type
    return kinetic_type.line_height(family, size, _bold(family))


def _stroke(family: str, size: float) -> float:
    """Nastaliq is thickened by a stroke of its own colour (the owner: a thin Nastaliq could not be read)."""
    return round(max(2.0, size / 40), 1) if family in (URDU_FONT, ARABIC_FONT) else 0.0


@dataclass
class Line:
    text: str
    family: str
    size: float
    width: float
    height: float


def _lines(text: str, family: str, size: float, max_width: float) -> list[Line]:
    """The text broken into lines no wider than ``max_width`` (the size shrinks, to 60 % at most, before a line
    breaks); a line's words keep their order, so a right-to-left line reads right to left."""
    words = text.split()
    whole = _measure(text, family, size) + size * 0.4
    if whole > max_width:
        size = max(size * 0.6, size * max_width / whole)
    widest = max(_measure(word, family, size) for word in words) + size * 0.4
    if widest > max_width:  # One long word: smaller still, so it fits on its own line.
        size *= max_width / widest
    lines, current = [], []
    for word in words:
        trial = " ".join(current + [word])
        if current and _measure(trial, family, size) + size * 0.4 > max_width:
            lines.append(" ".join(current))
            current = [word]
        else:
            current.append(word)
    lines.append(" ".join(current))
    height = _line_height(family, size)
    return [Line(line, family, size, _measure(line, family, size) + size * 0.4 + 2 * _stroke(family, size),
                 height) for line in lines]


def _sizes(project, layout: str, scale: float = 1.0) -> dict:
    """Font sizes in pixels for the main and the second language, by the frame's smaller side (times ``scale``)."""
    unit = float(min(project.width, project.height)) * scale * float(TEXT_PLACE.get().get("scale", 1.0) or 1.0)
    main = {"title_band": 0.09, "kinetic_words": 0.08, "lower_third": 0.058, "closing_line": 0.085}[layout]
    second = {"title_band": 0.046, "kinetic_words": 0.042, "lower_third": 0.038, "closing_line": 0.044}[layout]
    return {"main": unit * main, "second": unit * second, "unit": unit}


def _scaled(family: str, size: float) -> float:
    """Latin text a little smaller than Nastaliq at the same frame (Nastaliq's letters are small for its size)."""
    return size * (_p("latin_scale") if family == _p("latin_font") else 1.0)


def _text(words: str, family: str, size: float, box, color: str, *, gradient: str = "", reveal: float = 0.0) -> dict:
    x, y, w, h = box
    stroke = _stroke(family, size)
    return {"kind": "text", "text": words, "x": round(x, 1), "y": round(y, 1), "width": round(w, 1),
            "height": round(h, 1), "color": color, "font_family": family, "font_size": round(size, 1),
            "bold": _bold(family), "alignment": "center", "gradient_color": gradient, "gradient_angle": 90.0,
            "stroke_width": stroke, "stroke_color": color if stroke else "#000000", "reveal_cps": reveal}


def _rounded(box, radius: float, color: str, gradient: str = "") -> dict:
    """A closed path: a rounded rectangle (nodes [x, y, in_x, in_y, out_x, out_y] as fractions of its box)."""
    x, y, w, h = box
    r = max(1.0, min(radius, w / 2, h / 2))
    k = 0.5523 * r
    points = []

    def node(px, py, ix, iy, ox, oy):
        points.append([round(value, 5) for value in (px / w, py / h, ix / w, iy / h, ox / w, oy / h)])
    node(r, 0, r - k, 0, r, 0)
    node(w - r, 0, w - r, 0, w - r + k, 0)
    node(w, r, w, r - k, w, r)
    node(w, h - r, w, h - r, w, h - r + k)
    node(w - r, h, w - r + k, h, w - r, h)
    node(r, h, r, h, r - k, h)
    node(0, h - r, 0, h - r + k, 0, h - r)
    node(0, r, 0, r, 0, r - k)
    return {"kind": "path", "text": "", "x": round(x, 1), "y": round(y, 1), "width": round(w, 1),
            "height": round(h, 1), "color": color, "gradient_color": gradient, "gradient_angle": 90.0,
            "path_points": points, "path_closed": True}


def _star(cx: float, cy: float, radius: float, color: str, points: int = 4, inner: float = 0.38, *,
          gradient: str = "") -> dict:
    nodes = []
    for index in range(points * 2):
        angle = -math.pi / 2 + index * math.pi / points
        reach = 1.0 if index % 2 == 0 else inner
        px, py = 0.5 + 0.5 * reach * math.cos(angle), 0.5 + 0.5 * reach * math.sin(angle)
        nodes.append([round(px, 5), round(py, 5)] * 3)
    return {"kind": "path", "text": "", "x": round(cx - radius, 1), "y": round(cy - radius, 1),
            "width": round(2 * radius, 1), "height": round(2 * radius, 1), "color": color,
            "gradient_color": gradient, "gradient_angle": 90.0, "path_points": nodes,
            "path_closed": True}


def _rect(box, color: str, gradient: str = "") -> dict:
    x, y, w, h = box
    return {"kind": "rectangle", "text": "", "x": round(x, 1), "y": round(y, 1), "width": round(w, 1),
            "height": round(h, 1), "color": color, "gradient_color": gradient}


# ----------------------------------------------------------------------------- building a layout
class _Child:
    """A layout's own small project (the motion title's composition), changed only through Cutroom's commands."""

    def __init__(self, project, length_ms: int, name: str):
        import command_catalog
        from project import Editor, Project
        command_catalog.install_commands()
        self.width, self.height, self.length = int(project.width), int(project.height), int(length_ms)
        self.editor = Editor(Project.new(name))
        self.editor._command_depth = 1  # A scratch project: nothing is recorded.
        self.run("sequence.settings", width=self.width, height=self.height, fps=project.fps)
        self.beats: list[int] = []      # Times (layout ms) something starts to move: entrances, beats, the exit.

    def run(self, command: str, **args):
        import command_layer
        return command_layer.run(self.editor, command, args, source_name="auto_edit")

    def layer(self, graphic: dict, name: str, start: int = 0, *, anchor=None, opacity: float = 1.0):
        """A graphic on a track of its own from ``start`` to the layout's end, with a Transform anchored at
        ``anchor`` (canvas pixels; the graphic's centre by default). Returns (clip id, Transform id, start)."""
        from effects import graphic_from_dict
        start = max(0, min(int(start), self.length - 100))
        track = self.run("track.add", kind="Video")
        clip = self.run("graphic.add", graphic=graphic_from_dict(graphic), track_id=track, start_ms=start,
                        duration_ms=self.length - start, name=name)
        cx, cy = anchor or (graphic["x"] + graphic["width"] / 2, graphic["y"] + graphic["height"] / 2)
        effect = self.run("effect.add", clip_id=clip, kind="transform")
        self.run("effect.update", clip_id=clip, effect_id=effect,
                 params={"anchor_x": round(min(1.0, max(0.0, cx / self.width)), 4),
                         "anchor_y": round(min(1.0, max(0.0, cy / self.height)), 4), "opacity": opacity})
        return clip, effect, start

    def pop(self, layer, at: int = 0, *, low: float = 0.01, stiffness: float = 260, damping: float = 14) -> None:
        clip, effect, start = layer
        self.run("keyframe.spring", clip_id=clip, effect_id=effect, parameter="scale", from_value=low,
                 to_value=1.0, start_ms=max(0, at), stiffness=stiffness, damping=damping)
        self.beats.append(start + at)

    def key(self, layer, parameter: str, at: int, value: float, interpolation: str = "linear") -> None:
        clip, effect, _start = layer
        self.run("keyframe.set", clip_id=clip, effect_id=effect, parameter=parameter, time_ms=max(0, int(at)),
                 value=float(value), interpolation=interpolation)

    def fade_in(self, layer, at: int, to: float = 1.0, length: int = 180) -> None:
        self.key(layer, "opacity", at, 0.0)
        self.key(layer, "opacity", at + length, to)
        self.beats.append(layer[2] + at)

    def preset(self, layer, parameter: str, preset: str, low: float, high: float, at: int, length: int) -> None:
        clip, effect, start = layer
        self.run("keyframe.motion_preset", clip_id=clip, effect_id=effect, parameter=parameter, preset=preset,
                 from_value=float(low), to_value=float(high), start_ms=max(0, int(at)), duration_ms=int(length))
        self.beats.append(start + at)

    def draw(self, layer, at: int, length: int, direction: str) -> None:
        clip, _effect, start = layer
        self.run("effect.draw_on", clip_id=clip, duration_ms=int(length), direction=direction, preset="Move",
                 start_ms=max(0, int(at)), softness=20.0)
        self.beats.append(start + at)

    def pulse(self, layers, at: int) -> None:
        """A beat: the layers grow 5 % and settle (layout time ``at``)."""
        for layer in layers:
            local = at - layer[2]
            if local <= 0:
                continue
            self.key(layer, "scale", local, 1.0, "ease_in_out")
            self.key(layer, "scale", local + 180, 1.05, "ease_in_out")
            self.key(layer, "scale", local + 420, 1.0, "linear")
        self.beats.append(at)

    def spin(self, layer, degrees: float) -> None:
        """A slow turn over the layer's whole time (it keeps moving between the beats)."""
        clip, _effect, start = layer
        self.key(layer, "rotation", 0, 0.0)
        self.key(layer, "rotation", self.length - start, degrees)

    def beats_from(self, first: int, layers) -> None:
        """A pulse every BEAT_MS from ``first`` until the exit."""
        at = first
        while at <= self.length - EXIT_MS - 500:
            self.pulse(layers, at)
            at += BEAT_MS

    def leave(self, layers) -> None:
        """Every layer fades out over the layout's last EXIT_MS."""
        for layer in layers:
            clip, effect, start = layer
            found = next(item for item in self.editor.project.clip(clip).effects if item.id == effect)
            keys = found.keyframes.get("opacity") or []
            level = float(keys[-1].value) if keys else float(found.params.get("opacity", 1.0))
            self.preset(layer, "opacity", "Ease In", level, 0.0, self.length - EXIT_MS - start, EXIT_MS)

    def payload(self) -> dict:
        return {"project": self.editor.project.to_dict()}


def _block_lines(project, item: Item, layout: str, max_width: float,
                 scale: float = 1.0) -> tuple[list[Line], list[Line]]:
    """(main lines, second-language lines) of an item, measured."""
    sizes = _sizes(project, layout, scale)
    languages = list(item.texts)
    main_text = item.texts[languages[0]]
    family = _family(languages[0], main_text)
    main = _lines(main_text, family, _scaled(family, sizes["main"]), max_width)
    second = []
    if len(languages) > 1:
        text = item.texts[languages[1]]
        family = _family(languages[1], text)
        second = _lines(text, family, _scaled(family, sizes["second"]), max_width)
    return main, second


def _place(project, width: float, height: float, layout: str, heads: list, *, side: str = "",
           outset: float = 0.0) -> tuple:
    """(x, y, head area covered) of a block's top-left corner: the first zone of the layout where it covers no head
    (else the one where it covers the least), inside the safe area. ``side`` "left" / "right": a lower third's
    edge; ``outset``: what the layout draws above and below the block (a closing line's gold edges)."""
    top_limit, bottom_limit = _limits(project)
    top_limit, bottom_limit = top_limit + outset, bottom_limit - outset
    best = None
    # A centred block that covers a head also tries the frame's left and right edge in the same zone (a title over
    # a father's head in the owner's clip, 15 Nov), before the next zone.
    wanted = {"left": "left", "right": "right", "centre": ""}.get(TEXT_PLACE.get().get("side", ""))
    sides = [side] if side else ([wanted, *[item for item in ("", "left", "right") if item != wanted]]
                                 if wanted is not None else ["", "left", "right"])
    for rank, (centre, edge) in enumerate((centre, edge) for centre in _zones(project, layout) for edge in sides):
        y = min(max(top_limit, centre * project.height - height / 2), bottom_limit - height)
        left, right = _x_range(project, y, y + height)
        if edge == "left":
            x = left
        elif edge == "right":
            x = right - width
        else:
            x = (left + right) / 2 - width / 2
        x = max(left, min(x, right - width))
        covered = sum(_overlap((x, y, width, height), head) for head in heads)
        if best is None or covered < best[0] - 1e-6:
            best = (covered, rank, x, y)
        if covered <= 0:
            break
    return best[2], best[3], best[0]


def _smallest_needed(geometry):
    """``geometry(scale)`` -> (..., head area covered) at the first SHRINK scale that covers no head, else the one
    that covers the least."""
    best = None
    for scale in SHRINK:
        found = geometry(scale)
        if best is None or found[-1] < best[-1] - 1e-6:
            best = found
        if found[-1] <= 0:
            break
    return best


def _band_block(project, item: Item, layout: str, heads: list, outset: float = 0.0, scale: float = 1.0):
    """The geometry of a band layout: (band box, [(Line, box)] main, [(Line, box)] second, rule y, covered)."""
    unit = float(min(project.width, project.height)) * scale
    pad_x, pad_y, gap = 0.05 * unit, 0.02 * unit, 0.015 * unit
    usable = (0.86 if _vertical(project) else 0.88) * project.width - 2 * pad_x
    main, second = _block_lines(project, item, layout, usable, scale)
    inner_w = max(line.width for line in main + second)
    inner_h = sum(line.height for line in main) + (gap * 2 + sum(line.height for line in second) if second else 0)
    width, height = inner_w + 2 * pad_x, inner_h + 2 * pad_y
    x, y, covered = _place(project, width, height, layout, heads, outset=outset)
    rows, top = [], y + pad_y
    for line in main:
        rows.append((line, (x + (width - line.width) / 2, top, line.width, line.height)))
        top += line.height
    rule = top + gap
    lower = []
    top += 2 * gap
    for line in second:
        lower.append((line, (x + (width - line.width) / 2, top, line.width, line.height)))
        top += line.height
    return (x, y, width, height), rows, lower, rule, covered


def _main_color(line: Line) -> tuple[str, str]:
    if line.family in (URDU_FONT, ARABIC_FONT):
        return _p("urdu_words"), _p("urdu_words_deep")
    return _p("words"), _p("words_deep")


def _band(child: _Child, box, name: str):
    radius = min(0.035 * min(child.width, child.height), box[3] / 2)
    band = child.layer(_rounded(box, radius, _p("band"), _p("band_edge")), name, 0, opacity=_p("band_opacity"))
    child.pop(band, 0, low=0.2, stiffness=220, damping=16)
    child.key(band, "opacity", 0, 0.0)
    child.key(band, "opacity", 180, _p("band_opacity"))
    return band


def _second(child: _Child, rows, at: int, name: str) -> list:
    layers = []
    for index, (line, box) in enumerate(rows):
        reveal = round(min(200.0, max(1.0, len(line.text) / 0.8)), 2)
        layer = child.layer(_text(line.text, line.family, line.size, box, _p("words"), reveal=reveal),
                            f"{name} {index + 1}",
                            at + index * 250)
        child.fade_in(layer, 0, 1.0, 200)
        layers.append(layer)
    return layers


def _rule_and_stars(child: _Child, band_box, rule_y: float, at: int, name: str) -> list:
    """A gold line drawing out from the middle under the main words, a small star popping at each end and turning."""
    unit = min(child.width, child.height)
    x, _y, width, _h = band_box
    length = width * 0.5
    thickness = max(4.0, 0.006 * unit)
    left = x + (width - length) / 2
    rule = child.layer(_rect((left, rule_y - thickness / 2, length, thickness), _p("rule"), _p("rule_deep")),
                       f"{name} line", at)
    child.draw(rule, 0, 600, "from_centre")
    layers = [rule]
    radius = 0.022 * unit
    for side, cx in (("right", left + length), ("left", left)):
        star = child.layer(_star(cx, rule_y, radius, _p("star"), gradient=_p("star_deep")),
                           f"{name} star ({side})", at + 450)
        child.pop(star, 0, stiffness=300, damping=11)
        child.spin(star, 140.0 if side == "right" else -140.0)
        layers.append(star)
    return layers


def _title_band(child: _Child, project, item: Item, heads: list, *, closing: bool = False) -> None:
    layout = "closing_line" if closing else "title_band"
    thickness = max(4.0, 0.005 * min(child.width, child.height))
    box, rows, lower, rule_y, _covered = _smallest_needed(
        lambda scale: _band_block(project, item, layout, heads, 3 * thickness if closing else 0.0, scale))
    band = _band(child, box, "Band")
    words = []
    for index, (line, line_box) in enumerate(rows):
        color, gradient = _main_color(line)
        layer = child.layer(_text(line.text, line.family, line.size, line_box, color, gradient=gradient),
                            f"Words {index + 1}", 150 + index * 120)
        child.pop(layer, 0)
        words.append(layer)
    extras = _rule_and_stars(child, box, rule_y, 1000, "Gold") if lower or not closing else []
    second = _second(child, lower, 700, "Second language")
    frame = []
    if closing:  # Gold lines draw along the band's top and bottom edges, from opposite sides.
        x, y, width, height = box
        for edge, top, direction in (("top", y - 2 * thickness, "left_to_right"),
                                     ("bottom", y + height + thickness, "right_to_left")):
            line = child.layer(_rect((x, top, width, thickness), _p("rule"), _p("rule_deep")), f"Edge ({edge})",
                               400)
            child.draw(line, 0, 900, direction)
            frame.append(line)
    child.beats_from(2000, words)
    child.leave([band, *words, *extras, *second, *frame])


def _kinetic(child: _Child, project, item: Item, heads: list) -> None:
    """The main-language words pop in one by one on a dark band (kinetic_type's layout: right to left for Urdu)."""
    import kinetic_type
    languages = list(item.texts)
    text = item.texts[languages[0]]
    family = _family(languages[0], text)

    def geometry(scale):
        unit = float(min(project.width, project.height)) * scale
        size = _scaled(family, _sizes(project, "kinetic_words", scale)["main"])
        pad_x, pad_y, gap = 0.045 * unit, 0.02 * unit, 0.012 * unit
        max_width = (0.86 if _vertical(project) else 0.88) * project.width - 2 * pad_x
        while True:
            boxes = kinetic_type.layout(text.split(), project.width, project.height, size=size, font_family=family,
                                        bold=_bold(family), max_width=max_width, rtl=_rtl(text))
            if len({box["line"] for box in boxes}) <= 3 or size < unit * 0.04:
                break
            size *= 0.85
        stroke = _stroke(family, size)
        second = []
        if len(languages) > 1:
            other = item.texts[languages[1]]
            other_family = _family(languages[1], other)
            second = _lines(other, other_family,
                            _scaled(other_family, _sizes(project, "kinetic_words", scale)["second"]), max_width)
        left = min(box["x"] for box in boxes) - stroke
        right = max(box["x"] + box["w"] for box in boxes) + stroke
        top = min(box["y"] for box in boxes)
        words_h = max(box["y"] + box["h"] for box in boxes) - top
        inner_w = max([right - left] + [line.width for line in second])
        inner_h = words_h + (gap + sum(line.height for line in second) if second else 0)
        width, height = inner_w + 2 * pad_x, inner_h + 2 * pad_y
        x, y, covered = _place(project, width, height, "kinetic_words", heads)
        return (size, stroke, boxes, second, x, y, width, height, words_h, pad_y, gap,
                x + (width - (right - left)) / 2 - left, y + pad_y - top, covered)
    size, stroke, boxes, second, x, y, width, height, words_h, pad_y, gap, dx, dy, _covered = \
        _smallest_needed(geometry)
    band = _band(child, (x, y, width, height), "Band")
    entrance = max(1, len(boxes))
    step = int(min(380, max(120, (child.length * 0.45) / entrance)))
    layers = []
    for index, box in enumerate(boxes):
        word_box = (box["x"] + dx - stroke, box["y"] + dy, box["w"] + 2 * stroke, box["h"])
        color, gradient = ((_p("urdu_words"), _p("urdu_words_deep")) if family in (URDU_FONT, ARABIC_FONT)
                           else (_p("words"), _p("words_deep")))
        layer = child.layer(_text(box["text"], family, size, word_box, color, gradient=gradient),
                            f"Word {index + 1}", 200 + index * step)
        child.pop(layer, 0)
        layers.append(layer)
    after = 200 + entrance * step
    rows, top_line = [], y + pad_y + words_h + gap
    for line in second:
        rows.append((line, (x + (width - line.width) / 2, top_line, line.width, line.height)))
        top_line += line.height
    lower = _second(child, rows, after, "Second language")
    child.beats_from(max(2000, after + 600), layers)
    child.leave([band, *layers, *lower])


def _lower_third(child: _Child, project, item: Item, heads: list) -> None:
    """A gold box with the label slides in from the reading side, low on the picture; a white bar draws under it."""
    rtl = _rtl(item.texts[list(item.texts)[0]])

    def geometry(scale):
        unit = float(min(project.width, project.height)) * scale
        pad_x, pad_y = 0.035 * unit, 0.018 * unit
        main, second = _block_lines(project, item, "lower_third", 0.7 * project.width, scale)
        main, second = main[:1], second[:1]
        width = max(line.width for line in main + second) + 2 * pad_x
        height = sum(line.height for line in main + second) + 2 * pad_y
        bar_h = max(6.0, 0.007 * unit)
        x, y, covered = _place(project, width, height + 3 * bar_h, "lower_third", heads,
                               side="right" if rtl else "left")
        return unit, pad_y, main, second, width, height, bar_h, x, y, covered
    unit, pad_y, main, second, width, height, bar_h, x, y, _covered = _smallest_needed(geometry)
    away = (project.width - x) if rtl else -(x + width)
    box = child.layer(_rounded((x, y, width, height), 0.02 * unit, _p("label_box"), _p("label_box_deep")),
                      "Label box", 0,
                      anchor=(x + width / 2, y + height / 2))
    layers, top = [box], y + pad_y
    for index, line in enumerate(main + second):
        line_box = (x + (width - line.width) / 2, top, line.width, line.height)
        layers.append(child.layer(_text(line.text, line.family, line.size, line_box, _p("label_ink")),
                                  f"Label {index + 1}",
                                  110 * (index + 1)))
        top += line.height
    for layer in layers:
        child.preset(layer, "x", "Back-out", away, 0.0, 0, 650)
    bar = child.layer(_rect((x + 0.05 * width, y + height + 1.5 * bar_h, width * 0.55, bar_h), _p("label_bar")),
                      "Label bar",
                      550)
    child.draw(bar, 0, 500, "right_to_left" if rtl else "left_to_right")
    dot_x = x + 0.05 * width + width * 0.55 + 2.5 * bar_h if not rtl else x + 0.05 * width - 2.5 * bar_h
    dot = child.layer({"kind": "ellipse", "text": "", "x": round(dot_x - 1.5 * bar_h, 1),
                       "y": round(y + height + bar_h, 1), "width": round(3 * bar_h, 1), "height": round(3 * bar_h, 1),
                       "color": _p("label_bar")}, "Label dot", 2000)
    child.pop(dot, 0, stiffness=300, damping=11)
    child.beats_from(4000, layers[1:])
    for layer in [*layers, bar, dot]:
        child.preset(layer, "x", "Exit", 0.0, away, child.length - 650 - layer[2], 600)


def _particles(project, length: int):
    """Light gold sparkles rising slowly over the whole frame (no box of their own for the checks)."""
    child = _Child(project, length, "Sparkles")
    scale = min(project.width, project.height) / 2160
    count = int(max(40, min(160, 130 * project.width * project.height / (2160 * 4096))))
    graphic = {"kind": "particles", "text": "", "x": -project.width / 2, "y": 0, "width": 2 * project.width,
               "height": 2 * project.height, "color": _p("sparkle"), "gradient_color": _p("sparkle_light"),
               "particle_count": count, "particle_size": round(17.0 * scale, 1),
               "particle_speed": round(70.0 * scale, 1), "particle_gravity": round(-6.0 * scale, 2),
               "particle_spread": 0.5, "particle_life": 3.2, "particle_seed": 11}
    layer = child.layer(graphic, "Sparkles", 0, anchor=(project.width / 2, project.height / 2), opacity=0.85)
    child.fade_in(layer, 0, 0.85, 600)
    return child


BUILDERS = {"title_band": _title_band, "kinetic_words": _kinetic, "lower_third": _lower_third,
            "closing_line": lambda child, project, item, heads: _title_band(child, project, item, heads,
                                                                            closing=True)}


def _quoted(item: Item) -> str:
    return " / ".join(f"\"{text}\"" for text in item.texts.values())


def build_steps(project, recipe: Recipe, *, faces: dict | None = None, look: str = "") -> list[Step]:
    """The plan's steps for a recipe: the slow zoom (an effect.apply_preset Transform per picture clip that has no
    Transform animation yet), the sparkles over the whole video, then one title.insert_motion per layout in time
    order. ``look``: a motion look (motion_look.LOOKS, "Clean Cards") for the layouts' colours and Latin font
    instead of their own gold on a dark band."""
    if look:
        import motion_look
        token = _PALETTE.set({**PALETTE, **motion_look.polish_palette(look)})
        try:
            return build_steps(project, recipe, faces=faces)
        finally:
            _PALETTE.reset(token)
    steps = []
    duration = int(project.duration_ms)
    if recipe.zoom:
        for clip in picture_clips(project):
            transform = next((item for item in clip.effects if item.kind == "transform" and item.enabled), None)
            if transform is not None and (any(transform.keyframes.values())
                                          or float(transform.params.get("scale", 1.0)) != 1.0):
                continue  # Its framing is the owner's (or Reframe's): left as it is.
            # One step: a Transform with its two keys (clip.transform keys only a value that has keys already).
            first = int(getattr(clip, "effect_offset_ms", 0) or 0)
            keys = [{"time_ms": first, "value": 1.0, "interpolation": "ease_in_out"},
                    {"time_ms": first + int(clip.duration_ms), "value": ZOOM_TO, "interpolation": "linear"}]
            steps.append(Step("effect.apply_preset", {"clip_id": clip.id, "kind": "transform", "params": {},
                                                      "keyframes": {"scale": keys}},
                              "Slow zoom on the picture (Polish).", 0.8))
    if recipe.particles and duration >= 1000:
        steps.append(Step("title.insert_motion", {"payload": _particles(project, duration).payload(), "start_ms": 0},
                          "Light gold sparkles over the whole video (Polish).", 0.8))
    for item, (start, end) in zip(recipe.items, schedule(duration, len(recipe.items), _frame_ms(project))):
        child = _Child(project, end - start, LAYOUT_TITLES[item.layout])
        BUILDERS[item.layout](child, project, item, _heads(faces, start, end))
        steps.append(Step("title.insert_motion", {"payload": child.payload(), "start_ms": int(start)},
                          f"{LAYOUT_TITLES[item.layout]} {_quoted(item)} ({_seconds(start)}-{_seconds(end)} s).", 0.8))
    return steps


def _seconds(ms) -> str:
    return f"{int(ms) / 1000:.1f}"


def motion_times(project) -> list[int]:
    """Timeline times at which something in the project's motion titles starts to move (a keyframe of a Transform or
    Draw On, a layer's start) - for the "something every 2 seconds" check."""
    from composition_data import checked_project
    times = set()
    for clip in project.clips:
        source = project.source(clip.source_id)
        graphic = getattr(source, "graphic", None)
        if graphic is None or graphic.kind != "composition":
            continue
        child = checked_project(graphic.composition)
        for inner in child.clips:
            at = clip.start_ms + inner.start_ms - clip.in_ms
            times.add(at)
            for effect in inner.effects:
                for keys in effect.keyframes.values():
                    times.update(at + key.time_ms for key in keys)
    return sorted(time for time in times if 0 <= time <= project.duration_ms)


__all__ = ["ALLOWED_PHRASES", "BEAT_MS", "GOAL_LINE", "Item", "LAYOUTS", "Recipe", "SYSTEM", "answer_schema",
           "applies", "build_steps", "can_see", "check_text", "face_map", "frame_times", "item_count",
           "languages_of", "motion_times", "picture_clips", "read_answer", "request_text", "retry_text",
           "sample_frames", "schedule", "word_share", "contact_sheets", "whole_video_frames", "whole_video_times"]
