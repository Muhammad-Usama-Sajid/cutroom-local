"""Save this edit as a skill (Phase E wave 2 batch N; the deep research of 13 November, combined report rank 19,
report 01 R3: Descript's Skills - the owner's repeated edits become a reusable instruction the AI follows).

From a chosen range of the open project's command journal (command_journal.py: every command since the project
was opened or last saved) - or entries of the command log (command_log.py), which have the same fields - Cutroom
writes a DRAFT skill (skills.py format):

- the steps as plain-language instructions with the commands and their typical values, generalised: a clip id
  becomes "the talk clip" or "the music", a list of cut ranges becomes "each pause over 0.7 s", a position on the
  timeline becomes "at the right moment";
- what the steps undid are left out of the steps: a command the owner only ever undid goes to "avoid", the commands
  kept go to "prefer" (most used first);
- the goals: the Auto Edit goals whose commands cover most of the steps;
- the owner's protected-recitation and Islamic rules, ALWAYS added as hard constraints that win over every step.

Nothing private goes into a draft: no file path, no clip or source id, no free text from the arguments (captions,
names, find / replace words) and no key; only numbers, the commands' own choice words and counted lengths.

Nothing is saved until the owner presses Save in the review dialog (skill_capture_dialog.py): save_draft() then
installs the draft as a normal skill in the library (on), and a skill saved again under the same name becomes its
next version (the earlier version is kept in <data>/skill_versions/<id>/<version>/). The command skill.capture
returns the draft only (owner-only: auto_plan.NOT_FOR_MODELS).

Limit: the journal starts again at every save of the project, so "since I opened this project" means since the
last open or save; the draft says so in its notes.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
import json
from pathlib import Path
import re
import shutil
import statistics
import tempfile
import time

CAPTURE_AUTHOR = "Cutroom (saved from your edit)"
MAX_STEPS = 24                  # Instruction lines in one draft at most.
MAX_PREFER = 8
PAUSE_MEDIAN_MS = 600           # Cut ranges at least this long (median) are pauses; shorter ones fillers / restarts.
HISTORY = {"history.undo", "history.redo", "history.go_to"}
# Commands that never describe a way of editing (they read, or are the owner's library and settings).
NOT_STEPS = HISTORY | {"skill.list", "skill.enable", "skill.disable", "skill.capture", "template.list",
                       "project.restore_checkpoint", "media.search_semantic", "rule.suggest"}
# Argument names that hold a position on the timeline or in the media: absolute, so never kept.
POSITION_ARGS = {"start_ms", "end_ms", "at_ms", "position_ms", "in_ms", "out_ms", "local_ms", "boundary_ms", "time_ms",
                 "old_time_ms", "new_time_ms", "new_in", "new_out", "keyframe_times", "x", "y", "box"}
# Argument names that hold a length: kept, as seconds.
LENGTH_ARGS = {"duration_ms", "fade_ms", "fade_in_ms", "fade_out_ms", "gap_ms", "hold_ms", "min_shot_ms", "step_ms",
               "delta_ms"}
_CHOICE_WORD = re.compile(r"[a-z][a-z0-9_]{0,23}")
# The owner's rules (decisions R06, R07, R15 of 12 November; the protected-recitation editor): every saved edit
# carries them, whatever the steps did, and they win over the steps.
HARD_RULES = (
    "Never cut, trim, speed up or split inside Quran recitation, a hadith, a dua or a quotation: Cutroom's "
    "protected ranges stay whole, and a step that would cut into one is left out.",
    "Keep the pause after a verse or a quotation whole; only the pause before a recitation may be shortened.",
    "No music or sound effects under recitation; in an Islamic video use nasheeds only, silent under recitation.",
    "Quran text and translations only from Cutroom's verified sources, Urdu translation shown; never translate "
    "a verse by machine.",
    "Calm graphics on Quran text and hadith: no zoom, punch-in, pop, bounce or word highlight on them.",
    "Write the honorifics in full (sallallahu alaihi wasallam, radiyallahu anhu, alaihis salam), never short forms.",
)
RULES_HEADING = "## Always (your rules; they win over every step above)"


# ----------------------------------------------------------------------------- the entries
@dataclass
class Entry:
    """One command as the capture reads it (from the command journal or the command log)."""
    time: float
    command: str
    args: dict
    group: str = ""
    group_new: bool = False
    ok: bool = True
    changed: bool = True


def _seconds(value) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except ValueError:
        return 0.0


def normalise(item) -> Entry | None:
    """An Entry from a command_journal.Entry, a journal line pair already read, or a command log record (dict with
    "command", "args", "time" as seconds or ISO text, "error", "changed", "group"). None for anything else."""
    if isinstance(item, Entry):
        return item
    if hasattr(item, "command") and hasattr(item, "args"):   # command_journal.Entry
        return Entry(float(getattr(item, "time", 0.0)), str(item.command), dict(item.args or {}),
                     str(getattr(item, "group", "") or ""), bool(getattr(item, "group_new", False)),
                     bool(getattr(item, "finished", True)) and bool(getattr(item, "ok", True)),
                     bool(getattr(item, "changed", True)))
    if isinstance(item, dict) and isinstance(item.get("command"), str):
        args = item.get("args")
        ok = item.get("ok", not item.get("error"))
        return Entry(_seconds(item.get("time", 0)), item["command"], args if isinstance(args, dict) else {},
                     str(item.get("group", "") or ""), bool(item.get("group_new", False)), bool(ok),
                     bool(item.get("changed", True)))
    return None


def journal_path(data_dir, project_id: str) -> Path:
    from command_journal import journal_name
    return Path(data_dir) / "journal" / "commands" / f"{journal_name(project_id)}.jsonl"


def journal_entries(data_dir, project_id: str) -> tuple[list[Entry], float]:
    """The open project's journal (its entries, and when it starts: the last open or save; 0 when there is none)."""
    path = journal_path(data_dir, project_id)
    if not path.is_file():
        return [], 0.0
    import command_journal
    contents = command_journal.read(path)
    start = contents.base.time if contents.base is not None else 0.0
    return [entry for entry in map(normalise, contents.entries) if entry is not None], start


