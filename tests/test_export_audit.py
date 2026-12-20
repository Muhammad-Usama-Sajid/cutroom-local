"""The export audit (the owner's decision R21) and Direct Final Export's settings (P12).

A failed check is repaired automatically ONCE and checked again ONCE; what still fails is a warning the owner may
keep anyway, recorded in <data>/export_audits.jsonl. The loudness repair copies the picture untouched; text in a
Short's button areas moves out as one undo step; the intermediates (ProRes, WAV, FLAC) are left as rendered.
"""

from datetime import date
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox

import export_audit
import export_defaults
from effects import Graphic
from media_engine import analyze_loudness, discover_tools
from project import Editor, Project, Source

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
STARTER = export_audit.audit_rules()


def make_video(path: Path, *, volume_db: float = -30.0, sound: bool = True, seconds: float = 2.0) -> Path:
    """A small H.264 / AAC file: a test picture and a 440 Hz tone at ``volume_db`` (silence at -200)."""
    ffmpeg, _probe = discover_tools()
    inputs = ["-f", "lavfi", "-i", f"testsrc2=s=160x90:r=30:d={seconds}"]
    audio = []
    if sound:
        inputs += ["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={seconds}"]
        audio = ["-map", "1:a", "-af", f"volume={volume_db}dB" if volume_db > -150 else "volume=0", "-c:a", "aac",
                 "-b:a", "128k"]
    subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", *inputs, "-map", "0:v", *audio, "-c:v", "libx264",
                    "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-shortest", str(path)],
                   check=True, capture_output=True, timeout=120, creationflags=NO_WINDOW)
    return path


def picture_md5(path: Path) -> str:
    ffmpeg, _probe = discover_tools()
    done = subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-i", str(path), "-map", "0:v", "-c", "copy", "-f",
                           "md5", "-"], check=True, capture_output=True, timeout=60, creationflags=NO_WINDOW)
    return done.stdout.decode().strip()


def facts(codec="h264", duration_ms=2000, spans=((0, 2000),)) -> dict:
    return {"codec": codec, "quality": "High", "picture_spans": [list(span) for span in spans], "offset_ms": 0,
            "duration_ms": duration_ms}


