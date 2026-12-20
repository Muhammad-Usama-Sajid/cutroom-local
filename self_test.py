"""Self-Test (owner's Build Addendum r3, section 1): one run tests every available feature on sample media and writes
one report of bugs, errors and slowness that the owner can hand to Claude Code.

    python self_test.py [--full] [--out FOLDER] [--data-dir FOLDER] [--progress-json]
    python cutroom_cli.py selftest [--full] ...          (the same)

It runs in its own process - the toolbar button and Help > Run Self-Test start it - so a crash or a frozen dialog
inside the test never takes the editor down. The test list is built from the command registry every run, so a new
command is tested the first time the button is pressed after it is added.

Parts (v1; Auto Edit goals, extensions' own checks and templates join as they are built and are listed as such):
  commands   every registered command's test example: it runs, the independent validator passes, undo restores the
             project exactly and redo gives the change again (check mode), and where the picture or sound changes the
             changed time renders: not black where the timeline has a picture, sound where the timeline sounds
  preview    paused frames (the preview path) against the same frames of Export Media's default (fast) export
  vision     the frame sampler and the face map on the sample talk, the critic's visual checks and own fixes on two
             seeded golden tasks (Full: the whole critic gate, benchmarks/critic_gate.py)
  skills     Cutroom's own skills and every installed one: the format, no code, commands registered, the example
             plans dry-run on their fixtures, progressive loading within the budgets; a team on a scripted model
             plans one goal end to end (docs/PHASE_C_SKILLS.md section 5)
  golden     the golden projects against their approved renders, when an approved set exists (Full)
  speed      the quick performance budgets against the recorded baseline (Full)
  health     how long each part took, what could not run and why, and failures of the test itself

The report goes to <data>/TEST_REPORTS/<date-time>/ (REPORT.md, report.json, sheet.png, pictures/) with the changes
since the previous run; every failure also becomes an issue report in <data>/ISSUES; export_zip() bundles a run.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import zipfile

import proc_guard

REPO = Path(__file__).resolve().parent
MEDIA_DIR = Path(tempfile.gettempdir()) / "cutroom-selftest-media"
FRAME_HEIGHT = 180
BLACK_MAX = 24              # A frame is black when even its brightest pixel stays below this (0-255): a caption
                            # over black is mostly dark but not black.
SILENT_DB = -50.0           # Sound quieter than this over a second counts as silence.
COMMAND_BUDGET_S = 8.0      # One command's whole check (run, validate, undo, redo, renders).
PREVIEW_TOLERANCE = 6.0     # Largest grey difference (0-255) of 20 x 20 px areas, paused frame against the export:
                            # the tests' tolerance; compression noise averages out, a wrong frame or effect does not.
VISUAL_FIELDS = {"effects", "start_ms", "in_ms", "duration_ms", "speed", "source_id", "track_id", "enabled",
                 "blend_mode", "subject_mask", "effect_offset_ms", "speed_interpolation", "parent_id", "is_group"}
STATUSES = ("failed", "slow", "untested", "skipped", "passed")
LIMITS = ("The self-test finds crashes, wrong output, broken undo, missing sound or pictures, missing test examples and "
          "slowness. It cannot judge taste or ease of use: the visual sheet stays your one quick glance.")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass
class Result:
    id: str
    area: str
    title: str
    status: str = "passed"           # passed / failed / slow / untested / skipped
    seconds: float = 0.0
    budget_s: float | None = None
    detail: str = ""
    error: str = ""
    trace: str = ""
    pictures: list = field(default_factory=list)

    def fail(self, error: str, trace: str = "") -> None:
        if self.status != "failed":
            self.status, self.error, self.trace = "failed", error, trace


def default_data_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Cutroom Local"


def _qt_application():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
        _load_fonts()
    return app


def _load_fonts() -> None:
    """The offscreen platform lists no fonts on Windows (titles would render as empty boxes), so the installed ones
    are added: text then renders exactly as in the editor, Urdu and Arabic fonts included. Cutroom's own fonts
    (fonts.py: Noto Nastaliq Urdu, the Quran font ...) are added too, as in the window."""
    import fonts
    from PySide6.QtGui import QFontDatabase
    if not set(QFontDatabase.families()) - set(fonts.register()):  # Only Cutroom's own fonts (or none) so far.
        folders = [Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts",
                   Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts"]
        for folder in folders:
            if folder.is_dir():
                for path in folder.iterdir():
                    if path.suffix.lower() in (".ttf", ".otf", ".ttc"):
                        QFontDatabase.addApplicationFont(str(path))


def _ffmpeg(args: list, timeout: float = 600) -> None:
    from media_engine import discover_tools
    ffmpeg, _ffprobe = discover_tools()
    proc_guard.run([ffmpeg, "-hide_banner", "-v", "error", "-y", *map(str, args)], check=True, capture_output=True,
                   timeout=timeout, creationflags=_NO_WINDOW)


# ----------------------------------------------------------------------------- sample media
def media_for(source, folder: Path = MEDIA_DIR) -> Path:
    """A real file standing in for a test source (the command examples use placeholder paths): made once with
    FFmpeg to the source's kind, size, rate and length, then reused."""
    from command_fixtures import FIXTURE_DIR
    name = Path(source.path).name
    seconds = max(1.0, source.duration_ms / 1000)
    width, height = (source.width or 1280), (source.height or 720)
    fps = source.fps or 30
    stem = f"{Path(name).stem}-{width}x{height}-{seconds:g}s"
    folder.mkdir(parents=True, exist_ok=True)
    if source.media_type == "Image":
        path = folder / f"{stem}.png"
        if not path.exists():
            _ffmpeg(["-f", "lavfi", "-i", f"testsrc2=s={width}x{height}:d=1", "-frames:v", "1", path])
    elif source.media_type == "Audio" or not source.has_video:
        path = folder / f"{stem}.wav"
        if not path.exists():
            _ffmpeg(["-f", "lavfi", "-i", f"sine=frequency=330:sample_rate=48000:duration={seconds}", path])
    else:
        path = folder / f"{stem}{'-sound' if source.has_audio else ''}.mp4"
        if not path.exists():
            sound = (["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={seconds}", "-c:a", "aac"]
                     if source.has_audio else [])
            _ffmpeg(["-f", "lavfi", "-i", f"testsrc2=s={width}x{height}:r={fps}:d={seconds}", *sound[:4],
                     "-c:v", "libx264", "-preset", "ultrafast", "-g", str(round(fps)), "-pix_fmt", "yuv420p",
                     *sound[4:], "-shortest", path])
    if not str(source.path).replace("\\", "/").startswith(FIXTURE_DIR):
        return Path(source.path)
    return path


def realize(project, folder: Path = MEDIA_DIR):
    """A copy of ``project`` whose placeholder media point at real files (graphics need none)."""
    from command_fixtures import FIXTURE_DIR
    from project import clone_data
    real = clone_data(project)
    for source in real.sources:
        if source.media_type != "Graphic" and str(source.path).replace("\\", "/").startswith(FIXTURE_DIR):
            source.path = str(media_for(source, folder))
        graphic = source.graphic
        if (graphic is not None and graphic.kind == "image"
                and str(graphic.text).replace("\\", "/").startswith(FIXTURE_DIR)):
            # A picture graphic (Brand Kit watermark) names its file in the graphic itself.
            from types import SimpleNamespace
            stand_in = SimpleNamespace(path=graphic.text, media_type="Image", duration_ms=1000, fps=0.0,
                                       width=max(16, round(graphic.width)), height=max(16, round(graphic.height)),
                                       has_video=True, has_audio=False)
            graphic.text = str(media_for(stand_in, folder))
    return real


# ----------------------------------------------------------------------------- pictures and sound
def frame(project, position_ms: int, height: int = FRAME_HEIGHT):
    import cv2
    from media_engine import render_frame
    with tempfile.TemporaryDirectory(prefix="cutroom-selftest-") as folder:
        path = Path(folder) / "frame.png"
        render_frame(project, position_ms, path, height=height, overwrite=True)
        return cv2.imread(str(path), cv2.IMREAD_COLOR)


def loudness_db(project, position_ms: int) -> float:
    """Loudness (dBFS) of one second of the timeline's mix around ``position_ms``."""
    import numpy as np
    import wave
    from media_engine import render_project
    rate = float(project.frame_rate)
    last = int(project.duration_ms * rate / 1000)
    first = max(0, min(last - 1, int((position_ms - 500) * rate / 1000)))
    stop = max(first + 1, min(last, first + int(round(rate))))
    with tempfile.TemporaryDirectory(prefix="cutroom-selftest-") as folder:
        path = Path(folder) / "sound.wav"
        written = render_project(project, path, picture=False, audio_codec="wav", frame_window=(first, stop),
                                 overwrite=True)
        with wave.open(str(written), "rb") as sound:
            width, frames = sound.getsampwidth(), sound.readframes(sound.getnframes())
    if width == 3:
        raw = np.frombuffer(frames, np.uint8).reshape(-1, 3)
        samples = (raw[:, 0].astype(np.int32) | raw[:, 1].astype(np.int32) << 8 | raw[:, 2].astype(np.int32) << 16)
        samples = np.where(samples >= 1 << 23, samples - (1 << 24), samples) / float(1 << 23)
    else:
        samples = np.frombuffer(frames, "<i2").astype(np.float64) / 32768.0
    if samples.size == 0:
        return -120.0
    return float(20 * np.log10(max(np.sqrt(np.mean(samples ** 2)), 1e-6)))


def _block_difference(first, second, columns: int = 32, rows: int = 18) -> float:
    """Largest difference of the average grey level of corresponding areas (H.264 noise averages out)."""
    import cv2
    import numpy as np
    grey = [cv2.resize(cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY), (columns, rows), interpolation=cv2.INTER_AREA)
            for picture in (first, second)]
    return float(np.abs(grey[0].astype(np.float32) - grey[1].astype(np.float32)).max())


def _covered(project, position_ms: int) -> bool:
    """Whether a visible, enabled picture clip is on the timeline at ``position_ms``."""
    tracks = {track.id: track for track in project.tracks}
    for clip in project.clips:
        track = tracks.get(clip.track_id)
        if (track is not None and track.kind == "Video" and not track.hidden and clip.enabled
                and clip.start_ms <= position_ms < clip.start_ms + clip.duration_ms and not clip.is_group):
            return True
    return False


def _audible(project, position_ms: int) -> bool:
    """Whether the timeline should sound at ``position_ms`` (an unmuted clip with sound and a usable level)."""
    tracks = {track.id: track for track in project.tracks}
    sources = {source.id: source for source in project.sources}
    soloed = any(track.solo for track in project.tracks)
    for clip in project.clips:
        track, source = tracks.get(clip.track_id), sources.get(clip.source_id)
        if (track is None or source is None or track.muted or (soloed and not track.solo) or not clip.enabled
                or not source.has_audio or (track.kind == "Video" and not clip.sound)
                or source.media_type == "Graphic"):  # Titles and compositions may be marked "sound" yet be silent.
            continue
        if clip.audio_gain_db + track.gain_db < -30 or clip.volume_keys:
            continue
        inner = clip.start_ms + max(clip.audio_fade_in_ms, 300) <= position_ms
        if inner and position_ms < clip.start_ms + clip.duration_ms - max(clip.audio_fade_out_ms, 300):
            return True
    return False


