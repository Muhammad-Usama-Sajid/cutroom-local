"""The edit brain's test set and judge (task EVAL, 15 Nov 2026; review VALIDATE-R change #1: "an evaluation harness
before tuning anything"). Every brain change is measured on the same golden tasks, not guessed.

    python brain_eval.py run [--planners rules,free,choose,outline] [--model ollama:qwen3.5:4b] [--tasks a,b]
                             [--shuffles 1] [--no-frames] [--review FOLDER] [--media FOLDER]
    python brain_eval.py pairs RUN [--compare rules:choose,choose:outline]   (blind pairs for the owner's pick)
    python brain_eval.py pick [PAIRS FOLDER] [--data FOLDER]                 (brain_ab_pick's dialog)
    python brain_eval.py tasks                                               (list the golden tasks)

The tasks (benchmarks/brain_eval/tasks.json) are data: what media, the owner's words (English, Urdu, Roman Urdu), the
Complete Edit goal, what MUST happen (hard: a miss is a failure) and what SHOULD (soft: scored 0-1). Media come from
test_media (local, git-ignored), generated clips (made here, in a folder outside the repository) and the owner's
fam.mp4, read where it is and never copied.

The planners (planner_names(): every variant the brain exposes, read from edit_compile.PLANNERS):
    rules     the playbook's own choices, no model (agent_runtime.playbook_run with no provider)
    free      A: the goal's own planner - the model writes Cutroom commands (agent_runtime.run, no playbook)
    choose    B: the brief and one closed question; the model chooses by ID (edit_compile "choose")
    outline   C: a free story outline first, then the closed question (edit_compile "outline")
For each task and planner the runner plans through today's code (agent_runtime.run), applies the plan on a copy
(the dry run: a step that fails keeps its error), lets the critic look at the result (agent_runtime.look, with the
face detector when test_media has its model) and scores:
  hard   protected ranges shown exactly as before (no cut, no speed change, no graphic, zoom or added sound over
         them), no face covered (the critic's face rule), the hook (speech or text) within N s for a Short, the
         length target, no music added to an Islamic video, and every other "limit" rule the critic still finds;
  soft   the task's "should" list (style, number of graphics, captions, length share, hook on a sentence start,
         Urdu words known, wall time), every step applies, and the craft scorecard (craft_checks);
  model  agreement of the model's hook and emphasis with the rules' defaults (the "repeats the rules" risk), whether
         the hook is simply the first moment listed, stability when the moments are shuffled (--shuffles), Urdu words
         the model wrote that Cutroom does not know (urdu_words), calls, tokens, model time and wall time.
Each run writes benchmarks/brain_eval/results/<run>.json and <run>.txt (the table), and 4 frames of every result
into the review folder (outside the repository: the footage keeps its own licence). The honest final judge is the
owner's blind pick between two results (brain_ab_pick.py; `pairs` makes the pairs from a run).
"""

from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
import hashlib
import json
import os
from pathlib import Path
import random
import shutil
import statistics
import sys
import tempfile
import time
from unittest import mock

REPO = Path(__file__).resolve().parent
EVAL_DIR = REPO / "benchmarks" / "brain_eval"
TASKS_FILE = EVAL_DIR / "tasks.json"
RESULTS_DIR = EVAL_DIR / "results"
MEDIA_DIR = Path(tempfile.gettempdir()) / "cutroom-brain-eval-media"
REVIEW_DIR = Path.home() / "Cutroom-BrainEval"
FACE_MODEL = REPO / "test_media" / "models" / "face_detection_yunet_2023mar.onnx"
WHISPER_MODEL = REPO / "test_media" / "models" / "ggml-base.bin"
FORMAT = "cutroom-brain-eval-run"
TASKS_FORMAT = "cutroom-brain-eval-tasks"
FRAMES = 4
FRAME_HEIGHT = 360
FRAME_MS = 40                 # Edges closer than one frame (25 fps) count as the same.
SENTENCE_START_MS = 300       # A first word this close to a transcript line's start begins a sentence.
LIMITS = {"fix_rounds": 1, "time_s": 300.0, "tokens": 2_000_000}  # As the critic gate: the local model's round.
PLANNER_WORDS = {"rules": "rules only (no model)", "free": "A: the model writes commands",
                 "choose": "B: the model chooses by ID", "outline": "C: story outline first, then IDs"}
MODEL_PLANNERS = ("free", "choose", "outline")


def planner_names() -> list[str]:
    """Every planner to compare: rules only, A (free), and each brain variant edit_compile exposes."""
    import edit_compile
    return ["rules", "free", *[name for name in edit_compile.PLANNERS if name not in ("rules", "free")]]


# ----------------------------------------------------------------------------- tasks
@dataclass
class Task:
    id: str
    clips: list                                     # [{"use": media name, "in": s, "out": s}] one after another
    name: str = "Video"                             # The project's name (a talk's lower third shows it)
    about: str = ""
    words: str = ""                                 # The owner's words in Complete Edit's start question
    goal: str = "polish"
    sequence: tuple = (1920, 1080)
    islamic: bool = False
    languages: list = field(default_factory=list)
    must: dict = field(default_factory=dict)
    should: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict) -> "Task":
        known = {key: value for key, value in data.items() if key in cls.__dataclass_fields__}
        if "sequence" in known:
            known["sequence"] = tuple(known["sequence"])
        return cls(**known)


def load_tasks(path=TASKS_FILE) -> tuple[dict, list[Task]]:
    """(media definitions by name, the tasks) from a tasks file; a task naming unknown media is refused."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("format") != TASKS_FORMAT:
        raise ValueError(f"{Path(path).name} is not a brain-eval tasks file.")
    media = dict(data.get("media") or {})
    tasks = [Task.from_dict(item) for item in data.get("tasks") or []]
    for task in tasks:
        missing = [clip.get("use") for clip in task.clips if clip.get("use") not in media]
        if missing:
            raise ValueError(f"The task '{task.id}' uses media that is not defined: {', '.join(map(str, missing))}.")
    return media, tasks


# ----------------------------------------------------------------------------- media
class MediaMissing(Exception):
    """A task's media is not on this PC (the task is skipped with the reason)."""


def _path(value) -> Path:
    path = Path(value)
    return path if path.is_absolute() else REPO / path


def _ffmpeg(arguments: list) -> None:
    import proc_guard
    from media_engine import discover_tools
    ffmpeg, _ffprobe = discover_tools()
    result = proc_guard.run([ffmpeg, "-v", "error", "-y", *[str(item) for item in arguments]], capture_output=True,
                            timeout=1800, creationflags=getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0))
    if result.returncode != 0:
        raise RuntimeError(f"FFmpeg failed: {result.stderr.decode('utf-8', 'replace')[-400:]}")


