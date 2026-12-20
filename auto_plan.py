"""Auto Edit on commands (Continue Build Instructions section 2): Analyze -> Plan -> Validate (dry run) -> self-check
slot -> Apply as one undo step.

Where a plan is applied (the owner's decisions of 12 November 2026, docs/DECISIONS.md P18, Q5, X1-X3): directly in
the open sequence, with no approval step - the window saves a recovery checkpoint first (ai_checkpoints.py). A
goal that makes a different video from the open one (DERIVED_GOALS: the Daily Short) is applied in a NEW sequence
of the same project instead, and the open sequence stays exactly as it was. Either way apply_plan itself refuses a
plan that would cut a protected source range (recitation, quotations), whichever command does the cutting: on the
open timeline a protected range that was fully there stays fully there; a new sequence shows it whole or not at
all.

A plan is the headless runner's format: {"summary", "steps": [{"cmd", "args", "reason", "confidence"}]}. The model
gets the goal, the open sequence (tracks, clips and markers with their ids and times), the transcript on timeline
time (when there is one) and only the commands tagged for the goal - read fresh from the command registry on every
run, so a new tool is known at once. Its answer is constrained by a JSON schema (a grammar or structured output)
where the provider supports it, then validated step by step (names, types, ranges) and dry-run on a copy of the
project; the errors go back to the model for correction (at most two rounds) before the owner sees the plan.

Arguments the model cannot write itself are placeholders the window resolves: "@caption_template" (the default
caption style, in the project's Brand Kit), "@brand_kit" (the project's kit, resolved with its files). Commands
that arrived after Auto Edit first ran are "new tools": proposed, but never ticked in the review by themselves
(trial mode) until the owner has used them.

Without a model, the rules-based planner (planner.py) still proposes the cuts of a talk: its pauses become one
timeline.extract_many step.

Plan version 2, B5 (planning quality): the transcript is packed (packed_transcript: close cues of a clip on one
line, times as short seconds) with delivery tags measured on the recording's speech map (delivery_tags.py:
{energetic}, {subdued}, {long pause}); every answer's cut times move to the measured sound and the frame grid
before they are checked (cut_edges.py); the owner's past choices go into the prompt as examples and, after 50
decisions, calibrate the confidence shown (ai_learning.py); a story goal's steps may carry a beat (BEATS: hook,
context, payoff, call to action). The Daily Short's task puts faithfulness before the hook (decision R17), and the
critic checks it (rules_engine: short_ending, meaning_cut, citation_whole).
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, field
import json
import re
from pathlib import Path
import time

import command_catalog
import command_layer
from ai_providers import ProviderError

MAX_ROUNDS = 2          # Correction rounds after the first answer.
MAX_STEPS = 80
GOALS = {
    # key: (title, what the model is asked to do, catalog goal tags whose commands it may use)
    "clean_talk": ("Clean a talk",
                   "Tighten the talk: remove long pauses, false starts, repeated words and filler where a cut is "
                   "clean, keeping the meaning and the speaker's natural rhythm. Never cut Quran recitation or a "
                   "quotation in the middle of a verse.", ("clean talk", "cutting")),
    "captions": ("Captions",
                 "Add readable captions for the speech: short lines (at most about 42 characters), cues that follow "
                 "the transcript's timing, no caption over a cut.", ("captions",)),
    # The owner's decision R17: faithfulness first, the hook second, never anger or controversy as the draw.
    "daily_short": ("Daily Short",
                    "Make one vertical Short under 60 seconds from the strongest passage. Faithfulness comes first: "
                    "whole sentences (never end in the middle of one), every quotation and Quran verse whole with "
                    "who said it, and no cut that drops a 'not', 'except' or 'but' from the words kept. Then the "
                    "hook in the first 3 seconds, tight cuts, captions; keep text away from the bottom and right "
                    "edges. Never choose a passage for anger or controversy.",
                    ("shorts", "cutting", "captions")),
    "documentary": ("Documentary",
                    "Shape the material into a clear documentary structure: chapters as markers, lower thirds and "
                    "titles where they help, B-roll and transitions only where they serve the story.",
                    ("documentary", "structure", "graphics", "cutting")),
    "polish": ("Polish",
               "Finish the edit: sound levels and fades, smooth transitions at hard cuts, titles where needed, "
               "gentle motion on still pictures.", ("audio", "graphics", "motion")),
    # Step 15 (docs/PHASE_C_SKILLS.md section 2): the podcast-multicam skill's goal. The transcript's speaker labels
    # ("Name: words", subtitles.speaker_of) say who speaks when; the camera angles are stacked video tracks.
    "podcast": ("Podcast",
                "Edit a podcast or conversation filmed with several cameras: show the person who is speaking (the "
                "transcript's speaker labels, 'Name: words', say who speaks when; each camera angle is a video "
                "track), tighten long pauses and false starts where the cut is clean, and keep the voices at an "
                "even level.", ("multicam", "clean talk", "cutting", "audio")),
}
# Goals that make a different video from the open one (owner's decision X2): their plan is applied in a NEW sequence
# of the same project and the open sequence stays exactly as it was. Reels, clips and platform versions join later.
DERIVED_GOALS = {"daily_short"}
# The recitation words of the goal texts, sent only when the video has recitation (has_recitation): a 4B model told
# "Never cut Quran recitation" about a family video wrote "respecting Quranic recitation" and changed nothing (the
# owner's Complete Edit of 14 November). Without recitation the words become the short neutral text. The rules
# themselves (protected ranges, no music under recitation) stay on and are still checked.
GOAL_RECITATION = {
    "clean_talk": ("Never cut Quran recitation or a quotation in the middle of a verse.",
                   "Keep every quotation whole."),
    "daily_short": ("every quotation and Quran verse whole", "every quotation whole"),
}
# Polish on a video without talk (the owner's family video, 14 November): with no transcript a small model planned
# nothing ("no transcript provided"); this line says what to make of the pictures alone.
PICTURE_TASK = {
    "polish": ("This video has no talk and no transcript: that is fine. Make it look finished from the pictures "
               "alone. 1) An opening title for the first 3 seconds, inside the safe margins, for example graphic.add "
               "{{\"graphic\": {title}, \"track_id\": \"<the empty video track above the picture>\", \"start_ms\": 0, "
               "\"duration_ms\": 3000}}. 2) A slow zoom on each picture clip: two "
               "clip.transform steps, {{\"clip_id\": \"<the clip>\", \"values\": {{\"scale\": 1.0}}, "
               "\"keyframe_times\": {{\"scale\": 0}}}}, then the same with scale 1.1 at the clip's length in ms."),
}
# Words that make a line about recitation (rule lines, example plans); the skills mark their recitation parts.
RECITATION_WORDS = re.compile(r"\b(quran\w*|qur'an\w*|recit\w*|verses?|ayahs?|ayat|tilawa\w*)\b", re.IGNORECASE)
RECITATION_START, RECITATION_END = "<!-- recitation -->", "<!-- /recitation -->"
_RECITATION_BLOCK = re.compile(re.escape(RECITATION_START) + r".*?" + re.escape(RECITATION_END) + r"[ \t]*\n?",
                               re.DOTALL)
SHORT_FRAME = (1080, 1920)  # The Daily Short's frame: vertical, as Reframe for Vertical / Shorts makes it.
# Commands a model is never offered: their arguments are records only the tools that made them can write, they
# act on the project as a whole or they only make sense from the interface.
NOT_FOR_MODELS = {"composition.update", "media.relink", "media.add", "clip.isolate_subject", "sequence.delete",
                  "sequence.switch", "sequence.add", "sequence.duplicate", "sequence.settings", "keyframe.replace",
                  "effect.paste", "clip.paste", "brand.apply", "brand.insert_intro",
                  "sequence.import_timeline",  # Reads a file the owner chose (interchange_import.py).
                  # Its clips come only from a story render (story_maker.py); the design flow places it.
                  "story.apply",
                  # Takes a sound file Enhance speech renders first, and its recitation_choice is only ever the
                  # owner's own (speech_enhance.py).
                  "audio.enhance_speech",
                  "effect.install_package",  # Reads a package file the owner chose (effect_packages.py).
                  "brand.insert_outro", "brand.watermark",
                  # Imports a file the owner downloaded himself into the motion asset library (motion_assets.py).
                  "motion.asset_import",
                  # Saving a taught style changes the owner's own style library (style_teacher.py; Learn > Teach).
                  "style.save",
                  # Coming back to an AI checkpoint is the owner's decision (Auto Edit > Restore AI Checkpoint...).
                  "project.restore_checkpoint",
                  # The template library is the owner's: a model inserts and fills templates, never saves or deletes.
                  "template.save", "template.delete",
                  # Vidu's learning is the owner's: a model never makes, changes or approves a rule or a memory.
                  "rule.create", "rule.update", "rule.disable", "rule.delete", "rule.suggest", "rule.approve",
                  "memory.remember", "memory.forget",
                  # The skills are the owner's too: a model never switches one on or off (skills.py).
                  "skill.list", "skill.enable", "skill.disable",
                  # Drafting a skill from the owner's own edit reads his command journal (skill_capture.py).
                  "skill.capture",
                  # B-roll is placed only after the owner ticks it: broll.apply records his approval (broll.py).
                  "broll.apply",
                  # A generated picture or video spends money; only the owner asks for one (generate.py).
                  "media.generate",
                  # A voice-over spends money and makes a synthetic voice: only the owner asks for one.
                  "audio.generate_voice",
                  # They take a sound file Cutroom renders first (Reduce echo, the learnt room tone), and de-reverbing a
                  # recitation is only ever the owner's own choice (dereverb.py, pause_cleanup.py).
                  "audio.dereverb", "timeline.remove_pauses", "audio.room_tone",
                  # Which words of a verse's Kanzul Iman line to keep is only the owner's choice (decision R22).
                  "quran.keep_words",
                  # It takes the voice-only file Cutroom renders first (Remove Background Music, vocal_separator.py):
                  # the menu and Complete Edit's own step render it and then run this command (decision 60).
                  "audio.remove_music",
                  # A take the owner recorded himself; only he may place it over recitation (voice_record.py, R44).
                  "audio.place_recorded_voice",
                  # A motion graphics render runs Node and a browser for minutes; Remotion's licence is the owner's
                  # (engines.py).
                  "engine.render_layer"}
# multicam.cut_to_angle is offered (step 15): only the podcast goal carries the "multicam" tag, and switching to the
# speaker's camera is that goal's work.
GROUPS = (("Cuts", ("timeline.", "clip.split", "clip.trim", "clip.ripple", "clip.remove", "clip.move", "clip.slip",
                    "clip.roll", "clip.slide", "clip.add", "multicam.")),
          ("Captions", ("captions.", "text.")),
          ("Graphics", ("graphic.", "title.", "brand.", "layer.")),
          ("Zooms and motion", ("keyframe.", "clip.transform", "clip.speed")),
          ("Sound", ("audio.",)),
          ("Transitions", ("transition.",)),
          ("Markers and structure", ("marker.", "track.", "sequence.")))


def group_of(command_id: str) -> str:
    for title, prefixes in GROUPS:
        if command_id.startswith(prefixes):
            return title
    return "Effects and other"


BEATS = ("hook", "context", "payoff", "call_to_action")  # Plan v2 B5: the part of the story a step serves.
BEAT_TITLES = {"hook": "Hook", "context": "Context", "payoff": "Payoff", "call_to_action": "Call to action"}
BEAT_GOALS = {"daily_short", "documentary"}  # Goals whose plans tell a story: their schema asks for a beat.
NO_BEAT = "none"  # What the schema takes for a step that serves no beat (every structured output allows it).


@dataclass
class Step:
    cmd: str
    args: dict
    reason: str = ""
    confidence: float = 0.5
    error: str = ""          # Why the step failed validation (it is then shown, not ticked, never applied).
    new_tool: bool = False   # A command Auto Edit has not seen before (trial mode).
    beat: str = ""           # Optional: hook / context / payoff / call_to_action (BEATS); "" for none.
    model_confidence: float | None = None  # The model's own confidence when the owner's decisions calibrated it.

    @property
    def group(self) -> str:
        return group_of(self.cmd)

    @property
    def destructive(self) -> bool:
        spec = command_layer.REGISTRY.get(self.cmd)
        return bool(spec and spec.destructive)


@dataclass
class Plan:
    goal: str
    summary: str
    steps: list[Step]
    provider: str = ""
    model: str = ""
    rounds: int = 0
    notes: list[str] = field(default_factory=list)
    created: str = field(default_factory=lambda: time.strftime("%Y-%m-%d %H:%M:%S"))

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Plan":
        steps = [Step(**{k: v for k, v in step.items() if k in Step.__dataclass_fields__})
                 for step in data.get("steps", [])]
        return cls(**{**{k: v for k, v in data.items() if k in cls.__dataclass_fields__}, "steps": steps})

    def valid_steps(self) -> list[Step]:
        return [step for step in self.steps if not step.error]


# ----------------------------------------------------------------------------- what the model is given
# What a command needs from the video before a plan can use it (the slow-path audit of 14 November, item 3: a 21 s
# clip with no words and no sound was offered 11 word commands, and every one the model chose failed). The first
# entry whose id or prefix matches decides; the command is offered when the video has ANY of the facts named
# (project_facts). A command no entry names needs nothing.
NEEDS = (
    (("chapters.make", "media.attach_transcript", "caption.retime_words", "clip.cue_on_word"), ("words",)),
    (("captions.insert_template", "captions.add"), ()),  # New captions with the model's own cues: always.
    (("captions.", "speakers.label_captions"), ("words", "captions")),
    (("speakers.rename", "speakers.remove", "speakers.select"), ("speakers",)),
    (("audio.", "source.sound_type", "speakers.detect", "track.bus"), ("sound",)),
    (("multicam.",), ("angles",)),
)
# What a plan cannot fix when the video lacks it, in the words of the end message (lacking, unfixable_note).
LACKS = {"words": "a transcript", "sound": "sound", "captions": "captions or a transcript",
         "speakers": "detected speakers", "angles": "a second camera angle"}
_WORDS_PROBLEM = re.compile(r"transcript|\bwords?\b", re.IGNORECASE)
_SOUND_PROBLEM = re.compile(r"\b(sound|audio)\b", re.IGNORECASE)


def needs_of(command_id: str) -> tuple:
    """The facts a command needs (any one of them; NEEDS), () for none - also for an entry of NEEDS with ()."""
    for names, facts in NEEDS:
        if command_id.startswith(names):
            return facts
    return ()


def changes_nothing(spec) -> bool:
    """A command that only reads (its description says "Changes nothing": broll.propose, chapters.text...): a plan
    step with it always fails the dry run ("changed nothing"), so a plan is never offered one."""
    return "changes nothing" in spec.description.casefold()


def project_facts(project) -> set:
    """What the video has, for the commands it can use (NEEDS): "words" (a transcript on the timeline, has_words),
    "sound" (a picture or sound file with sound in the Media Bin), "captions" (a caption track with clips),
    "speakers" (detected speaker turns) and "angles" (two or more video tracks with pictures)."""
    facts = set()
    if has_words(project):
        facts.add("words")
    for source in getattr(project, "sources", ()):
        if getattr(source, "has_audio", False) and getattr(source, "media_type", "") in ("Video", "Audio"):
            facts.add("sound")
        if (getattr(source, "speakers", None) or {}).get("turns"):
            facts.add("speakers")
    tracks = {track.id: track for track in getattr(project, "tracks", ())}
    caption_tracks, picture_tracks = set(), set()
    for clip in getattr(project, "clips", ()):
        track = tracks.get(clip.track_id)
        if track is None or getattr(clip, "is_group", False) or track.kind != "Video":
            continue
        try:
            source = project.source(clip.source_id)
        except (KeyError, ValueError):
            continue
        if track.name.casefold().startswith("caption"):
            caption_tracks.add(track.id)
        elif getattr(source, "media_type", "") in ("Video", "Image"):
            picture_tracks.add(track.id)
    if caption_tracks:
        facts.add("captions")
    if len(picture_tracks) >= 2:
        facts.add("angles")
    return facts


def commands_for(goal: str, project=None) -> list:
    """The registered commands tagged for the goal (fresh from the registry), minus those a model may not use. With
    ``project`` (a plan of it), also minus those it cannot use there: the commands that only read (changes_nothing)
    and those that need what the video lacks (NEEDS, project_facts) - no words, no word commands; no sound, no sound
    commands; one camera, no multicam."""
    command_catalog.install_commands()
    tags = set(GOALS[goal][2])
    specs = sorted((spec for spec in command_layer.REGISTRY.values()
                    if tags & set(spec.goals) and spec.id not in NOT_FOR_MODELS), key=lambda spec: spec.id)
    if project is None:
        return specs
    facts = project_facts(project)
    return [spec for spec in specs if not changes_nothing(spec)
            and (not needs_of(spec.id) or facts & set(needs_of(spec.id)))]


def lacking(step, facts: set) -> str:
    """The fact the video lacks that made ``step`` fail ("words", "sound"...; a model cannot fix that), "" when a
    corrected plan could fix it: the step's command needs what the video does not have (NEEDS), or its error speaks
    of words or a transcript on a video without words, or of sound on a video without sound."""
    if not getattr(step, "error", ""):
        return ""
    needs = needs_of(step.cmd)
    if needs and not facts & set(needs):
        return needs[0]
    if "words" not in facts and _WORDS_PROBLEM.search(step.error):
        return "words"
    if "sound" not in facts and _SOUND_PROBLEM.search(step.error):
        return "sound"
    return ""


def unfixable_note(steps, facts: set) -> str:
    """The end message when every failed step of ``steps`` failed for what the video lacks (lacking), so no fix
    round is asked for: "" when there is no failed step or a model could fix one of them."""
    failed = [step for step in steps if getattr(step, "error", "") and not getattr(step, "conflict", False)]
    reasons = [lacking(step, facts) for step in failed]
    if not failed or not all(reasons):
        return ""
    missing = " or ".join(LACKS.get(reason, reason) for reason in dict.fromkeys(reasons))
    advice = (" Make the transcript first (Sequence > Transcribe Media Offline), or choose Polish."
              if "words" in reasons else "")
    return (f"No fix round: every step that failed needs {missing}, and this video has none, so the model cannot "
            f"fix it.{advice}")


# The goals that work on the words of a talk: "Plan an Edit with AI" says so up front on a video without a transcript
# (no_words_reason) instead of spending a model round (audit item 4).
WORD_GOALS = {"clean_talk", "captions", "daily_short", "podcast"}


def no_words_reason(goal: str, project) -> str:
    """Why ``goal`` cannot be planned on this video (it works on the words and the video has no transcript), in
    plain words with what to do; "" when it can."""
    if goal not in WORD_GOALS or project is None or has_words(project):
        return ""
    title = GOALS[goal][0]
    if "sound" not in project_facts(project):
        return (f"\"{title}\" works on the talk, and this video has no sound. Choose Polish to finish it from the "
                f"pictures.")
    rules = (" Auto Edit > Clean a Talk with Rules (no model) cuts the pauses without words."
             if goal == "clean_talk" else "")
    return (f"\"{title}\" works on the words of the talk, and this video has no transcript yet. Make the transcript "
            f"first (Sequence > Transcribe Media Offline), or choose Polish to finish it from the pictures.{rules}")


def plan_schema(command_ids, *, short_text: bool = False, beats: bool = False) -> dict:
    """The answer's JSON schema. Arguments travel as a JSON text (each command has its own), checked afterwards.
    ``short_text`` (a local model, which writes a few pieces a second on a laptop) caps the summary and each
    reason in the schema itself; not for paid services, whose structured outputs do not all take string lengths.
    ``beats`` (a story goal, BEAT_GOALS) asks each step for its beat: one of BEATS or "none" - required, as strict
    structured outputs need every property, and "none" keeps it optional in practice."""
    summary, reason = {"type": "string"}, {"type": "string"}
    if short_text:
        summary, reason = {"type": "string", "maxLength": 300}, {"type": "string", "maxLength": 120}
    properties = {"cmd": {"type": "string", "enum": sorted(command_ids)}, "args_json": {"type": "string"},
                  "reason": reason, "confidence": {"type": "number"}}
    required = ["cmd", "args_json", "reason", "confidence"]
    if beats:
        properties["beat"] = {"type": "string", "enum": [NO_BEAT, *BEATS]}
        required.append("beat")
    return {"type": "object", "additionalProperties": False, "required": ["summary", "steps"],
            "properties": {
                "summary": summary,
                "steps": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False, "required": required,
                    "properties": properties}}}}


def beat_of(value) -> str:
    """A model's beat as one of BEATS ("call to action" and "Call-To-Action" included), "" for none or unknown."""
    text = "_".join(str(value or "").strip().casefold().replace("-", " ").split())
    return text if text in BEATS else ""


