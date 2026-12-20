"""Time stretch with three engines (plan v2 Phase C; time_stretch.py): the filter chains per engine (text), a
synthetic moving square rendered at 0.5x and 2x with each picture engine (frame count and duration right, the
square where it should be), the sound length per sound engine within one frame (rubberband skipped with a
reason when absent), Speed Up Quiet Parts (clips split, speeds set, speech untouched, one undo), the rate
conform and the dialog. No network."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDialog

import command_catalog
import media_engine as engine
import time_stretch
from command_fixtures import basic
from project import Clip, Editor, Project, clone_data

command_catalog.install_commands()

MINTERPOLATE = "minterpolate=fps=10:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1"
# A 40 px white square moving 100 px per second (10 px per source frame at 10 fps) over black, 2 s = 20 frames.
FIXTURE_GRAPH = ("color=c=black:s=320x180:r=10:d=2[bg];color=c=white:s=40x40:r=10:d=2[sq];"
                 "[bg][sq]overlay=x='40+100*t':y=60:shortest=1,format=yuv420p")
ONE_FRAME_SAMPLES = 1600  # One frame at 30 fps, in 48 kHz samples.


def left_edge(path, y=80, threshold=100):
    """First column brighter than the threshold on row y (the square's left edge), or None."""
    image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
    for x in range(image.width()):
        if (image.pixel(x, y) >> 16) & 255 > threshold:
            return x
    return None


def probe_frames(path) -> tuple[int, float]:
    """(frames, seconds) of the first video stream, counted by decoding."""
    out = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                          "stream=nb_read_frames,duration:format=duration", "-of", "json", str(path)],
                         check=True, capture_output=True, text=True, timeout=120, **engine._process_options()).stdout
    data = json.loads(out)
    stream = data["streams"][0]
    duration = stream.get("duration") or data.get("format", {}).get("duration")
    return int(stream["nb_read_frames"]), float(duration)


def probe_seconds(path, stream="a:0") -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", stream, "-show_entries", "stream=duration",
                          "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=60,
                         **engine._process_options()).stdout.strip()
    return float(out)


def menu_actions(menu_bar):
    def walk(menu):
        for action in menu.actions():
            if action.menu():
                yield from walk(action.menu())
            elif not action.isSeparator():
                yield action
    for top in menu_bar.actions():
        if top.menu():
            yield from walk(top.menu())


