"""The review loop: Claude watches the finished edit and orders its fixes (the owner, 20 Nov 2026, decision 83:
"Claude is the boss, Cutroom is the worker"; until now Claude never saw the finished video - "rounds 0" in all 29
recorded edits).

One round, after the edit is on the timeline:
  1. look      a quick preview of the finished sequence is rendered (the real timeline, the fast settings, the
               export's loudness pass) and measured: black flashes and a blurred speaker (export_audit), the
               loudness and its peak, the pauses left in the sound, the captions, the frame size of a vertical
               Short; contact sheets of the RESULT are made - a frame every 2 s and one in each graphic, each tile
               with its time.
  2. ask       Claude (the chosen model, Opus) gets the owner's words, what the edit did, the measured problems,
               the clips the edit added (by id) and the sheets; it answers "accept", or "fix" with tool steps (the
               tools the design may name, edit_design.allowed_tools) and clips to remove or move.
  3. fix       Cutroom checks the fixes on a copy (agent_runtime.validate_steps: the owner's rules, the protected
               verses, the content policy) and applies the ones that pass as ONE undo step after a recovery
               checkpoint (Auto Edit's apply_now); a refused fix is noted and told to Claude in the next round.
At most MAX_ROUNDS rounds; after fixes in the last round the result is measured once more for the report. Every
round and its outcome goes into the edit's trace (trace.review) and notes; "What Vidu used" (used_lines) says which
AI and models, pieces, styles, stock and credits the edit used, the steps applied and left out, the checks, the
rounds and the Claude requests with their tokens.

run(...)      the rounds, in plain Python (callbacks for the project, the check and the apply; tests call it
              directly)
Review        the window's side (a QObject): the rounds on a worker thread, the project read and the fixes applied
              on the window's thread
used_lines()  the "What Vidu used" lines of an applied edit
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import queue
import re
import subprocess
import tempfile
import threading

MAX_ROUNDS = 3
PREVIEW_HEIGHT = 960          # The preview's height (a 1080 x 1920 Short renders at 540 x 960).
SHEET_EVERY_MS = 2000         # A frame of the result this often, and one in every added graphic.
SHEET_MAX = 32                # At most two sheets of 16 tiles.
GRAPHIC_FRAMES = 16           # Graphics' own frames at most (the rest of the sheets: the 2 s grid).
FRAME_HEIGHT = 360
PAUSE_DB = -38                # Quieter than this ...
PAUSE_S = 1.2                 # ... for this long is a pause left in the talk.
LOUDNESS_TARGET = -14.0
LOUDNESS_SLACK = 2.0
PEAK_LIMIT = -1.0
SHORT_SIZE = (1080, 1920)
MAX_FIXES = 8
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_SILENCE_START = re.compile(r"silence_start: (-?[\d.]+)")
_SILENCE_END = re.compile(r"silence_end: (-?[\d.]+)")
PURPOSE = "the review of the finished edit"


# ----------------------------------------------------------------------------- 1. look: render and measure
@dataclass
class Measured:
    """What Cutroom measured on a preview of the finished sequence."""
    seconds: float = 0.0
    size: tuple = (0, 0)              # The sequence's frame (the preview is smaller; the export has this size).
    vertical: bool = False
    talk: bool = False                # The video has spoken words (pauses count only then).
    captions: int = 0
    black_frames: list = field(default_factory=list)   # [s] where a black flash starts
    soft_picture: list = field(default_factory=list)   # [[start s, end s]] where the speaker is blurred
    lufs: float | None = None
    peak: float | None = None
    pauses: list = field(default_factory=list)         # [[start s, end s]] of silence in the talk
    errors: list = field(default_factory=list)         # Checks that could not run, in words

    def problems(self) -> list[str]:
        """The measured problems in plain sentences ([] when none)."""
        found = []
        if self.black_frames:
            found.append("Black flashes at " + ", ".join(f"{value:g} s" for value in self.black_frames[:8]) + ".")
        if self.soft_picture:
            found.append("The speaker is blurred at " + ", ".join(f"{low:g}-{high:g} s"
                                                                 for low, high in self.soft_picture[:6]) + ".")
        if self.lufs is not None and abs(self.lufs - LOUDNESS_TARGET) > LOUDNESS_SLACK:
            found.append(f"The loudness is {self.lufs:g} LUFS; the aim is {LOUDNESS_TARGET:g}.")
        if self.peak is not None and self.peak > PEAK_LIMIT:
            found.append(f"The sound peaks at {self.peak:g} dB; at most {PEAK_LIMIT:g}.")
        if self.talk and self.pauses:
            found.append(f"{len(self.pauses)} pause(s) of {PAUSE_S:g} s or more are left in the talk: "
                         + ", ".join(f"{low:g}-{high:g} s" for low, high in self.pauses[:8]) + ".")
        if self.talk and not self.captions:
            found.append("There are no captions on the video.")
        if self.vertical and tuple(self.size) != SHORT_SIZE:
            found.append(f"The frame is {self.size[0]} x {self.size[1]}, not {SHORT_SIZE[0]} x {SHORT_SIZE[1]} "
                         "for a vertical Short.")
        return found

    def to_dict(self) -> dict:
        return {"seconds": self.seconds, "size": list(self.size), "captions": self.captions,
                "black_frames": list(self.black_frames), "soft_picture": [list(item) for item in self.soft_picture],
                "lufs": self.lufs, "peak": self.peak, "pauses": [list(item) for item in self.pauses],
                "errors": list(self.errors)}


def caption_count(project) -> int:
    """The caption clips on the timeline (tracks named "Captions..." or holding Quran captions)."""
    tracks = {track.id for track in project.tracks if "caption" in str(track.name).casefold()}
    return sum(1 for clip in project.clips if clip.track_id in tracks and not getattr(clip, "is_group", False))


def has_talk(project) -> bool:
    return any(getattr(project.source(clip.source_id), "transcript", None) for clip in project.clips
               if not getattr(clip, "is_group", False))


def preview(project, out: Path, *, cancel=None) -> Path:
    """A quick render of ``project`` (a snapshot) to ``out``: the live-playback stand-ins (fast), a smaller picture
    (PREVIEW_HEIGHT high at most), the export's loudness pass."""
    import media_engine
    from project import clone_data
    height = PREVIEW_HEIGHT if int(project.height) > PREVIEW_HEIGHT else None
    import hardware
    return hardware.render_unattended(clone_data(project), out, fast=True, height=height, quality="Small File",
                                       loudness_target=LOUDNESS_TARGET, cancel_event=cancel, overwrite=True)


