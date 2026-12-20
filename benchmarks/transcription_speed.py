"""Transcription speed on the owner's kind of media (owner's request 109; capability register rows 46 and 47).

Row 46, a long Urdu talk: the golden Urdu talks (test_media/golden/urdu_hindi) are joined, again and again, into one
phone-like video of --minutes (720x1280, 30 fps, AAC 48 kHz stereo), then timed end to end:
    import       ffprobe (media_engine.probe_media) and the source added to a project
    transcribe   transcription.transcribe with word timings (as Media > Transcribe Offline), per model:
                 Draft base, Draft small, Accurate turbo (the models found in test_media/models)
    speech map   speech_map.decode_and_analyse (Find Pauses, Auto Edit and Clean Up Speech ask it)
    captions     the transcript's lines as caption clips (as Create Editable Captions from Transcript)
Checks: every caption inside the video, in order, never overlapping; and "in time": the same recording is in the
talk more than once, so each line of a later copy must come back at the first copy's time plus the copy's offset
(the share of lines found within 1.0 s, and the median error).

Row 47, mixed phone footage: small clips made with FFmpeg (portrait 30 fps / 48 kHz, 60 fps / 44.1 kHz, variable
frame rate with dropped frames, a rotated video, 29.97 fps / 48 kHz mono). Each has a flash and a beep at 2.0 s
and the words "Good morning everyone" from 3.0 s. Checked: the import (size after rotation, frame rate), the
transcript's first word near 3.0 s, and an export through Cutroom's engine with the flash and the beep within one
frame of each other (the clip in sync, also with a variable frame rate). (16 Nov 2026: whisper base puts the first
words of a clip that starts with 3 s without speech at 0 s - the old code with the filter's voice-activity pass
did the same, so the first-word check reports it; it is not a change of this code.)

--old REV also times the transcription code of git revision REV (read with git show into a temporary folder) on the
first --old-minutes of the talk, alternating with the current code on the same excerpt, and compares the words.

    .venv\\Scripts\\python.exe -B benchmarks\\transcription_speed.py [--minutes 30] [--models base small turbo]
        [--rounds 1] [--old d9738ab] [--old-minutes 3] [--skip-talk] [--skip-phone] [--json out.json]

The PC's load (CPU % before and after each step) and the graphics card's use are recorded with every number: other
programs on a busy PC slow everything down, so compare only numbers measured side by side.
"""

import argparse
from datetime import date
import difflib
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import media_engine as engine  # noqa: E402
import speech_map  # noqa: E402
import transcription  # noqa: E402

GOLDEN = ROOT / "test_media" / "golden"
URDU_TALKS = ["urdu_hindi/ia_maqsood_hasni_sawal_ka_jawab_urdu.mp3",
              "urdu_hindi/ia_maqsood_hasni_taleem_aur_roti_urdu.mp3",
              "urdu_hindi/librivox_ghalib_dard_se_urdu.mp3", "urdu_hindi/librivox_ghalib_muddat_hui_hai_urdu.mp3"]
MODEL_FILES = {"base": "ggml-base.bin", "small": "ggml-small.bin", "turbo": "ggml-large-v3-turbo-q5_0.bin"}
MODEL_ROLE = {"base": "Draft (base)", "small": "Draft (small, the Draft mode's model)",
              "turbo": "Accurate (large-v3-turbo q5_0)"}
CREATE = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


def run(command, **options):
    return subprocess.run([str(part) for part in command], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=True, timeout=3600, **CREATE, **options)


def cpu_load() -> int | None:
    if os.name != "nt":
        return None
    try:
        out = run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).LoadPercentage"]).stdout
        return int(out.strip().splitlines()[0])
    except (subprocess.SubprocessError, ValueError, IndexError, OSError):
        return None


