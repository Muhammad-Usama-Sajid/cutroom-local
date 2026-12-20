"""Worker-count changes must preserve raw alpha, clocks and delivered pixels."""
from copy import deepcopy
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QColor, QImage

from effects import Keyframe, new_effect
import media_engine as engine
from project import Clip, Project


@unittest.skipUnless(shutil.which("ffmpeg"), "Existing FFmpeg required")
class FilterWorkerTests(unittest.TestCase):
    def tool(self, args):
        return subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-nostdin", *args],
            capture_output=True, check=True, timeout=30, **engine._process_options()).stdout

    def test_multiframe_straight_rgba_effects_and_order_are_bit_exact(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-worker-alpha-") as directory:
            root = Path(directory)
            image = QImage(96, 64, QImage.Format.Format_RGBA8888)
            for y in range(64):
                for x in range(96):
                    image.setPixelColor(x, y, QColor(x*255//95, y*255//63,
                                        (x*17+y*23)%256, (x*5+y*7)%256))
            image.save(str(root / "alpha.png"))
            project = Project.new()
            project.width, project.height = 96, 64
            clip = Clip("c", "s", "v1", 0, 0, 1000)
            clip.effect_offset_ms = 125
            effects = [new_effect(kind) for kind in ("crop", "mask", "fade", "blur", "color", "transform")]
            effects[0].params.update(left=.13, top=.1)
            effects[1].params.update(shape="ellipse", w=.8, feather=5, invert=True)
            effects[2].params.update(in_ms=300, out_ms=400)
            effects[3].params.update(radius=3)
            effects[4].params.update(exposure=-.25, contrast=.8, temperature=.4, saturation=.8)
            effects[5].params.update(scale=1.05, rotation=3, opacity=.7)
            animated = deepcopy(effects[5])
            animated.keyframes["rotation"] = [Keyframe(0, 0, "ease_in_out"), Keyframe(600, 12)]
            animated.keyframes["opacity"] = [Keyframe(0, .2), Keyframe(600, .9)]
            independent = deepcopy(effects[4])
            independent.params["saturation"] = 1
            cases = [[effect] for effect in effects] + [[animated], [independent], effects,
                                                       list(reversed(effects)), [effects[1], independent, animated]]
            for index, case in enumerate(cases):
                filters = [item for effect in case for item in engine._effect_filters(effect, clip, project, 96, 64)]
                graph = "[0:v]format=gbrap," + ",".join(filters) + "[out]"
                outputs = []
                for count in (1, 4):
                    outputs.append(self.tool(["-loop", "1", "-framerate", "24000/1001", "-i", str(root / "alpha.png"),
                        "-filter_complex_threads", str(count), "-filter_complex", graph,
                        "-map", "[out]", "-frames:v", "5", "-pix_fmt", "rgba", "-f", "rawvideo", "pipe:1"]))
                with self.subTest(case=index):
                    self.assertEqual(len(outputs[0]), 5*96*64*4)
                    self.assertEqual(outputs[0], outputs[1], "RGBA, including translucent edges, must be bit exact")

    def test_actual_paused_and_mp4_audio_video_match_one_worker(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-worker-export-") as directory:
            root = Path(directory)
            source = root / "source.mp4"
            self.tool(["-f", "lavfi", "-i", "testsrc2=s=96x64:r=30000/1001:d=1",
                "-f", "lavfi", "-i", "sine=frequency=900:duration=1",
                "-c:v", "libx264", "-threads", "1", "-c:a", "aac", str(source)])
            project = Project.new()
            project.width, project.height, project.fps = 96, 64, "30000/1001"
            project.sources = [engine.probe_media(source)]
            effects = [new_effect(kind) for kind in ("mask", "blur", "color", "transform")]
            effects[0].params.update(w=.8, feather=5)
            effects[1].params.update(radius=3)
            effects[2].params.update(exposure=-.25, saturation=.8)
            effects[3].keyframes["rotation"] = [Keyframe(0, 0), Keyframe(600, 12)]
            effects[3].keyframes["opacity"] = [Keyframe(0, .3), Keyframe(600, .8)]
            project.clips = [Clip("c", project.sources[0].id, "v1", 17, 83, 600, effects)]
            original = deepcopy(project.to_dict())
            results = []
            # One worker everywhere vs the shipped interactive (4) and
            # background (up to 8) caps; output must stay bit exact.
            for count, background in ((1, 1), (4, engine.BACKGROUND_FILTER_THREADS)):
                with patch("media_engine.RENDER_FILTER_THREADS", count), \
                        patch("media_engine.BACKGROUND_FILTER_THREADS", background):
                    paused = []
                    for position in (17, 100, 367, 600):
                        png = engine.render_frame(project, position, root / f"{count}-{position}.png")
                        image = QImage(str(png)).convertToFormat(QImage.Format.Format_RGBA8888)
                        paused.append(bytes(image.constBits()))
                    output = engine.render_project(project, root / f"{count}.mp4")
                video = self.tool(["-i", str(output), "-an", "-pix_fmt", "rgba", "-f", "framemd5", "pipe:1"])
                audio = self.tool(["-i", str(output), "-vn", "-c:a", "pcm_s16le", "-f", "framemd5", "pipe:1"])
                results.append((paused, video, audio))
            self.assertEqual(results[0], results[1], "Pixels, decoded audio and timestamps must remain exact")
            self.assertEqual(project.to_dict(), original)


if __name__ == "__main__":
    unittest.main()