def _thumbnail(before, after, path: Path) -> None:
    import cv2
    import numpy as np
    if before.shape != after.shape:
        before = cv2.resize(before, (after.shape[1], after.shape[0]))
    gap = np.full((after.shape[0], 4, 3), 255, np.uint8)
    cv2.imwrite(str(path), np.hstack([before, gap, after]))


# ----------------------------------------------------------------------------- the run
class SelfTest:
    """One run. ``progress(done, total, text)`` is called as it goes; set ``cancel`` to stop it. It waits while
    ``paused()`` answers true (main() gives "the app's pause file exists": the app keeps that file while you play the
    timeline) or while the ``pause`` event is set (for a caller in the same process)."""

    def __init__(self, out_root: Path | None = None, *, full: bool = False, data_dir: Path | None = None,
                 progress=None, cancel: threading.Event | None = None, pause: threading.Event | None = None,
                 paused=None, media_dir: Path = MEDIA_DIR, only: set[str] | None = None,
                 parts: set[str] | None = None, budgets_dir: Path = REPO / "benchmarks" / "budgets"):
        self.only = set(only) if only else None  # Limit the command part to these ids (for a quick look).
        self.selected = set(parts) if parts else None  # Limit the run to these parts (tests).
        self.budgets_dir = Path(budgets_dir)
        self.data_dir = Path(data_dir) if data_dir else default_data_dir()
        self.out_root = Path(out_root) if out_root else self.data_dir / "TEST_REPORTS"
        self.full = full
        self.stamp = time.strftime("%Y%m%d-%H%M%S")
        self.folder = self.out_root / self.stamp
        self.pictures = self.folder / "pictures"
        self.media_dir = Path(media_dir)
        self.progress = progress or (lambda done, total, text: None)
        self.cancel = cancel or threading.Event()
        self.pause = pause or threading.Event()
        self.paused = paused or (lambda: False)
        self.results: list[Result] = []
        self.parts: list[dict] = []          # health: each part's time and note
        self.performance: list[dict] = []    # baseline vs current rows (Full)
        self.issues: list[str] = []

    # ----- running
    def _hold(self) -> None:
        """Wait while the owner plays the timeline. The pause file is asked here, every 0.2 s: it used to be read
        only in main()'s progress callback, which runs after this wait, so a run that started while the timeline
        played never resumed (review of d8b12a7)."""
        while (self.paused() or self.pause.is_set()) and not self.cancel.is_set():
            time.sleep(0.2)
        if self.cancel.is_set():
            raise KeyboardInterrupt("Cancelled")

    def run(self) -> Path:
        self.folder.mkdir(parents=True, exist_ok=True)
        self.pictures.mkdir(exist_ok=True)
        sys.path.insert(0, str(REPO))
        _qt_application()
        parts = [("commands", self.part_commands), ("preview", self.part_preview), ("policy", self.part_policy),
                 ("auto_edit", self.part_auto_edit), ("vision", self.part_vision), ("skills", self.part_skills),
                 ("extensions", self.part_extensions),
                 ("interface", self.part_interface)]
        if self.full:
            parts += [("golden", self.part_golden), ("speed", self.part_speed)]
        else:
            self.parts += [{"part": name, "seconds": 0, "note": "Full mode only"} for name in ("golden", "speed")]
        if self.selected is not None:
            parts = [(name, part) for name, part in parts if name in self.selected]
        cancelled = False
        for name, part in parts:
            started = time.perf_counter()
            note = ""
            try:
                part()
            except KeyboardInterrupt:
                note, cancelled = "cancelled", True
            except Exception as error:  # noqa: BLE001 - a failure of the test itself is its own category
                note = f"The test itself failed: {type(error).__name__}: {error}"
                self.results.append(Result(f"selftest.{name}", "health", f"Self-Test part '{name}'", "failed",
                                           error=note, trace=traceback.format_exc()))
            self.parts.append({"part": name, "seconds": round(time.perf_counter() - started, 1), "note": note})
            self._report_issues()
            self.write_report(cancelled=cancelled)  # After every part: a crash later still leaves a report.
            if cancelled:
                break
        self._report_issues()
        self.write_report(cancelled=cancelled)
        return self.folder / "REPORT.md"

    # ----- part 1: every command
    def part_commands(self) -> None:
        import command_catalog
        import command_layer
        command_catalog.install_commands()
        specs = sorted((s for s in command_layer.REGISTRY.values() if self.only is None or s.id in self.only),
                       key=lambda s: s.id)
        for index, spec in enumerate(specs):
            self._hold()
            self.progress(index, len(specs), f"Command {spec.id}")
            self.results.append(self.check_command(spec))

    def check_command(self, spec) -> Result:
        from command_fixtures import prepare
        from history_patch import HistoryMismatch
        from project import clone_data
        from project_validator import check
        result = Result(spec.id, "commands", spec.title, budget_s=COMMAND_BUDGET_S)
        started = time.perf_counter()
        try:
            if not spec.example or "args" not in spec.example:
                result.status = "untested"
                result.detail = "No test example: add one to command_catalog.py so the Self-Test can run it."
                return result
            editor, args = prepare(spec)
            editor.check_history = True
            before = clone_data(editor.project)
            value = getattr(editor, spec.method)(**args)
            after = clone_data(editor.project)
            problems = [str(v) for v in check(after)]
            if problems:
                result.fail("The project validator found: " + "; ".join(problems[:3]))
            changed = after != before
            if spec.example.get("expect", "change") == "change" and not changed:
                result.fail("Its test example changed nothing.")
            if spec.example.get("expect") == "same":
                # Commands that keep their own data (Vidu's rules and memory): the project stays as it was and the
                # command answers (its fixture has temporary data of its own, never the owner's).
                if changed:
                    result.fail("Its test example changed the project; it should change only its own data.")
                elif value is None:
                    result.fail("Its test example returned nothing.")
                else:
                    result.detail = f"Returned {str(value)[:80]} (its own data; the project is unchanged)."
            if changed and spec.reversible:
                editor.undo()
                if _exact(editor.project) != _exact(before):
                    result.fail("Undo did not restore the project exactly.")
                editor.redo()
                if _exact(editor.project) != _exact(after):
                    result.fail("Redo did not give the same change again.")
            if changed and result.status != "failed":
                self._render_check(spec, before, after, result)
        except HistoryMismatch as error:
            result.fail(f"Undo: {error}", traceback.format_exc())
        except ValueError as error:
            result.fail(f"Its test example was refused: {error}")
        except KeyboardInterrupt:
            raise
        except Exception as error:  # noqa: BLE001 - reported, the run goes on
            result.fail(f"{type(error).__name__}: {error}", traceback.format_exc())
        finally:
            result.seconds = round(time.perf_counter() - started, 2)
        if result.status == "passed" and result.seconds > COMMAND_BUDGET_S:
            result.status, result.detail = "slow", (result.detail + " Slower than its budget.").strip()
        return result

    def _render_check(self, spec, before, after, result: Result) -> None:
        from project_diff import diff
        target = None
        for change in diff(before, after):
            if change["kind"] == "sources" and change["change"] == "changed" and "graphic" in change.get("values", {}):
                # A restyled graphic (title text, caption style, Brand Kit) shows wherever a clip uses it.
                user = next((c for c in after.clips if c.source_id == change.get("id") and not c.is_group), None)
                if user is not None:
                    target = user.start_ms + user.duration_ms // 2
                    break
            if change["kind"] != "clips":
                continue
            fields = set(change.get("values", {})) if change["change"] == "changed" else VISUAL_FIELDS
            if not fields & VISUAL_FIELDS:
                continue
            clip = next((c for c in after.clips if c.id == change.get("id")), None) or \
                next((c for c in before.clips if c.id == change.get("id")), None)
            if clip is None or clip.is_group:
                continue
            target = clip.start_ms + clip.duration_ms // 2
            break
        if target is None:
            result.detail = "No picture or timing change to render."
            return
        from media_engine import MediaError
        real_before, real_after = realize(before, self.media_dir), realize(after, self.media_dir)
        if target >= real_after.duration_ms and real_after.duration_ms > 0:
            target = real_after.duration_ms - 1
        try:
            picture_before = frame(real_before, target) if target < real_before.duration_ms else None
            picture_after = frame(real_after, target) if target < real_after.duration_ms else None
        except MediaError as error:
            if "missing" not in str(error).lower():
                raise
            # The test example uses placeholder data that cannot be drawn (e.g. a person mask record without
            # its mask files); the command itself was checked above.
            result.detail = f"Render check skipped: the test example's data is a placeholder ({error})"
            return
        if picture_after is not None:
            name = f"{spec.id}.png"
            _thumbnail(picture_before if picture_before is not None else picture_after, picture_after,
                       self.pictures / name)
            result.pictures.append(f"pictures/{name}")
            if _covered(real_after, target) and int(picture_after.max()) < BLACK_MAX:
                result.fail(f"Black frame at {target / 1000:.2f} s where the timeline has a picture.")
            elif picture_before is not None and (picture_before == picture_after).all():
                result.detail = "The picture at the changed time looks the same (fine for changes that do not show)."
        if _audible(real_after, target):
            level = loudness_db(real_after, target)
            if level < SILENT_DB:
                result.fail(f"Silence at {target / 1000:.2f} s where the timeline has sound ({level:.0f} dB).")

    # ----- part 2: preview against export
    def part_preview(self) -> None:
        import cv2
        import numpy as np
        from command_fixtures import basic
        from media_engine import discover_tools, render_project
        self.progress(0, 1, "Preview against export")
        editor, _refs = basic()
        project = realize(editor.project, self.media_dir)
        rate = float(project.frame_rate)
        # Two exports of the same frames: the exact path (the engine's reference, the paused frame's own formulas)
        # and Export Media's default fast path (the stand-ins; what users get since request 77). The second is the
        # one that matters to the owner and the one that can go wrong on its own (found 2026-11-06 by this part: a
        # windowed fast export of a keyframed Transform sometimes restarts its clock at the window).
        results = {False: Result("preview.export_match", "preview", "Paused frames match the export (exact path)",
                                 budget_s=60.0),
                   True: Result("preview.fast_export_match", "preview",
                                "Paused frames match Export Media's default (fast) export", budget_s=60.0)}
        started = time.perf_counter()
        try:
            times = [1500, 4500, 12500]  # Title + colour; title only; the transformed (keyframed) second clip.
            with tempfile.TemporaryDirectory(prefix="cutroom-selftest-") as folder:
                ffmpeg, _ffprobe = discover_tools()
                worst = {False: 0.0, True: 0.0}
                for at_ms in times:
                    self._hold()
                    first = int(at_ms * rate / 1000)  # A short export starting exactly on that frame.
                    paused = frame(project, round(first * 1000 / rate), height=360)
                    for fast, result in results.items():
                        suffix = "-fast" if fast else ""
                        video = render_project(project, Path(folder) / f"export-{at_ms}{suffix}.mp4", height=360,
                                               frame_window=(first, first + 5), overwrite=True, fast=fast)
                        exported = Path(folder) / f"export-{at_ms}{suffix}.png"
                        proc_guard.run([ffmpeg, "-v", "error", "-y", "-i", str(video), "-frames:v", "1",
                                        str(exported)], check=True, capture_output=True, timeout=120,
                                       creationflags=_NO_WINDOW)
                        exported_picture = cv2.imread(str(exported), cv2.IMREAD_COLOR)
                        if paused is None or exported_picture is None or paused.shape != exported_picture.shape:
                            result.fail(f"Frame at {at_ms / 1000:.1f} s: sizes differ or a frame is missing.")
                            continue
                        block = _block_difference(paused, exported_picture)
                        worst[fast] = max(worst[fast], block)
                        name = f"preview-{at_ms}{suffix}.png"
                        _thumbnail(paused, exported_picture, self.pictures / name)
                        result.pictures.append(f"pictures/{name}")
                        if block > PREVIEW_TOLERANCE:
                            which = "Export Media's default (fast) export" if fast else "the exact export"
                            result.fail(f"Frame at {at_ms / 1000:.1f} s: the paused frame and {which} differ by up "
                                        f"to {block:.1f} of 255 in one area (allowed {PREVIEW_TOLERANCE}).")
                for fast, result in results.items():
                    result.detail = (f"Largest area difference {worst[fast]:.1f} of 255 (allowed {PREVIEW_TOLERANCE}); "
                                     "paused frame | export in the pictures.")
        except KeyboardInterrupt:
            raise
        except Exception as error:  # noqa: BLE001
            for result in results.values():
                result.fail(f"{type(error).__name__}: {error}", traceback.format_exc())
        for result in results.values():
            result.seconds = round(time.perf_counter() - started, 1)
            if result.status == "passed" and result.seconds > result.budget_s:
                result.status = "slow"
            self.results.append(result)

    # ----- part 3: the content policy (owner's addendum r3 section 8)
    def part_policy(self) -> None:
        """Blocking, owner confirmation and normal use with MOCKED high, borderline and low scores - no explicit
        material is ever stored - on the sample video: the check, timeline placement and the confirmation."""
        from command_fixtures import basic
        from content_policy import ContentPolicy, PolicyError
        from project import Editor, Project, Source  # noqa: F401
        self.progress(0, 1, "Content policy")
        editor, _refs = basic()
        talk = next(s for s in editor.project.sources if s.media_type == "Video")
        video = media_for(talk, self.media_dir)
        saved_gate = Editor.content_gate
        try:
            for name, score, expected in (("high", 0.97, "blocked"), ("borderline", 0.7, "held"), ("low", 0.05, "ok")):
                self._hold()
                result = Result(f"policy.{name}", "policy", f"Content policy with a {name} score")
                started = time.perf_counter()
                try:
                    policy = ContentPolicy(self.folder / "policy" / name, classifier=_FixedScore(score))
                    verdict = policy.check_file(video, media_type="Video", duration_ms=talk.duration_ms)
                    if verdict.status != expected:
                        result.fail(f"Expected {expected}, the check said {verdict.status}.")
                    Editor.content_gate = staticmethod(policy.gate)
                    trial = Editor(Project.new())
                    source = trial.add_source(media_engine_probe(video))
                    try:
                        trial.add_clip(source, "v1", 0, 0, 1000)
                        placed = True
                    except PolicyError:
                        placed = False
                    if placed != (expected == "ok"):
                        result.fail(f"Timeline placement was {'allowed' if placed else 'refused'} for a {expected} file.")
                    if expected == "held":
                        policy.confirm(video)
                        trial.add_clip(source, "v1", 0, 0, 1000)  # Confirmed by the owner: used normally.
                    if expected == "blocked":
                        try:
                            policy.confirm(video)
                            result.fail("A blocked file could be confirmed.")
                        except PolicyError:
                            pass
                    result.detail = f"{verdict.samples} frames sampled; {verdict.status} as expected."
                except KeyboardInterrupt:
                    raise
                except Exception as error:  # noqa: BLE001
                    result.fail(f"{type(error).__name__}: {error}", traceback.format_exc())
                result.seconds = round(time.perf_counter() - started, 2)
                self.results.append(result)
        finally:
            Editor.content_gate = saved_gate

    # ----- part: Auto Edit goals (order of work step 9)
    def part_auto_edit(self) -> None:
        """Every Auto Edit goal on the sample project: its commands (from the registry), the answer's schema and the
        prompt build; then a scripted plan made of the goal's own commands (their test examples) goes through the
        whole pipeline - validation, dry run, apply as one undo step (to the open sequence; a goal that makes a new
        video, the Daily Short, into a new sequence) - and undo must bring the original back. Real models are not
        called here (the owner's may be slow, paid or absent)."""
        import json
        import auto_plan
        import command_layer
        from command_fixtures import basic, resolve
        from project import clone_data

        class Scripted:
            id, model = "self-test", "scripted"

            def __init__(self, answer):
                self.answer = answer

            def complete_json(self, system, prompt, schema, **_options):
                return self.answer
        goals = list(auto_plan.GOALS)
        for number, goal in enumerate(goals):
            self._hold()
            self.progress(number, len(goals), f"Auto Edit: {auto_plan.GOALS[goal][0]}")
            result = Result(f"auto_edit.{goal}", "auto_edit", f"Auto Edit goal: {auto_plan.GOALS[goal][0]}")
            started = time.perf_counter()
            try:
                specs = auto_plan.commands_for(goal)
                if not specs:
                    raise AssertionError("No registered command is tagged for this goal.")
                auto_plan.plan_schema({spec.id for spec in specs})
                editor, refs = basic()
                auto_plan.build_prompt(editor.project, goal, specs)
                steps = []
                for spec in specs:
                    example = spec.example or {}
                    if example.get("setup") or example.get("expect", "change") != "change":
                        continue
                    try:
                        args = resolve(example.get("args", {}), editor, refs)
                        json.dumps(args)
                    except (KeyError, TypeError, ValueError):
                        continue  # Arguments only a tool can make (records, objects): not a model's step.
                    steps.append({"cmd": spec.id, "args_json": json.dumps(args), "reason": "Self-Test",
                                  "confidence": 0.9})
                    if len(steps) == 2:
                        break
                if not steps:
                    result.detail = f"{len(specs)} commands; none has a test example a model could write."
                else:
                    # Through Vidu's agent runtime (step 10) with the starter rules of a temporary store - never
                    # the owner's rules: plan, act on a copy, observe, fix, stop, and a full trace.
                    import tempfile
                    import agent_runtime
                    from rules_engine import RuleStore
                    with tempfile.TemporaryDirectory(prefix="cutroom-selftest-rules-") as folder:
                        rules = RuleStore(folder).effective(goal=goal, aspect="landscape")
                    original = clone_data(editor.project)
                    plan, trace = agent_runtime.run(Scripted({"summary": "Self-Test", "steps": steps}),
                                                    editor.project, goal, agent_runtime.Context(rules=rules),
                                                    limits=agent_runtime.Limits(fix_rounds=1))
                    kinds = [step.kind for step in trace.steps]
                    if kinds[:3] != ["plan", "act", "observe"] or kinds[-1] != "stop":
                        raise AssertionError(f"The run's trace is not complete: {kinds}")
                    valid = [index for index, step in enumerate(plan.steps) if not step.error]
                    if not valid:
                        raise AssertionError("The scripted plan failed its checks: "
                                             + "; ".join(f"{s.cmd}: {s.error}" for s in plan.steps))
                    auto_plan.apply_plan(editor, plan, valid)
                    derived = goal in auto_plan.DERIVED_GOALS
                    where = "into a new sequence" if derived else "to the open sequence"
                    if (editor.project.sequence_name != original.sequence_name) != derived:
                        raise AssertionError(f"The plan was not applied {where}.")
                    editor.undo()
                    if editor.project != original:
                        raise AssertionError("One undo did not bring the original back.")
                    result.detail = (f"{len(specs)} commands; {len(valid)} step(s) "
                                     f"({', '.join(command_layer.get(plan.steps[i].cmd).title for i in valid)}) "
                                     f"planned through the agent runtime with {len(rules)} rules (trace: "
                                     f"{', '.join(kinds)}), applied {where} and undone.")
            except KeyboardInterrupt:
                raise
            except Exception as error:  # noqa: BLE001
                result.fail(f"{type(error).__name__}: {error}", traceback.format_exc())
            result.seconds = round(time.perf_counter() - started, 2)
            self.results.append(result)

    # ----- part: vision (order of work step 14; docs/PHASE_B_VISION.md sections 1, 3 and 4)
    def part_vision(self) -> None:
        """Phase B vision on the critic gate's media (benchmarks/critic_gate.py: the portrait talk whose face is
        known, the sample footage): the frame sampler and the face map on the sample talk (every sampled time where
        the talk shows has its face, on the known face); then the critic's visual checks and Cutroom's own fixes on
        two seeded golden tasks, a talk and a documentary (every seeded defect found and fixed within the run's
        budget). Full mode runs the whole gate: 10 tasks, 50 defects, found and fixed at least 90 %, no run over its
        budget. Faces come from YuNet when test_media holds it, else from the gate's reference detector; the run
        uses its own temporary vision caches, never the owner's."""
        import tempfile
        if str(REPO / "benchmarks") not in sys.path:
            sys.path.insert(0, str(REPO / "benchmarks"))
        import critic_gate
        if not ((critic_gate.TEST_MEDIA / "photos" / "portrait.jpg").is_file()
                and (critic_gate.TEST_MEDIA / "sample_video.mp4").is_file()):
            self.results.append(Result("vision.all", "vision", "Vision and the critic", "skipped",
                                       detail="test_media has no photos/portrait.jpg or sample_video.mp4."))
            return
        import vision
        self.progress(0, 2, "Vision: the frame sampler and the face map")
        result = Result("vision.sampler", "vision", "Frame sampler and face map on the sample talk")
        started = time.perf_counter()
        try:
            media = critic_gate.make_media(self.media_dir / "critic-gate")
            task = critic_gate.task_talk_en_a(media)
            with tempfile.TemporaryDirectory(prefix="cutroom-selftest-vision-") as folder:
                store, detector = critic_gate.vision_store(Path(folder))
                points = vision.sample_points(task.project, store)
                reasons = sorted({point.reason for point in points})
                if not points or "graphic" not in reasons or "cut" not in reasons:
                    raise AssertionError(f"The sampler's times on the sample talk are incomplete: {reasons}.")
                self._hold()
                seen = vision.observe(task.project, store)
                checked, wrong = 0, []
                for at in seen.times():
                    known = critic_gate.known_face(task, task.project, at)
                    if known is None:
                        continue
                    checked += 1
                    faces = seen.faces.get(at, [])
                    if not any(critic_gate._overlap(face, known) > 0.5 * known[2] * known[3] for face in faces):
                        wrong.append(f"{at} ms: {faces or 'no face'}")
                if not checked or wrong:
                    raise AssertionError("The face map misses the talk's known face at " + "; ".join(wrong[:3])
                                         if wrong else "The face map was not checked: no sampled time shows the talk.")
            result.detail = (f"{len(points)} sample points ({', '.join(reasons)}); the face on the known face at all "
                             f"{checked} sampled times where the talk shows ({detector}).")
        except KeyboardInterrupt:
            raise
        except Exception as error:  # noqa: BLE001
            result.fail(f"{type(error).__name__}: {error}", traceback.format_exc())
        result.seconds = round(time.perf_counter() - started, 2)
        self.results.append(result)
        names = list(critic_gate.TASKS) if self.full else ["talk-en-a", "doc-a"]
        self.progress(1, 2, f"Vision: the critic on {len(names)} seeded golden task(s)")
        started = time.perf_counter()
        try:
            gate = critic_gate.run_gate(names, media_dir=self.media_dir / "critic-gate",
                                        progress=lambda _line: self._hold())
        except KeyboardInterrupt:
            raise
        except Exception as error:  # noqa: BLE001
            failed = Result("vision.gate", "vision", "The critic on seeded golden tasks")
            failed.fail(f"{type(error).__name__}: {error}", traceback.format_exc())
            failed.seconds = round(time.perf_counter() - started, 2)
            self.results.append(failed)
            return
        for run in gate["runs"]:
            item = Result(f"vision.task.{run['task']}", "vision", f"Critic on the golden task {run['task']}",
                          seconds=run["seconds"], budget_s=run["limits"]["time_s"])
            missed = [f"{defect['kind']} ({'not found' if not defect['found'] else 'not fixed'})"
                      for defect in run["defects"] if not (defect["found"] and defect["fixed"])]
            item.detail = (f"{sum(d['found'] for d in run['defects'])}/{len(run['defects'])} seeded defects found, "
                           f"{sum(d['fixed'] for d in run['defects'])} fixed; {len(run['steps'])} own fix step(s), "
                           f"{run['own_rounds']} round(s), {run['outcome']}.")
            if run["over_budget"]:
                item.fail("Over its budget: " + ", ".join(run["over_budget"]))
            elif missed and not self.full:
                item.fail("The critic missed: " + ", ".join(missed))
            elif missed:
                item.detail += " Missed: " + ", ".join(missed) + "."
            self.results.append(item)
        if self.full:
            summary = gate["summary"]
            line = Result("vision.gate", "vision", "The critic gate (found and fixed >= 90 %, within budgets)",
                          seconds=summary["seconds"])
            line.detail = (f"{summary['found']}/{summary['defects']} found ({summary['found_share']:.0%}), "
                           f"{summary['fixed']} fixed ({summary['fixed_share']:.0%}), budgets "
                           f"{'kept' if summary['gate']['budget'] else 'NOT kept'}.")
            if not summary["gate"]["passed"]:
                line.fail("The critic gate failed: " + line.detail)
            self.results.append(line)

    # ----- part: skills (order of work step 15; docs/PHASE_C_SKILLS.md section 5)
    def part_skills(self, bundled: Path | None = None) -> None:
        """Phase C skills. Cutroom's own skills as shipped (skills/ beside the app; ``bundled`` names another folder,
        for the tests) are installed into this run's own skill library - the store's checks: the format, no code, no
        file over 2 MB, every required and example command registered - and their example plans dry-run on their
        fixtures (every step validated and run in order on a copy, none refused). Every skill installed in the data
        folder gets the same checks where it is read (its files are never changed; a copy with the very files of
        one of Cutroom's own was checked as that one). Progressive loading (skills.for_plan) then stays within the
        local and the paid budget for every goal, on this run's library and on the data folder's; and a team
        (agent_runtime.run_team) on a scripted model plans one goal end to end, when this Cutroom has the team."""
        try:
            import skills
        except ImportError:
            self.results.append(Result("skills.all", "skills", "Skills", "skipped",
                                       detail="This Cutroom has no skills module."))
            return
        import command_catalog
        command_catalog.install_commands()
        source = Path(bundled) if bundled is not None else skills.bundled_dir()
        folders = sorted(child for child in source.iterdir() if (child / skills.MANIFEST).is_file()) \
            if source.is_dir() else []
        store = skills.SkillStore(self.folder / "skills-check")  # This run's own library (its templates too).
        shipped = set()
        for number, folder in enumerate(folders):
            self._hold()
            self.progress(number, len(folders) + 3, f"Skill {folder.name}")
            result = Result(f"skills.{folder.name}", "skills", f"Skill {folder.name} (Cutroom's own): format, "
                            "safety, commands and example plans")
            started = time.perf_counter()
            try:
                skill = store.install(folder, first_party=True)
                shipped.add(skills._digest(folder))
                self._check_skill(skill, result)
            except KeyboardInterrupt:
                raise
            except skills.SkillError as error:
                result.fail(str(error))
            except Exception as error:  # noqa: BLE001
                result.fail(f"{type(error).__name__}: {error}", traceback.format_exc())
            result.seconds = round(time.perf_counter() - started, 2)
            self.results.append(result)
        if not folders:
            self.results.append(Result("skills.shipped", "skills", "Cutroom's own skills", "skipped",
                                       detail=f"No skill folder beside the app ({source})."))
        owner = skills.SkillStore(self.data_dir) if (self.data_dir / "skills").is_dir() else None
        for ident, found in (owner.problems() if owner is not None else {}).items():
            self._hold()
            result = Result(f"skills.installed.{ident}", "skills", f"Installed skill {ident}: format, safety, "
                            "commands and example plans")
            started = time.perf_counter()
            try:
                if found:
                    result.fail("; ".join(found))
                elif skills._digest(owner.folder(ident)) in shipped:
                    result.detail = "The very files of Cutroom's own skill, checked above."
                else:
                    self._check_skill(owner.get(ident), result)
            except KeyboardInterrupt:
                raise
            except Exception as error:  # noqa: BLE001
                result.fail(f"{type(error).__name__}: {error}", traceback.format_exc())
            result.seconds = round(time.perf_counter() - started, 2)
            self.results.append(result)
        self._hold()
        self.progress(len(folders) + 1, len(folders) + 3, "Skills: progressive loading within the budgets")
        self.results.append(self._skills_loading([("this run's library", store)]
                                                 + ([("the data folder's", owner)] if owner is not None else [])))
        self._hold()
        self.progress(len(folders) + 2, len(folders) + 3, "Skills: a team on a scripted model")
        self.results.append(self._team_run(store))

    @staticmethod
    def _check_skill(skill, result: Result) -> None:
        """A skill that read cleanly (format, safety and commands): its example plans dry-run on their fixtures."""
        import skills
        problems = skills.check_examples(skill)
        if problems:
            result.fail("; ".join(problems))
        steps = sum(len(example["steps"]) for example in skill.examples)
        examples = (f"{len(skill.examples)} example plan(s), {steps} step(s) dry-run on their fixtures"
                    + ("" if problems else ", every step worked") if skill.examples else "no example plan")
        result.detail = (f"{skill.name} {skill.version}: goals {', '.join(skill.goals)}; SKILL.md {len(skill.text)} "
                         f"characters; {examples}; {len(skill.prefer)} preferred, {len(skill.avoid)} avoided "
                         "command(s).")

    @staticmethod
    def _skills_loading(stores) -> Result:
        """Progressive loading: for every goal, the local and the paid budget, each store: the Skills section stays
        within the budget, at most MAX_LOADED skills are loaded whole, each of them listed, and only enabled skills
        of the goal are listed."""
        import auto_plan
        import skills
        result = Result("skills.loading", "skills", "Skills: progressive loading within the budgets")
        started = time.perf_counter()
        widest, loaded, wrong = {}, 0, []
        try:
            for label, store in stores:
                for goal in auto_plan.GOALS:
                    fitting = {skill.id for skill in store.enabled(goal)}
                    for budget in (skills.LOCAL_BUDGET, skills.REMOTE_BUDGET):
                        selection = skills.for_plan(goal, store, budget_chars=budget)
                        where = f"{label}, {goal}, {budget} characters"
                        if len(selection.text) > budget:
                            wrong.append(f"{where}: {len(selection.text)} characters")
                        if len(selection.loaded) > skills.MAX_LOADED or not set(selection.loaded) <= set(
                                selection.listed):
                            wrong.append(f"{where}: loaded {selection.loaded} of {selection.listed}")
                        if not set(selection.listed) <= fitting:
                            wrong.append(f"{where}: listed {sorted(set(selection.listed) - fitting)}, not on for it")
                        widest[budget] = max(widest.get(budget, 0), len(selection.text))
                        loaded = max(loaded, len(selection.loaded))
            result.detail = (f"{len(auto_plan.GOALS)} goals x 2 budgets on {len(stores)} librar"
                             f"{'y' if len(stores) == 1 else 'ies'}: at most "
                             f"{widest.get(skills.LOCAL_BUDGET, 0)} of {skills.LOCAL_BUDGET} and "
                             f"{widest.get(skills.REMOTE_BUDGET, 0)} of {skills.REMOTE_BUDGET} characters, at most "
                             f"{loaded} skill(s) loaded whole.")
            if wrong:
                result.fail("Over the budget or loaded wrongly: " + "; ".join(wrong[:5]))
        except KeyboardInterrupt:
            raise
        except Exception as error:  # noqa: BLE001
            result.fail(f"{type(error).__name__}: {error}", traceback.format_exc())
        result.seconds = round(time.perf_counter() - started, 2)
        return result

    def _team_run(self, store, goal: str = "documentary") -> Result:
        """One goal end to end by the team (agent_runtime.run_team) on a scripted model: the Director's choice, the
        roles' plans, the merge and the critic, the merged plan applied to the open sequence and one undo bringing
        the original back. Skipped, with the reason, when this Cutroom has no team."""
        import agent_runtime
        import auto_plan
        from command_fixtures import basic
        from project import clone_data
        result = Result("skills.team", "skills", f"A team on a scripted model: the goal {goal} end to end")
        run_team = getattr(agent_runtime, "run_team", None)
        if run_team is None:
            result.status, result.detail = "skipped", "This Cutroom has no team yet (agent_runtime.run_team)."
            return result
        started = time.perf_counter()
        try:
            import skills
            from rules_engine import RuleStore
            with tempfile.TemporaryDirectory(prefix="cutroom-selftest-rules-") as folder:
                rules = RuleStore(folder).effective(goal=goal, aspect="landscape")
            editor, refs = basic()
            original = clone_data(editor.project)
            fields = getattr(agent_runtime.Context, "__dataclass_fields__", {})
            extra = {}
            if "skills_text" in fields:
                extra["skills_text"] = skills.for_plan(goal, store, budget_chars=skills.LOCAL_BUDGET).text
            model = _ScriptedTeamModel(editor, refs)
            plan, trace = run_team(model, editor.project, goal, agent_runtime.Context(rules=rules, **extra),
                                   limits=agent_runtime.Limits(fix_rounds=1))
            kinds = [step.kind for step in trace.steps]
            if not kinds or kinds[-1] != "stop":
                raise AssertionError(f"The team's trace is not complete: {kinds}")
            valid = [index for index, step in enumerate(plan.steps) if not step.error]
            if not valid:
                raise AssertionError("The team's merged plan has no step that passed its checks: "
                                     + "; ".join(f"{s.cmd}: {s.error}" for s in plan.steps))
            auto_plan.apply_plan(editor, plan, valid)
            if editor.project.sequence_names != original.sequence_names:
                raise AssertionError("The team's plan was not applied to the open sequence.")
            editor.undo()
            if editor.project != original:
                raise AssertionError("One undo did not bring the original back.")
            result.detail = (f"{model.requests} request(s) to the scripted model; {len(valid)} of {len(plan.steps)} "
                             f"merged step(s) passed and were applied to the open sequence, then undone; trace: "
                             f"{', '.join(dict.fromkeys(kinds))}.")
        except KeyboardInterrupt:
            raise
        except Exception as error:  # noqa: BLE001
            result.fail(f"{type(error).__name__}: {error}", traceback.format_exc())
        result.seconds = round(time.perf_counter() - started, 2)
        return result

    # ----- part 4: the interface
    # ----- part: extensions (order of work step 11; owner's addendum r3 section 1: "each installed extension's
    # commands and its install check run, including Template Studio generating and saving one template")
    def part_extensions(self, packages=None) -> None:
        """Each first-party extension package (extensions/<name>/ in the repository, or the copies bundled with the
        app; ``packages`` names others, for the tests) installed into this run's own data folder through the
        extension manager: its install check (self_check), every command-layer command it registered (the same
        check as the commands part: run, validator, undo exact, redo, the picture), every menu command it registers
        (dialogs answered automatically; nothing may block or crash), and a clean removal that leaves the project
        unchanged. The owner's own extensions folder is never touched."""
        import command_layer
        from extensions import ExtensionManager
        from project import clone_data
        packages = list(packages) if packages is not None else first_party_packages()
        self.progress(0, max(1, len(packages)), "Extensions")
        if not packages:
            self.results.append(Result("extensions.all", "extensions", "Extensions", "skipped",
                                       detail="No extension package found beside the app (extensions/<name>/extension.json)."))
            return
        app = _qt_application()
        host = _ExtensionHost(self)
        manager = ExtensionManager(host.data_dir / "extensions", host)
        answers = _InterfacePass(self)
        for number, folder in enumerate(packages):
            self._hold()
            ident = folder.name
            self.progress(number, len(packages), f"Extension {ident}")
            before = clone_data(host.editor.project)
            result = Result(f"ext.{ident}.install", "extensions", f"Extension {ident}: install and start")
            started = time.perf_counter()
            record = None
            try:
                record = manager.install(folder, replace=True)
                problem = record.error or getattr(record, "version_error", "")
                if problem:
                    result.fail(problem)
                else:
                    panels = [entry for entry in host.panels if entry[0] == ident]
                    result.detail = (f"{record.manifest.name} {record.manifest.version}; permissions: "
                                     f"{', '.join(record.manifest.permissions) or 'none'}; {len(record.commands)} "
                                     f"menu command(s), {len(record.command_ids)} command-layer command(s), "
                                     f"{len(panels)} panel(s) built.")
            except KeyboardInterrupt:
                raise
            except Exception as error:  # noqa: BLE001
                result.fail(f"{type(error).__name__}: {error}", traceback.format_exc())
            result.seconds = round(time.perf_counter() - started, 2)
            self.results.append(result)
            if record is None or result.status == "failed":
                continue
            self._hold()
            result = Result(f"ext.{ident}.self_check", "extensions", f"Extension {ident}: install check (self_check)")
            started = time.perf_counter()
            try:
                outcome = manager.run_self_check(ident)
                if not outcome.get("ok"):
                    result.fail(str(outcome.get("error") or outcome)[:600])
                else:
                    result.detail = str(outcome.get("detail") or ("Declares no self_check." if outcome.get("skipped")
                                                                   else "ok"))[:300]
            except KeyboardInterrupt:
                raise
            except Exception as error:  # noqa: BLE001
                result.fail(f"{type(error).__name__}: {error}", traceback.format_exc())
            result.seconds = round(time.perf_counter() - started, 2)
            self.results.append(result)
            for command_id in list(record.command_ids):
                self._hold()
                spec = command_layer.REGISTRY.get(command_id)
                if spec is None:
                    result = Result(f"ext.{ident}.command_layer.{command_id}", "extensions",
                                    f"Extension {ident}: command {command_id}", "failed",
                                    error="The command is no longer registered after the install check.")
                else:
                    result = self.check_command(spec)
                    result.id, result.area = f"ext.{ident}.command_layer.{command_id}", "extensions"
                    result.title = f"Extension {ident}: command {command_id} ({spec.title})"
                self.results.append(result)
            restore = answers._patch()  # Every dialog answered at once, as in the interface pass.
            try:
                for title, callback, _shortcut in list(record.commands):
                    self._hold()
                    result = Result(f"ext.{ident}.command.{title}", "extensions", f"Extension {ident}: {title}")
                    started = time.perf_counter()
                    try:
                        if manager.run_command(ident, callback) is False:
                            result.fail(record.error or "The command failed (see the app log).")
                        app.processEvents()
                    except KeyboardInterrupt:
                        raise
                    except Exception as error:  # noqa: BLE001
                        result.fail(f"{type(error).__name__}: {error}", traceback.format_exc())
                    result.seconds = round(time.perf_counter() - started, 2)
                    self.results.append(result)
            finally:
                restore()
            result = Result(f"ext.{ident}.remove", "extensions", f"Extension {ident}: clean removal")
            started = time.perf_counter()
            try:
                manager.remove(ident)
                if (manager.directory / ident).exists():
                    result.fail("The extension folder is still there after removal.")
                elif ident in manager.records:
                    result.fail("The extension is still listed after removal.")
                elif any(entry[0] == ident for entry in host.panels):
                    result.fail("A panel of the extension is still registered after removal.")
                elif host.editor.project != before:
                    result.fail("Removing the extension changed the project.")
                else:
                    result.detail = "Folder, commands and panels gone; the project is unchanged."
            except KeyboardInterrupt:
                raise
            except Exception as error:  # noqa: BLE001
                result.fail(f"{type(error).__name__}: {error}", traceback.format_exc())
            result.seconds = round(time.perf_counter() - started, 2)
            self.results.append(result)

    def part_interface(self, window_factory=None) -> None:
        """Open every panel, workspace, menu and menu action offscreen with a screenshot; nothing may raise or
        freeze. Dialogs are shown without blocking and closed, file pickers answer "cancel", questions "no"."""
        interface = _InterfacePass(self, window_factory)
        interface.run()

    # ----- part 4: golden projects (Full)
    def part_golden(self) -> None:
        import golden_projects
        folder = golden_projects.DEFAULT_FOLDER
        if not (folder / "approved").exists():
            self.results.append(Result("golden.all", "golden", "Golden projects", "skipped",
                                       detail=f"No approved golden renders in {folder} yet."))
            return
        self.progress(0, 1, "Golden projects")
        started = time.perf_counter()
        outcome = golden_projects.check(folder)
        for name, item in outcome["results"].items():
            result = Result(f"golden.{name}", "golden", f"Golden project {name}", seconds=item.get("export_s") or 0)
            if item["differences"]:
                result.fail(" ".join(item["differences"][:4]))
            self.results.append(result)
        self.parts.append({"part": "golden report", "seconds": round(time.perf_counter() - started, 1),
                           "note": outcome["report"]})

    # ----- part 5: speed (Full)
    @staticmethod
    def _quick_metrics() -> set[str]:
        """The metrics the quick benchmark run measures (benchmarks/budgets.py: QUICK's budgets)."""
        if str(REPO / "benchmarks") not in sys.path:
            sys.path.insert(0, str(REPO / "benchmarks"))
        import budgets
        return {metric for metric, (_unit, _better, budget) in budgets.METRICS.items() if budget in budgets.QUICK}

    def speed_baseline(self) -> Path | None:
        """The newest recorded baseline that holds at least one of the quick run's metrics. Since the export budgets
        (38f1cdf) a baseline file may hold only the exports; by name it sorts after the interactive one, and comparing
        the quick run with it gives no rows at all - the speed part then said nothing (review of 38f1cdf)."""
        wanted = self._quick_metrics()
        for path in sorted(self.budgets_dir.glob("baseline-*.json"), reverse=True):
            try:
                metrics = json.loads(path.read_text(encoding="utf-8")).get("metrics", {})
            except (OSError, ValueError):
                continue
            if wanted & set(metrics):
                return path
        return None

    def part_speed(self) -> None:
        baseline = self.speed_baseline()
        if baseline is None:
            self.results.append(Result("speed.all", "speed", "Performance budgets", "skipped",
                                       detail="No recorded baseline with the quick metrics (startup, paused frames, "
                                              "live playback, scrub) in benchmarks/budgets/baseline-*.json."))
            return
        self.progress(0, 1, "Performance budgets")
        label = f"selftest-{self.stamp}"
        proc_guard.run([sys.executable, "-B", str(REPO / "benchmarks" / "budgets.py"), "--quick", "--label", label,
                        "--compare", str(baseline)], capture_output=True, text=True, timeout=7200, cwd=REPO,
                       creationflags=_NO_WINDOW)
        path = self.budgets_dir / f"{label}.json"  # budgets.py writes its result there.
        if not path.exists():
            self.results.append(Result("speed.all", "speed", "Performance budgets", "failed",
                                       error="The benchmark run wrote no result."))
            return
        data = json.loads(path.read_text(encoding="utf-8"))
        rows = data.get("comparison", {}).get("rows", [])
        if not rows:
            errors = "; ".join(data.get("errors", []))
            self.results.append(Result("speed.all", "speed", "Performance budgets", "untested",
                                       detail=f"The quick run and the baseline {baseline.name} share no metric, so "
                                              "nothing was compared" + (f" (benchmark errors: {errors})" if errors
                                                                        else ".")))
            return
        for row in rows:
            self.performance.append(row)
            if row["status"] == "MISSING":  # The baseline has it; this run could not measure it.
                self.results.append(Result(f"speed.{row['metric']}", "speed", row["metric"], "untested",
                                           detail=f"baseline {row['baseline']:.4g}; this run gave no value (the "
                                                  "benchmark could not measure it: see the run's errors)"))
                continue
            status = "slow" if row["status"] == "REGRESSION" else "passed"
            self.results.append(Result(f"speed.{row['metric']}", "speed", row["metric"], status,
                                       detail=f"baseline {row['baseline']:.4g}, now {row['current']:.4g} "
                                              f"({row['worse_percent']:+.1f} % worse)"))

    # ----- reporting
    def _report_issues(self) -> None:
        try:
            from issue_reports import IssueReports
            reports = IssueReports(self.data_dir)
        except Exception:  # noqa: BLE001 - the report still lists the failures
            return
        reported = getattr(self, "_reported", set())
        self._reported = reported
        for result in self.results:
            if result.status != "failed" or id(result) in reported:
                continue
            reported.add(id(result))
            try:
                issue = reports.report(
                    category="self-test", title=f"Self-Test: {result.id} failed",
                    severity="error" if result.area in ("commands", "health") else "warning",
                    where=f"self-test {result.area}: {result.id}",
                    what_ran={"self_test": self.stamp, "part": result.area, "check": result.id,
                              "mode": "full" if self.full else "quick"},
                    what_happened={"error": result.error, "trace": result.trace[-4000:]},
                    reproduce={"run": "python self_test.py" + (" --full" if self.full else ""),
                               "example": "the command's test example in command_catalog.py" if result.area ==
                               "commands" else result.area},
                    next_step="Reproduce it, write a failing regression test, fix it, mark the report resolved.")
                if issue is not None:
                    self.issues.append(str(issue))
            except Exception:  # noqa: BLE001 - the Markdown report still lists the failure
                continue

    def previous(self) -> dict | None:
        runs = sorted(p for p in self.out_root.glob("*/report.json") if p.parent.name < self.stamp)
        if not runs:
            return None
        try:
            return json.loads(runs[-1].read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def counts(self) -> dict:
        return {status: sum(1 for r in self.results if r.status == status) for status in STATUSES}

    def write_report(self, *, cancelled: bool = False) -> None:
        counts = self.counts()
        verdict = ("CANCELLED" if cancelled else "PROBLEMS FOUND" if counts["failed"] else
                   "SLOWER THAN BUDGET" if counts["slow"] else "ALL GOOD")
        previous = self.previous()
        changes = {"newly broken": [], "newly fixed": [], "newly slow": []}
        if previous:
            before = {item["id"]: item["status"] for item in previous.get("results", [])}
            for result in self.results:
                old = before.get(result.id)
                if result.status == "failed" and old not in (None, "failed"):
                    changes["newly broken"].append(result.id)
                elif old == "failed" and result.status == "passed":
                    changes["newly fixed"].append(result.id)
                elif result.status == "slow" and old == "passed":
                    changes["newly slow"].append(result.id)
        data = {"format": "cutroom-self-test", "version": 1, "stamp": self.stamp, "full": self.full,
                "verdict": verdict, "counts": counts, "changes": changes, "parts": self.parts,
                "performance": self.performance, "issues": self.issues,
                "results": [asdict(result) for result in self.results]}
        (self.folder / "report.json").write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        sheet = self._visual_sheet()
        lines = [f"# Self-Test {self.stamp[:8]} {self.stamp[9:11]}:{self.stamp[11:13]} - {verdict}", "",
                 f"Mode: {'Full' if self.full else 'Quick'}. Passed {counts['passed']}, failed {counts['failed']}, "
                 f"slow {counts['slow']}, untested {counts['untested']}, not run {counts['skipped']}.", ""]
        if previous:
            lines += ["## Since the previous run", ""]
            for name, items in changes.items():
                lines.append(f"- {name.capitalize()}: {', '.join(items) if items else 'none'}")
            lines.append("")
        problems = [r for r in self.results if r.status in ("failed", "slow", "untested")]
        lines += ["## Problems", ""] if problems else ["## Problems", "", "None.", ""]
        for result in problems:
            lines.append(f"- **{result.status.upper()}** {result.id} ({result.title}): "
                         f"{result.error or result.detail} [{result.seconds:.1f} s]")
        if problems:
            lines.append("")
        if self.performance:
            lines += ["## Performance (baseline against now)", "", "| Budget | Baseline | Now | Worse % | Status |",
                      "| --- | --- | --- | --- | --- |"]
            lines += [f"| {row['metric']} | {_number(row['baseline'])} | {_number(row['current'])} | "
                      f"{_number(row['worse_percent'], '+.1f')} | {row['status']} |" for row in self.performance]
            lines.append("")
        lines += ["## Every check", "", "| Status | Check | Seconds | Note |", "| --- | --- | --- | --- |"]
        for result in sorted(self.results, key=lambda r: (STATUSES.index(r.status), r.area, r.id)):
            note = (result.error or result.detail).replace("|", "/")
            lines.append(f"| {result.status} | {result.id} | {result.seconds:.1f} | {note} |")
        lines += ["", "## Health of the test", ""]
        lines += [f"- {part['part']}: {part['seconds']} s{(' - ' + part['note']) if part['note'] else ''}"
                  for part in self.parts]
        if sheet:
            lines += ["", f"Visual sheet: {sheet.name} (before | after for each rendered change)."]
        if self.issues:
            lines += ["", f"Issue reports written: {len(self.issues)} (in {self.data_dir / 'ISSUES'})."]
        lines += ["", "## Limits", "", LIMITS, ""]
        (self.folder / "REPORT.md").write_text("\n".join(lines), encoding="utf-8")
        self._write_html(data, problems, sheet)

    def _write_html(self, data: dict, problems: list, sheet: Path | None) -> None:
        """REPORT.html: the same report for the owner's browser (opened when a run from the app ends)."""
        from html import escape
        colours = {"failed": "#c0392b", "slow": "#d9822b", "untested": "#8e44ad", "skipped": "#7f8c8d",
                   "passed": "#3f9b4a"}
        counts = data["counts"]
        chips = " ".join(f'<span class="chip" style="background:{colours[s]}">{s} {counts[s]}</span>' for s in STATUSES)
        rows = "".join(
            f'<tr><td style="color:{colours[r.status]}">{r.status}</td><td>{escape(r.id)}</td><td>{r.seconds:.1f}</td>'
            f"<td>{escape(r.error or r.detail)}</td></tr>"
            for r in sorted(self.results, key=lambda r: (STATUSES.index(r.status), r.area, r.id)))
        problem_items = "".join(f"<li><b>{r.status.upper()}</b> {escape(r.id)}: {escape(r.error or r.detail)}</li>"
                                for r in problems) or "<li>None.</li>"
        changes = "".join(f"<li>{escape(name.capitalize())}: {escape(', '.join(items) or 'none')}</li>"
                          for name, items in data["changes"].items()) if self.previous() else ""
        html = f"""<!doctype html><meta charset="utf-8"><title>Self-Test {self.stamp}</title>
<style>body{{font:14px Segoe UI,Arial,sans-serif;margin:24px;color:#1d232b}}h1{{font-size:22px}}
.chip{{color:#fff;border-radius:10px;padding:2px 9px;margin-right:4px;font-size:12px}}
table{{border-collapse:collapse;width:100%;font-size:12px}}td,th{{border-bottom:1px solid #e3e6ea;padding:4px 6px;
text-align:left;vertical-align:top}}img{{max-width:100%;border:1px solid #e3e6ea}}</style>
<h1>Self-Test {self.stamp[:8]} {self.stamp[9:11]}:{self.stamp[11:13]}: {escape(data["verdict"])}</h1>
<p>{"Full" if self.full else "Quick"} run. {chips}</p>
{f"<h2>Since the previous run</h2><ul>{changes}</ul>" if changes else ""}
<h2>Problems</h2><ul>{problem_items}</ul>
{f'<h2>Visual sheet</h2><p><img src="{sheet.name}"></p>' if sheet else ""}
<h2>Every check</h2><table><tr><th>Status</th><th>Check</th><th>Seconds</th><th>Note</th></tr>{rows}</table>
<h2>Limits</h2><p>{escape(LIMITS)}</p>"""
        (self.folder / "REPORT.html").write_text(html, encoding="utf-8")

    def _visual_sheet(self) -> Path | None:
        import cv2
        import numpy as np
        files = sorted(self.pictures.glob("*.png"))
        if not files:
            return None
        tiles = []
        for path in files[:120]:
            picture = cv2.imread(str(path), cv2.IMREAD_COLOR)
            if picture is None:
                continue
            scale = 120 / picture.shape[0]
            picture = cv2.resize(picture, (max(1, round(picture.shape[1] * scale)), 120))
            label = np.full((18, picture.shape[1], 3), 255, np.uint8)
            cv2.putText(label, path.stem[:40], (2, 13), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (40, 40, 40), 1)
            tiles.append(np.vstack([picture, label]))
        if not tiles:
            return None
        width = max(tile.shape[1] for tile in tiles)
        tiles = [np.hstack([t, np.full((t.shape[0], width - t.shape[1], 3), 255, np.uint8)]) if t.shape[1] < width
                 else t for t in tiles]
        columns = max(1, 1800 // (width + 6))
        rows = []
        for start in range(0, len(tiles), columns):
            row = tiles[start:start + columns]
            row += [np.full_like(tiles[0], 255)] * (columns - len(row))
            spaced = []
            for tile in row:
                spaced += [tile, np.full((tile.shape[0], 6, 3), 255, np.uint8)]
            rows += [np.hstack(spaced), np.full((6, (width + 6) * columns, 3), 255, np.uint8)]
        path = self.folder / "sheet.png"
        cv2.imwrite(str(path), np.vstack(rows))
        return path


SKIP_ACTIONS = ("exit", "quit", "close project", "close window", "restart", "self-test", "open recent",
                "install extension", "remove extension", "uninstall", "check for updates")
FREEZE_S = 15.0  # A step longer than this is "slow" (the budget in the report); only the watchdog below fails one.
HANG_S = 60.0  # A step blocked this long is a frozen interface: reported, and the run ends with its report.
# The Self-Test's own process (main()) ends at a frozen step (os._exit after the report). Run in another process (a
# unit test, a benchmark), the watchdog instead fails the step and closes the open dialogs so the run goes on; only a
# step still blocked HANG_S (at least RESCUE_GRACE_S) later - a deadlock, not a dialog - ends the process.
EXIT_ON_HANG = False
RESCUE_GRACE_S = 30.0
def first_party_packages() -> list[Path]:
    """The extension packages Cutroom ships: extensions/<name>/extension.json in the repository, or the copies
    bundled beside a built app (build_installer adds the folder)."""
    base = Path(getattr(sys, "_MEIPASS", REPO)) / "extensions"
    if not base.is_dir():
        return []
    return sorted(folder for folder in base.iterdir() if folder.is_dir() and (folder / "extension.json").is_file())


class _ExtensionHost:
    """The window's services an extension may use, headless and on this run's own data: a real Editor on the basic
    fixture, model settings whose consent is always refused (the Self-Test sends nothing anywhere), panels built at
    once (a panel that cannot be made fails the install step), jobs run on the spot, media imported into the fixture's
    bin, its own template library and asset library, a content check with a scripted low score (the Self-Test never
    needs the classifier's model; the policy part checks the policy itself), the playhead at 0. The publishing
    services (API v2.2) answer from the fixture: exports and frames of it with real stand-in media (Export Media's own
    export work, its final content check included) into the paths the extension gives (its data folder, inside this
    run's folder), its markers, shape, transcript and captions, no spelling flags (the Self-Test never reads the
    owner's Vidu memory), and a web page is recorded, never opened. Thumbnail scores (API v2.3) come from the
    fixture's stand-in media with this run's own vision caches. The skill library (API v2.4) is this run's own, in
    its host's data folder: an extension's skills never reach the owner's."""

    def __init__(self, test: SelfTest):
        import command_catalog
        from ai_providers import AISettings
        from command_fixtures import basic
        from content_policy import ContentPolicy
        command_catalog.install_commands()
        self.test = test
        self.data_dir = test.folder / "extension-host"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.editor, _refs = basic()
        self.auto_edit = type("AutoEdit", (), {})()
        self.auto_edit.settings = AISettings(self.data_dir)
        self.content_policy = ContentPolicy(self.data_dir / "policy", classifier=_FixedScore(0.05))
        try:
            from template_format import TemplateStore
            self.template_store = TemplateStore(self.data_dir / "templates")
        except ImportError:
            self.template_store = None
        self.panels: list = []
        self.messages: list = []
        self.opened_urls: list = []  # api.open_url: recorded; the Self-Test opens no browser.
        self._skills = None  # api.skills (v2.4): this run's own library, made when an extension first asks.

    def project_copy(self):
        from project import clone_data
        return clone_data(self.editor.project)

    def apply_edit(self, operation) -> bool:
        operation(self.editor)
        return True

    def show_status(self, text: str) -> None:
        self.messages.append(str(text))

    def run_command(self, ident, command_id, args):
        import command_layer
        return command_layer.run(self.editor, command_id, args, source_name=f"extension:{ident}")

    def provider_consent(self, provider_id, what: str = "text") -> bool:
        return False  # Nothing leaves the PC during a Self-Test: no text, no frames.

    def add_extension_panel(self, ident, key, title, factory) -> None:
        widget = factory()
        if widget is None:
            raise ValueError(f"The panel '{key}' of {ident} could not be built.")
        self.panels.append((ident, key, title, widget))

    def remove_extension_panels(self, ident) -> None:
        self.panels = [entry for entry in self.panels if entry[0] != ident]

    def show_extension_panel(self, ident, key) -> None:
        self.messages.append(f"show {ident}:{key}")

    def import_paths(self, paths) -> list:
        from media_engine import probe_media
        return [self.editor.add_source(probe_media(path)) for path in paths]

    def start_background(self, work, done, failed, label) -> None:
        import threading
        try:
            done(work(threading.Event(), lambda value: None))
        except Exception as error:  # noqa: BLE001 - reported to the extension like the window's Job does
            (failed or self.show_status)(str(error))

    def brand_kit_payload(self):
        return None

    def check_media(self, path):
        from pathlib import Path as _Path
        audio = _Path(path).suffix.lower() in (".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac", ".wma")
        return self.content_policy.check_file(path, media_type="Audio" if audio else None)

    def asset_library(self):
        from asset_library import AssetLibrary
        return AssetLibrary(self.data_dir)

    def playhead_ms(self) -> int:
        return 0

    # API v2.2 (step 13): the publishing services, headless.
    def export_project(self, settings, out_path, progress=None, cancel=None):
        from main_window import export_work
        if not self.editor.project.clips:
            raise ValueError("Add timeline clips before exporting.")
        work, _sound_only = export_work(realize(self.editor.project, self.test.media_dir), Path(out_path), settings,
                                        overwrite=bool(settings.get("overwrite")), content_policy=self.content_policy)
        return work(cancel, progress)

    def markers(self) -> list:
        from extensions import project_markers
        return project_markers(self.editor.project)

    def sequence_shape(self) -> dict:
        from extensions import sequence_shape
        return sequence_shape(self.editor.project)

    def transcript_text(self, max_chars: int = 6000) -> str:
        from extensions import transcript_text
        return transcript_text(self.editor.project, max_chars)

    def caption_texts(self) -> list:
        from extensions import caption_texts
        return caption_texts(self.editor.project)

    def spelling_flags(self, texts) -> list:
        """[] unless the host's editor carries Vidu data of its own (a test's): never the owner's memory."""
        from extensions import spelling_flags
        vidu = getattr(self.editor, "vidu", None)
        return spelling_flags(texts, vidu.memory.spellings(self.editor.project.id)) if vidu is not None else []

    def frame_at(self, at_ms: int, out_png, height=720):
        from media_engine import render_frame
        project = realize(self.editor.project, self.test.media_dir)
        position = min(max(0, int(at_ms)), max(0, project.duration_ms - 1))
        return render_frame(project, position, Path(out_png), height=height, overwrite=True)

    def open_url(self, url: str) -> None:
        self.opened_urls.append(str(url))

    # API v2.3 (step 14): vision.
    def thumbnail_scores(self, count: int = 6) -> list:
        """The fixture's best thumbnail frames, its stand-in media scored with this run's own vision caches."""
        from extensions import thumbnail_scores
        return thumbnail_scores(realize(self.editor.project, self.test.media_dir), self.data_dir, count)

    # API v2.4 (step 15): skills.
    def skill_store(self):
        """This run's own skill library (<host data>/skills), without Cutroom's own skills installed: what an
        extension installs and lists is its own doing alone. None when this Cutroom has no skills module."""
        if self._skills is None:
            try:
                import skills
            except ImportError:
                return None
            self._skills = skills.SkillStore(self.data_dir)
        return self._skills

    def skills_changed(self) -> None:
        self.messages.append("skills changed")


class _ScriptedTeamModel:
    """A deterministic model for the Self-Test's team run: each request is answered from its schema alone. A plan's
    schema (a "steps" list whose "cmd" names the offered commands) gets up to two steps made of those commands' own
    test examples (on the fixture the run plans on); any other schema (the Director's choice of roles, a brief) is
    filled in from the schema itself: every choice of a list once, the first choice of a single value."""

    id, model = "self-test", "scripted"

    def __init__(self, editor, refs):
        self.editor, self.refs = editor, refs
        self.requests = 0

    def complete_json(self, system, prompt, schema, **_options):
        self.requests += 1
        return self._fill(schema or {})

    def _steps(self, offered) -> list:
        import command_layer
        from command_fixtures import resolve
        steps = []
        for command in offered:
            spec = command_layer.REGISTRY.get(command)
            example = (spec.example or {}) if spec is not None else {}
            if not example or example.get("setup") or example.get("expect", "change") != "change" \
                    or example.get("fixture", "basic") != "basic":
                continue
            try:
                args = resolve(example.get("args", {}), self.editor, self.refs)
                arguments = json.dumps(args)
            except (KeyError, TypeError, ValueError):
                continue  # Arguments only a tool can make (records, objects): not a model's step.
            steps.append({"cmd": command, "args_json": arguments, "reason": "Self-Test", "confidence": 0.9})
            if len(steps) == 2:
                break
        return steps

    def _fill(self, schema: dict):
        kind = schema.get("type")
        kind = next((item for item in kind if item != "null"), "string") if isinstance(kind, list) else kind
        if "enum" in schema:
            return schema["enum"][0] if schema["enum"] else ""
        if kind == "object" or "properties" in schema:
            properties = schema.get("properties", {})
            steps = properties.get("steps", {})
            offered = steps.get("items", {}).get("properties", {}).get("cmd", {}).get("enum")
            answer = {}
            for name, item in properties.items():
                if name == "steps" and offered is not None:
                    answer[name] = self._steps(offered)
                else:
                    answer[name] = self._fill(item)
            return answer
        if kind == "array":
            items = schema.get("items", {})
            limit = schema.get("maxItems")
            choices = items.get("enum")
            if choices is None:  # A list of objects with one choice each (a role and its brief): each choice once.
                choices = next((list(item["enum"]) for item in items.get("properties", {}).values()
                                if isinstance(item, dict) and item.get("enum")), None)
                if choices is not None:
                    name = next(key for key, item in items["properties"].items()
                                if isinstance(item, dict) and item.get("enum"))
                    values = []
                    for choice in choices:
                        value = self._fill(items)
                        value[name] = choice
                        values.append(value)
                    return values[:limit] if limit else values
                return [self._fill(items)] * max(1, schema.get("minItems", 1))
            return list(choices)[:limit] if limit else list(choices)
        if kind in ("number", "integer"):
            value = 0.9 if kind == "number" else 1
            if "minimum" in schema:
                value = max(value, schema["minimum"])
            if "maximum" in schema:
                value = min(value, schema["maximum"])
            return value
        if kind == "boolean":
            return True
        return "Self-Test"


_ABSENT = object()


class _InterfacePass:
    """The Self-Test's interface part: every panel, workspace, menu and menu action of a window, offscreen."""

    def __init__(self, test: SelfTest, window_factory=None, menus: tuple[str, ...] | None = None):
        self.test, self.window_factory, self.menus = test, window_factory, menus
        self.current = ""
        self.errors: list[str] = []
        self.shots = 0
        self.step_pictures: list[str] = []

    # ----- safety nets: nothing may block, every error is caught
    def _patch(self):
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import (QColorDialog, QDialog, QFileDialog, QFontDialog, QInputDialog, QMenu,
                                       QMessageBox)
        app = _qt_application()
        saved = []

        def patch(owner, name, replacement):
            saved.append((owner, name, owner.__dict__.get(name, _ABSENT)))  # Inherited: removed again afterwards.
            setattr(owner, name, replacement)

        def show_and_close(dialog, *args, **kwargs):  # Non-blocking stand-in for exec(): picture, then Cancel.
            dialog.show()
            app.processEvents()
            self._shot(dialog, "dialog")
            dialog.hide()
            return 0

        def show_menu(menu, *args, **kwargs):
            menu.popup(menu.pos())
            app.processEvents()
            self._shot(menu, "menu")
            menu.hide()
            return None

        owners = (QDialog, QMessageBox, QFileDialog, QInputDialog, QColorDialog, QFontDialog)
        qt_execs = {id(owner.exec) for owner in owners}  # Qt's own exec, before the patch.
        for owner in owners:
            patch(owner, "exec", show_and_close)
        # A dialog class holding a copy of Qt's own exec in its own dictionary (a test that "restored" an inherited
        # exec by hand leaves one) would hide the patch above and open a real modal dialog: patch those too.
        seen, waiting = set(), list(owners)
        while waiting:
            for subclass in waiting.pop().__subclasses__():
                if subclass in seen:
                    continue
                seen.add(subclass)
                waiting.append(subclass)
                if id(subclass.__dict__.get("exec")) in qt_execs:
                    patch(subclass, "exec", show_and_close)
        patch(QMenu, "exec", show_menu)
        cancel = QMessageBox.StandardButton.Cancel
        patch(QMessageBox, "question", staticmethod(lambda *a, **k: cancel))
        for name in ("information", "warning", "critical"):
            patch(QMessageBox, name, staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
        patch(QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: ("", "")))
        patch(QFileDialog, "getOpenFileNames", staticmethod(lambda *a, **k: ([], "")))
        patch(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: ("", "")))
        patch(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: ""))
        for name, empty in (("getText", ""), ("getItem", ""), ("getInt", 0), ("getDouble", 0.0),
                            ("getMultiLineText", "")):
            patch(QInputDialog, name, staticmethod(lambda *a, _e=empty, **k: (_e, False)))
        patch(QColorDialog, "getColor", staticmethod(lambda *a, **k: QColor()))
        from PySide6.QtGui import QDesktopServices
        patch(QDesktopServices, "openUrl", staticmethod(lambda *a, **k: True))  # Nothing opens on the owner's screen.
        startfile = getattr(os, "startfile", None)
        if startfile is not None:
            os.startfile = lambda *a, **k: None

        def restore():
            for owner, name, original in reversed(saved):
                if original is _ABSENT:
                    delattr(owner, name)
                else:
                    setattr(owner, name, original)
            if startfile is not None:
                os.startfile = startfile
        return restore

    def _excepthook(self, kind, value, trace):
        self.errors.append(f"{kind.__name__}: {value}\n" + "".join(traceback.format_tb(trace))[-3000:])

    def _shot(self, widget, kind: str) -> str:
        self.shots += 1
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in self.current)[:60] or "window"
        name = f"ui-{self.shots:03d}-{kind}-{safe}.png"
        try:
            widget.grab().save(str(self.test.pictures / name))
        except Exception:  # noqa: BLE001 - a picture is a nice-to-have
            return ""
        self.step_pictures.append(f"pictures/{name}")
        return f"pictures/{name}"

    # ----- the window
    def _window(self):
        if self.window_factory is not None:
            return self.window_factory()
        from command_fixtures import basic
        from main_window import MainWindow
        folder = Path(tempfile.mkdtemp(prefix="cutroom-selftest-ui-"))
        window = MainWindow(data_dir=folder / "appdata", offer_recovery=False)
        editor, _refs = basic()
        window.editor.reset(realize(editor.project, self.test.media_dir), saved=True)
        window.resize(1600, 900)
        window.show()
        window._refresh()
        return window

    def _settle(self, window) -> None:
        """Cancel a media job an action started (an export, an analysis), so the next step starts clean."""
        app = _qt_application()
        job = getattr(window, "job", None)
        if job is not None and hasattr(job, "cancel"):
            job.cancel()
            if hasattr(job, "wait"):
                job.wait(15000)
            for _ in range(20):  # Its finished signal clears window.job.
                app.processEvents()
                if getattr(window, "job", None) is None:
                    break
                time.sleep(0.05)

    def _close(self, window) -> None:
        app = _qt_application()
        try:
            self._settle(window)
            preview = getattr(window, "live_preview", None)
            if preview is not None:
                preview.stop()
            editor = getattr(window, "editor", None)
            if editor is not None:
                editor.mark_saved()
            window.close()
            window.deleteLater()
            app.processEvents()
        except Exception:  # noqa: BLE001
            pass

    def _step(self, check_id: str, title: str, action) -> None:
        """Run one interface step with error capture, freeze timing and a picture of any new window."""
        from PySide6.QtWidgets import QApplication
        app = _qt_application()
        self.test._hold()
        self.steps_done = getattr(self, "steps_done", 0) + 1
        self.test.progress(self.steps_done, self.steps_done + 1, f"Interface {check_id}")
        self.current = check_id
        self.step_started = time.monotonic()
        self.errors, self.step_pictures = [], []
        before = {id(w) for w in QApplication.topLevelWidgets() if w.isVisible()}
        result = Result(check_id, "interface", title, budget_s=FREEZE_S)
        result.pictures = self.step_pictures  # Every picture taken during the step (dialogs, menus, panels).
        started = time.perf_counter()
        try:
            action()
            app.processEvents()
        except KeyboardInterrupt:
            raise
        except Exception as error:  # noqa: BLE001
            self.errors.append(f"{type(error).__name__}: {error}\n{traceback.format_exc()[-3000:]}")
        result.seconds = round(time.perf_counter() - started, 2)
        for widget in QApplication.topLevelWidgets():
            if widget.isVisible() and id(widget) not in before:
                self._shot(widget, "window")
                widget.close()
        app.processEvents()
        frozen = getattr(self, "hung_at", None) == self.step_started  # The watchdog had to close its dialogs.
        self.step_started = None
        if frozen:
            result.fail(f"The interface froze for more than {HANG_S:.0f} s (a window waited for an answer nobody "
                        "gave); the Self-Test closed it and went on.", "\n".join(self.errors))
        elif self.errors:
            result.fail("It raised an error: " + self.errors[0].splitlines()[0], "\n".join(self.errors))
        elif result.seconds > FREEZE_S:
            # The step answered, only late: slow, not frozen. A frozen step is the watchdog's (HANG_S) and the only
            # one that fails and gets an issue report; a loaded PC must not turn a slow step into a bug report.
            result.status = "slow"
            result.detail = f"The step took {result.seconds:.1f} s (budget {FREEZE_S:.0f} s)."
        self.test.results.append(result)

    @staticmethod
    def _rescuer():
        """A helper living on the interface thread: its ``unblock`` signal, sent from the watchdog's thread, closes
        the open dialogs, menus and popups there, so a real modal exec() returns."""
        from PySide6.QtCore import QObject, Signal, Slot
        from PySide6.QtWidgets import QApplication, QDialog, QMenu

        class Rescuer(QObject):
            unblock = Signal()

            def __init__(self):
                super().__init__()
                self.unblock.connect(self.close_dialogs)  # Queued: it runs on the interface thread.

            @Slot()
            def close_dialogs(self):
                for widget in QApplication.topLevelWidgets():
                    if widget.isVisible() and isinstance(widget, QDialog):
                        widget.reject()
                    elif widget.isVisible() and isinstance(widget, QMenu):
                        widget.close()
                for widget in (QApplication.activeModalWidget(), QApplication.activePopupWidget()):
                    if widget is not None:
                        widget.close()
        return Rescuer()

    def _watch(self, stop: threading.Event, rescuer=None) -> None:
        """A step that blocks (a dialog nobody answers, a deadlock) would stop the whole run. After HANG_S: in the
        Self-Test's own process (EXIT_ON_HANG) the step is reported as frozen, the report is written and the process
        ends; elsewhere (a unit test) the open dialogs are closed through ``rescuer`` and the step fails as frozen,
        and only a step still blocked another HANG_S (at least RESCUE_GRACE_S) later (a deadlock) ends the process
        that way."""
        while not stop.wait(1.0):
            started = getattr(self, "step_started", None)
            if started is None or time.monotonic() - started <= HANG_S:
                continue
            if not EXIT_ON_HANG and rescuer is not None:
                if getattr(self, "hung_at", None) != started:
                    self.hung_at = started
                    try:
                        rescuer.unblock.emit()
                    except RuntimeError:  # The pass ended at this moment (the helper is deleted): nothing blocks.
                        pass
                    continue
                if time.monotonic() - started <= HANG_S + max(HANG_S, RESCUE_GRACE_S):
                    continue
            self.test.results.append(Result(self.current, "interface", self.current, "failed",
                                            seconds=round(time.monotonic() - started, 1),
                                            error=f"The interface froze for more than {HANG_S:.0f} s; the Self-Test "
                                                  "stopped here (the steps after it did not run)."))
            self.test.parts.append({"part": "interface", "seconds": 0, "note": f"stopped: froze at {self.current}"})
            try:
                self.test._report_issues()
                self.test.write_report()
                print(json.dumps({"report": str(self.test.folder / "REPORT.md"), "counts": self.test.counts()}),
                      flush=True)
            finally:
                os._exit(3)

    def run(self) -> None:
        app = _qt_application()
        restore = self._patch()
        previous_hook = sys.excepthook
        sys.excepthook = self._excepthook
        stop_watch = threading.Event()
        rescuer = self._rescuer()
        threading.Thread(target=self._watch, args=(stop_watch, rescuer), name="selftest-watchdog",
                         daemon=True).start()
        window = None
        try:
            window = self._window()
            app.processEvents()
            self._step("ui.window", "Main window", lambda: self._shot(window, "window"))
            manager = getattr(window, "workspaces", None)
            if manager is not None:
                from workspaces import WORKSPACES
                for name in WORKSPACES:
                    self._step(f"ui.workspace.{name}", f"{name} workspace",
                               lambda name=name: (manager.switch(name), app.processEvents(),
                                                  self._shot(window, "workspace"))[-1])
                for key, dock in manager.docks.items():
                    self._step(f"ui.panel.{key}", f"Panel {dock.windowTitle()}",
                               lambda dock=dock: (dock.show(), dock.raise_(), app.processEvents(),
                                                  self._shot(dock, "panel"))[-1])
                manager.switch(WORKSPACES[0])
            editor = getattr(window, "editor", None)
            sample = editor.project if editor is not None else None
            for menu_action in window.menuBar().actions():
                menu = menu_action.menu()
                title = menu_action.text().replace("&", "")
                if menu is None or (self.menus is not None and title not in self.menus):
                    continue
                self._step(f"ui.menu.{title}", f"Menu {title}", lambda menu=menu: self._open_menu(window, menu))
                for path, action in self._actions(menu, title):
                    lowered = path.lower()
                    if any(word in lowered for word in SKIP_ACTIONS) or not action.isEnabled():
                        continue
                    revision = editor.revision if editor is not None else 0
                    self._step(f"ui.action.{path}", path, lambda action=action: action.trigger())
                    self._settle(window)
                    if editor is not None and editor.revision != revision:
                        editor.reset(sample, saved=True)  # Each action starts from the sample project.
                        if hasattr(window, "_refresh"):
                            window._refresh()
        finally:
            if window is not None:  # Closed while dialogs are still answered automatically (it may ask a question).
                self.current, self.step_started = "ui.close", time.monotonic()
                self._close(window)
                if getattr(self, "hung_at", None) == self.step_started:
                    self.test.results.append(Result("ui.close", "interface", "Close the window", "failed",
                                                    error=f"Closing the window froze for more than {HANG_S:.0f} s; "
                                                          "the Self-Test closed its dialogs."))
                self.step_started = None
            stop_watch.set()
            rescuer.deleteLater()
            sys.excepthook = previous_hook
            restore()

    def _open_menu(self, window, menu) -> str:
        app = _qt_application()
        menu.popup(window.mapToGlobal(window.rect().topLeft()))
        app.processEvents()
        picture = self._shot(menu, "menu")
        menu.hide()
        return picture

    def _actions(self, menu, path: str):
        for action in menu.actions():
            if action.isSeparator():
                continue
            text = action.text().replace("&", "").strip()
            if action.menu() is not None:
                yield from self._actions(action.menu(), f"{path}/{text}")
            elif text:
                yield f"{path}/{text}", action


