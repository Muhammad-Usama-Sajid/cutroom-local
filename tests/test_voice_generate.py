"""voice_generate: Generate Voice-over (the Gemini one-key pack, deep research report 07, rank 22). The Quran refusal
(exact, other spelling, a long part; ordinary sentences naming Allah pass), the refusal of anyone's voice, the cost
estimate, Local and over-budget refusals, the WAV with its provenance placed in one undo, the cache, the AI-made
label seeing the voice, Gemini's TTS request (no network: ai_providers._request is replaced) and the registrations.
"""

from __future__ import annotations

import base64
import importlib.util
import os
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import ai_budget  # noqa: E402
import ai_providers  # noqa: E402
import command_catalog  # noqa: E402
import command_layer  # noqa: E402
import model_catalog  # noqa: E402
import quran_text  # noqa: E402
import voice_generate as vg  # noqa: E402

command_catalog.install_commands()

# Modern spelling, no marks: Al-Baqarah 2:3 and the first ten words of Ayat al-Kursi (2:255).
MODERN_2_3 = ("الذين يؤمنون بالغيب "
              "ويقيمون الصلاة "
              "ومما رزقناهم ينفقون")
KURSI_PART = ("الله لا إله إلا هو "
              "الحي القيوم لا تأخذه "
              "سنة ولا نوم")
# "Allah ta'ala is very merciful and we must thank Him" / "Alhamdulillah, today we will pray, Insha'Allah".
URDU_ALLAH = ("اللہ تعالی بہت مہربان "
              "ہے اور ہمیں اس کا شکر "
              "ادا کرنا چاہیے۔")
URDU_ALHAMDULILLAH = ("الحمد لله آج ہم نماز "
                      "پڑھیں گے ان شاء اللہ")
ADHAN_SOUND = "اذان کی آواز شہر میں گونجی"
TTS_MODEL = "gemini-3.8-flash-tts"
TODAY = "2026-11-13"


def load_checks():
    full = "cutroom_extension_publishing.checks"
    if full in sys.modules:
        return sys.modules[full]
    path = Path(__file__).resolve().parents[1] / "extensions" / "publishing" / "checks.py"
    spec = importlib.util.spec_from_file_location(full, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


class PaidSpeaker(vg.FakeSpeaker):
    """The test tone under a paid model's name, reporting Gemini-like token counts."""
    model = TTS_MODEL
    provider_id = "gemini"

    def __init__(self, usage=None):
        super().__init__()
        self.usage = usage

    def speak(self, text, voice):
        result = super().speak(text, voice)
        self.last_usage = self.usage
        return result


class Settings:
    def __init__(self, keys=None):
        self.keys = keys or {}

    def key(self, provider):
        return self.keys.get(provider, "")


class Temporary(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="cutroom-voice-test-"))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)


class QuranRefusalTests(unittest.TestCase):
    def assertRefused(self, script):
        with self.assertRaises(vg.VoiceRefused) as caught:
            vg.check_request(script, "ar", "Charon")
        self.assertIn(vg.QURAN_REFUSAL, str(caught.exception))
        return str(caught.exception)

    def test_an_exact_verse_is_refused(self):
        verse = quran_text.load().verse(2, 3)
        words = self.assertRefused(verse)
        self.assertIn("2:3", words)
        self.assertIn("Nothing was sent", words)
        self.assertRefused(quran_text.load().verse(112, 1) + " " + quran_text.load().verse(112, 2))

    def test_other_spelling_and_no_marks_are_refused(self):
        self.assertRefused(MODERN_2_3)
        # Changed by the owner's decision 41 (14 November): verse 1:2 ("Alhamdu lillahi rabbil alamin") was refused
        # here as a short whole verse; the machine voice may now say it (and Bismillah, 1:1).
        self.assertEqual(vg.check_request(quran_text.load().verse(1, 2), "ar", "Charon"),
                         quran_text.load().verse(1, 2))

    def test_a_long_part_of_a_verse_is_refused_inside_urdu(self):
        self.assertRefused(f"آج ہم پڑھیں گے: {KURSI_PART} ۔")
        found = vg.quran_passages(KURSI_PART)
        self.assertEqual((found[0]["sura"], found[0]["first"]), (2, 255))

    def test_ordinary_sentences_naming_allah_pass(self):
        for script in (URDU_ALLAH, URDU_ALHAMDULILLAH, "Allah is the Most Merciful; praise be to Allah.",
                       "لا إله إلا الله", ADHAN_SOUND):
            with self.subTest(script=script):
                self.assertEqual(vg.check_request(script, "ur", "Charon"), script)
                self.assertEqual(vg.quran_passages(script), [])


