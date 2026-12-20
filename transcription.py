"""Offline speech-to-text with FFmpeg's whisper filter (whisper.cpp models).

Everything runs locally: FFmpeg decodes the media, resamples to 16 kHz mono
and feeds whisper.cpp through its ``whisper`` filter, which writes segments
to a JSON file. The result is the same source-time cue list an SRT/VTT
sidecar gives (``[start_ms, end_ms, text]``), so transcript search, Cut by
Transcript, captions and the talking-head cleanup tools work from it.

Models: ggml files from whisper.cpp (multilingual; Urdu/Hindi/English/Arabic
work with "base" and better with "small"). They live in
``<data_dir>/models/whisper/`` or wherever ``CUTROOM_WHISPER_MODEL`` points.
``download_model`` fetches one from the public whisper.cpp model store on the
user's request only (the app never downloads on its own).
"""

from bisect import bisect_left
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
import urllib.request
import uuid

from checksums import file_sha256
import media_engine as engine
import proc_guard
from speech_cleanup import loudness_windows, normalize

# Pinned to one revision of the model repository, each file with its published size and SHA-256 (read from the
# Hugging Face API on 12 November 2026; the test model in test_media matches): a changed or damaged file is
# refused instead of being used.
MODEL_REVISION = "5359861c739e955e79d9a303bcbc70fb988958b1"
MODEL_STORE = f"https://huggingface.co/ggerganov/whisper.cpp/resolve/{MODEL_REVISION}/"
MODEL_FILES = {  # file: (bytes, SHA-256)
    "ggml-tiny.bin": (77691713, "be07e048e1e599ad46341c8d2a135645097a538221678b7acdd1b1919c6e1b21"),
    "ggml-base.bin": (147951465, "60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe"),
    "ggml-small.bin": (487601967, "1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b"),
    "ggml-medium.bin": (1533763059, "6c14d5adee5f86394037b4e4e8b59f1673b6cee10e3cf0b11bbdbee79c156208"),
    "ggml-large-v3-turbo-q5_0.bin": (574041195,
                                     "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2"),
    "ggml-large-v3-turbo.bin": (1624555275, "1fc70f774d38eb169993ac391eea357ef47c88757ef72ee5943879b7e8e2bc69"),
    "ggml-large-v3-q5_0.bin": (1081140203, "d75795ecff3f83b5faa89d1900604ad8c780abd5739fae406de19f23ecd98ad1"),
}
MODELS = {  # name: (file, approximate size in MB, note)
    "tiny": ("ggml-tiny.bin", 75, "fastest, rough"),
    "base": ("ggml-base.bin", 142, "good for English, usable for Urdu / Hindi"),
    "small": ("ggml-small.bin", 466, "Draft: quick, usable for Urdu / Hindi"),
    "medium": ("ggml-medium.bin", 1500, "better than small, slow"),
    "large-v3-turbo-q5_0": ("ggml-large-v3-turbo-q5_0.bin", 547,
                            "Accurate: much better Urdu / Hindi / Arabic than small; slower"),
    "large-v3-turbo": ("ggml-large-v3-turbo.bin", 1549, "Accurate at full precision; needs more memory"),
    "large-v3-q5_0": ("ggml-large-v3-q5_0.bin", 1031, "most accurate, slowest"),
}
# The owner's decision R04 (12 November 2026): two modes - Draft with a small fast model, Accurate with a
# higher-quality one. Published tests put Urdu word errors at 41-56 % for small and 18-26 % for the large
# models (research R2); the times on the owner's PC are to be measured, not promised.
# Wave 2 J (14 November 2026): Accurate is whisper large-v3-turbo, quantised q5_0 (547 MB; MIT; the file above,
# downloaded and checked through download_model on the owner's PC). docs/research/urdu-asr.md has its measured
# times beside small / medium, and asr_bench.py measures any folder of the owner's own clips.
MODES = {"draft": "small", "accurate": "large-v3-turbo-q5_0"}
MODE_WORDS = {"draft": "Draft (quick)", "accurate": "Accurate (turbo; slower, much better Urdu)"}
# The voice-activity model whisper.cpp uses to find speech first (Silero, MIT; 865 KB), pinned like the models.
# With it, no word is cut at a fixed chunk edge and silence, naat or music is not "transcribed" into invented
# lines (11 November 2026 research, R2 item 1). It sits beside the speech models and is used when present.
VAD_FILE = "ggml-silero-v6.2.0.bin"
VAD_REVISION = "9ffd54a1e1ee413ddf265af9913beaf518d1639b"
VAD_URL = f"https://huggingface.co/ggml-org/whisper-vad/resolve/{VAD_REVISION}/{VAD_FILE}"
VAD_SIZE, VAD_SHA256 = 885098, "2aa269b785eeb53a82983a20501ddf7c1d9c48e33ab63a41391ac6c9f7fb6987"
VAD_QUEUE_SECONDS = 30  # With voice activity the queue is the longest speech piece, not a blind cut.
LANGUAGES = {"auto": "Detect automatically", "ur": "Urdu", "hi": "Hindi", "en": "English", "ar": "Arabic",
             "pa": "Punjabi", "bn": "Bengali", "fa": "Persian", "tr": "Turkish", "fr": "French", "de": "German",
             "es": "Spanish"}
_TIME = re.compile(r"(\d+):(\d\d):(\d\d)[,.](\d{1,3})")


def model_dir(data_dir) -> Path:
    return Path(data_dir) / "models" / "whisper"


def model_for_mode(mode: str, data_dir) -> Path | None:
    """The installed model file of a mode ("draft" / "accurate"), complete by its pinned size; None when it is
    not downloaded yet (download_model(MODES[mode], ...) fetches it)."""
    if mode not in MODES:
        raise ValueError("Choose Draft or Accurate.")
    file_name = MODELS[MODES[mode]][0]
    target = model_dir(data_dir) / file_name
    return target if target.is_file() and target.stat().st_size == MODEL_FILES[file_name][0] else None


def available_models(data_dir) -> list[Path]:
    """Model files the app can use right now, the configured one first."""
    found = []
    configured = os.environ.get("CUTROOM_WHISPER_MODEL")
    if configured and Path(configured).is_file():
        found.append(Path(configured))
    folder = model_dir(data_dir)
    if folder.is_dir():
        found.extend(sorted((path for path in folder.glob("*.bin")
                             if path.is_file() and path.stat().st_size > 1_000_000 and path.name != VAD_FILE),
                            key=_quality))
    return list(dict.fromkeys(found))


# The best model first (callers take the first one): the owner's IMG_7188 edit, 17 Nov 2026 - with base, medium,
# small and turbo installed, name order gave "base", the weakest on Urdu. Turbo (Accurate) is also faster than small
# on Urdu on his RTX (see question 197).
QUALITY_ORDER = ("ggml-large-v3-turbo-q5_0.bin", "ggml-large-v3-turbo.bin", "ggml-large-v3-q5_0.bin",
                 "ggml-medium.bin", "ggml-small.bin", "ggml-base.bin", "ggml-tiny.bin")


def _quality(path: Path) -> tuple[int, str]:
    name = path.name
    return (QUALITY_ORDER.index(name) if name in QUALITY_ORDER else len(QUALITY_ORDER), name)


# R42, the graphics card (14 November 2026). FFmpeg 9.0.2's whisper.cpp is built with Vulkan, and its use_gpu option
# is ON by default with gpu_device 0. On the owner's RTX 2060 laptop device 0 is the Intel UHD 630 inside the processor
# and device 1 the RTX 2060. 30 s of speech, base model, median of 3 runs (CPU / UHD 630 / RTX 2060): English 17.7 /
# 23.3 / 6.6 s (the same text), Urdu 70.8 / 52.9 / 21.1 s. The very first RTX run after a driver change took 56 s
# (its shaders are compiled once, then kept by the driver). So Cutroom names the device itself: the first separate
# graphics card in whisper.cpp's own device list ("uma: 0"), when the AI device setting allows the graphics card
# (onnx_runtime.gpu_allowed); otherwise use_gpu=0 (the CPU). A run that fails on the graphics card is run again on the
# CPU, and the card is not used again in this process.
_VULKAN_DEVICE = re.compile(r"ggml_vulkan: (\d+) = (.+?) \| uma: (\d)")
_WHISPER_GPU: dict = {}  # FFmpeg file -> its devices [(number, name, built in)].
_WHISPER_GPU_FAILED: set = set()  # FFmpeg files whose run on the graphics card failed in this process.
_WHISPER_GPU_LOCK = threading.Lock()


