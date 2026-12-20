"""story_render: the story engine (decision 84). Tiny fixture pages written by the test - never the owner's
library files. The check's reading of a result is tested with a stand-in run; the real renders (Node, the headless
browser of the HyperFrames install, FFmpeg) are skipped when those are absent and kept short (1.5 s pages)."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import threading
import unittest
from unittest import mock
import wave

import engines
import proc_guard
import story_render
import style_library

# A 720x1280 page in the library's shape: seek / DURATION / SPANS, its video made by loadFootage through
# document.createElement('video'), and the library's score (SFX.render with scoreSound).
FOOTAGE_PAGE = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<canvas id="stage" width="720" height="1280"></canvas>
<script>
const stage = document.getElementById('stage'), ctx = stage.getContext('2d');
let video = null;
window.loadFootage = (url) => { const v = document.createElement('video'); v.src = url; v.muted = true;
  v.addEventListener('loadeddata', () => { video = v; }); v.load(); };
window.DURATION = 1.5;
window.SPANS = [[0, 0.5], [1.0, 1.5]];
window.seek = (t) => {
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.fillStyle = '#202020'; ctx.fillRect(0, 0, 720, 1280);
  if (video && video.readyState >= 2) ctx.drawImage(video, 0, 0, 720, 640);
  ctx.fillStyle = '#00ff00'; ctx.fillRect(100 + t * 100, 900, 200, 200);
};
window.scoreSound = (kit) => {};
window.SFX = { render: async (score, seconds, rate, options) => {
  window.__voiceover = options.voiceover;
  const frames = Math.ceil(seconds * rate), inter = new Float32Array(frames * 2);
  for (let i = 0; i < frames; i++) { const v = 0.25 * Math.sin(2 * Math.PI * 440 * i / rate);
    inter[2 * i] = v; inter[2 * i + 1] = options.voiceover ? v / 2 : v; }
  return { inter, peak: 0.25, sr: rate, frames };
} };
window.__ready = true;
</script></body></html>"""

# Transparent overlay beats, our own renderScore, a promise from seek.
TRANSPARENT_PAGE = """<!doctype html><html><body><canvas id="stage" width="720" height="1280"></canvas><script>
const ctx = document.getElementById('stage').getContext('2d');
window.DURATION = 1.0; window.TRANSPARENT = true; window.SPANS = [[0.5, 1.0]];
window.seek = (t) => new Promise((done) => { ctx.clearRect(0, 0, 720, 1280);
  ctx.fillStyle = 'rgba(255, 0, 0, 1)'; ctx.fillRect(200, 200, 320, 320); done(); });
window.renderScore = async (rate) => [new Float32Array(Math.ceil(rate * 1.0)).fill(0.1)];
</script></body></html>"""

NO_SEEK_PAGE = """<html><body><canvas id="stage" width="320" height="180"></canvas>
<script>window.DURATION = 2;</script></body></html>"""
ERROR_PAGE = """<html><body><canvas id="stage" width="320" height="180"></canvas><script>
window.DURATION = 2; window.seek = (t) => {}; window.SPANS = [[0, 1], [0.5, 3]];
fetch('https://example.com/data.json').catch(() => {});
throw new Error('broken on purpose');
</script></body></html>"""


def _engines_folder() -> str | None:
    for name in (os.environ.get("CUTROOM_ENGINES", ""), str(Path.home() / "CutroomEngines"),
                 r"D:\projects\CutroomEngines"):
        for item in name.split(os.pathsep):
            if item and (Path(item) / "hyperframes" / "node_modules" / "puppeteer-core").is_dir():
                return item
    return None


ENGINES = _engines_folder()
REAL_ENVIRON = dict(os.environ, CUTROOM_ENGINES=ENGINES or "")