def split_kept_and_undone(entries) -> tuple[list[Entry], list[Entry], list[str]]:
    """(the commands that stayed, the commands that were undone, notes). Undo steps follow the editor's: an
    outermost command is one step, the commands of one undo group are one step together; Undo moves the last step
    to the undone ones, Redo brings it back, and a new edit after an Undo makes the undone steps final."""
    done, redo, final_undone, notes = [], [], [], []
    for entry in (item for item in map(normalise, entries) if item is not None):
        if not entry.ok or not entry.changed:
            continue
        if entry.command == "history.undo":
            if done:
                redo.append(done.pop())
            continue
        if entry.command == "history.redo":
            if redo:
                done.append(redo.pop())
            continue
        if entry.command == "history.go_to":
            notes.append("A jump in History was not followed: check the steps against what you kept.")
            continue
        if redo:
            final_undone += [step for step in reversed(redo)]
            redo = []
        if done and entry.group and done[-1][0].group == entry.group and not entry.group_new:
            done[-1].append(entry)
        else:
            done.append([entry])
    undone = final_undone + list(reversed(redo))
    return ([entry for step in done for entry in step], [entry for step in undone for entry in step],
            list(dict.fromkeys(notes)))


# ----------------------------------------------------------------------------- describing a command generally
def _spec(command: str):
    import command_catalog
    import command_layer
    command_catalog.install_commands()
    return command_layer.REGISTRY.get(command)


def _s(ms) -> str:
    value = float(ms) / 1000
    return f"{value:.1f} s" if value < 10 else f"{value:.0f} s"


def _floor_s(ms) -> str:
    return f"{int(float(ms) / 100) / 10:.1f} s"


