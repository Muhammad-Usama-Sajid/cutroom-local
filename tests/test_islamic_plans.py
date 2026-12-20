"""AI plans leave ordinary music out of an Islamic video (B14; decisions R15, Q14, X13, 27).

With the owner's nasheed library known (Editor.nasheed_library), a plan step that puts ordinary music (kind music,
not in the library) on the timeline of an Islamic video is an error in the dry run (taken back, so the model's
correction round can fix it) and apply_plan refuses the whole plan if it still does. A nasheed from the library is
allowed; an ordinary video, or an unknown library, refuses nothing.
"""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import auto_plan
from auto_plan import MUSIC_REFUSAL, Plan, Step
from command_fixtures import _source, basic
from nasheeds import NasheedLibrary
from project import Editor


class IslamicPlanTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="cutroom_islamic_plans_")
        root = Path(self.folder.name)
        nasheed_dir = root / "nasheeds"
        nasheed_dir.mkdir()
        (nasheed_dir / "tala.mp3").write_bytes(b"x" * 2048)
        self.library = NasheedLibrary(root / "data")
        self.library.add_folder(nasheed_dir)
        self.before = getattr(Editor, "nasheed_library", None)
        Editor.nasheed_library = self.library
        self.addCleanup(setattr, Editor, "nasheed_library", self.before)
        self.editor, self.refs = basic()
        music = self.refs["music"]  # The fixture's music.mp3: ordinary music once its kind is music.
        self.editor.set_source_sound_type([music], "music")
        tala = _source("src-tala", "tala.mp3", "Audio", 20000, False, True)
        tala.path = str(nasheed_dir / "tala.mp3")  # The file in the owner's nasheed folder.
        self.nasheed = self.editor.add_source(tala)
        self.editor.set_source_sound_type([self.nasheed], "music")

    def tearDown(self):
        self.folder.cleanup()

    def plan(self, source_id):
        return Plan("clean_talk", "", [Step("clip.add", {"source_id": source_id, "track_id": "a2", "start_ms": 0,
                                                         "in_ms": 0, "duration_ms": 3000}, "music", 0.9)])

    def test_ordinary_music_is_an_error_in_an_islamic_video_and_a_nasheed_is_not(self):
        self.editor.set_islamic_video("on")
        music_plan, nasheed_plan = self.plan(self.refs["music"]), self.plan(self.nasheed)
        auto_plan.dry_run(self.editor.project, music_plan.steps)
        auto_plan.dry_run(self.editor.project, nasheed_plan.steps)
        self.assertEqual(music_plan.steps[0].error, MUSIC_REFUSAL)
        self.assertEqual(nasheed_plan.steps[0].error, "", "A nasheed from the library is allowed")
        clips = len(self.editor.project.clips)
        with self.assertRaisesRegex(ValueError, "ordinary music into an Islamic video"):
            auto_plan.apply_plan(self.editor, self.plan(self.refs["music"]), [0])
        self.assertEqual(len(self.editor.project.clips), clips, "Nothing was changed")
        auto_plan.apply_plan(self.editor, nasheed_plan, [0])
        self.assertEqual(len(self.editor.project.clips), clips + 1)

    def test_an_ordinary_video_or_an_unknown_library_refuses_nothing(self):
        self.editor.set_islamic_video("off")
        steps = self.plan(self.refs["music"]).steps
        auto_plan.dry_run(self.editor.project, steps)
        self.assertEqual(steps[0].error, "", "Not an Islamic video")
        self.editor.set_islamic_video("on")
        Editor.nasheed_library = None
        steps = self.plan(self.refs["music"]).steps
        auto_plan.dry_run(self.editor.project, steps)
        self.assertEqual(steps[0].error, "", "Without the library a nasheed cannot be told from music")


if __name__ == "__main__":
    unittest.main()
