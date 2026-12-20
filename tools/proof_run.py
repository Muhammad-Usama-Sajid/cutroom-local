"""The proof run (PLAN_FINISHED_PRODUCT.md, stage 1): edit the proof set with NO words, the way the owner will use
Cutroom, and write one scorecard.

    .\\.venv\\Scripts\\python.exe -B tools\\proof_run.py                       # the proof set, a new run folder
    .\\.venv\\Scripts\\python.exe -B tools\\proof_run.py --out <run folder>    # go on with a stopped run
    .\\.venv\\Scripts\\python.exe -B tools\\proof_run.py --words "no music" a.mov b.mov

The proof set lives outside git in D:\\projects\\Cutroom-Proof (PROOF_HOME): videos.txt lists the videos (one path a
line), runs\\<date-time>\\ holds each run. A run has its OWN data folder (<run>\\data): the owner's
%LOCALAPPDATA%\\Cutroom Local is only READ, once, to copy his models (into PROOF_HOME\\models, made once), his Vidu
rules (his caption speed and the like) and his free stock keys (Pexels, Pixabay only) - nothing is ever written there.

Each video goes through vidu_overnight.Runner in a real (offscreen) window: a new project, the edit (the chosen AI,
Claude Code by default, with the review), the project saved, the MP4 exported and checked. A dialog that would wait
for a person is closed and written in the log. At the end: SCORECARD.md and scorecard.json (the numbers of the
plan's section 2 that can be measured) and a contact sheet of each video (a frame every 4 seconds)."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
PROOF_HOME = Path(os.environ.get("CUTROOM_PROOF_HOME", r"D:\projects\Cutroom-Proof"))
OWNER_DATA = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Cutroom Local"
MODEL_FOLDERS = ("aligner", "inpaint", "mediapipe", "object-mask", "opencv", "open_nsfw", "quran_asr", "semantic",
                 "speakers", "speech_enhance", "video_map", "vocal_separator")
WHISPER = ROOT / "test_media" / "models" / "ggml-large-v3-turbo-q5_0.bin"
STILL_LIMIT_S = 4.0      # The plan: something new on screen every 2 to 4 seconds.


def owner_models() -> Path:
    """PROOF_HOME\\models: a copy of the owner's model folders (made once; his folder is only read)."""
    target = PROOF_HOME / "models"
    for name in MODEL_FOLDERS:
        source, copy = OWNER_DATA / "models" / name, target / name
        if source.is_dir() and not copy.exists():
            shutil.copytree(source, copy)
    return target


def prepare_data(run: Path) -> Path:
    data = run / "data"
    models = data / "models"
    if not models.exists():
        shutil.copytree(owner_models(), models)  # A real copy (never a link: deleting a run must not reach his data).
    # His Vidu rules (caption speed ...), his AI settings and the consent he already gave for Claude: without the
    # consent the fresh folder asked again, nobody answered, and the first run's edit stopped (1 Dec 2026). His keys
    # (ai/keys.json, encrypted for his account) are never copied.
    # engines.json says where the animation engines live (the first run had none: "The HyperFrames install ... was
    # not found", so no story was made).
    for part in (("vidu", "rules.json"), ("ai", "consent.json"), ("ai", "settings.json"), ("engines.json",)):
        source, copy = OWNER_DATA.joinpath(*part), data.joinpath(*part)
        if source.is_file() and not copy.exists():
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, copy)
    copy_stock_keys(data, run / "run.log")
    return data


STOCK_KEYS = ("extensions-data", "asset-hub", "secrets.json")


def copy_stock_keys(data: Path, log: Path) -> list[str]:
    """His free stock keys (Pexels, Pixabay: stock_broll.VIDEO_SOURCES) from the Asset Hub's secrets file into the
    run's data folder, so the run's B-roll is real video (the second proof run had no key: 2-3 photos a video).
    ONLY those entries are copied, still encrypted for his Windows account; no other key (AI keys ...) ever. A
    missing or unreadable file copies nothing and writes a line in the run log. Returns the names copied."""
    from stock_broll import VIDEO_SOURCES
    source, target = OWNER_DATA.joinpath(*STOCK_KEYS), data.joinpath(*STOCK_KEYS)
    try:
        stored = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        stored, why = {}, f"cannot be read ({type(error).__name__})"
    else:
        why = "has no Pexels or Pixabay key"
    stock = {name: value for name, value in (stored.items() if isinstance(stored, dict) else ())
             if name in VIDEO_SOURCES and isinstance(value, str) and value}
    if not stock:
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as stream:
            stream.write(f"{time.strftime('%H:%M:%S')} no stock keys copied: {source} {why}; the B-roll is photos "
                         "from the free sources.\n")
        return []
    try:
        kept = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        kept = {}
    kept = {name: value for name, value in (kept.items() if isinstance(kept, dict) else ()) if name in VIDEO_SOURCES}
    kept.update(stock)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(kept, indent=1), encoding="utf-8")
    return sorted(stock)


