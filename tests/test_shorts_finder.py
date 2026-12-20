"""The Highlight and hook finder (shorts_finder.py; plan version 2 Phase C; the owner's decisions R17, R18, X2, X7):
whole sentences from the transcript, topic boundaries without a model (lexical cohesion and long pauses), the heat
curve, candidates of 20-60 s (a setting up to 90 s) that never overlap, the fidelity gate (no protected part or
Arabic quotation cut in two, no sentence or quotation cut, no first sentence pointing back to one left out), the
speech map and picture changes on timeline time, the ranking by models through the video's mode with consent and
budget (fake providers only, no network) and the Shorts as new 9:16 sequences, one undo step each, the main edit
untouched."""

import os
import tempfile
import threading
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np

import ai_providers
from ai_providers import AISettings, PROVIDERS
import command_catalog
from command_fixtures import _source
from project import Editor, Project, clone_data
import shorts_finder as sf
from speech_map import NOISE, QUIET, SPEECH, SpeechMap

command_catalog.install_commands()

TOPICS = (["prayer", "salah", "mosque", "wudu", "qibla", "sujood"],
          ["charity", "zakat", "orphans", "giving", "wealth", "poor"],
          ["patience", "hardship", "trial", "sabr", "reward", "loss"])


def talk_cues(changes=None):
    """Three topics of 12 sentences, 4.5 s each with 0.5 s between them (3 minutes); ``changes`` {index: text}."""
    cues, at = [], 0
    for words in TOPICS:
        for k in range(12):
            cues.append([at, at + 4500, f"{words[k % 6].capitalize()} teaches {words[(k + 1) % 6]} through "
                                        f"{words[(k + 2) % 6]}."])
            at += 5000
    for index, text in (changes or {}).items():
        cues[index][2] = text
    return cues


def talk_editor(changes=None, protected=None):
    """(editor, source id): a 1920x1080 project whose V1 holds the whole 3-minute talk with its transcript."""
    editor = Editor(Project.new("Talk"))
    editor.set_sequence_settings(width=1920, height=1080, fps=30)
    source = _source("src-talk", "talk.mp4", "Video", 180000, True, True, 1920, 1080, 30.0)
    source.transcript = talk_cues(changes)
    talk = editor.add_source(source)
    editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=180000)
    if protected:
        editor.set_source_protected_ranges(talk, protected)
    return Editor(editor.project), talk


def loud_signals(duration_ms, loud=(60000, 120000)):
    """Speech everywhere, at -20 dB, and louder (-12 dB) in ``loud``."""
    signals = sf.empty_signals(duration_ms)
    for tick in range(len(signals.level)):
        signals.speech[tick] = True
        signals.level[tick] = -12.0 if loud[0] <= tick * sf.TICK_MS < loud[1] else -20.0
    return signals


class SentenceAndTopicTests(unittest.TestCase):
    def test_cues_join_into_whole_sentences_at_full_stops(self):
        cues = [(0, 1000, "When you pray"), (1000, 2500, "your heart is calm."), (3000, 4000, "Is it not?"),
                (4200, 5000, "Yes it is.")]
        sentences, punctuated = sf.sentences_from_cues(cues)
        self.assertTrue(punctuated)
        self.assertEqual([(s.start_ms, s.end_ms, s.text) for s in sentences],
                         [(0, 2500, "When you pray your heart is calm."), (3000, 4000, "Is it not?"),
                          (4200, 5000, "Yes it is.")])

    def test_without_full_stops_a_sentence_ends_at_a_pause(self):
        cues = [(0, 1000, "jab aap namaz"), (1050, 2000, "parhte hain"), (2600, 3500, "dil ko sukoon"),
                (3550, 4000, "milta hai")]
        sentences, punctuated = sf.sentences_from_cues(cues)
        self.assertFalse(punctuated)
        self.assertEqual([s.text for s in sentences], ["jab aap namaz parhte hain", "dil ko sukoon milta hai"])

    def test_topic_boundaries_where_the_words_change_and_a_long_pause_deepens_one(self):
        sentences, _ = sf.sentences_from_cues(talk_cues())
        self.assertEqual(sorted(sf.topic_boundaries(sentences, [500] * 35)), [11, 23])
        # One topic all along: no boundary from the words; a 3 s pause alone still marks one.
        same = [sf.Sentence(k * 5000, k * 5000 + 4500, f"Prayer teaches salah through mosque number {k}.")
                for k in range(20)]
        pauses = [500] * 19
        self.assertEqual(sf.topic_boundaries(same, pauses), {})
        pauses[9] = 3000
        self.assertEqual(sorted(sf.topic_boundaries(same, pauses)), [9])


