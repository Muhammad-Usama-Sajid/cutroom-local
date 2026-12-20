"""Reduce Echo OFFERED on recitation, never applied by itself (the owner's answer R36, 14 November 2026).

Synthetic sound made here (no network, no model): a dry harmonic voice - notes of 150-210 Hz, 0.5 s each with 1 s
between them - through a train of echoes every 60 ms, each 0.7 times the one before (as tests/test_dereverb.py).

The offer (audio_cleanup.offers_echo; the Sound panel): one clip holding protected recitation whose echo is still
kept shows a plain line, Listen: Before and After and Reduce Echo on Recitation. Listen renders a short WAV - the
recording, a short silence, then the same seconds with less echo (the late echo lower by LATE_DROP_DB at least) - and
plays it; nothing on the timeline changes and no command is asked for. Only the owner's click on Reduce Echo on
Recitation asks for ONE audio.dereverb (recitation_choice); the timing never changes, the new sound file keeps the
protected range on its own clock, the panel then says how to take it off, and one undo takes it off.

Never by itself: the Recitation profile given by itself (decision 62) adds no de-reverb (the clip keeps its media,
its sound and its timing); an Auto Edit plan (Complete Edit and Clean with Rules apply through auto_plan.apply_plan)
holding audio.dereverb on a recitation is refused with a plain note and nothing changes; plans, quick commands,
agents and command-line plans are refused even with recitation_choice; no Auto Edit goal offers audio.dereverb to a
model, and a model's step that names it is left out with a note.
"""

import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import audio_cleanup
import auto_plan
import command_catalog
import command_layer
import dereverb
import media_engine as engine
from project import Editor, Project, Source, clone_data
from sound_panel import ECHO_OFFER_LINE, ECHO_REDUCED_LINE, SoundPanel

RATE = 48000
NOTES = ((0.3, 0.8, 150), (1.8, 2.3, 190), (3.3, 3.8, 170), (4.6, 5.1, 210))
LATE_DROP_DB = 6.0
PROTECTED = (1000, 4000)  # Media time: 3 s of the clip's 4.1 s (500-4600) are recitation.


def dry_voice(seconds=6.0):
    t = np.arange(int(seconds * RATE)) / RATE
    dry = np.zeros_like(t)
    for start, end, pitch in NOTES:
        inside = (t >= start) & (t < end)
        local = t[inside] - start
        envelope = np.ones(inside.sum())
        ramp = int(0.01 * RATE)
        envelope[:ramp], envelope[-ramp:] = np.linspace(0, 1, ramp), np.linspace(1, 0, ramp)
        phase = 2 * np.pi * np.cumsum(pitch * (1 + 0.3 * np.sin(2 * np.pi * 3 * local) + 0.4 * local)) / RATE
        voice = sum(amp * np.sin(k * phase) for k, amp in ((1, 1), (2, .5), (3, .35), (4, .25), (6, .15), (9, .1)))
        dry[inside] = 0.2 * voice * envelope
    return dry


