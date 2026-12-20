"""The story engine: renders a story page into video clips and a sound score, fully offline (decision 84).

A story page is one HTML file that draws every frame on a canvas from the time alone. Cutroom renders the Style
Library's pages exactly as they are built (resources/story/CONTRACT.md):
  window.seek(t)            draws the frame at t seconds (may return a promise)
  window.DURATION           the length in seconds
  window.SPANS              optional [[a, b], ...]: only these ranges are drawn (one clip each); else the whole page
  window.TRANSPARENT        optional: the frames keep their transparency (ProRes 4444 clips)
  window.scoreSound + window.SFX.render(scoreSound, seconds, 48000, {voiceover})   the sound score (or our own
                            window.renderScore(sampleRate) -> channel arrays)
  window.loadFootage(url) / window.loadARoll(url)   footage styles: the page's video shows the edited video's
                            exact frame at t (Cutroom puts it there before every seek)
Our own Node script (resources/story/render_story.mjs, with page_shim.js) runs the page in the local headless
browser through the HyperFrames install's puppeteer-core. Fonts and Three.js come from the local cache
(style_library.fetch_assets); every other internet request is refused and reported. A 720x1280 page renders sharp
at 1080x1920: its canvases get a 1.5x bigger pixel store, nothing is blown up afterwards.

  check_page(html, ...)                 plain problems (empty list = fine)
  stills(html, times, ...)              PNG stills; contact_sheet(pngs, labels) one JPG with the times
  render(html, ...)                     StoryRender(clips=[(start, end, path, has_alpha)], score, log)
Every run is one Node process (with its browser and FFmpeg) ended as a whole tree on cancel or the time cap.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import style_library

ROOT = Path(__file__).resolve().parent
SCRIPT = ROOT / "resources" / "story" / "render_story.mjs"
ENV_BROWSER = "CUTROOM_STORY_BROWSER"
SHORT_SIDE = 1080          # A page without a size given renders with its short side at 1080 (720x1280 -> 1080x1920)
SAMPLE_RATE = 48000
SLOW_FRAME_MS = 250.0      # check_page: an average frame slower than this is reported
MAX_WORKERS = 3
AUTO_WORKERS = 2
WORKER_MEMORY = 1_000_000_000   # Free memory one browser page needs (1080x1920 canvases + its decoder and encoder)
MIN_FRAMES_PER_WORKER = 45

NO_NODE = "Node.js was not found, so stories cannot be drawn. Install it from nodejs.org."
NO_BROWSER = ("No browser for stories was found. Install HyperFrames into the engines folder (docs/ENGINES.md); "
              "its headless Chrome is used.")
NO_PUPPETEER = ("The HyperFrames install (with puppeteer-core) was not found in the engines folder, so stories "
                "cannot be drawn (docs/ENGINES.md).")


class StoryError(RuntimeError):
    """A story that could not be checked or rendered; the message is plain English."""


class StoryCancelled(StoryError):
    pass


@dataclass
class StoryRender:
    clips: list = field(default_factory=list)   # [(start_s, end_s, Path, has_alpha)]
    score: Path | None = None                    # 48 kHz stereo WAV as long as the story, or None
    log: list = field(default_factory=list)
    info: dict = field(default_factory=dict)     # What the page offers (size, duration, spans, score kind)
    frame_ms: float | None = None


# ----------------------------------------------------------------------------------------------- the tools
def _engine_folders(environ=None) -> list[Path]:
    import engines
    return engines.default_folders(engines.WINDOW.get("data_dir") or style_library.data_dir(), environ)


def find_puppeteer(environ=None) -> Path | None:
    """puppeteer-core's entry file in the HyperFrames install of an engines folder."""
    for folder in _engine_folders(environ):
        entry = folder / "hyperframes" / "node_modules" / "puppeteer-core" / "lib" / "puppeteer" / "puppeteer-core.js"
        if entry.is_file():
            return entry
    return None


def missing(environ=None) -> str:
    """Why a story cannot be drawn on this PC ("" when it can): checked BEFORE Claude writes a page. The first
    proof run (1 Dec 2026) spent 15 minutes of Opus on a story page, then found no HyperFrames install to draw it."""
    if find_puppeteer(environ) is None:
        return NO_PUPPETEER
    if find_browser(environ) is None:
        return NO_BROWSER
    return ""


