"""Plan v2 B4 (section 6.1): about 30 exact transitions drawn by FFmpeg's own xfade.

Each kind's frames in the middle of a transition differ from both clips and equal what FFmpeg's xfade draws from
the same two clips; the paused frame, the export graph and a playback piece that starts inside the transition draw
the same pixels; the eased forms are xfade custom expressions that equal the built-in kinds at even speed."""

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

from effects import XFADE_TRANSITIONS, Effect, validate_effect
import media_engine as engine
from project import Clip, Editor, Project
import transitions
from transitions import EASED, GROUPS, KIND_GROUPS, KINDS, TIPS, XFADE_KINDS, default_ms, xfade_expression

W, H, FPS = 160, 90, 30


def _ffmpeg():
    try:
        return engine.discover_tools()[0]
    except engine.MediaError:
        return None


FFMPEG = _ffmpeg()


def raw(args, frames_shape=(H, W, 3)):
    out = subprocess.run([FFMPEG, "-hide_banner", "-v", "error", "-nostdin", *args, "-f", "rawvideo",
                          "-pix_fmt", "rgb24", "-"], capture_output=True, timeout=120, **engine._process_options())
    if out.returncode:
        raise AssertionError(out.stderr.decode("utf-8", "replace")[-1500:])
    return np.frombuffer(out.stdout, np.uint8).reshape(-1, *frames_shape).astype(int)


