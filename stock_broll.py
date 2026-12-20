"""Stock B-roll found by Cutroom itself (the owner, 20 Nov 2026: "we will use free stocks like Pexels and other
famous stocks ... if I have to do all this I would not make Cutroom"; decisions X12, 81, 82).

Claude's design names the moments (edit_design.Design.broll: the line's time, its words and a 2-4 word English
search); for each, this module searches the Asset Hub's free sources - a video from Pexels or Pixabay (with the
owner's free keys, kept by the Asset Hub), else a photo from Openverse or Wikimedia Commons (no key) - picks the
result whose tags match the search's words best, then the shape that fits the frame (with a video key a moment
that no video or photo matches is left out, never a random photo), downloads it once into <data>/stock (a cache by
source and id) and returns it with its licence and credit. The compiler (edit_compile.compile_plan stock=) adds it
to the Media Bin and places it with broll.apply at the final timing, never over a protected range, its sound off.

Nothing here stops an edit: no network, no key, no result, a failed download - that moment is left out and a note
says why. Read-only towards the owner's data except the stock cache.
"""

from __future__ import annotations

import base64
from dataclasses import asdict
import importlib.util
import json
import logging
from pathlib import Path
import re

VIDEO_SOURCES = ("pexels", "pixabay")          # Moving B-roll (a free key each, kept by the Asset Hub).
PHOTO_SOURCES = ("pexels", "pixabay", "openverse", "wikimedia")  # Stills when no video is found.
RESULTS = 8                                   # Results read per search.
MIN_VIDEO_MS = 2500                           # A clip shorter than this cannot hold an insert.
HUB = Path(__file__).resolve().parent / "extensions" / "asset-hub" / "sources.py"
_SOURCES = []


def hub_sources():
    """The Asset Hub's sources module (extensions/asset-hub/sources.py), loaded once by its path."""
    if not _SOURCES:
        spec = importlib.util.spec_from_file_location("cutroom_asset_hub_sources", HUB)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _SOURCES.append(module)
    return _SOURCES[0]


def hub_keys(data_dir) -> dict:
    """{source id: key} the owner gave the Asset Hub (Keys...): <data>/extensions-data/asset-hub/secrets.json,
    DPAPI-protected for this Windows account. {} when none or unreadable. Never logged."""
    path = Path(data_dir) / "extensions-data" / "asset-hub" / "secrets.json"
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    keys = {}
    try:
        from ai_providers import _dpapi
    except ImportError:
        return {}
    for name, value in (stored.items() if isinstance(stored, dict) else ()):
        try:
            keys[name] = _dpapi(base64.b64decode(value), protect=False).decode("utf-8")
        except Exception:  # noqa: BLE001 - a key this account cannot read is left out
            continue
    return keys


def clock_ms(text) -> int | None:
    """m:ss or m:ss.s (or plain seconds) as ms; None when it is not a time."""
    found = re.fullmatch(r"\s*(?:(\d+):)?(\d+(?:\.\d+)?)\s*", str(text or ""))
    if not found:
        return None
    return int(round((int(found.group(1) or 0) * 60 + float(found.group(2))) * 1000))


def _fits(result: dict, vertical: bool) -> float:
    """How well a result's shape fits the frame: 1 for the same orientation, less for the other."""
    width, height = float(result.get("width") or 0), float(result.get("height") or 0)
    if not width or not height:
        return 0.5
    return 1.0 if (height > width) == vertical else 0.6