class FileAuditTests(unittest.TestCase):
    def setUp(self):
        self._folder = tempfile.TemporaryDirectory(prefix="cutroom-export-audit-")
        self.root = Path(self._folder.name)

    def tearDown(self):
        self._folder.cleanup()

    def test_a_quiet_export_is_raised_to_the_target_with_the_picture_untouched(self):
        path = make_video(self.root / "quiet.mp4", volume_db=-10)
        before = analyze_loudness(path)["integrated_lufs"]
        picture = picture_md5(path)
        report = export_audit.audit_file(path, facts(), STARTER, sample=lambda _path, _ms: 200)
        self.assertEqual(report["status"], "repaired", report)
        self.assertEqual([item["id"] for item in report["found"]], ["loudness"])
        self.assertEqual(report["left"], [])
        self.assertIn("raised by", report["repaired"][0])
        after = analyze_loudness(path)
        self.assertLess(before, -20)
        self.assertLessEqual(abs(after["integrated_lufs"] - -14.0), 1.0, after)
        self.assertLessEqual(after["peak_dbfs"], -0.95, "No peak above the limit")
        self.assertEqual(picture_md5(path), picture, "The picture is copied untouched")
        self.assertEqual(sorted(item.name for item in self.root.iterdir()), ["quiet.mp4"], "No temporary file left")

    def test_one_repair_one_recheck_never_a_loop(self):
        path = self.root / "stubborn.mp4"
        path.write_bytes(b"x")
        measured = {"integrated_lufs": -30.0, "peak_dbfs": -20.0}
        repairs = []

        def repair(*args, **kwargs):
            repairs.append(args)
            return "The sound was raised."
        with mock.patch.object(export_audit, "repair_loudness", side_effect=repair):
            report = export_audit.audit_file(path, facts(), STARTER, measure=lambda _path: dict(measured),
                                             sample=lambda _path, _ms: 200)
        self.assertEqual(len(repairs), 1, "One repair round")
        self.assertEqual(report["status"], "warn")
        self.assertEqual([item["id"] for item in report["left"]], ["loudness"], "The recheck still finds it")
        self.assertEqual(report["repaired"], ["The sound was raised."])

    def test_what_has_no_repair_only_warns_and_the_file_is_not_touched(self):
        path = make_video(self.root / "silent.mp4", volume_db=-200)
        stamp = (path.stat().st_size, path.stat().st_mtime_ns)
        black = export_audit.audit_file(path, facts(), STARTER, sample=lambda _path, _ms: 3)
        self.assertEqual(black["status"], "warn")
        ids = [item["id"] for item in black["left"]]
        self.assertEqual(ids[0], "silent")
        self.assertTrue(ids[1:] and all(ident.startswith("black:") for ident in ids[1:]), ids)
        self.assertEqual(black["repaired"], [])
        self.assertEqual((path.stat().st_size, path.stat().st_mtime_ns), stamp)
        # No picture at a sampled time on the timeline (a gap): black there is not a problem.
        gap = export_audit.audit_file(path, facts(spans=()), STARTER, sample=lambda _path, _ms: 3)
        self.assertEqual([item["id"] for item in gap["left"]], ["silent"])

    def test_a_file_without_sound_passes_and_intermediates_are_left_as_rendered(self):
        path = make_video(self.root / "mute.mp4", sound=False)
        report = export_audit.audit_file(path, facts(), STARTER, sample=lambda _path, _ms: 200)
        self.assertEqual(report["status"], "passed", report)
        measure = mock.Mock()
        for codec in ("prores422hq", "prores4444", "wav", "flac"):
            report = export_audit.audit_file(path, facts(codec), STARTER, measure=measure)
            self.assertEqual(report["status"], "not_checked", codec)
        measure.assert_not_called()
        self.assertEqual(export_audit.audit_file(self.root / "never.mp4", facts(), STARTER)["status"], "not_checked")

    def test_the_owners_loudness_rule_sets_the_target_and_switched_off_it_is_not_checked(self):
        rules = export_audit.audit_rules()
        loud = next(item for item in rules if item.action.get("check") == "loudness")
        loud.action = {**loud.action, "target_lufs": -16.0}
        self.assertEqual(export_audit.loudness_target(rules)["target"], -16.0)
        path = self.root / "f.mp4"
        path.write_bytes(b"x")
        quiet = {"integrated_lufs": -16.2, "peak_dbfs": -5.0}
        report = export_audit.audit_file(path, facts(), rules, measure=lambda _path: quiet, sample=lambda *_a: 200)
        self.assertEqual(report["status"], "passed", "-16.2 is within 1 LU of the owner's -16")
        loud.status = "off"
        measure = mock.Mock()
        export_audit.audit_file(path, facts(), rules, measure=measure, sample=lambda *_a: 200)
        measure.assert_not_called()

    def test_the_limiter_is_added_only_when_the_gain_would_pass_the_peak_limit(self):
        target = export_audit.loudness_target(STARTER)
        chain, gain = export_audit.loudness_filter({"integrated_lufs": -20.0, "peak_dbfs": -12.0}, target)
        self.assertEqual((chain, gain), ("volume=6.00dB", 6.0))
        chain, _gain = export_audit.loudness_filter({"integrated_lufs": -20.0, "peak_dbfs": -3.0}, target)
        self.assertIn("alimiter=limit=", chain)

    def test_the_record_and_the_owners_override(self):
        log = export_audit.AuditLog(self.root / "data")
        report = export_audit.combine(None, {"status": "warn", "found": [], "repaired": [], "error": "", "note": "",
                                            "left": [export_audit.problem("loudness", "silent", "Silent.",
                                                                          repair=False)]})
        project = Project.new("Bayan")
        record = log.add(report, project=project, file=self.root / "a.mp4", source="direct")
        other = log.add(report, project=project, file=self.root / "b.mp4", source="export")
        log.answer(record, "anyway")
        log.answer(other, "deleted")
        records = {item["file"]: item for item in log.records()}
        kept, deleted = records[str(self.root / "a.mp4")], records[str(self.root / "b.mp4")]
        self.assertEqual(kept["override"]["ids"], ["silent"])
        self.assertEqual((kept["override"]["by"], kept["source"], kept["project"]), ("owner", "direct", "Bayan"))
        self.assertNotIn("override", deleted)
        self.assertEqual(deleted["answer"], "deleted")
        lines = (self.root / "data" / export_audit.LOG_NAME).read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 4)
        self.assertTrue(all(json.loads(line) for line in lines))
        with self.assertRaises(ValueError):
            log.answer(record, "maybe")