def _real_tools() -> str:
    """'' when a real render can run, else why not."""
    if ENGINES is None:
        return "no HyperFrames install with puppeteer-core"
    if engines.find_node("", REAL_ENVIRON) is None:
        return "no Node.js"
    if story_render.find_browser(REAL_ENVIRON) is None:
        return "no headless Chrome"
    try:
        story_render._ffmpeg()
    except Exception as error:  # noqa: BLE001
        return f"no FFmpeg ({error})"
    return ""


class Isolated(unittest.TestCase):
    """Never the owner's data folder: a temp data folder, no window settings."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="cutroom-story-"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        for patcher in (mock.patch.dict(style_library._DATA, {"dir": self.folder / "data"}),
                        mock.patch.dict(engines.WINDOW, {"data_dir": None, "folder": None})):
            patcher.start()
            self.addCleanup(patcher.stop)


class CheckReadingTest(Isolated):
    """check_page turns the renderer's result into plain problems (a stand-in run, no browser)."""

    def problems(self, result: dict) -> list[str]:
        base = {"ok": True, "errors": [], "network": [], "notes": [], "frame_ms": 12.0,
                "info": {"seek": True, "duration": 3.0, "spans": None},
                "variety": [{"t": 1.0, "range": 80, "alpha": 255}]}
        base.update(result)
        with mock.patch.object(story_render, "_job", return_value={}), \
                mock.patch.object(story_render, "_run", return_value=base):
            return story_render.check_page("<html></html>", out_dir=self.folder / "work")

    def test_a_good_page_has_no_problems(self):
        self.assertEqual(self.problems({}), [])

    def test_each_problem_is_named(self):
        self.assertEqual(self.problems({"ok": False, "failure": "The page does not set window.seek(t)."}),
                         ["The page does not set window.seek(t)."])
        self.assertEqual(self.problems({"errors": ["ReferenceError: x is not defined"]}),
                         ["The page has an error: ReferenceError: x is not defined"])
        self.assertEqual(self.problems({"network": ["https://example.com/a.png"]}),
                         ["The page asks the internet for https://example.com/a.png (refused: a story must work "
                          "offline)."])
        self.assertEqual(self.problems({"notes": ["font not in the local cache: Anton"]}),
                         ["The Anton font is not in Cutroom's local cache (get the story fonts once)."])
        self.assertEqual(self.problems({"info": {"duration": 0, "spans": None}}),
                         ["window.DURATION must be a length in seconds above 0."])
        self.assertEqual(self.problems({"frame_ms": 400.0}),
                         ["A frame takes 400 ms to draw on average (more than 250 ms)."])
        self.assertEqual(self.problems({"variety": [{"t": 1.0, "range": 0, "alpha": 255},
                                                    {"t": 2.0, "range": 0, "alpha": 0}]}),
                         ["The page draws nothing: every checked frame is empty or one flat colour."])
        self.assertEqual(self.problems({"variety": [{"t": 1.0, "range": 90, "alpha": 255},
                                                    {"t": 2.25, "range": 1, "alpha": 255}]}),
                         ["These frames are empty or one flat colour: 2.25 s."])

    def test_spans_outside_the_length_or_overlapping(self):
        self.assertEqual(self.problems({"info": {"duration": 3.0, "spans": [[0, 1], [2, 4]]}}),
                         ["The span 2-4 s is outside the story's length (3 s)."])
        self.assertEqual(self.problems({"info": {"duration": 3.0, "spans": [[1, 2], [0, 1.5]]}}),
                         ["The spans 0-1.5 s and 1-2 s overlap."])
        self.assertEqual(self.problems({"info": {"duration": 3.0, "spans": [[2, 1]]}}),
                         ["The span 2-1 s ends before it starts."])
        self.assertEqual(self.problems({"info": {"duration": 3.0, "spans": [[1, 2, 3]]}}),
                         ["window.SPANS must be a list of [start, end] pairs in seconds."])


