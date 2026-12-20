"""proc_guard (plan v2 B1): every child Cutroom starts ends with Cutroom, also when Cutroom dies hard."""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import proc_guard  # noqa: E402

WINDOWS = os.name == "nt"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SLEEPER = "import time; time.sleep(120)"


def alive(pid: int) -> bool:
    import ctypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        kernel32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
        return code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(handle))


def stop_tree(pid: int) -> None:
    """Only the test's own leftover child (and what it started)."""
    if alive(pid):
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, creationflags=NO_WINDOW,
                       timeout=30)


def gone_within(pid: int, seconds: float = 15.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not alive(pid):
            return True
        time.sleep(0.1)
    return False


# The parent: starts a sleeping child (through the guard or not), prints its id, then dies at once (os._exit: no
# clean-up, no atexit - like a crash or a kill). With "grandchild", the child itself starts the sleeper unguarded
# and prints that one's id (FFmpeg started by the job worker).
PARENT = textwrap.dedent("""
    import os, subprocess, sys
    sys.path.insert(0, sys.argv[1])
    import proc_guard
    mode = sys.argv[2]
    quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if mode == "grandchild":
        child = proc_guard.popen([sys.executable, "-c", sys.argv[4]], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        pid = int(child.stdout.readline())
    else:
        start = proc_guard.popen if mode == "guard" else subprocess.Popen
        child = start([sys.executable, "-c", sys.argv[3]], **quiet)
        pid = child.pid
    print(pid, proc_guard.in_job(child), flush=True)
    os._exit(3)
""")
CHILD_WITH_GRANDCHILD = ("import subprocess, sys, time; q = subprocess.DEVNULL; "
                         "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], stdin=q, "
                         "stdout=q, stderr=q); print(g.pid, flush=True); time.sleep(120)")


@unittest.skipUnless(WINDOWS, "Windows Job Objects")
class HardExitTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-guard-")
        self.addCleanup(self.temporary.cleanup)
        self.script = Path(self.temporary.name) / "parent.py"
        self.script.write_text(PARENT, encoding="utf-8")

    def parent(self, mode: str) -> tuple[int, bool]:
        done = subprocess.run([sys.executable, "-B", str(self.script), str(ROOT), mode, SLEEPER,
                               CHILD_WITH_GRANDCHILD], capture_output=True, text=True, timeout=120,
                              creationflags=NO_WINDOW)
        self.assertEqual(done.returncode, 3, done.stderr)
        pid, guarded = done.stdout.split()
        self.addCleanup(stop_tree, int(pid))
        return int(pid), guarded == "True"

    def test_an_unguarded_child_outlives_a_parent_that_dies_hard(self):
        # The problem the guard solves (and the proof that the test below can fail): Windows keeps it running.
        pid, guarded = self.parent("plain")
        self.assertFalse(guarded)
        time.sleep(1.0)
        self.assertTrue(alive(pid), "an unguarded child keeps running after its parent died")

    def test_a_guarded_child_ends_when_its_parent_dies_hard(self):
        pid, guarded = self.parent("guard")
        self.assertTrue(guarded, "the child was in the parent's job")
        self.assertTrue(gone_within(pid), "the guarded child ended with its parent")

    def test_what_a_guarded_child_starts_ends_too(self):
        pid, _guarded = self.parent("grandchild")
        self.assertTrue(gone_within(pid), "the guarded child's own child (FFmpeg of the job worker) ended too")


class RunTests(unittest.TestCase):
    def test_run_gives_what_subprocess_run_gives(self):
        done = proc_guard.run([sys.executable, "-c", "import sys; print(sys.stdin.read().upper()); sys.exit(4)"],
                              input="cutroom", capture_output=True, text=True, timeout=60)
        self.assertIsInstance(done, subprocess.CompletedProcess)
        self.assertEqual((done.returncode, done.stdout.strip()), (4, "CUTROOM"))
        with self.assertRaises(subprocess.CalledProcessError) as raised:
            proc_guard.run([sys.executable, "-c", "import sys; sys.exit(2)"], check=True, capture_output=True)
        self.assertEqual(raised.exception.returncode, 2)
        with self.assertRaises(ValueError):
            proc_guard.run([sys.executable, "-c", "pass"], capture_output=True, stdout=subprocess.DEVNULL)

    def test_a_timeout_stops_the_child(self):
        started = []
        real_popen = proc_guard.popen

        def remember(*args, **kwargs):
            started.append(real_popen(*args, **kwargs))
            return started[-1]
        with mock.patch.object(proc_guard, "popen", remember), self.assertRaises(subprocess.TimeoutExpired):
            proc_guard.run([sys.executable, "-c", SLEEPER], capture_output=True, timeout=1)
        self.assertIsNotNone(started[0].poll(), "the timed-out child was stopped")

    @unittest.skipUnless(WINDOWS, "Windows Job Objects")
    def test_popen_and_guard_pid_put_the_child_in_the_job(self):
        process = proc_guard.popen([sys.executable, "-c", SLEEPER], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        self.addCleanup(process.wait, 30)
        self.addCleanup(process.kill)
        self.assertIsInstance(process, subprocess.Popen)
        self.assertTrue(proc_guard.in_job(process))
        plain = subprocess.Popen([sys.executable, "-c", SLEEPER], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        self.addCleanup(plain.wait, 30)
        self.addCleanup(plain.kill)
        self.assertFalse(proc_guard.in_job(plain))
        self.assertTrue(proc_guard.guard_pid(plain.pid))  # A QProcess's processId() goes this way.
        self.assertTrue(proc_guard.in_job(plain.pid))

    def test_a_tests_stand_in_is_called_exactly_as_the_caller_called_it(self):
        answer = subprocess.CompletedProcess(["x"], 0, "out", "")
        with mock.patch.object(subprocess, "run", return_value=answer) as run:
            self.assertIs(proc_guard.run(["x"], capture_output=True, check=False, timeout=5), answer)
        run.assert_called_once_with(["x"], capture_output=True, check=False, timeout=5)
        stand_in = mock.Mock()
        with mock.patch.object(subprocess, "Popen", return_value=stand_in) as popen:
            self.assertIs(proc_guard.popen(["y"], stdout=subprocess.PIPE), stand_in)
        popen.assert_called_once_with(["y"], stdout=subprocess.PIPE)
        self.assertIs(proc_guard.guard(None), None)


class CallSiteTests(unittest.TestCase):
    # The build scripts run on the developer's PC only.
    EXEMPT = {"build_installer.py", "build_template_studio.py", "build_asset_hub.py",
              "build_publishing.py", "proc_guard.py"}

    def test_cutroom_starts_its_programs_through_the_guard(self):
        start = re.compile(r"\bsubprocess\.(Popen|run|call|check_call|check_output)\(")
        found = []
        for path in sorted(ROOT.glob("*.py")):
            if path.name in self.EXEMPT:
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if start.search(line) and not line.lstrip().startswith("#"):
                    found.append(f"{path.name}:{number}: {line.strip()}")
        self.assertEqual(found, [], "start child processes with proc_guard.popen / proc_guard.run")


if __name__ == "__main__":
    unittest.main()
