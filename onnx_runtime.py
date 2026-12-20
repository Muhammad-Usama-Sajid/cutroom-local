"""ONNX Runtime as an optional shared runtime (owner's decision R19: "Add ONNX Runtime now as an optional shared
runtime, subject to benchmarking").

Cutroom's ONNX models run with OpenCV's DNN: the content check's open_nsfw (content_policy.OpenNsfw) and the face
detector YuNet (tracking.detect_faces, through cv2.FaceDetectorYN). ONNX Runtime (the ``onnxruntime`` CPU build, MIT
licence, from PyPI; requirements-optional.txt) runs a model only where the measurement in docs/research/onnx-runtime.md
found it FASTER and giving the SAME results within TOLERANCE (the table USE); everywhere else, and whenever onnxruntime
is not installed or fails to load a model, OpenCV runs it exactly as before.

  available()              onnxruntime can be imported (checked once per run)
  choice(model_id)         "onnxruntime" or "opencv" for a model ("open_nsfw", "yunet")
  load_net(path, id)       a network with OpenCV's setInput(blob) / forward() whichever runtime runs it
  python -m onnx_runtime --measure <open_nsfw.onnx> <yunet.onnx>
                           the measurement behind USE: both runtimes on the same synthetic inputs, each in a process
                           of its own (time to load, working memory, time per run, the largest difference)

CUTROOM_ONNX_RUNTIME=opencv forces OpenCV everywhere (a PC where onnxruntime misbehaves).

The graphics card (R42, 14 November 2026): with the onnxruntime-directml build (any DirectX 12 graphics card, nothing
else to install) a model of GPU_MODELS - measured faster there - runs on the card, the CPU taking over when a session
cannot open on it. Only when allowed: set_device("auto") (the app, from Preferences' ai_cpu_only) or
CUTROOM_AI_DEVICE=gpu; a process starts on the CPU, so tests, golden checks and measurements keep the CPU's results.
CUTROOM_AI_DEVICE=cpu keeps the CPU whatever the app says. gpu_allowed() is the same switch for whisper (transcription).

open_nsfw.onnx was written by onnx 1.23 with IR version 14 and opset 28, newer than ONNX Runtime 1.31 accepts (13 and
26). Its operators (Conv, BatchNormalization, Relu, Pad, MaxPool, Add, AveragePool, Reshape, Gemm, Softmax) mean the
same in opset 21, so ONNX Runtime gets a copy re-stamped in memory (IR 10, opset 21; restamp()); the file on disk
and its checked SHA-256 stay as they are, and the measurement compares the results with OpenCV's.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import proc_guard

OPENCV = "opencv"
ONNXRUNTIME = "onnxruntime"
ENV = "CUTROOM_ONNX_RUNTIME"
# The runtime each model uses when onnxruntime is installed: from the measurement of 13 November 2026
# (docs/research/onnx-runtime.md). A model is moved to ONNXRUNTIME only when it was faster there (FASTER_BY) AND gave
# the same results (TOLERANCE), with the default threads and with two. YuNet: 15.9 ms a frame against OpenCV's
# 26.4 (two runs, both thread settings), the same 16 faces within 0.0001 pixel. open_nsfw: no faster (41.0 against
# 40.5 ms), so OpenCV keeps it.
USE = {"open_nsfw": OPENCV, "yunet": ONNXRUNTIME}
FASTER_BY = 0.10          # ONNX Runtime's median time per run must be at least 10 % below OpenCV's.
TOLERANCE = {"open_nsfw": 1e-4,   # The explicit-picture probability (the policy acts at 0.60 and 0.85).
             "yunet": 1e-3}       # Every raw output of the face network (scores 0..1, box and landmark offsets).
FACE_TOLERANCE = 0.05  # The faces found: the same number, every box / landmark pixel and score within this.
# Operators whose meaning did not change between opset 21 and opset 28 for the attributes these models use.
STABLE_OPS = frozenset({"Add", "AveragePool", "BatchNormalization", "Concat", "Conv", "Flatten", "Gemm", "MaxPool",
                        "Mul", "Pad", "Relu", "Reshape", "Resize", "Sigmoid", "Softmax", "Transpose"})
RESTAMP_IR, RESTAMP_OPSET = 10, 21

# ----- the graphics card (R42). Providers by preference: DirectML (onnxruntime-directml), then CUDA (onnxruntime-gpu;
# its 1.32 build needs CUDA 13, so an NVIDIA driver 580 or newer).
CPU_PROVIDER = "CPUExecutionProvider"
GPU_PROVIDERS = ("DmlExecutionProvider", "CUDAExecutionProvider")
# DirectML: the high-performance adapter (the RTX 2060, not the Intel UHD 630 inside the processor - device 0 there
# took 5.3 s for the vocal model against 0.2 s).
PROVIDER_OPTIONS = {"DmlExecutionProvider": {"performance_preference": "high_performance", "device_filter": "gpu"}}
DEVICE_ENV = "CUTROOM_AI_DEVICE"
DEVICES = ("cpu", "auto")
# The models measured faster on the graphics card (14 Nov 2026, the owner's RTX 2060 with onnxruntime-directml 1.24.4,
# median of 5 runs after one warm-up; CPU -> graphics card, the largest output difference on random inputs).
# Measured and left on the CPU: CAM++ speakers (3 s: 54.7 -> 56.0 ms), GTCRN and DPDFNet speech enhancement (one
# frame at a time: 5.0 -> 14.5 ms and 11.6 -> 13.1 ms).
GPU_MODELS = {
    "face_detection_yunet_2023mar.onnx": "16.3 -> 5.6 ms a 640 x 640 frame (difference 3e-6)",
    "efficient_sam_vitt.onnx": "4 241 -> 716 ms a 1280 x 720 picture (difference 1e-4)",
    "migan_pipeline_v2.onnx": "2 987 -> 107 ms a 512 x 512 picture (at most 1 of 255 per pixel)",
    "vision_model_quantized.onnx": "SigLIP 2: 399 -> 110 ms a picture (an 8-bit model: the numbers move as much "
                                   "as between two onnxruntime versions)",
    "UVR-MDX-NET-Voc_FT.onnx": "9 108 -> 193 ms a 3072-frame chunk (difference 4e-5)",
    "fastconformer_full_mixed.onnx": "Quran speech, 10 s of sound: 1 719 -> 101 ms",
    "model.int8.onnx": "the aligner's CTC model, 10 s of sound: 5 179 -> 226 ms",
    # The Video Map (video_map.py, 15 Nov 2026; research r10 and task EYES).
    "transnetv2.onnx": "TransNetV2 shots, a 100-frame window: 45 -> 949 frames a second (on the CPU FFmpeg's scene "
                       "score is used instead)",
    "enet_b0_8_best_afew.onnx": "HSEmotion face expressions: 22 -> 18 ms a face",
}

_LOG = logging.getLogger("cutroom")
_STATE: dict = {}
_STATE_LOCK = threading.Lock()
_DEVICE = {"device": "cpu"}


def set_device(device: str) -> None:
    """"auto": AI models may use the graphics card where it works and was measured faster; "cpu": never. The app
    calls it from Preferences (ai_cpu_only); every process starts with "cpu"."""
    if device not in DEVICES:
        raise ValueError(f"The AI device must be one of {', '.join(DEVICES)}.")
    _DEVICE["device"] = device


def gpu_allowed() -> bool:
    """Whether AI models may use the graphics card: CUTROOM_AI_DEVICE ("gpu" / "cpu") first, else set_device."""
    configured = os.environ.get(DEVICE_ENV, "").strip().lower()
    if configured in ("cpu", "gpu", "auto"):
        return configured != "cpu"
    return _DEVICE["device"] == "auto"


def gpu_provider() -> str:
    """The graphics-card provider of the installed onnxruntime build (GPU_PROVIDERS order), or "" (the CPU build, or
    no onnxruntime). Read once per run."""
    with _STATE_LOCK:
        if "gpu_provider" in _STATE:
            return _STATE["gpu_provider"]
    found = ""
    if available():
        try:
            import onnxruntime as ort
            have = set(ort.get_available_providers())
            found = next((name for name in GPU_PROVIDERS if name in have), "")
        except Exception:  # noqa: BLE001 - a broken build: the CPU
            found = ""
    with _STATE_LOCK:
        _STATE["gpu_provider"] = found
    return found


def uses_gpu(path) -> bool:
    """Whether a new session for this model file goes to the graphics card (allowed, a GPU build, a GPU_MODELS file)."""
    return Path(path).name in GPU_MODELS and gpu_allowed() and bool(gpu_provider())


def available() -> bool:
    """Whether onnxruntime can be imported on this PC (once per run; a broken install counts as missing)."""
    with _STATE_LOCK:
        if "available" not in _STATE:
            try:
                import onnxruntime  # noqa: F401
                _STATE["available"] = True
            except Exception as error:  # noqa: BLE001 - ImportError, or a DLL that does not load
                if not isinstance(error, ImportError):
                    _LOG.info("ONNX Runtime is installed but could not be loaded (%s); OpenCV runs the models.",
                              type(error).__name__)
                _STATE["available"] = False
        return _STATE["available"]


def choice(model_id: str) -> str:
    """The runtime for a model: ONNX Runtime only where the measurement chose it, it is installed and not turned
    off (CUTROOM_ONNX_RUNTIME=opencv); otherwise OpenCV."""
    if os.environ.get(ENV, "").strip().lower() == OPENCV:
        return OPENCV
    if USE.get(model_id) != ONNXRUNTIME or not available():
        return OPENCV
    return ONNXRUNTIME


# ----------------------------------------------------------------------------- the ONNX file, read without onnx
def _varint(data, index: int) -> tuple[int, int]:
    shift = value = 0
    while True:
        byte = data[index]
        index += 1
        value |= (byte & 0x7F) << shift
        shift += 7
        if not byte & 0x80:
            return value, index


def _encode_varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _fields(data):
    """(field number, wire type, value, start, end) of one protobuf message's fields; a length-delimited value is a
    memoryview (no copy of a 23 MB graph)."""
    view = memoryview(data)
    index = 0
    while index < len(view):
        start = index
        key, index = _varint(view, index)
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, index = _varint(view, index)
        elif wire == 2:
            length, index = _varint(view, index)
            value, index = view[index:index + length], index + length
        elif wire == 5:
            value, index = view[index:index + 4], index + 4
        elif wire == 1:
            value, index = view[index:index + 8], index + 8
        else:
            raise ValueError(f"unsupported protobuf wire type {wire}")
        yield number, wire, value, start, index


def operators(data) -> set[str]:
    """The operator types of a model's main graph (ModelProto.graph = 7, GraphProto.node = 1, NodeProto.op_type = 4)."""
    graph = next((value for number, wire, value, *_ in _fields(data) if number == 7 and wire == 2), None)
    found = set()
    if graph is None:
        return found
    for number, wire, node, *_ in _fields(graph):
        if number == 1 and wire == 2:
            for field, kind, value, *_ in _fields(node):
                if field == 4 and kind == 2:
                    found.add(bytes(value).decode("utf-8", "replace"))
    return found


