"""Brand Kit (owner's addendum r3 section 6; order of work step 7): the kit format and store (versions, duplicate,
delete, .zip export / import with font licences), the brand.* commands, the content check on kit files, and the
window: panel, offered (never silent) updates, new projects, captions, titles and the export watermark."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QMessageBox

import brand_kit
from brand_kit import BrandKitError, BrandKitStore, HeldMedia
import command_catalog
from command_fixtures import FIXTURE_DIR, basic, brand_kit_fixture
from content_policy import ContentPolicy, PolicyError, Verdict
from project import Editor, clone_data

command_catalog.install_commands()


def _picture(path: Path, width=200, height=100, colour="#d02020") -> Path:
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor(colour))
    assert image.save(str(path))
    return path


class _Score:
    def __init__(self, score):
        self.value = score

    def score(self, _picture):
        return self.value


class _Probe:
    """probe_media stand-in for pictures (no FFmpeg needed)."""

    def __call__(self, path):
        from project import Source
        image = QImage(str(path))
        return Source("p", str(path), Path(path).name, "Image", 5000, True, False, image.width(), image.height(), 0.0)


def _ok(_path, _media_type, _duration_ms):
    return Verdict("ok", 0.01, 0, 1)


class BrandKitStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-brandkit-")
        self.root = Path(self.temporary.name)
        self.store = BrandKitStore(self.root / "brand_kits")

    def tearDown(self):
        brand_kit.unregister_fonts()  # Later tests (caption burn-in) assume the offscreen font set is unchanged.
        self.temporary.cleanup()

    def test_saving_raises_the_version_and_keeps_every_version(self):
        kit = self.store.create("Channel One")
        self.assertEqual(kit["version"], 1)
        self.assertEqual([k["name"] for k in self.store.kits()], ["Channel One"])
        kit["colors"]["accent"] = "#00ff88"
        saved = self.store.save(kit)
        self.assertEqual(saved["version"], 2)
        self.assertEqual(self.store.get(kit["id"])["colors"]["accent"], "#00ff88")
        self.assertEqual(self.store.get(kit["id"], 1)["colors"]["accent"], "#ffd400", "Version 1 is kept")
        self.assertEqual(self.store.get(kit["id"], 2)["version"], 2)

    def test_duplicate_and_delete(self):
        kit = self.store.create("Channel One")
        logo = _picture(self.root / "logo.png")
        self.store.add_media(kit, "logos", "primary", logo, probe=_Probe(), check=_ok)
        self.store.save(kit)
        copy = self.store.duplicate(kit["id"], "Series Two")
        self.assertNotEqual(copy["id"], kit["id"])
        self.assertEqual(copy["version"], 1)
        self.assertTrue((self.store.kit_folder(copy["id"]) / copy["logos"]["primary"]["file"]).is_file())
        self.store.delete(kit["id"])
        self.assertEqual([k["name"] for k in self.store.kits()], ["Series Two"])
        self.assertTrue((self.store.kit_folder(kit["id"]) / kit["logos"]["primary"]["file"]).is_file(),
                        "A deleted kit's files stay, so projects that used them keep working")

    def test_the_format_is_checked(self):
        kit = brand_kit.new_kit("Checked")
        for change, words in ((lambda k: k["colors"].update(text="white"), "colour 'text'"),
                              (lambda k: k["watermark"]["16:9"].update(size=0.9), "16:9 watermark size"),
                              (lambda k: k["watermark"].update(on_shorts="yes"), "Shorts"),
                              (lambda k: k["styles"].pop("lower_third"), "lower third style"),
                              (lambda k: k["styles"]["title"].update(background="gold"), "background"),
                              (lambda k: k["fonts"]["caption"].update(family=" "), "caption font")):
            broken = json.loads(json.dumps(kit))
            change(broken)
            with self.subTest(words=words), self.assertRaisesRegex(BrandKitError, words):
                brand_kit.validate(broken)
        with self.assertRaises(BrandKitError):
            brand_kit.new_kit("  ")

    def test_files_added_to_a_kit_are_content_checked(self):
        kit = self.store.create("Checked files")
        logo = _picture(self.root / "logo.png")
        record = self.store.add_media(kit, "logos", "primary", logo, probe=_Probe(), check=_ok)
        self.assertEqual((record["width"], record["height"], record["media_type"]), (200, 100, "Image"))
        self.assertTrue(record["file"].startswith("media/") and record["file"].endswith("-logo.png"))
        policy = ContentPolicy(self.root / "blocked", classifier=_Score(0.97))
        check = lambda path, media_type, duration: policy.check_file(path, media_type=media_type,
                                                                     duration_ms=duration)
        other = _picture(self.root / "other.png", colour="#2050d0")
        with self.assertRaisesRegex(BrandKitError, "cannot be used"):
            self.store.add_media(kit, "logos", "light", other, probe=_Probe(), check=check)
        self.assertIsNone(kit["logos"]["light"], "A blocked file never enters the kit")
        held_policy = ContentPolicy(self.root / "held", classifier=_Score(0.7))
        with self.assertRaises(HeldMedia) as held:
            self.store.add_media(kit, "logos", "dark", other, probe=_Probe(),
                                 check=lambda p, m, d: held_policy.check_file(p, media_type=m, duration_ms=d))
        self.assertIsNone(kit["logos"]["dark"])
        self.assertEqual(held.exception.record["media_type"], "Image")
        held_policy.confirm(held.exception.path)  # The owner looked and confirmed (logged as disputed).
        self.store.place(kit, held.exception.group, held.exception.key, held.exception.record)
        self.assertIsNotNone(kit["logos"]["dark"])
        with self.assertRaisesRegex(BrandKitError, "Unknown Brand Kit slot"):
            self.store.add_media(kit, "intro", "4:3", logo, probe=_Probe(), check=_ok)

    def test_export_and_import_as_one_zip_with_font_licences(self):
        kit = self.store.create("Travelling kit")
        self.store.add_media(kit, "logos", "primary", _picture(self.root / "logo.png"), probe=_Probe(), check=_ok)
        fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
        font = next((fonts / name for name in ("arial.ttf", "segoeui.ttf", "tahoma.ttf") if (fonts / name).is_file()),
                    None)
        if font is not None:
            added = self.store.add_font(kit, "caption", font, "Windows system font (test)")
            self.assertTrue(added["file"].startswith("fonts/"))
            self.assertTrue(added["family"])
        self.store.save(kit)
        bundle = self.store.export_zip(kit["id"], self.root / "kit")
        self.assertEqual(bundle.suffix, ".zip")
        with zipfile.ZipFile(bundle) as archive:
            names = archive.namelist()
            readme = archive.read("brand-kit/README.txt").decode("utf-8")
        self.assertIn("brand-kit/kit.json", names)
        self.assertIn(f"brand-kit/{kit['logos']['primary']['file']}", names)
        self.assertIn("Fonts and their licences", readme)
        other = BrandKitStore(self.root / "other_pc")
        imported = other.import_zip(bundle)
        self.assertEqual(imported["name"], "Travelling kit")
        self.assertTrue((other.kit_folder(imported["id"]) / imported["logos"]["primary"]["file"]).is_file())
        again = other.import_zip(bundle)
        self.assertNotEqual(again["id"], imported["id"], "Importing twice never overwrites a kit")
        unsafe = self.root / "unsafe.zip"
        with zipfile.ZipFile(unsafe, "w") as archive:
            archive.writestr("brand-kit/kit.json", json.dumps(brand_kit.new_kit("Bad")))
            archive.writestr("brand-kit/../../evil.txt", "x")
        with self.assertRaisesRegex(BrandKitError, "unsafe"):
            other.import_zip(unsafe)
        incomplete = self.root / "incomplete.zip"
        broken = brand_kit.new_kit("Incomplete")
        broken["logos"]["primary"] = dict(kit["logos"]["primary"])
        with zipfile.ZipFile(incomplete, "w") as archive:
            archive.writestr("brand-kit/kit.json", json.dumps(broken))
        with self.assertRaisesRegex(BrandKitError, "missing"):
            other.import_zip(incomplete)
        with self.assertRaisesRegex(BrandKitError, "readable"):
            other.import_zip(_picture(self.root / "not-a-zip.png"))


class BrandKitCommandTests(unittest.TestCase):
    def test_apply_styles_captions_lower_thirds_and_titles_in_one_undo(self):
        from effects import Graphic
        editor, refs = basic()
        captions = editor.add_track("Video")
        editor.rename_track(captions, "Captions")
        caption = editor.add_graphic(Graphic(kind="text", text="Hello", highlight_color="#ffffff"), captions, 0,
                                     2000, name="Hello")
        lower = editor.add_graphic(Graphic(kind="text", text="Name", background="#000000"), "v2", 6000, 2000,
                                   name="Lower third: name")
        before = clone_data(editor.project)
        kit = brand_kit_fixture()
        kit["fonts"]["heading"]["family"] = "Georgia"
        kit["fonts"]["body"]["family"] = "Verdana"
        self.assertEqual(editor.apply_brand_kit(kit), 3)
        project = editor.project
        graphic = lambda clip_id: project.source(project.clip(clip_id).source_id).graphic
        self.assertEqual((graphic(caption).font_family, graphic(caption).color, graphic(caption).highlight_color),
                         ("Arial", "#fafafa", "#ffd400"))
        self.assertEqual((graphic(lower).font_family, graphic(lower).background), ("Verdana", kit["colors"]["primary"]))
        self.assertEqual(graphic(refs["title"]).font_family, "Georgia")
        self.assertEqual(graphic(refs["title"]).background, "", "A kit never adds a box that was not there")
        self.assertEqual(project.brand_kit, {"id": kit["id"], "name": kit["name"], "version": kit["version"]})
        self.assertEqual(editor.history()[0][-1], "Apply brand kit")
        editor.undo()
        self.assertEqual(editor.project, before)

    def test_apply_restyles_starter_titles_inside_their_compositions(self):
        """A starter or motion title keeps its text inside a composition; Apply Brand Kit restyled text graphics
        only, so starters kept their fonts. The role comes from the starter's name: Lower Third, Vertical Caption."""
        from motion_templates import starter_title
        editor, _refs = basic()
        lower = editor.insert_motion_title(starter_title(editor.project, "Lower Third"), 1000)
        caption = editor.insert_motion_title(starter_title(editor.project, "Vertical Caption"), 5000)
        before = clone_data(editor.project)
        kit = brand_kit_fixture()
        kit["fonts"]["heading"]["family"] = "Georgia"
        kit["fonts"]["body"]["family"] = "Verdana"
        self.assertEqual(editor.apply_brand_kit(kit), 3, "The title text graphic and both starters")
        project = editor.project

        def inside(clip_id):
            composition = project.source(project.clip(clip_id).source_id).graphic.composition
            texts = [s["graphic"] for s in composition["sources"]
                     if isinstance(s.get("graphic"), dict) and s["graphic"].get("kind", "text") == "text"]
            cards = [s["graphic"]["color"] for s in composition["sources"] if s.get("name") == "Card"]
            return texts, cards

        texts, cards = inside(lower)
        self.assertTrue(texts)
        self.assertEqual({(g["font_family"], g["color"]) for g in texts}, {("Verdana", kit["colors"]["text"])})
        self.assertEqual(cards, [kit["colors"]["primary"]], "The lower third's card takes the primary colour")
        texts, _cards = inside(caption)
        self.assertEqual({g["font_family"] for g in texts}, {kit["fonts"]["caption"]["family"]})
        editor.undo()
        self.assertEqual(editor.project, before)

    def test_intro_outro_and_watermark_follow_the_sequence_shape(self):
        kit = brand_kit_fixture()
        editor, _refs = basic()
        length = editor.project.duration_ms
        intro = editor.insert_brand_intro(kit)
        self.assertEqual(editor.project.clip(intro).start_ms, 0)
        self.assertEqual(editor.project.duration_ms, length + 3000, "Everything after the intro moves later")
        outro = editor.insert_brand_outro(kit)
        self.assertEqual(editor.project.clip(outro).start_ms, length + 3000)
        import project as project_module
        with mock.patch("project.clone_data", wraps=project_module.clone_data) as copies:
            mark = editor.add_brand_watermark(kit)
        whole = [call for call in copies.call_args_list if isinstance(call.args[0], project_module.Project)]
        self.assertEqual(len(whole), 1, "One copy of the whole project for a watermark (review item P10)")
        clip = editor.project.clip(mark)
        graphic = editor.project.source(clip.source_id).graphic
        self.assertEqual((clip.start_ms, clip.duration_ms), (0, editor.project.duration_ms))
        self.assertEqual(graphic.kind, "image")
        self.assertEqual((graphic.x, graphic.width), (1920 - 0.03 * 1920 - 230.4, 230.4))
        self.assertAlmostEqual(graphic.y + graphic.height, 1080 - 0.03 * 1920, places=1)
        opacity = [e.params["opacity"] for e in clip.effects if e.kind == "transform"]
        self.assertEqual(opacity, [0.85])
        self.assertEqual(editor.history()[0][-3:], ["Insert brand intro", "Insert brand outro", "Add brand watermark"])
        vertical, _refs = basic()
        vertical.set_sequence_settings(width=1080, height=1920, fps=30)
        vertical_intro = vertical.insert_brand_intro(kit)
        self.assertEqual(vertical.project.source(vertical.project.clip(vertical_intro).source_id).name,
                         "intro-vertical.mp4")
        _record, x, y, width, _height, _opacity = brand_kit.watermark_box(kit, 1080, 1920)
        self.assertEqual((x, y, width), (round(1080 - 0.05 * 1080 - 0.22 * 1080, 1), round(0.05 * 1080, 1),
                                         round(0.22 * 1080, 1)))
        kit["watermark"]["on_shorts"] = False
        with self.assertRaisesRegex(ValueError, "Shorts"):
            vertical.add_brand_watermark(kit)
        kit["intro"]["9:16"] = None
        with self.assertRaisesRegex(ValueError, "no intro for 9:16"):
            vertical.insert_brand_intro(kit)

    def test_projects_record_the_kit_and_older_projects_load(self):
        from project import Project
        editor, _refs = basic()
        editor.apply_brand_kit(brand_kit_fixture())
        data = editor.project.to_dict()
        self.assertEqual(data["brand_kit"]["version"], 1)
        self.assertEqual(Project.from_dict(json.loads(json.dumps(data))).brand_kit, data["brand_kit"])
        older = dict(data, version=12)
        older.pop("brand_kit")
        self.assertEqual(Project.from_dict(older).brand_kit, {}, "Schema 12 projects load with no kit")
        broken = Project.from_dict(json.loads(json.dumps(data)))
        broken.brand_kit = {"id": "x", "name": "y", "version": 0}
        with self.assertRaises(ValueError):
            broken.validate()

    def test_the_content_gate_checks_picture_graphics(self):
        from effects import Graphic
        from project import Source
        with tempfile.TemporaryDirectory(prefix="cutroom-brandgate-") as folder:
            picture = _picture(Path(folder) / "logo.png")
            policy = ContentPolicy(Path(folder) / "data", classifier=_Score(0.95))
            policy.check_file(picture, media_type="Image")
            source = Source("g", "", "Logo", "Graphic", 1000, True, False, 1920, 1080,
                            graphic=Graphic(kind="image", text=str(picture)))
            with self.assertRaisesRegex(PolicyError, "cannot be used"):
                policy.gate(source)
            editor, _refs = basic()
            kit = brand_kit_fixture()
            kit["logos"]["primary"]["file"] = str(picture)
            with mock.patch.object(Editor, "content_gate", staticmethod(policy.gate)):
                with self.assertRaises(PolicyError):
                    editor.add_brand_watermark(kit)

    def test_self_test_media_stand_ins_cover_picture_graphics(self):
        import self_test
        editor, _refs = basic()
        editor.add_brand_watermark(brand_kit_fixture())
        with tempfile.TemporaryDirectory(prefix="cutroom-brandmedia-") as folder:
            real = self_test.realize(editor.project, Path(folder))
            pictures = [s.graphic.text for s in real.sources if s.graphic is not None and s.graphic.kind == "image"]
            self.assertEqual(len(pictures), 1)
            self.assertFalse(pictures[0].replace("\\", "/").startswith(FIXTURE_DIR))
            self.assertTrue(Path(pictures[0]).is_file())


class BrandKitWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_window_offers_updates_and_uses_the_kit_everywhere(self):
        import main_window
        with tempfile.TemporaryDirectory(prefix="cutroom-brandwindow-") as folder:
            window = main_window.MainWindow(data_dir=Path(folder) / "appdata", offer_recovery=False)
            try:
                manager = window.workspaces
                self.assertIn("brand_kit", manager.docks)
                manager.switch("Graphics")
                self.app.processEvents()
                self.assertFalse(manager.dock("brand_kit").isHidden())
                panel, controller = window.brand_kit_panel, window.brand_kit
                # Create a kit and give it a logo through the panel's request (file chosen, checked, added).
                kit = controller.store.create("My Channel")
                panel.refresh(kit["id"])
                self.assertEqual(panel.kit_id(), kit["id"])
                logo = _picture(Path(folder) / "logo.png", 300, 150)
                with mock.patch.object(main_window.QFileDialog, "getOpenFileName", return_value=(str(logo), "")), \
                        mock.patch("brand_kit_window.QFileDialog.getOpenFileName", return_value=(str(logo), "")), \
                        mock.patch.object(controller, "_check", _ok):
                    self.assertTrue(controller.add_media("logos", "primary"))
                self.assertTrue(panel.dirty)
                self.assertTrue(panel.save_kit())
                self.assertEqual(controller.store.get(kit["id"])["version"], 2)
                # New Project with Brand Kit: the project records the kit; no undo step is made.
                with mock.patch("brand_kit_window.QInputDialog.getItem", return_value=("My Channel", True)):
                    self.assertTrue(controller.new_project())
                self.assertEqual(window.editor.project.brand_kit["version"], 2)
                self.assertEqual(window.editor.history(), (["Start of history"], 0))
                payload = controller.caption_payload({"graphic": {"kind": "text", "text": "x"}, "effects": []})
                self.assertEqual(payload["graphic"]["font_family"], "Segoe UI")
                from motion_templates import starter_title
                titled = controller.title_payload(starter_title(window.editor.project, "Lower Third"), "Lower Third")
                cards = [s["graphic"]["color"] for s in titled["project"]["sources"] if s.get("name") == "Card"]
                self.assertEqual(cards, [kit["colors"]["primary"]])
                # The export watermark: on the export copy only, and never twice.
                editor, _refs = basic()
                project = editor.project
                project.brand_kit = dict(window.editor.project.brand_kit)
                window.editor.reset(project, saved=True)
                self.assertEqual(controller.export_kit_name(), "My Channel")
                snapshot = window._export_snapshot({"watermark": True, "codec": "h264"})
                pictures = [s for s in snapshot.sources if s.graphic is not None and s.graphic.kind == "image"]
                self.assertEqual(len(pictures), 1)
                self.assertFalse(any(s.graphic is not None and s.graphic.kind == "image"
                                     for s in window.editor.project.sources), "The project itself is unchanged")
                self.assertIs(controller.watermarked(snapshot), snapshot, "Not added twice")
                sound = window._export_snapshot({"watermark": True, "codec": "mp3"})
                self.assertFalse(any(s.graphic is not None and s.graphic.kind == "image" for s in sound.sources))
                # A newer kit version is offered, never applied silently.
                saved = controller.store.get(kit["id"])
                saved["colors"]["text"] = "#ffeeaa"
                controller.store.save(saved)
                before = clone_data(window.editor.project)
                with mock.patch("brand_kit_window.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
                    self.assertFalse(controller.offer_update())
                self.assertEqual(window.editor.project, before, "No: the project keeps its version")
                with mock.patch("brand_kit_window.QMessageBox.question") as asked:
                    self.assertFalse(controller.offer_update())
                    asked.assert_not_called()  # Asked once per project and version in a session.
                controller._declined.clear()
                with mock.patch("brand_kit_window.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
                    self.assertTrue(controller.offer_update())
                self.assertEqual(window.editor.project.brand_kit["version"], 3)
                title = window.editor.project.source(window.editor.project.clip(_refs["title"]).source_id).graphic
                self.assertEqual(title.color, "#ffeeaa")
                window.editor.undo()
                self.assertEqual(window.editor.project, before, "One undo step")
                # The panel's project actions run the commands on the window's editor.
                window.editor.reset(clone_data(before), saved=True)
                clips = len(window.editor.project.clips)
                panel.refresh(kit["id"])
                panel.watermarkRequested.emit(kit["id"])
                self.assertEqual(len(window.editor.project.clips), clips + 1)
                with mock.patch.object(window, "_error") as error:
                    panel.introRequested.emit(kit["id"])
                    error.assert_called_once()  # The kit has no intro: a readable refusal, nothing changes.
                self.assertEqual(len(window.editor.project.clips), clips + 1)
            finally:
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                self.app.processEvents()

    def test_closing_the_window_during_a_file_check_is_harmless(self):
        """The file check runs on a worker while the window's event loop spins, so the owner can close Cutroom
        meanwhile; the steps after the check then met a deleted window and panel (RuntimeError)."""
        from PySide6.QtCore import QCoreApplication, QEvent
        import shiboken6
        from brand_kit_window import BrandKitController
        import main_window
        with tempfile.TemporaryDirectory(prefix="cutroom-brandclose-") as folder:
            window = main_window.MainWindow(data_dir=Path(folder) / "appdata", offer_recovery=False)
            try:
                panel, controller = window.brand_kit_panel, window.brand_kit
                kit = controller.store.create("Closing")
                panel.refresh(kit["id"])
                logo = _picture(Path(folder) / "logo.png", 300, 150)

                def check_then_close(_controller, _message, function):
                    result = function()
                    window.editor.mark_saved()
                    window.close()
                    window.deleteLater()
                    # The deletion runs when the event loop _run spins returns; outside a loop, processEvents()
                    # keeps a deleteLater() window alive by design, so the deferred deletes are sent by name.
                    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                    return result
                with mock.patch("brand_kit_window.QFileDialog.getOpenFileName", return_value=(str(logo), "")), \
                        mock.patch.object(BrandKitController, "_check", lambda _self, *args: _ok(*args)), \
                        mock.patch.object(BrandKitController, "_run", check_then_close):
                    added = controller.add_media("logos", "primary")
                self.assertFalse(shiboken6.isValid(window), "The window was deleted during the check")
                self.assertFalse(added, "Nothing to add the file to, and no error")
            finally:
                if shiboken6.isValid(window):
                    window.editor.mark_saved()
                    window.close()
                    window.deleteLater()
                    self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
