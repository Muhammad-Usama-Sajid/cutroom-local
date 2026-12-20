"""The sound profiles (Phase E rank 6, audio_cleanup.PROFILES): Recitation and Bayan in a mosque.

Synthetic sound only (no network, no model): a harmonic note (150 Hz and its overtones) held for 2 s, then a
decaying reverb tail (-35 dB a second) over faint noise; the same with 30 Hz rumble; a click for timing. Each
profile chain is run in FFmpeg exactly as media_engine runs a clip's chain (48 kHz stereo float in front of it).

Recitation keeps the reverb tail (the energy after the note's end stays within 0.8-1.25 of the input's, the late
tail at least 0.8, where the ordinary noise gate keeps under a third), reduces the rumble by 10 dB or more, keeps
true peaks under -1 dBTP even pushed 12 dB, and gives exactly as many samples with the click where it was (FFmpeg's
afftdn alone puts it 25 ms late). Bayan turns the 250 Hz boom down and the late echo down gently (not chopped).
A clip on protected recitation takes the profile through the editor (one undo step) and renders with its length,
while a cut into the protected part is still refused. The Sound panel's profile job measures and asks for ONE step.
"""

from array import array
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import audio_cleanup
from audio_cleanup import (
    AFFTDN_DELAY_SAMPLES, LIMITS, PROFILE_VALUES, PROFILES, TRUE_PEAK_DB, filters, measure_profile, profile_level,
    profile_name, profile_values, validate,
)
import command_catalog
import command_layer
import media_engine as engine
from project import Editor, Project
from sound_panel import (PROFILE_LINES, PROTECTED_LINE, RECITATION_LINE, SoundPanel, holds_protected, profile_change,
                         profile_plan)

RATE = 48000
NOTE = "0.25*(sin(2*PI*150*t)+0.5*sin(2*PI*300*t)+0.3*sin(2*PI*450*t)+0.15*sin(2*PI*2500*t))"
TAIL = f"(if(lt(t,2),1,exp(-(t-2)*4))*{NOTE}+0.002*(random(0)*2-1))"  # Held 2 s, then -35 dB a second.


def make(path, expression, seconds=4):
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"aevalsrc=exprs='{expression}':s={RATE}:d={seconds}", "-ac", "1", "-c:a", "pcm_s16le",
                    str(path)], check=True, capture_output=True, timeout=60, **engine._process_options())


def run(path, chain, *, after=()) -> array:
    """The sound after ``chain`` (as media_engine feeds it: 48 kHz stereo float), then ``after``, as mono floats."""
    graph = ",".join(["aresample=48000", "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo",
                      *chain, *after])
    data = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-i", str(path), "-af", graph, "-ac", "1",
                           "-f", "f32le", "-"], check=True, capture_output=True, timeout=120,
                          **engine._process_options()).stdout
    samples = array("f")
    samples.frombytes(data)
    return samples


def energy(samples, start_s, end_s) -> float:
    return sum(value * value for value in samples[int(start_s * RATE):int(end_s * RATE)])


def true_peak(path, chain) -> float:
    result = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af",
                             ",".join([*chain, "ebur128=peak=true:framelog=quiet"]), "-f", "null", "-"],
                            capture_output=True, text=True, timeout=120, **engine._process_options())
    return float(re.search(r"Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS", result.stderr[result.stderr.rfind("Summary:"):])[1])


def click_at(samples) -> int:
    return next(index for index, value in enumerate(samples) if abs(value) > 0.1)


