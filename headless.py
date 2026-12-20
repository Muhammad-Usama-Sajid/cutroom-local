"""Headless runner: commands on a project file without opening the interface (owner's command layer, section 1.5).

A plan is a list of steps {"cmd": id, "args": {...}, "reason": "...", "confidence": 0-1} - the format Auto Edit
produces. run_plan() loads the project, runs every step through the command layer (validated, logged when a log is
listening) as ONE undo group, checks the result with the independent validator, and saves to a NEW file
(<name>.edited<suffix> next to the project, or the output path given); with dry_run it only reports what would
change. The project file itself is never written, and another file that exists already only with overwrite=True
(the command line's explicit --out); otherwise the run is refused before it starts.

configure() gives a run outside the window what the window gives its editor (the content policy's gate, the
template library, Vidu's data); project_summary() and probe() read a project or a media file and write nothing
(the command line's summary and probe, the MCP server's cutroom_summary and cutroom_probe).

Jobs (run_job, JobManager, subprocess_runner): transcribe, find_shorts, export and watch_pass on a project file,
one at a time with a time cap, each writing only NEW files next to the project (the command line's job command,
the MCP server's cutroom_job_start / cutroom_job_status / cutroom_job_cancel).
"""

from __future__ import annotations

import os
from pathlib import Path
import sys

import command_catalog
import command_layer
from command_args import coerce
from project_diff import describe, diff
from project_validator import check_change


def load_plan(data) -> list[dict]:
    """Accept a list of steps or {"steps": [...]} (with optional metadata)."""
    steps = data.get("steps") if isinstance(data, dict) else data
    if not isinstance(steps, list) or not steps:
        raise command_layer.CommandError("A plan is a nonempty list of steps.")
    for index, step in enumerate(steps):
        if not isinstance(step, dict) or not isinstance(step.get("cmd"), str):
            raise command_layer.CommandError(f"Step {index + 1} needs a \"cmd\".")
        if not isinstance(step.get("args", {}), dict):
            raise command_layer.CommandError(f"Step {index + 1}: \"args\" must be an object.")
    return steps


def run_plan(project_path, plan, *, out_path=None, dry_run: bool = False, source: str = "cli",
             label: str = "Plan", automatic: bool = True, overwrite: bool = False) -> dict:
    """Run ``plan`` on the project file and save the result to ``out_path`` or, without one, to
    <name>.edited<suffix> next to the project. The project file itself is never written, whatever ``out_path``
    says; another file that exists already is replaced only with ``overwrite`` and is otherwise refused
    (FileExistsError) before the plan runs. With ``dry_run`` nothing is saved."""
    from project import Editor, clone_data
    from project_store import load_project, save_new_project, save_project
    command_catalog.install_commands()
    steps = load_plan(plan)
    project_path = Path(project_path)
    target = None
    if not dry_run:
        target = Path(out_path) if out_path else project_path.with_name(project_path.stem + ".edited" + project_path.suffix)
        if os.path.normcase(str(target.resolve())) == os.path.normcase(str(project_path.resolve())):
            raise FileExistsError(f"The result goes to a new file, never over the project itself: {project_path}")
        if target.exists() and not overwrite:
            raise FileExistsError(f"{target} exists already: name a new file for the result.")
    editor = Editor(load_project(project_path))
    before = clone_data(editor.project)
    results, ok = [], True
    with command_layer.group(editor, label), command_layer.source(editor, source):
        for index, step in enumerate(steps):
            entry = {"step": index + 1, "cmd": step["cmd"]}
            try:
                spec = command_layer.get(step["cmd"])
                args = coerce(spec, command_layer.validate(spec, step.get("args", {})))
                result = getattr(editor, spec.method)(**args)
                entry.update(ok=True, result=result if isinstance(result, (str, int, float, list, type(None))) else repr(result))
            except Exception as error:  # noqa: BLE001 - reported per step; the plan stops here
                entry.update(ok=False, error=f"{type(error).__name__}: {error}")
                ok = False
            results.append(entry)
            if not ok:
                break
    violations = [str(v) for v in check_change(before, editor.project, automatic=automatic)]
    changes = describe(diff(before, editor.project))
    report = {"project": str(project_path), "ok": ok and not violations, "steps": results, "changes": changes,
              "violations": violations, "dry_run": dry_run, "saved_to": None}
    if dry_run or not ok or violations:
        return report
    if target.exists():
        save_project(editor.project, target)  # Only with overwrite (checked above).
    else:
        save_new_project(editor.project, target)
    report["saved_to"] = str(target)
    return report


_MISSING = object()
# Editor class attributes configure() sets.
_CONFIGURED = ("content_gate", "template_store", "vidu_default", "effect_package_store", "quran_ear")


def snapshot() -> dict:
    """What configure() would replace, as it is now (restore() puts it back)."""
    import ai_local
    from project import Editor
    return {**{name: Editor.__dict__.get(name, _MISSING) for name in _CONFIGURED}, "ai_folder": ai_local._FOLDER}


