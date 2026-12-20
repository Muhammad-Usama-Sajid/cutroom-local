"""Performance budgets (owner's performance rule, CONTINUE_BUILD_INSTRUCTIONS.md, 2026-11-06).

Records every budget of the rule on this PC and compares a run with a baseline. A metric more than 5 % worse,
confirmed by a second measurement, is a REGRESSION: it blocks the change until fixed or approved by the owner with
a logged reason.

    python benchmarks/budgets.py --label baseline-2026-11-06                 # full set
    python benchmarks/budgets.py --quick --compare benchmarks/budgets/baseline-2026-11-06.json

Results go to benchmarks/budgets/<label>.json. Every measurement runs in its own Python process on deterministic
fixtures made by FFmpeg (test pictures and tones), so caches never leak between measurements; each process ends
with TerminateProcess, because a Qt Multimedia library can hang while unloading at exit (OWNER_REQUESTS item 65).
Fixtures are made once in %TEMP%/cutroom-budget-fixtures.

Budgets: start-up to a usable window; opening a 1-hour project (900 captions, 120 cuts); paused frame cold / new /
cached at 540p; live playback frame rate and first-frame time at 540p and 1080p; scrub settle and clip-drag
latency; memory (app + FFmpeg children) at idle and during playback; export time of three synthetic golden
projects (until the owner's real golden projects exist) on Export Media's default fast path, and of the short one on
Reference quality (the exact path) - owner's request 77, SPEED_REPORT.md. Each export time includes the content
policy's final check of the written file (as Export Media does since order step 5).
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
from ctypes import wintypes
import inspect
import json
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time

REPO = Path(__file__).resolve().parents[1]
OUT_DIR = REPO / "benchmarks" / "budgets"
FIXTURES = Path(tempfile.gettempdir()) / "cutroom-budget-fixtures"
THRESHOLD = 5.0  # Percent worse that counts as a regression (owner's rule).

# metric -> (unit, "lower" or "higher" is better, budget it belongs to)
METRICS = {
    "startup_s": ("s", "lower", "startup"),
    "open_hour_s": ("s", "lower", "open_hour"),
    "open_hour_first_frame_s": ("s", "lower", "open_hour"),
    "paused_cold_ms": ("ms", "lower", "paused"),
    "paused_new_frame_ms": ("ms", "lower", "paused"),
    "paused_cached_ms": ("ms", "lower", "paused"),
    "live_540p_fps": ("fps", "higher", "live"),
    "live_540p_first_frame_ms": ("ms", "lower", "live"),
    "live_1080p_fps": ("fps", "higher", "live"),
    "live_1080p_first_frame_ms": ("ms", "lower", "live"),
    "scrub_settle_ms": ("ms", "lower", "scrub"),
    "scrub_frames_shown": ("frames", "higher", "scrub"),
    "clip_drag_ms": ("ms", "lower", "drag"),
    "memory_idle_mb": ("MB", "lower", "memory"),
    "memory_playback_peak_mb": ("MB", "lower", "memory"),
    "memory_playback_frames": ("frames", "higher", "memory"),
    "export_talk_s": ("s", "lower", "export"),
    "export_short_s": ("s", "lower", "export"),
    "export_motion_s": ("s", "lower", "export"),
    "export_reference_short_s": ("s", "lower", "export"),  # Reference quality (exact path); the three above are fast.
}
RUNS = {"startup": 5, "open_hour": 3, "paused": 3, "live": 2, "scrub": 3, "drag": 3, "memory": 1, "export": 1}
# Seconds one measurement process may take. Exports use the exact render path: measured 2026-11-06, the 20 s 1080p
# golden talk with Basic Color took more than 10 minutes on this PC.
TIMEOUTS = {"export": 3600}
QUICK = {"startup": 3, "paused": 2, "live": 1, "scrub": 2}
# Small absolute differences are noise, not regressions (timer and scheduler granularity). These floors are for the
# big metrics; a millisecond metric whose baseline is under SMALL_MS gets its own floor (see noise_floor): the 15 ms
# floor hid a 22 -> 37 ms (+67 %) cached frame (review of 8f071be).
NOISE_FLOOR = {"s": 0.02, "ms": 15.0, "fps": 0.5, "MB": 8.0, "frames": 1.0}
SMALL_MS = 50.0            # Below this baseline a ms metric is "small" and gets the floor below.
SMALL_FLOOR_MS = 2.0       # The least floor of a small metric (one timer tick of noise)...
SMALL_FLOOR_FRACTION = 0.1  # ...or this share of its baseline, whichever is larger.


# ----------------------------------------------------------------------------- process memory (Windows API)
class _Counters(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t)]


class _Entry(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                ("szExeFile", ctypes.c_wchar * 260)]


def _working_set_mb(pid: int) -> float:
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x1000 | 0x0010, False, pid)  # QUERY_LIMITED_INFORMATION | VM_READ
    if not handle:
        return 0.0
    try:
        counters = _Counters()
        counters.cb = ctypes.sizeof(_Counters)
        if not ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return 0.0
        return counters.WorkingSetSize / (1024 * 1024)
    finally:
        kernel.CloseHandle(handle)


def process_tree_mb(pid: int | None = None) -> tuple[float, float]:
    """Working set of this process and of all its descendants (FFmpeg workers), in MB."""
    pid = pid or os.getpid()
    kernel = ctypes.windll.kernel32
    snapshot = kernel.CreateToolhelp32Snapshot(0x2, 0)
    parents: dict[int, int] = {}
    try:
        entry = _Entry()
        entry.dwSize = ctypes.sizeof(_Entry)
        ok = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            parents[entry.th32ProcessID] = entry.th32ParentProcessID
            ok = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    descendants, frontier = set(), {pid}
    while frontier:
        frontier = {child for child, parent in parents.items() if parent in frontier and child not in descendants and child != pid}
        descendants |= frontier
    return _working_set_mb(pid), sum(_working_set_mb(child) for child in descendants)


# ----------------------------------------------------------------------------- fixtures
def _ffmpeg(args):
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", *args], check=True, capture_output=True, timeout=900,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def make_fixtures(root: Path = FIXTURES) -> dict:
    """Media and projects for every budget (made once, reused)."""
    root.mkdir(parents=True, exist_ok=True)
    std, talk = root / "standard-1080p.mp4", root / "talk-360p.mp4"
    if not std.exists():
        _ffmpeg(["-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=30:d=20", "-f", "lavfi", "-i",
                 "sine=frequency=440:sample_rate=48000:duration=20", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                 "-g", "60", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(std)])
    if not talk.exists():
        _ffmpeg(["-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=300", "-f", "lavfi", "-i",
                 "sine=frequency=220:sample_rate=48000:duration=300", "-c:v", "libx264", "-preset", "ultrafast", "-g", "60",
                 "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(talk)])
    sys.path.insert(0, str(REPO))
    from effects import Graphic
    from media_engine import probe_media
    from project import Editor, Project
    from project_store import save_project

    def caption(text, **extra):
        return Graphic(kind="text", text=text, x=160, y=860, width=1600, height=140, font_size=56, color="#ffffff",
                       **extra)

    projects = {}

    def build(name, width, height, fill):
        path = root / f"{name}.cutroom"
        if not path.exists():
            project = Project.new()
            project.name = name
            editor = Editor(project)
            editor.set_sequence_settings(width=width, height=height, fps=30)
            fill(editor)
            save_project(editor.project, path)
        projects[name] = str(path)

    def standard(editor):
        source = editor.add_source(probe_media(std))
        for index, in_ms in enumerate((10000, 0, 15000, 5000)):
            clip = editor.add_clip(source, "v1", start_ms=index * 5000, in_ms=in_ms, duration_ms=5000)
            color = editor.add_effect(clip, "color")
            editor.update_effect(clip, color, {"exposure": .1, "saturation": 1.1})
            if index == 2:
                transform = editor.add_effect(clip, "transform")
                editor.update_effect(clip, transform, {"scale": 1.1, "rotation": 2})
        editor.add_graphic(caption("Budget title over the whole sequence"), "v2", 0, 20000)

    def hour(editor):
        source = editor.add_source(probe_media(talk))
        for index in range(120):  # A talk cut into 120 pieces of 30 s (one hour).
            editor.add_clip(source, "v1", start_ms=index * 30000, in_ms=(index * 37000) % 270000, duration_ms=30000)
        for index in range(900):  # 900 captions of 4 s with the spoken-word highlight.
            editor.add_graphic(caption(f"Caption number {index} with a few spoken words", highlight_color="#ffd400"),
                               "v2", index * 4000, 4000, name=f"Caption {index}")

    def short(editor):
        source = editor.add_source(probe_media(std))
        for index in range(3):
            clip = editor.add_clip(source, "v1", start_ms=index * 5000, in_ms=index * 5000, duration_ms=5000)
            transform = editor.add_effect(clip, "transform")
            editor.update_effect(clip, transform, {"scale": 1.8})
        for index in range(4):
            editor.add_graphic(Graphic(kind="text", text="Word pop captions here", x=90, y=1400, width=900, height=160,
                                       font_size=64, color="#ffffff", highlight_color="#ffd400", highlight_animation="pop"),
                               "v2", index * 3750, 3750)

    def motion(editor):
        editor.add_graphic(Graphic(kind="noise", x=0, y=0, width=1920, height=1080, noise_speed=1.0), "v1", 0, 8000)
        editor.add_graphic(Graphic(kind="particles", x=0, y=0, width=1920, height=1080, particle_count=120), "v2", 0, 8000)
        editor.add_graphic(caption("Motion budget"), editor.add_track("Video"), 0, 8000)

    build("standard", 1920, 1080, standard)
    build("hour", 1920, 1080, hour)
    build("golden-short", 1080, 1920, short)
    build("golden-motion", 1920, 1080, motion)
    return projects


# ----------------------------------------------------------------------------- child measurements
def _pump(app, seconds, until=None):
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        app.processEvents()
        if until is not None and until():
            return True
        time.sleep(.003)
    app.processEvents()
    return until() if until is not None else True


def _window(app, data_dir):
    from main_window import MainWindow
    window = MainWindow(data_dir=data_dir, offer_recovery=False)
    window._error = lambda *_args: None
    window.resize(1400, 860)
    window.show()
    app.processEvents()
    return window


def _open(app, window, path):
    window._open_project_path(Path(path))
    _pump(app, 2)
    window._mode = "timeline"


def _paused_ms(app, window, position, limit=60):
    lp = window.live_preview
    window._preview_revision = -1
    window._seek_timeline(position)
    token = window._live_token
    _pump(app, limit, until=lambda: "presented_ms" in lp.metrics.get(token, {}))
    return lp.metrics.get(token, {}).get("presented_ms")


def child(name: str, projects: dict, data_dir: Path) -> dict:
    started = time.perf_counter()
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    sys.path.insert(0, str(REPO))
    os.chdir(REPO)
    from PySide6.QtWidgets import QApplication
    app = QApplication([])
    import ui_theme
    ui_theme.apply_theme(app)
    if name == "startup":
        _window(app, data_dir)
        return {"startup_s": time.perf_counter() - started}
    window = _window(app, data_dir)
    window.live_playback.set_volume(0)
    window.preview.volume.setValue(0)
    if name == "open_hour":
        t0 = time.perf_counter()
        window._open_project_path(Path(projects["hour"]))
        app.processEvents()
        opened = time.perf_counter() - t0
        window._mode = "timeline"
        # Opening does not request a frame by itself; the first click on the timeline does (seek to 0 here).
        first_ms = _paused_ms(app, window, 0)
        return {"open_hour_s": opened,
                "open_hour_first_frame_s": opened + first_ms / 1000 if first_ms is not None else None}
    if name == "paused":
        _open(app, window, projects["standard"])
        window.quality_combo.setCurrentIndex(2)  # 540p
        _pump(app, 30, until=lambda: window.live_preview.job is None)
        return {"paused_cold_ms": _paused_ms(app, window, 2500), "paused_new_frame_ms": _paused_ms(app, window, 12500),
                "paused_cached_ms": _paused_ms(app, window, 12503)}
    if name == "live":
        _open(app, window, projects["standard"])
        result = {}
        for label, index in (("540p", 2), ("1080p", 4)):
            window.quality_combo.setCurrentIndex(index)
            window._seek_timeline(0)
            _pump(app, 1)
            frames = []

            def count(*_args, frames=frames):
                frames.append(time.perf_counter())

            window.live_playback.frameReady.connect(count)  # Beside the window's own handler, which paints.
            t0 = time.perf_counter()
            window.toggle_timeline_play()
            _pump(app, 40, until=lambda: len(frames) >= 1)
            _pump(app, 6)
            window.stop_timeline_play()
            _pump(app, 1)
            window.live_playback.frameReady.disconnect(count)
            if len(frames) > 1:
                result[f"live_{label}_fps"] = (len(frames) - 1) / (frames[-1] - frames[0])
                result[f"live_{label}_first_frame_ms"] = (frames[0] - t0) * 1000
        return result
    if name == "scrub":
        _open(app, window, projects["standard"])
        window.quality_combo.setCurrentIndex(2)
        _paused_ms(app, window, 1000)
        lp = window.live_preview
        presented_before = sum(1 for m in lp.metrics.values() if "presented_ms" in m)
        positions = [2600, 2900, 3300, 3000, 2400, 2200, 2700, 3500, 3900, 3600,
                     3100, 2800, 4100, 4400, 4000, 3700, 2500, 2300, 2650, 3150]
        for index, position in enumerate(positions):
            window._seek_timeline(position)
            _pump(app, (60 + (index * 37) % 90) / 1000)
        last = time.perf_counter()
        token = window._live_token
        _pump(app, 30, until=lambda: "presented_ms" in lp.metrics.get(token, {}))
        settle = (time.perf_counter() - last) * 1000
        shown = sum(1 for m in lp.metrics.values() if "presented_ms" in m) - presented_before
        return {"scrub_settle_ms": settle, "scrub_frames_shown": shown}
    if name == "drag":
        _open(app, window, projects["hour"])
        clip = next(c for c in window.editor.project.clips if c.track_id == "v2" and c.start_ms >= 1_800_000)
        times = []
        for step in range(6):
            current = window.editor.project.clip(clip.id)
            t0 = time.perf_counter()
            window._timeline_move(clip.id, current.start_ms + (500 if step % 2 == 0 else -500), current.track_id)
            app.processEvents()
            times.append((time.perf_counter() - t0) * 1000)
        return {"clip_drag_ms": statistics.median(times[1:])}
    if name == "memory":
        _open(app, window, projects["hour"])
        _pump(app, 4, until=None)
        own, children = process_tree_mb()
        idle = own + children
        _open(app, window, projects["standard"])
        window.quality_combo.setCurrentIndex(2)
        window._seek_timeline(0)
        _pump(app, 1)
        frames = []

        def count(*_args):
            frames.append(time.perf_counter())

        window.live_playback.frameReady.connect(count)
        window.toggle_timeline_play()
        # Sample only once frames arrive: playback (and its FFmpeg processes) must really be running.
        if not _pump(app, 40, until=lambda: len(frames) >= 1):
            return {"memory_idle_mb": idle}
        peak = 0.0
        deadline = time.perf_counter() + 6
        while time.perf_counter() < deadline:
            _pump(app, .25)
            peak = max(peak, sum(process_tree_mb()))
        window.stop_timeline_play()
        window.live_playback.frameReady.disconnect(count)
        return {"memory_idle_mb": idle, "memory_playback_peak_mb": peak, "memory_playback_frames": len(frames)}
    if name == "export":
        import media_engine
        from project_store import load_project
        result = {}
        out = Path(tempfile.mkdtemp(prefix="cutroom-budget-export-"))
        try:
            # Since the content policy (order step 5) Export Media ends with a sampled check of the written file
            # (MainWindow export_work) and the owner waits for it, so the export budget times it too; its share is
            # recorded as export_check_<name>_s. Checkouts from before the policy have no check.
            from content_policy import ContentPolicy
            policy = ContentPolicy(data_dir)
        except ImportError:
            policy = None

        def export(project, target, fast, key):
            if policy is not None and hasattr(policy, "warm"):
                threading.Thread(target=policy.warm, daemon=True).start()  # As Export Media does beside the render.
            written = render_for_budget(media_engine, project, target, fast)
            if policy is not None and written:
                t_check = time.perf_counter()
                policy.check_file(written, media_type="Video", duration_ms=project.duration_ms)
                result[f"export_check_{key}_s"] = time.perf_counter() - t_check
            return written
        for key, project in (("talk", "standard"), ("short", "golden-short"), ("motion", "golden-motion")):
            snapshot = load_project(projects[project])
            t0 = time.perf_counter()
            export(snapshot, out / f"{key}.mp4", True, key)
            result[f"export_{key}_s"] = time.perf_counter() - t0
        # Reference quality (the exact path) on the short golden project, so it cannot get slower either.
        snapshot = load_project(projects["golden-short"])
        t0 = time.perf_counter()
        export(snapshot, out / "reference-short.mp4", False, "reference_short")
        result["export_reference_short_s"] = time.perf_counter() - t0
        return result
    raise ValueError(f"Unknown budget {name}")


def render_for_budget(engine, project, target, fast: bool):
    """The export a budget times. Export Media's default since request 77 is the fast path; an older checkout (the
    alternating confirmation runs the baseline code's budgets.py) has no fast= option, so the same stand-ins are
    switched on around the call there. The option is read from the signature: catching TypeError around the render
    hid real TypeErrors inside it (review of 38f1cdf)."""
    if not fast:
        return engine.render_project(project, target, overwrite=True)
    if "fast" in inspect.signature(engine.render_project).parameters:
        return engine.render_project(project, target, overwrite=True, fast=True)
    with engine.fast_effects():
        return engine.render_project(project, target, overwrite=True)


# ----------------------------------------------------------------------------- orchestration
def run_child(name: str, projects: dict, timeout: float | None = None, script: Path | None = None) -> dict:
    """One measurement in a fresh process; ``script`` is another checkout's budgets.py (the baseline code)."""
    timeout = timeout or TIMEOUTS.get(name, 900)
    data_dir = Path(tempfile.mkdtemp(prefix=f"cutroom-budget-{name}-"))
    out = data_dir / "result.json"
    command = [sys.executable, "-B", str(script or Path(__file__).resolve()), "--child", name, "--projects",
               json.dumps(projects), "--data-dir", str(data_dir), "--result", str(out)]
    try:
        subprocess.run(command, timeout=timeout, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return {"error": f"{name} timed out after {timeout} s"}
    if not out.exists():
        return {"error": f"{name} produced no result"}
    return json.loads(out.read_text(encoding="utf-8"))


def environment() -> dict:
    info = {"python": platform.python_version(), "machine": platform.machine(), "processor": platform.processor(),
            "cores": os.cpu_count()}
    try:
        memory = ctypes.c_ulonglong()
        ctypes.windll.kernel32.GetPhysicallyInstalledSystemMemory(ctypes.byref(memory))
        info["ram_gb"] = round(memory.value / (1024 * 1024), 1)
    except (AttributeError, OSError):
        pass
    try:
        info["commit"] = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"], capture_output=True,
                                        text=True, timeout=20).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(REPO), "status", "--porcelain", "--untracked-files=no"],
                               capture_output=True, text=True, timeout=20).stdout.strip()
        info["uncommitted_changes"] = bool(dirty)
    except OSError:
        pass
    try:
        status = subprocess.run(["powershell", "-NoProfile", "-Command",
                                 "(Get-CimInstance Win32_VideoController).Name -join '; ';"
                                 "(Get-CimInstance -ClassName BatteryStatus -Namespace root/wmi -ErrorAction SilentlyContinue).PowerOnline"],
                                capture_output=True, text=True, timeout=60).stdout.splitlines()
        info["gpu"] = status[0].strip() if status else ""
        info["on_ac_power"] = status[1].strip() if len(status) > 1 else "unknown"
    except OSError:
        pass
    return info


