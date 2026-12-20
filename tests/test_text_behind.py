"""Text Behind the Subject (text_behind.py; the command title.behind_subject; plan version 2, Phase C).

The command on the basic fixture with a mask record: a new video track right above the title's track, the speaker's
copy on it trimmed to the title's time, silent, with the mask and the Subject Isolation effect set to remove the
background, the speaker's other effects copied with new ids; one undo removes everything. The speaker under a title
is found by itself and its own mask is used. Refusals are plain words and change nothing. The coverage check reads
a tiny SYNTHETIC mask written here with zlib (no model, no OpenCV needed; the real person model never runs in
tests): the person on the left half covers a title on the left (a warning saying the share), not one on the right;
a mask that is not on disk gives no warning. The PNG reader handles every filter; the title's box maps through the
picture's fit. The catalog and the menu catalog carry the command."""

import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import command_catalog
import command_fixtures
import command_layer
from effects import Graphic
from project import Editor, Project, Source, new_id, plain_data
import subject_isolation
import text_behind

KEY = "0123456789abcdef01234567"


def paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    return a if pa <= pb and pa <= pc else b if pb <= pc else c


def encode_png(width, height, rows, channels=1, filters=(0,)):
    """A PNG from rows of bytes (``channels`` per pixel), each row filtered with the next type in ``filters``."""
    stream = bytearray()
    previous = bytes(width * channels)
    for number, row in enumerate(rows):
        filter_type = filters[number % len(filters)]
        out = bytearray()
        for i, value in enumerate(row):
            a = row[i - channels] if i >= channels else 0
            b = previous[i]
            c = previous[i - channels] if i >= channels else 0
            predicted = {0: 0, 1: a, 2: b, 3: (a + b) >> 1, 4: paeth(a, b, c)}[filter_type]
            out.append((value - predicted) & 255)
        stream += bytes([filter_type]) + out
        previous = bytes(row)
    colour = {1: 0, 2: 4, 3: 2, 4: 6}[channels]

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, colour, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(stream))) + chunk(b"IEND", b""))


def write_mask(folder: Path, width: int, height: int, frames: int, person):
    """A synthetic mask sequence: ``person(x, y)`` True where the person is (255)."""
    folder.mkdir(parents=True, exist_ok=True)
    rows = [bytes(255 if person(x, y) else 0 for x in range(width)) for y in range(height)]
    for index in range(frames):
        (folder / f"f{index:06d}.png").write_bytes(encode_png(width, height, rows, filters=(0, 1, 2, 3, 4)))
    (folder / ".complete").write_text(f"{frames}\n", encoding="ascii")


