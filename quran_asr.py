"""A second ear for Quran recitation (wave 2 H2; research deep-2026-11-13, report 02 rank 1).

Whisper hears recitation with many errors, so many Quran matches end "uncertain". This module runs a speech model
trained on recitation - NVIDIA's Arabic FastConformer (stt_ar_fastconformer_hybrid_large_pcd_v1.0, 115M parameters,
about 390 hours of EveryAyah recitation in its training data, CC BY 4.0), its CTC head only, exported to ONNX with
the sound preprocessing inside the graph (88 MB, int4 / int8) - and uses it in three ways:

1. Its own words (CTC greedy decoding, with each word's time) are matched against Tanzil's text by quran_match,
   exactly like Whisper's words.
2. quran_match.second_opinion joins the two lists: a match is certain only when Whisper and this model found the same
   verses, or when this model alone is strong (certain by every quran_match rule, a high confidence, and Tanzil's
   own words fit the sound well). Everything else stays a "Possible" (orange) match for the owner to check.
3. The verified Tanzil words of every match are force-aligned to the model's frames (forced_aligner.viterbi): each
   word gets its exact time, for karaoke-style verse captions (Match.word_times).

The model files are downloaded only on request (download_model), from one pinned release, and checked against
their published sizes and SHA-256 before use (and again when loaded). Without the model nothing changes: Whisper's
matches are used alone, as before. docs/research/quran-asr.md records the source, licence and measurements.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import json
import os
from pathlib import Path
import re
import struct
import time
import unicodedata

from checksums import file_sha256

# ----------------------------------------------------------------------------- the model files (pinned)
MODEL_KEY = "fastconformer-ar-ctc"
MODEL_ROOT = ("models", "quran_asr")
RELEASE = "https://github.com/yazinsai/tilawa/releases/download/v0.2.0/"  # Tilawa v0.2.0, 30 June 2026
FILES = {  # file: (bytes, SHA-256) as the release lists them (read 14 November 2026; GitHub asset digests and the
    #        release's own export_metadata.json agree)
    "fastconformer_full_mixed.onnx": (88307366, "4767182cd92975869f81a7e32700b14ca2b04e8dc97a15ff220a8697f4639488"),
    "vocab.json": (21062, "c55877f3bff8bc3aaefc160e8c2fb88cb349088d092513d40210ccfe535e671b"),
    "tokenizer.model": (254806, "1fcfa104fa448c979cc2537788947c6516827f403ecdc55c4895b77d28630ba4"),
}
MODEL_FILE, VOCAB_FILE, TOKENIZER_FILE = "fastconformer_full_mixed.onnx", "vocab.json", "tokenizer.model"
SIZE_MB = 89
LICENCE = "CC BY 4.0 (the model, NVIDIA); MIT (the ONNX export, Tilawa / offline-quran-validation)"
ATTRIBUTION = ("Quran recitation model: NVIDIA FastConformer-Hybrid Large (ar), "
               "stt_ar_fastconformer_hybrid_large_pcd_v1.0, "
               "by NVIDIA, licensed CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/). Changed: only the CTC "
               "head is used, exported to ONNX and quantised (by the Tilawa project, github.com/yazinsai/tilawa, "
               "v0.2.0, from github.com/Cyberistic/offline-quran-validation; MIT).")
BLANK = 1024                  # The CTC blank is the last of the 1 025 outputs.
RATE = 16000
CHUNK_MS = 25000              # The model hears about 25 s at a time (its attention grows with the square of the time),
CHUNK_MIN_MS, CHUNK_MAX_MS = 18000, 30000  # cut at the quietest point between 18 and 30 s (a pause between verses).
MIN_SAMPLES = 1600            # Under 0.1 s there is nothing to hear.
ALIGN_MARGIN_MS = 1000        # A match's words are aligned in its time with this much sound around it.

# The judgement (docs/research/quran-asr.md): this model's match alone is "strong" when quran_match would call it
# certain AND its confidence is at least STRONG_CONFIDENCE AND Tanzil's words, force-aligned to its frames, have a
# mean peak probability of at least STRONG_ALIGN.
STRONG_CONFIDENCE = 0.85
STRONG_ALIGN = 0.5


class QuranAsrError(RuntimeError):
    """Readable; safe to show."""


class AgreementNeeded(QuranAsrError):
    """A download was asked for without the owner's agreement (agreement_text says what to ask)."""