def stamps(data) -> tuple[int, dict]:
    """(IR version, {operator domain: opset version}) of a model."""
    ir, opsets = 0, {}
    for number, wire, value, *_ in _fields(data):
        if number == 1 and wire == 0:
            ir = value
        elif number == 8 and wire == 2:
            domain, version = "", 0
            for field, kind, item, *_ in _fields(value):
                if field == 1 and kind == 2:
                    domain = bytes(item).decode("utf-8", "replace")
                elif field == 2 and kind == 0:
                    version = item
            opsets[domain] = version
    return ir, opsets


def restamp(data, ir: int = RESTAMP_IR, opset: int = RESTAMP_OPSET) -> bytes:
    """A copy of a model whose IR version and default-domain opset are lowered to ``ir`` / ``opset`` (never raised),
    for a model written by a newer onnx than ONNX Runtime accepts. Only for graphs of STABLE_OPS (ValueError
    otherwise): their meaning is the same at both stamps."""
    unknown = operators(data) - STABLE_OPS
    if unknown:
        raise ValueError(f"operators not checked for an older opset: {', '.join(sorted(unknown))}")
    out = bytearray()
    view = memoryview(data)
    for number, wire, value, start, end in _fields(data):
        if number == 1 and wire == 0:
            out += _encode_varint(1 << 3) + _encode_varint(min(value, ir))
        elif number == 8 and wire == 2:
            domain = ""
            fields = list(_fields(value))
            for field, kind, item, *_ in fields:
                if field == 1 and kind == 2:
                    domain = bytes(item).decode("utf-8", "replace")
            if domain not in ("", "ai.onnx"):
                out += view[start:end]
                continue
            body = bytearray()
            for field, kind, item, item_start, item_end in fields:
                if field == 2 and kind == 0:
                    body += _encode_varint(2 << 3) + _encode_varint(min(item, opset))
                else:
                    body += value[item_start:item_end]
            out += _encode_varint((8 << 3) | 2) + _encode_varint(len(body)) + body
        else:
            out += view[start:end]
    return bytes(out)


