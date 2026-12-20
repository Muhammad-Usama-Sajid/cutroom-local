"""Cutroom's own background beds (the owner's overnight edits of 18 Nov 2026: he asked for "background music /
nasheeds" and the edits had none, because this PC had no music file at all).

A small offline library ships in resources/music: music beds (calm, lively, serious, tech, emotional) for videos
that are NOT Islamic content, and voice-only beds (humming and voices, no instruments) for Islamic videos (decisions
R15, Q14, 27, 51, 60, 68). Every file is CC0 (public domain), copied once with its source, author, licence and
SHA-256 (resources/music/index.json, DEPENDENCIES.md). Cutroom never downloads a bed while it edits.

Each bed was made ready once: cut to a loopable length (30 s - 3 min), soft fades at both ends (a loop is a soft
breath, never a click), brought to BED_LUFS so every bed sits at the same level under the voice, and its cut points
measured (``phrase_ends_ms``: quiet moments where audio.background_nasheed may stop or loop it, never in the middle
of a phrase). The index also keeps the measured loudness, peak and longest silence (the listen-check by measuring).

  pick(kind, mood)     the best bed of a kind ("music" or "nasheed") for a mood (MOODS), always the same one
  mood_for(...)        the mood an edit asks for: the owner's words or the design, the style's own, else "calm"
  shipped(path)        the index record of a shipped bed by its file path (None for any other file)
  source_record(...)   the Media Bin record of a bed with a fixed id, for media.add in the same plan
A bed the owner put in the Media Bin always comes first (craft_steps.bed_steps); this library is only the fallback.
"""

from __future__ import annotations

from dataclasses import asdict
import json
import math
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "resources" / "music"
INDEX_PATH = ROOT / "index.json"
FORMAT = "cutroom-bed-library"
VERSION = 1
KINDS = ("music", "nasheed")
MOODS = ("calm", "lively", "serious", "tech", "emotional")
BED_LUFS = -22.0              # Every bed's loudness (integrated); under speech the bed command takes it lower still.
ID_PREFIX = "bed-"            # The Media Bin id of a shipped bed: "bed-" + its index id (fixed, so a plan can name it).
# The moods of the owner's words / the design (edit_brief.MOODS, ENERGIES) as bed moods, in the order they are tried.
FROM_WORDS = {"warm": ("emotional", "calm"), "joyful": ("lively", "tech"), "serious": ("serious", "emotional")}
FROM_ENERGY = {"high": ("lively", "tech"), "medium": ("tech", "calm"), "calm": ("calm", "emotional")}
# A mood with no bed of its own falls back to these (a voice-only bed has fewer moods than music).
NEXT_MOOD = {"calm": ("emotional", "serious", "tech", "lively"), "lively": ("tech", "calm", "emotional", "serious"),
             "serious": ("emotional", "calm", "tech", "lively"), "tech": ("lively", "calm", "serious", "emotional"),
             "emotional": ("calm", "serious", "lively", "tech")}

_CACHE: dict = {}


def load(path=None) -> list[dict]:
    """The beds of the index (a list of dicts), [] when it is missing or unreadable. Each record has id, file, title,
    kind, voice, moods, tempo, length_ms, loudness_lufs, peak_db, phrase_ends_ms, source, source_url, author, licence,
    licence_url, sha256."""
    target = Path(path) if path is not None else INDEX_PATH
    try:
        stamp = target.stat().st_mtime_ns
    except OSError:
        return []
    key = str(target)
    if _CACHE.get(key, (None,))[0] != stamp:
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        beds = [dict(item) for item in data.get("beds") or () if isinstance(item, dict)
                and item.get("kind") in KINDS and item.get("id") and item.get("file")]
        _CACHE[key] = (stamp, beds)
    return [dict(item) for item in _CACHE[key][1]]


def path_of(bed: dict, root=None) -> Path:
    """The bed's file: its own "path" (a downloaded bed, online_pick) or the file in the shipped library."""
    if bed.get("path") and root is None:
        return Path(str(bed["path"]))
    return Path(root if root is not None else ROOT) / str(bed["file"])


def available(kind: str, *, root=None, beds=None) -> list[dict]:
    """The beds of ``kind`` whose file is there; a nasheed bed only when it is voice only (never instruments)."""
    found = []
    for bed in load() if beds is None else beds:
        if bed.get("kind") != kind or not path_of(bed, root).is_file():
            continue
        if kind == "nasheed" and bed.get("voice") != "voice only":
            continue
        found.append(bed)
    return sorted(found, key=lambda item: str(item["id"]))