def short_answers(provider) -> bool:
    """Cutroom's own local model: a capped summary and short reasons (plan_schema(short_text=True))."""
    return getattr(provider, "id", "") == "local"


class Aliases:
    """Short stand-in ids for the model: clips c1, c2..., markers m1..., tracks with long ids t1... A clip id is 32
    characters (about 20 of a model's pieces), read in the request and written again in every step that names it -
    on a laptop a local model writes a few pieces a second. ``text()`` puts the stand-ins into a request (only the
    ids of this project, whole words); ``restore()`` turns them back into the real ids in a step's arguments (the
    value of an argument named ..._id / ..._ids that is exactly a stand-in, also inside lists and objects - a
    title's text "c1" stays text); real ids stay valid both ways."""

    def __init__(self, project):
        taken = {clip.id for clip in project.clips} | {track.id for track in project.tracks} | \
            {marker.id for marker in project.markers}
        self.to_alias: dict[str, str] = {}
        counters = {"c": 0, "m": 0, "t": 0}

        def name(prefix):
            while True:
                counters[prefix] += 1
                alias = f"{prefix}{counters[prefix]}"
                if alias not in taken:
                    return alias
        for clip in sorted(project.clips, key=lambda clip: (clip.start_ms, clip.track_id, clip.id)):
            if len(clip.id) > 8:
                self.to_alias[clip.id] = name("c")
        for marker in sorted(project.markers, key=lambda marker: (marker.position_ms, marker.id)):
            if len(marker.id) > 8:
                self.to_alias[marker.id] = name("m")
        for track in project.tracks:
            if len(track.id) > 8:
                self.to_alias[track.id] = name("t")
        self.to_real = {alias: real for real, alias in self.to_alias.items()}
        self._pattern = re.compile(r"\b(" + "|".join(map(re.escape, sorted(self.to_alias, key=len, reverse=True)))
                                   + r")\b") if self.to_alias else None

    def text(self, value: str) -> str:
        if self._pattern is None:
            return value
        return self._pattern.sub(lambda match: self.to_alias[match.group(1)], value)

    def restore(self, value, key: str = ""):
        if isinstance(value, str):
            is_id = key == "id" or key.endswith("_id") or key.endswith("_ids") or key == "ids"
            return self.to_real.get(value, value) if is_id else value
        if isinstance(value, list):
            return [self.restore(item, key) for item in value]
        if isinstance(value, dict):
            return {name: self.restore(item, str(name)) for name, item in value.items()}
        return value

    def restore_steps(self, steps) -> list:
        for step in steps:
            step.args = self.restore(step.args)
        return steps