def configure(data_dir, *, policy_dir=None, learning: bool = True, seed_templates: bool = True) -> dict:
    """What a run outside the window needs from Cutroom's data folder, set on the Editor class as the window sets
    it: the content policy's gate on the verdicts of ``policy_dir`` (the app's own data folder by default: the
    verdict cache is one per PC, owner's addendum r3 section 8), the template library of ``data_dir``/templates
    (with the built-in examples written into a new library when ``seed_templates``) and, with ``learning``, the
    local AI install and Vidu's rules and memory of ``data_dir``. Returns what was set before, for restore()."""
    import ai_local
    from content_policy import ContentPolicy
    from project import Editor
    from self_test import default_data_dir
    previous = snapshot()
    data_dir = Path(data_dir)
    Editor.content_gate = staticmethod(ContentPolicy(Path(policy_dir) if policy_dir else default_data_dir()).gate)
    if learning:
        ai_local.configure(data_dir)  # Plans from the command line use the install of this data folder.
        from vidu_commands import ViduData
        Editor.vidu_default = ViduData(data_dir)  # Vidu's rule.* and memory.* commands, on the app's data.
    try:
        import template_format
        Editor.template_store = template_format.TemplateStore(data_dir / "templates")
        if seed_templates:
            Editor.template_store.seed_examples()
    except (ImportError, OSError):
        Editor.template_store = None
    try:  # The effect package library of ``data_dir`` (effect_packages.py; Cutroom's starter package is built in).
        import effect_packages
        Editor.effect_package_store = effect_packages.PackageStore(data_dir / "effect_packages")
    except ImportError:
        Editor.effect_package_store = None
    # The recitation model as a second ear for quran.captions from plans and agents (quran_asr.py): every match stays a
    # marker there; the model only writes its opinion into the marker's note. None when the model is not installed.
    try:
        import quran_asr
        Editor.quran_ear = staticmethod(quran_asr.command_ear(data_dir)) if quran_asr.installed(data_dir) else None
    except ImportError:
        Editor.quran_ear = None
    return previous


def restore(previous: dict) -> None:
    """Put back what configure() replaced (tests; a long-lived host that configured a run)."""
    import ai_local
    from project import Editor
    for name in _CONFIGURED:
        value = previous.get(name, _MISSING)
        if value is not _MISSING:
            setattr(Editor, name, value)
        elif name in Editor.__dict__:
            delattr(Editor, name)
    ai_local._FOLDER = previous.get("ai_folder")


_QT_APP: list = []  # The offscreen Qt application ensure_qt made in this process (kept until the process ends).


def ensure_qt():
    """Text titles, captions and the contact sheet's labels are drawn by Qt (graphics_renderer), which needs a Qt
    application. A run outside the window (a job from the command line or the MCP server's worker, the MCP server's
    frames and contact sheets) makes one with the offscreen platform when none runs, and registers Cutroom's own
    fonts on it as the app does at start-up (fonts.register). An application that runs already (the desktop app, a
    test's) is reused as it is. Qt allows an application only on the main thread: on another thread, with none
    running, nothing is made. Returns the application, or None."""
    import threading
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance()
    if app is not None or threading.current_thread() is not threading.main_thread():
        return app
    from PySide6.QtWidgets import QApplication
    app = QApplication(["cutroom-headless", "-platform", "offscreen"])
    _QT_APP.append(app)
    import fonts
    fonts.register()
    return app


def project_summary(project_path, *, max_clips: int = 300, max_transcript: int = 24000) -> dict:
    """A project file in words and ids, read only: the open sequence as Auto Edit's model sees it (auto_plan.
    project_brief: tracks, clips with ids and times, markers), its words on timeline time, every media item (id,
    name, kind, length, sound type, protected ranges, a picture's colour choice) and the sequences. Nothing is
    written."""
    import auto_plan
    from project_store import load_project
    from project_validator import check
    project = load_project(Path(project_path))
    transcript, shortened = auto_plan.timeline_transcript(project, max_chars=max_transcript)
    sources = [{"id": source.id, "name": source.name, "type": source.media_type, "duration_ms": source.duration_ms,
                "video": source.has_video, "audio": source.has_audio, "width": source.width, "height": source.height,
                "fps": source.fps, "sound_type": source.sound_type, "protected_ranges": source.protected_ranges,
                "transcript_cues": len(source.transcript), "bin": source.bin, "label": source.label,
                **({"graphic": source.graphic.kind} if source.graphic is not None else {}),
                **({"colour": colour_summary(source)} if source.media_type in ("Video", "Image") else {})}
               for source in project.sources]
    violations = [str(v) for v in check(project)]
    return {"project": str(project_path), "name": project.name, "sequence": project.sequence_name,
            "sequences": project.sequence_names, "width": project.width, "height": project.height,
            "fps": project.fps, "duration_ms": project.duration_ms, "clips": len(project.clips),
            "brief": auto_plan.project_brief(project, max_clips=max_clips), "sources": sources,
            "transcript": transcript, "transcript_shortened": shortened, "valid": not violations,
            "violations": violations}


def colour_summary(source) -> dict:
    """A picture's colour space as the Media Bin shows it (colour_management, C20): {"space" (the key used),
    "name", "chosen" (True: the owner chose it with the Colour button; False: found in the file), "text" (the Media
    Bin's sentence), "warning" ("" or why it cannot be honoured)}."""
    import colour_management
    key = colour_management.input_space(source)
    return {"space": key, "name": colour_management.name(key), "chosen": bool(getattr(source, "color_input", "")),
            "text": colour_management.describe(source), "warning": colour_management.warning(source)}


