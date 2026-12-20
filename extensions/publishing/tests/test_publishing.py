"""The publisher with a stand-in ``api`` (no window, no network, no real model): the package's defaults from the
project (title, chapters by YouTube's rules, the Asset Hub's credits, the target by shape, hashtags, the thumbnail
time), the refusals as sentences, check before and after the export, the folder package written and listed, a
failing check that stops the upload until "upload anyway", the content policy that stops it for good, a YouTube
upload through the fake transport (private until the app's approval) with a failed upload resumed by Retry, cancel,
the sign-in asked before anything is exported, the four commands' examples on the fixture "publishing" (the project
unchanged), the command that never uploads what the owner did not approve, Write with the model (consent made on
the UI thread, the free-tier notice), the panel's calls, removal, and the install check.

The stand-in follows docs/PUBLISHING.md section 1 (Extension API v2.2) and the core's rows in
docs/EXTENSION_API_V2.md: ``export`` (a real small MP4 made with FFmpeg: a test picture and a tone at about -14
LUFS, or a quiet one, or the content policy's refusal), ``analyze_loudness`` (media_engine's own), ``markers``,
``sequence``, ``transcript``, ``caption_texts``, ``spelling_flags`` (a scripted memory), ``frame`` (a small PNG),
``open_url`` (recorded), ``dry_run`` (the Asset Hub's asset.credits / asset.search, or "unknown command" when it is
not installed), ``secrets``, ``settings``, ``providers``, ``register_command`` / ``register_fixture``,
``playhead_ms``, ``brand_kit``, ``project_snapshot``, ``run_job``. The host's open project is the fixture's project
with real stand-in media (self_test.realize).
"""

from __future__ import annotations

import base64
from copy import deepcopy
import importlib.util
import inspect
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PACKAGE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = PACKAGE_DIR.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import command_fixtures  # noqa: E402
from project import Editor, Project  # noqa: E402


def load_module(name: str):
    full = f"cutroom_extension_publishing.{name}"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, PACKAGE_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


publishing = load_module("publishing")
platforms = publishing.platforms
checks = publishing.checks
PublishError = publishing.PublishError
Response = platforms.Response
KIB = 1024
TINY_PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAA"
                            "AABJRU5ErkJggg==")
POLICY = ("The export was stopped and its file removed: the content check found nude or sexually explicit content, "
          "which Cutroom does not export (content policy).")
EXPORT_KEYS = {"target", "width", "height", "quality", "codec", "fps", "fast", "range", "watermark", "overwrite"}
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MEDIA: dict[str, Path] = {}
_MEDIA_DIR = tempfile.TemporaryDirectory(prefix="publishing-media-")


def setUpModule():
    """Two real exports, made once: 32 s of a test picture with a tone at about -14 LUFS, and a quiet one."""
    from media_engine import discover_tools
    ffmpeg, _ffprobe = discover_tools()
    for name, gain in (("loud", 7), ("quiet", -9)):
        path = Path(_MEDIA_DIR.name) / f"{name}.mp4"
        subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc2=s=160x90:r=10:d=32", "-f", "lavfi", "-i",
                        "sine=frequency=1000:sample_rate=48000:duration=32", "-af", f"volume={gain}dB",
                        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a",
                        "128k", "-shortest", str(path)], check=True, capture_output=True, timeout=120,
                       creationflags=_NO_WINDOW)
        MEDIA[name] = path


def tearDownModule():
    _MEDIA_DIR.cleanup()


# ----------------------------------------------------------------------------- the stand-in api
class FakeSecrets:
    def __init__(self):
        self.values = {}

    def get(self, name):
        return self.values.get(name, "")

    def set(self, name, value):
        if value:
            self.values[name] = value
        else:
            self.values.pop(name, None)


class FakeSettings(dict):
    def set(self, key, value):
        self[key] = json.loads(json.dumps(value))


class ScriptedProvider:
    def __init__(self, answers):
        self.answers = list(answers)
        self.requests = []

    def complete_json(self, system, prompt, schema):
        self.requests.append((system, prompt, schema))
        return deepcopy(self.answers.pop(0))


class FakeProviders:
    def __init__(self, scripted=None, chosen="ollama"):
        self.scripted = scripted
        self.chosen = chosen
        self.made = []

    def list(self):
        return [{"id": "ollama", "title": "Ollama", "leaves_pc": False, "configured": True},
                {"id": "gemini", "title": "Gemini", "leaves_pc": True, "configured": True}]

    def choice(self, task="plan"):
        return {"provider": self.chosen, "model": "", "endpoint": ""}

    def make(self, task="plan"):
        self.made.append((task, threading.current_thread().name))
        if self.scripted is None:
            raise ValueError("No model is configured.")
        return self.scripted


