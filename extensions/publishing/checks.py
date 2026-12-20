"""The pre-publish checks of the Publishing extension (docs/PUBLISHING.md section 4), without Qt and without the api.

Each check is a function of one ``Context`` (the package, the project's facts, the platform's limits, the exported
file and the readers the publisher hands in) that answers a list of findings:
``{"id", "check", "message", "fix", "at_ms", "overridable"}`` - the id is stable (``spelling:wacthing``,
``black:12000``) so "upload anyway" can name it; ``at_ms`` is the timeline time or None. A check that ran and found
nothing answers one finding with ``"ok": True`` (shown as passed, never blocking), so the owner sees what was
looked at. The checks that need the exported file (loudness, black frames) say nothing before the export.

The live project is never read here: ``facts_of(project)`` turns a Project snapshot into plain data (the sequence's
shape, the text boxes, the spans with a picture, the sources the timeline uses) that the publisher takes on the UI
thread when it prepares a package and keeps in it, so a check on a worker thread reads only the package.

1. loudness - the export's integrated loudness against -14 LUFS (+-1 LU); fix: Auto Edit's audio.normalize_loudness.
2. caption_spelling - the misspellings Vidu knows (api.spelling_flags) in the caption texts, the title and the
   description; fix: the Captions panel's Find and Replace.
3. unsafe_zones - text in the Shorts / TikTok button areas of a vertical sequence (rules_engine's safe-zone rule,
   the same numbers: bottom 20 %, right 12 % below the top 30 %); fix: move the layer.
4. black_frames - sampled frames of the export that are black (the brightest pixel under 24 of 255, the
   Self-Test's BLACK_MAX) where the timeline has a picture (the Self-Test's ``_covered``); fix: the gap there.
5. missing_assets - sources the timeline uses whose files are missing; fix: Relink.
6. platform_limits - length, file size, title / description / tag lengths, the characters YouTube refuses, the
   Shorts shape; fix: the export target or the text.
7. music_licence - every sound of the timeline that is an asset-library file without a licence record, or with a
   licence the Asset Hub does not know as allowing use in a video; fix: record the licence or replace the music.
8. content_policy - the final content check inside the export refused it: a finding that can never be overridden.
9. ai_disclosure - whether the platforms' AI-made label is set (YouTube's containsSyntheticMedia, TikTok's is_aigc):
   automatic (on when an Asset Hub picture with the licence "Generated" is on the timeline), or the owner's yes / no
   per video; "no" with generated media on the timeline is a finding (upload anyway for abstract patterns).
10. shorts_claim - a YouTube Short (vertical or square) over one minute whose sound is not the owner's own (a library
   sound, music, or a nasheed not from his own folder): YouTube blocks it worldwide while a Content ID claim stands.
11. auto_dubbing - a YouTube video with a protected range (recitation, quotations): a reminder (never blocking) to
   stop YouTube's automatic dubbing in Studio; no API controls it.
The rules of 9-11 follow docs/research/deep-2026-11-13/06-creators-publishing-linking.md section 2.2 (read 13 Nov
2026); each check names its source.
12. reused_content - the originality score (originality.py): how much of the video is someone else's recording with
   nothing of the owner's added, who recorded each source (not set = another scholar's talk, owner question 97), the
   added value; a warning below 70 that never blocks unless the owner turned strict blocking on.
13. repetitive - too many similar uploads in seven days, or more than one a day from the same talk: a warning (the
   same rule for strict blocking).
   A video made mostly from the owner's own recordings gets the lighter rule (originality.lighter_rule, question
   R15 / 97): 12 and 13 never block, similar uploads warn from 5 a week, not 3.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import importlib.util
import os
from pathlib import Path
import re
import subprocess
import sys


def _load_originality():
    """originality.py beside this file, loaded afresh with this module (an update replaces both)."""
    full = "cutroom_extension_publishing.originality"
    path = Path(__file__).resolve().parent / "originality.py"
    spec = importlib.util.spec_from_file_location(full, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"{path} is missing from the Publishing package.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


originality = _load_originality()

TARGET_LUFS = -14.0
LUFS_TOLERANCE = 1.0
SILENT_LUFS = -70.0
BLACK_MAX = 24                 # self_test.BLACK_MAX: black when even the brightest pixel stays below this (0-255).
BLACK_SAMPLES = 24             # Frames sampled from the export, evenly, away from its first and last moments.
SAMPLE_RUNS = 3                # FFmpeg runs at once that read the sampled frames (each its share in one run).
SAFE_ZONE = {"bottom": 0.20, "right": 0.12, "right_from": 0.30}   # rules_engine's starter rule "starter.shorts..."
SAFE_ZONE_RULE = "starter.shorts.safe_zones"
POLICY_WORDS = ("content policy", "content check")
LIBRARY_AUDIO = re.compile(r"[\\/]library[\\/]audios[\\/]([0-9a-f]{32})\.[A-Za-z0-9]+$")
LIBRARY_FILE = re.compile(r"[\\/]library[\\/](images|videos|audios)[\\/]([0-9a-f]{32})\.[A-Za-z0-9]+$")
GENERATED_LICENCE = "Generated"          # The Asset Hub's licence of a picture a model made (hub.cmd_generate).
AI_MEDIA = ("auto", "yes", "no")         # The package's ai_media: automatic, or the owner's yes / no.
SHORTS_CLAIM_MS = 60_000                 # platforms.YOUTUBE_RULES["shorts_claim_ms"], when no limits are given.
OWN_NASHEED = "owner"                    # nasheeds.py: a track from the owner's own folder.
# The licences the Asset Hub's table (extensions/asset-hub/sources.py LICENCES) knows; every one of them allows use
# inside a video (its guard's intent "video"). Anything else - no licence, or a name it does not know - is a
# finding: the owner records the licence or replaces the sound.
VIDEO_LICENCES = frozenset({
    "Pexels License", "Unsplash License", "Pixabay Content License", "Flaticon Free License", "CC0", "Public domain",
    "CC BY", "CC BY-SA", "CC BY-ND", "CC BY-NC", "CC BY-NC-SA", "CC BY-NC-ND", "MIT", "Apache 2.0", "ISC", "MPL 2.0",
    "OFL 1.1", "GPL", "Unlicense", "Generated", "Placeholder"})
CHECKS = ("loudness", "caption_spelling", "unsafe_zones", "black_frames", "missing_assets", "platform_limits",
          "music_licence", "music_credits", "content_policy", "ai_disclosure", "shorts_claim", "auto_dubbing",
          "reused_content", "repetitive")
TITLES = {"loudness": "Loudness", "caption_spelling": "Caption spelling", "unsafe_zones": "Unsafe zones",
          "black_frames": "Black frames", "missing_assets": "Missing assets", "platform_limits": "Platform limits",
          "music_licence": "Music licence", "music_credits": "Music credits", "content_policy": "Content policy",
          "ai_disclosure": "AI-made label",
          "shorts_claim": "Shorts and Content ID", "auto_dubbing": "Automatic dubbing",
          "reused_content": "Originality", "repetitive": "Similar uploads"}
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def clock(ms) -> str:
    """0:05, 1:02:03 - the time as YouTube's chapters write it."""
    seconds = max(0, int(ms or 0)) // 1000
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def finding(check: str, ident: str, message: str, fix: str = "", at_ms=None, *, overridable: bool = True,
            ok: bool = False) -> dict:
    """One finding; ``ok`` marks a check that passed (its message says what was looked at)."""
    item = {"id": ident, "check": check, "message": message, "fix": fix,
            "at_ms": None if at_ms is None else int(at_ms), "overridable": bool(overridable)}
    if ok:
        item["ok"] = True
    return item