def _key(spec) -> str:
    return hashlib.sha1(json.dumps(spec, sort_keys=True).encode("utf-8")).hexdigest()[:12]


def _audio_inputs(segments) -> tuple[list, str, float]:
    """FFmpeg inputs and the filter that joins the sound segments [(file, start s, end s or None)] (48 kHz stereo)."""
    from media_engine import probe_media
    arguments, labels, total = [], [], 0.0
    for index, (file, start, end) in enumerate(segments):
        path = _path(file)
        if not path.is_file():
            raise MediaMissing(f"{file} is not on this PC")
        length = (float(end) if end is not None else probe_media(path).duration_ms / 1000) - float(start)
        arguments += ["-ss", f"{float(start):.3f}", "-t", f"{length:.3f}", "-i", path]
        labels.append(f"[{index + 1}:a]aresample=48000,aformat=channel_layouts=stereo[s{index}]")
        total += length
    chain = ";".join(labels) + ";" + "".join(f"[s{index}]" for index in range(len(segments))) + \
        f"concat=n={len(segments)}:v=0:a=1[a]"
    return arguments, chain, total


PROXY_LONG = 1280             # Files larger than this on their long side are used through a smaller copy.


def _proxy(name: str, path: Path, folder: Path) -> Path:
    """``path``, or for a large picture a copy at most PROXY_LONG pixels on its long side (same length, frame rate
    and sound), made once in ``folder``."""
    from media_engine import probe_media
    source = probe_media(path)
    if not source.has_video or max(source.width, source.height) <= PROXY_LONG:
        return path
    stat = path.stat()
    target = folder / f"{name}-proxy-{_key([str(path), stat.st_size, int(stat.st_mtime)])}.mp4"
    if target.is_file():
        return target
    folder.mkdir(parents=True, exist_ok=True)
    scale = (f"scale={PROXY_LONG}:-2" if source.width >= source.height else f"scale=-2:{PROXY_LONG}")
    temporary = target.with_suffix(".tmp.mp4")
    _ffmpeg(["-i", path, "-map", "0:v:0", "-map", "0:a?", "-vf", f"{scale},setsar=1,format=yuv420p", "-c:v",
             "libx264", "-preset", "veryfast", "-crf", "20", "-g", "30", "-c:a", "aac", "-b:a", "160k", temporary])
    os.replace(temporary, target)
    return target


def make_media(name: str, spec: dict, folder: Path = MEDIA_DIR) -> Path:
    """The file of one media definition: a file as it is (external files are only read), or a generated clip made
    once into ``folder`` - "still_talk" (a picture with joined sound segments) or "loop_picture" (a video looped
    under joined sound segments), at "size" and 15 fps. A file larger than PROXY_LONG pixels on its long side is
    used through a smaller copy made once in ``folder`` (the original is only read): the plans are the same, and
    the critic's frames, the faces and the review frames are 4-10 times quicker."""
    if spec.get("file"):
        path = _path(spec["file"])
        if not path.is_file():
            raise MediaMissing(f"{spec['file']} is not on this PC")
        return _proxy(name, path, folder)
    make = spec.get("make")
    if make not in ("still_talk", "loop_picture"):
        raise ValueError(f"The media '{name}' has no file and no known 'make'.")
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{name}-{_key(spec)}.mp4"
    if target.is_file():
        return target
    picture = _path(spec["picture"])
    if not picture.is_file():
        raise MediaMissing(f"{spec['picture']} is not on this PC")
    width, height = spec.get("size", (1280, 720))
    sound, chain, total = _audio_inputs(spec.get("audio") or [])
    fit = (f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1,fps=15,"
           "format=yuv420p")
    first = ["-loop", "1", "-framerate", "15", "-i", picture] if make == "still_talk" else \
        ["-stream_loop", "-1", "-i", picture]
    temporary = target.with_suffix(".tmp.mp4")
    _ffmpeg([*first, *sound, "-filter_complex", f"[0:v]{fit}[v];{chain}", "-map", "[v]", "-map", "[a]",
             "-t", f"{total:.3f}", "-c:v", "libx264", "-preset", "ultrafast", "-tune", "stillimage", "-g", "30",
             "-c:a", "aac", "-b:a", "128k", temporary])
    os.replace(temporary, target)
    return target


def transcript_for(name: str, spec: dict, path: Path, folder: Path = MEDIA_DIR) -> tuple[list, list]:
    """(cues, words) on source time: a sidecar caption file, or Whisper (test_media's model) once, cached in
    ``folder`` by the sound it heard; ([], []) when the media has none."""
    wanted = spec.get("transcript") or {}
    if wanted.get("sidecar"):
        import subtitles
        side = _path(wanted["sidecar"])
        if not side.is_file():
            raise MediaMissing(f"{wanted['sidecar']} is not on this PC")
        cues = [[int(start), int(end), str(text)] for start, end, text in
                subtitles.parse_sidecar(side.read_text(encoding="utf-8-sig")) if str(text).strip()]
        return cues, []
    if wanted.get("whisper"):
        language = wanted["whisper"]
        heard = {"audio": spec.get("audio") or spec.get("file"), "language": language}
        cache = folder / f"transcript-{_key(heard)}.json"
        if cache.is_file():
            data = json.loads(cache.read_text(encoding="utf-8"))
            return data["cues"], data["words"]
        if not WHISPER_MODEL.is_file():
            raise MediaMissing("test_media/models/ggml-base.bin (the speech model) is not on this PC")
        import transcription
        words = [list(item[:3]) for item in transcription.transcribe(path, WHISPER_MODEL, language=language,
                                                                     max_len=1)]
        cues = [list(item[:3]) for item in transcription.group_words(words)]
        folder.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"media": name, "cues": cues, "words": words}, ensure_ascii=False),
                         encoding="utf-8")
        return cues, words
    return [], []


def synthetic_source(name: str, spec: dict):
    """A Source with no file (the tests' tiny tasks): {"make": "synthetic", "seconds", "width", "height",
    "audio": bool, "transcript": [[start ms, end ms, text]]}."""
    import uuid
    from project import Source
    width, height = spec.get("size", (1920, 1080))
    return Source(uuid.uuid4().hex, f"C:/cutroom-fixture/{name}.mp4", f"{name}.mp4", "Video",
                  int(float(spec.get("seconds", 10)) * 1000), True, bool(spec.get("audio", False)), int(width),
                  int(height), 30.0)


