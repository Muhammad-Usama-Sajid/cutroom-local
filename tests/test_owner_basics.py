"""The owner's basics that must pass on every video of his proof (his review of 18 Nov 2026, step b and his points 2,
3, 7, 9): retakes from the sound and a repeat-keeping second word pass (the last complete take stays), fillers and
coughs heard in the sound but never a word whisper dropped, his words changing the cuts and the pace ("calm minimal"
against "viral fast"), and 1080x1920 for every vertical social video (a smaller one scaled up and said so).

Measured on his IMG_7232 (18 Nov): whisper's one pass dropped "تو یہ سچویشن" said again, put "ہمیں" over a cough
and took "... thought about themselves | and did not think about the people" for a sentence said twice."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import edit_brief  # noqa: E402
import edit_compile  # noqa: E402
import media_engine as engine  # noqa: E402
import speech_cleanup  # noqa: E402
import transcription  # noqa: E402
from edit_brief import parse_instruction  # noqa: E402
from project import Editor, Project, Source  # noqa: E402
from tests.test_speech_timing import levels  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
BASE_MODEL = ROOT / "test_media" / "models" / "ggml-base.bin"


def timed(start, words, step=300):
    """[start, end, word] for ``words`` said one after another from ``start``, ``step`` ms each."""
    return [[start + index * step, start + (index + 1) * step, word] for index, word in enumerate(words)]


class SoundTakesTests(unittest.TestCase):
    def test_the_takes_are_the_voice_between_pauses(self):
        sound = levels(10000, [(500, 2000), (2150, 3000), (3600, 6000), (8000, 8040)])
        self.assertEqual(transcription.voice_takes(sound), [(500, 3000), (3600, 6000)],
                         "A 150 ms dip is inside a take; a 600 ms pause parts two; a 40 ms blip is no take")
        self.assertEqual(transcription.voice_takes(levels(4000, [(0, 4000)], loud=-25, quiet=-25)), [],
                         "No contrast: the sound tells nothing")

    def test_each_take_is_heard_alone_and_its_words_come_back_on_its_own_time(self):
        bounds = transcription.take_bounds([(500, 3000), (3600, 6000)], 10000)
        self.assertEqual(bounds, [(400, 3100), (3500, 6100)])
        chain = transcription.take_chain(bounds, 160000, 4 * 16000)
        self.assertIn("asegment=samples=6400|49600|56000|97600", chain)
        self.assertEqual(chain.count("apad=whole_len=64000"), 2, "Each take padded to one queue")
        self.assertEqual(chain.count("anullsink"), 3, "The pauses between the takes are not heard")
        cues = [[100, 900, "so"], [900, 1300, "today"], [2900, 3500, "padding"], [4100, 4600, "so"]]
        self.assertEqual(transcription.take_times(cues, bounds, 4000),
                         [[500, 1300, "so"], [1300, 1700, "today"], [3600, 4100, "so"]],
                         "Times back on the recording; a word heard in the padding is left out")


class RetakeTests(unittest.TestCase):
    def takes(self, *sayings):
        found, at = [], 0
        for words in sayings:
            spoken = timed(at, words.split())
            found.append((at, spoken[-1][1], [(start, end, speech_cleanup.normalize(word))
                                              for start, end, word in spoken]))
            at = spoken[-1][1] + 800
        return found

    def test_an_earlier_take_goes_and_the_last_complete_one_stays(self):
        takes = self.takes("so today we", "so today we will talk about patience", "patience is a light")
        found = speech_cleanup.retake_candidates(takes)
        self.assertEqual([item[:4] for item in found], [(0, 900, "retake", "so today we")])
        self.assertEqual(found[0][4:], (1700, 2600), "The same words at the start of the take that stays")
        twice = speech_cleanup.retake_candidates(self.takes("so today", "so today we", "so today we will begin"))
        self.assertEqual(len(twice), 2, "Two false starts: both go, the last take stays")

    def test_a_restart_in_the_middle_of_a_sentence(self):
        takes = self.takes("money will not be needed then this situation", "this situation is very alarming")
        found = speech_cleanup.retake_candidates(takes)
        self.assertEqual(len(found), 1, found)
        start, end, _kind, words, again_start, again_end = found[0]
        self.assertEqual((words, start, end), ("this situation", 1800, 2400), "Only the last words said again")
        self.assertEqual((again_start, again_end), (3200, 3800))

    def test_said_three_times_alike_is_meant_and_a_not_is_no_retake(self):
        dhikr = self.takes("subhan allahi wabihamdihi", "subhan allahi wabihamdihi", "subhan allahi wabihamdihi")
        self.assertEqual(speech_cleanup.retake_candidates(dhikr), [], "A dhikr is said again on purpose")
        changed = self.takes("they thought about themselves", "they did not think about the people")
        self.assertEqual(speech_cleanup.retake_candidates(changed), [])

    def test_a_dhikr_said_three_times_then_a_longer_line_keeps_every_saying(self):
        takbir = self.takes("allahu akbar", "allahu akbar", "allahu akbar", "allahu akbar wa lillahil hamd")
        self.assertEqual(speech_cleanup.retake_candidates(takbir), [],
                         "Said three times alike is meant: the third saying is not cut because a longer line follows")
        four = self.takes("so today we", "so today we", "so today we", "so today we", "so today we will begin")
        self.assertEqual(speech_cleanup.retake_candidates(four), [], "The whole run of alike sayings counts")

    def test_a_not_in_one_of_two_alike_runs_is_two_statements(self):
        # IMG_7232 at 42.4 s: "... (thought) about themselves | and did not think about the people".
        words = timed(0, "بارے میں سوچا اور عوام کے بارے میں نہ سوچا اور عوام جو ہے".split())
        self.assertEqual(speech_cleanup.repeat_candidates(words, min_words=3), [])
        again = timed(0, "so we will start so we will begin the lesson".split())
        self.assertEqual(len(speech_cleanup.repeat_candidates(again, min_words=3)), 1, "A restart still is one")


class RetimeTests(unittest.TestCase):
    def test_the_second_pass_times_and_a_dropped_saying_put_in(self):
        # IMG_7232 at 12 s: one pass "... then this situation | very alarming" (the second saying dropped, the next
        # word stretched over it), the second pass heard both sayings and a cough.
        main = [[11000, 11500, "then"], [11500, 12000, "this"], [12000, 12900, "situation"],
                [13450, 15000, "very"], [15000, 15600, "alarming"], [15700, 16840, "we"]]
        second = [[11000, 11400, "then"], [11400, 11800, "this"], [11800, 12900, "situation"],
                  [13530, 13800, "this"], [13800, 14175, "situation"], [14175, 14600, "very"],
                  [14600, 15500, "alarming"], [16310, 16820, "*cough*"], [17300, 17900, "we"]]
        words = speech_cleanup.retime_words(main, second)
        self.assertEqual([word[2] for word in words], ["then", "this", "situation", "this", "situation", "very",
                                                       "alarming", "we"], "The cough is no word")
        self.assertEqual(words[5], [14175, 14600, "very"])
        self.assertEqual(words[-1], [17300, 17900, "we"], "Off the cough")
        self.assertEqual(speech_cleanup.retime_words(main, []), main, "No second pass: as they were")

    def test_a_short_real_word_said_again_is_put_in_a_hum_is_not(self):
        # IMG_7232 at 50 s: "جس کا ہم | جس کا ہم اندازہ" - "ہم" (we) is a word, never a hum.
        main = [[49560, 49755, "ہے"], [49755, 50025, "جس"], [50025, 50345, "کا"], [50345, 50465, "ہم"],
                [50465, 50780, "اندازہ"]]
        second = [[49560, 49755, "ہے"], [49755, 50015, "جس"], [50015, 50295, "کا"], [50295, 50840, "ہم"],
                  [51410, 51435, "جس"], [51435, 51705, "کا"], [51705, 51785, "ہم"], [51785, 52290, "اندازہ"]]
        self.assertEqual([word[2] for word in speech_cleanup.retime_words(main, second)],
                         ["ہے", "جس", "کا", "ہم", "جس", "کا", "ہم", "اندازہ"])
        self.assertTrue(all(speech_cleanup.HUM.match(word) for word in ("aaa", "umm", "uh", "hmm", "ہمم", "آآ")))
        self.assertFalse(any(speech_cleanup.HUM.match(word) for word in ("a", "ہم", "am", "me", "oh", "um")[:4]))


class SoundFillerTests(unittest.TestCase):
    WORDS = [(0, 1000, "and"), (1600, 2400, "then")]

    def test_a_sound_with_no_word_in_either_pass_is_a_filler(self):
        found = speech_cleanup.sound_fillers([(1100, 1450)], self.WORDS, [[1120, 1400, "uh"]])
        self.assertEqual(found, [(1100, 1450, "filler", "")])
        self.assertEqual(speech_cleanup.sound_fillers([(1100, 1450)], self.WORDS, [[1100, 1450, "*cough*"]]),
                         [(1100, 1450, "filler", "")], "A cough")

    def test_a_word_whisper_dropped_is_never_cut(self):
        self.assertEqual(speech_cleanup.sound_fillers([(1100, 1450)], self.WORDS, [[1100, 1430, "not"]]), [],
                         "The second pass hears a real word: it stays")
        self.assertEqual(speech_cleanup.sound_fillers([(1100, 1450)], self.WORDS, None), [],
                         "Without a second pass nothing is proved: it stays")
        self.assertEqual(speech_cleanup.sound_fillers([(1100, 2900)], self.WORDS, []), [], "Too long for a filler")
        self.assertEqual(speech_cleanup.sound_fillers([(2500, 2700)], self.WORDS, []), [], "Not between two words")


def talk(main_words, *, duration=12000, width=1080, height=1920, path="talk.mp4"):
    editor = Editor(Project.new("Talk"))
    editor.set_sequence_settings(width=width, height=height, fps=30)
    cues = transcription.group_words(main_words, max_chars=42)
    source = Source(uuid.uuid4().hex, path, path, "Video", duration, True, True, width, height, 30.0,
                    transcript=cues, transcript_words=main_words)
    editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=duration)
    return editor


def heard(takes, words, loud_spans, duration=12000):
    return transcription.TakePass(list(takes), [list(word) for word in words], levels(duration, loud_spans), "base")


class CompileTakeTests(unittest.TestCase):
    """The structure pass with a second word pass known for the talk (speech_cleanup.TAKES)."""

    def compiled(self, editor, words="cut the pauses, captions"):
        brief = edit_brief.build_brief(editor.project, parse_instruction(words))
        playbook = edit_compile.load_playbook(brief.style)
        return edit_compile.compile_plan(editor.project, brief, playbook,
                                         edit_compile.default_choices(brief, playbook), instruction=brief.instruction)

    def test_a_false_start_whisper_dropped_is_cut_on_clean_edges(self):
        opening = timed(0, "welcome my friends".split())                       # 0 - 900
        first = timed(1500, "so today we".split())                             # 1500 - 2400
        kept = timed(2800, "so today we will talk about patience".split())     # 2800 - 4900
        rest = timed(5500, "patience is a light for us".split())               # 5500 - 7300
        # Whisper's one pass dropped the first saying and stretched "friends" over it.
        main = opening[:2] + [[600, 2400, "friends"]] + kept + rest
        editor = talk(main)
        second = opening + first + kept + rest
        loud = [(0, 900), (1500, 2400), (2800, 4900), (5500, 7300)]
        path = str(editor.project.sources[0].path)
        with mock.patch.dict(speech_cleanup.TAKES, {path: heard(loud, second, loud)}):
            made = self.compiled(editor)
        attach = [step for step in made.steps if step.cmd == "media.attach_transcript"]
        self.assertEqual(len(attach), 1, "The words re-timed by the second pass go first")
        self.assertEqual(made.steps[0].cmd, "media.attach_transcript")
        self.assertTrue(any(start <= 1500 and end >= 2400 for start, end in made.removed), made.removed)
        self.assertFalse(any(start < 4900 and end > 2800 for start, end in made.removed),
                         f"The last take stays whole: {made.removed}")
        for start, end in made.removed:
            if 0 < start and end < 12000:
                self.assertTrue(edit_compile._clean_range((start, end), 12000, [
                    (low, high) for low, high, _word in second if not (start <= low and high <= end)], 150),
                    (start, end))

    def test_a_cough_between_words_goes_and_a_dropped_word_stays(self):
        before = timed(0, "and so we must be patient".split())          # 0 - 1800
        after = timed(3000, "and we must trust".split())                 # 3000 - 4200
        loud = [(0, 1800), (2200, 2550), (3000, 4200)]
        main = before + after + timed(5000, "the end of the lesson".split())
        editor = talk(main)
        path = str(editor.project.sources[0].path)
        words = "a calm bayan with captions"   # A style that keeps the pauses: only the cough goes.
        with mock.patch.dict(speech_cleanup.TAKES, {path: heard([(0, 1800), (2200, 2550), (3000, 4200)],
                                                                main + [[2210, 2540, "*cough*"]], loud)}):
            made = self.compiled(editor, words)
        sound = [step for step in made.steps if "filler sound" in step.reason]
        self.assertEqual(len(sound), 1, made.notes)
        self.assertTrue(any(start <= 2200 and end >= 2550 for start, end in made.removed), made.removed)
        with mock.patch.dict(speech_cleanup.TAKES, {path: heard([(0, 1800), (2200, 2550), (3000, 4200)],
                                                                main + [[2210, 2540, "never"]], loud)}):
            made = self.compiled(talk(main), words)
        self.assertFalse([step for step in made.steps if "filler sound" in step.reason],
                         "The second pass heard a word there: it is a word whisper dropped")
        made = self.compiled(talk(main), words)
        self.assertFalse([step for step in made.steps if "filler sound" in step.reason], "No second pass: kept")


def paused_talk(seconds=60):
    """A vertical talk: sentences of 2.4 s, a 0.9 s pause between sentences and a 0.5 s pause inside each."""
    words, at = [], 0
    lines = ["do you know what patience means", "it means to hold on when it is hard",
             "but it is not silence at all", "it is trust in what is coming"]
    index = 0
    while at < seconds * 1000 - 4000:
        line = lines[index % len(lines)].split()
        half = len(line) // 2
        words += timed(at, line[:half], 1200 // half)
        words += timed(at + 1700, line[half:], 1200 // (len(line) - half))
        words[-1][2] += "."
        at += 2900 + 900
        index += 1
    return talk(words, duration=seconds * 1000)


class PaceTests(unittest.TestCase):
    def compiled(self, words):
        editor = paused_talk()
        brief = edit_brief.build_brief(editor.project, parse_instruction(words))
        playbook = edit_compile.load_playbook(brief.style)
        return brief, edit_compile.compile_plan(editor.project, brief, playbook,
                                                edit_compile.default_choices(brief, playbook),
                                                instruction=brief.instruction)

    @staticmethod
    def punch_keys(made):
        return sum(len(step.args["keyframes"]["scale"]) for step in made.steps if step.cmd == "effect.apply_preset"
                   and (step.args.get("keyframes") or {}).get("scale"))

    def test_calm_minimal_and_viral_fast_differ_in_pauses_and_pace(self):
        calm_brief, calm = self.compiled("calm minimal")
        fast_brief, fast = self.compiled("viral fast")
        self.assertEqual(calm_brief.style, fast_brief.style, "One style: only the words differ")
        cut_calm = sum(end - start for start, end in calm.removed)
        cut_fast = sum(end - start for start, end in fast.removed)
        self.assertGreater(cut_fast, cut_calm + 10000, (cut_calm, cut_fast))
        inside = [(start, end) for start, end in fast.removed if 0 < start and end < 60000]
        self.assertTrue(any(1200 <= start % 3800 and end % 3800 <= 1700 for start, end in inside),
                        f"The pauses inside a sentence go too: {inside}")
        self.assertFalse(any(1200 <= start % 3800 and end % 3800 <= 1700 for start, end in calm.removed),
                         f"A calm edit keeps them: {calm.removed}")
        self.assertGreater(self.punch_keys(fast), self.punch_keys(calm) + 6)
        self.assertTrue(any("The pace is fast (your words)" in note for note in fast.notes), fast.notes)
        self.assertTrue(any("The pace is calm (your words)" in note for note in calm.notes), calm.notes)

    def test_the_pace_stays_inside_safe_limits(self):
        playbook = edit_compile.load_playbook("talking_head_motion_short")
        fast, _note = edit_compile.paced(playbook, parse_instruction("viral, fast and punchy"))
        self.assertGreaterEqual(fast["timing"]["pause_keep_ms"], 2 * edit_compile.HANDLE_MS - 150)
        self.assertLessEqual(fast["budgets"]["punch_ins_per_min"], edit_compile.MAX_PUNCH_PER_MIN)
        same, note = edit_compile.paced(playbook, parse_instruction("make captions"))
        self.assertIs(same, playbook)
        self.assertEqual(note, "")
        design = parse_instruction("make captions")
        design.energy = "calm"
        calm, note = edit_compile.paced(playbook, design)
        self.assertIn("the edit's design", note)
        self.assertEqual(calm["timing"]["word_pause_max_ms"], 0)


class SocialFrameTests(unittest.TestCase):
    def test_a_smaller_vertical_video_is_made_1080_by_1920_and_the_notes_say_so(self):
        editor = paused_talk(20)
        editor.set_sequence_settings(width=720, height=1280, fps=30)
        brief = edit_brief.build_brief(editor.project, parse_instruction("captions"))
        playbook = edit_compile.load_playbook(brief.style)
        made = edit_compile.compile_plan(editor.project, brief, playbook,
                                         edit_compile.default_choices(brief, playbook))
        self.assertEqual((made.steps[0].cmd, made.steps[0].args["width"], made.steps[0].args["height"]),
                         ("sequence.settings", 1080, 1920))
        self.assertTrue(any("720x1280" in note and "1080x1920" in note and "scaled up" in note
                            for note in made.notes), made.notes)
        captions = [step for step in made.steps if step.cmd == "captions.insert_template"]
        self.assertTrue(captions)
        graphic = captions[0].args["payload"]["graphic"]
        self.assertGreater(graphic["y"] + graphic["height"], 1280, "Placed on the 1080x1920 frame")
        self.assertEqual(editor.project.width, 720, "The project itself is changed only by the steps")

    def test_a_full_size_or_landscape_video_keeps_its_frame(self):
        for width, height in ((1080, 1920), (1920, 1080), (1080, 1350)):
            editor = paused_talk(20)
            editor.set_sequence_settings(width=width, height=height, fps=30)
            self.assertIsNone(edit_compile._social_frame(editor.project), (width, height))


class PrepareTakesTests(unittest.TestCase):
    def test_every_talk_gets_its_second_pass_once_and_a_failed_one_is_left_out(self):
        editor = talk(timed(0, "welcome my friends".split()))
        path = str(editor.project.sources[0].path)
        made = transcription.TakePass([(0, 900)], timed(0, "welcome my friends".split()), [], "base")
        with mock.patch.dict(speech_cleanup.TAKES, {}, clear=True), \
                mock.patch.object(transcription, "transcribe_takes", return_value=made) as heard:
            self.assertEqual(speech_cleanup.prepare_takes(editor.project, "model.bin"), {path: made})
            speech_cleanup.prepare_takes(editor.project, "model.bin")
            self.assertEqual(heard.call_count, 1, "Kept for the session")
            self.assertIs(speech_cleanup.known_takes(path), made)
        with mock.patch.dict(speech_cleanup.TAKES, {}, clear=True), \
                mock.patch.object(transcription, "transcribe_takes", side_effect=engine.MediaError("no sound")):
            self.assertEqual(speech_cleanup.prepare_takes(None, "model.bin", paths=[path]), {})
            self.assertIsNone(speech_cleanup.known_takes(path))


class HandsTests(unittest.TestCase):
    """Point 7: a card never over the face OR the hands; captions keep their own place."""
    FACE = (760, 300, 300, 380)   # A vertical talk: his face in the upper middle.

    def test_the_hands_area_is_under_the_chin(self):
        import rules_engine
        x, y, w, h = rules_engine.hands_box(self.FACE)
        self.assertEqual((round(x), round(y), round(w), round(h)), (520, 737, 780, 836))

    def test_a_card_over_his_hands_is_found_and_moved_off_them_a_caption_is_not(self):
        import rules_engine
        from effects import Graphic
        from tests.test_rules_engine import apply, box_of, caption_track, overlap, rule_for, seen_now, talk_project
        editor, _talk = talk_project()
        card = editor.add_graphic(Graphic(kind="text", text="Patience", x=700, y=800, width=420, height=120),
                                  "v2", 0, 3000, name="Title")
        captions = caption_track(editor)
        editor.add_graphic(Graphic(kind="text", text="a caption", x=600, y=900, width=700, height=100),
                           captions, 0, 3000, name="Caption")
        rule = rule_for("faces")
        ctx = {"vision": seen_now(editor.project, {1500: [self.FACE]}), "notes": []}
        found = rules_engine.findings(editor.project, [rule], ctx)
        self.assertEqual([finding.key for finding in found], [f"face:{card}"])
        self.assertIn("hands", found[0].text)
        still = {**ctx, "still_hands": {1500}}
        self.assertEqual(rules_engine.findings(editor.project, [rule], still), [], "He holds his hands still")
        apply(editor, rules_engine.fixes(editor.project, found, [rule], ctx))
        hands = rules_engine.hands_box(self.FACE)
        self.assertLessEqual(overlap(box_of(editor.project, card), hands), 0.1 * hands[2] * hands[3])
        ctx = {"vision": seen_now(editor.project, {1500: [self.FACE]}), "notes": []}
        self.assertEqual(rules_engine.findings(editor.project, [rule], ctx), [], "Checked again: nothing left")

    def test_the_compiler_keeps_cards_off_his_hands_unless_they_are_still(self):
        editor = paused_talk(20)
        faces = {1000: [self.FACE], 2000: [self.FACE]}
        context = {"removed": [], "cold_ms": 0}
        taken = edit_compile._places_taken(editor.project, faces, context, 1000, 2000)
        import rules_engine
        self.assertIn(rules_engine.hands_box(self.FACE), taken)

        class Still:
            @staticmethod
            def frames(path, times):
                import cv2
                import numpy as np
                folder = Path(tempfile.mkdtemp(prefix="cutroom-still-"))
                picture = folder / "still.png"
                cv2.imwrite(str(picture), np.full((640, 360, 3), 90, np.uint8))
                return [picture for _at in times]
        context["store"] = Still()
        self.assertNotIn(rules_engine.hands_box(self.FACE),
                         edit_compile._places_taken(editor.project, faces, context, 1000, 2000), "Still hands")


class CardLetterTests(unittest.TestCase):
    """Point 7: card words big enough on a phone, measured on the drawn frame."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_the_letters_are_measured_on_the_drawn_frame(self):
        import craft_checks
        import motion_overlay
        plan = motion_overlay.build_plan("text_pop", 1080, 1920, 30, 2500, text="Patience", x=0.5, y=0.3)
        heights = craft_checks.text_heights(plan)
        self.assertEqual(len(heights), 1)
        self.assertTrue(heights[0]["drawn"])
        self.assertTrue(70 <= heights[0]["letters"] <= 140, heights)
        self.assertEqual(craft_checks.ink_lines([[0], [200], [200], [0], [255], [0], [0], [180], [180], [180]]),
                         [2, 3], "Lines of ink, a 1 px speck is none")

    def test_a_card_with_small_words_is_found_a_big_one_is_not(self):
        import motion_overlay
        import rules_engine
        from tests.test_rules_engine import rule_for
        editor = paused_talk(20)
        rule = rule_for("text_size")
        big = motion_overlay.insert_motion_overlay(editor, preset="text_pop", start_ms=1000, duration_ms=2500,
                                                   text="Patience")
        self.assertEqual([f.key for f in rules_engine.findings(editor.project, [rule], {})], [], big)
        motion_overlay.insert_motion_overlay(editor, preset="text_pop", start_ms=5000, duration_ms=2500,
                                             text="Patience", size=0.015)
        found = [f for f in rules_engine.findings(editor.project, [rule], {}) if f.key.startswith("letters:")]
        self.assertEqual(len(found), 1, found)
        self.assertIn("PATIENCE", found[0].text)