class ChainTests(unittest.TestCase):
    def setUp(self):
        self.saved_env = os.environ.pop(time_stretch.SOUND_ENV, None)

    def tearDown(self):
        os.environ.pop(time_stretch.SOUND_ENV, None)
        if self.saved_env is not None:
            os.environ[time_stretch.SOUND_ENV] = self.saved_env

    def test_sound_chains_per_engine(self):
        self.assertEqual(time_stretch.sound_filters(2.0), ["atempo=2.0"])
        self.assertEqual(time_stretch.sound_filters(4.0), ["atempo=2.0", "atempo=2.0"], "Chained above 2x")
        self.assertEqual(time_stretch.sound_filters(3.0), ["atempo=2.0", "atempo=1.5"])
        self.assertEqual(time_stretch.sound_filters(0.25), ["atempo=0.5", "atempo=0.5"], "Chained below 0.5x")
        self.assertEqual(time_stretch.sound_filters(0.4), ["atempo=0.5", "atempo=0.8"])
        self.assertEqual(time_stretch.sound_filters(1.001), ["atempo=1.001"])
        self.assertEqual(time_stretch.sound_filters(1.0), [])
        self.assertEqual(time_stretch.sound_filters(1.0, duration=4.0), [], "Nothing at 100 %")
        self.assertEqual(time_stretch.sound_filters(0.25, duration=16.0),
                         ["atempo=0.5", "atempo=0.5", "apad=whole_dur=16.000", "atrim=duration=16.000"],
                         "The stretched length is padded and trimmed to the clip's length (atempo drops a tail)")
        self.assertEqual(time_stretch.sound_filters(2.0, "rubberband", duration="2.000"),
                         ["rubberband=tempo=2.0", "apad=whole_dur=2.000", "atrim=duration=2.000"])
        self.assertEqual(time_stretch.sound_filters(1.5, "rubberband"), ["rubberband=tempo=1.5"])
        self.assertEqual(time_stretch.sound_filters(1.5, "pitch"), ["asetrate=72000", "aresample=48000"])
        self.assertEqual(time_stretch.sound_filters(0.5, "pitch", 44100), ["asetrate=22050", "aresample=44100"])
        with self.assertRaises(ValueError):
            time_stretch.sound_filters(2.0, "tape")
        with self.assertRaises(ValueError):
            time_stretch.sound_filters(0, "atempo")

    def test_picture_chains_per_engine(self):
        self.assertEqual(time_stretch.picture_filters(2.0, "frames", 10), ["setpts=PTS/2.0"])
        self.assertEqual(time_stretch.picture_filters(0.5, "frames", 10), ["setpts=PTS/0.5"])
        self.assertEqual(time_stretch.picture_filters(0.5, "blend", 10), ["setpts=PTS/0.5", "framerate=fps=10"])
        self.assertEqual(time_stretch.picture_filters(2.0, "blend", 10), ["setpts=PTS/2.0"], "Fast motion drops frames")
        self.assertEqual(time_stretch.picture_filters(0.5, "motion", 10), ["setpts=PTS/0.5", MINTERPOLATE])
        self.assertEqual(time_stretch.picture_filters(0.5, "motion", 10, live=True), ["setpts=PTS/0.5"],
                         "Live playback keeps frames in place of motion")
        self.assertEqual(time_stretch.picture_filters(0.5, "blend", 10, live=True),
                         ["setpts=PTS/0.5", "framerate=fps=10"], "Blend is cheap enough to play live")
        self.assertEqual(time_stretch.picture_filters(0.5, "flow", 10), ["setpts=PTS/0.5", MINTERPOLATE],
                         "A clip's speed_interpolation names are accepted")
        self.assertEqual(time_stretch.picture_filters(0.5, "sampling", 10), ["setpts=PTS/0.5"])
        self.assertEqual(time_stretch.picture_filters(1.0, "motion", 10), [])
        with self.assertRaises(ValueError):
            time_stretch.picture_filters(0.5, "cubic", 10)
        self.assertEqual(time_stretch.between_frames_filter("sampling", 30), "fps=30")
        self.assertEqual(time_stretch.between_frames_filter("blend", 30), "framerate=fps=30")
        self.assertTrue(time_stretch.between_frames_filter("flow", "30000/1001")
                        .startswith("minterpolate=fps=30000/1001:"))
        self.assertEqual(engine.speed_interpolation_filter("blend", 25), "framerate=fps=25", "media_engine delegates")

    def test_clip_engines_and_the_app_default(self):
        clip = Clip("c", "s", "v1", 0, 0, 1000, speed=0.5, speed_interpolation="flow")
        self.assertEqual(time_stretch.picture_engine_of(clip), "motion")
        self.assertEqual(time_stretch.picture_chain(clip, 0.5, 10), f"setpts=PTS/0.5,{MINTERPOLATE},")
        self.assertEqual(time_stretch.picture_chain(clip, 0.5, 10, live=True), "setpts=PTS/0.5,")
        self.assertEqual(time_stretch.picture_chain(clip, 1.0, 10), "")
        self.assertEqual(time_stretch.sound_engine_of(clip), "atempo", "The default engine")
        self.assertEqual(time_stretch.default_sound_engine(), "atempo")
        time_stretch.set_default_sound_engine("pitch")
        self.assertEqual(os.environ[time_stretch.SOUND_ENV], "pitch")
        self.assertEqual(time_stretch.sound_engine_of(clip), "pitch")
        self.assertEqual(time_stretch.sound_chain(clip, 0.5), ["asetrate=24000", "aresample=48000"])
        clip.speed_sound = "atempo"  # A clip's own field wins once project.py carries it.
        self.assertEqual(time_stretch.sound_engine_of(clip), "atempo")
        clip.speed_sound = "rubberband"
        saved = time_stretch._RUBBERBAND
        try:
            time_stretch._RUBBERBAND = False
            self.assertEqual(time_stretch.sound_engine_of(clip), "atempo", "No rubberband filter: atempo stands in")
            self.assertEqual(time_stretch.available_sound_engines(), ("atempo", "pitch"))
            time_stretch._RUBBERBAND = True
            self.assertEqual(time_stretch.sound_engine_of(clip), "rubberband")
            self.assertEqual(time_stretch.sound_chain(clip, 0.5), ["rubberband=tempo=0.5"])
            self.assertEqual(time_stretch.available_sound_engines(), ("atempo", "rubberband", "pitch"))
            both = time_stretch.chains(clip, 0.5, 10)
            self.assertEqual((both["picture_engine"], both["sound_engine"]), ("motion", "rubberband"))
        finally:
            time_stretch._RUBBERBAND = saved
        time_stretch.set_default_sound_engine("atempo")
        self.assertNotIn(time_stretch.SOUND_ENV, os.environ, "atempo clears the choice")
        with self.assertRaises(ValueError):
            time_stretch.set_default_sound_engine("tape")
        os.environ[time_stretch.SOUND_ENV] = "tape"
        self.assertEqual(time_stretch.default_sound_engine(), "atempo", "An unknown name in the environment is ignored")

    def test_conform_ratio(self):
        from fractions import Fraction
        self.assertEqual(time_stretch.conform_ratio(23.976, 24), 1.001)
        self.assertEqual(time_stretch.conform_ratio(29.97, Fraction(30000, 1001)), 1.0)
        self.assertEqual(time_stretch.conform_ratio(25, 30), 1.2)
        self.assertEqual(time_stretch.conform_ratio(30, 25), 0.8333)
        self.assertEqual(time_stretch.conform_ratio(60, 30), 0.5)


