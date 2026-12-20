"""The forced aligner: exact word times for any text - a corrected caption, a pasted script, a Quran verse (plan
version 2, Phase C "Forced aligner"; research 5.2 "WhisperX, Omnilingual ASR").

Given the words of a text and a range of a recording, it returns each word's start and end in the recording's own
time (ms). Two engines:

(a) The DTW engine - always there, no model, nothing downloaded. The text's words are aligned to the words whisper
    heard (Source.transcript_words: transcription.py's per-word times) by dynamic programming with warping steps:
    a text word matched to a heard word, a text word whisper did not hear, a heard word that is not in the text,
    two text words heard as one and one text word heard as two. A matched word takes whisper's own time (exact
    where whisper heard it). The words whisper missed, or heard too differently, are placed between the matched
    words by the recording's syllable energy - the speech map's level per 20 ms (speech_map.SpeechMap.levels):
    the bursts of sound in the gap are shared out to those words by their syllable count - and, without a usable
    level, by their letters.

(b) The CTC engine - optional, through ONNX Runtime (onnx_runtime.py; the owner's decision R19). A CTC speech model
    gives, per 20 ms frame, the probability of every character (or token) and of "blank"; the Viterbi forced path
    through the text's tokens (token spans -> word spans) gives each word's frames, so each word's time, with no
    transcript needed. The models (CTC_MODELS: Meta's Omnilingual ASR CTC 300M as sherpa-onnx exports it, 1 600+
    languages, Apache-2.0; Parseh's Arabic and English aligners) are downloaded ONLY after the owner agrees in a
    dialog (download_model(..., agreed=True)), from the named source, and checked against the published SHA-256
    before use. docs/research/forced-aligner.md lists them. The CTC engine refines the DTW engine's times window
    by window (20 s), so a long script never goes through the model whole.

Nothing here reads the network on its own: the tests use a fake "fetch", and the app downloads only on request.
"""

from __future__ import annotations

import logging
from bisect import bisect_left
import difflib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import time
import unicodedata

from checksums import file_sha256
import media_engine as engine
import proc_guard
from speech_cleanup import normalize

RATE = 16000                 # The CTC models and the speech map hear 16 kHz mono.
FRAME_MS = 20                # The speech map's frame (speech_map.FRAME_MS).
MIN_RATIO = 0.5              # A text word and a heard word match when at least half of their letters agree.
GAP_COST = 0.55              # The cost of a word whisper did not hear (or heard but is not in the text).
MERGE_COST = 0.15            # Added when two words are matched to one (whisper joined or split them)...
MERGE_RATIO = 0.75           # ... which needs the joined words to agree this well.
BAND = 60                    # The alignment looks this many words (or BAND_SHARE of the longer list) off the diagonal.
BAND_SHARE = 0.3
MARGIN_MS = 1000             # Heard words this far outside a caption's time may still be its words.
DIP_DB = 5.0                 # A dip this deep between two peaks of sound separates two syllables.
MIN_BURST_MS = 40            # A burst of sound shorter than this is not a syllable.
CTC_WINDOW_MS = 20000        # The CTC model hears at most this much at once (the official pipeline stops at 40 s).
CTC_MARGIN_MS = 300          # Sound before and after a window, so its edge words have context.
MIN_SAMPLES = 400            # A wav2vec2-style model needs at least 400 samples.
NEG = -1e30

# ----- the models (docs/research/forced-aligner.md). Sizes and SHA-256 as the Hugging Face API lists them (read
# 13 November 2026). The small token tables have no published checksum (they are not in Git LFS): their SHA-256
# was recorded from the files downloaded on 14 November 2026 at the same revisions (docs/research/forced-aligner.md).
# A file without a recorded checksum ("sha256": "") would be checked by its size and its shape only. Nothing is
# downloaded without the owner's agreement.
MODEL_ROOT = ("models", "aligner")
HF = "https://huggingface.co/"
CTC_MODELS = {
    "omnilingual-300m-int8": {
        "title": "Omnilingual ASR CTC 300M (Meta; int8, 1 600+ languages)",
        "licence": "Apache-2.0", "size_mb": 349,
        "languages": "1 600+ languages, among them Urdu, Hindi, Arabic, English, Punjabi, Bengali, Persian",
        "source": (f"{HF}csukuangfj/sherpa-onnx-omnilingual-asr-1600-languages-300M-ctc-int8-2025-11-12 "
                   "(sherpa-onnx's ONNX export of facebook/omniASR-CTC-300M), revision 6abf1ece"),
        "repo": "csukuangfj/sherpa-onnx-omnilingual-asr-1600-languages-300M-ctc-int8-2025-11-12",
        "revision": "6abf1ece20cd2308bdb7d13cd78ec1c44fa4c094",
        "files": {"model.int8.onnx": {"size": 365352120,
                                      "sha256": "e7c4e54ee4c4c47829cc6667d5d00ed8ea7bef1dcfeef0fce766f77752a2726c"},
                  "tokens.txt": {"size": 86423, "lines": 9812,
                                 "sha256": "a7a044c52cb29cbe8b0dc1953e92cefd4ca16b0ed968177b6beab21f9a7d0b31"}},
        "model": "model.int8.onnx", "tokens": "tokens.txt",
        "blank": 0, "separator": " ", "normalize": True,
    },
    "parseh-arabic": {
        "title": "Parseh Arabic aligner (wav2vec2 XLSR-53 Arabic; int8)",
        "licence": "Apache-2.0", "size_mb": 340, "languages": "Arabic",
        "source": f"{HF}parseh/aligner-ar (from jonatasgrosman/wav2vec2-large-xlsr-53-arabic), revision 088bb8af",
        "repo": "parseh/aligner-ar", "revision": "088bb8afed49b11e2a29a7a9b947b479e9ef3eaa",
        "files": {"model.int8.onnx": {"size": 356303343,
                                      "sha256": "b9829586625dca46c28eaf6654c7e4d6956738eb3b128c77fcb3ef9df31e5b75"},
                  "vocab.json": {"size": 507,
                                 "sha256": "96a92ff9bd106f825c878f502fe341f9f0488ace92d3c76dc40a6b30296efedd"}},
        "model": "model.int8.onnx", "tokens": "vocab.json",
        "blank": 0, "separator": "|", "normalize": True,
    },
    "parseh-english": {
        "title": "Parseh English aligner (wav2vec2 XLSR-53 English; int8)",
        "licence": "Apache-2.0", "size_mb": 340, "languages": "English",
        "source": f"{HF}parseh/aligner-en (from jonatasgrosman/wav2vec2-large-xlsr-53-english), revision c0f89602",
        "repo": "parseh/aligner-en", "revision": "c0f8960268a23db8e3705ef24d3236e419739975",
        "files": {"model.int8.onnx": {"size": 356284613,
                                      "sha256": "731ccae6a5d1cddce647cd7c4a2faef9fb31d4a12eab64714e9ff7b6048e7d7b"},
                  "vocab.json": {"size": 300,
                                 "sha256": "1ec5eeced764da0e4a4d2e95c1c3470c3235222db0182088beac3e7c67eda8ff"}},
        "model": "model.int8.onnx", "tokens": "vocab.json",
        "blank": 0, "separator": "|", "normalize": True,
    },
}
DEFAULT_MODEL = "omnilingual-300m-int8"


