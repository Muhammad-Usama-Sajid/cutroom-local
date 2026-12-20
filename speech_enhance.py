"""Enhance speech (AI, on this PC): a speech-enhancement model cleans a clip's voice, rendered to a new WAV next to
the media (render-and-replace; plan v2 Phase C "Enhance speech", C14; docs/research/speech-enhance.md).

The plan named DeepFilterNet; its last release is from 2023 (research 13 November 2026, reports 02 and 05). Cutroom
uses its successor DPDFNet (Ceva, arXiv 2512.16420; DeepFilterNet2 with dual-path RNNs) - the 48 kHz "hr" model,
Apache-2.0 for the code AND the weights (the Hugging Face card's licence field) - and, as the fast option, GTCRN
(MIT, 48 K parameters, 16 kHz). Both are streaming ONNX models: one STFT frame in, the cleaned frame and the model's
state out. They run on the ONNX Runtime Cutroom already ships (onnx_runtime.session); sherpa-onnx, which packages
the same files, is NOT needed: its STFT framing (kaldi-native-fbank: centred, reflect padding, the Vorbis or
square-root Hann window, overlap-add divided by the window's square) and DPDFNet's initial state (the ERB and spectrum
norms in the model's metadata) are rebuilt here in NumPy; tests check the framing gives the input back exactly.

- Memory-safe for an hour-long Bayan: FFmpeg decodes the clip's source range at the model's rate through a pipe; the
  frames go through the model as they arrive and the WAV is written as it goes. Progress and cancel between blocks.
- Timing never changes: DPDFNet answers 4 frames (40 ms) late; the output is shifted back by exactly that, and the
  WAV holds exactly as many samples as the clip's source range at the model's rate (duration_ms x rate / 1000).
- Strength (mix): the cleaned voice blended with the original (100 % = only the model's voice). Gentle keeps half
  the original: some room sound stays and nothing sounds robotic.
- The recitation rule: a clip holding a protected range (recitation, quotations) or the Recitation sound profile is
  refused unless the owner ticks the explicit choice (``recitation_choice``); Gentle is preselected there. The
  timing never changes, so a recitation is never cut or moved.
- The model is downloaded only when the owner presses the button (download_model(..., agreed=True)), from a pinned
  revision, and its size and SHA-256 are checked before use and again every time it is loaded.

The Editor command audio.enhance_speech (enhance_clip_sound, attached to project.Editor) switches the clip's sound
to the new WAV in one undo: an audio clip plays the WAV from 0; a video clip's own sound goes off and a new audio
clip on the "Enhanced voice" track plays the WAV under it (as Unlink does). The original media stays in the bin.
Owner-only for models (auto_plan.NOT_FOR_MODELS): its recitation_choice is the owner's own choice, never a model's.
Cutroom's own Complete Edit / Vidu uses it on talk (the owner's decision 83): find_speech / speech_steps below.
"""

from __future__ import annotations

from copy import deepcopy
import math
import os
from pathlib import Path
import subprocess
import threading
import time
import uuid

from checksums import file_sha256
import media_engine as engine
import proc_guard

MODEL_ROOT = ("models", "speech_enhance")
# Sizes and SHA-256 of the files at the pinned revisions (downloaded and checked 14 November 2026).
MODELS = {
    "dpdfnet2-48k": {
        "title": "DPDFNet-2 48 kHz (Ceva)",
        "short": "Studio (48 kHz)",
        "file": "dpdfnet2_48khz_hr.onnx",
        "url": ("https://huggingface.co/Ceva-IP/DPDFNet/resolve/dd6818d00f50c836fed43a6243ebe49116de5964/"
                "onnx/dpdfnet2_48khz_hr.onnx"),
        "source": "huggingface.co/Ceva-IP/DPDFNet, revision dd6818d0 (onnx/dpdfnet2_48khz_hr.onnx)",
        "licence": "Apache-2.0 (code and weights)",
        "size": 10493337,
        "sha256": "7f0575a5cec0ba4ffd8f8bd657e06d007e4ccdd955d76faab922b9d3291dc14b",
        "kind": "dpdfnet", "rate": 48000, "n_fft": 960, "hop": 480, "window": "vorbis", "delay_frames": 4,
        "pieces": True,   # Its state settles within LEAD_S (measured: -48 dB from the whole run), so pieces work.
    },
    "gtcrn-16k": {
        "title": "GTCRN 16 kHz (Rong et al.)",
        "short": "Fast (16 kHz)",
        "file": "gtcrn_simple.onnx",
        "url": ("https://github.com/k2-fsa/sherpa-onnx/releases/download/speech-enhancement-models/"
                "gtcrn_simple.onnx"),
        "source": ("github.com/k2-fsa/sherpa-onnx release speech-enhancement-models (gtcrn_simple.onnx, the "
                   "streaming export of github.com/Xiaobin-Rong/gtcrn)"),
        "licence": "MIT",
        "size": 535638,
        "sha256": "e77603ac0c23dac3227dd2d7135b3a585cbee2679048aecfa886657d3ae1b534",
        "kind": "gtcrn", "rate": 16000, "n_fft": 512, "hop": 256, "window": "hann_sqrt", "delay_frames": 0,
        "pieces": False,  # Its state never settles (-12 dB from the whole run after 3 s): one piece only.
    },
}
DEFAULT_MODEL = "dpdfnet2-48k"
# Strength: the share of the model's voice in the result (the rest is the original sound, lined up exactly).
STRENGTHS = {"gentle": 50, "normal": 85, "full": 100}
STRENGTH_LINES = {
    "gentle": "Gentle: half the original sound stays. For recitation and calm rooms.",
    "normal": "Normal: most of the noise goes; a little room sound stays.",
    "full": "Full: only the cleaned voice. For a loud fan, traffic or a crowd.",
}
DEFAULT_STRENGTH = "normal"
RECITATION_STRENGTH = "gentle"
BLOCK_S = 2.0               # Sound is read and cleaned in blocks this long (progress and cancel between them).
# A long clip is cut into pieces cleaned at once (one thread each; ONNX Runtime and NumPy's FFT release Python's
# lock). Each later piece first hears LEAD_S of the sound before it so the model's state settles, and the sound just
# after it so its last frames are the same as in one run.
LEAD_S = 3.0
MAX_WORKERS = 4
PIECE_MIN_S = 30            # No piece shorter than this.
WAV_HEADER = 44
EXPLANATION = ("Cleans the voice with a small AI model that runs on this PC (nothing is sent anywhere): fans, "
               "traffic, crowd noise and hiss go. It makes a new sound file next to the media; the original stays, "
               "and one undo switches back. The timing does not change.")
PANEL_LINE = "Cleans the voice with a small AI model on this PC. Makes a new sound file; the original stays. One undo."
RECITATION_REFUSED = ("This clip holds Quran recitation (a protected range or the Recitation profile). Its sound is "
                      "kept as recorded unless you choose otherwise: tick \"Enhance the recitation too (my choice)\".")