def model_dir(data_dir) -> Path:
    return Path(data_dir).joinpath(*MODEL_ROOT) / MODEL_KEY


def agreement_text() -> str:
    return (f"Quran matching can use a second listener trained on recitation: NVIDIA's Arabic FastConformer, a "
            f"{SIZE_MB} MB download from {RELEASE} (licence: {LICENCE}). It is checked against its published SHA-256 "
            "before it is used and runs on this PC only; nothing is sent anywhere. Download it now?")


def installed(data_dir) -> Path | None:
    """The model's folder when all its files are there with their pinned sizes; None otherwise."""
    folder = model_dir(data_dir)
    complete = all((folder / name).is_file() and (folder / name).stat().st_size == size
                   for name, (size, _sha) in FILES.items())
    return folder if complete else None


_VERIFIED: dict[tuple, bool] = {}


def verify(folder) -> None:
    """Every file's size and SHA-256 against the pinned values (remembered per file size and time); raises
    QuranAsrError naming the first file that differs."""
    folder = Path(folder)
    for name, (size, sha256) in FILES.items():
        path = folder / name
        try:
            stat = path.stat()
        except OSError:
            raise QuranAsrError(f"{name} of the recitation model is missing. Download the model again.") from None
        key = (str(path), stat.st_size, stat.st_mtime_ns)
        if _VERIFIED.get(key):
            continue
        if stat.st_size != size or file_sha256(path) != sha256:
            raise QuranAsrError(f"{name} of the recitation model is not the published file (its checksum differs). "
                                "Download the model again.")
        _VERIFIED[key] = True