class FakeAPI:
    """The extension's api with the v2.2 calls on an Editor that stands for the open project."""

    api_version = 2
    app_version = "0.5.0"

    def __init__(self, root: Path, editor=None, *, kit=None):
        self.data_dir = root / "extensions-data" / "publishing"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.secrets = FakeSecrets()
        self.settings = FakeSettings()
        self.providers = FakeProviders()
        self.log = logging.getLogger("test.publishing")
        self.editor = editor or Editor(Project.new("Empty"))
        self.kit = kit
        self.playhead_ms = 2000
        self.spellings = [("wacthing", "watching")]
        self.hub_installed = True
        self.credit_lines = ["Song by Ann Example (CC BY) https://example.org/song"]
        self.library_results = []
        self.export_mode = "loud"            # loud / quiet / policy / error
        self.exports: list[dict] = []
        self.frames: list[tuple] = []
        self.opened: list[str] = []
        self.registered: dict[str, dict] = {}
        self.fixtures: dict[str, object] = {}
        self.dry_runs: list[str] = []
        self.panels, self.menu, self.status = [], [], []

    # -- v2.2 -----------------------------------------------------------------------------
    def export(self, settings, out_path, progress=None, cancel=None):
        unknown = set(settings) - EXPORT_KEYS
        if unknown:
            raise ValueError(f"Unknown export setting(s): {', '.join(sorted(unknown))}.")
        out_path = Path(out_path)
        if out_path.suffix != ".mp4":
            raise ValueError("A h264 export is written to a .mp4 file.")
        if out_path.exists() and not settings.get("overwrite"):
            raise ValueError("There is a file there already.")
        self.exports.append({"settings": dict(settings), "path": out_path,
                             "thread": threading.current_thread().name})
        if progress is not None:
            for value in (0, 50, 100):
                progress(value)
        if cancel is not None and cancel.is_set():
            raise ValueError("Cancelled.")
        if self.export_mode == "policy":
            raise ValueError(POLICY)
        if self.export_mode == "error":
            raise ValueError("The disk is full.")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(MEDIA["quiet" if self.export_mode == "quiet" else "loud"], out_path)
        return out_path

    def analyze_loudness(self, path):
        from media_engine import analyze_loudness
        return analyze_loudness(path)

    def markers(self):
        return [{"position_ms": m.position_ms, "name": m.name}
                for m in sorted(self.editor.project.markers, key=lambda m: m.position_ms)]

    def sequence(self):
        project = self.editor.project
        return {"name": project.sequence_name, "width": project.width, "height": project.height,
                "fps": float(project.frame_rate), "duration_ms": project.duration_ms,
                "in_ms": project.timeline_in_ms, "out_ms": project.timeline_out_ms or project.duration_ms}

    def transcript(self, max_chars=6000):
        from auto_plan import timeline_transcript
        return timeline_transcript(self.editor.project, max_chars=max_chars)[0]

    def caption_texts(self):
        from subtitles import caption_track_cues
        return [{"start_ms": s, "end_ms": e, "text": t} for s, e, t in caption_track_cues(self.editor.project)]

    def spelling_flags(self, texts):
        flags = []
        for text in texts:
            for wrong, right in self.spellings:
                if wrong in text:
                    flags.append({"text": text, "wrong": wrong, "right": right})
        return flags

    def frame(self, at_ms, out_png, height=720):
        self.frames.append((at_ms, height))
        Path(out_png).parent.mkdir(parents=True, exist_ok=True)
        Path(out_png).write_bytes(TINY_PNG)
        return Path(out_png)

    def open_url(self, url):
        self.opened.append(url)

    # -- v2 / v2.1 ------------------------------------------------------------------------
    def dry_run(self, command_id, args):
        self.dry_runs.append(command_id)
        if not self.hub_installed:
            raise ValueError(f"Unknown command {command_id}.")
        if command_id == "asset.credits":
            return {"command": command_id, "ok": True, "result": list(self.credit_lines), "changes": []}
        if command_id == "asset.search":
            return {"command": command_id, "ok": True, "result": deepcopy(self.library_results), "changes": []}
        raise ValueError(f"Unknown command {command_id}.")

    def register_command(self, spec):
        self.registered[spec["id"]] = spec

    def register_fixture(self, name, factory):
        self.fixtures[name] = factory

    def project_snapshot(self):
        return deepcopy(self.editor.project)

    def brand_kit(self):
        return deepcopy(self.kit)

    def run_job(self, work, done, failed=None, label=""):
        try:
            result = work(threading.Event(), lambda *values: None)
        except Exception as error:  # noqa: BLE001
            (failed or self.status.append)(str(error))
            return
        done(result)

    def add_panel(self, key, title, factory):
        self.panels.append((key, title))

    def show_panel(self, key):
        pass

    def add_command(self, title, callback, shortcut=None):
        self.menu.append(title)

    def show_status(self, text):
        self.status.append(text)


def host_editor():
    """The fixture's project as the host's open project, its media made real (the Self-Test's stand-ins)."""
    from self_test import realize
    editor, _refs = publishing.Publisher(None).fixture_editor()
    return Editor(realize(editor.project))


class PublishTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="publishing-")
        self.root = Path(self.temporary.name)
        self.api = FakeAPI(self.root, host_editor(), kit={"name": "Kit", "tags": ["cutroom", "editing tips"]})

    def tearDown(self):
        self.temporary.cleanup()

    def pub(self, routes=None, **options) -> "publishing.Publisher":
        transport = platforms.FakeTransport(routes or {})
        self.transport = transport
        return publishing.Publisher(self.api, transport, platform_options=options)

    def sign_in_youtube(self, pub, channel="UCmain"):
        youtube = pub.platform("youtube")
        youtube.set_client("client", "secret")
        youtube._store_token(channel, {"access_token": "ACCESS-1", "refresh_token": "R", "expires_at": 4e9})
        youtube._save_accounts([{"id": channel, "title": "Main channel", "long_uploads": "allowed"}])