class ToolsTest(Isolated):
    def test_plain_errors_when_a_tool_is_missing(self):
        with mock.patch.object(story_render, "find_puppeteer", return_value=None):
            with self.assertRaisesRegex(story_render.StoryError, "HyperFrames install"):
                story_render.stills("<html></html>", [0.5], out_dir=self.folder / "a")
        with mock.patch.object(story_render, "find_puppeteer", return_value=self.folder / "p.js"), \
                mock.patch.object(story_render, "find_browser", return_value=None):
            with self.assertRaisesRegex(story_render.StoryError, "No browser for stories"):
                story_render.check_page("<html></html>", out_dir=self.folder / "b")
        with mock.patch.object(story_render, "find_puppeteer", return_value=self.folder / "p.js"), \
                mock.patch.object(story_render, "find_browser", return_value="chrome.exe"), \
                mock.patch.object(engines, "find_node", return_value=None):
            with self.assertRaisesRegex(story_render.StoryError, "Node.js was not found"):
                story_render.check_page("<html></html>", out_dir=self.folder / "c")

    def test_a_timeout_or_a_cancel_is_a_plain_error(self):
        job = {"action": "render", "out_dir": str(self.folder / "w"), "result": str(self.folder / "w" / "r.json")}
        with mock.patch.object(story_render, "_node", return_value="node"), \
                mock.patch.object(engines, "run_process",
                                  side_effect=engines.EngineError("The render took longer than 9 seconds")):
            with self.assertRaisesRegex(story_render.StoryError, "The story stopped: The render took longer"):
                story_render._run(job, timeout_s=9)
        with mock.patch.object(story_render, "_node", return_value="node"), \
                mock.patch.object(engines, "run_process", side_effect=engines.Cancelled("cancelled")):
            with self.assertRaises(story_render.StoryCancelled):
                story_render._run(job, timeout_s=9)

    def test_a_story_slowed_by_a_busy_pc_gets_a_second_try_with_more_time(self):
        # Proof run 7 (4 Dec 2026): the page check stopped at its 180 s cap on a busy PC and the edit lost its story.
        job = {"action": "check", "out_dir": str(self.folder / "slow"), "result": str(self.folder / "slow" / "r.json")}
        limits = []

        def slow_once(*_args, timeout_s, **_options):
            limits.append(timeout_s)
            if len(limits) == 1:
                raise engines.TimedOut("The render took longer than 9 seconds and was stopped.")
            Path(job["result"]).write_text('{"ok": true}', encoding="utf-8")
            return 0, []
        with mock.patch.object(story_render, "_node", return_value="node"), \
                mock.patch.object(engines, "run_process", side_effect=slow_once):
            self.assertTrue(story_render._run(job, timeout_s=9)["ok"])
        self.assertEqual(limits, [9, 9 * engines.SLOW_RETRY_FACTOR])
        with mock.patch.object(story_render, "_node", return_value="node"), \
                mock.patch.object(engines, "run_process", side_effect=engines.TimedOut("took longer")):
            with self.assertRaisesRegex(story_render.StoryError, "longer than 9 seconds, and 18 seconds on a second"):
                story_render._run(job, timeout_s=9)

    def test_the_browser_named_in_the_environment_comes_first(self):
        browser = self.folder / "chrome-headless-shell.exe"
        browser.write_bytes(b"")
        environ = {"CUTROOM_STORY_BROWSER": str(browser), "CUTROOM_ENGINES": "", "USERPROFILE": str(self.folder)}
        self.assertEqual(story_render.find_browser(environ), str(browser))
        cache = (self.folder / "CutroomEngines" / "hyperframes" / "cache" / "chrome" / "chrome-headless-shell"
                 / "win64-1.0" / "chrome-headless-shell-win64")
        cache.mkdir(parents=True)
        (cache / "chrome-headless-shell.exe").write_bytes(b"")
        environ.pop("CUTROOM_STORY_BROWSER")
        self.assertEqual(story_render.find_browser(environ), str(cache / "chrome-headless-shell.exe"))

    def test_workers_follow_free_memory(self):
        import media_engine
        gb = 1_000_000_000
        with mock.patch.object(media_engine, "available_memory_bytes", return_value=int(1.5 * gb)):
            self.assertEqual(story_render.worker_count(600), 1)
        with mock.patch.object(media_engine, "available_memory_bytes", return_value=int(2.4 * gb)):
            self.assertEqual(story_render.worker_count(600), 2)
            self.assertEqual(story_render.worker_count(30), 1)  # Too few frames to share.
        with mock.patch.object(media_engine, "available_memory_bytes", return_value=None):
            self.assertEqual(story_render.worker_count(600), 1)
        self.assertEqual(story_render.worker_count(600, wanted=9), 3)

    def test_frame_rates(self):
        self.assertEqual(story_render.eval_fps(30), 30.0)
        self.assertAlmostEqual(story_render.eval_fps("30000/1001"), 29.97, places=2)


