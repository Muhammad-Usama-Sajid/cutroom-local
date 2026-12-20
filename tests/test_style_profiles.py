"""Module 7 style profiles: evaluation on held-out synthetic footage, versions,
rollback, decision log, timeline comparison and the Learn menu."""

import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QInputDialog

import media_engine as engine
from project import Clip, Editor, Project, Source
from style_profiles import StyleProfileStore, compare, profile_from_cuts, profile_from_project, profile_from_video

# Consecutive shots differ clearly in brightness, as real cuts almost always do.
# FFmpeg's scene score is luma-based; see the equal-luma limitation test below.
COLORS = ["black", "white", "blue", "yellow", "red", "cyan", "purple", "0xD3D3D3"]


def synthetic_reference(path, lengths_s):
    """Hard cuts between strongly different solid colours (known ground truth)."""
    inputs, labels = [], []
    for index, length in enumerate(lengths_s):
        inputs += ["-f", "lavfi", "-i", f"color=c={COLORS[index % len(COLORS)]}:s=96x54:r=30:d={length}"]
        labels.append(f"[{index}:v]")
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", *inputs, "-filter_complex",
                    "".join(labels) + f"concat=n={len(lengths_s)}:v=1:a=0[v]", "-map", "[v]", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", str(path)], check=True, capture_output=True, timeout=120,
                   **engine._process_options())


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class StyleProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-style-")
        cls.root = Path(cls.directory.name)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def test_evaluation_harness_recovers_known_rhythms_from_held_out_footage(self):
        cases = {"slow": [3.0, 2.5, 4.0, 3.5, 2.0], "fast": [0.5, 0.7, 0.4, 0.6, 0.5, 0.8, 0.5, 0.6],
                 "mixed": [0.5, 3.0, 0.7, 2.5, 0.6, 4.0]}
        report = {}
        for name, lengths in cases.items():
            path = self.root / f"{name}.mp4"
            synthetic_reference(path, lengths)
            profile = profile_from_video(path)
            truth_median = statistics.median(lengths) * 1000
            self.assertEqual(profile["shots"]["count"], len(lengths), name)
            self.assertLessEqual(abs(profile["shots"]["median_ms"] - truth_median), truth_median * .1, name)
            truth_cpm = (len(lengths) - 1) / (sum(lengths) / 60)
            self.assertAlmostEqual(profile["cuts_per_minute"], truth_cpm, delta=truth_cpm * .1)
            report[name] = (profile["shots"]["median_ms"], truth_median)
        # The learned profiles distinguish the styles in the expected order.
        self.assertLess(report["fast"][0], report["mixed"][0] * 1.5)
        self.assertGreater(report["slow"][0], report["fast"][0] * 3)

    def test_a_long_reference_keeps_every_cut_not_only_the_first_64(self):
        """Style learning measured only the first 64 cuts of a reference (planner.MAX_WINDOWS, a Short planner
        limit): a long Bayan's rhythm came out wrong. 80 shots must give 80."""
        path = self.root / "long.mp4"
        synthetic_reference(path, [0.3] * 80)
        profile = profile_from_video(path)
        self.assertEqual(profile["shots"]["count"], 80)
        self.assertAlmostEqual(profile["shots"]["median_ms"], 300, delta=40)

    def test_known_limitation_equal_luma_cut_is_not_detected(self):
        """Documented, not hidden: orange -> cyan (similar luma) is invisible to the
        luma-based scene score, so such a cut is counted as one longer shot."""
        path = self.root / "equal-luma.mp4"
        inputs = []
        for color in ("orange", "cyan"):
            inputs += ["-f", "lavfi", "-i", f"color=c={color}:s=96x54:r=30:d=1"]
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", *inputs, "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
                        "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True,
                       capture_output=True, timeout=60, **engine._process_options())
        self.assertEqual(profile_from_video(path)["shots"]["count"], 1)

    def test_timeline_profile_and_comparison(self):
        project = Project.new()
        project.sources = [Source(id="s", path="C:/x/a.mp4", name="a", media_type="Video", duration_ms=600000,
                                  has_video=True, has_audio=False, width=320, height=180, fps=30)]
        track = next(t.id for t in project.tracks if t.kind == "Video")
        project.clips = [Clip(f"c{i}", "s", track, i * 6000, i * 6000, 6000) for i in range(5)]
        timeline = profile_from_project(project)
        self.assertEqual(timeline["shots"]["median_ms"], 6000)
        self.assertAlmostEqual(timeline["cuts_per_minute"], 4 / .5, delta=.01)
        fast = profile_from_cuts([1000 * i for i in range(1, 30)], 30000)
        messages = " ".join(f["message"] for f in compare(fast, project))
        self.assertIn("longer than the reference", messages)
        self.assertIn("cuts/min", messages)

    def test_creator_library_from_folder_and_editable_notes(self):
        from style_profiles import learn_folder
        folder = self.root / "creator"
        folder.mkdir()
        rhythms = {"ep1.mp4": [1.0, 1.0, 1.0, 1.0], "ep2.mp4": [1.2, 0.8, 1.0, 1.0], "ep3.mp4": [0.9, 1.1, 1.0, 1.0]}
        for name, lengths in rhythms.items():
            synthetic_reference(folder / name, lengths)
        (folder / "notes.txt").write_text("not a video")
        (folder / "broken.mp4").write_bytes(b"not really a video")
        per_video, failures = learn_folder(folder)
        self.assertEqual(sorted(per_video), sorted(rhythms))
        self.assertEqual(list(failures), ["broken.mp4"], "An unreadable file is reported, not fatal")
        store = StyleProfileStore(self.root / "profiles-lib")
        version, combined, library = store.learn_library("Creator X", per_video, failures)
        self.assertEqual(version, 1)
        self.assertEqual(sorted(p.name for p in library.iterdir()), ["ep1.style.json", "ep2.style.json", "ep3.style.json"])
        self.assertEqual(combined["videos"], 3)
        self.assertEqual(combined["shots"]["count"], 12)
        self.assertAlmostEqual(combined["shots"]["median_ms"], 1000, delta=100)
        self.assertLess(combined["consistency"], .15, "Similar episodes = consistent style")
        store.set_notes("Creator X", "Jump cut every sentence." + chr(10) + "Punch-in 110% on jokes.")
        reopened = StyleProfileStore(self.root / "profiles-lib")
        self.assertIn("Punch-in", reopened.notes("Creator X"))
        self.assertEqual([e["action"] for e in reopened.decision_log()], ["learned", "notes updated"])
        with self.assertRaises(ValueError):
            store.learn_library("bad/name", per_video)

    def test_versions_rollback_decision_log_and_persistence(self):
        store = StyleProfileStore(self.root / "profiles-a")
        first = profile_from_cuts([2000, 4000], 6000, source="ref1")
        second = profile_from_cuts([500, 1000, 1500], 2000, source="ref2")
        self.assertEqual(store.learn("Documentary", first), 1)
        self.assertEqual(store.learn("Documentary", second), 2)
        self.assertEqual(store.active("Documentary")["profile"]["source"], "ref2")
        store.rollback("Documentary", 1)
        reopened = StyleProfileStore(self.root / "profiles-a")
        self.assertEqual(reopened.active("Documentary")["profile"]["source"], "ref1")
        reopened.record_comparison("Documentary", [{"message": "x"}])
        actions = [entry["action"] for entry in reopened.decision_log()]
        self.assertEqual(actions, ["learned", "learned", "rolled back", "compared"])
        with self.assertRaises(ValueError):
            store.rollback("Documentary", 9)
        (self.root / "profiles-b").mkdir()
        (self.root / "profiles-b" / "profiles.json").write_text("{ broken", encoding="utf-8")
        self.assertEqual(StyleProfileStore(self.root / "profiles-b").names(), [])

    def test_learn_menu_from_timeline_and_compare(self):
        from main_window import MainWindow
        window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        reports = []
        window._report = lambda title, lines: reports.append((title, lines))
        try:
            editor = Editor()
            editor.add_source(Source(id="s", path="C:/x/a.mp4", name="a", media_type="Video", duration_ms=60000,
                                     has_video=True, has_audio=False, width=320, height=180, fps=30))
            track = next(t.id for t in editor.project.tracks if t.kind == "Video")
            for i in range(4):
                editor.add_clip("s", track, i * 2000, i * 2000, 2000)
            window.editor = editor
            with patch.object(QInputDialog, "getText", return_value=("Trailer", True)):
                window.learn_style_from_timeline()
            self.assertIn("Learned 'Trailer' (version 1)", reports[-1][0])
            with patch.object(QInputDialog, "getItem", return_value=("Trailer", True)):
                window.compare_to_style()
            self.assertIn("close to the reference", " ".join(reports[-1][1]))
            self.assertEqual([e["action"] for e in window._style_store().decision_log()], ["learned", "compared"])
            self.assertIn("Learn", [a.text() for a in window.menuBar().actions()])
        finally:
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
