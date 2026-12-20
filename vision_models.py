"""Vision models on Cutroom's frames (docs/PHASE_B_VISION.md section 2; order of work step 14).

A module of its own beside vision.py (the frame sampler and its caches), so that the two are built apart. Everything
here asks a model that can see (``Provider.supports_images``) and caches what it said through the VisionStore:

  describe_shots(store, provider, path, shots)   one frame per shot (store.frames), a schema-held JSON answer per
                                                 group of frames: a sentence, the objects and a few tags per shot;
                                                 kept with store.save_scenes in <data>/vision/scenes/<content
                                                 key>.json, so a shot is described once; lines=True: a numbered
                                                 4 x 4 sheet and one short line per tile (fast on a 4B model)
  keep_loaded(provider)                          an Ollama model loaded now and kept loaded (keep_alive)
  descriptions(store, path)                     what is kept for a file (store.scenes), without a model
  search(store, words)                           the described shots that match words (word overlap; the
                                                 meaning-based index is step 18): [(path, start_ms, end_ms, score)]
  thumbnail_opinion(provider, frames)            a score 0..1 per frame as a thumbnail, which vision.thumbnail_scores
                                                 adds when a vision model is set
  look_at_sheets(provider, sheets)               the problems a vision model sees on contact sheets (vision.clip_sheets:
                                                 a grid per clip with the times), pinned to the tile's time - up to
                                                 MAX_IMAGES sheets a request, so the critic shows more than 8 moments
                                                 (plan v2 B5, section 6.4 row 11); describe_shots(sheet_shots=n)
                                                 sends n shots as one sheet instead of n single frames
  vision_provider(settings, ask)                 the vision task's provider, ready to look at frames - or the
                                                 sentence why not (none chosen, one that cannot see, frames to a paid
                                                 provider not allowed: asked once per provider, WHAT_LEAVES_FRAMES)

Vision improves results but never blocks a workflow: every refusal is a ProviderError with a sentence, raised before
anything is sent, and the callers carry on with the detectors. Like the store, a cancel event stops every loop
with RenderCancelled, and a set ``store.paused`` (playback) holds it between two requests.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import threading

from ai_providers import MAX_IMAGES, PROVIDERS, ProviderError, ask_consent
from media_engine import RenderCancelled

SHOTS_PER_REQUEST = 4   # Frames described in one request: small local models stay accurate with a few at a time.
SHOTS_PER_SHEET = 12    # Shots on one contact sheet when describe_shots sends sheets (a 4 x 3 grid).
# describe_shots(lines=True): a numbered 4 x 4 sheet and ONE short line per tile. Measured 15 Nov 2026 with
# qwen3.5:4b on the RTX 2060 (research r10): the answer's length is the cost, not the picture - pretty JSON for 9 tiles
# took 18-19 s, one line a tile 12 s for 9 and 9.5-11 s for 16 tiles (about 0.6 s a shot).
TILES_PER_SHEET = 16
TILE_WORDS = 8          # "what is shown" in at most this many words.
KEEP_ALIVE = "10m"      # keep_loaded(): Ollama keeps the model loaded this long (a cold load took 17 s).
MAX_WORDS = 12          # Objects and tags kept per shot.
NO_OPINION = None       # thumbnail_opinion's value for a frame the model gave no score for.

DESCRIBE_SYSTEM = (
    "You look at frames from a video, one frame per shot, for a video editor who searches the footage by what is in "
    "it. For every frame give: one plain sentence of what is seen (the people and what they do, the place, any "
    "words on screen), the main objects as single nouns, and a few tags (the setting, the shot size such as "
    "close-up or wide, indoor or outdoor, the mood). Do not guess who a person is. When the frames come as one "
    "contact sheet (a grid of numbered tiles with their times), each tile is one frame. Answer only with JSON that "
    "follows the schema, in English, with one entry per frame, numbered as in the request.")

SHEET_SYSTEM = (
    "You check contact sheets from a video editor's draft. Each sheet is a grid of numbered frames, left to right "
    "and top to bottom, with the frame's number and time under each tile. Name only what is wrong in a frame: a "
    "face or a person cut off by the edge, text cut off or unreadable, a caption covering a face, a black or empty "
    "frame, a frame out of focus or smeared by motion. Say nothing about a frame that is fine. Answer only with JSON "
    "that follows the schema: one entry per sheet, numbered as in the request, with its problems (an empty list "
    "when nothing is wrong), each problem naming the frame's number and one plain sentence.")
SHEET_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["sheets"],
    "properties": {"sheets": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["sheet", "problems"],
        "properties": {"sheet": {"type": "integer"},
                       "problems": {"type": "array", "items": {
                           "type": "object", "additionalProperties": False, "required": ["frame", "text"],
                           "properties": {"frame": {"type": "integer"}, "text": {"type": "string"}}}}}}}}}
DESCRIBE_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["shots"],
    "properties": {"shots": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["frame", "description", "objects", "tags"],
        "properties": {"frame": {"type": "integer"}, "description": {"type": "string"},
                       "objects": {"type": "array", "items": {"type": "string"}},
                       "tags": {"type": "array", "items": {"type": "string"}}}}}}}

LINES_SYSTEM = (
    "You look at a contact sheet from a video: a grid of numbered tiles, left to right and top to bottom, one tile "
    "per shot. For every tile write ONE line, in English, in this form and nothing else:\n"
    f"number|what is shown (at most {TILE_WORDS} words)|how many people|mood (one word)\n"
    "Example: 3|man speaking at a desk, books behind|1|serious\n"
    "Do not guess who a person is. One line per tile, in the tiles' order.")
LINES_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["lines"],
    "properties": {"lines": {"type": "array", "items": {"type": "string"}}}}

THUMBNAIL_SYSTEM = (
    "You judge frames from a video as candidates for its thumbnail. Score each frame from 0 (unusable) to 1 (an "
    "excellent thumbnail): sharp, well exposed, one clear subject; a face of a good size, eyes open, with an "
    "expression, scores high; motion blur, a half-closed eye, a cut-off head or text cut at the edge score low. "
    "Answer only with JSON that follows the schema, one entry per frame, numbered as in the request.")
THUMBNAIL_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["frames"],
    "properties": {"frames": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["frame", "score", "why"],
        "properties": {"frame": {"type": "integer"}, "score": {"type": "number"}, "why": {"type": "string"}}}}}}

_LOCK = threading.Lock()  # One writer of a scenes file at a time (the background analysis and a window's request).


# ----------------------------------------------------------------------------- the store's scene descriptions
def _root(store) -> Path:
    """<data>/vision of a VisionStore (its ``root``; else <its data_dir>/vision)."""
    root = getattr(store, "root", None)
    if root:
        return Path(root)
    data_dir = getattr(store, "data_dir", None)
    if data_dir:
        return Path(data_dir) / "vision"
    raise ProviderError("This frame store has no folder for its scene descriptions.")


def _kept(store, path) -> dict:
    """{(start_ms, end_ms): description} of what the store keeps for a file (store.scenes)."""
    items = store.scenes(path) or []
    return {(int(item["start_ms"]), int(item["end_ms"])): dict(item) for item in items
            if isinstance(item, dict) and "start_ms" in item and "end_ms" in item}


def _public(shot: dict) -> dict:
    public = {"start_ms": int(shot["start_ms"]), "end_ms": int(shot["end_ms"]),
              "description": str(shot.get("description") or ""), "objects": list(shot.get("objects") or []),
              "tags": list(shot.get("tags") or [])}
    for name in ("people", "mood"):  # Written by the one-line answers (describe_shots(lines=True)).
        if name in shot:
            public[name] = shot[name]
    return public


def _in_order(known: dict) -> list[dict]:
    return [known[span] for span in sorted(known)]


def descriptions(store, path) -> list[dict]:
    """The kept descriptions of a file's shots, in time order, without asking a model ([] when none):
    {"start_ms", "end_ms", "description", "objects", "tags"}."""
    try:
        return [_public(shot) for shot in _in_order(_kept(store, path))]
    except (OSError, RuntimeError):  # A missing file (the store's MediaError is a RuntimeError).
        return []


def _check(cancel) -> None:
    if cancel is not None and cancel.is_set():
        raise RenderCancelled("Operation cancelled.")


def _hold(store, cancel) -> None:
    """Wait while the window plays (store.paused), then go on unless cancelled."""
    wait = getattr(store, "wait_if_paused", None)
    if callable(wait):
        wait(cancel)
    _check(cancel)


# ----------------------------------------------------------------------------- describing shots
def _duration_ms(store, path) -> int | None:
    """A file's length: the store's (store.info, cached), else ffprobe's; None when neither can tell."""
    try:
        info = getattr(store, "info", None)
        if callable(info):
            return int(info(path).get("duration_ms") or 0) or None
        import media_engine
        return int(media_engine.probe_media(path).duration_ms) or None
    except Exception:  # noqa: BLE001 - no length known: the last shot's end stays at its start
        return None