class AlignerError(RuntimeError):
    """Readable; safe to show."""


class AgreementNeeded(AlignerError):
    """A model download was asked for without the owner's agreement (agreement_text says what to ask)."""


# ----- words ---------------------------------------------------------------------------------------------------------
def word_key(word: str) -> str:
    """The form two words are compared in: letters and digits only, one case, Urdu / Arabic spelling variants
    folded (speech_cleanup.normalize); "" for a token without letters (a dash, a full stop)."""
    return "".join(character for character in normalize(str(word))
                   if character.isalnum() or unicodedata.category(character) in ("Mn", "Mc", "Me"))


def _similarity(a: str, b: str) -> float:
    """How alike two word keys are (0..1); 0 when under MIN_RATIO (cheap bounds first)."""
    if a == b:
        return 1.0
    if not a or not b or 2 * min(len(a), len(b)) < MIN_RATIO * (len(a) + len(b)):
        return 0.0
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    if matcher.real_quick_ratio() < MIN_RATIO or matcher.quick_ratio() < MIN_RATIO:
        return 0.0
    ratio = matcher.ratio()
    return ratio if ratio >= MIN_RATIO else 0.0


_LATIN_VOWELS = re.compile(r"[aeiouyà-æè-ïò-öù-ü]+")


def syllables(word: str) -> int:
    """A rough count of a word's syllables, for sharing the bursts of sound among words: Latin by vowel groups,
    Devanagari by consonant and vowel letters (a virama removes one), Arabic script by letters (about two a
    syllable). 0 for a token without letters."""
    key = word_key(word)
    if not key:
        return 0
    arabic = devanagari = latin = 0
    for character in key:
        code = ord(character)
        if 0x0600 <= code <= 0x06FF or 0x0750 <= code <= 0x077F or 0xFB50 <= code <= 0xFDFF or 0xFE70 <= code <= 0xFEFF:
            arabic += 1
        elif 0x0900 <= code <= 0x097F:
            devanagari += 1
        elif character.isalpha():
            latin += 1
    if not latin and not arabic and not devanagari:
        return 0  # Digits only: no syllable count to guess from.
    if latin >= max(arabic, devanagari):
        return max(1, len(_LATIN_VOWELS.findall(key)))
    if devanagari >= arabic:
        letters = sum(1 for c in key if 0x0904 <= ord(c) <= 0x0939) - sum(1 for c in key if c == "्")
        return max(1, letters)
    return max(1, round(arabic / 2.2))


# ----- the DTW engine ------------------------------------------------------------------------------------------------
def _unique_anchors(text_keys: list[str], heard_keys: list[str]) -> list[tuple[int, int]]:
    """(text index, heard index) of the words that occur exactly once in both lists, as the longest chain in
    order (patience diff): sure matches that cut a long alignment into small pieces."""
    from collections import Counter
    counts_text, counts_heard = Counter(text_keys), Counter(heard_keys)
    where = {key: j for j, key in enumerate(heard_keys) if key and counts_heard[key] == 1}
    pairs = [(i, where[key]) for i, key in enumerate(text_keys) if key and counts_text[key] == 1 and key in where]
    tails_j: list[int] = []        # The smallest last heard index of a chain of each length.
    tails_at: list[int] = []       # The pair that ends that chain.
    links: list = [None] * len(pairs)
    for index, (_i, j) in enumerate(pairs):
        position = bisect_left(tails_j, j)
        links[index] = tails_at[position - 1] if position else None
        if position == len(tails_j):
            tails_j.append(j)
            tails_at.append(index)
        else:
            tails_j[position], tails_at[position] = j, index
    chain, cursor = [], tails_at[-1] if tails_at else None
    while cursor is not None:
        chain.append(pairs[cursor])
        cursor = links[cursor]
    chain.reverse()
    return chain


def align_pairs(text_keys: list[str], heard_keys: list[str]) -> list[tuple[int, int, str]]:
    """The warped alignment of text words to heard words: [(text index, heard index, kind)] where kind is "match",
    "two_to_one" (this text word and the one before it were heard as one heard word) or "one_to_two" (this text
    word was heard as this heard word and the one before it). The words unique to both lists are matched first
    (_unique_anchors); the stretches between them are aligned by dynamic programming (_align_band)."""
    n, m = len(text_keys), len(heard_keys)
    if not n or not m:
        return []
    pairs: list[tuple[int, int, str]] = []
    text_at = heard_at = 0
    for i, j in [*_unique_anchors(text_keys, heard_keys), (n, m)]:
        pairs.extend((a + text_at, b + heard_at, kind)
                     for a, b, kind in _align_band(text_keys[text_at:i], heard_keys[heard_at:j]))
        if i < n:
            pairs.append((i, j, "match"))
        text_at, heard_at = i + 1, j + 1
    return pairs


