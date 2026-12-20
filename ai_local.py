"""Cutroom's own local model for Auto Edit (Continue Build Instructions section 2: "Bundled llama.cpp with Qwen3 or
Gemma 3, auto-installed by hardware check"; the owner's list item (f): "PC-spec detection + one-click offline model
install").

PC check (system_profile: the processor and its cores, memory, graphics adapters with their own video memory
through DXGI; and the free disk). For every model, model_need / limits_text say its download size, the memory it
uses and its limits, and fit says in plain words when it does not suit this PC (owner's decisions S04 and 24). The
recommendation is the largest Qwen3 model the PC runs comfortably beside Cutroom:

    less than 6 GB of memory    Qwen3 1.7B (8-bit, 1.8 GB)
    6 to 14 GB                  Qwen3 4B (4-bit, 2.5 GB)
    14 GB or more               Qwen3 8B (4-bit, 5.0 GB)

One click downloads llama.cpp's Windows build (llama-server.exe, release b11829) from GitHub and the model from
Hugging Face (Qwen3, Apache-2.0) into %LOCALAPPDATA%\\Cutroom Local\\ai, each checked against its published SHA-256
before it is used; an interrupted download resumes. The "local" provider then starts llama-server on
127.0.0.1:8735 when a plan needs it and stops it when Cutroom closes. Gemma 3 is not offered here: its files need a
Hugging Face account and accepting its licence.

Vision (docs/PHASE_B_VISION.md section 2): Qwen3-VL 2B and 4B (Apache-2.0) see pictures as well as read text. Each
is a model file and its image encoder (the "mmproj" file), both from the Qwen org's GGUF repositories and checked
against their published SHA-256; the server is started with --mmproj, and the install record then says
"vision": True. By hardware: no vision model under 12 GB of memory or without a graphics card (the face and scene
detectors do the work), Qwen3-VL 2B at 12 to 16 GB, Qwen3-VL 4B above. An entry whose checksum could not be
verified is marked "unverified" and is never downloaded.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
import zipfile

import proc_guard

PORT = 8735
USER_AGENT = "CutroomLocal/0.6 (local model setup)"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# The server is on 127.0.0.1: reached directly, never through the Windows system proxy (which does not bypass
# loopback addresses on every PC); downloads still go through it.
_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))
LLAMA_RELEASE = "b11829"  # 2026-10-22: at least two weeks old when chosen (2026-11-06).
BUILDS = {
    "cpu": {"title": "Processor (works everywhere)", "size": 24076171,
            "url": f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_RELEASE}/llama-{LLAMA_RELEASE}-bin-win-cpu-x64.zip",
            "sha256": "c534f35ce9c842f3bc224fadaecc82e1b49768f63e8320922f6dbd603f66395e"},
    "vulkan": {"title": "Graphics card (Vulkan; faster on most dedicated GPUs)", "size": 36876542,
               "url": f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_RELEASE}/llama-{LLAMA_RELEASE}-bin-win-vulkan-x64.zip",
               "sha256": "839ff55ce9cbee6a099b403b640ca6b694ee5d74b815e39f77fc5d2b20962f0d"},
}
# "kv_kib": the model's context cache per token in 16-bit (layers x key-value heads x 128 x 2 x 2 bytes: Qwen3 1.7B
# and Qwen3-VL 2B 28 x 8, the 4B and 8B models 36 x 8); the 8-bit cache is about half.
MODELS = {
    "qwen3-1.7b": {"title": "Qwen3 1.7B (8-bit)", "file": "Qwen3-1.7B-Q8_0.gguf", "repo": "Qwen/Qwen3-1.7B-GGUF",
                   "size": 1834426016, "context": 8192, "memory_gb": 0, "kv_kib": 112,
                   "sha256": "061b54daade076b5d3362dac252678d17da8c68f07560be70818cace6590cb1a"},
    "qwen3-4b": {"title": "Qwen3 4B (4-bit)", "file": "Qwen3-4B-Q4_K_M.gguf", "repo": "Qwen/Qwen3-4B-GGUF",
                 "size": 2497280256, "context": 12288, "memory_gb": 6, "kv_kib": 144,
                 "sha256": "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5"},
    "qwen3-8b": {"title": "Qwen3 8B (4-bit)", "file": "Qwen3-8B-Q4_K_M.gguf", "repo": "Qwen/Qwen3-8B-GGUF",
                 "size": 5027783488, "context": 16384, "memory_gb": 14, "kv_kib": 144,
                 "sha256": "d98cdcbd03e17ce47681435b5150e34c1417f50b5c0019dd560e4882c5745785"},
    # Vision models: sizes and SHA-256 (the LFS oid) from the Hugging Face file lists of Qwen/Qwen3-VL-2B-Instruct-GGUF
    # and Qwen/Qwen3-VL-4B-Instruct-GGUF (repository revisions of 2025-11-01, read 2026-11-07). The image encoder
    # is the 8-bit mmproj: about half the memory of the 16-bit one.
    "qwen3-vl-2b": {"title": "Qwen3-VL 2B (8-bit, sees pictures)", "file": "Qwen3VL-2B-Instruct-Q8_0.gguf",
                    "repo": "Qwen/Qwen3-VL-2B-Instruct-GGUF", "size": 1834427424, "context": 8192, "memory_gb": 12,
                    "vision": True, "kv_kib": 112,
                    "sha256": "1e8db19207c8ce0733ddd78c2eff8a9e22c27c82f4443df94c25792ed8fe04f2",
                    "mmproj": {"file": "mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf", "size": 445053216,
                               "sha256": "f9a68fabba69c3b81e153367b2c7521030b0fa8bb0de400c9599c8e6725f9c82"}},
    "qwen3-vl-4b": {"title": "Qwen3-VL 4B (4-bit, sees pictures)", "file": "Qwen3VL-4B-Instruct-Q4_K_M.gguf",
                    "repo": "Qwen/Qwen3-VL-4B-Instruct-GGUF", "size": 2497281664, "context": 12288, "memory_gb": 16,
                    "vision": True, "kv_kib": 144,
                    "sha256": "66358cb18bb6b3b1b6675aa412c7a88ef01d228f481184d13668e5201c730a0a",
                    "mmproj": {"file": "mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf", "size": 453974304,
                               "sha256": "30ba2c7dd3127a4561b6cba9d13d0f711c91bdb38742e2f56d73c8cb596bd06d"}},
}
# A vision model is the default only with a graphics card and this much memory (12 to 16 GB: the 2B model; more
# than 16 GB: the 4B model).
VISION_MIN_GB = 12
VISION_LARGE_GB = 16


class LocalModelError(RuntimeError):
    """Readable; safe to show."""


# One request at a time: the start of the last request (Auto Edit's instructions and command list, a few thousand
# tokens) stays in the server's cache, so a correction round or the next plan of the same goal reads only what
# changed. With four slots (llama-server's automatic choice) every request went to another slot and was read from
# the start (measured on a 4-core laptop, 2026-11-07: 9-13 tokens a second, an 8 500-token request ran past ten
# minutes).
SLOTS = 1
# The server reports its reading progress once per batch: 512 tokens is about half a minute on a slow laptop.
BATCH = 512


# The context cache (audit of 14 November 2026, llama-bench, Qwen3-4B Q4_K_M on 6 threads, reading 256 tokens at a
# depth of 2 048): the 8-bit cache 10.6 / 9.6 tokens a second, the 16-bit one 20.2 / 21.3 - half the reading time on
# the processor - for about 0.7 GB more memory at 12 288 tokens. So 16-bit on a PC with 16 GB of memory or more (it
# reports about 15.4 - 15.9 GB), 8-bit where memory is short. On the graphics card: llama.cpp's own default (16-bit)
# when the model and that cache fit in the card's own memory, else 8-bit.
F16_CACHE_MIN_GB = 15.0
CARD_SPARE_GB = 0.5  # The card's compute buffers beside the model and its cache.


def cache_gb(record: dict, kind: str = "f16") -> float:
    """The context cache of an install record's model at its context, in GB (``kind``: "f16" or "q8_0")."""
    kib = int(MODELS.get(record.get("model_key"), {}).get("kv_kib") or 144)
    per_token = kib * 1024 * (1.0 if kind == "f16" else 34 / 64)  # q8_0: 34 bytes for every 32 values.
    return int(record.get("context") or 8192) * per_token / 1024 ** 3