def proof_videos() -> list[str]:
    listing = PROOF_HOME / "videos.txt"
    if not listing.is_file():
        return []
    return [line.strip().strip('"') for line in listing.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")]


# ----------------------------------------------------------------------------- the scorecard
def _minutes(item: dict) -> float | None:
    try:
        began = time.mktime(time.strptime(item["started"], "%Y-%m-%d %H:%M:%S"))
        ended = time.mktime(time.strptime(item["ended"], "%Y-%m-%d %H:%M:%S"))
    except (KeyError, ValueError):
        return None
    return round((ended - began) / 60, 1)


def project_numbers(path) -> dict:
    """What the saved edit holds: caption lines, graphics, B-roll, story beats, cuts, and the longest stretch with
    nothing new on screen (a cut, a graphic, a B-roll or a zoom key starting)."""
    from project_store import load_project
    project = load_project(path)
    sources = {source.id: source for source in project.sources}
    tracks = {track.id: track for track in project.tracks}
    videos = [track.id for track in project.tracks if track.kind == "Video"]
    main = videos[0] if videos else ""
    numbers = {"captions": 0, "graphics": 0, "broll": 0, "story": 0, "cuts": 0}
    events = set()
    for clip in project.clips:
        track = tracks.get(clip.track_id)
        source = sources.get(clip.source_id)
        if track is None or source is None or track.kind != "Video":
            continue
        name = (track.name or "").casefold()
        if name.startswith("caption"):
            numbers["captions"] += 1
            continue
        events.add(int(clip.start_ms))
        if clip.track_id == main:
            numbers["cuts"] += 1
            for effect in clip.effects or []:
                for key in (getattr(effect, "keyframes", None) or {}).values():
                    for frame in key or []:
                        at = frame.get("time_ms") if isinstance(frame, dict) else getattr(frame, "time_ms", None)
                        if isinstance(at, (int, float)):
                            events.add(int(clip.start_ms) + int(at))
        elif name.startswith("story"):
            numbers["story"] += 1
        elif source.media_type == "Graphic" or getattr(source, "graphic", None) is not None:
            numbers["graphics"] += 1
        else:
            numbers["broll"] += 1
    numbers["cuts"] = max(0, numbers["cuts"] - 1)
    end = int(project.duration_ms)
    marks = sorted(at for at in events | {0, end} if 0 <= at <= end)
    gaps = [(high - low) / 1000 for low, high in zip(marks, marks[1:])]
    numbers["longest_still_s"] = round(max(gaps), 1) if gaps else 0.0
    numbers["still_over_limit"] = sum(1 for gap in gaps if gap > STILL_LIMIT_S)
    return numbers


def contact_sheet(mp4: Path) -> str:
    import media_engine
    ffmpeg, _probe = media_engine.discover_tools()
    sheet = mp4.with_name(mp4.stem + " - sheet.png")
    try:
        subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(mp4), "-vf", "fps=1/4,scale=270:-1,tile=8x2",
                        "-frames:v", "1", str(sheet)], check=True, capture_output=True, timeout=600)
    except (OSError, subprocess.SubprocessError):
        return ""
    return str(sheet)


