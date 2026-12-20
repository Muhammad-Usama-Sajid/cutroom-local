"""The small UI kit (ui_kit.py, docs/UI_SYSTEM.md): hint, caption, section title, empty state, chip, icon button.

Each piece exists once: its role names its look in the theme's stylesheet, an empty state has one sentence and at
most one button, a chip switches, and an icon button always says in words what it does.
"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

import ui_icons
import ui_kit
import ui_theme
from ui_kit import Chip, EmptyState, IconButton, caption, hint, section_title


def opaque_colours(pixmap) -> set[str]:
    image = pixmap.toImage()
    return {image.pixelColor(x, y).name() for y in range(image.height()) for x in range(image.width())
            if image.pixelColor(x, y).alpha() == 255}


class UiKitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_labels_carry_the_roles_the_stylesheet_styles(self):
        for make, role, wraps in ((hint, "hint", True), (caption, "caption", True), (section_title, "section", False)):
            label = make("Words")
            self.assertEqual((label.text(), label.property("role"), label.wordWrap()), ("Words", role, wraps))
            self.assertIn(f'QLabel[role="{role}"]', ui_theme.STYLESHEET, "The theme styles this role")
        for role in ("chip", "icon"):
            self.assertIn(f'QToolButton[role="{role}"]', ui_theme.STYLESHEET)
            self.assertIn(f'QToolButton[role="{role}"]:checked', ui_theme.STYLESHEET)
        self.assertEqual(ui_kit.SPACE, (4, 8, 12))

    def test_an_empty_state_says_what_to_do_and_offers_at_most_one_button(self):
        quiet = EmptyState("Select a clip on the timeline.")
        self.addCleanup(quiet.deleteLater)
        quiet.show()
        self.assertEqual(quiet.text(), "Select a clip on the timeline.")
        self.assertEqual(quiet.accessibleName(), "Select a clip on the timeline.")
        self.assertFalse(quiet.button.isVisible(), "No action given: no button")
        quiet.setText("This clip has no sound.")
        self.assertEqual((quiet.text(), quiet.label.text()), ("This clip has no sound.",) * 2)

        active = EmptyState("There are no captions yet.", "Make Captions from the Speech")
        self.addCleanup(active.deleteLater)
        active.show()
        presses = []
        active.clicked.connect(lambda: presses.append(1))
        self.assertTrue(active.button.isVisible())
        self.assertEqual(active.button.text(), "Make Captions from the Speech")
        QTest.mouseClick(active.button, Qt.MouseButton.LeftButton)
        self.assertEqual(presses, [1])
        active.set_action("")
        self.assertFalse(active.button.isVisible())

    def test_a_chip_switches_and_keeps_its_name(self):
        chip = Chip("Titles", tip="Show only titles.")
        self.addCleanup(chip.deleteLater)
        self.assertEqual((chip.text(), chip.accessibleName(), chip.toolTip()), ("Titles", "Titles", "Show only titles."))
        self.assertTrue(chip.isCheckable())
        self.assertFalse(chip.isChecked())
        chip.show()
        QTest.mouseClick(chip, Qt.MouseButton.LeftButton)
        self.assertTrue(chip.isChecked())
        self.assertTrue(Chip("Lower thirds", checked=True).isChecked())
        self.assertEqual(chip.property("role"), "chip")

    def test_an_icon_button_has_a_drawing_a_tooltip_and_a_name(self):
        button = IconButton("scissors", "Razor: cut the clip under the pointer (C).", checkable=True)
        self.addCleanup(button.deleteLater)
        self.assertEqual(button.toolTip(), "Razor: cut the clip under the pointer (C).")
        self.assertEqual(button.accessibleName(), "Razor: cut the clip under the pointer")
        self.assertEqual((button.property("role"), button.icon_name), ("icon", "scissors"))
        self.assertFalse(button.icon().isNull())
        self.assertEqual(button.iconSize(), ui_icons.icon_size(16))
        self.assertEqual((button.width(), button.height()), (26, 26), "A square a finger or a pointer can hit")
        self.assertTrue(button.isCheckable())
        normal = opaque_colours(button.icon().pixmap(button.iconSize(), 1.0, QIcon.Mode.Normal, QIcon.State.Off))
        lit = opaque_colours(button.icon().pixmap(button.iconSize(), 1.0, QIcon.Mode.Normal, QIcon.State.On))
        self.assertEqual(normal, {ui_theme.color("text.secondary").name()})
        self.assertEqual(lit, {ui_theme.color("text.on_accent").name()}, "White on the accent while it is on")
        button.set_icon("hand")
        self.assertEqual(button.icon_name, "hand")
        with self.assertRaises(ValueError):
            IconButton("scissors", "   ")
        with self.assertRaises(KeyError):
            IconButton("no-such-drawing", "Does something.")
        large = IconButton("play", "Play (Space).", size=20, token="accent")
        self.addCleanup(large.deleteLater)
        self.assertEqual((large.width(), large.iconSize().width()), (30, 20))
        self.assertEqual(opaque_colours(large.icon().pixmap(large.iconSize(), 1.0, QIcon.Mode.Normal, QIcon.State.Off)),
                         {ui_theme.color("accent").name()})


class CollapsibleGroupTests(unittest.TestCase):
    """A heading that folds its controls away and remembers the state by its key (plan v2 B7)."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_group_folds_opens_and_remembers_by_its_key(self):
        memory = ui_kit.PanelMemory()
        group = ui_kit.CollapsibleGroup("Sound", "Levels and clarity.", key="panel.sound", memory=memory)
        self.addCleanup(group.deleteLater)
        inside = group.add(QLabel("A control"))
        group.show()
        self.assertTrue(group.is_open())
        self.assertEqual((group.title_label.text(), group.caption.text()), ("Sound", "Levels and clarity."))
        self.assertEqual(group.header.toolTip(), "Show or hide Sound.")
        self.assertEqual(group.header.accessibleName(), "Sound")
        self.assertTrue(inside.isVisibleTo(group))
        changes = []
        group.toggled.connect(changes.append)
        QTest.mouseClick(group.header, Qt.MouseButton.LeftButton)
        self.assertFalse(group.is_open())
        self.assertFalse(group.body.isVisibleTo(group))
        self.assertEqual(changes, [False])
        self.assertIs(memory.get("panel.sound"), False)
        QTest.mouseClick(group.title_label, Qt.MouseButton.LeftButton)
        self.assertTrue(group.is_open(), "A click on the title opens it too")
        self.assertEqual(changes, [False, True])
        group.set_open(False)
        again = ui_kit.CollapsibleGroup("Sound", key="panel.sound", memory=memory)
        self.addCleanup(again.deleteLater)
        self.assertFalse(again.is_open(), "Built folded, as remembered")
        self.assertFalse(again.caption.isVisibleTo(again), "No caption given: no empty line")
        fresh = ui_kit.CollapsibleGroup("Other", key="panel.other", memory=memory, open=False)
        self.addCleanup(fresh.deleteLater)
        self.assertFalse(fresh.is_open(), "Nothing remembered: the default")
        self.assertIsNone(memory.get("panel.other"), "A default is not a memory")

    def test_a_memory_reads_its_file_when_attached_and_writes_every_change(self):
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory(prefix="cutroom_kit_memory_") as folder:
            path = Path(folder) / "panels.json"
            path.write_text(json.dumps({"panel.sound": False, "panel.plan": True}), encoding="utf-8")
            memory = ui_kit.PanelMemory()
            memory.set("panel.plan", False)          # Changed in this session before the file was known.
            group = ui_kit.CollapsibleGroup("Sound", key="panel.sound", memory=memory)
            self.addCleanup(group.deleteLater)
            self.assertTrue(group.is_open())
            self.assertTrue(memory.attach(path))
            self.assertFalse(group.is_open(), "The file's state reached the group that was built before")
            self.assertIs(memory.get("panel.plan"), False, "This session's change wins over the file")
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"panel.sound": False, "panel.plan": False})
            memory.set("panel.sound", True)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["panel.sound"], True)
            self.assertTrue(memory.attach(path), "The same path again changes nothing")
            damaged = Path(folder) / "bad.json"
            damaged.write_text("{not json", encoding="utf-8")
            broken = ui_kit.PanelMemory()
            self.assertFalse(broken.attach(damaged), "A damaged file is an empty memory, not an error")
            broken.set("a", 1)
            self.assertEqual(json.loads(damaged.read_text(encoding="utf-8")), {"a": 1})
        self.assertIsInstance(ui_kit.panel_memory(), ui_kit.PanelMemory)
        self.assertIs(ui_kit.panel_memory(), ui_kit.panel_memory(), "One shared memory")

    def test_a_step_strip_shows_each_steps_state(self):
        strip = ui_kit.StepStrip(["Intent", "Platforms", "Approve"])
        self.addCleanup(strip.deleteLater)
        self.assertEqual(strip.states, ["waiting"] * 3)
        strip.set_states(["done", "now", "waiting"])
        self.assertEqual((strip.state(0), strip.state("Platforms"), strip.state(2)), ("done", "now", "waiting"))
        picture, words = strip.items[1]
        self.assertEqual(words.text(), "2 Platforms")
        self.assertTrue(words.font().bold(), "The step to do now stands out")
        self.assertEqual(words.accessibleName(), "Step 2, Platforms: now")
        self.assertEqual(opaque_colours(picture.pixmap()), {ui_theme.color("accent").name()})
        self.assertEqual(opaque_colours(strip.items[0][0].pixmap()), {ui_theme.color("state.ok").name()})
        self.assertFalse(strip.items[2][1].isEnabled(), "A waiting step is faint")
        strip.set_state("Approve", "blocked")
        self.assertEqual(strip.items[2][1].toolTip(), "Approve: needs a fix.")
        self.assertEqual(opaque_colours(strip.items[2][0].pixmap()), {ui_theme.color("state.danger").name()})
        with self.assertRaises(ValueError):
            strip.set_state(0, "maybe")
        for drawing, _token, _said in ui_kit.STEP_STATES.values():
            self.assertIn(drawing, ui_icons.names())


if __name__ == "__main__":
    unittest.main()