def measure(names, runs: dict, projects: dict, script: Path | None = None) -> dict:
    samples: dict[str, list[float]] = {}
    errors = []
    for name in names:
        for _run in range(runs.get(name, 1)):
            result = run_child(name, projects, script=script)
            if "error" in result:
                errors.append(result["error"])
                continue
            for metric, value in result.items():
                if value is not None:
                    samples.setdefault(metric, []).append(round(float(value), 4))
            print(f"  {name}: {', '.join(f'{k}={v:.4g}' for k, v in result.items() if v is not None)}", flush=True)
    metrics = {metric: {"median": round(statistics.median(values), 4), "runs": values,
                        "unit": METRICS.get(metric, ("", "lower"))[0], "better": METRICS.get(metric, ("", "lower"))[1]}
               for metric, values in samples.items()}
    return {"metrics": metrics, "errors": errors}


def noise_floor(metric: str, base: float) -> float:
    """The absolute difference below which a change of ``metric`` is noise: the unit's floor, except for a
    millisecond metric with a baseline under SMALL_MS, which gets max(SMALL_FLOOR_MS, SMALL_FLOOR_FRACTION of the
    baseline) so that the unit's 15 ms cannot swallow most of a small number."""
    unit, _better, _budget = METRICS[metric]
    if unit == "ms" and abs(base) < SMALL_MS:
        return max(SMALL_FLOOR_MS, SMALL_FLOOR_FRACTION * abs(base))
    return NOISE_FLOOR.get(unit, 0)


