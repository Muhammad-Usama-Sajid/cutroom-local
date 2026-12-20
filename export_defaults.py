"""Export Media's starting values (the owner's decision X9, 12 November 2026).

- File name "Project Name - YYYY-MM-DD.mp4", saved beside the project file; an unsaved project goes to
  Documents\\Cutroom Exports as "Untitled - YYYY-MM-DD.mp4" (the folder is made when the export is accepted).
- Size: 1080p, or 2K (1440p) when the largest picture on the timeline is at least that big. "1080p" means the SHORT
  side is 1080 (1920 x 1080, 1080 x 1920 for 9:16, 1080 x 1080 square); 2K means the short side is 1440. A
  recording smaller than 1080p is enlarged to 1080p, keeping its shape (decision 56, 14 November 2026; before it,
  P13 kept it at its own size). A size the owner chose by hand in Export Media stays.
- Frame rate: the sequence's rate. It already comes from the first video; only a sequence still at the starting
  30 fps whose main video has another rate exports at the video's rate (no 25-to-30 or 30-to-60 conversion).
- Every value stays editable in the dialog; nothing here changes the project.
- Complete Edit's Direct Final Export (decision P12) uses the same values without the dialog (direct_settings).
- A 1440p YouTube upload only from footage that is 1440p or larger (upload_1440_allowed; decision 52, R18).
- WhatsApp groups (decision 52, R17): whatsapp_plan / whatsapp_renders - H.264 720p, every file under WhatsApp's
  video size limit (its Help Center, read 14 November 2026: see WHATSAPP), a long talk split into parts.
"""

from __future__ import annotations

from datetime import date
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import re

from frame_rate import frame_rate

# Plan v2 section 6.3 row 6: the loudness target Export Media starts with, and each platform's (the publishing
# extension's platform ids, "shorts" and "podcast" too). Direct Final Export takes the video's platform's target
# (video_platforms: what the Publish panel kept for this video); a video without a platform exports as mixed and
# the export audit's safety net still checks -14 LUFS.
DEFAULT_LOUDNESS_TARGET = -14.0
PLATFORM_LOUDNESS = {"youtube": -14.0, "tiktok": -14.0, "instagram": -14.0, "facebook": -14.0, "shorts": -14.0,
                     "podcast": -16.0}
PUBLISHING_SETTINGS = Path("extensions-data") / "publishing" / "settings.json"  # Under the data folder.

FULL_HD = 1080  # The short side of "1080p".
TWO_K = 1440    # The short side of "2K".
STARTING_RATE = 30  # Project.new()'s rate before any video gave the sequence its own.
EXPORTS_FOLDER_NAME = "Cutroom Exports"
UNTITLED = "Untitled"
PROJECT_SUFFIXES = (".cutroom.json", ".json")
# The same nearest-rate rule as MainWindow.COMMON_RATES (a video's measured average rate -> an exact rate).
COMMON_RATES = ((23.976, "24000/1001"), (24.0, 24), (25.0, 25), (29.97, "30000/1001"), (30.0, 30), (48.0, 48),
                (50.0, 50), (59.94, "60000/1001"), (60.0, 60), (100.0, 100), (119.88, "120000/1001"), (120.0, 120))

_INVALID_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_NUMBERED = re.compile(r"^(?P<stem>.*) \((?P<number>[0-9]+)\)$")


def documents_folder() -> Path:
    """The user's Documents folder (Windows may move it, e.g. into OneDrive). Tests patch this function."""
    try:
        from PySide6.QtCore import QStandardPaths
        location = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
    except ImportError:
        location = ""
    return Path(location) if location else Path.home() / "Documents"


def exports_folder() -> Path:
    """Where an unsaved project's export goes: Documents\\Cutroom Exports."""
    return documents_folder() / EXPORTS_FOLDER_NAME


def safe_name(text: str) -> str:
    """``text`` usable as a Windows file name ("" when nothing usable is left)."""
    return _INVALID_NAME.sub("_", str(text or "")).strip(" .")


