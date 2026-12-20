"""Runtime responsiveness baseline: UI latency, stalls, paused frames, heavy prep.

Run sequentially with nothing else running (no tests, no other renders):

    .\\.venv\\Scripts\\python.exe -B -m benchmarks.runtime_profile --source test_media/sample_video.mp4 --output benchmarks/runtime-<label>.json

The source file is copied into a temporary folder and only the copy is used by
the editor; the original's SHA-256 is checked before/after. Generated media is
temporary. The report refuses to overwrite an existing file.

Phases (each labelled in the stall log):
  startup       MainWindow construction to first processed paint
  import        import_files() of the copied real source until the job ends
  paused        cold/warm paused frames through the real MainWindow/LivePreview
  scrub         mixed forward/backward seeks + effect edits, realistic spacing
  during_job    a seek while playback preparation runs (does the frame update?)
  save_open     project_store save/load of a large project + window replace
  engine        heavy 2 s render_project x4 with CPU clock/load sampling,
                probe_media x3, selected-range cold/unchanged/local-edit
"""
import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import traceback

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

import media_engine as engine  # noqa: E402


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def pct(values, q):
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return round(ordered[index], 2)


def summary(values):
    values = [v for v in values if v is not None]
    if not values:
        return {"n": 0}
    return {"n": len(values), "median": round(statistics.median(values), 2),
            "min": round(min(values), 2), "max": round(max(values), 2),
            "p50": pct(values, .5), "p95": pct(values, .95)}


class StallMonitor:
    """Main-thread heartbeat plus a watchdog that captures the blocking stack."""

    THRESHOLD = .100

    def __init__(self, app):
        self.app = app
        self.phase = "init"
        self.stalls = []
        self._last = time.perf_counter()
        self._samples = []
        self._main = threading.main_thread().ident
        self._stop = threading.Event()
        self.timer = QTimer()
        self.timer.setInterval(10)
        self.timer.timeout.connect(self._beat)
        self.timer.start()
        self.thread = threading.Thread(target=self._watch, daemon=True)
        self.thread.start()

    def _beat(self):
        now = time.perf_counter()
        gap = now - self._last
        if gap > self.THRESHOLD:
            stacks = [s for s in self._samples if self._last <= s[0] <= now]
            self.stalls.append({"phase": self.phase, "gap_ms": round(gap * 1000, 1),
                                "stack": stacks[0][1] if stacks else None})
        self._samples = [s for s in self._samples if s[0] > now - 5]
        self._last = now

    def _watch(self):
        captured_for = None
        while not self._stop.wait(.02):
            last = self._last
            if time.perf_counter() - last > self.THRESHOLD and captured_for != last:
                frame = sys._current_frames().get(self._main)
                if frame is not None:
                    stack = traceback.format_stack(frame)[-14:]
                    self._samples.append((time.perf_counter(), [line.strip() for line in stack]))
                captured_for = last

    def stop(self):
        self._stop.set()
        self.timer.stop()


def pump(app, seconds, until=None):
    """Process events while yielding the GIL (QTest.qWait starves workers)."""
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        app.processEvents()
        if until is not None and until():
            return True
        time.sleep(.003)
    app.processEvents()
    return until() if until is not None else True


def live_idle(window):
    lp = window.live_preview
    return lp.job is None and lp.pending is None and not lp.timer.isActive()


