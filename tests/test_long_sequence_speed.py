"""Long sequences are prepared without work that grows with the square of the clip count (plan v2 B4; measured with
benchmarks/engine_profile.py "long": 1600 cuts with a caption each took 4.5 s to build the export graph and 14.5 s
before Play started).

Two places asked about every clip once per clip (or per window): _build_graph checked every source for a
composition for each clip, and _window_fit checked every clip's visibility again for each window _fitted_windows
tried. Both now work it out once. What they give is unchanged: the window prices are compared here with checking
every clip as before, and the graphs and parts are compared frame by frame by test_long_sequence_export,
test_compositions and test_live_playback."""

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from effects import Graphic
import media_engine as engine
import project as project_module
from project import Clip, Project, Source, Track


def _sequence(cuts: int, fps="30000/1001") -> Project:
    """A talk cut into ``cuts`` pieces with a caption over each (off the frame grid, as real edits are), a hidden
    track, a sound-only clip and a picture-in-picture: nothing here is read from disk."""
    project = Project.new("Long sequence")
    project.width, project.height, project.fps = 640, 360, fps
    project.tracks.append(Track("v3", "V3", "Video", hidden=True))
    talk = Source("talk", "C:/not-read/talk.mp4", "Talk", "Video", 600_000, True, True, 640, 360, 30.0)
    music = Source("music", "C:/not-read/music.mp3", "Music", "Audio", 600_000, False, True)
    project.sources += [talk, music]
    for index in range(cuts):
        start = index * 2917 + (index % 3)  # Off-grid starts and lengths.
        project.clips.append(Clip(f"cut{index}", "talk", "v1", start, (index * 3700) % 500_000, 2917))
        caption = Source(f"caption{index}", "", f"Caption {index}", "Graphic", 2900, True, False, 640, 360,
                         graphic=Graphic(kind="text", text=f"Caption {index}", x=40, y=300, width=560, height=40,
                                         font_size=24, color="#ffffff"))
        project.sources.append(caption)
        project.clips.append(Clip(f"text{index}", caption.id, "v2" if index % 7 else "v3", start + 5, 0, 2900))
    project.clips.append(Clip("pip", "talk", "v3", 1000, 0, 20_000))
    project.clips.append(Clip("bed", "music", "a1", 0, 0, 60_000))
    return project


class LongSequenceSpeedTests(unittest.TestCase):
    def test_the_graph_asks_about_compositions_once_not_once_per_clip(self):
        project = _sequence(150)
        original = Source.is_composition
        calls = []

        def counted(source):
            calls.append(1)
            return original.fget(source)
        with patch.object(project_module.Source, "is_composition", property(counted)):
            _arguments, graph = engine._build_graph(project, 640, 360, duration_ms=project.duration_ms)
        clips = len(project.clips)
        # Before: every clip walked every source (about 300 x 153 checks); now a few per clip.
        self.assertLess(len(calls), 6 * clips, f"{len(calls)} checks for {clips} clips")
        self.assertIn("[video]", graph)

    def test_window_prices_equal_checking_every_clip_in_every_window(self):
        project = _sequence(60)
        rng = __import__("random").Random(7)
        spans = {clip.id: ["-i", "x" * rng.randint(5, 60)] for clip in project.clips if clip.id != "bed"}
        spans["text3"] = []  # A clip without inputs of its own costs nothing.
        lengths = {clip_id: engine.command_length(args) + 1 for clip_id, args in spans.items() if args}
        memory = {clip.id: engine._input_memory(project, clip, project.source(clip.source_id), 640, 360)
                  for clip in project.clips if clip.id in lengths}
        frames = engine.math.ceil(project.duration_ms * project.frame_rate / 1000)
        windows = [(a, a + size) for a in range(0, frames, 37) for size in (1, 30, 91, 400)]
        windows += [(0, frames), (frames - 1, frames + 5)]
        for a, b in windows:
            visible = [clip for clip in project.clips
                       if clip.id in lengths and engine._visible_picture(project, clip, (a, b))]
            cost = sum(lengths[clip.id] for clip in visible)
            needed = sum(memory[clip.id] for clip in visible)
            with self.subTest(window=(a, b), clips=len(visible)):
                self.assertTrue(engine._window_fit(project, spans, 100, 100 + cost)(a, b))
                if cost:
                    self.assertFalse(engine._window_fit(project, spans, 100, 99 + cost)(a, b))
                fits = engine._window_fit(project, spans, 100, 10**9, render_size=(640, 360),
                                          memory_budget=needed)
                self.assertTrue(fits(a, b))
                if needed:
                    tight = engine._window_fit(project, spans, 100, 10**9, render_size=(640, 360),
                                               memory_budget=needed - 1)
                    self.assertFalse(tight(a, b))

    def test_window_prices_look_at_each_clip_once(self):
        project = _sequence(120)
        spans = {clip.id: ["-i", "input"] for clip in project.clips}
        original = engine._visible_picture
        calls = []

        def counted(*args, **kwargs):
            calls.append(1)
            return original(*args, **kwargs)
        with patch.object(engine, "_visible_picture", counted):
            fits = engine._window_fit(project, spans, 100, 10**9)
            for start in range(0, 3000, 60):  # 50 windows, as _fitted_windows asks for a long sequence.
                fits(start, start + 300)
        # Before: every clip again for every window (50 x 242 calls).
        self.assertLessEqual(len(calls), len(project.clips))

    def test_the_window_plan_is_unchanged(self):
        """_fitted_windows over the new prices gives the same windows as over prices that check every clip."""
        project = _sequence(200, fps=30)
        spans = {clip.id: ["-i", "C:/not-read/input-with-a-long-name.mp4"] for clip in project.clips}
        frames = engine.math.ceil(project.duration_ms * project.frame_rate / 1000)
        budget = 4000
        lengths = {clip_id: engine.command_length(args) + 1 for clip_id, args in spans.items()}

        def every_clip(a, b):
            visible = [clip for clip in project.clips if engine._visible_picture(project, clip, (a, b))]
            return 100 + sum(lengths[clip.id] for clip in visible) <= budget
        grain = engine._window_grain(project)
        expected = engine._fitted_windows(0, frames, grain, every_clip, rate=project.frame_rate)
        actual = engine._fitted_windows(0, frames, grain, engine._window_fit(project, spans, 100, budget),
                                        rate=project.frame_rate)
        self.assertGreater(len(expected), 3, "The budget splits this sequence into several windows")
        self.assertEqual(actual, expected)


if __name__ == "__main__":
    unittest.main()
