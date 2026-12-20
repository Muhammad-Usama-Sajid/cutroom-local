"""Vidu's self-check (the owner, 17 Nov 2026: Vidu looks at its own result and fixes its mistakes before it says
Done; the fix prompt's Phase 4.3 "render - look - fix").

After the plan is built and checked on a copy, a few frames of that copy are drawn where its graphics are, and the
planning model - when it sees pictures (Claude (CLI) reads them with its Read tool) - lists what a professional
editor would not accept: a piece over the face or over the captions, words cut off or unreadable, a piece that does
not match what is said, colours that clash, two things fighting for attention. Each problem names its step and one
fix Cutroom can make by itself: move it (up, down, left, right, or to another moment), make it smaller or bigger,
give it new words, or - only for a professional's reason (review_loop.REMOVE_REASONS) - remove the step. One round.
The owner's proof (20 Nov 2026): the self-check took out graphics "on the turban" or with a poor text although he
asked for motion graphics; a weak piece is fixed first, as in Claude's review of the finished edit.

review(provider, project, steps, ...) -> [Problem]
apply(steps, problems) -> (steps, the indexes to leave out, notes)
"""

from __future__ import annotations

import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from review_loop import REMOVE_REASONS, wants_motion

MAX_FRAMES = 8
FIXES = ("ok", "remove", "move_up", "move_down", "move_left", "move_right", "smaller", "bigger", "new_words",
         "retime")
NOT_REMOVED = "not a removal"
STEP_MOVE = 0.15      # A move up / down / left / right: this share of the frame.
SIZE_STEP = 0.8       # Smaller: this much of its size; bigger: its size divided by this.
GRAPHIC_COMMANDS = ("engine.render_layer", "graphic.insert_ui_moment", "graphic.insert_motion_overlay",
                    "title.insert_motion", "graphic.add", "kinetic.insert", "captions.insert_template")
SYSTEM = ("You are a senior video editor checking a draft before it goes to the client. You look at frames of the "
          "draft and list only real problems a professional would not accept. Answer with one JSON object that "
          "follows the schema.")
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["problems"],
          "properties": {"problems": {"type": "array", "maxItems": 12, "items": {
              "type": "object", "additionalProperties": False,
              "required": ["frame", "step", "what", "fix", "reason", "words", "start_ms"],
              "properties": {"frame": {"type": "integer"}, "step": {"type": "integer"},
                             "what": {"type": "string", "maxLength": 240},
                             "fix": {"type": "string", "enum": list(FIXES)},
                             "reason": {"type": "string", "enum": [*REMOVE_REASONS, NOT_REMOVED]},
                             "words": {"type": "string", "maxLength": 80},
                             "start_ms": {"type": "integer"}}}}}}


@dataclass
class Problem:
    frame: int
    step: int          # Index into the plan's steps (-1: none named)
    what: str
    fix: str
    reason: str = ""   # A removal's professional reason (REMOVE_REASONS)
    words: str = ""    # new_words: the words he says that the piece shows instead
    start_ms: int = -1  # retime: the piece's new start on the timeline

    def to_dict(self) -> dict:
        return asdict(self)


def _seconds(ms: int) -> str:
    return f"{int(ms) // 60000}:{int(ms) / 1000 % 60:04.1f}"


def _graphic_steps(steps) -> list[tuple[int, object]]:
    return [(index, step) for index, step in enumerate(steps)
            if not getattr(step, "error", "") and step.cmd in GRAPHIC_COMMANDS and step.cmd != "captions.insert_template"]


def _shown_words(step) -> str:
    args = step.args
    for key in ("text", "words"):
        if isinstance(args.get(key), str) and args[key].strip():
            return args[key][:80]
    inner = args.get("props") or args.get("params") or {}
    words = [str(value) for value in inner.values() if isinstance(value, str) and value.strip()][:3]
    return " / ".join(words)[:80]


def frame_times(steps, duration_ms: int, limit: int = MAX_FRAMES) -> list[tuple[int, int]]:
    """[(timeline ms, step index)] - one frame inside each graphic (a little after its start, when it is in), at
    most ``limit``; a step whose time is unknown is skipped."""
    found = []
    for index, step in _graphic_steps(steps):
        start = step.args.get("start_ms")
        if not isinstance(start, int):
            continue
        # A render's length is known only once it is made: 3 s, so the frame is taken after a count-up has
        # settled (the first natural edits, 17 Nov 2026: "980+" was judged against the spoken 1000).
        length = step.args.get("duration_ms") if isinstance(step.args.get("duration_ms"), int) else (
            3000 if step.cmd == "engine.render_layer" else 2000)
        found.append((min(max(0, duration_ms - 40), start + int(0.6 * length)), index))
    return found[:limit]


