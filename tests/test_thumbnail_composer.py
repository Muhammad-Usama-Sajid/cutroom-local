"""The thumbnail composer (Phase E rank 21, thumbnail_composer.py): the frames picked (sharp before blurred, a face
looking at the camera before none, a blink and a turned head against it, no faces when asked), the three layouts
rendered (the title's colour in its box, the cut-out subject on its side, the Brand Kit's background and logo),
an Urdu title laid out by graphics_renderer itself (right to left, right-aligned), the readability check (size at
168 x 94, contrast 4.5:1 with and without an outline, the length badge's corner) and the size limit (PNG, else
JPEG under the limit). Fake face detector and person model; no model file, no network."""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import fonts
import subject_isolation
import thumbnail_composer as tc

_APP = []
W, H = 1280, 720
DISC = (420, 430)      # The subject: a red disc (BGR) on a textured grey.
RADIUS = 200
SUBJECT_BGR = (40, 40, 220)


_FONTS = []


def setUpModule():
    from PySide6.QtWidgets import QApplication
    if QApplication.instance() is None:
        _APP.append(QApplication([]))
    _FONTS.append(fonts.state())


def tearDownModule():
    # title_font registers Cutroom's own fonts (Noto Nastaliq Urdu ...; fonts.py): Qt's font list goes back as this
    # module found it (the leak guard counts it).
    fonts.restore(_FONTS.pop())