def run_ui(source_copy, report, app, monitor, root):
    from main_window import MainWindow
    from effects import new_effect  # noqa: F401  (keeps import cost out of timed phases)

    monitor.phase = "startup"
    started = time.perf_counter()
    window = MainWindow(data_dir=root / "appdata", offer_recovery=False)
    constructed = time.perf_counter()
    window.resize(1366, 768)
    window.show()
    app.processEvents()
    shown = time.perf_counter()
    report["startup"] = {"construct_ms": round((constructed - started) * 1000, 2),
                         "show_first_events_ms": round((shown - constructed) * 1000, 2),
                         "total_ms": round((shown - started) * 1000, 2)}
    window._error = lambda title, message: report.setdefault("ui_errors", []).append([title, message])

    monitor.phase = "import"
    started = time.perf_counter()
    window.import_files([source_copy])
    sync_ms = (time.perf_counter() - started) * 1000
    pump(app, 120, until=lambda: window.job is None)
    report["import"] = {"ui_thread_call_ms": round(sync_ms, 2),
                        "until_job_done_ms": round((time.perf_counter() - started) * 1000, 2)}
    source = window.editor.project.sources[0]

    # Heavy fixture: 3 x 2 s clips with blur/color/transform (historical effects).
    def setup():
        e = window.editor
        e.set_sequence_settings(width=source.width, height=source.height, fps=30)
        track = next(t.id for t in e.project.tracks if t.kind == "Video")
        for index in range(3):
            clip_id = e.add_clip(source.id, track, index * 2000, 30000 + index * 2000, 2000)
            for kind, params in (("blur", {"radius": 5}), ("color", {"exposure": -.25, "saturation": .8}),
                                 ("transform", {"scale": 1.05, "rotation": 3})):
                effect_id = e.add_effect(clip_id, kind)
                e.update_effect(clip_id, effect_id, params)
    window._edit(setup)
    window.quality_combo.setCurrentIndex(1)  # 360p, fixed, matches historical runs
    pump(app, 30, until=lambda: live_idle(window))
    clips = window.editor.project.clips

    lp = window.live_preview

    def timed_seek(position):
        t = time.perf_counter()
        window._seek_timeline(position)
        return (time.perf_counter() - t) * 1000

    def wait_token(token, limit=60):
        pump(app, limit, until=lambda: "presented_ms" in lp.metrics.get(token, {}) or
             ("render_ready_ms" in lp.metrics.get(token, {}) and live_idle(window)))
        pump(app, .05)
        return lp.metrics.get(token, {})

    monitor.phase = "paused"
    window._mode = "timeline"
    window._preview_revision = -1
    cold, warm, handler = [], [], []
    for position in (500, 2500, 4500):
        handler.append(timed_seek(position))
        cold.append(dict(wait_token(window._live_token)))
        for _ in range(2):
            # Different ms, same sampled frame -> must be a cache hit.
            handler.append(timed_seek(position + 3))
            warm.append(dict(wait_token(window._live_token)))
    strip = lambda rows: [{k: (round(v, 2) if isinstance(v, float) else v) for k, v in r.items() if k != "requested_at"} for r in rows]
    report["paused"] = {
        "cold": strip(cold), "warm": strip(warm),
        "cold_presented_ms": summary([r.get("presented_ms") for r in cold]),
        "warm_presented_ms": summary([r.get("presented_ms") for r in warm]),
        "seek_handler_ui_ms": summary(handler),
    }

    monitor.phase = "scrub"
    clip_id = clips[1].id
    color_id = window.editor.project.clip(clip_id).effects[1].id
    script = []
    positions = [2600, 2900, 3300, 3000, 2400, 2200, 2700, 3500, 3900, 3600,
                 3100, 2800, 4100, 4400, 4000, 3700, 2500, 2300, 2650, 3150]
    for index, position in enumerate(positions):
        script.append(("seek", position, 60 + (index * 37) % 90))
        if index % 4 == 3:
            script.append(("edit", -.25 - .02 * index, 120))
    first_token = lp.generation + 1
    handler_ms, events = [], []
    scrub_started = time.perf_counter()
    for kind, value, spacing in script:
        t = time.perf_counter()
        if kind == "seek":
            window._seek_timeline(value)
        else:
            window._edit(lambda v=value: window.editor.update_effect(clip_id, color_id, {"exposure": v}))
        cost = (time.perf_counter() - t) * 1000
        handler_ms.append(cost)
        events.append({"kind": kind, "value": value, "handler_ms": round(cost, 2), "token": window._live_token})
        pump(app, spacing / 1000)
    last_event = time.perf_counter()
    final_token = window._live_token
    final = wait_token(final_token, 90)
    settle_ms = (time.perf_counter() - last_event) * 1000
    tokens = [lp.metrics[t] for t in sorted(lp.metrics) if t >= first_token]
    presented = [m for m in tokens if "presented_ms" in m]
    report["scrub"] = {
        "events": len(script), "duration_ms": round((last_event - scrub_started) * 1000, 2),
        "handler_ui_ms": summary(handler_ms),
        "seek_handler_ui_ms": summary([e["handler_ms"] for e in events if e["kind"] == "seek"]),
        "edit_handler_ui_ms": summary([e["handler_ms"] for e in events if e["kind"] == "edit"]),
        "requests": len(tokens), "frames_presented": len(presented),
        "presented_ms": summary([m["presented_ms"] for m in presented]),
        "queue_ms": summary([m.get("queue_ms") for m in tokens]),
        "worker_ms": summary([m.get("worker_ms") for m in tokens]),
        "final_frame_presented_ms": round(final.get("presented_ms", -1), 2),
        "settle_after_last_event_ms": round(settle_ms, 2),
        "settle_over_median_worker": round(settle_ms / statistics.median([m["worker_ms"] for m in tokens if "worker_ms" in m] or [1]), 3),
        "cache_hits": sum(1 for m in tokens if m.get("cache_hit")),
        "events_detail": events,
    }

    monitor.phase = "during_job"
    # Make the prepared preview stale, then start playback prep and seek during it.
    window._edit(lambda: window.editor.update_effect(clip_id, color_id, {"exposure": -.31}))
    pump(app, 30, until=lambda: live_idle(window))
    prep_started = time.perf_counter()
    window.prepare_timeline(autoplay=False)
    pump(app, 1.0)
    job_running = window.job is not None
    before_tokens = lp.generation
    t = time.perf_counter()
    window._seek_timeline(5300)
    seek_handler = (time.perf_counter() - t) * 1000
    new_request = lp.generation != before_tokens
    token = window._live_token
    got = {}
    if new_request:
        pump(app, 120, until=lambda: "presented_ms" in lp.metrics.get(token, {}))
        got = dict(lp.metrics.get(token, {}))
    frame_ms = (time.perf_counter() - t) * 1000
    still_running = window.job is not None
    # Also: an effect edit during the job.
    t = time.perf_counter()
    window._edit(lambda: window.editor.update_effect(clip_id, color_id, {"exposure": -.33}))
    edit_handler = (time.perf_counter() - t) * 1000
    token2 = window._live_token
    edit_new_request = token2 != token
    got2 = {}
    if edit_new_request:
        pump(app, 120, until=lambda: "presented_ms" in lp.metrics.get(token2, {}))
        got2 = dict(lp.metrics.get(token2, {}))
    edit_frame_ms = (time.perf_counter() - t) * 1000
    pump(app, 240, until=lambda: window.job is None)
    report["during_job"] = {
        "job_running_at_seek": job_running,
        "seek_handler_ui_ms": round(seek_handler, 2),
        "seek_created_live_request": new_request,
        "seek_frame_presented_ms": round(got.get("presented_ms", -1), 2) if got else None,
        "seek_wall_until_presented_or_given_up_ms": round(frame_ms, 2),
        "seek_queue_ms": got.get("queue_ms"), "seek_thread_start_ms": got.get("thread_start_ms"),
        "seek_worker_ms": got.get("worker_ms"),
        "job_still_running_after_frame": still_running,
        "edit_handler_ui_ms": round(edit_handler, 2),
        "edit_created_live_request": edit_new_request,
        "edit_frame_presented_ms": round(got2.get("presented_ms", -1), 2) if got2 else None,
        "edit_wall_ms": round(edit_frame_ms, 2),
        "prep_total_ms": round((time.perf_counter() - prep_started) * 1000, 2),
        "note": "Baseline: _request_live_frame returns early while self.job is set; edits/seeks during a job do not update the monitor.",
    }

    monitor.phase = "save_open"
    from project import Clip
    import project_store
    big = deepcopy(window.editor.project)
    template = big.clips[0]
    track = template.track_id
    big.clips = [Clip(f"bench-{i}", template.source_id, track, i * 1000, 30000 + (i % 200) * 1000, 1000,
                      deepcopy(template.effects)) for i in range(300)]
    big.validate()
    save_ms, load_ms = [], []
    for index in range(3):
        target = root / f"big-{index}.cutroom"
        t = time.perf_counter()
        project_store.save_project(big, target)
        save_ms.append((time.perf_counter() - t) * 1000)
        t = time.perf_counter()
        loaded = project_store.load_project(target)
        load_ms.append((time.perf_counter() - t) * 1000)
    window.live_preview.cancel()
    replace_ms = []
    for index in range(3):
        t = time.perf_counter()
        window._replace_project(deepcopy(loaded), saved=True)
        replace_ms.append((time.perf_counter() - t) * 1000)
        pump(app, .3)
    t = time.perf_counter()
    window.timeline.set_selected(loaded.clips[150].id)
    window._edit(lambda: window.editor.update_effect(loaded.clips[150].id, loaded.clips[150].effects[1].id, {"exposure": -.4}))
    big_edit_ms = (time.perf_counter() - t) * 1000
    pump(app, 2)
    report["save_open"] = {"clips": len(big.clips), "save_ms": summary(save_ms), "load_ms": summary(load_ms),
                           "window_replace_project_ms": summary(replace_ms),
                           "single_edit_on_300_clip_project_ui_ms": round(big_edit_ms, 2),
                           "file_bytes": (root / "big-0.cutroom").stat().st_size}
    window.live_preview.stop()
    if window.job:
        window.job.cancel()
        pump(app, 30, until=lambda: window.job is None)
    window.editor.mark_saved()
    window.close()
    window.deleteLater()
    app.processEvents()


