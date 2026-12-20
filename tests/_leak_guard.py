"""Leak guard: what one test module leaves behind for the modules that run after it.

The full suite runs ~340 modules in one process, so state one module forgets to put back reaches every later one.
On 13 November this ended the whole run twice (a copy of Qt's exec left on ConnectionsDialog hid the Self-Test's
dialog patch; the Self-Test's watchdog then ended the process) and made tests that pass alone fail in the full run.

snapshot() records the shared state a test may change; leaks(before, after) lists, in plain words, what changed.
Two kinds of finding:
- "test" (a test should put it back): os.environ, sys.path, the working folder, sys.excepthook /
  threading.excepthook; any change to Qt's dialog classes (exec, the static QMessageBox / QFileDialog / QInputDialog
  helpers); anything that can never be Cutroom's own code - a Mock, a function written in a test file, a copy of a
  parent class's attribute (Qt's exec) in a class's own dictionary, a Mock in sys.modules; the QApplication's font
  list, default font and style sheet; windows still open; new non-daemon threads still running.
- "app" (Cutroom's own process-wide settings that a MainWindow sets and does not put back when it closes): the
  Editor's content_gate, nasheed_library, template_store, effect_package_store ..., ai_local._FOLDER,
  self_test.EXIT_ON_HANG, frame_graph.ENABLED, command_journal's id generator. Listed with --app-state only: every
  module that opens a MainWindow changes them, so they are product behaviour, not a test's mistake. But an Editor
  setting changed while no open window holds it is a "test" finding: headless.configure (cutroom_cli.main) or a
  test set it and did not put it back (15 Nov 2026: test_content_policy left the template library for later ones).

Two ways to use it (docs/TESTING.md):
  python -m tests._leak_guard tests.test_a tests.test_b ...   runs the modules in turn in one process, as the full
                                                              suite does, and prints what each one left behind
  python -m pytest ...                                        tests/conftest.py checks after every module
It only reports; --strict (or CUTROOM_LEAK_GUARD=strict under pytest) makes a "test" leak fail the run.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
import threading
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
_SKIP_DIRS = {"tests", ".venv", "build", "dist", "__pycache__", "test_media"}
_ABSENT = object()

# Module globals that change how later tests behave (only these: other globals are caches filled on first use).
WATCHED_GLOBALS = {
    "self_test": ("EXIT_ON_HANG", "HANG_S"),
    "frame_graph": ("ENABLED",),
    "ai_local": ("_FOLDER",),
    "semantic_index": ("CACHE_DIR", "DATA_DIR", "STORE"),
    "timecode": ("_display",),
    "secret_store": ("_API",),
    "command_journal": ("_ORIGINAL_NEW_ID", "_IDS_INSTALLED"),
}
# Qt classes whose attributes tests patch most (dialogs answered automatically, file pickers, message boxes).
QT_CLASSES = ("QDialog", "QMessageBox", "QFileDialog", "QInputDialog", "QColorDialog", "QFontDialog", "QWidget",
              "QMainWindow", "QApplication")
# Class attributes Python itself adds or that say nothing about behaviour.
_IGNORED_KEYS = {"__dict__", "__weakref__", "__doc__", "__abstractmethods__", "_abc_impl", "__slotnames__"}
# The test runners' own: pytest names the running test in the environment; pytest-timeout runs one watch thread.
_RUNNER_ENV = {"PYTEST_CURRENT_TEST"}
_RUNNER_THREADS = ("pytest_timeout",)
_RUNNER_HOOKS = ("pytestqt", "_pytest")  # pytest-qt catches errors in Qt slots with its own excepthook per test.


def preload() -> None:
    """Import the window (and with it nearly all of Cutroom) once, before the first snapshot: the first import of
    command_catalog wraps every Editor method, which would otherwise show as hundreds of changes."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import main_window  # noqa: F401  (imported for its side effects)


def _is_cutroom_module(module) -> bool:
    path = getattr(module, "__file__", None)
    if not path:
        return False
    try:
        relative = Path(path).resolve().relative_to(ROOT)
    except (ValueError, OSError):
        return False
    return not (set(relative.parts[:-1]) & _SKIP_DIRS) and relative.suffix == ".py"