def short_editor():
    """A vertical sequence with a talk clip and a caption in the bottom button area."""
    editor = Editor(Project.new("Short"))
    editor.set_sequence_settings(width=1080, height=1920, fps=30)
    talk = Source("src-talk", "C:/cutroom-fixture/talk.mp4", "talk.mp4", "Video", 60000, True, True, width=1920,
                  height=1080, fps=30.0)
    editor.add_clip(editor.add_source(talk), "v1", start_ms=0, in_ms=0, duration_ms=4000)
    track = editor.add_track("Video")
    editor.rename_track(track, "Captions")
    caption = editor.add_graphic(Graphic(kind="text", text="bottom", x=100, y=1650, width=880, height=160), track,
                                 0, 2000, name="Caption")
    return editor, caption


class ProjectAuditTests(unittest.TestCase):
    def test_text_in_the_button_area_moves_out_as_one_undo_step(self):
        editor, caption = short_editor()
        depth = editor.revision
        report = export_audit.repair_project(editor, STARTER)
        self.assertEqual(report["status"], "repaired", report)
        self.assertEqual([item["id"] for item in report["found"]], [f"zone:{caption}"])
        self.assertEqual(report["left"], [])
        self.assertIn("one undo step", report["repaired"][0])
        self.assertEqual(export_audit.project_problems(editor.project, STARTER), [])
        self.assertEqual(editor._undo_labels[-1], export_audit.GROUP_LABEL)
        self.assertEqual(editor.revision, depth + 1, "One step")
        editor.undo()
        self.assertEqual([item["id"] for item in export_audit.project_problems(editor.project, STARTER)],
                         [f"zone:{caption}"], "Ctrl+Z puts the text back")

    def test_a_landscape_sequence_a_switched_off_rule_and_a_frozen_project_change_nothing(self):
        editor, _caption = short_editor()
        frozen = export_audit.project_report(editor.project, STARTER)
        self.assertEqual((frozen["status"], len(frozen["left"]), frozen["repaired"]), ("warn", 1, []))
        rules = export_audit.audit_rules()
        next(item for item in rules if item.action.get("check") == "safe_zones").status = "off"
        revision = editor.revision
        self.assertEqual(export_audit.repair_project(editor, rules)["status"], "passed")
        self.assertEqual(editor.revision, revision)
        editor.set_sequence_settings(width=1920, height=1080, fps=30)
        revision = editor.revision
        self.assertEqual(export_audit.repair_project(editor, STARTER)["found"], [])
        self.assertEqual(editor.revision, revision)

    def test_facts_follow_the_in_out_range(self):
        editor, _caption = short_editor()
        editor.set_timeline_range(500, 3000)
        whole = export_audit.facts_for(editor.project, {"codec": "h264"})
        part = export_audit.facts_for(editor.project, {"codec": "mp3", "range": "in-out"})
        self.assertEqual((whole["offset_ms"], whole["duration_ms"]), (0, 4000))
        self.assertEqual((part["offset_ms"], part["duration_ms"], part["codec"]), (500, 2500, "mp3"))
        self.assertIn([0, 4000], whole["picture_spans"])


