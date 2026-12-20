"""style_library: the Style Library's cards, the menu for Claude, the saved prompts and the offline asset cache
(decision 84). Every style here is a tiny fixture written by the test in a temp folder - never the owner's files -
and every download is a fake fetch."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

import engines
import style_library

PAGE_FONTS = ('<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Anton&family=Inter:wght@400;800'
              '&family=Instrument+Serif:ital@0;1&display=block">')
PAGE_THREE = '<script src="https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js"></script>'


def write_style(root: Path, key: str, card: dict | str | None, *, reference: str = "<canvas id=stage></canvas>",
                prompts: dict | None = None) -> Path:
    folder = root / key
    folder.mkdir(parents=True)
    if card is not None:
        text = card if isinstance(card, str) else json.dumps(card)
        (folder / "style-card.json").write_text(text, encoding="utf-8")
    if reference is not None:
        (folder / "reference-source.html").write_text(reference, encoding="utf-8")
    for name, text in (prompts or {}).items():
        (folder / name).write_text(text, encoding="utf-8")
    return folder


def card(style_id: str, num: str, name: str, **extra) -> dict:
    data = {"id": style_id, "num": num, "name": name, "family": "Edit Overlay", "look": f"The {name} look. More.",
            "how": "How it explains.", "fonts": "Anton, Inter", "sizes": "76 px or more",
            "sheet": ["Rule one.", "Rule two."], "sound": ["Bed: none."]}
    data.update(extra)
    return data


class StyleLibraryTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="cutroom-styles-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.library = self.root / "library"
        write_style(self.library, "48-punch", card("punch", "48", "Punch Test", canvas="720x1280", footage=True),
                    reference="<html>" + PAGE_FONTS + "<canvas id=stage></canvas></html>",
                    prompts={"prompt-voiceover-build-directly.txt": "VOICEOVER PROMPT",
                             "prompt-topic-storyboard-first.txt": "TOPIC STORYBOARD",
                             "prompt-clone-from-screenshot.txt": "CLONE"})
        write_style(self.library, "06-canvas", card("warm", "06", "Warm Test",
                                                    sheet=["Built for my own footage (A-roll): the speaker leads."]))
        write_style(self.library, "11-boxes", card("boxes", "11", "Box World", canvas="720x1280", three=True,
                                                   family="3D"), reference="<html>" + PAGE_THREE + "</html>")
        write_style(self.library, "90-broken", "{ not json")
        write_style(self.library, "91-nameless", {"id": "nameless", "num": "91"})
        write_style(self.library, "92-noref", card("noref", "92", "No Reference"), reference=None)
        (self.library / "notes").mkdir()  # A folder without a card is not a style and is not reported.

    # -- the cards
    def test_cards_load_and_bad_cards_are_skipped_with_a_log_line(self):
        with self.assertLogs("cutroom", level="WARNING") as logged:
            styles = style_library.load_styles(self.library)
        self.assertEqual([item.key for item in styles], ["06-canvas", "11-boxes", "48-punch"])
        text = "\n".join(logged.output)
        for key in ("90-broken", "91-nameless", "92-noref"):
            self.assertIn(key, text)
        punch = styles[2]
        self.assertEqual((punch.id, punch.num, punch.name, punch.family), ("punch", "48", "Punch Test",
                                                                          "Edit Overlay"))
        self.assertEqual((punch.width, punch.height, punch.tall, punch.footage, punch.three),
                         (720, 1280, True, True, False))
        self.assertEqual(punch.sheet, ["Rule one.", "Rule two."])
        self.assertEqual(punch.sound, ["Bed: none."])
        self.assertEqual(punch.folder, self.library / "48-punch")
        warm = styles[0]
        self.assertEqual((warm.width, warm.height), (1280, 720))  # No "canvas": the 16:9 default.
        self.assertTrue(warm.footage)  # His A-roll named in the sheet: drawn over his footage.
        self.assertTrue(styles[1].three)

    def test_a_missing_folder_gives_no_styles_and_no_crash(self):
        with self.assertLogs("cutroom", level="WARNING"):
            self.assertEqual(style_library.load_styles(self.root / "missing"), [])

    def test_find_style_by_id_folder_number_or_name(self):
        with self.assertLogs("cutroom", level="WARNING"):
            styles = style_library.load_styles(self.library)
        for wanted in ("punch", "48-punch", "48", "punch test", "Punch-Test"):
            self.assertEqual(style_library.find_style(wanted, styles).key, "48-punch", wanted)
        self.assertEqual(style_library.find_style("6", styles).key, "06-canvas")
        self.assertIsNone(style_library.find_style("nothing", styles))
        self.assertIsNone(style_library.find_style("", styles))

    def test_menu_lines_are_one_plain_line_per_style(self):
        with self.assertLogs("cutroom", level="WARNING"):
            styles = style_library.load_styles(self.library)
        lines = style_library.menu_lines(styles)
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[2], "48-punch | Punch Test | Edit Overlay | 720x1280 tall | over his footage | "
                                   "The Punch Test look.")
        self.assertIn("1280x720 wide | over his footage", lines[0])
        self.assertIn("full-screen graphics, 3D", lines[1])
        self.assertTrue(all("\n" not in line for line in lines))

    # -- the saved files, read at run time
    def test_prompt_variants_and_the_reference_are_read_from_the_folder(self):
        punch = style_library.load_card(self.library / "48-punch")
        self.assertEqual(style_library.prompt_text(punch), "VOICEOVER PROMPT")
        self.assertEqual(style_library.prompt_text(punch, "topic-storyboard"), "TOPIC STORYBOARD")
        self.assertEqual(style_library.prompt_text(punch, "Clone"), "CLONE")
        with self.assertRaisesRegex(style_library.StyleError, "no prompt called 'sideways'"):
            style_library.prompt_text(punch, "sideways")
        with self.assertRaisesRegex(style_library.StyleError, "topic prompt of Punch Test cannot be read"):
            style_library.prompt_text(punch, "topic")
        self.assertIn("<canvas id=stage>", style_library.reference_text(punch))
        (self.library / "48-punch" / "reference-source.html").write_text("CHANGED", encoding="utf-8")
        self.assertEqual(style_library.reference_text(punch), "CHANGED")  # Read when asked, never kept.

    # -- the folders
    def test_library_folder_setting_then_environment_then_default(self):
        other = self.root / "other"
        other.mkdir()
        with mock.patch.object(style_library, "DEFAULT_LIBRARY", self.library):
            self.assertEqual(style_library.library_folder({"style_library_folder": str(other)}, {}), other)
            self.assertEqual(style_library.library_folder({}, {"CUTROOM_STYLE_LIBRARY": str(other)}), other)
            self.assertEqual(style_library.library_folder({}, {}), self.library)
            # A setting that points nowhere falls through to the next.
            self.assertEqual(style_library.library_folder({"style_library_folder": str(self.root / "gone")}, {}),
                             self.library)
        with mock.patch.object(style_library, "DEFAULT_LIBRARY", self.root / "gone"):
            self.assertIsNone(style_library.library_folder({}, {}))

    def test_library_folders_add_cutroom_own_styles_once(self):
        own = self.root / "own"
        own.mkdir()
        with mock.patch.object(style_library, "DEFAULT_LIBRARY", self.library), \
                mock.patch.object(style_library, "OWN_STYLES", own):
            self.assertEqual(style_library.library_folders({}, {}), [self.library, own])
        with mock.patch.object(style_library, "DEFAULT_LIBRARY", own), \
                mock.patch.object(style_library, "OWN_STYLES", own):
            self.assertEqual(style_library.library_folders({}, {}), [own])

    def test_the_setting_is_saved_in_the_data_folder(self):
        data = self.root / "data"
        with mock.patch.dict(style_library._DATA, {"dir": data}):
            style_library.save_settings({"style_library_folder": str(self.library)})
            self.assertEqual(style_library.load_settings()["style_library_folder"], str(self.library))
            with mock.patch.object(style_library, "DEFAULT_LIBRARY", self.root / "gone"):
                self.assertEqual(style_library.library_folder(None, {}), self.library)

    # -- the fonts a page loads
    def test_fonts_for_reads_the_google_fonts_addresses(self):
        punch = style_library.load_card(self.library / "48-punch")
        self.assertEqual(style_library.fonts_for(punch), ["Anton", "Instrument Serif", "Inter"])
        wanted = style_library.font_requests(PAGE_FONTS)
        self.assertEqual(wanted["Inter"], {(0, 400), (0, 800)})
        self.assertEqual(wanted["Instrument Serif"], {(0, 400), (1, 400)})
        self.assertEqual(wanted["Anton"], {(0, 400)})
        queries = style_library.font_queries("Instrument Serif", wanted["Instrument Serif"])
        self.assertEqual(queries, [
            "https://fonts.googleapis.com/css2?family=Instrument+Serif:ital,wght@0,400;1,400&display=block",
            "https://fonts.googleapis.com/css2?family=Instrument+Serif:ital@0;1&display=block",
            "https://fonts.googleapis.com/css2?family=Instrument+Serif&display=block"])
        self.assertEqual(style_library.font_query("Inter", {(0, 800), (0, 400)}),
                         "https://fonts.googleapis.com/css2?family=Inter:wght@400;800&display=block")


class FakeInternet:
    """Answers like Google Fonts, GitHub and cdnjs; counts every request; some addresses fail."""

    def __init__(self, failing=()):
        self.requests: list[str] = []
        self.failing = set(failing)

    def __call__(self, url, headers=None):
        self.requests.append(url)
        if any(part in url for part in self.failing):
            raise OSError("no answer")
        if url.startswith("https://fonts.googleapis.com/css2"):
            family = url.split("family=")[1].split(":")[0].split("&")[0].replace("+", " ")
            slug = family.lower().replace(" ", "")
            if ":ital,wght@" in url and family == "Instrument Serif":
                raise OSError("HTTP Error 400")  # One weight only: Google refuses a weight list.
            faces = [("normal", "400", f"https://fonts.gstatic.com/s/{slug}/v1/{slug}-regular.ttf")]
            if "800" in url:
                faces.append(("normal", "800", f"https://fonts.gstatic.com/s/{slug}/v1/{slug}-heavy.ttf"))
            if "ital" in url:
                faces.append(("italic", "400", f"https://fonts.gstatic.com/s/{slug}/v1/{slug}-italic.ttf"))
            return "\n".join(f"@font-face {{\n  font-family: '{family}';\n  font-style: {style};\n  font-weight: "
                             f"{weight};\n  src: url({src}) format('truetype');\n}}"
                             for style, weight, src in faces).encode()
        if url.startswith("https://fonts.gstatic.com/"):
            return b"FONT:" + url.encode()
        if url.endswith("/OFL.txt"):
            return b"SIL Open Font License 1.1 for " + url.encode()
        if url == style_library.THREE_URL:
            return b"// threejs.org/license\nvar THREE={REVISION:'128'};"
        if url == style_library.THREE_LICENCE_URL:
            return b"The MIT License"
        raise OSError(f"HTTP Error 404 for {url}")


class AssetCacheTest(unittest.TestCase):
    def setUp(self):
        self.data = Path(tempfile.mkdtemp(prefix="cutroom-story-assets-"))
        self.addCleanup(shutil.rmtree, self.data, True)
        self.fonts = style_library.font_requests(PAGE_FONTS)

    def test_fetch_keeps_fonts_three_licences_and_checksums(self):
        internet = FakeInternet()
        manifest = style_library.fetch_assets(self.data, fonts=self.fonts, fetch=internet)
        self.assertEqual(manifest["problems"], [])
        assets = self.data / "story_assets"
        self.assertEqual(sorted(manifest["fonts"]), ["Anton", "Instrument Serif", "Inter"])
        inter = manifest["fonts"]["Inter"]
        self.assertEqual(sorted(face["weight"] for face in inter["faces"]), ["400", "800"])
        for face in inter["faces"]:
            data = (assets / "fonts" / face["file"]).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), face["sha256"])
            self.assertEqual(data, b"FONT:" + face["source"].encode())
        self.assertEqual(inter["licence"]["licence"], "OFL-1.1")
        self.assertTrue((assets / "licences" / inter["licence"]["file"]).is_file())
        serif = manifest["fonts"]["Instrument Serif"]  # The weight list was refused; the italics address worked.
        self.assertEqual(serif["query"], "https://fonts.googleapis.com/css2?family=Instrument+Serif:ital@0;1"
                                         "&display=block")
        self.assertEqual(sorted(face["style"] for face in serif["faces"]), ["italic", "normal"])
        three = manifest["three"]
        self.assertEqual((three["version"], three["licence"]["licence"]), ("r128", "MIT"))
        self.assertEqual(hashlib.sha256((assets / "three" / "three.min.js").read_bytes()).hexdigest(),
                         three["sha256"])
        self.assertTrue((assets / "licences" / "three-LICENSE.txt").is_file())
        written = json.loads((assets / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(written["three"]["sha256"], three["sha256"])

        # The second time nothing is downloaded: every file is there with its checksum.
        again = FakeInternet()
        style_library.fetch_assets(self.data, fonts=self.fonts, fetch=again)
        self.assertEqual(again.requests, [])
        # A damaged file is fetched again.
        (assets / "fonts" / inter["faces"][0]["file"]).write_bytes(b"damaged")
        style_library.fetch_assets(self.data, fonts=self.fonts, fetch=again)
        self.assertTrue(any("family=Inter" in url for url in again.requests))
        self.assertFalse(any("family=Anton" in url for url in again.requests))

    def test_a_family_that_fails_is_reported_and_the_rest_kept(self):
        manifest = style_library.fetch_assets(self.data, fonts=self.fonts, fetch=FakeInternet(failing=["Anton"]),
                                              three=False)
        self.assertEqual(sorted(manifest["fonts"]), ["Instrument Serif", "Inter"])
        self.assertEqual(len(manifest["problems"]), 1)
        self.assertIn("The font Anton could not be downloaded", manifest["problems"][0])
        self.assertNotIn("three", manifest)

    def test_a_font_without_a_licence_is_not_kept(self):
        manifest = style_library.fetch_assets(self.data, fonts={"Anton": {(0, 400)}}, three=False,
                                              fetch=FakeInternet(failing=["/OFL.txt"]))
        self.assertNotIn("Anton", manifest["fonts"])
        self.assertIn("licence file could not be found", manifest["problems"][0])

    def test_no_data_folder_no_fetch(self):
        internet = FakeInternet()
        with mock.patch.dict(style_library._DATA, {"dir": None}), \
                mock.patch.dict(os.environ, {"CUTROOM_DATA_DIR": ""}), \
                mock.patch.dict(engines.WINDOW, {"data_dir": None}):
            with self.assertRaisesRegex(style_library.StyleError, "data folder"):
                style_library.fetch_assets(fetch=internet)
        self.assertEqual(internet.requests, [])

    def test_the_renderer_serves_local_files_for_the_internet_addresses(self):
        assets = self.data / "story_assets"
        page = "<html>" + PAGE_FONTS + PAGE_THREE + "</html>"
        rows = style_library.rewrite_list(page, assets)
        self.assertEqual([row[1] for row in rows], ["MISSING: Anton, Instrument Serif, Inter",
                                                    "MISSING: Three.js r128"])
        style_library.fetch_assets(self.data, fonts=self.fonts, fetch=FakeInternet())
        rows = style_library.rewrite_list(page, assets)
        self.assertEqual(rows[0][0], "https://fonts.googleapis.com/css2?family=Anton&family=Inter:wght@400;800"
                                     "&family=Instrument+Serif:ital@0;1&display=block")
        self.assertEqual(rows[0][1], "local fonts: Anton, Instrument Serif, Inter")
        self.assertEqual(rows[1], (style_library.THREE_URL, "local Three.js r128"))
        css = style_library.font_css(assets)
        self.assertEqual(sorted(css), ["Anton", "Instrument Serif", "Inter"])
        self.assertIn("font-family: 'Inter'; font-style: normal; font-weight: 800; font-display: block; "
                      "src: url(http://cutroom.story/assets/fonts/", css["Inter"])
        self.assertIn("format('truetype')", css["Inter"])
        self.assertNotIn("fonts.gstatic.com", "".join(css.values()))
        routes = style_library.asset_routes(assets)
        self.assertEqual(routes, {"three.js/r128/three.min.js": str(assets / "three" / "three.min.js")})
        self.assertTrue(style_library.THREE_URL.endswith(next(iter(routes))))

    def test_cutroom_own_urdu_font_is_served_like_the_others_with_no_download(self):
        """Noto Nastaliq Urdu (resources/fonts, OFL) goes into the story assets once, so a page only names the
        family and the renderer serves the file (no 0.9 MB copy inside each page)."""
        assets = self.data / "story_assets"
        family = "Noto Nastaliq Urdu"
        self.assertEqual(style_library.font_css(assets), {})
        with mock.patch.object(style_library, "_default_fetch", side_effect=AssertionError("no download")):
            self.assertTrue(style_library.use_bundled_font(family, assets))
        css = style_library.font_css(assets)
        self.assertEqual(sorted(css), [family])
        self.assertIn("font-weight: 400 700; font-display: block; src: url(http://cutroom.story/assets/fonts/"
                      "notonastaliqurdu-cutroom.ttf) format('truetype')", css[family])
        original = style_library.FONTS_DIR / "NotoNastaliqUrdu" / "NotoNastaliqUrdu[wght].ttf"
        served = assets / "fonts" / "notonastaliqurdu-cutroom.ttf"
        self.assertEqual(served.read_bytes(), original.read_bytes())
        record = style_library.load_manifest(assets)["fonts"][family]
        self.assertTrue(record["bundled"])
        self.assertEqual(record["faces"][0]["sha256"], hashlib.sha256(original.read_bytes()).hexdigest())
        self.assertEqual(record["licence"]["licence"], "OFL-1.1")
        self.assertTrue((assets / "licences" / record["licence"]["file"]).is_file())
        page = ('<link href="https://fonts.googleapis.com/css2?family=Noto+Nastaliq+Urdu:wght@400..700&display=block"'
                ' rel="stylesheet">')
        self.assertEqual(style_library.rewrite_list(page, assets)[0][1], "local fonts: Noto Nastaliq Urdu")
        stamp = served.stat().st_mtime_ns
        self.assertTrue(style_library.use_bundled_font(family, assets))  # Kept: not written again
        self.assertEqual(served.stat().st_mtime_ns, stamp)
        served.write_bytes(b"damaged")
        self.assertTrue(style_library.use_bundled_font(family, assets))  # A damaged copy is put right
        self.assertEqual(served.read_bytes(), original.read_bytes())

    def test_a_downloaded_family_is_kept_and_other_families_are_not_bundled(self):
        assets = self.data / "story_assets"
        style_library.fetch_assets(self.data, fonts={"Anton": {(0, 400)}}, three=False, fetch=FakeInternet())
        before = style_library.load_manifest(assets)["fonts"]["Anton"]
        self.assertFalse(style_library.use_bundled_font("Anton", assets))
        self.assertEqual(style_library.load_manifest(assets)["fonts"]["Anton"], before)
        self.assertTrue(style_library.use_bundled_font("Noto Nastaliq Urdu", assets))
        self.assertEqual(sorted(style_library.font_css(assets)), ["Anton", "Noto Nastaliq Urdu"])
        with mock.patch.dict(style_library._DATA, {"dir": None}), \
                mock.patch.dict(os.environ, {"CUTROOM_DATA_DIR": ""}), \
                mock.patch.dict(engines.WINDOW, {"data_dir": None}):
            self.assertFalse(style_library.use_bundled_font("Noto Nastaliq Urdu"))


if __name__ == "__main__":
    unittest.main()
