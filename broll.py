"""B-roll proposals (plan v2 Phase C "Semantic media index and B-roll proposals", step 18; the deferred "B-roll
assembly" row): for a talk on the timeline, shots from the Media Bin or the asset library offered for review at the
words they illustrate, cautiously, and placed only when the owner ticks them.

    anchors(project, clip_id, topics)     the talk's anchor words: spoken words longer than 3 letters that are not
                                          in the stop list (first time each is said), plus the planner's topics
    protected_spans(project)              the timeline stretches that show a protected part (recitation, quotations)
    threshold(scores, floor, margin)      the cautious bar for one anchor: above the floor AND far above the
                                          anchor's usual score (median + the model's margin, or + Z_MIN robust
                                          spreads)
    propose(project, clip_id, ...)        the proposals: anchor, time, shot, score, source and licence
    inserts_report(project)               the placed inserts still on the timeline, for an export or a report

Rules (docs/DECISIONS.md R07, R15, Q14, X1, 27): an insert never covers a protected part of any clip on the
timeline (recitation is seen, not hidden), its sound is always off (B-roll never brings music or other sound), and
it is placed only after the owner ticks it (broll.apply records "approved": "owner"). Fewer proposals are better
than wrong ones: an anchor without a clear winner gets none, two inserts keep MIN_GAP_MS apart, at most
MAX_PROPOSALS. Each insert lasts 2-4 s from the anchor word, on a "B-roll" video track right above the talk,
and is recorded in Project.broll_inserts (anchor word, source, licence, score, method, approval).
"""

from __future__ import annotations

from statistics import median

import semantic_index as index_module
from semantic_index import words_of

MIN_LETTERS = 4                # Anchor words are longer than 3 letters ...
STOP_WORDS = frozenset(words_of(
    # ... and not one of these (English and Urdu talk words that show nothing).
    "about above after again against also always another anything around because been before being below between "
    "both came come could does doing done down during each even every everything first from going gone good have "
    "having here himself into itself just know like little made make many maybe more most much must myself never "
    "next nothing once only other ours over people really right same should since some something still such sure "
    "take than that their them then there these they thing things think this those though through today together "
    "very want was were what when where which while will with without would year years your yours okay yeah well "
    "said says tell told look looking going thank thanks welcome everyone friends brother brothers sister sisters "
    "inshallah mashallah subhanallah alhamdulillah "
    "اور لیکن کیونکہ پھر ابھی یہاں وہاں جہاں کہاں کیسے کیوں ہمارے تمہارے آپ کے ساتھ والے والی جائے سکتے سکتا "
    "چاہیے ہوتا ہوتی ہوتے رہے رہا رہی گئے گیا گئی کرتے کرنا کرتا کرتی دیکھیں بھائیو"))
MIN_MS, DEFAULT_MS, MAX_MS = 2000, 3000, 4000
MIN_GAP_MS = 6000              # Two inserts keep at least this much talk between them.
MAX_PROPOSALS = 12
MAX_ANCHORS = 80
Z_MIN = 3.0                    # A picture match must stand this many robust spreads above the anchor's median.
MIN_SPREAD = 0.02              # The smallest spread assumed (a flat score list is not a reason to believe).
WORDS_FLOOR = 0.45             # The words search's bar: a name or tag match (0.6 at most), never a spoken word only.
TRACK_NAME = "B-roll"
RECORD_KEYS = ("clip_id", "anchor", "at_ms", "duration_ms", "source_id", "asset_id", "name", "origin", "licence",
               "credit", "score", "method", "approved", "sequence")


# ----- the talk -------------------------------------------------------------------------------------------------------
def _talk(project, clip_id: str):
    clip = project.clip(clip_id)
    source = project.source(clip.source_id)
    if clip.is_group or source.media_type not in ("Video", "Audio"):
        raise ValueError("Choose the talk's clip (a video or sound recording) on the timeline.")
    return clip, source


def _to_timeline(clip, media_ms: int) -> int:
    return clip.start_ms + round((media_ms - clip.in_ms) / (clip.speed or 1.0))