class Roles:
    """Plain names for the project's clips and tracks: "the talk clip", "the music", "video track 1"."""

    def __init__(self, project=None):
        self.project = project
        self.clips, self.tracks = {}, {}
        if project is None:
            return
        talk = [clip for clip in project.clips if self._kind(clip) == "talk"]
        longest = max(talk, key=lambda clip: clip.duration_ms).source_id if talk else ""
        for clip in project.clips:
            kind = self._kind(clip)
            self.clips[clip.id] = {"talk": "the talk clip" if clip.source_id == longest else "a video clip",
                                   "music": "the music", "sound": "the sound clip", "picture": "the picture",
                                   "text": "the title or caption", "group": "the group"}.get(kind, "a clip")
        numbers = Counter()
        for track in project.tracks:
            numbers[track.kind] += 1
            word = {"video": "video", "audio": "audio"}.get(str(track.kind).casefold(), str(track.kind).casefold())
            self.tracks[track.id] = f"{word} track {numbers[track.kind]}"

    def _kind(self, clip) -> str:
        if clip.is_group:
            return "group"
        try:
            source = self.project.source(clip.source_id)
        except (KeyError, ValueError, StopIteration):
            return ""
        media = str(source.media_type)
        if media == "Graphic":
            return "text"
        if media == "Image":
            return "picture"
        if media == "Audio" or not source.has_video:
            # Sound with no words (and no other kind chosen) is taken for music.
            return "music" if source.sound_type == "music" or (not source.sound_type and not source.transcript) \
                else "sound"
        return "talk" if source.has_audio else "video"

    def clip(self, value) -> str:
        return self.clips.get(value, "a clip") if isinstance(value, str) else "a clip"

    def track(self, value) -> str:
        return self.tracks.get(value, "a track") if isinstance(value, str) else "a track"


def _plain_value(name: str, value, spec_param=None):
    """A value kept in a draft, or None: numbers (lengths as seconds), True / False, the command's own choice
    words; never a position, an id, a path or free text."""
    if name in POSITION_ARGS:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return _s(value) if name in LENGTH_ARGS else round(float(value), 2) if isinstance(value, float) else value
    if isinstance(value, str):
        choices = tuple(getattr(spec_param, "choices", ()) or ())
        if value in choices or _CHOICE_WORD.fullmatch(value) and name in {"kind", "mode", "direction", "side",
                                                                           "shape", "interpolation", "alignment",
                                                                           "easing", "preset", "style", "order",
                                                                           "engine", "language", "position"}:
            return value
        return None
    if isinstance(value, dict):
        kept = {str(key): _plain_value(str(key), item) for key, item in list(value.items())[:12]
                if _CHOICE_WORD.fullmatch(str(key))}
        kept = {key: item for key, item in kept.items() if item is not None and not isinstance(item, (dict, list))}
        return kept or None
    return None


def _ranges(value) -> list[float]:
    """The lengths (ms) of a list of [start, end] ranges."""
    lengths = []
    for item in value if isinstance(value, list) else []:
        if isinstance(item, (list, tuple)) and len(item) >= 2 and all(isinstance(v, (int, float)) for v in item[:2]):
            lengths.append(float(item[1]) - float(item[0]))
        elif isinstance(item, dict) and isinstance(item.get("start_ms"), (int, float)) \
                and isinstance(item.get("end_ms"), (int, float)):
            lengths.append(float(item["end_ms"]) - float(item["start_ms"]))
    return [length for length in lengths if length > 0]


