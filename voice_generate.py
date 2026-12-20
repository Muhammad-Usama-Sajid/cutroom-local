"""Generate Voice-over: narration read from the owner's script by Gemini's voice (text to speech), placed on an audio
track as one undo (deep research of 13 November 2026, report 07 section 2.3, combined report rank 22: "the Gemini
one-key pack"; owner decisions of 12 November: Local / Paid / Mixed per video, Quran rules).

  Rules       Built in, never left to the owner (report 07, README section 5):
              - Quran recitation is never made by a machine voice. The script is compared with the verified Tanzil
                text (quran_text) through quran_match's own folding (no marks, one alef / ya / ha form): a whole
                verse of WHOLE_VERSE_MIN_WORDS words or more, a run of LONG_PART_WORDS Quran words in a row, or a
                passage quran_match.match finds, refuses the whole request with QURAN_REFUSAL. A sentence that only
                names Allah, "Alhamdulillah" or "Insha'Allah" is ordinary speech and passes. Bismillah (1:1) and
                "Alhamdulillahi rabbil alamin" (1:2) pass too (ALLOWED_VERSES, the owner's decision 41).
              - No voice imitates a person. Only Gemini's own prebuilt voices (VOICES) can be chosen; a script that
                asks to speak "in the voice of" someone, to imitate, mimic, clone or impersonate, is refused
                (IMITATION_REFUSAL). Cloning even the owner's own voice is not built.
              - Paid or Mixed videos only: a Local video sends nothing (LOCAL_REFUSAL); the record-it-yourself path
                is the free one.
  Money       estimate(): the characters of the script give the seconds of speech (CHARS_PER_SECOND, counted slow
              for the most it can cost) and model_catalog's dated "audio_hour" price of the voice model, plus the
              script's tokens at its input price - one ai_budget.Estimate the video's Guard checks before anything
              is sent (Guard.before) and records after (Guard.after: the provider's own token counts when it gives
              them). A result is cached by a hash of what was asked (CACHE_PREFIX + hash .wav in the voice folder),
              so an undo, a second run or a crash never costs twice.
  The file    A 16-bit mono WAV in the project's voice folder (Editor.voice_folder: the window gives
              "<project folder>/Cutroom Voice"), with its provenance inside the file: a RIFF chunk PROVENANCE_CHUNK
              holding JSON {"synthetic": true, "kind": "synthetic voice", "model", "voice", "date", ...} and a
              LIST/INFO comment other programs show. read_provenance() / is_synthetic() read it back, so the
              publishing checks can see a synthetic voice on the timeline (synthetic_sources()).
  Command     audio.generate_voice (Editor.generate_voice): the refusals, then the engine (Editor.voice_engine, set
              by the window for a Paid / Mixed video with a Gemini key; "fake" a test voice), then ONE undo that adds
              the WAV to the Media Bin and places it on a "Voice-over" audio track at start_ms. Owner-only
              (auto_plan.NOT_FOR_MODELS): it spends money.

Facts that can change (the model id, the price, the voice names) live in model_catalog (prices, ids, retirements)
and VOICES below (with the page and the date). The voice model id comes from the research's reading of Google's
price page (model_catalog marks it); the voice list is Google's speech-generation page as Cutroom knew it -
re-read both when Gemini answers "model not found" or "voice not found".
"""

from __future__ import annotations

from array import array
from dataclasses import dataclass
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import struct
import sys
import tempfile
import time
import wave

import ai_budget
import model_catalog

PROVIDER = "gemini"
DEFAULT_MODEL = "gemini-3.8-flash-tts"        # model_catalog's row (kind "voice"); a retired id follows its replacement.
FAKE_MODEL = "fake-voice"                     # The test voice: no network, no money.
TASK = "voice"                                # The ledger's task name for a voice request.
LANGUAGES = {"ur": "Urdu", "en": "English", "ar": "Arabic"}
# Gemini finds the language from the script itself; Urdu is "Preview" in Google's list (report 07: test it on your
# own lines first). The choice is kept in the file's provenance and names the file in the Media Bin.
VOICES_READ = "2026-11-13"
VOICES_SOURCE = "https://ai.google.dev/gemini-api/docs/speech-generation"
VOICES_NOTE = ("Google's 30 prebuilt voices as its speech-generation page listed them (Cutroom's copy; not re-read "
               "on 13 November 2026 - unverified for the 3.8 voice models). Each speaks every supported language.")
