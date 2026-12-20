"""Cover art is not video, and Ogg files (Theora .ogv, Vorbis .ogg / .oga) import (golden-projects check, B15).

Tiny files are made with FFmpeg in a temporary folder; nothing here reads test_media/golden.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from media_bin import AUDIO_EXTENSIONS, VIDEO_EXTENSIONS, MediaBin
from media_engine import MediaError, _is_cover_picture, discover_tools, probe_media
from project import Editor, Project


def _encoders(ffmpeg: str) -> str:
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    result = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, timeout=30, **options)
    return result.stdout.decode("utf-8", errors="replace")


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Local FFmpeg tools required")
class CoverArtAndOggTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.folder = tempfile.TemporaryDirectory(prefix="cutroom-ogg-")
        cls.root = Path(cls.folder.name)
        cls.ffmpeg, _ffprobe = discover_tools()
        encoders = _encoders(cls.ffmpeg)
        cls.has_theora = " libtheora " in encoders
        cls.has_vorbis = " libvorbis " in encoders or " vorbis " in encoders
        cls.cover_mp3 = cls.root / "podcast with cover.mp3"
        cls.run_tool(["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=1",
                      "-f", "lavfi", "-i", "color=c=red:s=64x64:d=1", "-map", "0:a", "-map", "1:v",
                      "-frames:v", "1", "-c:a", "libmp3lame", "-c:v", "mjpeg", "-disposition:v", "attached_pic",
                      str(cls.cover_mp3)])
        cls.theora = cls.root / "tutorial.ogv"
        if cls.has_theora and cls.has_vorbis:
            cls.run_tool(["-f", "lavfi", "-i", "testsrc=s=160x90:r=25:d=1", "-f", "lavfi", "-i", "sine=duration=1",
                          "-c:v", "libtheora", "-q:v", "3", "-c:a", "libvorbis", str(cls.theora)])
        cls.vorbis = cls.root / "sound.ogg"
        if cls.has_vorbis:
            vorbis = ["-c:a", "libvorbis"] if " libvorbis " in encoders else ["-c:a", "vorbis", "-strict", "-2"]
            cls.run_tool(["-f", "lavfi", "-i", "sine=duration=1", *vorbis, str(cls.vorbis)])

    @classmethod
    def tearDownClass(cls) -> None:
        cls.folder.cleanup()

    @classmethod
    def run_tool(cls, arguments: list[str]) -> None:
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        result = subprocess.run([cls.ffmpeg, "-v", "error", "-nostdin", "-y", *arguments],
                                capture_output=True, timeout=45, **options)
        if result.returncode:
            raise AssertionError(result.stderr.decode("utf-8", errors="replace"))

    def copy(self, source: Path, name: str) -> Path:
        target = self.root / name
        shutil.copyfile(source, target)
        return target

    def test_mp3_with_cover_art_is_a_sound_file(self) -> None:
        source = probe_media(self.cover_mp3, "Audio")
        self.assertEqual(source.media_type, "Audio")
        self.assertFalse(source.has_video)
        self.assertTrue(source.has_audio)
        self.assertEqual((source.width, source.height, source.fps), (0, 0, 0.0))  # Not the cover's 90000 fps.
        editor = Editor(Project.new("Cover"))
        editor.add_source(source)  # Used to fail: "Invalid source frame rate."
        self.assertEqual(editor.project.sources[-1].media_type, "Audio")

    def test_which_picture_streams_are_cover_art(self) -> None:
        self.assertTrue(_is_cover_picture({"codec_name": "h264", "disposition": {"attached_pic": 1}}, "Video"))
        self.assertTrue(_is_cover_picture({"codec_name": "png", "nb_frames": "1", "disposition": {}}, "Audio"))
        self.assertTrue(_is_cover_picture({"codec_name": "mjpeg", "nb_frames": "N/A"}, "Audio"))
        self.assertFalse(_is_cover_picture({"codec_name": "mjpeg", "nb_frames": "250"}, "Audio"))  # A real MJPEG video.
        self.assertFalse(_is_cover_picture({"codec_name": "png", "nb_frames": "1"}, "Image"))  # A picture file.
        self.assertFalse(_is_cover_picture({"codec_name": "h264", "disposition": {"attached_pic": 0}}, "Video"))

    def test_ogg_extensions_are_supported_for_import(self) -> None:
        self.assertIn(".ogv", VIDEO_EXTENSIONS)
        self.assertIn(".oga", AUDIO_EXTENSIONS)
        self.assertIn(".ogg", AUDIO_EXTENSIONS)
        files = [self.root / name for name in ("bin.ogv", "bin.oga")]
        for path in files:
            path.write_bytes(b"not decoded by the bin")
        result = MediaBin().import_files(files)
        self.assertEqual([(entry.path.name, entry.media_type) for entry in result.added],
                         [("bin.ogv", "Video"), ("bin.oga", "Audio")])
        self.assertEqual(result.issues, ())

    def test_theora_ogv_is_video(self) -> None:
        if not (self.has_theora and self.has_vorbis):
            self.skipTest("This FFmpeg cannot write Theora with Vorbis sound (libtheora / libvorbis missing).")
        source = probe_media(self.theora, "Video")
        self.assertEqual(source.media_type, "Video")
        self.assertTrue(source.has_video and source.has_audio)
        self.assertEqual((source.width, source.height), (160, 90))
        self.assertAlmostEqual(source.fps, 25.0)
        Editor(Project.new("Theora")).add_source(source)
        # The same Theora file named .ogg: the streams decide, even when the bin guessed Audio from the name.
        renamed = probe_media(self.copy(self.theora, "theora named.ogg"), "Audio")
        self.assertEqual(renamed.media_type, "Video")
        self.assertTrue(renamed.has_video)
        with self.assertRaises(MediaError):
            probe_media(self.theora, "Image")

    def test_vorbis_ogg_and_oga_are_sound(self) -> None:
        if not self.has_vorbis:
            self.skipTest("This FFmpeg cannot write Vorbis sound.")
        for name in ("sound.ogg", "sound copy.oga", "sound only.ogv"):
            path = self.vorbis if name == "sound.ogg" else self.copy(self.vorbis, name)
            with self.subTest(name=name):
                source = probe_media(path, "Video" if name.endswith(".ogv") else "Audio")
                self.assertEqual(source.media_type, "Audio")
                self.assertFalse(source.has_video)
                self.assertTrue(source.has_audio)


if __name__ == "__main__":
    unittest.main()