def describe(entries: list[Entry], roles: Roles) -> str:
    """One instruction line for one or more runs of the same command, in plain words with typical values."""
    command, count = entries[0].command, len(entries)
    times = "" if count == 1 else f" (you did this {count} times)"
    args = [entry.args for entry in entries]
    if command in ("timeline.extract_many", "timeline.speed_up_many"):
        lengths = [length for item in args for length in _ranges(item.get("ranges"))]
        if not lengths:
            return f"Cut the ranges that do not help the talk with one {command} step{times}."
        median = statistics.median(lengths)
        span = f"{len(lengths)} ranges here, {_s(min(lengths))} to {_s(max(lengths))} long, median {_s(median)}"
        if command == "timeline.speed_up_many":
            return f"Speed up the slow passages instead of cutting them ({span}) with timeline.speed_up_many{times}."
        if median >= PAUSE_MEDIAN_MS:
            return (f"Remove the pauses: cut each pause over {_floor_s(min(lengths))} with one timeline.extract_many "
                    f"step, all the ranges in time order; the gaps close ({span}){times}.")
        return (f"Cut the filler sounds and restarts (about {_s(median)} each) with one timeline.extract_many step, "
                f"all the ranges in time order ({span}){times}.")
    if command in ("timeline.extract", "timeline.lift"):
        lengths = [float(item["end_ms"]) - float(item["start_ms"]) for item in args
                   if isinstance(item.get("start_ms"), (int, float)) and isinstance(item.get("end_ms"), (int, float))]
        how = "and close the gap" if command == "timeline.extract" else "and leave the gap"
        if lengths and statistics.median(lengths) < 1000:
            return (f"Cut a filler word or a short restart (about {_s(statistics.median(lengths))}) {how} "
                    f"({command}){times}.")
        about = f"about {_s(statistics.median(lengths))}" if lengths else "a passage"
        return f"Cut a passage that does not help the talk ({about}) {how} ({command}){times}."
    if command == "clip.remove":
        ripple = any(item.get("ripple") for item in args)
        return (f"Remove {roles.clip(args[0].get('clip_id'))}{' and close the gap' if ripple else ''} "
                f"(clip.remove{', ripple: true' if ripple else ''}){times}.")
    if command == "clip.split":
        return f"Split {roles.clip(args[0].get('clip_id'))} at the right moment (clip.split){times}."
    if command == "timeline.close_gaps":
        return f"Close the gaps between the clips (timeline.close_gaps){times}."
    if command == "audio.clip":
        parts = []
        for key, words in (("gain_db", "set its level to {} dB"), ("fade_in_ms", "fade it in over {}"),
                           ("fade_out_ms", "fade it out over {}")):
            values = [item[key] for item in args if isinstance(item.get(key), (int, float))]
            if values:
                typical = statistics.median(values)
                parts.append(words.format(f"{typical:g}" if key == "gain_db" else _s(typical)))
        what = ", ".join(parts) or "set its level and fades"
        return f"For {roles.clip(args[0].get('clip_id'))}: {what} (audio.clip){times}."
    spec = _spec(command)
    params = {param.name: param for param in getattr(spec, "params", ())}
    targets = []
    for item in args:
        for name, value in item.items():
            if name.endswith("clip_id") or name in ("outgoing_id", "incoming_id"):
                targets.append(roles.clip(value))
            elif name.endswith("clip_ids") and isinstance(value, list):
                targets += [roles.clip(one) for one in value[:3]]
            elif name in ("track_id", "wide_track_id"):
                targets.append(roles.track(value))
            elif name == "track_ids" and isinstance(value, list):
                targets += [roles.track(one) for one in value[:3]]
    settings = {}
    for item in args:
        for name, value in item.items():
            kept = _plain_value(name, value, params.get(name))
            if kept is not None and not name.endswith(("_id", "_ids")):
                settings.setdefault(name, []).append(kept)
    shown = []
    for name, values in settings.items():
        typical = Counter(json.dumps(value, ensure_ascii=False, sort_keys=True) for value in values).most_common(1)
        shown.append(f"{name}: {typical[0][0].strip(chr(34))}")
    title = getattr(spec, "title", command)
    on = f" - {', '.join(dict.fromkeys(targets))}" if targets else ""
    values = f", typically {'; '.join(shown[:6])}" if shown else ""
    return f"{title}{on} ({command}{values}){times}."


