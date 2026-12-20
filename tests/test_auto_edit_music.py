"""Remove Background Music by itself in Complete Edit and Clean with Rules (the owner's decision 60, "automatic and
by hand"; auto_edit_window.find_music / music_steps / AutoEditController._with_music).

In an Islamic video whose talk has music under the speech (a stand-in speech map), the voice-only sound is rendered
(a stand-in model that gives its input back, so no download is needed) and switched in by the plan's FIRST steps:
the edit's cuts then cut the new voice-only clip with its picture, and ONE undo takes back the cuts and the switch
together. Nothing for an ordinary video or a Short; a plain note, and nothing changed, while the model is not on this
PC; a clip that a step of the plan names by itself (or that changed meanwhile) keeps its music, and its file is
removed. No network.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import auto_edit_window  # noqa: E402
import auto_plan  # noqa: E402
import command_catalog  # noqa: E402
from media_engine import discover_tools, probe_media  # noqa: E402
from project import Editor, Project, clone_data  # noqa: E402
import speech_map  # noqa: E402
import vocal_separator  # noqa: E402

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def same(batch):
    """A stand-in model: the spectrum comes back as it went in."""
    return batch


def music_map(seconds: float = 6.5):
    """A speech map (20 ms frames): speech, then steady music-like sound under it."""
    count = int(seconds * 50)
    classes = np.asarray([speech_map.SPEECH] * 100 + [speech_map.MUSIC] * (count - 100), dtype=np.uint8)
    return speech_map.SpeechMap(np.full(count, -30.0), np.full(count, 1e-3), classes, -60.0, -25.0)


def make_talk(path: Path) -> Path:
    """6.5 s: a picture and a tone with two silences (1-3 s and 4-5.5 s), as tests/test_auto_edit_window.py."""
    ffmpeg, _probe = discover_tools()
    tone = "sine=frequency=300:sample_rate=48000"
    subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=6.5",
                    "-f", "lavfi", "-i", f"{tone}:duration=6.5", "-filter_complex",
                    "[1:a]volume='if(between(t,1,3)+between(t,4,5.5),0,1)':eval=frame[a]", "-map", "0:v",
                    "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(path)],
                   check=True, capture_output=True, timeout=120, creationflags=NO_WINDOW)
    return path


def talk_project(talk: Path, islamic: str = "on"):
    editor = Editor(Project.new("Bayan"))
    editor.set_sequence_settings(width=320, height=180, fps=30)
    source = editor.add_source(probe_media(talk))
    editor.set_source_sound_type([source], "dialogue")
    clip_id = editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=6500)
    editor.set_islamic_video(islamic)
    return Editor(editor.project), clip_id


def cut_plan(*steps):
    return auto_plan.Plan("clean_talk", "Two pauses", [
        auto_plan.Step("timeline.extract_many", {"ranges": [[1200, 2800], [4200, 5300]]}, "pauses", 0.8), *steps])


class MusicStepTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        command_catalog.install_commands()
        cls.root = Path(tempfile.mkdtemp(prefix="cutroom-autoedit-music-"))
        cls.talk = make_talk(cls.root / "old bayan.mp4")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def get_map(self, path, cancel_event=None):
        self.listened.append(str(path))
        return music_map()

    def setUp(self):
        self.listened = []

    def test_only_an_islamic_talk_with_music_and_never_a_short(self):
        editor, _clip = talk_project(self.talk, islamic="off")
        found = auto_edit_window.find_music(editor.project, None, "clean_talk", get_map=self.get_map, run=same,
                                            folder=self.root)
        self.assertEqual(found, {"rendered": {}, "note": ""})
        self.assertEqual(self.listened, [], "An ordinary video is not even listened to")
        editor, _clip = talk_project(self.talk)
        found = auto_edit_window.find_music(editor.project, None, "daily_short", get_map=self.get_map, run=same)
        self.assertEqual(found, {"rendered": {}, "note": ""}, "A Short is a new sequence: not here")

    def test_without_the_model_a_plain_note_and_nothing_rendered(self):
        editor, _clip = talk_project(self.talk)
        before = sorted(self.root.iterdir())
        with tempfile.TemporaryDirectory(prefix="cutroom-no-model-") as data:
            found = auto_edit_window.find_music(editor.project, data, "clean_talk", get_map=self.get_map,
                                                folder=self.root)
        self.assertEqual(found, {"rendered": {}, "note": auto_edit_window.MUSIC_NOT_READY})
        self.assertIn("not removed", found["note"])
        self.assertEqual(sorted(self.root.iterdir()), before)

    def test_the_switch_goes_first_and_the_whole_edit_is_one_undo(self):
        editor, clip_id = talk_project(self.talk)
        snapshot = clone_data(editor.project)
        found = auto_edit_window.find_music(snapshot, None, "clean_talk", get_map=self.get_map, run=same,
                                            folder=self.root)
        path, voice = found["rendered"][clip_id]
        self.assertEqual(voice.duration_ms, 6500, "The voice-only sound keeps the clip's length")
        plan, placeholders = cut_plan(), {}
        count, note = auto_edit_window.music_steps(editor.project, plan, found, snapshot, placeholders)
        self.assertEqual((count, note), (1, ""))
        first = plan.steps[0]
        self.assertEqual((first.cmd, first.args["clip_id"], first.own_fix), ("audio.remove_music", clip_id, True))
        self.assertEqual(auto_edit_window.default_ticks(plan), [0, 1], "Ticked with the edit")
        self.assertIsInstance(plan.to_dict()["steps"][0]["args"]["new_source"], str, "The plan stays plain data")
        before, steps = editor.project, len(editor._undo)
        auto_plan.apply_plan(editor, plan, auto_edit_window.default_ticks(plan), placeholders=placeholders)
        self.assertEqual(len(editor._undo), steps + 1, "One undo step")
        project = editor.project
        pictures = [clip for clip in project.clips if project.track(clip.track_id).kind == "Video"]
        voices = [clip for clip in project.clips if project.source(clip.source_id).path == str(path)]
        self.assertTrue(pictures and not any(clip.sound for clip in pictures), "The old sound is off")
        self.assertEqual(sum(clip.duration_ms for clip in voices), sum(clip.duration_ms for clip in pictures),
                         "The cuts cut the voice-only sound with its picture")
        self.assertEqual(sorted((clip.start_ms, clip.duration_ms) for clip in voices),
                         sorted((clip.start_ms, clip.duration_ms) for clip in pictures))
        self.assertEqual(project.duration_ms, 6500 - 1600 - 1100)
        editor.undo()
        self.assertEqual(editor.project, before, "One undo takes back the cuts and the music together")

    def test_a_clip_a_step_names_or_that_changed_keeps_its_music(self):
        editor, clip_id = talk_project(self.talk)
        snapshot = clone_data(editor.project)
        found = auto_edit_window.find_music(snapshot, None, "clean_talk", get_map=self.get_map, run=same,
                                            folder=self.root)
        path = found["rendered"][clip_id][0]
        plan = cut_plan(auto_plan.Step("audio.processing", {"clip_id": clip_id, "values": {"highpass_hz": 80}},
                                       "rumble", 0.9))
        count, note = auto_edit_window.music_steps(editor.project, plan, found, snapshot, {})
        self.assertEqual(count, 0)
        self.assertEqual([step.cmd for step in plan.steps], ["timeline.extract_many", "audio.processing"])
        self.assertIn("old bayan.mp4", note)
        self.assertIn("Remove Background Music", note)
        self.assertFalse(path.exists(), "Its voice-only file is removed")
        found = auto_edit_window.find_music(snapshot, None, "clean_talk", get_map=self.get_map, run=same,
                                            folder=self.root)
        editor.trim_clip(clip_id, 0, 6000)  # The owner trimmed it while its music was being removed.
        count, note = auto_edit_window.music_steps(editor.project, cut_plan(), found, snapshot, {})
        self.assertEqual(count, 0)
        self.assertIn("the clip changed", note)


class ControllerTests(unittest.TestCase):
    """The window's part: Clean with Rules on an Islamic talk, and Complete Edit's apply stage."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.root = Path(tempfile.mkdtemp(prefix="cutroom-autoedit-music-window-"))
        cls.talk = make_talk(cls.root / "old bayan.mp4")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def window(self):
        import main_window
        import uuid
        window = main_window.MainWindow(data_dir=self.root / f"appdata-{uuid.uuid4().hex[:8]}", offer_recovery=False)
        window._error = mock.Mock()
        editor, _clip = talk_project(self.talk)
        window.editor.reset(editor.project, saved=True)
        window._refresh()
        self.addCleanup(self.close, window)
        return window

    def close(self, window):
        window.editor.mark_saved()
        window.close()
        window.deleteLater()
        self.app.processEvents()

    def wait(self, condition, seconds=120):
        import time
        deadline = time.perf_counter() + seconds
        while time.perf_counter() < deadline:
            self.app.processEvents()
            if condition():
                return True
            time.sleep(0.01)
        return False

    def test_clean_with_rules_removes_the_music_in_the_same_undo(self):
        window = self.window()
        controller = window.auto_edit
        before = window.editor.project
        with mock.patch.object(speech_map, "get_map", lambda path, cancel_event=None: music_map()), \
                mock.patch.object(vocal_separator, "_ready", return_value=True), \
                mock.patch.object(vocal_separator, "load_runner", return_value=same):
            controller.rules()
            self.assertTrue(self.wait(lambda: controller.job is None and controller.last_change))
        window._error.assert_not_called()
        plan = controller.last_change[0]
        self.assertEqual(plan.steps[0].cmd, "audio.remove_music")
        self.assertEqual(plan.steps[1].cmd, "timeline.extract_many")
        project = window.editor.project
        self.assertTrue(any(project.track(clip.track_id).kind == "Audio" for clip in project.clips))
        self.assertLess(project.duration_ms, 6500 - 2500)
        self.assertIn(auto_edit_window.MUSIC_REMOVED.format(count=1), window.statusBar().currentMessage())
        window.editor.undo()
        self.assertEqual(window.editor.project, before, "The pauses and the music: one undo")

    def test_clean_with_rules_without_the_model_cuts_and_says_so(self):
        window = self.window()
        controller = window.auto_edit
        with mock.patch.object(speech_map, "get_map", lambda path, cancel_event=None: music_map()):
            controller.rules()
            self.assertTrue(self.wait(lambda: controller.job is None and controller.last_change))
        project = window.editor.project
        self.assertEqual([step.cmd for step in controller.last_change[0].steps][:1], ["timeline.extract_many"])
        self.assertTrue(all(clip.sound for clip in project.clips), "The sound is as it was")
        self.assertIn(auto_edit_window.MUSIC_NOT_READY, window.statusBar().currentMessage())

    def test_complete_edit_looks_for_music_before_its_apply(self):
        order = []
        plan = cut_plan()

        def with_music(the_plan, placeholders, then):
            order.append("music")
            the_plan.steps.insert(0, auto_plan.Step("audio.remove_music", {}, "music", 0.9))
            then(1, "")
        bar = mock.Mock()
        bar.currentMessage.return_value = "Auto Edit applied 2 changes."
        controller = SimpleNamespace(
            window=SimpleNamespace(editor=SimpleNamespace(project=Project.new("x")), statusBar=lambda: bar),
            journal=mock.Mock(), _with_music=with_music, _complete_job=None,
            _with_speech=lambda the_plan, placeholders, then: then(0, ""),  # No talk to enhance (test_enhance_talk).
            apply_now=mock.Mock(side_effect=lambda the_plan, *args, **kwargs: order.append(
                [step.cmd for step in the_plan.steps]) or True))
        controller._say_music = lambda applied, count, note: auto_edit_window.AutoEditController._say_music(
            controller, applied, count, note)
        controller._say_speech = lambda applied, count, note: auto_edit_window.AutoEditController._say_speech(
            controller, applied, count, note)
        controller._complete_apply = lambda *args: auto_edit_window.AutoEditController._complete_apply(
            controller, *args)
        job = SimpleNamespace(id="job-1", finish="preview")
        auto_edit_window.AutoEditController._complete_apply(controller, job, plan, None, None, {}, [])
        self.assertEqual(order, ["music", ["audio.remove_music", "timeline.extract_many"]])
        bar.showMessage.assert_called_with("Auto Edit applied 2 changes. " +
                                           auto_edit_window.MUSIC_REMOVED.format(count=1))


if __name__ == "__main__":
    unittest.main()
