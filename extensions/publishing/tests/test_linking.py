"""Internal linking between the owner's own videos (linking.py; combined report of 13 November 2026, ranks 17 and 18;
report 06 section 2.3): the record of what was made from what (a Short cut from the long talk, found from its
clips), the "Full Bayan: <link>&t=<start>s" line with the right time, the long video listing its Shorts, the
"publish the long video first" reminder that never blocks, series with previous / next part lines and a playlist
only when ticked, titles in other languages in the upload's body, the exact captions as a caption track (a
translation only with the owner's tick), the YouTube Studio checklist, the youtube.force-ssl permission asked at the
next sign-in, and the composer's new fields.

No network: YouTube is a fake on platforms.FakeTransport that keeps each uploaded video's snippet, so a later
videos.list / videos.update sees what was sent.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import urllib.parse

from . import test_publishing as base
from .test_publishing import FakeAPI, host_editor

publishing = base.publishing
platforms = publishing.platforms
checks = publishing.checks
linking = base.load_module("linking")
release = base.load_module("release")
PublishError = publishing.PublishError
Response = platforms.Response
_MEDIA_DIR = tempfile.TemporaryDirectory(prefix="publishing-linking-media-")
SHORT = "Short - Patience"
MANAGE = platforms.YouTube.MANAGE_SCOPE


def setUpModule():
    from media_engine import discover_tools
    ffmpeg, _ffprobe = discover_tools()
    for name, gain in (("loud", 7), ("quiet", -9)):
        path = Path(_MEDIA_DIR.name) / f"{name}.mp4"
        subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc2=s=160x90:r=10:d=32", "-f", "lavfi", "-i",
                        "sine=frequency=1000:sample_rate=48000:duration=32", "-af", f"volume={gain}dB",
                        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a",
                        "128k", "-shortest", str(path)], check=True, capture_output=True, timeout=120,
                       creationflags=base._NO_WINDOW)
        base.MEDIA[name] = path


def tearDownModule():
    _MEDIA_DIR.cleanup()


class FakeYouTube:
    """Uploads (one PUT finishes each), thumbnails, processing, videos.list / videos.update on the kept snippets,
    playlists, playlist items and caption tracks; every call is in ``transport.calls``."""

    def __init__(self):
        self.sessions: dict[str, dict] = {}
        self.videos: dict[str, dict] = {}
        self.count = 0
        self.playlists = 0
        self.transport = platforms.FakeTransport({
            ("POST", "/upload/youtube/v3/videos"): self.start, ("PUT", "upload_id="): self.put,
            ("POST", "/thumbnails/set"): Response(200), ("GET", "/youtube/v3/videos"): self.list,
            ("PUT", "/youtube/v3/videos?part=snippet"): self.update,
            ("POST", "/youtube/v3/playlists?"): self.playlist, ("POST", "/youtube/v3/playlistItems"): Response(200),
            ("POST", "/upload/youtube/v3/captions"): Response(200, body={"id": "cap"})})

    def start(self, call):
        session = ("https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable"
                   f"&upload_id=S{len(self.sessions)}")
        self.sessions[session] = json.loads(call["data"])
        return Response(200, {"Location": session})

    def put(self, call):
        self.count += 1
        ident = f"vid-{self.count}"
        self.videos[ident] = dict(self.sessions[call["url"]]["snippet"])
        return Response(200, body={"id": ident})

    def list(self, call):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(call["url"]).query)
        if query.get("part") == ["processingDetails"]:
            return Response(200, body={"items": [{"processingDetails": {"processingStatus": "succeeded"}}]})
        ident = query["id"][0]
        return Response(200, body={"items": [{"id": ident, "snippet": dict(self.videos[ident])}]})

    def update(self, call):
        body = json.loads(call["data"])
        self.videos[body["id"]] = dict(body["snippet"])
        return Response(200, body=body)

    def playlist(self, call):
        self.playlists += 1
        return Response(200, body={"id": f"PL{self.playlists}"})

    def uploads(self) -> list[dict]:
        return [json.loads(call["data"]) for call in self.transport.made("POST", "/upload/youtube/v3/videos")]


class LinkingTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="publishing-linking-")
        self.root = Path(self.temporary.name)
        self.editor = self.talk_with_short()
        self.api = FakeAPI(self.root, self.editor)
        self.youtube = FakeYouTube()
        self.transport = self.youtube.transport
        self.pub = publishing.Publisher(self.api, self.transport)
        self.sign_in()

    def tearDown(self):
        self.temporary.cleanup()

    @staticmethod
    def talk_with_short(name: str = SHORT):
        """The 32 s fixture talk ("Sequence 1") and a Short cut from it as Find Shorts does (a copy of the main
        edit with only 8-20 s left, in the 9:16 frame); the talk is open."""
        import auto_plan
        editor = host_editor()
        main = editor.project.sequence_name
        editor.duplicate_sequence(name)
        editor.extract_ranges([(0, 8000), (20000, editor.project.duration_ms)])
        auto_plan._prepare_derived(editor, "daily_short")
        editor.switch_sequence(main)
        return editor

    def sign_in(self, scope: str = ""):
        youtube = self.pub.platform("youtube")
        youtube.set_client("client", "secret")
        youtube._store_token("UCmain", {"access_token": "ACCESS", "refresh_token": "R", "expires_at": 4e9,
                                        "scope": scope})
        youtube._save_accounts([{"id": "UCmain", "title": "Main channel", "long_uploads": "allowed"}])

    def open(self, sequence: str) -> None:
        self.editor.switch_sequence(sequence)

    def publish(self, title: str) -> dict:
        """Prepare, export, check and upload the open sequence to YouTube, accepting what the fixture's checks find
        (its known misspelling, the loudness) as the owner would; returns the stored package."""
        package = self.pub.prepare("youtube", {"title": title, "privacy": "public"})
        self.pub.export(package["id"])
        found = self.pub.check(package["id"])
        accepted = [item["id"] for item in found if not item.get("ok") and item.get("overridable", True)]
        self.pub.publish(package["id"], accepted, reuse_export=True)
        return self.pub.get(package["id"])

    def reminders(self, package_id: str) -> dict:
        return {item["id"]: item for item in self.pub.store().get(package_id)["findings"] if item.get("reminder")}

    def made(self, method: str, part: str) -> list[dict]:
        return self.transport.made(method, part)


# ----------------------------------------------------------------------------- what was made from what
class DerivedFromTests(LinkingTestCase):
    def test_a_short_knows_its_long_video_and_where_it_starts(self):
        project = self.api.project_snapshot()
        found = linking.derive(project)
        self.assertEqual(found, {SHORT: {"parent": "Sequence 1", "start_ms": 8000, "end_ms": 20000}})
        records = self.pub.linking.sync(self.pub.view(), project, project.id)
        self.assertEqual(records[SHORT]["kind"], "short", "vertical and under three minutes")
        self.assertEqual(records["Sequence 1"]["kind"], "long", "a Short was made from it")
        self.assertEqual(records["Sequence 1"]["parent"], "")
        stored = json.loads((self.api.data_dir / "links.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["format"], "cutroom-publish-links")
        self.assertIn(f"{project.id}::{SHORT}", stored["videos"])

    def test_the_package_keeps_the_link_and_the_project_id(self):
        self.open(SHORT)
        package = self.pub.prepare("youtube", {"title": "Patience"})
        self.assertEqual(package["project_id"], self.editor.project.id)
        self.assertEqual((package["link"]["parent"], package["link"]["start_ms"], package["link"]["kind"]),
                         ("Sequence 1", 8000, "short"))

    def test_an_unrelated_sequence_has_no_parent(self):
        self.editor.duplicate_sequence("Whole copy")      # As long as the talk: a copy, not a part of it.
        self.editor.switch_sequence("Sequence 1")
        found = linking.derive(self.api.project_snapshot())
        self.assertNotIn("Sequence 1", found, "the long talk was not made from its own Short")
        self.assertNotIn("Whole copy", found)
        self.assertEqual(found[SHORT]["parent"], "Sequence 1")

    def test_the_start_is_counted_from_the_published_in_point(self):
        parent = {"published": {"youtube": {"video_id": "v", "offset_ms": 2000}}}
        self.assertEqual(linking.Linker._start_in(parent, {"start_ms": 8000}), 6000)
        self.assertEqual(linking.full_line("v", 6000), "Full Bayan: https://www.youtube.com/watch?v=v&t=6s")
        self.assertEqual(linking.watch_url("v", 400), "https://www.youtube.com/watch?v=v", "under a second: no t")


# ----------------------------------------------------------------------------- the Full Bayan line and the order
class FullBayanTests(LinkingTestCase):
    def test_the_short_links_the_full_bayan_from_its_start(self):
        long = self.publish("The full talk")
        self.assertEqual(long["video_id"], "vid-1")
        first = self.youtube.uploads()[0]["snippet"]["description"]
        self.assertNotIn("Short clips", first, "no Short is on YouTube yet")
        self.open(SHORT)
        short = self.publish("Patience")
        description = self.youtube.uploads()[1]["snippet"]["description"]
        self.assertIn("Full Bayan: https://www.youtube.com/watch?v=vid-1&t=8s", description)
        self.assertNotIn("link_order", self.reminders(short["id"]), "the long video is on YouTube")
        # The long video's description now lists the Short (videos.list, then videos.update).
        self.assertEqual(len(self.made("PUT", "/youtube/v3/videos?part=snippet")), 1)
        updated = self.youtube.videos["vid-1"]["description"]
        self.assertTrue(updated.startswith(first.rstrip()), "the description as it was on YouTube is kept")
        self.assertIn("Short clips of this Bayan:\n- Patience: https://www.youtube.com/shorts/vid-2", updated)
        self.assertTrue(any("now links this video" in note for note in short["notes"]), short["notes"])

    def test_publish_the_long_video_first_is_a_reminder_that_never_blocks(self):
        self.open(SHORT)
        package = self.pub.prepare("youtube", {"title": "Patience"})
        found = self.pub.check(package["id"])
        order = {item["id"]: item for item in found}["link_order"]
        self.assertTrue(order["ok"] and order["reminder"], "never blocking")
        self.assertIn("Publish the full bayan 'Sequence 1' first", order["message"])
        self.assertIn("&t=8s", order["message"])
        self.assertNotIn("link_order", {item["id"] for item in checks.blocking(found)})

    def test_a_short_published_first_gets_the_line_when_the_long_video_goes_up(self):
        self.open(SHORT)
        self.publish("Patience")
        self.assertNotIn("Full Bayan", self.youtube.uploads()[0]["snippet"]["description"])
        self.open("Sequence 1")
        self.publish("The full talk")
        long_description = self.youtube.uploads()[1]["snippet"]["description"]
        self.assertIn("Short clips of this Bayan:\n- Patience: https://www.youtube.com/shorts/vid-1",
                      long_description)
        self.assertIn("Full Bayan: https://www.youtube.com/watch?v=vid-2&t=8s",
                      self.youtube.videos["vid-1"]["description"], "the older Short was updated")

    def test_no_older_video_changes_when_the_owner_unticks_it(self):
        self.publish("The full talk")
        self.open(SHORT)
        self.pub.releases.set_links({"update_linked": False})
        self.publish("Patience")
        self.assertEqual(self.made("PUT", "/youtube/v3/videos?part=snippet"), [])
        self.assertIn("Full Bayan:", self.youtube.uploads()[1]["snippet"]["description"], "its own line stays")

    def test_other_platforms_get_no_links(self):
        self.publish("The full talk")
        self.open(SHORT)
        package = self.pub.prepare("tiktok", {"title": "Patience"})
        outgoing = self.pub._outgoing(self.pub.store().get(package["id"]), self.pub.platform("tiktok"),
                                      self.pub.view())
        self.assertNotIn("Full Bayan", outgoing["description"])
        self.assertNotIn("Full Bayan", outgoing["caption"])


# ----------------------------------------------------------------------------- series and playlists
class SeriesTests(LinkingTestCase):
    def next_video(self) -> None:
        """Another talk (its own project) becomes the open video."""
        self.editor = host_editor()
        self.api.editor = self.editor

    def test_playlist_calls_only_when_ticked_and_parts_link_each_other(self):
        self.pub.releases.set_links({"series": "Seerah"})
        first = self.publish("Seerah 1")
        self.assertEqual(first["link"]["options"]["part"], 1, "part 0 means the next number")
        self.assertEqual(self.made("POST", "/youtube/v3/playlist"), [], "no playlist without the tick")
        self.assertIn("Series: Seerah - part 1", self.youtube.uploads()[0]["snippet"]["description"])
        self.next_video()
        self.pub.releases.set_links({"series": "Seerah", "playlist": True})
        second = self.publish("Seerah 2")
        self.assertEqual(second["link"]["options"]["part"], 2)
        self.assertEqual(len(self.made("POST", "/youtube/v3/playlists?")), 1, "the playlist is made once")
        items = self.made("POST", "/youtube/v3/playlistItems")
        self.assertEqual(len(items), 1)
        self.assertEqual(json.loads(items[0]["data"])["snippet"],
                         {"playlistId": "PL1", "resourceId": {"kind": "youtube#video", "videoId": "vid-2"}})
        description = self.youtube.uploads()[1]["snippet"]["description"]
        self.assertIn("Previous part: Seerah 1: https://www.youtube.com/watch?v=vid-1", description)
        self.assertIn("Next part: Seerah 2: https://www.youtube.com/watch?v=vid-2",
                      self.youtube.videos["vid-1"]["description"])
        self.assertEqual(self.api.settings["playlists"], {"UCmain": {"seerah": "PL1"}})
        self.assertTrue(any("Added to the playlist 'Seerah'" in note for note in second["notes"]))
        self.next_video()
        self.pub.releases.set_links({"series": "Seerah", "playlist": True})
        third = self.publish("Seerah 3")
        self.assertEqual(len(self.made("POST", "/youtube/v3/playlists?")), 1, "the playlist is reused")
        self.assertEqual(len(self.made("POST", "/youtube/v3/playlistItems")), 2)
        self.assertIn("All parts: https://www.youtube.com/playlist?list=PL1",
                      self.youtube.uploads()[2]["snippet"]["description"])
        self.assertIn("Add a card at 0:15 to part 2: Seerah 2 (https://www.youtube.com/watch?v=vid-2).",
                      third["checklist"])
        quota = self.reminders(third["id"])["links:quota"]["message"]
        self.assertIn("about 101 of YouTube's 10,000", quota, "playlist item 50 + one description change 51")

    def test_a_second_copy_of_the_package_keeps_the_publishers_error_class(self):
        """main.load_module(fresh=True) after an update, or another test module, loads the files again: a linker
        from another copy of linking.py / platforms.py still refuses with the publisher's PublishError and catches
        its platform's NotFound (the leak the whole extension suite showed on 13 November 2026)."""
        import importlib.util
        import sys
        name = "cutroom_extension_publishing.platforms"
        kept = sys.modules[name]
        try:
            spec = importlib.util.spec_from_file_location(name, base.PACKAGE_DIR / "platforms.py")
            other = importlib.util.module_from_spec(spec)
            sys.modules[name] = other
            spec.loader.exec_module(other)
            spec = importlib.util.spec_from_file_location("publishing_linking_copy", base.PACKAGE_DIR / "linking.py")
            copy = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(copy)
        finally:
            sys.modules[name] = kept
        self.assertIsNot(copy.PublishError, PublishError, "a real second copy")
        linker = copy.Linker(self.pub)
        self.assertIs(linker.errors, platforms)
        with self.assertRaises(PublishError):
            linker.set_options(self.pub.view(), "p", "s", {"playlist": True})

    def test_a_playlist_needs_a_series(self):
        with self.assertRaises(PublishError) as caught:
            self.pub.releases.set_links({"playlist": True})
        self.assertIn("series name", str(caught.exception))


