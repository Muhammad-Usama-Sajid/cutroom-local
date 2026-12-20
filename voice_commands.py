"""Push-to-talk voice commands (plan v2 Phase C "Natural-language quick commands, then voice"; decisions P19, Q22).

The owner holds the Hold to Talk button in Vidu's panel and speaks a short command in Urdu, English or Hindi. The
sound is recorded from the default microphone ONLY while the button is held (QAudioSource, in memory), transcribed
offline with whisper.cpp through FFmpeg's whisper filter (the same path as Transcribe Media Offline; the owner's
installed speech model or the test model), shown as words, and then understood as a quick command (quick_commands:
fixed rules, nothing done when unsure). Never always-on: nothing listens when the button is not held.

The sound never touches the disk: FFmpeg reads it from a pipe and only the words come back in a small temporary
JSON file that is deleted at once. Nothing is kept after transcription. No network anywhere (the model must already
be installed: Sequence > Transcribe Media Offline downloads one on the owner's request).

Research: docs/research/voice-commands.md (whisper.cpp against Vosk for short commands on this PC).
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import uuid

from PySide6.QtCore import QObject, QTimer, Signal

import media_engine as engine
import proc_guard
import transcription

SAMPLE_RATE = 16000       # whisper's own rate: no resampling.
CHANNELS = 1
BYTES_PER_SAMPLE = 2      # 16-bit PCM
MIN_SECONDS = 0.4         # A shorter hold is a slip of the hand, not a command.
MAX_SECONDS = 12.0        # Commands are short: the recording stops by itself after this.
TAIL_SILENCE_SECONDS = 0.6   # Appended so the last word is never cut at the end of the queue.
LANGUAGE = "auto"         # Urdu, English or Hindi: whisper detects the language.
# The fastest installed model that still hears Urdu / Hindi comes first; tiny only when nothing else is there.
MODEL_ORDER = ("ggml-base.bin", "ggml-small.bin", "ggml-large-v3-turbo-q5_0.bin", "ggml-medium.bin", "ggml-tiny.bin")
NOTE_FILE = Path("voice") / "microphone-note.txt"
MICROPHONE_NOTE = ("Hold to Talk records from your default microphone only while you hold the button. The sound is "
                   "turned into words on this PC (offline) and is not kept anywhere. Nothing listens when the button "
                   "is not held.")


# ----------------------------------------------------------------------------- what this PC has
def model_path(data_dir=None) -> Path | None:
    """The speech model for commands: CUTROOM_WHISPER_MODEL, else the installed model earliest in MODEL_ORDER
    (transcription.available_models), else any installed one; None when there is no model."""
    found = transcription.available_models(data_dir) if data_dir is not None else []
    configured = os.environ.get("CUTROOM_WHISPER_MODEL")
    if configured and Path(configured).is_file():
        return Path(configured)
    by_name = {path.name: path for path in found}
    for name in MODEL_ORDER:
        if name in by_name:
            return by_name[name]
    return found[0] if found else None


def microphone_name() -> str:
    """The default microphone's name, "" when there is none (or QtMultimedia cannot be loaded)."""
    try:
        from PySide6.QtMultimedia import QMediaDevices
        device = QMediaDevices.defaultAudioInput()
        return "" if device.isNull() else device.description()
    except Exception:  # noqa: BLE001 - no sound system at all: voice is simply not available
        return ""


def availability(data_dir=None, *, microphone: bool = True) -> dict:
    """{"ok", "reason", "model", "microphone", "whisper"}: whether Hold to Talk can work here and, when not, why in
    one plain sentence (shown as the button's tooltip)."""
    model = model_path(data_dir)
    name = microphone_name() if microphone else "(not checked)"
    whisper = transcription.has_whisper_filter()
    if not whisper:
        reason = "This FFmpeg has no whisper filter, so speech cannot be turned into words."
    elif model is None:
        reason = ("No speech model is installed. Sequence > Transcribe Media Offline (Whisper)... downloads one "
                  "(the Draft model is enough).")
    elif not name:
        reason = "No microphone was found. Plug one in or choose a default recording device in Windows."
    else:
        reason = ""
    return {"ok": not reason, "reason": reason, "model": model, "microphone": name, "whisper": whisper}


