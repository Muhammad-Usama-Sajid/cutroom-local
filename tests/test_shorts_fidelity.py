"""A Short keeps the speaker's meaning (plan v2 B5, section 6.4 row 2; the owner's decision R17): the critic's story
and fidelity checks - a Short never ends in the middle of a sentence, never drops a "not" / "except" / "but" next
to the words it keeps, keeps a quotation or verse with who said it - each finding naming its time range and the
reason in plain words; the validator sends a step that breaks one back to the model; the team routes them to the
Editor; the Daily Short's task puts faithfulness before the hook; and the Shorts rubric skill (with its Bayan
variant) is valid in the existing skill format."""

import json
import os
from pathlib import Path
import re
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import agent_runtime
import auto_plan
import rules_engine
import skills
from agent_runtime import Context
from project import Editor, Project, Source
from rules_engine import Rule, RuleStore, STARTER
from vidu_memory import MemoryStore

REPO = Path(__file__).resolve().parents[1]
RANGE = re.compile(r"[Ff]rom (\d\d:\d\d\.\d\d) to (\d\d:\d\d\.\d\d)")


def words_of(*sentences, start: int = 0, word_ms: int = 300, gap_ms: int = 100, pause_ms: int = 900):
    """[start, end, word] for each word: a word every word_ms + gap_ms, a pause after each sentence."""
    result, at = [], start
    for sentence in sentences:
        for word in sentence.split():
            result.append([at, at + word_ms, word])
            at += word_ms + gap_ms
        at += pause_ms - gap_ms
    return result


def short_project(words, *, vertical: bool = True):
    """(editor, talk id): an empty sequence (vertical 1080 x 1920 at 30 fps unless said) and a 60 s talk with
    ``words`` on its source."""
    editor = Editor(Project.new("Short"))
    if vertical:
        editor.set_sequence_settings(width=1080, height=1920, fps=30)
    else:
        editor.set_sequence_settings(width=1920, height=1080, fps=30)
    talk = Source("src-talk", "C:/cutroom-fixture/talk.mp4", "talk.mp4", "Video", 60000, True, True,
                  width=1920, height=1080, fps=30.0)
    talk.transcript_words = [list(item) for item in words]
    return editor, editor.add_source(talk)


def rule_for(check: str) -> Rule:
    return Rule.from_dict(next(item for item in STARTER if item["action"].get("check") == check))


def found(project, check: str):
    return rules_engine.findings(project, [rule_for(check)], {})


def word_end(words, text: str) -> int:
    return next(item[1] for item in words if item[2] == text)


def word_start(words, text: str) -> int:
    return next(item[0] for item in words if item[2] == text)


PATIENCE = ("Patience is the key to every door.", "The reward of patience is paradise for those who wait.")
NOT_ANGRY = ("Listen to this advice.", "Do not pray when you are angry.")
EXCEPT = ("Everyone will be forgiven except those who refuse to repent.",)
QUOTE = [[0, 300, "Allah"], [400, 800, "says:"], [1200, 1700, "إِنَّ"], [1800, 2200, "اللَّهَ"],
         [2300, 2700, "مَعَ"], [2800, 3500, "الصَّابِرِينَ"], [4400, 4700, "So"], [4800, 5100, "be"],
         [5200, 5800, "patient."]]


