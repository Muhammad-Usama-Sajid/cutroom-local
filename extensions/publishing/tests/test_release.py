"""Publishing to four platforms with one final approval and a persistent queue (plan v2 B11; decisions S02, S03,
Q10, Q11; docs/PUBLISHING.md section 9): Instagram and Facebook waiting for the owner's Meta accounts with their
manual export, the texts per platform (the video's AI mode through api.providers.for_video, or this PC), the intent
kept per video, nothing uploaded before the one approval, the export audit's override in the approval, the queue
(local and platform schedules, retries, a restart, Retry and Cancel, Windows kept awake), the Extension API v2.5
calls and the window's video_provider, and the panel's plan, approval, queue and Meta setup box.

No network: the platforms run on the fake transport (its calls are counted), the api is test_publishing's stand-in.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from . import test_publishing as base
from .test_publishing import FakeAPI, FakeProviders, ScriptedProvider, host_editor  # noqa: F401

publishing = base.publishing
platforms = publishing.platforms
checks = publishing.checks
release = base.load_module("release")
PublishError = publishing.PublishError
Response = platforms.Response
KIB = 1024
_MEDIA_DIR = tempfile.TemporaryDirectory(prefix="publishing-release-media-")


def setUpModule():
    """This module's own two exports (test_publishing's are removed with its module)."""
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


ANSWER = {"platforms": [
    {"platform": "youtube", "title": "How <I> edit a talk", "description": "A walk through the edit.",
     "hashtags": ["editing", "#Cuts"], "tags": ["video editing", "talk"]},
    {"platform": "instagram", "title": "Edit a talk in a minute", "description": "The quick way.",
     "hashtags": ["#reels", "editing"], "tags": ["dropped"]}]}
AUDIT = {"id": "a1", "time": "2026-11-12 21:00:00", "project_id": "", "status": "warned",
         "left": [{"id": "black:3000", "text": "A black frame at 0:03."}],
         "override": {"by": "owner", "time": "2026-11-12 21:01:00", "ids": ["black:3000"]}}


class RoutedProviders(FakeProviders):
    """The stand-in providers with Extension API v2.5's for_video (the video's mode and budget)."""

    def __init__(self, scripted=None, *, leaves_pc=False, refuse=""):
        super().__init__(scripted, chosen="claude" if leaves_pc else "ollama")
        self.leaves_pc = leaves_pc
        self.refuse = refuse
        self.routed = []

    def for_video(self, task="plan"):
        self.routed.append((task, threading.current_thread().name))
        if self.refuse:
            raise ValueError(self.refuse)
        return {"provider": self.scripted, "choice": {"provider": self.chosen, "model": "m", "endpoint": ""},
                "mode": "paid" if self.leaves_pc else "local", "leaves_pc": self.leaves_pc,
                "title": "Claude" if self.leaves_pc else "Ollama"}


class FailingProvider:
    def __init__(self, error):
        self.error = error

    def complete_json(self, system, prompt, schema):
        raise self.error


def iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).astimezone().isoformat(timespec="seconds")


class ReleaseTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="publishing-release-")
        self.root = Path(self.temporary.name)
        self.api = FakeAPI(self.root, host_editor(), kit={"name": "Kit", "tags": ["cutroom"]})
        self.now = time.time()

    def tearDown(self):
        self.temporary.cleanup()

    def pub(self, routes=None, **options):
        self.transport = platforms.FakeTransport(routes or {})
        pub = publishing.Publisher(self.api, self.transport, platform_options=options)
        pub._releases = release.Releases(pub, clock=lambda: self.now)
        return pub

    @staticmethod
    def sign_in(pub, ident, account="acct"):
        platform = pub.platform(ident)
        platform.set_client("client", "secret")
        platform._store_token(account, {"access_token": "ACCESS", "refresh_token": "R", "expires_at": 4e9})
        platform._save_accounts([{"id": account, "title": "Main", "long_uploads": "allowed"}])

    @staticmethod
    def youtube_routes(video_id="vid-1", broken=None):
        session = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&upload_id=S1"
        state = {"received": bytearray()}

        def put(call):
            if broken is not None and broken["on"]:
                return Response(503)
            content_range = call["headers"]["Content-Range"]
            if not content_range.startswith("bytes */"):
                state["received"].extend(call["data"])
            size = int(content_range.rsplit("/", 1)[1]) if not content_range.endswith("/*") else 0
            if size and len(state["received"]) >= size:
                return Response(200, body={"id": video_id})
            return Response(308, {"Range": f"bytes=0-{len(state['received']) - 1}"} if state["received"] else {})
        return {("POST", "/upload/youtube/v3/videos"): Response(200, {"Location": session}),
                ("PUT", "upload_id=S1"): put, ("POST", "/thumbnails/set"): Response(200)}, state


# ----------------------------------------------------------------------------- Instagram and Facebook (Q10)
class MetaPlatformTests(ReleaseTestCase):
    def test_instagram_and_facebook_wait_for_the_meta_accounts_with_their_setup_steps(self):
        pub = self.pub()
        listed = {item["id"]: item for item in pub.platforms()}
        self.assertEqual(list(listed), ["youtube", "tiktok", "instagram", "facebook", "folder"])
        for ident in ("instagram", "facebook"):
            record = listed[ident]
            self.assertEqual(record["pending"], "Waiting for your Meta accounts")
            self.assertFalse(record["live"])
            self.assertFalse(record["needs_sign_in"], "nothing to sign in to before the live upload exists")
            self.assertEqual([step["id"] for step in record["setup"]], ["page", "instagram", "app"])
            self.assertTrue(all(step["how"] and not step["done"] for step in record["setup"]))
            self.assertEqual(record["scheduling"], "local")
            self.assertFalse(record["has_keys"])
            self.assertIn("Meta", record["registration"])
        pub.set_client("instagram", "1234567890", "app-secret")
        self.api.settings.set("meta_setup", {"page": True})
        record = next(item for item in pub.platforms() if item["id"] == "instagram")
        self.assertTrue(record["has_keys"])
        self.assertEqual([step["done"] for step in record["setup"]], [True, False, True], "the app step: the keys")
        with patch.object(platforms.Instagram, "live", True), self.assertRaises(PublishError) as caught:
            pub.platform("instagram").upload({}, base.MEDIA["loud"])
        self.assertIn("not built yet", str(caught.exception), "switched on, the live upload says it is not built")
        self.assertEqual(self.transport.calls, [], "no network")

    def test_the_manual_export_writes_the_reel_and_its_caption_to_paste(self):
        pub = self.pub()
        package = pub.prepare("instagram", {"title": "My reel", "description": "The quick way."})
        self.assertEqual(package["target"], publishing.VERTICAL, "Reels are 9:16")
        self.assertEqual((package["width"], package["height"]), (1080, 1920))
        result = pub.publish(package["id"], upload_anyway=["spelling:wacthing"])
        self.assertEqual(result["state"], "written")
        folder = Path(result["folder"])
        self.assertRegex(folder.name, r"-instagram-my-reel$")
        names = sorted(path.name for path in folder.iterdir())
        for name in ("caption.txt", "description.txt", "how-to-post.txt", "metadata.json", "my-reel.mp4",
                     "thumbnail.png"):
            self.assertIn(name, names)
        caption = (folder / "caption.txt").read_text(encoding="utf-8")
        for words in ("My reel", "The quick way.", "#cutroom"):
            self.assertIn(words, caption)
        self.assertNotIn("0:12 Part two", caption, "no chapters in a caption")
        how = (folder / "how-to-post.txt").read_text(encoding="utf-8")
        self.assertIn("caption.txt", how)
        self.assertIn("Reel", how)
        self.assertEqual(self.api.exports[-1]["settings"]["target"], publishing.VERTICAL)
        stored = pub.packages()[0]
        self.assertEqual(stored["state"], "written")
        self.assertTrue(any("post by hand" in note for note in stored["notes"]))
        with self.assertRaises(PublishError) as caught:
            pub.publish(package["id"])
        self.assertIn("published already", str(caught.exception))
        self.assertEqual(self.transport.calls, [])

    def test_facebook_posts_a_short_vertical_video_as_a_reel_and_the_rest_as_a_page_video(self):
        facebook = platforms.Facebook(self.api)
        self.assertEqual(facebook.kind({"width": 1080, "height": 1920, "duration_ms": 60_000}), "reel")
        self.assertEqual(facebook.kind({"width": 1080, "height": 1920, "duration_ms": 120_000}), "video")
        self.assertEqual(facebook.kind({"width": 1920, "height": 1080, "duration_ms": 30_000}), "video")
        package = self.pub().prepare("facebook", {"title": "Page video"})
        self.assertEqual(package["target"], "YouTube / web 1080p", "a wide video stays wide on Facebook")

    def test_the_limits_of_instagram_and_facebook(self):
        def limits(platform, **values):
            package = {"title": values.pop("title", "T"), "caption": values.pop("caption", "T"),
                       "hashtags": values.pop("hashtags", [])}
            ctx = checks.Context(package=package, platform=platform, limits=dict(platforms.PLATFORMS[platform].LIMITS),
                                 **values)
            return {item["id"] for item in checks.platform_limits(ctx) if not item.get("ok")}
        self.assertEqual(limits("instagram", duration_ms=30_000, width=1080, height=1920), set())
        self.assertEqual(limits("instagram", duration_ms=30_000, width=1920, height=1080), {"limit:reels_shape"})
        self.assertEqual(limits("instagram", duration_ms=2_000, width=1080, height=1920), {"limit:too_short"})
        self.assertEqual(limits("instagram", duration_ms=16 * 60_000, width=1080, height=1920), {"limit:length"})
        self.assertEqual(limits("instagram", duration_ms=30_000, width=1080, height=1920, caption="x" * 2201),
                         {"limit:caption"})
        self.assertEqual(limits("instagram", duration_ms=30_000, width=1080, height=1920,
                                hashtags=[f"#t{n}" for n in range(31)]), {"limit:hashtags"})
        self.assertEqual(limits("facebook", duration_ms=30_000, width=1920, height=1080), set())
        self.assertEqual(limits("facebook", duration_ms=30_000, width=1920, height=1080, title="x" * 256),
                         {"limit:title"})


# ----------------------------------------------------------------------------- the texts per platform (S02, Q11)
class TextsTests(ReleaseTestCase):
    TALK = ("Today I show how I edit a talk quickly. Editing a talk needs clean cuts. The cuts follow the words, "
            "and editing goes fast.")
    CHAPTERS = [{"at_ms": 0, "title": "Intro"}, {"at_ms": 12000, "title": "Part two"},
                {"at_ms": 22000, "title": "Part three"}]

    def test_keywords_in_any_script(self):
        self.assertEqual(release.keywords("Editing editing fast cuts. The cuts are fast and editing is fun", 3),
                         ["Editing", "fast", "cuts"])
        self.assertEqual(release.keywords("ایڈیٹنگ ایڈیٹنگ اور ویڈیو میں", 2), ["ایڈیٹنگ", "ویڈیو"])

    def test_the_local_texts_come_from_the_transcript_and_the_chapters(self):
        youtube = release.local_texts("youtube", self.TALK, self.CHAPTERS, "My video")
        self.assertEqual(youtube["title"], "Today I show how I edit a talk quickly.")
        self.assertIn("In this video: Part two, Part three.", youtube["description"])
        self.assertEqual(len(youtube["hashtags"]), 3)
        self.assertIn("#Talk", youtube["hashtags"], "the most frequent word")
        self.assertTrue(youtube["tags"])
        tiktok = release.local_texts("tiktok", self.TALK, self.CHAPTERS, "Edit fast")
        self.assertEqual(tiktok["title"], "Edit fast", "the owner's working title is kept")
        self.assertEqual(tiktok["tags"], [], "only YouTube has search tags")
        self.assertEqual(len(tiktok["hashtags"]), 4)
        self.assertEqual(len(release.local_texts("instagram", self.TALK, [], "T")["hashtags"]), 6)

    def test_one_request_writes_every_platform_and_a_missing_one_is_written_here(self):
        provider = ScriptedProvider([deepcopy(ANSWER)])
        written, source = release.write_texts(["youtube", "instagram", "tiktok"], self.TALK, self.CHAPTERS,
                                              "Working", 32000, provider)
        system, prompt, schema = provider.requests[0]
        for ident in ("youtube:", "instagram:", "tiktok:"):
            self.assertIn(ident, system, "the rules of each platform asked")
        self.assertNotIn("facebook:", system)
        self.assertIn("0:12 Part two", prompt)
        self.assertIn("edit a talk quickly", prompt)
        self.assertEqual(schema, release.TEXTS_SCHEMA)
        self.assertEqual(written["youtube"]["title"], "How I edit a talk", "no < >")
        self.assertEqual(written["youtube"]["hashtags"], ["#editing", "#Cuts"])
        self.assertEqual(written["youtube"]["tags"], ["video editing", "talk"])
        self.assertEqual(written["instagram"]["tags"], [], "no tags outside YouTube")
        self.assertEqual(written["tiktok"], release.local_texts("tiktok", self.TALK, self.CHAPTERS, "Working"))
        self.assertIn("tiktok written on this PC", source)

    def test_a_failing_model_or_the_budget_falls_back_to_this_pc_and_says_so(self):
        written, source = release.write_texts(["youtube"], self.TALK, [], "T", 1000,
                                              FailingProvider(RuntimeError("The server is not running")))
        self.assertIn("did not answer", source)
        self.assertEqual(written["youtube"], release.local_texts("youtube", self.TALK, [], "T"))
        _written, source = release.write_texts(["youtube"], self.TALK, [], "T", 1000,
                                               FailingProvider(InterruptedError("Stopped at this video's budget.")))
        self.assertIn("Stopped at this video's budget.", source)
        self.assertIn("written on this PC", source)
        _written, source = release.write_texts(["youtube"], self.TALK, [], "T", 1000, None)
        self.assertEqual(source, release.LOCAL_SOURCE)

    def test_the_texts_are_written_in_the_videos_title_language_and_youtube_gets_the_others(self):
        """The owner's answer R14: the first title language is the language of the texts; the others become the
        YouTube titles in other languages (localizations)."""
        answer = deepcopy(ANSWER)
        answer["platforms"][0]["localizations"] = [
            {"language": "ur", "title": "صبر <کے> ساتھ", "description": "ایک بیان۔"},
            {"language": "ar", "title": "not asked", "description": ""}, {"language": "en", "title": "the main one"}]
        provider = ScriptedProvider([answer])
        written, source = release.write_texts(["youtube", "instagram"], self.TALK, [], "T", 32000, provider,
                                              ["en", "ur"])
        system, _prompt, schema = provider.requests[0]
        self.assertIn("Write in English: the language chosen for this video's titles.", system)
        self.assertNotIn(release.TRANSCRIPT_LANGUAGE, system)
        self.assertIn("in Urdu (the video's other title languages)", system)
        self.assertIn("never quote or translate a Quran verse", system)
        self.assertEqual(schema, release.LOCALIZED_SCHEMA)
        self.assertEqual(written["youtube"]["localizations"],
                         {"ur": {"title": "صبر کے ساتھ", "description": "ایک بیان۔"}})
        self.assertNotIn("localizations", written["instagram"])
        self.assertNotIn("No YouTube title", source)
        provider = ScriptedProvider([deepcopy(ANSWER), deepcopy(ANSWER)])
        release.write_texts(["youtube"], self.TALK, [], "T", 1000, provider, ["ur"])
        release.write_texts(["youtube"], self.TALK, [], "T", 1000, provider, [])
        (one, _one_prompt, one_schema), (old, _old_prompt, old_schema) = provider.requests
        self.assertIn("Write in Urdu", one)
        self.assertEqual((one_schema, old_schema), (release.TEXTS_SCHEMA, release.TEXTS_SCHEMA), "one language")
        self.assertIn(release.TRANSCRIPT_LANGUAGE, old, "none stored: as before")
        written, source = release.write_texts(["youtube"], self.TALK, [], "T", 1000, None, ["ur", "en"])
        self.assertNotIn("localizations", written["youtube"])
        self.assertIn("No YouTube title in English was written", source)


# ----------------------------------------------------------------------------- the intent, the approval (S03, Q11)
class ReleaseFlowTests(ReleaseTestCase):
    def test_the_intent_is_kept_per_video_and_refusals_are_sentences(self):
        releases = self.pub().releases
        self.assertIsNone(releases.intent())
        for intent, chosen, when in (("bogus", ["youtube"], ""), ("now", [], ""), ("now", ["myspace"], ""),
                                     ("schedule", ["tiktok"], ""), ("schedule", ["tiktok"], iso(self.now + 60))):
            with self.assertRaises(PublishError):
                releases.set_intent(intent, chosen, when)
        kept = releases.set_intent("now", ["instagram", "youtube"])
        self.assertEqual(kept["platforms"], ["youtube", "instagram"])
        self.assertEqual(releases.intent()["intent"], "now")
        self.assertIsNone(releases.intent(project_id="another-video"), "asked again for another video")
        self.assertEqual(releases.set_intent("export", [])["platforms"], [], "export only needs no platform")

    def test_nothing_is_uploaded_before_the_one_approval_and_then_nothing_is_asked_again(self):
        routes, sent = self.youtube_routes()
        pub = self.pub(routes, youtube={"chunk_size": 256 * KIB})
        releases = pub.releases
        talk = self.api.editor.project.source("src-talk")
        talk.transcript = [[0, 4000, "Today I show how I edit a talk quickly."]]
        releases.set_intent("now", ["youtube", "instagram"])
        plan = releases.start()
        self.assertEqual((plan["state"], sorted(plan["packages"])), ("preparing", ["instagram", "youtube"]))
        self.assertEqual(self.api.exports, [], "nothing exported yet")
        self.api.providers = RoutedProviders(ScriptedProvider([deepcopy(ANSWER)]), leaves_pc=True)
        words = releases.texts_ready()
        self.assertEqual(self.api.providers.routed, [("publishing", threading.current_thread().name)],
                         "the video's AI mode, asked on the UI thread")
        self.assertIn("paid AI, within this video's budget", words)
        ready = releases.make_ready(plan["id"])
        self.assertEqual(ready["state"], "ready")
        self.assertIn("edit a talk quickly", self.api.providers.scripted.requests[0][1], "from the transcript")
        self.assertEqual([export["settings"]["target"] for export in self.api.exports],
                         ["YouTube / web 1080p", publishing.VERTICAL], "one export per target")
        self.assertIn("Written by the AI model", ready["texts_source"])
        youtube = pub.get(plan["packages"]["youtube"])
        self.assertEqual(youtube["title"], "How I edit a talk")
        self.assertEqual(youtube["hashtags"], ["#cutroom", "#editing", "#Cuts"], "the Brand Kit's first")
        self.assertEqual(pub.get(plan["packages"]["instagram"])["title"], "Edit a talk in a minute")
        self.assertEqual((releases.queue(), releases.next_due()), ([], None), "no queue item before the approval")
        self.assertEqual(self.transport.calls, [], "nothing sent before the approval")

        project_id = self.api.editor.project.id
        self.api.export_audits = lambda key: [dict(AUDIT, project_id=key)] if key == project_id else []
        view = releases.approval(plan["id"])
        self.assertEqual([row["platform"] for row in view["rows"]], ["youtube", "instagram"])
        self.assertEqual(view["button"], "Approve and publish")
        self.assertIn("You kept that export anyway on 2026-11-12 21:01:00", view["audit_words"])
        self.assertIn("A black frame at 0:03.", view["audit_words"])
        instagram = next(row for row in view["rows"] if row["platform"] == "instagram")
        self.assertIn("post by hand", instagram["when"])
        self.assertIn("#reels", instagram["caption"])
        self.assertEqual({item["id"] for item in instagram["findings"]}, {"spelling:wacthing"})

        releases.edit(plan["id"], "instagram", {"title": "My own title", "hashtags": "#mine #reels"})
        self.assertEqual(pub.get(plan["packages"]["instagram"])["title"], "My own title")
        with self.assertRaises(PublishError) as caught:
            releases.approve(plan["id"])
        self.assertIn("Not approved", str(caught.exception))
        self.assertIn("Upload anyway", str(caught.exception))
        accepted = {"youtube": ["spelling:wacthing"], "instagram": ["spelling:wacthing"]}
        with self.assertRaises(PublishError) as caught:
            releases.approve(plan["id"], accepted)
        self.assertIn("app keys", str(caught.exception), "an online platform must be ready before the approval")
        self.assertEqual(releases.queue(), [])
        self.sign_in(pub, "youtube")
        approved = releases.approve(plan["id"], accepted)
        self.assertEqual(approved["state"], "approved")
        self.assertEqual(approved["approval"]["audit"]["override"]["ids"], ["black:3000"], "the override recorded")
        self.assertEqual(approved["approval"]["by"], "owner")
        self.assertEqual([(item["platform"], item["kind"], item["status"]) for item in approved["items"]],
                         [("youtube", "upload", "waiting"), ("instagram", "manual", "waiting")])
        with self.assertRaises(PublishError):
            releases.approve(plan["id"], accepted)

        notices = []
        while (due := releases.next_due()) is not None:
            notices.append(releases.run_item(*due)["notice"])
        self.assertIn("YouTube: published (https://www.youtube.com/watch?v=vid-1).", notices)
        self.assertTrue(any(notice.startswith("Instagram: written for you to post by hand") for notice in notices))
        self.assertEqual(len(self.transport.made("POST", "/upload/youtube/v3/videos")), 1)
        self.assertEqual(bytes(sent["received"]), base.MEDIA["loud"].read_bytes(), "the approved file was sent")
        self.assertEqual(len(self.api.exports), 2, "no new export after the approval")
        self.assertEqual(releases.store().get(plan["id"])["state"], "done")
        self.assertEqual({item["status"] for item in releases.queue()}, {"done"})

    def test_the_videos_title_languages_reach_the_texts_and_youtubes_localizations(self):
        """R14 end to end: the languages kept by the core's ledger, the texts in the first, the others as YouTube's
        titles in other languages - in the package, in the composer's links and in the approval."""
        import ai_budget
        pub = self.pub()
        releases = pub.releases
        project_id = self.api.editor.project.id
        ai_budget.VideoLedger(self.root).set_languages(project_id, ["ur", "en"], ["ur"])
        self.api.editor.project.source("src-talk").transcript = [[0, 4000, "Today I show how I edit a talk quickly."]]
        releases.set_intent("export", ["youtube"])
        plan = releases.start()
        answer = deepcopy(ANSWER)
        answer["platforms"][0]["localizations"] = [{"language": "en", "title": "Editing a talk", "description": "How."}]
        self.api.providers = RoutedProviders(ScriptedProvider([answer]))
        releases.texts_ready()
        releases.make_ready(plan["id"])
        self.assertIn("Write in Urdu", self.api.providers.scripted.requests[0][0])
        package = pub.get(plan["packages"]["youtube"])
        localized = {"en": {"title": "Editing a talk", "description": "How."}}
        self.assertEqual((package["link"]["options"]["language"], package["link"]["options"]["localizations"]),
                         ("ur", localized))
        self.assertEqual(releases.links()["options"]["localizations"], localized, "the composer shows them")
        self.assertEqual(releases.approval(plan["id"])["rows"][0]["localizations"], localized)
        sent, language = pub.linking.localizations(package, [])
        self.assertEqual((language, sent["en"]["title"]), ("ur", "Editing a talk"))

    def test_a_plan_is_replaced_until_approved_and_cancelled_with_its_packages(self):
        pub = self.pub()
        releases = pub.releases
        releases.set_intent("export", ["tiktok"])
        first = releases.start()
        second = releases.start()
        self.assertEqual(releases.store().get(first["id"])["state"], "cancelled")
        self.assertEqual([package["id"] for package in pub.packages()], [second["packages"]["tiktok"]])
        releases.make_ready(second["id"])
        self.assertEqual(releases.current()["id"], second["id"])
        releases.approve(second["id"], {"tiktok": ["spelling:wacthing"]})
        with self.assertRaises(PublishError) as caught:
            releases.start()
        self.assertIn("cancel it there first", str(caught.exception))
        releases.cancel(second["id"])
        item = releases.queue()[0]
        self.assertEqual(item["status"], "cancelled")
        self.assertEqual(releases.store().get(second["id"])["state"], "done", "every item finished")
        releases.retry(second["id"], "tiktok")
        self.assertEqual(releases.queue()[0]["status"], "waiting")
        self.assertEqual(releases.store().get(second["id"])["state"], "approved")
        self.assertEqual(self.transport.calls, [])