# ----------------------------------------------------------------------------- the draft
@dataclass
class Draft:
    """A skill not saved yet: what the review dialog shows and edits."""
    name: str
    description: str
    goals: list
    use_when: str
    steps: list                                   # Instruction lines, in the order of the edit.
    prefer: list
    avoid: list
    rules: list = field(default_factory=lambda: list(HARD_RULES))
    notes: list = field(default_factory=list)     # What the capture could not follow (shown, not saved).
    counted: int = 0                              # Commands read in the range.
    since: float = 0.0

    @property
    def id(self) -> str:
        from skills import _slug
        slug = _slug(self.name)
        return (slug if slug.startswith("my-") else f"my-{slug}")[:64].rstrip("-.")

    def instructions(self) -> str:
        """The steps as the numbered Instructions of SKILL.md."""
        return "\n".join(f"{number}. {line}" for number, line in enumerate(self.steps, start=1))

    def skill_text(self, instructions: str | None = None) -> str:
        """SKILL.md: when to use it, the steps, Do / Don't from the prefer / avoid lists, and the owner's rules
        (always last, always whole: an edited draft cannot drop them)."""
        body = (self.instructions() if instructions is None else instructions).strip() or "1. Follow the steps of " \
            "the saved edit."
        do = [f"- Prefer {command}." for command in self.prefer] or ["- Keep the cuts clean and the meaning whole."]
        dont = [f"- Avoid {command}: you undid it in the saved edit." for command in self.avoid] or \
            ["- Don't add steps the saved edit did not need."]
        lines = [f"# {self.name}", "", "## When to use", self.use_when, "", "## Instructions", body, "", "## Do",
                 *do, "", "## Don't", *dont, "", RULES_HEADING, *[f"- {rule}" for rule in self.rules]]
        return "\n".join(lines)

    def manifest(self, version: str = "1.0") -> dict:
        from version import APP_VERSION
        return {"id": self.id, "name": self.name[:80], "description": self.description[:400],
                "goals": list(self.goals), "languages": [], "version": version,
                "cutroom_versions": f">={APP_VERSION}", "requires": [], "use_when": self.use_when[:600],
                "author": CAPTURE_AUTHOR}

    def as_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "description": self.description, "goals": list(self.goals),
                "use_when": self.use_when, "steps": list(self.steps), "prefer": list(self.prefer),
                "avoid": list(self.avoid), "rules": list(self.rules), "notes": list(self.notes),
                "commands": self.counted, "skill_md": self.skill_text()}


def _goals_for(commands, project=None) -> list[str]:
    """The Auto Edit goal whose offered commands cover most of ``commands`` (Clean a talk when none covers any); a
    vertical sequence puts Daily Short first when it covers some. The owner can tick more in the dialog."""
    import auto_plan
    used = Counter(commands)
    scores, sizes = {}, {}
    for goal in auto_plan.GOALS:
        offered = {spec.id for spec in auto_plan.commands_for(goal)}
        scores[goal] = sum(count for command, count in used.items() if command in offered)
        sizes[goal] = len(offered)
    if max(scores.values(), default=0) <= 0:
        return ["clean_talk"]
    # The goal that covers most of the steps; of two that cover as many, the narrower one (fewer commands offered).
    goals = [min(scores, key=lambda goal: (-scores[goal], sizes[goal]))]
    if project is not None and project.height > project.width and scores.get("daily_short", 0) > 0:
        goals = list(dict.fromkeys(["daily_short"] + goals))
    return goals