def find_browser(environ=None) -> str | None:
    """The headless Chrome: CUTROOM_STORY_BROWSER, HyperFrames' own (hyperframes/cache/chrome), then Playwright's
    chromium_headless_shell in %LOCALAPPDATA%\\ms-playwright."""
    environ = os.environ if environ is None else environ
    named = environ.get(ENV_BROWSER)
    if named and Path(named).is_file():
        return str(Path(named))
    candidates: list[Path] = []
    for folder in _engine_folders(environ):
        cache = folder / "hyperframes" / "cache" / "chrome"
        if cache.is_dir():
            shells = cache.glob("chrome-headless-shell/*/chrome-headless-shell-*/chrome-headless-shell.exe")
            candidates += sorted(shells, reverse=True)
            candidates += sorted(cache.glob("chrome/*/chrome-*/chrome.exe"), reverse=True)
    local = environ.get("LOCALAPPDATA")
    if local:
        candidates += sorted((Path(local) / "ms-playwright").glob(
            "chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe"), reverse=True)
    return next((str(item) for item in candidates if item.is_file()), None)


def _node(environ=None) -> str:
    import engines
    data = engines.WINDOW.get("data_dir") or style_library.data_dir()
    node = engines.find_node(engines.load_settings(data)["node"], environ)
    if not node:
        raise StoryError(NO_NODE)
    return node


def _ffmpeg() -> tuple[str, str]:
    from media_engine import discover_tools
    return discover_tools()