def _spans(store, path, shots, duration_ms) -> list[tuple[int, int]]:
    """(start_ms, end_ms) of each shot. ``shots``: shot boundaries in ms (store.shots: the cuts, 0 excluded - the
    first shot starts at 0 and the last ends at the file's end), or (start, end) pairs, or dicts with
    start_ms / end_ms."""
    shots = list(shots or [])
    if shots and all(isinstance(shot, (int, float)) and not isinstance(shot, bool) for shot in shots):
        starts = sorted({0, *(int(shot) for shot in shots if shot >= 0)})
        end = duration_ms if duration_ms is not None else _duration_ms(store, path)
        if end is not None:
            starts = [start for start in starts if start < end] or [0]
        ends = starts[1:] + [int(end) if end is not None else starts[-1]]
        return list(zip(starts, ends))
    spans = []
    for shot in shots:
        if isinstance(shot, dict):
            start, end = shot.get("start_ms"), shot.get("end_ms")
        else:
            start, end = shot
        spans.append((int(start), max(int(start), int(end))))
    return spans


def _words(values) -> list[str]:
    words = []
    for value in values if isinstance(values, list) else []:
        word = " ".join(str(value).split()).strip().lower()[:40]
        if word and word not in words:
            words.append(word)
    return words[:MAX_WORDS]


