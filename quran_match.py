"""Find recited Quran verses in a transcript (plan v2 Phase C, "Exact Quran verse captions and protection"; X3).

Whisper writes recited Arabic in today's spelling, with recognition errors and missing words; the verified text
(quran_text.QuranText, Tanzil's Uthmani text) has the Mushaf's spelling and marks. Both are compared through one
folding (normalize / skeleton): no marks or vowels, one alef / ya / ha / hamza form, and finally no alef at all,
because the Uthmani and the modern spelling differ mostly in long "a" (ar-Rahman, as-salat are written differently).
The folded copy exists only in memory and is used only to FIND a verse: what is shown is always the verified text.

How a match is found:
1. Seeds - every pair of neighbouring transcript words (and every rare single word) is looked up in an index of
   the whole Quran's folded words.
2. Chains - seeds that follow each other in the transcript and in the Quran with a small drift (missing or extra
   words) are chained; the best chains are the candidate passages. A chain covering the same words as a better
   chain elsewhere in the Quran is an ALTERNATIVE: when it is nearly as good (a verse repeated word for word, such
   as Ar-Rahman 55:13), the reference is ambiguous and the match can only be uncertain.
3. Alignment - each chosen passage is aligned word by word (a local alignment in a band around the chain, with
   fuzzy word similarity) to get which transcript word belongs to which verse, and so the verse times.
4. Verses - the aligned verses become matches: complete verses in a row are one match; a verse recited only in part
   at the start or the end is its own match marked partial; a verse of the run with little evidence is its own
   uncertain match, and a verse nobody recited (no word aligned) gets nothing.

A match is CERTAIN only when it is complete, not ambiguous, has at least CERTAIN_MIN_WORDS verse words, at least
CERTAIN_MIN_EXACT words matched exactly and a confidence of CERTAIN_CONFIDENCE or more. Everything else that still
looks like Quran is UNCERTAIN (to be checked by the owner); too little evidence gives no match at all. So a
recognition error can only give no caption or an uncertain match - never a wrong verse shown as certain.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field, replace
from functools import lru_cache
import re
import unicodedata

import quran_text

# ----------------------------------------------------------------------------- folding (normalisation)
# The characters are written as code points (chr) on purpose: combining marks typed into the source are invisible.
ALEF, WAW, YA, HA, KAF = chr(0x627), chr(0x648), chr(0x64A), chr(0x647), chr(0x643)
# Waw written as a seat for a long "a" (salat, zakat in the Uthmani spelling): a bare waw directly followed by the
# superscript alef (U+0670). A waw with its own vowel before it (samawat, wahida) is a real waw and stays.
_SILENT_WAW = re.compile(WAW + chr(0x670))
_SMALL_HIGH_YEH = chr(0x6E7)  # U+06E7, as in Ibrahim in the Uthmani spelling: written as a full ya today.
# Marks with no letter of their own: Quranic annotation signs (U+0610-061A, U+06D6-06ED), vowels, tanween, shadda,
# sukun, maddah, hamza above / below (U+064B-065F), the superscript alef (U+0670), tatweel (U+0640), small waw / ya
# (long vowels, inside U+06D6-06ED), the extended Quranic marks (U+08D3-08FF).
_MARK_RANGES = ((0x610, 0x61A), (0x64B, 0x65F), (0x670, 0x670), (0x640, 0x640), (0x6D6, 0x6ED), (0x8D3, 0x8FF))
_MARKS = re.compile("[" + "".join(f"{chr(low)}-{chr(high)}" for low, high in _MARK_RANGES) + "]")
_LETTER_CODES = {
    0x623: ALEF, 0x625: ALEF, 0x622: ALEF, 0x671: ALEF, 0x672: ALEF, 0x673: ALEF, 0x675: ALEF,  # alef forms
    0x649: YA, 0x6CC: YA, 0x6D2: YA, 0x626: YA,  # alef maqsura, Farsi / Urdu ya, ya with hamza
    0x624: WAW,  # waw with hamza
    0x629: HA, 0x6C3: HA, 0x6C1: HA, 0x6BE: HA, 0x6C0: HA,  # ta marbuta (Arabic and Urdu), Urdu ha forms
    0x6A9: KAF, 0x6AA: KAF,  # Urdu / swash kaf
    0x621: None,  # a hamza on the line
}
_LETTERS = str.maketrans({chr(code): value for code, value in _LETTER_CODES.items()})
_NOT_LETTER = re.compile(f"[^{chr(0x621)}-{chr(0x64A)}]")  # Arabic letters hamza .. ya; everything else goes.


@lru_cache(maxsize=65536)
def fold_word(word: str, *, keep_alef: bool = False) -> str:
    """One word folded for comparison: marks and tatweel removed, alef / ya / ta marbuta / hamza forms unified and
    (unless ``keep_alef``) every alef dropped. "" for a word with no letter (a pause mark, a number)."""
    text = unicodedata.normalize("NFKC", word)
    text = _SILENT_WAW.sub(ALEF, text).replace(_SMALL_HIGH_YEH, YA)
    text = _MARKS.sub("", text).translate(_LETTERS)
    text = _NOT_LETTER.sub("", text)
    return text if keep_alef else text.replace(ALEF, "")


def normalize(text: str, *, keep_alef: bool = False) -> str:
    """The folded words of ``text`` joined by single spaces (empty words dropped)."""
    return " ".join(word for word in (fold_word(part, keep_alef=keep_alef) for part in text.split()) if word)


@lru_cache(maxsize=262144)
def similarity(a: str, b: str) -> float:
    """1.0 for the same folded word, down to 0.0: one minus the edit distance over the longer word's length."""
    if a == b:
        return 1.0
    if not a or not b:
        return 0.0
    longer = max(len(a), len(b))
    if abs(len(a) - len(b)) * 2 > longer + 1:
        return 0.0
    previous = list(range(len(b) + 1))
    for index, char in enumerate(a, 1):
        current = [index]
        for other_index, other in enumerate(b, 1):
            current.append(min(previous[other_index] + 1, current[-1] + 1,
                               previous[other_index - 1] + (char != other)))
        previous = current
    return max(0.0, 1.0 - previous[-1] / longer)


