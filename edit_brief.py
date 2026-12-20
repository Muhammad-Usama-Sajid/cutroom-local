"""The edit brief: what the video is and what the edit is for, written down BEFORE anything is planned (the owner's
request 103 of 15 November 2026: "we do not understand the sense of editing"; research r5 Pass 1, r6 section 3, r7
gaps 1 and 2).

Two parts:

  The instruction   The owner's own words in Complete Edit's start question ("edit with motion graphics, warm, for
                    Shorts", in English, Roman Urdu or Urdu). parse_instruction() reads them with rules first (RULES:
                    goal, style, platform, length, energy, mood, graphics amount, languages); only words no rule reads
                    (Instruction.unread) go to the model, and only as a closed question (instruction_schema: every
                    answer is one of the offered values), never to rewrite what the rules read. describe() says it
                    back in one plain sentence.
  The brief         EditBrief: the video's kind, the platform, a one-sentence message, the feeling from start to end,
                    3-7 key moments with IDs (M1, M2 ...), the hook candidates (moment IDs), the protected ranges
                    (recitation, Arabic quotations: never touched) and the chosen style (a playbook id). build_brief()
                    makes it with no model from what Cutroom has measured. The model later answers short closed
                    questions about it by ID (edit_compile), so it chooses and never invents times.

Where the moments come from (no model):
  * a Video Map, when one is given (helper EYES's video_map.py). The brief reads it duck-typed, so either an object
    or a dict works: ``duration_ms``, ``moments`` - a list of items with ``id``, ``start_ms``, ``end_ms``, ``score``
    (0-100), ``why``, ``text`` (what is said), ``keywords``, ``faces`` (bool), ``shot`` (bool: starts on a shot
    change) - and optionally ``protected`` [(start, end)], ``kind``, ``talk_share``. Missing fields are filled below.
  * otherwise, for a talk: the transcript's sentences (shorts_finder.gather) with the heat curve (shorts_finder:
    loudness when the speech maps are given, the speech rate always), key words (caption_emphasis.pick_words) and a
    bonus for a question, a number or a turn word ("but", "lekin", "magar");
  * for a video with little or no talk: the shot changes (vision.VisionStore.shots, cached) or equal parts, scored by
    the frame measures (sharpness, motion) when a store is given and by the faces seen (polish_recipe.face_map).

Content (docs/DECISIONS.md): a protected range is never a key moment and never a hook; the brief only names it.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
import math
from pathlib import Path
import re

KINDS = ("bayan_long", "bayan_short", "family_moment", "motion_explainer", "recitation", "other")
KIND_WORDS = {"bayan_long": "a long talk (Bayan)", "bayan_short": "a short talk", "family_moment": "a family moment",
              "motion_explainer": "an explainer", "recitation": "a recitation or reminder clip", "other": "a video"}
PLATFORMS = ("shorts", "youtube_long")
PLATFORM_WORDS = {"shorts": "Shorts (vertical)", "youtube_long": "YouTube (landscape)"}
ENERGIES = ("calm", "medium", "high")
MOODS = ("warm", "joyful", "serious")
GRAPHICS = ("none", "light", "heavy")
LANGUAGES = {"ur": "Urdu", "en": "English", "ar": "Arabic"}
STYLE_IDS = ("warm_family", "motion_graphics", "quiet_reflection", "calm_bayan", "reminder_short",
             "talking_head_motion_short")
STYLE_TITLES = {"warm_family": "Warm Family", "motion_graphics": "Motion-Graphics Edit",
                "quiet_reflection": "Quiet Reflection", "calm_bayan": "Calm Bayan", "reminder_short": "Reminder Short",
                "talking_head_motion_short": "Talking-Head Motion Short"}
LITTLE_TALK = 0.30          # As polish_recipe.LITTLE_TALK: words under this share of the video are little talk.
SHORT_TALK_MS = 120_000     # A talk up to this long (or vertical) is a short talk.
MIN_MOMENTS, MAX_MOMENTS = 3, 7
PICTURE_PART_MS = 3000      # A picture video without shot changes is looked at in parts this long.
MEASURE_STEP_MS = 1000      # Frame measures this often (weak stretches) when a vision store is given.

# ----------------------------------------------------------------------------- the owner's instruction
_URDU_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
# (pattern, field, value). Read in this order; a field keeps the first value found (so "YouTube Shorts" is Shorts).
# English, Roman Urdu and Urdu script. Our own word lists (no source copied).
RULES = (
    (r"talking[\s-]*head|motion\s+shorts?|training\s+(?:style|videos?)|like\s+my\s+training", "style",
     "talking_head_motion_short"),
    (r"calm\s+bayan|پرسکون\s+بیان", "style", "calm_bayan"),
    (r"warm\s+family", "style", "warm_family"),
    (r"motion[\s-]*graphics?|mo[\s-]?graph\w*|animat\w*|موشن\s*گرافک\w*|اینیمیشن", "style", "motion_graphics"),
    (r"no\s+graphics|without\s+graphics|bina\s+graphics|بغیر\s+گرافک\w*|minimal|simple|سادہ", "graphics", "none"),
    (r"motion[\s-]*graphics?|mo[\s-]?graph\w*|animat\w*|graphics?|icons?|glow\w*|گرافک\w*|اینیمیشن",
     "graphics", "heavy"),
    (r"reminder|naseeh?at|نصیحت|یاد\s*دہانی", "style", "reminder_short"),
    (r"reflection|quiet|sukoon|سکون|خاموش", "style", "quiet_reflection"),
    (r"tilawat|tilawah|recitation|qir[a']?at|تلاوت|قرات|قرأت", "kind", "recitation"),
    (r"bayan|lecture|taqreer|khutba\w*|بیان|تقریر|خطبہ|خطاب", "kind", "bayan"),
    (r"family|ghar\s*wal\w*|khandan|فیملی|خاندان|گھر\s*وال\w*", "kind", "family_moment"),
    (r"explain\w*|explainer|tutorial|سمجھا\w*", "kind", "motion_explainer"),
    (r"youtube\s+shorts?|\bshorts?\b|\breels?\b|tik\s*tok|vertical|شارٹ\w*|ریل\w*|ٹک\s*ٹاک|عمودی", "platform", "shorts"),
    (r"youtube|landscape|long\s+video|full\s+video|horizontal|یوٹیوب|لمبی", "platform", "youtube_long"),
    (r"calm\w*|slow\w*|gentle|soft|peaceful|aram\s*se|آرام\s*سے|پرسکون|آہستہ", "energy", "calm"),
    (r"energetic|energy|fast|dynamic|punchy|trend\w*|viral|modern|tez|تیز|جوش\w*|زبردست", "energy", "high"),
    (r"warm\w*|cozy|cosy|loving|pyar\w*|mohabbat|گرم\w*|پیار\w*|محبت", "mood", "warm"),
    (r"happy|joy\w*|fun|cheer\w*|khush\w*|خوش\w*", "mood", "joyful"),
    (r"serious|emotional|sanjeeda|سنجیدہ|جذباتی", "mood", "serious"),
    # Making a Short comes before captions: "make a short with captions" is a Short (its playbook captions it); the
    # captions rule first made it "captions" on the whole video (architecture audit, 17 Nov 2026).
    (r"(?:make|cut|create|give|banao|bana\s*do)\s+(?:me\s+)?(?:an?\s+|one\s+|ek\s+)?(?:[\w.-]+\s+){0,2}"
     r"(?:shorts?|reels?)\b|\binto\s+(?!this\b|that\b|the\b|my\b)(?:an?\s+|one\s+)?(?:[\w.-]+\s+){0,2}(?:shorts?|reels?)\b"
     r"|\bto\s+(?:an?|one)\s+(?:[\w.-]+\s+){0,2}(?:shorts?|reels?)\b"
     r"|\b(?:shorts?|reels?)\s+(?:banao|bana\s*do|bana\w*|(?:mein|me|main)\s+(?:convert|badal)\w*)"
     r"|daily\s+short|(?:شارٹ|ریل)\s+بنا\w*", "goal", "daily_short"),
    (r"captions?|subtitles?|kapshan|کیپشن|سب\s*ٹائٹل", "goal", "captions"),
    (r"remove\s+(the\s+)?pauses|tighten|clean\s+(up\s+)?(the\s+)?talk|silences?|خاموشیاں", "goal", "clean_talk"),
    (r"documentary|chapters?|ڈاکیومنٹری", "goal", "documentary"),
    (r"podcast|پوڈکاسٹ", "goal", "podcast"),
    (r"\burdu\b|اردو", "languages", "ur"),
    (r"english|angrezi|انگریزی|انگلش", "languages", "en"),
    (r"arabic|arbi|عربی", "languages", "ar"),
)
_COMPILED = tuple((re.compile(pattern, re.IGNORECASE), name, value) for pattern, name, value in RULES)
# A length: digits ("60 sec", "3-minute", "1.5 min", "1 and a half minutes") or English number words ("one minute",
# "half a minute", "forty five seconds"); Urdu and Roman Urdu number words come from brain_knowledge.understand.
_ONES = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
         "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen")
_TENS = ("twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
_NUMBER_WORDS = {**{word: index + 1 for index, word in enumerate(_ONES)},
                 **{word: 20 + 10 * index for index, word in enumerate(_TENS)}}
_SPELLED = (rf"(?:{'|'.join(_TENS)})(?:[\s-](?:{'|'.join(_ONES[:9])}))?|{'|'.join(_ONES)}")
_HALF = r"(?:\s+and\s+a\s+half)?"
_SECONDS = re.compile(rf"(\d+(?:\.\d+)?|\b(?:{_SPELLED})){_HALF}[\s-]*(?:s|sec|secs|seconds?|سیکنڈ)(?![a-z])",
                      re.IGNORECASE)
_MINUTES = re.compile(rf"(\d+(?:\.\d+)?|\b(?:{_SPELLED}|half\s+an?|an?)){_HALF}[\s-]*(?:m|min|mins|minutes?|منٹ)"
                      r"(?![a-z])", re.IGNORECASE)


def _spoken_number(match) -> float | None:
    """The number of a _SECONDS / _MINUTES match: digits or English words, "and a half" added; None for a bare
    unit letter after a word ("a m")."""
    said = " ".join(match.group(1).casefold().replace("-", " ").split())
    unit = match.group(0)[match.end(1) - match.start(0):].strip(" -").casefold()
    if said[:1].isdigit():
        number = float(said)
    elif unit in ("m", "s"):
        return None  # "a m", "one s": a unit letter needs digits.
    elif said.startswith("half"):
        number = 0.5
    elif said in ("a", "an"):
        number = 1.0
    else:
        number = float(sum(_NUMBER_WORDS[word] for word in said.split()))
    return number + (0.5 if "half" in match.group(0)[match.end(1) - match.start(0):].casefold() else 0.0)
# Words that carry no instruction (they never send the line to the model).
_FILLER = set("""a an the it this that these my our your his her its to for with and or of in on at by as be is are
please make do edit video clip it's into some more less very really just like also so me us i we you can could would
should want need give put use add keep version style look way kind type ok okay thanks thank about around nearly
lagbhag taqreeban sath saath har kuch bhi wala wali waale titles title text words second seconds every
karo kar karen karein kardo bana banao banaen banayen yeh ye is ka ki ke ko se mein me main aur zara thora thoda
ہے ہیں کو کے کی کا سے میں اور یہ اس ذرا تھوڑا کریں کرو کردیں کر دیں بنائیں بناؤ بنا دیں ویڈیو والی والا
ایڈٹ ایڈیٹ ساتھ لیے لئے""".split())
_WORD = re.compile("[\\w\u064b-\u065f\u0670']+")  # Letters (Urdu too) and vowel marks.


@dataclass
class Instruction:
    """The owner's instruction, read. Empty fields mean "Cutroom chooses"."""
    text: str = ""
    goal: str = ""            # An Auto Edit goal (auto_plan.GOALS) named in the words, or "".
    style: str = ""           # A playbook id (STYLE_IDS), or "".
    kind: str = ""            # A video kind hint (KINDS, or "bayan": long or short by the video), or "".
    platform: str = ""        # PLATFORMS, or "".
    length_s: float = 0.0     # The wanted length in seconds (0: as the video gives).
    energy: str = ""          # ENERGIES, or "".
    mood: str = ""            # MOODS, or "".
    grade: str = ""           # The editor's colour grade (auto_colour.GRADES; the design's), or "": the mood picks.
    graphics: str = ""        # GRAPHICS, or "".
    languages: list = field(default_factory=list)
    read: list = field(default_factory=list)      # The words the rules read, as found.
    unread: list = field(default_factory=list)    # Words no rule read (they may go to the model).
    by_model: list = field(default_factory=list)  # The fields the model filled.
    intents: list = field(default_factory=list)   # brain_knowledge's glossary ids the words name (move cards).
    avoid: list = field(default_factory=list)     # Glossary ids said with "no / bina / nahi".
    taught: str = ""                              # The owner's own taught style the words name (style_teacher).
    length_max: bool = False                      # The length is a ceiling ("under 60 seconds", "60 second tak").

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data) -> "Instruction":
        data = data if isinstance(data, dict) else {}
        return cls(**{key: value for key, value in data.items() if key in cls.__dataclass_fields__})


