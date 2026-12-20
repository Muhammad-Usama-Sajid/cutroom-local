"""Golden sample projects (owner's Continue Build Instructions, section 1, "Checking the command layer itself", 5):
a fixed set of projects is exported after each major change and compared with the renders approved earlier; only
the differences are shown.

    python golden_projects.py synthetic [--folder F]          make the synthetic set (until the owner's projects arrive)
    python golden_projects.py real [--folder F] [--rebuild] [NAME ...]   build the projects from the golden media
    python golden_projects.py check [--folder F] [--quick] [--exact]   export every project, compare with its approved render
    python golden_projects.py approve (NAME ... | --all) [--folder F]   accept the latest render as the approved one

The real set (golden_real.py) is made from test_media/golden; each file is checked against its SHA-256 before a
project is built and again before each render, and a project with a missing or changed file is skipped with the
reason. Only the approve command ever makes a render the expected one.

Folder (default C:\\Users\\<you>\\Cutroom-Golden, outside the repository because real projects are private):
    projects/<name>.cutroom      the golden projects (their media stays wherever the project points)
    current/<name>/              the latest render: frames/NN.png sampled from the export, sound.json, render.json
    approved/<name>/             the render the owner (or the first run) accepted
    reports/<date-time>/REPORT.md   only what differs, with approved | current | difference pictures

A render is the real export: media_engine.render_project on Export Media's default path (fast=True, the live
stand-ins, the path users export with since request 77); --exact renders the Reference-quality path (the exact
per-pixel formulas, about 10 times slower) so the gate can still check it; --quick exports at 360 lines for a fast
look. The approved render must come from the same path, else the comparison says so. Frames are compared by mean
absolute difference (0-255 per channel), sound by its loudness every 50 ms, so encoder noise on identical pictures
never counts as a change but any real change does.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import proc_guard

REPO = Path(__file__).resolve().parent
DEFAULT_FOLDER = Path.home() / "Cutroom-Golden"
FRAMES = 6
FRAME_TOLERANCE = 1.0        # Mean absolute difference (0-255) above which a sampled frame counts as changed.
SOUND_TOLERANCE_DB = 1.0     # Largest loudness difference over 50 ms windows (where either is above -60 dB).
SOUND_WINDOW = 800           # Samples per window at 16 kHz = 50 ms.
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _run(args: list, timeout: float = 600) -> subprocess.CompletedProcess:
    return proc_guard.run([str(a) for a in args], check=True, capture_output=True, timeout=timeout,
                          creationflags=_NO_WINDOW)


def sample_times(duration_ms: int, count: int = FRAMES) -> list[int]:
    """Evenly spread times, each in the middle of its slice (never exactly on a cut)."""
    return [round(duration_ms * (index + 0.5) / count) for index in range(count)]


def _loudness(ffmpeg: str, media: Path) -> list[float] | None:
    """Loudness (dBFS, floor -90) every 50 ms of the file's sound, or None without sound."""
    import numpy as np
    result = proc_guard.run([ffmpeg, "-v", "error", "-i", str(media), "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le",
                             "-"], capture_output=True, timeout=600, creationflags=_NO_WINDOW)
    if result.returncode != 0 or not result.stdout:
        return None
    samples = np.frombuffer(result.stdout, dtype="<i2").astype(np.float64) / 32768.0
    count = len(samples) // SOUND_WINDOW
    if count == 0:
        return []
    rms = np.sqrt(np.mean(samples[:count * SOUND_WINDOW].reshape(count, SOUND_WINDOW) ** 2, axis=1))
    return [round(float(value), 2) for value in 20 * np.log10(np.maximum(rms, 10 ** -4.5))]