# ----------------------------------------------------------------------------- the index of the whole Quran
@dataclass
class Corpus:
    words: list[str]            # folded words of the whole Quran, in order
    verse_of: list[int]         # verse ordinal (0..6235) of each word
    token_of: list[int]         # the word's token index in its verse's text (text.split(" "))
    keys: list[tuple[int, int]]  # (sura, verse) of each ordinal
    first_word: list[int]       # first word index of each ordinal
    end_word: list[int]         # one past the last word index of each ordinal
    bigrams: dict[str, list[int]]
    rare: dict[str, list[int]]  # words that occur at most RARE_WORD_COUNT times

    def ordinal(self, sura: int, verse: int) -> int:
        return self.keys.index((sura, verse))


RARE_WORD_COUNT = 6


def build_corpus(quran) -> Corpus:
    words, verse_of, token_of, keys, first_word, end_word = [], [], [], [], [], []
    for ordinal, (sura, verse, text) in enumerate(quran.verses()):
        keys.append((sura, verse))
        first_word.append(len(words))
        for token_index, token in enumerate(text.split(" ")):
            folded = fold_word(token)
            if folded:
                words.append(folded)
                verse_of.append(ordinal)
                token_of.append(token_index)
        end_word.append(len(words))
    bigrams: dict[str, list[int]] = {}
    for index in range(len(words) - 1):
        bigrams.setdefault(words[index] + " " + words[index + 1], []).append(index)
    counts = Counter(words)
    rare: dict[str, list[int]] = {}
    for index, word in enumerate(words):
        if counts[word] <= RARE_WORD_COUNT and len(word) >= 3:
            rare.setdefault(word, []).append(index)
    return Corpus(words, verse_of, token_of, keys, first_word, end_word, bigrams, rare)