RECITATION_CHOICE = "Enhance the recitation too (my choice)"
NO_RUNTIME = "Enhance speech needs ONNX Runtime (pip install -r requirements-optional.txt)."
_SPEED: dict = {}  # Measured seconds of work per second of mono sound, per (model, pieces) (this process).
_SPEED_LOCK = threading.Lock()


class EnhanceError(RuntimeError):
    """Readable; safe to show."""


def _np():
    import numpy
    return numpy


# ----- the model files ---------------------------------------------------------------------------------------------
def model_dir(data_dir) -> Path:
    return Path(data_dir).joinpath(*MODEL_ROOT)


def model_path(data_dir, key: str = DEFAULT_MODEL) -> Path:
    return model_dir(data_dir) / MODELS[key]["file"]


def model_status(data_dir, key: str = DEFAULT_MODEL) -> str:
    """"ready" (on this PC with its recorded size and SHA-256), "missing" or "mismatch" (never used)."""
    if key not in MODELS:
        raise EnhanceError("Unknown speech model.")
    path = model_path(data_dir, key)
    if not path.is_file():
        return "missing"
    entry = MODELS[key]
    if path.stat().st_size != entry["size"] or file_sha256(path) != entry["sha256"]:
        return "mismatch"
    return "ready"


def check_model(path, key: str = DEFAULT_MODEL) -> Path:
    """``path`` when it is the model ``key`` exactly (size and SHA-256); EnhanceError in plain words otherwise."""
    path = Path(path)
    entry = MODELS[key]
    if not path.is_file():
        raise EnhanceError(f"The speech model is not on this PC yet ({entry['title']}, "
                           f"{entry['size'] / 1e6:.1f} MB). Press Download in Enhance Speech.")
    if path.stat().st_size != entry["size"] or file_sha256(path) != entry["sha256"]:
        raise EnhanceError("The speech model on this PC does not match its recorded checksum, so it is not used. "
                           "Download it again.")
    return path


def agreement_text(key: str = DEFAULT_MODEL) -> str:
    entry = MODELS[key]
    return (f"Enhance speech uses {entry['title']}: a {entry['size'] / 1e6:.1f} MB download from {entry['source']}, "
            f"licence {entry['licence']}. It is checked against its SHA-256 and runs on this PC only; nothing is "
            "sent anywhere. Download it now?")


def download_model(data_dir, key: str = DEFAULT_MODEL, *, agreed: bool = False, fetch=None, progress=None,
                   cancel_event=None) -> Path:
    """Fetch a model into <data>/models/speech_enhance - only with the owner's agreement (``agreed``: he pressed
    Download). ``fetch(url, target, size, sha256, progress=, cancel_event=)`` is ai_local.download (resuming,
    retrying, checked) when not given; the file is checked here again and removed when wrong."""
    if key not in MODELS:
        raise EnhanceError("Unknown speech model.")
    if agreed is not True:
        raise EnhanceError(agreement_text(key))
    entry = MODELS[key]
    target = model_path(data_dir, key)
    if model_status(data_dir, key) == "ready":
        return target
    if fetch is None:
        from ai_local import download as fetch
    target.parent.mkdir(parents=True, exist_ok=True)
    fetch(entry["url"], target, entry["size"], entry["sha256"], progress=progress, cancel_event=cancel_event)
    try:
        return check_model(target, key)
    except EnhanceError:
        target.unlink(missing_ok=True)
        raise EnhanceError("The downloaded speech model did not match its recorded checksum, so it was removed. "
                           "Try again.") from None


def available() -> bool:
    try:
        import onnx_runtime
        return onnx_runtime.available()
    except Exception:  # noqa: BLE001 - any import problem means "not available"
        return False


# ----- the runners: one STFT frame in, the cleaned frame out (the model's state kept between calls) ------------------
class _DpdfnetRunner:
    def __init__(self, session, state=None):
        np = _np()
        self.session = session
        if state is None:
            meta = session.get_modelmeta().custom_metadata_map
            size = int(meta["state_size"])
            erb = np.array([float(v) for v in meta["erb_norm_init"].split(",")], np.float32)
            spec = np.array([float(v) for v in meta["spec_norm_init"].split(",")], np.float32)
            state = np.zeros(size, np.float32)
            state[:len(erb)] = erb
            offset = int(meta.get("erb_norm_state_size", len(erb)))
            state[offset:offset + len(spec)] = spec
        self.state = state

    def __call__(self, frame):
        np = _np()
        x = np.stack([frame.real, frame.imag], axis=-1).astype(np.float32)[None, None]
        out, self.state = self.session.run(None, {"spec": x, "state_in": self.state})
        return out[0, 0, :, 0] + 1j * out[0, 0, :, 1]

    def copy(self):
        return _DpdfnetRunner(self.session, self.state.copy())


class _GtcrnRunner:
    SHAPES = {"conv_cache": (2, 1, 16, 16, 33), "tra_cache": (2, 3, 1, 1, 16), "inter_cache": (2, 1, 33, 16)}

    def __init__(self, session, caches=None):
        np = _np()
        self.session = session
        self.caches = caches or {name: np.zeros(shape, np.float32) for name, shape in self.SHAPES.items()}

    def __call__(self, frame):
        np = _np()
        x = np.stack([frame.real, frame.imag], axis=-1).astype(np.float32)[None, :, None, :]
        out, conv, tra, inter = self.session.run(None, {"mix": x, **self.caches})
        self.caches = {"conv_cache": conv, "tra_cache": tra, "inter_cache": inter}
        return out[0, :, 0, 0] + 1j * out[0, :, 0, 1]

    def copy(self):
        return _GtcrnRunner(self.session, {name: value.copy() for name, value in self.caches.items()})


_SESSIONS: dict = {}
_SESSIONS_LOCK = threading.Lock()


def load_runner(data_dir, key: str = DEFAULT_MODEL):
    """A runner for the model ``key`` on this PC, its file checked (size and SHA-256) before it is loaded. One ONNX
    Runtime session per file and process (each runner keeps its own state)."""
    if not available():
        raise EnhanceError(NO_RUNTIME)
    path = check_model(model_path(data_dir, key), key)
    import onnx_runtime
    with _SESSIONS_LOCK:
        session = _SESSIONS.get((str(path), key))
        if session is None:
            try:
                session = onnx_runtime.session(path, threads=1)  # One frame at a time: one thread is fastest.
            except RuntimeError as error:
                raise EnhanceError(str(error)) from error
            _SESSIONS[(str(path), key)] = session
    return _DpdfnetRunner(session) if MODELS[key]["kind"] == "dpdfnet" else _GtcrnRunner(session)