def pick(kind: str, mood: str = "calm", *, root=None, beds=None) -> dict | None:
    """The bed of ``kind`` for ``mood``: one whose first mood is it, then one that has it at all, then the next moods
    (NEXT_MOOD) the same way; by id within each. Always the same bed for the same library and mood. None when the
    library has no bed of that kind."""
    usable = available(kind, root=root, beds=beds)
    if not usable:
        return None
    order = [mood if mood in MOODS else "calm", *NEXT_MOOD.get(mood if mood in MOODS else "calm", ())]

    def rank(bed: dict) -> tuple:
        moods = [item for item in bed.get("moods") or () if item in order]
        if not moods:
            return len(order), True, str(bed["id"])
        best = min(order.index(item) for item in moods)
        return best, moods[0] != order[best], str(bed["id"])
    return min(usable, key=rank)


def mood_for(instruction=None, style_mood: str = "", style_title: str = "") -> tuple[str, str]:
    """(mood, why) of the bed for an edit: the mood of the owner's words or of the design (Instruction.mood), then
    their energy (Instruction.energy), then the style's own mood (its playbook: "crafts" > "music" > "mood"), else
    "calm"."""
    mood = str(getattr(instruction, "mood", "") or "")
    if mood in FROM_WORDS:
        return FROM_WORDS[mood][0], f"the edit's {mood} mood"
    energy = str(getattr(instruction, "energy", "") or "")
    if energy in FROM_ENERGY:
        return FROM_ENERGY[energy][0], f"the edit's {energy} energy"
    if style_mood in MOODS:
        return style_mood, f"the {style_title or 'chosen'} style"
    return "calm", "a talk (calm suits any talk)"


def _key(path) -> str:
    try:
        return os.path.normcase(os.path.abspath(os.fspath(path)))
    except (TypeError, ValueError):
        return ""


def shipped(path, *, root=None, beds=None) -> dict | None:
    """The index record of the shipped bed at ``path`` (any spelling of the same file), else None."""
    if not path:
        return None
    wanted = _key(path)
    for bed in load() if beds is None else beds:
        if _key(path_of(bed, root)) == wanted:
            return bed
    return None


def known(path) -> dict | None:
    """The record of a shipped bed or a downloaded one (online_beds) at ``path``, else None."""
    found = shipped(path)
    root = _online_root()
    if found is None and root is not None and path:
        wanted = _key(path)
        found = next((dict(item, path=str(root / item["file"])) for item in online_beds()
                      if _key(root / item["file"]) == wanted), None)
    return found


def is_shipped_nasheed(path) -> bool:
    """Whether ``path`` is one of Cutroom's own voice-only beds (a nasheed bed, never ordinary music)."""
    bed = shipped(path)
    return bool(bed) and bed.get("kind") == "nasheed" and bed.get("voice") == "voice only"


def source_id(bed: dict) -> str:
    return ID_PREFIX + str(bed["id"])


def source_record(bed: dict, probe=None, *, root=None) -> dict:
    """The Media Bin record of ``bed`` for media.add: the probed file with a fixed id, its kind of sound "music" (so
    speech, captions and cleaning leave it alone; a voice-only bed is told apart by shipped()) and its title."""
    path = path_of(bed, root)
    if probe is None:
        import media_engine

        def probe(name):
            return media_engine.probe_media(name, "Audio")
    found = probe(str(path))
    record = asdict(found)
    record.update(id=source_id(bed), path=str(path.resolve()), media_type="Audio", has_video=False,
                  sound_type="music", name=str(bed.get("title") or path.name))
    return record


def describe(bed: dict) -> str:
    """One plain line: the bed's title, kind, mood and licence."""
    what = "voice-only nasheed bed" if bed.get("kind") == "nasheed" else "music bed"
    moods = ", ".join(bed.get("moods") or ()) or "calm"
    by = f" by {bed['creator']}" if bed.get("creator") else ""
    return f"\"{bed.get('title') or bed['id']}\"{by} ({what}, {moods}; {bed.get('licence') or 'CC0-1.0'})"