class StarterRuleTests(unittest.TestCase):
    def test_the_three_rules_are_shorts_limits_that_tell_the_model_and_skip_landscape_videos(self):
        checks = {"short_ending": "starter.shorts.whole_sentences", "meaning_cut": "starter.shorts.meaning",
                  "citation_whole": "starter.shorts.citations"}
        for check, ident in checks.items():
            rule = rule_for(check)
            with self.subTest(check=check):
                self.assertEqual((rule.id, rule.kind, rule.condition), (ident, "limit", {"aspect": "vertical"}))
                self.assertIn(rule.kind, rules_engine.STEP_KINDS, "The validator judges every step by it")
                rules_engine.validate_rule(rule)
        with tempfile.TemporaryDirectory(prefix="cutroom-shorts-rules-") as folder:
            store = RuleStore(Path(folder) / "vidu")
            vertical = {rule.id for rule in store.effective(goal="daily_short", aspect="vertical")}
            landscape = {rule.id for rule in store.effective(goal="clean_talk", aspect="landscape")}
            text = rules_engine.prompt_text(store.effective(goal="daily_short", aspect="vertical"))
        self.assertTrue(set(checks.values()) <= vertical)
        self.assertFalse(set(checks.values()) & landscape, "A talk's own clean-up is not judged as a Short")
        self.assertIn("[starter.shorts.meaning] Cuts keep the meaning", text)

    def test_the_daily_short_puts_faithfulness_before_the_hook_and_never_chooses_anger(self):
        task = auto_plan.GOALS["daily_short"][1]
        self.assertLess(task.index("Faithfulness comes first"), task.index("hook"))
        self.assertIn("never end in the middle of one", task)
        self.assertIn("Never choose a passage for anger or controversy.", task)

    def test_the_editor_gets_these_findings_back_in_a_team(self):
        for check in ("short_ending", "meaning_cut", "citation_whole"):
            self.assertIn(check, agent_runtime.ROLES["editor"].checks)
            rule = rule_for(check)
            finding = rules_engine.Finding(rule.id, "k", "text")
            self.assertEqual(agent_runtime._finding_roles(finding, {rule.id: rule}, ["captions", "editor"], []),
                             ["editor"])


class EndingTests(unittest.TestCase):
    def test_a_short_ending_in_the_middle_of_a_sentence_is_found_with_its_range_and_reason(self):
        words = words_of(*PATIENCE)
        editor, talk = short_project(words)
        self.assertEqual(words[11][2], "is")
        out = words[11][1] + 50  # After "The reward of patience is".
        editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=out)
        result = found(editor.project, "short_ending")
        self.assertEqual(len(result), 1)
        finding = result[0]
        self.assertIn("the Short ends in the middle of a sentence", finding.text)
        self.assertIn("'The reward of patience is'", finding.text)
        self.assertIn("s later in the recording", finding.text)
        start, end = RANGE.search(finding.text).groups()
        self.assertEqual((start, end), (rules_engine._clock(words[7][0]), rules_engine._clock(out)),
                         "The range: from the sentence's first word to the Short's end")
        self.assertEqual((finding.at_ms, finding.end_ms), (words[7][0], out))

    def test_a_whole_sentence_a_full_stop_or_a_long_pause_ends_a_short_well(self):
        words = words_of(*PATIENCE)
        editor, talk = short_project(words)
        editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=word_end(words, "door.") + 200)
        self.assertEqual(found(editor.project, "short_ending"), [], "Ends after 'door.'")
        unpunctuated = [[start, end, text.rstrip(".")] for start, end, text in words]
        editor, talk = short_project(unpunctuated)
        editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=word_end(unpunctuated, "door") + 200)
        self.assertEqual(found(editor.project, "short_ending"), [],
                         "No full stops (common in Urdu transcripts): the 0.9 s pause ends the sentence")
        landscape, talk = short_project(words, vertical=False)
        landscape.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=words[11][1] + 50)
        self.assertEqual(found(landscape.project, "short_ending"), [], "Only a Short (a vertical sequence)")

    def test_an_end_inside_a_word_is_mid_sentence_too(self):
        words = words_of(*PATIENCE)
        editor, talk = short_project(words)
        editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=words[9][0] + 150)  # Inside "of".
        self.assertEqual(len(found(editor.project, "short_ending")), 1)