def _qt_application():
    """Titles and other editable graphics are drawn with Qt, so a (windowless) application must exist. Qt's
    offscreen platform has no fonts of its own on Windows: without the system's font folder every title and caption
    of a golden render was drawn as empty boxes."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    if QApplication.instance() is None and os.name == "nt" and os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"))
    return QApplication.instance() or QApplication([])


def render(project_path: Path, out_dir: Path, *, quick: bool = False, exact: bool = False) -> dict:
    """Export ``project_path`` and keep what the comparison needs (sampled frames, loudness, facts). The export is
    Export Media's default (fast) path unless ``exact`` asks for the Reference-quality one."""
    sys.path.insert(0, str(REPO))
    from media_engine import discover_tools, render_project
    from project_store import load_project
    _qt_application()
    project = load_project(project_path)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    (out_dir / "frames").mkdir(parents=True)
    video = out_dir / "render.mp4"
    started = time.perf_counter()
    render_project(project, video, overwrite=True, height=360 if quick else None, fast=not exact)
    seconds = time.perf_counter() - started
    ffmpeg, _ffprobe = discover_tools()
    frames = []
    for number, at_ms in enumerate(sample_times(project.duration_ms)):
        name = f"frames/{number:02d}.png"
        _run([ffmpeg, "-v", "error", "-y", "-ss", f"{at_ms / 1000:.3f}", "-i", video, "-frames:v", "1", out_dir / name])
        frames.append({"time_ms": at_ms, "file": name})
    sound = _loudness(ffmpeg, video)
    (out_dir / "sound.json").write_text(json.dumps(sound), encoding="utf-8")
    info = {"project": project_path.stem, "duration_ms": project.duration_ms, "width": project.width,
            "height": project.height, "fps": str(project.fps), "quick": quick, "exact": exact,
            "export_s": round(seconds, 1), "frames": frames, "sound": sound is not None,
            "time": time.strftime("%Y-%m-%d %H:%M:%S")}
    (out_dir / "render.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
    video.unlink()  # The frames and loudness are the record; exports of real projects are large.
    return info


def _side_by_side(approved, current, path: Path) -> None:
    """approved | current | difference (x4), so a change is visible at a glance."""
    import cv2
    import numpy as np
    if approved.shape != current.shape:
        current = cv2.resize(current, (approved.shape[1], approved.shape[0]))
    difference = np.clip(np.abs(approved.astype(np.int16) - current.astype(np.int16)) * 4, 0, 255).astype(np.uint8)
    gap = np.full((approved.shape[0], 8, 3), 255, np.uint8)
    picture = np.hstack([approved, gap, current, gap, difference])
    if picture.shape[1] > 1800:
        scale = 1800 / picture.shape[1]
        picture = cv2.resize(picture, (1800, max(1, round(picture.shape[0] * scale))))
    cv2.imwrite(str(path), picture)


def compare(approved_dir: Path, current_dir: Path, pictures_dir: Path | None = None) -> list[str]:
    """What differs between an approved render and the current one (empty: identical within the tolerances)."""
    import cv2
    import numpy as np
    if not (approved_dir / "render.json").exists():
        return ["No approved render yet: check this one and approve it."]
    approved = json.loads((approved_dir / "render.json").read_text(encoding="utf-8"))
    current = json.loads((current_dir / "render.json").read_text(encoding="utf-8"))
    differences = []
    for key, label in (("duration_ms", "length"), ("width", "width"), ("height", "height"), ("fps", "frame rate"),
                       ("quick", "render size (quick or full)"), ("sound", "sound present")):
        if approved.get(key) != current.get(key):
            differences.append(f"The {label} changed: {approved.get(key)} -> {current.get(key)}.")
    # Renders approved before the fast path existed have no "exact" fact: they are exact. The two paths differ by
    # design (the stand-ins resample and round differently), so a path change is named, not reported frame by frame.
    if approved.get("exact", True) != current.get("exact", True):
        paths = {True: "exact (Reference quality)", False: "fast (Export Media's default)"}
        differences.append(f"The render path changed: {paths[approved.get('exact', True)]} -> "
                           f"{paths[current.get('exact', True)]}; approve this render once to compare like with like.")
    for old, new in zip(approved["frames"], current["frames"]):
        before = cv2.imread(str(approved_dir / old["file"]), cv2.IMREAD_COLOR)
        after = cv2.imread(str(current_dir / new["file"]), cv2.IMREAD_COLOR)
        if before is None or after is None:
            differences.append(f"Frame at {new['time_ms'] / 1000:.2f} s could not be read.")
            continue
        if before.shape != after.shape:
            differences.append(f"Frame at {new['time_ms'] / 1000:.2f} s changed size: {before.shape} -> {after.shape}.")
            continue
        mean = float(np.abs(before.astype(np.int16) - after.astype(np.int16)).mean())
        if mean > FRAME_TOLERANCE:
            note = f"Frame at {new['time_ms'] / 1000:.2f} s differs (mean difference {mean:.1f} of 255)."
            if pictures_dir is not None:
                pictures_dir.mkdir(parents=True, exist_ok=True)
                picture = pictures_dir / f"{current['project']}-{Path(new['file']).stem}.png"
                _side_by_side(before, after, picture)
                note += f" See {picture.name} (approved | current | difference x4)."
            differences.append(note)
    old_sound = json.loads((approved_dir / "sound.json").read_text(encoding="utf-8"))
    new_sound = json.loads((current_dir / "sound.json").read_text(encoding="utf-8"))
    if old_sound and new_sound:
        if abs(len(old_sound) - len(new_sound)) > 1:
            differences.append(f"The sound's length changed: {len(old_sound) * 0.05:.2f} s -> {len(new_sound) * 0.05:.2f} s.")
        worst, at = 0.0, 0
        for index, (a, b) in enumerate(zip(old_sound, new_sound)):
            if max(a, b) > -60 and abs(a - b) > worst:
                worst, at = abs(a - b), index
        if worst > SOUND_TOLERANCE_DB:
            differences.append(f"The sound differs by up to {worst:.1f} dB (at {at * 0.05:.2f} s).")
    return differences


def projects(folder: Path) -> list[Path]:
    return sorted((folder / "projects").glob("*.cutroom"))


def check(folder: Path = DEFAULT_FOLDER, *, quick: bool = False, exact: bool = False,
          names: list[str] | None = None) -> dict:
    """Render every golden project, compare with its approved render and write a report of the differences only."""
    sys.path.insert(0, str(REPO))
    import golden_real
    stamp = time.strftime("%Y%m%d-%H%M%S")
    report_dir = folder / "reports" / stamp
    results, skipped = {}, {}
    hasher = golden_real.Hasher()
    started = time.perf_counter()
    for path in projects(folder):
        if names and path.stem not in names:
            continue
        current = folder / "current" / path.stem
        # A project made from the golden media is rendered only from the very files it was built (and approved)
        # with: a missing or changed file skips it, and its old render is removed so it cannot be approved.
        problems = golden_real.before_render(path, hasher)
        if problems:
            if current.exists():
                shutil.rmtree(current)
            skipped[path.stem] = problems
            results[path.stem] = {"export_s": None, "skipped": True, "differences": problems}
            continue
        try:
            info = render(path, current, quick=quick, exact=exact)
            differences = golden_real.after_load(path)
            differences += compare(folder / "approved" / path.stem, current, report_dir / "pictures")
            results[path.stem] = {"export_s": info["export_s"], "differences": differences}
        except Exception as error:  # noqa: BLE001 - one broken project must not hide the others' results
            results[path.stem] = {"export_s": None, "differences": [f"The export failed: {type(error).__name__}: {error}"]}
    seconds = round(time.perf_counter() - started, 1)
    changed = {name: result for name, result in results.items() if result["differences"] and name not in skipped}
    exported = len(results) - len(skipped)
    lines = [f"# Golden projects - {time.strftime('%Y-%m-%d %H:%M')}", "",
             f"{exported} project(s) exported{' (quick, 360 lines)' if quick else ''}"
             f"{' on the exact path' if exact else ''} in {seconds:g} s; "
             f"{exported - len(changed)} identical to the approved render, {len(changed)} with differences"
             f"{f', {len(skipped)} skipped' if skipped else ''}.", ""]
    for name, result in changed.items():
        lines += [f"## {name}", ""] + [f"- {item}" for item in result["differences"]] + [""]
    for name, problems in skipped.items():
        lines += [f"## {name} (skipped, not exported)", ""] + [f"- {item}" for item in problems] + [""]
    if changed:
        lines += ["If a difference is intended, approve it: `python golden_projects.py approve <name>`.", ""]
    if skipped:
        lines += ["A skipped project needs its files back as they were recorded, or a rebuild "
                  "(`python golden_projects.py real --rebuild <name>`) and a new approval.", ""]
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / "REPORT.md").write_text("\n".join(lines), encoding="utf-8")
    return {"report": str(report_dir / "REPORT.md"), "results": results, "changed": sorted(changed),
            "skipped": sorted(skipped), "seconds": seconds}