@lru_cache(maxsize=1)
def corpus() -> Corpus:
    """The index of the shipped verified text (built once per process, about a second)."""
    return build_corpus(quran_text.load())


# ----------------------------------------------------------------------------- the transcript
@dataclass
class Token:
    word: str      # folded
    start_ms: int
    end_ms: int


def transcript_tokens(cues) -> list[Token]:
    """Folded words with times from transcript cues [start_ms, end_ms, text] (one word per cue, or whole lines: a
    line's words then share its time by their length, so verse boundaries fall proportionally)."""
    tokens = []
    for cue in sorted(cues, key=lambda item: (int(item[0]), int(item[1]))):
        start, end, text = int(cue[0]), int(cue[1]), str(cue[2])
        parts = [fold_word(part) for part in text.split()]
        parts = [part for part in parts if part]
        if not parts:
            continue
        total = sum(len(part) + 1 for part in parts)
        cursor = float(start)
        for part in parts:
            span = (end - start) * (len(part) + 1) / total
            tokens.append(Token(part, int(round(cursor)), int(round(cursor + span))))
            cursor += span
    return tokens


# ----------------------------------------------------------------------------- matches
CERTAIN_CONFIDENCE = 0.7
CERTAIN_MIN_WORDS = 4         # A match of fewer verse words is never certain (Bismillah alone, one short verse).
CERTAIN_MIN_EXACT = 3
KEEP_CONFIDENCE = 0.3         # Below this (or with fewer than KEEP_MIN_WORDS good words) there is no match at all.
KEEP_MIN_WORDS = 3
KEEP_MIN_WORDS_PARTIAL = 4  # A part of a verse needs more evidence: short phrases recur in ordinary speech.
VERSE_MIN_COVERAGE = 0.4      # A verse of a run with less evidence than this becomes its own uncertain match.
AMBIGUOUS_SHARE = 0.7         # An alternative passage this good (70 % of the best) makes the reference ambiguous.
JOIN_GAP_MS = 2000            # A verse's caption stays until the next verse starts when the pause is this short.


@dataclass
class Match:
    sura: int
    first_verse: int           # 0 = the Basmala recited before the sura (see quran_text.QuranText.verse)
    last_verse: int
    start_ms: int              # transcript (source) time
    end_ms: int
    confidence: float
    certain: bool
    partial: bool = False
    first_word: int = 0        # token index (text.split(" ")) where the recited part of the first verse starts
    last_word: int | None = None  # token index where the recited part of the last verse ends; None = its end
    verse_times: list[list[int]] = field(default_factory=list)  # [start_ms, end_ms] of each verse
    ambiguous: bool = False
    reason: str = ""           # plain words: why it needs a check
    last_index: int = field(default=-1, repr=False, compare=False)  # the last transcript word used (internal)
    # The second ear (quran_asr; second_opinion): "agrees", "differs", "missing" (it heard no verse there), "alone"
    # (only it heard this), or "" (not asked). word_times: the verified words' [start_ms, end_ms, word] from the
    # recitation model's frames; ear_fit: how well those words fit its frames (0..1).
    second: str = field(default="", compare=False)
    word_times: list = field(default_factory=list, repr=False, compare=False)
    ear_fit: float = field(default=0.0, compare=False)

    @property
    def reference(self) -> str:
        return quran_text.reference(self.sura, self.first_verse, self.last_verse, partial=self.partial)

    def as_command(self) -> dict:
        """The arguments of one match for the quran.captions command (numbers only - never text)."""
        data = {"sura": self.sura, "first": self.first_verse, "last": self.last_verse, "start_ms": int(self.start_ms),
                "end_ms": int(self.end_ms), "certain": bool(self.certain), "confidence": round(self.confidence, 3)}
        if len(self.verse_times) == self.last_verse - self.first_verse + 1:
            data["times"] = [[int(start), int(end)] for start, end in self.verse_times]
        if self.partial:
            data["first_word"] = int(self.first_word)
            if self.last_word is not None:
                data["last_word"] = int(self.last_word)
        return data


