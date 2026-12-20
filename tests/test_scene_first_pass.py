"""Plan v2 B5, section 6.4 rows 7 and 8: scene detection and a first pass without a model.

planner.scene_changes takes its level from the recording's own change distribution, a flash (a spike that comes
back at once) is not a cut, and a shot is at least MIN_SHOT_MS long. planner.still_parts finds black and frozen
stretches; first_pass makes the black ones cuts and the frozen ones speed-ups, applied as one undo, the speed-ups
only where time_stretch gives the Editor speed_up_ranges.
"""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import planner
from media_engine import discover_tools
from planner import (FLASH_FRAMES, SCENE_CEILING, SCENE_FLOOR, adaptive_threshold, apply_first_pass, first_pass,
                     parse_still_parts, pick_cuts)
from project import Editor, Source

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def frames(seconds, fps=25, base=0.02, spikes=None):
    """Synthetic scene scores: ``base`` with a small wobble every frame, ``spikes`` {ms: score} on top."""
    step = 1000 // fps
    scores = []
    for index in range(int(seconds * fps)):
        ms = index * step
        scores.append((ms, (spikes or {}).get(ms, base + (0.01 if index % 3 == 0 else 0.0))))
    return scores


class SceneDetectionTests(unittest.TestCase):
    def test_the_level_comes_from_the_recording(self):
        self.assertEqual(adaptive_threshold(frames(0.8)), 0.29, "Too few frames: the fixed level")
        self.assertEqual(adaptive_threshold(frames(10)), SCENE_FLOOR, "A calm recording: never under the floor")
        busy = [(ms, 0.2 + (index % 5) * 0.03) for index, (ms, _score) in enumerate(frames(10))]
        self.assertGreater(adaptive_threshold(busy), 0.29, "Busy footage raises the level")
        self.assertLessEqual(adaptive_threshold([(ms, 0.5 + (i % 2) * 0.3) for i, (ms, _s) in enumerate(busy)]),
                             SCENE_CEILING, "Never over the ceiling")

    def test_a_flash_is_not_a_cut_and_close_cuts_keep_the_stronger(self):
        spikes = {2000: 0.8,                 # A cut.
                  4000: 0.7, 4040: 0.7,      # A flash: the picture jumps and jumps back.
                  6000: 0.5, 6200: 0.9,      # Two cuts 200 ms apart: one shot of 200 ms is too short.
                  8000: 0.1}                 # Movement under the level.
        scores = frames(10, spikes=spikes)
        self.assertEqual(pick_cuts(scores), [2000, 6200])
        self.assertEqual(pick_cuts(scores, flash=False), [2000, 4000, 6200],
                         "Without the flash filter the flash counted (and its echo was too close)")
        self.assertEqual(pick_cuts(scores, min_shot_ms=100), [2000, 6000, 6200])
        self.assertEqual(pick_cuts([(0, 0.9)] + scores[1:]), [2000, 6200], "Time 0 is never a cut")
        self.assertEqual(FLASH_FRAMES, 4)

    def test_constant_busy_scores_are_not_all_cuts(self):
        scores = [(ms, 0.3) for ms, _score in frames(10)]
        scores[100] = (scores[100][0], 0.95)
        self.assertEqual(pick_cuts(scores), [4000])

    def test_scene_changes_keeps_its_signature_and_reads_the_scores(self):
        scores = frames(10, spikes={3000: 0.9, 7000: 0.9})
        with mock.patch.object(planner, "scene_scores", return_value=scores) as read:
            self.assertEqual(planner.scene_changes("talk.mp4"), [3000, 7000])
            self.assertEqual(planner.scene_changes("talk.mp4", None, threshold=0.29, limit=1), [3000])
            self.assertEqual(planner.scene_changes("talk.mp4", limit=None), [3000, 7000])
        self.assertEqual(read.call_args[0][0], "talk.mp4")

    def test_scene_changes_passes_the_minimum_shot_and_flash_filter_on(self):
        """Style learning measures 320 ms shots: the 400 ms minimum shot (for cutting Shorts) merged them in pairs."""
        scores = frames(10, spikes={3000: 0.9, 3320: 0.9, 3640: 0.9, 7000: 0.9, 7040: 0.9})
        with mock.patch.object(planner, "scene_scores", return_value=scores):
            self.assertEqual(planner.scene_changes("ref.mp4", limit=None), [3000, 3640])
            self.assertEqual(planner.scene_changes("ref.mp4", limit=None, min_shot_ms=0), [3000, 3320, 3640])
            self.assertEqual(planner.scene_changes("ref.mp4", limit=None, min_shot_ms=0, flash=False),
                             [3000, 3320, 3640, 7000, 7040])

    def test_the_scene_score_lines_are_read(self):
        text = ("frame:0    pts:0       pts_time:0\nlavfi.scene_score=0.000000\n"
                "frame:1    pts:512     pts_time:0.04\nlavfi.scene_score=0.731000\n")
        self.assertEqual([(float(a), float(b)) for a, b in planner._SCENE_SCORE.findall(text)],
                         [(0.0, 0.0), (0.04, 0.731)])