VOICES = (("Charon", "informative"), ("Kore", "firm"), ("Orus", "firm"), ("Puck", "upbeat"), ("Zephyr", "bright"),
          ("Fenrir", "excitable"), ("Leda", "youthful"), ("Aoede", "breezy"), ("Callirrhoe", "easy-going"),
          ("Autonoe", "bright"), ("Enceladus", "breathy"), ("Iapetus", "clear"), ("Umbriel", "easy-going"),
          ("Algieba", "smooth"), ("Despina", "smooth"), ("Erinome", "clear"), ("Algenib", "gravelly"),
          ("Rasalgethi", "informative"), ("Laomedeia", "upbeat"), ("Achernar", "soft"), ("Alnilam", "firm"),
          ("Schedar", "even"), ("Gacrux", "mature"), ("Pulcherrima", "forward"), ("Achird", "friendly"),
          ("Zubenelgenubi", "casual"), ("Vindemiatrix", "gentle"), ("Sadachbia", "lively"),
          ("Sadaltager", "knowledgeable"), ("Sulafat", "warm"))
VOICE_NAMES = tuple(name for name, _words in VOICES)
DEFAULT_VOICE = "Charon"
# How the voice reads (a fixed list, so no free text can ask for a person's voice). "" reads plainly.
STYLES = {"": "", "calm": "Read calmly and slowly:", "warm": "Read warmly:", "clear": "Read clearly, like a teacher:",
          "energetic": "Read with energy:"}
MAX_CHARS = 5000            # One request: about six minutes of speech. A longer script is split by the owner.
CHARS_PER_SECOND = 14.0     # Usual speech, for the likely cost and the estimate's words.
SLOW_CHARS_PER_SECOND = 8.0  # Slow speech: the most a script can cost (the Guard checks this one).
SAMPLE_RATE = 24000         # Gemini's voices: 16-bit mono PCM at 24 kHz.
TRACK_NAME = "Voice-over"
CACHE_PREFIX = "voice-"
PROVENANCE_CHUNK = b"cupv"  # Cutroom provenance: JSON in its own RIFF chunk (players skip unknown chunks).
SYNTHETIC = "synthetic voice"

QURAN_REFUSAL = "Quran recitation is never made by a machine voice; record it or use a reciter's recording."
IMITATION_REFUSAL = ("Cutroom never makes a voice that imitates a person: choose one of Gemini's own voices, and take "
                     "out words that ask for someone's voice. Nothing was sent.")
LOCAL_REFUSAL = ("This video is Local, so no voice is made and nothing leaves this PC. Record the line yourself, or "
                 "switch the video to Paid or Mixed in Auto Edit > Model Settings > Advanced.")
NO_KEY = ("A voice-over needs Gemini: connect your Gemini key in Settings > Connections. Until then, record the line "
          "yourself. Nothing was sent.")
NEEDS_ENGINE = ("No voice is ready for this video (Edit > Generate Voice-over... sets it up for a Paid or Mixed "
                "video with a Gemini key). Nothing was sent.")
NO_BUDGET = "Gemini needs this video's budget first, so nothing was sent."


class VoiceRefused(ValueError):
    """A voice request Cutroom will not make; the message is one plain sentence (or two)."""


# ----------------------------------------------------------------------------- the Quran check
LONG_PART_WORDS = 5          # This many Quran words in a row (folded) is a long part of a verse.
WHOLE_VERSE_MIN_WORDS = 3    # A whole verse this long or longer is refused even when short ("Alhamdu lillahi...").
FUZZY_WORD = 0.8             # Words of 4 or more letters this similar count as the same (a spelling difference).
# The verses the machine voice MAY say (the owner's decision 41, 14 November 2026, question 136): Bismillah (1:1)
# and "Alhamdulillahi rabbil alamin" (1:2). Their words never count towards a run, so they never join their
# neighbours into a longer one; every other verse - 1:3 onwards, and 27:30, which holds the Bismillah - is refused.
ALLOWED_VERSES = ((1, 1), (1, 2))


def _same(word: str, quran_word: str) -> bool:
    import quran_match
    if word == quran_word:
        return True
    return min(len(word), len(quran_word)) >= 4 and quran_match.similarity(word, quran_word) >= FUZZY_WORD


