"""A render whose FFmpeg crashed (an access violation) runs once more (20 Nov 2026: FFmpeg 9.0.2's arnndn - RNNoise,
in the voice chains - crashed in 3 of 50 runs of the same chain on the owner's IMG_7232, never the same run twice;
one crash lost a whole export). A real refusal is never repeated, nor a render fed through its standard input."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import media_engine
from media_engine import FFmpegCrashed, MediaError


class RenderCrashRetryTests(unittest.TestCase):
    def test_a_crash_runs_once_more(self):
        with mock.patch.object(media_engine, "_run_render_once", side_effect=[FFmpegCrashed("crash"), "done"]) as once:
            self.assertEqual(media_engine._run_render(["ffmpeg"], 1000, Path("x.log"), None, None), "done")
        self.assertEqual(once.call_count, 2)

    def test_a_refusal_or_a_fed_render_is_not_repeated(self):
        with mock.patch.object(media_engine, "_run_render_once", side_effect=MediaError("bad media")) as once:
            with self.assertRaises(MediaError):
                media_engine._run_render(["ffmpeg"], 1000, Path("x.log"), None, None)
        self.assertEqual(once.call_count, 1)
        with mock.patch.object(media_engine, "_run_render_once", side_effect=FFmpegCrashed("crash")) as once:
            with self.assertRaises(FFmpegCrashed):
                media_engine._run_render(["ffmpeg"], 1000, Path("x.log"), None, None, feed=object())
        self.assertEqual(once.call_count, 1)

    @unittest.skipUnless(os.name == "nt", "Windows exit codes")
    def test_a_process_that_dies_of_an_access_violation_is_a_crash(self):
        folder = Path(tempfile.mkdtemp(prefix="cutroom-crash-"))
        command = [sys.executable, "-c", "import os; os._exit(-1073741819)"]
        with self.assertRaises(FFmpegCrashed):
            media_engine._run_render_once(command, 1000, folder / "render.log", None, None)
        refused = [sys.executable, "-c", "import os; os._exit(1)"]
        with self.assertRaises(MediaError) as caught:
            media_engine._run_render_once(refused, 1000, folder / "render2.log", None, None)
        self.assertNotIsInstance(caught.exception, FFmpegCrashed)


if __name__ == "__main__":
    unittest.main()