@unittest.skipUnless(shutil.which("ffmpeg") and BASE_MODEL.is_file(), "FFmpeg with whisper and the base model")
class TakePassRunTests(unittest.TestCase):
    def test_a_false_start_keeps_both_sayings_in_the_second_pass(self):
        if not transcription.has_whisper_filter():
            self.skipTest("This FFmpeg has no whisper filter.")
        folder = Path(tempfile.mkdtemp(prefix="cutroom-takes-"))
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        wav = folder / "retake.wav"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y",
                        "-f", "lavfi", "-i", "flite=text='So today we':voice=slt",
                        "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono:d=0.8",
                        "-f", "lavfi", "-i", "flite=text='So today we will talk about patience.':voice=slt",
                        "-filter_complex", "[0:a]aresample=16000[a];[2:a]aresample=16000[c];"
                        "[a][1:a][c]concat=n=3:v=0:a=1,pan=mono|c0=c0", str(wav)],
                       check=True, capture_output=True, timeout=60, **engine._process_options())
        with mock.patch.dict(os.environ, {"CUTROOM_AI_DEVICE": "cpu"}):
            found = transcription.transcribe_takes(wav, BASE_MODEL, language="en")
        self.assertEqual(len(found.takes), 2, found.takes)
        takes = speech_cleanup.take_words(found.takes, found.words)
        self.assertEqual([word for *_times, word in takes[0][2]][:2], ["so", "today"], found.words)
        retakes = speech_cleanup.retake_candidates(takes)
        self.assertEqual(len(retakes), 1, (found.words, retakes))
        self.assertLess(retakes[0][1], found.takes[1][0], "The first take goes, the second stays")


if __name__ == "__main__":
    unittest.main()
