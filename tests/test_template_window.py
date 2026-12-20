"""The template library in the window (order of work step 11, docs/TEMPLATE_FORMAT_V2.md section 4): the Templates
panel lists the library and inserts an instance at the playhead; Picture and Motion shows the instance's parameters
and a change runs template.values as one undo (the controls follow an undo); a picture chosen there goes through the
content policy; export to a zip, delete (the instance stays editable, the section says the template left) and import
back; Save Selection as Library Template declares the parameters from the layers; the Brand Kit's roles fill a new
instance's colours and fonts."""

from copy import deepcopy
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

import template_format
from composition_data import checked_project
from project import Editor


class _Fixed:
    """A classifier stand-in for the content policy (never real explicit material)."""

    def __init__(self, value: float):
        self.value = value

    def available(self) -> bool:
        return True

    def score(self, picture) -> float:
        return self.value


class TemplateWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-template-window-"))

    def _window(self):
        import main_window
        window = main_window.MainWindow(data_dir=self.folder / f"appdata-{uuid.uuid4().hex[:8]}", offer_recovery=False)
        window._error = mock.Mock()
        window.editor.set_sequence_settings(width=1280, height=720, fps=30)
        window._refresh()
        return window

    def _close(self, window):
        window.editor.mark_saved()
        window.close()
        window.deleteLater()
        self.app.processEvents()

    @staticmethod
    def _text_layers(project, clip_id) -> dict:
        """{layer name: text} of the instance's inner project."""
        source = project.source(project.clip(clip_id).source_id)
        inner = checked_project(source.graphic.composition)
        return {s.name: s.graphic.text for s in inner.sources if s.graphic is not None and s.graphic.kind == "text"}

    def test_insert_edit_undo_export_delete_and_import(self):
        window = self._window()
        try:
            store = Editor.template_store
            self.assertIsNotNone(store, "The window opened the template library")
            example_names = sorted((t["name"] for t in template_format.EXAMPLES), key=str.casefold)
            self.assertEqual([item["name"] for item in store.list()], example_names,
                             "A new library starts with the built-in examples")
            template_id = template_format.EXAMPLES[0]["id"]
            panel = window.templates_panel  # Built now: the examples get their thumbnails.
            labels = [panel.tree.topLevelItem(i).text(0) for i in range(panel.tree.topLevelItemCount())]
            self.assertIn("Library templates", labels)
            self.assertTrue(all(Path(item["preview"]).is_file() for item in store.list()), "Previews rendered")
            window._use_template("template", template_id)
            window._error.assert_not_called()
            project = window.editor.project
            instance = next(clip for clip in project.clips
                            if project.source(clip.source_id).graphic is not None
                            and project.source(clip.source_id).graphic.template)
            record = project.source(instance.source_id).graphic.template
            self.assertEqual(record["id"], template_id)
            text_param = next(p for p in store.get(template_id)["parameters"] if p["kind"] == "text")
            layer = text_param["targets"][0]["layer"]
            self.assertEqual(self._text_layers(project, instance.id)[layer], record["values"][text_param["key"]])
            # The Template section with one control per parameter; a change is one undo and the picture follows.
            window.effects_panel.set_context(project, instance.id, 0)
            self.assertFalse(window.effects_panel.template_box.isHidden())
            widget = window.effects_panel.template_widget
            self.assertIsNotNone(widget)
            steps_before = len(window.editor._undo)
            widget.valuesChanged.emit({**record["values"], text_param["key"]: "Changed words"})
            window._error.assert_not_called()
            project = window.editor.project
            self.assertEqual(self._text_layers(project, instance.id)[layer], "Changed words")
            self.assertEqual(len(window.editor._undo), steps_before + 1, "One undo step")
            window.editor.undo()
            window.effects_panel.set_context(window.editor.project, instance.id, 0)
            self.assertIs(window.effects_panel.template_widget, widget, "The same controls, values followed the undo")
            self.assertEqual(self._text_layers(window.editor.project, instance.id)[layer],
                             record["values"][text_param["key"]])
            # Export, delete (the instance stays, the section says so), import back.
            exported = self.folder / f"{uuid.uuid4().hex[:6]}.zip"
            with mock.patch("main_window.QFileDialog.getSaveFileName", return_value=(str(exported), "")):
                window.export_library_template(template_id)
            self.assertTrue(exported.is_file())
            with mock.patch("main_window.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
                window.delete_library_template(template_id)
            self.assertEqual([item["name"] for item in store.list()], [template_format.EXAMPLES[1]["name"]])
            window.effects_panel.set_context(window.editor.project, instance.id, 0)
            self.assertIsNone(window.effects_panel.template_widget)
            self.assertFalse(window.effects_panel.template_box.isHidden(), "The note that the template left")
            with mock.patch("main_window.QFileDialog.getOpenFileName", return_value=(str(exported), "")):
                window.import_library_template()
            window._error.assert_not_called()
            self.assertEqual([item["name"] for item in store.list()], example_names)
            self.assertNotIn(template_id, [item["id"] for item in store.list()], "Imported as a new entry")
        finally:
            self._close(window)

    def test_a_picture_chosen_for_an_instance_is_content_checked(self):
        window = self._window()
        try:
            store = Editor.template_store
            example = next((t for t in template_format.EXAMPLES
                            if any(p["kind"] == "image" for p in t["parameters"])), None)
            if example is None:
                self.skipTest("No example template with a picture parameter")
            template_id = store.save(deepcopy(example))
            window._use_template("template", template_id)
            project = window.editor.project
            instance = next(clip for clip in project.clips
                            if project.source(clip.source_id).graphic is not None
                            and project.source(clip.source_id).graphic.template)
            picture = self.folder / f"logo-{uuid.uuid4().hex[:6]}.png"
            image = QImage(40, 20, QImage.Format.Format_ARGB32)
            image.fill(QColor("#00aa00"))
            self.assertTrue(image.save(str(picture)))
            key = next(p["key"] for p in example["parameters"] if p["kind"] == "image")
            record = project.source(instance.source_id).graphic.template
            window.effects_panel.set_context(project, instance.id, 0)
            widget = window.effects_panel.template_widget
            window.content_policy.classifier = _Fixed(0.97)  # Blocked: refused, nothing changes.
            revision = window.editor.revision
            widget.valuesChanged.emit({**record["values"], key: str(picture)})
            window._error.assert_called_once()
            self.assertIn("content policy", window._error.call_args.args[1])
            self.assertEqual(window.editor.revision, revision)
            window._error.reset_mock()
            window.content_policy.classifier = _Fixed(0.02)  # Fine: another picture goes in (verdicts are cached per file).
            fine = self.folder / f"logo-{uuid.uuid4().hex[:6]}.png"
            self.assertTrue(image.save(str(fine)))
            widget.valuesChanged.emit({**record["values"], key: str(fine)})
            window._error.assert_not_called()
            new_record = window.editor.project.source(instance.source_id).graphic.template
            self.assertEqual(Path(new_record["values"][key]).name, fine.name)
        finally:
            self._close(window)

    def test_save_selection_as_library_template_declares_the_parameters(self):
        window = self._window()
        try:
            from motion_templates import starter_title
            window._edit(lambda: window.editor.insert_motion_title(starter_title(window.editor.project, "Lower Third"), 0))
            window._error.assert_not_called()
            project = window.editor.project
            clip = next(c for c in project.clips if project.source(c.source_id).media_type == "Graphic")
            window.timeline.set_selected(clip.id)
            self.assertEqual(window.selected_clip_ids(), [clip.id], "The host service extensions read the selection by")
            with mock.patch("main_window.QDialog.exec", return_value=QDialog.DialogCode.Accepted):
                window.save_library_template()
            window._error.assert_not_called()
            examples = {t["id"] for t in template_format.EXAMPLES}
            items = [item for item in Editor.template_store.list() if item["id"] not in examples]
            self.assertEqual(len(items), 1)
            kinds = {p["key"]: p["kind"] for p in items[0]["parameters"]}
            self.assertIn("duration", kinds.values())
            self.assertIn("text", kinds.values(), "The editable text layer became a text parameter")
            self.assertIn("color", kinds.values())
            self.assertIn("Saved as library template", window.statusBar().currentMessage())
            # And it inserts again as an instance.
            window._use_template("template", items[0]["id"])
            window._error.assert_not_called()
            instances = [c for c in window.editor.project.clips
                         if window.editor.project.source(c.source_id).graphic is not None
                         and window.editor.project.source(c.source_id).graphic.template]
            self.assertEqual(len(instances), 1)
        finally:
            self._close(window)

    def test_brand_kit_roles_fill_a_new_instance(self):
        window = self._window()
        try:
            from command_fixtures import brand_kit_fixture
            kit = brand_kit_fixture()  # A resolved kit (absolute paths); the lookup answers its id with it.
            Editor.template_store.kit_lookup = lambda kit_id: kit if kit_id == kit["id"] else None
            window.editor.apply_brand_kit(kit)  # Records the kit on the project.
            example = next((t for t in template_format.EXAMPLES
                            if any(p.get("brand_role") in ("accent", "primary", "text") and p["kind"] == "color"
                                   for p in t["parameters"])), None)
            if example is None:
                self.skipTest("No example with a brand colour role")
            template_id = Editor.template_store.save(deepcopy(example))
            window._use_template("template", template_id)
            window._error.assert_not_called()
            project = window.editor.project
            instance = next(clip for clip in project.clips
                            if project.source(clip.source_id).graphic is not None
                            and project.source(clip.source_id).graphic.template)
            record = project.source(instance.source_id).graphic.template
            parameter = next(p for p in example["parameters"]
                             if p.get("brand_role") in ("accent", "primary", "text") and p["kind"] == "color")
            self.assertEqual(record["values"][parameter["key"]].lower(),
                             str(kit["colors"][parameter["brand_role"]]).lower(),
                             "The instance's colour comes from the project's Brand Kit")
        finally:
            self._close(window)


if __name__ == "__main__":
    unittest.main()
