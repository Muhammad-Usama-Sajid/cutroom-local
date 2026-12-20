"""Bounded native Windows app smoke; muted, no claim of human listening."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from unittest.mock import patch


def main(output):
    if os.name != "nt":
        raise RuntimeError("This check requires native Windows.")
    os.environ["QT_QPA_PLATFORM"] = "windows"
    from PySide6.QtWidgets import QApplication
    import media_engine as engine
    from main_window import MainWindow
    app = QApplication([])
    if app.platformName() != "windows":
        raise RuntimeError("The native Windows platform plugin is unavailable.")
    report = {"platform": app.platformName(), "muted": True,
              "scope": "Automated native window/player/controls; human visual judgment and listening remain pending."}
    with tempfile.TemporaryDirectory(prefix="cutroom-native-range-") as directory:
        root = Path(directory)
        source = root / "Native range sample.mp4"
        subprocess.run([engine.discover_tools()[0], "-v", "error", "-f", "lavfi", "-i",
            "testsrc2=s=320x180:r=30000/1001:d=2.5", "-f", "lavfi", "-i", "sine=frequency=700:duration=2.5",
            "-c:v", "libx264", "-threads", "2", "-c:a", "aac", str(source)],
            capture_output=True, check=True, timeout=30, **engine._process_options())
        before = hashlib.sha256(source.read_bytes()).hexdigest()
        window = MainWindow(data_dir=root / "app", offer_recovery=False)
        window.resize(1350, 950)
        window.preview.audio.setVolume(0)
        frames, errors = [], []
        window.preview.video_sink.videoFrameChanged.connect(lambda frame: frames.append(frame.startTime()) if frame.isValid() else None)
        window.preview.playbackError.connect(errors.append)
        window.show()
        def until(predicate, timeout=25):
            deadline = time.monotonic()+timeout
            while not predicate():
                app.processEvents()
                time.sleep(.01)
                if time.monotonic() > deadline:
                    raise RuntimeError("Native check timed out: " + str(errors))
            app.processEvents()
        try:
            window.editor.set_sequence_settings(width=320, height=180, fps="30000/1001")
            window._refresh()
            window.import_files([source])
            until(lambda: window.job is None)
            window.media_table.selectRow(0)
            window.add_selected_media()
            window.timeline_in_spin.setValue(.217)
            window.timeline_out_spin.setValue(1.537)
            window.apply_timeline_range()
            frames.clear()
            window.range_button.click()
            until(lambda: window.job is None)
            until(lambda: len(frames) >= 5 and window.preview.player.position() > 50)
            report.update({"media_rows": window.media_table.rowCount(), "valid_video_frames": len(frames),
                "has_audio": window.preview.player.hasAudio(), "player_position_ms": window.preview.player.position(),
                "global_playhead_ms": window._playhead_ms, "range_status": window.range_status.text(),
                "errors": errors, "window_visible": window.isVisible()})
            window.preview.player.pause()
            screenshot = output.with_suffix(".png")
            if not window.grab().save(str(screenshot)):
                raise RuntimeError("Could not save the app-only screenshot.")
            report["screenshot"] = screenshot.name
            calls, real = [], engine._run_render
            def record(*args, **kwargs):
                calls.append(True)
                return real(*args, **kwargs)
            with patch("media_engine._run_render", side_effect=record):
                window.range_button.click()
                until(lambda: window.job is None)
            report["repeat_render_processes"] = len(calls)
            report["repeat_status"] = window.range_status.text()
            report["source_unchanged"] = before == hashlib.sha256(source.read_bytes()).hexdigest()
            if errors or calls or not report["has_audio"] or not report["source_unchanged"]:
                raise RuntimeError("Native range workflow failed: "+str(report))
        finally:
            window.editor.mark_saved()
            window.close()
            app.processEvents()
    with output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    print(json.dumps(report), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists() or args.output.with_suffix(".png").exists():
        parser.error("Choose fresh JSON and PNG paths.")
    main(args.output)