# ----------------------------------------------------------------------------- the package
class PrepareTests(PublishTestCase):
    def test_the_defaults_come_from_the_project(self):
        pub = self.pub()
        package = pub.prepare("folder", {})
        self.assertEqual(package["state"], "draft")
        self.assertEqual(package["title"], "Fixture", "the project's name")
        self.assertEqual([(c["at_ms"], c["title"]) for c in package["chapters"]],
                         [(0, "Intro"), (12000, "Part two"), (22000, "Part three")],
                         "the 5 s marker is dropped: a chapter is 10 s or longer")
        self.assertEqual(package["target"], "YouTube / web 1080p")
        self.assertEqual(package["credits"], self.api.credit_lines)
        self.assertEqual(package["hashtags"], ["#cutroom", "#editingtips"], "the Brand Kit's tags")
        self.assertEqual((package["privacy"], package["schedule"], package["thumbnail_ms"]), ("private", "", 2000))
        self.assertEqual((package["duration_ms"], package["width"], package["height"]), (32000, 1920, 1080))
        self.assertNotIn("facts", package, "the facts stay in the store")
        stored = pub.store().get(package["id"])
        self.assertEqual(stored["facts"]["captions"][0]["text"], publishing.FIXTURE_CAPTION)
        self.assertEqual([flag["wrong"] for flag in stored["facts"]["spelling"]], ["wacthing"])
        self.assertEqual(stored["facts"]["picture_spans"][-1], [20000, 32000])
        self.assertEqual(pub.packages()[0]["id"], package["id"])
        self.assertIn("asset.credits", self.api.dry_runs)

    def test_a_sequences_kept_options_fill_what_the_options_leave_empty(self):
        """A Short's posting note (Find Shorts, shorts_finder.save_posting_notes) kept for its sequence: the package
        takes its title, description and hashtags (after the Brand Kit's) when the panel's fields are empty."""
        pub = self.pub()
        project = self.api.editor.project
        self.api.editor.set_sequence_settings(width=1080, height=1920, fps=30)
        kept = publishing.set_sequence_options(self.api.data_dir, project.id, project.sequence_name,
                                               {"title": "Patience is light", "description": "Why patience helps.",
                                                "hashtags": ["Patience", "#cutroom"]})
        self.assertEqual(kept["hashtags"], ["#Patience", "#cutroom"])
        package = pub.prepare("youtube", {})
        self.assertEqual((package["title"], package["description"]), ("Patience is light", "Why patience helps."))
        self.assertEqual(package["hashtags"], ["#Shorts", "#cutroom", "#editingtips", "#Patience"])
        typed = pub.prepare("folder", {"title": "Mine", "description": "My words.", "hashtags": ["own"]})
        self.assertEqual((typed["title"], typed["description"], typed["hashtags"]), ("Mine", "My words.", ["#own"]))
        publishing.set_sequence_options(self.api.data_dir, project.id, project.sequence_name, {"title": "New"},
                                        only_empty=True)
        self.assertEqual(publishing.sequence_options(self.api.data_dir, project.id, project.sequence_name)["title"],
                         "Patience is light", "only_empty keeps what is there")

    def test_the_target_and_shorts_by_the_sequence_shape(self):
        pub = self.pub()
        self.api.editor.set_sequence_settings(width=1080, height=1920, fps=30)
        vertical = pub.prepare("youtube", {"title": "Short"})
        self.assertEqual(vertical["target"], publishing.VERTICAL)
        self.assertEqual(vertical["hashtags"][0], "#Shorts", "vertical and 3 minutes or less")
        self.assertEqual(pub.prepare("tiktok", {"title": "Clip"})["hashtags"], ["#cutroom", "#editingtips"])
        self.assertEqual(publishing.target_for(3840, 2160), publishing.UHD)
        self.assertEqual(publishing.target_for(1080, 1080), publishing.SQUARE)
        self.assertEqual(publishing.target_for(1280, 720), publishing.LANDSCAPE)
        chosen = pub.prepare("folder", {"target": "Small review copy 720p", "tags": ["#a", "A", " b "]})
        self.assertEqual((chosen["target"], chosen["width"], chosen["tags"]),
                         ("Small review copy 720p", 1280, ["a", "b"]))

    def test_only_chapter_markers_become_chapters(self):
        """Never an uncertain verse match ("Possible: ... - check", orange) or a note; when Make Chapters (or the
        owner, blue or "chapter" in the comment) made chapter markers, only those count."""
        make = publishing.chapters_from_markers
        plain = [{"position_ms": 0, "name": "Welcome"}, {"position_ms": 15000, "name": "Two"},
                 {"position_ms": 40000, "name": "Three"}]
        uncertain = {"position_ms": 25000, "name": "Possible: Al-Fatiha 1:2-4 - check", "color": "orange",
                     "duration_ms": 4000, "comment": ""}
        note = {"position_ms": 30000, "name": "Fix the sound here", "color": "purple", "comment": "too loud"}
        found = make([*plain, uncertain, note], 60000)
        self.assertEqual([item["title"] for item in found], ["Welcome", "Two", "Three"])
        tag = publishing.CHAPTER_TAG
        made = [{"position_ms": 0, "name": "Introduction", "color": "blue", "comment": f"Chapter (topic). {tag}"},
                {"position_ms": 20000, "name": "Patience", "color": "blue", "comment": f"Chapter (topic). {tag}"},
                {"position_ms": 45000, "name": "Al-Fatiha 1:1-7", "color": "blue", "comment": f"Chapter. {tag}"}]
        owner = {"position_ms": 33000, "name": "My chapter", "color": "green", "comment": "Chapter"}
        found = make([*plain, uncertain, note, *made, owner], 70000)
        self.assertEqual([item["title"] for item in found], ["Introduction", "Patience", "My chapter",
                                                             "Al-Fatiha 1:1-7"],
                         "the plain markers do not count beside chapter markers")
        self.assertEqual(make([uncertain, {**uncertain, "position_ms": 40000}, note], 60000), [])
        import chapters as core_chapters
        self.assertEqual((publishing.CHAPTER_TAG, publishing.CHAPTER_COLOR),
                         (core_chapters.MARKER_TAG, core_chapters.MARKER_COLOR), "the same tag as Make Chapters")

    def test_without_chapter_markers_the_chapters_come_from_the_transcript(self):
        import chapters as core_chapters
        from types import SimpleNamespace
        found = [SimpleNamespace(start_ms=0, title="Introduction"), SimpleNamespace(start_ms=20000, title="Sabr"),
                 SimpleNamespace(start_ms=40000, title="Shukr")]
        with patch.object(core_chapters, "from_project", lambda project: found):
            self.assertEqual([(item["at_ms"], item["title"]) for item in
                              publishing.transcript_chapters(object(), 60000)],
                             [(0, "Introduction"), (20000, "Sabr"), (40000, "Shukr")])
        with patch.object(core_chapters, "from_project", side_effect=RuntimeError("broken")):
            self.assertEqual(publishing.transcript_chapters(object(), 60000), [])

    def test_chapters_follow_youtubes_rules(self):
        make = publishing.chapters_from_markers
        markers = [{"position_ms": 0, "name": "Welcome"}, {"position_ms": 15000, "name": "Two"},
                   {"position_ms": 20000, "name": "Too close"}, {"position_ms": 40000, "name": "Three"},
                   {"position_ms": 55000, "name": "Near the end"}]
        self.assertEqual([(c["at_ms"], c["title"]) for c in make(markers, 60000)],
                         [(0, "Welcome"), (15000, "Two"), (40000, "Three")])
        self.assertEqual(make(markers[:2], 60000), [], "fewer than three chapters are none")
        self.assertEqual([(c["at_ms"], c["title"]) for c in make(markers, 50000, start_ms=10000)],
                         [(0, "Intro"), (10000, "Too close"), (30000, "Three")],
                         "In / Out from 10 s to 60 s: the markers shifted, the one 5 s before the end dropped")
        shifted = make([{"position_ms": 22000, "name": "A"}, {"position_ms": 34000, "name": "B"}], 60000,
                       start_ms=10000)
        self.assertEqual([(c["at_ms"], c["title"]) for c in shifted], [(0, "Intro"), (12000, "A"), (24000, "B")])
        self.assertEqual(publishing.chapters_text(shifted), "0:00 Intro\n0:12 A\n0:24 B")

    def test_without_the_asset_hub_there_are_no_credits(self):
        self.api.hub_installed = False
        pub = self.pub()
        self.assertEqual(pub.prepare("folder", {})["credits"], [])
        self.assertEqual(pub.credits_text(), "")
        self.api.hub_installed = True
        self.assertEqual(pub.credits_text(), "Credits:\n" + self.api.credit_lines[0])
        self.assertEqual(pub.chapters_text(), "0:00 Intro\n0:12 Part two\n0:22 Part three")

    def test_refusals_are_sentences(self):
        pub = self.pub()
        cases = [("vimeo", {}, "youtube, tiktok, instagram, facebook or folder"), ("folder", {"privacy": "friends"}, "privacy"),
                 ("folder", {"schedule": "2020-01-01T10:00:00+00:00"}, "15 minutes ahead"),
                 ("folder", {"schedule": "next week"}, "not a date"),
                 ("tiktok", {"schedule": "2099-01-01T10:00:00+00:00"}, "posts at once"),
                 ("folder", {"target": "Cinema 8K"}, "not an export target"),
                 ("folder", {"colour": "red"}, "Unknown package option"),
                 ("folder", {"thumbnail_path": str(self.root / "gone.png")}, "missing"),
                 ("folder", {"range": "half"}, "in-out")]
        for platform, options, words in cases:
            with self.subTest(options=options):
                with self.assertRaises(PublishError) as caught:
                    pub.prepare(platform, options)
                self.assertIn(words, str(caught.exception))
        self.api.editor = Editor(Project.new("Empty"))
        with self.assertRaises(PublishError) as caught:
            pub.prepare("folder", {})
        self.assertIn("empty", str(caught.exception))
        self.assertEqual(pub.packages(), [])

    def test_the_texts_compose_once(self):
        package = {"title": "T", "description": "Hello.\n\n0:00 Intro\n0:12 Part two",
                   "chapters": [{"at_ms": 0, "title": "Intro"}, {"at_ms": 12000, "title": "Part two"}],
                   "credits": ["Song by Ann"], "hashtags": ["#Shorts", "#cutroom"]}
        text = publishing.final_description(package)
        self.assertEqual(text.count("0:00 Intro"), 1, "inserted chapters are not added again")
        self.assertTrue(text.endswith("Credits:\nSong by Ann\n\n#Shorts #cutroom"))
        caption = publishing.tiktok_caption(package)
        self.assertTrue(caption.startswith("T\n\nHello."))
        self.assertIn("#cutroom", caption)
        self.assertEqual(publishing.clean_hashtags("#a b, c d"), ["#a", "#b", "#c", "#d"])


