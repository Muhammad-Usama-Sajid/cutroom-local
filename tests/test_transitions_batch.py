"""Request 114: the training batch's transitions - slice / block glitch, shape morph (a card grows), zoom blur and
the whips - as new kinds of the existing transition system (transitions.BATCH_KINDS, drawn by the "xfade" effect
with native filters on the transition's own frames: transitions.batch_graph).

Each kind is one undo; in the middle it differs from both clips; the paused frame draws exactly what the export
draws (also inside a render window and for a playback piece that starts inside it); before and after the
transition the pictures are the plain clips; live playback swaps only the whip's eased slide; a glitch never runs
over a protected part (recitation); the Effects panel lists the new kinds."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from effects import Effect, validate_effect
import media_engine as engine
from project import Clip, Editor, Project
import transitions
from transitions import BATCH_KINDS, BATCH_TRANSITIONS, GROUPS, KIND_GROUPS, KINDS, TIPS, default_ms

W, H, FPS = 192, 108, 30


def _ffmpeg():
    try:
        return engine.discover_tools()[0]
    except engine.MediaError:
        return None


FFMPEG = _ffmpeg()


def raw(args, shape=(H, W, 3)):
    out = subprocess.run([FFMPEG, "-hide_banner", "-v", "error", "-nostdin", *args, "-f", "rawvideo", "-pix_fmt",
                          "rgb24", "-"], capture_output=True, timeout=180, **engine._process_options())
    if out.returncode:
        raise AssertionError(out.stderr.decode("utf-8", "replace")[-1500:])
    return np.frombuffer(out.stdout, np.uint8).reshape(-1, *shape).astype(int)


@unittest.skipUnless(FFMPEG and shutil.which(FFMPEG), "FFmpeg needed")
class BatchTransitionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-transitions-batch-")
        cls.root = Path(cls.directory.name)
        for name, source in (("a", "testsrc2"), ("b", "smptebars")):
            subprocess.run([FFMPEG, "-hide_banner", "-v", "error", "-f", "lavfi", "-i",
                            f"{source}=s={W}x{H}:r={FPS}:d=4", "-c:v", "libx264", "-pix_fmt", "yuv444p", "-qp", "0",
                            str(cls.root / f"{name}.mp4")], check=True, capture_output=True, timeout=60,
                           **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    # The cut at 1 s; a 600 ms transition centred on it runs 700-1300 ms (frames 21-38).
    def project(self, kind, duration_ms=600):
        project = Project.new()
        project.width, project.height, project.fps = W, H, FPS
        project.sources = [engine.probe_media(self.root / "a.mp4"), engine.probe_media(self.root / "b.mp4")]
        track = next(t.id for t in project.tracks if t.kind == "Video")
        project.clips = [Clip("out", project.sources[0].id, track, 0, 1000, 1000),
                         Clip("in", project.sources[1].id, track, 1000, 1000, 1000)]
        editor = Editor(project)
        editor.add_transition("out", "in", kind, duration_ms)
        return editor

    def exported(self, project, **options):
        inputs, graph = engine._build_graph(project, W, H, include_audio=False, **options)
        path = self.root / f"graph-{os.urandom(4).hex()}.filters"
        path.write_text(graph, encoding="utf-8")
        return raw([*inputs, "-/filter_complex", str(path), "-map", "[video]"])

    def paused(self, project, position_ms):
        path = engine.render_frame(project, position_ms, self.root / f"frame-{os.urandom(4).hex()}.png")
        image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
        data = np.frombuffer(image.constBits(), np.uint8, image.bytesPerLine() * H).reshape(H, image.bytesPerLine())
        return data[:, :W * 3].reshape(H, W, 3).astype(int)

    def test_the_new_kinds_have_a_label_group_tip_and_a_short_length(self):
        self.assertEqual(set(BATCH_KINDS), {"glitch_slices", "glitch_blocks", "shape_morph", "zoom_blur",
                                            "whip_left", "whip_right"})
        for kind, (name, label, group, tip, length) in BATCH_KINDS.items():
            with self.subTest(kind=kind):
                self.assertIn(name, BATCH_TRANSITIONS)
                self.assertEqual(KINDS[kind], label)
                self.assertIn(group, GROUPS)
                self.assertEqual(KIND_GROUPS[kind], group)
                self.assertEqual(TIPS[kind], tip)
                self.assertTrue(150 <= length <= 500, "The training batch's transitions are short")
                self.assertEqual(default_ms(kind), length)
                validate_effect(Effect("x", "xfade", params={"transition": name}))
        from effects_browser import catalogue
        listed = [key for entry in catalogue()["transitions"] if isinstance(entry[1], list)
                  for key, _name, _tip in entry[1]]
        for kind in BATCH_KINDS:
            self.assertIn(f"transition:{kind}", listed)

    def test_one_undo_and_an_xfade_effect_on_the_incoming_clip(self):
        editor = self.project("shape_morph")
        effect = next(e for e in editor.project.clip("in").effects if e.kind == "xfade")
        self.assertEqual(effect.params["transition"], "cr_shape_morph")
        again = Project.from_dict(editor.project.to_dict())
        again.validate()
        editor.undo()
        self.assertEqual([e.kind for e in editor.project.clip("in").effects], [])

    def test_every_kind_differs_in_the_middle_and_leaves_the_clips_alone_outside(self):
        plain = self.exported(self.project("cross_dissolve", 40).project)  # Nearly a straight cut at 1 s.
        for kind in BATCH_KINDS:
            with self.subTest(kind=kind):
                frames = self.exported(self.project(kind).project)
                self.assertEqual(len(frames), 60)
                middle = frames[30]
                self.assertGreater(np.abs(middle - plain[20]).mean(), 2, "The middle is not the old clip")
                self.assertGreater(np.abs(middle - plain[45]).mean(), 2, "The middle is not the new clip")
                self.assertEqual(np.abs(frames[19] - plain[19]).max(), 0, "Before it: the old clip unchanged")
                self.assertEqual(np.abs(frames[45] - plain[45]).max(), 0, "After it: the new clip unchanged")

    def test_the_paused_frame_draws_what_the_export_draws(self):
        for kind in BATCH_KINDS:
            project = self.project(kind).project
            exported = self.exported(project)
            for index in (22, 26, 30, 35):
                position = index * 1000 // FPS + 1  # Inside frame ``index``.
                with self.subTest(kind=kind, index=index):
                    self.assertEqual(np.abs(self.paused(project, position) - exported[index]).max(), 0)

    def test_a_render_window_and_a_playback_piece_inside_the_transition_draw_the_same(self):
        from live_playback import playback_snapshot
        for kind in ("glitch_blocks", "shape_morph", "zoom_blur"):
            with self.subTest(kind=kind):
                project = self.project(kind).project
                exported = self.exported(project)
                windowed = self.exported(project, render_window=(27, 33))
                self.assertEqual(np.abs(windowed - exported[27:33]).max(), 0)
                piece, start = playback_snapshot(project, 1000)
                with engine.fast_effects():
                    played = self.exported(piece, duration_ms=piece.duration_ms, render_window=(0, 6))
                self.assertEqual(np.abs(played - exported[30:36]).max(), 0, "Live playback draws the same")

    def test_live_playback_slides_a_whip_at_an_even_speed(self):
        project = self.project("whip_left").project
        exported = self.exported(project)
        with engine.fast_effects():
            live = self.exported(project)
        self.assertGreater(np.abs(live[25] - exported[25]).mean(), 1, "The eased slide is swapped")
        self.assertEqual(np.abs(live[45] - exported[45]).max(), 0)
        _base, lines, _next = transitions.batch_graph("cr_whip_left", 0.7, 0.6, 30, W, H, "x", fast=True)
        self.assertTrue(any("dblur" in line for line in lines), "The motion blur stays in live playback")

    def test_the_blurs_have_no_bands_on_a_smooth_gradient(self):
        """REPLICA saw bands in an 8-bit blur of a smooth sky: the blurred copies carry a faint fixed grain."""
        path = self.root / "gradient.mp4"
        if not path.is_file():
            subprocess.run([FFMPEG, "-hide_banner", "-v", "error", "-f", "lavfi", "-i",
                            f"gradients=s={W}x{H}:r={FPS}:d=4:c0=0x202428:c1=0x30343a:x0=0:y0=0:x1={W}:y1=0:"
                            "speed=0:n=2", "-c:v", "libx264", "-pix_fmt", "yuv444p", "-qp", "0", str(path)],
                           check=True, capture_output=True, timeout=60, **engine._process_options())
        project = Project.new()
        project.width, project.height, project.fps = W, H, FPS
        project.sources = [engine.probe_media(path)]
        track = next(t.id for t in project.tracks if t.kind == "Video")
        project.clips = [Clip("out", project.sources[0].id, track, 0, 1000, 1000),
                         Clip("in", project.sources[0].id, track, 1000, 1000, 1000)]

        def mean_run(row):
            """The mean length of the stretches of equal values along a row (long stretches: visible bands)."""
            runs, run = [], 1
            for left, right in zip(row, row[1:]):
                if left == right:
                    run += 1
                else:
                    runs.append(run)
                    run = 1
            return sum(runs + [run]) / len(runs + [run])

        plain = self.exported(project)[30][H // 2, :, 1]
        self.assertGreater(mean_run(list(plain)), 6, "The gradient itself steps in bands this test can see")
        for kind in ("zoom_blur", "whip_left"):
            with self.subTest(kind=kind):
                editor = Editor(Project.from_dict(project.to_dict()))
                editor.add_transition("out", "in", kind, 600)
                middle = self.exported(editor.project)[30][H // 2, 20:-20, 1]
                self.assertLess(mean_run(list(middle)), 3.0, "No long flat bands (30-150 px without the grain)")

    def test_a_glitch_never_runs_over_a_protected_part(self):
        editor = self.project("cross_dissolve", 40)
        editor.undo()
        editor.project.sources[0].has_audio = True  # A recording with sound (a recitation is spoken).
        editor.set_source_protected_ranges(editor.project.clips[0].source_id, [[1500, 3000]])
        before = editor.project.to_dict()
        with self.assertRaisesRegex(ValueError, "protected part"):
            editor.add_transition("out", "in", "glitch_slices", 400)
        self.assertEqual(editor.project.to_dict(), before)


if __name__ == "__main__":
    unittest.main()
