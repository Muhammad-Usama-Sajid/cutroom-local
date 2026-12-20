"""The Highlight and hook finder: the Shorts inside a long video (plan version 2, Phase C, the new module "Highlight
and hook finder"; the owner's decisions R17, R18, X2 and X7 of 12 November 2026).

    gather(project)              what the open sequence says, read on the window's thread: the transcript as
                                 whole sentences on timeline time, the protected parts, the talk's sound clips
    measure(inputs)              the slow part, on a worker thread: each recording's speech map (speech_map.py:
                                 pauses and loudness) and its picture changes (planner.scene_changes)
    find_candidates(inputs, signals)
                                 the Shorts WITHOUT a model: topic boundaries from the words (lexical cohesion, as
                                 TextTiling) and the long pauses, a heat curve from loudness, speech rate and
                                 picture changes, edges on whole sentences, 20-60 s long (up to LONGEST_S). Each
                                 candidate: start, end, a short title, why (plain words), a heat score 0-100.
    rank_candidates(...)         a small model on this PC shortlists, the model of the video's Shorts ranking ranks
                                 the best 6-10 (ranking_providers: RANK_TASK, the video's Local / Paid / Mixed mode,
                                 consent and the budget for a paid one). Without a model the heat score ranks, and
                                 the note says so.
    make_shorts(editor, chosen)  each chosen candidate becomes a NEW 9:16 sequence of the same project, made from
                                 the main edit (X2): its clips reference the original footage, the main edit stays
                                 exactly as it was, one undo step per Short. A Short that covers only part of a
                                 recitation is STRETCHED to hold all of it when it stays within the longest length,
                                 else the recitation is left out completely and its note says why (hold_whole; the
                                 owner's answer to question 48 of 14 November).
    posting_note(...)            each made Short's posting note (the Nafay 3D study, row 17): its title, a caption
                                 of 1-2 sentences, 3-6 hashtags and why it works. The ranking model writes the
                                 caption and hashtags in the same call; without a model (or with a bad answer) they
                                 come from the Short's own words. An Islamic video's note has no music or trend tag
                                 and never names a verse or hadith the passage does not say; a recitation's words are
                                 never quoted. save_posting_notes keeps them as the Publishing extension's options
                                 of the Short's sequence (only empty fields; publishing.sequence_options).

The fidelity gate (R17: faithful meaning first, the hook second; no anger or controversy scoring) is applied to
every candidate before it is shown: a candidate never cuts into a protected part (recitation, quotations: Media >
Protected ranges; in a transcript that is mostly in Latin letters, a sentence in Arabic letters counts too), never
ends in the middle of a sentence or of a quotation, and is left out when its first sentence leans on one it leaves
out ("this", "that is why", "and", "but" ...); the window that starts one sentence earlier is still a candidate.

HOOK FOR THE CRITIC: fidelity_check(project, start_ms, end_ms) gives the same verdict for any timeline range, as a
list of plain sentences ([] = faithful). The fuller Shorts check of the critic (agent_runtime / rules_engine, another
helper's work) can call it for a Daily Short's passage.

The 9:16 frame: Auto Edit's Daily Short framing (auto_plan._prepare_derived: the sequence becomes 1080x1920 and every
picture fills it, centred). Following a face stays the work of Editing Tools > Reframe for Vertical / Shorts, which
lives in the window and cannot be called from here.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import re
import statistics
import uuid

MIN_S, MAX_S, LONGEST_S = 20, 60, 90   # A Short's length: 20-60 s; the dialog's setting goes up to 90 s.
MAX_CANDIDATES = 20       # Candidates shown (they never overlap).
FOR_MODEL = 20            # At most this many go to the shortlisting model ...
SHORTLIST_SIZE = 12       # ... which keeps this many for the ranking model ...
RANK_RANGE = (6, 10)      # ... which ranks the best 6-10.
SHORTLIST_TASK = "shorts_shortlist"  # Not in ai_budget.MIXED_PAID: in Mixed it runs on this PC.
TICK_MS = 100             # The heat curve's step.
HANDLE_MS = 150           # Room kept before the first word and after the last (as auto_plan.HANDLE_MS).
LONG_PAUSE_MS = 1500      # A pause this long between sentences hints at a new topic.
SENTENCE_PAUSE_MS = 400   # A transcript without full stops: a sentence ends at a pause this long ...
SENTENCE_CAP_MS = 12000   # ... or after this long.
BLOCK_SENTENCES = 4       # TextTiling's block: the words of 4 sentences on each side of a gap are compared.
MIN_TOPIC_MS = 15000      # Two topic boundaries closer than this: the weaker one is dropped.
SCENE_SOURCE_LIMIT_MS = 30 * 60 * 1000  # Picture changes are looked for only in recordings up to 30 minutes.
WEIGHTS = {"loud": 0.45, "rate": 0.35, "scene": 0.20}  # The heat curve's parts.
CLIP_TEXT_FOR_MODEL = 1500  # Characters of a candidate's transcript a model reads.

TERMINAL = re.compile(r"[.!?۔؟…][\"'”’)\]»]*\s*$")
WORDS = re.compile(r"\w+")
ARABIC = re.compile(r"[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]")
LATIN = re.compile(r"[A-Za-zÀ-ɏ]")
# A first sentence that starts like this leans on the sentence before it (R17).
DEPENDENT_OPENINGS = (
    "that is why", "that's why", "this is why", "and so", "because of this", "because of that", "as i said",
    "like i said", "as mentioned", "is liye", "isi liye", "is wajah se", "اس لیے", "اسی لیے", "اس وجہ سے")
DEPENDENT_FIRST_WORDS = {
    "this", "that", "these", "those", "it", "they", "he", "she", "him", "them", "which", "therefore", "hence",
    "thus", "and", "but", "or", "because", "also", "then", "aur", "lekin", "magar", "kyunke", "kyunki", "yeh",
    "woh", "phir", "اور", "لیکن", "مگر", "کیونکہ", "یہ", "وہ", "پھر"}
STOPWORDS = {
    "the", "and", "for", "are", "but", "not", "you", "all", "any", "can", "had", "her", "was", "one", "our", "out",
    "has", "him", "his", "how", "its", "may", "new", "now", "see", "two", "who", "did", "get", "she", "too", "use",
    "that", "this", "with", "have", "from", "they", "will", "would", "there", "their", "what", "about", "which",
    "when", "make", "like", "time", "just", "know", "take", "into", "your", "some", "could", "them", "than", "then",
    "look", "only", "come", "over", "also", "back", "after", "well", "even", "want", "because", "these", "give",
    "most", "very", "were", "been", "being", "said", "says", "say", "does", "doing", "here", "where", "those",
    "more", "much", "such", "every", "should", "really", "going", "thing", "things", "people", "yes", "okay",
    "hai", "hain", "aur", "kya", "nahi", "nahin", "bhi", "tha", "thi", "the", "hum", "aap", "unhon", "unho", "yeh",
    "woh", "jab", "tab", "kar", "karo", "karna", "raha", "rahe", "rahi", "gaya", "gayi", "liye", "wala", "wali",
    "ہے", "ہیں", "اور", "کے", "کی", "کا", "کو", "سے", "میں", "بھی", "نہیں", "تھا", "تھی", "یہ", "وہ", "جو", "کہ",
    "پر", "ہم", "آپ", "کر", "لیے", "تو", "ہو", "گیا", "رہے"}
FILLER_OPENINGS = ("so ", "um ", "uh ", "well ", "okay ", "ok ", "now ")

RANK_SYSTEM = """You choose Shorts (vertical clips under 90 seconds) from a long talk for Cutroom, a video editor.
Each candidate is one passage of the talk, with its transcript. Judge in this order:
1. Faithful meaning first: the passage must stand on its own and must not misrepresent the speaker. Nothing that
   needs the sentences before it, no verse, hadith or quotation cut short, nothing that means something else when
   heard alone. A passage that fails this is never chosen, however striking.