# ----------------------------------------------------------------------------- check, export, publish
class PublishFlowTests(PublishTestCase):
    def test_check_before_and_after_the_export(self):
        pub = self.pub()
        package = pub.prepare("folder", {"title": "Demo"})
        before = pub.check(package["id"])
        ids = {item["id"] for item in before}
        self.assertIn("spelling:wacthing", ids)
        self.assertNotIn("loudness", {item["check"] for item in before}, "measured after the export")
        self.assertEqual(pub.get(package["id"])["state"], "checked")
        path = pub.export(package["id"])
        self.assertTrue(path.is_file())
        self.assertEqual(path, self.api.data_dir / "exports" / f"{package['id']}.mp4")
        self.assertEqual(self.api.exports[-1]["settings"], {"target": "YouTube / web 1080p", "fast": True,
                                                            "range": "all", "overwrite": True})
        after = pub.check(package["id"])
        loudness = next(item for item in after if item["check"] == "loudness")
        self.assertTrue(loudness.get("ok"), loudness)
        self.assertRegex(loudness["message"], r"-1[345]\.\d LUFS")
        black = next(item for item in after if item["check"] == "black_frames")
        self.assertTrue(black.get("ok"), black)
        self.assertEqual(pub.get(package["id"])["state"], "exported")
        pub.export(package["id"])  # A second export overwrites its own file.

    def test_publish_to_the_folder_writes_the_package_and_lists_it(self):
        pub = self.pub()
        package = pub.prepare("folder", {"title": "My demo", "description": "What it shows."})
        seen = []
        result = pub.publish(package["id"], upload_anyway=["spelling:wacthing"],
                             progress=lambda percent, text: seen.append((percent, text)))
        self.assertEqual(result["state"], "uploaded")
        folder = Path(result["folder"])
        self.assertEqual(folder.parent, self.api.data_dir / "packages")
        self.assertRegex(folder.name, r"^\d{4}-\d{2}-\d{2}-folder-my-demo$")
        self.assertEqual(sorted(p.name for p in folder.iterdir()),
                         ["description.txt", "metadata.json", "my-demo.mp4", "thumbnail.png"])
        text = (folder / "description.txt").read_text(encoding="utf-8")
        for words in ("My demo", "What it shows.", "0:00 Intro", "0:22 Part three", "Credits:", "#cutroom"):
            self.assertIn(words, text)
        self.assertEqual(self.api.frames, [(2000, 720)], "the thumbnail: the frame at the playhead")
        listed = pub.packages()[0]
        self.assertEqual((listed["state"], listed["folder"]), ("uploaded", str(folder)))
        self.assertEqual([percent for percent, _text in seen], sorted(percent for percent, _text in seen))
        self.assertEqual(seen[-1][0], 100)
        with self.assertRaises(PublishError) as caught:
            pub.publish(package["id"])
        self.assertIn("published already", str(caught.exception))
        self.assertEqual(self.api.opened, [], "nothing was opened or sent")

    def test_a_failing_check_stops_the_upload_until_upload_anyway(self):
        pub = self.pub()
        self.api.export_mode = "quiet"
        package = pub.prepare("folder", {"title": "Quiet"})
        with self.assertRaises(PublishError) as caught:
            pub.publish(package["id"])
        self.assertIn("Not uploaded:", str(caught.exception))
        self.assertIn("Upload anyway", str(caught.exception))
        stored = pub.packages()[0]
        self.assertEqual(stored["state"], "exported")
        self.assertEqual({item["id"] for item in stored["findings"] if not item.get("ok")},
                         {"loudness", "spelling:wacthing"})
        with self.assertRaises(PublishError):
            pub.publish(package["id"], upload_anyway=["loudness"])
        result = pub.publish(package["id"], upload_anyway=["loudness", "spelling:wacthing"])
        self.assertEqual(result["state"], "uploaded")

    def test_the_content_policy_stops_the_upload_for_good(self):
        pub = self.pub()
        self.api.export_mode = "policy"
        package = pub.prepare("folder", {"title": "Blocked"})
        for allowed in ([], ["policy"]):
            with self.assertRaises(PublishError) as caught:
                pub.publish(package["id"], upload_anyway=allowed)
            self.assertIn("content policy", str(caught.exception))
        stored = pub.packages()[0]
        self.assertEqual(stored["state"], "checked")
        self.assertEqual([(item["id"], item["overridable"]) for item in stored["findings"]], [("policy", False)])
        self.assertFalse((self.api.data_dir / "packages").exists(), "nothing was written")
        self.api.export_mode = "error"
        with self.assertRaises(PublishError) as caught:
            pub.publish(package["id"])
        self.assertIn("The export failed: The disk is full.", str(caught.exception))
        self.assertEqual(pub.packages()[0]["state"], "failed")

    def test_a_youtube_upload_is_private_and_a_failed_one_resumes_with_retry(self):
        size = MEDIA["loud"].stat().st_size
        received = bytearray()
        broken = {"on": True}
        session = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&upload_id=S1"

        def put(call):
            content_range = call["headers"]["Content-Range"]
            if broken["on"]:
                return Response(503)
            if not content_range.startswith("bytes */"):
                received.extend(call["data"])
            if len(received) >= size:
                return Response(200, body={"id": "vid-9"})
            return Response(308, {"Range": f"bytes=0-{len(received) - 1}"} if received else {})
        pub = self.pub({("POST", "/upload/youtube/v3/videos"): Response(200, {"Location": session}),
                        ("PUT", "upload_id=S1"): put, ("POST", "/thumbnails/set"): Response(200)},
                       youtube={"chunk_size": 256 * KIB})
        self.sign_in_youtube(pub)
        package = pub.prepare("youtube", {"title": "Talk", "privacy": "public", "tags": ["talk"]})
        self.assertEqual(package["channel"], "UCmain", "the first signed-in channel")
        with self.assertRaises(PublishError) as caught:
            pub.publish(package["id"], upload_anyway=["spelling:wacthing"])
        self.assertIn("Retry", str(caught.exception))
        failed = pub.packages()[0]
        self.assertEqual(failed["state"], "failed")
        self.assertEqual(failed["upload_session"], session, "kept so Retry resumes")
        self.assertTrue(failed["approved"])
        starts = len(self.transport.made("POST", "/upload/youtube/v3/videos"))
        broken["on"] = False
        exports = len(self.api.exports)
        result = pub.retry(package["id"], progress=lambda percent: None, cancel=threading.Event())
        self.assertEqual((result["state"], result["id"]), ("uploaded", "vid-9"))
        self.assertEqual(result["url"], "https://www.youtube.com/watch?v=vid-9")
        self.assertEqual(result["privacy"], "public", "since 2 Nov 2026 YouTube takes the owner's privacy")
        self.assertEqual(len(self.transport.made("POST", "/upload/youtube/v3/videos")), starts, "the session resumed")
        self.assertEqual(len(self.api.exports), exports, "the rendered file is reused")
        self.assertEqual(bytes(received), MEDIA["loud"].read_bytes())
        body = json.loads(self.transport.made("POST", "/upload/youtube/v3/videos")[0]["data"])
        self.assertEqual(body["snippet"]["tags"], ["talk"])
        self.assertIn("0:12 Part two", body["snippet"]["description"])
        self.assertIn("Credits:\nSong by Ann Example", body["snippet"]["description"])
        self.assertEqual(body["status"]["privacyStatus"], "public")
        self.assertIs(body["status"]["containsSyntheticMedia"], False, "the AI label is always sent")
        uploaded = pub.packages()[0]
        self.assertEqual((uploaded["state"], uploaded["video_id"]), ("uploaded", "vid-9"))
        self.assertFalse(any("private" in note for note in uploaded["notes"]))
        with self.assertRaises(PublishError):
            pub.retry(package["id"])

    def test_youtube_needs_no_approval_for_public_uploads_and_tiktok_still_does(self):
        """Since 2 Nov 2026 an unverified YouTube app may upload public videos (platforms.YOUTUBE_RULES); TikTok's
        private-only rule stays until the owner ticks its approval."""
        pub = self.pub({("POST", "/upload/youtube/v3/videos"): Response(200, {"Location": "https://up.example/s"}),
                        ("PUT", "up.example/s"): Response(200, body={"id": "v2"}),
                        ("POST", "/thumbnails/set"): Response(200)})
        self.sign_in_youtube(pub)
        listed = {p["id"]: p for p in pub.platforms()}
        self.assertFalse(listed["youtube"]["private_only"], "no tick needed for YouTube")
        self.assertFalse(listed["youtube"]["needs_approval"])
        self.assertTrue(listed["tiktok"]["private_only"])
        pub.set_approved("tiktok", True)
        self.assertFalse(next(p for p in pub.platforms() if p["id"] == "tiktok")["private_only"])
        package = pub.prepare("youtube", {"title": "Public", "privacy": "public"})
        pub.publish(package["id"], upload_anyway=["spelling:wacthing"])
        body = json.loads(self.transport.made("POST", "/upload/youtube/v3/videos")[0]["data"])
        self.assertEqual(body["status"]["privacyStatus"], "public")

    def test_the_ai_media_choice_sets_youtubes_label(self):
        pub = self.pub({("POST", "/upload/youtube/v3/videos"): Response(200, {"Location": "https://up.example/s"}),
                        ("PUT", "up.example/s"): Response(200, body={"id": "v3"}),
                        ("POST", "/thumbnails/set"): Response(200)})
        self.sign_in_youtube(pub)
        with self.assertRaises(PublishError):
            pub.prepare("youtube", {"title": "x", "ai_media": "maybe"})
        package = pub.prepare("youtube", {"title": "Made with AI", "ai_media": "yes"})
        self.assertEqual(package["ai_media"], "yes")
        self.assertEqual(pub.prepare("youtube", {"title": "Plain"})["ai_media"], "auto", "automatic by default")
        pub.publish(package["id"], upload_anyway=["spelling:wacthing"])
        body = json.loads(self.transport.made("POST", "/upload/youtube/v3/videos")[0]["data"])
        self.assertIs(body["status"]["containsSyntheticMedia"], True)
        self.assertEqual(publishing._ai_media(False), "no")
        self.assertEqual(publishing._ai_media(""), "auto")

    def test_cancel_during_the_upload_marks_it_failed(self):
        cancel = threading.Event()
        pub = self.pub()
        package = pub.prepare("folder", {"title": "Cancelled"})

        def progress(percent, text=""):
            if percent >= 60:
                cancel.set()
        with self.assertRaises(InterruptedError):
            pub.publish(package["id"], upload_anyway=["spelling:wacthing"], progress=progress, cancel=cancel)
        stored = pub.packages()[0]
        self.assertEqual(stored["state"], "failed")
        self.assertIn("Cancelled", stored["error"])
        self.assertFalse((self.api.data_dir / "packages").exists(), "no half-written folder")
        result = pub.retry(stored["id"])
        self.assertEqual(result["state"], "uploaded")

    def test_a_chosen_picture_is_the_thumbnail_and_a_webp_becomes_a_jpeg(self):
        from PySide6.QtGui import QColor, QImage
        publishing._ensure_gui()
        pub = self.pub()
        picture = self.root / "cover.png"
        image = QImage(64, 36, QImage.Format.Format_RGB32)
        image.fill(QColor("#2358a8"))
        self.assertTrue(image.save(str(picture), "PNG"))
        package = pub.prepare("folder", {"title": "Cover", "thumbnail_ms": None, "thumbnail_path": str(picture)})
        folder = Path(pub.publish(package["id"], upload_anyway=["spelling:wacthing"])["folder"])
        self.assertEqual((folder / "thumbnail.png").read_bytes(), picture.read_bytes())
        self.assertEqual(self.api.frames, [], "no frame rendered when a picture is chosen")
        webp = self.root / "cover.webp"
        if not image.save(str(webp), "WEBP"):
            self.skipTest("this Qt has no WebP writer")
        package = pub.prepare("folder", {"title": "Cover two", "thumbnail_path": str(webp)})
        folder = Path(pub.publish(package["id"], upload_anyway=["spelling:wacthing"])["folder"])
        self.assertTrue((folder / "thumbnail.jpg").is_file(), sorted(p.name for p in folder.iterdir()))
        with self.assertRaises(PublishError):
            pub.prepare("folder", {"thumbnail_path": str(self.root / "cover.gif")})

    def test_the_sign_in_is_asked_before_anything_is_exported(self):
        pub = self.pub()
        package = pub.prepare("youtube", {"title": "No account"})
        with self.assertRaises(PublishError) as caught:
            pub.publish(package["id"])
        self.assertIn("Sign in to YouTube first", str(caught.exception))
        self.assertEqual(self.api.exports, [])


