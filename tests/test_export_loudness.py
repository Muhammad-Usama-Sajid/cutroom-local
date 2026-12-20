"""The last sound rows of plan v2 B3 (section 6.3 rows 6, 8 and 10; task B3c).

Row 6: Export Media's loudness target, applied as two loudnorm passes inside the export (pass 1 measures, pass 2
brings the sound to the target in linear mode, the picture copied untouched), with a before / after report that the
export audit carries into its record and status line - and then finds nothing to repair. Direct Final Export takes
the video's platform's target. Row 8: Auto-match measures a talk on its speech alone; a long loudness analysis is a
stream with progress and a cancel. Row 10: the Meters panel's momentary, short-term, integrated, range and true
peak equal the export's analysis within 0.5 LU on the same file, and a noise floor learnt from the quietest parts
suggests the denoise strength.

All sound is made here: tones at known levels, a voice-like sound with pauses, music-like chords between its parts.
"""

from datetime import date
import json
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

import numpy as np
from PySide6.QtWidgets import QApplication

import audio_cleanup
import audio_meter
import export_audit
import export_defaults
import media_engine as engine
from project import Editor, Project
import sound_panel
from tests.test_speech_map import chord, pink, voice

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
HAS_FFMPEG = bool(shutil.which("ffmpeg"))


def write_wav(path: Path, samples, rate: int = 48000) -> Path:
    """Float samples (frames, or (frames, channels)) from -1 to 1 as a 16-bit WAV file."""
    data = np.asarray(samples, dtype=np.float64)
    if data.ndim == 1:
        data = data[:, None]
    with wave.open(str(path), "wb") as out:
        out.setnchannels(data.shape[1])
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes((np.clip(data, -1, 1) * 32767).round().astype("<i2").tobytes())
    return path


def stepped_tone(seconds: float = 20.0, rate: int = 48000):
    """997 Hz plus a softer 3 kHz, loud (-12 dB) and soft (-24 dB) in turns of 2.5 s, silent for 1 s every 7 s:
    a signal with a known loudness range and real gating work."""
    t = np.arange(int(rate * seconds)) / rate
    level = np.where((t % 5) < 2.5, 10 ** (-12 / 20), 10 ** (-24 / 20))
    level = np.where((t % 7) > 6, 0.0, level)
    mono = (np.sin(2 * np.pi * 997 * t) + 0.3 * np.sin(2 * np.pi * 3000 * t + 0.4)) * level
    return np.stack([mono, mono * 0.7], axis=1)


def make_video(path: Path, *, volume_db: float, seconds: float = 4.0) -> Path:
    """A small H.264 / AAC file: a test picture and stepped_tone's sound turned by ``volume_db`` (loud parts about
    -14 LUFS before the turn), so its loudness range is above nought, as a real talk's is."""
    ffmpeg, _probe = engine.discover_tools()
    sound = write_wav(path.with_suffix(".source.wav"), stepped_tone(seconds) * 10 ** (volume_db / 20))
    subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"testsrc2=s=160x90:r=30:d={seconds}", "-f", "wav", "-i", str(sound), "-map", "0:v", "-map", "1:a",
                    "-c:a", "aac", "-b:a", "192k", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-shortest", str(path)], check=True, capture_output=True, timeout=120, creationflags=NO_WINDOW)
    return path


def video_project(source: Path, duration_ms: int = 4000) -> Project:
    editor = Editor(Project.new("Loud"))
    editor.project.width, editor.project.height, editor.project.fps = 160, 90, 30
    source_id = editor.add_source(engine.probe_media(source))
    editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=duration_ms)
    return editor.project


def frame_count(path: Path) -> int:
    _ffmpeg, ffprobe = engine.discover_tools()
    done = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
                           "stream=nb_read_packets", "-of", "csv=p=0", str(path)], capture_output=True, text=True,
                          timeout=60, creationflags=NO_WINDOW)
    return int(done.stdout.strip() or 0)