class QuietPartsTests(unittest.TestCase):
    """The basic fixture (no media files): a 60 s talk, a music file, a title; v1a 0-10 s, v1b 10-20 s."""

    def test_pauses_sped_up_speech_untouched_one_undo(self):
        editor, refs = basic()
        before = clone_data(editor.project)
        depth = len(editor._undo)
        saved = editor.speed_up_ranges([[1000, 1500], [6000, 6400]], 2.0)
        self.assertEqual(saved, 450, "500 ms and 400 ms at 2x save 250 + 200 ms")
        self.assertEqual(len(editor._undo), depth + 1, "One undo")
        project = editor.project
        v1 = sorted((c for c in project.clips if c.track_id == "v1"), key=lambda c: c.start_ms)
        self.assertEqual([(c.start_ms, c.end_ms, c.in_ms, c.out_ms, c.speed) for c in v1],
                         [(0, 1000, 0, 1000, 1.0), (1000, 1250, 1000, 1500, 2.0), (1250, 5750, 1500, 6000, 1.0),
                          (5750, 5950, 6000, 6400, 2.0), (5950, 9550, 6400, 10000, 1.0),
                          (9550, 19550, 20000, 30000, 1.0)],
                         "Speech pieces untouched, the pauses at 2x, the rest moved up")
        self.assertEqual(v1[0].id, refs["v1a"], "The part before keeps the clip's id")
        self.assertEqual(v1[5].id, refs["v1b"], "A clip after the ranges keeps its id and moves up")
        self.assertEqual([c.speed_interpolation for c in v1[1:4:2]], ["sampling", "sampling"])
        self.assertEqual([c.effects[0].kind for c in v1[:5]], ["color"] * 5, "Effects travel with the pieces")
        self.assertEqual(v1[1].effect_offset_ms, 1000)
        self.assertEqual(v1[4].effect_offset_ms, 6400)
        a1 = sorted((c for c in project.clips if c.track_id == "a1"), key=lambda c: c.start_ms)
        self.assertEqual([(c.start_ms, c.end_ms, c.in_ms, c.speed) for c in a1],
                         [(0, 1000, 0, 1.0), (1000, 1250, 1000, 2.0), (1250, 5750, 1500, 1.0), (5750, 5950, 6000, 2.0),
                          (5950, 19550, 6400, 1.0)], "The music stays in sync")
        title = project.clip(refs["title"])
        self.assertEqual((title.start_ms, title.duration_ms, title.speed), (0, 4750, 1.0),
                         "A title keeps one clip and loses the saved time")
        self.assertEqual(project.markers[0].position_ms, 4750)
        self.assertEqual(project.duration_ms, 20000 - 450)
        editor.undo()
        self.assertEqual(editor.project, before, "Undo restores the project exactly")
        editor.redo()
        self.assertEqual(editor.project.duration_ms, 20000 - 450)

    def test_a_range_across_a_cut_and_a_whole_clip_inside(self):
        editor, refs = basic()
        saved = editor.speed_up_ranges([[9800, 10200]], 4.0)
        self.assertEqual(saved, 300)
        v1 = sorted((c for c in editor.project.clips if c.track_id == "v1"), key=lambda c: c.start_ms)
        self.assertEqual([(c.start_ms, c.end_ms, c.in_ms, c.out_ms, c.speed) for c in v1],
                         [(0, 9800, 0, 9800, 1.0), (9800, 9850, 9800, 10000, 4.0), (9850, 9900, 20000, 20200, 4.0),
                          (9900, 19700, 20200, 30000, 1.0)], "Both clips at the cut get their fast part")
        self.assertEqual(v1[2].id, refs["v1b"], "A clip that begins inside the range keeps its id")
        whole, refs2 = basic()
        whole.speed_up_ranges([[0, 5000]], 4.0)  # The title (0-5 s) lies entirely inside.
        title = whole.project.clip(refs2["title"])
        self.assertEqual((title.start_ms, title.duration_ms), (0, 1250))
        first = min((c for c in whole.project.clips if c.track_id == "v1"), key=lambda c: c.start_ms)
        self.assertEqual((first.id, first.start_ms, first.duration_ms, first.speed), (refs2["v1a"], 0, 1250, 4.0))

    def test_refusals_change_nothing(self):
        editor, refs = basic()
        before = clone_data(editor.project)
        for ranges, speed in (([], 2.0), ([[1000, 500]], 2.0), ([[1000, 1500], [1200, 1600]], 2.0), ([[-1, 500]], 2.0),
                              ([[1000, 1500]], 1.0), ([[1000, 1500]], 8.0), ([[1000, 1500]], "fast"),
                              ([[1000, 1500]], True), ([["a", "b"]], 2.0)):
            with self.subTest(ranges=ranges, speed=speed), self.assertRaises(ValueError):
                editor.speed_up_ranges(ranges, speed)
        self.assertEqual(editor.project, before)
        locked, _refs = basic()
        next(track for track in locked.project.tracks if track.id == "a1").locked = True
        with self.assertRaisesRegex(ValueError, "locked"):
            locked.speed_up_ranges([[1000, 1500]], 2.0)
        sped, refs3 = basic()
        sped.set_clip_speed(refs3["v1b"], 2.0)
        with self.assertRaisesRegex(ValueError, "already plays"):
            sped.speed_up_ranges([[12000, 12500]], 2.0)

    def test_the_command_is_registered_for_models_and_the_quiet_parts_keep_the_handles(self):
        import command_layer
        spec = command_layer.get("timeline.speed_up_many")
        self.assertEqual(spec.method, "speed_up_ranges")
        self.assertIn("clean talk", spec.goals)
        editor, refs = basic()
        result = command_layer.run(editor, "timeline.speed_up_many", {"ranges": [[2000, 3000]], "speed": 4.0})
        self.assertEqual(result, 750)
        self.assertEqual(editor.command_history[-1].id, "timeline.speed_up_many")
        with self.assertRaisesRegex(command_layer.CommandError, "at most 4"):
            command_layer.run(editor, "timeline.speed_up_many", {"ranges": [[5000, 6000]], "speed": 6.0})
        # The ranges come straight from find_pauses, which already keeps the handles around speech: the speech
        # pieces end exactly at the range edges.
        pieces = sorted((c for c in editor.project.clips if c.track_id == "v1"), key=lambda c: c.start_ms)
        self.assertEqual((pieces[0].end_ms, pieces[1].start_ms, pieces[1].end_ms, pieces[2].in_ms),
                         (2000, 2000, 2250, 3000))

    def test_rate_conform(self):
        editor, refs = basic()  # The talk file is 30 fps in a 30 fps sequence.
        with self.assertRaisesRegex(ValueError, "already runs"):
            editor.conform_clip_rate(refs["v1b"])
        with self.assertRaises(ValueError):
            editor.conform_clip_rate(refs["a1clip"])  # Sound only.
        with self.assertRaises(ValueError):
            editor.conform_clip_rate(refs["title"])
        editor.set_sequence_settings(width=1920, height=1080, fps=25)
        depth = len(editor._undo)
        self.assertEqual(editor.conform_clip_rate(refs["v1b"]), 0.8333)
        clip = editor.project.clip(refs["v1b"])
        self.assertEqual((clip.speed, clip.duration_ms, clip.in_ms), (0.8333, 12000, 20000))
        self.assertLessEqual(clip.out_ms, 30000)
        self.assertEqual(len(editor._undo), depth + 1)
        with self.assertRaisesRegex(ValueError, "Reset"):
            editor.conform_clip_rate(refs["v1b"])
        editor.undo()
        restored = editor.project.clip(refs["v1b"])
        self.assertEqual((restored.speed, restored.duration_ms), (1.0, 10000))
        film, refs2 = basic()
        film.project.source(refs2["talk"]).fps = 23.976
        film.set_sequence_settings(width=1920, height=1080, fps=24)
        self.assertEqual(film.conform_clip_rate(refs2["v1b"]), 1.001)
        self.assertEqual(film.project.clip(refs2["v1b"]).duration_ms, 9990)
        far, refs3 = basic()
        far.project.source(refs3["talk"]).fps = 2.0
        with self.assertRaisesRegex(ValueError, "outside"):
            far.conform_clip_rate(refs3["v1b"])
        unknown, refs4 = basic()
        unknown.project.source(refs4["talk"]).fps = 0.0
        with self.assertRaisesRegex(ValueError, "does not know"):
            unknown.conform_clip_rate(refs4["v1b"])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg needed")
class RenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-stretch-")
        cls.root = Path(cls.directory.name)
        cls.square = cls.root / "square.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-filter_complex", FIXTURE_GRAPH,
                        "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p", str(cls.square)],
                       check=True, capture_output=True, timeout=60, **engine._process_options())
        cls.tone = cls.root / "tone.wav"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "sine=frequency=440:sample_rate=48000:duration=4", str(cls.tone)],
                       check=True, capture_output=True, timeout=60, **engine._process_options())
        cls.saved_env = os.environ.pop(time_stretch.SOUND_ENV, None)

    @classmethod
    def tearDownClass(cls):
        os.environ.pop(time_stretch.SOUND_ENV, None)
        if cls.saved_env is not None:
            os.environ[time_stretch.SOUND_ENV] = cls.saved_env
        cls.directory.cleanup()

    def square_project(self, speed, interpolation):
        project = Project.new()
        project.width, project.height, project.fps = 320, 180, 10
        editor = Editor(project)
        source_id = editor.add_source(engine.probe_media(self.square))
        clip_id = editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=2000)
        editor.set_clip_speed(clip_id, speed, interpolation)
        return editor.project, clip_id

    def frame(self, movie, index):
        path = self.root / f"{movie.stem}-{index}.png"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-i", str(movie), "-vf",
                        f"select=eq(n\\,{index})", "-frames:v", "1", str(path)], check=True, capture_output=True,
                       timeout=60, **engine._process_options())
        return path

    def test_each_picture_engine_renders_the_right_frames(self):
        for picture, interpolation in (("frames", "sampling"), ("blend", "blend"), ("motion", "flow")):
            for speed in (0.5, 2.0):
                with self.subTest(engine=picture, speed=speed):
                    project, _clip_id = self.square_project(speed, interpolation)
                    graph = engine._build_graph(project, 320, 180)[1]
                    expected_chain = ",".join(time_stretch.picture_filters(speed, picture, 10)) + ","
                    self.assertIn(expected_chain, graph)
                    movie = self.root / f"{picture}-{speed}.nut"
                    engine.render_project(project, movie, intermediate=True)
                    frames, seconds = probe_frames(movie)
                    self.assertEqual(frames, round(20 / speed), "Frame count follows the speed")
                    self.assertAlmostEqual(seconds, 2.0 / speed, delta=0.05)
                    edges = [left_edge(self.frame(movie, index)) for index in range(4)]
                    if speed == 2.0 or picture == "frames":
                        # Timeline frame n shows source frame int(n x speed): the square 10 px further per source frame.
                        self.assertEqual(edges, [40 + 10 * int(index * speed) for index in range(4)], picture)
                    else:
                        # Slow motion with frames in between: the source frames stay where they are and the invented
                        # frames lie between their neighbours.
                        self.assertEqual((edges[0], edges[2]), (40, 50), (picture, edges))
                        self.assertTrue(38 <= edges[1] <= 52 and 48 <= edges[3] <= 62, (picture, edges))
                    paused = engine.render_frame(project, 100, self.root / f"{picture}-{speed}-paused.png",
                                                 overwrite=True)
                    self.assertLessEqual(abs(left_edge(paused) - edges[1]), 1, "The paused frame is the export's frame")

    def test_sound_length_per_engine_within_one_frame(self):
        for sound in time_stretch.SOUND_ENGINES:
            for speed in (2.0, 0.5, 3.0, 0.25):
                with self.subTest(engine=sound, speed=speed):
                    if sound == "rubberband" and not time_stretch.has_rubberband():
                        self.skipTest("This FFmpeg has no rubberband filter")
                    counts = {}
                    for padded in (False, True):  # The bare engine, then the chain as media_engine uses it.
                        raw = self.root / f"{sound}-{speed}-{padded}.raw"
                        chain = time_stretch.sound_filters(speed, sound, duration=4 / speed if padded else None)
                        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                                        "sine=frequency=440:sample_rate=48000:duration=4", "-af", ",".join(chain),
                                        "-f", "s16le", str(raw)], check=True, capture_output=True, timeout=120,
                                       **engine._process_options())
                        counts[padded] = raw.stat().st_size // 2
                    expected = 4 * 48000 / speed
                    self.assertLessEqual(abs(counts[False] - expected), 2 * ONE_FRAME_SAMPLES,
                                         ("The bare engine's tail loss stays small", sound, speed, counts))
                    self.assertLessEqual(abs(counts[True] - expected), ONE_FRAME_SAMPLES, (sound, speed, counts))

    def test_media_engine_renders_each_sound_engine(self):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        editor = Editor(project)
        source_id = editor.add_source(engine.probe_media(self.tone))
        clip_id = editor.add_clip(source_id, "a1", start_ms=0, in_ms=0, duration_ms=4000)
        editor.set_clip_speed(clip_id, 2.0)
        self.assertEqual(editor.project.clip(clip_id).duration_ms, 2000)
        expected = {"atempo": "atempo=2.0,apad=whole_dur=2.000,atrim=duration=2.000,",
                    "pitch": "asetrate=96000,aresample=48000,apad=whole_dur=2.000,atrim=duration=2.000,",
                    "rubberband": "rubberband=tempo=2.0,apad=whole_dur=2.000,atrim=duration=2.000,"}
        for sound in time_stretch.available_sound_engines():
            with self.subTest(engine=sound):
                time_stretch.set_default_sound_engine(sound)
                try:
                    graph = engine._build_graph(editor.project, 64, 36)[1]
                    self.assertIn(expected[sound], graph)
                    wav = engine.render_project(editor.project, self.root / f"mix-{sound}.wav", picture=False,
                                                audio_codec="wav")
                    self.assertAlmostEqual(probe_seconds(wav), 2.0, delta=1 / 30, msg=sound)
                finally:
                    time_stretch.set_default_sound_engine("atempo")

    def test_speed_up_quiet_parts_on_a_talk_with_known_pauses(self):
        from pause_cleanup import find_pauses
        speech = "if(between(t,1,2)+between(t,3,3.3),0,0.5*sin(2*PI*440*t))"  # Silence 1-2 s, a short gap at 3 s.
        talk, music = self.root / "talk.mov", self.root / "music.wav"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "color=c=gray:s=32x18:r=30:d=4.3",
                        "-f", "lavfi", "-i", f"aevalsrc='{speech}':s=48000:d=4.3", "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", str(talk)],
                       check=True, capture_output=True, timeout=60, **engine._process_options())
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "sine=frequency=300:sample_rate=48000:duration=6", str(music)],
                       check=True, capture_output=True, timeout=60, **engine._process_options())
        project = Project.new()
        project.width, project.height, project.fps = 32, 18, 30
        project.sources = [engine.probe_media(talk), engine.probe_media(music)]
        project.clips = [Clip("talk", project.sources[0].id, "v1", 0, 0, 4300),
                         Clip("music", project.sources[1].id, "a1", 0, 0, 4300)]
        editor = Editor(project)
        ranges = find_pauses(editor.project, "talk")
        self.assertEqual(len(ranges), 1, ranges)
        (start, end), = ranges
        self.assertLessEqual(abs(start - 1120), 30, "120 ms kept after speech")
        self.assertLessEqual(abs(end - 1800), 30, "200 ms kept before speech")
        before = clone_data(editor.project)
        depth = len(editor._undo)
        saved = editor.speed_up_ranges(ranges, 4.0)
        length = end - start
        self.assertEqual(saved, length - round(length / 4))
        self.assertEqual(len(editor._undo), depth + 1, "One undo")
        fast_end = start + round(length / 4)
        for track in ("v1", "a1"):
            pieces = sorted((c for c in editor.project.clips if c.track_id == track), key=lambda c: c.start_ms)
            self.assertEqual([(c.start_ms, c.end_ms, c.in_ms, c.speed) for c in pieces],
                             [(0, start, 0, 1.0), (start, fast_end, start, 4.0), (fast_end, 4300 - saved, end, 1.0)],
                             track)
        self.assertEqual(editor.project.duration_ms, 4300 - saved)
        graph = engine._build_graph(editor.project, 32, 18)[1]
        self.assertIn("atempo=2.0,atempo=2.0,", graph, "4x sound in two chained stages")
        self.assertIn("setpts=PTS/4.0,", graph)
        still = engine.render_frame(editor.project, start + 50, self.root / "fast-part.png", overwrite=True)
        self.assertTrue(Path(still).is_file(), "A paused frame inside the fast part renders")
        editor.undo()
        self.assertEqual(editor.project, before)


