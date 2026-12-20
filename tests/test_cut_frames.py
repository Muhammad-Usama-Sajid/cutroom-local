"""No black frame at a cut (the owner, 18 Nov 2026: "the speaker's picture drops to black for 1 frame at 4.53 s and
2 frames at 19.70 s ... a renderer bug, so it also affects my manual edits").

A clip whose In point falls between two source frames lost its first picture: the accurate seek drops the source
frame showing at the In point, the next one arrives up to a frame late, and the frame-rate step had nothing for the
clip's first output frame. Checked at many In points with 24, 25, 30 and 60 fps footage and variable-frame-rate
phone-like footage (a 1/600 time base with jittered timestamps), in sequences at 30 fps and at the footage's own
rate, on the paused frame and in an export."""

import math
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtWidgets import QApplication

import export_audit
import media_engine as engine
from project import Editor, Project

FRACTIONS = (0.1, 0.35, 0.5, 0.65, 0.85, 0.97)   # Where between two source frames the In point falls.


def make_source(path: Path, rate: int, vfr: bool = False) -> Path:
    """Footage with sound, as cameras and phones record it; ``vfr``: an iPhone-like .mov (a 1/600 video time base,
    jittered timestamps) - the owner's IMG_7188 is one."""
    ffmpeg, _probe = engine.discover_tools()
    inputs = ["-f", "lavfi", "-i", f"testsrc2=s=160x90:r={rate}:d=4",
              "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4"]
    timing = (["-vf", f"setpts=N/{rate}/TB+0.004*mod(N\\,3)/TB", "-fps_mode", "passthrough"] if vfr else [])
    subprocess.run([ffmpeg, "-v", "error", "-y", *inputs, "-map", "0:v", "-map", "1:a", *timing,
                    "-video_track_timescale", "600", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", str(path)], check=True, capture_output=True, timeout=120)
    return path


def brightness(path: Path) -> float:
    from PySide6.QtGui import QImage
    image = QImage(str(path))
    values = [image.pixelColor(x, y).value() for y in range(0, image.height(), 5) for x in range(0, image.width(), 5)]
    return sum(values) / len(values)


class CutFrameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.temporary = tempfile.TemporaryDirectory(prefix="cutroom-cut-frames-")
        cls.root = Path(cls.temporary.name)
        cls.sources = {name: make_source(cls.root / f"{name}.mov", rate, vfr)
                       for name, rate, vfr in (("24", 24, False), ("25", 25, False), ("30", 30, False),
                                               ("60", 60, False), ("phone", 30, True))}

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def cut(self, name: str, sequence_fps: int, in_ms: int, cut_ms: int) -> Editor:
        editor = Editor(Project.new("Cut"))
        editor.set_sequence_settings(width=160, height=90, fps=sequence_fps)
        source = editor.add_source(engine.probe_media(self.sources[name]))
        editor.add_clip(source, "v1", 0, 0, cut_ms)
        editor.add_clip(source, "v1", cut_ms, in_ms, 1200)
        return editor

    def three(self, name: str, sequence_fps: int, in_ms: int) -> Editor:
        """A middle clip whose start AND end fall between frames (IMG_7188: 17.515-19.705 s; its last frame went
        black at 19.70 s)."""
        editor = Editor(Project.new("Three"))
        editor.set_sequence_settings(width=160, height=90, fps=sequence_fps)
        source = editor.add_source(engine.probe_media(self.sources[name]))
        editor.add_clip(source, "v1", 0, 0, 515)
        editor.add_clip(source, "v1", 515, in_ms, 2190)
        editor.add_clip(source, "v1", 2705, 2315, 900)
        return editor

    def test_the_first_frame_after_a_cut_is_never_black(self):
        failures = []
        for name in self.sources:
            rate = 30 if name == "phone" else int(name)
            for sequence_fps in sorted({30, rate}):
                period = 1000 / rate
                for fraction in FRACTIONS:
                    in_ms = round((40 + fraction) * period)
                    for cut_ms in (1000, 1013):  # On the sequence's frame grid, and between two of its frames.
                        editor = self.cut(name, sequence_fps, in_ms, cut_ms)
                        frame = 1000 / sequence_fps
                        first = math.ceil(cut_ms / frame - 1e-9) * frame  # The clip's first frame on the timeline.
                        out = self.root / "frame.png"
                        engine.render_frame(editor.project, int(round(first)) + 1, out, height=90, overwrite=True)
                        if brightness(out) < 15:
                            failures.append((name, sequence_fps, in_ms, cut_ms))
        self.assertEqual(failures, [], "black first frames (footage, sequence fps, In ms, cut ms)")

    def test_no_export_has_a_black_frame_at_a_cut(self):
        # The export path is the one that flashed in the owner's files (IMG_7188: In points 4.905 s and 22.315 s).
        failures = []
        for name in self.sources:
            rate = 30 if name == "phone" else int(name)
            for sequence_fps in sorted({30, rate}):
                for fraction in (0.1, 0.5, 0.9):
                    in_ms = round((40 + fraction) * 1000 / rate)
                    for shape, editor in (("cut", self.cut(name, sequence_fps, in_ms, 1013)),
                                          ("middle", self.three(name, sequence_fps, in_ms))):
                        out = self.root / f"{shape}-{name}-{sequence_fps}-{in_ms}.mp4"
                        engine.render_project(editor.project, out, fast=True)
                        flashes = export_audit.black_frames(out)
                        if flashes:
                            failures.append((shape, name, sequence_fps, in_ms, flashes))
        self.assertEqual(failures, [], "black flashes in exports (footage, sequence fps, In ms, times)")

    def test_an_export_with_cuts_at_odd_in_points_has_no_black_frame_and_the_check_finds_one(self):
        editor = self.cut("phone", 30, round(40.85 * 1000 / 30), 1013)
        out = self.root / "cut.mp4"
        engine.render_project(editor.project, out, fast=True)
        self.assertEqual(export_audit.black_frames(out), [], "no black frame in the export")
        # The scan itself: a file with one black frame in the middle of a picture is caught, with its time.
        ffmpeg, _probe = engine.discover_tools()
        flash = self.root / "flash.mp4"
        subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=2", "-vf",
                        "drawbox=t=fill:c=black:enable='eq(n\\,30)'", "-c:v", "libx264", "-preset", "ultrafast",
                        "-pix_fmt", "yuv420p", str(flash)], check=True, capture_output=True, timeout=120)
        found = export_audit.black_frames(flash)
        self.assertEqual(len(found), 1, found)
        self.assertAlmostEqual(found[0], 1.0, delta=0.05)
        fade = self.root / "fade.mp4"
        subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=2", "-vf",
                        "fade=t=out:st=1.5:d=0.5", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                        str(fade)], check=True, capture_output=True, timeout=120)
        self.assertEqual(export_audit.black_frames(fade), [], "a fade at the end is no flash")
        self.assertTrue(np.isfinite(brightness(self.root / "frame.png") if (self.root / "frame.png").exists() else 1))


if __name__ == "__main__":
    unittest.main()