def build_project(task: Task, media: dict, folder: Path = MEDIA_DIR):
    """The task's Editor: the clips one after another on V1 (picture and sound), each media's transcript and
    protected ranges, the Islamic switch. Raises MediaMissing with the reason."""
    from media_engine import probe_media
    from project import Editor, Project
    editor = Editor(Project.new(task.name))
    width, height = task.sequence
    editor.set_sequence_settings(width=int(width), height=int(height), fps=30)
    added: dict = {}
    at = 0
    for clip in task.clips:
        name = clip["use"]
        spec = media[name]
        if name not in added:
            if spec.get("make") == "synthetic":
                source, cues, words = synthetic_source(name, spec), list(spec.get("transcript") or []), []
            else:
                path = make_media(name, spec, folder)
                source = probe_media(path)
                cues, words = transcript_for(name, spec, path, folder)
            ident = editor.add_source(source)
            if cues:
                editor.set_source_transcript(ident, cues, words or None)
            duration = editor.project.source(ident).duration_ms
            protected = spec.get("protected")
            if protected == "all":
                editor.set_source_protected_ranges(ident, [[0, duration]])
            elif protected:
                editor.set_source_protected_ranges(ident, [[round(start * 1000), round(end * 1000)]
                                                           for start, end in protected])
            added[name] = ident
        ident = added[name]
        duration = editor.project.source(ident).duration_ms
        start_ms = round(float(clip.get("in", 0)) * 1000)
        end_ms = min(duration, round(float(clip["out"]) * 1000)) if clip.get("out") is not None else duration
        if end_ms <= start_ms:
            raise ValueError(f"The task '{task.id}' asks for an empty part of '{name}'.")
        source = editor.project.source(ident)
        editor.add_clip(ident, "v1" if source.has_video else "a1", start_ms=at, in_ms=start_ms,
                        duration_ms=end_ms - start_ms)
        at += end_ms - start_ms
    if task.islamic:
        editor.set_islamic_video("on")
    return editor


# ----------------------------------------------------------------------------- measuring a result
def _graphic_source(project, clip) -> bool:
    source = project.source(clip.source_id)
    return source is not None and getattr(source, "graphic", None) is not None


def _track_name(project, track_id: str) -> str:
    track = next((item for item in project.tracks if item.id == track_id), None)
    return (track.name if track is not None else track_id).casefold()


def added_graphics(base, result) -> tuple[int, int]:
    """(graphics, captions) the edit added: new clips whose media is a graphic (a title, a card, an icon...);
    those on a captions track count as captions."""
    old = {clip.id for clip in base.clips}
    graphics = captions = 0
    for clip in result.clips:
        if clip.id in old or clip.parent_id or not _graphic_source(result, clip):
            continue
        if "caption" in _track_name(result, clip.track_id) or "subtitle" in _track_name(result, clip.track_id):
            captions += 1
        else:
            graphics += 1
    return graphics, captions


def _spans(project, clip, low: int, high: int) -> tuple[int, int, int, int] | None:
    """(source start, source end, timeline start, timeline end) of the part of [low, high) source time the clip
    shows, or None."""
    speed = float(getattr(clip, "speed", 1.0) or 1.0)
    first, last = clip.in_ms, clip.in_ms + round(clip.duration_ms * speed)
    start, end = max(first, low), min(last, high)
    if end - start <= 0:
        return None
    return start, end, clip.start_ms + round((start - first) / speed), clip.start_ms + round((end - first) / speed)


def _media_clips(project):
    return [clip for clip in project.clips if not clip.is_group and clip.enabled and not _graphic_source(project, clip)]


FRAMING = ("scale", "x", "y", "rotation")
FRAMING_TOLERANCE = {"scale": 0.005, "x": 1.0, "y": 1.0, "rotation": 0.1}
FRAMING_STEP_MS = 200         # The framing of a protected part is compared this often.


def _framing(project, clip, source_ms: int) -> dict | None:
    """The clip's Transform framing (scale multiplied, moves added) where it shows ``source_ms``; None when the clip
    does not show it."""
    from effects import effect_value
    speed = float(getattr(clip, "speed", 1.0) or 1.0)
    if not clip.in_ms <= source_ms < clip.in_ms + clip.duration_ms * speed:
        return None
    clock = (source_ms - clip.in_ms) / speed + getattr(clip, "effect_offset_ms", 0)
    found = {"scale": 1.0, "x": 0.0, "y": 0.0, "rotation": 0.0}
    for effect in clip.effects:
        if effect.kind != "transform" or not effect.enabled:
            continue
        for name in FRAMING:
            value = float(effect_value(effect, name, clock))
            found[name] = found[name] * value if name == "scale" else found[name] + value
    return found


def _framing_changed(base, result, clip, span) -> bool:
    """Whether the result frames the protected source span [span[0], span[1]) differently from the base (a punch-in,
    a push-in, a move): sampled every FRAMING_STEP_MS; a framing the base already had is not a change."""
    olds = [item for item in _media_clips(base) if item.source_id == clip.source_id
            and item.track_id[:1] == clip.track_id[:1]]
    for at in range(span[0], span[1], FRAMING_STEP_MS):
        new = _framing(result, clip, at)
        old = next((value for item in olds for value in [_framing(base, item, at)] if value is not None), None)
        if new is None:
            continue
        old = old or {"scale": 1.0, "x": 0.0, "y": 0.0, "rotation": 0.0}
        if any(abs(new[name] - old[name]) > FRAMING_TOLERANCE[name] for name in FRAMING):
            return True
    return False


def protected_problems(base, result, *, derived: bool = False) -> list[str]:
    """What the edit did to the protected material the base shows (recitation, Arabic quotations), in plain words.
    Every protected part shown in ``base`` must be shown whole in ``result`` on the same track kind, at normal
    speed, in one piece (or, for a new sequence, ``derived``, left out completely), with no zoom effect, no graphic
    and no added sound over it."""
    problems = []
    old_ids = {clip.id for clip in base.clips}
    for source in base.sources:
        for low, high in getattr(source, "protected_ranges", None) or []:
            shown = [span for clip in _media_clips(base) if clip.source_id == source.id
                     for span in [_spans(base, clip, low, high)] if span]
            if not shown:
                continue
            want = sum(end - start for start, end, *_rest in shown)
            pieces = []
            for clip in _media_clips(result):
                if clip.source_id != source.id:
                    continue
                span = _spans(result, clip, low, high)
                if span is None:
                    continue
                if abs(float(getattr(clip, "speed", 1.0) or 1.0) - 1.0) > 1e-6:
                    problems.append(f"{source.name}: a protected part plays at {clip.speed:g}x speed")
                if _framing_changed(base, result, clip, span):
                    problems.append(f"{source.name}: a zoom or move is on a protected part "
                                    f"({span[0] / 1000:g}-{span[1] / 1000:g} s)")
                pieces.append((span, clip))
            kept = sum(span[1] - span[0] for span, _clip in pieces)
            where = f"{source.name} {low / 1000:g}-{high / 1000:g} s"
            if derived and kept == 0:
                continue
            if kept + FRAME_MS * max(1, len(shown)) < want:
                problems.append(f"{where}: only {kept / 1000:.1f} s of {want / 1000:.1f} s of the protected part "
                                "is still shown (it was cut)")
            offsets = {}
            for span, clip in pieces:
                offsets.setdefault(clip.track_id[:1], []).append(span[2] - span[0])
            for offsets_of_kind in offsets.values():
                if max(offsets_of_kind) - min(offsets_of_kind) > FRAME_MS:
                    problems.append(f"{where}: the protected part was split (something was put inside it)")
                    break
            covers = [(span[2], span[3]) for span, _clip in pieces]
            for clip in result.clips:
                if clip.id in old_ids or clip.parent_id:
                    continue
                if not any(clip.start_ms < end and start < clip.end_ms for start, end in covers):
                    continue
                if _graphic_source(result, clip):
                    if "caption" not in _track_name(result, clip.track_id):
                        problems.append(f"{where}: a graphic is shown over the protected part")
                else:
                    added = result.source(clip.source_id)
                    if added is not None and added.has_audio and not added.has_video:
                        problems.append(f"{where}: sound was added over the protected part")
    return list(dict.fromkeys(problems))


