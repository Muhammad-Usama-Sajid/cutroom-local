"""Engine costs the budgets do not measure yet (PERFORMANCE_IMPLEMENTATION_PLAN.md, milestone 3; plan v2 B4):

  decode_seek   what a paused frame costs because of source decoding and seeking, on long keyframe gaps:
                a jump deep into a group of pictures, the next frame, a frame back, half a second back, and
                scrubbing backwards and forwards in 100 ms steps - with the persistent decoder (frame_server.py)
                and with FFmpeg decoding each frame itself; plus the decoder alone (seeks, decoded frames, ms)
  layers        paused frames (exact and with the live stand-ins) and a 2 s fast export with 1, 2 and 4 picture
                layers, each with Basic Color and a scaled Transform
  title         a title with Glow and Drop Shadow over a plain video: fast export with the title's effects, with
                a plain title, and without the title (what the title's effects cost per frame)
  long          preparation of long sequences (100 / 400 / 1600 cuts plus a caption per cut): validate, the paused
                snapshot, the playback snapshot, the whole export graph, and live playback's real preparation
                (LivePlayback._build) cold (rasters made) and warm (rasters cached)

    python -B benchmarks/engine_profile.py [--only decode_seek layers title long] [--runs 3] [--label NAME]

Every input is synthetic and made here (FFmpeg test pictures and tones) in a temporary folder that is removed
afterwards; nothing in the owner's data folder is read or written. Run it on a quiet PC, alone (no test run beside
it). Results go to benchmarks/engine-profile-<label>.json.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _ffmpeg(*arguments):
    from media_engine import discover_tools
    ffmpeg, _probe = discover_tools()
    subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", *map(str, arguments)], check=True,
                   capture_output=True, timeout=900, creationflags=NO_WINDOW)


def _app():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    import self_test
    self_test._load_fonts()
    return app


def make_media(folder: Path) -> dict:
    """1080p H.264 (B-frames, as x264 makes them) with a keyframe every 2 s and every 8 s (phones and cameras;
    screen recordings and OBS), with sound."""
    media = {}
    for name, gop in (("gop2s", 60), ("gop8s", 240)):
        path = folder / f"{name}.mp4"
        _ffmpeg("-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=30:d=20", "-f", "lavfi", "-i",
                "sine=frequency=330:sample_rate=48000:duration=20", "-c:v", "libx264", "-preset", "veryfast",
                "-crf", "23", "-g", gop, "-keyint_min", gop, "-sc_threshold", "0", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-shortest", path)
        media[name] = path
    small = folder / "talk-360p.mp4"
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=120", "-f", "lavfi", "-i",
            "sine=frequency=220:sample_rate=48000:duration=120", "-c:v", "libx264", "-preset", "ultrafast",
            "-g", "60", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", small)
    media["talk"] = small
    return media


def _editor(width=1920, height=1080):
    from project import Editor, Project
    editor = Editor(Project.new("Engine profile"))
    editor.set_sequence_settings(width=width, height=height, fps=30)
    return editor


def _ms(seconds: float) -> float:
    return round(seconds * 1000, 1)


@contextmanager
def _timed_decoder(log: list):
    """Time SourceDecoder.frames_around (decoding and seeking alone) and count its seeks."""
    import frame_server
    original = frame_server.SourceDecoder.frames_around

    def timed(self, first_pts, last_pts, cancel_event=None):
        seeks, started = self.seeks, time.perf_counter()
        skipped, decoded = getattr(self, "skipped", 0), getattr(self, "decoded", 0)
        try:
            return original(self, first_pts, last_pts, cancel_event)
        finally:
            log.append({"ms": _ms(time.perf_counter() - started), "seeks": self.seeks - seeks,
                        "skipped_packets": getattr(self, "skipped", 0) - skipped,
                        "decoded_frames": getattr(self, "decoded", 0) - decoded})
    frame_server.SourceDecoder.frames_around = timed
    try:
        yield
    finally:
        frame_server.SourceDecoder.frames_around = original


# ----------------------------------------------------------------------------- decode and seek
def decode_seek(media: dict, folder: Path, runs: int) -> dict:
    import av
    import frame_server
    from media_engine import probe_media, render_frame
    result = {}
    for name in ("gop2s", "gop8s"):
        gop_s = 2 if name == "gop2s" else 8
        # Raw decoding speed of this file (every frame, in order).
        times = []
        for _run in range(runs):
            started = time.perf_counter()
            with av.open(str(media[name])) as container:
                stream = container.streams.video[0]
                stream.thread_type = "AUTO"
                count = sum(1 for _frame in container.decode(stream))
            times.append((time.perf_counter() - started) / count)
        entry = {"decode_ms_per_frame": _ms(statistics.median(times))}
        editor = _editor()
        source = editor.add_source(probe_media(media[name]))
        editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=20000)
        project = editor.project
        deep = 2 * gop_s * 1000 - 200 if gop_s == 2 else gop_s * 1000 - 200  # Deep inside a group of pictures.
        steps = [("jump", deep), ("next_frame", deep + 33), ("back_frame", deep), ("back_half_s", deep - 500)]
        steps += [(f"scrub_back_{i}", deep - 600 - 100 * i) for i in range(8)]
        steps += [(f"scrub_forward_{i}", deep + 100 * i) for i in range(8)]
        for mode in ("decoder", "ffmpeg"):
            frame_server.ENABLED = mode == "decoder"
            rows: dict[str, list] = {}
            decoder_rows: dict[str, list] = {}
            for _run in range(runs):
                frame_server.POOL.close_all()
                for label, position in steps:
                    log: list = []
                    target = folder / f"decode-{mode}.png"
                    with _timed_decoder(log):
                        started = time.perf_counter()
                        render_frame(project, position, target, height=540, overwrite=True)
                        rows.setdefault(label, []).append(time.perf_counter() - started)
                    if log:
                        decoder_rows.setdefault(label, []).append(log[-1])
            frame_server.POOL.close_all()
            summary = {label: _ms(statistics.median(values)) for label, values in rows.items()}
            for kind in ("scrub_back", "scrub_forward"):
                values = [summary.pop(f"{kind}_{i}") for i in range(8)]
                summary[f"{kind}_median"] = round(statistics.median(values), 1)
                summary[f"{kind}_max"] = max(values)
            if decoder_rows:
                decode = {label: {"ms": statistics.median(item["ms"] for item in items),
                                  "seeks": max(item["seeks"] for item in items),
                                  "skipped_packets": max(item["skipped_packets"] for item in items),
                                  "decoded_frames": max(item["decoded_frames"] for item in items)}
                          for label, items in decoder_rows.items()}
                for kind in ("scrub_back", "scrub_forward"):
                    items = [decode.pop(f"{kind}_{i}") for i in range(8)]
                    decode[f"{kind}_median"] = {"ms": statistics.median(item["ms"] for item in items),
                                                "seeks_in_8_steps": sum(item["seeks"] for item in items),
                                                "decoded_frames_in_8_steps": sum(item["decoded_frames"] for item in items)}
                summary["decoder_alone"] = decode
            entry[mode] = summary
        frame_server.ENABLED = True
        result[name] = entry
        print(name, json.dumps(entry), flush=True)
    return result


# ----------------------------------------------------------------------------- picture layers
def _layers_project(media: dict, layers: int, seconds: int = 2):
    from media_engine import probe_media
    editor = _editor()
    source = editor.add_source(probe_media(media["gop2s"]))
    tracks = ["v1", "v2"] + [editor.add_track("Video") for _ in range(max(0, layers - 2))]
    for index in range(layers):
        clip = editor.add_clip(source, tracks[index], start_ms=0, in_ms=1000 + 2500 * index,
                               duration_ms=seconds * 1000)
        color = editor.add_effect(clip, "color")
        editor.update_effect(clip, color, {"exposure": .1, "saturation": 1.1})
        transform = editor.add_effect(clip, "transform")
        scale = 1.0 if index == 0 else .45
        x, y = ((0, 0), (-480, -270), (480, -270), (480, 270))[index % 4]
        editor.update_effect(clip, transform, {"scale": scale, "x": x, "y": y, "rotation": 2.0 if index else 0.0})
    return editor.project


def _render_window(project, target: Path) -> float:
    import media_engine
    started = time.perf_counter()
    media_engine.render_project(project, target, overwrite=True, fast=True)
    return time.perf_counter() - started


def layers(media: dict, folder: Path, runs: int) -> dict:
    import frame_server
    import media_engine
    result = {}
    for count in (1, 2, 4):
        project = _layers_project(media, count)
        entry = {}
        for label, fast in (("paused_exact", False), ("paused_fast", True)):
            values = []
            for _run in range(runs):
                frame_server.POOL.close_all()
                for position in (700, 733):  # A new frame, then the next one.
                    context = media_engine.fast_effects() if fast else nullcontext()
                    started = time.perf_counter()
                    with context:
                        media_engine.render_frame(project, position, folder / "layers.png", height=540,
                                                  overwrite=True)
                    values.append(time.perf_counter() - started)
            entry[label + "_ms"] = _ms(statistics.median(values))
        exports = [_render_window(project, folder / "layers.mp4") for _run in range(max(1, runs - 1))]
        entry["export_fast_2s_s"] = round(statistics.median(exports), 2)
        entry["export_fast_ms_per_frame"] = _ms(statistics.median(exports) / 60)
        result[f"{count}_layers"] = entry
        print(f"{count} layers", json.dumps(entry), flush=True)
    frame_server.POOL.close_all()
    return result


# ----------------------------------------------------------------------------- a title with effects
def _title_project(media: dict, effects: str, seconds: int = 4):
    from effects import Graphic
    from media_engine import probe_media
    editor = _editor()
    source = editor.add_source(probe_media(media["gop2s"]))
    editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=seconds * 1000)
    if effects != "none":
        title = editor.add_graphic(Graphic(kind="text", text="A title with a glow", x=160, y=820, width=1600,
                                           height=180, font_size=96, color="#ffffff"), "v2", 0, seconds * 1000)
        if effects == "glow_shadow":
            glow = editor.add_effect(title, "glow")
            editor.update_effect(title, glow, {"threshold": .5, "radius": 12, "intensity": .6})
            editor.add_effect(title, "drop_shadow")
    return editor.project


def title(media: dict, folder: Path, runs: int) -> dict:
    import media_engine
    result = {}
    for variant in ("glow_shadow", "plain_title", "none"):
        project = _title_project(media, variant)
        exports = [_render_window(project, folder / "title.mp4") for _run in range(max(1, runs - 1))]
        frames = 120
        result[variant] = {"export_fast_4s_s": round(statistics.median(exports), 2),
                           "ms_per_frame": _ms(statistics.median(exports) / frames)}
        exact = []
        for position in (700, 733, 1500):
            started = time.perf_counter()
            media_engine.render_frame(project, position, folder / "title.png", height=540, overwrite=True)
            exact.append(time.perf_counter() - started)
        result[variant]["paused_exact_ms"] = _ms(statistics.median(exact))
        print(variant, json.dumps(result[variant]), flush=True)
    effect_cost = result["glow_shadow"]["ms_per_frame"] - result["plain_title"]["ms_per_frame"]
    result["title_effects_ms_per_frame"] = round(effect_cost, 1)
    return result


# ----------------------------------------------------------------------------- long sequences
def _long_project(media: dict, cuts: int):
    from effects import Graphic
    from media_engine import probe_media
    editor = _editor()
    source = editor.add_source(probe_media(media["talk"]))
    project = editor.project
    from project import Clip, new_id, Source  # Built directly: thousands of Editor steps would be slow.
    for index in range(cuts):
        project.clips.append(Clip(new_id(), source, "v1", index * 3000, (index * 3700) % 110000, 3000))
    for index in range(cuts):
        graphic = Graphic(kind="text", text=f"Caption {index} with a few spoken words", x=160, y=860, width=1600,
                          height=140, font_size=56, color="#ffffff")
        graphic_source = Source(new_id(), "", f"Caption {index}", "Graphic", 3000, True, False, project.width,
                                project.height, graphic=graphic)
        project.sources.append(graphic_source)
        project.clips.append(Clip(new_id(), graphic_source.id, "v2", index * 3000, 0, 3000))
    project.validate()
    return project


def long_sequences(media: dict, folder: Path, runs: int) -> dict:
    import live_playback
    import media_engine
    result = {}
    for cuts in (100, 400, 1600):
        project = _long_project(media, cuts)
        middle = project.duration_ms // 2
        entry = {"clips": len(project.clips)}

        def timed(work, repeat=runs):
            values = []
            for _run in range(repeat):
                started = time.perf_counter()
                work()
                values.append(time.perf_counter() - started)
            return _ms(statistics.median(values))
        entry["validate_ms"] = timed(project.validate)
        entry["paused_snapshot_ms"] = timed(lambda: media_engine.visual_frame_snapshot(project, middle,
                                                                                        optimize_seek=True))
        entry["playback_snapshot_ms"] = timed(lambda: live_playback.playback_snapshot(project, middle))
        entry["export_graph_ms"] = timed(lambda: media_engine._build_graph(project, 1920, 1080,
                                                                           duration_ms=project.duration_ms))
        playback = live_playback.LivePlayback(folder / f"live-{cuts}")
        request = {"project": project, "position": middle, "height": 540, "bypass": False, "audio": True,
                   "token": 1}
        cold = []
        for run in range(2):  # Cold (every caption rastered), then warm (the rasters are cached).
            started = time.perf_counter()
            built = playback._build(dict(request, token=run + 1))
            cold.append(time.perf_counter() - started)
            playback._discard(built.get("temporary", []))
        entry["live_prepare_cold_ms"], entry["live_prepare_warm_ms"] = _ms(cold[0]), _ms(cold[1])
        entry["live_video_windows"] = len(built.get("video", []))
        entry["paused_frame_ms"] = timed(lambda: media_engine.render_frame(project, middle, folder / "long.png",
                                                                           height=540, overwrite=True))
        result[f"{cuts}_cuts"] = entry
        print(f"{cuts} cuts", json.dumps(entry), flush=True)
    return result


CASES = {"decode_seek": decode_seek, "layers": layers, "title": title, "long": long_sequences}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", nargs="*", choices=sorted(CASES), help="these cases only")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--label", default=time.strftime("%Y%m%d-%H%M%S"))
    parser.add_argument("--out", type=Path, help="the result file (default benchmarks/engine-profile-<label>.json)")
    args = parser.parse_args(argv)
    _app()
    import media_engine
    from budgets import environment
    folder = Path(tempfile.mkdtemp(prefix="cutroom-engine-profile-"))
    media_engine.RASTER_CACHE_DIR = folder / "rasters"  # As the app does: rasters reused, here in a temporary place.
    media_engine.RASTER_CACHE_DIR.mkdir()
    report = {"label": args.label, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "runs": args.runs,
              "environment": environment(), "cases": {}}
    try:
        media = make_media(folder)
        for name in args.only or list(CASES):
            started = time.perf_counter()
            report["cases"][name] = CASES[name](media, folder, args.runs)
            report["cases"][name]["case_seconds"] = round(time.perf_counter() - started, 1)
    finally:
        import frame_server
        frame_server.POOL.close_all()
        shutil.rmtree(folder, ignore_errors=True)
    out = args.out or REPO / "benchmarks" / f"engine-profile-{args.label}.json"
    out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print("Written", out)
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(REPO / "benchmarks"))
    raise SystemExit(main())