def whisper_devices(ffmpeg, model) -> list[tuple[int, str, bool]] | None:
    """whisper.cpp's Vulkan devices as FFmpeg's whisper filter lists them: [(number, name, built into the processor)],
    or None when the list could not be read. Read once per FFmpeg file: 0.1 s of silence through the filter on the CPU
    (about 2 s with the base model)."""
    key = str(ffmpeg)
    with _WHISPER_GPU_LOCK:
        if key in _WHISPER_GPU:
            return _WHISPER_GPU[key]
    model_value = str(model).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    command = [ffmpeg, "-hide_banner", "-loglevel", "debug", "-nostdin", "-f", "lavfi", "-i",
               "anullsrc=r=16000:cl=mono", "-t", "0.1", "-af", f"whisper=model='{model_value}':use_gpu=0",
               "-f", "null", "-"]
    try:
        done = proc_guard.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=120, **engine._process_options())
    except (OSError, subprocess.SubprocessError):
        return None
    devices = sorted({(int(number), name.strip(), uma == "1")
                      for number, name, uma in _VULKAN_DEVICE.findall(done.stderr or "")})
    if done.returncode != 0 and not devices:
        return None  # The model did not load (a damaged file): not remembered, the transcription says why.
    with _WHISPER_GPU_LOCK:
        _WHISPER_GPU[key] = devices
    return devices


def _probe_model(model) -> Path:
    """The smallest complete speech model beside ``model`` (``model`` itself without one): the device list does not
    depend on the model, and loading turbo on the CPU only to read it took 4-15 s on the owner's PC (base: about 2 s).
    """
    model = Path(model)
    try:
        sizes = {MODEL_FILES[name][0]: name for name in MODEL_FILES}
        beside = [path for path in model.parent.glob("ggml-*.bin")
                  if path.is_file() and sizes.get(path.stat().st_size) == path.name]
    except OSError:
        return model
    return min(beside, key=lambda path: path.stat().st_size, default=model)


def whisper_gpu(ffmpeg, model) -> int | None:
    """The whisper gpu_device to use: the first separate graphics card, else the first one built into the processor
    (whisper.cpp's own choice before R42; for Urdu it was faster than the CPU here: 52.9 s against 70.8 s), or None
    for the CPU (the AI device setting keeps the CPU, no Vulkan device, the list could not be read, or a run on the
    graphics card failed in this process)."""
    import onnx_runtime
    if not onnx_runtime.gpu_allowed():
        return None
    with _WHISPER_GPU_LOCK:
        if str(ffmpeg) in _WHISPER_GPU_FAILED:
            return None
    devices = whisper_devices(ffmpeg, _probe_model(model)) or []
    separate =[number for number, _name, built_in in devices if not built_in]
    return separate[0] if separate else (devices[0][0] if devices else None)


def has_whisper_filter() -> bool:
    try:
        ffmpeg, _ = engine.discover_tools()
        listed = engine._run_probe([ffmpeg, "-hide_banner", "-filters"], timeout=30).stdout
    except (engine.MediaError, OSError, ValueError):
        return False
    return " whisper " in listed


