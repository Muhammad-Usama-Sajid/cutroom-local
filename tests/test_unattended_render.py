"""Cutroom's own renders (the overnight / proof edit's final export, the review loop's previews, the story's footage)
render as Export Media does: the encoder this PC's test passed, normal priority, and once more in software when the
hardware encoder fails (the owner, 4 Dec 2026: proof run 4's IMG_0012 was encoded by x264 on 2 threads, below normal
priority - none of the three asked for the tested encoder or the foreground)."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import hardware
import media_engine as engine
from media_engine import MediaError
from project import Project


def short():
    project = Project.new("Short")
    project.width, project.height, project.fps = 1080, 1920, 30
    return project


class Recorder:
    """A stand-in for media_engine.render_project: records each call; ``fail`` is raised on the first one."""

    def __init__(self, fail=None):
        self.calls, self.fail = [], fail

    def __call__(self, project, output_path, **options):
        self.calls.append(options)
        if self.fail is not None and len(self.calls) == 1:
            raise self.fail
        return Path(output_path)


class UnattendedRenderTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name) / "out.mp4"

    def passed_test(self, encoder="h264_nvenc"):
        return mock.patch.object(hardware, "probe", return_value={"encoder": encoder})

    def test_the_three_renders_ask_for_the_tested_encoder_at_normal_priority(self):
        import review_loop
        import story_maker
        import vidu_overnight
        for name, render in (
                ("review preview", lambda: review_loop.preview(short(), self.out)),
                ("story footage", lambda: story_maker.render_footage(short(), self.out)),
                ("final export", lambda: vidu_overnight.export_and_check(short(), self.out))):
            # The stand-in stops each one right after its render call (not a MediaError: no second render).
            with self.subTest(name), self.passed_test(), mock.patch.object(engine, "render_project",
                                                                      Recorder(LookupError("recorded"))) as fake:
                with self.assertRaises(LookupError):
                    render()
                options = fake.calls[0]
                self.assertEqual(options.get("video_encoder"), "h264_nvenc", options)
                self.assertTrue(options.get("foreground"), options)

    def test_the_command_line_export_job_gets_the_tested_encoder(self):
        # cutroom_cli job export (headless.job_export) called Export Media's work without an encoder: x264 always.
        import headless
        import main_window
        from motion_templates import default_caption
        from project import Editor
        folder = self.out.parent
        editor = Editor(short())
        editor.insert_caption_template(default_caption(editor.project), [(0, 1500, "a title", [])])
        path = folder / "talk.cutroom"
        handed = {}

        def fake_work(snapshot, destination, settings, **options):
            handed["encoder"] = options.get("encoder")
            raise LookupError("stop here")
        with self.passed_test(), mock.patch.object(main_window, "export_work", fake_work), \
                mock.patch.object(headless, "_load_for_job", return_value=(path, editor)):
            with self.assertRaises(LookupError):
                headless.job_export({"project": str(path), "out": str(folder / "made.mp4")}, data_dir=folder,
                                    content_policy=object())
        self.assertTrue(callable(handed.get("encoder")), "an encoder is offered, as Export Media's")
        self.assertEqual(handed["encoder"](None), "h264_nvenc")

    def test_a_failed_hardware_encode_renders_once_more_in_software(self):
        fake = Recorder(MediaError("[h264_nvenc @ 0x1] OpenEncodeSessionEx failed: out of memory"))
        with self.passed_test(), mock.patch.object(engine, "render_project", fake):
            self.assertEqual(hardware.render_unattended(short(), self.out, fast=True), self.out)
        self.assertEqual([call.get("video_encoder") for call in fake.calls], ["h264_nvenc", None])
        self.assertTrue(fake.calls[1]["overwrite"] and fake.calls[1]["foreground"])

    def test_a_broken_filter_graph_is_not_rendered_twice(self):
        fake = Recorder(MediaError("[AVFilterGraph @ 0x1] Error initializing filters"))
        with self.passed_test(), mock.patch.object(engine, "render_project", fake):
            with self.assertRaises(MediaError):
                hardware.render_unattended(short(), self.out)
        self.assertEqual(len(fake.calls), 1)

    def test_no_tested_encoder_or_too_small_a_picture_renders_in_software(self):
        for encoder, height in ((None, None), ("h264_nvenc", 40)):
            fake = Recorder()
            with self.subTest(encoder=encoder, height=height), self.passed_test(encoder), \
                    mock.patch.object(engine, "render_project", fake):
                hardware.render_unattended(short(), self.out, height=height)
                self.assertIsNone(fake.calls[0]["video_encoder"])
                self.assertTrue(fake.calls[0]["foreground"])


if __name__ == "__main__":
    unittest.main()