@dataclass
class _Chain:
    points: list[tuple[int, int]]   # (transcript index, corpus index), increasing in both
    score: float
    alternatives: list[float] = field(default_factory=list)

    @property
    def i0(self) -> int:
        return self.points[0][0]

    @property
    def i1(self) -> int:
        return self.points[-1][0] + 1  # a bigram seed covers the next word too

    @property
    def j0(self) -> int:
        return self.points[0][1]

    @property
    def j1(self) -> int:
        return self.points[-1][1] + 1

    @property
    def ambiguous(self) -> bool:
        return bool(self.alternatives) and max(self.alternatives) >= AMBIGUOUS_SHARE * self.score


MAX_BIGRAM_HITS = 40     # A word pair found more often than this says nothing about where we are.
CHAIN_GAP = 10           # Neighbouring seeds of a chain are at most 10 words apart in the transcript...
CHAIN_DRIFT = 5          # ...and drift at most 5 words against the Quran (words missed or added).
MIN_CHAIN_SCORE = 1.5


def _seeds(tokens: list[Token], data: Corpus) -> list[tuple[tuple[int, int], float]]:
    hits: dict[tuple[int, int], float] = {}
    for index in range(len(tokens) - 1):
        found = data.bigrams.get(tokens[index].word + " " + tokens[index + 1].word)
        if not found or len(found) > MAX_BIGRAM_HITS:
            continue
        weight = 1.0 if len(found) <= 3 else 0.7 if len(found) <= 12 else 0.5
        for position in found:
            hits[(index, position)] = max(hits.get((index, position), 0.0), weight)
    for index, token in enumerate(tokens):
        for position in data.rare.get(token.word, ()):
            hits[(index, position)] = max(hits.get((index, position), 0.0), 0.5)
    return sorted(hits.items())


def _chains(tokens: list[Token], data: Corpus) -> list[_Chain]:
    hits = _seeds(tokens, data)
    count = len(hits)
    score = [weight for _, weight in hits]
    back = [-1] * count
    window = 0
    for k in range(count):
        (i, j), weight = hits[k]
        while hits[window][0][0] < i - CHAIN_GAP:
            window += 1
        for other in range(window, k):
            (i2, j2), _ = hits[other]
            if i2 >= i:
                break
            dj, di = j - j2, i - i2
            if dj <= 0 or dj > CHAIN_GAP + CHAIN_DRIFT or abs(dj - di) > CHAIN_DRIFT:
                continue
            if score[other] + weight > score[k]:
                score[k], back[k] = score[other] + weight, other
    used = [False] * count
    chains = []
    for k in sorted(range(count), key=lambda item: (-score[item], item)):
        if used[k]:
            continue
        members, cursor = [], k
        while cursor != -1 and not used[cursor]:
            members.append(cursor)
            used[cursor] = True
            cursor = back[cursor]
        total = sum(hits[member][1] for member in members)
        if total >= MIN_CHAIN_SCORE:
            chains.append(_Chain([hits[member][0] for member in reversed(members)], total))
    accepted: list[_Chain] = []
    for chain in sorted(chains, key=lambda item: (-item.score, item.i0, item.j0)):
        overlapping = None
        for kept in accepted:
            shared = min(kept.i1, chain.i1) - max(kept.i0, chain.i0)
            if shared > 0.5 * min(kept.i1 - kept.i0, chain.i1 - chain.i0):
                overlapping = kept
                break
        if overlapping is None:
            accepted.append(chain)
        elif chain.j1 <= overlapping.j0 - 2 or chain.j0 >= overlapping.j1 + 2:
            overlapping.alternatives.append(chain.score)  # The same words found elsewhere in the Quran.
    return sorted(accepted, key=lambda item: item.i0)


EXACT, CLOSE, NEAR = 3.0, 2.0, 0.5
MISMATCH, GAP = -2.0, -1.0
BAND = 15
PAD_TRANSCRIPT, PAD_QURAN = 6, 8


def _word_score(a: str, b: str) -> float:
    value = similarity(a, b)
    return EXACT if value == 1.0 else CLOSE if value >= 0.75 else NEAR if value >= 0.5 else MISMATCH