# ----------------------------------------------------------------------------- row 6: the export's loudness pass
class LoudnessPassFilterTests(unittest.TestCase):
    MEASURED = {"integrated_lufs": -30.0, "true_peak_dbtp": -20.0, "loudness_range_lu": 4.2, "threshold_lufs": -40.0}

    def test_linear_when_the_peaks_have_room(self):
        chain, way, gain = engine.loudness_pass_filter(self.MEASURED, -14.0)
        self.assertEqual((way, gain), ("linear", 16.0))
        self.assertIn("linear=true", chain)
        self.assertIn("measured_I=-30.00", chain)
        self.assertIn("LRA=5", chain, "The target range is never under the measured one (else loudnorm pumps)")

    def test_limited_when_the_gain_would_pass_the_true_peak(self):
        loud_peaks = dict(self.MEASURED, true_peak_dbtp=-6.0)
        chain, way, gain = engine.loudness_pass_filter(loud_peaks, -14.0)
        self.assertEqual((way, gain), ("limited", 16.0))
        self.assertTrue(chain.startswith("volume=16.00dB,alimiter="), chain)
        self.assertNotIn("loudnorm", chain, "Never loudnorm's dynamic mode")
        far = dict(self.MEASURED, integrated_lufs=-60.0, true_peak_dbtp=-50.0)
        _chain, way, gain = engine.loudness_pass_filter(far, -14.0)
        self.assertEqual((way, gain), ("limited", engine.LOUDNESS_MAX_GAIN_DB), "The gain is held to 30 dB")

    def test_a_target_out_of_range_is_refused(self):
        with self.assertRaises(engine.MediaError):
            engine.export_loudness_pass(Path("x.mp4"), target=-3.0, audio_args=[], duration_ms=1000,
                                        error_path=Path("x.log"), temporary_paths=[], report={})


@unittest.skipUnless(HAS_FFMPEG, "FFmpeg needed")
class ExportLoudnessTests(unittest.TestCase):
    def setUp(self):
        self._folder = tempfile.TemporaryDirectory(prefix="cutroom-b3c-export-")
        self.root = Path(self._folder.name)

    def tearDown(self):
        self._folder.cleanup()

    def test_an_export_at_minus_14_measures_back_within_1_lu_with_the_picture_untouched(self):
        source = make_video(self.root / "quiet.mp4", volume_db=-12)
        project = video_project(source)
        report = {}
        out = engine.render_project(project, self.root / "out.mp4", loudness_target=-14.0, loudness_report=report)
        measured = engine.analyze_loudness(out)
        self.assertAlmostEqual(measured["integrated_lufs"], -14.0, delta=1.0, msg=measured)
        self.assertLessEqual(measured["peak_dbfs"], engine.LOUDNESS_TRUE_PEAK_DB + 0.3, measured)
        self.assertEqual(report["way"], "linear", report)
        self.assertLess(report["before"]["integrated_lufs"], -22.0, report)
        self.assertAlmostEqual(report["after"]["integrated_lufs"], -14.0, delta=1.0)
        self.assertEqual(report["target_lufs"], -14.0)
        plain = engine.render_project(project, self.root / "plain.mp4")
        self.assertEqual(frame_count(out), frame_count(plain), "The picture is copied, frame for frame")
        self.assertEqual(engine.probe_media(out).width, 160)
        # The audit reads the report: nothing to repair, and the record and status line carry before / after.
        facts = {"codec": "h264", "quality": "High", "picture_spans": [[0, 4000]], "offset_ms": 0,
                 "duration_ms": 4000, "loudness": report}
        audit = export_audit.audit_file(out, facts, export_audit.audit_rules(), sample=lambda _path, _ms: 200)
        self.assertEqual((audit["status"], audit["repaired"]), ("passed", []), audit)
        self.assertEqual(audit["loudness"]["way"], "linear")
        text = export_audit.summary(audit)
        self.assertIn("-> ", text)
        self.assertIn("target -14", text)
        self.assertIn("The export audit found nothing to fix.", text)
        record = export_audit.AuditLog(self.root / "data").add(audit, project=project, file=out, source="export")
        self.assertEqual(record["loudness"]["target_lufs"], -14.0)
        self.assertEqual(record["loudness"]["after"], report["after"])

    def test_a_podcast_target_is_not_pushed_back_to_minus_14_and_a_sound_file_works_too(self):
        source = make_video(self.root / "loud.mp4", volume_db=4)
        project = video_project(source)
        report = {}
        out = engine.render_project(project, self.root / "talk.wav", picture=False, audio_codec="wav",
                                    loudness_target=-16.0, loudness_report=report)
        measured = engine.analyze_loudness(out)
        self.assertAlmostEqual(measured["integrated_lufs"], -16.0, delta=1.0, msg=measured)
        self.assertIn(report["way"], ("linear", "limited"))
        target = export_audit.loudness_target(export_audit.audit_rules(), report)
        self.assertEqual(target["target"], -16.0, "The export's own target is checked")
        self.assertEqual(export_audit.loudness_target(export_audit.audit_rules())["target"], -14.0)
        found, _measured = export_audit.file_problems(out, {"codec": "wav", "loudness": report},
                                                      export_audit.audit_rules(), checks=("loudness",))
        self.assertEqual(found, [], "Nothing to repair")

    def test_without_a_target_the_sound_is_left_as_mixed(self):
        source = make_video(self.root / "quiet.mp4", volume_db=-12)
        report = {}
        out = engine.render_project(video_project(source), self.root / "as-mixed.mp4", loudness_report=report)
        self.assertEqual(report, {}, "No pass, no report")
        self.assertLess(engine.analyze_loudness(out)["integrated_lufs"], -20.0)

    def test_the_sentence_for_a_silent_export(self):
        report = {"target_lufs": -14.0, "way": "silent",
                  "before": {"integrated_lufs": -99.0, "loudness_range_lu": 0.0, "true_peak_dbtp": -99.0}}
        self.assertIn("silent", export_audit.loudness_sentence(report))
        self.assertEqual(export_audit.loudness_sentence(None), "")