@unittest.skipUnless(FFMPEG and shutil.which(FFMPEG), "FFmpeg needed")
class XfadeTransitionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-transitions30-")
        cls.root = Path(cls.directory.name)
        # Pictures with detail everywhere, so a shift of one pixel or one frame shows.
        for name, source in (("a", "testsrc2"), ("b", "smptebars")):
            subprocess.run([FFMPEG, "-hide_banner", "-v", "error", "-f", "lavfi", "-i",
                            f"{source}=s={W}x{H}:r={FPS}:d=4", "-c:v", "libx264", "-pix_fmt", "yuv444p", "-qp", "0",
                            str(cls.root / f"{name}.mp4")], check=True, capture_output=True, timeout=60,
                           **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    # The cut at 1 s; a 600 ms transition centred on it runs 700-1300 ms (frames 21-39). The outgoing clip shows
    # a.mp4 from 1 s at time 0, the incoming one b.mp4 from 0.7 s at 0.7 s (its handle).
    def project(self, kind, duration_ms=600, easing="linear"):
        project = Project.new()
        project.width, project.height, project.fps = W, H, FPS
        project.sources = [engine.probe_media(self.root / "a.mp4"), engine.probe_media(self.root / "b.mp4")]
        track = next(t.id for t in project.tracks if t.kind == "Video")
        project.clips = [Clip("out", project.sources[0].id, track, 0, 1000, 1000),
                         Clip("in", project.sources[1].id, track, 1000, 1000, 1000)]
        editor = Editor(project)
        if easing == "linear":
            editor.add_transition("out", "in", kind, duration_ms)
        else:
            editor._change(lambda p: transitions.add_transition(p, "out", "in", kind, duration_ms, easing=easing))
        return editor

    def reference(self, xfade, start=0.7, length=0.6):
        """FFmpeg's own xfade from the same two pictures (frames 0.. of the timeline)."""
        filters = (f"[0]trim=start=1,setpts=PTS-STARTPTS,format=gbrap[a];"
                   f"[1]trim=start={start},setpts=PTS-STARTPTS,format=gbrap[b];"
                   f"[a][b]xfade=transition={xfade}:duration={length}:offset={start}")
        return raw(["-i", str(self.root / "a.mp4"), "-i", str(self.root / "b.mp4"), "-filter_complex", filters])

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

    # ---- the catalogue
    def test_about_thirty_kinds_each_from_this_ffmpegs_xfade_with_a_label_group_tip_and_length(self):
        self.assertGreaterEqual(len(KINDS), 30)
        listed = subprocess.run([FFMPEG, "-hide_banner", "-h", "filter=xfade"], capture_output=True, text=True,
                                timeout=30, **engine._process_options()).stdout
        for name in XFADE_TRANSITIONS:
            self.assertRegex(listed, rf"\n\s+{name}\s+-?\d+\s", f"{name} is in this FFmpeg's xfade")
        for kind, (xfade, label, group, tip, length) in XFADE_KINDS.items():
            with self.subTest(kind=kind):
                self.assertIn(xfade, XFADE_TRANSITIONS)
                self.assertEqual(KINDS[kind], label)
                self.assertIn(group, GROUPS)
                self.assertGreater(len(tip), 25)
                self.assertTrue(transitions.MIN_MS <= length <= transitions.MAX_MS)
                self.assertEqual(default_ms(kind), length)
        self.assertEqual(set(KIND_GROUPS), set(KINDS))
        self.assertEqual(set(TIPS), set(KINDS))
        self.assertEqual(len({value[0] for value in XFADE_KINDS.values()}), len(XFADE_KINDS), "No kind twice")

    def test_the_transition_is_one_undo_an_xfade_effect_on_the_incoming_clip_and_survives_a_round_trip(self):
        editor = self.project("circle_open")
        incoming = editor.project.clip("in")
        effect = next(e for e in incoming.effects if e.kind == "xfade")
        self.assertEqual(effect.params, {"transition": "circleopen", "start_ms": incoming.effect_offset_ms,
                                         "duration_ms": 600, "easing": "linear"})
        self.assertEqual((incoming.start_ms, editor.project.clip("out").end_ms), (700, 1300))
        again = Project.from_dict(editor.project.to_dict())
        again.validate()
        self.assertEqual(again.clip("in").effects[-1].params, effect.params)
        editor.undo()
        self.assertEqual([e.kind for e in editor.project.clip("in").effects], [])
        with self.assertRaises(ValueError):
            validate_effect(Effect("x1", "xfade", params={"transition": "not_a_kind"}))
        with self.assertRaises(ValueError):
            transitions.add_transition(editor.project, "out", "in", "circle_open", 600, easing="bounce")

    # ---- the pixels
    def test_every_kind_in_the_middle_differs_from_both_clips_and_equals_ffmpegs_own_xfade(self):
        for kind, (xfade, *_rest) in XFADE_KINDS.items():
            with self.subTest(kind=kind):
                # Frames 20-41 of the export graph (a render window, as prepared preview parts use).
                got = {index: frame for index, frame in
                       enumerate(self.exported(self.project(kind).project, render_window=(20, 42)), 20)}
                want = self.reference(xfade)
                for index in (24, 30, 36):  # 0.2, 0.5 and 0.8 of the way through the transition.
                    difference = np.abs(got[index] - want[index])
                    self.assertLessEqual(difference.mean(), 0.05, f"frame {index}")
                    self.assertLessEqual(np.percentile(difference, 99.9), 2, f"frame {index}")
                middle = got[30]
                outgoing, incoming = want[20], want[40]  # The frames just outside the transition.
                self.assertGreater(np.abs(middle - outgoing).mean(), 1, "The middle is not the old clip")
                self.assertGreater(np.abs(middle - incoming).mean(), 1, "The middle is not the new clip")
                self.assertLessEqual(np.abs(got[20] - want[20]).max(), 1, "Before it: the old clip unchanged")
                self.assertLessEqual(np.abs(got[41] - want[41]).max(), 1, "After it: the new clip unchanged")

    def test_the_paused_frame_draws_what_the_export_draws(self):
        for kind in ("wipe_up", "push_right", "circle_open", "zoom_in", "clock_wipe", "slices"):
            project = self.project(kind).project
            exported = self.exported(project)
            for index in (22, 30, 38):
                position = index * 1000 // FPS + 1  # Inside frame ``index``.
                with self.subTest(kind=kind, index=index):
                    self.assertEqual(np.abs(self.paused(project, position) - exported[index]).max(), 0)

    def test_a_cut_that_is_not_on_a_frame_boundary_still_gives_the_same_paused_and_exported_frames(self):
        project = self.project("wipe_down", duration_ms=500).project  # Starts at 750 ms, between two frames.
        exported = self.exported(project)
        for position in (800, 1000, 1200):
            with self.subTest(position=position):
                self.assertEqual(np.abs(self.paused(project, position) - exported[position * FPS // 1000]).max(), 0)

    def test_playback_from_the_middle_of_the_transition_draws_the_same_frames(self):
        from live_playback import playback_snapshot
        project = self.project("circle_close").project
        exported = self.exported(project)
        piece, start = playback_snapshot(project, 1000)
        self.assertEqual(start, 1000)
        with engine.fast_effects():
            played = self.exported(piece, duration_ms=piece.duration_ms, render_window=(0, 12))
        self.assertEqual(len(played), 12)
        self.assertLessEqual(np.abs(played - exported[30:42]).max(), 0)
        # A window that starts inside the transition (the base starts one frame before it: a negative offset).
        windowed = self.exported(project, render_window=(33, 36))
        self.assertEqual(np.abs(windowed - exported[33:36]).max(), 0)

    def test_eased_forms_equal_the_built_in_kinds_at_even_speed_and_slow_the_start(self):
        a, b = str(self.root / "a.mp4"), str(self.root / "b.mp4")

        def run(kind):
            return raw(["-t", "1", "-i", a, "-t", "1", "-i", b, "-filter_complex",
                        f"[0]format=gbrap[a];[1]format=gbrap[b];[a][b]xfade={kind}:duration=1:offset=0"])

        def same(one, other):
            """Equal up to one pixel: FFmpeg's built-in kinds keep the progress as a float, the expression as a
            double, so an edge (a wipe) or the whole picture (a slide) may land one pixel apart."""
            if np.mean(np.abs(one - other).max(axis=2) > 2) < 0.03:  # An edge one row or column apart.
                return True
            inner = (slice(2, -2), slice(2, -2))
            return min(np.abs(np.roll(one, shift, axis)[inner] - other[inner]).mean()
                       for axis in (0, 1) for shift in (-1, 0, 1)) < 1.0

        old = run("transition=custom:expr='A'")  # The old clip alone, frame by frame (testsrc2 moves).
        for xfade in sorted(EASED):
            with self.subTest(xfade=xfade):
                built_in = run(f"transition={xfade}")
                linear = run(f"transition=custom:expr='{xfade_expression(xfade, 'linear')}'")
                eased = run(f"transition=custom:expr='{xfade_expression(xfade, 'ease_in_out')}'")
                for index in range(0, 30, 3):
                    self.assertTrue(same(linear[index], built_in[index]), f"frame {index}")
                # The smoothstep meets even speed half way and differs from it before and after.
                self.assertTrue(same(eased[15], linear[15]))
                self.assertGreater(max(np.abs(eased[i] - linear[i]).mean() for i in range(3, 13)), 2)
                self.assertGreater(max(np.abs(eased[i] - linear[i]).mean() for i in range(18, 28)), 2)
                if xfade in ("fade", "circleopen", "circleclose"):  # Blends: early on, nearer the old clip.
                    self.assertLess(np.abs(eased[9] - old[9]).mean(), np.abs(linear[9] - old[9]).mean())

    def test_an_eased_transition_renders_its_custom_expression_in_the_shared_graph(self):
        project = self.project("wipe_up", easing="ease_in_out").project
        effect = next(e for e in project.clip("in").effects if e.kind == "xfade")
        self.assertEqual(effect.params["easing"], "ease_in_out")
        exported = self.exported(project)
        a, b = str(self.root / "a.mp4"), str(self.root / "b.mp4")
        want = raw(["-i", a, "-i", b, "-filter_complex",
                    "[0]trim=start=1,setpts=PTS-STARTPTS,format=gbrap[a];[1]trim=start=0.7,setpts=PTS-STARTPTS,"
                    f"format=gbrap[b];[a][b]xfade=transition=custom:expr='{xfade_expression('wipeup')}':"
                    "duration=0.6:offset=0.7"])
        self.assertEqual(np.abs(exported[24] - want[24]).max(), 0)
        self.assertGreater(np.abs(exported[24] - self.exported(self.project("wipe_up").project)[24]).mean(), 1)
        self.assertEqual(np.abs(self.paused(project, 800) - exported[24]).max(), 0)
        # A kind without an eased form keeps an even speed.
        flat = self.project("zoom_in", easing="ease_in_out").project
        self.assertEqual(next(e for e in flat.clip("in").effects if e.kind == "xfade").params["easing"], "linear")

    def test_bypassed_effects_show_a_plain_cut_over_the_overlap(self):
        project = self.project("circle_open").project
        bypassed = self.exported(project, bypass_effects=True)
        clean = self.reference("circleopen")
        self.assertLessEqual(np.abs(bypassed[30] - clean[40]).mean(), 1.0, "The incoming clip simply covers")


class EffectsBrowserTransitionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_panel_lists_every_transition_by_group_with_its_tip_and_usual_length(self):
        from effects_browser import catalogue, commands_for
        listing = catalogue()["transitions"]
        families = {entry[0]: entry[1] for entry in listing if isinstance(entry[1], list)}
        self.assertEqual(list(families), list(GROUPS))
        keys = [key for entries in families.values() for key, _name, _tip in entries]
        self.assertEqual(sorted(keys), sorted(f"transition:{kind}" for kind in KINDS))
        wipes = {key: (name, tip) for key, name, tip in families["Wipes"]}
        self.assertIn("transition:clock_wipe", {key for key, _n, _t in families["Shapes"]})
        self.assertEqual(wipes["transition:wipe_up"][0], "Wipe (bottom to top)")
        self.assertIn("moves up from the bottom", wipes["transition:wipe_up"][1])
        project = Project.new()
        track = next(t.id for t in project.tracks if t.kind == "Video")
        from project import Source
        project.sources = [Source("s1", "C:/a.mp4", "a.mp4", "Video", 10_000, True, True, 1920, 1080, 30.0)]
        project.clips = [Clip("c1", "s1", track, 0, 1000, 2000), Clip("c2", "s1", track, 2000, 4000, 2000)]
        label, commands = commands_for(project, "transition:push_up", ["c1"], playhead_ms=2000)
        self.assertEqual(label, "Add Push (up)")
        self.assertEqual(commands[0][1]["duration_ms"], XFADE_KINDS["push_up"][4])

    def test_the_tree_shows_the_groups_with_tooltips(self):
        from effects_browser import EffectsBrowser, Favourites
        panel = EffectsBrowser(Favourites(Path(tempfile.mkdtemp(prefix="cutroom-fav-")) / "fav.json"))
        item = panel.item("transition:circle_open")
        self.assertIsNotNone(item)
        self.assertEqual(item.parent().text(0), "Shapes")
        self.assertIn("circle grows from the centre", item.toolTip(0))
        panel.deleteLater()


if __name__ == "__main__":
    unittest.main()
