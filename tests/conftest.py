"""pytest only (unittest never reads this file): the settings every run needs and the leak guard after each module.

- QT_QPA_PLATFORM=offscreen and OPENBLAS_NUM_THREADS=1, as the documented unittest command sets them.
- Modules known to need more than pytest.ini's 300 s per test get the "long" marker and 900 s.
- After each test module, tests/_leak_guard.py lists what the module left behind (os.environ, sys.path, Qt's dialog
  classes, Mocks, copies of Qt's exec, fonts, open windows ...) as a warning in the summary; with
  CUTROOM_LEAK_GUARD=strict a leak fails the module's last test, with CUTROOM_LEAK_GUARD=off the guard is skipped.
- tests/_modal_guard.py: a modal dialog nobody answers is closed after 15 s and fails its test with its text.
"""

import os
import warnings

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import pytest  # noqa: E402

from tests import _leak_guard, _modal_guard  # noqa: E402

_modal_guard.install()  # A modal dialog nobody answers fails its test instead of blocking the run.

# Module name -> seconds per test. Only modules measured (or known by what they do) to pass 300 s on this laptop.
LONG_MODULES = {
    "test_self_test": 900,  # Runs the whole Self-Test: every menu action of a real window, 60 s watchdog per step.
}


class LeakWarning(UserWarning):
    """A test module left shared state changed (tests/_leak_guard.py)."""


def pytest_collection_modifyitems(config, items):
    for item in items:
        seconds = LONG_MODULES.get(item.module.__name__.rsplit(".", 1)[-1])
        if seconds and item.get_closest_marker("timeout") is None:
            item.add_marker(pytest.mark.long)
            item.add_marker(pytest.mark.timeout(seconds))


_PRELOADED = []


@pytest.fixture(scope="module", autouse=True)
def leak_guard(request):
    mode = os.environ.get("CUTROOM_LEAK_GUARD", "warn").lower()
    if mode == "off":
        yield
        return
    if not _PRELOADED:
        _leak_guard.preload()
        _PRELOADED.append(True)
    before = _leak_guard.snapshot()
    yield
    found = _leak_guard.leaks(before, _leak_guard.snapshot())
    if found:
        text = f"{request.module.__name__} left shared state behind: " + "; ".join(found)
        if mode == "strict":
            pytest.fail(text, pytrace=False)
        warnings.warn(LeakWarning(text), stacklevel=1)