def anchors(project, clip_id: str, topics=()) -> list[dict]:
    """[{"word", "at_ms", "end_ms"}] in timeline time: each anchor word the first time the clip plays it, and each
    topic (a word or phrase from the AI planner) where its first word is first said. Words inside a protected
    part are left out (nothing may cover them)."""
    clip, source = _talk(project, clip_id)
    span_end = clip.in_ms + round(clip.duration_ms * (clip.speed or 1.0))
    said = [(int(start), int(end), str(text)) for start, end, text in (source.transcript_words or [])
            if clip.in_ms <= int(start) < span_end]
    if not said and source.transcript:
        for start, end, text in source.transcript:  # Cues without word timings: each word at its cue's start.
            if clip.in_ms <= int(start) < span_end:
                said.extend((int(start), int(end), word) for word in str(text).split())
    protected = protected_spans(project)
    found: dict[str, dict] = {}
    for start, end, text in sorted(said):
        for word in words_of(text):
            if len(word) < MIN_LETTERS or word in STOP_WORDS or word.isdigit() or word in found:
                continue
            at = _to_timeline(clip, start)
            if _overlaps(protected, at, at + MIN_MS):
                continue
            found[word] = {"word": word, "at_ms": at, "end_ms": _to_timeline(clip, max(end, start + 1))}
    result = list(found.values())
    for topic in topics or ():
        words = [word for word in words_of(topic) if word not in STOP_WORDS]
        if not words or " ".join(words) in found:
            continue
        place = found.get(words[0]) or next((item for item in result if item["word"] in words), None)
        if place is not None:
            result.append({"word": " ".join(words), "at_ms": place["at_ms"], "end_ms": place["end_ms"]})
    result.sort(key=lambda item: item["at_ms"])
    return result[:MAX_ANCHORS]