def quran_passages(text: str) -> list[dict]:
    """The Quran passages in ``text``: [{"sura", "first", "last", "words", "why"}]. A run of Quran words found in
    order (quran_match's folding, so marks, alef forms and the Uthmani spelling do not matter) counts when it holds
    a whole verse of WHOLE_VERSE_MIN_WORDS words or more, or LONG_PART_WORDS words or more; quran_match.match (the
    recitation finder, with its own fuzzy alignment) adds what it finds. The words of the ALLOWED_VERSES (Bismillah,
    "Alhamdulillahi rabbil alamin") never count, so they pass and never join their neighbours into a longer run."""
    import quran_match
    words = [word for word in (quran_match.fold_word(part) for part in str(text or "").split()) if word]
    if len(words) < 2:
        return []
    data = quran_match.corpus()
    allowed = set(ALLOWED_VERSES)
    found = []
    index = 0
    while index < len(words) - 1:
        best_start, best_length = -1, 0
        for start in data.bigrams.get(words[index] + " " + words[index + 1], ()):
            length = 2
            while (index + length < len(words) and start + length < len(data.words)
                   and _same(words[index + length], data.words[start + length])):
                length += 1
            if length > best_length:
                best_start, best_length = start, length
        whole, counted = [], 0
        if best_length:
            first, last = data.verse_of[best_start], data.verse_of[best_start + best_length - 1]
            whole = [ordinal for ordinal in range(first, last + 1)
                     if data.first_word[ordinal] >= best_start
                     and data.end_word[ordinal] <= best_start + best_length
                     and data.end_word[ordinal] - data.first_word[ordinal] >= WHOLE_VERSE_MIN_WORDS
                     and data.keys[ordinal] not in allowed]
            counted = sum(1 for position in range(best_start, best_start + best_length)
                          if data.keys[data.verse_of[position]] not in allowed)
        if counted >= LONG_PART_WORDS or whole:
            # The passage starts at its first verse that is not allowed (Al-Fatiha read in full is 1:3-1:7).
            first_counted = next(position for position in range(best_start, best_start + best_length)
                                 if data.keys[data.verse_of[position]] not in allowed)
            first = data.keys[data.verse_of[first_counted]]
            last = data.keys[data.verse_of[best_start + best_length - 1]]
            found.append({"sura": first[0], "first": first[1], "last": last[1], "words": counted,
                          "why": "a whole verse" if whole else f"{counted} words of a verse in a row"})
            index += best_length
        elif best_length and counted < best_length:
            index += best_length  # An allowed verse (and a few words after it): its words are all used up.
        else:
            index += 1
    seen = {(item["sura"], item["first"]) for item in found}
    for match in quran_match.match([[0, max(1000, 400 * len(words)), str(text)]]):
        if match.sura == 1 and match.last_verse <= 2:
            continue  # Bismillah and "Alhamdulillahi rabbil alamin" alone (ALLOWED_VERSES).
        if any(item["sura"] == match.sura and item["first"] <= match.last_verse and match.first_verse <= item["last"]
               for item in found):
            continue  # Already found by the run search (Al-Fatiha in full: 1:3-1:7, not 1:1-1:7 again).
        if (match.sura, match.first_verse) not in seen:
            found.append({"sura": match.sura, "first": match.first_verse, "last": match.last_verse, "words": 0,
                          "why": "found by the recitation finder" + ("" if match.certain else " (not certain)")})
    return found


def quran_refusal(passages: list[dict]) -> str:
    """QURAN_REFUSAL with the references of ``passages``."""
    import quran_text
    names = []
    for item in passages[:3]:
        try:
            names.append(quran_text.reference(item["sura"], item["first"], item["last"]))
        except (ValueError, KeyError, IndexError):
            names.append(f"{item['sura']}:{item['first']}")
    return f"{QURAN_REFUSAL} (Found: {', '.join(names)}.) Nothing was sent."


# ----------------------------------------------------------------------------- the imitation check
# Only words that ASK for a voice: a narration may well say "the sound of the adhan" or "it may sound like".
_IMITATION = re.compile(
    r"\b(imitat\w*|impersonat\w*|mimic\w*|clon(e|es|ed|ing)|deepfake\w*)\b"
    r"|\b(in|with|using)\s+(the\s+)?voice\s+of\b"
    r"|\b(in|with|using)\s+[\w.]+(\s+[\w.]+){0,3}['’]s\s+(own\s+)?voice\b"
    r"|\bki\s+aa?waa?z\s+(me|mein|main)\b|\bjaisi\s+aa?waa?z\b"
    "|کی آواز میں"   # "ki awaz mein" (Urdu: in the voice of)
    "|جیسی آواز",         # "jaisi awaz" (Urdu: a voice like)
    re.IGNORECASE)


