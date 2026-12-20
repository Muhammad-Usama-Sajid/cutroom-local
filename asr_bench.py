"""Which speech model hears the owner best? A small benchmark (wave 2 J; research deep-2026-11-13, report 02 C).

Published Urdu numbers come from read speech (Common Voice, FLEURS); a Bayan is long, conversational and recorded in a
mosque or a room. So the choice of the default Whisper model is made on the owner's own clips: this harness
transcribes every clip of a folder with every installed model (transcription.available_models) and writes:

- a WER table (word error rate, after Urdu / Arabic spelling folding - speech_cleanup.normalize with text_fold -
  so a legitimate spelling variant is not an error) when a clip has a reference transcript beside it:
  <clip>.ref.txt / <clip>.txt (plain text, the whole clip) or <clip>.srt / <clip>.vtt (timed; cut to the part
  transcribed); and
- the time each model took (and the real-time factor) and the texts side by side, for the owner to judge by ear
  when no reference exists.

Run:  python asr_bench.py FOLDER [--language ur] [--seconds 120] [--models small,large-v3-turbo-q5_0] [--out DIR]
Results: asr-bench.json and asr-bench.md in --out (the folder itself by default). Nothing leaves the PC.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import html
import json
import os
from pathlib import Path
import sys
import time

MEDIA_SUFFIXES = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma", ".mp4", ".mkv", ".mov", ".webm",
                  ".avi", ".m4v", ".ogv"}
REFERENCE_SUFFIXES = (".ref.txt", ".txt", ".srt", ".vtt")


@dataclass
class Row:
    clip: str
    model: str
    audio_s: float
    time_s: float
    rtf: float                    # time / audio: under 1.0 is faster than real time
    wer: float | None             # None: no reference
    words: int                    # words the model wrote
    reference_words: int
    text: str
    error: str = ""


# ----------------------------------------------------------------------------- word error rate
def words_of(text: str) -> list[str]:
    """The words compared: speech_cleanup.normalize (text_fold's Urdu / Arabic variants as one form, marks and
    punctuation out, one case)."""
    from speech_cleanup import normalize
    return normalize(str(text)).split()


def edit_distance(reference: list[str], hypothesis: list[str]) -> int:
    """Substitutions + deletions + insertions turning ``reference`` into ``hypothesis`` (one row at a time)."""
    previous = list(range(len(hypothesis) + 1))
    for i, word in enumerate(reference, 1):
        current = [i]
        for j, other in enumerate(hypothesis, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (word != other)))
        previous = current
    return previous[-1]


def wer(reference: str, hypothesis: str) -> float | None:
    """The word error rate (0.0 = perfect; can exceed 1.0); None when the reference has no words."""
    ref, hyp = words_of(reference), words_of(hypothesis)
    if not ref:
        return None
    return edit_distance(ref, hyp) / len(ref)


# ----------------------------------------------------------------------------- clips and references
def clips(folder) -> list[Path]:
    folder = Path(folder)
    return sorted(path for path in folder.iterdir() if path.is_file() and path.suffix.lower() in MEDIA_SUFFIXES)


def reference_for(clip: Path) -> Path | None:
    for suffix in REFERENCE_SUFFIXES:
        candidate = clip.with_name(clip.stem + suffix)
        if candidate.is_file():
            return candidate
    return None


def reference_text(path: Path | None, limit_ms: int | None) -> str | None:
    """The reference words for the part transcribed: a timed reference (SRT / VTT) cut to ``limit_ms``; a plain one
    only when the whole clip is used (``limit_ms`` None), else None (no fair comparison)."""
    if path is None:
        return None
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    if path.suffix.lower() in (".srt", ".vtt"):
        from subtitles import parse_sidecar
        cues = parse_sidecar(text, path.suffix.lower().lstrip("."))
        return html.unescape(" ".join(cue[2] for cue in cues if limit_ms is None or int(cue[1]) <= limit_ms))
    return text if limit_ms is None else None


def model_files(data_dir, names=None) -> list[Path]:
    """The installed whisper models (transcription.available_models), or those named (a MODELS name, a file name
    or a path)."""
    import transcription
    found = transcription.available_models(data_dir)
    if not names:
        return found
    chosen = []
    for name in names:
        if name in transcription.MODELS:
            name = transcription.MODELS[name][0]
        path = Path(name)
        match = path if path.is_file() else next((item for item in found if item.name == name), None)
        if match is None:
            raise SystemExit(f"Speech model not installed: {name}")
        chosen.append(match)
    return chosen


# ----------------------------------------------------------------------------- the run
def _whisper(clip: Path, model: Path, language: str, limit_ms: int | None) -> list:
    import transcription
    return transcription.transcribe(clip, model, language=language, duration_ms=limit_ms)


def _duration_s(clip: Path) -> float:
    import media_engine as engine
    return engine.probe_media(clip).duration_ms / 1000.0


def run(folder, models, *, language: str = "auto", seconds: float | None = None, transcribe=None, duration=None,
        log=None) -> list[Row]:
    """Every clip of ``folder`` with every model in ``models`` (paths): one Row each. ``transcribe(clip, model,
    language, limit_ms)`` returns cues [start, end, text] (FFmpeg's whisper filter by default; the tests pass a
    fake); ``duration(clip)`` gives the clip's length in seconds."""
    transcribe = transcribe or _whisper
    duration = duration or _duration_s
    limit_ms = int(seconds * 1000) if seconds else None
    rows = []
    for clip in clips(folder):
        length = duration(clip)
        audio_s = min(length, seconds) if seconds else length
        whole = limit_ms is None or limit_ms >= length * 1000
        reference = reference_text(reference_for(clip), None if whole else limit_ms)
        for model in models:
            name = Path(model).name
            started = time.perf_counter()
            error = ""
            try:
                cues = transcribe(clip, Path(model), language, None if whole else limit_ms)
            except Exception as problem:  # noqa: BLE001 - one model's failure is a result, not the end of the run
                cues, error = [], str(problem)[:300]
            took = time.perf_counter() - started
            text = " ".join(str(cue[2]) for cue in cues)
            rows.append(Row(clip.name, name, round(audio_s, 1), round(took, 1), round(took / max(audio_s, 0.001), 2),
                            None if reference is None or error else wer(reference, text), len(words_of(text)),
                            len(words_of(reference)) if reference is not None else 0, text, error))
            if log:
                log(f"{clip.name} | {name} | {took:.1f} s | WER {rows[-1].wer if rows[-1].wer is not None else '-'}")
    return rows