def project_title(project, project_path: Path | None) -> str:
    """The "Project Name" of the export: the project's name; a saved project still called "Untitled" takes its
    file's name; an unsaved, unnamed project is "Untitled"."""
    name = safe_name(project.name)
    if name and name != UNTITLED:
        return name
    if project_path is not None:
        stem = Path(project_path).name
        for suffix in PROJECT_SUFFIXES:
            if stem.lower().endswith(suffix):
                stem = stem[:-len(suffix)]
                break
        stem = safe_name(stem)
        if stem:
            return stem
    return UNTITLED


def default_file_name(project, project_path: Path | None, *, today: date | None = None, suffix: str = ".mp4") -> str:
    """ "Project Name - YYYY-MM-DD.mp4"."""
    return f"{project_title(project, project_path)} - {(today or date.today()).isoformat()}{suffix}"


def default_folder(project_path: Path | None) -> Path:
    """The project's folder; Documents\\Cutroom Exports for an unsaved project."""
    return Path(project_path).parent if project_path is not None else exports_folder()


def default_output_path(project, project_path: Path | None, *, today: date | None = None) -> Path:
    return default_folder(project_path) / default_file_name(project, project_path, today=today)


def _picture_clips(project):
    """(clip, source) for each clip on a video track whose source has a picture of known size."""
    video_tracks = {track.id for track in project.tracks if track.kind == "Video"}
    for clip in project.clips:
        if clip.track_id not in video_tracks or getattr(clip, "is_group", False):
            continue
        try:
            source = project.source(clip.source_id)
        except ValueError:
            continue
        if source.media_type in ("Video", "Image") and source.has_video and source.width > 0 and source.height > 0:
            yield clip, source


def largest_picture_short_side(project) -> int:
    """The short side of the largest picture source on the timeline (0 when none: graphics or sound only)."""
    return max((min(source.width, source.height) for _clip, source in _picture_clips(project)), default=0)


def _even(value: float) -> int:
    return max(16, int(round(value / 2)) * 2)


def default_size(project) -> tuple[int, int]:
    """The export's width and height: the sequence's shape at 1080p, or 2K when the footage is that big."""
    width, height = int(project.width), int(project.height)
    short = min(width, height)
    if short <= 0:
        return width, height
    footage = largest_picture_short_side(project)
    target = TWO_K if footage >= TWO_K else FULL_HD
    # A recording smaller than 1080p is enlarged to 1080p, keeping its shape (the owner's decision 56, 14 November
    # 2026; it was kept at its own size before, P13). A size chosen by hand in Export Media is kept (its "initial").
    if width <= height:
        return _even(target), _even(height * target / width)
    return _even(width * target / height), _even(target)


def exact_rate(measured: float):
    """A video's measured rate as the exact rate the sequence would take (24000/1001, 25, 30, ...)."""
    nearest = min(COMMON_RATES, key=lambda pair: abs(pair[0] - measured))
    if abs(nearest[0] - measured) < 0.05:
        return nearest[1]
    return max(1, min(120, round(measured)))


def dominant_video_rate(project):
    """The exact rate of the video source that fills most of the timeline's picture (None without one)."""
    lengths: dict[str, int] = {}
    rates: dict[str, float] = {}
    for clip, source in _picture_clips(project):
        if source.media_type == "Video" and source.fps and source.fps > 0:
            lengths[source.id] = lengths.get(source.id, 0) + int(clip.duration_ms)
            rates[source.id] = float(source.fps)
    if not lengths:
        return None
    main = max(lengths, key=lambda source_id: lengths[source_id])
    return exact_rate(rates[main])


def default_fps(project):
    """The export's frame rate: the sequence's own, unless the sequence still has the starting 30 fps and the main
    video has another rate (then the video's rate: the source frame rate, X9)."""
    try:
        sequence = frame_rate(project.fps)
    except ValueError:
        return project.fps
    if sequence != STARTING_RATE:
        return project.fps
    source = dominant_video_rate(project)
    if source is None:
        return project.fps
    try:
        return source if Fraction(frame_rate(source)) != sequence else project.fps
    except ValueError:
        return project.fps


