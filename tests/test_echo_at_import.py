"""Strong echo found at import (the owner's decision 48, 14 November 2026, question 144; R36): the echo measure in
dereverb.py (how long the room keeps ringing after the voice stops: RT60 from the falls of the sound's level) and
the window's question after an import - "Strong echo found in <name>. Reduce Echo now?" with Reduce Echo / Not now -
measured in the background, once per file, asked for a recitation too (the fix itself only runs when the owner
presses Reduce Echo).

The sound is made here (no network, no model): a voice-like line of short harmonic notes with pauses between them,
dry or through a room - an impulse response of noise that dies away 60 dB in the room's RT60."""

import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtWidgets import QApplication, QMessageBox

import command_catalog
import dereverb
from media_engine import probe_media

command_catalog.install_commands()

RATE = 16000


def voice(seconds=40.0, seed=1):
    """Notes of 0.15-0.45 s (120-220 Hz, five harmonics, 10 ms ramps) with 0.25-0.9 s between them."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * RATE)) / RATE
    out = np.zeros_like(t)
    at = 0.3
    while at < seconds - 1:
        length, gap = rng.uniform(0.15, 0.45), rng.uniform(0.25, 0.9)
        inside = (t >= at) & (t < at + length)
        local = t[inside] - at
        envelope = np.ones(inside.sum())
        ramp = int(0.01 * RATE)
        envelope[:ramp], envelope[-ramp:] = np.linspace(0, 1, ramp), np.linspace(1, 0, ramp)
        pitch = rng.uniform(120, 220)
        phase = 2 * np.pi * np.cumsum(pitch * (1 + 0.2 * np.sin(2 * np.pi * 3 * local))) / RATE
        out[inside] = 0.2 * envelope * sum(amp * np.sin(k * phase)
                                           for k, amp in ((1, 1), (2, .5), (3, .35), (4, .25), (6, .15)))
        at += length + gap
    return out


def room(dry, rt60, seed=2):
    """``dry`` in a room whose echo dies away 60 dB in ``rt60`` seconds (plus a little noise)."""
    rng = np.random.default_rng(seed)
    length = int(min(4.0, rt60 * 1.5) * RATE)
    t = np.arange(length) / RATE
    response = rng.standard_normal(length) * np.exp(-6.91 * t / rt60) * 0.05
    response[0] = 1.0
    size = 1 << int(np.ceil(np.log2(len(dry) + length)))
    wet = np.fft.irfft(np.fft.rfft(dry, size) * np.fft.rfft(response, size), size)[:len(dry)]
    wet += 1e-4 * rng.standard_normal(len(wet))
    return wet * (0.3 / np.max(np.abs(wet)))


def write_wav(path, samples):
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(RATE)
        output.writeframes(np.clip(np.round(samples * 32767), -32768, 32767).astype("<i2").tobytes())
    return Path(path)


class EchoMeasureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dry = voice()

    def test_a_dry_voice_and_usual_rooms_are_not_strong(self):
        dry = self.dry + 1e-4 * np.random.default_rng(5).standard_normal(len(self.dry))
        self.assertFalse(dereverb.echo_of_samples(dry, RATE)["strong"])
        for rt60 in (0.3, 0.5, 0.8):
            with self.subTest(rt60=rt60):
                found = dereverb.echo_of_samples(room(self.dry, rt60), RATE)
                self.assertFalse(found["strong"])
                self.assertGreaterEqual(found["falls"], dereverb.ECHO_MIN_FALLS)
                self.assertAlmostEqual(found["rt60"], rt60, delta=0.25 * rt60)

    def test_a_stone_hall_is_strong(self):
        found = dereverb.echo_of_samples(room(self.dry, 2.0), RATE)
        self.assertTrue(found["strong"])
        self.assertGreaterEqual(found["rt60"], 1.4)
        self.assertLessEqual(found["rt60"], 2.6)
        self.assertGreaterEqual(dereverb.STRONG_ECHO_S, 0.9)

    def test_too_little_sound_or_no_quiet_parts_measure_nothing(self):
        self.assertIsNone(dereverb.echo_of_samples(self.dry[:RATE // 10], RATE)["rt60"])
        noise = 0.1 * np.random.default_rng(9).standard_normal(10 * RATE)
        self.assertEqual(dereverb.echo_of_samples(noise, RATE), {"rt60": None, "falls": 0, "strong": False})

    def test_measure_echo_reads_a_file(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-echo-") as folder:
            hall = write_wav(Path(folder) / "hall.wav", room(self.dry, 2.0))
            dry = write_wav(Path(folder) / "dry.wav", self.dry)
            self.assertTrue(dereverb.measure_echo(hall)["strong"])
            self.assertFalse(dereverb.measure_echo(dry)["strong"])
            self.assertIsNotNone(dereverb.measure_echo(hall, start_ms=5000, seconds=30)["rt60"])


class EchoAtImportWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import main_window
        cls.app = QApplication.instance() or QApplication([])
        cls.folder = tempfile.TemporaryDirectory(prefix="cutroom-echo-window-")
        root = Path(cls.folder.name)
        dry = voice()
        cls.hall = write_wav(root / "bayan in the hall.wav", room(dry, 2.0))
        cls.dry = write_wav(root / "dry talk.wav", dry)
        cls.window = main_window.MainWindow(data_dir=root / "app", offer_recovery=False)

    @classmethod
    def tearDownClass(cls):
        cls.window.editor.mark_saved()
        cls.window.close()
        cls.window.deleteLater()
        cls.app.processEvents()
        cls.folder.cleanup()

    def setUp(self):
        from project import Editor, Project
        self.window.editor.reset(Editor(Project.new("Echo")).project, saved=True)
        self.window.__dict__.pop("_echo_checks", None)
        self.asked = []

        def answer(choice):
            def run(box):
                self.asked.append((box.windowTitle(), box.text()))
                button = next(item for item in box.buttons() if item.text() == choice)
                button.click()
                return 0
            return run
        self.answer = answer

    def add(self, path):
        source = probe_media(path)
        self.window.editor.add_source(source)
        return self.window.editor.project.sources[-1]

    def wait_measured(self):
        state = self.window._echo_state()
        deadline = time.perf_counter() + 60
        while (state["job"] is not None or state["queue"]) and time.perf_counter() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.app.processEvents()
        self.assertIsNone(state["job"])

    def test_a_strong_echo_asks_once_and_a_dry_file_is_not_asked(self):
        hall, dry = self.add(self.hall), self.add(self.dry)
        with mock.patch.object(QMessageBox, "exec", self.answer("Not now")):
            self.window.measure_echo_after_import([hall, dry])
            self.wait_measured()
            self.assertEqual(self.asked, [("Strong Echo",
                                           f"Strong echo found in {hall.name}. Reduce Echo now?")])
            self.assertIn("echo of", self.window.statusBar().currentMessage())
            self.window.measure_echo_after_import([hall, dry])  # Once per file.
            self.wait_measured()
        self.assertEqual(len(self.asked), 1)

    def test_a_protected_recitation_is_asked_too_and_nothing_runs_by_itself(self):
        hall = self.add(self.hall)
        self.window.editor.set_source_protected_ranges(hall.id, [[0, 5000]])
        with mock.patch.object(QMessageBox, "exec", self.answer("Not now")), \
                mock.patch.object(self.window, "reduce_echo_selected") as reduce:
            self.window.measure_echo_after_import([self.window.editor.project.source(hall.id)])
            self.wait_measured()
        self.assertEqual(len(self.asked), 1, "R36: offered on a recitation too")
        reduce.assert_not_called()

    def test_reduce_echo_opens_for_the_clip_now_or_once_it_is_placed(self):
        hall = self.add(self.hall)
        window = self.window
        with mock.patch.object(QMessageBox, "exec", self.answer("Reduce Echo")), \
                mock.patch.object(window, "reduce_echo_selected") as reduce:
            self.assertTrue(window.offer_reduce_echo(hall.id, hall.name, 1.8))
            reduce.assert_not_called()  # Not on the timeline yet: waits for it.
            self.assertIn("Put", window.statusBar().currentMessage())
            track = next(item.id for item in window.editor.project.tracks if item.kind == "Audio")
            window._edit(lambda: window.editor.add_clip(hall.id, track, start_ms=0, in_ms=0, duration_ms=5000))
            window._refresh()
            deadline = time.perf_counter() + 5
            while not reduce.called and time.perf_counter() < deadline:
                self.app.processEvents()
            reduce.assert_called_once()
            clip = next(item for item in window.editor.project.clips if item.source_id == hall.id)
            self.assertEqual(list(window.timeline.selected_ids), [clip.id])
            reduce.reset_mock()
            self.assertTrue(window.offer_reduce_echo(hall.id, hall.name))  # On the timeline: at once.
            reduce.assert_called_once()

    def test_the_import_starts_the_measure(self):
        window = self.window
        with mock.patch.object(window, "_start_job", lambda work, done, label, kind: done(work(_Never(), _none))), \
                mock.patch.object(window, "measure_echo_after_import") as measure, \
                mock.patch.object(window, "autosave"):
            window.import_files([self.dry])
        measure.assert_called_once()
        self.assertEqual([Path(item.path).name for item in measure.call_args.args[0]], [self.dry.name])


class _Never:
    def is_set(self):
        return False


def _none(*_values):
    return None


if __name__ == "__main__":
    unittest.main()