# ----- protected parts ------------------------------------------------------------------------------------------------
def _merge(spans) -> list[list[int]]:
    merged: list[list[int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def protected_spans(project) -> list[list[int]]:
    """The timeline stretches [start, end) that show a protected part of their media (Protected Source Ranges, and
    the Auto Edit plan's own protected ranges), over every enabled clip."""
    plan = getattr(project, "auto_edit_plan", None)
    spans = []
    for clip in project.clips:
        if clip.is_group or not clip.enabled:
            continue
        try:
            source = project.source(clip.source_id)
        except ValueError:
            continue
        ranges = [list(item) for item in (source.protected_ranges or [])]
        if plan is not None and getattr(plan, "source_id", "") == source.id:
            ranges += [list(item) for item in plan.protected_ranges]
        span_end = clip.in_ms + round(clip.duration_ms * (clip.speed or 1.0))
        for start, end in ranges:
            low, high = max(int(start), clip.in_ms), min(int(end), span_end)
            if low < high:
                spans.append([_to_timeline(clip, low), _to_timeline(clip, high)])
    return _merge(spans)


def _overlaps(spans, start: int, end: int) -> bool:
    return any(low < end and high > start for low, high in spans)


# ----- the cautious bar -----------------------------------------------------------------------------------------------
def threshold(scores, floor: float, margin: float | None = None) -> float:
    """The bar one anchor's best shot must pass: at least ``floor`` (the model's lowest believable score) and well
    above the median score of all the shots for that anchor - a shot must stand out from the rest, not only be
    "near". "Well above": ``margin`` when the model gives one (SigLIP 2: 0.055, measured; docs/research/
    semantic-index.md), else Z_MIN robust spreads (1.4826 x the median absolute deviation, at least MIN_SPREAD).
    A fixed margin suits SigLIP's small cosines: with several right pictures among few, the spread grows and the
    spread rule refused them all (3 of 20 right answers on the 8 golden B-roll frames; 11 with the margin)."""
    values = [float(value) for value in scores]
    if not values:
        return float("inf")
    middle = median(values)
    if margin is not None:
        return max(float(floor), middle + float(margin))
    spread = max(MIN_SPREAD, 1.4826 * median(abs(value - middle) for value in values))
    return max(float(floor), middle + Z_MIN * spread)


# ----- proposals ------------------------------------------------------------------------------------------------------
def _picture_candidates(index, embedder, anchor: dict) -> list[dict]:
    vector = index_module.query_vector(embedder, anchor["word"])
    if vector is None or not len(index):
        return []
    scores = index.scores(vector)
    bar = threshold(scores, getattr(embedder, "floor", 0.0), getattr(embedder, "margin", None))
    hits = index_module.picture_hits(index, vector, top=3, why=f"looks like \"{anchor['word']}\"")
    return [hit for hit in hits if hit["score"] >= bar]


def _words_candidates(project, anchor: dict, items, shots_of_item) -> list[dict]:
    hits = index_module.words_search(project, anchor["word"], items=items, shots_of_item=shots_of_item)
    return [hit for hit in hits if hit["score"] >= WORDS_FLOOR][:3]


def _placement(hit: dict, at: int, limit: int) -> tuple[int, int] | None:
    """(in_ms, duration_ms) of an insert from ``at`` that ends by ``limit``, or None when 2 s do not fit."""
    room = min(MAX_MS, limit - at)
    if hit["still"]:
        duration = min(DEFAULT_MS, room)
        return (0, duration) if duration >= MIN_MS else None
    length = hit["end_ms"] - hit["start_ms"]
    duration = min(DEFAULT_MS, room, length)
    if duration < MIN_MS:
        duration = min(room, length)
        if duration < MIN_MS:
            return None
    start = min(max(hit["start_ms"], hit["key_ms"] - duration // 2), hit["end_ms"] - duration)
    return max(0, start), duration


def _taken(project) -> list[list[int]]:
    """The timeline stretches already covered by a recorded B-roll insert that is still on the timeline."""
    clips = {clip.id: clip for clip in project.clips}
    return _merge([[clips[item["clip_id"]].start_ms, clips[item["clip_id"]].end_ms]
                   for item in getattr(project, "broll_inserts", []) or [] if item.get("clip_id") in clips])


def propose(project, clip_id: str, *, topics=(), embedder=None, store=None, cache_dir=None, library=None,
            limit: int = MAX_PROPOSALS) -> dict:
    """{"proposals": [...], "method", "note", "anchors": n}: for each anchor word, the best shot from the Media
    Bin or the library that passes the cautious bar, placed 2-4 s from the word inside the talk clip, never over a
    protected part, MIN_GAP_MS apart, best first, at most ``limit``. Nothing changes; broll.apply places the
    ticked ones."""
    if type(limit) is not int or not 1 <= limit <= MAX_PROPOSALS:
        raise ValueError(f"Ask for 1 to {MAX_PROPOSALS} proposals.")
    clip, source = _talk(project, clip_id)
    words = anchors(project, clip_id, topics)
    if not words:
        return {"proposals": [], "method": "", "anchors": 0,
                "note": "The talk has no transcript words here yet: transcribe it first (the Transcript panel)."}
    index = None
    if embedder is not None and getattr(embedder, "supports_text", False):
        index = index_module.build_index(project, embedder=embedder, store=store, cache_dir=cache_dir,
                                         library=library, exclude_sources=(source.id,), compute=False)
        pending = index.pending
        method, note = ("picture and words", index_module.PARTLY_NOTE) if pending else ("picture", "")
    else:
        pending = index_module.media_items(project, library, exclude_sources=(source.id,))
        method = "words"
        note = index_module.NO_MODEL_NOTE if embedder is None else index_module.NO_TEXT_NOTE
    shots_of_item = (lambda item: index.shots_by_path.get(item["path"])) if index is not None else None
    candidates = []
    for anchor in words:
        hits = _picture_candidates(index, embedder, anchor) if index is not None else []
        if pending:
            hits += _words_candidates(project, anchor, pending, shots_of_item)
        for hit in hits:
            candidates.append((hit["score"], anchor, hit))
    candidates.sort(key=lambda row: (-row[0], row[1]["at_ms"]))
    blocked = _merge(protected_spans(project) + _taken(project))
    chosen, used_shots = [], set()
    for score, anchor, hit in candidates:
        if len(chosen) >= limit:
            break
        at = anchor["at_ms"]
        shot_key = (hit["source_id"] or hit["asset_id"], hit["start_ms"])
        if shot_key in used_shots or at < clip.start_ms:
            continue
        upcoming = [low for low, _high in blocked if low > at]
        end_limit = min([clip.end_ms, *upcoming])
        place = _placement(hit, at, end_limit)
        if place is None:
            continue
        in_ms, duration = place
        if _overlaps(blocked, at, at + duration):
            continue
        if any(item["at_ms"] - MIN_GAP_MS < at + duration and at - MIN_GAP_MS < item["at_ms"] + item["duration_ms"]
               for item in chosen):
            continue
        used_shots.add(shot_key)
        chosen.append({"anchor": anchor["word"], "at_ms": at, "duration_ms": duration, "origin": hit["origin"],
                       "source_id": hit["source_id"], "asset_id": hit["asset_id"], "path": hit["path"],
                       "name": hit["name"], "in_ms": in_ms, "key_ms": hit["key_ms"], "score": hit["score"],
                       "method": hit["method"], "why": hit["why"], "licence": hit["licence"],
                       "credit": hit["credit"]})
    chosen.sort(key=lambda item: item["at_ms"])
    return {"proposals": chosen, "method": method, "note": note, "anchors": len(words)}


def inserts_report(project) -> list[dict]:
    """The recorded B-roll inserts whose clip is still in the active sequence, in timeline order, each with its
    clip's current start - for an export's credits or a report (anchor word, source, licence, approval)."""
    clips = {clip.id: clip for clip in project.clips}
    rows = [{**item, "start_ms": clips[item["clip_id"]].start_ms}
            for item in getattr(project, "broll_inserts", []) or [] if item.get("clip_id") in clips]
    return sorted(rows, key=lambda row: row["start_ms"])


# ----- the Editor commands --------------------------------------------------------------------------------------------
def propose_broll(self, clip_id: str, topics: list | None = None, limit: int = MAX_PROPOSALS) -> dict:
    """B-roll proposals for the talk clip: for each anchor word of its transcript (and each topic given), the best
    picture from the Media Bin or the asset library that passes the cautious bar, 2-4 s from the word, never over a
    protected part. Returns {"proposals": [{anchor, at_ms, duration_ms, source_id / asset_id, name, in_ms, score,
    method, why, licence, credit}], "method", "note", "anchors"}. Changes nothing: broll.apply places the ticked
    ones."""
    if topics is not None and (not isinstance(topics, list) or len(topics) > 40
                               or any(not isinstance(item, str) or len(item) > 80 for item in topics)):
        raise ValueError("Topics are a list of at most 40 short words or phrases.")
    return propose(self.project, clip_id, topics=topics or (), embedder=index_module.current_embedder(),
                   store=index_module.STORE, cache_dir=index_module.CACHE_DIR,
                   library=index_module.library_or_none(), limit=limit)


def _checked(project, proposal) -> dict:
    if not isinstance(proposal, dict):
        raise ValueError("Each proposal is one record from broll.propose.")
    source_id = proposal.get("source_id")
    if not isinstance(source_id, str) or not source_id:
        raise ValueError("Add the library picture to the Media Bin first; then its proposal can be placed.")
    source = project.source(source_id)
    if source.media_type not in index_module.VISUAL_TYPES or not source.has_video or source.graphic is not None:
        raise ValueError(f"{source.name} has no picture to show as B-roll.")
    at, duration, in_ms = proposal.get("at_ms"), proposal.get("duration_ms"), proposal.get("in_ms", 0)
    if any(type(value) is not int for value in (at, duration, in_ms)):
        raise ValueError("A proposal's times are whole milliseconds.")
    if not MIN_MS <= duration <= MAX_MS or at < 0:
        raise ValueError("A B-roll insert lasts 2 to 4 seconds.")
    if source.media_type == "Image":
        in_ms = 0
    elif not 0 <= in_ms <= max(0, source.duration_ms - duration):
        raise ValueError(f"The shot of {source.name} is not that long.")
    anchor = proposal.get("anchor", "")
    score = proposal.get("score", 0.0)
    if not isinstance(anchor, str) or not anchor.strip() or len(anchor) > 80:
        raise ValueError("Each insert keeps its anchor word.")
    if type(score) not in (int, float) or not -1.0 <= float(score) <= 1.0:
        raise ValueError("A proposal's score is from -1 to 1.")
    text = {key: str(proposal.get(key, "") or "")[:200] for key in ("asset_id", "origin", "licence", "credit",
                                                                     "method")}
    return {"source": source, "at_ms": at, "duration_ms": duration, "in_ms": in_ms, "anchor": anchor.strip(),
            "score": round(float(score), 4), **text}


def _fill(project, clip, source) -> None:
    """A picture whose shape is not the frame's (a 16:9 stock video in a 9:16 Short) fills the frame, centred - a
    Transform at tracking.fill_scale, as a Short's own clips are filled (auto_plan._fill_vertical). Proof run 4
    (2 Dec 2026): every Pixabay clip came as a thin strip with black bars above and below, and Claude's review had
    to spend a round on it."""
    width, height = int(getattr(source, "width", 0) or 0), int(getattr(source, "height", 0) or 0)
    if not width or not height or (width > height) == (project.width > project.height):
        return
    from effects import EFFECT_SPECS, new_effect
    import tracking
    low, high = EFFECT_SPECS["transform"]["ranges"]["scale"]
    transform = new_effect("transform")
    transform.params.update(anchor_x=0.5, anchor_y=0.5, x=0.0, y=0.0,
                            scale=max(low, min(high, round(tracking.fill_scale(project, source), 4))))
    clip.effects.insert(0, transform)


def apply_broll(self, clip_id: str, proposals: list) -> list:
    """Place the B-roll proposals the owner ticked (records from broll.propose) on a "B-roll" video track right
    above the talk clip's track (made when missing), each for its 2-4 s from its anchor word, sound off, and record
    each insert in the project (anchor word, source, licence, score, approved by the owner). Refused when an insert
    would cover a protected part (recitation) or another clip on the B-roll track. One undo. Returns the new clip
    ids."""
    from project import Clip, Track, new_id
    if not isinstance(proposals, list) or not 1 <= len(proposals) <= 50:
        raise ValueError("Tick 1 to 50 proposals to place.")

    def change(project) -> list:
        talk, _source = _talk(project, clip_id)
        talk_track = project.track(talk.track_id)
        if talk_track.kind != "Video":
            raise ValueError("B-roll goes above a talk on a video track; place the talk's video first.")
        items = sorted((_checked(project, proposal) for proposal in proposals), key=lambda item: item["at_ms"])
        protected = protected_spans(project)
        for item in items:
            if _overlaps(protected, item["at_ms"], item["at_ms"] + item["duration_ms"]):
                raise ValueError(f"The insert for \"{item['anchor']}\" would cover a protected part (recitation "
                                 "or a quotation). It is never covered.")
        for first, second in zip(items, items[1:]):
            if second["at_ms"] < first["at_ms"] + first["duration_ms"]:
                raise ValueError("Two ticked inserts overlap; untick one of them.")
        position = project.tracks.index(talk_track)
        track = next((item for item in project.tracks[position + 1:] if item.kind == "Video"
                      and item.name == TRACK_NAME and not item.locked), None)
        if track is None:
            track = Track(new_id(), TRACK_NAME, "Video")
            project.tracks.insert(position + 1, track)
        lane = [item for item in project.clips if item.track_id == track.id]
        created = []
        for item in items:
            start, end = item["at_ms"], item["at_ms"] + item["duration_ms"]
            if any(other.start_ms < end and other.end_ms > start for other in lane):
                raise ValueError(f"The {TRACK_NAME} track already has a clip at {start / 1000:g} s; move it or "
                                 "untick that insert.")
            source = item["source"]
            insert = Clip(new_id(), source.id, track.id, start, item["in_ms"], item["duration_ms"])
            insert.sound = False                     # B-roll never brings its own sound (music, noise).
            _fill(project, insert, source)
            insert.label = f"B-roll: {item['anchor']}"[:80]
            project.clips.append(insert)
            lane.append(insert)
            created.append(insert.id)
            project.broll_inserts.append({
                "clip_id": insert.id, "anchor": item["anchor"], "at_ms": start, "duration_ms": item["duration_ms"],
                "source_id": source.id, "asset_id": item["asset_id"], "name": source.name,
                "origin": item["origin"] or "bin", "licence": item["licence"], "credit": item["credit"],
                "score": item["score"], "method": item["method"] or "words", "approved": "owner",
                "sequence": project.sequence_name})
        return created
    return self._change(change)


METHODS = {"propose_broll": propose_broll, "apply_broll": apply_broll}


def attach(editor_class) -> None:
    """Give the Editor the broll.propose and broll.apply command methods."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


__all__ = ["DEFAULT_MS", "MAX_MS", "MIN_MS", "MIN_GAP_MS", "RECORD_KEYS", "STOP_WORDS", "TRACK_NAME", "anchors",
           "apply_broll", "attach", "inserts_report", "propose", "propose_broll", "protected_spans", "threshold"]