def _cutroom_modules() -> dict:
    return {name: module for name, module in list(sys.modules.items())
            if isinstance(module, types.ModuleType) and _is_cutroom_module(module)}


def _test_module(name: str) -> bool:
    return name.startswith(("tests.", "test_")) or name in ("__main__", "conftest")


def _class_name(cls) -> str:
    return f"{cls.__module__}.{cls.__qualname__}"


def _qt_classes() -> dict:
    """{name: class} for Qt's watched classes and every subclass of QDialog loaded now (Cutroom's dialogs too)."""
    widgets = sys.modules.get("PySide6.QtWidgets")
    if widgets is None:
        return {}
    found = {}
    for name in QT_CLASSES:
        cls = getattr(widgets, name, None)
        if cls is not None:
            found[_class_name(cls)] = cls
    stack = [widgets.QDialog]
    while stack:
        for sub in stack.pop().__subclasses__():
            if not _test_module(sub.__module__):  # A test's own dialog class is the test's business.
                found.setdefault(_class_name(sub), sub)
            stack.append(sub)
    return found


def _qt_state() -> dict | None:
    widgets = sys.modules.get("PySide6.QtWidgets")
    app = widgets.QApplication.instance() if widgets is not None else None
    if app is None or not isinstance(app, widgets.QApplication):
        return None
    from PySide6.QtGui import QFontDatabase
    visible = sorted(type(w).__name__ for w in app.topLevelWidgets() if w.isVisible())
    return {"fonts": tuple(QFontDatabase.families()), "font": app.font().toString(), "style": app.styleSheet(),
            "visible": visible}


def snapshot() -> dict:
    """The shared state a test module could leave changed (values are kept, so identities stay unique)."""
    modules = _cutroom_modules()
    classes = _qt_classes()
    module_items = {}
    for name, module in modules.items():
        watched = WATCHED_GLOBALS.get(name, ())
        items = {}
        for key, value in list(vars(module).items()):
            if isinstance(value, type) and value.__module__ == name:
                classes[_class_name(value)] = value
            if key in watched or (isinstance(value, (type, types.FunctionType)) and not key.startswith("__")):
                items[key] = value
        module_items[name] = items
    return {
        "environ": dict(os.environ),
        "sys.path": list(sys.path),
        "cwd": os.getcwd(),
        "hooks": {"sys.excepthook": sys.excepthook, "threading.excepthook": threading.excepthook},
        "classes": {name: (cls, dict(vars(cls))) for name, cls in classes.items()},
        "modules": module_items,
        "fake_modules": sorted(name for name, value in list(sys.modules.items())
                               if isinstance(value, mock.NonCallableMock)),
        "threads": {t.ident: t.name for t in threading.enumerate()
                    if not t.daemon and t.is_alive() and not t.name.startswith(_RUNNER_THREADS)},
        "qt": _qt_state(),
    }


def _from_test(value) -> str:
    """Why ``value`` can only have come from a test, or ''."""
    if isinstance(value, mock.NonCallableMock):
        return "a Mock"
    function = getattr(value, "__func__", value)
    if getattr(function, "_cutroom_modal_guard", False):
        return ""  # tests/_modal_guard.py's guard on Qt's dialogs stands for Qt's own code for the whole run.
    module = getattr(function, "__module__", "") or ""
    if isinstance(function, types.FunctionType) and _test_module(module):
        return f"a function from {module}"
    return ""


def _foreign(cls, key: str, value) -> str:
    """Why ``value`` in ``cls``'s own dictionary cannot be Cutroom's own code, or ''."""
    reason = _from_test(value)
    if reason or key.startswith("__"):
        return reason
    for base in cls.__mro__[1:]:
        if vars(base).get(key, _ABSENT) is value:
            return f"a copy of {base.__name__}.{key} (put back by hand from the parent class)"
    return ""