def probe(path) -> dict:
    """What ffprobe says about a media file on this PC (kind, length, picture, sound, colour), read only. The file
    is neither imported nor content-checked here: a plan that places it still passes the content policy."""
    from media_engine import probe_media
    source = probe_media(Path(path))
    return {"path": str(path), "name": source.name, "type": source.media_type, "duration_ms": source.duration_ms,
            "video": source.has_video, "audio": source.has_audio, "width": source.width, "height": source.height,
            "fps": source.fps, "hdr": source.is_hdr, "warning": source.warning,
            **({"colour": colour_summary(source)} if source.media_type in ("Video", "Image") else {})}


# ----------------------------------------------------------------------------- jobs (Phase E wave 2 batch K)
# The heavy work the window runs as jobs, without the window (research 13 Nov 2026, combined report rank 15, report
# 04 section 2.3: "today an agent cannot finish a video"): transcribe, find Shorts, export, the Watch pass. Each job
# reads a project file and writes only NEW files next to it (never the project or any file that exists), runs on
# this PC (no job starts paid AI: Find Shorts ranks by its heat score, whatever the video's AI mode), and returns a
# summary: {"kind", "ok", "summary", "files", "report", "ai_mode", "details"}. JobManager runs one job at a time in
# the background with a time cap; subprocess_runner runs each in its own process (cutroom_cli.py job-worker), so a
# long-lived host such as the MCP server stays responsive and a cancel can stop FFmpeg too.
JOB_KINDS = ("transcribe", "find_shorts", "export", "watch_pass")
JOB_ARGS = {  # The arguments each kind takes (any other is refused, so a typo is not silently ignored).
    "transcribe": ("project", "out", "model", "mode", "language", "words", "sources", "redo"),
    "find_shorts": ("project", "out", "min_s", "max_s", "make"),
    "export": ("project", "out", "sequence", "audit"),
    "watch_pass": ("project", "file", "sequence", "speech", "language"),
}
JOB_PATH_ARGS = ("project", "file", "out")  # Paths a host checks against its folder limit before a job starts.
JOB_TIME_CAP_S = {"transcribe": 4 * 3600, "find_shorts": 3600, "export": 4 * 3600, "watch_pass": 3600}
JOB_STATES = ("running", "stopping", "done", "failed", "cancelled")
MAX_MAKE_SHORTS = 10


class JobCancelled(RuntimeError):
    """A job stopped because it was cancelled or reached its time cap."""


def _progress_adapter(progress):
    """One callback for every job's progress shapes: an int percent, a sentence, or (percent, sentence)."""
    def report(value=None, words=None):
        if progress is None:
            return
        if isinstance(value, str):
            value, words = None, value
        try:
            percent = None if value is None else max(0, min(100, int(value)))
        except (TypeError, ValueError):
            percent = None
        progress(percent, words)
    return report


def _check_job_cancel(cancel) -> None:
    if cancel is not None and cancel.is_set():
        raise JobCancelled("The job was cancelled.")


def new_file(folder, stem: str, tag: str, suffix: str) -> Path:
    """<folder>/<stem>.<tag><suffix>, or "... (2)", "... (3)" when that exists: a job's file never replaces one."""
    import export_defaults
    target = Path(folder) / f"{stem}.{tag}{suffix}"
    return export_defaults.keep_both_path(target) if target.exists() else target


def _fresh_out(value, project_path: Path, *, suffix: str | None = None) -> Path:
    """An "out" a job was given: a new file only, never the project itself."""
    target = Path(value)
    if os.path.normcase(str(target.resolve())) == os.path.normcase(str(project_path.resolve())):
        raise FileExistsError(f"A job writes a new file, never over the project itself: {project_path}")
    if suffix and target.suffix.lower() != suffix:
        raise ValueError(f"The new file must end in {suffix}: {target.name}")
    if target.exists():
        raise FileExistsError(f"{target} exists already: name a new file for the result.")
    return target


def _write_report(project_path: Path, kind: str, result: dict) -> Path:
    """The job's full result as <project>.<kind>.json next to the project (a new file)."""
    import json
    target = new_file(project_path.parent, project_path.stem, kind.replace("_", "-"), ".json")
    result["report"] = str(target)
    with open(target, "x", encoding="utf-8") as stream:  # "x": never over a file that appeared meanwhile.
        json.dump(result, stream, indent=1, ensure_ascii=False, default=str)
    return target


def _ai_mode(data_dir, project) -> str:
    """The video's AI mode as the window keeps it (ai_budget.VideoLedger), read only: "local", "paid", "mixed" or
    "not chosen"."""
    try:
        import ai_budget
        return ai_budget.VideoLedger(data_dir).read(getattr(project, "id", "")).get("mode") or "not chosen"
    except (ImportError, OSError, ValueError):
        return "not chosen"


