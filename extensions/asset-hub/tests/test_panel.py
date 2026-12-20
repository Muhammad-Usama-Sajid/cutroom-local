"""The Asset Hub panel with a stand-in hub and a stand-in api: no real host, no hub.py, no network.

The stand-in hub follows docs/ASSET_HUB.md and the panel's brief: ``search``, ``sources``, ``set_key``, ``fetch``,
``generate``, ``finish``, ``credits``, ``capabilities``, ``browser_import``, ``thumbnail`` and ``HubError``; it
records every call. The stand-in api follows docs/EXTENSION_API_V2.md as far as the panel uses it: ``run_job``
(runs the work at once, on this thread), ``show_status``, ``data_dir``, ``brand_kit``, ``playhead_ms``, ``log``.

Run from the repository root (the file runs as a script too, so the hyphen in the package folder is no problem):

    $env:QT_QPA_PLATFORM='offscreen'
    .\\.venv\\Scripts\\python.exe -B extensions/asset-hub/tests/test_panel.py
"""

from __future__ import annotations

from copy import deepcopy
import importlib.util
import logging
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zlib

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PACKAGE_DIR = Path(__file__).resolve().parents[1]


def tiny_png() -> bytes:
    """A valid 1x1 PNG (QPixmap reads it without complaint)."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\x15\x18\x1d")) + chunk(b"IEND", b""))


PNG = tiny_png()


def load_module(name: str):
    """Load a file of the package as the extension's own loader does (main.load_module)."""
    full = f"cutroom_extension_asset_hub.{name}"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, PACKAGE_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


panel_module = load_module("panel")

KIT = {"name": "Channel kit", "colors": {"primary": "#1f6feb", "accent": "#ffd400", "background": "#101418",
                                         "text": "#ffffff", "caption_highlight": "#ffd400"}}


def result(ident: str, title: str, creator: str, licence: str, credit: str = "", use: str = "commercial",
           source: str = "pexels", kind: str = "photo", thumbnail: str = "https://example.test/thumb.jpg") -> dict:
    return {"source": source, "id": ident, "kind": kind, "title": title, "creator": creator, "licence": licence,
            "credit": credit, "thumbnail": thumbnail, "url": f"https://example.test/{ident}", "width": 1920,
            "height": 1080, "duration_ms": 0, "use": use}


RESULTS = [result("p-1", "Blue sky", "Ana", "Pexels License"),
           result("w-2", "Old harbour", "Bo", "CC BY-SA 4.0", credit="Bo, CC BY-SA 4.0, via Wikimedia Commons",
                  source="wikimedia"),
           result("f-3", "Door creak", "Cy", "CC BY-NC 4.0", credit="Cy (CC BY-NC 4.0)", use="noncommercial",
                  source="freesound", kind="audio")]
SOURCES = [{"id": "library", "title": "Library", "kinds": ["photo", "icon", "video", "audio"], "needs_key": False,
            "has_key": False, "key_help": ""},
           {"id": "pexels", "title": "Pexels", "kinds": ["photo", "video"], "needs_key": True, "has_key": False,
            "key_help": "A free key from https://www.pexels.com/api/"},
           {"id": "openverse", "title": "Openverse", "kinds": ["photo", "audio"], "needs_key": False,
            "has_key": False, "key_help": ""},
           {"id": "freesound", "title": "Freesound", "kinds": ["audio"], "needs_key": True, "has_key": True,
            "key_help": "A free key from https://freesound.org/apiv2/apply/"}]


# ----------------------------------------------------------------------------- the stand-ins
class HubError(ValueError):
    """What the real hub raises for a refusal (a sentence the owner can read)."""