def _absolute(state: dict) -> set:
    """Findings that need no earlier snapshot: things that are never Cutroom's own code."""
    found = set()
    for name, (cls, attributes) in state["classes"].items():
        if cls.__module__.startswith("PySide6"):
            continue
        for key, value in attributes.items():
            reason = _foreign(cls, key, value)
            if reason:
                found.add(f"{name}.{key} is {reason}")
    for name, items in state["modules"].items():
        for key, value in items.items():
            if isinstance(value, mock.NonCallableMock):
                found.add(f"{name}.{key} is a Mock")
    for name in state["fake_modules"]:
        found.add(f"sys.modules[{name!r}] is a Mock")
    return found


def _short(value) -> str:
    text = repr(value)
    return text if len(text) <= 70 else text[:67] + "..."


def _changes(old: dict, new: dict, prefix: str, skip_new=lambda key, value: False) -> list[tuple]:
    """(key, sentence, new value) for each key added, deleted or rebound between two dictionaries."""
    found = []
    for key in sorted(set(old) | set(new)):
        if key in _IGNORED_KEYS or (key in old and key in new and old[key] is new[key]):
            continue
        if key not in new:
            found.append((key, f"{prefix}.{key} was deleted", None))
        elif key not in old:
            if not skip_new(key, new[key]):
                found.append((key, f"{prefix}.{key} was added ({_short(new[key])})", new[key]))
        else:
            found.append((key, f"{prefix}.{key} changed to {_short(new[key])}", new[key]))
    return found


def _only_library_folders_added(old: str, new: str) -> bool:
    old_parts, new_parts = old.split(os.pathsep), new.split(os.pathsep)
    added = [part for part in new_parts if part not in old_parts]
    prefix = os.path.normcase(os.path.abspath(sys.prefix))
    return all(part in new_parts for part in old_parts) and all(
        os.path.normcase(os.path.abspath(part)).startswith(prefix) for part in added if part)


def leaks(before: dict, after: dict, *, app_state: bool = False) -> list[str]:
    """What changed from ``before`` to ``after``, one plain sentence each (empty: nothing left behind). With
    ``app_state`` the "app" kind is listed too, each sentence starting with "app state:"."""
    found, app = [], []
    old_env, new_env = before["environ"], after["environ"]
    for key in sorted(set(old_env) | set(new_env)):
        if key in _RUNNER_ENV:
            continue
        if key.upper() == "PATH" and _only_library_folders_added(old_env.get(key, ""), new_env.get(key, "")):
            continue  # OpenCV and ONNX Runtime put their DLL folders in front of PATH when first imported.
        if old_env.get(key) != new_env.get(key):
            if key not in new_env:
                found.append(f"os.environ[{key!r}] was removed")
            elif key not in old_env:
                found.append(f"os.environ[{key!r}] was added ({_short(new_env[key])})")
            else:
                found.append(f"os.environ[{key!r}] changed to {_short(new_env[key])}")
    if before["sys.path"] != after["sys.path"]:
        added = [p for p in after["sys.path"] if p not in before["sys.path"]]
        removed = [p for p in before["sys.path"] if p not in after["sys.path"]]
        found.append(f"sys.path changed (added {added}, removed {removed})" if added or removed
                     else "sys.path was reordered")
    if before["cwd"] != after["cwd"]:
        found.append(f"the working folder changed to {after['cwd']!r}")
    for key, value in after["hooks"].items():
        owner = getattr(getattr(value, "func", value), "__module__", "") or ""
        if before["hooks"][key] is not value and not owner.startswith(_RUNNER_HOOKS):
            found.append(f"{key} was replaced by {_short(value)}")
    for name, (cls, attributes) in after["classes"].items():
        if name not in before["classes"] or before["classes"][name][0] is not cls:
            continue  # Imported during the module: only the checks that need no history apply.
        for key, sentence, value in _changes(before["classes"][name][1], attributes, name):
            if cls.__module__.startswith("PySide6") or _from_test(value):
                found.append(sentence)  # Cutroom never leaves a Qt class changed; a test's own code never belongs.
            elif _editor_setting_left(name, key):
                found.append(f"{sentence} (no open window holds it: put it back, e.g. headless.restore)")
            elif not _foreign(cls, key, value):
                app.append(sentence)  # A base-class copy is reported once, by _absolute below.
    for name, items in after["modules"].items():
        if name not in before["modules"]:
            continue

        def imported_late(key, value, name=name):
            return isinstance(value, type) and value.__module__ != name
        for _key, sentence, value in _changes(before["modules"][name], items, name, imported_late):
            (found if _from_test(value) else app).append(sentence)
    found.extend(sorted(_absolute(after) - _absolute(before)))
    new_threads = sorted(name for ident, name in after["threads"].items() if ident not in before["threads"])
    if new_threads:
        found.append(f"threads still running: {new_threads}")
    old_qt, new_qt = before["qt"], after["qt"]
    if old_qt is not None and new_qt is not None:
        added = sorted(set(new_qt["fonts"]) - set(old_qt["fonts"]))
        removed = sorted(set(old_qt["fonts"]) - set(new_qt["fonts"]))
        if added or removed:
            found.append(f"QApplication font families changed (added {added[:6]}, removed {removed[:6]})")
        if old_qt["font"] != new_qt["font"]:
            found.append(f"QApplication default font changed to {new_qt['font']!r}")
        if old_qt["style"] != new_qt["style"]:
            found.append("QApplication style sheet changed")
        if len(new_qt["visible"]) > len(old_qt["visible"]):
            found.append(f"windows still open: {new_qt['visible']}")
    return found + ([f"app state: {line}" for line in app] if app_state else [])