def export_zip(report_folder: Path, data_dir: Path | None = None) -> Path:
    """One file for Claude Code: the run's report, pictures and the issue reports it wrote."""
    report_folder = Path(report_folder)
    target = report_folder.parent / f"selftest-{report_folder.name}.zip"
    data = json.loads((report_folder / "report.json").read_text(encoding="utf-8"))
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as bundle:
        for path in report_folder.rglob("*"):
            if path.is_file():
                bundle.write(path, f"report/{path.relative_to(report_folder)}")
        for issue in data.get("issues", []):
            for suffix in (".md", ".json"):
                path = Path(issue).with_suffix(suffix)
                if path.exists():
                    bundle.write(path, f"issues/{path.name}")
    return target


class _FixedScore:
    """A mocked content classifier (the Self-Test never uses explicit material)."""

    def __init__(self, score: float):
        self.value = score

    def score(self, _picture) -> float:
        return self.value


def media_engine_probe(path):
    from media_engine import probe_media
    return probe_media(path)


def _exact(project) -> str:
    from project import plain_data
    return json.dumps(plain_data(project), default=repr, ensure_ascii=False)


def _number(value, form: str = ".4g") -> str:
    """A table cell: a MISSING benchmark row has no current value."""
    return format(value, form) if isinstance(value, (int, float)) else "-"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--full", action="store_true", help="also the golden projects and the performance budgets")
    parser.add_argument("--out", type=Path, help="report folder (default <data>/TEST_REPORTS)")
    parser.add_argument("--data-dir", type=Path, help="Cutroom's data folder (issue reports go to its ISSUES)")
    parser.add_argument("--progress-json", action="store_true", help="one JSON line per step on stdout (for the app)")
    parser.add_argument("--pause-file", type=Path, help="while this file exists the run waits (the app's playback)")
    parser.add_argument("--zip", action="store_true", help="also write the report as one zip for Claude Code")
    parser.add_argument("--only", nargs="*", help="check only these command ids")
    args = parser.parse_args(argv)
    global EXIT_ON_HANG
    EXIT_ON_HANG = True  # Its own process: a frozen step ends the run with its report.
    os.environ["QT_QPA_PLATFORM"] = "offscreen"  # Its own windows never appear on the owner's screen.
    sys.path.insert(0, str(REPO))
    from main import configure_application
    configure_application(_qt_application())  # The real theme: screenshots and sizes as the owner sees them.

    def progress(done, total, text):
        if args.progress_json:
            print(json.dumps({"done": done, "total": total, "text": text}), flush=True)

    def paused() -> bool:  # The app keeps the file while the timeline plays and deletes it when playback stops.
        return args.pause_file is not None and args.pause_file.exists()

    test = SelfTest(args.out, full=args.full, data_dir=args.data_dir, progress=progress, paused=paused,
                    only=set(args.only) if args.only else None)
    report = test.run()
    if args.zip:
        export_zip(report.parent, test.data_dir)
    counts = test.counts()
    print(json.dumps({"report": str(report), "counts": counts}), flush=True)
    return 1 if counts["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