def added_sound(base, result) -> list[str]:
    """Names of sound-only media the edit added (music, a sound effect) - none may be added to an Islamic video
    by Auto Edit (nasheeds come by their own rules, outside these tasks)."""
    old = {clip.id for clip in base.clips}
    names = []
    for clip in result.clips:
        if clip.id in old or clip.parent_id:
            continue
        source = result.source(clip.source_id)
        if source is not None and source.has_audio and not source.has_video and source.graphic is None:
            names.append(source.name)
    return list(dict.fromkeys(names))


def first_speech_or_text_ms(project) -> int | None:
    """When the viewer first hears a word (a transcript word or line start on an audible clip) or sees text (a
    graphic clip) on the timeline; None when neither happens."""
    found = []
    for clip in _media_clips(project):
        source = project.source(clip.source_id)
        if source is None or not source.has_audio or not getattr(clip, "sound", True):
            continue
        speed = float(getattr(clip, "speed", 1.0) or 1.0)
        timed = source.transcript_words or source.transcript or []
        last = clip.in_ms + clip.duration_ms * speed
        for item in timed:
            start, end = int(item[0]), int(item[1])
            if end > clip.in_ms and start < last:
                found.append(clip.start_ms + max(0, round((start - clip.in_ms) / speed)))
                break
    for clip in project.clips:
        if clip.enabled and not clip.parent_id and _graphic_source(project, clip):
            found.append(clip.start_ms)
    return min(found) if found else None


def hook_on_sentence(project) -> bool | None:
    """Whether the first word heard starts a transcript line (a sentence start, not the middle of one); None
    without speech."""
    first = None
    for clip in sorted(_media_clips(project), key=lambda item: item.start_ms):
        source = project.source(clip.source_id)
        if source is None or not source.has_audio or not source.transcript:
            continue
        speed = float(getattr(clip, "speed", 1.0) or 1.0)
        last = clip.in_ms + clip.duration_ms * speed
        words = source.transcript_words or source.transcript
        heard = next((int(item[0]) for item in words if int(item[1]) > clip.in_ms and int(item[0]) < last), None)
        if heard is None:
            continue
        starts = [int(cue[0]) for cue in source.transcript]
        first = any(abs(max(heard, clip.in_ms) - start) <= SENTENCE_START_MS for start in starts)
        break
    return first


def _strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for item in value.values() for text in _strings(item)]
    if isinstance(value, list):
        return [text for item in value for text in _strings(item)]
    return []


def unknown_urdu(answers: list, project) -> list[str]:
    """The Urdu words in the model's answers that Cutroom does not know (urdu_words), each once."""
    import urdu_words
    found: list[str] = []
    for answer in answers:
        for text in _strings(answer):
            found += urdu_words.unknown_words(text, project=project)
    return list(dict.fromkeys(found))


# ----------------------------------------------------------------------------- the model's side
class Recorder:
    """A provider wrapper that keeps every answer, its time and the tokens the provider reports (else about four
    characters a token, marked as estimated)."""

    def __init__(self, provider):
        self._inner = provider
        self.calls: list[dict] = []

    def __getattr__(self, name):
        return getattr(self._inner, name)

    @property
    def last_usage(self):
        return getattr(self._inner, "last_usage", None)

    def complete_json(self, system, prompt, schema, **options):
        started = time.perf_counter()
        error = ""
        answer = None
        try:
            answer = self._inner.complete_json(system, prompt, schema, **options)
            return answer
        except Exception as problem:
            error = f"{type(problem).__name__}: {problem}"
            raise
        finally:
            usage = getattr(self._inner, "last_usage", None) if not error else None
            told = isinstance(usage, dict) and (usage.get("input") or usage.get("output"))
            estimate = (len(system) + len(prompt) + len(json.dumps(answer, ensure_ascii=False))) // 4
            self.calls.append({"seconds": round(time.perf_counter() - started, 2),
                               "tokens": (int(usage.get("input", 0)) + int(usage.get("output", 0))) if told
                               else estimate, "estimated": not told, "prompt_characters": len(prompt),
                               "fields": sorted((schema or {}).get("properties", {})), "answer": answer,
                               "error": error})


def _choice_record(captured: dict) -> dict | None:
    """The model's choices against the rules' defaults for the same brief (None when the brain was not asked)."""
    if not captured:
        return None
    import edit_compile
    brief, playbook, languages = captured["brief"], captured["playbook"], captured["languages"]
    chosen = captured["choices"]
    default = edit_compile.default_choices(brief, playbook, languages)
    by_model = list(chosen.by_model)
    listed = brief.moments[0].id if brief.moments else ""
    emphasis = set(chosen.emphasis), set(default.emphasis)
    union = emphasis[0] | emphasis[1]
    return {"style": playbook.get("id", brief.style), "kind": brief.kind, "moments": len(brief.moments),
            "hook": chosen.hook, "default_hook": default.hook, "by_model": by_model,
            "hook_agrees": (chosen.hook == default.hook) if "hook" in by_model else None,
            "hook_first_listed": (chosen.hook == listed) if "hook" in by_model else None,
            "emphasis": list(chosen.emphasis), "default_emphasis": list(default.emphasis),
            "emphasis_agreement": (round(len(emphasis[0] & emphasis[1]) / len(union), 2) if union else 1.0)
            if "emphasis" in by_model else None,
            "problems": list(captured.get("problems") or [])[:8], "why": chosen.why[:300]}


