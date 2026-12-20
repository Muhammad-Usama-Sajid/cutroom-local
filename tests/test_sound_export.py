"""Export the sequence's sound alone (owner item 52 c, 2026-11-06: "there is no option to separate
audio and video"). Export Media > Format "Sound only" writes MP3 / M4A / WAV / FLAC with no picture
stream, and the sound is the exact mix a video export carries (gain, fades, cuts, In / Out)."""

import array
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import media_engine as engine
from export_dialog import ExportDialog
from project import Clip, Editor, Project

RATE = 48000


def run(args):
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", *args], check=True, capture_output=True,
                   timeout=120, **engine._process_options())


def streams(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                          "stream=codec_type,codec_name,sample_rate,channels", "-of", "json", str(path)],
                         check=True, capture_output=True, text=True, timeout=60, **engine._process_options()).stdout
    return json.loads(out)["streams"]


def samples(path):
    """Interleaved stereo float samples of the file's sound at 48 kHz."""
    out = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-i", str(path), "-map", "0:a:0", "-f", "f32le",
                          "-ac", "2", "-ar", str(RATE), "pipe:1"], check=True, capture_output=True, timeout=120,
                         **engine._process_options()).stdout
    values = array.array("f")
    values.frombytes(out)
    return values


def rms(values, first_second, last_second):
    part = values[int(first_second * RATE) * 2:int(last_second * RATE) * 2]
    return (sum(v * v for v in part) / max(1, len(part))) ** 0.5


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg needed")
class SoundExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-sound-export-")
        cls.root = Path(cls.directory.name)
        # Two talks with PCM sound (decoding independent of seeks): 300 Hz and 600 Hz tones.
        for name, frequency in (("a", 300), ("b", 600)):
            run(["-f", "lavfi", "-i", "color=c=gray:s=64x36:r=30:d=2", "-f", "lavfi", "-i",
                 f"sine=frequency={frequency}:sample_rate={RATE}:duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                 "-c:a", "pcm_s16le", "-shortest", str(cls.root / f"{name}.mov")])

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def project(self):
        """Talk A at -6 dB for 1.5 s, then talk B at full level for 1.5 s (3 s in all)."""
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        project.sources = [engine.probe_media(self.root / f"{name}.mov") for name in "ab"]
        video = next(t.id for t in project.tracks if t.kind == "Video")
        project.clips = [Clip("a", project.sources[0].id, video, 0, 0, 1500, audio_gain_db=-6.0),
                         Clip("b", project.sources[1].id, video, 1500, 0, 1500)]
        return project

    def test_every_sound_format_has_only_sound_at_48_khz_stereo(self):
        expected = {"mp3": "mp3", "m4a": "aac", "wav": "pcm_s24le", "flac": "flac"}
        self.assertEqual(set(expected), set(engine.SOUND_EXPORTS), "Every offered format is covered")
        for key, codec in expected.items():
            with self.subTest(format=key):
                output = engine.render_project(self.project(), self.root / f"talk{engine.SOUND_EXPORTS[key]['suffix']}",
                                               picture=False, audio_codec=key)
                found = streams(output)
                self.assertEqual([s["codec_type"] for s in found], ["audio"], "No picture stream")
                self.assertEqual((found[0]["codec_name"], int(found[0]["sample_rate"]), found[0]["channels"]),
                                 (codec, RATE, 2))
                length = len(samples(output)) / 2 / RATE
                # Lossless formats are sample-exact; MP3 / AAC add at most an encoder frame of padding.
                self.assertAlmostEqual(length, 3.0, delta=1 / RATE if key in ("wav", "flac") else 0.06)
                self.assertEqual([p.name for p in self.root.glob(".talk.cutroom-*")], [], "Temporary files removed")

    def test_wav_is_the_exact_mix_of_a_video_export(self):
        project = self.project()
        reference = engine.render_project(project, self.root / "mix.nut", intermediate=True)  # f32 sound + picture
        wav = engine.render_project(project, self.root / "mix.wav", picture=False, audio_codec="wav")
        mix, exported = samples(reference), samples(wav)
        self.assertEqual(len(mix), len(exported))
        self.assertLessEqual(max(abs(a - b) for a, b in zip(mix, exported)), 2 ** -23,
                             "24-bit WAV holds the mix to one quantisation step")
        quiet, loud = rms(exported, 0.2, 1.3), rms(exported, 1.7, 2.8)
        self.assertAlmostEqual(loud / quiet, 10 ** (6 / 20), delta=0.02, msg="Clip A's -6 dB gain is in the file")

    def test_in_out_range_exports_only_that_sound(self):
        project = self.project()
        whole = samples(engine.render_project(project, self.root / "whole.wav", picture=False, audio_codec="wav"))
        part = samples(engine.render_project(project, self.root / "part.wav", picture=False, audio_codec="wav",
                                             frame_window=(15, 60)))
        self.assertEqual(len(part), int(1.5 * RATE) * 2, "Frames 15-60 at 30 fps: exactly 1.5 s")
        start = int(0.5 * RATE) * 2
        self.assertLessEqual(max(abs(a - b) for a, b in zip(part, whole[start:start + len(part)])), 2 ** -23,
                             "The range is the same samples as the whole mix at that time")

    def test_a_sequence_beyond_the_command_line_writes_the_sound_in_one_pass(self):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        editor = Editor(project)
        source_id = editor.add_source(engine.probe_media(self.root / "a.mov"))
        for number in range(20):  # A jump cut: twenty 100 ms pieces out of order.
            editor.add_clip(source_id, "v1", start_ms=number * 100, in_ms=((number * 7) % 20) * 100, duration_ms=100)
        project = editor.project
        calls = []
        original = engine._run_render
        recording = patch.object(engine, "_run_render",
                                 lambda command, *a, **k: (calls.append(command), original(command, *a, **k))[1])
        with recording:
            direct = engine.render_project(project, self.root / "cut-direct.wav", picture=False, audio_codec="wav")
        self.assertEqual(len(calls), 1)
        budget = engine.command_length(calls[0]) - 1  # The direct command no longer fits.
        calls.clear()
        with patch.object(engine, "MAX_COMMAND_CHARS", budget), recording:
            merged = engine.render_project(project, self.root / "cut-merged.wav", picture=False, audio_codec="wav")
        self.assertEqual(len(calls), 1, "One sound pass straight into the WAV, no picture parts")
        self.assertEqual(calls[0].count("-i"), 1, "The talk file is opened once")
        self.assertEqual(streams(merged)[0]["codec_name"], "pcm_s24le")
        a, b = samples(direct), samples(merged)
        self.assertEqual(len(a), len(b))
        self.assertEqual(max(abs(x - y) for x, y in zip(a, b)), 0.0, "Identical samples")

    def test_wrong_requests_are_refused_with_a_reason(self):
        project = self.project()
        with self.assertRaisesRegex(engine.MediaError, r"\.mp3 destination"):
            engine.render_project(project, self.root / "wrong.wav", picture=False, audio_codec="mp3")
        with self.assertRaisesRegex(engine.MediaError, "sound only"):
            engine.render_project(project, self.root / "both.mp3", audio_codec="mp3")
        with self.assertRaisesRegex(engine.MediaError, "Unsupported sound format"):
            engine.render_project(project, self.root / "x.ogg", picture=False, audio_codec="ogg")
        self.assertFalse((self.root / "wrong.wav").exists())

    def test_dialog_offers_sound_formats_and_the_window_exports_sound_only(self):
        project = self.project()
        dialog = ExportDialog(project)
        dialog.file_name.setText("Bayan.mp4")
        self.assertEqual(dialog.settings()["codec"], "h264", "H.264 stays the default")
        self.assertTrue(dialog.quality_combo.isEnabled())
        dialog.codec_combo.setCurrentIndex(dialog.codec_combo.findData("mp3"))
        values = dialog.settings()
        self.assertEqual(values["codec"], "mp3")
        self.assertTrue(values["path"].endswith("Bayan.mp3"), values["path"])
        self.assertIn("Only the sound", dialog.format_label.text())
        for control in (dialog.quality_combo, dialog.resolution_combo, dialog.fps_combo, dialog.width_spin):
            self.assertFalse(control.isEnabled(), "Picture settings do not apply")
        dialog.codec_combo.setCurrentIndex(dialog.codec_combo.findData("wav"))
        self.assertTrue(dialog.settings()["path"].endswith("Bayan.wav"))
        remembered = ExportDialog(project, initial=dialog.settings())
        self.assertEqual(remembered.settings()["codec"], "wav", "The chosen format is remembered")
        dialog.codec_combo.setCurrentIndex(dialog.codec_combo.findData("h264"))
        self.assertTrue(dialog.settings()["path"].endswith("Bayan.mp4"))
        self.assertTrue(dialog.quality_combo.isEnabled())

        import main_window
        window = main_window.MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        captured = {}
        original = main_window.render_project
        try:
            main_window.render_project = lambda *args, **kwargs: captured.update(kwargs, snapshot=args[0])
            window._start_job = lambda work, done, label, kind: (captured.update(label=label), work(None, None))
            def no_probe(cancel):
                raise AssertionError("A sound export does not probe the video encoder")
            window._export_encoder = no_probe
            window._export_settings = {"range": "all", "codec": "mp3"}
            window._last_export = (self.project(), self.root / "w.mp3", False)
            window._render_export()
            self.assertEqual((captured["picture"], captured["audio_codec"], captured["video_encoder"]),
                             (False, "mp3", None))
            self.assertIn("sound", captured["label"])
            # Picture settings typed earlier for a video export (a custom size, a custom frame rate) do not reach
            # a sound file: the engine would refuse an odd width, and another rate would move the In / Out range.
            window._export_settings = {"range": "all", "codec": "mp3", "width": 1001, "height": 701,
                                       "fps": "24000/1001"}
            window._last_export = (self.project(), self.root / "w2.mp3", False)
            window._render_export()
            self.assertEqual((captured["width"], captured["height"]), (None, None))
            self.assertEqual(captured["snapshot"].fps, main_window.canonical_rate(30), "The sequence's own rate")
            window._export_encoder = lambda cancel: None
            window._export_settings = {"range": "all", "codec": "h264", "width": 640, "height": 360,
                                       "fps": "24000/1001"}
            window._last_export = (self.project(), self.root / "w.mp4", False)
            window._render_export()
            self.assertEqual((captured["picture"], captured["audio_codec"]), (True, None), "Video exports unchanged")
            self.assertEqual((captured["width"], captured["height"]), (640, 360))
            self.assertEqual(captured["snapshot"].fps, main_window.canonical_rate("24000/1001"))
            texts = [a.text() for m in window.menuBar().actions() if m.menu() for a in m.menu().actions()]
            self.assertTrue(any(t.startswith("Export Media") for t in texts), "The File menu names the new choice")
        finally:
            main_window.render_project = original
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