def passed(check: str, message: str) -> dict:
    return finding(check, f"{check}:ok", message, "", None, ok=True)


def facts_of(project) -> dict:
    """The plain data the checks need from a Project snapshot: the sequence's width, height and length, every
    visible text box (clip id, start, role, x, y, width, height), the spans where a visible picture clip is on the
    timeline, and the sources the timeline uses (id, name, media type, the file - an image graphic's picture -, the
    first use)."""
    tracks = {track.id: track for track in project.tracks}
    spans = []
    for clip in project.clips:
        track = tracks.get(clip.track_id)
        if (track is not None and track.kind == "Video" and not track.hidden and clip.enabled
                and not clip.is_group and clip.duration_ms > 0):
            spans.append([int(clip.start_ms), int(clip.start_ms + clip.duration_ms)])
    boxes = [{"clip_id": clip.id, "start_ms": int(clip.start_ms), "role": role, "x": float(graphic.x),
              "y": float(graphic.y), "width": float(graphic.width), "height": float(graphic.height)}
             for clip, graphic, role in _text_clips(project)]
    first: dict[str, int] = {}
    for clip in project.clips:
        if not clip.is_group:
            first[clip.source_id] = min(first.get(clip.source_id, clip.start_ms), clip.start_ms)
    sources = []
    for source in project.sources:
        if source.id not in first:
            continue
        graphic = getattr(source, "graphic", None)
        if source.media_type == "Graphic":
            path = str(graphic.text) if graphic is not None and graphic.kind == "image" else ""
        else:
            path = str(source.path or "")
        sources.append({"id": source.id, "name": source.name, "media_type": source.media_type, "path": path,
                        "at_ms": int(first[source.id]), "sound_type": str(getattr(source, "sound_type", "") or ""),
                        "protected": len(getattr(source, "protected_ranges", None) or [])})
    return {"width": int(project.width), "height": int(project.height), "duration_ms": int(project.duration_ms),
            "text_boxes": boxes, "picture_spans": sorted(spans), "sources": sources,
            "originality": originality.project_facts(project)}


@dataclass
class Context:
    """What the checks look at. ``facts``: the project's facts (``facts_of``, taken when the package was prepared)
    with ``captions`` [{"start_ms", "end_ms", "text"}] and ``spelling`` (Vidu's flags for the captions, the title and
    the description: [{"text", "wrong", "right"}]) beside them; ``limits`` the platform's (title, description, tags,
    caption, length_ms, size_bytes, shorts_ms...); ``export_file`` the rendered video once exported;
    ``export_error`` the export's refusal; ``loudness(path)`` -> dict with integrated_lufs; ``sample(path, at_ms)``
    -> the brightest pixel of the export at that time (0-255); ``library_audio`` {library id: {"licence", "title",
    "use"}} or None when the asset library cannot be read (the Asset Hub is not installed); ``offset_ms`` the
    timeline time of the export's start (its In point when only In / Out was exported)."""

    package: dict
    facts: dict = field(default_factory=dict)
    platform: str = "folder"
    limits: dict = field(default_factory=dict)
    export_file: str = ""
    export_error: str = ""
    duration_ms: int = 0
    width: int = 0
    height: int = 0
    loudness: object = None
    sample: object = None
    library_audio: dict | None = None
    offset_ms: int = 0
    long_uploads: str = ""
    policy_checked: bool = True      # False for a fixture's test export (synthetic media, never through the policy).
    # The originality guard's inputs (originality.assess): {"ownership": {path: own / permission / other},
    # "history": [signatures of the week's uploads], "strict_blocking": bool}; {} = nothing marked, no history.
    originality: dict = field(default_factory=dict)


# ----------------------------------------------------------------------------- 1. loudness
def loudness(ctx: Context) -> list[dict]:
    if not ctx.export_file or ctx.loudness is None or not Path(ctx.export_file).is_file():
        return []
    try:
        measured = ctx.loudness(ctx.export_file)
    except ValueError as error:
        if "no audio" in str(error).lower():
            return [passed("loudness", "The export has no sound track, so there is no loudness to match.")]
        return [finding("loudness", "loudness", f"The loudness of the export could not be measured ({error}).",
                        "Export again; if it stays, open the export in a player to hear whether it has sound.")]
    value = float((measured or {}).get("integrated_lufs", -999.0))
    if value <= SILENT_LUFS:
        return [finding("loudness", "loudness", "The export is silent (no measurable loudness).",
                        "Check the track mutes and the clip volumes, then export again.")]
    if abs(value - TARGET_LUFS) > LUFS_TOLERANCE:
        louder = "quieter" if value < TARGET_LUFS else "louder"
        return [finding("loudness", "loudness",
                        f"The export measures {value:.1f} LUFS: {abs(value - TARGET_LUFS):.1f} LU {louder} than the "
                        f"{TARGET_LUFS:.0f} LUFS the platforms play at.",
                        f"Run Auto Edit's audio.normalize_loudness (target {TARGET_LUFS:.0f} LUFS), then export "
                        "again.")]
    return [passed("loudness", f"The export measures {value:.1f} LUFS (the target is {TARGET_LUFS:.0f} LUFS, "
                               f"+-{LUFS_TOLERANCE:.0f} LU).")]