# ----------------------------------------------------------------------------- commands and the fixture
class CommandTests(PublishTestCase):
    def test_every_command_example_runs_on_the_fixture_and_leaves_the_project_as_it_was(self):
        pub = self.pub()
        pub.register()
        self.assertIn("publishing", self.api.fixtures)
        self.assertEqual(sorted(self.api.registered), ["publish.check", "publish.list", "publish.prepare",
                                                       "publish.upload"])
        for spec in pub.command_specs():
            with self.subTest(command=spec["id"]):
                for key in ("id", "title", "description", "use_when", "params", "result", "reversible",
                            "destructive", "goals", "handler", "example"):
                    self.assertIn(key, spec)
                for param in spec["params"]:
                    self.assertEqual(set(param) - {"default", "choices"}, {"name", "type", "required", "description"})
                example = spec["example"]
                self.assertEqual((example["fixture"], example["expect"]), ("publishing", "same"))
                editor, refs = self.api.fixtures["publishing"]()
                self.assertEqual(editor.playhead_ms, 2000)
                args = command_fixtures.resolve(example["args"], editor, refs)
                before = editor.project.to_dict()
                value = spec["handler"](editor, **args)
                self.assertEqual(editor.project.to_dict(), before, "the project does not change")
                self.assertIsNotNone(value)
                if spec["id"] == "publish.prepare":
                    self.assertEqual(value["package"]["title"], "Test")
                    self.assertEqual(len(value["package"]["chapters"]), 3)
                if spec["id"] == "publish.check":
                    self.assertIn("spelling:wacthing", {item["id"] for item in value})
                if spec["id"] == "publish.upload":
                    self.assertEqual(value["state"], "uploaded")
                    folder = Path(value["folder"])
                    self.assertEqual(folder.parent, Path(editor.publishing_data) / "packages",
                                     "the fixture's own data, never the owner's")
                    self.assertTrue((folder / "metadata.json").is_file())
                if spec["id"] == "publish.list":
                    self.assertEqual([item["id"] for item in value], [refs["package"]])
        self.assertEqual(pub.packages(), [], "the examples never touch the host's queue")
        self.assertEqual(self.api.exports, [], "the fixture renders its own project")
        self.assertEqual(self.api.dry_runs, [], "the fixture reads its own project for the credits")

    def test_the_upload_example_exports_two_seconds_not_the_whole_fixture(self):
        """15 Nov 2026: the Self-Test's check of publish.upload took 7-39 s on a busy PC (budget 8 s): its package
        covered the whole 32 s fixture, so the example decoded 600 full-HD frames. The prepared package is now an
        In / Out package of FIXTURE_IN_OUT (2 s), and the fixture's export honours the In / Out range."""
        from media_engine import probe_media
        pub = self.pub()
        editor, refs = pub.fixture()
        package = pub.store(editor).get(refs["package"])
        self.assertEqual((package["range"], package["offset_ms"], package["duration_ms"]), ("in-out", 6000, 2000))
        spec = next(item for item in pub.command_specs() if item["id"] == "publish.upload")
        before = editor.project.to_dict()
        value = spec["handler"](editor, **command_fixtures.resolve(spec["example"]["args"], editor, refs))
        self.assertEqual(value["state"], "uploaded")
        self.assertEqual(editor.project.to_dict(), before, "the project does not change")
        exported = Path(pub.store(editor).get(refs["package"])["file"])
        self.assertTrue(exported.is_file())
        self.assertLessEqual(probe_media(exported).duration_ms, 2600, "the In / Out window only, not 32 s")

    def test_a_fixture_in_out_package_exports_only_its_window(self):
        """The fixture's own export (FixtureView) follows the package's range as the host's api.export does."""
        from media_engine import probe_media
        pub = self.pub()
        editor, _refs = pub.fixture_editor()
        editor.project.timeline_in_ms, editor.project.timeline_out_ms = 20000, 23000
        package = pub.prepare("folder", {"title": "Window", "range": "in-out"}, editor=editor)
        self.assertEqual(package["duration_ms"], 3000)
        exported = pub.export(package["id"], editor=editor)
        self.assertAlmostEqual(probe_media(exported).duration_ms, 3000, delta=400)
        editor.project.timeline_in_ms, editor.project.timeline_out_ms = 9000, 9000
        with self.assertRaises(PublishError):
            pub.export(package["id"], editor=editor)

    def test_the_upload_command_never_sends_an_unapproved_online_package(self):
        pub = self.pub()
        self.sign_in_youtube(pub)
        package = pub.prepare("youtube", {"title": "Plan's draft"})
        with self.assertRaises(PublishError) as caught:
            pub.cmd_upload(self.api.editor, package["id"])
        self.assertIn("waits for you", str(caught.exception))
        self.assertEqual(self.api.exports, [])
        self.assertEqual(self.transport.calls, [])
        self.api.editor._command_source = "dry_run"
        self.assertTrue(pub.cmd_prepare(self.api.editor, platform="folder")["dry_run"])
        self.assertEqual(len(pub.packages()), 1, "a dry run keeps no package")
        listed = pub.cmd_list(self.api.editor)
        self.assertEqual(listed[0]["title"], "Plan's draft")
        self.assertNotIn("facts", listed[0])


