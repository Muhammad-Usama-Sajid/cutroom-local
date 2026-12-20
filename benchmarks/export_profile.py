"""Export speed investigation (owner's request 77): where does an export's time go, stage by stage?

    python benchmarks/export_profile.py [--full] [--out benchmarks/export-profile.json]

Run it on a quiet PC (nothing else working: an earlier export took 670 s alone and 924 s next to a test run).
It uses the "standard" budget fixture (20 s at 1080p: four clips with Basic Color - exposure and saturation -, one
with a scale + rotation Transform, one caption over everything) and, for each variant, exports the same window of
frames with the real export path and times every FFmpeg process it starts:

  exact            the export as it is (Basic Color with saturation runs on geq, a per-pixel expression)
  no_color         without Basic Color          no_transform   without the Transform
  no_caption       without the caption          no_effects     bypass_effects (graphics still drawn)
  fast             the live-playback stand-ins (media_engine.fast_effects) for the whole graph
  threads_N        exact with N filter threads (BACKGROUND_FILTER_THREADS; default min(8, CPUs))
  normal_priority  exact at normal process priority (exports run below normal)
  decode_only      FFmpeg decoding the same source span, no filters, no encoder
  encode_only      x264 with the export's settings on a generated 1080p picture
--full also exports the whole 20 s project once (several minutes on the exact path).
The fast path's difference from the exact one is measured on lossless renders of the same frames.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "benchmarks"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _app():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    import self_test
    self_test._load_fonts()
    return app


@contextmanager
def timed_ffmpeg(records: list):
    """Time every FFmpeg render process the export starts (its own clock, outside the Python work)."""
    import media_engine
    original = media_engine._run_render_locked

    def timed(command, *args, **kwargs):
        started = time.perf_counter()
        try:
            return original(command, *args, **kwargs)
        finally:
            records.append({"seconds": round(time.perf_counter() - started, 3), "arguments": len(command),
                            "filters": sum(1 for part in command if "geq=" in str(part))})
    media_engine._run_render_locked = timed
    try:
        yield
    finally:
        media_engine._run_render_locked = original


def variant_project(project, name: str):
    from project import clone_data
    copy = clone_data(project)
    if name == "no_color":
        for clip in copy.clips:
            clip.effects = [e for e in clip.effects if e.kind != "color"]
    elif name == "no_transform":
        for clip in copy.clips:
            clip.effects = [e for e in clip.effects if e.kind != "transform"]
    elif name == "no_caption":
        graphics = {s.id for s in copy.sources if s.media_type == "Graphic"}
        copy.clips = [c for c in copy.clips if c.source_id not in graphics]
    return copy


def export_window(project, window, out: Path, *, fast=False, bypass=False, threads=None, normal_priority=False,
                  intermediate=False) -> dict:
    import media_engine
    records: list = []
    saved = (media_engine.BACKGROUND_FILTER_THREADS, media_engine.BACKGROUND_LOW_PRIORITY)
    if threads is not None:
        media_engine.BACKGROUND_FILTER_THREADS = threads
    if normal_priority:
        media_engine.BACKGROUND_LOW_PRIORITY = False
    started = time.perf_counter()
    try:
        with timed_ffmpeg(records), (media_engine.fast_effects() if fast else nullcontext()):
            media_engine.render_project(project, out, frame_window=window, overwrite=True, bypass_effects=bypass,
                                        intermediate=intermediate)
    finally:
        media_engine.BACKGROUND_FILTER_THREADS, media_engine.BACKGROUND_LOW_PRIORITY = saved
    total = time.perf_counter() - started
    ffmpeg = sum(r["seconds"] for r in records)
    return {"total_s": round(total, 2), "ffmpeg_s": round(ffmpeg, 2), "python_s": round(total - ffmpeg, 2),
            "processes": len(records), "geq_filters": sum(r["filters"] for r in records)}


def _frames(path: Path, count: int):
    import numpy as np
    from media_engine import discover_tools
    ffmpeg, _ffprobe = discover_tools()
    raw = subprocess.run([ffmpeg, "-v", "error", "-i", str(path), "-frames:v", str(count), "-f", "rawvideo", "-pix_fmt",
                          "rgb24", "-"], capture_output=True, check=True, timeout=600).stdout
    return np.frombuffer(raw, np.uint8)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--out", type=Path, default=REPO / "benchmarks" / "export-profile.json")
    args = parser.parse_args()
    _app()
    import budgets
    import media_engine
    from project_store import load_project
    projects = budgets.make_fixtures()
    project = load_project(projects["standard"])
    rate = float(project.frame_rate)
    windows = {"color+transform (10-11 s)": (int(10 * rate), int(11 * rate)),
               "color only (1-2 s)": (int(1 * rate), int(2 * rate))}
    folder = Path(tempfile.mkdtemp(prefix="cutroom-export-profile-"))
    result = {"cpus": os.cpu_count(), "background_filter_threads": media_engine.BACKGROUND_FILTER_THREADS,
              "frames_per_window": int(rate), "windows": {}, "time": time.strftime("%Y-%m-%d %H:%M:%S")}
    plans = [("exact", {}), ("no_color", {}), ("no_transform", {}), ("no_caption", {}), ("no_effects", {"bypass": True}),
             ("fast", {"fast": True}), ("normal_priority", {"normal_priority": True})]
    plans += [(f"threads_{n}", {"threads": n}) for n in (1, 2, 4, 8) if n <= (os.cpu_count() or 1)]
    for label, window in windows.items():
        rows = {}
        for name, options in plans:
            if label.startswith("color only") and name not in ("exact", "no_color", "fast", "threads_1", "threads_4"):
                continue
            variant = variant_project(project, name)
            runs = [export_window(variant, window, folder / f"{name}.mp4", **options) for _ in range(args.runs)]
            best = min(runs, key=lambda r: r["total_s"])
            best["fps"] = round(int(rate) / best["total_s"], 2)
            rows[name] = best
            print(f"{label:28s} {name:16s} {best['total_s']:7.2f} s total, ffmpeg {best['ffmpeg_s']:7.2f} s, "
                  f"python {best['python_s']:5.2f} s, {best['processes']} process(es), {best['fps']} fps", flush=True)
        result["windows"][label] = rows
    # Decoding and encoding alone.
    from media_engine import discover_tools
    ffmpeg, _ffprobe = discover_tools()
    source = Path(projects["standard"]).with_name("standard-1080p.mp4")
    started = time.perf_counter()
    subprocess.run([ffmpeg, "-v", "error", "-threads", "2", "-ss", "10", "-i", str(source), "-t", "1", "-f", "null", "-"],
                   check=True, capture_output=True, timeout=600)
    result["decode_only_s_per_second_of_1080p"] = round(time.perf_counter() - started, 2)
    started = time.perf_counter()
    subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", f"testsrc2=s=1920x1080:r={rate}:d=2", "-c:v", "libx264",
                    "-preset", "veryfast", "-crf", "18", "-threads", "2", "-pix_fmt", "yuv420p", "-f", "null", "-"],
                   check=True, capture_output=True, timeout=600)
    result["encode_only_s_per_2_seconds_of_1080p"] = round(time.perf_counter() - started, 2)
    print("decode only, 1 s of 1080p:", result["decode_only_s_per_second_of_1080p"], "s; encode only, 2 s:",
          result["encode_only_s_per_2_seconds_of_1080p"], "s", flush=True)
    # How far the fast path is from the exact one (lossless renders, same decode for both).
    import numpy as np
    window = windows["color+transform (10-11 s)"]
    exact = media_engine.render_project(project, folder / "exact.nut", frame_window=window, overwrite=True,
                                        intermediate=True)
    with media_engine.fast_effects():
        fast = media_engine.render_project(project, folder / "fast.nut", frame_window=window, overwrite=True,
                                           intermediate=True)
    a, b = _frames(exact, 30).astype(np.int16), _frames(fast, 30).astype(np.int16)
    difference = np.abs(a[:min(len(a), len(b))] - b[:min(len(a), len(b))])
    result["fast_vs_exact"] = {"max": int(difference.max()), "mean": round(float(difference.mean()), 4),
                               "share_over_1": round(float((difference > 1).mean()), 6)}
    print("fast vs exact (lossless, 30 frames):", result["fast_vs_exact"], flush=True)
    if args.full:
        for name, options in (("exact", {}), ("fast", {"fast": True})):
            started = time.perf_counter()
            records: list = []
            with timed_ffmpeg(records), (media_engine.fast_effects() if options.get("fast") else nullcontext()):
                media_engine.render_project(project, folder / f"full-{name}.mp4", overwrite=True)
            result[f"full_{name}"] = {"total_s": round(time.perf_counter() - started, 1),
                                      "processes": [r["seconds"] for r in records]}
            print(f"full 20 s export, {name}:", result[f"full_{name}"], flush=True)
    args.out.write_text(json.dumps(result, indent=1), encoding="utf-8")
    print("Written", args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