class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        # The window's log file may still be open at cleanup (its handler closes with the window's garbage).
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-stretch-dialog-", ignore_cleanup_errors=True)
        cls.root = Path(cls.directory.name)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def test_dialog_speeds_up_ticked_pauses_in_one_undo(self):
        import main_window
        import pause_cleanup
        from speech_map import Pauses
        window = main_window.MainWindow(data_dir=self.root / "app", offer_recovery=False)
        original_exec, original_find = QDialog.exec, pause_cleanup.find_pauses
        saved_env = os.environ.pop(time_stretch.SOUND_ENV, None)
        try:
            self.assertIn("Speed Up Quiet Parts...", [action.text() for action in menu_actions(window.menuBar())])
            editor, refs = basic()
            window.editor = editor
            window._selected_clip = lambda: window.editor.project.clip(refs["v1a"])
            window._start_job = lambda work, done, label, kind: done(work(None, None))
            pause_cleanup.find_pauses = lambda project, clip_id, **kwargs: Pauses(
                [(1000, 1500), (6000, 6400)], ["Quiet for 0.5 s.", "Quiet for 0.4 s."], "speech map")
            QDialog.exec = lambda dialog: QDialog.DialogCode.Rejected
            window.speed_up_quiet_parts_dialog()
            self.assertEqual(window.editor.project.duration_ms, 20000, "Cancel changes nothing")
            self.assertIn("Nothing was changed", window.statusBar().currentMessage())

            def accept(dialog):
                _dialog, listing, spin, combo = window._quiet_parts_dialog
                self.assertEqual(listing.count(), 2)
                self.assertIn("Quiet for 0.5 s.", listing.item(0).text(), "Each pause says why it was found")
                self.assertEqual(spin.value(), 4.0)
                self.assertEqual(combo.currentData(), "atempo")
                listing.item(1).setCheckState(Qt.CheckState.Unchecked)
                spin.setValue(2.0)
                combo.setCurrentIndex(combo.findData("pitch"))
                return QDialog.DialogCode.Accepted
            QDialog.exec = accept
            depth = len(window.editor._undo)
            window.speed_up_quiet_parts_dialog()
            self.assertEqual(window.editor.project.duration_ms, 20000 - 250, "Only the ticked pause, at 2x")
            self.assertEqual(len(window.editor._undo), depth + 1)
            self.assertIn("Sped up 1 pauses 2x", window.statusBar().currentMessage())
            self.assertIn("One undo", window.statusBar().currentMessage())
            self.assertEqual(time_stretch.default_sound_engine(), "pitch", "The dialog's sound engine is kept")
            self.assertIn("asetrate=96000,aresample=48000,", engine._build_graph(window.editor.project, 64, 36)[1])
            window.editor.undo()
            self.assertEqual(window.editor.project.duration_ms, 20000)
            window._selected_clip = lambda: None
            window.speed_up_quiet_parts_dialog()
            self.assertIn("Select a talking clip", window.statusBar().currentMessage())
        finally:
            QDialog.exec, pause_cleanup.find_pauses = original_exec, original_find
            os.environ.pop(time_stretch.SOUND_ENV, None)
            if saved_env is not None:
                os.environ[time_stretch.SOUND_ENV] = saved_env
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