# ----------------------------------------------------------------------------- free online libraries (20 Nov 2026)
# The owner (20 Nov 2026): Cutroom takes music and sounds from free online libraries by itself, with the licence and
# the credit recorded; the shipped beds stay the offline fallback. The YouTube Audio Library has no API, so the
# source is Openverse (api.openverse.org: CC0, public domain and CC BY audio, mostly Freesound and Wikimedia; no key).
# fetch_online() runs BEFORE the edit is planned, on a worker thread, only when the network may be used (the
# window / the agent decide; never in tests or exports); the plan then reads the downloaded files from ONLINE_DIR
# like the shipped ones. An Islamic video takes no bed from here (a voice-only bed cannot be checked by a search).
OPENVERSE = "https://api.openverse.org/v1/audio/"
ONLINE_FOLDER = "online-beds"
ONLINE_DIR: Path | None = None    # <data>/online-beds, set by the window; None: no online beds (tests, the CLI).
ONLINE_LICENCES = {"cc0": "CC0-1.0", "pdm": "Public Domain Mark 1.0", "by": "CC-BY"}
ONLINE_QUERIES = {"calm": "calm ambient background music", "lively": "upbeat happy background music",
                  "serious": "cinematic dramatic music", "tech": "corporate technology background music",
                  "emotional": "emotional piano music"}
SOUND_QUERIES = {"whoosh": "whoosh", "pop": "pop sound", "click": "soft click", "paper": "paper swish"}
MUSIC_SECONDS = (30, 300)
SOUND_SECONDS = (0.05, 1.5)
MAX_ONLINE_BYTES = 15 * 1024 * 1024
REFUSED_WORDS = ("nc", "nd", "noncommercial", "noderivs")  # Openverse never sends these with these licences.


def _online_root(folder=None) -> Path | None:
    target = folder if folder is not None else ONLINE_DIR
    return Path(target) if target is not None else None


