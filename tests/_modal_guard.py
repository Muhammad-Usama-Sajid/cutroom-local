"""Modal guard: a modal dialog in a test fails that test with its text instead of waiting forever.

In an offscreen test nobody can answer a modal dialog, so one that a test does not patch blocks the whole run: on 15
November the full suite waited for hours in test_range_render (a window closed with a job still running asked "Cancel
the running job?"; a failed job showed MainWindow._error's message box). install() puts a guard around Qt's blocking
dialog calls (QDialog.exec and the static QMessageBox / QInputDialog / QFileDialog / QColorDialog / QFontDialog
helpers). The dialog still opens as before, so a test that answers it itself (a QTimer that closes it) works unchanged.
One still open after GRACE_S seconds is closed by the guard, its title and text are printed, the call raises
ModalDialogBlocked, and the test that was running fails with the text when it ends (also when the dialog was opened
from a Qt slot, where Qt only prints the error).

Installed by tests/conftest.py (pytest), by tests/test_modal_guard.py when unittest loads it (the full suite) and by
test modules that open a window (for a run of that module alone). install() can be called many times.
"""

from __future__ import annotations

import sys
import unittest

GRACE_S = 15.0  # A test that answers its own dialog does it in milliseconds.
BLOCKED: list[str] = []  # What each dialog the guard had to close said, oldest first, until a test reports it.
_MARK = "_cutroom_modal_guard"
STATIC_HELPERS = {
    "QMessageBox": ("warning", "critical", "information", "question", "about"),
    "QInputDialog": ("getText", "getMultiLineText", "getItem", "getInt", "getDouble"),
    "QFileDialog": ("getOpenFileName", "getOpenFileNames", "getSaveFileName", "getExistingDirectory"),
    "QColorDialog": ("getColor",),
    "QFontDialog": ("getFont",),
}


class ModalDialogBlocked(AssertionError):
    """A modal dialog opened in a test and nobody answered it."""


def _describe(widget) -> str:
    parts = [type(widget).__name__, repr(widget.windowTitle())]
    for name in ("text", "informativeText", "labelText"):
        method = getattr(widget, name, None)
        if callable(method):
            try:
                value = method()
            except TypeError:
                continue
            if isinstance(value, str) and value:
                parts.append(value)
    return ": ".join(parts)


def _guarded(call, label: str):
    """Run ``call`` (a blocking dialog); close what is still open after GRACE_S and raise with its text."""
    from PySide6.QtCore import QThread, QTimer
    from PySide6.QtWidgets import QApplication, QDialog
    app = QApplication.instance()
    if app is None or QThread.currentThread() is not app.thread():
        return call()  # Qt itself refuses dialogs here; nothing can wait on the interface thread.
    closed: list[str] = []
    timer = QTimer()

    def rescue():
        widget = QApplication.activeModalWidget()
        if widget is None:
            return
        text = _describe(widget)
        closed.append(text)
        BLOCKED.append(text)
        print(f"MODAL GUARD: {label} waited {GRACE_S:g} s for an answer; closed {text}", file=sys.stderr, flush=True)
        timer.setInterval(500)  # A dialog opened on top of it is closed next.
        if isinstance(widget, QDialog):
            widget.done(0)
        else:
            widget.close()
    timer.timeout.connect(rescue)
    timer.start(int(GRACE_S * 1000))
    try:
        result = call()
    finally:
        timer.stop()
    if closed:
        raise ModalDialogBlocked(_message(closed))
    return result


def _message(texts: list[str]) -> str:
    return ("A modal dialog opened in a test and nobody answered it, so the run would wait forever (the guard closed "
            "it; tests/_modal_guard.py). Answer or patch it in the test (mock.patch.object). Dialog: "
            + " | ".join(texts))


def _wrap_static(owner, name: str) -> None:
    current = vars(owner).get(name)
    function = getattr(current, "__func__", current)
    if current is None or getattr(function, _MARK, False):
        return
    label = f"{owner.__name__}.{name}"

    def guarded(*args, **kwargs):
        return _guarded(lambda: function(*args, **kwargs), label)
    guarded.__name__ = guarded.__qualname__ = name
    setattr(guarded, _MARK, True)
    setattr(owner, name, staticmethod(guarded))


def _wrap_exec(dialog_class) -> None:
    original = vars(dialog_class)["exec"]
    if getattr(original, _MARK, False):
        return

    def exec(self, *args, **kwargs):  # noqa: A001 - Qt's own name.
        return _guarded(lambda: original(self, *args, **kwargs), f"{type(self).__name__}.exec")
    setattr(exec, _MARK, True)
    dialog_class.exec = exec


def _fail_if_blocked(start: int) -> None:
    texts = BLOCKED[start:]
    del BLOCKED[start:]
    if texts:
        raise ModalDialogBlocked(_message(texts))


def _wrap_test_run() -> None:
    original = unittest.TestCase.run
    if getattr(original, _MARK, False):
        return

    def run(self, result=None):
        # Runs last among the test's cleanups (they run in reverse order); a test run inside a test reports its own.
        self.addCleanup(_fail_if_blocked, len(BLOCKED))
        return original(self, result)
    setattr(run, _MARK, True)
    unittest.TestCase.run = run


def install() -> None:
    """Guard Qt's blocking dialogs and make a test fail when the guard had to close one (idempotent)."""
    from PySide6 import QtWidgets
    _wrap_exec(QtWidgets.QDialog)
    for owner_name, names in STATIC_HELPERS.items():
        owner = getattr(QtWidgets, owner_name)
        for name in names:
            _wrap_static(owner, name)
    _wrap_test_run()