def imitation(text: str) -> str:
    """The words in ``text`` that ask for someone's voice (imitate, clone, "in the voice of"...), "" when none."""
    found = _IMITATION.search(str(text or ""))
    return found.group(0) if found else ""


def check_request(script: str, language: str = "ur", voice: str = DEFAULT_VOICE, style: str = "") -> str:
    """The script as it will be read (stripped); VoiceRefused for anything Cutroom will not voice: an empty or too
    long script, an unknown language, voice or style, a request to imitate a person, Quran verses."""
    text = str(script or "").strip()
    if not text:
        raise VoiceRefused("Write the script first: there is nothing to read.")
    if len(text) > MAX_CHARS:
        raise VoiceRefused(f"The script has {len(text)} characters; one voice-over takes at most {MAX_CHARS} (about "
                           "six minutes). Split it into parts. Nothing was sent.")
    if language not in LANGUAGES:
        raise VoiceRefused("Choose the language: Urdu (ur), English (en) or Arabic (ar).")
    if voice not in VOICE_NAMES:
        raise VoiceRefused(f"'{voice}' is not one of Gemini's voices. {IMITATION_REFUSAL}")
    if style not in STYLES:
        raise VoiceRefused(f"Choose a reading style: {', '.join(name or 'plain' for name in STYLES)}.")
    asked = imitation(text)
    if asked:
        raise VoiceRefused(f"The script asks for someone's voice (\"{asked}\"). {IMITATION_REFUSAL}")
    passages = quran_passages(text)
    if passages:
        raise VoiceRefused(quran_refusal(passages))
    return text


# ----------------------------------------------------------------------------- money
def model_for(model: str = "", when: str | None = None) -> tuple[str, str]:
    """(the voice model id to use, a sentence when it is not the one asked for): model_catalog's row - a model that
    stopped working gives its replacement with a sentence; an unknown one or one that is not a voice is refused."""
    asked = (model or DEFAULT_MODEL).strip()
    if asked == FAKE_MODEL:
        return asked, ""
    row, words = model_catalog.current(asked, when, PROVIDER)
    if row is None:
        raise VoiceRefused(words or f"'{asked}' is not a voice model Cutroom knows.")
    if row.kind != "voice":
        raise VoiceRefused(f"'{asked}' is not a voice (text to speech) model.")
    return row.id, words


def seconds_of(text: str, *, slow: bool = False) -> float:
    """The seconds of speech a script is expected to take (slow: the most it can take)."""
    rate = SLOW_CHARS_PER_SECOND if slow else CHARS_PER_SECOND
    return max(1.0, len(str(text or "")) / rate)


def _usd(model: str, script: str, seconds: float, when: str | None) -> float:
    if model == FAKE_MODEL:
        return 0.0
    hour = ai_budget.unit_cost(PROVIDER, model, "audio_hour", seconds / 3600.0, when)
    price, _note = ai_budget.price_for(PROVIDER, model, when)
    return hour + ai_budget.count_tokens(script) * price.input / 1_000_000


def estimate(script: str, model: str = DEFAULT_MODEL, *, when: str | None = None) -> ai_budget.Estimate:
    """The cost before anything is sent: the characters give the seconds of speech, the seconds the dated
    "audio_hour" price; plus the script's tokens at the input price. ``most_usd`` assumes slow speech."""
    model, note = model_for(model, when)
    text = str(script or "")
    likely, most = seconds_of(text), seconds_of(text, slow=True)
    if model != FAKE_MODEL:
        _value, price_note = ai_budget.unit_price(PROVIDER, model, "audio_hour", when)
        note = " ".join(part for part in (note, price_note) if part)
    return ai_budget.Estimate(PROVIDER, model, TASK, ai_budget.count_tokens(text), 0, 0,
                              _usd(model, text, likely, when), _usd(model, text, most, when), note,
                              "audio_hour", round(likely / 3600.0, 6))


