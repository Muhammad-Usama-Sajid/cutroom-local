"""Module 7 — Learn from References: measurable, versioned style profiles.

A style profile is a small, explainable set of MEASURED numbers, never an
opaque model: cut rhythm (cuts per minute), shot-length distribution
(mean/median/p10/p90/spread), and, when learned from a timeline, how often
transitions, speed changes, colour tools and audio tools are used. Profiles
can be learned from a finished reference video (scene-change analysis) or
from an edited timeline, are stored as numbered versions, can be rolled back,
and every learning/comparison/rollback is written to a visible decision log.

Comparison produces plain suggestions with the numbers behind them; it never
edits the project by itself. Claims are limited to what is measured: shot
detection uses FFmpeg's luma-based scene score: it can miss soft cuts and
hard cuts between shots of nearly equal brightness, and can split flashes.

Owner's decisions of 12 November 2026: one style is learned from 10-15 reference videos (up to 25; fewer is
allowed with a plain note), optional pictures (their look: colours, brightness, framing - measured on this PC) and
optional written instructions (P07, P09) - learn_references. The written notes win over what the videos show and are
given to Auto Edit first (P08, planner_text). A saved style never changes by itself: edits become a new version, and
Save as Style makes a new style (P10, save_as_style). Packages: style_package.py (P11). Every measurement here runs
on this PC (Q18).
"""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import statistics
import tempfile

FORMAT = "cutroom-local-style-profiles"
VERSION = 1
MAX_VERSIONS = 50
MAX_LOG = 500


def _stats(lengths_ms):
    values = sorted(v for v in lengths_ms if v > 0)
    if not values:
        return {"count": 0}
    def pct(q):
        return values[min(len(values) - 1, max(0, round(q * (len(values) - 1))))]
    return {"count": len(values), "mean_ms": round(statistics.fmean(values)), "median_ms": round(statistics.median(values)),
            "p10_ms": pct(.1), "p90_ms": pct(.9),
            "spread": round(statistics.pstdev(values) / statistics.fmean(values), 3) if len(values) > 1 else 0.0}


def _rhythm(shot_lengths_ms, duration_ms):
    minutes = max(duration_ms, 1) / 60000
    return {"duration_ms": int(duration_ms), "cuts_per_minute": round(max(0, len(shot_lengths_ms) - 1) / minutes, 2),
            "shots": _stats(shot_lengths_ms), "shot_lengths_ms": [int(v) for v in shot_lengths_ms][:5000]}


def combine(profiles, *, source="library"):
    """One creator profile pooled from many per-video profiles.

    Shot lengths and durations are pooled (each video weighted by its shots);
    "consistency" is the spread of per-video median shot lengths (0 = every
    video cut the same way).
    """
    profiles = [p for p in profiles if p.get("shots", {}).get("count")]
    if not profiles:
        raise ValueError("None of the videos produced measurable shots.")
    lengths = [v for p in profiles for v in p.get("shot_lengths_ms", [])]
    duration = sum(p["duration_ms"] for p in profiles)
    cuts = sum(max(0, p["shots"]["count"] - 1) for p in profiles)
    medians = [p["shots"]["median_ms"] for p in profiles]
    combined = {"kind": "creator_library", "source": source, "videos": len(profiles), **_rhythm(lengths, duration)}
    combined["cuts_per_minute"] = round(cuts / max(duration / 60000, 1e-9), 2)
    combined["consistency"] = round(statistics.pstdev(medians) / statistics.fmean(medians), 3) if len(medians) > 1 else 0.0
    combined["per_video"] = [{"source": p.get("source"), "median_ms": p["shots"]["median_ms"],
                              "cuts_per_minute": p["cuts_per_minute"]} for p in profiles]
    return combined


VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".avi", ".m4v", ".webm", ".mts", ".m2ts", ".ogv"}
PICTURE_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}
_BAD_NAME_CHARS = '<>:"/' + chr(92) + '|?*'

# Owner's decisions P07 / P09: a style from 10-15 reference videos (up to 25; fewer is allowed, with a note), optional
# pictures (a look: colours and framing) and optional written instructions.
STEADY_VIDEOS = (10, 15)
MAX_REFERENCE_VIDEOS = 25
MAX_REFERENCE_PICTURES = 50


