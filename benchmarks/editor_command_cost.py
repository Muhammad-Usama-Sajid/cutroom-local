"""What one Editor command costs on a long edited talk (audit of 14 November 2026, item 5).

The project: one 1-hour talk with a word-timed transcript (about 9 000 words, the owner's Bayan), N/2 talk pieces on
V1 and N/2 captions on V2 (each caption has its own graphic, as Cutroom makes them). Each case runs a command, then
undoes it (not timed), so the project keeps its size; the median of a few rounds is printed in milliseconds.

    .venv\\Scripts\\python.exe -B benchmarks\\editor_command_cost.py [--clips 120 1200 5000] [--rounds 7]
        [--no-words] [--ab] [--json out.json]

--ab runs every case on both paths in the same process, alternating: "fast" (Editor.fast_changes, copy on write and
a check of what changed) and "classic" (the whole project copied and checked, as before 15 November 2026). On code
without Editor.fast_changes both columns are the classic path. A busy PC gives relative numbers only.
"""

import argparse
import json
import os
from pathlib import Path
import statistics
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from effects import Graphic  # noqa: E402
from project import Clip, Editor, Project, Source  # noqa: E402

TALK_MS = 3_600_000


def build(clips: int, words: bool) -> Editor:
    project = Project.new("Long talk")
    talk = Source("src-talk", str(ROOT / "talk.mp4"), "talk.mp4", "Video", TALK_MS, True, True, 1920, 1080, 30.0)
    if words:
        talk.transcript_words = [[n * 400, n * 400 + 350, f"word{n % 97}"] for n in range(9000)]
        talk.transcript = [[n * 6000, n * 6000 + 5800, f"A line of the talk, number {n}."] for n in range(600)]
    project.sources.append(talk)
    pieces = clips // 2
    step = (TALK_MS - 3000) // max(1, pieces)
    for n in range(pieces):
        project.clips.append(Clip(f"talk-{n}", talk.id, "v1", n * 3000, n * step, 2500))
        graphic = Graphic(kind="text", text=f"Caption number {n} of the talk")
        source = Source(f"cap-src-{n}", "", f"cap{n}", "Graphic", 2900, True, False, 1920, 1080, graphic=graphic)
        project.sources.append(source)
        project.clips.append(Clip(f"cap-{n}", source.id, "v2", n * 3000, 0, 2900))
    return Editor(project)


def cases(editor: Editor, pieces: int):
    middle = pieces // 2
    talk = f"talk-{middle}"
    caption = f"cap-{middle}"
    end = pieces * 3000 + 10_000
    clip = editor.project.clip(talk)
    graphic = editor.project.source(f"cap-src-{middle}").graphic
    changed = Graphic(**{**graphic.__dict__, "text": "A fixed caption"})
    return {
        "move caption": lambda: editor.move_clip(caption, editor.project.clip(caption).start_ms + 7),
        "trim talk piece": lambda: editor.trim_clip(talk, clip.in_ms + 100, clip.in_ms + 2400),
        "split talk piece": lambda: editor.split_clip(talk, clip.start_ms + 1000),
        "add talk piece": lambda: editor.add_clip("src-talk", "v1", end, 1000, 2000),
        "edit caption text": lambda: editor.update_graphic(caption, changed),
        "volume key": lambda: editor.set_volume_key(talk, 500, -3.0),
        "remove caption": lambda: editor.remove_clip(caption),
        "add marker": lambda: editor.add_marker(5000, "Here"),
    }


def measure(editor: Editor, run, fast: bool) -> tuple[float, float]:
    """(command ms, undo ms) on the chosen path."""
    Editor.fast_changes = fast
    start = time.perf_counter()
    run()
    command = time.perf_counter() - start
    start = time.perf_counter()
    editor.undo()
    undo = time.perf_counter() - start
    return command * 1000, undo * 1000


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--clips", type=int, nargs="+", default=[120, 1200, 5000])
    parser.add_argument("--rounds", type=int, default=7)
    parser.add_argument("--no-words", action="store_true")
    parser.add_argument("--ab", action="store_true")
    parser.add_argument("--json")
    args = parser.parse_args()
    had_switch = hasattr(Editor, "fast_changes")
    results = {}
    for count in args.clips:
        editor = build(count, not args.no_words)
        table = cases(editor, count // 2)
        paths = ("fast", "classic") if args.ab else ("fast",)
        timings = {(name, path): ([], []) for name in table for path in paths}
        for _ in range(args.rounds):
            for name, run in table.items():
                for path in paths:
                    command, undo = measure(editor, run, path == "fast")
                    timings[name, path][0].append(command)
                    timings[name, path][1].append(undo)
        print(f"\n{count} clips ({len(editor.project.sources)} sources), median of {args.rounds}, ms"
              + ("" if had_switch else " - this code has no fast path: every column is the classic path"))
        header = "".join(f"{path + ' cmd':>14}{path + ' undo':>14}" for path in paths)
        print(f"{'case':<20}{header}")
        for name in table:
            row = ""
            for path in paths:
                command, undo = timings[name, path]
                row += f"{statistics.median(command):>14.2f}{statistics.median(undo):>14.2f}"
                results.setdefault(str(count), {}).setdefault(name, {})[path] = {
                    "command_ms": round(statistics.median(command), 3), "undo_ms": round(statistics.median(undo), 3)}
            print(f"{name:<20}{row}")
    if had_switch:
        Editor.fast_changes = True
    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
