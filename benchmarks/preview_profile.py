"""Run with: python -B -m benchmarks.preview_profile --source path.mp4 --playback.

Produces local JSON measurements, never changes the source and cleans all render
outputs. Playback profiling is opt-in because expensive effects can take time.
This is an engineering benchmark, not a visible or audible acceptance test.
"""

import argparse
from copy import deepcopy
from contextlib import nullcontext
import contextlib
import hashlib
import json
import io
import math
import os
from pathlib import Path
import platform
import statistics
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QImage

from canvas_view import CanvasView
from effects import Keyframe, new_effect
from live_preview import LivePreview
import media_engine as engine
from project import Clip, Marker, Project


def profile(source_path, *, repeats=3, heights=(120, 360), playback=False, reference_color=False, extended=False,
            independent_color=False):
    app = QApplication.instance() or QApplication([])
    source_path = Path(source_path)
    with source_path.open("rb") as stream:
        original_hash = hashlib.file_digest(stream, "sha256").hexdigest()
    source = engine.probe_media(source_path)
    if source.media_type != "Video" or not source.has_video:
        raise ValueError("Profile a video source.")
    project = Project.new("Preview profile")
    project.width, project.height, project.fps = source.width, source.height, 30
    duration = min(2000, source.duration_ms)
    source_in = min(30000, source.duration_ms - duration)
    project.sources = [source]
    project.clips = [Clip("picture", source.id, "v1", 0, source_in, duration)]
    position = min(700, duration - 1)
    process_times, graph_times = [], []
    original_run, original_build = engine._run_render, engine._build_graph

    def timed_run(*args, **kwargs):
        start = time.perf_counter()
        try:
            return original_run(*args, **kwargs)
        finally:
            process_times.append((time.perf_counter() - start) * 1000)

    def timed_build(*args, **kwargs):
        start = time.perf_counter()
        try:
            return original_build(*args, **kwargs)
        finally:
            graph_times.append((time.perf_counter() - start) * 1000)

    def median(values):
        return round(statistics.median(values), 2)

    report = {"platform": platform.platform(), "python": platform.python_version(),
              "renderer_cache_version": engine.RENDER_CACHE_VERSION,
              "reference_color": reference_color,
              "color_saturation": 1 if independent_color else .8,
              "cpu_count": os.cpu_count(), "repeats": repeats,
              "source": {"width": source.width, "height": source.height,
                         "duration_ms": source.duration_ms, "fps": source.fps},
              "paused": [], "live": []}
    scratch = Path(tempfile.gettempdir()) / "opencode"
    with tempfile.TemporaryDirectory(prefix="cutroom-profile-", dir=scratch if scratch.is_dir() else None) as directory:
        root = Path(directory)
        with (patch("media_engine._native_color_filters", return_value=None) if reference_color else nullcontext()), patch("media_engine._run_render", side_effect=timed_run), patch(
                "media_engine._build_graph", side_effect=timed_build):
            cases = [("plain", ()), ("blur", ("blur",)), ("color", ("color",)), ("transform", ("transform",))]
            if extended:
                cases += [("animated_transform", ("transform",)), ("two_layers", ("blur", "color", "transform"))]
            cases += [("combined", ("blur", "color", "transform"))]
            for name, kinds in cases:
                project.clips = project.clips[:1]
                project.clips[0].effects = []
                for kind in kinds:
                    effect = new_effect(kind)
                    effect.params.update({"radius": 5} if kind == "blur" else
                                         {"exposure": -0.25, "saturation": 1 if independent_color else 0.8} if kind == "color" else
                                         {"scale": 1.05, "rotation": 3})
                    project.clips[0].effects.append(effect)
                if name == "animated_transform":
                    project.clips[0].effects[0].keyframes["rotation"] = [Keyframe(0, 0), Keyframe(duration, 15)]
                if name == "two_layers":
                    second = deepcopy(project.clips[0])
                    second.id, second.track_id = "overlay", "v2"
                    second.effects[-1].params["opacity"] = .5
                    project.clips.append(second)
                for height in heights:
                    walls, processes, graphs = [], [], []
                    for index in range(repeats):
                        start = time.perf_counter()
                        engine.render_frame(project, position, root / f"{name}-{height}-{index}.png", height=height)
                        walls.append((time.perf_counter() - start) * 1000)
                        processes.append(process_times[-1])
                        graphs.append(graph_times[-1])
                    report["paused"].append({"case": name, "height": height, "wall_ms": median(walls),
                                             "ffmpeg_ms": median(processes), "graph_ms": median(graphs)})
            live = LivePreview(root / "frames")
            canvas = CanvasView()
            canvas.resize(640, 480)
            canvas.show()
            canvas.framePresented.connect(live.mark_presented)
            live.frameReady.connect(lambda path, token, elapsed: canvas.set_image(QImage(path), token))
            ready, errors = [], []
            live.frameReady.connect(lambda path, token, elapsed: ready.append(elapsed))
            live.failed.connect(lambda message, token: errors.append(message))

            def request(name, snapshot, target):
                calls = len(process_times)
                count = len(ready)
                live.request(snapshot, target, height=heights[-1], delay_ms=0)
                deadline = time.perf_counter() + 60
                while live.job or live.pending is not None or live.timer.isActive():
                    app.processEvents()
                    time.sleep(0.002)
                    if time.perf_counter() > deadline:
                        raise RuntimeError("Paused preview timed out.")
                app.processEvents()
                if errors or len(ready) != count + 1:
                    raise RuntimeError(str(errors or "No paused frame was presented."))
                deadline = time.perf_counter() + 5
                while "presented_ms" not in live.metrics[live.generation] and time.perf_counter() < deadline:
                    app.processEvents()
                    time.sleep(.001)
                report["live"].append({"case": name, "elapsed_ms": round(ready[-1], 2),
                                      "processes": len(process_times) - calls,
                                      **{k: round(v, 2) if isinstance(v, float) else v
                                         for k, v in live.metrics[live.generation].items() if k != "requested_at"}})

            try:
                request("cold", project, position)
                request("exact_cache_hit", project, position)
                request("same_frame_different_ms", project, min(position + 1, duration - 1))
                audio = deepcopy(project)
                audio.clips[0].audio_gain_db = -3.0
                request("audio_only_edit", audio, position)
                marked = deepcopy(project)
                marked.markers = [Marker("note", position, "Review note")]
                request("marker_only_edit", marked, position)
                for index in range(30):
                    request("warm_presentation", marked, position + index % 2)
                warm = [r["presented_ms"] for r in report["live"] if r["case"] == "warm_presentation"]
                report["warm_presentation"] = {"platform": app.platformName(), "samples": len(warm),
                    "p50_ms": median(warm), "p95_ms": round(sorted(warm)[math.ceil(.95*len(warm))-1], 2)}
                report["cache_hit_ratio"] = sum(r["processes"] == 0 for r in report["live"]) / len(report["live"])
                if playback:
                    runs = []
                    for index in range(repeats):
                        start = time.perf_counter()
                        engine.render_project(project, root / f"combined-playback-{index}.mp4", height=heights[-1])
                        runs.append(round((time.perf_counter() - start) * 1000, 2))
                    report["combined_playback_runs_ms"] = runs
                    report["combined_playback_ms"] = median(runs)
            finally:
                live.stop()
                canvas.close()
                app.processEvents()
    with source_path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != original_hash:
            raise AssertionError("Source media changed during profiling.")
    report["source_unchanged"] = True
    return report


