"""The originality guard (combined report of 13 November 2026, rank 23; report 06 section 2.2): the score and its
reasons for an untouched clip of someone else's talk, a clip with the owner's voice-over and captions, captions only;
own recordings, another scholar's talk with and without permission, and a source not marked (strict, question 97);
a series of near-identical Shorts (repetitive); the two checks never block by default, strict blocking makes them
findings that "Upload anyway" accepts; the ownership store; the publisher's quick re-check and the composer's checks
step (the score, who recorded each source, the strict tick).

Real Project / Editor objects (no media is read: the guard works on the timeline); the publisher and the panel run on
test_publishing's stand-in api (no network).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import time
import unittest

from . import test_publishing as base
from .test_publishing import FakeAPI, host_editor  # noqa: F401
from effects import Graphic
from project import Editor, Project, Source

publishing = base.publishing
checks = publishing.checks
originality = checks.originality
release = base.load_module("release")
NOW = datetime(2026, 11, 13, 12, 0).astimezone()
_MEDIA_DIR = tempfile.TemporaryDirectory(prefix="publishing-originality-media-")


def setUpModule():
    """The stand-in api's export (as test_release makes its own): 32 s of a test picture and a tone."""
    import subprocess
    from media_engine import discover_tools
    ffmpeg, _ffprobe = discover_tools()
    path = Path(_MEDIA_DIR.name) / "loud.mp4"
    subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=10:d=32",
                    "-f", "lavfi", "-i", "sine=frequency=1000:sample_rate=48000:duration=32", "-af", "volume=7dB",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
                    "-shortest", str(path)], check=True, capture_output=True, timeout=120,
                   creationflags=base._NO_WINDOW)
    base.MEDIA["loud"] = path


def tearDownModule():
    _MEDIA_DIR.cleanup()


class Timeline:
    """A small vertical Short: someone's talk (40 s), optionally the owner's voice-over, captions, a title."""

    def __init__(self, root: Path, *, voice=False, captions=False, title="", name="Short", talk="talk.mp4",
                 length=40_000, style="#ffffff", other=0):
        self.root = root
        editor = Editor(Project.new(name))
        editor.set_sequence_settings(width=1080, height=1920, fps=30)
        self.talk_path = str(root / talk)
        talk_id = editor.add_source(Source("src-talk", self.talk_path, "Scholar talk", "Video", 600_000, True, True))
        editor.add_clip(talk_id, "v1", start_ms=0, in_ms=60_000, duration_ms=length)
        self.other_path = str(root / "other-scholar.mp4")
        if other:      # Another scholar's clip after the talk, with nothing added on it.
            other_id = editor.add_source(Source("src-other", self.other_path, "Other talk", "Video", 600_000, True,
                                                True))
            editor.add_clip(other_id, "v1", start_ms=length, in_ms=0, duration_ms=other)
        self.voice_path = str(root / "my-voice.wav")
        if voice:
            voice_id = editor.add_source(Source("src-voice", self.voice_path, "My voice", "Audio", 60_000, False,
                                                True))
            editor.project.source(voice_id).sound_type = "dialogue"
            editor.add_clip(voice_id, "a1", start_ms=0, in_ms=0, duration_ms=length)
        if captions:
            track = editor.add_track("Video")
            editor.rename_track(track, "Captions")
            editor.add_graphic(Graphic(kind="text", text="Words", x=100, y=1200, width=880, height=160,
                                       color=style), track, 0, length, name="Caption")
        if title:
            track = editor.add_track("Video")
            editor.add_graphic(Graphic(kind="text", text=title, x=100, y=200, width=880, height=160), track, 0,
                               3000, name="Title")
        self.editor = editor

    @property
    def facts(self) -> dict:
        return checks.facts_of(self.editor.project)


def context(facts, guard=None, package=None, platform="youtube"):
    return checks.Context(package=package or {"title": "A Short", "chapters": []}, facts=facts, platform=platform,
                          originality=guard or {})


class OriginalityTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="publishing-originality-")
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()