def pauses(path, *, threshold_db: float = PAUSE_DB, min_s: float = PAUSE_S, cancel=None) -> list[list[float]]:
    """[[start s, end s]] of the stretches of the file's sound quieter than ``threshold_db`` for ``min_s`` or more
    (FFmpeg silencedetect); [] without sound."""
    import media_engine
    import proc_guard
    ffmpeg, _probe = media_engine.discover_tools()
    done = proc_guard.run([ffmpeg, "-hide_banner", "-nostdin", "-i", str(path), "-map", "0:a:0?", "-af",
                           f"silencedetect=noise={threshold_db:g}dB:d={min_s:g}", "-f", "null", "-"],
                          capture_output=True, timeout=1800, creationflags=_NO_WINDOW)
    if cancel is not None and cancel.is_set():
        raise InterruptedError("Stopped.")
    found, start = [], None
    for line in (done.stderr or b"").decode("utf-8", "replace").splitlines():
        if (match := _SILENCE_START.search(line)):
            start = max(0.0, float(match.group(1)))
        elif (match := _SILENCE_END.search(line)) and start is not None:
            found.append([round(start, 1), round(float(match.group(1)), 1)])
            start = None
    if start is not None:
        try:
            end = media_engine.probe_media(path).duration_ms / 1000
        except Exception:  # noqa: BLE001 - the pause then ends where it started
            end = start
        found.append([round(start, 1), round(end, 1)])
    return found


def measure(project, made: Path, *, cancel=None) -> Measured:
    """The checks of the preview ``made`` of ``project``. A check that cannot run is named in ``errors``."""
    import export_audit
    import media_engine
    result = Measured(seconds=round(int(project.duration_ms) / 1000, 1), size=(int(project.width),
                                                                             int(project.height)),
                      vertical=int(project.height) > int(project.width), talk=has_talk(project),
                      captions=caption_count(project))
    checks = (("black flashes", lambda: setattr(result, "black_frames", export_audit.black_frames(made))),
              ("the speaker's sharpness", lambda: setattr(result, "soft_picture", [
                  [round(low / 1000, 1), round(high / 1000, 1)] for low, high in export_audit.soft_picture(
                      made, {"source_spans": export_audit.source_spans(project), "offset_ms": 0,
                             "duration_ms": int(project.duration_ms)}, cancel=cancel)])),
              ("the pauses", lambda: setattr(result, "pauses", pauses(made, cancel=cancel))))
    for name, check in checks:
        try:
            check()
        except InterruptedError:
            raise
        except Exception as error:  # noqa: BLE001 - one check that cannot run never stops the review
            if cancel is not None and cancel.is_set():
                raise InterruptedError("Stopped.") from error
            result.errors.append(f"{name} could not be measured ({str(error)[:120]})")
    try:
        loud = media_engine.analyze_loudness(made, cancel_event=cancel)
        result.lufs, result.peak = round(float(loud["integrated_lufs"]), 1), round(float(loud["peak_dbfs"]), 1)
    except Exception as error:  # noqa: BLE001 - the loudness is then not measured
        if cancel is not None and cancel.is_set():
            raise InterruptedError("Stopped.") from error
        result.errors.append(f"the loudness could not be measured ({str(error)[:120]})")
    return result


def _kind(track_name: str, source) -> str:
    """What an added clip is, in a word: "animation" (a motion graphic: a render, a motion overlay, a drawn
    graphic), "B-roll", "text" (a title) or "picture"."""
    name = str(track_name or "").casefold()
    graphic = getattr(source, "graphic", None)
    if "b-roll" in name or "broll" in name:
        return "B-roll"
    if "motion" in name or (graphic is not None and getattr(graphic, "kind", "") != "text"):
        return "animation"
    if graphic is not None:
        return "text"
    return "picture"


def added_clips(project) -> list[dict]:
    """The picture clips the edit added that Claude may remove or move: every clip on a Video track except the main
    footage (the track of the longest video clip) and the captions. [{"id", "track", "start_ms", "end_ms",
    "what", "kind"}] in time order (kind: _kind)."""
    tracks = {track.id: track for track in project.tracks}
    videos = [clip for clip in project.clips if not getattr(clip, "is_group", False)
              and getattr(tracks.get(clip.track_id), "kind", "") == "Video"]
    if not videos:
        return []
    talking = [clip for clip in videos if getattr(project.source(clip.source_id), "media_type", "") == "Video"]
    main = max(talking or videos, key=lambda clip: clip.duration_ms).track_id
    found = []
    for clip in sorted(videos, key=lambda item: (item.start_ms, item.id)):
        track = tracks[clip.track_id]
        if clip.track_id == main or "caption" in str(track.name).casefold():
            continue
        source = project.source(clip.source_id)
        graphic = getattr(source, "graphic", None)
        what = (f"text \"{graphic.text[:60]}\"" if graphic is not None and getattr(graphic, "kind", "") == "text"
                else clip.label or source.name)
        found.append({"id": clip.id, "track": track.name, "start_ms": int(clip.start_ms),
                      "end_ms": int(clip.start_ms + clip.duration_ms), "what": str(what)[:80],
                      "kind": _kind(track.name, source)})
    return found