def describe_defaults(project) -> str:
    """One plain sentence on how the starting size and frame rate were chosen (shown in Export Media)."""
    width, height = default_size(project)
    short = min(width, height)
    footage = largest_picture_short_side(project)
    if short == FULL_HD and 0 < footage < FULL_HD:
        size = f"{width} x {height} (the footage is smaller than 1080p, so it is enlarged to 1080p)"
    elif short == TWO_K:
        size = f"{width} x {height} (2K, because the footage is at least 1440 pixels on its short side)"
    elif short == FULL_HD:
        size = f"{width} x {height} (1080p; 2K is chosen when the footage is at least 1440 pixels)"
    else:
        size = f"{width} x {height}"
    rate = default_fps(project)
    if rate != project.fps:
        fps = f"{rate} fps, the main video's own rate"
    else:
        fps = f"{rate} fps, the sequence's rate"
    return f"Starting values: {size}; {fps}. You can change any setting."


def platform_loudness(platforms) -> float | None:
    """The loudness target (LUFS) of the first of these platforms that has one; None when the video has none."""
    for ident in platforms or ():
        value = PLATFORM_LOUDNESS.get(str(ident).strip().lower())
        if value is not None:
            return value
    return None


def video_platforms(data_dir, project_id: str) -> list[str]:
    """The platforms the Publish panel kept for this video (the publishing extension's "intents", per project id,
    in its settings file under the data folder); [] without any, or without the extension."""
    try:
        data = json.loads((Path(data_dir) / PUBLISHING_SETTINGS).read_text(encoding="utf-8"))
        chosen = data.get("intents", {}).get(str(project_id or ""), {}).get("platforms", [])
    except (OSError, ValueError, AttributeError):
        return []
    return [str(item) for item in chosen] if isinstance(chosen, list) else []


def direct_settings(project, project_path: Path | None, *, today: date | None = None, platforms=(),
                    hardware_record=None) -> dict:
    """Direct Final Export's settings (the owner's decision P12): the starting values Export Media offers, as the
    dict ExportDialog.settings() gives - H.264, quality High, the default size and frame rate, the whole timeline, no
    watermark, Fast rendering, and the loudness target of the video's platform (``platforms``: the Publish panel's
    choice for this video; none: no target, the audit's safety net checks -14 LUFS). It never writes over a file: a
    taken name becomes "Name (2).mp4". An unsaved project's folder (Documents\\Cutroom Exports) is made here, as the
    dialog makes it when Export is clicked. ``hardware_record`` (this PC's encoder test): the graphics card encodes
    when Export Media would start with it (default_fast_export: NVENC that passed the test), else software."""
    path = default_output_path(project, project_path, today=today)
    if project_path is None:
        path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        taken = [Path(source.path) for source in project.sources if getattr(source, "path", "")]
        if project_path is not None:
            taken.append(Path(project_path))
        path = keep_both_path(path, taken)
    width, height = default_size(project)
    fast = default_fast_export(hardware_record, "h264")
    return {"path": str(path), "quality": "High", "width": width, "height": height, "fps": default_fps(project),
            "overwrite": False, "filename": path.name, "folder": str(path.parent), "range": "all", "codec": "h264",
            "reference": False, "watermark": False, "loudness_target": platform_loudness(platforms),
            "fast_export": fast, "video_encoder": HARDWARE_BY_DEFAULT["h264"] if fast else None}


