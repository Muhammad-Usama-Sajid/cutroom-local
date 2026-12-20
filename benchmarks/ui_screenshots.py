"""Capture the main views and dialogs for visual UI review (native Windows platform).

    .\\.venv\\Scripts\\python.exe -B -m benchmarks.ui_screenshots --out screenshots/after

A real (but unattended) window is created with the same application styling as
main.py, populated with three clips from a COPY of test_media/sample_video.mp4
(original hash checked), and grabbed with QWidget.grab(). Modal dialogs are
grabbed by a timer and then rejected, so no project or media is modified.
Visual judgement is a human review item; these images only document the UI.
"""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def configure_like_main(app):
    """Apply exactly what main.py applies (falls back to the pre-theme setup)."""
    import main
    if hasattr(main, "configure_application"):
        main.configure_application(app)
        return "main.configure_application"
    from PySide6.QtCore import QLocale
    from PySide6.QtGui import QColor, QFont, QPalette
    QLocale.setDefault(QLocale("en_US"))
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 9))
    palette = QPalette()
    for role, color in (
        (QPalette.ColorRole.Window, "#242830"), (QPalette.ColorRole.WindowText, "#e5e9ef"),
        (QPalette.ColorRole.Base, "#191d24"), (QPalette.ColorRole.AlternateBase, "#292f39"),
        (QPalette.ColorRole.Text, "#e5e9ef"), (QPalette.ColorRole.Button, "#323945"),
        (QPalette.ColorRole.ButtonText, "#e5e9ef"), (QPalette.ColorRole.Highlight, "#397ec4"),
        (QPalette.ColorRole.HighlightedText, "#ffffff"), (QPalette.ColorRole.ToolTipBase, "#303844"),
        (QPalette.ColorRole.ToolTipText, "#ffffff"),
    ):
        palette.setColor(role, QColor(color))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor("#8a929f"))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor("#8a929f"))
    app.setPalette(palette)
    return "pre-theme main.py palette (replicated)"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--source", type=Path, default=Path("test_media/sample_video.mp4"))
    parser.add_argument("--platform", default="windows")
    args = parser.parse_args()
    os.environ["QT_QPA_PLATFORM"] = args.platform
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

    app = QApplication.instance() or QApplication([])
    styling = configure_like_main(app)
    from main_window import MainWindow
    args.out.mkdir(parents=True, exist_ok=True)
    before = digest(args.source)
    shots = []

    def pump(seconds, until=None):
        deadline = time.perf_counter() + seconds
        while time.perf_counter() < deadline:
            app.processEvents()
            if until and until():
                break
            time.sleep(.005)
        app.processEvents()

    def save(widget, name):
        path = args.out / f"{name}.png"
        widget.grab().save(str(path))
        shots.append(path.name)

    def grab_modal(name, opener):
        """Poll for the modal (it may open after background work), grab, close."""
        state = {"tries": 0}
        timer = QTimer()

        def capture():
            state["tries"] += 1
            dialog = app.activeModalWidget()
            if dialog is not None and dialog.isVisible() and dialog.width() > 120:
                timer.stop()
                pump(.3)
                save(dialog, name)
                dialog.reject() if isinstance(dialog, QDialog) else dialog.close()
            elif state["tries"] > 100:  # ~20 s: give up rather than hang.
                timer.stop()
                for widget in app.topLevelWidgets():
                    if isinstance(widget, QDialog) and widget.isVisible():
                        widget.reject()
        timer.timeout.connect(capture)
        timer.start(200)
        opener()
        pump(.5)
        timer.stop()

    with tempfile.TemporaryDirectory(prefix="cutroom-ui-shots-", ignore_cleanup_errors=True) as directory:
        root = Path(directory)
        copy = root / "Interview take 3 — سلام.mp4"
        shutil.copyfile(args.source, copy)
        window = MainWindow(data_dir=root / "appdata", offer_recovery=False)
        QMessageBox.exec = lambda self: QMessageBox.StandardButton.Ok
        for size in ((1366, 768), (1920, 1080)):
            window.resize(*size)
            window.show()
            pump(.8)
            save(window, f"01-empty-{size[0]}x{size[1]}")
        window.resize(1366, 768)
        window.import_files([copy])
        pump(30, until=lambda: window.job is None)
        source = window.editor.project.sources[0]
        track = next(t.id for t in window.editor.project.tracks if t.kind == "Video")

        def setup():
            e = window.editor
            e.set_sequence_settings(width=1280, height=720, fps=30)
            for index in range(3):
                clip = e.add_clip(source.id, track, index * 2000, 30000 + index * 4000, 2000)
                if index == 1:
                    for kind in ("color", "transform"):
                        e.add_effect(clip, kind)
        window._edit(setup)
        clip = window.editor.project.clips[1]
        window.timeline.set_selected(clip.id)
        window._mode = "timeline"
        window._seek_timeline(2600)
        pump(20, until=lambda: window.live_preview.job is None and window.live_preview.pending is None)
        pump(1.0)
        for size in ((1366, 768), (1920, 1080)):
            window.resize(*size)
            pump(1.0)
            save(window, f"02-editing-{size[0]}x{size[1]}")
        window.resize(1366, 768)
        window.left_tabs.setCurrentIndex(1)
        pump(.8)
        save(window, "03-picture-motion-1366x768")
        window.left_tabs.setCurrentIndex(0)
        pump(.3)
        grab_modal("10-export-dialog", window.export_mp4)
        grab_modal("11-sequence-settings", window.sequence_settings)
        grab_modal("12-motion-blur", window.configure_motion_blur)
        grab_modal("13-command-palette", window.commands.show_palette)
        grab_modal("14-shortcut-editor", window.commands.show_shortcut_editor)
        window.live_preview.stop()
        window.editor.mark_saved()
        window.close()
        window.deleteLater()
        app.processEvents()
    assert digest(args.source) == before, "SOURCE MEDIA CHANGED"
    (args.out / "README.txt").write_text(
        f"Captured {time.strftime('%Y-%m-%d %H:%M')} with QT_QPA_PLATFORM={args.platform}; styling: {styling}.\n"
        "Synthetic edit from a copy of test_media/sample_video.mp4. Human visual review is PENDING.\n"
        + "\n".join(shots) + "\n", encoding="utf-8")
    print("\n".join(shots))


if __name__ == "__main__":
    main()
