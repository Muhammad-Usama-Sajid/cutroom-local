# Testing Cutroom Local

The tests are `unittest` tests in `tests/` (about 2 500). **unittest is the gate**: a commit needs a passing full
`unittest` run. pytest is a second runner over the same tests (nothing is rewritten for it); it adds a time limit per
test, parallel workers and the leak guard after each module. It is not required yet.

Tools for development only: `.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt`.

## The 8 GB rule

One full suite at a time on this laptop. Before a module run, free memory should be at least 1 500 MB:
`(Get-CimInstance Win32_OperatingSystem).FreeVirtualMemory / 1KB`. MemoryError, "paging file is too small" or
WinError 1450 is the PC's memory, not the code: wait and run again alone.

## unittest (the gate)

```powershell
$env:QT_QPA_PLATFORM='offscreen'; $env:OPENBLAS_NUM_THREADS='1'
.\.venv\Scripts\python.exe -B -m unittest tests.test_timecode               # one module
.\.venv\Scripts\python.exe -B -m unittest discover -s tests                 # the full suite (about an hour)
```

## pytest (second runner)

`pytest.ini` and `tests/conftest.py` set everything: offscreen Qt, `-p no:cacheprovider` (no `.pytest_cache`
folder), test modules imported as `tests.test_x` like unittest does, only `unittest.TestCase` classes collected.

```powershell
.\.venv\Scripts\python.exe -B -m pytest tests/test_timecode.py tests/test_secret_store.py   # a few modules
.\.venv\Scripts\python.exe -B -m pytest tests/test_timecode.py -k frame                     # tests by name
.\.venv\Scripts\python.exe -B -m pytest -n 2                                                # all, two workers
.\.venv\Scripts\python.exe -B -m pytest -n 2 --durations=20                                 # and the slowest 20
```

- **Time limit:** 300 s per test (`pytest.ini`). Modules listed in `tests/conftest.py` `LONG_MODULES` get the
  `long` marker and more time (`test_self_test`: 900 s). One test can have its own: `@pytest.mark.timeout(600)`.
  On Windows a timed-out test ends its whole process, so **use `-n 2` for long runs**: only that worker ends, it is
  reported as "worker crashed while running ...", and the other tests go on. Without `-n`, the run stops there.
- **Parallel:** `-n 2` (pytest-xdist) runs two worker processes. Each one loads Qt and the whole window, so
  not more than 2 on this laptop, and never next to a full unittest suite. Measured 13 November on 10 quick
  modules (119 tests) while the PC was busy (CPU 70-97 %, another suite running): one process 60-72 s, two
  workers 53-69 s - no clear gain on a busy PC. Measure again on a quiet PC before relying on it.
  `--dist loadfile` keeps each module in one worker (use it when a module's tests depend on each other's order).
- **pytest-qt:** an exception inside a Qt slot or event handler fails the test (under unittest it is only printed).
  A test that passes under unittest and fails here this way has a real hidden error.

## The leak guard (tests/_leak_guard.py)

The full suite runs all modules in one process. State a module forgets to put back reaches every later module: on 13
November a copy of Qt's `exec` left on `ConnectionsDialog` made the Self-Test's watchdog end the whole run (exit code
3), and tests that pass alone failed in the full run. The guard compares the shared state before and after a module:
`os.environ`, `sys.path`, the working folder, the exception hooks, Qt's dialog classes (`exec`, the static
`QMessageBox` / `QFileDialog` / `QInputDialog` helpers), every Cutroom class and module function, a Mock or a test's
own function left on Cutroom code, a copy of a parent class's attribute in a class's own dictionary, Mocks in
`sys.modules`, the application's fonts and style sheet, windows still open, threads still running.

```powershell
# Run modules in turn in one process (as the full suite does) and say what each one left behind:
.\.venv\Scripts\python.exe -B -m tests._leak_guard tests.test_a tests.test_b tests.test_c
.\.venv\Scripts\python.exe -B -m tests._leak_guard --strict ...      # exit code 2 when a module leaked
.\.venv\Scripts\python.exe -B -m tests._leak_guard --app-state ...   # also the settings a window sets (below)
# Under pytest it runs after every module by itself: a LeakWarning in the summary names the module.
$env:CUTROOM_LEAK_GUARD='strict'   # a leak fails the module's last test;  'off' skips the guard
```

**How to patch without leaking:** use `mock.patch.object(Class, "name", value)` (or `patch.dict(os.environ, ...)`);
it puts back exactly what was there. Never `original = Class.name` ... `Class.name = original`: for an inherited
method that leaves a copy of the parent's method on the class (the 13 November bug), and for Qt's static helpers it
puts back a different object. If you must do it by hand, save `vars(Class).get("name")` and `del` the attribute when
it was not there.

"App state" (listed only with `--app-state`): a `MainWindow` sets process-wide settings on the `Editor` class
(`content_gate`, `nasheed_library`, `template_store`, `effect_package_store`, `audio_envelope_reader`) and on
modules (`ai_local._FOLDER`, `command_journal`'s id generator) and does not put them back when it closes, so the
next module's bare `Editor` sees a closed window's settings. That is product behaviour, not a test's mistake.

## The modal guard (tests/_modal_guard.py)

In an offscreen test nobody can answer a modal dialog. On 15 November the full suite waited for hours in
test_range_render: its wait ran out on a busy PC, the test closed the window with the job still running, and the
window asked "Cancel the running job?" in a modal box (a failed job's `MainWindow._error` box blocks the same way).
The guard wraps `QDialog.exec` and the static `QMessageBox` / `QInputDialog` / `QFileDialog` / `QColorDialog` /
`QFontDialog` helpers. The dialog still opens, so a test that answers it itself (a `QTimer` that closes it) works as
before. A dialog still open after 15 s is closed, its title and text are printed ("MODAL GUARD: ..."), and the test
that was running fails with that text, also when the dialog was opened from a Qt slot. It is installed by
`tests/test_modal_guard.py` (unittest imports every module before the first test, so the full suite always has it),
by `tests/conftest.py` (pytest) and by a test module that calls `_modal_guard.install()` itself (for a run of that
module alone). Patch dialogs in tests with `mock.patch.object` as before; the guard is a safety net, not a way to
answer dialogs.

## Ruff (lint)

```powershell
.\.venv\Scripts\ruff.exe check .                                  # the gate set: must say "All checks passed!"
.\.venv\Scripts\ruff.exe check --select F401 --exit-zero .        # unused imports, a report only
```

`ruff.toml`: line length 120; only rules that are bugs - syntax errors (E9), wrong comparisons (F63), statements in
the wrong place (F7), undefined names (F82). The PDF content files in `reports/source` are run with their drawing
functions already defined, so undefined names are not checked there. Do not reformat the code with Ruff.
