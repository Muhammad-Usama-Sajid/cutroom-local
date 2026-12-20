"""Unmarked Quran recitation is found and protected BEFORE an Auto Edit plans (architecture audit, 17 Nov 2026; the fix
prompt's Phase 2 item 5: Complete Edit did not detect recitation by itself, so an unmarked recitation could be cut
like talk).

protect_steps(project, goal) runs Cutroom's own Quran matcher (quran_match.match: the transcript's Arabic words
against the verified Quran text, offline) on every recording with a transcript, and returns one media.protect_ranges
step per recording whose found recitation is not protected yet - the ranges already there plus the new ones, merged.
Every match is protected, the uncertain ones too: protecting costs nothing, a cut inside a verse is the worst
mistake (the Quran captions dialog protects them the same way). A video the owner set to "not Islamic"
(project.islamic_video "off") is not searched.

agent_runtime puts these steps FIRST in the plan (so the plan's checks already see the ranges, and applying the plan
marks them on the project inside the same AI edit and its undo).
"""

from __future__ import annotations

import logging

_LOG = logging.getLogger("cutroom")
MIN_RANGE_MS = 300  # A shorter match is not a recitation to protect.


def _merged(ranges) -> list[list[int]]:
    merged: list[list[int]] = []
    for start, end in sorted([int(start), int(end)] for start, end in ranges if int(end) > int(start)):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def found_ranges(source) -> list[tuple[int, int, str]]:
    """(start_ms, end_ms, reference) of the recitation quran_match finds in ``source``'s transcript (source time)."""
    import quran_match
    cues = [cue for cue in (getattr(source, "transcript", None) or []) if len(cue) >= 3]
    if not cues:
        return []
    found = []
    for item in quran_match.match(cues):
        start, end = int(item.start_ms), min(int(item.end_ms), int(source.duration_ms or item.end_ms))
        if end - start >= MIN_RANGE_MS:
            found.append((max(0, start), end, item.reference))
    return found


def protect_steps(project, goal: str = "", cancel=None) -> list:
    """media.protect_ranges steps for the recitation not protected yet (see the module's text); [] for a video set
    to "not Islamic", or when nothing new is found."""
    from auto_plan import Step
    if getattr(project, "islamic_video", "") == "off":
        return []
    steps = []
    for source in project.sources:
        if cancel is not None and cancel.is_set():
            break
        if source.media_type not in ("Video", "Audio") or not source.has_audio or not source.transcript:
            continue
        try:
            found = found_ranges(source)
        except Exception as error:  # noqa: BLE001 - the plan goes on with the ranges the owner marked
            _LOG.warning("Recitation search failed on %s: %s", source.name, error)
            continue
        old = _merged(source.protected_ranges or [])
        new = _merged(old + [[start, end] for start, end, _reference in found])
        if not found or new == old:
            continue
        references = ", ".join(dict.fromkeys(reference for _start, _end, reference in found))
        steps.append(Step("media.protect_ranges", {"source_id": source.id, "ranges": new},
                          reason=f"Quran recitation found in {source.name} ({references}): protected before the "
                                 "edit, so no cut, speed change or music touches it.", confidence=1.0))
    return steps


__all__ = ["MIN_RANGE_MS", "found_ranges", "protect_steps"]