class MeaningTests(unittest.TestCase):
    def test_a_cut_that_removes_not_right_before_the_kept_words_is_flagged(self):
        words = words_of(*NOT_ANGRY)
        editor, talk = short_project(words)
        first = editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=word_end(words, "advice.") + 150)
        kept_from = word_start(words, "pray") - 100  # "Do not" is cut away.
        editor.add_clip(talk, "v1", start_ms=editor.project.clip(first).end_ms, in_ms=kept_from,
                        duration_ms=word_end(words, "angry.") + 300 - kept_from)
        result = found(editor.project, "meaning_cut")
        self.assertEqual(len(result), 1)
        text = result[0].text
        self.assertIn("removes 'not' right before the kept words 'pray when you are angry.'", text)
        self.assertIn("the opposite of what the speaker meant", text)
        start, _end = RANGE.search(text).groups()
        self.assertEqual(start, rules_engine._clock(editor.project.clip(first).end_ms))
        self.assertGreater(result[0].end_ms, result[0].at_ms)

    def test_a_cut_that_drops_except_right_after_the_kept_words_is_flagged(self):
        words = words_of(*EXCEPT)
        editor, talk = short_project(words)
        editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=word_end(words, "forgiven") + 50)
        editor.add_clip(talk, "v1", start_ms=2000, in_ms=word_end(words, "repent.") + 200, duration_ms=3000)
        result = found(editor.project, "meaning_cut")
        self.assertEqual(len(result), 1)
        self.assertIn("removes 'except' right after the kept words 'Everyone will be forgiven'", result[0].text)
        self.assertIn("says more than the speaker meant", result[0].text)

    def test_a_new_sentence_starting_with_but_and_a_clean_sentence_cut_are_not_flagged(self):
        words = words_of("Fasting is hard.", "But the reward is great.", "Not everyone knows it.")
        editor, talk = short_project(words)
        first = editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=word_end(words, "hard.") + 150)
        start = word_start(words, "Not") - 150  # "But the reward is great." is cut out whole.
        editor.add_clip(talk, "v1", start_ms=editor.project.clip(first).end_ms, in_ms=start, duration_ms=3000)
        self.assertEqual(found(editor.project, "meaning_cut"), [],
                         "The removed 'But' starts its own sentence, and the kept 'Not' is kept")

    def test_urdu_negations_are_read_too(self):
        words = [[0, 300, "نماز"], [400, 700, "غصے"], [800, 1100, "میں"], [1200, 1500, "نہیں"],
                 [1600, 1900, "پڑھو"], [2000, 2300, "بھائی"]]
        editor, talk = short_project(words)
        editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=1150)
        editor.add_clip(talk, "v1", start_ms=1150, in_ms=1550, duration_ms=1000)
        result = found(editor.project, "meaning_cut")
        self.assertEqual(len(result), 1)
        self.assertIn("removes 'نہیں'", result[0].text)


class CitationTests(unittest.TestCase):
    def test_a_quotation_kept_without_its_citation_is_flagged(self):
        editor, talk = short_project(QUOTE)
        editor.add_clip(talk, "v1", start_ms=0, in_ms=1000, duration_ms=5000)  # "Allah says:" is cut away.
        result = found(editor.project, "citation_whole")
        self.assertEqual(len(result), 1)
        self.assertIn("the quotation is kept without its citation ('Allah says:')", result[0].text)
        self.assertEqual(RANGE.search(result[0].text).groups(), ("00:00.20", "00:02.50"))

    def test_a_citation_kept_without_its_quotation_is_flagged_and_the_whole_passage_is_fine(self):
        editor, talk = short_project(QUOTE)
        editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=1000)
        editor.add_clip(talk, "v1", start_ms=1000, in_ms=4300, duration_ms=1600)  # The verse is cut out.
        result = found(editor.project, "citation_whole")
        self.assertEqual(len(result), 1)
        self.assertIn("the citation ('Allah says:') is kept but the quotation it introduces is cut out",
                      result[0].text)
        whole, talk = short_project(QUOTE)
        whole.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=6000)
        self.assertEqual(found(whole.project, "citation_whole"), [])
        without, talk = short_project(QUOTE)
        without.add_clip(talk, "v1", start_ms=0, in_ms=4300, duration_ms=1600)
        self.assertEqual(found(without.project, "citation_whole"), [], "Both left out together: fine")

    def test_a_verse_cut_in_the_middle_names_what_is_left_of_it(self):
        editor, talk = short_project(QUOTE)
        editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=2000)  # The verse (1.2-3.5 s) cut at 2 s.
        result = found(editor.project, "quote_cut")
        self.assertEqual(len(result), 1)
        self.assertIn("A cut at 00:02.00 falls inside an Arabic quotation", result[0].text)
        self.assertIn("(only 00:01.20 to 00:02.00 of it is left here): keep it whole.", result[0].text)