class GpuWatch:
    """nvidia-smi sampled every 0.5 s while a step runs: the graphics card's mean / highest use and clock."""

    def __init__(self):
        self.samples, self.process = [], None

    def __enter__(self):
        if shutil.which("nvidia-smi"):
            self.process = subprocess.Popen(["nvidia-smi", "--query-gpu=utilization.gpu,clocks.sm",
                                             "--format=csv,noheader,nounits", "-lms", "500"],
                                            stdout=subprocess.PIPE, text=True, **CREATE)
            threading.Thread(target=self._read, daemon=True).start()
        return self

    def _read(self):
        for line in self.process.stdout:
            try:
                self.samples.append(tuple(int(value) for value in line.split(",")))
            except ValueError:
                pass

    def __exit__(self, *_exc):
        if self.process is not None:
            self.process.terminate()
            self.process.wait(timeout=5)

    def summary(self) -> dict:
        if not self.samples:
            return {}
        use = [sample[0] for sample in self.samples]
        return {"gpu_use_mean_pct": round(statistics.fmean(use), 1), "gpu_use_max_pct": max(use),
                "gpu_clock_max_mhz": max(sample[1] for sample in self.samples)}


def timed(step: str, function, results: list, **extra):
    load = cpu_load()
    with GpuWatch() as gpu:
        start = time.perf_counter()
        value = function()
        seconds = time.perf_counter() - start
    row = {"step": step, "seconds": round(seconds, 2), "cpu_load_before_pct": load, "cpu_load_after_pct": cpu_load(),
           **gpu.summary(), **extra}
    results.append(row)
    print(json.dumps(row, ensure_ascii=False), flush=True)
    return value, seconds


# ----- row 46: the long talk ----------------------------------------------------------------------------------------
def make_talk(folder: Path, minutes: float) -> tuple[Path, list]:
    """One phone-like video of the golden Urdu talks joined until it lasts ``minutes``; and [(offset_ms, name,
    duration_ms)] of each copy."""
    pieces, total = [], 0
    talks = [GOLDEN / name for name in URDU_TALKS]
    lengths = [engine.probe_media(path).duration_ms for path in talks]
    while total < minutes * 60_000:
        for path, length in zip(talks, lengths):
            if total >= minutes * 60_000:
                break
            pieces.append((total, path.name, length))
            total += length
    inputs = []
    for _offset, name, _length in pieces:
        inputs += ["-i", GOLDEN / "urdu_hindi" / name]
    joined = "".join(f"[{n}:a]aresample=48000,aformat=channel_layouts=stereo[a{n}];" for n in range(len(pieces)))
    joined += "".join(f"[a{n}]" for n in range(len(pieces))) + f"concat=n={len(pieces)}:v=0:a=1[out]"
    talk = folder / f"urdu-talk-{int(minutes)}min.mp4"
    run(["ffmpeg", "-hide_banner", "-v", "error", "-y", *inputs, "-f", "lavfi", "-i",
         "color=c=0x203040:s=720x1280:r=30", "-filter_complex", joined, "-map", f"{len(pieces)}:v", "-map", "[out]",
         "-shortest", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "40", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "128k", "-ar", "48000", talk])
    return talk, pieces


def caption_check(editor, source_id: str) -> tuple[dict, list]:
    """Make caption clips from the transcript (as Create Editable Captions from Transcript) and check them."""
    from motion_templates import default_caption
    from pause_cleanup import transcript_lines, transcript_word_lines
    from subtitles import tidy_caption_timing
    clip_id = editor.add_clip(source_id, "v1", 0)
    lines = transcript_lines(editor.project, clip_id)
    words = transcript_word_lines(editor.project, clip_id)
    cues = tidy_caption_timing([(start, end, text, [w for w in words if start <= w[0] < end])
                                for start, end, text in lines], editor.project.fps)
    created = editor.insert_caption_template(default_caption(editor.project), cues)
    duration = editor.project.source(source_id).duration_ms
    ordered = all(a[1] <= b[0] for a, b in zip(cues, cues[1:]))
    inside = all(0 <= cue[0] < cue[1] <= duration + 1000 for cue in cues)
    return {"captions": len(created or cues), "in_order_no_overlap": ordered, "inside_video": inside}, cues


