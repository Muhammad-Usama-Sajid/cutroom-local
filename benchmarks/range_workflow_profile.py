"""Sequential selected-range/local-edit and opacity-only production comparisons."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import statistics
import tempfile
import time
from unittest.mock import patch

from benchmarks.render_cost_profile import digest, fixture, frame_evidence
from effects import new_effect
import media_engine as engine
from project import Clip
from render_ranges import FrameRange, prepare_range


def profile(source, repeats=3):
    before = digest(source)
    files = [Path(engine.__file__).parent / (name+".py") for name in
             ("media_engine", "effects", "project", "frame_rate", "native_color", "native_transform", "render_ranges", "frame_identity")]
    code = {p.name: digest(p) for p in files}
    report = {"source_sha256": before, "implementation_sha256": code,
              "renderer": engine.RENDER_CACHE_VERSION, "workers": engine.RENDER_FILTER_THREADS,
              "height": 360, "fps": 30, "quality": "High", "repeats": repeats,
              "method": "All jobs awaited; no concurrent tests/renders. Same current corrected renderer for both sides. Local-edit pairs alternate order. Opacity candidate alone; reference geq retained."}
    with tempfile.TemporaryDirectory(prefix="cutroom-range-measure-") as directory:
        root = Path(directory)
        project = fixture(source)
        template = project.clips[0]
        project.clips = [Clip(f"clip-{i}", template.source_id, "v1", i*2000, template.in_ms+i*2000,
                              2000, deepcopy(template.effects)) for i in range(3)]
        window = FrameRange(0, 180)
        calls = []
        real = engine._run_render
        def measured(command, *args, **kwargs):
            start = time.perf_counter()
            kind = "segment" if "ffv1" in command else "encoding" if "concat" in command else "direct"
            try:
                return real(command, *args, **kwargs)
            finally:
                calls.append({"kind": kind, "ms": round((time.perf_counter()-start)*1000, 2)})
        def prepared():
            start = time.perf_counter()
            count = len(calls)
            result = prepare_range(project, window, root / "cache", height=360)
            return result, {"ms": round((time.perf_counter()-start)*1000, 2),
                "cache_hit": result.cache_hit, "rendered": result.rendered_segments, "reused": result.reused_segments,
                "processes": calls[count:]}
        with patch("media_engine._run_render", side_effect=measured):
            _, cold = prepared()
            print("cold", cold, flush=True)
            warm = [prepared()[1] for _ in range(repeats)]
            edits = []
            for index in range(repeats):
                project.clips[1].effects[1].params["exposure"] = -.3-index*.05
                def direct():
                    start = time.perf_counter()
                    path = engine.render_project(project, root / f"direct-{index}.mp4", height=360,
                                                 frame_window=(window.first, window.stop))
                    return path, round((time.perf_counter()-start)*1000, 2)
                if index % 2:
                    result, local = prepared()
                    path, direct_ms = direct()
                else:
                    path, direct_ms = direct()
                    result, local = prepared()
                equal = frame_evidence(result.path) == frame_evidence(path)
                assert equal and result.rendered_segments == 1 and result.reused_segments == 2
                row = {"direct_ms": direct_ms, "incremental": local, "decoded_video_audio_pts_exact": equal}
                edits.append(row)
                print("local edit", index, row, flush=True)
            report["range"] = {"seconds": 6, "cold": cold, "unchanged": warm, "local_edits": edits,
                "direct_median_ms": statistics.median(row["direct_ms"] for row in edits),
                "incremental_median_ms": statistics.median(row["incremental"]["ms"] for row in edits)}
            # This is opacity-only, explicitly not the rotation/color heavy case.
            project = fixture(source)
            effect = new_effect("transform")
            effect.params["opacity"] = .6
            project.clips[0].effects = [effect]
            opacity = []
            for index in range(repeats):
                row, outputs = {}, {}
                for reference in ((True, False) if index % 2 == 0 else (False, True)):
                    context = patch("media_engine._native_transform_filters", return_value=None) if reference else __import__('contextlib').nullcontext()
                    start = time.perf_counter()
                    with context:
                        path = engine.render_project(project, root / f"opacity-{index}-{reference}.mp4", height=360)
                    label = "reference" if reference else "native"
                    row[label+"_ms"] = round((time.perf_counter()-start)*1000, 2)
                    outputs[label] = frame_evidence(path)
                row["decoded_video_audio_pts_exact"] = outputs["reference"] == outputs["native"]
                assert row["decoded_video_audio_pts_exact"]
                opacity.append(row)
                print("opacity", index, row, flush=True)
            report["opacity_only"] = {"seconds": 2, "opacity": .6, "runs": opacity,
                "reference_median_ms": statistics.median(r["reference_ms"] for r in opacity),
                "native_median_ms": statistics.median(r["native_ms"] for r in opacity)}
    assert digest(source) == before
    assert code == {p.name: digest(p) for p in files}, "Implementation changed during frozen measurement"
    report["source_unchanged"] = report["implementation_unchanged"] = True
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    if args.output.exists() or not 1 <= args.repeats <= 5:
        parser.error("Use a fresh report filename and 1..5 repeats.")
    result = profile(args.source, args.repeats)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)
        stream.write("\n")
