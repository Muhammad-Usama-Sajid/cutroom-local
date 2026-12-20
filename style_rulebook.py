"""The professional rule book (the owner, 18 Nov 2026: "did you convert them in rules, regulation, dos, donts, how,
when and why?").

Made from his training batch 1: 55 professional motion-edited Shorts (64 files, 24 minutes) measured on 15-16 Nov
2026 (docs/research/training-batch1/README.md). Two files:

  knowledge/training/batch1_techniques.json  the 58 techniques: what, how, when, why, how often, Cutroom's status
  knowledge/training/rulebook.json           12 general rules (do, don't, how, when, why, numbers), his channel's
                                             own rules, and a don't and a when-not for every technique

load()                    -> Rulebook (general rules, channel rules, the 58 techniques with every field)
targets(duration_ms)      -> the study's numbers for a video of that length
design_text(duration_ms)  -> the rule book as Claude's design request reads it: the general rules, the targets for
                             this video, and the techniques Cutroom can make (has / partial) with their don'ts
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path

FOLDER = Path(__file__).resolve().parent / "knowledge" / "training"
TECHNIQUES = FOLDER / "batch1_techniques.json"
RULEBOOK = FOLDER / "rulebook.json"
USABLE = ("has", "partial")      # Techniques Cutroom can make now (fully or in part).
CHANGE_EVERY_S = 1.1             # The study: something on screen changes about every 1.1 s.
STAGE_SHARE = 0.22               # The study: designed stages about a fifth of the time.
STILL_MAX_S = 1.5                # The study: nothing stands still longer than about 1.5 s.


@dataclass
class Rulebook:
    general: list
    channel: list
    techniques: list


def load() -> Rulebook:
    """The rule book: the study's techniques, each with its don't and when-not from rulebook.json."""
    study = json.loads(TECHNIQUES.read_text(encoding="utf-8"))
    book = json.loads(RULEBOOK.read_text(encoding="utf-8"))
    extra = book.get("techniques") or {}
    techniques = [{**item, **extra.get(item["id"], {})} for item in study.get("techniques") or []]
    return Rulebook(list(book.get("general") or []), list(book.get("channel") or []), techniques)


def targets(duration_ms: int) -> dict:
    """The study's numbers for a video of ``duration_ms``: changes on screen, seconds of designed stages, the
    longest still picture."""
    seconds = max(0.0, float(duration_ms or 0) / 1000)
    return {"seconds": round(seconds), "changes": round(seconds / CHANGE_EVERY_S),
            "stage_s": round(seconds * STAGE_SHARE), "still_max_s": STILL_MAX_S}


def design_text(duration_ms: int, *, islamic: bool = False, limit: int = 40) -> str:
    """The rule book for Claude's design request (see the module text). ``islamic``: his channel's rules lead."""
    book = load()
    aims = targets(duration_ms)
    lines = ["THE PROFESSIONAL RULE BOOK (measured on 55 professional motion-edited Shorts; follow it unless the "
             "owner's words or his channel's rules say otherwise):"]
    if islamic:
        lines += ["HIS CHANNEL'S RULES (they win over everything below):", *[f"- {rule}" for rule in book.channel]]
    for rule in book.general:
        lines.append(f"- {rule['title']}. DO: {rule['do']} DON'T: {rule['dont']} HOW: {rule['how']} WHEN: "
                     f"{rule['when']} WHY: {rule['why']}")
    lines.append(f"TARGETS: This {aims['seconds']} s video needs about {aims['changes']} changes on screen in all "
                 f"(cuts, caption cards, punch-ins, key words, B-roll, graphics, stages), about "
                 f"{aims['stage_s']} s of designed stages, and no still picture longer than {aims['still_max_s']} s "
                 "while he talks. Every new one-line caption card counts as a change, so the captions and cuts "
                 "already give most of them. Your zooms, B-roll and animations give the rest - one picture for "
                 "an idea his words name, never a piece only to reach this count (the owner, 4 Dec 2026: "
                 "\"things were put in, but not smartly\").")
    usable = [item for item in book.techniques if item.get("cutroom", {}).get("status") in USABLE]
    usable.sort(key=lambda item: item.get("rank", 99))
    lines.append("TECHNIQUES CUTROOM CAN MAKE (the most used first; name: when / how / don't / when not):")
    for item in usable[:limit]:
        lines.append(f"- {item['name']}: WHEN {item['when']} HOW {item['how'][:220]} DON'T: {item['dont']} WHEN NOT: "
                     f"{item['when_not']}")
    if not islamic:
        lines += ["HIS CHANNEL'S RULES:", *[f"- {rule}" for rule in book.channel]]
    return "\n".join(lines)


__all__ = ["CHANGE_EVERY_S", "Rulebook", "STAGE_SHARE", "STILL_MAX_S", "design_text", "load", "targets"]
