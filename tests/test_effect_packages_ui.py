"""Effect packages in the interface: the Effects browser's Packages section, the named controls in Effect Controls,
and the Link / Expression and Save as Effect Package dialogs (effect_packages.py, effect_package_dialogs.py)."""

import os
from pathlib import Path
import json
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

import command_catalog
import command_fixtures
from effect_package_dialogs import LinkExpressionDialog, SavePackageDialog, link_command, numeric_values
from effect_packages import EXAMPLE_PACKAGE, PackageStore, validate_package
from effects_browser import EffectsBrowser, Favourites, commands_for
from effects_panel import EffectsPanel

command_catalog.install_commands()
KEY = "cutroom.starter/soft-pulse"


class PackagesInterfaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name)
        self.editor, self.refs = command_fixtures.basic()
        self.package = validate_package(EXAMPLE_PACKAGE)

    def tearDown(self):
        self._tmp.cleanup()
        self.app.processEvents()

    def test_browser_lists_packages_and_an_install_item(self):
        browser = EffectsBrowser(Favourites(self.folder / "favourites.json"))
        browser.set_packages([self.package])
        item = browser.item(f"package:{KEY}", "packages")
        self.assertIsNotNone(item)
        self.assertEqual(item.text(0), "Soft Pulse")
        self.assertIn("Strength", item.toolTip(0))
        asked = []
        browser.installRequested.connect(lambda: asked.append(True))
        group = browser.sections["packages"]
        install = next(group.child(index) for index in range(group.childCount())
                       if group.child(index).text(0) == "Install Package...")
        browser._double_clicked(install)
        self.assertEqual(asked, [True])
        browser.set_presets([])
        self.assertIsNotNone(browser.item(f"package:{KEY}", "packages"), "New presets keep the packages")
        label, commands = commands_for(self.editor.project, f"package:{KEY}", [self.refs["v1b"], self.refs["a1clip"]],
                                       packages=[self.package])
        self.assertEqual(label, "Apply Soft Pulse")
        self.assertEqual(commands, [("effect.apply_package", {"clip_id": self.refs["v1b"], "package_effect": KEY})])
        browser.deleteLater()

    def test_effect_controls_show_the_named_controls_and_change_them(self):
        store = PackageStore(self.folder / "installed")
        path = self.folder / "fixture.cutroomfx"
        path.write_text(json.dumps(EXAMPLE_PACKAGE), encoding="utf-8")
        store.install(path)
        self.editor.effect_package_store = store
        clip_id = self.refs["v1b"]
        self.editor.apply_effect_package(clip_id, KEY, {"Strength": 40})
        panel = EffectsPanel()
        panel.editRequested.connect(lambda operation: (operation(self.editor),
                                                       panel.set_context(self.editor.project, clip_id, 0)))
        panel.set_context(self.editor.project, clip_id, 0)
        head = self.editor.project.clip(clip_id).effects[-2]
        section = panel._sections[head.id]
        box = section.package_controls["Strength"]
        self.assertEqual(box.value(), 40)
        box.setValue(80)
        self.assertEqual(self.editor.project.clip(clip_id).effects[-2].params["radius"], 8.0)
        transform = self.editor.project.clip(clip_id).effects[-1]
        self.assertEqual(panel._sections[transform.id].package_controls, {}, "Only the first layer shows them")
        panel.deleteLater()

    def test_link_dialog_answers_with_the_matching_command(self):
        project = self.editor.project
        clip = project.clip(self.refs["v1b"])
        effect = clip.effects[0]
        dialog = LinkExpressionDialog(project, clip, effect, "opacity")
        dialog.expression.setText("clamp(v, 0, 1)")
        self.assertEqual(dialog.command(), ("effect.bake_expression", {
            "clip_id": clip.id, "effect_id": effect.id, "parameter": "opacity", "expression": "clamp(v, 0, 1)"}))
        dialog.mode.setCurrentIndex(dialog.mode.findData("effect"))
        dialog.source_value.setCurrentIndex(dialog.source_value.findData(f"{effect.id}|scale"))
        command_id, args = dialog.command()
        self.assertEqual(command_id, "effect.link_parameter")
        self.assertEqual((args["source_effect_id"], args["source_parameter"]), (effect.id, "scale"))
        self.editor.link_parameter(**args)
        self.assertIn("opacity", self.editor.project.clip(clip.id).effects[0].rig["expressions"])
        self.assertEqual(link_command("c", "e", "x", "audio", "", source_clip_id="a")[1]["source"], "audio")
        dialog.deleteLater()

    def test_save_dialog_turns_ticked_values_into_controls(self):
        clip = self.editor.project.clip(self.refs["v1a"])  # Basic Color, exposure 0.1.
        self.assertIn((0, "exposure", "Basic Color: Exposure"), numeric_values(clip.effects))
        dialog = SavePackageDialog(clip)
        dialog.name.setText("Warm look")
        for row in range(dialog.values.count()):
            item = dialog.values.item(row)
            if item.data(Qt.ItemDataRole.UserRole)[1] == "exposure":
                item.setCheckState(Qt.CheckState.Checked)
        data = dialog.package()
        self.assertEqual(data["id"], "warm-look")
        control = data["effects"][0]["controls"][0]
        self.assertEqual((control["name"], control["default"]), ("Exposure", 0.1))
        dialog.deleteLater()


if __name__ == "__main__":
    unittest.main()
