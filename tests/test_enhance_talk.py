"""Enhance Speech on talk in Complete Edit and the Vidu chat (the owner's decision 83: "Vidu may use Enhance Speech on
talk. Never on recitation."; craft_steps.enhance_targets, speech_enhance.find_speech / speech_steps,
AutoEditController._with_speech).

Before: Vidu's voice step was only audio.processing with the Talk chain; Enhance Speech (DPDFNet) was owner-only and
never used by the edit. Now every talk clip the plan cleans with the Talk chain gets its sound rendered by Enhance
Speech (90 %) when the model is on this PC, switched in right after its cleanup step (before every cut, ONE undo),
and the Talk chain after it has no second noise reduction (no RNNoise, no afftdn: audio_cleanup.ENHANCED_TALK).
Never a clip holding protected recitation (in the source or found by the design), never a clip another audio step
names; a plain note when the model is missing; everything goes back when the plan would not check out with it.
The model is a stand-in that gives its input back (no download, no network).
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

import audio_cleanup  # noqa: E402
import auto_edit_window  # noqa: E402
import auto_plan  # noqa: E402
import command_catalog  # noqa: E402
import craft_steps  # noqa: E402
from media_engine import discover_tools, probe_media  # noqa: E402
from project import Editor, Project, clone_data  # noqa: E402
import speech_enhance  # noqa: E402
from tests.test_craft_steps import brief_of, playbook_for, talk  # noqa: E402
from tests.test_speech_enhance import delay_runner  # noqa: E402

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
RUNNER = delay_runner("dpdfnet2-48k")


def make_talk(path: Path) -> Path:
    """6.5 s: a picture and a tone with two silences (1-3 s and 4-5.5 s)."""
    ffmpeg, _probe = discover_tools()
    tone = "sine=frequency=300:sample_rate=48000"
    subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=6.5",
                    "-f", "lavfi", "-i", f"{tone}:duration=6.5", "-filter_complex",
                    "[1:a]volume='if(between(t,1,3)+between(t,4,5.5),0,1)':eval=frame[a]", "-map", "0:v",
                    "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(path)],
                   check=True, capture_output=True, timeout=120, creationflags=NO_WINDOW)
    return path


def talk_project(path: Path, protected=()):
    editor = Editor(Project.new("Talk"))
    editor.set_sequence_settings(width=320, height=180, fps=30)
    source = editor.add_source(probe_media(path))
    editor.set_source_sound_type([source], "dialogue")
    if protected:
        editor.set_source_protected_ranges(source, [list(item) for item in protected])
    clip_id = editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=6500)
    return Editor(editor.project), clip_id


def cleanup(clip_id, profile="Talk"):
    return auto_plan.Step("audio.processing", {"clip_id": clip_id, "values": audio_cleanup.profile_values(profile)},
                          "Clean the voice", 0.6)


def cut():
    return auto_plan.Step("timeline.extract_many", {"ranges": [[1200, 2800], [4200, 5300]]}, "pauses", 0.8)


class ChainTests(unittest.TestCase):
    def test_the_talk_chain_after_enhance_speech_has_no_second_noise_reduction(self):
        values = audio_cleanup.enhanced_talk_values()
        self.assertNotIn("voice_denoise", values)
        self.assertNotIn("denoise_db", values)
        chain = audio_cleanup.filters(values)
        self.assertFalse([item for item in chain if item.startswith(("arnndn", "afftdn"))], chain)
        talk_chain = audio_cleanup.filters(audio_cleanup.profile_values("Talk"))
        self.assertEqual([item for item in talk_chain if not item.startswith(("arnndn", "afftdn"))], chain,
                         "The rest of the Talk chain stays: rumble cut, presence, compressor, limiter")
        self.assertEqual(audio_cleanup.ENHANCED_STRENGTH, 90, "Measured on his IMG_7232 / 7230 / 7233")
        values["mid_db"] = 9
        self.assertEqual(audio_cleanup.enhanced_talk_values()["mid_db"], 3, "A copy each time")


class TargetTests(unittest.TestCase):
    """Which clips Enhance Speech takes: the plan's talk clips, never recitation."""

    def test_a_verse_the_design_found_gets_the_recitation_profile_and_no_enhance(self):
        editor = talk()
        project = editor.project
        brief = brief_of(project, "clean the audio")
        brief.protected = [(12000, 15000, "verse")]  # Found by the design: not in the source's protected ranges.
        steps = craft_steps.cleaning_steps(project, brief, playbook_for("warm_family", brief), [])
        self.assertEqual(steps[0].args["values"], audio_cleanup.profile_values("Recitation"),
                         "A clip holding a verse is cleaned gently")
        self.assertEqual(craft_steps.enhance_targets(project, steps), [], "and never enhanced")
        brief.protected = []
        steps = craft_steps.cleaning_steps(project, brief, playbook_for("warm_family", brief), [])
        self.assertEqual(craft_steps.enhance_targets(project, steps), [(0, project.clips[0].id)])

    def test_never_recitation_a_separated_sound_or_a_clip_another_audio_step_names(self):
        editor = talk(protected=[(32000, 36000)])
        first = editor.project.clips[0].id
        second = editor.split_clip(first, 30000)
        project = editor.project
        holding = auto_plan.Step("audio.processing", {"clip_id": second,
                                                      "values": audio_cleanup.profile_values("Talk")}, "", 0.6)
        steps = [cleanup(first), holding]
        self.assertEqual(craft_steps.enhance_targets(project, steps), [(0, first)],
                         "The clip with protected recitation is never enhanced, even with Talk values")
        recitation = [cleanup(first, "Recitation")]
        self.assertEqual(craft_steps.enhance_targets(project, recitation), [])
        named = [cleanup(first), auto_plan.Step("audio.volume_key", {"clip_id": first, "local_ms": 0,
                                                                     "gain_db": -3.0}, "", 0.6)]
        self.assertEqual(craft_steps.enhance_targets(project, named), [], "Its sound is switched off after the switch")
        editor.set_clip_audio_processing(first, {"profile": 1})
        self.assertEqual(craft_steps.enhance_targets(editor.project, [cleanup(first)]), [],
                         "The owner's Recitation profile")


class RenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        command_catalog.install_commands()
        cls.root = Path(tempfile.mkdtemp(prefix="cutroom-enhance-talk-"))
        cls.talk = make_talk(cls.root / "talk.mp4")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def found(self, project, steps):
        return speech_enhance.find_speech(project, None, steps, folder=self.root, make_runner=RUNNER)

    def test_without_the_model_a_plain_note_and_nothing_rendered(self):
        editor, clip_id = talk_project(self.talk)
        before = sorted(self.root.iterdir())
        with tempfile.TemporaryDirectory(prefix="cutroom-no-model-") as data:
            found = speech_enhance.find_speech(editor.project, data, [cleanup(clip_id)], folder=self.root)
        self.assertEqual(found, {"rendered": {}, "note": speech_enhance.SPEECH_NOT_READY})
        self.assertEqual(sorted(self.root.iterdir()), before)
        self.assertEqual(speech_enhance.find_speech(editor.project, None, [cut()], make_runner=RUNNER),
                         {"rendered": {}, "note": ""}, "No talk cleaned: nothing to do")

    def test_the_switch_follows_the_cleanup_before_the_cuts_and_the_edit_is_one_undo(self):
        editor, clip_id = talk_project(self.talk)
        snapshot = clone_data(editor.project)
        plan = auto_plan.Plan("clean_talk", "Clean", [cleanup(clip_id), cut()])
        found = self.found(snapshot, plan.steps)
        path, sound = found["rendered"][clip_id]
        self.assertIn("enhanced 90", path.name, "Enhance Speech at 90 %")
        self.assertEqual(sound.duration_ms, 6500)
        placeholders = {}
        count, note = speech_enhance.speech_steps(editor.project, plan.steps, found, snapshot, placeholders)
        self.assertEqual(count, 1)
        self.assertIn(speech_enhance.SPEECH_DONE.format(count=1), note)
        self.assertEqual([step.cmd for step in plan.steps],
                         ["audio.processing", "audio.enhance_speech", "timeline.extract_many"])
        self.assertEqual(plan.steps[0].args["values"], audio_cleanup.ENHANCED_TALK, "No second noise reduction")
        switch = plan.steps[1]
        self.assertTrue(switch.own_fix)
        self.assertIsInstance(plan.to_dict()["steps"][1]["args"]["new_source"], str, "The plan stays plain data")
        before, depth = editor.project, len(editor._undo)
        auto_plan.apply_plan(editor, plan, auto_edit_window.default_ticks(plan), placeholders=placeholders)
        self.assertEqual(len(editor._undo), depth + 1, "One undo step")
        project = editor.project
        pictures = [clip for clip in project.clips if project.track(clip.track_id).kind == "Video"]
        voices = [clip for clip in project.clips if project.source(clip.source_id).path == str(path)]
        self.assertTrue(pictures and not any(clip.sound for clip in pictures), "The camera's sound is off")
        self.assertEqual(sorted((clip.start_ms, clip.duration_ms) for clip in voices),
                         sorted((clip.start_ms, clip.duration_ms) for clip in pictures),
                         "The cuts cut the enhanced sound with its picture")
        self.assertTrue(all(clip.audio_processing == audio_cleanup.ENHANCED_TALK for clip in voices))
        self.assertEqual({project.track(clip.track_id).name for clip in voices}, {speech_enhance.VOICE_TRACK},
                         "Its own track: the sound accents' track (the first free one) is turned down")
        self.assertEqual(project.source(voices[0].source_id).sound_type, "dialogue", "Still speech under a bed")
        editor.undo()
        self.assertEqual(editor.project, before, "One undo takes back the cuts and the switch together")

    def test_a_changed_clip_or_a_plan_that_no_longer_checks_out_keeps_the_talk_chain(self):
        editor, clip_id = talk_project(self.talk)
        snapshot = clone_data(editor.project)
        steps = [cleanup(clip_id), cut()]
        found = self.found(snapshot, steps)
        path = found["rendered"][clip_id][0]
        editor.trim_clip(clip_id, 0, 6000)  # The owner trimmed it while the voice was being enhanced.
        count, note = speech_enhance.speech_steps(editor.project, steps, found, snapshot, {})
        self.assertEqual(count, 0)
        self.assertIn("the clip changed", note)
        self.assertFalse(path.exists(), "Its file is removed")
        self.assertEqual(steps[0].args["values"], audio_cleanup.profile_values("Talk"))
        editor, clip_id = talk_project(self.talk)
        snapshot = clone_data(editor.project)
        steps = [cleanup(clip_id), cut()]
        found = self.found(snapshot, steps)
        path = found["rendered"][clip_id][0]
        placeholders = {}

        def refuse(project, trial, holders=None, **_kwargs):
            trial[-1].error = "Refused on the copy."
            return trial
        with mock.patch.object(auto_plan, "dry_run", side_effect=refuse):
            count, note = speech_enhance.speech_steps(editor.project, steps, found, snapshot, placeholders)
        self.assertEqual(count, 0)
        self.assertEqual([step.cmd for step in steps], ["audio.processing", "timeline.extract_many"])
        self.assertEqual(steps[0].args["values"], audio_cleanup.profile_values("Talk"), "The Talk chain is back")
        self.assertEqual(placeholders, {})
        self.assertFalse(path.exists())
        self.assertIn("Talk chain", note)

    def test_a_short_s_new_sequence_gets_the_enhanced_voice_too(self):
        editor, clip_id = talk_project(self.talk)
        snapshot = clone_data(auto_plan.plan_base(editor.project, "daily_short"))
        plan = auto_plan.Plan("daily_short", "A Short", [cleanup(clip_id), cut()])
        found = self.found(snapshot, plan.steps)
        path = found["rendered"][clip_id][0]
        placeholders = {}
        count, _note = speech_enhance.speech_steps(auto_plan.plan_base(editor.project, "daily_short"), plan.steps,
                                                   found, snapshot, placeholders, derived=True)
        self.assertEqual(count, 1)
        original = clone_data(editor.project)
        name = auto_plan.apply_plan(editor, plan, auto_edit_window.default_ticks(plan), placeholders=placeholders)
        self.assertTrue(name)
        project = editor.project
        self.assertEqual(project.sequence_name, name, "The Short is open")
        voices = [clip for clip in project.clips if project.source(clip.source_id).path == str(path)]
        pictures = [clip for clip in project.clips if project.track(clip.track_id).kind == "Video"]
        self.assertEqual(sorted((clip.start_ms, clip.duration_ms) for clip in voices),
                         sorted((clip.start_ms, clip.duration_ms) for clip in pictures))
        kept = project.other_sequences[original.sequence_name]
        self.assertEqual([clip.get("sound", True) for clip in kept["clips"]], [True],
                         "The sequence it started from keeps its own sound")

    def test_recitation_is_never_rendered(self):
        editor, clip_id = talk_project(self.talk, protected=[(2000, 3000)])
        found = self.found(editor.project, [cleanup(clip_id)])
        self.assertEqual(found["rendered"], {})


