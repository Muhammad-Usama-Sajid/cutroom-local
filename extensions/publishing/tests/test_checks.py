"""The pre-publish checks (eight, and since 13 Nov 2026 the AI-made label, Shorts over a minute and the dubbing
reminder), each with a failing and a passing case, on real projects (the core's Project and
Editor, the basic command fixture) and, for the loudness and the black frames, on real files made with FFmpeg and
measured with media_engine.analyze_loudness and FFmpeg's frame sampling - plus blocking() (upload anyway, never for
the content policy) and run_all() (a broken check is a finding of its own).
"""

from __future__ import annotations

from copy import deepcopy
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PACKAGE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = PACKAGE_DIR.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import command_fixtures  # noqa: E402
from effects import Graphic  # noqa: E402
from project import Editor, Project, Source  # noqa: E402


def load_module(name: str):
    full = f"cutroom_extension_publishing.{name}"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, PACKAGE_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


checks = load_module("checks")
platforms = load_module("platforms")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def ffmpeg(*arguments) -> None:
    from media_engine import discover_tools
    binary, _ffprobe = discover_tools()
    subprocess.run([binary, "-hide_banner", "-v", "error", "-y", *map(str, arguments)], check=True,
                   capture_output=True, timeout=120, creationflags=_NO_WINDOW)


def vertical_project(y: float) -> Project:
    """A 1080x1920 sequence with a caption whose box starts at ``y``."""
    editor = Editor(Project.new("Vertical"))
    editor.set_sequence_settings(width=1080, height=1920, fps=30)
    track = editor.add_track("Video")
    editor.rename_track(track, "Captions")
    editor.add_graphic(Graphic(kind="text", text="Hello there", x=140, y=y, width=800, height=160), track, 1000, 2000,
                       name="Caption")
    return editor.project


def context(project=None, **values) -> "checks.Context":
    """A check context; a Project given becomes its facts (facts_of), as prepare keeps them in a package."""
    package = values.pop("package", {"title": "A title", "description": "", "tags": []})
    facts = {**(checks.facts_of(project) if project is not None else {}), **values.pop("facts", {})}
    return checks.Context(package=package, facts=facts, **values)


class ChecksTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="publishing-checks-")
        cls.root = Path(cls.temporary.name)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def problems(self, results):
        return [item for item in results if not item.get("ok")]

    def assert_finding_shape(self, item):
        self.assertEqual(set(item) - {"ok"}, {"id", "check", "message", "fix", "at_ms", "overridable"})
        self.assertTrue(item["message"].endswith(".") or item["message"].endswith(")"), item["message"])


class LoudnessTests(ChecksTestCase):
    def sound(self, gain_db: float, name: str) -> Path:
        path = self.root / name
        if not path.exists():
            ffmpeg("-f", "lavfi", "-i", "sine=frequency=1000:sample_rate=48000:duration=3", "-af",
                   f"volume={gain_db}dB", path)
        return path

    def test_a_quiet_export_is_a_finding_with_the_normalize_fix(self):
        from media_engine import analyze_loudness
        quiet = self.sound(-9, "quiet.wav")
        results = checks.loudness(context(export_file=str(quiet), loudness=analyze_loudness))
        self.assertEqual(len(results), 1)
        item = results[0]
        self.assert_finding_shape(item)
        self.assertEqual((item["id"], item["check"]), ("loudness", "loudness"))
        self.assertRegex(item["message"], r"-30\.\d LUFS")
        self.assertIn("quieter", item["message"])
        self.assertIn("audio.normalize_loudness", item["fix"])

    def test_an_export_at_minus_14_passes_and_no_export_says_nothing(self):
        from media_engine import analyze_loudness
        right = self.sound(7, "right.wav")
        results = checks.loudness(context(export_file=str(right), loudness=analyze_loudness))
        self.assertEqual([item.get("ok") for item in results], [True])
        self.assertRegex(results[0]["message"], r"-14\.\d LUFS")
        self.assertEqual(checks.loudness(context(loudness=analyze_loudness)), [], "measured after the export")
        silent = checks.loudness(context(export_file=str(right), loudness=lambda path: {"integrated_lufs": -999.0}))
        self.assertIn("silent", silent[0]["message"])