def request(times, steps, said: str = "", words: str = "") -> str:
    """The self-check's request: the frames and their steps, what is said, the owner's words, and the fixes - a
    weak graphic is fixed before it is removed (the same guidance as Claude's review of the finished edit)."""
    lines = ["Frames of the draft, in order (one picture file per frame):"]
    for number, (at, index) in enumerate(times, 1):
        step = steps[index]
        start = step.args.get("start_ms")
        lines.append(f"Frame {number}: at {_seconds(at)}, showing step {index} ({step.cmd}: {_shown_words(step)})"
                     + (f", from {_seconds(start)}" if isinstance(start, int) else ""))
    if words:
        lines += ["", f"THE OWNER'S WORDS: \"{' '.join(str(words).split())[:1200]}\""]
    if said:
        lines += ["", "What is said in the video (the transcript, short):", said[:3000]]
    lines += ["", "List only real problems a professional editor would fix before delivery: a graphic over the "
              "speaker's face or over the captions (his face: his eyes, nose, mouth, beard); words cut off by the "
              "frame edge or unreadable on the picture; a graphic that does not match what is said at that moment; clashing "
              "colours; two things fighting for attention. A graphic on his turban or above his head is NOT on his "
              "face: move it a little if it crowds him.",
              "",
              ("The owner asked for motion graphics: they are part of the edit he wants. " if wants_motion(words)
               else "") + "FIX a weak graphic before you remove it: move_up / move_down / move_left / move_right "
              "(the graphic moves 15 % of the frame), smaller or bigger, new_words (\"words\": the key words he "
              "really says there, never a broken piece of a sentence, never a name he does not say) or retime "
              "(\"start_ms\": the moment he says its words). Remove a step only when no fix can save it, with the "
              "reason (" + " / ".join(REMOVE_REASONS) + "); every other fix has the reason \"" + NOT_REMOVED + "\".",
              "",
              "For each problem: the frame number, the step number, what is wrong in one plain sentence, one fix "
              "(ok: no fix possible here), the reason, \"words\" (\"\" unless new_words) and \"start_ms\" (-1 unless "
              "retime). An empty list when the frames are fine."]
    return "\n".join(lines)


def render(project, times, folder: Path, height: int = 640) -> list[Path]:
    from media_engine import render_frame
    paths = []
    for number, (at, _index) in enumerate(times, 1):
        path = Path(folder) / f"check_{number:02d}.png"
        render_frame(project, at, path, height=height, overwrite=True)
        paths.append(path)
    return paths


def review(provider, project, steps, *, said: str = "", words: str = "", cancel_event=None, progress=None,
           answers=None) -> list[Problem]:
    """The model's problems with the draft ``project`` (``steps`` applied); [] when it cannot see, nothing is
    shown, or it fails. ``words``: the owner's words. ``answers``: a list the model's whole answer is appended to
    (the edit's journal keeps it). A removal without one of the professional's reasons is not made (the fix becomes
    "ok", its sentence kept)."""
    if provider is None or getattr(provider, "supports_images", False) is not True:
        return []
    times = frame_times(steps, int(getattr(project, "duration_ms", 0) or 0))
    if not times:
        return []
    import auto_plan
    from ai_providers import purpose
    if progress:
        progress(f"Vidu is looking at {len(times)} frames of its own draft...")
    with tempfile.TemporaryDirectory(prefix="cutroom-selfcheck-") as folder:
        try:
            pictures = render(project, times, Path(folder))
            with purpose("the self-check of the draft"):  # A look at the pictures: the chosen model (Opus).
                answer = auto_plan.ask(provider, SYSTEM, request(times, steps, said, words), SCHEMA,
                                       progress=progress, cancel_event=cancel_event, what="the self-check",
                                       images=[str(path) for path in pictures])
        except Exception:  # noqa: BLE001 - the draft stands as checked by the rules
            if cancel_event is not None and cancel_event.is_set():
                raise
            return []
    if answers is not None and isinstance(answer, dict):
        answers.append({"frames": [{"frame": number, "at_ms": at, "step": index}
                                   for number, (at, index) in enumerate(times, 1)], "answer": answer})
    found = []
    for item in (answer or {}).get("problems", []) if isinstance(answer, dict) else []:
        if not isinstance(item, dict) or item.get("fix") not in FIXES:
            continue
        step = item.get("step") if isinstance(item.get("step"), int) else -1
        if not 0 <= step < len(steps):
            step = -1
        reason = str(item.get("reason") or "")
        fix = item["fix"]
        if fix == "remove" and "reason" in item and reason not in REMOVE_REASONS:
            fix = "ok"  # No professional's reason: the graphic stays (the owner asked for them).
        start = item.get("start_ms")
        found.append(Problem(int(item.get("frame") or 0), step, " ".join(str(item.get("what") or "").split())[:240],
                             fix, reason if fix == "remove" else "",
                             " ".join(str(item.get("words") or "").split())[:80],
                             int(start) if isinstance(start, int) and not isinstance(start, bool) else -1))
    return found