class AllowedVersesTests(unittest.TestCase):
    """The owner's decision 41: Bismillah (1:1) and "Alhamdulillahi rabbil alamin" (1:2) may be said; no other
    verse."""

    def passes(self, script):
        self.assertEqual(vg.check_request(script, "ar", "Charon"), script)
        self.assertEqual(vg.quran_passages(script), [])

    def test_the_list(self):
        self.assertEqual(vg.ALLOWED_VERSES, ((1, 1), (1, 2)))

    def test_bismillah_passes(self):
        self.passes(quran_text.load().verse(1, 1))
        self.passes("بسم الله الرحمن الرحيم")

    def test_bismillah_and_alhamdulillah_together_pass(self):
        quran = quran_text.load()
        self.passes(quran.verse(1, 1) + " " + quran.verse(1, 2))
        self.passes("بسم الله الرحمن الرحيم الحمد لله رب العالمين")

    def test_bismillah_inside_an_urdu_sentence_passes(self):
        # "We begin with Bismillah ir-Rahman ir-Rahim and then we will read the talk."
        self.passes("ہم بسم اللہ الرحمن الرحیم "
                    "سے شروع کرتے ہیں اور پھر بیان پڑھیں گے")
        self.passes("آج کا بیان: بسم الله الرحمن الرحيم الحمد لله رب العالمين، "
                    "اب ہم صبر کی بات کریں گے")

    def test_al_fatiha_in_full_is_refused(self):
        quran = quran_text.load()
        script = " ".join(quran.verse(1, verse) for verse in range(1, 8))
        with self.assertRaises(vg.VoiceRefused) as caught:
            vg.check_request(script, "ar", "Charon")
        self.assertIn(vg.QURAN_REFUSAL, str(caught.exception))
        found = vg.quran_passages(script)
        self.assertEqual((found[0]["sura"], found[0]["last"]), (1, 7))
        self.assertGreaterEqual(found[0]["first"], 3)

    def test_verse_1_3_onwards_after_the_allowed_ones_is_refused(self):
        quran = quran_text.load()
        with self.assertRaises(vg.VoiceRefused):
            vg.check_request(" ".join(quran.verse(1, verse) for verse in (2, 3, 4)), "ar", "Charon")

    def test_the_verse_holding_bismillah_is_still_refused(self):
        with self.assertRaises(vg.VoiceRefused) as caught:
            vg.check_request(quran_text.load().verse(27, 30), "ar", "Charon")
        self.assertIn("27:30", str(caught.exception))

    def test_bismillah_before_another_verse_still_refuses_that_verse(self):
        quran = quran_text.load()
        with self.assertRaises(vg.VoiceRefused) as caught:
            vg.check_request(quran.verse(1, 1) + " " + quran.verse(2, 3), "ar", "Charon")
        self.assertIn("2:3", str(caught.exception))


class ImitationTests(unittest.TestCase):
    def test_a_named_voice_is_refused(self):
        for voice in ("Tariq Jameel", "Mufti Menk", "my clone"):
            with self.subTest(voice=voice), self.assertRaises(vg.VoiceRefused) as caught:
                vg.check_request("Patience is half of faith.", "en", voice)
            self.assertIn("never makes a voice that imitates a person", str(caught.exception))

    def test_a_script_asking_for_someones_voice_is_refused(self):
        for script in ("Read this in the voice of Mufti Menk: patience is half of faith.",
                       "Say it in Tariq Jameel's voice: welcome.", "Imitate the sheikh and read: welcome.",
                       "Clone my teacher's voice for this line.", "Isay Maulana sahab ki awaz mein parho.",
                       "مولانا کی آواز میں "
                       "پڑھو"):
            with self.subTest(script=script), self.assertRaises(vg.VoiceRefused):
                vg.check_request(script, "en", "Charon")

    def test_ordinary_words_about_sound_pass(self):
        for script in ("It may sound like a small thing, but patience changes a life.",
                       "The voice of the adhan rose over the city.", ADHAN_SOUND):
            with self.subTest(script=script):
                vg.check_request(script, "en", "Kore")