def _field(number: int, body) -> bytes:
    """A length-delimited protobuf field."""
    return _encode_varint((number << 3) | 2) + _encode_varint(len(body)) + bytes(body)


def _rewrite(data, number: int, change) -> bytes:
    """``data`` with every length-delimited field ``number`` replaced by change(its bytes)."""
    out = bytearray()
    view = memoryview(data)
    for field, wire, value, start, end in _fields(data):
        out += _field(field, change(value)) if field == number and wire == 2 else view[start:end]
    return bytes(out)


def _symbolic_dims(shape, positions: set, prefix: str) -> bytes:
    """A TensorShapeProto whose dims at ``positions`` become named (any size) instead of fixed."""
    out = bytearray()
    view = memoryview(shape)
    position = 0
    for field, wire, _value, start, end in _fields(shape):
        if field == 1 and wire == 2:
            if position in positions:
                out += _field(1, _field(2, f"{prefix}{position}".encode("ascii")))  # Dimension.dim_param
            else:
                out += view[start:end]
            position += 1
        else:
            out += view[start:end]
    return bytes(out)


def any_size(data, inputs: dict, outputs: dict) -> bytes:
    """A copy of a model whose named graph inputs / outputs take any size at the given dim positions (for example
    YuNet's fixed 640 x 640 input: its Reshape nodes use -1, so the graph itself works at any multiple of 32).
    ``inputs`` / ``outputs``: {value name: {dim positions}}."""
    def value_info(table, prefix):
        def change(info):
            name = next((bytes(value).decode("utf-8", "replace") for field, wire, value, *_ in _fields(info)
                         if field == 1 and wire == 2), "")
            if name not in table:
                return bytes(info)
            positions = table[name]
            shape = lambda value: _symbolic_dims(value, positions, f"{prefix}_{name}_")  # noqa: E731
            tensor = lambda value: _rewrite(value, 2, shape)  # noqa: E731 - TypeProto.Tensor.shape = 2
            return _rewrite(info, 2, lambda value: _rewrite(value, 1, tensor))  # ValueInfo.type, TypeProto.tensor
        return change

    def graph(value):
        value = _rewrite(value, 11, value_info(inputs, "in"))  # GraphProto.input
        return _rewrite(value, 12, value_info(outputs, "out"))  # GraphProto.output
    return _rewrite(data, 7, graph)