def parse_instruction(text: str) -> Instruction:
    """The owner's words read by RULES (no model). Every rule that matches fills its field once (the first value
    wins); the words no rule read are kept in ``unread``."""
    text = " ".join(str(text or "").split())
    found = Instruction(text=text)
    if not text:
        return found
    plain = text.translate(_URDU_DIGITS)
    covered = [False] * len(plain)
    for pattern, name, value in _COMPILED:
        for match in pattern.finditer(plain):
            for index in range(match.start(), match.end()):
                covered[index] = True
            if name == "languages":
                if value not in found.languages:
                    found.languages.append(value)
            elif not getattr(found, name):
                setattr(found, name, value)
            if match.group(0) not in found.read:
                found.read.append(match.group(0))
    for pattern, scale in ((_MINUTES, 60.0), (_SECONDS, 1.0)):
        for match in pattern.finditer(plain):
            number = _spoken_number(match)
            if number is None or found.length_s:
                continue
            found.length_s = round(min(3600.0, number * scale), 1)
            found.read.append(match.group(0))
            for index in range(match.start(), match.end()):
                covered[index] = True
    if found.goal == "captions" and found.platform == "shorts" and found.length_s:
        found.goal = "daily_short"  # "60 sec short with captions": a length for a Short means cutting one.
    ceiling = _UNDER.search(plain) if found.length_s else None
    if ceiling:
        for index in range(ceiling.start(), ceiling.end()):
            covered[index] = True
    for match in _WORD.finditer(plain):
        word = match.group(0).casefold()
        if any(covered[match.start():match.end()]) or word in _FILLER or word.isdigit() or len(word) < 3:
            continue
        found.unread.append(match.group(0))
    if found.style == "motion_graphics" and found.graphics in ("", "none"):
        found.graphics = "heavy"
    found.length_max = bool(ceiling)
    _with_knowledge(found)
    return found


# A length said as a ceiling: "under 60 seconds", "at most 1 minute", "60 second se kam / tak".
_UNDER = re.compile(r"\b(?:under|below|less\s+than|at\s+most|max(?:imum)?|up\s*to|within|no\s+more\s+than)\s+"
                    rf"(?:\d|(?:{_SPELLED}|half|an?)\b)"
                    r"|\d+(?:\.\d+)?[\s-]*(?:s|secs?|seconds?|m|mins?|minutes?|سیکنڈ|منٹ)"
                    r"\s+(?:se\s+kam|tak|سے\s+کم|تک)",
                    re.IGNORECASE)


