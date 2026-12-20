"""Rules-based Short planning: speech/scene detection, proposals, draft projects."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox, QPushButton

from main_window import MainWindow
from auto_edit_review import DraftReviewDialog, ProtectedRangesDialog
from media_engine import RenderCancelled, render_frame, render_project
from planner import (
    _run_analysis, build_draft, plan_summary, propose_short, read_duration_ms,
    scene_changes, speech_segments, validate_draft_ranges, window_scores,
)
from project_store import load_project, save_new_project
from project import Project


class PlannerRuleTests(unittest.TestCase):
    """Pure functions: proposals are review data and never touch media."""

    def test_window_scores_rank_speech_density(self):
        speech = [(0, 18_000), (99_000, 100_000)]
        windows = window_scores(speech, 100_000, window_ms=20_000)
        self.assertEqual(windows[0], (0.8, 0, 20_000))  # capped at 16 s
        self.assertTrue(all(0.0 <= score <= 0.8 for score, _s, _e in windows))
        with self.assertRaises(ValueError):
            window_scores(speech, 0)

    def test_propose_short_is_reviewable_and_bounded(self):
        # Speech everywhere from 0.5 s to 29.5 s plus an isolated blurb later.
        speech = [(500, 29_500), (90_000, 99_000)]
        total = 100_000
        plan = propose_short(speech, total, cuts=2, cut_ms=15_000, window_ms=20_000)
        self.assertEqual(len(plan), 2)
        self.assertLessEqual(sum(b - a for a, b in plan), 30_000)
        for start, end in plan:
            self.assertTrue(0 <= start < end <= total)
        # Non-overlapping proposals keep the extraction structure.
        self.assertLess(plan[0][1], plan[1][0] + 1)
        empty = propose_short([], total)
        self.assertEqual(empty, [])

    def test_search_best_prefers_the_densest_span(self):
        from planner import search_best
        chosen = search_best([(0, 9_000)], 0, 30_000, 10_000)[0]
        self.assertEqual(chosen, (0, 10_000))

    def test_plan_summary_and_report_shapes(self):
        self.assertIn("No audio activity", plan_summary([]))
        self.assertIn("2 cut(s)", plan_summary([(0, 1_000), (2_000, 4_000)]))

    def test_short_media_ranges_stay_within_window(self):
        plan = propose_short([(0, 500)], 500, cuts=1, cut_ms=20_000)
        self.assertEqual(plan, [(0, 500)])
        self.assertEqual(window_scores([(0, 500)], 500)[0][1:], (0, 500))

    def test_protected_ranges_must_be_fully_retained(self):
        validate_draft_ranges([(0, 1000), (1000, 2000)], 3000,
                              protected=((500, 1500),))
        for plan, protected in (
            ([(0, 1000), (1001, 2000)], ((500, 1500),)),
            ([(1000, 2000)], ((500, 1500),)),
            ([(0, 1000)], ((500, 1500),)),
            ([(0, 2000)], ((-1, 500),)),
            ([(0, 2000)], ((0, 3001),)),
            ([(0, 2000)], ((True, 500),)),
            ([(0, 1500), (1000, 2000)], ()),
            ([(2000, 3000), (0, 1000)], ()),
        ):
            with self.subTest(plan=plan, protected=protected):
                with self.assertRaises(ValueError):
                    validate_draft_ranges(plan, 3000, protected=protected)

    def test_running_analysis_is_cancelled_and_process_reaped(self):
        cancel = threading.Event()
        started = threading.Event()
        processes = []
        popen = subprocess.Popen

        def start(*args, **kwargs):
            process = popen(*args, **kwargs)
            processes.append(process)
            started.set()
            return process

        timer = threading.Thread(target=lambda: (started.wait(5), cancel.set()))
        timer.start()
        try:
            with patch("planner.subprocess.Popen", side_effect=start):
                with self.assertRaises(RenderCancelled):
                    _run_analysis([sys.executable, "-c", "import time; time.sleep(30)"], cancel)
        finally:
            timer.join(5)
        self.assertTrue(processes)
        self.assertIsNotNone(processes[0].poll())

    def test_create_only_save_preserves_existing_and_racing_files(self):
        with tempfile.TemporaryDirectory(prefix="cutroom_draft_safe_") as folder:
            target = Path(folder) / "draft.json"
            target.write_bytes(b"original project")
            with self.assertRaises(FileExistsError):
                save_new_project(Project.new(), target)
            self.assertEqual(target.read_bytes(), b"original project")

            raced = Path(folder) / "race.json"
            operation = "rename" if os.name == "nt" else "link"
            real_publish = getattr(os, operation)

            def race(source, destination):
                Path(destination).write_bytes(b"racing file")
                return real_publish(source, destination)

            with patch("project_store.os." + operation, side_effect=race):
                with self.assertRaises(FileExistsError):
                    save_new_project(Project.new(), raced)
            self.assertEqual(raced.read_bytes(), b"racing file")
            self.assertEqual(sorted(p.name for p in Path(folder).iterdir()), ["draft.json", "race.json"])

            fresh = Path(folder) / "fresh.json"
            save_new_project(Project.new("Draft"), fresh)
            self.assertEqual(load_project(fresh).name, "Draft")


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),
                     "Existing FFmpeg and ffprobe are required")
class PlannerMediaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_planner_media_")
        ffmpeg = shutil.which("ffmpeg")
        root = Path(cls.fixtures.name)
        # 6 s audio: tone 0-2 s, silence 2-4 s, tone 4-6 s.
        cls.gaps = root / "gaps.mp4"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", "1",
             "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=2",
             "-f", "lavfi", "-i", "anullsrc=sample_rate=48000:channel_layout=stereo:d=2",
             "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=2",
             "-f", "lavfi", "-i", "color=c=black:s=160x90:r=10:d=6",
             "-filter_complex", "[0:a][1:a][2:a]concat=n=3:v=0:a=1[a]",
             "-map", "3:v", "-map", "[a]",
             "-c:v", "libx264", "-threads", "1", "-crf", "30", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-shortest", str(cls.gaps)],
            check=True, capture_output=True, timeout=90,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        # 2 s video: red then blue at ~1 s = exactly one scene change.
        cls.scene = root / "scene.mp4"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", "1",
             "-f", "lavfi", "-i", "color=c=red:s=160x90:r=10:d=1",
             "-f", "lavfi", "-i", "color=c=blue:s=160x90:r=10:d=1",
             "-f", "lavfi", "-i", "anullsrc=sample_rate=48000:channel_layout=stereo",
             "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
             "-map", "[v]", "-map", "2:a",
             "-c:v", "libx264", "-threads", "1", "-crf", "30", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-shortest", str(cls.scene)],
            check=True, capture_output=True, timeout=90,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        cls.silent_video = root / "silent.mp4"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", "1",
             "-f", "lavfi", "-i", "color=c=gray:s=160x90:r=10:d=1",
             "-c:v", "libx264", "-threads", "1", "-crf", "30", "-pix_fmt", "yuv420p",
             str(cls.silent_video)],
            check=True, capture_output=True, timeout=90,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def test_silence_becomes_speech_complement(self):
        speech = speech_segments(self.gaps)
        self.assertEqual(len(speech), 2, msg=str(speech))
        self.assertAlmostEqual(speech[0][0], 0, delta=300)
        self.assertAlmostEqual(speech[0][1], 2_000, delta=500)
        self.assertAlmostEqual(speech[1][0], 4_000, delta=500)
        self.assertAlmostEqual(speech[1][1], 6_000, delta=500)
        self.assertEqual(speech_segments(self.silent_video), [])  # no audio stream
        self.assertAlmostEqual(read_duration_ms(self.gaps), 6_000, delta=400)

    def test_scene_change_detected_once(self):
        cuts = scene_changes(self.scene)
        self.assertEqual(len(cuts), 1, msg=str(cuts))
        self.assertAlmostEqual(cuts[0], 1_000, delta=400)

    def test_draft_project_is_independent_and_valid(self):
        speech = speech_segments(self.gaps)
        plan = propose_short(speech, read_duration_ms(self.gaps), cuts=1, cut_ms=4_000,
                             window_ms=20_000)
        draft = build_draft("gaps.mp4 - Short draft", self.gaps, plan)
        self.assertEqual(len(draft.clips), 1)
        self.assertEqual(draft.duration_ms, 4_000)
        clip = draft.clips[0]
        self.assertEqual((clip.in_ms, clip.out_ms), plan[0])
        self.assertLessEqual(clip.out_ms, read_duration_ms(self.gaps))
        # The draft loads from disk without the original paths or markers.
        target = Path(self.fixtures.name) / "draft.cutroom.json"
        from project_store import save_project
        save_project(draft, target)
        reopened = load_project(target)
        self.assertEqual(reopened.duration_ms, 4_000)
        self.assertEqual(reopened.name, "gaps.mp4 - Short draft")

    def test_invalid_ranges_and_precancelled_analysis_are_rejected(self):
        for ranges in ([(-1, 1000)], [(0, 0)], [(0, 60_000)]):
            with self.assertRaises(ValueError):
                build_draft("Invalid", self.gaps, ranges)
        cancelled = threading.Event()
        cancelled.set()
        with self.assertRaises(RenderCancelled):
            speech_segments(self.gaps, cancelled)
        with self.assertRaises(RenderCancelled):
            scene_changes(self.gaps, cancelled)

    def test_draft_rejects_omitting_protected_source_time(self):
        with self.assertRaisesRegex(ValueError, "protected"):
            build_draft("Unsafe", self.gaps, [(0, 1000)], protected=((500, 1500),))
        draft = build_draft("Protected", self.gaps, [(0, 1000), (1000, 2000)],
                            protected=((500, 1500),))
        self.assertEqual([(clip.in_ms, clip.out_ms) for clip in draft.clips],
                         [(0, 1000), (1000, 2000)])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),
                     "Existing FFmpeg and ffprobe are required")
class PlannerUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ffmpeg = shutil.which("ffmpeg")
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_planner_ui_")
        cls.gaps = Path(cls.fixtures.name) / "gaps.mp4"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", "1",
             "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=2",
             "-f", "lavfi", "-i", "anullsrc=sample_rate=48000:channel_layout=stereo:d=2",
             "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=2",
             "-f", "lavfi", "-i", "color=c=black:s=160x90:r=10:d=6",
             "-filter_complex", "[0:a][1:a][2:a]concat=n=3:v=0:a=1[a]",
             "-map", "3:v", "-map", "[a]",
             "-c:v", "libx264", "-threads", "1", "-crf", "30", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-shortest", str(cls.gaps)],
            check=True, capture_output=True, timeout=90,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_planner_win_")
        self.root = Path(self.temporary.name)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window._auto_edit_verified = True  # exercise the in-progress path, still disabled in production
        self.window.show()
        self.app.processEvents()
        self.window._error = Mock()
        self.information = Mock()
        self.information_patch = patch.object(QMessageBox, "information", self.information)
        self.information_patch.start()
        self.modal_patch = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
        self.modal_patch.start()

    def tearDown(self):
        if self.window.job:
            self.window.job.cancel()
            deadline = time.monotonic() + 30
            while self.window.job and time.monotonic() < deadline:
                self.app.processEvents()
                QTest.qWait(5)
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.modal_patch.stop()
        self.information_patch.stop()
        self.temporary.cleanup()

    def wait_idle(self):
        deadline = time.monotonic() + 30
        while self.window.job and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(5)
        self.app.processEvents()
        self.assertIsNone(self.window.job)

    def test_activity_report_and_draft_offer(self):
        self.window.import_files([self.gaps])
        self.wait_idle()
        self.window.media_table.selectRow(0)
        self.app.processEvents()
        QTest.mouseClick(self.window.add_button, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        clip_id = self.window.editor.project.clips[0].id
        self.window.timeline.set_selected(clip_id)
        self.app.processEvents()

        # Activity facts dialog without any project change.
        revisions = self.window.editor.revision
        self.window.analyze_source_activity()
        self.wait_idle()
        self.assertEqual(self.information.call_count, 1)
        message = self.information.call_args.args[2]
        self.assertIn("Audio activity", message)
        self.assertEqual(self.window.editor.revision, revisions)
        self.assertEqual(self.window._error.call_count, 0)

        # Inspect the actual asynchronous proposal without driving the modal dialog.
        offered = Mock()
        self.window._offer_draft = offered
        self.window.draft_short()
        self.wait_idle()
        offered.assert_called_once()
        report, draft = offered.call_args.args[0]
        self.assertIn("Audio activity", report)
        target = self.root / "draft.cutroom.json"
        save_new_project(draft, target)
        reopened = load_project(target)
        self.assertEqual(reopened.name, "gaps.mp4 - Short draft")
        self.assertEqual(reopened.duration_ms, 6_000, msg=str(reopened.clips))
        self.assertEqual(self.window.editor.revision, revisions)
        self.assertEqual(self.window._error.call_count, 0)

    def test_draft_dialog_refuses_existing_output_and_saves_new_project(self):
        draft = build_draft("Safe draft", self.gaps, [(0, 1000)])
        target = self.root / "already-exists.cutroom.json"
        target.write_bytes(b"existing project")

        def accept_save(dialog):
            next(button for button in dialog.findChildren(QPushButton)
                 if button.text() == "Save Draft As...").click()
            return QDialog.DialogCode.Accepted

        with patch.object(QDialog, "exec", accept_save), patch.object(
                QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            self.window._offer_draft(("Review proposal", draft))
        self.assertEqual(target.read_bytes(), b"existing project")
        self.window._error.assert_called_once()
        self.window._error.reset_mock()

        fresh = self.root / "new.cutroom.json"
        with patch.object(QDialog, "exec", accept_save), patch.object(
                QFileDialog, "getSaveFileName", return_value=(str(fresh), "")):
            self.window._offer_draft(("Review proposal", draft))
        self.assertEqual(load_project(fresh).name, "Safe draft")
        self.window._error.assert_not_called()

    def test_source_protection_command_is_one_undo_and_cancel_is_atomic(self):
        self.window.import_files([self.gaps])
        self.wait_idle()
        self.window.media_table.selectRow(0)
        self.app.processEvents()
        QTest.mouseClick(self.window.add_button, Qt.MouseButton.LeftButton)
        clip = self.window.editor.project.clips[0]
        self.window.timeline.set_selected(clip.id)
        revision = self.window.editor.revision

        def protect(dialog):
            dialog.ranges_table.add_range(500, 1500)
            dialog.accept()
            return dialog.result()

        with patch.object(ProtectedRangesDialog, "exec", protect):
            self.window.manage_source_protection()
        self.assertEqual(self.window.editor.revision, revision + 1)
        self.assertEqual(self.window.editor.project.source(clip.source_id).protected_ranges, [[500, 1500]])
        before_cancel = self.window.editor.project.to_dict()
        with patch.object(ProtectedRangesDialog, "exec", return_value=QDialog.DialogCode.Rejected):
            self.window.manage_source_protection()
        self.assertEqual(self.window.editor.project.to_dict(), before_cancel)
        self.window._edit(self.window.editor.undo)
        self.assertEqual(self.window.editor.project.source(clip.source_id).protected_ranges, [])

    def test_reviewed_ranges_reopen_and_render_with_protection_and_decisions(self):
        draft = build_draft("Reviewed", self.gaps, [(0, 2000), (4000, 6000)])
        original = self.window.editor.project.to_dict()
        target = self.root / "reviewed.cutroom.json"

        def approve(dialog):
            dialog.decisions_table.item(1, 0).setCheckState(Qt.CheckState.Unchecked)
            dialog.decisions_table.cellWidget(0, 2).setValue(1.5)
            dialog.protected_table.add_range(250, 1250)
            dialog.accept()
            return dialog.result()

        with patch.object(DraftReviewDialog, "exec", approve), patch.object(
                QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            self.window._offer_draft(("Audio activity is not speech recognition.", draft))
        reopened = load_project(target)
        self.assertEqual(reopened.duration_ms, 1500)
        self.assertEqual(reopened.sources[0].protected_ranges, [[250, 1250]])
        self.assertFalse(reopened.auto_edit_plan.decisions[1].accepted)
        export = self.root / "reviewed.mp4"
        render_project(reopened, export)
        self.assertAlmostEqual(read_duration_ms(export), 1500, delta=120)
        frame = self.root / "reviewed.png"
        render_frame(reopened, 1000, frame)
        self.assertGreater(frame.stat().st_size, 0)
        self.assertEqual(self.window.editor.project.to_dict(), original)
        self.window._error.assert_not_called()

    def test_rejected_review_or_save_picker_cancel_writes_nothing(self):
        draft = build_draft("Review cancelled", self.gaps, [(0, 1000)])
        original = self.window.editor.project.to_dict()
        with patch.object(DraftReviewDialog, "exec", return_value=QDialog.DialogCode.Rejected), patch.object(
                QFileDialog, "getSaveFileName") as picker:
            self.window._offer_draft(("Review", draft))
            picker.assert_not_called()
        with patch.object(DraftReviewDialog, "exec", return_value=QDialog.DialogCode.Accepted), patch.object(
                QFileDialog, "getSaveFileName", return_value=("", "")):
            self.window._offer_draft(("Review", draft))
        self.assertEqual(self.window.editor.project.to_dict(), original)
        self.assertFalse(list(self.root.glob("*.cutroom.json")))
        self.window._error.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