class ScoreTests(OriginalityTestCase):
    def test_an_untouched_clip_of_an_unmarked_talk_scores_low_with_its_reasons(self):
        timeline = Timeline(self.root)
        facts = timeline.facts["originality"]
        self.assertEqual(facts["segments"], [[0, 40_000, ["src-talk"], 0]])
        report = originality.score(facts, {})
        self.assertEqual((report["score"], report["level"]), (0, "at risk"))
        self.assertEqual((report["third_party_share"], report["untouched_share"]), (100, 100))
        self.assertEqual(report["longest_untouched_ms"], 40_000)
        words = " ".join(report["reasons"])
        self.assertIn("not marked", words)
        self.assertIn("strict default", words)
        self.assertIn("nothing of yours added", words)
        self.assertIn("0:40 long", words)
        self.assertTrue(any("introduction or commentary" in item for item in report["add"]), report["add"])
        self.assertTrue(any("mark who recorded" in item for item in report["add"]))
        self.assertEqual(report["sources"][0]["ownership"], "")

    def test_the_owners_voice_over_and_captions_raise_the_score(self):
        voiced = Timeline(self.root, voice=True, captions=True)
        own = {voiced.voice_path: "own"}
        report = originality.score(voiced.facts["originality"], own)
        self.assertGreaterEqual(report["score"], originality.RULES["warn_below"], report)
        self.assertEqual(report["level"], "good")
        self.assertEqual((report["own_share"], report["untouched_share"]), (100, 0))
        self.assertIn("voice-over", " ".join(report["reasons"]))
        self.assertEqual(report["add"], [], "nothing to add when it is good")
        captions_only = originality.score(Timeline(self.root, captions=True).facts["originality"], {})
        self.assertEqual(captions_only["light_share"], 100)
        self.assertLess(captions_only["score"], originality.RULES["warn_below"], "captions alone are not enough")
        self.assertGreater(captions_only["score"], 0, "but they count for something")
        self.assertIn("only captions", " ".join(captions_only["reasons"]))
        unmarked_voice = originality.score(voiced.facts["originality"], {})
        self.assertLess(unmarked_voice["score"], report["score"], "a voice not marked as his own is not his")

    def test_own_recording_permission_another_scholar_and_not_set(self):
        timeline = Timeline(self.root)
        facts = timeline.facts["originality"]
        scores = {owner: originality.score(facts, {timeline.talk_path: owner} if owner else {})["score"]
                  for owner in ("own", "permission", "other", "")}
        self.assertEqual(scores["own"], 100)
        self.assertGreater(scores["permission"], scores["other"])
        self.assertEqual(scores[""], scores["other"], "not set is another scholar's talk (question 97)")
        own = originality.score(facts, {timeline.talk_path.upper(): "own"})
        self.assertEqual(own["score"], 100, "the path is compared as Windows compares it")
        self.assertIn("your own recording", " ".join(own["reasons"]))
        permission = originality.score(facts, {timeline.talk_path: "permission"})
        self.assertIn("with permission", " ".join(permission["reasons"]))
        self.assertFalse(any("mark who recorded" in item for item in permission["add"]))

    def test_chapters_a_translation_and_a_new_order_add_points(self):
        editor = Editor(Project.new("Clip"))
        talk = editor.add_source(Source("src-talk", str(self.root / "talk.mp4"), "Talk", "Video", 600_000, True,
                                        True))
        editor.add_clip(talk, "v1", start_ms=0, in_ms=300_000, duration_ms=60_000)
        editor.add_clip(talk, "v1", start_ms=60_000, in_ms=10_000, duration_ms=60_000)
        facts = checks.facts_of(editor.project)["originality"]
        self.assertTrue(facts["reordered"], "a later part of the talk comes first")
        self.assertEqual(facts["cuts"], [60_000])
        plain = originality.score({**facts, "reordered": False, "cuts": [], "cut_count": 0}, {})
        richer = originality.score(facts, {}, chapters=3, translation=True)
        self.assertEqual(richer["score"] - plain["score"],
                         sum(originality.BONUS[key] for key in ("chapters", "translation", "reordered")))
        self.assertIn("a translated caption track", " ".join(richer["reasons"]))
        self.assertEqual(richer["longest_untouched_ms"], 60_000, "the cut ends an untouched piece")

    def test_music_stock_and_hidden_tracks_are_not_someone_elses_talk(self):
        editor = Editor(Project.new("Mixed"))
        song = editor.add_source(Source("src-song", str(self.root / "song.mp3"), "Nasheed", "Audio", 60_000, False,
                                        True))
        editor.project.source(song).sound_type = "music"
        editor.add_clip(song, "a1", start_ms=0, in_ms=0, duration_ms=20_000)
        stock = self.root / "appdata" / "library" / "videos" / f"{'e' * 32}.mp4"
        broll = editor.add_source(Source("src-stock", str(stock), "Mosque", "Video", 20_000, True, False))
        editor.add_clip(broll, "v1", start_ms=0, in_ms=0, duration_ms=20_000)
        facts = checks.facts_of(editor.project)["originality"]
        self.assertEqual(facts["sources"], {})
        self.assertEqual(facts["music"], [originality.path_key(self.root / "song.mp3")])
        self.assertEqual(originality.score(facts, {})["score"], 100)

    def test_the_same_still_background_is_the_same_look(self):
        def look(still: str) -> str:
            editor = Editor(Project.new("Recitation"))
            picture = editor.add_source(Source("src-still", str(self.root / still), "Still", "Image", 5000, True,
                                               False))
            editor.add_clip(picture, "v1", start_ms=0, in_ms=0, duration_ms=30_000)
            return checks.facts_of(editor.project)["originality"]["look"]
        self.assertTrue(look("sky.png"))
        self.assertEqual(look("sky.png"), look("sky.png"))
        self.assertNotEqual(look("sky.png"), look("mosque.png"))


