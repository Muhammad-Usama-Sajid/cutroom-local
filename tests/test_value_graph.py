"""Value graph: the selected parameter's curve (same maths as rendering) with key dots,
drawn in the Picture and Motion panel; empty without keys (display only)."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from effects import effect_value
from effects_panel import EffectsPanel, ValueGraph
from project import Clip, Editor, Project, Source


class ValueGraphTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def editor(self):
        project = Project.new()
        project.sources = [Source("s", "C:/m/a.mp4", "a", "Video", 5000, True, False, 64, 36, 30)]
        project.clips = [Clip("c", "s", "v1", 0, 0, 2000)]
        editor = Editor(project)
        self.transform = editor.add_effect("c", "transform")
        editor.set_keyframe("c", self.transform, "opacity", 0, 0.0, "ease_in_out")
        editor.set_keyframe("c", self.transform, "opacity", 1000, 1.0)
        editor.set_keyframe("c", self.transform, "opacity", 2000, 0.5)
        return editor

    def test_curve_samples_and_drawing(self):
        editor = self.editor()
        effect = editor.project.clip("c").effects[0]
        graph = ValueGraph()
        graph.resize(300, 90)
        graph.set_curve(effect, "opacity", 2000, 0, samples=20)
        self.assertEqual(len(graph.samples), 21)
        for t, v in graph.samples:
            self.assertAlmostEqual(v, effect_value(effect, "opacity", t), places=9)
        self.assertEqual(graph.points, [(0, 0.0), (1000, 1.0), (2000, 0.5)])
        self.assertAlmostEqual(graph.samples[5][1], effect_value(effect, "opacity", 500))  # Eased midpoint.
        graph.show()
        self.app.processEvents()
        image = graph.grab().toImage()
        point = graph.point_for(1000, 1.0)
        dot = image.pixelColor(round(point.x()), round(point.y()))
        self.assertGreater(dot.red(), 200, "Key dot at the 1.0 peak")
        curve = graph.point_for(1500, effect_value(effect, "opacity", 1500))
        colour = image.pixelColor(round(curve.x()), round(curve.y()))
        self.assertLess(abs(colour.green() - QColor(ValueGraph.CURVE_COLOR).green()), 60, colour.name())
        graph.set_curve(effect, "scale", 2000, 0)
        self.assertEqual(graph.samples, [], "No keys: nothing drawn")
        graph.close()

    def test_speed_graph(self):
        editor = self.editor()
        effect = editor.project.clip("c").effects[0]
        graph = ValueGraph()
        graph.show_speed = True
        graph.set_curve(effect, "opacity", 2000, 0, samples=40)
        speeds = dict(graph.samples)
        self.assertAlmostEqual(speeds[1500], -0.5, places=6, msg="Linear 1.0 -> 0.5 over 1 s = -0.5 per second")
        self.assertGreater(speeds[500], 1.0, "Ease in/out is fastest in the middle (peak 1.5 per second)")
        self.assertLess(abs(speeds[50]), 0.3, "and slow at the start")
        panel = EffectsPanel()
        panel.set_context(editor.project, "c", 500)
        panel._effect_selected(0)
        panel.key_param.setCurrentIndex(panel.key_param.findData("opacity"))
        panel.speed_toggle.setChecked(True)
        self.assertTrue(panel.value_graph.show_speed)
        self.assertEqual(panel.value_graph.points, [])
        panel.close()

    def test_panel_shows_the_selected_parameter(self):
        editor = self.editor()
        panel = EffectsPanel()
        panel.set_context(editor.project, "c", 500)
        panel._effect_selected(0)
        panel.key_param.setCurrentIndex(panel.key_param.findData("opacity"))
        panel._show_keys()
        self.assertEqual(len(panel.value_graph.points), 3)
        panel.close()


if __name__ == "__main__":
    unittest.main()
