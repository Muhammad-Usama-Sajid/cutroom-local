"""The motion asset library (motion_assets.py, OWNER_REQUESTS 102): the shipped catalog and its content filter,
search for planners, downloads checked against pinned SHA-256s (fake HTTP: no network here), the cache, stock clips
with the owner's own key, files imported by hand, credits for Publishing, and the motion.* commands."""

import hashlib
import io
import json
import os
import tarfile
import tempfile
import unittest
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import motion_assets as ma


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class FakeHttp:
    """Answers from a {url: bytes or dict} map and records every request (url, headers)."""

    def __init__(self, answers=None):
        self.answers = dict(answers or {})
        self.calls = []

    def get(self, url, headers=None, params=None, limit=ma.MAX_FILE_BYTES):
        self.calls.append((url, dict(headers or {}), dict(params or {})))
        if url not in self.answers:
            raise ma.MotionAssetError("No connection to the site (test).")
        answer = self.answers[url]
        return json.dumps(answer).encode("utf-8") if isinstance(answer, (dict, list)) else answer

    def get_json(self, url, headers=None, params=None):
        return json.loads(self.get(url, headers, params))


def record(ident, data=b"", **fields):
    source = ident.split(":", 1)[0]
    base = {"id": ident, "source": source, "name": ident.split(":", 1)[1], "category": "icon", "tags": [],
            "file": f"{ident.split(':', 1)[1]}.json", "format": "lottie", "sha256": sha(data), "size": len(data)}
    return {**base, **fields}


class CatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.assets = ma.load_catalog()["assets"]
        cls.by_id = {item["id"]: item for item in cls.assets}

    def test_the_shipped_catalog_covers_every_category_and_source(self):
        counts = {}
        for item in self.assets:
            counts[item["category"]] = counts.get(item["category"], 0) + 1
        self.assertEqual(set(counts), set(ma.CATEGORIES))
        self.assertGreater(len(self.assets), 15000)
        sources = {item["source"] for item in self.assets}
        for source in ("drift", "useanimations", "tabler", "kenney-particles", "kenney-light", "hyperframes",
                       "material", "phosphor", "lucide", "iconoir", "fluent", "kenney-ui-audio",
                       "kenney-interface-sounds", "kenney-impact-sounds", "kenney-rpg-audio", "kenney-casino-audio",
                       "freesound", "google-fonts"):
            self.assertIn(source, sources)
        self.assertEqual(len(self.by_id), len(self.assets), "Ids are unique")

    def test_every_record_is_complete_and_pinned(self):
        for item in self.assets:
            with self.subTest(item=item["id"]):
                self.assertRegex(item["id"], ma.ID.pattern)
                source = ma.SOURCES[item["source"]]
                self.assertIn(source["kind"], ("files", "archive", "bundled"))
                self.assertTrue(item["file"])
                self.assertIn(item["format"], ma.FORMATS)
                if source["kind"] != "archive":
                    self.assertRegex(item["sha256"], r"^[0-9a-f]{64}$")
                else:
                    self.assertRegex(source["archive"]["sha256"], r"^[0-9a-f]{64}$")
                self.assertTrue(ma.licence_of(item)["licence"])

    def test_the_content_filter_kept_the_catalog_clean(self):
        for item in self.assets:
            name = item["id"].split(":", 1)[1]
            with self.subTest(item=item["id"]):
                if "brand" not in item.get("flags", []):  # "YouTube Kids" stays a brand button, not a person.
                    self.assertEqual(ma.blocked_reason(name), "")
                self.assertFalse(set(ma.tokens(name)) & {"emoji", "meme", "music", "guitar", "christmas",
                                                        "halloween", "tiktok", "facebook", "beer", "casino", "sword",
                                                        "pig", "facepalm", "dice"})
        brands = [item["id"] for item in self.assets if "brand" in item.get("flags", [])]
        self.assertTrue(brands)
        self.assertEqual([ident for ident in brands if not ma.is_brand(ident)], [],
                         "Only YouTube and Instagram buttons, flagged by their own names")
        self.assertNotIn("brand", self.by_id["drift:lower-third-modern-bar"].get("flags", []))

    def test_hyperframes_items_carry_their_licence_and_extra_files(self):
        aurora = self.by_id["hyperframes:aurora"]
        self.assertEqual(aurora["licence"], "Apache-2.0 AND MIT")
        self.assertIn("lib/shaders.iife.js", [path for path, _sha, _size in aurora["extra_files"]])
        self.assertNotIn("hyperframes:lt-clean-bar", self.by_id, "Items that load GSAP stay out")
        self.assertNotIn("hyperframes:x-follow-card", self.by_id, "Brand look-alikes stay out")

    def test_fonts_and_sounds_are_marked(self):
        fonts = [item for item in self.assets if item["category"] == "font"]
        self.assertTrue(fonts)
        self.assertTrue(all("never_verse" in item["flags"] for item in fonts))
        self.assertIn("accent_only", self.by_id["google-fonts:marhey-wght"]["flags"])
        self.assertTrue(all(["OFL.txt"] == [path for path, _s, _n in item["extra_files"]] for item in fonts))
        self.assertIn("borderline", self.by_id["kenney-impact-sounds:impactbell_heavy_000"]["flags"])
        self.assertNotIn("borderline", self.by_id["kenney-rpg-audio:bookflip1"].get("flags", []))
        self.assertNotIn("kenney-rpg-audio:knifeslice", self.by_id)
        self.assertNotIn("kenney-casino-audio:dice-throw-1", self.by_id)
        self.assertGreater(self.by_id["kenney-rpg-audio:bookflip1"]["duration_ms"], 0)
        for item in self.assets:
            if item["source"] == "freesound":
                self.assertEqual(sha((ma.BUNDLED_ROOT / item["file"]).read_bytes()), item["sha256"])

    def test_the_starter_pack_is_in_the_catalog_and_small(self):
        self.assertTrue(set(ma.STARTER_PACK) <= set(self.by_id))
        self.assertTrue(35 <= len(ma.STARTER_PACK) <= 50)
        archives = {self.by_id[i]["source"] for i in ma.STARTER_PACK if ma.SOURCES[self.by_id[i]["source"]]["kind"]
                    == "archive"}
        self.assertEqual(archives, {"tabler"}, "The 15 MB Kenney packs come on demand, not in the starter pack")

    def test_compact_and_expand_round_trip(self):
        for ident in ("tabler:heart", "material:mosque", "kenney-light:cone_a_blur", "drift:circle-iris"):
            item = self.by_id[ident]
            self.assertEqual(ma.expand(ma.compact(item)), item)
        self.assertNotIn("file", ma.compact(self.by_id["tabler:heart"]))


class FilterTests(unittest.TestCase):
    def test_blocked_words(self):
        self.assertEqual(ma.blocked_reason("emoji-laugh"), "an emoji face or a face")
        self.assertEqual(ma.blocked_reason("brand-tiktok"), "a brand logo")
        self.assertEqual(ma.blocked_reason("music-note"), "something musical")
        self.assertEqual(ma.blocked_reason("user-plus"), "a person")
        self.assertEqual(ma.blocked_reason("cat"), "an animal")
        self.assertEqual(ma.blocked_reason("christmas-tree"), "another religion's festival or symbol")
        self.assertEqual(ma.blocked_reason("glass-cocktail"), "alcohol")
        self.assertEqual(ma.blocked_reason("slot", "slot machine"), "gambling")
        self.assertEqual(ma.blocked_reason("swords"), "a weapon")
        self.assertEqual(ma.blocked_reason("lights", ["festive"], "lunar new year lanterns"),
                         "another religion's festival or symbol")

    def test_innocent_words_in_tags_do_not_block(self):
        self.assertEqual(ma.blocked_reason("plus", ["cross", "add"]), "")       # "cross" only in a name.
        self.assertEqual(ma.blocked_reason("list", ["bullet", "items"]), "")
        self.assertEqual(ma.blocked_reason("battery-charging"), "")            # "bat" is a whole word only.
        self.assertEqual(ma.blocked_reason("wallet", ["pocket"]), "")          # Brands: the name only.
        self.assertEqual(ma.blocked_reason("building-mosque"), "")
        self.assertEqual(ma.blocked_reason("heart", ["love"]), "")
        self.assertTrue(ma.is_brand("follow-button-youtube-shorts"))
        self.assertFalse(ma.is_brand("star"))

    def test_refused_sites(self):
        self.assertIn("Lordicon", ma.refused_source("https://cdn.lordicon.com/abc.json"))
        self.assertIn("Restricted", ma.refused_source("https://assets.mixkit.co/videos/1/1.mp4"))
        self.assertIn("Lottie Simple License", ma.refused_source("https://assets.lottiefiles.com/a.json"))
        self.assertEqual(ma.refused_source("https://raw.githubusercontent.com/x/y.json"), "")
        self.assertEqual(ma.aspect_of(1920, 1080), "16:9")
        self.assertEqual(ma.aspect_of(1080, 1920), "9:16")
        self.assertEqual(ma.aspect_of(1400, 246), "wide")
        self.assertEqual(ma.aspect_of(0, 0), "any")


class SearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.library = ma.MotionAssets(None, http=FakeHttp())

    def ids(self, *args, **kwargs):
        return [item["id"] for item in self.library.search(*args, **kwargs)]

    def test_spoken_words_find_their_symbols(self):
        self.assertTrue(any("mosque" in ident for ident in self.ids("namaz", category="icon")))
        self.assertTrue(any("mosque" in ident for ident in self.ids("مسجد")))
        self.assertTrue(any("hourglass" in ident or "clock" in ident for ident in self.ids("sabr")))
        self.assertTrue(all(ident.startswith(("drift:", "hyperframes:")) for ident in
                            self.ids("lower third", category="lower_third")))
        self.assertEqual(self.library.search("heart", category="icon", limit=3)[0]["duration_ms"] > 0, True,
                         "An animated icon comes before a still one")

    def test_brand_and_borderline_only_when_asked(self):
        self.assertFalse([i for i in self.ids("button", limit=100) if "brand" in self.library.entry(i).get(
            "flags", [])])
        self.assertTrue(self.ids("youtube"))
        self.assertEqual(self.ids("bell", category="sfx"), [])
        self.assertTrue(self.ids("bell", category="sfx", include_borderline=True))
        self.assertTrue(self.ids("whoosh", category="sfx"))

    def test_bad_filters_are_explained(self):
        with self.assertRaisesRegex(ma.MotionAssetError, "category is one of"):
            self.library.search("x", category="stickers")
        with self.assertRaisesRegex(ma.MotionAssetError, "aspect is one of"):
            self.library.search("x", aspect="2:1")
        with self.assertRaisesRegex(ma.MotionAssetError, "no motion asset"):
            self.library.entry("tabler:no-such-icon")

    def test_aspect_filter_keeps_any(self):
        hits = self.library.search("wipe", category="transition", aspect="9:16", limit=50)
        self.assertTrue(all(item.get("aspect") in ("9:16", "any") for item in hits))


class FetchTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.data = Path(self.folder.name)

    def test_a_file_is_checked_kept_and_offline_after(self):
        data = b'{"v":"5","fr":30,"ip":0,"op":30,"w":10,"h":10,"layers":[]}'
        item = record("drift:test-pop", data, file="lottie/x/test-pop.json")
        url = ma.SOURCES["drift"]["base"] + "lottie/x/test-pop.json"
        http = FakeHttp({url: data})
        library = ma.MotionAssets(self.data, http=http, catalog=[item])
        answer = library.fetch("drift:test-pop")
        self.assertFalse(answer["cached"])
        self.assertEqual(Path(answer["path"]).read_bytes(), data)
        self.assertEqual((answer["licence"], answer["credit"]), ("CC0-1.0", ""))
        self.assertTrue((self.data / "motion-assets" / "licences" / "drift.txt").is_file())
        again = ma.MotionAssets(self.data, http=FakeHttp(), catalog=[item]).fetch("drift:test-pop")
        self.assertTrue(again["cached"], "The second time needs no network")
        self.assertEqual(len(http.calls), 1)

    def test_a_changed_file_is_refused_and_not_kept(self):
        item = record("drift:test-pop", b"pinned bytes", file="a.json")
        http = FakeHttp({ma.SOURCES["drift"]["base"] + "a.json": b"other bytes"})
        library = ma.MotionAssets(self.data, http=http, catalog=[item])
        with self.assertRaisesRegex(ma.MotionAssetError, "not the pinned one"):
            library.fetch("drift:test-pop")
        self.assertEqual(library.installed(), {})
        self.assertIsNone(library.path_of("drift:test-pop"))

    def test_extra_files_land_beside_the_main_file(self):
        html, script = b"<html>aurora</html>", b"// shaders"
        item = record("hyperframes:aurora", html, file="blocks/aurora/aurora.html", format="html",
                      extra_files=[["lib/shaders.iife.js", sha(script), len(script)]])
        base = ma.SOURCES["hyperframes"]["base"]
        http = FakeHttp({base + "blocks/aurora/aurora.html": html, base + "blocks/aurora/lib/shaders.iife.js": script})
        answer = ma.MotionAssets(self.data, http=http, catalog=[item]).fetch("hyperframes:aurora")
        path = Path(answer["path"])
        self.assertEqual(path.name, "aurora.html")
        self.assertEqual((path.parent / "lib" / "shaders.iife.js").read_bytes(), script)
        bad = FakeHttp({base + "blocks/aurora/aurora.html": html, base + "blocks/aurora/lib/shaders.iife.js": b"x"})
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        with self.assertRaisesRegex(ma.MotionAssetError, "not the pinned"):
            ma.MotionAssets(other.name, http=bad, catalog=[item]).fetch("hyperframes:aurora")

    def test_an_archive_is_downloaded_once_and_checked(self):
        icon, notice = b"<svg>heart</svg>", b"MIT licence text"
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as bundle:
            for name, content in (("package/icons/outline/heart.svg", icon), ("package/LICENSE", notice)):
                info = tarfile.TarInfo(name)
                info.size = len(content)
                bundle.addfile(info, io.BytesIO(content))
        archive = buffer.getvalue()
        spec = {**ma.SOURCES["tabler"], "archive": {"name": "t.tgz", "url": "https://example.test/t.tgz",
                                                    "sha256": sha(archive), "size": len(archive),
                                                    "licence_member": "package/LICENSE"}}
        http = FakeHttp({"https://example.test/t.tgz": archive})
        items = [record("tabler:heart", icon, file="package/icons/outline/heart.svg", format="svg"),
                 record("tabler:star", b"", file="package/icons/outline/star.svg", format="svg", sha256="")]
        with mock.patch.dict(ma.SOURCES, {"tabler": spec}):
            library = ma.MotionAssets(self.data, http=http, catalog=items)
            self.assertEqual(Path(library.fetch("tabler:heart")["path"]).read_bytes(), icon)
            with self.assertRaisesRegex(ma.MotionAssetError, "is not in t.tgz"):
                library.fetch("tabler:star")
        self.assertEqual(len(http.calls), 1, "One archive download serves every icon of the set")
        self.assertIn("MIT licence text", (self.data / "motion-assets" / "licences" / "tabler.txt").read_text())

    def test_a_changed_archive_is_refused(self):
        spec = {**ma.SOURCES["tabler"], "archive": {"name": "t.tgz", "url": "https://example.test/t.tgz",
                                                    "sha256": "0" * 64, "size": 3}}
        with mock.patch.dict(ma.SOURCES, {"tabler": spec}):
            library = ma.MotionAssets(self.data, http=FakeHttp({"https://example.test/t.tgz": b"abc"}),
                                      catalog=[record("tabler:heart", b"x", file="a.svg")])
            with self.assertRaisesRegex(ma.MotionAssetError, "not the pinned one"):
                library.fetch("tabler:heart")
        self.assertFalse((self.data / "motion-assets" / "archives" / "t.tgz").exists())

    def test_kenney_packs_come_through_their_download_link(self):
        png = b"\x89PNG\r\n\x1a\n" + b"\0" * 20
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as bundle:
            bundle.writestr("Transparent/ring_a.png", png)
            bundle.writestr("License.txt", "CC0")
        archive = buffer.getvalue()
        spec = {**ma.SOURCES["kenney-light"], "archive": {**ma.SOURCES["kenney-light"]["archive"],
                                                          "sha256": sha(archive), "size": len(archive)}}
        page, ident = spec["archive"]["kenney_page"], spec["archive"]["kenney_id"]
        signed = "https://kenney.nl/download/abc/def?expires=1"
        http = FakeHttp({page: b"<html>", f"https://kenney.nl/download-link/{ident}": {"url": signed},
                         signed: archive})
        with mock.patch.dict(ma.SOURCES, {"kenney-light": spec}):
            library = ma.MotionAssets(self.data, http=http, catalog=[record(
                "kenney-light:ring_a", png, file="Transparent/ring_a.png", format="png")])
            self.assertEqual(Path(library.fetch("kenney-light:ring_a")["path"]).read_bytes(), png)
        self.assertEqual([call[0] for call in http.calls], [page, f"https://kenney.nl/download-link/{ident}", signed])
        self.assertEqual(http.calls[1][1].get("Referer"), page)

    def test_bundled_and_builtin_assets_need_no_network(self):
        library = ma.MotionAssets(self.data, http=ma.OfflineHttp(), extra=ma.TEST_ASSETS)
        self.assertEqual(Path(library.fetch("freesound:60013")["path"]).suffix, ".mp3")
        self.assertEqual(Path(library.fetch("cutroom:test-glow-dot")["path"]).read_bytes(),
                         ma.TEST_FILES["cutroom:test-glow-dot"])
        with self.assertRaisesRegex(ma.MotionAssetError, "No network here"):
            library.fetch("drift:circle-iris")

    def test_without_a_data_folder_nothing_downloads(self):
        with self.assertRaisesRegex(ma.MotionAssetError, "data folder is not known"):
            ma.MotionAssets(None, http=FakeHttp(), extra=ma.TEST_ASSETS).fetch("cutroom:test-star")

    def test_fetch_many_reports_each_asset(self):
        library = ma.MotionAssets(self.data, http=ma.OfflineHttp(), extra=ma.TEST_ASSETS)
        seen = []
        result = library.fetch_many(["cutroom:test-star", "cutroom:test-glow-dot", "drift:circle-iris"],
                                    progress=lambda done, total, ident: seen.append((done, total)))
        self.assertEqual(result["fetched"], ["cutroom:test-glow-dot", "cutroom:test-star"])
        self.assertIn("drift:circle-iris", result["failed"])
        self.assertGreater(result["bytes"], 0)
        self.assertEqual(sorted(seen), [(1, 3), (2, 3), (3, 3)])
        self.assertEqual(library.fetch_many(["cutroom:test-star"])["cached"], ["cutroom:test-star"])