class RepetitionTests(OriginalityTestCase):
    def package(self, number: int, *, when: datetime, approved=True, platform="youtube", state="checked",
                style="#ffffff", talk="talk.mp4") -> dict:
        timeline = Timeline(self.root, captions=True, name=f"Short {number}", talk=talk, style=style)
        return {"id": f"p{number}", "platform": platform, "approved": approved, "state": state,
                "schedule": when.isoformat(timespec="seconds"), "duration_ms": 40_000, "width": 1080, "height": 1920,
                "title": f"Short {number} of the Bayan", "project_id": "proj", "sequence": f"Short {number}",
                "link": {"project_id": "proj", "parent": "Main edit"}, "facts": timeline.facts,
                "transcript": f"words of short number {number}", "chapters": []}

    def test_a_series_of_near_identical_shorts_is_repetitive(self):
        earlier = [self.package(number, when=NOW - timedelta(days=number)) for number in (1, 2, 3)]
        current = self.package(9, when=NOW)
        history = originality.history_of(earlier, current)
        self.assertEqual([item["id"] for item in history], ["p1", "p2", "p3"])
        value, words = originality.similarity(originality.signature(current), history[0])
        self.assertGreaterEqual(value, originality.RULES["similar_at"])
        for word in ("the same look", "from the same talk", "the same length", "the same title pattern"):
            self.assertIn(word, words)
        guard = {"history": history}
        results = checks.repetitive(context(current["facts"], guard, current))
        self.assertEqual([item["id"] for item in results], ["repetitive"])
        item = results[0]
        self.assertTrue(item["ok"] and item["warning"], "a warning, never a stop by default")
        self.assertIn("looks like 3 of your uploads", item["message"])
        self.assertIn("the same look", item["message"])
        self.assertEqual(checks.blocking(results), [])
        alone = originality.assess(current, current["facts"], {})
        crowded = originality.assess(current, current["facts"], guard)
        self.assertEqual(alone["score"] - crowded["score"], 3 * originality.REPEAT_PENALTY)
        self.assertIn("It looks like 3 of your uploads", " ".join(crowded["reasons"]))

    def test_what_is_not_compared(self):
        current = self.package(9, when=NOW)
        others = [self.package(1, when=NOW - timedelta(days=9)),                  # older than a week
                  self.package(2, when=NOW, approved=False),                      # a draft never approved
                  self.package(3, when=NOW, platform="tiktok"),                   # another platform
                  self.package(4, when=NOW, state="failed"),
                  {**self.package(5, when=NOW), "sequence": "Short 9"}]            # the same video again
        self.assertEqual(originality.history_of(others, current), [])
        sent = {**self.package(6, when=NOW, approved=False), "state": "uploaded"}
        self.assertEqual([item["id"] for item in originality.history_of([sent], current)], ["p6"])

    def test_a_second_short_from_the_same_talk_on_one_day_is_a_warning(self):
        current = self.package(9, when=NOW)
        other = self.package(1, when=NOW - timedelta(hours=2), style="#ffcc00", talk="talk.mp4")
        other["title"] = "Something else"
        history = originality.history_of([other], current)
        results = checks.repetitive(context(current["facts"], {"history": history}, current))
        self.assertIn("number 2 from the same talk on the same day", results[0]["message"])
        self.assertIn("one a day", results[0]["fix"])
        self.assertTrue(results[0]["ok"])
        quiet = checks.repetitive(context(current["facts"], {}, current))
        self.assertTrue(quiet[0]["ok"] and not quiet[0].get("warning"))


