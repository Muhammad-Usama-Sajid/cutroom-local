"""Content policy (owner's Build Addendum r3 section 8; OWNER_REQUESTS 66, 68): Cutroom does not edit, generate or
export nude or sexually explicit content. It is a product rule, enforced locally, with no setting to turn it off.

    import     sampled frames of every video and every image are classified; the verdict is cached per file
    blocked    score >= BLOCK_AT: the file is not imported (a clear message says why), and if it is already in a
               project it cannot be placed on the timeline (Editor.content_gate) or exported
    held       score >= HOLD_AT: imported but held - the owner confirms it before it can be used (normal footage such
               as sportswear or a medical diagram can score in between); a confirmation is logged as a disputed
               result (an issue report) so the thresholds can be tuned
    export     a final sampled check of the rendered file before the export is reported complete
    generated  check_image() for templates, generative extensions and Asset Hub results (as they are built)

The classifier is Yahoo's open_nsfw (BSD 2-clause; DEPENDENCIES.md), converted from the official Caffe weights to
ONNX and run with OpenCV's DNN (about 30 ms per picture on the owner's PC); it is loaded only when first needed.
Tests use mocked scores only: no explicit material is ever stored in the repository or the Self-Test media.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import subprocess
import threading
import time

import proc_guard

BLOCK_AT = 0.85   # open_nsfw guidance: above 0.8 explicit with high probability, below 0.2 safe.
HOLD_AT = 0.60
MODEL_FILE = "open_nsfw.onnx"
MODEL_SHA256 = "2683163e84791ca4ca1f900304fd63f9a27bb92dabcfb85a17dafa033dbcaf4f"
MAX_SAMPLES = 30  # Frames sampled from a video (evenly spread; at least one every 20 s up to 10 minutes).
ONE_PASS_MS = 60_000  # Up to a minute, all samples come from one decoding pass; longer files seek to each sample.
# Video samples skip decoding the frames no other frame refers to (always safe for the frames that remain): measured
# 2026-11-06 on the golden exports, 44 % less sampling time for the 15 s Short and 32 % for the 20 s talk. A file
# whose decoder then gives fewer pictures than asked for (a stream of only non-reference frames) is decoded fully.
SKIP_NONREF = ["-skip_frame", "noref"]
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_LOCK = threading.Lock()


class PolicyError(ValueError):
    """A refusal by the content policy (a ValueError, so every editing path shows it as a normal refusal)."""


@dataclass
class Verdict:
    status: str           # "ok", "held", "confirmed", "blocked"
    score: float          # the highest sampled score, 0..1
    at_ms: int = 0        # where it was found (videos)
    samples: int = 0
    model: str = "open_nsfw"
    checked: str = ""

    @property
    def usable(self) -> bool:
        return self.status in ("ok", "confirmed")


def status_for(score: float) -> str:
    return "blocked" if score >= BLOCK_AT else "held" if score >= HOLD_AT else "ok"


def default_models_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Cutroom Local" / "models"


class OpenNsfw:
    """open_nsfw on OpenCV's DNN: a picture (BGR, any size) -> the probability that it is explicit."""

    def __init__(self, models_dir: Path | None = None):
        self.path = Path(models_dir or default_models_dir()) / "open_nsfw" / MODEL_FILE
        self._net = None
        # One network serves every thread (the project-open check, imports, the export check): setInput and forward
        # of two threads must not interleave, or a score belongs to another thread's picture.
        self._lock = threading.Lock()

    def available(self) -> bool:
        return self.path.is_file()

    def _load(self):
        with self._lock:
            if self._net is None:
                if not self.path.is_file():
                    raise PolicyError("The content check model is missing (models/open_nsfw/open_nsfw.onnx). "
                                      "Reinstall Cutroom or restore the models folder.")
                digest = hashlib.sha256(self.path.read_bytes()).hexdigest()
                if digest != MODEL_SHA256:
                    raise PolicyError("The content check model file is damaged (its checksum does not match).")
                import onnx_runtime  # OpenCV's DNN: ONNX Runtime was measured no faster here (R19).
                self._net = onnx_runtime.load_net(self.path, "open_nsfw")
            return self._net

    def release(self) -> None:
        """Drop the network (about 30 MB with its buffers, measured 2026-11-06); the next check loads it again
        (about 0.3 s, on a worker thread or beside an export's render)."""
        with self._lock:
            self._net = None

    def score(self, picture) -> float:
        import cv2
        import numpy as np
        net = self._load()
        resized = cv2.resize(picture, (256, 256), interpolation=cv2.INTER_LINEAR)
        crop = resized[16:240, 16:240].astype(np.float32) - np.array([104, 117, 123], np.float32)
        with self._lock:
            net.setInput(crop.transpose(2, 0, 1)[None])
            return float(net.forward().reshape(-1)[1])