def cpu_sampler(path):
    counters = [r"\Processor Information(_Total)\% Processor Performance",
                r"\Processor Information(_Total)\Processor Frequency",
                r"\Processor(_Total)\% Processor Time"]
    return subprocess.Popen(["typeperf", *counters, "-si", "1", "-o", str(path), "-f", "CSV", "-y"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **engine._process_options())


def parse_typeperf(path):
    rows = []
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {}
    for line in lines[1:]:
        cells = [c.strip('"') for c in line.split('","')]
        try:
            rows.append([float(c) for c in cells[1:4]])
        except ValueError:
            continue
    if not rows:
        return {}
    perf, freq, busy = zip(*rows)
    return {"samples": len(rows), "processor_performance_pct": summary(perf),
            "frequency_mhz": summary(freq), "total_cpu_busy_pct": summary(busy)}


def process_cpu():
    command = ("Get-Process | Where-Object { $_.CPU -ne $null } | "
               "Select-Object Id,ProcessName,CPU | ConvertTo-Json -Compress")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True,
                             text=True, timeout=60, **engine._process_options()).stdout
        return {(p["Id"], p["ProcessName"]): p["CPU"] for p in json.loads(out)}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {}


def top_other_cpu(before, after, seconds):
    deltas = []
    for key, value in after.items():
        if key[1].lower() in ("ffmpeg", "python", "typeperf", "powershell"):
            continue
        delta = value - before.get(key, value if key not in before else before[key])
        if key not in before:
            delta = value
        if delta > .5:
            deltas.append({"process": key[1], "pid": key[0], "cpu_s": round(delta, 2),
                           "avg_cores": round(delta / max(seconds, .001), 2)})
    return sorted(deltas, key=lambda d: -d["cpu_s"])[:6]