# ----- the streaming STFT around a runner ---------------------------------------------------------------------------
def window(spec: dict):
    """The analysis and synthesis window (float64, n_fft long)."""
    np = _np()
    size = spec["n_fft"]
    if spec["window"] == "vorbis":
        half = size / 2.0
        inner = np.sin(0.5 * np.pi * (np.arange(size) + 0.5) / half)
        return np.sin(0.5 * np.pi * inner * inner)
    if spec["window"] == "hann_sqrt":  # The periodic Hann window (torch.hann_window), square-rooted.
        return np.sqrt(0.5 - 0.5 * np.cos(2 * np.pi * np.arange(size) / size))
    raise ValueError(f"Unknown window: {spec['window']}")


class _Channel:
    """One channel through a runner: a centred STFT with reflect padding (as torch.stft and kaldi-native-fbank),
    the runner frame by frame, overlap-add divided by the window's square, and the model's delay taken back. Fed in
    blocks; gives back exactly as many samples as it was fed (finish())."""

    def __init__(self, spec: dict, runner):
        np = _np()
        self.n_fft, self.hop = spec["n_fft"], spec["hop"]
        if self.n_fft % self.hop:
            raise ValueError("The window must be a whole number of hops.")
        self.parts = self.n_fft // self.hop
        self.half = self.n_fft // 2
        self.delay = int(spec.get("delay_frames", 0)) * self.hop
        self.window = window(spec)
        self.square = self.window ** 2
        self.runner = runner
        self.pending = np.zeros(0)          # Input before the left padding could be made (fewer than half + 1).
        self.started = False
        self.buffer = np.zeros(0)           # The padded input from padded index buffer_start.
        self.buffer_start = 0
        self.next_frame = 0
        self.acc = np.zeros(0)              # Overlap-added output from padded index acc_start (with its weight).
        self.weight = np.zeros(0)
        self.acc_start = 0
        self.tail = np.zeros(0)             # The last half + 1 input samples (for the right padding).
        self.fed = 0                        # Samples fed (the signal itself).
        self.given = 0                      # Samples given back.

    def copy(self):
        twin = object.__new__(_Channel)
        twin.__dict__.update({key: (value.copy() if hasattr(value, "copy") and key != "runner" else value)
                              for key, value in self.__dict__.items()})
        twin.runner = self.runner.copy()
        return twin

    def _append(self, samples) -> None:
        np = _np()
        self.buffer = np.concatenate([self.buffer, samples])
        self.tail = np.concatenate([self.tail, samples])[-(self.half + 1):]

    def _frames(self):
        """Run every frame the buffer holds whole; the overlap-added result grows."""
        np = _np()
        offset = self.next_frame * self.hop - self.buffer_start
        count = (len(self.buffer) - offset - self.n_fft) // self.hop + 1 if len(self.buffer) - offset >= self.n_fft \
            else 0
        if count <= 0:
            return
        frames = np.lib.stride_tricks.sliding_window_view(self.buffer[offset:], self.n_fft)[::self.hop][:count]
        spectra = np.fft.rfft(frames * self.window, axis=1)
        cleaned = np.empty_like(spectra)
        for index in range(count):
            cleaned[index] = self.runner(spectra[index])
        pieces = (np.fft.irfft(cleaned, n=self.n_fft, axis=1) * self.window).reshape(count, self.parts, self.hop)
        added = np.zeros((count + self.parts - 1, self.hop))
        weights = np.zeros_like(added)
        square = self.square.reshape(self.parts, self.hop)
        for part in range(self.parts):
            added[part:part + count] += pieces[:, part]
            weights[part:part + count] += square[part]
        start = self.next_frame * self.hop - self.acc_start   # Where this batch's first frame lands in acc.
        need = start + added.size
        if need > len(self.acc):
            self.acc = np.concatenate([self.acc, np.zeros(need - len(self.acc))])
            self.weight = np.concatenate([self.weight, np.zeros(need - len(self.weight))])
        self.acc[start:need] += added.ravel()
        self.weight[start:need] += weights.ravel()
        self.next_frame += count
        drop = self.next_frame * self.hop - self.buffer_start
        self.buffer, self.buffer_start = self.buffer[drop:], self.buffer_start + drop

    def _give(self, until: int):
        """The finished output up to padded index ``until`` (exclusive), lined up with the input."""
        np = _np()
        first = self.half + self.delay + self.given          # The padded index of the next sample to give.
        until = min(until, self.half + self.delay + self.fed)
        if until <= first:
            return np.zeros(0)
        lo, hi = first - self.acc_start, until - self.acc_start
        out = self.acc[lo:hi] / np.maximum(self.weight[lo:hi], 1e-8)
        self.acc, self.weight, self.acc_start = self.acc[hi:], self.weight[hi:], until
        self.given += len(out)
        return out

    def feed(self, samples):
        """Clean ``samples`` (1-D); returns the output that is finished (it lags the input by up to a frame plus
        the model's delay)."""
        np = _np()
        samples = np.asarray(samples, dtype=np.float64)
        self.fed += len(samples)
        if not self.started:
            self.pending = np.concatenate([self.pending, samples])
            if len(self.pending) <= self.half:
                return np.zeros(0)
            left = self.pending[1:self.half + 1][::-1]
            samples, self.pending, self.started = self.pending, np.zeros(0), True
            self.buffer = left.copy()
        self._append(samples)
        self._frames()
        return self._give(self.next_frame * self.hop)

    def finish(self):
        """The rest of the output: the model's delay is filled with silence after the input, the end is
        reflect-padded, and the last frames run. In all, exactly as many samples come back as were fed."""
        np = _np()
        if not self.started:  # Shorter than half a window: pad with silence instead of reflecting.
            signal = self.pending
            self.pending, self.started = np.zeros(0), True
            self.buffer = np.zeros(self.half)
            self._append(signal)
        self._append(np.zeros(self.delay))
        right = self.tail[-(self.half + 1):-1][::-1]
        if len(right) < self.half:
            right = np.concatenate([right, np.zeros(self.half - len(right))])
        self._append(right)
        self._frames()
        out = self._give(self.half + self.delay + self.fed)
        missing = self.fed - self.given
        if missing > 0:  # Never happens with whole frames; kept so the length is always exact.
            out = np.concatenate([out, np.zeros(missing)])
            self.given = self.fed
        return out


