"""Native (windows platform) screenshots of dialogs added on 5 Nov 2026.

Opens each dialog on synthetic data, grabs it once it is laid out, and closes
it without accepting (nothing is edited or saved). Output goes to
screenshots/smoke/session2-*.png. Run: .venv\\Scripts\\python.exe benchmarks\\native_session2_smoke.py
"""

import os
import sys
from pathlib import Path
import tempfile

os.environ["QT_QPA_PLATFORM"] = "windows"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

ORIGINAL_EXEC = QDialog.exec


def main():
    app = QApplication.instance() or QApplication([])
    import ui_theme
    if hasattr(ui_theme, "apply_theme"):
        ui_theme.apply_theme(app)
    import main_window
    from motion_templates import starter_title
    from project import Clip, Editor, Project, Source
    from template_fields import TemplateFieldsDialog

    out = ROOT / "screenshots" / "smoke"
    out.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="cutroom-smoke2-"))
    for name in ("talk.mp4", "music.wav", "camb.mp4"):
        (folder / name).write_bytes(b"")
    project = Project.new()
    project.width, project.height = 1920, 1080
    project.sources = [Source("t", str(folder / "talk.mp4"), "Interview A cam", "Video", 60000, True, True, 1920, 1080, 30),
                       Source("b", str(folder / "camb.mp4"), "Interview B cam", "Video", 60000, True, True, 1920, 1080, 30),
                       Source("m", str(folder / "music.wav"), "Music bed", "Audio", 60000, False, True)]
    project.clips = [Clip("v", "t", "v1", 0, 0, 20000), Clip("w", "b", "v2", 0, 0, 20000), Clip("a", "m", "a1", 0, 0, 20000)]
    window = main_window.MainWindow(data_dir=folder / "appdata", offer_recovery=False)
    window.editor = Editor(project)
    window.resize(1366, 768)
    window.show()
    shots = []

    def grab_and_close(name):
        def run(dialog):
            def later():
                dialog.grab().save(str(out / f"session2-{name}.png"))
                shots.append(name)
                dialog.reject()
            QTimer.singleShot(400, later)
            return ORIGINAL_EXEC(dialog)
        return run

    original = QDialog.exec
    try:
        QDialog.exec = grab_and_close("audio-mixer")
        window.show_audio_mixer()
        QDialog.exec = grab_and_close("speed-ramp")
        window._selected_clip = lambda: window.editor.project.clip("v")
        window.speed_ramp_dialog()
        QDialog.exec = grab_and_close("cut-to-angle")
        window._playhead_ms = 5000
        window.cut_to_angle_dialog()
        QDialog.exec = original
        dialog = TemplateFieldsDialog(starter_title(project, "Lower Third"), window)
        dialog.show()
        QTimer.singleShot(400, lambda: (dialog.grab().save(str(out / "session2-fill-in-template.png")),
                                        shots.append("fill-in-template"), dialog.close(), app.quit()))
        app.exec()
    finally:
        QDialog.exec = original
        window.editor.mark_saved()
        window.close()
    print("saved:", ", ".join(shots))


if __name__ == "__main__":
    main()
