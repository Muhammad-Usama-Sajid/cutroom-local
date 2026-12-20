"""Launch Cutroom Local using the existing Python and PySide6 environment.

Frozen build (build_installer.py): the ``ffmpeg`` folder next to the
executable is put first on PATH so every FFmpeg call finds the shipped copy.
``--smoke <file>`` starts the window off-screen, writes "ok" to the file and
exits; the installer build uses it to prove the frozen app starts.
``--self-test [options]`` runs the Self-Test instead of the editor (self_test.py;
the Help menu and the toolbar button start it this way in a separate process).
Crash capture (crash_report.py, owner's decision X8) starts before the window and stops at a normal exit; after a
run that did not close normally the next start offers a crash report once.
"""

import os
from pathlib import Path
import sys

from PySide6.QtCore import QLocale, QStandardPaths, QTimer
from PySide6.QtWidgets import QApplication


def _prepare_environment(argv) -> str | None:
    """Return the smoke file path when ``--smoke <file>`` was given."""
    smoke = None
    if "--smoke" in argv:
        index = argv.index("--smoke")
        smoke = argv[index + 1] if index + 1 < len(argv) else "cutroom-smoke.txt"
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    if getattr(sys, "frozen", False):
        bundled = Path(sys.executable).resolve().parent / "ffmpeg"
        if bundled.is_dir():
            os.environ["PATH"] = str(bundled) + os.pathsep + os.environ.get("PATH", "")
    return smoke


def configure_application(app: QApplication) -> None:
    """Locale, name and the single visual theme (also used by UI screenshots)."""
    from ui_theme import apply_theme
    from version import APP_NAME, APP_VERSION
    QLocale.setDefault(QLocale("en_US"))
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    apply_theme(app)


def data_folder() -> Path:
    """The folder MainWindow uses (CUTROOM_DATA_DIR, else the app's local data folder); after configure_application."""
    configured = os.environ.get("CUTROOM_DATA_DIR")
    return Path(configured or QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.AppLocalDataLocation)).resolve()


def start_crash_capture(data_dir: Path, window_ref: list):
    """Owner's decision X8: crashes are caught and logged; an error in the window shows a message with
    "Save a Crash Report..." (crash_report.py). Returns the guard, or None when it could not start."""
    import crash_report

    def notify(text: str) -> None:
        window = window_ref[0] if window_ref else None
        if window is not None:
            crash_report.show_error(window, lambda: window.save_crash_report(text))
    try:
        return crash_report.install(data_dir, notify=notify)
    except Exception as error:  # noqa: BLE001 - Cutroom still starts without crash capture
        from issue_reports import emergency
        emergency(data_dir, f"[crash capture] {type(error).__name__}: {error}")
        return None


def main() -> int:
    smoke = _prepare_environment(sys.argv[1:])
    if sys.argv[1:2] == ["--self-test"]:  # The Self-Test button starts this in its own (offscreen) process.
        import self_test
        return self_test.main(sys.argv[2:])
    app = QApplication(sys.argv)
    configure_application(app)
    import fonts
    fonts.register()  # Cutroom's own fonts (Noto Nastaliq Urdu, the Quran font ...) in every font list.
    data_dir = data_folder()
    data_dir.mkdir(parents=True, exist_ok=True)
    window_ref: list = []
    guard = start_crash_capture(data_dir, window_ref)
    from main_window import MainWindow
    window = MainWindow(offer_recovery=smoke is None)
    window_ref.append(window)
    window.show()
    if smoke is None:  # Once, after a run that did not close normally.
        import crash_report
        QTimer.singleShot(1200, lambda: crash_report.offer_previous_crash(window, window.data_dir,
                                                                          window.save_crash_report))
    if smoke is not None:
        def finish():
            try:
                from media_engine import discover_tools
                tools = " ".join(discover_tools())
            except Exception as error:  # Report instead of failing: the file tells the build what happened.
                tools = f"ffmpeg missing: {error}"
            Path(smoke).write_text(f"ok {app.applicationVersion()} {tools}\n", encoding="utf-8")
            window.editor.mark_saved()
            window.close()
            app.quit()
        QTimer.singleShot(1500, finish)
    code = app.exec()
    if guard is not None:
        guard.close()  # A normal exit: no marker stays behind, so the next start offers nothing.
    return code


if __name__ == "__main__":
    # First thing: in the frozen app a drawing process of the motion overlays (overlay_renderer, spawn) starts this
    # executable again; freeze_support runs that process's work and ends it there, before any window.
    import multiprocessing
    multiprocessing.freeze_support()
    raise SystemExit(main())
