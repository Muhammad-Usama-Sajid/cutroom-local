"""Vidu decides its own start questions (vidu_decide.py; the owner's decision 70, 17 Nov 2026): Preview or Export
from the words by rules, the model for words that may mean either, the safe default otherwise; the video's mode
from the AI chosen in the chat (no API-key AI)."""

import unittest

import vidu_decide


class FakeModel:
    def __init__(self, answer=None, error=None):
        self.answer, self.error, self.prompts = answer, error, []

    def complete_json(self, system, prompt, schema, **options):
        self.prompts.append(prompt)
        if self.error is not None:
            raise self.error
        return self.answer


class RuleTests(unittest.TestCase):
    def test_plain_words_in_english_roman_urdu_and_urdu(self):
        for words, finish in (("make a short and export it", "export"), ("render the final video", "export"),
                              ("export kar do", "export"), ("final bana do", "export"), ("ایکسپورٹ کر دو", "export"),
                              ("preview first please", "preview"), ("let me see it first", "preview"),
                              ("pehle dikha do", "preview"), ("don't export yet", "preview"),
                              ("pehle dikha do, export mat karo", "preview"), ("export mat karna", "preview"),
                              ("make it warm", ""), ("", "")):
            self.assertEqual(vidu_decide.finish_from_rules(words), finish, words)

    def test_only_words_about_finishing_need_the_model(self):
        self.assertTrue(vidu_decide.needs_model("I will post it tonight"))
        self.assertTrue(vidu_decide.needs_model("make it ready"))
        self.assertFalse(vidu_decide.needs_model("captions in Urdu, calm style"))


class ModelTests(unittest.TestCase):
    def test_the_model_s_answer_and_its_reason(self):
        model = FakeModel({"finish": "export", "why": "He wants  the file."})
        self.assertEqual(vidu_decide.ask_finish(model, "post it tonight"), ("export", "He wants the file."))
        self.assertIn("<words>post it tonight</words>", model.prompts[0])

    def test_a_failure_or_a_wrong_answer_gives_preview_with_the_reason(self):
        finish, why = vidu_decide.ask_finish(FakeModel(error=RuntimeError("busy")), "post it")
        self.assertEqual(finish, "preview")
        self.assertIn("busy", why)
        self.assertEqual(vidu_decide.ask_finish(FakeModel({"finish": "upload"}), "post it")[0], "preview")
        self.assertEqual(vidu_decide.ask_finish(FakeModel(["export"]), "post it")[0], "preview")

    def test_a_cancel_is_not_swallowed(self):
        with self.assertRaises(InterruptedError):
            vidu_decide.ask_finish(FakeModel(error=InterruptedError("Stopped.")), "post it")


class ModeTests(unittest.TestCase):
    def test_the_chat_s_ai_answers_the_video_s_mode(self):
        self.assertEqual(vidu_decide.mode_for_engine("ollama"), ("local", 0.0))
        self.assertEqual(vidu_decide.mode_for_engine("local"), ("local", 0.0))
        self.assertEqual(vidu_decide.mode_for_engine("claude_cli"), ("paid", 0.0))
        self.assertIsNone(vidu_decide.mode_for_engine("claude"), "an API-key AI never decides it")
        self.assertIsNone(vidu_decide.mode_for_engine("nothing"))


if __name__ == "__main__":
    unittest.main()
