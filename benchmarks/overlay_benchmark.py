"""The fast motion-overlay engine on this PC (overlay_renderer.py; the owner's request 102: heavy motion graphics
on real footage must be FAST).

A 90-second 1080 x 1920 clip of real footage (C:\\Users\\user\\Videos\\CutroomAgent\\fam\\fam.mp4 looped, read
only; or the repo's test_media/sample_video.mp4) gets about 40 overlay layers spread over the time: Lottie icons
from the rlottie samples in the research lab (read in place, never copied or shipped), glowing shapes with a
draw-on outline, Urdu and English titles with glows, and light sprites blended with "screen". Measured:
  prep      the 90 s source clip made once (not part of the overlay's cost)
  overlay   every overlay frame drawn by N processes, handed to a null sink (the drawing alone)
  total     overlay + FFmpeg's overlay filter + the encoder (NVENC when this PC's test passes), end to end
Four frames of the result are saved as PNG for a look.

  .\\.venv\\Scripts\\python.exe benchmarks\\overlay_benchmark.py --out <folder> [--seconds 90] [--workers 6]
      [--encoder auto|libx264|h264_nvenc] [--skip-overlay-only] [--pixel-format yuva420p,rgba --repeat 2]
"""

from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import overlay_renderer  # noqa: E402

FAM = Path(r"C:\Users\user\Videos\CutroomAgent\fam\fam.mp4")
SAMPLE = ROOT / "test_media" / "sample_video.mp4"
LOTTIE_DIR = Path(r"D:\projects\CutroomResearchLab\repos\Samsung__rlottie\example\resource")
LOTTIES = ["confetti.json", "4479-fireworks.json", "1643-exploding-star.json", "eid_mubarak.json",
           "balloons_with_string.json", "fingerprint_success.json", "heart.json", "like.json", "bell.json",
           "done.json", "glow_loading.json", "1667-firework.json"]
TITLES = [("ur", "اللہ کے نام سے شروع"), ("en", "The best of you"), ("ur", "صبر کا پھل میٹھا ہے"),
          ("en", "Family is a gift"), ("ur", "ماں باپ کی خدمت"), ("en", "Watch till the end"),
          ("ur", "سچ بولو"), ("en", "Share with your family")]
W, H, FPS = 1080, 1920, 30


def make_source(out: Path, seconds: int, ffmpeg: str) -> float:
    """A ``seconds`` long 1080 x 1920 H.264 clip of real footage (looped), made once."""
    source = FAM if FAM.is_file() else SAMPLE
    started = time.perf_counter()
    subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-stream_loop", "-1", "-i", str(source),
                    "-t", str(seconds), "-vf", f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
                    f"fps={FPS}", "-c:v", "h264_nvenc", "-preset", "p4", "-cq", "21", "-pix_fmt", "yuv420p",
                    "-an", str(out)], check=True)
    return time.perf_counter() - started


def make_sprite(path: Path) -> None:
    """A soft light flare on black (for the screen blend), drawn with Qt."""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QColor, QImage, QPainter, QRadialGradient
    image = QImage(512, 512, QImage.Format.Format_RGB32)
    image.fill(QColor(0, 0, 0))
    painter = QPainter(image)
    gradient = QRadialGradient(QPointF(256, 256), 256)
    gradient.setColorAt(0.0, QColor(255, 250, 220))
    gradient.setColorAt(0.25, QColor(255, 200, 90))
    gradient.setColorAt(1.0, QColor(0, 0, 0))
    painter.fillRect(image.rect(), gradient)
    painter.end()
    image.save(str(path))


def star_path(cx: float, cy: float, outer: float, inner: float, points: int = 5) -> list:
    path = []
    for i in range(points * 2):
        radius = outer if i % 2 == 0 else inner
        angle = math.pi * i / points - math.pi / 2
        path.append(["M" if i == 0 else "L", cx + radius * math.cos(angle), cy + radius * math.sin(angle)])
    return path + [["Z"]]


