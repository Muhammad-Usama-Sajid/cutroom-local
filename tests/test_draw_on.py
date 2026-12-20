"""Draw On (a trim-path reveal as an effect with keyframes) and Remove Static Logo (plan v2 B6, section 6.5 rows 6
and 13).

Checked on synthetic frames through FFmpeg: at half progress a left-to-right reveal shows the left half of a white
canvas and hides the right (a 4 px soft front between), a clockwise reveal at a quarter shows the top-right
quarter only; keyed progress with the Enter preset grows the revealed area frame by frame and never beyond the
whole; the effect renders through the project graph (render_frame). Remove Static Logo: a white rectangle on a grey
picture is filled from the pixels around it (measured: the rectangle's mean difference from the grey drops from
127 to a few levels); the rectangle is clamped a pixel inside the frame; an empty one gives no filter. The window's
four dialogs (Draw On, Motion Preset, Spring Motion, Remove Static Logo) each add their effect or keys in one undo."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDialog

from effects import EFFECT_SPECS, Graphic, Keyframe, new_effect, validate_effect
import media_engine as engine
from project import Clip, Editor, Project, Source


def run_filters(filters, source: str, width: int, height: int, frames: int = 1) -> list[bytes]:
    """RGBA frames of ``source`` (an lavfi description or a file path) after ``filters`` on the gbrap canvas."""
    ffmpeg = engine.discover_tools()[0]
    inputs = ["-f", "lavfi", "-i", source] if not os.path.isfile(source) else ["-i", source]
    graph = ",".join(["format=gbrap", *filters, "format=rgba"])
    result = subprocess.run([ffmpeg, "-v", "error", *inputs, "-vf", graph, "-frames:v", str(frames), "-f", "rawvideo",
                             "pipe:1"], capture_output=True, check=True, timeout=60, **engine._process_options())
    size = width * height * 4
    return [result.stdout[index * size:(index + 1) * size] for index in range(frames)]


def alpha_at(frame: bytes, width: int, x: int, y: int) -> int:
    return frame[(y * width + x) * 4 + 3]


def opaque_pixels(frame: bytes) -> int:
    return sum(1 for index in range(3, len(frame), 4) if frame[index] > 128)


class DrawOnSpecTests(unittest.TestCase):
    def test_the_effect_and_its_keys_validate(self):
        effect = new_effect("draw_on")
        self.assertEqual(effect.params["direction"], "left_to_right")
        effect.keyframes["progress"] = [Keyframe(0, 0.0, "cubic", [.22, 1.2, .36, 1]), Keyframe(500, 1.0)]
        validate_effect(effect)
        effect.params["direction"] = "sideways"
        with self.assertRaises(ValueError):
            validate_effect(effect)
        logo = new_effect("remove_logo")
        self.assertEqual(logo.params["show"], False)
        validate_effect(logo)
        self.assertIn("draw_on", engine.PER_FRAME_EFFECTS, "Keyed progress is solved per frame in a window")


@unittest.skipUnless(shutil.which("ffmpeg"), "Existing FFmpeg required")
class DrawOnPixelTests(unittest.TestCase):
    W, H = 64, 32

    def filters(self, effect, width=W, height=H):
        project = Project.new()
        project.width, project.height = width, height
        clip = Clip("c", "s", "v1", 0, 0, 1000, [effect])
        return engine._effect_filters(effect, clip, project, width, height)

    def test_half_progress_shows_the_left_half_with_a_soft_front(self):
        effect = new_effect("draw_on")
        effect.params["progress"] = 0.5
        frame = run_filters(self.filters(effect), f"color=c=white:s={self.W}x{self.H}:r=10:d=0.1", self.W, self.H)[0]
        self.assertEqual(alpha_at(frame, self.W, 10, 16), 255, "Behind the front: shown")
        self.assertEqual(alpha_at(frame, self.W, 60, 16), 0, "Ahead of the front: hidden")
        self.assertTrue(0 < alpha_at(frame, self.W, 32, 16) < 255, "A soft front at the middle")
        effect.params["direction"] = "right_to_left"
        frame = run_filters(self.filters(effect), f"color=c=white:s={self.W}x{self.H}:r=10:d=0.1", self.W, self.H)[0]
        self.assertEqual((alpha_at(frame, self.W, 60, 16), alpha_at(frame, self.W, 4, 16)), (255, 0))
        effect.params["direction"] = "top_to_bottom"
        frame = run_filters(self.filters(effect), f"color=c=white:s={self.W}x{self.H}:r=10:d=0.1", self.W, self.H)[0]
        self.assertEqual((alpha_at(frame, self.W, 32, 4), alpha_at(frame, self.W, 32, 28)), (255, 0))

    def test_clockwise_quarter_shows_the_top_right_quarter_and_a_box_limits_the_front(self):
        effect = new_effect("draw_on")
        effect.params.update({"progress": 0.25, "direction": "clockwise", "softness": 0.0})
        frame = run_filters(self.filters(effect), f"color=c=white:s={self.W}x{self.H}:r=10:d=0.1", self.W, self.H)[0]
        self.assertEqual(alpha_at(frame, self.W, 48, 8), 255, "Top right: drawn")
        self.assertEqual(alpha_at(frame, self.W, 48, 24), 0, "Bottom right: not yet")
        self.assertEqual(alpha_at(frame, self.W, 16, 24), 0, "Bottom left: not yet")
        self.assertEqual(alpha_at(frame, self.W, 16, 8), 0, "Top left: last")
        effect.params.update({"direction": "counterclockwise"})
        frame = run_filters(self.filters(effect), f"color=c=white:s={self.W}x{self.H}:r=10:d=0.1", self.W, self.H)[0]
        self.assertEqual((alpha_at(frame, self.W, 16, 8), alpha_at(frame, self.W, 48, 8)), (255, 0))
        # The box: a reveal across the right half only, at half progress the front is at three quarters.
        effect.params.update({"direction": "left_to_right", "progress": 0.5, "x": 0.5, "y": 0.0, "w": 0.5, "h": 1.0})
        frame = run_filters(self.filters(effect), f"color=c=white:s={self.W}x{self.H}:r=10:d=0.1", self.W, self.H)[0]
        self.assertEqual((alpha_at(frame, self.W, 40, 16), alpha_at(frame, self.W, 56, 16)), (255, 0))
        effect.params.update({"direction": "from_centre", "x": 0.0, "w": 1.0, "progress": 0.3})
        frame = run_filters(self.filters(effect), f"color=c=white:s={self.W}x{self.H}:r=10:d=0.1", self.W, self.H)[0]
        self.assertEqual((alpha_at(frame, self.W, 32, 16), alpha_at(frame, self.W, 2, 2)), (255, 0))

    def test_keyed_progress_with_the_enter_preset_grows_frame_by_frame_and_never_past_the_whole(self):
        effect = new_effect("draw_on")
        effect.params["softness"] = 0.0
        effect.keyframes["progress"] = [Keyframe(0, 0.0, "cubic", [.22, 1.2, .36, 1]), Keyframe(600, 1.0)]
        frames = run_filters(self.filters(effect), f"color=c=white:s={self.W}x{self.H}:r=10:d=1", self.W, self.H, 10)
        counts = [opaque_pixels(frame) for frame in frames]
        self.assertEqual(counts[0], 0, "Nothing at the start")
        self.assertEqual(counts[-1], self.W * self.H, "Everything at the end")
        self.assertTrue(all(a <= b for a, b in zip(counts, counts[1:])), counts)
        self.assertEqual(max(counts), self.W * self.H, "The Enter overshoot is clipped at the whole")
        self.assertGreater(counts[3], counts[1], "and it grows in between")

    def test_the_effect_renders_through_the_project_graph(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix="cutroom-draw-on-") as directory:
            root = Path(directory)
            picture = QImage(self.W, self.H, QImage.Format.Format_RGB32)
            picture.fill(0xffffffff)
            picture.save(str(root / "white.png"))
            project = Project.new()
            project.width, project.height, project.fps = self.W, self.H, 10
            project.sources = [Source("s", str(root / "white.png"), "white.png", "Image", 5000, True, False, self.W, self.H)]
            effect = new_effect("draw_on")
            effect.params["softness"] = 0.0
            effect.keyframes["progress"] = [Keyframe(0, 0.0), Keyframe(1000, 1.0)]
            project.clips = [Clip("c", "s", "v1", 0, 0, 1000, [effect])]
            # The frame is composed on the sequence's black background: drawn = white, not yet drawn = black.
            early = QImage(str(engine.render_frame(project, 200, root / "early.png"))).convertToFormat(QImage.Format.Format_RGBA8888)
            late = QImage(str(engine.render_frame(project, 800, root / "late.png"))).convertToFormat(QImage.Format.Format_RGBA8888)
            self.assertEqual(early.pixelColor(6, 16).red(), 255)
            self.assertEqual(early.pixelColor(40, 16).red(), 0)
            self.assertEqual(late.pixelColor(40, 16).red(), 255)
            app.processEvents()


@unittest.skipUnless(shutil.which("ffmpeg"), "Existing FFmpeg required")
class RemoveLogoTests(unittest.TestCase):
    W, H = 96, 64

    def test_a_still_logo_is_filled_from_its_surroundings(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix="cutroom-logo-") as directory:
            root = Path(directory)
            picture = QImage(self.W, self.H, QImage.Format.Format_RGB32)
            picture.fill(0xff808080)
            for y in range(8, 20):
                for x in range(60, 84):
                    picture.setPixel(x, y, 0xffffffff)  # The "logo".
            picture.save(str(root / "logo.png"))
            effect = new_effect("remove_logo")
            effect.params.update({"x": 60 / self.W, "y": 8 / self.H, "w": 24 / self.W, "h": 12 / self.H})
            project = Project.new()
            project.width, project.height = self.W, self.H
            clip = Clip("c", "s", "v1", 0, 0, 1000, [effect])
            filters = engine._effect_filters(effect, clip, project, self.W, self.H)
            self.assertEqual(filters, ["delogo=x=60:y=8:w=24:h=12:show=0"])
            frame = run_filters(filters, str(root / "logo.png"), self.W, self.H)[0]

            def region_error(data):
                total = count = 0
                for y in range(8, 20):
                    for x in range(60, 84):
                        total += abs(data[(y * self.W + x) * 4] - 128)
                        count += 1
                return total / count
            before = run_filters([], str(root / "logo.png"), self.W, self.H)[0]
            self.assertGreater(region_error(before), 120, "The logo is white on grey before")
            self.assertLess(region_error(frame), 8, "and the grey of the surroundings after")
            self.assertEqual(frame[(40 * self.W + 20) * 4], 128, "Pixels outside the rectangle are untouched")
            app.processEvents()

    def test_the_rectangle_is_clamped_inside_the_frame_and_an_empty_one_gives_no_filter(self):
        effect = new_effect("remove_logo")
        effect.params.update({"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0, "show": True})
        project = Project.new()
        project.width, project.height = self.W, self.H
        clip = Clip("c", "s", "v1", 0, 0, 1000, [effect])
        self.assertEqual(engine._effect_filters(effect, clip, project, self.W, self.H),
                         [f"delogo=x=1:y=1:w={self.W - 3}:h={self.H - 3}:show=1"])
        effect.params.update({"x": 0.99, "y": 0.99, "w": 0.001, "h": 0.001})
        self.assertEqual(engine._effect_filters(effect, clip, project, self.W, self.H), [])
        frames = run_filters([f"delogo=x=1:y=1:w={self.W - 3}:h={self.H - 3}:show=1"],
                             f"color=c=gray:s={self.W}x{self.H}:r=10:d=0.1", self.W, self.H)
        self.assertEqual(len(frames[0]), self.W * self.H * 4, "FFmpeg accepts the clamped rectangle")


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.temporary = tempfile.TemporaryDirectory(prefix="cutroom-draw-on-window-")
        from main_window import MainWindow
        cls.window = MainWindow(data_dir=Path(cls.temporary.name) / "data", offer_recovery=False)

    @classmethod
    def tearDownClass(cls):
        cls.window.live_preview.stop()
        cls.window.live_playback.stop()
        cls.window.editor.mark_saved()
        cls.window.close()
        cls.window.deleteLater()
        cls.app.processEvents()
        cls.temporary.cleanup()

    def test_the_four_dialogs_add_their_effect_or_keys_in_one_undo(self):
        window = self.window
        editor = window.editor
        title = editor.add_graphic(Graphic(kind="text", text="Draw me", x=100, y=100, width=600, height=120), "v1", 0, 3000,
                                   name="Title")
        window._refresh()
        window.timeline.set_selected(title)
        with patch.object(QDialog, "exec", new=lambda dialog: QDialog.DialogCode.Accepted):
            window.draw_on_dialog(title)
        clip = editor.project.clip(title)
        self.assertEqual(clip.effects[0].kind, "draw_on")
        self.assertEqual([key.time_ms for key in clip.effects[0].keyframes["progress"]], [0, 800])
        editor.undo()
        self.assertEqual(editor.project.clip(title).effects, [])
        with patch.object(QDialog, "exec", new=lambda dialog: QDialog.DialogCode.Accepted):
            window.motion_preset_dialog(title)
        clip = editor.project.clip(title)
        self.assertEqual([effect.kind for effect in clip.effects], ["transform"])
        self.assertEqual([key.value for key in clip.effects[0].keyframes["opacity"]], [0.0, 1.0])
        editor.undo()
        self.assertEqual(editor.project.clip(title).effects, [], "The Transform and the keys go in one undo")
        with patch.object(QDialog, "exec", new=lambda dialog: QDialog.DialogCode.Accepted):
            window.spring_dialog(title)
        clip = editor.project.clip(title)
        keys = clip.effects[0].keyframes["scale"]
        self.assertGreater(len(keys), 10)
        self.assertEqual((keys[0].value, keys[-1].value), (0.6, 1.0))
        editor.undo()
        self.assertEqual(editor.project.clip(title).effects, [])
        with patch.object(QDialog, "exec", new=lambda dialog: QDialog.DialogCode.Accepted):
            window.remove_logo_dialog(title)
        clip = editor.project.clip(title)
        self.assertEqual(clip.effects[0].kind, "remove_logo")
        self.assertEqual(clip.effects[0].params["x"], EFFECT_SPECS["remove_logo"]["defaults"]["x"])
        editor.undo()
        self.assertEqual(editor.project.clip(title).effects, [])
        with patch.object(QDialog, "exec", new=lambda dialog: QDialog.DialogCode.Rejected):
            window.draw_on_dialog(title)
            window.remove_logo_dialog(title)
        self.assertEqual(editor.project.clip(title).effects, [], "Cancel changes nothing")
        deadline = time.monotonic() + 5
        while window.job and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)


if __name__ == "__main__":
    unittest.main()
