"""A/B: software libx264 vs verified hardware encoder on an encode-heavy render.

    .\.venv\Scripts\python.exe -B -m benchmarks.gpu_encode_ab --source test_media/sample_video.mp4 --output benchmarks/gpu-encode-ab.json
Plain 30 s clip into a 1280x720 30 fps sequence (no effects), alternating order.
"""
import argparse, json, shutil, statistics, tempfile, time
from pathlib import Path
import hardware
import media_engine as engine
from benchmarks.runtime_profile import digest
from project import Clip, Project

parser = argparse.ArgumentParser(); parser.add_argument("--source", type=Path, required=True)
parser.add_argument("--output", type=Path, required=True); parser.add_argument("--runs", type=int, default=3)
args = parser.parse_args()
if args.output.exists(): parser.error("fresh output")
before = digest(args.source)
encoder = hardware.probe()["encoder"]
report = {"hardware_encoder": encoder, "runs": []}
with tempfile.TemporaryDirectory(prefix="cutroom-gpu-ab-") as d:
    root = Path(d); copy = root / "s.mp4"; shutil.copyfile(args.source, copy)
    p = Project.new(); p.width, p.height, p.fps = 1280, 720, 30
    p.sources = [engine.probe_media(copy)]; p.clips = [Clip("c", p.sources[0].id, "v1", 0, 30000, 30000)]
    for i in range(args.runs):
        for enc in ((None, encoder) if i % 2 == 0 else (encoder, None)):
            t = time.perf_counter(); out = engine.render_project(p, root / f"{i}-{enc}.mp4", video_encoder=enc)
            ms = round((time.perf_counter() - t) * 1000, 2)
            report["runs"].append({"encoder": enc or "libx264", "ms": ms, "bytes": out.stat().st_size}); print(enc or "libx264", ms, flush=True)
for name in ("libx264", encoder):
    vals = [r["ms"] for r in report["runs"] if r["encoder"] == name]
    report[f"median_{name}"] = statistics.median(vals); report[f"range_{name}"] = [min(vals), max(vals)]
assert digest(args.source) == before; report["source_unchanged"] = True
json.dump(report, args.output.open("x"), indent=2); print({k: v for k, v in report.items() if k != "runs"})