def _clock(ms: int) -> str:
    return f"{ms // 60000}:{ms % 60000 / 1000:04.1f}"


def _can_see(provider) -> None:
    if provider is None:
        raise ProviderError("No vision model is chosen, so no frame was sent. That is optional: Cutroom's face and "
                            "scene detectors do this work; Auto Edit > Model Settings chooses one.")
    if not getattr(provider, "supports_images", False):
        cannot = getattr(provider, "cannot_see", None)
        raise ProviderError(cannot() if callable(cannot) else
                            "This model cannot see pictures, so no frame was sent. Choose a vision model in Auto "
                            "Edit > Model Settings.")


def _sheet_of(store, path, times, frames) -> Path:
    """One contact sheet of these frames (vision.contact_sheet), kept in <data>/vision/sheets/<key>/shots-<hash>.jpg
    and made once."""
    import vision
    digest = hashlib.sha256(",".join(str(ms) for ms in times).encode("ascii")).hexdigest()[:10]
    target = _root(store) / "sheets" / vision.sheet_key(path) / f"shots-{digest}.jpg"
    if not target.is_file():
        vision.contact_sheet(list(zip(times, frames)), target)
    return target


_LINE = re.compile(r"^\s*(?:tile\s*)?(\d+)\s*[|.):-]\s*(.*)$", re.IGNORECASE)