class CandidateTests(unittest.TestCase):
    def test_candidates_are_whole_sentences_of_20_to_60_s_the_loud_topic_first(self):
        editor, _talk = talk_editor()
        inputs = sf.gather(editor.project)
        found, report = sf.find_candidates(inputs, loud_signals(inputs.duration_ms))
        self.assertTrue(found)
        starts = {s.start_ms for s in inputs.sentences}
        ends = {s.end_ms for s in inputs.sentences}
        for candidate in found:
            self.assertTrue(20000 <= candidate.duration_ms <= 60000 + 2 * sf.HANDLE_MS, candidate)
            self.assertIn(candidate.start_ms + sf.HANDLE_MS if candidate.start_ms else 0, starts)
            self.assertIn(candidate.end_ms - sf.HANDLE_MS, ends)
            self.assertTrue(0 <= candidate.heat <= 100)
            self.assertTrue(candidate.title and candidate.why.endswith("."))
        for one in found:
            for other in found:
                if one is not other:
                    self.assertFalse(one.start_ms < other.end_ms and one.end_ms > other.start_ms, "No overlap")
        best = sf.heat_order(found)[0]
        self.assertEqual((best.first, best.last), (12, 23), "The whole loud topic")
        self.assertEqual(best.title, "Charity teaches zakat through orphans")
        self.assertIn("8 dB louder than usual", best.why)
        self.assertIn("it starts where a new topic starts", best.why)
        self.assertEqual(report["topics"], 3)

    def test_a_longer_setting_allows_up_to_90_s(self):
        editor, _talk = talk_editor()
        inputs = sf.gather(editor.project)
        short, report = sf.find_candidates(inputs, loud_signals(inputs.duration_ms))
        long, longer = sf.find_candidates(inputs, loud_signals(inputs.duration_ms), max_s=90, limit=100)
        self.assertLessEqual(max(c.duration_ms for c in short), 60000 + 2 * sf.HANDLE_MS)
        self.assertGreater(longer["windows"], report["windows"], "Passages of 60-90 s are looked at too")
        self.assertLessEqual(max(c.duration_ms for c in long), 90000 + 2 * sf.HANDLE_MS)
        _capped, capped = sf.find_candidates(inputs, loud_signals(inputs.duration_ms), max_s=500)
        self.assertEqual(capped["windows"], longer["windows"], "90 s at most")

    def test_without_a_transcript_there_is_nothing_and_the_report_says_so(self):
        editor = Editor(Project.new("Empty"))
        found, report = sf.find_candidates(sf.gather(editor.project))
        self.assertEqual(found, [])
        self.assertIn("no transcript", " ".join(report["notes"]))