2. The hook second: a clear, strong first line in the first 3 seconds (a question, a promise, a striking fact, a
   story's turn), then one idea and a satisfying end.
Never prefer anger, controversy, mockery or outrage. In an Islamic talk keep the etiquette of a Bayan: verses and
hadith complete and calm. Answer only with the JSON asked for."""

# ----- the posting note of a made Short (study row 17): title, caption, hashtags, why it works
ISLAMIC_NOTE_RULE = (" This is an Islamic talk: no music or trend hashtags, and never name a verse, a surah or a "
                     "hadith that the passage itself does not say.")
CAPTION_CHARS = 180             # The offline caption: one or two sentences, at most this long.
MODEL_CAPTION_CHARS = 240       # A model's caption longer than this is not used.
HASHTAG_RANGE = (3, 6)          # A note has 3-6 hashtags (fewer only when the passage has fewer telling words).
OFFLINE_HASHTAGS = 5
# Tags never given to an Islamic video's Short (decisions R15, Q14, 68: no ordinary music; no trend bait).
MUSIC_TAGS = {
    "music", "musics", "song", "songs", "beat", "beats", "remix", "lofi", "edm", "rap", "hiphop", "dance", "dj",
    "trending", "trend", "trends", "viral", "fyp", "foryou", "foryoupage", "explore", "explorepage", "tiktokmusic",
    "musically", "playlist", "bass", "trap", "gaana", "gana", "naach", "گانا", "موسیقی", "میوزک"}
# A caption or tag that names one of these must find it in the passage itself: no invented Quran or hadith reference.
REFERENCE_WORDS = (
    "surah", "surat", "sura", "ayah", "ayat", "aayat", "quran", "hadith", "hadees", "hadis", "bukhari", "tirmidhi",
    "abudawud", "nasai", "ibnmajah", "muwatta", "sahih", "سورة", "سورہ", "آیت", "قرآن", "حدیث", "بخاری", "ترمذی")
VERSE_NUMBER = re.compile(r"\d{1,3}\s*[:：]\s*\d{1,3}")
# Words that never make a hashtag, besides STOPWORDS: fillers and words that say nothing alone.
HASHTAG_FILLERS = {
    "um", "umm", "uh", "hmm", "okay", "yeah", "actually", "basically", "literally", "right", "something", "anything",
    "everything", "nothing", "someone", "everyone", "today", "tell", "told", "let", "lets", "got", "gonna", "wanna",
    "many", "good", "great", "little", "big", "way", "day", "think", "thought", "mean", "means", "kind", "sort",
    "lot", "lots", "maybe", "still", "again", "always", "never", "why", "whom", "whose", "each", "other", "another",
    "same", "own", "first", "last", "next", "else", "ever", "must", "shall", "might", "cannot", "isn", "don",
    "didn", "doesn", "aren", "wasn", "weren", "won", "ain", "teaches", "teach", "talk", "talks", "talking", "tells",
    "through", "without", "within", "between", "before", "under", "while", "during", "against", "among", "upon",
    "onto", "toward", "towards", "across", "around", "until", "since", "though", "although", "unless", "whether",
    "either", "neither", "whatever", "whenever", "somebody", "everybody", "nobody", "myself", "yourself",
    "himself", "herself", "itself", "ourselves", "themselves", "able", "put", "puts", "makes", "made", "came",
    "goes", "went", "gone", "gets", "getting", "took", "taken", "gave", "given", "keep", "keeps", "kept", "seen",
    "saw", "looks", "need", "needs", "want", "wants",
    "main", "mein", "ke", "ki", "ka", "ko", "se", "par", "pe", "ye", "wo", "jo", "koi", "kuch", "sab", "ap",
    "apne", "apni", "apna", "hota", "hoti", "hote", "hua", "hui", "hue", "kia", "kiya", "karte", "karti", "ab",
    "tak", "agar", "toh", "na", "sirf", "bohat", "bahut", "bohot", "itna", "jaise", "waise", "kaise", "kyun",
    "kyon", "kahan", "yahan", "wahan", "hamare", "hamari", "tum", "tumhare", "unka", "unki", "inka", "inki",
    "iske", "uske", "iski", "uski", "isliye", "lekin", "magar", "phir",
    "اپنے", "اپنی", "کوئی", "کچھ", "سب", "اب", "جب", "تک", "پھر", "اگر", "نہ", "صرف", "بہت", "ایک", "گے", "گی",
    "گا", "والے", "والی", "ہوتا", "ہوتی", "ہوتے", "کیا", "کرتے", "کرتی", "کرتا", "ہوا", "ہوئی", "کرنا", "رہا",
    "رہی", "ان", "اس", "جس", "کس",
    "یہاں", "وہاں", "ہمارے", "ہماری", "تم", "تھے", "ہوں", "دیا", "لیا", "کرو", "لیکن", "مگر", "کیونکہ"}
# Where the posting notes go: the Publishing extension's per-sequence options under Cutroom's data folder (the
# extension reads them with publishing.sequence_options; the same file and format).
POSTING_FOLDER = ("extensions-data", "publishing")
POSTING_FILE = "sequence_options.json"
POSTING_FORMAT = "cutroom-publish-sequence-options"
POSTING_FIELDS = ("title", "description", "hashtags")


# ----------------------------------------------------------------------------- the inputs (window's thread)
@dataclass
class Sentence:
    start_ms: int
    end_ms: int
    text: str
    complete: bool = True   # Ends with a full stop (or, without any in the transcript, at a pause).

    @property
    def words(self) -> int:
        return len(self.text.split())


@dataclass
class Piece:
    """A clip of a recording on the timeline: the timeline span it fills and where it reads the recording."""
    path: str
    name: str
    start_ms: int
    duration_ms: int
    in_ms: int
    speed: float
    source_ms: int

    def timeline(self, source_ms: float) -> int | None:
        """The timeline ms where this clip shows ``source_ms`` of its recording (None: not in the clip)."""
        local = (source_ms - self.in_ms) / (self.speed or 1.0)
        return round(self.start_ms + local) if 0 <= local < self.duration_ms else None


@dataclass
class Inputs:
    sentences: list[Sentence]
    punctuated: bool
    protected: list[tuple[int, int, str]]   # Timeline ranges a Short shows whole or not at all, with what they are.
    sound: list[Piece]                      # The talk's sound (clips with a transcript and their sound on).
    pictures: list[Piece]                   # Picture clips (for picture changes).
    cuts: list[int]                         # The main edit's own picture cuts, on timeline ms.
    duration_ms: int
    sequence_name: str = ""


def _clock(ms) -> str:
    seconds = max(0, int(round(ms / 1000)))
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"


def timeline_cues(project) -> list[tuple[int, int, str]]:
    """The words of the clips on the timeline as (start ms, end ms, text) on timeline time - what
    auto_plan.timeline_transcript writes as text, kept as numbers."""
    rows = []
    for clip in project.clips:
        source = project.source(clip.source_id)
        if (clip.is_group or not clip.enabled or not getattr(source, "transcript", None)
                or not getattr(clip, "sound", True)):
            continue
        rate = clip.speed or 1.0
        for cue in source.transcript:
            start, end, text = cue[0], cue[1], str(cue[2])
            if end <= clip.in_ms or start >= clip.in_ms + clip.duration_ms * rate or not text.strip():
                continue
            at = clip.start_ms + max(0, start - clip.in_ms) / rate
            until = clip.start_ms + min(clip.duration_ms * rate, end - clip.in_ms) / rate
            rows.append((round(at), round(until), " ".join(text.split())))
    rows.sort()
    return rows


def _script(text: str) -> str:
    arabic, latin = _script_share(text)
    return "" if not arabic and not latin else ("arabic" if arabic >= latin else "latin")


def sentences_from_cues(cues) -> tuple[list[Sentence], bool]:
    """(sentences, punctuated): the cues joined into whole sentences. With full stops in the transcript a sentence
    ends at one, and where the writing changes between Arabic and Latin letters (a verse inside an English talk);
    a sentence longer than 30 s is cut and marked incomplete. Without full stops a sentence ends at a pause of
    SENTENCE_PAUSE_MS or after SENTENCE_CAP_MS."""
    rows = [row for row in cues if row[2].strip()]
    if not rows:
        return [], False
    ends = sum(1 for row in rows if TERMINAL.search(row[2]))
    punctuated = ends >= max(2, len(rows) // 10)
    sentences, current = [], []

    def close(complete: bool) -> None:
        if current:
            sentences.append(Sentence(current[0][0], max(row[1] for row in current),
                                      " ".join(row[2] for row in current), complete))
            current.clear()
    for index, row in enumerate(rows):
        current.append(row)
        following = rows[index + 1] if index + 1 < len(rows) else None
        length = row[1] - current[0][0]
        if punctuated:
            if TERMINAL.search(row[2]) or (following is not None and _script(row[2]) and _script(following[2])
                                           and _script(row[2]) != _script(following[2])):
                close(True)
            elif length >= 30000:
                close(False)
        elif following is None or following[0] - row[1] >= SENTENCE_PAUSE_MS or length >= SENTENCE_CAP_MS:
            close(True)
    close(not punctuated or bool(TERMINAL.search(rows[-1][2])))
    return sentences, punctuated


def _script_share(text: str) -> tuple[int, int]:
    return len(ARABIC.findall(text)), len(LATIN.findall(text))


def quotation_ranges(sentences) -> list[tuple[int, int, str]]:
    """In a transcript mostly in Latin letters (English, Roman Urdu), the sentences mostly in Arabic letters: a
    verse, a hadith or a dua that nobody marked as protected yet."""
    arabic, latin = (sum(part) for part in zip(*(_script_share(s.text) for s in sentences))) if sentences else (0, 0)
    if not arabic or arabic >= 0.3 * (arabic + latin):
        return []
    found = []
    for sentence in sentences:
        letters, plain = _script_share(sentence.text)
        if letters and letters >= plain:
            found.append((sentence.start_ms, sentence.end_ms, "Arabic words (a verse or a quotation)"))
    return found


def gather(project) -> Inputs:
    """Everything the finder reads from the open sequence (cheap; on the window's thread)."""
    sentences, punctuated = sentences_from_cues(timeline_cues(project))
    sources = {source.id: source for source in project.sources}
    protected, sound, pictures, cuts = [], [], [], set()
    for clip in project.clips:
        source = sources.get(clip.source_id)
        if source is None or clip.is_group or not clip.enabled:
            continue
        rate = clip.speed or 1.0
        low, high = clip.in_ms, clip.in_ms + clip.duration_ms * rate
        for first, last in getattr(source, "protected_ranges", []) or []:
            start, end = max(first, low), min(last, high)
            if end > start:
                protected.append((round(clip.start_ms + (start - low) / rate),
                                  round(clip.start_ms + (end - low) / rate), f"a protected part of {source.name}"))
        piece = Piece(source.path, source.name, clip.start_ms, clip.duration_ms, clip.in_ms, rate,
                      int(source.duration_ms or 0))
        if source.transcript and source.has_audio and getattr(clip, "sound", True):
            sound.append(piece)
        if (source.has_video and source.media_type == "Video"
                and project.track(clip.track_id).kind == "Video"):
            pictures.append(piece)
            if clip.start_ms > 0:
                cuts.add(clip.start_ms)
    protected += quotation_ranges(sentences)
    return Inputs(sentences, punctuated, sorted(set(protected)), sound, pictures, sorted(cuts),
                  int(project.duration_ms), getattr(project, "sequence_name", ""))


# ----------------------------------------------------------------------------- the signals (worker thread)
@dataclass
class Signals:
    duration_ms: int
    level: list            # Per TICK_MS: the speech's level in dBFS, or None (no speech there, or not known).
    speech: list           # Per TICK_MS: True / False, or None (not known: no speech map).
    scenes: list[int] = field(default_factory=list)  # Picture changes, timeline ms.
    notes: list[str] = field(default_factory=list)

    @property
    def knows_speech(self) -> bool:
        return any(value is not None for value in self.speech)


def empty_signals(duration_ms: int, scenes=()) -> Signals:
    ticks = max(1, math.ceil(duration_ms / TICK_MS))
    return Signals(int(duration_ms), [None] * ticks, [None] * ticks, sorted(scenes))


def _fill_ticks(signals: Signals, piece: Piece, speech_map) -> None:
    """The speech map of ``piece``'s recording on the timeline's ticks."""
    from speech_map import SPEECH
    frame = speech_map.frame_ms
    first = max(0, piece.start_ms // TICK_MS)
    last = min(len(signals.level), math.ceil((piece.start_ms + piece.duration_ms) / TICK_MS))
    span = max(1, round(TICK_MS * piece.speed / frame))
    for tick in range(first, last):
        local = max(0, tick * TICK_MS - piece.start_ms)
        index = int((piece.in_ms + local * piece.speed) // frame)
        classes = speech_map.classes[index:index + span]
        if not len(classes):
            continue
        voiced = classes == SPEECH
        signals.speech[tick] = bool(voiced.sum() * 2 >= len(classes))
        if voiced.any():
            signals.level[tick] = float(speech_map.levels[index:index + span][voiced].mean())


def measure(inputs: Inputs, cancel_event=None, progress=None, *, scenes: bool = True, get_map=None,
            find_scenes=None) -> Signals:
    """The talk's speech maps and picture changes on the timeline (slow: run it on a worker thread). Anything that
    cannot be measured is left out and named in ``notes``; the finder works with what is there."""
    from media_engine import RenderCancelled
    if get_map is None:
        import speech_map
        get_map = speech_map.get_map
    if find_scenes is None:
        import planner

        def find_scenes(path, cancel):
            return planner.scene_changes(path, cancel, limit=None)
    signals = empty_signals(inputs.duration_ms, inputs.cuts)

    def report(percent, words):
        if progress is not None:
            progress(int(percent), words)
    paths = list(dict.fromkeys(piece.path for piece in inputs.sound))
    maps = {}
    for number, path in enumerate(paths):
        if cancel_event is not None and cancel_event.is_set():
            raise RenderCancelled("Operation cancelled.")
        name = next(piece.name for piece in inputs.sound if piece.path == path)
        report(5 + 60 * number / max(1, len(paths)), f"Listening to {name} (pauses and loudness)...")
        maps[path] = get_map(path, cancel_event)
        if maps[path] is None:
            signals.notes.append(f"The pauses and loudness of {name} could not be measured.")
    for piece in inputs.sound:
        if maps.get(piece.path) is not None:
            _fill_ticks(signals, piece, maps[piece.path])
    if scenes:
        found = set(inputs.cuts)
        looked = list(dict.fromkeys(piece.path for piece in inputs.pictures
                                    if piece.source_ms and piece.source_ms <= SCENE_SOURCE_LIMIT_MS))
        for number, path in enumerate(looked):
            if cancel_event is not None and cancel_event.is_set():
                raise RenderCancelled("Operation cancelled.")
            name = next(piece.name for piece in inputs.pictures if piece.path == path)
            report(65 + 30 * number / max(1, len(looked)), f"Looking for picture changes in {name}...")
            try:
                changes = find_scenes(path, cancel_event)
            except RenderCancelled:
                raise
            except Exception:  # noqa: BLE001 - a missing signal, not a failure
                signals.notes.append(f"The picture changes of {name} could not be measured.")
                continue
            for piece in (piece for piece in inputs.pictures if piece.path == path):
                found.update(at for at in (piece.timeline(change) for change in changes) if at is not None)
        signals.scenes = sorted(found)
    report(100, "Measured.")
    return signals


# ----------------------------------------------------------------------------- topics and heat
def _tokens(text: str) -> list[str]:
    """The words that carry a topic: folded (text_fold), lower case, no stop words, no numbers; at least three
    letters (two in Arabic letters, where short words carry meaning)."""
    from text_fold import fold_script
    return [word for word in WORDS.findall(fold_script(text).casefold())
            if not word.isdigit() and word not in STOPWORDS
            and (len(word) >= 3 or (len(word) == 2 and ARABIC.search(word)))]


def _cosine(left: Counter, right: Counter) -> float:
    if not left or not right:
        return 0.0
    dot = sum(count * right.get(word, 0) for word, count in left.items())
    norm = math.sqrt(sum(value * value for value in left.values())) * math.sqrt(
        sum(value * value for value in right.values()))
    return dot / norm if norm else 0.0


def gap_pauses(sentences, signals: Signals | None = None) -> list[int]:
    """The pause in ms after each sentence (one fewer than the sentences): the gap between the cues, or - with a
    speech map - the longest stretch without a voice around the sentence break, when that is longer."""
    pauses = []
    known = signals is not None and signals.knows_speech
    for before, after in zip(sentences, sentences[1:]):
        gap = max(0, after.start_ms - before.end_ms)
        if known:
            first = max(0, (before.end_ms - 1000) // TICK_MS)
            last = min(len(signals.speech), (after.start_ms + 1000) // TICK_MS + 1)
            run = longest = 0
            for value in signals.speech[first:last]:
                run = run + 1 if value is False else 0
                longest = max(longest, run)
            gap = max(gap, longest * TICK_MS)
        pauses.append(gap)
    return pauses


def topic_boundaries(sentences, pauses=None) -> dict[int, float]:
    """{gap index: depth}: where a new topic starts - after sentence ``gap``. TextTiling's lexical cohesion: the
    words of BLOCK_SENTENCES sentences on each side of every gap are compared (cosine), a gap deep in a valley of
    that similarity is a boundary; a long pause (LONG_PAUSE_MS) deepens it. Boundaries closer than MIN_TOPIC_MS keep
    only the deeper one."""
    count = len(sentences)
    if count < 2:
        return {}
    pauses = list(pauses or [0] * (count - 1))
    bags = [Counter(_tokens(sentence.text)) for sentence in sentences]
    similarity = []
    for gap in range(count - 1):
        left, right = Counter(), Counter()
        for bag in bags[max(0, gap - BLOCK_SENTENCES + 1):gap + 1]:
            left.update(bag)
        for bag in bags[gap + 1:gap + 1 + BLOCK_SENTENCES]:
            right.update(bag)
        similarity.append(_cosine(left, right))
    depths = []
    for gap, value in enumerate(similarity):
        peak_left, index = value, gap
        while index > 0 and similarity[index - 1] >= peak_left:
            index -= 1
            peak_left = similarity[index]
        peak_right, index = value, gap
        while index < len(similarity) - 1 and similarity[index + 1] >= peak_right:
            index += 1
            peak_right = similarity[index]
        depth = (peak_left - value) + (peak_right - value)
        if pauses[gap] >= LONG_PAUSE_MS:
            depth += 0.25 * min(2.0, pauses[gap] / LONG_PAUSE_MS)
        depths.append(depth)
    mean = statistics.fmean(depths)
    spread = statistics.pstdev(depths) if len(depths) > 1 else 0.0
    cutoff = max(0.1, mean + spread / 2)
    chosen: dict[int, float] = {}
    for gap in sorted(range(len(depths)), key=lambda item: -depths[item]):
        if depths[gap] < cutoff:
            break
        at = sentences[gap].end_ms
        if all(abs(sentences[other].end_ms - at) >= MIN_TOPIC_MS for other in chosen):
            chosen[gap] = depths[gap]
    return dict(sorted(chosen.items()))


def _robust(values) -> tuple[float, float]:
    """(median, spread) with the spread from the median absolute deviation (at least a small floor)."""
    middle = statistics.median(values)
    spread = statistics.median([abs(value - middle) for value in values]) * 1.4826
    return middle, spread


def _scaled(value: float, middle: float, spread: float) -> float:
    z = (value - middle) / spread if spread > 1e-9 else 0.0
    return (max(-2.5, min(2.5, z)) + 2.5) / 5.0


@dataclass
class Heat:
    """The heat curve on TICK_MS ticks (0-1 each) with the numbers its "why" sentences need."""
    curve: list[float]
    prefix: list[float]
    level_prefix: list[float]
    level_count: list[int]
    level_median: float | None
    rate_median: float | None
    scenes: list[int]
    parts: tuple[str, ...]

    def mean(self, start_ms: int, end_ms: int) -> float:
        first, last = start_ms // TICK_MS, max(start_ms // TICK_MS + 1, math.ceil(end_ms / TICK_MS))
        last = min(last, len(self.curve))
        return (self.prefix[last] - self.prefix[first]) / max(1, last - first) if last > first else 0.0

    def level(self, start_ms: int, end_ms: int) -> float | None:
        first, last = start_ms // TICK_MS, min(len(self.curve), math.ceil(end_ms / TICK_MS))
        count = self.level_count[last] - self.level_count[first] if last > first else 0
        return (self.level_prefix[last] - self.level_prefix[first]) / count if count else None


def heat_curve(sentences, signals: Signals) -> Heat:
    """The heat curve: WEIGHTS of the speech's loudness (against the talk's own middle level), the speech rate (words
    a second of each sentence, against the talk's middle rate) and the picture changes within 2.5 s. A part that
    is not known (no speech map, no picture changes) is left out and the others share its weight."""
    ticks = len(signals.level)
    parts = {}
    levels = [value for value in signals.level if value is not None]
    level_median = None
    if len(levels) >= 10:
        level_median, spread = _robust(levels)
        spread = max(spread, 1.5)
        parts["loud"] = [_scaled(value, level_median, spread) if value is not None else 0.0
                         for value in signals.level]
    rates = [sentence.words / max(0.5, (sentence.end_ms - sentence.start_ms) / 1000) for sentence in sentences]
    rate_median = None
    if len(rates) >= 3:
        rate_median, spread = _robust(rates)
        spread = max(spread, 0.15 * rate_median if rate_median else 0.3, 0.2)
        curve = [0.0] * ticks
        for sentence, rate in zip(sentences, rates):
            value = _scaled(rate, rate_median, spread)
            for tick in range(max(0, sentence.start_ms // TICK_MS), min(ticks, math.ceil(sentence.end_ms / TICK_MS))):
                curve[tick] = value
        parts["rate"] = curve
    if signals.scenes:
        near = [0] * (ticks + 1)
        reach = 2500 // TICK_MS
        for at in signals.scenes:
            low, high = max(0, at // TICK_MS - reach), min(ticks, at // TICK_MS + reach + 1)
            near[low] += 1
            near[high] -= 1
        running, curve = 0, []
        for tick in range(ticks):
            running += near[tick]
            curve.append(min(1.0, running / 2))
        parts["scene"] = curve
    total = sum(WEIGHTS[name] for name in parts)
    heat = [0.0] * ticks
    for name, curve in parts.items():
        weight = WEIGHTS[name] / total
        for tick, value in enumerate(curve):
            heat[tick] += weight * value
    prefix, level_prefix, level_count = [0.0], [0.0], [0]
    for tick in range(ticks):
        prefix.append(prefix[-1] + heat[tick])
        value = signals.level[tick]
        level_prefix.append(level_prefix[-1] + (value if value is not None else 0.0))
        level_count.append(level_count[-1] + (value is not None))
    return Heat(heat, prefix, level_prefix, level_count, level_median, rate_median, list(signals.scenes),
                tuple(parts))


# ----------------------------------------------------------------------------- the fidelity gate (R17)
def _quotes_open(text: str) -> bool:
    return (text.count('"') % 2 == 1 or text.count("“") != text.count("”")
            or text.count("«") != text.count("»"))


@lru_cache(maxsize=8192)
def dependent_opening(text: str) -> str:
    """The words a sentence opens with when they lean on the sentence before it ("" when it stands alone)."""
    from text_fold import fold_script
    folded = " ".join(WORDS.findall(fold_script(text).casefold()))
    plain = " ".join(text.casefold().replace("’", "'").lstrip(" \"'“«(").split())
    for phrase in DEPENDENT_OPENINGS:
        if plain.startswith(phrase) or folded.startswith(" ".join(WORDS.findall(fold_script(phrase)))):
            return phrase
    first = folded.split(" ", 1)[0] if folded else ""
    return first if first in {fold_script(word) for word in DEPENDENT_FIRST_WORDS} else ""


def _problems(inputs: Inputs, start_ms: int, end_ms: int, first: int | None, last: int | None) -> list[str]:
    """Why the range [start_ms, end_ms) would not be faithful (R17), in plain sentences; [] when it is."""
    problems = []
    for low, high, what in inputs.protected:
        if low < end_ms and high > start_ms and not (start_ms <= low and high <= end_ms):
            problems.append(f"It would cut {what} ({_clock(low)} to {_clock(high)}) in two; such a part is shown "
                            "whole or not at all.")
    sentences = inputs.sentences
    if first is None or last is None or first > last:
        return problems
    if first > 0 and not sentences[first - 1].complete:
        problems.append("It starts in the middle of a sentence.")
    if not sentences[last].complete:
        problems.append("It ends in the middle of a sentence.")
    text = " ".join(sentence.text for sentence in sentences[first:last + 1])
    if _quotes_open(text):
        problems.append("A quotation is still open at its start or its end.")
    opening = dependent_opening(sentences[first].text)
    if opening:
        problems.append(f"It opens with \"{opening}\", which points back to a sentence it leaves out.")
    return problems


def _sentence_span(sentences, start_ms: int, end_ms: int, tolerance_ms: int = 300) -> tuple[int | None, int | None,
                                                                                          list[str]]:
    """The sentences a timeline range holds, and whether its edges cut into a sentence."""
    problems = []
    inside = [index for index, sentence in enumerate(sentences)
              if sentence.end_ms > start_ms + tolerance_ms and sentence.start_ms < end_ms - tolerance_ms]
    if not inside:
        return None, None, problems
    first, last = inside[0], inside[-1]
    if sentences[first].start_ms < start_ms - tolerance_ms:
        problems.append("It starts in the middle of a sentence.")
    if sentences[last].end_ms > end_ms + tolerance_ms:
        problems.append("It ends in the middle of a sentence.")
    return first, last, problems


def _cut_parts(protected, low: int, high: int) -> list[tuple[int, int, str]]:
    """The protected parts the range [low, high) would show only in part."""
    return [(a, b, what) for a, b, what in protected if a < high and b > low and not (low <= a and b <= high)]


def hold_whole(inputs: Inputs, start_ms: int, end_ms: int, longest_ms: int, *,
               leave_out: bool = False) -> tuple[int | None, int | None, str]:
    """A Short holds a protected part (a recitation, a quotation) whole (the owner's answer to question 48 of 14
    November: "stretch"): (start, end, note) for the range [start_ms, end_ms). A range that shows only part of one is
    widened at both ends to hold all of it - and to whole sentences at its new edges - when the result is at most
    ``longest_ms`` (the Short's longest length). When it cannot be, the part is left out completely (``leave_out``:
    the range stops before it or starts after it; otherwise (None, None, why)). ``note`` says what was done in plain
    words ("" when nothing had to change); start is None when nothing of the range is left."""
    start_ms, end_ms = int(start_ms), int(end_ms)
    cut = _cut_parts(inputs.protected, start_ms, end_ms)
    if not cut:
        return start_ms, end_ms, ""
    low, high = start_ms, end_ms
    for _round in range(len(inputs.protected) + len(inputs.sentences) + 2):
        changed = False
        for a, b, _what in _cut_parts(inputs.protected, low, high):
            low, high, changed = min(low, a), max(high, b), True
        for sentence in inputs.sentences:  # Never a new edge inside a sentence.
            if sentence.start_ms < low < sentence.end_ms:
                low, changed = sentence.start_ms, True
            if sentence.start_ms < high < sentence.end_ms:
                high, changed = sentence.end_ms, True
        if not changed:
            break
    low, high = max(0, low), min(int(inputs.duration_ms or high), high)
    names = "; ".join(f"{what} ({_clock(a)} to {_clock(b)})" for a, b, what in cut)
    if high - low <= longest_ms and not _cut_parts(inputs.protected, low, high):
        return low, high, f"Stretched to {_clock(low)} to {_clock(high)} to hold the whole of {names}."
    too_long = (f"Holding the whole of {names} would make it longer than {longest_ms / 1000:g} s, so it is left out "
                "completely.")
    if not leave_out:
        return None, None, too_long
    low, high = start_ms, end_ms
    for _round in range(len(inputs.protected) + len(inputs.sentences) + 2):
        changed = False
        for a, b, _what in _cut_parts(inputs.protected, low, high):
            if a <= low:
                low, changed = b, True       # It starts inside the part: start after it.
            else:
                high, changed = a, True      # It ends inside the part: stop before it.
            if high <= low:
                return None, None, f"Everything of it lies inside {names}, which a Short shows whole or not at all."
        for sentence in inputs.sentences:
            if sentence.start_ms < low < sentence.end_ms:
                low, changed = sentence.end_ms, True
            if sentence.start_ms < high < sentence.end_ms:
                high, changed = sentence.start_ms, True
        if high <= low:
            return None, None, f"Nothing whole is left of it without {names}."
        if not changed:
            break
    return low, high, f"{too_long} The Short now runs {_clock(low)} to {_clock(high)}."


def fidelity_check(project_or_inputs, start_ms: int, end_ms: int) -> list[str]:
    """THE HOOK FOR THE CRITIC (agent_runtime / rules_engine): why the timeline range [start_ms, end_ms) of the open
    sequence would misrepresent the speaker as a Short, in plain sentences - [] when it is faithful. The same gate
    the finder applies to its own candidates (R17): no protected part (or Arabic quotation) cut in two, no sentence
    or quotation cut at either end, no first sentence that points back to one left out."""
    inputs = project_or_inputs if isinstance(project_or_inputs, Inputs) else gather(project_or_inputs)
    first, last, edges = _sentence_span(inputs.sentences, int(start_ms), int(end_ms))
    problems = _problems(inputs, int(start_ms), int(end_ms), first, last)
    return list(dict.fromkeys(edges + problems))


# ----------------------------------------------------------------------------- the candidates
@dataclass
class Candidate:
    start_ms: int
    end_ms: int
    title: str
    why: str
    heat: int                      # 0-100
    first: int = 0                 # Its first and last sentence.
    last: int = 0
    text: str = ""
    rank: int = 0                  # 1, 2 ... when a model ranked it; 0 otherwise.
    note: str = ""                 # The ranking model's sentence.
    id: int = 0
    caption: str = ""              # The ranking model's caption for the post ("" : the offline one is used).
    hashtags: list = field(default_factory=list)  # The ranking model's hashtags (checked in posting_note).

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    def as_dict(self) -> dict:
        return asdict(self)


def _without_fillers(text: str) -> str:
    """``text`` on one line with fillers ("so", "um", "well" ...) taken off its front."""
    words = " ".join(str(text).split())
    lowered = words.casefold()
    for _round in range(3):
        for filler in FILLER_OPENINGS:
            word = filler.strip()
            if lowered.startswith(word) and lowered[len(word):len(word) + 1] in (" ", ","):  # "So um, ..."
                words, lowered = words[len(word):].lstrip(" ,"), lowered[len(word):].lstrip(" ,")
    return words


def short_title(text: str, limit: int = 48) -> str:
    """A short title from a passage's first sentence: fillers off the front, cut at a word."""
    words = _without_fillers(text).rstrip(" .,;:!?۔")
    if len(words) <= limit:
        return words[:1].upper() + words[1:]
    cut = words[:limit].rsplit(" ", 1)[0] if " " in words[:limit] else words[:limit]
    return cut[:1].upper() + cut[1:] + "..."


def _why(inputs: Inputs, heat: Heat, first: int, last: int, start_ms: int, end_ms: int, crossings: int,
         pauses: list[int], starts_topic: bool, ends_topic: bool) -> str:
    sentences = inputs.sentences
    parts = [f"One topic, {_clock(start_ms)} to {_clock(end_ms)}" if not crossings
             else f"{crossings + 1} topics, {_clock(start_ms)} to {_clock(end_ms)}"]
    loud = heat.level(start_ms, end_ms)
    if loud is not None and heat.level_median is not None:
        difference = loud - heat.level_median
        if difference >= 1.5:
            parts.append(f"the voice is {difference:.0f} dB louder than usual")
        elif difference <= -1.5:
            parts.append(f"the voice is {-difference:.0f} dB quieter than usual")
    if heat.rate_median:
        words = sum(sentence.words for sentence in sentences[first:last + 1])
        spoken = sum(sentence.end_ms - sentence.start_ms for sentence in sentences[first:last + 1]) / 1000
        change = (words / max(1.0, spoken)) / heat.rate_median - 1
        if change >= 0.1:
            parts.append(f"the speech is {change * 100:.0f} % quicker than usual")
        elif change <= -0.1:
            parts.append(f"the speech is {-change * 100:.0f} % slower than usual")
    changes = sum(1 for at in heat.scenes if start_ms < at < end_ms)
    if changes:
        parts.append(f"{changes} picture change{'' if changes == 1 else 's'}")
    if first > 0 and pauses[first - 1] >= LONG_PAUSE_MS:
        parts.append(f"it starts after a {pauses[first - 1] / 1000:.1f} s pause")
    elif starts_topic and first > 0:
        parts.append("it starts where a new topic starts")
    if sentences[first].text.rstrip().endswith(("?", "؟")):
        parts.append("it opens with a question")
    if ends_topic:
        parts.append("it ends where its topic ends")
    return "; ".join(parts) + "."


def find_candidates(inputs: Inputs, signals: Signals | None = None, *, min_s: int = MIN_S, max_s: int = MAX_S,
                    limit: int = MAX_CANDIDATES) -> tuple[list[Candidate], dict]:
    """The Shorts of the timeline without a model, best heat first, never overlapping, each through the fidelity
    gate. Returns (candidates, report): report = {"windows", "rejected": {reason: count}, "topics", "notes"}."""
    max_s = max(min_s, min(LONGEST_S, int(max_s)))
    sentences = inputs.sentences
    signals = signals or empty_signals(inputs.duration_ms, inputs.cuts)
    report = {"windows": 0, "rejected": Counter(), "topics": 0, "notes": list(signals.notes)}
    if not inputs.punctuated and sentences:
        report["notes"].append("The transcript has no full stops, so sentence ends are guessed from the pauses.")
    if not sentences:
        report["notes"].append("The timeline has no transcript: transcribe the talk first.")
        return [], report
    pauses = gap_pauses(sentences, signals)
    boundaries = topic_boundaries(sentences, pauses)
    report["topics"] = len(boundaries) + 1
    heat = heat_curve(sentences, signals)
    if not heat.parts:
        report["notes"].append("No heat signal could be measured; the scores only follow the topics.")
    gaps = sorted(boundaries)
    windows = []
    longest_ms = max_s * 1000 + 2 * HANDLE_MS
    too_long: dict[tuple[int, int], str] = {}  # Protected parts cut by a window: what, or "" when one Short fits.
    for first in range(len(sentences)):
        for last in range(first, len(sentences)):
            start = sentences[first].start_ms
            end = sentences[last].end_ms
            length = end - start
            if length > max_s * 1000:
                break
            if length < min_s * 1000:
                continue
            report["windows"] += 1
            # A little room before the first word and after the last, never into the next sentence.
            low = max(0, start - HANDLE_MS, sentences[first - 1].end_ms if first else 0)
            high = min(inputs.duration_ms, end + HANDLE_MS,
                       sentences[last + 1].start_ms if last + 1 < len(sentences) else inputs.duration_ms)
            problems = _problems(inputs, low, high, first, last)
            if problems:
                if not _problems(inputs, start, end, first, last):
                    low, high = start, end   # The room itself touched a protected part: no room.
                else:
                    # Question 48: the window stretched to hold the recitation whole is a window of its own (whole
                    # sentences on both sides); a part too long for any Short is named in the notes.
                    _too_long(inputs, start, end, longest_ms, too_long)
                    for problem in problems:
                        report["rejected"][re.sub(r" \(.*?\)", "", problem)] += 1
                    continue
            crossings = sum(1 for gap in gaps if first <= gap < last)
            starts_topic = first == 0 or (first - 1) in boundaries
            ends_topic = last == len(sentences) - 1 or last in boundaries
            question = sentences[first].text.rstrip().endswith(("?", "؟"))
            score = (100 * heat.mean(low, high) + 6 * starts_topic + 6 * ends_topic - 10 * crossings
                     + 3 * question)
            windows.append((max(0.0, min(100.0, score)), first, last, low, high, crossings, starts_topic,
                            ends_topic))
    windows.sort(key=lambda item: (-item[0], item[3]))
    chosen: list[Candidate] = []
    for score, first, last, low, high, crossings, starts_topic, ends_topic in windows:
        if len(chosen) >= limit:
            break
        if any(low < other.end_ms and high > other.start_ms for other in chosen):
            continue
        text = " ".join(sentence.text for sentence in sentences[first:last + 1])
        chosen.append(Candidate(low, high, short_title(sentences[first].text),
                                _why(inputs, heat, first, last, low, high, crossings, pauses, starts_topic,
                                     ends_topic), round(score), first, last, text))
    for number, candidate in enumerate(chosen, start=1):
        candidate.id = number
    for (a, b), what in sorted(too_long.items()):
        if what and not any(candidate.start_ms <= a and b <= candidate.end_ms for candidate in chosen):
            report["notes"].append(f"{what[:1].upper()}{what[1:]} ({_clock(a)} to {_clock(b)}) is too long to hold "
                                   f"whole in a Short of up to {max_s} s, so no Short shows it.")
    report["rejected"] = dict(report["rejected"])
    return chosen, report


def _too_long(inputs: Inputs, start: int, end: int, longest_ms: int, too_long: dict) -> None:
    """Each protected part the window [start, end) cuts, into ``too_long``: its name when not even a Short of its own
    (whole sentences round it, hold_whole) stays within ``longest_ms``, "" when one does."""
    for a, b, what in _cut_parts(inputs.protected, start, end):
        if (a, b) not in too_long:
            too_long[(a, b)] = what if hold_whole(inputs, a, max(a + 1, b - 1), longest_ms)[0] is None else ""


def heat_order(candidates) -> list[Candidate]:
    """The candidates by heat score, best first, with no model's rank."""
    ordered = sorted(candidates, key=lambda candidate: (-candidate.heat, candidate.start_ms))
    for candidate in ordered:
        candidate.rank, candidate.note, candidate.caption, candidate.hashtags = 0, "", "", []
    return ordered


# ----------------------------------------------------------------------------- ranking with models (R18, X7)
def ranking_providers(settings, mode: str, *, consent=None, guard=None) -> tuple:
    """(shortlister or None, ranker or None, note) for a video in ``mode`` ("local" / "paid" / "mixed"):
    the ranker is RANK_TASK's routed choice (AISettings.routed_choice: in Mixed and Paid the paid provider, in Local
    a model on this PC); the shortlister is the model on this PC (AISettings.local_choice) when SHORTLIST_TASK runs
    locally in this mode (Local, Mixed) and it is not the ranker itself. A paid ranker needs ``consent(provider id)``
    to say yes (asked once per provider) and ``guard(provider, choice)`` to hold it to the video's budget (the window
    gives ai_budget.GuardedProvider); without either nothing is sent to it (no silent paid use). ``note`` says why no
    model ranks."""
    from ai_budget import routed_side
    from ai_providers import PROVIDERS, RANK_TASK
    choice = settings.routed_choice(RANK_TASK, mode)
    if choice is None:
        return None, None, ("This video uses paid AI for the Shorts ranking, but no paid AI is connected (Auto "
                            "Edit > Model Settings), so no model was asked.")
    info = PROVIDERS[choice["provider"]]
    if info.leaves_pc:
        if consent is None or not consent(info.id):
            return None, None, f"You did not allow sending the transcript to {info.title}, so no model was asked."
        if guard is None:
            return None, None, f"{info.title} needs this video's budget first, so no model was asked."
    ranker = settings.provider(RANK_TASK, choice=choice)
    if info.leaves_pc:
        ranker = guard(ranker, choice)
    shortlister = None
    if routed_side(SHORTLIST_TASK, mode) == "local":
        small = settings.local_choice()
        if small != choice:
            shortlister = settings.provider(SHORTLIST_TASK, choice=small)
    return shortlister, ranker, ""


def model_name(provider) -> str:
    return str(getattr(provider, "model", "") or getattr(provider, "id", "") or "the model")


def _listing(candidates, chars: int) -> str:
    rows = []
    for candidate in candidates:
        text = candidate.text if len(candidate.text) <= chars else candidate.text[:chars].rsplit(" ", 1)[0] + " ..."
        rows.append(f"[{candidate.id}] {candidate.duration_ms / 1000:.0f} s, heat {candidate.heat}: {text}")
    return "\n".join(rows)


def shortlist_schema() -> dict:
    return {"type": "object", "additionalProperties": False, "required": ["picks"],
            "properties": {"picks": {"type": "array", "items": {"type": "integer"}}}}


def rank_schema() -> dict:
    """The ranking's answer; each row also carries the posting note's caption and hashtags (one call, no second
    request: a missing or bad one falls back to the offline note, posting_note)."""
    return {"type": "object", "additionalProperties": False, "required": ["ranked"],
            "properties": {"ranked": {"type": "array", "items": {
                "type": "object", "additionalProperties": False,
                "required": ["id", "title", "why", "caption", "hashtags"],
                "properties": {"id": {"type": "integer"}, "title": {"type": "string"},
                               "why": {"type": "string"}, "caption": {"type": "string"},
                               "hashtags": {"type": "array", "items": {"type": "string"}}}}}}}


def _ids(values, known: dict) -> list[int]:
    found = []
    for value in values if isinstance(values, list) else []:
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number in known and number not in found:
            found.append(number)
    return found


def rank_candidates(candidates, *, ranker=None, shortlister=None, cancel_event=None, progress=None,
                    note: str = "", islamic: bool = False) -> tuple[list[Candidate], str]:
    """(candidates in their new order, a sentence that says how they were ranked). The heat score's best
    FOR_MODEL go to the shortlister (when there is one and more than SHORTLIST_SIZE), which keeps SHORTLIST_SIZE;
    the ranker ranks the best RANK_RANGE of those, with a title, a sentence, a caption and hashtags each (the
    posting note; ``islamic``: the request says no music or trend tags and no reference the passage does not say).
    The ranked ones come first (rank 1, 2 ...), the others follow by heat. Without a ranker, or when the models fail,
    the heat order stays and the sentence says why."""
    from auto_plan import ask
    ordered = heat_order(candidates)
    if ranker is None:
        return ordered, note or "Ranked by heat score: no model was asked."
    known = {candidate.id: candidate for candidate in ordered}
    pool = ordered[:FOR_MODEL]
    said = ""
    try:
        if shortlister is not None and len(pool) > SHORTLIST_SIZE:
            try:
                answer = ask(shortlister, RANK_SYSTEM,
                             f"Candidates (id, length, heat score, transcript):\n{_listing(pool, 400)}\n\nPick the "
                             f"{SHORTLIST_SIZE} that most deserve a closer look as Shorts. Answer {{\"picks\": "
                             "[ids]}.", shortlist_schema(), cancel_event=cancel_event, what="the Shorts shortlist")
                picks = _ids(answer.get("picks") if isinstance(answer, dict) else None, known)
                picks += [candidate.id for candidate in pool if candidate.id not in picks]
                pool = [known[number] for number in picks[:SHORTLIST_SIZE]]
            except Exception as error:  # noqa: BLE001 - the heat shortlist takes over
                said = f"The model on this PC could not shortlist ({error}); the heat score shortlisted. "
                pool = pool[:SHORTLIST_SIZE]
        else:
            pool = pool[:SHORTLIST_SIZE]
        if progress is not None:
            progress(50, f"{model_name(ranker)} is ranking the Shorts...")
        low, high = RANK_RANGE
        answer = ask(ranker, RANK_SYSTEM,
                     f"Candidates (id, length, heat score, transcript):\n{_listing(pool, CLIP_TEXT_FOR_MODEL)}\n\n"
                     f"Rank the best {min(low, len(pool))} to {min(high, len(pool))} as Shorts, best first. For each "
                     "give its id, a short title (at most 8 words, the speaker's own words where you can), why "
                     "(one plain sentence: the hook and the idea), a caption for posting it (one or two short "
                     "sentences in the speaker's language, his meaning only; no hashtags, no links) and 3 to 6 "
                     "hashtags (single words, without the #)." + (ISLAMIC_NOTE_RULE if islamic else ""),
                     rank_schema(), cancel_event=cancel_event, what="the Shorts ranking")
        rows = answer.get("ranked") if isinstance(answer, dict) else None
        ranked = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            number = _ids([row.get("id")], {candidate.id: candidate for candidate in pool})
            if not number or number[0] in ranked:
                continue
            candidate = known[number[0]]
            title = " ".join(str(row.get("title") or "").split())
            if title and len(title) <= 80:
                candidate.title = title
            candidate.note = " ".join(str(row.get("why") or "").split())[:300]
            caption, tags = row.get("caption"), row.get("hashtags")
            candidate.caption = " ".join(caption.split())[:400] if isinstance(caption, str) else ""
            candidate.hashtags = [str(tag) for tag in tags[:12] if isinstance(tag, str)] \
                if isinstance(tags, list) else []
            ranked.append(number[0])
            if len(ranked) >= high:
                break
        if not ranked:
            raise ValueError("its answer named none of the candidates")
    except Exception as error:  # noqa: BLE001 - every failure keeps the heat order, in words
        ordered = heat_order(candidates)
        return ordered, f"{said}{model_name(ranker)} could not rank them ({error}); ranked by heat score."
    for position, number in enumerate(ranked, start=1):
        known[number].rank = position
    first = [known[number] for number in ranked]
    rest = [candidate for candidate in ordered if candidate.id not in ranked]
    for candidate in rest:
        candidate.note, candidate.caption, candidate.hashtags = "", "", []
    return first + rest, (f"{said}{model_name(ranker)} ranked the best {len(ranked)}; the others follow by heat "
                          "score.")


# ----------------------------------------------------------------------------- the posting note (study row 17)
@dataclass
class PostingNote:
    """What to post with a made Short: its title, a caption of one or two sentences, 3-6 hashtags and why it works
    (the ranking model's sentence and the heat reasons). ``model_caption`` / ``model_hashtags``: the ranking model
    wrote them (else they come from the Short's own words, offline)."""
    sequence: str
    title: str
    caption: str
    hashtags: list = field(default_factory=list)
    why: str = ""
    model_caption: bool = False
    model_hashtags: bool = False

    def options(self) -> dict:
        """The Publishing extension's options of the Short's sequence (title, description, hashtags)."""
        return {"title": self.title, "description": self.caption, "hashtags": list(self.hashtags)}

    def text(self) -> str:
        """The note in plain lines, as the Shorts window shows it and Copy posting note copies it."""
        lines = [f"Title: {self.title}", f"Caption: {self.caption}"]
        if self.hashtags:
            lines.append("Hashtags: " + " ".join(self.hashtags))
        if self.why:
            lines.append(f"Why it works: {self.why}")
        return "\n".join(lines)


NOTE_WORD = re.compile(r"[\wً-ٰٟۖ-ۭ]+")  # A word with its Arabic marks.


def _fold_key(word: str) -> str:
    from text_fold import fold_script
    return fold_script("".join(character for character in word if character.isalnum())).casefold()


@lru_cache(maxsize=1)
def _quiet_keys() -> frozenset:
    return frozenset(_fold_key(word) for word in STOPWORDS | HASHTAG_FILLERS)


@lru_cache(maxsize=1)
def _music_keys() -> frozenset:
    return frozenset(_fold_key(word) for word in MUSIC_TAGS)


@lru_cache(maxsize=1)
def _reference_keys() -> tuple:
    return tuple(_fold_key(word) for word in REFERENCE_WORDS)


def _keys(text: str) -> list[str]:
    return [key for key in (_fold_key(word) for word in NOTE_WORD.findall(str(text))) if key]


def invented_reference(text: str, passage: str) -> str:
    """The Quran or hadith reference ``text`` names that the passage itself does not say ("" when none): a surah, an
    ayah, a hadith book, or a verse number such as 2:255."""
    said = _keys(passage)
    for key in _keys(text):
        for reference in _reference_keys():
            if key.startswith(reference) and not any(word.startswith(reference) for word in said):
                return reference
    numbers = {re.sub(r"\s", "", found.replace("：", ":")) for found in VERSE_NUMBER.findall(passage)}
    for found in VERSE_NUMBER.findall(str(text)):
        if re.sub(r"\s", "", found.replace("：", ":")) not in numbers:
            return found
    return ""


def offline_caption(texts) -> str:
    """The caption without a model: the Short's first sentence (fillers off its front), and the second one too when
    the first is short; at most CAPTION_CHARS, cut at a word."""
    parts: list[str] = []
    for text in texts:
        text = _without_fillers(text) if not parts else " ".join(str(text).split())
        if not text:
            continue
        if parts and len(" ".join(parts + [text])) > CAPTION_CHARS:
            break
        parts.append(text)
        if len(parts) == 2 or len(text) >= 60:
            break
    caption = " ".join(parts)
    if len(caption) > CAPTION_CHARS:
        caption = caption[:CAPTION_CHARS].rsplit(" ", 1)[0].rstrip(" ,;:") + "..."
    return caption[:1].upper() + caption[1:]


def _tag(word: str) -> str:
    word = "".join(character for character in word if character.isalnum())
    return "#" + (word[:1].upper() + word[1:] if word.islower() else word)


def offline_hashtags(texts, *, islamic: bool = False, limit: int = OFFLINE_HASHTAGS) -> list[str]:
    """Hashtags without a model: the Short's most telling words (said most often, then first said), no stop words,
    fillers or numbers, at least three letters; each word as it was written (Urdu stays in Urdu letters). An Islamic
    video's Short gets no music or trend tag."""
    counts: Counter = Counter()
    shown: dict[str, str] = {}
    first: dict[str, int] = {}
    quiet, music = _quiet_keys(), _music_keys()
    for text in texts:
        for word in NOTE_WORD.findall(str(text)):
            key = _fold_key(word)
            if (len(key) < 3 or any(character.isdigit() for character in key) or key in quiet
                    or (islamic and key in music)):
                continue
            counts[key] += 1
            shown.setdefault(key, "".join(character for character in word if character.isalnum()))
            first.setdefault(key, len(first))
    ranked = sorted(counts, key=lambda key: (-counts[key], first[key]))
    return [_tag(shown[key]) for key in ranked[:limit]]


def model_caption(caption, passage: str, *, islamic: bool = False) -> str:
    """The ranking model's caption when it can be used, else "": one or two sentences, at most MODEL_CAPTION_CHARS,
    no hashtags, links or markup, no Quran or hadith reference the passage does not say, and in an Islamic video no
    music or trend word."""
    if not isinstance(caption, str):
        return ""
    caption = " ".join(caption.split())
    if not caption or len(caption) > MODEL_CAPTION_CHARS or re.search(r"#|<|>|https?:|www\.", caption):
        return ""
    if len(re.findall(r"[.!?۔؟]+(?=\s|$)", caption)) > 2 or invented_reference(caption, passage):
        return ""
    if islamic and any(key in _music_keys() for key in _keys(caption)):
        return ""
    return caption


def model_hashtags(tags, passage: str, *, islamic: bool = False) -> list[str]:
    """The ranking model's hashtags that can be used: single words (marks and spaces dropped), each once, no
    invented Quran or hadith reference, no music or trend tag in an Islamic video; at most HASHTAG_RANGE[1]."""
    found, seen = [], set()
    for tag in tags if isinstance(tags, list) else []:
        if not isinstance(tag, str):
            continue
        word = "".join(character for character in tag if character.isalnum())
        key = _fold_key(word)
        if not 2 <= len(word) <= 40 or key in seen or invented_reference(word, passage):
            continue
        if islamic and (key in _music_keys() or any(key.startswith(music) for music in ("music", "trend", "viral"))):
            continue
        seen.add(key)
        found.append(_tag(word))
    return found[:HASHTAG_RANGE[1]]


def short_texts(inputs: Inputs, start_ms: int, end_ms: int) -> tuple[list[str], str]:
    """(the sentences a note may quote, the whole text) of the Short [start_ms, end_ms): the sentences inside it;
    those in a protected part (recitation, an Arabic quotation) are never quoted - a verse's words come only from a
    verified source."""
    inside = [sentence for sentence in inputs.sentences
              if sentence.end_ms > start_ms + 300 and sentence.start_ms < end_ms - 300]
    usable = [sentence.text for sentence in inside
              if not any(low < sentence.end_ms and high > sentence.start_ms for low, high, _what in inputs.protected)]
    return usable, " ".join(sentence.text for sentence in inside)


def posting_note(candidate: Candidate, usable=None, whole: str | None = None, *, islamic: bool = False,
                 sequence: str = "") -> PostingNote:
    """The posting note of a Short made from ``candidate``: its title; the ranking model's caption and hashtags when
    they pass the checks (model_caption, model_hashtags), else the offline ones from ``usable`` (the sentences it
    may quote, short_texts) - hashtags topped up from the words to at least HASHTAG_RANGE[0]; why it works = the
    model's sentence and the heat reasons."""
    whole = candidate.text if whole is None else str(whole)
    usable = [candidate.text] if usable is None else list(usable)
    title = candidate.title or short_title(whole)
    caption = model_caption(candidate.caption, whole, islamic=islamic)
    from_model = bool(caption)
    caption = caption or offline_caption(usable) or title
    tags = model_hashtags(candidate.hashtags, whole, islamic=islamic)
    tags_from_model = bool(tags)
    if len(tags) < HASHTAG_RANGE[0]:
        seen = {tag.casefold() for tag in tags}
        for tag in offline_hashtags(usable, islamic=islamic):
            if len(tags) >= (HASHTAG_RANGE[0] if tags_from_model else OFFLINE_HASHTAGS):
                break
            if tag.casefold() not in seen:
                seen.add(tag.casefold())
                tags.append(tag)
    why = f"{candidate.note} {candidate.why}".strip()
    return PostingNote(sequence, title, caption, tags[:HASHTAG_RANGE[1]], why, from_model, tags_from_model)


def posting_path(data_dir) -> Path:
    """The Publishing extension's per-sequence options file under Cutroom's data folder ``data_dir``."""
    return Path(data_dir).joinpath(*POSTING_FOLDER, POSTING_FILE)


def save_posting_notes(data_dir, project_id: str, notes) -> list[str]:
    """Each note into the Publishing options of its Short's sequence (publishing.sequence_options reads them; the
    Publish panel's package takes them for the fields left empty there). Only EMPTY fields are filled: what the
    owner set already is kept. Returns the sequences whose options changed; OSError when the file cannot be
    written."""
    import safe_json_store
    path = posting_path(data_dir)
    # A damaged file is moved aside and its last good backup restored - never read as empty and saved over the
    # owner's titles (safe_json_store; architecture audit 11 P-M1).
    data = safe_json_store.read_store(
        path, lambda found: isinstance(found, dict) and found.get("format") == POSTING_FORMAT
        and isinstance(found.get("sequences"), dict),
        lambda: {"format": POSTING_FORMAT, "version": 1, "sequences": {}})
    changed = []
    for note in notes:
        key = f"{project_id}::{note.sequence}"
        record = data["sequences"].get(key)
        record = dict(record) if isinstance(record, dict) else {}
        options = dict(record.get("options") or {}) if isinstance(record.get("options"), dict) else {}
        filled = False
        for name, value in note.options().items():
            if value and not options.get(name):
                options[name], filled = value, True
        record.update(project_id=str(project_id), sequence=note.sequence, options=options)
        if not record.get("why"):
            record["why"] = note.why
        record["updated"] = datetime.now().isoformat(timespec="seconds")
        data["sequences"][key] = record
        if filled:
            changed.append(note.sequence)
    safe_json_store.write_store(path, data)  # Atomic, with rolling .bak1-.bak3 copies.
    return changed


# ----------------------------------------------------------------------------- making the Shorts (X2)
def short_name(candidate: Candidate) -> str:
    return f"Short - {candidate.title}"[:76].rstrip(" .")


def make_short(editor, candidate: Candidate, *, stay: bool = True, longest_s: int = LONGEST_S,
               notes: list | None = None, postings: list | None = None, islamic: bool | None = None) -> str:
    """ONE Short: a copy of the open sequence (the main edit) with only [start, end) of it left, in a 1080x1920
    frame with the pictures filling it - all in ONE undo step called "Make Short: <title>". The clips keep
    referencing the original footage. The main edit stays exactly as it was; a protected part is whole in the Short
    or absent (project_validator.protected_cuts, derived): a range that shows only part of one is first stretched
    to hold it whole when the Short stays at most ``longest_s`` long, else the part is left out completely
    (hold_whole; question 48) - and the sentence saying so goes into ``notes``. ``stay`` False: the main edit is open
    again at the end (the same undo step). ``postings``: the Short's PostingNote is added to it (posting_note from
    the Short's own sentences; ``islamic`` None: the project's Islamic video setting). Returns the new sequence's
    name; a ValueError (nothing changed) otherwise."""
    import auto_plan
    import command_layer
    from project_validator import protected_cuts
    if getattr(editor, "_command_group", ""):
        raise ValueError("Shorts cannot be made inside another undo group.")
    before = editor.project
    main = before.sequence_name
    revision = editor.revision
    start, end = max(0, int(candidate.start_ms)), min(int(candidate.end_ms), before.duration_ms)
    if end - start < 1000:
        raise ValueError(f"'{candidate.title}' is not on the timeline any more.")
    inputs = gather(before)
    held, until, note = hold_whole(inputs, start, end, int(longest_s) * 1000 + 2 * HANDLE_MS, leave_out=True)
    if held is None or until - held < 1000:
        raise ValueError(f"'{candidate.title}' was not made: {note}")
    start, end = held, until
    if note and notes is not None:
        notes.append(f"'{candidate.title}': {note}")
    made, failure = "", ""
    editor.derived_build = True  # A whole protected part outside the Short may go (see Editor.derived_build).
    try:
        with command_layer.group(editor, f"Make Short: {candidate.title}"[:80]), \
                command_layer.source(editor, "shorts"):
            try:
                made = editor.duplicate_sequence(short_name(candidate))
                ranges = ([(0, start)] if start > 0 else []) + ([(end, before.duration_ms)]
                                                               if end < before.duration_ms else [])
                if ranges:
                    editor.extract_ranges(ranges)
                auto_plan._prepare_derived(editor, "daily_short")  # The Daily Short's 9:16 frame.
                cuts = protected_cuts(before, editor.project, derived=True)
                if cuts:
                    source, low, high = cuts[0]
                    failure = (f"'{candidate.title}' would show only a piece of a protected part of {source.name} "
                               f"({low / 1000:g} to {high / 1000:g} s in the media), so it was not made.")
                elif not stay:
                    editor.switch_sequence(main)
            except Exception as error:  # noqa: BLE001 - reported; rolled back below
                failure = f"'{candidate.title}' could not be made: {error}"
    finally:
        editor.derived_build = False
    if not failure:
        project = editor.project
        record = project.sequence_record() if project.sequence_name == main else project.other_sequences.get(main)
        if record != before.sequence_record():
            failure = f"Making '{candidate.title}' changed the main edit, so it was not made."
    if failure:
        if editor.revision != revision:
            editor.discard_last_step()  # Undone and dropped: nothing of it stays on Redo.
        raise ValueError(failure)
    if postings is not None:
        if islamic is None:
            from nasheeds import is_islamic
            islamic = is_islamic(before)
        usable, whole = short_texts(inputs, start, end)
        postings.append(posting_note(candidate, usable, whole, islamic=bool(islamic), sequence=made))
    return made


def make_shorts(editor, candidates, *, open_last: bool = True, longest_s: int = LONGEST_S,
                notes: list | None = None, postings: list | None = None,
                islamic: bool | None = None) -> tuple[list[str], list[str]]:
    """Each candidate as its own Short (make_short), each made from the main edit, one undo step each; the last one
    is left open when ``open_last``. Returns (names made, sentences for the ones not made); a Short stretched to
    hold a whole recitation, or made without one, says so in ``notes``; each made Short's posting note goes into
    ``postings``."""
    made, failed = [], []
    candidates = list(candidates)
    for number, candidate in enumerate(candidates, start=1):
        try:
            made.append(make_short(editor, candidate, stay=open_last and number == len(candidates),
                                   longest_s=longest_s, notes=notes, postings=postings, islamic=islamic))
        except ValueError as error:
            failed.append(str(error))
    return made, failed


__all__ = ["Candidate", "Heat", "Inputs", "Piece", "PostingNote", "RANK_SYSTEM", "Sentence", "Signals",
           "dependent_opening", "fidelity_check", "find_candidates", "gather", "heat_curve", "heat_order", "hold_whole",
           "make_short", "make_shorts", "measure", "offline_caption", "offline_hashtags", "posting_note",
           "rank_candidates", "ranking_providers", "save_posting_notes", "sentences_from_cues", "short_texts",
           "short_title", "topic_boundaries"]