def worse_by(metric: str, base: float, current: float) -> float:
    """Percent worse (positive) or better (negative) than the baseline."""
    unit, better, _budget = METRICS[metric]
    if abs(current - base) < noise_floor(metric, base):
        return 0.0
    if base == 0:
        return 0.0
    change = (current - base) / abs(base) * 100
    return change if better == "lower" else -change


ALTERNATING_ROUNDS = 3


def confirm_alternating(budget: str, metric: str, projects: dict, baseline_tree: Path,
                        rounds: int = ALTERNATING_ROUNDS, cache: dict | None = None) -> tuple[float, float] | None:
    """Measure the baseline code (another checkout) and this code in turns, so both see the same PC state; returns
    the two medians. One stored baseline number is not enough on a PC whose first frames vary by up to 2x (measured
    2026-11-06: a cold paused frame took 390-890 ms with the same code).

    One measurement of a budget gives all of its metrics (the four exports come from one run), so the alternating
    runs of a budget are kept in ``cache`` and serve every metric of it: without that, four flagged export metrics
    re-measured all four exports four times (more than three hours on this PC)."""
    runs = cache.get(budget) if cache is not None else None
    if runs is None:
        script = Path(baseline_tree) / "benchmarks" / "budgets.py"
        runs = {"old": {}, "new": {}}
        for _round in range(rounds):
            for side, script_path in (("old", script), ("new", None)):
                values = measure([budget], {budget: RUNS.get(budget, 1)}, projects, script=script_path)["metrics"]
                for name, value in values.items():
                    runs[side].setdefault(name, []).extend(value["runs"])
        if cache is not None:
            cache[budget] = runs
    old, new = runs["old"].get(metric, []), runs["new"].get(metric, [])
    if not old or not new:
        return None
    return statistics.median(old), statistics.median(new)