# ----------------------------------------------------------------------------- the words of a recording
def _escape(value: str) -> str:
    return value.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def transcribe_pcm(pcm: bytes, model, *, language: str = LANGUAGE, sample_rate: int = SAMPLE_RATE,
                   channels: int = CHANNELS, sample_format: str = "s16le", timeout: int = 180) -> str:
    """The words of raw PCM sound (``sample_format`` as FFmpeg names it: s16le, f32le...), transcribed offline by
    the whisper filter. The sound goes to FFmpeg through a pipe; only the words come back, in a temporary JSON file
    that is deleted here. "" when nothing was heard."""
    model = Path(model)
    if not model.is_file():
        raise engine.MediaError(f"The speech model is missing: {model}")
    if language not in transcription.LANGUAGES:
        raise engine.MediaError("Choose a supported transcription language.")
    if not pcm:
        return ""
    width = {"s16le": 2, "s32le": 4, "f32le": 4, "u8": 1}.get(sample_format, BYTES_PER_SAMPLE)
    silence = bytes(int(TAIL_SILENCE_SECONDS * sample_rate) * channels * width)
    seconds = len(pcm) / (sample_rate * channels * width)
    queue = int(seconds + TAIL_SILENCE_SECONDS) + 2  # One queue for the whole command: no chunk edge inside a word.
    ffmpeg, _probe = engine.discover_tools()
    destination = Path(tempfile.gettempdir()) / f"cutroom-voice-{uuid.uuid4().hex}.json"

    def command_for(gpu: int | None) -> list:  # The graphics card as Transcribe chooses it (R42), else the CPU.
        device = "use_gpu=0" if gpu is None else f"use_gpu=1:gpu_device={int(gpu)}"
        chain = (f"aformat=sample_rates={SAMPLE_RATE}:channel_layouts=mono,whisper=model='{_escape(str(model))}':"
                 f"language={language}:queue={queue}:format=json:{device}:"
                 f"destination='{_escape(str(destination))}'")
        return [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", sample_format, "-ar", str(sample_rate), "-ac",
                str(channels), "-i", "pipe:0", "-af", chain, "-f", "null", "-"]
    gpu = transcription.whisper_gpu(ffmpeg, model)
    try:
        result = proc_guard.run(command_for(gpu), input=pcm + silence, capture_output=True, timeout=timeout,
                                **engine._process_options())
        if result.returncode != 0 and gpu is not None:
            # The card failed: the CPU runs it, and the card is not tried again in this process (as Transcribe).
            with transcription._WHISPER_GPU_LOCK:
                transcription._WHISPER_GPU_FAILED.add(str(ffmpeg))
            logging.getLogger("cutroom").info("Whisper failed on the graphics card (%s); it runs on the CPU.",
                                              result.stderr.decode("utf-8", "replace").strip()[-200:])
            destination.unlink(missing_ok=True)
            result = proc_guard.run(command_for(None), input=pcm + silence, capture_output=True, timeout=timeout,
                                    **engine._process_options())
        if result.returncode != 0:
            raise engine.MediaError("The speech model could not read the recording: "
                                    + result.stderr.decode("utf-8", "replace").strip()[-300:])
        if not destination.is_file():
            return ""
        cues = transcription.parse_segments(destination.read_text(encoding="utf-8", errors="replace"))
    finally:
        try:
            destination.unlink()
        except OSError:
            pass
    return words_of(cues)


def words_of(cues) -> str:
    """The spoken words of whisper's cues as one line; sound tags ("[BLANK_AUDIO]", "(music)") are left out."""
    lines = []
    for _start, _end, text in cues:
        plain = " ".join(str(text).split())
        if plain and not transcription.SOUND_TAG.fullmatch(plain):
            lines.append(plain)
    return " ".join(lines).strip()


