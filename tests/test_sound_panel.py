"""The Sound panel, part 1 (sound_panel.py; UI_GAP_LIST.md row 19, docs/STEP16_BATCH2.md section 6).

The kind buttons tag the selected clips' media (source.sound_type) and the sections follow the kind: none for a clip
without a kind (the four buttons and a line explaining them), Loudness, Repair, Clarity and Presets for dialogue,
Level and ducking for music, Level for effects and ambience. Auto-match asks the window to measure, with the target.
Each repair tick and value is ONE audio.processing with the right cleanup values, each preset is one step, and
the music's "Duck under dialogue" is one track.state on its track. Every command the panel asks for is run here
through the command layer on the basic fixture, as the window runs it, to show it is one undo step. The panel fits
a 320 px column, the timeline marks a clip whose media has a kind with its letter, and measure_loudness (the
window's background measurement for Auto-match) renders each clip alone and measures it.
"""

import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QWidget

import command_catalog
import command_layer
from command_fixtures import basic
import media_engine as engine
from project import Editor, Project
from properties_panel import LOCKED
import audio_cleanup
from audio_cleanup import MODEL_ENV, NO_MODEL, PROFILE_VALUES
from sound_panel import (
    EMPTY_TEXT, EVEN_CHANGED, EVEN_NEEDS_TWO, KIND_HINT, MIXED_KINDS, NO_DIALOGUE, NO_SOUND, ONE_SOUND, PRESETS,
    PROFILE_LINES, SAME_TRACK, SoundPanel, even_out, even_out_plan, measure_loudness, opens_for,
)
from timeline_widget import TimelineWidget


def write_model(path):
    """A tiny RNNoise model FFmpeg's arnndn accepts (every weight 0); see tests/test_audio_cleanup_voice.py."""
    lines = ["rnnoise-nu model file version 1"]
    for inputs, neurons, kind in ((42, 4, "dense"), (4, 2, "gru"), (48, 2, "gru"), (46, 2, "gru"), (2, 22, "dense"),
                                  (2, 1, "dense")):
        lines.append(f"{inputs} {neurons} {0 if neurons == 4 else 1}")
        if kind == "dense":
            lines.extend([" ".join(["0"] * (inputs * neurons)), " ".join(["0"] * neurons)])
        else:
            lines.extend([" ".join(["0"] * (inputs * neurons * 3)), " ".join(["0"] * (neurons * neurons * 3)),
                          " ".join(["0"] * (neurons * 3))])
    Path(path).write_text("\n".join(lines) + "\n", encoding="ascii")
    return Path(path)


class SoundPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()

    def setUp(self):
        self.editor, self.refs = basic()
        self.panel = SoundPanel()
        self.panel.resize(320, 1000)
        self.sent, self.groups, self.measures, self.previews = [], [], [], []
        self.panel.commandRequested.connect(lambda command_id, args: self.sent.append((command_id, args)))
        self.panel.commandsRequested.connect(lambda label, commands: self.groups.append((label, commands)))
        self.panel.measureRequested.connect(lambda ids, target: self.measures.append((ids, target)))
        self.panel.previewRequested.connect(self.previews.append)
        self.panel.show()

    def tearDown(self):
        self.panel.close()
        self.panel.deleteLater()
        self.app.processEvents()

    # ----- helpers
    def select(self, *names):
        """Show these clips, as the window does after every selection and every change."""
        self.panel.set_context(self.editor.project, [self.refs[name] for name in names], 0, self.editor.project.fps)
        for _round in range(3):  # Sections inside sections: their sizes settle over a few turns of the event loop.
            self.app.processEvents()

    def tag(self, kind, *sources):
        self.editor.set_source_sound_type([self.refs[name] for name in sources], kind)

    def clip(self, name):
        return self.editor.project.clip(self.refs[name])

    def run_one(self):
        """Run the one command the panel asked for, as the window does: it must be ONE new undo step."""
        self.assertEqual(len(self.sent), 1, self.sent)
        self.assertEqual(self.groups, [])
        steps = len(self.editor._undo)
        command_id, args = self.sent.pop()
        command_layer.run(self.editor, command_id, args, source_name="ui")
        self.assertEqual(len(self.editor._undo), steps + 1, "One undo step")
        self.assertEqual(self.editor.history_commands()[-1], [command_id])
        return command_id, args

    def run_group(self):
        """Several clips: the window runs the commands together as ONE undo step."""
        self.assertEqual(len(self.groups), 1, self.groups)
        self.assertEqual(self.sent, [])
        steps = len(self.editor._undo)
        label, commands = self.groups.pop()
        with command_layer.group(self.editor, label):
            for command_id, args in commands:
                command_layer.run(self.editor, command_id, args, source_name="ui")
        self.assertEqual(len(self.editor._undo), steps + 1, "One undo step for every selected clip")
        return commands

    def shown(self, key):
        return self.panel.sections[key].isVisibleTo(self.panel)

    def row_shown(self, key, widget):
        return self.panel.sections[key].form.isRowVisible(widget)

    def type_number(self, widget, text):
        """Click the number (it opens its typing box), type and press Enter, as the owner does."""
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=QPoint(8, widget.height() // 2))
        widget.editor.selectAll()
        QTest.keyClicks(widget.editor, text)
        QTest.keyClick(widget.editor, Qt.Key.Key_Return)

    def cleanup(self, name):
        return dict(self.clip(name).audio_processing)

    # ----- what it shows
    def test_nothing_selected_or_no_sound_says_so(self):
        self.select()
        self.assertTrue(self.panel.empty_label.isVisibleTo(self.panel))
        self.assertEqual(self.panel.empty_label.text(), EMPTY_TEXT)
        self.assertFalse(self.panel.kind_row.isVisibleTo(self.panel))
        self.assertFalse(any(self.shown(key) for key in self.panel.sections))
        self.select("title")
        self.assertEqual(self.panel.empty_label.text(), NO_SOUND)
        self.assertFalse(self.panel.kind_row.isVisibleTo(self.panel))
        self.select("title", "v1a")  # Only the clip with sound is changed, and the panel says so.
        self.assertFalse(self.panel.empty_label.isVisibleTo(self.panel))
        self.assertTrue(self.panel.kind_row.isVisibleTo(self.panel))
        self.assertEqual(self.panel.note_label.text(), ONE_SOUND)

    def test_a_clip_without_a_kind_shows_the_four_buttons_and_a_line(self):
        self.select("v1a")
        self.assertEqual(self.panel.title_label.text(), "talk.mp4")
        self.assertEqual([button.text() for button in self.panel.kind_buttons.values()],
                         ["Dialogue", "Music", "Effects", "Ambience"])
        self.assertTrue(all(button.isVisibleTo(self.panel) for button in self.panel.kind_buttons.values()))
        self.assertFalse(any(button.isChecked() for button in self.panel.kind_buttons.values()))
        self.assertTrue(self.panel.kind_hint.isVisibleTo(self.panel))
        self.assertEqual(self.panel.kind_hint.text(), KIND_HINT)
        self.assertFalse(any(self.shown(key) for key in self.panel.sections))
        self.assertIn("Premiere", self.panel.kind_buttons["dialogue"].toolTip())

    def test_the_kind_buttons_tag_the_media_of_the_selected_clips(self):
        self.select("v1a")
        self.panel.kind_buttons["dialogue"].click()
        self.assertEqual(self.sent, [("source.sound_type", {"source_ids": [self.refs["talk"]], "kind": "dialogue"})])
        self.run_one()
        self.assertEqual(self.editor.project.source(self.refs["talk"]).sound_type, "dialogue")
        self.select("v1b")  # The other clip of the same media has the kind too: it is kept with the media.
        self.assertTrue(self.panel.kind_buttons["dialogue"].isChecked())
        self.assertFalse(self.panel.kind_hint.isVisibleTo(self.panel))
        self.panel.kind_buttons["dialogue"].click()  # The lit kind again: cleared.
        self.assertEqual(self.run_one()[1]["kind"], "")
        self.assertEqual(self.editor.project.source(self.refs["talk"]).sound_type, "")
        self.select("v1a", "v1b", "a1clip")  # One command for every media of the selection, each named once.
        self.panel.kind_buttons["music"].click()
        self.assertEqual(self.sent, [("source.sound_type", {"source_ids": [self.refs["talk"], self.refs["music"]],
                                                            "kind": "music"})])
        self.run_one()
        self.assertEqual({source.sound_type for source in self.editor.project.sources if source.has_audio},
                         {"music"})
        self.editor.undo()
        self.assertEqual({source.sound_type for source in self.editor.project.sources}, {""}, "Undo puts it back")

    def test_the_sections_follow_the_kind(self):
        self.tag("dialogue", "talk")
        self.tag("music", "music")
        self.select("v1a")
        self.assertEqual([key for key in self.panel.sections if self.shown(key)],
                         ["level", "repair", "clarity", "presets"])
        self.assertEqual(self.panel.sections["level"].header.text(), "Loudness")
        self.assertTrue(self.row_shown("level", self.panel.match_button))
        self.assertFalse(self.row_shown("level", self.panel.duck_tick))
        self.select("a1clip")
        self.assertEqual([key for key in self.panel.sections if self.shown(key)], ["level"])
        self.assertEqual(self.panel.sections["level"].header.text(), "Level")
        self.assertTrue(self.row_shown("level", self.panel.duck_tick))
        self.assertFalse(self.row_shown("level", self.panel.match_button))
        for kind in ("effects", "ambience"):
            self.tag(kind, "music")
            self.select("a1clip")
            self.assertEqual([key for key in self.panel.sections if self.shown(key)], ["level"], kind)
            self.assertFalse(self.row_shown("level", self.panel.duck_tick), kind)
            self.assertFalse(self.row_shown("level", self.panel.match_button), kind)
            self.assertTrue(self.panel.kind_buttons[kind].isChecked())
        self.select("v1a", "a1clip")  # Two kinds: no tools until they share one, and a line says so.
        self.assertFalse(any(self.shown(key) for key in self.panel.sections))
        self.assertFalse(any(button.isChecked() for button in self.panel.kind_buttons.values()))
        self.assertEqual(self.panel.kind_hint.text(), MIXED_KINDS)
        self.assertTrue(self.panel.kind_hint.isVisibleTo(self.panel))

    # ----- Dialogue
    def test_auto_match_asks_the_window_to_measure_for_the_target(self):
        self.tag("dialogue", "talk")
        self.select("v1a", "v1b")
        self.assertEqual(self.panel.target(), -16.0, "A landscape sequence is a talk: -16 LUFS")
        self.panel.match_button.click()
        self.assertEqual(self.measures, [([self.refs["v1a"], self.refs["v1b"]], -16.0)])
        self.assertEqual((self.sent, self.groups), ([], []), "Measuring changes nothing")
        self.panel.set_target(-14.0)
        self.panel.match_button.click()
        self.assertEqual(self.measures[-1], ([self.refs["v1a"], self.refs["v1b"]], -14.0))
        self.panel.set_measuring(True, "Measuring the loudness of 2 clips...")
        self.assertFalse(self.panel.match_button.isEnabled())
        self.assertEqual(self.panel.match_status.text(), "Measuring the loudness of 2 clips...")
        self.panel.set_measuring(False, "Matched to -14 LUFS.")
        self.assertTrue(self.panel.match_button.isEnabled())
        # What the window then runs with the measured values: one undo step, each clip's gain set.
        steps = len(self.editor._undo)
        command_layer.run(self.editor, "audio.match_loudness", {
            "clip_ids": self.measures[-1][0], "target_lufs": self.measures[-1][1],
            "measured": {self.refs["v1a"]: -20.0, self.refs["v1b"]: -11.5}}, source_name="ui")
        self.assertEqual(len(self.editor._undo), steps + 1)
        self.assertEqual((self.clip("v1a").audio_gain_db, self.clip("v1b").audio_gain_db), (6.0, -2.5))

    def test_a_vertical_sequence_aims_for_shorts_loudness(self):
        self.editor.set_sequence_settings(width=1080, height=1920, fps=30)
        self.tag("dialogue", "talk")
        self.select("v1a")
        self.assertEqual(self.panel.target(), -14.0)
        self.panel.set_target(-16.0)  # The owner's choice stays.
        self.select("v1b")
        self.assertEqual(self.panel.target(), -16.0)

    def test_each_repair_tick_and_value_is_one_cleanup_command(self):
        self.tag("dialogue", "talk")
        self.editor.set_clip_audio_processing(self.refs["v1a"], {"noise_floor_db": -60})  # Measured: it stays.
        self.select("v1a")
        ticks, numbers = self.panel.repair_ticks, self.panel.repair_numbers
        steps = [
            (lambda: ticks["noise"].click(), {"noise_floor_db": -60.0, "denoise_db": 12.0}),
            (lambda: self.type_number(numbers["noise"], "20"), {"noise_floor_db": -60.0, "denoise_db": 20.0}),
            (lambda: ticks["rumble"].click(), {"noise_floor_db": -60.0, "denoise_db": 20.0, "highpass_hz": 80.0}),
            (lambda: ticks["deess"].click(), {"noise_floor_db": -60.0, "denoise_db": 20.0, "highpass_hz": 80.0,
                                              "deess": 50.0}),
            (lambda: self.panel.dynamics_tick.click(), {"noise_floor_db": -60.0, "denoise_db": 20.0,
                                                        "highpass_hz": 80.0, "deess": 50.0, "compress": 1.0,
                                                        "limit_db": -1.0}),
            (lambda: ticks["eq"].click(), {"noise_floor_db": -60.0, "denoise_db": 20.0, "highpass_hz": 80.0,
                                           "deess": 50.0, "compress": 1.0, "limit_db": -1.0, "mid_db": 3.0}),
            (lambda: ticks["noise"].click(), {"noise_floor_db": -60.0, "highpass_hz": 80.0, "deess": 50.0,
                                              "compress": 1.0, "limit_db": -1.0, "mid_db": 3.0}),
            (lambda: self.type_number(numbers["deess"], "70"), {"noise_floor_db": -60.0, "highpass_hz": 80.0,
                                                                 "deess": 70.0, "compress": 1.0, "limit_db": -1.0,
                                                                 "mid_db": 3.0}),
            (lambda: self.panel.dynamics_tick.click(), {"noise_floor_db": -60.0, "highpass_hz": 80.0, "deess": 70.0,
                                                        "mid_db": 3.0}),
            (lambda: ticks["voice"].click(), {"noise_floor_db": -60.0, "highpass_hz": 80.0, "deess": 70.0,
                                              "mid_db": 3.0, "voice_denoise": 100.0}),
        ]
        for number, (act, expected) in enumerate(steps):
            act()
            command_id, args = self.run_one()
            self.assertEqual((command_id, args), ("audio.processing", {"clip_id": self.refs["v1a"],
                                                                       "values": expected}), number)
            self.assertEqual(self.cleanup("v1a"), expected, number)
            self.select("v1a")
        self.assertTrue(ticks["deess"].isChecked())
        self.assertEqual(numbers["deess"].value(), 70.0)
        self.assertTrue(ticks["voice"].isChecked())
        self.assertFalse(ticks["noise"].isChecked())
        self.assertFalse(self.panel.dynamics_tick.isChecked())
        self.editor.undo()
        self.assertNotIn("voice_denoise", self.cleanup("v1a"), "Undo takes back exactly one change")
        self.editor.undo()
        self.assertEqual(self.cleanup("v1a")["compress"], 1, "Undo takes back exactly one change")

    def test_a_repair_on_some_of_the_clips_shows_as_partly_ticked_and_ticks_them_all(self):
        self.tag("dialogue", "talk")
        self.editor.set_clip_audio_processing(self.refs["v1a"], {"highpass_hz": 100})
        self.select("v1a", "v1b")
        self.assertEqual(self.panel.repair_ticks["rumble"].checkState(), Qt.CheckState.PartiallyChecked)
        self.panel.repair_ticks["rumble"].click()  # Some have it: it goes on for all, at the value they have.
        self.assertEqual(self.run_one(), ("audio.processing", {"clip_id": self.refs["v1b"],
                                                               "values": {"highpass_hz": 100.0}}))
        self.assertEqual((self.cleanup("v1a"), self.cleanup("v1b")), ({"highpass_hz": 100}, {"highpass_hz": 100.0}))
        self.select("v1a", "v1b")
        self.assertEqual(self.panel.repair_ticks["rumble"].checkState(), Qt.CheckState.Checked)
        self.panel.repair_ticks["rumble"].click()  # All have it: it goes off for all, in one step.
        self.assertEqual([args["values"] for _command, args in self.run_group()], [{}, {}])
        self.assertEqual((self.cleanup("v1a"), self.cleanup("v1b")), ({}, {}))

    def test_presets_are_one_step_each(self):
        self.tag("dialogue", "talk")
        self.editor.set_clip_audio_processing(self.refs["v1a"], {"gate_db": -50, "denoise_db": 30})
        self.select("v1a")
        self.assertIn("noise gate", self.panel.other_label.text(), "Values the panel does not show are named")
        self.panel.preset_buttons["Phone recording"].click()
        self.run_one()
        self.assertEqual(self.cleanup("v1a"), {"gate_db": -50.0, **PRESETS["Phone recording"]},
                         "The preset sets Repair and Clarity and keeps the gate")
        self.select("v1a")
        self.panel.preset_buttons["Clean voice"].click()
        self.run_one()
        self.assertEqual(self.cleanup("v1a"), {"gate_db": -50.0, **PRESETS["Clean voice"]},
                         "The phone preset's De-ess goes")
        self.select("v1a", "v1b")
        self.panel.preset_buttons["Noisy room"].click()
        commands = self.run_group()
        self.assertEqual([args["clip_id"] for _command, args in commands], [self.refs["v1a"], self.refs["v1b"]])
        self.assertEqual(self.cleanup("v1b"), PRESETS["Noisy room"])
        self.select("v1b")
        self.assertTrue(self.panel.repair_ticks["noise"].isChecked())
        self.assertEqual(self.panel.repair_numbers["noise"].value(), 24.0)
        self.assertTrue(self.panel.dynamics_tick.isChecked())

    def test_sound_profiles_have_one_line_each_and_talk_is_one_step(self):
        self.tag("dialogue", "talk")
        self.select("v1a")
        self.assertEqual(list(self.panel.profile_buttons), ["Talk", "Recitation", "Bayan in a mosque"])
        texts = [label.text() for label in self.panel.findChildren(QLabel) if label.isVisibleTo(self.panel)]
        for name, line in PROFILE_LINES.items():
            self.assertIn(line, texts, name)
        self.assertFalse(self.row_shown("presets", self.panel.protected_note))
        self.editor.set_clip_audio_processing(self.refs["v1a"], {"profile": 1, "level_db": 2, "gate_db": -40})
        self.select("v1a")
        self.assertTrue(self.panel.profile_buttons["Recitation"].isChecked())
        self.assertIn("Recitation is on", self.panel.profile_status.text())
        self.panel.profile_buttons["Talk"].click()
        self.run_one()
        self.assertEqual(self.cleanup("v1a"), {"gate_db": -40.0, **PROFILE_VALUES["Talk"]},
                         "Talk takes the profile and its level away and keeps the gate, as a preset")
        self.select("v1a")
        self.assertTrue(self.panel.profile_buttons["Talk"].isChecked())
        self.assertFalse(self.panel.profile_buttons["Recitation"].isChecked())
        self.editor.set_clip_audio_processing(self.refs["v1a"], {"profile": 2, "level_db": 2})
        self.select("v1a")
        self.panel.preset_buttons["Clean voice"].click()
        self.run_one()
        self.assertEqual(self.cleanup("v1a"), PRESETS["Clean voice"], "A preset takes a profile away too")

    def test_protected_recitation_is_named_and_a_locked_track_refuses_a_profile(self):
        self.tag("dialogue", "talk")
        self.editor.set_source_protected_ranges(self.refs["talk"], [[2000, 5000]])
        self.select("v1a")
        self.assertTrue(self.row_shown("presets", self.panel.protected_note), "v1a plays 0-10 s of the media")
        self.select("v1b")
        self.assertFalse(self.row_shown("presets", self.panel.protected_note), "v1b plays 20-30 s")
        self.editor.set_track_state("v1", locked=True)
        self.select("v1a")
        self.panel.profile_buttons["Recitation"].click()
        self.assertEqual(self.panel.message(), LOCKED)
        self.assertIsNone(self.panel.profile_job)
        self.assertEqual((self.sent, self.groups), ([], []))

    # ----- Music, Effects, Ambience
    def test_music_ducks_under_the_dialogue_track(self):
        self.tag("dialogue", "talk")
        self.tag("music", "music")
        self.select("a1clip")
        self.assertFalse(self.panel.duck_tick.isChecked())
        self.panel.duck_tick.click()
        self.assertEqual(self.run_one(), ("track.state", {"track_id": "a1", "duck_under": "v1", "duck_ratio": 6.0}))
        track = self.editor.project.track("a1")
        self.assertEqual((track.duck_under, track.duck_ratio), ("v1", 6.0))
        self.select("a1clip")
        self.assertTrue(self.panel.duck_tick.isChecked())
        self.assertIn(self.editor.project.track("v1").name, self.panel.duck_note.text())
        self.panel.duck_amount.setCurrentIndex(2)
        self.panel.duck_amount.activated.emit(2)  # As when the owner picks "Strong" in the list.
        self.assertEqual(self.run_one()[1], {"track_id": "a1", "duck_under": "v1", "duck_ratio": 12.0})
        self.select("a1clip")
        self.panel.duck_tick.click()
        self.assertEqual(self.run_one()[1], {"track_id": "a1", "duck_under": "", "duck_ratio": 0.0})
        self.assertEqual(self.editor.project.track("a1").duck_ratio, 0.0)

    def test_ducking_needs_dialogue_on_another_track(self):
        self.tag("music", "music")
        self.select("a1clip")
        self.panel.duck_tick.click()
        self.assertEqual(self.sent, [])
        self.assertEqual(self.panel.message(), NO_DIALOGUE)
        self.assertFalse(self.panel.duck_tick.isChecked(), "The tick shows the project again")
        self.select("v1a")
        self.assertEqual(self.panel.message(), "", "A new selection clears the sentence")

    def test_music_on_the_dialogue_track_cannot_duck(self):
        self.tag("music", "music")
        self.tag("dialogue", "talk")
        self.editor.add_clip(self.refs["talk"], "a1", start_ms=30000, in_ms=0, duration_ms=1000)
        for name in ("v1a", "v1b"):  # The only dialogue left is on the music's own track.
            self.editor.remove_clip(self.refs[name])
        self.select("a1clip")
        self.panel.duck_tick.click()
        self.assertEqual(self.sent, [])
        self.assertEqual(self.panel.message(), SAME_TRACK)

    def test_music_ducks_under_the_track_with_the_most_dialogue(self):
        self.tag("music", "music")
        self.tag("dialogue", "talk")
        separated = self.editor.unlink_audio(self.refs["v1a"])  # 10 s of dialogue on A2, 10 s left on V1...
        self.editor.add_clip(self.refs["talk"], "a2", start_ms=40000, in_ms=0, duration_ms=1000)  # ...11 s on A2.
        self.assertEqual(self.editor.project.clip(separated).track_id, "a2")
        self.select("a1clip")
        self.panel.duck_tick.click()
        self.assertEqual(self.run_one()[1], {"track_id": "a1", "duck_under": "a2", "duck_ratio": 6.0})

    def test_the_level_is_one_audio_clip_command_and_a_drag_only_previews(self):
        self.tag("music", "music")
        self.select("a1clip")
        self.type_number(self.panel.level, "-6")
        self.assertEqual(self.run_one(), ("audio.clip", {"clip_id": self.refs["a1clip"], "gain_db": -6.0}))
        self.assertEqual(self.clip("a1clip").audio_gain_db, -6.0)
        self.select("a1clip")
        widget = self.panel.level
        y = widget.height() / 2

        def send(kind, x, buttons):
            event = QMouseEvent(kind, QPointF(x, y), widget.mapToGlobal(QPointF(x, y)), Qt.MouseButton.LeftButton,
                                buttons, Qt.KeyboardModifier.NoModifier)
            QApplication.sendEvent(widget, event)
        send(QEvent.Type.MouseButtonPress, 20, Qt.MouseButton.LeftButton)
        for x in (30, 40, 50):
            send(QEvent.Type.MouseMove, x, Qt.MouseButton.LeftButton)
        self.assertEqual(self.sent, [], "Nothing changes while dragging")
        self.assertTrue(self.previews)
        self.assertEqual(self.previews[-1][0][0], "audio.clip")
        send(QEvent.Type.MouseButtonRelease, 50, Qt.MouseButton.NoButton)
        command_id, args = self.run_one()
        self.assertAlmostEqual(args["gain_db"], -3.0, places=6)
        self.assertEqual(self.clip("a1clip").audio_gain_db, args["gain_db"])

    def test_a_locked_track_is_refused_with_the_reason(self):
        self.tag("dialogue", "talk")
        self.editor.set_track_state("v1", locked=True)
        self.select("v1a")
        self.panel.repair_ticks["noise"].click()
        self.panel.preset_buttons["Clean voice"].click()
        self.panel.match_button.click()
        self.assertEqual((self.sent, self.groups, self.measures), ([], [], []))
        self.assertEqual(self.panel.message(), LOCKED)
        self.assertFalse(self.panel.repair_ticks["noise"].isChecked())

    # ----- the window's helpers, the timeline badge, the column
    def test_a_sound_only_clip_opens_the_panel(self):
        project = self.editor.project
        self.assertTrue(opens_for(project, [self.refs["a1clip"]]))
        self.assertTrue(opens_for(project, self.refs["a1clip"]))
        self.assertFalse(opens_for(project, [self.refs["v1a"]]), "A picture clip opens Properties")
        self.assertFalse(opens_for(project, [self.refs["a1clip"], self.refs["title"]]))
        self.assertFalse(opens_for(project, []))
        separated = self.editor.unlink_audio(self.refs["v1a"])
        self.assertTrue(opens_for(self.editor.project, [separated]), "A separated sound clip is sound only")

    def test_the_timeline_marks_a_clip_whose_media_has_a_kind(self):
        self.tag("music", "music")
        timeline = TimelineWidget()
        try:
            timeline.resize(1200, 420)
            timeline.set_project(self.editor.project)
            timeline.set_zoom(40)
            timeline.show()
            self.app.processEvents()
            music, talk = self.clip("a1clip"), self.clip("v1a")
            self.assertIsNone(timeline.sound_badge_rect(talk), "No kind, no badge")
            badge = timeline.sound_badge_rect(music)
            self.assertIsNotNone(badge)
            self.assertTrue(timeline._clip_rect(music).contains(badge))
            image = timeline.viewport().grab().toImage()
            letter, colour, _name = TimelineWidget.SOUND_BADGES["music"]
            self.assertEqual(letter, "M")
            expected = QColor(colour)

            def badge_pixels(rect):
                count = 0
                for x in range(int(rect.left()), int(rect.right())):
                    for y in range(int(rect.top()), int(rect.bottom())):
                        pixel = image.pixelColor(x, y)
                        if (abs(pixel.red() - expected.red()) < 12 and abs(pixel.green() - expected.green()) < 12
                                and abs(pixel.blue() - expected.blue()) < 12):
                            count += 1
                return count
            self.assertGreater(badge_pixels(badge), badge.width() * badge.height() * 0.4, "The badge is drawn")
            self.tag("", "music")
            timeline.set_project(self.editor.project)
            timeline.viewport().repaint()
            image = timeline.viewport().grab().toImage()
            self.assertIsNone(timeline.sound_badge_rect(self.clip("a1clip")))
            self.assertEqual(badge_pixels(badge), 0, "The badge goes with the kind")
        finally:
            timeline.close()
            timeline.deleteLater()
            self.app.processEvents()

    # ----- De-ess, Voice denoise, Even Out Speakers (plan v2 B3)
    def no_model(self):
        """No chosen RNNoise model and an empty resources folder, whatever this PC has."""
        saved = os.environ.pop(MODEL_ENV, None)
        self.addCleanup(lambda: os.environ.__setitem__(MODEL_ENV, saved) if saved is not None
                        else os.environ.pop(MODEL_ENV, None))
        folder = tempfile.TemporaryDirectory(prefix="cutroom-sndM-")
        self.addCleanup(folder.cleanup)
        patcher = mock.patch.object(audio_cleanup, "MODEL_FOLDER", Path(folder.name) / "none")
        patcher.start()
        self.addCleanup(patcher.stop)
        return Path(folder.name)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
    def test_voice_denoise_says_what_it_needs_and_takes_a_model_file(self):
        folder = self.no_model()
        self.tag("dialogue", "talk")
        self.select("v1a")
        self.assertTrue(self.panel.repair_ticks["voice"].isVisibleTo(self.panel))
        self.assertEqual(self.panel.model_note.text(), NO_MODEL)
        self.assertTrue(self.panel.model_note.isVisibleTo(self.panel))
        self.assertIn("RNNoise", self.panel.repair_ticks["voice"].toolTip())
        # Changed by the owner's decision 56 (14 November): Cutroom now ships std.rnnn (was "does not include or
        # download"); this test hides it (no_model), so the note still says what is needed.
        self.assertIn("Cutroom includes one (std.rnnn", self.panel.model_button.toolTip())
        chosen = []
        self.panel.rnnoiseModelChosen.connect(chosen.append)
        bad = folder / "bad.rnnn"
        bad.write_text("not a model", encoding="ascii")
        self.assertFalse(self.panel.choose_model(str(bad)))
        self.assertIn("not an RNNoise model", self.panel.message())
        self.assertEqual((chosen, self.panel.model_note.text()), ([], NO_MODEL))
        model = write_model(folder / "tiny.rnnn")
        self.assertTrue(self.panel.choose_model(str(model)))
        self.assertEqual(self.panel.message(), "")
        self.assertEqual(chosen, [str(model.resolve())])
        self.assertEqual(self.panel.model_note.text(), "Voice denoise model: tiny.rnnn.")
        self.assertEqual(os.environ[MODEL_ENV], str(model.resolve()), "Used at once, for every render")

    def test_an_old_treble_cut_is_shown_as_treble_and_a_preset_replaces_it(self):
        self.tag("dialogue", "talk")
        self.editor.set_clip_audio_processing(self.refs["v1a"], {"high_db": -4, "gate_db": -50})
        self.select("v1a")
        self.assertFalse(self.panel.repair_ticks["deess"].isChecked(), "A treble cut is not the de-esser")
        self.assertEqual(self.panel.other_label.text(), "Also on, from Audio Cleanup...: noise gate, treble.")
        self.panel.preset_buttons["Phone recording"].click()
        self.run_one()
        self.assertEqual(self.cleanup("v1a"), {"gate_db": -50.0, **PRESETS["Phone recording"]})
        self.assertEqual(PRESETS["Phone recording"]["deess"], 50)

    def test_a_preset_keeps_voice_denoise(self):
        self.tag("dialogue", "talk")
        self.editor.set_clip_audio_processing(self.refs["v1a"], {"voice_denoise": 80, "deess": 30})
        self.select("v1a")
        self.panel.preset_buttons["Clean voice"].click()
        self.run_one()
        self.assertEqual(self.cleanup("v1a"), {"voice_denoise": 80.0, **PRESETS["Clean voice"]},
                         "Voice denoise needs a model, so no preset sets or clears it; the de-ess goes")

    def test_even_out_brings_each_speaker_to_the_middle_level_in_one_step(self):
        ids = [self.refs[name] for name in ("v1a", "v1b", "a1clip")]
        measured = {ids[0]: -20.0, ids[1]: -24.0, ids[2]: -12.0}
        args, text = even_out(self.editor.project, ids, measured)
        talk = 10 * math.log10((10 ** -2.0 + 10 ** -2.4) / 2)  # Two 10 s clips of one file: one speaker.
        target = round((talk - 12.0) / 2, 1)
        self.assertEqual(args, {"clip_ids": ids, "target_lufs": target,
                                "measured": {ids[0]: round(talk, 2), ids[1]: round(talk, 2), ids[2]: -12.0}})
        self.assertEqual(text, f"Evened out 2 speakers at {target:g} LUFS: talk.mp4 {target - talk:+.1f} dB, "
                               f"music.mp3 {target + 12:+.1f} dB. One undo step.")
        steps = len(self.editor._undo)
        command_layer.run(self.editor, "audio.match_loudness", args, source_name="ui")
        self.assertEqual(len(self.editor._undo), steps + 1)
        gains = [self.clip(name).audio_gain_db for name in ("v1a", "v1b", "a1clip")]
        self.assertEqual(gains[0], gains[1], "One gain per speaker: the speaker's own louder and softer parts stay")
        self.assertAlmostEqual(talk + gains[0], -12.0 + gains[2], delta=0.02)
        # One media file: each clip counts alone. A silent clip is left as it is.
        args, text = even_out(self.editor.project, ids[:2], {ids[0]: -20.0, ids[1]: -24.0})
        self.assertEqual((args["target_lufs"], args["measured"]), (-22.0, {ids[0]: -20.0, ids[1]: -24.0}))
        self.assertTrue(text.startswith("Evened out 2 clips at -22 LUFS:"), text)
        args, text = even_out(self.editor.project, ids, {ids[0]: -20.0, ids[1]: -24.0, ids[2]: -math.inf})
        self.assertIsNone(args)
        self.assertIn("nothing to even out", text)
        args, text = even_out(self.editor.project, ids, {ids[0]: -20.0, ids[1]: -80.0, ids[2]: -12.0})
        self.assertEqual(args["clip_ids"], [ids[0], ids[2]])
        self.assertTrue(text.endswith("1 clip was too quiet to measure and left as it was."), text)

    def test_even_out_needs_two_clips_and_an_unlocked_track(self):
        self.tag("dialogue", "talk")
        self.select("v1a")
        self.assertTrue(self.row_shown("level", self.panel.even_button))
        self.assertIn("One undo step", self.panel.even_button.toolTip())
        self.panel.even_button.click()
        self.assertEqual(self.panel.message(), EVEN_NEEDS_TWO)
        self.assertIsNone(self.panel.even_job)
        self.editor.set_track_state("v1", locked=True)
        self.select("v1a", "v1b")
        self.panel.even_button.click()
        self.assertEqual(self.panel.message(), LOCKED)
        self.assertIsNone(self.panel.even_job)
        self.tag("music", "talk")
        self.select("v1a")
        self.assertFalse(self.row_shown("level", self.panel.even_button), "Dialogue only")

    def test_fits_a_320_px_column(self):
        self.tag("dialogue", "talk")
        self.tag("music", "music")
        for names in (("v1a",), ("a1clip",), ("v1a", "v1b"), ("v1a", "a1clip"), ("title",)):
            self.select(*names)
            viewport = self.panel.scroll.viewport()
            self.assertLessEqual(self.panel.scroll.widget().minimumSizeHint().width(), viewport.width(), names)
            for widget in self.panel.scroll.widget().findChildren(QWidget):
                if widget.isVisible() and widget.width() > 0:
                    right = widget.mapTo(viewport, QPoint(widget.width(), 0)).x()
                    self.assertLessEqual(right, viewport.width(), (names, widget.accessibleName() or widget))


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class EvenOutSpeakersTests(unittest.TestCase):
    """The button measures in the panel's own background job, then asks for ONE audio.match_loudness."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()

    def test_two_speakers_end_up_equally_loud(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-sndE-") as folder:
            root = Path(folder)
            for name, volume in (("host.wav", 0.5), ("guest.wav", 0.1)):  # The guest is 14 dB quieter.
                subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                                f"sine=frequency=330:sample_rate=48000:duration=3,volume={volume}", "-ac", "2",
                                str(root / name)], check=True, capture_output=True, timeout=60,
                               **engine._process_options())
            project = Project.new()
            project.width, project.height, project.fps = 64, 36, 10
            editor = Editor(project)
            host = editor.add_source(engine.probe_media(root / "host.wav"))
            guest = editor.add_source(engine.probe_media(root / "guest.wav"))
            editor.set_source_sound_type([host, guest], "dialogue")
            ids = [editor.add_clip(host, "a1", start_ms=0, in_ms=0, duration_ms=3000),
                   editor.add_clip(guest, "a2", start_ms=0, in_ms=0, duration_ms=3000)]
            panel = SoundPanel()
            sent = []
            panel.commandRequested.connect(lambda command_id, args: sent.append((command_id, args)))
            try:
                panel.set_context(editor.project, ids)
                panel.even_button.click()
                self.assertIsNotNone(panel.even_job)
                self.assertFalse(panel.even_button.isEnabled())
                # processEvents + time.sleep, not QTest.qWait: qWait keeps the GIL, so the job's thread crawled (a
                # 2 s measurement on the speech alone took 39 s under qWait, 2.3 s under a real event loop).
                for _turn in range(600):
                    if panel.even_job is None:
                        break
                    self.app.processEvents()
                    time.sleep(0.02)
                self.assertIsNone(panel.even_job)
                self.assertTrue(panel.even_button.isEnabled())
                self.assertEqual([command for command, _args in sent], ["audio.match_loudness"])
                self.assertTrue(panel.even_status.text().startswith("Evened out 2 speakers at "),
                                panel.even_status.text())
                steps = len(editor._undo)
                command_layer.run(editor, *sent[0], source_name="ui")
                self.assertEqual(len(editor._undo), steps + 1)
                gains = [editor.project.clip(clip_id).audio_gain_db for clip_id in ids]
                self.assertAlmostEqual(gains[1] - gains[0], 20 * math.log10(5), delta=0.3)
                self.assertAlmostEqual(gains[0], -gains[1], delta=0.1, msg="They meet in the middle")
                # Changed while measuring: nothing is asked for.
                sent.clear()
                plan = even_out_plan(editor.project, ids)
                self.assertIsNotNone(plan[0])
                before = panel._fingerprint(ids)
                editor.set_clip_audio_processing(ids[0], {"highpass_hz": 80})
                panel.set_context(editor.project, ids)
                panel._even_done(plan, ids, before)
                self.assertEqual((sent, panel.even_status.text()), ([], EVEN_CHANGED))
            finally:
                panel.close()
                panel.deleteLater()
                self.app.processEvents()


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class MeasureLoudnessTests(unittest.TestCase):
    def test_each_clip_is_measured_alone_at_zero_gain(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-sndD-") as folder:
            root = Path(folder)
            tone = root / "tone.wav"
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                            "sine=frequency=440:sample_rate=48000:duration=4", "-ac", "2", str(tone)],
                           check=True, capture_output=True, timeout=60, **engine._process_options())
            expected = engine.analyze_loudness(tone)["integrated_lufs"]
            project = Project.new()
            project.width, project.height, project.fps = 64, 36, 10
            editor = Editor(project)
            source_id = editor.add_source(engine.probe_media(tone))
            clip_id = editor.add_clip(source_id, "a1", start_ms=1000, in_ms=500, duration_ms=3000)
            editor.set_clip_audio(clip_id, gain_db=9.0)  # The clip's own gain is not measured: it is what is set.
            editor.set_track_state("a1", gain_db=-9.0)
            work = root / "work"
            progress = []
            measured = measure_loudness(editor.project, [clip_id], work, progress=progress.append)
            self.assertEqual(list(measured), [clip_id])
            self.assertAlmostEqual(measured[clip_id], expected, delta=0.3)
            self.assertEqual(progress, [100])
            self.assertEqual(list(work.iterdir()), [], "The temporary renders are removed")



class EvenOutSpeechTests(unittest.TestCase):
    def test_even_out_measures_the_speech_alone(self):
        # The owner's decision 62 (14 November): Even Out Speakers measures speech only, like Auto-match.
        import sound_panel
        editor = Editor(Project())
        with mock.patch.object(sound_panel, "measure_loudness", return_value={}) as measure:
            plan, _text = even_out_plan(editor.project, [], folder=tempfile.gettempdir())
            self.assertIsNone(plan)
            with tempfile.TemporaryDirectory() as folder:
                even_out_plan(editor.project, [], folder=folder)
            even_out_plan(editor.project, [])
        self.assertEqual(measure.call_count, 3)
        for call in measure.call_args_list:
            self.assertIs(call.kwargs.get("speech_only"), True)


if __name__ == "__main__":
    unittest.main()