class CheckTests(OriginalityTestCase):
    def test_reused_content_warns_and_never_blocks_unless_strict(self):
        timeline = Timeline(self.root)
        results = checks.reused_content(context(timeline.facts))
        self.assertEqual([item["id"] for item in results], ["reused_content"])
        item = results[0]
        self.assertTrue(item["ok"] and item["warning"])
        self.assertIn("Originality 0 of 100", item["message"])
        self.assertIn("whole channel", item["message"])
        self.assertTrue(item["fix"].startswith("Add your own introduction or commentary"), item["fix"])
        self.assertEqual(item["at_ms"], 0)
        self.assertEqual(item["originality"]["score"], 0)
        self.assertEqual(checks.blocking(results), [], "never blocking by default (question 15)")
        strict = checks.reused_content(context(timeline.facts, {"strict_blocking": True}))
        self.assertFalse(strict[0].get("ok"))
        self.assertTrue(strict[0]["overridable"])
        self.assertEqual([found["id"] for found in checks.blocking(strict)], ["reused_content"])
        self.assertEqual(checks.blocking(strict, ["reused_content"]), [], "Upload anyway accepts it")
        mine = checks.reused_content(context(timeline.facts, {"ownership": {timeline.talk_path: "own"}}))
        self.assertTrue(mine[0]["ok"] and not mine[0].get("warning"))
        self.assertIn("Originality 100 of 100", mine[0]["message"])

    def test_the_package_chapters_and_translation_count(self):
        facts = {**Timeline(self.root, captions=True).facts,
                 "caption_tracks": [{"name": "Captions", "translation": False, "cues": [{"text": "x"}]},
                                    {"name": "Captions (English)", "translation": True, "cues": [{"text": "y"}]}]}
        bare = checks.reused_content(context({**facts, "caption_tracks": []}))[0]["originality"]["score"]
        richer = checks.reused_content(context(facts, package={"title": "x", "chapters": [{}, {}, {}]}))
        self.assertEqual(richer[0]["originality"]["score"] - bare,
                         originality.BONUS["translation"] + originality.BONUS["chapters"])

    def test_run_all_runs_both_and_nothing_is_said_without_the_facts(self):
        timeline = Timeline(self.root)
        results = checks.run_all(context(timeline.facts), only=("reused_content", "repetitive"))
        self.assertEqual([item["check"] for item in results], ["reused_content", "repetitive"])
        self.assertEqual(checks.blocking(results), [])
        self.assertEqual(checks.run_all(context({}), only=("reused_content", "repetitive")), [])
        self.assertEqual(checks.CHECKS[-2:], ("reused_content", "repetitive"))
        self.assertEqual(checks.TITLES["reused_content"], "Originality")