@contextlib.contextmanager
def baseline_worktree(baseline: dict):
    """The baseline's own code as a temporary git worktree of the commit its JSON records (``environment.commit``,
    measured with no uncommitted changes), removed afterwards; None when that is not possible (no commit recorded,
    a dirty baseline, no git, the commit gone) - the gate then falls back to the second measurement, the weaker
    check that once gave a false regression (OWNER_REQUESTS 81)."""
    env = baseline.get("environment") or {}
    commit = str(env.get("commit") or "").strip()
    folder = None
    if commit and not env.get("uncommitted_changes"):
        folder = Path(tempfile.mkdtemp(prefix="cutroom-baseline-"))
        try:
            made = subprocess.run(["git", "-C", str(REPO), "worktree", "add", "--detach", str(folder), commit],
                                  capture_output=True, text=True, timeout=120)
            if made.returncode != 0 or not (folder / "benchmarks" / "budgets.py").is_file():
                folder = None
        except (OSError, subprocess.SubprocessError):
            folder = None
    try:
        yield folder
    finally:
        if folder is not None:
            try:
                subprocess.run(["git", "-C", str(REPO), "worktree", "remove", "--force", str(folder)],
                               capture_output=True, timeout=120)
            except (OSError, subprocess.SubprocessError):
                pass
            shutil.rmtree(folder, ignore_errors=True)
            try:
                subprocess.run(["git", "-C", str(REPO), "worktree", "prune"], capture_output=True, timeout=60)
            except (OSError, subprocess.SubprocessError):
                pass


