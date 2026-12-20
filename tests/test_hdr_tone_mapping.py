"""HDR (PQ / HLG) phone footage: imported, shown and exported tone-mapped to Rec.709 SDR.

SDR colour patches are round-tripped through PQ / BT.2020 10-bit; the editor's
render of the HDR file must come back close to the SDR original (mid-tones kept,
highlights compressed, hues kept), the proxy must be SDR and never mapped twice,
and SDR sources keep the exact graph they had."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage

import media_engine as engine
from project import Clip, Editor, Project
from proxies import make_proxy, proxied_project

PATCHES = {"grey": (16, (117, 117, 117)), "white": (48, (235, 235, 235)), "red": (80, (234, 14, 16)),
           "dark": (112, (39, 39, 39))}


def run(args):
    result = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", *args], capture_output=True, timeout=120,
                            **engine._process_options())
    if result.returncode:
        raise AssertionError(result.stderr.decode(errors="replace")[-800:])


def patch_colours(path):
    image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
    colours = {}
    for name, (x, _expected) in PATCHES.items():
        pixel = image.pixel(x, image.height() // 2)
        colours[name] = ((pixel >> 16) & 255, (pixel >> 8) & 255, pixel & 255)
    return colours


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class HdrToneMappingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-hdr-")
        cls.root = Path(cls.directory.name)
        source = ("color=c=0x757575:s=32x24:r=30:d=1[a];color=c=0xebebeb:s=32x24:r=30:d=1[b];"
                  "color=c=0xea0e10:s=32x24:r=30:d=1[c];color=c=0x272727:s=32x24:r=30:d=1[d];"
                  "[a][b][c][d]hstack=4,format=yuv420p")
        cls.sdr = cls.root / "sdr.mp4"
        run(["-f", "lavfi", "-i", source, "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p", str(cls.sdr)])
        cls.hdr = cls.root / "hdr.mkv"
        run(["-i", str(cls.sdr), "-vf", "zscale=tin=709:pin=709:min=709:rin=tv:t=linear:npl=100:p=2020,format=gbrpf32le,"
             "zscale=t=smpte2084:m=2020_ncl:r=tv:p=2020,format=yuv420p10le",
             "-c:v", "ffv1", "-pix_fmt", "yuv420p10le", "-color_primaries", "bt2020", "-color_trc", "smpte2084",
             "-colorspace", "bt2020nc", str(cls.hdr)])

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def project(self, path):
        project = Project.new()
        project.width, project.height, project.fps = 128, 24, 30
        project.sources = [engine.probe_media(path)]
        project.clips = [Clip("c", project.sources[0].id, "v1", 0, 0, 1000)]
        return project

    def render(self, project, name):
        return patch_colours(engine.render_frame(project, 300, self.root / f"{name}.png", overwrite=True))

    def assert_close(self, colours, name, tolerance=4):
        for patch, (_x, expected) in PATCHES.items():
            if patch == "white":
                # Video white (100 nits) sits just under the knee: measured 231 (235 in the SDR original).
                self.assertTrue(225 <= colours[patch][0] <= 245 and max(colours[patch]) - min(colours[patch]) <= 3,
                                (name, patch, colours[patch]))
            elif patch == "red":
                red, green, blue = colours[patch]
                self.assertTrue(red >= 220 and green <= 40 and blue <= 40, (name, patch, colours[patch]))
            else:
                for got, want in zip(colours[patch], expected):
                    self.assertLessEqual(abs(got - want), tolerance, (name, patch, colours[patch], expected))

    def test_probe_records_hdr_metadata_and_graph_tone_maps_only_hdr(self):
        hdr = engine.probe_media(self.hdr)
        sdr = engine.probe_media(self.sdr)
        self.assertEqual((hdr.color_transfer, hdr.color_primaries, hdr.color_space), ("smpte2084", "bt2020", "bt2020nc"))
        self.assertTrue(hdr.is_hdr)
        self.assertIn("HDR", hdr.warning)
        self.assertFalse(sdr.is_hdr)
        self.assertEqual(engine.hdr_tone_map_filters(sdr), "")
        chain = engine.hdr_tone_map_filters(hdr)
        self.assertIn("tonemap=mobius", chain)
        self.assertIn("tin=smpte2084:pin=2020:min=2020_ncl", chain)
        _inputs, graph = engine._build_graph(self.project(self.hdr), 128, 24, include_audio=False)
        self.assertEqual(graph.count("tonemap="), 1)
        with engine.fast_effects():
            _inputs, live = engine._build_graph(self.project(self.hdr), 128, 24, include_audio=False)
        self.assertEqual(live.count("tonemap="), 1, "Live playback maps the same way")
        _inputs, plain = engine._build_graph(self.project(self.sdr), 128, 24, include_audio=False)
        self.assertNotIn("zscale", plain, "SDR sources keep their exact graph")

    def test_hdr_frame_matches_the_sdr_original(self):
        reference = self.render(self.project(self.sdr), "sdr")
        self.assert_close(reference, "sdr reference", tolerance=3)
        mapped = self.render(self.project(self.hdr), "hdr")
        self.assert_close(mapped, "tone-mapped hdr")
        for patch in ("grey", "dark"):
            for got, want in zip(mapped[patch], reference[patch]):
                self.assertLessEqual(abs(got - want), 4, (patch, mapped[patch], reference[patch]))
        # The saved project round-trips the colour metadata.
        reopened = Project.from_dict(self.project(self.hdr).to_dict())
        self.assertTrue(reopened.sources[0].is_hdr)

    def test_proxy_is_sdr_and_is_not_mapped_twice(self):
        project = self.project(self.hdr)
        # A Full HD HDR clip so a proxy is possible (the short side shrinks to 540).
        big = self.root / "big.mkv"
        run(["-i", str(self.hdr), "-vf", "scale=1920:1080:flags=neighbor,setsar=1", "-c:v", "ffv1", "-pix_fmt", "yuv420p10le",
             "-color_primaries", "bt2020", "-color_trc", "smpte2084", "-colorspace", "bt2020nc", str(big)])
        project.width, project.height = 1920, 1080
        project.sources = [engine.probe_media(big)]
        project.clips = [Clip("c", project.sources[0].id, "v1", 0, 0, 1000)]
        proxy = make_proxy(project.sources[0], self.root / "proxies")
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=color_transfer,pix_fmt", "-of", "csv=p=0",
                                str(proxy)], capture_output=True, text=True, **engine._process_options()).stdout
        self.assertIn("bt709", probe)
        previewed, count = proxied_project(project, self.root / "proxies")
        self.assertEqual(count, 1)
        self.assertFalse(previewed.sources[0].is_hdr, "The proxy is SDR: no second tone map")
        self.assertTrue(project.sources[0].is_hdr, "The project itself still knows the original is HDR")
        original = engine.render_frame(project, 300, self.root / "big-original.png", height=72, overwrite=True)
        via_proxy = engine.render_frame(previewed, 300, self.root / "big-proxy.png", height=72, overwrite=True)
        first = QImage(str(original)).convertToFormat(QImage.Format.Format_RGB888)
        second = QImage(str(via_proxy)).convertToFormat(QImage.Format.Format_RGB888)
        self.assertEqual(first.size(), second.size())
        quarter = first.width() // 4
        for index in range(4):  # Centre of each colour patch.
            x, y = quarter * index + quarter // 2, first.height() // 2
            a, b = first.pixel(x, y), second.pixel(x, y)
            for shift in (16, 8, 0):
                self.assertLessEqual(abs(((a >> shift) & 255) - ((b >> shift) & 255)), 8, (index, hex(a), hex(b)))
            self.assertLessEqual(abs(((a >> 16) & 255) - PATCHES[("grey", "white", "red", "dark")[index]][1][0]), 12)


if __name__ == "__main__":
    unittest.main()
