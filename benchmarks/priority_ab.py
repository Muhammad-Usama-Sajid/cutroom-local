import json, shutil, subprocess, sys, tempfile, time
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, r"C:\Users\User\VideoEditor")
import media_engine as engine
from benchmarks.render_cost_profile import fixture, frame_evidence
out = {"runs": []}
with tempfile.TemporaryDirectory(prefix="cutroom-prio-") as d:
    root = Path(d); copy = root / "s.mp4"; shutil.copyfile(r"C:\Users\User\VideoEditor\test_media\sample_video.mp4", copy)
    project = fixture(copy)
    order = ["below", "normal", "normal", "below", "below", "normal"]
    for i, mode in enumerate(order):
        ctx = patch("subprocess.BELOW_NORMAL_PRIORITY_CLASS", 0) if mode == "normal" else patch("subprocess.BELOW_NORMAL_PRIORITY_CLASS", subprocess.BELOW_NORMAL_PRIORITY_CLASS)
        with ctx:
            t = time.perf_counter(); p = engine.render_project(project, root / f"{i}.mp4", height=360); ms = (time.perf_counter()-t)*1000
        out["runs"].append({"priority": mode, "ms": round(ms, 2)}); print(mode, round(ms), flush=True)
    out["outputs_equal"] = frame_evidence(root / "0.mp4") == frame_evidence(root / "1.mp4")
print(json.dumps(out))
json.dump(out, open(r"C:\Users\User\VideoEditor\benchmarks\priority-ab-8workers.json", "x"), indent=2)