# ---- Upload master (Phase E wave 1, combined report rank 20; report 05 section 2.2) --------------------------------
# YouTube's recommended upload encoding settings, ONE dated table. Report 05 read the page on 13 Nov 2026 and states:
# MP4 with the moov atom at the front, no edit lists; H.264 High profile, progressive, CABAC, 2 B-frames, closed GOP at
# half the frame rate, variable bitrate; AAC-LC 48 kHz, stereo 384 kbps; BT.709; SDR 1080p30 8 Mbps, 1080p60 12 Mbps,
# 4K30 35-45 Mbps. The other rows (marked checked=False) are the same page's table as known before that date and were
# NOT re-read on 13 Nov 2026: check them on the page before relying on them. The 1440p option for 1080p footage is a
# creators' practice the report could not verify (owner question 7: offered as a choice, 1080p stays the default).
YOUTUBE_UPLOAD = {
    "source": "https://support.google.com/youtube/answer/1722171",
    "read": "2026-11-13",
    "container": "mp4", "faststart": True,
    "video": {"codec": "libx264", "profile": "high", "b_frames": 2, "closed_gop": True, "gop": "half the frame rate",
              "rate_control": "vbr", "pix_fmt": "yuv420p", "colour": "bt709"},
    "audio": {"codec": "aac", "profile": "aac_low", "sample_rate": 48000, "channels": 2, "bitrate": "384k"},
    # (short side, Mbps at 24-30 fps, Mbps at 48-60 fps, checked on 13 Nov 2026 by report 05)
    "sdr_bitrates_mbps": ((2160, 45.0, 68.0, True), (1440, 16.0, 24.0, False), (1080, 8.0, 12.0, True),
                          (720, 5.0, 7.5, False), (480, 2.5, 4.0, False), (360, 1.0, 1.5, False)),
}
# For 2160p at 48-60 fps only the 30 fps row was checked (35-45 Mbps; the upper value is used for a master).
UPLOAD_MASTER_TRUE_PEAK_DB = -1.5  # Report 05 section 3: Spotify's lossy-codec advice, for AAC uploads (a proposal).
UPLOAD_MASTER_LOUDNESS = -14.0
UPLOAD_MASTER_X264_PRESET = "fast"  # Bitrate mode: the preset sets quality per bit; "fast" keeps 4-core laptops usable.
UPLOAD_MASTER_SIZES = {"landscape": (1920, 1080), "landscape_1440": (2560, 1440), "vertical": (1080, 1920)}


def _rate_value(fps) -> Fraction:
    try:
        return Fraction(frame_rate(fps))
    except (ValueError, TypeError, ZeroDivisionError):
        return Fraction(30)


def upload_bitrate_mbps(width: int, height: int, fps) -> float:
    """YouTube's recommended SDR bitrate for this size and frame rate: the row of the nearest short side at or above
    the picture's (the largest row for anything bigger), the high-frame-rate column above 30 fps."""
    short = min(int(width), int(height))
    rows = sorted(YOUTUBE_UPLOAD["sdr_bitrates_mbps"], key=lambda row: row[0])
    row = next((item for item in rows if short <= item[0]), rows[-1])
    return row[2] if _rate_value(fps) > 31 else row[1]


def upload_gop(fps) -> int:
    """The closed GOP length: half the frame rate (15 frames at 30 fps, 30 at 60), at least 1."""
    return max(1, int(round(float(_rate_value(fps)) / 2)))


def upload_master_args(width: int, height: int, fps) -> dict:
    """The Upload master's FFmpeg arguments for a software H.264 export, following YOUTUBE_UPLOAD:
    {"video_args", "audio_args", "bitrate_mbps", "gop", "true_peak_db", "loudness_target", "source", "read"}.
    media_engine adds the BT.709 tags, 48 kHz stereo and +faststart to every MP4 already."""
    mbps = upload_bitrate_mbps(width, height, fps)
    kbps = int(round(mbps * 1000))
    gop = upload_gop(fps)
    video = YOUTUBE_UPLOAD["video"]
    audio = YOUTUBE_UPLOAD["audio"]
    video_args = ["-c:v", video["codec"], "-preset", UPLOAD_MASTER_X264_PRESET, "-profile:v", video["profile"],
                  "-b:v", f"{kbps}k", "-maxrate", f"{int(kbps * 1.5)}k", "-bufsize", f"{kbps * 2}k",
                  "-bf", str(video["b_frames"]), "-g", str(gop), "-keyint_min", str(gop), "-flags", "+cgop",
                  "-coder", "cabac", "-threads", "2", "-pix_fmt", video["pix_fmt"]]
    audio_args = ["-c:a", audio["codec"], "-profile:a", audio["profile"], "-b:a", audio["bitrate"]]
    return {"video_args": video_args, "audio_args": audio_args, "bitrate_mbps": mbps, "gop": gop,
            "true_peak_db": UPLOAD_MASTER_TRUE_PEAK_DB, "loudness_target": UPLOAD_MASTER_LOUDNESS,
            "source": YOUTUBE_UPLOAD["source"], "read": YOUTUBE_UPLOAD["read"]}