def _safe(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", str(text))[:60].strip("-") or "item"


# Words of a search that say nothing about the picture: they never count as a match.
SMALL_WORDS = frozenset("a an and at by for from in into of on or over the to under with is are its his her".split())
GOOD_VIDEO_MS = (4000, 20000)   # A stock video of 4-20 s is the best length for one insert.


def _simple(word: str) -> str:
    """A word's simple form, so "laptops" ~ "laptop", "watching" ~ "watch", "studies" ~ "study"."""
    word = word.casefold()
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("ches", "shes", "sses", "xes", "zes")):
        return word[:-2]
    if len(word) > 5 and word.endswith("ing"):
        word = word[:-3]
        return word[:-1] if len(word) > 3 and word[-1] == word[-2] else word
    if len(word) > 4 and word.endswith("ed"):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _word_forms(text: str) -> set:
    return {_simple(word) for word in re.findall(r"[^\W\d_]+", str(text or "").casefold())
            if word not in SMALL_WORDS and len(word) > 1}


def _result_words(item: dict) -> set:
    """The words a stock result is described by, as the hub's sources return them: its title (Pixabay's tags,
    Pexels' photo alt text, the Openverse / Wikimedia title), tags or a description when a source gives them, and
    the words of its page link (Pexels videos have no title, but ".../video/woman-typing-on-a-laptop-3195394/")."""
    tags = item.get("tags")
    tags = " ".join(map(str, tags)) if isinstance(tags, (list, tuple)) else str(tags or "")
    page = re.sub(r"^[a-z]+://[^/]+", "", str(item.get("url") or ""))
    return _word_forms(" ".join((str(item.get("title") or ""), tags, str(item.get("description") or ""), page)))


def matched_words(query: str, item: dict) -> int:
    """How many of the query's words (or their simple forms) the result's tags, title or description hold."""
    have = _result_words(item)
    return sum(1 for word in _word_forms(query)
               if word in have or (len(word) > 3 and any(len(other) > 3 and (other.startswith(word) or
                                                                              word.startswith(other))
                                                         for other in have)))


def _length_fit(item: dict) -> float:
    """1 for a video of 4-20 s (the best length for an insert), less for a longer or unknown one; 0 for a photo."""
    if item.get("kind") != "video":
        return 0.0
    length = int(item.get("duration_ms") or 0)
    if not length:
        return 0.5
    return 1.0 if GOOD_VIDEO_MS[0] <= length <= GOOD_VIDEO_MS[1] else 0.7


def _rank(query: str, vertical: bool):
    """The order of results: the most query words first, then the frame's orientation, then the length."""
    return lambda item: (matched_words(query, item), _fits(item, vertical), _length_fit(item))


# A stock result that is no filmed scene but a piece for editors (proof run 7, 4 Dec 2026: "video editing
# timeline computer" came as an unkeyed green screen with a SUBSCRIBE button and a cursor).
NOT_FOOTAGE = ("green screen", "greenscreen", "chroma", "subscribe", "like button", "bell icon", "overlay",
               "alpha channel", "transparent background", "lower third", "countdown", "logo reveal", "intro template")


def _described(item: dict) -> str:
    """The result's title, tags, description and page link as one lower-case text of words."""
    tags = item.get("tags")
    tags = " ".join(map(str, tags)) if isinstance(tags, (list, tuple)) else str(tags or "")
    text = " ".join((str(item.get("title") or ""), tags, str(item.get("description") or ""),
                     str(item.get("url") or ""))).casefold().replace("-", " ").replace("_", " ")
    return " ".join(text.split())


def not_footage(item: dict) -> bool:
    """Whether the result's title, tags, description or page link name a piece for editors (NOT_FOOTAGE)."""
    text = _described(item)
    return any(words in text for words in NOT_FOOTAGE)


# Never in an Islamic video: another faith's worship and its symbols, alcohol, gambling (whole words of the result's
# title, tags, description or link). Proof run 7 (4 Dec 2026): "hands raised prayer silhouette" came as a candle in
# cupped hands, and Claude's review removed it: "candle imagery is out of place in this Islamic talk".
NOT_ISLAMIC = ("candle", "candles", "candlelight", "church", "cathedral", "chapel", "cross", "crucifix", "rosary",
               "jesus", "christ", "christian", "bible", "nun", "priest", "buddha", "buddhist", "buddhism", "monk",
               "temple", "hindu", "diya", "ganesha", "menorah", "christmas", "easter", "incense", "idol", "statue",
               "wine", "beer", "alcohol", "cocktail", "whisky", "whiskey", "casino", "gambling")