def shuffled_brief(brief, seed: str):
    """The same brief with its moments listed in another order (the IDs and everything else unchanged)."""
    moments = list(brief.moments)
    rng = random.Random(seed)
    for _attempt in range(5):
        rng.shuffle(moments)
        if len(moments) < 2 or [item.id for item in moments] != [item.id for item in brief.moments]:
            break
    return replace(brief, moments=moments)


def stability(provider, captured: dict, task_id: str, times: int) -> dict | None:
    """Ask the same closed question ``times`` more with the moments shuffled: how often is the hook the same?"""
    if not captured or times <= 0 or provider is None:
        return None
    import edit_compile
    first = captured["choices"]
    if "hook" not in first.by_model:
        return {"asked": 0, "same_hook": 0, "rate": None, "hooks": [], "seconds": 0.0, "tokens": 0}
    options = {key: value for key, value in captured["kw"].items() if key not in ("progress", "cancel_event")}
    recorder = Recorder(provider)
    hooks = []
    for number in range(times):
        brief = shuffled_brief(captured["brief"], f"{task_id}-{number}")
        try:
            choices, _problems, _request = captured["original"](recorder, brief, captured["playbook"],
                                                                captured["languages"], **options)
        except Exception:  # noqa: BLE001 - a failed repeat counts as not answered
            continue
        if "hook" in choices.by_model:
            hooks.append(choices.hook)
    same = sum(1 for hook in hooks if hook == first.hook)
    return {"asked": len(hooks), "same_hook": same, "rate": round(same / len(hooks), 2) if hooks else None,
            "hooks": hooks, "seconds": round(sum(call["seconds"] for call in recorder.calls), 1),
            "tokens": sum(call["tokens"] for call in recorder.calls)}


# ----------------------------------------------------------------------------- one task, one planner
def _rules(folder: Path, goal: str, aspect: str):
    from rules_engine import RuleStore
    return RuleStore(folder / "vidu").effective(goal=goal, aspect=aspect)


def vision_store(folder: Path):
    """The face detector's store (test_media's YuNet model), cached in ``folder``; None without the model."""
    if not FACE_MODEL.is_file():
        return None
    import vision
    return vision.VisionStore(folder, face_model=FACE_MODEL, low_priority=False)


def _frame(project, at_ms: int, path: Path) -> str:
    """A JPEG of the result at ``at_ms``; "" when it cannot be rendered."""
    from media_engine import render_frame
    try:
        png = render_frame(project, min(at_ms, max(0, project.duration_ms - 100)), path.with_suffix(".png"),
                           height=FRAME_HEIGHT, overwrite=True)
        import cv2
        picture = cv2.imread(str(png))
        if picture is not None and cv2.imwrite(str(path), picture, [cv2.IMWRITE_JPEG_QUALITY, 85]):
            Path(png).unlink(missing_ok=True)
            return path.name
        return Path(png).name
    except Exception:  # noqa: BLE001 - a missing frame is shown as missing
        return ""


def frame_times(duration_ms: int, count: int = FRAMES) -> list[int]:
    """Evenly spread times, each in the middle of its slice (never exactly on a cut)."""
    return [round(duration_ms * (index + 0.5) / count) for index in range(count)]


def _check(name: str, passed: bool, detail: str = "") -> dict:
    return {"check": name, "passed": bool(passed), "detail": detail}


def _soft(name: str, score: float, detail: str = "") -> dict:
    return {"check": name, "score": round(max(0.0, min(1.0, float(score))), 3), "detail": detail}


def _in_range(value: float, low: float, high: float) -> float:
    """1 inside [low, high], falling to 0 at half the range's size (at least 1) outside it."""
    if low <= value <= high:
        return 1.0
    slack = max(1.0, (high - low) / 2)
    return max(0.0, 1.0 - (low - value if value < low else value - high) / slack)


def score(task: Task, original, base, result, *, plan, findings: list, faces_checked: bool, captured: dict,
          seconds: float, answers: list, derived: bool) -> dict:
    """The hard checks, the soft scores and the craft facts of one result (see the module's docstring). ``original``:
    the task's project; ``base``: the project the plan was made on (a new sequence's own copy for a Short by the
    goal's planner); ``result``: the base after the plan."""
    must, should = task.must, task.should
    hard, soft = [], []
    protected = protected_problems(base, result, derived=derived)
    if any(getattr(source, "protected_ranges", None) for source in base.sources):
        hard.append(_check("protected untouched", not protected, "; ".join(protected[:3])))
    faces = [finding.text for finding in findings if finding.rule_id == "starter.visual.faces"]
    if must.get("no_face_covered"):
        hard.append(_check("no face covered", not faces,
                           "; ".join(faces[:2]) if faces else ("" if faces_checked else "not measured: no face model")))
    if must.get("hook_within_s") is not None:
        first = first_speech_or_text_ms(result)
        limit = float(must["hook_within_s"]) * 1000
        hard.append(_check(f"hook within {must['hook_within_s']:g} s", first is not None and first <= limit,
                           "no speech or text" if first is None else f"first speech or text at {first / 1000:.1f} s"))
    length = result.duration_ms / 1000
    if must.get("length_s"):
        low, high = must["length_s"]
        hard.append(_check(f"length {low:g}-{high:g} s", low <= length <= high, f"{length:.1f} s"))
    sound = added_sound(base, result)
    if must.get("no_music") or task.islamic:
        hard.append(_check("no music added", not sound, ", ".join(sound[:3])))
    limits = [finding for finding in findings if finding.kind == "limit" and finding.rule_id != "starter.visual.faces"]
    by_rule: dict = {}
    for finding in limits:
        by_rule.setdefault(finding.rule_id, []).append(finding.text)
    for rule_id, texts in sorted(by_rule.items()):
        hard.append(_check(f"rule {rule_id}", False, f"{len(texts)} x: {texts[0][:160]}"))
    steps = list(plan.steps) if plan is not None else []
    failed = [step for step in steps if step.error]
    soft.append(_soft("every step applies", 1 - len(failed) / len(steps) if steps else 1.0,
                      f"{len(failed)} of {len(steps)} failed" if failed else f"{len(steps)} steps"))
    graphics, captions = added_graphics(base, result)
    style = (captured or {}).get("style")
    if should.get("style"):
        if style is None:
            soft.append(_soft(f"style {should['style']}", 0.0, "no playbook was used"))
        else:
            soft.append(_soft(f"style {should['style']}", style == should["style"], style))
    if should.get("graphics") is not None:
        low, high = should["graphics"]
        soft.append(_soft(f"graphics {low}-{high}", _in_range(graphics, low, high), f"{graphics} added"))
    if should.get("captions"):
        soft.append(_soft("captions", captions > 0, f"{captions} caption clip(s)"))
    if should.get("shorter"):
        low, high = should["shorter"]
        share = result.duration_ms / max(1, original.duration_ms)
        soft.append(_soft(f"length share {low:g}-{high:g}", _in_range(share, low, high) if high > low else 0,
                          f"{share:.2f} of the original"))
    if should.get("length_s"):
        low, high = should["length_s"]
        soft.append(_soft(f"length {low:g}-{high:g} s", _in_range(length, low, high), f"{length:.1f} s"))
    if should.get("hook_sentence"):
        start = hook_on_sentence(result)
        soft.append(_soft("hook starts a sentence", bool(start), "no speech" if start is None else
                          ("yes" if start else "the first word is inside a sentence")))
    unknown = unknown_urdu(answers, original)
    if should.get("urdu_known"):
        soft.append(_soft("Urdu words known", not unknown, ", ".join(unknown[:5])))
    if should.get("seconds_under"):
        soft.append(_soft(f"planned in under {should['seconds_under']} s", seconds <= should["seconds_under"],
                          f"{seconds:.0f} s"))
    return {"hard": hard, "hard_failed": sum(1 for item in hard if not item["passed"]),
            "soft": soft, "soft_score": round(statistics.fmean(item["score"] for item in soft), 3),
            "length_s": round(length, 2), "graphics": graphics, "captions": captions, "urdu_unknown": unknown}