def _with_knowledge(found: "Instruction") -> None:
    """Helper KNOW's reading (brain_knowledge.understand: its glossary, no model) fills what the rules left empty -
    platform, length, kind, goal, energy / graphics / mood - and gives the intents and "avoid" ids the move cards
    are chosen by; a word it read is no longer "unread"."""
    try:
        import brain_knowledge
        seen = brain_knowledge.understand(found.text)
    except Exception as quiet_error:  # noqa: BLE001 - the rules' reading stands on its own
        logging.getLogger("cutroom").warning(
            "The knowledge reader failed on the words; the rules' reading is used: %s", quiet_error)
        return
    found.intents = [str(item) for item in seen.get("intents") or []]
    found.avoid = [str(item) for item in seen.get("avoid") or []]
    style = seen.get("style") or {}
    fills = {"platform": seen.get("platform") if seen.get("platform") in PLATFORMS else "",
             "kind": seen.get("kind") if seen.get("kind") in KINDS else "",
             "energy": style.get("energy") if style.get("energy") in ENERGIES else "",
             "graphics": style.get("graphics") if style.get("graphics") in GRAPHICS else "",
             "mood": style.get("mood") if style.get("mood") in MOODS else ""}
    goal = str(seen.get("goal") or "")
    try:
        from auto_plan import GOALS
        fills["goal"] = goal if goal in GOALS else ""
    except ImportError:
        pass
    for name, value in fills.items():
        if value and not getattr(found, name):
            setattr(found, name, value)
    try:
        length = float(seen.get("length_s") or 0)
    except (TypeError, ValueError):
        length = 0.0
    if 0 < length <= 3600 and not found.length_s:
        found.length_s = round(length, 1)
    read = {str(word).casefold() for word in seen.get("read") or []}
    found.unread = [word for word in found.unread if word.casefold() not in read
                    and not any(word.casefold() in item for item in read)]


def needs_model(instruction: Instruction) -> bool:
    """Whether the model is asked about the instruction: some words were not read by any rule."""
    return bool(instruction.unread)


def instruction_schema(goals) -> dict:
    """The closed question about the instruction's unread words: a free "why" first (reason free, constrain late:
    research r6 3.3), then each field as one of the offered values or "" (not said)."""
    def choice(values):
        return {"type": "string", "enum": ["", *values]}
    return {"type": "object", "additionalProperties": False,
            "required": ["why", "goal", "style", "platform", "energy", "mood", "graphics", "length_s"],
            "properties": {"why": {"type": "string", "maxLength": 300}, "goal": choice(list(goals)),
                           "style": choice(STYLE_IDS), "platform": choice(PLATFORMS), "energy": choice(ENERGIES),
                           "mood": choice(MOODS), "graphics": choice(GRAPHICS),
                           "length_s": {"type": "number", "minimum": 0, "maximum": 3600}}}


INSTRUCTION_SYSTEM = ("You read a video editor's short instruction (English or Urdu) and fill only the fields it "
                      "says. Answer with one JSON object that follows the schema; use \"\" for anything not said.")


def instruction_request(instruction: Instruction, goals: dict) -> str:
    lines = [f"The instruction: \"{instruction.text}\"",
             "Cutroom already read: " + (", ".join(f'"{word}"' for word in instruction.read) or "nothing") + ".",
             "Words it could not read: " + ", ".join(f'"{word}"' for word in instruction.unread) + ".",
             "First say in \"why\" what these words ask for. Then fill a field only when the words say it:",
             "goal: " + "; ".join(f"{key} = {value[0]}" for key, value in goals.items()),
             "style: " + "; ".join(f"{key} = {STYLE_TITLES[key]}" for key in STYLE_IDS),
             "platform: shorts (vertical) or youtube_long; energy: calm, medium or high; mood: warm, joyful or "
             "serious; graphics: none, light or heavy; length_s: the wanted length in seconds, 0 if not said."]
    return "\n".join(lines)


def merge_answer(instruction: Instruction, answer) -> Instruction:
    """The model's answer merged into the fields the rules left empty (a rule's reading always wins); a value that
    is not one of the offered ones is ignored."""
    if not isinstance(answer, dict):
        return instruction
    from auto_plan import GOALS
    allowed = {"goal": tuple(GOALS), "style": STYLE_IDS, "platform": PLATFORMS, "energy": ENERGIES, "mood": MOODS,
               "graphics": GRAPHICS}
    for name, values in allowed.items():
        value = answer.get(name)
        if isinstance(value, str) and value in values and not getattr(instruction, name):
            setattr(instruction, name, value)
            instruction.by_model.append(name)
    try:
        length = float(answer.get("length_s") or 0)
    except (TypeError, ValueError):
        length = 0.0
    if 0 < length <= 3600 and not instruction.length_s:
        instruction.length_s = round(length, 1)
        instruction.by_model.append("length_s")
    return instruction


def ask_instruction(provider, instruction: Instruction, *, cancel_event=None, progress=None) -> Instruction:
    """The model's reading of the words the rules could not read (one short closed question), merged; the
    instruction as it is when there is nothing to ask or the model fails."""
    if provider is None or not needs_model(instruction):
        return instruction
    import auto_plan
    try:
        answer = auto_plan.ask(provider, INSTRUCTION_SYSTEM, instruction_request(instruction, auto_plan.GOALS),
                               instruction_schema(auto_plan.GOALS), progress=progress, cancel_event=cancel_event,
                               what="the instruction")
    except Exception:  # noqa: BLE001 - the rules' reading stands on its own
        if cancel_event is not None and cancel_event.is_set():
            raise
        return instruction
    return merge_answer(instruction, answer)


def describe(instruction: Instruction, style: str = "") -> str:
    """The instruction said back in one plain sentence ("" when the line is empty)."""
    if not instruction.text:
        return ""
    style = style or instruction.style
    what = STYLE_TITLES.get(style, "")
    if not what and instruction.goal:
        from auto_plan import GOALS
        what = GOALS.get(instruction.goal, ("",))[0]
    parts = []
    if instruction.platform:
        parts.append(f"for {PLATFORM_WORDS[instruction.platform]}")
    details = []
    if instruction.mood:
        details.append(instruction.mood)
    if instruction.energy:
        details.append({"calm": "calm", "medium": "medium pace", "high": "lively"}[instruction.energy])
    if instruction.graphics:
        details.append({"none": "no graphics", "light": "a few graphics", "heavy": "many motion graphics"}[
            instruction.graphics])
    if instruction.length_s:
        details.append(f"about {_length_words(instruction.length_s)}")
    if instruction.languages:
        details.append("words in " + " and ".join(LANGUAGES[code] for code in instruction.languages))
    head = f"Cutroom will make {'a ' + what if what else 'an edit'}" + (f" {parts[0]}" if parts else "")
    sentence = head + (": " + ", ".join(details) if details else "") + "."
    if instruction.unread:
        sentence += " The AI reads the other words: " + ", ".join(instruction.unread[:6]) + "."
    return sentence


def _length_words(seconds: float) -> str:
    if seconds >= 90:
        minutes = seconds / 60
        return f"{minutes:g} minutes" if minutes != 1 else "1 minute"
    return f"{seconds:g} s"


# ----------------------------------------------------------------------------- words that ask for his skills
# Decision 84 (21 Nov 2026): the Nafay 3D skills run as they are (skill_runner). A line that asks for a faceless
# Short, for clips from a stream or a long video, or for the AI Video Editor skill by name goes to that skill, not to
# an edit of the timeline. Our own word lists (English, Roman Urdu, Urdu script); an ordinary edit request ("make a
# one minute short with captions", "make a short from this video") is not one of them.
SKILL_TITLES = {"faceless-shorts": "Faceless Shorts", "stream-clips": "Stream Clips",
                "ai-video-editor": "AI Video Editor"}
FACELESS_STYLES = ("deep-dive", "night-file", "inside-out", "stick-story", "paper-atlas", "tall-tale")
_FACELESS = re.compile(r"\bface[\s-]?less\b|فیس\s*لیس|بغیر\s+چہرے", re.IGNORECASE)
_MAKE = (r"(?:make|cut|create|get|give|extract|pull|banao|bana\s*do|banaen|banayen|nikalo|nikal\s*do|nikaalo|"
         r"nikaal\s*do|nikal\w*|bana\w*)")
_CLIPS = r"(?:clips?|highlights?|shorts?|reels?)"
_LONG = (r"(?:(?:this|that|the|my|is|iss|es|us|yeh|ye|meri|mere)\s+)?(?:(?:long|lambi|lamba|full|poori|puri|whole)\s+)"
         r"(?:video|recording|stream|bayan|talk|podcast)")