def _seconds(ms) -> str:
    return f"{int(ms) / 1000:.2f}"


def project_brief(project, *, max_clips: int = 300) -> str:
    """The open sequence as text: size and rate, tracks, clips (ids, times, media, title text), markers."""
    lines = [f"Sequence '{project.sequence_name}': {project.width}x{project.height} at {project.fps} fps, "
             f"{_seconds(project.duration_ms)} s long.", "Tracks:"]
    lines += [f"- {track.id}: {track.name} ({track.kind}{', locked' if track.locked else ''})"
              for track in project.tracks]
    lines.append("Clips (id, track, start s - end s, media):")
    clips = sorted(project.clips, key=lambda clip: (clip.start_ms, clip.track_id))
    for clip in clips[:max_clips]:
        source = project.source(clip.source_id)
        what = source.name
        if source.graphic is not None and source.graphic.kind == "text":
            what = f"text \"{source.graphic.text[:80]}\""
        elif source.graphic is not None:
            what = f"{source.graphic.kind} graphic"
        lines.append(f"- {clip.id}: {clip.track_id}, {_seconds(clip.start_ms)}-{_seconds(clip.end_ms)}, {what}"
                     f"{f' (source from {_seconds(clip.in_ms)} s)' if source.media_type == 'Video' else ''}")
    if len(clips) > max_clips:
        lines.append(f"... and {len(clips) - max_clips} more clips.")
    if project.markers:
        lines.append("Markers: " + "; ".join(f"{marker.id} at {_seconds(marker.position_ms)} s '{marker.name}'"
                                              for marker in project.markers[:100]))
    return "\n".join(lines)


def timeline_transcript(project, *, max_chars: int = 24000) -> tuple[str, bool]:
    """The words of the clips on the timeline, on timeline time ("[start-end] text" per cue), and whether it was
    shortened to ``max_chars`` (the plan then covers the start; the review says so)."""
    rows = []
    for clip in sorted(project.clips, key=lambda clip: clip.start_ms):
        source = project.source(clip.source_id)
        if not getattr(source, "transcript", None) or not getattr(clip, "sound", True):
            continue
        rate = getattr(clip, "speed", 1.0) or 1.0
        for start, end, text in (cue[:3] for cue in source.transcript):
            if end <= clip.in_ms or start >= clip.in_ms + clip.duration_ms * rate:
                continue
            at = clip.start_ms + max(0, start - clip.in_ms) / rate
            until = clip.start_ms + min(clip.duration_ms * rate, end - clip.in_ms) / rate
            rows.append((at, f"[{_seconds(at)}-{_seconds(until)}] {text.strip()}"))
    rows.sort()
    text, shortened = "", False
    for _at, row in rows:
        if len(text) + len(row) + 1 > max_chars:
            shortened = True
            break
        text += row + "\n"
    return text, shortened


# ----- the packed transcript (plan v2 B5, section 6.4 row 1): fewer pieces for the model to read
PACK_GAP_MS = 300        # Cues of one clip closer than this join one line (a pause is never planned inside them).
PACK_LINE_MS = 10000     # A line holds at most this much time...
PACK_LINE_CHARS = 200    # ... and this many characters.
PACK_SENTENCE_MS = 6000  # A line this long ends at a full stop.
# Measured on a ten-minute talk (tests/test_planning_quality): 151 cues became 91 lines; the transcript has 26 %
# fewer pieces (2 798 -> 2 064; characters 9 463 -> 8 295) and the clean-talk request 13 % fewer (about 5 695 ->
# 4 974; characters 20 281 -> 19 163).
TRANSCRIPT_HEADING = "Transcript (timeline seconds, start-end; {tags} are measured from the sound):"


def short_seconds(ms) -> str:
    """Seconds written as short as they go without losing a hundredth: 12.3, 754.25, 8."""
    return f"{ms / 1000:.2f}".rstrip("0").rstrip(".")