def _align(chain: _Chain, tokens: list[Token], data: Corpus, low: int, high: int) -> list[tuple[int, int, float]]:
    """(transcript index, corpus index, similarity) pairs of a local alignment around the chain, using transcript
    words from ``low`` up to (not including) ``high`` only (the next passage's words are its own)."""
    i_start = max(low, chain.i0 - PAD_TRANSCRIPT)
    i_end = min(len(tokens), high, chain.i1 + 1 + PAD_TRANSCRIPT)
    first_verse = data.verse_of[chain.j0]
    last_verse = data.verse_of[min(chain.j1, len(data.words) - 1)]
    j_start = max(0, data.first_word[first_verse] - PAD_QURAN)
    j_end = min(len(data.words), data.end_word[last_verse] + PAD_QURAN)
    if i_end <= i_start or j_end <= j_start:
        return []
    anchors_i = [point[0] for point in chain.points]

    def centre(i: int) -> int:
        k = max(0, bisect_right(anchors_i, i) - 1)
        return chain.points[k][1] + (i - chain.points[k][0])

    rows: list[dict[int, tuple[float, int]]] = [{}]
    best = (0.0, 0, 0)
    for row in range(1, i_end - i_start + 1):
        i = i_start + row - 1
        middle = centre(i)
        previous, current = rows[row - 1], {}
        for j in range(max(j_start, middle - BAND), min(j_end, middle + BAND + 1)):
            column = j - j_start + 1
            diagonal = previous.get(column - 1, (0.0, 0))[0] + _word_score(tokens[i].word, data.words[j])
            up = previous.get(column, (0.0, 0))[0] + GAP       # a transcript word with no verse word
            left = current.get(column - 1, (0.0, 0))[0] + GAP  # a verse word nobody heard
            value, move = max((0.0, 0), (diagonal, 1), (up, 2), (left, 3))
            current[column] = (value, move)
            if value > best[0]:
                best = (value, row, column)
        rows.append(current)
    pairs = []
    _value, row, column = best
    while row > 0 and column > 0:
        value, move = rows[row].get(column, (0.0, 0))
        if move == 0 or value <= 0:
            break
        if move == 1:
            i, j = i_start + row - 1, j_start + column - 1
            pairs.append((i, j, similarity(tokens[i].word, data.words[j])))
            row, column = row - 1, column - 1
        elif move == 2:
            row -= 1
        else:
            column -= 1
    pairs.reverse()
    return pairs


def _tolerance(words: int) -> int:
    """Verse words that may be missing at a run's edge before the verse counts as recited in part."""
    return 1 if words >= 8 else 0