class LighterRuleTests(OriginalityTestCase):
    """Owner question R15 / 97 (14 Nov): his Bayans are mostly his own recordings, so the guard is lighter for a video
    made mostly from them - it still warns, never blocks; someone else's clips in it are scored as before."""
    package = RepetitionTests.package

    def own_package(self, number: int, *, when: datetime, other=8_000) -> dict:
        timeline = Timeline(self.root, captions=True, name=f"Short {number}", other=other)
        return {**self.package(number, when=when), "facts": timeline.facts}

    def test_mostly_own_is_eighty_percent_of_the_talk_time_with_only_his_own_recording(self):
        def facts(own_ms: int, other_ms: int, *, together=False) -> dict:
            segments = [[0, own_ms, ["mine", "theirs"] if together else ["mine"], 0]]
            if other_ms:
                segments.append([own_ms, own_ms + other_ms, ["theirs"], 0])
            return {"duration_ms": own_ms + other_ms, "segments": segments,
                    "sources": {"mine": {"name": "My Bayan", "path": str(self.root / "mine.mp4")},
                                "theirs": {"name": "Other", "path": str(self.root / "theirs.mp4")}}}
        own = {str(self.root / "mine.mp4"): "own"}
        at_80 = originality.score(facts(8000, 2000), own)["lighter"]
        self.assertEqual((at_80["used"], at_80["share"]), (True, 80))
        self.assertIn("in 80 % of the time a talk plays, only your own recording plays", at_80["words"])
        self.assertIn("never stop the approval", at_80["words"])
        self.assertIn("Other people's clips in this video count as before", at_80["words"])
        below = originality.score(facts(7999, 2001), own)["lighter"]
        self.assertEqual((below["used"], below["share"], below["words"]), (False, 79, ""))
        self.assertFalse(originality.score(facts(8000, 2000), {})["lighter"]["used"], "not marked is not his")
        voice_over = originality.score(facts(10_000, 0, together=True), own)["lighter"]
        self.assertFalse(voice_over["used"], "his voice over someone else's talk is not 'mostly his own'")
        self.assertFalse(originality.score({"duration_ms": 0, "segments": []}, {})["lighter"]["used"])

    def test_someone_elses_clip_is_scored_as_before_and_similar_uploads_cost_less(self):
        timeline = Timeline(self.root, captions=True, other=8_000)
        facts = timeline.facts["originality"]
        own = {timeline.talk_path: "own"}
        report = originality.score(facts, own)
        self.assertTrue(report["lighter"]["used"])
        self.assertEqual(report["lighter"]["share"], 83)
        self.assertEqual((report["third_party_share"], report["untouched_share"]), (17, 17))
        self.assertEqual(report["longest_untouched_ms"], 8_000, "the other scholar's clip is still found")
        self.assertEqual(report["score"], 83 + originality.BONUS["cuts"], "the clip weighs fully, as before")
        crowded = originality.score(facts, own, similar=3)
        self.assertEqual(report["score"] - crowded["score"], 3 * originality.RULES["own_repeat_penalty"])
        unmarked = originality.score(facts, {})
        self.assertEqual(unmarked["score"] - originality.score(facts, {}, similar=3)["score"],
                         3 * originality.REPEAT_PENALTY, "the full penalty when the video is not his own")

    def test_similar_uploads_warn_from_five_and_strict_never_blocks_his_own_video(self):
        earlier = [self.package(number, when=NOW - timedelta(days=number)) for number in (1, 2, 3)]
        current = self.package(9, when=NOW)
        history = originality.history_of(earlier, current)
        own = {"ownership": {str(self.root / "talk.mp4"): "own"}, "history": history, "strict_blocking": True}
        results = checks.repetitive(context(current["facts"], own, current))
        self.assertTrue(results[0]["ok"] and not results[0].get("warning"), results[0])
        self.assertIn("lighter rule warns from 5 similar uploads", results[0]["message"])
        others = checks.repetitive(context(current["facts"], {**own, "ownership": {}}, current))
        self.assertEqual([item["id"] for item in checks.blocking(others)], ["repetitive"], "the old rule: 3, strict")
        more = [self.package(number, when=NOW - timedelta(days=number)) for number in (1, 2, 3, 4, 5)]
        five = {**own, "history": originality.history_of(more, current)}
        warned = checks.repetitive(context(current["facts"], five, current))
        self.assertTrue(warned[0]["warning"], warned[0])
        self.assertIn("looks like 5 of your uploads", warned[0]["message"])
        self.assertTrue(warned[0]["ok"], "his own video: a warning, never a stop, even with strict on")
        self.assertEqual(checks.blocking(warned), [])
        self.assertTrue(warned[0]["originality"]["strict_blocking"], "the owner's strict choice is kept as he set it")
        self.assertFalse(warned[0]["originality"]["blocks"])

    def test_reused_content_with_another_scholars_clip_warns_but_never_blocks_his_own_video(self):
        earlier = [self.own_package(number, when=NOW - timedelta(days=number)) for number in (1, 2, 3, 4, 5)]
        current = self.own_package(9, when=NOW)
        guard = {"ownership": {str(self.root / "talk.mp4"): "own"}, "strict_blocking": True,
                 "history": originality.history_of(earlier, current)}
        results = checks.reused_content(context(current["facts"], guard, current))
        item = results[0]
        self.assertTrue(item["warning"], "five similar uploads take the score under 70: still a warning")
        self.assertEqual(item["originality"]["score"], 85 - 5 * originality.RULES["own_repeat_penalty"])
        self.assertTrue(item["ok"])
        self.assertEqual(checks.blocking(results), [])
        guard["ownership"] = {str(self.root / "talk.mp4"): "permission"}
        stopped = checks.reused_content(context(current["facts"], guard, current))
        self.assertEqual([found["id"] for found in checks.blocking(stopped)], ["reused_content"],
                         "with permission is not his own: strict still stops it")
        self.assertTrue(originality.blocks({"strict_blocking": True}), "an older report follows strict alone")


