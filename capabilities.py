"""Bounded, local runtime checks; advertised GPU codecs are not proof of support."""

from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import time

import proc_guard


HARDWARE_ENCODERS = ("h264_nvenc", "h264_qsv", "h264_amf")


class CapabilitiesCancelled(InterruptedError):
    pass


def _check_cancel(cancel_event) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise CapabilitiesCancelled("Capability inspection cancelled.")


def _run(command: list[str], *, cancel_event=None, timeout: float = 15) -> subprocess.CompletedProcess:
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    process = proc_guard.popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", **options)
    deadline = time.monotonic() + timeout
    try:
        while True:
            _check_cancel(cancel_event)
            if time.monotonic() >= deadline:
                raise TimeoutError("Local capability inspection timed out.")
            try:
                stdout, stderr = process.communicate(timeout=0.1)
                return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
            except subprocess.TimeoutExpired:
                continue
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.communicate(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate(timeout=2)


def _memory() -> dict:
    if os.name == "nt":
        class MemoryStatus(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                (name, ctypes.c_ulonglong) for name in (
                    "total_phys", "available_phys", "total_page", "available_page",
                    "total_virtual", "available_virtual", "available_extended_virtual",
                )
            ]
        status = MemoryStatus()
        status.length = ctypes.sizeof(status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return {"total_bytes": status.total_phys, "available_bytes": status.available_phys, "load_percent": status.load}
    return {"total_bytes": None, "available_bytes": None, "load_percent": None}


def _gpu_adapters(cancel_event=None) -> tuple[list[dict], str]:
    if os.name != "nt":
        return [], "Windows adapter reporting is unavailable on this platform."
    powershell = shutil.which("powershell.exe")
    if not powershell:
        return [], "Windows adapter reporting is unavailable; no PowerShell executable was found."
    try:
        result = _run([
            powershell, "-NoProfile", "-NonInteractive", "-Command",
            "Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM,DriverVersion | ConvertTo-Json -Compress",
        ], cancel_event=cancel_event, timeout=10)
        if result.returncode:
            return [], "Windows adapter query failed; hardware operation was not tested."
        data = json.loads(result.stdout)
        if isinstance(data, dict):
            data = [data]
        if not isinstance(data, list):
            return [], "Windows returned no adapter information."
        adapters = [{"name": str(value.get("Name", "Unknown")), "driver": str(value.get("DriverVersion", "Unknown")),
                     "reported_memory_bytes": value.get("AdapterRAM")} for value in data if isinstance(value, dict)]
        return adapters, "OS-reported adapter memory can underreport large VRAM. Compute and codec operation are separate checks."
    except CapabilitiesCancelled:
        raise
    except (OSError, TimeoutError, ValueError):
        return [], "Windows adapter information could not be read; software mode remains available when tested."


def _codec_names(text: str) -> list[str]:
    return sorted(set(re.findall(r"^\s*[VAS.][A-Z.]{5}\s+([A-Za-z0-9_]+)\s", text, re.MULTILINE)))


def test_encoder(ffmpeg: str, encoder: str, *, cancel_event=None) -> dict:
    """Actually encode three synthetic frames; no footage or output files used."""
    if encoder not in ("libx264", *HARDWARE_ENCODERS):
        raise ValueError("Only registered H.264 encoder probes can run.")
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "lavfi", "-i",
               "color=c=black:s=128x72:r=30:d=0.1", "-frames:v", "3", "-an", "-c:v", encoder]
    if encoder == "libx264":
        command += ["-preset", "ultrafast", "-threads", "1"]
    command += ["-f", "null", "-"]
    started = time.monotonic()
    try:
        result = _run(command, cancel_event=cancel_event, timeout=15)
        return {"encoder": encoder, "operation_tested": True, "available": result.returncode == 0,
                "elapsed_ms": round((time.monotonic() - started) * 1000),
                "detail": "Three synthetic frames encoded successfully." if result.returncode == 0 else result.stderr.strip()[-1500:] or "Encoder operation failed."}
    except CapabilitiesCancelled:
        raise
    except (OSError, TimeoutError) as error:
        return {"encoder": encoder, "operation_tested": True, "available": False,
                "elapsed_ms": round((time.monotonic() - started) * 1000), "detail": str(error)}


def inspect_capabilities(work_dir: Path, cancel_event=None, progress=None) -> dict:
    """Return a report. Run in a worker; it never enables hardware automatically."""
    _check_cancel(cancel_event)
    if progress:
        progress(0)
    directory = Path(work_dir).resolve()
    while not directory.exists() and directory != directory.parent:
        directory = directory.parent
    memory = _memory()
    report = {
        "format": "cutroom-local-capabilities", "schema_version": 1,
        "cpu": {"logical_cores": os.cpu_count() or 1, "description": platform.processor()},
        "memory": memory, "disk_free_bytes": shutil.disk_usage(directory).free,
        "recommended_workers": 1 if memory["total_bytes"] and memory["total_bytes"] <= 12 * 1024**3 else 2,
        "ffmpeg_path": shutil.which("ffmpeg"), "ffprobe_path": shutil.which("ffprobe"),
        "ffmpeg_version": None, "available_encoders": [], "available_decoders": [],
        "hardware_candidates": [], "gpu_adapters": [], "gpu_note": "",
        "software": {"encoder": "libx264", "listed": False, "operation_tested": False, "available": False,
                     "detail": "FFmpeg was not found on PATH."},
        "default_mode": "Unavailable", "available_tested_paths": [],
        "notes": ["Advertised hardware codecs are candidates only, not verified acceleration.",
                  "The renderer uses bounded software workers. Preview settings do not change export settings.",
                  "Integrated-graphics/8 GB baseline, long A/V sync and CPU/GPU comparisons still require workload tests."],
    }
    if report["ffmpeg_path"]:
        ffmpeg = report["ffmpeg_path"]
        try:
            version = _run([ffmpeg, "-version"], cancel_event=cancel_event, timeout=10)
            report["ffmpeg_version"] = version.stdout.splitlines()[0] if version.stdout else "Unknown"
            for option, key, percentage in (("-encoders", "available_encoders", 25), ("-decoders", "available_decoders", 45)):
                result = _run([ffmpeg, "-hide_banner", option], cancel_event=cancel_event, timeout=10)
                report[key] = _codec_names(result.stdout)
                if progress:
                    progress(percentage)
            report["hardware_candidates"] = [
                {"encoder": name, "listed": True, "operation_tested": False, "available": None,
                 "detail": "Listed by FFmpeg; driver/device operation has not been tested. Software mode remains selected."}
                for name in HARDWARE_ENCODERS if name in report["available_encoders"]
            ]
            if "libx264" in report["available_encoders"]:
                report["software"] = {**test_encoder(ffmpeg, "libx264", cancel_event=cancel_event), "listed": True}
                if report["software"]["available"]:
                    report["available_tested_paths"] = ["CPU"]
                    report["default_mode"] = "CPU"
            else:
                report["software"]["detail"] = "This FFmpeg build does not advertise the required libx264 software encoder."
        except CapabilitiesCancelled:
            raise
        except (OSError, TimeoutError) as error:
            report["software"]["detail"] = f"Local FFmpeg inspection failed: {error}"
    _check_cancel(cancel_event)
    if progress:
        progress(75)
    report["gpu_adapters"], report["gpu_note"] = _gpu_adapters(cancel_event)
    _check_cancel(cancel_event)
    if progress:
        progress(100)
    return report