def echoing(dry):
    length = int(0.96 * RATE)
    response = np.zeros(length)
    step = int(0.06 * RATE)
    for number in range(length // step):
        response[number * step] = 0.7 ** number
    wet = np.convolve(dry, response)[:len(dry)]
    wet += 1e-4 * np.random.default_rng(3).standard_normal(len(wet))
    return wet * (0.3 / np.max(np.abs(wet)))


def write_wav(path, samples):
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(RATE)
        output.writeframes(np.clip(np.round(samples * 32767), -32768, 32767).astype("<i2").tobytes())
    return Path(path)


def read_wav(path):
    with wave.open(str(path), "rb") as handle:
        frames = handle.readframes(handle.getnframes())
        rate = handle.getframerate()
    return np.frombuffer(frames, dtype="<i2").astype(np.float64) / 32768.0, rate


def late_energy(samples, offset_s):
    """The energy 50-500 ms after each note ends, for a piece that starts ``offset_s`` into the voice."""
    total = 0.0
    for _start, end, _pitch in NOTES:
        first, last = int((end + 0.05 - offset_s) * RATE), int((end + 0.5 - offset_s) * RATE)
        if first >= 0 and last <= len(samples):
            total += float(np.sum(samples[first:last] ** 2))
    return total


class _Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()
        cls.root = Path(tempfile.mkdtemp(prefix="cutroom-recitation-echo-"))
        cls.media = cls.root / "media"
        cls.media.mkdir()
        cls.wet = echoing(dry_voice())
        cls.path = write_wav(cls.media / "recitation.wav", cls.wet)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def editor(self, protected=PROTECTED):
        """An Islamic video (its protected range turns it on) with one clip, media 500-4600 ms, at 1 s."""
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 10
        editor = Editor(project)
        source = editor.add_source(engine.probe_media(self.path))
        editor.set_source_sound_type([source], "dialogue")
        clip_id = editor.add_clip(source, "a1", start_ms=1000, in_ms=500, duration_ms=4100)
        if protected:
            editor.set_source_protected_ranges(source, [list(protected)])
        return Editor(editor.project), source, clip_id

    def folder(self, name):
        folder = self.root / name
        folder.mkdir(exist_ok=True)
        return folder


class OfferTests(_Fixture):
    """audio_cleanup: which clips are offered Reduce Echo, and the preview."""

    def test_only_a_recitation_whose_echo_is_kept_is_offered(self):
        editor, _source, clip_id = self.editor()
        clip = editor.project.clip(clip_id)
        self.assertTrue(audio_cleanup.offers_echo(editor.project, clip))
        plain, _source, plain_id = self.editor(protected=())
        self.assertFalse(audio_cleanup.offers_echo(plain.project, plain.project.clip(plain_id)))
        reduced = Source("dry", str(self.media / "recitation de-reverb light 0a1b2c3d.wav"),
                         "recitation de-reverb light 0a1b2c3d.wav", "Audio", 4100, False, True,
                         protected_ranges=[[500, 3500]])
        editor.dereverb_clip_sound(clip_id, reduced, recitation_choice=True)  # A direct call: the owner's own.
        clip = editor.project.clip(clip_id)
        self.assertTrue(audio_cleanup.echo_reduced(editor.project, clip))
        self.assertFalse(audio_cleanup.offers_echo(editor.project, clip), "Not offered twice")

    def test_the_protected_range_moves_onto_the_new_files_clock(self):
        editor, _source, clip_id = self.editor()
        clip = editor.project.clip(clip_id)
        self.assertEqual(audio_cleanup.ranges_in_render(editor.project, clip), [[500, 3500]])
        editor.set_source_protected_ranges(clip.source_id, [[0, 800], [4000, 6000]])
        clip = editor.project.clip(clip_id)
        self.assertEqual(audio_cleanup.ranges_in_render(editor.project, clip), [[0, 300], [3500, 4100]])

    def test_the_preview_starts_at_the_playhead_or_the_recitation(self):
        editor, _source, clip_id = self.editor()
        clip = editor.project.clip(clip_id)
        start = audio_cleanup.echo_preview_start
        self.assertEqual(start(editor.project, clip, None, 2.0), 1000, "The recitation's start")
        self.assertEqual(start(editor.project, clip, 2000, 2.0), 1500, "The playhead, on the media's clock")
        self.assertEqual(start(editor.project, clip, 4900, 2.0), 2600, "Never past the clip's Out")
        self.assertEqual(start(editor.project, clip, 99000, 2.0), 1000, "A playhead off the clip")

    def test_the_preview_is_the_recording_then_less_echo_and_changes_nothing(self):
        editor, _source, clip_id = self.editor()
        before = clone_data(editor.project)
        path = audio_cleanup.echo_preview(editor.project, clip_id, self.folder("preview"), seconds=3.6)
        self.assertEqual(clone_data(editor.project), before, "Nothing in the project changes")
        samples, rate = read_wav(path)
        self.assertEqual(rate, RATE)
        part = int(3.6 * RATE)
        gap = int(audio_cleanup.ECHO_PREVIEW_GAP_S * RATE)
        self.assertEqual(len(samples), 2 * part + gap)
        recorded, quiet, reduced = samples[:part], samples[part:part + gap], samples[part + gap:]
        original = (np.round(self.wet * 32767) / 32768)[RATE:RATE + part]  # The recitation starts at 1 s.
        self.assertLess(float(np.max(np.abs(recorded - original))), 3 / 32768, "First: the recording as it is")
        self.assertEqual(float(np.max(np.abs(quiet))), 0.0)
        drop = 10 * np.log10(late_energy(reduced, 1.0) / late_energy(recorded, 1.0))
        self.assertLess(drop, -LATE_DROP_DB, f"Then less echo: the tail after each note {drop:.1f} dB")


class NeverByItselfTests(_Fixture):
    """Nothing but the owner's own click de-reverbs a recitation."""

    def wav_source(self, editor, clip_id):
        path = dereverb.dereverb_clip_media(editor.project, clip_id, self.folder("renders"), strength="light",
                                            recitation_choice=True)
        return engine.probe_media(path)

    def test_the_recitation_profile_by_itself_adds_no_echo_reduction(self):
        editor, source, clip_id = self.editor(protected=())
        editor.set_source_protected_ranges(source, [list(PROTECTED)])  # Decision 62: Recitation by itself.
        clip = editor.project.clip(clip_id)
        self.assertEqual(clip.audio_processing.get("profile"), audio_cleanup.PROFILES["Recitation"])
        self.assertEqual((clip.source_id, clip.in_ms, clip.duration_ms, clip.sound), (source, 500, 4100, True))
        self.assertEqual([item.id for item in editor.project.sources], [source], "No de-reverbed file")
        self.assertTrue(audio_cleanup.offers_echo(editor.project, clip), "Offered, not applied")

    def test_an_auto_edit_plan_cannot_reduce_a_recitations_echo(self):
        editor, source, clip_id = self.editor()
        new = self.wav_source(editor, clip_id)
        before, steps = clone_data(editor.project), len(editor._undo)
        plan = auto_plan.Plan("clean_talk", "", [auto_plan.Step(
            "audio.dereverb", {"clip_id": clip_id, "new_source": "@wav", "recitation_choice": True})])
        with self.assertRaisesRegex(ValueError, "only your own choice"):
            auto_plan.apply_plan(editor, plan, [0], placeholders={"wav": new})
        self.assertEqual(clone_data(editor.project), before, "Nothing was changed")
        self.assertEqual(len(editor._undo), steps)

    def test_only_the_owners_own_click_may_run_it_on_a_recitation(self):
        editor, source, clip_id = self.editor()
        new = self.wav_source(editor, clip_id)
        args = {"clip_id": clip_id, "new_source": new, "recitation_choice": True}
        for name in ("plan", "auto_edit", "quick", "mcp", "cli", "recipe", "shorts", "extension"):
            with self.assertRaisesRegex(ValueError, "only your own choice", msg=name):
                command_layer.run(editor, "audio.dereverb", args, source_name=name)
        self.assertEqual(editor.project.clip(clip_id).source_id, source)
        steps = len(editor._undo)
        command_layer.run(editor, "audio.dereverb", args, source_name="ui")
        self.assertEqual(len(editor._undo), steps + 1, "One undo")
        clip = editor.project.clip(clip_id)
        self.assertEqual((clip.start_ms, clip.duration_ms, clip.speed), (1000, 4100, 1.0), "The timing never changes")
        editor.undo()
        self.assertEqual(editor.project.clip(clip_id).source_id, source, "Undo takes it off")

    def test_no_model_is_offered_it_and_a_models_step_is_left_out(self):
        for goal in auto_plan.GOALS:
            self.assertNotIn("audio.dereverb", {spec.id for spec in auto_plan.commands_for(goal)}, goal)
        allowed = {spec.id for spec in auto_plan.commands_for("clean_talk")}
        _summary, steps = auto_plan.steps_from_answer({"steps": [
            {"cmd": "audio.dereverb", "args_json": '{"clip_id": "c1", "recitation_choice": true}', "reason": "echo",
             "confidence": 0.9}]}, allowed)
        self.assertIn("not one of the commands", steps[0].error)
        plan = auto_plan.Plan("clean_talk", "", steps)
        self.assertEqual(plan.valid_steps(), [], "The step is left out")


class PanelOfferTests(_Fixture):
    """The Sound panel's offer: listen first, then the owner's click."""

    def panel(self, editor, clip_id):
        panel = SoundPanel()
        sent = []
        panel.commandRequested.connect(lambda command_id, args: sent.append((command_id, args)))
        panel.show()
        panel.set_context(editor.project, [clip_id])
        self.addCleanup(self._close, panel)
        return panel, sent

    def _close(self, panel):
        panel.close()
        panel.deleteLater()
        self.app.processEvents()

    def wait(self, panel, name):
        for _turn in range(1500):
            if getattr(panel, name) is None:
                return
            QTest.qWait(20)
        self.fail(f"{name} did not finish")

    def test_the_offer_shows_only_on_a_recitation(self):
        editor, _source, clip_id = self.editor()
        panel, sent = self.panel(editor, clip_id)
        for widget in (panel.echo_offer_note, panel.echo_listen_button, panel.echo_apply_button):
            self.assertTrue(widget.isVisibleTo(panel))
        self.assertEqual(panel.echo_offer_note.text(), ECHO_OFFER_LINE)
        self.assertTrue(panel.echo_apply_button.isEnabled())
        self.assertEqual(sent, [], "Shown, never applied by itself")
        plain, _source, plain_id = self.editor(protected=())
        panel.set_context(plain.project, [plain_id])
        for widget in (panel.echo_offer_note, panel.echo_listen_button, panel.echo_apply_button):
            self.assertFalse(widget.isVisibleTo(panel))

    def test_listen_plays_a_preview_and_changes_nothing(self):
        editor, _source, clip_id = self.editor()
        before = clone_data(editor.project)
        panel, sent = self.panel(editor, clip_id)
        with mock.patch.object(SoundPanel, "_play_echo_preview") as play:
            self.assertTrue(panel.listen_echo_preview(folder=self.folder("listen")))
            self.assertFalse(panel.echo_apply_button.isEnabled(), "One job at a time")
            self.wait(panel, "echo_preview_job")
        play.assert_called_once()
        self.assertTrue(Path(play.call_args.args[0]).is_file())
        self.assertIn("Playing", panel.echo_status.text())
        self.assertEqual(sent, [])
        self.assertEqual(clone_data(editor.project), before)

    def test_the_owners_click_applies_it_once_and_undo_takes_it_off(self):
        editor, source, clip_id = self.editor()
        panel, sent = self.panel(editor, clip_id)
        self.assertTrue(panel.apply_echo_offer(folder=self.folder("apply")))
        self.wait(panel, "dereverb_job")
        self.assertEqual(len(sent), 1, panel.dereverb_note.text())
        command_id, args = sent[0]
        self.assertEqual(command_id, "audio.dereverb")
        self.assertTrue(args["recitation_choice"])
        self.assertIn("de-reverb light", args["new_source"].path, "The offer's gentle strength")
        self.assertEqual(args["new_source"].protected_ranges, [[500, 3500]], "The recitation stays protected")
        self.assertEqual(args["new_source"].sound_type, "dialogue", "The kind of sound stays")
        steps = len(editor._undo)
        command_layer.run(editor, command_id, args, source_name="ui")
        self.assertEqual(len(editor._undo), steps + 1)
        clip = editor.project.clip(clip_id)
        self.assertEqual((clip.start_ms, clip.duration_ms), (1000, 4100))
        panel.set_context(editor.project, [clip_id])
        self.assertFalse(panel.echo_apply_button.isVisibleTo(panel))
        self.assertEqual(panel.echo_status.text(), ECHO_REDUCED_LINE)
        editor.undo()
        panel.set_context(editor.project, [clip_id])
        self.assertEqual(editor.project.clip(clip_id).source_id, source)
        self.assertTrue(panel.echo_apply_button.isVisibleTo(panel), "Offered again")


if __name__ == "__main__":
    unittest.main()
