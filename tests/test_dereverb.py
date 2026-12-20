"""Reduce echo (de-reverb): WPE in dereverb.py (Phase E wave 3 batch Q; the combined report's rank 24).

Synthetic sound made here (no network, no model): a dry harmonic voice - notes of 150-210 Hz with six harmonics
whose pitch glides, 0.5 s each with 1 s between them - convolved with a decaying impulse response: the direct sound
and a train of echoes every 60 ms, each 0.7 times the one before (about -3 dB per echo, a hall's repeated echo).

Measured: the energy 50-500 ms after each note ends (the reverb tail) drops by at least LATE_DROP_DB at medium
(about 45 dB measured on this PC), strong takes out at least as much as light, while the first 50 ms of each note
(the direct sound, before the first echo arrives) changes by less than DIRECT_KEEP_DB. The length is identical to
the sample - in memory, in pieces with crossfades, and in the WAV rendered from a clip's range. A cancel stops the render and
leaves no file. A clip holding protected recitation (or the Recitation profile) is refused without the owner's
explicit choice, by the render, by the editor command and by the Sound panel; with the choice it works. The editor
command audio.dereverb switches the sound in ONE undo: an audio clip plays the new file from 0, a video clip's sound
moves to a new audio clip.

What WPE does NOT do well (measured while building, so the owner knows): on a purely diffuse noise-like tail
(exponentially decaying white noise, RT60 0.8 s, as the impulse response) one channel of WPE took the tail down by
only 1-1.5 dB;
it works on echoes with structure, as halls with parallel walls and domes have. A real Bayan recording decides.
"""

import os
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import command_catalog
import command_layer
import dereverb
import media_engine as engine
from project import Editor, Project, Source
from sound_panel import DereverbDialog, SoundPanel

RATE = 48000
NOTES = ((0.3, 0.8, 150), (1.8, 2.3, 190), (3.3, 3.8, 170), (4.6, 5.1, 210))
LATE_DROP_DB = 10.0
DIRECT_KEEP_DB = 1.0


def dry_voice(seconds=6.0):
    t = np.arange(int(seconds * RATE)) / RATE
    dry = np.zeros_like(t)
    for start, end, pitch in NOTES:
        inside = (t >= start) & (t < end)
        local = t[inside] - start
        envelope = np.ones(inside.sum())
        ramp = int(0.01 * RATE)
        envelope[:ramp], envelope[-ramp:] = np.linspace(0, 1, ramp), np.linspace(1, 0, ramp)
        phase = 2 * np.pi * np.cumsum(pitch * (1 + 0.3 * np.sin(2 * np.pi * 3 * local) + 0.4 * local)) / RATE
        voice = sum(amp * np.sin(k * phase) for k, amp in ((1, 1), (2, .5), (3, .35), (4, .25), (6, .15), (9, .1)))
        dry[inside] = 0.2 * voice * envelope
    return dry