class SpellingTests(ChecksTestCase):
    CAPTIONS = [{"start_ms": 6000, "end_ms": 9000, "text": "Thanks for wacthing the demo"},
                {"start_ms": 9000, "end_ms": 10000, "text": "See you soon"}]

    @staticmethod
    def flags(texts):
        found = []
        for text in texts:
            for wrong, right in (("wacthing", "watching"), ("Jinah", "Jinnah")):
                if wrong.casefold() in text.casefold():
                    found.append({"text": text, "wrong": wrong, "right": right})
        return found

    def test_a_known_misspelling_in_a_caption_and_in_the_title_are_findings(self):
        package = {"title": "Quaid e Azam Jinah", "description": "", "tags": []}
        flags = self.flags([item["text"] for item in self.CAPTIONS] + [package["title"]])
        results = checks.caption_spelling(context(package=package, facts={"captions": self.CAPTIONS,
                                                                          "spelling": flags}))
        self.assertEqual([item["id"] for item in results], ["spelling:wacthing", "spelling:jinah"])
        caption, title = results
        self.assert_finding_shape(caption)
        self.assertEqual(caption["at_ms"], 6000)
        self.assertIn("0:06", caption["message"])
        self.assertIn("'wacthing' -> 'watching'", caption["fix"])
        self.assertIn("Find and Replace", caption["fix"])
        self.assertIn("title", title["message"])
        self.assertIsNone(title["at_ms"])

    def test_clean_captions_pass(self):
        captions = [{"start_ms": 0, "end_ms": 1000, "text": "Thanks for watching"}]
        flags = self.flags([captions[0]["text"], "A title"])
        results = checks.caption_spelling(context(facts={"captions": captions, "spelling": flags}))
        self.assertEqual([item.get("ok") for item in results], [True])
        self.assertIn("1 caption", results[0]["message"])
        self.assertEqual(checks.caption_spelling(context()), [], "no flags taken: nothing to say")


class SafeZoneTests(ChecksTestCase):
    def test_a_caption_in_the_bottom_fifth_of_a_vertical_video_is_a_finding(self):
        project = vertical_project(y=1700)
        results = checks.unsafe_zones(context(project))
        self.assertEqual(len(results), 1)
        self.assert_finding_shape(results[0])
        self.assertTrue(results[0]["id"].startswith("zone:"))
        self.assertEqual(results[0]["at_ms"], 1000)
        self.assertIn("caption", results[0]["message"])

    def test_a_caption_above_the_buttons_passes_and_a_landscape_sequence_is_not_judged(self):
        self.assertEqual([item.get("ok") for item in checks.unsafe_zones(context(vertical_project(y=900)))], [True])
        editor, _refs = command_fixtures.basic()
        self.assertEqual(checks.unsafe_zones(context(editor.project)), [])

    def test_the_facts_keep_the_text_boxes_and_the_shape(self):
        facts = checks.facts_of(vertical_project(y=1700))
        self.assertEqual((facts["width"], facts["height"], facts["duration_ms"]), (1080, 1920, 3000))
        self.assertEqual([(box["role"], box["y"], box["start_ms"]) for box in facts["text_boxes"]],
                         [("caption", 1700.0, 1000)])
        self.assertEqual(facts["picture_spans"], [[1000, 3000]])

    def test_the_numbers_are_the_rules_engine_starter_rule(self):
        import rules_engine
        rule = next(item for item in rules_engine.STARTER if item["id"] == checks.SAFE_ZONE_RULE)
        self.assertEqual(checks.safe_zone_numbers(),
                         {key: rule["action"][key] for key in ("bottom", "right", "right_from")})