def sync_profile(minutes):
    """Reuse the source-relative test fixture; never invent another time model."""
    from tests.test_timing_safety import TimingSafetyTests
    case = TimingSafetyTests("test_fractional_export_rate_and_timed_flash_audio_markers")
    case.duration_seconds = minutes * 60
    captured, status = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(captured):
        result = unittest.TextTestRunner(stream=status).run(unittest.TestSuite([case]))
    if not result.wasSuccessful():
        raise RuntimeError(status.getvalue() + captured.getvalue())
    return {"method": "Synthetic 96x64; same fixture and source-relative PTS/audio-onset checks as the short test. Not real dialogue or visible/audible acceptance.",
            "checks": [json.loads(line.split(" ", 1)[1]) for line in captured.getvalue().splitlines()
                       if line.startswith("FRACTIONAL_SYNC ")]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--height", type=int, nargs="+", default=[120, 360])
    parser.add_argument("--playback", action="store_true")
    parser.add_argument("--reference-color", action="store_true", help="Use retained expression color fallback for comparison")
    parser.add_argument("--compare-color", action="store_true", help="Sequential reference/native comparison with identical settings")
    parser.add_argument("--extended", action="store_true", help="Also profile animated geometry and two layers")
    parser.add_argument("--independent-color", action="store_true", help="Use saturation 1 to measure the exact channel LUT path")
    parser.add_argument("--sync-minutes", type=int, default=0, help="Also run 1..10 minute source-relative CFR/VFR sync fixtures")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not 1 <= args.repeats <= 20 or any(height < 2 or height % 2 for height in args.height):
        parser.error("Use 1..20 repeats and positive even preview heights.")
    if args.sync_minutes and not 1 <= args.sync_minutes <= 10:
        parser.error("Use 1..10 sync minutes (bounded to this machine's memory budget).")
    options = dict(repeats=args.repeats, heights=args.height, playback=args.playback, extended=args.extended,
                   independent_color=args.independent_color)
    report = ({"reference": profile(args.source, reference_color=True, **options),
               "native": profile(args.source, **options)} if args.compare_color else
              profile(args.source, reference_color=args.reference_color, **options))
    if args.sync_minutes:
        report = {"performance": report, "sync": sync_profile(args.sync_minutes)}
    result = json.dumps(report, indent=2)
    if args.output:
        with args.output.open("x", encoding="utf-8") as output:
            output.write(result + "\n")
    print(result)
