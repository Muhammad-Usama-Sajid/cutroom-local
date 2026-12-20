"""Timeline repaint cost with a long edited talk: 600 talk pieces + 600 caption clips in a 1600 x 420 view (audit of
14 November 2026, item 7).

Two numbers per case, the median of a few rounds:
- full repaint: the whole view drawn (an edit, zoom, scroll or selection change);
- playhead move: set_playhead one frame on (33 ms) and let Qt paint what it was asked to - what happens for every
  frame shown during playback.
Cases: zoomed to fit (all 1 200 clips visible) and zoomed in (about 20 clips), each without and with the head
thumbnails and waveforms.

    .venv\\Scripts\\python.exe -B benchmarks\\timeline_paint.py [--module path\\to\\timeline_widget.py] [--rounds 7]

--module loads another copy of timeline_widget.py (for example the one before the layer picture) for an A/B run.
Offscreen; no network; a busy PC gives relative numbers only (run A and B alternately).
"""

import argparse
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtGui import QColor, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


def load_widget_class(module_path: str | None):
    if not module_path:
        from timeline_widget import TimelineWidget
        return TimelineWidget
    spec = importlib.util.spec_from_file_location("timeline_widget_under_test", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.TimelineWidget


def build_project(folder: Path):
    from effects import Graphic
    from project import Editor, Project, Source
    media = folder / "talk.mp4"
    media.write_bytes(b"not decoded by the view")  # Present, so the clips are not drawn as missing media.
    editor = Editor(Project.new("Paint"))
    talk = editor.add_source(Source(id="src-talk", name="talk.mp4", path=str(media), media_type="Video",
                                    duration_ms=3_600_000, has_video=True, has_audio=True, width=1920, height=1080,
                                    fps=30.0))
    editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=3000)
    editor.add_graphic(Graphic(kind="text", text="caption 0"), "v2", 0, 2900, name="cap0")
    # The other 599 pairs are copies of these two in the saved form (adding 1 200 clips one by one through the
    # Editor takes about 90 s; the picture is the same).
    data = editor.project.to_dict()
    talk_clip, caption_clip = data["clips"]
    caption_source = next(source for source in data["sources"] if source["id"] == caption_clip["source_id"])
    for n in range(1, 600):
        data["clips"].append({**talk_clip, "id": f"talk-{n}", "start_ms": n * 3000, "in_ms": n * 5000})
        source_id = f"caption-source-{n}"
        data["sources"].append({**caption_source, "id": source_id, "name": f"cap{n}"})
        data["clips"].append({**caption_clip, "id": f"caption-{n}", "source_id": source_id, "start_ms": n * 3000})
    return Project.from_dict(data)


def median(values):
    values = sorted(values)
    return values[len(values) // 2]


def measure(widget, app, rounds: int) -> tuple[float, float]:
    """(full repaint ms, playhead move ms)."""
    full = []
    for _ in range(rounds):
        widget.viewport().update()
        start = time.perf_counter()
        app.processEvents()
        full.append((time.perf_counter() - start) * 1000)
    moves = []
    base = widget._playhead
    for step in range(1, rounds + 1):
        start = time.perf_counter()
        widget.set_playhead(base + step * 33)
        app.processEvents()
        moves.append((time.perf_counter() - start) * 1000)
    return median(full), median(moves)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--module", help="another timeline_widget.py to measure (A/B)")
    parser.add_argument("--rounds", type=int, default=7)
    parser.add_argument("--json", help="write the numbers to this file too")
    args = parser.parse_args()
    app = QApplication.instance() or QApplication([])
    widget_class = load_widget_class(args.module)
    results = {}
    with tempfile.TemporaryDirectory(prefix="cutroom_timeline_paint_") as folder:
        project = build_project(Path(folder))
        widget = widget_class()
        widget.resize(1600, 420)
        widget.set_project(project)
        widget.show()
        app.processEvents()
        import numpy as np
        peaks = np.random.default_rng(1).integers(0, 255, 3600 * 100).astype(np.uint8).tobytes()
        for zoom_label, zoom in (("fit", None), ("zoomed_in", 40.0)):
            if zoom is None:
                widget.zoom_to_fit()
            else:
                widget.set_zoom(zoom)
            # The playhead well inside the view, so a move never scrolls.
            left_ms = widget.horizontalScrollBar().value() * 1000 / widget.zoom()
            widget.set_playhead(round(left_ms + 2_000))
            for extras in (False, True):
                widget.thumbnails.clear()
                widget.waveforms.clear()
                if extras:
                    thumb = QPixmap(320, 180)
                    thumb.fill(QColor("#336699"))
                    widget.thumbnails["src-talk"] = thumb
                    widget.waveforms["src-talk"] = peaks
                app.processEvents()
                full, move = measure(widget, app, args.rounds)
                name = f"{zoom_label}{'_thumbs_waves' if extras else ''}"
                results[name] = {"full_ms": round(full, 2), "playhead_move_ms": round(move, 2)}
                print(f"{name:24s} full repaint {full:8.1f} ms   playhead move {move:8.2f} ms", flush=True)
        widget.close()
    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