class BlackFrameTests(ChecksTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.half_black = cls.root / "half-black.mp4"
        ffmpeg("-f", "lavfi", "-i", "color=c=black:s=160x90:r=10:d=2", "-f", "lavfi", "-i",
               "testsrc2=s=160x90:r=10:d=2", "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]",
               "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", cls.half_black)

    def test_black_where_the_timeline_has_a_picture_is_a_finding(self):
        editor, _refs = command_fixtures.basic()  # V1 has the talk from 0 to 20 s.
        results = checks.black_frames(context(editor.project, export_file=str(self.half_black), duration_ms=4000))
        problems = self.problems(results)
        self.assertTrue(problems)
        self.assertTrue(all(item["at_ms"] < 2000 for item in problems), problems)
        self.assert_finding_shape(problems[0])
        self.assertEqual(problems[0]["id"], f"black:{problems[0]['at_ms']}")
        self.assertEqual(len(problems), len([t for t in checks.sample_times(4000) if t < 2000]))

    def test_black_where_the_timeline_is_empty_passes(self):
        editor, refs = command_fixtures.basic()
        editor.remove_clip(refs["v1a"])           # V1's first clip and the title (V2, 0-5 s) go...
        editor.remove_clip(refs["title"])
        editor.move_clip(refs["v1b"], 2000)       # ... and the second clip starts at 2 s: no picture before.
        results = checks.black_frames(context(editor.project, export_file=str(self.half_black), duration_ms=4000))
        self.assertEqual([item.get("ok") for item in results], [True], results)
        self.assertRegex(results[0]["message"], r"^[1-9]\d* frame\(s\) sampled")
        self.assertEqual(checks.black_frames(context(editor.project, duration_ms=4000)), [], "no export yet")

    def test_the_offset_of_an_in_out_export(self):
        editor, refs = command_fixtures.basic()
        seen = []
        checks.black_frames(context(editor.project, export_file=str(self.half_black), duration_ms=4000,
                                    offset_ms=5000, sample=lambda path, at: seen.append(at) or 200))
        self.assertEqual(seen, checks.sample_times(4000), "the export's own times are sampled")


    def fresh_copy(self, name: str) -> Path:
        """The half-black export under a new name (the frame cache is per file)."""
        copy = self.root / name
        copy.write_bytes(self.half_black.read_bytes())
        return copy

    def counted_runs(self):
        """A patch of subprocess.run that counts the FFmpeg runs (from every thread) and the list it fills."""
        from unittest import mock
        runs = []
        real = subprocess.run

        def counted(arguments, *args, **kwargs):
            runs.append(list(arguments))
            return real(arguments, *args, **kwargs)
        return mock.patch.object(checks.subprocess, "run", counted), runs

    def test_an_unchanged_export_is_read_once_and_a_changed_one_again(self):
        """An upload runs the checks up to three times on the same export: its frames are read from FFmpeg once.
        (Counts the FFmpeg runs since the frames are read in a few runs, not one ffmpeg_brightest call a frame.)"""
        editor, _refs = command_fixtures.basic()
        copy = self.fresh_copy("cached.mp4")
        patch, runs = self.counted_runs()
        with patch:
            first = checks.black_frames(context(editor.project, export_file=str(copy), duration_ms=4000))
            read = len(runs)
            self.assertGreater(read, 0)
            again = checks.black_frames(context(editor.project, export_file=str(copy), duration_ms=4000))
            self.assertEqual(again, first, "The same findings")
            self.assertEqual(len(runs), read, "No FFmpeg run the second time")
            os.utime(copy, ns=(copy.stat().st_atime_ns, copy.stat().st_mtime_ns + 1_000_000_000))
            checks.black_frames(context(editor.project, export_file=str(copy), duration_ms=4000))
            self.assertEqual(len(runs), 2 * read, "A changed file is read again")

    def test_the_sampled_frames_take_a_few_ffmpeg_runs_not_one_a_frame(self):
        """Starting FFmpeg costs about 150 ms here: 24 runs a check made the Self-Test's publish.upload slow."""
        editor, _refs = command_fixtures.basic()
        copy = self.fresh_copy("few-runs.mp4")
        times = checks.sample_times(4000)
        patch, runs = self.counted_runs()
        with patch:
            results = checks.black_frames(context(editor.project, export_file=str(copy), duration_ms=4000))
        self.assertGreater(len(times), checks.SAMPLE_RUNS)
        self.assertLessEqual(len(runs), checks.SAMPLE_RUNS, runs)
        self.assertEqual(len(self.problems(results)), len([t for t in times if t < 2000]), "Every black frame found")

    def test_one_run_reads_the_same_values_as_one_run_a_frame(self):
        copy = self.fresh_copy("same-values.mp4")
        times = checks.sample_times(4000)
        together = checks.ffmpeg_brightest_many(copy, times)
        self.assertEqual(together, {at_ms: checks.ffmpeg_brightest(copy, at_ms) for at_ms in times})
        self.assertTrue(any(value < checks.BLACK_MAX for value in together.values()))
        self.assertTrue(any(value >= checks.BLACK_MAX for value in together.values()))
        self.assertEqual(checks.ffmpeg_brightest_many(copy, [3000]), {3000: checks.ffmpeg_brightest(copy, 3000)})

    def test_a_failed_run_reads_its_frames_one_by_one(self):
        from unittest import mock
        editor, _refs = command_fixtures.basic()
        expected = checks.black_frames(context(editor.project, export_file=str(self.fresh_copy("expected.mp4")),
                                               duration_ms=4000))

        def broken(_path, _times):
            raise ValueError("the frames did not come back")
        with mock.patch.object(checks, "ffmpeg_brightest_many", broken):
            again = checks.black_frames(context(editor.project, export_file=str(self.fresh_copy("fallback.mp4")),
                                                duration_ms=4000))
        self.assertEqual(again, expected)

    def test_run_all_reads_the_frames_while_the_loudness_is_measured(self):
        """The frames' FFmpeg runs start before the loudness check returns (they overlap), and black_frames then
        finds them in the cache."""
        import threading
        import time
        editor, _refs = command_fixtures.basic()
        copy = self.fresh_copy("overlap.mp4")
        key = (str(copy.resolve()), copy.stat().st_size, copy.stat().st_mtime_ns)
        seen = threading.Event()

        def loudness(_path):
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline and not seen.is_set():
                if any(cached[:3] == key for cached in list(checks._BRIGHTEST)):
                    seen.set()
                time.sleep(0.02)
            return {"integrated_lufs": -14.0}
        results = checks.run_all(context(editor.project, export_file=str(copy), duration_ms=4000,
                                         loudness=loudness), only=["loudness", "black_frames"])
        self.assertTrue(seen.is_set(), "The frames were read while the loudness was measured")
        self.assertTrue([item for item in results if item["check"] == "black_frames" and not item.get("ok")])


class MissingAssetTests(ChecksTestCase):
    def test_sources_the_timeline_uses_whose_files_are_gone(self):
        editor, refs = command_fixtures.basic()  # Placeholder paths under C:/cutroom-fixture: none exist.
        results = checks.missing_assets(context(editor.project))
        self.assertEqual(sorted(item["id"] for item in results),
                         [f"missing:{refs['music']}", f"missing:{refs['talk']}"],
                         "the photo is in the bin but not on the timeline")
        self.assert_finding_shape(results[0])
        self.assertIn("Relink", results[0]["fix"])

    def test_present_files_pass(self):
        editor, _refs = command_fixtures.basic()
        project = deepcopy(editor.project)
        for source in project.sources:
            if source.path:
                path = self.root / Path(source.path).name
                path.write_bytes(b"media")
                source.path = str(path)
        self.assertEqual([item.get("ok") for item in checks.missing_assets(context(project))], [True])


class LimitTests(ChecksTestCase):
    YOUTUBE = platforms.YouTube.LIMITS
    TIKTOK = platforms.TikTok.LIMITS

    def test_youtube_texts_length_and_the_shorts_shape(self):
        package = {"title": "T" * 101, "description": "D <b>" + "x" * 5000, "tags": ["tag with space"] * 40,
                   "hashtags": ["#Shorts"]}
        results = checks.platform_limits(context(package=package, platform="youtube", limits=self.YOUTUBE,
                                                 duration_ms=13 * 3600 * 1000, width=1920, height=1080))
        ids = [item["id"] for item in results]
        for ident in ("limit:title", "limit:description", "limit:angle_brackets", "limit:tags", "limit:length",
                      "limit:shorts_shape", "limit:shorts_length"):
            self.assertIn(ident, ids)
        empty = checks.platform_limits(context(package={"title": " "}, platform="youtube", limits=self.YOUTUBE))
        self.assertIn("limit:title_empty", [item["id"] for item in empty])
        long_upload = checks.platform_limits(context(package={"title": "x"}, platform="youtube", limits=self.YOUTUBE,
                                                     duration_ms=20 * 60 * 1000, long_uploads="eligible"))
        self.assertEqual([item["id"] for item in long_upload], ["limit:long_uploads"])

    def test_tiktok_caption_and_length(self):
        results = checks.platform_limits(context(package={"title": "x", "caption": "c" * 2201}, platform="tiktok",
                                                 limits=self.TIKTOK, duration_ms=11 * 60 * 1000))
        self.assertEqual(sorted(item["id"] for item in results), ["limit:caption", "limit:length"])
        allowed = checks.platform_limits(context(package={"title": "x", "caption": "c", "max_seconds": 900},
                                                 platform="tiktok", limits=self.TIKTOK, duration_ms=11 * 60 * 1000))
        self.assertEqual([item.get("ok") for item in allowed], [True], "an account allowed 15 minutes")

    def test_a_package_within_the_limits_passes(self):
        package = {"title": "A good title", "description": "Hello", "tags": ["cutroom"], "hashtags": ["#Shorts"]}
        results = checks.platform_limits(context(package=package, platform="youtube", limits=self.YOUTUBE,
                                                 duration_ms=45000, width=1080, height=1920))
        self.assertEqual([item.get("ok") for item in results], [True])
        self.assertEqual(checks._tag_length(["a b", "cd"]), 3 + 2 + 2 + 1, "quotes around a spaced tag and a comma")


class MusicLicenceTests(ChecksTestCase):
    def project_with_sound(self, ident: str) -> Project:
        editor = Editor(Project.new("Music"))
        path = self.root / "appdata" / "library" / "audios" / f"{ident}.mp3"
        source = editor.add_source(Source("src-song", str(path), "Song", "Audio", 30000, False, True))
        editor.add_clip(source, "a1", start_ms=4000, in_ms=0, duration_ms=10000)
        return editor.project

    def test_no_licence_record_or_an_unknown_licence_is_a_finding(self):
        ident = "a" * 32
        project = self.project_with_sound(ident)
        for record in ({ident: {"licence": ""}}, {}, {ident: {"licence": "Shop personal-use licence"}}):
            with self.subTest(record=record):
                results = checks.music_licence(context(project, library_audio=record))
                self.assertEqual([item["id"] for item in results], ["licence:src-song"])
                self.assert_finding_shape(results[0])
                self.assertEqual(results[0]["at_ms"], 4000)
                self.assertIn("replace the music", results[0]["fix"])

    def test_a_known_licence_passes_and_other_files_are_not_judged(self):
        ident = "b" * 32
        project = self.project_with_sound(ident)
        results = checks.music_licence(context(project, library_audio={ident: {"licence": "CC BY"}}))
        self.assertEqual([item.get("ok") for item in results], [True])
        unknown = checks.music_licence(context(project, library_audio=None))
        self.assertTrue(unknown[0]["ok"], "without the Asset Hub the licences cannot be read")
        editor, _refs = command_fixtures.basic()
        self.assertTrue(checks.music_licence(context(editor.project, library_audio={}))[0]["ok"],
                        "the owner's own music file is not a library asset")

    def test_the_known_licences_are_the_asset_hubs_table(self):
        spec = importlib.util.spec_from_file_location("publishing_test_hub_sources",
                                                      REPO_ROOT / "extensions" / "asset-hub" / "sources.py")
        hub_sources = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hub_sources)
        self.assertEqual(checks.VIDEO_LICENCES, frozenset(hub_sources.LICENCES))


