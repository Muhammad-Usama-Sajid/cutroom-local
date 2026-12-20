"""Content policy (owner's Build Addendum r3 section 8): no nude or sexually explicit content in editing, Auto Edit,
templates, extensions or exports; a local classifier; held files need the owner's confirmation; no off switch.

The addendum's acceptance, with MOCKED high, borderline and low scores (no explicit material is ever stored): blocking,
owner confirmation and normal use each behave as described in import, timeline placement, AI features (they act on
the timeline, behind the same gate) and export. One test runs the real model on a harmless test pattern."""

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import unittest.mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QDialog

import command_catalog
import content_policy
from content_policy import BLOCK_AT, HOLD_AT, ContentPolicy, PolicyError
import media_engine as engine
from project import Editor, Project

command_catalog.install_commands()


class Fixed:
    """A mocked classifier: the same score for every picture."""

    def __init__(self, score):
        self.value, self.calls = score, 0

    def score(self, _picture):
        self.calls += 1
        return self.value


class ContentPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.temporary = tempfile.TemporaryDirectory(prefix="cutroom-policy-")
        cls.root = Path(cls.temporary.name)
        ffmpeg, _ffprobe = engine.discover_tools()
        cls.videos = {}
        for name in ("low", "borderline", "high"):
            path = cls.root / f"{name}.mp4"
            subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=10:d=3",
                            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)],
                           check=True, capture_output=True, timeout=120)
            cls.videos[name] = path

    @classmethod
    def tearDownClass(cls):
        Editor.content_gate = None
        cls.temporary.cleanup()

    def tearDown(self):
        Editor.content_gate = None

    def policy(self, score, folder="data"):
        return ContentPolicy(self.root / folder / str(score), classifier=Fixed(score))

    def test_thresholds_samples_and_the_cache(self):
        self.assertEqual(content_policy.status_for(BLOCK_AT), "blocked")
        self.assertEqual(content_policy.status_for(HOLD_AT), "held")
        self.assertEqual(content_policy.status_for(HOLD_AT - 0.01), "ok")
        policy = self.policy(0.95)
        verdict = policy.check_file(self.videos["high"], media_type="Video", duration_ms=3000)
        self.assertEqual((verdict.status, verdict.score), ("blocked", 0.95))
        self.assertGreaterEqual(verdict.samples, 6, "Frames are sampled across the file")
        calls = policy.classifier.calls
        self.assertEqual(policy.check_file(self.videos["high"], media_type="Video", duration_ms=3000).status, "blocked")
        self.assertEqual(policy.classifier.calls, calls, "Cached per file")
        again = ContentPolicy(policy.data_dir, classifier=Fixed(0.0))
        self.assertEqual(again.verdict(self.videos["high"]).status, "blocked", "The cache survives a restart")
        sound = policy.check_file(self.root / "music.wav", media_type="Audio")
        self.assertEqual(sound.status, "ok", "Sound has no pictures to check")

    def test_timeline_placement_is_refused_for_blocked_and_unconfirmed_held_files(self):
        for score, expected in ((0.95, "cannot be used"), (0.7, "held by the content check")):
            policy = self.policy(score, "gate")
            path = self.videos["high" if score > BLOCK_AT else "borderline"]
            policy.check_file(path, media_type="Video", duration_ms=3000)
            Editor.content_gate = staticmethod(policy.gate)
            editor = Editor(Project.new())
            source = editor.add_source(engine.probe_media(path))
            with self.assertRaisesRegex(PolicyError, expected) as refused:
                editor.add_clip(source, "v1", 0, 0, 1000)
            self.assertEqual(editor.project.clips, [], "The refused change left nothing behind")
            if score < BLOCK_AT:
                self.assertIn("File > Confirm Held Media Content", str(refused.exception),
                              "The refusal names the menu item that confirms a held file")
            if score < BLOCK_AT:
                policy.confirm(path)  # The owner looked at it: a false positive.
                editor.add_clip(source, "v1", 0, 0, 1000)
                self.assertEqual(len(editor.project.clips), 1, "A confirmed file is used normally")
            else:
                with self.assertRaises(PolicyError):
                    policy.confirm(path)  # Blocked files cannot be confirmed.

    def test_normal_files_and_generated_titles_are_untouched(self):
        policy = self.policy(0.05, "normal")
        policy.check_file(self.videos["low"], media_type="Video", duration_ms=3000)
        Editor.content_gate = staticmethod(policy.gate)
        editor = Editor(Project.new())
        source = editor.add_source(engine.probe_media(self.videos["low"]))
        editor.add_clip(source, "v1", 0, 0, 1000)
        editor.split_clip(editor.project.clips[0].id, 500)  # Changes to clips already placed pass straight through.
        self.assertEqual(len(editor.project.clips), 2)

    def test_a_held_clip_in_another_sequence_does_not_block_switching_sequences(self):
        """A clip placed before its file was held (an older project) sits in another sequence of the project.
        Switching to that sequence rebuilds the active one from its record, and the gate took every clip of it for
        a new placement: the sequence could not be opened at all. Clips of the other sequences count as placed;
        a NEW placement of the held file is still refused."""
        policy = self.policy(0.7, "sequences")
        path = self.videos["borderline"]
        policy.check_file(path, media_type="Video", duration_ms=3000)
        editor = Editor(Project.new())
        source = editor.add_source(engine.probe_media(path))
        editor.add_clip(source, "v1", 0, 0, 1000)  # Placed while no gate applied.
        first = editor.project.sequence_name
        editor.add_sequence("Other")  # Becomes the active sequence; the held clip is in the other one.
        self.assertEqual(editor.project.sequence_name, "Other")
        Editor.content_gate = staticmethod(policy.gate)
        editor.switch_sequence(first)
        self.assertEqual((editor.project.sequence_name, len(editor.project.clips)), (first, 1))
        copy = editor.duplicate_sequence("Copy")
        editor.switch_sequence(first)
        editor.switch_sequence(copy)
        with self.assertRaisesRegex(PolicyError, "held by the content check"):
            editor.add_clip(source, "v1", 2000, 0, 1000)

    def test_the_command_line_gate_reads_the_app_wide_verdicts_even_with_log(self):
        """`cutroom run --log <folder>` read the verdict cache from the log folder, where it is empty, so a plan
        could place a file the app had blocked. The cache is the app's own; --log only chooses the log folder."""
        import cutroom_cli
        import headless
        from project_store import save_new_project
        # cutroom_cli.main configures the Editor class as a command line run does (headless.configure: its template
        # library, gate ...); put that back, or later modules see this run's template library (suite of 15 Nov).
        self.addCleanup(headless.restore, headless.snapshot())
        folder = self.root / "cli"
        app_data = folder / "appdata"
        ContentPolicy(app_data, classifier=Fixed(0.97)).check_file(self.videos["high"], media_type="Video",
                                                                   duration_ms=3000)
        editor = Editor(Project.new())
        source = editor.add_source(engine.probe_media(self.videos["high"]))
        project = folder / "talk.cutroom"
        save_new_project(editor.project, project)
        plan = folder / "plan.json"
        plan.write_text(json.dumps([{"cmd": "clip.add", "args": {"source_id": source, "track_id": "v1", "start_ms": 0,
                                                                  "in_ms": 0, "duration_ms": 1000}}]), encoding="utf-8")
        for extra in ((), ("--log", str(folder / "log"))):
            with self.subTest(extra=extra), unittest.mock.patch("self_test.default_data_dir", return_value=app_data):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    code = cutroom_cli.main(["run", str(project), str(plan), "--dry-run", *extra])
                report = json.loads(out.getvalue())
                self.assertEqual(code, 1, report)
                self.assertIn("content policy", report["steps"][0]["error"])

    def test_the_window_refuses_blocked_imports_holds_borderline_ones_and_checks_exports(self):
        import main_window
        window = main_window.MainWindow(data_dir=self.root / "window", offer_recovery=False)
        try:
            window._start_job = lambda work, done, label, kind: done(work(_Never(), lambda value: None))
            window._error = lambda title, message: setattr(self, "last_message", message)
            refused = []  # The import summary would open a message box; keep its issues instead.
            window._import_feedback = lambda added, duplicates, issues: refused.extend(issues)
            for name, score in (("high", 0.97), ("borderline", 0.7), ("low", 0.02)):
                window.content_policy.classifier = Fixed(score)
                window.import_files([str(self.videos[name])])
            names = {source.name for source in window.editor.project.sources}
            self.assertNotIn("high.mp4", names, "Blocked: not imported")
            self.assertTrue(any("content policy" in issue.reason for issue in refused), "A clear message says why")
            self.assertIn("borderline.mp4", names)
            self.assertIn("low.mp4", names)
            self.assertIn("Held until you confirm: borderline.mp4", self.last_message)
            row_texts = [window.media_table.item(row, 0).text() for row in range(window.media_table.rowCount())]
            self.assertTrue(any("held" in text for text in row_texts), row_texts)
            held = next(s for s in window.editor.project.sources if s.name == "borderline.mp4")
            with self.assertRaises(PolicyError):
                window.editor.add_clip(held.id, "v1", 0, 0, 1000)
            # Export: a rendered file the check finds explicit is removed and the export reports why.
            low = next(s for s in window.editor.project.sources if s.name == "low.mp4")
            window.editor.add_clip(low.id, "v1", 0, 0, 1000)
            window.content_policy.classifier = Fixed(0.99)
            window._export_encoder = lambda cancel: None
            failures = []
            window._start_job = lambda work, done, label, kind: _run_job(work, done, failures)
            window._export_settings = {"range": "all", "codec": "h264"}
            window._last_export = (window.editor.project, self.root / "export.mp4", False)
            window._render_export()
            self.assertTrue(failures and "content check" in failures[0], failures)
            self.assertFalse((self.root / "export.mp4").exists(), "The file is removed")
        finally:
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_relink_checks_the_replacement_like_an_import(self):
        """Relink Selected Media probed the new file but never checked it; the relinked source keeps its id, so
        the clips already placed carried the new file past the timeline gate. Blocked: refused; held: relinked and
        the owner is told, and new placements wait for the confirmation."""
        import main_window
        window = main_window.MainWindow(data_dir=self.root / "relink", offer_recovery=False)
        try:
            window.content_policy.classifier = Fixed(0.02)
            source = window.editor.add_source(engine.probe_media(self.videos["low"]))
            window.editor.add_clip(source, "v1", 0, 0, 1000)
            window._selected_source = source
            window._error = lambda title, message: setattr(self, "last_message", message)
            failures = []
            window._start_job = lambda work, done, label, kind: _run_job(work, done, failures)
            for name, score in (("high", 0.97), ("borderline", 0.7)):
                self.last_message = ""
                window.content_policy.classifier = Fixed(score)
                with unittest.mock.patch.object(main_window.QFileDialog, "getOpenFileName",
                                                return_value=(str(self.videos[name]), "")):
                    window.relink_selected()
                linked = Path(window.editor.project.source(source).path).name
                if score >= BLOCK_AT:
                    self.assertEqual(linked, "low.mp4", "Blocked: not relinked")
                    self.assertTrue(failures and "content policy" in failures[0], failures)
                else:
                    self.assertEqual(linked, "borderline.mp4", "Held: relinked, and the owner is told")
                    self.assertIn("Held until you confirm: borderline.mp4", self.last_message)
                    with self.assertRaises(PolicyError):
                        window.editor.add_clip(source, "v1", 2000, 0, 1000)
        finally:
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_a_template_logo_is_content_checked(self):
        """Fill In Template > Choose logo / image put the picture into the composition's own sources, which the
        timeline gate never sees: it is now checked like an import (blocked and held pictures are refused)."""
        import main_window
        from project import Clip
        import template_fields
        pictures = {}
        for name, colour in (("logo", "#00aa00"), ("chosen", "#0000aa")):
            image = QImage(40, 20, QImage.Format.Format_ARGB32)
            image.fill(QColor(colour))
            pictures[name] = self.root / f"{name}.png"
            self.assertTrue(image.save(str(pictures[name])))
        template = Project.new()
        template.width, template.height, template.fps = 320, 180, 30
        template.sources = [engine.probe_media(pictures["logo"], "Image")]
        template.clips = [Clip("logo", template.sources[0].id, "v1", 0, 0, 2000)]
        payload = {"project": template.to_dict()}
        window = main_window.MainWindow(data_dir=self.root / "template", offer_recovery=False)
        shown = []

        def choose(dialog):
            if shown:  # Shown again after a refusal: the owner cancels.
                return QDialog.DialogCode.Rejected
            shown.append(dialog)
            (key,) = [field["key"] for field in dialog.fields if field["kind"] == "logo"]
            dialog.editors[key].setText(str(pictures["chosen"]))
            return QDialog.DialogCode.Accepted
        try:
            window._error = lambda title, message: setattr(self, "last_message", message)
            for score, expected in ((0.97, "content policy"), (0.7, "held by the content check"), (0.02, "")):
                shown.clear()
                self.last_message = ""
                window.content_policy = self.policy(score, "template")
                before = len(window.editor.project.clips)
                with unittest.mock.patch.object(template_fields.TemplateFieldsDialog, "exec", choose):
                    window._insert_title_data(payload)
                inserted = len(window.editor.project.clips) - before
                if expected:
                    self.assertEqual(inserted, 0, f"Refused at {score}: nothing inserted")
                    self.assertIn(expected, self.last_message)
                else:
                    self.assertEqual(inserted, 1, "A normal picture is used")
                    self.assertEqual(self.last_message, "")
        finally:
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_the_real_model_scores_a_test_pattern_as_safe(self):
        model = content_policy.OpenNsfw()
        if not model.available():
            self.skipTest("The content check model is not installed on this PC")
        policy = ContentPolicy(self.root / "real")
        verdict = policy.check_file(self.videos["low"], media_type="Video", duration_ms=3000)
        self.assertEqual(verdict.status, "ok", verdict)
        self.assertLess(verdict.score, 0.2)


