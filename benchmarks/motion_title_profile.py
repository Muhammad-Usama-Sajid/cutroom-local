"""Animated-title export speed (the owner's request of 14 Nov 2026: a 21-second vertical motion title exported at
about 25 seconds a frame). Measures a fast export (Export Media's default path) of a motion-title project with the
new graph and, unless --new-only, with the old one (sprite layers, Draw On per frame, cropped rasters and the encoder
threads switched off), and checks the two give the same pictures (a lossless render of the first second).

    python -B benchmarks/motion_title_profile.py [--width 1080 --height 2048] [--seconds 3] [--titles 8]
                                                 [--project FILE.cutroom [--media-dir DIR] [--mask-dir DIR]]
                                                 [--window FIRST COUNT] [--new-only] [--label NAME]

Without --project the project is synthetic (made here in a temporary folder: a test-pattern video under
``--titles`` kinetic words, each with Draw On, Blur and a keyframed Transform like the owner's, and a lower third
with Glow and a still Transform, and a Fade). With --project a COPY of a real project is measured (its media
relinked into --media-dir by file name; person masks from --mask-dir); nothing is written beside it. Run it on a
quiet PC, alone. Results go to benchmarks/motion-title-<label>.json.
"""

from __future__ import annotations

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
CUBIC = [.34, 1.56, .64, 1.0]


def synthetic(folder: Path, width: int, height: int, seconds: int, titles: int):
    import media_engine as engine
    from effects import Graphic
    from project import Editor, Project
    ffmpeg, _ffprobe = engine.discover_tools()
    video = folder / "pattern.mp4"
    subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={width}x{height}:r=30:d={seconds}",
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-pix_fmt", "yuv420p", str(video)],
                   check=True, capture_output=True, timeout=600)
    editor = Editor(Project.new("Motion title profile"))
    editor.set_sequence_settings(width=width, height=height, fps=30)
    editor.add_clip(editor.add_source(engine.probe_media(video)), "v1", 0, 0, seconds * 1000)
    unit = width / 1080
    track = "v2"
    for number in range(titles):
        if number:
            track = editor.add_track("Video")
        start = (number * 250) % max(250, seconds * 1000 - 1500)
        title = editor.add_graphic(Graphic(kind="text", text=f"Word {number + 1}", x=120 * unit,
                                           y=(300 + 170 * (number % 8)) * unit, width=840 * unit, height=150 * unit,
                                           font_size=110 * unit, color="#ffd54a", stroke_width=4 * unit,
                                           stroke_color="#202020"), track, start, seconds * 1000 - start)
        draw = editor.add_effect(title, "draw_on")
        editor.set_keyframe(title, draw, "progress", 0, 0.0, "cubic", CUBIC)
        editor.set_keyframe(title, draw, "progress", 600, 1.0, "cubic", CUBIC)
        editor.update_effect(title, editor.add_effect(title, "blur"), {"radius": 4})
        move = editor.add_effect(title, "transform")
        for at, scale in ((0, .4), (150, 1.15), (300, .95), (450, 1.02), (600, 1.0)):
            editor.set_keyframe(title, move, "scale", at, scale, "cubic", CUBIC)
        editor.set_keyframe(title, move, "y", 0, -300.0, "cubic", CUBIC)
        editor.set_keyframe(title, move, "y", 500, 0.0, "cubic", CUBIC)
        editor.set_keyframe(title, move, "opacity", 0, 0.0)
        editor.set_keyframe(title, move, "opacity", 250, 1.0)
    lower = editor.add_graphic(Graphic(kind="rectangle", x=60 * unit, y=height * .75,
                                       width=960 * unit, height=160 * unit, color="#1e5631"),
                               editor.add_track("Video"), 0, seconds * 1000)
    editor.update_effect(lower, editor.add_effect(lower, "glow"), {"threshold": .3, "radius": 8, "intensity": .5})
    editor.update_effect(lower, editor.add_effect(lower, "transform"), {"rotation": -3.0, "scale": .95})
    editor.update_effect(lower, editor.add_effect(lower, "fade"), {"in_ms": 400})
    return editor.project


def real(path: Path, media_dir: Path | None, mask_dir: Path | None):
    import subject_isolation
    from project_store import load_project
    project = load_project(str(path))
    if media_dir is not None:
        for source in project.sources:
            if source.path:
                candidate = media_dir / Path(source.path).name
                if candidate.is_file():
                    source.path = str(candidate)
    if mask_dir is not None:
        subject_isolation.MASK_DIR = mask_dir
    return project