def not_islamic(item: dict) -> bool:
    """Whether the result names something an Islamic video never shows (NOT_ISLAMIC, whole words)."""
    words = set(re.findall(r"\w+", _described(item)))
    return any(word in words for word in NOT_ISLAMIC)


def _too_small(item: dict) -> bool:
    """A photo the source says is smaller than a usable picture (photo_problem would refuse it after the download;
    the second proof run lost a moment to a 500 x 333 Openverse photo)."""
    width, height = int(item.get("width") or 0), int(item.get("height") or 0)
    return item.get("kind") == "photo" and bool(width and height) and min(width, height) < MIN_PHOTO_SIDE


def _search(sources, source_id: str, kind: str, query: str, keys: dict, transport, cache) -> list:
    """One source's results for ``query`` (asked once per fetch when ``cache`` is a dict); [] when it fails."""
    if cache is not None and (source_id, kind, query) in cache:
        return cache[(source_id, kind, query)]
    try:
        found = list(sources.BY_ID[source_id].search(transport, query, kind, RESULTS, key=keys.get(source_id, "")))
    except Exception as error:  # noqa: BLE001 - one source failing never stops the others
        logging.getLogger("cutroom").info("Stock search at %s failed: %s", source_id, error)
        found = []
    if cache is not None:
        cache[(source_id, kind, query)] = found
    return found


def find(query: str, *, vertical: bool, keys: dict, transport, used=(), cache=None,
         islamic: bool = False) -> dict | None:
    """The best result for ``query``, never one already ``used``, never a non-commercial licence, and in an
    ``islamic`` video never one that names what such a video never shows (not_islamic).

    The result whose tags / title hold the most of the query's words wins (the second proof run, 2 Dec 2026:
    "watching tutorial laptop" came as "Diy miniature Doll laptop bag" because the first result was taken), then
    the frame's orientation, then the length (4-20 s is best). With a Pexels or Pixabay key (real video possible):
    a video that matches the words, else a photo that matches them, else nothing (the moment is left for an
    animation; never a random photo). Without a video key: the photos of the free sources, the best match first."""
    sources = hub_sources()
    rank = _rank(query, vertical)

    def usable(source_id, kind):
        found = _search(sources, source_id, kind, query, keys, transport, cache)
        return [item for item in found if f"{item['source']}:{item['id']}" not in used and item.get("download")
                and item.get("use") == "commercial"  # His videos may earn: never a non-commercial licence.
                and (kind != "video" or int(item.get("duration_ms") or 0) >= MIN_VIDEO_MS or
                     not item.get("duration_ms"))
                and not _too_small(item) and not not_footage(item) and not (islamic and not_islamic(item))]

    video_key = any(keys.get(source) for source in VIDEO_SOURCES)
    videos = [item for source in VIDEO_SOURCES if keys.get(source) for item in usable(source, "video")]
    videos = [item for item in videos if matched_words(query, item)]
    if videos:
        return max(videos, key=rank)
    photo_sources = [source for source in PHOTO_SOURCES if keys.get(source) or not sources.BY_ID[source].needs_key]
    photos = [item for source in photo_sources for item in usable(source, "photo")]
    if video_key:
        photos = [item for item in photos if matched_words(query, item)]
    # Without a video key the old photo path stays (a photo even when no word matches), the best match first.
    return max(photos, key=rank) if photos else None