def _attributes(node) -> dict:
    """{name: (int value or None, ints list)} of a NodeProto's attributes (AttributeProto name = 1, i = 3, ints = 8;
    ints packed or not)."""
    found = {}
    for field, wire, attribute, *_ in _fields(node):
        if field != 5 or wire != 2:
            continue
        name, number, numbers = "", None, []
        for item_field, kind, value, *_ in _fields(attribute):
            if item_field == 1 and kind == 2:
                name = bytes(value).decode("utf-8", "replace")
            elif item_field == 3 and kind == 0:
                number = value
            elif item_field == 8 and kind == 0:
                numbers.append(value)
            elif item_field == 8 and kind == 2:
                index = 0
                while index < len(value):
                    item, index = _varint(value, index)
                    numbers.append(item)
        found[name] = (number, numbers)
    return found


def _edge_pool(node) -> bool:
    """An AveragePool node with ceil_mode = 1, count_include_pad = 1 and no padding (PyTorch's avg_pool with
    ceil_mode=True exports so)."""
    op = next((bytes(value) for field, wire, value, *_ in _fields(node) if field == 4 and wire == 2), b"")
    if op != b"AveragePool":
        return False
    attributes = _attributes(node)
    return (attributes.get("ceil_mode", (0, []))[0] == 1 and attributes.get("count_include_pad", (0, []))[0] == 1
            and not any(attributes.get("pads", (None, []))[1]))


def exact_pools(data) -> bytes:
    """The model with every _edge_pool node's count_include_pad set to 0, else ``data`` itself (nothing to change).

    Question 150 (14 November 2026): with ceil_mode the last window of an AveragePool can reach past the end of the
    input. PyTorch, and ONNX Runtime 1.31.1, divide that window by the values really inside it (74 of a kernel of
    100); onnxruntime-directml 1.24.4 divides by the whole kernel (100), so CAM++'s 52 pools gave other voice prints
    there (cosine 0.04 to 0.34 against 1.31.1's) and the golden interview became one speaker. With no padding,
    count_include_pad = 0 means exactly "the values inside" in every version, so both give the same prints."""
    view = memoryview(data)
    graph = next((value for number, wire, value, *_ in _fields(view) if number == 7 and wire == 2), None)
    if graph is None or not any(field == 1 and wire == 2 and _edge_pool(node)
                                for field, wire, node, *_ in _fields(graph)):
        return data

    def attribute(value):
        name = next((bytes(item) for field, kind, item, *_ in _fields(value) if field == 1 and kind == 2), b"")
        if name != b"count_include_pad":
            return bytes(value)
        out, item_view = bytearray(), memoryview(value)
        for field, kind, _item, start, end in _fields(value):
            out += (_encode_varint(3 << 3) + _encode_varint(0)) if field == 3 and kind == 0 else item_view[start:end]
        return bytes(out)

    def node(value):
        return _rewrite(value, 5, attribute) if _edge_pool(value) else bytes(value)
    return _rewrite(view, 7, lambda value: _rewrite(value, 1, node))


# ----------------------------------------------------------------------------- running a model
class GpuSession:
    """A session on the graphics card. DirectML runs one call at a time per session, so run() takes a lock; every
    other attribute is the session's own (get_inputs, get_outputs, get_providers ...)."""

    def __init__(self, ort_session):
        self.session = ort_session
        self._lock = threading.Lock()

    def run(self, *args, **kwargs):
        with self._lock:
            return self.session.run(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self.session, name)


def _open(ort, path, data, options, providers):
    try:
        return ort.InferenceSession(data, options, providers=providers)
    except Exception as error:  # noqa: BLE001 - onnxruntime's own Fail / InvalidGraph
        text = str(error)
        if "IR version" not in text and "opset" not in text.lower():
            raise RuntimeError(f"ONNX Runtime could not load {Path(path).name}: {text[:300]}") from error
    try:
        return ort.InferenceSession(restamp(data), options, providers=providers)
    except Exception as error:  # noqa: BLE001
        raise RuntimeError(f"ONNX Runtime could not load {Path(path).name}: {str(error)[:300]}") from error