def result_times(project, clips=None) -> list[int]:
    """The times of the result's contact sheets: one inside each added graphic (60 % into it, at most
    GRAPHIC_FRAMES) and one every SHEET_EVERY_MS, SHEET_MAX at most (spread evenly, the graphics' kept)."""
    import polish_recipe
    duration = int(project.duration_ms)
    if duration <= 0:
        return []
    clips = added_clips(project) if clips is None else clips
    own = sorted({min(duration - 40, item["start_ms"] + int(0.6 * (item["end_ms"] - item["start_ms"])))
                  for item in clips})[:GRAPHIC_FRAMES]
    grid = [at for at in polish_recipe.whole_video_times(duration, every_ms=SHEET_EVERY_MS,
                                                         limit=max(1, SHEET_MAX - len(own)))
            if all(abs(at - mine) >= 400 for mine in own)]
    return sorted(set(own) | set(grid))[:SHEET_MAX]


def frames_of(made: Path, times, folder: Path, *, height: int = FRAME_HEIGHT, cancel=None) -> list[tuple[int, Path]]:
    """[(ms, JPEG)] of the file ``made`` at ``times`` (one FFmpeg seek each; a time no frame comes back for is
    left out)."""
    import media_engine
    import proc_guard
    ffmpeg, _probe = media_engine.discover_tools()
    found = []
    for at in times:
        if cancel is not None and cancel.is_set():
            raise InterruptedError("Stopped.")
        target = Path(folder) / f"result_{int(at):07d}.jpg"
        proc_guard.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-ss", f"{at / 1000:.3f}",
                        "-i", str(made), "-frames:v", "1", "-vf", f"scale=-2:{int(height)}", "-q:v", "4",
                        str(target)], capture_output=True, timeout=120, creationflags=_NO_WINDOW)
        if target.is_file() and target.stat().st_size > 0:
            found.append((int(at), target))
    return found


def look(project, folder: Path, *, cancel=None, progress=None) -> tuple[Measured, list[str], list[dict]]:
    """(the measurements, the contact sheets of the result, the added clips) of ``project`` as it is now."""
    import polish_recipe
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    if progress:
        progress("Vidu is rendering a quick preview of the finished edit, to check it...")
    made = preview(project, folder / "preview.mp4", cancel=cancel)
    if progress:
        progress("Vidu is checking the preview: black flashes, a blurred face, the sound, the pauses, the captions...")
    measured = measure(project, made, cancel=cancel)
    clips = added_clips(project)
    sheets = []
    try:
        frames = frames_of(made, result_times(project, clips), folder, cancel=cancel)
        if frames:
            sheets = [str(path) for path in polish_recipe.contact_sheets(
                frames, folder, upright=int(project.height) > int(project.width))]
    except InterruptedError:
        raise
    except Exception as error:  # noqa: BLE001 - the review goes on with the measurements alone
        measured.errors.append(f"the contact sheets could not be made ({str(error)[:120]})")
    return measured, sheets, clips


# ----------------------------------------------------------------------------- 2. ask Claude
@dataclass
class Verdict:
    accept: bool
    seen: str = ""
    problems: list = field(default_factory=list)
    steps: list = field(default_factory=list)       # auto_plan.Step: the fixes
    refused: list = field(default_factory=list)     # Parts of the answer Cutroom could not read, in words
    answer: dict = field(default_factory=dict)      # Claude's whole answer, as it came (journaled with the edit)


# The professional's reasons to take an animation out (the owner's proof, 20 Nov 2026: the review took out all three
# motion graphics of IMG_7232 and two pieces of IMG_7188 - "sits on his turban", "a fragment of the sentence" -
# although he asked for motion graphics; a weak piece is fixed - moved, made smaller, given better words or
# replaced - and removed only for one of these).
REMOVE_REASONS = ("covers his face", "cannot be made readable", "does not match his words",
                  "shows invented or wrong facts", "repeats another graphic at the same moment",
                  "breaks his content rules")
MOTION_WORDS = re.compile(r"motion|animat|graphic|انیمیشن|اینیمیشن|گرافک", re.IGNORECASE)


def schema(tools) -> dict:
    """The review's answer: the verdict, what Claude saw, the problems, and the fixes."""
    import edit_design
    reason = {"type": "string", "maxLength": 200}
    return {"type": "object", "additionalProperties": False,
            "required": ["verdict", "seen", "problems", "tools", "remove", "move"],
            "properties": {
                "verdict": {"type": "string", "enum": ["accept", "fix"]},
                "seen": {"type": "string", "maxLength": 800},
                "problems": {"type": "array", "maxItems": 12, "items": {"type": "string", "maxLength": 240}},
                "tools": edit_design._tool_items(tools),
                "remove": {"type": "array", "maxItems": MAX_FIXES, "items": {
                    "type": "object", "additionalProperties": False, "required": ["clip_id", "reason", "why"],
                    "properties": {"clip_id": {"type": "string"},
                                   "reason": {"type": "string", "enum": list(REMOVE_REASONS)}, "why": reason}}},
                "move": {"type": "array", "maxItems": MAX_FIXES, "items": {
                    "type": "object", "additionalProperties": False, "required": ["clip_id", "start_ms", "why"],
                    "properties": {"clip_id": {"type": "string"}, "start_ms": {"type": "integer"},
                                   "why": reason}}}}}


def _clock(ms) -> str:
    seconds = max(0, int(ms or 0)) / 1000
    return f"{int(seconds // 60)}:{seconds % 60:04.1f}"


def history_text(history) -> list[str]:
    """The earlier rounds for the next request: what was asked, applied and refused."""
    lines = []
    for record in history or ():
        applied = record.get("applied") or []
        lines.append(f"- Round {record['round']}: you said {record.get('verdict', '')}; Cutroom applied "
                     f"{len(applied)} fix(es)"
                     + (f" ({'; '.join(item[:160] for item in applied[:12])})" if applied else "")
                     + (f"; refused: {'; '.join(record['refused'][:4])}" if record.get("refused") else "") + ".")
    return lines


def wants_motion(words: str) -> bool:
    """Whether the owner's words ask for motion graphics / animations."""
    return bool(MOTION_WORDS.search(str(words or "")))


