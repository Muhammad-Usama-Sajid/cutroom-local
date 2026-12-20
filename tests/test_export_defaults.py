"""Export Media's starting values (the owner's decision X9): "Project Name - YYYY-MM-DD.mp4" beside the project or in
Documents\\Cutroom Exports, 1080p or 2K by the footage (the short side), the source frame rate, Replace / Keep both.
No render runs here; the Documents folder is always a temporary folder."""

from datetime import date
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog

import export_defaults
from export_dialog import ExportDialog
from project import Clip, Project, Source

DAY = date(2026, 11, 12)


def picture(source_id, width, height, *, fps=30.0, media_type="Video"):
    return Source(source_id, f"C:/fixtures/{source_id}.mp4", source_id, media_type, 10_000, True, True,
                  width=width, height=height, fps=fps)


def sequence(width, height, fps=30, *sources, lengths=None):
    """A project of ``width`` x ``height`` with each source on V1 (``lengths`` ms each, default 1000)."""
    project = Project.new()
    project.width, project.height, project.fps = width, height, fps
    project.sources = list(sources)
    start = 0
    for index, source in enumerate(sources):
        length = (lengths or [1000] * len(sources))[index]
        project.clips.append(Clip(f"clip-{index}", source.id, "v1", start, 0, length))
        start += length
    return project


