"""Fill In Template: exposed text/colour/logo/duration fields of motion titles; intro/outro
keys keep their timing; library payload unchanged; renders; window flow and cancel."""

from copy import deepcopy
import os
from pathlib import Path
import shutil
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QDialog

import media_engine as engine
from composition_data import checked_project
from motion_templates import starter_title
from project import Clip, Project
import template_fields
from template_fields import apply_fields, exposed_fields


def child(payload):
    return checked_project(payload["project"])


class TemplateFieldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-template-fields-")
        cls.root = Path(cls.directory.name)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def lower_third(self, width=320, height=180):
        project = Project.new()
        project.width, project.height, project.fps = width, height, 30
        return project, starter_title(project, "Lower Third")

    def test_fields_text_colours_and_duration_with_outro_keys(self):
        _project, payload = self.lower_third()
        library_copy = deepcopy(payload)
        fields = exposed_fields(payload)
        self.assertEqual([f["kind"] for f in fields], ["color", "text", "color", "duration", "duration"])
        self.assertEqual((fields[-1]["key"], fields[-1]["value"]), ("animation", 250), "In/out animation length exposed")
        self.assertEqual([f["label"] for f in fields][:2], ["Colour - Card", "Text - Editable text"])
        keys = {f["kind"] + str(i): f["key"] for i, f in enumerate(fields)}
        filled = apply_fields(payload, {keys["text1"]: "علی خان\nCEO", keys["color2"]: "#ffcc00",
                                        keys["color0"]: "#aa0000", "duration": 5000})
        self.assertEqual(payload, library_copy, "The library template is never changed")
        result = child(filled)
        texts = [s.graphic for s in result.sources if s.graphic and s.graphic.kind == "text"]
        self.assertEqual((texts[0].text, texts[0].color), ("علی خان\nCEO", "#ffcc00"))
        card = next(s.graphic for s in result.sources if s.graphic and s.graphic.kind == "rectangle")
        self.assertEqual(card.color, "#aa0000")
        self.assertEqual(result.duration_ms, 5000)
        self.assertEqual({c.duration_ms for c in result.clips}, {5000})
        group = next(c for c in result.clips if c.is_group)
        self.assertEqual([k.time_ms for k in group.effects[0].keyframes["opacity"]], [0, 250, 4750, 5000],
                         "Fade-in stays 250 ms, fade-out moves with the end")
        shorter = child(apply_fields(payload, {"duration": 1000}))
        self.assertEqual([k.time_ms for k in next(c for c in shorter.clips if c.is_group).effects[0]
                          .keyframes["opacity"]], [0, 250, 750, 1000])
        slow = child(apply_fields(payload, {"animation": 600}))
        self.assertEqual([k.time_ms for k in next(c for c in slow.clips if c.is_group).effects[0].keyframes["opacity"]],
                         [0, 600, 2400, 3000], "Intro scaled from the start, outro from the end")
        both = child(apply_fields(payload, {"duration": 5000, "animation": 500}))
        self.assertEqual([k.time_ms for k in next(c for c in both.clips if c.is_group).effects[0].keyframes["opacity"]],
                         [0, 500, 4500, 5000])
        for bad in ({"animation": 2000}, {"animation": 0}, {"duration": 400}, {"duration": 50}, {"duration": 2.5}, {keys["color0"]: "red"},
                    {keys["text1"]: "   "}, {"nope": 1}):
            with self.subTest(bad):
                with self.assertRaises(ValueError):
                    apply_fields(payload, bad)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
    def test_logo_is_replaced_in_place_and_filled_title_renders(self):
        for name, color, size in (("logo-a.png", "#00ff00", (40, 20)), ("logo-b.png", "#0000ff", (60, 60))):
            image = QImage(*size, QImage.Format.Format_ARGB32)
            image.fill(QColor(color))
            image.save(str(self.root / name))
        template = Project.new()
        template.width, template.height, template.fps = 320, 180, 30
        template.sources = [engine.probe_media(self.root / "logo-a.png", "Image")]
        template.clips = [Clip("logo", template.sources[0].id, "v1", 0, 0, 2000)]
        payload = {"project": template.to_dict()}
        (field,) = [f for f in exposed_fields(payload) if f["kind"] == "logo"]
        filled = apply_fields(payload, {field["key"]: str(self.root / "logo-b.png")},
                              probe_image=lambda path: engine.probe_media(path, "Image"))
        source = child(filled).sources[0]
        self.assertEqual((Path(source.path).name, source.width, source.height), ("logo-b.png", 60, 60))
        self.assertEqual(child(filled).clips[0].id, "logo", "Same layer: position, timing and effects kept")
        with self.assertRaises(ValueError):
            apply_fields(payload, {field["key"]: "x.wav"},
                         probe_image=lambda path: type("S", (), {"media_type": "Audio"})())

        project, title = self.lower_third()
        fields = exposed_fields(title)
        card_key = fields[0]["key"]
        from project import Editor
        editor = Editor(project)
        editor.insert_motion_title(apply_fields(title, {card_key: "#ff0000"}), 0)
        frame = QImage(str(engine.render_frame(editor.project, 1000, self.root / "filled.png")))
        pixel = frame.pixelColor(round(320 * .06), round(180 * .9))
        self.assertGreater(pixel.red(), 200, "Filled card colour reaches the render")
        self.assertLess(max(pixel.green(), pixel.blue()), 40)

    def test_window_insert_asks_fields_and_cancel_inserts_nothing(self):
        import main_window
        window = main_window.MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        # The class's own exec, if any: TemplateFieldsDialog.exec reads QDialog's, and assigning that back would leave
        # a copy of Qt's exec on the class that hides the Self-Test's QDialog.exec patch (tests/_leak_guard.py).
        original = vars(template_fields.TemplateFieldsDialog).get("exec")
        try:
            _project, payload = self.lower_third()
            before = len(window.editor.project.clips)
            template_fields.TemplateFieldsDialog.exec = lambda dialog: QDialog.DialogCode.Rejected
            window._insert_title_data(payload)
            self.assertEqual(len(window.editor.project.clips), before, "Cancel inserts nothing")

            def accept(dialog):
                text_key = next(f["key"] for f in dialog.fields if f["kind"] == "text")
                dialog.editors[text_key].setPlainText("Breaking news")
                dialog.editors["duration"].setValue(4.0)
                return QDialog.DialogCode.Accepted
            template_fields.TemplateFieldsDialog.exec = accept
            window._insert_title_data(payload)
            inserted = [s for s in window.editor.project.sources if s.is_composition]
            self.assertEqual(len(inserted), 1)
            nested = checked_project(inserted[0].graphic.composition)
            self.assertEqual([s.graphic.text for s in nested.sources if s.graphic.kind == "text"], ["Breaking news"])
            self.assertEqual(nested.duration_ms, 4000)
            window.editor.undo()
            self.assertFalse(any(s.is_composition for s in window.editor.project.sources), "One undo step")
        finally:
            if original is not None:
                template_fields.TemplateFieldsDialog.exec = original
            elif "exec" in vars(template_fields.TemplateFieldsDialog):
                del template_fields.TemplateFieldsDialog.exec
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()
        self.assertNotIn("exec", vars(template_fields.TemplateFieldsDialog), "no exec left behind on the class")


if __name__ == "__main__":
    unittest.main()
