"""Text drawn for a motion overlay before any window exists must leave an application object that windows can use
(17 Nov 2026: overlay_renderer made a QGuiApplication; the next test's window then stopped the whole process with
0xC0000409 - test_history_patch). Runs in its own process: Qt allows one application object per process."""

import os
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class ApplicationKindTests(unittest.TestCase):
    def test_a_window_can_be_made_after_overlay_text_was_drawn_first(self):
        script = textwrap.dedent("""
            import overlay_renderer
            from PySide6.QtWidgets import QApplication, QWidget
            assert QApplication.instance() is None
            overlay_renderer._qt()  # What shape_text calls before it lays text out with Qt.
            app = QApplication.instance()
            assert isinstance(app, QApplication), type(app).__name__
            widget = QWidget()
            widget.close()
            print("ok")
        """)
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        done = subprocess.run([sys.executable, "-B", "-c", script], cwd=ROOT, env=env, capture_output=True,
                              text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-800:])
        self.assertIn("ok", done.stdout)


if __name__ == "__main__":
    unittest.main()
