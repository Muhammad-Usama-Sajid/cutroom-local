"""Remove Background Music (a vocal separator, on this PC): the voice of a clip is kept and the music under it is
removed, rendered to a new WAV next to the media (render-and-replace, like Enhance Speech; the owner's decision 60,
R38; docs/research/vocal-separator.md).

The model is UVR-MDX-NET-Voc_FT, trained by the Ultimate Vocal Remover team (MIT with credit to UVR and its
developers: CREDIT is shown in the dialog and recorded in DEPENDENCIES.md), in the ONNX file sherpa-onnx mirrors. It
runs on the ONNX Runtime Cutroom already ships; the framing around it is written here in NumPy from the numbers in
the model's own metadata (44.1 kHz stereo, a centred STFT of 6 144 points every 1 024 samples with the periodic Hann
window, the lowest 3 072 bins, 256 frames a chunk, the real and imaginary parts of each side as the 4 inputs):

- the sound goes through in chunks of hop x 255 samples; each chunk has half a window of the sound before and after
  it, and only its middle is kept, so the chunks join without a seam (the tests check that the framing gives the
  input back);
- memory-safe for an hour-long Bayan: FFmpeg decodes the clip's source range through a pipe at 44.1 kHz stereo and
  the WAV is written chunk by chunk. Progress and cancel between chunks;
- timing never changes: the WAV holds exactly as many samples as the clip's source range (duration x 44 100);
- protected recitation is never changed: inside a protected source range (recitation, quotations) the original
  sound is written as it was decoded, and the voice-only sound fades to it over FADE_MS outside the range. A clip
  that is protected from start to end is refused.

The model is downloaded only when the owner presses Download (download_model(..., agreed=True)) into
<data>/models/vocal_separator; its size and SHA-256 are checked after the download and every time it is loaded.

The Editor command audio.remove_music (remove_clip_music, attached to project.Editor) switches the clip's sound to
the new WAV in one undo: an audio clip plays the WAV from 0; a video clip's own sound goes off and a new audio clip
plays the WAV under it. The original media stays in the bin.

"Automatic": suggestions(project) lists the talk clips of an Islamic video whose recording has steady music-like
sound beside the speech (the speech map's MUSIC frames, music_under_speech); the dialog's "Find the clips with
music" ticks them, and complete_edit_step(project) gives Complete Edit / Clean with Rules the same list as one ticked
step. Menu: Editing Tools > Remove Background Music... (open_dialog).
"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import subprocess
import threading
import uuid
import wave

from checksums import file_sha256
import media_engine as engine
import proc_guard

MODEL_ROOT = ("models", "vocal_separator")
# The file at the sherpa-onnx release (downloaded and checked 14 November 2026; the hash is published twice there).
MODEL = {
    "title": "UVR-MDX-NET-Voc_FT (Ultimate Vocal Remover team)",
    "file": "UVR-MDX-NET-Voc_FT.onnx",
    "url": "https://github.com/k2-fsa/sherpa-onnx/releases/download/source-separation-models/UVR-MDX-NET-Voc_FT.onnx",
    "source": "github.com/k2-fsa/sherpa-onnx release source-separation-models (the ONNX mirror of the UVR model)",
    "licence": "MIT, with credit to UVR and its developers",
    "size": 66762795,
    "sha256": "e411182ce2c53541fefdcc99a8f46f2fe03978eb22038b9497c1d9d95a00fad4",
    "rate": 44100, "n_fft": 6144, "hop": 1024, "dim_f": 3072, "dim_t": 256, "dim_c": 4,
}
# The model's metadata must say the same (checked when it is loaded): metadata key -> MODEL key.
META_KEYS = {"sample_rate": "rate", "n_fft": "n_fft", "hop_length": "hop", "dim_f": "dim_f", "dim_t": "dim_t",
             "dim_c": "dim_c"}
CREDIT = ("Music removal model by Ultimate Vocal Remover (UVR): UVR-MDX-NET-Voc_FT, MIT licence, credit to UVR and "
          "its developers.")
FADE_MS = 30                # The voice-only sound fades to the original over this much outside a protected range.
MUSIC_MIN_MS = 4000         # music_under_speech: at least this much steady music-like sound in the clip ...
MUSIC_SHARE = 0.25          # ... and at least this share of the clip's sound that is not speech.
THREADS = 4                 # ONNX Runtime threads (one chunk is a large network run: more threads help).
EXPLANATION = ("Removes the background music under the voice with an AI model that runs on this PC (nothing is sent "
               "anywhere). It makes a new sound file next to the media; the original stays, and one undo switches "
               "back. The timing does not change. Quran recitation (a protected range) is kept exactly as "
               "recorded.")
ALL_RECITATION = ("This clip is protected Quran recitation from start to end. Its sound is kept as recorded, so "
                  "Remove Background Music does not change it.")
NO_RUNTIME = "Remove Background Music needs ONNX Runtime (pip install -r requirements-optional.txt)."
NO_DATA = "Cutroom's data folder is not known here, so the music removal model cannot be found."
NOT_READY = "Download the music removal model first (Remove Background Music > Download)."
NO_CLIPS = "There is no clip with a voice on the timeline."
NONE_TICKED = "Tick at least one clip."
CHANGED = "{name} changed while its music was being removed, so it was left as it is (the file {file} was kept)."
STEP_TITLE = "Remove the background music under the speech"


class SeparatorError(RuntimeError):
    """Readable; safe to show."""


def _np():
    import numpy
    return numpy


# ----- the model file ----------------------------------------------------------------------------------------------
def model_path(data_dir) -> Path:
    return Path(data_dir).joinpath(*MODEL_ROOT) / MODEL["file"]


def model_status(data_dir) -> str:
    """"ready" (on this PC with its recorded size and SHA-256), "missing" or "mismatch" (never used)."""
    path = model_path(data_dir)
    if not path.is_file():
        return "missing"
    if path.stat().st_size != MODEL["size"] or file_sha256(path) != MODEL["sha256"]:
        return "mismatch"
    return "ready"


def check_model(path) -> Path:
    """``path`` when it is the model exactly (size and SHA-256); SeparatorError in plain words otherwise."""
    path = Path(path)
    if not path.is_file():
        raise SeparatorError(f"The music removal model is not on this PC yet ({MODEL['size'] / 1e6:.1f} MB). Press "
                             "Download in Remove Background Music.")
    if path.stat().st_size != MODEL["size"] or file_sha256(path) != MODEL["sha256"]:
        raise SeparatorError("The music removal model on this PC does not match its recorded checksum, so it is not "
                             "used. Download it again.")
    return path


def agreement_text() -> str:
    return (f"Remove Background Music uses {MODEL['title']}: a {MODEL['size'] / 1e6:.1f} MB download from "
            f"{MODEL['source']}, licence {MODEL['licence']}. It is checked against its SHA-256 and runs on this PC "
            "only; nothing is sent anywhere. Download it now?")


def download_model(data_dir, *, agreed: bool = False, fetch=None, progress=None, cancel_event=None) -> Path:
    """Fetch the model into <data>/models/vocal_separator - only with the owner's agreement (``agreed``: he pressed
    Download). ``fetch(url, target, size, sha256, progress=, cancel_event=)`` is ai_local.download (resuming,
    checked) when not given; the file is checked here again and removed when wrong."""
    if agreed is not True:
        raise SeparatorError(agreement_text())
    target = model_path(data_dir)
    if model_status(data_dir) == "ready":
        return target
    if fetch is None:
        from ai_local import download as fetch
    target.parent.mkdir(parents=True, exist_ok=True)
    fetch(MODEL["url"], target, MODEL["size"], MODEL["sha256"], progress=progress, cancel_event=cancel_event)
    try:
        return check_model(target)
    except SeparatorError:
        target.unlink(missing_ok=True)
        raise SeparatorError("The downloaded music removal model did not match its recorded checksum, so it was "
                             "removed. Try again.") from None


def available() -> bool:
    try:
        import onnx_runtime
        return onnx_runtime.available()
    except Exception:  # noqa: BLE001 - any import problem means "not available"
        return False


_SESSIONS: dict = {}
_SESSIONS_LOCK = threading.Lock()


def load_runner(data_dir, threads: int = THREADS):
    """``run(batch) -> batch``: the model on this PC, its file checked (size and SHA-256) and its metadata compared
    with MODEL before it is used. One ONNX Runtime session per file and process."""
    if not available():
        raise SeparatorError(NO_RUNTIME)
    path = check_model(model_path(data_dir))
    import onnx_runtime
    with _SESSIONS_LOCK:
        session = _SESSIONS.get(str(path))
        if session is None:
            try:
                session = onnx_runtime.session(path, threads=threads)
            except RuntimeError as error:
                raise SeparatorError(str(error)) from error
            meta = session.get_modelmeta().custom_metadata_map
            wrong = [key for key, ours in META_KEYS.items() if str(meta.get(key, "")) != str(MODEL[ours])]
            if wrong:
                raise SeparatorError(f"The music removal model's settings are not the expected ones ({', '.join(wrong)}"
                                     "), so it is not used.")
            _SESSIONS[str(path)] = session
    name = session.get_inputs()[0].name
    np = _np()

    def run(batch):
        return session.run(None, {name: np.asarray(batch, dtype=np.float32)})[0]
    return run


# ----- the framing around the model ----------------------------------------------------------------------------------
def chunk_sizes(spec: dict = MODEL) -> tuple[int, int, int]:
    """(chunk, trim, step): the samples one model run hears, the half window kept off each side, the samples kept."""
    chunk = spec["hop"] * (spec["dim_t"] - 1)
    trim = spec["n_fft"] // 2
    return chunk, trim, chunk - 2 * trim


def window(spec: dict = MODEL):
    """The periodic Hann window, n_fft long (float64)."""
    np = _np()
    size = spec["n_fft"]
    return 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(size) / size)


def to_spectrum(piece, spec: dict = MODEL):
    """A (2, chunk) stereo piece as the model's input (1, 4, dim_f, dim_t): a centred STFT with reflect padding;
    the inputs are the left side's real and imaginary parts, then the right side's."""
    np = _np()
    size, hop, bins = spec["n_fft"], spec["hop"], spec["dim_f"]
    half = size // 2
    padded = np.pad(np.asarray(piece, dtype=np.float64), ((0, 0), (half, half)), mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(padded, size, axis=1)[:, ::hop][:, :spec["dim_t"]]
    spectra = np.fft.rfft(frames * window(spec), axis=2)[:, :, :bins].transpose(0, 2, 1)  # (2, bins, frames)
    out = np.empty((1, 4, bins, spectra.shape[2]), dtype=np.float32)
    out[0, 0], out[0, 1] = spectra[0].real, spectra[0].imag
    out[0, 2], out[0, 3] = spectra[1].real, spectra[1].imag
    return out


def from_spectrum(batch, length: int, spec: dict = MODEL):
    """The model's output (1, 4, dim_f, dim_t) back to a (2, length) stereo piece: the missing top bin is zero, the
    frames are overlap-added and divided by the window's square (the inverse of to_spectrum)."""
    np = _np()
    size, hop, bins = spec["n_fft"], spec["hop"], spec["dim_f"]
    half = size // 2
    data = np.asarray(batch, dtype=np.float64)[0]
    count = data.shape[2]
    full = np.zeros((2, size // 2 + 1, count), dtype=np.complex128)
    full[:, :bins] = data[0::2] + 1j * data[1::2]
    shape = window(spec)
    frames = np.fft.irfft(full.transpose(0, 2, 1), n=size, axis=2) * shape   # (2, frames, size)
    total = size + hop * (count - 1)
    out, weight = np.zeros((2, total)), np.zeros(total)
    square = shape ** 2
    for index in range(count):
        out[:, index * hop:index * hop + size] += frames[:, index]
        weight[index * hop:index * hop + size] += square
    out /= np.maximum(weight, 1e-8)
    return out[:, half:half + length]


def voice_weight(start: int, count: int, keep, fade: int):
    """The share of the voice-only sound for samples start..start+count: 0 inside each kept (protected) range
    [first, last), rising to 1 over ``fade`` samples outside it; 1 elsewhere."""
    np = _np()
    positions = np.arange(start, start + count)
    weight = np.ones(count)
    for first, last in keep or ():
        distance = np.maximum(first - positions, positions - (last - 1))  # > 0 outside the range, <= 0 inside.
        share = np.clip(distance / fade, 0.0, 1.0) if fade > 0 else (distance > 0).astype(float)
        weight = np.minimum(weight, share)
    return weight


def separate_stream(read, write, total: int, run, *, keep=(), fade: int = 0, spec: dict = MODEL, cancel_event=None,
                    progress=None) -> int:
    """The voice of ``total`` stereo samples: ``read(n)`` gives up to n more samples as a (m, 2) float array (empty
    at the end; missing samples count as silence); ``write(block)`` takes the result in order as (m, 2) floats.
    ``run(batch)`` is the model (load_runner). ``keep``: [(first, last)] sample ranges written as the original (a
    protected recitation), the voice fading to it over ``fade`` samples. Returns the samples written: ``total``."""
    np = _np()
    chunk, trim, step = chunk_sizes(spec)
    buffer = np.zeros((trim, 2))           # Half a window of silence before the first sample.
    ended, written = False, 0
    while written < total:
        engine._check_cancel(cancel_event)
        while len(buffer) < chunk and not ended:
            data = read(chunk - len(buffer))
            data = np.zeros((0, 2)) if data is None else np.asarray(data, dtype=np.float64).reshape(-1, 2)
            if not len(data):
                ended = True
                break
            buffer = np.concatenate([buffer, data])
        if len(buffer) < chunk:
            buffer = np.concatenate([buffer, np.zeros((chunk - len(buffer), 2))])
        count = min(step, total - written)
        original = buffer[trim:trim + count]
        weight = voice_weight(written, count, keep, fade)
        if weight.any():
            voice = from_spectrum(run(to_spectrum(buffer[:chunk].T, spec)), chunk, spec)[:, trim:trim + count].T
            block = voice * weight[:, None] + original * (1.0 - weight[:, None])
        else:                              # All protected: no model run, the original as it is.
            block = original.copy()
        write(block)
        written += count
        buffer = buffer[step:]
        if progress is not None:
            progress(min(99, round(100 * written / max(1, total))))
    return written


def separate_samples(samples, run, *, keep=(), fade: int = 0, spec: dict = MODEL, cancel_event=None, progress=None):
    """A whole (n, 2) float array through separate_stream: the voice, the same shape back."""
    np = _np()
    data = np.asarray(samples, dtype=np.float64).reshape(-1, 2)
    position, pieces = [0], []

    def read(count):
        piece = data[position[0]:position[0] + count]
        position[0] += len(piece)
        return piece
    separate_stream(read, pieces.append, len(data), run, keep=keep, fade=fade, spec=spec, cancel_event=cancel_event,
                    progress=progress)
    return np.concatenate(pieces) if pieces else np.zeros((0, 2))


# ----- a clip --------------------------------------------------------------------------------------------------------
def protected_ranges(source, clip) -> list[tuple[int, int]]:
    """The clip's protected source ranges, merged, in the clip's own ms (0 = its In point), clipped to the clip."""
    found = sorted((max(int(start), clip.in_ms) - clip.in_ms, min(int(end), clip.out_ms) - clip.in_ms)
                   for start, end in (getattr(source, "protected_ranges", None) or ())
                   if int(start) < clip.out_ms and int(end) > clip.in_ms)
    merged: list[list[int]] = []
    for start, end in found:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def all_protected(source, clip) -> bool:
    ranges = protected_ranges(source, clip)
    return len(ranges) == 1 and ranges[0][0] <= 0 and ranges[0][1] >= clip.out_ms - clip.in_ms


def check_clip(project, clip) -> None:
    source = project.source(clip.source_id)
    if (clip.is_group or not source.has_audio or source.media_type not in ("Video", "Audio")
            or getattr(source, "is_composition", False)):
        raise ValueError("Select a video or sound clip with a voice in it to remove its background music.")
    if not clip.sound:
        raise ValueError("This clip's sound is separated: select its sound clip on the audio track.")
    if all_protected(source, clip):
        raise ValueError(ALL_RECITATION)


def talk_clips(project) -> list:
    """The timeline's clips whose sound may be separated: video or sound clips with sound (not music, effects or
    ambience), not protected from start to end."""
    found = []
    for clip in project.clips:
        try:
            source = project.source(clip.source_id)
            check_clip(project, clip)
        except (KeyError, ValueError):
            continue
        if getattr(source, "sound_type", "") in ("", "dialogue"):
            found.append(clip)
    return sorted(found, key=lambda clip: (clip.start_ms, clip.id))


def _channels(path) -> int:
    """1 for a mono recording, else 2."""
    try:
        _ffmpeg, ffprobe = engine.discover_tools()
        result = proc_guard.run([ffprobe, "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=channels",
                                 "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=60,
                                **engine._process_options())
        return 1 if result.stdout.strip().split(",")[0] == "1" else 2
    except (OSError, ValueError, subprocess.SubprocessError, engine.MediaError):
        return 2


def _writable_folder(folder: Path) -> bool:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / f".cutroom-write-{uuid.uuid4().hex}"
        probe.write_bytes(b"")
        probe.unlink()
        return True
    except OSError:
        return False


def remove_music_media(project, clip_id: str, data_dir=None, folder=None, *, fallback_folder=None, run=None,
                       cancel_event=None, progress=None) -> Path:
    """Render the voice of a clip's source range to a new WAV (44.1 kHz, 16-bit, mono or stereo as the media) in
    ``folder`` - by default next to the media, else ``fallback_folder`` when that folder cannot be written. Exactly
    duration x 44 100 samples; protected ranges as decoded. ``run``: the model (tests); by default the model from
    ``data_dir``, checked first. Blocking (run in a worker); a cancel removes the part written and raises
    RenderCancelled."""
    np = _np()
    clip = project.clip(clip_id)
    check_clip(project, clip)
    source = project.source(clip.source_id)
    if not source.path or not Path(source.path).is_file():
        raise ValueError(f"The media file of {source.name} is missing. Relink it first.")
    if run is None:
        if data_dir is None:
            raise ValueError(NO_DATA)
        try:
            run = load_runner(data_dir)
        except SeparatorError as error:
            raise ValueError(str(error)) from error
    rate = MODEL["rate"]
    span_ms = max(1, clip.out_ms - clip.in_ms)
    total = span_ms * rate // 1000
    keep = [(start * rate // 1000, end * rate // 1000) for start, end in protected_ranges(source, clip)]
    target = Path(folder) if folder else Path(source.path).parent
    if not _writable_folder(target):
        if fallback_folder is None or not _writable_folder(Path(fallback_folder)):
            raise ValueError(f"Cutroom cannot write next to the media ({target}). Copy it to a folder you can "
                             "write to.")
        target = Path(fallback_folder)
    stem = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in Path(source.path).stem)[:60] or "sound"
    final = target / f"{stem} voice only {uuid.uuid4().hex[:8]}.wav"
    part = target / f".{final.name}.part"
    channels = _channels(source.path)
    ffmpeg, _ffprobe = engine.discover_tools()
    command = [ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-ss", engine._seconds(clip.in_ms),
               "-t", f"{span_ms / 1000 + 1:.3f}", "-i", str(source.path), "-map", "0:a:0", "-vn",
               "-af", f"aresample={rate},apad=whole_len={total},atrim=end_sample={total},asetpts=N/SR/TB",
               "-ac", str(channels), "-ar", str(rate), "-f", "f32le", "-"]
    process = proc_guard.popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               **engine._process_options())
    carry = [b""]
    frame = channels * 4

    def read(count):
        wanted = count * frame
        data = carry[0]
        while len(data) < wanted:
            piece = process.stdout.read(min(wanted - len(data), 1 << 20))
            if not piece:
                break
            data += piece
        usable = len(data) // frame * frame
        carry[0] = data[usable:]
        samples = np.frombuffer(data[:usable], dtype="<f4").reshape(-1, channels)
        return np.repeat(samples, 2, axis=1) if channels == 1 else samples  # The model hears stereo.

    try:
        with wave.open(str(part), "wb") as handle:
            handle.setnchannels(channels)
            handle.setsampwidth(2)
            handle.setframerate(rate)

            def write(block):
                block = np.asarray(block)
                if channels == 1:
                    block = block.mean(axis=1, keepdims=True)
                handle.writeframes(np.clip(np.round(block * 32767.0), -32768, 32767).astype("<i2").tobytes())
            separate_stream(read, write, total, run, keep=keep, fade=FADE_MS * rate // 1000,
                            cancel_event=cancel_event, progress=progress)
        engine._check_cancel(cancel_event)
        part.replace(final)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=30)
        if process.stdout:
            process.stdout.close()
    if progress is not None:
        progress(100)
    return final


# ----- music under the speech (the "automatic" part) ----------------------------------------------------------------
def music_under_speech(speech_map, in_ms: int = 0, duration_ms=None) -> dict:
    """{"found", "music_ms", "speech_ms"} for a range of a recording's speech map (speech_map.SpeechMap): found when
    a voice is there and at least MUSIC_MIN_MS of steady music-like sound, MUSIC_SHARE of the sound that is not
    speech. A hint, never proof: the owner sees the clips ticked and may untick them."""
    import speech_map as maps
    first, last = speech_map._span(in_ms, duration_ms)
    part = speech_map.classes[first:last]
    frame = speech_map.frame_ms
    music, noise = int((part == maps.MUSIC).sum()) * frame, int((part == maps.NOISE).sum()) * frame
    speech = int((part == maps.SPEECH).sum()) * frame
    found = (speech_map.has_voice(in_ms, duration_ms) and music >= MUSIC_MIN_MS
             and music >= MUSIC_SHARE * (music + noise))
    return {"found": bool(found), "music_ms": music, "speech_ms": speech}


def suggestions(project, get_map=None, cancel_event=None) -> list[dict]:
    """The talk clips of an Islamic video (nasheeds.is_islamic) whose recording has music under the speech:
    [{"clip_id", "name", "music_ms"}]. Nothing for any other video (its music is the owner's choice) and nothing
    for a clip that is protected recitation from start to end. ``get_map(path, cancel_event)``: speech_map.get_map."""
    from nasheeds import is_islamic
    if not is_islamic(project):
        return []
    if get_map is None:
        from speech_map import get_map
    found = []
    for clip in talk_clips(project):
        engine._check_cancel(cancel_event)
        source = project.source(clip.source_id)
        if not source.path or not Path(source.path).is_file():
            continue
        try:
            speech_map = get_map(source.path, cancel_event)
        except (OSError, ValueError):
            speech_map = None
        if speech_map is None:
            continue
        verdict = music_under_speech(speech_map, clip.in_ms, clip.out_ms - clip.in_ms)
        if verdict["found"]:
            found.append({"clip_id": clip.id, "name": source.name, "music_ms": verdict["music_ms"]})
    return found


def complete_edit_step(project, get_map=None, cancel_event=None) -> dict | None:
    """Complete Edit's and Clean with Rules' step for an Islamic video: {"id": "audio.remove_music", "title",
    "ticked": True, "clips": suggestions} when music was found under the speech, else None."""
    clips = suggestions(project, get_map, cancel_event)
    if not clips:
        return None
    return {"id": "audio.remove_music", "title": f"{STEP_TITLE} ({len(clips)} clip{'s' if len(clips) > 1 else ''})",
            "ticked": True, "clips": clips}


# ----- the Editor command (attached to project.Editor) ----------------------------------------------------------------
def remove_clip_music(self, clip_id: str, new_source) -> str:
    """Switch a clip's sound to its voice-only WAV (remove_music_media), in one undo: an audio clip plays the WAV
    from 0 (same start, length, speed, level, fades, cleanup and volume keys); a video clip's own sound goes off and
    a new audio clip on a free audio track plays the WAV under it. The original media stays in the bin. A clip that
    is protected recitation from start to end is refused. Returns the id of the clip that now plays the sound."""
    from project import Clip, Track, new_id

    def change(project) -> str:
        clip = project.clip(clip_id)
        self._unlocked(project, clip.track_id, clip)
        check_clip(project, clip)
        if not getattr(new_source, "has_audio", False) or new_source.media_type != "Audio":
            raise ValueError("The voice-only media must be a sound file.")
        if new_source.duration_ms + 50 < clip.out_ms - clip.in_ms:
            raise ValueError("The voice-only sound is shorter than the clip.")
        source = deepcopy(new_source)
        if any(item.id == source.id for item in project.sources):
            source.id = new_id()
        project.sources.append(source)
        if project.track(clip.track_id).kind == "Audio":
            clip.source_id = source.id
            clip.in_ms = 0
            return clip.id
        target = next((track for track in project.tracks if track.kind == "Audio" and not track.locked
                       and not any(other.track_id == track.id and other.start_ms < clip.end_ms
                                   and other.end_ms > clip.start_ms for other in project.clips)), None)
        if target is None:
            target = Track(new_id(), f"A{1 + sum(track.kind == 'Audio' for track in project.tracks)}", "Audio")
            project.tracks.append(target)
        sound = Clip(new_id(), source.id, target.id, clip.start_ms, 0, clip.duration_ms,
                     audio_gain_db=clip.audio_gain_db, audio_fade_in_ms=clip.audio_fade_in_ms,
                     audio_fade_out_ms=clip.audio_fade_out_ms, speed=clip.speed,
                     audio_processing=deepcopy(clip.audio_processing), effect_offset_ms=clip.effect_offset_ms,
                     volume_keys=deepcopy(clip.volume_keys))
        clip.sound = False
        project.clips.append(sound)
        return sound.id
    return self._change(change)


METHODS = {"remove_clip_music": remove_clip_music}


def attach(editor_class) -> None:
    """Give the Editor the audio.remove_music command method (command_catalog.specs calls this and wraps it)."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


# ----- the window: Editing Tools > Remove Background Music... (Qt is imported only here) ------------------------------
_RUNNING: set = set()       # Jobs still running (kept alive until they finish).
_JOBS: dict = {}            # id(window) -> the window's running render job.


def _keep(job) -> None:
    _RUNNING.add(job)
    job.finished.connect(lambda: _RUNNING.discard(job))


def _fingerprint(project, clip_id: str):
    try:
        clip = project.clip(clip_id)
    except (KeyError, ValueError):
        return None
    return (clip.source_id, clip.track_id, clip.in_ms, clip.duration_ms, clip.start_ms, bool(clip.sound))


def _ready(data_dir) -> bool:
    return data_dir is not None and available() and model_status(data_dir) == "ready"


def make_dialog(project, clips, ticked=(), data_dir=None, parent=None, get_map=None):
    """Remove Background Music: the explanation and the model's credit, the clips with a tick each (``ticked``
    start ticked), "Find the clips with music" (suggestions, in the background), a Download button while the model
    is missing. Returns the QDialog with its widgets as attributes; ``dialog.ticked()`` the ticked clip ids."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QListWidget, QListWidgetItem, QPushButton,
                                   QVBoxLayout)
    from background_jobs import Job
    from timecode import format_tc
    from ui_kit import hint
    dialog = QDialog(parent)
    dialog.setWindowTitle("Remove Background Music")
    layout = QVBoxLayout(dialog)
    layout.addWidget(hint(EXPLANATION))
    credit = hint(CREDIT)
    credit.setAccessibleName("Model credit")
    layout.addWidget(credit)
    dialog.clip_list = QListWidget()
    dialog.clip_list.setAccessibleName("Clips to remove the music from")
    for clip in clips:
        source = project.source(clip.source_id)
        item = QListWidgetItem(f"{source.name} at {format_tc(clip.start_ms, project.fps)}")
        item.setData(Qt.ItemDataRole.UserRole, clip.id)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Checked if clip.id in set(ticked) else Qt.CheckState.Unchecked)
        dialog.clip_list.addItem(item)
    layout.addWidget(dialog.clip_list)
    dialog.find_button = QPushButton("Find the Clips with Music")
    dialog.find_button.setToolTip("Ticks the clips of an Islamic video whose recording has music under the speech.")
    layout.addWidget(dialog.find_button)
    dialog.status_label = hint("")
    dialog.status_label.setAccessibleName("Remove Background Music status")
    layout.addWidget(dialog.status_label)
    dialog.download_button = QPushButton(f"Download the model ({MODEL['size'] / 1e6:.1f} MB, {MODEL['licence']})")
    dialog.download_button.setAccessibleName("Download the music removal model")
    layout.addWidget(dialog.download_button)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    dialog.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
    dialog.ok_button.setText("Remove Music")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    dialog.jobs = []

    def items():
        return [dialog.clip_list.item(row) for row in range(dialog.clip_list.count())]

    dialog.ticked = lambda: [item.data(Qt.ItemDataRole.UserRole) for item in items()
                             if item.checkState() == Qt.CheckState.Checked]

    def refresh() -> None:
        here = _ready(data_dir)
        dialog.download_button.setVisible(not here and data_dir is not None and available())
        dialog.ok_button.setEnabled(here and bool(dialog.ticked()))
        if not available():
            dialog.status_label.setText(NO_RUNTIME)
        elif data_dir is None:
            dialog.status_label.setText(NO_DATA)
        elif not here:
            dialog.status_label.setText(agreement_text())
        elif not dialog.ticked():
            dialog.status_label.setText(NONE_TICKED)
        else:
            dialog.status_label.setText("")

    def found(result) -> None:
        wanted = {entry["clip_id"] for entry in result}
        for item in items():
            if item.data(Qt.ItemDataRole.UserRole) in wanted:
                item.setCheckState(Qt.CheckState.Checked)
        dialog.find_button.setEnabled(True)
        refresh()
        if not result:
            from nasheeds import is_islamic
            dialog.status_label.setText("No music was found under the speech." if is_islamic(project) else
                                        "Music is found only in an Islamic video (Sound panel > Islamic video). Tick "
                                        "the clips yourself.")
        else:
            dialog.status_label.setText(f"Music was found under the speech of {len(result)} clip(s); they are "
                                        "ticked.")

    def find() -> None:
        dialog.find_button.setEnabled(False)
        dialog.status_label.setText("Listening for music under the speech...")
        job = Job(lambda cancel, _progress: suggestions(project, get_map, cancel))
        job.succeeded.connect(found)
        job.failed.connect(lambda message: (dialog.status_label.setText(message), dialog.find_button.setEnabled(True)))
        dialog.jobs.append(job)
        _keep(job)
        job.start()

    def download() -> None:
        dialog.download_button.setEnabled(False)
        job = Job(lambda cancel, progress: download_model(data_dir, agreed=True, cancel_event=cancel,
                                                          progress=progress))
        job.progress.connect(lambda percent: dialog.status_label.setText(f"Downloading the model... {percent} %"))
        job.failed.connect(lambda message: dialog.status_label.setText(f"The download did not finish: {message}"))
        job.finished.connect(lambda: (dialog.download_button.setEnabled(True), refresh()))
        dialog.jobs.append(job)
        _keep(job)
        job.start()

    dialog.find_button.clicked.connect(lambda _checked=False: find())
    dialog.download_button.clicked.connect(lambda _checked=False: download())
    dialog.clip_list.itemChanged.connect(lambda _item: refresh())
    dialog.finished.connect(lambda _result: [job.cancel() for job in dialog.jobs])
    dialog.find = find
    refresh()
    return dialog