class CommandTests(unittest.TestCase):
    def setUp(self):
        command_catalog.install_commands()
        self.editor, self.refs = command_fixtures.basic()
        self.record = command_fixtures.resolve("@mask_record", self.editor, self.refs)

    def video_order(self):
        return [track.id for track in self.editor.project.tracks if track.kind == "Video"]

    def test_the_speaker_is_copied_above_the_title_with_the_mask_in_one_undo(self):
        before = plain_data(self.editor.project)
        copy_id = self.editor.put_title_behind_subject(self.refs["title"], self.refs["v1a"], record=self.record)
        project = self.editor.project
        copy, title, speaker = project.clip(copy_id), project.clip(self.refs["title"]), project.clip(self.refs["v1a"])
        order = self.video_order()
        self.assertEqual(order.index(copy.track_id), order.index(title.track_id) + 1, "Right above the title")
        self.assertEqual(project.track(copy.track_id).name, text_behind.TRACK_NAME)
        self.assertEqual((copy.start_ms, copy.duration_ms, copy.in_ms), (0, 5000, 0), "Trimmed to the title's time")
        self.assertFalse(copy.sound, "The copy never doubles the speaker's sound")
        self.assertEqual(copy.label, text_behind.CLIP_LABEL)
        self.assertEqual(copy.subject_mask, self.record)
        self.assertEqual([effect.kind for effect in copy.effects], ["subject", "color"])
        self.assertEqual(copy.effects[0].params["background"], "remove")
        self.assertEqual(copy.effects[1].params, speaker.effects[0].params, "The speaker's colour work is copied")
        self.assertNotEqual(copy.effects[1].id, speaker.effects[0].id, "with its own id")
        self.assertEqual(plain_data(speaker), next(c for c in before["clips"] if c["id"] == speaker.id),
                         "The speaker's clip is unchanged")
        self.assertEqual(plain_data(title), next(c for c in before["clips"] if c["id"] == title.id))
        self.editor.undo()
        self.assertEqual(plain_data(self.editor.project), before, "One undo removes the track, the copy, the effect")
        self.editor.redo()
        self.assertEqual(self.editor.project.clip(copy_id).subject_mask, self.record)

    def test_the_speaker_under_the_title_is_found_and_its_own_mask_and_feather_are_used(self):
        self.editor.isolate_subject(self.refs["v1a"], self.record, {"background": "keep", "background_blur": 6.0,
                                                                     "feather": 3.0})
        found = text_behind.speaker_under(self.editor.project, self.editor.project.clip(self.refs["title"]))
        self.assertEqual(found.id, self.refs["v1a"])
        copy_id = self.editor.put_title_behind_subject(self.refs["title"])
        copy = self.editor.project.clip(copy_id)
        self.assertEqual(copy.subject_mask, self.record)
        self.assertEqual([effect.kind for effect in copy.effects].count("subject"), 1)
        self.assertEqual(copy.effects[0].params["feather"], 3.0, "The speaker's own edge softness")
        self.assertEqual(copy.effects[0].params["background"], "remove")
        speaker = self.editor.project.clip(self.refs["v1a"])
        self.assertEqual(speaker.effects[0].params["background"], "keep", "The speaker's own effect stays")
        given = self.editor.put_title_behind_subject(self.refs["title"], feather=0.5)
        self.assertEqual(self.editor.project.clip(given).effects[0].params["feather"], 0.5)
        self.assertEqual(self.editor.project.track(self.editor.project.clip(given).track_id).name,
                         f"{text_behind.TRACK_NAME} 2")

    def test_a_later_title_trims_the_copy_and_shifts_its_animation_clock(self):
        self.editor.move_clip(self.refs["title"], 12000)  # Over the second talk clip (10-20 s, in 20 s, keyed).
        copy_id = self.editor.put_title_behind_subject(self.refs["title"], record=self.record)
        copy = self.editor.project.clip(copy_id)
        self.assertEqual(copy.source_id, self.editor.project.clip(self.refs["v1b"]).source_id)
        self.assertEqual((copy.start_ms, copy.duration_ms, copy.in_ms, copy.effect_offset_ms),
                         (12000, 5000, 22000, 2000))
        transform = next(effect for effect in copy.effects if effect.kind == "transform")
        self.assertEqual([k.time_ms for k in transform.keyframes["scale"]], [0, 2000], "Keys keep their clock")

    def test_refusals_are_plain_and_change_nothing(self):
        before = plain_data(self.editor.project)
        put = self.editor.put_title_behind_subject
        with self.assertRaisesRegex(ValueError, "no person mask yet"):
            put(self.refs["title"])
        with self.assertRaisesRegex(ValueError, "Select a title"):
            put(self.refs["v1a"], record=self.record)
        with self.assertRaisesRegex(ValueError, "edge softness"):
            put(self.refs["title"], self.refs["v1a"], record=self.record, feather=99)
        self.assertEqual(plain_data(self.editor.project), before)
        track = self.editor.add_track("Video")
        above = self.editor.add_clip(self.refs["talk"], track, start_ms=0, in_ms=0, duration_ms=5000)
        with self.assertRaisesRegex(ValueError, "below the title's track"):
            put(self.refs["title"], above, record=self.record)
        later = self.editor.add_clip(self.refs["talk"], "v1", start_ms=30000, in_ms=30000, duration_ms=5000)
        with self.assertRaisesRegex(ValueError, "never play at the same time"):
            put(self.refs["title"], later, record=self.record)
        self.editor.move_clip(self.refs["title"], 50000)
        with self.assertRaisesRegex(ValueError, "No video clip plays under this title"):
            put(self.refs["title"], record=self.record)
        self.assertIsNone(text_behind.speaker_under(self.editor.project,
                                                    self.editor.project.clip(self.refs["title"])))

    def test_the_catalog_and_the_menu_catalog_carry_the_command(self):
        spec = command_layer.get("title.behind_subject")
        self.assertEqual(spec.method, "put_title_behind_subject")
        self.assertIn("shorts", spec.goals)
        self.assertEqual(spec.example["expect"], "change")
        editor, args = command_fixtures.prepare(spec)
        before = plain_data(editor.project)
        getattr(editor, spec.method)(**args)
        self.assertNotEqual(plain_data(editor.project), before)
        self.assertEqual(len(editor.project.tracks), len(before["tracks"]) + 1)
        from ui_command_catalog import UI_COMMANDS
        description, use_when = UI_COMMANDS["put_behind_the_speaker"]
        self.assertIn("behind", description)
        self.assertTrue(use_when)


class CoverageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-text-behind-")
        self.root = Path(self.temporary.name)
        self.saved_mask_dir = subject_isolation.MASK_DIR
        subject_isolation.MASK_DIR = self.root / "masks"
        self.record = {"key": KEY, "in_ms": 0, "duration_ms": 10000, "rate": "30", "width": 64, "height": 36}
        write_mask(subject_isolation.mask_folder(KEY), 64, 36, 10, lambda x, y: x < 32)  # The person on the left.

    def tearDown(self):
        subject_isolation.MASK_DIR = self.saved_mask_dir
        self.temporary.cleanup()

    def project(self, width=1920, height=1080, source_size=(1920, 1080), box=(0, 0, 960, 1080)):
        project = Project.new("Cover")
        project.width, project.height, project.fps = width, height, 30
        editor = Editor(project)
        source = editor.add_source(Source(new_id(), "C:/cutroom-fixture/talk.mp4", "talk.mp4", "Video", 60000, True,
                                          True, source_size[0], source_size[1], 30.0))
        speaker = editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=10000)
        x, y, w, h = box
        title = editor.add_graphic(Graphic(kind="text", text="Big words", x=x, y=y, width=w, height=h), "v2", 0, 5000)
        return editor, speaker, title

    def test_the_person_on_the_left_covers_a_title_on_the_left_and_not_one_on_the_right(self):
        editor, speaker, title = self.project()
        copy_id = editor.put_title_behind_subject(title, speaker, record=self.record)
        check = text_behind.coverage(editor.project, copy_id, title)
        self.assertGreaterEqual(check["share"], 0.95)
        self.assertIn("covers about 100 %", check["warning"])
        self.assertIn("hard to read", check["warning"])
        self.assertIn(f"measured on {check['frames']} frame", check["warning"])
        self.assertTrue(1 <= check["frames"] <= text_behind.SAMPLES)
        editor.update_graphic(title, Graphic(kind="text", text="Big words", x=960, y=0, width=960, height=1080))
        check = text_behind.coverage(editor.project, copy_id, title)
        self.assertEqual(check["share"], 0.0)
        self.assertEqual(check["warning"], "")
        self.assertIn("stay readable", check["words"])
        editor.update_graphic(title, Graphic(kind="text", text="Big words", x=480, y=0, width=960, height=1080))
        check = text_behind.coverage(editor.project, copy_id, title)
        self.assertAlmostEqual(check["share"], 0.5, delta=0.05)
        self.assertTrue(check["warning"], "Half the box is over the limit")

    def test_a_mask_that_is_not_on_disk_gives_no_warning(self):
        editor, speaker, title = self.project()
        missing = dict(self.record, key="f" * 24)
        copy_id = editor.put_title_behind_subject(title, speaker, record=missing)
        check = text_behind.coverage(editor.project, copy_id, title)
        self.assertEqual((check["share"], check["frames"], check["warning"]), (None, 0, ""))
        self.assertIn("not on this PC", check["words"])

    def test_the_png_reader_handles_every_filter_and_colour_type(self):
        rows = [bytes((x * 37 + y * 11) & 255 for x in range(7)) for y in range(5)]
        path = self.root / "filters.png"
        path.write_bytes(encode_png(7, 5, rows, filters=(0, 1, 2, 3, 4)))
        self.assertEqual(text_behind.read_gray_png(path), (7, 5, rows))
        rgb = [bytes(v for value in row for v in (value, 7, 9)) for row in rows]
        path.write_bytes(encode_png(7, 5, rgb, channels=3, filters=(4, 3)))
        self.assertEqual(text_behind.read_gray_png(path), (7, 5, rows), "The first channel of each pixel")
        with self.assertRaisesRegex(ValueError, "Not a PNG"):
            text_behind.read_gray_png(self.root / "masks" / f"mask-{KEY}" / ".complete")
        mask = subject_isolation.mask_folder(KEY) / "f000000.png"
        with patch.dict(sys.modules, {"cv2": None}):  # The pure reader, as on a PC without the OpenCV add-on.
            pure = text_behind._box_share(mask, (0, 0, 32, 36)), text_behind._box_share(mask, (16, 0, 48, 36))
        self.assertEqual(pure, (1.0, 0.5))
        self.assertEqual(text_behind._box_share(mask, (32, 0, 64, 36)), 0.0)

    def test_the_title_box_maps_through_the_picture_fit(self):
        project = Project.new("Vertical")
        project.width, project.height = 1080, 1920
        source = Source(new_id(), "C:/cutroom-fixture/talk.mp4", "talk.mp4", "Video", 60000, True, True, 1920, 1080)
        whole = Graphic(kind="text", text="x", x=0, y=0, width=1080, height=1920)
        self.assertEqual(text_behind.title_box_in_mask(project, source, whole, 320, 180), (0, 0, 320, 180))
        in_the_bar = Graphic(kind="text", text="x", x=0, y=0, width=1080, height=600)  # Above the letterboxed picture.
        box = text_behind.title_box_in_mask(project, source, in_the_bar, 320, 180)
        self.assertEqual(box[3], box[1], "An empty box: the title never meets the picture")
        left_half = Graphic(kind="text", text="x", x=0, y=656, width=540, height=608)
        self.assertEqual(text_behind.title_box_in_mask(project, source, left_half, 320, 180), (0, 0, 160, 180))


if __name__ == "__main__":
    unittest.main()