def _ms(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(round(value))
    if isinstance(value, str):
        match = _TIME.search(value)
        if match:
            hours, minutes, seconds, fraction = match.groups()
            return (int(hours) * 3600 + int(minutes) * 60 + int(seconds)) * 1000 + int(fraction.ljust(3, "0"))
        try:
            return int(round(float(value)))
        except ValueError:
            return None
    return None


# The whisper filter (FFmpeg af_whisper.c) writes {"start":ms,"end":ms,"text":"%s","language":"%s"} with the text
# inserted WITHOUT escaping, so a quote or backslash in the words makes the line invalid JSON (found 11 Nov 2026,
# R2). The text is everything between "text":" and the closing quote before "language" (or before the last brace).
_WHISPER_LINE = re.compile(r'^\{\s*"start"\s*:\s*(-?\d+)\s*,\s*"end"\s*:\s*(-?\d+)\s*,\s*"text"\s*:\s*"(.*?)"\s*'
                           r'(?:,\s*"language"\s*:\s*"([^"\\]*)"\s*)?\}$', re.DOTALL)


def _unescaped_line(line: str) -> dict | None:
    """One whisper-filter line whose words broke the JSON; None when it is not that shape."""
    match = _WHISPER_LINE.match(line)
    if not match:
        return None
    item = {"start": int(match.group(1)), "end": int(match.group(2)), "text": match.group(3)}
    if match.group(4) is not None:
        item["language"] = match.group(4)
    return item


def parse_segments(text: str) -> list[list]:
    """Cues [start_ms, end_ms, text] from the whisper filter's JSON output.

    Accepts a JSON array, an object holding a list, or one JSON object per
    line; segment times may be milliseconds (``start``/``end``, ``offsets``
    ``from``/``to``) or SRT-style strings (``timestamps``)."""
    items = []
    body = text.strip()
    if not body:
        return []
    try:
        loaded = json.loads(body)
        if isinstance(loaded, dict):
            for key in ("transcription", "segments", "result", "items"):
                if isinstance(loaded.get(key), list):
                    loaded = loaded[key]
                    break
            else:
                loaded = [loaded]
        items = loaded if isinstance(loaded, list) else []
    except ValueError:
        for line in body.splitlines():
            line = line.strip().rstrip(",")
            if line.startswith("{"):
                try:
                    items.append(json.loads(line))
                except ValueError:
                    item = _unescaped_line(line)
                    if item is not None:
                        items.append(item)
    cues = []
    for item in items:
        if not isinstance(item, dict):
            continue
        start = end = None
        if isinstance(item.get("offsets"), dict):
            start, end = _ms(item["offsets"].get("from")), _ms(item["offsets"].get("to"))
        if start is None and isinstance(item.get("timestamps"), dict):
            start, end = _ms(item["timestamps"].get("from")), _ms(item["timestamps"].get("to"))
        if start is None:
            start, end = _ms(item.get("start", item.get("from", item.get("t0")))), _ms(item.get("end", item.get("to", item.get("t1"))))
        line = item.get("text")
        if start is None or end is None or not isinstance(line, str):
            continue
        line = " ".join(line.split())
        if end > start and line:
            cues.append([int(start), int(end), line])
    cues.sort()
    return cues


# ----- After whisper: the sound level, lines whisper invents, and word edges (plan version 2, section 6.2; R2).
# Whisper writes words over silence or music that nobody said ("Thank you for watching.", "[BLANK_AUDIO]"). A line
# is left out only with evidence: it is a sound tag or a subtitle credit, its time is impossible, or the sound
# level shows nobody speaks there. Repeating is never a reason on its own: a Bayan repeats "SubhanAllah" 33 times
# on purpose. Every left-out line is returned (transcribe's result.left_out) so the owner can see and restore it.
LEVEL_WINDOW_MS = 10          # The sound is measured in 10 ms windows.
DIGITAL_SILENCE_DB = -95.0    # Quieter than this is digital silence (not the room's background).
QUIET_ABOVE_FLOOR_DB = 10.0   # A window is quiet up to 10 dB above the recording's background level,
QUIET_BELOW_LOUD_DB = 20.0    # and at least 20 dB below its loud speech,
QUIET_CEILING_DB = -35.0      # and never louder than -35 dBFS.
MIN_CONTRAST_DB = 15.0        # Speech and background closer than this (steady noise, music under the voice): the
#                               level cannot tell silence apart, so nothing is left out for silence.
SILENCE_LOOK_MS = 200         # A line's sound is read with this much around it (whisper's times can be early/late).
SILENT_SPEECH_SHARE = 0.15    # A line is over silence when under 15 % of that time is louder than quiet
SILENT_SPEECH_MS = 250        # and under 250 ms in all.
SIGN_OFF_SPEECH_SHARE = 0.5   # A sign-off line ("Thank you for watching.") needs less: under half of its time.
MAX_SPOKEN_CPS = 40           # Faster than 40 characters a second nobody speaks: the line's time is impossible
MIN_FAST_CHARACTERS = 12      # (for lines of 12 characters or more).
NEAR_ZERO_WORD_MS = 30        # A line of 3+ words where 80 % of the words last 30 ms or less has impossible timing.
NEAR_ZERO_SHARE = 0.8
EDGE_REACH_MS = 120           # A word edge moves at most 120 ms outwards to reach a quiet point,
EDGE_DIP_DB = 6.0             # or to a point at least 6 dB quieter than the edge when nothing there is quiet.
TIGHT_QUIET_MS = 200          # A word holding this much quiet at its start or end is trimmed to its sound,
TIGHT_PAD_MS = 40             # keeping this much beside the sound.
TIGHT_GUESS_MS = 250          # A word placed wholly in the quiet next to the voice keeps this much beside it.
SILENT_WORD_MS = 60           # A short word placed inside a pause shrinks to this, beside its nearer neighbour.

# "[BLANK_AUDIO]", "(music)", "*laughs*", "♪": whisper's notes about sound. Only Latin letters inside, so an Urdu or
# Arabic line in brackets (a quoted verse) is never taken for one.
SOUND_TAG = re.compile(r"^\s*(?:[\[(*♪♫♬♩][A-Za-z_ '.-]{0,40}[\])*♪♫♬♩]|[♪♫♬♩*~.\s-]+)\s*$")
# "Subtitles by the Amara.org community": a credit whisper learned from subtitled videos (only at a line's start).
CREDIT_LINE = re.compile(r"amara\.org|^\W*(?:subtitles?|subtitled|captions?|captioned|transcribed|transcription|"
                         r"translated|translation)\s+(?:made\s+)?by\b", re.IGNORECASE)
SIGN_OFFS = tuple(normalize(phrase) for phrase in (
    "thank you for watching", "thanks for watching", "thank you so much for watching", "thank you very much",
    "thank you", "thanks", "please subscribe", "subscribe", "like and subscribe", "please like and subscribe",
    "subscribe to my channel", "subscribe to the channel", "subscribe to our channel", "don't forget to subscribe",
    "see you in the next video", "see you next time", "bye", "bye bye",
    "دیکھنے کا شکریہ", "دیکھنے کے لیے شکریہ", "سبسکرائب کریں", "چینل کو سبسکرائب کریں",
    "شكرا للمشاهدة", "اشتركوا في القناة", "देखने के लिए धन्यवाद", "सब्सक्राइब करें"))
SIGN_OFF_GLUE = {"and", "please", "so", "okay", "ok", "also", "guys", "everyone", "اور", "و"}


class Cues(list):
    """transcribe's cue list; ``left_out`` holds the lines left out as invented, each
    [start_ms, end_ms, text, reason, words] (words: that line's [start, end, word] timings, or [])."""
    left_out: list

    def __init__(self, cues=(), left_out=()):
        super().__init__(cues)
        self.left_out = [list(entry) for entry in left_out]


def quiet_level(levels) -> float | None:
    """The level (dBFS) at or below which a window counts as quiet in this recording; None when the recording's
    speech and background are too close to tell apart (then nothing is judged by its level)."""
    if not levels:
        return None
    real = sorted(level for level in levels if level > DIGITAL_SILENCE_DB)  # "-inf" and "nan" are not real.
    if len(real) >= 10:
        floor, loud = real[len(real) // 10], real[len(real) * 9 // 10]
        if loud - floor >= MIN_CONTRAST_DB:
            return min(floor + QUIET_ABOVE_FLOOR_DB, loud - QUIET_BELOW_LOUD_DB, QUIET_CEILING_DB)
    if len(real) <= 0.95 * len(levels):
        return DIGITAL_SILENCE_DB  # The only silence is digital silence (made or padded audio): only that is quiet.
    return None


def _speech_in(levels, quiet, start: int, end: int, window_ms: int) -> tuple[int, float]:
    """(ms louder than quiet, that as a share of the time) from start to end."""
    first, last = max(0, start // window_ms), min(len(levels), -(-end // window_ms))
    if last <= first:
        return 0, 0.0
    loud = sum(1 for level in levels[first:last] if level > quiet)
    return loud * window_ms, loud / (last - first)


def _is_sign_off(text: str) -> bool:
    rest = normalize(text)
    if not rest:
        return False
    for phrase in sorted(SIGN_OFFS, key=len, reverse=True):
        rest = re.sub(rf"(?<!\S){re.escape(phrase)}(?!\S)", " ", rest)
    left = rest.split()
    return len(left) < len(normalize(text).split()) and all(word in SIGN_OFF_GLUE for word in left)


def invented_reason(start: int, end: int, text: str, words=(), levels=None, quiet=None, *,
                    window_ms: int = LEVEL_WINDOW_MS) -> str:
    """Why a whisper line looks invented (a short plain sentence for the owner), or "" to keep it."""
    plain = " ".join(str(text).split())
    if not plain or SOUND_TAG.fullmatch(plain):
        return "a sound tag, not words"
    if CREDIT_LINE.search(plain):
        return "a subtitle credit line"
    duration = max(1, int(end) - int(start))
    if len(plain) >= MIN_FAST_CHARACTERS and len(plain) * 1000 / duration > MAX_SPOKEN_CPS:
        return "too many words for its time"
    if len(words) >= 3 and sum(1 for word in words if int(word[1]) - int(word[0]) <= NEAR_ZERO_WORD_MS) \
            >= NEAR_ZERO_SHARE * len(words):
        return "its words have almost no time"
    if levels and quiet is not None:
        speech_ms, share = _speech_in(levels, quiet, int(start) - SILENCE_LOOK_MS, int(end) + SILENCE_LOOK_MS,
                                      window_ms)
        if share < SILENT_SPEECH_SHARE and speech_ms < SILENT_SPEECH_MS:
            return "nobody speaks there (silence)"
        if share < SIGN_OFF_SPEECH_SHARE and _is_sign_off(plain):
            return "a sign-off line over little sound"
    return ""


def filter_hallucinations(cues, words=None, levels=None, *, window_ms: int = LEVEL_WINDOW_MS):
    """(kept lines, kept words, left-out lines) for whisper's lines ``cues`` [start, end, text], their word timings
    ``words`` (or None) and the recording's ``levels`` (dBFS per ``window_ms``, from the same start; None when not
    measured: then only sound tags, credits and impossible timing are left out). A left-out line is
    [start, end, text, reason, its words]; its words leave the word list with it."""
    quiet = quiet_level(levels) if levels else None
    timed = sorted([int(start), int(end), str(text)] for start, end, text in (words or []))
    starts = [word[0] for word in timed]
    kept, left_out, gone = [], [], set()
    previous = ""
    for start, end, text in sorted([int(cue[0]), int(cue[1]), str(cue[2])] for cue in cues):
        first, last = bisect_left(starts, start), bisect_left(starts, max(start + 1, end))
        inside = timed[first:last]
        reason = invented_reason(start, end, text, inside, levels, quiet, window_ms=window_ms)
        if reason:
            if reason.startswith("nobody") and normalize(text) == previous:
                reason = "a repeated line where nobody speaks"
            left_out.append([start, end, text, reason, [list(word) for word in inside]])
            gone.update(range(first, last))
        else:
            kept.append([start, end, text])
        previous = normalize(text)
    return kept, [word for index, word in enumerate(timed) if index not in gone], left_out


def tighten_word_spans(words, levels, *, window_ms: int = LEVEL_WINDOW_MS, quiet_ms: int = TIGHT_QUIET_MS,
                       pad_ms: int = TIGHT_PAD_MS) -> list:
    """Word timings [start, end, word] with the quiet whisper stretched a word over left out: ``quiet_ms`` or more
    of quiet at a word's start or end goes, keeping ``pad_ms`` beside its sound - so a pause between two words is a
    gap again (IMG_7188, 17 Nov 2026: "How" ran over the first second of silence, every word touched the next and
    no pause inside a sentence could be cut). A word with no sound keeps its span (the hallucination filter judges
    those); without a usable level the words come back unchanged."""
    quiet = quiet_level(levels) if levels else None
    if quiet is None:
        return [[int(start), int(end), str(word)] for start, end, word in words]
    size, count, out, silent = int(window_ms), len(levels), [], []

    def loud_between(low: int, high: int) -> bool:
        return any(levels[index] > quiet for index in range(max(0, low // size), min(count, -(-high // size))))
    for start, end, word in words:
        start, end = int(start), int(end)
        loud = [index for index in range(max(0, start // size), min(count, -(-end // size)))
                if levels[index] > quiet]
        if loud:
            sound_start, sound_end = loud[0] * size, (loud[-1] + 1) * size
            if sound_start - start >= quiet_ms:
                start = sound_start - pad_ms
            if end - sound_end >= quiet_ms:
                end = sound_end + pad_ms
        else:
            silent.append(len(out))
        out.append([start, max(start + 1, end), str(word)])
    # Whisper put words wholly in the quiet beside the voice (IMG_7188: "How" over the first second, the voice
    # starting at 1.2 s; IMG_7232, 18 Nov 2026: two short words filling a 0.8 s pause, so no pause could be cut):
    # a run of such touching words keeps the TIGHT_GUESS_MS that touch the voice, shared by their letters.
    runs = []
    for index in silent:
        if runs and runs[-1][-1] == index - 1 and out[index][0] - out[index - 1][1] < quiet_ms:
            runs[-1].append(index)
        else:
            runs.append([index])
    for run in runs:
        first, last = out[run[0]][0], out[run[-1]][1]
        if last - first <= TIGHT_GUESS_MS + quiet_ms:
            _shrink_inside_pause(out, run, levels, quiet, size)
            continue
        if loud_between(last, last + quiet_ms):
            low, high = last - TIGHT_GUESS_MS, last
        elif loud_between(first - quiet_ms, first):
            low, high = first, first + TIGHT_GUESS_MS
        else:
            continue  # No voice beside it: the hallucination filter judges it.
        letters, at = sum(max(1, len(out[index][2])) for index in run), low
        for number, index in enumerate(run):
            until = high if number == len(run) - 1 else at + (high - low) * max(1, len(out[index][2])) // letters
            out[index][0], out[index][1] = at, max(at + 1, until)
            at = until
    return out


def fit_to_sound(path, words, duration_ms: int, cancel_event=None) -> list:
    """Stored word timings [start, end, word] (source ms) fitted to the media's sound as a new transcript's are:
    edges out of the sound (snap_word_edges), the quiet whisper put inside words left out (tighten_word_spans).
    Unchanged when the sound cannot be measured or tells nothing."""
    levels = loudness_windows(path, 0, max(1, int(duration_ms)), cancel_event, window_ms=LEVEL_WINDOW_MS)
    if not levels or quiet_level(levels) is None:
        return [[int(start), int(end), str(word)] for start, end, word, *_rest in words]
    plain = [[int(start), int(end), str(word)] for start, end, word, *_rest in words]
    return tighten_word_spans(snap_word_edges(plain, levels), levels)


def _shrink_inside_pause(out: list, run: list, levels, quiet: float, size: int) -> None:
    """A short run of words with no sound inside a pause (whisper's timing, IMG_7232: a 0.25 s word in the middle of
    a 0.55 s pause, so it could not be cut) shrinks to SILENT_WORD_MS a word against its neighbour on the side where
    the voice is nearer - the rest of the pause is a gap again. Without a voice on either side nothing moves."""
    count = len(levels)
    first, last = out[run[0]][0], out[run[-1]][1]
    before = next((index for index in range(min(count, first // size) - 1, -1, -1) if levels[index] > quiet), None)
    after = next((index for index in range(max(0, last // size), count) if levels[index] > quiet), None)
    if before is None and after is None:
        return
    width = SILENT_WORD_MS * len(run)
    if after is not None and (before is None or after * size - last <= first - (before + 1) * size):
        low = max(first, last - width)  # Beside the next word, at the voice that follows.
    else:
        low = first
    high = min(last, low + width)
    step = max(1, (high - low) // len(run))
    for number, index in enumerate(run):
        start = low + number * step
        out[index][0], out[index][1] = start, high if number == len(run) - 1 else start + step


def snap_word_edges(words, levels, *, window_ms: int = LEVEL_WINDOW_MS, reach_ms: int = EDGE_REACH_MS) -> list:
    """Word timings [start, end, word] with each edge moved out of the sound, so a cut at a word edge never clips
    the word: where the sound just before a start (or just after an end) is still loud, the edge moves outwards
    to the nearest quiet window within ``reach_ms`` (else to the quietest window there when it is EDGE_DIP_DB
    quieter). An edge never crosses its neighbour; two words that touch share the quietest point between them.
    Without a usable level (quiet_level None) the words come back unchanged."""
    out = sorted([int(start), int(end), str(text)] for start, end, text in words)
    quiet = quiet_level(levels) if levels else None
    if quiet is None:
        return out
    count, w = len(levels), int(window_ms)

    def level(index: int) -> float:
        return levels[index] if 0 <= index < count else DIGITAL_SILENCE_DB

    def loud(index: int) -> bool:
        return level(index) > quiet

    for position, word in enumerate(out):
        start, end = word[0], word[1]
        previous = out[position - 1] if position else None
        following_start = out[position + 1][0] if position + 1 < len(out) else count * w
        if previous is not None and start <= previous[1]:  # The words touch: one shared boundary.
            boundary = start
            if loud(boundary // w):
                low, high = max(previous[0] + w, boundary - reach_ms // 2), min(end - w, boundary + reach_ms // 2)
                candidates = range(-(-low // w), high // w)
                if len(candidates):
                    best = min(candidates, key=lambda index: (level(index), abs(index * w - boundary)))
                    if level(best) <= level(boundary // w) - EDGE_DIP_DB or not loud(best):
                        boundary = best * w + w // 2
                        previous[1] = boundary
                        start = boundary
        else:
            bound = max(previous[1] if previous else 0, start - reach_ms)
            edge = (start - 1) // w
            if start > bound and loud(edge):
                candidates = range(edge, -(-bound // w) - 2, -1)  # Windows before the start, nearest first.
                candidates = [index for index in candidates if (index + 1) * w >= bound]
                quiet_one = next((index for index in candidates if not loud(index)), None)
                if quiet_one is not None:
                    start = max(bound, min(start, (quiet_one + 1) * w))
                elif candidates:
                    best = min(candidates, key=lambda index: level(index))
                    if level(best) <= level(edge) - EDGE_DIP_DB:
                        start = max(bound, min(start, best * w + w // 2))
        bound = min(following_start, end + reach_ms)
        edge = end // w
        if end < bound and loud(edge):
            candidates = [index for index in range(edge, bound // w + 1) if index * w <= bound]
            quiet_one = next((index for index in candidates if not loud(index)), None)
            if quiet_one is not None:
                end = min(bound, max(end, quiet_one * w))
            elif candidates:
                best = min(candidates, key=lambda index: level(index))
                if level(best) <= level(edge) - EDGE_DIP_DB:
                    end = min(bound, max(end, best * w + w // 2))
        word[0], word[1] = start, max(start + 1, end)
    return out


def vad_model_for(model) -> Path | None:
    """The voice-activity model to use with a speech model: CUTROOM_WHISPER_VAD, else the pinned file beside the
    model when it is complete; None without one (transcription still works, as before)."""
    configured = os.environ.get("CUTROOM_WHISPER_VAD")
    if configured and Path(configured).is_file():
        return Path(configured)
    candidate = Path(model).parent / VAD_FILE
    return candidate if candidate.is_file() and candidate.stat().st_size == VAD_SIZE else None


def download_vad_model(data_dir, *, cancel_event=None) -> Path:
    """Fetch the voice-activity model beside the speech models (user-initiated, with a speech model), checked
    against its pinned size and SHA-256."""
    folder = model_dir(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / VAD_FILE
    if target.is_file() and target.stat().st_size == VAD_SIZE:
        return target
    temporary = folder / f".{VAD_FILE}.{uuid.uuid4().hex}.part"
    request = urllib.request.Request(VAD_URL, headers={"User-Agent": "Cutroom-Local/0.5"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response, temporary.open("wb") as handle:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise engine.RenderCancelled("Download cancelled.")
                chunk = response.read(1 << 16)
                if not chunk:
                    break
                handle.write(chunk)
        if temporary.stat().st_size != VAD_SIZE or file_sha256(temporary) != VAD_SHA256:
            raise engine.MediaError("The voice-activity model did not match its published checksum, so it was "
                                    "removed. Try the download again.")
        os.replace(temporary, target)
    finally:
        try:
            temporary.unlink()
        except OSError:
            pass
    return target


# ----- Speed (request 109, 15 November 2026). Measured on the owner's PC (RTX 2060, i7-9750H, busy with tests):
# - the whisper filter's own voice-activity check ran on the CPU over the WHOLE waiting sound again after every
#   0.6 s of new sound, with one thread per logical CPU busy-waiting for each 32 ms step (2 hours of CPU time for
#   1 hour of sound), and it started whisper at almost every 0.5 s pause: 16 whisper runs for 90 s of a talk, each
#   one a full 30 s pass of the model. Small on 90 s of Urdu: 371 s with it, 27 s without it. Turbo: 36 s / 11 s.
# - below-normal priority starved the process while other programs were busy (R4: about 7 times slower).
# So Cutroom now decodes the sound ONCE to 16 kHz mono floats, measures its level (the same numbers as
# speech_cleanup.loudness_windows), cuts it itself into pieces of at most PIECE_SECONDS at the quietest moment of
# each piece's last part (never inside a word), and gives whisper exactly one piece per run (asegment +
# asetnsamples make each piece one frame; the filter runs whisper when the next piece would overflow its queue).
# Whisper reads the decoded sound; the level is not decoded again; the process runs at normal priority.
PIECE_SECONDS = 30            # Whisper hears 30 s at a time; a longer piece would be cut by whisper.cpp itself.
PIECE_SEARCH_SHARE = 0.6      # Each cut is looked for in the last 40 % of a piece (pieces of 18-30 s).
PIECE_QUIET_MS = 400          # The cut goes in the middle of the quietest 400 ms there.
PCM_RATE = 16000
PCM_CHAIN = "aformat=sample_fmts=flt:sample_rates=16000:channel_layouts=mono"
LEVEL_CHAIN = "aformat=sample_rates=16000:channel_layouts=mono"  # As loudness_windows (16-bit there).
GPU_FILTER_THREADS = 1        # On the graphics card the CPU only feeds it: more threads only busy-wait (the same text).
CPU_FILTER_THREADS = max(1, min(8, (os.cpu_count() or 2) // 2))  # On the CPU: one per core, not per logical CPU.
DECODE_TIMEOUT_S = 3 * 3600


def _escape(value: str) -> str:
    """A filter option value: backslashes as slashes, colons and quotes escaped."""
    return str(value).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def decode_pcm(path, destination, *, levels_destination=None, in_ms=0, duration_ms=None, cancel_event=None) -> int:
    """Decode the media's sound once to 16 kHz mono 32-bit floats (raw, little-endian) in ``destination``: the
    samples the whisper filter got from the media; their number. ``levels_destination``: the same FFmpeg run also
    writes the 16-bit samples speech_cleanup.loudness_windows and the speech map measure (their own 16 kHz mono
    conversion: an integer output gets a down-mix scaled not to clip, 3 dB quieter for stereo). ``destination``
    None: only that file (the number is then of 16-bit samples). Raises MediaError when FFmpeg fails,
    RenderCancelled on a cancel. Normal priority: the owner waits for it."""
    ffmpeg, _ = engine.discover_tools()
    seek = ((["-ss", engine._seconds(int(in_ms))] if in_ms or duration_ms is not None else [])
            + (["-t", engine._seconds(int(duration_ms))] if duration_ms is not None else []))
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *seek, "-i", str(path)]
    if destination is not None:
        command += ["-vn", "-af", PCM_CHAIN, "-f", "f32le", str(destination)]
    if levels_destination is not None:
        command += ["-map", "0:a:0", "-af", LEVEL_CHAIN, "-f", "s16le", str(levels_destination)]
    with tempfile.TemporaryFile() as errors:
        try:
            process = proc_guard.popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errors,
                                       **engine._process_options())
        except OSError as error:
            raise engine.MediaError(f"Could not decode the sound: {error}") from error
        try:
            deadline = time.monotonic() + DECODE_TIMEOUT_S
            while True:
                try:
                    code = process.wait(timeout=0.1)
                    break
                except subprocess.TimeoutExpired:
                    engine._check_cancel(cancel_event)
                    if time.monotonic() > deadline:
                        raise engine.MediaError("Decoding the sound took too long.")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
        if code != 0:
            errors.seek(0)
            raise engine.MediaError("Could not decode the sound.\n"
                                    + errors.read()[-2000:].decode("utf-8", errors="replace"))
    if destination is None:
        return Path(levels_destination).stat().st_size // 2
    return Path(destination).stat().st_size // 4


def pcm_levels(pcm16, *, window_ms: int = LEVEL_WINDOW_MS) -> list[float]:
    """The RMS level (dBFS) per ``window_ms`` window of 16 kHz 16-bit samples (decode_pcm's levels file, or an
    array of int16): exactly what speech_cleanup.loudness_windows reads from FFmpeg's astats (samples / 32767, a
    sum of squares in double precision in order, the last shorter window too, six decimals as printed, digital
    silence -inf), without decoding the media again."""
    import numpy as np
    samples = np.memmap(pcm16, dtype="<i2", mode="r") if isinstance(pcm16, (str, Path)) else np.asarray(pcm16, "<i2")
    size = PCM_RATE * int(window_ms) // 1000
    levels: list[float] = []
    step = size * 20000  # 200 s at a time: an hour never sits in memory as doubles.
    for first in range(0, len(samples), step):
        block = np.asarray(samples[first:first + step], dtype=np.float64) / 32767.0
        whole = len(block) // size * size
        parts = [block[:whole].reshape(-1, size)] + ([block[whole:].reshape(1, -1)] if whole < len(block) else [])
        for part in parts:
            sums = np.cumsum(part * part, axis=1)[:, -1]  # In order, as astats adds them.
            with np.errstate(divide="ignore"):
                values = 20 * np.log10(np.sqrt(sums / part.shape[1]))
            levels.extend(float(f"{value:f}") for value in values.tolist())
    if isinstance(samples, np.memmap):
        mapping = samples._mmap  # noqa: SLF001 - Windows keeps a mapped file undeletable until it is closed.
        del samples
        if mapping is not None:
            mapping.close()
    return levels


def plan_pieces(levels, samples: int, *, piece_seconds: int = PIECE_SECONDS,
                window_ms: int = LEVEL_WINDOW_MS) -> list[int]:
    """Where to cut ``samples`` 16 kHz samples into pieces of at most ``piece_seconds``: the sample positions of
    the cuts (empty when it fits in one piece). Each cut is the middle of the quietest PIECE_QUIET_MS in the last
    part of its piece (the later one of equals), by the levels (dBFS per ``window_ms``)."""
    import numpy as np
    per_window = PCM_RATE * int(window_ms) // 1000
    longest = PCM_RATE * int(piece_seconds)
    if samples <= longest:
        return []
    level = np.maximum(np.asarray(levels, dtype=np.float64), -120.0) if len(levels) else np.zeros(0)
    width = max(1, PIECE_QUIET_MS // int(window_ms))
    sums = np.concatenate([[0.0], np.cumsum(level)])
    cuts, start = [], 0
    while samples - start > longest:
        low = start + int(longest * PIECE_SEARCH_SHARE)
        first, last = -(-low // per_window), (start + longest) // per_window - width  # Window spans inside.
        if last >= first and last + width <= len(level):
            means = (sums[first + width:last + width + 1] - sums[first:last + 1]) / width
            best = first + int(len(means) - 1 - np.argmin(means[::-1]))  # The latest of the quietest.
            cut = (best * per_window + width * per_window // 2) // 16 * 16  # A whole millisecond.
        else:
            cut = start + longest
        cut = min(start + longest, max(low, cut))
        cuts.append(cut)
        start = cut
    return cuts


def piece_chain(cuts, samples: int) -> str:
    """The filters that make each planned piece one frame, in order, before whisper: asegment splits at the
    cuts, asetpts starts each piece at zero (concat adds the earlier pieces' length back, so the times are the
    file's), asetnsamples joins a piece's frames into one; "" without cuts."""
    if not cuts:
        return ""
    bounds = [0, *[int(cut) for cut in cuts], int(samples)]
    count = len(bounds) - 1
    parts = [f"asegment=samples={'|'.join(str(cut) for cut in bounds[1:-1])}"
             + "".join(f"[w{number}]" for number in range(count))]
    for number in range(count):
        parts.append(f"[w{number}]asetpts=PTS-STARTPTS,"
                     f"asetnsamples=n={max(1, bounds[number + 1] - bounds[number])}:p=0[p{number}]")
    return ";".join(parts) + ";" + "".join(f"[p{number}]" for number in range(count)) + f"concat=n={count}:v=0:a=1,"


def keep_in_pieces(cues, cuts) -> list[list]:
    """Cues [start, end, text] whose end runs past the end of the piece whisper heard (a cut, in samples) end
    there: whisper's last time in a piece can reach past the sound it was given (it always reads 30 s)."""
    edges = sorted(int(cut) // (PCM_RATE // 1000) for cut in cuts)
    kept = []
    for start, end, text in cues:
        index = bisect_left(edges, int(start) + 1)  # The first cut after the start: the end of its piece.
        if index < len(edges) and int(end) > edges[index]:
            end = edges[index]
        kept.append([int(start), int(end), text])
    return kept


def transcribe(path, model, *, language="auto", cancel_event=None, progress=None, queue_seconds=None,
               max_len=0, in_ms=0, duration_ms=None, vad=True, clean=True) -> Cues:
    """Transcribe one media file offline; returns source-time cues (ms).

    The sound is decoded once (decode_pcm) and its level measured (pcm_levels). With ``vad`` (default) Cutroom
    cuts it at quiet moments into pieces of at most PIECE_SECONDS (plan_pieces) and whisper hears one piece per
    run, so no word is cut at a fixed chunk edge. With ``vad`` False whisper hears fixed 20 s chunks. When the
    sound cannot be decoded first, whisper reads the media itself as before (with the voice-activity model beside
    ``model`` when ``vad``).

    With ``clean`` (default) lines whisper invented (filter_hallucinations, by the level in LEVEL_WINDOW_MS
    windows) are left out and listed in the result's ``left_out``, and with one word per cue the word edges are
    moved out of the sound (snap_word_edges).

    ``max_len`` > 0 splits segments at word boundaries (1 = one word per cue,
    for cleanup tools). ``in_ms`` / ``duration_ms`` limit the pass to a range
    of the file; cue times are then relative to ``in_ms``."""
    model = Path(model)
    if not model.is_file():
        raise engine.MediaError(f"The speech model is missing: {model}")
    if language not in LANGUAGES:
        raise engine.MediaError("Choose a supported transcription language.")
    source = engine.probe_media(path)
    if not source.has_audio:
        raise engine.MediaError("This media has no sound to transcribe.")
    ffmpeg, _ = engine.discover_tools()
    span = int(duration_ms) if duration_ms is not None else max(1, source.duration_ms - int(in_ms))
    seek = (["-ss", engine._seconds(int(in_ms)), "-t", engine._seconds(span)]
            if (in_ms or duration_ms is not None) else [])
    folder = Path(tempfile.gettempdir())
    stamp = uuid.uuid4().hex
    destination = folder / f"cutroom-whisper-{stamp}.json"
    log = folder / f"cutroom-whisper-{stamp}.log"
    pcm = folder / f"cutroom-whisper-{stamp}.f32"
    pcm16 = folder / f"cutroom-whisper-{stamp}.s16"
    levels, samples = None, 0

    def measure(float_file) -> int:
        """Decode (and keep the levels); the number of samples, 0 when FFmpeg could not decode the sound."""
        nonlocal levels
        try:
            count = decode_pcm(path, float_file, levels_destination=pcm16, in_ms=in_ms,
                               duration_ms=duration_ms if seek else None, cancel_event=cancel_event)
            levels = pcm_levels(pcm16) if count else None
            return count
        except engine.RenderCancelled:
            for leftover in (pcm, pcm16):
                leftover.unlink(missing_ok=True)
            raise
        except (engine.MediaError, OSError, subprocess.SubprocessError, ValueError, MemoryError):
            return 0
    if vad:  # Fixed 20 s chunks (vad False) keep reading the media: the chunk edges stay where they were.
        samples = measure(pcm)  # 0: whisper reads the media itself, as before.
    vad_model = vad_model_for(model) if vad and not samples else None
    if queue_seconds is None:
        queue_seconds = PIECE_SECONDS if vad else 20
    cuts = plan_pieces(levels or [], samples, piece_seconds=int(queue_seconds)) if samples and vad else []

    def command_for(gpu: int | None) -> list:
        device = "use_gpu=0" if gpu is None else f"use_gpu=1:gpu_device={int(gpu)}"
        threads = GPU_FILTER_THREADS if gpu is not None else CPU_FILTER_THREADS
        chain = (f"aformat=sample_rates=16000:channel_layouts=mono,{piece_chain(cuts, samples)}"
                 f"whisper=model='{_escape(model)}':"
                 f"language={language}:queue={int(queue_seconds)}:format=json:{device}:threads={threads}:"
                 f"destination='{_escape(destination)}'"
                 + (f":max_len={int(max_len)}" if max_len else "")
                 + (f":vad_model='{_escape(vad_model)}'" if vad_model else ""))
        source_input = (["-f", "f32le", "-ar", str(PCM_RATE), "-ch_layout", "mono", "-i", str(pcm)] if samples
                        else [*seek, "-i", str(path), "-vn"])
        filters = ["-af", chain]
        if engine.command_length(filters) > engine.MAX_COMMAND_CHARS // 2:  # A very long talk: many pieces.
            script = folder / f"cutroom-whisper-{stamp}.filters"
            script.write_text(chain, encoding="utf-8")
            filters = ["-/af", str(script)]
        return [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", *source_input, *filters,
                "-f", "null", "-progress", "pipe:1", "-stats_period", "0.5", "-nostats", "-"]
    gpu = whisper_gpu(ffmpeg, model)
    try:
        try:
            # interactive: the owner waits, so normal priority and no queue behind an export (the work is mostly
            # on the graphics card; R4 measured below-normal priority about 7 times slower on a busy PC).
            engine._run_render(command_for(gpu), max(1, span), log, cancel_event, progress, interactive=True)
        except engine.MediaError as error:
            if gpu is None or isinstance(error, engine.RenderCancelled):
                raise
            with _WHISPER_GPU_LOCK:
                _WHISPER_GPU_FAILED.add(str(ffmpeg))
            logging.getLogger("cutroom").info("Whisper failed on the graphics card (%s); it runs on the CPU.",
                                              str(error)[-200:])
            destination.unlink(missing_ok=True)
            engine._run_render(command_for(None), max(1, span), log, cancel_event, progress, interactive=True)
        if not destination.is_file():
            raise engine.MediaError("Whisper produced no transcript file.")
        cues = parse_segments(destination.read_text(encoding="utf-8", errors="replace"))
        if cuts:
            cues = keep_in_pieces(cues, cuts)
        if clean and cues and levels is None and not vad:
            measure(None)  # The level only: one quick decode, the same numbers as loudness_windows.
    finally:
        for leftover in (destination, log, pcm, pcm16, folder / f"cutroom-whisper-{stamp}.filters"):
            try:
                leftover.unlink()
            except OSError:
                pass
    if not clean or not cues:
        return Cues(cues)
    if levels is None:
        try:
            levels = loudness_windows(path, int(in_ms), span, cancel_event, window_ms=LEVEL_WINDOW_MS)
        except engine.RenderCancelled:
            raise
        except (engine.MediaError, OSError, subprocess.SubprocessError):
            levels = None  # Not measured: only sound tags, credits and impossible timing are left out.
    heard = _voice_map(path, cancel_event)
    if max_len == 1:
        lines, words, left_out = filter_hallucinations(group_words(cues), cues, levels)
        _lines, words, unvoiced = unvoiced_lines(lines, words, heard, int(in_ms))
        return Cues(tighten_word_spans(snap_word_edges(words, levels), levels) if levels else words,
                    left_out + unvoiced)
    kept, _words, left_out = filter_hallucinations(cues, None, levels)
    kept, _words, unvoiced = unvoiced_lines(kept, None, heard, int(in_ms))
    return Cues(kept, left_out + unvoiced)


# ----------------------------------------------------------------------------- lines with no voice under them
# The owner's edit of 1 Dec 2026 (IMG_0012, a 28.8 s classroom video): the speech map heard a voice for 0.6 s in
# all, yet whisper wrote "The first step is to the left side of the wall." over the whole video, words 2-4 s long.
# The level test did not catch it (the room was loud). The edit then built its title and captions on those words.
# A line is judged as a whole: whisper's WORD times drift into the pauses of a long talk (a test talk: "parents"
# placed in a 3.8 s silence while its voice was a second earlier), so a word-by-word test dropped real lines.
# IMG_0012's lines had 3-7 % voice (two blips of 0.2 s under "The first" over 5.9 s); a real talk's lines have
# about 36 % or more, also with drifted word times.
VOICE_LOOK_MS = 150          # A line's voice is looked for this much around its times.
VOICED_LINE_SHARE = 0.10     # A line keeps when at least this share of its time is voice (speech or singing).
UNVOICED_REASON = "no voice is heard under it (noise or a quiet room)"


def _voice_map(path, cancel_event=None):
    """The recording's speech map for unvoiced_lines; None when it cannot be made (nothing is then judged by it)."""
    try:
        import speech_map
        return speech_map.get_map(path, cancel_event)
    except engine.RenderCancelled:
        raise
    except Exception:  # noqa: BLE001 - a help only: without a map the lines stay as they are
        logging.getLogger("cutroom").info("No speech map for the transcript check.", exc_info=True)
        return None


def voiced_ms(heard, start: int, end: int) -> int:
    """Milliseconds of voice (speech, or singing / recitation that the map hears as music) in [start, end) of the
    recording's own time."""
    import speech_map
    size = int(heard.frame_ms)
    first, last = max(0, int(start) // size), min(len(heard.classes), -(-int(end) // size))
    if last <= first:
        return 0
    part = heard.classes[first:last]
    return int(((part == speech_map.SPEECH) | (part == speech_map.MUSIC)).sum()) * size


def unvoiced_lines(cues, words=None, heard=None, in_ms: int = 0):
    """(kept lines, kept words, left-out lines) like filter_hallucinations: a line [start, end, text] is left out
    when the speech map ``heard`` shows voice under less than VOICED_LINE_SHARE of its time (VOICE_LOOK_MS around
    it). ``words`` ([start, end, word] or None) leave with their line. Times
    are relative to ``in_ms`` in the recording. No map: everything is kept."""
    lines = [[int(cue[0]), int(cue[1]), str(cue[2])] for cue in cues]
    timed = sorted([int(start), int(end), str(text)] for start, end, text in (words or []))
    if heard is None or not lines:
        return lines, timed, []
    starts = [word[0] for word in timed]
    kept, left_out, gone = [], [], set()
    for start, end, text in lines:
        first, last = bisect_left(starts, start), bisect_left(starts, max(start + 1, end))
        low, high = in_ms + start - VOICE_LOOK_MS, in_ms + end + VOICE_LOOK_MS
        if voiced_ms(heard, low, high) < VOICED_LINE_SHARE * (high - low):
            left_out.append([start, end, text, UNVOICED_REASON, [list(word) for word in timed[first:last]]])
            gone.update(range(first, last))
        else:
            kept.append([start, end, text])
    return kept, [word for index, word in enumerate(timed) if index not in gone], left_out


# ----------------------------------------------------------------------------- takes: the second, repeat-keeping pass
# The owner's review of 18 Nov 2026 (his basics, point 1): when he says a sentence again (a false start, a retake),
# the last complete take stays. Whisper hears 30 s at once and often merges or drops the words said again, so the
# repeats were found only when the transcript happened to keep them. The sound shows the takes: stretches of voice
# with a pause between them. The second pass gives whisper ONE take per run (each take padded with silence to the
# queue), so a sentence said again after a pause keeps both sayings, each with its own times.
TAKE_PAUSE_MS = 300           # A quiet this long between two stretches of voice: two takes.
TAKE_MIN_MS = 120             # A blip of sound shorter than this is no take (a click, a breath).
TAKE_QUEUE_MIN_S = 3          # Whisper hears at least this much at once (a short take is padded with silence).
TAKE_EDGE_MS = 100            # Each take is heard with this much of the quiet around it.


@dataclass
class TakePass:
    """The second pass of one recording: ``takes`` [(start, end)] (voice between pauses), ``words`` [start, end,
    word] heard take by take (repeats kept), ``levels`` (dBFS per LEVEL_WINDOW_MS) - all in the recording's ms."""
    takes: list
    words: list
    levels: list
    model: str = ""


# On the processor the best model is far too slow for a second pass (turbo: over 8 minutes for his 55 s IMG_7232,
# against 11 s on his RTX 2060), so a smaller one hears the takes there.
TAKE_CPU_ORDER = ("ggml-small.bin", "ggml-base.bin", "ggml-medium.bin", "ggml-tiny.bin")


def take_model(data_dir) -> Path | None:
    """The speech model for the second, repeat-keeping pass (transcribe_takes): the best installed one when AI may
    use the graphics card, else a small one (TAKE_CPU_ORDER); None without the whisper filter or a model. Quick
    (no model is loaded): it may run on the window's own thread."""
    models = available_models(data_dir)
    if not models or not has_whisper_filter():
        return None
    import onnx_runtime
    if onnx_runtime.gpu_allowed():
        return models[0]
    by_name = {path.name: path for path in models}
    return next((by_name[name] for name in TAKE_CPU_ORDER if name in by_name), models[-1])


def voice_takes(levels, *, quiet=None, window_ms: int = LEVEL_WINDOW_MS, pause_ms: int = TAKE_PAUSE_MS,
                least_ms: int = TAKE_MIN_MS) -> list[tuple[int, int]]:
    """The takes of a recording from its sound: [(start, end)] stretches louder than its quiet level (quiet_level,
    or ``quiet``) with pauses of ``pause_ms`` or more between them; [] when the sound tells nothing."""
    if quiet is None:
        quiet = quiet_level(levels) if levels else None
    if quiet is None:
        return []
    takes: list[list[int]] = []
    size, start = int(window_ms), None
    for index, level in enumerate(list(levels) + [float("-inf")]):
        loud = level > quiet
        if loud and start is None:
            start = index
        elif not loud and start is not None:
            low, high = start * size, index * size
            if takes and low - takes[-1][1] < pause_ms:
                takes[-1][1] = high
            else:
                takes.append([low, high])
            start = None
    return [(low, high) for low, high in takes if high - low >= least_ms]


# A retake's words can touch the words beside them (IMG_7232: "پڑے گی | تو یہ سچویشن" and "ہے | جس کا ہم"); the only
# quiet there is a short dip between two words, 40-90 ms and 15-20 dB under the speech around it. The owner's
# question 202 (default, 20 Nov 2026): a retake cut - and only a retake cut - may go at the quietest point of such a
# measured dip (edit_compile._retakes; rules_engine.allow_retake_cut).
DIP_MIN_MS = 40               # A dip lasts at least this long ...
DIP_BELOW_DB = 10.0           # ... every window of it at least this far under the speech around it ...
DIP_DEEPEST_DB = 15.0         # ... and its quietest window at least this far under it.
DIP_SPEECH_MS = 1000          # The speech around it: the louder quarter of the windows this far on each side.


def quiet_dips(levels, start_ms: int, end_ms: int, *, window_ms: int = LEVEL_WINDOW_MS) -> list[tuple[int, int, int]]:
    """[(start, end, quietest)] (ms of the recording) of the dips in the sound between ``start_ms`` and ``end_ms``:
    DIP_MIN_MS or longer, every window DIP_BELOW_DB under the speech around it (its louder quarter within
    DIP_SPEECH_MS) and the quietest DIP_DEEPEST_DB under it - the middle of the quietest window."""
    size = int(window_ms)
    if not levels:
        return []
    around = sorted(level for level in levels[max(0, (int(start_ms) - DIP_SPEECH_MS) // size):
                                              max(0, (int(end_ms) + DIP_SPEECH_MS) // size)] if level > -95.0)
    if len(around) < 8:
        return []
    speech = around[len(around) * 3 // 4]
    first, last = max(0, int(start_ms) // size), min(len(levels), -(-int(end_ms) // size))
    found, run = [], []
    for index in range(first, last + 1):
        if index < last and levels[index] <= speech - DIP_BELOW_DB:
            run.append(index)
            continue
        if len(run) * size >= DIP_MIN_MS:
            deepest = min(run, key=lambda item: (levels[item], abs(item - (run[0] + run[-1]) / 2)))
            if levels[deepest] <= speech - DIP_DEEPEST_DB:
                found.append((run[0] * size, (run[-1] + 1) * size, deepest * size + size // 2))
        run = []
    return found


def take_bounds(takes, duration_ms: int, *, longest_ms: int = PIECE_SECONDS * 1000) -> list[tuple[int, int]]:
    """The pieces whisper hears, one take each: [(start, end)] from the middle of the pause before a take to the
    middle of the pause after it (TAKE_EDGE_MS of quiet at least, never more than half the pause); a take longer
    than ``longest_ms`` is split into equal parts."""
    pieces = []
    for index, (low, high) in enumerate(takes):
        before = takes[index - 1][1] if index else 0
        after = takes[index + 1][0] if index + 1 < len(takes) else int(duration_ms)
        start = max(0, low - min(TAKE_EDGE_MS, (low - before) // 2))
        end = min(int(duration_ms), high + min(TAKE_EDGE_MS, (after - high) // 2))
        parts = max(1, -(-(end - start) // int(longest_ms)))
        step = (end - start) / parts
        pieces += [(int(start + step * number), int(start + step * (number + 1))) for number in range(parts)]
    return [(low, high) for low, high in pieces if high > low]


def take_chain(bounds, samples: int, queue_samples: int) -> str:
    """The filters that give whisper one piece per run: asegment cuts the sound at the pieces' edges, each piece
    is padded with silence to exactly one queue (apad + asetnsamples: one frame each), the gaps between pieces are
    dropped (the times are mapped back by take_times)."""
    edges = sorted({0, int(samples), *(int(low) * (PCM_RATE // 1000) for low, _high in bounds),
                    *(min(int(samples), int(high) * (PCM_RATE // 1000)) for _low, high in bounds)})
    edges = [edge for edge in edges if 0 <= edge <= int(samples)]
    wanted = {int(low) * (PCM_RATE // 1000) for low, _high in bounds}
    count = len(edges) - 1
    parts = [f"asegment=samples={'|'.join(str(edge) for edge in edges[1:-1])}"
             + "".join(f"[s{number}]" for number in range(count))] if count > 1 else ["anull[s0]"]
    used = []
    for number in range(count):
        if edges[number] in wanted:
            parts.append(f"[s{number}]asetpts=PTS-STARTPTS,apad=whole_len={int(queue_samples)},"
                         f"atrim=end_sample={int(queue_samples)},asetnsamples=n={int(queue_samples)}:p=0[t{number}]")
            used.append(number)
        else:
            parts.append(f"[s{number}]anullsink")
    return ";".join(parts) + ";" + "".join(f"[t{number}]" for number in used) + f"concat=n={len(used)}:v=0:a=1,"


def take_times(cues, bounds, queue_ms: int) -> list[list]:
    """Whisper's cues on the padded pieces back on the recording's time: piece n starts at n * ``queue_ms``; a cue
    past its piece's own sound (whisper hearing the padding) is left out, one that runs past it ends there."""
    found = []
    for start, end, text in cues:
        number = int(start) // int(queue_ms)
        if not 0 <= number < len(bounds):
            continue
        low, high = bounds[number]
        offset = int(start) - number * int(queue_ms)
        if low + offset >= high:
            continue
        found.append([low + offset, min(high, low + int(end) - number * int(queue_ms)), text])
    return found


def transcribe_takes(path, model, *, language="auto", cancel_event=None, progress=None, takes=None) -> TakePass:
    """The second, repeat-keeping word pass over a whole recording (one word per cue): whisper hears each take on
    its own (voice_takes: the voice between pauses), so a sentence said again keeps both sayings. Lines over
    silence are left out (filter_hallucinations) and the word edges fitted to the sound, as in transcribe. A
    recording with no takes (no contrast in its sound) gives no words."""
    model = Path(model)
    if not model.is_file():
        raise engine.MediaError(f"The speech model is missing: {model}")
    if language not in LANGUAGES:
        raise engine.MediaError("Choose a supported transcription language.")
    ffmpeg, _ = engine.discover_tools()
    stamp = uuid.uuid4().hex
    folder = Path(tempfile.gettempdir())
    pcm, pcm16 = folder / f"cutroom-takes-{stamp}.f32", folder / f"cutroom-takes-{stamp}.s16"
    destination, log = folder / f"cutroom-takes-{stamp}.json", folder / f"cutroom-takes-{stamp}.log"
    script = folder / f"cutroom-takes-{stamp}.filters"
    try:
        samples = decode_pcm(path, pcm, levels_destination=pcm16, cancel_event=cancel_event)
        levels = pcm_levels(pcm16)
        duration = samples * 1000 // PCM_RATE
        takes = list(takes) if takes is not None else voice_takes(levels)
        bounds = take_bounds(takes, duration)
        if not bounds:
            return TakePass([], [], levels, model.name)
        queue_s = max(TAKE_QUEUE_MIN_S, -(-max(high - low for low, high in bounds) // 1000))
        queue = queue_s * PCM_RATE
        gpu = whisper_gpu(ffmpeg, model)

        def command_for(device: int | None) -> list:
            use = "use_gpu=0" if device is None else f"use_gpu=1:gpu_device={int(device)}"
            threads = GPU_FILTER_THREADS if device is not None else CPU_FILTER_THREADS
            chain = (take_chain(bounds, samples, queue)
                     + f"whisper=model='{_escape(model)}':language={language}:queue={int(queue_s)}:format=json:"
                     f"{use}:threads={threads}:destination='{_escape(destination)}':max_len=1")
            script.write_text(chain, encoding="utf-8")
            return [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "f32le", "-ar", str(PCM_RATE),
                    "-ch_layout", "mono", "-i", str(pcm), "-/filter_complex", str(script), "-f", "null",
                    "-progress", "pipe:1", "-stats_period", "0.5", "-nostats", "-"]
        span = max(1, len(bounds) * queue_s * 1000)
        try:
            engine._run_render(command_for(gpu), span, log, cancel_event, progress, interactive=True)
        except engine.MediaError as error:
            if gpu is None or isinstance(error, engine.RenderCancelled):
                raise
            with _WHISPER_GPU_LOCK:
                _WHISPER_GPU_FAILED.add(str(ffmpeg))
            destination.unlink(missing_ok=True)
            engine._run_render(command_for(None), span, log, cancel_event, progress, interactive=True)
        if not destination.is_file():
            raise engine.MediaError("Whisper produced no transcript file.")
        cues = take_times(parse_segments(destination.read_text(encoding="utf-8", errors="replace")), bounds,
                          queue_s * 1000)
    finally:
        for leftover in (pcm, pcm16, destination, log, script):
            try:
                leftover.unlink()
            except OSError:
                pass
    _lines, words, _left_out = filter_hallucinations(group_words(cues), cues, levels)
    words = tighten_word_spans(snap_word_edges(words, levels), levels)
    return TakePass([tuple(item) for item in takes], words, levels, model.name)


SENTENCE_END = ".?!۔"  # Latin sentence punctuation and the Urdu / Arabic full stop.


def group_words(words, *, max_chars: int = 42, gap_ms: int = 600, max_ms: int | None = None) -> list[list]:
    """Caption-length cues [start, end, text] from per-word cues: a new line starts after
    a sentence end, after a pause longer than ``gap_ms``, when the line would exceed
    ``max_chars`` characters (never splitting a word), or when it would last longer than ``max_ms``
    (subtitles.CAPTION_MAX_MS when not given: the longest a caption shows)."""
    if max_ms is None:
        from subtitles import CAPTION_MAX_MS
        max_ms = CAPTION_MAX_MS
    cues, current, start, end = [], [], 0, 0
    for word_start, word_end, word in sorted((int(s), int(e), " ".join(str(w).split())) for s, e, w in words):
        if not word:
            continue
        length = len(" ".join(current + [word]))
        if current and (word_start - end > gap_ms or length > max_chars or current[-1][-1] in SENTENCE_END
                        or max(end, word_end) - start > max_ms):
            cues.append([start, end, " ".join(current)])
            current = []
        if not current:
            start = word_start
        current.append(word)
        end = max(end if current[:-1] else word_end, word_end)
    if current:
        cues.append([start, end, " ".join(current)])
    return [cue for cue in cues if cue[1] > cue[0] or not cues]


def download_model(name, data_dir, *, cancel_event=None, progress=None) -> Path:
    """Fetch a whisper.cpp model into the app's model folder (user-initiated)."""
    if name not in MODELS:
        raise ValueError("Unknown speech model.")
    file_name, _size, _note = MODELS[name]
    folder = model_dir(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / file_name
    size, sha256 = MODEL_FILES[file_name]
    if target.is_file() and target.stat().st_size == size:
        return target  # Checked when it arrived; the size is exact.
    temporary = folder / f".{file_name}.{uuid.uuid4().hex}.part"
    request = urllib.request.Request(MODEL_STORE + file_name, headers={"User-Agent": "Cutroom-Local/0.4"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response, temporary.open("wb") as handle:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise engine.RenderCancelled("Download cancelled.")
                chunk = response.read(1 << 20)
                if not chunk:
                    break
                handle.write(chunk)
                done += len(chunk)
                if progress and total:
                    progress(min(99, done * 100 // total))
        if temporary.stat().st_size != size or file_sha256(temporary) != sha256:
            raise engine.MediaError(f"{file_name} did not match its published size and checksum, so it was "
                                    "removed. Try the download again.")
        os.replace(temporary, target)
        try:
            download_vad_model(data_dir, cancel_event=cancel_event)  # Small; it makes transcripts cleaner.
        except (OSError, engine.MediaError):
            pass  # Transcription works without it; the next model download tries again.
    finally:
        try:
            temporary.unlink()
        except OSError:
            pass
    if progress:
        progress(100)
    return target
