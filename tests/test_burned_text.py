"""Text burned into the picture (plan v2 B6, section 6.5 row 8): burned_text finds lines of text in a picture
without a model (edges, letter shapes, even strokes) and nothing in shapes, noise or a portrait; the rules_engine
check "burned_text" finds a caption over that text (with its why), says once when it could not look, and its fix
moves the caption to the nearest clear place through the command layer; boxes_under renders the picture under
the graphics and gives the text in canvas pixels."""

from pathlib import Path
import shutil
import tempfile
import unittest

import burned_text
import command_catalog
import command_layer
from effects import Graphic
from project import Editor, Project, Source
import rules_engine
from rules_engine import Rule, STARTER, STARTER_IDS

ROOT = Path(__file__).resolve().parents[1]


def scene(with_text: bool):
    """A 960 x 540 picture: a colour gradient, a disc, a box and an ellipse; with_text adds a dark news band with
    white words and dark words on the gradient."""
    import cv2
    import numpy as np
    height, width = 540, 960
    rows, columns = np.mgrid[0:height, 0:width]
    picture = np.dstack([columns / width * 120 + 40, rows / height * 100 + 60,
                         np.full((height, width), 90.0)]).astype(np.uint8)
    cv2.circle(picture, (200, 200), 80, (30, 160, 220), -1)
    cv2.rectangle(picture, (600, 80), (800, 260), (200, 60, 60), -1)
    cv2.ellipse(picture, (480, 300), (60, 30), 20, 0, 360, (240, 240, 240), -1)
    if with_text:
        cv2.rectangle(picture, (60, 420), (700, 500), (20, 20, 20), -1)
        cv2.putText(picture, "BREAKING NEWS 2026", (80, 478), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (255, 255, 255), 3,
                    cv2.LINE_AA)
        cv2.putText(picture, "Visit our site", (620, 360), cv2.FONT_HERSHEY_DUPLEX, 1.0, (10, 10, 10), 2,
                    cv2.LINE_AA)
    return picture


def inside(inner, outer, slack=6):
    return (inner[0] >= outer[0] - slack and inner[1] >= outer[1] - slack
            and inner[0] + inner[2] <= outer[0] + outer[2] + slack
            and inner[1] + inner[3] <= outer[1] + outer[3] + slack)


@unittest.skipUnless(burned_text.available(), "OpenCV needed")
class DetectorTests(unittest.TestCase):
    def test_finds_every_line_of_text_and_only_text(self):
        boxes = burned_text.text_boxes(scene(True))
        band = (60, 420, 640, 80)
        on_band = [box for box in boxes if inside(box, band)]
        self.assertGreaterEqual(len(on_band), 1, boxes)
        self.assertLessEqual(min(box[0] for box in on_band), 90)       # "BREAKING" from its start ...
        self.assertGreaterEqual(max(box[0] + box[2] for box in on_band), 540)   # ... to the end of "2026".
        self.assertTrue(any(inside(box, (610, 330, 200, 40)) for box in boxes), boxes)   # Dark words, no band.
        for box in boxes:
            self.assertTrue(inside(box, band) or inside(box, (610, 330, 200, 40)), box)
        grey = burned_text._gray(scene(True))
        self.assertEqual(burned_text.text_boxes(grey), boxes)

    def test_shapes_noise_and_a_portrait_hold_no_text(self):
        import cv2
        import numpy as np
        self.assertEqual(burned_text.text_boxes(scene(False)), [])
        generator = np.random.default_rng(3)
        noise = np.clip(scene(False).astype(np.int16) + generator.normal(0, 25, (540, 960, 3)), 0, 255)
        self.assertEqual(burned_text.text_boxes(cv2.GaussianBlur(noise.astype(np.uint8), (5, 5), 0)), [])
        self.assertEqual(burned_text.text_boxes(np.full((360, 640), 128, dtype=np.uint8)), [])
        portrait = ROOT / "test_media" / "photos" / "portrait.jpg"
        if portrait.is_file():
            picture = cv2.imread(str(portrait))
            picture = cv2.resize(picture, (960, round(picture.shape[0] * 960 / picture.shape[1])))
            self.assertEqual(burned_text.text_boxes(picture), [])


def talk_project():
    editor = Editor(Project.new("Talk"))
    editor.set_sequence_settings(width=1920, height=1080, fps=30)
    talk = Source("src-talk", "C:/cutroom-fixture/talk.mp4", "talk.mp4", "Video", 60000, True, True, 1920, 1080, 30.0)
    editor.add_clip(editor.add_source(talk), "v1", start_ms=0, in_ms=0, duration_ms=20000)
    track = editor.add_track("Video")
    editor.rename_track(track, "Captions")
    return editor, track


def caption(editor, track, start, duration, y=900):
    graphic = Graphic(kind="text", text="The words of the talk", x=360, y=y, width=1200, height=120, font_size=56)
    return editor.add_graphic(graphic, track, start, duration, name="Caption")


def burned_rule() -> Rule:
    return Rule.from_dict(next(item for item in STARTER if item["action"].get("check") == "burned_text"))


NEWS_BAND = (300, 880, 1300, 110)   # Text burned into the footage: the broadcast's own lower third.


def fake_finder(calls):
    def find(project, at_ms):
        calls.append(at_ms)
        return [NEWS_BAND] if at_ms < 10000 else []
    return find