def upload_1440_allowed(project) -> bool:
    """Whether a 1440p upload may be made: only when the footage on the timeline is 1440p or larger (its short
    side at least 1440 pixels; the owner's decision 52, R18, 14 November 2026). 1080p footage is never enlarged to
    1440p for YouTube."""
    return largest_picture_short_side(project) >= TWO_K


def upload_master_size(project, *, prefer_1440: bool = False) -> tuple[int, int]:
    """The Upload master's size for the sequence's shape: 1080 x 1920 for vertical (Shorts), 1920 x 1080 for
    landscape, or 2560 x 1440 when asked AND the footage is 1440p or larger (upload_1440_allowed, R18; 1080p is the
    default)."""
    if int(project.height) > int(project.width):
        return UPLOAD_MASTER_SIZES["vertical"]
    return UPLOAD_MASTER_SIZES["landscape_1440" if prefer_1440 and upload_1440_allowed(project) else "landscape"]


# ---- WhatsApp groups (the owner's decision 52, R17, 14 November 2026) ----------------------------------------------
# WhatsApp's own limits, read on its Help Center on 14 November 2026 - "How to send media, contacts, or location",
# https://faq.whatsapp.com/453914586839706 : "For users with a faster internet connection, the default video size
# limit is 100MB and 720p resolution. For users with a slower internet connection, the default video size limit is
# 64MB and 480p resolution." and "For documents, the maximum file size allowed is 2 GB." (Older copies of the page
# said 16 MB for all media; that limit is gone.) A video over the limit is refused or re-encoded by WhatsApp, so the
# preset keeps EVERY file under the smaller limit (64 MB) with room to spare: H.264 at 720p (WhatsApp shows at most
# 720p), AAC, a bitrate worked out from the length; a long talk that would look broken at that size is split into
# parts ("Name - part 1 of 3.mp4"), never inside protected recitation. A file sent as a Document keeps its quality
# up to 2 GB (the hint says so).
WHATSAPP = {"source": "https://faq.whatsapp.com/453914586839706", "read": "2026-11-14",
            "video_limits": ({"mb": 100, "height": 720, "connection": "faster"},
                             {"mb": 64, "height": 480, "connection": "slower"}),
            "document_limit_gb": 2}
WHATSAPP_FILE_MB = 60          # Each file aims at this (MB of 1 000 000 bytes): under 64 MB with room for the container.
WHATSAPP_SHORT_SIDE = 720      # The picture's short side (1280 x 720, 720 x 1280 upright); smaller videos stay as they are.
WHATSAPP_AUDIO_KBPS = 96
WHATSAPP_MAX_VIDEO_KBPS = 2000  # Plenty for 720p; a short clip is not made bigger than it needs.
WHATSAPP_MIN_VIDEO_KBPS = 350   # Below this 720p breaks into blocks: the video is split into parts instead.
# Of the size budget for the picture and sound (the MP4 container and x264's rate swings): measured 14 Nov 2026,
# a 6 s and a 20 s clip of moving grain came out at 98 % and 96 % of a 0.94 budget, so 0.90 leaves room.
WHATSAPP_SAFETY = 0.90
WHATSAPP_X264_PRESET = "medium"


def whatsapp_size(project) -> tuple[int, int]:
    """The WhatsApp export's size: the sequence's shape with a short side of 720 (never enlarged)."""
    width, height = int(project.width), int(project.height)
    short = min(width, height)
    if short <= WHATSAPP_SHORT_SIDE:
        return _even(width), _even(height)
    if width <= height:
        return _even(WHATSAPP_SHORT_SIDE), _even(height * WHATSAPP_SHORT_SIDE / width)
    return _even(width * WHATSAPP_SHORT_SIDE / height), _even(WHATSAPP_SHORT_SIDE)


def _video_kbps(length_ms: int, file_mb: float) -> int:
    """The picture's bitrate that keeps a file of ``length_ms`` under ``file_mb`` (at most the 720p ceiling)."""
    seconds = max(0.001, length_ms / 1000)
    total = file_mb * 8000 * WHATSAPP_SAFETY / seconds  # kbit/s for picture and sound together.
    return int(max(50, min(WHATSAPP_MAX_VIDEO_KBPS, total - WHATSAPP_AUDIO_KBPS)))


