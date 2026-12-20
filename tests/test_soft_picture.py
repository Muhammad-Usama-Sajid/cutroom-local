"""The finished file's check finds a blurred speaker (the owner's review, 18 Nov 2026, step c: "checks on the
finished file"): in IMG_7232 a background blur whose mask lost him blurred his face from 0:19 to the end, and no
check said so. export_audit.soft_picture compares the speaker's area of the file with the same moment of the
original video."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import export_audit  # noqa: E402
from media_engine import discover_tools, probe_media  # noqa: E402
from project import Editor, Project  # noqa: E402

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
FACTS = {"source_spans": [[0, 30000, "talk.mp4", 0, 1.0]], "offset_ms": 0, "duration_ms": 30000}


def fake(source=300.0, output=None):
    """A sharpness(path, at_ms) stand-in: the source always ``source``; the file ``output(at_ms)``."""
    def sharpness(path, at_ms):
        return source if path == "talk.mp4" else output(at_ms)
    return sharpness


class SoftPictureTests(unittest.TestCase):
    def test_a_run_of_blurred_moments_is_found(self):
        runs = export_audit.soft_picture("out.mp4", FACTS, sharpness=fake(output=lambda at: 6.0 if at > 10000
                                                                           else 250.0))
        self.assertEqual(len(runs), 1, runs)
        self.assertGreater(runs[0][0], 10000)
        self.assertGreaterEqual(runs[0][1], 25000)

    def test_one_soft_moment_a_background_blur_or_a_soft_original_is_no_problem(self):
        once = export_audit.soft_picture("out.mp4", FACTS, sharpness=fake(output=lambda at: 6.0 if 9000 < at < 12000
                                                                           else 250.0))
        self.assertEqual(once, [], "One moment alone (a whip, a flash) is not a blurred speaker")
        background = export_audit.soft_picture("out.mp4", FACTS, sharpness=fake(output=lambda at: 160.0))
        self.assertEqual(background, [], "A background blur keeps the speaker sharp: about half the area's detail")
        soft_original = export_audit.soft_picture("out.mp4", FACTS, sharpness=fake(source=20.0,
                                                                                   output=lambda at: 2.0))
        self.assertEqual(soft_original, [], "An original that is soft itself is not judged")

    def test_the_problem_is_said_in_plain_words(self):
        problems, _measured = export_audit.file_problems(
            "out.mp4", dict(FACTS, codec="h264"), [], checks=("soft_picture",),
            sharpness=fake(output=lambda at: 5.0))
        self.assertEqual([item["check"] for item in problems], ["soft_picture"])
        self.assertIn("blurred from 0:01", problems[0]["text"])
        self.assertIn("covers the speaker", problems[0]["text"])

    def test_the_main_footage_is_what_the_file_is_compared_with(self):
        editor = Editor(Project.new("Talk"))
        editor.set_sequence_settings(width=1080, height=1920, fps=30)
        folder = Path(tempfile.mkdtemp(prefix="cutroom-soft-"))
        clip = folder / "talk.mp4"
        ffmpeg, _probe = discover_tools()
        subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc2=s=270x480:r=30:d=8", "-c:v", "libx264", "-preset", "ultrafast", str(clip)],
                       check=True, capture_output=True, timeout=120, creationflags=NO_WINDOW)
        source = editor.add_source(probe_media(clip))
        editor.add_clip(source, "v1", start_ms=0, in_ms=1000, duration_ms=3000)
        editor.add_clip(source, "v1", start_ms=3000, in_ms=5000, duration_ms=3000)
        spans = export_audit.source_spans(editor.project)
        self.assertEqual([span[:2] + span[3:4] for span in spans], [[0, 3000, 1000], [3000, 6000, 5000]])

    def test_a_real_blurred_export_is_found_and_a_sharp_one_is_not(self):
        folder = Path(tempfile.mkdtemp(prefix="cutroom-soft-real-"))
        ffmpeg, _probe = discover_tools()
        original, blurred = folder / "talk.mp4", folder / "blurred.mp4"
        subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc2=s=540x960:r=30:d=12", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "12",
                        str(original)], check=True, capture_output=True, timeout=120, creationflags=NO_WINDOW)
        subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-i", str(original), "-vf",
                        "gblur=sigma=14:enable='gte(t,4)'", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "12",
                        str(blurred)], check=True, capture_output=True, timeout=120, creationflags=NO_WINDOW)
        facts = {"source_spans": [[0, 12000, str(original), 0, 1.0]], "offset_ms": 0, "duration_ms": 12000}
        runs = export_audit.soft_picture(blurred, facts)
        self.assertEqual(len(runs), 1, runs)
        self.assertGreaterEqual(runs[0][0], 4000)
        self.assertEqual(export_audit.soft_picture(original, facts), [])


if __name__ == "__main__":
    unittest.main()