def echoing(dry):
    """The dry voice through a decaying impulse response: echoes every 60 ms, each 0.7 times the one before."""
    length = int(0.96 * RATE)
    response = np.zeros(length)
    step = int(0.06 * RATE)
    for number in range(length // step):
        response[number * step] = 0.7 ** number
    wet = np.convolve(dry, response)[:len(dry)]
    wet += 1e-4 * np.random.default_rng(3).standard_normal(len(wet))
    return wet * (0.3 / np.max(np.abs(wet)))


def late_energy(samples):
    return sum(float(np.sum(samples[int((end + 0.05) * RATE):int((end + 0.5) * RATE)] ** 2))
               for _start, end, _pitch in NOTES)


def direct_energy(samples):
    return sum(float(np.sum(samples[int((start + 0.005) * RATE):int((start + 0.055) * RATE)] ** 2))
               for start, _end, _pitch in NOTES)


def db(after, before):
    return 10 * np.log10(after / before)


def write_wav(path, samples):
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(RATE)
        output.writeframes(np.clip(np.round(samples * 32767), -32768, 32767).astype("<i2").tobytes())
    return Path(path)


def read_wav(path):
    with wave.open(str(path), "rb") as handle:
        frames = handle.readframes(handle.getnframes())
        channels = handle.getnchannels()
    return np.frombuffer(frames, dtype="<i2").reshape(-1, channels).astype(np.float64) / 32768.0


class MethodTests(unittest.TestCase):
    """In memory: the measured drop of the late reverb, the direct sound kept, the length kept."""

    @classmethod
    def setUpClass(cls):
        cls.wet = echoing(dry_voice())
        cls.results = {strength: dereverb.dereverb_samples(cls.wet, strength) for strength in dereverb.STRENGTHS}

    def test_the_late_reverb_drops_and_the_direct_sound_stays(self):
        out = self.results["medium"]
        self.assertEqual(len(out), len(self.wet))
        late = db(late_energy(out), late_energy(self.wet))
        direct = db(direct_energy(out), direct_energy(self.wet))
        self.assertLess(late, -LATE_DROP_DB, f"The tail after each note: {late:.1f} dB")
        self.assertLess(abs(direct), DIRECT_KEEP_DB, f"The first 50 ms of each note: {direct:.1f} dB")

    def test_strong_takes_out_at_least_as_much_as_light(self):
        light = late_energy(self.results["light"])
        strong = late_energy(self.results["strong"])
        self.assertLessEqual(strong, light * 1.05)
        self.assertLess(db(late_energy(self.results["light"]), late_energy(self.wet)), -LATE_DROP_DB)

    def test_pieces_with_crossfades_keep_the_length_and_the_effect(self):
        stereo = np.stack([self.wet, self.wet * 0.5], axis=1)
        out = dereverb.dereverb_samples(stereo, "medium", segment_s=1.5)
        self.assertEqual(out.shape, stereo.shape)
        self.assertLess(db(late_energy(out[:, 0]), late_energy(self.wet)), -LATE_DROP_DB)
        self.assertTrue(np.all(np.isfinite(out)))
        odd = dereverb.dereverb_samples(self.wet[:123457], "light", segment_s=0.7)
        self.assertEqual(len(odd), 123457)

    def test_cancel_stops_between_pieces(self):
        cancel = threading.Event()
        seen = []

        def progress(percent):
            seen.append(percent)
            cancel.set()
        with self.assertRaises(engine.RenderCancelled):
            dereverb.dereverb_samples(self.wet, "light", segment_s=1.0, cancel_event=cancel, progress=progress)
        self.assertEqual(len(seen), 1, "It stopped after the first piece")

    def test_the_time_per_minute_is_measured(self):
        seconds = dereverb.seconds_per_minute("light")
        self.assertGreater(seconds, 0)
        self.assertIn("per minute of sound", dereverb.speed_line("light"))


class ClipTests(unittest.TestCase):
    """A clip's range rendered to a WAV next to the media; the recitation rule; the editor command."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()
        cls.root = Path(tempfile.mkdtemp(prefix="cutroom-dereverb-"))
        cls.media = cls.root / "media"
        cls.media.mkdir()
        cls.wet = echoing(dry_voice())
        cls.path = write_wav(cls.media / "bayan.wav", cls.wet)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def editor(self, protected=(), profile=None):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 10
        editor = Editor(project)
        source = editor.add_source(engine.probe_media(self.path))
        editor.set_source_sound_type([source], "dialogue")
        if protected:
            editor.set_source_protected_ranges(source, [list(protected)])
        clip_id = editor.add_clip(source, "a1", start_ms=1000, in_ms=500, duration_ms=4100)
        if profile:
            editor.set_clip_audio_processing(clip_id, {"profile": profile})
        return Editor(editor.project), source, clip_id

    def output_folder(self, name):
        folder = self.root / name
        folder.mkdir(exist_ok=True)
        return folder

    def test_the_wav_holds_exactly_the_range_with_less_echo(self):
        editor, _source, clip_id = self.editor()
        path = dereverb.dereverb_clip_media(editor.project, clip_id, strength="medium")
        self.assertEqual(path.parent, self.media, "Next to the media")
        self.assertIn("de-reverb medium", path.name)
        out = read_wav(path)
        self.assertEqual(out.shape, (4100 * 48, 1), "Mono stays mono; exactly the range's samples")
        before = np.concatenate([np.zeros(int(0.5 * RATE)), out[:, 0]])  # Back on the file's own clock.
        original = np.round(self.wet * 32767) / 32768
        self.assertLess(db(late_energy(before), late_energy(original[:len(before)])), -LATE_DROP_DB)
        path.unlink()

    def test_a_cancel_leaves_no_file(self):
        editor, _source, clip_id = self.editor()
        folder = self.output_folder("cancelled")
        cancel = threading.Event()
        with self.assertRaises(engine.RenderCancelled):
            dereverb.dereverb_clip_media(editor.project, clip_id, folder, strength="light", segment_s=1.0,
                                         cancel_event=cancel, progress=lambda _percent: cancel.set())
        self.assertEqual(list(folder.iterdir()), [])

    def test_recitation_is_refused_without_the_owners_choice(self):
        for protected, profile in (((1000, 2000), None), ((), 1)):
            editor, _source, clip_id = self.editor(protected, profile)
            folder = self.output_folder(f"recitation-{bool(protected)}")
            with self.assertRaisesRegex(ValueError, "recitation"):
                dereverb.dereverb_clip_media(editor.project, clip_id, folder)
            self.assertEqual(list(folder.iterdir()), [])
            fake = Source("dry", str(self.path), "dry.wav", "Audio", 6000, False, True)
            with self.assertRaisesRegex(ValueError, "recitation"):
                editor.dereverb_clip_sound(clip_id, fake)
        editor, _source, clip_id = self.editor((1000, 2000))
        path = dereverb.dereverb_clip_media(editor.project, clip_id, self.output_folder("chosen"), strength="light",
                                            recitation_choice=True)
        self.assertEqual(read_wav(path).shape[0], 4100 * 48, "Timing never changes, recitation or not")
        clip = editor.project.clip(clip_id)
        timing = (clip.start_ms, clip.duration_ms, clip.speed)
        command_layer.run(editor, "audio.dereverb", {"clip_id": clip_id, "new_source": engine.probe_media(path),
                                                     "recitation_choice": True}, source_name="ui")
        clip = editor.project.clip(clip_id)
        self.assertEqual((clip.start_ms, clip.duration_ms, clip.speed), timing)

    def test_the_command_switches_an_audio_clip_in_one_undo(self):
        editor, source, clip_id = self.editor()
        path = dereverb.dereverb_clip_media(editor.project, clip_id, self.output_folder("audio"), strength="light")
        new = engine.probe_media(path)
        steps = len(editor._undo)
        result = command_layer.run(editor, "audio.dereverb", {"clip_id": clip_id, "new_source": new},
                                   source_name="ui")
        self.assertEqual(result, clip_id)
        self.assertEqual(len(editor._undo), steps + 1)
        clip = editor.project.clip(clip_id)
        self.assertEqual((clip.in_ms, clip.start_ms, clip.duration_ms), (0, 1000, 4100))
        self.assertEqual(editor.project.source(clip.source_id).path, new.path)
        self.assertIn(source, [item.id for item in editor.project.sources], "The original stays in the bin")
        editor.undo()
        clip = editor.project.clip(clip_id)
        self.assertEqual((clip.source_id, clip.in_ms), (source, 500))

    def test_the_command_moves_a_video_clips_sound_to_an_audio_clip(self):
        project = Project.new()
        editor = Editor(project)
        talk = editor.add_source(Source("talk", "C:/fixture/talk.mp4", "talk.mp4", "Video", 60000, True, True, 640,
                                        360, 30.0))
        clip_id = editor.add_clip(talk, "v1", start_ms=2000, in_ms=3000, duration_ms=5000)
        editor = Editor(editor.project)
        short = Source("short", "C:/fixture/short.wav", "short.wav", "Audio", 3000, False, True)
        with self.assertRaisesRegex(ValueError, "shorter"):
            editor.dereverb_clip_sound(clip_id, short)
        new = Source("dry", "C:/fixture/dry.wav", "dry.wav", "Audio", 5000, False, True)
        sound_id = editor.dereverb_clip_sound(clip_id, new)
        self.assertEqual(len(editor._undo), 1)
        picture, sound = editor.project.clip(clip_id), editor.project.clip(sound_id)
        self.assertFalse(picture.sound)
        self.assertEqual(editor.project.track(sound.track_id).kind, "Audio")
        self.assertEqual((sound.start_ms, sound.in_ms, sound.duration_ms), (2000, 0, 5000))
        with self.assertRaisesRegex(ValueError, "separated"):
            editor.dereverb_clip_sound(clip_id, new)

    def test_the_command_is_for_the_owner_only(self):
        spec = command_layer.get("audio.dereverb")
        self.assertEqual(spec.goals, (), "No goal tags: Auto Edit never offers it to a model")
        self.assertIn("recitation_choice", [param.name for param in spec.params])

    def test_the_panel_refuses_recitation_then_renders_with_the_choice(self):
        editor, _source, clip_id = self.editor((1000, 2000))
        panel = SoundPanel()
        sent = []
        panel.commandRequested.connect(lambda command_id, args: sent.append((command_id, args)))
        try:
            panel.show()
            panel.set_context(editor.project, [clip_id])
            self.assertTrue(panel.dereverb_button.isEnabled())
            self.assertFalse(panel.start_dereverb("light"))
            self.assertIsNone(panel.dereverb_job)
            self.assertIn("recitation", panel.message())
            self.assertTrue(panel.start_dereverb("light", True, folder=self.output_folder("panel")))
            self.assertFalse(panel.dereverb_button.isEnabled(), "One render at a time")
            for _turn in range(1500):
                if panel.dereverb_job is None:
                    break
                QTest.qWait(20)
            self.assertIsNone(panel.dereverb_job)
            self.assertEqual(len(sent), 1, panel.dereverb_note.text())
            command_id, args = sent[0]
            self.assertEqual(command_id, "audio.dereverb")
            self.assertTrue(args["recitation_choice"])
            command_layer.run(editor, command_id, args, source_name="ui")
            self.assertEqual(editor.project.clip(clip_id).in_ms, 0)
            panel.set_context(editor.project, [clip_id])
            self.assertIn("Echo reduced", panel.dereverb_note.text())
        finally:
            panel.close()
            panel.deleteLater()
            self.app.processEvents()

    def test_the_dialog_needs_the_tick_for_a_recitation(self):
        dialog = DereverbDialog(recitation=True)
        try:
            self.assertFalse(dialog.ok_button.isEnabled())
            self.assertFalse(dialog.recitation_choice())
            dialog.recitation_tick.setChecked(True)
            self.assertTrue(dialog.ok_button.isEnabled())
            self.assertTrue(dialog.recitation_choice())
            self.assertEqual(dialog.strength(), "medium")
            self.assertIn("per minute", dialog.speed_label.text())
        finally:
            dialog.deleteLater()
        plain = DereverbDialog(recitation=False)
        try:
            self.assertTrue(plain.ok_button.isEnabled())
            self.assertFalse(plain.recitation_choice())
        finally:
            plain.deleteLater()


if __name__ == "__main__":
    unittest.main()