def compare(baseline: dict, current: dict, projects: dict, baseline_tree: Path | None = None,
            alternating: dict | None = None) -> tuple[list, list]:
    """``alternating`` (optional) receives the alternating runs per budget, so the result file can show them.

    A slowdown over the threshold is confirmed by alternating runs of the baseline code and this code: with
    ``baseline_tree`` (an override), else a worktree the gate makes itself from the commit the baseline records
    (baseline_worktree); only when neither is possible does a second measurement against the stored number decide.

    A metric the baseline has and a measured budget of this run did not give (live playback gives no frame rate
    when fewer than two frames arrived; memory gives only idle when playback never started) is a MISSING row and
    counts as a regression: skipping it said "ok" for a value nobody saw (review of 8f071be). Budgets this run did
    not measure at all (a quick run against a full baseline) are not missing."""
    rows, regressions = [], []
    alternating = {} if alternating is None else alternating  # budget -> its runs, shared by the budget's metrics
    measured = current.get("runs_per_budget")  # Absent in a hand-made report: then every budget counts as measured.
    slow = [metric for metric, (_unit, _better, _budget) in METRICS.items()
            if metric in baseline["metrics"] and metric in current["metrics"]
            and worse_by(metric, baseline["metrics"][metric]["median"], current["metrics"][metric]["median"]) > THRESHOLD]
    # The baseline's code is checked out once, and only when a metric needs confirming.
    with (contextlib.nullcontext(baseline_tree) if baseline_tree is not None or not slow
          else baseline_worktree(baseline)) as tree:
        rows, regressions = _compare_rows(baseline, current, projects, tree, alternating, measured)
    return rows, regressions