class ApplyStageTests(unittest.TestCase):
    """Complete Edit's apply stage (the menu and the Vidu chat): Enhance Speech, then the music, then the apply."""

    def controller(self, order, bar):
        def with_speech(the_plan, placeholders, then):
            order.append("speech")
            the_plan.steps.insert(1, auto_plan.Step("audio.enhance_speech", {}, "voice", 0.9))
            then(1, speech_enhance.SPEECH_DONE.format(count=1))

        def with_music(the_plan, placeholders, then):
            order.append("music")
            then(0, "")
        controller = SimpleNamespace(
            window=SimpleNamespace(editor=SimpleNamespace(project=Project.new("x")), statusBar=lambda: bar),
            journal=mock.Mock(), _with_speech=with_speech, _with_music=with_music, _complete_job=None,
            apply_now=mock.Mock(side_effect=lambda the_plan, *args, **kwargs: order.append(
                [step.cmd for step in the_plan.steps]) or True))
        for name in ("_say_music", "_say_speech", "_complete_apply"):
            method = getattr(auto_edit_window.AutoEditController, name)
            setattr(controller, name, lambda *args, method=method: method(controller, *args))
        return controller

    def test_the_voice_is_enhanced_before_the_apply_and_said(self):
        order = []
        bar = mock.Mock()
        bar.currentMessage.return_value = "Auto Edit applied 3 changes."
        controller = self.controller(order, bar)
        plan = auto_plan.Plan("polish", "x", [cleanup("v1a"), cut()])
        auto_edit_window.AutoEditController._complete_apply(controller, SimpleNamespace(id="job", finish="preview"),
                                                            plan, None, None, {}, [])
        self.assertEqual(order, ["speech", "music",
                                 ["audio.processing", "audio.enhance_speech", "timeline.extract_many"]])
        bar.showMessage.assert_called_with("Auto Edit applied 3 changes. "
                                           + speech_enhance.SPEECH_DONE.format(count=1))

    def test_nothing_to_enhance_or_no_model_starts_no_job(self):
        bar = mock.Mock()
        bar.currentMessage.return_value = ""
        project = talk().project
        window = SimpleNamespace(editor=SimpleNamespace(project=project), statusBar=lambda: bar,
                                 data_dir=Path(tempfile.gettempdir()) / "cutroom-no-such-data")
        controller = SimpleNamespace(window=window, _start=mock.Mock())
        said = []
        plan = auto_plan.Plan("polish", "x", [cut()])
        auto_edit_window.AutoEditController._with_speech(controller, plan, {}, lambda *args: said.append(args))
        plan = auto_plan.Plan("polish", "x", [cleanup(project.clips[0].id)])
        auto_edit_window.AutoEditController._with_speech(controller, plan, {}, lambda *args: said.append(args))
        with mock.patch.object(speech_enhance, "ready", return_value=True):
            auto_edit_window.AutoEditController._with_speech(controller, plan, {}, lambda *args: said.append(args))
        self.assertEqual(said, [(0, ""), (0, speech_enhance.SPEECH_NOT_READY)])
        controller._start.assert_called_once()
        self.assertEqual(controller._start.call_args.args[3], "Auto Edit is cleaning the voice with Enhance Speech...")


if __name__ == "__main__":
    unittest.main()
