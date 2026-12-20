"""Spoken-word highlight for captions (karaoke style): word boxes from the text layout,
word windows (stored or evenly shared), validation, and the shared graph overlaying the
highlight colour only on the current word - paused frames, exports and live playback alike."""

import os
from pathlib import Path
import shutil
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from composition_rendering import highlighted, rasterize
from effects import Graphic, validate_graphic
from graphic_panel import COLOURS
from graphics_renderer import highlight_graphic, word_boxes, word_windows
import media_engine as engine
from project import Editor, Project


def box_colours(path, box):
    """(red pixels, white pixels) inside a (left, top, right, bottom) box of a rendered PNG."""
    image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
    red = white = 0
    for y in range(max(0, int(box[1])), min(image.height(), int(box[3]) + 1)):
        for x in range(max(0, int(box[0])), min(image.width(), int(box[2]) + 1)):
            value = image.pixel(x, y)
            r, g, b = (value >> 16) & 255, (value >> 8) & 255, value & 255
            if r > 150 and g < 90 and b < 90:
                red += 1
            elif r > 150 and g > 150 and b > 150:
                white += 1
    return red, white


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class WordHighlightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-highlight-")
        cls.root = Path(cls.directory.name)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    @staticmethod
    def graphic(**overrides):
        values = dict(text="AA BB CC", x=0, y=60, width=320, height=60, font_size=40, alignment="center",
                      color="#ffffff", highlight_color="#ff0000", bold=True)
        values.update(overrides)
        return Graphic(**values)

    def project(self, graphic, duration_ms=1200):
        project = Project.new()
        project.width, project.height, project.fps = 320, 180, 10
        editor = Editor(project)
        clip_id = editor.add_graphic(graphic, "v1", 0, duration_ms)
        return editor, clip_id

    def test_boxes_windows_and_validation(self):
        graphic = self.graphic()
        boxes = word_boxes(graphic)
        self.assertEqual(len(boxes), 3)
        self.assertTrue(all(boxes[i][2] <= boxes[i + 1][0] for i in range(2)), boxes)
        self.assertTrue(all(box[2] - box[0] > 10 and box[3] - box[1] > 10 for box in boxes), boxes)
        windows = word_windows(graphic, 1200)
        self.assertEqual((windows[0][0], windows[-1][1]), (0, 1200))
        self.assertEqual([end - start for start, end in windows], [400, 400, 400])
        self.assertEqual(word_windows(self.graphic(text="Hi there"), 900), [(0, 300), (300, 900)])
        graphic.word_times = [[0, 300], [300, 600], [600, 1200]]
        self.assertEqual(word_windows(graphic, 5000), [(0, 300), (300, 600), (600, 1200)])
        validate_graphic(graphic)
        copy = highlight_graphic(graphic)
        self.assertEqual((copy.color, copy.highlight_color, copy.background), ("#ff0000", "", ""))
        self.assertTrue(highlighted(graphic))
        self.assertFalse(highlighted(self.graphic(highlight_color="")))
        self.assertIn("highlight_color", COLOURS)
        for broken in (dict(highlight_color="red"), dict(word_times=[[0, 100]]),
                       dict(word_times=[[0, 100], [100, 200], [50, 300]]), dict(word_times=[[0, 100], [100, 90], [200, 300]])):
            with self.assertRaises(ValueError):
                validate_graphic(self.graphic(**broken))
        validate_graphic(self.graphic(word_times=[[0, 500], [400, 600], [600, 900]]))  # Overlaps are allowed.

    def test_only_the_current_word_is_highlighted(self):
        editor, clip_id = self.project(self.graphic())
        boxes = word_boxes(self.graphic())
        early = engine.render_frame(editor.project, 200, self.root / "early.png", overwrite=True)
        late = engine.render_frame(editor.project, 600, self.root / "late.png", overwrite=True)
        self.assertGreater(box_colours(early, boxes[0])[0], 20, "First word highlighted at 0.2 s")
        self.assertEqual(box_colours(early, boxes[1])[0], 0)
        self.assertGreater(box_colours(early, boxes[1])[1], 20, "Second word still plain")
        self.assertGreater(box_colours(late, boxes[1])[0], 20, "Second word highlighted at 0.6 s")
        self.assertEqual(box_colours(late, boxes[0])[0], 0)
        self.assertGreater(box_colours(late, boxes[0])[1], 20)
        # The graph: one timed overlay per word, identical in the live context; rasterize names the highlight.
        paths = rasterize(editor.project, self.root, [], None)
        source_id = editor.project.clips[0].source_id
        self.assertIn(f"{source_id}:highlight", paths)
        graph = engine._build_graph(editor.project, 320, 180, source_paths=paths)[1]
        self.assertEqual(graph.count("enable='between(t+"), 3, "One timed overlay per word")
        self.assertIn("enable='between(t+0,0,0.4)'", graph)
        with engine.fast_effects():
            self.assertEqual(engine._build_graph(editor.project, 320, 180, source_paths=paths)[1], graph)
        plain = self.project(self.graphic(highlight_color=""))[0].project
        plain_paths = rasterize(plain, self.root, [], None)
        self.assertNotIn(":highlight", "".join(plain_paths))
        self.assertEqual(engine._build_graph(plain, 320, 180, source_paths=plain_paths)[1].count("enable='between(t+"), 0)

    def test_stored_times_and_a_trimmed_clip_follow_the_graphic_clock(self):
        graphic = self.graphic(word_times=[[0, 300], [300, 600], [600, 1200]])
        editor, _clip_id = self.project(graphic)
        boxes = word_boxes(graphic)
        frame = engine.render_frame(editor.project, 500, self.root / "stored.png", overwrite=True)
        self.assertGreater(box_colours(frame, boxes[1])[0], 20)
        self.assertEqual(box_colours(frame, boxes[2])[0], 0)
        # A split caption: the right part (In = 600 ms) shows the third word at its own start.
        clip = editor.project.clips[0]
        clip.in_ms, clip.duration_ms = 600, 600
        editor.project.validate()
        trimmed = engine.render_frame(editor.project, 100, self.root / "trimmed.png", overwrite=True)
        self.assertGreater(box_colours(trimmed, boxes[2])[0], 20, "In point shifts the word clock")
        self.assertEqual(box_colours(trimmed, boxes[1])[0], 0)
        # A continuous render agrees with the paused frames.
        movie = self.root / "captions.nut"
        clip.in_ms, clip.duration_ms = 0, 1200
        engine.render_project(editor.project, movie, intermediate=True)
        import subprocess
        png = self.root / "movie5.png"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-i", str(movie), "-vf", "select=eq(n\\,5)",
                        "-frames:v", "1", str(png)], check=True, capture_output=True, timeout=60, **engine._process_options())
        self.assertGreater(box_colours(png, boxes[1])[0], 20)
        self.assertEqual(box_colours(png, boxes[0])[0], 0)


    def red_rows(self, path, box, margin=14):
        """(red pixel count, topmost red row, red width) in a box widened by ``margin`` pixels."""
        image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
        count, top, left, right = 0, None, None, None
        for y in range(max(0, int(box[1]) - margin), min(image.height(), int(box[3]) + margin + 1)):
            for x in range(max(0, int(box[0]) - margin), min(image.width(), int(box[2]) + margin + 1)):
                value = image.pixel(x, y)
                if (value >> 16) & 255 > 150 and (value >> 8) & 255 < 90 and value & 255 < 90:
                    count += 1
                    top = y if top is None else min(top, y)
                    left = x if left is None else min(left, x)
                    right = x if right is None else max(right, x)
        return count, top, (right - left + 1) if count else 0

    def test_spoken_word_animations_pop_bounce_and_grow(self):
        """Pop: the current word is biggest right after its start and back to its size later;
        bounce: it sits higher at the start; grow: it stays larger. All natively, so the live
        graph is the same graph; a continuous render agrees with the paused frames."""
        import subprocess
        from effects import HIGHLIGHT_ANIMATIONS
        self.assertEqual(HIGHLIGHT_ANIMATIONS, ("", "pop", "bounce", "grow"))
        with self.assertRaises(ValueError):
            validate_graphic(self.graphic(highlight_animation="spin"))
        boxes = word_boxes(self.graphic())
        plain_editor, _ = self.project(self.graphic())
        plain_count, plain_top, plain_width = self.red_rows(
            engine.render_frame(plain_editor.project, 500, self.root / "plain.png", overwrite=True), boxes[1])
        # Pop: word 2 starts at 400 ms; at 500 ms (progress 0.42 -> zoom 1.29) it is wider, at 700 ms back to normal.
        pop_editor, _ = self.project(self.graphic(highlight_animation="pop"))
        popped, _top, popped_width = self.red_rows(
            engine.render_frame(pop_editor.project, 500, self.root / "pop-early.png", overwrite=True), boxes[1])
        settled, _top, settled_width = self.red_rows(
            engine.render_frame(pop_editor.project, 700, self.root / "pop-late.png", overwrite=True), boxes[1])
        self.assertGreater(popped_width, plain_width * 1.2, (popped_width, plain_width))
        self.assertGreater(popped, plain_count * 1.1, (popped, plain_count))
        self.assertLessEqual(abs(settled_width - plain_width), 2, (settled_width, plain_width))
        self.assertLessEqual(abs(settled - plain_count), max(4, plain_count * 0.05), (settled, plain_count))
        # Word 0's own box (no margin: the popped neighbour legitimately grows 30 % toward it, and
        # with the suite's font metrics that growth reached into a 14 px margin).
        self.assertEqual(self.red_rows(self.root / "pop-early.png", boxes[0], margin=0)[0], 0, "Only the current word pops")
        graph = engine._build_graph(pop_editor.project, 320, 180, source_paths=rasterize(pop_editor.project, self.root, [], None))[1]
        self.assertEqual(graph.count("zoompan=z='1+0.3*sin(PI*min(1,max(0,((in/(10)+0)-"), 3, "One pop per word on the clip clock")
        with engine.fast_effects():
            self.assertEqual(engine._build_graph(pop_editor.project, 320, 180,
                                                 source_paths=rasterize(pop_editor.project, self.root, [], None))[1], graph)
        # Bounce: at 550 ms (progress 0.5 -> highest) the word's top row is above the plain one; at 800 ms back.
        bounce_editor, _ = self.project(self.graphic(highlight_animation="bounce"))
        high_top = self.red_rows(engine.render_frame(bounce_editor.project, 550, self.root / "bounce-high.png", overwrite=True), boxes[1])[1]
        back_top = self.red_rows(engine.render_frame(bounce_editor.project, 800, self.root / "bounce-back.png", overwrite=True), boxes[1])[1]
        self.assertLess(high_top, plain_top - 4, (high_top, plain_top))
        self.assertEqual(back_top, plain_top)
        # Grow: wider throughout the word's window.
        grow_editor, _ = self.project(self.graphic(highlight_animation="grow"))
        for at in (450, 750):
            grown_width = self.red_rows(engine.render_frame(grow_editor.project, at, self.root / f"grow-{at}.png", overwrite=True), boxes[1])[2]
            self.assertGreater(grown_width, plain_width * 1.1, (at, grown_width, plain_width))
        # A continuous pop render: at frame 5 (500 ms) the word is wider than in a plain continuous
        # render through the same 4:2:0 intermediate (chroma subsampling softens small red text, so
        # the comparison stays within one path and uses a reddish test).
        def movie_width(editor, name):
            movie = self.root / f"{name}.nut"
            engine.render_project(editor.project, movie, intermediate=True)
            png = self.root / f"{name}-movie5.png"
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-i", str(movie), "-vf", "select=eq(n\\,5)",
                            "-frames:v", "1", str(png)], check=True, capture_output=True, timeout=60, **engine._process_options())
            image = QImage(str(png)).convertToFormat(QImage.Format.Format_RGB888)
            box = boxes[1]
            columns = [x for x in range(max(0, int(box[0]) - 14), min(image.width(), int(box[2]) + 15))
                       if any(((v := image.pixel(x, y)) >> 16 & 255) > 120 and (v >> 16 & 255) - (v >> 8 & 255) > 60
                              and (v >> 16 & 255) - (v & 255) > 60
                              for y in range(max(0, int(box[1]) - 14), min(image.height(), int(box[3]) + 15)))]
            return (max(columns) - min(columns) + 1) if columns else 0
        plain_movie_width = movie_width(plain_editor, "plain")
        pop_movie_width = movie_width(pop_editor, "pop")
        self.assertGreater(plain_movie_width, 10)
        self.assertGreater(pop_movie_width, plain_movie_width * 1.15, (pop_movie_width, plain_movie_width))


if __name__ == "__main__":
    unittest.main()