class SamplingAndThreadTests(unittest.TestCase):
    """The faster sampling (frames no other frame needs are not decoded) never gives fewer samples, and one shared
    network is never driven by two threads at once."""

    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="cutroom-policy-sampling-")
        cls.video = Path(cls.temporary.name) / "b-frames.mp4"
        ffmpeg, _ffprobe = engine.discover_tools()
        # veryfast keeps x264's B-frames (ultrafast has none), so there are frames to skip.
        subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=10:d=3", "-c:v",
                        "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(cls.video)],
                       check=True, capture_output=True, timeout=120)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def sample(self, *, skip_gives_nothing=False):
        commands, real_run = [], subprocess.run

        def run(command, *args, **kwargs):
            commands.append(list(command))
            if skip_gives_nothing and "-skip_frame" in command:
                return subprocess.CompletedProcess(command, 0, b"", b"")
            return real_run(command, *args, **kwargs)
        with unittest.mock.patch.object(content_policy.subprocess, "run", run):
            samples = content_policy.sample_frames(self.video, 3000, False)
        return samples, commands

    def test_both_sampling_paths_skip_unreferenced_frames_and_fall_back_to_every_frame(self):
        for one_pass in (True, False):
            with self.subTest(one_pass=one_pass), \
                    unittest.mock.patch.object(content_policy, "ONE_PASS_MS", 60_000 if one_pass else 1_000):
                samples, commands = self.sample()
                self.assertEqual(len(samples), 6)
                self.assertTrue(all("-skip_frame" in command for command in commands), commands)
                self.assertEqual(len(commands), 1 if one_pass else 6)
                for _at, picture in samples:
                    self.assertEqual(picture.shape, (256, 256, 3))
                samples, commands = self.sample(skip_gives_nothing=True)
                self.assertEqual(len(samples), 6, "A decoder that gives no pictures when skipping is decoded fully")
                self.assertTrue(any("-skip_frame" not in command for command in commands))

    def test_one_network_is_never_driven_by_two_threads_at_once(self):
        import threading
        import time
        import numpy as np

        class Net:
            """Stands in for OpenCV's network: notices a second thread between setInput and forward."""

            def __init__(self):
                self.active, self.overlaps, self.input = 0, 0, None

            def setInput(self, blob):  # noqa: N802 - OpenCV's name
                self.active += 1
                self.overlaps += self.active > 1
                self.input = blob

            def forward(self):
                time.sleep(0.002)
                value = float(self.input.mean())
                self.active -= 1
                return np.array([[0.0, value]])

        model = content_policy.OpenNsfw(Path(self.temporary.name) / "no-models")
        model._net = Net()
        pictures = [np.full((90, 160, 3), 40 * index, np.uint8) for index in range(4)]
        expected = [model.score(picture) for picture in pictures]
        results = {index: [] for index in range(4)}

        def work(index):
            for _ in range(25):
                results[index].append(model.score(pictures[index]))
        threads = [threading.Thread(target=work, args=(index,)) for index in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(model._net.overlaps, 0)
        for index in range(4):
            self.assertEqual(set(results[index]), {expected[index]}, "Every score belongs to its own picture")

    def test_warm_loads_the_model_once_and_leaves_errors_to_the_check(self):
        class Counting:
            def __init__(self):
                self.loads = 0

            def _load(self):
                self.loads += 1

            def score(self, _picture):
                return 0.0
        counting = Counting()
        ContentPolicy(Path(self.temporary.name) / "warm", classifier=counting).warm()
        self.assertEqual(counting.loads, 1)
        missing = ContentPolicy(Path(self.temporary.name) / "warm2",
                                classifier=content_policy.OpenNsfw(Path(self.temporary.name) / "no-models"))
        missing.warm()  # A missing model does not raise here ...
        with self.assertRaises(PolicyError):  # ... the check itself reports it.
            missing.check_file(self.video, media_type="Video", duration_ms=3000)
        ContentPolicy(Path(self.temporary.name) / "warm3", classifier=Fixed(0.0)).warm()  # No model to load.


class _Never:
    def is_set(self):
        return False


def _run_job(work, done, failures):
    try:
        done(work(_Never(), lambda value: None))
    except Exception as error:  # noqa: BLE001 - the job system reports failures the same way
        failures.append(str(error))


if __name__ == "__main__":
    unittest.main()