class StoreTests(OriginalityTestCase):
    def test_who_recorded_each_file_and_strict_blocking_are_kept(self):
        store = originality.OwnershipStore(self.root / "data")
        self.assertEqual(store.inputs(), {"ownership": {}, "strict_blocking": False})
        talk = self.root / "Talks" / "Bayan.mp4"
        store.set(talk, "permission", "Bayan")
        again = originality.OwnershipStore(self.root / "data")
        self.assertEqual(again.ownership(), {originality.path_key(talk): "permission"})
        self.assertEqual(again.read()["sources"][originality.path_key(talk)]["name"], "Bayan")
        again.set(str(talk).upper(), "own")
        self.assertEqual(list(again.ownership().values()), ["own"], "one record per file, case as Windows")
        again.set(talk, "")
        self.assertEqual(again.ownership(), {}, "empty forgets: the strict default again")
        with self.assertRaises(ValueError):
            again.set(talk, "mine")
        with self.assertRaises(ValueError):
            again.set("", "own")
        again.set_strict(True)
        self.assertTrue(originality.OwnershipStore(self.root / "data").inputs()["strict_blocking"])
        (self.root / "data" / "originality.json").write_text("{damaged", encoding="utf-8")
        self.assertEqual(again.inputs(), {"ownership": {}, "strict_blocking": False}, "a damaged file reads empty")


class PublisherTests(OriginalityTestCase):
    def setUp(self):
        super().setUp()
        self.api = FakeAPI(self.root, host_editor(), kit={"name": "Kit", "tags": ["cutroom"]})
        self.now = time.time()

    def pub(self):
        pub = publishing.Publisher(self.api, publishing.platforms.FakeTransport({}))
        pub._releases = release.Releases(pub, clock=lambda: self.now)
        return pub

    def test_marking_a_source_rechecks_quickly_and_the_folder_upload_is_not_stopped(self):
        pub = self.pub()
        package = pub.prepare("folder", {"title": "Talk clip"})
        stored = pub.store().get(package["id"])
        self.assertIn("originality", stored["facts"])
        findings = pub.check(package["id"])
        guard = [item for item in findings if item["check"] in ("reused_content", "repetitive")]
        self.assertEqual([item["check"] for item in guard], ["reused_content", "repetitive"])
        self.assertTrue(all(item["ok"] for item in guard), "warnings: never blocking by default")
        report = pub.originality(package["id"])
        self.assertLess(report["score"], originality.RULES["warn_below"], "the fixture's media is not marked")
        talk = next(item for item in report["sources"] if item["path"])
        pub.set_source_ownership(talk["path"], "own", talk["name"])
        for item in report["sources"]:
            if item["path"]:
                pub.set_source_ownership(item["path"], "own", item["name"])
        rechecked = pub.recheck_originality(package["id"])
        self.assertEqual([item["check"] for item in rechecked], [item["check"] for item in findings],
                         "the same findings in the same order")
        self.assertEqual(pub.originality(package["id"])["score"], 100)
        pub.set_originality_strict(True)
        for item in report["sources"]:
            if item["path"]:
                pub.set_source_ownership(item["path"], "", item["name"])
        strict = pub.recheck_originality(package["id"])
        self.assertIn("reused_content", [item["id"] for item in checks.blocking(strict)])
        with self.assertRaises(publishing.PublishError):
            pub.set_source_ownership(talk["path"], "mine")

    def test_the_weeks_approved_uploads_are_the_history(self):
        pub = self.pub()
        first = pub.prepare("youtube", {"title": "Part 1"})
        pub.store().update(first["id"], approved=True, sequence="Another short")
        second = pub.prepare("youtube", {"title": "Part 2"})
        inputs = pub._originality_inputs(pub.view(), pub.store().get(second["id"]))
        self.assertEqual([item["id"] for item in inputs["history"]], [first["id"]])
        self.assertFalse(inputs["strict_blocking"])


