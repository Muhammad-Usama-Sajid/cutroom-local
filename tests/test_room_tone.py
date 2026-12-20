"""Room tone at cut pauses (pause_cleanup.py; Phase E wave 3 batch Q, the combined report's rank 24).

Synthetic sound made here (no network, no model): 8 s of a quiet noise bed (the room) with two stretches of a voiced,
gliding harmonic "voice" (0.5-2.5 s and 4.0-6.0 s). The room tone is learnt from the speech map's background
frames and rendered as a 20 s bed; removing the pause 2.7-3.8 s with room tone leaves NO dip at the join in the
rendered mix (every 5 ms window keeps at least half the bed's level and nothing is near digital silence for 1 ms),
while the same cut with only the usual fades (audio.cut_fades) dips far below the bed - the digital silence this
fixes. Also: the join arithmetic, the bed's even level, the tracks and fades the commands make (one undo), joins close
together share one clip, music keeps its cut, a protected range is still never cut, a recording whose background is
digital silence is refused in words, and the commands carry no goal tags (Auto Edit never offers them to a model).
"""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np

import command_catalog
import command_layer
from command_fixtures import basic
import media_engine as engine
import pause_cleanup
from pause_cleanup import (
    ROOM_TONE_BED_S, ROOM_TONE_FADE_MS, ROOM_TONE_TRACK, SILENT_ROOM, joins_after_extract, joins_after_speed_up,
    learn_room_tone, quiet_stretches, room_tone_bed, room_tone_default,
)
from project import Editor, Project, Source
import speech_map

RATE = 48000
VOICE = ((0.5, 2.5), (4.0, 6.0))


def talk(seconds=8.0, bed=0.003):
    rng = np.random.default_rng(11)
    t = np.arange(int(seconds * RATE)) / RATE
    sound = bed * rng.standard_normal(len(t))
    for start, end in VOICE:
        inside = (t >= start) & (t < end)
        local = t[inside] - start
        phase = 2 * np.pi * np.cumsum(140 * (1 + 0.25 * np.sin(2 * np.pi * 2.5 * local))) / RATE
        syllables = 0.55 + 0.45 * np.sin(2 * np.pi * 4 * local)
        sound[inside] += 0.15 * syllables * sum(a * np.sin(k * phase) for k, a in ((1, 1), (2, .6), (3, .4), (5, .2)))
    return sound


def write_wav(path, samples):
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(RATE)
        output.writeframes(np.clip(np.round(samples * 32767), -32768, 32767).astype("<i2").tobytes())
    return Path(path)


def decode(path):
    data = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(RATE),
                           "-f", "f32le", "-"], check=True, capture_output=True, timeout=120,
                          **engine._process_options()).stdout
    return np.frombuffer(data, dtype="<f4").astype(np.float64)


def rms(samples):
    return float(np.sqrt(np.mean(samples ** 2))) if len(samples) else 0.0