def _card_memory_gb() -> float:
    """The largest own memory of a graphics card in this PC (system_profile), 0 when not known."""
    try:
        import system_profile
        return float(system_profile.profile().get("vram_gb") or 0)
    except (OSError, ValueError, AttributeError, TypeError):
        return 0.0


def cache_type(record: dict) -> str:
    """The context cache's type for an install record: "f16" or "q8_0" (F16_CACHE_MIN_GB)."""
    if record.get("build") == "vulkan":
        card = float(record.get("device_gb") or 0) or _card_memory_gb()
        model = MODELS.get(record.get("model_key"), {})
        files = (int(model.get("size") or 0) + int((model.get("mmproj") or {}).get("size", 0))) / 1024 ** 3
        if not card or card >= files + cache_gb(record) + CARD_SPARE_GB:
            return "f16"
        return "q8_0"
    try:
        total = float(memory_gb()[0])
    except (OSError, ValueError, AttributeError, TypeError, IndexError):
        total = 0.0
    return "f16" if total >= F16_CACHE_MIN_GB else "q8_0"


def server_command(record: dict, port: int = PORT) -> list[str]:
    """llama-server's command line for an install record. Generation uses the physical cores (Cutroom keeps the
    rest); reading the request uses every logical processor (measured +46 % on the 4-core / 8-thread laptop). The
    graphics-card build runs on the card in record["device"] (card_device: the dedicated card, not the graphics
    inside the processor) when it is known."""
    logical = max(1, os.cpu_count() or 2)
    physical = max(1, logical // 2)
    cache = cache_type(record)
    command = [record["server"], "-m", record["model"], "--host", "127.0.0.1", "--port", str(port),
               "-c", str(record.get("context", 8192)), "-t", str(physical), "-tb", str(logical),
               "--parallel", str(SLOTS), "-b", str(BATCH), "--no-webui",
               # The context cache (cache_type; the 8-bit one needs flash attention) and no thinking phase: the
               # answer is a JSON plan held to its schema, and thinking costs minutes on a laptop.
               "-fa", "on", "-ctk", cache, "-ctv", cache, "--reasoning", "off"]
    if record.get("mmproj"):
        command += ["--mmproj", record["mmproj"]]  # A vision install: the image encoder beside the model.
    if record.get("build") == "vulkan":
        if record.get("device"):
            command += ["--device", record["device"]]
        command += ["-ngl", "99"]
    return command


# ----------------------------------------------------------------------------- the graphics card for llama.cpp
# llama-server --list-devices prints "  Vulkan1: NVIDIA GeForce RTX 2060 (6144 MiB, 5980 MiB free)". On the owner's
# laptop the graphics inside the processor (Intel UHD 630) can be listed first, as whisper found (R42), so the
# server is pinned to the dedicated card by its name, never by its place in the list.
_DEVICE_LINE = re.compile(r"^\s*(\w+\d+):\s*(.+?)\s*\((\d+) MiB")
_CARDS: dict[str, dict | None] = {}  # llama-server path -> its dedicated card (card_device), read once per run.


def vulkan_devices(server: str, timeout: float = 60) -> list[dict]:
    """[{"id": "Vulkan1", "name", "gb"}] that a llama-server build can use; [] when it cannot say."""
    try:
        output = proc_guard.run([str(server), "--list-devices"], capture_output=True, text=True, timeout=timeout,
                                creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    devices = []
    for line in f"{output.stdout or ''}\n{output.stderr or ''}".splitlines():
        match = _DEVICE_LINE.match(line)
        if match and match.group(1) not in {item["id"] for item in devices}:
            devices.append({"id": match.group(1), "name": match.group(2).strip(),
                            "gb": round(int(match.group(3)) / 1024, 1)})
    return devices


def pick_card(devices: list[dict]) -> dict | None:
    """The dedicated graphics card among llama.cpp's devices (the one with the most memory), or None."""
    cards = [item for item in devices if has_graphics_card([item["name"]])]
    return max(cards, key=lambda item: item["gb"]) if cards else None


def card_device(server: str) -> dict | None:
    """pick_card of the server's devices, read once per run (a second or two)."""
    key = str(server)
    if key not in _CARDS:
        _CARDS[key] = pick_card(vulkan_devices(key))
    return _CARDS[key]


def with_card(record: dict | None) -> dict | None:
    """The record a server starts with: a graphics-card install gets "device" and "device_gb" of the dedicated card
    (when llama.cpp sees one; else llama.cpp's own choice)."""
    if not record or record.get("build") != "vulkan" or record.get("device"):
        return record
    card = card_device(record["server"])
    return {**record, "device": card["id"], "device_gb": card["gb"]} if card else record


def card_switch(record: dict | None, check: dict) -> bool:
    """Whether to offer the graphics-card build for an install (``check``: pc_check): the installed model runs on
    the processor, while the PC check now chooses the graphics card (a dedicated card whose own memory holds the
    model). The owner's install of 7 November was "cpu", copied to the new laptop with an RTX 2060."""
    if not record or record.get("build", "cpu") != "cpu" or check.get("build") != "vulkan":
        return False
    key = record.get("model_key")
    return key in MODELS and fit(key, check, "vulkan")["level"] != "no"


def _listener_pid(port: int) -> int | None:
    """The process listening on 127.0.0.1:<port> (Windows netstat), or None."""
    if os.name != "nt":
        return None
    try:
        output = proc_guard.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, timeout=15,
                                creationflags=NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    for line in output.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1] == f"127.0.0.1:{port}" and parts[3].upper() == "LISTENING":
            try:
                return int(parts[4])
            except ValueError:
                return None
    return None


def _image_name(pid: int) -> str:
    try:
        output = proc_guard.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True,
                                text=True, timeout=15, creationflags=NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    first = output.strip().splitlines()[0] if output.strip() else ""
    return first.split(",")[0].strip('"') if first.startswith('"') else ""


_FOLDER: Path | None = None  # Set by configure(): <data folder>/ai of the window or command line in use.


def configure(data_dir) -> None:
    """The install of the local model lives in <data folder>/ai of the window (or command line) that uses it. The
    app's own data folder is %LOCALAPPDATA%\\Cutroom Local, so there nothing moves; a test's window and the
    Self-Test's, with data folders of their own, see no installed model and never start, stop or send requests to
    the owner's model server (they did: a test run on 2026-11-07 stopped the owner's running server)."""
    global _FOLDER
    _FOLDER = Path(data_dir) / "ai"


def install_dir() -> Path:
    if _FOLDER is not None:
        return _FOLDER
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Cutroom Local" / "ai"


# ----------------------------------------------------------------------------- PC check
def memory_gb() -> tuple[float, float]:
    """(total, available) physical memory in GB (system_profile)."""
    import system_profile
    return system_profile.memory_gb()


def graphics_adapters(timeout: float = 15) -> list[str]:
    """The names of the graphics adapters (system_profile: DXGI, read once per run; PowerShell's CIM when DXGI
    cannot be asked)."""
    if os.name != "nt":
        return []
    import system_profile
    return [item["name"] for item in system_profile.profile()["graphics"]]


def recommend(total_gb: float) -> str:
    """The largest text model the PC runs comfortably beside Cutroom (the vision models are chosen apart:
    recommend_vision)."""
    choice = "qwen3-1.7b"
    for key, model in MODELS.items():
        if not model.get("vision") and total_gb >= model["memory_gb"]:
            choice = key
    return choice


def has_graphics_card(adapters: list[str]) -> bool:
    """A dedicated graphics card among the adapters' names (NVIDIA, AMD Radeon, Intel Arc)."""
    return any(word in name.lower() for name in adapters
               for word in ("nvidia", "geforce", "radeon", "rtx", "gtx", "arc"))


def recommend_vision(total_gb: float, graphics_card: bool) -> str | None:
    """The vision model for a PC, or None: under 12 GB of memory or without a graphics card the face and scene
    detectors do the work; Qwen3-VL 2B at 12 to 16 GB; Qwen3-VL 4B above."""
    if not graphics_card or total_gb < VISION_MIN_GB:
        return None
    return "qwen3-vl-4b" if total_gb > VISION_LARGE_GB else "qwen3-vl-2b"


def pc_check(folder: Path | None = None) -> dict:
    """What this PC has (system_profile: processor, memory, graphics with their own memory, read once per run; the
    free disk), the recommended text and vision models, the build (the graphics card's only when the recommended
    model fits in its own memory) and the advice for every model (advice: fits / slow / will not fit)."""
    import system_profile
    total, available = memory_gb()
    folder = Path(folder or install_dir())
    probe = folder
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        free_gb = shutil.disk_usage(probe).free / 1024 ** 3
    except OSError:
        free_gb = 0.0
    adapters = graphics_adapters()
    try:
        profile = system_profile.profile()
    except (OSError, ValueError, AttributeError):
        profile = {"cpu": {}, "graphics": []}
    cards = [item for item in profile.get("graphics", []) if item["name"] in adapters]
    vram = max((item["vram_gb"] for item in cards), default=0.0)
    dedicated = has_graphics_card(adapters) or any(item["own_memory"] for item in cards)
    key = recommend(total)
    cpu = profile.get("cpu") or {}
    threads = cpu.get("threads") or os.cpu_count() or 1
    graphics = ", ".join(system_profile.describe_card(item) for item in cards) or ", ".join(adapters) or "unknown"
    processor = (f"{cpu['name']} ({cpu.get('cores', '?')} cores, {threads} threads)" if cpu.get("name")
                 else f"{threads} processor threads")
    reasons = [processor, f"{total:.1f} GB of memory ({available:.1f} GB free now)",
               f"{free_gb:.0f} GB free on the drive", "graphics: " + graphics]
    # The graphics-card build loads the whole model into the card's own memory: only when it fits there (a card
    # whose memory Windows does not report is trusted, as before).
    gpu_fits = dedicated and (not vram or vram >= model_need(key)["running_gb"])
    check = {"memory_gb": round(total, 1), "free_memory_gb": round(available, 1), "threads": threads,
             "cpu": cpu.get("name", ""), "cores": cpu.get("cores", 0), "graphics": cards, "vram_gb": vram,
             "free_disk_gb": round(free_gb, 1), "adapters": adapters, "recommended": key,
             "graphics_card": dedicated, "vision_recommended": recommend_vision(total, dedicated),
             "build": "vulkan" if gpu_fits else "cpu", "summary": "; ".join(reasons),
             "needs_gb": round((MODELS[key]["size"] + BUILDS["cpu"]["size"]) / 1024 ** 3 + 0.5, 1)}
    check["advice"] = {name: fit(name, check) for name in MODELS}
    return check


# ----------------------------------------------------------------------------- what a model needs (S04, 24)
RUN_OVERHEAD_GB = 1.0   # llama-server, its 8-bit context cache and buffers beside the model's file(s), measured
#                         roughly on the 4B (2.3 GB file: about 3.3 GB while it plans). A PC with 16 GB or more
#                         gets the 16-bit cache (cache_type: about 0.7 GB more on the 4B), which such a PC has.
SYSTEM_RESERVE_GB = 3.0  # Windows, Cutroom and the video it has open while a plan runs.


def model_need(key: str) -> dict:
    """What a local model needs: "download_gb" (model, image encoder), "running_gb" (memory while it runs), "pc_gb"
    (the memory of a PC it is meant for: MODELS memory_gb), "graphics_card" (a vision model wants one), "context"
    (tokens it reads at a time) and "vision"."""
    model = MODELS[key]
    files = model["size"] + int((model.get("mmproj") or {}).get("size", 0))
    return {"download_gb": round(files / 1024 ** 3, 1), "running_gb": round(files / 1024 ** 3 + RUN_OVERHEAD_GB, 1),
            "pc_gb": int(model.get("memory_gb") or 0), "graphics_card": bool(model.get("vision")),
            "context": int(model.get("context") or 0), "vision": bool(model.get("vision"))}


def limits_text(key: str) -> str:
    """Download size, memory and limits of a model in words, for the setup screen."""
    need = model_need(key)
    meant = (f"meant for PCs with {need['pc_gb']} GB of memory or more" if need["pc_gb"] else "runs on any PC")
    if need["graphics_card"]:
        meant += " and a graphics card"
    reads = f"reads up to {need['context']:,} tokens at a time (a longer talk is shortened to fit)"
    sees = "; it sees pictures as well as words" if need["vision"] else "; it reads words only"
    return (f"Download {need['download_gb']:.1f} GB. Uses about {need['running_gb']:.1f} GB of memory while it runs; "
            f"{meant}. Limits: {reads}{sees}.")


def fit(key: str, check: dict, build: str = "cpu") -> dict:
    """Whether a model suits a PC (``check``: pc_check): {"level": "fits" | "slow" | "no", "warning": a plain
    sentence ("" when it fits)}. "no": with Windows and Cutroom (SYSTEM_RESERVE_GB) it would not fit in memory, or
    the graphics-card build would not fit in the card's own memory; "slow": below the memory it is meant for, or a
    vision model without a graphics card (the owner's 8 GB laptop with Qwen3-VL 4B installed, 13 November)."""
    model, need = MODELS[key], model_need(key)
    total = float(check.get("memory_gb") or 0)
    card = check.get("graphics_card")
    card = has_graphics_card(check.get("adapters") or []) if card is None else bool(card)
    vram = float(check.get("vram_gb") or 0)
    title = model["title"]
    if not total:
        return {"level": "fits", "warning": ""}  # The memory is not known: nothing to warn about.
    if total < need["running_gb"] + SYSTEM_RESERVE_GB:
        return {"level": "no", "warning": (
            f"{title} will not fit on this PC: it uses about {need['running_gb']:.1f} GB of memory while it runs, "
            f"and this PC has {total:.1f} GB in all, of which Windows and Cutroom need about {SYSTEM_RESERVE_GB:.0f} "
            f"GB. It would not start, or the PC would stop responding. {_better(key, check)}").strip()}
    if build == "vulkan" and vram and vram < need["running_gb"]:
        return {"level": "no", "warning": (
            f"The graphics-card build loads all of {title} (about {need['running_gb']:.1f} GB) into the card's own "
            f"memory, and this card has {vram:.1f} GB. Choose \"Processor\" under \"Runs on\", or a smaller "
            "model.")}
    short = total < need["pc_gb"]
    no_card = need["graphics_card"] and not card
    if short or no_card:
        wants = f"{need['pc_gb']} GB of memory" + (" and a graphics card" if need["graphics_card"] else "")
        has = f"{total:.1f} GB" + (" and no graphics card of its own" if no_card else "")
        effect = "Cutroom and other programs become slow while it runs"
        if need["vision"]:
            effect += ", and looking at frames takes minutes"
        return {"level": "slow", "warning": (
            f"{title} is meant for PCs with {wants}. This PC has {has}: the model would use about "
            f"{need['running_gb']:.1f} GB of it, so {effect}. {_better(key, check)}").strip()}
    return {"level": "fits", "warning": ""}


def _better(key: str, check: dict) -> str:
    """What suits this PC instead, in words."""
    total = float(check.get("memory_gb") or 0)
    text_key = recommend(total)
    words = []
    if MODELS[key].get("vision"):
        card = check.get("graphics_card")
        card = has_graphics_card(check.get("adapters") or []) if card is None else bool(card)
        vision = recommend_vision(total, card)
        if vision and vision != key:
            words.append(f"{MODELS[vision]['title']} suits this PC for pictures.")
        elif not vision:
            words.append("Without a vision model, Cutroom's face and scene detectors look at the frames on this PC.")
        words.append(f"For plans, {MODELS[text_key]['title']} suits this PC.")
    elif text_key != key:
        words.append(f"{MODELS[text_key]['title']} suits this PC.")
    return " ".join(words)


# ----------------------------------------------------------------------------- downloads
def _sha256(path: Path) -> str:
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


RETRIES = 6  # Large downloads are often cut by the server; each retry continues where the last one stopped.


def _fetch(url: str, partial: Path, size: int, progress, cancel_event) -> None:
    """One attempt: continue the .part file from its current size. Raises OSError-like errors when cut off."""
    done = partial.stat().st_size if partial.is_file() else 0
    if done >= size:
        return
    headers = {"User-Agent": USER_AGENT}
    if done:
        headers["Range"] = f"bytes={done}-"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as response:
        if done and response.status != 206:
            done = 0  # The server sent the whole file again.
        with open(partial, "ab" if done else "wb") as written:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise LocalModelError("Download stopped; it continues where it stopped next time.")
                block = response.read(1 << 20)
                if not block:
                    break
                written.write(block)
                done += len(block)
                if progress:
                    progress(done, size)


def download(url: str, target: Path, size: int, sha256: str, *, progress=None, cancel_event=None,
             retries: int = RETRIES) -> Path:
    """Download to target (resuming a .part file, retrying when the connection is cut), then check the size and
    SHA-256 before it may be used."""
    target = Path(target)
    if target.is_file() and target.stat().st_size == size and _sha256(target) == sha256:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    if partial.is_file() and partial.stat().st_size > size:
        partial.unlink()
    for attempt in range(retries + 1):
        try:
            _fetch(url, partial, size, progress, cancel_event)
            if partial.is_file() and partial.stat().st_size >= size:
                break
            problem = "the server ended the download early"
        except LocalModelError:
            raise
        except urllib.error.HTTPError as error:
            if error.code == 416 and partial.is_file():
                break  # Nothing left to send: the file is complete.
            if error.code < 500 and error.code != 429:
                raise LocalModelError(f"The download was refused ({error.code}).") from error
            problem = f"the server answered {error.code}"
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            problem = str(getattr(error, "reason", error))
        if attempt == retries:
            raise LocalModelError(f"The download was interrupted ({problem}); it continues where it stopped next "
                                  "time.")
        time.sleep(min(2 ** attempt, 20))
    arrived = partial.stat().st_size if partial.is_file() else 0
    if arrived != size:
        raise LocalModelError(f"{target.name} arrived incomplete ({arrived} of {size} bytes); try again to "
                              "continue.")
    if _sha256(partial) != sha256:
        partial.unlink()
        raise LocalModelError(f"{target.name} did not match its published checksum and was removed. Try again.")
    os.replace(partial, target)
    return target


def _extract(archive: Path, folder: Path) -> None:
    with zipfile.ZipFile(archive) as bundle:
        for member in bundle.infolist():
            path = Path(member.filename)
            if path.is_absolute() or ".." in path.parts:
                raise LocalModelError("The llama.cpp archive contains an unsafe path.")
        bundle.extractall(folder)


def installed(folder: Path | None = None) -> dict | None:
    """{"server", "model", "model_key", "context", "build", "vision"} of the installed local model, or None.
    "vision" is True when the install has its image encoder (the mmproj file) on disk, so the server sees
    pictures; a vision install whose mmproj file is gone still reads text, started without --mmproj."""
    folder = Path(folder or install_dir())
    try:
        record = json.loads((folder / "local.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not (isinstance(record, dict) and Path(record.get("server", "")).is_file()
            and Path(record.get("model", "")).is_file()):
        return None
    mmproj = record.get("mmproj")
    record["vision"] = bool(isinstance(mmproj, str) and mmproj and Path(mmproj).is_file())
    if not record["vision"]:
        record.pop("mmproj", None)
    return record


def configured_install() -> dict | None:
    """installed() of the folder configure() set (the window's or the command line's data folder); None before
    configure(), so a dialog shown by a test or another host never reads the default data folder."""
    return installed() if _FOLDER is not None else None


def install(model_key: str, build: str = "cpu", *, folder: Path | None = None, progress=None,
            cancel_event=None) -> dict:
    """Download (or reuse) llama.cpp's server and the model, check both, and record them. ``progress(text, done,
    total)``."""
    if model_key not in MODELS or build not in BUILDS:
        raise LocalModelError("Unknown model or build.")
    folder = Path(folder or install_dir())
    model, server_build = MODELS[model_key], BUILDS[build]
    mmproj = model.get("mmproj")
    if model.get("unverified") or len(str(model.get("sha256") or "")) != 64 or (
            mmproj and len(str(mmproj.get("sha256") or "")) != 64):
        raise LocalModelError(f"{model['title']} cannot be installed: Cutroom could not verify its published "
                              "checksum, so it does not download it. Choose another model.")
    need = model["size"] + (mmproj["size"] if mmproj else 0) + server_build["size"] * 3
    try:
        probe = folder if folder.exists() else folder.parent if folder.parent.exists() else Path(folder.anchor)
        if shutil.disk_usage(probe).free < need:
            raise LocalModelError(f"Not enough free disk space: {need / 1024 ** 3:.1f} GB are needed.")
    except OSError:
        pass

    def step(text):
        return (lambda done, total: progress(text, done, total)) if progress else None
    archive = download(server_build["url"], folder / "downloads" / Path(server_build["url"]).name,
                       server_build["size"], server_build["sha256"], progress=step("llama.cpp"),
                       cancel_event=cancel_event)
    target = folder / f"llama-{LLAMA_RELEASE}-{build}"
    server = next(target.rglob("llama-server.exe"), None) if target.is_dir() else None
    if server is None:
        _extract(archive, target)
        server = next(target.rglob("llama-server.exe"), None)
    if server is None:
        raise LocalModelError("The llama.cpp download has no llama-server.exe.")
    if build == "vulkan" and os.name == "nt":
        # The graphics-card build is kept only when llama.cpp sees a dedicated card: on the graphics inside the
        # processor alone it is slower than the processor build (whisper on the Intel UHD 630, R42).
        devices = vulkan_devices(str(server))
        if pick_card(devices) is None:
            seen = ", ".join(item["name"] for item in devices) or "no graphics device"
            raise LocalModelError(f"The graphics-card version of llama.cpp cannot see a graphics card of its own on "
                                  f"this PC (it sees: {seen}). Update the graphics card's driver and try again; "
                                  "until then Cutroom keeps its model on the processor.")
    gguf = download(f"https://huggingface.co/{model['repo']}/resolve/main/{model['file']}",
                    folder / "models" / model["file"], model["size"], model["sha256"],
                    progress=step(model["title"]), cancel_event=cancel_event)
    record = {"server": str(server), "model": str(gguf), "model_key": model_key, "context": model["context"],
              "build": build, "release": LLAMA_RELEASE, "installed": time.strftime("%Y-%m-%d %H:%M:%S")}
    if mmproj:  # The image encoder: the same resuming, checked download.
        encoder = download(f"https://huggingface.co/{model['repo']}/resolve/main/{mmproj['file']}",
                           folder / "models" / mmproj["file"], mmproj["size"], mmproj["sha256"],
                           progress=step(f"{model['title']}: image encoder"), cancel_event=cancel_event)
        record["mmproj"] = str(encoder)
    record["vision"] = bool(mmproj)
    (folder / "local.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    return record


# ----------------------------------------------------------------------------- the server
class LocalServer:
    """llama-server for the "local" provider: started when a plan needs it, stopped when Cutroom closes."""

    def __init__(self, port: int = PORT):
        self.port = port
        self.process: subprocess.Popen | None = None
        self.command: list[str] | None = None  # The command line our running server was started with.
        self.adopted = False  # A server left from an earlier run answers on the port and is used as it is.
        self.lock = threading.Lock()

    @property
    def endpoint(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def healthy(self, timeout: float = 2) -> bool:
        try:
            with _DIRECT.open(f"http://127.0.0.1:{self.port}/health", timeout=timeout) as response:
                return response.status == 200
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return False

    def props(self, timeout: float = 3) -> dict:
        """The running server's /props (total_slots, model_path...), {} when it does not say."""
        try:
            with _DIRECT.open(f"http://127.0.0.1:{self.port}/props", timeout=timeout) as response:
                data = json.loads(response.read().decode("utf-8"))
                return data if isinstance(data, dict) else {}
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return {}

    def _replace_stale(self, record: dict | None = None) -> bool:
        """A llama-server answering on the port that this Cutroom did not start, with other settings than
        server_command's (an older Cutroom's: four slots, so nothing was reused between requests; or one that
        cannot see while the install is a vision model): stopped, so a new one starts with the current settings.
        Only a process named llama-server.exe is stopped; a server whose settings cannot be read is used as it is.
        True when it was stopped."""
        props = self.props()
        slots = props.get("total_slots")
        modalities = props.get("modalities")
        blind = (bool((record or {}).get("vision")) and isinstance(modalities, dict)
                 and modalities.get("vision") is False)
        if slots in (None, SLOTS) and not blind:
            return False
        pid = _listener_pid(self.port)
        if pid is None or _image_name(pid).lower() != "llama-server.exe":
            return False
        if blind:
            logging.getLogger("cutroom").info("Restarting the llama-server on port %s: it was started without the "
                                              "image encoder of the installed vision model.", self.port)
        else:
            logging.getLogger("cutroom").info("Restarting the llama-server on port %s (%s slots; Cutroom uses %s).",
                                              self.port, slots, SLOTS)
        proc_guard.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, creationflags=NO_WINDOW,
                       timeout=30)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and self.healthy(timeout=1):
            time.sleep(0.3)
        return not self.healthy(timeout=1)

    def ensure(self, record: dict | None = None, *, wait_s: float = 180, cancel_event=None) -> str:
        """Start the server (if none answers) with the installed model; returns the endpoint. A server that answers
        already - ours, or one left from a run that ended without stopping it - is used as it is: starting another
        beside it could only fail to bind."""
        with self.lock:
            if self.healthy():
                ours = self.process is not None and self.process.poll() is None
                wanted = with_card(record or installed())
                if ours and wanted is not None and self.command not in (None, server_command(wanted, self.port)):
                    # Another model was installed since our server started (a vision model, say): restarted below.
                    logging.getLogger("cutroom").info("Restarting the local model server for the model installed "
                                                      "since it started.")
                elif ours or (self.adopted and not (wanted or {}).get("vision")):
                    return self.endpoint
                elif not self._replace_stale(wanted):
                    if not self.adopted:
                        logging.getLogger("cutroom").info("Using the llama-server already answering on port %s.",
                                                          self.port)
                    self.adopted = True
                    return self.endpoint
            record = with_card(record or installed())
            if record is None:
                raise LocalModelError("No local model is installed yet: Auto Edit > Set Up Local AI.")
            self.stop()
            self.adopted = False
            command = server_command(record, self.port)
            log = install_dir() / "llama-server.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            with open(log, "wb") as output:
                self.process = proc_guard.popen(command, stdout=output, stderr=subprocess.STDOUT,
                                                stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
            self.command = command
            deadline = time.monotonic() + wait_s
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    tail = log.read_text(encoding="utf-8", errors="replace")[-600:]
                    if "bind" in tail.lower():  # llama-server: "couldn't bind HTTP server socket".
                        raise LocalModelError(f"Port {self.port} is used by another program, so the local model "
                                              "server could not start. Close that program (or restart this PC) "
                                              "and try again.")
                    raise LocalModelError(f"The local model server stopped while loading: {tail}")
                if cancel_event is not None and cancel_event.is_set():
                    self.stop()
                    raise LocalModelError("Stopped.")
                if self.healthy():
                    return self.endpoint
                time.sleep(0.5)
            self.stop()
            raise LocalModelError("The local model took too long to load. Close other programs and try again.")

    def stop(self) -> None:
        """Stop the server and anything it started (Windows does not end a process's children with it)."""
        process, self.process = self.process, None
        self.command = None
        if process is None or process.poll() is not None:
            return
        if os.name == "nt":
            proc_guard.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True,
                           creationflags=NO_WINDOW, timeout=30)
        else:
            process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


SERVER = LocalServer()

__all__ = ["BUILDS", "F16_CACHE_MIN_GB", "LLAMA_RELEASE", "LocalModelError", "LocalServer", "MODELS", "PORT", "SERVER",
           "VISION_LARGE_GB", "VISION_MIN_GB", "cache_gb", "cache_type", "card_device", "card_switch", "download",
           "fit", "has_graphics_card", "install", "install_dir", "installed", "limits_text", "memory_gb",
           "model_need", "pc_check", "pick_card", "recommend", "recommend_vision", "vulkan_devices", "with_card"]
