"""Alternating old / new runs of one engine change (plan v2 B4 part 2; decision R22: measure first, change one
thing, measure again with the same case). Each round runs the old behaviour and the new one back to back on the
same synthetic media (engine_profile.make_media), so a change in the PC's state hits both alike.

    python -B benchmarks/engine_ab.py --case title|decode_seek|long|layers_alike [--rounds 3] [--label NAME]

  title         a still title with Glow and Drop Shadow, 4 s fast export: media_engine.STILL_EFFECTS_ONCE off / on
  decode_seek   paused frames with the persistent decoder on long keyframe gaps: frame_server.SKIP_NONREF off / on
  long          Play of 100 / 400 / 1600 cuts with a caption each, rasters cached: the old raster cache (600 by
                count, pruning what the Play needs) / the new one (by bytes, keeping what the Play needs)
  layers_alike  1, 2 and 4 picture layers where EVERY layer has the same scaled, rotated Transform (the profile's
                first layer has none): is the cost per layer linear? (no flag: one measurement per round)

Results: benchmarks/engine-ab-<case>-<label>.json with {"old": [round...], "new": [round...]}."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import statistics
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "benchmarks"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import engine_profile as profile  # noqa: E402


def _ms(seconds: float) -> float:
    return round(seconds * 1000, 1)


# ----------------------------------------------------------------------------- title
def title_case(media, folder, runs, new: bool) -> dict:
    import media_engine
    media_engine.STILL_EFFECTS_ONCE = new
    project = profile._title_project(media, "glow_shadow")
    exports = [profile._render_window(project, folder / "title.mp4") for _run in range(runs)]
    return {"export_fast_4s_s": round(statistics.median(exports), 2), "ms_per_frame": _ms(statistics.median(exports) / 120),
            "runs_s": [round(value, 2) for value in exports]}


# ----------------------------------------------------------------------------- decode and seek
def decode_seek_case(media, folder, runs, new: bool) -> dict:
    import frame_server
    from media_engine import probe_media, render_frame
    frame_server.SKIP_NONREF = new
    frame_server.ENABLED = True
    result = {}
    for name in ("gop2s", "gop8s"):
        gop_s = 2 if name == "gop2s" else 8
        editor = profile._editor()
        source = editor.add_source(probe_media(media[name]))
        editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=20000)
        project = editor.project
        deep = 2 * gop_s * 1000 - 200 if gop_s == 2 else gop_s * 1000 - 200
        steps = [("jump", deep), ("next_frame", deep + 33), ("back_frame", deep), ("back_half_s", deep - 500)]
        steps += [(f"scrub_back_{i}", deep - 600 - 100 * i) for i in range(8)]
        steps += [(f"scrub_forward_{i}", deep + 100 * i) for i in range(8)]
        rows, decoder_rows = {}, {}
        for _run in range(runs):
            frame_server.POOL.close_all()
            for label, position in steps:
                log = []
                with profile._timed_decoder(log):
                    started = time.perf_counter()
                    render_frame(project, position, folder / "decode.png", height=540, overwrite=True)
                    rows.setdefault(label, []).append(time.perf_counter() - started)
                if log:
                    decoder_rows.setdefault(label, []).append(log[-1])
        frame_server.POOL.close_all()
        summary = {label: _ms(statistics.median(values)) for label, values in rows.items()}
        for kind in ("scrub_back", "scrub_forward"):
            values = [summary.pop(f"{kind}_{i}") for i in range(8)]
            summary[f"{kind}_median"], summary[f"{kind}_max"] = round(statistics.median(values), 1), max(values)
        decode = {label: {"ms": statistics.median(item["ms"] for item in items),
                          "seeks": max(item["seeks"] for item in items),
                          "skipped_packets": max(item["skipped_packets"] for item in items),
                          "decoded_frames": max(item["decoded_frames"] for item in items)}
                  for label, items in decoder_rows.items()}
        for kind in ("scrub_back", "scrub_forward"):
            items = [decode.pop(f"{kind}_{i}") for i in range(8)]
            decode[f"{kind}_median"] = {"ms": statistics.median(item["ms"] for item in items),
                                        "seeks_in_8_steps": sum(item["seeks"] for item in items),
                                        "decoded_frames_in_8_steps": sum(item["decoded_frames"] for item in items)}
        summary["decoder_alone"] = decode
        result[name] = summary
    return result


# ----------------------------------------------------------------------------- long sequences
def _old_prune(self, needed=()):
    """The raster cache as it was: 600 rasters by count, least recently used first, whatever the Play needs."""
    while len(self._raster_cache) > 600:
        oldest = next(iter(self._raster_cache))
        self._raster_bytes.pop(oldest, None)
        self._discard([self._raster_cache.pop(oldest)])


def long_case(media, folder, runs, new: bool) -> dict:
    import live_playback
    original = live_playback.LivePlayback._prune_rasters
    if not new:
        live_playback.LivePlayback._prune_rasters = _old_prune
    try:
        result = {}
        for cuts in (100, 400, 1600):
            project = profile._long_project(media, cuts)
            middle = project.duration_ms // 2
            playback = live_playback.LivePlayback(folder / f"live-{cuts}-{int(new)}")
            request = {"project": project, "position": middle, "height": 540, "bypass": False, "audio": True, "token": 1}
            times = []
            for run in range(runs + 1):  # Cold (every caption rastered), then warm runs (the rasters cached).
                started = time.perf_counter()
                built = playback._build(dict(request, token=run + 1))
                times.append(time.perf_counter() - started)
                playback._discard(built.get("temporary", []))
            missing = 0
            for command in built.get("video", []):
                if callable(command):
                    continue
                missing += sum(1 for i in range(len(command) - 1)
                               if command[i] == "-i" and ".live-raster-" in str(command[i + 1])
                               and not Path(command[i + 1]).is_file())
            result[f"{cuts}_cuts"] = {"clips": len(project.clips), "live_prepare_cold_ms": _ms(times[0]),
                                      "live_prepare_warm_ms": _ms(statistics.median(times[1:])),
                                      "warm_runs_ms": [_ms(value) for value in times[1:]],
                                      "rasters_cached": len(playback._raster_cache),
                                      "cache_bytes": playback.cached_raster_bytes(),
                                      "first_window_rasters_missing": missing}
            playback.stop()
        return result
    finally:
        live_playback.LivePlayback._prune_rasters = original


# ----------------------------------------------------------------------------- layers alike
def layers_alike_case(media, folder, runs, new: bool) -> dict:
    """Every layer scaled to 45 % and turned by 2 degrees (the profile's first layer has no Transform work, so
    its "1 layer" is cheaper than each later layer). ``new`` is ignored: one measurement per round."""
    import media_engine
    from media_engine import probe_media
    result = {}
    for count in (1, 2, 4):
        editor = profile._editor()
        source = editor.add_source(probe_media(media["gop2s"]))
        tracks = ["v1", "v2"] + [editor.add_track("Video") for _ in range(max(0, count - 2))]
        for index in range(count):
            clip = editor.add_clip(source, tracks[index], start_ms=0, in_ms=1000 + 2500 * index, duration_ms=2000)
            color = editor.add_effect(clip, "color")
            editor.update_effect(clip, color, {"exposure": .1, "saturation": 1.1})
            transform = editor.add_effect(clip, "transform")
            x, y = ((-480, -270), (480, -270), (480, 270), (-480, 270))[index % 4]
            editor.update_effect(clip, transform, {"scale": .45, "x": x, "y": y, "rotation": 2.0})
        exports = [profile._render_window(editor.project, folder / "layers.mp4") for _run in range(runs)]
        result[f"{count}_layers"] = {"export_fast_2s_s": round(statistics.median(exports), 2),
                                     "export_fast_ms_per_frame": _ms(statistics.median(exports) / 60)}
    result["cores"] = os.cpu_count()
    result["filter_threads"] = media_engine.RENDER_FILTER_THREADS
    return result


CASES = {"title": title_case, "decode_seek": decode_seek_case, "long": long_case, "layers_alike": layers_alike_case}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--case", required=True, choices=sorted(CASES))
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--runs", type=int, default=2, help="exports / frames per measurement inside a round")
    parser.add_argument("--label", default=time.strftime("%Y%m%d-%H%M%S"))
    args = parser.parse_args(argv)
    profile._app()
    import media_engine
    from budgets import environment
    folder = Path(tempfile.mkdtemp(prefix="cutroom-engine-ab-"))
    media_engine.RASTER_CACHE_DIR = folder / "rasters"
    media_engine.RASTER_CACHE_DIR.mkdir()
    report = {"case": args.case, "label": args.label, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "rounds": args.rounds,
              "runs": args.runs, "environment": environment(), "old": [], "new": []}
    try:
        media = profile.make_media(folder)
        variants = ("new",) if args.case == "layers_alike" else ("old", "new")
        for round_number in range(args.rounds):
            for variant in variants:
                started = time.perf_counter()
                entry = CASES[args.case](media, folder, args.runs, variant == "new")
                entry["seconds"] = round(time.perf_counter() - started, 1)
                report[variant].append(entry)
                print(f"round {round_number + 1} {variant}", json.dumps(entry), flush=True)
    finally:
        import frame_server
        frame_server.POOL.close_all()
        shutil.rmtree(folder, ignore_errors=True)
    out = REPO / "benchmarks" / f"engine-ab-{args.case}-{args.label}.json"
    out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print("Written", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