def approve(folder: Path = DEFAULT_FOLDER, names: list[str] | None = None) -> list[str]:
    """Accept the latest renders (all, or ``names``) as the approved ones. Only a complete render (one with its
    render.json) can be approved: an export that failed half way never becomes the expected result."""
    done = []
    for current in sorted((folder / "current").glob("*")):
        if current.is_dir() and (current / "render.json").exists() and (names is None or current.name in names):
            target = folder / "approved" / current.name
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(current, target)
            done.append(current.name)
    return done


# ----------------------------------------------------------------------------- the synthetic set
def make_synthetic(folder: Path = DEFAULT_FOLDER, *, width: int = 1280, height: int = 720, seconds: float = 4.0,
                   only: tuple[str, ...] | None = None) -> list[Path]:
    """Short projects that touch the main parts of the render path (until the owner's own projects arrive):
    colour + title + music with fades; a vertical Short with zoom and word-pop captions; noise and particles;
    a cross dissolve between two clips, one at half speed."""
    sys.path.insert(0, str(REPO))
    from effects import Graphic
    from media_engine import discover_tools, probe_media
    from project import Editor, Project
    from project_store import save_project
    ffmpeg, _ffprobe = discover_tools()
    media, out = folder / "media", folder / "projects"
    media.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    length = int(seconds * 1000)
    picture, tone = media / f"picture-{width}x{height}.mp4", media / "music.wav"
    if not picture.exists():
        _run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={width}x{height}:r=30:d={seconds * 2 + 2}",
              "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={seconds * 2 + 2}", "-c:v", "libx264",
              "-preset", "veryfast", "-crf", "20", "-g", "30", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", picture])
    if not tone.exists():
        _run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i",
              f"sine=frequency=660:sample_rate=48000:duration={seconds + 1}", tone])

    def talk(editor):
        source = editor.add_source(probe_media(picture))
        clip = editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=length)
        color = editor.add_effect(clip, "color")
        editor.update_effect(clip, color, {"exposure": 0.15, "saturation": 1.2})
        editor.add_graphic(Graphic(kind="text", text="Golden title", x=width // 10, y=height * 3 // 4,
                                   width=width * 8 // 10, height=height // 8, font_size=max(12, height // 14),
                                   color="#ffffff"), "v2", 0, length, name="Title")
        music = editor.add_clip(editor.add_source(probe_media(tone)), "a1", start_ms=0, in_ms=0, duration_ms=length)
        editor.set_clip_audio(music, gain_db=-6.0, fade_in_ms=500, fade_out_ms=500)

    def short(editor):
        editor.set_sequence_settings(width=height, height=width, fps=30)
        source = editor.add_source(probe_media(picture))
        clip = editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=length)
        transform = editor.add_effect(clip, "transform")
        editor.update_effect(clip, transform, {"scale": 1.8})
        editor.add_graphic(Graphic(kind="text", text="Word pop captions here", x=height // 12, y=width * 2 // 3,
                                   width=height * 10 // 12, height=width // 10, font_size=max(12, width // 24),
                                   color="#ffffff", highlight_color="#ffd400", highlight_animation="pop"),
                           "v2", 0, length)

    def motion(editor):
        editor.add_graphic(Graphic(kind="noise", x=0, y=0, width=width, height=height, noise_speed=1.0), "v1", 0, length)
        editor.add_graphic(Graphic(kind="particles", x=0, y=0, width=width, height=height, particle_count=60),
                           "v2", 0, length)

    def dissolve(editor):
        source = editor.add_source(probe_media(picture))
        half = length // 2
        first = editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=half)
        second = editor.add_clip(source, "v1", start_ms=half, in_ms=length, duration_ms=half)
        editor.set_clip_speed(second, 0.5)
        editor.add_transition(first, second, "cross_dissolve", min(1000, half // 2))

    built = []
    for name, fill in (("talk-color-title-music", talk), ("short-vertical-captions", short),
                       ("motion-noise-particles", motion), ("dissolve-and-slow-motion", dissolve)):
        if only and name not in only:
            continue
        path = out / f"{name}.cutroom"
        if not path.exists():
            project = Project.new(name)
            editor = Editor(project)
            editor.set_sequence_settings(width=width, height=height, fps=30)
            fill(editor)
            save_project(editor.project, path)
        built.append(path)
    return built


def main(argv=None) -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("synthetic", "real", "check", "approve"):
        sub = commands.add_parser(name)
        sub.add_argument("--folder", type=Path, default=DEFAULT_FOLDER)
        if name == "real":
            sub.add_argument("--rebuild", action="store_true", help="make existing projects again")
            sub.add_argument("names", nargs="*")
        if name == "check":
            sub.add_argument("--quick", action="store_true")
            sub.add_argument("--exact", action="store_true",
                             help="render the Reference-quality (exact) path instead of Export Media's default")
            sub.add_argument("names", nargs="*")
        if name == "approve":
            sub.add_argument("names", nargs="*")
            sub.add_argument("--all", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "synthetic":
        for path in make_synthetic(args.folder):
            print(path)
        return 0
    if args.command == "real":
        sys.path.insert(0, str(REPO))
        import golden_real
        result = golden_real.build(args.folder, names=args.names or None, rebuild=args.rebuild)
        print(golden_real.summary(result))
        return 1 if result["skipped"] else 0
    if args.command == "approve":
        if not args.names and not args.all:
            parser.error("name the projects to approve, or --all")
        print("Approved:", ", ".join(approve(args.folder, None if args.all else args.names)) or "nothing")
        return 0
    result = check(args.folder, quick=args.quick, exact=args.exact, names=args.names or None)
    print(Path(result["report"]).read_text(encoding="utf-8"))
    return 1 if result["changed"] or result["skipped"] else 0


if __name__ == "__main__":
    sys.exit(main())
