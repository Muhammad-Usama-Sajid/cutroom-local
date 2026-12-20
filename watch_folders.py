"""Watch folders for Auto Edit (Continue Build Instructions section 2: "A folder can be linked to a recipe. New files
are analyzed and planned automatically and wait in a review queue").

A watch is {"id", "folder", "goal", "recipe", "enabled"}. While Cutroom runs it looks at each enabled folder every
half minute for new video or sound files that have stopped growing (the same size at two looks, so a recording
still being copied is left alone). Each new file gets its own project in <data>/watch/projects (the file on a
timeline the file's size and rate), then the watch's goal is planned (with the Auto Edit model, or the rules for
"Clean a talk" when no model is reachable) or its recipe's steps are checked; the plan waits in the review queue
(<data>/watch/queue.json). Nothing is applied before the owner reviews it, and the watched files are never moved,
renamed or changed.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import time
import uuid

MEDIA_SUFFIXES = {".mp4", ".mov", ".mkv", ".m4v", ".webm", ".avi", ".mts", ".m2ts", ".ogv",
                  ".wav", ".mp3", ".m4a", ".flac", ".ogg", ".oga"}
INTERVAL_S = 30


class WatchError(ValueError):
    """Readable; safe to show."""


def _key(path: Path) -> str:
    return os.path.normcase(str(Path(path).resolve()))


class WatchStore:
    def __init__(self, data_dir):
        self.folder = Path(data_dir) / "watch"

    # ----- files
    def _read(self, name: str, default):
        try:
            value = json.loads((self.folder / name).read_text(encoding="utf-8"))
            return value if isinstance(value, type(default)) else default
        except (OSError, ValueError):
            return default

    def _write(self, name: str, value) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        temporary = self.folder / f"{name}.tmp"
        temporary.write_text(json.dumps(value, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, self.folder / name)

    # ----- watches
    def watches(self) -> list[dict]:
        return [w for w in self._read("watches.json", []) if isinstance(w, dict) and w.get("folder")]

    def add(self, folder, *, goal: str = "clean_talk", recipe: str = "") -> dict:
        folder = Path(folder)
        if not folder.is_dir():
            raise WatchError("Choose an existing folder to watch.")
        if any(_key(Path(w["folder"])) == _key(folder) for w in self.watches()):
            raise WatchError("This folder is watched already.")
        from auto_plan import GOALS
        if not recipe and goal not in GOALS:
            raise WatchError("Choose an Auto Edit goal or a recipe for the folder.")
        watch = {"id": uuid.uuid4().hex[:12], "folder": str(folder), "goal": goal, "recipe": recipe,
                 "enabled": True, "added": time.strftime("%Y-%m-%d %H:%M:%S")}
        self._write("watches.json", self.watches() + [watch])
        # Files already in the folder are not new: only what arrives from now on is planned.
        seen = self._read("seen.json", {})
        for path in self._media(folder):
            seen[_key(path)] = {"status": "before watch", "size": path.stat().st_size}
        self._write("seen.json", seen)
        return watch

    def remove(self, watch_id: str) -> None:
        self._write("watches.json", [w for w in self.watches() if w.get("id") != watch_id])

    def set_enabled(self, watch_id: str, enabled: bool) -> None:
        watches = self.watches()
        for watch in watches:
            if watch.get("id") == watch_id:
                watch["enabled"] = bool(enabled)
        self._write("watches.json", watches)

    # ----- finding new files
    @staticmethod
    def _media(folder: Path) -> list[Path]:
        try:
            return sorted(path for path in Path(folder).iterdir()
                          if path.is_file() and path.suffix.lower() in MEDIA_SUFFIXES and not path.name.startswith("."))
        except OSError:
            return []

    def new_files(self) -> list[tuple[dict, Path]]:
        """(watch, file) for files that are new and have stopped growing (the same size as at the previous look).
        A ready file stays known at its size: the window plans one file per look, and the others must not have to
        prove again at the next look that they stopped growing."""
        seen = self._read("seen.json", {})
        pending = self._read("growing.json", {})
        ready, still = [], {}
        for watch in self.watches():
            if not watch.get("enabled", True):
                continue
            for path in self._media(Path(watch["folder"])):
                key = _key(path)
                if key in seen:
                    continue
                try:
                    size = path.stat().st_size
                except OSError:
                    continue
                still[key] = size
                if pending.get(key) == size and size > 0:
                    ready.append((watch, path))
        self._write("growing.json", still)
        return ready

    def plan_again(self, item_id: str) -> dict | None:
        """A queue item that could not be planned: forget the file's "failed" mark, so the next look plans it again
        (at its size now: no waiting for it to stop growing), and take the item off the waiting list. Returns it."""
        item = next((entry for entry in self.queue() if entry.get("id") == item_id), None)
        if item is None:
            return None
        path = Path(item.get("file", ""))
        seen = self._read("seen.json", {})
        seen.pop(_key(path), None)
        self._write("seen.json", seen)
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        if size:
            pending = self._read("growing.json", {})
            pending[_key(path)] = size
            self._write("growing.json", pending)
        self.finish(item_id, "planned again")
        return item

    def mark(self, path: Path, status: str) -> None:
        seen = self._read("seen.json", {})
        try:
            size = Path(path).stat().st_size
        except OSError:
            size = 0
        seen[_key(path)] = {"status": status, "size": size, "at": time.strftime("%Y-%m-%d %H:%M:%S")}
        self._write("seen.json", seen)

    # ----- projects and the review queue
    def project_for(self, path: Path) -> Path:
        """A new project with the file on its timeline, in <data>/watch/projects."""
        return project_for_file(path, self.folder / "projects")

    def queue(self) -> list[dict]:
        return [item for item in self._read("queue.json", []) if isinstance(item, dict)]

    def enqueue(self, watch: dict, path: Path, project: Path, plan: dict | None, error: str = "") -> dict:
        item = {"id": uuid.uuid4().hex[:12], "watch": watch.get("id"), "file": str(path), "project": str(project),
                "goal": watch.get("goal"), "recipe": watch.get("recipe", ""), "plan": plan, "error": error,
                "status": "waiting", "created": time.strftime("%Y-%m-%d %H:%M:%S")}
        self._write("queue.json", self.queue() + [item])
        return item

    def finish(self, item_id: str, status: str) -> None:
        """"applied", "dismissed" or "planned again": the item leaves the waiting list (kept for the record)."""
        items = self.queue()
        for item in items:
            if item["id"] == item_id:
                item["status"] = status
                item["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
        self._write("queue.json", items)

    def waiting(self) -> list[dict]:
        return [item for item in self.queue() if item.get("status") == "waiting"]


def project_for_file(path: Path, folder: Path) -> Path:
    """A new project in ``folder`` with the file on its timeline (the sequence takes the file's picture size and
    rate). The same file always gets the same project name, and an existing project is never overwritten."""
    from media_engine import probe_media
    from project import Editor, Project
    from project_store import save_new_project
    source = probe_media(path)
    editor = Editor(Project.new(Path(path).stem[:60] or "Media file"))
    if source.has_video and source.width and source.height:
        fps = round(source.fps) if source.fps and abs(source.fps - round(source.fps)) < 0.01 else 30
        editor.set_sequence_settings(width=source.width - source.width % 2, height=source.height - source.height % 2,
                                     fps=fps if 1 <= fps <= 120 else 30)
    source_id = editor.add_source(source)
    track = "v1" if source.has_video else "a1"
    editor.add_clip(source_id, track, start_ms=0, in_ms=0, duration_ms=source.duration_ms)
    digest = hashlib.sha256(_key(path).encode("utf-8")).hexdigest()[:8]
    target = Path(folder) / f"{Path(path).stem[:60]}-{digest}.cutroom"
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():  # The same file again (after being dismissed): its first project stays.
        save_new_project(editor.project, target)
    return target


def plan_file(store: WatchStore, watch: dict, path: Path, provider=None, *, placeholders=None, recipes=None,
              cancel_event=None, context=None) -> dict:
    """Make the project for a new file and its plan; queue it for review. Returns the queue item.

    ``context(project, goal, placeholders)`` (Vidu, step 10) gives the agent runtime's context: the plan is then
    made and checked by the runtime with the owner's rules and memory, and its trace is kept beside the project."""
    import auto_plan
    from project_store import load_project
    project_path = store.project_for(path)
    project = load_project(project_path)
    if placeholders is None:  # The caption style for this file's own sequence size.
        from motion_templates import default_caption
        placeholders = {"caption_template": default_caption(project)}
    plan, error = None, ""
    if context is not None and not watch.get("recipe"):
        try:
            plan = _plan_with_runtime(project, project_path, watch, provider, placeholders, context, cancel_event)
        except Exception as failure:  # noqa: BLE001 - the queue shows why; the file is not lost
            error = str(failure)
        item = store.enqueue(watch, path, project_path, plan.to_dict() if plan is not None else None, error)
        store.mark(path, "planned" if plan is not None else "failed")
        return item
    try:
        if watch.get("recipe"):
            if recipes is None:
                raise WatchError("The recipe store is not available.")
            from recipe_params import bind, for_one_clip
            data = recipes.load(watch["recipe"])
            bound = bind(data.get("steps", []), for_one_clip(data.get("params", []), project))
            steps = [auto_plan.Step(step["cmd"], step.get("args", {}), f"Recipe '{watch['recipe']}'", 0.9)
                     for step in bound]
            plan = auto_plan.Plan(watch.get("goal") or "clean_talk", f"Recipe: {watch['recipe']}",
                                  auto_plan.dry_run(project, steps, placeholders), "recipe", watch["recipe"])
        elif provider is not None:
            plan = auto_plan.make_plan(provider, project, watch["goal"], placeholders=placeholders)
        elif watch["goal"] == "clean_talk":
            import planner
            clip = project.clips[0]
            speech = planner.speech_segments(project.source(clip.source_id).path, cancel_event)
            ranges = auto_plan.pauses(speech, clip.in_ms, clip.in_ms + clip.duration_ms)
            plan = auto_plan.rules_plan(project, clip.id, ranges)
        else:
            raise WatchError("This goal needs a model: Auto Edit > Model Settings.")
    except Exception as failure:  # noqa: BLE001 - the queue shows why; the file is not lost
        error = str(failure)
    item = store.enqueue(watch, path, project_path, plan.to_dict() if plan is not None else None, error)
    store.mark(path, "planned" if plan is not None else "failed")
    return item