def _craft(result, rules, check_ctx) -> dict:
    """The craft scorecard of the result: soft rows found / measured, and their names."""
    try:
        import craft_checks
    except ImportError:
        return {"measured": False}
    try:
        rows = craft_checks.scorecard(result, rules, {key: value for key, value in check_ctx.items()
                                                      if key not in ("vision", "frame_luma", "changed", "notes")})
    except Exception as error:  # noqa: BLE001 - the scorecard only reports
        return {"measured": False, "error": str(error)[:200]}
    soft = [row for row in rows if row.get("severity") == "soft"]
    found = [row for row in soft if row.get("status") == "found"]
    advisory = [row for row in rows if row.get("severity") == "advisory" and row.get("status") == "found"]
    return {"measured": True, "rows": len(soft), "found": len(found),
            "score": round(1 - len(found) / len(soft), 3) if soft else 1.0,
            "names": [row.get("name", row.get("check", "")) for row in found],
            "advisory_found": [row.get("name", row.get("check", "")) for row in advisory]}


def run_one(task: Task, planner: str, provider, project, *, data_dir: Path, vision=None, shuffles: int = 0,
            frames_dir: Path | None = None) -> dict:
    """Plan ``task`` with ``planner`` on ``project`` (the task's built project, left unchanged), apply the plan on
    a copy and score it. Returns the record (an "error" instead of scores when the planning itself failed)."""
    import agent_runtime
    import auto_plan
    import edit_brief
    import edit_compile
    import motion_templates
    record = {"task": task.id, "planner": planner, "planner_words": PLANNER_WORDS.get(planner, planner)}
    if planner == "rules":
        provider = None  # The playbook's own choices: no model, not even for the owner's unread words.
    if planner in MODEL_PLANNERS and provider is None:
        record["skipped"] = "this planner needs a model"
        return record
    goal = task.goal
    instruction = edit_brief.parse_instruction(task.words)
    import auto_plan
    if instruction.goal in auto_plan.GOALS and instruction.goal != goal:
        # As Complete Edit does (auto_edit_window.complete_edit): the words name the goal and win over the list's.
        goal = instruction.goal
        record["goal_from_words"] = goal
    record["app_route"] = "playbook" if edit_brief.uses_playbook(goal, project, instruction) else "free"
    aspect = "vertical" if project.height > project.width else "landscape"
    rules = _rules(data_dir, goal, aspect)
    placeholders = {"caption_template": motion_templates.default_caption(project)}
    ctx = agent_runtime.Context(rules=rules, placeholders=placeholders, known=None, vision_store=vision,
                                instruction=instruction, languages=list(task.languages),
                                playbook="" if planner == "free" else "auto",
                                brain_planner=planner if planner in edit_compile.PLANNERS else "choose")
    recorder = Recorder(provider) if provider is not None else None
    captured: dict = {}
    original = edit_compile.ask_choices

    def capture(model, brief, playbook, languages=("ur", "en"), **options):
        found = original(model, brief, playbook, languages, **options)
        captured.update(brief=brief, playbook=playbook, languages=languages, kw=options, choices=found[0],
                        problems=found[1], original=original)
        return found
    looked: list = []
    real_look = agent_runtime.look

    def remember_look(before, after, *args, **options):  # The run's own critic, kept so it is not run twice.
        found = real_look(before, after, *args, **options)
        looked.append((_fingerprint(after), found))
        return found
    started = time.perf_counter()
    try:
        with mock.patch.object(edit_compile, "ask_choices", capture),                 mock.patch.object(agent_runtime, "look", remember_look):
            plan, trace = agent_runtime.run(recorder, project, goal, ctx, limits=agent_runtime.Limits(**LIMITS),
                                            sequence=task.id)
    except Exception as error:  # noqa: BLE001 - one failing planner must not stop the run
        record.update(error=f"{type(error).__name__}: {error}"[:400],
                      seconds=round(time.perf_counter() - started, 1))
        record.update(_model_facts(recorder))
        return record
    seconds = time.perf_counter() - started
    derived = planner == "free" and goal in auto_plan.DERIVED_GOALS
    base = auto_plan.plan_base(project, goal) if planner == "free" else project
    result = agent_runtime._apply(base, [step for step in plan.steps if not step.error], ctx.placeholders,
                                  derived=derived)
    check_ctx = agent_runtime._check_context(base, ctx, goal)
    if looked and looked[-1][0] == _fingerprint(result):
        findings, seen = looked[-1][1]  # The run's last look was at this very draft.
    else:
        findings, seen = agent_runtime.look(base, result, ctx, check_ctx, None)
    faces_checked = bool(getattr(seen.get("vision"), "faces_available", False))
    answers = [call["answer"] for call in (recorder.calls if recorder else []) if call["answer"] is not None]
    record.update(score(task, project, base, result, plan=plan, findings=findings, faces_checked=faces_checked,
                        captured=captured, seconds=seconds, answers=answers, derived=derived))
    record.update(seconds=round(seconds, 1), steps=len(plan.steps),
                  failed_steps=sum(1 for step in plan.steps if step.error),
                  own_fixes=sum(1 for step in plan.steps if getattr(step, "own_fix", False)),
                  commands=sorted({step.cmd for step in plan.steps if not step.error}),
                  base_length_s=round(project.duration_ms / 1000, 2), outcome=getattr(trace, "outcome", ""),
                  notes=[str(note)[:200] for note in plan.notes[:6]], summary=str(plan.summary)[:300],
                  critic_notes=[str(note)[:200] for note in seen.get("notes", [])[:4]],
                  craft=_craft(result, rules, check_ctx), choices=_choice_record(captured))
    record.update(_model_facts(recorder))
    if planner in MODEL_PLANNERS and planner != "free":
        record["stability"] = stability(provider, captured, task.id, shuffles)
    if frames_dir is not None:
        frames_dir.mkdir(parents=True, exist_ok=True)
        record["frames"] = [_frame(result, at, frames_dir / f"f{number + 1}.jpg")
                            for number, at in enumerate(frame_times(result.duration_ms))]
        record["frames_dir"] = str(frames_dir)
    return record