# ----------------------------------------------------------------------------- the model and the panel's calls
class ModelTests(PublishTestCase):
    ANSWER = {"title": "How I <edit> fast", "description": "A walk through.\nIt shows <b>cuts</b>.",
              "tags": ["editing", "#Editing", "cutroom", ""]}

    def test_write_with_the_model_from_the_transcript(self):
        provider = ScriptedProvider([dict(self.ANSWER)])
        self.api.providers = FakeProviders(provider, chosen="ollama")
        talk = self.api.editor.project.source("src-talk")
        talk.transcript = [[0, 4000, "Today I show how I edit a talk quickly."]]
        pub = self.pub()
        package = pub.prepare("youtube", {"title": "Working title"})
        pub.model_ready()
        written = pub.write_with_model(package["id"])
        self.assertEqual(written, {"title": "How I edit fast", "description": "A walk through.\nIt shows bcuts/b.",
                                   "tags": ["editing", "cutroom"]})
        system, prompt, schema = provider.requests[0]
        self.assertIn("edit a talk quickly", prompt)
        self.assertIn("0:12 Part two", prompt)
        self.assertEqual(schema["required"], ["title", "description", "tags"])
        self.assertEqual(self.api.providers.made, [("publishing", threading.current_thread().name)])
        self.assertEqual(pub.get(package["id"])["title"], "Working title", "nothing changes in the package")

    def test_consent_and_the_free_tier_notice_happen_on_the_ui_thread(self):
        provider = ScriptedProvider([dict(self.ANSWER), dict(self.ANSWER)])
        self.api.providers = FakeProviders(provider, chosen="gemini")
        pub = self.pub()
        package = pub.prepare("youtube", {"title": "T"})
        with self.assertRaises(PublishError) as caught:
            pub.write_with_model(package["id"])
        self.assertIn("off this PC", str(caught.exception))
        self.assertEqual(self.api.providers.made, [], "no consent asked from the job")
        with self.assertRaises(PublishError) as caught:
            pub.model_ready()
        self.assertIn("Google", str(caught.exception))
        pub.model_ready()
        self.assertEqual(len(self.api.providers.made), 1)
        self.assertEqual(pub.write_with_model(package["id"])["tags"], ["editing", "cutroom"], "from the captions")
        self.assertIn("wacthing", provider.requests[0][1], "the captions stand in for a missing transcript")
        local = FakeProviders(ScriptedProvider([dict(self.ANSWER)]), chosen="ollama")
        self.api.providers = local
        self.assertEqual(publishing.Publisher(self.api).write_with_model(package["id"])["title"], "How I edit fast",
                         "a local model is made in the job")

    def test_the_panels_calls_exist_with_their_keywords(self):
        pub = self.pub()
        for name in ("platforms", "set_client", "targets", "prepare", "chapters_text", "credits_text", "packages",
                     "remove", "sign_in", "sign_out", "write_with_model", "suggested_frames", "frame", "check",
                     "publish", "retry", "model_ready"):
            self.assertTrue(callable(getattr(pub, name)), name)
        for name, keywords in (("check", {"progress", "cancel"}), ("publish", {"upload_anyway", "progress", "cancel"}),
                               ("retry", {"progress", "cancel"})):
            self.assertTrue(keywords <= set(inspect.signature(getattr(pub, name)).parameters), name)
        self.assertTrue(issubclass(pub.PublishError, ValueError))
        listed = pub.platforms()
        self.assertEqual([item["id"] for item in listed], ["youtube", "tiktok", "instagram", "facebook", "folder"])
        for item in listed:
            for key in ("id", "title", "accounts", "needs_client", "limits", "needs_sign_in", "private_only",
                        "description", "signed_in"):
                self.assertIn(key, item)
        self.assertTrue(listed[0]["needs_client"])
        self.assertEqual(listed[-1]["limits"], {"summary": platforms.Folder.LIMIT_WORDS["summary"]})
        self.assertFalse(listed[-1]["private_only"])
        pub.set_client("youtube", "id.apps.googleusercontent.com", "")
        self.assertFalse(pub.platforms()[0]["needs_client"])
        self.assertEqual(self.api.secrets.values["youtube.client_id"], "id.apps.googleusercontent.com")
        self.assertEqual(pub.suggested_frames(), [3000, 15000, 25000], "3 s into each chapter")
        self.api.thumbnail_scores = lambda count=6: [{"ms": 1000, "score": 0.2, "why": "dark"},
                                                     {"ms": 9000, "score": 0.9, "why": "sharp, a face"},
                                                     {"ms": 4000, "score": 0.7, "why": "sharp"},
                                                     {"ms": 21000, "score": 0.8, "why": "a face"}]
        self.assertEqual(pub.suggested_frames(), [9000, 21000, 4000], "The host's thumbnail scores, best first")
        del self.api.thumbnail_scores
        picture = pub.frame(15000, self.api.data_dir / "frames" / "frame-15000.png")
        self.assertTrue(picture.is_file())
        self.assertEqual(self.api.frames[-1], (15000, 360))
        self.assertEqual(pub.targets()[0], "YouTube / web 1080p")

    def test_the_targets_are_the_cores_table(self):
        from export_dialog import EXPORT_TARGETS
        self.assertEqual({name: spec["size"] for name, spec in EXPORT_TARGETS.items()}, publishing.TARGETS)


