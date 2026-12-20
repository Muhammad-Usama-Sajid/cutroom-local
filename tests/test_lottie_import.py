"""Lottie import (plan v2 Phase C): hand-made Lottie files - a moving rectangle, a scaling circle with easing, a
precomp, an unsupported text layer, masks, trim paths, gradients, a .lottie zip with a picture - parsed values,
rendered pixels at known times, the list of what is not drawn, the raster cache hit, the source in the bin and
the engine's frame. No network, no downloaded samples."""

import base64
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

import lottie_import
from lottie_import import LottieError, fitted_box, probe_lottie, read_animation, report
from effects import Graphic, validate_graphic
from graphics_renderer import is_animated, render_graphic


def transform(position=(0, 0), scale=(100, 100), rotation=0, opacity=100, anchor=(0, 0)):
    return {"a": {"a": 0, "k": list(anchor)}, "p": {"a": 0, "k": list(position)}, "s": {"a": 0, "k": list(scale)},
            "r": {"a": 0, "k": rotation}, "o": {"a": 0, "k": opacity}}


def group(*items, **tr):
    return {"ty": "gr", "it": [*items, {"ty": "tr", **transform(**tr)}]}


def rect(size=(20, 20), position=(0, 0), roundness=0):
    return {"ty": "rc", "p": {"a": 0, "k": list(position)}, "s": {"a": 0, "k": list(size)},
            "r": {"a": 0, "k": roundness}}


def fill(colour, opacity=100):
    return {"ty": "fl", "c": {"a": 0, "k": list(colour)}, "o": {"a": 0, "k": opacity}, "r": 1}


def shape_layer(name, shapes, ks, index=1, ip=0, op=20, **extra):
    return {"ty": 4, "nm": name, "ind": index, "ip": ip, "op": op, "st": 0, "sr": 1, "ks": ks, "shapes": shapes,
            **extra}


def animation(layers, assets=(), fr=10, op=20, w=100, h=100):
    return {"v": "5.7.4", "fr": fr, "ip": 0, "op": op, "w": w, "h": h, "nm": "test", "assets": list(assets),
            "layers": list(layers)}


def moving_box():
    """A red 20x20 box moving from x=20 to x=80 over the first second (linear), then holding."""
    ks = transform()
    linear = {"o": {"x": [0], "y": [0]}, "i": {"x": [1], "y": [1]}}
    ks["p"] = {"a": 1, "k": [{"t": 0, "s": [20, 50], "e": [80, 50], **linear}, {"t": 10, "s": [80, 50]}]}
    return shape_layer("Box", [group(rect(), fill([1, 0, 0, 1]))], ks, 1)


def growing_ball():
    """A blue circle at (50, 80) scaling 0 -> 100 % over the first second with an ease-in-out curve."""
    ks = transform(position=(50, 80))
    eased = {"o": {"x": [0.5], "y": [0]}, "i": {"x": [0.5], "y": [1]}}
    ks["s"] = {"a": 1, "k": [{"t": 0, "s": [0, 0], "e": [100, 100], **eased}, {"t": 10, "s": [100, 100]}]}
    ellipse = {"ty": "el", "p": {"a": 0, "k": [0, 0]}, "s": {"a": 0, "k": [30, 30]}}
    return shape_layer("Ball", [group(ellipse, fill([0, 0, 1, 1]))], ks, 2)


def text_layer():
    return {"ty": 5, "nm": "Title", "ind": 3, "ip": 0, "op": 20, "ks": transform(), "t": {"d": {"k": []}}}


def pixel(image, x, y):
    colour = image.pixelColor(x, y)
    return colour.name(), colour.alpha()


class LottieParseAndDrawTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-lottie-")
        cls.root = Path(cls.directory.name)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def write(self, name, data):
        path = self.root / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def render(self, graphic, name, time_ms, size=(100, 100)):
        return QImage(str(render_graphic(graphic, size[0], size[1], self.root / name, time_ms)))

    def test_parsed_values_easing_and_the_unsupported_list(self):
        path = self.write("moving.json", animation([moving_box(), growing_ball(), text_layer()]))
        parsed = read_animation(path)
        self.assertEqual((parsed.frame_rate, parsed.in_frame, parsed.out_frame), (10.0, 0.0, 20.0))
        self.assertEqual((parsed.width, parsed.height, parsed.duration_ms), (100, 100, 2000))
        self.assertEqual([layer.name for layer in parsed.layers], ["Box", "Ball"], "The text layer is listed, not kept")
        self.assertEqual(parsed.unsupported, {"text layers": ["Title"]})
        self.assertEqual(len(parsed.sha256), 64)
        box, ball = parsed.layers
        self.assertEqual(box.transform.position.at(5), [50.0, 50.0], "Linear: halfway at frame 5")
        self.assertEqual(box.transform.position.at(15), [80.0, 50.0], "Held after the last keyframe")
        self.assertEqual(box.transform.position.at(-3), [20.0, 50.0], "Held before the first keyframe")
        # An older export ends its keyframes with {"t": frame} alone: that key keeps its time.
        older = moving_box()
        older["ks"]["p"]["k"][1] = {"t": 10}
        old_box = read_animation(self.write("older.json", animation([older]))).layers[0]
        self.assertEqual(old_box.transform.position.at(5), [50.0, 50.0])
        self.assertEqual(old_box.transform.position.at(12), [80.0, 50.0])
        self.assertAlmostEqual(ball.transform.scale.at(5)[0], 50.0, places=3,
                               msg="A symmetric ease is 50 % at the middle")
        early = ball.transform.scale.at(2.5)[0]
        self.assertLess(early, 20.0, "Ease-in: slower than linear (25) at a quarter")
        self.assertGreater(early, 0.0)
        self.assertGreater(ball.transform.scale.at(7.5)[0], 80.0, "...and faster near the end")
        self.assertIn("text layers (Title)", report(parsed.unsupported))
        self.assertIn("does not draw these yet", report(parsed.unsupported))
        self.assertEqual(report({}), "")
        self.assertEqual(fitted_box(100, 100, (200, 100)), (50.0, 0.0, 100.0, 100.0))
        self.assertEqual(fitted_box(100, 50, None), (0.0, 0.0, 100.0, 50.0))

    def test_files_that_are_not_lottie_are_refused_in_plain_words(self):
        plain = self.write("plain.json", {"name": "a project", "clips": []})
        with self.assertRaises(LottieError) as refused:
            read_animation(plain)
        self.assertIn("not a Lottie animation", str(refused.exception))
        self.assertFalse(lottie_import.is_lottie_data({"v": "5", "fr": 30}))
        broken = self.root / "broken.json"
        broken.write_text("{not json", encoding="utf-8")
        with self.assertRaises(LottieError):
            read_animation(broken)
        with self.assertRaises(LottieError):
            read_animation(self.root / "missing.json")
        with self.assertRaises(LottieError):
            read_animation(self.write("nolength.json", animation([moving_box()], op=0)))

    def test_rendered_pixels_at_known_times(self):
        path = self.write("pixels.json", animation([moving_box(), growing_ball(), text_layer()]))
        source = probe_lottie(path, canvas=(100, 100))
        graphic = source.graphic
        self.assertEqual(graphic.kind, "lottie")
        self.assertTrue(is_animated(graphic))
        validate_graphic(graphic)
        start = self.render(graphic, "t0.png", 0.0)
        self.assertEqual(pixel(start, 20, 50), ("#ff0000", 255), "The box starts at x=20")
        self.assertEqual(pixel(start, 80, 50)[1], 0, "...and nothing is drawn at x=80 yet")
        self.assertEqual(pixel(start, 50, 80)[1], 0, "The ball has scale 0 at t=0")
        self.assertEqual(pixel(start, 2, 2)[1], 0, "Empty areas stay transparent")
        middle = self.render(graphic, "t500.png", 500.0)
        self.assertEqual(pixel(middle, 50, 50), ("#ff0000", 255), "Halfway at 0.5 s")
        self.assertEqual(pixel(middle, 20, 50)[1], 0)
        self.assertEqual(pixel(middle, 50, 80), ("#0000ff", 255), "The ball is half size: its centre is blue")
        self.assertEqual(pixel(middle, 50, 66)[1], 0, "...but 14 px up is outside the half-size ball")
        end = self.render(graphic, "t1000.png", 1000.0)
        self.assertEqual(pixel(end, 80, 50), ("#ff0000", 255), "At 1 s the box has arrived")
        self.assertEqual(pixel(end, 50, 66), ("#0000ff", 255), "...and the ball is full size (radius 15)")
        self.assertEqual(pixel(self.render(graphic, "t1900.png", 1900.0), 80, 50), ("#ff0000", 255), "Held to the end")
        again = self.render(graphic, "t1000b.png", 1000.0)
        self.assertEqual(bytes(again.constBits()), bytes(end.constBits()), "Deterministic by time")
        # Fitted into a wider box: the animation is centred, aspect kept, the rest transparent.
        wide = Graphic(**{**graphic.__dict__, "x": 0.0, "y": 0.0, "width": 200.0, "height": 100.0})
        picture = self.render(wide, "wide.png", 1000.0, size=(200, 100))
        self.assertEqual(pixel(picture, 130, 50), ("#ff0000", 255), "x=80 of the animation sits at 50 + 80")
        self.assertEqual(pixel(picture, 20, 50)[1], 0)

    def test_precomp_masks_trim_paths_gradients_and_rotation(self):
        comp = {"id": "comp_0", "layers": [shape_layer("Inner", [group(rect((20, 20)), fill([0, 1, 0, 1]))],
                                                       transform(position=(10, 10)), 1)]}
        precomp = {"ty": 0, "nm": "Pre", "ind": 1, "ip": 0, "op": 20, "st": 0, "sr": 1, "refId": "comp_0",
                   "w": 40, "h": 40, "ks": transform(position=(60, 60))}
        # A 40x40 orange box at (10..50, 10..50) masked to its left half.
        half = {"c": True, "v": [[0, 0], [30, 0], [30, 60], [0, 60]], "i": [[0, 0]] * 4, "o": [[0, 0]] * 4}
        masked = shape_layer("Masked", [group(rect((40, 40), (30, 30)), fill([1, 0.5, 0, 1]))], transform(), 2,
                             hasMask=True, masksProperties=[{"mode": "a", "inv": False, "o": {"a": 0, "k": 100},
                                                             "pt": {"a": 0, "k": half}}])
        # A horizontal stroke from (10, 90) to (90, 90), trimmed to its first half.
        line = {"ty": "sh", "ks": {"a": 0, "k": {"c": False, "v": [[10, 90], [90, 90]], "i": [[0, 0], [0, 0]],
                                                 "o": [[0, 0], [0, 0]]}}}
        stroke = {"ty": "st", "c": {"a": 0, "k": [1, 1, 1, 1]}, "o": {"a": 0, "k": 100}, "w": {"a": 0, "k": 6},
                  "lc": 1, "lj": 1}
        trim = {"ty": "tm", "s": {"a": 0, "k": 0}, "e": {"a": 0, "k": 50}, "o": {"a": 0, "k": 0}, "m": 1}
        trimmed = shape_layer("Trim", [group(line, trim, stroke)], transform(), 3)
        # A 20-px-tall gradient bar across the top: black at x=10 to white at x=90.
        gradient = {"ty": "gf", "t": 1, "s": {"a": 0, "k": [10, 0]}, "e": {"a": 0, "k": [90, 0]},
                    "o": {"a": 0, "k": 100}, "r": 1, "g": {"p": 2, "k": {"a": 0, "k": [0, 0, 0, 0, 1, 1, 1, 1]}}}
        bar = shape_layer("Bar", [group(rect((80, 10), (50, 5)), gradient)], transform(), 4)
        path = self.write("features.json", animation([precomp, masked, trimmed, bar], assets=[comp]))
        parsed = read_animation(path)
        self.assertEqual(parsed.unsupported, {})
        self.assertEqual(list(parsed.precomps), ["comp_0"])
        picture = self.render(probe_lottie(path, canvas=(100, 100)).graphic, "features.png", 500.0)
        self.assertEqual(pixel(picture, 70, 70), ("#00ff00", 255),
                         "The precomp's box: (10,10) inside + (60,60) layer position")
        self.assertEqual(pixel(picture, 55, 55)[1], 0, "Nothing left of the precomp's box")
        self.assertEqual(pixel(picture, 20, 30), ("#ff8000", 255), "The masked box shows on its left half")
        self.assertEqual(pixel(picture, 40, 30)[1], 0, "...and is cut away on the right half")
        self.assertEqual(pixel(picture, 30, 90), ("#ffffff", 255), "The trimmed stroke covers its first half")
        self.assertEqual(pixel(picture, 70, 90)[1], 0, "...not its second half")
        dark, light = picture.pixelColor(20, 5), picture.pixelColor(80, 5)
        self.assertLess(dark.red(), 60)
        self.assertGreater(light.red(), 190)
        self.assertEqual(light.alpha(), 255)
        # Rotation: a 40x4 bar through the centre turned 90 degrees stands upright.
        upright = shape_layer("Bar", [group(rect((40, 4)), fill([1, 1, 0, 1]))],
                              transform(position=(50, 50), rotation=90), 1)
        turned = self.render(probe_lottie(self.write("rotate.json", animation([upright])), canvas=(100, 100)).graphic,
                             "rotate.png", 0.0)
        self.assertEqual(pixel(turned, 50, 35), ("#ffff00", 255))
        self.assertEqual(pixel(turned, 35, 50)[1], 0)

    def test_dotlottie_zip_with_a_picture_layer(self):
        dot = QImage(10, 10, QImage.Format.Format_ARGB32)
        dot.fill(QColor("#00c000"))
        picture_path = self.root / "dot.png"
        self.assertTrue(dot.save(str(picture_path)))
        image_layer = {"ty": 2, "nm": "Dot", "ind": 1, "ip": 0, "op": 20, "st": 0, "sr": 1, "refId": "image_0",
                       "ks": transform(position=(40, 40), scale=(200, 200))}
        data = animation([image_layer],
                         assets=[{"id": "image_0", "w": 10, "h": 10, "u": "images/", "p": "dot.png", "e": 0}])
        archive = self.root / "dot.lottie"
        with zipfile.ZipFile(archive, "w") as zipped:
            zipped.writestr("manifest.json", json.dumps({"version": "1", "animations": [{"id": "dot"}]}))
            zipped.writestr("animations/dot.json", json.dumps(data))
            zipped.write(picture_path, "images/dot.png")
        parsed = read_animation(archive)
        self.assertEqual(list(parsed.images), ["image_0"])
        source = probe_lottie(archive, canvas=(100, 100))
        picture = self.render(source.graphic, "dot-frame.png", 0.0)
        self.assertEqual(pixel(picture, 50, 50), ("#00c000", 255),
                         "The 10 px picture at 200 % covers (40..60, 40..60)")
        self.assertEqual(pixel(picture, 65, 65)[1], 0)
        # The same picture embedded as a data URL in a plain .json, with the picture missing from the zip listed.
        embedded = dict(data)
        encoded = base64.b64encode(picture_path.read_bytes()).decode("ascii")
        embedded["assets"] = [{"id": "image_0", "w": 10, "h": 10, "u": "", "e": 1,
                               "p": "data:image/png;base64," + encoded}]
        inline = read_animation(self.write("embedded.json", embedded))
        self.assertEqual(list(inline.images), ["image_0"])
        missing = read_animation(self.write("nopicture.json", data))
        self.assertIn("pictures that are missing", missing.unsupported)
        with self.assertRaises(LottieError):
            read_animation(self._bad_zip())

    def _bad_zip(self):
        archive = self.root / "nothing.lottie"
        with zipfile.ZipFile(archive, "w") as zipped:
            zipped.writestr("manifest.json", "{}")
        return archive


class LottieSourceAndCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-lottie-source-")
        cls.root = Path(cls.directory.name)
        cls.path = cls.root / "box.json"
        cls.path.write_text(json.dumps(animation([moving_box(), text_layer()])), encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def test_the_file_becomes_a_source_with_its_own_length_and_transparency(self):
        from media_bin import MediaBin
        from project import Editor, Project
        result = MediaBin().import_files([self.path, self.root / "nothing.cube"])
        self.assertEqual([(entry.name, entry.media_type) for entry in result.added], [("box.json", "Lottie")])
        self.assertEqual(len(result.issues), 1)
        source = probe_lottie(self.path, canvas=(200, 100))
        self.assertEqual((source.media_type, source.has_video, source.has_audio), ("Graphic", True, False))
        self.assertEqual((source.duration_ms, source.fps, source.width, source.height), (2000, 10.0, 100, 100))
        self.assertEqual(Path(source.path), self.path.resolve())
        self.assertTrue(source.is_lottie)
        self.assertFalse(source.is_still, "A Lottie plays at its own length; it is not a 5 s still")
        box = source.graphic
        self.assertEqual((box.x, box.y, box.width, box.height), (50, 0, 100, 100), "Fitted into the 200x100 sequence")
        self.assertEqual(source.graphic.lottie["sha256"], lottie_import.read_animation(self.path).sha256)
        self.assertEqual(source.graphic.lottie["unsupported"], ["text layers"])
        self.assertIn("text layers (Title)", source.warning)
        project = Project.new()
        project.width, project.height, project.fps = 200, 100, 10
        editor = Editor(project)
        ident = editor.add_source(source)
        self.assertEqual(editor.add_source(probe_lottie(self.path, canvas=(200, 100))), ident, "The same file once")
        self.assertEqual(editor.add_source(source), ident)
        from project import Source
        with self.assertRaises(ValueError):
            editor.add_source(Source("x", "", "Title", "Graphic", 1000, True, False, graphic=Graphic(kind="text")))
        clip_ids = editor.add_sources_at([ident], "v1", 0)
        clip = editor.project.clip(clip_ids[0])
        self.assertEqual(clip.duration_ms, 2000, "Placed from the bin at the animation's length")
        editor.project.validate()
        reloaded = Project.from_dict(json.loads(json.dumps(editor.project.to_dict())))
        kept = reloaded.source(ident)
        self.assertEqual(kept.graphic.kind, "lottie")
        self.assertEqual(kept.graphic.lottie, source.graphic.lottie)
        reloaded.validate()
        with self.assertRaises(ValueError):
            validate_graphic(Graphic(kind="rectangle", lottie=source.graphic.lottie))
        with self.assertRaises(ValueError):
            validate_graphic(Graphic(kind="lottie", lottie={**source.graphic.lottie, "sha256": "short"}))
        with self.assertRaises(ValueError):
            validate_graphic(Graphic(kind="lottie", lottie=None))

    def test_the_sequence_is_cached_by_hash_size_and_rate(self):
        from composition_rendering import raster_items, render_rasters
        import media_engine as engine
        source = probe_lottie(self.path, canvas=(100, 100))
        cache = self.root / "rasters"
        engine.RASTER_CACHE_DIR = cache
        try:
            first = render_rasters(raster_items(source.id, source, 100, 100, fps=10), self.root, [], None)
            pattern = first[source.id]
            self.assertTrue(pattern.endswith("f%06d.png"))
            folder = Path(pattern).parent
            self.assertTrue(folder.name.startswith("seq-"))
            frames = sorted(folder.glob("f*.png"))
            self.assertEqual(len(frames), 20, "2 s at 10 fps")
            self.assertEqual(pixel(QImage(str(frames[0])), 20, 50), ("#ff0000", 255))
            self.assertEqual(pixel(QImage(str(frames[10])), 80, 50), ("#ff0000", 255))
            stamps = [frame.stat().st_mtime_ns for frame in frames]
            again = render_rasters(raster_items(source.id, source, 100, 100, fps=10), self.root, [], None)
            self.assertEqual(again[source.id], pattern, "A second import of the same file: the cached sequence")
            self.assertEqual([frame.stat().st_mtime_ns for frame in frames], stamps, "...with no frame rewritten")
            other = render_rasters(raster_items(source.id, source, 100, 100, fps=25), self.root, [], None)
            self.assertNotEqual(other[source.id], pattern, "Another rate is another sequence")
            self.assertEqual(len(list(Path(other[source.id]).parent.glob("f*.png"))), 50)
            changed = dict(source.graphic.lottie, sha256="0" * 64)
            edited = Graphic(**{**source.graphic.__dict__, "lottie": changed})
            from graphics_renderer import raster_digest
            self.assertNotEqual(raster_digest(edited, 100, 100, fps="10", frames=20),
                                raster_digest(source.graphic, 100, 100, fps="10", frames=20), "The file's hash keys it")
        finally:
            engine.RASTER_CACHE_DIR = None
        self.assertIs(lottie_import.animation_for(source.graphic), lottie_import.animation_for(source.graphic),
                      "The file is parsed once for every frame")

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
    def test_the_engine_shows_the_clip_at_the_right_time(self):
        import media_engine as engine
        from project import Editor, Project
        project = Project.new()
        project.width, project.height, project.fps = 100, 100, 10
        editor = Editor(project)
        ident = editor.add_source(probe_lottie(self.path, canvas=(100, 100)))
        editor.add_sources_at([ident], "v1", 0)
        frame = QImage(str(engine.render_frame(editor.project, 1000, self.root / "engine-1000.png", overwrite=True)))
        self.assertGreater(frame.pixelColor(80, 50).red(), 200, "At 1 s the box is at x=80")
        self.assertLess(frame.pixelColor(80, 50).green(), 40)
        self.assertLess(frame.pixelColor(20, 50).red(), 40, "...and x=20 is the empty (black) background")
        first = QImage(str(engine.render_frame(editor.project, 0, self.root / "engine-0.png", overwrite=True)))
        self.assertGreater(first.pixelColor(20, 50).red(), 200, "At 0 s it is at x=20")
        # An export reads the cached image sequence (f%06d.png at the sequence rate): the same places.
        import subprocess
        movie = engine.render_project(editor.project, self.root / "lottie.nut", intermediate=True)
        raw = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-i", str(movie), "-f", "rawvideo", "-pix_fmt",
                              "rgb24", "pipe:1"], check=True, capture_output=True, timeout=300,
                             **engine._process_options()).stdout
        size = 100 * 100 * 3
        frames = [raw[i:i + size] for i in range(0, len(raw), size)]
        self.assertEqual(len(frames), 20, "2 s at 10 fps")

        def red_at(frame, x, y):
            return frame[(y * 100 + x) * 3]
        self.assertGreater(red_at(frames[0], 20, 50), 200)
        self.assertLess(red_at(frames[0], 80, 50), 40)
        self.assertGreater(red_at(frames[10], 80, 50), 200)
        self.assertLess(red_at(frames[10], 20, 50), 40)
        self.assertGreater(red_at(frames[19], 80, 50), 200, "Held to the end of the animation")

    def test_the_asset_library_keeps_a_lottie_with_its_licence(self):
        from asset_library import AssetLibrary, KINDS
        self.assertEqual(KINDS["lottie"], (".json", ".lottie"))
        library = AssetLibrary(self.root / "data")
        record = library.import_file(self.path, "lottie", name="Box",
                                     provenance={"license": "CC BY 4.0", "author": "Me"})
        self.assertEqual((record["kind"], record["provenance"]["license"]), ("lottie", "CC BY 4.0"))
        self.assertTrue(library.path(record).is_file())
        self.assertEqual(probe_lottie(library.path(record)).duration_ms, 2000)
        plain = self.root / "plain.json"
        plain.write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            library.import_file(plain, "lottie")