class ProfileValuesTests(unittest.TestCase):
    """No FFmpeg needed: the values, the caps and the level."""

    def test_the_profile_settings_are_kept_but_not_listed_as_dialog_boxes(self):
        self.assertIn("profile", LIMITS)
        self.assertIn("level_db", LIMITS)
        self.assertNotIn("profile", list(LIMITS), "The Audio Cleanup... dialog makes a box for each listed key")
        self.assertEqual(LIMITS["level_db"], (0, -24, 24))
        validate({"profile": 1, "level_db": -3.5, "highpass_hz": 70})
        validate({"profile": 2.0})
        for wrong in ({"profile": 1.5}, {"profile": 3}, {"level_db": 30}, {"profiles": 1}):
            with self.assertRaises(ValueError, msg=wrong):
                validate(wrong)

    def test_recitation_leaves_out_the_gate_and_fast_dynamics_and_holds_everything_gentle(self):
        chain = filters({"profile": 1, "gate_db": -30, "compress": 1, "limit_db": -3, "denoise_db": 30,
                         "deess": 100, "highpass_hz": 300, "mid_db": 12})
        text = ",".join(chain)
        for harsh in ("agate", "acompressor", "alimiter=limit=0.70"):
            self.assertNotIn(harsh, text)
        self.assertIn("afftdn=nr=10:", text, "Noise reduction held at 10 dB")
        self.assertIn(audio_cleanup.deesser(30), chain, "De-ess held at 30 %")
        self.assertIn("highpass=f=100", chain)
        self.assertIn("equalizer=f=2500:t=q:w=1:g=6", chain)
        for changes_time in ("atempo", "rubberband", "asetrate", "aecho", "areverse"):
            self.assertNotIn(changes_time, text)
        self.assertEqual(chain[-3:], audio_cleanup.true_peak_limiter(), "The true-peak limiter comes last")
        self.assertNotIn("alimiter", ",".join(filters({"profile": 1}, limiter=False)))
        self.assertEqual(filters({"highpass_hz": 80}), ["highpass=f=80"], "Without a profile: the ordinary chain")

    def test_the_profiles_by_name(self):
        self.assertEqual(list(PROFILES), ["Talk", "Recitation", "Bayan in a mosque"])
        self.assertEqual(profile_values("Talk"), audio_cleanup.PRESETS["Voice clarity"])
        self.assertEqual(profile_values("Recitation", noise_floor_db=-52.34, level_db=3.21),
                         {**PROFILE_VALUES["Recitation"], "noise_floor_db": -52.3, "level_db": 3.2})
        self.assertNotIn("level_db", profile_values("Talk", level_db=4), "Talk has no level of its own")
        with self.assertRaises(ValueError):
            profile_values("Loud")
        self.assertEqual(profile_name({"profile": 1.0, "level_db": 2}), "Recitation")
        self.assertEqual(profile_name({**PROFILE_VALUES["Talk"], "noise_floor_db": -50}), "Talk")
        self.assertEqual(profile_name({"highpass_hz": 80}), "")
        self.assertEqual(profile_change({"gate_db": -40, "low_db": 2, "high_db": -3, "compress": 1}, "Recitation"),
                         {"low_db": 2, **PROFILE_VALUES["Recitation"]}, "The gate and a treble cut go; bass stays")
        self.assertEqual(profile_change({"profile": 1, "level_db": 3, "gate_db": -40}, "Talk"),
                         {"gate_db": -40, **PROFILE_VALUES["Talk"]}, "Talk takes the profile away, keeps the gate")

    def test_the_level_reaches_the_target_without_squashing_peaks(self):
        self.assertEqual(profile_level({"integrated_lufs": -20.0, "true_peak_db": -9.0}, -16.0)[0], 4.0)
        level, text = profile_level({"integrated_lufs": -24.0, "true_peak_db": -4.0}, -16.0)
        self.assertEqual(level, TRUE_PEAK_DB + audio_cleanup.LIMITER_MOST_DB + 4.0, "The limiter takes 3 dB at most")
        self.assertIn("under -16 LUFS", text)
        self.assertEqual(profile_level({"integrated_lufs": -10.0, "true_peak_db": -0.5}, -16.0)[0], -6.0)
        self.assertEqual(profile_level({"integrated_lufs": -999.0, "true_peak_db": -999.0})[0], 0.0)