def copies_in_time(cues, pieces) -> dict:
    """Each line of a later copy of a recording against the first copy's lines: found (the same words, by a
    similarity of 0.6 or more) within 1.0 s of the first copy's time plus the offset."""
    first_copy, checked, found, errors = {}, 0, 0, []
    for offset, name, length in pieces:
        inside = [(start - offset, end - offset, text) for start, end, text in cues
                  if offset <= start < offset + length]
        if name not in first_copy:
            first_copy[name] = inside
            continue
        for start, _end, text in inside:
            checked += 1
            near = [line for line in first_copy[name] if abs(line[0] - start) <= 1000
                    and difflib.SequenceMatcher(None, line[2], text).ratio() >= 0.6]
            if near:
                found += 1
                errors.append(min(abs(line[0] - start) for line in near))
    return {"later_copy_lines": checked, "found_in_time_share": round(found / checked, 3) if checked else None,
            "median_time_error_ms": statistics.median(errors) if errors else None}


def text_similarity(a, b) -> float:
    return round(difflib.SequenceMatcher(None, " ".join(cue[2] for cue in a), " ".join(cue[2] for cue in b)).ratio(), 3)


def load_old(revision: str, folder: Path):
    source = run(["git", "-C", ROOT, "show", f"{revision}:transcription.py"]).stdout
    path = folder / "transcription_old.py"
    path.write_text(source, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("transcription_old", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def talk_benchmark(args, folder: Path, models: dict) -> dict:
    from project import Editor, Project
    results: list = []
    talk, pieces = make_talk(folder, args.minutes)
    source, _ = timed("import (probe)", lambda: engine.probe_media(talk), results)
    editor = Editor(Project.new("Talk"))
    source_id, _ = timed("import (add to project)", lambda: editor.add_source(source), results)
    audio_s = source.duration_ms / 1000
    report = {"media": {"minutes": round(audio_s / 60, 2), "copies": [[o, n, d] for o, n, d in pieces],
                        "video": "720x1280 30 fps H.264, AAC 48 kHz stereo"}, "steps": results, "models": {}}
    for name, model in models.items():
        for round_number in range(args.rounds):
            words, seconds = timed(f"transcribe {name}", lambda: transcription.transcribe(
                talk, model, language="ur", max_len=1), results, model=name, round=round_number + 1)
            results[-1]["x_realtime"] = round(audio_s / seconds, 2)
        lines = transcription.group_words(words)
        report["models"][name] = {"role": MODEL_ROLE[name], "words": len(words), "lines": len(lines),
                                  "left_out": len(getattr(words, "left_out", [])),
                                  "copies_in_time": copies_in_time(lines, pieces)}
        editor.set_source_transcript(source_id, lines, list(words))
    speech_map.forget()
    _map, seconds = timed("speech map", lambda: speech_map.decode_and_analyse(talk), results)
    results[-1]["x_realtime"] = round(audio_s / seconds, 2)
    if models:
        (checks, _cues), _seconds = timed("captions", lambda: caption_check(editor, source_id), results)
        report["captions"] = checks
    if args.old and models:
        report["old_code"] = old_benchmark(args, folder, talk, models)
    return report


def old_benchmark(args, folder: Path, talk: Path, models: dict) -> dict:
    """The old and the current code on the same excerpt, alternating."""
    old = load_old(args.old, folder)
    span = int(args.old_minutes * 60_000)
    out = {"revision": args.old, "excerpt_minutes": args.old_minutes, "runs": [], "compare": {}}
    for number, (name, model) in enumerate(models.items()):
        texts = {}
        order = (("old", old), ("new", transcription))
        for code, module in order if number % 2 == 0 else order[::-1]:  # Alternating: neither always goes first.
            cues, seconds = timed(f"{code} code, transcribe {name}", lambda module=module: module.transcribe(
                talk, model, language="ur", duration_ms=span), out["runs"], model=name, code=code)
            out["runs"][-1]["x_realtime"] = round(span / 1000 / seconds, 2)
            texts[code] = [list(cue) for cue in cues]
        out["compare"][name] = {"lines_old": len(texts["old"]), "lines_new": len(texts["new"]),
                                "text_similarity": text_similarity(texts["old"], texts["new"])}
    return out


# ----- row 47: mixed phone footage ---------------------------------------------------------------------------------
PHONE = {  # name: (video size, frame rate filter, audio rate, channels, extra output options, note)
    "portrait-30fps-48k": ("1080x1920", "30", 48000, 2, [], "portrait phone video"),
    "landscape-60fps-44k": ("1920x1080", "60", 44100, 2, [], "60 fps, 44.1 kHz"),
    "vfr-24-30fps-drops": ("1280x720", "vfr", 48000, 2, [], "variable frame rate: 24 then 30 fps, dropped frames"),
    "rotated-90-44k-mono": ("1920x1080", "30", 44100, 1, ["rotate"], "stored landscape, shown portrait (rotation)"),
    "ntsc-29.97fps-48k": ("720x1280", "30000/1001", 48000, 2, [], "29.97 fps"),
}
FLASH_S, SPEECH_S, CLIP_S = 2.0, 3.0, 6.5


def make_phone_clip(folder: Path, name: str) -> Path:
    size, rate, sample_rate, channels, extra, _note = PHONE[name]
    raw = folder / f"{name}-raw.mp4"
    flash = f"drawbox=c=white:t=fill:enable='between(t,{FLASH_S},{FLASH_S + 0.099})'"
    if rate == "vfr":
        video = (f"color=c=black:s={size}:r=30:d={CLIP_S},{flash},"
                 "select='if(lt(t,2.5),lt(mod(n,5),4),1)*not(eq(mod(n,11),7))'")  # 24 fps, then 30; drops.
    else:
        video = f"color=c=black:s={size}:r={rate}:d={CLIP_S},{flash}"
    layout = "stereo" if channels == 2 else "mono"
    audio = (f"sine=f=1000:r={sample_rate}:d=0.1,adelay={int(FLASH_S * 1000)}:all=1,apad=whole_dur={CLIP_S}[beep];"
             f"flite=text='Good morning everyone. This is a short test.':voice=slt,aresample={sample_rate},"
             f"adelay={int(SPEECH_S * 1000)}:all=1,apad=whole_dur={CLIP_S}[talk];"
             f"[beep][talk]amix=inputs=2:normalize=0,aformat=channel_layouts={layout},atrim=0:{CLIP_S}[out]")
    run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", video, "-filter_complex", audio,
         "-map", "0:v", "-map", "[out]", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-pix_fmt", "yuv420p",
         *(["-fps_mode", "vfr"] if rate == "vfr" else []), "-c:a", "aac", "-b:a", "128k", "-ar", str(sample_rate),
         raw])
    if "rotate" not in extra:
        return raw
    rotated = folder / f"{name}.mp4"
    run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-display_rotation", "90", "-i", raw, "-c", "copy", rotated])
    return rotated