_SOURCE = r"(?:streams?|live\s*streams?|livestreams?|vods?|podcasts?|links?|urls?)"
# A Short from "this video" is Cutroom's own edit (the daily_short goal); clips, or Shorts from a LONG video, a
# stream or a link, are the Stream Clips skill.
_STREAM = re.compile(
    rf"\bstream[\s-]*clips?\b"
    rf"|\b{_MAKE}\b.{{0,40}}?\b(?:clips?|highlights?)\b.{{0,30}}?\b(?:from|of|out\s+of|in)\b.{{0,40}}?"
    rf"\b(?:{_SOURCE}|video|recording)\b"
    rf"|\b{_MAKE}\b.{{0,40}}?\b{_CLIPS}\b.{{0,30}}?\b(?:from|of|out\s+of)\b.{{0,15}}?\b(?:{_LONG}|{_SOURCE})\b"
    rf"|\b(?:{_LONG}|{_SOURCE})\b.{{0,30}}?\b(?:se|say|sy|sey)\b.{{0,30}}?\b{_CLIPS}\b.{{0,20}}?\b{_MAKE}"
    rf"|\bvideo\b.{{0,30}}?\b(?:se|say|sy|sey)\b.{{0,30}}?\b(?:clips?|highlights?)\b.{{0,20}}?\b{_MAKE}"
    r"|(?:لمبی\s+ویڈیو|اسٹریم|سٹریم|لنک).{0,30}?سے.{0,30}?(?:شارٹس?|کلپس?|ریلز?).{0,20}?(?:نکال|بنا)"
    r"|ویڈیو.{0,30}?سے.{0,30}?کلپس?.{0,20}?(?:نکال|بنا)",
    re.IGNORECASE)
_EDITOR_SKILL = re.compile(r"\bai\s+video\s+editor\b|\bnafay\b|نافع", re.IGNORECASE)
_EDIT_WORD = re.compile(r"\bedit\w*|ایڈٹ|ایڈیٹ", re.IGNORECASE)
_LINK = re.compile(r"https?://[^\s\"'<>]+", re.IGNORECASE)
_VIDEO_FILE = re.compile(r"\"([^\"]+\.(?:mp4|mov|mkv|webm|m4v|avi))\"|([A-Za-z]:\\[^\s\"'<>|]+\.(?:mp4|mov|mkv|webm|"
                         r"m4v|avi))", re.IGNORECASE)
_THIS_VIDEO = re.compile(r"\b(?:this|is|iss|es|yeh|ye|my|meri|mere|the\s+open|current)\s+(?:(?:long|lambi|lamba|full|"
                         r"poori|puri|whole)\s+)?(?:video|recording|stream|bayan|talk|podcast|sequence|timeline)\b"
                         r"|اس\s+(?:لمبی\s+)?(?:ویڈیو|اسٹریم)", re.IGNORECASE)
_STYLE_WORD = re.compile(r"\b(deep|night|inside|stick|paper|tall)[\s-](dive|file|out|story|atlas|tale)\b",
                         re.IGNORECASE)
_ROMAN_COUNTS = {"ek": 1, "aik": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "panch": 5, "paanch": 5, "chhe": 6,
                 "che": 6, "saat": 7, "aath": 8, "nau": 9, "das": 10}
_COUNT = re.compile(rf"\b(\d+|{'|'.join(_ONES[:12])}|{'|'.join(_ROMAN_COUNTS)})\s+(?:\w+\s+)?{_CLIPS}\b",
                    re.IGNORECASE)
_TOPIC_AFTER = re.compile(r"\b(?:about|on|regarding|for|topic)\b[:\s]+(.+)$|:\s*(.+)$"
                          r"|\bke\s+bare\s+(?:mein|me|main|men)\s+(.+)$", re.IGNORECASE)
_STREAM_TOPIC = re.compile(r"\b(?:about|regarding|topic)\b[:\s]+(.+)$|\bke\s+bare\s+(?:mein|me|main|men)\s+(.+)$",
                           re.IGNORECASE)
_TOPIC_BEFORE = re.compile(r"^(?:please\s+|zara\s+)?(.+?)\s+(?:par|pe|per|ke\s+bare\s+(?:mein|me|main|men)|ke\s+upar|"
                           r"پر|کے\s+بارے\s+میں)\s+(?:(?:ek|aik|a|an|ایک)\s+)?(?:face[\s-]?less|فیس\s*لیس)",
                           re.IGNORECASE)
_STOP_SKILL = re.compile(r"^\s*(?:please\s+)?(?:stop|cancel|abort|ruko|ruk\s+jao|rok\s+do|band\s+karo|bas|bas\s+karo|"
                         r"روکو|رک\s+جاؤ|بند\s+کرو|بس)(?:\s+(?:it|this|that|the|skill|run|job|clips|short|now|please|"
                         r"karo|kar\s+do|do|isay|ise|yeh|ye|اسے|یہ))*\s*[.!۔]*\s*$", re.IGNORECASE)


@dataclass
class SkillRoute:
    """The owner's words ask for one of his skills (skill_runner), not for an edit of the open timeline."""
    skill: str                                  # "faceless-shorts" | "stream-clips" | "ai-video-editor"
    words: str = ""                             # His whole line (his wishes go to the skill as they are)
    topic: str = ""                             # What the Short / the clips are about
    links: list = field(default_factory=list)   # Web addresses of streams or videos
    files: list = field(default_factory=list)   # Video files on this PC named in the words
    this_video: bool = False                    # "this (long) video": the video on the open timeline
    count: int = 0                              # How many clips (0: the skill's own default)
    seconds: int = 0                            # The Short's length (0: the skill's own default)
    style: str = ""                             # A Faceless Shorts style named in the words

    @property
    def title(self) -> str:
        return SKILL_TITLES.get(self.skill, self.skill)


def _count_match(text: str):
    """The "3 clips" / "teen shorts" match, or None ("bana do clips": that "do" is the verb, not two)."""
    for found in _COUNT.finditer(text):
        before = text[:found.start()].split()
        if found.group(1).casefold() == "do" and before and before[-1].casefold() in ("bana", "nikal", "nikaal",
                                                                                      "kar", "de", "dikha"):
            continue
        return found
    return None


def _count(text: str) -> int:
    found = _count_match(text)
    if found is None:
        return 0
    word = found.group(1).casefold()
    if word.isdigit():
        return max(0, min(20, int(word)))
    return _NUMBER_WORDS.get(word) or _ROMAN_COUNTS.get(word, 0)


def _faceless_topic(text: str) -> str:
    before = _TOPIC_BEFORE.search(text)
    if before:
        topic = before.group(1)
    else:
        rest = text[_FACELESS.search(text).end():] if _FACELESS.search(text) else text
        after = _TOPIC_AFTER.search(rest)
        topic = next((group for group in after.groups() if group), "") if after else ""
    return _clean_topic(topic)


def _clean_topic(topic: str) -> str:
    """The topic without what other fields read: lengths, a style, "in ... style", make-words, links."""
    for pattern in (_LINK, _SECONDS, _MINUTES, _STYLE_WORD,
                    re.compile(r"\b(?:in\s+(?:the\s+)?\S+\s+style|style\s*:?\s*\S+)\b", re.IGNORECASE),
                    re.compile(rf"\b(?:please|banao|bana\s*do|make\s+it|{_CLIPS}|video|long)\b\s*$", re.IGNORECASE)):
        topic = pattern.sub(" ", topic)
    return " ".join(topic.split()).strip(" ,.;:!?-\"'،۔")


def skill_route(text: str) -> SkillRoute | None:
    """The skill the owner's line asks for, read by rules (no model), or None for an ordinary edit request."""
    plain = " ".join(str(text or "").split()).translate(_URDU_DIGITS)
    if not plain:
        return None
    if _FACELESS.search(plain):
        return skill_details("faceless-shorts", text)
    if _STREAM.search(plain) or (_LINK.search(plain) and re.search(rf"\b{_CLIPS}\b|شارٹ|کلپ", plain, re.IGNORECASE)):
        return skill_details("stream-clips", text)
    if _EDITOR_SKILL.search(plain) and _EDIT_WORD.search(plain):
        return skill_details("ai-video-editor", text)
    return None