def _matches_from(pairs, tokens: list[Token], data: Corpus, quran, ambiguous: bool) -> list[Match]:
    good = [pair for pair in pairs if pair[2] >= 0.5]
    if not good:
        return []
    by_verse: dict[int, list[tuple[int, int, float]]] = {}
    for pair in good:
        by_verse.setdefault(data.verse_of[pair[1]], []).append(pair)
    ordinals = list(range(min(by_verse), max(by_verse) + 1))
    info = []
    for position, ordinal in enumerate(ordinals):
        found = by_verse.get(ordinal, [])
        words = data.end_word[ordinal] - data.first_word[ordinal]
        if not found:
            info.append({"ordinal": ordinal, "pairs": [], "coverage": 0.0, "words": words})
            continue
        first_j, last_j = found[0][1], found[-1][1]
        missing_start = first_j - data.first_word[ordinal]
        missing_end = data.end_word[ordinal] - 1 - last_j
        partial_start = position == 0 and missing_start > _tolerance(words)
        partial_end = position == len(ordinals) - 1 and missing_end > _tolerance(words)
        covered = words - (missing_start if partial_start else 0) - (missing_end if partial_end else 0)
        info.append({"ordinal": ordinal, "pairs": found, "words": words, "covered": max(1, covered),
                     "coverage": sum(pair[2] for pair in found) / max(1, covered),
                     "partial_start": partial_start, "partial_end": partial_end,
                     "first_j": first_j, "last_j": last_j})
    groups: list[list[dict]] = []
    for item in info:
        if not item["pairs"]:
            groups.append([])  # A verse nobody recited: no caption, and it ends the run.
            continue
        alone = (item["coverage"] < VERSE_MIN_COVERAGE or item.get("partial_start") or item.get("partial_end"))
        previous = groups[-1] if groups else []
        same_sura = previous and data.keys[previous[-1]["ordinal"]][0] == data.keys[item["ordinal"]][0]
        if alone or not previous or not same_sura or previous[-1].get("alone"):
            groups.append([item])
        else:
            previous.append(item)
        item["alone"] = alone
    matches = []
    for group in groups:
        if not group:
            continue
        group_pairs = [pair for item in group for pair in item["pairs"]]
        first_i, last_i = group_pairs[0][0], group_pairs[-1][0]
        spoken = last_i - first_i + 1
        verse_words = sum(item["covered"] for item in group)
        confidence = sum(pair[2] for pair in group_pairs) / max(verse_words, spoken)
        strong = sum(1 for pair in group_pairs if pair[2] >= 0.75)
        exact = sum(1 for pair in group_pairs if pair[2] == 1.0)
        head, tail = group[0], group[-1]
        partial = bool(head.get("partial_start") or tail.get("partial_end"))
        if strong < (KEEP_MIN_WORDS_PARTIAL if partial else KEEP_MIN_WORDS) or confidence < KEEP_CONFIDENCE:
            continue
        sura, first_verse = data.keys[head["ordinal"]]
        last_verse = data.keys[tail["ordinal"]][1]
        reasons = []
        if partial:
            reasons.append("only part of the verse was recited")
        if ambiguous:
            reasons.append("the same words are in more than one place in the Quran")
        if verse_words < CERTAIN_MIN_WORDS:
            reasons.append("too few words to be sure")
        if confidence < CERTAIN_CONFIDENCE or exact < CERTAIN_MIN_EXACT:
            reasons.append("the recognised words differ from the verse")
        times = []
        for item in group:
            start = tokens[item["pairs"][0][0]].start_ms
            end = tokens[item["pairs"][-1][0]].end_ms
            if times:
                start = max(start, times[-1][1])
            times.append([start, max(end, start + 1)])
        match = Match(sura, first_verse, last_verse, times[0][0], times[-1][1], round(confidence, 3),
                      not reasons, partial, verse_times=times, ambiguous=ambiguous, reason="; ".join(reasons))
        if head.get("partial_start"):
            match.first_word = data.token_of[head["first_j"]]
        if tail.get("partial_end"):
            match.last_word = data.token_of[tail["last_j"]]
        match.last_index = last_i
        matches.append(match)
    return matches


def _join_pauses(matches: list[Match]) -> None:
    """A verse's caption stays through a short pause until the next verse of the same match starts."""
    for match in matches:
        times = match.verse_times
        for index in range(len(times) - 1):
            if 0 < times[index + 1][0] - times[index][1] <= JOIN_GAP_MS:
                times[index][1] = times[index + 1][0]
        match.end_ms = times[-1][1] if times else match.end_ms


def _basmala(matches: list[Match], tokens_before) -> list[Match]:
    """A Basmala recited right before verse 1 of a sura (not Al-Fatiha, not At-Tawbah) is that sura's Basmala
    (verse 0), not Al-Fatiha 1:1: certain only when the sura's verses that follow are certain."""
    for index, match in enumerate(matches[:-1]):
        following = matches[index + 1]
        if not (match.sura == 1 and match.first_verse == 1 and match.last_verse == 1 and not match.partial):
            continue
        if following.sura in quran_text.NO_BISMILLAH or following.first_verse != 1:
            continue
        if following.start_ms - match.end_ms > 4000:
            continue
        match.sura, match.first_verse, match.last_verse = following.sura, 0, 0
        match.ambiguous = False
        match.certain = following.certain and match.confidence >= CERTAIN_CONFIDENCE
        match.reason = "" if match.certain else "the Basmala before a verse that needs a check"
    return matches