class PolicyTests(ChecksTestCase):
    REFUSAL = ("The export was stopped and its file removed: the content check found nude or sexually explicit "
               "content, which Cutroom does not export (content policy).")

    def test_the_policys_refusal_is_a_finding_that_can_never_be_overridden(self):
        results = checks.content_policy(context(export_error=self.REFUSAL))
        self.assertEqual(len(results), 1)
        item = results[0]
        self.assert_finding_shape(item)
        self.assertEqual((item["id"], item["check"], item["overridable"]), ("policy", "content_policy", False))
        self.assertEqual(checks.blocking(results, upload_anyway=["policy"]), results, "never overridden")

    def test_a_passed_export_and_another_failure_are_not_the_policy(self):
        self.assertTrue(checks.content_policy(context(export_file="x.mp4"))[0]["ok"])
        self.assertEqual(checks.content_policy(context(export_error="The disk is full.")), [])


class PolicyChecksOfNovember2026Tests(ChecksTestCase):
    """Report 06 section 2.2: the AI-made label, a Short over one minute with sound that is not the owner's, the
    automatic-dubbing reminder for recitation."""
    GENERATED = "c" * 32

    def project(self, *, image=True, sound=None, protected=False, sound_type="") -> Project:
        editor = Editor(Project.new("Policy"))
        if image:
            path = self.root / "appdata" / "library" / "images" / f"{self.GENERATED}.png"
            picture = editor.add_source(Source("src-gen", str(path), "Calm sky", "Image", 5000, True, False))
            editor.add_clip(picture, "v1", start_ms=2000, in_ms=0, duration_ms=5000)
        talk = editor.add_source(Source("src-talk", str(self.root / "talk.mp4"), "Talk", "Video", 90000, True, True))
        if protected:
            editor.project.source(talk).protected_ranges = [[1000, 5000]]
        editor.add_clip(talk, "v1", start_ms=10000, in_ms=0, duration_ms=60000)
        if sound is not None:
            song = editor.add_source(Source("src-song", str(sound), "Nasheed", "Audio", 90000, False, True))
            editor.project.source(song).sound_type = sound_type
            editor.add_clip(song, "a1", start_ms=4000, in_ms=0, duration_ms=60000)
        return editor.project

    def test_facts_name_the_protected_ranges_and_the_kind_of_sound(self):
        facts = checks.facts_of(self.project(protected=True, sound=self.root / "song.mp3", sound_type="music"))
        found = {source["id"]: source for source in facts["sources"]}
        self.assertEqual(found["src-talk"]["protected"], 1)
        self.assertEqual(found["src-song"]["sound_type"], "music")
        self.assertEqual(checks.library_file(found["src-gen"]["path"]), self.GENERATED)
        self.assertEqual(checks.library_file(self.root / "talk.mp4"), "")

    def test_the_ai_label_is_automatic_with_generated_media_and_no_is_a_finding(self):
        project = self.project()
        generated = {self.GENERATED: {"licence": "Generated"}}
        auto = checks.ai_disclosure(context(project, platform="youtube", facts={"library_generated": generated}))
        self.assertTrue(auto[0]["ok"])
        self.assertIn("containsSyntheticMedia", auto[0]["message"])
        self.assertIn("is set", auto[0]["message"])
        facts = {**checks.facts_of(project), "library_generated": generated}
        self.assertTrue(checks.ai_label({"ai_media": "auto"}, facts), "automatic: on with a generated picture")
        self.assertFalse(checks.ai_label({"ai_media": "auto"}, {**facts, "library_generated": {}}))
        self.assertTrue(checks.ai_label({"ai_media": "yes"}, {**facts, "library_generated": {}}))
        self.assertFalse(checks.ai_label({"ai_media": "no"}, facts))
        refused = checks.ai_disclosure(context(project, platform="tiktok", facts={"library_generated": generated},
                                               package={"title": "x", "ai_media": "no"}))
        self.assertEqual([item["id"] for item in refused], ["ai_disclosure:off"])
        self.assert_finding_shape(refused[0])
        self.assertTrue(refused[0]["overridable"], "abstract patterns may go without the label")
        self.assertEqual(refused[0]["at_ms"], 2000)
        self.assertIn("is_aigc", refused[0]["message"])
        none = checks.ai_disclosure(context(project, platform="youtube", facts={"library_generated": {}}))
        self.assertTrue(none[0]["ok"])
        self.assertIn("stays off", none[0]["message"])
        unknown = checks.ai_disclosure(context(project, platform="youtube", facts={"library_generated": None}))
        self.assertIn("Without the Asset Hub", unknown[0]["message"])

    def test_a_voice_over_cutroom_made_turns_the_ai_label_on_even_without_the_asset_hub(self):
        import voice_generate
        voice = voice_generate.write_wav(self.root / "voice.wav", b"\x00\x00" * 4800, 48000,
                                         {"synthetic": True, "model": "test", "voice": "fake"})
        plain = voice_generate.write_wav(self.root / "plain.wav", b"\x00\x00" * 4800, 48000, {})
        sources = [{"id": "v", "path": str(voice), "name": "voice.wav", "at_ms": 3000},
                   {"id": "p", "path": str(plain), "name": "plain.wav", "at_ms": 0}]
        self.assertEqual([item["id"] for item in checks.generated_sources({"sources": sources,
                                                                            "library_generated": None})], ["v"])
        self.assertTrue(checks.ai_label({"ai_media": "auto"}, {"sources": sources, "library_generated": {}}))
        self.assertFalse(checks.ai_label({"ai_media": "auto"}, {"sources": sources[1:], "library_generated": {}}))

    def test_a_short_over_a_minute_with_a_library_or_music_sound_is_a_finding(self):
        library = self.root / "appdata" / "library" / "audios" / f"{'d' * 32}.mp3"
        for sound, sound_type in ((library, ""), (self.root / "song.mp3", "music")):
            with self.subTest(sound=sound.name):
                project = self.project(image=False, sound=sound, sound_type=sound_type)
                results = checks.shorts_claim(context(project, platform="youtube", limits=platforms.YouTube.LIMITS,
                                                      duration_ms=75_000, width=1080, height=1920))
                self.assertEqual([item["id"] for item in results], ["shorts_claim"])
                self.assert_finding_shape(results[0])
                self.assertIn("blocked", results[0]["message"].replace("blocks", "blocked"))
                self.assertIn("1:00", results[0]["fix"])
                self.assertEqual(results[0]["at_ms"], 4000)
        project = self.project(image=False, sound=library)
        short = context(project, platform="youtube", limits=platforms.YouTube.LIMITS, duration_ms=55_000, width=1080,
                        height=1920)
        self.assertTrue(checks.shorts_claim(short)[0]["ok"], "a minute or less: a claim does not block it")
        own = context(project, platform="youtube", limits=platforms.YouTube.LIMITS, duration_ms=75_000, width=1080,
                      height=1920, facts={"nasheeds": {"src-song": "owner"}})
        self.assertTrue(checks.shorts_claim(own)[0]["ok"], "the owner's own nasheed")
        bought = context(self.project(image=False, sound=self.root / "track.mp3"), platform="youtube",
                         limits=platforms.YouTube.LIMITS, duration_ms=75_000, width=1080, height=1920,
                         facts={"nasheeds": {"src-song": "Aswati"}})
        self.assertEqual(checks.shorts_claim(bought)[0]["id"], "shorts_claim", "a nasheed from a source")
        for values in ({"width": 1920, "height": 1080}, {"duration_ms": 200_000}, {"platform": "tiktok"}):
            options = {"platform": "youtube", "limits": platforms.YouTube.LIMITS, "duration_ms": 75_000,
                       "width": 1080, "height": 1920, **values}
            with self.subTest(values=values):
                self.assertEqual(checks.shorts_claim(context(project, **options)), [], "not a YouTube Short")

    def test_recitation_gets_the_dubbing_reminder_that_never_blocks(self):
        results = checks.auto_dubbing(context(self.project(image=False, protected=True), platform="youtube"))
        self.assertEqual(len(results), 1)
        item = results[0]
        self.assertTrue(item["ok"] and item["reminder"])
        self.assertIn("Publish manually", item["message"])
        self.assertIn("Automatic dubbing", item["message"])
        self.assertEqual(checks.blocking(results), [], "a reminder never blocks")
        self.assertEqual(checks.auto_dubbing(context(self.project(image=False), platform="youtube")), [])
        self.assertEqual(checks.auto_dubbing(context(self.project(image=False, protected=True), platform="tiktok")),
                         [])