# ----------------------------------------------------------------------------- row 6: the settings
class ExportSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_platforms_targets(self):
        self.assertEqual(export_defaults.platform_loudness(["podcast"]), -16.0)
        self.assertEqual(export_defaults.platform_loudness(["Website", "YouTube"]), -14.0)
        self.assertIsNone(export_defaults.platform_loudness([]))

    def test_direct_final_export_takes_the_videos_platform(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-b3c-direct-") as folder:
            data = Path(folder)
            project = Project.new("Talk")
            settings = data / export_defaults.PUBLISHING_SETTINGS
            settings.parent.mkdir(parents=True)
            settings.write_text(json.dumps({"intents": {project.id: {"platforms": ["podcast"]}}}), encoding="utf-8")
            self.assertEqual(export_defaults.video_platforms(data, project.id), ["podcast"])
            self.assertEqual(export_defaults.video_platforms(data, "another"), [])
            saved = data / "Talk.cutroom"
            values = export_defaults.direct_settings(project, saved, today=date(2026, 11, 13),
                                                     platforms=export_defaults.video_platforms(data, project.id))
            self.assertEqual(values["loudness_target"], -16.0)
            self.assertIsNone(export_defaults.direct_settings(project, saved)["loudness_target"],
                              "No platform: the sound as mixed (the audit's safety net checks -14)")

    def test_the_dialogs_loudness_target(self):
        from export_dialog import ExportDialog
        with tempfile.TemporaryDirectory(prefix="cutroom-b3c-dialog-") as folder:
            project = Project.new("Talk")
            initial = {"folder": folder, "filename": "Talk.mp4"}
            dialog = ExportDialog(project, initial=initial)
            try:
                self.assertEqual(dialog.settings()["loudness_target"], export_defaults.DEFAULT_LOUDNESS_TARGET)
                self.assertIn("-14 LUFS exactly", dialog.loudness_hint.text())
                dialog.loudness_combo.setCurrentIndex(dialog.loudness_combo.findData("off"))
                self.assertIsNone(dialog.settings()["loudness_target"])
                self.assertFalse(dialog.loudness_spin.isEnabled())
                self.assertIn("as mixed", dialog.loudness_hint.text())
                dialog.loudness_combo.setCurrentIndex(dialog.loudness_combo.findData("custom"))
                dialog.loudness_spin.setValue(-18.5)
                self.assertTrue(dialog.loudness_spin.isEnabled())
                self.assertEqual(dialog.settings()["loudness_target"], -18.5)
            finally:
                dialog.deleteLater()
            for chosen, data in ((None, "off"), (-16.0, -16.0), (-20.0, "custom")):
                kept = dict(initial, loudness_target=chosen)
                again = ExportDialog(project, initial=kept)
                try:
                    self.assertEqual(again.loudness_combo.currentData(), data)
                    self.assertEqual(again.settings()["loudness_target"], chosen)
                finally:
                    again.deleteLater()


# ----------------------------------------------------------------------------- row 8: speech only, long files
@unittest.skipUnless(HAS_FFMPEG, "FFmpeg needed")
class SpeechOnlyLoudnessTests(unittest.TestCase):
    def setUp(self):
        self._folder = tempfile.TemporaryDirectory(prefix="cutroom-b3c-speech-")
        self.root = Path(self._folder.name)

    def tearDown(self):
        self._folder.cleanup()

    def _clip(self, samples, kind: str):
        path = write_wav(self.root / f"{kind or 'none'}.wav", samples, rate=16000)
        editor = Editor(Project.new("Talk"))
        editor.project.width, editor.project.height, editor.project.fps = 64, 36, 10
        source_id = editor.add_source(engine.probe_media(path))
        if kind:
            editor.set_source_sound_type([source_id], kind)
        clip_id = editor.add_clip(source_id, "a1", start_ms=0, in_ms=0, duration_ms=int(len(samples) / 16))
        return editor.project, clip_id, path

    def test_a_talk_with_music_between_its_parts_is_matched_on_its_voice(self):
        talk = np.concatenate([voice(3, -20), chord(4, -27), voice(3, -20)]) + pink(10, -70)
        project, clip_id, path = self._clip(talk, "dialogue")
        alone = write_wav(self.root / "alone.wav", np.concatenate([voice(3, -20), voice(3, -20)]) + pink(6, -70),
                          rate=16000)
        speech_alone = engine.analyze_loudness(alone)["integrated_lufs"]
        everything = engine.analyze_loudness(path)["integrated_lufs"]
        notes = {}
        measured = sound_panel.measure_loudness(project, [clip_id], self.root / "work", notes=notes)
        self.assertEqual(notes[clip_id]["way"], "speech", notes)
        self.assertGreater(measured[clip_id] - everything, 1.0, "The music no longer pulls the talk down")
        self.assertAlmostEqual(measured[clip_id], speech_alone, delta=1.0)
        self.assertIn("on the speech alone", sound_panel.matched_sentence(-16.0, notes))
        plain = sound_panel.measure_loudness(project, [clip_id], self.root / "work", speech_only=False)
        self.assertAlmostEqual(plain[clip_id], everything, delta=0.5)

    def test_music_and_tones_are_measured_on_all_their_sound(self):
        project, clip_id, path = self._clip(np.concatenate([voice(3, -20), chord(4, -27)]), "music")
        notes = {}
        measured = sound_panel.measure_loudness(project, [clip_id], self.root / "work", notes=notes)
        self.assertEqual(notes[clip_id]["way"], "all")
        self.assertAlmostEqual(measured[clip_id], engine.analyze_loudness(path)["integrated_lufs"], delta=0.5)
        self.assertEqual(sound_panel.matched_sentence(-14.0, notes), "Matched to -14 LUFS (one undo step).")
        self.assertEqual(sound_panel.matched_sentence(-14.0, {"a": {"way": "speech"}, "b": {"way": "all"}}),
                         "Matched to -14 LUFS: 1 clip on the speech alone, 1 on all its sound (one undo step).")

    def test_a_long_analysis_reports_progress_and_can_be_cancelled(self):
        path = write_wav(self.root / "long.wav", stepped_tone(30.0))
        seen = []
        result = engine.analyze_loudness(path, progress=seen.append)
        self.assertEqual(seen[-1], 100)
        self.assertEqual(seen, sorted(seen), "Progress only goes forward")
        self.assertGreater(len(seen), 1)
        self.assertTrue(math.isfinite(result["integrated_lufs"]))
        cancel = threading.Event()

        def stop(percent):
            if percent >= 1:
                cancel.set()  # Cancelled while it runs: it stops at once.
        with self.assertRaises(engine.RenderCancelled):
            engine.analyze_loudness(path, cancel, progress=stop)
        self.assertGreater(engine.LOUDNESS_STALL_S, 60, "No fixed time limit: only a stall stops it")


# ----------------------------------------------------------------------------- row 10: the meters
class TruePeakTests(unittest.TestCase):
    def test_a_peak_between_the_samples_is_found(self):
        rate = 48000
        n = np.arange(rate // 10)
        # A quarter of the sample rate at 45 degrees: every sample is at 0.707 of the wave's true top.
        tone = 0.9 * np.sin(2 * np.pi * n / 4 + np.pi / 4)
        pcm = (np.stack([tone, tone * 0.5], axis=1) * 32767).round().astype("<i2").tobytes()
        block = audio_meter.LevelAnalyzer(rate, 2).feed(pcm)[-1]
        self.assertAlmostEqual(block.peak_db[0], 20 * math.log10(0.9 * 0.7071), delta=0.1)
        self.assertAlmostEqual(block.true_peak_db[0], 20 * math.log10(0.9), delta=0.3, msg=block)
        self.assertAlmostEqual(block.true_peak_db[1], 20 * math.log10(0.45), delta=0.3)


class LoudnessMeterTests(unittest.TestCase):
    def test_momentary_short_term_and_the_floor(self):
        rate = 48000
        t = np.arange(rate * 6) / rate
        loud = np.sin(2 * np.pi * 997 * t) * 10 ** (-20 / 20)
        loud[rate * 4:] = np.random.default_rng(3).standard_normal(rate * 2) * 10 ** (-50 / 20)  # A quiet room.
        pcm = (np.stack([loud, loud], axis=1) * 32767).round().astype("<i2").tobytes()
        analyzer, meter = audio_meter.LevelAnalyzer(rate, 2), audio_meter.LoudnessMeter()
        readings = [meter.add(block) for block in analyzer.feed(pcm[:rate * 4 * 3])]
        tone = readings[-1]
        self.assertAlmostEqual(tone["momentary"], tone["short_term"], delta=0.2, msg="A steady tone")
        self.assertAlmostEqual(tone["short_term"], -20.0 - 3.01 + 3.01, delta=0.6)  # Two channels add 3 dB.
        for block in analyzer.feed(pcm[rate * 4 * 3:]):
            meter.add(block)
        reading = meter.reading()
        self.assertAlmostEqual(reading["floor"], -50.0, delta=2.0, msg=reading)
        self.assertLess(reading["momentary"], -40.0, "The last 400 ms are the quiet room")
        suggestion = audio_cleanup.suggest_denoise(reading["floor"], reading["integrated"])
        self.assertGreater(suggestion["denoise_db"], 0)
        meter.reset()
        self.assertEqual(meter.reading()["integrated"], audio_meter.SILENT)
        self.assertIsNone(meter.reading()["floor"])

    @unittest.skipUnless(HAS_FFMPEG, "FFmpeg needed")
    def test_the_meters_equal_the_export_analysis_within_half_an_lu(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-b3c-meter-") as folder:
            path = write_wav(Path(folder) / "steps.wav", stepped_tone(20.0))
            analysis = engine.analyze_loudness(path)
            meters = audio_meter.meter_file(path)
        self.assertAlmostEqual(meters["integrated"], analysis["integrated_lufs"], delta=0.5, msg=(meters, analysis))
        self.assertAlmostEqual(meters["range"], analysis["loudness_range_lu"], delta=0.5)
        self.assertAlmostEqual(meters["true_peak"], analysis["peak_dbfs"], delta=0.5)


class DenoiseSuggestionTests(unittest.TestCase):
    def test_the_quieter_the_background_the_gentler(self):
        self.assertEqual(audio_cleanup.suggest_denoise(-70.0, -16.0)["denoise_db"], 0)
        self.assertEqual(audio_cleanup.suggest_denoise(-62.0, -30.0)["denoise_db"], 0, "Under -60: clean anyway")
        self.assertEqual(audio_cleanup.suggest_denoise(-58.0, -16.0)["denoise_db"], 0)   # 42 dB under the sound
        self.assertEqual(audio_cleanup.suggest_denoise(-50.0, -16.0)["denoise_db"], 6)   # 34 dB
        self.assertEqual(audio_cleanup.suggest_denoise(-45.0, -16.0)["denoise_db"], 12)  # 29 dB
        self.assertEqual(audio_cleanup.suggest_denoise(-40.0, -16.0)["denoise_db"], 12)  # 24 dB
        self.assertEqual(audio_cleanup.suggest_denoise(-33.0, -16.0)["denoise_db"], 20)  # 17 dB
        self.assertEqual(audio_cleanup.suggest_denoise(-25.0, -16.0)["denoise_db"], 30)  # 9 dB
        self.assertEqual(audio_cleanup.suggest_denoise(-50.0)["noise_floor_db"], -47.0)
        none = audio_cleanup.suggest_denoise(None)
        self.assertEqual(none["denoise_db"], 0)
        self.assertIn("pause", none["text"])
        for value in (0, 6, 12, 20, 30):
            self.assertLessEqual(value, audio_cleanup.LIMITS["denoise_db"][2])


class MetersPanelReadingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_panel_shows_every_meter_and_the_floor(self):
        panel = audio_meter.MetersPanel()
        panel.resize(60, 420)
        panel.show()
        try:
            panel.set_levels(-10.0, -10.0, now_ms=0)
            panel.set_meters({"momentary": -13.04, "short_term": -14.2, "integrated": -14.46, "range": 5.25,
                              "true_peak": -1.26, "floor": -40.0})
            self.assertEqual(panel.details.text(), "M -13.0\nI -14.5\nLRA 5.2\nTP -1.3")
            self.assertEqual(panel.floor(), -40.0)
            self.assertIn("Reduce noise at 12 dB", panel.details.toolTip())
            self.assertEqual(panel.denoise_suggestion()["denoise_db"], 12)
            panel.canvas.repaint()  # The floor line draws.
            self.assertLessEqual(panel.minimumSizeHint().width(), 60, "It still fits the narrow column")
            self.assertLessEqual(panel.details.geometry().right(), panel.width())
            panel.rest()
            kept = panel.meters()
            self.assertEqual((kept["momentary"], kept["integrated"], kept["floor"]),
                             (audio_meter.SILENT, -14.46, -40.0), "What was played can still be read")
        finally:
            panel.close()
            panel.deleteLater()
            self.app.processEvents()


class LivePlaybackMetersTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_live_playback_sends_the_full_reading(self):
        from tests.test_meters import _Device, _Reader, _Sink, sine_pcm
        from live_playback import AUDIO_CHUNK, LivePlayback
        with tempfile.TemporaryDirectory(prefix="cutroom-b3c-live-") as folder:
            playback = LivePlayback(Path(folder))
            readings, loudness = [], []
            playback.meters.connect(readings.append)
            playback.loudness.connect(loudness.append)
            try:
                pcm = sine_pcm(0.5, left=0.5, right=0.5)
                chunks = [pcm[start:start + AUDIO_CHUNK] for start in range(0, len(pcm), AUDIO_CHUNK)]
                sink, device = _Sink(), _Device()
                playback._audio, playback._sink, playback._sink_io = _Reader(chunks), sink, device
                playback.playing = True
                sink.played_us = 500_000
                for _turn in range(4):
                    playback._feed_audio()
                self.assertTrue(readings)
                last = readings[-1]
                self.assertEqual(set(last), {"momentary", "short_term", "integrated", "range", "true_peak", "floor"})
                self.assertEqual(last["short_term"], loudness[-1])
                self.assertAlmostEqual(last["true_peak"], -6.02, delta=0.3)
            finally:
                playback.stop()
                playback.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