class FidelityGateTests(unittest.TestCase):
    """R17: faithful meaning first."""

    def test_a_start_that_points_back_is_left_out_but_the_earlier_start_stays(self):
        editor, _talk = talk_editor({12: "That is why charity teaches zakat through orphans."})
        inputs = sf.gather(editor.project)
        found, report = sf.find_candidates(inputs, loud_signals(inputs.duration_ms))
        self.assertNotIn(12, [candidate.first for candidate in found])
        self.assertTrue(any("opens with \"that is why\"" in reason for reason in report["rejected"]))
        self.assertEqual(sf.dependent_opening("That's why we give."), "that's why")
        self.assertEqual(sf.dependent_opening("And then he left."), "and")
        self.assertEqual(sf.dependent_opening("اس لیے ہم دیتے ہیں"), "اس لیے")
        self.assertEqual(sf.dependent_opening("Charity is a duty."), "")
        problems = sf.fidelity_check(editor.project, 59850, 119650)
        self.assertTrue(any("points back" in problem for problem in problems), problems)
        self.assertEqual(sf.fidelity_check(editor.project, 54850, 114650), [], "One sentence earlier is faithful")

    def test_a_protected_part_is_never_cut_in_two(self):
        editor, _talk = talk_editor(protected=[[80000, 86000]])
        inputs = sf.gather(editor.project)
        self.assertEqual(inputs.protected, [(80000, 86000, "a protected part of talk.mp4")])
        found, report = sf.find_candidates(inputs, loud_signals(inputs.duration_ms))
        self.assertTrue(found)
        for candidate in found:
            inside = candidate.start_ms <= 80000 and 86000 <= candidate.end_ms
            apart = candidate.end_ms <= 80000 or candidate.start_ms >= 86000
            self.assertTrue(inside or apart, candidate)
        self.assertTrue(any("protected part" in reason for reason in report["rejected"]))
        problems = sf.fidelity_check(editor.project, 84850, 119650)
        self.assertTrue(any("protected part of talk.mp4 (1:20 to 1:26) in two" in p for p in problems), problems)

    def test_arabic_words_in_an_english_talk_count_as_a_quotation(self):
        verse = "إِنَّ اللَّهَ مَعَ الصَّابِرِينَ"
        editor, _talk = talk_editor({26: verse})
        inputs = sf.gather(editor.project)
        self.assertIn((130000, 134500, "Arabic words (a verse or a quotation)"), inputs.protected)
        found, _report = sf.find_candidates(inputs, loud_signals(inputs.duration_ms))
        for candidate in found:
            self.assertTrue(candidate.end_ms <= 130000 or candidate.start_ms >= 134500
                            or (candidate.start_ms <= 130000 and candidate.end_ms >= 134500), candidate)
        # A talk in Urdu letters: its sentences are not all "quotations".
        urdu = [sf.Sentence(0, 4000, "صبر کرنے والوں کے ساتھ اللہ ہے۔"), sf.Sentence(4500, 8000, "یہ سچ ہے۔")]
        self.assertEqual(sf.quotation_ranges(urdu), [])

    def test_no_end_inside_a_sentence_or_a_quotation(self):
        editor, _talk = talk_editor({14: "He said \u201cGive what you love.", 15: "You will find it.\u201d"})
        inputs = sf.gather(editor.project)
        problems = sf.fidelity_check(inputs, 65000, 74650)
        self.assertTrue(any("quotation is still open" in problem for problem in problems), problems)
        problems = sf.fidelity_check(inputs, 59850, 72000)
        self.assertIn("It ends in the middle of a sentence.", problems)
        found, _ = sf.find_candidates(inputs, loud_signals(inputs.duration_ms))
        for candidate in found:
            self.assertFalse(candidate.last == 14 or candidate.first == 15, candidate)


class FakeMap:
    """A speech map (speech_map.SpeechMap) of a 60 s recording: speech from 10 s to 50 s, loud from 20 s to 30 s."""

    @staticmethod
    def make():
        frames = 60000 // 20
        classes = np.full(frames, QUIET, dtype=np.uint8)
        levels = np.full(frames, -60.0)
        classes[500:2500] = SPEECH
        levels[500:2500] = -24.0
        levels[1000:1500] = -10.0
        classes[2600:2700] = NOISE
        return SpeechMap(levels, np.full(frames, 1e-4), classes, -60.0, -24.0)


