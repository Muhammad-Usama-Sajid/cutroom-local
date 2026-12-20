"""Move keyframe: dedicated drag on the keyframe strip and Editor.move_keyframe."""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from effects import Keyframe
from effects_panel import KeyframeStrip
from project import Editor, Source


class KeyframeMoveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-keymove-")
        self.addCleanup(self.temporary.cleanup)
        path = Path(self.temporary.name) / "source.mp4"
        path.write_bytes(b"fixture")
        self.editor = Editor()
        source = self.editor.add_source(Source("s", str(path), path.name, "Video", 30_000, True, True, 320, 180, 30))
        self.clip = self.editor.add_clip(source, "v1", duration_ms=10_000)
        self.effect = self.editor.add_effect(self.clip, "transform")
        self.editor.set_keyframe(self.clip, self.effect, "x", 1000, 0.1, "hold")
        self.editor.set_keyframe(self.clip, self.effect, "x", 4000, 0.9, "cubic", [.4, 0, .2, 1])

    def keys(self):
        effect = next(e for e in self.editor.project.clip(self.clip).effects if e.id == self.effect)
        return [(k.time_ms, k.value, k.interpolation, list(k.curve)) for k in effect.keyframes["x"]]

    def test_move_keeps_value_mode_and_curve_in_one_undo(self):
        before = self.keys()
        depth = len(self.editor._undo)
        self.editor.move_keyframe(self.clip, self.effect, "x", 4000, 2500)
        self.assertEqual(len(self.editor._undo), depth + 1)
        self.assertEqual(self.keys(), [(1000, 0.1, "hold", before[0][3]), (2500, 0.9, "cubic", [.4, 0, .2, 1])])
        self.editor.move_keyframe(self.clip, self.effect, "x", 2500, 500)
        self.assertEqual([k[0] for k in self.keys()], [500, 1000], "Keys stay sorted after crossing")
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.editor.move_keyframe(self.clip, self.effect, "x", 500, 1000)
        with self.assertRaisesRegex(ValueError, "No keyframe"):
            self.editor.move_keyframe(self.clip, self.effect, "x", 777, 900)
        self.editor.undo()
        self.editor.undo()
        self.assertEqual(self.keys(), before)

    def test_strip_drag_emits_frame_snapped_move_and_escape_cancels(self):
        strip = KeyframeStrip()
        strip.resize(412, 70)
        strip.set_keys([Keyframe(1000, 0.1), Keyframe(4000, 0.9)], 10_000, 0, 0, None, fps=30)
        moves = []
        strip.keyMoved.connect(lambda old, new: moves.append((old, new)))
        start = QPoint(round(strip.x_for_time(4000)), 25)
        target = QPoint(round(strip.x_for_time(6000)) + 1, 25)
        QTest.mousePress(strip, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
        QTest.mouseMove(strip, target)
        QTest.mouseRelease(strip, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, target)
        self.assertEqual(len(moves), 1)
        old, new = moves[0]
        self.assertEqual(old, 4000)
        self.assertAlmostEqual(new, 6000, delta=60)
        self.assertEqual(round(round(new * 30 / 1000) * 1000 / 30), new, "Snapped to a whole frame (integer ms)")
        QTest.mousePress(strip, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
        QTest.mouseMove(strip, target)
        QTest.keyClick(strip, Qt.Key.Key_Escape)
        QTest.mouseRelease(strip, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, target)
        self.assertEqual(len(moves), 1, "Escape cancels the drag; nothing moves")


if __name__ == "__main__":
    unittest.main()