class FakeHub:
    HubError = HubError

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.results = deepcopy(RESULTS)
        self.source_list = deepcopy(SOURCES)
        self.keys: dict[str, str] = {}
        self.search_calls: list[dict] = []
        self.fetch_calls: list[tuple] = []
        self.finish_calls: list[dict] = []
        self.generate_calls: list[dict] = []
        self.import_calls: list[dict] = []
        self.thumbnail_calls: list[tuple] = []
        self.refused_thumbnails: set = set()
        self.failing_thumbnails: set = set()
        self.fetch_error = ""
        self.image_access = False
        self.credit_text = "Old harbour: Bo, CC BY-SA 4.0, via Wikimedia Commons\nDoor creak: Cy (CC BY-NC 4.0)"

    def search(self, query, kinds, sources, limit):
        self.search_calls.append({"query": query, "kinds": list(kinds), "sources": list(sources), "limit": limit})
        return deepcopy(self.results)

    def sources(self):
        records = deepcopy(self.source_list)
        for record in records:
            if record["id"] in self.keys:
                record["has_key"] = True
        return records

    def set_key(self, source_id, key):
        if not key.strip():
            raise HubError("The key is empty.")
        self.keys[source_id] = key

    def fetch(self, result, to="bin"):
        if self.fetch_error:
            raise HubError(self.fetch_error)
        self.fetch_calls.append((result["source"], result["id"], to))
        number = len(self.fetch_calls)
        return {"source_id": f"src-{number}", "clip_id": f"clip-{number}" if to == "timeline" else "",
                "library_id": f"lib-{number}"}

    def generate(self, prompt, kind="image", size="16:9", to="bin"):
        self.generate_calls.append({"prompt": prompt, "kind": kind, "size": size, "to": to})
        return {"library_id": "lib-g", "source_id": "src-g", "placeholder": not self.image_access,
                "reason": "" if self.image_access else "the key has no image model"}

    def finish(self, source_id, ops, animate="", start_ms=None, duration_ms=None):
        self.finish_calls.append({"source_id": source_id, "ops": deepcopy(ops), "animate": animate,
                                  "start_ms": start_ms, "duration_ms": duration_ms})
        return {"library_id": "lib-f", "source_id": "src-f", "clip_id": "clip-f" if animate else ""}

    def credits(self, fmt="text"):
        return self.credit_text

    def capabilities(self):
        return {"text": True, "image": self.image_access, "video": False}

    def browser_import(self, path, source, author, licence, url):
        self.import_calls.append({"path": path, "source": source, "author": author, "licence": licence,
                                  "url": url})
        return {"id": "lib-i", "name": Path(path).stem, "credit": f"Icon by {author} on {source}"}

    def thumbnail(self, result, target_folder):
        self.thumbnail_calls.append((result["id"], Path(target_folder)))
        if result["id"] in self.refused_thumbnails:
            raise HubError("This picture must not be shown.")
        if result["id"] in self.failing_thumbnails:
            raise OSError("The download timed out.")
        path = Path(target_folder) / f"{result['id']}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(PNG)
        return path


class FakeAPI:
    api_version = 2
    app_version = "0.5.0"

    def __init__(self, data_dir: Path, kit=KIT):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.kit = kit
        self.playhead_ms = 2000
        self.jobs: list[str] = []
        self.status: list[str] = []
        self.settings: dict = {}
        self.log = logging.getLogger("test.asset-hub")

    def brand_kit(self):
        return deepcopy(self.kit)

    def show_status(self, text):
        self.status.append(text)

    def run_job(self, work, done, failed=None, label=""):
        """Runs the work at once (the tests have no worker thread)."""
        self.jobs.append(label)

        class Cancel:
            def is_set(self):
                return False
        try:
            result = work(Cancel(), lambda text: None)
        except Exception as error:  # The app reports a failed job through failed(message).
            if failed is None:
                raise
            failed(str(error))
            return
        done(result)