def _plan_with_runtime(project, project_path: Path, watch: dict, provider, placeholders: dict, context, cancel_event):
    """The watched file's plan through the agent runtime (model) or the rules plan through the same checks."""
    import agent_runtime
    import auto_plan
    import rules_engine
    goal = watch.get("goal") or "clean_talk"
    ctx = context(project, goal, placeholders)
    if provider is not None:
        plan, trace = agent_runtime.run(provider, project, goal, ctx, cancel_event=cancel_event)
    elif goal == "clean_talk":
        import planner
        clip = project.clips[0]
        source = project.source(clip.source_id)
        speech = planner.speech_segments(source.path, cancel_event)
        minimum, _rule = rules_engine.setting(ctx.rules, "cutting.pause_min_ms", 700)
        handle, _rule = rules_engine.setting(ctx.rules, "cutting.handle_ms", auto_plan.HANDLE_MS)
        ranges = auto_plan.pauses(speech, clip.in_ms, clip.in_ms + clip.duration_ms, minimum_ms=int(minimum),
                                  handle_ms=int(handle))
        ranges = rules_engine.respect_words(ranges, source.transcript_words, int(handle))
        plan, trace = agent_runtime.rules_run(project, auto_plan.rules_plan(project, clip.id, ranges), ctx)
    else:
        raise WatchError("This goal needs a model: Auto Edit > Model Settings.")
    agent_runtime.TraceStore(project_path.parent, project_path).append(trace)
    return plan


__all__ = ["INTERVAL_S", "MEDIA_SUFFIXES", "WatchError", "WatchStore", "plan_file", "project_for_file"]