def _clip_line(item: dict) -> str:
    kind = item.get("kind") or ""
    return (f"- {item['id']}: {item['what']}" + (f" ({kind})" if kind else "") + f" on '{item['track']}', "
            f"{_clock(item['start_ms'])}-{_clock(item['end_ms'])}")


def request(words: str, did, measured: Measured, clips, *, number: int, rounds: int, sheets: int,
            tools: str = "", timeline: str = "", history=()) -> str:
    """The review request. The tool manual comes first, as in the design request: the same text, so the prompt
    cache reads it. The owner asked for the edit's animations: a weak one is fixed - moved, made bigger, given his
    words, replaced - and taken out only for a professional's reason (REMOVE_REASONS), named in the answer."""
    import edit_design
    lines = [tools, ""] if tools else []
    lines += [f"THE REVIEW OF THE FINISHED EDIT (round {number} of at most {rounds}). You designed this edit; "
              "Cutroom carried it out. Now you are the senior editor who checks the finished video before the "
              "client sees it.",
              "", edit_design.guide_text(),
              "", f"THE OWNER'S WORDS: \"{words}\"",
              "", "WHAT THE EDIT DID (Cutroom's notes):", *[f"- {line}" for line in list(did)[:30]],
              "", "WHAT CUTROOM MEASURED ON A PREVIEW OF THE FINISHED VIDEO (the real timeline):",
              f"- {measured.seconds:g} s long, {measured.size[0]} x {measured.size[1]}, {measured.captions} caption "
              "clip(s)" + (f", {measured.lufs:g} LUFS, peak {measured.peak:g} dB" if measured.lufs is not None
                           else "") + "."]
    problems = measured.problems()
    lines += [f"- Problem: {line}" for line in problems] or ["- No problem was measured."]
    lines += [f"- Not measured: {line}" for line in measured.errors]
    animations = [item for item in clips or () if item.get("kind") == "animation"]
    if clips:
        lines += ["", "THE CLIPS THE EDIT ADDED (fix one with the tools by its id, move it to a new start, or "
                  "remove it):", *[_clip_line(item) for item in clips]]
    if animations or wants_motion(words):
        lines += ["", "THE ANIMATIONS: " + ("the owner asked for motion graphics, so they are part of the edit he "
                                            "wants" if wants_motion(words) else "they are part of the edit")
                  + f" ({len(animations)} on the timeline now). A professional FIXES a weak animation instead of "
                  "stripping the edit bare:",
                  "- in a poor place (on his turban or the top of his head, over his hands, near the edge): move it "
                  "with clip.transform (x / y, scale) to free space beside or above him, or start it at the right "
                  "word with \"move\". On the turban or above the head is NOT on his face.",
                  "- too small or hard to read: make it bigger (clip.transform scale) or give it fewer, bigger "
                  "words (graphic.update);",
                  "- its words are a meaningless piece of the sentence or wrong: write the key words he really says "
                  "(graphic.update), or put a better piece in its place (graphic.insert_motion_overlay, "
                  "title.behind_speaker, kinetic.insert ...) at a free place and then remove the old one;",
                  "- shown before or after its words: move it to the moment he says them.",
                  "Remove an animation only when no fix can save it, and name the reason (" +
                  " / ".join(REMOVE_REASONS) + "). If you remove one, replace it with a better piece where his "
                  "words call for it, so the edit keeps the motion graphics he asked for."]
    if timeline:
        lines += ["", "THE TIMELINE (ids for the tools' arguments):", timeline]
    if history:
        lines += ["", "EARLIER ROUNDS:", *history_text(history)]
    if sheets:
        lines += ["", f"The attached pictures are contact sheets of the FINISHED video ({sheets}): small frames in "
                  "time order, one every 2 seconds and one inside every added graphic, each labelled with its "
                  "number and time (m:ss.s). Look at every tile."]
    lines += ["", "Answer:",
              "- verdict \"accept\" when a professional would deliver this video as it is; \"fix\" when something "
              "must change. Fix only real problems: a graphic over his face (eyes, nose, mouth, beard) or his "
              "hands, text cut off or unreadable, a graphic that does not match what is said, a black flash, a "
              "blurred face, a long pause, missing captions, bad sound. Do not redo the edit, and keep what he "
              "asked for: fix a weak part rather than take it out.",
              "- seen: in plain words, what you saw in the frames.",
              "- problems: each problem in one plain sentence.",
              f"- tools: up to {MAX_FIXES} steps with the tools listed at the start (cmd, args_json with this "
              "timeline's ids and ms, why).",
              "- remove: clips the edit added that no fix can save (clip_id from the list above, reason: "
              + " / ".join(REMOVE_REASONS) + ", why: what you saw).",
              "- move: clips the edit added that should start at another time (clip_id, start_ms, why).",
              "Never cut, cover, speed up or put music over a Quran verse, hadith or dua; never write a verse "
              "yourself. Empty lists with \"accept\"."]
    return "\n".join(lines)