def skill_details(skill: str, text: str) -> SkillRoute:
    """What the words say for ``skill`` (a SKILL_TITLES key): the topic, links, video files, "this video", how many
    clips, the length, a Faceless Shorts style. Also for the words typed in a Vidu Skills menu box."""
    if skill not in SKILL_TITLES:
        raise ValueError(f"There is no skill called {skill!r}.")
    text = " ".join(str(text or "").split())
    plain = text.translate(_URDU_DIGITS)
    links = [link.rstrip(".,;)") for link in _LINK.findall(plain)]
    files = [first or second for first, second in _VIDEO_FILE.findall(plain)]
    if skill == "faceless-shorts":
        style = _STYLE_WORD.search(plain)
        seconds = int(parse_instruction(plain).length_s) if (_SECONDS.search(plain) or _MINUTES.search(plain)) else 0
        topic = _faceless_topic(plain) if _FACELESS.search(plain) else _clean_topic(plain)
        return SkillRoute(skill, words=text, topic=topic, seconds=seconds,
                          style=f"{style.group(1)}-{style.group(2)}".casefold() if style else "")
    if skill == "ai-video-editor":
        return SkillRoute(skill, words=text, files=files, this_video=not files)
    # stream-clips
    this_video = bool(_THIS_VIDEO.search(plain)) and not links and not files
    topic = ""
    bare = _VIDEO_FILE.sub(" ", _LINK.sub(" ", plain))
    after = _STREAM_TOPIC.search(bare)
    if after:
        topic = _clean_topic(next((group for group in after.groups() if group), ""))
    if not topic and not links and not files and not this_video:  # "make 3 clips from GTA 6 streams"
        counted = _count_match(bare)
        if counted is not None:
            bare = bare[:counted.start(1)] + bare[counted.end(1):]
        topic = _clean_topic(re.sub(rf"\b{_MAKE}\b|\b{_CLIPS}\b|\b{_SOURCE}\b|\b(?:from|of|today'?s?|the|me|"
                                    r"some|biggest|best|latest)\b", " ", bare, flags=re.IGNORECASE))
    return SkillRoute("stream-clips", words=text, topic=topic, links=links, files=files, this_video=this_video,
                      count=_count(plain))


def is_skill_stop(text: str) -> bool:
    """Whether a short line asks to stop what runs ("stop", "cancel", "ruko", "band karo")."""
    text = " ".join(str(text or "").split())
    return bool(text) and len(text.split()) <= 6 and bool(_STOP_SKILL.search(text))


def describe_skill(route: SkillRoute) -> str:
    """The skill's request said back in one plain sentence."""
    if route.skill == "faceless-shorts":
        what = f"a faceless Short about \"{route.topic}\"" if route.topic else "a faceless Short"
        extras = [part for part in (f"in the {route.style} style" if route.style else "",
                                    f"{_length_words(route.seconds)} long" if route.seconds else "") if part]
        return (f"I will make {what}{''.join(', ' + part for part in extras)}{',' if extras else ''} with your "
                "Faceless Shorts skill. It comes in as a new sequence.")
    if route.skill == "stream-clips":
        count = f"{route.count} clip{'s' if route.count != 1 else ''}" if route.count else "clips"
        if route.links or route.files:
            source = "from " + ", ".join([*route.links, *(Path(path).name for path in route.files)][:3])
        elif route.this_video:
            source = "from the video on the timeline"
        else:
            source = f"from the biggest streams about \"{route.topic}\"" if route.topic else "from a stream"
        return (f"I will make {count} {source} with your Stream Clips skill. Each clip comes in as a new sequence.")
    source = ", ".join(Path(path).name for path in route.files) if route.files else "the video on the timeline"
    return (f"I will edit {source} with your AI Video Editor skill. The edited video comes in as a new sequence; "
            "the timeline stays as it is.")


# ----------------------------------------------------------------------------- the brief
@dataclass
class Moment:
    id: str
    start_ms: int
    end_ms: int
    score: int = 50                 # 0-100: how much this moment matters (rules; a Video Map's own score).
    why: str = ""
    text: str = ""                  # What is said in it ("" for a picture moment).
    keywords: list = field(default_factory=list)
    icons: list = field(default_factory=list)   # Icon tags that fit its words (motion_assets.KEYWORDS).
    faces: bool = False
    shot: bool = False              # It starts on a shot change.

    def clock(self) -> str:
        return f"{_clock(self.start_ms)}-{_clock(self.end_ms)}"


@dataclass
class EditBrief:
    kind: str
    platform: str
    duration_ms: int
    talk_share: float
    message: str
    feeling: list                   # [start, peak, end]
    moments: list                   # Every moment offered (Moment), best first.
    key_moments: list               # 3-7 moment IDs, in time order.
    hook_candidates: list           # 1-3 moment IDs, best first.
    protected: list                 # [(start_ms, end_ms, what)] on the timeline.
    style: str                      # A playbook id.
    instruction: Instruction = field(default_factory=Instruction)
    width: int = 1920
    height: int = 1080
    name: str = ""
    weak: list = field(default_factory=list)    # [(start, end)] weak stretches (black, burnt out, blurred).
    busy: list = field(default_factory=list)    # [(start, end, [3 x 3 cells not free])] from the Video Map's shots.

    def moment(self, moment_id: str):
        return next((item for item in self.moments if item.id == moment_id), None)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["instruction"] = self.instruction.to_dict()
        return data

    def text(self) -> str:
        """The brief as the model reads it: short, with an ID on everything it may pick."""
        shape = "vertical" if self.height > self.width else "landscape"
        lines = [f"VIDEO: \"{self.name}\", {KIND_WORDS.get(self.kind, self.kind)}, {self.duration_ms / 1000:.1f} s, "
                 f"{self.width} x {self.height} ({shape}), talk covers {round(100 * self.talk_share)} % of it, "
                 f"for {PLATFORM_WORDS.get(self.platform, self.platform)}.",
                 f"STYLE: {STYLE_TITLES.get(self.style, self.style)}.",
                 f"MESSAGE (default): {self.message}",
                 f"FEELING: {' -> '.join(self.feeling)}."]
        if self.instruction.text:
            lines.append(f"THE OWNER SAID: \"{self.instruction.text}\"")
        lines.append("MOMENTS (best first; choose only these IDs):")
        for item in self.moments:
            facts = [f"score {item.score}"]
            if item.faces:
                facts.append("faces")
            if item.shot:
                facts.append("shot change")
            if item.keywords:
                facts.append("key words: " + ", ".join(item.keywords))
            if item.icons:
                facts.append("icons: " + ", ".join(item.icons))
            said = f" \"{item.text[:140]}\"" if item.text else ""
            lines.append(f"{item.id} [{item.clock()}] {' | '.join(facts)}{said}" + (f" ({item.why})" if item.why
                                                                                    else ""))
        lines.append("PROTECTED (never touched): " + ("; ".join(f"{_clock(start)}-{_clock(end)} {what}"
                                                               for start, end, what in self.protected) or "none"))
        return "\n".join(lines)


def _clock(ms) -> str:
    seconds = max(0.0, int(ms) / 1000)
    return f"{int(seconds // 60)}:{seconds % 60:04.1f}"


def _get(item, name, default=None):
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def icon_tags(words) -> list[str]:
    """Icon tags that fit the words (motion_assets.KEYWORDS; Roman Urdu and Urdu too), at most three."""
    try:
        from motion_assets import KEYWORDS
    except ImportError:  # The asset library is another helper's module; without it no icon is suggested.
        return []
    found = []
    for word in words:
        for tag in KEYWORDS.get(str(word).casefold(), ()):
            if tag not in found:
                found.append(tag)
    return found[:3]


_TURN = re.compile(r"\b(but|however|lekin|magar|balke|except)\b|لیکن|مگر|بلکہ", re.IGNORECASE)
_NUMBER = re.compile(r"\d|\b(one|two|three|four|five|ten|hundred|thousand|ek|do|teen|char|panch|das|sau|hazar)\b"
                     r"|ایک|دو|تین|چار|پانچ|دس|سو|ہزار", re.IGNORECASE)


