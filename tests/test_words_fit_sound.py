"""Pauses from the sound (the owner's review of the overnight edits, 18 Nov 2026, step b): Whisper put short words
inside the silences (IMG_7232: two words filling a 0.8 s pause, a 0.25 s word in the middle of a 0.55 s one), so
the pause finder saw 7 gaps where the sound has 12 pauses and cut 0.2 s of 8.2 s; a transcript the media had
already was never fitted to the sound at all (IMG_7233); and every edit still opened on a pause."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

import auto_edit_ui  # noqa: E402
import edit_brief  # noqa: E402
import edit_compile  # noqa: E402
import transcription  # noqa: E402
from edit_brief import parse_instruction  # noqa: E402
from media_engine import discover_tools, probe_media  # noqa: E402
from project import Editor, Project, Source  # noqa: E402
from tests.test_speech_timing import levels  # noqa: E402

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def gaps(words, least=250):
    return [(words[i][1], words[i + 1][0]) for i in range(len(words) - 1) if words[i + 1][0] - words[i][1] >= least]


class SilentWordTests(unittest.TestCase):
    def test_a_short_word_inside_a_pause_shrinks_and_the_pause_opens(self):
        # IMG_7232 at 15.8 s: the voice stops at 15.78 s and starts again at 16.33 s; whisper put a 0.28 s word
        # (16.00-16.28 s) inside the pause and the next word from 16.28 s.
        sound = levels(20000, [(0, 1000), (3500, 15780), (16330, 20000)])  # Speech: ~15 % quiet.
        words = [[15000, 15820, "one"], [16000, 16280, "two"], [16280, 17000, "three"]]
        fitted = transcription.tighten_word_spans(words, sound)
        self.assertEqual([word[2] for word in fitted], ["one", "two", "three"])
        self.assertEqual(fitted[1][1] - fitted[1][0], transcription.SILENT_WORD_MS)
        self.assertEqual(fitted[1][1], 16280, "Beside the next word: the voice that follows is nearer")
        self.assertTrue(any(low <= 15820 and high >= 16200 for low, high in gaps(fitted)), fitted)

    def test_two_touching_words_filling_a_pause_shrink_beside_the_voice(self):
        # IMG_7232 at 5.8 s: the voice stops at 5.77 s, two words 5.815-6.26 s, the voice again at 6.60 s.
        sound = levels(9000, [(0, 4000), (5000, 5770), (6600, 9000)])
        words = [[5000, 5815, "first"], [5815, 6000, "ab"], [6000, 6260, "cd"], [6560, 7000, "next"]]
        fitted = transcription.tighten_word_spans(words, sound)
        self.assertEqual(fitted[2][1] - fitted[1][0], 2 * transcription.SILENT_WORD_MS, fitted)
        self.assertEqual(fitted[1][0], 5815, "Beside the voice before: it is nearer")
        self.assertGreaterEqual(fitted[3][0] - fitted[2][1], 500, fitted)

    def test_stored_words_are_fitted_to_the_media_sound(self):
        sound = levels(4000, [(0, 1000), (3000, 4000)])
        with mock.patch.object(transcription, "loudness_windows", return_value=sound):
            fitted = transcription.fit_to_sound("talk.mp4", [[0, 950, "one"], [950, 2900, "two"],
                                                             [3000, 4000, "three"]], 4000)
        self.assertTrue(any(low <= 1100 and high >= 2600 for low, high in gaps(fitted)), fitted)
        self.assertEqual([word[2] for word in fitted], ["one", "two", "three"])
        flat = levels(4000, [(0, 4000)], loud=-25, quiet=-25)
        with mock.patch.object(transcription, "loudness_windows", return_value=flat):
            self.assertEqual(transcription.fit_to_sound("talk.mp4", [[0, 950, "one"]], 4000), [[0, 950, "one"]])


def late_talk(first_ms=2000, duration=30000):
    """A vertical talk whose first word comes at ``first_ms`` and whose last ends 4 s before the end."""
    editor = Editor(Project.new("Talk"))
    editor.set_sequence_settings(width=1080, height=1920, fps=30)
    lines = ["Do you know what patience means?", "It means to hold on when it is hard.",
             "But it is not silence.", "It is trust in what is coming.", "Think of a farmer and his seed.",
             "He waits for many months."]
    cues, words, at = [], [], first_ms
    for text in lines:
        cues.append([at, at + 3500, text])
        step = 3500 // len(text.split())
        words += [[at + index * step, at + (index + 1) * step, word] for index, word in enumerate(text.split())]
        at += 4000
    source = Source(uuid.uuid4().hex, "talk.mp4", "talk.mp4", "Video", duration, True, True, 1080, 1920, 30.0,
                    transcript=cues, transcript_words=words)
    editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=duration)
    return editor


class SilentEndsTests(unittest.TestCase):
    def test_the_silence_before_the_first_and_after_the_last_word(self):
        self.assertEqual(edit_compile._silent_ends([(2000, 2500), (3000, 25500)], 30000, 150),
                         [(0, 1850), (25650, 30000)])
        self.assertEqual(edit_compile._silent_ends([(300, 2500), (3000, 29800)], 30000, 150), [],
                         "Under 250 ms of quiet is kept")

    def test_every_style_cuts_the_silence_before_the_first_word(self):
        for words in ("calm bayan, captions", "cut the pauses, captions"):
            editor = late_talk()
            brief = edit_brief.build_brief(editor.project, parse_instruction(words))
            playbook = edit_compile.load_playbook(brief.style)
            made = edit_compile.compile_plan(editor.project, brief, playbook,
                                             edit_compile.default_choices(brief, playbook))
            self.assertIn((0, 1850), made.removed, (words, brief.style, made.removed, made.notes))


def _wait(app, condition, seconds=120):
    import time
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


class StoredWordsInCompleteEditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-fit-sound-"))
        talk = cls.folder / "talk.mp4"
        ffmpeg, _probe = discover_tools()
        tone = "sine=frequency=300:sample_rate=48000"
        subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc2=s=320x180:r=30:d=6.5", "-f", "lavfi", "-i", f"{tone}:duration=6.5",
                        "-filter_complex", "[1:a]volume='if(between(t,1,3)+between(t,4,5.5),0,1)':eval=frame[a]",
                        "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
                        "-shortest", str(talk)], check=True, capture_output=True, timeout=120,
                       creationflags=NO_WINDOW)
        cls.talk = talk

    def test_complete_edit_fits_the_words_the_media_had_to_its_sound(self):
        import main_window
        window = main_window.MainWindow(data_dir=self.folder / f"appdata-{uuid.uuid4().hex[:8]}",
                                        offer_recovery=False)
        window._error = mock.Mock()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        self.addCleanup(window.editor.mark_saved)
        editor = Editor(Project.new("Talk"))
        editor.set_sequence_settings(width=320, height=180, fps=30)
        source_id = editor.add_source(probe_media(self.talk))
        editor.set_source_transcript(source_id, [[0, 3900, "one two three"]],
                                     [[0, 950, "one"], [950, 2900, "two"], [3000, 3900, "three"]])
        editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=6500)
        window.editor.reset(editor.project, saved=True)
        window._refresh()
        window.auto_edit.settings.choose("plan", "ollama", "qwen3:4b")
        plan = {"summary": "Nothing", "steps": [{"cmd": "timeline.extract", "args_json": json.dumps(
            {"start_ms": 4200, "end_ms": 5300}), "reason": "a pause", "confidence": 0.9}]}
        model = mock.Mock(id="scripted", model="test")
        model.complete_json.side_effect = lambda *args, **kwargs: json.loads(json.dumps(plan))
        controller = window.auto_edit
        with mock.patch.object(controller.settings, "provider", return_value=model), \
                mock.patch.object(auto_edit_ui, "ask_finish_choice", return_value="preview"), \
                mock.patch.object(QMessageBox, "exec", side_effect=AssertionError("no question")):
            controller.complete_edit("clean_talk")
            self.assertTrue(_wait(self.app, lambda: controller.job is None
                                  and (controller.last_change or window._error.called)))
        window._error.assert_not_called()
        words = window.editor.project.source(source_id).transcript_words
        self.assertEqual([word[2] for word in words], ["one", "two", "three"])
        self.assertTrue(any(low <= 1100 and high >= 2600 for low, high in gaps(words)),
                        f"'two' no longer covers the silence from 1 to 3 s: {words}")


if __name__ == "__main__":
    unittest.main()