def scorecard(run: Path, store) -> list[dict]:
    rows = []
    for item in store.items:
        checks = item.get("checks") or {}
        row = {"video": Path(item["file"]).name, "words": item.get("words") or "(none: standing order)",
               "status": item.get("status"), "error": item.get("error", ""), "minutes": _minutes(item),
               "length_s": checks.get("seconds"), "lufs": checks.get("lufs"), "peak": checks.get("peak"),
               "black_flashes": len(checks.get("black_frames") or []),
               "blurred_speaker": checks.get("soft_picture") or [],
               "left_out": sum(1 for line in item.get("used") or [] if "Not done" in str(line))
               + str(item.get("notes", "")).count("Not done"),
               "mp4": item.get("mp4", ""), "project": item.get("project", "")}
        if item.get("project") and Path(item["project"]).is_file():
            try:
                row.update(project_numbers(item["project"]))
            except Exception as error:  # noqa: BLE001 - the row says the project could not be read
                row["project_error"] = str(error)[:200]
        if row["mp4"] and Path(row["mp4"]).is_file():
            row["sheet"] = contact_sheet(Path(row["mp4"]))
        rows.append(row)
    (run / "scorecard.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = ["# Proof run scorecard", "", f"Run folder: {run}", f"Written {time.strftime('%Y-%m-%d %H:%M')}.", "",
             "| Video | Result | Minutes | Length s | Captions | Graphics | Story | B-roll | Cuts | Longest still s | "
             f"Stills > {STILL_LIMIT_S:g} s | Left out | LUFS | Black flashes | Owner's mark |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for row in rows:
        result = "edited" if row["status"] == "done" else f"FAILED: {row['error'][:80]}"
        lines.append(f"| {row['video']} | {result} | {row['minutes']} | {row['length_s']} | {row.get('captions', '-')} "
                     f"| {row.get('graphics', '-')} | {row.get('story', '-')} | {row.get('broll', '-')} | "
                     f"{row.get('cuts', '-')} | {row.get('longest_still_s', '-')} | "
                     f"{row.get('still_over_limit', '-')} | {row['left_out']} | {row['lufs']} | "
                     f"{row['black_flashes']} | |")
    lines += ["", "The owner's mark (out of 10) is written by hand after he watches each video.", ""]
    for row in rows:
        lines += [f"## {row['video']}", "", f"- Words: {row['words']}", f"- Video: {row['mp4'] or '-'}",
                  f"- Contact sheet: {row.get('sheet') or '-'}", f"- Project: {row['project'] or '-'}", ""]
    (run / "SCORECARD.md").write_text("\n".join(lines), encoding="utf-8")
    return rows


# ----------------------------------------------------------------------------- the run
def close_modals(app, log: Path):
    """A timer that closes any dialog waiting for a person (nobody is there) and writes what it said."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QDialog, QMessageBox

    def check():
        widget = app.activeModalWidget()
        if widget is None:
            return
        text = widget.text() if isinstance(widget, QMessageBox) else widget.windowTitle()
        # A dialog in a no-words edit is itself a fault (he will not be there to answer): printed for the console.
        print(time.strftime("%H:%M:%S"), "FAULT: a dialog waited for a person and was closed:", text[:200],
              flush=True)
        with log.open("a", encoding="utf-8") as stream:
            stream.write(f"{time.strftime('%H:%M:%S')} closed a dialog: {text}\n")
        if isinstance(widget, QMessageBox):
            widget.done(QMessageBox.StandardButton.Ok)
        elif isinstance(widget, QDialog):
            widget.reject()
        else:
            widget.close()
    timer = QTimer()
    timer.timeout.connect(check)
    timer.start(1000)
    return timer


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("videos", nargs="*")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--words", default="", help="the same words for every video (default: none)")
    parser.add_argument("--engine", default="claude_cli")
    parser.add_argument("--score-only", action="store_true", help="write the scorecard of a finished run")
    args = parser.parse_args()
    run = args.out or PROOF_HOME / "runs" / time.strftime("%Y-%m-%d_%H%M")
    run.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    if WHISPER.is_file():
        os.environ.setdefault("CUTROOM_WHISPER_MODEL", str(WHISPER))
    sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)
    data = prepare_data(run)
    from PySide6.QtWidgets import QApplication
    import main as cutroom_main
    import vidu_overnight
    app = QApplication.instance() or QApplication([])
    cutroom_main.configure_application(app)
    store = vidu_overnight.QueueStore(data)
    if args.score_only:
        scorecard(run, store)
        print(run / "SCORECARD.md")
        return 0
    if not store.items:
        videos = args.videos or proof_videos()
        if not videos:
            print(f"No videos: give them on the command line or list them in {PROOF_HOME / 'videos.txt'}.")
            return 2
        store.set_queue([(video, args.words) for video in videos], run / "out")
    from main_window import MainWindow
    window = MainWindow(data_dir=data, offer_recovery=False)
    window.resize(1600, 900)
    window.show()
    window.vidu.show_chat()
    window.vidu.chat.choose_engine(args.engine)
    guard = close_modals(app, run / "run.log")
    runner = vidu_overnight.Runner(window, store)
    runner.progress.connect(lambda words: print(time.strftime("%H:%M:%S"), words, flush=True))
    runner.finished.connect(app.quit)
    if not runner.start():
        print("Nothing left to edit in this run.")
    else:
        app.exec()
    guard.stop()
    rows = scorecard(run, vidu_overnight.QueueStore(data))
    window.editor.mark_saved()
    window.close()
    print(run / "SCORECARD.md")
    return 0 if all(row["status"] == "done" for row in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
