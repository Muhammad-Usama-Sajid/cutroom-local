"""Caption styling: one caption's look is copied to every caption (texts kept), one undo,
reaches the render; refusals."""

import os
from pathlib import Path
import shutil
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import media_engine as engine
from effects import Graphic
from motion_templates import default_caption
from project import Editor, Project


class CaptionRestyleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def editor(self):
        project = Project.new()
        project.width, project.height, project.fps = 160, 90, 30
        editor = Editor(project)
        self.created = editor.insert_caption_template(default_caption(editor.project),
                                                      [(0, 1000, "Hello"), (1000, 2000, "سلام دنیا"), (2000, 3000, "Bye")])
        return editor

    def graphic(self, editor, clip_id):
        return editor.project.source(editor.project.clip(clip_id).source_id).graphic

    def test_restyle_copies_look_keeps_text_and_undoes(self):
        editor = self.editor()
        first = self.created[0]
        styled = self.graphic(editor, first)
        styled.color, styled.background, styled.stroke_color = "#ffd000", "#202080", "#000000"
        styled.font_size, styled.gradient_color = 12.0, "#ff6000"
        editor.update_graphic(first, styled)
        before = editor.project.to_dict()
        depth = len(editor._undo)
        self.assertEqual(editor.restyle_captions(first), 2)
        self.assertEqual(len(editor._undo), depth + 1)
        for clip_id, text in zip(self.created, ("Hello", "سلام دنیا", "Bye")):
            graphic = self.graphic(editor, clip_id)
            self.assertEqual(graphic.text, text)
            self.assertEqual((graphic.color, graphic.background, graphic.font_size, graphic.gradient_color),
                             ("#ffd000", "#202080", 12.0, "#ff6000"))
        if shutil.which("ffmpeg"):
            with tempfile.TemporaryDirectory() as folder:
                frame = QImage(str(engine.render_frame(editor.project, 2500, Path(folder) / "c.png")))
                box = self.graphic(editor, self.created[2])
                pixel = frame.pixelColor(round(box.x + 2), round(box.y + 2))
                self.assertLessEqual(max(abs(pixel.red() - 0x20), abs(pixel.green() - 0x20), abs(pixel.blue() - 0x80)),
                                     6, pixel.name())
        editor.undo()
        self.assertEqual(editor.project.to_dict(), before)

    def test_a_long_caption_restyled_like_a_short_one_keeps_room_for_all_its_lines(self):
        # Proof run 4 (2 Dec 2026): the review restyled every Urdu caption like a one-line one (a 307 px box), and
        # the second line of "آج میں ایک بہت عجیب" (530 px of text) was cut to "عج".
        import caption_styles
        import fonts
        from graphics_renderer import text_document
        self.addCleanup(fonts.restore, fonts.state())
        fonts.register()
        project = Project.new()
        project.width, project.height, project.fps = 1080, 1920, 30
        editor = Editor(project)
        short, long_ = editor.insert_caption_template(default_caption(project), [
            (0, 1000, "صبر"), (1000, 3000, "آج میں ایک بہت عجیب چیز نوٹ کی ہے")])
        model = self.graphic(editor, short)
        model.font_family, model.font_size = fonts.URDU_FONT, 106.0
        model.x, model.width, model.y, model.height = 129.6, 820.8, 1126.7, 307.4
        editor.update_graphic(short, model)
        editor.restyle_captions(short)
        graphic = self.graphic(editor, long_)
        document, _top = text_document(graphic)
        self.assertGreaterEqual(graphic.height + 0.5, document.size().height(), "every line inside the box")
        self.assertLessEqual(graphic.y + graphic.height, caption_styles.BUTTONS_LINE * project.height + 0.5)
        self.assertGreaterEqual(graphic.y, 0)

    def test_refusals(self):
        editor = self.editor()
        title = editor.add_graphic(Graphic(text="Not a caption"), "v1", 5000, 1000, "Title")
        with self.assertRaises(ValueError):
            editor.restyle_captions(title)
        lonely = Project.new()
        lonely_editor = Editor(lonely)
        (only,) = lonely_editor.insert_caption_template(default_caption(lonely), [(0, 1000, "Only one")])
        with self.assertRaises(ValueError):
            lonely_editor.restyle_captions(only)


if __name__ == "__main__":
    unittest.main()
