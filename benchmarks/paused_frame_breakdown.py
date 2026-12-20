"""Where does one cold paused frame spend its time?

    .\\.venv\\Scripts\\python.exe -B -m benchmarks.paused_frame_breakdown --source test_media/sample_video.mp4 --output benchmarks/paused-breakdown-<label>.json

Sequential, nothing else running. Uses the heavy fixture (blur/color/transform)
at 360p. Each sample renders a distinct position (cold). Records per call:
total render_frame wall time, FFmpeg process wall time (via _run_render), and
the remainder (Python graph build/identity/temp files/fsync/publish). Also an
FFmpeg spawn baseline (1-frame lavfi to null) and effects-bypassed frames.
The source is copied to Temp; its hash is checked before/after.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import statistics
import subprocess
import tempfile
import time
from unittest.mock import patch

import media_engine as engine
from benchmarks.render_cost_profile import fixture


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def stats(values):
    return {"n": len(values), "median": round(statistics.median(values), 2),
            "min": round(min(values), 2), "max": round(max(values), 2)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=5)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a fresh report filename.")
    before = digest(args.source)
    ffmpeg, _ = engine.discover_tools()
    report = {"renderer": engine.RENDER_CACHE_VERSION, "workers": engine.RENDER_FILTER_THREADS,
              "height": 360, "samples": args.samples}
    with tempfile.TemporaryDirectory(prefix="cutroom-paused-breakdown-") as directory:
        root = Path(directory)
        copy = root / "source.mp4"
        shutil.copyfile(args.source, copy)
        project = fixture(copy)
        spawn = []
        for _ in range(args.samples):
            t = time.perf_counter()
            subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                            "color=c=black:s=16x16:d=0.04", "-frames:v", "1", "-f", "null", "-"],
                           check=True, capture_output=True, **engine._process_options())
            spawn.append((time.perf_counter() - t) * 1000)
        report["ffmpeg_spawn_null_ms"] = stats(spawn)
        # Warm the one-time per-file metadata hint so it is not counted per frame.
        engine.render_frame(project, 0, root / "warm.png", height=360)
        commands = []
        for label, bypass in (("effects", False), ("bypassed", True)):
            totals, processes = [], []
            for index in range(args.samples):
                position = 100 + index * 333 + (17 if bypass else 0)
                timed = []
                real = engine._run_render

                def measured(command, *a, **k):
                    t = time.perf_counter()
                    try:
                        return real(command, *a, **k)
                    finally:
                        timed.append((time.perf_counter() - t) * 1000)
                        commands.append(command)
                with patch("media_engine._run_render", side_effect=measured):
                    t = time.perf_counter()
                    engine.render_frame(project, position, root / f"{label}-{index}.png", height=360,
                                        bypass_effects=bypass)
                    totals.append((time.perf_counter() - t) * 1000)
                processes.append(sum(timed))
            report[label] = {"render_frame_ms": stats(totals), "ffmpeg_process_ms": stats(processes),
                             "python_overhead_ms": stats([a - b for a, b in zip(totals, processes)])}
        report["example_command"] = [str(c) for c in commands[0]]
        report["example_graph"] = Path([c for c in commands[0] if str(c).endswith(".filters")][0]).name \
            if any(str(c).endswith(".filters") for c in commands[0]) else None
    assert digest(args.source) == before, "SOURCE MEDIA CHANGED"
    report["source_unchanged"] = True
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
    print(json.dumps({k: v for k, v in report.items() if k not in ("example_command",)}, indent=1))


if __name__ == "__main__":
    main()