# ----------------------------------------------------------------------------- languages and caption tracks
class LanguageTests(LinkingTestCase):
    def test_titles_in_other_languages_go_into_the_upload(self):
        self.pub.releases.set_links({"language": "ur", "localizations": {
            "en": {"title": "Patience in hard times", "description": "A talk about patience."},
            "ar": {"title": "الصبر", "description": ""},
            "ur": {"title": "the main title is used for Urdu", "description": ""}}})
        self.publish("صبر")
        body = self.youtube.uploads()[0]
        self.assertEqual(body["snippet"]["defaultLanguage"], "ur")
        self.assertEqual(sorted(body["localizations"]), ["ar", "en"], "the video's own language is the main title")
        self.assertEqual(body["localizations"]["en"]["title"], "Patience in hard times")
        self.assertTrue(body["localizations"]["en"]["description"].startswith("A talk about patience."))
        start = self.made("POST", "/upload/youtube/v3/videos")[0]["url"]
        self.assertIn("part=snippet%2Cstatus%2Clocalizations", start)

    def test_without_localizations_nothing_changes_in_the_body(self):
        self.publish("Talk")
        body = self.youtube.uploads()[0]
        self.assertNotIn("localizations", body)
        self.assertNotIn("defaultLanguage", body["snippet"])
        self.assertIn("part=snippet%2Cstatus&", self.made("POST", "/upload/youtube/v3/videos")[0]["url"] + "&")

    def test_the_first_title_language_is_the_videos_default_language(self):
        """The owner's answer R14: the title languages are asked at the video's start (ai_budget.VideoLedger); the
        first is YouTube's default language of the title and description until he sets one in the links."""
        import ai_budget
        project_id = self.editor.project.id
        self.assertEqual(linking.video_languages(self.pub.view(), project_id), {"title": [], "caption": []})
        ai_budget.VideoLedger(self.root).set_languages(project_id, ["en", "ur"], ["ur"])
        self.assertEqual(linking.video_languages(self.pub.view(), project_id),
                         {"title": ["en", "ur"], "caption": ["ur"]})
        outside = type("View", (), {"data_dir": self.root / "elsewhere" / "publishing", "fixture": False})()
        self.assertEqual(linking.video_languages(outside, project_id), {"title": [], "caption": []},
                         "only the app's own folders are read")
        self.assertEqual(self.pub.releases.links()["options"]["language"], "en", "the composer shows it")
        self.publish("Patience")
        self.assertEqual(self.youtube.uploads()[0]["snippet"]["defaultLanguage"], "en")
        self.pub.releases.set_links({"language": "ur"})
        self.assertEqual(self.pub.prepare("youtube", {"title": "صبر"})["link"]["options"]["language"], "ur",
                         "the owner's own choice in the links wins")

    def test_titles_written_in_other_languages_keep_the_owners_own(self):
        self.pub.releases.set_links({"language": "ur", "localizations": {"en": {"title": "Mine", "description": ""}}})
        package = self.pub.prepare("youtube", {"title": "صبر"})
        link = self.pub.linking.add_localizations(self.pub.view(), package, {
            "en": {"title": "AI title", "description": "x"}, "ar": {"title": " الصبر ", "description": ""},
            "ur": {"title": "the main title", "description": ""}, "hi": {"title": "no Hindi"}})
        expected = {"en": {"title": "Mine", "description": ""}, "ar": {"title": "الصبر", "description": ""}}
        self.assertEqual(link["options"]["localizations"], expected)
        self.assertEqual(self.pub.releases.links()["options"]["localizations"], expected, "the composer shows them")
        self.assertEqual(self.pub.linking.add_localizations(self.pub.view(), {"link": {}}, {"en": {"title": "x"}}), {})

    def test_languages_need_the_videos_language(self):
        with self.assertRaises(PublishError) as caught:
            self.pub.releases.set_links({"captions": True})
        self.assertIn("video's language", str(caught.exception))
        with self.assertRaises(PublishError):
            self.pub.releases.set_links({"language": "hi"})
        with self.assertRaises(PublishError):
            self.pub.releases.set_links({"language": "ur", "localizations": {"en": {"title": "x" * 101}}})

    def test_the_exact_captions_go_up_as_a_caption_track(self):
        self.pub.releases.set_links({"language": "ur", "captions": True})
        package = self.publish("Talk")
        calls = self.made("POST", "/upload/youtube/v3/captions")
        self.assertEqual(len(calls), 1)
        self.assertIn("uploadType=multipart", calls[0]["url"])
        self.assertTrue(calls[0]["headers"]["Content-Type"].startswith("multipart/related; boundary="))
        data = calls[0]["data"].decode("utf-8")
        self.assertIn('"videoId": "vid-1"', data)
        self.assertIn('"language": "ur"', data)
        self.assertIn("00:00:06,000 --> 00:00:09,000", data)
        self.assertIn(publishing.FIXTURE_CAPTION, data, "the caption's text exactly as on the timeline")
        self.assertTrue(any("caption track" in note for note in package["notes"]), package["notes"])

    def test_a_translated_track_waits_for_the_owners_tick(self):
        srt = self.root / "talk.en.srt"
        srt.write_text("1\n00:00:06,000 --> 00:00:09,000\nThanks for watching\n", encoding="utf-8")
        self.pub.releases.set_links({"language": "ur", "tracks": [{"path": str(srt), "language": "en"}]})
        package = self.publish("Talk")
        self.assertEqual(self.made("POST", "/upload/youtube/v3/captions"), [], "not ticked: not sent")
        held = self.reminders(package["id"])["captions:1"]["message"]
        self.assertIn("is a translation", held)
        self.assertTrue(any("I checked this translation" in note for note in package["notes"]))
        self.open(SHORT)
        self.pub.releases.set_links({"language": "ur", "tracks": [{"path": str(srt), "language": "en",
                                                                    "checked": True}]})
        self.publish("Patience")
        calls = self.made("POST", "/upload/youtube/v3/captions")
        self.assertEqual(len(calls), 1)
        self.assertIn('"language": "en"', calls[0]["data"].decode("utf-8"))

    TRANSLATED = "Thanks for watching"

    def add_english_track(self) -> None:
        """caption_translate's track beside the original: "Captions (English)" with the translation at 6-9 s."""
        from effects import Graphic
        track = self.editor.add_track("Video")
        self.editor.rename_track(track, "Captions (English)")
        self.editor.add_graphic(Graphic(kind="text", text=self.TRANSLATED, x=160, y=720, width=1600, height=140,
                                        font_size=56), track, 6000, 3000, name="Caption (English)")

    def test_upload_my_captions_sends_the_original_track_alone(self):
        """Commit bf55988's note: every caption track was mixed into one upload. Now one track: the original."""
        self.add_english_track()
        self.pub.releases.set_links({"language": "ur", "captions": True})
        package = self.publish("Talk")
        calls = self.made("POST", "/upload/youtube/v3/captions")
        self.assertEqual(len(calls), 1, "one caption track")
        data = calls[0]["data"].decode("utf-8")
        self.assertIn('"language": "ur"', data)
        self.assertIn(publishing.FIXTURE_CAPTION, data)
        self.assertNotIn(self.TRANSLATED, data, "the translation is never mixed into the original")
        self.assertEqual(data.count(" --> "), 1, "one cue: the original caption only")
        held = [item["message"] for ident, item in self.reminders(package["id"]).items()
                if ident.startswith("captions:")]
        self.assertTrue(any("English captions (Captions (English)) are a translation" in line for line in held), held)

    def test_a_translated_timeline_track_goes_up_on_its_own_only_with_the_tick(self):
        self.add_english_track()
        self.pub.releases.set_links({"language": "ur", "captions": True,
                                     "tracks": [{"path": "", "language": "en", "checked": True}]})
        kept = self.pub.releases.links()["options"]["tracks"]
        self.assertEqual(kept, [{"path": "", "language": "en", "checked": True}], "the tick without a file is kept")
        package = self.publish("Talk")
        calls = {('"language": "ur"' in call["data"].decode("utf-8")): call["data"].decode("utf-8")
                 for call in self.made("POST", "/upload/youtube/v3/captions")}
        self.assertEqual(len(self.made("POST", "/upload/youtube/v3/captions")), 2, "the original and the English")
        original, english = calls[True], calls[False]
        self.assertIn(publishing.FIXTURE_CAPTION, original)
        self.assertNotIn(self.TRANSLATED, original)
        self.assertIn('"language": "en"', english)
        self.assertIn(self.TRANSLATED, english)
        self.assertNotIn(publishing.FIXTURE_CAPTION, english)
        self.assertTrue(any("English captions went up as the English caption track" in note
                            for note in package["notes"]), package["notes"])
        # Not ticked: dropped from the options (an unticked translation is never kept as consent).
        self.pub.releases.set_links({"language": "ur", "tracks": [{"path": "", "language": "en"}]})
        self.assertEqual(self.pub.releases.links()["options"]["tracks"], [])

    def test_a_tick_without_a_track_or_a_file_says_nothing_is_sent(self):
        linker = self.pub.linking
        package = {"link": {"options": {"language": "ur", "captions": True,
                                        "tracks": [{"path": "", "language": "en", "checked": True}]}},
                   "facts": {"caption_tracks": [{"name": "Captions", "language": "", "translation": False,
                                                 "cues": [{"start_ms": 0, "end_ms": 1000, "text": "Salaam"}]}]},
                   "duration_ms": 5000}
        tracks, held = linker.caption_tracks(package)
        self.assertEqual([track["language"] for track in tracks], ["ur"])
        self.assertTrue(any("no English caption track" in line for line in held), held)
        only_translated = dict(package, facts={"caption_tracks": [
            {"name": "Captions (English)", "language": "en", "translation": True,
             "cues": [{"start_ms": 0, "end_ms": 1000, "text": "Peace"}]}]})
        tracks, held = linker.caption_tracks(only_translated)
        self.assertEqual([track["language"] for track in tracks], ["en"], "ticked: the English goes up on its own")
        self.assertTrue(any("no captions in the video's own language" in line for line in held), held)

    def test_a_package_made_before_the_tracks_were_kept_sends_its_captions(self):
        package = {"link": {"options": {"language": "ur", "captions": True}},
                   "facts": {"captions": [{"start_ms": 0, "end_ms": 1000, "text": "Salaam"}]}, "duration_ms": 5000}
        tracks, held = self.pub.linking.caption_tracks(package)
        self.assertEqual(([track["language"] for track in tracks], held), (["ur"], []))
        self.assertIn(b"Salaam", tracks[0]["data"])

    def test_the_composer_ticks_the_timelines_translation_without_a_file(self):
        panel = base.load_module("panel").PublishPanel(self.api, self.pub)
        self.addCleanup(panel.deleteLater)
        box = panel.release_box
        box.language_combo.setCurrentIndex(box.language_combo.findData("ur"))
        box.track_language.setCurrentIndex(box.track_language.findData("en"))
        self.assertEqual(box.link_values()["tracks"], [], "no file and no tick: nothing")
        box.track_checked.setChecked(True)
        self.assertEqual(box.link_values()["tracks"], [{"path": "", "language": "en", "checked": True}])