def run_engine(source_copy, report, root, heavy_runs):
    from benchmarks.render_cost_profile import fixture
    from project import Clip
    from render_ranges import FrameRange, prepare_range

    probe = []
    for _ in range(3):
        t = time.perf_counter()
        engine.probe_media(source_copy)
        probe.append((time.perf_counter() - t) * 1000)
    report["probe_ms"] = summary(probe)

    try:
        power = subprocess.run(["powershell", "-NoProfile", "-Command",
                                "(Get-CimInstance Win32_Battery | Select-Object BatteryStatus,EstimatedChargeRemaining | ConvertTo-Json -Compress); "
                                "(powercfg /getactivescheme)"], capture_output=True, text=True, timeout=60,
                               **engine._process_options()).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        power = ""
    report["power_state"] = power

    project = fixture(source_copy)
    runs = []
    for index in range(heavy_runs):
        sampler_path = root / f"cpu-{index}.csv"
        before = process_cpu()
        sampler = cpu_sampler(sampler_path)
        time.sleep(1.2)
        t = time.perf_counter()
        engine.render_project(project, root / f"heavy-{index}.mp4", height=360)
        elapsed = time.perf_counter() - t
        time.sleep(1.1)
        sampler.terminate()
        sampler.wait(10)
        after = process_cpu()
        runs.append({"ms": round(elapsed * 1000, 2), "cpu": parse_typeperf(sampler_path),
                     "other_processes_cpu": top_other_cpu(before, after, elapsed + 2.3)})
        print("heavy", index, runs[-1]["ms"], flush=True)
    report["heavy_prep_2s"] = {"runs": runs, "ms": summary([r["ms"] for r in runs]),
                               "workers": engine.RENDER_FILTER_THREADS, "height": 360}

    project = fixture(source_copy)
    template = project.clips[0]
    project.clips = [Clip(f"clip-{i}", template.source_id, "v1", i * 2000, template.in_ms + i * 2000,
                          2000, deepcopy(template.effects)) for i in range(3)]
    window = FrameRange(0, 180)
    t = time.perf_counter()
    result = prepare_range(project, window, root / "range-cache", height=360)
    cold = {"ms": round((time.perf_counter() - t) * 1000, 2), "rendered": result.rendered_segments}
    unchanged = []
    for _ in range(3):
        t = time.perf_counter()
        r = prepare_range(project, window, root / "range-cache", height=360)
        unchanged.append({"ms": round((time.perf_counter() - t) * 1000, 2), "hit": r.cache_hit})
    local = []
    for index in range(3):
        project.clips[1].effects[1].params["exposure"] = -.3 - index * .05
        t = time.perf_counter()
        r = prepare_range(project, window, root / "range-cache", height=360)
        local.append({"ms": round((time.perf_counter() - t) * 1000, 2), "rendered": r.rendered_segments,
                      "reused": r.reused_segments})
    report["selected_range_6s"] = {"cold": cold, "unchanged": unchanged, "local_edit": local,
                                   "unchanged_ms": summary([u["ms"] for u in unchanged]),
                                   "local_edit_ms": summary([u["ms"] for u in local])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--heavy-runs", type=int, default=4)
    parser.add_argument("--skip-engine", action="store_true")
    parser.add_argument("--young-fraction", type=float, default=None,
                        help="Override LivePreview.YOUNG_FRACTION (A/B scheduling comparisons).")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a fresh report filename.")
    original = digest(args.source)
    code = {name: digest(Path(engine.__file__).parent / name) for name in
            ("media_engine.py", "live_preview.py", "main_window.py", "render_ranges.py", "frame_identity.py")}
    report = {"source_sha256": original, "implementation_sha256": code,
              "renderer": engine.RENDER_CACHE_VERSION, "workers": engine.RENDER_FILTER_THREADS,
              "platform": sys.platform, "qt_platform": os.environ.get("QT_QPA_PLATFORM"),
              "started": time.strftime("%Y-%m-%d %H:%M:%S"),
              "method": "Sequential; no tests or other renders running. Offscreen Qt. Event pumping yields the GIL "
                        "(processEvents + 3 ms sleep). 360p fixed preview. Heavy fixture: blur 5, exposure -.25, "
                        "saturation .8, scale 1.05, rotation 3 on real 576x432 H.264 source."}
    if args.young_fraction is not None:
        import live_preview
        live_preview.LivePreview.YOUNG_FRACTION = args.young_fraction
        report["young_fraction"] = args.young_fraction
    app = QApplication.instance() or QApplication([])
    QMessageBox.exec = lambda self: QMessageBox.StandardButton.Ok
    monitor = StallMonitor(app)
    with tempfile.TemporaryDirectory(prefix="cutroom-runtime-profile-") as directory:
        root = Path(directory)
        copy = root / "source.mp4"
        shutil.copyfile(args.source, copy)
        try:
            run_ui(copy, report, app, monitor, root)
        finally:
            monitor.phase = "engine"
        if not args.skip_engine:
            run_engine(copy, report, root, args.heavy_runs)
        monitor.stop()
        report["ui_stalls_over_100ms"] = [s for s in monitor.stalls if s["phase"] != "engine"]
        report["ui_stall_count_by_phase"] = {}
        for stall in report["ui_stalls_over_100ms"]:
            phase = report["ui_stall_count_by_phase"].setdefault(stall["phase"], {"count": 0, "max_ms": 0})
            phase["count"] += 1
            phase["max_ms"] = max(phase["max_ms"], stall["gap_ms"])
    assert digest(args.source) == original, "SOURCE MEDIA CHANGED"
    assert code == {name: digest(Path(engine.__file__).parent / name) for name in code}, "Implementation changed during run"
    report["source_unchanged"] = report["implementation_unchanged"] = True
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    print(json.dumps({k: report.get(k) for k in ("startup", "import", "paused", "during_job", "save_open", "heavy_prep_2s", "probe_ms")}, default=str)[:3000])


if __name__ == "__main__":
    main()
