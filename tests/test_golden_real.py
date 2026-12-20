"""Golden projects from the licensed golden media (decisions S01, Q13, X12, 28): built by code, every file checked
against its SHA-256 first, a missing or changed file skips the project (never fabricated), the owner's Islamic rules
(protected recitation, no ordinary music) checked at build and at every check, and the first render approved only by
the explicit approve command. Nothing here renders: the projects are built from tiny fake media laid out like
tests/golden_media.json, and the check's render is replaced by a stand-in."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from checksums import file_sha256
import golden_projects
import golden_real
from project import Editor
from project_store import load_project, save_project

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
FAKE_CUES = """WEBVTT

00:00:00.000 --> 00:00:00.000


00:00:00.500 --> 00:00:02.000 A:middle
&gt;&gt; First words here

00:00:03.500 --> 00:00:05.000 A:middle
second line
of a cue

00:00:12.200 --> 00:00:14.000
SPEAKER ONE: Hello.

00:00:14.000 --> 00:00:16.500
SPEAKER TWO: Hello back.
"""


def _ffmpeg(*args):
    from media_engine import discover_tools
    subprocess.run([discover_tools()[0], "-v", "error", "-y", *map(str, args)], check=True, capture_output=True,
                   timeout=120, creationflags=NO_WINDOW)


class GoldenRealTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="cutroom-golden-real-")
        cls.base = Path(cls.temporary.name)
        cls.root, cls.folder = cls.base / "repo", cls.base / "golden"
        bases = cls.base / "bases"
        bases.mkdir()
        # Three tiny files stand in for every kind in the manifest: picture and sound, picture only, sound only.
        both, picture, sound = bases / "both.mp4", bases / "picture.mp4", bases / "sound.wav"
        _ffmpeg("-f", "lavfi", "-i", "testsrc2=s=64x36:r=5:d=130", "-f", "lavfi", "-i",
                "sine=frequency=440:sample_rate=8000:duration=130", "-c:v", "libx264", "-preset", "ultrafast",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", both)
        _ffmpeg("-f", "lavfi", "-i", "testsrc2=s=64x36:r=5:d=130", "-c:v", "libx264", "-preset", "ultrafast",
                "-pix_fmt", "yuv420p", picture)
        _ffmpeg("-f", "lavfi", "-i", "sine=frequency=330:sample_rate=8000:duration=130", sound)
        real = json.loads((REPO / "tests" / "golden_media.json").read_text(encoding="utf-8"))
        used = {media_id for spec in golden_real.SPECS for media_id in spec.media} | {"M2", "Q1", "B1"}
        files = []
        for entry in real["files"]:
            if entry["id"] not in used:
                continue
            entry = json.loads(json.dumps(entry))
            target = cls.root / entry["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            fake = sound if not entry.get("video") else both if (entry.get("audio") or {}).get("present") else picture
            shutil.copyfile(fake, target)
            entry["sha256"], entry["bytes"] = file_sha256(target), target.stat().st_size
            for side in entry.get("sidecars", []):
                side_path = cls.root / side["path"]
                side_path.write_text(FAKE_CUES, encoding="utf-8")
                side["sha256"], side["bytes"] = file_sha256(side_path), side_path.stat().st_size
            files.append(entry)
        cls.manifest = cls.base / "golden_media.json"
        cls.manifest.write_text(json.dumps({"files": files}), encoding="utf-8")
        cls.result = golden_real.build(cls.folder, manifest_path=cls.manifest, root=cls.root)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def build(self, folder, **options):
        return golden_real.build(folder, manifest_path=self.manifest, root=self.root, **options)

    def project_path(self, name, folder=None):
        return (folder or self.folder) / "projects" / f"real-{name}.cutroom"

    def test_every_project_is_built_short_with_the_record_of_its_files(self):
        self.assertEqual(self.result["skipped"], {})
        self.assertEqual(len(self.result["built"]), len(golden_real.SPECS))
        self.assertTrue(5 <= len(golden_real.SPECS) <= 10)
        manifest = golden_real.load_manifest(self.manifest)
        for spec in golden_real.SPECS:
            path = self.project_path(spec.name)
            project = load_project(path)
            self.assertTrue(4000 <= project.duration_ms <= 8000, (spec.name, project.duration_ms))
            self.assertEqual((project.width, project.height), (spec.width, spec.height))
            record = json.loads(golden_real.record_path(path).read_text(encoding="utf-8"))
            self.assertEqual(record["islamic"], spec.islamic)
            recorded = {item["id"]: item for item in record["media"]}
            for media_id in spec.media:
                self.assertEqual(recorded[media_id]["sha256"], manifest[media_id]["sha256"])
                self.assertIn("licence", recorded[media_id])
            used = {golden_real._key(source.path) for source in project.sources if source.path}
            self.assertEqual(used, {golden_real._key(item["path"]) for item in record["media"]
                                    if item["category"] != "captions"}, f"{spec.name} uses only recorded files")
        talking = load_project(self.project_path("talking-head-captions"))
        captions = [project_source.graphic.text for project_source in talking.sources if project_source.graphic]
        self.assertIn("second line of a cue", captions, "Captions come from the media's own caption file")
        ducking = load_project(self.project_path("music-ducking"))
        self.assertEqual((ducking.track("a2").duck_under, ducking.track("a2").duck_ratio), ("a1", 8.0))

    def test_an_existing_project_is_kept_unless_rebuild_is_asked(self):
        again = self.build(self.folder, names=["real-motion-graphics"])
        self.assertEqual((again["built"], again["kept"]), ([], ["real-motion-graphics"]))

    def test_the_quran_project_protects_every_recitation_and_has_no_music(self):
        path = self.project_path("quran-recitation-protected")
        project = load_project(path)
        record = json.loads(golden_real.record_path(path).read_text(encoding="utf-8"))
        self.assertTrue(record["islamic"])
        recitations = [source for source in project.sources if "quran_islamic" in source.path]
        self.assertEqual(len(recitations), 2)
        for source in recitations:
            self.assertEqual(source.protected_ranges, [[0, source.duration_ms]])
        self.assertFalse([source for source in project.sources if source.sound_type == "music"])
        self.assertEqual(golden_real.after_load(path), [])
        with self.assertRaisesRegex(ValueError, "protected"):
            Editor(project).extract_ranges([(4500, 5500)])

    def test_music_in_an_islamic_project_and_recitation_elsewhere_are_refused(self):
        folder = self.base / "refused"
        islamic = golden_real.Spec("islamic-with-music", "x", True, ("Q1", "M2"), 320, 180, 30,
                                   lambda b: (b.clip("Q1", "a1", 0, 0, 3000), b.clip("M2", "a2", 0, 0, 3000)))
        elsewhere = golden_real.Spec("recitation-not-islamic", "x", False, ("Q1",), 320, 180, 30,
                                     lambda b: b.clip("Q1", "a1", 0, 0, 3000))
        too_long = golden_real.Spec("too-long", "x", False, ("B1",), 320, 180, 30,
                                    lambda b: b.clip("B1", "v1", 0, 0, 999_000))
        result = self.build(folder, specs=(islamic, elsewhere, too_long))
        self.assertEqual(result["built"], [])
        self.assertIn("no ordinary music in Islamic videos", result["skipped"]["real-islamic-with-music"])
        self.assertIn("only in an Islamic project", result["skipped"]["real-recitation-not-islamic"])
        self.assertIn("the project needs it up to 999 s", result["skipped"]["real-too-long"])
        self.assertFalse((folder / "projects").exists() and list((folder / "projects").iterdir()),
                         "A refused project is never saved")

    def test_an_edited_islamic_project_that_breaks_the_rules_is_reported_at_check(self):
        folder = self.base / "edited"
        shutil.copytree(self.folder / "projects", folder / "projects")
        path = self.project_path("quran-recitation-protected", folder)
        editor = Editor(load_project(path))
        music = editor.add_source(__import__("media_engine").probe_media(
            self.root / golden_real.load_manifest(self.manifest)["M2"]["path"]))
        editor.add_clip(music, "a2", start_ms=0, in_ms=0, duration_ms=2000)
        recitation = next(source for source in editor.project.sources if "surah_yusuf" in source.path)
        editor.set_source_protected_ranges(recitation.id, [])
        save_project(editor.project, path)
        problems = golden_real.after_load(path)
        self.assertTrue(any("music in an Islamic project" in item for item in problems), problems)
        self.assertTrue(any("not inside a protected range" in item for item in problems), problems)
        with mock.patch.object(golden_projects, "render", side_effect=self.fake_render):
            result = golden_projects.check(folder, names=[path.stem])
        self.assertTrue(any("music in an Islamic project" in item
                            for item in result["results"][path.stem]["differences"]))

    def test_a_missing_or_changed_file_skips_the_project_and_nothing_is_made_up(self):
        manifest = json.loads(self.manifest.read_text(encoding="utf-8"))
        changed = self.base / "changed.json"
        for entry in manifest["files"]:
            if entry["id"] == "O1":
                entry["sha256"] = "0" * 64
            if entry["id"] == "B4":
                entry["path"] = entry["path"].replace(".mp4", "-gone.mp4")
        changed.write_text(json.dumps(manifest), encoding="utf-8")
        folder = self.base / "skipped"
        result = golden_real.build(folder, manifest_path=changed, root=self.root,
                                   names=["real-motion-graphics", "real-music-ducking", "real-vertical-short"])
        self.assertEqual(result["built"], ["real-vertical-short"])
        self.assertIn("O1", result["skipped"]["real-motion-graphics"])
        self.assertIn("SHA-256 differs", result["skipped"]["real-motion-graphics"])
        self.assertIn("is missing", result["skipped"]["real-music-ducking"])
        self.assertFalse(self.project_path("motion-graphics", folder).exists())
        self.assertFalse(self.project_path("music-ducking", folder).exists())
        self.assertIn("Skipped real-music-ducking", golden_real.summary(result))

    @staticmethod
    def fake_render(project_path, out_dir, **_options):
        """The check's export, replaced: the facts of a render without exporting anything."""
        if out_dir.exists():
            shutil.rmtree(out_dir)
        out_dir.mkdir(parents=True)
        info = {"project": project_path.stem, "duration_ms": 5000, "width": 1280, "height": 720, "fps": "30",
                "quick": False, "exact": False, "export_s": 0.1, "frames": [], "sound": False}
        (out_dir / "sound.json").write_text("null", encoding="utf-8")
        (out_dir / "render.json").write_text(json.dumps(info), encoding="utf-8")
        return info

    def test_check_renders_only_unchanged_media_and_approval_is_explicit(self):
        folder = self.base / "check"
        self.build(folder, names=["real-documentary-broll-titles", "real-difficult-files"])
        documentary, difficult = "real-documentary-broll-titles", "real-difficult-files"
        with mock.patch.object(golden_projects, "render", side_effect=self.fake_render) as rendered:
            first = golden_projects.check(folder)
        self.assertEqual(rendered.call_count, 2)
        self.assertEqual(first["changed"], [difficult, documentary])
        for name in (difficult, documentary):
            self.assertIn("No approved render yet", first["results"][name]["differences"][0])
        self.assertFalse((folder / "approved").exists(), "The first run is never approved by itself")
        self.assertEqual(golden_projects.approve(folder, [documentary]), [documentary])

        # A file of the difficult project changes after the build: that project is skipped, not rendered, and
        # its earlier render is removed so it cannot be approved by mistake.
        entry = golden_real.load_manifest(self.manifest)["D3"]
        media = self.root / entry["path"]
        kept = media.read_bytes()
        try:
            media.write_bytes(kept + b"changed")
            with mock.patch.object(golden_projects, "render", side_effect=self.fake_render) as rendered:
                second = golden_projects.check(folder)
            self.assertEqual([call.args[0].stem for call in rendered.call_args_list], [documentary])
        finally:
            media.write_bytes(kept)
        self.assertEqual(second["skipped"], [difficult])
        self.assertEqual(second["changed"], [], "The approved documentary renders the same")
        self.assertTrue(any("D3" in item and "has changed" in item
                            for item in second["results"][difficult]["differences"]))
        report = Path(second["report"]).read_text(encoding="utf-8")
        self.assertIn("1 skipped", report)
        self.assertIn(f"## {difficult} (skipped, not exported)", report)
        self.assertFalse((folder / "current" / difficult).exists())
        self.assertEqual(golden_projects.approve(folder), [documentary], "A skipped project cannot be approved")

    def test_an_incomplete_render_is_never_approved(self):
        folder = self.base / "incomplete"
        (folder / "current" / "half-done" / "frames").mkdir(parents=True)
        self.assertEqual(golden_projects.approve(folder), [])

    def test_caption_files_as_nasa_writes_them(self):
        cues = golden_real.read_cues(FAKE_CUES)
        self.assertEqual(cues[0], (500, 2000, "First words here"))
        self.assertEqual(cues[1], (3500, 5000, "second line of a cue"))
        self.assertEqual(len(cues), 4, "The empty cue is left out")
        srt = ("1\r\n00:00:00,480 --> 00:00:01,681\r\nThis is cutting edge.  \r\n\r\n"
               "2\r\n01:00:01,000 --> 01:00:02,500\r\nB\r\n")
        self.assertEqual(golden_real.read_cues(srt), [(480, 1681, "This is cutting edge."), (3601000, 3602500, "B")])

    @unittest.skipUnless(os.name == "nt", "The offscreen platform's missing fonts are a Windows matter")
    def test_a_golden_render_has_the_system_fonts(self):
        """The first real check drew every title and caption as empty boxes: Qt's offscreen platform found no font.
        A fresh process (as `golden_projects.py check` runs) must see the system's fonts."""
        environment = {key: value for key, value in os.environ.items() if key != "QT_QPA_FONTDIR"}
        environment["QT_QPA_PLATFORM"] = "offscreen"
        code = ("import golden_projects; golden_projects._qt_application(); "
                "from PySide6.QtGui import QFontDatabase; print(len(QFontDatabase.families()))")
        result = subprocess.run([sys.executable, "-B", "-c", code], cwd=REPO, env=environment, capture_output=True,
                                text=True, timeout=120, creationflags=NO_WINDOW)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertGreater(int(result.stdout.strip().splitlines()[-1]), 0, "No font: every title would be boxes")

    def test_the_real_manifest_names_every_file_the_projects_use(self):
        manifest = golden_real.load_manifest()
        for spec in golden_real.SPECS:
            for media_id in spec.media:
                self.assertIn(media_id, manifest)
            self.assertEqual(golden_real.rule_problems(spec.islamic, spec.media, manifest), [], spec.name)
            if spec.islamic:
                self.assertFalse(any(manifest[media_id]["category"] == "music" for media_id in spec.media))
        self.assertTrue(any(spec.islamic for spec in golden_real.SPECS))


if __name__ == "__main__":
    unittest.main()