def reference_note(videos: int) -> str:
    """The plain note about how many videos a style was learned from ("" when 10 or more)."""
    if videos >= STEADY_VIDEOS[0]:
        return ""
    return (f"Learned from {videos} video{'s' if videos != 1 else ''}. {STEADY_VIDEOS[0]}-{STEADY_VIDEOS[1]} videos "
            "give a steadier style; you can learn again with more at any time (a new version).")


def _cancelled(cancel_event) -> None:
    if cancel_event is not None and cancel_event.is_set():
        from media_engine import RenderCancelled
        raise RenderCancelled("Learning cancelled.")


def _unique(name: str, taken) -> str:
    if name not in taken:
        return name
    stem, suffix = Path(name).stem, Path(name).suffix
    number = 2
    while f"{stem} ({number}){suffix}" in taken:
        number += 1
    return f"{stem} ({number}){suffix}"


def video_words(profile: dict) -> str:
    """What was measured in one reference video, in one line."""
    shots = profile.get("shots", {})
    if not shots.get("count"):
        return "no shots could be measured"
    return (f"{shots['count']} shots in {profile.get('duration_ms', 0) / 60000:.1f} min, "
            f"{profile.get('cuts_per_minute', 0):.1f} cuts a minute, typical shot {shots['median_ms'] / 1000:.1f} s")


def learn_references(videos, pictures=(), cancel_event=None, progress=None) -> dict:
    """Measure many reference videos (and pictures) for ONE style, each separately, on this PC (worker thread).

    ``progress(percent, words)`` says which file is measured and what was found. One unreadable file does not stop
    the rest; Cancel stops between files (and inside a video's decoding). Returns {"per_video": {file name:
    profile}, "failures": {file name: reason}, "looks": {file name: look}, "picture_failures": {...},
    "report": [{"file", "kind", "ok", "measured"}]} - file names only, never a folder path."""
    videos, pictures = [Path(v) for v in videos], [Path(p) for p in pictures]
    if len(videos) > MAX_REFERENCE_VIDEOS:
        raise ValueError(f"A style takes at most {MAX_REFERENCE_VIDEOS} reference videos ({len(videos)} were "
                         "chosen).")
    if len(pictures) > MAX_REFERENCE_PICTURES:
        raise ValueError(f"A style takes at most {MAX_REFERENCE_PICTURES} pictures ({len(pictures)} were chosen).")
    if not videos:
        raise ValueError("Choose at least one reference video.")
    result = {"per_video": {}, "failures": {}, "looks": {}, "picture_failures": {}, "report": []}
    total = len(videos) + len(pictures)
    for index, path in enumerate(videos + pictures):
        _cancelled(cancel_event)
        is_video = index < len(videos)
        taken = set(result["per_video"]) | set(result["failures"]) if is_video else \
            set(result["looks"]) | set(result["picture_failures"])
        name = _unique(path.name, taken)
        kind = "video" if is_video else "picture"
        try:
            if is_video:
                measured = profile_from_video(path, cancel_event)
                measured["source"] = name
                result["per_video"][name] = measured
                words = video_words(measured)
            else:
                measured = measure_picture(path)
                measured["source"] = name
                result["looks"][name] = measured
                words = look_words(measured, heading=False)
            result["report"].append({"file": name, "kind": kind, "ok": True, "measured": words})
        except Exception as error:  # One unreadable file must not stop the rest.
            from media_engine import RenderCancelled
            if isinstance(error, (RenderCancelled, InterruptedError)):
                raise
            reason = str(error)[:200] or type(error).__name__
            result["failures" if is_video else "picture_failures"][name] = reason
            words = f"could not be read: {reason}"
            result["report"].append({"file": name, "kind": kind, "ok": False, "measured": words})
        if progress:
            label = (f"Video {index + 1} of {len(videos)}" if is_video
                     else f"Picture {index - len(videos) + 1} of {len(pictures)}")
            progress(round((index + 1) * 100 / total), f"{label} ({name}): {words}.")
    return result