class LottieWindowImportTests(unittest.TestCase):
    """File > Import / a drop: the window probes a Lottie entry with lottie_import and lists it in the Media Bin."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        import time
        from unittest.mock import Mock, patch
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QMessageBox
        from main_window import MainWindow
        self.directory = tempfile.TemporaryDirectory(prefix="cutroom-lottie-window-")
        self.root = Path(self.directory.name)
        self.lottie = self.root / "wave.json"
        self.lottie.write_text(json.dumps(animation([moving_box(), text_layer()])), encoding="utf-8")
        self.plain = self.root / "notes.json"
        self.plain.write_text(json.dumps({"notes": "not an animation"}), encoding="utf-8")
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window.show()
        self.app.processEvents()
        self.dialog_patch = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
        self.dialog_patch.start()

        def wait_idle(timeout=30):
            deadline = time.monotonic() + timeout
            while self.window.job and time.monotonic() < deadline:
                self.app.processEvents()
                QTest.qWait(5)
            self.app.processEvents()
            self.assertIsNone(self.window.job, "The import job did not finish in time")
        self.wait_idle = wait_idle

    def tearDown(self):
        if self.window.job:
            self.window.job.cancel()
            self.wait_idle()
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.dialog_patch.stop()
        self.directory.cleanup()

    def test_import_lists_the_animation_and_refuses_a_plain_json_in_plain_words(self):
        result = self.window.import_files([self.lottie, self.plain])
        self.assertEqual([entry.media_type for entry in result.added], ["Lottie", "Lottie"])
        self.wait_idle()
        self.window._error.assert_not_called()
        sources = self.window.editor.project.sources
        self.assertEqual([source.name for source in sources], ["wave.json"])
        source = sources[0]
        self.assertTrue(source.is_lottie)
        project = self.window.editor.project
        box = source.graphic
        self.assertEqual((box.x, box.y, box.width, box.height),
                         fitted_box(100, 100, (project.width, project.height)), "Fitted into the sequence")
        self.assertEqual(self.window.media_table.rowCount(), 1, "The Media Bin lists the animation")
        self.assertEqual(self.window.media_table.item(0, 0).text(), "wave.json")
        tooltip = self.window.media_table.item(0, 0).toolTip()
        self.assertNotIn("Missing media", tooltip)
        self.assertIn("text layers (Title)", tooltip, "The report of what is not drawn is the bin's tooltip")
        self.assertIn("Files rejected: 1", self.window.statusBar().currentMessage())
        again = self.window.import_files([self.lottie])
        self.assertEqual(again.added, ())
        self.assertEqual(again.duplicates, (str(self.lottie),))
        clips = self.window.editor.add_sources_at([source.id], "v1", 0)
        self.assertEqual(self.window.editor.project.clip(clips[0]).duration_ms, 2000)
        self.window.editor.project.validate()


if __name__ == "__main__":
    unittest.main()