def _heard_cues(project) -> list:
    """[(clip, source, [(timeline start, timeline end, text, source start, source end)])] of the clips whose words
    are heard on the timeline (timeline_transcript's cues), in timeline order."""
    result = []
    for clip in sorted(project.clips, key=lambda clip: clip.start_ms):
        source = project.source(clip.source_id)
        if not getattr(source, "transcript", None) or not getattr(clip, "sound", True):
            continue
        rate = getattr(clip, "speed", 1.0) or 1.0
        clip_out = clip.in_ms + clip.duration_ms * rate
        cues = []
        for start, end, text in (cue[:3] for cue in source.transcript):
            if end <= clip.in_ms or start >= clip_out or not str(text).strip():
                continue
            at = clip.start_ms + max(0, start - clip.in_ms) / rate
            until = clip.start_ms + min(clip.duration_ms * rate, end - clip.in_ms) / rate
            cues.append((at, until, str(text).strip(), max(start, clip.in_ms), min(end, clip_out)))
        if cues:
            result.append((clip, source, sorted(cues)))
    return result


def _joins(line, at: float, until: float, text: str, pauses) -> bool:
    """Whether a cue joins the line before it (same clip): close after it, the line stays short, no speaker label
    starts the cue, a long line ends at its full stop, and no measured long pause lies between them."""
    from subtitles import speaker_of
    from rules_engine import SENTENCE_END
    if at - line.until > PACK_GAP_MS or until - line.at > PACK_LINE_MS:
        return False
    if len(line.text) + 1 + len(text) > PACK_LINE_CHARS or speaker_of(text)[0]:
        return False
    if line.until - line.at >= PACK_SENTENCE_MS and line.text.rstrip("\"'”’»)] ").endswith(SENTENCE_END):
        return False
    return not any(pause.at < at + PACK_GAP_MS and pause.until > line.until - PACK_GAP_MS for pause in pauses)


def packed_transcript(project, *, max_chars: int = 24000, maps=None, window=None) -> tuple[str, bool]:
    """The words on the timeline as the plan reads them, packed: one line per stretch ("start-end words", times in
    seconds as short as they go - short_seconds), the cues of a clip joined while they follow each other closely
    (_joins), and the measured delivery tags of delivery_tags.py: {energetic} / {subdued} on a line, and
    "start-end {long pause}" lines where the recording's speech map hears no voice for 1.2 s or more. ``maps``:
    source -> speech map (None: cut_edges.map_lookup(), the cached maps; False: no tags). ``window``: (start_ms,
    end_ms) - only the lines that start inside it (a long talk planned in parts, transcript_windows). Returns (the
    text, whether it was shortened to ``max_chars``)."""
    rows = _packed_rows(project, maps, max_chars)
    if rows is None:
        return "", bool(_heard_cues(project))
    text, shortened = "", False
    for at, row in rows:
        if window is not None and not window[0] <= at < window[1]:
            continue
        if len(text) + len(row) + 1 > max_chars:
            shortened = True
            break
        text += row + "\n"
    return text, shortened


def transcript_windows(project, *, max_chars: int = 24000, maps=None) -> list[tuple[int, int]]:
    """The parts a long talk is planned in (architecture audit, 17 Nov 2026: the plan covered only the start of a
    transcript longer than ``max_chars``): consecutive (start_ms, end_ms) timeline windows whose packed lines each
    fit ``max_chars``, together covering the whole timeline. One window (0, the end) when it fits at once."""
    end = max((clip.end_ms for clip in project.clips), default=0) + 1
    rows = _packed_rows(project, maps, max_chars)
    if not rows:
        return [(0, end)]
    windows, start, size = [], 0, 0
    for at, row in rows:
        if size and size + len(row) + 1 > max_chars:
            windows.append((start, int(at)))
            start, size = int(at), 0
        size += len(row) + 1
    windows.append((start, end))
    return windows


def _packed_rows(project, maps, max_chars: int = 1):
    """[(timeline ms, packed line)] of packed_transcript, in time order; None when ``max_chars`` is 0 or less."""
    import delivery_tags
    clips = _heard_cues(project)
    if max_chars <= 0:
        return None
    if maps is None:
        from cut_edges import map_lookup
        maps = map_lookup()
    found: dict = {}

    def speech_map(source):
        if maps is False:
            return None
        if source.id not in found:
            found[source.id] = maps(source)
        return found[source.id]
    stretches, lines_of = [], {}
    for clip, source, cues in clips:
        heard = speech_map(source)
        pauses = delivery_tags.long_pauses(heard, clip)
        lines = []
        for at, until, text, source_start, source_end in cues:
            if lines and _joins(lines[-1], at, until, text, pauses):
                line = lines[-1]
                line.until, line.text = max(line.until, until), f"{line.text} {text}"
                line.source_end = max(line.source_end, source_end)
            else:
                lines.append(delivery_tags.Stretch(at, until, text, source.id, source_start, source_end))
        lines_of.setdefault(source.id, []).extend(lines)
        stretches += lines + pauses
    for source_id, lines in lines_of.items():
        delivery_tags.tag_stretches(lines, found.get(source_id))
    stretches.sort(key=lambda item: (item.at, not item.text))
    rows = []
    for stretch in stretches:
        tags = f" {{{', '.join(stretch.tags)}}}" if stretch.tags else ""
        rows.append((stretch.at, f"{short_seconds(stretch.at)}-{short_seconds(stretch.until)}"
                     + (f" {stretch.text}" if stretch.text else "") + tags))
    return rows


def dict_keys(spec, param) -> tuple:
    """The keys a dict argument understands, where the command's own table says so cheaply. Validation cannot see
    a misspelt key inside a dict (the command keeps the keys it knows and drops the rest), so the model is told
    the names up front."""
    if param.kind != "dict":
        return ()
    if spec.id == "audio.processing":
        from audio_cleanup import LIMITS
        return tuple(LIMITS)
    if spec.id == "clip.transform":
        from effects import EFFECT_SPECS
        return tuple(EFFECT_SPECS["transform"]["defaults"])
    return ()


COMPACT_CHARS = 240  # A compact command line's text at most (compact_description).
COMPACT_CHOICES = 8  # Choices shown in a compact line (transition.add has about 40 kinds).
# Sentences a model does not need to plan with: what a command returns, its undo step, that it reads only.
_NOT_FOR_PLANS = ("Returns ", "One undo", "Changes nothing", "Nothing changes")
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"'(])")


def compact_description(spec) -> str:
    """A command's description in one short line for a model on this PC (compact_for): its first sentence, then the
    later ones that explain an argument, at most COMPACT_CHARS characters (cut at a word); never what it returns."""
    sentences = _SENTENCE.split(" ".join(spec.description.split()))
    names = [param.name for param in spec.params]
    kept = sentences[:1] + [sentence for sentence in sentences[1:] if not sentence.startswith(_NOT_FOR_PLANS)
                            and any(re.search(rf"\b{re.escape(name)}\b", sentence) for name in names)]
    text = " ".join(kept)
    if len(text) > COMPACT_CHARS:
        text = text[:text.rfind(" ", 0, COMPACT_CHARS - 3)].rstrip(" ,;:") + "..."
    return text


def compact_for(provider) -> bool:
    """Whether ``provider`` is a model on this PC (Cutroom's own, Ollama, LM Studio): it reads the compact command
    lines (command_list(compact=True)) and the rules without their names. Reading is the slow part there - 7 263
    pieces took 15 minutes on the owner's processor (audit item 3) - and a paid model keeps the full text."""
    from ai_providers import PROVIDERS
    info = PROVIDERS.get(getattr(provider, "id", ""))
    return info is not None and not info.leaves_pc


def command_list(specs, *, compact: bool = False) -> str:
    """The commands as the model reads them: "- id(argument: type, ...): description Use when: ..." - or, ``compact``
    (a model on this PC), "- id(argument: type, optional?: type): one short line" (compact_description)."""
    lines = []
    for spec in specs:
        params = []
        for param in spec.params:
            detail = param.kind
            if param.choices and compact:  # The first ones only (the catalog lists the common ones first).
                detail += " " + "/".join(map(str, param.choices[:COMPACT_CHOICES]))
            elif param.choices:
                detail += (" " if compact else " one of ") + "/".join(map(str, param.choices))
            elif compact and (param.maximum or 0) >= 86_400_000:
                pass  # A time anywhere in a day: the range says nothing a model needs.
            elif param.minimum is not None or param.maximum is not None:
                detail += f" {param.minimum if param.minimum is not None else ''}..{param.maximum if param.maximum is not None else ''}"
            keys = dict_keys(spec, param)
            if keys:
                detail += " with keys " + "/".join(keys)
            if compact:
                params.append(f"{param.name}{'' if param.required else '?'}: {detail}")
            else:
                params.append(f"{param.name}: {detail}{'' if param.required else ' (optional)'}")
        text = compact_description(spec) if compact else f"{spec.description} Use when: {spec.use_when}"
        lines.append(f"- {spec.id}({', '.join(params)}): {text}{' [destructive]' if spec.destructive else ''}")
    return "\n".join(lines)


COMPACT_HEADING = "Commands you may use (an argument with ? is optional):"


