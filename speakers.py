"""Speaker detection (plan v2 Phase C "Speaker detection"): "Speaker 1 / Speaker 2" turns for podcasts and
interviews, so the transcript shows a paragraph per turn, captions can carry the speaker's name or colour, one
speaker's turns can be selected or cut (the interviewer's questions), and a multicam edit can follow whoever speaks.

    diarize(samples or path, segments, n_speakers=None)   [(start_ms, end_ms, speaker, confidence), ...]
    detect_file(path, n_speakers=None, cache_dir=...)      the same for a media file, cached by the file's content

How it works without a model (the baseline, numpy only; FFmpeg decodes to 16 kHz mono):
- the speech segments come from the speech map (speech_map.py), so pauses, music and noise are left out;
- each segment is looked at through windows of 1.5 s, 0.75 s apart; a window's voice print is the mean and the
  spread of its MFCCs (the shape of the voice's spectrum: its formants and pitch region, not its loudness);
- the voice prints are grouped by agglomerative clustering (average linkage, cosine distance). The number of
  speakers is the grouping that separates best (the silhouette); one speaker when no grouping separates well
  enough (MIN_SILHOUETTE). Or the owner gives the number;
- windows become turns; a turn shorter than 1 s joins the neighbour it touches; every turn gets a confidence
  (how much nearer its windows are to their own speaker than to the next one).

An optional speaker-embedding model (an ONNX export of 3D-Speaker's CAM++, Apache-2.0) gives better voice prints
when its file is on this PC, its SHA-256 matches the one recorded here and ONNX Runtime is installed: the same
windows and the same clustering, only the voice print and the rule for "more than one speaker" change. The model's
prints group less tightly (a lower silhouette), so with them a grouping counts when its silhouette reaches
MODEL_MIN_SILHOUETTE and no two groups sound alike (the cosine of their mean prints at most MODEL_MAX_SIMILARITY);
measured on real recordings in docs/research/speakers.md.

The turns are stored on the media (Source.speakers, schema 17) by the speakers.detect command; the Editor methods
at the end (attached by command_catalog) rename, select and remove a speaker's turns, label captions and cut a
multicam edit to each speaker's angle. Times in turns are the recording's own media time (ms).
"""

from __future__ import annotations

import logging
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
import uuid

from checksums import file_sha256
import media_engine as engine
import proc_guard

RATE = 16000
WINDOW_MS = 1500             # A voice print is made from 1.5 s of speech ...
HOP_MS = 750                 # ... every 0.75 s.
MIN_WINDOW_MS = 400          # A speech segment shorter than this has no voice print of its own.
FRAME = 400                  # 25 ms analysis frames ...
FRAME_HOP = 160              # ... every 10 ms.
NFFT = 512
MEL_BANDS = 26
MFCC_COUNT = 13              # c0 (loudness) is left out of the voice print: c1..c12.
MODEL_MEL_BANDS = 80         # The embedding model hears 80 log-mel bands.
MIN_TURN_MS = 1000           # A turn shorter than this joins its neighbour.
JOIN_GAP_MS = 3000           # Two pieces of one speaker this close together are one turn.
MAX_SPEAKERS = 6
MIN_SILHOUETTE = 0.50        # A grouping must separate at least this well to count as more than one speaker
PREFER_FEWER = 0.05          # (one voice: 0.43 at most; two: 0.53 and more); fewer speakers win within this.
# The model's voice prints (CAM++) need their own rule (measured 14 November 2026, docs/research/speakers.md): one
# real voice reaches a silhouette of 0.17 at most, two real voices 0.21-0.31; the synthetic single voice reaches
# 0.21 but its two halves still sound alike (their mean prints' cosine 0.79; one voice: 0.56 and more; two voices:
# 0.06-0.44). So a grouping of model prints counts when both hold:
MODEL_MIN_SILHOUETTE = 0.15
MODEL_MAX_SIMILARITY = 0.50
MIN_CLUSTER_SHARE = 0.03     # A group with fewer windows than this share (and at least 2) is not a speaker.
MAX_CLUSTER_WINDOWS = 600    # More windows than this: the clustering looks at an even sample, then assigns all.
REFINE_ROUNDS = 3
CACHE_VERSION = 2            # 2: the model's own rule for the automatic count (14 November 2026).
DECODE_TIMEOUT_S = 3600
_KEY_BLOCK = 1 << 20

# Colours for "a colour per speaker" captions (video content, not the interface); the Brand Kit's go first.
SPEAKER_COLORS = ("#ffffff", "#ffd400", "#7fd1ff", "#ff9fb2", "#a6e3a1", "#f5c27a")
CAPTION_STYLES = ("names", "colors", "plain")

# ----- the optional embedding model (docs/research/speakers.md). Nothing is downloaded without the owner's
# agreement, and nothing at all while its SHA-256 is not recorded here. Recorded 14 November 2026 from the release
# asset (tag speaker-recongition-models, uploaded 14 October 2024); licence read on the ModelScope card (Apache
# License 2.0) and 3D-Speaker's LICENSE (Apache-2.0). Graph: input "x" [N, T, 80] float, output "embedding" [N, 512].
MODEL_ROOT = ("models", "speakers")
SPEAKER_MODELS = {
    "campplus-en-voxceleb": {
        "title": "3D-Speaker CAM++ speaker embeddings (English, VoxCeleb; ONNX export by sherpa-onnx)",
        "licence": "Apache-2.0", "size_mb": 28,
        "source": ("https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models "
                   "(export of modelscope iic/speech_campplus_sv_en_voxceleb_16k, 3D-Speaker)"),
        "url": ("https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/"
                "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx"),
        "file": "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx",
        "size": 29_596_978,
        "sha256": "357a834f702b80161e5b981182c038e18553c1f2ca752ed6cec2052365d4129b",
    },
}
DEFAULT_MODEL = "campplus-en-voxceleb"


class SpeakersError(RuntimeError):
    """Readable; safe to show."""


class AgreementNeeded(SpeakersError):
    """A model download was asked for without the owner's agreement (agreement_text says what to ask)."""


def _np():
    import numpy
    return numpy