class StockTests(unittest.TestCase):
    PEXELS = {"videos": [{"id": 77, "url": "https://www.pexels.com/video/calm-sea-77/", "duration": 9,
                          "user": {"name": "Ann Example"},
                          "video_files": [{"link": "https://videos.pexels.com/77-hd.mp4", "width": 1920,
                                           "height": 1080},
                                          {"link": "https://videos.pexels.com/77-4k.mp4", "width": 3840,
                                           "height": 2160}]}]}

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.data = Path(self.folder.name)
        self.http = FakeHttp({"https://api.pexels.com/videos/search": self.PEXELS,
                              "https://videos.pexels.com/77-hd.mp4": b"clip bytes"})

    def test_search_and_fetch_with_the_owners_key(self):
        library = ma.MotionAssets(self.data, http=self.http, catalog=[], keys={"pexels": "KEY"})
        found = library.search_stock("pexels", "calm sea")
        self.assertEqual(found[0]["id"], "pexels:77")
        self.assertEqual(found[0]["download"], "https://videos.pexels.com/77-hd.mp4", "At most 1920 wide")
        self.assertEqual(self.http.calls[0][1], {"Authorization": "KEY"})
        answer = ma.MotionAssets(self.data, http=self.http, catalog=[], keys={"pexels": "KEY"}).fetch("pexels:77")
        self.assertEqual(Path(answer["path"]).read_bytes(), b"clip bytes")
        self.assertEqual(answer["credit"], "Video by Ann Example on Pexels")
        self.assertEqual(answer["page_url"], "https://www.pexels.com/video/calm-sea-77/")
        project = SimpleNamespace(sources=[SimpleNamespace(path=answer["path"]),
                                           SimpleNamespace(path=str(self.data / "elsewhere.mp4"))])
        self.assertEqual(ma.credit_lines(project, self.data), ["Video by Ann Example on Pexels"])

    def test_no_key_no_request(self):
        library = ma.MotionAssets(self.data, http=self.http, catalog=[], keys={"pexels": ""})
        with self.assertRaisesRegex(ma.MotionAssetError, "No Pexels key"):
            library.search_stock("pexels", "sea")
        self.assertEqual(self.http.calls, [])
        with self.assertRaisesRegex(ma.MotionAssetError, "pixabay' or 'pexels"):
            library.search_stock("mixkit", "sea")

    def test_old_answers_expire_and_the_daily_limit_holds(self):
        library = ma.MotionAssets(self.data, http=self.http, catalog=[], keys={"pexels": "KEY"})
        library.search_stock("pexels", "calm sea")
        seen = library._read_json("stock_seen.json")
        seen["results"]["pexels:77"]["seen"] = (datetime.now() - timedelta(hours=25)).isoformat(timespec="seconds")
        library._write_json("stock_seen.json", seen)
        with self.assertRaisesRegex(ma.MotionAssetError, "Search again"):
            library.fetch_stock("pexels:77")
        library.search_stock("pexels", "calm sea")
        with mock.patch.object(ma, "DAILY_STOCK_LIMIT", 0):
            with self.assertRaisesRegex(ma.MotionAssetError, "no mass downloads"):
                library.fetch_stock("pexels:77")


class ImportByHandTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.data = Path(self.folder.name)
        self.file = self.data / "spark.json"
        self.file.write_bytes(ma.TEST_FILES["cutroom:test-glow-dot"])
        self.library = ma.MotionAssets(self.data, http=FakeHttp(), catalog=[])

    def test_the_owners_file_keeps_its_source_licence_and_credit(self):
        answer = self.library.import_by_hand(self.file, "lordicon", url="https://lordicon.com/icons/x")
        self.assertEqual(answer["credit"], "Animated icons by Lordicon.com")
        self.assertEqual(answer["licence"], "Lordicon free licence")
        self.assertEqual(Path(answer["path"]).read_bytes(), self.file.read_bytes())
        again = ma.MotionAssets(self.data, http=FakeHttp(), catalog=[])
        self.assertEqual(again.entry(answer["id"])["by_hand"], "lordicon")
        self.assertEqual([item["id"] for item in again.search("spark")], [answer["id"]])
        project = SimpleNamespace(sources=[SimpleNamespace(path=answer["path"])])
        self.assertEqual(ma.credit_lines(project, self.data), ["Animated icons by Lordicon.com"])

    def test_refusals(self):
        for source, licence, words in (("bbc-remarc", "", "personal, educational"),
                                       ("mixkit", "Mixkit Restricted License", "personal use only"),
                                       ("other", "CC BY-NC 4.0", "non-commercial"),
                                       ("somewhere", "", "Where is the file from")):
            with self.subTest(source=source):
                with self.assertRaisesRegex(ma.MotionAssetError, words):
                    self.library.import_by_hand(self.file, source, licence=licence)
        with self.assertRaisesRegex(ma.MotionAssetError, "emoji face"):
            self.library.import_by_hand(self.file, "lottiefiles", name="emoji laugh")
        text = self.data / "notes.txt"
        text.write_text("x")
        with self.assertRaisesRegex(ma.MotionAssetError, "Choose a file"):
            self.library.import_by_hand(text, "other")
        self.assertEqual(self.library.installed(), {})