# ----------------------------------------------------------------------------- the queue (Q11)
class QueueTests(ReleaseTestCase):
    def test_a_local_schedule_waits_on_this_pc_and_windows_stays_awake_from_an_hour_before(self):
        pub = self.pub()
        releases = pub.releases
        at = self.now + 2 * 3600
        releases.set_intent("schedule", ["tiktok", "instagram"], iso(at))
        plan = releases.start()
        self.assertEqual(pub.get(plan["packages"]["tiktok"])["schedule"], "", "TikTok posts at once: local")
        releases.make_ready(plan["id"])
        self.sign_in(pub, "tiktok")
        view = releases.approval(plan["id"])
        self.assertEqual(view["button"], "Approve and schedule")
        tiktok = next(row for row in view["rows"] if row["platform"] == "tiktok")
        self.assertIn("while this PC and Cutroom are on", tiktok["when"])
        accepted = {ident: ["spelling:wacthing", "limit:shorts_shape"] for ident in plan["packages"]}
        approved = releases.approve(plan["id"], accepted)
        items = {item["platform"]: item for item in approved["items"]}
        self.assertEqual((items["tiktok"]["status"], items["tiktok"]["schedule"]), ("scheduled", "local"))
        self.assertEqual(items["tiktok"]["run_at"], datetime.fromisoformat(iso(at)).timestamp())
        self.assertEqual((items["instagram"]["status"], items["instagram"]["kind"]), ("waiting", "manual"))
        self.assertTrue(pub.get(plan["packages"]["instagram"])["post_at"])
        self.assertTrue(releases.wants_awake())
        self.assertEqual(releases.next_due(), (plan["id"], "instagram"))
        done = releases.run_item(plan["id"], "instagram")
        self.assertEqual(done["status"], "done")
        self.assertIn("5. Post it at", (Path(done["folder"]) / "how-to-post.txt").read_text(encoding="utf-8"))
        self.assertIsNone(releases.next_due(), "the scheduled ones wait for their time")
        self.assertFalse(releases.wants_awake(), "two hours ahead: Windows may sleep")
        self.now = at - 1800
        self.assertTrue(releases.wants_awake(), "within the hour")
        self.assertIsNone(releases.next_due())
        self.now = at + 1
        self.assertEqual(releases.next_due(), (plan["id"], "tiktok"))
        self.assertEqual(self.transport.calls, [], "nothing was sent before its time")

    def test_youtube_publishes_a_schedule_itself_without_the_audit(self):
        """Since 2 Nov 2026 an unverified YouTube app may schedule (publishAt): no approval tick is needed."""
        routes, _sent = self.youtube_routes("vid-s")
        pub = self.pub(routes, youtube={"chunk_size": 256 * KIB})
        releases = pub.releases
        at = self.now + 3 * 3600
        releases.set_intent("schedule", ["youtube"], iso(at))
        plan = releases.start()
        releases.make_ready(plan["id"])
        self.sign_in(pub, "youtube")
        row = releases.approval(plan["id"])["rows"][0]
        self.assertIn("YouTube publishes it at", row["when"])
        approved = releases.approve(plan["id"], {"youtube": ["spelling:wacthing"]})
        self.assertEqual((approved["items"][0]["status"], approved["items"][0]["schedule"]), ("waiting", "platform"))
        releases.run_item(plan["id"], "youtube")
        body = json.loads(self.transport.made("POST", "/upload/youtube/v3/videos")[0]["data"])
        self.assertEqual(body["status"]["publishAt"], iso(at))
        self.assertEqual(body["status"]["privacyStatus"], "private", "YouTube makes it public at publishAt")

    def test_the_privacy_and_the_ai_label_are_kept_per_video_and_shown_in_the_approval(self):
        routes, _sent = self.youtube_routes("vid-p")
        pub = self.pub(routes, youtube={"chunk_size": 256 * KIB})
        releases = pub.releases
        with self.assertRaises(PublishError):
            releases.set_intent("now", ["youtube"], privacy="secret")
        with self.assertRaises(PublishError):
            releases.set_intent("now", ["youtube"], ai_media="perhaps")
        kept = releases.set_intent("now", ["youtube", "tiktok"])
        self.assertEqual((kept["privacy"], kept["ai_media"]), ("private", "auto"), "private and automatic by default")
        releases.set_intent("now", ["youtube", "tiktok"], privacy="public", ai_media="yes")
        self.assertEqual((releases.intent()["privacy"], releases.intent()["ai_media"]), ("public", "yes"))
        talk = self.api.editor.project.source("src-talk")
        talk.protected_ranges = [[0, 2000]]          # A recitation: the dubbing reminder.
        plan = releases.start()
        youtube_package = pub.get(plan["packages"]["youtube"])
        self.assertEqual((youtube_package["privacy"], youtube_package["ai_media"]), ("public", "yes"))
        releases.make_ready(plan["id"])
        rows = {row["platform"]: row for row in releases.approval(plan["id"])["rows"]}
        self.assertIn("public", rows["youtube"]["privacy_words"])
        self.assertIn("private", rows["tiktok"]["privacy_words"], "TikTok stays private until its audit")
        self.assertIn("audit", rows["tiktok"]["privacy_words"])
        self.assertIn("AI-made label: on", rows["youtube"]["ai_words"])
        self.assertIn("containsSyntheticMedia", rows["youtube"]["ai_words"])
        self.assertEqual(len(rows["youtube"]["reminders"]), 1)
        self.assertIn("Publish manually", rows["youtube"]["reminders"][0])
        self.assertEqual(rows["tiktok"]["reminders"], [])
        for ident in ("youtube", "tiktok"):
            self.sign_in(pub, ident)
        releases.approve(plan["id"], {"youtube": ["spelling:wacthing"], "tiktok": ["spelling:wacthing"]})
        releases.run_item(plan["id"], "youtube")
        body = json.loads(self.transport.made("POST", "/upload/youtube/v3/videos")[0]["data"])
        self.assertEqual(body["status"]["privacyStatus"], "public")
        self.assertIs(body["status"]["containsSyntheticMedia"], True)

    def test_a_failed_upload_is_tried_again_three_times_then_waits_for_retry(self):
        broken = {"on": True}
        routes, _sent = self.youtube_routes("vid-r", broken)
        pub = self.pub(routes, youtube={"chunk_size": 256 * KIB})
        releases = pub.releases
        releases.set_intent("now", ["youtube"])
        plan = releases.start()
        releases.make_ready(plan["id"])
        self.sign_in(pub, "youtube")
        releases.approve(plan["id"], {"youtube": ["spelling:wacthing"]})
        for attempt, wait in enumerate(release.RETRY_AFTER_S, start=1):
            item = releases.run_item(plan["id"], "youtube")
            self.assertEqual((item["status"], item["attempts"]), ("retry", attempt))
            self.assertAlmostEqual(item["run_at"], self.now + wait, places=3)
            self.assertIn("tries again", item["notice"])
            self.assertIsNone(releases.next_due())
            self.now = item["run_at"] + 1
            self.assertEqual(releases.next_due(), (plan["id"], "youtube"))
        item = releases.run_item(plan["id"], "youtube")
        self.assertEqual(item["status"], "failed")
        self.assertIn("Press Retry", item["notice"])
        self.assertEqual(releases.store().get(plan["id"])["state"], "failed")
        self.assertIsNone(releases.next_due())
        releases.retry(plan["id"], "youtube")
        broken["on"] = False
        item = releases.run_item(*releases.next_due())
        self.assertEqual((item["status"], item["url"]), ("done", "https://www.youtube.com/watch?v=vid-r"))
        self.assertEqual(len(self.transport.made("POST", "/upload/youtube/v3/videos")), 1, "the session resumed")

    def test_the_queue_survives_a_restart_and_an_interrupted_item_goes_again(self):
        pub = self.pub()
        releases = pub.releases
        releases.set_intent("export", ["tiktok"])
        plan = releases.start()
        releases.make_ready(plan["id"])
        releases.approve(plan["id"], {"tiktok": ["spelling:wacthing"]})
        releases.store().update_item(plan["id"], "tiktok", status="running")
        again = publishing.Publisher(self.api, platforms.FakeTransport()).releases
        item = again.queue()[0]
        self.assertEqual((item["status"], item["interrupted"]), ("waiting", True))
        self.assertIn("Cutroom closed", item["message"])
        done = again.run_item(*again.next_due())
        folder = Path(done["folder"])
        self.assertRegex(folder.name, r"-tiktok-")
        self.assertIn("#cutroom", (folder / "caption.txt").read_text(encoding="utf-8"))
        self.assertTrue(done["notice"].startswith("TikTok: written to a folder"))
        self.assertEqual(again.store().get(plan["id"])["state"], "done")

    def test_cancel_an_item_before_it_runs(self):
        pub = self.pub()
        releases = pub.releases
        releases.set_intent("schedule", ["tiktok"], iso(self.now + 7200))
        plan = releases.start()
        releases.make_ready(plan["id"])
        self.sign_in(pub, "tiktok")
        releases.approve(plan["id"], {"tiktok": ["spelling:wacthing"]})
        releases.cancel_item(plan["id"], "tiktok")
        self.assertEqual(releases.queue()[0]["status"], "cancelled")
        with self.assertRaises(PublishError):
            releases.cancel_item(plan["id"], "tiktok")
        self.assertIn("cancelled", releases.item_words(releases.queue()[0]))