def skill_from_edit(entries, project=None, *, name: str = "", goals=None, since: float = 0.0) -> Draft:
    """A draft skill from the commands ``entries`` (command journal entries or command log records, in order),
    those before ``since`` (seconds) left out. ``project`` (the open project) names the clips; ``goals`` overrides
    the goals found from the commands. Raises ValueError when no kept edit is in the range."""
    import auto_plan
    from command_layer import REGISTRY
    chosen = [entry for entry in map(normalise, entries) if entry is not None and entry.time >= since]
    kept, undone, notes = split_kept_and_undone(chosen)
    kept = [entry for entry in kept if entry.command not in NOT_STEPS]
    undone = [entry for entry in undone if entry.command not in NOT_STEPS]
    if not kept:
        raise ValueError("No edit was recorded in this range: make the edit, then save it as a skill.")
    roles = Roles(project)
    runs = []
    for entry in kept:
        if runs and runs[-1][0].command == entry.command:
            runs[-1].append(entry)
        else:
            runs.append([entry])
    steps = [describe(run, roles) for run in runs]
    if len(steps) > MAX_STEPS:
        notes.append(f"The edit had {len(steps)} steps; the first {MAX_STEPS} are kept.")
        steps = steps[:MAX_STEPS]
    used = Counter(entry.command for entry in kept if entry.command in REGISTRY)
    prefer = [command for command, _count in used.most_common(MAX_PREFER)]
    avoid = list(dict.fromkeys(entry.command for entry in undone
                               if entry.command in REGISTRY and entry.command not in used))
    goals = [goal for goal in (goals or _goals_for(list(used.elements()), project)) if goal in auto_plan.GOALS] \
        or ["clean_talk"]
    titles = ", ".join(auto_plan.GOALS[goal][0] for goal in goals)
    stamp = time.strftime("%d %b %Y", time.localtime(kept[-1].time or time.time()))
    name = (name or f"My {auto_plan.GOALS[goals[0]][0].casefold()} edit").strip()[:80]
    summary = "; ".join(line.split(" (")[0].rstrip(".") for line in steps[:3])
    description = f"Your own edit of {stamp}, saved as a skill: {summary}."[:400]
    use_when = (f"Videos like the one you edited on {stamp} ({titles}): Auto Edit follows the same steps with the "
                "same typical values.")
    notes.append("The journal starts again each time you open or save the project: the steps are those since then.")
    if undone:
        notes.append(f"{len(undone)} command(s) you undid are not in the steps.")
    return Draft(name, description, goals, use_when, steps, prefer, avoid, notes=notes, counted=len(chosen),
                 since=since)


# ----------------------------------------------------------------------------- privacy
_PATH = re.compile(r"[A-Za-z]:[\\/]|\\\\|(?:^|\s)/[\w.-]+/|[\w-]+\.(?:mp4|mov|mkv|wav|mp3|m4a|png|jpe?g|cutroom)\b")
_LONG_ID = re.compile(r"\b[0-9a-f]{16,}\b")
_KEY = re.compile(r"\b(?:sk|pk|rk|gsk|xai|AIza)[-_A-Za-z0-9]{16,}")


def private_problems(text: str) -> list[str]:
    """Why ``text`` must not go into a skill: a file path, an id, or something shaped like a key ([] when none)."""
    found = []
    if _PATH.search(text):
        found.append("it names a file or a folder")
    if _LONG_ID.search(text):
        found.append("it holds an id of this project")
    if _KEY.search(text):
        found.append("it holds something shaped like a key")
    return found


# ----------------------------------------------------------------------------- saving (the owner's Save)
def _command_list(value) -> list[str]:
    if isinstance(value, str):
        value = re.split(r"[\s,;]+", value)
    return [item.strip() for item in value or [] if isinstance(item, str) and item.strip()]


def save_draft(store, draft: Draft, *, instructions: str | None = None) -> object:
    """Install ``draft`` (as the owner edited it) in ``store`` as a normal skill, switched on, and return the
    installed skills.Skill. Saved again under the same name, it becomes the next version (1.0, 2.0...) and the
    earlier one is kept in <data>/skill_versions/<id>/<version>/. A name that is already a skill not saved from an
    edit (a first-party skill, an imported one) gets its own id. Raises skills.SkillError with every problem."""
    import skills
    draft.prefer, draft.avoid = _command_list(draft.prefer), _command_list(draft.avoid)
    draft.name = (draft.name or "").strip()
    if not draft.name:
        raise skills.SkillError("Give the skill a name.")
    text = draft.skill_text(instructions)
    if instructions is not None and RULES_HEADING not in text:
        raise skills.SkillError("The rules section is missing.")  # skill_text always adds it; a guard only.
    problems = [f"The skill cannot be saved: {why}." for why in private_problems(text + draft.description)]
    if problems:
        raise skills.SkillError(problems)
    ident, number = draft.id, 1
    version, previous = "1.0", None
    while True:
        try:
            existing = store.get(ident)
        except skills.SkillError:
            break
        if existing.author == CAPTURE_AUTHOR:
            try:
                version = f"{int(str(existing.version).split('.')[0]) + 1}.0"
            except ValueError:
                version = "2.0"
            previous = existing
            break
        number += 1
        ident = f"{draft.id}-{number}"[:64]
    manifest = {**draft.manifest(version), "id": ident}
    with tempfile.TemporaryDirectory(prefix="cutroom-skill-capture-") as staging:
        folder = skills.write_skill(Path(staging) / ident, manifest, text,
                                    prefer={"prefer": draft.prefer, "avoid": draft.avoid})
        skills.read_skill(folder)
        if previous is not None:
            keep = Path(store.data_dir) / "skill_versions" / ident / previous.version
            if keep.exists():
                shutil.rmtree(keep)
            shutil.copytree(previous.folder, keep)
        return store.install(folder, enable=True, replace=previous is not None)