# ----------------------------------------------------------------------------- recording while the button is held
class Recorder(QObject):
    """The default microphone into memory, between start() and stop(). Nothing is recorded outside that span and
    nothing is written to disk."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._source = None
        self._buffer = None
        self.sample_rate, self.channels, self.sample_format = SAMPLE_RATE, CHANNELS, "s16le"

    @property
    def recording(self) -> bool:
        return self._source is not None

    def start(self) -> None:
        from PySide6.QtCore import QBuffer, QIODevice
        from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices
        if self._source is not None:
            return
        device = QMediaDevices.defaultAudioInput()
        if device.isNull():
            raise RuntimeError("No microphone was found.")
        audio_format = QAudioFormat()
        audio_format.setSampleRate(SAMPLE_RATE)
        audio_format.setChannelCount(CHANNELS)
        audio_format.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not device.isFormatSupported(audio_format):
            audio_format = device.preferredFormat()  # FFmpeg resamples whatever the microphone gives.
        names = {QAudioFormat.SampleFormat.Int16: "s16le", QAudioFormat.SampleFormat.Int32: "s32le",
                 QAudioFormat.SampleFormat.Float: "f32le", QAudioFormat.SampleFormat.UInt8: "u8"}
        self.sample_rate = audio_format.sampleRate()
        self.channels = audio_format.channelCount()
        self.sample_format = names.get(audio_format.sampleFormat(), "s16le")
        self._buffer = QBuffer(self)
        self._buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        self._source = QAudioSource(device, audio_format, self)
        self._source.start(self._buffer)

    def stop(self) -> bytes:
        """Stop and return the sound recorded since start() (b"" when nothing was recording)."""
        if self._source is None:
            return b""
        self._source.stop()
        data = bytes(self._buffer.data())
        self._buffer.close()
        self._source.deleteLater()
        self._buffer.deleteLater()
        self._source = self._buffer = None
        return data


class PushToTalk(QObject):
    """press() starts recording, release() stops it and turns the sound into words on a worker thread; ``heard``
    brings the words (in the main thread), ``failed`` a plain sentence, ``state`` "recording" / "transcribing" /
    "idle". ``transcribe`` and ``recorder`` can be replaced (tests)."""

    heard = Signal(str)
    failed = Signal(str)
    state = Signal(str)
    _result = Signal(str, str)   # (words, error) from the worker thread, delivered in the main thread

    def __init__(self, model=None, *, data_dir=None, language: str = LANGUAGE, parent=None, recorder=None,
                 transcribe=None):
        super().__init__(parent)
        self.model = Path(model) if model else None
        self.data_dir = data_dir
        self.language = language
        self.recorder = recorder if recorder is not None else Recorder(self)
        self._transcribe = transcribe if transcribe is not None else transcribe_pcm
        self.busy = False
        self.last_seconds = 0.0
        self._result.connect(self._finish)
        self._limit = QTimer(self)
        self._limit.setSingleShot(True)
        self._limit.timeout.connect(self.release)

    def press(self) -> None:
        if self.busy or self.recorder.recording:
            return
        if self.model is None:
            self.model = model_path(self.data_dir)
        if self.model is None:
            self.failed.emit(availability(self.data_dir, microphone=False)["reason"])
            return
        try:
            self.recorder.start()
        except Exception as error:  # noqa: BLE001 - the sound system's own errors, in plain words
            self.failed.emit(f"The microphone could not be opened: {error}")
            return
        self._started = time.perf_counter()
        self._limit.start(int(MAX_SECONDS * 1000))
        self.state.emit("recording")

    def release(self) -> None:
        if not self.recorder.recording:
            return
        self._limit.stop()
        pcm = self.recorder.stop()
        width = {"s16le": 2, "s32le": 4, "f32le": 4, "u8": 1}.get(self.recorder.sample_format, 2)
        self.last_seconds = len(pcm) / max(1, self.recorder.sample_rate * self.recorder.channels * width)
        if self.last_seconds < MIN_SECONDS:
            self.state.emit("idle")
            self.failed.emit("Hold the button while you speak, then let go.")
            return
        self.busy = True
        self.state.emit("transcribing")
        rate, channels, sample_format = self.recorder.sample_rate, self.recorder.channels, self.recorder.sample_format
        threading.Thread(target=self._work, args=(pcm, rate, channels, sample_format), daemon=True,
                         name="cutroom-voice").start()

    def _work(self, pcm: bytes, rate: int, channels: int, sample_format: str) -> None:
        try:
            words = self._transcribe(pcm, self.model, language=self.language, sample_rate=rate, channels=channels,
                                     sample_format=sample_format)
        except Exception as error:  # noqa: BLE001 - reported in the panel, never raised into Qt
            self._result.emit("", str(error))
            return
        self._result.emit(words or "", "")

    def _finish(self, words: str, error: str) -> None:
        self.busy = False
        self.state.emit("idle")
        if error:
            self.failed.emit(f"The words could not be made out: {error}")
        elif not words:
            self.failed.emit("No words were heard. Hold the button, speak, then let go.")
        else:
            self.heard.emit(words)


# ----------------------------------------------------------------------------- the first-time note
def note_shown(data_dir) -> bool:
    return data_dir is not None and (Path(data_dir) / NOTE_FILE).is_file()


def mark_note_shown(data_dir) -> None:
    if data_dir is None:
        return
    path = Path(data_dir) / NOTE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"Shown {time.strftime('%Y-%m-%d %H:%M:%S')}\n{MICROPHONE_NOTE}\n", encoding="utf-8")


__all__ = ["LANGUAGE", "MAX_SECONDS", "MICROPHONE_NOTE", "MIN_SECONDS", "MODEL_ORDER", "PushToTalk", "Recorder",
           "SAMPLE_RATE", "availability", "mark_note_shown", "microphone_name", "model_path", "note_shown",
           "transcribe_pcm", "words_of"]