def parse_tile_line(text) -> tuple[int, str, int | None, str] | None:
    """One line of a one-line-per-tile answer, "number|what is shown|people|mood", as (number, what, people or
    None, mood); None for a line that does not start with a tile number or says nothing. Extra spaces, a missing
    people count or mood, and "Tile 3:" in place of "3|" are accepted; "what" is cut to TILE_WORDS words."""
    match = _LINE.match(str(text or ""))
    if not match:
        return None
    parts = [" ".join(part.split()) for part in match.group(2).split("|")]
    what = " ".join(parts[0].strip(" .\"'").split()[:TILE_WORDS]) if parts else ""
    if not what:
        return None
    people = None
    if len(parts) > 1:
        digits = re.match(r"\d+", parts[1])
        people = int(digits.group()) if digits else (0 if parts[1].lower() in ("none", "no", "nobody") else None)
    mood = re.sub(r"[^\w-]", "", parts[2].split()[0]).lower()[:20] if len(parts) > 2 and parts[2].split() else ""
    return int(match.group(1)), what, people, mood


def _line_answers(answer, group, times, model, path) -> dict:
    """{(start, end): kept description} from a LINES_SCHEMA answer for the tiles of ``group``."""
    answered = {}
    # qwen3.5:4b puts all the lines into ONE string with line breaks as often as one string a line (15 Nov 2026).
    found = [part for item in (answer or {}).get("lines") or [] for part in str(item).splitlines() if part.strip()]
    # A line without its tile number is not used, even when there is one line per tile: measured 15 Nov 2026, a
    # 16-line answer without numbers had skipped two tiles and repeated others, so its order was wrong.
    for line in found:
        parsed = parse_tile_line(line)
        if parsed is None or not 1 <= parsed[0] <= len(group):
            continue
        number, what, people, mood = parsed
        start, end = group[number - 1]
        if (start, end) in answered:
            continue  # The first line for a tile counts.
        answered[(start, end)] = {"start_ms": start, "end_ms": end, "description": what, "objects": [],
                                  "tags": [mood] if mood else [], "people": people, "mood": mood,
                                  "frame_ms": times[number - 1], "model": model, "path": str(path)}
    return answered


