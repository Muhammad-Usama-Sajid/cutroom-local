"""A verse the edit's design heard is shown from the verified text (agent_runtime.found_verses).

Proof run 2 (2 Dec 2026, IMG_7230, a Bayan on sabr): he recites "fa inna ma'al usri yusra" (94:6). The design heard
it - the range was protected, the nasheed bed paused - but the captions there were transcript FRAGMENTS, one with the
verse's last word in a line with his Urdu. Now the verse's line is heard again in Arabic and matched to the verified
text; a CERTAIN match becomes a quran.captions step (Uthmani with Kanzul Iman, the range protected). Whisper and the
matcher are stand-ins here: nothing is transcribed and nothing reaches the network."""

import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import agent_runtime
import engines
import quran_asr
from quran_match import Match
import transcription
from project import Editor, Project, Source

VERSE = "فَإِنَّ مَعَ الْعُسْرِ يُسْرًا"


def talk() -> Editor:
    editor = Editor(Project.new("Bayan"))
    source = Source(uuid.uuid4().hex, "bayan.mov", "bayan.mov", "Video", 60000, True, True, 1080, 1920, 30.0)
    source.transcript = [[0, 4000, "صبر کرنے والوں کے لئے"], [4000, 7000, "فان مع الاسر یسری کہ ہر مشکل"],
                         [7000, 11000, "کے بعد آسانی ہے"]]
    editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=20000)
    return editor


def design(*, tools=(), sacred=None):
    return SimpleNamespace(tools=list(tools), behind={},
                           sacred=[{"at": "0:05", "kind": "verse", "words": VERSE}] if sacred is None else sacred)


class FoundVerseTests(unittest.TestCase):
    def run_found(self, editor, the_design, matches):
        heard = []

        def transcribe(path, model, **options):
            heard.append(options)
            return [[0, 900, "فَإِنَّ"], [900, 1800, "مَعَ"], [1800, 2600, "الْعُسْرِ"], [2600, 3400, "يُسْرًا"]]
        with mock.patch.dict(engines.WINDOW, {"data_dir": Path("C:/cutroom-fixture/data")}), \
                mock.patch.object(transcription, "available_models", return_value=[Path("whisper.bin")]), \
                mock.patch.object(transcription, "has_whisper_filter", return_value=True), \
                mock.patch.object(transcription, "transcribe", side_effect=transcribe), \
                mock.patch.object(quran_asr, "match_recitation", return_value=matches) as matched:
            tools, notes = agent_runtime.found_verses(editor.project, the_design)
        return tools, notes, heard, matched

    def test_a_heard_verse_becomes_verified_verse_captions(self):
        editor = talk()
        verse = Match(94, 6, 6, 4100, 6900, 0.93, True)
        tools, notes, heard, matched = self.run_found(editor, design(), [verse])
        [tool] = tools
        self.assertEqual(tool["cmd"], "quran.captions")
        self.assertEqual(tool["args"]["clip_id"], editor.project.clips[0].id)
        self.assertEqual([(item["sura"], item["first"], item["last"]) for item in tool["args"]["matches"]],
                         [(94, 6, 6)])
        self.assertEqual(heard[0]["language"], "ar", "the verse is heard again in Arabic")
        self.assertEqual((heard[0]["in_ms"], heard[0]["in_ms"] + heard[0]["duration_ms"]), (2500, 8500),
                         "its line with a margin around it")
        cues = matched.call_args.args[1]
        self.assertEqual(cues[0][:2], [2500, 3400], "the heard words in the recording's own time")
        self.assertIn("94:6", " ".join(notes))
        # The note says what the step does from a plan: a protected range and a marker to confirm, never "shown"
        # (proof run 7, 4 Dec 2026: the note said "is shown" and nothing was on screen while he recited).
        self.assertNotIn("is shown", " ".join(notes))
        self.assertIn("orange marker", " ".join(notes))
        import command_layer
        import quran_captions
        with command_layer.source(editor, "plan"):
            quran_captions.add_quran_captions(editor, **tool["args"])
        self.assertTrue(any(marker.name.startswith("Possible: ") for marker in editor.project.markers),
                        "the marker the note names is there")

    def test_an_uncertain_match_adds_nothing(self):
        tools, notes, _heard, _matched = self.run_found(talk(), design(), [Match(94, 5, 5, 4100, 6900, 0.6, False)])
        self.assertEqual(tools, [])
        self.assertIn("never as a guessed verse", " ".join(notes))

    def test_nothing_when_the_design_has_its_own_verse_step_or_no_verse(self):
        editor = talk()
        own = {"cmd": "quran.captions", "args": {"clip_id": editor.project.clips[0].id, "matches": []}, "why": "x"}
        for the_design in (design(tools=[own]), design(sacred=[{"at": "0:05", "kind": "hadith", "words": "x"}])):
            tools, notes, heard, _matched = self.run_found(editor, the_design, [Match(94, 6, 6, 4100, 6900, 1, True)])
            self.assertEqual((tools, notes, heard), ([], [], []))


if __name__ == "__main__":
    unittest.main()