class RuleTests(unittest.TestCase):
    def test_the_starter_rule_is_a_self_check_with_its_why(self):
        self.assertIn("starter.vision.burned_text", STARTER_IDS)
        self.assertIn("burned_text", rules_engine.SELF_CHECKS)
        self.assertIn("burned_text", rules_engine.CHECKS)
        self.assertIn("words over words", rules_engine.WHY["burned_text"])
        self.assertEqual(burned_rule().action["max_overlap"], 0.10)

    def test_a_caption_over_burned_text_is_found_once_with_its_why(self):
        editor, track = talk_project()
        covered = caption(editor, track, 1000, 3000)
        caption(editor, track, 12000, 3000)            # No text in the picture there.
        caption(editor, track, 5000, 2000, y=100)      # Above the band.
        calls = []
        found = rules_engine.findings(editor.project, [burned_rule()], {"burned_text": fake_finder(calls)})
        self.assertEqual([item.key for item in found], [f"burned:{covered}"])
        self.assertIn("covers text in the picture", found[0].text)
        self.assertIn(rules_engine.WHY["burned_text"], found[0].text)
        self.assertEqual(found[0].at_ms, 1200)
        self.assertIn(13500, calls)      # Start, middle and end are looked at; the first hit is enough.
        self.assertNotIn(2500, calls)

    def test_without_frames_it_says_so_once_and_finds_nothing(self):
        editor, track = talk_project()
        caption(editor, track, 1000, 3000)
        notes = []
        self.assertEqual(rules_engine.findings(editor.project, [burned_rule()], {"notes": notes}), [])
        self.assertEqual(len(notes), 1)
        self.assertIn("not searched for text", notes[0])

    def test_the_fix_moves_the_caption_off_the_text(self):
        editor, track = talk_project()
        covered = caption(editor, track, 1000, 3000)
        ctx = {"burned_text": fake_finder([])}
        rule = burned_rule()
        found = rules_engine.findings(editor.project, [rule], ctx)
        steps = rules_engine.fixes(editor.project, found, [rule], ctx)
        self.assertEqual(len(steps), 1, steps)
        self.assertEqual(steps[0]["cmd"], "graphic.update")
        self.assertIn("moved off the text in the picture", steps[0]["reason"])
        from command_args import coerce
        command_catalog.install_commands()
        for step in steps:
            spec = command_layer.get(step["cmd"])
            getattr(editor, spec.method)(**coerce(spec, command_layer.validate(spec, step["args"])))
        graphic = editor.project.source(editor.project.clip(covered).source_id).graphic
        self.assertEqual(rules_engine._intersection((graphic.x, graphic.y, graphic.width, graphic.height),
                                                    NEWS_BAND), 0.0)
        self.assertEqual(rules_engine.findings(editor.project, [rule], ctx), [])


@unittest.skipUnless(burned_text.available() and shutil.which("ffmpeg"), "OpenCV and FFmpeg needed")
class UnderTheGraphicsTests(unittest.TestCase):
    def test_boxes_under_renders_the_picture_without_the_captions(self):
        import cv2
        with tempfile.TemporaryDirectory(prefix="cutroom-burned-text-") as folder:
            picture_path = Path(folder) / "news.png"
            cv2.imwrite(str(picture_path), cv2.resize(scene(True), (1920, 1080)))
            editor = Editor(Project.new("News"))
            editor.set_sequence_settings(width=1920, height=1080, fps=30)
            photo = editor.add_source(Source("src-news", str(picture_path), "news.png", "Image", 5000, True, False,
                                             1920, 1080))
            editor.add_clip(photo, "v1", start_ms=0, in_ms=0, duration_ms=5000)
            track = editor.add_track("Video")
            editor.rename_track(track, "Captions")
            caption(editor, track, 0, 5000, y=850)   # A caption right over the band: not in the render.
            boxes = burned_text.boxes_under(editor.project, 1000, folder=folder)
            band = (120, 840, 1280, 160)
            self.assertTrue(any(inside(box, band, slack=12) for box in boxes), boxes)
            self.assertTrue(all(inside(box, band, slack=12) or inside(box, (1220, 660, 400, 80), slack=12)
                                for box in boxes), boxes)
            self.assertEqual(burned_text.boxes_under(editor.project, 1000, folder=folder), boxes)   # Cached.
            self.assertEqual(burned_text.boxes_under(editor.project, 9000, folder=folder), [])      # No picture.
            find = burned_text.finder(folder)
            rule = burned_rule()
            found = rules_engine.findings(editor.project, [rule], {"burned_text": find})
            self.assertEqual(len(found), 1, found)


class CriticWiringTests(unittest.TestCase):
    """Auto Edit's critic gets the burned-text finder only when vision could look at frames."""

    def run_look(self, seen):
        from unittest import mock
        import agent_runtime
        captured = {}
        with mock.patch.object(agent_runtime, "_vision", return_value=(seen, None, "")), \
                mock.patch.object(agent_runtime, "critic", side_effect=lambda o, r, c, ctx: captured.update(ctx) or []):
            agent_runtime.look(None, None, None, {}, None)
        return captured

    def test_the_finder_is_in_the_critics_context_when_vision_looked(self):
        self.assertTrue(callable(self.run_look(object()).get("burned_text")))

    def test_no_finder_without_pictures(self):
        self.assertNotIn("burned_text", self.run_look(None))


if __name__ == "__main__":
    unittest.main()