# ----------------------------------------------------------------------------- the Studio checklist and the permission
class ChecklistTests(LinkingTestCase):
    def test_the_studio_checklist_of_a_short(self):
        self.publish("The full talk")
        self.open(SHORT)
        package = self.pub.prepare("youtube", {"title": "Patience"})
        self.pub.check(package["id"])
        lines = [item["message"] for item in self.reminders(package["id"]).values()]
        self.assertIn("Set this Short's Related video to the full bayan: https://www.youtube.com/watch?v=vid-1",
                      lines)
        self.assertIn("Post this comment and pin it: Full Bayan: https://www.youtube.com/watch?v=vid-1&t=8s", lines)
        self.assertTrue(any(line.startswith("After the upload, check that the description shows these links: "
                                            "Full Bayan:") for line in lines))
        approval_reminders = [str(item.get("message", "")) for item in self.pub.store().get(package["id"])["findings"]
                              if item.get("reminder")]
        self.assertEqual(sorted(approval_reminders), sorted(lines), "the approval shows them as reminders")

    def test_a_plain_video_gets_no_linking_reminders(self):
        self.api.editor = host_editor()              # A talk with no Short and no series.
        package = self.pub.prepare("youtube", {"title": "Talk"})
        found = self.pub.check(package["id"])
        self.assertEqual([item for item in found if item.get("check") == "linking"], [])
        self.assertEqual(package["link"]["kind"], "video")

    def test_the_permission_is_asked_at_the_next_sign_in(self):
        youtube = self.pub.platform("youtube")
        self.assertNotIn(MANAGE, youtube.auth_params({"id": "c"}, "http://127.0.0.1:1/", "s", "c")["scope"])
        self.pub.releases.set_links({"series": "Seerah", "playlist": True})
        self.assertTrue(self.api.settings["youtube_manage"])
        self.assertIn(MANAGE, youtube.auth_params({"id": "c"}, "http://127.0.0.1:1/", "s", "c")["scope"])

    def test_without_the_permission_the_extras_become_studio_lines(self):
        self.sign_in(scope=" ".join(platforms.YouTube.SCOPES))
        self.pub.releases.set_links({"series": "Seerah", "playlist": True, "language": "ur", "captions": True})
        package = self.publish("Seerah 1")
        self.assertEqual(self.made("POST", "/youtube/v3/playlist"), [])
        self.assertEqual(self.made("POST", "/upload/youtube/v3/captions"), [])
        self.assertTrue(any("sign in to YouTube again" in note for note in package["notes"]), package["notes"])
        self.assertIn("Add this video to the playlist 'Seerah'.", package["checklist"])
        self.assertTrue(any(line.startswith("Upload your captions as the Urdu caption track")
                            for line in package["checklist"]))
        self.sign_in(scope=" ".join(platforms.YouTube.SCOPES + (MANAGE,)))
        self.assertTrue(self.pub.platform("youtube").can_manage("UCmain"))

    def test_a_refused_extra_never_fails_the_upload(self):
        self.transport.routes[("POST", "/upload/youtube/v3/captions")] = Response(
            403, body={"error": {"code": 403, "message": "Insufficient Permission",
                                 "errors": [{"reason": "insufficientPermissions"}]}})
        self.pub.releases.set_links({"language": "ur", "captions": True})
        package = self.publish("Talk")
        self.assertEqual(package["state"], "uploaded")
        self.assertTrue(any("youtube.force-ssl" in note for note in package["notes"]), package["notes"])