class EstimateTests(unittest.TestCase):
    def test_characters_times_the_dated_unit_price(self):
        script = "a" * 1400  # 100 s of usual speech, 175 s slow.
        guess = vg.estimate(script, TTS_MODEL, when=TODAY)
        hour = model_catalog.price(TTS_MODEL, "audio_hour", TODAY, "gemini")
        text_in = ai_budget.count_tokens(script) * model_catalog.price(TTS_MODEL, "input", TODAY, "gemini") / 1e6
        self.assertAlmostEqual(guess.likely_usd, hour * 100 / 3600 + text_in, places=9)
        self.assertAlmostEqual(guess.most_usd, hour * 175 / 3600 + text_in, places=9)
        self.assertEqual((guess.provider, guess.model, guess.task, guess.unit), ("gemini", TTS_MODEL, "voice",
                                                                                  "audio_hour"))
        later = vg.estimate(script, TTS_MODEL, when="2027-01-02")
        self.assertGreater(later.likely_usd, guess.likely_usd * 1.9)  # Doubles on 1 January 2027.
        self.assertIn("characters", vg.estimate_words(script, TTS_MODEL, when=TODAY))

    def test_a_retired_voice_model_uses_its_replacement(self):
        model, words = vg.model_for("gemini-2.5-flash-preview-tts", when="2026-12-01")
        self.assertEqual(model, TTS_MODEL)
        self.assertIn("stopped working", words)
        with self.assertRaises(vg.VoiceRefused):
            vg.model_for("gemini-3.8-flash", when=TODAY)  # Not a voice.


class EngineTests(Temporary):
    def ledger(self, budget):
        ledger = ai_budget.VideoLedger(self.folder / "data")
        ledger.set_mode("video", "paid", budget)
        return ledger, ai_budget.Guard(ledger, "video", ask=None)

    def test_local_mode_and_no_key_send_nothing(self):
        engine, words = vg.engine_for_video(Settings({"gemini": "AIza-test"}), "local", guard=object())
        self.assertIsNone(engine)
        self.assertEqual(words, vg.LOCAL_REFUSAL)
        engine, words = vg.engine_for_video(Settings(), "paid", guard=object())
        self.assertIsNone(engine)
        self.assertEqual(words, vg.NO_KEY)
        engine, words = vg.engine_for_video(Settings({"gemini": "AIza-test"}), "mixed", guard=None)
        self.assertIsNone(engine)
        engine, words = vg.engine_for_video(Settings({"gemini": "AIza-test"}), "mixed", guard=object())
        self.assertIsInstance(engine.speaker, vg.GeminiSpeaker)
        self.assertEqual(engine.model, TTS_MODEL)

    def test_over_budget_is_refused_before_anything_is_sent(self):
        ledger, guard = self.ledger(0.0)
        speaker = PaidSpeaker()
        engine = vg.VoiceEngine(speaker, guard)
        with self.assertRaises(ai_budget.BudgetStop):
            engine.make("Patience is half of faith. " * 20, "en", "Charon", "", self.folder / "voice")
        self.assertEqual(speaker.calls, 0)
        self.assertFalse((self.folder / "voice").exists())
        self.assertEqual(ledger.read("video")["spent_usd"], 0.0)

    def test_within_budget_it_is_recorded_once_and_cached(self):
        ledger, guard = self.ledger(1.0)
        speaker = PaidSpeaker(usage={"input": 20, "output": 2500})
        engine = vg.VoiceEngine(speaker, guard)
        made = engine.make("Patience is half of faith.", "en", "Charon", "calm", self.folder / "voice")
        self.assertFalse(made["cached"])
        self.assertTrue(speaker.last_text.startswith(vg.STYLES["calm"]))
        expected = ai_budget.cost("gemini", TTS_MODEL, 20, 2500)
        self.assertAlmostEqual(ledger.read("video")["spent_usd"], expected, places=6)
        self.assertAlmostEqual(made["usd"], expected, places=6)
        again = engine.make("Patience is half of faith.", "en", "Charon", "calm", self.folder / "voice")
        self.assertTrue(again["cached"])
        self.assertEqual((speaker.calls, again["usd"]), (1, 0.0))
        self.assertEqual(len(ledger.read("video")["requests"]), 1)

    def test_a_quran_script_never_reaches_the_speaker(self):
        _ledger, guard = self.ledger(1.0)
        speaker = PaidSpeaker()
        with self.assertRaises(vg.VoiceRefused):
            vg.VoiceEngine(speaker, guard).make(MODERN_2_3, "ar", "Charon", "", self.folder / "voice")
        self.assertEqual(speaker.calls, 0)