def read(answer, clips, tools, *, number: int = 1) -> Verdict | None:
    """The answer as a Verdict (its fixes as plan steps); None when it is not one."""
    import edit_design
    from auto_plan import Step
    if not isinstance(answer, dict) or answer.get("verdict") not in ("accept", "fix"):
        return None
    known = {item["id"] for item in clips}
    verdict = Verdict(accept=answer["verdict"] == "accept", seen=" ".join(str(answer.get("seen") or "").split()),
                      problems=[" ".join(str(item).split())[:240] for item in answer.get("problems") or []
                                if str(item).strip()][:12], answer=dict(answer))
    label = f"The review (round {number})"
    for item in edit_design.read_tools(answer.get("tools"), tools):
        verdict.steps.append(Step(item["cmd"], dict(item["args"]), f"{label}: {item['why'] or item['cmd']}", 0.75))
    for item in answer.get("remove") or []:
        clip = str((item or {}).get("clip_id") or "") if isinstance(item, dict) else ""
        if clip in known:
            why = " ".join(str(item.get("why") or "").split())[:200]
            reason = str(item.get("reason") or "")
            said = f"{reason}: {why}" if reason in REMOVE_REASONS and why else (reason or why or "no reason given")
            verdict.steps.append(Step("clip.remove", {"clip_id": clip}, f"{label}: {said}", 0.75))
        elif clip:
            verdict.refused.append(f"remove {clip}: not a clip the edit added")
    for item in answer.get("move") or []:
        if not isinstance(item, dict):
            continue
        clip, start = str(item.get("clip_id") or ""), item.get("start_ms")
        if clip in known and isinstance(start, int) and not isinstance(start, bool) and start >= 0:
            why = " ".join(str(item.get("why") or "").split())[:200]
            verdict.steps.append(Step("clip.move", {"clip_id": clip, "start_ms": int(start)},
                                      f"{label}: {why or 'a better moment'}", 0.75))
        elif clip:
            verdict.refused.append(f"move {clip}: not a clip the edit added, or no time")
    verdict.steps = verdict.steps[:MAX_FIXES * 2]
    if verdict.accept:  # "accept" with fixes: the fixes are not made (he asked for a verdict, not a guess).
        verdict.steps = []
    return verdict


def ask(provider, words: str, did, measured: Measured, clips, sheets, *, number: int, rounds: int,
        kind: str = "", timeline: str = "", history=(), cancel=None, progress=None) -> Verdict | None:
    """Claude's verdict on the finished edit (the chosen model; never the lighter one); None when it fails."""
    import auto_plan
    import edit_design
    from ai_providers import purpose
    tools = edit_design.allowed_tools()
    text = request(words, did, measured, clips, number=number, rounds=rounds, sheets=len(sheets or ()),
                   tools=edit_design.tools_text(kind), timeline=timeline, history=history)
    if progress:
        progress(f"Claude is watching the finished edit (round {number} of {rounds})...")
    try:
        with purpose(PURPOSE):
            answer = auto_plan.ask(provider, edit_design.SYSTEM, text, schema(tools), progress=progress,
                                   cancel_event=cancel, what="the review", images=list(sheets or ()) or None)
    except InterruptedError:
        raise
    except Exception as error:  # noqa: BLE001 - the edit stands as it is; the notes say why
        if cancel is not None and cancel.is_set():
            raise InterruptedError("Stopped.") from error
        raise ReviewError(str(error)[:300]) from error
    return read(answer, clips, tools, number=number)


class ReviewError(RuntimeError):
    """Claude could not answer the review (the edit stays as it is)."""


# ----------------------------------------------------------------------------- the rounds
FIX_CHARS = 1500  # A tool fix's arguments in the lists at most (a whole list of caption ids is not read by anyone).
_LABEL = re.compile(r"^The review \(round \d+\):\s*")


def describe(step, clips=()) -> str:
    """A fix in plain words with Claude's reason: 'removed the animation "Pill label" (0:02.0-0:04.2) - Claude's
    reason: covers his face: ...'; a tool fix with its arguments in full. ``clips``: the added clips (added_clips)
    that name a removed or moved clip by what it is."""
    args = step.args or {}
    item = {entry["id"]: entry for entry in clips or ()}.get(args.get("clip_id"))
    name = (f"the {item.get('kind') or 'clip'} \"{item['what']}\" ({_clock(item['start_ms'])}-"
            f"{_clock(item['end_ms'])})" if item else str(args.get("clip_id")))
    if step.cmd == "clip.move":
        text = f"moved {name} to {_clock(args.get('start_ms'))}"
    elif step.cmd == "clip.remove":
        text = f"removed {name}"
    else:
        text = f"{step.cmd} {json.dumps(args, ensure_ascii=False)[:FIX_CHARS]}"
    why = _LABEL.sub("", str(getattr(step, "reason", "") or "")).strip()
    return text + (f" - Claude's reason: {why}" if why and why != step.cmd else "")


def run(provider, *, words: str, did, project_now, validate, apply, folder, kind: str = "",
        rounds: int = MAX_ROUNDS, pictures: bool = True, cancel=None, progress=None, looker=None,
        save=None) -> dict:
    """The review rounds. ``project_now()``: the project as it is now; ``validate(project, steps)``: sets each
    refused step's error (a check on a copy); ``apply(steps, number) -> bool``: the fixes applied as one undo step.
    ``pictures``: the result's contact sheets may go to the model. ``looker``: look (tests). ``save(rounds)``: the
    rounds so far after each one (the edit's journal keeps every answer; a failing save never stops the review).
    Returns {"rounds": [{"round", "verdict", "problems", "seen", "claude_problems", "answer" (Claude's whole
    answer), "asked", "applied", "refused", "measured"}], "final": the last measurements, "outcome": "accepted" /
    "round limit" / "no answer: ..." / "stopped"}."""
    import auto_plan
    looker = looker or look
    history: list[dict] = []
    outcome, final = "round limit", None
    folder = Path(folder)
    seen = None  # The last look, kept while nothing changed (no new render).

    def journal() -> None:
        if save is not None:
            try:
                save(history)
            except Exception:  # noqa: BLE001 - the journal is a record; the review goes on without it
                pass
    for number in range(1, max(1, int(rounds)) + 1):
        project = project_now()
        if seen is None:
            seen = looker(project, folder / f"round{number}", cancel=cancel, progress=progress)
        measured, sheets, clips = seen
        final = measured
        record = {"round": number, "problems": measured.problems(), "measured": measured.to_dict(),
                  "verdict": "", "seen": "", "asked": [], "applied": [], "refused": [],
                  "clips": [dict(item) for item in clips or ()]}
        history.append(record)
        try:
            verdict = ask(provider, words, did, measured, clips, sheets if pictures else [], number=number,
                          rounds=rounds, kind=kind, timeline=auto_plan.project_brief(project), history=history[:-1],
                          cancel=cancel, progress=progress)
        except ReviewError as error:
            record["verdict"], outcome = "no answer", f"no answer: {error}"
            journal()
            break
        if verdict is None:
            record["verdict"], outcome = "no answer", "no answer: the answer was not a review"
            journal()
            break
        record.update(verdict="accept" if verdict.accept else "fix", seen=verdict.seen,
                      claude_problems=list(verdict.problems), answer=dict(verdict.answer),
                      asked=[describe(step, clips) for step in verdict.steps], refused=list(verdict.refused))
        if verdict.accept:
            outcome = "accepted"
            journal()
            break
        if not verdict.steps:
            record["refused"].append("Claude asked for a fix but named none Cutroom could make")
            journal()
            continue
        import edit_compile
        edit_compile.refuse_word_echoes(verdict.steps, edit_compile.has_captions(project))
        validate(project, verdict.steps)
        good = [step for step in verdict.steps if not step.error]
        record["refused"] += [f"{describe(step, clips)}: {step.error[:160]}" for step in verdict.steps
                              if step.error]
        if not good:
            journal()
            continue  # Nothing changed: the next round sees the same video (no new render), and the refusals.
        if apply(good, number):
            record["applied"] = [describe(step, clips) for step in good]
            seen = None
        else:
            record["refused"].append("the fixes could not be applied (nothing was changed)")
        journal()
    if seen is None and history and history[-1]["applied"]:  # The last round's fixes: measured once more.
        project = project_now()
        final, _sheets, _clips = looker(project, folder / "final", cancel=cancel, progress=progress)
    return {"rounds": history, "final": final.to_dict() if final is not None else {},
            "final_problems": final.problems() if final is not None else [], "outcome": outcome}


