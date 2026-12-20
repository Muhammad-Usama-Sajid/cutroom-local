"""Audio stems: one WAV per audible track from the shared graph; stems sum to the mix,
ducking/mute/solo respected, never overwrites, cancel leaves nothing, menu wiring."""

import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import media_engine as engine
from project import Clip, Project
from stems import render_stems, stem_tracks


def samples(path):
    with wave.open(str(path), "rb") as reader:
        assert (reader.getframerate(), reader.getnchannels(), reader.getsampwidth()) == (48000, 2, 3)
        data = reader.readframes(reader.getnframes())
    values = [int.from_bytes(data[i:i + 3], "little", signed=True) / 8388608 for i in range(0, len(data), 3)]
    return values[0::2]  # Left channel.


def rms(values, start_s, stop_s):
    window = values[int(start_s * 48000):int(stop_s * 48000)]
    return math.sqrt(sum(v * v for v in window) / len(window))


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class StemTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-stems-")
        cls.root = Path(cls.directory.name)
        run = lambda *args: subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", *args], check=True,
                                           capture_output=True, timeout=60, **engine._process_options())
        for name, freq in (("low", 300), ("high", 900)):
            run("-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:duration=3", "-c:a", "pcm_s16le",
                str(cls.root / f"{name}.wav"))
        run("-f", "lavfi", "-i", "color=c=gray:s=64x36:r=30:d=1", "-f", "lavfi",
            "-i", "sine=frequency=600:sample_rate=48000:duration=1", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-shortest", str(cls.root / "talk.mp4"))

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def project(self):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        project.name = "Mix"
        project.sources = [engine.probe_media(self.root / n) for n in ("talk.mp4", "low.wav", "high.wav")]
        talk, low, high = (s.id for s in project.sources)
        project.clips = [Clip("v", talk, "v1", 0, 0, 1000), Clip("l", low, "a1", 0, 0, 3000),
                         Clip("h", high, "a2", 1000, 0, 2000)]
        return project

    def mix(self, project, name):
        arguments, graph = engine._build_graph(project, 64, 36, include_video=False)
        filters = self.root / f"{name}.filters"
        filters.write_text(graph, encoding="utf-8")
        output = self.root / f"{name}.wav"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", *arguments, "-/filter_complex", str(filters),
                        "-map", "[audio]", "-c:a", "pcm_s24le", "-ar", "48000", "-ac", "2",
                        "-t", engine._seconds(project.duration_ms), str(output)],
                       check=True, capture_output=True, timeout=120, **engine._process_options())
        return samples(output)

    def test_one_stem_per_track_in_place_and_summing_to_the_mix(self):
        project = self.project()
        folder = render_stems(project, self.root, "stems-a")
        names = sorted(p.name for p in folder.iterdir())
        self.assertEqual(names, ["01 V1.wav", "02 A1.wav", "03 A2.wav"], "No staging/log files left behind")
        stems = {name: samples(folder / name) for name in names}
        for values in stems.values():
            self.assertEqual(len(values), 3 * 48000, "Every stem spans the whole timeline (lines up in a DAW)")
        talk, low, high = (stems[n] for n in names)
        self.assertGreater(rms(talk, .1, .9), .03)
        self.assertLess(rms(talk, 1.5, 2.5), 1e-4, "Picture clip's sound only where it is")
        self.assertGreater(rms(low, .1, .9), .03)
        self.assertGreater(rms(low, 1.5, 2.5), .03)
        self.assertLess(rms(high, .1, .9), 1e-4, "A2 is silent before its clip starts")
        self.assertGreater(rms(high, 1.5, 2.5), .03)
        mixed = self.mix(project, "mix-a")
        worst = max(abs(m - (a + b + c)) for m, a, b, c in zip(mixed, talk, low, high))
        self.assertLess(worst, 1e-3, "Stems add up to the timeline mix")
        with self.assertRaises(ValueError):
            render_stems(project, self.root, "stems-a")
        self.assertEqual(len(list(folder.iterdir())), 3, "Existing folder untouched")

    def test_ducking_mute_and_solo_follow_the_mix(self):
        project = self.project()
        project.track("a1").duck_under, project.track("a1").duck_ratio = "v1", 20.0
        folder = render_stems(project, self.root, "stems-duck")
        names = sorted(p.name for p in folder.iterdir())
        ducked = samples(folder / "02 A1.wav")
        plain = samples(render_stems(self.project(), self.root, "stems-plain") / "02 A1.wav")
        self.assertLess(rms(ducked, .3, .9), rms(plain, .3, .9) * .7, "Music stem is ducked under dialogue")
        self.assertAlmostEqual(rms(ducked, 2, 2.9), rms(plain, 2, 2.9), delta=.01, msg="Not ducked after dialogue")
        self.assertAlmostEqual(rms(ducked, 2.95, 3.0), rms(plain, 2.95, 3.0), delta=.01,
                               msg="The ducked music's last block is not lost at the end of the timeline")
        stems = [samples(folder / n) for n in names]
        mixed = self.mix(project, "mix-duck")
        self.assertLess(max(abs(m - sum(v)) for m, *v in zip(mixed, *stems)), 1e-3, "Ducked stems still sum to the mix")
        self.assertIn("anullsink", engine._build_graph(project, 64, 36, include_video=False, stem_track="a2")[1])

        project = self.project()
        project.track("a2").muted = True
        self.assertEqual([t.id for t in stem_tracks(project)], ["v1", "a1"], "Muted tracks are not exported")
        project.track("a1").solo = True
        self.assertEqual([t.id for t in stem_tracks(project)], ["a1"], "Solo works like the mix")
        project.track("a1").solo = False
        project.clips[0].sound = False
        self.assertEqual([t.id for t in stem_tracks(project)], ["a1"], "Unlinked picture clip has no stem")

    def test_a_talk_cut_into_many_pieces_opens_each_file_once(self):
        """Over the command-line budget the stem graph merges inputs per file: the same samples."""
        from unittest.mock import patch
        project = self.project()
        talk = project.sources[0].id
        project.clips = [Clip(f"p{n}", talk, "v1", n * 100, (n * 3) % 10 * 100, 100) for n in range(10)] + project.clips[1:]
        commands = []
        original = engine._run_render
        recording = patch.object(engine, "_run_render",
                                 lambda command, *a, **k: (commands.append(command), original(command, *a, **k))[1])
        with recording:
            plain = samples(render_stems(project, self.root, "stems-direct") / "01 V1.wav")
        arguments, _graph = engine._build_graph(project, 64, 36, include_video=False, stem_track="v1")
        self.assertEqual(arguments.count("-i"), 12, "One sound input per clip when the command fits")
        # A budget between the direct command and the merged one (lengths differ per machine).
        fixed = engine.command_length(commands[0]) - engine.command_length(arguments)
        merged_inputs = engine._build_graph(project, 64, 36, include_video=False, stem_track="v1", merged_audio=True)[0]
        budget = fixed + (engine.command_length(arguments) + engine.command_length(merged_inputs)) // 2
        commands.clear()
        with patch.object(engine, "MAX_COMMAND_CHARS", budget), recording:
            merged = samples(render_stems(project, self.root, "stems-merged") / "01 V1.wav")
        self.assertEqual(commands[0].count("-i"), 3, "Three files opened once each, whatever the cut count")
        self.assertTrue(all(engine.command_length(c) <= budget for c in commands))
        self.assertLess(max(abs(a - b) for a, b in zip(plain, merged)), 1e-3, "Identical stem (AAC decoder noise only)")
        self.assertGreater(rms(merged, .1, .9), .03)

    def test_cancel_and_refusals_leave_nothing(self):
        project = self.project()
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(engine.RenderCancelled):
            render_stems(project, self.root, "stems-cancel", cancel_event=cancel)
        calls = []

        def cancel_after_first(value):
            calls.append(value)
            if value >= 30:
                cancel.set()
        cancel.clear()
        with self.assertRaises(engine.RenderCancelled):
            render_stems(project, self.root, "stems-cancel", cancel_event=cancel, progress=cancel_after_first)
        self.assertFalse((self.root / "stems-cancel").exists())
        self.assertEqual([p for p in self.root.iterdir() if p.name.startswith(".stems-")], [], "Staging removed")
        for track in project.tracks:
            track.muted = True
        with self.assertRaises(engine.MediaError):
            render_stems(project, self.root, "stems-none")
        with self.assertRaises(ValueError):
            render_stems(self.project(), self.root, "bad:name")

    def test_menu_runs_the_job_into_a_new_folder(self):
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        import main_window
        window = main_window.MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        original = vars(main_window.QFileDialog)["getExistingDirectory"]  # As stored: put back unchanged
        try:
            self.assertTrue(any("Export Audio Stems" in a.text() for a in window.findChildren(main_window.QAction)))
            window.editor.project = self.project()
            (self.root / "ui").mkdir()
            (self.root / "ui" / "Mix stems").mkdir()
            main_window.QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: str(self.root / "ui"))
            window._start_job = lambda work, done, label, kind: done(work(None, None))
            window.export_stems()
            self.assertEqual(sorted(p.name for p in (self.root / "ui").iterdir()), ["Mix stems", "Mix stems (2)"])
            self.assertEqual(len(list((self.root / "ui" / "Mix stems (2)").iterdir())), 3)
        finally:
            main_window.QFileDialog.getExistingDirectory = original
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
