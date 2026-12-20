"""What this PC has, for choosing local AI models (owner's decisions S04 and 24: "Automatic CPU / RAM / GPU / VRAM
detection chooses local models; an Advanced button for manual choice; sizes and resource warnings shown").

  processor   its name (the registry's ProcessorNameString), physical cores (GetLogicalProcessorInformationEx) and
              logical processors
  memory      total and free physical memory (GlobalMemoryStatusEx; free is read again on every call)
  graphics    every graphics adapter Windows reports through DXGI (CreateDXGIFactory1, EnumAdapters1, GetDesc1 by
              ctypes): its name, its own video memory, the system memory it may share, and whether it is a card
              with memory of its own; when DXGI cannot be asked, the names and memory from PowerShell's CIM
              (Win32_VideoController; its AdapterRAM stops at 4 GB)

No new dependency and nothing is installed; the processor and graphics are read once per run (profile() keeps
them), memory every time. ai_local.pc_check builds its PC check and the model advice on it.
"""

from __future__ import annotations

import ctypes
import json
import os
import struct
import subprocess
import threading
import time

import proc_guard

GIB = 1024 ** 3
OWN_MEMORY_GB = 2.0  # A graphics adapter with at least this much memory of its own counts as a graphics card.
VENDORS = {0x10DE: "NVIDIA", 0x1002: "AMD", 0x1022: "AMD", 0x8086: "Intel", 0x1414: "Microsoft",
           0x5143: "Qualcomm"}
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_CACHE: dict = {}
_LOCK = threading.Lock()


# ----------------------------------------------------------------------------- memory
class _MemoryStatus(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def memory_gb() -> tuple[float, float]:
    """(total, free) physical memory in GB; (0, 0) when Windows does not say."""
    if os.name != "nt":
        return 0.0, 0.0
    status = _MemoryStatus()
    status.dwLength = ctypes.sizeof(_MemoryStatus)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return 0.0, 0.0
    return status.ullTotalPhys / GIB, status.ullAvailPhys / GIB


# ----------------------------------------------------------------------------- processor
def _cpu_name() -> str:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            return " ".join(str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).split())
    except (ImportError, OSError):
        return ""


def _physical_cores() -> int:
    """Processor cores (RelationProcessorCore entries of GetLogicalProcessorInformationEx); 0 when unknown."""
    if os.name != "nt":
        return 0
    kernel = ctypes.windll.kernel32
    length = ctypes.c_ulong(0)
    kernel.GetLogicalProcessorInformationEx(0, None, ctypes.byref(length))
    if not length.value:
        return 0
    buffer = ctypes.create_string_buffer(length.value)
    if not kernel.GetLogicalProcessorInformationEx(0, buffer, ctypes.byref(length)):
        return 0
    data, offset, cores = buffer.raw[:length.value], 0, 0
    while offset + 8 <= len(data):
        relationship, size = struct.unpack_from("<II", data, offset)
        if size <= 0:
            break
        cores += relationship == 0
        offset += size
    return cores


def _read_cpu() -> dict:
    threads = os.cpu_count() or 1
    try:
        cores = _physical_cores()
    except (OSError, AttributeError, struct.error):
        cores = 0
    return {"name": _cpu_name() or "processor", "cores": cores or max(1, threads // 2), "threads": threads}


# ----------------------------------------------------------------------------- graphics
class _Luid(ctypes.Structure):
    _fields_ = [("LowPart", ctypes.c_uint32), ("HighPart", ctypes.c_int32)]


class _AdapterDesc1(ctypes.Structure):  # DXGI_ADAPTER_DESC1
    _fields_ = [("Description", ctypes.c_wchar * 128), ("VendorId", ctypes.c_uint), ("DeviceId", ctypes.c_uint),
                ("SubSysId", ctypes.c_uint), ("Revision", ctypes.c_uint), ("DedicatedVideoMemory", ctypes.c_size_t),
                ("DedicatedSystemMemory", ctypes.c_size_t), ("SharedSystemMemory", ctypes.c_size_t),
                ("AdapterLuid", _Luid), ("Flags", ctypes.c_uint)]


class _Guid(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16),
                ("Data4", ctypes.c_ubyte * 8)]


_IID_FACTORY1 = _Guid(0x770AAE78, 0xF26F, 0x4DBA, (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87))
_NOT_FOUND = ctypes.c_long(0x887A0002).value  # DXGI_ERROR_NOT_FOUND: no adapter at that index.
_SOFTWARE = 0x2  # DXGI_ADAPTER_FLAG_SOFTWARE (Microsoft Basic Render Driver).


def _method(pointer, index: int, *arguments):
    """A COM object's method ``index`` (its vtable slot) as a callable returning an HRESULT."""
    table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *arguments)(table[index])