def session(path, threads: int = 0, *, data: bytes | None = None, gpu: bool | None = None):
    """An ONNX Runtime session for a model file (or its bytes, already prepared); a model stamped newer than ONNX
    Runtime accepts is given re-stamped (restamp). Raises RuntimeError when ONNX Runtime cannot run it.

    ``gpu``: None - the graphics card when uses_gpu(path) says so; True / False to choose (a measurement). A session
    that cannot open on the graphics card opens on the CPU (said once per model in the log)."""
    import onnxruntime as ort
    options = ort.SessionOptions()
    options.log_severity_level = 3  # Errors only: its warnings would fill the log.
    if threads:
        options.intra_op_num_threads = int(threads)
    data = exact_pools(Path(path).read_bytes() if data is None else data)  # The same pools in every version.
    provider = gpu_provider() if (uses_gpu(path) if gpu is None else gpu) else ""
    if provider:
        options.enable_mem_pattern = False  # DirectML cannot use either (onnxruntime's DirectML notes).
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        try:
            return GpuSession(_open(ort, path, data, options,
                                    [(provider, PROVIDER_OPTIONS.get(provider, {})), CPU_PROVIDER]))
        except Exception as error:  # noqa: BLE001 - any failure: the CPU runs it
            _fell_back(f"{Path(path).name} on the graphics card", error, "the CPU")
            options = ort.SessionOptions()
            options.log_severity_level = 3
            if threads:
                options.intra_op_num_threads = int(threads)
    return _open(ort, path, data, options, [CPU_PROVIDER])


YUNET_STRIDES = (8, 16, 32)
YUNET_HEADS = ("cls", "obj", "bbox", "kps")


