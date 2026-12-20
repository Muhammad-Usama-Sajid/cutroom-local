"""Verified hardware video encoding (H.264, H.265 / HEVC and AV1) for previews and the Fast export.

A hardware encoder is only ever selected after it ACTUALLY encoded frames on this machine (operation test), never
because FFmpeg lists it. The probe runs in worker threads (never on the UI thread) and is cached for the process;
``save_record`` / ``load_record`` keep what passed on this PC in a small JSON file, which is only trusted for the same
computer, the same FFmpeg file and for RECORD_MAX_AGE_DAYS. Any failure falls back to software with an explanation.

Phase E wave 1 (deep research 13 Nov 2026, report 05 section 2.1, combined report rank 7): the HEVC and AV1 hardware
encoders are tested too. Measured on the owner's laptop (Intel UHD 620): h264_qsv 1.9x faster than x264 veryfast at
VMAF 95.2 against 95.9; hevc_qsv 7.7x faster than x265 "fast"; av1_qsv fails (the UHD 620 has no AV1 block).
Previews use H.264 only (``preview_encoder``); the HEVC and AV1 rows serve Export Media's Fast export.

15 Nov 2026 (the owner's RTX 2060, driver 526.47 -> 621.24): the record names the graphics driver versions too, so a
driver update makes the test run again; a record that told the owner to update a driver is never trusted (it is out of
date the moment he does); the window's first preview tests H.265 as well, after its H.264 answer, and saves the record.
Measured with driver 621.24: h264_nvenc and hevc_nvenc pass, av1_nvenc fails ("No capable devices": the RTX 20 series
has no AV1 encoder), h264_qsv / hevc_qsv pass on the Intel UHD 630.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import threading
import time

import media_engine as engine
import proc_guard

# Order = preference when several work for one codec. Arguments are constant-quality settings comparable to the
# High preview / export preset. The HEVC rows are tagged hvc1 so Windows and Apple players open the file.
ENCODER_ARGS = {
    "h264_nvenc": ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "21", "-b:v", "0", "-pix_fmt", "yuv420p"],
    "h264_qsv": ["-c:v", "h264_qsv", "-preset", "medium", "-global_quality", "21", "-pix_fmt", "nv12"],
    "h264_amf": ["-c:v", "h264_amf", "-quality", "quality", "-rc", "cqp", "-qp_i", "20", "-qp_p", "22", "-pix_fmt", "nv12"],
    "hevc_nvenc": ["-c:v", "hevc_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "23", "-b:v", "0",
                   "-pix_fmt", "yuv420p", "-tag:v", "hvc1"],
    # Report 05's measured row: medium, global_quality 23 (6.9 s for 300 1080p frames, VMAF 94.2).
    "hevc_qsv": ["-c:v", "hevc_qsv", "-preset", "medium", "-global_quality", "23", "-pix_fmt", "nv12",
                 "-tag:v", "hvc1"],
    "hevc_amf": ["-c:v", "hevc_amf", "-quality", "quality", "-rc", "cqp", "-qp_i", "22", "-qp_p", "24",
                 "-pix_fmt", "nv12", "-tag:v", "hvc1"],
    # AV1 hardware exists only on newer chips (NVIDIA RTX 40+, Intel Arc / Core Ultra, AMD RX 7000+); these rows are
    # tested like the others and simply fail elsewhere. Not tried on such a chip yet (none here).
    "av1_nvenc": ["-c:v", "av1_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "30", "-b:v", "0",
                  "-pix_fmt", "yuv420p"],
    "av1_qsv": ["-c:v", "av1_qsv", "-preset", "medium", "-global_quality", "30", "-pix_fmt", "nv12"],
    "av1_amf": ["-c:v", "av1_amf", "-quality", "quality", "-rc", "cqp", "-qp_i", "120", "-qp_p", "130",
                "-pix_fmt", "nv12"],
}
# The smallest picture (width, height) an encoder takes; smaller is exported with the software encoder (fits). NVENC's
# own limits, measured 15 Nov 2026 on the RTX 2060 (driver 621.24, FFmpeg 9.0.2): h264_nvenc 146 x 50 works and 144 or
# 48 fail ("Frame Dimension less than the minimum supported value"), hevc_nvenc 130 x 34 works and 128 or 32 fail -
# NVIDIA's published minimums 145 x 49 and 129 x 33. Quick Sync took 32 x 32 here (16 x 16 failed); no limit is kept
# for it: a small Quick Sync export that fails is exported once more in software (main_window.export_work).
MIN_SIZE = {"h264_nvenc": (145, 49), "hevc_nvenc": (129, 33)}
CODECS = ("h264", "hevc", "av1")
CODEC_LABELS = {"h264": "H.264", "hevc": "H.265 (HEVC)", "av1": "AV1"}
VENDOR_LABELS = {"nvenc": "NVIDIA graphics card (NVENC)", "qsv": "Intel Quick Sync", "amf": "AMD AMF"}
# The H.264 names keep their old labels (the status bar's "GPU: Intel Quick Sync").
LABELS = {name: VENDOR_LABELS[name.split("_", 1)[1]] + ("" if name.startswith("h264_") else
                                                         " " + CODEC_LABELS[name.split("_", 1)[0]])
          for name in ENCODER_ARGS}

TEST_SOURCE = "testsrc2=s=256x144:r=30:d=0.2"
TEST_FRAMES = 6
RECORD_NAME = "hardware-encoders.json"  # In the data folder; main_window decides where (tests use temporary folders).
RECORD_VERSION = 1
RECORD_MAX_AGE_DAYS = 30  # A driver update can break an encoder; the test runs again after this many days.
# The window's first preview tests these codecs (H.264 first, for the preview; H.265 after it, for Export Media) and
# saves the record, so Fast export knows this PC's encoders without Preferences > Test hardware now.
PREVIEW_RECORD_CODECS = ("h264", "hevc")
# Windows keeps one subkey per display adapter ("0000", "0001", ...) under the display class, each with the installed
# driver's DriverVersion (the RTX 2060's 621.24 is "32.0.16.2124"). Read straight from the registry: no process.
DISPLAY_CLASS_KEY = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"

_lock = threading.Lock()
_rows: dict[str, dict] = {}  # encoder -> its operation-test row, for this process.
_listed: str | None = None    # FFmpeg's -encoders text, read once.
_ffmpeg: str = ""
_later: threading.Thread | None = None  # The first preview's H.265 test and record save (once per process).
_decoders: dict[str, bool] = {}  # codec -> whether the NVIDIA decoder passed decode_test in this process.
_decode_lock = threading.Lock()

# NVIDIA's video decoder (NVDEC) for large H.264 / H.265 sources in exports (15 Nov 2026, EXPORTFAST): the owner's
# 4K vertical clip decoded on the processor took about 45 s of CPU time for 21 s of video; NVDEC gives the very same
# frames (checked frame by frame: decode_test) with almost no CPU. Used only after this PC's decode test passed.
DECODE_CODECS = {"h264": "libx264", "hevc": "libx265"}
DECODE_TEST_SOURCE = "testsrc2=s=320x240:r=30:d=0.4"


BUSY_PERCENT = 50  # The NVIDIA card is "busy" above this use (another program's AI model or speech recognition).


def card_busy() -> bool:
    """True when the NVIDIA card is busy with other work right now (nvidia-smi's use above BUSY_PERCENT). Measured
    15 Nov 2026: a 4K export decoding on the card waited about 11 minutes while a speech model ran on it; on the
    processor it does not wait. No nvidia-smi (no NVIDIA card or driver): False."""
    try:
        process = proc_guard.run(["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=10, **engine._process_options())
        values = [int(line.strip()) for line in process.stdout.splitlines() if line.strip().isdigit()]
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return False
    return bool(values) and max(values) > BUSY_PERCENT


def decode_test(codec: str, cancel_event=None) -> bool:
    """True when this PC's NVIDIA decoder (FFmpeg -hwaccel cuda) decodes a small ``codec`` test clip to exactly the
    frames the software decoder gives (framemd5). Run once per process and codec (worker threads only); any failure
    answers False (software decoding)."""
    if codec not in DECODE_CODECS or (os.name != "nt" and not sys.platform.startswith("linux")):
        return False
    with _decode_lock:
        if codec in _decoders:
            return _decoders[codec]
        ffmpeg, _ = engine.discover_tools()
        ok = False
        import tempfile
        with tempfile.TemporaryDirectory(prefix="cutroom-decode-test-") as folder:
            clip = Path(folder) / "test.mp4"
            try:
                made = proc_guard.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "lavfi",
                                       "-i", DECODE_TEST_SOURCE, "-c:v", DECODE_CODECS[codec], "-pix_fmt", "yuv420p",
                                       "-y", str(clip)], capture_output=True, text=True, timeout=30,
                                      **engine._process_options())
                if made.returncode == 0:
                    sums = []
                    for extra in ([], ["-hwaccel", "cuda"]):
                        run = proc_guard.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", *extra,
                                              "-i", str(clip), "-pix_fmt", "yuv420p", "-f", "framemd5", "-"],
                                             capture_output=True, text=True, timeout=30,
                                             **engine._process_options())
                        frames = [line for line in run.stdout.splitlines() if line and not line.startswith("#")]
                        sums.append(frames if run.returncode == 0 and "cuda" not in run.stderr.lower() else None)
                    ok = bool(sums[0]) and sums[0] == sums[1]
            except (OSError, subprocess.TimeoutExpired):
                ok = False
        _decoders[codec] = ok
    engine._check_cancel(cancel_event)
    return ok


def codec_of(encoder: str) -> str:
    """ "h264", "hevc" or "av1" for an ENCODER_ARGS name."""
    return encoder.split("_", 1)[0]


def fits(encoder: str, width, height) -> bool:
    """Whether ``encoder`` takes a picture of ``width`` x ``height`` (MIN_SIZE; an unknown size is allowed)."""
    low = MIN_SIZE.get(str(encoder))
    try:
        return low is None or (int(width) >= low[0] and int(height) >= low[1])
    except (TypeError, ValueError):
        return True


def _first_error(stderr: str) -> str:
    lines = [line.strip() for line in (stderr or "").splitlines() if line.strip()]
    return (lines[0][-300:] if lines else "encoder failed")


# A graphics driver too old for the encoder, in FFmpeg 9.0.2's own words (read from the ffmpeg.exe strings, 14 Nov
# 2026): (vendor, pattern; its group 1 is the lowest driver version when FFmpeg names it). Seen on the owner's RTX 2060
# with driver 526.47: "Driver does not support the required nvenc API version. Required: 13.1 Found: 12.0" and "The
# minimum required Nvidia driver for nvenc is 610.00 or newer". Intel Quick Sync has no such wording (only "Error
# creating a MFX session: -9", which has other causes too), so it keeps FFmpeg's own line.
DRIVER_TOO_OLD = (
    ("NVIDIA", re.compile(r"minimum required nvidia driver for nvenc is (\d+(?:\.\d+)?)", re.IGNORECASE)),
    ("NVIDIA", re.compile(r"driver does not support the required nvenc api version", re.IGNORECASE)),
    ("NVIDIA", re.compile(r"nvidia driver is too old", re.IGNORECASE)),
    ("AMD", re.compile(r"amd gpu drivers versions lower than (\d+(?:\.\d+)?)", re.IGNORECASE)),
)


def driver_advice(stderr: str) -> str:
    """The plain reason when an encoder test failed because the graphics driver is too old ("Update the NVIDIA
    driver to version 610 or newer to export with the graphics card"), else "". A version FFmpeg names anywhere in
    its message is used; "610.00" is said as "610"."""
    vendor, version = "", ""
    for name, pattern in DRIVER_TOO_OLD:
        match = pattern.search(stderr or "")
        if match:
            vendor = vendor or name
            if name == vendor and not version and match.groups():
                version = match.group(1)
    if not vendor:
        return ""
    if version.endswith(".00"):
        version = version[:-3]
    newer = f" to version {version} or newer" if version else ""
    return f"Update the {vendor} driver{newer} to export with the graphics card"


def _test(ffmpeg, encoder, cancel_event):
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "lavfi", "-i", TEST_SOURCE,
               "-frames:v", str(TEST_FRAMES), "-an", *ENCODER_ARGS[encoder], "-f", "null", "-"]
    started = time.monotonic()
    advice = ""
    try:
        process = proc_guard.run(command, capture_output=True, text=True, timeout=20, **engine._process_options())
        ok = process.returncode == 0
        detail = f"encoded {TEST_FRAMES} test frames" if ok else _first_error(process.stderr)
        advice = "" if ok else driver_advice(process.stderr)
    except (OSError, subprocess.TimeoutExpired) as error:
        ok, detail = False, str(error)
    engine._check_cancel(cancel_event)
    row = {"encoder": encoder, "codec": codec_of(encoder), "ok": ok, "detail": advice or detail,
           "elapsed_ms": round((time.monotonic() - started) * 1000)}
    if advice:  # The plain reason is the detail (Export Media shows it); FFmpeg's own line is kept beside it.
        row.update(driver_update=advice, error=detail)
    return row


def summarize(tested: list[dict], *, ffmpeg: str = "", elapsed_ms: int = 0) -> dict:
    """The probe's result from its test rows: ``encoder`` (the first working H.264 one, for previews), ``working``
    (codec -> the first working encoder or None), ``driver_update`` (the plain reason when an encoder failed only
    because the graphics driver is too old, else "") and a plain ``detail`` that ends with that reason."""
    working = {codec: next((row["encoder"] for row in tested if row.get("ok") and row.get("codec") == codec
                            and row.get("encoder") in ENCODER_ARGS), None) for codec in CODECS}
    h264 = working["h264"]
    passed = [LABELS[name] for name in working.values() if name]
    update = next((str(row["driver_update"]) for row in tested if not row.get("ok") and row.get("driver_update")), "")
    detail = ("Verified on this PC: " + ", ".join(passed) if passed else
              "No hardware encoder passed an operation test; software encoding is used.")
    if update:
        detail = detail.rstrip(".") + ". " + update
    return {"encoder": h264, "label": LABELS.get(h264, "Software (CPU)"), "working": working,
            "tested": [dict(row) for row in tested], "driver_update": update, "detail": detail,
            "elapsed_ms": elapsed_ms, "ffmpeg": ffmpeg, "pc": fingerprint(ffmpeg),
            "tested_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "version": RECORD_VERSION}


def probe(cancel_event=None, *, refresh=False, codecs=CODECS, record_path=None):
    """Operation-test the listed hardware encoders of ``codecs`` once per process (worker thread only).

    Encoders already tested in this process are not tested again (unless ``refresh``). ``record_path``: also save
    the result there (save_record)."""
    global _listed, _ffmpeg
    wanted = [name for name in ENCODER_ARGS if codec_of(name) in codecs]
    with _lock:
        if refresh:
            _rows.clear()
            _listed = None
        missing = [name for name in wanted if name not in _rows]
        listed = _listed
    started = time.monotonic()
    if missing:
        ffmpeg, _ = engine.discover_tools()
        if listed is None:
            try:
                listed = proc_guard.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True,
                                        timeout=15, **engine._process_options()).stdout
            except (OSError, subprocess.TimeoutExpired):
                listed = ""
        new_rows = {name: _test(ffmpeg, name, cancel_event) for name in missing if f" {name} " in listed}
        with _lock:
            _listed, _ffmpeg = listed, ffmpeg
            _rows.update(new_rows)
            # Not listed by this FFmpeg: remembered as untested so the listing is not read again.
            for name in missing:
                _rows.setdefault(name, {"encoder": name, "codec": codec_of(name), "ok": False, "listed": False,
                                        "detail": "not in this FFmpeg build", "elapsed_ms": 0})
    with _lock:
        tested = [_rows[name] for name in ENCODER_ARGS if name in _rows and _rows[name].get("listed", True)]
        ffmpeg = _ffmpeg
    result = summarize(tested, ffmpeg=ffmpeg, elapsed_ms=round((time.monotonic() - started) * 1000))
    if record_path is not None:
        save_record(record_path, result)
    return result


def cached_probe():
    """The probe's result from this process's tests so far, or None before any test."""
    with _lock:
        if not _rows:
            return None
        tested = [_rows[name] for name in ENCODER_ARGS if name in _rows and _rows[name].get("listed", True)]
        ffmpeg = _ffmpeg
    return summarize(tested, ffmpeg=ffmpeg)


def preview_encoder(mode, cancel_event=None, *, record_path=None):
    """Encoder name for preview playback encodes (H.264 only), or None for software.

    ``record_path`` (the window's first preview): once per process, the other PREVIEW_RECORD_CODECS (H.265) are
    tested AFTER this answer, on a background thread so the preview does not wait (about 1.8 s with NVENC and Quick
    Sync), and the result is saved there as this PC's record (save_record)."""
    if mode == "off":
        return None
    test = probe  # Looked up now: a test that replaces probe keeps it for the later H.265 test too.
    encoder = test(cancel_event, codecs=("h264",))["encoder"]
    if record_path is not None:
        _test_the_rest_later(test, Path(record_path))
    return encoder


def _test_the_rest_later(test, record_path: Path) -> None:
    global _later
    with _lock:
        if _later is not None:
            return
        _later = threading.Thread(target=_test_the_rest, args=(test, record_path), name="cutroom-encoder-test",
                                  daemon=True)
        later = _later
    later.start()


def _test_the_rest(test, record_path: Path) -> None:
    """The first preview's H.265 test; the record is written only into a data folder that still exists (a closed
    test window's temporary folder is not made again)."""
    try:
        result = test(None, codecs=PREVIEW_RECORD_CODECS)
        if isinstance(result, dict) and isinstance(result.get("tested"), list) and record_path.parent.is_dir():
            save_record(record_path, result)
    except Exception:  # noqa: BLE001 - a broken driver or a full disk never stops previews; the next session tries.
        import logging
        logging.getLogger("cutroom").exception("The first preview's encoder test could not be saved")


def wait_for_later_test(timeout: float = 30.0) -> bool:
    """Wait for the first preview's background H.265 test (tests and the Self-Test); True when none is running."""
    with _lock:
        later = _later
    if later is not None:
        later.join(timeout)
        return not later.is_alive()
    return True


def confirmed_encoder(record, codec: str) -> str | None:
    """The hardware encoder for ``codec`` that the per-PC test CONFIRMED in ``record`` (a probe result or a loaded
    record), or None. Only a test row that passed counts; a "working" entry without its row does not."""
    if not isinstance(record, dict):
        return None
    for row in record.get("tested") or ():
        if (isinstance(row, dict) and row.get("ok") is True and row.get("codec") == codec
                and row.get("encoder") in ENCODER_ARGS and codec_of(row["encoder"]) == codec):
            return row["encoder"]
    return None


def graphics_drivers(registry=None) -> list[str]:
    """The display adapters' installed drivers on Windows, as sorted "name: DriverVersion" lines (from the registry's
    display class, DISPLAY_CLASS_KEY; adapters without a driver are left out), [] when none can be read.
    ``registry``: the winreg module (tests pass a stand-in)."""
    if registry is None:
        try:
            import winreg as registry
        except ImportError:
            return []
    found = []
    try:
        root = registry.OpenKey(registry.HKEY_LOCAL_MACHINE, DISPLAY_CLASS_KEY)
    except OSError:
        return []
    with root:
        index = 0
        while True:
            try:
                name = registry.EnumKey(root, index)
            except OSError:
                break
            index += 1
            if not (len(name) == 4 and name.isdigit()):
                continue  # "Configuration", "Properties" (closed to users): not adapters.
            try:
                with registry.OpenKey(root, name) as adapter:
                    version = str(registry.QueryValueEx(adapter, "DriverVersion")[0])
                    try:
                        description = str(registry.QueryValueEx(adapter, "DriverDesc")[0])
                    except OSError:
                        description = name
            except OSError:
                continue
            found.append(f"{description}: {version}")
    return sorted(found)


def fingerprint(ffmpeg: str = "") -> dict:
    """What a saved record is valid for: this computer, this FFmpeg file (its path, size and date) and, on Windows,
    the graphics drivers' versions (a driver update can make an encoder work or stop working)."""
    stamp = {"computer": platform.node(), "ffmpeg": str(ffmpeg or "")}
    try:
        info = os.stat(ffmpeg) if ffmpeg else None
    except OSError:
        info = None
    stamp["ffmpeg_size"] = info.st_size if info else 0
    stamp["ffmpeg_mtime"] = int(info.st_mtime) if info else 0
    if sys.platform == "win32":
        stamp["graphics_drivers"] = graphics_drivers()
    return stamp


def save_record(path, result: dict) -> None:
    """Write a probe result as this PC's encoder record (a temporary file, then a rename)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(result, indent=1), encoding="utf-8")
    os.replace(temporary, path)


def load_record(path, *, now: datetime | None = None) -> dict | None:
    """This PC's saved encoder record, or None when it is missing, damaged, older than RECORD_MAX_AGE_DAYS, made on
    another computer, with another FFmpeg file or another graphics driver, or when one of its rows told the owner to
    update a driver (that advice is out of date once he does it; then the test must run again)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != RECORD_VERSION or not isinstance(data.get("tested"), list):
        return None
    if any(isinstance(row, dict) and row.get("driver_update") for row in data["tested"]) or data.get("driver_update"):
        return None
    if data.get("pc") != fingerprint(data.get("ffmpeg", "")):
        return None
    try:
        tested_at = datetime.fromisoformat(str(data.get("tested_at")))
    except ValueError:
        return None
    if tested_at.tzinfo is None:
        return None
    if (now or datetime.now(timezone.utc)) - tested_at > timedelta(days=RECORD_MAX_AGE_DAYS):
        return None
    return data


# FFmpeg stopped while it built the picture recipe (the filter graph), before any encoder ran: the processor would
# fail the same way (main_window.filter_graph_failed uses the same signs).
FILTER_GRAPH_SIGNS = ("Error initializing filters", "Error initializing complex filters",
                      "Error reinitializing filters", "[AVFilterGraph @")


def graph_failed(error, encoder) -> bool:
    """Whether a failed render stopped at the filter graph and not at ``encoder`` (FFmpeg's log in the error)."""
    text = str(error)
    return not (encoder and encoder in text) and any(sign in text for sign in FILTER_GRAPH_SIGNS)


def unattended_encoder(project, cancel_event=None, *, height=None) -> str | None:
    """The H.264 hardware encoder this PC's operation test passed (probe, once per process) when the picture fits
    it (fits), else None (software). A broken driver probe never stops a render: None."""
    try:
        encoder = probe(cancel_event, codecs=("h264",))["encoder"]
    except engine.MediaError:
        raise
    except Exception:  # noqa: BLE001 - a broken probe means software, never a failed render
        return None
    if encoder and not fits(encoder, *engine._dimensions(project, height)):
        return None
    return encoder or None


def render_unattended(project, output_path, **options):
    """media_engine.render_project for the renders Cutroom makes on its own - the overnight / proof edit's final
    export, the review loop's previews, the story's footage - as Export Media renders (owner, 4 Dec 2026: they
    were encoded by x264 on 2 threads below normal priority, IMG_0012 of proof run 4): the encoder this PC's test
    passed (unattended_encoder), normal priority (foreground) and, when the hardware encoder fails on the real
    render, the same render once more in software. A failure in the filter graph is raised at once (software
    would fail the same way). An explicit ``video_encoder`` is used as given."""
    options.setdefault("foreground", True)
    if "video_encoder" in options or not options.get("picture", True):
        return engine.render_project(project, output_path, **options)
    encoder = unattended_encoder(project, options.get("cancel_event"), height=options.get("height"))
    if not encoder:
        return engine.render_project(project, output_path, video_encoder=None, **options)
    try:
        return engine.render_project(project, output_path, video_encoder=encoder, **options)
    except engine.RenderCancelled:
        raise
    except engine.MediaError as error:
        if graph_failed(error, encoder):
            raise
        import logging
        logging.getLogger("cutroom").warning("The hardware encoder %s failed; rendering in software: %s",
                                             encoder, str(error)[-300:])
        return engine.render_project(project, output_path, video_encoder=None,
                                     **{**options, "overwrite": True})


def reset_for_tests():
    global _listed, _ffmpeg, _later
    wait_for_later_test()
    with _lock:
        _rows.clear()
        _listed = None
        _ffmpeg = ""
        _later = None
    with _decode_lock:
        _decoders.clear()