def process_stream(read, write, total: int, channels: int, spec: dict, make_runner, strength: float = 100.0, *,
                   block_s: float = BLOCK_S, cancel_event=None, progress=None) -> int:
    """Clean ``total`` samples of ``channels`` channels: ``read(n)`` gives up to n more samples as a (m, channels)
    float array (empty at the end; missing samples count as silence); ``write(block)`` takes the result, in order,
    as (m, channels) floats. ``make_runner()`` gives a fresh runner; channels that are the same (a mono recording in
    stereo) are worked out once. ``strength`` 0-100: the share of the model's voice (the rest is the original, lined
    up exactly). Returns the samples written: always ``total``."""
    np = _np()
    if not 0 <= float(strength) <= 100:
        raise ValueError("The strength is 0-100 %.")
    wet = float(strength) / 100.0
    block = max(spec["n_fft"] * 2, int(round(block_s * spec["rate"])))
    lanes = [_Channel(spec, make_runner())]          # One lane while every channel has been the same.
    same = True
    dry = [np.zeros((0, channels))]
    done = [0]

    def emit(outputs):
        count = min(len(item) for item in outputs)
        if not count:
            return
        wet_part = np.stack([item[:count] for item in outputs], axis=1)
        if same:
            wet_part = np.repeat(wet_part[:, :1], channels, axis=1)
        original = dry[0][:count]
        dry[0] = dry[0][count:]
        write(wet * wet_part + (1.0 - wet) * original if wet < 1.0 else wet_part)
        done[0] += count

    carry = [[np.zeros(0)] * len(lanes)]
    read_so_far = 0
    while read_so_far < total:
        engine._check_cancel(cancel_event)
        want = min(block, total - read_so_far)
        data = read(want)
        data = np.zeros((0, channels)) if data is None else np.asarray(data, dtype=np.float64).reshape(-1, channels)
        if len(data) < want:  # The media ended early: silence keeps the length exact.
            data = np.concatenate([data, np.zeros((want - len(data), channels))])
        read_so_far += want
        dry[0] = np.concatenate([dry[0], data])
        if same and channels > 1 and not all(np.array_equal(data[:, 0], data[:, c]) for c in range(1, channels)):
            same = False
            lanes = [lanes[0]] + [lanes[0].copy() for _ in range(1, channels)]
            carry[0] = [carry[0][0].copy() for _ in range(channels)]
        outputs = [lane.feed(data[:, index]) for index, lane in enumerate(lanes)]
        carry[0] = [np.concatenate([held, out]) for held, out in zip(carry[0], outputs)]
        count = min(len(item) for item in carry[0])
        emit([item[:count] for item in carry[0]])
        carry[0] = [item[count:] for item in carry[0]]
        if progress is not None:
            progress(min(99, round(100 * read_so_far / max(1, total))))
    outputs = [np.concatenate([held, lane.finish()]) for held, lane in zip(carry[0], lanes)]
    emit(outputs)
    if done[0] < total:  # Never expected; the length stays exact whatever happens.
        write(np.zeros((total - done[0], channels)))
        done[0] = total
    return done[0]


def enhance_samples(samples, spec: dict, make_runner, strength: float = 100.0, *, block_s: float = BLOCK_S,
                    cancel_event=None, progress=None):
    """A whole (n,) or (n, channels) float array cleaned (process_stream): the same shape back."""
    np = _np()
    data = np.asarray(samples, dtype=np.float64)
    flat = data.ndim == 1
    data2 = data[:, None] if flat else data
    position = [0]
    pieces = []

    def read(count):
        piece = data2[position[0]:position[0] + count]
        position[0] += len(piece)
        return piece
    process_stream(read, pieces.append, len(data2), data2.shape[1], spec, make_runner, strength, block_s=block_s,
                   cancel_event=cancel_event, progress=progress)
    out = np.concatenate(pieces) if pieces else np.zeros((0, data2.shape[1]))
    return out[:, 0] if flat else out


def seconds_per_second(data_dir, key: str = DEFAULT_MODEL, workers: int | None = None) -> float:
    """The work for one second of (mono) sound of a long clip on this PC (the real-time factor): measured once per
    process on 3 s of noise in each of the pieces a long clip is cut into, all at once. A stereo recording whose two
    sides differ takes twice as long."""
    np = _np()
    count = worker_count(3_600_000, key, workers)
    with _SPEED_LOCK:
        if (key, count) not in _SPEED:
            runner = load_runner(data_dir, key)
            spec = MODELS[key]
            noise = np.random.default_rng(7).standard_normal(3 * spec["rate"]) * 0.05
            threads = [threading.Thread(target=enhance_samples, args=(noise, spec, runner.copy), daemon=True)
                       for _ in range(count)]
            began = time.perf_counter()
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            _SPEED[(key, count)] = (time.perf_counter() - began) / (3 * count)
        return _SPEED[(key, count)]


def speed_line(data_dir, key: str = DEFAULT_MODEL) -> str:
    """One plain sentence with the measured speed on this PC ("" when the model is not here yet)."""
    if model_status(data_dir, key) != "ready" or not available():
        return ""
    factor = seconds_per_second(data_dir, key)
    return (f"Measured on this PC: about {factor * 60:.0f} s of work per minute of sound; an hour-long Bayan about "
            f"{max(1, math.ceil(factor * 60))} minutes.")


# ----- a clip ------------------------------------------------------------------------------------------------------
def is_recitation(project, clip) -> bool:
    """Whether the clip holds protected recitation: part of a protected source range (recitation, quotations) or
    the Recitation sound profile."""
    source = project.source(clip.source_id)
    ranges = getattr(source, "protected_ranges", None) or ()
    if any(start < clip.out_ms and end > clip.in_ms for start, end in ranges):
        return True
    return int((getattr(clip, "audio_processing", None) or {}).get("profile", 0) or 0) == 1


def _check_clip(project, clip, recitation_choice: bool) -> None:
    source = project.source(clip.source_id)
    if (clip.is_group or not source.has_audio or source.media_type not in ("Video", "Audio")
            or getattr(source, "is_composition", False)):
        raise ValueError("Select a video or audio clip with sound to enhance its speech.")
    if not clip.sound:
        raise ValueError("This clip's sound is separated: select its sound clip on the audio track.")
    if is_recitation(project, clip) and not recitation_choice:
        raise ValueError(RECITATION_REFUSED)


def _channels(path) -> int:
    """1 for a mono recording, else 2 (Cutroom mixes in stereo)."""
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


def strength_value(strength) -> float:
    """A strength name (STRENGTHS) or a number 0-100, as a percentage."""
    if isinstance(strength, str):
        if strength not in STRENGTHS:
            raise ValueError("The strength is gentle, normal or full (or 0-100 %).")
        return float(STRENGTHS[strength])
    if isinstance(strength, bool) or not isinstance(strength, (int, float)) or not 0 <= strength <= 100:
        raise ValueError("The strength is gentle, normal or full (or 0-100 %).")
    return float(strength)