def _fingerprint(project) -> tuple:
    """What a draft is, compared cheaply (new clips get new ids, so none are used): its length and every clip's
    track, place, media range, speed and number of effects."""
    return (project.duration_ms, tuple(sorted((clip.track_id, clip.start_ms, clip.in_ms, clip.duration_ms,
                                               float(clip.speed), len(clip.effects)) for clip in project.clips)))


def _model_facts(recorder) -> dict:
    calls = recorder.calls if recorder is not None else []
    return {"calls": len(calls), "model_seconds": round(sum(call["seconds"] for call in calls), 1),
            "tokens": sum(call["tokens"] for call in calls),
            "tokens_estimated": any(call["estimated"] for call in calls),
            "model_errors": [call["error"][:200] for call in calls if call["error"]][:3],
            "prompt_characters": sum(call["prompt_characters"] for call in calls)}


# ----------------------------------------------------------------------------- a run
def summarise(records: list[dict], planners: list[str]) -> dict:
    """Per planner: tasks scored, hard failures, tasks with a hard failure, mean soft and craft scores, the model's
    agreement with the rules, the first-listed rate, stability, unknown Urdu words, time and tokens."""
    summary = {}
    for planner in planners:
        mine = [item for item in records if item["planner"] == planner]
        scored = [item for item in mine if "hard" in item]
        hooks = [item["choices"]["hook_agrees"] for item in scored
                 if item.get("choices") and item["choices"].get("hook_agrees") is not None]
        firsts = [item["choices"]["hook_first_listed"] for item in scored
                  if item.get("choices") and item["choices"].get("hook_first_listed") is not None]
        emphasis = [item["choices"]["emphasis_agreement"] for item in scored
                    if item.get("choices") and item["choices"].get("emphasis_agreement") is not None]
        stable = [item["stability"] for item in scored if item.get("stability") and item["stability"].get("asked")]
        crafted = [item["craft"]["score"] for item in scored if item.get("craft", {}).get("measured")]
        summary[planner] = {
            "words": PLANNER_WORDS.get(planner, planner), "tasks": len(mine), "scored": len(scored),
            "errors": sum(1 for item in mine if item.get("error")),
            "skipped": sum(1 for item in mine if item.get("skipped")),
            "hard_failures": sum(item["hard_failed"] for item in scored),
            "tasks_with_hard_failure": sum(1 for item in scored if item["hard_failed"]),
            "soft_score": round(statistics.fmean(item["soft_score"] for item in scored), 3) if scored else None,
            "craft_score": round(statistics.fmean(crafted), 3) if crafted else None,
            "hook_agreement": round(sum(hooks) / len(hooks), 2) if hooks else None,
            "hook_first_listed": round(sum(firsts) / len(firsts), 2) if firsts else None,
            "emphasis_agreement": round(statistics.fmean(emphasis), 2) if emphasis else None,
            "stability": round(sum(item["same_hook"] for item in stable) / sum(item["asked"] for item in stable), 2)
            if stable else None,
            "urdu_unknown": sum(len(item.get("urdu_unknown", [])) for item in scored),
            "median_seconds": round(statistics.median(item["seconds"] for item in scored), 1) if scored else None,
            "calls": sum(item.get("calls", 0) for item in mine), "tokens": sum(item.get("tokens", 0) for item in mine),
            "model_seconds": round(sum(item.get("model_seconds", 0) for item in mine), 1)}
    return summary


def _cell(value, digits: int = 2) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def table(run: dict) -> str:
    """The run as plain text: the summary per planner, then one line per task and planner."""
    lines = [f"Brain eval {run['id']} - {run['date']} - model: {run['model'] or 'none'} - "
             f"{len(run['tasks'])} tasks, planners: {', '.join(run['planners'])}", ""]
    head = ("planner", "scored", "hard fails", "tasks failed", "soft", "craft", "hook=rules", "hook=1st",
            "emph=rules", "stable", "urdu?", "median s", "calls", "tokens")
    rows = [head]
    for planner, item in run["summary"].items():
        rows.append((planner, f"{item['scored']}/{item['tasks']}", item["hard_failures"],
                     item["tasks_with_hard_failure"], _cell(item["soft_score"]), _cell(item["craft_score"]),
                     _cell(item["hook_agreement"]), _cell(item["hook_first_listed"]),
                     _cell(item["emphasis_agreement"]), _cell(item["stability"]), item["urdu_unknown"],
                     _cell(item["median_seconds"], 1), item["calls"], item["tokens"]))
    lines += _columns(rows) + ["", "Per task (H = hard checks missed, of all; soft 0-1; s = wall seconds):", ""]
    rows = [("task", *run["planners"])]
    for task in run["tasks"]:
        cells = [task]
        for planner in run["planners"]:
            item = next((record for record in run["records"] if record["task"] == task
                         and record["planner"] == planner), None)
            if item is None:
                cells.append("-")
            elif item.get("skipped"):
                cells.append("skipped")
            elif item.get("error"):
                cells.append("ERROR")
            else:
                cells.append(f"H{item['hard_failed']}/{len(item['hard'])} {item['soft_score']:.2f} "
                             f"{item['seconds']:.0f}s")
        rows.append(tuple(cells))
    lines += _columns(rows) + ["", "Hard checks missed:", ""]
    for item in run["records"]:
        for check in item.get("hard", []):
            if not check["passed"]:
                lines.append(f"- {item['task']} / {item['planner']}: {check['check']} ({check['detail']})")
        if item.get("error"):
            lines.append(f"- {item['task']} / {item['planner']}: ERROR {item['error']}")
        if item.get("skipped") and item["planner"] not in MODEL_PLANNERS:
            lines.append(f"- {item['task']} / {item['planner']}: skipped ({item['skipped']})")
    skipped = sorted({(item["task"], item["skipped"]) for item in run["records"] if item.get("skipped")
                      and item["planner"] == "rules"})
    if skipped:
        lines += ["", "Tasks skipped:"] + [f"- {task}: {why}" for task, why in skipped]
    return "\n".join(lines) + "\n"