# ----------------------------------------------------------------------------- Extension API v2.5 and the window
class ExtensionApiTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="publishing-api-")
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def api_for(self, host, permissions):
        from extensions import ExtensionManager
        folder = self.root / "pkg" / "probe"
        folder.mkdir(parents=True)
        (folder / "extension.json").write_text(json.dumps({
            "id": "probe", "name": "Probe", "version": "1", "api_version": 2, "entry": "main.py",
            "cutroom_versions": ">=0.1,<99", "permissions": permissions, "self_check": False}), encoding="utf-8")
        (folder / "main.py").write_text("API = None\n\ndef activate(api):\n    global API\n    API = api\n",
                                        encoding="utf-8")
        manager = ExtensionManager(self.root / "data" / "extensions", host)
        record = manager.install(folder)
        self.assertEqual(record.error, "", record.error)
        return record.module.API

    def test_for_video_hands_on_the_windows_routed_provider_and_its_refusals(self):
        from extensions import ExtensionError

        class Host:
            def __init__(self):
                self.asked = []
                self.refuse = ""
                self.auto_edit = type("AutoEdit", (), {"settings": object()})()
                self.provider = ScriptedProvider([])

            def show_status(self, text):
                pass

            def video_provider(self, task):
                self.asked.append(task)
                if self.refuse:
                    raise ValueError(self.refuse)
                return {"provider": self.provider, "choice": {"provider": "openai", "model": "gpt", "endpoint": ""},
                        "mode": "paid"}
        host = Host()
        api = self.api_for(host, ["model_providers"])
        made = api.providers.for_video("publishing")
        self.assertIs(made["provider"], host.provider)
        self.assertEqual((made["mode"], made["leaves_pc"], made["choice"]["provider"]), ("paid", True, "openai"))
        self.assertEqual(host.asked, ["publishing"])
        host.refuse = "You did not allow sending text to OpenAI; nothing was sent."
        with self.assertRaises(ExtensionError) as caught:
            api.providers.for_video("publishing")
        self.assertIn("nothing was sent", str(caught.exception))
        bare = self.api_for_without_permission()
        with self.assertRaises(ExtensionError):
            bare.providers.for_video("publishing")

    def api_for_without_permission(self):
        from extensions import ExtensionManager
        folder = self.root / "pkg" / "bare"
        folder.mkdir(parents=True)
        (folder / "extension.json").write_text(json.dumps({
            "id": "bare", "name": "Bare", "version": "1", "api_version": 2, "entry": "main.py",
            "cutroom_versions": ">=0.1,<99", "permissions": ["commands"], "self_check": False}), encoding="utf-8")
        (folder / "main.py").write_text("API = None\n\ndef activate(api):\n    global API\n    API = api\n",
                                        encoding="utf-8")
        host = type("Host", (), {"show_status": lambda self, text: None})()
        return ExtensionManager(self.root / "data2" / "extensions", host).install(folder).module.API

    def test_export_audits_read_the_log_with_the_owners_override(self):
        import export_audit
        from extensions import ExtensionError
        host = type("Host", (), {"show_status": lambda self, text: None})()
        api = self.api_for(host, ["read_project"])
        log = export_audit.AuditLog(self.root / "data")
        project = type("P", (), {"id": "p1", "name": "Talk", "sequence_name": "Main"})()
        other = type("P", (), {"id": "p2", "name": "Other", "sequence_name": "Main"})()
        first = log.add({"status": "warned", "left": [{"id": "loudness", "text": "Too quiet."}]}, project=project,
                        file="a.mp4", source="export")
        log.add({"status": "passed"}, project=other, file="b.mp4", source="export")
        log.answer(first, "anyway")
        log.add({"status": "passed"}, project=project, file="c.mp4", source="export")
        found = api.export_audits("p1")
        self.assertEqual([record["file"] for record in found], ["c.mp4", "a.mp4"], "newest first")
        self.assertEqual(found[1]["override"]["ids"], ["loudness"])
        self.assertNotIn("override", found[0])
        self.assertEqual(len(api.export_audits()), 3)
        with self.assertRaises(ExtensionError):
            api.export_audits("p1", limit=0)

    def test_the_windows_video_provider_routes_the_task_and_guards_a_paid_one_with_the_budget(self):
        from ai_budget import BudgetStop, GuardedProvider, VideoLedger
        import main_window
        ledger = VideoLedger(self.root)
        raw = ScriptedProvider([{"title": "x"}])

        class Settings:
            def __init__(self):
                self.routed = []

            def routed_choice(self, task, mode):
                self.routed.append((task, mode))
                return {"provider": "openai" if mode == "paid" else "ollama", "model": "gpt-5-mini", "endpoint": ""}

        class AutoEdit:
            def __init__(self):
                self.settings = Settings()
                self.ledger = ledger
                self.mode = ("paid", 0.000001)
                self.consent = True

            def video_mode(self):
                return self.mode

            def _consent(self, provider_id, what="text"):
                return self.consent

            def _raw(self, task, choice):
                return raw

            def _ask_budget(self, estimate, spent, budget):
                return "cancel", None

        window = type("Window", (), {})()
        window.auto_edit = AutoEdit()
        window.editor = type("Editor", (), {"project": type("P", (), {"id": "vid", "name": "Talk"})()})()
        made = main_window.MainWindow.video_provider(window, "publishing")
        self.assertIsInstance(made["provider"], GuardedProvider)
        self.assertEqual((made["mode"], made["choice"]["provider"]), ("paid", "openai"))
        self.assertEqual(window.auto_edit.settings.routed, [("publishing", "paid")])
        ledger.set_mode("vid", "paid", 0.01)
        ledger.record("vid", {"usd": 0.01})
        with self.assertRaises(BudgetStop):
            made["provider"].complete_json("system", "prompt " * 50, {"type": "object"})
        self.assertEqual(raw.requests, [], "nothing sent past the budget")
        window.auto_edit.mode = ("local", 1.0)
        self.assertIs(main_window.MainWindow.video_provider(window, "publishing")["provider"], raw, "local: as is")
        window.auto_edit.mode = ("paid", 1.0)
        window.auto_edit.consent = False
        with self.assertRaises(ValueError) as caught:
            main_window.MainWindow.video_provider(window, "publishing")
        self.assertIn("nothing was sent", str(caught.exception))
        window.auto_edit.mode = None
        with self.assertRaises(ValueError):
            main_window.MainWindow.video_provider(window, "publishing")