SYSTEM = """You are Cutroom's Auto Edit planner. You plan an edit as a list of Cutroom commands; you never change the
project yourself. Rules:
- Use only the commands listed, with exactly their argument names. Times are whole milliseconds on the timeline.
- Refer to clips, tracks and markers only by the ids given (short ids such as c3 or m1 are fine). A clip id stays
  valid after other steps change times, but a step that removes or splits a clip changes which ids exist after it:
  plan in order.
- "args_json" is a JSON object as text, for example {"start_ms": 1000, "end_ms": 2500}.
- For a caption template argument write "@caption_template"; never invent file paths.
- Give each step a short reason the editor can check (at most 15 words), and a confidence from 0 (a guess) to 1
  (certain). Keep the summary to one or two sentences.
- Prefer few, clear steps. If the goal cannot be reached with these commands, return no steps and say why in the
  summary.
Answer with one JSON object: {"summary": "...", "steps": [{"cmd", "args_json", "reason", "confidence"}]}."""


TEMPLATE_GOALS = {"graphics", "captions", "shorts", "documentary"}  # Goals whose plans may insert library templates.


def template_text(goal: str, templates=None) -> str:
    """The library templates a model may insert for this goal (template_format.prompt_text over the library's
    summaries, or ``templates`` when given); "" for other goals, an empty library or none open."""
    if not set(GOALS[goal][2]) & TEMPLATE_GOALS:
        return ""
    if templates is None:
        from project import Editor
        store = getattr(Editor, "template_store", None)
        if store is None:
            return ""
        try:
            templates = store.list()
        except (OSError, ValueError):
            return ""
    from template_format import prompt_text
    return prompt_text(templates)


def has_recitation(project) -> bool:
    """Whether the open sequence holds Quran recitation or Arabic quotations: a protected source range (marked by
    the owner or by Quran detection), Arabic quotations in a transcript (rules_engine.quotations) or a verse on the
    "Quran Verses" track (chapters.recitations_of) - for the media of the clips on the timeline."""
    if project is None:
        return False
    from rules_engine import quotations
    seen = set()
    for clip in getattr(project, "clips", ()):
        if getattr(clip, "is_group", False) or clip.source_id in seen:
            continue
        seen.add(clip.source_id)
        try:
            source = project.source(clip.source_id)
        except (KeyError, ValueError):
            continue
        if getattr(source, "protected_ranges", None) or quotations(source):
            return True
    try:
        from chapters import recitations_of
        return bool(recitations_of(project))
    except (ImportError, ValueError, KeyError, AttributeError):
        return False


def has_words(project) -> bool:
    """Whether a clip on the timeline has transcript words or cues (somebody speaks and Cutroom read it)."""
    for clip in getattr(project, "clips", ()):
        try:
            source = project.source(clip.source_id)
        except (KeyError, ValueError):
            continue
        if getattr(source, "transcript_words", None) or getattr(source, "transcript", None):
            return True
    return False


def goal_task(goal: str, project=None, *, recitation: bool | None = None) -> str:
    """The goal's task for the model: GOALS' text, with its recitation words only when the video has recitation
    (``recitation``, or has_recitation(project)); otherwise the short neutral text (GOAL_RECITATION). A picture goal
    (PICTURE_TASK) on a video with no words gets its line for a video without talk."""
    task = GOALS[goal][1]
    if recitation is None:
        recitation = has_recitation(project)
    if not recitation and goal in GOAL_RECITATION:
        words, neutral = GOAL_RECITATION[goal]
        task = task.replace(words, neutral)
    if goal in PICTURE_TASK and project is not None and not has_words(project):
        task += " " + PICTURE_TASK[goal].format(title=json.dumps(picture_title(project)))
    return task


def picture_title(project, text: str = "<a short title>") -> dict:
    """A text graphic for an opening title inside the frame's safe margins (rules_engine's 5 %): centred, 80 % of
    the width, in the upper part (a Short's button areas start lower: the right edge below 30 % of the height, the
    bottom fifth) - the example PICTURE_TASK gives, sized for this video's frame."""
    width, height = int(getattr(project, "width", 0) or 1920), int(getattr(project, "height", 0) or 1080)
    box_height = max(40, round(height * 0.12))
    return {"kind": "text", "text": text, "x": round(width * 0.1), "y": round(height * 0.12),
            "width": round(width * 0.8), "height": box_height, "font_size": max(16, round(box_height * 0.5)),
            "bold": True, "alignment": "center"}


def recitation_text(text: str, recitation: bool) -> str:
    """``text`` (a skill's text, the rules, the owner's extra lines) for a video with or without recitation. With
    it: only the skills' markers go. Without it: the skills' marked recitation parts, the rule lines ("- [id] ...")
    and the example plans that speak of recitation or verses are left out - the rules stay on and are checked."""
    if not text:
        return text
    if recitation:
        return "\n".join(line for line in text.split("\n")
                         if line.strip() not in (RECITATION_START, RECITATION_END))
    text = _RECITATION_BLOCK.sub("", text)
    out, example = [], None

    def close_example():
        if example and not any(RECITATION_WORDS.search(item) for item in example):
            out.extend(example)
    for line in text.split("\n"):
        if example is not None and line.startswith("  "):
            example.append(line)
            continue
        close_example()
        example = None
        if line.startswith("Approved example plan ("):
            example = [line]
        elif not (line.startswith("- [") and RECITATION_WORDS.search(line)):
            out.append(line)
    close_example()
    return "\n".join(out)


BEAT_LINE = ("Beats: give each step the beat of the story it serves - hook, context, payoff or call_to_action - or "
             "\"none\".")


def build_prompt(project, goal: str, specs, *, extra: str = "", max_transcript: int = 24000,
                 templates=None, skills_text: str = "", packed: bool = True, speech_maps=None,
                 compact: bool = False, window=None) -> tuple[str, list]:
    """(prompt, notes) for the model. ``templates`` (library summaries) replaces the open library in tests.
    ``skills_text`` is the Skills section (skills.for_plan(...).text: the names and descriptions of the enabled
    skills for the goal, then the full text of the one or two loaded); it goes after the commands and templates and
    before the owner's rules and memories (``extra``), which win where they disagree. The transcript is packed
    with its measured delivery tags (packed_transcript; ``speech_maps`` as its ``maps``); ``packed=False`` gives
    the transcript as it was before plan v2 B5 (timeline_transcript), for comparisons. The recitation words of the
    goal, the skills and the rules go in only when the video has recitation (has_recitation, recitation_text).
    ``compact`` (a model on this PC, compact_for): the short command lines."""
    title = GOALS[goal][0]
    recitation = has_recitation(project)
    task = goal_task(goal, project, recitation=recitation)
    skills_text, extra = recitation_text(skills_text, recitation), recitation_text(extra, recitation)
    if packed:
        transcript, shortened = packed_transcript(project, max_chars=max_transcript, maps=speech_maps, window=window)
        heading = TRANSCRIPT_HEADING
    else:
        transcript, shortened = timeline_transcript(project, max_chars=max_transcript)
        heading = "Transcript (timeline time):"
    notes = []
    if shortened:
        notes.append("The transcript was longer than this model can read at once: the plan covers its beginning.")
    if window is not None:
        heading = (f"{heading}\nThis is one part of a long talk ({short_seconds(window[0])} s to "
                   f"{short_seconds(window[1])} s): plan only for this part.")
    # What does not change between plans of a goal comes first - the commands, the template library, the skills,
    # the rules and memories - and this project last: a local model's server keeps the start of the last request in
    # its cache, so the next plan (or a correction round) reads only the project part again.
    parts = [COMPACT_HEADING if compact else "Commands you may use:", command_list(specs, compact=compact)]
    library = template_text(goal, templates)
    if library:
        parts += ["", library]
    if skills_text.strip():
        parts += ["", skills_text.strip()]
    if extra:
        parts += ["", extra]
    parts += ["", f"Goal: {title}. {task}"] + ([BEAT_LINE] if goal in BEAT_GOALS else []) + [
        "", project_brief(project), "", heading if transcript else "There is no transcript for these clips.",
        transcript]
    return "\n".join(parts), notes


def progress_text(stage: str, done: int, total: int, elapsed_ms: int, what: str = "the plan",
                  cached: int = 0) -> tuple[str, float | None]:
    """(words, fraction or None) for a model's progress report: "reading" the request (done of total tokens, with
    the time left at the speed so far; ``cached`` tokens came from the server's cache in no time and do not count
    for the speed) or "writing" ``what`` (pieces so far)."""
    if stage == "reading" and total > 0:
        fraction = min(1.0, done / total)
        left = ""
        read = done - min(cached, done)
        if read > 0 and done < total and elapsed_ms > 0:
            seconds = (total - done) * (elapsed_ms / 1000) / read
            left = f", about {_duration_words(seconds)} left"
        return f"The model is reading the request: {done:,} of {total:,} pieces{left}.", fraction
    if stage == "writing":
        return f"The model is writing {what}: {done:,} pieces so far.", None
    return "The model is working...", None


def _duration_words(seconds: float) -> str:
    seconds = max(1, round(seconds))
    if seconds < 60:
        return f"{seconds} s"
    minutes, rest = divmod(seconds, 60)
    return f"{minutes} min {rest:02d} s" if minutes < 10 else f"{minutes} min"