def _align_band(text_keys: list[str], heard_keys: list[str]) -> list[tuple[int, int, str]]:
    """align_pairs' dynamic programming over a band around the diagonal (BAND): a text word with no heard word,
    or a heard word not in the text, costs GAP_COST; a merge (two words heard as one, one as two) needs
    MERGE_RATIO and costs MERGE_COST more."""
    n, m = len(text_keys), len(heard_keys)
    if not n or not m:
        return []
    width = max(BAND, int(BAND_SHARE * max(n, m)))
    inf = float("inf")

    def bounds(i: int) -> tuple[int, int]:
        centre = i * m / n
        return max(0, int(centre - width)), min(m, int(centre + width) + 1)
    rows = []  # per i: (lo, hi, costs, steps); costs[j - lo] for j in [lo, hi]
    rows.append((0, m, [GAP_COST * j for j in range(m + 1)], [2] * (m + 1)))  # Heard words before the text: gaps.
    heard_pairs = [""] + [heard_keys[j - 1] + heard_keys[j] for j in range(1, m)]  # heard_pairs[j-1]: j-2 and j-1.
    memo: dict = {}

    def similar(a: str, b: str) -> float:
        if a == b:
            return 1.0
        value = memo.get((a, b))
        if value is None:
            value = memo[(a, b)] = _similarity(a, b)
        return value

    def padded(row, lo: int, hi: int) -> list:
        """The row's costs for j in [lo - 2, hi] (inf outside its band), so the loop indexes a plain list."""
        r_lo, r_hi, r_costs, _steps = row
        return [r_costs[j - r_lo] if r_lo <= j <= r_hi else inf for j in range(lo - 2, hi + 1)]
    for i in range(1, n + 1):
        lo, hi = bounds(i)
        lo = min(lo, m)
        costs, steps = [inf] * (hi - lo + 1), [0] * (hi - lo + 1)
        above = padded(rows[i - 1], lo, hi)             # above[j - lo + 2] is row i-1 at j.
        above2 = padded(rows[i - 2], lo, hi) if i >= 2 else None
        text = text_keys[i - 1]
        joined = (text_keys[i - 2] + text) if i >= 2 else ""
        for j in range(lo, hi + 1):
            k = j - lo
            best, step = above[k + 2] + GAP_COST, 1  # 1: text word i-1 unheard.
            if k >= 1:
                candidate = costs[k - 1] + GAP_COST  # 2: heard word j-1 extra.
                if candidate < best:
                    best, step = candidate, 2
            if j >= 1:
                heard = heard_keys[j - 1]
                similarity = similar(text, heard)
                if similarity:
                    candidate = above[k + 1] + 1.0 - similarity
                    if candidate < best:
                        best, step = candidate, 3  # 3: match.
                if above2 is not None and joined:
                    similarity = similar(joined, heard)
                    if similarity >= MERGE_RATIO:
                        candidate = above2[k + 1] + 1.0 - similarity + MERGE_COST
                        if candidate < best:
                            best, step = candidate, 4  # 4: two text words, one heard.
            if j >= 2:
                similarity = similar(text, heard_pairs[j - 1])
                if similarity >= MERGE_RATIO:
                    candidate = above[k] + 1.0 - similarity + MERGE_COST
                    if candidate < best:
                        best, step = candidate, 5  # 5: one text word, two heard.
            costs[k], steps[k] = best, step
        rows.append((lo, hi, costs, steps))
    pairs = []
    i, j = n, m
    lo, hi, costs, steps = rows[n]
    if not lo <= j <= hi:  # The band missed the corner (a very uneven pair of lists): no alignment.
        return []
    while i > 0 or j > 0:
        lo, hi, costs, steps = rows[i]
        step = steps[j - lo] if lo <= j <= hi else 1
        if i == 0:
            step = 2
        if step == 1:
            i -= 1
        elif step == 2:
            j -= 1
        elif step == 3:
            pairs.append((i - 1, j - 1, "match"))
            i, j = i - 1, j - 1
        elif step == 4:
            pairs.append((i - 1, j - 1, "two_to_one"))
            i, j = i - 2, j - 1
        else:
            pairs.append((i - 1, j - 1, "one_to_two"))
            i, j = i - 1, j - 2
    pairs.reverse()
    return pairs


def _anchors(words, heard, keys) -> tuple[list, list]:
    """(anchors, groups). anchors: per text word, [start, end] from whisper's own times where the word was heard,
    else None; a word heard as two takes both heard words' time. groups: [(first, last + 1, start, end)] for two
    text words whisper heard as ONE word - they share that span, placed inside it by the sound (_place). Times
    that run backwards are dropped."""
    heard_keys = [word_key(item[2]) for item in heard]
    anchors: list = [None] * len(words)
    groups: list = []
    for i, j, kind in align_pairs(keys, heard_keys):
        start, end = int(heard[j][0]), int(heard[j][1])
        if kind == "match":
            anchors[i] = [start, max(start, end)]
        elif kind == "two_to_one":
            groups.append((i - 1, i + 1, start, max(start, end)))
        else:
            anchors[i] = [int(heard[j - 1][0]), max(int(heard[j - 1][0]), end)]
    spans = {}
    for first, last, start, end in groups:
        for index in range(first, last):
            spans[index] = (start, end, (first, last, start, end))
    previous, kept_groups = None, []
    for index in range(len(words)):
        if anchors[index] is not None:
            start, end = anchors[index]
        elif index in spans:
            start, end = spans[index][:2]
        else:
            continue
        if previous is not None and (start < previous[0] or end < previous[1]):
            anchors[index] = None  # Out of order: whisper's times contradict each other here.
            spans.pop(index, None)
            continue
        previous = (start, end)
        if index in spans and spans[index][2] not in kept_groups:
            kept_groups.append(spans[index][2])
    kept_groups = [group for group in kept_groups if all(k in spans for k in range(group[0], group[1]))]
    return anchors, kept_groups


def _share(count_total: int, weights: list[int]) -> list[int]:
    """``count_total`` items shared among words by their weights: a word of weight 0 gets none, every other word at
    least one when there are enough, the rest by the largest remainders."""
    live = [w for w in weights if w > 0]
    if not live or count_total <= 0:
        return [0] * len(weights)
    total = sum(live)
    counts = [0] * len(weights)
    if count_total >= len(live):
        exact = [count_total * w / total if w > 0 else 0.0 for w in weights]
        counts = [max(1, int(value)) if w > 0 else 0 for value, w in zip(exact, weights)]
        order = sorted((index for index, w in enumerate(weights) if w > 0),
                       key=lambda index: exact[index] - counts[index], reverse=True)
        extra = count_total - sum(counts)
        for index in order:
            if extra <= 0:
                break
            counts[index] += 1
            extra -= 1
        while extra < 0:  # More than one each after the minimum: take from the words with the most.
            index = max((index for index in order if counts[index] > 1), key=lambda index: counts[index],
                        default=None)
            if index is None:
                break
            counts[index] -= 1
            extra += 1
    return counts


def _by_letters(words, left: int, right: int) -> list[list[int]]:
    """The words sharing [left, right] by their letters (a token without letters gets no time)."""
    weights = [max(0, len(word_key(word))) for word in words]
    total = sum(weights) or 1
    out, cursor = [], float(left)
    for weight in weights:
        span = (right - left) * weight / total
        out.append([round(cursor), round(cursor + span)])
        cursor += span
    return out