REVIEW_FILE = "review.json"  # Beside the edit's plan in its journal folder (edit_journal): every review answer.


def journal_text(review: dict, *, trace_id: str = "") -> str:
    """The review for the edit's journal: every round with Claude's whole answer (what it saw, its problems, its
    fixes and its reasons), what Cutroom applied and refused, the measurements and the outcome - as JSON."""
    return json.dumps({"trace": trace_id, **dict(review or {})}, ensure_ascii=False, indent=1, default=str)


def round_lines(review: dict) -> list[str]:
    """The review in plain lines for the notes and "What Vidu used"."""
    if not review:
        return []
    lines = []
    for record in review.get("rounds") or ():
        said = {"accept": "accepted it", "fix": "asked for fixes", "no answer": "did not answer"}.get(
            record.get("verdict"), record.get("verdict") or "-")
        line = f"Review round {record['round']}: Claude {said}"
        if record.get("applied"):
            line += f"; Cutroom applied {len(record['applied'])}"
        if record.get("refused"):
            line += f"; refused {len(record['refused'])}"
        if record.get("problems"):
            line += f". Measured: {' '.join(record['problems'][:3])}"
        lines.append(line + ".")
        # Every fix in full, each clip removed or moved by what it is, with Claude's reason (the owner's proof,
        # 20 Nov 2026: "applied 10" showed 4, and the three animations it removed were not named).
        lines += [f"  - done: {item}" for item in record.get("applied") or ()]
        lines += [f"  - not done: {item}" for item in record.get("refused") or ()]
    outcome = review.get("outcome", "")
    final = review.get("final_problems") or []
    lines.append(f"Review: {outcome or 'done'}"
                 + (f"; still measured: {' '.join(final[:3])}" if final else "; no measured problem left") + ".")
    return lines


# ----------------------------------------------------------------------------- What Vidu used
def _number(value) -> str:
    return f"{int(value):,}"


def usage_lines(records) -> list[str]:
    """The Claude (and other AI) requests of an edit and their tokens, in total and by model."""
    from ai_providers import usage_totals
    records = [record for record in records or () if isinstance(record, dict)]
    if not records:
        return ["AI requests: none were measured."]
    total = usage_totals(records)
    lines = [f"AI requests: {total['requests']} - {_number(total['input'])} tokens read "
             f"({_number(total['cache_read'])} of them from the cache), {_number(total['output'])} written, "
             f"{total['seconds']:g} s."]
    for model in sorted(total["models"]):
        mine = [record for record in records if record.get("model") == model]
        part = usage_totals(mine)
        purposes = sorted({str(record.get("purpose") or "") for record in mine})
        lines.append(f"- {model or 'unknown model'}: {part['requests']} request(s), {_number(part['input'])} in, "
                     f"{_number(part['output'])} out - {', '.join(purposes)}")
    return lines


def _caption_style_name(key: str) -> str:
    try:
        import caption_styles
        return str(caption_styles.STYLES.get(key, {}).get("name") or key)
    except ImportError:
        return key


def _look_name(key: str) -> str:
    try:
        import motion_look
        return motion_look.LOOKS[key].name
    except (ImportError, KeyError, AttributeError):
        return key


def _whisper(project, data_dir) -> str:
    """The Whisper model that heard the words ("" when no source has a transcript)."""
    if not has_talk(project):
        return ""
    try:
        import transcription
        models = transcription.available_models(data_dir) if data_dir is not None else []
    except Exception:  # noqa: BLE001 - the line then names no file
        models = []
    return f"Whisper on this PC ({models[0].name})" if models else "a transcript (Whisper or a caption file)"


def story_lines(story, *, placed: bool = True) -> list[str]:
    """"What Vidu used" for the story animation (story_maker.Story.used(), or {"failed": why}): the style, each beat
    with its time and words, the fix rounds and the tokens."""
    if not isinstance(story, dict) or not story:
        return []
    if story.get("failed"):
        return [f"- Story animation: not made ({story['failed']}); the ready pieces were used."]
    tokens = story.get("tokens") or {}
    spent = int(tokens.get("input", 0) or 0) + int(tokens.get("output", 0) or 0)
    lines = [f"- Story animation: the style {story.get('style', '')}"
             + (" over the whole video" if story.get("full") else "")
             + f", {int(story.get('fix_rounds', 0) or 0)} fix round(s), {spent} tokens"
             + ("" if placed else " - it was not placed") + "."]
    if story.get("captions_off"):
        lines.append("  The style shows the words itself, so Cutroom's own captions were not made.")
    for beat in (story.get("beats") or [])[:12]:
        lines.append(f"  {float(beat.get('start', 0)):.1f}-{float(beat.get('end', 0)):.1f} s: "
                     f"\"{str(beat.get('words', ''))[:60]}\"")
    return lines