def whatsapp_plan(start_ms: int, end_ms: int, *, avoid=(), file_mb: float = WHATSAPP_FILE_MB) -> dict:
    """The files of a WhatsApp export of the timeline from ``start_ms`` to ``end_ms``: {"parts": [{"start_ms",
    "end_ms", "video_kbps"}], "audio_kbps", "file_mb", "split", "source", "read"}. One file when its bitrate stays at
    or above WHATSAPP_MIN_VIDEO_KBPS; else the fewest equal parts that do, each with its own bitrate. A part never
    ends inside a stretch of ``avoid`` ([start, end] timeline ms: protected recitation, broll.protected_spans): the
    cut moves to the stretch's start (or its end when the start is too near the part's own start)."""
    start_ms, end_ms = int(start_ms), int(end_ms)
    if end_ms <= start_ms:
        raise ValueError("There is nothing to export for WhatsApp: the range is empty.")
    length = end_ms - start_ms
    per_part_ms = file_mb * 8000 * WHATSAPP_SAFETY / (WHATSAPP_MIN_VIDEO_KBPS + WHATSAPP_AUDIO_KBPS) * 1000
    count = max(1, math.ceil(length / per_part_ms))
    cuts = []
    for index in range(1, count):
        cut = start_ms + round(length * index / count)
        for low, high in sorted((int(a), int(b)) for a, b in avoid or ()):
            if low < cut < high:
                floor = cuts[-1] if cuts else start_ms
                cut = low if low - floor >= 1000 else high
                break
        if (cuts[-1] if cuts else start_ms) < cut < end_ms:
            cuts.append(cut)
    edges = [start_ms, *cuts, end_ms]
    parts = [{"start_ms": low, "end_ms": high, "video_kbps": _video_kbps(high - low, file_mb)}
             for low, high in zip(edges, edges[1:])]
    return {"parts": parts, "audio_kbps": WHATSAPP_AUDIO_KBPS, "file_mb": file_mb, "split": len(parts) > 1,
            "source": WHATSAPP["source"], "read": WHATSAPP["read"]}


def whatsapp_args(video_kbps: int, fps) -> dict:
    """The FFmpeg arguments of one WhatsApp file (software H.264 High, a two-second keyframe distance, AAC):
    {"video_args", "audio_args"}. media_engine adds the frame rate, Rec.709 tags, 48 kHz stereo and +faststart."""
    rate = int(video_kbps)
    gop = max(1, int(round(float(_rate_value(fps)) * 2)))
    video = ["-c:v", "libx264", "-preset", WHATSAPP_X264_PRESET, "-profile:v", "high", "-b:v", f"{rate}k",
             "-maxrate", f"{int(rate * 1.25)}k", "-bufsize", f"{rate * 2}k", "-g", str(gop), "-threads", "2",
             "-pix_fmt", "yuv420p"]
    return {"video_args": video, "audio_args": ["-c:a", "aac", "-b:a", f"{WHATSAPP_AUDIO_KBPS}k"]}


def whatsapp_part_path(destination, number: int, count: int) -> Path:
    """The file of part ``number`` of ``count``: the destination itself for one file, else "Name - part 1 of
    3.mp4" beside it."""
    destination = Path(destination)
    if count <= 1:
        return destination
    return destination.with_name(f"{destination.stem} - part {number} of {count}{destination.suffix}")