def old_graph(stack: ExitStack):
    """The graph before 14 Nov 2026: whole-canvas layers, Draw On solved per pixel, whole-canvas rasters and two
    encoder threads."""
    import media_engine as engine
    import sprite_layers
    stack.enter_context(mock.patch.object(sprite_layers, "ENABLED", False))
    stack.enter_context(mock.patch.object(engine, "DRAW_ON_PER_FRAME", False))
    stack.enter_context(mock.patch.object(engine, "CROPPED_RASTERS", False))
    stack.enter_context(mock.patch.object(engine, "ENCODER_SMALL_PIXELS", 1 << 40))


def export(project, target: Path, *, old: bool, width: int, height: int, window=None, lossless=False) -> dict:
    import composition_rendering
    import media_engine as engine
    timings = {"rasters_s": 0.0}
    real_rasters = composition_rendering.render_rasters

    def timed(*args, **kwargs):
        start = time.perf_counter()
        try:
            return real_rasters(*args, **kwargs)
        finally:
            timings["rasters_s"] += time.perf_counter() - start
    with ExitStack() as stack:
        if old:
            old_graph(stack)
        stack.enter_context(mock.patch.object(composition_rendering, "render_rasters", timed))
        start = time.perf_counter()
        engine.render_project(project, target, fast=True, overwrite=True, width=width, height=height,
                              frame_window=window, intermediate=lossless, sound=not lossless)
        total = time.perf_counter() - start
    frames = (window[1] - window[0]) if window else round(project.duration_ms * float(project.frame_rate) / 1000)
    return {"total_s": round(total, 2), "rasters_s": round(timings["rasters_s"], 2), "frames": frames,
            "s_per_frame": round(total / frames, 4),
            "s_per_frame_without_rasters": round((total - timings["rasters_s"]) / frames, 4)}


def same_pictures(project, folder: Path, width: int, height: int, window) -> dict:
    import numpy as np
    import media_engine as engine
    ffmpeg, _ffprobe = engine.discover_tools()
    frames = {}
    for name in ("old", "new"):
        target = folder / f"check-{name}.nut"
        export(project, target, old=name == "old", width=width, height=height, window=window, lossless=True)
        raw = subprocess.run([ffmpeg, "-v", "error", "-i", str(target), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                             capture_output=True, check=True, timeout=3600).stdout
        frames[name] = np.frombuffer(raw, np.uint8).astype(np.int16)
    difference = np.abs(frames["old"] - frames["new"])
    return {"window": list(window), "max": int(difference.max()), "mean": round(float(difference.mean()), 5),
            "samples_over_2": int((difference > 2).sum()), "samples": int(difference.size)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--width", type=int, default=1080)
    parser.add_argument("--height", type=int, default=2048)
    parser.add_argument("--seconds", type=int, default=3)
    parser.add_argument("--titles", type=int, default=8)
    parser.add_argument("--project", type=Path)
    parser.add_argument("--media-dir", type=Path)
    parser.add_argument("--mask-dir", type=Path)
    parser.add_argument("--window", type=int, nargs=2, metavar=("FIRST", "COUNT"))
    parser.add_argument("--check-height", type=int, default=512, help="size of the old / new picture check")
    parser.add_argument("--new-only", action="store_true")
    parser.add_argument("--label", default=time.strftime("%Y-%m-%d"))
    args = parser.parse_args()
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])  # noqa: F841 - editable graphics draw through Qt.
    import fonts
    fonts.register()
    with tempfile.TemporaryDirectory(prefix="cutroom-motion-profile-") as name:
        folder = Path(name)
        project = (real(args.project, args.media_dir, args.mask_dir) if args.project
                   else synthetic(folder, args.width, args.height, args.seconds, args.titles))
        window = (args.window[0], args.window[0] + args.window[1]) if args.window else None
        result = {"label": args.label, "size": f"{args.width}x{args.height}", "window": window,
                  "project": str(args.project or "synthetic"), "cpus": os.cpu_count()}
        result["new"] = export(project, folder / "new.mp4", old=False, width=args.width, height=args.height,
                               window=window)
        print("new", result["new"], flush=True)
        if not args.new_only:
            result["old"] = export(project, folder / "old.mp4", old=True, width=args.width, height=args.height,
                                   window=window)
            print("old", result["old"], flush=True)
            check_w = round(args.width * args.check_height / args.height / 2) * 2
            result["pictures"] = same_pictures(project, folder, check_w, args.check_height,
                                               window or (0, min(30, result["new"]["frames"])))
            print("pictures", result["pictures"], flush=True)
    out = REPO / "benchmarks" / f"motion-title-{args.label}.json"
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(out)


if __name__ == "__main__":
    main()