def running(window) -> bool:
    return id(window) in _JOBS


def open_dialog(window) -> None:
    """Editing Tools > Remove Background Music...: the timeline's talk clips (the selected ones ticked); while a
    render runs, the menu item offers to stop it."""
    from PySide6.QtWidgets import QDialog, QMessageBox
    bar = window.statusBar()
    if running(window):
        answer = QMessageBox.question(window, "Remove Background Music", "The music is being removed. Stop it?")
        if answer == QMessageBox.StandardButton.Yes:
            _JOBS[id(window)].cancel()
        return
    project = window.editor.project
    clips = talk_clips(project)
    if not clips:
        bar.showMessage(NO_CLIPS)
        return
    selected = set(window._selected_clip_ids())
    dialog = make_dialog(project, clips, [clip.id for clip in clips if clip.id in selected],
                         getattr(window, "data_dir", None), window)
    if dialog.exec() == QDialog.DialogCode.Accepted:
        start(window, dialog.ticked())
    dialog.deleteLater()


def start(window, clip_ids, *, folder=None, run=None, fallback_folder=None) -> bool:
    """Render the voice of each clip in turn in one job (progress in the status bar), then ask the window for the
    audio.remove_music commands as ONE undo step. A clip that changed meanwhile is left as it is. Returns whether
    the job started."""
    import tempfile
    from background_jobs import Job
    from project import clone_data

    def say(text: str) -> None:
        try:
            window.statusBar().showMessage(text)
        except RuntimeError:  # The window was closed while the job ran.
            pass
    data_dir = getattr(window, "data_dir", None)
    clip_ids = [str(ident) for ident in clip_ids or ()]
    if not clip_ids:
        say(NONE_TICKED)
        return False
    if running(window):
        say("The music is being removed already. Wait for it to finish.")
        return False
    if run is None and not _ready(data_dir):
        say(NO_RUNTIME if not available() else NO_DATA if data_dir is None else NOT_READY)
        return False
    snapshot = clone_data(window.editor.project)
    before = {ident: _fingerprint(snapshot, ident) for ident in clip_ids}
    fallback = fallback_folder or (Path(data_dir) / "voice only" if data_dir else
                                   Path(tempfile.gettempdir()) / "Cutroom voice only")

    def work(cancel, progress):
        done = []
        for index, ident in enumerate(clip_ids):
            share = (lambda value, index=index: progress(round((index * 100 + value) / len(clip_ids))))
            path = remove_music_media(snapshot, ident, data_dir, folder, fallback_folder=fallback, run=run,
                                      cancel_event=cancel, progress=share)
            done.append((ident, path, engine.probe_media(path)))
        return done

    def finished(result) -> None:
        commands, kept = [], []
        if getattr(window, "editor", None) is None:
            return
        for ident, path, source in result:
            if _fingerprint(window.editor.project, ident) != before[ident]:
                kept.append(CHANGED.format(name=snapshot.source(snapshot.clip(ident).source_id).name, file=path.name))
                continue
            commands.append(("audio.remove_music", {"clip_id": ident, "new_source": source}))
        if commands:
            window._run_panel_commands("Remove Background Music", commands)
        said = (f"The background music was removed from {len(commands)} clip(s). One undo switches back."
                if commands else "Nothing changed.")
        say(" ".join([said, *kept]))

    job = Job(work)
    _JOBS[id(window)] = job
    _keep(job)
    job.progress.connect(lambda percent: say(f"Removing the background music... {percent} % (Editing Tools > "
                                             "Remove Background Music... stops it)"))
    job.succeeded.connect(finished)
    job.failed.connect(lambda message: say(f"Could not remove the background music: {message}"))
    job.cancelled.connect(lambda: say("Remove Background Music was stopped. Nothing changed."))
    job.finished.connect(lambda: _JOBS.pop(id(window), None))
    say("Removing the background music...")
    job.start()
    return True


__all__ = ["ALL_RECITATION", "CREDIT", "FADE_MS", "MODEL", "MODEL_ROOT", "SeparatorError", "agreement_text",
           "all_protected", "attach", "check_clip", "check_model", "chunk_sizes", "complete_edit_step",
           "download_model", "from_spectrum", "load_runner", "make_dialog", "model_path", "model_status",
           "music_under_speech", "open_dialog", "protected_ranges", "remove_clip_music", "remove_music_media",
           "separate_samples", "separate_stream", "start", "suggestions", "talk_clips", "to_spectrum",
           "voice_weight"]
