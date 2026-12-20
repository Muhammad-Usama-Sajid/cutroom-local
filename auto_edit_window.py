"""The window side of Auto Edit on commands (order of work step 9): the Auto Edit panel's "Plan with AI" requests
carried out with the window's services.

  - The chosen provider plans on a worker thread; a paid provider is used only after the owner agreed, once, to
    what leaves the PC (WHAT_LEAVES), and with the owner's own key.
  - The plan is validated and dry-run (auto_plan.make_plan), ordered least certain first (the self-check slot) and
    completed with the Brand Kit's intro, outro and watermark when the project has a kit.
  - AI edits apply directly (the owner's decisions of 12 November 2026: docs/DECISIONS.md P18, Q5, X2 - no Review
    First, no approval step): a recovery checkpoint is saved first (ai_checkpoints.py; Auto Edit > Restore AI
    Checkpoint... brings the project back to it, as one undo step), then the proposals Auto Edit is sure enough of
    (default_ticks) go into the open sequence as one undo step - or, for a goal that makes a different video (the
    Daily Short), into a NEW sequence, the original left as it was. Nothing modal follows: the status bar says what
    was done, the confidence strip shows where, and Auto Edit > What Changed and Why... lists every proposal with
    its reason beside the work. Commands applied leave trial mode.
  - Without a model (none chosen or none reachable), "Clean a talk" can still use the rules: the pauses of the
    talk clips become one cut step.
  - Part 2: Cutroom's own local model (Set Up Local AI: PC check, one-click install; its server starts when a plan
    needs it), watch folders and their review queue, learning from corrections (applied plans, the owner's changes
    afterwards; accepted preferences go into later plans), recipes run on a batch of files, and the confidence strip
    on the timeline of the sequence Auto Edit changed or made.
  - Step 10 (Phase A): with Vidu (window.vidu) every plan runs through the agent runtime (agent_runtime.run: plan,
    act on a copy, observe, fix, stop, with the owner's rules and memory, a trace in the Why tab); the rules plan
    goes through the same checks. Vidu's steps run one at a time (analyze, plan, check, review, apply: tools the
    owner chooses, 4 Review among them - never a gate) or all at once with Complete Edit (owner's request 73).
  - Step 15 (Phase C): with the panel's Team switch on, a team plans (agent_runtime.run_team: the Director, the
    Editor, Captions, Graphics and Audio members, the Critic), each member on the plan's provider unless the owner
    chose another for its role (AISettings "role:<name>"). Unless the owner sets it, the switch follows question 36
    (team_default): on with a paid provider, off on a laptop's own model.
  - Local / Paid / Mixed (owner's decisions X7, R18, P01, P02; ai_budget): each video's mode is asked at its first
    Auto Edit action (video_mode; "Use this every time" skips the question), and every model request is routed
    by it (AISettings.routed_choice). A paid request is estimated and checked against the video's budget first:
    before one that could pass it, the plan pauses on its worker thread and the owner answers on the window
    (approve this one, raise the budget, switch to Local, cancel); what each request cost is counted.
  - Resumable Complete Edit (plan v2 Phase C; decisions P16, 37, X2; edit_journal.py): Complete Edit runs its
    stages (COMPLETE_STAGES: probe, transcribe, plan, check, apply) through a durable job journal under the data
    folder, each stage written before and after it runs. After a crash or a close "Resume Complete Edit..." (offered
    at start-up, and in the Auto Edit menu) says which stages are done and runs the rest: a stage whose input is
    unchanged (the media files, the settings, the earlier stage's output) is skipped, the others run again; the
    transcript resumes window by window; the apply stage still saves its checkpoint and is one undo. Discard
    removes the job. The model's full read prompt is saved beside the job (it may hold the transcript; it never
    leaves the PC).
  - The owner's answers of 14 November 2026: Complete Edit makes the chapters by itself (decision 47,
    chapters_step); Complete Edit and Clean with Rules remove the background music under the speech of an Islamic
    video by themselves (decision 60: find_music renders the voice-only sound, music_steps puts the switch first in
    the plan - one undo with the edit; protected recitation as recorded; a plain note when the model is missing).
  - R46 (decision 55): Complete Edit, the heavy agent job, says before it starts what will run, the time it may take
    on this PC and the AI it uses (complete_summary, job_estimate.py) - inside its Preview First / Direct Final Export
    question, so the owner approves once and nothing is asked in the middle of the chain. Its stages measure their
    speed on this PC (job_estimate.SpeedRecord), so the next summary uses this PC's own times.
"""

from __future__ import annotations

import logging
import hashlib
import json

from pathlib import Path

import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QInputDialog, QLabel, QMessageBox, QProgressBar, QPushButton,
                               QWidget)

import auto_plan
import caption_translate
import command_layer
from ai_budget import DEFAULT_BUDGET_USD, MODE_TITLES, BudgetStop, Guard, GuardedProvider, VideoLedger, usd
from ai_providers import PROVIDERS, ROLE_TASK, AISettings
from auto_plan import GOALS, Plan, Step, ToolMemory
from background_jobs import Job
from edit_journal import (DB_ERRORS, PROMPT_FILE, STAGE_TITLES, Journal, RecordingProvider, hash_of, media_hash,
                          project_hash, run_stage, stage_words, transcribe_windows)
from job_estimate import SpeedRecord, SummaryChoice, plan_key, transcribe_key

# Goals whose plans read the words: Analyze transcribes their talk clips first when Whisper is installed.
NEEDS_WORDS = {"clean_talk", "captions", "daily_short", "documentary"}
# Complete Edit's stages in the job journal (edit_journal.STAGES has them all; "vision" comes from the window's
# background vision store and "review" is no part of Complete Edit: no Review First, decisions P18 and Q5).
COMPLETE_STAGES = ("probe", "transcribe", "plan", "check", "apply")
INSTRUCTION_FILE = "instruction.json"  # The owner's words of a Complete Edit, beside its job (Resume plans with them).


def transcribes(goal: str) -> bool:
    """Whether Plan and Complete Edit transcribe the talk clips that have no words first: for EVERY goal (the owner's
    IMG_7188 edit, 17 Nov 2026: "polish" did not transcribe, so the brain saw 0 % talk, made no captions and the
    model invented every title). A video with no speech gives no words (the speech detector runs first) and the plan
    goes on as before; NEEDS_WORDS still says which goals cannot plan without them."""
    return bool(goal)


def talk_sources(project) -> list:
    """The sources of the talk clips on the timeline (with sound, a video or sound file that is there), each once."""
    talks = {}
    for clip in project.clips:
        source = project.source(clip.source_id)
        if (not clip.is_group and source.has_audio and source.media_type in ("Video", "Audio")
                and Path(source.path).is_file()):
            talks[source.id] = source
    return list(talks.values())


# Complete Edit on a video with little or no talk (the owner's family video of 14 November: no sound at all, and
# "Clean a talk" changed nothing): the talk goals become Polish, whose team has the Graphics member (a title, motion,
# a look) and whose Audio member follows the Islamic rules (a nasheed only, never ordinary music).
TALK_GOALS = {"clean_talk"}
PICTURE_GOAL = "polish"
TALK_MIN_SHARE = 0.30  # Speech in less than this share of the video: little talk.