class ArithmeticTests(unittest.TestCase):
    def test_the_joins_after_a_cut_and_a_speed_up(self):
        self.assertEqual(joins_after_extract([[6000, 6400], [1000, 1500]]), [1000, 5500])
        self.assertEqual(joins_after_speed_up([[1000, 2000], [5000, 7000]], 4.0), [1000, 1250, 4250, 4750])

    def test_the_bed_keeps_an_even_level_without_dips(self):
        rng = np.random.default_rng(2)
        pieces = [0.01 * rng.standard_normal((int(RATE * length), 2)) + offset
                  for length, offset in ((0.4, 0.2), (0.25, -0.1), (0.7, 0.0))]
        bed = room_tone_bed(pieces)
        self.assertEqual(bed.shape, (ROOM_TONE_BED_S * RATE, 2))
        level = rms(bed[:, 0])
        windows = [rms(bed[start:start + RATE // 20, 0]) for start in range(0, len(bed) - RATE // 20, RATE // 20)]
        self.assertGreater(min(windows), level * 0.75, "No dip at a crossfade (equal power)")
        self.assertLess(max(windows), level * 1.3)
        self.assertLess(abs(float(bed.mean())), 1e-3, "The DC offsets are taken out")

    def test_quiet_stretches_leave_out_speech_short_runs_and_digital_silence(self):
        quiet, speech = speech_map.QUIET, speech_map.SPEECH
        classes = [speech] * 20 + [quiet] * 30 + [speech] * 10 + [quiet] * 5 + [speech] * 10 + [quiet] * 30
        levels = [-20.0] * 20 + [-60.0] * 30 + [-20.0] * 10 + [-60.0] * 5 + [-20.0] * 10 + [-120.0] * 30
        found = speech_map.SpeechMap(levels, [1e-6] * len(classes), classes, -60.0, -20.0)
        self.assertEqual(quiet_stretches(found), [(440, 960)], "Trimmed 40 ms each side; 100 ms and silence out")
        self.assertEqual(quiet_stretches(found, 1000), [])


class CommandTests(unittest.TestCase):
    """The commands on the basic fixture: V1 holds two talk clips meeting at 10 s; A1 holds music."""

    @classmethod
    def setUpClass(cls):
        command_catalog.install_commands()

    def setUp(self):
        self.editor, self.refs = basic()
        self.room = Source("tone", "C:/fixture/room tone.wav", "room tone.wav", "Audio", 20000, False, True)

    def test_fill_puts_a_faded_room_tone_clip_under_the_join_in_one_undo(self):
        editor = self.editor
        steps = len(editor._undo)
        filled = command_layer.run(editor, "audio.room_tone", {"new_source": self.room, "joins_ms": [10000]},
                                   source_name="ui")
        self.assertEqual(filled, 1)
        self.assertEqual(len(editor._undo), steps + 1)
        project = editor.project
        track = next(item for item in project.tracks if item.name == ROOM_TONE_TRACK)
        self.assertEqual(track.kind, "Audio")
        tones = [clip for clip in project.clips if clip.track_id == track.id]
        self.assertEqual(len(tones), 1)
        tone = tones[0]
        self.assertEqual((tone.start_ms, tone.duration_ms), (10000 - ROOM_TONE_FADE_MS, 2 * ROOM_TONE_FADE_MS))
        self.assertEqual((tone.audio_fade_in_ms, tone.audio_fade_out_ms), (ROOM_TONE_FADE_MS, ROOM_TONE_FADE_MS))
        self.assertEqual(project.source(tone.source_id).sound_type, "ambience")
        left, right = project.clip(self.refs["v1a"]), project.clip(self.refs["v1b"])
        self.assertEqual((left.audio_fade_out_ms, right.audio_fade_in_ms), (ROOM_TONE_FADE_MS, ROOM_TONE_FADE_MS))
        editor.undo()
        self.assertFalse(any(item.name == ROOM_TONE_TRACK for item in editor.project.tracks))
        with self.assertRaisesRegex(ValueError, "No sound cut"):
            editor.fill_room_tone(self.room, [5000])

    def test_remove_pauses_cuts_and_fills_in_one_undo_and_music_keeps_its_cut(self):
        editor = self.editor
        steps = len(editor._undo)
        removed = command_layer.run(editor, "timeline.remove_pauses",
                                    {"ranges": [[1000, 1500], [1530, 1560], [6000, 6400]], "room_tone": self.room},
                                    source_name="ui")
        self.assertEqual(removed, 930)
        self.assertEqual(len(editor._undo), steps + 1, "One undo for the cut and the room tone")
        project = editor.project
        track = next(item for item in project.tracks if item.name == ROOM_TONE_TRACK)
        tones = sorted((clip for clip in project.clips if clip.track_id == track.id), key=lambda clip: clip.start_ms)
        # Joins at 1000, 1030 (30 ms apart: one clip) and 5470.
        self.assertEqual([(clip.start_ms, clip.end_ms) for clip in tones], [(960, 1070), (5430, 5510)])
        self.assertNotEqual(tones[0].in_ms, tones[1].in_ms, "Each join plays another part of the bed")
        self.assertEqual((tones[0].audio_fade_in_ms, tones[0].audio_fade_out_ms), (40, 40))
        talk_clips = [clip for clip in project.clips if clip.track_id == "v1"]
        self.assertEqual(next(clip for clip in talk_clips if clip.end_ms == 1000).audio_fade_out_ms, 40)
        self.assertEqual(next(clip for clip in talk_clips if clip.start_ms == 5470).audio_fade_in_ms, 40)
        editor.undo()
        self.assertEqual(len(editor.project.clips), len(basic()[0].project.clips))

    def test_music_is_not_filled_and_a_protected_range_is_never_cut(self):
        editor = self.editor
        editor.set_source_sound_type([self.refs["talk"]], "dialogue")
        editor.set_source_sound_type([self.refs["music"]], "music")
        editor.remove_pauses([[1000, 1500]], room_tone=self.room)
        music = [clip for clip in editor.project.clips if clip.track_id == "a1"]
        self.assertTrue(all(not clip.audio_fade_in_ms and not clip.audio_fade_out_ms for clip in music))
        editor.set_source_protected_ranges(self.refs["talk"], [[2000, 4000]])
        with self.assertRaisesRegex(ValueError, "never cut"):
            editor.remove_pauses([[2500, 3000]], room_tone=self.room)

    def test_on_by_default_for_talks_only(self):
        editor = self.editor
        self.assertTrue(room_tone_default(editor.project, self.refs["v1a"]))
        editor.set_source_sound_type([self.refs["music"]], "music")
        self.assertFalse(room_tone_default(editor.project, self.refs["a1clip"]))

    def test_the_commands_are_for_the_owner_only(self):
        for command_id in ("timeline.remove_pauses", "audio.room_tone"):
            self.assertEqual(command_layer.get(command_id).goals, (), command_id)


class RenderedJoinTests(unittest.TestCase):
    """The real thing: learn the room tone of a recording, cut a pause, render the mix, look at the join."""

    @classmethod
    def setUpClass(cls):
        command_catalog.install_commands()
        cls.root = Path(tempfile.mkdtemp(prefix="cutroom-roomtone-"))
        speech_map.forget()
        cls.path = write_wav(cls.root / "talk.wav", talk())
        cls.silent = write_wav(cls.root / "silent.wav", talk(bed=0.0))

    @classmethod
    def tearDownClass(cls):
        speech_map.forget()
        shutil.rmtree(cls.root, ignore_errors=True)

    def editor(self, path):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 10
        editor = Editor(project)
        source = editor.add_source(engine.probe_media(path))
        editor.set_source_sound_type([source], "dialogue")
        clip_id = editor.add_clip(source, "a1", start_ms=0, in_ms=0, duration_ms=8000)
        return Editor(editor.project), clip_id

    def mix(self, editor, name):
        written = engine.render_project(editor.project, self.root / f"{name}.wav", picture=False, audio_codec="wav")
        return decode(written)

    def test_a_cut_pause_keeps_the_room_at_the_join(self):
        editor, clip_id = self.editor(self.path)
        tone_path = learn_room_tone(editor.project, clip_id, self.root / "tone")
        with wave.open(str(tone_path), "rb") as handle:
            self.assertEqual((handle.getframerate(), handle.getnframes()), (RATE, ROOM_TONE_BED_S * RATE))
        bed = decode(tone_path)
        self.assertAlmostEqual(rms(bed), 0.003, delta=0.0012, msg="The bed is the room's own level")
        room = engine.probe_media(tone_path)
        join = 2700
        command_layer.run(editor, "timeline.remove_pauses", {"ranges": [[join, 3800]], "room_tone": room},
                          source_name="ui")
        filled = self.mix(editor, "filled")

        plain, _clip = self.editor(self.path)
        plain.extract_ranges([[join, 3800]])
        plain.fade_audio_cuts(ROOM_TONE_FADE_MS)
        faded = self.mix(plain, "faded")

        reference = rms(filled[int(2.53 * RATE):int(2.65 * RATE)])  # The pause before the join: the room itself.
        self.assertGreater(reference, 0.001)

        def lowest(samples):
            first, last = int((join - 60) / 1000 * RATE), int((join + 60) / 1000 * RATE)
            return min(rms(samples[start:start + 240]) for start in range(first, last, 48))
        self.assertGreater(lowest(filled), 0.5 * reference, "No dip at the join with room tone")
        self.assertLess(lowest(faded), 0.3 * reference, "The fades alone dip towards digital silence")
        quiet = np.abs(filled[int(2.6 * RATE):int(2.8 * RATE)]) < 1e-4
        longest = max((len(run) for run in "".join("1" if flag else "0" for flag in quiet).split("0")), default=0)
        self.assertLess(longest, RATE // 1000, "Nothing near digital silence for 1 ms")
        self.assertAlmostEqual(len(filled) / RATE, 8.0 - 1.1, delta=0.05)

    def test_a_recording_with_a_silent_background_is_refused_in_words(self):
        editor, clip_id = self.editor(self.silent)
        with self.assertRaises(ValueError) as caught:
            learn_room_tone(editor.project, clip_id, self.root / "none")
        self.assertIn(str(caught.exception), (SILENT_ROOM, pause_cleanup.NO_ROOM_TONE))
        self.assertFalse((self.root / "none").exists() and any((self.root / "none").iterdir()))


if __name__ == "__main__":
    unittest.main()