class BuilderTests(unittest.TestCase):
    def test_drift_records(self):
        meta = {"id": "callout-arrow", "name": "Callout Arrow", "file": "a.json", "tags": ["arrow", "point"],
                "description": "An arrow.", "width": 600, "height": 400, "duration": 1.2, "playback": "intro-hold",
                "slots": {"primary": "#FFFFFF"}, "textArea": [1, 2, 3, 4],
                "variants": [{"id": "clean", "name": "Clean", "file": "a.json"},
                             {"id": "neon", "name": "Neon", "file": "a--neon.json", "description": "Glowing."}]}
        found = ma.drift_entries({
            "lottie/callouts/callout-arrow": {"meta": meta, "files": {
                "a.json": {"sha256": "1" * 64, "size": 10, "text_layers": 0},
                "a--neon.json": {"sha256": "2" * 64, "size": 11, "text_layers": 1}}},
            "lottie/reactions/emoji-laugh": {"meta": {**meta, "id": "emoji-laugh", "name": "Emoji Laugh"},
                                             "files": {}},
            "lottie/memes/x": {"meta": meta, "files": {}}})
        self.assertEqual([item["id"] for item in found], ["drift:callout-arrow", "drift:callout-arrow--neon"])
        self.assertEqual(found[0]["category"], "arrow")
        self.assertEqual(found[0]["text_slots"], {"text": [1, 2, 3, 4]})
        self.assertEqual(found[1]["flags"], ["text_layer"])
        self.assertEqual(found[0]["duration_ms"], 1200)

    def test_icon_and_sound_records(self):
        found = ma.tabler_entries({"heart": {"category": "Health", "tags": ["love"], "styles": {"outline": {}}},
                                   "brand-tiktok": {"category": "Brand", "styles": {"outline": {}}},
                                   "brand-youtube": {"category": "Brand", "styles": {"outline": {}}},
                                   "cat": {"category": "Animals", "styles": {"outline": {}}}},
                                  {name: {"sha256": "3" * 64, "size": 5} for name in
                                   ("heart", "brand-tiktok", "brand-youtube", "cat")})
        self.assertEqual({item["id"]: item["flags"] for item in found},
                         {"tabler:brand-youtube": ["brand", "icon_svg"], "tabler:heart": ["icon_svg"]})
        icons = ma.icon_set_entries("lucide", ["heart", "user", "arrow-up"], {"heart": ["love"]})
        self.assertEqual([(i["id"], i["category"]) for i in icons], [("lucide:arrow-up", "arrow"),
                                                                     ("lucide:heart", "icon")])
        sounds = ma.kenney_sound_entries("kenney-rpg-audio", {
            name: {"sha256": "4" * 64, "size": 9, "duration_ms": 300}
            for name in ("Audio/bookFlip1.ogg", "Audio/knifeSlice.ogg", "Audio/metalPot1.ogg",
                         "Audio/impactSoft_medium_000.ogg")})
        self.assertEqual({item["id"]: item.get("flags", []) for item in sounds},
                         {"kenney-rpg-audio:bookflip1": [], "kenney-rpg-audio:metalpot1": ["borderline"],
                          "kenney-rpg-audio:impactsoft_medium_000": []})
        self.assertEqual(next(i for i in sounds if i["id"].endswith("bookflip1"))["file"], "Audio/bookFlip1.ogg")

    def test_hyperframes_and_font_records(self):
        item = {"name": "glow-sweep", "type": "hyperframes:component", "title": "Glow sweep", "tags": ["light"],
                "files": [{"path": "glow-sweep.html"}, {"path": "lib/a.js"}], "license": "Apache-2.0 AND MIT",
                "variables": [{"id": "accent", "type": "color", "default": "#ff0000"},
                              {"id": "headline", "type": "string", "role": "content"}]}
        files = {"glow-sweep.html": {"sha256": "5" * 64, "size": 1}, "lib/a.js": {"sha256": "6" * 64, "size": 2}}
        found = ma.hyperframes_entries([
            {"item": item, "files": files, "gsap": False},
            {"item": {**item, "name": "lt-bar"}, "files": files, "gsap": True},
            {"item": {**item, "name": "tiktok-follow"}, "files": files, "gsap": False}])
        self.assertEqual([i["id"] for i in found], ["hyperframes:glow-sweep"])
        self.assertEqual(found[0]["category"], "light_leak")
        self.assertEqual(found[0]["colour_slots"], {"accent": "#ff0000"})
        self.assertEqual(found[0]["text_slots"], {"headline": []})
        self.assertEqual(found[0]["extra_files"], [["lib/a.js", "6" * 64, 2]])
        fonts = ma.font_entries({"ofl/marhey/Marhey[wght].ttf": {"sha256": "7" * 64, "size": 3},
                                 "ofl/marhey/OFL.txt": {"sha256": "8" * 64, "size": 4}})
        self.assertEqual(fonts[0]["flags"], ["accent_only", "never_verse"])
        self.assertEqual(fonts[0]["extra_files"], [["OFL.txt", "8" * 64, 4]])

    def test_ogg_length_and_catalog_file_round_trip(self):
        header = b"OggS" + b"\0" * 24 + b"\x01vorbis" + b"\0" * 5 + (44100).to_bytes(4, "little")
        last = b"OggS\0\0" + (22050).to_bytes(8, "little") + b"\0" * 10
        self.assertEqual(ma.ogg_duration_ms(header + last), 500)
        self.assertEqual(ma.ogg_duration_ms(b"nothing"), 0)
        with tempfile.TemporaryDirectory() as folder:
            items = [dict(ma.TEST_ASSETS[1]), ma.expand({"id": "tabler:heart", "source": "tabler", "name": "Heart",
                                                         "sha256": "9" * 64, "size": 3, "flags": ["icon_svg"]})]
            path = ma.write_catalog(ma.build_catalog(items), Path(folder) / "c.json")
            self.assertEqual(ma.load_catalog(path)["assets"], sorted(items, key=lambda i: i["id"]))
        with self.assertRaisesRegex(ma.MotionAssetError, "Bad catalog record"):
            ma.build_catalog([{"id": "Bad Id", "category": "icon"}])


