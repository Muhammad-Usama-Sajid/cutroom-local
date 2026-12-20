"""Child-process control (plan v2 B1): every program Cutroom starts (FFmpeg, ffprobe, the job worker, the local
model server) ends when Cutroom ends - also when Cutroom crashes or is killed.

Windows does not end a process's children with it, so before this a crash (or a killed test run) left FFmpeg
running, holding files open and using the CPU. Here every child is put into one Windows Job Object that this
process holds with JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE: when this process ends in any way, Windows closes the job's
handle and ends every process in the job, and the processes those children start (they join the job by
themselves).

Use:
  proc_guard.popen(command, ...)   in place of subprocess.Popen(command, ...)  (same arguments, a Popen back)
  proc_guard.run(command, ...)     in place of subprocess.run(command, ...)    (same arguments and result)
  proc_guard.guard(process)        after a Popen made elsewhere; guard_pid(pid) for a QProcess's processId()

Notes:
- Only the children started through these are in the job; Cutroom itself is not, so a browser or Explorer window
  opened through Windows (QDesktopServices, os.startfile) is never closed with Cutroom.
- popen() / run() make the child suspended, put it in the job, then let it run, so nothing it starts escapes.
  guard() / guard_pid() on a process already running: what it started before that moment is not in the job.
- A stand-in that a test put in place of subprocess.Popen / subprocess.run is called as it is (nothing to guard).
- Nothing here ever raises: if Windows refuses (an old Windows without nested jobs), the child runs unguarded and
  the log says so once. On other systems guard() does nothing.
"""

from __future__ import annotations

import logging
import os
import subprocess
import threading

_LOG = logging.getLogger("cutroom")
_STDLIB_POPEN = subprocess.Popen
_STDLIB_RUN = subprocess.run

JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000  # The job's last handle closed: every process in it ends.
_EXTENDED_LIMIT_INFORMATION = 9                  # JobObjectExtendedLimitInformation
_CREATE_SUSPENDED = 0x00000004
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_TERMINATE = 0x0001
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

_lock = threading.Lock()
_job = None          # The job's handle (an int) once made; never closed: closing it would end every child.
_failed = False      # Making the job failed once: do not try again.
_warned = False      # An assignment failed once: logged once.
_kernel32 = None


def _api():
    """kernel32 with typed functions (a private WinDLL, so other modules' windll.kernel32 stays as it is)."""
    global _kernel32
    if _kernel32 is None:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                     wintypes.DWORD)
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.IsProcessInJob.argtypes = (wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL))
        kernel32.IsProcessInJob.restype = wintypes.BOOL
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.restype = wintypes.BOOL
        _kernel32 = kernel32
    return _kernel32


def _limit_structure():
    import ctypes
    from ctypes import wintypes

    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount", "ReadTransferCount",
            "WriteTransferCount", "OtherTransferCount")]

    class BasicLimit(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class ExtendedLimit(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BasicLimit), ("IoInfo", IoCounters),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    return ExtendedLimit


def job_handle():
    """This process's job for its children (made on first use), or None where there is none."""
    global _job, _failed
    if os.name != "nt" or _failed:
        return None
    with _lock:
        if _job is not None or _failed:
            return _job
        try:
            import ctypes
            kernel32 = _api()
            handle = kernel32.CreateJobObjectW(None, None)  # No name; the handle is not inherited by children.
            if not handle:
                raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
            limits = _limit_structure()()
            # No breakaway allowed: the venv's python.exe launcher lets its children leave ITS job silently, and
            # with breakaway allowed here too they would leave this one as well (measured: the job worker's
            # FFmpeg outlived a dead Cutroom).
            limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not kernel32.SetInformationJobObject(handle, _EXTENDED_LIMIT_INFORMATION, ctypes.byref(limits),
                                                    ctypes.sizeof(limits)):
                error = ctypes.get_last_error()
                kernel32.CloseHandle(handle)
                raise OSError(error, "SetInformationJobObject failed")
            _job = handle
        except Exception as error:  # noqa: BLE001 - children then run unguarded, as before
            _failed = True
            _LOG.warning("Child processes cannot be tied to Cutroom (a Windows job could not be made): %s", error)
        return _job


def _assign(process_handle) -> bool:
    global _warned
    job = job_handle()
    if job is None or not process_handle:
        return False
    import ctypes
    if _api().AssignProcessToJobObject(job, int(process_handle)):
        return True
    error = ctypes.get_last_error()
    if not _warned:
        _warned = True
        _LOG.warning("A child process could not be tied to Cutroom (Windows error %s); it runs unguarded.", error)
    return False


def guard(process):
    """Put a started subprocess.Popen into the job; returns the same object. Anything else (a test's stand-in, a
    process that has already ended) is returned untouched."""
    handle = getattr(process, "_handle", None)
    if os.name == "nt" and isinstance(handle, int) and getattr(process, "returncode", 0) is None:
        try:
            _assign(handle)
        except Exception as error:  # noqa: BLE001 - never break a start over the guard
            _LOG.warning("A child process could not be tied to Cutroom: %s", error)
    return process


def guard_pid(pid) -> bool:
    """Put a running process given by its id (a QProcess's processId()) into the job. True when it is in it."""
    if os.name != "nt" or not pid or job_handle() is None:
        return False
    kernel32 = _api()
    handle = kernel32.OpenProcess(_PROCESS_SET_QUOTA | _PROCESS_TERMINATE, False, int(pid))
    if not handle:
        return False
    try:
        return _assign(handle)
    finally:
        kernel32.CloseHandle(handle)


def in_job(process) -> bool:
    """True when ``process`` (a Popen, or a process id) is in this process's job."""
    if os.name != "nt" or _job is None:
        return False
    import ctypes
    from ctypes import wintypes
    kernel32 = _api()
    opened = None
    handle = getattr(process, "_handle", None)
    if not isinstance(handle, int):
        opened = handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(process))
        if not handle:
            return False
    try:
        result = wintypes.BOOL(False)
        return bool(kernel32.IsProcessInJob(int(handle), _job, ctypes.byref(result)) and result.value)
    finally:
        if opened:
            kernel32.CloseHandle(opened)