def ask(provider, system: str, request: str, schema: dict, *, progress=None, cancel_event=None,
        what: str = "the plan", images=None) -> dict:
    """The model's answer. A provider that reports its progress (Cutroom's local model) tells ``progress(words,
    fraction)`` how far it is and stops at once when ``cancel_event`` is set; other providers answer as before.
    ``images``: frames the model looks at (only for a provider that can see; the request goes without them when
    there are none)."""
    pictures = {"images": list(images)} if images else {}
    if not getattr(provider, "reports_progress", False):
        return provider.complete_json(system, request, schema, **pictures)

    def report(stage, done, total, elapsed_ms, cached=0):
        if progress is not None:
            progress(*progress_text(stage, done, total, elapsed_ms, what, cached))
    return provider.complete_json(system, request, schema, progress=report, cancel_event=cancel_event, **pictures)


# ----------------------------------------------------------------------------- validation and dry run
def _resolve(value, placeholders: dict):
    if isinstance(value, str) and value.startswith("@") and value[1:] in placeholders:
        return deepcopy(placeholders[value[1:]])
    if isinstance(value, list):
        return [_resolve(item, placeholders) for item in value]
    if isinstance(value, dict):
        return {key: _resolve(item, placeholders) for key, item in value.items()}
    return value


_NUMBER = re.compile(r"-?\d+(\.\d+)?")


def _numbers_from_text(command: str, args: dict) -> dict:
    """A number a model wrote as text ("1" for a direction of -1 / 1, "500" for milliseconds) becomes the number
    where the command's parameter is a number or its choices are numbers - the planner's own leniency (measured: a
    local model's step was refused for "direction": "1"); the command layer itself stays strict for every caller."""
    try:
        spec = command_layer.get(command)
    except command_layer.CommandError:
        return args
    fixed = dict(args)
    for param in spec.params:
        value = fixed.get(param.name)
        if not isinstance(value, str) or not _NUMBER.fullmatch(value.strip()):
            continue
        numeric_choices = bool(param.choices) and all(
            isinstance(choice, (int, float)) and not isinstance(choice, bool) for choice in param.choices)
        if param.kind in ("int", "float") or numeric_choices:
            number = float(value)
            fixed[param.name] = int(number) if number.is_integer() and param.kind != "float" else number
    return fixed


def steps_from_answer(answer: dict, allowed: set, known: set | None = None) -> tuple[str, list[Step]]:
    if not isinstance(answer, dict) or not isinstance(answer.get("steps", []), list):
        raise ProviderError("The model's answer is not a plan.", retryable=True)
    steps = []
    for item in answer.get("steps", [])[:MAX_STEPS]:
        if not isinstance(item, dict):
            continue
        command = str(item.get("cmd", ""))
        args = item.get("args")
        error = ""
        if args is None:
            try:
                # The JSON object at the start; small models sometimes add stray characters after it.
                args, _end = json.JSONDecoder().raw_decode(str(item.get("args_json") or "{}").strip())
            except ValueError as problem:
                args, error = {}, f"its arguments are not JSON ({problem})"
        if not isinstance(args, dict):
            args, error = {}, "its arguments are not an object"
        if command not in allowed and not error:
            error = f"'{command}' is not one of the commands for this goal"
        elif not error:
            args = _numbers_from_text(command, args)
        try:
            confidence = min(1.0, max(0.0, float(item.get("confidence", 0.5))))
        except (TypeError, ValueError):
            confidence = 0.5
        steps.append(Step(command, args, str(item.get("reason", ""))[:400], confidence, error,
                          new_tool=known is not None and command not in known, beat=beat_of(item.get("beat"))))
    return str(answer.get("summary", ""))[:1000], steps


def answer_json(summary: str, steps, *, ascii_args: bool = False) -> str:
    """A plan as the model wrote it (for "Your previous plan" in a correction round): its beats included."""
    items = []
    for step in steps:
        item = {"cmd": step.cmd, "args_json": json.dumps(step.args, ensure_ascii=ascii_args), "reason": step.reason,
                "confidence": step.confidence if getattr(step, "model_confidence", None) is None
                else step.model_confidence}
        if getattr(step, "beat", ""):
            item["beat"] = step.beat
        items.append(item)
    return json.dumps({"summary": summary, "steps": items}, ensure_ascii=False)


MUSIC_REFUSAL = ("puts ordinary music into an Islamic video: use a nasheed from the owner's nasheed library, or no "
                 "music")


def ordinary_music_ids(project, goal: str = "") -> set:
    """The Media Bin ids of ordinary music an AI plan must not place: only in an Islamic video (nasheeds.is_islamic)
    and only when the nasheed library is known (Editor.nasheed_library, given by the window) - without it a nasheed
    cannot be told from other music, so nothing is refused."""
    from project import Editor
    library = getattr(Editor, "nasheed_library", None)
    if library is None:
        return set()
    import nasheeds
    if not nasheeds.is_islamic(project, goal):
        return set()
    return set(nasheeds.ordinary_music(project, library))


UNCHANGED = "changed nothing: check the argument names and values"
# A step that has nothing to work on says so, so the review does not ask for it again (proof run 7, 4 Dec 2026: a
# video with no cut got audio.cut_fades, was told "check the argument names" and asked for it again).
NOTHING_THERE = {"audio.cut_fades": "changed nothing: there is no audio cut without a fade here (nothing to do; do "
                                    "not ask for it again)"}


def unchanged(cmd: str) -> str:
    """The error of a step that left the project as it was."""
    return NOTHING_THERE.get(cmd, UNCHANGED)


def _new_clips_of(before, after, source_ids: set) -> bool:
    """Whether ``after`` has a clip of one of ``source_ids`` that ``before`` did not have."""
    if not source_ids:
        return False
    had = {clip.id for clip in before.clips}
    return any(clip.source_id in source_ids and clip.id not in had for clip in after.clips)


def dry_run(project, steps: list[Step], placeholders: dict | None = None, *, scratch=None,
            derived: bool = False) -> list[Step]:
    """Validate each step (arguments, then running it on a copy after the steps before it); failing steps get an
    error and are skipped, so one round reports every problem. A step that runs but changes nothing is an error
    too: the usual cause is a misspelt key inside a dict argument, which validation cannot see. ``scratch`` is an
    Editor to run on instead of a fresh copy of ``project`` (a test fixture's own, with its template library and
    skills); the caller gives it up. ``derived``: the plan of a goal that makes a new sequence (DERIVED_GOALS), run
    here as apply_plan will run it there (Editor.derived_build)."""
    from command_args import coerce
    from project import Editor
    command_catalog.install_commands()
    editor = scratch if scratch is not None else Editor(project)  # The constructor makes the private copy.
    editor._command_depth = 1  # A scratch copy: nothing is recorded.
    editor.derived_build = derived
    banned = ordinary_music_ids(project)  # The goal is not known here: the project's own setting decides.
    for step in steps:
        if step.error:
            continue
        try:
            spec = command_layer.get(step.cmd)
            args = coerce(spec, command_layer.validate(spec, _resolve(step.args, placeholders or {})))
            before = editor.project
            getattr(editor, spec.method)(**args)
            if editor.project is before and not getattr(step, "own_fix", False):
                # Not for Cutroom's own fix steps (agent_runtime.own_fix): a fade step that finds every cut faded
                # already (the cut it was made for was unticked) is a quiet no-op, not a mistake.
                step.error = unchanged(step.cmd)
            elif _new_clips_of(before, editor.project, banned):
                step.error = MUSIC_REFUSAL  # Taken back on the copy, so the steps after it see the timeline without it.
                editor.project = before
        except Exception as error:  # noqa: BLE001 - reported per step
            step.error = f"{type(error).__name__}: {error}" if not isinstance(error, ValueError) else str(error)
    return steps