class StoreTests(PublishTestCase):
    def test_remove_takes_the_export_and_the_thumbnail_and_a_damaged_queue_reads_empty(self):
        pub = self.pub()
        package = pub.prepare("folder", {"title": "Gone"})
        pub.export(package["id"])
        pub.publish(package["id"], upload_anyway=["spelling:wacthing"], reuse_export=True)
        folder = Path(pub.packages()[0]["folder"])
        pub.remove(package["id"])
        self.assertEqual(pub.packages(), [])
        self.assertFalse((self.api.data_dir / "exports" / f"{package['id']}.mp4").exists())
        self.assertEqual(list((self.api.data_dir / "thumbnails").iterdir()), [])
        self.assertTrue(folder.is_dir(), "a written package folder stays for the owner")
        with self.assertRaises(PublishError):
            pub.remove(package["id"])
        (self.api.data_dir / "packages.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(pub.packages(), [])
        data = pub.prepare("folder", {})
        stored = json.loads((self.api.data_dir / "packages.json").read_text(encoding="utf-8"))
        self.assertEqual((stored["format"], stored["packages"][0]["id"]), ("cutroom-publish-packages", data["id"]))

    def test_schedule_parsing(self):
        from datetime import datetime, timezone
        now = datetime(2026, 11, 7, 10, 0, tzinfo=timezone.utc)
        self.assertEqual(publishing.parse_schedule("2026-11-08T10:00:00+05:00", now=now), "2026-11-08T10:00:00+05:00")
        self.assertEqual(publishing.parse_schedule("2026-11-08T10:00:00Z", now=now), "2026-11-08T10:00:00+00:00")
        self.assertEqual(publishing.parse_schedule("", now=now), "")
        with self.assertRaises(PublishError):
            publishing.parse_schedule("2026-11-07T10:05:00+00:00", now=now)


class SelfCheckTests(PublishTestCase):
    def test_the_install_check_passes_on_the_stand_in_api_and_leaves_nothing(self):
        report = publishing.run_self_check(self.api)
        self.assertTrue(report.get("ok"), report)
        for words in ("chapters Intro, Part two, Part three", "misspelling found", "320x180 with api.export",
                      "LUFS", "folder package", "removed"):
            self.assertIn(words, report["detail"])
        self.assertEqual(self.api.exports[0]["settings"], {"target": "YouTube / web 1080p", "width": 320,
                                                           "height": 180, "quality": "Small File", "fast": True,
                                                           "range": "all", "overwrite": True})
        self.assertEqual(publishing.Publisher(self.api).packages(), [])
        self.assertEqual(list((self.api.data_dir / "packages").iterdir()), [])
        self.assertEqual(self.api.opened, [])


if __name__ == "__main__":
    unittest.main()
