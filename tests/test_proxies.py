"""Preview proxies: exact-aspect sizes; packet timing identical to the original for an
audio/video offset at 29.97, variable frame timing and a rotated phone clip; the proxied
preview shows the SAME source frame as the original at many positions; separate cache
identity; a changed original invalidates its proxy; a timing mismatch is refused and
leaves nothing behind; export reads originals; window toggle and Create action."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import media_engine as engine
import proxies
from frame_identity import visual_frame_identity
from project import Clip, Editor, Project


def tool(args):
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", *args], check=True, capture_output=True,
                   timeout=120, **engine._process_options())


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg needed")
class ProxyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-proxies-")
        root = cls.root = Path(cls.directory.name)
        # Each frame has its own flat grey (16 + 6n), so the frame shown is identifiable.
        tool(["-f", "lavfi", "-i", "color=c=gray:s=1280x720:r=30000/1001:d=1.2,format=yuv420p,"
              "geq=lum='16+6*N':cb=128:cr=128", "-c:v", "libx264", "-qp", "0", "-bf", "2", "-g", "12",
              str(root / "v.mp4")])
        tool(["-f", "lavfi", "-i", "sine=f=440:d=1.4:r=48000", "-c:a", "aac", str(root / "a.m4a")])
        # Video starts 137 ms after the audio (not a whole frame), as phones often do.
        tool(["-itsoffset", "0.137", "-i", str(root / "v.mp4"), "-i", str(root / "a.m4a"),
              "-map", "0:v", "-map", "1:a", "-c", "copy", str(root / "offset.mp4")])
        tool(["-display_rotation", "90", "-i", str(root / "offset.mp4"), "-c", "copy", str(root / "rotated.mp4")])
        tool(["-i", str(root / "offset.mp4"), "-vf", "setpts='PTS+0.004*sin(N)/TB'", "-fps_mode", "passthrough",
              "-c:v", "libx264", "-qp", "0", "-bf", "2", "-c:a", "copy", str(root / "vfr.mp4")])

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def proxy_dir(self):
        return Path(tempfile.mkdtemp(prefix="p", dir=self.root))

    def test_exact_aspect_dimensions(self):
        cases = {(3840, 2160): (960, 540), (1920, 1080): (960, 540), (1080, 1920): (540, 960),
                 (1080, 2340): (540, 1170), (2560, 1080): (1280, 540), (1280, 720): (960, 540),
                 (640, 360): None, (1918, 1080): None, (0, 10): None}
        for size, expected in cases.items():
            self.assertEqual(proxies.proxy_dimensions(*size), expected, size)

    def test_timing_identical_and_same_frames_in_preview(self):
        folder = self.proxy_dir()
        for name in ("offset.mp4", "vfr.mp4", "rotated.mp4"):
            source = engine.probe_media(self.root / name)
            original_bytes = (self.root / name).read_bytes()
            path = proxies.make_proxy(source, folder)
            self.assertEqual(proxies.ready_proxy(folder, source), path)
            self.assertEqual(proxies.packet_timing(proxies._probe(path)),
                             proxies.packet_timing(proxies._probe(source.path)), name)
            made = engine.probe_media(path)
            expected = (540, 960) if name == "rotated.mp4" else (960, 540)
            self.assertEqual((made.width, made.height), expected, "Upright, exact aspect")
            self.assertEqual((self.root / name).read_bytes(), original_bytes, "Original only read")
            stamp = path.stat().st_mtime_ns
            self.assertEqual(proxies.make_proxy(source, folder), path)
            self.assertEqual(path.stat().st_mtime_ns, stamp, "Reused, not remade")

            project = Project.new()
            project.width, project.height, project.fps = 1280, 720, 30
            project.sources = [source]
            # Two clips: one from the start, one with an in-point inside the clip.
            project.clips = [Clip("a", source.id, "v1", 0, 0, 600), Clip("b", source.id, "v1", 600, 450, 600)]
            proxied, count = proxies.proxied_project(project, folder)
            self.assertEqual(count, 1)
            self.assertEqual(project.sources[0].path, source.path, "The edited project is untouched")
            for at in (0, 100, 140, 180, 333, 500, 599, 600, 700, 1001, 1150):
                if name == "rotated.mp4":
                    break  # Rotation is checked by size above; greys are identical after rotation.
                pixels = []
                for candidate in (project, proxied):
                    image = QImage(str(engine.render_frame(candidate, at, self.root / f"f{os.urandom(4).hex()}.png",
                                                           height=360)))
                    pixels.append(image.pixelColor(320, 180).red())
                self.assertLessEqual(abs(pixels[0] - pixels[1]), 2, (name, at, pixels))
            self.assertNotEqual(visual_frame_identity(project, 500, height=360)[0],
                                visual_frame_identity(proxied, 500, height=360)[0], "Separate cache identity")

    def test_changed_original_mismatch_refused_and_small_or_audio(self):
        folder = self.proxy_dir()
        copy = self.root / "copy.mp4"
        shutil.copyfile(self.root / "offset.mp4", copy)
        source = engine.probe_media(copy)
        proxies.make_proxy(source, folder)
        self.assertIsNotNone(proxies.ready_proxy(folder, source))
        stat = copy.stat()
        os.utime(copy, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
        self.assertIsNone(proxies.ready_proxy(folder, source), "A changed original never matches an old proxy")
        holder = Project.new()
        holder.sources = [source]
        self.assertEqual(proxies.proxied_project(holder, folder)[1], 0)

        real = proxies.packet_timing
        calls = []

        def drifted(info):
            calls.append(1)
            timing = real(info)
            if len(calls) == 1:  # The proxy is measured first.
                timing["video"] = [t + 3533 for t in timing["video"]]
            return timing
        with patch.object(proxies, "packet_timing", drifted):
            with self.assertRaises(engine.MediaError):
                proxies.make_proxy(source, folder)
        self.assertIsNone(proxies.ready_proxy(folder, source))
        self.assertEqual([p.name for p in folder.iterdir() if p.name.startswith(".")], [], "No leftovers")

        small = self.root / "small.mp4"
        tool(["-f", "lavfi", "-i", "color=c=red:s=320x180:d=0.5", "-c:v", "libx264", str(small)])
        with self.assertRaises(ValueError):
            proxies.make_proxy(engine.probe_media(small), folder)
        with self.assertRaises(ValueError):
            proxies.make_proxy(engine.probe_media(self.root / "a.m4a"), folder)

    def test_window_toggle_create_action_and_export_reads_originals(self):
        import main_window
        data = Path(tempfile.mkdtemp(prefix="w", dir=self.root))
        window = main_window.MainWindow(data_dir=data, offer_recovery=False)
        try:
            source = engine.probe_media(self.root / "offset.mp4")
            project = Project.new()
            project.width, project.height, project.fps = 1280, 720, 30
            project.sources = [source]
            project.clips = [Clip("a", source.id, "v1", 0, 0, 1000)]
            window.editor = Editor(project)
            self.assertIs(window._preview_project(project), project, "No proxy yet")
            cancel = threading.Event()
            window._start_job = lambda work, done, label, kind: done(work(cancel, lambda value: None))
            window.create_proxies()
            proxied = window._preview_project(project)
            self.assertEqual(Path(proxied.sources[0].path).parent, data / "proxies")
            window.use_proxies.setChecked(False)
            self.assertIs(window._preview_project(project), project, "Proxies off: originals")
            window.use_proxies.setChecked(True)
            # Export and frame export render the editor's project itself: originals.
            self.assertEqual(window.editor.project.sources[0].path, source.path)
            arguments = engine._build_graph(window.editor.project, 1280, 720)[0]
            self.assertIn(source.path, arguments)
            self.assertNotIn(str(data / "proxies"), " ".join(arguments))
        finally:
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