def make_plan(provider, project, goal: str, *, placeholders: dict | None = None, known: set | None = None,
              extra: str = "", max_transcript: int = 24000, progress=None, cancel_event=None,
              skills_text: str = "", learning=None, speech_maps=None, recipe: bool = False,
              frames_allowed: bool = False, languages=None, vision_store=None) -> Plan:
    """Ask the model, validate and dry-run, and send the errors back (at most MAX_ROUNDS times). A derived goal is
    planned on plan_base: the new sequence as it will be before the plan's steps. Each answer's cut times move to
    the measured sound and the frame grid (cut_edges.snap_steps) before they are checked. ``learning``
    (ai_learning.Learning): the owner's past choices go into the prompt as examples and, after 50 decisions, the
    shown confidence is calibrated. ``speech_maps``: source -> speech map (the cached maps when None). ``recipe``
    (Polish on a video with little or no talk, polish_recipe): the model writes only the words and chooses the
    layouts, Cutroom builds the motion graphics (agent_runtime.recipe_run; ``frames_allowed``, ``languages`` and
    ``vision_store`` as its Context's)."""
    if goal not in GOALS:
        raise ProviderError(f"Unknown Auto Edit goal '{goal}'.")
    if recipe and goal == "polish":
        import agent_runtime
        ctx = agent_runtime.Context(placeholders=dict(placeholders or {}), known=known, extra=extra,
                                    vision_store=vision_store, recipe=True, frames_allowed=frames_allowed,
                                    languages=list(languages or []))
        return agent_runtime.recipe_run(provider, project, ctx, progress=progress, cancel_event=cancel_event)[0]
    import cut_edges
    project = plan_base(project, goal)
    specs = commands_for(goal, project)  # Only those this video can use (no words, no word commands...).
    allowed = {spec.id for spec in specs}
    facts = project_facts(project)
    schema = plan_schema(allowed, short_text=short_answers(provider), beats=goal in BEAT_GOALS)
    maps = speech_maps if speech_maps is not None else cut_edges.map_lookup(cancel_event)
    if learning is not None:
        extra = "\n\n".join(part for part in (extra, learning.examples_text(goal, allowed)) if part)
    prompt, notes = build_prompt(project, goal, specs, extra=extra, max_transcript=max_transcript,
                                 skills_text=skills_text, speech_maps=maps, compact=compact_for(provider))
    aliases = Aliases(project)
    prompt = aliases.text(prompt)
    rounds, request = 0, prompt
    while True:
        if progress:
            progress("Asking the model for a plan..." if rounds == 0 else f"Correcting the plan (round {rounds})...")
        answer = ask(provider, SYSTEM, request, schema, progress=progress, cancel_event=cancel_event,
                     what="the plan" if rounds == 0 else f"the corrected plan (round {rounds})")
        summary, steps = steps_from_answer(answer, allowed, known)
        aliases.restore_steps(steps)
        cut_edges.snap_steps(project, steps, maps=maps, placeholders=placeholders, derived=goal in DERIVED_GOALS)
        dry_run(project, steps, placeholders, derived=goal in DERIVED_GOALS)
        failed = [(index, step) for index, step in enumerate(steps) if step.error]
        if not failed or rounds >= MAX_ROUNDS:
            break
        unfixable = unfixable_note(steps, facts)  # Every failure needs what the video lacks: no round can fix it.
        if unfixable:
            notes.append(unfixable)
            break
        rounds += 1
        report = "\n".join(f"- step {index + 1} ({step.cmd}): {step.error}" for index, step in failed)
        previous = answer_json(summary, steps, ascii_args=True)
        request = (f"{prompt}\n\nYour previous plan:\n{aliases.text(previous)}\n\nThese steps failed when Cutroom "
                   f"checked them on a copy of the project:\n{aliases.text(report)}\nReturn the whole corrected plan.")
    plan = Plan(goal, summary, steps, getattr(provider, "id", ""), getattr(provider, "model", ""), rounds, notes)
    failed = sum(1 for step in steps if step.error)
    if failed:
        plan.notes.append(f"{failed} step(s) could not be checked and will not be applied.")
    calibrated_note(plan, learning)
    return plan


def calibrated_note(plan: Plan, learning) -> list:
    """Calibrate the plan's confidence with the owner's decisions (ai_learning.Learning.calibrate; nothing below
    50 decisions) and say so in the plan's notes. Returns the changes [(step index, before, after)]."""
    if learning is None:
        return []
    try:
        table = learning.calibration()
        changed = learning.calibrate(plan.steps, table) if table is not None else []
    except (OSError, ValueError):
        return []
    if changed:
        plan.notes.append(f"How sure Auto Edit is comes from your {table.decisions} past decisions: "
                          f"{len(changed)} proposal(s) changed.")
    return changed


# ----------------------------------------------------------------------------- without a model
HANDLE_MS = 150  # Speech keeps this much room before and after every cut (a starter rule of the addendum).


def pauses(speech: list[tuple[int, int]], start_ms: int, end_ms: int, *, minimum_ms: int = 700,
           handle_ms: int = HANDLE_MS) -> list[tuple[int, int]]:
    """The pauses between speech spans inside [start_ms, end_ms) (source time), each shortened by ``handle_ms`` at
    both ends, at least ``minimum_ms`` long before shortening (Vidu's rules can set both)."""
    result, cursor = [], start_ms
    for speech_start, speech_end in sorted(speech) + [(end_ms, end_ms)]:
        speech_start, speech_end = max(start_ms, speech_start), min(end_ms, speech_end)
        if speech_start - cursor >= minimum_ms:
            result.append((cursor + handle_ms, speech_start - handle_ms))
        cursor = max(cursor, speech_end)
    return result


def rules_plan(project, clip_id: str | dict, ranges_ms: list[tuple[int, int]] | None = None,
               goal: str = "clean_talk") -> Plan:
    """The rules-based planner's cuts as one timeline step: source ranges to remove from a clip (``clip_id`` and
    ``ranges_ms``) or from several ({clip id: source ranges}), mapped from source time to timeline time."""
    ranges_by_clip = clip_id if isinstance(clip_id, dict) else {clip_id: ranges_ms or []}
    timeline = []
    for one_clip, ranges in ranges_by_clip.items():
        clip = project.clip(one_clip)
        rate = getattr(clip, "speed", 1.0) or 1.0
        for start, end in sorted(ranges):
            a = clip.start_ms + round((max(start, clip.in_ms) - clip.in_ms) / rate)
            b = clip.start_ms + round((min(end, clip.in_ms + clip.duration_ms * rate) - clip.in_ms) / rate)
            if b - a >= 40:
                timeline.append([a, b])
    timeline.sort()
    steps = [Step("timeline.extract_many", {"ranges": timeline}, f"{len(timeline)} pauses found by the rules "
                  "(no model)", 0.8)] if timeline else []
    plan = Plan(goal, f"Remove {len(timeline)} pauses (rules, no model).", steps, "rules", "")
    dry_run(project, plan.steps, derived=goal in DERIVED_GOALS)
    return plan


# ----------------------------------------------------------------------------- applying
def _fill_vertical(project) -> None:
    """The Daily Short's frame, in one change: the sequence becomes SHORT_FRAME and every picture clip on an unlocked
    video track fills it, centred - what Editing Tools > Reframe for Vertical / Shorts gives a clip with no subject
    to follow (tracking.fill_scale in the clip's Transform, written as Editor.reframe_clip writes it). Following a
    face stays that tool's work, and a sequence that already has this frame keeps the framing the owner gave it.
    One change for all clips, because a change per clip copies the whole project every time: 11 s for the 300
    clips of an hour-long talk (measured 12 November 2026)."""
    if (project.width, project.height) == SHORT_FRAME:
        return
    from effects import EFFECT_SPECS, new_effect
    from project import Editor
    import tracking
    project.width, project.height = SHORT_FRAME
    low, high = EFFECT_SPECS["transform"]["ranges"]["scale"]
    for clip in project.clips:
        source = project.source(clip.source_id)
        if (clip.is_group or project.track(clip.track_id).kind != "Video" or not source.has_video
                or source.media_type == "Graphic"):
            continue
        try:
            Editor._unlocked(project, clip.track_id, clip)
        except ValueError:
            continue  # A locked track (or a locked parent group's) keeps its clips as they are.
        transform = next((effect for effect in clip.effects if effect.kind == "transform"), None)
        if transform is None:
            transform = new_effect("transform")
            clip.effects.insert(0, transform)
        transform.enabled = True
        transform.params.update(anchor_x=0.5, anchor_y=0.5, x=0.0, y=0.0,
                                scale=max(low, min(high, round(tracking.fill_scale(project, source), 4))))
        for name in ("scale", "x", "y"):
            transform.keyframes.pop(name, None)


def _prepare_derived(editor, goal: str) -> None:
    """What a derived goal's sequence gets before the plan's steps run in it."""
    if goal == "daily_short":
        editor._change(_fill_vertical)


def plan_base(project, goal: str):
    """The project a goal's plan is made for and checked on: the open project, or - for a derived goal - a copy
    whose open sequence already is what apply_plan gives the new sequence before the plan's steps (the Daily Short:
    the vertical frame, the pictures filling it). The model is then told the frame its captions and titles will
    sit in, the checks look at that frame, and what was checked is what gets applied.

    Unmarked Quran recitation is found and protected on this copy first (recitation_guard; architecture audit,
    17 Nov 2026): the plan is made and checked with it protected, and apply_plan marks the same ranges on the
    project first, inside the plan's undo step."""
    import recitation_guard
    guard = recitation_guard.protect_steps(project, goal)
    if goal not in DERIVED_GOALS and not guard:
        return project
    from project import Editor
    scratch = Editor(project)  # The constructor makes the private copy.
    scratch._command_depth = 1  # A scratch copy: nothing is recorded.
    for step in guard:
        scratch.set_source_protected_ranges(step.args["source_id"], step.args["ranges"])
    if goal in DERIVED_GOALS:
        _prepare_derived(scratch, goal)
    return scratch.project


def _protected_refusal(cut, blamed: dict, derived: bool) -> str:
    """Why apply_plan refused, in the owner's words: which proposal, which protected part."""
    source, start, end = cut
    number, step = blamed.get((source.id, start, end), (0, None))
    who = f"Proposal {number} ({step.cmd})" if step is not None else "This plan"
    part = f"a protected part of {source.name} ({start / 1000:g} to {end / 1000:g} s in the media)"
    if derived:
        return (f"{who} would leave only a piece of {part} in the new sequence. A protected part is shown whole or "
                "not at all, so nothing was changed.")
    return f"{who} would cut {part}. Protected parts are never cut, so nothing was changed."