# A stock photo that is no real picture (the first proof run, 1 Dec 2026: "watching tutorial on laptop" came as a
# black frame with four coloured circles - a transparent icon - and the review had to remove it).
MIN_PHOTO_SIDE = 480        # Pixels on the short side: smaller is a thumbnail or an icon.
MAX_DARK_SHARE = 0.55       # More than this share of near-black pixels: mostly black.
MIN_LUMA_SPREAD = 14.0      # Less spread of brightness than this: one flat colour.
MAX_CLEAR_SHARE = 0.25      # More than this share of transparent pixels: a cut-out, logo or icon, not a scene.
MAX_GREEN_SHARE = 0.35      # More than this share of keying green: an unkeyed green screen, not a scene.


def _keying_green(colour) -> bool:
    """A pixel of a green screen: strong, saturated green, far above its red and blue."""
    red, green, blue = colour.red(), colour.green(), colour.blue()
    return green >= 120 and green >= 1.5 * red and green >= 1.5 * blue


def video_problem(path, *, at_s: float = 1.0) -> str:
    """Why the stock video at ``path`` is no usable B-roll ("" when it is fine or cannot be looked at): its frame at
    ``at_s`` judged as photo_problem judges a photo, size aside (a green screen, mostly black, one flat colour)."""
    import subprocess
    import tempfile
    import proc_guard
    from media_engine import discover_tools
    try:
        ffmpeg = discover_tools()[0]
    except Exception:  # noqa: BLE001 - no FFmpeg: the video is not judged here
        return ""
    with tempfile.TemporaryDirectory(prefix="cutroom-stock-") as folder:
        frame = Path(folder) / "frame.png"
        try:
            proc_guard.run([ffmpeg, "-nostdin", "-v", "error", "-ss", f"{at_s:g}", "-i", str(path), "-frames:v", "1",
                            "-vf", "scale=640:-2", "-y", str(frame)], capture_output=True, timeout=60,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError):
            return ""
        if not frame.is_file():
            return ""
        problem = photo_problem(frame, min_side=0)
        return "" if problem.startswith("the picture cannot be read") else problem