def versions(store, skill_id: str) -> list[str]:
    """The earlier versions kept of a skill saved from an edit (oldest first)."""
    folder = Path(store.data_dir) / "skill_versions" / skill_id
    found = [child.name for child in folder.iterdir() if child.is_dir()] if folder.is_dir() else []
    return sorted(found, key=lambda text: [int(part) if part.isdigit() else part for part in text.split(".")])


# ----------------------------------------------------------------------------- the command (Editor method)
def capture(editor, minutes: int = 0, goal: str = "", name: str = "") -> dict:
    """skill.capture: the draft skill (as plain data) from the open project's command journal - the last
    ``minutes`` minutes, or everything since the project was opened or last saved (0). Nothing is saved."""
    import auto_plan
    store = getattr(editor, "skill_store", None)
    if store is None:
        raise ValueError("The skills are not open here.")
    if not isinstance(minutes, int) or isinstance(minutes, bool) or not 0 <= minutes <= 24 * 60:
        raise ValueError("minutes must be 0 (since the project was opened or saved) up to 1440.")
    if goal and goal not in auto_plan.GOALS:
        raise ValueError(f"'{goal}' is not an Auto Edit goal ({', '.join(auto_plan.GOALS)}).")
    entries, _start = journal_entries(store.data_dir, editor.project.id)
    since = time.time() - minutes * 60 if minutes else 0.0
    draft = skill_from_edit(entries, editor.project, name=name, goals=[goal] if goal else None, since=since)
    return draft.as_dict()


def write_journal(path, project, commands, *, start: float | None = None) -> Path:
    """Write a command journal (command_journal.py's lines) for ``project`` holding ``commands`` - (command id,
    args) or (command id, args, {"group", "group_new", "ok", "changed"}) - one second apart. For the tests and the
    skill.capture example; the real journal is written by command_journal.CommandJournal."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    now = time.time() - len(commands) - 1 if start is None else start
    lines = [{"phase": "base", "project_id": project.id, "name": project.name, "revision": 0, "time": now,
              "file": None, "project": None, "format": "cutroom-command-journal", "version": 1}]
    for seq, item in enumerate(commands, start=1):
        command, args = item[0], item[1]
        extra = item[2] if len(item) > 2 else {}
        stamp = now + seq
        lines.append({"phase": "before", "seq": seq, "time": stamp, "command": command, "args": args,
                      "source": "ui", "revision": seq - 1, "group": extra.get("group", ""),
                      "group_new": extra.get("group_new", False)})
        lines.append({"phase": "after", "seq": seq, "time": stamp, "ok": extra.get("ok", True), "error": "",
                      "revision": seq, "changed": extra.get("changed", True), "ids": []})
    path.write_text("".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines), encoding="utf-8")
    return path


__all__ = ["CAPTURE_AUTHOR", "Draft", "Entry", "HARD_RULES", "RULES_HEADING", "Roles", "capture", "describe",
           "journal_entries", "journal_path", "normalise", "private_problems", "save_draft", "skill_from_edit",
           "split_kept_and_undone", "versions", "write_journal"]