class MeasureTests(unittest.TestCase):
    def test_the_speech_map_and_picture_changes_land_on_timeline_time(self):
        piece = sf.Piece("C:/x/talk.mp4", "talk.mp4", 5000, 30000, 10000, 1.0, 60000)  # Source 10-40 s at 5-35 s.
        inputs = sf.Inputs([], False, [], [piece], [piece], [5000], 40000)
        asked = []

        def get_map(path, cancel):
            asked.append(path)
            return FakeMap.make()
        signals = sf.measure(inputs, threading.Event(), get_map=get_map,
                             find_scenes=lambda path, cancel: [12000, 39000, 55000])
        self.assertEqual(asked, ["C:/x/talk.mp4"], "One map per recording")
        tick = sf.TICK_MS
        self.assertTrue(signals.speech[6000 // tick] and signals.speech[34000 // tick])
        self.assertIsNone(signals.speech[1000 // tick], "Nothing known before the clip")
        self.assertAlmostEqual(signals.level[16000 // tick], -10.0, "Source 21 s (loud) at timeline 16 s")
        self.assertAlmostEqual(signals.level[30000 // tick], -24.0)
        self.assertEqual(signals.scenes, [5000, 7000, 34000], "The edit's cut and the source's changes inside it")

    def test_what_cannot_be_measured_is_named(self):
        piece = sf.Piece("C:/x/talk.mp4", "talk.mp4", 0, 30000, 0, 1.0, 60000)

        def broken(path, cancel):
            raise RuntimeError("no video")
        signals = sf.measure(sf.Inputs([], False, [], [piece], [piece], [], 30000), get_map=lambda p, c: None,
                             find_scenes=broken)
        self.assertEqual(signals.notes, ["The pauses and loudness of talk.mp4 could not be measured.",
                                         "The picture changes of talk.mp4 could not be measured."])
        self.assertFalse(signals.knows_speech)


class Model:
    """A scripted provider (no network): answers in order, or raises."""

    def __init__(self, *answers, model="fake-model"):
        self.answers = list(answers)
        self.model = model
        self.prompts = []

    def complete_json(self, system, prompt, schema, **options):
        self.prompts.append((system, prompt))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def some_candidates(count):
    return [sf.Candidate(k * 30000, k * 30000 + 25000, f"Title {k}", "why.", 50 + k, id=k + 1, text=f"words {k}")
            for k in range(count)]


class RankingTests(unittest.TestCase):
    def test_without_a_model_the_heat_score_ranks_and_says_so(self):
        ordered, words = sf.rank_candidates(some_candidates(3))
        self.assertEqual([c.heat for c in ordered], [52, 51, 50])
        self.assertEqual(words, "Ranked by heat score: no model was asked.")

    def test_the_ranker_orders_the_best_and_names_them(self):
        ranker = Model({"ranked": [{"id": 2, "title": "The gift of giving", "why": "Opens with a question."},
                                   {"id": 99, "title": "x", "why": "unknown id"},
                                   {"id": 3, "title": "", "why": "Clear end."}]})
        ordered, words = sf.rank_candidates(some_candidates(4), ranker=ranker)
        self.assertEqual([(c.id, c.rank) for c in ordered], [(2, 1), (3, 2), (4, 0), (1, 0)])
        self.assertEqual((ordered[0].title, ordered[0].note), ("The gift of giving", "Opens with a question."))
        self.assertEqual(ordered[1].title, "Title 2", "An empty title keeps the finder's")
        self.assertEqual(words, "fake-model ranked the best 2; the others follow by heat score.")
        system, prompt = ranker.prompts[0]
        self.assertIn("Faithful meaning first", system)
        self.assertIn("Never prefer anger, controversy", system)
        self.assertIn("[2] 25 s, heat 51: words 1", prompt)

    def test_the_ranker_also_writes_the_posting_notes_caption_and_hashtags(self):
        """Study row 17: the same call asks for a caption and hashtags; a new heat order forgets them."""
        ranker = Model({"ranked": [{"id": 2, "title": "Giving", "why": "w", "caption": "  Give   and grow. ",
                                    "hashtags": ["#Giving", 7, "Zakat"]}]})
        ordered, _words = sf.rank_candidates(some_candidates(3), ranker=ranker)
        self.assertEqual((ordered[0].caption, ordered[0].hashtags), ("Give and grow.", ["#Giving", "Zakat"]))
        self.assertEqual([(c.caption, c.hashtags) for c in ordered[1:]], [("", []), ("", [])])
        self.assertIn("a caption for posting it", ranker.prompts[0][1])
        self.assertEqual([(c.caption, c.hashtags) for c in sf.heat_order(ordered)], [("", [])] * 3)

    def test_the_small_model_shortlists_for_the_larger_one(self):
        shortlister = Model({"picks": [3, 5, 5, 40]})
        ranker = Model({"ranked": [{"id": 5, "title": "Five", "why": "w"}]})
        ordered, _words = sf.rank_candidates(some_candidates(16), ranker=ranker, shortlister=shortlister)
        self.assertEqual(ordered[0].id, 5)
        rank_prompt = ranker.prompts[0][1]
        listed = [line for line in rank_prompt.splitlines() if line.startswith("[")]
        self.assertEqual(len(listed), sf.SHORTLIST_SIZE)
        self.assertTrue(listed[0].startswith("[3] ") and listed[1].startswith("[5] "), "The picks first")
        self.assertIn("Pick the 12", shortlister.prompts[0][1])

    def test_failures_keep_the_heat_order_in_words(self):
        ordered, words = sf.rank_candidates(some_candidates(3), ranker=Model({"ranked": [{"id": 77, "title": "t",
                                                                                         "why": "w"}]}))
        self.assertEqual([c.rank for c in ordered], [0, 0, 0])
        self.assertIn("could not rank them (its answer named none of the candidates); ranked by heat score", words)
        ordered, words = sf.rank_candidates(some_candidates(3), ranker=Model(ai_providers.ProviderError("busy")))
        self.assertIn("fake-model could not rank them (busy)", words)
        # A shortlister that fails: the heat score shortlists and the ranker still ranks.
        ordered, words = sf.rank_candidates(some_candidates(16), shortlister=Model(OSError("refused")),
                                            ranker=Model({"ranked": [{"id": 16, "title": "Top", "why": "w"}]}))
        self.assertEqual(ordered[0].id, 16)
        self.assertTrue(words.startswith("The model on this PC could not shortlist (refused)"), words)


class RoutingTests(unittest.TestCase):
    """R18 and X7: the Shorts ranking follows the video's Local / Paid / Mixed mode; no silent paid use."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.settings = AISettings(folder.name)
        for patcher in (mock.patch.object(self.settings, "key", side_effect=lambda p: "k" if p == "claude" else ""),
                        mock.patch.object(self.settings, "provider",
                                          side_effect=lambda task, choice=None: ("made", task, choice["provider"]))):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.settings.choose("plan", "ollama", "qwen3:4b")
        self.settings.choose("plan", "claude", "claude-opus-5-5")
        self.asked = []

    def consent(self, answer):
        def ask(provider_id):
            self.asked.append(provider_id)
            return answer
        return ask

    def test_mixed_the_local_model_shortlists_the_paid_one_ranks_within_the_budget(self):
        guarded = []
        shortlister, ranker, note = sf.ranking_providers(
            self.settings, "mixed", consent=self.consent(True),
            guard=lambda provider, choice: guarded.append(choice["provider"]) or ("guarded", provider))
        self.assertEqual(note, "")
        self.assertEqual(ranker, ("guarded", ("made", "rank", "claude")))
        self.assertEqual(shortlister, ("made", sf.SHORTLIST_TASK, "ollama"))
        self.assertEqual((self.asked, guarded), (["claude"], ["claude"]))

    def test_local_never_leaves_the_pc_and_paid_uses_one_model(self):
        shortlister, ranker, _note = sf.ranking_providers(self.settings, "local", consent=self.consent(True))
        self.assertEqual((shortlister, ranker), (None, ("made", "rank", "ollama")))
        self.assertEqual(self.asked, [], "Nothing to agree to on this PC")
        shortlister, ranker, _note = sf.ranking_providers(self.settings, "paid", consent=self.consent(True),
                                                          guard=lambda provider, choice: ("guarded", provider))
        self.assertEqual((shortlister, ranker), (None, ("guarded", ("made", "rank", "claude"))))

    def test_no_consent_or_no_budget_sends_nothing(self):
        result = sf.ranking_providers(self.settings, "paid", consent=self.consent(False), guard=lambda p, c: p)
        self.assertEqual(result[:2], (None, None))
        self.assertEqual(result[2], f"You did not allow sending the transcript to {PROVIDERS['claude'].title}, so "
                                    "no model was asked.")
        result = sf.ranking_providers(self.settings, "paid", consent=self.consent(True))
        self.assertEqual(result[:2], (None, None), "A paid model without the video's budget is never asked")
        self.settings.key.side_effect = lambda provider: ""
        self.settings.choose("plan", "ollama", "qwen3:4b")
        result = sf.ranking_providers(self.settings, "paid", consent=self.consent(True))
        self.assertEqual(result[:2], (None, None))
        self.assertIn("no paid AI is connected", result[2])


class MakeShortsTests(unittest.TestCase):
    """X2: each Short is a new 9:16 sequence from the main edit, one undo step; the main edit stays as it is."""

    def candidate(self, first, last, title="Charity"):
        start, end = first * 5000, last * 5000 + 4500
        return sf.Candidate(max(0, start - sf.HANDLE_MS), end + sf.HANDLE_MS, title, "why.", 80, first, last)

    def test_one_short_is_a_new_vertical_sequence_and_one_undo_step(self):
        editor, talk = talk_editor()
        original = clone_data(editor.project)
        depth = len(editor._undo)
        name = sf.make_short(editor, self.candidate(12, 23))
        project = editor.project
        self.assertEqual(name, "Short - Charity")
        self.assertEqual((project.sequence_name, project.sequence_names), (name, ["Sequence 1", name]))
        self.assertEqual((project.width, project.height), (1080, 1920))
        self.assertEqual(project.duration_ms, 59800)
        self.assertEqual(project.other_sequences["Sequence 1"], original.sequence_record(), "The main edit as it was")
        clip = project.clips[0]
        self.assertEqual((clip.source_id, clip.in_ms), (talk, 59850), "The original footage, from the passage")
        transform = next(effect for effect in clip.effects if effect.kind == "transform")
        self.assertGreater(transform.params["scale"], 3.0, "The picture fills the 9:16 frame")
        self.assertEqual(len(editor._undo), depth + 1)
        self.assertEqual(editor.history()[0][-1], "Make Short: Charity")
        self.assertFalse(editor.derived_build)
        editor.undo()
        self.assertEqual(editor.project, original, "One undo takes it back")

    def test_several_shorts_each_from_the_main_edit_the_last_one_open(self):
        editor, _talk = talk_editor()
        original = clone_data(editor.project)
        made, failed = sf.make_shorts(editor, [self.candidate(12, 23), self.candidate(24, 30, "Patience")])
        self.assertEqual((made, failed), (["Short - Charity", "Short - Patience"], []))
        project = editor.project
        self.assertEqual(project.sequence_name, "Short - Patience")
        self.assertEqual(project.duration_ms, 34800, "Made from the main edit, not from the first Short")
        self.assertEqual(project.other_sequences["Sequence 1"], original.sequence_record())
        self.assertEqual(editor.history()[0][-2:], ["Make Short: Charity", "Make Short: Patience"])
        editor.undo()
        self.assertEqual(editor.project.sequence_name, "Sequence 1", "Undoing one Short goes back to the main edit")
        self.assertIn("Short - Charity", editor.project.sequence_names)

    def test_a_protected_part_is_whole_in_the_short_or_absent(self):
        """Question 48 (14 November): a Short that covers part of a recitation is STRETCHED to hold all of it (was:
        not made); when that would make it too long, the recitation is left out completely and the note says why."""
        editor, _talk = talk_editor(protected=[[10000, 12000], [118000, 125000]])
        original = clone_data(editor.project)
        notes = []
        name = sf.make_short(editor, self.candidate(12, 23), notes=notes)  # 59.85-119.65 s cuts into 118-125 s.
        project = editor.project
        self.assertEqual(project.sequence_name, name)
        self.assertEqual(project.duration_ms, 125000 - 59850, "Stretched to the recitation's end")
        self.assertEqual((project.clips[0].in_ms, project.clips[0].out_ms), (59850, 125000))
        self.assertEqual(project.other_sequences["Sequence 1"], original.sequence_record(), "The main edit as it was")
        self.assertEqual(len(notes), 1)
        self.assertIn("Stretched to 1:00 to 2:05", notes[0])
        self.assertIn("to hold the whole of a protected part of talk.mp4 (1:58 to 2:05)", notes[0])
        self.assertFalse(editor.derived_build)
        editor.switch_sequence("Sequence 1")
        notes = []
        made, failed = sf.make_shorts(editor, [self.candidate(12, 23)], longest_s=60, notes=notes)
        self.assertEqual(failed, [])
        self.assertEqual(editor.project.duration_ms, 115000 - 59850,
                         "Too long to hold within 60 s: it stops at the last whole sentence before the recitation")
        self.assertIn("would make it longer than 60.3 s, so it is left out completely", notes[0])
        editor.switch_sequence("Sequence 1")
        name = sf.make_short(editor, self.candidate(12, 22))  # Both protected parts left out whole: no note.
        self.assertEqual(editor.project.sequence_name, name)
        with self.assertRaisesRegex(ValueError, "Protected parts are never cut"):
            Editor(original).extract_ranges([(9000, 13000)])  # Outside a Short's build the editor refuses as before.

    def test_a_short_inside_one_recitation_is_not_made_and_nothing_changes(self):
        editor, _talk = talk_editor(protected=[[50000, 130000]])
        original = clone_data(editor.project)
        with self.assertRaisesRegex(ValueError, "lies inside a protected part of talk.mp4"):
            sf.make_short(editor, self.candidate(12, 20), longest_s=60)
        self.assertEqual(editor.project, original, "Nothing was changed")
        self.assertFalse(editor.can_redo, "Nothing of it is left on Redo")

    def test_the_finder_holds_a_recitation_whole_or_says_why_none_shows_it(self):
        """The finder: a recitation inside a found Short is whole; one too long for any Short is named in the
        notes (the Short's note says why it is left out)."""
        editor, _talk = talk_editor(protected=[[81000, 92000]])  # From inside sentence 16 to inside sentence 18.
        inputs = sf.gather(editor.project)
        found, report = sf.find_candidates(inputs, loud_signals(inputs.duration_ms))
        self.assertTrue(any(c.start_ms <= 81000 and 92000 <= c.end_ms for c in found), "One Short holds it whole")
        self.assertFalse(any("too long to hold" in note for note in report["notes"]))
        long_one, _ = talk_editor(protected=[[20000, 150000]])
        _found, report = sf.find_candidates(sf.gather(long_one.project), loud_signals(180000))
        self.assertIn("A protected part of talk.mp4 (0:20 to 2:30) is too long to hold whole in a Short of up to "
                      "60 s, so no Short shows it.", report["notes"])
        self.assertEqual(sf.hold_whole(sf.gather(long_one.project), 30000, 60000, 90300)[:2], (None, None))


if __name__ == "__main__":
    unittest.main()