def whatsapp_renders(project, settings: dict, destination) -> list[dict]:
    """Every file a WhatsApp export writes, for main_window.export_work: [{"path", "start_ms", "end_ms",
    "video_kbps", "video_args", "audio_args"}] in timeline ms - the Export dialog's range (the whole timeline or
    Timeline In to Out), split by whatsapp_plan, never inside protected recitation. A part's file that already
    exists is not replaced: it gets the next free "(2)" name (only the one-file export's own path was approved)."""
    if settings.get("range") == "in-out":
        start = int(project.timeline_in_ms or 0)
        end = int(project.timeline_out_ms if project.timeline_out_ms is not None else project.duration_ms)
    else:
        start, end = 0, int(project.duration_ms)
    import broll
    plan = whatsapp_plan(start, end, avoid=broll.protected_spans(project))
    count = len(plan["parts"])
    renders = []
    for number, part in enumerate(plan["parts"], 1):
        path = whatsapp_part_path(destination, number, count)
        if count > 1 and path.exists():
            path = keep_both_path(path)
        renders.append({"path": str(path), **part, **whatsapp_args(part["video_kbps"], project.fps)})
    return renders


def describe_whatsapp(project, settings: dict | None = None) -> str:
    """One plain sentence on what the WhatsApp export writes (shown in Export Media)."""
    settings = settings or {}
    if settings.get("range") == "in-out":
        start = int(project.timeline_in_ms or 0)
        end = int(project.timeline_out_ms if project.timeline_out_ms is not None else project.duration_ms)
    else:
        start, end = 0, int(project.duration_ms)
    width, height = whatsapp_size(project)
    try:
        plan = whatsapp_plan(start, end)
    except ValueError as error:
        return str(error)
    parts = plan["parts"]
    files = (f"one file under {WHATSAPP_FILE_MB} MB" if len(parts) == 1 else
             f"{len(parts)} files of about {round((end - start) / len(parts) / 60000)} minutes, each under "
             f"{WHATSAPP_FILE_MB} MB (\"part 1 of {len(parts)}\" ...; never cut inside recitation)")
    return (f"WhatsApp: H.264 {width} x {height}, {min(p['video_kbps'] for p in parts)} kbit/s picture, AAC "
            f"{WHATSAPP_AUDIO_KBPS} kbit/s - {files}. WhatsApp takes videos up to 64 MB on a slow connection and 100 "
            f"MB on a fast one (its Help Center, read {WHATSAPP['read']}). For full quality send the file as a "
            f"Document (up to 2 GB).")


def describe_upload_master(width: int, height: int, fps) -> str:
    """One plain sentence on what the Upload master writes (shown in Export Media)."""
    args = upload_master_args(width, height, fps)
    return (f"Upload master: H.264 High, {args['bitrate_mbps']:g} Mbit/s, closed GOP of {args['gop']} frames, "
            f"2 B-frames, AAC 384 kbit/s 48 kHz stereo, Rec.709, fast start, {UPLOAD_MASTER_LOUDNESS:g} LUFS with "
            f"peaks at most {UPLOAD_MASTER_TRUE_PEAK_DB:g} dBTP. This follows YouTube's upload page "
            f"(read {YOUTUBE_UPLOAD['read']}). It uses the software encoder.")


# ---- Fast export (hardware) (Phase E wave 1, combined report rank 7; report 05 section 2.1) -----------------------
FAST_EXPORT_CODECS = ("h264", "hevc")  # AV1 is not an export format in Cutroom yet (report 05: archive only, later).
FAST_EXPORT_QUALITY_NOTE = ("about 1 VMAF point below the software encoder at the same size (measured on an Intel "
                            "UHD 620, 13 Nov 2026)")
# Hardware encoders Export Media starts with (Fast export ticked) when this PC's test confirmed them: only one measured
# to give a picture at least as good as the software default. Helper GPUFX, 15 Nov 2026, the owner's RTX 2060 (driver
# 621.24), a 10 s 1080p clip: hardware.ENCODER_ARGS["h264_nvenc"] (p4, vbr, cq 21) VMAF 99.67 in 2.4 MB against
# x264 veryfast crf 18 (the High preset) VMAF 97.56 in 1.7 MB; at the same size (cq 26) VMAF 98.14. Quick Sync stays
# off by default (about 1 VMAF point below x264 at the same size). The Upload master, WhatsApp, ProRes and sound-only
# exports never use the graphics card (main_window.export_work); the owner can untick it for any export.
HARDWARE_BY_DEFAULT = {"h264": "h264_nvenc"}
QUALITY_NOTES = {"h264_nvenc": "a better picture than the software encoder in a bigger file (VMAF 99.7 against 97.6, "
                               "about 40 % bigger; measured on an RTX 2060, 15 Nov 2026)"}