def _compare_rows(baseline, current, projects, baseline_tree, alternating, measured) -> tuple[list, list]:
    rows, regressions = [], []
    for metric, (unit, _better, budget) in METRICS.items():
        if metric not in baseline["metrics"]:
            continue
        if metric not in current["metrics"]:
            if measured is None or budget in measured:
                rows.append((metric, unit, baseline["metrics"][metric]["median"], None, None, "MISSING"))
                regressions.append(metric)
            continue
        base, now = baseline["metrics"][metric]["median"], current["metrics"][metric]["median"]
        change = worse_by(metric, base, now)
        status = "ok"
        if change > THRESHOLD and baseline_tree is not None:
            # Confirm by alternating runs of the baseline code and this code (the robust check).
            pair = confirm_alternating(budget, metric, projects, baseline_tree, cache=alternating)
            if pair is not None and worse_by(metric, *pair) > THRESHOLD:
                status = "REGRESSION"
                regressions.append(metric)
                base, now = pair
            else:
                status = "ok (not confirmed by alternating runs)" if pair else "ok (not confirmed)"
        elif change > THRESHOLD:  # Confirm with a second measurement before calling it a regression.
            again = measure([budget], {budget: max(2, RUNS.get(budget, 1))}, projects)["metrics"].get(metric)
            if again is not None and worse_by(metric, base, again["median"]) > THRESHOLD:
                status = "REGRESSION"
                regressions.append(metric)
                now = again["median"]
            else:
                status = "ok (not confirmed)"
        rows.append((metric, unit, base, now, change, status))
    return rows, regressions


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--label", default=time.strftime("run-%Y%m%d-%H%M%S"))
    parser.add_argument("--quick", action="store_true", help="per-commit subset: startup, paused, live, scrub")
    parser.add_argument("--compare", type=Path, help="baseline JSON to compare with")
    parser.add_argument("--baseline-tree", type=Path,
                        help="a checkout of the baseline commit (an override: by default the gate makes one itself "
                             "from the commit the baseline JSON records); a slowdown is confirmed by alternating runs "
                             "of that code and this code")
    parser.add_argument("--only", nargs="*", help="measure only these budgets")
    parser.add_argument("--child")
    parser.add_argument("--projects")
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--result", type=Path)
    args = parser.parse_args()
    if args.child:
        try:
            result = child(args.child, json.loads(args.projects), args.data_dir)
            args.result.write_text(json.dumps(result), encoding="utf-8")
        finally:
            sys.stdout.flush()
            ctypes.windll.kernel32.TerminateProcess(ctypes.windll.kernel32.GetCurrentProcess(), 0)
        return 0
    print("Fixtures:", FIXTURES, flush=True)
    projects = make_fixtures()
    runs = QUICK if args.quick else RUNS
    names = args.only or list(runs)
    report = {"label": args.label, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "quick": args.quick,
              "environment": environment(), "runs_per_budget": {n: runs.get(n, 1) for n in names}}
    report.update(measure(names, runs, projects))
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    regressions = []
    if args.compare:
        baseline = json.loads(args.compare.read_text(encoding="utf-8"))
        alternating: dict = {}
        rows, regressions = compare(baseline, report, projects, args.baseline_tree, alternating)
        report["comparison"] = {"baseline": baseline.get("label"), "threshold_percent": THRESHOLD,
                                "rows": [{"metric": m, "unit": u, "baseline": b, "current": c,
                                          "worse_percent": None if w is None else round(w, 1), "status": s}
                                         for m, u, b, c, w, s in rows],
                                "regressions": regressions,
                                "alternating": {budget: {side: {metric: {"median": round(statistics.median(values), 4),
                                                                         "runs": values}
                                                                for metric, values in metrics.items()}
                                                         for side, metrics in runs.items()}
                                                for budget, runs in alternating.items()}}
        print(f"\n{'metric':28s} {'baseline':>10s} {'current':>10s} {'worse %':>8s}  status")
        for metric, unit, base, now, change, status in rows:
            if now is None:  # MISSING: the baseline has it, this run gave no value.
                print(f"{metric:28s} {base:>10.4g} {'-':>10s} {'-':>8s}  {status}")
            else:
                print(f"{metric:28s} {base:>10.4g} {now:>10.4g} {change:>8.1f}  {status}")
    path = OUT_DIR / f"{args.label}.json"
    path.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print("\nWritten", path)
    if report["errors"]:
        print("Errors:", *report["errors"], sep="\n  ")
    return 1 if regressions or report["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
