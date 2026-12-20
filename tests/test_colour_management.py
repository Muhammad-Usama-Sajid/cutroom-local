"""Colour management (plan v2 C20, colour_management.py): the input colour space of each source, the Rec.709
working space and the baked OpenColorIO LUTs.

Detection from the probe's tags, the Media Bin's choice over it, Rec.709 / sRGB and HDR "natural" graphs byte for
byte as before, one LUT baked per recipe and reused, a valid .cube, an S-Log3 test pattern rendered close to what
OpenColorIO computes through the real paused frame and the export (and kept away from the persistent decoders),
the fallback and the warning without OpenColorIO, schema 20, the command source.color_input with its undo, the
proxies, and the Media Bin's Colour button."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QTableWidgetItem, QVBoxLayout, QWidget

import colour_management as cm
import command_catalog  # noqa: F401 - registers the commands command_layer.run calls.
import command_layer
import media_engine as engine
from project import SCHEMA_VERSION, Clip, Editor, Project, Source

OCIO = cm.ocio_version() is not None
# S-Log3 / S-Gamut3.Cine code values (8-bit RGB) of four patches: 18 % grey (S-Log3 0.41), a bright grey, a dark
# grey and a skin tone.
SLOG_PATCHES = ((0x69, 0x69, 0x69), (0x99, 0x99, 0x99), (0x40, 0x40, 0x40), (0x8C, 0x61, 0x54))
PATCH = 64  # Each patch's width in pixels.


def ffmpeg(*args):
    result = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", *map(str, args)], capture_output=True,
                            timeout=180, **engine._process_options())
    if result.returncode:
        raise AssertionError(result.stderr.decode(errors="replace")[-800:])


def source(**fields):
    values = {"media_type": "Video", "color_transfer": "", "color_primaries": "", "color_space": "",
              "color_input": ""}
    values.update(fields)
    return SimpleNamespace(**values)


def patch_colours(path, count, width):
    image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
    colours = []
    for index in range(count):
        pixel = image.pixel(index * width + width // 2, image.height() // 2)
        colours.append(((pixel >> 16) & 255, (pixel >> 8) & 255, pixel & 255))
    return colours


class DetectionTests(unittest.TestCase):
    def test_each_tag_combination(self):
        cases = [({}, "rec709"), ({"color_transfer": "bt709", "color_primaries": "bt709"}, "rec709"),
                 ({"color_transfer": "smpte2084", "color_primaries": "bt2020"}, "pq"),
                 ({"color_transfer": "arib-std-b67"}, "hlg"),
                 ({"color_transfer": "bt2020-10"}, "rec2020"), ({"color_transfer": "bt2020-12"}, "rec2020"),
                 ({"color_primaries": "bt2020", "color_transfer": "bt709"}, "rec2020"),
                 ({"color_transfer": "iec61966-2-1"}, "srgb"), ({"color_transfer": "smpte170m"}, "rec709"),
                 ({"media_type": "Graphic", "color_transfer": "smpte2084"}, "rec709")]
        for fields, expected in cases:
            with self.subTest(fields=fields):
                self.assertEqual(cm.detect(source(**fields)), expected)
                self.assertEqual(cm.input_space(source(**fields)), expected)

    def test_the_owners_choice_overrides_detection(self):
        self.assertEqual(cm.input_space(source(color_input="slog3")), "slog3")
        self.assertEqual(cm.input_space(source(color_transfer="smpte2084", color_input="pq_aces")), "pq_aces")
        self.assertEqual(cm.input_space(source(color_transfer="smpte2084", color_input="rec709")), "rec709")
        self.assertEqual(cm.input_space(source(color_input="no-such-space")), "rec709", "An unknown value: detected")
        self.assertEqual(cm.input_space(source(media_type="Graphic", color_input="slog3")), "rec709")
        self.assertFalse(cm.needs_transform(source()))
        self.assertTrue(cm.needs_transform(source(color_input="vlog")))
        self.assertIn("chosen by you", cm.describe(source(color_input="vlog")))
        self.assertIn("found in the file", cm.describe(source(color_transfer="arib-std-b67")))
        self.assertIn("Shown as it is", cm.describe(source()))

    def test_every_lut_space_has_a_recipe_and_the_natural_hdr_has_none(self):
        self.assertEqual(set(cm.LUT_SPACES) | set(cm.UNCHANGED) | set(cm.NATURAL_HDR), set(cm.INPUT_SPACES))
        for key in cm.LUT_SPACES:
            self.assertIn(cm.ACES_CONFIG, cm.recipe(key))
        for key in ("pq", "hlg", "rec709"):
            with self.assertRaises(ValueError):
                cm.recipe(key)
        self.assertFalse(hasattr(cm, "_mobius"), "The OCIO natural PQ / HLG recipe is gone (measured worse)")


class NaturalHdrAndFallbackTests(unittest.TestCase):
    def test_natural_hdr_is_todays_chain_with_and_without_opencolorio(self):
        hdr = source(color_transfer="smpte2084", color_primaries="bt2020", color_space="bt2020nc")
        hlg = source(color_transfer="arib-std-b67", color_primaries="bt2020", color_space="bt2020nc")
        for item in (hdr, hlg, SimpleNamespace(**{**vars(hdr), "color_input": "pq"})):
            self.assertEqual(cm.input_filters(item), engine.hdr_tone_map_filters(item))
            with mock.patch.object(cm, "ocio_version", return_value=None):
                self.assertEqual(cm.input_filters(item), engine.hdr_tone_map_filters(item))
            self.assertEqual(cm.warning(item), "")
        # A file without tags that the owner marks as PQ is read as PQ.
        chosen = cm.input_filters(source(color_input="pq"))
        self.assertIn("tin=smpte2084:pin=2020:min=2020_ncl", chosen)
        self.assertIn("tonemap=mobius", chosen)

    def test_without_opencolorio_logs_are_shown_as_they_are_and_film_looks_fall_back(self):
        hdr = source(color_transfer="smpte2084", color_primaries="bt2020", color_space="bt2020nc",
                     color_input="pq_aces")
        with mock.patch.object(cm, "ocio_version", return_value=None):
            self.assertIsNone(cm.lut_path("slog3"))
            self.assertEqual(cm.input_filters(source(color_input="slog3")), "")
            self.assertEqual(cm.input_filters(source(color_primaries="bt2020")), "")
            self.assertEqual(cm.input_filters(hdr), engine.hdr_tone_map_filters(hdr))
            self.assertIn("S-Log3", cm.warning(source(color_input="slog3")))
            self.assertIn("natural look", cm.warning(hdr))
            self.assertEqual(cm.warning(source()), "")
        self.assertEqual(cm.input_filters(source()), "")
        self.assertEqual(cm.input_filters(source(color_transfer="iec61966-2-1")), "")

    def test_a_failed_bake_shows_the_picture_with_the_fallback(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(cm, "CACHE_DIR", Path(folder)), \
                mock.patch.object(cm, "ocio_version", return_value="9.9.9"), \
                mock.patch.object(cm, "cube_text", side_effect=RuntimeError("broken")):
            self.assertEqual(cm.input_filters(source(color_input="vlog")), "")
            hdr = source(color_transfer="arib-std-b67", color_input="hlg_aces")
            self.assertEqual(cm.input_filters(hdr), engine.hdr_tone_map_filters(hdr))
            self.assertEqual(list(Path(folder).iterdir()), [], "No half-written LUT is left")


@unittest.skipUnless(OCIO, "OpenColorIO (optional) is not installed")
class LutBakingTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="cutroom-luts-")
        for patcher in (mock.patch.object(cm, "CACHE_DIR", Path(self.folder.name)),
                        mock.patch.dict(cm._BAKED, clear=True)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.folder.cleanup)

    def test_a_lut_is_baked_once_reused_and_baked_again_for_a_new_recipe(self):
        baked, reused = cm.STATS["baked"], cm.STATS["reused"]
        first = cm.lut_path("slog3")
        self.assertEqual(cm.STATS["baked"], baked + 1)
        self.assertEqual(cm.lut_path("slog3"), first)
        self.assertEqual((cm.STATS["baked"], cm.STATS["reused"]), (baked + 1, reused + 1))
        with mock.patch.dict(cm._BAKED, clear=True):  # A new session finds the file on disk.
            self.assertEqual(cm.lut_path("slog3"), first)
        self.assertEqual(cm.STATS["baked"], baked + 1)
        with mock.patch.object(cm, "RECIPE", cm.RECIPE + 1):
            second = cm.lut_path("slog3")
        self.assertNotEqual(second, first)
        self.assertEqual(cm.STATS["baked"], baked + 2)
        with mock.patch.object(cm, "ocio_version", return_value="99.0.0"):
            self.assertNotIn(cm.lut_path("slog3"), (first, second), "A new OpenColorIO version bakes again")
        self.assertEqual(sorted(path.name.split("-")[0] for path in Path(self.folder.name).glob("*.cube")),
                         ["slog3", "slog3", "slog3"])
        self.assertIsNone(cm.lut_path("pq"), "The natural HDR look has no LUT")
        self.assertIsNone(cm.lut_path("rec709"))

    def test_the_cube_file_is_valid(self):
        for key in ("slog3", "rec2020", "pq_aces"):
            with self.subTest(key=key):
                lines = cm.lut_path(key).read_text(encoding="ascii").splitlines()
                self.assertIn(f"LUT_3D_SIZE {cm.CUBE_SIZE}", lines)
                rows = [line for line in lines if line and not line.startswith(("#", "TITLE", "LUT_3D_SIZE"))]
                self.assertEqual(len(rows), cm.CUBE_SIZE ** 3)
                for row in rows[:: 997]:
                    values = [float(value) for value in row.split()]
                    self.assertEqual(len(values), 3)
                    self.assertTrue(all(0.0 <= value <= 1.0 for value in values), row)
                self.assertEqual(rows[0], "0.000000 0.000000 0.000000", "Black stays black")

    def test_the_rec2020_lut_keeps_greys_and_the_graph_applies_it(self):
        values = cm.lut_values("rec2020", 5)
        grey = values[2 * 25 + 2 * 5 + 2]  # The grid's centre: (0.5, 0.5, 0.5).
        self.assertTrue(all(abs(float(value) - 0.5) < 0.002 for value in grey), grey)
        red = values[4]  # (1, 0, 0): Rec.2020 red is outside Rec.709, so it is clipped to Rec.709 red.
        self.assertGreater(float(red[0]), 0.99)
        text = cm.input_filters(source(color_primaries="bt2020", color_space="bt2020nc"))
        self.assertTrue(text.startswith("scale=in_color_matrix=bt2020,format=gbrp16le,lut3d=file="), text)
        self.assertTrue(text.endswith(":interp=tetrahedral,format=gbrp,"), text)
        self.assertIn("in_color_matrix=bt709", cm.input_filters(source(color_input="slog3")))
        self.assertIn("in_color_matrix=bt2020", cm.input_filters(source(color_input="applelog")))


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class RenderPathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-colour-")
        cls.root = Path(cls.directory.name)
        colours = ";".join(f"color=c=0x{r:02x}{g:02x}{b:02x}:s={PATCH}x64:r=30:d=3[p{index}]"
                           for index, (r, g, b) in enumerate(SLOG_PATCHES))
        stack = "".join(f"[p{index}]" for index in range(len(SLOG_PATCHES)))
        # An S-Log3 camera file as Sony writes it: tagged bt709 (the log curve has no tag FFmpeg reads).
        cls.slog = cls.root / "slog3.mp4"
        ffmpeg("-f", "lavfi", "-i", f"{colours};{stack}hstack={len(SLOG_PATCHES)},format=gbrp",
               "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-c:v", "libx264", "-qp", "0",
               "-g", "15", "-pix_fmt", "yuv420p", "-color_primaries", "bt709", "-color_trc", "bt709",
               "-colorspace", "bt709", cls.slog)
        sdr = cls.root / "sdr.mp4"
        ffmpeg("-f", "lavfi", "-i", "color=c=0x757575:s=32x24:r=30:d=1[a];color=c=0xebebeb:s=32x24:r=30:d=1[b];"
               "color=c=0xea0e10:s=32x24:r=30:d=1[c];color=c=0x272727:s=32x24:r=30:d=1[d];"
               "[a][b][c][d]hstack=4,format=yuv420p", "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p", sdr)
        cls.sdr = sdr
        cls.hdr = cls.root / "hdr.mkv"
        ffmpeg("-i", sdr, "-vf", "zscale=tin=709:pin=709:min=709:rin=tv:t=linear:npl=100:p=2020,format=gbrpf32le,"
               "zscale=t=smpte2084:m=2020_ncl:r=tv:p=2020,format=yuv420p10le", "-c:v", "ffv1", "-pix_fmt",
               "yuv420p10le", "-color_primaries", "bt2020", "-color_trc", "smpte2084", "-colorspace", "bt2020nc",
               cls.hdr)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def setUp(self):
        self.luts = tempfile.TemporaryDirectory(prefix="cutroom-luts-")
        self.addCleanup(self.luts.cleanup)
        for patcher in (mock.patch.object(cm, "CACHE_DIR", Path(self.luts.name)),
                        mock.patch.object(engine, "RASTER_CACHE_DIR", Path(self.luts.name) / "rasters")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def project(self, path, width, height, color_input="", in_ms=0):
        project = Project.new()
        project.width, project.height, project.fps = width, height, 30
        project.sources = [engine.probe_media(path)]
        project.sources[0].color_input = color_input
        project.clips = [Clip("c", project.sources[0].id, "v1", 0, in_ms, 1000)]
        return project

    def graph(self, project):
        return engine._build_graph(project, project.width, project.height, include_audio=False)[1]

    def test_rec709_srgb_and_natural_hdr_graphs_are_unchanged_byte_for_byte(self):
        def old_graph(project):
            # Before C20 the hook was hdr_tone_map_filters itself.
            with mock.patch.object(engine, "source_colour_filters", engine.hdr_tone_map_filters):
                return self.graph(project)
        for path, choice in ((self.sdr, ""), (self.sdr, "rec709"), (self.sdr, "srgb"), (self.hdr, ""),
                             (self.hdr, "pq")):
            with self.subTest(path=path.name, choice=choice):
                project = self.project(path, 128, 24, choice)
                self.assertEqual(self.graph(project), old_graph(project))
        self.assertNotIn("lut3d", self.graph(self.project(self.sdr, 128, 24)))
        with mock.patch.object(cm, "ocio_version", return_value=None):
            project = self.project(self.hdr, 128, 24, "pq_aces")
            self.assertEqual(self.graph(project), old_graph(self.project(self.hdr, 128, 24)))

    @unittest.skipUnless(OCIO, "OpenColorIO (optional) is not installed")
    def test_slog3_pattern_renders_as_opencolorio_says_in_the_paused_frame_and_the_export(self):
        import numpy as np
        import PyOpenColorIO as ocio
        import frame_server
        width, count = PATCH * len(SLOG_PATCHES), len(SLOG_PATCHES)
        # The file shown as it is (Rec.709, detected): the code values the decoder gives.
        plain = self.project(self.slog, width, 64, "", in_ms=1500)
        served = frame_server.STATS["served"]
        as_is = patch_colours(engine.render_frame(plain, 300, self.root / "as-is.png", overwrite=True), count, PATCH)
        for got, want in zip(as_is, SLOG_PATCHES):
            self.assertLessEqual(max(abs(a - b) for a, b in zip(got, want)), 2, (got, want))
        if frame_server.ENABLED and frame_server.available():
            self.assertGreater(frame_server.STATS["served"], served, "A Rec.709 file is served by the decoder")
        # What OpenColorIO computes for these code values (no LUT, no 8-bit steps between).
        config = ocio.Config.CreateFromBuiltinConfig(cm.ACES_CONFIG)
        processor = config.getProcessor(ocio.DisplayViewTransform(
            "S-Log3 S-Gamut3.Cine", cm.SDR_DISPLAY, cm.SDR_VIEW)).getDefaultCPUProcessor()
        values = np.ascontiguousarray(np.array(as_is, dtype=np.float32) / 255.0)
        processor.applyRGB(values)
        expected = np.clip(np.round(values * 255.0), 0, 255).astype(int).tolist()
        log = self.project(self.slog, width, 64, "slog3", in_ms=1500)
        served = frame_server.STATS["served"]
        paused = patch_colours(engine.render_frame(log, 300, self.root / "slog3.png", overwrite=True), count, PATCH)
        self.assertEqual(frame_server.STATS["served"], served, "A converted source keeps FFmpeg's own decoding")
        for got, want in zip(paused, expected):
            self.assertLessEqual(max(abs(a - b) for a, b in zip(got, want)), 4, (got, want))
        # The flat log picture gets its contrast and colour back: brights brighter, darks darker, colour stronger.
        self.assertGreater(paused[1][0], as_is[1][0] + 20, (paused, as_is))
        self.assertLess(paused[2][0], as_is[2][0] - 20, (paused, as_is))
        self.assertGreater(paused[3][0] - paused[3][2], as_is[3][0] - as_is[3][2] + 40, (paused, as_is))
        self.assertLess(paused[2][0], paused[0][0], "Dark stays darker than grey")
        self.assertLess(paused[0][0], paused[1][0])
        self.assertGreater(paused[3][0], paused[3][2], "The skin tone stays warm")
        # The export: the same LUT in the same graph.
        exported = engine.render_project(log, self.root / "slog3-export.mp4")
        frame = self.root / "export-frame.png"
        ffmpeg("-ss", "0.3", "-i", exported, "-frames:v", "1", "-vf", "scale=in_color_matrix=bt709,format=rgb24",
               frame)
        for got, want in zip(patch_colours(frame, count, PATCH), paused):
            self.assertLessEqual(max(abs(a - b) for a, b in zip(got, want)), 4, (got, want))

    @unittest.skipUnless(OCIO, "OpenColorIO (optional) is not installed")
    def test_the_aces_film_look_for_pq_is_darker_than_natural_and_keeps_hues(self):
        natural = patch_colours(engine.render_frame(self.project(self.hdr, 128, 24), 300, self.root / "n.png",
                                                    overwrite=True), 4, 32)
        film = patch_colours(engine.render_frame(self.project(self.hdr, 128, 24, "pq_aces"), 300,
                                                 self.root / "f.png", overwrite=True), 4, 32)
        grey, white, red, dark = film
        self.assertLess(dark[0], grey[0])
        self.assertLess(grey[0], white[0])
        self.assertTrue(red[0] > 150 and red[1] < 60 and red[2] < 60, red)
        self.assertLessEqual(grey[0], natural[0][0], "The film look has darker mid-tones")
        self.assertTrue(60 <= grey[0] <= 140, grey)
        self.assertIn("lut3d", self.graph(self.project(self.hdr, 128, 24, "pq_aces")))


class ProxyTests(unittest.TestCase):
    def test_hdr_proxies_are_used_only_for_the_natural_look_and_log_proxies_keep_their_choice(self):
        import proxies
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            files = {name: folder / f"{name}.mov" for name in ("hdr", "log")}
            for path in files.values():
                path.write_bytes(b"x")
            hdr = Source("h", str(files["hdr"]), "hdr", "Video", 1000, True, False, 1920, 1080, 30.0,
                         color_transfer="smpte2084", color_primaries="bt2020", color_space="bt2020nc")
            log = Source("l", str(files["log"]), "log", "Video", 1000, True, False, 1920, 1080, 30.0,
                         color_input="slog3")
            for item in (hdr, log):
                proxies.proxy_path(folder / "proxies", item.path).parent.mkdir(parents=True, exist_ok=True)
                proxies.proxy_path(folder / "proxies", item.path).write_bytes(b"proxy")
            project = Project.new()
            project.sources = [hdr, log]
            for choice, used in (("", True), ("pq", True), ("pq_aces", False), ("rec709", False), ("hlg", False)):
                with self.subTest(choice=choice):
                    hdr.color_input = choice
                    self.assertEqual(cm.proxy_matches(hdr), used)
                    previewed, count = proxies.proxied_project(project, folder / "proxies")
                    self.assertEqual(count, 2 if used else 1)
                    shown = previewed.sources[0]
                    if used:
                        self.assertEqual((shown.color_transfer, shown.color_input), ("bt709", ""))
                        self.assertEqual(cm.input_filters(shown), "", "The proxy is SDR: never converted twice")
                    else:
                        self.assertEqual(shown.path, hdr.path, "The preview reads the original")
                    self.assertEqual(previewed.sources[1].color_input, "slog3", "A log proxy is converted like "
                                                                               "the original")
                    self.assertNotEqual(previewed.sources[1].path, log.path)


def _project_with_media():
    project = Project.new()
    project.sources = [Source("v", "C:/m/clip.mp4", "clip", "Video", 5000, True, True, 1920, 1080, 25.0),
                       Source("a", "C:/m/voice.wav", "voice", "Audio", 5000, False, True),
                       Source("p", "C:/m/photo.png", "photo", "Image", 5000, True, False, 640, 480)]
    return project


class SchemaAndCommandTests(unittest.TestCase):
    def test_schema_20_and_a_schema_19_project_loads_with_detection(self):
        self.assertGreaterEqual(SCHEMA_VERSION, 20, "color_input came with schema 20")
        project = _project_with_media()
        data = project.to_dict()
        self.assertEqual(data["schema_version"], SCHEMA_VERSION)
        self.assertEqual(data["sources"][0]["color_input"], "")
        old = dict(data, schema_version=19, sources=[{k: v for k, v in record.items() if k != "color_input"}
                                                     for record in data["sources"]])
        loaded = Project.from_dict(old)
        self.assertEqual([item.color_input for item in loaded.sources], ["", "", ""])
        data["sources"][0]["color_input"] = "vlog"
        self.assertEqual(Project.from_dict(data).sources[0].color_input, "vlog")
        for index, value in ((0, "bogus"), (0, 5), (1, "slog3")):
            broken = Project.from_dict(project.to_dict()).to_dict()
            broken["sources"][index]["color_input"] = value
            with self.subTest(index=index, value=value), self.assertRaises(ValueError):
                Project.from_dict(broken)

    def test_the_command_sets_the_space_in_one_undo_and_refuses_what_it_does_not_know(self):
        command_catalog.install_commands()
        editor = Editor(_project_with_media())
        command_layer.run(editor, "source.color_input", {"source_ids": ["v", "p"], "color_input": "slog3"})
        self.assertEqual([s.color_input for s in editor.project.sources], ["slog3", "", "slog3"])
        editor.undo()
        self.assertEqual([s.color_input for s in editor.project.sources], ["", "", ""])
        editor.redo()
        self.assertEqual(editor.project.source("v").color_input, "slog3")
        editor.set_source_color_input(["v"], "")
        self.assertEqual(editor.project.source("v").color_input, "", '"" goes back to the file\'s tags')
        with self.assertRaisesRegex(ValueError, "does not know this colour space"):
            editor.set_source_color_input(["v"], "s-log9")
        with self.assertRaisesRegex(ValueError, "no picture"):
            editor.set_source_color_input(["a"], "slog3")
        with self.assertRaises(ValueError):
            editor.set_source_color_input([], "slog3")
        self.assertEqual([s.color_input for s in editor.project.sources], ["", "", "slog3"], "Refusals change nothing")

    def test_the_catalog_lists_every_colour_space(self):
        entry = next(item for item in command_catalog.ENTRIES if item["id"] == "source.color_input")
        self.assertEqual(tuple(entry["ranges"]["color_input"]["choices"]), cm.COLOR_INPUTS)
        self.assertEqual(entry["method"], "set_source_color_input")


class _Owner(QWidget):
    """Stands in for the window: an editor and _edit (refusals reported, not raised)."""

    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.refused = []

    def _edit(self, operation):
        try:
            operation()
        except ValueError as error:
            self.refused.append(str(error))
            return False
        return True


class MediaBinColourTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from media_bin_grid import MediaBinBrowser
        from media_bin_view import MediaBinTable
        self.owner = _Owner(Editor(_project_with_media()))
        self.table = MediaBinTable(0, 1)
        self.browser = MediaBinBrowser(self.table)
        QVBoxLayout(self.owner).addWidget(self.browser)
        self.table.setRowCount(3)
        for row, item in enumerate(self.owner.editor.project.sources):
            cell = QTableWidgetItem(item.name)
            cell.setData(Qt.ItemDataRole.UserRole, item.id)
            self.table.setItem(row, 0, cell)
        self.addCleanup(self.owner.deleteLater)

    def select(self, row):
        from media_bin_grid import MediaTile
        sources = self.owner.editor.project.sources
        self.browser.set_tiles([MediaTile(s.id, s.name, s.media_type) for s in sources])
        self.table.clearSelection()
        self.table.selectRow(row)
        self.browser.update_header()

    def test_the_colour_button_lists_the_spaces_and_sets_the_choice(self):
        self.select(0)
        self.assertTrue(self.browser.colour_button.isEnabled())
        self.assertTrue(self.browser.colour_button.toolTip().startswith("Colour…"))
        self.assertIn("Rec.709 (normal video)", self.browser.header.colour_text)
        self.assertIn("found in the file", self.browser.header.colour_text)
        menu = self.browser.colour_menu()
        actions = [action for action in menu.actions() if not action.isSeparator()]
        self.assertEqual([action.data() for action in actions], list(cm.COLOR_INPUTS))
        self.assertEqual(actions[0].text(), "Detect from the file")
        self.assertTrue(actions[0].isChecked())
        next(action for action in actions if action.data() == "slog3").trigger()
        self.assertEqual(self.owner.editor.project.source("v").color_input, "slog3")
        self.assertIn("Sony S-Log3", self.browser.header.colour_text)
        self.assertIn("chosen by you", self.browser.header.colour_text)
        checked = [action.data() for action in self.browser.colour_menu().actions() if action.isChecked()]
        self.assertEqual(checked, ["slog3"])
        self.owner.editor.undo()
        self.assertEqual(self.owner.editor.project.source("v").color_input, "")

    def test_sound_has_no_colour_and_a_missing_opencolorio_is_said(self):
        self.select(1)
        self.assertFalse(self.browser.colour_button.isEnabled())
        self.assertTrue(self.browser.header.colour.isHidden())
        self.assertFalse(self.browser.set_colour("slog3"))
        self.assertEqual(self.owner.editor.project.source("a").color_input, "")
        self.select(2)
        with mock.patch.object(cm, "ocio_version", return_value=None):
            self.assertTrue(self.browser.set_colour("vlog"))
            self.assertIn("OpenColorIO is not installed", self.browser.header.colour_text)
            self.assertIn("<span", self.browser.header.colour.text(), "The warning is in the warning colour")

    def test_in_the_window_the_button_changes_the_project_with_one_undo(self):
        import main_window
        with tempfile.TemporaryDirectory(prefix="cutroom-colour-window-") as folder:
            folder = Path(folder)
            project = _project_with_media()
            for item in project.sources:
                item.path = str(folder / Path(item.path).name)
                Path(item.path).write_bytes(b"")
            window = main_window.MainWindow(data_dir=folder / "appdata", offer_recovery=False)
            try:
                window._error = mock.MagicMock()   # Previewing an empty test file may report an error.
                window.editor = Editor(project)
                window._refresh()
                browser = window.media_browser
                self.assertIs(browser._owner(), window)
                row = next(r for r in range(window.media_table.rowCount())
                           if window.media_table.item(r, 0).data(Qt.ItemDataRole.UserRole) == "v")
                # The row's tooltip names the colour space and who chose it (media_bin_view.colour_line).
                self.assertIn("Colour: Rec.709 (normal video) (found in the file)",
                              window.media_table.item(row, 0).toolTip())
                sound = next(r for r in range(window.media_table.rowCount())
                             if window.media_table.item(r, 0).data(Qt.ItemDataRole.UserRole) == "a")
                self.assertNotIn("Colour:", window.media_table.item(sound, 0).toolTip(), "Sound has no colour")
                window.media_table.selectRow(row)
                self.assertTrue(browser.set_colour("dlog"))
                self.assertEqual(window.editor.project.source("v").color_input, "dlog")
                self.assertIn("DJI D-Log", browser.header.colour_text)
                row = next(r for r in range(window.media_table.rowCount())
                           if window.media_table.item(r, 0).data(Qt.ItemDataRole.UserRole) == "v")
                self.assertIn("(chosen by you)", window.media_table.item(row, 0).toolTip())
                window.editor.undo()
                self.assertEqual(window.editor.project.source("v").color_input, "")
            finally:
                window.live_preview.stop()
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                self.app.processEvents()

    def test_a_lone_browser_without_a_window_has_no_colour_button_action(self):
        from media_bin_grid import MediaBinBrowser
        from media_bin_view import MediaBinTable
        lone = MediaBinBrowser(MediaBinTable(0, 1))
        lone.update_header()
        self.assertFalse(lone.colour_button.isEnabled())
        self.assertFalse(lone.set_colour("slog3"))
        lone.deleteLater()


if __name__ == "__main__":
    unittest.main()