class DirectSettingsTests(unittest.TestCase):
    def test_the_x9_values_and_never_over_another_file(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-direct-") as directory:
            root = Path(directory)
            project = Project.new("Bayan")
            project.width, project.height = 1920, 1080
            today = date(2026, 11, 12)
            with mock.patch("export_defaults.documents_folder", return_value=root / "Documents"):
                unsaved = export_defaults.direct_settings(project, None, today=today)
            folder = root / "Documents" / "Cutroom Exports"
            self.assertTrue(folder.is_dir(), "The unsaved project's folder is made")
            self.assertEqual(Path(unsaved["path"]), folder / "Bayan - 2026-11-12.mp4")
            self.assertEqual({key: unsaved[key] for key in ("codec", "quality", "range", "overwrite", "watermark",
                                                             "reference")},
                             {"codec": "h264", "quality": "High", "range": "all", "overwrite": False,
                              "watermark": False, "reference": False})
            self.assertEqual((unsaved["width"], unsaved["height"]), export_defaults.default_size(project))
            self.assertEqual(unsaved["fps"], export_defaults.default_fps(project))
            saved_file = root / "Bayan.cutroom.json"
            (root / "Bayan - 2026-11-12.mp4").write_bytes(b"kept")
            saved = export_defaults.direct_settings(project, saved_file, today=today)
            self.assertEqual(Path(saved["path"]), root / "Bayan - 2026-11-12 (2).mp4", "Never over another file")


class WindowAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        import main_window
        self._folder = tempfile.TemporaryDirectory(prefix="cutroom-export-audit-window-")
        self.root = Path(self._folder.name)
        self.window = main_window.MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window._error = mock.Mock()
        self.window._export_encoder = lambda cancel: None
        # The job runs at once on this thread (the audit is part of the export's job).
        self.window._start_job = lambda work, done, label, kind: done(work(threading.Event(), None))

    def tearDown(self):
        box = getattr(self.window, "_export_audit_box", None)
        if box is not None:
            box.close()
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self._folder.cleanup()

    def records(self):
        return export_audit.AuditLog(self.window.data_dir).records()

    def export(self, writer, settings=None, name="out.mp4"):
        import main_window
        window = self.window
        destination = self.root / name
        window._export_settings = dict(settings or {"range": "all", "codec": "h264", "quality": "High"})
        window._last_export = (Project.new("Out"), destination, False)

        def render(snapshot, out, **_options):
            writer(Path(out))
            return out
        with mock.patch.object(main_window, "render_project", side_effect=render), \
                mock.patch.object(window.content_policy, "check_file",
                                  return_value=mock.Mock(status="ok")):
            window._render_export()
        return destination

    def test_export_media_repairs_records_and_says_so(self):
        path = self.export(lambda out: make_video(out, volume_db=-10))
        message = self.window.statusBar().currentMessage()
        self.assertIn("Export complete", message)
        self.assertIn("The export audit repaired: The sound was raised", message)
        (record,) = self.records()
        self.assertEqual((record["status"], record["source"], record["file"]), ("repaired", "export", str(path)))
        self.assertIsNone(getattr(self.window, "_export_audit_box", None), "Nothing left: no warning")
        self.window._error.assert_not_called()

    def test_what_is_left_is_a_non_modal_warning_and_keep_anyway_is_recorded(self):
        path = self.export(lambda out: make_video(out, volume_db=-200))
        box = self.window._export_audit_box
        self.assertTrue(box.isVisible())
        self.assertFalse(box.isModal(), "The warning never blocks the work")
        self.assertIn("The export is silent", box.text())
        keep = next(button for button in box.buttons() if button.text() == "Keep It Anyway")
        keep.click()
        (record,) = self.records()
        self.assertEqual(record["status"], "warn")
        self.assertEqual(record["override"]["ids"], ["silent"])
        self.assertTrue(path.is_file())
        self.assertIn("Kept anyway", self.window.statusBar().currentMessage())
        # Delete the Export removes the file and the Watch pass's frame strip; the project is untouched.
        import watch_pass
        strip = watch_pass.audit_folder(path)
        strip.mkdir(exist_ok=True)
        (strip / "cut-1-before.jpg").write_bytes(b"x")
        self.window._answer_export_audit(record, path, "deleted")
        self.assertFalse(path.exists())
        self.assertFalse(strip.exists(), "The <export>.audit folder goes with the export")

    def test_a_finding_with_a_fix_shows_the_fix_under_its_line(self):
        record = {"left": [{"id": "watch:frozen", "text": "The picture freezes at 0:12 for 2.0 s.",
                            "fix": "Check the clip at 0:12; re-export."},
                           {"id": "silent", "text": "The export is silent."}]}
        self.window._warn_export_audit(record, self.root / "talk.mp4")
        text = self.window._export_audit_box.text()
        self.assertIn("- The picture freezes at 0:12 for 2.0 s.\n    Fix: Check the clip at 0:12; re-export.", text)
        self.assertIn("- The export is silent.\n", text + "\n")
        self.assertNotIn("Fix: \n", text)
        self.window._export_audit_box.close()

    def test_intermediates_and_unwritten_files_are_not_audited(self):
        self.export(lambda out: make_video(out, volume_db=-10),
                    {"range": "all", "codec": "prores422hq", "quality": "High"})
        self.export(lambda out: None, name="unwritten.mp4")
        self.assertEqual(self.records(), [])
        self.assertEqual(self.window.statusBar().currentMessage(), f"Export complete: {self.root / 'unwritten.mp4'}")

    def test_a_queued_export_never_asks_and_its_item_says_what_is_left(self):
        window = self.window
        item = window.job_queue.add("export", "Out -> out.mp4", {"values": {"path": str(self.root / "q.mp4")},
                                                                  "project": Project.new("Q").to_dict()})
        window._queue_item = item
        report = export_audit.combine(None, {"status": "warn", "found": [], "repaired": [], "error": "", "note": "",
                                            "left": [export_audit.problem("loudness", "silent", "Silent here.",
                                                                          repair=False)]})
        with mock.patch.object(QMessageBox, "show", side_effect=AssertionError("no box for the queue")):
            window._export_succeeded(self.root / "q.mp4", report, source="queue")
        window._queue_item = None
        self.assertIn("Silent here.", item["message"])
        self.assertEqual(self.records()[0]["source"], "queue")
        self.assertNotIn("override", self.records()[0])

    def test_export_media_moves_text_out_of_the_button_area_before_the_render(self):
        import main_window
        window = self.window
        editor, caption = short_editor()
        window.editor.reset(editor.project, saved=True)
        rendered = []

        def accept(dialog):
            dialog.folder.setText(str(self.root))
            dialog.file_name.setText("short.mp4")
            dialog.accept()
            return dialog.result()
        with mock.patch.object(main_window.ExportDialog, "exec", new=accept), \
                mock.patch.object(main_window, "render_project",
                                  side_effect=lambda snapshot, out, **_o: rendered.append(snapshot) or None):
            window.export_mp4()
        self.assertEqual(export_audit.project_problems(window.editor.project, STARTER), [], "Repaired in the project")
        self.assertEqual(export_audit.project_problems(rendered[0], STARTER), [], "and in what was rendered")
        window.editor.undo()
        self.assertEqual(len(export_audit.project_problems(window.editor.project, STARTER)), 1, "One undo step")
        window._error.assert_not_called()

    def test_direct_final_export_uses_the_x9_values_saves_the_project_and_waits_for_a_running_job(self):
        import main_window
        window = self.window
        editor = Editor(Project.new("Bayan"))
        editor.set_sequence_settings(width=1920, height=1080, fps=30)
        picture = Source("p", str(self.root / "p.png"), "p.png", "Image", 5000, True, False, width=1920,
                         height=1080)
        editor.add_clip(editor.add_source(picture), "v1", start_ms=0, in_ms=0, duration_ms=1000)
        window.editor.reset(editor.project, saved=False)
        window.project_path = self.root / "Bayan.cutroom.json"
        captured = {}
        busy = mock.Mock()
        window.job, window._job_kind = busy, "range"
        def render(snapshot, out, **options):
            captured.update(options, out=out)
            return make_video(Path(out), volume_db=-10)
        with mock.patch.object(main_window, "render_project", side_effect=render), \
                mock.patch.object(window.content_policy, "check_file", return_value=mock.Mock(status="ok")):
            self.assertTrue(window.export_direct("Complete Edit"))
            busy.cancel.assert_called_once_with()
            self.assertEqual(captured, {}, "Waits for the running job")
            window.job = None
            deadline = time.monotonic() + 10
            while not captured and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
        self.assertEqual(Path(captured["out"]), self.root / f"Bayan - {date.today().isoformat()}.mp4")
        self.assertEqual((captured["width"], captured["height"], captured["quality"]), (1920, 1080, "High"))
        self.assertTrue((self.root / "Bayan.cutroom.json").is_file(), "The project is saved first")
        self.assertFalse(window.editor.dirty, "and stays open and editable")
        self.assertEqual(window._export_settings["codec"], "h264")
        (record,) = self.records()
        self.assertEqual((record["source"], record["status"]), ("direct", "repaired"), "Audited like Export Media")
        window._error.assert_not_called()


if __name__ == "__main__":
    unittest.main()
