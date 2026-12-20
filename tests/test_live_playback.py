"""Live playback engine: pictures stream from the playhead with every effect.

Checks: the re-based snapshot; streamed frames equal the exact paused renderer
at the same sequence positions (within the documented live-effect bound);
the sound stream lines up with the picture (clicks land where the picture
says); latest request wins; pause reports the shown position; the live
effect context never leaks to other threads."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from effects import Effect, Graphic
import media_engine as engine
from live_playback import LivePlayback, playback_snapshot
from project import Clip, Editor, Project

FPS = 30


def run(args, **kwargs):
    return subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", *args], check=True, capture_output=True,
                          timeout=120, **engine._process_options(), **kwargs)


def rgb_bytes(image):
    image = image.convertToFormat(QImage.Format.Format_RGB888)
    stride = image.bytesPerLine()
    data = bytes(image.constBits())
    width = image.width() * 3
    return b"".join(data[row * stride:row * stride + width] for row in range(image.height()))


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class LivePlaybackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-live-playback-")
        cls.root = Path(cls.directory.name)
        # A moving pattern with a 1 kHz click every 0.5 s of source time.
        run(["-f", "lavfi", "-i", f"testsrc2=s=640x360:r={FPS}:d=2",
             "-f", "lavfi", "-i", "aevalsrc='if(lt(mod(t\\,0.5)\\,0.02)\\,sin(2*PI*1000*t)\\,0)':s=48000:d=2",
             "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", str(cls.root / "src.mov")])

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def project(self):
        project = Project.new()
        project.width, project.height, project.fps = 640, 360, FPS
        editor = Editor(project)
        source_id = editor.add_source(engine.probe_media(self.root / "src.mov"))
        clip_id = editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=2000)
        effect_id = editor.add_effect(clip_id, "color")
        editor.update_effect(clip_id, effect_id, {"saturation": 1.5, "contrast": 1.2})
        effect_id = editor.add_effect(clip_id, "crop")
        editor.update_effect(clip_id, effect_id, {"left": 0.1, "top": 0.05})
        editor.add_graphic(Graphic(text="LIVE", x=40, y=40, width=400, height=120, font_size=72), "v2", 500, 1500)
        return editor.project

    def pump(self, condition, timeout=60):
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.004)
        self.app.processEvents()
        return condition()

    def test_snapshot_rebases_time_to_the_playhead(self):
        project = self.project()
        clip = project.clips[0]
        clip.speed = 2.0
        clip.duration_ms = 1000  # Source span 0..2000 at 2x.
        clip.effects[0].params["x"] = 0
        late = Clip("late", clip.source_id, "v1", 1500, 100, 400)
        project.clips.append(late)
        snapshot, start = playback_snapshot(project, 400)
        self.assertEqual(start, 400)
        first = snapshot.clip(clip.id)
        self.assertEqual((first.start_ms, first.duration_ms, first.in_ms, first.effect_offset_ms), (0, 600, 800, 400))
        self.assertEqual(snapshot.clip("late").start_ms, 1100)
        self.assertEqual(snapshot.clip("late").in_ms, 100)
        title = next(c for c in snapshot.clips if c.id not in (clip.id, "late"))
        self.assertEqual((title.start_ms, title.duration_ms), (100, 1500))
        self.assertEqual(project.clip(clip.id).start_ms, 0, "The project itself is untouched")
        gone, _ = playback_snapshot(project, 1300)
        self.assertNotIn(clip.id, [c.id for c in gone.clips], "Clips that ended before the playhead are dropped")
        self.assertEqual(snapshot.markers, [])

    def test_frames_match_the_exact_renderer_and_end_on_time(self):
        project = self.project()
        playback = LivePlayback(self.root / "live")
        frames, states, ended = [], [], []
        playback.frameReady.connect(lambda image, position: frames.append((image, position)))
        playback.stateChanged.connect(states.append)
        playback.ended.connect(ended.append)
        playback.start(project, 1000, height=180, with_audio=False)
        self.assertTrue(playback.playing)
        self.assertTrue(self.pump(lambda: bool(ended)), "Playback did not reach the end")
        self.assertFalse(playback.playing)
        self.assertEqual(states, [True, False])
        self.assertEqual(ended, [2000])
        positions = [position for _image, position in frames]
        self.assertEqual(positions, sorted(positions))
        self.assertGreaterEqual(positions[0], 1000)
        self.assertGreaterEqual(len(frames), 20, "Nearly every frame is shown on an idle machine")
        shown = {position: image for image, position in frames}
        for position in (1000, 1500, 1967):
            self.assertIn(position, shown, positions)
            exact_path = engine.render_frame(project, position, self.root / f"exact_{position}.png", height=180, overwrite=True)
            exact = rgb_bytes(QImage(str(exact_path)))
            live = rgb_bytes(shown[position])
            self.assertEqual(len(live), len(exact))
            differences = [abs(a - b) for a, b in zip(live, exact)]
            self.assertLessEqual(sum(differences) / len(differences), 1.0, position)
            self.assertLessEqual(max(differences), 4, position)
        # The live effect context never leaked into this thread.
        effect = Effect("e", "color", params={"saturation": 1.5})
        self.assertIn("geq=", ",".join(engine._effect_filters(effect, project.clips[0], project, 320, 180)))
        playback.stop()

    def test_sound_lines_up_with_the_picture(self):
        project = self.project()
        playback = LivePlayback(self.root / "audio")
        built = playback._build({"token": 1, "project": project, "position": 750, "height": 180,
                                 "bypass": False, "audio": True})
        self.assertIsNotNone(built["audio"])
        self.assertEqual(built["start"], 733, "Playback starts on the sequence frame at or before the playhead")
        raw = subprocess.run(built["audio"], check=True, capture_output=True, timeout=120,
                             **engine._process_options()).stdout
        samples = [int.from_bytes(raw[i:i + 2], "little", signed=True) for i in range(0, len(raw), 4)]  # Left channel.
        self.assertAlmostEqual(len(samples) / 48000, 1.267, delta=0.05, msg="Sound runs to the end of the sequence")
        onsets, last = [], -10**9
        for index, value in enumerate(samples):
            if abs(value) > 3000 and index - last > 4800:
                onsets.append(index / 48000)
            if abs(value) > 3000:
                last = index
        # Source clicks at 1.0 s and 1.5 s sit 267 ms and 767 ms after the 733 ms start.
        self.assertEqual(len(onsets), 2, onsets)
        for heard, expected in zip(onsets, (1.0 - 0.733, 1.5 - 0.733)):
            self.assertLessEqual(abs(heard - expected), 0.003, onsets)
        for path in built["temporary"]:
            Path(path).unlink(missing_ok=True)

    def test_latest_request_wins_and_pause_reports_the_shown_position(self):
        project = self.project()
        playback = LivePlayback(self.root / "latest")
        frames = []
        playback.frameReady.connect(lambda image, position: frames.append(position))
        playback.start(project, 0, height=180, with_audio=False)
        playback.start(project, 1500, height=180, with_audio=False)
        self.assertTrue(self.pump(lambda: len(frames) >= 4))
        self.assertGreaterEqual(min(frames), 1500, "Only the newest request shows pictures")
        position = playback.pause()
        self.assertEqual(position, frames[-1])
        self.assertFalse(playback.playing)
        count = len(frames)
        self.pump(lambda: False, timeout=0.4)
        self.assertEqual(len(frames), count, "Nothing arrives after pause")
        # Resume from where it paused.
        playback.start(project, position, height=180, with_audio=False)
        self.assertTrue(self.pump(lambda: len(frames) > count))
        self.assertEqual(frames[count], position)
        playback.stop()
        leftovers = [p for p in (self.root / "latest").glob(".live-*") if p.suffix != ".log"]
        self.assertTrue(self.pump(lambda: not [p for p in (self.root / "latest").glob(".live-*") if p.suffix != ".log"],
                                  timeout=10), leftovers)


if __name__ == "__main__":
    unittest.main()