class RunAllTests(ChecksTestCase):
    def test_blocking_honours_upload_anyway_and_ignores_passed_checks(self):
        found = [checks.finding("loudness", "loudness", "Too quiet."), checks.passed("unsafe_zones", "Fine."),
                 checks.finding("caption_spelling", "spelling:x", "Spelt x.")]
        self.assertEqual([item["id"] for item in checks.blocking(found)], ["loudness", "spelling:x"])
        self.assertEqual([item["id"] for item in checks.blocking(found, ["loudness"])], ["spelling:x"])

    def test_run_all_keeps_the_order_and_a_broken_check_is_a_finding(self):
        editor, _refs = command_fixtures.basic()

        def broken(path):
            raise RuntimeError("the meter is damaged")
        export = self.root / "export.mp4"
        export.write_bytes(b"not a real video")
        results = checks.run_all(context(editor.project, loudness=broken, platform="folder", export_file=str(export),
                                         sample=lambda path, at: 200, facts={"captions": [], "spelling": []}))
        names = [item["check"] for item in results]
        self.assertEqual(names, sorted(names, key=checks.CHECKS.index))
        self.assertEqual(set(names), set(checks.CHECKS) - {"unsafe_zones", "shorts_claim", "auto_dubbing"},
                         "every check ran (the safe zones are for vertical sequences only, the Shorts claim rule and "
                         "the dubbing reminder for YouTube only)")
        error = next(item for item in results if item["check"] == "loudness")
        self.assertEqual(error["id"], "loudness:error")
        self.assertIn("damaged", error["message"])
        self.assertEqual(checks.clock(3_725_000), "1:02:05")
        self.assertEqual(checks.clock(65_000), "1:05")


if __name__ == "__main__":
    unittest.main()