class StillPartsTests(unittest.TestCase):
    def test_black_and_freeze_lines_are_read(self):
        text = ("[blackdetect @ 0000] black_start:0 black_end:1.5 black_duration:1.5\n"
                "[freezedetect @ 0000] lavfi.freezedetect.freeze_start: 3.5\n"
                "[freezedetect @ 0000] lavfi.freezedetect.freeze_duration: 2\n"
                "[freezedetect @ 0000] lavfi.freezedetect.freeze_end: 5.5\n"
                "[freezedetect @ 0000] lavfi.freezedetect.freeze_start: 8\n")
        self.assertEqual(parse_still_parts(text, 10_000), {"black": [(0, 1500)],
                                                          "frozen": [(3500, 5500), (8000, 10_000)]})

    def test_a_real_recording(self):
        ffmpeg, _probe = discover_tools()
        with tempfile.TemporaryDirectory(prefix="cutroom-still-parts-") as folder:
            path = Path(folder) / "screen.mp4"
            subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y",
                            "-f", "lavfi", "-i", "color=black:s=160x90:r=25:d=1.5",
                            "-f", "lavfi", "-i", "testsrc2=s=160x90:r=25:d=2",
                            "-f", "lavfi", "-i", "color=gray:s=160x90:r=25:d=3",
                            "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0", "-c:v", "libx264",
                            "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)],
                           check=True, capture_output=True, timeout=120, creationflags=NO_WINDOW)
            parts = planner.still_parts(path)
        self.assertEqual(len(parts["black"]), 1, parts)
        self.assertAlmostEqual(parts["black"][0][0], 0, delta=100)
        self.assertAlmostEqual(parts["black"][0][1], 1500, delta=100)
        self.assertEqual(len(parts["frozen"]), 1, parts)
        self.assertAlmostEqual(parts["frozen"][0][0], 3500, delta=200)
        self.assertAlmostEqual(parts["frozen"][0][1], 6500, delta=200)