def apply_plan(editor, plan: Plan, accepted: list[int], *, placeholders: dict | None = None,
               sequence_name: str = "") -> str:
    """Run the accepted steps (indexes into plan.steps) as one undo step and return the name of the sequence they
    were applied in: the open sequence or, for a derived goal (DERIVED_GOALS), a NEW sequence - a copy of the open
    one (called ``sequence_name``, or the open one's name with the goal) set up for the goal (_prepare_derived)
    before the steps run in it, while the open sequence stays exactly as it was.

    Protected source ranges come before everything else (the owner's decisions X1, X3, R07 and R17), whichever
    path made the plan and whichever command does the cutting: in the open sequence every protected range that
    was fully on the timeline is still fully on it after the plan; a new sequence shows such a range whole or not
    at all. A plan that breaks this, a step that fails or a derived plan that touches the sequence it started from
    undoes everything, and the undone part is dropped (not left on Redo); the ValueError says why and that nothing
    was changed. Refused inside an open undo group: the plan's changes would join that group and could not be
    undone on their own."""
    from command_args import coerce
    from project_validator import protected_cuts
    chosen = [plan.steps[index] for index in accepted if 0 <= index < len(plan.steps)]
    if not chosen:
        raise ValueError("Tick at least one proposal to apply.")
    if any(step.error for step in chosen):
        raise ValueError("A ticked proposal failed its check; untick it first.")
    if getattr(editor, "_command_group", ""):
        raise ValueError("Auto Edit cannot apply inside another undo group.")
    title = GOALS.get(plan.goal, (plan.goal,))[0]
    derived = plan.goal in DERIVED_GOALS
    before = editor.project  # Every change works on a copy, so this object stays the project before the plan.
    revision = editor.revision  # Not the undo depth: a full history (HISTORY_LIMIT) keeps the same depth.
    blamed: dict = {}  # {(source id, start, end) of a protected range: the first (number, step) that broke it}
    made: list = []    # A derived goal: [the new sequence's name, the open sequence's record as it was kept]
    guarded = [before]  # The project with the found recitation protected: what every protected check compares to

    def run() -> str:
        """The plan's work inside its undo group; returns why it failed ("" when every step ran)."""
        import recitation_guard
        try:  # The recitation plan_base protected for the plan: marked first, in this same undo step.
            for step in recitation_guard.protect_steps(editor.project, plan.goal):
                editor.set_source_protected_ranges(step.args["source_id"], step.args["ranges"])
        except Exception as error:  # noqa: BLE001 - reported; everything is rolled back below
            return f"The Quran recitation could not be protected, so nothing was changed: {error}"
        guarded[0] = editor.project
        if derived:
            try:
                # Sequence names hold at most 80 characters: a long name is shortened before the goal is added.
                made.append(editor.duplicate_sequence(sequence_name or f"{before.sequence_name[:50]} - {title}"))
                made.append(editor.project.other_sequences[before.sequence_name])
                _prepare_derived(editor, plan.goal)
            except Exception as error:  # noqa: BLE001 - reported; everything is rolled back below
                return f"The new sequence could not be made, so nothing was changed: {error}"
        for number, step in enumerate(chosen, start=1):
            try:
                spec = command_layer.get(step.cmd)
                args = coerce(spec, command_layer.validate(spec, _resolve(step.args, placeholders or {})))
                getattr(editor, spec.method)(**args)
            except Exception as error:  # noqa: BLE001 - reported with its proposal; everything is rolled back
                if getattr(step, "own_fix", False):
                    # A step Cutroom added by itself (the chapters, a fix of its own) never sinks the edit: a
                    # command that fails changes nothing, so it is left out with a note (proof run 4, 2 Dec 2026:
                    # chapters.make was refused at the apply and the whole edit of IMG_7230 was thrown away).
                    step.error = str(error)[:300]
                    plan.notes.append(f"Left out: {step.cmd} (one of Cutroom's own steps) - {str(error)[:200]}")
                    continue
                return f"Proposal {number} ({step.cmd}) could not be applied, so nothing was changed: {error}"
            # Asked after every step only to name the proposal; the plan is judged as a whole, after its last step.
            for source, start, end in protected_cuts(guarded[0], editor.project, derived=derived):
                blamed.setdefault((source.id, start, end), (number, step))
        return ""

    editor.derived_build = derived  # For this one group only (see Editor.derived_build).
    try:
        with command_layer.group(editor, f"Auto Edit: {title}"), command_layer.source(editor, "auto_edit"):
            failure = run()
    finally:
        editor.derived_build = False
    if not failure and _new_clips_of(before, editor.project, ordinary_music_ids(before, plan.goal)):
        failure = (f"The plan {MUSIC_REFUSAL}, so nothing was changed (owner's rule: no ordinary music in Islamic "
                   "videos).")
    if not failure:
        project = editor.project
        cuts = protected_cuts(guarded[0], project, derived=derived)
        if cuts:
            failure = _protected_refusal(cuts[0], blamed, derived)
        elif derived and (project.sequence_name != made[0]
                          or project.other_sequences.get(before.sequence_name) != made[1]):
            failure = (f"A proposal left the new sequence or changed '{before.sequence_name}' itself. A {title} is "
                       "made in a new sequence and leaves the original as it is, so nothing was changed.")
    if failure:
        if editor.revision != revision:
            # The group is one step, the newest: undone and dropped, so Redo cannot bring the partial plan back.
            editor.discard_last_step()
        raise ValueError(failure)
    return editor.project.sequence_name


def spans(plan: Plan, accepted: list[int], project) -> list[tuple[int, int, float, str]]:
    """Where the applied steps act on the timeline, as planned - (start ms, end ms, confidence, text) - for the
    confidence strip: their time arguments, or the range of the clip they name. A range the plan removes
    (timeline.extract / extract_many) is gone from the finished timeline, so its mark is the join where the cut
    closed up: the range's start minus everything removed before it."""
    import command_layer as layer
    clips = {clip.id: clip for clip in project.clips}
    result = []
    for index in accepted:
        if not 0 <= index < len(plan.steps):
            continue
        step = plan.steps[index]
        spec = layer.REGISTRY.get(step.cmd)
        beat = f"{BEAT_TITLES[step.beat]}: " if getattr(step, "beat", "") in BEAT_TITLES else ""
        text = f"{beat}{spec.title if spec else step.cmd} - {step.reason}"[:160]
        args = step.args if isinstance(step.args, dict) else {}
        ranges = [(item[0], item[1]) for item in args.get("ranges") or []
                  if isinstance(item, (list, tuple)) and len(item) == 2 and all(isinstance(v, int) for v in item)]
        found = []
        if step.cmd == "timeline.extract_many":
            removed = 0
            for start, end in sorted(ranges):
                found.append((max(0, start - removed - 250), start - removed + 250))
                removed += end - start
        elif step.cmd == "timeline.extract" and isinstance(args.get("start_ms"), int):
            found.append((max(0, args["start_ms"] - 250), args["start_ms"] + 250))
        elif isinstance(args.get("start_ms"), int) and isinstance(args.get("end_ms"), int):
            found.append((args["start_ms"], args["end_ms"]))
        else:
            found += ranges
        for key in ("position_ms", "at_ms", "start_ms"):
            if not found and isinstance(args.get(key), int):
                found.append((max(0, args[key] - 250), args[key] + 250))
        if not found and isinstance(args.get("clip_id"), str) and args["clip_id"] in clips:
            clip = clips[args["clip_id"]]
            found.append((clip.start_ms, clip.end_ms))
        result += [(start, max(end, start + 1), step.confidence, text) for start, end in found]
    return result


# ----------------------------------------------------------------------------- new tools (trial mode)
class ToolMemory:
    """<data>/ai/tools.json: the commands Auto Edit has seen (and when), so new tools are named and proposed in
    trial mode (never pre-ticked) until the owner has applied them once."""

    def __init__(self, data_dir):
        self.path = Path(data_dir) / "ai" / "tools.json"

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")

    def known(self) -> set:
        """The trusted commands. The very first look trusts every command registered now (a fresh installation
        must not treat all its own tools as new)."""
        if not self._read():
            self.new_tools()
        return set(self._read().get("trusted", []))

    def new_tools(self) -> list:
        """Commands registered since the last look ("What's new"), recorded as seen; the first run trusts all."""
        command_catalog.install_commands()
        data = self._read()
        current = sorted(command_layer.REGISTRY)
        if not data:
            self._write({"seen": current, "trusted": current})
            return []
        new = [command_layer.REGISTRY[cid] for cid in current if cid not in set(data.get("seen", []))]
        if new:
            data["seen"] = sorted(set(data.get("seen", [])) | {spec.id for spec in new})
            self._write(data)
        return new

    def trust(self, command_ids) -> None:
        """Applied by the owner from a review: no longer a trial."""
        data = self._read()
        data["trusted"] = sorted(set(data.get("trusted", [])) | set(command_ids))
        self._write(data)


__all__ = ["BEATS", "BEAT_GOALS", "DERIVED_GOALS", "GOALS", "HANDLE_MS", "MAX_ROUNDS", "spans", "Plan", "Step",
           "ToolMemory", "answer_json", "apply_plan", "beat_of", "build_prompt", "calibrated_note", "commands_for",
           "dry_run", "group_of", "make_plan", "packed_transcript", "pauses", "plan_base", "plan_schema",
           "project_brief", "rules_plan", "short_seconds", "steps_from_answer", "timeline_transcript",
           "transcript_windows"]
