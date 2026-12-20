"""Record Voice-over: the owner's own voice from a microphone, placed on the timeline (the owner's answer R44 of
14 November 2026, docs/DECISIONS.md row 53: "a Record Voice-over button").

It sits beside Generate Voice-over (voice_generate.py) in the Edit menu and lands on the timeline the same way: a
WAV in the project's voice folder ("<project folder>/Cutroom Voice", Editor.voice_folder's place), added to the
Media Bin and placed at the playhead on a free "Voice-over" audio track (a new one when none is free), as ONE undo.
A recorded take is the free, Local path: nothing leaves the PC and nothing is marked as a synthetic voice.

  The device  MicRecorder (Qt Multimedia's QAudioSource) reads the chosen microphone and hands 16-bit PCM to the
              dialog in pieces (``chunk``). It is the only part that needs a microphone, so tests replace it with a
              stand-in (the dialog's ``recorder`` argument). Whatever the microphone gives (Int16, Int32, Float,
              UInt8) becomes 16-bit (to_int16).
  The dialog  RecordVoiceDialog: the microphone, a count-in (3, 2, 1), Record, Stop, Record Again, Cancel, a level
              meter (audio_meter.LevelMeter fed by audio_meter.LevelAnalyzer) and a warning when the voice is too
              loud. The take is written while it is recorded (TakeWriter: "<name>.wav.part", renamed when it stops),
              so a long take never sits in memory.
  Recitation  Protected source ranges (recitation, quotations: broll.protected_spans) are kept clear: the command
              refuses a take that would play over one, unless ``over_recitation`` is true. Only the owner sets it,
              after the window's plain warning asks him (the command is owner-only: auto_plan.NOT_FOR_MODELS).
  Command     audio.place_recorded_voice (Editor.place_recorded_voice).
"""

from __future__ import annotations

import os
from pathlib import Path
import time
import wave

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QVBoxLayout)

import ui_icons
import ui_kit

TITLE = "Record Voice-over"
TRACK_NAME = "Voice-over"      # The same track name as Generate Voice-over (voice_generate.TRACK_NAME).
FOLDER_NAME = "Cutroom Voice"  # Beside the project file, as Generate Voice-over keeps its voices.
FILE_PREFIX = "Voice-over take"
RATE = 48000                   # Asked of the microphone first; another rate it prefers is kept as it is.
CHANNELS = 1
COUNT_IN = 3                   # Seconds counted before recording starts (3, 2, 1).
MIN_SECONDS = 0.3              # A shorter take is a slip of the hand.
MAX_SECONDS = 30 * 60          # Recording stops by itself after 30 minutes.
LOUD_DB = -1.0                 # A peak above this shows the "too loud" warning.
ASK_SECONDS = 10.0             # Cancel asks before it throws away a take this long or longer.

NO_MICROPHONE = "No microphone found. Plug one in and try again."
INTRO = ("Speak into your microphone. Cutroom counts 3, 2, 1, then records. Press Stop when you finish. The take "
         "goes on a Voice-over track at the playhead (one undo). Nothing leaves this PC.")
TOO_LOUD = "Too loud: move back from the microphone or speak more softly."


# ----------------------------------------------------------------------------- files
def take_folder(project_path=None, data_dir=None) -> Path:
    """Where takes are kept: "<project folder>/Cutroom Voice", or "<data folder>/voice" for a project not saved."""
    if project_path:
        return Path(project_path).parent / FOLDER_NAME
    if data_dir:
        return Path(data_dir) / "voice"
    raise ValueError("Save the project first, so the take has a folder.")


def take_path(folder, when: float | None = None) -> Path:
    """A new take's file: "Voice-over take 2026-11-14 10-32-05.wav", with " (2)", " (3)"... when that name is used."""
    folder = Path(folder)
    stamp = time.strftime("%Y-%m-%d %H-%M-%S", time.localtime(time.time() if when is None else when))
    path = folder / f"{FILE_PREFIX} {stamp}.wav"
    number = 1
    while path.exists() or path.with_name(path.name + ".part").exists():
        number += 1
        path = folder / f"{FILE_PREFIX} {stamp} ({number}).wav"
    return path


