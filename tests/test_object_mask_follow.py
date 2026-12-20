"""Object Mask follows the clicked object through a whole clip and never silently loses it (object_mask.py, version 2,
after the owner's "the object tracking is completely useless" on 18 November 2026: on his talking-head clip the face
mask grew over the wall, then was empty for 35 s).

Generated clips (FFmpeg, lossless):
- "changing": an orange, textured ellipse that moves across the picture, turns by 90 degrees and gets brighter and
  more yellow - the mask follows it on every frame (the old way called it lost and left the rest of the clip empty);
- "hidden": a green disc that vanishes for ten frames and comes back somewhere else - the mask is never empty while it
  is hidden (the last good mask stays), the place is named in object.json, and the disc is found again;
- "speaker": a person-like shape (white turban on a light wall, a face, a dark beard and jacket, a hand that comes
  up beside the face) swaying for 6 s - a click on the face keeps the face (not the turban, the wall or the hand),
  and for "keep the subject" with a person model the whole person is masked."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import media_engine as engine
import object_mask
import subject_isolation

try:
    import cv2
    import numpy as np
except ImportError:  # pragma: no cover - the installer ships both
    cv2 = np = None

FPS = 15


def write_clip(path: Path, frames, width: int, height: int) -> None:
    process = subprocess.Popen(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
                                "-s", f"{width}x{height}", "-r", str(FPS), "-i", "pipe:0", "-c:v", "libx264", "-qp",
                                "0", "-pix_fmt", "yuv444p", "-g", "5", str(path)],
                               stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               **engine._process_options())
    for frame in frames:
        process.stdin.write(frame.tobytes())
    process.stdin.close()
    process.wait(timeout=120)


def blocks(width: int, height: int, base, seed: int):
    """A textured background of colour blocks around ``base`` (BGR)."""
    rng = np.random.default_rng(seed)
    noise = cv2.resize(rng.integers(0, 60, size=(height // 6, width // 6), dtype=np.uint8), (width, height),
                       interpolation=cv2.INTER_NEAREST).astype(np.int16)
    picture = np.zeros((height, width, 3), np.int16)
    for channel in range(3):
        picture[:, :, channel] = base[channel] + noise // (channel + 1)
    return np.clip(picture, 0, 255).astype(np.uint8)


def iou(a, b) -> float:
    union = np.logical_or(a, b).sum()
    return float(np.logical_and(a, b).sum() / union) if union else 1.0


# ----------------------------------------------------------------------------- the clips
CW, CH, CN = 320, 180, 60


def changing_truth(index: int):
    """The ellipse of frame ``index``: its centre, angle and the mask."""
    centre = (round(60 + 3.2 * index), round(60 + 1.0 * index))
    angle = 90.0 * index / (CN - 1)
    mask = np.zeros((CH, CW), np.uint8)
    cv2.ellipse(mask, centre, (34, 18), angle, 0, 360, 1, -1)
    return centre, angle, mask.astype(bool)


def changing_frames():
    background = blocks(CW, CH, (95, 105, 70), 3)
    rng = np.random.default_rng(5)
    texture = rng.integers(-15, 15, size=(90, 90), dtype=np.int16)
    for index in range(CN):
        centre, angle, mask = changing_truth(index)
        moved = cv2.warpAffine(texture.astype(np.float32), cv2.getRotationMatrix2D((45, 45), -angle, 1.0),
                               (90, 90), borderMode=cv2.BORDER_REFLECT)
        layer = np.zeros((CH, CW), np.float32)
        x0, y0 = centre[0] - 45, centre[1] - 45
        layer[max(0, y0):y0 + 90, max(0, x0):x0 + 90] = moved[max(0, -y0):, max(0, -x0):][:CH - max(0, y0),
                                                                                       :CW - max(0, x0)]
        gain = 1.0 + 0.5 * index / (CN - 1)    # Brighter ...
        colour = (40 * gain, (110 + 60 * index / (CN - 1)) * gain, 220 * gain)   # ... and more yellow.
        frame = background.astype(np.float32)
        for channel in range(3):
            frame[:, :, channel][mask] = colour[channel] + layer[mask]
        yield np.clip(frame, 0, 255).astype(np.uint8)


HW, HH, HN, HIDDEN = 320, 180, 45, range(20, 30)


def hidden_truth(index: int):
    mask = np.zeros((HH, HW), np.uint8)
    if index in HIDDEN:
        return mask.astype(bool)
    centre = (50 + 4 * index, 90) if index < HIDDEN.start else (110 + 4 * index, 55)   # Back 60 px away.
    cv2.circle(mask, centre, 20, 1, -1)
    return mask.astype(bool)


def hidden_frames():
    background = blocks(HW, HH, (110, 70, 60), 7)
    rng = np.random.default_rng(9)
    for index in range(HN):
        frame = background.copy()
        mask = hidden_truth(index)
        texture = rng.integers(-12, 12, size=int(mask.sum()), dtype=np.int16)
        for channel, value in enumerate((60, 200, 80)):
            frame[:, :, channel][mask] = np.clip(value + texture, 0, 255).astype(np.uint8)
        yield frame


SW, SH, SN = 180, 320, 90
WALL, BODY, FACE, BEARD, TURBAN, HAND = 0, 1, 3, 2, 4, 5


def hand_top(index: int) -> int:
    """The gesturing hand rises from below the picture beside the face (frames 20-50) and goes down again."""
    lift = max(0.0, np.sin(np.pi * (index - 20) / 30)) if 20 <= index <= 50 else 0.0
    return round(SH + 10 - lift * (SH + 10 - 118))


def speaker_labels(index: int):
    """0 wall, 1 jacket, 2 beard, 3 face, 4 turban, 5 a skin-coloured hand that comes up and touches the side of
    the face; the man sways 6 px left and right."""
    sway = round(6 * np.sin(2 * np.pi * index / 30))
    labels = np.zeros((SH, SW), np.uint8)
    body = np.array([[30 + sway, 215], [150 + sway, 215], [178 + sway, SH], [2 + sway, SH]], np.int32)
    cv2.fillPoly(labels, [body], BODY)
    cv2.ellipse(labels, (90 + sway, 135), (30, 36), 0, 0, 360, FACE, -1)
    top = hand_top(index)
    if top < SH:
        cv2.ellipse(labels, (134 + sway, top + 30), (17, 30), 0, 0, 360, HAND, -1)
        cv2.rectangle(labels, (122 + sway, top + 30), (146 + sway, SH), HAND, -1)   # The arm.
    cv2.ellipse(labels, (90 + sway, 185), (34, 24), 0, 0, 360, BEARD, -1)
    cv2.ellipse(labels, (90 + sway, 80), (44, 26), 0, 0, 360, TURBAN, -1)
    return labels


def speaker_frames():
    rng = np.random.default_rng(11)
    wall = np.full((SH, SW, 3), (222, 226, 230), np.int16)
    wall[:, ::24] -= 18          # Panel lines on the wall.
    wall += rng.integers(-4, 4, size=(SH, SW, 1), dtype=np.int16)
    colours = {BODY: (30, 35, 45), BEARD: (24, 24, 30), FACE: (120, 150, 200), TURBAN: (236, 239, 241),
               HAND: (124, 154, 204)}
    texture = rng.integers(-10, 10, size=(SH + 40, SW + 40, 1), dtype=np.int16)
    for index in range(SN):
        labels = speaker_labels(index)
        sway = round(6 * np.sin(2 * np.pi * index / 30))
        moving = texture[20:20 + SH, 20 - sway:20 - sway + SW]   # The person's texture moves with him.
        frame = wall.copy()
        for label, colour in colours.items():
            inside = labels == label
            frame[inside] = np.asarray(colour, np.int16) + moving[inside]
        yield np.clip(frame, 0, 255).astype(np.uint8)


class FakePeople:
    """Stands in for the person model: the drawn person (jacket, beard, face, turban, hand) of whichever frame it
    is given (found by comparing with the decoded frames), as a probability."""

    name = "fake-person"

    def __init__(self, decoded, people):
        self.decoded = [frame[::4, ::4].astype(np.int16) for frame in decoded]
        self.people = people
        self.calls = 0

    def mask(self, frame):
        self.calls += 1
        small = frame[::4, ::4].astype(np.int16)
        index = int(np.argmin([np.abs(small - known).mean() for known in self.decoded]))
        return self.people[index].astype(np.float32)


@unittest.skipUnless(shutil.which("ffmpeg") and object_mask.available(), "FFmpeg and OpenCV needed")
class FollowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-object-follow-")
        cls.root = Path(cls.directory.name)
        cls.changing, cls.hidden, cls.speaker = (cls.root / "changing.mp4", cls.root / "hidden.mp4",
                                                 cls.root / "speaker.mp4")
        write_clip(cls.changing, changing_frames(), CW, CH)
        write_clip(cls.hidden, hidden_frames(), HW, HH)
        write_clip(cls.speaker, speaker_frames(), SW, SH)
        masks = patch.object(subject_isolation, "MASK_DIR", cls.root / "masks")
        masks.start()
        cls.addClassCleanup(masks.stop)
        # No data folder: no promptable model and no person model unless a test gives one.
        folder = patch.object(object_mask, "DATA_DIR", None)
        folder.start()
        cls.addClassCleanup(folder.stop)
        import ai_local
        window = patch.object(ai_local, "_FOLDER", None)
        window.start()
        cls.addClassCleanup(window.stop)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def masks(self, record):
        folder = subject_isolation.mask_folder(record["key"])
        return [cv2.imread(str(folder / f"f{index:06d}.png"), cv2.IMREAD_GRAYSCALE) > 128
                for index in range(subject_isolation.mask_frames(record))]

    def test_an_object_that_turns_and_changes_colour_is_followed_on_every_frame(self):
        centre, _angle, _mask = changing_truth(0)
        result = object_mask.track_object(self.changing, in_ms=0, duration_ms=CN * 1000 // FPS, rate=FPS,
                                          seeds=[{"time_ms": 0, "point": [centre[0] / CW, centre[1] / CH]}])
        masks = self.masks(result["record"])
        self.assertEqual(len(masks), CN)
        self.assertEqual(result["lost_ms"], [], result["quality"])
        for index, mask in enumerate(masks):
            truth = changing_truth(index)[2]
            self.assertGreaterEqual(iou(mask, truth), 0.7, f"frame {index}")
        # At the end it has turned upright, moved 190 px and is half again as bright: still the ellipse.
        self.assertGreaterEqual(iou(masks[-1], changing_truth(CN - 1)[2]), 0.75)

    def test_frames_missing_at_the_end_hold_the_last_mask(self):
        # A range a little longer than the file (FFmpeg delivers fewer frames, as at the end of IMG_7233): the frames
        # it did not deliver hold the last mask instead of an empty one.
        centre = changing_truth(0)[0]
        result = object_mask.track_object(self.changing, in_ms=0, duration_ms=(CN + 2) * 1000 // FPS, rate=FPS,
                                          seeds=[{"time_ms": 0, "point": [centre[0] / CW, centre[1] / CH]}])
        masks = self.masks(result["record"])
        self.assertEqual(len(masks), CN + 2)
        for index in (CN, CN + 1):
            self.assertGreaterEqual(iou(masks[index], changing_truth(CN - 1)[2]), 0.7, f"frame {index}")

    def test_a_hidden_object_keeps_its_last_mask_is_named_lost_and_found_again(self):
        result = object_mask.track_object(self.hidden, in_ms=0, duration_ms=HN * 1000 // FPS, rate=FPS,
                                          seeds=[{"time_ms": 0, "point": [50 / HW, 90 / HH]}])
        masks = self.masks(result["record"])
        self.assertEqual(len(masks), HN)
        for index, mask in enumerate(masks):
            self.assertTrue(mask.any(), f"frame {index}: never an empty mask while it is in the picture")
        for index in range(HIDDEN.start):
            self.assertGreaterEqual(iou(masks[index], hidden_truth(index)), 0.8, f"frame {index}")
        # Lost soon after it vanished, said in plain words, and the lost stretch is in object.json.
        self.assertEqual(len(result["lost_ms"]), 1, result["quality"])
        lost = result["lost_ms"][0]
        self.assertTrue(HIDDEN.start <= round(lost * FPS / 1000) <= HIDDEN.start + 6, lost)
        self.assertEqual(result["warnings"], [object_mask.lost_warning(lost)])
        info = object_mask.meta(result["record"])
        self.assertTrue(info["lost_spans_ms"], info)
        first, last = info["lost_spans_ms"][0]
        self.assertEqual(first, lost)
        self.assertGreaterEqual(round(last * FPS / 1000), HIDDEN.stop)
        self.assertTrue(any(item.get("found") for item in info["quality"]), "Found again after it came back")
        # Found again where it came back (60 px away), and followed to the end.
        for index in range(HIDDEN.stop + 6, HN):
            self.assertGreaterEqual(iou(masks[index], hidden_truth(index)), 0.8, f"frame {index}")

    def test_a_click_on_the_face_keeps_the_face_and_does_not_grow(self):
        result = object_mask.track_object(self.speaker, in_ms=0, duration_ms=SN * 1000 // FPS, rate=FPS,
                                          seeds=[{"time_ms": 0, "point": [90 / SW, 132 / SH]}], every_n=3)
        masks = self.masks(result["record"])
        self.assertEqual(len(masks), SN)
        self.assertEqual(result["lost_ms"], [])
        for index, mask in enumerate(masks):
            labels = speaker_labels(index)
            self.assertGreaterEqual(iou(mask, labels == FACE), 0.75, f"frame {index}")
            self.assertLess(mask[labels == WALL].mean(), 0.01, f"frame {index}: the wall stays out")
            self.assertLess(mask[labels == TURBAN].mean(), 0.1, f"frame {index}: the turban stays out")
            if (labels == HAND).any():
                self.assertLess(mask[labels == HAND].mean(), 0.1, f"frame {index}: the hand beside it stays out")
        self.assertEqual(object_mask.meta(result["record"])["follow_methods"], ["object"])

    def decoded_speaker(self):
        record = object_mask.object_record(self.speaker, in_ms=0, duration_ms=SN * 1000 // FPS, rate=FPS,
                                           seeds=[{"time_ms": 0, "point": [0.5, 0.5]}])
        return [frame for _index, frame in object_mask._frames(self.speaker, record, 0, SN)]

    def test_keep_the_subject_masks_the_whole_person_when_the_person_model_is_here(self):
        people = FakePeople(self.decoded_speaker(), [speaker_labels(index) > 0 for index in range(SN)])
        seeds = [{"time_ms": 2000, "point": [90 / SW, 132 / SH]}]
        duration = SN * 1000 // FPS
        result = object_mask.track_object(self.speaker, in_ms=0, duration_ms=duration, rate=FPS, seeds=seeds,
                                          whole_person=True, people=people)
        masks = self.masks(result["record"])
        self.assertEqual(len(masks), SN)
        self.assertGreater(people.calls, SN - 5, "The person model ran on every frame")
        for index, mask in enumerate(masks):
            self.assertGreaterEqual(iou(mask, speaker_labels(index) > 0), 0.9, f"frame {index}")
        info = object_mask.meta(result["record"])
        self.assertEqual(info["follow_methods"], ["person"])
        self.assertEqual(result["lost_ms"], [])
        # The same click without "keep the subject": the face only, in its own folder.
        face = object_mask.track_object(self.speaker, in_ms=0, duration_ms=duration, rate=FPS, seeds=seeds,
                                        people=people)
        self.assertNotEqual(face["record"]["key"], result["record"]["key"])
        self.assertLess(self.masks(face["record"])[0].mean(), 0.5 * masks[0].mean())
        # A click on the wall is not on a person: the object way, even with "keep the subject".
        wall = object_mask.track_object(self.speaker, in_ms=0, duration_ms=duration, rate=FPS,
                                        seeds=[{"time_ms": 0, "box": [0.02, 0.02, 0.2, 0.12]}], whole_person=True,
                                        people=people)
        self.assertEqual(object_mask.meta(wall["record"])["follow_methods"], ["object"])

    def test_the_person_model_is_found_in_the_data_folder_only(self):
        self.assertIsNone(object_mask.person_segmenter(self.speaker), "No data folder: no person model")
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(object_mask.person_segmenter(self.speaker, folder=folder), "Not installed")
            model = subject_isolation.model_path(folder)
            model.parent.mkdir(parents=True)
            model.write_bytes(b"x" * subject_isolation.MODEL_MIN_BYTES)
            with patch.dict(os.environ, {"CUTROOM_SEGMENT_MODEL": "", "CUTROOM_SEGMENT_MODEL_LANDSCAPE": ""}):
                found = object_mask.person_segmenter(self.speaker, folder=folder)
            self.assertIsNotNone(found)
            self.assertEqual(found.name, subject_isolation.MODEL_FILE)


@unittest.skipUnless(shutil.which("ffmpeg") and object_mask.available(), "FFmpeg and OpenCV needed")
class MaskObjectCommandTests(unittest.TestCase):
    def test_keep_the_subject_asks_for_the_whole_person_and_blur_does_not(self):
        import command_catalog
        from project import Editor, Project
        from tests.test_object_mask import FPS as SQUARE_FPS, H, W, make_fixture
        command_catalog.install_commands()
        with tempfile.TemporaryDirectory(prefix="cutroom-object-command-") as folder:
            media = Path(folder) / "square.mp4"
            make_fixture(media)
            project = Project.new("Object")
            project.width, project.height, project.fps = W, H, SQUARE_FPS
            editor = Editor(project)
            source_id = editor.add_source(engine.probe_media(media))
            video = next(track.id for track in editor.project.tracks if track.kind == "Video")
            clip_id = editor.add_clip(source_id, video, start_ms=0, in_ms=0, duration_ms=3000)
            record = {"key": "1a" * 12, "in_ms": 0, "duration_ms": 3000, "rate": str(SQUARE_FPS), "width": W,
                      "height": H}
            with patch.object(object_mask, "track_object", return_value={"record": record}) as followed:
                editor.mask_object(clip_id, time_ms=0, x=0.2, y=0.4, effect="subject")
                self.assertIs(followed.call_args.kwargs["whole_person"], True)
                editor.mask_object(clip_id, time_ms=0, x=0.2, y=0.4, effect="blur_object")
                self.assertIs(followed.call_args.kwargs["whole_person"], False)


if __name__ == "__main__":
    unittest.main()