def _place(group, left: int, right: int, bursts_in) -> list[list[int]]:
    """The words of ``group`` inside [left, right]: by the bursts of sound there (``bursts_in(left, right)``,
    shared out by syllables) when there are at least as many bursts as words, else by letters."""
    weights = [syllables(word) for word in group]
    bursts = [burst for burst in (bursts_in(left, right) if bursts_in else []) if burst[1] > burst[0]]
    if bursts and len(bursts) >= sum(1 for weight in weights if weight > 0):
        counts = _share(len(bursts), weights)
        if sum(counts) == len(bursts):
            placed, cursor, position = [], left, 0
            for count in counts:
                if count == 0:
                    placed.append([cursor, cursor])
                    continue
                chosen = bursts[position:position + count]
                position += count
                placed.append([chosen[0][0], chosen[-1][1]])
                cursor = chosen[-1][1]
            return placed
    return _by_letters(group, left, right)


def _fill(words, anchors, groups, start_ms: int, end_ms: int, bursts_in) -> list[list[int]]:
    """Every word's time: the anchors as they are, each group placed inside its heard span, and the words between
    them placed by the bursts of sound in the gap (shared by syllables) or by letters when the gap has fewer
    bursts than words."""
    times: list = [None if anchor is None else list(anchor) for anchor in anchors]
    for first, last, start, end in groups:
        for offset, pair in enumerate(_place(words[first:last], start, end, bursts_in)):
            times[first + offset] = pair
    index = 0
    while index < len(words):
        if times[index] is not None:
            index += 1
            continue
        first = index
        while index < len(words) and times[index] is None:
            index += 1
        last = index  # Exclusive.
        left = times[first - 1][1] if first > 0 else start_ms
        right = times[last][0] if last < len(words) else end_ms
        for offset, pair in enumerate(_place(words[first:last], left, max(left, right), bursts_in)):
            times[first + offset] = pair
    out, previous = [], start_ms
    for pair in times:
        start = max(previous, min(int(pair[0]), end_ms))
        end = max(start, min(int(pair[1]), end_ms))
        out.append([start, end])
        previous = start
    return out