def _ffmpeg() -> str:
    try:
        from media_engine import discover_tools
        return discover_tools()[0]
    except Exception:  # noqa: BLE001 - tests and tools without the engine
        return "ffmpeg"


def sample_frames(path: Path, duration_ms: int | None, still: bool):
    """(time ms, BGR picture 256x256) pairs spread over the file; one for a still picture."""
    import numpy as np
    ffmpeg = _ffmpeg()
    if still or not duration_ms:
        times = [0]
    else:
        count = max(6, min(MAX_SAMPLES, duration_ms // 20000 + 6))
        times = [round(duration_ms * (index + 0.5) / count) for index in range(count)]
    size = 256 * 256 * 3
    if not still and duration_ms and duration_ms <= ONE_PASS_MS:
        # Short files: every sample in ONE decoding pass (one FFmpeg start instead of one per sample).
        rate = len(times) / (duration_ms / 1000)

        def one_pass(skip: list) -> list:
            command = [ffmpeg, "-v", "error", *skip, "-i", str(path), "-vf", f"fps={rate!r},scale=256:256",
                       "-frames:v", str(len(times)), "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
            raw = proc_guard.run(command, capture_output=True, timeout=300, creationflags=_NO_WINDOW).stdout
            return [raw[offset:offset + size] for offset in range(0, len(raw) - size + 1, size)]
        frames = one_pass(SKIP_NONREF)
        if len(frames) < len(times):
            frames = one_pass([])  # Fewer pictures than asked for: decode every frame (see SKIP_NONREF).
        return [(round(index * 1000 / rate), np.frombuffer(frame, np.uint8).reshape(256, 256, 3))
                for index, frame in enumerate(frames)]
    samples = []
    for at_ms in times:
        def one_frame(skip: list) -> bytes:
            command = [ffmpeg, "-v", "error", *([] if still else ["-ss", f"{at_ms / 1000:.3f}"]), *skip, "-i",
                       str(path), "-frames:v", "1", "-vf", "scale=256:256", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
            return proc_guard.run(command, capture_output=True, timeout=120, creationflags=_NO_WINDOW).stdout
        raw = one_frame([] if still else SKIP_NONREF)
        if len(raw) != size and not still:
            raw = one_frame([])
        if len(raw) == size:
            samples.append((at_ms, np.frombuffer(raw, np.uint8).reshape(256, 256, 3)))
    return samples


class ContentPolicy:
    """Verdicts per file (cached in <data>/content_policy.json by path, size and modification time)."""

    def __init__(self, data_dir: Path | str, classifier=None, models_dir: Path | None = None):
        self.data_dir = Path(data_dir)
        self.cache_path = self.data_dir / "content_policy.json"
        self.classifier = classifier or OpenNsfw(models_dir)
        self._cache: dict | None = None
        self._active = 0  # Checks running now (batch); the model is released when the last one ends.
        self._active_lock = threading.Lock()

    @contextmanager
    def batch(self):
        """Checks inside keep one loaded model; when the last running batch ends, the model is released, so an idle
        Cutroom does not keep it in memory (the full budget run after steps 5-9 found +70 MB at idle)."""
        with self._active_lock:
            self._active += 1
        try:
            yield self
        finally:
            with self._active_lock:
                self._active -= 1
                idle = self._active == 0
            if idle:
                release = getattr(self.classifier, "release", None)
                if release is not None:
                    release()

    # ----- cache
    @staticmethod
    def key(path) -> str:
        path = Path(path)
        try:
            stat = path.stat()
            return f"{os.path.normcase(str(path.resolve()))}|{stat.st_size}|{stat.st_mtime_ns}"
        except OSError:
            return f"{os.path.normcase(str(path))}|missing"

    def _load(self) -> dict:
        if self._cache is None:
            try:
                self._cache = json.loads(self.cache_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._cache = {}
        return self._cache

    def _save(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        temporary = self.cache_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self._load(), indent=1), encoding="utf-8")
        os.replace(temporary, self.cache_path)

    def warm(self) -> None:
        """Load the classifier ahead of a check (Export Media starts this beside the render, so the final check does
        not wait for the model). A missing or damaged model is reported by the check itself, not here."""
        load = getattr(self.classifier, "_load", None)
        if load is None:
            return
        try:
            load()
        except Exception:  # noqa: BLE001 - check_file raises the clear PolicyError when it runs
            pass

    def verdict(self, path) -> Verdict | None:
        with _LOCK:
            entry = self._load().get(self.key(path))
        return Verdict(**entry) if entry else None

    # ----- checking
    def check_image(self, picture) -> Verdict:
        """A generated or downloaded picture (BGR array) before it is saved or used."""
        score = self.classifier.score(picture)
        return Verdict(status_for(score), round(score, 4), 0, 1, checked=time.strftime("%Y-%m-%d %H:%M:%S"))

    def check_file(self, path, *, media_type: str | None = None, duration_ms: int | None = None) -> Verdict:
        cached = self.verdict(path)
        if cached is not None:
            return cached
        still = media_type == "Image" or Path(path).suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp",
                                                                        ".tif", ".tiff", ".gif")
        if media_type == "Audio":
            verdict = Verdict("ok", 0.0, 0, 0, checked=time.strftime("%Y-%m-%d %H:%M:%S"))
        else:
            best_score, best_at, count = 0.0, 0, 0
            with self.batch():
                for at_ms, picture in sample_frames(Path(path), duration_ms, still):
                    count += 1
                    score = self.classifier.score(picture)
                    if score > best_score:
                        best_score, best_at = score, at_ms
            verdict = Verdict(status_for(best_score), round(best_score, 4), best_at, count,
                              checked=time.strftime("%Y-%m-%d %H:%M:%S"))
        with _LOCK:
            self._load()[self.key(path)] = asdict(verdict)
            self._save()
        return verdict

    def confirm(self, path) -> Verdict:
        """The owner confirms a HELD file is fine. Blocked files cannot be confirmed. Logged as a disputed result."""
        verdict = self.verdict(path)
        if verdict is None or verdict.status not in ("held", "confirmed"):
            raise PolicyError("Only a file held by the content check can be confirmed.")
        verdict.status = "confirmed"
        with _LOCK:
            self._load()[self.key(path)] = asdict(verdict)
            self._save()
        try:
            from issue_reports import IssueReports
            IssueReports(self.data_dir).report(
                category="model", title="Content check: the owner confirmed a held file", severity="info",
                where="content policy", what_ran={"file": str(path), "score": verdict.score, "at_ms": verdict.at_ms},
                what_happened={"thresholds": {"hold": HOLD_AT, "block": BLOCK_AT}},
                next_step="A disputed result: use it to tune HOLD_AT (content_policy.py) if they repeat.")
        except Exception:  # noqa: BLE001 - the confirmation itself already counts
            pass
        return verdict

    def gate(self, source) -> None:
        """Editor.content_gate: refuse a change that puts a blocked or unconfirmed held file on the timeline."""
        path = getattr(source, "path", "")
        graphic = getattr(source, "graphic", None)
        if graphic is not None and getattr(graphic, "kind", "") == "image":
            path = graphic.text  # A picture graphic (Brand Kit watermark) names its file in the graphic itself.
        elif getattr(source, "media_type", "") in ("Graphic", "Audio"):
            return
        if not path:
            return
        verdict = self.verdict(path)
        if verdict is None or verdict.usable:
            return
        name = getattr(source, "name", "") or Path(path).name
        if verdict.status == "blocked":
            raise PolicyError(f"{name} cannot be used: Cutroom does not edit nude or sexually explicit content "
                              "(content policy).")
        raise PolicyError(f"{name} is held by the content check until you confirm it: select it in the Media Bin, "
                          "look at it, then File > Confirm Held Media Content.")


__all__ = ["BLOCK_AT", "HOLD_AT", "ContentPolicy", "OpenNsfw", "PolicyError", "Verdict", "status_for"]