class ComposerTests(OriginalityTestCase):
    def setUp(self):
        super().setUp()
        from PySide6.QtWidgets import QApplication
        from unittest.mock import patch
        self.app = QApplication.instance() or QApplication([])
        patcher = patch("job_queue.set_thread_execution_state", side_effect=lambda flags: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.api = FakeAPI(self.root, host_editor(), kit={"name": "Kit", "tags": ["cutroom"]})
        self.now = time.time()

    def test_the_checks_step_shows_the_score_who_recorded_it_and_the_strict_tick(self):
        from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel
        pub = publishing.Publisher(self.api, publishing.platforms.FakeTransport({}))
        pub._releases = release.Releases(pub, clock=lambda: self.now)
        panel = base.load_module("panel").PublishPanel(self.api, pub)
        self.addCleanup(panel.deleteLater)
        box = panel.release_box
        box.intent_buttons["now"].setChecked(True)
        box.platform_boxes["instagram"].setChecked(True)
        box.get_ready()
        self.assertTrue(box.approval_box.isVisibleTo(panel), panel.status.text())

        def label() -> QLabel:
            return next(item for item in box.checks_widget.findChildren(QLabel)
                        if item.accessibleName() == "instagram originality" and item.parent() is not None
                        and item.isVisibleTo(panel))
        self.assertIn("Originality:", label().text())
        self.assertIn("does not stop the approval", label().text())
        self.assertNotIn("reused_content", box.rows["instagram"]["accepts"], "no Upload anyway: only a warning")
        def combo(name: str) -> QComboBox:   # The approval is drawn again after each answer: find it again.
            return next(item for item in box.checks_widget.findChildren(QComboBox)
                        if item.accessibleName() == name and item.isVisibleTo(panel))
        names = [item.accessibleName() for item in box.checks_widget.findChildren(QComboBox)
                 if item.accessibleName().startswith("Who recorded") and item.isVisibleTo(panel)]
        self.assertTrue(names)
        for name in names:
            combo(name).setCurrentIndex(combo(name).findData("own"))
        self.assertIn("Originality: 100 of 100", label().text())
        self.assertEqual(combo(names[0]).currentData(), "own", "the answer is shown again")
        for name in names:
            combo(name).setCurrentIndex(combo(name).findData(""))
        strict = next(item for item in box.checks_widget.findChildren(QCheckBox)
                      if item.accessibleName() == "Originality strict blocking" and item.isVisibleTo(panel))
        strict.setChecked(True)
        self.assertIn("reused_content", box.rows["instagram"]["accepts"], "strict: Upload anyway accepts it")
        self.assertLessEqual(box.checks_widget.minimumSizeHint().width(), 340, "the checks step fits the docked "
                                                                               "panel (360 px)")

    def test_a_plain_line_says_when_the_lighter_rule_for_his_own_recordings_is_used(self):
        from PySide6.QtWidgets import QComboBox, QLabel
        pub = publishing.Publisher(self.api, publishing.platforms.FakeTransport({}))
        pub._releases = release.Releases(pub, clock=lambda: self.now)
        panel = base.load_module("panel").PublishPanel(self.api, pub)
        self.addCleanup(panel.deleteLater)
        box = panel.release_box
        box.intent_buttons["now"].setChecked(True)
        box.platform_boxes["instagram"].setChecked(True)
        box.get_ready()

        def lighter() -> list[QLabel]:
            return [item for item in box.checks_widget.findChildren(QLabel)
                    if item.accessibleName() == "instagram originality lighter rule" and item.isVisibleTo(panel)]
        self.assertEqual(lighter(), [], "nothing is marked as his own: no lighter rule")
        names = [item.accessibleName() for item in box.checks_widget.findChildren(QComboBox)
                 if item.accessibleName().startswith("Who recorded") and item.isVisibleTo(panel)]
        for name in names:
            combo = next(item for item in box.checks_widget.findChildren(QComboBox)
                         if item.accessibleName() == name and item.isVisibleTo(panel))
            combo.setCurrentIndex(combo.findData("own"))
        self.assertEqual(len(lighter()), 1)
        text = lighter()[0].text()
        self.assertIn("Lighter rule for your own recordings: in 100 % of the time a talk plays", text)
        self.assertIn("never stop the approval", text)
        self.assertLessEqual(box.checks_widget.minimumSizeHint().width(), 340, "it still fits the docked panel")


if __name__ == "__main__":
    unittest.main()