# ----------------------------------------------------------------------------- the composer's fields
class ComposerTests(LinkingTestCase):
    def setUp(self):
        super().setUp()
        from PySide6.QtWidgets import QApplication
        from unittest.mock import patch
        self.app = QApplication.instance() or QApplication([])
        patcher = patch("job_queue.set_thread_execution_state", side_effect=lambda flags: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_composer_keeps_the_links_of_this_video(self):
        panel = base.load_module("panel").PublishPanel(self.api, self.pub)
        self.addCleanup(panel.deleteLater)
        box = panel.release_box
        self.assertIn("1 video(s) were made from this one", box.links_note.text())
        box.intent_buttons["export"].setChecked(True)
        box.series_edit.setText("Seerah")
        box.playlist_tick.setChecked(True)
        box.language_combo.setCurrentIndex(box.language_combo.findData("ur"))
        box.captions_tick.setChecked(True)
        box.local_titles["en"].setText("Patience")
        self.assertTrue(box.save_intent(), panel.status.text())
        kept = self.pub.releases.links()["options"]
        self.assertEqual((kept["series"], kept["part"], kept["playlist"], kept["language"], kept["captions"]),
                         ("Seerah", 1, True, "ur", True))
        self.assertEqual(kept["localizations"], {"en": {"title": "Patience", "description": ""}})
        box.series_edit.setText("")
        box.load_intent()
        self.assertEqual(box.series_edit.text(), "Seerah", "shown again from what was kept")
        self.assertEqual(box.local_titles["en"].text(), "Patience")
        box.playlist_tick.setChecked(True)
        box.series_edit.setText("")
        self.assertFalse(box.save_intent(), "a playlist without a series is refused with a sentence")
        self.assertLessEqual(panel.minimumSizeHint().width(), 360, "the composer fits the docked panel")
        self.open(SHORT)
        box.load_intent()
        self.assertIn("is a Short of 'Sequence 1' from 0:08", box.links_note.text())


if __name__ == "__main__":
    unittest.main()
