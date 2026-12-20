"""Pixel fixtures for the shared M2 Basic preview/export pipeline."""

from copy import deepcopy
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication

from effects import Graphic, Keyframe, new_effect
from media_engine import probe_media, render_project
from project import Clip, Project, Source, Track
from project_store import load_project, save_project


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Local FFmpeg required")
class EffectsRenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        # The offscreen Windows plugin has no font enumeration. Read an already
        # installed font for shaping fixtures; nothing is installed or bundled.
        if not QFontDatabase.families():
            path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "segoeui.ttf"
            if path.is_file():
                QFontDatabase.addApplicationFont(str(path))
        cls.temporary = tempfile.TemporaryDirectory(prefix="cutroom-effects-")
        cls.root = Path(cls.temporary.name)
        cls.red, cls.blue = cls.root / "red.mp4", cls.root / "blue.mp4"
        for path, color in ((cls.red, "red"), (cls.blue, "blue")):
            cls.run_tool(["-f", "lavfi", "-i", f"color={color}:s=320x180:r=30:d=1",
                          "-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p", str(path)])
        cls.pattern = cls.root / "two-tone.bmp"
        width, height = 320, 180
        pixels = b"".join(bytes((80, 80, 80)) if x < 160 else bytes((210, 210, 210)) for _y in range(height) for x in range(width))
        cls.pattern.write_bytes(struct.pack("<2sIHHI", b"BM", 54 + len(pixels), 0, 0, 54)
                               + struct.pack("<IiiHHIIiiII", 40, width, height, 1, 24, 0, len(pixels), 0, 0, 0, 0) + pixels)
        cls.hashes = {p: hashlib.sha256(p.read_bytes()).digest() for p in (cls.red, cls.blue, cls.pattern)}

    @classmethod
    def tearDownClass(cls):
        for path, original in cls.hashes.items():
            if hashlib.sha256(path.read_bytes()).digest() != original:
                raise AssertionError("A source fixture was modified")
        cls.temporary.cleanup()

    @classmethod
    def run_tool(cls, args):
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        result = subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-nostdin", "-y", *args], capture_output=True, timeout=60, **options)
        if result.returncode:
            raise AssertionError(result.stderr.decode("utf-8", errors="replace"))
        return result.stdout

    @staticmethod
    def effect(kind, **params):
        effect = new_effect(kind)
        effect.params.update(params)
        return effect

    def project(self):
        project = Project.new("M2 pixel fixture")
        project.width, project.height = 320, 180
        blue, red = probe_media(self.blue), probe_media(self.red)
        project.sources = [blue, red]
        project.clips = [Clip("base", blue.id, "v1", 0, 0, 1000), Clip("top", red.id, "v2", 0, 0, 1000)]
        return project

    def frame(self, path, seconds=0.5, *, width=320, height=180):
        data = self.run_tool(["-ss", str(seconds), "-i", str(path), "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"])
        self.assertEqual(len(data), width * height * 3)
        def pixel(x, y):
            start = (y * width + x) * 3
            return tuple(data[start:start + 3])
        return pixel

    def render(self, project, name, **kwargs):
        path = self.root / f"{name}.mp4"
        return render_project(project, path, **kwargs)

    def assert_red(self, value):
        self.assertGreater(value[0], max(value[1:]) + 100, value)

    def assert_blue(self, value):
        self.assertGreater(value[2], max(value[:2]) + 100, value)

    def test_transform_position_scale_rotation_anchor_and_opacity(self):
        project = self.project()
        top = project.clip("top")
        top.effects = [self.effect("transform", x=80)]
        frame = self.frame(self.render(project, "translated"))
        self.assert_blue(frame(20, 90))
        self.assert_red(frame(200, 90))
        top.effects = [self.effect("transform", scale=0.5)]
        frame = self.frame(self.render(project, "scaled"))
        self.assert_blue(frame(20, 90))
        self.assert_red(frame(160, 90))
        self.assert_blue(frame(160, 15))
        top.effects = [self.effect("transform", scale=0.5, anchor_x=0, anchor_y=0)]
        frame = self.frame(self.render(project, "anchored"))
        self.assert_red(frame(40, 40))
        self.assert_blue(frame(200, 100))
        top.effects = [self.effect("transform", rotation=45)]
        frame = self.frame(self.render(project, "rotated"))
        self.assert_red(frame(160, 90))
        self.assert_blue(frame(8, 8))
        top.effects = [self.effect("transform", opacity=0.25)]
        frame = self.frame(self.render(project, "opacity"))
        red, green, blue = frame(160, 90)
        self.assertAlmostEqual(red, 63, delta=12)
        self.assertLess(green, 10)
        self.assertAlmostEqual(blue, 190, delta=12)

    def test_crop_masks_feather_and_invert_reveal_lower_track(self):
        project = self.project()
        top = project.clip("top")
        top.effects = [self.effect("crop", left=0.5)]
        frame = self.frame(self.render(project, "crop"))
        self.assert_blue(frame(30, 90))
        self.assert_red(frame(250, 90))
        top.effects = [self.effect("mask", shape="ellipse", x=0.25, y=0.1, w=0.5, h=0.8)]
        frame = self.frame(self.render(project, "ellipse mask"))
        self.assert_red(frame(160, 90))
        self.assert_blue(frame(30, 30))
        top.effects[0].params["invert"] = True
        frame = self.frame(self.render(project, "inverse mask"))
        self.assert_blue(frame(160, 90))
        self.assert_red(frame(30, 30))
        top.effects = [self.effect("mask", x=0.25, y=0, w=0.5, h=1, feather=40)]
        frame = self.frame(self.render(project, "feather"))
        middle = frame(80, 90)
        self.assertGreater(middle[0], 70)
        self.assertGreater(middle[2], 70)
        self.assert_red(frame(160, 90))

    def test_fades_and_keyframes_survive_save_and_preview_scale(self):
        project = self.project()
        top = project.clip("top")
        transform = self.effect("transform", scale=0.5)
        transform.keyframes = {"x": [Keyframe(0, -80, "linear"), Keyframe(1000, 80)]}
        top.effects = [transform]
        saved = self.root / "animated.cutroom.json"
        save_project(project, saved)
        reopened = load_project(saved)
        full = self.render(reopened, "animated full")
        lower = self.render(reopened, "animated lower", height=90)
        for path, width, height in ((full, 320, 180), (lower, 160, 90)):
            first = self.frame(path, 0.1, width=width, height=height)
            last = self.frame(path, 0.85, width=width, height=height)
            self.assert_red(first(round(width * 0.2), height // 2))
            self.assert_blue(last(round(width * 0.2), height // 2))
            self.assert_blue(first(round(width * 0.8), height // 2))
            self.assert_red(last(round(width * 0.8), height // 2))
        top.effects = [self.effect("fade", in_ms=400, out_ms=400, end_ms=1000)]
        path = self.render(project, "fades")
        self.assert_blue(self.frame(path, 0.0)(160, 90))
        self.assert_red(self.frame(path, 0.5)(160, 90))
        late = self.frame(path, 0.9)(160, 90)
        self.assertGreater(late[2], late[0])

    def test_color_stack_order_bypass_and_blur_pixels(self):
        project = self.project()
        source = probe_media(self.pattern)
        project.sources = [source]
        project.clips = [Clip("pattern", source.id, "v1", 0, 0, 600)]
        clip = project.clips[0]
        clip.effects = [self.effect("color", exposure=1)]
        light = self.frame(self.render(project, "exposure"), 0.3)(60, 90)
        bypass = self.frame(self.render(project, "color bypass", bypass_effects=True), 0.3)(60, 90)
        self.assertGreater(light[0], bypass[0] + 40)
        clip.effects = [self.effect("color", saturation=0, temperature=1)]
        gray = self.frame(self.render(project, "grayscale"), 0.3)(60, 90)
        self.assertLess(max(gray) - min(gray), 5)
        clip.effects = [self.effect("crop", left=0.5), self.effect("transform", x=-80)]
        after_crop = self.frame(self.render(project, "crop then move"), 0.3)(100, 90)
        clip.effects.reverse()
        before_crop = self.frame(self.render(project, "move then crop"), 0.3)(100, 90)
        self.assertGreater(sum(after_crop), sum(before_crop) + 200)
        clip.effects = [self.effect("blur", radius=12)]
        blurred = self.frame(self.render(project, "blur"), 0.3)
        self.assertGreater(blurred(151, 90)[0], 90)
        self.assertLess(blurred(168, 90)[0], 200)

    def test_editable_graphics_transparency_and_plain_mixed_text(self):
        project = self.project()
        project.clips = project.clips[:1]
        rectangle = Graphic(kind="rectangle", x=20, y=120, width=140, height=40, color="#00ff00")
        source = Source("rectangle", "", "Lower third", "Graphic", 5000, True, False, width=320, height=180, graphic=rectangle)
        project.sources.append(source)
        project.clips.append(Clip("rectangle", source.id, "v2", 0, 0, 1000))
        frame = self.frame(self.render(project, "editable rectangle"))
        self.assert_blue(frame(200, 50))
        self.assertGreater(frame(50, 140)[1], 180)
        source.graphic = Graphic(kind="text", text="Name <b> \u0627\u0633\u0645", x=10, y=40, width=300, height=90, font_size=32, color="#ffffff")
        path = self.root / "editable title.cutroom.json"
        save_project(project, path)
        reopened = load_project(path)
        self.assertEqual(reopened.source("rectangle").graphic.text, source.graphic.text)
        output = self.render(reopened, "editable text")
        frame = self.frame(output)
        non_blue = sum(frame(x, y)[0] > 60 and frame(x, y)[1] > 60 for y in range(50, 120, 3) for x in range(10, 300, 3))
        self.assertGreater(non_blue, 40)
        self.assertFalse(list(self.root.glob(".cutroom-graphic-*")))

    def test_animation_offset_hold_ease_and_disabled_effect(self):
        project = self.project()
        clip = project.clip("top")
        transform = self.effect("transform", scale=0.5)
        transform.keyframes = {"x": [Keyframe(0, -80, "hold"), Keyframe(500, 80)]}
        clip.effects = [transform]
        path = self.render(project, "hold animation")
        self.assert_red(self.frame(path, 0.4)(40, 90))
        self.assert_blue(self.frame(path, 0.6)(40, 90))
        transform.keyframes["x"][0].interpolation = "ease_in_out"
        clip.effect_offset_ms = 500
        path = self.render(project, "offset animation")
        self.assert_blue(self.frame(path, 0.1)(40, 90))
        clip.effect_offset_ms = -500
        transform.keyframes = {"x": [Keyframe(-500, -80, "hold"), Keyframe(0, 80)]}
        path = self.render(project, "negative clock animation")
        self.assert_red(self.frame(path, 0.1)(40, 90))
        self.assert_blue(self.frame(path, 0.7)(40, 90))
        transform.enabled = False
        path = self.render(project, "disabled effect")
        self.assert_red(self.frame(path, 0.4)(40, 90))

    def test_module2_basic_workflow_animated_title_mask_color_and_reopen(self):
        project = self.project()
        red = project.clip("top")
        red.start_ms, red.duration_ms = 200, 600
        red.effects = [self.effect("mask", shape="ellipse", x=0.25, y=0.1, w=0.5, h=0.8),
                       self.effect("color", exposure=-1)]
        project.tracks.append(Track("titles", "Titles", "Video"))
        title = Source("title", "", "Editable lower third", "Graphic", 5000, True, False,
                       width=320, height=180,
                       graphic=Graphic(kind="text", text="Name \u0627\u0633\u0645", x=20, y=120,
                                       width=100, height=40, background="#00ff00", font_size=18))
        project.sources.append(title)
        motion = self.effect("transform")
        motion.keyframes = {"x": [Keyframe(0, -140, "ease_in_out"), Keyframe(400, 0)]}
        project.clips.append(Clip("title", title.id, "titles", 100, 0, 800, effects=[motion]))
        path = self.root / "M2 complete basic fixture.cutroom.json"
        save_project(project, path)
        reopened = load_project(path)
        self.assertEqual(reopened.source("title").graphic.text, title.graphic.text)
        full = self.render(reopened, "M2 full workflow")
        preview = self.render(reopened, "M2 lower workflow", height=90)
        for output, width, height in ((full, 320, 180), (preview, 160, 90)):
            first = self.frame(output, 0.12, width=width, height=height)
            shown = self.frame(output, 0.65, width=width, height=height)
            self.assert_blue(first(round(width * 0.1), round(height * 0.8)))
            lower_third = shown(round(width * 0.1), round(height * 0.8))
            self.assertGreater(lower_third[1], max(lower_third[0], lower_third[2]) + 100)
            color_pixel = shown(width // 2, height // 2)
            self.assertAlmostEqual(color_pixel[0], 126, delta=20)
            self.assertLess(max(color_pixel[1:]), 15)
            self.assert_blue(shown(round(width * 0.05), round(height * 0.1)))


if __name__ == "__main__":
    unittest.main()