def used_lines(plan, chosen, trace, project, *, data_dir=None) -> list[str]:
    """"What Vidu used" after an edit: the AI and its models, what it saw, the speech, voice and mask models, the
    animation pieces, the caption style, the beds and B-roll with their credits, the steps applied and left out,
    the checks, the review rounds and the AI requests with their tokens."""
    from agent_runtime import lost_notes
    used = dict(getattr(trace, "used", None) or {})
    steps = list(getattr(plan, "steps", None) or [])
    applied = [steps[index] for index in chosen or () if 0 <= index < len(steps)]
    lines = ["What Vidu used:"]
    if used.get("model"):
        lines.append(f"- The AI that designed the edit: {used['model']} (it saw {used.get('saw', 'no pictures')}).")
    heard = _whisper(project, data_dir)
    if heard:
        lines.append(f"- The words: {heard}.")
    if used.get("person_mask") or any(step.cmd == "clip.isolate_subject" for step in applied):
        lines.append("- The speaker's person mask: MediaPipe on this PC.")
    voice = [step for step in applied if step.cmd in ("audio.processing", "audio.cleanup", "audio.enhance_speech")]
    enhanced = _enhanced_clips(project, applied)
    if voice or enhanced:
        denoise = any(float((step.args.get("values") or step.args).get("voice_denoise", 0) or 0) > 0
                      for step in voice if isinstance(step.args.get("values", step.args), dict))
        chain = "Cutroom's Talk chain" + (" with RNNoise (the voice model)" if denoise else "")
        if enhanced:  # What really ran (the owner's proof, 20 Nov 2026: 6 "Enhanced voice" clips, "the Talk chain")
            lines.append(f"- The voice: Enhance Speech (the AI voice model on this PC) on {enhanced} clip(s), then "
                         f"{chain} without a second noise reduction.")
        else:
            lines.append(f"- The voice: {chain}.")
    pieces = [step for step in applied if step.cmd == "engine.render_layer"]
    if pieces or used.get("made"):
        names = sorted({str(step.args.get("composition") or step.args.get("name") or "") for step in pieces} - {""})
        lines.append(f"- Animations: {len(pieces)} Remotion piece(s)" + (f" ({', '.join(names[:8])})" if names else "")
                     + (f"; {len(used['made'])} new one(s) made for this video" if used.get("made") else "") + ".")
    lines += story_lines(used.get("story"), placed=any(step.cmd == "story.apply" for step in applied))
    if used.get("caption_style"):
        lines.append(f"- Caption style: {_caption_style_name(used['caption_style'])}.")
    elif any(step.cmd == "captions.insert_template" for step in applied):
        lines.append("- Caption style: Cutroom's own for this style.")
    if used.get("motion_look"):
        lines.append(f"- Animation colours: {_look_name(used['motion_look'])}.")
    for step in applied:
        if step.cmd in ("audio.background_nasheed", "audio.background_music"):
            lines.append(f"- Bed: {_bed_line(project, step)}.")
    for item in used.get("broll") or ():
        lines.append(f"- B-roll \"{item.get('query', '')}\": {item.get('credit') or 'no credit needed'}"
                     + (f" ({item['licence']})" if item.get("licence") else "") + ".")
    lines.append(f"- Steps: {len(applied)} applied, {len(steps) - len(applied)} left out.")
    lines += [f"  {line}" for line in lost_notes(steps)[:12]]
    lines += self_check_lines(used.get("self_check"))
    review = getattr(trace, "review", None) or []
    last = review[-1] if review and isinstance(review[-1], dict) else {}
    if last:
        lines += [f"  {line}" if line.startswith(" ") else f"- {line}" for line in round_lines(last)]
    else:
        lines.append("- Review: Claude did not watch the finished video (see the notes).")
    lines += [f"- {line}" if not line.startswith("- ") else f"  {line}" for line in
              usage_lines(getattr(trace, "usage", None))]
    return lines


SELF_CHECK_SAID = {"remove": "removed", "move_up": "moved up", "move_down": "moved down", "move_left": "moved left",
                   "move_right": "moved right", "smaller": "made smaller", "bigger": "made bigger",
                   "new_words": "gave new words to", "retime": "moved in time"}


def self_check_lines(found) -> list[str]:
    """The self-check of the draft (agent_runtime._self_check: trace.used["self_check"]) in plain lines: each graphic
    it removed, with the professional's reason, and each one it fixed."""
    items = [item for item in found or () if isinstance(item, dict) and item.get("fix") in SELF_CHECK_SAID
             and int(item.get("step", -1)) >= 0]
    if not items:
        return []
    lines = [f"- Self-check of the draft (Claude looked at its frames): {len(items)} graphic(s) changed or left out."]
    for item in items:
        shown = f" \"{item['shown']}\"" if item.get("shown") else ""
        what = f"{SELF_CHECK_SAID[item['fix']]} step {item['step']} ({item.get('cmd', '')}{shown})"
        if item["fix"] == "new_words" and item.get("words"):
            what += f" -> \"{item['words']}\""
        reason = f"{item['reason']}: " if item["fix"] == "remove" and item.get("reason") else ""
        lines.append(f"  - {what} - Claude's reason: {reason}{item.get('what', '')}")
    return lines