def default_fast_export(record, codec: str = "h264") -> bool:
    """Whether Export Media starts with Fast export ticked for ``codec``: this PC's test ``record`` confirmed the
    encoder HARDWARE_BY_DEFAULT names for it (h264_nvenc). False without a record or for any other encoder."""
    wanted = HARDWARE_BY_DEFAULT.get(codec)
    return wanted is not None and _passed(record, codec, wanted)


def _passed(record, codec: str, encoder: str) -> bool:
    """Whether ``encoder``'s own test row in ``record`` passed (hardware.confirmed_encoder on that row alone)."""
    import hardware
    if not isinstance(record, dict):
        return False
    rows = [row for row in record.get("tested") or () if isinstance(row, dict) and row.get("encoder") == encoder]
    return hardware.confirmed_encoder({"tested": rows}, codec) == encoder


def starting_encoder(record) -> dict | None:
    """Export Media's starting encoder values ({"fast_export": True}) when default_fast_export says so for H.264
    (the starting format), else None. MainWindow passes it as the dialog's initial values when nothing is
    remembered for this project."""
    return {"fast_export": True} if default_fast_export(record, "h264") else None


def fast_export_choice(record, codec: str) -> dict:
    """Whether Export Media may offer "Fast export (hardware)" for ``codec``, from the per-PC encoder test
    ``record`` (hardware.probe's result or hardware.load_record's; None: not tested yet).

    {"available": bool, "encoder": name or None, "label": str, "note": str, "default": bool}. Only an encoder whose
    own test row passed on this PC is ever returned; anything else falls back to software with a plain note.
    "default": Export Media starts with it ticked (default_fast_export)."""
    import hardware
    name = hardware.CODEC_LABELS.get(codec, str(codec))
    if codec not in FAST_EXPORT_CODECS:
        return {"available": False, "encoder": None, "label": "", "default": False,
                "note": "Fast export is not offered for this format; it uses the software encoder."}
    if not isinstance(record, dict):
        return {"available": False, "encoder": None, "label": "", "default": False,
                "note": "Not tested on this PC yet. The test runs with the first preview, or in Settings > "
                        "Preferences > Test GPU encoders. Until then the export uses the software encoder."}
    default = default_fast_export(record, codec)
    encoder = HARDWARE_BY_DEFAULT[codec] if default else hardware.confirmed_encoder(record, codec)
    if encoder is None:
        tried = [row for row in record.get("tested") or () if isinstance(row, dict) and row.get("codec") == codec]
        why = f" ({tried[0].get('detail', 'failed')})" if tried else ""
        return {"available": False, "encoder": None, "label": "", "default": False,
                "note": f"No graphics-chip {name} encoder passed the test on this PC{why}. The export uses the "
                        f"software encoder."}
    label = hardware.LABELS[encoder]
    if encoder in QUALITY_NOTES:
        note = (f"{label} passed the test on this PC. Faster, {QUALITY_NOTES[encoder]}. "
                + ("It is on at the start; " if default else "") + "untick it for the software encoder's smaller file.")
    else:
        note = (f"{label} passed the test on this PC. Faster, {FAST_EXPORT_QUALITY_NOTE}. For an archive master "
                f"leave it off.")
    return {"available": True, "encoder": encoder, "label": label, "note": note, "default": default}


def numbered_path(path: Path, number: int) -> Path:
    path = Path(path)
    stem = path.stem
    match = _NUMBERED.match(stem)
    if match:
        stem = match.group("stem")
    return path.with_name(f"{stem} ({number}){path.suffix}")


def keep_both_path(path: Path, taken=()) -> Path:
    """The first "Name (2).mp4", "Name (3).mp4", ... beside ``path`` that does not exist (nor is in ``taken``:
    normalized paths to avoid too, such as the project file or the sources)."""
    avoid = {os.path.normcase(str(item)) for item in taken}
    number = 2
    while True:
        candidate = numbered_path(path, number)
        if not candidate.exists() and os.path.normcase(str(candidate)) not in avoid:
            return candidate
        number += 1