class RecitationByItselfTests(unittest.TestCase):
    """The owner's decision 62 (question 109, 14 November 2026): the Recitation profile is applied BY ITSELF to
    protected recitation - when a protected range is set and when a clip holding recitation is cleaned. One undo
    step; the timing never changes. No FFmpeg needed."""

    def editor(self):
        from project import Source
        editor = Editor(Project.new("Bayan"))
        talk = Source("src-bayan", "C:/cutroom-fixture/bayan.mp4", "bayan.mp4", "Video", 60000, True, True, 1920,
                      1080, 30.0)
        source = editor.add_source(talk)
        editor.set_source_sound_type([source], "dialogue")
        verse = editor.add_clip(source, "v1", start_ms=0, in_ms=10000, duration_ms=4000)   # 10-14 s of the media
        talk_clip = editor.add_clip(source, "v1", start_ms=4000, in_ms=20000, duration_ms=10000)  # 20-30 s
        return editor, source, verse, talk_clip

    def timing(self, editor, clip_id):
        clip = editor.project.clip(clip_id)
        return clip.start_ms, clip.in_ms, clip.duration_ms, clip.speed

    def test_setting_a_protected_range_gives_its_clips_the_recitation_profile_in_one_step(self):
        editor, source, verse, talk_clip = self.editor()
        command_catalog.install_commands()
        command_layer.run(editor, "audio.processing", {"clip_id": verse, "values": dict(audio_cleanup.PRESETS[
            "Voice clarity"], gate_db=-40)}, source_name="ui")
        before, timing, steps = editor.project, self.timing(editor, verse), len(editor._undo)
        # The verse is all protected; the talk clip only 2 of its 10 s (it keeps its own chain).
        command_layer.run(editor, "media.protect_ranges", {"source_id": source, "ranges": [[9000, 14500],
                                                                                         [28000, 30000]]},
                          source_name="ui")
        self.assertEqual(len(editor._undo), steps + 1, "One undo step")
        self.assertEqual(editor.project.clip(verse).audio_processing, PROFILE_VALUES["Recitation"],
                         "The ordinary chain and the gate replaced by Recitation")
        self.assertEqual(self.timing(editor, verse), timing, "Never the timing")
        self.assertEqual(editor.project.clip(talk_clip).audio_processing, {}, "Mostly talk: its own chain")
        self.assertEqual(audio_cleanup.recitation_share(editor.project, editor.project.clip(talk_clip)), 0.2)
        editor.undo()
        self.assertEqual(editor.project.clip(verse).audio_processing, before.clip(verse).audio_processing)
        self.assertEqual(editor.project.source(source).protected_ranges, [])

    def test_an_own_profile_a_separated_sound_and_islamic_off_are_left_alone(self):
        editor, source, verse, talk_clip = self.editor()
        bayan = profile_values("Bayan in a mosque")
        editor.set_clip_audio_processing(verse, bayan)
        editor.set_source_protected_ranges(source, [[0, 60000]])
        self.assertEqual(editor.project.clip(verse).audio_processing, bayan, "The owner's own profile stays")
        self.assertEqual(editor.project.clip(talk_clip).audio_processing, PROFILE_VALUES["Recitation"])
        editor, source, verse, _talk_clip = self.editor()
        sound = editor.unlink_audio(verse)
        editor.set_source_protected_ranges(source, [[0, 60000]])
        self.assertEqual(editor.project.clip(verse).audio_processing, {}, "Its sound is a separate clip now ...")
        self.assertEqual(editor.project.clip(sound).audio_processing, PROFILE_VALUES["Recitation"], "... which takes it")
        editor, source, verse, talk_clip = self.editor()
        editor.set_islamic_video("off")
        editor.set_source_protected_ranges(source, [[0, 60000]])
        self.assertEqual(editor.project.clip(talk_clip).audio_processing, {}, "Not an Islamic video")

    def test_cleaning_a_clip_of_recitation_uses_the_recitation_profile(self):
        editor, source, verse, talk_clip = self.editor()
        editor.set_source_protected_ranges(source, [[10000, 14000]])
        command_catalog.install_commands()
        timing = self.timing(editor, verse)
        for preset in ("Voice clarity", "Reduce background noise"):
            command_layer.run(editor, "audio.processing", {"clip_id": verse, "values": audio_cleanup.PRESETS[preset]},
                              source_name="ui")
            values = editor.project.clip(verse).audio_processing
            self.assertEqual(values, PROFILE_VALUES["Recitation"], preset)
            self.assertEqual(profile_name(values), "Recitation")
        self.assertEqual(self.timing(editor, verse), timing)
        command_layer.run(editor, "audio.processing", {"clip_id": talk_clip, "values": audio_cleanup.PRESETS[
            "Voice clarity"]}, source_name="ui")
        self.assertEqual(editor.project.clip(talk_clip).audio_processing, audio_cleanup.PRESETS["Voice clarity"],
                         "A talk clip is cleaned as asked")
        editor.set_clip_audio_processing(verse, {})
        self.assertEqual(editor.project.clip(verse).audio_processing, {}, "Cleanup switched off stays off")
        measured = profile_values("Recitation", noise_floor_db=-52, level_db=2.5)
        editor.set_clip_audio_processing(verse, measured)
        self.assertEqual(editor.project.clip(verse).audio_processing, measured, "The panel's measured Recitation")


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class ProfileSoundTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-recitation-")
        cls.root = Path(cls.directory.name)
        make(cls.root / "note.wav", TAIL)
        make(cls.root / "rumble.wav", f"{TAIL}+0.15*sin(2*PI*30*t)")
        make(cls.root / "click.wav", "if(between(t,1,1.01),0.5*sin(2*PI*1000*t),0)+0.001*(random(0)*2-1)", 2)
        cls.dry = run(cls.root / "note.wav", [])

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def chain(self, name, **extra):
        return filters({**profile_values(name, noise_floor_db=-50), **extra})

    def test_recitation_keeps_the_reverb_tail_where_a_gate_chops_it(self):
        out = run(self.root / "note.wav", self.chain("Recitation"))
        tail = energy(out, 2.05, 3.5) / energy(self.dry, 2.05, 3.5)
        late = energy(out, 2.6, 3.5) / energy(self.dry, 2.6, 3.5)
        self.assertTrue(0.8 <= tail <= 1.25, f"The tail keeps its energy: {tail:.2f} of the input's")
        self.assertGreaterEqual(late, 0.8, f"The late tail (-20 to -35 dB) stays: {late:.2f}")
        # A gate left on the clip is not used under Recitation; the ordinary chain's gate chops the tail.
        kept = run(self.root / "note.wav", self.chain("Recitation", gate_db=-30))
        self.assertGreaterEqual(energy(kept, 2.6, 3.5) / energy(self.dry, 2.6, 3.5), 0.8)
        gated = run(self.root / "note.wav", filters({"gate_db": -30}))
        self.assertLess(energy(gated, 2.6, 3.5) / energy(self.dry, 2.6, 3.5), 0.33, "What the profile avoids")

    def test_the_rumble_goes_and_the_voice_stays(self):
        low = ("lowpass=f=45", "lowpass=f=45")
        before = run(self.root / "rumble.wav", [], after=low)
        for name in ("Recitation", "Bayan in a mosque"):
            after = run(self.root / "rumble.wav", self.chain(name), after=low)
            drop = 10 * math.log10(energy(after, 0.5, 3.5) / energy(before, 0.5, 3.5))
            self.assertLess(drop, -10, f"{name}: rumble {drop:.1f} dB")
        voice = run(self.root / "note.wav", self.chain("Recitation"))
        change = 10 * math.log10(energy(voice, 0.5, 2.0) / energy(self.dry, 0.5, 2.0))
        self.assertLess(abs(change), 1.0, f"The note itself: {change:+.2f} dB")

    def test_true_peaks_stay_under_minus_1_dbtp_even_pushed_12_db(self):
        for name in ("Recitation", "Bayan in a mosque"):
            pushed = self.chain(name, level_db=12)
            self.assertIn("volume=+12.00dB", pushed)
            peak = true_peak(self.root / "rumble.wav", pushed)
            self.assertLessEqual(peak, TRUE_PEAK_DB, f"{name}: {peak} dBTP")

    def test_the_length_and_timing_are_the_samples_own(self):
        for name in ("Recitation", "Bayan in a mosque"):
            out = run(self.root / "note.wav", self.chain(name, level_db=6))
            self.assertEqual(len(out), len(self.dry), name)
        click = run(self.root / "click.wav", [])
        for name in ("Recitation", "Bayan in a mosque"):
            out = run(self.root / "click.wav", self.chain(name))
            self.assertEqual(len(out), len(click), name)
            self.assertLessEqual(abs(click_at(out) - click_at(click)), 2, f"{name}: the click did not move")
        # Why the profile pads and trims: afftdn alone gives the sound late by this much (an FFmpeg change shows
        # here first).
        plain = run(self.root / "click.wav", ["afftdn=nr=6:nf=-50"])
        self.assertAlmostEqual(click_at(plain) - click_at(click), AFFTDN_DELAY_SAMPLES, delta=2)

    def test_bayan_turns_the_boom_down_and_the_echo_down_gently(self):
        boom = ("bandpass=f=250:w=60", "bandpass=f=250:w=60")
        hall = self.root / "hall.wav"
        make(hall, f"{TAIL}+0.1*if(lt(t,2),1,exp(-(t-2)*4))*sin(2*PI*250*t)")
        before = run(hall, [], after=boom)
        after = run(hall, self.chain("Bayan in a mosque"), after=boom)
        self.assertLess(10 * math.log10(energy(after, 0.5, 2.0) / energy(before, 0.5, 2.0)), -3)
        out = run(self.root / "note.wav", self.chain("Bayan in a mosque"))
        late = (energy(out, 2.6, 3.5) / energy(out, 0.5, 2.0)) / (energy(self.dry, 2.6, 3.5) /
                                                                    energy(self.dry, 0.5, 2.0))
        self.assertTrue(0.4 < late < 0.9, f"The late echo against the voice: {late:.2f} (lower, not chopped)")

    def test_measure_profile_reads_loudness_and_true_peak(self):
        measured = measure_profile(self.root / "note.wav", profile_values("Recitation", noise_floor_db=-50))
        loudness = engine.analyze_loudness(self.root / "note.wav")
        self.assertAlmostEqual(measured["integrated_lufs"], loudness["integrated_lufs"], delta=1.0)
        self.assertTrue(-15 < measured["true_peak_db"] < -3, measured)
        part = measure_profile(self.root / "note.wav", profile_values("Recitation"), 2600, 3500)
        self.assertLess(part["integrated_lufs"], measured["integrated_lufs"] - 15, "Only the clip's range")

    def protected_editor(self):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 10
        editor = Editor(project)
        source = editor.add_source(engine.probe_media(self.root / "note.wav"))
        editor.set_source_sound_type([source], "dialogue")
        editor.set_source_protected_ranges(source, [[500, 3500]])
        clip_id = editor.add_clip(source, "a1", start_ms=1000, in_ms=0, duration_ms=4000)
        return editor, source, clip_id

    def test_a_protected_recitation_takes_the_profile_and_keeps_its_timing(self):
        editor, _source, clip_id = self.protected_editor()
        clip = editor.project.clip(clip_id)
        self.assertTrue(holds_protected(editor.project, clip))
        timing = (clip.start_ms, clip.in_ms, clip.duration_ms, clip.speed)
        steps = len(editor._undo)
        command_layer.run(editor, "audio.processing",
                          {"clip_id": clip_id, "values": profile_values("Recitation", level_db=2.5)},
                          source_name="ui")
        self.assertEqual(len(editor._undo), steps + 1)
        clip = editor.project.clip(clip_id)
        self.assertEqual(clip.audio_processing, {**PROFILE_VALUES["Recitation"], "level_db": 2.5})
        self.assertEqual((clip.start_ms, clip.in_ms, clip.duration_ms, clip.speed), timing)
        with self.assertRaisesRegex(ValueError, "Protected parts are never cut"):
            editor.extract_ranges([[1500, 2000]])
        written = engine.render_project(editor.project, self.root / f"protected-{os.urandom(3).hex()}.wav",
                                        picture=False, audio_codec="wav")
        self.assertAlmostEqual(engine.media_duration_ms(written), 5000, delta=25)

    def test_the_panel_measures_then_asks_for_one_step(self):
        editor, _source, clip_id = self.protected_editor()
        editor.set_clip_audio(clip_id, gain_db=5.0)
        panel = SoundPanel()
        sent, groups = [], []
        panel.commandRequested.connect(lambda command_id, args: sent.append((command_id, args)))
        panel.commandsRequested.connect(lambda label, commands: groups.append((label, commands)))
        try:
            panel.show()
            panel.set_context(editor.project, [clip_id])
            self.assertEqual(list(panel.profile_buttons), list(PROFILES))
            self.assertTrue(panel.sections["presets"].form.isRowVisible(panel.protected_note))
            # Decision 62: a clip that is mostly recitation (3 of its 4 s) says the profile comes by itself.
            self.assertEqual(panel.protected_note.text(), RECITATION_LINE)
            self.assertNotEqual(PROTECTED_LINE, RECITATION_LINE)
            panel.profile_buttons["Recitation"].click()
            self.assertIsNotNone(panel.profile_job)
            self.assertFalse(panel.profile_buttons["Talk"].isEnabled())
            for _turn in range(1000):
                if panel.profile_job is None:
                    break
                QTest.qWait(20)
            self.assertIsNone(panel.profile_job)
            self.assertEqual(sent, [])
            self.assertEqual(len(groups), 1, groups)
            label, commands = groups[0]
            self.assertEqual([command for command, _args in commands], ["audio.processing", "audio.clip"])
            values = commands[0][1]["values"]
            self.assertEqual(values["profile"], 1.0)
            self.assertIn("level_db", values)
            self.assertTrue(-60 < values["noise_floor_db"] < -40, values)
            steps = len(editor._undo)
            with command_layer.group(editor, label):
                for command_id, args in commands:
                    command_layer.run(editor, command_id, args, source_name="ui")
            self.assertEqual(len(editor._undo), steps + 1, "One undo step")
            clip = editor.project.clip(clip_id)
            self.assertEqual((clip.audio_gain_db, clip.start_ms, clip.duration_ms), (0.0, 1000, 4000))
            panel.set_context(editor.project, [clip_id])
            self.assertTrue(panel.profile_buttons["Recitation"].isChecked())
            self.assertIn("Recitation is on", panel.profile_status.text())
            # The profile's level brings the clip near the target, peaks under -1 dBTP.
            written = engine.render_project(editor.project, self.root / f"panel-{os.urandom(3).hex()}.wav",
                                            picture=False, audio_codec="wav")
            loudness = engine.analyze_loudness(written)
            self.assertLessEqual(loudness["peak_dbfs"], TRUE_PEAK_DB + 0.05)
        finally:
            panel.close()
            panel.deleteLater()
            self.app.processEvents()

    def test_profile_plan_levels_each_clip(self):
        editor, _source, clip_id = self.protected_editor()
        commands, text = profile_plan(editor.project, [clip_id], "Bayan in a mosque", -16.0)
        self.assertEqual([command for command, _args in commands], ["audio.processing"])
        self.assertEqual(commands[0][1]["values"]["profile"], 2.0)
        self.assertTrue(text.startswith("Bayan in a mosque: Level "), text)
        self.assertTrue(text.endswith("One undo step."), text)
        self.assertIn("Recitation", PROFILE_LINES)


if __name__ == "__main__":
    unittest.main()