def _probe(path) -> dict:
    _ffmpeg, ffprobe = story_render._ffmpeg()
    result = proc_guard.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
                             "stream=codec_name,pix_fmt,width,height,nb_read_frames", "-of",
                             "default=nw=1", str(path)], capture_output=True, text=True, timeout=60,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)


def _pixel(path, x: int, y: int, at: float = 0.0, pixel_format: str = "rgb24") -> tuple:
    ffmpeg, _ffprobe = story_render._ffmpeg()
    result = proc_guard.run([ffmpeg, "-v", "error", "-ss", f"{at:.3f}", "-i", str(path), "-frames:v", "1", "-vf",
                             f"crop=1:1:{x}:{y},format={pixel_format}", "-f", "rawvideo", "-"], capture_output=True,
                            timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return tuple(result.stdout[:4 if pixel_format == "rgba" else 3])


@unittest.skipIf(_real_tools(), f"A real story render needs Node, the headless browser and FFmpeg: {_real_tools()}")
class RealRenderTest(Isolated):
    @classmethod
    def setUpClass(cls):
        cls.shared = Path(tempfile.mkdtemp(prefix="cutroom-story-media-"))
        ffmpeg, _ffprobe = story_render._ffmpeg()
        cls.red = cls.shared / "red.mp4"  # The "edited video": pure red, so its pixels prove it was drawn.
        proc_guard.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=360x640:r=30:d=2",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(cls.red)], check=True, timeout=120,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.shared, True)

    def test_two_spans_render_sharp_over_the_footage_with_the_score(self):
        out = self.folder / "render"
        steps = []
        made = story_render.render(FOOTAGE_PAGE, footage=self.red, out_dir=out, fps=30, workers=1,
                                   progress=lambda fraction, line: steps.append(fraction), environ=REAL_ENVIRON)
        self.assertEqual([(a, b, alpha) for a, b, _path, alpha in made.clips], [(0.0, 0.5, False), (1.0, 1.5, False)])
        self.assertEqual((made.info["width"], made.info["height"]), (720, 1280))         # what the page sees
        # Its canvas really holds 1080x1920 pixels (drawn sharp), not 720x1280 blown up afterwards.
        self.assertEqual((made.info["realWidth"], made.info["realHeight"]), (1080, 1920))
        for _a, _b, path, _alpha in made.clips:
            facts = _probe(path)
            self.assertEqual((facts["codec_name"], facts["width"], facts["height"], facts["nb_read_frames"]),
                             ("h264", "1080", "1920", "15"))
        first = made.clips[0][2]
        red = _pixel(first, 540, 480)
        self.assertGreater(red[0], 200, red)          # The footage frame really drawn by the page
        self.assertLess(max(red[1], red[2]), 60, red)
        grey = _pixel(first, 540, 1100)
        self.assertTrue(all(20 <= value <= 50 for value in grey), grey)
        green = _pixel(first, 300, 1500)               # (100..300 page px, 900..1100) at t=0, scaled 1.5x
        self.assertGreater(green[1], 200, green)
        self.assertLess(green[0], 60, green)
        # The score: as long as the page, 48 kHz stereo, the quieter voiceover mix asked for.
        with wave.open(str(made.score)) as sound:
            self.assertEqual((sound.getframerate(), sound.getnchannels(), sound.getsampwidth()), (48000, 2, 2))
            self.assertEqual(sound.getnframes(), 72000)
            frames = sound.readframes(400)
        samples = struct.unpack("<800h", frames)
        self.assertGreater(max(samples[0::2]), 7000)
        self.assertAlmostEqual(max(samples[1::2]), max(samples[0::2]) / 2, delta=60)
        self.assertTrue(steps and max(steps) > 0.5)

    def test_a_transparent_page_keeps_its_alpha(self):
        made = story_render.render(TRANSPARENT_PAGE, out_dir=self.folder / "alpha", width=540, height=960,
                                   workers=1, environ=REAL_ENVIRON)
        self.assertEqual(len(made.clips), 1)
        start, end, path, alpha = made.clips[0]
        self.assertEqual((start, end, alpha, path.suffix), (0.5, 1.0, True, ".mov"))
        facts = _probe(path)
        self.assertEqual((facts["codec_name"], facts["pix_fmt"][:4], facts["width"], facts["height"]),
                         ("prores", "yuva", "540", "960"))
        self.assertEqual(_pixel(path, 20, 20, pixel_format="rgba")[3], 0)      # Outside the box: see-through
        inside = _pixel(path, 270, 270, pixel_format="rgba")                    # The box (200..520 page px) * 0.75
        self.assertEqual(inside[3], 255)
        self.assertGreater(inside[0], 200)
        with wave.open(str(made.score)) as sound:
            self.assertEqual(sound.getnframes(), 48000)

    def test_stills_and_the_contact_sheet(self):
        pngs = story_render.stills(FOOTAGE_PAGE, [0.25, 1.25], footage=self.red, out_dir=self.folder / "stills",
                                   environ=REAL_ENVIRON)
        self.assertEqual(len(pngs), 2)
        facts = _probe(pngs[0])
        self.assertEqual((facts["width"], facts["height"]), ("1080", "1920"))
        self.assertGreater(_pixel(pngs[1], 540, 480)[0], 200)
        sheet = story_render.contact_sheet(pngs, [0.25, 1.25], self.folder / "sheet.jpg")
        facts = _probe(sheet)
        self.assertEqual((facts["width"], facts["height"]), ("540", "514"))  # Two 270x480 tiles and their labels

    def test_check_page_finds_real_problems(self):
        self.assertEqual(story_render.check_page(FOOTAGE_PAGE, footage=self.red, environ=REAL_ENVIRON), [])
        self.assertEqual(story_render.check_page(NO_SEEK_PAGE, environ=REAL_ENVIRON),
                         ["The page does not set window.seek(t)."])
        problems = story_render.check_page(ERROR_PAGE, environ=REAL_ENVIRON)
        self.assertIn("The page has an error: broken on purpose", problems)
        self.assertIn("The page asks the internet for https://example.com/data.json (refused: a story must work "
                      "offline).", problems)
        self.assertIn("The span 0.5-3 s is outside the story's length (2 s).", problems)
        self.assertIn("The spans 0-1 s and 0.5-3 s overlap.", problems)
        self.assertIn("The page draws nothing: every checked frame is empty or one flat colour.", problems)

    def test_a_cancel_ends_the_render(self):
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(story_render.StoryCancelled):
            story_render.render(FOOTAGE_PAGE, footage=self.red, out_dir=self.folder / "cancel", cancel=cancel,
                                environ=REAL_ENVIRON)


if __name__ == "__main__":
    unittest.main()