def step(cmd, args, reason="because", confidence=0.8):
    return {"cmd": cmd, "args_json": json.dumps(args), "reason": reason, "confidence": confidence}


class ScriptedModel:
    id, model = "scripted", "test"

    def __init__(self, *answers):
        self.answers, self.prompts = list(answers), []

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600):
        self.prompts.append(prompt)
        return self.answers.pop(0)


class CriticTests(unittest.TestCase):
    """The rules in the validator and the critic of a Daily Short run (agent_runtime.run)."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-shorts-")
        data = Path(self.temporary.name)
        self.rules = RuleStore(data / "vidu").effective(goal="daily_short", aspect="vertical")
        self.memory = MemoryStore(data / "vidu")
        self.words = words_of(*NOT_ANGRY, "Anger takes away the reward of the prayer.")
        self.editor, talk = short_project(self.words, vertical=False)  # The Daily Short makes it vertical.
        self.editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=20000)

    def tearDown(self):
        self.temporary.cleanup()

    def context(self) -> Context:
        return Context(rules=self.rules, memories=[], memory_store=self.memory, placeholders={}, known=None,
                       speech_maps=lambda _source: None)

    def test_a_step_that_drops_not_goes_back_to_the_model_with_the_reason(self):
        do = word_start(self.words, "Do") - 50
        pray = word_start(self.words, "pray") - 50
        tail = (word_end(self.words, "prayer.") + 300, 20000)
        bad = step("timeline.extract_many", {"ranges": [[do, pray], list(tail)]}, "cut the slow start")
        good = step("timeline.extract_many", {"ranges": [list(tail)]}, "end after the lesson")
        model = ScriptedModel({"summary": "a", "steps": [bad]}, {"summary": "b", "steps": [good]})
        plan, trace = agent_runtime.run(model, self.editor.project, "daily_short", self.context())
        self.assertEqual((trace.rounds, plan.steps[0].error), (1, ""))
        self.assertIn("breaks the rule 'Cuts keep the meaning'", model.prompts[1])
        self.assertIn("removes 'not' right before the kept words", model.prompts[1])
        self.assertIn("Faithfulness comes first", model.prompts[0])

    def test_a_short_cut_off_mid_sentence_is_sent_back_and_named_in_the_trace(self):
        middle = word_end(self.words, "you") + 60  # "Do not pray when you | are angry."
        bad = step("timeline.extract_many", {"ranges": [[middle, 20000]]}, "keep it short")
        model = ScriptedModel({"summary": "a", "steps": [bad]})
        plan, trace = agent_runtime.run(model, self.editor.project, "daily_short", self.context(),
                                        limits=agent_runtime.Limits(fix_rounds=0))
        self.assertIn("breaks the rule 'A Short ends on a whole sentence'", plan.steps[0].error)
        self.assertIn("the Short ends in the middle of a sentence", plan.steps[0].error)
        self.assertEqual(trace.outcome, "limit:fix rounds")


class RubricSkillTests(unittest.TestCase):
    def test_the_shorts_rubric_is_a_valid_skill_with_a_bayan_variant_for_the_daily_short(self):
        folder = REPO / "skills" / "shorts-rubric"
        self.assertEqual(skills.problems(folder), [])
        skill = skills.read_skill(folder)
        self.assertEqual((skill.id, skill.goals), ("shorts-rubric", ("daily_short",)))
        for heading in ("## When to use", "## Instructions", "## Do", "## Don't", "## Bayan variant"):
            self.assertIn(heading, skill.text)
        self.assertIn("anger", skill.text)
        self.assertLess(skill.text.index("Faithful first"), skill.text.index("Then the hook"))
        self.assertLessEqual(len(skill.text), 3500, "Small enough to load beside another skill on a laptop")
        self.assertTrue({"clip.speed", "clip.speed_ramp"} <= set(skill.avoid))


if __name__ == "__main__":
    unittest.main()