def enhance_clip_media(project, clip_id: str, data_dir=None, folder=None, *, model: str = DEFAULT_MODEL,
                       strength=DEFAULT_STRENGTH, recitation_choice: bool = False, fallback_folder=None,
                       make_runner=None, block_s: float = BLOCK_S, workers: int | None = None, cancel_event=None,
                       progress=None) -> Path:
    """Render the cleaned sound of a clip's source range to a new WAV (the model's rate, 16-bit, mono or stereo as
    the media) in ``folder`` - by default next to the media, else ``fallback_folder`` when that folder cannot be
    written. Exactly duration x rate samples. ``make_runner``: a runner factory (tests); by default the model
    ``model`` from ``data_dir``, checked first. ``workers``: pieces cleaned at once (worker_count by default).
    Blocking (run in a worker); a cancel removes the part written and raises RenderCancelled."""
    if model not in MODELS:
        raise ValueError("Unknown speech model.")
    spec = MODELS[model]
    percent = strength_value(strength)
    clip = project.clip(clip_id)
    _check_clip(project, clip, recitation_choice)
    source = project.source(clip.source_id)
    if not source.path or not Path(source.path).is_file():
        raise ValueError(f"The media file of {source.name} is missing. Relink it first.")
    if make_runner is None:
        if data_dir is None:
            raise ValueError("Enhance speech needs Cutroom's data folder (where the model is).")
        try:
            make_runner = load_runner(data_dir, model).copy
        except EnhanceError as error:
            raise ValueError(str(error)) from error
    rate = spec["rate"]
    span_ms = max(1, clip.out_ms - clip.in_ms)
    total = span_ms * rate // 1000
    target = Path(folder) if folder else Path(source.path).parent
    if not _writable_folder(target):
        if fallback_folder is None or not _writable_folder(Path(fallback_folder)):
            raise ValueError(f"Cutroom cannot write next to the media ({target}). Copy it to a folder you can "
                             "write to.")
        target = Path(fallback_folder)
    stem = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in Path(source.path).stem)[:60] or "sound"
    final = target / f"{stem} enhanced {round(percent)} {uuid.uuid4().hex[:8]}.wav"
    part = target / f".{final.name}.part"
    channels = _channels(source.path)
    count = worker_count(span_ms, model, workers)
    edges = [total * index // count for index in range(count + 1)]
    lead = int(LEAD_S * rate)
    tail = (int(spec.get("delay_frames", 0)) + 2) * spec["hop"] + spec["n_fft"]
    stop = threading.Event()
    halt = _Either(cancel_event, stop)
    shares = [0.0] * count
    errors: list = []
    shares_lock = threading.Lock()

    def report(index, percent_done):
        if progress is None:
            return
        with shares_lock:
            shares[index] = percent_done
            done = sum(shares) / count
        progress(min(99, round(done)))

    def work(index):
        try:
            begin, end = edges[index], edges[index + 1]
            first = max(0, begin - lead)          # A later piece first hears LEAD_S before it (the model warms up)
            last = min(total, end + tail)         # and the sound just after it (the model's look-ahead).
            _render_piece(source.path, clip.in_ms, span_ms, total, rate, channels, first, last, begin, end, spec,
                          make_runner, percent, part, block_s, halt, lambda value: report(index, value))
        except BaseException as error:  # noqa: BLE001 - handed to the caller below
            errors.append(error)
            stop.set()

    try:
        _write_wav_header(part, total, channels, rate)
        if count == 1:
            work(0)
        else:
            threads = [threading.Thread(target=work, args=(index,), daemon=True) for index in range(count)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        if errors:  # A real failure first; the other pieces only stopped because of it (or the owner cancelled).
            real = [error for error in errors if not isinstance(error, engine.RenderCancelled)]
            raise real[0] if real else errors[0]
        engine._check_cancel(cancel_event)
        os.replace(part, final)
    except BaseException:
        stop.set()
        part.unlink(missing_ok=True)
        raise
    if progress is not None:
        progress(100)
    return final


class _Either:
    """Set when either event is set (the owner's cancel, or another piece failed)."""

    def __init__(self, first, second):
        self.events = [event for event in (first, second) if event is not None]

    def is_set(self) -> bool:
        return any(event.is_set() for event in self.events)


def worker_count(span_ms: int, model: str = DEFAULT_MODEL, workers: int | None = None) -> int:
    """How many pieces of the sound are cleaned at once: ``workers`` when given; else one for a short clip or a
    model whose state does not settle (GTCRN), and up to MAX_WORKERS (half this PC's processors) for a long one."""
    if workers is not None:
        return max(1, int(workers))
    if not MODELS[model].get("pieces", False) or span_ms < PIECE_MIN_S * 2000:
        return 1
    return max(1, min(MAX_WORKERS, (os.cpu_count() or 2) // 2, span_ms // (PIECE_MIN_S * 1000)))


def _write_wav_header(path: Path, frames: int, channels: int, rate: int) -> None:
    """A 16-bit PCM WAV of ``frames`` samples (silence until the pieces are written into it)."""
    import struct
    data = frames * channels * 2
    with open(path, "wb") as handle:
        handle.write(b"RIFF" + struct.pack("<I", 36 + data) + b"WAVEfmt " +
                     struct.pack("<IHHIIHH", 16, 1, channels, rate, rate * channels * 2, channels * 2, 16) +
                     b"data" + struct.pack("<I", data))
        handle.truncate(WAV_HEADER + data)


def _render_piece(path, in_ms: int, span_ms: int, total: int, rate: int, channels: int, first: int, last: int,
                  keep_from: int, keep_to: int, spec: dict, make_runner, percent: float, part: Path,
                  block_s: float, halt, progress) -> None:
    """Clean the samples first..last of the clip's range (the same decode for every piece: FFmpeg reads from the
    clip's start and trims by sample, so the pieces line up exactly) and write keep_from..keep_to into the WAV."""
    np = _np()
    ffmpeg, _ffprobe = engine.discover_tools()
    command = [ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-ss", engine._seconds(in_ms),
               "-t", f"{span_ms / 1000 + 1:.3f}", "-i", str(path), "-map", "0:a:0", "-vn",
               "-af", f"aresample={rate},apad=whole_len={total},atrim=start_sample={first}:end_sample={last},"
                      "asetpts=N/SR/TB",
               "-ac", str(channels), "-ar", str(rate), "-f", "f32le", "-"]
    process = proc_guard.popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               **engine._process_options())
    carry = [b""]
    position = [first]

    def read(count):
        wanted = count * channels * 4
        data = carry[0]
        while len(data) < wanted:
            chunk = process.stdout.read(min(wanted - len(data), 1 << 20))
            if not chunk:
                break
            data += chunk
        usable = len(data) // (channels * 4) * channels * 4
        carry[0] = data[usable:]
        return np.frombuffer(data[:usable], dtype="<f4").reshape(-1, channels)

    try:
        with open(part, "r+b") as handle:
            def write(block):
                start = position[0]
                position[0] += len(block)
                lo, hi = max(start, keep_from), min(position[0], keep_to)
                if hi <= lo:
                    return
                piece = np.asarray(block)[lo - start:hi - start]
                pcm = np.clip(np.round(piece * 32767.0), -32768, 32767).astype("<i2")
                handle.seek(WAV_HEADER + lo * channels * 2)
                handle.write(pcm.tobytes())
            process_stream(read, write, last - first, channels, spec, make_runner, percent, block_s=block_s,
                           cancel_event=halt, progress=progress)
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=30)
        if process.stdout:
            process.stdout.close()


# ----- the Editor command (attached to project.Editor) ----------------------------------------------------------------
VOICE_TRACK = "Enhanced voice"  # The audio track a video clip's enhanced sound goes to (made when there is none free).


def enhance_clip_sound(self, clip_id: str, new_source, recitation_choice: bool = False) -> str:
    """Switch a clip's sound to its enhanced WAV (enhance_clip_media), in one undo: an audio clip plays the WAV from
    0 (same start, length, speed, level, fades, cleanup and volume keys); a video clip's own sound goes off and a new
    audio clip on the "Enhanced voice" audio track plays the WAV under it (the WAV counts as speech, like the talk
    it came from). The original media stays in the bin. A clip holding
    protected recitation is refused unless ``recitation_choice`` (the owner's explicit choice). Returns the id of
    the clip that now plays the sound."""
    from project import Clip, Track, new_id

    def change(project) -> str:
        clip = project.clip(clip_id)
        self._unlocked(project, clip.track_id, clip)
        _check_clip(project, clip, recitation_choice)
        span = clip.out_ms - clip.in_ms
        if not getattr(new_source, "has_audio", False) or new_source.media_type != "Audio":
            raise ValueError("The enhanced media must be a sound file.")
        if new_source.duration_ms + 50 < span:
            raise ValueError("The enhanced sound is shorter than the clip.")
        source = deepcopy(new_source)
        if any(item.id == source.id for item in project.sources):
            source.id = new_id()
        original = project.source(clip.source_id)
        if not getattr(source, "sound_type", "") and getattr(original, "sound_type", "") in ("", "dialogue"):
            source.sound_type = "dialogue"  # Still the talk: a bed stays at its level under speech over it.
        project.sources.append(source)
        if project.track(clip.track_id).kind == "Audio":
            clip.source_id = source.id
            clip.in_ms = 0
            return clip.id
        # Its own track (VOICE_TRACK), never the first free one: an edit's sound accents take that one and turn
        # it down (craft_steps._free_sound_track), which would turn the voice down with them.
        target = next((track for track in project.tracks if track.kind == "Audio" and not track.locked
                       and track.name == VOICE_TRACK
                       and not any(other.track_id == track.id and other.start_ms < clip.end_ms
                                   and other.end_ms > clip.start_ms for other in project.clips)), None)
        if target is None:
            target = Track(new_id(), VOICE_TRACK, "Audio")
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


METHODS = {"enhance_clip_sound": enhance_clip_sound}


def attach(editor_class) -> None:
    """Give the Editor the audio.enhance_speech command method (command_catalog.specs calls this and wraps it)."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


# ----- Complete Edit's and Vidu's voice step (the owner's decision 83: Enhance Speech on talk, never recitation) -----
# Cutroom's own craft uses the command; a model still never names it (auto_plan.NOT_FOR_MODELS). It runs at the
# APPLY, like Remove Background Music (auto_edit_window.find_music / music_steps), not inside the plan: the sound
# file must be rendered first (about real time on this PC; minutes for an hour-long Bayan), and only once, for the
# plan that is really applied - compile_plan runs several times a plan (a refused cut plans again) and in Claude's
# review rounds. The switch goes in right after the clip's cleanup step, before every cut, so each cut cuts the
# enhanced sound with its picture, and the whole edit stays ONE undo step.
TALK_REASON = ("Enhance Speech (AI, on this PC) cleaned the talk's voice ({strength} % the model's voice, the rest "
               "the room as recorded); then the Talk chain without a second noise reduction. Recitation is never "
               "enhanced. One undo with the rest of the edit.")
TALK_CHAIN_REASON = "The Talk chain after Enhance Speech: rumble cut, presence, an even level (no second noise " \
                    "reduction)."
SPEECH_NOT_READY = ("The voice was cleaned with the Talk chain only: Enhance Speech's model is not on this PC "
                    "(Sound panel > Enhance Speech (AI)... downloads it).")
SPEECH_DONE = "Enhance Speech cleaned the voice of {count} talk clip(s); recitation was not touched."
SPEECH_LEFT = ("Enhance Speech was left out for {names}: the clip changed, or the edit would not check out with it. "
               "The Talk chain cleaned the voice instead.")


def ready(data_dir) -> bool:
    """Whether Enhance Speech can run here: ONNX Runtime and the default model, checked, in ``data_dir``."""
    return data_dir is not None and available() and model_status(data_dir) == "ready"


def find_speech(project, data_dir, steps, *, folder=None, fallback_folder=None, make_runner=None,
                workers: int | None = None, cancel_event=None, progress=None) -> dict:
    """The worker part: each talk clip the plan's ``steps`` clean with the Talk chain (craft_steps.enhance_targets)
    rendered by enhance_clip_media at audio_cleanup.ENHANCED_STRENGTH. Returns {"rendered": {clip id: (path,
    Source)}, "note": a plain sentence or ""}. Only a note when the model is not on this PC. ``make_runner``:
    tests."""
    import audio_cleanup
    import craft_steps
    found: dict = {"rendered": {}, "note": ""}
    targets = craft_steps.enhance_targets(project, steps)
    if not targets:
        return found
    if make_runner is None and not ready(data_dir):
        found["note"] = SPEECH_NOT_READY
        return found
    failed = []
    for number, (_index, clip_id) in enumerate(targets):
        share = (lambda value, number=number: progress(round((number * 100 + value) / len(targets)))) \
            if progress is not None else None
        try:
            path = enhance_clip_media(project, clip_id, data_dir, folder, strength=audio_cleanup.ENHANCED_STRENGTH,
                                      fallback_folder=fallback_folder, make_runner=make_runner, workers=workers,
                                      cancel_event=cancel_event, progress=share)
            found["rendered"][clip_id] = (path, engine.probe_media(path))
        except (ValueError, EnhanceError, engine.MediaError) as error:
            failed.append(f"{_name_of(project, clip_id)} ({error})")
    if failed:
        found["note"] = f"Enhance Speech could not clean {'; '.join(failed)}. The Talk chain cleaned it instead."
    return found


def _name_of(project, clip_id: str) -> str:
    try:
        return project.source(project.clip(clip_id).source_id).name
    except (KeyError, ValueError):
        return clip_id


def _fingerprint(project, clip_id: str):
    try:
        clip = project.clip(clip_id)
    except (KeyError, ValueError):
        return None
    return (clip.source_id, clip.track_id, clip.in_ms, clip.duration_ms, clip.start_ms, bool(clip.sound),
            deepcopy(clip.audio_processing))


def speech_steps(project, steps: list, found: dict, snapshot, placeholders: dict, ticked=None, *,
                 derived: bool = False) -> tuple[int, str]:
    """The apply part of find_speech, changing ``steps`` (the plan's) in place: for each rendered clip that is
    still as it was in ``snapshot`` and still a talk target of the plan, its audio.processing step gets the Talk
    chain after Enhance Speech (audio_cleanup.ENHANCED_TALK) and one audio.enhance_speech step (Cutroom's own)
    follows it, the WAV given through the placeholder "enhanced_<clip id>". When the plan's applied steps
    (``ticked``: their indices; default every step without an error) would no longer check out with them on a dry
    run, everything goes back (the Talk values, no switch, the WAVs removed). ``project`` is the one the plan was
    checked on (auto_plan.plan_base); ``derived``: the plan makes a new sequence (dry_run's). Returns (clips
    switched, a note)."""
    import audio_cleanup
    import auto_plan
    import craft_steps
    from auto_plan import Step
    rendered = dict(found.get("rendered") or {})
    notes = [found.get("note", "")]
    unused, left = [], []
    targets = dict((clip_id, index) for index, clip_id in craft_steps.enhance_targets(project, steps))
    chosen = {index for index, step in enumerate(steps) if not step.error} if ticked is None else set(ticked)
    picked = {id(step) for index, step in enumerate(steps) if index in chosen}
    changes = []  # (the cleanup step, its old args, its old reason, the new step, the WAV, its placeholder)
    for clip_id, (path, source) in rendered.items():
        index = targets.get(clip_id)
        if index is None or index not in chosen or _fingerprint(project, clip_id) != _fingerprint(snapshot, clip_id):
            unused.append(path)
            left.append(_name_of(snapshot, clip_id))
            continue
        cleanup = steps[index]
        key = f"enhanced_{clip_id}"
        placeholders[key] = source
        switch = Step("audio.enhance_speech", {"clip_id": clip_id, "new_source": f"@{key}"},
                      TALK_REASON.format(strength=audio_cleanup.ENHANCED_STRENGTH), 0.9)
        switch.own_fix = True  # Cutroom's own step (as agent_runtime.own_fix marks them).
        changes.append((cleanup, deepcopy(cleanup.args), cleanup.reason, switch, path, key))
        cleanup.args = {**cleanup.args, "values": audio_cleanup.enhanced_talk_values()}
        cleanup.reason = TALK_CHAIN_REASON
    for cleanup, _args, _reason, switch, _path, _key in changes:
        steps.insert(next(at for at, step in enumerate(steps) if step is cleanup) + 1, switch)
    if changes:
        added = {id(change[3]) for change in changes}
        applied = [deepcopy(step) for step in steps if id(step) in added or id(step) in picked]
        auto_plan.dry_run(project, applied, placeholders, derived=derived)
        if any(step.error for step in applied):
            for cleanup, args, reason, switch, path, key in changes:
                cleanup.args, cleanup.reason = args, reason
                steps.remove(switch)
                placeholders.pop(key, None)
                unused.append(path)
                left.append(_name_of(snapshot, cleanup.args.get("clip_id", "")))
            changes = []
    for path in unused:
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:
            pass
    if changes:
        notes.append(SPEECH_DONE.format(count=len(changes)))
    if left:
        notes.append(SPEECH_LEFT.format(names=", ".join(left)))
    return len(changes), " ".join(note for note in notes if note)


# ----- the Sound panel's entry (Qt is imported only here) ------------------------------------------------------------
BUTTON_TEXT = "Enhance Speech (AI)..."  # "(AI, on this PC)" is too wide for the 320 px panel; the line says it.
ONE_CLIP = "Select one clip with sound to enhance its speech."
CHANGED = "The clip changed while its speech was being enhanced. Press Enhance speech again."
NO_DATA = "Cutroom's data folder is not known here, so the speech model cannot be found."
NOT_READY = "Download the speech model first (Enhance speech > Download)."
_RUNNING: set = set()  # Jobs still running (kept alive until they finish).


def _data_dir(panel):
    return getattr(panel, "enhance_data_dir", None) or getattr(panel.window(), "data_dir", None)


def panel_line(data_dir=None, key: str = DEFAULT_MODEL) -> str:
    """The plain line under the button, with the speed measured on this PC once it is known."""
    measured = _SPEED.get((key, worker_count(3_600_000, key)))
    if measured is None:
        return PANEL_LINE
    return f"{PANEL_LINE} Measured on this PC: about {measured * 60:.0f} s of work per minute of sound."


def add_panel_entry(panel, form) -> None:
    """The Sound panel's entry (sound_panel._build_repair calls this): the button, its line and the job."""
    from PySide6.QtWidgets import QPushButton
    from ui_kit import hint
    panel.enhance_button = QPushButton(BUTTON_TEXT)
    panel.enhance_button.setAccessibleName("Enhance the speech of the selected clip with an AI model on this PC")
    panel.enhance_button.setToolTip(EXPLANATION)
    panel.enhance_button.clicked.connect(lambda _checked=False: open_dialog(panel))
    form.addRow(panel.enhance_button)
    panel.enhance_note = hint(panel_line())
    panel.enhance_note.setAccessibleName("Enhance speech")
    form.addRow(panel.enhance_note)
    panel.enhance_job = None


def _one_clip(panel):
    clips = panel._sounding() if panel.project is not None else []
    if len(clips) != 1:
        panel._say(ONE_CLIP)
        return None
    return clips[0]


def make_dialog(recitation: bool = False, data_dir=None, parent=None):
    """Enhance Speech: the model (Studio 48 kHz or Fast 16 kHz), the strength, the speed measured on this PC, a
    Download button while the model is missing and - only for a clip holding protected recitation - the owner's
    explicit choice, unticked, with Gentle chosen. Returns the QDialog with its widgets as attributes."""
    from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QDialogButtonBox, QPushButton, QVBoxLayout
    from background_jobs import Job
    from ui_kit import hint
    dialog = QDialog(parent)
    dialog.setWindowTitle("Enhance Speech")
    layout = QVBoxLayout(dialog)
    layout.addWidget(hint(EXPLANATION))
    dialog.model_box = QComboBox()
    dialog.model_box.setAccessibleName("Speech model")
    for key, entry in MODELS.items():
        dialog.model_box.addItem(f"{entry['short']}: {entry['title']}, {entry['licence']}", key)
    layout.addWidget(dialog.model_box)
    dialog.strength_box = QComboBox()
    dialog.strength_box.setAccessibleName("Strength")
    for key, line in STRENGTH_LINES.items():
        dialog.strength_box.addItem(line, key)
    chosen = RECITATION_STRENGTH if recitation else DEFAULT_STRENGTH
    dialog.strength_box.setCurrentIndex(list(STRENGTHS).index(chosen))
    layout.addWidget(dialog.strength_box)
    dialog.speed_label = hint("")
    dialog.speed_label.setAccessibleName("Speed on this PC")
    layout.addWidget(dialog.speed_label)
    dialog.download_button = QPushButton("Download")
    dialog.download_button.setAccessibleName("Download the speech model")
    layout.addWidget(dialog.download_button)
    dialog.recitation_tick = QCheckBox(RECITATION_CHOICE)
    dialog.recitation_tick.setToolTip(RECITATION_REFUSED)
    dialog.recitation_tick.setVisible(recitation)
    layout.addWidget(dialog.recitation_tick)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    dialog.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
    dialog.ok_button.setText("Enhance")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    dialog.model = lambda: dialog.model_box.currentData()
    dialog.strength = lambda: dialog.strength_box.currentData()
    dialog.recitation_choice = lambda: bool(recitation and dialog.recitation_tick.isChecked())
    dialog.jobs = []

    def ready() -> bool:
        return data_dir is not None and available() and model_status(data_dir, dialog.model()) == "ready"

    def measure() -> None:
        key = dialog.model()
        if (key, worker_count(3_600_000, key)) in _SPEED:
            dialog.speed_label.setText(speed_line(data_dir, key))
            return
        dialog.speed_label.setText("Measuring the speed on this PC...")
        job = Job(lambda _cancel, _progress: speed_line(data_dir, key))
        job.succeeded.connect(lambda text: dialog.speed_label.setText(text) if dialog.model() == key else None)
        job.failed.connect(lambda message: dialog.speed_label.setText(message))
        _keep(job, dialog.jobs)
        job.start()

    def refresh() -> None:
        here = ready()
        entry = MODELS[dialog.model()]
        dialog.download_button.setVisible(not here and data_dir is not None and available())
        dialog.download_button.setText(f"Download the model ({entry['size'] / 1e6:.1f} MB, {entry['licence']})")
        dialog.ok_button.setEnabled(here and (not recitation or dialog.recitation_tick.isChecked()))
        if not available():
            dialog.speed_label.setText(NO_RUNTIME)
        elif data_dir is None:
            dialog.speed_label.setText(NO_DATA)
        elif here:
            measure()
        else:
            dialog.speed_label.setText(agreement_text(dialog.model()))

    def download() -> None:
        key = dialog.model()
        dialog.download_button.setEnabled(False)
        job = Job(lambda cancel, progress: download_model(data_dir, key, agreed=True, cancel_event=cancel,
                                                          progress=progress))
        job.progress.connect(lambda percent: dialog.speed_label.setText(f"Downloading the model... {percent} %"))
        job.failed.connect(lambda message: dialog.speed_label.setText(f"The download did not finish: {message}"))
        job.finished.connect(lambda: (dialog.download_button.setEnabled(True), refresh()))
        _keep(job, dialog.jobs)
        job.start()

    dialog.download_button.clicked.connect(lambda _checked=False: download())
    dialog.model_box.currentIndexChanged.connect(lambda _index: refresh())
    dialog.recitation_tick.toggled.connect(lambda _on: refresh())
    dialog.finished.connect(lambda _result: [job.cancel() for job in dialog.jobs])
    refresh()
    return dialog


def _keep(job, owner: list) -> None:
    owner.append(job)
    _RUNNING.add(job)
    job.finished.connect(lambda: _RUNNING.discard(job))


def open_dialog(panel) -> None:
    """Enhance speech...: one clip; ask the model, the strength (and, for a recitation, the owner's explicit
    choice), then render in the background (start)."""
    from PySide6.QtWidgets import QDialog
    clip = _one_clip(panel)
    if clip is None or panel.enhance_job is not None:
        return
    dialog = make_dialog(is_recitation(panel.project, clip), _data_dir(panel), panel)
    if dialog.exec() == QDialog.DialogCode.Accepted:
        start(panel, dialog.model(), dialog.strength(), dialog.recitation_choice())
    dialog.deleteLater()


def start(panel, model: str = DEFAULT_MODEL, strength=DEFAULT_STRENGTH, recitation_choice: bool = False, *,
          folder=None, fallback_folder=None, make_runner=None) -> bool:
    """Render the selected clip's enhanced sound in a job of the panel's, then ask the window for ONE
    audio.enhance_speech. Refused (the panel says why) for a locked clip, a recitation without the owner's choice
    or a missing model. Returns whether the job started."""
    import tempfile
    from background_jobs import Job
    from project import clone_data
    clip = _one_clip(panel)
    if clip is None or panel.enhance_job is not None:
        return False
    data_dir = _data_dir(panel)
    try:
        panel._check_unlocked(clip)
    except Exception as refusal:  # noqa: BLE001 - the panel's own refusal, a plain sentence
        panel._say(str(refusal))
        return False
    if is_recitation(panel.project, clip) and not recitation_choice:
        panel._say(RECITATION_REFUSED)
        return False
    if make_runner is None and (data_dir is None or model_status(data_dir, model) != "ready"):
        panel._say(NO_DATA if data_dir is None else NOT_READY)
        return False
    panel._say("")
    snapshot, clip_id = clone_data(panel.project), clip.id
    before = panel._fingerprint([clip_id])
    fallback = fallback_folder or Path(tempfile.gettempdir()) / "Cutroom enhanced speech"

    def work(cancel, progress):
        path = enhance_clip_media(snapshot, clip_id, data_dir, folder, model=model, strength=strength,
                                  recitation_choice=recitation_choice, fallback_folder=fallback,
                                  make_runner=make_runner, cancel_event=cancel, progress=progress)
        return path, engine.probe_media(path)

    def said(text: str) -> None:
        panel.enhance_note.setText(f"{panel_line()} {text}".strip())

    def ended(text: str) -> None:
        panel.enhance_job = None
        panel.enhance_button.setEnabled(True)
        said(text)

    def done(result) -> None:
        path, source = result
        if panel._fingerprint([clip_id]) != before:
            ended(f"{CHANGED} (The file {path.name} was kept.)")
            return
        ended(f"Speech enhanced: the clip now plays {path.name}. One undo switches back.")
        panel.commandRequested.emit("audio.enhance_speech", {"clip_id": clip_id, "new_source": source,
                                                             "recitation_choice": bool(recitation_choice)})

    job = Job(work)
    panel.enhance_job = job
    panel.enhance_button.setEnabled(False)
    said("Enhancing the speech...")
    job.progress.connect(lambda percent: said(f"Enhancing the speech... {percent} %"))
    job.succeeded.connect(done)
    job.failed.connect(lambda message: ended(f"Could not enhance the speech: {message}"))
    job.cancelled.connect(lambda: ended("Enhance speech was cancelled. Nothing changed."))
    _RUNNING.add(job)
    job.finished.connect(lambda: _RUNNING.discard(job))
    job.start()
    return True


def cancel(panel) -> None:
    if getattr(panel, "enhance_job", None) is not None:
        panel.enhance_job.cancel()
