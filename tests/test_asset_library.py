"""Asset library: copies with provenance, search across assets and presets, apply; since step 12 (the Asset Hub,
docs/ASSET_HUB.md) video and audio kinds, the licence fields of the provenance, and recolor_image."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import asset_library
from asset_library import AssetLibrary
from preset_store import PresetStore
from project import Editor, Source

CUBE = "TITLE \"teal\"\nLUT_3D_SIZE 2\n" + "\n".join(f"{r} {g} {b}" for b in (0, 1) for g in (0, 1) for r in (0, 1)) + "\n"


class AssetLibraryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-assets-")
        self.root = Path(self.temporary.name)
        self.cube = self.root / "Teal Orange ü.cube"
        self.cube.write_text(CUBE, encoding="utf-8")

    def tearDown(self):
        self.temporary.cleanup()

    def test_import_copies_with_provenance_search_update_remove(self):
        library = AssetLibrary(self.root / "data")
        before = self.cube.read_bytes()
        record = library.import_file(self.cube, "lut", tags=["cinematic"],
                                     provenance={"license": "CC BY 4.0", "author": "Jane", "source": "freepik.com"})
        copy = library.path(record)
        self.assertTrue(copy.is_file())
        self.assertNotEqual(copy.resolve(), self.cube.resolve())
        self.assertEqual(self.cube.read_bytes(), before, "Original untouched")
        presets = PresetStore(self.root / "presets")
        presets.save_preset("effect", "Soft blur", {"kind": "blur", "params": {"radius": 3.0}, "keyframes": {}}, tags=["cinematic"])
        found = library.search("cinematic", presets.list_presets())
        self.assertEqual(sorted(r["kind"] for r in found), ["effect", "lut"])
        self.assertEqual([r["name"] for r in library.search("cc by jane")], ["Teal Orange ü"])
        self.assertEqual(library.search("nothing-matches"), [])
        library.update(record["id"], tags=["teal", " ", "orange"], provenance={"license": "CC0"})
        self.assertEqual(library.assets()[0]["tags"], ["teal", "orange"])
        self.assertIn("CC0", library.search("cc0")[0]["detail"])
        copy.unlink()
        self.assertTrue(library.search("teal")[0]["missing"])
        library.remove(record["id"])
        self.assertEqual(library.assets(), [])
        self.assertTrue(self.cube.is_file())

    def test_rejects_wrong_or_invalid_files(self):
        library = AssetLibrary(self.root / "data")
        bad = self.root / "notes.cube"
        bad.write_text("just text", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "LUT_3D_SIZE"):
            library.import_file(bad, "lut")
        with self.assertRaises(ValueError):
            library.import_file(self.cube, "image")

    def picture(self, name="icon.png"):
        """An 8 x 4 picture: the left half white and opaque, the right half mid grey and part transparent."""
        from PySide6.QtGui import QColor, QImage
        image = QImage(8, 4, QImage.Format.Format_ARGB32)
        image.fill(QColor(0, 0, 0, 0))
        for x in range(4):
            for y in range(4):
                image.setPixelColor(x, y, QColor(255, 255, 255, 255))
                image.setPixelColor(x + 4, y, QColor(128, 128, 128, 200))
        path = self.root / name
        image.save(str(path))
        return path

    def sound(self, name="beep.wav", seconds=0.1):
        path = self.root / name
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(8000)
            handle.writeframes(b"\0\0" * int(8000 * seconds))
        return path

    def test_video_and_audio_are_kinds_and_the_provenance_has_the_licence_fields(self):
        """Step 12: video and audio files are copied like pictures (no format check), and every record carries the
        credit line, the licence URL, the item's id at its source and the use it allows."""
        library = AssetLibrary(self.root / "data")
        self.assertEqual(asset_library.KINDS["video"], (".mp4", ".mov", ".webm", ".mkv"))
        self.assertEqual(asset_library.KINDS["audio"], (".mp3", ".wav", ".ogg", ".flac", ".m4a"))
        self.assertEqual(asset_library.PROVENANCE_FIELDS,
                         ("source", "author", "license", "url", "credit", "licence_url", "source_id", "use"))
        self.assertEqual(asset_library.MEDIA_KINDS, ("image", "video", "audio"))
        clip = self.root / "clip.mp4"
        clip.write_bytes(b"\0" * 64)  # Copied as it is: the library checks icons and LUTs, not media files.
        provenance = {"source": "Pixabay", "author": "Jane", "license": "Pixabay Content License",
                      "url": "https://pixabay.com/videos/1", "credit": "", "source_id": "12345", "use": "commercial",
                      "licence_url": "https://pixabay.com/service/license-summary/"}
        audio = library.import_file(self.sound(), "audio", tags=["beep"], provenance=provenance)
        video = library.import_file(clip, "video", name="Blue clip", provenance={"use": "noncommercial"})
        self.assertEqual(audio["provenance"], provenance)
        self.assertEqual((video["provenance"]["use"], video["provenance"]["credit"]), ("noncommercial", ""))
        self.assertTrue(library.path(audio).is_file())
        self.assertEqual((library.path(audio).parent.name, library.path(video).suffix), ("audios", ".mp4"))
        self.assertEqual([r["name"] for r in library.search("", kinds=["video"])], ["Blue clip"])
        self.assertEqual([r["id"] for r in library.search("12345")], [audio["id"]], "The source id is searchable")
        self.assertEqual(library.get(audio["id"])["id"], audio["id"])
        self.assertEqual(library.path(audio["id"]), library.path(audio), "path() takes a record or an id")
        with self.assertRaisesRegex(ValueError, "no longer in the library"):
            library.get("nope")
        with self.assertRaises(ValueError):
            library.import_file(self.sound("other.wav"), "video")
        # add(): the api.asset_library shape on the core class (an extension's own fixture library).
        added = library.add(self.sound("other.wav"), "audio", name="  Other  ", tags=("x",),
                            provenance={"use": "unknown"})
        self.assertEqual((added["name"], added["tags"], added["provenance"]["use"]), ("Other", ["x"], "unknown"))

    def test_records_written_before_step_12_read_the_new_fields_as_empty(self):
        library = AssetLibrary(self.root / "data")
        record = library.import_file(self.cube, "lut", provenance={"license": "CC0", "author": "Jane"})
        data = json.loads(library.index.read_text(encoding="utf-8"))
        old = {"source": "", "author": "Jane", "license": "CC0", "url": ""}  # A record written before step 12.
        data["assets"][0]["provenance"] = old
        library.index.write_text(json.dumps(data), encoding="utf-8")
        stored = library.get(record["id"])
        self.assertEqual(stored["provenance"], {**old, "credit": "", "licence_url": "", "source_id": "", "use": ""})
        self.assertEqual(library.assets()[0]["provenance"]["use"], "")
        self.assertIn("license: CC0", library.search("jane")[0]["detail"])
        library.update(record["id"], provenance={**stored["provenance"], "credit": "LUT by Jane"})
        self.assertEqual(library.get(record["id"])["provenance"]["credit"], "LUT by Jane")

    def test_recolor_image_keeps_brightness_and_transparency(self):
        """Step 12: a raster icon in one colour. White takes the colour, grey takes it at half brightness, the
        alpha stays; provenance and tags are inherited and the record names its origin."""
        from PySide6.QtGui import QImage
        library = AssetLibrary(self.root / "data")
        record = library.import_file(self.picture(), "image", tags=["ui"], provenance={"license": "CC0"})
        tinted = library.recolor_image(record["id"], "#ff8800")
        self.assertEqual((tinted["kind"], tinted["derived_from"], tinted["tags"]), ("image", record["id"], ["ui"]))
        self.assertEqual((tinted["provenance"]["license"], tinted["name"]), ("CC0", "icon #ff8800"))
        image = QImage(str(library.path(tinted))).convertToFormat(QImage.Format.Format_RGBA8888)
        white = image.pixelColor(1, 1)
        self.assertEqual((white.red(), white.green(), white.blue(), white.alpha()), (255, 136, 0, 255))
        grey = image.pixelColor(6, 1)
        self.assertEqual((grey.red(), grey.green(), grey.blue(), grey.alpha()), (128, 68, 0, 200))
        self.assertEqual(library.variants(record["id"]), [tinted])
        with self.assertRaisesRegex(ValueError, "#RRGGBB"):
            library.recolor_image(record["id"], "orange")
        with self.assertRaisesRegex(ValueError, "image asset"):
            library.recolor_image(library.import_file(self.cube, "lut")["id"], "#ff8800")
        self.assertEqual(library.recolor_image(record["id"], "#0000ff", name="Blue icon")["name"], "Blue icon")

    def test_apply_video_and_audio_assets_go_to_the_media_bin(self):
        """Step 12: apply_library_asset places a library video or sound in the Media Bin through the app's import
        (probe, content policy), as it does a picture."""
        from content_policy import Verdict
        from main_window import MainWindow
        from media_engine import discover_tools
        ffmpeg, _ffprobe = discover_tools()
        clip = self.root / "blue.mp4"
        subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "color=c=blue:s=64x36:d=1:r=10", "-pix_fmt", "yuv420p", str(clip)],
                       check=True, capture_output=True, timeout=120)
        window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        try:
            library = window.asset_library()
            video = library.import_file(clip, "video", name="Blue")
            audio = library.import_file(self.sound("tone.wav", seconds=1.0), "audio", name="Tone")
            checked = []

            def check_file(path, **_options):
                checked.append(Path(path).name)
                return Verdict("ok", 0.0)
            with patch.object(window.content_policy, "check_file", side_effect=check_file):
                for record in (video, audio):
                    entry = next(e for e in library.search(record["name"]) if e["id"] == record["id"])
                    self.assertTrue(window.apply_library_asset(entry))
                    deadline = time.monotonic() + 60
                    while window.job and time.monotonic() < deadline:
                        self.app.processEvents()
                        time.sleep(0.02)
                    self.app.processEvents()
            names = sorted(Path(source.path).name for source in window.editor.project.sources)
            self.assertEqual(names, sorted([library.path(video).name, library.path(audio).name]))
            self.assertEqual(sorted(s.media_type for s in window.editor.project.sources), ["Audio", "Video"])
            self.assertEqual(sorted(checked), names, "Both went through the content policy")
        finally:
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_apply_lut_to_selected_clip_is_one_undo(self):
        from main_window import MainWindow
        window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        try:
            editor = Editor()
            editor.add_source(Source(id="s", path=str(self.root / "a.mp4"), name="a", media_type="Video", duration_ms=9000,
                                     has_video=True, has_audio=False, width=64, height=36, fps=30))
            track = next(t.id for t in editor.project.tracks if t.kind == "Video")
            clip = editor.add_clip("s", track, 0, 0, 3000)
            window.editor = editor
            window._refresh()
            window.timeline.set_selected(clip)
            record = window.asset_library().import_file(self.cube, "lut")
            entry = window.asset_library().search(record["name"])[0]
            depth = len(window.editor._undo)
            self.assertTrue(window.apply_library_asset(entry))
            effect = window.editor.project.clip(clip).effects[-1]
            self.assertEqual((effect.kind, Path(effect.params["path"]).name), ("lut", Path(window.asset_library().path(record)).name))
            self.assertEqual(len(window.editor._undo), depth + 1)
        finally:
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