def learn_folder(folder, cancel_event=None, progress=None):
    """Decode every video in a folder separately (worker thread); at most MAX_REFERENCE_VIDEOS (the first by name -
    the rest are reported as not used). Returns ({file name: profile}, {file name: reason})."""
    videos = sorted(p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() in VIDEO_SUFFIXES)
    if not videos:
        raise ValueError("The folder contains no video files.")
    used, left = videos[:MAX_REFERENCE_VIDEOS], videos[MAX_REFERENCE_VIDEOS:]
    result = learn_references(used, (), cancel_event, progress)
    failures = dict(result["failures"])
    for video in left:
        failures[video.name] = f"not used: a style takes at most {MAX_REFERENCE_VIDEOS} videos"
    return result["per_video"], failures


# ----------------------------------------------------------------------------- the look of reference pictures
def measure_picture(path) -> dict:
    """The look of one reference picture, measured on this PC: its shape, brightness, contrast, colour strength,
    warmth, main colours (palette) and where its detail sits (framing). Raises ValueError for a file that is not a
    picture."""
    import cv2
    import numpy as np
    data = np.fromfile(str(path), dtype=np.uint8)
    image = cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None
    if image is None:
        raise ValueError("Not a picture Cutroom can read.")
    height, width = image.shape[:2]
    scale = 160 / max(height, width)
    if scale < 1:
        image = cv2.resize(image, (max(1, round(width * scale)), max(1, round(height * scale))),
                           interpolation=cv2.INTER_AREA)
    lightness = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)[..., 0].astype(np.float32) / 255
    saturation = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)[..., 1].astype(np.float32) / 255
    rgb = image[..., ::-1].reshape(-1, 3).astype(np.int32)
    bins = (rgb[:, 0] // 64) * 16 + (rgb[:, 1] // 64) * 4 + rgb[:, 2] // 64
    counts = np.bincount(bins, minlength=64)
    palette = []
    for bin_index in np.argsort(-counts, kind="stable")[:6]:
        share = counts[bin_index] / len(bins)
        if share < 0.03:
            break
        mean = rgb[bins == bin_index].mean(axis=0)
        palette.append({"color": "#{:02x}{:02x}{:02x}".format(*(int(round(v)) for v in mean)),
                        "share": round(float(share), 3)})
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    energy = np.abs(cv2.Sobel(gray, cv2.CV_32F, 1, 0)) + np.abs(cv2.Sobel(gray, cv2.CV_32F, 0, 1))
    total = float(energy.sum())
    if total > 1e-6:
        rows, cols = np.indices(energy.shape)
        centre_x = float((energy * cols).sum() / total / max(1, energy.shape[1] - 1))
        centre_y = float((energy * rows).sum() / total / max(1, energy.shape[0] - 1))
    else:
        centre_x = centre_y = 0.5
    ratio = width / height
    return {"kind": "picture", "width": int(width), "height": int(height),
            "orientation": "vertical" if ratio < 0.9 else "landscape" if ratio > 1.1 else "square",
            "brightness": round(float(lightness.mean()) * 100, 1),
            "contrast": round(float(lightness.std()) * 100, 1),
            "saturation": round(float(saturation.mean()) * 100, 1),
            "warmth": round(float((rgb[:, 0] - rgb[:, 2]).mean()) / 255 * 100, 1),
            "palette": palette, "detail_x": round(centre_x, 3), "detail_y": round(centre_y, 3)}


def combine_looks(looks) -> dict:
    """One look from many pictures: the averages, the most common shape and the main colours of all of them."""
    looks = [look for look in looks if isinstance(look, dict) and "brightness" in look]
    if not looks:
        raise ValueError("None of the pictures could be measured.")
    def mean(key):
        return round(statistics.fmean(float(look[key]) for look in looks), 1)
    shapes = [look["orientation"] for look in looks]
    pooled: dict[str, list] = {}
    for look in looks:
        for entry in look.get("palette", []):
            colour = entry["color"]
            key = "".join(str(int(colour[i:i + 2], 16) // 64) for i in (1, 3, 5))
            pooled.setdefault(key, []).append((colour, entry["share"] / len(looks)))
    palette = sorted(({"color": max(items, key=lambda item: item[1])[0],
                       "share": round(sum(share for _colour, share in items), 3)} for items in pooled.values()),
                     key=lambda entry: -entry["share"])[:6]
    return {"kind": "look", "pictures": len(looks), "orientation": max(set(shapes), key=shapes.count),
            "brightness": mean("brightness"), "contrast": mean("contrast"), "saturation": mean("saturation"),
            "warmth": mean("warmth"), "palette": palette,
            "detail_x": round(statistics.fmean(look["detail_x"] for look in looks), 3),
            "detail_y": round(statistics.fmean(look["detail_y"] for look in looks), 3)}


def look_words(look: dict, *, heading: bool = True) -> str:
    """A look in plain words (the Learn panel, the report, and what Auto Edit is told)."""
    def level(value, low, high, words):
        return words[0] if value < low else words[2] if value > high else words[1]
    x = level(look.get("detail_x", .5), .42, .58, ("left", "centre", "right"))
    y = level(look.get("detail_y", .5), .42, .58, ("upper part", "middle", "lower part"))
    parts = [
        (f"{look.get('orientation', '?')} pictures" if look.get("pictures", 1) > 1
         else f"a {look.get('orientation', '?')} picture"),
        level(look.get("brightness", 50), 35, 65, ("dark", "medium brightness", "bright")),
        level(look.get("contrast", 20), 15, 28, ("soft contrast", "normal contrast", "strong contrast")),
        level(look.get("saturation", 30), 20, 45, ("muted colours", "natural colours", "strong colours")),
        level(look.get("warmth", 0), -6, 6, ("cool", "neutral", "warm")),
    ]
    colours = ", ".join(f"{entry['color']} {entry['share']:.0%}" for entry in look.get("palette", [])[:5])
    text = "; ".join(parts) + (f"; main colours {colours}" if colours else "") + \
        f"; the detail sits {'in the centre' if x == 'centre' else 'on the ' + x}, {y}"
    if heading:
        count = look.get("pictures", 1)
        return f"The look of the reference picture{'s' if count != 1 else ''} ({count}): {text}."
    return text


def profile_from_cuts(cuts_ms, duration_ms, *, source="video"):
    """Profile from cut positions (ms) inside a reference of known duration."""
    edges = [0, *sorted(c for c in cuts_ms if 0 < c < duration_ms), duration_ms]
    lengths = [b - a for a, b in zip(edges, edges[1:]) if b > a]
    return {"kind": "reference_video", "source": source, **_rhythm(lengths, duration_ms)}


def profile_from_video(path, cancel_event=None, threshold=0.2):
    """Learn cut rhythm from a finished video (worker thread).

    Threshold 0.2 (Auto Edit keeps 0.29): the evaluation harness showed a hard
    cut between similar-luma colours scoring 0.25, which 0.29 missed.
    """
    from media_engine import probe_media
    from planner import scene_changes
    duration = probe_media(path).duration_ms
    # Every real cut counts (min_shot_ms=0: the planner's 400 ms minimum shot is for cutting Shorts and merged a
    # fast reference's short shots in pairs); the flash filter stays, so a flash frame or a dissolve is not a shot.
    cuts = scene_changes(path, cancel_event, threshold=threshold, limit=None, min_shot_ms=0)
    return profile_from_cuts(cuts, duration, source=Path(path).name)


def profile_from_project(project):
    """Learn rhythm and tool usage from an edited timeline."""
    video = {t.id for t in project.tracks if t.kind == "Video"}
    pictures = sorted((c for c in project.clips if c.track_id in video and not c.is_group and not c.parent_id),
                      key=lambda c: c.start_ms)
    # Shot = a visible span between picture cut points across all video tracks.
    points = sorted({0, project.duration_ms, *(c.start_ms for c in pictures), *(c.end_ms for c in pictures)})
    lengths = [b - a for a, b in zip(points, points[1:])
               if any(c.start_ms <= a and b <= c.end_ms for c in pictures)]
    effects = [e for c in pictures for e in c.effects if e.enabled]
    fades_in = sum(1 for e in effects if e.kind == "transform" and (k := e.keyframes.get("opacity")) and k[0].value == 0)
    used = max(1, len(pictures))
    return {"kind": "timeline", "source": project.name, **_rhythm(lengths, project.duration_ms),
            "usage": {"transitions_per_cut": round(fades_in / max(1, len(lengths) - 1), 3),
                      "speed_changed_share": round(sum(1 for c in pictures if getattr(c, "speed", 1.0) != 1.0) / used, 3),
                      "color_effect_share": round(sum(1 for c in pictures if any(e.kind in ("color", "lut") for e in c.effects)) / used, 3),
                      "audio_cleanup_share": round(sum(1 for c in project.clips if getattr(c, "audio_processing", None)) / max(1, len(project.clips)), 3),
                      "ducking_tracks": sum(1 for t in project.tracks if getattr(t, "duck_ratio", 0))}}


def compare(profile, project):
    """Plain, numeric suggestions for the timeline against a profile (no edits)."""
    current = profile_from_project(project)
    findings = []
    target, mine = profile.get("shots", {}), current.get("shots", {})
    if target.get("count") and mine.get("count"):
        ratio = mine["median_ms"] / max(1, target["median_ms"])
        verdict = ("close to the reference" if .8 <= ratio <= 1.25 else
                   "longer than the reference - consider tighter cuts" if ratio > 1.25 else
                   "shorter than the reference - consider letting shots breathe")
        findings.append({"metric": "median shot length", "reference": target["median_ms"], "timeline": mine["median_ms"],
                         "message": f"Median shot {mine['median_ms'] / 1000:.1f} s vs reference {target['median_ms'] / 1000:.1f} s: {verdict}."})
        findings.append({"metric": "cuts per minute", "reference": profile.get("cuts_per_minute"),
                         "timeline": current["cuts_per_minute"],
                         "message": f"{current['cuts_per_minute']:.1f} cuts/min vs reference {profile.get('cuts_per_minute', 0):.1f}."})
        if target.get("spread") is not None and mine.get("spread") is not None:
            findings.append({"metric": "rhythm variety", "reference": target["spread"], "timeline": mine["spread"],
                             "message": (f"Shot-length variety {mine['spread']:.2f} vs reference {target['spread']:.2f} "
                                         "(higher = more mixed short and long shots).")})
    for key, label in (("transitions_per_cut", "transitions per cut"), ("color_effect_share", "clips with colour work"),
                       ("audio_cleanup_share", "clips with audio cleanup")):
        if key in profile.get("usage", {}):
            findings.append({"metric": label, "reference": profile["usage"][key], "timeline": current["usage"][key],
                             "message": f"{label.capitalize()}: {current['usage'][key]:.0%} vs reference {profile['usage'][key]:.0%}."})
    if not findings:
        findings.append({"metric": "none", "message": "Not enough shots on the timeline or in the profile to compare."})
    return findings


# ----------------------------------------------------------------------------- AI in style learning (Q18)
STYLE_TASK = "style"  # The AI task "read the written instructions into settings" (ai_providers.AISettings)


def learning_side(mode: str) -> str:
    """Where style learning's AI request runs for a video in ``mode`` (ai_budget.routed_side): "paid" only in Paid
    mode; Local and Mixed read the notes on this PC (in Mixed only the heavy thinking - plans, vision, ranking - is
    paid). The measurements of videos and pictures never use an AI and always stay on this PC."""
    from ai_budget import routed_side
    return routed_side(STYLE_TASK, mode)


def read_instructions(provider, notes: str) -> dict:
    """Ask ``provider`` which Style DNA settings the written notes set (worker thread). Only the notes and the
    settings' names leave this PC - never a measurement (style_dna.instructions_request)."""
    from style_dna import instructions_request
    if not (notes or "").strip():
        raise ValueError("Write notes for the style first.")
    system, prompt, schema = instructions_request(notes)
    return provider.complete_json(system, prompt, schema, name="style")


class StyleProfileStore:
    """Versioned profiles + decision log in <data_dir>/style_profiles/profiles.json."""

    def __init__(self, directory: Path):
        self.path = Path(directory) / "profiles.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("format") == FORMAT and data.get("version") == VERSION:
                return data
        except (OSError, ValueError, AttributeError):
            pass
        return {"format": FORMAT, "version": VERSION, "profiles": {}, "log": []}

    def _write(self, data):
        descriptor, name = tempfile.mkstemp(prefix=".profiles.", suffix=".tmp", dir=self.path.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(data, stream, indent=2, ensure_ascii=False)
            os.replace(name, self.path)
        finally:
            Path(name).unlink(missing_ok=True)

    def _log(self, data, action, name, detail=""):
        data["log"].append({"time": datetime.now().isoformat(timespec="seconds"), "action": action,
                            "profile": name, "detail": detail})
        del data["log"][:-MAX_LOG]

    def learn(self, name, profile, note=""):
        if not isinstance(name, str) or not name.strip() or len(name) > 80:
            raise ValueError("Name the style profile (1-80 characters).")
        data = self._read()
        entry = data["profiles"].setdefault(name.strip(), {"active": 0, "versions": []})
        entry["versions"].append({"number": len(entry["versions"]) + 1, "created": datetime.now().isoformat(timespec="seconds"),
                                  "note": note, "profile": profile})
        del entry["versions"][:-MAX_VERSIONS]
        entry["active"] = entry["versions"][-1]["number"]
        self._log(data, "learned", name.strip(), f"version {entry['active']} from {profile.get('source', '?')}: "
                  f"{profile.get('cuts_per_minute', 0)} cuts/min, median shot {profile.get('shots', {}).get('median_ms', 0)} ms")
        self._write(data)
        return entry["active"]

    def learn_library(self, creator, per_video, failures=None):
        """Save each video's profile as its own file in library/<creator>/ and
        learn the combined creator profile as a new version of <creator>."""
        if not isinstance(creator, str) or not creator.strip() or any(c in creator for c in _BAD_NAME_CHARS):
            raise ValueError("Name the creator without these characters: " + " ".join(_BAD_NAME_CHARS))
        folder = self.path.parent / "library" / creator.strip()
        folder.mkdir(parents=True, exist_ok=True)
        for name, profile in per_video.items():
            (folder / f"{Path(name).stem}.style.json").write_text(json.dumps(profile, indent=2, ensure_ascii=False),
                                                                     encoding="utf-8")
        combined = combine(list(per_video.values()), source=f"{len(per_video)} videos")
        version = self.learn(creator.strip(), combined, note=f"library of {len(per_video)} videos"
                             + (f", {len(failures)} unreadable" if failures else ""))
        return version, combined, folder

    def notes(self, name):
        return self._read()["profiles"].get(name, {}).get("notes", "")

    def set_notes(self, name, text):
        """Free-form rules/notes for a style (editable any time; logged)."""
        if not isinstance(text, str) or len(text) > 20000:
            raise ValueError("Notes must be text (at most 20,000 characters).")
        data = self._read()
        if name not in data["profiles"]:
            raise ValueError("Unknown style profile.")
        data["profiles"][name]["notes"] = text
        self._log(data, "notes updated", name, text[:200])
        self._write(data)

    def names(self):
        return sorted(self._read()["profiles"])

    def versions(self, name):
        return self._read()["profiles"].get(name, {}).get("versions", [])

    def active(self, name):
        entry = self._read()["profiles"].get(name)
        if not entry:
            raise ValueError("Unknown style profile.")
        return next(v for v in entry["versions"] if v["number"] == entry["active"])

    def rollback(self, name, number):
        data = self._read()
        entry = data["profiles"].get(name)
        if not entry or not any(v["number"] == number for v in entry["versions"]):
            raise ValueError("That profile version does not exist.")
        previous, entry["active"] = entry["active"], number
        self._log(data, "rolled back", name, f"active version {previous} -> {number}")
        self._write(data)

    # ----- Style DNA (style_dna.py): the style's editable targets, kept with a version
    def style_dna(self, name) -> dict:
        """The active version's Style DNA; derived from its measurements when none was saved yet."""
        from style_dna import derive, validate
        profile = self.active(name)["profile"]
        saved = profile.get("style_dna")
        return validate(saved) if isinstance(saved, dict) else derive(profile)

    def save_style_dna(self, name, dna) -> int:
        """Save edited Style DNA as a NEW version of the style (never a silent change of an existing version -
        owner's decision P10); returns the new version's number, which becomes the active one."""
        from style_dna import validate
        clean = validate(dna)
        profile = dict(self.active(name)["profile"])
        profile["style_dna"] = clean
        return self.learn(name, profile, note="Style DNA edited")

    def auto_edit_style(self) -> str | None:
        """The style Auto Edit follows (its active version's Style DNA), or None."""
        name = self._read().get("auto_edit_style")
        return name if name in self._read()["profiles"] else None

    def set_auto_edit_style(self, name) -> None:
        """Auto Edit follows this style (None: no style)."""
        data = self._read()
        if name is not None and name not in data["profiles"]:
            raise ValueError("Unknown style profile.")
        previous = data.get("auto_edit_style")
        data["auto_edit_style"] = name
        self._log(data, "auto edit style", name or "-", f"{previous or 'none'} -> {name or 'none'}")
        self._write(data)

    # ----- many references at once, Save as Style, what Auto Edit is told (P07-P10)
    @staticmethod
    def _check_name(name) -> str:
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80 \
                or any(c in name for c in _BAD_NAME_CHARS):
            raise ValueError("Name the style (1-80 characters, without these: " + " ".join(_BAD_NAME_CHARS) + ").")
        return name.strip()

    def library_folder(self, name) -> Path:
        """The folder with the measurements of each reference of a style (never the videos themselves)."""
        return self.path.parent / "library" / self._check_name(name)

    def learn_references(self, name, result, instructions=None):
        """Learn a style from learn_references()'s result: the videos' measurements combined into one profile (a new
        version of ``name``), the pictures' look with it, each reference's own measurements in the style's library
        folder, and the written instructions as the style's notes (``None`` or "" keeps the notes it has). Returns
        (version, combined profile)."""
        name = self._check_name(name)
        per_video, looks = result.get("per_video") or {}, result.get("looks") or {}
        if not per_video:
            raise ValueError("None of the videos could be measured, so no style was made.")
        combined = combine(list(per_video.values()), source=f"{len(per_video)} reference videos")
        combined["kind"] = "references"
        if looks:
            combined["look"] = combine_looks(list(looks.values()))
        note = reference_note(len(per_video))
        if note:
            combined["note"] = note
        folder = self.library_folder(name)
        folder.mkdir(parents=True, exist_ok=True)
        for old in list(folder.glob("*.style.json")) + list(folder.glob("*.look.json")):
            old.unlink(missing_ok=True)  # The folder holds the latest learning's references.
        for file_name, profile in per_video.items():
            (folder / f"{Path(file_name).stem}.style.json").write_text(
                json.dumps(profile, indent=2, ensure_ascii=False), encoding="utf-8")
        for file_name, look in looks.items():
            (folder / f"{Path(file_name).stem}.look.json").write_text(
                json.dumps(look, indent=2, ensure_ascii=False), encoding="utf-8")
        failed = len(result.get("failures") or {})
        words = (f"{len(per_video)} reference videos" + (f", {len(looks)} pictures" if looks else "")
                 + (f", {failed} unreadable" if failed else "")
                 + (", written instructions" if (instructions or "").strip() else ""))
        version = self.learn(name, combined, note=words)
        if (instructions or "").strip():
            self.set_notes(name, instructions.strip())
        return version, combined

    def references(self, name) -> dict:
        """{"videos": {file: profile}, "pictures": {file: look}} measured for the style (its library folder)."""
        found = {"videos": {}, "pictures": {}}
        try:
            folder = self.library_folder(name)
        except ValueError:
            return found
        for kind, pattern in (("videos", "*.style.json"), ("pictures", "*.look.json")):
            for path in sorted(folder.glob(pattern)) if folder.is_dir() else []:
                try:
                    found[kind][path.name] = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
        return found

    def save_as_style(self, source, new_name, dna=None, notes=None) -> str:
        """Save as Style: a NEW style named ``new_name`` from ``source``'s active version (with ``dna`` when given
        and ``notes``, else the source's notes); the source does not change (P10). An existing name is refused."""
        from style_dna import validate
        new_name = self._check_name(new_name)
        data = self._read()
        if source not in data["profiles"]:
            raise ValueError("Unknown style profile.")
        if new_name in data["profiles"]:
            raise ValueError(f"A style named '{new_name}' exists already. Choose another name, or use Save as New "
                             "Version to add to it.")
        active = self.active(source)
        profile = dict(active["profile"])
        if dna is not None:
            profile["style_dna"] = validate(dna)
        self.learn(new_name, profile, note=f"saved as a new style from '{source}' version {active['number']}")
        text = self.notes(source) if notes is None else notes
        if text:
            self.set_notes(new_name, text)
        references = self.references(source)
        if references["videos"] or references["pictures"]:
            import shutil
            target = self.library_folder(new_name)
            target.mkdir(parents=True, exist_ok=True)
            for path in self.library_folder(source).glob("*.json"):
                shutil.copyfile(path, target / path.name)
        data = self._read()
        self._log(data, "saved as style", new_name, f"from '{source}' version {active['number']}")
        self._write(data)
        return new_name

    def add_imported(self, name, versions, active, notes="") -> None:
        """A style from a package (style_package.py): its versions as they were, checked; an existing name is
        refused (an import never changes a saved style - P10)."""
        from style_dna import validate
        name = self._check_name(name)
        data = self._read()
        if name in data["profiles"]:
            raise ValueError(f"A style named '{name}' exists already. Import it under another name.")
        clean = []
        for version in versions if isinstance(versions, list) else []:
            if not isinstance(version, dict) or not isinstance(version.get("profile"), dict) \
                    or not isinstance(version.get("number"), int) or isinstance(version.get("number"), bool):
                raise ValueError("The package's style versions are damaged.")
            profile = dict(version["profile"])
            if "style_dna" in profile:
                profile["style_dna"] = validate(profile["style_dna"])
            clean.append({"number": version["number"], "created": str(version.get("created", ""))[:40],
                          "note": str(version.get("note", ""))[:300], "profile": profile})
        clean = clean[-MAX_VERSIONS:]
        if not clean or len({v["number"] for v in clean}) != len(clean):
            raise ValueError("The package has no usable style version.")
        numbers = [v["number"] for v in clean]
        data["profiles"][name] = {"active": active if active in numbers else numbers[-1], "versions": clean}
        if isinstance(notes, str) and notes.strip():
            data["profiles"][name]["notes"] = notes[:20000]
        self._log(data, "imported", name, f"{len(clean)} versions, active version {data['profiles'][name]['active']}")
        self._write(data)

    def planner_text(self, name) -> str:
        """What Auto Edit is told about the style it follows: the owner's written notes FIRST - they win over the
        measured targets where they conflict (P08), naming the targets they decide - then the Style DNA, then the
        look of the reference pictures."""
        from style_dna import LABELS, comment_overrides, describe
        dna, notes = self.style_dna(name), self.notes(name).strip()
        look = self.active(name)["profile"].get("look")
        if not notes:
            text = f"Follow the editor's style '{name}' (its Style DNA, the targets to aim for):\n{describe(dna)}"
        else:
            text = (f"Follow the editor's style '{name}'.\nThe editor's written instructions for this style come "
                    "first and WIN over the measured targets below wherever they conflict:\n" + notes[:2000])
            decided = comment_overrides(notes)
            if decided:
                text += "\nThe instructions decide: " + ", ".join(LABELS[field] for field in decided) + "."
            text += ("\nThe style's Style DNA (targets measured from the references; follow them unless the "
                     f"instructions above say otherwise):\n{describe(dna)}")
        if isinstance(look, dict):
            text += "\n" + look_words(look)
        return text

    def record_comparison(self, name, findings):
        data = self._read()
        self._log(data, "compared", name, "; ".join(f["message"] for f in findings)[:600])
        self._write(data)

    def decision_log(self):
        return list(self._read()["log"])
