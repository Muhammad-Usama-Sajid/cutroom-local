"""Golden sample projects (owner's command-layer safeguard 5): export a fixed set, compare with the approved renders,
show only the differences. A tiny synthetic project keeps this test short; the real set uses full-size projects."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import golden_projects
from project import Editor
from project_store import load_project, save_project


class GoldenProjectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="cutroom-golden-")
        cls.folder = Path(cls.temporary.name)
        cls.paths = golden_projects.make_synthetic(cls.folder, width=320, height=180, seconds=1.0,
                                                   only=("talk-color-title-music",))

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def edit(self, change):
        path = self.paths[0]
        editor = Editor(load_project(path))
        change(editor)
        save_project(editor.project, path)

    def test_first_run_then_approve_then_only_real_changes_are_reported(self):
        first = golden_projects.check(self.folder)
        self.assertEqual(first["changed"], ["talk-color-title-music"])
        self.assertIn("No approved render yet", first["results"]["talk-color-title-music"]["differences"][0])
        self.assertEqual(golden_projects.approve(self.folder), ["talk-color-title-music"])
        info = json.loads((self.folder / "approved" / "talk-color-title-music" / "render.json").read_text())
        self.assertEqual(len(info["frames"]), golden_projects.FRAMES)
        self.assertTrue(info["sound"])

        same = golden_projects.check(self.folder)
        self.assertEqual(same["changed"], [], "An unchanged project renders identically")
        self.assertIn("1 identical to the approved render, 0 with differences", Path(same["report"]).read_text())

        def brighter(editor):
            clip = next(c for c in editor.project.clips if c.track_id == "v1")
            effect = next(e for e in clip.effects if e.kind == "color")
            editor.update_effect(clip.id, effect.id, {"exposure": 0.8})
        self.edit(brighter)
        changed = golden_projects.check(self.folder)
        differences = changed["results"]["talk-color-title-music"]["differences"]
        self.assertTrue(any("Frame at" in item and "differs" in item for item in differences), differences)
        pictures = list((Path(changed["report"]).parent / "pictures").glob("*.png"))
        self.assertTrue(pictures, "Each changed frame gets an approved | current | difference picture")
        self.assertFalse(any("sound" in item for item in differences), "Picture-only change: the sound is the same")

        def louder_music(editor):  # -6 dB -> +6 dB under the picture's own tone: the mix rises by about 6 dB.
            music = next(c for c in editor.project.clips if c.track_id == "a1")
            editor.set_clip_audio(music.id, gain_db=6.0)
        golden_projects.approve(self.folder)
        self.edit(louder_music)
        louder = golden_projects.check(self.folder)
        differences = louder["results"]["talk-color-title-music"]["differences"]
        self.assertTrue(any("sound differs" in item for item in differences), differences)

    def test_sample_times_avoid_cuts(self):
        self.assertEqual(golden_projects.sample_times(6000, 3), [1000, 3000, 5000])

    def test_the_render_is_the_fast_export_unless_exact_is_asked(self):
        """Review of 623f310: the golden render used the exact path users no longer export with (about 500 s for the
        golden talk in a Full Self-Test). The default is Export Media's fast path; ``exact`` keeps the gate's exact
        check; a path change between the approved and the current render is named, so the two are never mistaken
        for a changed picture. An approved render from before the fast path has no "exact" fact: it was exact."""
        import media_engine
        out = self.folder / "render-test"
        with mock.patch.object(media_engine, "render_project", wraps=media_engine.render_project) as calls:
            fast = golden_projects.render(self.paths[0], out / "fast")
            exact = golden_projects.render(self.paths[0], out / "exact", exact=True)
        self.assertEqual([call.kwargs["fast"] for call in calls.call_args_list], [True, False])
        self.assertEqual((fast["exact"], exact["exact"]), (False, True))
        self.assertEqual(golden_projects.compare(out / "fast", out / "fast"), [])
        differences = golden_projects.compare(out / "exact", out / "fast")
        self.assertTrue(any("render path changed: exact (Reference quality) -> fast" in item for item in differences),
                        differences)
        facts = out / "exact" / "render.json"
        info = json.loads(facts.read_text(encoding="utf-8"))
        del info["exact"]
        facts.write_text(json.dumps(info), encoding="utf-8")
        differences = golden_projects.compare(out / "exact", out / "fast")
        self.assertTrue(any("render path changed: exact" in item for item in differences), differences)
        report = golden_projects.check(self.folder, exact=True)
        self.assertIn("on the exact path", Path(report["report"]).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
