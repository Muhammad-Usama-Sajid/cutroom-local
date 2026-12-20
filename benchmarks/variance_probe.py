"""Heavy-prep variance evidence: render time vs effective CPU clock and power.

    .\\.venv\\Scripts\\python.exe -B -m benchmarks.variance_probe --source test_media/sample_video.mp4 --output benchmarks/variance-<label>.json

Runs the heavy 2 s fixture N times with a fixed worker count while sampling
typeperf (% Processor Performance = effective clock vs nominal, frequency,
total busy) and recording battery state before each run. Sequential only.
"""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from unittest.mock import patch

import media_engine as engine
from benchmarks.render_cost_profile import fixture
from benchmarks.runtime_profile import cpu_sampler, digest, parse_typeperf, process_cpu, top_other_cpu


def battery():
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "Get-CimInstance Win32_Battery | Select-Object BatteryStatus,EstimatedChargeRemaining | ConvertTo-Json -Compress"],
                             capture_output=True, text=True, timeout=60, **engine._process_options()).stdout.strip()
        return json.loads(out) if out else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a fresh report filename.")
    before = digest(args.source)
    report = {"workers": args.workers, "started": time.strftime("%Y-%m-%d %H:%M:%S"), "runs": []}
    with tempfile.TemporaryDirectory(prefix="cutroom-variance-") as directory:
        root = Path(directory)
        copy = root / "source.mp4"
        shutil.copyfile(args.source, copy)
        project = fixture(copy)
        with patch("media_engine.BACKGROUND_FILTER_THREADS", args.workers):
            for index in range(args.runs):
                power = battery()
                cpu_before = process_cpu()
                sampler = cpu_sampler(root / f"cpu-{index}.csv")
                time.sleep(1.2)
                t = time.perf_counter()
                engine.render_project(project, root / f"heavy-{index}.mp4", height=360)
                elapsed = time.perf_counter() - t
                time.sleep(1.1)
                sampler.terminate()
                sampler.wait(10)
                row = {"ms": round(elapsed * 1000, 2), "battery": power, "cpu": parse_typeperf(root / f"cpu-{index}.csv"),
                       "other_processes_cpu": top_other_cpu(cpu_before, process_cpu(), elapsed + 2.3)}
                report["runs"].append(row)
                perf = row["cpu"].get("processor_performance_pct", {}).get("median")
                print("run", index, row["ms"], "perf%", perf, "battery", power, flush=True)
    assert digest(args.source) == before
    report["source_unchanged"] = True
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)


if __name__ == "__main__":
    main()
