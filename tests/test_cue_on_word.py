"""Cue on word (plan v2 B6, section 6.5 row 12): Editor.cue_on_word (clip.cue_on_word) moves a title's or
callout's In to the moment a word - or a few words in a row - is spoken, from the transcript's word times mapped
through each clip's In and speed; the n-th time, after a time, with an offset; one undo; clear refusals."""

import unittest

import command_catalog
import command_layer
from effects import Graphic
import motion_templates
from project import Editor, Project, Source

WORDS = [[6000, 6400, "Today"], [6400, 6600, "we"], [6600, 7000, "read"], [7000, 7500, "Surah"],
         [7500, 8200, "Yasin,"], [20000, 20400, "Surah"], [20400, 21000, "YASIN"], [30000, 30500, "Yasin"]]


def talk_with_title():
    command_catalog.install_commands()
    editor = Editor(Project.new("Talk"))
    editor.set_sequence_settings(width=1920, height=1080, fps=30)
    talk = editor.add_source(Source("src-talk", "C:/cutroom-fixture/talk.mp4", "talk.mp4", "Video", 60000, True, True,
                                    1920, 1080, 30.0))
    editor.set_source_transcript(talk, [[6000, 31000, "Today we read Surah Yasin"]], words=WORDS)
    # The talk from 5 s of its media sits at 1 s on the timeline: media time t shows at t - 4000.
    editor.add_clip(talk, "v1", start_ms=1000, in_ms=5000, duration_ms=40000)
    title = editor.add_graphic(Graphic(kind="text", text="Surah Yasin"), "v2", 0, 3000, name="Title")
    return Editor(editor.project), title


class CueOnWordTests(unittest.TestCase):
    def test_the_title_starts_when_the_word_is_spoken(self):
        editor, title = talk_with_title()
        before = editor.history()[1]
        self.assertEqual(editor.cue_on_word(title, "yasin"), 3500)   # 7500 in the media, 3500 on the timeline.
        clip = editor.project.clip(title)
        self.assertEqual((clip.start_ms, clip.duration_ms, clip.track_id), (3500, 3000, "v2"))
        self.assertEqual(editor.history()[1], before + 1, "One undo")
        editor.undo()
        self.assertEqual(editor.project.clip(title).start_ms, 0)

    def test_occurrence_after_offset_and_phrases(self):
        editor, title = talk_with_title()
        self.assertEqual(editor.cue_on_word(title, "Yasin", occurrence=2), 16400)
        self.assertEqual(editor.cue_on_word(title, "Surah Yasin", occurrence=2), 16000)
        self.assertEqual(editor.cue_on_word(title, "yasin", after_ms=17000), 26000)
        self.assertEqual(editor.cue_on_word(title, "Yasin", offset_ms=-250), 3250)
        self.assertEqual(motion_templates.word_times(editor.project, "surah yasin"), [(3000, 4200), (16000, 17000)])

    def test_speed_and_linked_sound_are_followed(self):
        editor, title = talk_with_title()
        clip = editor.project.clips[0]
        # The same media on a sound track gives one copy of each word, not two.
        editor.add_clip(clip.source_id, "a1", start_ms=1000, in_ms=5000, duration_ms=40000)
        self.assertEqual(len([w for w in motion_templates.spoken_words(editor.project) if w[2] == "Today"]), 1)
        editor, title = talk_with_title()
        clip_id = editor.project.clips[0].id
        editor.set_clip_speed(clip_id, 2.0)
        self.assertEqual(editor.project.clip(clip_id).speed, 2.0)
        self.assertEqual(editor.cue_on_word(title, "Yasin"), 1000 + round((7500 - 5000) / 2))

    def test_refusals_change_nothing(self):
        editor, title = talk_with_title()
        before = editor.history()[1]
        for args, words in ((("Makkah",), "not at all"), (("Yasin",), "3 time(s)")):
            with self.assertRaises(ValueError) as caught:
                editor.cue_on_word(title, *args, occurrence=4 if words != "not at all" else 1)
            self.assertIn(words, str(caught.exception))
        for kwargs in ({"occurrence": 0}, {"occurrence": 1.5}, {"offset_ms": -5000}):
            with self.assertRaises(ValueError):
                editor.cue_on_word(title, "Yasin", **kwargs)
        with self.assertRaises(ValueError):
            editor.cue_on_word(title, " ,. ")
        self.assertEqual(editor.history()[1], before)
        self.assertEqual(editor.project.clip(title).start_ms, 0)

    def test_the_command_is_registered(self):
        command_catalog.install_commands()
        spec = command_layer.get("clip.cue_on_word")
        self.assertEqual(spec.method, "cue_on_word")


class MenuTests(unittest.TestCase):
    """Picture and Motion > Cue on Word... and Motion Personality... (one action and one method each)."""

    def test_the_menu_actions_cue_the_title_and_give_it_a_personality(self):
        import os
        import tempfile
        from pathlib import Path
        from unittest.mock import Mock, patch
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication, QInputDialog
        from main_window import MainWindow
        import ui_command_catalog
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix="cutroom_cue_on_word_ui_") as folder:
            window = MainWindow(data_dir=Path(folder) / "appdata", offer_recovery=False)
            window._error = Mock()
            try:
                editor, title = talk_with_title()
                window.editor.reset(editor.project)
                window._refresh()
                ids = {ident for ident, _action, _scope in window._command_actions}
                for ident in ("cue_on_word", "motion_personality", "cut_out_picture_subject_transparent_png"):
                    self.assertIn(ident, ids)
                    self.assertIn(ident, ui_command_catalog.UI_COMMANDS)
                window.timeline.set_selected(title)
                window._seek_timeline(10000)       # After the first "Yasin": the next one is used.
                window.cue_on_word_dialog("Yasin")
                self.assertEqual(window.editor.project.clip(title).start_ms, 16400)
                self.assertIn("when 'Yasin' is spoken", window.statusBar().currentMessage())
                window._seek_timeline(40000)       # After the last one: the first time is used.
                window.cue_on_word_dialog("Yasin")
                self.assertEqual(window.editor.project.clip(title).start_ms, 3500)
                with patch.object(QInputDialog, "getText", return_value=("", False)):
                    window.cue_on_word_dialog()
                self.assertEqual(window.editor.project.clip(title).start_ms, 3500, "Cancel changes nothing")
                window.timeline.set_selected(title)
                window.motion_personality_dialog("Premium")
                effect = window.editor.project.clip(title).effects[0]
                self.assertEqual(effect.keyframes["opacity"][0].curve, [.16, 1, .3, 1])
                with patch.object(QInputDialog, "getItem", return_value=("", False)):
                    window.motion_personality_dialog()
                window._error.assert_not_called()
            finally:
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