def _enhanced_clips(project, applied) -> int:
    """How many clips play a voice Enhance Speech cleaned: the clips on its "Enhanced voice" track (a cut talk has
    several), else its applied switch steps."""
    try:
        from speech_enhance import VOICE_TRACK
    except ImportError:
        VOICE_TRACK = "Enhanced voice"
    tracks = {track.id for track in getattr(project, "tracks", ()) if str(track.name).startswith(VOICE_TRACK)}
    on_track = sum(1 for clip in getattr(project, "clips", ()) if clip.track_id in tracks
                   and not getattr(clip, "is_group", False))
    return on_track or sum(1 for step in applied if step.cmd == "audio.enhance_speech")


def _bed_line(project, step) -> str:
    try:
        source = project.source(step.args.get("source_id"))
    except (KeyError, ValueError):
        return "a bed"
    try:
        import bed_library
        bed = bed_library.known(source.path)
    except Exception:  # noqa: BLE001 - the file's name stands in
        bed = None
    if not bed:
        return source.name
    line = bed_library.describe(bed)
    return line + (f"; credit: {bed['credit']}" if bed.get("credit") else "")


# ----------------------------------------------------------------------------- the window's side
class _Bridge:
    """Calls the worker thread hands to the window's thread (the project read, the fixes applied)."""

    def __init__(self):
        self.jobs: queue.Queue = queue.Queue()

    def call(self, function, *args, cancel=None):
        done, box = threading.Event(), {}
        self.jobs.put((function, args, box, done))
        while not done.wait(0.1):
            if cancel is not None and cancel.is_set():
                raise InterruptedError("Stopped.")
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def serve(self) -> None:
        while True:
            try:
                function, args, box, done = self.jobs.get_nowait()
            except queue.Empty:
                return
            try:
                box["value"] = function(*args)
            except Exception as error:  # noqa: BLE001 - handed back to the worker
                box["error"] = error
            done.set()


def words_of(trace, fallback: str = "") -> str:
    """The owner's words of the edit (the brief's instruction in the trace), else ``fallback``."""
    for step in getattr(trace, "steps", None) or ():
        inputs = getattr(step, "inputs", None)
        instruction = inputs.get("instruction") if isinstance(inputs, dict) else None
        if isinstance(instruction, dict) and str(instruction.get("text") or "").strip():
            return " ".join(str(instruction["text"]).split())
    return " ".join(str(fallback or "").split())


def review_wanted(provider, trace) -> str:
    """Why the finished edit is NOT reviewed ("" when it is): a strong model (Claude, or another AI off this PC)
    planned it through the edit brain (trace.used)."""
    import agent_runtime
    if trace is None or not getattr(trace, "used", None):
        return "this edit was not designed by the AI"
    if provider is None or not agent_runtime.strong(provider):
        return "the AI of this edit is a small model on this PC"
    return ""


try:
    from PySide6.QtCore import QObject, QTimer, Signal
except ImportError:  # pragma: no cover - the plain functions above work without Qt
    QObject = object


if QObject is not object:
    class Review(QObject):
        """One review for the window: start(...) runs the rounds on a worker thread; the project is read and the
        fixes applied on the window's thread (``apply_fixes(steps, number) -> bool``). ``finished(dict)`` brings
        the result back; ``running`` says whether it still works."""
        progress = Signal(str)
        finished = Signal(dict)

        def __init__(self, parent=None, *, poll_ms: int = 100):
            super().__init__(parent)
            self.bridge = _Bridge()
            self.timer = QTimer(self)
            self.timer.setInterval(poll_ms)
            self.timer.timeout.connect(self._tick)
            self.running = False
            self.cancel = threading.Event()
            self._thread: threading.Thread | None = None
            self._result: dict | None = None
            self._folder: tempfile.TemporaryDirectory | None = None

        def start(self, provider, *, words: str, did, project_now, apply_fixes, validate, kind: str = "",
                  pictures: bool = True, rounds: int = MAX_ROUNDS, save=None) -> bool:
            if self.running:
                return False
            from ai_providers import UsageMeter, metering
            self.running, self._result = True, None
            self.cancel.clear()
            self._folder = tempfile.TemporaryDirectory(prefix="cutroom-review-", ignore_cleanup_errors=True)
            folder, bridge, cancel = Path(self._folder.name), self.bridge, self.cancel
            meter = UsageMeter()

            def say(*words_and_more):
                if words_and_more and isinstance(words_and_more[0], str) and words_and_more[0] != "working":
                    self.progress.emit(words_and_more[0])

            def work():
                try:
                    with metering(meter):
                        result = run(provider, words=words, did=did,
                                     project_now=lambda: bridge.call(project_now, cancel=cancel),
                                     validate=validate,
                                     apply=lambda steps, number: bridge.call(apply_fixes, steps, number,
                                                                             cancel=cancel),
                                     folder=folder, kind=kind, rounds=rounds, pictures=pictures, cancel=cancel,
                                     progress=say, save=save)
                except InterruptedError:
                    result = {"rounds": [], "outcome": "stopped", "final": {}, "final_problems": []}
                except Exception as error:  # noqa: BLE001 - the edit stands; the notes say why
                    result = {"rounds": [], "outcome": f"failed: {str(error)[:200]}", "final": {},
                              "final_problems": []}
                result["usage"] = list(meter.records)
                self._result = result
            self._thread = threading.Thread(target=work, name="cutroom-review", daemon=True)
            self._thread.start()
            self.timer.start()
            return True

        def stop(self) -> None:
            self.cancel.set()

        def _tick(self) -> None:
            self.bridge.serve()
            if self._thread is not None and not self._thread.is_alive():
                self.bridge.serve()
                self.timer.stop()
                self._thread = None
                if self._folder is not None:
                    self._folder.cleanup()
                    self._folder = None
                self.running = False
                self.finished.emit(self._result or {"rounds": [], "outcome": "stopped"})


__all__ = ["MAX_ROUNDS", "Measured", "ReviewError", "Verdict", "added_clips", "ask", "caption_count", "describe",
           "frames_of", "look", "measure", "pauses", "preview", "read", "request", "result_times", "review_wanted",
           "round_lines", "run", "schema", "usage_lines", "used_lines", "words_of"]