def photo_problem(path, *, min_side: int = MIN_PHOTO_SIDE) -> str:
    """Why the picture at ``path`` is no usable B-roll photo ("" when it is fine): too small, mostly transparent,
    mostly black or one flat colour. A picture that cannot be read is a problem too."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    image = QImage(str(path))
    if image.isNull():
        return "the picture cannot be read"
    if min(image.width(), image.height()) < min_side:
        return f"too small ({image.width()} x {image.height()})"
    small = image.convertToFormat(QImage.Format.Format_ARGB32).scaled(
        64, 64, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    lumas, clear, green = [], 0, 0
    for y in range(small.height()):
        for x in range(small.width()):
            colour = small.pixelColor(x, y)
            if colour.alpha() < 128:
                clear += 1
                continue
            green += _keying_green(colour)
            lumas.append(0.2126 * colour.red() + 0.7152 * colour.green() + 0.0722 * colour.blue())
    count = small.width() * small.height()
    if clear > MAX_CLEAR_SHARE * count:
        return "mostly transparent (an icon or a cut-out, not a scene)"
    if green > MAX_GREEN_SHARE * count:
        return "a green screen (made to be keyed out, not a scene)"
    if not lumas:
        return "no visible pixels"
    if sum(1 for luma in lumas if luma < 24) > MAX_DARK_SHARE * len(lumas):
        return "mostly black"
    mean = sum(lumas) / len(lumas)
    spread = (sum((luma - mean) ** 2 for luma in lumas) / len(lumas)) ** 0.5
    if spread < MIN_LUMA_SPREAD:
        return "one flat colour"
    return ""


TRIES_PER_MOMENT = 3        # Stock results tried for one moment before it is left out.


def fetch(moments, data_dir, *, vertical: bool, probe=None, transport=None, keys=None, policy=None,
          cancel_event=None, progress=None, islamic: bool = False) -> tuple[list[dict], list[str]]:
    """([{"at_ms", "words", "query", "path", "source" (a Source record dict), "kind", "origin", "asset_id",
    "licence", "credit"}], notes) for the design's B-roll ``moments`` ({"at", "words", "query"}). ``probe``:
    media_engine.probe_media; ``transport``: the hub's sources.Transport; ``policy``: content_policy.ContentPolicy -
    every file must pass the content check before it is used (the owner, 20 Nov 2026); a file the check holds or
    blocks, or cannot check, is left out."""
    sources = hub_sources()
    if probe is None:
        from media_engine import probe_media as probe
    if transport is None:
        transport = sources.Transport("CutroomLocal-Vidu-Stock/1")
    keys = hub_keys(data_dir) if keys is None else keys
    folder = Path(data_dir) / "stock"
    if policy is None:
        from content_policy import ContentPolicy
        policy = ContentPolicy(data_dir)
    made, notes, used, cache = [], [], set(), {}
    video_key = any(keys.get(name) for name in VIDEO_SOURCES)
    if not video_key:
        notes.append("No Pexels or Pixabay key in the Asset Hub (Keys...): the B-roll is photos from Openverse and "
                     "Wikimedia; with a free key it is real video.")
    for number, moment in enumerate(moments, 1):
        if cancel_event is not None and cancel_event.is_set():
            break
        at = clock_ms(moment.get("at"))
        query = " ".join(str(moment.get("query") or "").split())[:60]
        if at is None or not query:
            continue
        if progress:
            progress(f"Finding B-roll {number} of {len(moments)}: \"{query}\"...")
        result = record = target = None
        rejected = []
        for _try in range(TRIES_PER_MOMENT):
            result = find(query, vertical=vertical, keys=keys, transport=transport, used=used, cache=cache,
                          islamic=islamic)
            if result is None:
                break
            used.add(f"{result['source']}:{result['id']}")
            target = folder / f"{_safe(result['source'])}-{_safe(result['id'])}{result.get('ext') or '.jpg'}"
            try:
                if not target.is_file() or target.stat().st_size == 0:
                    folder.mkdir(parents=True, exist_ok=True)
                    sources.BY_ID[result["source"]].download(transport, result, target,
                                                             key=keys.get(result["source"], ""))
                record = asdict(probe(target))
            except Exception as error:  # noqa: BLE001 - the next result is tried
                rejected.append(f"could not be fetched ({error})")
                record = None
                continue
            problem = photo_problem(target) if record.get("media_type") == "Image" else video_problem(target)
            if not problem:
                break
            rejected.append(problem)
            record = None
        if record is None:
            if rejected:
                notes.append(f"No usable B-roll found for \"{query}\" ({moment.get('at')}): "
                             f"{'; '.join(rejected[:3])}.")
            elif video_key:
                notes.append(f"No fitting stock video for \"{query}\" ({moment.get('at')}); left for an animation.")
            else:
                notes.append(f"No B-roll found for \"{query}\" ({moment.get('at')}).")
            continue
        try:
            verdict = policy.check_file(target, media_type=record.get("media_type"),
                                        duration_ms=record.get("duration_ms"))
            usable = bool(verdict.usable)
        except Exception as error:  # noqa: BLE001 - not checked means not used
            notes.append(f"The B-roll for \"{query}\" was left out: the content check could not run ({error}).")
            continue
        if not usable:
            notes.append(f"The B-roll for \"{query}\" was left out by the content check.")
            continue
        record["name"] = f"B-roll - {query}"[:80]
        made.append({"at_ms": at, "words": moment.get("words", ""), "query": query, "path": str(target),
                     "source": record, "kind": result.get("kind", ""), "origin": result["source"],
                     "asset_id": f"{result['source']}:{result['id']}", "licence": result.get("licence", ""),
                     "credit": result.get("credit", "") or result.get("creator", "")})
    if made:
        notes.append(f"{len(made)} B-roll shot(s) from free stock: "
                     + "; ".join(f"\"{item['query']}\" ({item['origin']}, {item['licence']})" for item in made[:8])
                     + ".")
    return made, notes
