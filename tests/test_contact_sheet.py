"""Plan v2 B5, section 6.4 row 11: contact sheets for the vision check.

vision.contact_sheet puts several frames in one numbered grid with their times; vision.clip_sheets makes one per
clip from its sample points (one at each cut, one per shot); observe hands them to the critic (Observations.sheets);
vision_models.look_at_sheets asks a vision model about up to 8 sheets in one request and pins each problem to its
tile's time; describe_shots(sheet_shots=n) sends n shots as one sheet. No model and no network: a scripted provider.
"""

import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from ai_providers import MAX_IMAGES, ProviderError
import media_engine
import vision
from vision import SHEET_LABEL, SamplePoint, clip_sheets, contact_sheet
import vision_models

COLOURS = ["#c03030", "#30c030", "#3030c0", "#c0c030", "#30c0c0", "#c030c0"]


def jpeg(folder, name, colour, size=(320, 180)):
    picture = QImage(size[0], size[1], QImage.Format.Format_RGB888)
    picture.fill(QColor(colour))
    path = Path(folder) / name
    assert picture.save(str(path), "JPG", 95)
    return path


def close(colour_a, colour_b, tolerance=30):
    a, b = QColor(colour_a), QColor(colour_b)
    return all(abs(x - y) <= tolerance for x, y in zip(a.getRgb()[:3], b.getRgb()[:3]))