def flash_and_beep(path: Path) -> tuple[float | None, float | None]:
    """Seconds of the first bright frame and of the first loud 10 ms of an exported file."""
    shown = run(["ffmpeg", "-hide_banner", "-nostdin", "-i", path, "-an", "-vf",
                 "signalstats,metadata=print:key=lavfi.signalstats.YAVG", "-f", "null", "-"]).stderr
    flash, at = None, None
    for line in shown.splitlines():
        stamp = re.search(r"pts_time:([\d.]+)", line)
        luma = re.search(r"YAVG=([\d.]+)", line)
        if stamp:
            at = float(stamp.group(1))
        elif luma and at is not None and float(luma.group(1)) > 100:
            flash = at
            break
    with tempfile.TemporaryDirectory() as temporary:
        shorts = Path(temporary) / "a.s16"
        transcription.decode_pcm(path, None, levels_destination=shorts)
        levels = transcription.pcm_levels(shorts)
    beep = next((index / 100 for index, level in enumerate(levels) if level > -30), None)
    return flash, beep


def phone_benchmark(folder: Path, model: Path | None) -> dict:
    from project import Editor, Project
    out = {}
    for name in PHONE:
        results: list = []
        clip = make_phone_clip(folder, name)
        source, _ = timed(f"{name}: import", lambda: engine.probe_media(clip), results)
        row = {"note": PHONE[name][5], "size": [source.width, source.height], "fps": source.fps,
               "audio_rate": int(PHONE[name][2]), "steps": results}
        if model is not None:
            words, _ = timed(f"{name}: transcribe base", lambda: transcription.transcribe(
                clip, model, language="en", max_len=1), results)
            first = next((word for word in words if "morning" in word[2].lower() or "good" in word[2].lower()), None)
            row["first_word_ms"] = first[0] if first else None
            row["first_word_in_time"] = bool(first) and abs(first[0] - SPEECH_S * 1000) <= 400
            row["text"] = " ".join(word[2] for word in words)
        project = Project.new(name)
        project.width, project.height = max(2, source.width // 4 * 2), max(2, source.height // 4 * 2)  # Half size.
        project.fps = 30
        editor = Editor(project)
        source_id = editor.add_source(source)
        editor.add_clip(source_id, "v1", 0)
        exported = folder / f"{name}-export.mp4"
        timed(f"{name}: export", lambda: engine.render_project(editor.project, exported, fast=True), results)
        flash, beep = flash_and_beep(exported)
        row["export_flash_s"], row["export_beep_s"] = flash, beep
        row["in_sync"] = flash is not None and beep is not None and abs(flash - beep) <= 1 / 30 + 0.011
        out[name] = row
        print(json.dumps({name: {key: value for key, value in row.items() if key != "steps"}}, ensure_ascii=False),
              flush=True)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--minutes", type=float, default=30)
    parser.add_argument("--models", nargs="*", default=["base", "small", "turbo"], choices=sorted(MODEL_FILES))
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--old", default="", help="a git revision whose transcription.py is timed too")
    parser.add_argument("--old-minutes", type=float, default=3)
    parser.add_argument("--skip-talk", action="store_true")
    parser.add_argument("--skip-phone", action="store_true")
    parser.add_argument("--keep", default="", help="a folder for the generated media (kept)")
    parser.add_argument("--cpu", action="store_true", help="whisper on the processor (Preferences: AI on the CPU)")
    parser.add_argument("--json", default=str(ROOT / "benchmarks" / f"transcription-speed-{date.today()}.json"))
    args = parser.parse_args()
    import onnx_runtime
    onnx_runtime.set_device("cpu" if args.cpu else "auto")  # As the window does from Preferences (default: card).
    folder_dir = Path(os.environ.get("CUTROOM_WHISPER_MODELS", ROOT / "test_media" / "models"))
    models = {name: folder_dir / MODEL_FILES[name] for name in args.models
              if (folder_dir / MODEL_FILES[name]).is_file()}
    temporary = None if args.keep else tempfile.TemporaryDirectory(prefix="cutroom-transcription-speed-")
    folder = Path(args.keep or temporary.name)
    folder.mkdir(parents=True, exist_ok=True)
    report = {"date": str(date.today()), "machine": {"cpu": platform.processor(), "logical_cpus": os.cpu_count(),
                                                    "python": platform.python_version()},
              "models": {name: str(path.name) for name, path in models.items()}, "note": __doc__.split("\n\n")[0],
              "whisper_device": "cpu" if args.cpu else "graphics card when found"}
    try:
        if shutil.which("nvidia-smi"):
            report["machine"]["gpu"] = run(["nvidia-smi", "--query-gpu=name,driver_version",
                                            "--format=csv,noheader"]).stdout.strip()
        if not args.skip_talk:
            report["row_46_long_talk"] = talk_benchmark(args, folder, models)
        if not args.skip_phone:
            report["row_47_phone_footage"] = phone_benchmark(folder, models.get("base"))
    finally:
        Path(args.json).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print("Saved", args.json)
        if temporary is not None:
            temporary.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