def match(cues, *, quran=None) -> list[Match]:
    """Recited verses found in transcript cues [start_ms, end_ms, text] (source time, whisper's Arabic). Returns
    matches in time order; each says whether it is certain or must be checked (Match.reason)."""
    data = corpus() if quran is None else build_corpus(quran)
    quran = quran or quran_text.load()
    tokens = transcript_tokens(cues)
    if len(tokens) < 2:
        return []
    matches: list[Match] = []
    low = 0
    chains = _chains(tokens, data)
    for index, chain in enumerate(chains):
        if chain.i1 <= low:
            continue
        high = min((later.i0 for later in chains[index + 1:] if later.i0 > chain.i0), default=len(tokens))
        pairs = _align(chain, tokens, data, low, max(high, chain.i1))
        found = _matches_from(pairs, tokens, data, quran, chain.ambiguous)
        if found:
            matches.extend(found)
            low = max(item.last_index for item in found) + 1
    matches.sort(key=lambda item: item.start_ms)
    _join_pauses(matches)
    return _basmala(matches, tokens)


# ----------------------------------------------------------------------------- the second ear (wave 2 H2)
# quran_asr.py runs a speech model trained on recitation; its words are matched by match() like Whisper's. Then:
# a match is certain only when both found the same verses there (and Whisper's match was certain), or when Whisper
# was unsure only because its words differed and the recitation model's own match is strong. Two ears that disagree,
# or a certain Whisper match the model did not hear, become "Possible" (uncertain). Ambiguous, partial, too-short and
# Basmala matches never become certain here: the second ear cannot settle those.
EAR_STRONG_CONFIDENCE = 0.85
EAR_OVERLAP_MS = 300          # Matches overlapping less than this in time are not about the same recitation.
REASON_DIFFERS = "the recitation model heard a different verse"
REASON_MISSING = "the recitation model did not hear this verse"
REASON_ALONE = "only the recitation model heard this verse"
REASON_WHISPER_DIFFERS = "Whisper heard a different verse here"


def ear_is_strong(item: Match, *, confidence: float = EAR_STRONG_CONFIDENCE) -> bool:
    """The recitation model's match is strong enough to stand alone: certain by every rule above, complete, not
    ambiguous, not the Basmala, and with at least ``confidence``."""
    return (item.certain and not item.partial and not item.ambiguous and item.first_verse > 0
            and item.confidence >= confidence)


def _overlap(a: Match, b: Match) -> int:
    return min(a.end_ms, b.end_ms) - max(a.start_ms, b.start_ms)


def _verse_set(item: Match) -> set[tuple[int, int]]:
    return {(item.sura, verse) for verse in range(item.first_verse, item.last_verse + 1)}


def _with_reason(item: Match, reason: str, second: str) -> Match:
    reasons = [part for part in item.reason.split("; ") if part]
    if reason not in reasons:
        reasons.append(reason)
    return replace(item, certain=False, reason="; ".join(reasons), second=second)


def _runs(verses: list[int]) -> list[list[int]]:
    runs: list[list[int]] = []
    for verse in sorted(verses):
        if runs and verse == runs[-1][-1] + 1:
            runs[-1].append(verse)
        else:
            runs.append([verse])
    return runs


def _part_of(other: Match, run: list[int]) -> Match | None:
    """The verses ``run`` of a match as a match of their own (their times from verse_times); None without them."""
    if len(other.verse_times) != other.last_verse - other.first_verse + 1:
        return None
    times = [list(pair) for pair in other.verse_times[run[0] - other.first_verse:run[-1] - other.first_verse + 1]]
    first_word = other.first_word if run[0] == other.first_verse else 0
    last_word = other.last_word if run[-1] == other.last_verse else None
    return replace(other, first_verse=run[0], last_verse=run[-1], start_ms=times[0][0], end_ms=times[-1][1],
                   verse_times=times, first_word=first_word, last_word=last_word,
                   partial=bool(first_word) or last_word is not None)


