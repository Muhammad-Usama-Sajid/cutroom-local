"""Wave 3, study row 16 (docs/research/nafay3d-study.md): layout.stacked - a tall Short from ONE wide recording
with a person: the face part of the clip on top, the content part (screen, slides) of the same clip below.

The two parts fill the tall frame with no gap (a paused frame by the real renderer), the top part shows the face
box and its Transform aims at the face, the bottom part shows the content box, the top part follows a face that
moves, "auto" content is the side away from the face, ONE undo takes it all back, a protected part (recitation) is
refused and bad arguments get a plain message."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import command_catalog
import command_layer
from effects import effect_value
import footage_layouts
from footage_layouts import LayoutError
import media_engine as engine
import overlay_renderer
from project import Editor, Project

W, H, FPS = 320, 180, 30                 # The wide recording.
TW, TH = 180, 320                        # The tall frame of the Short.
SCREEN = (40, 70, 200)                   # The "screen": blue (RGB) everywhere but the webcam corner.
FACE = (40, 200, 60)                     # The "webcam" with the face: green, bottom right.
FACE_PX = (240, 100, 48, 60)             # The webcam corner in source pixels.
FACE_BOX = [FACE_PX[0] / W, FACE_PX[1] / H, FACE_PX[2] / W, FACE_PX[3] / H]


def _ffmpeg():
    try:
        return engine.discover_tools()[0]
    except engine.MediaError:
        return None


FFMPEG = _ffmpeg()


class StackedCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-stacked-"))
        cls.video = cls.folder / "talk.mp4"
        cls.probed = None
        if FFMPEG and shutil.which(FFMPEG):
            screen = "0x{:02x}{:02x}{:02x}".format(*SCREEN)
            face = "0x{:02x}{:02x}{:02x}".format(*FACE)
            x, y, w, h = FACE_PX
            subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i",
                            f"color=c={screen}:s={W}x{H}:r={FPS}:d=4,drawbox=x={x}:y={y}:w={w}:h={h}:color={face}:t=fill",
                            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "4", "-c:v", "libx264", "-qp", "0",
                            "-pix_fmt", "yuv444p", "-c:a", "aac", str(cls.video)], check=True, capture_output=True,
                           timeout=60, **engine._process_options())
            cls.probed = engine.probe_media(cls.video)

    @classmethod
    def tearDownClass(cls):
        overlay_renderer.clear_frame_cache()
        shutil.rmtree(cls.folder, ignore_errors=True)

    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="case-", dir=self.folder))
        self.editor = self.make(TW, TH)

    def make(self, width, height):
        from project import Source
        editor = Editor(Project.new("Stacked"))
        editor.set_sequence_settings(width=width, height=height, fps=FPS)
        source = self.probed or Source("src-talk", "C:/cutroom-fixture/talk.mp4", "talk.mp4", "Video", 4000, True,
                                       True, W, H, float(FPS))
        self.talk = editor.add_source(source)
        self.clip = editor.add_clip(self.talk, "v1", start_ms=0, in_ms=0, duration_ms=4000)
        return editor

    def paused(self, at_ms):
        path = engine.render_frame(self.editor.project, at_ms, self.work / f"frame-{os.urandom(4).hex()}.png")
        image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
        width, height = image.width(), image.height()
        data = np.frombuffer(image.constBits(), np.uint8, image.bytesPerLine() * height)
        return data.reshape(height, image.bytesPerLine())[:, :width * 3].reshape(height, width, 3).astype(int)

    @staticmethod
    def near(pixel, colour, tolerance=16):
        return all(abs(int(a) - int(b)) <= tolerance for a, b in zip(pixel, colour))

    def on_frame(self, u, v):
        """A point of the picture (shares) on the fitted tall frame, before any Transform."""
        rate = min(TW / W, TH / H)
        dw, dh = W * rate, H * rate
        return (TW - dw) / 2 + u * dw, (TH - dh) / 2 + v * dh

    @staticmethod
    def moved(point, transform, clock):
        scale = float(effect_value(transform, "scale", clock))
        dx, dy = float(effect_value(transform, "x", clock)), float(effect_value(transform, "y", clock))
        return TW / 2 + scale * (point[0] - TW / 2) + dx, TH / 2 + scale * (point[1] - TH / 2) + dy

    @staticmethod
    def kinds(clip):
        return [effect.kind for effect in clip.effects]


@unittest.skipUnless(FFMPEG and shutil.which(FFMPEG), "FFmpeg needed")
class FrameTests(StackedCase):
    def test_the_two_parts_fill_the_tall_frame_with_no_gap_face_on_top_content_below(self):
        result = self.editor.stacked_layout(self.clip, face=FACE_BOX, face_room=1.5, line=False)
        split_y = result["split_y"]
        self.assertEqual(split_y, round(0.4 * TH))
        frame = self.paused(1500)
        self.assertEqual(frame.shape[:2], (TH, TW))
        dark = frame.max(axis=2) < 30
        self.assertFalse(dark.any(), f"No gap and no empty edge: {int(dark.sum())} dark pixels, first at "
                                     f"{np.argwhere(dark)[:3].tolist()}")
        # The top part shows the face (its middle at 0.45 of the part), the bottom part only the screen.
        self.assertTrue(self.near(frame[round(0.45 * split_y), TW // 2], FACE), frame[round(0.45 * split_y), TW // 2])
        bottom = frame[split_y:]
        greenish = (np.abs(bottom - np.array(FACE)).max(axis=2) <= 40)
        self.assertFalse(greenish.any(), "The face corner is not in the content part")
        for y, x in ((split_y, 2), (split_y, TW - 3), (TH - 2, 2), (TH - 2, TW - 3), ((split_y + TH) // 2, TW // 2)):
            self.assertTrue(self.near(frame[y, x], SCREEN), (y, x, frame[y, x]))

    def test_whole_shows_all_of_a_wide_box_over_its_own_blurred_darker_copy(self):
        result = self.editor.stacked_layout(self.clip, face=FACE_BOX, content=[0.0, 0.0, 0.7, 0.5], fit="whole",
                                            line=False)
        self.assertTrue(result["backing_clip_id"])
        split_y = result["split_y"]
        frame = self.paused(1500)
        dark = frame.max(axis=2) < 30
        self.assertFalse(dark.any(), f"The backing fills the part: {int(dark.sum())} dark pixels")
        middle = (split_y + TH) // 2
        self.assertTrue(self.near(frame[middle, TW // 2], SCREEN), frame[middle, TW // 2])
        self.assertTrue(self.near(frame[middle, 2], SCREEN), "The whole width of the box shows")
        backing = frame[TH - 4, TW // 2]
        self.assertFalse(self.near(backing, SCREEN), backing)
        self.assertLess(backing[2], SCREEN[2] - 40, "Below the box: the darker copy")

    def test_a_thin_line_between_the_parts(self):
        result = self.editor.stacked_layout(self.clip, face=FACE_BOX)
        self.assertTrue(result["line_clip_id"])
        frame = self.paused(1500)
        self.assertGreater(int(frame[result["split_y"], TW // 2].min()), 200, frame[result["split_y"], TW // 2])


class LayoutTests(StackedCase):
    def test_the_face_part_aims_at_the_face_and_the_content_part_at_the_content_box(self):
        face = [0.3, 0.2, 0.1, 0.2]
        content = [0.5, 0.1, 0.4, 0.8]
        result = self.editor.stacked_layout(self.clip, face=face, content=content, face_room=3.0)
        project = self.editor.project
        top = project.clip(result["face_clip_id"])
        self.assertEqual(top.id, self.clip, "On the whole clip the clip itself is the top part")
        self.assertEqual(self.kinds(top)[-2:], ["transform", "crop"])
        transform, crop = top.effects[-2:]
        split_y = result["split_y"]
        self.assertAlmostEqual(crop.params["bottom"], 1 - split_y / TH, places=5)
        centre = self.moved(self.on_frame(face[0] + face[2] / 2, face[1] + face[3] / 2), transform, 0)
        self.assertAlmostEqual(centre[0], TW / 2, delta=0.6)
        self.assertAlmostEqual(centre[1], 0.45 * split_y, delta=0.6)
        rate = min(TW / W, TH / H)
        self.assertAlmostEqual(transform.params["scale"] * face[3] * H * rate * 3.0, split_y, delta=0.5,
                               msg="The top part shows face_room face heights")
        bottom = project.clip(result["content_clip_id"])
        self.assertFalse(bottom.sound, "The sound plays once, from the speaker's clip")
        self.assertEqual(self.kinds(bottom)[-2:], ["transform", "crop"])
        move, cut = bottom.effects[-2:]
        self.assertAlmostEqual(cut.params["top"], split_y / TH, places=5)
        self.assertEqual(cut.params["bottom"], 0.0)
        middle = self.moved(self.on_frame(0.7, 0.5), move, 0)
        self.assertAlmostEqual(middle[0], TW / 2, delta=0.6)
        self.assertAlmostEqual(middle[1], (split_y + TH) / 2, delta=0.6)
        # The content box covers its part, and the part shows nothing outside the box.
        corners = [self.moved(self.on_frame(u, v), move, 0) for u, v in ((0.5, 0.1), (0.9, 0.9))]
        self.assertLessEqual(corners[0][0], 0.5)
        self.assertLessEqual(corners[0][1], split_y + 0.5)
        self.assertGreaterEqual(corners[1][0], TW - 0.5)
        self.assertGreaterEqual(corners[1][1], TH - 0.5)
        self.assertEqual(result["content"], content)

    def test_whole_fits_the_box_and_crops_to_it(self):
        box = [0.1, 0.2, 0.6, 0.5]
        result = self.editor.stacked_layout(self.clip, face=[0.8, 0.1, 0.1, 0.2], content=box, fit="whole")
        project = self.editor.project
        split_y = result["split_y"]
        backing = project.clip(result["backing_clip_id"])
        self.assertEqual(self.kinds(backing)[-4:], ["blur", "color", "transform", "crop"])
        self.assertFalse(backing.sound)
        content = project.clip(result["content_clip_id"])
        move, cut = content.effects[-2:]
        first = self.moved(self.on_frame(box[0], box[1]), move, 0)
        last = self.moved(self.on_frame(box[0] + box[2], box[1] + box[3]), move, 0)
        self.assertAlmostEqual(first[0], 0.0, delta=0.6, msg="As wide as the part")
        self.assertAlmostEqual(last[0], TW, delta=0.6)
        self.assertAlmostEqual((first[1] + last[1]) / 2, (split_y + TH) / 2, delta=0.6)
        self.assertGreater(first[1], split_y)
        self.assertAlmostEqual(cut.params["top"], first[1] / TH, places=4)
        self.assertAlmostEqual(cut.params["bottom"], 1 - last[1] / TH, places=4)
        self.assertEqual(result["fit"], "whole")
        self.assertEqual(project.track(backing.track_id).name, "Stacked backing")
        ids = [track.id for track in project.tracks]
        self.assertLess(ids.index(backing.track_id), ids.index(content.track_id), "The backing is under the box")

    def test_the_face_part_follows_a_face_that_moves(self):
        faces = [[500, 0.2, 0.2, 0.1, 0.2], [2500, 0.6, 0.3, 0.1, 0.2]]
        result = self.editor.stacked_layout(self.clip, faces=faces, content=[0.0, 0.6, 1.0, 0.4])
        self.assertEqual(result["face_keys"], 2)
        transform = self.editor.project.clip(result["face_clip_id"]).effects[-2]
        for name in ("x", "y"):
            keys = transform.keyframes[name]
            self.assertEqual([key.time_ms for key in keys], [500, 2500])
            self.assertNotEqual(keys[0].value, keys[1].value)
        for at, x, y, w, h in faces:
            centre = self.moved(self.on_frame(x + w / 2, y + h / 2), transform, at)
            self.assertAlmostEqual(centre[0], TW / 2, delta=0.6, msg=at)
            self.assertAlmostEqual(centre[1], 0.45 * result["split_y"], delta=0.6, msg=at)
        self.assertEqual(len({key.value for key in transform.keyframes.get("scale", [])}) or 1, 1,
                         "One zoom: the face part never pumps")

    def test_auto_content_is_the_side_away_from_the_face(self):
        self.assertEqual(footage_layouts.content_side([(0.75, 0.55, 0.15, 0.33)]), (0.0, 0.0, 0.75, 1.0))
        self.assertEqual(footage_layouts.content_side([(0.05, 0.1, 0.15, 0.3)]), (0.2, 0.0, 0.8, 1.0))
        self.assertEqual(footage_layouts.content_side([(0.1, 0.0, 0.8, 0.25)]), (0.0, 0.25, 1.0, 0.75))
        self.assertEqual(footage_layouts.content_side([(0.3, 0.2, 0.1, 0.1), (0.5, 0.3, 0.1, 0.1)]),
                         (0.0, 0.4, 1.0, 0.6), "Away from every face sample")
        result = self.editor.stacked_layout(self.clip, face=FACE_BOX)
        x, y, w, h = result["content"]
        self.assertEqual((x, y, h), (0.0, 0.0, 1.0), "Left of the face, all of the height")
        # Away from all the top part shows (the face and the room round it), not only the face box.
        transform = self.editor.project.clip(result["face_clip_id"]).effects[-2]
        seen_left = self.moved(self.on_frame(x + w, 0.5), transform, 0)[0]
        self.assertLessEqual(seen_left, 0.5, "The content's right edge is at or left of the top part's left edge")
        self.assertLess(x + w, FACE_BOX[0])
        with self.assertRaisesRegex(ValueError, "no content beside it"):
            self.editor.stacked_layout(self.clip, face=[0.1, 0.05, 0.8, 0.9])

    def test_one_undo_takes_it_all_back_on_the_whole_clip_and_on_a_part(self):
        speaker = self.editor.project.clip(self.clip)
        transform = self.editor.add_effect(self.clip, "transform")
        self.editor.set_keyframe(self.clip, transform, "scale", 0, 1.2)
        self.assertEqual(self.kinds(speaker), [])
        before = self.editor.project.to_dict()
        tracks = len(self.editor.project.tracks)
        self.editor.stacked_layout(self.clip, face=FACE_BOX)
        whole = self.editor.project.clip(self.clip)
        self.assertEqual(self.kinds(whole), ["transform", "crop"], "Its own Transform is replaced, not stacked")
        self.assertEqual(len(self.editor.project.tracks), tracks + 2)
        self.editor.undo()
        self.assertEqual(self.editor.project.to_dict(), before)
        result = self.editor.stacked_layout(self.clip, 1000, 2000, face=FACE_BOX, line=False)
        project = self.editor.project
        self.assertEqual(self.kinds(project.clip(self.clip)), ["transform"], "On a part the speaker's clip is kept")
        self.assertEqual(project.clip(self.clip).effects[0].keyframes["scale"][0].value, 1.2)
        top = project.clip(result["face_clip_id"])
        self.assertNotEqual(top.id, self.clip)
        self.assertEqual((top.start_ms, top.duration_ms, top.sound), (1000, 2000, False))
        self.assertEqual(self.kinds(top), ["transform", "crop"])
        self.assertEqual(len(project.tracks), tracks + 2)
        self.editor.undo()
        self.assertEqual(self.editor.project.to_dict(), before)

    def test_a_protected_part_is_refused(self):
        self.editor.set_source_protected_ranges(self.talk, [[1500, 2500]])
        before = self.editor.project.to_dict()
        with self.assertRaisesRegex(ValueError, "protected part"):
            self.editor.stacked_layout(self.clip, face=FACE_BOX)
        with self.assertRaisesRegex(ValueError, "protected part"):
            self.editor.stacked_layout(self.clip, 1000, 1000, face=FACE_BOX)
        self.assertEqual(self.editor.project.to_dict(), before)
        self.editor.stacked_layout(self.clip, 2600, 1000, face=FACE_BOX)  # After the protected part: allowed.

    def test_bad_arguments_get_a_plain_message(self):
        before = self.editor.project.to_dict()
        cases = [
            ({}, "Give the face"),
            ({"face": [0.5, 0.5]}, r"face is a box \[x, y, w, h\]"),
            ({"face": [0.9, 0.5, 0.3, 0.2]}, "inside the picture"),
            ({"face": FACE_BOX, "top": 0.8}, "top is a number from 0.25 to 0.6"),
            ({"face": FACE_BOX, "face_room": 10}, "face_room is a number from 1.5 to 6"),
            ({"face": FACE_BOX, "content": "left"}, "content is \"auto\" or a box"),
            ({"face": FACE_BOX, "content": [0, 0, 0, 1]}, "content is a box"),
            ({"face": FACE_BOX, "color": "white"}, "color is #RRGGBB"),
            ({"face": FACE_BOX, "fit": "contain"}, "fit is one of cover, whole"),
            ({"faces": [[9000, 0.1, 0.1, 0.1, 0.1]]}, "None of the face samples falls inside"),
            ({"faces": [["a", 0.1, 0.1, 0.1, 0.1]]}, r"Each face sample is \[at_ms, x, y, w, h\]"),
            ({"face": FACE_BOX, "start_ms": 3000, "duration_ms": 2000}, "inside the clip"),
        ]
        for options, message in cases:
            with self.subTest(options=options):
                with self.assertRaisesRegex(LayoutError, message):
                    self.editor.stacked_layout(self.clip, **options)
        wide = self.make(W, H)
        with self.assertRaisesRegex(LayoutError, "tall frame"):
            wide.stacked_layout(self.clip, face=FACE_BOX)
        self.assertEqual(self.editor.project.to_dict(), before)

    def test_face_samples_from_a_face_track(self):
        clip = self.editor.project.clip(self.clip)
        source = self.editor.project.source(self.talk)
        track = [(40.0 + index, 30.0, 32.0, 36.0) for index in range(60)]   # 2 s of frames from source 1 s.
        samples = footage_layouts.samples_from_track(clip, source, track, in_ms=1000, fps=FPS, every_ms=500)
        self.assertEqual([sample[0] for sample in samples], [1000, 1500, 2000, 2500, 2967])
        self.assertEqual(samples[0][1:], [round(40 / W, 5), round(30 / H, 5), round(32 / W, 5), round(36 / H, 5)])
        result = self.editor.stacked_layout(self.clip, faces=samples)
        self.assertEqual(result["face_keys"], 5)

    def test_registered_as_a_command_with_a_knowledge_card(self):
        import brain_knowledge
        spec = command_layer.get("layout.stacked")
        self.assertTrue(spec.description and spec.use_when)
        params = {param.name: param for param in spec.params}
        self.assertEqual((params["top"].minimum, params["top"].maximum, params["top"].default), (0.25, 0.6, 0.4))
        self.assertEqual(params["content"].default, "auto")
        card = brain_knowledge.cards()["layout.stacked"]
        self.assertIn("protected part", card.notes.get("limits", ""))
        self.assertIn("layout.stacked", footage_layouts.FRAMINGS["stacked_layout"].__doc__)
        record = command_layer.run(self.editor, "layout.stacked", {"clip_id": self.clip, "face": FACE_BOX})
        self.assertTrue(record["content_clip_id"])


if __name__ == "__main__":
    unittest.main()