def _place(args) -> dict | None:
    """The dict that holds a graphic's y / size: its props (Remotion), params (ui moment) or the args themselves."""
    for key in ("props", "params"):
        if isinstance(args.get(key), dict):
            return args[key]
    return args


def apply(steps, problems) -> tuple[list, set, list[str]]:
    """(the steps with each problem's fix made - a step named twice gets its first fix only -, the indexes of the
    steps to leave out (they keep their place, so the plan's step groups stay right), notes in plain words)."""
    from dataclasses import replace
    steps, notes, done = list(steps), [], set()
    removed = set()
    for problem in problems:
        if problem.fix == "ok" or problem.step < 0 or problem.step in done:
            continue
        done.add(problem.step)
        step = steps[problem.step]
        shown = _shown_words(step)
        named = f"step {problem.step} ({step.cmd}" + (f": \"{shown}\"" if shown else "") + ")"
        if problem.fix == "remove":
            removed.add(problem.step)
            notes.append(f"Self-check: removed {named} - "
                         + (f"{problem.reason}: " if problem.reason else "") + problem.what)
            continue
        args = {key: (dict(value) if isinstance(value, dict) else value) for key, value in step.args.items()}
        place = _place(args)
        if problem.fix in ("move_up", "move_down", "move_left", "move_right"):
            axis = "y" if problem.fix in ("move_up", "move_down") else "x"
            value = place.get(axis)
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                continue
            # -1 (and any value below 0) is the piece's own place: taken as the middle of the frame.
            value = 0.5 if float(value) < 0 else float(value)
            shift = -STEP_MOVE if problem.fix in ("move_up", "move_left") else STEP_MOVE
            low, high = (0.08, 0.78) if axis == "y" else (0.1, 0.9)
            place[axis] = round(min(high, max(low, value + shift)), 4)
        elif problem.fix in ("smaller", "bigger"):
            key = next((name for name in ("size", "scale") if isinstance(place.get(name), (int, float))
                        and not isinstance(place.get(name), bool) and place.get(name) > 0), None)
            if key is None:
                continue
            place[key] = round(float(place[key]) * (SIZE_STEP if problem.fix == "smaller" else 1 / SIZE_STEP), 4)
        elif problem.fix == "new_words":
            if not problem.words or not _set_words(args, problem.words):
                continue
        elif problem.fix == "retime":
            if problem.start_ms < 0 or not isinstance(args.get("start_ms"), int):
                continue
            args["start_ms"] = int(problem.start_ms)
        steps[problem.step] = replace(step, args=args, error="")
        change = {"new_words": f"new words \"{problem.words}\" for", "retime": f"moved to {_seconds(problem.start_ms)}"
                  if problem.start_ms >= 0 else "retimed"}.get(problem.fix, problem.fix.replace("_", " "))
        notes.append(f"Self-check: {change} {named} - {problem.what}")
    return steps, removed, notes


WORD_KEYS = ("text", "words", "title", "headline", "label", "word")


def _set_words(args: dict, words: str) -> bool:
    """Put ``words`` where the graphic keeps its words (its text, or the first text in its props / params);
    False when it has none."""
    for holder in (args, args.get("props"), args.get("params")):
        if not isinstance(holder, dict):
            continue
        key = next((name for name in WORD_KEYS if isinstance(holder.get(name), str) and holder[name].strip()), None)
        if key is not None:
            holder[key] = words
            return True
    return False


def record(problems, steps) -> list[dict]:
    """The self-check's problems for the edit's trace and "What Vidu used": each with its step's command and the
    words it showed."""
    found = []
    for problem in problems:
        item = problem.to_dict()
        if 0 <= problem.step < len(steps):
            item.update(cmd=steps[problem.step].cmd, shown=_shown_words(steps[problem.step]))
        found.append(item)
    return found


__all__ = ["FIXES", "MAX_FRAMES", "NOT_REMOVED", "Problem", "apply", "frame_times", "record", "render", "request",
           "review"]