def to_int16(data: bytes, sample_format: str) -> bytes:
    """PCM in ``sample_format`` ("int16", "int32", "float", "uint8"; little-endian, interleaved) as 16-bit PCM."""
    import numpy
    if sample_format == "int16":
        return bytes(data[:len(data) - len(data) % 2])
    if sample_format == "int32":
        samples = numpy.frombuffer(data[:len(data) - len(data) % 4], dtype="<i4")
        return (samples >> 16).astype("<i2").tobytes()
    if sample_format == "float":
        samples = numpy.frombuffer(data[:len(data) - len(data) % 4], dtype="<f4")
        return (numpy.clip(samples, -1.0, 1.0) * 32767.0).round().astype("<i2").tobytes()
    if sample_format == "uint8":
        samples = numpy.frombuffer(data, dtype="u1").astype("<i2")
        return ((samples - 128) << 8).astype("<i2").tobytes()
    raise ValueError(f"Unknown sample format: {sample_format}")


class TakeWriter:
    """A 16-bit WAV written while it is recorded: into "<name>.wav.part", renamed to "<name>.wav" by finish();
    discard() removes it."""

    def __init__(self, path, rate: int, channels: int):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.partial = self.path.with_name(self.path.name + ".part")
        self.rate, self.channels = int(rate), int(channels)
        self.frames = 0
        self._handle = wave.open(str(self.partial), "wb")
        self._handle.setnchannels(self.channels)
        self._handle.setsampwidth(2)
        self._handle.setframerate(self.rate)

    @property
    def seconds(self) -> float:
        return self.frames / max(1, self.rate)

    def write(self, pcm: bytes) -> None:
        if self._handle is None:
            return
        size = 2 * self.channels
        pcm = pcm[:len(pcm) - len(pcm) % size]
        self._handle.writeframes(pcm)
        self.frames += len(pcm) // size

    def finish(self) -> Path:
        self._close()
        os.replace(self.partial, self.path)
        return self.path

    def discard(self) -> None:
        self._close()
        for path in (self.partial, self.path):
            try:
                path.unlink()
            except FileNotFoundError:
                pass

    def _close(self) -> None:
        if self._handle is not None:
            self._handle.close()
            self._handle = None


def take_length_ms(path) -> int:
    """The length of a recorded WAV; ValueError in plain words for a missing or unreadable file."""
    try:
        with wave.open(str(path), "rb") as handle:
            frames, rate = handle.getnframes(), handle.getframerate()
    except (OSError, EOFError, wave.Error) as error:
        raise ValueError(f"The recorded take could not be read ({Path(str(path)).name}): {error}") from None
    length = int(round(frames * 1000 / max(1, rate)))
    if length <= 0:
        raise ValueError("The recorded take is empty: record it again.")
    return length