# ----------------------------------------------------------------------------- 2. caption spelling
def caption_spelling(ctx: Context) -> list[dict]:
    flags = ctx.facts.get("spelling")
    if flags is None:
        return []
    captions = list(ctx.facts.get("captions") or [])
    texts = [str(item.get("text", "")) for item in captions if str(item.get("text", "")).strip()]
    title, description = str(ctx.package.get("title", "")), str(ctx.package.get("description", ""))
    found, seen = [], set()
    for flag in flags or []:
        text, wrong, right = str(flag.get("text", "")), str(flag.get("wrong", "")), str(flag.get("right", ""))
        if not wrong or not right:
            continue
        ident = f"spelling:{wrong.casefold()}"
        if ident in seen:
            continue
        seen.add(ident)
        caption = next((item for item in captions if str(item.get("text", "")) == text), None)
        if caption is not None:
            found.append(finding("caption_spelling", ident,
                                 f"The caption at {clock(caption.get('start_ms'))} writes '{wrong}'; your corrections "
                                 f"say '{right}'.",
                                 f"Use Find and Replace in the Captions panel: '{wrong}' -> '{right}'.",
                                 caption.get("start_ms")))
        elif text in (title, description):
            where = "title" if text == title else "description"
            found.append(finding("caption_spelling", ident,
                                 f"The {where} writes '{wrong}'; your corrections say '{right}'.",
                                 f"Correct it in the package's {where}: '{wrong}' -> '{right}'."))
    if found:
        return found
    return [passed("caption_spelling", f"No known misspelling in {len(texts)} caption(s), the title and the "
                                       "description.")]


# ----------------------------------------------------------------------------- 3. unsafe zones
def safe_zone_numbers() -> dict:
    """The safe-zone rule's numbers from rules_engine's starter rule (bottom, right, right_from), else the same
    defaults."""
    try:
        import rules_engine
        for rule in rules_engine.STARTER:
            if rule.get("id") == SAFE_ZONE_RULE:
                action = rule.get("action") or {}
                return {key: float(action.get(key, value)) for key, value in SAFE_ZONE.items()}
    except (ImportError, AttributeError, TypeError, ValueError):
        pass
    return dict(SAFE_ZONE)


def _text_clips(project):
    """(clip, graphic, role) of the visible text graphics: caption (on a "Captions..." track), lower third or title
    - rules_engine's _text_clips."""
    sources = {source.id: source for source in project.sources}
    tracks = {track.id: track for track in project.tracks}
    for clip in project.clips:
        source = sources.get(clip.source_id)
        graphic = getattr(source, "graphic", None)
        if (clip.is_group or not getattr(clip, "enabled", True) or graphic is None
                or getattr(graphic, "kind", "") != "text"):
            continue
        track = tracks.get(clip.track_id)
        if track is not None and getattr(track, "hidden", False):
            continue
        track_name = track.name if track else ""
        label = getattr(clip, "label", "") or source.name
        if track_name.casefold().startswith("caption"):
            role = "caption"
        elif re.search(r"lower[\s_-]*third", label or "", re.IGNORECASE):
            role = "lower third"
        else:
            role = "title"
        yield clip, graphic, role


def unsafe_zones(ctx: Context) -> list[dict]:
    width, height = float(ctx.facts.get("width", 0) or 0), float(ctx.facts.get("height", 0) or 0)
    if not width or not height > width:
        return []
    numbers = safe_zone_numbers()
    bottom = height * (1 - numbers["bottom"])
    right = width * (1 - numbers["right"])
    right_from = height * numbers["right_from"]
    found = []
    for box in ctx.facts.get("text_boxes") or []:
        x, y, w, h = (float(box.get(key, 0) or 0) for key in ("x", "y", "width", "height"))
        if y + h > bottom + 1 or (x + w > right + 1 and y + h > right_from):
            start = int(box.get("start_ms", 0) or 0)
            found.append(finding("unsafe_zones", f"zone:{box.get('clip_id', start)}",
                                 f"The {box.get('role', 'text')} at {clock(start)} reaches into the platform's button "
                                 "area (the bottom fifth or the right edge of a vertical video).",
                                 "Move the layer up and in (the Text / Shape panel), above the bottom 20 % and left "
                                 "of the right 12 %.", start))
    return found or [passed("unsafe_zones", "No text in the Shorts / TikTok button areas.")]


# ----------------------------------------------------------------------------- 4. black frames
def covered(spans, position_ms: int) -> bool:
    """Whether a visible, enabled picture clip is on the timeline at ``position_ms`` (self_test._covered, on the
    spans ``facts_of`` took)."""
    return any(start <= position_ms < end for start, end in spans or [])