# ----- the sound ------------------------------------------------------------------------------------------------------
def decode(path, cancel_event=None):
    """The file's first sound stream as 16 kHz mono int16 samples (FFmpeg). SpeakersError when there is none."""
    np = _np()
    engine._check_cancel(cancel_event)
    ffmpeg, _ffprobe = engine.discover_tools()
    command = [ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-i", str(path), "-map", "0:a:0", "-vn",
               "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"]
    process = proc_guard.popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **engine._process_options())
    deadline = time.monotonic() + DECODE_TIMEOUT_S
    pieces = []
    try:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise engine.RenderCancelled("Operation cancelled.")
            if time.monotonic() > deadline:
                raise SpeakersError("Reading the sound took too long.")
            chunk = process.stdout.read(RATE * 2 * 10)
            if not chunk:
                break
            pieces.append(chunk)
        code = process.wait(timeout=30)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        if process.stdout:
            process.stdout.close()
    data = b"".join(pieces)
    if code != 0 or len(data) < 2:
        raise SpeakersError("The recording's sound could not be read.")
    return np.frombuffer(data[:len(data) // 2 * 2], dtype="<i2")


def _float(samples):
    np = _np()
    samples = np.asarray(samples)
    if samples.dtype.kind == "i":
        return samples.astype(np.float32) / 32768.0
    return samples.astype(np.float32)


def speech_segments(samples=None, path=None, cancel_event=None) -> list[tuple[int, int]]:
    """The stretches with a voice (ms), from the speech map of the file (cached there) or of the samples."""
    import speech_map
    if path is not None:
        found = speech_map.get_map(path, cancel_event)
    else:
        found = speech_map.analyse_samples(_float(samples).astype("float64"))
    if found is None:
        return []
    return [(int(start), int(end)) for start, end in found.speech_runs()]


# ----- voice prints ---------------------------------------------------------------------------------------------------
_BANKS: dict = {}


def mel_bank(bands: int = MEL_BANDS, low: float = 60.0, high: float = 7600.0):
    """Triangular mel filters over the NFFT spectrum at RATE (bands x NFFT/2+1)."""
    key = (bands, low, high)
    if key not in _BANKS:
        np = _np()

        def to_mel(hz):
            return 2595.0 * np.log10(1.0 + hz / 700.0)

        def to_hz(mel):
            return 700.0 * (10 ** (mel / 2595.0) - 1.0)
        edges = to_hz(np.linspace(to_mel(low), to_mel(high), bands + 2)) / RATE * NFFT
        bins = np.arange(NFFT // 2 + 1, dtype=np.float64)
        bank = np.zeros((bands, NFFT // 2 + 1))
        for index in range(bands):
            left, centre, right = edges[index:index + 3]
            rise = (bins - left) / max(1e-9, centre - left)
            fall = (right - bins) / max(1e-9, right - centre)
            bank[index] = np.maximum(0.0, np.minimum(rise, fall))
        _BANKS[key] = bank
    return _BANKS[key]


def log_mel(samples, bands: int = MEL_BANDS):
    """Log mel energies of 25 ms frames every 10 ms (frames x bands); an empty array for too little sound."""
    np = _np()
    x = _float(samples).astype(np.float64)
    if len(x) < FRAME:
        return np.zeros((0, bands))
    x = np.append(x[0], x[1:] - 0.97 * x[:-1])  # Pre-emphasis: the voice's upper formants count too.
    count = 1 + (len(x) - FRAME) // FRAME_HOP
    index = np.arange(FRAME)[None, :] + FRAME_HOP * np.arange(count)[:, None]
    frames = x[index] * np.hanning(FRAME)
    power = np.abs(np.fft.rfft(frames, NFFT)) ** 2
    return np.log(power @ mel_bank(bands).T + 1e-10)


_DCT: dict = {}


def mfcc(log_mels):
    """MFCCs (frames x MFCC_COUNT) of log mel energies (an orthonormal DCT-II)."""
    np = _np()
    bands = log_mels.shape[1]
    if bands not in _DCT:
        n = np.arange(bands)
        matrix = np.cos(np.pi * np.arange(MFCC_COUNT)[:, None] * (2 * n[None, :] + 1) / (2 * bands))
        matrix *= np.sqrt(2.0 / bands)
        matrix[0] /= np.sqrt(2.0)
        _DCT[bands] = matrix
    return log_mels @ _DCT[bands].T


def baseline_print(samples):
    """The model-free voice print of a window: the mean and the spread of MFCC 1-12 (24 numbers)."""
    np = _np()
    coefficients = mfcc(log_mel(samples))[:, 1:]
    if not len(coefficients):
        return np.zeros(2 * (MFCC_COUNT - 1))
    return np.concatenate([coefficients.mean(axis=0), coefficients.std(axis=0)])


class ModelEmbedder:
    """Voice prints from a speaker-embedding model through ONNX Runtime (a session, or anything with the same
    get_inputs / run): 80 log-mel bands with their mean taken away, shaped [1, frames, 80]; the first output.
    ``min_silhouette`` / ``max_similarity``: the rule its prints need for the automatic count."""

    method = "model"
    min_silhouette = MODEL_MIN_SILHOUETTE
    max_similarity = MODEL_MAX_SIMILARITY

    def __init__(self, session, key: str = DEFAULT_MODEL):
        self.session = session
        self.key = key
        self.input_name = session.get_inputs()[0].name

    def __call__(self, samples):
        np = _np()
        features = log_mel(samples, MODEL_MEL_BANDS)
        if not len(features):
            features = np.zeros((1, MODEL_MEL_BANDS))
        features = (features - features.mean(axis=0)).astype(np.float32)[None, :, :]
        output = self.session.run(None, {self.input_name: features})[0]
        return np.asarray(output, dtype=np.float64).reshape(-1)


def windows_of(segments, window_ms: int = WINDOW_MS, hop_ms: int = HOP_MS) -> list[tuple[int, int, int]]:
    """(start_ms, end_ms, segment) windows over the speech segments: 1.5 s every 0.75 s, the last one ending with
    its segment; a segment shorter than a window is one window (none when it is under MIN_WINDOW_MS)."""
    out = []
    for number, (start, end) in enumerate(segments):
        if end - start < MIN_WINDOW_MS:
            continue
        if end - start <= window_ms:
            out.append((start, end, number))
            continue
        position = start
        while position + window_ms < end:
            out.append((position, position + window_ms, number))
            position += hop_ms
        out.append((end - window_ms, end, number))
    return out


# ----- clustering -----------------------------------------------------------------------------------------------------
def _normalized(prints):
    """Voice prints with the recording's mean print taken away, then of length one (for cosine distances). Each
    number keeps its own spread: making every spread one (z-scores) blew up numbers that hardly vary within one
    voice and made one speaker look like several (measured on the test voices, 13 November 2026)."""
    np = _np()
    data = np.asarray(prints, dtype=np.float64)
    data = data - data.mean(axis=0)
    length = np.linalg.norm(data, axis=1, keepdims=True)
    return data / np.where(length > 1e-12, length, 1.0)


def cosine_distances(a, b=None):
    np = _np()
    b = a if b is None else b
    return np.clip(1.0 - a @ b.T, 0.0, 2.0)


def _relabel(labels):
    """Labels 0, 1, ... in order of first appearance."""
    np = _np()
    order = {}
    for value in labels:
        order.setdefault(int(value), len(order))
    return np.array([order[int(value)] for value in labels], dtype=int)


def agglomerate(distances, max_k: int) -> dict:
    """Average-linkage clustering: {k: labels} for every count of groups from min(n, max_k) down to 1."""
    np = _np()
    n = len(distances)
    work = np.array(distances, dtype=np.float64)
    np.fill_diagonal(work, np.inf)
    sizes = np.ones(n)
    labels = np.arange(n)
    levels = {}
    count = n
    if count <= max_k:
        levels[count] = _relabel(labels)
    while count > 1:
        first, second = divmod(int(np.argmin(work)), n)
        if first > second:
            first, second = second, first
        merged = (sizes[first] * work[first] + sizes[second] * work[second]) / (sizes[first] + sizes[second])
        work[first, :] = merged
        work[:, first] = merged
        work[first, first] = np.inf
        work[second, :] = np.inf
        work[:, second] = np.inf
        sizes[first] += sizes[second]
        labels[labels == second] = first
        count -= 1
        if count <= max_k:
            levels[count] = _relabel(labels)
    return levels


def silhouette(distances, labels) -> float:
    """The mean silhouette of a grouping (-1 .. 1; 0 for a single group)."""
    np = _np()
    groups = sorted(set(int(value) for value in labels))
    if len(groups) < 2:
        return 0.0
    labels = np.asarray(labels)
    means = np.stack([distances[:, labels == group].sum(axis=1) for group in groups])
    sizes = np.array([(labels == group).sum() for group in groups], dtype=np.float64)
    position = np.array([groups.index(int(value)) for value in labels])
    rows = np.arange(len(labels))
    own_size = sizes[position]
    own = np.where(own_size > 1, means[position, rows] / np.maximum(1.0, own_size - 1), 0.0)
    other = means / sizes[:, None]
    other[position, rows] = np.inf
    nearest = other.min(axis=0)
    values = np.where(own_size > 1, (nearest - own) / np.maximum(1e-12, np.maximum(own, nearest)), 0.0)
    return float(values.mean())


def _absorb_small(distances, labels, minimum: int):
    """Groups with fewer than ``minimum`` members join the group they are nearest to on average."""
    np = _np()
    labels = np.array(labels)
    while True:
        groups, counts = np.unique(labels, return_counts=True)
        if len(groups) < 2 or counts.min() >= minimum:
            return _relabel(labels)
        small = groups[int(np.argmin(counts))]
        members = labels == small
        best, best_distance = None, np.inf
        for group in groups:
            if group == small:
                continue
            value = distances[np.ix_(members, labels == group)].mean()
            if value < best_distance:
                best, best_distance = group, value
        labels[members] = best


def group_similarity(prints, labels) -> float:
    """The highest cosine between two groups' mean voice prints (each print of length one first; the recording's
    mean is NOT taken away): near 1 when two groups sound alike, low for two different voices. 1.0 for one group."""
    np = _np()
    data = np.asarray(prints, dtype=np.float64)
    data = data / np.maximum(1e-12, np.linalg.norm(data, axis=1, keepdims=True))
    labels = np.asarray(labels)
    groups = sorted(set(int(value) for value in labels))
    if len(groups) < 2:
        return 1.0
    centres = np.stack([data[labels == group].mean(axis=0) for group in groups])
    centres = centres / np.maximum(1e-12, np.linalg.norm(centres, axis=1, keepdims=True))
    similarity = centres @ centres.T
    return float(similarity[np.triu_indices(len(groups), 1)].max())


def choose_groups(distances, n_speakers: int | None = None, *, min_silhouette: float = MIN_SILHOUETTE,
                  max_similarity: float | None = None, prints=None) -> tuple:
    """(labels, silhouette) for the windows: n_speakers groups when given, else the grouping that separates best
    among those reaching ``min_silhouette`` (and, with ``max_similarity`` and the raw ``prints``, whose groups do not
    sound alike: group_similarity at most max_similarity); one group when none does. Tiny groups (stray windows: a
    cough, a laugh) are no speaker."""
    np = _np()
    n = len(distances)
    if n == 0:
        return np.zeros(0, dtype=int), 0.0
    minimum = max(2, int(round(MIN_CLUSTER_SHARE * n)))
    wanted = None if n_speakers is None else max(1, min(int(n_speakers), n))
    levels = agglomerate(distances, min(n, max(MAX_SPEAKERS, wanted or 0) + 4))
    if wanted is not None:
        for k in sorted(levels):
            if k < wanted:
                continue
            labels = _absorb_small(distances, levels[k], minimum) if wanted > 1 else levels[k]
            if len(set(labels.tolist())) == wanted:
                return labels, silhouette(distances, labels)
        labels = levels[wanted]
        return labels, silhouette(distances, labels)
    options = []
    seen = set()
    for k in sorted(levels):
        if k < 2:
            continue
        labels = _absorb_small(distances, levels[k], minimum)
        groups = len(set(labels.tolist()))
        key = tuple(labels.tolist())
        if groups < 2 or groups > MAX_SPEAKERS or key in seen:
            continue
        seen.add(key)
        options.append((groups, silhouette(distances, labels), labels))
    top = max((score for _groups, score, _labels in options), default=0.0)
    if max_similarity is not None and prints is not None:
        options = [option for option in options if group_similarity(prints, option[2]) <= max_similarity]
    passing = [option for option in options if option[1] >= min_silhouette]
    if not passing:
        return np.zeros(n, dtype=int), top
    best = max(option[1] for option in passing)
    groups, score, labels = min((option for option in passing if option[1] >= best - PREFER_FEWER),
                                key=lambda option: option[0])
    return labels, score


def cluster(prints, n_speakers: int | None = None, *, min_silhouette: float = MIN_SILHOUETTE,
            max_similarity: float | None = None) -> tuple:
    """(labels per window, confidence per window, silhouette). Many windows: an even sample is clustered and every
    window then goes to its nearest speaker, refined a few rounds (k-means style). ``min_silhouette`` and
    ``max_similarity``: the rule for more than one speaker (choose_groups; the model's prints have their own)."""
    np = _np()
    raw = np.asarray(prints, dtype=np.float64)
    data = _normalized(prints)
    n = len(data)
    if n == 0:
        return np.zeros(0, dtype=int), np.zeros(0), 0.0
    if n == 1:
        return np.zeros(1, dtype=int), np.ones(1), 0.0
    sample = np.arange(n) if n <= MAX_CLUSTER_WINDOWS else np.linspace(0, n - 1, MAX_CLUSTER_WINDOWS).astype(int)
    sample_labels, score = choose_groups(cosine_distances(data[sample]), n_speakers, min_silhouette=min_silhouette,
                                         max_similarity=max_similarity, prints=raw[sample])
    count = int(sample_labels.max()) + 1 if len(sample_labels) else 1
    if count == 1:
        return np.zeros(n, dtype=int), np.ones(n), score
    labels = np.zeros(n, dtype=int)
    labels[sample] = sample_labels
    centroids = np.stack([data[sample][sample_labels == group].mean(axis=0) for group in range(count)])
    for _round in range(REFINE_ROUNDS):
        lengths = np.linalg.norm(centroids, axis=1, keepdims=True)
        centroids = centroids / np.where(lengths > 1e-12, lengths, 1.0)
        labels = np.argmin(cosine_distances(data, centroids), axis=1)
        present = [group for group in range(count) if (labels == group).any()]
        centroids = np.stack([data[labels == group].mean(axis=0) for group in present])
        count = len(present)
        if count == 1:
            return np.zeros(n, dtype=int), np.ones(n), score
    lengths = np.linalg.norm(centroids, axis=1, keepdims=True)
    centroids = centroids / np.where(lengths > 1e-12, lengths, 1.0)
    distance = cosine_distances(data, centroids)
    labels = np.argmin(distance, axis=1)
    own = distance[np.arange(n), labels]
    distance[np.arange(n), labels] = np.inf
    other = distance.min(axis=1)
    confidence = np.clip(other / np.maximum(1e-12, own + other), 0.0, 1.0)
    return _relabel(labels), confidence, score


# ----- turns ----------------------------------------------------------------------------------------------------------
def _join(turns, gap_ms: int = JOIN_GAP_MS) -> list[list]:
    """Neighbouring pieces of one speaker no further apart than gap_ms become one turn (confidence weighted by
    length)."""
    out: list[list] = []
    for start, end, speaker, confidence in sorted(turns, key=lambda turn: (turn[0], turn[1])):
        if out and out[-1][2] == speaker and start - out[-1][1] <= gap_ms:
            last = out[-1]
            before, now = last[1] - last[0], end - start
            last[3] = (last[3] * before + confidence * now) / max(1, before + now)
            last[1] = max(last[1], end)
        else:
            out.append([int(start), int(end), int(speaker), float(confidence)])
    return out


def merge_short_turns(turns, min_ms: int = MIN_TURN_MS, gap_ms: int = JOIN_GAP_MS) -> list[list]:
    """A turn shorter than min_ms takes the speaker of the neighbour it is closest to (within gap_ms; the longer
    one on a tie) and joins it; repeated, shortest first. A short turn with no neighbour that near stays (a lone
    "Yes." after a long silence). Its confidence counts as 0.5 in the joined turn."""
    turns = _join(turns, gap_ms)
    while True:
        candidates = []
        for index, (start, end, speaker, _confidence) in enumerate(turns):
            if end - start >= min_ms:
                continue
            near = []
            if index > 0 and turns[index - 1][2] != speaker and start - turns[index - 1][1] <= gap_ms:
                previous = turns[index - 1]
                near.append((start - previous[1], -(previous[1] - previous[0]), index - 1))
            if index + 1 < len(turns) and turns[index + 1][2] != speaker and turns[index + 1][0] - end <= gap_ms:
                following = turns[index + 1]
                near.append((following[0] - end, -(following[1] - following[0]), index + 1))
            if near:
                candidates.append((end - start, index, min(near)[2]))
        if not candidates:
            return [[start, end, speaker, round(float(confidence), 2)] for start, end, speaker, confidence in turns]
        _length, index, neighbour = min(candidates)
        turns[index] = [turns[index][0], turns[index][1], turns[neighbour][2], 0.5]
        turns = _join(turns, gap_ms)


def turns_from_windows(windows, labels, confidence, segments) -> list[list]:
    """Turns from the labelled windows: each segment is shared among its windows at the midpoints between their
    centres; segments without a window of their own take the nearest window's speaker."""
    pieces = []
    by_segment: dict = {}
    for (start, end, segment), label, sure in zip(windows, labels, confidence):
        by_segment.setdefault(segment, []).append(((start + end) // 2, int(label), float(sure)))
    centres = sorted((centre, label, sure) for items in by_segment.values() for centre, label, sure in items)
    for number, (start, end) in enumerate(segments):
        items = by_segment.get(number)
        if not items:
            if not centres:
                continue
            middle = (start + end) // 2
            centre, label, sure = min(centres, key=lambda item: abs(item[0] - middle))
            pieces.append([start, end, label, sure * 0.5])
            continue
        edge = start
        for position, (centre, label, sure) in enumerate(items):
            stop = end if position + 1 == len(items) else (centre + items[position + 1][0]) // 2
            if stop > edge:
                pieces.append([edge, stop, label, sure])
            edge = stop
    return pieces


def renumber(turns) -> list[list]:
    """Speakers numbered 0, 1, ... by when they first speak."""
    order: dict = {}
    for turn in sorted(turns, key=lambda item: item[0]):
        order.setdefault(int(turn[2]), len(order))
    return [[int(turn[0]), int(turn[1]), order[int(turn[2])], round(float(turn[3]), 2)]
            for turn in sorted(turns, key=lambda item: item[0])]


def diarize(source, segments=None, n_speakers: int | None = None, *, embedder=None, cancel_event=None,
            progress=None) -> list[tuple[int, int, int, float]]:
    """Speaker turns [(start_ms, end_ms, speaker, confidence)] of a recording: ``source`` is 16 kHz mono samples
    (int16 or floats from -1 to 1) or a media file's path; ``segments`` the speech stretches in ms (the speech map's
    when None); ``n_speakers`` the number of speakers when known; ``embedder`` a voice-print function (the
    baseline's MFCC statistics when None). Speakers are numbered by when they first speak."""
    np = _np()
    path = None
    if isinstance(source, (str, Path)):
        path = source
        samples = decode(source, cancel_event)
    else:
        samples = np.asarray(source)
    if n_speakers is not None and (type(n_speakers) is not int or not 1 <= n_speakers <= MAX_SPEAKERS):
        raise SpeakersError(f"The number of speakers is 1 to {MAX_SPEAKERS}, or automatic.")
    if segments is None:
        segments = speech_segments(path=path, cancel_event=cancel_event) if path is not None \
            else speech_segments(samples)
    length_ms = len(samples) * 1000 // RATE
    segments = sorted((max(0, int(start)), min(length_ms, int(end))) for start, end in segments
                      if min(length_ms, int(end)) > max(0, int(start)))
    if not segments:
        raise SpeakersError("No speech was found in the recording, so there are no speakers to tell apart.")
    windows = windows_of(segments)
    if not windows:
        return [(start, end, 0, 1.0) for start, end in segments]
    voice = embedder or baseline_print
    prints = []
    for number, (start, end, _segment) in enumerate(windows):
        if number % 50 == 0:
            engine._check_cancel(cancel_event)
            if progress:
                progress(min(90, number * 90 // len(windows)))
        prints.append(voice(samples[start * RATE // 1000:end * RATE // 1000]))
    labels, confidence, _score = cluster(np.stack(prints), n_speakers,
                                         min_silhouette=getattr(voice, "min_silhouette", MIN_SILHOUETTE),
                                         max_similarity=getattr(voice, "max_similarity", None))
    turns = merge_short_turns(turns_from_windows(windows, labels, confidence, segments))
    if progress:
        progress(100)
    return [tuple(turn) for turn in renumber(turns)]


# ----- the model on disk ----------------------------------------------------------------------------------------------
def model_path(data_dir, key: str = DEFAULT_MODEL) -> Path:
    return Path(data_dir).joinpath(*MODEL_ROOT) / SPEAKER_MODELS[key]["file"]


def agreement_text(key: str = DEFAULT_MODEL) -> str:
    entry = SPEAKER_MODELS[key]
    return (f"Speaker detection can use {entry['title']}: about {entry['size_mb']} MB from {entry['source']}, "
            f"licence {entry['licence']}. It is checked against its recorded SHA-256 before it is used and runs on "
            "this PC only; nothing is sent anywhere. Download it now?")


def model_status(data_dir, key: str = DEFAULT_MODEL) -> tuple[Path | None, str]:
    """(the model file when it may be used, else None; why not, in plain words). A file is used only when its
    SHA-256 matches the one recorded here: never a file of unknown origin."""
    entry = SPEAKER_MODELS[key]
    path = model_path(data_dir, key)
    if not path.is_file():
        return None, "The speaker model is not on this PC; the built-in voice prints are used."
    if len(entry["sha256"]) != 64:
        return None, ("The speaker model's checksum is not recorded yet (docs/research/speakers.md), so the file "
                      "is not used; the built-in voice prints are used.")
    if file_sha256(path) != entry["sha256"]:
        return None, "The speaker model file does not match its recorded checksum, so it is not used."
    return path, ""


def load_embedder(data_dir, key: str = DEFAULT_MODEL):
    """A ModelEmbedder when the checked model file and ONNX Runtime are both here; None otherwise (the baseline)."""
    if data_dir is None:
        return None
    path, _why = model_status(data_dir, key)
    if path is None:
        return None
    import onnx_runtime
    if not onnx_runtime.available():
        return None
    try:
        return ModelEmbedder(onnx_runtime.session(path), key)
    except Exception as quiet_error:  # noqa: BLE001 - a damaged file, an unknown graph: the baseline works alone
        logging.getLogger("cutroom").warning(
            'The speaker model could not be loaded; the baseline is used: %s', quiet_error)
        return None


def download_model(data_dir, key: str = DEFAULT_MODEL, *, agreed: bool = False, fetch=None, progress=None,
                   cancel_event=None) -> Path:
    """Fetch the model into <data>/models/speakers - only with the owner's agreement and only once its size and
    SHA-256 are recorded in SPEAKER_MODELS (until then it refuses in plain words). ``fetch(url, target, size,
    sha256, progress=, cancel_event=)`` is ai_local.download when not given; the file is checked again here."""
    if key not in SPEAKER_MODELS:
        raise SpeakersError("Unknown speaker model.")
    entry = SPEAKER_MODELS[key]
    if len(entry["sha256"]) != 64 or not entry["size"]:
        raise SpeakersError("The speaker model's checksum is not recorded yet, so Cutroom does not fetch it "
                            "(docs/research/speakers.md says how to add it). The built-in voice prints work "
                            "without it.")
    if agreed is not True:
        raise AgreementNeeded(agreement_text(key))
    if fetch is None:
        from ai_local import download as fetch
    target = model_path(data_dir, key)
    target.parent.mkdir(parents=True, exist_ok=True)
    fetch(entry["url"], target, entry["size"], entry["sha256"], progress=progress, cancel_event=cancel_event)
    if not target.is_file() or file_sha256(target) != entry["sha256"]:
        target.unlink(missing_ok=True)
        raise SpeakersError("The speaker model did not match its recorded checksum, so it was removed.")
    return target


# ----- a file's turns, cached -----------------------------------------------------------------------------------------
def content_key(path) -> str:
    """The file's size and its first and last MiB (a renamed or copied file keeps its result; a changed one
    does not)."""
    path = Path(path)
    size = path.stat().st_size
    digest = hashlib.sha256(f"{size}|".encode("ascii"))
    with path.open("rb") as handle:
        digest.update(handle.read(_KEY_BLOCK))
        if size > _KEY_BLOCK:
            handle.seek(max(_KEY_BLOCK, size - _KEY_BLOCK))
            digest.update(handle.read(_KEY_BLOCK))
    return digest.hexdigest()[:32]


def _cache_file(cache_dir, path, n_speakers, method: str) -> Path | None:
    if not cache_dir:
        return None
    key = hashlib.sha256(f"{CACHE_VERSION}|{content_key(path)}|{n_speakers or 'auto'}|{method}".encode()).hexdigest()
    return Path(cache_dir) / f"{key[:32]}.json"


def detect_file(path, n_speakers: int | None = None, *, cache_dir=None, data_dir=None, cancel_event=None,
                progress=None) -> dict:
    """{"turns": [[start, end, speaker, confidence], ...], "count", "method", "cached"} for a media file; read from
    <cache_dir> when the same content was looked at the same way before."""
    embedder = load_embedder(data_dir)
    method = f"model:{embedder.key}" if embedder is not None else "voice prints"
    cache = _cache_file(cache_dir, path, n_speakers, method)
    if cache is not None and cache.is_file():
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("turns"), list):
                return {**data, "cached": True}
        except (OSError, ValueError):
            pass
    turns = [list(turn) for turn in diarize(path, None, n_speakers, embedder=embedder, cancel_event=cancel_event,
                                            progress=progress)]
    result = {"turns": turns, "count": len({turn[2] for turn in turns}), "method": method}
    if cache is not None:
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            temporary = cache.parent / f".{cache.name}.{uuid.uuid4().hex}.part"
            temporary.write_text(json.dumps(result), encoding="utf-8")
            os.replace(temporary, cache)
        except OSError:
            pass  # Made again next time.
    return {**result, "cached": False}


# ----- turns on the timeline ------------------------------------------------------------------------------------------
def check_turns(turns, duration_ms: int) -> list[list]:
    """Turns as stored: [[start, end, speaker, confidence]] in media time, inside the media, in order, speakers
    numbered by first appearance. ValueError for anything else."""
    if not isinstance(turns, (list, tuple)) or len(turns) > 100000:
        raise ValueError("Speaker turns are a list of [start_ms, end_ms, speaker, confidence].")
    out = []
    for turn in turns:
        if (not isinstance(turn, (list, tuple)) or len(turn) not in (3, 4)
                or any(type(value) is not int for value in turn[:3])):
            raise ValueError("Each speaker turn is [start_ms, end_ms, speaker, confidence] (whole ms, speaker 0, "
                             "1, ...).")
        start, end, speaker = int(turn[0]), min(int(turn[1]), int(duration_ms)), int(turn[2])
        confidence = float(turn[3]) if len(turn) == 4 else 1.0
        if not 0 <= start < end or not 0 <= speaker < 20 or not 0 <= confidence <= 1:
            raise ValueError("A speaker turn must lie inside the media, with a speaker from 0 and a confidence "
                             "from 0 to 1.")
        out.append([start, end, speaker, confidence])
    return renumber(out)


def record_of(source) -> dict:
    data = getattr(source, "speakers", None) or {}
    return data if isinstance(data, dict) else {}


def names_of(source) -> list[str]:
    return list(record_of(source).get("names", []))


def speaker_name(source, index: int) -> str:
    names = names_of(source)
    return names[index] if 0 <= index < len(names) else f"Speaker {index + 1}"


def speaker_at(source, media_ms: int) -> int:
    """The speaker whose turn holds this media time (-1 for none)."""
    for start, end, speaker, _confidence in record_of(source).get("turns", []):
        if start <= media_ms < end:
            return int(speaker)
    return -1


def _top_clips(project, source_id: str) -> list:
    return [clip for clip in project.clips if clip.source_id == source_id and clip.enabled and not clip.is_group
            and not clip.parent_id]


def timeline_turns(project, source_id: str) -> list[list]:
    """The source's turns where its clips play them: [[start_ms, end_ms, speaker, confidence], ...] in sequence
    time, in order (each clip's In, speed and position)."""
    source = project.source(source_id)
    turns = record_of(source).get("turns", [])
    out = []
    for clip in _top_clips(project, source_id):
        speed = clip.speed or 1.0
        for start, end, speaker, confidence in turns:
            low, high = max(start, clip.in_ms), min(end, clip.out_ms)
            if high <= low:
                continue
            first = clip.start_ms + round((low - clip.in_ms) / speed)
            last = clip.start_ms + round((high - clip.in_ms) / speed)
            if last > first:
                out.append([first, last, int(speaker), float(confidence)])
    return sorted(out)


def _merge(spans) -> list[list[int]]:
    out: list[list[int]] = []
    for start, end in sorted(spans):
        if out and start <= out[-1][1]:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([int(start), int(end)])
    return out


def _source_with_turns(project, clip_id: str):
    clip = project.clip(clip_id)
    source = project.source(clip.source_id)
    if not record_of(source).get("turns"):
        raise ValueError(f"{source.name} has no speaker turns yet. Detect them first (Editing Tools > Detect "
                         "Speakers...).")
    return clip, source


def _index_of(source, speaker: int) -> int:
    count = len(names_of(source))
    if type(speaker) is not int or not 1 <= speaker <= count:
        raise ValueError(f"Choose a speaker from 1 to {count}.")
    return speaker - 1


def speaker_colors(kit: dict | None = None) -> list[str]:
    """Caption colours per speaker: the Brand Kit's text, accent and highlight colours first, then the defaults."""
    colours = []
    for role in ("text", "accent", "caption_highlight", "primary"):
        value = ((kit or {}).get("colors") or {}).get(role, "")
        if (isinstance(value, str) and len(value) == 7 and value[0] == "#"
                and all(char in "0123456789abcdefABCDEF" for char in value[1:]) and value.lower() not in colours):
            colours.append(value.lower())
    for value in SPEAKER_COLORS:
        if value not in colours:
            colours.append(value)
    return colours


def follow_cuts(turns, angles: dict, wide: str = "", min_shot_ms: int = 2000) -> list[tuple[int, str]]:
    """[(at_ms, track_id)] camera cuts for turns in sequence time: each speaker's angle at their turn start, the
    wide angle where two speakers overlap (when given), never a shot shorter than min_shot_ms (a cut that would
    come sooner waits until the shot before has lasted that long, and is left out when the turn is over by then)
    and never a cut to the angle already showing."""
    cuts: list[tuple[int, str]] = []
    showing, last_cut, previous_end, previous_speaker = None, None, None, None
    for start, end, speaker, _confidence in sorted(turns):
        target = angles.get(int(speaker), "")
        if previous_end is not None and start < previous_end and speaker != previous_speaker and wide:
            target = wide
        if not target:
            target = wide
        previous_end = end if previous_end is None else max(previous_end, end)
        previous_speaker = speaker
        if not target or target == showing:
            continue
        at = int(start) if last_cut is None else max(int(start), last_cut + int(min_shot_ms))
        if at >= end:
            continue
        cuts.append((at, target))
        showing, last_cut = target, at
    return cuts


# ----- the Editor commands --------------------------------------------------------------------------------------------
CACHE_DIR = None   # The window sets <data>/cache/speakers before detecting (None: no cache).
DATA_DIR = None    # The window sets the data folder (the optional model lives there).


def detect_speakers(self, clip_id: str, count: int | None = None, turns: list | None = None) -> int:
    """Find who speaks when in the clip's recording and store the turns on the media (every clip of it shows
    them), in one undo step. ``count``: the number of speakers (automatic when not given). ``turns``: turns already
    found ([start_ms, end_ms, speaker, confidence] in media time, as Editing Tools > Detect Speakers... measures them
    in the background); without them the recording is listened to now. Names given before are kept. Returns the
    number of speakers."""
    clip = self.project.clip(clip_id)
    source = self.project.source(clip.source_id)
    if clip.is_group or source.media_type not in ("Video", "Audio") or not source.has_audio:
        raise ValueError("Choose a clip of a recording with sound (a video or sound file).")
    if count is not None and (type(count) is not int or not 1 <= count <= MAX_SPEAKERS):
        raise ValueError(f"The number of speakers is 1 to {MAX_SPEAKERS}, or automatic.")
    method = "given"
    if turns is None:
        try:
            result = detect_file(source.path, count, cache_dir=CACHE_DIR, data_dir=DATA_DIR)
        except (SpeakersError, engine.MediaError, OSError) as error:
            raise ValueError(f"The speakers of {source.name} could not be found: {error}") from error
        turns, method = result["turns"], result["method"]
    checked = check_turns(turns, source.duration_ms)

    def change(project) -> int:
        target = project.source(source.id)
        total = 1 + max((turn[2] for turn in checked), default=-1)
        old = names_of(target)
        names = [old[index] if index < len(old) else f"Speaker {index + 1}" for index in range(total)]
        target.speakers = {"turns": [list(turn) for turn in checked], "names": names, "method": method} \
            if checked else {}
        return total
    return self._change(change)


def rename_speaker(self, clip_id: str, speaker: int, name: str) -> None:
    """Give a detected speaker a name ("Speaker 2" becomes "Mufti Sahib"): the transcript's paragraphs and the
    speaker captions use it. ``speaker`` counts from 1. One undo."""
    cleaned = " ".join(str(name).split()) if isinstance(name, str) else ""
    if not cleaned or len(cleaned) > 40 or ":" in cleaned:
        raise ValueError("A speaker's name is one line of 1 to 40 characters, without a colon.")

    def change(project) -> None:
        _clip, source = _source_with_turns(project, clip_id)
        index = _index_of(source, speaker)
        names = names_of(source)
        if cleaned.casefold() in {other.casefold() for number, other in enumerate(names) if number != index}:
            raise ValueError(f"Another speaker is already called {cleaned}.")
        names[index] = cleaned
        source.speakers = {**record_of(source), "names": names}
    self._change(change)


def select_speaker(self, clip_id: str, speaker: int) -> list:
    """Every stretch of the sequence where one speaker talks (their turns, wherever the clips of the clip's
    recording play them), as [[start_ms, end_ms], ...] joined where they touch - ready for the range commands
    (timeline.extract_many and the like). ``speaker`` counts from 1. Changes nothing."""
    project = self.project
    clip, source = _source_with_turns(project, clip_id)
    index = _index_of(source, speaker)
    return _merge((start, end) for start, end, who, _confidence in timeline_turns(project, clip.source_id)
                  if who == index)


def remove_speaker(self, clip_id: str, speaker: int) -> int:
    """Cut out every turn of one speaker (the interviewer's questions, say) wherever the clip's recording plays
    them, and close the gaps on every unlocked track - one undo. Cuts fall on frames; a turn that would cut a
    protected part (recitation, quotations) is refused with the editor's sentence. ``speaker`` counts from 1.
    Returns the ms removed."""
    def change(project) -> int:
        clip, source = _source_with_turns(project, clip_id)
        index = _index_of(source, speaker)
        spans = []
        for start, end, who, _confidence in timeline_turns(project, clip.source_id):
            if who != index:
                continue
            first, last = self._on_frame(project, start), self._on_frame(project, end)
            if last > first:
                spans.append((first, last))
        ranges = _merge(spans)
        if not ranges:
            raise ValueError(f"{speaker_name(source, index)} does not speak in the clips on the timeline.")
        for start, end in ranges:
            self._range_for_lift(project, start, end)
            if not self.derived_build:
                self._refuse_protected_cut(project, start, end)
        for start, end in reversed(ranges):
            self._delete_range(project, start, end)
        return sum(end - start for start, end in ranges)
    return self._change(change)


def label_speaker_captions(self, style: str = "names", colors: list | None = None, track_id: str = "") -> int:
    """Show who speaks on the captions, from the detected speaker turns under each caption: "names" puts "Name: "
    before the words (subtitles.speaker_of reads it back), "colors" gives each speaker's captions their own text
    colour (``colors``: one "#rrggbb" per speaker; the defaults otherwise), "plain" takes the names away again.
    Every caption track, or only ``track_id``. Word timings stay with their words. One undo. Returns how many
    captions changed."""
    from subtitles import speaker_of, with_speaker
    if style not in CAPTION_STYLES:
        raise ValueError("The caption style is names, colors or plain.")
    palette = list(colors) if colors else list(SPEAKER_COLORS)
    import re
    if not palette or any(not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value)
                          for value in palette):
        raise ValueError('Each speaker colour is "#rrggbb".')

    def change(project) -> int:
        tracks = [track.id for track in self._caption_tracks(project) if not track_id or track.id == track_id]
        if not tracks:
            raise ValueError("There is no caption track to label." if not track_id else "Choose a caption track.")
        talkers = [(source, timeline_turns(project, source.id)) for source in project.sources
                   if record_of(source).get("turns")]
        if not talkers:
            raise ValueError("No media on the timeline has speaker turns yet. Detect them first (Editing Tools > "
                             "Detect Speakers...).")
        known = {name.casefold() for source, _turns in talkers for name in names_of(source)}
        changed = 0
        for clip in [clip for clip in project.clips if clip.track_id in tracks]:
            source = project.source(clip.source_id)
            if clip.is_group or source.graphic is None or source.graphic.kind != "text":
                continue
            best, best_overlap = None, 0
            for talker, turns in talkers:
                for start, end, who, _confidence in turns:
                    overlap = min(end, clip.end_ms) - max(start, clip.start_ms)
                    if overlap > best_overlap:
                        best, best_overlap = (talker, who), overlap
            text = source.graphic.text
            name, words = speaker_of(text)
            had_name = bool(name) and name.casefold() in known
            bare = words if had_name else text
            if style == "colors":
                if best is None:
                    continue
                colour = palette[best[1] % len(palette)]
                if source.graphic.color.lower() == colour.lower():
                    continue
                self._unlocked(project, clip.track_id, clip)
                own = self._own_caption_source(project, clip)
                own.graphic.color = colour
                changed += 1
                continue
            if style == "names":
                if best is None:
                    continue
                new_text = with_speaker(speaker_name(best[0], best[1]), bare)
            else:
                new_text = bare
            if new_text == text:
                continue
            self._unlocked(project, clip.track_id, clip)
            own = self._own_caption_source(project, clip)
            times = [list(pair) for pair in own.graphic.word_times]
            if times and len(times) == len(text.split()):
                removed = len(text.split()) - len(bare.split())
                times = times[removed:]
                added = len(new_text.split()) - len(bare.split())
                first = times[0][0] if times else 0
                times = [[first, first] for _ in range(added)] + times
                own.graphic.word_times = times
            self._set_caption_text(own, new_text)
            changed += 1
        if not changed:
            raise ValueError("No caption changed: they already show the speakers that way, or no speaker turn lies "
                             "under them.")
        return changed
    return self._change(change)


def follow_speakers(self, clip_id: str, angles: dict, wide_track_id: str = "", min_shot_ms: int = 2000,
                    picture_only: bool = False) -> list:
    """Multicam that follows the conversation: at each speaker's turn (from the clip's recording, where its clips
    play it) cut to that speaker's camera angle - ``angles`` maps a speaker number (from 1) to the video track of
    their angle - through multicam.cut_to_angle; where two speakers overlap, or a speaker has no angle, the
    ``wide_track_id`` angle when given. No shot is shorter than ``min_shot_ms``: a cut that would come sooner waits
    (and is left out when the turn is over by then). Cuts fall on frames. One undo. Returns the cut times."""
    from project import Editor
    if type(min_shot_ms) is not int or not 0 <= min_shot_ms <= 60000:
        raise ValueError("The shortest shot is 0 to 60 s.")
    if not isinstance(angles, dict) or not angles:
        raise ValueError("Give each speaker's camera angle: {speaker number: video track}.")

    def change(project) -> list:
        clip, source = _source_with_turns(project, clip_id)
        count = len(names_of(source))
        mapping = {}
        video = {track.id for track in project.tracks if track.kind == "Video"}
        for key, track in angles.items():
            try:
                number = int(key)
            except (TypeError, ValueError):
                number = 0
            if not 1 <= number <= count:
                raise ValueError(f"Speaker numbers are 1 to {count}.")
            if track not in video:
                raise ValueError("Each angle is a video track of the sequence.")
            mapping[number - 1] = track
        if wide_track_id and wide_track_id not in video:
            raise ValueError("The wide angle is a video track of the sequence.")
        cuts = follow_cuts(timeline_turns(project, clip.source_id), mapping, wide_track_id, min_shot_ms)
        inner = Editor(project)
        done = []
        for at, track in cuts:
            at = self._on_frame(project, at)
            if done and at <= done[-1]:
                continue
            try:
                inner.cut_to_angle(track, at, picture_only=picture_only)
            except ValueError:
                continue  # No angle clip under that time on the track: that cut is left out.
            done.append(at)
        if not done:
            raise ValueError("No cut could be made: stack the synced camera angles on video tracks under the "
                             "speaker turns first.")
        project.clips = inner.project.clips
        project.sources = inner.project.sources
        return done
    return self._change(change)


METHODS = {"detect_speakers": detect_speakers, "rename_speaker": rename_speaker, "select_speaker": select_speaker,
           "remove_speaker": remove_speaker, "label_speaker_captions": label_speaker_captions,
           "follow_speakers": follow_speakers}


def attach(editor_class) -> None:
    """Give the Editor the speakers.* and multicam.follow_speakers command methods."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


__all__ = ["AgreementNeeded", "CAPTION_STYLES", "DEFAULT_MODEL", "ModelEmbedder", "SPEAKER_MODELS", "SpeakersError",
           "agglomerate", "agreement_text", "attach", "baseline_print", "check_turns", "choose_groups", "cluster",
           "content_key", "decode", "detect_file", "diarize", "download_model", "follow_cuts", "load_embedder",
           "merge_short_turns", "model_path", "model_status", "renumber", "silhouette", "speaker_at",
           "speaker_colors", "speaker_name", "timeline_turns", "turns_from_windows", "windows_of"]
