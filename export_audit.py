"""The export audit (owner's decision R21, 12 November 2026): a failed check is repaired automatically ONCE and
checked again ONCE; what still fails is a warning, and the owner may keep the export anyway. That choice (the
override) is recorded in the data folder: <data>/export_audits.jsonl, one line per audited export and one line per
answer (AuditLog). Nothing here can loop: one repair round, one recheck.

Which exports: Export Media, the render queue and Complete Edit's Direct Final Export, in the delivery formats -
H.264 / H.265 video, MP3 and M4A sound (AUDITED_FORMATS). ProRes, WAV and FLAC are intermediates for other editors:
they are left exactly as rendered (their record says why).

What is checked, and what repairs it:
- Before the render, on the open project (the window's thread): text in a vertical video's platform button areas
  (the rule "Keep out of the platform buttons", starter.shorts.safe_zones). Repair: rules_engine.fixes moves the
  text to the nearest free place, as ONE undo step ("Export audit: ..."); then the check runs again on the project.
  A queued export's project is frozen, so there it is only checked.
- After the render, on the file (inside the export's own job): the loudness against the loudness rule
  (starter.audio.loudness: -14 LUFS +-1 LU, true peak at most -1 dBTP). Repair: the sound gets the missing gain,
  with a limiter when the gain would push the peaks over the limit; the picture is copied untouched; then the file
  is measured again.
- Warn only (no automatic repair exists): a silent export, a loudness that cannot be measured, black frames where
  the timeline has a picture (sampled, the Self-Test's and the Publishing extension's test), text that could not be
  moved out of the button areas.
- Then the Watch pass (watch_pass.py, plan v2 Phase C; warn only): frozen pictures, stray and flash frames at
  cuts, caption contrast and reading speed, words cut in half at a cut (Whisper offline); a frame strip per cut
  ("<export name>.audit" beside the file). Its findings join "found" / "left" with a "fix" sentence each; its
  strip, time and notes are the record's "watch".
Not part of this audit: faces under captions, titles on black and graphics over each other need frames that vision
has looked at - the AI critic checks and fixes those when it plans (rules_engine.SELF_CHECKS). The content
policy's final check stays inside main_window.export_work; it removes a refused file and can never be overridden.

No Qt here: the window (main_window's export area) shows the results.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import time
import uuid

import proc_guard
import rules_engine

LOG_NAME = "export_audits.jsonl"
LOG_KEEP_BYTES = 2_000_000          # The log keeps its newest lines under about this size.
AUDITED_FORMATS = ("h264", "hevc", "mp3", "m4a")
SOUND_FORMATS = ("mp3", "m4a", "wav", "flac")
SILENT_LUFS = -70.0
BLACK_MAX = 24                      # self_test.BLACK_MAX: black when even the brightest pixel stays below this.
BLACK_SAMPLES = 24
FLASH_DARK = 24                     # A frame whose mean brightness (Y, 0-255) is under this is black ...
FLASH_PICTURE = 40                  # ... and a flash when the frames on both sides are at least this bright,
FLASH_MAX_FRAMES = 6                # in a run of at most this many frames (longer is a black beat or a stage).
MAX_GAIN_DB = 30.0
SOFT_RATIO = 0.25                   # The speaker's area this much less sharp than the same moment of the source ...
SOFT_SAMPLES = 2                    # ... in this many samples in a row is a blurred picture (a blur over the face);
SOFT_SOURCE_MIN = 40.0              # the source itself must be sharp there (Laplacian variance of the area).
SOFT_MAX_SAMPLES = 40               # At most this many moments a file (one every 3 s or more).
LIMITER_MARGIN_DB = 0.5             # The limiter works on samples; it sits this far under the true-peak limit.
GROUP_LABEL = "Export audit: text moved out of the platform buttons"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def problem(check: str, ident: str, text: str, *, repair: bool, at_ms=None, fix: str | None = None) -> dict:
    """One problem: ``repair`` True when the audit has an automatic repair for it; ``fix`` the owner's own way to
    correct it, when there is one (the Watch pass gives one with every finding)."""
    return {"id": ident, "check": check, "text": text, "repair": bool(repair),
            "at_ms": None if at_ms is None else int(at_ms), "fix": fix or None}


def empty_report(status: str = "passed", note: str = "") -> dict:
    return {"status": status, "found": [], "repaired": [], "left": [], "note": note, "error": ""}


# ----------------------------------------------------------------------------- the rules the audit reads
def audit_rules(rules=None) -> list:
    """The owner's effective rules when given (Vidu's rule store), else the starter rules with their values."""
    if rules is None:
        return [rules_engine.Rule.from_dict(item) for item in rules_engine.STARTER]
    return list(rules)


def _rule(rules, check: str):
    return next((rule for rule in rules if rule.active and rule.action.get("check") == check), None)


def loudness_target(rules, report: dict | None = None) -> dict | None:
    """{"target", "tolerance", "max_true_peak"} of the active loudness rule; None when the owner switched it off.
    With the export's own loudness report (``report``: media_engine.export_loudness_pass's, carried in the facts as
    "loudness"; plan v2 section 6.3 row 6) the export's target and true-peak limit are checked, with the rule's
    tolerance: an export brought to -16 LUFS for a podcast is not pushed back to -14."""
    rule = _rule(rules, "loudness")
    if rule is None:
        return None
    target = {"target": float(rule.action.get("target_lufs", -14.0)),
              "tolerance": float(rule.action.get("tolerance_lu", 1.0)),
              "max_true_peak": float(rule.action.get("max_true_peak", -1.0))}
    if (isinstance(report, dict) and report.get("way") not in (None, "none")
            and isinstance(report.get("target_lufs"), (int, float))):
        target["target"] = float(report["target_lufs"])
        if isinstance(report.get("true_peak_dbtp"), (int, float)):
            target["max_true_peak"] = float(report["true_peak_dbtp"])
    return target


def loudness_sentence(report: dict | None) -> str:
    """One line from the export's loudness pass for the status bar and the record: the loudness before and after,
    the target, the range and the true peak; "" without a report."""
    if not isinstance(report, dict) or not report.get("before"):
        return ""
    before, after = report["before"], report.get("after") or report["before"]
    target = float(report.get("target_lufs", 0.0))
    if report.get("way") == "silent":
        return f"Loudness target {target:g} LUFS: the export is silent, so its sound was left as it is."
    limited = ", limited on the peaks" if report.get("way") == "limited" else ""
    return (f"Loudness {float(before['integrated_lufs']):.1f} -> {float(after['integrated_lufs']):.1f} LUFS "
            f"(target {target:g}; range {float(after.get('loudness_range_lu', 0.0)):.1f} LU, true peak "
            f"{float(after.get('true_peak_dbtp', 0.0)):.1f} dBTP{limited}).")


def audited(settings: dict) -> bool:
    """Whether an export with these Export settings is audited (a delivery format, AUDITED_FORMATS)."""
    return str((settings or {}).get("codec") or "h264") in AUDITED_FORMATS


# ----------------------------------------------------------------------------- before the render: the project
def project_problems(project, rules) -> list[dict]:
    """Text in the platform button areas of a vertical sequence (nothing for a landscape one, or with the rule off)."""
    rule = _rule(rules, "safe_zones")
    if rule is None:
        return []
    found = []
    for finding in rules_engine.findings(project, [rule]):
        fixable = finding.key.startswith("zone:")
        found.append(problem("safe_zones", f"zone:{finding.key.split(':', 1)[1]}" if fixable else finding.key,
                             finding.text, repair=fixable, at_ms=finding.at_ms))
    return found


def project_report(project, rules) -> dict:
    """The project checks without a repair (a queued export: its project is frozen)."""
    found = project_problems(project, rules)
    report = empty_report("warn" if found else "passed")
    report.update(found=found, left=list(found))
    return report


def repair_project(editor, rules) -> dict:
    """The project checks, ONE repair round as ONE undo step (GROUP_LABEL), ONE recheck. The project changes only
    through that group; a repair that fails is taken back whole and its problems stay as warnings."""
    import command_catalog
    import command_layer
    from command_args import coerce
    found = project_problems(editor.project, rules)
    report = empty_report("warn" if found else "passed")
    report.update(found=found, left=list(found))
    if not any(item["repair"] for item in found) or getattr(editor, "_command_group", ""):
        return report
    rule = _rule(rules, "safe_zones")
    findings = [finding for finding in rules_engine.findings(editor.project, [rule]) if finding.key.startswith("zone:")]
    steps = rules_engine.fixes(editor.project, findings, rules, {})
    if not steps:
        return report
    command_catalog.install_commands()
    revision = editor.revision
    try:
        with command_layer.group(editor, GROUP_LABEL), command_layer.source(editor, "export_audit"):
            for step in steps:
                spec = command_layer.get(step["cmd"])
                getattr(editor, spec.method)(**coerce(spec, command_layer.validate(spec, step["args"])))
    except Exception as error:  # noqa: BLE001 - a repair that fails leaves the project as it was
        if editor.revision != revision:
            editor.discard_last_step()
        report["error"] = f"The text could not be moved out of the button areas: {error}"
        return report
    left = project_problems(editor.project, rules)
    moved = len(steps)
    report["repaired"] = [f"{moved} text{'s were' if moved != 1 else ' was'} moved out of the platform's button areas "
                          "(one undo step: Ctrl+Z puts them back)."]
    report["left"] = left
    report["status"] = "warn" if left else "repaired"
    return report


# ----------------------------------------------------------------------------- after the render: the file
def picture_spans(project) -> list[list[int]]:
    """The timeline spans where a visible, enabled picture clip is (self_test._covered's test)."""
    tracks = {track.id: track for track in project.tracks}
    spans = []
    for clip in project.clips:
        track = tracks.get(clip.track_id)
        if (track is not None and track.kind == "Video" and not track.hidden and clip.enabled
                and not clip.is_group and clip.duration_ms > 0):
            spans.append([int(clip.start_ms), int(clip.start_ms + clip.duration_ms)])
    return sorted(spans)


def source_spans(project) -> list[list]:
    """[timeline start, timeline end, file, source ms at the start, speed] of the moving video clips on the lowest
    video track that has some (the talk, the main footage): what the soft-picture check compares the file with."""
    order = [track.id for track in project.tracks if track.kind == "Video"]
    found: dict = {}
    for clip in project.clips:
        if clip.track_id not in order or clip.is_group or not clip.enabled or clip.duration_ms <= 0:
            continue
        try:
            source = project.source(clip.source_id)
        except (KeyError, ValueError):
            continue
        if getattr(source, "media_type", "") != "Video" or not getattr(source, "path", ""):
            continue
        speed = float(getattr(clip, "speed", 1.0) or 1.0)
        found.setdefault(clip.track_id, []).append([int(clip.start_ms), int(clip.start_ms + clip.duration_ms),
                                                    str(source.path), int(clip.in_ms), speed])
    lowest = next((track for track in order if track in found), None)
    return sorted(found[lowest]) if lowest else []


def facts_for(snapshot, settings: dict) -> dict:
    """What the file checks need, read from the export's frozen project on the window's thread: the format, the
    quality, the picture spans, where the export starts on the timeline and how long it is, and the Watch pass's
    part ("watch": the cuts, the sound cuts, the moving clips and the captions; watch_pass.watch_facts)."""
    settings = settings or {}
    start, length = 0, int(snapshot.duration_ms)
    if settings.get("range") == "in-out":
        start = int(snapshot.timeline_in_ms or 0)
        end = snapshot.timeline_out_ms if snapshot.timeline_out_ms is not None else snapshot.duration_ms
        length = max(0, int(end) - start)
    facts = {"codec": str(settings.get("codec") or "h264"), "quality": str(settings.get("quality") or "High"),
             "picture_spans": picture_spans(snapshot), "offset_ms": start, "duration_ms": length,
             "source_spans": source_spans(snapshot)}
    try:
        import watch_pass
        facts["watch"] = watch_pass.watch_facts(snapshot, start, length)
    except Exception as error:  # noqa: BLE001 - the Watch pass never stops an export; its record says why
        facts["watch_error"] = f"The Watch pass could not read the timeline: {error}"
    return facts


def sample_times(duration_ms: int, count: int = BLACK_SAMPLES) -> list[int]:
    """``count`` times spread evenly over the export, each in the middle of its slice (never the very first or last
    frame, where a fade from or to black is normal)."""
    if duration_ms <= 0:
        return []
    count = max(1, min(count, duration_ms // 250 or 1))
    return [int((index + 0.5) * duration_ms / count) for index in range(count)]


def brightest(path, at_ms: int) -> int:
    """The brightest grey value (0-255) of the file's frame at ``at_ms`` (a 64 px wide grey frame through FFmpeg).
    Raises ValueError when no frame comes back."""
    from media_engine import discover_tools
    ffmpeg, _ffprobe = discover_tools()
    arguments = [ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-ss", f"{max(0, at_ms) / 1000:.3f}",
                 "-i", str(path), "-frames:v", "1", "-vf", "scale=64:-2,format=gray", "-f", "rawvideo", "-"]
    completed = proc_guard.run(arguments, capture_output=True, timeout=60, creationflags=_NO_WINDOW)
    if completed.returncode or not completed.stdout:
        raise ValueError(completed.stderr.decode("utf-8", "replace").strip()[-200:] or "no frame came back")
    return max(completed.stdout)


def frame_brightness(path, *, cancel=None) -> list[tuple[float, float]]:
    """[(time s, mean brightness Y 0-255)] of every frame of a video file (decoded 64 px wide)."""
    import re
    from media_engine import discover_tools
    ffmpeg, _ffprobe = discover_tools()
    arguments = [ffmpeg, "-hide_banner", "-nostdin", "-i", str(path), "-map", "0:v:0", "-vf",
                 "scale=64:-2,signalstats,metadata=print:key=lavfi.signalstats.YAVG", "-f", "null", "-"]
    completed = proc_guard.run(arguments, capture_output=True, timeout=1800, creationflags=_NO_WINDOW)
    output = completed.stderr.decode("utf-8", "replace")
    times = [float(value) for value in re.findall(r"pts_time:([-\d.]+)", output)]
    values = [float(value) for value in re.findall(r"lavfi\.signalstats\.YAVG=([\d.]+)", output)]
    return list(zip(times, values))


def black_frames(path, *, cancel=None) -> list[float]:
    """The start times (s) of black flashes in a video file, every frame scanned (the owner, 18 Nov 2026: a renderer
    bug put 1-2 black frames at cuts and the 24 samples of the old check never met them): a run of at most
    FLASH_MAX_FRAMES frames darker than FLASH_DARK with a picture (FLASH_PICTURE or brighter) on both sides. A fade,
    a black beat at the start or the end and a long black stage are no flash."""
    frames = frame_brightness(path, cancel=cancel)
    found, index = [], 0
    while index < len(frames):
        if frames[index][1] >= FLASH_DARK:
            index += 1
            continue
        end = index
        while end < len(frames) and frames[end][1] < FLASH_DARK:
            end += 1
        if (0 < index and end < len(frames) and end - index <= FLASH_MAX_FRAMES
                and frames[index - 1][1] >= FLASH_PICTURE and frames[end][1] >= FLASH_PICTURE):
            found.append(round(frames[index][0], 3))
        index = end
    return found


def _clock(ms) -> str:
    seconds = max(0, int(ms or 0)) // 1000
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def _loudness_problems(measured: dict, target: dict) -> list[dict]:
    lufs, peak = float(measured.get("integrated_lufs", -999.0)), float(measured.get("peak_dbfs", -999.0))
    if lufs <= SILENT_LUFS:
        return [problem("loudness", "silent", "The export is silent (no measurable loudness). Check the track "
                        "mutes and the clip volumes.", repair=False)]
    found = []
    if abs(lufs - target["target"]) > target["tolerance"]:
        way = "quieter" if lufs < target["target"] else "louder"
        found.append(problem("loudness", "loudness", f"The sound measures {lufs:.1f} LUFS: "
                             f"{abs(lufs - target['target']):.1f} LU {way} than the {target['target']:g} LUFS target.",
                             repair=True))
    if peak > target["max_true_peak"] + 0.05:
        found.append(problem("loudness", "true_peak", f"The sound peaks at {peak:.1f} dBTP (at most "
                             f"{target['max_true_peak']:g} dBTP).", repair=True))
    return found


def _speaker_sharpness(path, at_ms: int, width: int = 270, height: int = 480) -> float | None:
    """How sharp the middle of the picture is at ``at_ms`` (the variance of a Laplacian over the head-and-shoulders
    area of a talk: the middle 60 % of the width, 17-69 % of the height of a vertical frame), None when no frame."""
    import numpy as np
    from media_engine import discover_tools
    ffmpeg, _probe = discover_tools()
    raw = proc_guard.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", f"{max(0, at_ms) / 1000:.3f}", "-i",
                          str(path), "-frames:v", "1", "-vf", f"scale={width}:{height},format=gray", "-f",
                          "rawvideo", "-"], capture_output=True, timeout=120, creationflags=_NO_WINDOW).stdout
    if len(raw) < width * height:
        return None
    image = np.frombuffer(raw[:width * height], dtype=np.uint8).reshape(height, width).astype(np.float64)
    area = image[int(height * 0.17):int(height * 0.69), int(width * 0.2):int(width * 0.8)]
    edges = (area[1:-1, 1:-1] * 4 - area[:-2, 1:-1] - area[2:, 1:-1] - area[1:-1, :-2] - area[1:-1, 2:])
    return float(edges.var())


def soft_picture(path, facts: dict, *, sharpness=None, cancel=None) -> list[tuple[int, int]]:
    """The stretches (file ms) where the exported picture is much softer than the same moment of its source: the
    speaker's area under SOFT_RATIO of the source's sharpness in SOFT_SAMPLES samples or more in a row, where the
    source itself is sharp - a blur over the face (18 Nov 2026: a background blur whose mask lost the speaker blurred
    his face from 0:19 to the end; the area measured 0.02 of the source there, 0.5-0.9 with a background blur or a
    punch-in). ``sharpness(path, at_ms)``: _speaker_sharpness."""
    from media_engine import RenderCancelled
    sharpness = sharpness or _speaker_sharpness
    spans, offset = facts.get("source_spans") or [], int(facts.get("offset_ms", 0) or 0)
    duration = int(facts.get("duration_ms", 0) or 0)
    if not spans or duration <= 0:
        return []
    every = max(3000, duration // SOFT_MAX_SAMPLES)
    runs, run = [], []
    for at_ms in range(every // 2, duration, every):
        if cancel is not None and cancel.is_set():
            raise RenderCancelled("Operation cancelled.")
        timeline = at_ms + offset
        span = next((item for item in spans if item[0] <= timeline < item[1]), None)
        low = None
        if span is not None:
            try:
                original = sharpness(span[2], int(span[3] + (timeline - span[0]) * span[4]))
                made = sharpness(path, at_ms)
            except (OSError, ValueError, subprocess.SubprocessError):
                original = made = None
            low = (original is not None and made is not None and original >= SOFT_SOURCE_MIN
                   and made < SOFT_RATIO * original)
        if low:
            run.append(at_ms)
        else:
            if len(run) >= SOFT_SAMPLES:
                runs.append((run[0], run[-1]))
            run = []
    if len(run) >= SOFT_SAMPLES:
        runs.append((run[0], run[-1]))
    return runs


def file_problems(path, facts: dict, rules, *, measure=None, sample=None,
                  checks=("loudness", "black_frames", "soft_picture"), cancel=None,
                  sharpness=None) -> tuple[list[dict], dict | None]:
    """(the problems of the exported file, the loudness measurement or None). ``measure(path)`` -> a dict with
    integrated_lufs and peak_dbfs (media_engine.analyze_loudness); ``sample(path, at_ms)`` -> the brightest pixel."""
    from media_engine import MediaError, RenderCancelled
    found, measured = [], None
    target = loudness_target(rules, (facts or {}).get("loudness"))
    if "loudness" in checks and target is not None:
        if measure is None:
            from media_engine import analyze_loudness as measure
        try:
            measured = measure(path)
        except ValueError as error:
            if "no audio" not in str(error).lower():
                found.append(problem("loudness", "loudness_unmeasured", f"The loudness could not be measured "
                                     f"({error}).", repair=False))
        except RenderCancelled:
            raise
        except (MediaError, OSError, subprocess.SubprocessError) as error:
            found.append(problem("loudness", "loudness_unmeasured", f"The loudness could not be measured ({error}).",
                                 repair=False))
        else:
            found += _loudness_problems(measured, target)
    codec = facts.get("codec", "h264")
    if "black_frames" in checks and codec not in SOUND_FORMATS and facts.get("picture_spans"):
        sample = sample or brightest
        spans, offset = facts["picture_spans"], int(facts.get("offset_ms", 0) or 0)
        for at_ms in sample_times(int(facts.get("duration_ms", 0) or 0)):
            if cancel is not None and cancel.is_set():
                raise RenderCancelled("Operation cancelled.")
            timeline_ms = at_ms + offset
            if not any(start <= timeline_ms < end for start, end in spans):
                continue
            try:
                value = int(sample(path, at_ms))
            except (ValueError, OSError, subprocess.SubprocessError):
                continue
            if value < BLACK_MAX:
                found.append(problem("black_frames", f"black:{timeline_ms}", f"The export is black at "
                                     f"{_clock(timeline_ms)} where the timeline has a picture (a gap, a hidden clip, "
                                     "or an effect that turns it black).", repair=False, at_ms=timeline_ms))
        if sample is brightest:  # The whole file, frame by frame: a flash of one frame at a cut is found too.
            try:
                flashes = black_frames(path, cancel=cancel)
            except (OSError, subprocess.SubprocessError):
                flashes = []
            for at_s in flashes:
                timeline_ms = int(at_s * 1000) + offset
                found.append(problem("black_frames", f"flash:{timeline_ms}", f"A black flash at "
                                     f"{_clock(timeline_ms)} ({timeline_ms / 1000:.2f} s): the picture drops to black "
                                     "for a frame or two.", repair=False, at_ms=timeline_ms))
    if "soft_picture" in checks and codec not in SOUND_FORMATS and facts.get("source_spans"):
        try:
            softs = soft_picture(path, facts, sharpness=sharpness, cancel=cancel)
        except (OSError, subprocess.SubprocessError):
            softs = []
        offset = int(facts.get("offset_ms", 0) or 0)
        for start, end in softs:
            found.append(problem("soft_picture", f"soft:{start + offset}", f"The picture is blurred from "
                                 f"{_clock(start + offset)} to {_clock(end + offset)} where the original video is "
                                 "sharp: a blur or an effect covers the speaker.", repair=False,
                                 at_ms=start + offset))
    return found, measured


def _audio_arguments(facts: dict) -> list[str]:
    """The sound encoding the export itself used (media_engine.render_project's choice for the format)."""
    from media_engine import EXPORT_PRESETS, SOUND_EXPORTS
    codec = facts.get("codec", "h264")
    if codec in SOUND_EXPORTS:
        return list(SOUND_EXPORTS[codec]["args"])
    if codec in ("prores4444", "prores422hq"):
        return ["-c:a", "pcm_s16le"]
    preset = EXPORT_PRESETS.get(facts.get("quality", "High")) or EXPORT_PRESETS["High"]
    return ["-c:a", "aac", "-b:a", preset["audio_bitrate"]]


def loudness_filter(measured: dict, target: dict) -> tuple[str, float]:
    """(the FFmpeg audio filter that brings the sound to the target, the gain in dB): the missing gain, then a
    limiter only when the peaks would pass the true-peak limit."""
    lufs, peak = float(measured["integrated_lufs"]), float(measured.get("peak_dbfs", -999.0))
    gain = max(-MAX_GAIN_DB, min(MAX_GAIN_DB, target["target"] - lufs))
    chain = [f"volume={gain:.2f}dB"]
    if peak + gain > target["max_true_peak"]:
        limit = 10 ** ((target["max_true_peak"] - LIMITER_MARGIN_DB) / 20)
        chain.append(f"alimiter=limit={max(0.0625, min(1.0, limit)):.4f}:level=false:latency=true")
    return ",".join(chain), gain


def _run(arguments: list[str], cancel=None, timeout: float = 1800.0) -> None:
    from media_engine import MediaError, RenderCancelled
    process = proc_guard.popen(arguments, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                               creationflags=_NO_WINDOW)
    deadline = time.monotonic() + timeout
    while True:
        try:
            _out, error = process.communicate(timeout=0.25)
            break
        except subprocess.TimeoutExpired:
            if (cancel is not None and cancel.is_set()) or time.monotonic() > deadline:
                process.kill()
                process.communicate()
                if cancel is not None and cancel.is_set():
                    raise RenderCancelled("Operation cancelled.") from None
                raise MediaError("The sound repair took too long and was stopped.") from None
    if process.returncode:
        raise MediaError((error or b"").decode("utf-8", "replace").strip()[-300:] or "FFmpeg failed")


def repair_loudness(path, facts: dict, measured: dict, target: dict, *, cancel=None) -> str:
    """The file's sound brought to the target in place: the picture copied untouched, the sound encoded again the
    way the export encoded it, written beside the file, then put in its place. Returns the sentence for the owner;
    raises MediaError (the file is unchanged) when FFmpeg fails."""
    from media_engine import discover_tools
    path = Path(path)
    ffmpeg, _ffprobe = discover_tools()
    chain, gain = loudness_filter(measured, target)
    temporary = path.with_name(f"{path.stem}.audit-repair{path.suffix}")
    wav = ["-f", "wav"] if path.suffix.lower() == ".wav" else []
    faststart = ["-movflags", "+faststart"] if path.suffix.lower() in (".mp4", ".mov", ".m4a") else []
    arguments = [ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-y", *wav, "-i", str(path),
                 "-map", "0:v?", "-map", "0:a:0", "-map_metadata", "0", "-c:v", "copy", "-af", chain,
                 *_audio_arguments(facts), "-ar", "48000", "-ac", "2", *faststart, str(temporary)]
    seconds = int(facts.get("duration_ms", 0) or 0) / 1000
    try:
        _run(arguments, cancel, timeout=max(600.0, 2 * seconds))
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    way = "raised" if gain >= 0 else "lowered"
    limited = " with a limiter on the peaks" if "alimiter" in chain else ""
    return (f"The sound was {way} by {abs(gain):.1f} dB{limited} (it measured "
            f"{float(measured['integrated_lufs']):.1f} LUFS; the target is {target['target']:g} LUFS).")


def audit_file(path, facts: dict, rules, *, measure=None, sample=None, cancel=None, speech=None) -> dict:
    """The file checks, ONE repair round (the loudness, when it is off and measurable), ONE recheck of what the
    repair touched (the picture is copied untouched, so its results stand), then the Watch pass (watch_pass.run:
    warnings only) when ``facts`` carry its part. A file that is not there (nothing was written) or a format that
    is not audited is "not_checked". ``speech``: the Watch pass's speech model (None: found; False: not used)."""
    if not audited(facts):
        return empty_report("not_checked", "An intermediate for other editors (ProRes, WAV, FLAC) is left exactly "
                                           "as rendered.")
    if not path or not Path(path).is_file():
        return empty_report("not_checked", "No file was written.")
    report = _checked_and_repaired(path, facts, rules, measure=measure, sample=sample, cancel=cancel)
    if isinstance(facts.get("loudness"), dict) and facts["loudness"].get("before"):
        report["loudness"] = dict(facts["loudness"])  # The export's own loudness pass: its before / after report.
    _watch(report, path, facts, rules, cancel=cancel, speech=speech)
    return report


def _checked_and_repaired(path, facts: dict, rules, *, measure, sample, cancel) -> dict:
    found, measured = file_problems(path, facts, rules, measure=measure, sample=sample, cancel=cancel)
    report = empty_report("warn" if found else "passed")
    report.update(found=found, left=list(found))
    target = loudness_target(rules, facts.get("loudness"))
    if measured is None or target is None or not any(item["repair"] for item in found):
        return report
    from media_engine import MediaError, RenderCancelled
    try:
        report["repaired"].append(repair_loudness(path, facts, measured, target, cancel=cancel))
    except RenderCancelled:
        raise
    except (MediaError, OSError, subprocess.SubprocessError) as error:
        report["error"] = f"The sound could not be repaired: {error}"
        return report
    again, _measured = file_problems(path, facts, rules, measure=measure, checks=("loudness",), cancel=cancel)
    report["left"] = [item for item in found if item["check"] != "loudness"] + again
    report["status"] = "warn" if report["left"] else "repaired"
    return report


def _watch(report: dict, path, facts: dict, rules, *, cancel=None, speech=None) -> None:
    """The Watch pass after the checks above (on the repaired file): its findings are warnings (found and left),
    its frame strip, time and notes go in report["watch"] and so in the record. A failing pass never stops the
    audit: its error is noted in the record."""
    if facts.get("watch_error"):
        report["watch"] = {"error": facts["watch_error"]}
        return
    if not facts.get("watch"):
        return
    import watch_pass
    from media_engine import RenderCancelled
    try:
        watched = watch_pass.run(path, facts, rules, cancel=cancel, speech=speech)
    except RenderCancelled:
        raise
    except Exception as error:  # noqa: BLE001 - the Watch pass only warns; it never fails the export
        import logging
        logging.getLogger("cutroom").warning("The Watch pass failed: %s", error, exc_info=True)
        report["watch"] = {"error": f"The Watch pass failed: {error}"}
        return
    found = watched.pop("found")
    report["found"] += found
    report["left"] += found
    report["watch"] = watched
    if found:
        report["status"] = "warn"


def combine(before: dict | None, after: dict | None) -> dict:
    """The project part (before the render) and the file part (after it) as one report."""
    parts = [part for part in (before, after) if part]
    if not parts:
        return empty_report("not_checked")
    report = empty_report()
    for part in parts:
        for key in ("found", "repaired", "left"):
            report[key] += list(part.get(key) or [])
        report["error"] = "; ".join(text for text in (report["error"], part.get("error", "")) if text)
        report["note"] = report["note"] or part.get("note", "")
        if part.get("watch"):
            report["watch"] = part["watch"]
        if part.get("loudness"):
            report["loudness"] = part["loudness"]
    if all(part.get("status") == "not_checked" for part in parts):
        report["status"] = "not_checked"
    else:
        report["status"] = "warn" if report["left"] else "repaired" if report["repaired"] else "passed"
    return report


def summary(report: dict | None) -> str:
    """One plain line for the status bar (with where the Watch pass put its frame strip, when it made one)."""
    if not report or report.get("status") in (None, "not_checked"):
        return ""
    watch = report.get("watch") or {}
    strip = (f" The frame strip of {len(watch['strip'])} cut(s) is in \"{Path(watch['folder']).name}\"."
             if watch.get("strip") and watch.get("folder") else "")
    loudness = loudness_sentence(report.get("loudness"))
    words = [loudness] if loudness else []
    if report.get("status") == "passed":
        return " ".join(words + ["The export audit found nothing to fix."]) + strip
    if report.get("repaired"):
        words.append("The export audit repaired: " + " ".join(report["repaired"]))
    left = report.get("left") or []
    if left:
        words.append(f"{len(left)} problem(s) remain: {left[0]['text']}")
    return " ".join(words) + strip


# ----------------------------------------------------------------------------- the record
class AuditLog:
    """<data>/export_audits.jsonl: one line per audited export ({"id", "time", "project_id", "project", "sequence",
    "file", "source", "status", "found", "repaired", "left", "error"}, and "watch" when the Watch pass ran: its
    frame strip, folder, time, budget, what it checked and its notes) and one per answer to a warning
    ({"answer_to", "time", "answer": "anyway" / "deleted", "by": "owner", "ids": the problems kept}). records()
    joins them: an export kept anyway carries "override"."""

    def __init__(self, data_dir):
        self.path = Path(data_dir) / LOG_NAME

    def _append(self, line: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")
        try:
            if self.path.stat().st_size > LOG_KEEP_BYTES:
                lines = self.path.read_text(encoding="utf-8").splitlines(keepends=True)
                temporary = self.path.with_suffix(".tmp")
                temporary.write_text("".join(lines[len(lines) // 2:]), encoding="utf-8")
                os.replace(temporary, self.path)
        except OSError:
            pass

    def add(self, report: dict, *, project, file, source: str) -> dict:
        record = {"id": uuid.uuid4().hex, "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                  "project_id": getattr(project, "id", ""), "project": getattr(project, "name", ""),
                  "sequence": getattr(project, "sequence_name", ""), "file": str(file), "source": source,
                  **{key: report.get(key) for key in ("status", "found", "repaired", "left", "error")}}
        if report.get("watch"):
            record["watch"] = report["watch"]
        if report.get("loudness"):
            record["loudness"] = report["loudness"]  # The export's loudness pass: target, before, after, the way.
        self._append(record)
        return record

    def answer(self, record: dict, answer: str) -> dict:
        """The owner's answer to a warning: "anyway" (keep the export: the recorded override) or "deleted"."""
        if answer not in ("anyway", "deleted"):
            raise ValueError("The answer is 'anyway' or 'deleted'.")
        line = {"answer_to": record["id"], "time": time.strftime("%Y-%m-%d %H:%M:%S"), "answer": answer,
                "by": "owner", "ids": [item["id"] for item in record.get("left") or []]}
        self._append(line)
        return line

    def records(self) -> list[dict]:
        if not self.path.is_file():
            return []
        records, answers = [], {}
        for text in self.path.read_text(encoding="utf-8").splitlines():
            try:
                line = json.loads(text)
            except ValueError:
                continue
            if "answer_to" in line:
                answers[line["answer_to"]] = line
            elif "id" in line:
                records.append(line)
        for record in records:
            answer = answers.get(record["id"])
            if answer is not None:
                record["answer"] = answer["answer"]
                if answer["answer"] == "anyway":
                    record["override"] = {"by": answer["by"], "time": answer["time"], "ids": answer["ids"]}
        return records


__all__ = ["AUDITED_FORMATS", "AuditLog", "GROUP_LABEL", "LOG_NAME", "audit_file", "audit_rules", "audited",
           "brightest", "combine", "facts_for", "file_problems", "loudness_filter", "loudness_sentence",
           "loudness_target", "picture_spans", "problem", "project_problems", "project_report", "repair_loudness",
           "repair_project", "sample_times", "summary"]