# ----------------------------------------------------------------------------- the report
def _percent(value: float | None) -> str:
    return "-" if value is None else f"{value * 100:.1f} %"


def table(rows: list[Row]) -> str:
    """The report in Markdown: per model the mean WER (clips with a reference) and speed; per clip a line per model;
    then the texts side by side (the owner's own judgement when there is no reference)."""
    models = list(dict.fromkeys(row.model for row in rows))
    lines = ["# Speech model benchmark", "", "| Model | Clips | Mean WER | Clips with a reference | Total time | "
             "Real-time factor |", "|---|---|---|---|---|---|"]
    for model in models:
        mine = [row for row in rows if row.model == model]
        scored = [row.wer for row in mine if row.wer is not None]
        audio = sum(row.audio_s for row in mine)
        took = sum(row.time_s for row in mine)
        mean = sum(scored) / len(scored) if scored else None
        lines.append(f"| {model} | {len(mine)} | {_percent(mean)} | {len(scored)} | {took:.1f} s | "
                     f"{took / max(audio, 0.001):.2f} |")
    lines += ["", "| Clip | Model | Audio | Time | RTF | WER | Words (ref) |", "|---|---|---|---|---|---|---|"]
    for row in rows:
        problem = f" (failed: {row.error})" if row.error else ""
        lines.append(f"| {row.clip} | {row.model} | {row.audio_s:.0f} s | {row.time_s:.1f} s | {row.rtf:.2f} | "
                     f"{_percent(row.wer)}{problem} | {row.words} ({row.reference_words or '-'}) |")
    lines += ["", "## The texts side by side", ""]
    for clip in dict.fromkeys(row.clip for row in rows):
        lines += [f"### {clip}", ""]
        for row in rows:
            if row.clip == clip:
                text = " ".join(row.text.split()) or "(nothing)"
                lines += [f"**{row.model}** ({row.time_s:.1f} s):", "", text, ""]
    return "\n".join(lines) + "\n"


def write_report(rows: list[Row], out_dir) -> tuple[Path, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path, md_path = out / "asr-bench.json", out / "asr-bench.md"
    json_path.write_text(json.dumps([asdict(row) for row in rows], ensure_ascii=False, indent=1), encoding="utf-8")
    md_path.write_text(table(rows), encoding="utf-8")
    return json_path, md_path


def default_data_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Cutroom Local"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Transcribe a folder of clips with each installed speech model.")
    parser.add_argument("folder")
    parser.add_argument("--language", default="auto")
    parser.add_argument("--seconds", type=float, default=None, help="only the first N seconds of each clip")
    parser.add_argument("--models", default="", help="comma-separated model names or files (default: all installed)")
    parser.add_argument("--data", default=None, help="Cutroom's data folder (default: %%LOCALAPPDATA%%\\Cutroom Local)")
    parser.add_argument("--out", default=None, help="where to write asr-bench.json / .md (default: the folder)")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    names = [name.strip() for name in args.models.split(",") if name.strip()]
    models = model_files(args.data or default_data_dir(), names)
    if not models:
        print("No speech model is installed. Download one in Cutroom (Transcribe > Draft or Accurate) first.")
        return 2
    rows = run(args.folder, models, language=args.language, seconds=args.seconds, log=print)
    json_path, md_path = write_report(rows, args.out or args.folder)
    print(f"Wrote {md_path} and {json_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