# ----------------------------------------------------------------------------- recitation
def _clock(ms: int) -> str:
    seconds = max(0, int(ms)) // 1000
    return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}" if seconds >= 3600 else \
        f"{seconds // 60}:{seconds % 60:02d}"


def recitation_overlap(project, start_ms: int, end_ms: int) -> list[list[int]]:
    """The protected stretches of the timeline (recitation, quotations) that [start_ms, end_ms) would play over."""
    from broll import protected_spans
    return [[low, high] for low, high in protected_spans(project) if low < end_ms and start_ms < high]


def recitation_warning(spans) -> str:
    """One plain sentence naming where the take would play over recitation."""
    places = ", ".join(f"{_clock(low)} - {_clock(high)}" for low, high in spans[:3])
    return (f"This voice-over would play over protected recitation at {places}. Recitation is kept clear of other "
            "sound.")


# ----------------------------------------------------------------------------- the command
def place_recorded_voice(self, path: str, start_ms: int = 0, over_recitation: bool = False) -> dict:
    """audio.place_recorded_voice: ONE undo that adds a recorded take (a WAV) to the Media Bin and places it on a
    free "Voice-over" audio track at ``start_ms`` (a new track when none is free). A take that would play over a
    protected range (recitation) is refused unless ``over_recitation`` is true (the owner's own choice). Returns
    {"source_id", "clip_id", "track_id", "path", "seconds", "over_recitation"}."""
    from project import MAX_TIME_MS, Clip, Source, Track, new_id, normalized_path
    if not isinstance(start_ms, int) or isinstance(start_ms, bool) or not 0 <= start_ms <= MAX_TIME_MS:
        raise ValueError("start_ms must be a time on the timeline (0 or more, in milliseconds).")
    if not str(path or "").lower().endswith(".wav"):
        raise ValueError("A recorded take is a WAV file (Edit > Record Voice-over... makes one).")
    full = str(Path(path).resolve(strict=False))
    length = take_length_ms(full)
    end = start_ms + length
    covered = recitation_overlap(self.project, start_ms, end)
    if covered and not over_recitation:
        raise ValueError(recitation_warning(covered) + " Choose another place, or say that you place it there "
                                                       "yourself.")
    name = f"Voice-over (recorded) - {Path(full).stem}"

    def change(project) -> dict:
        source = next((item for item in project.sources
                       if item.path and normalized_path(item.path) == normalized_path(full)), None)
        if source is None:
            source = Source(new_id(), full, name, "Audio", length, False, True)
            source.sound_type = "dialogue"  # Speech: a background nasheed is lowered under it (nasheeds.py).
            project.sources.append(source)
        free = [track for track in project.tracks if track.kind == "Audio" and not track.locked
                and track.name.startswith(TRACK_NAME)
                and not any(clip.track_id == track.id and clip.start_ms < end and start_ms < clip.end_ms
                            for clip in project.clips)]
        if free:
            track = free[0]
        else:
            taken = {track.name for track in project.tracks}
            number, title = 1, TRACK_NAME
            while title in taken:
                number += 1
                title = f"{TRACK_NAME} {number}"
            track = Track(new_id(), title, "Audio")
            last_audio = max((index for index, item in enumerate(project.tracks) if item.kind == "Audio"),
                             default=len(project.tracks) - 1)
            project.tracks.insert(last_audio + 1, track)
        clip = Clip(new_id(), source.id, track.id, start_ms, 0, length)
        project.clips.append(clip)
        return {"source_id": source.id, "clip_id": clip.id, "track_id": track.id, "path": full,
                "seconds": round(length / 1000, 3), "over_recitation": bool(covered)}

    return self._change(change)


METHODS = {"place_recorded_voice": place_recorded_voice}


def attach(editor_class) -> None:
    """Give the Editor audio.place_recorded_voice."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


# ----------------------------------------------------------------------------- the microphone (the device seam)
def microphones() -> list[tuple[str, object]]:
    """[(name, QAudioDevice)] of the PC's microphones, the default first; [] when there is none (or no sound
    system)."""
    try:
        from PySide6.QtMultimedia import QMediaDevices
        default = QMediaDevices.defaultAudioInput()
        found = [device for device in QMediaDevices.audioInputs() if not device.isNull()]
    except Exception:  # noqa: BLE001 - no sound system at all: no microphone
        return []
    found.sort(key=lambda device: 0 if (not default.isNull() and device.id() == default.id()) else 1)
    return [(device.description() or "Microphone", device) for device in found]


class MicRecorder(QObject):
    """One microphone through QAudioSource. start(device) -> (rate, channels); ``chunk`` brings 16-bit PCM as it
    comes; stop() hands over the last piece and closes the microphone; ``failed`` a plain sentence."""

    chunk = Signal(bytes)
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._source = None
        self._io = None
        self._format = "int16"

    @property
    def recording(self) -> bool:
        return self._source is not None

    def start(self, device) -> tuple[int, int]:
        from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioSource
        if self._source is not None:
            raise RuntimeError("The microphone is already recording.")
        if device is None or device.isNull():
            raise RuntimeError(NO_MICROPHONE)
        audio_format = QAudioFormat()
        audio_format.setSampleRate(RATE)
        audio_format.setChannelCount(CHANNELS)
        audio_format.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not device.isFormatSupported(audio_format):
            audio_format = device.preferredFormat()
        names = {QAudioFormat.SampleFormat.Int16: "int16", QAudioFormat.SampleFormat.Int32: "int32",
                 QAudioFormat.SampleFormat.Float: "float", QAudioFormat.SampleFormat.UInt8: "uint8"}
        if audio_format.sampleFormat() not in names:
            raise RuntimeError("This microphone gives a sound format Cutroom cannot read.")
        self._format = names[audio_format.sampleFormat()]
        self._source = QAudioSource(device, audio_format, self)
        self._io = self._source.start()
        if self._io is None or self._source.error() != QAudio.Error.NoError:
            self._close()
            raise RuntimeError("The microphone could not be opened. Close other programs that use it and try again.")
        self._io.readyRead.connect(self._read)
        self._source.stateChanged.connect(self._state_changed)
        return audio_format.sampleRate(), audio_format.channelCount()

    def _state_changed(self, _state) -> None:
        from PySide6.QtMultimedia import QAudio
        quiet = (QAudio.Error.NoError, QAudio.Error.UnderrunError)
        if self._source is not None and self._source.error() not in quiet:
            self._close()
            self.failed.emit("The microphone stopped (was it unplugged?). The take was not kept; try again.")

    def _read(self) -> None:
        if self._io is None:
            return
        data = bytes(self._io.readAll())
        if data:
            self.chunk.emit(to_int16(data, self._format))

    def stop(self) -> None:
        if self._source is None:
            return
        self._read()
        self._close()

    def _close(self) -> None:
        if self._source is not None:
            self._source.stop()
            self._source.deleteLater()
        self._source = self._io = None


# ----------------------------------------------------------------------------- the dialog
class RecordVoiceDialog(QDialog):
    """The microphone, the count-in, Record / Stop / Record Again, the level meter. ``take`` is the finished WAV
    (None until a take is stopped); Place on Timeline accepts. ``recorder``: a MicRecorder or a stand-in (tests)."""

    def __init__(self, parent=None, *, folder, microphones_found=None, recorder=None, count_in: int = COUNT_IN):
        from audio_meter import LevelMeter
        super().__init__(parent)
        self.setWindowTitle(TITLE)
        self.folder = Path(folder)
        self.count_in = int(count_in)
        self.recorder = recorder if recorder is not None else MicRecorder(self)
        self.recorder.chunk.connect(self._on_chunk)
        self.recorder.failed.connect(self._on_failed)
        self.state = "idle"          # idle, counting, recording, done
        self.take: Path | None = None
        self._take_ms = 0
        self._writer: TakeWriter | None = None
        self._analyzer = None
        self._count = 0
        layout = QVBoxLayout(self)
        layout.setSpacing(ui_kit.SPACE[1])
        layout.addWidget(ui_kit.hint(INTRO))
        form = QFormLayout()
        self.microphone = QComboBox()
        for name, device in (microphones() if microphones_found is None else microphones_found):
            self.microphone.addItem(name, device)
        form.addRow("Microphone", self.microphone)
        self.meter = LevelMeter()
        self.meter.setToolTip("The level of your voice while recording (peak, dBFS). Keep it out of the red.")
        form.addRow("Level", self.meter)
        layout.addLayout(form)
        self.status = QLabel()
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        font = self.status.font()
        font.setPointSizeF(font.pointSizeF() * 1.6)
        font.setBold(True)
        self.status.setFont(font)
        layout.addWidget(self.status)
        self.warning = ui_kit.hint()
        self.warning.setVisible(False)
        layout.addWidget(self.warning)
        row = QHBoxLayout()
        self.record_button = QPushButton(ui_icons.icon("mic"), "Record")
        self.record_button.setToolTip("Count 3, 2, 1, then record from the microphone.")
        self.stop_button = QPushButton(ui_icons.icon("circle-stop"), "Stop")
        self.stop_button.setToolTip("Stop recording and keep the take.")
        self.again_button = QPushButton(ui_icons.icon("rotate-ccw"), "Record Again")
        self.again_button.setToolTip("Throw this take away and record a new one.")
        for button in (self.record_button, self.stop_button, self.again_button):
            row.addWidget(button)
        layout.addLayout(row)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.place_button = self.buttons.addButton("Place on Timeline", QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.record_button.clicked.connect(self.record)
        self.stop_button.clicked.connect(self.stop)
        self.again_button.clicked.connect(self.record_again)
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._limit = QTimer(self)
        self._limit.setSingleShot(True)
        self._limit.timeout.connect(self.stop)
        self._show()

    # --- states
    def _show(self, words: str = "") -> None:
        state = self.state
        has_microphone = self.microphone.count() > 0
        self.microphone.setEnabled(state in ("idle", "done"))
        self.record_button.setVisible(state != "done")
        self.record_button.setEnabled(state == "idle" and has_microphone)
        self.stop_button.setEnabled(state in ("counting", "recording"))
        self.again_button.setVisible(state == "done")
        self.place_button.setEnabled(state == "done" and self.take is not None)
        if words:
            self.status.setText(words)
        elif not has_microphone:
            self.status.setText(NO_MICROPHONE)
        elif state == "idle":
            self.status.setText("Ready")
        elif state == "done" and self.take is not None:
            self.status.setText(f"Take ready: {_clock(self._take_ms)}")

    def record(self) -> bool:
        """Start the count-in (or recording at once when count_in is 0). False when there is no microphone."""
        if self.state != "idle":
            return False
        if self.microphone.count() == 0:
            self._show(NO_MICROPHONE)
            return False
        self.warning.setVisible(False)
        self._count = self.count_in
        if self._count <= 0:
            return self._begin()
        self.state = "counting"
        self._show(str(self._count))
        self._timer.start()
        return True

    def _tick(self) -> None:
        self._count -= 1
        if self._count > 0:
            self._show(str(self._count))
            return
        self._timer.stop()
        self._begin()

    def _begin(self) -> bool:
        from audio_meter import LevelAnalyzer
        path = take_path(self.folder)
        try:
            rate, channels = self.recorder.start(self.microphone.currentData())
        except RuntimeError as error:
            self.state = "idle"
            self._show("Not recording")
            self._warn(str(error))
            return False
        self._writer = TakeWriter(path, rate, channels)
        self._analyzer = LevelAnalyzer(rate, channels, true_peak=False)
        self.state = "recording"
        self._show("Recording 0:00")
        self._limit.start(MAX_SECONDS * 1000)
        return True

    def _on_chunk(self, pcm: bytes) -> None:
        if self.state != "recording" or self._writer is None:
            return
        self._writer.write(pcm)
        blocks = self._analyzer.feed(pcm)
        if blocks:
            peaks = [max(-60.0, value) for value in blocks[-1].peak_db]
            self.meter.set_live(peaks[0], peaks[-1])
            if max(max(block.peak_db) for block in blocks) > LOUD_DB:
                self._warn(TOO_LOUD)
        self.status.setText(f"Recording {_clock(int(self._writer.seconds * 1000))}")

    def _on_failed(self, words: str) -> None:
        self._end(keep=False)
        self._warn(words)

    def stop(self) -> bool:
        """Stop the count-in (nothing recorded) or the recording (the take is kept when long enough)."""
        if self.state == "counting":
            self._timer.stop()
            self.state = "idle"
            self._show()
            return False
        if self.state != "recording":
            return False
        self.recorder.stop()
        writer = self._writer
        if writer is None or writer.seconds < MIN_SECONDS:
            self._end(keep=False)
            self._warn("The take was too short. Press Record and speak, then press Stop.")
            return False
        return self._end(keep=True)

    def _end(self, *, keep: bool) -> bool:
        self._timer.stop()
        self._limit.stop()
        if self.recorder.recording:
            self.recorder.stop()
        writer, self._writer = self._writer, None
        self.meter.clear()
        if writer is not None and keep:
            self.take = writer.finish()
            self._take_ms = int(round(writer.seconds * 1000))
            self.state = "done"
        else:
            if writer is not None:
                writer.discard()
            self.state = "idle"
        self._show()
        return keep and self.take is not None

    def record_again(self) -> bool:
        """Throw the take away and start a new one."""
        self._throw_take()
        self.state = "idle"
        return self.record()

    def _throw_take(self) -> None:
        if self.take is not None:
            try:
                self.take.unlink()
            except FileNotFoundError:
                pass
        self.take = None

    def _warn(self, words: str) -> None:
        self.warning.setText(words)
        self.warning.setVisible(True)

    def values(self) -> dict:
        return {"path": str(self.take) if self.take is not None else ""}

    def reject(self) -> None:
        """Cancel: recording stops and the take is thrown away (a long take is asked about first)."""
        if self.state == "done" and self.take is not None and self._take_ms >= ASK_SECONDS * 1000:
            answer = QMessageBox.question(
                self, TITLE, f"Throw away this {_clock(self._take_ms)} take? It is not placed on the timeline.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        if self.state in ("counting", "recording"):
            self._end(keep=False)
        self._throw_take()
        self.state = "idle"
        super().reject()

    def done(self, result: int) -> None:  # noqa: D401 - Qt's own name
        if result != QDialog.DialogCode.Accepted and self.state in ("counting", "recording"):
            self._end(keep=False)
        super().done(result)


# ----------------------------------------------------------------------------- the window's menu action
def run_from_window(window, *, dialog_factory=None) -> bool:
    """Edit > Record Voice-over...: no microphone -> a plain message; else the dialog records a take, and the take
    is placed at the playhead (audio.place_recorded_voice, one undo). Over recitation the owner is asked first.
    False when nothing was placed."""
    from PySide6.QtWidgets import QDialog as Dialog
    import command_layer
    found = microphones() if dialog_factory is None else None
    if dialog_factory is None and not found:
        window._error(TITLE, NO_MICROPHONE)
        return False
    pause = getattr(window, "pause_playback", None)
    if callable(pause):
        pause()  # The speakers would be heard in the take.
    folder = take_folder(getattr(window, "project_path", None), getattr(window, "data_dir", None))
    if dialog_factory is None:
        dialog = RecordVoiceDialog(window, folder=folder, microphones_found=found)
    else:
        dialog = dialog_factory(window, folder)
    if dialog.exec() != Dialog.DialogCode.Accepted or not dialog.values()["path"]:
        window.statusBar().showMessage("No voice-over was placed.")
        return False
    path = dialog.values()["path"]
    start = int(getattr(window, "_playhead_ms", 0))
    covered = recitation_overlap(window.editor.project, start, start + take_length_ms(path))
    if covered:
        answer = QMessageBox.question(
            window, TITLE, recitation_warning(covered) + " Place it there anyway?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            window.statusBar().showMessage(f"The voice-over was not placed. The take is kept in {folder}.")
            return False
    outcome = {}

    def run():
        outcome["result"] = command_layer.run(window.editor, "audio.place_recorded_voice",
                                              {"path": path, "start_ms": start, "over_recitation": bool(covered)})
    if not window._edit(run):
        return False
    window.statusBar().showMessage(f"Voice-over placed at the playhead: {outcome['result']['seconds']:.1f} s on "
                                   "a Voice-over track (one undo).")
    return True


__all__ = ["ASK_SECONDS", "COUNT_IN", "MicRecorder", "NO_MICROPHONE", "RecordVoiceDialog", "TakeWriter", "TITLE",
           "TOO_LOUD", "attach", "microphones", "place_recorded_voice", "recitation_overlap", "recitation_warning",
           "run_from_window", "take_folder", "take_length_ms", "take_path", "to_int16"]