def card(name: str, own_bytes: int, shared_bytes: int = 0, vendor: str = "") -> dict:
    """One graphics adapter in the profile's shape."""
    own = round(own_bytes / GIB, 2)
    return {"name": " ".join(str(name).split()), "vendor": vendor, "vram_gb": own,
            "shared_gb": round(shared_bytes / GIB, 1), "own_memory": own >= OWN_MEMORY_GB}


def _dxgi_cards() -> list[dict]:
    """The hardware graphics adapters (software ones left out) through DXGI. OSError when DXGI is not there."""
    dxgi = ctypes.WinDLL("dxgi")
    factory = ctypes.c_void_p()
    if dxgi.CreateDXGIFactory1(ctypes.byref(_IID_FACTORY1), ctypes.byref(factory)) != 0 or not factory:
        raise OSError("DXGI did not answer")
    cards = []
    try:
        enum_adapters1 = _method(factory, 12, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p))  # IDXGIFactory1
        for index in range(16):
            adapter = ctypes.c_void_p()
            result = enum_adapters1(factory, index, ctypes.byref(adapter))
            if result == _NOT_FOUND or result != 0 or not adapter:
                break
            try:
                desc = _AdapterDesc1()
                if _method(adapter, 10, ctypes.POINTER(_AdapterDesc1))(adapter, ctypes.byref(desc)) != 0:
                    continue  # IDXGIAdapter1::GetDesc1
                if desc.Flags & _SOFTWARE:
                    continue
                cards.append(card(desc.Description, desc.DedicatedVideoMemory, desc.SharedSystemMemory,
                                  VENDORS.get(desc.VendorId, "")))
            finally:
                _method(adapter, 2)(adapter)  # Release
    finally:
        _method(factory, 2)(factory)
    return cards


def _cim_cards(timeout: float = 15) -> list[dict]:
    """The adapters from PowerShell's CIM (Win32_VideoController), when DXGI cannot be asked."""
    try:
        output = proc_guard.run(["powershell", "-NoProfile", "-Command",
                                 "Get-CimInstance Win32_VideoController | Select-Object Name, AdapterRAM | "
                                 "ConvertTo-Json -Compress"], capture_output=True, text=True, timeout=timeout,
                                creationflags=_NO_WINDOW).stdout
        rows = json.loads(output or "[]")
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    rows = rows if isinstance(rows, list) else [rows]
    return [card(row.get("Name") or "graphics", int(row.get("AdapterRAM") or 0))
            for row in rows if isinstance(row, dict) and row.get("Name")]


def _read_graphics() -> list[dict]:
    if os.name != "nt":
        return []
    try:
        return _dxgi_cards()
    except (OSError, AttributeError, ValueError):
        return _cim_cards()


# ----------------------------------------------------------------------------- the profile
def profile(*, refresh: bool = False) -> dict:
    """{"cpu": {"name", "cores", "threads"}, "memory_gb", "free_memory_gb", "graphics": [card], "vram_gb" (the
    largest own video memory), "graphics_card" (an adapter with OWN_MEMORY_GB of its own), "read_ms"}. The processor
    and graphics are read once per run (``refresh`` reads them again); memory is read every time."""
    with _LOCK:
        if refresh or "static" not in _CACHE:
            started = time.perf_counter()
            static = {"cpu": _read_cpu(), "graphics": _read_graphics()}
            static["read_ms"] = round((time.perf_counter() - started) * 1000)
            _CACHE["static"] = static
        static = _CACHE["static"]
    total, free = memory_gb()
    graphics = [dict(item) for item in static["graphics"]]
    return {"cpu": dict(static["cpu"]), "memory_gb": round(total, 1), "free_memory_gb": round(free, 1),
            "graphics": graphics, "vram_gb": max((item["vram_gb"] for item in graphics), default=0.0),
            "graphics_card": any(item["own_memory"] for item in graphics), "read_ms": static["read_ms"]}


def describe_card(item: dict) -> str:
    """One adapter in words: "NVIDIA GeForce RTX 3050 (4.0 GB of its own)" or "Intel UHD Graphics 620 (shares the
    PC's memory)"."""
    if item.get("own_memory"):
        return f"{item['name']} ({item['vram_gb']:.1f} GB of its own)"
    return f"{item['name']} (shares the PC's memory)"


def summary(data: dict) -> str:
    """The profile in one line of words."""
    cpu = data.get("cpu") or {}
    parts = []
    if cpu:
        parts.append(f"{cpu.get('name', 'processor')} ({cpu.get('cores', '?')} cores, {cpu.get('threads', '?')} "
                     "threads)")
    parts.append(f"{data.get('memory_gb', 0):.1f} GB of memory ({data.get('free_memory_gb', 0):.1f} GB free now)")
    cards = data.get("graphics") or []
    parts.append("graphics: " + (", ".join(describe_card(item) for item in cards) or "unknown"))
    return "; ".join(parts)


def reset_for_tests() -> None:
    with _LOCK:
        _CACHE.clear()


__all__ = ["OWN_MEMORY_GB", "card", "describe_card", "memory_gb", "profile", "reset_for_tests", "summary"]