def _talk_moments(project, inputs, speech_maps=None) -> list[Moment]:
    """Moments of a talk: its sentences (two short ones joined), scored by the heat curve and the words."""
    import shorts_finder
    sentences = inputs.sentences
    if not sentences:
        return []
    signals = shorts_finder.empty_signals(inputs.duration_ms)
    if speech_maps:
        for piece in inputs.sound:
            found = speech_maps.get(piece.path) if isinstance(speech_maps, dict) else None
            if found is not None:
                shorts_finder._fill_ticks(signals, piece, found)
    heat = shorts_finder.heat_curve(sentences, signals)
    try:
        from caption_emphasis import pick_words, topic_counts
        topics = topic_counts([sentence.text for sentence in sentences])
    except ImportError:
        pick_words, topics = None, None
    groups, current = [], []
    for sentence in sentences:
        current.append(sentence)
        if current[-1].end_ms - current[0].start_ms >= 1500 or sentence.complete:
            groups.append(current)
            current = []
    if current:
        groups.append(current)
    found = []
    for group in groups:
        start, end = group[0].start_ms, group[-1].end_ms
        text = " ".join(sentence.text for sentence in group).strip()
        if end <= start or not text:
            continue
        keywords = pick_words(text, topics=topics, count=3) if pick_words else []
        score = 100 * heat.mean(start, end) if heat.curve else 50.0
        why = []
        if "?" in text or "؟" in text:
            score, _ = score + 8, why.append("a question")
        if _NUMBER.search(text):
            score, _ = score + 8, why.append("a number")
        if _TURN.search(text):
            score, _ = score + 6, why.append("a turn")
        found.append(Moment("", int(start), int(end), int(max(0, min(100, round(score)))), ", ".join(why), text,
                            list(keywords), icon_tags(keywords + text.split())))
    return found


def _picture_parts(project, store=None, cancel=None) -> list[tuple[int, int, bool]]:
    """[(start, end, starts on a shot change)] on the timeline: the shots of the picture clips (the vision store's
    cached shot changes) or parts of about PICTURE_PART_MS."""
    import polish_recipe
    parts = []
    for clip in polish_recipe.picture_clips(project):
        speed = abs(float(getattr(clip, "speed", 1.0) or 1.0))
        cuts = []
        if store is not None and callable(getattr(store, "shots", None)):
            try:
                path = project.source(clip.source_id).path
                cuts = [round(clip.start_ms + (ms - clip.in_ms) / speed) for ms in store.shots(path, cancel)]
            except Exception:  # noqa: BLE001 - parts of equal length instead
                if cancel is not None and cancel.is_set():
                    raise
                cuts = []
        edges = sorted({clip.start_ms, clip.end_ms, *(at for at in cuts if clip.start_ms < at < clip.end_ms)})
        for start, end in zip(edges, edges[1:]):
            pieces = max(1, round((end - start) / PICTURE_PART_MS))
            for index in range(pieces):
                low = start + (end - start) * index // pieces
                high = start + (end - start) * (index + 1) // pieces
                parts.append((int(low), int(high), index == 0 and start in cuts))
    return sorted(parts)