def media_seconds(path) -> float:
    """The length of a video file in seconds (0 when it cannot be read)."""
    import proc_guard
    _ffmpeg_path, ffprobe = _ffmpeg()
    result = proc_guard.run([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
                            capture_output=True, text=True, timeout=60,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        return float(json.loads(result.stdout or "{}").get("format", {}).get("duration") or 0)
    except (TypeError, ValueError):
        return 0.0


def worker_count(frames: int, wanted: int | None = None) -> int:
    """Browser pages that draw at once: 1, and a second only while free memory allows (measured 21 Nov 2026: about
    1 GB for each page with its FFmpeg decoder and encoder at 1080x1920). A third only when asked."""
    if wanted:
        return max(1, min(MAX_WORKERS, int(wanted)))
    try:
        from media_engine import available_memory_bytes
        free = available_memory_bytes()
    except ImportError:  # pragma: no cover
        free = None
    by_memory = 1 if free is None else 1 + max(0, int((free - WORKER_MEMORY) // WORKER_MEMORY))
    by_frames = max(1, frames // MIN_FRAMES_PER_WORKER)
    return max(1, min(AUTO_WORKERS, by_memory, by_frames))


# ----------------------------------------------------------------------------------------------- one run
def _page_file(html, work: Path) -> tuple[Path, Path | None]:
    """(the page file the job reads, the folder its relative files come from)."""
    if isinstance(html, Path):
        if not html.is_file():
            raise StoryError(f"The story page {html} does not exist.")
        return html, html.parent
    page = work / "story.html"
    page.write_text(str(html), encoding="utf-8")
    return page, None


def _job(action: str, page: Path, page_dir, work: Path, *, footage=None, width=None, height=None, fps=30,
         environ=None, **extra) -> dict:
    puppeteer = find_puppeteer(environ)
    if puppeteer is None:
        raise StoryError(NO_PUPPETEER)
    browser = find_browser(environ)
    if browser is None:
        raise StoryError(NO_BROWSER)
    ffmpeg, _ffprobe = _ffmpeg()
    assets = style_library.assets_dir()
    job = {"action": action, "page": str(page), "page_dir": str(page_dir) if page_dir else None,
           "puppeteer": str(puppeteer), "browser": browser, "ffmpeg": ffmpeg, "fps": str(fps),
           "width": int(width) if width else None, "height": int(height) if height else None,
           "short_side": SHORT_SIDE, "out_dir": str(work), "result": str(work / "result.json"),
           "assets_dir": str(assets) if assets is not None and assets.is_dir() else None,
           "font_css": style_library.font_css(assets) if assets is not None else {},
           "routes": style_library.asset_routes(assets) if assets is not None else {},
           "footage": None, "footage_duration": 0}
    if footage:
        footage = Path(footage)
        if not footage.is_file():
            raise StoryError(f"The footage {footage} does not exist.")
        job["footage"], job["footage_duration"] = str(footage), media_seconds(footage)
    job.update(extra)
    return job


def _run(job: dict, *, timeout_s: float, progress=None, cancel=None, environ=None) -> dict:
    import engines
    work = Path(job["out_dir"])
    work.mkdir(parents=True, exist_ok=True)
    job_file = work / f"job-{job['action']}.json"
    job_file.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
    result_file = Path(job["result"])
    result_file.unlink(missing_ok=True)
    env = dict(os.environ if environ is None else environ)
    env.update({"PUPPETEER_SKIP_DOWNLOAD": "1", "PUPPETEER_DISABLE_HEADLESS_WARNING": "1"})

    def report(fraction, line):
        if progress:
            progress(fraction, line)

    limit = timeout_s
    for attempt in (1, 2):
        try:
            code, lines = engines.run_process([_node(environ), str(SCRIPT), str(job_file)], cwd=work, env=env,
                                              timeout_s=limit, cancel_event=cancel, progress=report,
                                              kind="hyperframes")
            break
        except engines.Cancelled as error:
            raise StoryCancelled("The story render was cancelled.") from error
        except engines.TimedOut as error:
            if attempt == 2:
                raise StoryError(f"The story stopped: it took longer than {timeout_s:g} seconds, and {limit:g} "
                                 "seconds on a second try.") from error
            # A busy PC (proof run 7, 4 Dec 2026: the page check stopped at 180 s and the edit lost its story):
            # once more with more time, as engines.EngineRunner.render does.
            limit = timeout_s * engines.SLOW_RETRY_FACTOR
            result_file.unlink(missing_ok=True)
        except engines.EngineError as error:
            raise StoryError(f"The story stopped: {error}") from error
    try:
        result = json.loads(result_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        tail = " | ".join(line for line in lines[-6:] if line.strip())
        raise StoryError(f"The story renderer stopped (exit code {code}): {tail or 'no message'}") from error
    result["lines"] = lines
    return result


def _failure(result: dict) -> str:
    text = result.get("failure") or "the page could not be drawn"
    errors = result.get("errors") or []
    if errors:
        text += " The page says: " + " | ".join(errors[:3])
    return text


def _work(out_dir, prefix: str) -> Path:
    if out_dir is not None:
        folder = Path(out_dir)
        folder.mkdir(parents=True, exist_ok=True)
        return folder
    return Path(tempfile.mkdtemp(prefix=prefix))


# ----------------------------------------------------------------------------------------------- the checks
def _span_problems(spans, duration: float) -> list[str]:
    if spans is None:
        return []
    problems = []
    if not isinstance(spans, list) or not all(isinstance(s, list) and len(s) == 2 for s in spans):
        return ["window.SPANS must be a list of [start, end] pairs in seconds."]
    ordered = sorted((float(a), float(b)) for a, b in spans)
    for a, b in ordered:
        if b <= a:
            problems.append(f"The span {a:g}-{b:g} s ends before it starts.")
        if a < 0 or b > duration + 1e-6:
            problems.append(f"The span {a:g}-{b:g} s is outside the story's length ({duration:g} s).")
    for (a1, b1), (a2, b2) in zip(ordered, ordered[1:]):
        if a2 < b1 - 1e-6:
            problems.append(f"The spans {a1:g}-{b1:g} s and {a2:g}-{b2:g} s overlap.")
    return problems


MISSING_FONT = "The {family} font is not in Cutroom's local cache (get the story fonts once)."
_MISSING_FONT = re.compile(r"^The (.+) font is not in Cutroom's local cache \(get the story fonts once\)\.$")


def missing_font(problem: str) -> str:
    """The font family a check_page problem says is not in the local cache ("" for any other problem): Cutroom's
    own job to fetch, never a fix for Claude."""
    found = _MISSING_FONT.match(str(problem or ""))
    return found.group(1) if found else ""


def check_page(html, *, footage=None, width=None, height=None, timeout_s: float = 180.0, out_dir=None,
               environ=None) -> list[str]:
    """Plain problems of a story page (an empty list when it is fine): it does not load or has errors, it lacks
    window.seek / window.DURATION, its spans are wrong, it asks the internet for something, a font is not in the
    local cache, a frame is slow, or the frames show nothing."""
    work = _work(out_dir, "cutroom-story-check-")
    try:
        page, page_dir = _page_file(html, work)
        result = _run(_job("check", page, page_dir, work, footage=footage, width=width, height=height,
                           environ=environ), timeout_s=timeout_s, environ=environ)
    finally:
        if out_dir is None:
            shutil.rmtree(work, ignore_errors=True)
    problems: list[str] = []
    if not result.get("ok"):
        problems.append(result.get("failure") or "The page could not be drawn.")
    problems += [f"The page has an error: {text}" for text in (result.get("errors") or [])[:5]]
    problems += [f"The page asks the internet for {url} (refused: a story must work offline)."
                 for url in (result.get("network") or [])[:5]]
    problems += [MISSING_FONT.format(family=note.split(': ', 1)[-1])
                 for note in result.get("notes") or [] if note.startswith("font not in the local cache")]
    info = result.get("info") or {}
    if result.get("ok"):
        duration = float(info.get("duration") or 0)
        if duration <= 0:
            problems.append("window.DURATION must be a length in seconds above 0.")
        problems += _span_problems(info.get("spans"), duration)
        frame_ms = result.get("frame_ms")
        if frame_ms and frame_ms > SLOW_FRAME_MS:
            problems.append(f"A frame takes {frame_ms:.0f} ms to draw on average (more than {SLOW_FRAME_MS:.0f} ms).")
        looks = result.get("variety") or []
        empty = [row["t"] for row in looks if row.get("alpha", 0) == 0 or row.get("range", 0) < 2]
        if looks and len(empty) == len(looks):
            problems.append("The page draws nothing: every checked frame is empty or one flat colour.")
        elif empty:
            problems.append("These frames are empty or one flat colour: "
                            + ", ".join(f"{t:.2f} s" for t in empty[:6]) + ".")
    return problems


# ----------------------------------------------------------------------------------------------- stills
def stills(html, times, *, footage=None, width=None, height=None, out_dir=None, timeout_s: float | None = None,
           environ=None) -> list[Path]:
    """PNG stills of the page at ``times`` (seconds), at full output size, with the footage frame of each time."""
    times = [float(t) for t in times]
    if not times:
        return []
    work = _work(out_dir, "cutroom-story-stills-")
    page, page_dir = _page_file(html, work)
    result = _run(_job("stills", page, page_dir, work, footage=footage, width=width, height=height,
                       environ=environ, times=times),
                  timeout_s=timeout_s or 120.0 + 10.0 * len(times), environ=environ)
    if not result.get("ok"):
        raise StoryError(_failure(result))
    return [Path(item) for item in result.get("stills") or []]


def _clock(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    return f"{int(seconds // 60)}:{seconds % 60:05.2f}"


def contact_sheet(pngs, labels=None, target=None, *, columns: int = 4, tile_width: int = 270) -> Path:
    """One JPG of the stills in a grid (left to right, top to bottom), each with its label under it (a time in
    seconds becomes "0:01.50"). Made with FFmpeg, so it needs no window."""
    import proc_guard
    pngs = [Path(item) for item in pngs]
    if not pngs:
        raise StoryError("A contact sheet needs at least one still.")
    labels = list(labels) if labels is not None else [str(number + 1) for number in range(len(pngs))]
    labels = [(_clock(item) if isinstance(item, (int, float)) else str(item)) for item in labels]
    labels += [""] * (len(pngs) - len(labels))
    target = Path(target) if target is not None else pngs[0].parent / "contact-sheet.jpg"
    target.parent.mkdir(parents=True, exist_ok=True)
    columns = max(1, min(int(columns), len(pngs)))
    font_dir = ROOT / "resources" / "fonts" / "Anton"
    parts, names = [], []
    for number, label in enumerate(labels[:len(pngs)]):
        text = (f"{number + 1}  {label}".replace("\\", "/").replace(":", "\\:").replace("'", "")
                .replace("%", "\\%"))
        parts.append(f"[{number}:v]scale={tile_width}:-2,pad=iw:ih+34:0:0:black,"
                     f"drawtext=fontfile=Anton-Regular.ttf:text='{text}':fontcolor=white:fontsize=22:"
                     f"x=(w-tw)/2:y=h-29[t{number}]")
        names.append(f"[t{number}]")
    # Every tile has the first one's size (stills of one page); the empty end of the last row stays black.
    layout = "|".join(f"{'+'.join(['w0'] * (i % columns)) or '0'}_{'+'.join(['h0'] * (i // columns)) or '0'}"
                      for i in range(len(pngs)))
    if len(names) == 1:
        graph = ";".join(parts) + f";{names[0]}copy[sheet]"
    else:
        graph = ";".join(parts) + f";{''.join(names)}xstack=inputs={len(names)}:layout={layout}:fill=black[sheet]"
    ffmpeg, _ffprobe = _ffmpeg()
    command = [ffmpeg, "-v", "error", "-y"]
    for png in pngs:
        command += ["-i", str(png.resolve())]
    command += ["-filter_complex", graph, "-map", "[sheet]", "-frames:v", "1", "-q:v", "3", str(target.resolve())]
    result = proc_guard.run(command, cwd=str(font_dir), capture_output=True, text=True, timeout=120,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode != 0 or not target.is_file():
        raise StoryError(f"The contact sheet could not be made: {(result.stderr or '').strip()[-400:]}")
    return target


# ----------------------------------------------------------------------------------------------- the render
def render(html, *, footage=None, duration: float | None = None, width=None, height=None, fps=30, out_dir,
           progress=None, cancel=None, spans=None, score: bool = True, voiceover: bool = True,
           workers: int | None = None, crf: int = 16, timeout_s: float | None = None,
           environ=None) -> StoryRender:
    """Draw the page's spans (``spans``, else window.SPANS, else the whole page) at full output size into one clip
    each in ``out_dir`` (H.264, or ProRes 4444 with alpha when the page sets window.TRANSPARENT), the footage's
    exact frame fed to the page before every seek; and its sound score to score.wav (48 kHz, as long as
    ``duration`` or the page). ``voiceover`` asks the library's score for its quieter mix under his own voice.
    ``progress(fraction, line)``; ``cancel`` a threading.Event. Raises StoryError / StoryCancelled."""
    work = Path(out_dir)
    work.mkdir(parents=True, exist_ok=True)
    page, page_dir = _page_file(html, work)
    expected = float(duration) if duration else None
    frames_guess = int((expected or 60.0) * float(eval_fps(fps)))
    job = _job("render", page, page_dir, work, footage=footage, width=width, height=height, fps=fps,
               environ=environ, duration=expected, spans=[list(map(float, pair)) for pair in spans] if spans else None,
               score=bool(score), voiceover=bool(voiceover), workers=worker_count(frames_guess, workers), crf=int(crf),
               preset="veryfast")
    cap = timeout_s or 180.0 + 1.0 * frames_guess
    result = _run(job, timeout_s=cap, progress=progress, cancel=cancel, environ=environ)
    log = [f"Page errors: {' | '.join(result['errors'][:5])}"] if result.get("errors") else []
    log += [f"Refused internet request: {url}" for url in result.get("network") or []]
    log += list(result.get("notes") or [])
    if not result.get("ok"):
        raise StoryError(_failure(result))
    clips = [(float(c["start"]), float(c["end"]), Path(c["path"]), bool(c["alpha"])) for c in result.get("clips", [])]
    made = result.get("score") or None
    seconds = result.get("seconds") or {}
    log.append(f"{len(clips)} clip(s), {sum(round((b - a) * eval_fps(fps)) for a, b, *_ in clips)} frames, "
               f"{result.get('frame_ms') or 0:.0f} ms a frame, done in {seconds.get('score_made', 0):.0f} s.")
    return StoryRender(clips=clips, score=Path(made["path"]) if made else None, log=log,
                       info=result.get("info") or {}, frame_ms=result.get("frame_ms"))


def eval_fps(fps) -> float:
    """30, 29.97, "30000/1001" -> frames a second."""
    text = str(fps)
    if "/" in text:
        top, bottom = text.split("/", 1)
        return float(top) / float(bottom)
    return float(text)