# ----------------------------------------------------------------------------- the panel
class PanelTests(ReleaseTestCase):
    def setUp(self):
        super().setUp()
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])
        self.awake = []
        patcher = patch("job_queue.set_thread_execution_state", side_effect=lambda flags: self.awake.append(flags))
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_panel(self, pub):
        panel_module = base.load_module("panel")
        panel = panel_module.PublishPanel(self.api, pub)
        panel.open_external = lambda url: self.opened.append(url.toLocalFile())
        panel.release_box.open_external = panel.open_external
        self.opened = []
        self.addCleanup(panel.deleteLater)
        return panel

    def test_the_plan_the_approval_and_the_queue_in_the_panel(self):
        pub = self.pub()
        panel = self.make_panel(pub)
        box = panel.release_box
        self.assertIn("Not chosen yet", box.intent_note.text())
        self.assertFalse(box.approval_box.isVisibleTo(panel))
        box.intent_buttons["now"].setChecked(True)
        box.platform_boxes["instagram"].setChecked(True)
        box.platform_boxes["facebook"].setChecked(True)
        self.assertTrue(box.save_intent())
        self.assertEqual(pub.releases.intent()["platforms"], ["instagram", "facebook"])
        box.get_ready()
        self.assertTrue(box.approval_box.isVisibleTo(panel), panel.status.text())
        self.assertEqual(sorted(box.rows), ["facebook", "instagram"])
        self.assertIn("written on this PC", box.source_label.text(), "no model routing in the stand-in api")
        self.assertIn("export audit has no record", box.audit_label.text())
        self.assertEqual(box.approve_button.text(), "Approve and publish")
        self.assertLessEqual(panel.minimumSizeHint().width(), 360, "the approval fits the docked panel")
        box.play()
        self.assertTrue(self.opened and self.opened[0].endswith(".mp4"))
        self.assertEqual(self.transport.calls, [])
        self.assertEqual(box.queue_list.count(), 0)
        self.assertFalse(box.approve(), "the spelling finding is open")
        self.assertIn("Not approved", panel.status.text())
        box.rows["instagram"]["title"].setText("Owner's own title")
        for row in box.rows.values():
            for tick in row["accepts"].values():
                tick.setChecked(True)
        self.assertTrue(box.approve())
        self.assertEqual(pub.get(pub.releases.store().all()[0]["packages"]["instagram"])["title"],
                         "Owner's own title", "the edited text was kept before the approval")
        self.assertEqual(box.queue_list.count(), 2)
        self.assertEqual({item["status"] for item in pub.releases.queue()}, {"done"}, "the queue ran at once")
        self.assertTrue(any("Written for you to post by hand" in box.queue_list.item(i).text()
                            for i in range(box.queue_list.count())))
        self.assertIn(0x80000000 | 0x00000001, self.awake, "kept awake while it ran")
        self.assertEqual(self.awake[-1], 0x80000000, "allowed to sleep again")
        self.assertFalse(box.approval_box.isVisibleTo(panel))
        panel.resize(360, 900)
        self.assertLessEqual(panel.minimumSizeHint().width(), 360)

    def test_the_composer_shows_each_steps_state_in_order(self):
        """Plan v2 B7: one page per video - intent, platforms, texts, checks, approve - with a strip that says
        which step is done, which is now, and which waits (or needs a fix)."""
        release_panel = base.load_module("release_panel")
        pub = self.pub()
        panel = self.make_panel(pub)
        box = panel.release_box
        self.assertEqual(box.strip.names, list(release_panel.STEPS))
        self.assertEqual(box.strip.states, ["now", "waiting", "waiting", "waiting", "waiting"])
        self.assertEqual(box.next_note.text(), release_panel.NEXT_WORDS["Intent"])
        box.intent_buttons["now"].setChecked(True)
        self.assertEqual(box.strip.states, ["done", "now", "waiting", "waiting", "waiting"])
        box.platform_boxes["instagram"].setChecked(True)
        self.assertTrue(box.save_intent())
        self.assertEqual(box.strip.states, ["done", "done", "now", "waiting", "waiting"])
        self.assertIn("Get it ready", box.next_note.text())
        box.platform_boxes["facebook"].setChecked(True)
        self.assertEqual(box.strip.states[1], "now", "A change after Save needs a Save again")
        box.get_ready()
        self.assertTrue(box.approval_box.isVisibleTo(panel), panel.status.text())
        self.assertEqual(box.strip.states, ["done", "done", "done", "now", "waiting"], "The spelling finding is open")
        self.assertIn("finding", box.checks_note.text())
        for ident in ("facebook", "instagram"):
            self.assertTrue(box.rows[ident]["box"].isVisibleTo(panel), "The texts, editable")
            self.assertTrue(box.rows[ident]["checks_box"].isVisibleTo(panel), "The checks, per platform")
            self.assertTrue(box.rows[ident]["accepts"], "Upload anyway for the spelling finding")
        for row in box.rows.values():
            for tick in row["accepts"].values():
                tick.setChecked(True)
        self.assertEqual(box.strip.states, ["done", "done", "done", "done", "now"])
        self.assertEqual(box.next_note.text(), release_panel.NEXT_WORDS["Approve"])
        self.assertIn("export audit has no record", box.audit_label.text(), "The audit's record at the approval")
        self.assertIs(box.approve_button.property("primary"), True)
        self.assertTrue(box.approve())
        self.assertEqual(box.strip.states, ["done"] * 5)
        self.assertIn("Approved", box.next_note.text())
        self.assertLessEqual(panel.minimumSizeHint().width(), 360)

    def test_the_composer_keeps_who_can_see_it_and_the_ai_label(self):
        pub = self.pub()
        panel = self.make_panel(pub)
        box = panel.release_box
        self.assertEqual((box.privacy_combo.currentData(), box.ai_combo.currentData()), ("private", "auto"))
        self.assertIn("2 November 2026", box.privacy_combo.toolTip())
        box.intent_buttons["now"].setChecked(True)
        box.platform_boxes["instagram"].setChecked(True)
        box.privacy_combo.setCurrentIndex(box.privacy_combo.findData("public"))
        box.ai_combo.setCurrentIndex(box.ai_combo.findData("yes"))
        self.assertTrue(box.save_intent())
        self.assertEqual((pub.releases.intent()["privacy"], pub.releases.intent()["ai_media"]), ("public", "yes"))
        box.privacy_combo.setCurrentIndex(0)
        box.load_intent()
        self.assertEqual(box.privacy_combo.currentData(), "public", "read back for this video")
        self.assertTrue(box.intent_saved)
        rows = panel.account_rows
        self.assertFalse(rows["youtube"]["approved"].isVisibleTo(panel), "YouTube needs no approval tick now")
        self.assertTrue(rows["tiktok"]["approved"].isVisibleTo(panel))
        self.assertLessEqual(panel.minimumSizeHint().width(), 360)

    def test_the_meta_setup_box(self):
        pub = self.pub()
        panel = self.make_panel(pub)
        meta = panel.meta_box
        self.assertTrue(meta.isVisibleTo(panel))
        self.assertIn("Waiting for your Meta accounts", meta.state_label.text())
        self.assertEqual(list(meta.ticks), ["page", "instagram", "app"])
        meta.ticks["page"].setChecked(True)
        self.assertEqual(self.api.settings["meta_setup"], {"page": True})
        meta.set_up_keys("1234", "secret")
        self.assertEqual(self.api.secrets.values["instagram.client_id"], "1234")
        self.assertEqual(self.api.secrets.values["facebook.client_id"], "1234")
        self.assertTrue(panel.meta_box.ticks["app"].isChecked(), "the app step is done once the keys are in")
        meta.open_developers()
        self.assertEqual(self.api.opened, ["https://developers.facebook.com/apps/"])


if __name__ == "__main__":
    unittest.main()