def _verse_words(sura: int, first: int, last: int) -> int:
    data = corpus()
    try:
        return sum(data.end_word[data.ordinal(sura, verse)] - data.first_word[data.ordinal(sura, verse)]
                   for verse in range(max(1, first), last + 1))
    except ValueError:
        return 0


def second_opinion(matches: list[Match], heard: list[Match], *, strong=ear_is_strong) -> list[Match]:
    """Whisper's ``matches`` joined with the recitation model's ``heard`` (both from match(), source time): the
    agreement rule above. ``strong(item)`` judges one of the model's matches (ear_is_strong by default; quran_asr
    also asks that Tanzil's words fit its frames). Verses the model heard and Whisper did not are added on their own
    ("alone": certain only when the model's match is strong and they are complete and long enough); a passage the
    model heard where Whisper heard a different one is added as Possible. Returns new Match objects in time order
    (second = "agrees", "differs", "missing" or "alone"); the inputs are not changed."""
    out = []
    agreed: dict[int, set] = {}    # the model's match -> the verses Whisper's agreeing matches cover
    disagreed: set[int] = set()
    for item in matches:
        mine = _verse_set(item)
        near = [index for index, other in enumerate(heard) if _overlap(item, other) > EAR_OVERLAP_MS]
        covered = set().union(*(_verse_set(heard[index]) for index in near)) if near else set()
        conflict = any(not (_verse_set(heard[index]) & mine)
                       and _overlap(item, heard[index]) * 2 > min(item.end_ms - item.start_ms,
                                                                  heard[index].end_ms - heard[index].start_ms)
                       for index in near)
        if near and mine <= covered and not conflict:
            agreeing = [index for index in near if _verse_set(heard[index]) & mine]
            for index in agreeing:
                agreed.setdefault(index, set()).update(mine)
            if item.certain:
                out.append(replace(item, second="agrees"))
            elif (not item.partial and not item.ambiguous and item.first_verse > 0
                  and "too few words" not in item.reason and agreeing
                  and all(strong(heard[index]) for index in agreeing)):
                out.append(replace(item, certain=True, reason="", second="agrees"))
            else:
                out.append(replace(item, second="agrees"))
        elif item.first_verse == 0 and item.certain and any(
                other.sura == item.sura and other.first_verse == 1 and 0 <= other.start_ms - item.end_ms <= 4000
                for other in heard):
            out.append(replace(item, second="agrees"))  # A sura's Basmala: the model heard its verse 1 right after.
        elif near:
            disagreed.update(index for index in near if not (_verse_set(heard[index]) & mine))
            out.append(_with_reason(item, REASON_DIFFERS, "differs"))
        else:
            out.append(_with_reason(item, REASON_MISSING, "missing"))
    for index, other in enumerate(heard):
        if index in agreed:
            left = [verse for sura, verse in _verse_set(other) - agreed[index] if sura == other.sura]
            for run in _runs(left):
                part = _part_of(other, run)
                if part is None:
                    continue
                if (strong(other) and not part.partial and part.first_verse > 0
                        and _verse_words(part.sura, part.first_verse, part.last_verse) >= CERTAIN_MIN_WORDS):
                    out.append(replace(part, certain=True, reason="", second="alone"))
                else:
                    out.append(_with_reason(part, REASON_ALONE, "alone"))
        elif index in disagreed:
            out.append(_with_reason(other, REASON_WHISPER_DIFFERS, "differs"))
        elif strong(other):
            out.append(replace(other, certain=True, reason="", second="alone"))
        else:
            out.append(_with_reason(other, REASON_ALONE, "alone"))
    out.sort(key=lambda item: item.start_ms)
    return out


__all__ = ["CERTAIN_CONFIDENCE", "Corpus", "EAR_STRONG_CONFIDENCE", "Match", "Token", "build_corpus", "corpus",
           "ear_is_strong", "fold_word", "match", "normalize", "second_opinion", "similarity", "transcript_tokens"]