class FakeStore:
    """The parts of a VisionStore the sheets use: root, frames (a JPEG per time, its colour by time), the pause."""

    def __init__(self, folder):
        self.root = Path(folder) / "vision"
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.asked = []
        self.kept = {}

    def frames(self, path, times, cancel=None):
        self.asked.append(list(times))
        return [jpeg(self.folder, f"f-{ms}.jpg", COLOURS[(ms // 1000) % len(COLOURS)]) for ms in times]

    def wait_if_paused(self, cancel=None):
        pass

    def scenes(self, path):
        return self.kept.get(str(path), [])

    def save_scenes(self, path, items):
        self.kept[str(path)] = list(items)


class ScriptedVision:
    supports_images = True
    id, model = "scripted", "v1"

    def __init__(self, answers):
        self.answers = list(answers)
        self.requests = []

    def complete_json(self, system, user, schema, name="", images=()):
        self.requests.append({"system": system, "user": user, "images": list(images), "name": name})
        return self.answers.pop(0) if self.answers else {}


class ContactSheetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_grid_of_frames_in_order_with_room_for_the_times(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-sheet-") as folder:
            frames = [(index * 1000, jpeg(folder, f"{index}.jpg", colour)) for index, colour in enumerate(COLOURS)]
            target = contact_sheet(frames, Path(folder) / "out" / "sheet.jpg")
            sheet = QImage(str(target))
            tile_height = 144  # 256 px wide at 16:9
            self.assertEqual((sheet.width(), sheet.height()), (4 * 256, 2 * (tile_height + SHEET_LABEL)))
            for number, (_ms, path) in enumerate(frames):
                x = (number % 4) * 256 + 128
                y = (number // 4) * (tile_height + SHEET_LABEL) + tile_height // 2
                self.assertTrue(close(sheet.pixelColor(x, y), COLOURS[number]), (number, sheet.pixelColor(x, y)))
            label = sheet.copy(0, tile_height, 256, SHEET_LABEL)
            self.assertTrue(any(label.pixelColor(x, y).lightness() > 128 for x in range(256)
                                for y in range(SHEET_LABEL)), "The number and time are written under the tile")
            two = QImage(str(contact_sheet(frames[:2], Path(folder) / "two.jpg", labels=False)))
            self.assertEqual((two.width(), two.height()), (512, tile_height), "Fewer frames, fewer columns")

    def test_nothing_or_an_unreadable_frame_is_refused(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-sheet-") as folder:
            with self.assertRaises(ValueError):
                contact_sheet([], Path(folder) / "sheet.jpg")
            with self.assertRaises(media_engine.MediaError):
                contact_sheet([(0, Path(folder) / "missing.jpg")], Path(folder) / "sheet.jpg")


class ClipSheetsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_one_sheet_per_clip_made_once_and_split_when_long(self):
        points = ([SamplePoint("c1", "a.mp4", ms, ms + 10_000, "shot") for ms in range(0, 6000, 1000)]
                  + [SamplePoint("c0", "b.mp4", ms, ms, "cut") for ms in (0, 2000)])
        with tempfile.TemporaryDirectory(prefix="cutroom-sheets-") as folder, \
                mock.patch.object(vision, "sample_points", return_value=points):
            store = FakeStore(folder)
            project = mock.Mock(clips=[mock.Mock(id="c0"), mock.Mock(id="c1")])
            sheets = clip_sheets(project, store)
            self.assertEqual([sheet["clip_id"] for sheet in sheets], ["c0", "c1"], "In timeline order")
            self.assertEqual(sheets[1]["times"], [10_000, 11_000, 12_000, 13_000, 14_000, 15_000])
            self.assertEqual(sheets[1]["source_times"], [0, 1000, 2000, 3000, 4000, 5000])
            self.assertTrue(all(Path(sheet["sheet"]).is_file() for sheet in sheets))
            self.assertEqual(len(store.asked), 2)
            clip_sheets(project, store)
            self.assertEqual(len(store.asked), 2, "A sheet is made once")
            long = clip_sheets(project, store, per_sheet=4)
            self.assertEqual([(s["clip_id"], len(s["times"])) for s in long], [("c0", 2), ("c1", 4), ("c1", 2)])
            inside = clip_sheets(project, store, changed=[(11_000, 12_500)])
            self.assertEqual([(s["clip_id"], s["times"]) for s in inside], [("c1", [11_000, 12_000])])
            self.assertEqual(clip_sheets(project, store, changed=[]), [])

    def test_observations_carry_the_sheets(self):
        seen = vision.Observations(changed=[], sheets=[{"clip_id": "c1", "times": [1000], "sheet": "s.jpg"},
                                                       {"clip_id": "c3", "times": [8500], "sheet": "u.jpg"}])
        self.assertEqual(seen.summary()["sheets"], 2)
        newer = vision.Observations(sheets=[{"clip_id": "c2", "times": [9000], "sheet": "t.jpg"}],
                                    changed=[(8000, 10_000)])
        merged = seen.merged(newer)
        self.assertEqual([sheet["clip_id"] for sheet in merged.sheets], ["c1", "c2"],
                         "A sheet inside the ranges looked at again is replaced; one outside is kept")


class LookAtSheetsTests(unittest.TestCase):
    def sheets(self, count):
        return [{"clip_id": f"c{n}", "sheet": f"sheet-{n}.jpg", "times": [n * 10_000 + 1000 * k for k in range(4)]}
                for n in range(count)]

    def test_problems_are_pinned_to_the_tiles_time_eight_sheets_a_request(self):
        provider = ScriptedVision([
            {"sheets": [{"sheet": 1, "problems": [{"frame": 2, "text": "A face is cut off  by the edge."},
                                                  {"frame": 9, "text": "No such tile."}]},
                        {"sheet": 3, "problems": [{"frame": 1, "text": ""}]},
                        {"sheet": 12, "problems": [{"frame": 1, "text": "No such sheet."}]}]},
            {"sheets": [{"sheet": 1, "problems": [{"frame": 4, "text": "The picture is black."}]}]}])
        problems = vision_models.look_at_sheets(provider, self.sheets(MAX_IMAGES + 1))
        self.assertEqual(problems, [
            {"clip_id": "c0", "at_ms": 1000, "frame": 2, "text": "A face is cut off by the edge.",
             "sheet": "sheet-0.jpg"},
            {"clip_id": "c8", "at_ms": 83_000, "frame": 4, "text": "The picture is black.", "sheet": "sheet-8.jpg"}])
        self.assertEqual([len(request["images"]) for request in provider.requests], [MAX_IMAGES, 1])
        self.assertIn("contact sheets", provider.requests[0]["system"])
        self.assertIn("Sheet 1: 4 frames of one clip, from 0:00.0 to 0:03.0.", provider.requests[0]["user"])

    def test_nothing_is_sent_to_a_model_that_cannot_see(self):
        self.assertEqual(vision_models.look_at_sheets(None, []), [])
        with self.assertRaises(ProviderError):
            vision_models.look_at_sheets(None, self.sheets(1))
        blind = ScriptedVision([])
        blind.supports_images = False
        with self.assertRaises(ProviderError):
            vision_models.look_at_sheets(blind, self.sheets(1))
        self.assertEqual(blind.requests, [])


class DescribeOnSheetsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_shots_go_as_one_sheet_per_request(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-describe-sheet-") as folder:
            store = FakeStore(folder)
            answer = {"shots": [{"frame": number, "description": f"Shot {number}.", "objects": ["desk"],
                                 "tags": ["indoor"]} for number in range(1, 6)]}
            provider = ScriptedVision([answer])
            shots = vision_models.describe_shots(store, provider, "talk.mp4", [2000, 4000, 6000, 8000],
                                                 duration_ms=10_000, sheet_shots=12)
            self.assertEqual([shot["description"] for shot in shots], [f"Shot {n}." for n in range(1, 6)])
            self.assertEqual(len(provider.requests), 1, "Five shots, one request")
            images = provider.requests[0]["images"]
            self.assertEqual(len(images), 1, "One contact sheet instead of five frames")
            self.assertTrue(Path(images[0]).is_file())
            self.assertEqual(Path(images[0]).parent.parent.name, "sheets")
            self.assertIn("One contact sheet of 5 frames", provider.requests[0]["user"])
            single = ScriptedVision([{"shots": []}] * 3)
            vision_models.describe_shots(FakeStore(Path(folder) / "two"), single, "talk.mp4", [2000, 4000, 6000, 8000],
                                         duration_ms=10_000)
            self.assertEqual([len(r["images"]) for r in single.requests], [4, 1], "Without sheets: 4 frames a request")


if __name__ == "__main__":
    unittest.main()