class CommandTests(unittest.TestCase):
    def test_the_editor_commands(self):
        from project import Editor, Project
        ma.attach(Editor)
        editor = Editor(Project.new("Motion"))
        with tempfile.TemporaryDirectory() as folder:
            editor.motion_asset_library = ma.fixture_library(folder)
            result = editor.motion_assets_search(query="star", limit=5)
            json.dumps(result)
            self.assertTrue(result["hits"])
            self.assertGreater(result["total"], 15000)
            answer = editor.motion_asset_fetch("cutroom:test-star")
            self.assertTrue(Path(answer["path"]).is_file())
            self.assertTrue(editor.motion_asset_fetch("cutroom:test-star")["cached"])
            with self.assertRaisesRegex(ma.MotionAssetError, "looks like"):
                editor.motion_asset_fetch("not an id")
            self.assertIn("No Pexels key", editor.motion_assets_search(query="sea", online=True)["note"])
            editor.motion_asset_library = None

    def test_the_library_follows_the_data_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.object(ma, "DATA_DIR", Path(folder)), mock.patch.dict(ma._SHARED, clear=True):
                library = ma.library_of(SimpleNamespace(motion_asset_library=None))
                self.assertEqual(library.root, Path(folder) / "motion-assets")
                self.assertIs(ma.library_of(SimpleNamespace(motion_asset_library=None)), library)
        with tempfile.TemporaryDirectory() as folder:  # A headless run: the template library shows the data folder.
            editor = SimpleNamespace(motion_asset_library=None,
                                     template_store=SimpleNamespace(root=Path(folder) / "templates"))
            with mock.patch.object(ma, "data_dir", lambda: None), mock.patch.dict(ma._SHARED, clear=True):
                library = ma.library_of(editor)
                self.assertEqual(library.root, Path(folder) / "motion-assets")
                self.assertTrue(Path(library.fetch("cutroom:test-star")["path"]).is_file())
                self.assertEqual([i["id"] for i in library.search("star", limit=100) if i["source"] == "cutroom"],
                                 [], "Test assets stay out of searches")
                self.assertTrue(library.search("star", source="cutroom"))


if __name__ == "__main__":
    unittest.main()