def build_plan(seconds: int, sprite: Path, groups: int = 32) -> dict:
    """``groups`` groups spread evenly over ``seconds`` (32 groups = 40 layers: every fourth group is a glowing star
    with a ring); each group lasts 4-8 s."""
    layers = []
    lotties = [LOTTIE_DIR / name for name in LOTTIES if (LOTTIE_DIR / name).is_file()]
    duration = seconds * 1000
    step = duration // groups
    for n in range(groups):
        start = n * step
        length = min(4000 + (n % 5) * 1000, duration - start)
        kind = n % 4
        x = 200 + (n * 263) % 680
        y = 300 + (n * 431) % 1300
        enter = [{"t": 0, "v": 0.0, "ease": "Enter"}, {"t": 450, "v": 1.0}]
        if kind == 0 and lotties:
            layers.append({"id": f"lottie-{n}", "kind": "lottie", "file": str(lotties[n // 4 % len(lotties)]),
                           "size": [380, 380], "start_ms": start, "duration_ms": length,
                           "transform": {"x": x, "y": y, "scale": enter}})
        elif kind == 1:
            lang, words = TITLES[(n // 4) % len(TITLES)]
            layers.append({"id": f"title-{n}", "kind": "text", "text": words,
                           "font": "Noto Nastaliq Urdu" if lang == "ur" else "Noto Sans",
                           "font_size": 84 if lang == "ur" else 76, "max_width": 960, "fill": "#FFFFFF",
                           "stroke": {"color": "#1A1A1A", "width": 3}, "start_ms": start, "duration_ms": length,
                           "glow": {"color": "#FFD23C", "radius": 14, "strength": 0.9},
                           "transform": {"x": W / 2, "y": [{"t": 0, "v": 1650.0, "ease": "Enter"}, {"t": 500,
                                                                                                    "v": 1560.0}],
                                         "opacity": [{"t": 0, "v": 0.0, "ease": "Ease Out"}, {"t": 300, "v": 1.0},
                                                     {"t": length - 300, "v": 1.0, "ease": "Ease In"},
                                                     {"t": length, "v": 0.0}]}})
        elif kind == 2:
            layers.append({"id": f"icon-{n}", "kind": "shape", "shape": "path", "path": star_path(0, 0, 90, 40),
                           "fill": {"type": "radial", "cx": 0, "cy": 0, "r": 90,
                                    "stops": [[0, "#FFF7C2"], [1, "#FFB300"]]},
                           "stroke": {"color": "#FFFFFF", "width": 6}, "start_ms": start, "duration_ms": length,
                           "glow": {"color": "#FFC400", "radius": 20, "strength": 1.0},
                           "transform": {"x": x, "y": y, "draw": [{"t": 0, "v": 0.0, "ease": "Move"},
                                                                  {"t": 800, "v": 1.0}],
                                         "rotation": [{"t": 0, "v": 0.0}, {"t": length, "v": 120.0}],
                                         "scale": enter}})
            layers.append({"id": f"ring-{n}", "kind": "shape", "shape": "ellipse", "width": 260, "height": 260,
                           "fill": None, "stroke": {"color": "#7FE3FF", "width": 8}, "start_ms": start,
                           "duration_ms": length, "glow": {"color": "#38C8FF", "radius": 16, "strength": 0.8},
                           "transform": {"x": x, "y": y, "draw": [{"t": 0, "v": 0.0, "ease": "Move"},
                                                                  {"t": 900, "v": 1.0}]}})
        else:
            layers.append({"id": f"light-{n}", "kind": "sprite", "file": str(sprite), "size": [700, 700],
                           "blend": "screen", "start_ms": start, "duration_ms": length,
                           "transform": {"x": [{"t": 0, "v": -200.0}, {"t": length, "v": W + 200.0}], "y": y,
                                         "opacity": [{"t": 0, "v": 0.0}, {"t": 400, "v": 0.85},
                                                     {"t": length - 400, "v": 0.85}, {"t": length, "v": 0.0}]}})
    return {"width": W, "height": H, "fps": FPS, "duration_ms": duration, "layers": layers}


def grab_frames(ffmpeg: str, video: Path, folder: Path, times: list[float]) -> list[str]:
    paths = []
    for t in times:
        path = folder / f"{video.stem}-{t:05.1f}s.png"
        subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{t}", "-i", str(video),
                        "-frames:v", "1", "-vf", "scale=540:-2", str(path)], check=True)
        paths.append(str(path))
    return paths


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True, help="a folder for the clip, the result and the frames")
    parser.add_argument("--seconds", type=int, default=90)
    parser.add_argument("--workers", type=int, default=None)
    parser.add_argument("--groups", type=int, default=32, help="32 groups = 40 layers")
    parser.add_argument("--encoder", default="auto")
    parser.add_argument("--skip-overlay-only", action="store_true")
    parser.add_argument("--pixel-format", default="yuva420p", help="what FFmpeg is sent; a list A / B alternates")
    parser.add_argument("--repeat", type=int, default=1, help="rounds of the A / B")
    args = parser.parse_args()
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])  # noqa: F841 - Qt shapes the titles.
    import media_engine
    ffmpeg = media_engine.discover_tools()[0]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    source = out / f"source-{args.seconds}s-{W}x{H}.mp4"
    result = {"date": time.strftime("%Y-%m-%d %H:%M"), "cpus": os.cpu_count(), "seconds": args.seconds,
              "size": [W, H], "fps": FPS}
    result["prep_s"] = round(make_source(source, args.seconds, ffmpeg), 1) if not source.is_file() else 0.0
    sprite = out / "light-flare.png"
    make_sprite(sprite)
    plan = build_plan(args.seconds, sprite, args.groups)
    result["layers"] = len(plan["layers"])
    result["layer_kinds"] = {kind: sum(1 for layer in plan["layers"] if layer["kind"] == kind)
                             for kind in overlay_renderer.KINDS}
    started = time.perf_counter()
    compiled = overlay_renderer.compile_plan(plan)
    result["compile_s"] = round(time.perf_counter() - started, 2)
    frames = overlay_renderer.frame_count(compiled)
    result["frames"] = frames
    active = [sum(1 for layer in compiled["layers"] if 0 <= overlay_renderer.frame_time_ms(compiled, f)
                  - layer["start_ms"] < layer["duration_ms"]) for f in range(frames)]
    result["layers_on_screen"] = {"mean": round(sum(active) / frames, 1), "max": max(active)}
    result["runs"] = []
    output = None
    # A / B alternating (benchmarks/budgets' rule): each round runs every pixel format once.
    for round_number in range(args.repeat):
        for pixel_format in args.pixel_format.split(","):
            run = {"round": round_number + 1, "pixel_format": pixel_format}
            if not args.skip_overlay_only:
                report = overlay_renderer.stream_frames(compiled, lambda index, view: None, workers=args.workers,
                                                        pixel_format=pixel_format)
                run["overlay_only_s"] = round(report["seconds"], 1)
                run["overlay_only_fps"] = round(frames / report["seconds"], 1)
            output = out / f"overlay-result-{args.seconds}s-{len(plan['layers'])}-{pixel_format}.mp4"
            report = overlay_renderer.render_over_video(compiled, source, output, encoder=args.encoder,
                                                        workers=args.workers, pixel_format=pixel_format)
            run.update(total_s=round(report["total_seconds"], 1), total_fps=round(frames / report["total_seconds"],
                                                                                  1),
                       encoder=report["encoder"], workers=report["workers"], output=str(output))
            result["runs"].append(run)
            print(run, flush=True)
    times = [t for t in (10.5, 33.0, 56.4, 80.2) if t < args.seconds] or [args.seconds / 2]
    result["frames_png"] = grab_frames(ffmpeg, output, out, times)
    name = f"overlay-benchmark-{len(plan['layers'])}-{time.strftime('%H%M')}.json"
    (out / name).write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
