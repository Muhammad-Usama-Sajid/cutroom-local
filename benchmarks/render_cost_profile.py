"""Sequential corrected-renderer diagnostics; no source changes or dependencies.

Use --diagnostic for instrumented stage/count evidence, or --threads 1 2 4
for uninstrumented production exports. Reports are create-only. Thread trials
change only the FFmpeg worker count, never the graph, timing or encoder settings.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import statistics
import subprocess
import tempfile
import time
from unittest.mock import patch

import media_engine as engine
from effects import new_effect
from project import Clip, Project


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fixture(path):
    source = engine.probe_media(path)
    project = Project.new("Corrected renderer cost profile")
    project.width, project.height, project.fps = source.width, source.height, 30
    duration = min(2000, source.duration_ms)
    effects = [new_effect(kind) for kind in ("blur", "color", "transform")]
    effects[0].params.update(radius=5)
    effects[1].params.update(exposure=-.25, saturation=.8)
    effects[2].params.update(scale=1.05, rotation=3)
    project.sources = [source]
    project.clips = [Clip("picture", source.id, "v1", 0,
                          min(30000, source.duration_ms-duration), duration, effects)]
    return project


def run(command, timeout=240):
    start = time.perf_counter()
    result = subprocess.run(command, capture_output=True, timeout=timeout, **engine._process_options())
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace")[-4000:])
    return result, round((time.perf_counter()-start)*1000, 2)


def frame_evidence(path):
    ffmpeg, ffprobe = engine.discover_tools()
    result, _ = run([ffprobe, "-v", "error", "-count_frames", "-show_entries",
                     "stream=codec_type,nb_read_frames,avg_frame_rate,duration,time_base",
                     "-of", "json", str(path)])
    hashes = {}
    for kind, flags in (("video", ["-map", "0:v:0", "-an", "-pix_fmt", "rgba"]),
                        ("audio", ["-map", "0:a:0", "-vn", "-c:a", "pcm_s16le"])):
        frames, _ = run([ffmpeg, "-v", "error", "-i", str(path), *flags,
                         "-f", "framemd5", "pipe:1"])
        hashes[kind] = hashlib.sha256(frames.stdout).hexdigest()
    return {"streams": json.loads(result.stdout)["streams"], "decoded_framemd5_sha256": hashes}


def instrument(graph):
    lines = []
    for line in graph.split(";\n"):
        # Independent, non-nested timers on unary video chains. The overlay
        # is measured separately below on a saved, already-rendered NUT stream.
        match = re.fullmatch(r"(\[[^]]+\])(.*)(\[[^]]+\])", line)
        if match and not match[2].startswith("[") and ":a" not in match[1]:
            output = match[3][1:-1]
            if output.startswith(("inputpicture", "effect", "picture")):
                body = match[2]
                name = ("fit_cfr" if output.startswith("inputpicture") else
                        "blur" if "gblur=" in body else "color" if "clip(" in body else
                        "transform" if "st(0," in body else "placement")
                suffix = ""
                if name == "fit_cfr":
                    # fps buffers/clones frame metadata. A timer across fps can
                    # include downstream work on a prior frame; don't report
                    # that as fitting time. Stop before this buffering stage.
                    body, fps = body.rsplit(",fps=", 1)
                    name, suffix = "fit_conversion", ",fps=" + fps
                line = f"{match[1]}bench@start_{name}=start,{body},bench@stop_{name}=stop{suffix}{match[3]}"
        lines.append(line)
    return ";\n".join(lines)


def diagnostic(project, root, height, workers):
    ffmpeg, _ = engine.discover_tools()
    width, height = engine._dimensions(project, height)
    inputs, graph = engine._build_graph(project, width, height)
    graph_path = root / "instrumented.filters"
    graph_path.write_text(instrument(graph), encoding="utf-8")
    raw = root / "rendered.nut"
    command = [ffmpeg, "-hide_banner", "-loglevel", "verbose", "-debug_ts", "-benchmark",
               "-nostdin", "-filter_complex_threads", str(workers), *inputs,
               "-/filter_complex", str(graph_path), "-map", "[video]", "-map", "[audio]",
               "-c:v", "rawvideo", "-threads", "2", "-pix_fmt", "yuv420p",
               "-r", str(project.fps), "-fps_mode", "cfr", "-c:a", "pcm_f32le",
               "-t", engine._seconds(project.duration_ms), str(raw)]
    result, wall = run(command)
    text = result.stderr.decode("utf-8", errors="replace")
    stages = {}
    for name, value in re.findall(r"\[bench@stop_(\w+) @ [^]]+\] t:([\d.]+)", text):
        stages.setdefault(name, []).append(float(value)*1000)
    stages = {name: {"frames": len(values), "total_ms": round(sum(values), 2),
                     "mean_ms": round(statistics.mean(values), 3)} for name, values in stages.items()}
    decode, decode_wall = run([ffmpeg, "-hide_banner", "-loglevel", "verbose", "-benchmark",
        *inputs, "-map", "0:v:0", "-an", "-fps_mode", "passthrough", "-f", "null", "-"])
    decode_text = decode.stderr.decode("utf-8", errors="replace")
    # Encode the exact pre-encoder YUV/PCM frames, not a synthetic approximation.
    preset = engine.EXPORT_PRESETS["High"]
    encoded, encode_wall = run([ffmpeg, "-hide_banner", "-loglevel", "verbose", "-benchmark",
        "-i", str(raw), "-c:v", "libx264", "-preset", preset["preset"], "-crf", str(preset["crf"]),
        "-threads", "2", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", preset["audio_bitrate"],
        "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(root / "encoded.mp4")])
    # Retain verbose conversion/count evidence, with local absolute paths removed.
    def evidence(log):
        patterns = ("frames decoded", "frames encoded", "frames in,", "auto-inserting filter",
                    " w:", "tb:", "dup=", "bench:")
        return [re.sub(r"@ [0-9A-Fa-f]+", "@ address", line)
                for line in log.splitlines() if any(p in line for p in patterns)]
    before = time.perf_counter()
    with patch("media_engine.RENDER_FILTER_THREADS", workers):
        engine.render_project(project, root / "bypassed.mp4", height=height, bypass_effects=True)
    bypassed_ms = round((time.perf_counter()-before)*1000, 2)
    decoded_pts = [float(t) for t in re.findall(r"decoder -> pts:-?\d+ pts_time:([-\d.]+)", text)]
    composed_pts = [float(t) for t in re.findall(r"\[vo\d+->[^]]+\] filter_raw -> pts:-?\d+ pts_time:([-\d.]+)", text)]
    return {"filter_workers": workers,
            "instrumented_graph_sha256": hashlib.sha256(graph_path.read_bytes()).hexdigest(),
            "graph_and_raw_output_ms": wall, "stages": stages,
            "decode_seek_preroll_only_ms": decode_wall, "decode_evidence": evidence(decode_text),
            "exact_preencoded_frames_encode_ms": encode_wall,
            "entire_decode_fit_clocks_composite_encode_without_effects_ms": bypassed_ms,
            "timestamp_trace": {"decoded_video_frames": len(decoded_pts),
                "negative_preroll_frames": sum(t < 0 for t in decoded_pts),
                "first_last_decoded_s": [decoded_pts[0], decoded_pts[-1]] if decoded_pts else [],
                "composition_frames": len(composed_pts), "unique_composition_pts": len(set(composed_pts)),
                "first_last_composition_s": [composed_pts[0], composed_pts[-1]] if composed_pts else []},
            "graph_evidence": evidence(text), "output": frame_evidence(raw),
            "encoder_evidence": evidence(encoded.stderr.decode("utf-8", errors="replace")),
            "timing_scope": "bench=start/stop elapsed per unary filter chain; fit timer ends BEFORE buffering fps. Standalone decode, saved-frame encode and whole-graph effect-bypass are separate runs, not additive exclusive CPU accounting. Bypass gives an upper bound on non-effect compositing/conversion/clock costs, not an isolated compositor time."}


def trials(project, root, height, counts, repeats):
    original = engine._run_render
    rows = []
    # Rotate order to reduce a constant first/last-position bias. Every job is
    # awaited; no tests or concurrent render jobs belong in this measurement.
    for repeat in range(repeats):
        order = counts[repeat % len(counts):] + counts[:repeat % len(counts)]
        for workers in order:
            graphs = []
            def execute(command, *args, **kwargs):
                command = list(command)
                command[command.index("-filter_complex_threads")+1] = str(workers)
                graph = Path(command[command.index("-/filter_complex")+1]).read_text(encoding="utf-8")
                graphs.append(hashlib.sha256(graph.encode()).hexdigest())
                return original(command, *args, **kwargs)
            start = time.perf_counter()
            path = root / f"workers-{workers}-repeat-{repeat}.mp4"
            with patch("media_engine._run_render", side_effect=execute):
                engine.render_project(project, path, height=height)
            elapsed = round((time.perf_counter()-start)*1000, 2)
            assert len(graphs) == 1
            row = {"repeat": repeat, "filter_workers": workers, "wall_ms": elapsed, "graph_sha256": graphs[0],
                   "output": frame_evidence(path)}
            rows.append(row)
            print(f"workers={workers} repeat={repeat} wall_ms={elapsed}", flush=True)
    reference = rows[0]["output"]
    return {"runs": rows, "all_outputs_match": all(row["output"] == reference for row in rows),
            "all_graphs_match": len({row["graph_sha256"] for row in rows}) == 1,
            "medians_ms": {str(count): round(statistics.median(row["wall_ms"] for row in rows
                                                if row["filter_workers"] == count), 2) for count in counts}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--height", type=int, default=360)
    parser.add_argument("--threads", type=int, nargs="+", default=[1, 2, 4])
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--diagnostic", action="store_true")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a fresh output filename.")
    if not 1 <= args.repeats <= 5 or any(not 1 <= n <= 16 for n in args.threads):
        parser.error("Use 1..5 repeats and worker counts from 1, 2, 4.")
    source_hash = digest(args.source)
    implementation_files = [Path(engine.__file__).parent / (name+".py") for name in
                            ("media_engine", "effects", "native_color", "project", "frame_rate", "graphics_renderer")]
    code_hashes = {p.name: digest(p) for p in implementation_files}
    project = fixture(args.source)
    inputs, graph = engine._build_graph(project, *engine._dimensions(project, args.height))
    version, _ = run([engine.discover_tools()[0], "-version"])
    report = {"renderer_cache_version": engine.RENDER_CACHE_VERSION, "engine_sha256": code_hashes["media_engine.py"],
              "implementation_sha256": code_hashes, "default_filter_workers": engine.RENDER_FILTER_THREADS,
              "ffmpeg": version.stdout.decode("utf-8", errors="replace").splitlines()[0],
              "platform": platform.platform(), "cpu_count": os.cpu_count(),
              "source_sha256": source_hash, "source_in_ms": project.clips[0].in_ms,
              "duration_ms": project.duration_ms, "rate": str(project.fps), "height": args.height,
              "source": {key: getattr(project.sources[0], key) for key in ("width", "height", "duration_ms", "fps")},
              "graph": graph, "graph_sha256": hashlib.sha256(graph.encode()).hexdigest(),
              "effects": [effect.to_dict() if hasattr(effect, "to_dict") else vars(effect) for effect in project.clips[0].effects]}
    with tempfile.TemporaryDirectory(prefix="cutroom-cost-profile-") as directory:
        root = Path(directory)
        report["diagnostic" if args.diagnostic else "trials"] = (diagnostic(project, root, args.height, args.threads[0])
            if args.diagnostic else trials(project, root, args.height, args.threads, args.repeats))
    assert source_hash == digest(args.source), "Source changed during profiling"
    assert code_hashes == {p.name: digest(p) for p in implementation_files}, "Implementation changed during profiling"
    report["source_unchanged"] = report["implementation_unchanged"] = True
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    print(str(args.output), flush=True)


if __name__ == "__main__":
    main()