def syllable_bursts(levels, frame_ms: int, start_ms: int, end_ms: int, *, quiet, offset_ms: int = 0) -> list:
    """The bursts of sound [[start, end]] between start_ms and end_ms (ms of the recording) from a level per
    ``frame_ms`` (dBFS; levels[0] is at offset_ms): runs louder than ``quiet`` of at least MIN_BURST_MS, split
    where the level dips DIP_DB below the peaks on both sides (two syllables that touch)."""
    if quiet is None or not len(levels) or end_ms <= start_ms:
        return []
    first = max(0, (start_ms - offset_ms) // frame_ms)
    last = min(len(levels), -(-(end_ms - offset_ms) // frame_ms))
    if last <= first:
        return []
    part = [float(value) for value in levels[first:last]]
    count = len(part)
    smooth = [sum(part[max(0, k - 1):k + 2]) / len(part[max(0, k - 1):k + 2]) for k in range(count)]
    loud = [value > quiet for value in part]
    bursts = []
    k = 0
    while k < count:
        if not loud[k]:
            k += 1
            continue
        run_start = k
        while k < count and loud[k]:
            k += 1
        run_end = k
        # Peaks inside the run, then a split at each dip deep enough between two peaks.
        peaks = [p for p in range(run_start, run_end)
                 if (p == run_start or smooth[p] >= smooth[p - 1]) and (p + 1 >= run_end or smooth[p] > smooth[p + 1])]
        cuts = []
        for left_peak, right_peak in zip(peaks, peaks[1:]):
            dip = min(range(left_peak, right_peak + 1), key=lambda p: smooth[p])
            if smooth[dip] <= min(smooth[left_peak], smooth[right_peak]) - DIP_DB:
                cuts.append(dip)
        edges = [run_start, *cuts, run_end]
        for a, b in zip(edges, edges[1:]):
            if b > a:
                bursts.append([a, b])
    out = []
    for a, b in bursts:
        begin = offset_ms + (first + a) * frame_ms
        finish = offset_ms + (first + b) * frame_ms
        if finish - begin >= MIN_BURST_MS:
            out.append([max(start_ms, begin), min(end_ms, finish)])
    return [burst for burst in out if burst[1] > burst[0]]


def levels_of_samples(samples, rate: int = RATE, frame_ms: int = FRAME_MS) -> list[float]:
    """The level (dBFS) per frame of 16 kHz mono samples (floats -1..1): the tests' way in, like the speech map's."""
    import numpy as np
    hop = max(1, rate * frame_ms // 1000)
    data = np.asarray(samples, dtype=np.float64)
    count = -(-len(data) // hop)
    padded = np.concatenate([data, np.zeros(count * hop - len(data))])
    rms = np.sqrt(np.mean(padded.reshape(count, hop) ** 2, axis=1))
    with np.errstate(divide="ignore"):
        return np.maximum(20 * np.log10(np.maximum(rms, 1e-12)), -120.0).tolist()


def align_text(words, heard, *, start_ms: int, end_ms: int, levels=None, frame_ms: int = FRAME_MS,
               offset_ms: int = 0, quiet=None) -> list[list[int]]:
    """The DTW engine: [[start, end]] in the recording's ms for each of ``words`` (the text's words, as str.split
    gives them), inside [start_ms, end_ms]. ``heard``: whisper's words [[start, end, text], ...] of the recording
    (those near the range are used). ``levels``: the recording's level per ``frame_ms`` (dBFS; levels[0] at
    offset_ms) for the syllable energy, or None (then the words whisper missed share their gap by letters);
    ``quiet`` is the level at or below which a frame is quiet (transcription.quiet_level; measured here when not
    given). The times never run backwards."""
    words = [str(word) for word in words]
    if not words:
        return []
    start_ms, end_ms = int(start_ms), max(int(start_ms), int(end_ms))
    keys = [word_key(word) for word in words]
    nearby = sorted(([int(item[0]), int(item[1]), str(item[2])] for item in (heard or [])
                     if int(item[1]) >= start_ms - MARGIN_MS and int(item[0]) <= end_ms + MARGIN_MS),
                    key=lambda item: item[0])
    anchors, groups = _anchors(words, nearby, keys) if nearby else ([None] * len(words), [])
    anchors = [None if anchor is None else [max(start_ms, anchor[0]), min(end_ms, anchor[1])] for anchor in anchors]
    anchors = [None if anchor is not None and anchor[1] < anchor[0] else anchor for anchor in anchors]
    groups = [(first, last, max(start_ms, start), min(end_ms, end)) for first, last, start, end in groups
              if min(end_ms, end) > max(start_ms, start)]
    bursts_in = None
    if levels is not None and len(levels):
        if quiet is None:
            from transcription import quiet_level
            quiet = quiet_level([float(value) for value in levels])
        if quiet is not None:
            def bursts_in(left: int, right: int) -> list:
                return syllable_bursts(levels, frame_ms, left, right, quiet=quiet, offset_ms=offset_ms)
    return _fill(words, anchors, groups, start_ms, end_ms, bursts_in)


# ----- the CTC engine -------------------------------------------------------------------------------------------------
def read_tokens(path) -> list[str]:
    """The token table of a model: "token index" lines (tokens.txt, sherpa-onnx) or a {token: index} JSON
    (vocab.json, Hugging Face); the list's position is the index."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    table: dict[int, str] = {}
    if path.suffix.lower() == ".json":
        for token, index in json.loads(text).items():
            table[int(index)] = str(token)
    else:
        for line in text.splitlines():
            if not line.strip():
                continue
            token, _space, index = line.rpartition(" ")
            if not index.strip().isdigit():
                raise AlignerError(f"{path.name} is not a token table (a line without an index).")
            table[int(index)] = token if token else " "
    if not table:
        raise AlignerError(f"{path.name} holds no tokens.")
    return [table.get(index, "") for index in range(max(table) + 1)]


def _strip_marks(character: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", character) if unicodedata.category(c)[0] != "M")


def tokenize(words, tokens: list[str], separator: str | None) -> tuple[list[int], list[int]]:
    """(token ids, the word index of each id; -1 for a separator) for the text's words in a character
    vocabulary: each character as itself, else its other case, else without its marks (an Arabic harakat, a Latin
    accent); characters the model has no token for are left out. Words are separated by the separator token
    when the model has one."""
    index = {token: position for position, token in enumerate(tokens) if token}
    separator_id = index.get(separator) if separator else None
    ids, owners = [], []
    for position, word in enumerate(words):
        if separator_id is not None and ids:
            ids.append(separator_id)
            owners.append(-1)
        for character in str(word):
            if character.isspace():
                continue
            for candidate in (character, character.upper(), character.lower(), _strip_marks(character),
                              _strip_marks(character).lower()):
                if candidate and candidate in index:
                    ids.append(index[candidate])
                    owners.append(position)
                    break
    return ids, owners


def viterbi(log_probs, ids: list[int], blank: int) -> list[tuple[int, int]]:
    """The CTC forced path: for each token of ``ids``, (first frame, last frame + 1) along the best path through
    ``log_probs`` (frames x vocabulary, log probabilities) that spells the tokens with blanks allowed between them
    and required between two equal tokens. Raises AlignerError when the frames are too few."""
    import numpy as np
    lp = np.asarray(log_probs, dtype=np.float64)
    frames = len(lp)
    length = len(ids)
    if not length:
        return []
    states = 2 * length + 1
    labels = np.full(states, int(blank), dtype=np.int64)
    labels[1::2] = np.asarray(ids, dtype=np.int64)
    if frames < 1 or labels.max() >= lp.shape[1]:
        raise AlignerError("The model's vocabulary does not fit the text.")
    skip = np.zeros(states, dtype=bool)
    skip[3::2] = labels[3::2] != labels[1:-2:2]
    score = np.full(states, NEG)
    score[0] = lp[0, labels[0]]
    if states > 1:
        score[1] = lp[0, labels[1]]
    back = np.zeros((frames, states), dtype=np.int8)
    for t in range(1, frames):
        from_one = np.concatenate(([NEG], score[:-1]))
        from_two = np.concatenate(([NEG, NEG], score[:-2]))
        from_two[~skip] = NEG
        best = np.maximum(np.maximum(score, from_one), from_two)
        choice = np.where(best == from_two, 2, np.where(best == from_one, 1, 0)).astype(np.int8)
        choice[best <= NEG / 2] = 0
        back[t] = choice
        score = best + lp[t, labels]
    last = states - 1 if states == 1 or score[states - 1] >= score[states - 2] else states - 2
    if score[last] <= NEG / 2:
        raise AlignerError("The sound is too short for these words (the model needs more frames than it has).")
    path = np.zeros(frames, dtype=np.int64)
    state = last
    for t in range(frames - 1, -1, -1):
        path[t] = state
        state -= int(back[t, state])
    spans = []
    for token_index in range(length):
        where = np.flatnonzero(path == 2 * token_index + 1)
        spans.append((int(where[0]), int(where[-1]) + 1))
    return spans


class FakeCtcModel:
    """A CTC model made of a log-probability matrix (the tests): frames x vocabulary, with its tokens."""

    runtime = "fake"

    def __init__(self, log_probs, tokens: list[str], blank: int = 0, separator: str | None = "|",
                 normalize: bool = False):
        self.matrix, self.tokens, self.blank, self.separator, self.normalize = log_probs, list(tokens), blank, \
            separator, normalize
        self.heard = []

    def log_probs(self, samples):
        self.heard.append(len(samples))
        return self.matrix


class OnnxCtcModel:
    """A CTC speech model run by ONNX Runtime (onnx_runtime.session): 16 kHz mono samples in (the model's first
    input, (1, samples)), log probabilities per frame out (the first output's log-softmax over the vocabulary)."""

    runtime = "onnxruntime"

    def __init__(self, record: dict):
        from onnx_runtime import session
        self.record = record
        self.tokens = read_tokens(record["tokens_path"])
        self.blank = int(record.get("blank", 0))
        self.separator = record.get("separator")
        self.normalize = bool(record.get("normalize", True))
        self.session = session(record["model_path"])
        self.input_name = self.session.get_inputs()[0].name
        self.output_name = self.session.get_outputs()[0].name

    def log_probs(self, samples):
        import numpy as np
        data = np.asarray(samples, dtype=np.float32).reshape(1, -1)
        logits = self.session.run([self.output_name], {self.input_name: data})[0]
        logits = np.asarray(logits, dtype=np.float64)
        if logits.ndim == 3:
            logits = logits[0]
        peak = logits.max(axis=1, keepdims=True)
        return logits - peak - np.log(np.exp(logits - peak).sum(axis=1, keepdims=True))


def ctc_align(model, samples, words, *, rate: int = RATE, offset_ms: int = 0) -> list[list[int]]:
    """The CTC engine on one piece of sound: [[start, end]] (ms; offset_ms is the time of samples[0]) for each of
    ``words`` from the Viterbi forced path through the model's frames. A word the model has no tokens for takes
    the end of the word before it."""
    import numpy as np
    data = np.asarray(samples, dtype=np.float32)
    if len(data) < MIN_SAMPLES:
        data = np.concatenate([data, np.zeros(MIN_SAMPLES - len(data), dtype=np.float32)])
    if getattr(model, "normalize", False):
        data = (data - data.mean()) / (data.std() + 1e-7)
    ids, owners = tokenize(words, model.tokens, model.separator)
    if not ids:
        raise AlignerError("The model has no tokens for these words (another language's model?).")
    log_probs = model.log_probs(data)
    frames = len(log_probs)
    frame_ms = len(data) * 1000 / rate / max(1, frames)
    spans = viterbi(log_probs, ids, model.blank)
    out, previous = [], offset_ms
    for position in range(len(words)):
        own = [span for span, owner in zip(spans, owners) if owner == position]
        if not own:
            out.append([previous, previous])
            continue
        start = offset_ms + round(own[0][0] * frame_ms)
        end = offset_ms + round(own[-1][1] * frame_ms)
        start = max(previous, start)
        out.append([start, max(start, end)])
        previous = start
    return out


def _windows(times: list[list[int]], limit_ms: int = CTC_WINDOW_MS) -> list[tuple[int, int]]:
    """Runs of word indices [first, last) whose rough times span at most limit_ms; a run that would grow past the
    limit is cut at its widest gap between words when that gap is clearly wider than the others (a pause)."""
    windows, first = [], 0
    while first < len(times):
        last = first + 1
        while last < len(times) and times[last][1] - times[first][0] <= limit_ms:
            last += 1
        if last < len(times) and last - first > 2:
            gaps = sorted(times[k][0] - times[k - 1][1] for k in range(first + 1, last))
            cut = max(range(first + 1, last), key=lambda k: (times[k][0] - times[k - 1][1], k))
            widest = times[cut][0] - times[cut - 1][1]
            if widest >= 200 and widest > 2 * gaps[len(gaps) // 2]:
                last = cut
        windows.append((first, last))
        first = last
    return windows


def refine_with_ctc(model, words, rough, decode, *, progress=None, cancel_event=None) -> list[list[int]]:
    """The DTW engine's times refined by the CTC model, window by window (CTC_WINDOW_MS with CTC_MARGIN_MS of
    sound around each): ``decode(start_ms, end_ms)`` gives the recording's 16 kHz samples of a range. A window the
    model cannot align keeps its rough times."""
    times = [list(pair) for pair in rough]
    windows = _windows(times)
    for number, (first, last) in enumerate(windows):
        engine._check_cancel(cancel_event)
        begin = max(0, times[first][0] - CTC_MARGIN_MS)
        finish = times[last - 1][1] + CTC_MARGIN_MS
        if finish <= begin:
            continue
        try:
            samples = decode(begin, finish)
            exact = ctc_align(model, samples, words[first:last], offset_ms=begin)
        except (AlignerError, ValueError, RuntimeError, OSError):
            continue
        for offset, pair in enumerate(exact):
            times[first + offset] = pair
        if progress:
            progress(min(99, (number + 1) * 100 // max(1, len(windows))))
    out, previous = [], 0
    for start, end in times:
        start = max(previous, int(start))
        out.append([start, max(start, int(end))])
        previous = start
    return out


# ----- the models on disk ---------------------------------------------------------------------------------------------
def model_dir(data_dir, key: str) -> Path:
    return Path(data_dir).joinpath(*MODEL_ROOT) / key


def file_url(key: str, name: str) -> str:
    entry = CTC_MODELS[key]
    return f"{HF}{entry['repo']}/resolve/{entry['revision']}/{name}"


def agreement_text(key: str = DEFAULT_MODEL) -> str:
    """What the dialog asks before a download, in plain words."""
    entry = CTC_MODELS[key]
    return (f"Exact word times can use {entry['title']}: a {entry['size_mb']} MB download from {entry['source']}, "
            f"licence {entry['licence']}, for {entry['languages']}. It is checked against its published SHA-256 "
            "before it is used and runs on this PC only; nothing is sent anywhere. Download it now?")


def installed_model(data_dir, key: str | None = None) -> dict | None:
    """The install record of a CTC model ({key, model_path, tokens_path, blank, separator, normalize, sha256,
    installed}) when its files are on disk with their recorded sizes; the first installed model when ``key`` is
    None (DEFAULT_MODEL first)."""
    keys = [key] if key else [DEFAULT_MODEL, *(name for name in CTC_MODELS if name != DEFAULT_MODEL)]
    for name in keys:
        if name not in CTC_MODELS:
            continue
        folder = model_dir(data_dir, name)
        try:
            record = json.loads((folder / "install.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(record, dict):
            continue
        files = CTC_MODELS[name]["files"]
        complete = all((folder / file_name).is_file() and (folder / file_name).stat().st_size == spec["size"]
                       for file_name, spec in files.items())
        if complete and Path(record.get("model_path", "")).is_file() and Path(record.get("tokens_path", "")).is_file():
            return record
    return None


def _check_file(path: Path, spec: dict) -> str:
    """The file's SHA-256 after its size and (when published) its checksum are checked; a wrong file is removed."""
    size = path.stat().st_size if path.is_file() else -1
    if size != spec["size"]:
        path.unlink(missing_ok=True)
        raise AlignerError(f"{path.name} arrived with {size} bytes instead of {spec['size']}, so it was removed. "
                           "Try the download again.")
    digest = file_sha256(path)
    if spec.get("sha256") and digest != spec["sha256"]:
        path.unlink(missing_ok=True)
        raise AlignerError(f"{path.name} did not match its published SHA-256, so it was removed. Try the download "
                           "again.")
    if spec.get("lines"):
        count = sum(1 for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip())
        if count != spec["lines"]:
            path.unlink(missing_ok=True)
            raise AlignerError(f"{path.name} has {count} lines instead of {spec['lines']}, so it was removed.")
    return digest


def download_model(key: str, data_dir, *, agreed: bool = False, fetch=None, progress=None,
                   cancel_event=None) -> dict:
    """Download a CTC model's files into <data>/models/aligner/<key> and record them - ONLY with the owner's
    agreement (``agreed``; AgreementNeeded otherwise, with agreement_text to ask). ``fetch(url, target, size,
    sha256, progress, cancel_event)`` fetches one file (ai_local.download when not given: resuming, retrying,
    checked); every file is checked here again against its published size and SHA-256 and removed when wrong.
    ``progress(text, done, total)``. Returns the install record."""
    if key not in CTC_MODELS:
        raise AlignerError("Unknown alignment model.")
    if agreed is not True:
        raise AgreementNeeded(agreement_text(key))
    entry = CTC_MODELS[key]
    folder = model_dir(data_dir, key)
    folder.mkdir(parents=True, exist_ok=True)
    if fetch is None:
        fetch = _default_fetch
    digests = {}
    for file_name, spec in entry["files"].items():
        target = folder / file_name
        if not (target.is_file() and target.stat().st_size == spec["size"]
                and (not spec.get("sha256") or file_sha256(target) == spec["sha256"])):
            engine._check_cancel(cancel_event)
            step = (lambda done, total: progress(file_name, done, total)) if progress else None
            fetch(file_url(key, file_name), target, spec["size"], spec.get("sha256", ""), step, cancel_event)
        digests[file_name] = _check_file(target, spec)
    record = {"key": key, "title": entry["title"], "licence": entry["licence"], "source": entry["source"],
              "model_path": str(folder / entry["model"]), "tokens_path": str(folder / entry["tokens"]),
              "blank": entry["blank"], "separator": entry["separator"], "normalize": entry["normalize"],
              "sha256": digests, "installed": time.strftime("%Y-%m-%d %H:%M:%S")}
    (folder / "install.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    return record


def _default_fetch(url: str, target: Path, size: int, sha256: str, progress, cancel_event) -> Path:
    """The app's fetch: ai_local.download (resuming, retrying, checked) for a file with a published SHA-256; a
    small unpinned file (a token table) whole, checked by its size."""
    if sha256:
        from ai_local import download
        return download(url, target, size, sha256, progress=progress, cancel_event=cancel_event)
    return _fetch_unpinned(url, target, size, progress, cancel_event)


def _fetch_unpinned(url: str, target: Path, size: int, progress, cancel_event) -> Path:
    """One small file without a published checksum (a token table): fetched whole, checked by size."""
    import urllib.request
    request = urllib.request.Request(url, headers={"User-Agent": "Cutroom-Local/0.6"})
    temporary = target.with_name(target.name + ".part")
    with urllib.request.urlopen(request, timeout=60) as response, temporary.open("wb") as handle:
        done = 0
        while True:
            engine._check_cancel(cancel_event)
            block = response.read(1 << 16)
            if not block:
                break
            handle.write(block)
            done += len(block)
            if progress:
                progress(done, size)
    os.replace(temporary, target)
    return target


def load_model(data_dir, key: str | None = None):
    """The installed CTC model as an OnnxCtcModel, or None when none is installed, ONNX Runtime is missing or the
    file cannot be loaded (the DTW engine then works alone)."""
    record = installed_model(data_dir, key)
    if record is None:
        return None
    import onnx_runtime
    if not onnx_runtime.available():
        return None
    try:
        return OnnxCtcModel(record)
    except Exception as quiet_error:  # noqa: BLE001 - a damaged file, an unknown graph: the DTW engine works alone
        logging.getLogger("cutroom").warning(
            'The alignment model could not be loaded; the DTW engine is used: %s', quiet_error)
        return None


# ----- the recording --------------------------------------------------------------------------------------------------
def decode_samples(path, start_ms: int, end_ms: int, cancel_event=None):
    """The recording's sound from start_ms to end_ms as 16 kHz mono float32 samples (FFmpeg)."""
    import numpy as np
    engine._check_cancel(cancel_event)
    ffmpeg, _ffprobe = engine.discover_tools()
    span = max(1, int(end_ms) - int(start_ms))
    command = [ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-ss", engine._seconds(int(start_ms)), "-t",
               engine._seconds(span), "-i", str(path), "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(RATE),
               "-f", "s16le", "-"]
    done = proc_guard.run(command, capture_output=True, timeout=600, **engine._process_options())
    engine._check_cancel(cancel_event)
    if done.returncode != 0 or not done.stdout:
        raise AlignerError("The recording's sound could not be read.")
    usable = len(done.stdout) // 2 * 2
    return np.frombuffer(done.stdout[:usable], dtype="<i2").astype(np.float32) / 32768.0


def heard_in(transcript_words, start_ms: int, end_ms: int) -> list[list]:
    """Whisper's words of a transcript near a range (MARGIN_MS around it), in order."""
    return sorted(([int(item[0]), int(item[1]), str(item[2])] for item in (transcript_words or [])
                   if int(item[1]) >= start_ms - MARGIN_MS and int(item[0]) <= end_ms + MARGIN_MS),
                  key=lambda item: item[0])


def align_in_media(path, words, heard, *, start_ms: int, end_ms: int, data_dir=None, model=None,
                   cancel_event=None, progress=None) -> tuple[list[list[int]], str]:
    """Both engines on a recording: ([[start, end]] in the recording's ms for each word, the engine used -
    "ctc", "dtw" or "letters"). The speech map (speech_map.get_map, cached) gives the syllable energy; the
    installed CTC model (load_model(data_dir), or ``model``) refines the result when there is one."""
    import speech_map
    words = [str(word) for word in words]
    levels = quiet = None
    try:
        recording = speech_map.get_map(path, cancel_event)
    except engine.RenderCancelled:
        raise
    except Exception:  # noqa: BLE001 - no map: letters share the gaps
        recording = None
    if recording is not None:
        levels, quiet = recording.levels, recording.quiet_db()
    rough = align_text(words, heard, start_ms=start_ms, end_ms=end_ms, levels=levels, frame_ms=FRAME_MS, quiet=quiet)
    used = "dtw" if (heard or (levels is not None and quiet is not None)) else "letters"
    if progress:
        progress(10)
    if model is None and data_dir is not None:
        model = load_model(data_dir)
    if model is not None and words:
        exact = refine_with_ctc(model, words, rough, lambda a, b: decode_samples(path, a, b, cancel_event),
                                progress=(lambda value: progress(10 + value * 89 // 100)) if progress else None,
                                cancel_event=cancel_event)
        if exact != rough:
            used = "ctc"
        rough = exact
    if progress:
        progress(100)
    return rough, used


# ----- the timeline (what the window asks before and after a job) -----------------------------------------------------
def recording_under(project, caption):
    """The clip of the recording a caption is over: a switched-on, top-level video or sound clip with sound whose
    time covers the caption's middle; one with a transcript first, then the lowest track. None when there is
    none."""
    middle = (caption.start_ms + caption.end_ms) // 2
    order = {track.id: position for position, track in enumerate(project.tracks)}
    found = []
    for clip in project.clips:
        if clip.is_group or clip.parent_id or not clip.enabled or clip.id == caption.id:
            continue
        if clip.track_id not in order or not clip.start_ms <= middle < clip.end_ms:
            continue
        source = project.source(clip.source_id)
        if source.media_type not in ("Video", "Audio") or not source.has_audio:
            continue
        found.append((0 if source.transcript_words else 1, order[clip.track_id], clip))
    return min(found, key=lambda item: item[:2])[2] if found else None


def media_range(clip, start_ms: int, end_ms: int) -> tuple[int, int]:
    """A timeline range on a clip as the recording's media range (the clip's In, speed and position), clipped."""
    speed = clip.speed or 1.0
    start = clip.in_ms + round((start_ms - clip.start_ms) * speed)
    end = clip.in_ms + round((end_ms - clip.start_ms) * speed)
    return max(clip.in_ms, start), max(max(clip.in_ms, start), min(clip.out_ms, end))


def timeline_time(clip, media_ms: int) -> int:
    """The recording's media time as timeline time on a clip."""
    return clip.start_ms + round((media_ms - clip.in_ms) / (clip.speed or 1.0))


def script_lines(text: str) -> list[list[str]]:
    """A pasted script as lines of words (empty lines left out; a line is a caption's longest unit)."""
    return [line.split() for line in str(text).splitlines() if line.strip()]


def script_cues(lines: list[list[str]], times: list[list[int]], clip, fps, *, max_chars: int = 42) -> list:
    """Caption cues for insert_caption_template from a script's lines and every word's media times (in reading
    order): each line becomes captions of at most ``max_chars`` characters and subtitles.CAPTION_MAX_MS, cut only
    between words, with the words' times; then subtitles.tidy_caption_timing. Each cue: [start, end, text,
    [[start, end, word], ...]] (timeline ms)."""
    from subtitles import CAPTION_MAX_MS, tidy_caption_timing

    def cue_of(items: list) -> list:
        return [items[0][0], max(items[0][0] + 1, items[-1][1]), " ".join(item[2] for item in items), items]
    cues, position = [], 0
    for words in lines:
        current: list = []
        for word in words:
            start, end = times[position]
            position += 1
            first = timeline_time(clip, start)
            item = [first, max(first, timeline_time(clip, end)), word]
            if current and (len(" ".join(entry[2] for entry in current + [item])) > max_chars
                            or item[1] - current[0][0] > CAPTION_MAX_MS):
                cues.append(cue_of(current))
                current = []
            current.append(item)
        if current:
            cues.append(cue_of(current))
    return tidy_caption_timing(cues, fps)


# ----- the Editor command ---------------------------------------------------------------------------------------------
def retime_caption_words(self, clip_id: str, caption_id: str, words: list | None = None) -> list:
    """Exact times for a caption's words (the spoken-word highlight follows them), in one undo step. ``clip_id``:
    the clip of the recording the caption is over (a video or sound clip with sound); ``caption_id``: the caption
    (a text clip on a Captions track). ``words``: one [start_ms, end_ms] in the recording's media time per word of
    the caption's text, as the Captions panel's Re-time Words measured them from the sound; without it the
    caption's words are aligned to the recording's transcript words (whisper's own times; forced_aligner.align_text)
    inside the caption's time. Returns the word times set, in the caption's graphic time (ms from its In)."""
    def change(project) -> list:
        clip = project.clip(clip_id)
        source = project.source(clip.source_id)
        if clip.is_group or source.media_type not in ("Video", "Audio") or not source.has_audio:
            raise ValueError("Choose the clip of the recording: a video or sound clip with sound.")
        caption, caption_source = self._caption(project, caption_id)
        tokens = caption_source.graphic.text.split()
        if not tokens:
            raise ValueError("The caption has no words to time.")
        speed = clip.speed or 1.0

        def media(ms: int) -> int:  # Timeline time -> the recording's media time on this clip.
            return clip.in_ms + round((ms - clip.start_ms) * speed)
        start, end = media(caption.start_ms), media(caption.end_ms)
        if end <= clip.in_ms or start >= clip.out_ms:
            raise ValueError("The caption is not over this clip on the timeline. Choose the clip under it.")
        start, end = max(start, clip.in_ms), min(end, clip.out_ms)
        if words is None:
            if not source.transcript_words:
                raise ValueError(f"{source.name} has no transcript with word times. Transcribe it first (Auto "
                                 "Captions or Sequence > Transcribe Media Offline), or use Re-time Words in the "
                                 "Captions panel, which listens to the sound.")
            times = align_text(tokens, heard_in(source.transcript_words, start, end), start_ms=start, end_ms=end)
        else:
            if not isinstance(words, list) or len(words) != len(tokens):
                raise ValueError(f"words needs one [start_ms, end_ms] for each of the caption's {len(tokens)} words.")
            times = []
            for pair in words:
                if (not isinstance(pair, (list, tuple)) or len(pair) != 2
                        or any(type(value) is not int or value < 0 for value in pair)):
                    raise ValueError("Each word time is [start_ms, end_ms] in the recording's media time.")
                times.append([int(pair[0]), int(pair[1])])

        def graphic_time(ms: int) -> int:  # Media time -> the caption's graphic time (ms from its In).
            return caption.in_ms + clip.start_ms + round((ms - clip.in_ms) / speed) - caption.start_ms
        low, high = caption.in_ms, caption.in_ms + caption.duration_ms
        own = self._own_caption_source(project, caption)
        result, previous = [], low
        for pair in times:
            first = max(previous, min(high, max(low, graphic_time(pair[0]))))
            last = max(first, min(high, graphic_time(pair[1])))
            result.append([first, last])
            previous = first
        own.graphic.word_times = result
        return [list(pair) for pair in result]
    return self._change(change)


METHODS = {"retime_caption_words": retime_caption_words}


def attach(editor_class) -> None:
    """Give the Editor the caption.retime_words command method."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


__all__ = ["AgreementNeeded", "AlignerError", "CTC_MODELS", "DEFAULT_MODEL", "FakeCtcModel", "OnnxCtcModel",
           "agreement_text", "align_in_media", "align_pairs", "align_text", "attach", "ctc_align", "decode_samples",
           "download_model", "heard_in", "installed_model", "levels_of_samples", "load_model", "model_dir",
           "read_tokens", "refine_with_ctc", "retime_caption_words", "syllable_bursts", "syllables", "tokenize",
           "viterbi", "word_key"]