def frame(path, *, blur=0.0, seed=5, face=None):
    """A 1280 x 720 picture: a red disc on a textured grey; ``blur`` softens it all; ``face`` ("open" / "closed")
    paints a face whose eyes are at the landmarks of ``frontal_row``."""
    import cv2
    import numpy as np
    generator = np.random.default_rng(seed)
    picture = np.clip(120 + generator.normal(0, 30, (H, W, 3)), 0, 255).astype(np.uint8)
    cv2.circle(picture, DISC, RADIUS, SUBJECT_BGR, -1)
    if face is not None:
        x, y, w, h = FACE
        cv2.ellipse(picture, (x + w // 2, y + h // 2), (w // 2, h // 2), 0, 0, 360, (150, 170, 210), -1)
        for ex, ey in ((x + 0.3 * w, y + 0.4 * h), (x + 0.7 * w, y + 0.4 * h)):
            centre = (int(ex), int(ey))
            if face == "open":
                cv2.ellipse(picture, centre, (20, 11), 0, 0, 360, (240, 240, 240), -1)
                cv2.circle(picture, centre, 9, (20, 20, 20), -1)
            else:
                cv2.line(picture, (centre[0] - 14, centre[1]), (centre[0] + 14, centre[1]), (110, 120, 150), 2)
    if blur:
        picture = cv2.GaussianBlur(picture, (0, 0), blur)
    cv2.imwrite(str(path), picture)
    return path


FACE = (760, 180, 240, 300)    # x, y, w, h in the full picture.


def frontal_row(scale=1.0, turn=0.0):
    """A YuNet row for FACE at ``scale`` (the detector's picture size / the full size): eyes level, the nose
    between them (``turn`` moves it a share of the face's width), halfway to the mouth."""
    x, y, w, h = (value * scale for value in FACE)
    return [x, y, w, h, x + 0.3 * w, y + 0.4 * h, x + 0.7 * w, y + 0.4 * h, x + (0.5 + turn) * w, y + 0.6 * h,
            x + 0.35 * w, y + 0.8 * h, x + 0.65 * w, y + 0.8 * h, 0.95]


def detector(found=lambda picture: True, turn=0.0):
    """A stand-in face detector factory: a frontal FACE (in the detector's own picture size) where ``found``."""
    class Detector:
        def __init__(self, _model, size):
            self.scale = size[0] / W

        def detect(self, picture):
            rows = [frontal_row(self.scale, turn)] if found(picture) else []
            return len(rows), rows
    return Detector


class Disc:
    """A stand-in person model: the red disc is the person."""
    def __init__(self, *_args):
        pass

    def mask(self, picture):
        import cv2
        import numpy as np
        mask = np.zeros(picture.shape[:2], np.float32)
        cv2.circle(mask, DISC, RADIUS, 1.0, -1)
        return mask


KIT = {"name": "Kit", "colors": {"primary": "#1f6feb", "accent": "#ffd400", "background": "#203040",
                                 "text": "#ffd400", "caption_highlight": "#ffd400"},
       "fonts": {role: {"family": "Segoe UI", "file": "", "licence": ""} for role in ("heading", "body", "caption")},
       "styles": {"thumbnail": {"font": "heading", "color": "text", "accent": "accent", "background": "background"}},
       "logos": {"primary": None, "light": None, "dark": None, "icon": None}}


@unittest.skipUnless(subject_isolation.available(), "OpenCV needed")
class ThumbnailTestCase(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="cutroom-thumbnails-")
        self.root = Path(self.directory.name)
        self.no_model = self.root / "no-model.tflite"   # Never this PC's person model.

    def tearDown(self):
        self.directory.cleanup()

    @staticmethod
    def read(path, flags=None):
        picture = tc.read_picture(path, flags)
        assert picture is not None, path
        return picture


class TitleTests(unittest.TestCase):
    def test_the_short_title_keeps_five_words_before_a_channel_name(self):
        self.assertEqual(tc.short_title("How I edit a long talk quickly | My Channel"), "How I edit a long")
        self.assertEqual(tc.short_title("Patience in hardship (full Bayan) - Part 2"), "Patience in hardship")
        self.assertEqual(tc.short_title("Patience - Part 2"), "Patience - Part 2", "one word alone is kept whole")
        self.assertEqual(tc.short_title("صبر اور شکر کی اہمیت اور فضیلت"), "صبر اور شکر کی اہمیت")
        self.assertTrue(tc.is_rtl("صبر"))
        self.assertFalse(tc.is_rtl("Patience"))


class FramePickingTests(ThumbnailTestCase):
    def test_a_sharp_frame_comes_before_a_blurred_one(self):
        sharp = frame(self.root / "sharp.png")
        soft = frame(self.root / "soft.png", blur=6)
        picked = tc.pick_frames([(1000, soft), (2000, sharp)], count=2)
        self.assertEqual([row["ms"] for row in picked], [2000, 1000])
        self.assertGreater(picked[0]["sharp"], picked[1]["sharp"])
        self.assertIn("blurred", picked[1]["why"].lower())

    def test_a_face_looking_at_the_camera_comes_first_and_none_is_found_without_a_detector(self):
        plain = frame(self.root / "plain.png", seed=1)
        with_face = frame(self.root / "face.png", seed=1, face="open")
        has_face = detector(lambda picture: int(picture[int(FACE[1] * picture.shape[0] / H) + 5,
                                                       int((FACE[0] + FACE[2] // 2) * picture.shape[1] / W), 2]) > 180)
        picked = tc.pick_frames([(1000, plain), (2000, with_face)], count=2, detector_factory=has_face)
        self.assertEqual(picked[0]["ms"], 2000)
        self.assertTrue(picked[0]["frontal"])
        self.assertFalse(picked[0]["blink"])
        self.assertEqual(picked[1]["faces"], 0)
        bare = tc.rate_frame(with_face)
        self.assertEqual(bare["faces"], 0, "no detector and no model: sharpness and contrast only")
        self.assertEqual(tc.face_rows(tc.read_picture(with_face), face_model=self.no_model), [])
        avoided = tc.pick_frames([(1000, plain), (2000, with_face)], count=2, detector_factory=has_face,
                                 no_faces=True)
        self.assertEqual(avoided[0]["ms"], 1000, "no faces asked: the frame without one first")

    def test_a_blink_and_a_turned_head_count_against_the_frame(self):
        opened = frame(self.root / "open.png", seed=2, face="open")
        closed = frame(self.root / "closed.png", seed=2, face="closed")
        everywhere = detector()
        picked = tc.pick_frames([(1000, closed), (2000, opened)], count=2, detector_factory=everywhere)
        self.assertEqual([row["ms"] for row in picked], [2000, 1000])
        self.assertTrue(picked[1]["blink"], picked[1])
        self.assertIn("closed", picked[1]["why"])
        import cv2
        gray = cv2.cvtColor(tc.read_picture(opened), cv2.COLOR_BGR2GRAY)
        self.assertGreater(min(tc.eye_openness(gray, frontal_row())), tc.BLINK_OPENNESS)
        facing = tc.rate_frame(opened, detector_factory=everywhere)
        turned = tc.rate_frame(opened, detector_factory=detector(turn=0.25))
        self.assertTrue(facing["frontal"])
        self.assertFalse(turned["frontal"])
        self.assertGreater(facing["score"], turned["score"])

    def test_three_candidates_give_three_different_frames(self):
        paths = [(ms, frame(self.root / f"f{ms}.png", seed=ms, blur=ms / 1000)) for ms in (1000, 2000, 3000)]
        made = tc.compose_variants(paths, self.root / "out", "talk", title="Three frames",
                                   limit_bytes=50 * 1024 * 1024, model=self.no_model)
        self.assertEqual(sorted(item["ms"] for item in made), [1000, 2000, 3000])
        self.assertEqual(made[0]["ms"], 1000, "A is the sharpest")


class LayoutTests(ThumbnailTestCase):
    def logo(self):
        import cv2
        import numpy as np
        path = self.root / "logo.png"
        cv2.imwrite(str(path), np.dstack([np.full((80, 160, 3), (0, 200, 0), np.uint8),
                                          np.full((80, 160), 255, np.uint8)]))
        kit = dict(KIT, logos={"primary": {"file": str(path), "media_type": "Image", "width": 160, "height": 80},
                               "light": None, "dark": None, "icon": None})
        return kit

    def test_the_three_layouts_render_with_the_title_the_subject_the_kit_and_the_logo(self):
        import numpy as np
        picture = frame(self.root / "frame.png")
        kit = self.logo()
        made = tc.compose_variants([(5000, picture)], self.root / "out", "talk", title="Patience and gratitude",
                                   kit=kit, limit_bytes=50 * 1024 * 1024, segmenter_factory=Disc)
        self.assertEqual([item["label"] for item in made], ["A", "B", "C"])
        self.assertEqual([item["layout"] for item in made], list(tc.LAYOUTS))
        self.assertEqual([item["background"] for item in made], ["blur", "brand", "shade"])
        text = np.array([0x00, 0xd4, 0xff], np.float32)   # The kit's text colour #ffd400 as BGR.
        for item in made:
            self.assertTrue(Path(item["path"]).is_file())
            self.assertEqual(Path(item["path"]).name, f"talk-thumbnail-{item['label']}.png")
            result = self.read(item["path"])
            self.assertEqual(result.shape[:2], (H, W))
            x, y, w, h = (int(value) for value in item["title_box"])
            box = result[y:y + h, x:x + w].astype(np.float32)
            near = (np.abs(box - text).max(axis=2) < 40).sum()
            # Offscreen box fonts fill ~1 700 px here; real fonts (left loaded by an earlier test in the full suite) have
            # thinner strokes: 1 238 px in suite run 11. Either way the title is drawn in its colour.
            self.assertGreater(near, 800, f"{item['label']}: the title's colour in its box")
            self.assertIsNotNone(item["logo"], "the kit's logo is drawn")
            lx, ly, lw, lh = item["logo"]
            logo_pixel = result[ly + lh // 2, lx + lw // 2].astype(int)
            self.assertLess(abs(logo_pixel[1] - 200) + logo_pixel[0] + logo_pixel[2], 40, logo_pixel)
            self.assertTrue(all(check["ok"] for check in item["checks"]), item["checks"])
        left, right, centre = made
        for item, side in ((left, "left"), (right, "right")):
            self.assertEqual(item["subject_method"], "person")
            sx, sy, sw, sh = item["subject"]
            middle = sx + sw / 2
            self.assertTrue(middle < W / 2 if side == "left" else middle > W / 2, item["subject"])
            pixel = self.read(item["path"])[sy + sh // 2, round(middle)].astype(int)
            self.assertLess(abs(pixel[2] - SUBJECT_BGR[2]) + abs(pixel[0] - SUBJECT_BGR[0]), 50,
                            f"the cut-out subject is on the {side}: {pixel}")
        self.assertIsNone(centre["subject"], "the centred title has no cut-out")
        corner = self.read(right["path"])[H - 20, W // 2].astype(int)   # B: the kit's background colour (#203040).
        self.assertLess(abs(corner[0] - 0x40) + abs(corner[1] - 0x30) + abs(corner[2] - 0x20), 12, corner)

    def test_without_a_clear_subject_the_title_sits_on_a_panel_and_no_faces_drops_the_person(self):
        picture = frame(self.root / "frame.png")
        result = tc.compose(picture, self.root / "nobody.png", layout="subject_left", background="brand",
                            title="A title", limit_bytes=50 * 1024 * 1024, people=False)
        self.assertIsNone(result["subject"])
        self.assertEqual(result["background"], "shade", "no subject: the frame shaded, the title on a panel")

    def test_a_short_gets_a_vertical_cover(self):
        picture = frame(self.root / "frame.png")
        result = tc.compose(picture, self.root / "short.png", shape="vertical", layout="subject_left",
                            title="Patience", limit_bytes=50 * 1024 * 1024, segmenter_factory=Disc)
        self.assertEqual(self.read(result["path"]).shape[:2], (1920, 1080))
        self.assertIsNotNone(result["subject"])
        self.assertNotIn("badge", [check["check"] for check in result["checks"]])


class UrduTests(ThumbnailTestCase):
    def test_an_urdu_title_is_laid_out_by_graphics_renderer_right_to_left(self):
        import numpy as np
        from graphics_renderer import render_graphic
        picture = frame(self.root / "frame.png")
        title = "صبر اور شکر کی اہمیت"
        result = tc.compose(picture, self.root / "urdu.png", layout="subject_left", title=title,
                            limit_bytes=50 * 1024 * 1024, segmenter_factory=Disc)
        graphic = result["graphic"]
        self.assertEqual(graphic.text, title)
        self.assertEqual(graphic.alignment, "right", "Urdu on a side is right-aligned")
        self.assertGreater(graphic.stroke_width, 0, "an outline")
        own = render_graphic(graphic, W, H, self.root / "own.png")
        mine = self.read(result["layer"], -1)
        theirs = self.read(own, -1)
        self.assertTrue(np.array_equal(mine, theirs), "the very layout and shaping graphics_renderer makes")
        ys, xs = np.nonzero(mine[:, :, 3] >= 128)
        right_edge = graphic.x + graphic.width
        self.assertGreater(xs.max(), right_edge - 0.08 * graphic.width, "the text ends at the box's right edge")
        english = tc.compose(picture, self.root / "english.png", layout="subject_left", title="Patience",
                             limit_bytes=50 * 1024 * 1024, segmenter_factory=Disc)
        self.assertEqual(english["graphic"].alignment, "left")
        self.assertEqual(tc.title_font(None, "Patience"), "Segoe UI")


class ReadabilityTests(ThumbnailTestCase):
    def graphic(self, **values):
        from effects import Graphic
        base = {"kind": "text", "text": "Patience", "x": 640, "y": 144, "width": 590, "height": 446,
                "color": "#ffffff", "font_size": 100, "stroke_width": 0.0, "stroke_color": "#000000"}
        base.update(values)
        return Graphic(**base)

    def test_contrast_size_words_and_the_badge_corner(self):
        import numpy as np
        ink = np.zeros((H, W), np.uint8)
        ink[300:380, 700:1000] = 255
        white = np.full((H, W, 3), 250, np.float32)
        dark = np.full((H, W, 3), 30, np.float32)
        found = {item["check"]: item for item in tc.readability(self.graphic(), ink, white, shape="landscape")}
        self.assertFalse(found["contrast"]["ok"], "white on white without an outline")
        self.assertIn("4.5", found["contrast"]["message"])
        outlined = {item["check"]: item for item in tc.readability(self.graphic(stroke_width=7), ink, white,
                                                                   shape="landscape")}
        self.assertTrue(outlined["contrast"]["ok"], "a black outline makes white readable on white")
        self.assertEqual(outlined["contrast"]["ratio"], 21.0)
        on_dark = {item["check"]: item for item in tc.readability(self.graphic(), ink, dark, shape="landscape")}
        self.assertTrue(on_dark["contrast"]["ok"])
        self.assertTrue(on_dark["text_size"]["ok"], on_dark["text_size"]["message"])   # 100 px -> 13 px.
        small = {item["check"]: item for item in tc.readability(self.graphic(font_size=40), ink, dark,
                                                                shape="landscape")}
        self.assertFalse(small["text_size"]["ok"])
        self.assertIn("168 x 94", small["text_size"]["message"])
        wordy = {item["check"]: item for item in tc.readability(
            self.graphic(text="one two three four five six seven"), ink, dark, shape="landscape")}
        self.assertFalse(wordy["words"]["ok"])
        self.assertTrue(on_dark["badge"]["ok"])
        ink[650:700, 1100:1200] = 255
        badge = {item["check"]: item for item in tc.readability(self.graphic(), ink, dark, shape="landscape")}
        self.assertFalse(badge["badge"]["ok"], "the title reaches the length badge's corner")


class SizeLimitTests(ThumbnailTestCase):
    def test_a_picture_over_the_limit_becomes_a_jpeg_under_it(self):
        import numpy as np
        picture = np.random.default_rng(1).integers(0, 256, (H, W, 3), dtype=np.uint8)
        png = tc.save_picture(picture, self.root / "big.png", limit_bytes=50 * 1024 * 1024)
        self.assertEqual(png.suffix, ".png")
        limit = png.stat().st_size // 3
        jpeg = tc.save_picture(picture, self.root / "big.png", limit_bytes=limit)
        self.assertEqual(jpeg.suffix, ".jpg")
        self.assertLessEqual(jpeg.stat().st_size, limit)
        self.assertFalse(png.exists(), "the PNG over the limit is not left beside it")
        with self.assertRaises(tc.ThumbnailError):
            tc.save_picture(picture, self.root / "tiny.png", limit_bytes=1000)


if __name__ == "__main__":
    unittest.main()