def sample_times(duration_ms: int, count: int = BLACK_SAMPLES) -> list[int]:
    """``count`` times spread evenly over the export, each in the middle of its slice (never the very first or
    last frame, where a fade from or to black is normal)."""
    if duration_ms <= 0:
        return []
    count = max(1, min(count, duration_ms // 250 or 1))
    return [int((index + 0.5) * duration_ms / count) for index in range(count)]


def ffmpeg_brightest(path, at_ms: int) -> int:
    """The brightest grey value (0-255) of the export's frame at ``at_ms``, through FFmpeg (a 64 px wide grey
    frame). Raises ValueError when no frame comes back."""
    from media_engine import discover_tools
    ffmpeg, _ffprobe = discover_tools()
    arguments = [ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-ss", f"{max(0, at_ms) / 1000:.3f}",
                 "-i", str(path), "-frames:v", "1", "-vf", "scale=64:-2,format=gray", "-f", "rawvideo", "-"]
    completed = subprocess.run(arguments, capture_output=True, timeout=60, creationflags=_NO_WINDOW)
    if completed.returncode or not completed.stdout:
        raise ValueError(completed.stderr.decode("utf-8", "replace").strip()[-200:] or "no frame came back")
    return max(completed.stdout)


def ffmpeg_brightest_many(path, times) -> dict[int, int]:
    """{at_ms: the brightest grey value} for several frames of the export in ONE FFmpeg run: each time is its own
    input, seeked exactly as ffmpeg_brightest seeks, and its first frame is scaled the same way (64 px wide, grey);
    the frames are stacked into one picture and split again. Starting FFmpeg once instead of once a frame is what
    makes it fast (about 150 ms a start on this laptop). Raises ValueError when the frames do not all come back."""
    from media_engine import discover_tools
    times = [int(at_ms) for at_ms in times]
    if len(times) < 2:
        return {at_ms: ffmpeg_brightest(path, at_ms) for at_ms in times}
    ffmpeg, _ffprobe = discover_tools()
    arguments = [ffmpeg, "-hide_banner", "-v", "error", "-nostdin"]
    for at_ms in times:   # One decoding thread an input: many inputs in one run.
        arguments += ["-threads", "1", "-an", "-ss", f"{max(0, at_ms) / 1000:.3f}", "-i", str(path)]
    chains = [f"[{index}:v:0]trim=end_frame=1,setpts=0,scale=64:-2,format=gray[f{index}]"
              for index in range(len(times))]
    graph = ";".join(chains) + ";" + "".join(f"[f{index}]" for index in range(len(times)))
    graph += f"vstack=inputs={len(times)}[frames]"
    arguments += ["-filter_complex", graph, "-map", "[frames]", "-frames:v", "1", "-f", "rawvideo", "-"]
    completed = subprocess.run(arguments, capture_output=True, timeout=120, creationflags=_NO_WINDOW)
    data = completed.stdout
    size = len(data) // len(times)
    if completed.returncode or not size or size * len(times) != len(data):
        raise ValueError(completed.stderr.decode("utf-8", "replace").strip()[-200:] or "the frames did not come back")
    return {at_ms: max(data[index * size:(index + 1) * size]) for index, at_ms in enumerate(times)}


# The brightest values already read, per exported file as it is now: (path, size, modified ns, at_ms) -> value. An
# upload runs the checks up to three times on the same export (prepare, export, publish); a changed file has another
# key, so it is read again. Bounded: the oldest half goes when it is full.
_BRIGHTEST: dict = {}
_BRIGHTEST_LIMIT = 4096


def _file_key(path) -> tuple:
    stat = Path(path).stat()
    return str(Path(path).resolve()), stat.st_size, stat.st_mtime_ns


def _remember(key: tuple, value: int) -> None:
    if len(_BRIGHTEST) >= _BRIGHTEST_LIMIT:
        for old in list(_BRIGHTEST)[:_BRIGHTEST_LIMIT // 2]:
            del _BRIGHTEST[old]
    _BRIGHTEST[key] = value


def cached_brightest(path, at_ms: int) -> int:
    """ffmpeg_brightest, read once per frame of an unchanged file."""
    key = (*_file_key(path), int(at_ms))
    if key not in _BRIGHTEST:
        _remember(key, ffmpeg_brightest(path, at_ms))
    return _BRIGHTEST[key]


def cached_brightest_many(path, times) -> dict[int, int]:
    """{at_ms: brightest} for every time that could be read, each frame of an unchanged file read once. The frames
    not read yet are shared out to SAMPLE_RUNS FFmpeg runs at once (ffmpeg_brightest_many); a run that fails reads
    its frames one by one (ffmpeg_brightest), and a frame that still cannot be read is left out."""
    from concurrent.futures import ThreadPoolExecutor
    base = _file_key(path)
    times = list(dict.fromkeys(int(at_ms) for at_ms in times))
    missing = [at_ms for at_ms in times if (*base, at_ms) not in _BRIGHTEST]

    def read(share: list[int]) -> dict[int, int]:
        try:
            return ffmpeg_brightest_many(path, share)
        except (ValueError, OSError, subprocess.SubprocessError):
            values = {}
            for at_ms in share:
                try:
                    values[at_ms] = ffmpeg_brightest(path, at_ms)
                except (ValueError, OSError, subprocess.SubprocessError):
                    continue
            return values
    shares = [share for share in (missing[index::SAMPLE_RUNS] for index in range(SAMPLE_RUNS)) if share]
    if len(shares) > 1:
        with ThreadPoolExecutor(len(shares)) as pool:
            parts = list(pool.map(read, shares))
    else:
        parts = [read(share) for share in shares]
    for part in parts:
        for at_ms, value in part.items():
            _remember((*base, at_ms), int(value))
    return {at_ms: _BRIGHTEST[(*base, at_ms)] for at_ms in times if (*base, at_ms) in _BRIGHTEST}


def _wanted_frames(ctx: Context) -> list[int] | None:
    """The export's times (ms) black_frames samples: the evenly spread times where the timeline has a picture;
    None before the export or without the facts."""
    if not ctx.export_file or not Path(ctx.export_file).is_file() or "picture_spans" not in ctx.facts:
        return None
    spans, offset = ctx.facts["picture_spans"], int(ctx.offset_ms or 0)
    return [at_ms for at_ms in sample_times(int(ctx.duration_ms or 0)) if covered(spans, at_ms + offset)]


def black_frames(ctx: Context) -> list[dict]:
    wanted = _wanted_frames(ctx)
    if wanted is None:
        return []
    offset = int(ctx.offset_ms or 0)
    if ctx.sample is None:   # The export's frames in a few FFmpeg runs, not one run a frame.
        try:
            read = cached_brightest_many(ctx.export_file, wanted)
        except OSError:
            read = {}

        def sample(_path, at_ms):
            if at_ms not in read:
                raise ValueError("This frame could not be read.")
            return read[at_ms]
    else:
        sample = ctx.sample
    found, looked = [], 0
    for at_ms in wanted:
        timeline_ms = at_ms + offset
        try:
            brightest = int(sample(ctx.export_file, at_ms))
        except (ValueError, OSError, subprocess.SubprocessError):
            continue
        looked += 1
        if brightest < BLACK_MAX:
            found.append(finding("black_frames", f"black:{timeline_ms}",
                                 f"The export is black at {clock(timeline_ms)} where the timeline has a picture.",
                                 f"Look at the timeline at {clock(timeline_ms)}: a gap, a hidden or disabled clip, or "
                                 "an effect that turns the picture black.", timeline_ms))
    if found:
        return found
    return [passed("black_frames", f"{looked} frame(s) sampled from the export; none black where the timeline has "
                                   "a picture.")]


# ----------------------------------------------------------------------------- 5. missing assets
def missing_assets(ctx: Context) -> list[dict]:
    if "sources" not in ctx.facts:
        return []
    found = []
    for source in ctx.facts["sources"]:
        path = str(source.get("path") or "")
        if not path or Path(path).is_file():
            continue
        found.append(finding("missing_assets", f"missing:{source.get('id')}",
                             f"The file of '{source.get('name', '')}' is missing ({path}).",
                             "Relink it: select it in the Media Bin and use Relink Selected Media.",
                             source.get("at_ms")))
    return found or [passed("missing_assets", "Every file the timeline uses is there.")]


# ----------------------------------------------------------------------------- 6. platform limits
def _tag_length(tags) -> int:
    """YouTube counts the tags' characters, a comma between them, and two quotes around a tag with a space."""
    tags = [str(tag) for tag in tags or [] if str(tag).strip()]
    return sum(len(tag) + (2 if " " in tag else 0) for tag in tags) + max(0, len(tags) - 1)


def _hours(ms: int) -> str:
    minutes = ms / 60000
    return f"{minutes / 60:g} hours" if minutes >= 120 else f"{minutes:g} minutes"


def _meta_limits(ctx: Context, limits: dict, package: dict, title: str) -> list[dict]:
    """Instagram's and Facebook's own limits: the caption, the hashtags, the shortest length, a Reel's shape (and on
    Facebook a Reel's 90 seconds: a longer video posts as a Page video), the title on Facebook."""
    found = []
    name = ctx.platform.title()
    caption = str(package.get("caption") or title)
    if len(caption) > limits.get("caption", 10 ** 9):
        found.append(finding("platform_limits", "limit:caption",
                             f"The caption (title, description and hashtags) has {len(caption)} characters; "
                             f"{name} takes {limits['caption']}.", "Shorten the description or the hashtags."))
    hashtags = len([tag for tag in package.get("hashtags", []) or [] if str(tag).strip()])
    if hashtags > limits.get("hashtags", 10 ** 9):
        found.append(finding("platform_limits", "limit:hashtags",
                             f"There are {hashtags} hashtags; {name} takes {limits['hashtags']}.",
                             "Remove some hashtags."))
    if len(title) > limits.get("title", 10 ** 9):
        found.append(finding("platform_limits", "limit:title",
                             f"The title has {len(title)} characters; {name} takes {limits['title']}.",
                             "Shorten the title."))
    duration = int(ctx.duration_ms or 0)
    if 0 < duration < int(limits.get("min_ms", 0) or 0):
        found.append(finding("platform_limits", "limit:too_short",
                             f"The video is {clock(duration)} long; {name} takes {limits['min_ms'] // 1000} seconds "
                             "or more.", "Set a longer In / Out range."))
    width, height = int(ctx.width or 0), int(ctx.height or 0)
    if ctx.platform == "instagram" and width and height and width >= height:
        found.append(finding("platform_limits", "limit:reels_shape",
                             f"Instagram Reels are vertical 9:16, but the export is {width}x{height}.",
                             "Choose the export target Vertical 1080x1920."))
    return found


def platform_limits(ctx: Context) -> list[dict]:
    limits = ctx.limits or {}
    package = ctx.package
    if not limits:
        return [passed("platform_limits", "A folder package has no platform limits.")]
    found = []
    title, description = str(package.get("title", "")), str(package.get("description", ""))
    if ctx.platform == "youtube":
        if not title.strip():
            found.append(finding("platform_limits", "limit:title_empty", "YouTube needs a title.",
                                 "Write a title (Write with the model can suggest one)."))
        if len(title) > limits.get("title", 10 ** 9):
            found.append(finding("platform_limits", "limit:title",
                                 f"The title has {len(title)} characters; YouTube takes {limits['title']}.",
                                 "Shorten the title."))
        size = len(description.encode("utf-8"))
        if size > limits.get("description", 10 ** 9):
            found.append(finding("platform_limits", "limit:description",
                                 f"The description has {size} bytes; YouTube takes {limits['description']}.",
                                 "Shorten the description (the credits and chapters count too)."))
        if "<" in title + description or ">" in title + description:
            found.append(finding("platform_limits", "limit:angle_brackets",
                                 "YouTube refuses the characters < and > in a title or a description.",
                                 "Remove < and > from the title and the description."))
        tags = _tag_length(package.get("tags", []))
        if tags > limits.get("tags", 10 ** 9):
            found.append(finding("platform_limits", "limit:tags",
                                 f"The tags take {tags} characters; YouTube takes {limits['tags']} in all.",
                                 "Remove some tags."))
    if ctx.platform == "tiktok":
        caption = str(package.get("caption") or title)
        if len(caption) > limits.get("caption", 10 ** 9):
            found.append(finding("platform_limits", "limit:caption",
                                 f"The caption (title, description and hashtags) has {len(caption)} characters; "
                                 f"TikTok takes {limits['caption']}.", "Shorten the description or the hashtags."))
    if ctx.platform in ("instagram", "facebook"):
        found += _meta_limits(ctx, limits, package, title)
    duration = int(ctx.duration_ms or 0)
    longest = int(limits.get("length_ms", 0) or 0)
    if ctx.platform == "tiktok" and package.get("max_seconds"):
        longest = int(package["max_seconds"]) * 1000
    if longest and duration > longest:
        found.append(finding("platform_limits", "limit:length",
                             f"The video is {clock(duration)} long; {ctx.platform.title()} takes {_hours(longest)}.",
                             "Set In and Out points around the part to publish, or shorten the sequence."))
    unverified = int(limits.get("unverified_ms", 0) or 0)
    if (ctx.platform == "youtube" and unverified and duration > unverified
            and ctx.long_uploads not in ("allowed", "")):
        found.append(finding("platform_limits", "limit:long_uploads",
                             f"The video is {clock(duration)} long; this channel may upload 15 minutes until it is "
                             "verified by phone.", "Verify the channel at youtube.com/verify, then upload."))
    if ctx.export_file and Path(ctx.export_file).is_file():
        size = Path(ctx.export_file).stat().st_size
        if size > limits.get("size_bytes", 10 ** 15):
            found.append(finding("platform_limits", "limit:size",
                                 f"The export is {size / 1024 ** 3:.1f} GB; the platform takes "
                                 f"{limits['size_bytes'] / 1024 ** 3:.0f} GB.",
                                 "Choose a smaller export target (1080p instead of 4K) or a shorter range."))
    shorts = any(str(tag).lstrip("#").casefold() == "shorts" for tag in
                 list(package.get("hashtags", []) or []) + list(package.get("tags", []) or []))
    if ctx.platform == "youtube" and shorts:
        width, height = int(ctx.width or 0), int(ctx.height or 0)
        if width and height and width > height:
            found.append(finding("platform_limits", "limit:shorts_shape",
                                 f"#Shorts is set but the export is {width}x{height}: a Short is vertical or square.",
                                 "Choose the export target Vertical 1080x1920, or remove #Shorts."))
        if duration > int(limits.get("shorts_ms", 10 ** 12)):
            found.append(finding("platform_limits", "limit:shorts_length",
                                 f"#Shorts is set but the video is {clock(duration)} long; a Short is "
                                 f"{clock(limits['shorts_ms'])} or under.",
                                 "Shorten it, or remove #Shorts to publish a regular video."))
    return found or [passed("platform_limits", f"Within {ctx.platform.title()}'s limits (length, size and the "
                                               "texts).")]


# ----------------------------------------------------------------------------- 7. music licence
def library_id(path) -> str:
    """The asset-library id of a file the library holds (<library>/audios/<id>.<ext>), "" for any other file."""
    found = LIBRARY_AUDIO.search(os.path.normpath(str(path or "")))
    return found.group(1) if found else ""


def music_licence(ctx: Context) -> list[dict]:
    if "sources" not in ctx.facts:
        return []
    sounds = [source for source in ctx.facts["sources"]
              if source.get("media_type") == "Audio" and library_id(source.get("path"))]
    if not sounds:
        return [passed("music_licence", "No sound of the timeline comes from the asset library.")]
    if ctx.library_audio is None:
        return [passed("music_licence", f"{len(sounds)} sound(s) come from the asset library; their licences can be "
                                        "read with the Asset Hub installed.")]
    found = []
    for source in sounds:
        record = ctx.library_audio.get(library_id(source.get("path")))
        licence = str((record or {}).get("licence") or (record or {}).get("license") or "")
        at, ident, name = source.get("at_ms"), source.get("id"), source.get("name", "")
        if not licence:
            found.append(finding("music_licence", f"licence:{ident}",
                                 f"The sound '{name}' has no licence record in the asset library.",
                                 "Record its licence (Asset Hub > Import From Browser Download records one), or "
                                 "replace the music.", at))
        elif licence not in VIDEO_LICENCES:
            found.append(finding("music_licence", f"licence:{ident}",
                                 f"The sound '{name}' is licensed '{licence}', which is not known to allow use "
                                 "in a video.", "Check the licence on the sound's page and record a known one, or "
                                                "replace the music.", at))
    if found:
        return found
    return [passed("music_licence", f"{len(sounds)} library sound(s), each with a licence that allows use in a "
                                    "video.")]


# ----------------------------------------------------------------------------- 7b. music credits
# OWNER_REQUESTS 94 (docs/research/youtube-audio-library-credits.md, 14 November 2026): the core remembers where each
# sound file is from by its SHA-256 (asset_library.SoundCredits); the facts carry {source id: record or None} of the
# timeline's sound files as "sound_credits" (None: the register could not be read here). A sound that needs a credit
# without one, or whose credit is not in the description, blocks the upload; so does a licence the owner's monetised
# channel may not use (non-commercial) or no video may use (no-derivatives). YouTube Audio Library music on another
# platform is a warning: it is only known to be safe on YouTube.
CREDIT_PLATFORMS = ("youtube", "folder")


def _sound_rules():
    try:
        import asset_library
        return asset_library
    except ImportError:  # An older Cutroom without the sound credits.
        return None


def music_credits(ctx: Context) -> list[dict]:
    if "sources" not in ctx.facts:
        return []
    sounds = [source for source in ctx.facts["sources"] if source.get("media_type") == "Audio"]
    if not sounds:
        return [passed("music_credits", "No sound file is on the timeline, so no music credit is needed.")]
    records, rules = ctx.facts.get("sound_credits"), _sound_rules()
    if records is None or rules is None:
        return [passed("music_credits", f"{len(sounds)} sound file(s) are on the timeline; where they are from "
                                        "cannot be read here.")]
    description = str(ctx.package.get("description", "") or "")
    found, unknown = [], []
    for source in sounds:
        record = records.get(str(source.get("id")))
        at, ident, name = source.get("at_ms"), source.get("id"), source.get("name", "")
        if not record:
            unknown.append(name)
            continue
        record = {**record, "name": name}
        refusal = rules.licence_refusal(record, getattr(rules, "MONETISED", True))
        credit = str(record.get("credit", "") or "").strip()
        if refusal:
            found.append(finding("music_credits", f"credit_licence:{ident}", refusal,
                                 "Replace the sound with one whose licence allows a monetised video.", at,
                                 overridable=False))
        elif rules.credit_needed(record) and not credit:
            found.append(finding("music_credits", f"credit:{ident}",
                                 f"The sound '{name}' needs a credit line, but none was pasted.",
                                 "Paste it from YouTube Audio Library (the Copy button): import the file again, in a "
                                 "new project or after removing it from the Media Bin.", at, overridable=False))
        elif rules.credit_needed(record) and credit.splitlines()[0].strip() not in description:
            found.append(finding("music_credits", f"credit_missing:{ident}",
                                 f"The credit of the sound '{name}' is not in the description.",
                                 "Press Insert credits (or Check again after Refresh), and keep the credit text as "
                                 "it is.", at, overridable=False))
        if record.get("origin") in ("youtube_free", "youtube_credit") and ctx.platform not in CREDIT_PLATFORMS:
            found.append(finding("music_credits", f"youtube_only:{ident}",
                                 f"'{name}' is YouTube Audio Library music: it is only known to be safe on YouTube.",
                                 "Use another sound for this platform, or tick Upload anyway.", at))
    if found:
        return found
    note = (f" Not known where {len(unknown)} sound(s) are from ({', '.join(unknown[:3])}): if one needs a credit, "
            "import it again (in a new project) to say so.") if unknown else ""
    return [passed("music_credits", f"{len(sounds)} sound file(s): every credit needed is in the description."
                                    f"{note}")]


# ----------------------------------------------------------------------------- 8. content policy
def is_policy_refusal(message: str) -> bool:
    text = str(message or "").casefold()
    return any(words in text for words in POLICY_WORDS)


def content_policy(ctx: Context) -> list[dict]:
    if ctx.export_error and is_policy_refusal(ctx.export_error):
        return [finding("content_policy", "policy", str(ctx.export_error),
                        "Remove the content the check stopped; Cutroom does not export or upload it.",
                        overridable=False)]
    if ctx.export_file and ctx.policy_checked:
        return [passed("content_policy", "The export passed the content policy's final check.")]
    if ctx.export_file:
        return [passed("content_policy", "A test export of synthetic media; the content policy's final check runs in "
                                         "Cutroom's own export.")]
    return []


# ----------------------------------------------------------------------------- 9. the AI-made label
# Source: report 06 section 2.2 (read 13 Nov 2026): realistic altered or synthetic content must be disclosed
# (YouTube since 2024, field status.containsSyntheticMedia since 30 Oct 2024; YouTube labels undisclosed photorealistic
# AI itself since 27 May 2026); TikTok's is_aigc in post_info (TikTok newsroom, 10 Jul 2026). "Captions, cuts, colour,
# denoise, upscaling and AI planning do not require it." Owner question 32's default: tick it for realistic
# generated shots; he may untick abstract patterns.
# https://support.google.com/youtube/answer/1311392 ;
# https://newsroom.tiktok.com/helping-people-spot-and-understand-ai-generated-content-on-tiktok-my?lang=en-MY
LABEL_WORDS = {"youtube": "YouTube's 'altered or synthetic content' label (containsSyntheticMedia)",
               "tiktok": "TikTok's 'AI-generated' label (is_aigc)",
               "instagram": "Instagram's 'AI info' label (turn it on when you post)",
               "facebook": "Facebook's 'AI info' label (turn it on when you post)",
               "folder": "the AI-made mark in the package's metadata"}


def library_file(path) -> str:
    """The asset-library id of a picture, video or sound the library holds, "" for any other file."""
    found = LIBRARY_FILE.search(os.path.normpath(str(path or "")))
    return found.group(2) if found else ""


def generated_sources(facts: dict) -> list[dict] | None:
    """The timeline's sources made by an AI model: the asset library's "Generated" files and the voice-overs Cutroom
    made (voice_generate: "synthetic" in the WAV's provenance). None only when neither could be known (no Asset Hub
    library and no synthetic voice)."""
    try:
        import voice_generate
        voices = voice_generate.synthetic_sources(facts)
    except Exception:  # noqa: BLE001 - an older Cutroom without voice-over, or an unreadable WAV: no voices counted
        voices = []
    records = facts.get("library_generated")
    if records is None:
        return voices or None
    pictures = [source for source in facts.get("sources") or [] if library_file(source.get("path")) in records]
    return pictures + [source for source in voices if source not in pictures]


def ai_label(package: dict, facts: dict | None = None) -> bool:
    """Whether the AI-made label goes on: the owner's "yes" / "no", else (automatic) whether generated media is on
    the timeline."""
    choice = str(package.get("ai_media") or "auto")
    if choice in ("yes", "no"):
        return choice == "yes"
    return bool(generated_sources(facts if facts is not None else (package.get("facts") or {})))


def ai_disclosure(ctx: Context) -> list[dict]:
    if "sources" not in ctx.facts:
        return []
    choice = str(ctx.package.get("ai_media") or "auto")
    generated = generated_sources(ctx.facts)
    label = LABEL_WORDS.get(ctx.platform, "the platform's AI-made label")
    first = (generated or [{}])[0]
    named = (f"{len(generated)} AI-generated file(s) are on the timeline ('{first.get('name', '')}' "
             f"at {clock(first.get('at_ms'))})") if generated else ""
    if choice == "no" and generated:
        return [finding("ai_disclosure", "ai_disclosure:off",
                        f"{named}, but you chose No for AI-made media, so {label} stays off.",
                        "Choose Yes or Automatic under 'AI-made media' for this video. Keep No only when they are "
                        "abstract patterns, not realistic people, places or events: then tick Upload anyway.",
                        first.get("at_ms"))]
    if choice == "yes":
        return [passed("ai_disclosure", f"You said this video holds realistic AI-made media: {label} is set.")]
    if choice == "no":
        return [passed("ai_disclosure", f"You chose No for AI-made media: {label} stays off.")]
    if generated:
        return [passed("ai_disclosure", f"{named}: {label} is set. If they are only abstract patterns, choose No "
                                        "under 'AI-made media'.")]
    if generated is None:
        return [passed("ai_disclosure", f"Without the Asset Hub Cutroom cannot see generated pictures: {label} stays "
                                        "off unless you choose Yes under 'AI-made media'.")]
    return [passed("ai_disclosure", f"No AI-generated file is on the timeline: {label} stays off. Choose Yes if the "
                                    "video shows realistic AI-made pictures, video or voice.")]


# ----------------------------------------------------------------------------- 10. Shorts over a minute
# Source: report 06 section 2.2 and its rule 9 (read 13 Nov 2026): "Shorts longer than 1 minute with any active
# Content ID claim are blocked worldwide until the claim is resolved" (YouTube Help "Understand three-minute YouTube
# Shorts", https://support.google.com/youtube/answer/15424877). The rule of the report: a vertical YouTube video
# longer than 60 s whose audio includes a library sound or nasheed not recorded as the owner's own.
def foreign_sounds(facts: dict) -> list[dict]:
    """The timeline's sounds that are not the owner's own recording: asset-library sounds, nasheeds not from his own
    folder (facts["nasheeds"]: {source id: origin}), and any other file marked as music that is not his nasheed."""
    nasheeds = facts.get("nasheeds") or {}
    found = []
    for source in facts.get("sources") or []:
        origin = nasheeds.get(source.get("id"))
        if origin == OWN_NASHEED:
            continue
        if (library_id(source.get("path")) or origin is not None
                or str(source.get("sound_type", "")) == "music"):
            found.append(source)
    return found


def shorts_claim(ctx: Context) -> list[dict]:
    if ctx.platform != "youtube" or "sources" not in ctx.facts:
        return []
    width, height = int(ctx.width or 0), int(ctx.height or 0)
    duration = int(ctx.duration_ms or 0)
    longest = int((ctx.limits or {}).get("shorts_ms", 180_000) or 180_000)
    free = int((ctx.limits or {}).get("shorts_claim_ms", SHORTS_CLAIM_MS) or SHORTS_CLAIM_MS)
    if not (width and height and height >= width) or not 0 < duration <= longest:
        return []          # Not a Short.
    if duration <= free:
        return [passed("shorts_claim", f"The Short is {clock(duration)} long: one minute or less, so a Content ID "
                                       "claim cannot block it.")]
    sounds = foreign_sounds(ctx.facts)
    if not sounds:
        return [passed("shorts_claim", f"The Short is {clock(duration)} long and its sound is your own recording, so "
                                       "no Content ID claim is expected.")]
    first = sounds[0]
    return [finding("shorts_claim", "shorts_claim",
                    f"This Short is {clock(duration)} long and uses sound that is not your own recording "
                    f"('{first.get('name', '')}' at {clock(first.get('at_ms'))}). YouTube blocks a Short over one "
                    "minute worldwide while it has any Content ID claim.",
                    "Trim the Short to 1:00 or less, or use your own or cleared sound. Tick Upload anyway only when "
                    "you hold the rights.", first.get("at_ms"))]


# ----------------------------------------------------------------------------- 11. automatic dubbing
# Source: report 06 section 2.2, recommendation 3 (read 13 Nov 2026), and YouTube Help "automatic dubbing"
# (https://support.google.com/youtube/answer/15569972). A Studio setting only: no API controls it, so a reminder.
DUBBING_REMINDER = ("YouTube's automatic dubbing (Urdu and Arabic are dubbed into English) would put a machine voice "
                    "over the recitation. Turn on 'Publish manually' in Studio > Settings > Content > Automatic "
                    "dubbing, or switch it off for this video.")


def auto_dubbing(ctx: Context) -> list[dict]:
    if ctx.platform != "youtube" or "sources" not in ctx.facts:
        return []
    protected = [source for source in ctx.facts["sources"] if int(source.get("protected", 0) or 0)]
    if not protected:
        return []
    item = finding("auto_dubbing", "auto_dubbing", DUBBING_REMINDER,
                   "No API controls this: do it once in YouTube Studio.", protected[0].get("at_ms"), ok=True)
    item["reminder"] = True       # A checklist line for the approval: never blocking.
    return [item]


# ----------------------------------------------------------------------------- 12-13. the originality guard
# Source: report 06 section 2.2 (read 13 Nov 2026) and originality.RULES: YouTube's reused-content and inauthentic-
# content rules take the money from the whole channel; Meta's unoriginal-content penalty. Owner question 15 / 97:
# warn, never block (strict blocking only when the owner turns it on); a source not marked counts as another
# scholar's talk.
def _warning(check: str, ident: str, message: str, fix: str, at_ms, report: dict) -> dict:
    """A warning: shown with its reasons, never blocking - unless strict blocking is on: then a finding that
    "Upload anyway" accepts."""
    strict = originality.blocks(report)      # Never with the lighter rule for his own recordings (R15 / 97).
    item = finding(check, ident, message, fix, at_ms, ok=not strict)
    item["warning"] = True
    item["originality"] = report
    return item


def reused_content(ctx: Context) -> list[dict]:
    if not ctx.facts.get("originality"):
        return []
    report = originality.assess(ctx.package, ctx.facts, ctx.originality)
    words = f"Originality {report['score']} of 100 ({report['level']}): " + " ".join(report["reasons"])
    if report["score"] >= originality.RULES["warn_below"]:
        item = passed("reused_content", words)
        item["originality"] = report
        return [item]
    add = "; ".join(report["add"]) or "add your own introduction or commentary"
    at = report["longest_at_ms"] if report["longest_untouched_ms"] else None
    message = (f"{words} YouTube may count this as reused content, and that takes the money from the whole channel "
               "(a warning, not a stop).")
    return [_warning("reused_content", "reused_content", message, add[0].upper() + add[1:] + ".", at, report)]


def repetitive(ctx: Context) -> list[dict]:
    if not ctx.facts.get("originality"):
        return []
    report = originality.assess(ctx.package, ctx.facts, ctx.originality)
    repeated, rules = report["repetition"], originality.RULES
    similar = len(repeated["similar"])
    days = rules["week_days"]
    limit = int(report.get("similar_per_week") or rules["similar_per_week"])   # 5 with the lighter rule, else 3.
    if similar >= limit:
        return [_warning("repetitive", "repetitive", f"This upload looks like {similar} of your uploads of the last "
                         f"{days} days ({repeated['similar_words']}). YouTube does not pay for mass-produced, "
                         "repetitive videos, and the rule is for the whole channel (a warning, not a stop).",
                         "Change the opening, the background, the look or the nasheed, or publish fewer, more "
                         "different videos.", None, report)]
    if repeated["same_source_day"] >= rules["same_source_per_day"]:
        count = repeated["same_source_day"] + 1
        return [_warning("repetitive", "repetitive", f"This is upload number {count} from the same talk on the same "
                         "day (a warning, not a stop).", "Space them out: one a day after the full Bayan (the queue "
                         "can schedule them).", None, report)]
    if repeated["same_source_week"] >= rules["same_source_per_week"]:
        count = repeated["same_source_week"] + 1
        return [_warning("repetitive", "repetitive", f"This is upload number {count} from the same talk in {days} "
                         "days (a warning, not a stop).", "Space them out over more days, or choose the best ones.",
                         None, report)]
    words = (f"{similar} similar upload(s) in the last {days} days; "
             f"{repeated['same_source_day']} other(s) from the same talk on this day.")
    if (report.get("lighter") or {}).get("used"):
        words += f" Your own recordings: the lighter rule warns from {limit} similar uploads."
    return [passed("repetitive", words)]


FUNCTIONS = {"loudness": loudness, "caption_spelling": caption_spelling, "unsafe_zones": unsafe_zones,
             "black_frames": black_frames, "missing_assets": missing_assets, "platform_limits": platform_limits,
             "music_licence": music_licence, "music_credits": music_credits, "content_policy": content_policy,
             "ai_disclosure": ai_disclosure,
             "shorts_claim": shorts_claim, "auto_dubbing": auto_dubbing, "reused_content": reused_content,
             "repetitive": repetitive}


def _read_frames_meanwhile(ctx: Context):
    """A started thread that reads the export's sampled frames into the cache (cached_brightest_many) while the
    other checks run, so the loudness measurement and the frames' FFmpeg runs overlap; None when there is nothing to
    read. A failure is left to black_frames, which reads again."""
    import threading
    try:
        wanted = _wanted_frames(ctx)
    except OSError:
        return None
    if not wanted:
        return None

    def read() -> None:
        try:
            cached_brightest_many(ctx.export_file, wanted)
        except Exception:  # noqa: BLE001 - black_frames reads the frames itself and reports
            pass
    thread = threading.Thread(target=read, name="publish-black-frames", daemon=True)
    thread.start()
    return thread


def run_all(ctx: Context, only=None) -> list[dict]:
    """Every check in the contract's order (or the named ones); a check that breaks is a finding of its own,
    never a crash."""
    names = [name for name in CHECKS if not only or name in only]
    frames = None
    if "black_frames" in names and ctx.sample is None:
        frames = _read_frames_meanwhile(ctx)
    results = []
    for name in names:
        if name == "black_frames" and frames is not None:
            frames.join()   # The frames were read while the loudness was measured: black_frames finds them cached.
        try:
            results.extend(FUNCTIONS[name](ctx))
        except Exception as error:  # noqa: BLE001 - one broken check must not hide the others
            results.append(finding(name, f"{name}:error", f"The {TITLES[name].lower()} check failed: {error}",
                                   "Press Check again; if it stays, send the log with Help > Report an Issue."))
    return results


def blocking(findings, upload_anyway=()) -> list[dict]:
    """The findings that stop an upload: every problem not named in ``upload_anyway``, and the content policy's
    whatever is named."""
    allowed = {str(ident) for ident in upload_anyway or ()}
    return [item for item in findings or []
            if not item.get("ok") and (not item.get("overridable", True) or item.get("id") not in allowed)]


__all__ = ["AI_MEDIA", "BLACK_MAX", "CHECKS", "Context", "DUBBING_REMINDER", "FUNCTIONS", "LUFS_TOLERANCE",
           "TARGET_LUFS", "TITLES", "VIDEO_LICENCES", "ai_disclosure", "ai_label", "auto_dubbing", "black_frames",
           "blocking", "cached_brightest", "cached_brightest_many", "caption_spelling", "clock", "content_policy",
           "covered", "facts_of", "ffmpeg_brightest", "ffmpeg_brightest_many",
           "finding", "foreign_sounds", "generated_sources", "is_policy_refusal", "library_file", "library_id",
           "loudness", "missing_assets", "music_credits", "music_licence", "originality", "passed", "platform_limits",
           "repetitive", "reused_content", "run_all", "safe_zone_numbers", "sample_times", "shorts_claim",
           "unsafe_zones"]