def _speech_model(data_dir, explicit=None, mode=None) -> Path | None:
    """The whisper model a job uses: ``explicit`` (a .bin file), a mode's model ("draft" / "accurate"), else
    CUTROOM_WHISPER_MODEL or the first installed model of the data folder. Nothing is ever downloaded."""
    import transcription
    if explicit:
        path = Path(explicit)
        if not path.is_file() or path.suffix.lower() != ".bin":
            raise ValueError(f"The speech model {path} is not a whisper .bin file on this PC.")
        return path
    if mode:
        return transcription.model_for_mode(str(mode), data_dir)
    models = transcription.available_models(data_dir)
    return models[0] if models else None


def _load_for_job(args: dict):
    from project import Editor
    from project_store import load_project
    if not args.get("project"):
        raise ValueError("A job needs \"project\": the path of a .cutroom project file.")
    project_path = Path(args["project"])
    editor = Editor(load_project(project_path))
    sequence = args.get("sequence")
    if sequence and sequence != editor.project.sequence_name:
        editor.switch_sequence(str(sequence))
    return project_path, editor


def job_transcribe(args: dict, *, data_dir, progress=None, cancel=None, **_context) -> dict:
    """Whisper (FFmpeg's filter, offline) on the project's recordings with sound, as Media > Transcribe Offline does:
    the transcripts (with word timings unless "words" is false) go into a NEW project file (<name>.transcribed
    .cutroom, or "out"). Recordings that already have a transcript are skipped unless "redo"; "sources" limits it
    to those media ids. Lines whisper invented where nobody speaks are left out and counted."""
    import transcription
    from project_store import save_new_project
    report = _progress_adapter(progress)
    project_path, editor = _load_for_job(args)
    out = _fresh_out(args["out"], project_path) if args.get("out") else None
    model = _speech_model(data_dir, args.get("model"), args.get("mode"))
    if model is None:
        raise ValueError("No speech model is installed on this PC. Download one in Cutroom (Media > Transcribe "
                         "Offline...); an agent's job never downloads a model.")
    language = str(args.get("language") or "auto")
    words = args.get("words", True) is not False
    wanted = set(args.get("sources") or ())
    sources = [source for source in editor.project.sources
               if source.media_type in ("Video", "Audio") and source.has_audio and source.path
               and (not wanted or source.id in wanted) and (args.get("redo") or not source.transcript)]
    unknown = wanted - {source.id for source in editor.project.sources}
    if unknown:
        raise ValueError(f"No media with the id(s) {', '.join(sorted(unknown))} in this project.")
    rows, lines = [], 0
    for number, source in enumerate(sources):
        _check_job_cancel(cancel)
        report(number * 100 // max(1, len(sources)), f"Transcribing {source.name}...")

        def step(value, number=number):
            if isinstance(value, (int, float)):
                report(min(99, (number * 100 + int(value)) // max(1, len(sources))))
        if words:
            timed = transcription.transcribe(source.path, model, language=language, cancel_event=cancel,
                                             progress=step, max_len=1)
            cues, timed_words = transcription.group_words(timed), timed
        else:
            cues = transcription.transcribe(source.path, model, language=language, cancel_event=cancel,
                                            progress=step)
            timed_words = []
        left_out = len(getattr(timed_words, "left_out", None) or getattr(cues, "left_out", None) or [])
        if cues:
            editor.set_source_transcript(source.id, cues, timed_words)
        lines += len(cues)
        rows.append({"id": source.id, "name": source.name, "lines": len(cues), "words": len(timed_words),
                     "left_out": left_out})
    _check_job_cancel(cancel)
    files = []
    if lines:
        out = out or new_file(project_path.parent, project_path.stem, "transcribed", project_path.suffix)
        save_new_project(editor.project, out)
        files.append(str(out))
        summary = (f"Transcribed {len([row for row in rows if row['lines']])} recording(s): {lines} lines"
                   + (" with word timings" if words else "") + f"; saved to the new project {out.name}.")
    elif sources:
        summary = "Whisper found no speech in " + ", ".join(row["name"] for row in rows) + "; nothing was saved."
    else:
        summary = "Every recording with sound has a transcript already (pass \"redo\": true to do it again)."
    left = sum(row["left_out"] for row in rows)
    if left:
        summary += f" {left} line(s) whisper wrote where nobody seems to speak were left out."
    return {"kind": "transcribe", "ok": True, "summary": summary, "files": files,
            "ai_mode": _ai_mode(data_dir, editor.project),
            "details": {"model": model.name, "language": language, "sources": rows, "lines": lines}}


def job_find_shorts(args: dict, *, data_dir, progress=None, cancel=None, **_context) -> dict:
    """Find Shorts (shorts_finder) on the open sequence: the candidates (start, end, title, why, heat score), each
    through the fidelity gate (whole sentences, protected parts whole), best heat first. No model is asked - an
    agent's job never starts paid AI, so the heat score ranks whatever the video's AI mode; Find Shorts in the window
    can rank with the video's own model. "make": n makes the best n as new 9:16 sequences in a NEW project file
    (<name>.shorts.cutroom, or "out"); the main edit stays as it was."""
    import shorts_finder
    from project_store import save_new_project
    report = _progress_adapter(progress)
    project_path, editor = _load_for_job(args)
    make = int(args.get("make") or 0)
    if not 0 <= make <= MAX_MAKE_SHORTS:
        raise ValueError(f"\"make\" is how many Shorts to make: 0 to {MAX_MAKE_SHORTS}.")
    out = _fresh_out(args["out"], project_path) if args.get("out") and make else None
    inputs = shorts_finder.gather(editor.project)
    if not inputs.sentences:
        raise ValueError("The timeline has no words: run the transcribe job first, then open its new project.")
    signals = shorts_finder.measure(inputs, cancel, lambda percent, words: report(percent * 0.9, words))
    _check_job_cancel(cancel)
    min_s = int(args.get("min_s") or shorts_finder.MIN_S)
    max_s = int(args.get("max_s") or shorts_finder.MAX_S)
    candidates, found = shorts_finder.find_candidates(inputs, signals, min_s=min_s, max_s=max_s)
    mode = _ai_mode(data_dir, editor.project)
    ordered, note = shorts_finder.rank_candidates(
        candidates, note="Ranked by heat score: an agent's job asks no model (the video's AI mode is "
                         f"{mode}; Find Shorts in the window can rank with its model).")
    rows = [{"id": item.id, "start_ms": item.start_ms, "end_ms": item.end_ms, "duration_ms": item.duration_ms,
             "title": item.title, "why": item.why, "heat": item.heat, "text": item.text[:400]} for item in ordered]
    files, made, failed, held = [], [], [], []
    if make and ordered:
        report(92, "Making the Shorts...")
        made, failed = shorts_finder.make_shorts(editor, ordered[:make], open_last=False, longest_s=max_s,
                                                 notes=held)
        if made:
            out = out or new_file(project_path.parent, project_path.stem, "shorts", project_path.suffix)
            save_new_project(editor.project, out)
            files.append(str(out))
    sequence = inputs.sequence_name or editor.project.sequence_name
    summary = f"Found {len(rows)} Short candidate(s) on '{sequence}'. {note}"
    if made:
        summary += f" Made {len(made)} Short sequence(s) in the new project {Path(files[0]).name}."
    if failed:
        summary += " Not made: " + " ".join(failed)
    rejected = dict(found.get("rejected") or {})
    return {"kind": "find_shorts", "ok": True, "summary": summary, "files": files, "ai_mode": mode,
            "details": {"candidates": rows, "made": made, "not_made": failed, "rejected": rejected,
                        "notes": list(found.get("notes") or []) + held}}


def job_export(args: dict, *, data_dir, policy_dir=None, content_policy=None, progress=None, cancel=None,
               **_context) -> dict:
    """Export the open sequence (or "sequence") with Export Media's starting values (export_defaults.direct_settings:
    "Project Name - date.mp4" beside the project, 1080p or 2K, the source rate, the platform's loudness) to a NEW
    file ("out" must not exist; the default name gets "(2)" when taken), through the window's own export work
    (main_window.export_work: the content check of the rendered picture included) and, unless "audit" is false, the
    export audit's file checks with the Watch pass. Nothing is published."""
    import export_audit
    import export_defaults
    from main_window import export_work
    from project import Project
    report = _progress_adapter(progress)
    project_path, editor = _load_for_job(args)
    project = editor.project
    if not project.clips:
        raise ValueError("Nothing to export: the timeline is empty.")
    settings = export_defaults.direct_settings(
        project, project_path, platforms=export_defaults.video_platforms(data_dir, getattr(project, "id", "")))
    if args.get("out"):
        destination = _fresh_out(args["out"], project_path, suffix=".mp4")
        settings.update(path=str(destination), filename=destination.name, folder=str(destination.parent))
    destination = Path(settings["path"])
    protected = {os.path.normcase(str(Path(source.path).resolve())) for source in project.sources if source.path}
    if os.path.normcase(str(destination.resolve())) in protected or destination.exists():
        raise FileExistsError(f"{destination} is a media file or exists already: name a new file.")
    if content_policy is None:
        from content_policy import ContentPolicy
        from self_test import default_data_dir
        content_policy = ContentPolicy(Path(policy_dir) if policy_dir else default_data_dir())
    snapshot = Project.from_dict(project.to_dict())
    import hardware
    # The encoder this PC's test passed, as Export Media's own (4 Dec 2026: the command line's export was x264).
    work, _sound_only = export_work(snapshot, destination, settings, overwrite=False, content_policy=content_policy,
                                    encoder=lambda cancel: hardware.unattended_encoder(snapshot, cancel))
    facts = export_audit.facts_for(snapshot, settings)  # After export_work, as the window does (its frame rate).
    report(0, f"Exporting to {destination.name}...")
    try:
        written = work(cancel, report)
    except Exception:
        if cancel is not None and cancel.is_set():
            Path(destination).unlink(missing_ok=True)  # A cancelled export leaves no half-written file.
            raise JobCancelled("The export was cancelled; its unfinished file was removed.") from None
        raise
    written = Path(written)
    audit = None
    if args.get("audit", True) is not False:
        report(95, "The export audit is checking the file...")
        loudness = getattr(work, "loudness", None)
        audit = export_audit.audit_file(written, dict(facts, loudness=loudness) if loudness else facts,
                                        export_audit.audit_rules(), cancel=cancel,
                                        speech=_speech_model(data_dir) or False)
    words = export_audit.summary(audit) if audit else "Not audited (\"audit\": false)."
    left = [item.get("text", "") for item in (audit or {}).get("left") or []]
    return {"kind": "export", "ok": True, "summary": f"Exported to the new file {written.name}. {words}".strip(),
            "files": [str(written)], "ai_mode": _ai_mode(data_dir, project),
            "details": {"file": str(written), "bytes": written.stat().st_size, "width": settings["width"],
                        "height": settings["height"], "fps": str(settings["fps"]),
                        "loudness_target": settings.get("loudness_target"), "sequence": project.sequence_name,
                        "audit_status": (audit or {}).get("status", "not_checked"), "audit_left": left,
                        "fallback": getattr(work, "notes", {}).get("fallback", "")}}


def job_watch_pass(args: dict, *, data_dir, progress=None, cancel=None, **_context) -> dict:
    """The Watch pass (watch_pass.run) on an exported file ("file") of the project's open sequence (or "sequence"):
    frozen pictures, stray frames at cuts, caption contrast and reading speed, words clipped at cuts (Whisper, on this
    PC, unless "speech" is false). It only warns: the file is not changed; its frame strip goes to the
    "<file>.audit" folder beside it (made by the pass) and the findings into the report."""
    import export_audit
    import watch_pass
    from project import Project
    report = _progress_adapter(progress)
    project_path, editor = _load_for_job(args)
    if not args.get("file") or not Path(args["file"]).is_file():
        raise ValueError("The Watch pass needs \"file\": an exported video of this project.")
    path = Path(args["file"])
    snapshot = Project.from_dict(editor.project.to_dict())
    facts = export_audit.facts_for(snapshot, {"codec": "h264", "range": "all"})
    if facts.get("watch_error"):
        raise ValueError(facts["watch_error"])
    speech = False if args.get("speech") is False else (_speech_model(data_dir) or False)
    report(5, f"Watching {path.name}...")
    try:
        watched = watch_pass.run(path, facts, export_audit.audit_rules(), cancel=cancel, speech=speech,
                                 language=str(args.get("language") or "auto"))
    except Exception:
        if cancel is not None and cancel.is_set():
            raise JobCancelled("The Watch pass was cancelled.") from None
        raise
    found = [{key: item.get(key) for key in ("id", "check", "at_ms", "text", "fix")} for item in watched["found"]]
    summary = (f"The Watch pass found {len(found)} thing(s) to look at in {path.name}" if found
               else f"The Watch pass found nothing wrong in {path.name}")
    summary += f" ({watched['seconds']:g} s of its {watched['budget_s']:g} s budget)."
    if speech is False:
        summary += " Words at cuts were not listened to (no speech model, or \"speech\": false)."
    return {"kind": "watch_pass", "ok": True, "summary": summary,
            "files": [watched["folder"]] if watched.get("folder") else [], "ai_mode": _ai_mode(data_dir, snapshot),
            "details": {"file": str(path), "found": found, "checked": watched.get("checked", {}),
                        "notes": watched.get("notes", []), "strip": len(watched.get("strip") or [])}}


JOBS = {"transcribe": job_transcribe, "find_shorts": job_find_shorts, "export": job_export,
        "watch_pass": job_watch_pass}


def check_job_args(kind: str, args) -> dict:
    """``args`` for a job of ``kind``, refused (ValueError) when the kind or an argument is unknown."""
    if kind not in JOB_KINDS:
        raise ValueError(f"Unknown job kind '{kind}': one of {', '.join(JOB_KINDS)}.")
    if not isinstance(args, dict):
        raise ValueError("A job's \"args\" is an object.")
    unknown = sorted(set(args) - set(JOB_ARGS[kind]))
    if unknown:
        raise ValueError(f"A {kind} job does not take {', '.join(unknown)}; it takes {', '.join(JOB_ARGS[kind])}.")
    if not args.get("project"):
        raise ValueError("A job needs \"project\": the path of a .cutroom project file.")
    return dict(args)


def run_job(kind: str, args: dict, *, data_dir, policy_dir=None, content_policy=None, progress=None,
            cancel=None) -> dict:
    """Run one job here and now (the caller's thread) and write its report next to the project. Raises
    JobCancelled when ``cancel`` stopped it."""
    args = check_job_args(kind, args)
    _check_job_cancel(cancel)
    ensure_qt()  # An export or a Short with a text title draws it with Qt (offscreen here, outside the window).
    try:
        result = JOBS[kind](args, data_dir=Path(data_dir), policy_dir=policy_dir, content_policy=content_policy,
                            progress=progress, cancel=cancel)
    except JobCancelled:
        raise
    except Exception:
        if cancel is not None and cancel.is_set():
            raise JobCancelled("The job was cancelled.") from None
        raise
    _write_report(Path(args["project"]), kind, result)
    return result


class _Job:
    def __init__(self, job_id: str, kind: str, args: dict, cap_s: float, clock):
        import threading
        self.id, self.kind, self.args, self.cap_s, self.clock = job_id, kind, args, cap_s, clock
        self.cancel = threading.Event()
        self.state, self.percent, self.message = "running", 0, "Starting..."
        self.result, self.error, self.reason = None, None, ""
        self.started, self.ended = clock(), None
        self.thread = None

    def report(self, percent=None, words=None) -> None:
        if percent is not None:
            self.percent = max(self.percent, min(100, int(percent)))
        if words:
            self.message = str(words)

    def snapshot(self) -> dict:
        end = self.ended if self.ended is not None else self.clock()
        return {"job_id": self.id, "kind": self.kind, "state": self.state,
                "progress": self.percent, "message": self.message, "elapsed_s": round(end - self.started, 1),
                "time_cap_s": self.cap_s, "args": dict(self.args), "result": self.result, "error": self.error}


class JobManager:
    """One job at a time, in a background thread, with a time cap (decision P16's one heavy job rule): start()
    refuses a second job while one runs; status() reports its progress; cancel() asks it to stop (so does the time
    cap). ``runner(kind, args, progress(percent, words), cancel_event) -> result`` does the work: by default
    run_job in this process; the MCP server gives subprocess_runner(...)."""
    KEEP = 20  # Finished jobs remembered for status().

    def __init__(self, runner=None, *, time_caps: dict | None = None, clock=None):
        import threading
        import time
        self.runner = runner
        self.time_caps = dict(JOB_TIME_CAP_S, **(time_caps or {}))
        self.clock = clock or time.monotonic
        self._jobs: dict[str, _Job] = {}
        self._lock = threading.Lock()

    def running(self) -> _Job | None:
        return next((job for job in self._jobs.values() if job.state in ("running", "stopping")), None)

    def start(self, kind: str, args: dict, *, data_dir=None) -> dict:
        import threading
        import uuid
        args = check_job_args(kind, args)
        with self._lock:
            busy = self.running()
            if busy is not None:
                raise RuntimeError(f"Job {busy.id} ({busy.kind}) is still running: one job at a time. Wait for it "
                                   "(cutroom_job_status) or cancel it (cutroom_job_cancel).")
            job = _Job("job-" + uuid.uuid4().hex[:12], kind, args, float(self.time_caps.get(kind, 3600)),
                       self.clock)
            self._jobs[job.id] = job
            finished = [ident for ident, item in self._jobs.items() if item.state not in ("running", "stopping")]
            for old in finished[:-self.KEEP]:
                del self._jobs[old]
        if self.runner is None:
            ensure_qt()  # Here, on the caller's thread: the job's own thread cannot make Qt's application.
        runner = self.runner or (lambda kind, args, progress, cancel: run_job(
            kind, args, data_dir=data_dir, progress=progress, cancel=cancel))
        timer = threading.Timer(job.cap_s, self._time_up, (job,))
        timer.daemon = True

        def work():
            try:
                result = runner(job.kind, dict(job.args), job.report, job.cancel)
                job.result, job.state, job.percent = result, "done", 100
                job.message = (result or {}).get("summary", "Done.") if isinstance(result, dict) else "Done."
            except Exception as error:  # noqa: BLE001 - reported in the job's status
                if job.cancel.is_set() or isinstance(error, JobCancelled):
                    job.state = "cancelled"
                    job.error = job.reason or "The job was cancelled."
                else:
                    job.state, job.error = "failed", f"{type(error).__name__}: {error}"
                job.message = job.error
            finally:
                timer.cancel()
                job.ended = self.clock()
        job.thread = threading.Thread(target=work, name=f"cutroom-{job.id}", daemon=True)
        timer.start()
        job.thread.start()
        return job.snapshot()

    def _time_up(self, job: _Job) -> None:
        if job.state == "running":
            job.reason = f"The job reached its time cap ({job.cap_s / 60:g} minutes) and was stopped."
            job.state = "stopping"
            job.cancel.set()

    def _job(self, job_id) -> _Job:
        if not job_id:
            if not self._jobs:
                raise ValueError("No job was started.")
            return list(self._jobs.values())[-1]
        job = self._jobs.get(str(job_id))
        if job is None:
            raise ValueError(f"No job {job_id} (jobs are remembered while this server runs).")
        return job

    def status(self, job_id=None) -> dict:
        return self._job(job_id).snapshot()

    def cancel(self, job_id=None) -> dict:
        job = self._job(job_id)
        if job.state == "running":
            job.reason = "The job was cancelled."
            job.state = "stopping"
            job.message = "Stopping..."
            job.cancel.set()
        return job.snapshot()

    def wait(self, job_id=None, timeout: float | None = None) -> dict:
        job = self._job(job_id)
        if job.thread is not None:
            job.thread.join(timeout)
        return job.snapshot()

    def close(self, timeout: float = 30.0) -> None:
        """Cancel the running job and wait for it (at most ``timeout`` seconds)."""
        job = self.running()
        if job is not None:
            self.cancel(job.id)
            if job.thread is not None:
                job.thread.join(timeout)


CLI_SCRIPT = Path(__file__).resolve().with_name("cutroom_cli.py")


def _kill_tree(process) -> None:
    """Stop a job's worker process and what it started (FFmpeg): the worker's own process tree only."""
    import subprocess

    import proc_guard
    if os.name == "nt":
        proc_guard.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=30)
    if process.poll() is None:
        process.kill()


def _read_json_file(path: Path):
    import json
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_json_file(path: Path, data) -> None:
    import json
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8")
    os.replace(temporary, path)


def subprocess_runner(*, data_dir, policy_dir=None, python=None, poll_s: float = 0.25, grace_s: float = 15.0):
    """A JobManager runner that runs each job in its own process (``python`` cutroom_cli.py job-worker <folder>):
    the host's memory stays small and responsive, progress comes back through <folder>/progress.json, a cancel
    writes <folder>/cancel (the worker stops FFmpeg and cleans up) and, after ``grace_s`` seconds, the worker's
    process tree is stopped."""
    import shutil
    import subprocess
    import tempfile
    import time

    import proc_guard

    def run(kind, args, progress, cancel):
        folder = Path(tempfile.mkdtemp(prefix="cutroom-job-"))
        try:
            _write_json_file(folder / "job.json", {"kind": kind, "args": args, "data_dir": str(data_dir),
                                                   "policy_dir": str(policy_dir) if policy_dir else None})
            # PYTHONFAULTHANDLER: a native crash in the worker writes its stack to worker.log (reported below).
            environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONIOENCODING="utf-8",
                               PYTHONFAULTHANDLER="1")
            with open(folder / "worker.log", "wb") as log:
                # proc_guard: the worker (and the FFmpeg it starts) ends with this process, even after a crash.
                process = proc_guard.popen([python or sys.executable, "-B", str(CLI_SCRIPT), "job-worker",
                                            str(folder)], stdin=subprocess.DEVNULL, stdout=log,
                                           stderr=subprocess.STDOUT, cwd=str(CLI_SCRIPT.parent), env=environment,
                                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                asked = None
                while process.poll() is None:
                    if cancel.is_set():
                        if asked is None:
                            (folder / "cancel").write_text("cancel", encoding="utf-8")
                            asked = time.monotonic()
                        elif time.monotonic() - asked > grace_s:
                            _kill_tree(process)
                            break
                    state = _read_json_file(folder / "progress.json")
                    if isinstance(state, dict):
                        progress(state.get("percent"), state.get("words"))
                    time.sleep(poll_s)
                process.wait(timeout=60)
            answer = _read_json_file(folder / "result.json")
            if not isinstance(answer, dict):
                if cancel.is_set():
                    raise JobCancelled("The job was stopped.")
                output = (folder / "worker.log").read_text(encoding="utf-8", errors="replace")
                import crash_report  # Only here: the host records the worker's crash for its crash report.
                crash_report.record_child_crash(data_dir, f"job worker ({kind})", process.returncode, output)
                raise RuntimeError(f"The job's worker stopped without a result (exit code {process.returncode}: "
                                   f"{crash_report.exit_text(process.returncode)}): {output[-1500:].strip()}")
            if answer.get("ok"):
                return answer["result"]
            if answer.get("cancelled"):
                raise JobCancelled(answer.get("error") or "The job was cancelled.")
            raise RuntimeError(answer.get("error") or "The job failed.")
        finally:
            shutil.rmtree(folder, ignore_errors=True)
    return run


def work_in_folder(folder) -> int:
    """The worker side of subprocess_runner (cutroom_cli.py job-worker <folder>): run <folder>/job.json, report
    progress to progress.json, stop when <folder>/cancel appears, and write result.json. Returns 0."""
    import threading
    import time
    folder = Path(folder)
    job = _read_json_file(folder / "job.json") or {}
    cancel, finished = threading.Event(), threading.Event()
    if (folder / "cancel").exists():  # Cancelled before the worker was ready.
        cancel.set()

    def watch():
        while not finished.is_set():
            if (folder / "cancel").exists():
                cancel.set()
                return
            finished.wait(0.2)
    threading.Thread(target=watch, name="cutroom-job-cancel", daemon=True).start()
    last = [0.0, None]

    def progress(percent=None, words=None):
        now = time.monotonic()
        state = {"percent": percent if percent is not None else last[1], "words": words}
        if percent is not None:
            last[1] = percent
        if now - last[0] >= 0.3 or words:
            last[0] = now
            try:
                _write_json_file(folder / "progress.json", state)
            except OSError:
                pass
    try:
        result = run_job(str(job.get("kind")), job.get("args") or {}, data_dir=job.get("data_dir") or ".",
                         policy_dir=job.get("policy_dir"), progress=progress, cancel=cancel)
        answer = {"ok": True, "result": result}
    except Exception as error:  # noqa: BLE001 - reported to the host
        stopped = cancel.is_set() or isinstance(error, JobCancelled)
        answer = {"ok": False, "cancelled": stopped,
                  "error": (str(error) if stopped else f"{type(error).__name__}: {error}")}
    finally:
        finished.set()
    _write_json_file(folder / "result.json", answer)
    return 0


__all__ = ["run_plan", "load_plan", "configure", "snapshot", "restore", "project_summary", "probe", "JOB_KINDS",
           "JobManager", "JobCancelled", "run_job", "check_job_args", "subprocess_runner", "work_in_folder",
           "new_file"]
