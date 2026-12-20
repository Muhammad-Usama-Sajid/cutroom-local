"""The online sources from canned answers (no network): each parser's result shape, licence and credit, the
safe-search parameters, the key refusals, the licence name table, and the Transport's limits and error sentences
with a patched urlopen.

The canned JSON follows each API as documented in November 2026 (Pexels v1, Unsplash v1, Pixabay, Openverse v1,
MediaWiki imageinfo with extmetadata, Iconify search, Freesound apiv2, Poly Haven); the owner re-checks the APIs
before selling (README).
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import urllib.error

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PACKAGE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = PACKAGE_DIR.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def load_module(name: str):
    full = f"cutroom_extension_asset_hub.{name}"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, PACKAGE_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


sources = load_module("sources")
HubError = sources.HubError

# ----------------------------------------------------------------------------- canned answers
PEXELS_IMAGES = "https://images.pexels.com/photos"
PEXELS_PHOTOS = {"page": 1, "per_page": 2, "total_results": 2, "photos": [
    {"id": 1181244, "width": 4000, "height": 6000, "url": "https://www.pexels.com/photo/city-at-night-1181244/",
     "photographer": "Aleksandar Pasaric", "photographer_url": "https://www.pexels.com/@apasaric",
     "photographer_id": 302476, "avg_color": "#2B2B30", "alt": "City skyline at night",
     "src": {"original": f"{PEXELS_IMAGES}/1181244/pexels-photo-1181244.jpeg",
             "large2x": f"{PEXELS_IMAGES}/1181244/pexels-photo-1181244.jpeg?w=1880",
             "large": f"{PEXELS_IMAGES}/1181244/pexels-photo-1181244.jpeg?w=940",
             "medium": f"{PEXELS_IMAGES}/1181244/pexels-photo-1181244.jpeg?h=350",
             "small": f"{PEXELS_IMAGES}/1181244/pexels-photo-1181244.jpeg?h=130",
             "tiny": f"{PEXELS_IMAGES}/1181244/pexels-photo-1181244.jpeg?h=200&w=280"}},
    {"id": 2, "width": 1600, "height": 900, "url": "https://www.pexels.com/photo/2/", "photographer": "B",
     "alt": "", "src": {"original": f"{PEXELS_IMAGES}/2/pexels-photo-2.png",
                        "medium": f"{PEXELS_IMAGES}/2/pexels-photo-2.png?h=350"}}]}
PEXELS_VIDEOS = {"page": 1, "per_page": 1, "total_results": 1, "videos": [
    {"id": 3571264, "width": 3840, "height": 2160, "duration": 33,
     "url": "https://www.pexels.com/video/drone-view-of-a-forest-3571264/",
     "image": "https://images.pexels.com/videos/3571264/free-video-3571264.jpg?w=630",
     "user": {"id": 1437723, "name": "Enrique Hoyos", "url": "https://www.pexels.com/@enrique"},
     "video_files": [
         {"id": 9326361, "quality": "uhd", "file_type": "video/mp4", "width": 3840, "height": 2160,
          "link": "https://player.vimeo.com/external/357274789.hd.mp4?s=uhd"},
         {"id": 9326362, "quality": "hd", "file_type": "video/mp4", "width": 1920, "height": 1080,
          "link": "https://player.vimeo.com/external/357274789.hd.mp4?s=hd"},
         {"id": 9326363, "quality": "sd", "file_type": "video/mp4", "width": 640, "height": 360,
          "link": "https://player.vimeo.com/external/357274789.sd.mp4?s=sd"}]}]}
UNSPLASH_PHOTOS = {"total": 1, "total_pages": 1, "results": [
    {"id": "Dwu85P9SOIk", "width": 2448, "height": 3264, "description": "A man drinking a coffee.",
     "alt_description": "man holding cup",
     "urls": {"raw": "https://images.unsplash.com/photo-1?ixid=raw",
              "full": "https://images.unsplash.com/photo-1?q=85&fm=jpg",
              "regular": "https://images.unsplash.com/photo-1?w=1080",
              "small": "https://images.unsplash.com/photo-1?w=400",
              "thumb": "https://images.unsplash.com/photo-1?w=200"},
     "links": {"self": "https://api.unsplash.com/photos/Dwu85P9SOIk",
               "html": "https://unsplash.com/photos/Dwu85P9SOIk",
               "download": "https://unsplash.com/photos/Dwu85P9SOIk/download",
               "download_location": "https://api.unsplash.com/photos/Dwu85P9SOIk/download?ixid=abc"},
     "user": {"id": "QPxL2MGqfrw", "username": "exampleuser", "name": "Joe Example",
              "links": {"html": "https://unsplash.com/@exampleuser"}}}]}
PIXABAY_IMAGES = {"total": 1, "totalHits": 1, "hits": [
    {"id": 195893, "pageURL": "https://pixabay.com/photos/blossom-bloom-flower-195893/", "type": "photo",
     "tags": "blossom, bloom, flower",
     "previewURL": "https://cdn.pixabay.com/photo/2013/10/15/09/12/flower-195893_150.jpg",
     "webformatURL": "https://pixabay.com/get/35bbf209e13e39d2_640.jpg",
     "largeImageURL": "https://pixabay.com/get/ed6a99fd0a2c2d1a_1280.jpg", "imageWidth": 4000,
     "imageHeight": 2250, "user": "Josch13", "user_id": 48777}]}
PIXABAY_CDN = "https://cdn.pixabay.com/video/2015/08/08"
PIXABAY_VIDEOS = {"total": 1, "totalHits": 1, "hits": [
    {"id": 125, "pageURL": "https://pixabay.com/videos/id-125/", "type": "film", "tags": "flowers, yellow, blossom",
     "duration": 12,
     "videos": {"large": {"url": f"{PIXABAY_CDN}/125-135736646_large.mp4", "width": 1920, "height": 1080,
                          "size": 6615235, "thumbnail": f"{PIXABAY_CDN}/125-135736646_large.jpg"},
                "medium": {"url": f"{PIXABAY_CDN}/125-135736646_medium.mp4", "width": 1280, "height": 720,
                           "size": 3562083, "thumbnail": f"{PIXABAY_CDN}/125-135736646_medium.jpg"}},
     "user": "Coverr-Free-Footage", "user_id": 1281706}]}
OPENVERSE_IMAGES = {"result_count": 2, "page_count": 1, "page_size": 20, "page": 1, "results": [
    {"id": "5c5a8ec4-0c59-4d6d-9a3f-0b5d7a8e1234", "title": "Old lighthouse",
     "indexed_on": "2021-01-01T00:00:00Z", "foreign_landing_url": "https://www.flickr.com/photos/someone/123/",
     "url": "https://live.staticflickr.com/123_o.jpg", "creator": "someone",
     "creator_url": "https://www.flickr.com/photos/someone/", "license": "by-nd", "license_version": "2.0",
     "license_url": "https://creativecommons.org/licenses/by-nd/2.0/", "provider": "flickr", "source": "flickr",
     "category": "photograph", "filesize": 123456, "filetype": "jpg", "tags": [{"name": "lighthouse"}],
     "attribution": "\"Old lighthouse\" by someone is licensed under CC BY-ND 2.0.", "mature": False,
     "height": 768, "width": 1024,
     "thumbnail": "https://api.openverse.org/v1/images/5c5a8ec4-0c59-4d6d-9a3f-0b5d7a8e1234/thumb/"},
    {"id": "a1b2c3d4-0000-4000-8000-000000000001", "title": "Harbour",
     "foreign_landing_url": "https://example.org/h", "url": "https://upload.example.org/harbour.png",
     "creator": "", "license": "cc0", "license_version": "1.0",
     "license_url": "https://creativecommons.org/publicdomain/zero/1.0/", "category": "photograph",
     "filetype": "png", "height": 600, "width": 800,
     "thumbnail": "https://api.openverse.org/v1/images/a1b2c3d4/thumb/"}]}
OPENVERSE_AUDIO = {"result_count": 1, "results": [
    {"id": "7d1f5a2e-1111-4111-8111-000000000002", "title": "Rain on a tin roof",
     "foreign_landing_url": "https://freesound.org/s/1/", "url": "https://cdn.example.org/rain.mp3",
     "creator": "weatherguy", "license": "by", "license_version": "4.0",
     "license_url": "https://creativecommons.org/licenses/by/4.0/", "duration": 42500, "filetype": "mp3",
     "thumbnail": "https://api.openverse.org/v1/audio/7d1f5a2e/thumb/"}]}
COMMONS = "https://upload.wikimedia.org/wikipedia/commons"
WIKIMEDIA = {"batchcomplete": "", "query": {"pages": {
    "9876": {"pageid": 9876, "ns": 6, "title": "File:Berlin Alexanderplatz 1964.jpg", "index": 2, "imageinfo": [
        {"url": f"{COMMONS}/1/1a/Berlin_Alexanderplatz_1964.jpg",
         "descriptionurl": "https://commons.wikimedia.org/wiki/File:Berlin_Alexanderplatz_1964.jpg",
         "thumburl": f"{COMMONS}/thumb/1/1a/Berlin_Alexanderplatz_1964.jpg/400px-x.jpg",
         "width": 2000, "height": 1300, "mime": "image/jpeg",
         "extmetadata": {"LicenseShortName": {"value": "CC BY-SA 4.0", "source": "commons-desc-page"},
                         "Artist": {"value": "<a href=\"https://commons.wikimedia.org/wiki/User:Anna\">"
                                             "Anna Schmidt</a>", "source": "commons-desc-page"},
                         "Credit": {"value": "Own work", "source": "commons-desc-page"},
                         "LicenseUrl": {"value": "https://creativecommons.org/licenses/by-sa/4.0",
                                        "source": "commons-desc-page"},
                         "ImageDescription": {"value": "Alexanderplatz in 1964", "source": "commons-desc-page"}}}]},
    "1234": {"pageid": 1234, "ns": 6, "title": "File:Coat of arms.svg", "index": 1, "imageinfo": [
        {"url": f"{COMMONS}/c/cc/Coat_of_arms.svg", "mime": "image/svg+xml", "width": 500, "height": 500,
         "extmetadata": {"LicenseShortName": {"value": "Public domain"}}}]},
    "5555": {"pageid": 5555, "ns": 6, "title": "File:Old map.png", "index": 3, "imageinfo": [
        {"url": f"{COMMONS}/o/om/Old_map.png", "mime": "image/png",
         "thumburl": "https://upload.wikimedia.org/thumb/Old_map.png/400px-Old_map.png",
         "descriptionurl": "https://commons.wikimedia.org/wiki/File:Old_map.png", "width": 3000, "height": 2000,
         "extmetadata": {"LicenseShortName": {"value": "Public domain"}, "Artist": {"value": "Unknown"},
                         "LicenseUrl": {"value": "https://creativecommons.org/publicdomain/mark/1.0/"}}}]}}}}
ICONIFY = {"icons": ["mdi:home", "ph:house", "fa6-solid:house"], "total": 3, "limit": 64, "start": 0,
           "collections": {
    "mdi": {"name": "Material Design Icons", "total": 7447,
            "author": {"name": "Pictogrammers", "url": "https://github.com/Templarian/MaterialDesign"},
            "license": {"title": "Apache 2.0", "spdx": "Apache-2.0",
                        "url": "https://github.com/Templarian/MaterialDesign/blob/master/LICENSE"},
            "samples": ["account", "home"], "height": 24, "category": "General", "palette": False},
    "ph": {"name": "Phosphor", "total": 9072,
           "author": {"name": "Phosphor Icons", "url": "https://github.com/phosphor-icons/core"},
           "license": {"title": "MIT", "spdx": "MIT",
                       "url": "https://github.com/phosphor-icons/core/blob/main/LICENSE"},
           "samples": ["house"], "height": 24, "category": "General", "palette": False},
    "fa6-solid": {"name": "Font Awesome Solid", "total": 1402,
                  "author": {"name": "Dave Gandy", "url": "https://github.com/FortAwesome/Font-Awesome"},
                  "license": {"title": "CC BY 4.0", "spdx": "CC-BY-4.0",
                              "url": "https://creativecommons.org/licenses/by/4.0/"},
                  "samples": ["house"], "height": 32, "category": "General", "palette": False}},
           "request": {"query": "house"}}
FREESOUND = {"count": 2, "next": None, "previous": None, "results": [
    {"id": 415209, "name": "Thunder close.wav", "tags": ["thunder", "storm"],
     "license": "http://creativecommons.org/licenses/by-nc/4.0/", "username": "stormchaser",
     "previews": {"preview-hq-mp3": "https://cdn.freesound.org/previews/415/415209_1234-hq.mp3",
                  "preview-lq-mp3": "https://cdn.freesound.org/previews/415/415209_1234-lq.mp3",
                  "preview-hq-ogg": "https://cdn.freesound.org/previews/415/415209_1234-hq.ogg"},
     "images": {"waveform_m": "https://cdn.freesound.org/displays/415/415209_1234_wave_M.png",
                "spectral_m": "https://cdn.freesound.org/displays/415/415209_1234_spec_M.jpg"},
     "duration": 7.853, "url": "https://freesound.org/people/stormchaser/sounds/415209/"},
    {"id": 1, "name": "Click", "tags": ["ui"], "license": "https://creativecommons.org/publicdomain/zero/1.0/",
     "username": "someone", "previews": {"preview-hq-mp3": "https://cdn.freesound.org/previews/1/1-hq.mp3"},
     "images": {}, "duration": 0.2, "url": "https://freesound.org/people/someone/sounds/1/"}]}
POLYHAVEN_THUMBS = "https://cdn.polyhaven.com/asset_img/thumbs"
POLYHAVEN_ASSETS = {
    "aerial_rocks_02": {"name": "Aerial Rocks 02", "type": 1, "date_published": 1600000000, "download_count": 100,
                        "categories": ["rock", "outdoor"], "tags": ["rocks", "ground", "cliff"],
                        "authors": {"Rob Tuytel": "All"},
                        "thumbnail_url": f"{POLYHAVEN_THUMBS}/aerial_rocks_02.png?width=256"},
    "brick_wall_001": {"name": "Brick Wall 001", "type": 1, "categories": ["brick", "wall"],
                       "tags": ["bricks", "red"], "authors": {"Dario Barresi": "All"},
                       "thumbnail_url": f"{POLYHAVEN_THUMBS}/brick_wall_001.png?width=256"}}
POLYHAVEN_FILES = {
    "Diffuse": {"1k": {"jpg": {"url": "https://dl.polyhaven.org/file/ph-assets/Textures/jpg/1k/brick_wall_001/"
                                      "brick_wall_001_diff_1k.jpg", "size": 300000, "md5": "x"}},
                "2k": {"jpg": {"url": "https://dl.polyhaven.org/file/.../2k.jpg", "size": 900000, "md5": "y"}}},
    "Rough": {"1k": {"jpg": {"url": "https://dl.polyhaven.org/file/.../rough_1k.jpg", "size": 1, "md5": "z"}}}}
GEMINI_MODELS_TEXT = {"models": [{"name": "models/gemini-2.5-flash",
                                  "supportedGenerationMethods": ["generateContent", "countTokens"]}]}


def transport(files=None, **answers) -> "sources.FakeTransport":
    return sources.FakeTransport(answers, files)


class ParserTests(unittest.TestCase):
    def assertShape(self, results, count):
        self.assertEqual(len(results), count)
        for item in results:
            self.assertEqual(tuple(item), sources.ALL_KEYS, "every result has exactly the shape's keys, in order")
            self.assertIn(item["kind"], sources.KINDS)
            self.assertIn(item["use"], ("commercial", "noncommercial", "unknown"))

    def test_pexels_photos_carry_the_pexels_licence_without_a_required_credit(self):
        fake = transport(**{"api.pexels.com/v1/search": PEXELS_PHOTOS})
        results = sources.Pexels().search(fake, "city night", "photo", 2, "KEY123")
        self.assertShape(results, 2)
        first = results[0]
        self.assertEqual((first["source"], first["id"], first["kind"]), ("pexels", "1181244", "photo"))
        self.assertEqual(first["title"], "City skyline at night")
        self.assertEqual(first["creator"], "Aleksandar Pasaric")
        self.assertEqual(first["licence"], "Pexels License")
        self.assertEqual(first["licence_url"], "https://www.pexels.com/license/")
        self.assertEqual(first["credit"], "", "a credit is offered, never required")
        self.assertEqual(first["use"], "commercial")
        self.assertEqual(first["thumbnail"], PEXELS_PHOTOS["photos"][0]["src"]["medium"])
        self.assertEqual(first["download"], PEXELS_PHOTOS["photos"][0]["src"]["large2x"])
        self.assertEqual((first["width"], first["height"], first["ext"]), (4000, 6000, ".jpeg"))
        self.assertEqual(results[1]["ext"], ".png")
        self.assertEqual(results[1]["title"], "Pexels photo 2", "an empty alt gets a readable title")
        method, url, headers, params = fake.calls[0]
        self.assertEqual(headers["Authorization"], "KEY123")
        self.assertIn("query=city+night", url)
        self.assertIn("per_page=2", url)

    def test_pexels_videos_pick_the_largest_file_up_to_full_hd(self):
        fake = transport(**{"api.pexels.com/videos/search": PEXELS_VIDEOS})
        results = sources.Pexels().search(fake, "forest", "video", 1, "KEY")
        self.assertShape(results, 1)
        video = results[0]
        self.assertEqual(video["kind"], "video")
        self.assertEqual(video["duration_ms"], 33000)
        self.assertEqual((video["width"], video["height"]), (1920, 1080))
        self.assertTrue(video["download"].endswith("s=hd"))
        self.assertEqual(video["creator"], "Enrique Hoyos")
        self.assertEqual(video["ext"], ".mp4")

    def test_unsplash_asks_for_high_content_filter_and_downloads_through_download_location(self):
        fake = transport(**{"api.unsplash.com/search/photos": UNSPLASH_PHOTOS,
                            "api.unsplash.com/photos/Dwu85P9SOIk/download": {
                                "url": "https://images.unsplash.com/photo-1?dl=1"}},
                         files={"images.unsplash.com/photo-1?dl=1": b"JPEGDATA"})
        results = sources.Unsplash().search(fake, "coffee", "photo", 5, "ACCESS")
        self.assertShape(results, 1)
        photo = results[0]
        self.assertEqual(photo["licence"], "Unsplash License")
        self.assertEqual(photo["creator"], "Joe Example")
        self.assertEqual(photo["title"], "A man drinking a coffee.")
        self.assertEqual(photo["url"], "https://unsplash.com/photos/Dwu85P9SOIk")
        _method, url, headers, _params = fake.calls[0]
        self.assertIn("content_filter=high", url)
        self.assertEqual(headers["Authorization"], "Client-ID ACCESS")
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "photo.jpg"
            sources.Unsplash().download(fake, photo, target, "ACCESS")
            self.assertEqual(target.read_bytes(), b"JPEGDATA")
        kinds = [call[0] for call in fake.calls]
        self.assertEqual(kinds, ["GET", "GET", "DOWNLOAD"], "download_location is called before the file")
        self.assertIn("download?ixid=abc", fake.calls[1][1])

    def test_pixabay_asks_for_safesearch_for_photos_and_videos(self):
        fake = transport(**{"pixabay.com/api/videos/": PIXABAY_VIDEOS, "pixabay.com/api/?": PIXABAY_IMAGES})
        photos = sources.Pixabay().search(fake, "flower", "photo", 3, "PIX")
        videos = sources.Pixabay().search(fake, "flower", "video", 3, "PIX")
        self.assertShape(photos, 1)
        self.assertShape(videos, 1)
        self.assertEqual(photos[0]["licence"], "Pixabay Content License")
        self.assertEqual(photos[0]["title"], "blossom, bloom, flower")
        self.assertEqual(photos[0]["download"], PIXABAY_IMAGES["hits"][0]["largeImageURL"])
        self.assertEqual(videos[0]["duration_ms"], 12000)
        self.assertEqual((videos[0]["width"], videos[0]["height"]), (1920, 1080))
        self.assertTrue(videos[0]["download"].endswith("_large.mp4"))
        for call in fake.calls:
            self.assertIn("safesearch=true", call[1])
            self.assertIn("key=PIX", call[1])

    def test_openverse_nd_item_is_flagged_and_cc0_item_needs_no_credit(self):
        fake = transport(**{"api.openverse.org/v1/images/": OPENVERSE_IMAGES})
        results = sources.Openverse().search(fake, "lighthouse", "photo", 20)
        self.assertShape(results, 2)
        nd, cc0 = results
        self.assertEqual(nd["licence"], "CC BY-ND")
        self.assertEqual(nd["licence_url"], "https://creativecommons.org/licenses/by-nd/2.0/")
        self.assertEqual(nd["credit"], "\"Old lighthouse\" by someone is licensed under CC BY-ND "
                                       "(https://creativecommons.org/licenses/by-nd/2.0/)")
        self.assertEqual(nd["use"], "commercial")
        self.assertTrue(sources.LICENCES[nd["licence"]]["no_derivatives"])
        self.assertEqual(cc0["licence"], "CC0")
        self.assertEqual(cc0["credit"], "")
        self.assertEqual(cc0["ext"], ".png")
        self.assertIn("mature=false", fake.calls[0][1])

    def test_openverse_audio_parser(self):
        fake = transport(**{"api.openverse.org/v1/audio/": OPENVERSE_AUDIO})
        results = sources.Openverse().search(fake, "rain", "audio", 20)
        self.assertShape(results, 1)
        sound = results[0]
        self.assertEqual(sound["kind"], "audio")
        self.assertEqual(sound["duration_ms"], 42500)
        self.assertEqual(sound["licence"], "CC BY")
        self.assertIn("weatherguy", sound["credit"])
        self.assertEqual(sound["ext"], ".mp3")

    def test_wikimedia_cc_by_sa_item_from_extmetadata_and_svg_skipped(self):
        fake = transport(**{"commons.wikimedia.org/w/api.php": WIKIMEDIA})
        results = sources.Wikimedia().search(fake, "Alexanderplatz", "historical", 10)
        self.assertShape(results, 2)
        photo, old_map = results
        self.assertEqual(photo["id"], "File:Berlin Alexanderplatz 1964.jpg")
        self.assertEqual(photo["title"], "Berlin Alexanderplatz 1964")
        self.assertEqual(photo["creator"], "Anna Schmidt", "the artist's HTML is stripped")
        self.assertEqual(photo["licence"], "CC BY-SA")
        self.assertEqual(photo["licence_url"], "https://creativecommons.org/licenses/by-sa/4.0")
        self.assertTrue(sources.LICENCES["CC BY-SA"]["share_alike"])
        self.assertIn("Anna Schmidt", photo["credit"])
        self.assertIn("CC BY-SA", photo["credit"])
        self.assertEqual(photo["download"], WIKIMEDIA["query"]["pages"]["9876"]["imageinfo"][0]["url"])
        self.assertEqual(photo["url"], "https://commons.wikimedia.org/wiki/File:Berlin_Alexanderplatz_1964.jpg")
        self.assertEqual(old_map["licence"], "Public domain")
        self.assertEqual(old_map["credit"], "")
        url = fake.calls[0][1]
        self.assertIn("gsrnamespace=6", url)
        self.assertIn("extmetadata", url)

    def test_iconify_cc_by_set_carries_a_credit_and_permissive_sets_do_not(self):
        fake = transport(**{"api.iconify.design/search": ICONIFY})
        results = sources.Iconify().search(fake, "house", "icon", 10)
        self.assertShape(results, 3)
        by_id = {item["id"]: item for item in results}
        self.assertEqual(by_id["mdi:home"]["licence"], "Apache 2.0")
        self.assertEqual(by_id["mdi:home"]["credit"], "")
        self.assertEqual(by_id["ph:house"]["licence"], "MIT")
        fa = by_id["fa6-solid:house"]
        self.assertEqual(fa["licence"], "CC BY")
        self.assertEqual(fa["credit"], "Font Awesome Solid icons by Dave Gandy (CC BY, "
                                       "https://creativecommons.org/licenses/by/4.0/)")
        self.assertEqual(fa["download"], "https://api.iconify.design/fa6-solid/house.svg")
        self.assertEqual(fa["ext"], ".svg")
        self.assertEqual(fa["title"], "house (Font Awesome Solid)")

    def test_freesound_cc_by_nc_sound_downloads_the_hq_preview(self):
        fake = transport(**{"freesound.org/apiv2/search/text/": FREESOUND})
        results = sources.Freesound().search(fake, "thunder", "audio", 10, "TOKEN")
        self.assertShape(results, 2)
        thunder, click = results
        self.assertEqual(thunder["licence"], "CC BY-NC")
        self.assertEqual(thunder["use"], "noncommercial")
        self.assertEqual(thunder["duration_ms"], 7853)
        self.assertEqual(thunder["download"], "https://cdn.freesound.org/previews/415/415209_1234-hq.mp3")
        self.assertEqual(thunder["ext"], ".mp3")
        self.assertIn("stormchaser", thunder["credit"])
        self.assertIn("CC BY-NC", thunder["credit"])
        self.assertEqual(thunder["thumbnail"], FREESOUND["results"][0]["images"]["waveform_m"])
        self.assertEqual(click["licence"], "CC0")
        self.assertEqual(click["credit"], "")
        self.assertEqual(fake.calls[0][2]["Authorization"], "Token TOKEN")

    def test_polyhaven_matches_words_locally_and_downloads_the_1k_diffuse_jpg(self):
        fake = transport(**{"api.polyhaven.com/assets": POLYHAVEN_ASSETS,
                            "api.polyhaven.com/files/brick_wall_001": POLYHAVEN_FILES})
        fake.files["brick_wall_001_diff_1k.jpg"] = b"JPG"
        results = sources.PolyHaven().search(fake, "brick", "texture", 10)
        self.assertShape(results, 1)
        texture = results[0]
        self.assertEqual(texture["id"], "brick_wall_001")
        self.assertEqual(texture["licence"], "CC0")
        self.assertEqual(texture["creator"], "Dario Barresi")
        self.assertIn("t=textures", fake.calls[0][1])
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "brick.jpg"
            sources.PolyHaven().download(fake, texture, target)
            self.assertEqual(target.read_bytes(), b"JPG")
        self.assertTrue(fake.calls[-1][1].endswith("brick_wall_001_diff_1k.jpg"))
        hdris = sources.PolyHaven().search(fake, "", "hdri", 10)
        self.assertIn("t=hdris", fake.calls[-1][1])
        self.assertEqual([item["kind"] for item in hdris], ["hdri", "hdri"], "no words: every listed asset")

    def test_flaticon_has_no_search_but_a_credit_template(self):
        flaticon = sources.Flaticon()
        self.assertTrue(flaticon.browser_only)
        self.assertEqual(flaticon.credit_template.format(author="Freepik"), "Icon by Freepik on Flaticon")
        with self.assertRaises(HubError) as caught:
            flaticon.search(transport(), "arrow", "icon", 10)
        self.assertIn("Import From Browser Download", str(caught.exception))

    def test_a_missing_key_is_refused_with_where_to_get_one(self):
        for source in (sources.Pexels(), sources.Unsplash(), sources.Pixabay(), sources.Freesound()):
            with self.assertRaises(HubError) as caught:
                source.search(transport(), "x", source.kinds[0], 5, "")
            self.assertIn("Keys...", str(caught.exception))
            self.assertIn(source.key_help.split(" ")[0], str(caught.exception))
        with self.assertRaises(HubError) as caught:
            sources.Pexels().search(transport(), "x", "icon", 5, "KEY")
        self.assertIn("no icons", str(caught.exception))
        with self.assertRaises(HubError):
            sources.by_id("nowhere")

    def test_licence_names_are_normalized_to_the_table(self):
        cc = "https://creativecommons.org"
        cases = {("CC BY-SA 4.0", ""): ("CC BY-SA", f"{cc}/licenses/by-sa/4.0/"),
                 ("by-nc", f"{cc}/licenses/by-nc/4.0/"): ("CC BY-NC", f"{cc}/licenses/by-nc/4.0/"),
                 ("cc0", ""): ("CC0", f"{cc}/publicdomain/zero/1.0/"),
                 ("http://creativecommons.org/publicdomain/zero/1.0/", ""): ("CC0", f"{cc}/publicdomain/zero/1.0/"),
                 ("Apache-2.0", ""): ("Apache 2.0", "https://www.apache.org/licenses/LICENSE-2.0"),
                 ("GPL-3.0-only", ""): ("GPL", "https://www.gnu.org/licenses/gpl-3.0.html"),
                 ("Attribution Noncommercial", ""): ("CC BY-NC", f"{cc}/licenses/by-nc/4.0/"),
                 ("CC BY 2.0", ""): ("CC BY", f"{cc}/licenses/by/2.0/"),
                 ("Public domain", ""): ("Public domain", f"{cc}/publicdomain/mark/1.0/"),
                 ("Something else", ""): ("Something else", "")}
        for (name, url), expected in cases.items():
            self.assertEqual(sources.normalize_licence(name, url), expected, name)
        self.assertNotIn("Something else", sources.LICENCES)
        for name, terms in sources.LICENCES.items():
            self.assertFalse(terms["redistribution"], f"{name}: no asset is handed on as a standalone file")
            self.assertEqual(set(terms), {"commercial", "attribution", "redistribution", "share_alike",
                                          "no_derivatives", "url"})


class FakeResponse(io.BytesIO):
    """What urlopen answers: a stream with headers, usable as a context manager."""

    def __init__(self, data: bytes, headers: dict | None = None):
        super().__init__(data)
        self.headers = dict(headers or {})

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="asset-hub-transport-")
        self.folder = Path(self.temporary.name)
        self.transport = sources.Transport("CutroomLocal-AssetHub/0.1.0", max_bytes=1000)

    def tearDown(self):
        self.temporary.cleanup()

    def test_user_agent_and_json_answer(self):
        seen = {}

        def fake_urlopen(request, timeout=None):
            seen["headers"] = dict(request.header_items())
            seen["url"] = request.full_url
            seen["timeout"] = timeout
            return FakeResponse(json.dumps({"ok": True}).encode("utf-8"))
        with mock.patch.object(sources.urllib.request, "urlopen", fake_urlopen):
            answer = self.transport.get_json("https://example.org/api", {"Authorization": "K"}, {"q": "a b", "n": 2})
        self.assertEqual(answer, {"ok": True})
        self.assertEqual(seen["url"], "https://example.org/api?q=a+b&n=2")
        self.assertEqual(seen["headers"]["User-agent"], "CutroomLocal-AssetHub/0.1.0")
        self.assertEqual(seen["headers"]["Authorization"], "K")
        self.assertEqual(seen["timeout"], 20.0)

    def test_download_size_cap_by_header_and_by_stream(self):
        def too_long_header(request, timeout=None):
            return FakeResponse(b"x" * 10, {"Content-Length": "5000"})
        with mock.patch.object(sources.urllib.request, "urlopen", too_long_header):
            with self.assertRaises(HubError) as caught:
                self.transport.download("https://example.org/big.jpg", self.folder / "big.jpg")
        self.assertIn("MB", str(caught.exception))

        def too_long_stream(request, timeout=None):
            return FakeResponse(b"y" * 1500)
        with mock.patch.object(sources.urllib.request, "urlopen", too_long_stream):
            with self.assertRaises(HubError) as caught:
                self.transport.download("https://example.org/big2.jpg", self.folder / "big2.jpg")
        self.assertIn("larger than", str(caught.exception))
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), [], "nothing is left behind")

        def fine(request, timeout=None):
            return FakeResponse(b"z" * 800)
        with mock.patch.object(sources.urllib.request, "urlopen", fine):
            path = self.transport.download("https://example.org/ok.jpg", self.folder / "sub" / "ok.jpg")
        self.assertEqual(path.read_bytes(), b"z" * 800)

    def test_errors_become_sentences(self):
        def forbidden(request, timeout=None):
            raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, None)
        with mock.patch.object(sources.urllib.request, "urlopen", forbidden):
            with self.assertRaises(HubError) as caught:
                self.transport.get_json("https://api.pexels.com/v1/search")
        self.assertIn("refused the key", str(caught.exception))
        self.assertIn("api.pexels.com", str(caught.exception))

        def unreachable(request, timeout=None):
            raise urllib.error.URLError("getaddrinfo failed")
        with mock.patch.object(sources.urllib.request, "urlopen", unreachable):
            with self.assertRaises(HubError) as caught:
                self.transport.get_json("https://api.openverse.org/v1/images/")
        self.assertIn("could not be reached", str(caught.exception))
        with self.assertRaises(HubError):
            self.transport.get_json("ftp://example.org/x")

        def not_json(request, timeout=None):
            return FakeResponse(b"<html>")
        with mock.patch.object(sources.urllib.request, "urlopen", not_json):
            with self.assertRaises(HubError) as caught:
                self.transport.get_json("https://example.org/x")
        self.assertIn("JSON", str(caught.exception))

    def test_fake_transport_refuses_unknown_urls_and_caps_files(self):
        fake = sources.FakeTransport({"a": {"x": 1}}, {"f": b"123"})
        self.assertEqual(fake.get_json("https://a"), {"x": 1})
        with self.assertRaises(HubError):
            fake.get_json("https://b")
        with self.assertRaises(HubError):
            fake.download("https://f", self.folder / "f.bin", max_bytes=2)
        self.assertEqual(fake.download("https://f", self.folder / "f.bin").read_bytes(), b"123")


if __name__ == "__main__":
    unittest.main()
