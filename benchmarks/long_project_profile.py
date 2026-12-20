"""Long-project responsiveness: synthetic 60-minute, 200-clip timeline.

    .\\.venv\\Scripts\\python.exe -B -m benchmarks.long_project_profile --source test_media/sample_video.mp4 --output benchmarks/long-project-<label>.json

Measures UI-thread costs (open/replace, seek handler, effect edit, undo, save,
timeline paint, refresh) with the main-thread stall watchdog. Paused frames
are requested as in normal use but their render time is NOT part of these
UI-thread numbers. Source copied to Temp; hash checked.
"""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import statistics
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from benchmarks.runtime_profile import StallMonitor, digest, pump, summary  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--clips", type=int, default=200)
    parser.add_argument("--minutes", type=float, default=60)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a fresh report filename.")
    before = digest(args.source)
    app = QApplication.instance() or QApplication([])
    QMessageBox.exec = lambda self: QMessageBox.StandardButton.Ok
    monitor = StallMonitor(app)
    from main_window import MainWindow
    from effects import new_effect
    from project import Clip
    import media_engine as engine
    import project_store
    report = {"clips": args.clips, "minutes": args.minutes, "started": time.strftime("%Y-%m-%d %H:%M:%S")}
    with tempfile.TemporaryDirectory(prefix="cutroom-long-", ignore_cleanup_errors=True) as directory:
        root = Path(directory)
        copy = root / "source.mp4"
        shutil.copyfile(args.source, copy)
        source = engine.probe_media(copy)
        window = MainWindow(data_dir=root / "appdata", offer_recovery=False)
        window.resize(1366, 768)
        window.show()
        app.processEvents()
        window._error = lambda *a: report.setdefault("errors", []).append(a)
        project = deepcopy(window.editor.project)
        project.width, project.height, project.fps = source.width, source.height, 30
        project.sources = [source]
        track = next(t.id for t in project.tracks if t.kind == "Video")
        length = int(args.minutes * 60000 / args.clips)
        usable = source.duration_ms - length - 1000
        clips = []
        for index in range(args.clips):
            effects = [new_effect("color"), new_effect("transform")]
            effects[0].params["exposure"] = -.1
            clips.append(Clip(f"long-{index}", source.id, track, index * length, (index * 7919) % usable, length, effects))
        project.clips = clips
        project.validate()
        path = root / "long.cutroom.json"
        t = time.perf_counter()
        project_store.save_project(project, path)
        report["save_file_ms"] = round((time.perf_counter() - t) * 1000, 2)
        t = time.perf_counter()
        loaded = project_store.load_project(path)
        report["load_file_ms"] = round((time.perf_counter() - t) * 1000, 2)
        report["file_bytes"] = path.stat().st_size
        monitor.phase = "open"
        t = time.perf_counter()
        window._replace_project(loaded, saved=True)
        report["window_open_ms"] = round((time.perf_counter() - t) * 1000, 2)
        pump(app, 1.0)
        window._mode = "timeline"
        monitor.phase = "seek"
        seeks = []
        for position in range(0, int(args.minutes * 60000), int(args.minutes * 60000 / 25)):
            t = time.perf_counter()
            window._seek_timeline(position)
            seeks.append((time.perf_counter() - t) * 1000)
            pump(app, .05)
        report["seek_handler_ms"] = summary(seeks)
        monitor.phase = "edit"
        edits = []
        for index in (10, 100, 190):
            clip = window.editor.project.clips[index]
            window.timeline.set_selected(clip.id)
            t = time.perf_counter()
            window._edit(lambda clip=clip: window.editor.update_effect(clip.id, clip.effects[0].id, {"exposure": -.2}))
            edits.append((time.perf_counter() - t) * 1000)
            pump(app, .1)
        report["edit_ms"] = summary(edits)
        t = time.perf_counter()
        window._edit(window.editor.undo)
        report["undo_ms"] = round((time.perf_counter() - t) * 1000, 2)
        monitor.phase = "paint"
        paints = []
        for _ in range(5):
            t = time.perf_counter()
            window.timeline.grab()
            paints.append((time.perf_counter() - t) * 1000)
        report["timeline_paint_ms"] = summary(paints)
        refreshes = []
        for _ in range(3):
            t = time.perf_counter()
            window._refresh()
            refreshes.append((time.perf_counter() - t) * 1000)
        report["refresh_ms"] = summary(refreshes)
        monitor.phase = "save"
        window.project_path = root / "saved.cutroom.json"
        t = time.perf_counter()
        window.save()
        report["window_save_ms"] = round((time.perf_counter() - t) * 1000, 2)
        t = time.perf_counter()
        window.autosave()
        report["autosave_ms"] = round((time.perf_counter() - t) * 1000, 2)
        pump(app, .5)
        monitor.stop()
        report["ui_stalls_over_100ms"] = [{k: v for k, v in s.items() if k != "stack"} | {"top": (s["stack"] or [""])[-2:]}
                                          for s in monitor.stalls]
        window.live_preview.stop()
        window.editor.mark_saved()
        window.close()
        window.deleteLater()
        app.processEvents()
    assert digest(args.source) == before, "SOURCE MEDIA CHANGED"
    report["source_unchanged"] = True
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
    print(json.dumps({k: v for k, v in report.items() if k != "ui_stalls_over_100ms"}, indent=1))
    print("stalls:", [(s["phase"], s["gap_ms"]) for s in report["ui_stalls_over_100ms"]])


if __name__ == "__main__":
    main()