# The Editor's process-wide settings: a MainWindow holds them while it is open and puts them back when it closes
# (main_window.hold_default); headless.configure sets them for a command line run (headless.restore puts them back).
EDITOR_CLASS = "project.Editor"
EDITOR_SETTINGS = ("content_gate", "nasheed_library", "template_store", "effect_package_store",
                   "audio_envelope_reader", "skill_store", "vidu_default", "quran_ear")


def _held_by_open_window(key: str) -> bool:
    """Whether a MainWindow still open holds the Editor setting ``key`` (then its value is the window's own)."""
    main_window, project = sys.modules.get("main_window"), sys.modules.get("project")
    if main_window is None or project is None or not hasattr(main_window, "_open_holders"):
        return False
    held = (project.Editor, key)
    return any(held in vars(window).get("_held_defaults", {}) for window in main_window._open_holders())


def _editor_setting_left(name: str, key: str) -> bool:
    """An Editor setting changed while no open window holds it: a test ran headless.configure (cutroom_cli.main) or
    set it by hand and did not put it back - later modules' editors get it (suite of 15 Nov 2026)."""
    return name == EDITOR_CLASS and key in EDITOR_SETTINGS and not _held_by_open_window(key)


def _load(name: str):
    if name.endswith(".py") or "/" in name or "\\" in name:
        name = ".".join(Path(name).resolve().relative_to(ROOT).with_suffix("").parts)
    return name, unittest.defaultTestLoader.loadTestsFromName(name)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tests._leak_guard",
                                     description="Run test modules in turn and say what each one left behind.")
    parser.add_argument("modules", nargs="+", help="tests.test_x or tests/test_x.py, in the order to run")
    parser.add_argument("--strict", action="store_true", help="exit with 2 when any module leaked")
    parser.add_argument("--app-state", action="store_true", help="also list the app's own settings a window set")
    parser.add_argument("-v", "--verbose", action="store_true", help="print every test")
    options = parser.parse_args(argv)
    preload()
    failed, leaked = False, {}
    for name in options.modules:
        name, suite = _load(name)
        before = snapshot()  # After the import: what loading a module sets up is not a leak of its tests.
        result = unittest.TextTestRunner(verbosity=2 if options.verbose else 1, stream=sys.stderr).run(suite)
        failed |= not result.wasSuccessful()
        found = leaks(before, snapshot(), app_state=options.app_state)
        if any(not line.startswith("app state:") for line in found):
            leaked[name] = found
        print(f"LEAK GUARD {name}: " + ("nothing left behind" if not found else f"{len(found)} finding(s)"),
              file=sys.stderr)
        for line in found:
            print(f"    {line}", file=sys.stderr)
    print(f"LEAK GUARD: {len(leaked)} of {len(options.modules)} module(s) left something behind: "
          f"{', '.join(leaked) or '-'}", file=sys.stderr)
    return 1 if failed else 2 if leaked and options.strict else 0


if __name__ == "__main__":
    sys.exit(main())