class OrtFaceDetector:
    """YuNet (face_detection_yunet_2023mar) on ONNX Runtime behind cv2.FaceDetectorYN's interface - setInputSize,
    getInputSize, detect(image) -> (1, faces or None), each face [x, y, w, h, 5 landmarks (x, y), score] - with
    OpenCV's own steps (face_detect.cpp): the picture padded to a multiple of 32, the score sqrt(cls * obj) clipped
    to 0..1, boxes and landmarks decoded per stride 8 / 16 / 32, overlapping boxes removed by cv2.dnn.NMSBoxes."""

    runtime = ONNXRUNTIME

    def __init__(self, path, input_size, score_threshold: float = 0.9, nms_threshold: float = 0.3,
                 top_k: int = 5000, *, threads: int = 0):
        data = Path(path).read_bytes()
        names = [f"{head}_{stride}" for head in YUNET_HEADS for stride in YUNET_STRIDES]
        self.session = session(path, threads, data=any_size(data, {"input": {2, 3}}, {name: {1} for name in names}))
        self.input_name = self.session.get_inputs()[0].name
        self.names = [item.name for item in self.session.get_outputs()]
        if sorted(self.names) != sorted(names):
            raise RuntimeError("This is not the YuNet face model Cutroom knows (its outputs differ).")
        self.score_threshold, self.nms_threshold, self.top_k = float(score_threshold), float(nms_threshold), int(top_k)
        self.setInputSize(input_size)

    def setInputSize(self, input_size) -> None:  # noqa: N802 - OpenCV's name
        self.width, self.height = int(input_size[0]), int(input_size[1])
        self.pad_w = ((self.width - 1) // 32 + 1) * 32
        self.pad_h = ((self.height - 1) // 32 + 1) * 32

    def getInputSize(self):  # noqa: N802
        return self.width, self.height

    def raw(self, blob) -> dict:
        """The network's outputs by name for a prepared blob."""
        return dict(zip(self.names, self.session.run(self.names, {self.input_name: blob})))

    def detect(self, image):
        import cv2
        import numpy as np
        if image.shape[1] != self.width or image.shape[0] != self.height:
            raise ValueError(f"The picture is {image.shape[1]} x {image.shape[0]}; the detector was set to "
                             f"{self.width} x {self.height}.")
        padded = cv2.copyMakeBorder(image, 0, self.pad_h - self.height, 0, self.pad_w - self.width,
                                    cv2.BORDER_CONSTANT, value=0)
        outputs = self.raw(cv2.dnn.blobFromImage(padded))
        found = []
        for stride in YUNET_STRIDES:
            columns = self.pad_w // stride
            cls = np.clip(outputs[f"cls_{stride}"].reshape(-1), 0.0, 1.0)
            obj = np.clip(outputs[f"obj_{stride}"].reshape(-1), 0.0, 1.0)
            score = np.sqrt(cls * obj)
            keep = np.nonzero(score >= self.score_threshold)[0]
            if not keep.size:
                continue
            col = (keep % columns).astype(np.float32)
            row = (keep // columns).astype(np.float32)
            box = outputs[f"bbox_{stride}"].reshape(-1, 4)[keep]
            marks = outputs[f"kps_{stride}"].reshape(-1, 10)[keep]
            width = np.exp(box[:, 2]) * np.float32(stride)
            height = np.exp(box[:, 3]) * np.float32(stride)
            face = np.empty((keep.size, 15), np.float32)
            face[:, 0] = (col + box[:, 0]) * np.float32(stride) - width / np.float32(2)
            face[:, 1] = (row + box[:, 1]) * np.float32(stride) - height / np.float32(2)
            face[:, 2], face[:, 3] = width, height
            face[:, 4:14:2] = (marks[:, 0::2] + col[:, None]) * np.float32(stride)
            face[:, 5:14:2] = (marks[:, 1::2] + row[:, None]) * np.float32(stride)
            face[:, 14] = score[keep]
            found.append(face)
        if not found:
            return 1, None
        faces = np.concatenate(found)
        if len(faces) > 1:  # OpenCV's NMS on integer boxes (C++ int(): toward zero), as FaceDetectorYN does.
            boxes = [[int(x), int(y), int(w), int(h)] for x, y, w, h in faces[:, :4].tolist()]
            kept = cv2.dnn.NMSBoxes(boxes, faces[:, 14].tolist(), self.score_threshold, self.nms_threshold, 1.0,
                                    self.top_k)
            faces = faces[np.asarray(kept, dtype=np.int64).reshape(-1)]
        return 1, (faces if len(faces) else None)


def face_detector(path, input_size, score_threshold: float, nms_threshold: float, top_k: int):
    """YuNet in the runtime choice("yunet") names: OrtFaceDetector, or cv2.FaceDetectorYN (also when ONNX Runtime
    cannot run the file)."""
    if choice("yunet") == ONNXRUNTIME:
        try:
            return OrtFaceDetector(path, input_size, score_threshold, nms_threshold, top_k)
        except Exception as error:  # noqa: BLE001 - any failure: OpenCV runs it as before
            _fell_back("yunet", error)
    import cv2
    return cv2.FaceDetectorYN.create(str(path), "", tuple(input_size), score_threshold, nms_threshold, top_k)


def _fell_back(model_id: str, error: Exception, instead: str = "OpenCV") -> None:
    """Say once per model in the log that ONNX Runtime could not run it (OpenCV, or the CPU, runs it)."""
    with _STATE_LOCK:
        failed = _STATE.setdefault("failed", set())
        first = model_id not in failed
        failed.add(model_id)
    if first:
        _LOG.info("ONNX Runtime could not run %s (%s); %s runs it.", model_id, type(error).__name__, instead)


class OrtNet:
    """An ONNX Runtime session behind OpenCV DNN's setInput / forward, so a caller does not change: forward() returns
    the model's first output, as cv2.dnn's forward() returns its last layer's."""

    runtime = ONNXRUNTIME

    def __init__(self, ort_session):
        self.session = ort_session
        self.input_name = ort_session.get_inputs()[0].name
        self.output_name = ort_session.get_outputs()[0].name
        self._blob = None

    def setInput(self, blob) -> None:  # noqa: N802 - OpenCV's name
        import numpy as np
        self._blob = np.ascontiguousarray(blob, dtype=np.float32)

    def forward(self):
        if self._blob is None:
            raise RuntimeError("setInput() was not called.")
        return self.session.run([self.output_name], {self.input_name: self._blob})[0]


def load_net(path, model_id: str):
    """The network for an ONNX model file in the runtime choice() names: OpenCV's cv2.dnn net, or OrtNet. ONNX
    Runtime failing to load the model falls back to OpenCV (said once in the log)."""
    if choice(model_id) == ONNXRUNTIME:
        try:
            return OrtNet(session(path))
        except Exception as error:  # noqa: BLE001 - any failure: OpenCV runs it as before
            _fell_back(model_id, error)
    import cv2
    return cv2.dnn.readNetFromONNX(str(path))


# ----------------------------------------------------------------------------- the measurement (R19)
FACE_FRAME = (640, 360)  # tracking.WORKING_WIDTH: a 16:9 frame as detect_faces gives it to the detector
FACE_SETTINGS = (0.6, 0.3, 5000)  # tracking.FACE_SCORE, its overlap threshold and top_k


def synthetic_pictures(model_id: str, count: int = 6, seed: int = 20261113):
    """The same pictures for both runtimes: noise, a gradient, stripes and flat colours (no photograph). open_nsfw:
    prepared as content_policy.OpenNsfw.score prepares them (its blobs are returned); yunet: 640 x 360 frames."""
    import cv2
    import numpy as np
    rng = np.random.default_rng(seed)
    width, height = FACE_FRAME if model_id == "yunet" else (320, 240)
    pictures = [rng.integers(0, 256, (height, width, 3), dtype=np.uint8)]
    ramp = np.linspace(0, 255, width, dtype=np.float32)
    pictures.append(np.dstack([np.tile(ramp, (height, 1))] * 3).astype(np.uint8))
    stripes = np.zeros((height, width, 3), np.uint8)
    stripes[:, ::16] = (40, 160, 220)
    pictures.append(stripes)
    for colour in ((30, 90, 200), (200, 180, 160), (12, 12, 12)):
        pictures.append(np.full((height, width, 3), colour, np.uint8))
    pictures = pictures[:count]
    if model_id != "open_nsfw":
        return pictures
    blobs = []
    for picture in pictures:
        resized = cv2.resize(picture, (256, 256), interpolation=cv2.INTER_LINEAR)
        crop = resized[16:240, 16:240].astype(np.float32) - np.array([104, 117, 123], np.float32)
        blobs.append(np.ascontiguousarray(crop.transpose(2, 0, 1)[None]))
    return blobs


def face_pictures(paths) -> list:
    """Pictures with faces for the yunet comparison, 640 pixels wide (as detect_faces scales them): each image file,
    and five frames spread over each video file."""
    import cv2
    pictures = []
    for path in paths or []:
        frames = []
        if Path(path).suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp"):
            frames.append(cv2.imread(str(path)))
        else:
            capture = cv2.VideoCapture(str(path))
            total = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            for index in range(5):
                capture.set(cv2.CAP_PROP_POS_FRAMES, max(0, total * (2 * index + 1) // 10))
                ok, frame = capture.read()
                if ok:
                    frames.append(frame)
            capture.release()
        for frame in frames:
            if frame is None:
                continue
            height = max(2, round(frame.shape[0] * 640 / frame.shape[1]) // 2 * 2)
            pictures.append(cv2.resize(frame, (640, height), interpolation=cv2.INTER_AREA))
    return pictures


def _working_set_mb() -> float:
    if os.name != "nt":
        return 0.0
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
    counters = Counters()
    counters.cb = ctypes.sizeof(Counters)
    psapi = ctypes.WinDLL("psapi")
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    kernel = ctypes.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        return 0.0
    return counters.WorkingSetSize / 1024 ** 2


def _timed(calls, runs: int, warmup: int = 3) -> list:
    for _ in range(warmup):
        for call in calls:
            call()
    spent = []
    for _ in range(runs):
        for call in calls:
            started = time.perf_counter()
            call()
            spent.append((time.perf_counter() - started) * 1000)
    return sorted(spent)


def measure_one(model_id: str, runtime: str, path, out_file, *, threads: int = 0, runs: int = 30,
                faces=None) -> dict:
    """One runtime on one model, in this process, the way the app runs it: open_nsfw's network on prepared blobs;
    YuNet as a face detector (cv2.FaceDetectorYN or OrtFaceDetector) on 640 x 360 frames. Returns the time to
    load, the working memory added (an ONNX Runtime row includes its library), the time per run (median and 90th
    percentile); the outputs - open_nsfw's probabilities, YuNet's raw outputs and the faces it found in
    ``faces`` (face_pictures) - go to ``out_file`` (.npz) for compare()."""
    import cv2
    import numpy as np
    cv2.setNumThreads(int(threads) if threads else -1)
    before = _working_set_mb()
    outputs = {}
    if model_id == "open_nsfw":
        blobs = synthetic_pictures(model_id)
        started = time.perf_counter()
        net = cv2.dnn.readNetFromONNX(str(path)) if runtime == OPENCV else OrtNet(session(path, threads))
        load_ms = (time.perf_counter() - started) * 1000

        def run(blob):
            net.setInput(blob)
            return net.forward()
        spent = _timed([lambda blob=blob: run(blob) for blob in blobs], runs)
        for index, blob in enumerate(blobs):
            outputs[f"{index}:prob"] = np.asarray(run(blob), np.float32)
    else:
        frames = synthetic_pictures(model_id)
        score, overlap, top_k = FACE_SETTINGS
        started = time.perf_counter()
        if runtime == OPENCV:
            detector = cv2.FaceDetectorYN.create(str(path), "", FACE_FRAME, score, overlap, top_k)
        else:
            detector = OrtFaceDetector(path, FACE_FRAME, score, overlap, top_k, threads=threads)
        load_ms = (time.perf_counter() - started) * 1000
        spent = _timed([lambda frame=frame: detector.detect(frame) for frame in frames], runs)
        # The raw outputs for the same padded 640 x 384 blobs (OpenCV's own network beside its detector).
        names = [f"{head}_{stride}" for head in YUNET_HEADS for stride in YUNET_STRIDES]
        raw_net = cv2.dnn.readNetFromONNX(str(path)) if runtime == OPENCV else None
        for index, frame in enumerate(frames):
            width, height = FACE_FRAME
            padded = cv2.copyMakeBorder(frame, 0, (height - 1) // 32 * 32 + 32 - height, 0,
                                        (width - 1) // 32 * 32 + 32 - width, cv2.BORDER_CONSTANT, value=0)
            blob = cv2.dnn.blobFromImage(padded)
            if raw_net is not None:
                raw_net.setInput(blob)
                values = dict(zip(names, raw_net.forward(names)))
            else:
                values = detector.raw(blob)
            for name in names:
                outputs[f"{index}:{name}"] = np.asarray(values[name], np.float32)
        for index, picture in enumerate(list(frames) + face_pictures(faces)):
            detector.setInputSize((picture.shape[1], picture.shape[0]))
            _ok, found = detector.detect(picture)
            outputs[f"face:{index}"] = (np.zeros((0, 15), np.float32) if found is None
                                        else np.asarray(found, np.float32))
    np.savez(out_file, **outputs)
    row = {"model": model_id, "runtime": runtime, "threads": threads or "default", "load_ms": round(load_ms, 1),
           "memory_mb": round(_working_set_mb() - before, 1), "median_ms": round(spent[len(spent) // 2], 2),
           "p90_ms": round(spent[int(len(spent) * 0.9)], 2), "runs": len(spent)}
    if model_id == "yunet":
        row["faces_found"] = sum(len(outputs[key]) for key in outputs if key.startswith("face:"))
    return row


def compare(model_id: str, opencv_file, ort_file) -> dict:
    """The largest absolute difference between the two runtimes' outputs for the same inputs: "outputs" (open_nsfw's
    probabilities; YuNet's raw outputs, by name) and, for YuNet, "faces" (every value of every face found; infinity
    when the two found a different number of faces)."""
    import numpy as np
    a, b = np.load(opencv_file), np.load(ort_file)
    worst = {"outputs": 0.0, "faces": 0.0}
    if set(a.files) != set(b.files):
        return {"outputs": float("inf"), "faces": float("inf")}
    for key in a.files:
        left, right = a[key], b[key]
        kind = "faces" if key.startswith("face:") else "outputs"
        if left.shape != right.shape and left.size != right.size:
            worst[kind] = float("inf")
            continue
        if left.size:
            worst[kind] = max(worst[kind], float(np.max(np.abs(left.reshape(-1) - right.reshape(-1)))))
    return worst


def measure(nsfw_path, yunet_path, *, faces=(), threads=(0, 2), runs: int = 30) -> dict:
    """Both runtimes on both models, each run in a process of its own; returns the rows and the verdicts (USE is
    set from them by hand, with the numbers in docs/research/onnx-runtime.md)."""
    import tempfile
    rows, verdicts = [], {}
    with tempfile.TemporaryDirectory() as folder:
        for model_id, path in (("open_nsfw", nsfw_path), ("yunet", yunet_path)):
            by_threads = {}
            for count in threads:
                pair = {}
                for runtime in (OPENCV, ONNXRUNTIME):
                    out = Path(folder) / f"{model_id}-{runtime}-{count}.npz"
                    command = [sys.executable, "-B", "-m", "onnx_runtime", "--measure-one", model_id, runtime,
                               str(path), str(out), str(count), str(runs), *[str(item) for item in faces]]
                    done = proc_guard.run(command, capture_output=True, text=True, timeout=1800,
                                          cwd=str(Path(__file__).resolve().parent))
                    if done.returncode != 0:
                        raise RuntimeError(done.stderr.strip()[-800:])
                    row = json.loads(done.stdout.strip().splitlines()[-1])
                    rows.append(row)
                    pair[runtime] = (row, out)
                difference = compare(model_id, pair[OPENCV][1], pair[ONNXRUNTIME][1])
                faster = pair[ONNXRUNTIME][0]["median_ms"] <= (1 - FASTER_BY) * pair[OPENCV][0]["median_ms"]
                same = difference["outputs"] <= TOLERANCE[model_id] and difference["faces"] <= FACE_TOLERANCE
                by_threads[count or "default"] = {"difference": difference, "faster": faster, "same": same}
            use = ONNXRUNTIME if all(item["faster"] and item["same"] for item in by_threads.values()) else OPENCV
            verdicts[model_id] = {"threads": by_threads, "use": use}
    return {"rows": rows, "verdicts": verdicts}


def _main(argv: list[str]) -> int:
    if argv[:1] == ["--measure-one"]:
        model_id, runtime, path, out, count, runs = argv[1:7]
        print(json.dumps(measure_one(model_id, runtime, path, out, threads=int(count), runs=int(runs),
                                     faces=argv[7:])))
        return 0
    if argv[:1] == ["--measure"] and len(argv) >= 3:
        import onnxruntime
        import cv2
        result = measure(argv[1], argv[2], faces=argv[3:])
        result["versions"] = {"onnxruntime": onnxruntime.__version__, "opencv": cv2.__version__,
                              "python": sys.version.split()[0], "cpu_count": os.cpu_count()}
        print(json.dumps(result, indent=1))
        return 0
    print("python -m onnx_runtime --measure <open_nsfw.onnx> <face_detection_yunet_2023mar.onnx> "
          "[pictures or videos with faces...]")
    return 2


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))


__all__ = ["FACE_TOLERANCE", "GPU_MODELS", "GPU_PROVIDERS", "GpuSession", "ONNXRUNTIME", "OPENCV", "OrtFaceDetector",
           "OrtNet", "TOLERANCE", "USE", "any_size", "available", "choice", "face_detector", "gpu_allowed",
           "gpu_provider", "load_net", "measure", "operators", "restamp", "session", "set_device", "stamps", "uses_gpu"]
