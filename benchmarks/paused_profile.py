"""Paused-frame speed investigation (order of work step 8, "instant paused frames"): where does a paused frame's
time go, stage by stage?

    python benchmarks/paused_profile.py [--height 540] [--runs 3] [--out benchmarks/paused-profile.json]

Run it on a quiet PC. It uses the "standard" budget fixture (20 s at 1080p, H.264 with a keyframe every 60 frames:
four clips with Basic Color - exposure and saturation -, one with a scale + rotation Transform, one caption over
everything) and renders paused frames the way the monitor does (media_engine.render_frame), timing:

  total            render_frame from call to PNG on disk
  ffmpeg           the FFmpeg process alone (start, open, seek, decode, filters, PNG encode, write)
  python           total minus ffmpeg (snapshot, timebase check, rasters, graph building, files)
  startup          an FFmpeg process that opens nothing (lavfi colour, one frame, null output)
  no_effects       render_frame with effects bypassed (decode + composition + PNG)
  raw_output       the same FFmpeg command writing raw pixels to a pipe instead of a PNG file
  fast_effects     the frame with the live-playback stand-ins (what scrubbing could show first)
  decode_seek      FFmpeg seeking and decoding the source to the frame, no filters (null output)

Positions: a first frame (cold caches), a new frame 10 s later, the next frame (one scrub step), and one 0.5 s back.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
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
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _app():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    import self_test
    self_test._load_fonts()
    return app


@contextmanager
def captured_ffmpeg(records: list):
    """Time the FFmpeg process render_frame starts and keep its command."""
    import media_engine
    original = media_engine._run_render

    def timed(command, *args, **kwargs):
        command = list(command)
        index = command.index("-/filter_complex") + 1
        kept = Path(tempfile.gettempdir()) / f"cutroom-paused-profile-{os.getpid()}-{len(records)}.filters"
        kept.write_bytes(Path(command[index]).read_bytes())  # render_frame deletes its own copy afterwards.
        inputs = [i + 1 for i, item in enumerate(command) if item == "-i" and Path(command[i + 1]).suffix == ".nut"]
        started = time.perf_counter()
        try:
            return original(command, *args, **kwargs)
        finally:
            seconds = time.perf_counter() - started
            replay = list(command)
            replay[index] = str(kept)
            records.append({"seconds": seconds, "command": replay, "decoded_inputs": len(inputs)})
    media_engine._run_render = timed
    try:
        yield
    finally:
        media_engine._run_render = original


def _wall(command: list) -> float:
    started = time.perf_counter()
    subprocess.run(command, check=True, capture_output=True, timeout=300, creationflags=NO_WINDOW)
    return time.perf_counter() - started


def _frame(project, position, folder: Path, height: int, *, bypass=False, fast=False) -> tuple[float, dict]:
    import media_engine
    records: list = []
    target = folder / f"frame-{time.perf_counter_ns()}.png"
    context = media_engine.fast_effects() if fast else _null()
    started = time.perf_counter()
    with captured_ffmpeg(records), context:
        media_engine.render_frame(project, position, target, height=height, bypass_effects=bypass, overwrite=True)
    total = time.perf_counter() - started
    return total, records[-1] if records else {}


@contextmanager
def _null():
    yield


def _raw_variant(command: list) -> list:
    """The captured paused-frame command, writing raw RGB to a pipe instead of a PNG file."""
    out = list(command)
    index = out.index("-c:v")
    del out[index:index + 2]
    out = [item for item in out if item not in ("-progress", "pipe:1", "-stats_period", "0.1", "-nostats")]
    out[-1:] = ["-f", "rawvideo", "pipe:1"]
    return out


def _decode_variant(command: list) -> list:
    """Only the inputs of the captured command (seeks included), decoding to the frame with no filters."""
    from media_engine import discover_tools
    ffmpeg, _ffprobe = discover_tools()
    inputs = command[command.index("-filter_complex_threads") + 2:command.index("-/filter_complex")]
    start = 0
    for index, item in enumerate(inputs):
        if item == "-i":
            if not inputs[index + 1].lower().endswith(".png"):  # The first video input with its own options.
                options = inputs[start:index + 2]
                seek = float(options[options.index("-ss") + 1]) if "-ss" in options else 0.0
                # Decode from the keyframe before the seek point up to the frame itself (original timestamps).
                return [ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-copyts", *options,
                        "-vf", f"select='gte(t,{seek - 0.001:.3f})'", "-frames:v", "1", "-f", "null", "-"]
            start = index + 2
    return []


def profile(height: int, runs: int) -> dict:
    _app()
    from budgets import make_fixtures
    from media_engine import discover_tools
    from project_store import load_project
    import media_engine
    projects = make_fixtures()
    project = load_project(projects["standard"])
    ffmpeg, _ffprobe = discover_tools()
    raster_cache = tempfile.TemporaryDirectory(prefix="cutroom-paused-rasters-")
    media_engine.RASTER_CACHE_DIR = Path(raster_cache.name)  # As the app does: caption rasters are reused.
    result = {"height": height, "runs": runs, "positions": {}, "machine": os.environ.get("COMPUTERNAME", "")}
    startup = [_wall([ffmpeg, "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=s=16x16:d=0.04",
                      "-frames:v", "1", "-f", "null", "-"]) for _ in range(runs)]
    result["startup_ms"] = round(statistics.median(startup) * 1000, 1)
    with tempfile.TemporaryDirectory(prefix="cutroom-paused-profile-") as folder:
        folder = Path(folder)
        for label, position in (("first", 2500), ("new", 12500), ("next_frame", 12533), ("back", 12000)):
            rows = {"total": [], "ffmpeg": [], "python": [], "no_effects": [], "raw_output": [], "fast_effects": [],
                    "decode_seek": []}
            for _run in range(runs):
                total, record = _frame(project, position, folder, height)
                rows["total"].append(total)
                rows["ffmpeg"].append(record.get("seconds", 0.0))
                rows["python"].append(total - record.get("seconds", 0.0))
                rows["no_effects"].append(_frame(project, position, folder, height, bypass=True)[0])
                rows["fast_effects"].append(_frame(project, position, folder, height, fast=True)[0])
                if record.get("command") and not record.get("decoded_inputs"):  # Decoded frames are gone by now.
                    rows["raw_output"].append(_wall(_raw_variant(record["command"])))
                    decode = _decode_variant(record["command"])
                    if decode:
                        rows["decode_seek"].append(_wall(decode))
            result["positions"][label] = {key: round(statistics.median(values) * 1000, 1)
                                          for key, values in rows.items() if values}
            print(label, result["positions"][label], flush=True)
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--height", type=int, default=540)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--decoder", choices=("on", "off"), default="on",
                        help="the persistent decoder (frame_server.py) on or off")
    args = parser.parse_args(argv)
    import frame_server
    frame_server.ENABLED = args.decoder == "on"
    result = profile(args.height, args.runs)
    text = json.dumps(result, indent=1)
    print(text)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
