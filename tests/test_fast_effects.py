"""Live-playback effect stand-ins (fast_effects.py) against the exact renderer.

The exact per-pixel expressions stay the reference for paused frames and
export. These checks bound how far the native live filters may stray, on the
composited RGB the viewer sees, and prove the context is thread-local and off
by default (graph strings unchanged outside it)."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import media_engine as engine
from project import Clip, Effect, Project


def _run(args):
    return subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", *args], check=True,
                          capture_output=True, timeout=120, **engine._process_options()).stdout


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class FastEffectTests(unittest.TestCase):
    WIDTH, HEIGHT = 320, 180

    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-fast-effects-")
        cls.root = Path(cls.directory.name)
        cls.source = cls.root / "pattern.mp4"
        _run(["-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=1", "-c:v", "libx264", "-qp", "0",
              "-pix_fmt", "yuv420p", str(cls.source)])

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def project(self):
        project = Project.new()
        project.width, project.height, project.fps = 640, 360, 30
        project.sources = [engine.probe_media(self.source)]
        project.clips = [Clip("c", project.sources[0].id, "v1", 0, 0, 1000)]
        return project

    def seen(self, chain, frame=10):
        """The viewer's picture: the effect chain composited over mid grey."""
        w, h = self.WIDTH, self.HEIGHT
        graph = (f"color=c=gray:s={w}x{h}:r=30:d=1,format=gbrap[base];"
                 f"[0:v]trim=start_frame={frame}:end_frame={frame + 1},setpts=PTS-STARTPTS,"
                 f"scale={w}:{h},format=gbrap,{chain},format=gbrap[fx];"
                 f"[base][fx]overlay=x=0:y=0:format=auto,trim=end_frame=1[o]")
        return _run(["-i", str(self.source), "-filter_complex", graph, "-map", "[o]", "-frames:v", "1",
                     "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])

    def seen_sequence(self, chain, frame):
        """Like ``seen`` but the chain processes frames 0..frame in order, so time
        variables and frame counters carry the real clip time."""
        w, h = self.WIDTH, self.HEIGHT
        graph = (f"color=c=gray:s={w}x{h}:r=30:d=1,format=gbrap[base];"
                 f"[0:v]trim=end_frame={frame + 1},scale={w}:{h},format=gbrap,{chain},format=gbrap,"
                 f"select=eq(n\\,{frame}),setpts=PTS-STARTPTS[fx];"
                 f"[base][fx]overlay=x=0:y=0:format=auto,trim=end_frame=1[o]")
        return _run(["-i", str(self.source), "-filter_complex", graph, "-map", "[o]", "-frames:v", "1",
                     "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])

    def compare_sequence(self, exact, fast, frame, *, max_mean, max_pixels_over_24):
        a, b = self.seen_sequence(exact, frame), self.seen_sequence(fast, frame)
        self.assertEqual(len(a), len(b))
        differences = [abs(x - y) for x, y in zip(a, b)]
        mean = sum(differences) / len(differences)
        over = sum(1 for d in differences if d > 24) / 3
        self.assertLessEqual(mean, max_mean, (frame, mean))
        self.assertLessEqual(over, max_pixels_over_24, (frame, over))
        return max(differences), mean

    def chains(self, kind, params, keyframes=None, clip=None):
        project = self.project()
        clip = clip or project.clips[0]
        effect = Effect("e", kind, params=dict(params), keyframes=keyframes or {})
        exact = ",".join(engine._effect_filters(effect, clip, project, self.WIDTH, self.HEIGHT, "t"))
        with engine.fast_effects():
            fast = ",".join(engine._effect_filters(effect, clip, project, self.WIDTH, self.HEIGHT, "t"))
        return exact, fast

    def compare(self, exact, fast, *, max_mean, max_pixels_over_24, frame=10):
        a, b = self.seen(exact, frame), self.seen(fast, frame)
        self.assertEqual(len(a), len(b))
        differences = [abs(x - y) for x, y in zip(a, b)]
        mean = sum(differences) / len(differences)
        over = sum(1 for d in differences if d > 24) / 3
        self.assertLessEqual(mean, max_mean, (exact, fast, mean))
        self.assertLessEqual(over, max_pixels_over_24, (exact, fast, over))
        return max(differences), mean

    def test_context_is_off_by_default_and_thread_local(self):
        params = {"saturation": 1.5, "contrast": 1.2}
        exact, fast = self.chains("color", params)
        self.assertIn("geq=", exact)
        self.assertIn("colorchannelmixer", fast)
        self.assertNotIn("geq=", fast)
        seen = {}

        def other_thread():
            project = self.project()
            effect = Effect("e", "color", params=dict(params))
            seen["other"] = ",".join(engine._effect_filters(effect, project.clips[0], project, 320, 180))
        with engine.fast_effects():
            worker = threading.Thread(target=other_thread)
            worker.start()
            worker.join()
        self.assertIn("geq=", seen["other"], "Another thread never sees the live context")

    def test_color_within_one_level(self):
        for params in ({"saturation": 1.5, "contrast": 1.2}, {"exposure": 0.5, "temperature": 0.3, "contrast": 0.8, "saturation": 0.4},
                       {"saturation": 3.0}, {"exposure": -1.0, "contrast": 2.0, "saturation": 0.0}):
            exact, fast = self.chains("color", params)
            maximum, _mean = self.compare(exact, fast, max_mean=0.6, max_pixels_over_24=0)
            self.assertLessEqual(maximum, 2, params)
        # Extreme settings may clip early in the mixer; still nothing visible.
        exact, fast = self.chains("color", {"exposure": 2.0, "temperature": -0.5, "contrast": 2.5, "saturation": 2.5})
        self.compare(exact, fast, max_mean=0.5, max_pixels_over_24=0)

    def test_crop_identical(self):
        exact, fast = self.chains("crop", {"left": 0.1, "right": 0.13, "top": 0.051, "bottom": 0.07})
        self.assertIn("alphamerge", fast)
        maximum, _ = self.compare(exact, fast, max_mean=0.0, max_pixels_over_24=0)
        self.assertEqual(maximum, 0)

    def test_transform_translation_identical_and_edges_within_a_pixel(self):
        exact, fast = self.chains("transform", {"x": 100.0, "y": -40.0})
        self.assertNotIn("geq=", fast)
        maximum, _ = self.compare(exact, fast, max_mean=0.0, max_pixels_over_24=0)
        self.assertEqual(maximum, 0)
        pixels = self.WIDTH * self.HEIGHT
        # Resampling differs (bilinear live, nearest exact): fine detail of the
        # test pattern moves by under a pixel, so bound the mean and the count of
        # clearly different pixels rather than the maximum.
        for params, mean in (({"scale": 1.2, "x": 30.0}, 2.0), ({"scale": 0.8, "rotation": 15.0, "x": -50.0, "y": 20.0}, 4.0),
                             ({"scale": 0.5, "anchor_x": 0.0, "anchor_y": 0.0, "opacity": 0.6}, 2.0), ({"rotation": 90.0}, 4.0)):
            exact, fast = self.chains("transform", params)
            self.assertNotIn("geq=", fast, params)
            self.compare(exact, fast, max_mean=mean, max_pixels_over_24=pixels * 0.05)

    def test_animated_geometry_is_a_perspective_warp(self):
        from effects import Keyframe
        pixels = self.WIDTH * self.HEIGHT
        keyframes = {"x": [Keyframe(0, -60.0), Keyframe(1000, 60.0)],
                     "scale": [Keyframe(0, 0.6, "ease_in_out"), Keyframe(900, 1.1)],
                     "rotation": [Keyframe(100, -10.0), Keyframe(800, 25.0, "hold"), Keyframe(900, 0.0)]}
        exact, fast = self.chains("transform", {"y": 10.0}, keyframes=keyframes)
        self.assertIn("geq=", exact)
        self.assertIn("perspective=", fast)
        self.assertIn("eval=frame", fast)
        self.assertNotIn("geq=", fast)
        for frame in (0, 10, 20):
            self.compare_sequence(exact, fast, frame, max_mean=4.0, max_pixels_over_24=pixels * 0.05)
        # A split clip: the effect clock started 400 ms before this clip's frame 0.
        project = self.project()
        clip = project.clips[0]
        clip.effect_offset_ms = 400
        exact, fast = self.chains("transform", {}, keyframes={"x": [Keyframe(0, -80.0), Keyframe(1000, 80.0)]}, clip=clip)
        self.assertNotIn("geq=", fast)
        for frame in (0, 15):
            self.compare_sequence(exact, fast, frame, max_mean=2.0, max_pixels_over_24=pixels * 0.05)

    def test_animated_opacity_is_a_sendcmd_alpha_gain(self):
        from effects import Keyframe
        curves = (
            {"opacity": [Keyframe(0, 1.0), Keyframe(1000, 0.0)]},
            {"opacity": [Keyframe(100, 0.2, "ease_in_out"), Keyframe(500, 0.9, "hold"), Keyframe(700, 0.4),
                         Keyframe(900, 1.0)]},
            {"opacity": [Keyframe(0, 0.1, "cubic", [.42, 0, .58, 1]), Keyframe(800, 0.95)]},
        )
        for keyframes in curves:  # No geometry: the alpha gain is the only difference.
            exact, fast = self.chains("transform", {}, keyframes=keyframes)
            self.assertIn("sendcmd=", fast)
            self.assertIn("colorchannelmixer@t", fast)
            self.assertNotIn("geq=", fast)
            for frame in (0, 8, 14, 20, 27):
                maximum, _ = self.compare_sequence(exact, fast, frame, max_mean=2.0, max_pixels_over_24=0)
                self.assertLessEqual(maximum, 4, (keyframes, frame))
        # Geometry and opacity animated together.
        exact, fast = self.chains("transform", {}, keyframes={"x": [Keyframe(0, 0.0), Keyframe(1000, 100.0)],
                                                              "opacity": [Keyframe(0, 1.0), Keyframe(1000, 0.2)]})
        self.assertIn("perspective=", fast)
        self.assertIn("sendcmd=", fast)
        for frame in (5, 25):
            self.compare_sequence(exact, fast, frame, max_mean=2.0, max_pixels_over_24=self.WIDTH * self.HEIGHT * 0.05)

    def test_static_stand_ins_match_the_exact_pictures(self):
        """Masks, keys, vignette, drop shadow and lens distortion on a layer that is
        already partly transparent (a crop), against the exact per-pixel filters."""
        from fast_effects import crop_filters
        pixels = self.WIDTH * self.HEIGHT
        cut = ",".join(crop_filters({"left": 0.15, "right": 0.1, "top": 0.1, "bottom": 0.2}, self.WIDTH, self.HEIGHT, "cut"))
        # Bounds are about 1.5x the measured distances (5 Nov 2026, 320x180 test pattern):
        # static masks identical (one full-resolution evaluation); luma key mean 0.007;
        # chroma key identical; vignette mean 0.63 (max 9); drop shadow mean 0.03 / 0.08;
        # lens mean 1.7 / 3.2 with 2 / 4 % over 24 (nearest remap against geq's bilinear
        # sampling of a fine pattern); denoise (bilateral vs nlmeans) mean 0.5 on a clean pattern.
        cases = (
            ("mask", {"x": 0.2, "y": 0.1, "w": 0.5, "h": 0.6, "feather": 12.0}, 0.0, 0.0, "trim=end_frame=1,geq=lum="),
            ("mask", {"shape": "ellipse", "x": 0.1, "y": 0.1, "w": 0.7, "h": 0.7, "invert": True, "expand": 5.0}, 0.0, 0.0, "geq=lum="),
            ("luma_key", {"threshold": 0.4, "softness": 0.2}, 0.2, 0.0005, "extractplanes=r"),
            ("luma_key", {"threshold": 0.5, "softness": 0.0, "key_out": "bright"}, 0.2, 0.002, "lut=y="),
            ("chroma_key", {"similarity": 0.4, "softness": 0.2, "spill": 0.5}, 0.0, 0.0, "colorkey="),
            ("chroma_key", {"screen": "blue", "similarity": 0.3, "softness": 0.0, "spill": 0.0}, 0.0, 0.0, "colorkey="),
            ("vignette", {"amount": 0.7, "size": 0.3, "softness": 0.5}, 1.0, 0.0, "blend=c0_mode=multiply"),
            ("drop_shadow", {"distance": 14.0, "angle": 135.0, "blur": 3.0, "opacity": 0.8}, 0.1, 0.0, "overlay="),
            ("drop_shadow", {"distance": 9.0, "angle": -30.0, "blur": 0.0, "opacity": 0.5}, 0.2, 0.0, "overlay="),
            ("lens", {"curvature": 0.5, "edges": "transparent"}, 2.5, 0.03, "remap="),
            ("lens", {"curvature": -0.3, "zoom": 1.2, "edges": "zoom"}, 4.5, 0.06, "remap="),
            ("denoise", {"amount": 3.0}, 1.0, 0.0, "bilateral="),
        )
        for kind, params, mean, fraction, marker in cases:
            with self.subTest(kind=kind, params=params):
                exact, fast = self.chains(kind, params)
                self.assertNotEqual(exact, fast)
                self.assertIn(marker, fast)
                maximum, _ = self.compare(cut + "," + exact, cut + "," + fast, max_mean=mean, max_pixels_over_24=pixels * fraction)
                if kind in ("chroma_key", "mask"):
                    self.assertEqual(maximum, 0, "colorkey / a static mask is the exact matte")
        # Denoise on a noisy frame: the stand-in removes as much noise as the exact filter.
        noisy = "noise=c0s=30:c0f=u:c1s=30:c1f=u:c2s=30:c2f=u"
        clean = self.seen("null")
        exact, fast = self.chains("denoise", {"amount": 3.0})
        spread = {name: (sum((x - y) ** 2 for x, y in zip(self.seen(chain), clean)) / len(clean)) ** 0.5
                  for name, chain in (("noisy", noisy), ("exact", noisy + "," + exact), ("fast", noisy + "," + fast))}
        self.assertLess(spread["exact"], spread["noisy"] * 0.8, spread)  # Measured 6.35 -> 4.29.
        self.assertGreaterEqual((spread["noisy"] - spread["fast"]) / (spread["noisy"] - spread["exact"]), 0.8, spread)

    def test_animated_mask_shake_and_stylize_amount_follow_the_clock(self):
        from effects import Keyframe
        pixels = self.WIDTH * self.HEIGHT
        exact, fast = self.chains("mask", {"w": 0.4, "h": 0.5, "feather": 6.0},
                                  keyframes={"x": [Keyframe(0, 0.0), Keyframe(1000, 0.6)],
                                             "y": [Keyframe(0, 0.1), Keyframe(900, 0.4, "ease_in_out")]})
        self.assertIn("geq=lum=", fast)
        self.assertNotIn("geq=r=", fast)
        self.assertNotIn("trim=", fast, "An animated mask is evaluated on every frame")
        # Quarter-resolution per-frame evaluation (half resolution ran at 20 fps at 540p,
        # quarter at 55): measured mean 1.5, 2.3 % of pixels over 24 along the feathered edge.
        for frame in (0, 12, 25):
            self.compare_sequence(exact, fast, frame, max_mean=2.5, max_pixels_over_24=pixels * 0.035)
        project = self.project()
        clip = project.clips[0]
        clip.effect_offset_ms = 400
        # Measured: zoomed shake max 1 level; transparent edges mean 0.8, 1.1 % over 24 (soft ring).
        for params, mean, fraction in (({"amount": 12.0, "frequency": 4.0, "tilt": 3.0, "edges": "zoom"}, 0.5, 0.0),
                                       ({"amount": 20.0, "frequency": 2.0, "edges": "transparent"}, 1.5, 0.02)):
            exact, fast = self.chains("shake", params, clip=clip)
            self.assertIn("perspective=", fast)
            self.assertNotIn("geq=", fast)
            for frame in (3, 17):
                self.compare_sequence(exact, fast, frame, max_mean=mean, max_pixels_over_24=pixels * fraction)
        exact, fast = self.chains("stylize", {"look": "sepia"}, keyframes={"amount": [Keyframe(0, 0.0), Keyframe(1000, 1.0)]})
        self.assertIn("all_expr=", exact)
        self.assertIn("sendcmd=", fast)
        self.assertIn("blend@t", fast)
        for frame in (0, 10, 25):  # Measured: max 1 level.
            maximum, _ = self.compare_sequence(exact, fast, frame, max_mean=0.5, max_pixels_over_24=0)
            self.assertLessEqual(maximum, 2, frame)

    def test_grain_stand_in_has_the_exact_amplitude(self):
        exact, fast = self.chains("grain", {"amount": 0.2, "size": 1.0})
        self.assertIn("noise=", fast)
        plain = self.seen("null")
        spread = {}
        for name, chain in (("exact", exact), ("fast", fast)):
            seen = self.seen(chain)
            spread[name] = (sum((x - y) ** 2 for x, y in zip(seen, plain)) / len(plain)) ** 0.5
        self.assertGreater(spread["exact"], 20)  # +-51 uniform: 29 before clipping; measured 21.3 vs 21.0.
        self.assertLessEqual(abs(spread["fast"] - spread["exact"]) / spread["exact"], 0.1, spread)

    def test_ramp_expression_is_comma_free_and_matches_sampling(self):
        from effects import Keyframe, effect_value
        from fast_effects import ramp_expression
        keys = [Keyframe(0, 0.1, "cubic", [.42, 0, .58, 1]), Keyframe(400, 0.9, "ease_in_out"), Keyframe(600, 0.3, "hold"),
                Keyframe(800, 1.0)]
        effect = Effect("e", "transform", keyframes={"opacity": keys})
        expression = ramp_expression(keys, "(T*1000+(0))")
        self.assertNotIn(",", expression)
        # FFmpeg evaluates the same expression through aevalsrc at 1000 samples per second: value at sample t.
        samples = _run(["-f", "lavfi", "-i", f"aevalsrc={expression.replace('T*1000', 't*1000')}:s=1000:d=1",
                        "-f", "f64le", "-"])
        import struct
        values = struct.unpack(f"<{len(samples) // 8}d", samples)
        for t in (0, 50, 200, 399, 401, 500, 599, 601, 700, 799, 800, 950):
            self.assertAlmostEqual(values[t], effect_value(effect, "opacity", t), delta=0.01, msg=t)

    def test_fade_follows_the_effect_clock(self):
        project = self.project()
        clip = project.clips[0]
        clip.effect_offset_ms = 400  # Split clip: the fade-in began 400 ms before this clip's frame 0.
        for params in ({"in_ms": 800}, {"out_ms": 600, "end_ms": 1400}, {"in_ms": 800, "out_ms": 600, "end_ms": 1400}):
            exact, fast = self.chains("fade", params, clip=clip)
            self.assertIn("fade=", fast)
            self.assertIn("setpts=PTS+0.4/TB", fast)
            for frame in (0, 10, 20):
                maximum, _ = self.compare(exact, fast, max_mean=0.5, max_pixels_over_24=0, frame=frame)
                self.assertLessEqual(maximum, 3, (params, frame))


if __name__ == "__main__":
    unittest.main()