class ExportDefaultsTests(unittest.TestCase):
    def test_size_is_1080p_or_2k_by_the_footage_on_the_short_side(self):
        cases = [
            ((1920, 1080), [(1920, 1080)], (1920, 1080)),       # 1080p footage: 1080p.
            ((3840, 2160), [(3840, 2160)], (2560, 1440)),       # 4K footage: 2K, not 4K.
            ((1920, 1080), [(2560, 1440)], (2560, 1440)),       # 2K footage on a 1080p sequence: 2K.
            ((1920, 1080), [(2400, 1350)], (1920, 1080)),       # Short side 1350 < 1440: 1080p.
            ((1080, 1920), [(1080, 1920)], (1080, 1920)),       # 9:16: the short side is 1080.
            ((1080, 1920), [(2160, 3840)], (1440, 2560)),       # 9:16 from 4K phone video: 2K is 1440 x 2560.
            ((1080, 1080), [(3000, 3000)], (1440, 1440)),       # Square.
            ((3840, 2160), [(1920, 1080)], (1920, 1080)),       # A 4K sequence of 1080p footage: 1080p.
            ((1280, 720), [(1920, 1080)], (1920, 1080)),        # Smaller sequence, 1080p footage.
            # Changed by the owner's decision 56 (14 November): smaller than 1080p is enlarged to 1080p, keeping the
            # shape (P13 kept these at their own size: (1280, 720) and (320, 180)).
            ((1280, 720), [(1280, 720)], (1920, 1080)),
            ((320, 180), [(160, 90)], (1920, 1080)),
            ((720, 1280), [(720, 1280)], (1080, 1920)),         # A 720p phone video, upright.
            ((640, 480), [(640, 480)], (1440, 1080)),           # 4:3 keeps its shape.
            ((854, 480), [(854, 480)], (1922, 1080)),           # Even sizes only.
            ((1920, 1080), [(4000, 3000, "Image")], (2560, 1440)),  # A big photo counts as a picture source.
        ]
        for (width, height), shapes, expected in cases:
            sources = [picture(f"s{i}", *shape[:2], media_type=shape[2] if len(shape) > 2 else "Video")
                       for i, shape in enumerate(shapes)]
            with self.subTest(sequence=(width, height), footage=shapes):
                self.assertEqual(export_defaults.default_size(sequence(width, height, 30, *sources)), expected)
        empty = sequence(1920, 1080, 30)
        self.assertEqual(export_defaults.default_size(empty), (1920, 1080), "Graphics or sound only: 1080p")
        on_audio_track = sequence(1920, 1080, 30, picture("big", 3840, 2160))
        on_audio_track.clips[0].track_id = "a1"
        self.assertEqual(export_defaults.default_size(on_audio_track), (1920, 1080),
                         "Only pictures on video tracks count")

    def test_frame_rate_is_the_sequence_or_the_main_videos_own(self):
        rate = export_defaults.default_fps
        self.assertEqual(rate(sequence(1920, 1080, 30, picture("a", 1920, 1080, fps=25.0))), 25,
                         "A sequence still at the starting 30 fps takes the video's 25 fps")
        self.assertEqual(rate(sequence(1920, 1080, 30, picture("a", 1920, 1080, fps=59.94))), "60000/1001")
        self.assertEqual(rate(sequence(1920, 1080, 30, picture("a", 1920, 1080, fps=30.0))), 30)
        self.assertEqual(rate(sequence(1920, 1080, 30, picture("a", 1920, 1080, fps=29.8))), 30,
                         "A phone's uneven average stays 30")
        mixed = sequence(1920, 1080, 30, picture("short", 1920, 1080, fps=25.0), picture("long", 1920, 1080, fps=30.0),
                         lengths=[1000, 5000])
        self.assertEqual(rate(mixed), 30, "The video filling most of the timeline decides")
        self.assertEqual(rate(sequence(1920, 1080, "30000/1001", picture("a", 1920, 1080, fps=23.976))), "30000/1001",
                         "A rate the sequence took from its first video, or one chosen by hand, is kept")
        self.assertEqual(rate(sequence(1920, 1080, 25)), 25)
        self.assertEqual(rate(sequence(1920, 1080, 30)), 30, "No video: the sequence's rate")

    def test_names_folders_and_keep_both(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-export-defaults-") as directory:
            root = Path(directory)
            documents = root / "Documents"
            with patch("export_defaults.documents_folder", return_value=documents):
                unsaved = Project.new()
                self.assertEqual(export_defaults.default_output_path(unsaved, None, today=DAY),
                                 documents / "Cutroom Exports" / "Untitled - 2026-11-12.mp4")
                self.assertFalse(documents.exists(), "Only accepting an export makes the folder")
            named = Project.new("Juma Bayan: part 1")
            saved = root / "Projects" / "bayan.cutroom.json"
            self.assertEqual(export_defaults.default_output_path(named, saved, today=DAY),
                             root / "Projects" / "Juma Bayan_ part 1 - 2026-11-12.mp4")
            self.assertEqual(export_defaults.default_file_name(Project.new(), saved, today=DAY),
                             "bayan - 2026-11-12.mp4", "A saved project still called Untitled takes its file's name")
            existing = root / "Talk - 2026-11-12.mp4"
            existing.write_bytes(b"x")
            self.assertEqual(export_defaults.keep_both_path(existing).name, "Talk - 2026-11-12 (2).mp4")
            (root / "Talk - 2026-11-12 (2).mp4").write_bytes(b"x")
            self.assertEqual(export_defaults.keep_both_path(existing).name, "Talk - 2026-11-12 (3).mp4")
            self.assertEqual(export_defaults.keep_both_path(root / "Talk - 2026-11-12 (2).mp4").name,
                             "Talk - 2026-11-12 (3).mp4", "A numbered name counts on, not (2) (2)")
            taken = [(root / "Talk - 2026-11-12 (3).mp4").resolve()]
            self.assertEqual(export_defaults.keep_both_path(existing, taken).name, "Talk - 2026-11-12 (4).mp4")


class UploadSizeAndWhatsAppTests(unittest.TestCase):
    """The owner's decision 52 (14 November 2026): a 1440p upload only from 1440p+ footage (R18), a WhatsApp preset
    for his groups (R17) that keeps every file under WhatsApp's video size limit."""

    def test_1440p_only_from_footage_of_1440p_or_more(self):
        small = sequence(1920, 1080, 30, picture("a", 1920, 1080))
        big = sequence(1920, 1080, 30, picture("b", 2560, 1440))
        self.assertFalse(export_defaults.upload_1440_allowed(small))
        self.assertFalse(export_defaults.upload_1440_allowed(sequence(1920, 1080, 30)), "No footage: no 1440p")
        self.assertTrue(export_defaults.upload_1440_allowed(big))
        self.assertTrue(export_defaults.upload_1440_allowed(sequence(1920, 1080, 30, picture("c", 3840, 2160))))
        self.assertEqual(export_defaults.upload_master_size(small, prefer_1440=True), (1920, 1080),
                         "1080p footage is not enlarged to 1440p for YouTube")
        self.assertEqual(export_defaults.upload_master_size(big, prefer_1440=True), (2560, 1440))

    def test_whatsapp_limits_are_written_down_with_their_source(self):
        self.assertEqual(export_defaults.WHATSAPP["source"], "https://faq.whatsapp.com/453914586839706")
        self.assertEqual(export_defaults.WHATSAPP["read"], "2026-11-14")
        smallest = min(limit["mb"] for limit in export_defaults.WHATSAPP["video_limits"])
        self.assertEqual(smallest, 64)
        self.assertLess(export_defaults.WHATSAPP_FILE_MB, smallest, "Every file aims under the smaller limit")

    def test_whatsapp_size_is_720p_in_the_sequences_shape(self):
        size = export_defaults.whatsapp_size
        self.assertEqual(size(sequence(1920, 1080, 30)), (1280, 720))
        self.assertEqual(size(sequence(1080, 1920, 30)), (720, 1280))
        self.assertEqual(size(sequence(1080, 1080, 30)), (720, 720))
        self.assertEqual(size(sequence(640, 360, 30)), (640, 360), "A smaller video is not enlarged")

    def test_a_long_talk_is_split_and_every_file_fits(self):
        plan = export_defaults.whatsapp_plan
        short = plan(0, 3 * 60_000)
        self.assertEqual(len(short["parts"]), 1)
        self.assertEqual(short["parts"][0]["video_kbps"], export_defaults.WHATSAPP_MAX_VIDEO_KBPS)
        ten = plan(0, 10 * 60_000)
        self.assertEqual((len(ten["parts"]), ten["split"]), (1, False))
        talk = plan(0, 45 * 60_000)
        self.assertEqual(len(talk["parts"]), 3)
        self.assertTrue(talk["split"])
        self.assertEqual([p["start_ms"] for p in talk["parts"]], [0, 15 * 60_000, 30 * 60_000])
        for part in [*short["parts"], *ten["parts"], *talk["parts"]]:
            seconds = (part["end_ms"] - part["start_ms"]) / 1000
            megabytes = (part["video_kbps"] + talk["audio_kbps"]) * seconds / 8000
            self.assertLess(megabytes, export_defaults.WHATSAPP_FILE_MB, part)
            self.assertGreaterEqual(part["video_kbps"], export_defaults.WHATSAPP_MIN_VIDEO_KBPS, part)
        with self.assertRaisesRegex(ValueError, "nothing to export"):
            plan(5000, 5000)

    def test_a_part_never_ends_inside_protected_recitation(self):
        recitation = [14 * 60_000, 16 * 60_000]  # Over the first even cut at 15:00.
        talk = export_defaults.whatsapp_plan(0, 45 * 60_000, avoid=[recitation])
        self.assertEqual(talk["parts"][0]["end_ms"], recitation[0], "The cut moves to the recitation's start")
        for part in talk["parts"]:
            self.assertFalse(recitation[0] < part["end_ms"] < recitation[1], part)

    def test_the_renders_name_the_parts_and_keep_the_recitation_whole(self):
        talk = picture("talk", 1920, 1080)
        talk.duration_ms = 45 * 60_000
        talk.protected_ranges = [[14 * 60_000, 16 * 60_000]]
        project = sequence(1920, 1080, 30, talk, lengths=[45 * 60_000])
        with tempfile.TemporaryDirectory(prefix="cutroom-whatsapp-") as folder:
            destination = Path(folder) / "Bayan - 2026-11-14.mp4"
            (Path(folder) / "Bayan - 2026-11-14 - part 2 of 3.mp4").write_bytes(b"an earlier file stays")
            renders = export_defaults.whatsapp_renders(project, {"range": "all"}, destination)
        self.assertEqual([Path(item["path"]).name for item in renders],
                         ["Bayan - 2026-11-14 - part 1 of 3.mp4", "Bayan - 2026-11-14 - part 2 of 3 (2).mp4",
                          "Bayan - 2026-11-14 - part 3 of 3.mp4"])
        self.assertEqual(renders[0]["end_ms"], 14 * 60_000, "Not cut inside the protected recitation")
        pairs = dict(zip(renders[0]["video_args"][::2], renders[0]["video_args"][1::2]))
        self.assertEqual((pairs["-c:v"], pairs["-b:v"]), ("libx264", f"{renders[0]['video_kbps']}k"))
        self.assertEqual(renders[0]["audio_args"], ["-c:a", "aac", "-b:a", "96k"])
        single = export_defaults.whatsapp_renders(sequence(1920, 1080, 30, picture("a", 1920, 1080)),
                                                  {"range": "all"}, destination)
        self.assertEqual([item["path"] for item in single], [str(destination)], "One file keeps its approved name")

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is needed")
    def test_ffmpeg_keeps_a_whatsapp_file_under_its_size(self):
        """A real encode of busy pictures (moving grain) with the preset's arguments stays under the plan's size."""
        plan = export_defaults.whatsapp_plan(0, 6000, file_mb=0.6)
        part = plan["parts"][0]
        args = export_defaults.whatsapp_args(part["video_kbps"], 30)
        with tempfile.TemporaryDirectory(prefix="cutroom-whatsapp-encode-") as folder:
            out = Path(folder) / "whatsapp.mp4"
            command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "lavfi", "-i",
                       "testsrc2=s=1280x720:r=30:d=6,noise=alls=20:allf=t", "-f", "lavfi", "-i",
                       "sine=f=440:d=6:sample_rate=48000", *args["video_args"], *args["audio_args"],
                       "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(out)]
            done = subprocess.run(command, capture_output=True, text=True, timeout=180)
            self.assertEqual(done.returncode, 0, done.stderr)
            size = out.stat().st_size
        self.assertLess(size, 0.6 * 1_000_000, f"{size} bytes")


class ExportDialogDefaultsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-export-defaults-dialog-")
        self.root = Path(self.temporary.name)
        self.documents = self.root / "Documents"
        patcher = patch("export_defaults.documents_folder", return_value=self.documents)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.dialogs = []

    def tearDown(self):
        for dialog in self.dialogs:
            dialog.close()
            dialog.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def dialog(self, project, **options):
        dialog = ExportDialog(project, today=DAY, **options)
        self.dialogs.append(dialog)
        return dialog

    def test_unsaved_project_goes_to_cutroom_exports_made_on_export(self):
        project = sequence(3840, 2160, 30, picture("a", 3840, 2160, fps=25.0))
        dialog = self.dialog(project)
        self.assertEqual(dialog.file_name.text(), "Untitled - 2026-11-12.mp4")
        self.assertEqual(Path(dialog.folder.text()), self.documents / "Cutroom Exports")
        values = dialog.settings()
        self.assertEqual((values["width"], values["height"], values["fps"]), (2560, 1440, 25))
        self.assertEqual(dialog.resolution_combo.currentText(), "Custom", "Shown as a change the owner can undo")
        self.assertIn("2K", dialog.defaults_hint.text())
        self.assertIn("25 fps, the main video's own rate", dialog.defaults_hint.text())
        dialog.reject()
        self.assertFalse(self.documents.exists(), "Cancel makes no folder")
        dialog.accept()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted, dialog.error_label.text())
        self.assertTrue((self.documents / "Cutroom Exports").is_dir())
        self.assertEqual(list((self.documents / "Cutroom Exports").iterdir()), [], "The dialog renders nothing")

    def test_saved_project_exports_beside_its_file_and_manual_values_stay(self):
        project = sequence(1920, 1080, 30, picture("a", 1920, 1080))
        project.name = "Wedding"
        saved = self.root / "Wedding.cutroom.json"
        dialog = self.dialog(project, project_path=saved)
        self.assertEqual(dialog.settings()["path"], str((self.root / "Wedding - 2026-11-12.mp4").resolve()))
        self.assertEqual(dialog.resolution_combo.currentText(), "Match Sequence")
        self.assertEqual(dialog.fps_combo.currentText(), "Match Sequence")
        dialog.target_combo.setCurrentText("Vertical 1080x1920 (Shorts / Reels / TikTok)")
        self.assertEqual((dialog.settings()["width"], dialog.settings()["height"]), (1080, 1920),
                         "The platform presets still apply")
        remembered = self.dialog(project, project_path=saved, initial=dialog.settings())
        self.assertEqual((remembered.settings()["width"], remembered.settings()["height"]), (1080, 1920))
        clash = self.dialog(project, project_path=self.root / "film.mp4")
        clash.file_name.setText("film.mp4")
        clash.accept()
        self.assertIn("project file", clash.error_label.text())
        self.assertEqual(clash.result(), QDialog.DialogCode.Rejected)

    def test_a_720p_recording_starts_at_1080p_and_a_size_chosen_by_hand_stays(self):
        """The owner's decision 56: an under-1080p recording is exported at 1080p by the starting values (and by
        Direct Final Export); a size he set himself in Export Media is kept."""
        project = sequence(1280, 720, 30, picture("a", 1280, 720))
        dialog = self.dialog(project)
        self.assertEqual((dialog.settings()["width"], dialog.settings()["height"]), (1920, 1080))
        self.assertIn("enlarged to 1080p", dialog.defaults_hint.text())
        direct = export_defaults.direct_settings(project, self.root / "talk.cutroom.json", today=DAY)
        self.assertEqual((direct["width"], direct["height"]), (1920, 1080))
        chosen = self.dialog(project, initial={"width": 1280, "height": 720})
        self.assertEqual((chosen.settings()["width"], chosen.settings()["height"]), (1280, 720))

    def test_the_1440p_upload_is_offered_only_for_1440p_footage(self):
        """R18: with 1080p footage the 1440p choice is shown but cannot be chosen; a remembered 1440p choice becomes
        1080p; with 1440p footage it is offered."""
        small = self.dialog(sequence(1920, 1080, 30, picture("a", 1920, 1080)))
        index = small.upload_master_combo.findData("1440")
        self.assertFalse(small.upload_master_combo.model().item(index).isEnabled())
        self.assertIn("1440p or larger", small.upload_master_combo.itemData(index, Qt.ItemDataRole.ToolTipRole))
        small.upload_master_combo.setCurrentIndex(index)  # Only a script can still pick it: it is 1080p.
        values = small.settings()
        self.assertEqual((values["upload_master"], values["width"], values["height"]), ("1080", 1920, 1080))
        self.assertIn("1440p or larger", small.upload_master_hint.text())
        remembered = self.dialog(sequence(1920, 1080, 30, picture("a", 1920, 1080)), initial={"upload_master": "1440"})
        self.assertEqual(remembered.settings()["upload_master"], "1080")
        big = self.dialog(sequence(1920, 1080, 30, picture("b", 3840, 2160)))
        index = big.upload_master_combo.findData("1440")
        self.assertTrue(big.upload_master_combo.model().item(index).isEnabled())
        big.upload_master_combo.setCurrentIndex(index)
        values = big.settings()
        self.assertEqual((values["upload_master"], values["width"], values["height"]), ("1440", 2560, 1440))

    def test_the_whatsapp_preset_fills_h264_720p_and_the_size_limit(self):
        import export_dialog
        project = sequence(1920, 1080, 30, picture("a", 1920, 1080), lengths=[45 * 60_000])
        dialog = self.dialog(project)
        dialog.codec_combo.setCurrentIndex(dialog.codec_combo.findData("hevc"))
        dialog.target_combo.setCurrentText(export_dialog.WHATSAPP_PRESET)
        values = dialog.settings()
        self.assertEqual((values["codec"], values["width"], values["height"], values["upload_master"]),
                         ("h264", 1280, 720, "whatsapp"))
        self.assertFalse(values["fast_export"], "The software encoder keeps the size exact")
        hint = dialog.upload_master_hint.text()
        for words in ("1280 x 720", "3 files", "64 MB", "2026-11-14", "Document"):
            self.assertIn(words, hint)
        self.assertIn("under 60 MB", dialog.quality_label.text())
        restored = self.dialog(project, initial=dict(values))
        self.assertEqual(restored.settings()["upload_master"], "whatsapp", "The choice survives a retry")

    def test_existing_file_offers_replace_or_keep_both(self):
        project = sequence(1920, 1080, 30, picture("a", 1920, 1080))
        existing = self.root / "Talk - 2026-11-12.mp4"
        existing.write_bytes(b"the earlier export stays")
        project.name = "Talk"
        dialog = self.dialog(project, project_path=self.root / "Talk.cutroom.json")
        with patch("export_dialog.ask_existing_output", return_value="keep") as ask:
            dialog.accept()
        self.assertEqual(ask.call_args.args[2].name, "Talk - 2026-11-12 (2).mp4")
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        values = dialog.settings()
        self.assertEqual(Path(values["path"]).name, "Talk - 2026-11-12 (2).mp4")
        self.assertFalse(values["overwrite"], "Keep both never replaces")
        self.assertEqual(existing.read_bytes(), b"the earlier export stays")
        again = self.dialog(project, project_path=self.root / "Talk.cutroom.json")
        with patch("export_dialog.ask_existing_output", return_value="replace"):
            again.accept()
        self.assertTrue(again.settings()["overwrite"])
        self.assertEqual(Path(again.settings()["path"]).name, "Talk - 2026-11-12.mp4")

    def test_the_question_names_its_three_choices(self):
        import export_dialog
        from PySide6.QtWidgets import QMessageBox
        seen = {}

        def answer(box):
            seen["title"] = box.windowTitle()
            seen["buttons"] = [button.text() for button in box.buttons()]
            seen["default"] = box.defaultButton().text()
            next(button for button in box.buttons() if button.text() == "Keep both").click()
            return 0
        with patch.object(QMessageBox, "exec", new=answer):
            choice = export_dialog.ask_existing_output(None, self.root / "a.mp4", self.root / "a (2).mp4")
        self.assertEqual(choice, "keep")
        self.assertEqual(seen["title"], "Replace Existing MP4")
        self.assertEqual(seen["default"], "Keep both", "The safe choice is the default")
        self.assertIn("Replace", seen["buttons"])
        self.assertEqual(len(seen["buttons"]), 3)


class WindowExportDefaultsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_window_passes_the_project_file_and_forgets_another_projects_values(self):
        import main_window
        with tempfile.TemporaryDirectory(prefix="cutroom-export-defaults-window-") as directory:
            root = Path(directory)
            with patch("export_defaults.documents_folder", return_value=root / "Documents"):
                window = main_window.MainWindow(data_dir=root / "appdata", offer_recovery=False)
                try:
                    window.editor.project.sources = [picture("a", 1920, 1080)]
                    window.editor.project.clips = [Clip("c", "a", "v1", 0, 0, 1000)]
                    seen = []

                    def look(dialog):
                        seen.append((dialog.project_path, dialog.file_name.text(), dialog.folder.text()))
                        return QDialog.DialogCode.Rejected
                    with patch.object(ExportDialog, "exec", new=look):
                        window.export_mp4()
                        window._export_settings = {"path": str(root / "other.mp4"), "filename": "other.mp4",
                                                   "folder": str(root), "owner": window._export_owner()}
                        window.export_mp4()
                        window.project_path = root / "Saved.cutroom.json"  # Saved since: another owner.
                        window.queue_export()
                    today = date.today().isoformat()
                    self.assertEqual(seen[0], (None, f"Untitled - {today}.mp4",
                                               str(root / "Documents" / "Cutroom Exports")))
                    self.assertEqual(seen[1][1], "other.mp4", "This project's own last choice is remembered")
                    self.assertEqual(seen[2], (root / "Saved.cutroom.json", f"Saved - {today}.mp4", str(root)))
                finally:
                    window.editor.mark_saved()
                    window.close()
                    window.deleteLater()
                    self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