def estimate_words(script: str, model: str = DEFAULT_MODEL, *, when: str | None = None) -> str:
    """The estimate in one sentence for the dialog."""
    guess = estimate(script, model, when=when)
    seconds = seconds_of(script)
    length = f"{int(seconds // 60)} min {int(seconds % 60)} s" if seconds >= 60 else f"{int(round(seconds))} s"
    text = (f"About {ai_budget.usd(guess.likely_usd)} (at most {ai_budget.usd(guess.most_usd)}) for about {length} "
            f"of speech from {len(str(script or ''))} characters ({guess.model}).")
    return f"{text} {guess.note}".strip()


def spent_estimate(model: str, script: str, seconds: float, when: str | None = None) -> ai_budget.Estimate:
    """What a voice cost once its length is known (the ledger's line when the provider gave no token counts)."""
    value = _usd(model, script, seconds, when)
    return ai_budget.Estimate(PROVIDER, model, TASK, ai_budget.count_tokens(script), 0, 0, value, value, "",
                              "audio_hour", round(seconds / 3600.0, 6))


# ----------------------------------------------------------------------------- the WAV and its provenance
def cache_name(model: str, voice: str, language: str, style: str, script: str) -> str:
    """The file name of a voice: the same request always gives the same name (the cache)."""
    key = json.dumps([model, voice, language, style, script], ensure_ascii=False).encode("utf-8")
    return f"{CACHE_PREFIX}{hashlib.sha256(key).hexdigest()[:20]}.wav"


def _chunk(name: bytes, data: bytes) -> bytes:
    return name + struct.pack("<I", len(data)) + data + (b"\0" if len(data) % 2 else b"")


def wav_bytes(pcm: bytes, rate: int, provenance: dict) -> bytes:
    """A 16-bit mono WAV of ``pcm`` with the provenance chunk and a LIST/INFO comment."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(int(rate))
        handle.writeframes(pcm[:len(pcm) - len(pcm) % 2])
    data = buffer.getvalue()
    comment = (f"Synthetic voice (AI): {provenance.get('model', '')}, voice {provenance.get('voice', '')}, "
               f"{provenance.get('date', '')}. Made by Cutroom Local.").encode("utf-8") + b"\0"
    info = _chunk(b"LIST", b"INFO" + _chunk(b"ICMT", comment) + _chunk(b"ISFT", b"Cutroom Local\0"))
    extra = info + _chunk(PROVENANCE_CHUNK, json.dumps(provenance, ensure_ascii=False).encode("utf-8"))
    body = data[8:] + extra
    return b"RIFF" + struct.pack("<I", len(body)) + body


def write_wav(path, pcm: bytes, rate: int, provenance: dict) -> Path:
    """Write the WAV whole (a temporary file renamed into place)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(wav_bytes(pcm, rate, provenance))
    os.replace(temporary, path)
    return path


def read_provenance(path) -> dict:
    """The provenance a voice file carries ({} for any other file, a missing one or one that is not a WAV)."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(12)
            if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
                return {}
            for _ in range(64):
                header = handle.read(8)
                if len(header) < 8:
                    return {}
                name, size = header[:4], struct.unpack("<I", header[4:])[0]
                if name == PROVENANCE_CHUNK:
                    value = json.loads(handle.read(min(size, 1_000_000)).decode("utf-8"))
                    return value if isinstance(value, dict) else {}
                handle.seek(size + (size % 2), os.SEEK_CUR)
    except (OSError, ValueError):
        return {}
    return {}


def is_synthetic(path) -> bool:
    """Whether a file is a voice Cutroom made (its provenance says "synthetic")."""
    return bool(str(path or "").lower().endswith(".wav") and read_provenance(path).get("synthetic"))


def synthetic_sources(facts: dict) -> list[dict]:
    """The timeline's sources (Publishing's checks.facts_of(project)["sources"]) that are synthetic voices: what the
    AI-made label check should count beside the Asset Hub's generated pictures."""
    return [source for source in (facts or {}).get("sources") or [] if is_synthetic(source.get("path"))]


def wav_length_ms(path) -> int:
    with wave.open(str(path), "rb") as handle:
        return int(round(handle.getnframes() * 1000 / max(1, handle.getframerate())))