def describe_shots(store, provider, path, shots, *, duration_ms: int | None = None, cancel=None,
                   progress=None, sheet_shots: int = 0, lines: bool = False, frame_times=None) -> list[dict]:
    """A description of every shot of a file: [{"start_ms", "end_ms", "description", "objects", "tags"}] in the
    order of ``shots`` (see _spans for the forms it takes; store.shots(path) as it is, the first shot starting at
    0). One frame per shot - its middle - from ``store.frames``; up to SHOTS_PER_REQUEST frames per request, the
    answer held to DESCRIBE_SCHEMA. With ``sheet_shots`` (SHOTS_PER_SHEET, say) each request carries that many
    shots as ONE contact sheet (a numbered grid with the times) instead of single frames: more shots per request
    within the 8-picture limit, for a model that reads a grid well. Kept with ``store.save_scenes``
    (scenes/<content key>.json, read back with ``store.scenes``): a shot described before is not asked again, and
    each answered group is kept at once (a cancel keeps what was done). A shot the model left out comes back with
    an empty description and is asked again next time. ``progress(done, total)`` counts the shots asked;
    ``cancel`` (an event) stops between requests with RenderCancelled. A provider that cannot see raises
    ProviderError before anything is sent.

    ``lines``: the fast form for a small local model (research r10) - a numbered sheet of ``sheet_shots``
    (default TILES_PER_SHEET, a 4 x 4 grid) and ONE short line per tile, "number|what is shown|people|mood"
    (LINES_SYSTEM, parse_tile_line), held to LINES_SCHEMA (a list of strings). The description is the short
    "what", the mood its only tag, and "people" / "mood" are kept as well. Tiles the answer left out or garbled are
    asked once more in the same call, on a sheet of their own.

    ``frame_times``: the frame to show for each shot, in the order of ``shots`` (a frame the caller already has in
    the store's cache, say), in place of each shot's middle."""
    spans = _spans(store, path, shots, duration_ms)
    chosen = {}
    if frame_times is not None:
        chosen = {span: int(ms) for span, ms in zip(spans, frame_times) if ms is not None}
    with _LOCK:
        known = _kept(store, path)
    missing = [span for span in dict.fromkeys(spans) if span not in known]
    if missing:
        _can_see(provider)
    model = f"{getattr(provider, 'id', '?')}:{getattr(provider, 'model', '')}"
    if lines and not sheet_shots:
        sheet_shots = TILES_PER_SHEET
    per_request = max(1, int(sheet_shots)) if sheet_shots else SHOTS_PER_REQUEST
    groups = [missing[first:first + per_request] for first in range(0, len(missing), per_request)]
    asked = 0
    retried = not lines  # One more round for the tiles a one-line answer left out.
    while groups:
        group = groups.pop(0)
        _hold(store, cancel)
        times = [chosen.get((start, end), start + (end - start) // 2) for start, end in group]
        frames = list(store.frames(path, times, cancel=cancel))
        if len(frames) != len(group):
            raise ProviderError(f"Only {len(frames)} of {len(group)} frames of {Path(path).name} could be taken; "
                                "nothing was sent for them.")
        listed = [f"Frame {number}: the shot from {_clock(start)} to {_clock(end)}."
                  for number, (start, end) in enumerate(group, 1)]
        answered = {}
        if lines:
            images = [_sheet_of(store, path, times, frames)]
            request = (f"One contact sheet of {len(group)} tiles, numbered 1 to {len(group)} left to right and top "
                       f"to bottom. Write {len(group)} lines, one per tile, each starting with the tile's number "
                       "and a bar, like 1|...")
            answer = provider.complete_json(LINES_SYSTEM, request, LINES_SCHEMA, name="tiles", images=images)
            answered = _line_answers(answer, group, times, model, path)
        else:
            if sheet_shots:
                images = [_sheet_of(store, path, times, frames)]
                request = (f"One contact sheet of {len(group)} frames, one per shot, numbered 1 to {len(group)} left "
                           "to right and top to bottom, each with its number and time under it:\n" + "\n".join(listed))
            else:
                images = frames
                request = f"{len(group)} frames, one per shot, in this order:\n" + "\n".join(listed)
            answer = provider.complete_json(DESCRIBE_SYSTEM, request, DESCRIBE_SCHEMA, name="shots", images=images)
        for item in [] if lines else (answer or {}).get("shots") or []:
            if not isinstance(item, dict):
                continue
            try:
                number = int(item.get("frame"))
            except (TypeError, ValueError):
                continue
            text = " ".join(str(item.get("description") or "").split())[:400]
            if not 1 <= number <= len(group) or not text:
                continue
            start, end = group[number - 1]
            answered[(start, end)] = {"start_ms": start, "end_ms": end, "description": text,
                                      "objects": _words(item.get("objects")), "tags": _words(item.get("tags")),
                                      "frame_ms": times[number - 1], "model": model, "path": str(path)}
        with _LOCK:  # Read afresh: what another writer kept meanwhile stays.
            known = {**_kept(store, path), **answered}
            store.save_scenes(path, _in_order(known))
        asked += len(group)
        if not groups and not retried:
            retried = True
            left = [span for span in missing if span not in known]
            if left:
                groups = [left[first:first + per_request] for first in range(0, len(left), per_request)]
        if progress is not None:
            progress(min(asked, len(missing)), len(missing))
    if known and any(shot.get("path") != str(path) for shot in known.values()):
        with _LOCK:  # The same content under another name: search answers with the name in use now.
            known = {span: {**shot, "path": str(path)} for span, shot in _kept(store, path).items()}
            store.save_scenes(path, _in_order(known))
    return [_public(known[span]) if span in known else
            {"start_ms": span[0], "end_ms": span[1], "description": "", "objects": [], "tags": []}
            for span in spans]


# ----------------------------------------------------------------------------- search
_STOP = {"a", "an", "the", "of", "in", "on", "at", "to", "for", "from", "by", "with", "and", "or", "is", "are",
         "was", "were", "be", "it", "its", "this", "that", "these", "those", "some", "any", "there", "here", "who",
         "what", "where", "show", "find", "me", "shot", "shots", "clip", "clips", "frame", "frames", "video"}


def _forms(word: str) -> set[str]:
    """A word and the singulars it may be the plural of (dogs: dog; buses: bus; houses: house; cities: city), so
    that a plural and its singular match; a word of another script as it is."""
    forms = {word}
    if word.isascii() and len(word) > 3:
        if word.endswith("ies") and len(word) > 4:
            forms.add(word[:-3] + "y")
        if word.endswith("es"):
            forms.add(word[:-2])
        if word.endswith("s") and not word.endswith("ss"):
            forms.add(word[:-1])
    return forms


def _terms(text) -> list[str]:
    """The words that count in a text (or a list of texts): lower case, without common words and numbers."""
    if isinstance(text, (list, tuple)):
        text = " ".join(str(part) for part in text)
    words = re.findall(r"\w+", str(text or "").lower())
    return list(dict.fromkeys(word for word in words if word not in _STOP and not word.isdigit()))


def _all_forms(words) -> set[str]:
    return set().union(*(_forms(word) for word in words)) if words else set()


def _score(query: list[str], shot: dict) -> float:
    """Word overlap 0..1: a query word among the shot's objects or tags counts 1, in its sentence 0.6."""
    named = _all_forms(_terms(list(shot.get("objects") or []) + list(shot.get("tags") or [])))
    said = _all_forms(_terms(shot.get("description") or ""))
    found = sum(1.0 if _forms(word) & named else 0.6 if _forms(word) & said else 0.0 for word in query)
    return round(found / len(query), 4) if query else 0.0


def search(store, words, *, limit: int = 50) -> list[tuple[str, int, int, float]]:
    """The described shots of every file in the store that match ``words`` (text, or a list of words), best first:
    [(path, start_ms, end_ms, score 0..1)]. Word overlap with each shot's objects, tags (full weight) and sentence
    (0.6), plurals matched to singulars; common words ("the", "shot") are ignored. Nothing matching: []."""
    query = _terms(words)
    if not query:
        return []
    try:
        folder = _root(store) / "scenes"
        files = sorted(folder.glob("*.json")) if folder.is_dir() else []
    except (OSError, ProviderError):
        return []
    results = []
    for file in files:
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for shot in (data.get("scenes") or []) if isinstance(data, dict) else []:
            if not isinstance(shot, dict) or "start_ms" not in shot or "end_ms" not in shot:
                continue
            path = str(shot.get("path") or "")
            score = _score(query, shot)
            if score > 0:
                results.append((path, int(shot["start_ms"]), int(shot["end_ms"]), score))
    results.sort(key=lambda item: (-item[3], item[0], item[1]))
    return results[:max(0, int(limit))]


# ----------------------------------------------------------------------------- thumbnails
def thumbnail_opinion(provider, frames, *, cancel=None) -> list[float | None]:
    """A vision model's score 0..1 per frame as a thumbnail, in the order of ``frames`` (JPEG paths), asked in
    groups of at most MAX_IMAGES; NO_OPINION (None) for a frame it gave no score for (vision.thumbnail_scores then
    keeps its own measure). A provider that cannot see raises ProviderError before anything is sent; ``cancel``
    stops between groups (RenderCancelled)."""
    frames = list(frames or [])
    if not frames:
        return []
    _can_see(provider)
    scores: list[float | None] = [NO_OPINION] * len(frames)
    for first in range(0, len(frames), MAX_IMAGES):
        _check(cancel)
        group = frames[first:first + MAX_IMAGES]
        answer = provider.complete_json(THUMBNAIL_SYSTEM, f"{len(group)} frames, numbered 1 to {len(group)} in the "
                                        "order given. Score each as a thumbnail.", THUMBNAIL_SCHEMA,
                                        name="thumbnails", images=group)
        for item in (answer or {}).get("frames") or []:
            if not isinstance(item, dict):
                continue
            try:
                number, score = int(item.get("frame")), float(item.get("score"))
            except (TypeError, ValueError):
                continue
            if 1 <= number <= len(group) and score == score:  # Not NaN.
                scores[first + number - 1] = round(min(1.0, max(0.0, score)), 4)
    return scores


# ----------------------------------------------------------------------------- contact sheets for the critic
def look_at_sheets(provider, sheets, *, cancel=None) -> list[dict]:
    """What a vision model finds wrong on contact sheets (vision.clip_sheets: [{"clip_id", "sheet", "times"}]):
    [{"clip_id", "at_ms" (the tile's timeline time), "frame" (its number), "text", "sheet"}], in the order of the
    sheets. Up to MAX_IMAGES sheets go in one request, so one request checks up to 8 x 16 moments. A tile the
    model names outside the sheet is ignored. A provider that cannot see raises ProviderError before anything is
    sent; ``cancel`` stops between requests (RenderCancelled)."""
    sheets = [sheet for sheet in (sheets or []) if sheet.get("sheet")]
    if not sheets:
        return []
    _can_see(provider)
    problems = []
    for first in range(0, len(sheets), MAX_IMAGES):
        _check(cancel)
        group = sheets[first:first + MAX_IMAGES]
        lines = []
        for number, sheet in enumerate(group, 1):
            times = list(sheet.get("times") or [])
            lines.append(f"Sheet {number}: {len(times)} frames of one clip, from {_clock(times[0]) if times else '?'} "
                         f"to {_clock(times[-1]) if times else '?'}.")
        answer = provider.complete_json(SHEET_SYSTEM, f"{len(group)} contact sheets, numbered 1 to {len(group)} in "
                                        "the order given:\n" + "\n".join(lines), SHEET_SCHEMA, name="sheets",
                                        images=[Path(sheet["sheet"]) for sheet in group])
        for item in (answer or {}).get("sheets") or []:
            if not isinstance(item, dict):
                continue
            try:
                number = int(item.get("sheet"))
            except (TypeError, ValueError):
                continue
            if not 1 <= number <= len(group):
                continue
            sheet = group[number - 1]
            times = list(sheet.get("times") or [])
            for problem in item.get("problems") or []:
                if not isinstance(problem, dict):
                    continue
                try:
                    frame = int(problem.get("frame"))
                except (TypeError, ValueError):
                    continue
                text = " ".join(str(problem.get("text") or "").split())[:300]
                if not 1 <= frame <= len(times) or not text:
                    continue
                problems.append({"clip_id": sheet.get("clip_id", ""), "at_ms": int(times[frame - 1]),
                                 "frame": frame, "text": text, "sheet": str(sheet["sheet"])})
    return problems


# ----------------------------------------------------------------------------- the vision task's provider
class _LocalVision:
    """Cutroom's local model for vision: its server starts with the first request (on the caller's worker
    thread, as Auto Edit starts it), so asking for the provider never waits for the model to load."""

    def __init__(self, provider):
        self._provider = provider

    def __getattr__(self, name):
        return getattr(self._provider, name)

    @property
    def supports_images(self) -> bool:
        return self._provider.supports_images

    def complete_json(self, system, prompt, schema, **options):
        import ai_local
        try:
            ai_local.SERVER.ensure(cancel_event=options.get("cancel_event"))
        except ai_local.LocalModelError as error:
            raise ProviderError(str(error)) from error
        return self._provider.complete_json(system, prompt, schema, **options)


def vision_provider(settings, ask=None, *, mode: str | None = None, guard=None):
    """The vision task's provider (settings.choice("vision")), ready to look at frames; otherwise a ProviderError
    with the sentence why not, and nothing is sent: no vision model chosen, a provider or model that cannot see,
    or a paid provider the owner did not allow frames for. The frames notice (WHAT_LEAVES_FRAMES) is asked once
    per provider through ``ask(title, question) -> bool`` (the same consent path as Auto Edit's text notice,
    recorded apart as "frames"); without ``ask`` - a background job - nothing is asked and a provider not allowed
    yet is refused.

    ``mode`` (the video's "local" / "paid" / "mixed", ai_budget): the choice the mode routes vision to
    (settings.routed_choice) - Local never sends a frame off this PC; Paid and Mixed send frames to the paid
    provider. ``guard`` (an ai_budget.Guard): a paid provider is wrapped in a GuardedProvider, so every request is
    checked against the video's budget before it is sent (a used-up budget stops with BudgetStop, never a silent
    switch to another model)."""
    if mode is None:
        choice = settings.choice("vision")
    else:
        choice = settings.routed_choice("vision", mode)
        if choice is None:
            raise ProviderError("This video's AI mode sends pictures to a paid AI, but no paid AI is connected; no "
                                "frame was sent. Connect one in Auto Edit > Model Settings, or use Local.")
    info = PROVIDERS[choice["provider"]]
    provider = settings.provider("vision", choice) if mode is not None else settings.provider("vision")
    _can_see(provider)
    if info.leaves_pc and not ask_consent(settings, info.id, ask, "frames"):
        raise ProviderError(f"You did not allow sending frames to {info.title}; nothing was sent. Vision is optional: "
                            "the detectors on this PC do the work, and Auto Edit > Model Settings can choose a model "
                            "on this PC.")
    if info.leaves_pc and guard is not None:
        from ai_budget import GuardedProvider
        return GuardedProvider(provider, guard, info.id, choice.get("model") or getattr(provider, "model", ""),
                               task="vision")
    return _LocalVision(provider) if info.id == "local" else provider


def keep_loaded(provider, keep_alive: str = KEEP_ALIVE, *, timeout: float = 120.0) -> bool:
    """Ask an Ollama model on this PC to load now and stay loaded for ``keep_alive`` (Ollama's keep_alive), so a
    pass that asks it several times pays the cold load (17 s for qwen3.5:4b here) once, while other work runs.
    Only for the "ollama" provider at a loopback address; True when Ollama answered. Never raises (the first real
    request loads the model anyway)."""
    import urllib.parse
    import urllib.request
    endpoint = str(getattr(provider, "endpoint", "") or "")
    model = str(getattr(provider, "model", "") or "")
    if getattr(provider, "id", "") != "ollama" or not model:
        return False
    if (urllib.parse.urlsplit(endpoint).hostname or "") not in ("127.0.0.1", "localhost", "::1"):
        return False
    load = {"model": model, "keep_alive": keep_alive, "stream": False}
    try:  # The context the requests will ask for: another num_ctx makes Ollama load the model again (18-24 s).
        from ai_providers import ollama_context, ollama_facts
        load["options"] = {"num_ctx": ollama_context(ollama_facts(endpoint, model))}
    except Exception:  # noqa: BLE001 - Ollama's facts unknown: its default context
        pass
    body = json.dumps(load).encode("utf-8")
    request = urllib.request.Request(f"{endpoint.rstrip('/')}/api/generate", body,
                                     {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - loopback only
            response.read()
        return True
    except Exception:  # noqa: BLE001 - Ollama not running, an old version: the request loads it later
        return False


__all__ = ["DESCRIBE_SCHEMA", "KEEP_ALIVE", "LINES_SCHEMA", "NO_OPINION", "SHEET_SCHEMA", "SHOTS_PER_REQUEST",
           "SHOTS_PER_SHEET", "THUMBNAIL_SCHEMA", "TILES_PER_SHEET", "describe_shots", "keep_loaded",
           "look_at_sheets", "descriptions", "parse_tile_line", "search", "thumbnail_opinion", "vision_provider"]