def _picture_moments(project, store=None, faces=None, cancel=None, *, grid=None) -> list[Moment]:
    """Moments of a video with little or no talk: its shots or parts, scored by sharpness and motion (when the
    store can measure frames; ``grid``: measures already read every MEASURE_STEP_MS, the nearest is used) and the
    faces seen in them."""
    parts = _picture_parts(project, store, cancel)
    measures = {}
    if grid:
        for start, end, _shot in parts:
            middle = (start + end) // 2
            measures[middle] = grid[min(grid, key=lambda at: abs(at - middle))]
    elif store is not None and callable(getattr(store, "measures", None)):
        measures = _measures_at(project, store, [(start + end) // 2 for start, end, _shot in parts], cancel)
    sharp = sorted(value.get("sharpness", 0.0) for value in measures.values()) or [0.0]
    duration = max(1, int(project.duration_ms))
    found = []
    for start, end, shot in parts:
        middle = (start + end) // 2
        seen = any(boxes for at, boxes in (faces or {}).items() if start <= at < end)
        score, why = 50.0, []
        value = measures.get(middle)
        if value is not None:
            rank = sharp.index(value.get("sharpness", 0.0)) / max(1, len(sharp) - 1)
            score += 20 * rank - 10
            motion = float(value.get("motion", 0.0) or 0.0)
            if 0.01 <= motion <= 0.25:
                score, _ = score + 8, why.append("something moves")
            if float(value.get("luma", 0.5) or 0.5) < 0.06:
                score, _ = score - 30, why.append("dark")
        if seen:
            score, _ = score + 15, why.append("people")
        if shot:
            score, _ = score + 5, why.append("a new shot")
        if start < 1000:
            score -= 8  # The opening is usually the setup, not the best image.
        if start >= duration * 2 / 3:
            score += 4  # The payoff tends to come late.
        found.append(Moment("", start, end, int(max(0, min(100, round(score)))), ", ".join(why), faces=seen,
                            shot=shot))
    return found


def _measures_at(project, store, times, cancel=None) -> dict[int, dict]:
    """{timeline ms: frame measure} through the store (cached per file)."""
    import polish_recipe
    wanted: dict = {}
    for at in times:
        shown = polish_recipe._picture_at(project, at)
        if shown is not None:
            wanted.setdefault(shown[0], []).append((at, shown[1]))
    found = {}
    for path, pairs in wanted.items():
        try:
            measured = store.measures(path, [source_ms for _at, source_ms in pairs], cancel)
        except Exception:  # noqa: BLE001 - no measures: the moments are scored without them
            if cancel is not None and cancel.is_set():
                raise
            continue
        for at, source_ms in pairs:
            value = measured.get(source_ms)
            if value is None and measured:
                value = measured[min(measured, key=lambda key: abs(int(key) - source_ms))]
            if value is not None:
                found[at] = value
    return found


SAMPLE_STEP_MS = 500  # As video_map.SAMPLE_MS: the Video Map's decode files a 360 px sample this often.


def sample_measures(project, store, times, cancel=None, step: int = SAMPLE_STEP_MS) -> dict[int, dict]:
    """{timeline ms: frame measure} from the cached samples (vision.VisionStore.frames at its 360 px height, source
    times on the ``step`` grid; the motion against the next sample): the Video Map's one decode filed them, so
    nothing is decoded again. A file without samples is read once, BATCH frames a call."""
    import polish_recipe
    import vision
    wanted: dict = {}
    for at in times:
        shown = polish_recipe._picture_at(project, at)
        if shown is not None:
            snapped = int(round(shown[1] / step) * step)
            wanted.setdefault(shown[0], []).append((at, snapped))
    found = {}
    for path, pairs in wanted.items():
        sources = sorted({snapped for _at, snapped in pairs} | {snapped + step for _at, snapped in pairs})
        try:
            frames = dict(zip(sources, store.frames(path, sources, cancel=cancel)))
        except Exception:  # noqa: BLE001 - no measures: the moments are scored without them
            if cancel is not None and cancel.is_set():
                raise
            continue
        for at, snapped in pairs:
            try:
                found[at] = vision._measure(frames[snapped], frames.get(snapped + step))
            except Exception:  # noqa: BLE001 - one unreadable sample is left out
                continue
    return found


def weak_stretches(project, store, min_ms: int, cancel=None, *, measures=None) -> list[tuple[int, int]]:
    """Timeline stretches of at least ``min_ms`` whose frames are weak (black, burnt out or much blurrier than the
    rest of the video), measured every MEASURE_STEP_MS (``measures``: already read on that grid); [] without a
    store or measures."""
    duration = int(project.duration_ms)
    times = list(range(MEASURE_STEP_MS // 2, duration, MEASURE_STEP_MS))
    if measures is None:
        if store is None or min_ms <= 0 or not callable(getattr(store, "measures", None)):
            return []
        measures = _measures_at(project, store, times, cancel)
    if min_ms <= 0:
        return []
    if len(measures) < 4:
        return []
    sharpness = sorted(float(value.get("sharpness", 0.0) or 0.0) for value in measures.values())
    middle = sharpness[len(sharpness) // 2]
    weak, run = [], None
    for at in times:
        value = measures.get(at)
        bad = value is not None and (float(value.get("luma", 0.5) or 0.5) < 0.05
                                     or float(value.get("clipped", 0.0) or 0.0) > 0.5
                                     or float(value.get("sharpness", 0.0) or 0.0) < 0.35 * middle)
        low, high = at - MEASURE_STEP_MS // 2, min(duration, at + MEASURE_STEP_MS // 2)
        if bad:
            run = (run[0], high) if run else (low, high)
        elif run:
            weak.append(run)
            run = None
    if run:
        weak.append(run)
    return [(start, end) for start, end in weak if end - start >= min_ms]


def _from_map(video_map) -> tuple[list[Moment], list, str, float | None]:
    """(moments, protected, kind, talk share) read from a Video Map (see the module's docstring); empty parts when
    the map does not have them."""
    moments = []
    for index, item in enumerate(_get(video_map, "moments", None) or []):
        try:
            start, end = int(_get(item, "start_ms")), int(_get(item, "end_ms"))
        except (TypeError, ValueError):
            continue
        if end <= start:
            continue
        keywords = [str(word) for word in (_get(item, "keywords", None) or [])][:4]
        text = str(_get(item, "text", "") or "")
        moments.append(Moment(str(_get(item, "id", "") or f"M{index + 1}"), start, end,
                              int(max(0, min(100, round(float(_get(item, "score", 50) or 50))))),
                              str(_get(item, "why", "") or ""), text, keywords,
                              list(_get(item, "icons", None) or icon_tags(keywords + text.split())),
                              bool(_get(item, "faces", False)), bool(_get(item, "shot", False))))
    protected = []
    for item in _get(video_map, "protected", None) or []:
        try:
            start, end = int(_get(item, "start_ms", item[0] if isinstance(item, (list, tuple)) else 0)), \
                int(_get(item, "end_ms", item[1] if isinstance(item, (list, tuple)) else 0))
        except (TypeError, ValueError, IndexError):
            continue
        what = item[2] if isinstance(item, (list, tuple)) and len(item) > 2 else str(_get(item, "what", "") or "")
        protected.append((start, end, what or "protected"))
    share = _get(video_map, "talk_share", None)
    return moments, protected, str(_get(video_map, "kind", "") or ""), (float(share) if share is not None else None)


def _overlaps(start, end, ranges) -> bool:
    return any(start < high and low < end for low, high, *_rest in ranges)


def choose_style(kind: str, instruction: Instruction) -> str:
    """The playbook for the video: the instruction's style when it names one; motion graphics asked for (or "heavy"
    graphics) -> Motion-Graphics Edit; otherwise by kind (a long talk: Calm Bayan; a short talk: Reminder Short; a
    recitation: Quiet Reflection; a calm family clip: Quiet Reflection; else Warm Family)."""
    if instruction.style == "motion_graphics" and kind == "bayan_short":
        return "talking_head_motion_short"  # A talk Short with motion graphics: the owner's training style.
    if instruction.style in STYLE_IDS:
        return instruction.style
    if instruction.graphics == "heavy" and kind == "bayan_short":
        return "talking_head_motion_short"  # A talk Short with motion graphics: the owner's training style.
    if instruction.graphics == "heavy":
        return "motion_graphics"
    if kind == "bayan_long":
        return "calm_bayan"
    if kind == "bayan_short":
        return "reminder_short"
    if kind == "recitation":
        return "quiet_reflection"
    if kind == "motion_explainer":
        return "motion_graphics"
    if instruction.energy == "calm" and instruction.mood != "warm":
        return "quiet_reflection"
    return "warm_family"


MESSAGES = {"family_moment": "Time together at home is a blessing.",
            "bayan_long": "The talk's lesson, in the speaker's own words.",
            "bayan_short": "One clear lesson from the talk.",
            "recitation": "A calm moment with the words of the recitation.",
            "motion_explainer": "One idea, explained clearly.",
            "other": "The best of this video, clearly shown."}
FEELINGS = {"warm": ["calm", "warm joy", "gratitude"], "joyful": ["light", "joy", "smiles"],
            "serious": ["attention", "reflection", "resolve"]}
KIND_FEELINGS = {"family_moment": ["calm", "warm joy", "gratitude"], "bayan_long": ["attention", "reflection",
                                                                                      "resolve"],
                 "bayan_short": ["curiosity", "understanding", "resolve"], "recitation": ["stillness", "awe", "peace"],
                 "motion_explainer": ["curiosity", "clarity", "confidence"], "other": ["interest", "joy", "warmth"]}


def build_brief(project, instruction: Instruction | None = None, *, video_map=None, store=None, faces=None,
                speech_maps=None, cancel=None) -> EditBrief:
    """The brief for the open sequence (no model; see the module's docstring). ``store``: a vision store (shots,
    frame measures); ``faces``: {timeline ms: [boxes]} (polish_recipe.face_map); ``speech_maps``: {path: speech
    map} for the talk's loudness."""
    import polish_recipe
    import shorts_finder
    instruction = instruction or Instruction()
    duration = int(project.duration_ms)
    inputs = shorts_finder.gather(project)
    protected = [(int(start), int(end), str(what)) for start, end, what in inputs.protected]
    moments, kind, share = [], "", None
    if isinstance(video_map, dict) and "shots" in video_map and "segments" in video_map:
        video_map = eyes_map(video_map, project)  # Helper EYES's map (video_map.build), on the timeline.
    if video_map is not None:
        moments, mapped, kind, share = _from_map(video_map)
        protected = sorted(set(protected) | set(mapped))
    # The transcript's own words count too: a Video Map whose segments carry no text must not turn a talk into a
    # picture video (EVAL, 16 Nov: a 45 s Short of a talk was then cut as pictures and every cut was refused).
    share = max(float(share or 0.0), polish_recipe.word_share(project))
    talk = share >= LITTLE_TALK
    grid = {}  # Frame measures every MEASURE_STEP_MS, read once: the moments' scores and the weak stretches.
    if not talk and store is not None and callable(getattr(store, "frames", None)):
        grid = sample_measures(project, store, list(range(MEASURE_STEP_MS // 2, duration, MEASURE_STEP_MS)), cancel)
    if not moments:
        moments = (_talk_moments(project, inputs, speech_maps) if talk else
                   _picture_moments(project, store, faces, cancel, grid=grid))
    if not moments and duration > 0:  # Nothing measured at all: equal parts.
        step = max(1000, min(PICTURE_PART_MS, duration // MIN_MOMENTS or duration))
        moments = [Moment("", start, min(duration, start + step)) for start in range(0, duration, step)]
    if faces and talk:
        for item in moments:
            item.faces = any(boxes for at, boxes in faces.items() if item.start_ms <= at < item.end_ms)
    # Never a protected part: it is named, never chosen.
    moments = [item for item in moments if not _overlaps(item.start_ms, item.end_ms, protected)]
    moments.sort(key=lambda item: (-item.score, item.start_ms))
    for index, item in enumerate(moments, 1):
        if not item.id or video_map is None:
            item.id = f"M{index}"
    vertical = project.height > project.width
    kind = kind if kind in KINDS else _kind(instruction, talk, duration, vertical, project)
    platform = instruction.platform or ("shorts" if vertical else "youtube_long")
    count = max(MIN_MOMENTS, min(MAX_MOMENTS, round(duration / 6000) or MIN_MOMENTS))
    key = sorted(moments[:count], key=lambda item: item.start_ms)
    hooks = [item.id for item in moments[:3]]
    feeling = FEELINGS.get(instruction.mood) or KIND_FEELINGS.get(kind, KIND_FEELINGS["other"])
    weak = weak_stretches(project, None, 1000, cancel, measures=grid) if grid else []
    return EditBrief(kind, platform, duration, round(float(share), 3), MESSAGES.get(kind, MESSAGES["other"]),
                     list(feeling), moments, [item.id for item in key], hooks, protected,
                     choose_style(kind, instruction), instruction, int(project.width), int(project.height),
                     str(getattr(project, "name", "")), weak,
                     list(video_map.get("busy") or []) if isinstance(video_map, dict) else [])


def eyes_map(vmap: dict, project) -> dict:
    """Helper EYES's Video Map (video_map.build: one media file, source ms; moments with "score" 0-1, "why" words,
    the shots and segments they cover) as the brief's map on the timeline: moments with their words (the segments'
    text), whether a face is seen and whether they start on a shot change; the protected spans; the talk share from
    its segments."""
    import polish_recipe
    path = str((vmap.get("media") or {}).get("path") or "")
    clip = next((item for item in polish_recipe.picture_clips(project)
                 if str(project.source(item.source_id).path) == path), None)
    if clip is None:
        return {}
    speed = abs(float(getattr(clip, "speed", 1.0) or 1.0))

    def on_timeline(ms):
        return int(round(clip.start_ms + (int(ms) - clip.in_ms) / speed))
    shots = {shot["id"]: shot for shot in vmap.get("shots") or []}
    segments = {segment["id"]: segment for segment in vmap.get("segments") or []}
    starts = {int(shot["start_ms"]) for shot in shots.values()}
    moments = []
    for item in vmap.get("moments") or []:
        start, end = on_timeline(item["start_ms"]), on_timeline(item["end_ms"])
        if end <= clip.start_ms or start >= clip.end_ms:
            continue
        text = " ".join(str(segments[key].get("text") or "") for key in item.get("segments") or [] if key in segments)
        moments.append({"id": item.get("id", ""), "start_ms": max(clip.start_ms, start),
                        "end_ms": min(clip.end_ms, end), "score": 100 * float(item.get("score") or 0),
                        "why": ", ".join(item.get("why") or []), "text": text.strip(),
                        "faces": any(shots.get(key, {}).get("faces") for key in item.get("shots") or []),
                        "shot": int(item["start_ms"]) in starts})
    if not moments:  # No signal varied (a silent clip, no picture model): the map's own shots, in parts.
        duration_ms = max(1, int(project.duration_ms))
        for shot in vmap.get("shots") or []:
            low, high = on_timeline(shot["start_ms"]), on_timeline(shot["end_ms"])
            low, high = max(clip.start_ms, low), min(clip.end_ms, high)
            pieces = max(1, round((high - low) / PICTURE_PART_MS))
            for index in range(pieces):
                start = low + (high - low) * index // pieces
                end = low + (high - low) * (index + 1) // pieces
                score = 50 + 15 * bool(shot.get("faces")) + 10 * float(shot.get("novelty") or 0)
                score += (5 if index == 0 and start > clip.start_ms else 0) - (8 if start < 1000 else 0)
                score += 4 if start >= duration_ms * 2 / 3 else 0
                why = ", ".join(part for part in ("people" if shot.get("faces") else "",
                                                  str(shot.get("description") or "")) if part)
                moments.append({"id": "", "start_ms": start, "end_ms": end, "score": score, "why": why,
                                "text": "", "faces": bool(shot.get("faces")), "shot": index == 0})
    protected = [(on_timeline(span[0] if isinstance(span, (list, tuple)) else span.get("start_ms", 0)),
                  on_timeline(span[1] if isinstance(span, (list, tuple)) else span.get("end_ms", 0)), "protected")
                 for span in vmap.get("protected") or []]
    # Where text may go: per shot, the 3 x 3 cells that are NOT in its free areas (faces grown for the body, text,
    # busy edges - over the whole shot), for the graphics' places (edit_compile).
    try:
        from video_map import REGIONS
    except ImportError:
        REGIONS = ()
    regions = dict(REGIONS)
    busy = []
    for shot in vmap.get("shots") or []:
        free = {cell for name in shot.get("free") or [] for cell in regions.get(name, ())}
        busy.append((on_timeline(shot["start_ms"]), on_timeline(shot["end_ms"]),
                     [cell for cell in range(9) if cell not in free]))
    duration = int((vmap.get("media") or {}).get("duration_ms") or 0)
    spoken = sum(max(0, int(segment["end_ms"]) - int(segment["start_ms"])) for segment in segments.values()
                 if str(segment.get("text") or "").strip())
    return {"moments": moments, "protected": protected, "busy": busy,
            "talk_share": min(1.0, spoken / duration) if duration else None}


def _kind(instruction: Instruction, talk: bool, duration: int, vertical: bool, project) -> str:
    """The video's kind: the instruction's hint first, then what was measured."""
    hint = instruction.kind
    if hint in KINDS:
        return hint
    if hint == "bayan" or talk:
        short = vertical or duration <= SHORT_TALK_MS or instruction.platform == "shorts"
        return "bayan_short" if short else "bayan_long"
    return "family_moment"


def uses_playbook(goal: str, project, instruction: Instruction | None) -> bool:
    """Whether Complete Edit plans through the brief and a playbook (edit_compile) instead of the goal's prompt:
    a goal of BRAIN_GOALS (Polish, captions, a Short - chosen in the list or named by the words), or any goal when
    the words name a style (one of ours or a taught one) or ask for motion graphics. A goal the words name outside
    BRAIN_GOALS (clean talk, documentary, podcast) keeps its own planner."""
    instruction = instruction or Instruction()
    if instruction.goal:
        return instruction.goal in BRAIN_GOALS
    if goal in BRAIN_GOALS:
        return True
    return bool(instruction.style or instruction.taught or instruction.graphics == "heavy")


# The goals the brain plans by itself (VALIDATE-M, 15 November: the goal prompts gave 0 valid steps for a Short and
# for captions on qwen3.5:4b). "Clean a talk" keeps its planner unless the words name a style (question 184).
BRAIN_GOALS = ("polish", "captions", "daily_short")


# ----------------------------------------------------------------------------- the start question's defaults
# One click instead of typing (the owner, 15 November: "do I have to write every time?"): (button, the words it puts
# in the line). The words go through parse_instruction like typed ones.
QUICK_CHOICES = (("Motion graphics", "motion graphics"), ("Warm family", "warm family"),
                 ("Calm Bayan", "calm bayan"), ("Reminder Short", "reminder short for Shorts"),
                 ("Simple captions", "simple captions"))
MEMORY_FILE = "edit_brain_choices.json"


def quick_kind(project) -> str:
    """The video's kind for the start question, from cheap facts only (no media is read): a transcript covering
    LITTLE_TALK or more, or speech sound with no transcript yet, is a talk (short when vertical or up to
    SHORT_TALK_MS); anything else is a family / picture moment."""
    import polish_recipe
    try:
        share = polish_recipe.word_share(project)
        duration = int(project.duration_ms)
        vertical = project.height > project.width
        sound = any(getattr(project.source(clip.source_id), "has_audio", False) and
                    not getattr(project.source(clip.source_id), "transcript_words", None)
                    for clip in project.clips if not getattr(clip, "is_group", False))
    except (AttributeError, KeyError, TypeError, ValueError):
        return "other"
    if share >= LITTLE_TALK or (share == 0 and sound and polish_recipe.picture_clips(project)
                                and duration > 30_000):
        return "bayan_short" if vertical or duration <= SHORT_TALK_MS else "bayan_long"
    return "family_moment"


def auto_sentence(kind: str) -> str:
    """What an empty line does, in one plain sentence (the style choose_style picks for the kind)."""
    style = choose_style(kind, Instruction())
    seen = f"Empty: Cutroom decides from the video. It looks like {KIND_WORDS.get(kind, 'a video')}"
    if kind in ("bayan_long", "bayan_short"):  # A talk keeps the goal's own planner (question 184).
        return (f"{seen}, so it cleans the talk (long pauses, false starts). Click {STYLE_TITLES[style]} for that "
                "style.")
    return f"{seen}, so it makes a {STYLE_TITLES[style]} edit."


class InstructionMemory:
    """The owner's last words per kind of video (<data>/edit_brain_choices.json): shown in the line next time, so his
    last choice is that kind's default. Unreadable or missing: nothing remembered."""

    def __init__(self, data_dir):
        from pathlib import Path
        self.path = Path(data_dir) / MEMORY_FILE

    def _read(self) -> dict:
        import json
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def get(self, kind: str) -> str | None:
        """The words last used for ``kind`` ("" when he left the line empty), or None when never chosen."""
        value = self._read().get(kind)
        return " ".join(value.split()) if isinstance(value, str) else None

    def remember(self, kind: str, words: str) -> None:
        import json
        data = self._read()
        data[kind] = " ".join(str(words or "").split())[:300]
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass  # Not remembered this time; the edit goes on.


__all__ = ["EditBrief", "Instruction", "InstructionMemory", "KINDS", "Moment", "PLATFORMS", "QUICK_CHOICES", "RULES",
           "SKILL_TITLES", "STYLE_IDS", "STYLE_TITLES", "SkillRoute", "ask_instruction", "auto_sentence",
           "build_brief", "choose_style", "describe", "describe_skill", "icon_tags", "instruction_schema",
           "is_skill_stop", "merge_answer", "needs_model", "parse_instruction", "quick_kind", "skill_details",
           "skill_route",
           "uses_playbook", "weak_stretches"]