# ----------------------------------------------------------------------------- speakers (the network side)
class FakeSpeaker:
    """The test voice: a quiet tone as long as the script would take (CHARS_PER_SECOND). Nothing is sent; ``calls``
    counts the requests."""
    model = FAKE_MODEL
    provider_id = ""

    def __init__(self):
        self.calls = 0
        self.last_usage = None
        self.last_text = ""

    def speak(self, text: str, voice: str) -> tuple[bytes, int]:
        self.calls += 1
        self.last_text = text
        frames = int(seconds_of(text) * SAMPLE_RATE)
        period = SAMPLE_RATE // 200  # A 200 Hz tone: one period, repeated.
        cycle = array("h", (int(1200 * math.sin(2 * math.pi * index / period)) for index in range(period)))
        samples = (cycle * (frames // period + 1))[:frames]
        if sys.byteorder != "little":
            samples.byteswap()
        return samples.tobytes(), SAMPLE_RATE


class GeminiSpeaker:
    """Gemini's voice through ai_providers (GeminiProvider.speak) with the owner's key."""
    provider_id = PROVIDER

    def __init__(self, provider):
        self.provider = provider
        self.model = provider.model
        self.last_usage = None

    def speak(self, text: str, voice: str) -> tuple[bytes, int]:
        self.provider.last_usage = None
        try:
            return self.provider.speak(text, voice)
        finally:
            self.last_usage = self.provider.last_usage


@dataclass
class VoiceEngine:
    """A speaker with the video's budget (``guard``: ai_budget.Guard, None only for the test voice)."""
    speaker: object
    guard: object = None

    @property
    def model(self) -> str:
        return str(self.speaker.model)

    def make(self, script: str, language: str, voice: str, style: str, folder) -> dict:
        """The voice of ``script`` as a WAV in ``folder``: from the cache when the same request was made before
        (nothing is sent or paid), else estimated, checked against the budget, spoken and recorded in the ledger.
        {"path", "seconds", "usd", "cached", "model"}. VoiceRefused / ai_budget.BudgetStop: nothing was sent."""
        text = check_request(script, language, voice, style)
        model = self.model
        if model != FAKE_MODEL:
            model, _note = model_for(model)
        path = Path(folder) / cache_name(model, voice, language, style, text)
        if read_provenance(path).get("synthetic"):
            return {"path": str(path), "seconds": wav_length_ms(path) / 1000, "usd": 0.0, "cached": True,
                    "model": model}
        guess = estimate(text, model)
        if model != FAKE_MODEL:
            if self.guard is None:
                raise VoiceRefused(NO_BUDGET)
            self.guard.before(guess)
        prompt = f"{STYLES[style]} {text}".strip()
        pcm, rate = self.speaker.speak(prompt, voice)
        seconds = len(pcm) / 2 / max(1, rate)
        spent = 0.0
        if self.guard is not None and model != FAKE_MODEL:
            usage = getattr(self.speaker, "last_usage", None)
            measured = isinstance(usage, dict) and bool(usage.get("input") or usage.get("output"))
            before = self.guard.ledger.read(self.guard.project_id)["spent_usd"]
            total = self.guard.after(guess if measured else spent_estimate(model, text, seconds), usage)
            spent = round(total - before, 6)
        if not pcm:
            raise VoiceRefused("Gemini sent no sound for this script. Nothing was placed; try again.")
        provenance = {"synthetic": True, "kind": SYNTHETIC, "provider": PROVIDER if model != FAKE_MODEL else "test",
                      "model": model, "voice": voice, "language": language, "style": style,
                      "date": time.strftime("%Y-%m-%d"), "characters": len(text),
                      "script_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "script": text,
                      "made_by": "Cutroom Local, Generate Voice-over"}
        write_wav(path, pcm, rate, provenance)
        return {"path": str(path), "seconds": round(seconds, 3), "usd": spent, "cached": False, "model": model}


def engine_for_video(settings, mode: str | None, *, guard=None, model: str = "") -> tuple:
    """(VoiceEngine or None, a sentence) for a video in ``mode``: Paid and Mixed with a Gemini key and the video's
    budget (``guard``: ai_budget.Guard); Local never (LOCAL_REFUSAL)."""
    if mode not in ("paid", "mixed"):
        return None, LOCAL_REFUSAL
    if settings is None or not settings.key(PROVIDER):
        return None, NO_KEY
    if guard is None:
        return None, NO_BUDGET
    import ai_providers
    use, _note = model_for(model)
    provider = ai_providers.make(PROVIDER, model=use, key=settings.key(PROVIDER))
    return VoiceEngine(GeminiSpeaker(provider), guard), ""


def default_folder() -> Path:
    """Where a voice goes without a project folder (tests and the command's example)."""
    return Path(tempfile.gettempdir()) / "cutroom-voice"


# ----------------------------------------------------------------------------- the command
def generate_voice(self, script: str, language: str = "ur", voice: str = DEFAULT_VOICE, style: str = "",
                   start_ms: int = 0, engine: str = "auto") -> dict:
    """audio.generate_voice: refuse Quran verses and imitation, make the voice (``engine`` "auto": the window's
    Editor.voice_engine for this video; "fake": the test voice), then ONE undo that adds the WAV to the Media Bin
    and places it on a free "Voice-over" audio track at ``start_ms``. Returns {"source_id", "clip_id", "track_id",
    "path", "seconds", "usd", "cached"}."""
    from project import MAX_TIME_MS, Clip, Source, Track, new_id, normalized_path
    if engine not in ("auto", "fake"):
        raise ValueError("engine must be auto or fake.")
    if not isinstance(start_ms, int) or isinstance(start_ms, bool) or not 0 <= start_ms <= MAX_TIME_MS:
        raise ValueError("start_ms must be a time on the timeline (0 or more, in milliseconds).")
    check_request(script, language, voice, style)
    chosen = VoiceEngine(FakeSpeaker()) if engine == "fake" else getattr(self, "voice_engine", None)
    if chosen is None:
        raise VoiceRefused(NEEDS_ENGINE)
    folder = getattr(self, "voice_folder", None) or default_folder()
    made = chosen.make(script, language, voice, style, folder)
    path = str(Path(made["path"]).resolve(strict=False))
    length = wav_length_ms(path)
    words = " ".join(str(script).split())
    name = f"Voice-over (AI, {LANGUAGES[language]}) - {words[:40]}"

    def change(project) -> dict:
        source = next((item for item in project.sources
                       if item.path and normalized_path(item.path) == normalized_path(path)), None)
        if source is None:
            source = Source(new_id(), path, name, "Audio", length, False, True)
            project.sources.append(source)
        end = start_ms + length
        free = [track for track in project.tracks if track.kind == "Audio" and not track.locked
                and track.name.startswith(TRACK_NAME)
                and not any(clip.track_id == track.id and clip.start_ms < end and start_ms < clip.end_ms
                            for clip in project.clips)]
        if free:
            track = free[0]
        else:
            taken = {track.name for track in project.tracks}
            number = 1
            title = TRACK_NAME
            while title in taken:
                number += 1
                title = f"{TRACK_NAME} {number}"
            track = Track(new_id(), title, "Audio")
            last_audio = max((index for index, item in enumerate(project.tracks) if item.kind == "Audio"),
                             default=len(project.tracks) - 1)
            project.tracks.insert(last_audio + 1, track)
        clip = Clip(new_id(), source.id, track.id, start_ms, 0, length)
        project.clips.append(clip)
        return {"source_id": source.id, "clip_id": clip.id, "track_id": track.id, "path": path,
                "seconds": round(length / 1000, 3), "usd": made["usd"], "cached": made["cached"]}

    return self._change(change)


METHODS = {"generate_voice": generate_voice}


def attach(editor_class) -> None:
    """Give the Editor audio.generate_voice, with ``voice_engine`` (None until the window sets this video's engine)
    and ``voice_folder`` (None: default_folder())."""
    for attribute in ("voice_engine", "voice_folder"):
        if attribute not in editor_class.__dict__:
            setattr(editor_class, attribute, None)
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


__all__ = ["DEFAULT_MODEL", "DEFAULT_VOICE", "FAKE_MODEL", "FakeSpeaker", "GeminiSpeaker", "IMITATION_REFUSAL",
           "LANGUAGES", "LOCAL_REFUSAL", "MAX_CHARS", "NEEDS_ENGINE", "NO_KEY", "QURAN_REFUSAL", "STYLES",
           "SYNTHETIC", "VOICES", "VOICE_NAMES", "VoiceEngine", "VoiceRefused", "attach", "cache_name",
           "check_request", "engine_for_video", "estimate", "estimate_words", "generate_voice", "imitation",
           "is_synthetic", "model_for", "quran_passages", "read_provenance", "synthetic_sources", "wav_bytes",
           "write_wav"]
