"""The mix's loudness for the Auto Edit checks is measured once per mix (audit item 9; vidu_window.measure_mix).

The loudness rule and the Audio member measure the mix by rendering the whole sound to a WAV; one Polish run asked
for the same mix up to 5 times (6 with the team). measure_mix now keeps each measurement by mix_digest: the
sound-only FFmpeg graph media_engine builds, the length and each media file's size and modification time. The same
mix (also a copy of the project) renders once; anything that changes the sound changes the digest and renders again;
a change to pictures, titles or markers does not; the kept values equal an uncached render exactly.

All sound is made here (tones written as WAV files).
"""

import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np

from effects import Graphic
import media_engine
from project import Editor, Project, clone_data
import vidu_window
from vidu_window import clear_mix_cache, measure_mix, mix_digest

HAS_FFMPEG = bool(shutil.which("ffmpeg"))


def write_tone(path: Path, *, frequency: float, level_db: float, seconds: float = 6.0, rate: int = 48000) -> Path:
    """A stereo 16-bit WAV: a tone at ``level_db`` dBFS that is quieter every other second (real gating work)."""
    t = np.arange(int(rate * seconds)) / rate
    level = 10 ** (level_db / 20) * np.where((t % 2) < 1, 1.0, 0.4)
    mono = np.sin(2 * np.pi * frequency * t) * level
    data = (np.clip(np.stack([mono, mono], axis=1), -1, 1) * 32767).round().astype("<i2")
    with wave.open(str(path), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(data.tobytes())
    return path


@unittest.skipUnless(HAS_FFMPEG, "FFmpeg is needed to render and measure the mix")
class MixMeasureCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-mix-cache-"))
        cls.talk_path = write_tone(cls.folder / "talk.wav", frequency=997, level_db=-20)
        cls.music_path = write_tone(cls.folder / "music.wav", frequency=440, level_db=-30)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.folder, ignore_errors=True)

    def setUp(self):
        clear_mix_cache()
        self.addCleanup(clear_mix_cache)
        self.editor = Editor(Project.new("Mix"))
        talk = self.editor.add_source(media_engine.probe_media(self.talk_path))
        music = self.editor.add_source(media_engine.probe_media(self.music_path))
        self.talk = self.editor.add_clip(talk, "a1", start_ms=0, in_ms=0, duration_ms=5000)
        self.music = self.editor.add_clip(music, "a2", start_ms=0, in_ms=0, duration_ms=5000)
        self.title = self.editor.add_graphic(Graphic(kind="text", text="Title"), "v1", 0, 2000, name="Title")

    def counted(self):
        return mock.patch.object(media_engine, "render_project", wraps=media_engine.render_project)

    # ------------------------------------------------------------------ renders
    def test_the_same_mix_measured_twice_renders_once(self):
        with self.counted() as render:
            first = measure_mix(self.editor.project)
            again = measure_mix(self.editor.project)
            copy = measure_mix(clone_data(self.editor.project))  # The runtime measures its copies of the project.
        self.assertIsNotNone(first)
        self.assertEqual(render.call_count, 1, "An unchanged mix is rendered once")
        self.assertEqual((again, copy), (first, first))

    def test_a_volume_change_renders_again_and_its_undo_does_not(self):
        with self.counted() as render:
            first = measure_mix(self.editor.project)
            self.editor.set_clip_audio(self.talk, gain_db=6.0)
            louder = measure_mix(self.editor.project)
            self.assertEqual(render.call_count, 2, "A volume change is a new mix")
            self.assertGreater(louder[0], first[0] + 3.0, "And it measures louder")
            self.editor.undo()
            self.assertEqual(measure_mix(self.editor.project), first)
            self.assertEqual(render.call_count, 2, "The Undo brings back a mix measured before")

    def test_a_change_to_the_pictures_or_titles_renders_nothing(self):
        with self.counted() as render:
            first = measure_mix(self.editor.project)
            self.editor.update_graphic(self.title, Graphic(kind="text", text="A new title", x=100))
            self.editor.add_marker(1000, "Chapter 1")
            self.assertEqual(measure_mix(self.editor.project), first)
        self.assertEqual(render.call_count, 1)

    def test_the_kept_values_equal_an_uncached_render(self):
        measured = measure_mix(self.editor.project)
        kept = measure_mix(self.editor.project)
        fresh = vidu_window._render_and_measure(self.editor.project)
        self.assertEqual(kept, fresh)
        self.assertEqual(measured, fresh)
        self.editor.set_track_state("a2", muted=True)
        self.assertEqual(measure_mix(self.editor.project), vidu_window._render_and_measure(self.editor.project))

    def test_a_failed_render_is_not_kept(self):
        with mock.patch.object(media_engine, "render_project", side_effect=media_engine.MediaError("disk full")):
            self.assertIsNone(measure_mix(self.editor.project))
        with self.counted() as render:
            self.assertIsNotNone(measure_mix(self.editor.project))
        self.assertEqual(render.call_count, 1, "A failure is tried again next time")

    def test_only_the_newest_mixes_are_kept(self):
        with mock.patch.object(vidu_window, "_render_and_measure", side_effect=lambda p: (-20.0, -3.0)) as measure:
            for step in range(vidu_window.MIX_CACHE_SIZE + 1):
                self.editor.set_clip_audio(self.talk, gain_db=-step * 0.5)
                measure_mix(self.editor.project)
            self.assertEqual(len(vidu_window._MIX_CACHE), vidu_window.MIX_CACHE_SIZE)
            measure_mix(self.editor.project)  # The newest: kept.
            self.assertEqual(measure.call_count, vidu_window.MIX_CACHE_SIZE + 1)
            self.editor.set_clip_audio(self.talk, gain_db=0.0)  # The oldest: forgotten.
            measure_mix(self.editor.project)
            self.assertEqual(measure.call_count, vidu_window.MIX_CACHE_SIZE + 2)

    # ------------------------------------------------------------------ the digest
    def test_everything_that_changes_the_sound_changes_the_digest(self):
        base = mix_digest(self.editor.project)
        self.assertIsNotNone(base)
        self.assertEqual(mix_digest(clone_data(self.editor.project)), base, "The same mix gives the same digest")
        talk, music = self.talk, self.music
        changes = {
            "clip gain": lambda e: e.set_clip_audio(talk, gain_db=-3.0),
            "fade in": lambda e: e.set_clip_audio(talk, fade_in_ms=500),
            "volume key": lambda e: e.set_volume_key(talk, 1000, -6.0),
            "clean-up": lambda e: e.set_clip_audio_processing(talk, {"highpass_hz": 120}),
            "track mute": lambda e: e.set_track_state("a2", muted=True),
            "track level": lambda e: e.set_track_state("a2", gain_db=-6.0),
            "track pan": lambda e: e.set_track_state("a1", pan=0.5),
            "ducking": lambda e: e.set_track_state("a2", duck_under="a1", duck_ratio=4.0),
            "range": lambda e: e.trim_clip(talk, 500, 5000),
            "switched off": lambda e: e.set_clips_enabled([music], False),
            "removed": lambda e: e.remove_clip(music),
        }
        for name, change in changes.items():
            with self.subTest(name):
                change(self.editor)
                self.assertNotEqual(mix_digest(self.editor.project), base, name)
                self.editor.undo()
                self.assertEqual(mix_digest(self.editor.project), base, f"{name}: undone")

    def test_a_changed_media_file_changes_the_digest(self):
        base = mix_digest(self.editor.project)
        stat = self.music_path.stat()
        try:
            write_tone(self.music_path, frequency=440, level_db=-10)
            os.utime(self.music_path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
            self.assertNotEqual(mix_digest(self.editor.project), base, "New sound in the same file")
        finally:
            write_tone(self.music_path, frequency=440, level_db=-30)
            os.utime(self.music_path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual(mix_digest(self.editor.project), base, "The file as it was")


if __name__ == "__main__":
    unittest.main()
