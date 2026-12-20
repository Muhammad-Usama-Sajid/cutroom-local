"""Natural-language quick commands by fixed rules (plan v2 Phase C; decisions P19, Q22): sentences in English, Urdu
(Arabic script and Roman), Hindi (Devanagari and Roman) become one registered command each, with numbers as digits
of four kinds or as words; unsure requests (no match, two matches, a missing number) do nothing and answer with the
nearest examples; owner-only commands are never reachable; the runner carries a command out on a fixture through the
command layer with source "quick" in one undo step."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import auto_plan
import command_catalog
import command_layer
import quick_commands as quick
from media_engine import discover_tools, probe_media
from project import Editor, Project

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# (sentence, intent, a part of the arguments that must be there) - at least 40 across the five scripts.
UNDERSTOOD = [
    # English
    ("remove pauses longer than 1 second", "remove_pauses", {"ranges": "@pauses:1000"}),
    ("Remove all the pauses longer than 1.5 s", "remove_pauses", {"ranges": "@pauses:1500"}),
    ("cut silences over 2 seconds", "remove_pauses", {"ranges": "@pauses:2000"}),
    ("delete pauses longer than half a second", "remove_pauses", {"ranges": "@pauses:500"}),
    ("please delete the selected clip", "delete_clip", {"clip_id": "@selected_clip", "ripple": False}),
    ("remove this clip and close the gap", "delete_clip", {"ripple": True}),
    ("split here", "split", {"position_ms": "@playhead"}),
    ("cut the clip at the playhead", "split", {"clip_id": "@selected_clip"}),
    ("mute the clip", "mute", {"gain_db": quick.MUTE_DB}),
    ("turn the sound back on", "unmute", {"gain_db": 0.0}),
    ("add a marker here called Intro", "marker", {"name": "Intro", "position_ms": "@playhead"}),
    ("mark this as Key point", "marker", {"name": "Key point"}),
    ("zoom in 20% on the selected clip", "zoom_in", {"values": {"scale": 1.2}}),
    ("zoom out by ten percent", "zoom_out", {"values": {"scale": 0.9}}),
    ("go to 1:30", "go_to", {"position_ms": 90000}),
    ("jump to 01:05:10", "go_to", {"position_ms": 3910000}),
    ("add captions to the selected clip", "captions", {}),
    ("transcribe the clip", "transcribe", {}),
    ("Can you please undo?", "undo", {}),
    ("export the video as mp4", "export", {}),
    # Urdu, Arabic script (with Urdu and Eastern Arabic digits)
    ("ایک سیکنڈ سے لمبے وقفے ہٹاؤ", "remove_pauses", {"ranges": "@pauses:1000"}),
    ("۲ سیکنڈ سے زیادہ کے وقفے نکال دو", "remove_pauses", {"ranges": "@pauses:2000"}),
    ("ڈیڑھ سیکنڈ سے لمبی خاموشی کاٹو", "remove_pauses", {"ranges": "@pauses:1500"}),
    ("یہ کلپ ڈیلیٹ کرو", "delete_clip", {"clip_id": "@selected_clip"}),
    ("یہاں سے کاٹو", "split", {"position_ms": "@playhead"}),
    ("کلپ کی آواز بند کردو", "mute", {"gain_db": quick.MUTE_DB}),
    ("آواز چالو کرو", "unmute", {"gain_db": 0.0}),
    ("تعارف نام کا مارکر لگاؤ", "marker", {"name": "تعارف"}),
    ("کلپ کو ۲۰ فیصد زوم کرو", "zoom_in", {"values": {"scale": 1.2}}),
    ("١:٣٠ پر جاؤ", "go_to", {"position_ms": 90000}),
    ("اس کلپ پر کیپشن لگاؤ", "captions", {}),
    ("کلپ ٹرانسکرائب کرو", "transcribe", {}),
    ("واپس کرو", "undo", {}),
    ("ویڈیو ایکسپورٹ کرو", "export", {}),
    # Roman Urdu
    ("ek second se zyada pause nikal do", "remove_pauses", {"ranges": "@pauses:1000"}),
    ("dedh second se lambe waqfe kaat do", "remove_pauses", {"ranges": "@pauses:1500"}),
    ("ye clip delete karo", "delete_clip", {"clip_id": "@selected_clip"}),
    ("clip ko yahan se kaato", "split", {"position_ms": "@playhead"}),
    ("awaz band karo", "mute", {"gain_db": quick.MUTE_DB}),
    ("yahan marker lagao naam Intro", "marker", {"name": "Intro"}),
    ("clip ko 20 fisad zoom karo", "zoom_in", {"values": {"scale": 1.2}}),
    ("1:30 par jao", "go_to", {"position_ms": 90000}),
    ("captions lagao", "captions", {}),
    ("undo karo", "undo", {}),
    ("video export karo", "export", {}),
    # Roman Hindi
    ("1 second se jyada viram hatao", "remove_pauses", {"ranges": "@pauses:1000"}),
    ("clip mita do", "delete_clip", {"clip_id": "@selected_clip"}),
    ("idhar se kaato", "split", {"position_ms": "@playhead"}),
    ("awaaz chalu kar do", "unmute", {"gain_db": 0.0}),
    ("bees pratishat zoom karo", "zoom_in", {"values": {"scale": 1.2}}),
    ("1:30 pe jao", "go_to", {"position_ms": 90000}),
    ("transcript banao", "transcribe", {}),
    ("peeche jao", "undo", {}),
    ("final video banao", "export", {}),
    # Hindi, Devanagari (with Devanagari digits)
    ("एक सेकंड से लंबे विराम हटाओ", "remove_pauses", {"ranges": "@pauses:1000"}),
    ("२ सेकंड से ज़्यादा के पॉज़ निकाल दो", "remove_pauses", {"ranges": "@pauses:2000"}),
    ("डेढ़ सेकंड से लंबी खामोशी काटो", "remove_pauses", {"ranges": "@pauses:1500"}),
    ("यह क्लिप डिलीट करो", "delete_clip", {"clip_id": "@selected_clip"}),
    ("यहाँ से काटो", "split", {"position_ms": "@playhead"}),
    ("क्लिप की आवाज बंद कर दो", "mute", {"gain_db": quick.MUTE_DB}),
    ("आवाज़ चालू करो", "unmute", {"gain_db": 0.0}),
    ("परिचय नाम का मार्कर लगाओ", "marker", {"name": "परिचय"}),
    ("क्लिप को २० प्रतिशत जूम करो", "zoom_in", {"values": {"scale": 1.2}}),
    ("१:३० पर जाओ", "go_to", {"position_ms": 90000}),
    ("इस क्लिप पर कैप्शन लगाओ", "captions", {}),
    ("क्लिप ट्रांसक्राइब करो", "transcribe", {}),
    ("अनडू करो", "undo", {}),
    ("वीडियो एक्सपोर्ट करो", "export", {}),
]
# Unsure: nothing is done. (sentence, kind)
UNSURE = [
    ("", "no_match"), ("blah blah", "no_match"), ("make it better", "no_match"), ("save the project", "no_match"),
    ("delete the project", "no_match"), ("add music", "no_match"), ("split and delete the clip", "no_match"),
    ("remove pauses", "missing_number"), ("zoom in on the clip", "missing_number"), ("go to", "missing_number"),
    ("وقفے ہٹاؤ", "missing_number"), ("pause hatao", "missing_number"), ("विराम हटाओ", "missing_number"),
    ("zoom karo", "missing_number"), ("ज़ूम करो", "missing_number"), ("جاؤ", "missing_number"),
    ("remove pauses longer than 50 seconds", "missing_number"), ("zoom in 500%", "missing_number"),
    ("go to 1:75", "missing_number"),
]


class RuleTests(unittest.TestCase):
    def test_at_least_forty_sentences_across_the_five_scripts_become_commands(self):
        self.assertGreaterEqual(len(UNDERSTOOD), 40)
        scripts = {quick.script_of(sentence) for sentence, _intent, _args in UNDERSTOOD}
        self.assertEqual(scripts, {"latin", "ur", "hi"})
        languages = set()
        for sentence, intent, args in UNDERSTOOD:
            with self.subTest(sentence=sentence):
                result = quick.understand(sentence)
                self.assertIsInstance(result, quick.QuickCommand, getattr(result, "reason", ""))
                self.assertEqual(result.intent, intent)
                self.assertIn(result.command, quick.COMMANDS)
                for key, value in args.items():
                    self.assertEqual(result.args.get(key), value, result.args)
                self.assertTrue(result.sentence.endswith("."), result.sentence)
                languages.add(result.language)
        self.assertEqual(languages, {"en", "ur", "hi", "roman"})

    def test_unsure_requests_do_nothing_and_offer_the_nearest_examples(self):
        for sentence, kind in UNSURE:
            with self.subTest(sentence=sentence):
                result = quick.understand(sentence)
                self.assertIsInstance(result, quick.NotUnderstood)
                self.assertEqual(result.kind, kind)
                self.assertIn("Nothing was done", result.sentence)
                self.assertTrue(result.examples, result.sentence)
        # The examples are in the request's script: Urdu for Urdu, Devanagari for Hindi, English and Roman for Latin.
        self.assertTrue(all(quick.script_of(example) == "ur" for example in quick.understand("وقفے ہٹاؤ").examples))
        self.assertTrue(all(quick.script_of(example) == "hi" for example in quick.understand("विराम हटाओ").examples))
        self.assertTrue(all(quick.script_of(example) == "latin" for example in quick.understand("blah blah").examples))
        # A missing number names what is missing and shows that intent's examples.
        self.assertIn("how many seconds", quick.understand("remove pauses").reason)
        self.assertIn("remove pauses longer than 1 second", quick.understand("remove pauses").examples)
        self.assertIn("how many percent", quick.understand("zoom in on the clip").reason)
        self.assertIn("MM:SS", quick.understand("go to").reason)

    def test_two_matches_do_nothing(self):
        """When two rules of different meaning both match, nothing is done and the answer says so."""
        extra = quick._compile([("export", "en", r"undo")])  # A rule that makes "undo" mean two things.
        with mock.patch.object(quick, "_RULES", quick._RULES + extra):
            result = quick.understand("undo")
        self.assertIsInstance(result, quick.NotUnderstood)
        self.assertEqual(result.kind, "ambiguous")
        self.assertIn("more than one thing", result.reason)
        self.assertIn("undo", result.reason)
        self.assertIn("export", result.reason)
        self.assertIsInstance(quick.understand("undo"), quick.QuickCommand)  # Without the extra rule it is clear.

    def test_numbers_in_four_kinds_of_digits_and_in_words(self):
        for token, value in (("1.5", 1.5), ("۲", 2), ("٣", 3), ("४", 4), ("half", 0.5), ("one and a half", 1.5),
                             ("dedh", 1.5), ("dhai", 2.5), ("ڈیڑھ", 1.5), ("پانچ", 5), ("डेढ़", 1.5), ("पाँच", 5),
                             ("bees", 20), ("बीस", 20), ("بیس", 20)):
            with self.subTest(token=token):
                self.assertEqual(quick.number_of(token), value)
        self.assertIsNone(quick.number_of("many"))
        self.assertEqual(quick.time_of("1:30"), 90000)
        self.assertEqual(quick.time_of("01:05:10"), 3910000)
        self.assertIsNone(quick.time_of("1:75"))
        self.assertEqual(quick.time_of("130"), 90000, 'whisper writes a spoken "one thirty" as 130')
        self.assertEqual(quick.time_of("1 30"), 90000)
        self.assertIsNone(quick.time_of("5"))
        self.assertEqual(quick.understand("Go to 130.").args, {"position_ms": 90000})
        self.assertEqual(quick.clock(90000), "1:30")
        self.assertEqual(quick.clock(3910000), "1:05:10")

    def test_polite_words_and_punctuation_do_not_matter(self):
        for sentence in ("Undo!", "please undo.", "Vidu, undo that", "ذرا واپس کرو۔", "कृपया वापस करो।",
                         "bhai undo karo"):
            with self.subTest(sentence=sentence):
                self.assertEqual(quick.understand(sentence).intent, "undo")
        self.assertEqual(quick.normalize("  Zoom IN  20 % "), "zoom in 20 %")

    def test_marker_names_keep_their_capitals_and_other_scripts(self):
        self.assertEqual(quick.understand("add a marker here named Second Point").args["name"], "Second Point")
        self.assertEqual(quick.understand("yahan marker lagao naam Shuruaat").args["name"], "Shuruaat")
        self.assertEqual(quick.understand("یہاں مارکر لگاؤ نام تعارف").args["name"], "تعارف")
        self.assertEqual(quick.understand("add a marker here").args["name"], "@next_marker_name")

    def test_owner_only_commands_are_never_reachable(self):
        reachable = quick.reachable_commands()
        self.assertEqual(reachable & auto_plan.NOT_FOR_MODELS, set())
        for intent, language, _pattern in quick.RULES:
            self.assertIn(intent, quick.INTENT_TITLES)
            self.assertIn(language, quick.LANGUAGES)
        # Every rule's command is one of the listed ones (built from each intent's example sentence).
        for intent, examples in quick.EXAMPLES.items():
            for _language, example in examples:
                result = quick.understand(example)
                self.assertIsInstance(result, quick.QuickCommand, (example, getattr(result, "reason", "")))
                self.assertEqual(result.intent, intent)
                self.assertIn(result.command, reachable)
        command_catalog.install_commands()
        for command_id in reachable:
            if not command_id.startswith(("ui.", "window.", "history.")):
                self.assertIn(command_id, command_layer.REGISTRY, command_id)


class FakeAction:
    def __init__(self):
        self.triggered = 0

    def trigger(self):
        self.triggered += 1


class FakeCommand:
    def __init__(self, command_id):
        self.id, self.action = command_id, FakeAction()


class FakeManager:
    def __init__(self, *ids):
        self.commands = tuple(FakeCommand(command_id) for command_id in ids)


class FakeHost:
    """What QuickRunner reads from the window: the editor, the selection, the playhead, the seek, the menu commands."""

    def __init__(self, editor, selected=(), playhead=0):
        self.editor, self.selected, self.playhead, self.seeks, self.after = editor, list(selected), playhead, [], []
        self.commands = FakeManager("export_media_video_or_sound_only_mp3_wav", "transcribe_media_offline_whisper",
                                    "auto_captions_transcribe_word_highlighted_captions")

    def selected_clip_ids(self):
        return list(self.selected)

    def playhead_ms(self):
        return self.playhead

    def _seek_timeline(self, position):
        self.seeks.append(position)
        self.playhead = position

    def _after_edit(self, revision, clips_before):
        self.after.append((revision, clips_before))


class RunnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-quick-"))
        ffmpeg, _probe = discover_tools()
        cls.talk = cls.folder / "talk.mp4"
        # 6.5 s: a tone with two silent stretches (1-3 s and 4-5.5 s) so pauses longer than a second exist.
        subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc2=s=320x180:r=30:d=6.5", "-f", "lavfi", "-i",
                        "sine=frequency=300:sample_rate=48000:duration=6.5", "-filter_complex",
                        "[1:a]volume='if(between(t,1,3)+between(t,4,5.5),0,1)':eval=frame[a]", "-map", "0:v",
                        "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest",
                        str(cls.talk)], check=True, capture_output=True, timeout=120, creationflags=NO_WINDOW)
        command_catalog.install_commands()

    def _editor(self):
        editor = Editor(Project.new("Quick"))
        editor.set_sequence_settings(width=320, height=180, fps=30)
        source = editor.add_source(probe_media(self.talk))
        clip_id = editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=6500)
        editor.mark_saved()
        return editor, clip_id

    def _records(self):
        seen = []
        listener = lambda record, _before, _after: seen.append(record)  # noqa: E731
        command_layer.add_listener(listener)
        self.addCleanup(command_layer.remove_listener, listener)
        return seen

    def test_split_runs_through_the_command_layer_as_one_undo_with_source_quick(self):
        editor, clip_id = self._editor()
        steps_before = len(editor.history()[0])
        host = FakeHost(editor, selected=[clip_id], playhead=2000)
        records = self._records()
        sentence = quick.QuickRunner(host).run(quick.understand("split here"))
        self.assertEqual(sentence, "Split the clip at the playhead.")
        self.assertEqual(len(editor.project.clips), 2)
        self.assertEqual(len(editor.history()[0]), steps_before + 1, "one undo step")
        self.assertEqual([record.id for record in records], ["clip.split"])
        self.assertEqual(records[0].source, "quick")
        self.assertEqual(host.after[0][1], 1, "the window is told to refresh after the edit")
        editor.undo()
        self.assertEqual(len(editor.project.clips), 1)

    def test_without_a_selection_the_clip_under_the_playhead_is_used_else_a_plain_refusal(self):
        editor, _clip_id = self._editor()
        quick.QuickRunner(FakeHost(editor, playhead=3000)).run(quick.understand("یہاں سے کاٹو"))
        self.assertEqual(len(editor.project.clips), 2)
        with self.assertRaises(ValueError) as refused:
            quick.QuickRunner(FakeHost(editor, playhead=9000)).run(quick.understand("clip hatao"))
        self.assertIn("Select a clip first", str(refused.exception))
        self.assertEqual(len(editor.project.clips), 2, "nothing changed")

    def test_delete_mute_unmute_marker_zoom_each_one_undo(self):
        editor, clip_id = self._editor()
        host = FakeHost(editor, selected=[clip_id], playhead=1500)
        runner = quick.QuickRunner(host)
        fixture_steps = len(editor.history()[0])
        runner.run(quick.understand("clip ki awaz band kardo"))
        self.assertEqual(editor.project.clip(clip_id).audio_gain_db, quick.MUTE_DB)
        runner.run(quick.understand("आवाज़ चालू करो"))
        self.assertEqual(editor.project.clip(clip_id).audio_gain_db, 0.0)
        runner.run(quick.understand("add a marker here called Intro"))
        self.assertEqual([(m.position_ms, m.name) for m in editor.project.markers], [(1500, "Intro")])
        runner.run(quick.understand("یہاں مارکر لگاؤ"))
        self.assertEqual(editor.project.markers[-1].name, "Marker 2")
        runner.run(quick.understand("zoom in 20% on the selected clip"))
        transform = next(e for e in editor.project.clip(clip_id).effects if e.kind == "transform")
        self.assertAlmostEqual(float(transform.params["scale"]), 1.2)
        labels = editor.history()[0]
        self.assertEqual(len(labels), fixture_steps + 5, "one undo step per quick command")
        self.assertTrue(all(label.startswith("Quick command:") for label in labels[fixture_steps:]), labels)
        runner.run(quick.understand("delete the clip"))
        self.assertEqual(editor.project.clips, [])
        self.assertEqual(runner.run(quick.understand("undo")), "Undone: Quick command: Delete clip.")
        self.assertEqual(len(editor.project.clips), 1)

    def test_go_to_undo_and_menu_commands(self):
        editor, clip_id = self._editor()
        host = FakeHost(editor, selected=[clip_id])
        runner = quick.QuickRunner(host)
        self.assertEqual(runner.run(quick.understand("go to 0:05")), "Went to 0:05.")
        self.assertEqual(host.seeks, [5000])
        self.assertIn("ends at 0:06", runner.run(quick.understand("1:30 پر جاؤ")))
        self.assertEqual(host.seeks[-1], 6500)
        with self.assertRaises(ValueError) as refused:
            quick.QuickRunner(FakeHost(Editor(Project.new("Empty")))).run(quick.understand("undo"))
        self.assertEqual(str(refused.exception), "There is nothing to undo.")
        for sentence, command_id in (("export", "export_media_video_or_sound_only_mp3_wav"),
                                     ("transcribe", "transcribe_media_offline_whisper"),
                                     ("कैप्शन लगाओ", "auto_captions_transcribe_word_highlighted_captions")):
            runner.run(quick.understand(sentence))
            self.assertEqual(next(c for c in host.commands.commands if c.id == command_id).action.triggered, 1)
        with self.assertRaises(ValueError):
            quick.QuickRunner(FakeHost(editor)).run(quick.understand("make it better"))

    def test_remove_pauses_finds_the_pauses_and_extracts_them_in_one_undo(self):
        editor, clip_id = self._editor()
        host = FakeHost(editor, selected=[clip_id])
        runner = quick.QuickRunner(host)
        before = editor.project.duration_ms
        sentence = runner.run(quick.understand("remove pauses longer than 1 second"))
        self.assertIn("Removed 2 pause(s)", sentence)
        self.assertLess(editor.project.duration_ms, before - 2000)
        self.assertEqual(editor.history()[0][-1], "Quick command: Remove pauses")
        self.assertEqual(editor.history_commands()[-1], ["timeline.extract_many"])
        editor.undo()
        self.assertEqual(editor.project.duration_ms, before)
        self.assertIn("No pause longer than 9 s", runner.run(quick.understand("remove pauses longer than 9 seconds")))
        self.assertEqual(editor.project.duration_ms, before)


if __name__ == "__main__":
    unittest.main()