# ----------------------------------------------------------------------------- tests
class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="asset-hub-panel-")
        self.root = Path(self.directory.name)
        self.api = FakeAPI(self.root / "data")
        self.hub = FakeHub(self.root / "hub")
        self.panel = panel_module.AssetHubPanel(self.api, self.hub)

    def tearDown(self):
        self.panel.deleteLater()
        self.app.processEvents()
        self.directory.cleanup()

    def items(self) -> list:
        return [self.panel.grid.item(row) for row in range(self.panel.grid.count())]

    def test_a_search_fills_the_grid_with_titles_creators_and_badges(self):
        self.panel.kind_buttons["photo"].setChecked(True)
        self.panel.search("sky")
        self.assertEqual(self.hub.search_calls, [{"query": "sky", "kinds": ["photo"],
                                                  "sources": ["library", "openverse", "freesound"], "limit": 24}])
        self.assertIn("Searching", self.api.jobs)
        items = self.items()
        self.assertEqual([item.text() for item in items],
                         ["Blue sky\nAna\nfree", "Old harbour\nBo\ncredit required", "Door creak\nCy\nNC"])
        self.assertEqual([item.data(panel_module.BADGE_ROLE) for item in items], ["free", "credit required", "NC"])
        self.assertIn("CC BY-SA 4.0 (credit required: Bo, CC BY-SA 4.0, via Wikimedia Commons)",
                      items[1].toolTip())
        self.assertIn("noncommercial use only", items[2].toolTip())
        self.assertEqual(self.panel.current_result()["id"], "p-1", "the first result is chosen")
        self.assertTrue(self.panel.timeline_button.isEnabled())
        self.assertIn("Found 3 results", self.panel.status.text())

    def test_search_needs_words_and_the_chosen_kind_goes_with_it(self):
        self.panel.search("   ")
        self.assertEqual(self.hub.search_calls, [])
        self.assertEqual(self.panel.status.text(), "Type what to look for first.")
        self.panel.kind_buttons["audio"].setChecked(True)
        self.panel.query.setText("creak")
        self.panel.search()
        self.assertEqual(self.hub.search_calls[0]["kinds"], ["audio"])
        self.assertFalse(self.panel.kind_buttons["photo"].isChecked(), "the kind buttons are exclusive")

    def test_thumbnails_set_the_icons_and_a_refused_one_removes_its_item(self):
        self.hub.refused_thumbnails.add("w-2")
        self.hub.failing_thumbnails.add("f-3")
        self.panel.search("harbour")
        self.assertEqual(sorted(ident for ident, _folder in self.hub.thumbnail_calls), ["f-3", "p-1", "w-2"])
        self.assertEqual(self.hub.thumbnail_calls[0][1], self.api.data_dir / "thumbnails")
        items = self.items()
        self.assertEqual([item.text().split("\n")[0] for item in items], ["Blue sky", "Door creak"],
                         "the refused thumbnail took its item out; the failed download kept its item")
        self.assertFalse(items[0].icon().isNull())
        self.assertFalse(items[1].icon().isNull(), "the badge card stays when the download fails")
        self.assertIn("Loading thumbnails", self.api.jobs)

    def test_add_to_timeline_fetches_the_current_result_to_the_timeline(self):
        self.panel.search("sky")
        self.panel.grid.setCurrentRow(1)
        self.panel.add_to_timeline()
        self.assertEqual(self.hub.fetch_calls, [("wikimedia", "w-2", "timeline")])
        self.assertIn("timeline", self.panel.status.text())
        self.assertEqual(self.api.status[-1], self.panel.status.text())
        self.panel.add_to_library()
        self.assertEqual(self.hub.fetch_calls[-1], ("wikimedia", "w-2", "bin"))
        self.assertIn("Media Bin", self.panel.status.text())

    def test_finish_fetches_first_then_passes_the_ops_and_the_animation(self):
        self.panel.search("sky")
        ops = [{"op": "recolor", "color": "#ff8800"}, {"op": "crop", "aspect": "16:9"}]
        self.panel.finish(ops=ops, animate="pop-in")
        self.assertEqual(self.hub.fetch_calls, [("pexels", "p-1", "bin")], "not in the project yet: fetched first")
        self.assertEqual(self.hub.finish_calls, [{"source_id": "src-1", "ops": ops, "animate": "pop-in",
                                                  "start_ms": None, "duration_ms": None}])
        self.assertIn("placed it on the timeline", self.panel.status.text())
        self.panel.finish(ops=[{"op": "remove_background"}], animate="")
        self.assertEqual(len(self.hub.fetch_calls), 1, "the second finish uses the fetched source")
        self.assertEqual(self.hub.finish_calls[-1]["source_id"], "src-1")
        self.assertEqual(self.hub.finish_calls[-1]["animate"], "")
        self.panel.finish(ops=[], animate="")
        self.assertEqual(self.panel.status.text(), "Choose at least one finishing step or an animation.")

    def test_the_finish_dialog_builds_the_ops_from_its_controls(self):
        self.panel.search("sky")
        dialog = self.panel.finish_dialog(self.panel.current_result())
        try:
            self.assertEqual(dialog.colour, "#ffd400", "the Brand Kit's accent is the default recolour")
            self.assertEqual(dialog.ops(self.api.playhead_ms), [])
            self.assertEqual(dialog.animation(), "")
            dialog.recolour.setChecked(True)
            dialog.aspect.setCurrentText("9:16")
            dialog.match.setChecked(True)
            dialog.remove_background.setChecked(True)
            dialog.animate.setCurrentText("ken-burns")
            self.assertEqual(dialog.ops(self.api.playhead_ms),
                             [{"op": "recolor", "color": "#ffd400"}, {"op": "crop", "aspect": "9:16"},
                              {"op": "match_color", "at_ms": 2000}, {"op": "remove_background"}])
            self.assertEqual(dialog.animation(), "ken-burns")
        finally:
            dialog.deleteLater()

    def test_generate_without_image_access_says_placeholder_and_still_generates(self):
        dialog = self.panel.generate_dialog(self.hub.capabilities())
        try:
            self.assertIn("This key cannot make pictures: a placeholder card will be made instead", dialog.note.text())
            dialog.prompt.setPlainText("a calm blue card")
            dialog.size.setCurrentText("9:16")
            self.assertEqual(dialog.values(), ("a calm blue card", "9:16"))
        finally:
            dialog.deleteLater()
        self.panel.generate("a calm blue card", "9:16")
        self.assertEqual(self.hub.generate_calls, [{"prompt": "a calm blue card", "kind": "image", "size": "9:16",
                                                    "to": "bin"}])
        self.assertIn("placeholder card", self.panel.status.text())
        self.assertIn("the key has no image model", self.panel.status.text())
        self.assertEqual(self.api.status[-1], self.panel.status.text())

    def test_generate_with_image_access_has_no_placeholder_note(self):
        self.hub.image_access = True
        dialog = self.panel.generate_dialog(self.hub.capabilities())
        try:
            self.assertNotIn("placeholder", dialog.note.text())
        finally:
            dialog.deleteLater()
        self.panel.generate("a sunrise")
        self.assertEqual(self.hub.generate_calls[0]["size"], "16:9", "the first size is the default")
        self.assertIn("Generated the picture", self.panel.status.text())
        self.panel.generate("   ")
        self.assertEqual(self.panel.status.text(), "Describe the picture first.")

    def test_copy_credits_puts_the_text_on_the_clipboard(self):
        from PySide6.QtWidgets import QApplication
        self.panel.copy_credits()
        self.assertEqual(QApplication.clipboard().text(), self.hub.credit_text)
        self.assertIn("Copied 2 credit lines", self.panel.status.text())
        self.hub.credit_text = ""
        QApplication.clipboard().setText("untouched")
        self.panel.copy_credits()
        self.assertEqual(QApplication.clipboard().text(), "untouched")
        self.assertEqual(self.panel.status.text(), "No asset in this project needs a credit line.")

    def test_source_chips_follow_the_keys(self):
        chips = self.panel.chips
        self.assertTrue(chips["library"].isChecked() and not chips["library"].isEnabled(), "always on")
        self.assertTrue(chips["openverse"].isEnabled() and chips["openverse"].isChecked(), "no key needed")
        self.assertTrue(chips["freesound"].isEnabled() and chips["freesound"].isChecked(), "has a key")
        self.assertFalse(chips["pexels"].isEnabled(), "needs a key it does not have")
        self.assertIn("https://www.pexels.com/api/", chips["pexels"].toolTip())
        chips["openverse"].setChecked(False)
        self.assertEqual(self.panel.chosen_sources(), ["library", "freesound"])

    def test_keys_dialog_saves_through_set_key_and_the_chip_comes_on(self):
        dialog = panel_module.KeysDialog(self.hub.sources(), self.panel)
        try:
            self.assertEqual(sorted(dialog.edits), ["freesound", "pexels"], "one box per source that needs a key")
            self.assertIn("https://www.pexels.com/api/", dialog.edits["pexels"].toolTip())
            dialog.edits["pexels"].setText(" abc123 ")
            self.assertEqual(dialog.values(), {"pexels": "abc123"})
        finally:
            dialog.deleteLater()
        self.panel.edit_keys({"pexels": "abc123", "freesound": ""})
        self.assertEqual(self.hub.keys, {"pexels": "abc123"}, "an empty box keeps the key as it is")
        chip = self.panel.chips["pexels"]
        self.assertTrue(chip.isEnabled() and chip.isChecked())
        self.assertIn("Saved the key for Pexels", self.panel.status.text())
        self.panel.search("sky")
        self.assertIn("pexels", self.hub.search_calls[0]["sources"])

    def test_a_refusal_from_fetch_ends_in_the_status_line_as_its_sentence(self):
        self.hub.fetch_error = "The licence of 'Old harbour' forbids its use inside a video."
        self.panel.search("harbour")
        self.panel.grid.setCurrentRow(1)
        self.panel.add_to_timeline()
        self.assertEqual(self.panel.status.text(), self.hub.fetch_error)
        self.assertEqual(self.api.status[-1], self.hub.fetch_error)
        self.assertNotIn("Traceback", self.panel.status.text())
        self.assertTrue(self.panel.timeline_button.isEnabled(), "the buttons come back after a failure")
        self.assertEqual(self.panel.fetched, {})

    def test_import_from_browser_download_calls_browser_import_with_the_fields(self):
        download = self.root / "star.svg"
        download.write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")
        dialog = panel_module.ImportDialog(str(download), self.panel)
        try:
            dialog.author.setText("Freepik")
            dialog.licence.setText("Flaticon licence")
            dialog.url.setText("https://www.flaticon.com/free-icon/star_1")
            fields = dialog.values()
        finally:
            dialog.deleteLater()
        self.assertEqual(fields["source"], "Flaticon", "the usual source is the default")
        self.panel.import_download(str(download), fields)
        self.assertEqual(self.hub.import_calls, [{"path": str(download), "source": "Flaticon", "author": "Freepik",
                                                  "licence": "Flaticon licence",
                                                  "url": "https://www.flaticon.com/free-icon/star_1"}])
        self.assertIn("Imported 'star' into the library with the credit \"Icon by Freepik on Flaticon\".",
                      self.panel.status.text())

    def test_the_panel_fits_beside_the_inspector(self):
        self.panel.search("sky")
        self.panel.resize(320, 700)
        self.app.processEvents()
        self.assertLessEqual(self.panel.minimumSizeHint().width(), 320)
        self.assertLessEqual(self.panel.grid.minimumSizeHint().width(), 320)


if __name__ == "__main__":
    unittest.main()