class FirstPassTests(unittest.TestCase):
    def setUp(self):
        self.editor = Editor()
        self.source = self.editor.add_source(Source("screen", str(Path("screen.mp4").resolve()), "Screen", "Video",
                                                    12_000, True, True, 160, 90, 25.0))
        self.clip = self.editor.add_clip(self.source, "v1", 0, 0, 10_000)
        self.parts = {"black": [(0, 1000), (4000, 5000)], "frozen": [(4000, 5000), (6000, 9500), (9800, 10_500)]}

    def test_black_parts_are_cuts_and_long_frozen_parts_speed_ups(self):
        found = first_pass(self.editor.project, self.clip, self.parts)
        self.assertEqual(found["cut"], [(0, 920, "Black picture for 1.0 s."), (4080, 4920, "Black picture for 1.0 s.")],
                         "A black part at the clip's start goes whole; inside, 80 ms stay on either side")
        self.assertEqual(found["speed_up"], [(6000, 9500, "Frozen picture for 3.5 s.")],
                         "The frozen part under a black one is cut, not sped up; 200 ms at the end is too short")
        self.assertEqual(found["notes"], [])
        nothing = first_pass(self.editor.project, self.clip, {"black": [], "frozen": [(100, 600)]})
        self.assertEqual((nothing["cut"], nothing["speed_up"]), ([], []))
        self.assertIn("keeps moving", nothing["notes"][0])

    def test_the_clips_place_and_speed_map_source_time_to_the_timeline(self):
        clip = self.editor.project.clip(self.clip)
        clip.start_ms, clip.in_ms = 2000, 1000
        found = first_pass(self.editor.project, self.clip, {"black": [(4000, 5000)], "frozen": []})
        self.assertEqual([item[:2] for item in found["cut"]], [(5080, 5920)])
        clip.speed, clip.duration_ms = 2.0, 4000
        found = first_pass(self.editor.project, self.clip, {"black": [(4000, 5000)], "frozen": []})
        self.assertEqual([item[:2] for item in found["cut"]], [(3540, 3960)])

    def test_a_clip_without_picture_is_refused(self):
        audio = self.editor.add_source(Source("voice", str(Path("voice.wav").resolve()), "Voice", "Audio", 5000,
                                              False, True))
        clip = self.editor.add_clip(audio, "a1", 0, 0, 5000)
        with self.assertRaisesRegex(ValueError, "video clip"):
            first_pass(self.editor.project, clip, self.parts)

    def test_apply_is_one_undo_with_the_speed_ups_moved_up_by_the_cuts(self):
        found = first_pass(self.editor.project, self.clip, self.parts)
        before = self.editor.project.to_dict()
        calls = []
        with mock.patch.object(Editor, "speed_up_ranges", create=True,
                               side_effect=lambda ranges, speed: calls.append((ranges, speed)) or 2625):
            result = apply_first_pass(self.editor, found)
        self.assertEqual(result["removed_ms"], 1760)
        self.assertEqual(self.editor.project.duration_ms, 10_000 - 1760)
        self.assertEqual(calls, [([(4240, 7740)], 4.0)])
        self.assertEqual(result["saved_ms"], 2625)
        self.editor.undo()
        self.assertEqual(self.editor.project.to_dict(), before, "One undo takes the whole first pass back")

    def test_apply_with_time_stretch_speeds_up_the_frozen_part(self):
        if not callable(getattr(Editor, "speed_up_ranges", None)):
            import time_stretch  # noqa: F401 - attaches it.
        found = first_pass(self.editor.project, self.clip, self.parts)
        result = apply_first_pass(self.editor, found)
        self.assertEqual(result["removed_ms"], 1760)
        self.assertGreater(result["saved_ms"], 2000)
        self.assertAlmostEqual(self.editor.project.duration_ms, 10_000 - 1760 - result["saved_ms"], delta=2)
        self.assertEqual(result["notes"], [])

    def test_without_speed_up_the_frozen_parts_stay_with_a_note(self):
        found = first_pass(self.editor.project, self.clip, self.parts)
        with mock.patch.object(Editor, "speed_up_ranges", None, create=True):
            result = apply_first_pass(self.editor, found)
        self.assertEqual(result["saved_ms"], 0)
        self.assertIn("Speed up is not in this build", result["notes"][0])
        self.assertEqual(self.editor.project.duration_ms, 10_000 - 1760)
        with mock.patch.object(Editor, "speed_up_ranges", None, create=True):
            with self.assertRaisesRegex(ValueError, "Nothing to cut"):
                apply_first_pass(self.editor, {"cut": [], "speed_up": [(0, 3000, "frozen")], "notes": []})


if __name__ == "__main__":
    unittest.main()