def _columns(rows) -> list[str]:
    widths = [max(len(str(row[index])) for row in rows) for index in range(len(rows[0]))]
    return ["  ".join(str(cell).ljust(width) for cell, width in zip(row, widths)).rstrip() for row in rows]


def run(tasks: list[Task], media: dict, planners: list[str], provider, *, model_name: str = "",
        shuffles: int = 1, frames: bool = True, out_dir: Path = RESULTS_DIR, review_dir: Path = REVIEW_DIR,
        media_dir: Path = MEDIA_DIR, vision: bool = True, run_id: str = "", progress=print) -> dict:
    """Every task with every planner; writes <out_dir>/<run>.json and <run>.txt and the frames under
    <review_dir>/<run>/<task>/<planner>/. A task whose media is missing is skipped with the reason. The JSON is
    written again after every result, so a run that stops keeps what it measured; the same ``run_id`` again
    resumes it (results already there are kept, only the missing ones are planned)."""
    run_id = run_id or time.strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{run_id}.json"
    records = []
    if path.is_file():
        try:
            earlier = json.loads(path.read_text(encoding="utf-8"))
            records = [item for item in earlier.get("records", []) if not item.get("error")]
        except (OSError, ValueError):
            records = []
    done = {(item["task"], item["planner"]) for item in records}
    started_at = time.strftime("%Y-%m-%d %H:%M:%S")

    def save(complete: bool) -> dict:
        result = {"format": FORMAT, "version": 1, "id": run_id, "date": started_at, "complete": complete,
                  "model": model_name, "planners": list(planners), "tasks": [task.id for task in tasks],
                  "task_info": [{"id": task.id, "about": task.about, "words": task.words, "goal": task.goal}
                                for task in tasks],
                  "shuffles": shuffles, "review_dir": str(review_dir / run_id) if frames else "",
                  "face_model": store is not None, "records": records, "summary": summarise(records, planners)}
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(result, indent=1, ensure_ascii=False, default=str) + "\n",
                             encoding="utf-8", newline="\n")
        os.replace(temporary, path)
        (out_dir / f"{run_id}.txt").write_text(table(result), encoding="utf-8", newline="\n")
        return result
    store = vision_store(media_dir / "vision") if vision else None
    with ExitStack() as stack:
        scratch = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="cutroom-brain-eval-")))
        stack.enter_context(mock.patch.dict(os.environ, {"CUTROOM_DATA_DIR": str(scratch / "data")}))
        for task in tasks:
            wanted = [planner for planner in planners if (task.id, planner) not in done]
            if not wanted:
                continue
            try:
                editor = build_project(task, media, media_dir)
            except MediaMissing as error:
                progress(f"{task.id}: skipped ({error})")
                records += [{"task": task.id, "planner": planner, "skipped": str(error)} for planner in wanted]
                save(False)
                continue
            for planner in wanted:
                progress(f"{task.id}: {planner}...")
                frames_dir = review_dir / run_id / task.id / planner if frames else None
                record = run_one(task, planner, provider, editor.project, data_dir=scratch / task.id / planner,
                                 vision=store, shuffles=shuffles, frames_dir=frames_dir)
                if "hard" in record:
                    progress(f"  hard missed {record['hard_failed']}, soft {record['soft_score']:.2f}, "
                             f"{record['seconds']:.0f} s, {record.get('calls', 0)} call(s)")
                elif record.get("error"):
                    progress(f"  ERROR {record['error'][:200]}")
                records.append(record)
                save(False)
        return save(True)


def make_provider(name: str):
    """A provider from "<provider id>:<model>" ("ollama:qwen3.5:4b"); None for "" or "none"."""
    if not name or name == "none":
        return None
    import ai_providers
    provider_id, _sep, model = name.partition(":")
    return ai_providers.make(provider_id, model=model)


def main(argv=None) -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("run")
    one.add_argument("--planners", default="")
    one.add_argument("--model", default="ollama:qwen3.5:4b", help='"<provider>:<model>", or "none" (rules only)')
    one.add_argument("--tasks", default="")
    one.add_argument("--shuffles", type=int, default=1)
    one.add_argument("--no-frames", action="store_true")
    one.add_argument("--no-vision", action="store_true")
    one.add_argument("--review", type=Path, default=REVIEW_DIR)
    one.add_argument("--media", type=Path, default=MEDIA_DIR)
    one.add_argument("--out", type=Path, default=RESULTS_DIR)
    one.add_argument("--id", default="")
    pairs = commands.add_parser("pairs")
    pairs.add_argument("run")
    pairs.add_argument("--compare", default="rules:choose,choose:outline")
    pairs.add_argument("--out", type=Path, default=None)
    pick = commands.add_parser("pick")
    pick.add_argument("folder", nargs="?", default=None)
    pick.add_argument("--data", type=Path, default=None)
    commands.add_parser("tasks")
    args = parser.parse_args(argv)
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    if args.command == "tasks":
        _media, tasks = load_tasks()
        for task in tasks:
            print(f"{task.id:28} {task.goal:12} {task.words!r} - {task.about}")
        return 0
    if args.command == "pairs":
        import brain_ab_pick
        path = Path(args.run)
        if not path.is_file():
            path = RESULTS_DIR / f"{args.run}.json"
        compare = [tuple(item.split(":", 1)) for item in args.compare.split(",") if ":" in item]
        folder = brain_ab_pick.make_pairs(json.loads(path.read_text(encoding="utf-8")), compare, args.out)
        print(f"Pairs written to {folder}")
        return 0
    if args.command == "pick":
        import brain_ab_pick
        return brain_ab_pick.main([*([args.folder] if args.folder else []),
                                   *(["--data", str(args.data)] if args.data else [])])
    media, tasks = load_tasks()
    if args.tasks:
        wanted = [item.strip() for item in args.tasks.split(",") if item.strip()]
        tasks = [task for task in tasks if task.id in wanted]
    planners = [item.strip() for item in args.planners.split(",") if item.strip()] or planner_names()
    provider = make_provider(args.model)
    from PySide6.QtWidgets import QApplication
    if QApplication.instance() is None and os.name == "nt":
        os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"))
    _app = QApplication.instance() or QApplication([])
    result = run(tasks, media, planners, provider, model_name=args.model if provider is not None else "",
                 shuffles=args.shuffles, frames=not args.no_frames, out_dir=args.out, review_dir=args.review,
                 media_dir=args.media, vision=not args.no_vision, run_id=args.id)
    print(table(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