def online_beds(folder=None) -> list[dict]:
    """The beds and sounds downloaded earlier (their index in <folder>/index.json), files that are still there."""
    root = _online_root(folder)
    if root is None:
        return []
    try:
        data = json.loads((root / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [dict(item) for item in data.get("beds") or () if isinstance(item, dict) and item.get("file")
            and item.get("kind") in (*KINDS, "sound") and (root / str(item["file"])).is_file()]


def online_pick(kind: str, mood: str, folder=None) -> dict | None:
    """A downloaded music bed for ``mood`` (only music: never a nasheed from a search), with its "path"."""
    if kind != "music":
        return None
    root = _online_root(folder)
    found = [bed for bed in online_beds(folder) if bed.get("kind") == "music" and mood in (bed.get("moods") or ())]
    if not found or root is None:
        return None
    bed = min(found, key=lambda item: str(item["id"]))
    return dict(bed, path=str(root / bed["file"]))


def credit_line(item: dict) -> str:
    """The credit a video description needs: Openverse's own attribution line, else title, author and licence."""
    given = str(item.get("attribution") or "").strip()
    if given:
        return given
    return f"\"{item.get('title') or 'Untitled'}\" by {item.get('creator') or 'unknown'} ({item.get('licence')})"


def search_online(query: str, http, *, sound: bool = False, page_size: int = 20) -> list[dict]:
    """Openverse's answers for ``query`` that Cutroom may use: CC0, public domain or CC BY (a monetised channel:
    nothing non-commercial or no-derivatives; a sound only CC0 or public domain), not marked mature, MUSIC_SECONDS
    long (SOUND_SECONDS for a sound)."""
    allowed = [key for key in ONLINE_LICENCES if not (sound and key == "by")]  # A sound accent needs no credit.
    params = {"q": query, "license": ",".join(allowed), "page_size": page_size, "mature": "false"}
    data = http.get_json(OPENVERSE, params=params)
    low, high = SOUND_SECONDS if sound else MUSIC_SECONDS
    found = []
    for item in (data or {}).get("results") or ():
        licence = str(item.get("license") or "").casefold()
        seconds = (item.get("duration") or 0) / 1000
        if licence not in allowed or item.get("mature") or not item.get("url"):
            continue
        if not low <= seconds <= high or any(word in licence for word in REFUSED_WORDS):
            continue
        if str(item.get("filetype") or "mp3").casefold() not in ("mp3", "ogg", "flac", "wav", "m4a"):
            continue
        found.append(item)
    return found


def fetch_online(what: str, mood: str = "calm", folder=None, *, http=None, measure=None) -> dict | None:
    """Download one music bed for ``mood`` (``what`` "music") or one short sound ("whoosh", "pop", "click",
    "paper") from Openverse into ``folder`` (ONLINE_DIR by default), with its licence, author, credit line, source
    and SHA-256 in <folder>/index.json. A file downloaded earlier for the same want is used again (no second
    download). A music bed's cut points are measured once here (``measure``: path -> ms, cut_points by default).
    Returns the record, or None when nothing usable was found. Network errors are raised for the caller to say in
    plain words; nothing here runs during an edit's plan or an export."""
    root = _online_root(folder)
    if root is None:
        raise ValueError("Cutroom's data folder is not known here, so nothing can be downloaded.")
    sound = what in SOUND_QUERIES
    if not sound and what != "music":
        raise ValueError("Cutroom downloads music beds and short sounds only.")
    mood = mood if mood in MOODS else "calm"
    for item in online_beds(root):
        if (sound and item.get("kind") == "sound" and item.get("sound") == what) or (
                not sound and item.get("kind") == "music" and mood in (item.get("moods") or ())):
            return item
    if http is None:
        import motion_assets
        http = motion_assets.Http(timeout=60.0)
    query = SOUND_QUERIES[what] if sound else ONLINE_QUERIES[mood]
    import hashlib
    for item in search_online(query, http, sound=sound):
        data = http.get(item["url"], limit=MAX_ONLINE_BYTES)
        if not data:
            continue
        extension = "." + str(item.get("filetype") or "mp3").casefold()
        key = ("sound-" + what if sound else "music-" + mood) + "-" + str(item.get("id") or "")[:8]
        root.mkdir(parents=True, exist_ok=True)
        (root / (key + extension)).write_bytes(data)
        licence = ONLINE_LICENCES[str(item["license"]).casefold()]
        version = str(item.get("license_version") or "")
        record = {"id": key, "file": key + extension, "kind": "sound" if sound else "music",
                  "sound": what if sound else "", "voice": "instruments" if not sound else "", "moods": [mood],
                  "title": str(item.get("title") or key)[:120], "creator": str(item.get("creator") or ""),
                  "licence": licence + (f" {version}" if version and licence == "CC-BY" else ""),
                  "licence_url": str(item.get("license_url") or ""), "source": str(item.get("provider") or ""),
                  "source_url": str(item.get("foreign_landing_url") or ""), "file_url": str(item["url"]),
                  "attribution": str(item.get("attribution") or ""), "duration_ms": int(item.get("duration") or 0),
                  "sha256": hashlib.sha256(data).hexdigest(), "needs_credit": licence == "CC-BY",
                  "fetched": _today()}
        record["credit"] = credit_line(record) if record["needs_credit"] else ""
        if not sound:
            record["phrase_ends_ms"] = (measure or cut_points)(root / record["file"])
        _write_online(root, record)
        return record
    return None


def cut_points(path, *, frame_ms: int = 50) -> list[int]:
    """Quiet moments of a sound file about every 2-4.5 s (its 50 ms loudness, a 150 ms smoothing), never in the
    first 2 s or the last 1.5 s: where the bed command may stop or loop it. [] when the file cannot be read."""
    import subprocess
    import numpy
    import media_engine
    import proc_guard
    rate = 8000
    try:
        ffmpeg = media_engine.discover_tools()[0]
        raw = proc_guard.run([ffmpeg, "-hide_banner", "-nostats", "-i", str(path), "-ac", "1", "-ar", str(rate),
                              "-f", "f32le", "-"], capture_output=True, timeout=120,
                             **media_engine._process_options()).stdout
    except (OSError, subprocess.SubprocessError, media_engine.MediaError):
        return []
    samples = numpy.frombuffer(raw, dtype=numpy.float32)
    size = rate * frame_ms // 1000
    count = len(samples) // size
    if count < 100:
        return []
    rms = numpy.sqrt(numpy.mean(samples[:count * size].reshape(count, size) ** 2, axis=1) + 1e-12)
    smooth = numpy.convolve(20 * numpy.log10(rms), numpy.ones(3) / 3, mode="same")
    seconds, step = len(samples) / rate, frame_ms / 1000
    points, last = [], 0.0
    while last + 4.5 <= seconds - 1.5:
        low, high = math.ceil((last + 2.0) / step - 1e-9), int((last + 4.5) / step)
        last = (low + int(numpy.argmin(smooth[low:high]))) * step
        points.append(int(round(last * 1000)))
    return points


def _today() -> str:
    from datetime import date
    return date.today().isoformat()


def _write_online(root: Path, record: dict) -> None:
    path = root / "index.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {"format": FORMAT + "-online", "version": VERSION, "beds": []}
    data["beds"] = [item for item in data.get("beds") or () if item.get("id") != record["id"]] + [record]
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


__all__ = ["BED_LUFS", "INDEX_PATH", "KINDS", "MOODS", "ONLINE_DIR", "ROOT", "available", "credit_line", "describe",
           "fetch_online", "is_shipped_nasheed", "load", "mood_for", "online_beds", "online_pick", "path_of", "pick",
           "search_online", "shipped", "source_id", "source_record"]