def _resume(process) -> None:
    """Start a process made with CREATE_SUSPENDED (Popen keeps no thread handle: NtResumeProcess on the process)."""
    import ctypes
    ntdll = ctypes.WinDLL("ntdll")
    ntdll.NtResumeProcess.argtypes = (ctypes.c_void_p,)
    ntdll.NtResumeProcess.restype = ctypes.c_long
    status = ntdll.NtResumeProcess(int(process._handle))
    if status != 0:
        process.kill()
        raise OSError(f"The program could not be started (NtResumeProcess 0x{status & 0xFFFFFFFF:08X}).")


def popen(*args, **kwargs):
    """subprocess.Popen(...) whose process ends with Cutroom. On Windows the process is made suspended, put in the
    job and then started, so even what it starts in its first instant is in the job (the venv's python.exe
    launcher starts the real Python at once, and that one's children would otherwise escape)."""
    if os.name != "nt" or subprocess.Popen is not _STDLIB_POPEN or job_handle() is None:
        return guard(subprocess.Popen(*args, **kwargs))
    flags = int(kwargs.get("creationflags") or 0)
    kwargs["creationflags"] = flags | _CREATE_SUSPENDED
    process = subprocess.Popen(*args, **kwargs)
    try:
        guard(process)
    finally:
        if not flags & _CREATE_SUSPENDED:  # A caller that asked for a suspended process resumes it itself.
            _resume(process)
    return process


def run(*popenargs, **kwargs):
    """subprocess.run(...) whose process ends with Cutroom (the standard library's run, step by step)."""
    if subprocess.run is not _STDLIB_RUN:  # A test's stand-in: called exactly as the caller called run.
        return subprocess.run(*popenargs, **kwargs)
    input = kwargs.pop("input", None)
    capture_output = kwargs.pop("capture_output", False)
    timeout = kwargs.pop("timeout", None)
    check = kwargs.pop("check", False)
    if input is not None:
        if kwargs.get("stdin") is not None:
            raise ValueError("stdin and input arguments may not both be used.")
        kwargs["stdin"] = subprocess.PIPE
    if capture_output:
        if kwargs.get("stdout") is not None or kwargs.get("stderr") is not None:
            raise ValueError("stdout and stderr arguments may not be used with capture_output.")
        kwargs["stdout"] = subprocess.PIPE
        kwargs["stderr"] = subprocess.PIPE
    with popen(*popenargs, **kwargs) as process:
        try:
            stdout, stderr = process.communicate(input, timeout=timeout)
        except subprocess.TimeoutExpired as expired:
            process.kill()
            if os.name == "nt":
                expired.stdout, expired.stderr = process.communicate()
            else:
                process.wait()
            raise
        except BaseException:
            process.kill()
            raise
        code = process.poll()
        if check and code:
            raise subprocess.CalledProcessError(code, process.args, output=stdout, stderr=stderr)
    return subprocess.CompletedProcess(process.args, code, stdout, stderr)


__all__ = ["guard", "guard_pid", "in_job", "job_handle", "popen", "run"]