def download_model(data_dir, *, agreed: bool = False, fetch=None, progress=None, cancel_event=None) -> Path:
    """Download the model's files into <data>/models/quran_asr/fastconformer-ar-ctc - only with the owner's agreement
    (``agreed``). ``fetch(url, target, size, sha256, progress, cancel_event)`` fetches one file (ai_local.download
    when not given: resuming, retrying, checked); each file is checked again here. Returns the folder."""
    if agreed is not True:
        raise AgreementNeeded(agreement_text())
    folder = model_dir(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    if fetch is None:
        def fetch(url, target, size, sha256, step, cancel):
            from ai_local import download
            return download(url, target, size, sha256, progress=step, cancel_event=cancel)
    for name, (size, sha256) in FILES.items():
        target = folder / name
        if target.is_file() and target.stat().st_size == size and file_sha256(target) == sha256:
            continue
        if cancel_event is not None and cancel_event.is_set():
            raise QuranAsrError("Download cancelled.")
        step = (lambda done, total, name=name: progress(name, done, total)) if progress else None
        fetch(RELEASE + name, target, size, sha256, step, cancel_event)
        if not target.is_file() or target.stat().st_size != size or file_sha256(target) != sha256:
            target.unlink(missing_ok=True)
            raise QuranAsrError(f"{name} did not match its published size and checksum, so it was removed. "
                                "Try the download again.")
    (folder / "install.json").write_text(json.dumps({
        "key": MODEL_KEY, "source": RELEASE, "licence": LICENCE, "attribution": ATTRIBUTION,
        "sha256": {name: sha for name, (_size, sha) in FILES.items()},
        "installed": time.strftime("%Y-%m-%d %H:%M:%S")}, indent=1), encoding="utf-8")
    return folder


# ----------------------------------------------------------------------------- the tokenizer (SentencePiece)
def _varint(data: bytes, index: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        byte = data[index]
        index += 1
        value |= (byte & 0x7F) << shift
        if byte < 0x80:
            return value, index
        shift += 7


def _fields(data: bytes):
    index = 0
    while index < len(data):
        key, index = _varint(data, index)
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, index = _varint(data, index)
        elif wire == 2:
            length, index = _varint(data, index)
            value, index = data[index:index + length], index + length
        elif wire == 5:
            value, index = data[index:index + 4], index + 4
        elif wire == 1:
            value, index = data[index:index + 8], index + 8
        else:
            raise QuranAsrError("The tokenizer file is damaged (an unknown field).")
        yield number, wire, value


def read_sentencepiece(data: bytes) -> tuple[list[tuple[str, float, int]], str]:
    """(pieces [(piece, score, type)], "bpe" / "unigram") from a SentencePiece model file (ModelProto: pieces = 1
    {piece = 1, score = 2, type = 3}; trainer_spec = 2 {model_type = 3: 1 unigram, 2 BPE})."""
    pieces, kind = [], "unigram"
    for number, wire, value in _fields(data):
        if number == 1 and wire == 2:
            piece, score, kind_of = "", 0.0, 1
            for inner, inner_wire, inner_value in _fields(value):
                if inner == 1 and inner_wire == 2:
                    piece = inner_value.decode("utf-8")
                elif inner == 2 and inner_wire == 5:
                    score = struct.unpack("<f", inner_value)[0]
                elif inner == 3 and inner_wire == 0:
                    kind_of = inner_value
            pieces.append((piece, score, kind_of))
        elif number == 2 and wire == 2:
            for inner, inner_wire, inner_value in _fields(value):
                if inner == 3 and inner_wire == 0:
                    kind = "bpe" if inner_value == 2 else "unigram"
    return pieces, kind


class Tokenizer:
    """SentencePiece encoding of words into the model's token ids, without the sentencepiece package: BPE merges
    by score (the higher score merges first), or unigram Viterbi segmentation. Each word is "▁" + word."""

    def __init__(self, vocab: list[str], scores: dict[str, float] | None = None, kind: str = "bpe"):
        self.vocab = list(vocab)
        self.ids = {piece: index for index, piece in enumerate(self.vocab) if piece and not piece.startswith("<")}
        self.scores = dict(scores or {piece: -float(index) for index, piece in enumerate(self.vocab)})
        self.kind = kind
        self.alphabet = {character for piece in self.ids for character in piece if character != "▁"}

    def encode_word(self, word: str) -> list[int]:
        text = "▁" + "".join(character for character in word if character in self.alphabet)
        if text == "▁":
            return []
        if self.kind == "unigram":
            return self._unigram(text)
        parts = [character for character in text]
        while len(parts) > 1:
            best, where = None, -1
            for position in range(len(parts) - 1):
                joined = parts[position] + parts[position + 1]
                if joined in self.ids:
                    score = self.scores.get(joined, -1e9)
                    if best is None or score > best:
                        best, where = score, position
            if where < 0:
                break
            parts[where:where + 2] = [parts[where] + parts[where + 1]]
        return [self.ids[part] for part in parts if part in self.ids]

    def _unigram(self, text: str) -> list[int]:
        best = [(-1e18, -1)] * (len(text) + 1)
        best[0] = (0.0, -1)
        longest = max((len(piece) for piece in self.ids), default=1)
        for end in range(1, len(text) + 1):
            for begin in range(max(0, end - longest), end):
                piece = text[begin:end]
                if piece in self.ids and best[begin][0] > -1e17:
                    value = best[begin][0] + self.scores.get(piece, -10.0)
                    if value > best[end][0]:
                        best[end] = (value, begin)
        out, end = [], len(text)
        while end > 0 and best[end][1] >= 0:
            begin = best[end][1]
            out.append(self.ids[text[begin:end]])
            end = begin
        return list(reversed(out))


def read_vocab(path) -> list[str]:
    """The model's output tokens by index ({"0": "<unk>", ...}; index 1024 is the blank)."""
    table = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(table, list):
        return [str(piece) for piece in table]
    return [str(table.get(str(index), "")) for index in range(max(int(key) for key in table) + 1)]


def load_tokenizer(folder) -> Tokenizer:
    folder = Path(folder)
    vocab = read_vocab(folder / VOCAB_FILE)
    try:
        pieces, kind = read_sentencepiece((folder / TOKENIZER_FILE).read_bytes())
    except (OSError, QuranAsrError, IndexError, UnicodeDecodeError, struct.error):
        pieces, kind = [], "bpe"
    if pieces and all(vocab[index] == piece for index, (piece, _score, _type) in enumerate(pieces)
                      if index < len(vocab)):
        return Tokenizer(vocab, {piece: score for piece, score, _type in pieces}, kind)
    return Tokenizer(vocab)  # Without the scores: the vocabulary order (merge order) decides.


# ----------------------------------------------------------------------------- Tanzil's text in the model's alphabet
_MARK_DROP = set(range(0x6D6, 0x6EE)) | {0x640, 0x6DE, 0x6E9, 0x653, 0x654, 0x655, 0x65F}
_OPEN_TANWEEN = {0x8F0: "ً", 0x8F1: "ٌ", 0x8F2: "ٍ"}
# Words whose superscript alef stays unwritten in today's spelling (this, that, the Merciful, but, god, those).
_KEEP_SHORT = {"هذا", "هذه", "هذان", "هذين", "هولا", "ذلك", "ذلكم", "ذلكما", "الرحمن", "رحمن", "لكن", "لكنا",
               "لكنه", "لكنهم", "اله", "الها", "الهكم", "الهنا", "الهه", "اولك", "اولايك", "اوليك", "اولئك",
               "الله"}
_ALEFS = str.maketrans({"ٱ": "ا", "أ": "ا", "إ": "ا", "آ": "ا"})
_HARAKAT = re.compile("[ً-ْ]")


def _trailing_marks(out: list[str]) -> str:
    """The harakat after the last letter written so far."""
    marks = []
    for character in reversed(out):
        if not 0x64B <= ord(character) <= 0x652:
            break
        marks.append(character)
    return "".join(marks)


def model_word(word: str) -> str:
    """One word of Tanzil's Uthmani text in the model's spelling (today's Arabic with harakat): alef wasla as alef,
    the superscript alef as a written alef (and a waw seat for it as alef: salat), the small ya / waw of long vowels
    as nothing or a ya, the Uthmani sukun as a sukun, the open tanween as tanween; Quranic marks, maddah and tatweel
    dropped. Characters the model has no token for are left out later by the tokenizer."""
    text = unicodedata.normalize("NFC", word)
    letters = "".join(c for c in text if (0x621 <= ord(c) <= 0x64A and c != "ـ") or ord(c) in (0x671, 0x6E7))
    keep_short = letters.translate(_ALEFS) in _KEEP_SHORT
    out = []
    for position, character in enumerate(text):
        code = ord(character)
        following = text[position + 1] if position + 1 < len(text) else ""
        if code in (0x671, 0x672, 0x673):
            out.append("ا")
        elif code == 0x649 and ((following and 0x64B <= ord(following) <= 0x652) or "ِ" in _trailing_marks(out)):
            out.append("ي")  # fi, al-hayy: a ya written as alef maqsura in the Uthmani text
        elif code == 0x670:  # The superscript alef: a long "a".
            if out and out[-1] == "و":
                out[-1] = "ا"  # salat, zakat: the waw is only its seat
            elif (out and out[-1] in ("ى", "ي")) or keep_short:
                pass  # musa, 'ala; hadha, al-rahman: unwritten today
            else:
                out.append("ا")
        elif code == 0x6E1:
            out.append("ْ")  # The Uthmani sukun.
        elif code == 0x6E7:
            out.append("ي")
        elif code in _OPEN_TANWEEN:
            out.append(_OPEN_TANWEEN[code])
        elif code in _MARK_DROP:
            continue
        else:
            out.append(character)
    return unicodedata.normalize("NFC", "".join(out))


def bare_word(word: str) -> str:
    """model_word without harakat (the model sometimes writes recitation without them)."""
    return _HARAKAT.sub("", model_word(word))


# ----------------------------------------------------------------------------- running the model
class SecondEar:
    """The recitation model, loaded: log_probs(samples) gives frames x 1 025 log probabilities (16 kHz mono in)."""

    runtime = "onnxruntime"

    def __init__(self, folder, *, threads: int = 0, check: bool = True):
        folder = Path(folder)
        if check:
            verify(folder)
        from onnx_runtime import session
        self.folder = folder
        self.tokenizer = load_tokenizer(folder)
        self.vocab = self.tokenizer.vocab
        self.blank = BLANK if len(self.vocab) > BLANK else len(self.vocab) - 1
        self.session = session(folder / MODEL_FILE, threads)

    def log_probs(self, samples):
        import numpy as np
        data = np.asarray(samples, dtype=np.float32).reshape(1, -1)
        out = self.session.run(None, {"audio_signal": data, "length": np.array([data.shape[1]], dtype=np.int64)})[0]
        out = np.asarray(out, dtype=np.float32)
        return out[0] if out.ndim == 3 else out


class FakeEar:
    """A model made of a log-probability matrix (the tests): log_probs returns it whatever the sound."""

    runtime = "fake"

    def __init__(self, log_probs, vocab: list[str], blank: int | None = None, scores=None):
        self.matrix = log_probs
        self.tokenizer = Tokenizer(vocab, scores)
        self.vocab = self.tokenizer.vocab
        self.blank = len(vocab) - 1 if blank is None else blank
        self.calls = 0

    def log_probs(self, samples):
        self.calls += 1
        return self.matrix


_LOADED: dict[tuple, SecondEar] = {}  # The last model loaded (it takes 15-30 s); one at a time, about 300 MB.


def load(data_dir, *, threads: int = 0) -> SecondEar | None:
    """The installed, verified model; None when it is not installed, ONNX Runtime is missing or it cannot load (then
    Whisper's matches are used alone). The model loaded last is kept and given again while its files are unchanged
    (verify remembers them), so a second Find Verses does not wait for it again."""
    folder = installed(data_dir)
    if folder is None:
        return None
    try:
        import onnx_runtime
        if not onnx_runtime.available():
            return None
        key = (str(folder), threads)
        if key in _LOADED:
            verify(folder)
            return _LOADED[key]
        model = SecondEar(folder, threads=threads)
        _LOADED.clear()
        _LOADED[key] = model
        return model
    except Exception:  # noqa: BLE001 - a damaged file, an unknown graph: Whisper works alone
        _LOADED.clear()
        return None


@dataclass
class Heard:
    """What the second ear heard over a range: the frames' log probabilities, each frame's start (ms, source time),
    the frame length, and its words [[start_ms, end_ms, text, probability]] (CTC greedy)."""
    log_probs: object
    frame_start: object
    frame_ms: float
    words: list = field(default_factory=list)

    @property
    def cues(self) -> list[list]:
        """The words as transcript cues [start_ms, end_ms, text] for quran_match.match."""
        return [[start, end, text] for start, end, text, _p in self.words]


def _cut_points(samples, rate: int = RATE) -> list[int]:
    """Sample indices where the sound is cut into chunks of CHUNK_MIN_MS..CHUNK_MAX_MS: the quietest 200 ms (in 20 ms
    steps) inside each allowed range (a pause between verses), else CHUNK_MS."""
    import numpy as np
    data = np.asarray(samples, dtype=np.float32)
    hop = rate // 50
    count = len(data) // hop
    if count == 0:
        return [0, len(data)]
    energy = (data[:count * hop].reshape(count, hop) ** 2).mean(axis=1)
    smooth = np.convolve(energy, np.ones(10) / 10, mode="same")
    cuts, start = [0], 0
    limit = CHUNK_MAX_MS * rate // 1000
    while len(data) - start > limit:
        low = (start + CHUNK_MIN_MS * rate // 1000) // hop
        high = min(count, (start + limit) // hop)
        if high <= low:
            cut = start + CHUNK_MS * rate // 1000
        else:
            cut = (low + int(np.argmin(smooth[low:high]))) * hop
        cuts.append(cut)
        start = cut
    cuts.append(len(data))
    return cuts


def emissions(model, samples, *, offset_ms: int = 0, rate: int = RATE, cancel_event=None, progress=None) -> Heard:
    """The model's frames over a whole range, chunk by chunk (_cut_points), with each frame's start in source ms."""
    import numpy as np
    data = np.asarray(samples, dtype=np.float32)
    parts, starts, frame_ms = [], [], 80.0
    cuts = _cut_points(data, rate)
    for number, (begin, end) in enumerate(zip(cuts, cuts[1:])):
        if cancel_event is not None and cancel_event.is_set():
            import media_engine as engine
            raise engine.RenderCancelled("Cancelled.")
        piece = data[begin:end]
        if len(piece) < MIN_SAMPLES:
            continue
        lp = np.asarray(model.log_probs(piece), dtype=np.float32)
        if lp.ndim != 2 or not len(lp):
            continue
        frame_ms = len(piece) * 1000.0 / rate / len(lp)
        parts.append(lp)
        starts.append(offset_ms + begin * 1000.0 / rate + np.arange(len(lp)) * frame_ms)
        if progress:
            progress(min(99, (number + 1) * 100 // max(1, len(cuts) - 1)))
    if not parts:
        return Heard(np.zeros((0, len(model.vocab)), dtype=np.float32), np.zeros(0), frame_ms, [])
    heard = Heard(np.concatenate(parts), np.concatenate(starts), frame_ms)
    heard.words = greedy_words(heard, model.vocab, model.blank)
    return heard


_PUNCTUATION = set(".,،؟?!؛:")


def greedy_words(heard: Heard, vocab: list[str], blank: int) -> list[list]:
    """CTC greedy decoding: the best token per frame, repeats collapsed, blanks dropped; a token starting with "▁"
    starts a new word. Each word: [start_ms, end_ms, text, mean probability of its tokens]."""
    import numpy as np
    lp = heard.log_probs
    if not len(lp):
        return []
    best = lp.argmax(axis=1)
    words, current, previous = [], None, -1
    for frame, token in enumerate(best.tolist()):
        if token != previous and token != blank:
            piece = vocab[token] if token < len(vocab) else ""
            if piece and not piece.startswith("<"):
                start = float(heard.frame_start[frame])
                probability = float(np.exp(lp[frame, token]))
                if piece.startswith("▁") or current is None:
                    if current is not None:
                        words.append(current)
                    current = [start, start + heard.frame_ms, piece.lstrip("▁"), [probability]]
                else:
                    current[2] += piece
                    current[3].append(probability)
                current[1] = start + heard.frame_ms
        previous = token
    if current is not None:
        words.append(current)
    out = []
    for start, end, text, probabilities in words:
        text = "".join(character for character in text if character not in _PUNCTUATION)
        if text:
            out.append([int(round(start)), int(round(end)), text, round(sum(probabilities) / len(probabilities), 4)])
    return out


def listen(model, samples, *, offset_ms: int = 0, cancel_event=None, progress=None) -> Heard:
    """The second ear on 16 kHz mono samples (offset_ms: the source time of samples[0])."""
    return emissions(model, samples, offset_ms=offset_ms, cancel_event=cancel_event, progress=progress)


def listen_to(path, model, *, start_ms: int = 0, end_ms: int | None = None, cancel_event=None, progress=None) -> Heard:
    """The second ear on a range of a recording (forced_aligner.decode_samples reads its sound)."""
    import forced_aligner
    import media_engine as engine
    if end_ms is None:
        end_ms = engine.probe_media(path).duration_ms
    samples = forced_aligner.decode_samples(path, int(start_ms), int(end_ms), cancel_event)
    return listen(model, samples, offset_ms=int(start_ms), cancel_event=cancel_event, progress=progress)


# ----------------------------------------------------------------------------- Tanzil's words on the frames
def _path_score(log_probs, ids: list[int], spans, blank: int) -> float:
    """The log probability of the forced path forced_aligner.viterbi chose (its spans; the frames outside them
    are blanks), per frame."""
    import numpy as np
    inside = np.zeros(len(log_probs), dtype=bool)
    total = 0.0
    for token, (first, last) in zip(ids, spans):
        total += float(log_probs[first:last, token].sum())
        inside[first:last] = True
    total += float(log_probs[~inside, blank].sum())
    return total / max(1, len(log_probs))


def align_words(heard: Heard, model, words: list[str], start_ms: int, end_ms: int) -> tuple[list[list], float]:
    """Tanzil's ``words`` (the verse text split on spaces) force-aligned to the frames between start_ms and end_ms
    (with ALIGN_MARGIN_MS around): ([[start_ms, end_ms, word], ...] in source time, the mean peak probability of
    the words' tokens 0..1). Tries the text with and without harakat and keeps the path the frames fit better. A word
    with no model letters (a pause mark) takes the end of the word before it. ([], 0.0) when it cannot align."""
    import numpy as np
    from forced_aligner import AlignerError, viterbi
    lp_all, starts = heard.log_probs, heard.frame_start
    if not len(lp_all) or not words:
        return [], 0.0
    first = int(np.searchsorted(starts, start_ms - ALIGN_MARGIN_MS, side="left"))
    last = int(np.searchsorted(starts, end_ms + ALIGN_MARGIN_MS, side="right"))
    lp = lp_all[first:last]
    best = None
    for spell in (model_word, bare_word):
        ids, owners = [], []
        for position, word in enumerate(words):
            for token in model.tokenizer.encode_word(spell(word)):
                ids.append(token)
                owners.append(position)
        if not ids or 2 * len(ids) + 1 > 2 * len(lp):
            continue
        try:
            spans = viterbi(lp, ids, model.blank)
        except AlignerError:
            continue
        score = _path_score(lp, ids, spans, model.blank)
        if best is None or score > best[0]:
            best = (score, ids, owners, spans)
    if best is None:
        return [], 0.0
    _score, ids, owners, spans = best
    out, peaks, previous = [], [], int(start_ms)
    for position, word in enumerate(words):
        own = [(token, span) for token, span, owner in zip(ids, spans, owners) if owner == position]
        if not own:
            out.append([previous, previous, word])
            continue
        begin = int(round(starts[first + own[0][1][0]]))
        finish = int(round(starts[first + own[-1][1][1] - 1] + heard.frame_ms))
        begin = max(previous, begin)
        out.append([begin, max(begin, finish), word])
        previous = begin
        peaks.append(sum(float(np.exp(lp[a:b, token].max())) for token, (a, b) in own) / len(own))
    return out, round(sum(peaks) / max(1, len(peaks)), 4)


def verse_words(match, quran) -> list[str]:
    """The verified words a match covers: its verses' text split on spaces (the Basmala for verse 0), from
    first_word in its first verse to last_word in its last (a part of a verse)."""
    out = []
    for verse in range(match.first_verse, match.last_verse + 1):
        tokens = quran.verse(match.sura, verse).split(" ")
        low = match.first_word if verse == match.first_verse and match.partial else 0
        high = (match.last_word + 1 if verse == match.last_verse and match.partial and match.last_word is not None
                else len(tokens))
        out.extend(token for token in tokens[low:high] if token)
    return out


# ----------------------------------------------------------------------------- the second opinion
def second_opinion(whisper_matches, heard: Heard, model, *, quran=None) -> list:
    """Whisper's matches checked by the second ear (quran_match.second_opinion): this model's own words are matched,
    each candidate it found is "strong" only with STRONG_CONFIDENCE and Tanzil's words fitting its frames
    (STRONG_ALIGN), and every resulting match gets its words' exact times (Match.word_times) and its fit
    (Match.ear_fit)."""
    import quran_match
    import quran_text
    quran = quran or quran_text.load()
    ear = quran_match.match(heard.cues, quran=None if quran is quran_text.load() else quran)
    fits: dict[int, tuple[list, float]] = {}

    def fit(item) -> tuple[list, float]:
        key = id(item)
        if key not in fits:
            try:
                fits[key] = align_words(heard, model, verse_words(item, quran), item.start_ms, item.end_ms)
            except (ValueError, RuntimeError):
                fits[key] = ([], 0.0)
        return fits[key]

    def strong(item) -> bool:
        return (quran_match.ear_is_strong(item, confidence=STRONG_CONFIDENCE)
                and fit(item)[1] >= STRONG_ALIGN)
    combined = quran_match.second_opinion(list(whisper_matches), ear, strong=strong)
    out = []
    for item in combined:
        times, score = fit(item)
        out.append(replace(item, word_times=times, ear_fit=score))
    return out


def match_recitation(path, whisper_cues, data_dir=None, *, start_ms: int = 0, end_ms: int | None = None,
                     model=None, cancel_event=None, progress=None) -> list:
    """Quran matches for a recitation range with the second ear when it is installed: quran_match.match on
    Whisper's cues (source time), then second_opinion. Without the model (not installed, not loadable) Whisper's
    matches come back unchanged - the rules are the same as before."""
    import quran_match
    matches = quran_match.match(whisper_cues)
    if model is None and data_dir is not None:
        model = load(data_dir)
    if model is None:
        return matches
    heard = listen_to(path, model, start_ms=start_ms, end_ms=end_ms, cancel_event=cancel_event, progress=progress)
    return second_opinion(matches, heard, model)


def check_matches(path, matches, model, *, quran=None, duration_ms: int | None = None, cancel_event=None) -> list:
    """The second ear on matches someone else chose (the quran.captions command from a plan or an agent): for each
    Match, {"second": "agrees" / "differs" / "missing" (quran_match.second_opinion's word for it), "word_times":
    [[start_ms, end_ms], ...] of its verified words (verse_words; source time; [] when they do not align),
    "ear_fit": 0..1}. Each match's own range is heard (ALIGN_MARGIN_MS around it). It never makes a match certain."""
    import quran_match
    import quran_text
    quran = quran or quran_text.load()
    out = []
    for item in matches:
        start = max(0, int(item.start_ms) - ALIGN_MARGIN_MS)
        end = int(item.end_ms) + ALIGN_MARGIN_MS
        if duration_ms is not None:
            end = min(end, int(duration_ms))
        heard = listen_to(path, model, start_ms=start, end_ms=end, cancel_event=cancel_event)
        ear = quran_match.match(heard.cues)
        key = (item.sura, item.first_verse, item.last_verse, item.start_ms, item.end_ms)
        judged = next((other for other in quran_match.second_opinion([item], ear)
                       if other.second != "alone"
                       and (other.sura, other.first_verse, other.last_verse, other.start_ms, other.end_ms) == key),
                      None)
        try:
            times, fit = align_words(heard, model, verse_words(item, quran), item.start_ms, item.end_ms)
        except (ValueError, RuntimeError):
            times, fit = [], 0.0
        out.append({"second": judged.second if judged is not None else "missing",
                    "word_times": [[int(low), int(high)] for low, high, _word in times], "ear_fit": fit})
    return out


def command_ear(data_dir):
    """What the Editor's ``quran_ear`` is set to when the recitation model is installed (None otherwise): a function
    (path, matches, duration_ms=None) -> check_matches(...), loading the model when it is first asked."""
    if installed(data_dir) is None:
        return None

    def ear(path, matches, duration_ms=None):
        model = load(data_dir)
        if model is None:
            return None
        return check_matches(path, matches, model, duration_ms=duration_ms)
    return ear


__all__ = ["ATTRIBUTION", "AgreementNeeded", "BLANK", "FILES", "FakeEar", "Heard", "LICENCE", "QuranAsrError",
           "SecondEar", "Tokenizer", "align_words", "bare_word", "check_matches", "command_ear", "download_model",
           "emissions", "greedy_words", "installed", "listen", "listen_to", "load", "load_tokenizer",
           "match_recitation", "model_dir", "model_word", "read_sentencepiece", "read_vocab", "second_opinion",
           "verify", "verse_words"]