class GeminiRequestTests(unittest.TestCase):
    def test_the_tts_request_and_answer(self):
        pcm = struct.pack("<4h", 0, 100, -100, 0)
        answer = {"candidates": [{"content": {"parts": [{"inlineData": {
            "mimeType": "audio/L16;codec=pcm;rate=24000", "data": base64.b64encode(pcm).decode("ascii")}}]}}],
            "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 100}}
        provider = ai_providers.make("gemini", model=TTS_MODEL, key="AIza-test-key")
        with mock.patch.object(ai_providers, "_request", return_value=answer) as request:
            speaker = vg.GeminiSpeaker(provider)
            got, rate = speaker.speak("Welcome.", "Kore")
        self.assertEqual((got, rate), (pcm, 24000))
        self.assertEqual(speaker.last_usage, {"input": 12, "output": 100})
        url = request.call_args.args[0]
        body = request.call_args.kwargs["body"]
        self.assertTrue(url.endswith(f"/models/{TTS_MODEL}:generateContent"))
        self.assertEqual(body["generationConfig"]["responseModalities"], ["AUDIO"])
        self.assertEqual(body["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"],
                         "Kore")
        self.assertEqual(request.call_args.kwargs["headers"], {"x-goog-api-key": "AIza-test-key"})

    def test_no_sound_in_the_answer_is_a_plain_error(self):
        provider = ai_providers.make("gemini", model=TTS_MODEL, key="AIza-test-key")
        with mock.patch.object(ai_providers, "_request", return_value={"candidates": []}):
            with self.assertRaisesRegex(ai_providers.ProviderError, "no voice"):
                provider.speak("Welcome.", "Kore")


class CommandTests(Temporary):
    def editor(self):
        import command_fixtures
        editor, _refs = command_fixtures.basic()
        editor.voice_folder = self.folder / "Cutroom Voice"
        return editor

    def test_the_wav_is_placed_in_one_undo_with_its_provenance(self):
        from project import clone_data
        editor = self.editor()
        before = clone_data(editor.project)
        steps = len(editor._undo)
        result = command_layer.run(editor, "audio.generate_voice", {
            "script": "Patience is half of faith.", "language": "en", "voice": "Charon", "start_ms": 3000,
            "engine": "fake"})
        self.assertEqual(len(editor._undo), steps + 1)
        clip = editor.project.clip(result["clip_id"])
        track = editor.project.track(result["track_id"])
        source = editor.project.source(result["source_id"])
        self.assertEqual((track.kind, track.name, clip.start_ms), ("Audio", vg.TRACK_NAME, 3000))
        self.assertEqual((source.media_type, source.has_audio, source.has_video), ("Audio", True, False))
        self.assertEqual(clip.duration_ms, source.duration_ms)
        self.assertTrue(source.name.startswith("Voice-over (AI, English)"))
        provenance = vg.read_provenance(source.path)
        self.assertTrue(provenance["synthetic"])
        self.assertEqual(provenance["kind"], "synthetic voice")
        self.assertEqual((provenance["model"], provenance["voice"]), (vg.FAKE_MODEL, "Charon"))
        self.assertRegex(provenance["date"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertTrue(vg.is_synthetic(source.path))
        self.assertTrue(Path(source.path).resolve().is_relative_to(self.folder.resolve()))
        import wave
        with wave.open(source.path, "rb") as handle:  # Still a plain WAV for every reader.
            self.assertEqual((handle.getnchannels(), handle.getsampwidth(), handle.getframerate()), (1, 2, 24000))
        editor.undo()
        self.assertEqual(editor.project, before)

    def test_a_second_voice_at_the_same_time_gets_its_own_track(self):
        editor = self.editor()
        first = editor.generate_voice("Patience is half of faith.", "en", engine="fake")
        second = editor.generate_voice("Gratitude keeps the heart soft.", "en", engine="fake")
        self.assertNotEqual(first["track_id"], second["track_id"])
        self.assertEqual(editor.project.track(second["track_id"]).name, f"{vg.TRACK_NAME} 2")
        third = editor.generate_voice("Patience is half of faith.", "en", engine="fake", start_ms=20000)
        self.assertEqual(third["track_id"], first["track_id"])
        self.assertEqual(third["source_id"], first["source_id"])  # The same file: one Media Bin item.
        self.assertTrue(third["cached"])

    def test_refusals_change_nothing(self):
        editor = self.editor()
        revision = editor.revision
        for args, words in (({"script": MODERN_2_3, "language": "ar", "engine": "fake"}, vg.QURAN_REFUSAL),
                            ({"script": "Say it in the voice of Mufti Menk.", "engine": "fake"}, "imitates"),
                            ({"script": "Welcome."}, "No voice is ready")):
            with self.subTest(args=args), self.assertRaises(ValueError) as caught:
                command_layer.run(editor, "audio.generate_voice", args)
            self.assertIn(words, str(caught.exception))
        with self.assertRaisesRegex(ValueError, "imitates|must be one of"):
            command_layer.run(editor, "audio.generate_voice", {"script": "Welcome.", "voice": "Mufti Menk",
                                                               "engine": "fake"})
        self.assertEqual(editor.revision, revision)
        self.assertFalse(any(self.folder.rglob("*.wav")))

    def test_the_ai_label_check_sees_the_voice(self):
        checks = load_checks()
        editor = self.editor()
        result = editor.generate_voice("Patience is half of faith.", "en", engine="fake")
        facts = checks.facts_of(editor.project)
        found = vg.synthetic_sources(facts)
        self.assertEqual([source["id"] for source in found], [result["source_id"]])
        self.assertEqual(vg.synthetic_sources(checks.facts_of(self.editor().project)), [])


class RegistrationTests(unittest.TestCase):
    def test_owner_only_and_catalogued(self):
        import auto_plan
        self.assertIn("audio.generate_voice", auto_plan.NOT_FOR_MODELS)
        spec = command_layer.get("audio.generate_voice")
        self.assertEqual(spec.example["args"]["engine"], "fake")
        entry = next(item for item in command_catalog.ENTRIES if item["id"] == "audio.generate_voice")
        self.assertEqual(tuple(entry["ranges"]["voice"]["choices"]), vg.VOICE_NAMES)
        self.assertEqual(tuple(entry["ranges"]["style"]["choices"]), tuple(vg.STYLES))
        self.assertEqual(tuple(entry["ranges"]["language"]["choices"]), tuple(vg.LANGUAGES))
        mcp = (Path(__file__).resolve().parents[1] / "docs" / "MCP.md").read_text(encoding="utf-8")
        self.assertIn("`audio.generate_voice`", mcp)
        from ui_command_catalog import UI_COMMANDS
        self.assertIn("generate_voice_over", UI_COMMANDS)

    def test_the_gemini_row_lists_the_voice_over(self):
        import connections
        gemini = connections.service("gemini")
        names = " ".join(feature.name for feature in gemini.features)
        self.assertIn("Voice-over", names)
        self.assertIn("Caption translation", names)
        self.assertNotIn("whole video", names.lower())  # Not built: never listed.
        self.assertEqual(connections.check_registry(), [])


class DialogTests(unittest.TestCase):
    def test_generate_stays_off_for_a_quran_script(self):
        from PySide6.QtWidgets import QApplication
        from voice_dialog import VoiceOverDialog
        _app = QApplication.instance() or QApplication([])
        dialog = VoiceOverDialog(model=TTS_MODEL)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.generate_button.isEnabled())  # Empty script.
        dialog.script.setPlainText("Patience is half of faith.")
        self.assertEqual(dialog.refresh(), "")
        self.assertTrue(dialog.generate_button.isEnabled())
        self.assertIn("$", dialog.estimate.text())
        dialog.script.setPlainText(MODERN_2_3)
        self.assertIn(vg.QURAN_REFUSAL, dialog.refresh())
        self.assertFalse(dialog.generate_button.isEnabled())
        self.assertEqual(dialog.values()["voice"], vg.DEFAULT_VOICE)


if __name__ == "__main__":
    unittest.main()