def talk_share(project, get_map=None, cancel_event=None) -> float | None:
    """The share (0-1) of the open sequence's time in which somebody speaks, from what Cutroom measures: the speech
    map's voice (speech_map: a voice, not music or noise) and the transcript's word timings, of every talk clip's
    used range. 0.0 when no clip has sound; None when it cannot be told (no map tells voice from background there
    - a steady test tone - and there are no words)."""
    import speech_map
    duration = project.duration_ms
    talks = {source.id: source for source in talk_sources(project)}
    if not talks:
        return 0.0
    if duration <= 0:
        return None
    get_map = get_map or speech_map.get_map
    spans = []
    for clip in project.clips:
        if clip.is_group or clip.source_id not in talks:
            continue
        source = talks[clip.source_id]
        speed = abs(float(getattr(clip, "speed", 1.0) or 1.0))
        used = round(clip.duration_ms * speed)
        runs, known = [], False
        found = get_map(source.path, cancel_event)
        if found is not None:
            first = max(0, int(clip.in_ms) // found.frame_ms)
            part = found.classes[first:max(first, -(-(int(clip.in_ms) + used) // found.frame_ms))]
            levels = found.levels[first:first + len(part)]
            if (part != speech_map.QUIET).any():
                runs, known = found.speech_runs(clip.in_ms, used), True
            elif len(levels) and float(levels.max()) <= speech_map.DIGITAL_SILENCE_DB:
                known = True  # Silent sound: nobody speaks.
        words = [(int(item[0]) - clip.in_ms, int(item[1]) - clip.in_ms)
                 for item in getattr(source, "transcript_words", None) or () if len(item) >= 2]
        words = [(max(0, start), min(used, end)) for start, end in words if end > 0 and start < used]
        if words:
            runs, known = runs + words, True
        if not known:
            return None
        spans += [(clip.start_ms + start / speed, clip.start_ms + end / speed) for start, end in runs]
    total, reach = 0.0, None
    for start, end in sorted(spans):
        if reach is None or start > reach:
            total += end - start
            reach = end
        elif end > reach:
            total += end - reach
            reach = end
    return min(1.0, total / duration)


def picture_goal_note(share: float) -> str:
    """The status sentence when Complete Edit polished a video instead of cleaning its talk."""
    if share <= 0:
        return f"No talk found in this video, so Complete Edit made \"{GOALS[PICTURE_GOAL][0]}\" instead."
    return (f"Little talk in this video (speech in {round(share * 100)} % of it), so Complete Edit made "
            f"\"{GOALS[PICTURE_GOAL][0]}\" instead.")


def nothing_changed(plan: Plan, project=None) -> str:
    """The status sentence for a plan that changed nothing (no step, or every step failed Cutroom's check): what was
    tried, why nothing changed and what to do, in plain words (the owner's Complete Edit of 14 November)."""
    title = GOALS.get(plan.goal, (plan.goal,))[0]
    tried = [step for step in plan.steps if not getattr(step, "own_fix", False)]
    talks = talk_sources(project) if project is not None else None
    if plan.goal in TALK_GOALS | {"captions", "podcast"} and talks is not None and not talks:
        advice = "This video has no talk to clean. Try Polish, or add a title with Graphics."
    elif plan.goal in NEEDS_WORDS and talks and not any(source.transcript_words for source in talks):
        advice = "This video has no transcript, so Auto Edit could not read the talk. Make the transcript first, or "\
                 "try Polish."
    else:
        advice = "Try again, choose another goal, or choose a stronger model in Auto Edit > Model Settings."
    if not tried:
        summary = plan.summary.strip()
        said = f" The AI said: {summary}" + ("" if summary[-1:] in ".!?" else ".") if summary else ""
        return f"Auto Edit proposed no changes for \"{title}\".{said} {advice}"
    names = ", ".join(dict.fromkeys(step.cmd for step in tried))
    problem = next((str(step.error) for step in tried if step.error), "")
    problem = problem if len(problem) <= 160 else problem[:157].rstrip() + "..."
    return (f"Nothing was changed. Auto Edit tried {len(tried)} step(s) for \"{title}\" ({names}), but none of them "
            f"worked on this video" + (f" - for example: {problem.rstrip('.')}" if problem else "") + f". {advice}")


# Cutroom's own model on the processor is slow (the owner's Complete Edit of 14 November: 7.8 pieces a second, 23
# minutes for a 21 s video) while his Ollama runs on the graphics card: Auto Edit offers Ollama's model once.
OLLAMA_OFFER_FILE = "ollama_offer.json"
OLLAMA_FAMILIES = ("qwen3.5", "qwen3", "gemma3", "llama3.1", "llama3.2", "mistral")


def ollama_model_for_plans(models) -> str:
    """The model of Ollama's list that can plan an edit: Cutroom's suggested one when it is there, else the first of
    a family that writes good JSON plans (OLLAMA_FAMILIES, in that order); "" when none."""
    names = [str(name) for name in models or () if "embed" not in str(name).lower()]
    suggested = PROVIDERS["ollama"].model
    for name in names:
        if name in (suggested, f"{suggested}:latest"):
            return name
    for family in OLLAMA_FAMILIES:
        for name in names:
            if name.lower().split(":")[0] == family:
                return name
    return ""


def ollama_answers(endpoint: str, timeout: float = 1.5) -> list[str]:
    """The models of the Ollama on this PC at ``endpoint``, or [] when it does not answer quickly."""
    from ai_providers import ProviderError, make
    try:
        return make("ollama", endpoint=endpoint, model=PROVIDERS["ollama"].model).models(timeout=timeout)
    except (ProviderError, OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


def ollama_on_card(endpoint: str, model: str) -> bool:
    """Whether the Ollama at ``endpoint`` runs ``model`` on the graphics card (ai_providers.ollama_on_card)."""
    import ai_providers
    try:
        return ai_providers.ollama_on_card(endpoint, model)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
        return False


CARD_OFFER_FILE = "card_offer.json"  # The answer to the graphics-card offer (offer_card), asked once.


def default_ticks(plan: Plan) -> list[int]:
    """The proposals Auto Edit is sure enough of to apply by itself (4 Review starts with exactly these ticked): the
    ones that passed their checks, use no new tool and are at least 35 % certain."""
    return [index for index, step in enumerate(plan.steps)
            if not step.error and not step.new_tool and step.confidence >= 0.35]


CHAPTERS_REASON = ("YouTube chapters from the talk's topics (Complete Edit makes them by itself). Rename or move the "
                   "blue markers if you like.")


def chapters_step(project, plan: Plan, placeholders: dict | None = None) -> Step | None:
    """Complete Edit makes the chapters by itself (the owner's decision 47, 14 November 2026, question 105): one of
    Cutroom's own steps, chapters.make at the end of the plan, so the chapters go in with the rest of the edit as ONE
    undo step and stay editable (blue markers; model-free titles in the talk's own words). The plan's ticked steps
    (default_ticks) are run on a copy first, as the apply will run them, and the step is only added when the chapters
    of that result follow YouTube's rules (chapters.from_project gives three or more) - so it can never make the
    edit fail. None for a goal that makes a new sequence (a Short has no chapters), a plan that already makes them,
    a plan with nothing to apply, or a talk that gives no chapters."""
    import copy
    import agent_runtime
    import chapters
    from project import Editor
    if plan.goal in auto_plan.DERIVED_GOALS or any(step.cmd == "chapters.make" for step in plan.steps):
        return None
    chosen = [copy.deepcopy(plan.steps[index]) for index in default_ticks(plan)]
    if not chosen:
        return None
    scratch = Editor(project)  # The constructor makes the private copy.
    auto_plan.dry_run(project, chosen, placeholders, scratch=scratch)
    if any(step.error for step in chosen):
        return None
    if chapters.markers_decide(scratch.project):
        return None  # The owner's own markers make the chapters (question 110).
    try:
        found = chapters.from_project(scratch.project)
    except (ValueError, KeyError, TypeError):
        return None
    if not found:
        return None
    return agent_runtime.own_fix({"cmd": "chapters.make", "args": {}, "reason": CHAPTERS_REASON})


MUSIC_REASON = ("The background music under the speech removed (an Islamic video; the voice kept, protected "
                "recitation as recorded). One undo with the rest of the edit.")
MUSIC_NOT_READY = ("Music was found under the speech, but it was not removed: the music removal model is not on this "
                   "PC. Editing Tools > Remove Background Music... downloads it.")
MUSIC_REMOVED = "The background music under the speech was removed from {count} clip(s)."
MUSIC_LEFT = ("The background music was left in {names}: the clip changed, or a step of this edit changes it by "
              "itself. Editing Tools > Remove Background Music... can remove it afterwards.")


def find_music(project, data_dir, goal: str, *, get_map=None, run=None, folder=None, fallback_folder=None,
               cancel_event=None, progress=None) -> dict:
    """Remove Background Music inside Complete Edit and Clean with Rules (the owner's decision 60, "automatic"), the
    part on a worker: in an Islamic video, the talk clips with music under the speech
    (vocal_separator.complete_edit_step) get their voice-only WAV (remove_music_media; protected recitation as
    recorded). Returns {"rendered": {clip id: (path, Source)}, "note": a plain sentence or ""}. Nothing for a goal
    that makes a new sequence; only a note when the model is not ready. ``get_map`` / ``run``: tests."""
    import media_engine
    import vocal_separator as separator
    found: dict = {"rendered": {}, "note": ""}
    if goal in auto_plan.DERIVED_GOALS:
        return found
    step = separator.complete_edit_step(project, get_map, cancel_event)
    if step is None:
        return found
    if run is None and not separator._ready(data_dir):
        found["note"] = MUSIC_NOT_READY
        return found
    clips, failed = step["clips"], []
    for number, entry in enumerate(clips):
        share = (lambda value, number=number: progress(round((number * 100 + value) / len(clips)))) \
            if progress is not None else None
        try:
            path = separator.remove_music_media(project, entry["clip_id"], data_dir, folder,
                                                fallback_folder=fallback_folder, run=run, cancel_event=cancel_event,
                                                progress=share)
            found["rendered"][entry["clip_id"]] = (path, media_engine.probe_media(path))
        except (ValueError, media_engine.MediaError) as error:
            failed.append(f"{entry['name']} ({error})")
    if failed:
        found["note"] = f"The background music could not be removed from {'; '.join(failed)}."
    return found


def _named(value) -> set:
    """Every string inside a step's arguments (the clip ids it names)."""
    if isinstance(value, str):
        return {value}
    if isinstance(value, dict):
        return set().union(*(_named(item) for item in value.values())) if value else set()
    if isinstance(value, (list, tuple)):
        return set().union(*(_named(item) for item in value)) if value else set()
    return set()


def music_steps(project, plan: Plan, found: dict, snapshot, placeholders: dict) -> tuple[int, str]:
    """The window's part of find_music: one audio.remove_music step per rendered clip (Cutroom's own, ticked) put
    FIRST in the plan, so the sound is switched before the edit's cuts and every cut on the timeline cuts the new
    voice-only clip with its picture - the whole edit stays ONE undo step. The WAV is given through a placeholder
    (the plan stays plain data). A clip is left out (its WAV removed) when it changed while its music was removed,
    or when one of the plan's applied steps names it (that step would change only the picture or the old sound);
    all of them when the plan with them would no longer check out. Returns (the steps added, the plain note for the
    status bar about what was left; MUSIC_REMOVED is the caller's, once the edit is applied)."""
    import copy
    import agent_runtime
    import vocal_separator as separator
    notes = [found.get("note", "")]
    rendered = dict(found.get("rendered") or {})
    chosen = [copy.deepcopy(plan.steps[index]) for index in default_ticks(plan)]
    named = set().union(*(_named(step.args) for step in chosen)) if chosen else set()
    steps, unused, left = [], [], []

    def name_of(clip_id: str) -> str:
        try:
            return snapshot.source(snapshot.clip(clip_id).source_id).name
        except (KeyError, ValueError):
            return clip_id
    for clip_id, (path, source) in rendered.items():
        if separator._fingerprint(project, clip_id) != separator._fingerprint(snapshot, clip_id) or clip_id in named:
            unused.append(path)
            left.append(name_of(clip_id))
            continue
        key = f"voice_only_{clip_id}"
        placeholders[key] = source
        steps.append(agent_runtime.own_fix({"cmd": "audio.remove_music",
                                            "args": {"clip_id": clip_id, "new_source": f"@{key}"},
                                            "reason": MUSIC_REASON}))
    if steps and chosen:
        trial = [copy.deepcopy(step) for step in steps] + chosen
        auto_plan.dry_run(project, trial, placeholders)
        if any(step.error for step in trial):
            unused += [rendered[step.args["clip_id"]][0] for step in steps]
            left += [name_of(step.args["clip_id"]) for step in steps]
            steps = []
    for path in unused:
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:
            pass
    plan.steps[:0] = steps
    if left:
        notes.append(MUSIC_LEFT.format(names=", ".join(left)))
    return len(steps), " ".join(note for note in notes if note)


def _applied_sentence(count: int, name: str, derived: bool) -> str:
    """The status bar's sentence after an AI edit (nothing modal follows an apply)."""
    if derived:
        return f"Auto Edit made the new sequence '{name}'; the original sequence is unchanged."
    return (f"Auto Edit applied {count} change{'' if count == 1 else 's'} to this sequence. Ctrl+Z undoes "
            f"{'it' if count == 1 else 'them all'}; Auto Edit > Restore AI Checkpoint... brings back the project as "
            "it was before.")


# How much transcript a plan sends (characters). A paid model reads a lot; a local server less at once; Cutroom's
# own local model only what its context window holds beside the rest of the prompt (the commands, the rules, the
# project summary) and its answer, counted at about 3 characters a token (Urdu and JSON cost more than English).
CLOUD_TRANSCRIPT = 60000
LOCAL_TRANSCRIPT = 16000
LEAST_TRANSCRIPT = 2000      # A plan should still see some words, even on a very small context.
CHARS_PER_TOKEN = 3
PROMPT_RESERVE_TOKENS = 4500  # The prompt without the transcript, and the answer.


def transcript_budget(provider, info) -> int:
    """The transcript characters a plan with ``provider`` (ProviderInfo ``info``) may send; see above."""
    if info is not None and info.leaves_pc:
        return CLOUD_TRANSCRIPT
    if getattr(provider, "id", "") == "local":
        import ai_local
        context = int((ai_local.installed() or {}).get("context") or 0)
        if context:
            return max(LEAST_TRANSCRIPT, min(LOCAL_TRANSCRIPT, (context - PROMPT_RESERVE_TOKENS) * CHARS_PER_TOKEN))
    return LOCAL_TRANSCRIPT


TEAM_MIN_GB = 16  # Memory a PC needs before a team plans on Cutroom's own model by default (question 36).


def team_default(info, memory_gb: float | None = None) -> bool:
    """The Team switch before the owner sets it (question 36): on with a paid provider (``info``, a ProviderInfo);
    with Cutroom's own model on this PC only when the PC has TEAM_MIN_GB of memory or more (``memory_gb``, read from
    the PC when not given) - a team multiplies the requests, and below that one planner is several times faster;
    off with another model server (Ollama, LM Studio...), whose speed Cutroom cannot know."""
    if info is None:
        return False
    if info.leaves_pc:
        return True
    if info.id != "local":
        return False
    if memory_gb is None:
        import ai_local
        memory_gb = ai_local.memory_gb()[0]
    return memory_gb >= TEAM_MIN_GB


def ask_after_failure(parent, message: str, *, retry: bool, rules: bool, busy: bool = False) -> str:
    """The question after a plan failed: Try Again (``retry``: the service was busy or did not answer - Google's
    "503 high demand" of 13 November), Use the Rules (``rules``: "Clean a talk" finds its pauses without a model) and
    Cancel. "This is often over in a minute" only for ``busy`` (the service answered 429 or 5xx), never for a server
    that is not there. Returns "again", "rules" or "cancel" (Escape, or the window closed)."""
    text = f"The model could not plan: {message}"
    if retry:
        text += ("\n\nThis is often over in a minute. " if busy else "\n\n") + "Try Again asks the model once more."
    if rules:
        text += "\n\nOr choose Use the Rules: Cutroom cuts the long pauses of the talk by itself, with no AI."
    box = QMessageBox(QMessageBox.Icon.Question, "Auto Edit", text, QMessageBox.StandardButton.NoButton, parent)
    buttons = {}
    if retry:
        buttons["again"] = box.addButton("Try Again", QMessageBox.ButtonRole.AcceptRole)
    if rules:
        buttons["rules"] = box.addButton("Use the Rules", QMessageBox.ButtonRole.ActionRole)
    buttons["cancel"] = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(buttons.get("again") or buttons.get("rules"))
    box.setEscapeButton(buttons["cancel"])
    box.exec()
    clicked = box.clickedButton()
    box.deleteLater()
    return next((key for key, button in buttons.items() if clicked is not None and button is clicked), "cancel")


def ask_resume(parent, job, stages) -> str:
    """The question about a Complete Edit that did not finish (a crash, a close while it ran, a failed stage): what
    is done and what is still to do. Resume runs the rest, Discard removes the job, Later keeps it for Auto Edit >
    Resume Complete Edit... Returns "resume", "discard" or "later" (Escape, or the window closed)."""
    done, left = stage_words(stages)
    failed = next((row for row in stages if row.status == "failed" and row.error), None)
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(job.started))
    title = GOALS.get(job.goal, (job.goal,))[0]
    text = (f"Complete Edit \"{title}\" of the project '{job.project_name}' did not finish (started {when}).\n\n"
            f"Done: {done or 'nothing yet'}.\nStill to do: {left or 'nothing'}.")
    if failed is not None:
        text += f"\nThe last try stopped at {STAGE_TITLES.get(failed.name, failed.name)}: {failed.error}"
    text += ("\n\nResume runs what is still to do (a recovery checkpoint is saved before the edit, which is one undo "
             "step). Discard removes the unfinished job. Later keeps it for Auto Edit > Resume Complete Edit...")
    box = QMessageBox(QMessageBox.Icon.Question, "Resume Complete Edit", text, QMessageBox.StandardButton.NoButton,
                      parent)
    buttons = {"resume": box.addButton("Resume", QMessageBox.ButtonRole.AcceptRole),
               "discard": box.addButton("Discard", QMessageBox.ButtonRole.DestructiveRole),
               "later": box.addButton("Later", QMessageBox.ButtonRole.RejectRole)}
    box.setDefaultButton(buttons["resume"])
    box.setEscapeButton(buttons["later"])
    box.exec()
    clicked = box.clickedButton()
    box.deleteLater()
    return next((key for key, button in buttons.items() if clicked is not None and button is clicked), "later")


class _Reports(QObject):
    """Progress from a worker thread to the working line (a queued signal: the widgets change on the UI thread)."""
    changed = Signal(str, float)  # words, fraction 0..1 (negative: not known)


class _BudgetAsks(QObject):
    """A worker thread's budget question to the window (queued: the dialog opens on the UI thread)."""
    asked = Signal(object)  # {"args": (estimate, spent, budget), "answer", "event"}


class BusyStrip(QWidget):
    """Auto Edit's working line in the status bar while a job runs: what it does in words (the local model's
    reading progress with the time left), a bar (moving when the amount is not known), the time so far and Cancel.
    Before it, a plan on a slow laptop ran for minutes with one easily missed status message and no way to stop
    it (owner's report, 2026-11-07)."""
    cancelRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 6, 0)
        layout.setSpacing(6)
        self.words = QLabel()
        self.words.setMinimumWidth(220)
        self.bar = QProgressBar()
        self.bar.setMaximumWidth(140)
        self.bar.setTextVisible(False)
        self.elapsed = QLabel("0:00")
        self.elapsed.setToolTip("Time since this Auto Edit step started.")
        self.cancel = QPushButton("Cancel")
        self.cancel.setToolTip("Stop this Auto Edit step. Nothing is changed in the project.")
        self.cancel.clicked.connect(self.cancelRequested)
        for widget in (self.words, self.bar, self.elapsed, self.cancel):
            layout.addWidget(widget)
        self._started = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self.hide()

    def start(self, words: str) -> None:
        self._started = time.monotonic()
        self.cancel.setEnabled(True)
        self.report(words, -1.0)
        self._tick()
        self._timer.start()
        self.show()

    def report(self, words: str, fraction: float) -> None:
        self.words.setText(words)
        self.words.setToolTip(words)
        if fraction < 0:
            self.bar.setRange(0, 0)  # Moving: the amount is not known.
        else:
            self.bar.setRange(0, 1000)
            self.bar.setValue(round(min(1.0, fraction) * 1000))

    def stopping(self) -> None:
        self.cancel.setEnabled(False)
        self.report("Stopping...", -1.0)

    def finish(self) -> None:
        self._timer.stop()
        self.hide()

    def _tick(self) -> None:
        seconds = int(time.monotonic() - self._started)
        self.elapsed.setText(f"{seconds // 60}:{seconds % 60:02d}")


class AutoEditController(QObject):
    # Complete Edit plans Polish (and a goal the owner's words give a style) through the edit brain (edit_brief,
    # edit_compile, agent_runtime.playbook_run). False: the goal prompts / Polish recipe as before (task BRAIN keeps
    # that path until the validation helpers report).
    BRAIN = True

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.settings = AISettings(window.data_dir)
        self.tools = ToolMemory(window.data_dir)
        self.job = None
        self.route_note = ""  # Why a Local video's plan went to another local model (_provider).
        self._dialog = None
        self._busy: BusyStrip | None = None
        self._reports = _Reports(self)
        from ai_checkpoints import CheckpointStore
        from ai_learning import Learning
        from watch_folders import INTERVAL_S, WatchStore
        self.learning = Learning(window.data_dir)
        self.watch = WatchStore(window.data_dir)
        self.checkpoints = CheckpointStore(window.data_dir)  # The recovery point before every AI edit group
        self._last_applied: tuple[str, str, str] | None = None  # (sequence, goal, run id) of the latest Auto Edit
        self.last_change: tuple[Plan, list[int], str] | None = None  # What Changed and Why: (plan, applied, sequence)
        self.strips: dict[str, list] = {}                  # The confidence strip of each Auto Edit sequence
        self.draft: dict | None = None    # Vidu's steps: {"goal", "plan", "trace", "provider", "placeholders", "ticked"}
        self.team_path = Path(window.data_dir) / "ai" / "team.json"  # The owner's Team switch (step 15)
        self.analysis: dict = {}          # What 1 Analyze found: {path: speech segments}, transcripts made
        self.ledger = VideoLedger(window.data_dir)  # Each video's Local / Paid / Mixed, budget and spending
        self._budget_asks = _BudgetAsks(self)
        self._budget_asks.asked.connect(self._answer_budget)
        self._budget_note = ""  # The sentence after a stop at the budget (shown when the job ends)
        self._guard: Guard | None = None  # The budget of the action being prepared (shared by a team)
        self.journal = Journal(window.data_dir)  # Complete Edit's durable job journal (edit_journal.py, plan v2 C1)
        self._complete_job = None  # The journal job of the Complete Edit running now (its stages run in a chain)
        self._goal_note = ""  # Why Complete Edit chose another goal than the one asked (said again at its end)
        self._instruction = None  # The owner's words of the Complete Edit running now (edit_brief.Instruction)
        try:  # The Video Map's cache (helper EYES) under this window's data folder, put back when the window
            import video_map  # closes (main_window.hold_default; a test's window must not leave it set).
            from main_window import hold_default
            hold_default(window, video_map, "CACHE_DIR", Path(window.data_dir) / "cache" / "video_map")
            hold_default(window, video_map, "DATA_DIR", Path(window.data_dir))
        except Exception as quiet_error:  # noqa: BLE001 - the brain measures by itself without it
            logging.getLogger("cutroom").info('The Video Map cache could not be set for this window: %s', quiet_error)
            pass
        self._ollama_asked = False  # The Ollama offer was shown in this session (offer_ollama)
        self._ollama_now: dict | None = None  # The offer was closed unanswered: Ollama plans for this session
        self._card_asked = False  # The graphics-card offer was shown in this session (offer_card)
        self.speeds = SpeedRecord(window.data_dir)  # This PC's measured speeds (the summary before a heavy job, R46)
        self.summary_choice = SummaryChoice(window.data_dir)  # "Do not show this summary again"
        try:
            self.journal.cleanup()  # Finished jobs older than 7 days.
        except DB_ERRORS:
            pass
        self.watch_timer = QTimer(self)
        self.watch_timer.setInterval(INTERVAL_S * 1000)
        self.watch_timer.timeout.connect(self.check_watch_folders)
        self.watch_timer.start()
        command_layer.add_listener(self._command_done)

    def shutdown(self) -> None:
        """Window closing: stop looking at folders, stop the local model server."""
        self.watch_timer.stop()
        command_layer.remove_listener(self._command_done)
        import ai_local
        ai_local.SERVER.stop()

    def _command_done(self, record, _before, after) -> None:
        """Learning from corrections: the owner's own changes in the sequence Auto Edit just made, with their
        evidence (where, the arguments, a picture before and after) for Vidu's suggestion cards. Every followup
        carries the plan's run id, so three hand edits after one plan are one correction; leaving that sequence
        (a switch, the undo of the whole plan) ends the recording, and switching, sequence settings and track
        housekeeping are never followups themselves."""
        try:
            if self._last_applied is None or record.source != "ui" or record.error:
                return
            name, goal, run = self._last_applied
            project = after if hasattr(after, "sequence_name") else self.window.editor.project
            if project.sequence_name != name:
                self._last_applied = None  # The owner left the Auto Edit sequence: later edits are not its corrections.
                return
            if not record.changed or record.id.startswith(("history.", "sequence.", "track.")):
                return
            self.learning.record_followup(goal, record.id, run=run, project=project.name, project_id=project.id,
                                          sequence=project.sequence_name, at_ms=_where(record.args, after),
                                          args=_plain(record.args), pictures=self._pictures(record.id))
        except (OSError, AttributeError, RuntimeError, ValueError):
            pass

    def _pictures(self, name: str) -> list[str]:
        """The monitor's picture now (before the change shows) and a moment later (after it), as evidence."""
        vidu = self._vidu()
        if vidu is None:
            return []
        before = vidu.thumbnail(f"{name}-before")
        after = Path(before.replace("-before.jpg", "-after.jpg")) if before else None
        if after is not None:
            QTimer.singleShot(1500, lambda: vidu.thumbnail_to(after))
        return [path for path in (before, str(after) if after else "") if path]

    def _vidu(self):
        return getattr(self.window, "vidu", None)

    # ----------------------------------------------------------------------------- what's new
    def announce_new_tools(self) -> list:
        """After an update or an extension install: the new commands Auto Edit can now use (status bar)."""
        try:
            new = self.tools.new_tools()
        except OSError:
            return []
        if new:
            names = ", ".join(f"{spec.title} ({', '.join(spec.goals) or 'general'})" for spec in new[:6])
            self.window.statusBar().showMessage(f"New tools for Auto Edit: {names}. Their proposals start unticked "
                                                "until you use them.")
        return new

    # ----------------------------------------------------------------------------- settings
    def model_settings(self) -> None:
        from auto_edit_ui import ModelSettingsDialog
        project = self.window.editor.project
        dialog = ModelSettingsDialog(self.settings, self.window, video={
            "ledger": self.ledger, "project_id": project.id, "name": project.name,
            "spoken": caption_translate.spoken_language(project)})

        def test(provider_id, endpoint, model, key):
            from ai_providers import check_key

            def work(_cancel, _progress):  # Never raises (the key could be in an exception's text): X10.
                return check_key(provider_id, key=key, model=model, endpoint=endpoint)
            job = Job(work, dialog)
            job.succeeded.connect(dialog.show_test)
            job.failed.connect(lambda message: dialog.show_models([], message))
            dialog._test_job = job
            job.start()
        dialog.testRequested.connect(test)
        if dialog.exec():
            choice = self.settings.choice("plan")
            self.window.statusBar().showMessage(
                f"Auto Edit plans with {PROVIDERS[choice['provider']].title}, model {choice['model'] or '(none)'}.")
            self._show_team()  # The switch's default follows the plan's provider.
            self.show_video_mode()

    # ----------------------------------------------------------------------------- Local / Paid / Mixed (X7, R18)
    def video_mode(self, *, ask: bool = True) -> tuple[str, float] | None:
        """(mode, budget in dollars) of the open video. Its own when chosen; else the owner's "Use this every time"
        choice (kept for this video); else, when a paid provider is connected, the question (VideoModeDialog,
        once per video); with none connected there is nothing to choose: Local, and nothing is kept, so the video
        is asked once a key is added. None: the owner cancelled the question (nothing starts). ``ask`` False: a
        caller that may not ask (it gets Local when nothing is chosen)."""
        window = self.window
        project = window.editor.project
        record = self.ledger.read(project.id)
        if record["mode"]:
            return record["mode"], record["budget_usd"]
        default = self.settings.mode_default()
        if default is not None:
            self.ledger.set_mode(project.id, default["mode"], default["budget_usd"], name=project.name)
            window.statusBar().showMessage(f"This video uses {MODE_TITLES[default['mode']]} AI (your choice for "
                                           "every video; Auto Edit > Model Settings > Advanced changes it).")
            self.show_video_mode()
            return default["mode"], default["budget_usd"]
        paid = self.settings.paid_choice()
        if paid is None or not ask:
            return "local", record["budget_usd"]
        from auto_edit_ui import ask_video_mode
        # R14: the same question asks the languages of the video's titles and captions.
        answer = ask_video_mode(window, PROVIDERS[paid["provider"]].title, DEFAULT_BUDGET_USD,
                                languages=self.video_languages())
        if answer is None:
            window.statusBar().showMessage("Auto Edit did not start: choose Local, Paid or Mixed for this video "
                                           "first.")
            return None
        mode, budget, every, *chosen = answer
        self.ledger.set_mode(project.id, mode, budget, name=project.name, languages=chosen[0] if chosen else None)
        if every:
            self.settings.set_mode_default(mode, budget)
        self.show_video_mode()
        return mode, budget

    def video_languages(self) -> dict:
        """{"title": [codes], "caption": [codes], "chosen"}: the open video's title and caption languages (R14),
        or until chosen its spoken language and then Urdu and English. The first of each is the main one."""
        project = self.window.editor.project
        return self.ledger.languages(project.id, caption_translate.spoken_language(project))

    def video_mode_words(self) -> str:
        """The open video's mode and spending in one line (the Auto Edit panel)."""
        project = self.window.editor.project
        record = self.ledger.read(project.id)
        if not record["mode"]:
            return "AI for this video: asked at the first plan." if self.settings.paid_choice() else \
                "AI for this video: Local (no paid AI is connected)."
        words = f"AI for this video: {MODE_TITLES[record['mode']]}"
        if record["mode"] != "local" or record["spent_usd"]:
            words += f", {usd(record['spent_usd'])} of {usd(record['budget_usd'])} spent"
        return words + "."

    def show_video_mode(self) -> None:
        panel = getattr(self.window, "auto_edit_panel", None)
        if panel is not None and hasattr(panel, "set_video_mode"):
            try:
                panel.set_video_mode(self.video_mode_words())
            except (OSError, RuntimeError, ValueError):
                pass

    def _new_guard(self) -> Guard:
        """The budget of the action being prepared: one Guard for all its paid requests (a team's members too)."""
        project = self.window.editor.project
        self._guard = Guard(self.ledger, project.id, ask=self._ask_budget, token=lambda: self.job,
                            name=project.name)
        return self._guard

    def _made(self, task: str, choice: dict):
        """The provider of ``task`` for ``choice`` (the routed choice), with the video's budget when it is paid.
        The task's own choice is made exactly as before (settings.provider(task))."""
        provider = self._raw(task, choice)
        if not PROVIDERS[choice["provider"]].leaves_pc:
            return provider
        guard = self._guard or self._new_guard()
        return GuardedProvider(provider, guard, choice["provider"], choice["model"], task)

    def _raw(self, task: str, choice: dict):
        """The provider of ``choice`` for ``task``; the task's own choice is made exactly as before."""
        if choice == self.settings.choice(task):
            return self.settings.provider(task)
        return self.settings.provider(task, choice=choice)

    def _ask_budget(self, estimate, spent: float, budget: float):
        """The Guard's question (on the worker thread): handed to the window and waited for; Cancel on the working
        line answers it with cancel."""
        if threading.current_thread() is threading.main_thread():
            return self._budget_question(estimate, spent, budget)
        holder = {"args": (estimate, spent, budget), "answer": ("cancel", None), "event": threading.Event()}
        job = self.job
        self.report(f"Paused: the next paid request ({usd(estimate.most_usd)} at most) could pass this video's "
                    f"budget of {usd(budget)}. Waiting for your answer...")
        self._budget_asks.asked.emit(holder)
        while not holder["event"].wait(0.25):
            if job is not None and job.cancel_event.is_set():
                return "cancel", None
        return holder["answer"]

    def _answer_budget(self, holder: dict) -> None:
        try:
            holder["answer"] = self._budget_question(*holder["args"])
        finally:
            holder["event"].set()

    def _budget_question(self, estimate, spent: float, budget: float):
        from auto_edit_ui import ask_over_budget
        answer = ask_over_budget(self.window, estimate, spent, budget)
        if answer[0] == "local":
            self._budget_note = ("This video now uses Local AI only; nothing more was sent to the paid service. "
                                 "Run the step again to continue on this PC.")
        elif answer[0] != "once" and not (answer[0] == "raise" and (answer[1] or 0) > budget):
            self._budget_note = (f"Auto Edit stopped at this video's budget of {usd(budget)} ({usd(spent)} spent): "
                                 "nothing more was sent and the project was not changed.")
        return answer

    # ----------------------------------------------------------------------------- the team (step 15)
    def team_on(self) -> bool:
        """Whether Auto Edit plans with a team: the owner's choice (the panel's Team switch), else team_default
        for the plan's provider."""
        chosen = self._team_choice()
        if chosen is not None:
            return chosen
        return team_default(PROVIDERS.get(self.settings.choice("plan")["provider"]))

    def team_why(self) -> str:
        """Why the Team switch is as it is, in words (its tooltip)."""
        if self._team_choice() is not None:
            return "Set by you."
        info = PROVIDERS.get(self.settings.choice("plan")["provider"])
        if info is not None and info.leaves_pc:
            return f"On by default: {info.title} plans, so a team's extra requests cost no waiting on this PC."
        if info is not None and info.id == "local":
            import ai_local
            memory = ai_local.memory_gb()[0]
            return (f"{'On' if memory >= TEAM_MIN_GB else 'Off'} by default: Cutroom's model runs on this PC, which "
                    f"has {memory:.0f} GB of memory (a team, with its several requests, needs {TEAM_MIN_GB} GB).")
        title = info.title if info is not None else "The chosen model"
        return f"Off by default: {title} runs on a server whose speed Cutroom does not know."

    def _team_choice(self) -> bool | None:
        try:
            data = json.loads(self.team_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        value = data.get("team") if isinstance(data, dict) else None
        return value if isinstance(value, bool) else None

    def set_team(self, on: bool) -> None:
        """The owner's Team switch, kept in <data>/ai/team.json (every later plan follows it)."""
        try:
            self.team_path.parent.mkdir(parents=True, exist_ok=True)
            self.team_path.write_text(json.dumps({"team": bool(on), "chosen": time.strftime("%Y-%m-%d %H:%M:%S")}),
                                      encoding="utf-8")
        except OSError as error:
            self.window.statusBar().showMessage(f"Auto Edit could not keep the Team switch: {error}")
            return
        self.window.statusBar().showMessage(
            "Auto Edit plans with a team: the Director, then the Editor, Captions, Graphics and Audio members."
            if on else "Auto Edit plans with one planner.")
        self._show_team()

    def attach_team_switch(self, panel) -> None:
        """The Auto Edit panel's Team switch shows this controller's choice and reports the owner's changes (the
        panel asks for it the first time it shows; connected once per panel)."""
        if getattr(panel, "_team_controller", None) is not self:
            panel._team_controller = self
            panel.teamChanged.connect(self.set_team)
        panel.set_team(self.team_on(), self.team_why())
        if hasattr(panel, "set_video_mode"):
            panel.set_video_mode(self.video_mode_words())

    def _show_team(self) -> None:
        workspaces = getattr(self.window, "workspaces", None)
        panel = workspaces.built("auto_edit") if workspaces is not None else None
        if panel is not None and hasattr(panel, "set_team"):
            self.attach_team_switch(panel)

    def team_providers(self) -> dict:
        """The members that plan on another provider than the plan's ({role: provider}): the owner's
        "role:<name>" choices (AISettings), one provider for each different choice (members on the same model share
        it and plan one at a time); a paid one only after the owner agreed to what leaves the PC, Cutroom's local
        model only when it is installed - otherwise that member plans with the plan's provider. The video's mode
        routes each member (AISettings.routed_choice): in Mixed the Captions and Audio members plan on this PC and
        the Director, Editor and Graphics members on the paid provider; in Local nobody plans off this PC."""
        import agent_runtime
        mode = (self.video_mode(ask=False) or ("local", 0.0))[0]
        plan = self.settings.routed_choice("plan", mode)
        made, providers = {}, {}
        for name in ("director", *agent_runtime.PLANNERS):
            task = f"{ROLE_TASK}{name}"
            choice = self.settings.routed_choice(task, mode)
            if choice is None or choice == plan:
                continue
            key = (choice["provider"], choice["model"], choice["endpoint"])
            if key not in made:
                usable = not PROVIDERS[choice["provider"]].leaves_pc or self._consent(choice["provider"])
                if usable and choice["provider"] == "local":
                    import ai_local
                    usable = ai_local.installed() is not None
                made[key] = self._made(task, choice) if usable else None
            if made[key] is not None:
                providers[name] = made[key]
        return providers

    def _consent(self, provider_id: str, what: str = "text") -> bool:
        """The one-time notice before ``what`` ("text": transcripts and plans; "frames": pictures for a vision
        model) goes to a provider off this PC: asked once per provider and kind, No sends nothing."""
        from auto_edit_ui import consent_dialog
        return consent_dialog(self.window, self.settings, provider_id, what)

    # ----------------------------------------------------------------------------- planning
    def placeholders(self) -> dict:
        """Arguments the window supplies to plans: the default caption style (in the project's Brand Kit) and
        the kit itself."""
        from motion_templates import default_caption
        project = self.window.editor.project
        values = {"caption_template": self.window.brand_kit.caption_payload(default_caption(project))}
        kit = self.window.brand_kit.project_kit()
        if kit is not None:
            values["brand_kit"] = kit
        return values

    def brand_steps(self, plan: Plan, placeholders: dict) -> None:
        """Auto Edit inserts the kit's intro and outro and its watermark (addendum r3 section 6)."""
        kit = placeholders.get("brand_kit")
        if kit is None:
            return
        project = auto_plan.plan_base(self.window.editor.project, plan.goal)  # A Short: its vertical frame.
        from brand_kit import aspect_of
        aspect = aspect_of(project.width, project.height)
        extra = []
        if kit["intro"].get(aspect):
            extra.append(Step("brand.insert_intro", {"kit": "@brand_kit"}, f"The Brand Kit's {aspect} intro.", 0.9))
        if kit["outro"].get(aspect):
            extra.append(Step("brand.insert_outro", {"kit": "@brand_kit"}, f"The Brand Kit's {aspect} outro.", 0.9))
        if kit["logos"].get(kit["watermark"]["logo"]) or kit["logos"].get("primary"):
            extra.append(Step("brand.watermark", {"kit": "@brand_kit"}, "The Brand Kit's watermark.", 0.9))
        # Checked after the plan's own steps, the way they will run.
        auto_plan.dry_run(project, plan.valid_steps() + extra, placeholders,
                          derived=plan.goal in auto_plan.DERIVED_GOALS)
        plan.steps.extend(extra)

    def _ready(self) -> bool:
        window = self.window
        if self.job is not None:
            window.statusBar().showMessage("Auto Edit is already working; wait for it to finish.")
            return False
        if not window.editor.project.clips:
            window.statusBar().showMessage("Add clips to the timeline first: Auto Edit plans the open sequence.")
            return False
        return True

    def _provider(self, *, card: bool = True):
        """(provider, ProviderInfo) for a plan, routed by the video's mode (asked first when it has none; a paid
        provider comes with the video's budget); None when the owner cancelled the question, declined to send,
        or no local model is installed, or the owner chose to switch Cutroom's model to the graphics card first
        (offer_card; not offered when ``card`` is False: in the middle of Complete Edit's chain)."""
        window = self.window
        video = self.video_mode()
        if video is None:
            return None
        mode = video[0]
        choice = self.settings.routed_choice("plan", mode)
        if choice is None:
            window._error("Auto Edit", f"This video uses {MODE_TITLES[mode]} AI, but no paid provider has a key "
                                       "yet. In Auto Edit > Model Settings choose Claude, Gemini or OpenAI and enter "
                                       "your key, or set this video to Local in the Advanced part.")
            return None
        import ai_local
        from ai_providers import missing_local_server, prefer_installed_local
        own = self.settings.choice("plan")
        installed = ai_local.configured_install() is not None
        choice, note = prefer_installed_local(own, choice, installed=installed)
        # The remembered Ollama / LM Studio is not running and no Cutroom model is installed: nothing could plan,
        # so the owner is asked before anything is sent (13 November).
        question = missing_local_server(own, choice, installed=installed)
        if question:
            answer = QMessageBox.question(window, "Auto Edit", question,
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if answer == QMessageBox.StandardButton.Yes:
                self.setup_local()
            return None
        self.route_note = note  # Shown in front of "... is planning" (the status bar keeps one message).
        offered = self.offer_ollama(choice=choice)  # Once: Ollama on the graphics card instead of the processor.
        if offered is not None:
            choice = offered
        elif card and choice["provider"] == "local" and self.offer_card():
            return None  # Set Up Local AI switches Cutroom's model to the graphics card; the plan starts again after.
        info = PROVIDERS[choice["provider"]]
        if info.leaves_pc and not self._consent(choice["provider"]):
            return None
        if choice["provider"] == "local":
            import ai_local
            if ai_local.installed() is None:
                answer = QMessageBox.question(
                    window, "Auto Edit", "No local model is installed yet. Set one up now? Cutroom checks this PC and "
                    "downloads a suitable model once; afterwards Auto Edit plans offline.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
                if answer == QMessageBox.StandardButton.Yes:
                    self.setup_local()
                return None
        self._new_guard()  # One budget check for every paid request of this action.
        return self._made("plan", choice), info

    def _offer_path(self) -> Path | None:
        data_dir = getattr(self.window, "data_dir", None)
        return Path(data_dir) / "ai" / OLLAMA_OFFER_FILE if data_dir else None

    def ollama_offer_answer(self) -> str:
        """The owner's answer to the Ollama offer: "ollama", "keep", or "" when never answered."""
        path = self._offer_path()
        try:
            answer = json.loads(path.read_text(encoding="utf-8")).get("answer", "") if path else ""
        except (OSError, ValueError, AttributeError):
            return ""
        return answer if answer in ("ollama", "keep") else ""

    def _remember_offer(self, answer: str, model: str) -> None:
        path = self._offer_path()
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"answer": answer, "model": model, "time": time.strftime("%Y-%m-%d %H:%M")}),
                            encoding="utf-8")
        except OSError:
            pass

    def offer_ollama(self, *, mode: str = "", choice: dict | None = None) -> dict | None:
        """Every planning action on this PC (Plan an Edit with AI, Complete Edit and Daily Short, Find Shorts' Rank
        with AI) offers ONCE to plan with Ollama's model instead of Cutroom's own model: only when a plan would use
        Cutroom's own model (``choice``, or the plan's choice for a video in ``mode``), that model is installed and
        runs on the processor (the "cpu" build), and the Ollama on this PC answers with a model that can plan
        (ollama_model_for_plans) on the graphics card (ollama_on_card). The owner's Complete Edit of 14 November
        read for 15 minutes on the processor; Ollama on his RTX 2060 read the same request in 22 seconds.
        Use Ollama makes it the local choice (a paid plan choice is kept for Paid and Mixed videos), is remembered and
        returned. Keep Cutroom's Model is remembered; nothing changes. The window closed without an answer: this
        plan and the others of this session use Ollama (the faster one), and the offer comes again next session
        (question 161). Returns the choice to plan with, or None: nothing changed."""
        if self.ollama_offer_answer():
            return None
        if choice is None:
            choice = self.settings.routed_choice("plan", mode or "local")
        if choice is None or choice.get("provider") != "local":
            return None
        import ai_local
        record = ai_local.configured_install()
        if record is None:
            return None  # Not installed: the set-up question comes instead (and tests never reach Ollama).
        if record.get("build", "cpu") != "cpu":
            return None  # Cutroom's own model already runs on the graphics card.
        now = getattr(self, "_ollama_now", None)
        if getattr(self, "_ollama_asked", False):
            return dict(now) if now and ollama_answers(now["endpoint"]) else None
        endpoint = PROVIDERS["ollama"].endpoint
        model = ollama_model_for_plans(ollama_answers(endpoint))
        if not model or not ollama_on_card(endpoint, model):
            return None
        self._ollama_asked = True
        from auto_edit_ui import ask_use_ollama
        answer = ask_use_ollama(self.window, model)
        use = {"provider": "ollama", "model": model, "endpoint": endpoint}
        if answer is None:
            self._ollama_now = use
            self.window.statusBar().showMessage(
                f"Auto Edit plans with Ollama's {model} this time: it runs on the graphics card, much faster than "
                "Cutroom's own model on the processor. You are asked again next time.")
            return dict(use)
        self._remember_offer(answer, model)
        if answer != "ollama":
            return None
        own = self.settings.choice("plan")
        self.settings.choose("plan", "ollama", model, endpoint)
        if PROVIDERS[own["provider"]].leaves_pc:
            self.settings.choose("plan", own["provider"], own["model"], own["endpoint"])  # Paid stays for Paid.
        self.window.statusBar().showMessage(f"Auto Edit now plans with Ollama's {model} (Auto Edit > Model Settings "
                                            "changes it).")
        return use

    def _card_path(self) -> Path | None:
        data_dir = getattr(self.window, "data_dir", None)
        return Path(data_dir) / "ai" / CARD_OFFER_FILE if data_dir else None

    def card_offer_answer(self) -> str:
        """The owner's answer to the graphics-card offer: "card", "keep", or "" when never answered."""
        path = self._card_path()
        try:
            answer = json.loads(path.read_text(encoding="utf-8")).get("answer", "") if path else ""
        except (OSError, ValueError, AttributeError):
            return ""
        return answer if answer in ("card", "keep") else ""

    def offer_card(self) -> bool:
        """When Cutroom's own model would plan on the processor although this PC's graphics card can run it
        (ai_local.card_switch: the owner's install of 7 November was "cpu", copied to a laptop with an RTX 2060),
        offer ONCE to switch to the graphics-card version of llama.cpp (one click; a 37 MB download checked
        against its published checksum; the model stays). Use the Graphics Card opens Set Up Local AI with the
        switch running and returns True: this plan is not started (start it again when the switch is done). Keep
        the Processor is remembered; a closed window is asked again next session. False: go on as before."""
        if getattr(self, "_card_asked", False) or self.card_offer_answer():
            return False
        import ai_local
        from ai_providers import _pc_check
        record = ai_local.configured_install()
        if record is None:
            return False
        try:
            check = _pc_check()
        except (OSError, RuntimeError, ValueError):
            return False
        if not ai_local.card_switch(record, check):
            return False
        self._card_asked = True
        from ai_local_ui import ask_use_card, card_name
        answer = ask_use_card(self.window, card_name(check))
        if answer is None:
            return False
        path = self._card_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"answer": answer, "time": time.strftime("%Y-%m-%d %H:%M")}), encoding="utf-8")
        except (OSError, AttributeError):
            pass
        if answer != "card":
            return False
        self.window.statusBar().showMessage("Switching Cutroom's model to the graphics card. Start the plan again when "
                                            "it is done.")
        self.setup_local(card=True)
        return True

    def style_text(self) -> str:
        """The style Auto Edit follows (Learn > Style DNA > "Auto Edit follows this style"), in plain words for the
        planner: the owner's written notes first - they win over the measured targets (P08) - then its active
        version's Style DNA and the reference pictures' look (StyleProfileStore.planner_text). "" when no style is
        chosen. The Learn profile did not reach the planner before (11 November research, R0 4.3)."""
        from style_profiles import StyleProfileStore
        try:
            store = StyleProfileStore(Path(self.window.data_dir) / "style_profiles")
            name = store.auto_edit_style()
            return store.planner_text(name) if name else ""
        except (OSError, ValueError):
            return ""

    def islamic_text(self, goal: str) -> str:
        """For an Islamic video (nasheeds.is_islamic): the owner's rule in plain words, naming the media that are
        ordinary music - they are also refused when a plan places them (auto_plan.ordinary_music_ids)."""
        import nasheeds
        project = self.window.editor.project
        if not nasheeds.is_islamic(project, goal):
            return ""
        library = getattr(self.window, "nasheed_library", None)
        names = [source.name for source in project.sources
                 if source.id in set(nasheeds.ordinary_music(project, library))]
        # The recitation words only when the video has recitation (auto_plan.has_recitation; the music rule is
        # checked either way): a model told about recitation in a family video wrote of nothing else (14 November).
        under = " and silent under Quran recitation" if auto_plan.has_recitation(project) else ""
        text = ("This is an Islamic video: never add ordinary music; a nasheed from the owner's nasheed library may "
                f"be used, about -12 dB under speech{under}.")
        return text + (f" Ordinary music in the Media Bin, not to be used: {', '.join(names[:20])}." if names else "")

    def feedback_history(self):
        """The owner's timestamped revision notes kept across rounds (agent_runtime.FeedbackHistory; plan v2 B5)."""
        from agent_runtime import FeedbackHistory
        return FeedbackHistory(self.window.data_dir)

    def feedback_text(self, goal: str) -> str:
        """The owner's notes from earlier rounds on this project and goal, for the planner's prompt ("" when none)."""
        try:
            return self.feedback_history().prompt_text(self.window.editor.project.id, goal)
        except (OSError, ValueError, TypeError, AttributeError):
            return ""

    def uses_recipe(self, goal: str) -> bool:
        """Whether ``goal`` is made with Polish's motion-graphics recipe on the open video (polish_recipe.applies:
        Polish, a picture on the timeline, little or no talk)."""
        import polish_recipe
        return polish_recipe.applies(goal, self.window.editor.project)

    def _taught_styles(self):
        """The owner's taught styles (style_teacher.TaughtStyles in <data>/styles), or None without that module."""
        try:
            import style_teacher
            return style_teacher.TaughtStyles(Path(self.window.data_dir) / "styles")
        except Exception as quiet_error:  # noqa: BLE001 - no taught styles: the shipped ones only
            logging.getLogger("cutroom").warning(
                'Your taught styles could not be read; only the shipped ones are offered: %s', quiet_error)
            return None

    def uses_brain(self, goal: str, instruction) -> bool:
        """Whether Complete Edit plans ``goal`` through the edit brief and a playbook (edit_brief.uses_playbook:
        Polish, or the owner's words name a style or ask for motion graphics). ``instruction`` None: not Complete
        Edit (Plan an Edit with AI keeps its own planner)."""
        if instruction is None or not self.BRAIN:
            return False
        import edit_brief
        return edit_brief.uses_playbook(goal, self.window.editor.project, instruction)

    def frames_allowed(self, provider, info) -> bool:
        """Whether frames of the open video may go to the planning model (Polish's recipe): always to a model on this
        PC; never off this PC when the video is Local; to a paid provider in Paid or Mixed only after the frames notice
        (WHAT_LEAVES_FRAMES, asked once per provider; No sends none). Whether the model can see is asked later, on the
        worker (polish_recipe.can_see)."""
        info = info if info is not None else PROVIDERS.get(getattr(provider, "id", ""))
        if info is None:
            return False
        if not info.leaves_pc:
            return True
        mode = (self.video_mode(ask=False) or ("local", 0.0))[0]
        if mode == "local":
            return False
        return self._consent(info.id, "frames")

    def title_languages(self) -> list:
        """The open video's title languages (R14: video_languages()["title"]), the main one first; Urdu and English
        when they cannot be read."""
        try:
            return list(self.video_languages().get("title") or [])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return []

    def _planning_work(self, goal: str, provider, info, placeholders: dict, extra: str = "", instruction=None):
        """The worker that plans ``goal``: through Vidu's agent runtime (rules, memory, skills, checks, fixes, a
        trace) when Vidu is there - by a team (agent_runtime.run_team) when the Team switch is on (team_on) - else
        make_plan (step 9). It returns (plan, trace or None); its ``team`` says whether a team plans.
        ``instruction`` (Complete Edit only: edit_brief.Instruction, the owner's words): Polish, or a goal the words
        give a style, plans through the edit brief and a playbook (agent_runtime.playbook_run; uses_brain)."""
        project = self.window.editor.project
        known = self.tools.known()
        budget = transcript_budget(provider, info)
        extra = "\n\n".join(part for part in (self.style_text(), self.islamic_text(goal), self.feedback_text(goal),
                                              extra)
                            if part)  # The style Auto Edit follows; an Islamic video's music rule; earlier notes.
        vidu = self._vidu()
        ctx = vidu.context(goal, placeholders, known, extra=extra, max_transcript=budget,
                           provider=provider) if vidu is not None else None
        # Polish on a video with little or no talk: the motion-graphics recipe (polish_recipe), the frames to the model
        # only as the video's mode and the frames notice allow, the words in the video's title languages (R14).
        recipe = self.uses_recipe(goal)
        brain = ctx is not None and self.uses_brain(goal, instruction)
        frames_ok = (recipe or brain) and self.frames_allowed(provider, info)
        languages = self.title_languages() if recipe or brain else []
        if ctx is not None:
            ctx.recipe, ctx.frames_allowed, ctx.languages = recipe, frames_ok, languages
            if brain:
                ctx.playbook, ctx.instruction = "auto", instruction
                ctx.styles_dir = str(Path(self.window.data_dir) / "styles")  # The owner's taught styles (TEACH).
        resume = vidu.resume_event if vidu is not None else None
        preferences = self.learning.prompt_lines(goal) if vidu is None else ""
        team = ctx is not None and self.team_on()
        members = self.team_providers() if team else {}
        import agent_runtime
        if team and all(agent_runtime.cpu_model(item) for item in (provider, *members.values())):
            team, members = False, {}  # Cutroom's own model on the processor: one planner (audit item 8).
        local = any(getattr(item, "id", "") == "local" for item in (provider, *members.values()))

        report = self.report

        def work(cancel, _progress):
            try:
                return attempt(cancel)
            except Exception as error:
                # An error worth trying again (ProviderError.retryable: Google's "503 high demand", 13 November)
                # makes the failure question offer Try Again; "often over in a minute" only for a busy service
                # (it answered 429 or 5xx), never for a server that is not there (_plan_failed).
                from ai_providers import busy_service
                work.retryable = bool(getattr(error, "retryable", False))
                work.busy = busy_service(error)
                raise

        def attempt(cancel):
            if local:
                import ai_local
                if not ai_local.SERVER.healthy():
                    report("Starting the model on this PC (it loads into memory once per session)...")
                ai_local.SERVER.ensure(cancel_event=cancel)  # Started on demand (the model loads once).
            report("The Director is choosing the team's members..." if team else "Asking the model for a plan...")
            if ctx is None:
                plan = auto_plan.make_plan(provider, project, goal, placeholders=placeholders, known=known,
                                           max_transcript=budget,
                                           extra="\n\n".join(part for part in (preferences, extra) if part),
                                           progress=report, cancel_event=cancel, recipe=recipe,
                                           frames_allowed=frames_ok, languages=languages,
                                           vision_store=getattr(self.window, "vision", None))
                return plan, None
            import agent_runtime
            if team:
                return agent_runtime.run_team(provider, project, goal, ctx, providers=members, cancel_event=cancel,
                                              resume_event=resume, progress=report)
            return agent_runtime.run(provider, project, goal, ctx, cancel_event=cancel, resume_event=resume,
                                     progress=report)
        work.team = team
        work.retryable = work.busy = False
        return work

    def report(self, words: str, fraction: float | None = None) -> None:
        """A worker's progress for the working line (any thread)."""
        self._reports.changed.emit(str(words), -1.0 if fraction is None else float(fraction))

    def _planned(self, result, placeholders: dict):
        """A finished plan: the Brand Kit steps (step 9 path; with Vidu they are the Brand Kit rule's own fixes)
        or the run recorded (trace, run log, rule statistics)."""
        plan, trace = result
        vidu = self._vidu()
        if trace is None:
            self.brand_steps(plan, placeholders)
        elif vidu is not None:
            vidu.record_run(plan, trace)
        return plan, trace

    def _plan_failed(self, goal: str, info, message: str, fallback, *, team: bool = False, retry=None,
                     busy: bool = False) -> None:
        """A plan that failed: "Clean a talk" asks whether to use the rules instead; ``retry`` (given when the error
        was one worth trying again: a busy service, ProviderError.retryable) adds Try Again - it plans once more.
        ``busy``: the service answered 429 or 5xx (the question says it is often over in a minute). Anything else is
        an error message."""
        if self._vidu() is not None:
            import agent_runtime
            agent_runtime.report_failure(self.window.data_dir, goal, getattr(info, "id", ""), message,
                                         role="team" if team else agent_runtime.ROLE)
        rules = goal == "clean_talk"
        if rules or retry is not None:
            answer = ask_after_failure(self.window, message, retry=retry is not None, rules=rules, busy=busy)
            if answer == "again":
                retry()
            elif answer == "rules":
                fallback()
            return
        self.window._error("Auto Edit", f"The model could not plan: {message}")

    def plan(self, goal: str) -> None:
        """Auto Edit > Plan an Edit with AI: plan, then apply directly (apply_now; no review before it)."""
        if goal not in GOALS or not self._ready():
            return
        reason = auto_plan.no_words_reason(goal, self.window.editor.project)
        if reason:  # A word goal on a video without a transcript: say so before any model round (audit item 4).
            self.window.statusBar().showMessage(reason)
            return
        chosen = self._provider()
        if chosen is None:
            return
        provider, info = chosen
        placeholders = self.placeholders()

        began = time.monotonic()

        def done(result):
            self.speeds.add(plan_key(getattr(provider, "id", ""), getattr(provider, "model", ""), work.team),
                            time.monotonic() - began)
            plan, trace = self._planned(result, placeholders)
            self.apply_now(plan, provider, placeholders, trace=trace)

        work = self._planning_work(goal, provider, info, placeholders)
        who = "Auto Edit's team" if work.team else "Auto Edit"
        self._start(work, done,
                    lambda message: self._plan_failed(goal, info, message, lambda: self.rules(placeholders),
                                                      team=work.team,
                                                      retry=(lambda: self.plan(goal)) if work.retryable else None,
                                                      busy=work.busy),
                    f"{self.route_note} {who} is planning \"{GOALS[goal][0]}\" with {info.title}...".strip())

    def rules(self, placeholders: dict | None = None, *, then=None) -> None:
        """Clean a talk without a model: the pauses of the talk clips (FFmpeg's silence detection), with the
        pause length and the handles of Vidu's rules, kept clear of words, applied directly like every Auto Edit plan
        (apply_now); ``then(plan, trace)`` instead (Vidu's steps)."""
        from pathlib import Path
        import planner
        import rules_engine
        window = self.window
        project = window.editor.project
        talks = [clip for clip in project.clips if not clip.is_group and project.source(clip.source_id).has_audio
                 and project.source(clip.source_id).media_type in ("Video", "Audio")
                 and Path(project.source(clip.source_id).path).is_file()]
        if not talks:
            window.statusBar().showMessage("There is no talk clip with sound on the timeline.")
            return
        placeholders = placeholders if placeholders is not None else self.placeholders()
        vidu = self._vidu()
        ctx = vidu.context("clean_talk", placeholders, self.tools.known()) if vidu is not None else None
        rules = ctx.rules if ctx is not None else []
        minimum, _rule = rules_engine.setting(rules, "cutting.pause_min_ms", 700)
        handle, _rule = rules_engine.setting(rules, "cutting.handle_ms", auto_plan.HANDLE_MS)
        known_speech = dict(self.analysis.get("speech", {}))

        def work(cancel, _progress):
            found, analysed = {}, known_speech
            for clip in talks:
                source = project.source(clip.source_id)
                if source.path not in analysed:
                    analysed[source.path] = planner.speech_segments(source.path, cancel)
                rate = getattr(clip, "speed", 1.0) or 1.0
                ranges = auto_plan.pauses(analysed[source.path], clip.in_ms, clip.in_ms + round(clip.duration_ms * rate),
                                          minimum_ms=int(minimum), handle_ms=int(handle))
                if ctx is not None:
                    ranges = rules_engine.respect_words(ranges, source.transcript_words, int(handle))
                found[clip.id] = ranges
            plan = auto_plan.rules_plan(project, found)
            if ctx is None:
                return plan, None
            import agent_runtime
            return agent_runtime.rules_run(project, plan, ctx)

        def done(result):
            plan, trace = result
            if trace is not None and vidu is not None:
                vidu.record_run(plan, trace)
            if then is not None:
                then(plan, trace)
            else:  # Clean with Rules: the music under the speech goes too, in the same undo (decision 60).
                self._with_music(plan, placeholders, lambda count, note: self._say_music(
                    self.apply_now(plan, None, placeholders, trace=trace), count, note))

        self._start(work, done, lambda message: window._error("Auto Edit", message), "Auto Edit is finding the pauses...")

    def _with_music(self, plan: Plan, placeholders: dict, then) -> None:
        """Remove Background Music inside Complete Edit and Clean with Rules (the owner's decision 60, "automatic"):
        in an Islamic video whose talk has music under the speech, the voice-only sound is rendered in the
        background (find_music) and switched in by the plan's first steps (music_steps), so it goes in with the
        edit as ONE undo step. Then ``then(steps added, note)``; at once (no job) for any other video, a goal that
        makes a new sequence or a plan with nothing to apply. A failure leaves the music and says why."""
        import nasheeds
        from project import clone_data
        window = self.window
        project = window.editor.project
        if plan.goal in auto_plan.DERIVED_GOALS or not default_ticks(plan) or not nasheeds.is_islamic(project):
            then(0, "")
            return
        snapshot = clone_data(project)
        data_dir = getattr(window, "data_dir", None)
        fallback = Path(data_dir) / "voice only" if data_dir else None

        def work(cancel, progress):
            return find_music(snapshot, data_dir, plan.goal, fallback_folder=fallback, cancel_event=cancel,
                              progress=progress)

        def done(found):
            then(*music_steps(window.editor.project, plan, found, snapshot, placeholders))

        def failed(message):
            then(0, f"The background music was not removed: {message}")
        self._start(work, done, failed, "Auto Edit is listening for music under the speech...")

    def _with_speech(self, plan: Plan, placeholders: dict, then) -> None:
        """Enhance Speech inside Complete Edit and the Vidu chat (the owner's decision 83: on talk, never on
        recitation): the talk clips the plan cleans with the Talk chain (craft_steps.enhance_targets) get their
        enhanced sound rendered in the background (speech_enhance.find_speech) and switched in right after their
        cleanup step (speech_enhance.speech_steps), so it goes in with the edit as ONE undo step - in a Short's new
        sequence too. Then ``then(clips, note)``; at once (no job) for a plan with no talk to clean or no speech
        model on this PC. A failure keeps the Talk chain and says why."""
        import copy
        import craft_steps
        import speech_enhance
        from project import clone_data
        window = self.window
        ticked = default_ticks(plan)
        steps = [copy.deepcopy(plan.steps[index]) for index in ticked]
        # The project the plan was checked on (plan_base): a Short's new sequence, and recitation the guard found
        # and protects inside the plan's undo step - such a clip is never enhanced.
        base = auto_plan.plan_base(window.editor.project, plan.goal) if ticked else window.editor.project
        if not craft_steps.enhance_targets(base, steps):
            then(0, "")
            return
        data_dir = getattr(window, "data_dir", None)
        if not speech_enhance.ready(data_dir):
            then(0, speech_enhance.SPEECH_NOT_READY)
            return
        snapshot = clone_data(base)
        fallback = Path(data_dir) / "enhanced speech"

        def work(cancel, progress):
            return speech_enhance.find_speech(snapshot, data_dir, steps, fallback_folder=fallback,
                                              cancel_event=cancel, progress=progress)

        def done(found):
            then(*speech_enhance.speech_steps(auto_plan.plan_base(window.editor.project, plan.goal), plan.steps,
                                              found, snapshot, placeholders, default_ticks(plan),
                                              derived=plan.goal in auto_plan.DERIVED_GOALS))

        def failed(message):
            then(0, f"Enhance Speech did not run ({message}). The Talk chain cleaned the voice.")
        self._start(work, done, failed, "Auto Edit is cleaning the voice with Enhance Speech...")

    def _say_speech(self, applied: bool, count: int, note: str) -> None:
        """Add what Enhance Speech did (_with_speech) to the status bar's sentence about the edit."""
        if note and (applied or not count):
            bar = self.window.statusBar()
            bar.showMessage(f"{bar.currentMessage()} {note}".strip())

    def _say_music(self, applied: bool, count: int, note: str) -> None:
        """Add what happened to the music (_with_music) to the status bar's sentence about the edit."""
        said = [MUSIC_REMOVED.format(count=count)] if applied and count else []
        said += [note] if note else []
        if said:
            bar = self.window.statusBar()
            bar.showMessage(" ".join([bar.currentMessage(), *said]).strip())

    def _start(self, work, done, failed, message: str) -> None:
        """Run ``work`` on a worker thread; ``done(result)`` or ``failed(message)`` runs once the job has finished
        (self.job is clear again), so a step can start the next one (Complete Edit's chain)."""
        window = self.window
        job = self.job = Job(work, window)
        window.statusBar().showMessage(message)
        self.busy_strip().start(message)
        outcome: dict = {}
        job.succeeded.connect(lambda result: outcome.setdefault("result", result))
        job.failed.connect(lambda text: outcome.setdefault("error", text))
        job.cancelled.connect(lambda: outcome.setdefault("cancelled", True))

        def finished():
            if self.job is job:
                self.job = None
                self.busy_strip().finish()
            job.deleteLater()
            self.show_video_mode()  # What this video has spent so far.
            note, self._budget_note = self._budget_note, ""
            if note and "result" not in outcome:
                window.statusBar().showMessage(note)  # Stopped at the budget: not a model failure.
                return
            if "result" in outcome:
                done(outcome["result"])
            elif "error" in outcome:
                failed(outcome["error"])
            elif "cancelled" in outcome:
                window.statusBar().showMessage("Auto Edit stopped; the project was not changed.")
        job.finished.connect(finished)
        job.start()

    def busy_strip(self) -> BusyStrip:
        """The working line, made once and kept at the start of the status bar's permanent area (a temporary
        status message never hides it)."""
        if self._busy is None:
            self._busy = BusyStrip()
            self._busy.cancelRequested.connect(self.cancel_job)
            self._reports.changed.connect(self._busy.report)
            self.window.statusBar().insertPermanentWidget(0, self._busy)
        return self._busy

    def cancel_job(self) -> None:
        """Cancel the running Auto Edit step (the local model's request is closed at once). A Complete Edit the
        owner stops is marked cancelled in the journal: it is not offered again at the next start."""
        if self.job is not None:
            self.job.cancel()
            self.busy_strip().stopping()
            job, self._complete_job = self._complete_job, None
            if job is not None:
                try:
                    self.journal.finish_job(job.id, "cancelled", note="Stopped by you.")
                except DB_ERRORS:
                    pass

    # ----------------------------------------------------------------------------- review and apply
    def _wire_revision(self, dialog, provider, placeholders: dict, state: dict) -> None:
        """Revisions in words go back to the model (through Vidu's runtime when Vidu is there)."""
        window = self.window

        def revise(text):
            if provider is None:
                dialog.revision_done()
                window.statusBar().showMessage("Revisions in words need a model: Auto Edit > Model Settings.")
                return
            previous = json.dumps({"summary": dialog.plan.summary, "steps": [
                {"cmd": step.cmd, "args": step.args, "reason": step.reason} for step in dialog.plan.steps]},
                ensure_ascii=False)
            extra = (f"The previous plan was:\n{previous}\nThe editor asked for this change: {text}\nReturn the "
                     "whole revised plan.")
            info = PROVIDERS.get(getattr(provider, "id", ""))
            work = self._planning_work(dialog.plan.goal, provider, info, placeholders, extra=extra)

            asked = (dialog.revision.text().strip(), list(dialog.revision_notes()))
            if not state.get("kept_first"):  # The plan before the first revision is revision 1 of the A/B.
                self._keep_revision(dialog.plan, state)
                state["kept_first"] = True

            def revised(result):
                new_plan, trace = self._planned(result, placeholders)
                state["trace"] = trace or state.get("trace")
                dialog.set_plan(new_plan)
                dialog.revision_done()
                self._keep_revision(new_plan, state, words=asked[0], notes=asked[1])

            def failed(message):
                dialog.revision_done()
                window._error("Auto Edit", f"The plan could not be revised: {message}")
            self._start(work, revised, failed, "Auto Edit is revising the plan...")
        dialog.reviseRequested.connect(revise)
        dialog.compareRequested.connect(self.compare_revisions)

    def _keep_revision(self, plan: Plan, state: dict, *, words: str = "", notes=()) -> None:
        """Timestamped revision notes (plan v2 B5, row 4): a revision of the plan is kept for A/B
        (ab_compare.RevisionStore) and the owner's words and notes that asked for it go into the feedback history
        the next rounds read. A disk error loses only this record, never the revision itself."""
        from ab_compare import RevisionStore
        project = self.window.editor.project
        findings = [str(text) for text in (getattr(state.get("trace"), "findings", None) or {})]
        try:
            RevisionStore(self.window.data_dir).keep(project.id, plan, words=words, notes=notes, findings=findings)
            if words or notes:
                self.feedback_history().add(project.id, plan.goal, notes, words=words,
                                            sequence=project.sequence_name, revision=self.window.editor.revision)
        except (OSError, ValueError, TypeError):
            pass

    def compare_revisions(self) -> None:
        """Compare Revisions (A/B)... in the review window: the kept revisions of this project's plan, two at a
        time, blind (ab_compare.show_revisions)."""
        from ab_compare import show_revisions
        self._revisions_dialog = show_revisions(self.window, self.window.editor.project.id)

    def apply_now(self, plan: Plan, provider, placeholders: dict, *, trace=None) -> bool:
        """A finished plan, applied at once (the owner's decisions P18, Q5: no approval step before an AI edit):
        the proposals Auto Edit is sure enough of (default_ticks), after a recovery checkpoint (_apply). The plan
        is kept as the draft, so 4 Review can still show it; when no proposal is sure enough nothing is applied
        and the status bar says so. Nothing modal opens either way."""
        window = self.window
        if not plan.valid_steps():
            window.statusBar().showMessage(nothing_changed(plan, window.editor.project))
            return False
        self._store_draft(plan.goal, plan, trace, provider, placeholders)
        chosen = default_ticks(plan)
        # Cutroom's own fixes (a fade at every cut, the Brand Kit) serve the plan's steps: alone they are no edit.
        if not any(not getattr(plan.steps[index], "own_fix", False) for index in chosen):
            window.statusBar().showMessage(
                f"Auto Edit applied nothing: none of its {len(plan.valid_steps())} proposal(s) is sure enough to "
                "apply by itself. 4 Review in the Auto Edit panel shows them; tick the ones you want, then 5 Apply.")
            return False
        if self._apply(plan, chosen, placeholders, trace):
            self.draft = None
            return True
        return False

    def _apply(self, plan: Plan, chosen: list[int], placeholders: dict, trace, *, by_owner: bool = False) -> bool:
        """Save a recovery checkpoint of the whole project, then apply the chosen proposals as one undo step (in
        the open sequence, or a new one for a derived goal: auto_plan.apply_plan), then the bookkeeping: tools
        leave trial mode, the learning record, the confidence strip, the run's applied steps, What Changed and Why,
        the status sentence, Vidu's announcement. Without a checkpoint nothing is applied; a plan that is refused
        leaves its checkpoint out (nothing changed)."""
        window = self.window
        title = GOALS.get(plan.goal, (plan.goal,))[0]
        try:
            checkpoint = self.checkpoints.save(window.editor.project,
                                               f"Before Auto Edit: {title} ({time.strftime('%H:%M')})")
        except (OSError, ValueError) as error:
            window._error("Auto Edit", f"Auto Edit could not save its recovery checkpoint, so it changed nothing: "
                                       f"{error}")
            return False
        revision = window.editor.revision
        from project import clone_data
        before = clone_data(window.editor.project)  # For the changes overlay (plan v2 B5, row 3).
        try:
            name = auto_plan.apply_plan(window.editor, plan, chosen, placeholders=placeholders)
        except ValueError as error:
            name, refused = "", str(error)
        else:
            refused = ""
        if refused or window.editor.revision == revision:
            try:
                self.checkpoints.discard(checkpoint)  # Nothing changed: nothing to come back to.
            except (OSError, ValueError):
                pass
            if refused:
                window._error("Auto Edit", refused)
            else:
                window.statusBar().showMessage("Auto Edit's proposals changed nothing in this sequence.")
            return False
        self.tools.trust({plan.steps[index].cmd for index in chosen})
        run = self._record(plan, chosen, name, trace, by_owner=by_owner)
        self._last_applied = (name, plan.goal, run)
        self.last_change = (plan, list(chosen), name)
        self.strips[name] = auto_plan.spans(plan, chosen, window.editor.project)
        window.timeline.set_confidence_spans(name, self.strips[name])
        self._show_changes(before, plan, chosen, trace, name)
        window._refresh()
        window.statusBar().showMessage(_applied_sentence(len(chosen), name, plan.goal in auto_plan.DERIVED_GOALS))
        vidu = self._vidu()
        if vidu is not None:
            vidu.record_applied(trace, chosen)
            vidu.after_review()
        return True

    def _show_changes(self, before, plan: Plan, chosen: list[int], trace, name: str) -> None:
        """The changes overlay (plan v2 B5, row 3): what this AI edit added, removed or changed, with each plan
        step's reason and the critic's open notes, on the timeline (window.ai_changes). A derived sequence is all
        new: every clip in it counts as added. The overlay never stops an applied edit."""
        presenter = getattr(self.window, "ai_changes", None)
        if not callable(presenter):
            return
        after = self.window.editor.project
        try:
            if getattr(before, "sequence_name", None) != getattr(after, "sequence_name", None):
                from project import clone_data
                before = clone_data(after)
                before.clips, before.markers = [], []
            presenter().record(before, after, plan, chosen, trace, name)
        except (AttributeError, KeyError, TypeError, ValueError):
            pass

    def what_changed(self) -> None:
        """Auto Edit > What Changed and Why...: the latest AI edit's proposals with their reasons and how sure Auto
        Edit was, ticked where applied - a read-only list beside the work (non-modal; Vidu's Why tab has the whole
        run)."""
        from auto_edit_ui import PlanReviewDialog
        if self.last_change is None:
            self.window.statusBar().showMessage("Auto Edit has not changed anything since Cutroom started.")
            return
        plan, applied, name = self.last_change
        dialog = self._changes = PlanReviewDialog(plan, self.window, mode="after")
        dialog.set_ticked(applied)
        dialog.setWindowTitle(f"Auto Edit - What Changed and Why ({name})")
        dialog.show()  # Never exec(): the owner keeps working while it is open.
        dialog.raise_()

    def _record(self, plan: Plan, chosen: list[int], name: str, trace, *, by_owner: bool = False) -> str:
        """The learning record of an applied plan; returns the plan's run id, which its followups carry.
        ``by_owner``: the owner ticked the proposals (4 Review); otherwise Cutroom's own threshold chose them and
        the record says so, so what was "not kept" never teaches anything (architecture audit, 17 Nov 2026)."""
        project = self.window.editor.project
        try:
            return self.learning.record_plan(plan, chosen, project=project.name, project_id=project.id,
                                             sequence=name, run=getattr(trace, "id", ""),
                                             chosen_by="owner" if by_owner else "cutroom")
        except OSError:
            return getattr(trace, "id", "") or ""

    # ----------------------------------------------------------------------------- Vidu's steps (step 10)
    def step(self, key: str, goal: str) -> None:
        """The Auto Edit panel's numbered steps."""
        actions = {"analyze": self.analyze, "plan": self.plan_draft, "check": self.check_draft,
                   "review": self.review_draft, "apply": self.apply_draft}
        if key in actions:
            actions[key](goal)

    def analyze(self, goal: str, then=None) -> None:
        """1 Analyze: the speech and pauses of the talk clips and, for goals that read the words, offline
        transcripts (with word timings) of talk clips that have none, when Whisper is installed."""
        from vidu import AGENT_NAME
        window = self.window
        if goal not in GOALS or not self._ready():
            return
        project = window.editor.project
        talks = {}
        for clip in project.clips:
            source = project.source(clip.source_id)
            if (not clip.is_group and source.has_audio and source.media_type in ("Video", "Audio")
                    and Path(source.path).is_file()):
                talks[source.id] = source
        if not talks:
            window.statusBar().showMessage("There is no talk clip with sound on the timeline.")
            if then is not None:
                then()
            return
        import transcription
        models = []
        if transcribes(goal) and any(not source.transcript_words for source in talks.values()):
            models = transcription.available_models(window.data_dir) if transcription.has_whisper_filter() else []
        missing = [source for source in talks.values() if not source.transcript_words] if models else []
        max_chars = 42
        vidu = self._vidu()
        if vidu is not None:
            line = next((rule for rule in vidu.data.rules.effective(goal=goal)
                         if rule.action.get("check") == "caption_lines"), None)
            max_chars = int(line.action.get("max_chars", 42)) if line is not None else 42
        revision = window.editor.revision
        sources = list(talks.values())

        def work(cancel, progress):
            import planner
            speech = {source.path: planner.speech_segments(source.path, cancel) for source in sources}
            made = {}
            for number, source in enumerate(missing):
                progress(round(100 * number / max(1, len(missing))))
                words = transcription.transcribe(source.path, models[0], language="auto", cancel_event=cancel,
                                                 max_len=1)
                made[source.id] = (transcription.group_words(words, max_chars=max_chars), words)
            return speech, made

        def done(result):
            speech, made = result
            self.analysis = {"speech": speech, "goal": goal}
            added = 0
            if made and revision == window.editor.revision:
                for source_id, (cues, words) in made.items():
                    if cues and window._edit(lambda source_id=source_id, cues=cues, words=words:
                                             window.editor.set_source_transcript(source_id, cues, words)):
                        added += 1
            pauses = sum(max(0, len(segments) - 1) for segments in speech.values())
            unread = goal in NEEDS_WORDS and not models and any(not s.transcript_words for s in sources)
            window.statusBar().showMessage(
                f"{AGENT_NAME} analyzed {len(sources)} talk clip(s): {pauses} pause(s)"
                + (f"; {added} transcript(s) made offline" if added else "")
                + ("; no transcript and Whisper is not installed, so the plan reads no words" if unread else "") + ".")
            if then is not None:
                then()

        self._start(work, done, lambda message: window._error("Auto Edit", message),
                    f"{AGENT_NAME} is analyzing the talk" + (" and transcribing it offline..." if missing else "..."))

    def _store_draft(self, goal, plan, trace, provider, placeholders) -> dict:
        self.draft = {"goal": goal, "plan": plan, "trace": trace, "provider": provider, "placeholders": placeholders,
                      "ticked": None}
        return self.draft

    def plan_draft(self, goal: str, then=None) -> None:
        """2 Plan: the plan made, checked and fixed (no review yet); ``then(draft)`` continues (Complete Edit)."""
        from vidu import AGENT_NAME
        window = self.window
        if goal not in GOALS or not self._ready():
            return
        chosen = self._provider()
        if chosen is None:
            return
        provider, info = chosen
        placeholders = self.placeholders()

        def finish(plan, trace):
            draft = self._store_draft(goal, plan, trace, provider, placeholders)
            valid, failed = len(plan.valid_steps()), sum(1 for step in plan.steps if step.error)
            window.statusBar().showMessage(f"{AGENT_NAME}'s plan is ready: {valid} proposal(s)"
                                           + (f", {failed} did not pass the checks" if failed else "")
                                           + ". 3 Check, 4 Review or 5 Apply.")
            if then is not None:
                then(draft)

        def done(result):
            finish(*self._planned(result, placeholders))

        def fallback():
            self.rules(placeholders, then=lambda plan, trace: finish(plan, trace))
        work = self._planning_work(goal, provider, info, placeholders)
        who = f"{AGENT_NAME}'s team" if work.team else AGENT_NAME
        self._start(work, done,
                    lambda message: self._plan_failed(
                        goal, info, message, fallback, team=work.team,
                        retry=(lambda: self.plan_draft(goal, then)) if work.retryable else None, busy=work.busy),
                    f"{self.route_note} {who} is planning \"{GOALS[goal][0]}\" with {info.title}...".strip())

    def check_draft(self, _goal: str = "") -> None:
        """3 Check: the plan checked again against the project and the rules as they are now (no model)."""
        from vidu import AGENT_NAME, text
        window = self.window
        draft = self.draft
        if draft is None:
            window.statusBar().showMessage(text("no_plan_yet"))
            return
        plan = draft["plan"]
        project = auto_plan.plan_base(window.editor.project, plan.goal)  # A Short: as its new sequence will start.
        for step in plan.steps:
            step.error = ""
        problems = []
        vidu = self._vidu()
        if vidu is None:
            auto_plan.dry_run(project, plan.steps, draft["placeholders"], derived=plan.goal in auto_plan.DERIVED_GOALS)
        else:
            import time as _time
            import agent_runtime
            ctx = vidu.context(plan.goal, draft["placeholders"], self.tools.known(), project=project)
            check_ctx = agent_runtime._check_context(project, ctx, plan.goal)
            started = _time.monotonic()
            result, judged = agent_runtime.validate_steps(project, plan.steps, ctx, check_ctx)
            problems = agent_runtime.critic(project, result, ctx, check_ctx)
            trace = draft["trace"]
            if trace is not None:
                trace._t0 = trace._t0 or started
                trace.add("observe", "Checked again (3 Check)", started, _time.monotonic,
                          observations=[finding.text for finding in problems[:30]],
                          rules=sorted({finding.rule_id for finding in problems}
                                       | {rule_id for ids in judged.values() for rule_id in ids}))
                trace.found(problems)
                vidu.traces.update(trace)
                vidu.refresh()
        failed = sum(1 for step in plan.steps if step.error)
        window.statusBar().showMessage(
            f"{AGENT_NAME} checked the plan: {len(plan.steps) - failed} proposal(s) pass, {failed} do not"
            + (f"; {len(problems)} rule problem(s) - {problems[0].text}" if problems else "") + ".")

    def review_draft(self, _goal: str = "") -> None:
        """4 Review: the proposals least certain first; OK keeps the ticks for 5 Apply. A tool the owner chooses (a
        plan with no proposal sure enough to apply by itself waits here), never a gate before an AI edit."""
        from auto_edit_ui import PlanReviewDialog
        from vidu import text
        window = self.window
        draft = self.draft
        if draft is None:
            window.statusBar().showMessage(text("no_plan_yet"))
            return
        playhead = getattr(window, "playhead_ms", None)
        dialog = self._dialog = PlanReviewDialog(draft["plan"], window, mode="keep",
                                                 playhead=playhead if callable(playhead) else None)
        if draft["ticked"] is not None:
            dialog.set_ticked(draft["ticked"])
        state = {"trace": draft["trace"]}
        self._wire_revision(dialog, draft["provider"], draft["placeholders"], state)
        if dialog.exec():
            draft.update(plan=dialog.plan, ticked=dialog.accepted_indexes(), trace=state["trace"])
            where = ("into a new sequence" if dialog.plan.goal in auto_plan.DERIVED_GOALS
                     else "to this sequence")
            window.statusBar().showMessage(f"{len(draft['ticked'])} proposal(s) ticked. 5 Apply applies them {where} "
                                           "(one undo).")

    def apply_draft(self, _goal: str = "") -> None:
        """5 Apply: the reviewed ticks (or the ones the review would start with), after a recovery checkpoint, to
        the open sequence (a new one for a derived goal)."""
        from vidu import text
        draft = self.draft
        if draft is None:
            self.window.statusBar().showMessage(text("no_plan_yet"))
            return
        by_owner = draft["ticked"] is not None  # The owner ticked in 4 Review: a real choice to learn from.
        chosen = draft["ticked"] if by_owner else default_ticks(draft["plan"])
        if self._apply(draft["plan"], chosen, draft["placeholders"], draft["trace"], by_owner=by_owner):
            self.draft = None

    def complete_edit(self, goal: str, *, words: str | None = None, engine: str = "") -> None:
        """Complete Edit (owner's request 73): analyze, plan (checked and fixed by the runtime), check again, then
        apply directly (apply_now: a recovery checkpoint, one undo step, a status sentence - no review before or
        after it). It asks at the start, every time (the owner's decision P12; after the AI-for-this-video question
        when that one is asked): Preview First (the edit waits on the timeline for the owner to look) or Direct
        Final Export (the same edit and checkpoint, then the window's export_direct: the X9 starting values and the
        export audit; the project stays open, editable and saved). An edit that applied nothing is not exported.
        Every stage runs through the job journal (COMPLETE_STAGES; edit_journal.py): a crash or a close leaves a job
        that Resume Complete Edit... continues.
        ``words`` (the Vidu chat, decision 70): no start question at all - see _chat_edit."""
        import auto_edit_ui
        if goal not in GOALS or not self._ready():
            return
        if words is not None:
            self._chat_edit(goal, words, engine)
            return
        video = self.video_mode()  # Asked before the analysis, not in the middle of the chain.
        if video is None:
            return
        # Once, before the chain: Ollama on the graphics card instead of Cutroom's model on the processor; else the
        # graphics-card version of Cutroom's own model (then Complete Edit starts again after the switch).
        if self.offer_ollama(mode=video[0]) is None and (
                (self.settings.routed_choice("plan", video[0]) or {}).get("provider") == "local" and self.offer_card()):
            return
        # R46: what will run, its time and its AI, in the same start question (approved once, never mid-chain).
        summary = None if self.summary_choice.hidden("complete_edit") else self.complete_summary(goal, video[0])
        # The instruction line: optional; its default is the owner's last words for this kind of video, and an empty
        # line lets Cutroom choose the style from the video (edit_brief.auto_sentence says which).
        import edit_brief
        kind = edit_brief.quick_kind(self.window.editor.project)
        memory = edit_brief.InstructionMemory(self.window.data_dir)
        taught = self._taught_styles()
        finish = auto_edit_ui.ask_finish_choice(
            self.window, summary, hide=lambda: self.summary_choice.hide("complete_edit"),
            start={"words": memory.get(kind), "auto": edit_brief.auto_sentence(kind),
                   "taught": taught.quick_choices() if taught is not None else []})
        if finish is not None:
            memory.remember(kind, getattr(finish, "instruction", ""))
        if finish is None:
            self.window.statusBar().showMessage("Complete Edit did not start: choose Preview First or Direct Final "
                                                "Export.")
            return
        self._continue_complete(goal, video, str(finish), getattr(finish, "instruction", ""), taught)

    def _chat_edit(self, goal: str, words: str, engine: str) -> None:
        """Complete Edit from the Vidu chat, with no question to the owner (decision 70: Vidu asks the model, not
        him). The AI he chose in the chat answers the video's mode: a model on this PC -> Local, Claude (CLI) ->
        Paid at $0 (vidu_decide.mode_for_engine; no API-key AI is offered there). Preview or Export: from his words
        by rules; words that may mean either go to the model (on a worker); otherwise Preview."""
        import edit_brief
        import vidu_decide
        from vidu import AGENT_NAME
        window = self.window
        project = window.editor.project
        record = self.ledger.read(project.id)
        mode = (vidu_decide.mode_for_engine(engine) or ("local", 0.0))[0]
        budget = float(record["budget_usd"] or 0.0) if record["mode"] == mode else 0.0
        if record["mode"] != mode:
            self.ledger.set_mode(project.id, mode, budget, name=project.name)
            self.show_video_mode()
        video = (mode, budget)
        kind = edit_brief.quick_kind(project)
        edit_brief.InstructionMemory(window.data_dir).remember(kind, words)
        taught = self._taught_styles()

        def go(finish: str, why: str = "") -> None:
            title = "Preview First" if finish == "preview" else "Direct Final Export"
            window.statusBar().showMessage(f"{AGENT_NAME} chose {title}" + (f": {why}" if why else "."))
            self._continue_complete(goal, video, finish, words, taught)
        plain = vidu_decide.finish_from_rules(words)
        if plain:
            go(plain, "your words say so.")
            return
        choice = self.settings.routed_choice("plan", mode) or self.settings.choice("plan")
        if not vidu_decide.needs_model(words) or choice["provider"] == "local":
            go(vidu_decide.DEFAULT_FINISH, "nothing was said about the finish, so the edit waits for you to look.")
            return
        if PROVIDERS[choice["provider"]].leaves_pc and not self._consent(choice["provider"]):
            go(vidu_decide.DEFAULT_FINISH, "the AI was not asked (no consent), so the edit waits for you to look.")
            return
        provider = self.settings.provider("plan", choice)

        def work(cancel, _progress):
            return vidu_decide.ask_finish(provider, words, cancel_event=cancel)
        self._start(work, lambda found: go(*found),
                    lambda message: go(vidu_decide.DEFAULT_FINISH, f"the AI could not be asked ({message[:120]})."),
                    f"{AGENT_NAME} is asking the AI whether to export at once or let you look first...")

    def _continue_complete(self, goal: str, video, finish: str, words: str, taught) -> None:
        """Complete Edit after its start (the question's answers, or the chat's): the words read, the goal they
        name, then the job."""
        import edit_brief
        self._goal_note = ""
        # The owner's words in the start question (edit_brief: rules first; the model reads only the rest, later).
        self._instruction = edit_brief.parse_instruction(words or "")
        if taught is not None:  # A style he taught Cutroom, named in the words (style_teacher).
            self._instruction.taught = taught.match(self._instruction.text) or ""
        said = edit_brief.describe(self._instruction)
        if self._instruction.goal in GOALS and self._instruction.goal != goal:
            goal = self._instruction.goal  # The words name the goal: they win over the list's choice.
        if said:
            self._goal_note = said
            self.window.statusBar().showMessage(said)
        if goal in TALK_GOALS and not self._instruction.goal:  # Little or no talk: polished instead (14 November).
            self._choose_goal(goal, lambda chosen: self._start_complete(chosen, video, finish))
            return
        self._start_complete(goal, video, finish)

    def complete_summary(self, goal: str, mode: str):
        """Complete Edit's summary before it starts (R46; job_estimate.JobSummary): the talk's pauses, the offline
        transcript of the talk clips that have none (when Whisper is installed), the plan - by the provider the
        video's mode routes it to, one planner or the team - the check and the edit, and Direct Final Export's video
        file; the time of each from this PC's measures, else rough rules; the AI: free on this PC, or the paid
        requests' estimate beside what is left of the video's budget. None when it cannot be worked out (the
        question is then asked without it)."""
        import agent_runtime
        import job_estimate
        window = self.window
        project = window.editor.project
        try:
            talks = talk_sources(project)
            talk_ms = sum(max(0, int(source.duration_ms or 0)) for source in talks)
            missing = [source for source in talks if not source.transcript_words] if transcribes(goal) else []
            model = ""
            if missing:
                import transcription
                models = transcription.available_models(window.data_dir) if transcription.has_whisper_filter() else []
                model = str(models[0]) if models else ""
            transcribe_ms = sum(max(0, int(source.duration_ms or 0)) for source in missing) if model else 0
            choice = self.settings.routed_choice("plan", mode) or self.settings.choice("plan")
            info = PROVIDERS[choice["provider"]]
            team = self.team_on()
            words, _counted = job_estimate.transcript_tokens(
                [cue[2] for source in talks for cue in source.transcript], talk_ms)
            record = self.ledger.read(project.id)
            choices = {"plan": choice}
            if team:
                for name in ("director", *agent_runtime.PLANNERS):
                    choices[f"{ROLE_TASK}{name}"] = self.settings.routed_choice(f"{ROLE_TASK}{name}", mode)
            requests = job_estimate.paid_requests(
                choices, team=team, prompt=job_estimate.prompt_tokens(record.get("requests"), words), words=words,
                paid=lambda provider_id: PROVIDERS[provider_id].leaves_pc)
            tries = agent_runtime.limits_for(requests[0][0]).fix_rounds + 1 if requests else 1
            title = f"{info.title}, model {choice['model']}" if choice.get("model") else info.title
            ai, paid = job_estimate.ai_words(requests, tries=tries, local_title=title,
                                             titles={key: item.title for key, item in PROVIDERS.items()},
                                             spent=record["spent_usd"], budget=record["budget_usd"])
            return job_estimate.complete_edit_summary(
                self.speeds, talk_ms=talk_ms, transcribe_ms=transcribe_ms, whisper_model=model, plan_title=title,
                plan_key_=plan_key(choice["provider"], choice.get("model", ""), team),
                plan_rough_s=job_estimate.rough_plan(choice["provider"], info.leaves_pc, team), team=team,
                timeline_ms=project.duration_ms, ai=ai, paid=paid)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
            return None

    def _choose_goal(self, goal: str, then) -> None:
        """Complete Edit's goal for this video: a talk goal (TALK_GOALS) stays when the video has talk; with little
        or none (talk_share under TALK_MIN_SHARE; no sound at all is no talk) it becomes Polish (PICTURE_GOAL), and
        the status line says which and why (_goal_note). The speech map is measured on a worker (it is cached, so the
        analysis then reads it at once); a measure that cannot tell keeps the goal."""
        window = self.window
        project = window.editor.project

        def chosen(share):
            if share is not None and share < TALK_MIN_SHARE:
                self._goal_note = " ".join(part for part in (picture_goal_note(share), self._goal_note) if part)
                window.statusBar().showMessage(self._goal_note)
                then(PICTURE_GOAL)
            else:
                then(goal)
        if not talk_sources(project):
            chosen(0.0)
            return
        from project import clone_data
        snapshot = clone_data(project)

        def work(cancel, _progress):
            return talk_share(snapshot, cancel_event=cancel)
        self._start(work, chosen, lambda _message: chosen(None), "Complete Edit is listening for talk in the video...")

    def _start_complete(self, goal: str, video, finish: str) -> None:
        """Complete Edit's job in the journal for ``goal``, then its first stages (_complete_analysis)."""
        project = self.window.editor.project
        try:
            job = self.journal.start_job(project_id=project.id, project_name=project.name,
                                         project_path=str(self.window.project_path or ""), goal=goal, mode=video[0],
                                         finish=finish, stages=COMPLETE_STAGES)
        except DB_ERRORS as error:
            self.window._error("Complete Edit", f"Complete Edit could not start: its journal could not be written "
                                                f"({error}).")
            return
        words = getattr(self._instruction, "to_dict", None)
        if words is not None and self._instruction.text:  # Kept with the job: a resumed edit plans with them too.
            try:
                self.journal.save_text(job.id, INSTRUCTION_FILE, json.dumps(words(), ensure_ascii=False))
            except (OSError, *DB_ERRORS):
                pass
        self._complete_analysis(job)

    def _saved_instruction(self, job):
        """The owner's words a Complete Edit job started with (INSTRUCTION_FILE in its journal folder), or None."""
        import edit_brief
        try:
            text = self.journal.text(job.id, INSTRUCTION_FILE)
        except (OSError, *DB_ERRORS):
            return None
        if not text:
            return None
        try:
            return edit_brief.Instruction.from_dict(json.loads(text))
        except ValueError:
            return edit_brief.parse_instruction(text)

    # ----------------------------------------------------------------------------- resumable Complete Edit (C1)
    def unfinished_complete_edits(self) -> list:
        """The Complete Edits left unfinished (a crash, a close, a failed stage), the newest first."""
        try:
            return self.journal.unfinished()
        except DB_ERRORS:
            return []

    def resume_complete_edit(self, job=None) -> None:
        """Auto Edit > Resume Complete Edit... (and the start-up offer): the newest unfinished job - or ``job`` -
        with what is done and what is still to do; Resume runs the rest through the same stages (the ones whose
        input is unchanged and whose output is kept are skipped), with the recovery checkpoint and one undo as every
        Complete Edit; Discard removes the job. The job's project must be open: it is opened from its file when the
        job has one, else the owner is asked to open it first."""
        window = self.window
        if job is None:
            jobs = self.unfinished_complete_edits()
            job = jobs[0] if jobs else None
        if job is None:
            window.statusBar().showMessage("No Complete Edit was left unfinished.")
            return
        try:
            stages = self.journal.stages(job.id)
        except DB_ERRORS as error:
            window.statusBar().showMessage(f"The Complete Edit journal could not be read: {error}")
            return
        answer = ask_resume(window, job, stages)
        if answer == "discard":
            try:
                self.journal.discard(job.id)
            except DB_ERRORS as error:
                window.statusBar().showMessage(f"The unfinished Complete Edit could not be removed: {error}")
                return
            window.statusBar().showMessage(f"The unfinished Complete Edit of '{job.project_name}' was discarded.")
            return
        if answer != "resume":
            return
        if self.job is not None:
            window.statusBar().showMessage("Auto Edit is already working; wait for it to finish.")
            return
        if window.editor.project.id != job.project_id:
            if job.project_path and Path(job.project_path).is_file():
                if window.job or not window._confirm_unsaved():
                    return
                window._open_project_path(job.project_path)
            if window.editor.project.id != job.project_id:
                window._error("Resume Complete Edit", f"Open the project '{job.project_name}' first: this Complete "
                                                      "Edit belongs to it. Then choose Auto Edit > Resume Complete "
                                                      "Edit... again.")
                return
        if not self._ready() or self.video_mode() is None:
            return
        self._instruction = self._saved_instruction(job)  # The words the job started with (None: none written).
        self._complete_analysis(job, resumed=True)

    def _caption_max_chars(self, goal: str) -> int:
        """The caption line length of Vidu's "caption_lines" rule for ``goal`` (42 without one)."""
        vidu = self._vidu()
        if vidu is None:
            return 42
        line = next((rule for rule in vidu.data.rules.effective(goal=goal)
                     if rule.action.get("check") == "caption_lines"), None)
        return int(line.action.get("max_chars", 42)) if line is not None else 42

    def _complete_analysis(self, job, *, resumed: bool = False) -> None:
        """Complete Edit's first stages on a worker, each through the journal (run_stage: skipped when its input
        hash is unchanged and its output kept): probe - the speech and pauses of the talk clips - and transcribe -
        offline transcripts, with word timings, of the talk clips that have none when Whisper is installed, window
        by window (transcribe_windows: a resumed job goes on from the next window). Then the plan stage."""
        import transcription
        from vidu import AGENT_NAME
        window = self.window
        goal = job.goal
        project = window.editor.project
        talks = talk_sources(project)
        models = []
        if transcribes(goal) and any(not source.transcript_words for source in talks):
            models = transcription.available_models(window.data_dir) if transcription.has_whisper_filter() else []
        missing = [source for source in talks if not source.transcript_words] if models else []
        model = models[0] if models else None
        # The second, repeat-keeping word pass (his basics, 18 Nov 2026): each take heard on its own, so a sentence
        # said again, a cough or an "aaa" is found in the sound (speech_cleanup.prepare_takes; the edit reads it).
        heard_model = transcription.take_model(window.data_dir) if transcribes(goal) and talks else None
        max_chars = self._caption_max_chars(goal)
        revision = window.editor.revision
        journal, job_id = self.journal, job.id
        probe_hash = hash_of("probe", goal, media_hash(source.path for source in talks))
        transcribe_hash = hash_of("transcribe", media_hash(source.path for source in missing),
                                  media_hash([model] if model else []), "auto", max_chars)
        skipped: list[str] = []
        report = self.report
        self._complete_job = job
        speeds = self.speeds
        talk_min = sum(max(0, int(source.duration_ms or 0)) for source in talks) / 60000
        speech_min = sum(max(0, int(source.duration_ms or 0)) for source in missing) / 60000

        def work(cancel, progress):
            import planner

            def probe():
                began = time.monotonic()
                found = {source.path: planner.speech_segments(source.path, cancel) for source in talks}
                speeds.add("probe", time.monotonic() - began, talk_min)  # This PC's speed (R46's summary).
                return found

            def transcribe():
                began = time.monotonic()
                made = {}
                for number, source in enumerate(missing):
                    progress(round(100 * number / max(1, len(missing))))
                    report(f"Transcribing {Path(source.path).name} offline ({number + 1} of {len(missing)})...")
                    words, _left_out = transcribe_windows(journal, job_id, source.path, model, source.duration_ms,
                                                          transcribe=transcription.transcribe, cancel_event=cancel,
                                                          language="auto", max_len=1)
                    made[source.id] = {"cues": transcription.group_words(words, max_chars=max_chars), "words": words}
                if missing and not resumed:  # A resumed job skipped the windows done before: not a full measure.
                    speeds.add(transcribe_key(model), time.monotonic() - began, speech_min)
                return made
            speech, kept = run_stage(journal, job_id, "probe", probe_hash, probe)
            if kept:
                skipped.append("probe")
            made, kept = run_stage(journal, job_id, "transcribe", transcribe_hash, transcribe)
            if kept:
                skipped.append("transcribe")
            # A transcript the media had already (an earlier run, the library) is fitted to the sound too, so its
            # pauses can be cut (18 Nov 2026: IMG_7233's stored words covered its pauses; 0.8 s of 14 s was cut).
            fitted = {}
            for source in talks:
                if source.id not in made and source.transcript_words:
                    try:
                        words = transcription.fit_to_sound(source.path, source.transcript_words,
                                                           int(source.duration_ms or 0), cancel)
                    except Exception as error:  # noqa: BLE001 - the words stay as they were
                        if getattr(cancel, "is_set", lambda: False)():
                            raise
                        logging.getLogger("cutroom").info("The words were not fitted to the sound: %s", error)
                        continue
                    if words != [list(item) for item in source.transcript_words]:
                        fitted[source.id] = words
            heard = [source.path for source in talks if source.id in made or source.transcript_words]
            if heard_model is not None and heard:
                import speech_cleanup
                report(f"Listening to each take on its own ({Path(heard_model).name}): sentences said again, "
                       "coughs and fillers...")
                speech_cleanup.prepare_takes(None, heard_model, cancel_event=cancel, progress=progress, paths=heard)
            return speech, made, fitted

        def done(result):
            speech, made, fitted = result
            self.analysis = {"speech": speech, "goal": goal}
            added = 0
            if made and revision == window.editor.revision:
                for source_id, item in made.items():
                    try:
                        source = window.editor.project.source(source_id)
                    except (ValueError, KeyError):
                        continue  # Removed by the owner since (a resumed job).
                    if item["cues"] and not source.transcript_words and window._edit(
                            lambda source_id=source_id, item=item:
                            window.editor.set_source_transcript(source_id, item["cues"], item["words"])):
                        added += 1
            if fitted and revision == window.editor.revision:
                for source_id, words in fitted.items():
                    try:
                        source = window.editor.project.source(source_id)
                    except (ValueError, KeyError):
                        continue
                    window._edit(lambda source_id=source_id, cues=source.transcript, words=words:
                                 window.editor.set_source_transcript(source_id, cues, words))
            pauses = sum(max(0, len(segments) - 1) for segments in speech.values())
            unread = goal in NEEDS_WORDS and not models and any(not source.transcript_words for source in talks)
            window.statusBar().showMessage(
                f"{AGENT_NAME} analyzed {len(talks)} talk clip(s): {pauses} pause(s)"
                + (f"; {added} transcript(s) made offline" if added else "")
                + ("; no transcript and Whisper is not installed, so the plan reads no words" if unread else "")
                + (f" (kept from the earlier run: {_stage_names(skipped)})" if skipped else "") + ".")
            self._complete_plan(job, skipped)

        def failed(message):
            self._complete_job = None
            window._error("Complete Edit", message)
        doing = "resuming" if resumed else "analyzing"
        self._start(work, done, failed,
                    f"{AGENT_NAME} is {doing} the talk" + (" and transcribing it offline..." if missing else "..."))

    def _complete_plan(self, job, skipped: list) -> None:
        """Complete Edit's plan stage: the model's plan through Vidu's runtime (_planning_work), the provider wrapped
        so its full read prompt is saved beside the job (RecordingProvider); skipped when the journal holds a plan
        for the same goal, model and project as it is now. A failure asks as Plan does (Try Again, Use the Rules for
        "Clean a talk", Cancel); the job stays unfinished for Resume Complete Edit... until it is discarded."""
        from vidu import AGENT_NAME
        window = self.window
        goal = job.goal
        chosen = self._provider(card=False)  # The graphics-card offer comes at the start, never mid-chain.
        if chosen is None:
            self._complete_job = None
            window.statusBar().showMessage("Complete Edit stopped before its plan; Auto Edit > Resume Complete "
                                           "Edit... continues it.")
            return
        provider, info = chosen
        placeholders = self.placeholders()
        journal, job_id = self.journal, job.id
        self._complete_job = job  # Set again: Try Again comes back here after a failure cleared it.
        import edit_brief
        instruction = self._instruction or edit_brief.Instruction()
        words = (instruction.text,) if instruction.text else ()  # Other words: another plan.
        plan_hash = hash_of("plan", goal, getattr(provider, "id", ""), getattr(provider, "model", ""),
                            self.team_on(), project_hash(window.editor.project), *words)

        def finish(plan, trace):
            try:
                journal.finish_stage(job_id, "plan", {"plan": plan.to_dict(), "trace": getattr(trace, "id", ""),
                                                      "prompt": PROMPT_FILE})
            except DB_ERRORS as error:
                window.statusBar().showMessage(f"The Complete Edit journal could not be written: {error}")
            self._complete_check(job, plan, trace, provider, placeholders, skipped)

        try:
            if journal.can_skip(job_id, "plan", plan_hash):
                plan = Plan.from_dict(journal.output(job_id, "plan")["plan"])
                skipped.append("plan")
                self._complete_check(job, plan, None, provider, placeholders, skipped)
                return
            journal.begin_stage(job_id, "plan", plan_hash)
        except DB_ERRORS as error:
            self._complete_job = None
            window._error("Complete Edit", f"Complete Edit stopped: its journal could not be written ({error}).")
            return
        work = self._planning_work(goal, RecordingProvider(provider, journal, job_id), info, placeholders,
                                   instruction=instruction)
        began = time.monotonic()

        def done(result):
            self.speeds.add(plan_key(getattr(provider, "id", ""), getattr(provider, "model", ""), work.team),
                            time.monotonic() - began)
            finish(*self._planned(result, placeholders))

        def failed(message):
            try:
                journal.fail_stage(job_id, "plan", message)
            except DB_ERRORS:
                pass
            self._complete_job = None
            self._plan_failed(goal, info, message, lambda: self.rules(placeholders, then=finish), team=work.team,
                              retry=(lambda: self._complete_plan(job, skipped)) if work.retryable else None,
                              busy=work.busy)
        who = f"{AGENT_NAME}'s team" if work.team else AGENT_NAME
        self._start(work, done, failed,
                    f"{self.route_note} {who} is planning \"{GOALS[goal][0]}\" with {info.title}...".strip())

    def _complete_check(self, job, plan: Plan, trace, provider, placeholders: dict, skipped: list) -> None:
        """Complete Edit's check stage (no model, on the window's thread): the plan checked against the project as
        it is now - auto_plan.dry_run on plan_base, as 3 Check does; a step the runtime refused stays refused - which
        matters on a resume, when the plan came from the journal and the project may have changed since. The
        chapters step goes at the end when the edited talk gives chapters (chapters_step; decision 47). Then the
        apply stage."""
        window = self.window
        journal, job_id = self.journal, job.id
        check_hash = hash_of("check", plan.to_dict(), project_hash(window.editor.project))
        try:
            kept = journal.can_skip(job_id, "check", check_hash)
            if kept:
                plan = Plan.from_dict(journal.output(job_id, "check")["plan"])
                skipped.append("check")
            else:
                journal.begin_stage(job_id, "check", check_hash)
        except DB_ERRORS as error:
            kept = False
            window.statusBar().showMessage(f"The Complete Edit journal could not be written: {error}")
        if not kept:
            auto_plan.dry_run(auto_plan.plan_base(window.editor.project, plan.goal), plan.steps, placeholders,
                              derived=plan.goal in auto_plan.DERIVED_GOALS)
            made = chapters_step(window.editor.project, plan, placeholders)  # Decision 47: chapters by themselves.
            if made is not None:
                plan.steps.append(made)
            try:
                journal.finish_stage(job_id, "check", {"plan": plan.to_dict(),
                                                       "failed": sum(1 for step in plan.steps if step.error)})
            except DB_ERRORS as error:
                window.statusBar().showMessage(f"The Complete Edit journal could not be written: {error}")
        self._complete_apply(job, plan, trace, provider, placeholders, skipped)

    def _complete_apply(self, job, plan: Plan, trace, provider, placeholders: dict, skipped: list,
                        music: tuple | None = None, speech: tuple | None = None) -> None:
        """Complete Edit's apply stage: first Enhance Speech on the talk (_with_speech; ``speech`` is its (clips,
        note) once done) and the music under the speech of an Islamic video (_with_music: its steps join the plan,
        so the same undo step takes them back; ``music`` is its (steps, note) once done), then apply_now (the
        recovery checkpoint, one undo step, the status sentence), never skipped on a resume - it changes the
        project - then the job is finished and, for Direct Final Export, the window's export_direct follows an edit
        that was applied."""
        if speech is None:
            self._with_speech(plan, placeholders, lambda count, note: self._complete_apply(
                job, plan, trace, provider, placeholders, skipped, music, (count, note)))
            return
        if music is None:
            self._with_music(plan, placeholders, lambda count, note: self._complete_apply(
                job, plan, trace, provider, placeholders, skipped, (count, note), speech))
            return
        window = self.window
        journal, job_id = self.journal, job.id
        try:
            journal.begin_stage(job_id, "apply", hash_of("apply", plan.to_dict(), project_hash(window.editor.project)))
        except DB_ERRORS as error:
            window.statusBar().showMessage(f"The Complete Edit journal could not be written: {error}")
        applied = self.apply_now(plan, provider, placeholders, trace=trace)
        self._say_music(applied, *music)
        self._say_speech(applied, *speech)
        name = window.editor.project.sequence_name if applied else ""
        try:
            journal.finish_stage(job_id, "apply", {"applied": bool(applied), "sequence": name})
            journal.finish_job(job_id, "done", note="applied" if applied else "nothing applied")
        except DB_ERRORS as error:
            window.statusBar().showMessage(f"The Complete Edit journal could not be written: {error}")
        self._complete_job = None
        bar = window.statusBar()
        note, self._goal_note = getattr(self, "_goal_note", ""), ""
        if note:  # Which goal was made and why, in front of what it did.
            bar.showMessage(f"{note} {bar.currentMessage()}".strip())
        if skipped:
            bar.showMessage(f"Resumed Complete Edit (kept from the earlier run: {_stage_names(skipped)}). "
                            f"{bar.currentMessage()}".strip())
        if job.finish != "export":
            return
        export = getattr(window, "export_direct", None)
        if applied and export is not None:
            self.export_after_review(lambda: export("Complete Edit"))
        else:
            bar.showMessage(f"{bar.currentMessage()} Nothing was exported: Direct Final Export follows only an edit "
                            "that was applied.".strip())

    REVIEW_POLL_MS = 500

    def export_after_review(self, start) -> None:
        """Run ``start`` (the Direct Final Export) once Claude has finished reviewing the applied edit (the Vidu
        chat's review_loop: it may still move or remove graphics) - never an export of the edit before its review.
        Without a review it starts at once."""
        reviewing = getattr(self._vidu(), "reviewing", None)
        if callable(reviewing) and reviewing():
            QTimer.singleShot(self.REVIEW_POLL_MS, lambda: self.export_after_review(start))
            return
        start()

    def ask_goal(self, complete: bool = False) -> None:
        """Auto Edit > Plan an Edit with AI... (or Vidu: Complete Edit...): choose the goal, then plan."""
        titles = [GOALS[key][0] for key in GOALS]
        heading = "Complete Edit" if complete else "Plan an Edit with AI"
        title, accepted = QInputDialog.getItem(self.window, heading, "Goal:", titles, 0, False)
        if accepted:
            goal = list(GOALS)[titles.index(title)]
            (self.complete_edit if complete else self.plan)(goal)


    # ----------------------------------------------------------------------------- local model (part 2)
    def setup_local(self, *, card: bool = False) -> None:
        """Auto Edit > Set Up Local AI...: the PC check, then the recommended model in one click. ``card``: the
        switch of the installed model to the graphics-card build starts at once (offer_card)."""
        import ai_local
        from ai_local_ui import LocalSetupDialog
        window = self.window

        def show(check):
            current = ai_local.installed()
            dialog = LocalSetupDialog(check, current, window)
            holder = {}

            def install(model_key, build):
                def work(cancel, _progress):
                    return ai_local.install(model_key, build, progress=dialog.report, cancel_event=cancel)
                job = holder["job"] = Job(work, dialog)
                switch = bool(current) and current.get("model_key") == model_key and current.get("build") != build

                def done(_record):
                    if switch:  # The same model on another build: the plan's own choice stays as it is.
                        where = "the graphics card" if build == "vulkan" else "the processor"
                        dialog.finished_install(f"Done. Cutroom's model now runs on {where}. Start the plan again.",
                                                True)
                        return
                    self.settings.choose("plan", "local", model_key)
                    dialog.finished_install(f"Installed {ai_local.MODELS[model_key]['title']}. Auto Edit now plans "
                                            "on this PC; nothing leaves it.", True)
                job.succeeded.connect(done)
                job.failed.connect(lambda message: dialog.finished_install(message, False))
                job.start()
            dialog.installRequested.connect(install)
            dialog.stopRequested.connect(lambda: holder["job"].cancel() if holder.get("job") else None)
            self._local_dialog = dialog
            if card and dialog.card_button.isVisibleTo(dialog):
                QTimer.singleShot(0, dialog.use_card)
            dialog.exec()
        self._start(lambda _cancel, _progress: ai_local.pc_check(), show,
                    lambda message: window._error("Set Up Local AI", message), "Checking this PC...")

    # ----------------------------------------------------------------------------- watch folders (part 2)
    def watch_folders(self) -> None:
        from watch_ui import WatchFoldersDialog
        WatchFoldersDialog(self.watch, self.window._recipe_store().names(), self.window).exec()
        self.update_queue()

    def check_watch_folders(self) -> None:
        """Every half minute: plan one new file of a watched folder (one at a time, never while planning)."""
        if self.job is not None or not self.watch.watches():
            return
        try:
            ready = self.watch.new_files()
        except OSError:
            return
        if not ready:
            return
        import watch_folders
        watch, path = ready[0]
        # Nobody is asked in the background (R18: no silent paid use): a new file's video follows "Use this every
        # time" when the owner set it, else Local; a paid request that could pass the default budget stops.
        default = self.settings.mode_default() or {"mode": "local", "budget_usd": DEFAULT_BUDGET_USD}
        choice = self.settings.routed_choice("plan", default["mode"])
        info = PROVIDERS[choice["provider"]] if choice is not None else None
        provider, local = None, False
        if (choice is not None and not watch.get("recipe")
                and (not info.leaves_pc or self.settings.consented(choice["provider"]))):
            if choice["provider"] == "local":
                import ai_local
                local = ai_local.installed() is not None
                provider = self._raw("plan", choice) if local else None
            else:
                provider = self._raw("plan", choice)
            if provider is not None and info.leaves_pc:
                key = "watch-" + hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:24]
                if not self.ledger.read(key)["mode"]:
                    self.ledger.set_mode(key, default["mode"], default["budget_usd"], name=Path(path).name)
                provider = GuardedProvider(provider, Guard(self.ledger, key, name=Path(path).name),
                                           choice["provider"], choice["model"], "plan")
        recipes = self.window._recipe_store()
        vidu = self._vidu()
        known = self.tools.known()
        context = None if vidu is None else (
            lambda project, goal, placeholders: vidu.context(goal, placeholders, known, project=project))

        def work(cancel, _progress):
            if local:
                import ai_local
                ai_local.SERVER.ensure(cancel_event=cancel)
            try:
                return watch_folders.plan_file(self.watch, watch, path, provider, recipes=recipes,
                                               cancel_event=cancel, context=context)
            except BudgetStop as stop:
                from ai_providers import ProviderError
                raise ProviderError(str(stop)) from stop  # The file is marked failed, with the reason.

        def done(item):
            self.update_queue()
            state = "waits in the review queue" if item.get("plan") else f"could not be planned ({item['error']})"
            self.window.statusBar().showMessage(f"Auto Edit: {Path(item['file']).name} {state}.")

        def failed(message):
            self.watch.mark(path, "failed")
            self.window.statusBar().showMessage(f"Auto Edit could not plan {path.name}: {message}")
        self._start(work, done, failed, f"Auto Edit is planning the new file {path.name}...")

    def update_queue(self) -> int:
        count = len(self.watch.waiting())
        panel = getattr(self.window, "auto_edit_panel", None)
        if panel is not None and hasattr(panel, "set_queue_count"):
            panel.set_queue_count(count)
        return count

    def review_queue(self) -> None:
        from watch_ui import ReviewQueueDialog
        window = self.window
        dialog = ReviewQueueDialog(self.watch, window)

        def open_item(item_id):
            item = next((entry for entry in self.watch.waiting() if entry["id"] == item_id), None)
            if item is None:
                return
            if not item.get("plan"):
                window._error("Review Queue", f"This file could not be planned: {item.get('error')}\n\nPlan Again "
                              "(in the queue) tries it at the next look.")
                return
            dialog.accept()
            if window.job or not window._confirm_unsaved():
                return
            window._open_project_path(item["project"])
            plan = Plan.from_dict(item["plan"])
            placeholders = self.placeholders()
            # Checked again as it is now, then applied directly like every Auto Edit plan (opening it is the choice).
            auto_plan.dry_run(auto_plan.plan_base(window.editor.project, plan.goal), plan.steps, placeholders,
                              derived=plan.goal in auto_plan.DERIVED_GOALS)
            if self.apply_now(plan, None, placeholders):
                self.watch.finish(item_id, "applied")
                window.save()
            self.update_queue()
        dialog.openRequested.connect(open_item)
        dialog.exec()
        self.update_queue()

    # ----------------------------------------------------------------------------- learning (part 2)
    def learned(self) -> None:
        """What Auto Edit learned: the Vidu panel (Inbox, Rules, Memory, Improving, Why); the step 9 dialog when
        Vidu is not there."""
        vidu = self._vidu()
        if vidu is not None:
            vidu.show("inbox")
            return
        from ai_learning_ui import LearnedDialog
        LearnedDialog(self.learning, self.window).exec()

    # ----------------------------------------------------------------------------- batch recipes (part 2)
    def run_recipe_on_files(self) -> None:
        """Auto Edit > Recipes > Run Recipe on Files...: each file gets its own new project with the recipe run on
        it (the file's clip fills the recipe's clip parameters)."""
        window = self.window
        name = window._choose_recipe("Run Recipe on Files")
        if not name:
            return
        files, _filter = QFileDialog.getOpenFileNames(window, "Files for the Recipe", "", "Media (*.mp4 *.mov *.mkv "
                                                      "*.m4v *.webm *.avi *.wav *.mp3 *.m4a *.flac)",
                                                      options=QFileDialog.Option.DontUseNativeDialog)
        if not files:
            return
        folder = QFileDialog.getExistingDirectory(window, "Save the New Projects in", str(Path(files[0]).parent),
                                                  QFileDialog.Option.DontUseNativeDialog)
        if not folder:
            return
        store = window._recipe_store()

        def work(cancel, progress):
            from project import Editor
            from project_store import load_project, save_project
            from recipe_params import bind, for_one_clip
            from recipes import apply_steps
            from watch_folders import project_for_file
            data = store.load(name)
            made, failed = [], []
            for number, file in enumerate(files):
                if cancel.is_set():
                    break
                progress(round(100 * number / len(files)))
                try:
                    path = project_for_file(Path(file), Path(folder))
                    editor = Editor(load_project(path))
                    apply_steps(editor, bind(data["steps"], for_one_clip(data.get("params", []), editor.project)),
                                label=f"Recipe: {name}")
                    save_project(editor.project, path)
                    made.append(path)
                except Exception as error:  # noqa: BLE001 - reported per file; the others go on
                    failed.append(f"{Path(file).name}: {error}")
            return made, failed

        def done(result):
            made, failed = result
            text = f"Recipe '{name}' ran on {len(made)} file(s); the projects are in {folder}."
            if failed:
                window._error("Run Recipe on Files", text + "\n\nNot done:\n" + "\n".join(failed[:10]))
            else:
                window.statusBar().showMessage(text)
        self._start(work, done, lambda message: window._error("Run Recipe on Files", message),
                    f"Running the recipe '{name}' on {len(files)} file(s)...")


def _stage_names(stages) -> str:
    """Stage names in plain words ("the talk's pauses, the transcript")."""
    return ", ".join(STAGE_TITLES.get(name, name) for name in stages)


def _where(args: dict, project) -> int:
    for key in ("start_ms", "position_ms", "at_ms"):
        if isinstance(args.get(key), int):
            return args[key]
    clip_id = args.get("clip_id")
    if isinstance(clip_id, str):
        try:
            return project.clip(clip_id).start_ms
        except ValueError:
            return 0
    return 0


def _plain(args: dict) -> dict:
    """The JSON-safe part of a command's arguments (records of whole objects are left out)."""
    result = {}
    for key, value in args.items():
        try:
            json.dumps(value)
        except (TypeError, ValueError):
            continue
        if len(json.dumps(value)) <= 400:
            result[key] = value
    return result


__all__ = ["AutoEditController", "COMPLETE_STAGES", "NEEDS_WORDS", "TEAM_MIN_GB", "ask_after_failure", "ask_resume",
           "default_ticks", "talk_sources", "team_default", "transcript_budget"]
