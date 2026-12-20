"""Caption translation (caption_translate.py; Phase E rank 8): a new caption track named after the language, the
captions' times kept, two lines of 42, Quran verses never machine-translated, the glossary, honorifics and Arabic
quotations kept, ONE undo; the paid path refused plainly without a key, consent or budget. No network: the fake
engine and fake providers stand in for every model."""

import os
import tempfile
import unittest

os.environ.setdefault("CUTROOM_CHECK_UNDO", "1")

import ai_budget
from ai_budget import Guard, GuardedProvider, VideoLedger
from ai_providers import AISettings
import caption_translate
from caption_translate import (
    LINE_LIMIT, NEEDS_ENGINE, NO_LOCAL, NO_PAID, FakeEngine, ProviderEngine, arabic_spans, engine_for_video, fits,
    load_glossary, prefer, protect, restore, two_lines,
)
import command_catalog
import command_layer
from command_fixtures import basic
import motion_templates
from project import clone_data
from project_validator import check
import quran_captions
from quran_captions import TRANSLATION_TRACK, VERSE_TRACK
import quran_text
import subtitles

command_catalog.install_commands()
QURAN = quran_text.load()
GLOSSARY = load_glossary()
QUOTE = "إِنَّمَا الْأَعْمَالُ بِالنِّيَّاتِ"


class FakeKanzulIman:
    def line(self, sura, verse):
        return f"ترجمہ {sura}:{verse} کا آزمائشی متن"


class NoKeys:
    """Stands in for secret_store.Secrets: no key is stored (the owner's real keys are never read)."""

    def __init__(self, keys=None):
        self.keys = keys or {}

    def get(self, provider):
        return self.keys.get(provider, "")

    def where(self, provider=""):
        return "nowhere (test)"


class FakeProvider:
    """A language model that answers each caption with "EN:<n>" and counts its requests."""
    id = "claude"
    model = "claude-opus-5-5"

    def __init__(self):
        self.calls = []
        self.last_usage = None

    def complete_json(self, system, prompt, schema, **options):
        import json
        captions = json.loads(prompt)["captions"]
        self.calls.append((system, captions))
        return {"translations": [f"EN {item['n']} {item['text']}" for item in captions]}


class CaptionTranslateTests(unittest.TestCase):
    def setUp(self):
        self.editor, self.refs = basic()
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-translate-")

    def tearDown(self):
        self.temporary.cleanup()

    def captions(self, cues):
        payload = motion_templates.default_caption(self.editor.project)
        return self.editor.insert_caption_template(payload, cues)

    def track_cues(self, name):
        return subtitles.caption_cues_by_track(self.editor.project).get(name, [])

    # ----- the new track
    def test_fake_engine_makes_an_english_track_with_the_same_times_in_one_undo(self):
        self.captions([[20000, 21500, "صبر بہت اہم ہے"], [22000, 24000, "آج نماز پڑھو"]])
        before = clone_data(self.editor.project)
        result = self.editor.translate_captions("en", engine="fake")
        self.assertEqual(result["track"], "Captions (English)")
        self.assertEqual((result["captions"], result["translated"], result["kept"]), (2, 2, 0))
        cues = self.track_cues("Captions (English)")
        self.assertEqual([(start, end) for start, end, _text in cues], [(20000, 21500), (22000, 24000)])
        self.assertEqual([text for *_times, text in cues], ["patience very important is", "today salah pray"])
        self.assertEqual(len(self.track_cues("Captions")), 2, "The original captions stay")
        self.assertEqual([str(problem) for problem in check(self.editor.project)], [])
        self.editor.undo()
        self.assertEqual(self.editor.project.to_dict(), before.to_dict(), "One undo takes the whole track away")

    def test_the_command_runs_through_the_command_layer_and_translating_again_replaces_the_track(self):
        self.captions([[20000, 21500, "صبر بہت اہم ہے"]])
        first = command_layer.run(self.editor, "captions.translate", {"language": "en", "engine": "fake"})
        second = command_layer.run(self.editor, "captions.translate", {"language": "en", "engine": "fake"})
        self.assertEqual(first["track_id"], second["track_id"])
        self.assertEqual(len(self.track_cues("Captions (English)")), 1, "The old translation is replaced")
        self.assertEqual(len([t for t in self.editor.project.tracks if t.name == "Captions (English)"]), 1)

    def test_selected_captions_only_and_given_translations_need_no_engine(self):
        ids = self.captions([[20000, 21500, "صبر بہت اہم ہے"], [22000, 24000, "آج نماز پڑھو"]])
        result = self.editor.translate_captions("en", clip_ids=[ids[1]],
                                                translations={ids[1]: "Pray your salat today, inshallah"})
        self.assertEqual(result["captions"], 1)
        self.assertEqual(self.track_cues("Captions (English)"),
                         [(22000, 24000, "Pray your salah today, Insha'Allah")], "Glossary spellings preferred")
        with self.assertRaisesRegex(ValueError, "No translation was given for caption 1"):
            self.editor.translate_captions("en", translations={})

    def test_without_an_engine_it_says_what_it_needs_and_nothing_changes(self):
        self.captions([[20000, 21500, "صبر بہت اہم ہے"]])
        before = self.editor.project.to_dict()
        with self.assertRaises(ValueError) as caught:
            self.editor.translate_captions("en")
        self.assertEqual(str(caught.exception), NEEDS_ENGINE)
        self.assertIn("Paid or Mixed", NEEDS_ENGINE)
        self.assertEqual(self.editor.project.to_dict(), before)
        with self.assertRaisesRegex(ValueError, "already in English"):
            self.captions([[30000, 31000, "Hello there"]])
            self.editor.translate_captions("en", clip_ids=[self.editor.project.clips[-1].id], engine="fake")

    def test_urdu_from_english(self):
        self.captions([[20000, 21500, "patience is very important"]])
        self.editor.translate_captions("ur", engine="fake")
        self.assertEqual(self.track_cues("Captions (Urdu)"), [(20000, 21500, "صبر ہے بہت اہم")])

    # ----- two lines of 42
    def test_two_lines_of_42_never_inside_an_honorific(self):
        text = "And then the Prophet Muhammad ﷺ said to his companions very clearly"
        lines = two_lines(text, LINE_LIMIT, GLOSSARY.honorifics).split("\n")
        self.assertEqual(len(lines), 2)
        self.assertTrue(all(len(line) <= LINE_LIMIT for line in lines))
        self.assertFalse(lines[1].startswith("ﷺ"))
        self.assertEqual(" ".join(lines), text)
        squeezed = two_lines("word " * 6 + "Muhammad ﷺ", 14, GLOSSARY.honorifics)
        self.assertFalse(any(line.startswith("ﷺ") for line in squeezed.split("\n")), squeezed)
        self.assertEqual(two_lines("Short one"), "Short one")
        self.assertFalse(fits("x" * 43))

    def test_a_long_translation_is_two_lines_in_the_new_track_with_a_note_when_too_long(self):
        ids = self.captions([[20000, 23000, "صبر"], [24000, 26000, "دل"]])
        long_one = "Patience is the key to every door that is closed in front of the believer today"
        too_long = " ".join(["patience"] * 14)
        result = self.editor.translate_captions("en", translations={ids[0]: long_one, ids[1]: too_long})
        texts = [text for *_t, text in self.track_cues("Captions (English)")]
        self.assertTrue(fits(texts[0]), texts[0])
        self.assertEqual(texts[0].replace("\n", " "), long_one)
        self.assertEqual(len(texts[1].split("\n")), 2)
        self.assertIn("Caption 2 is longer than two lines", " ".join(result["notes"]))

    # ----- what is never translated
    def test_quran_verses_are_never_sent_and_an_english_track_shows_their_reference_only(self):
        """Decision 63 (14 November): English shows the reference until the English Kanz ul Iman's translator's
        permission is recorded (was: the Urdu Kanzul Iman line in the English track)."""
        self.editor.quran_translation = FakeKanzulIman()
        self.editor.add_quran_captions(self.refs["v1a"], [{"sura": 1, "first": 1, "last": 2, "start_ms": 1000,
                                                           "end_ms": 5000, "certain": True}])
        self.captions([[20000, 21500, "صبر بہت اہم ہے"]])
        engine = FakeEngine()
        self.editor.caption_translation_engine = engine
        result = self.editor.translate_captions("en")
        self.assertEqual(engine.calls, 1, "One batched request")
        self.assertEqual(engine.last_texts, ["صبر بہت اہم ہے"], "No verse text goes to the engine")
        cues = self.track_cues("Captions (English)")
        self.assertEqual(cues[0][2], "(Surah Al-Fatiha 1:1)")
        self.assertEqual(cues[1][2], "(Surah Al-Fatiha 1:2)")
        verse_times = [(s, e) for s, e, track, _t in quran_captions.captions_of(self.editor.project)
                       if track == VERSE_TRACK]
        self.assertEqual([(s, e) for s, e, _t in cues[:2]], verse_times, "Verse times kept exactly")
        self.assertEqual(result["kept"], 2)
        self.assertIn("in English a Quran verse shows only its reference", " ".join(result["notes"]))
        fonts_used = {self.editor.project.source(clip.source_id).graphic.font_family
                      for clip in self.editor.project.clips if clip.label.startswith("Al-Fatiha")
                      and self.editor.project.track(clip.track_id).name == "Captions (English)"}
        self.assertNotIn("Amiri Quran", fonts_used, "The Quran font stays with the verified verse")

    def test_with_the_recorded_permission_the_english_line_is_shown(self):
        class English:
            def line(self, sura, verse):
                return f"English line {sura}:{verse}"
        self.editor.add_quran_captions(self.refs["v1a"], [{"sura": 1, "first": 1, "last": 1, "start_ms": 1000,
                                                           "end_ms": 3000, "certain": True}])
        self.editor.quran_translation_english = English()
        result = self.editor.translate_captions("en", engine="fake")
        self.assertEqual([text for *_t, text in self.track_cues("Captions (English)")],
                         ["English line 1:1\nAl-Fatiha 1:1"])
        self.assertNotIn("only its reference", " ".join(result["notes"]))

    def test_references_in_words(self):
        self.assertEqual(caption_translate.reference_only("Al-Baqarah 2:255"), "(Surah Al-Baqarah 2:255)")
        self.assertEqual(caption_translate.reference_only("Al-Baqarah 2:255 (part)"),
                         "(Surah Al-Baqarah 2:255, part)")
        self.assertEqual(caption_translate.reference_only("Bismillah (Al-Ikhlas)"),
                         "(Bismillah, before Surah Al-Ikhlas)")

    def test_an_urdu_track_gets_the_kanzul_iman_line(self):
        self.editor.quran_translation = FakeKanzulIman()
        self.editor.add_quran_captions(self.refs["v1a"], [{"sura": 1, "first": 1, "last": 1, "start_ms": 1000,
                                                           "end_ms": 3000, "certain": True}])
        self.captions([[20000, 21500, "patience is very important"]])
        self.editor.translate_captions("ur", engine="fake")
        cues = self.track_cues("Captions (Urdu)")
        self.assertEqual(cues[0][2], "ترجمہ 1:1 کا آزمائشی متن\nAl-Fatiha 1:1")

    def test_without_kanzul_iman_a_verse_stays_arabic_byte_for_byte_with_a_note(self):
        self.editor.add_quran_captions(self.refs["v1a"], [{"sura": 1, "first": 1, "last": 1, "start_ms": 1000,
                                                           "end_ms": 3000, "certain": True}])
        self.captions([[20000, 21500, "patience is very important"]])
        result = self.editor.translate_captions("ur", engine="fake")
        cues = self.track_cues("Captions (Urdu)")
        self.assertEqual(cues[0][2].encode("utf-8"), QURAN.verse(1, 1).encode("utf-8"))
        self.assertIn("never machine-translated", " ".join(result["notes"]))
        quran_tracks = [t.name for t in self.editor.project.tracks if t.name in (VERSE_TRACK, TRANSLATION_TRACK)]
        self.assertEqual(sorted(quran_tracks), sorted([VERSE_TRACK, TRANSLATION_TRACK]), "Quran tracks untouched")

    def test_a_caption_over_a_protected_part_and_an_arabic_quotation_stay_as_they_are(self):
        self.editor.set_source_protected_ranges("src-talk", [[1000, 4000]])
        ids = self.captions([[1500, 3000, "بسم اللہ الرحمن الرحیم"], [12000, 14000, QUOTE],
                             [15000, 17000, "صبر بہت اہم ہے"]])
        engine = FakeEngine()
        self.editor.caption_translation_engine = engine
        result = self.editor.translate_captions("en")
        texts = [text for *_t, text in self.track_cues("Captions (English)")]
        self.assertEqual(texts[:2], ["بسم اللہ الرحمن الرحیم", QUOTE])
        self.assertEqual(engine.last_texts, ["صبر بہت اہم ہے"])
        self.assertEqual(result["kept"], 2)
        self.assertEqual(len(ids), 3)

    def test_glossary_honorifics_and_quotations_become_placeholders_and_come_back(self):
        text = f"رسول اللہ ﷺ نے فرمایا {QUOTE} نماز پڑھو ان شاء اللہ"
        guarded = protect(text, GLOSSARY, "ur", "en")
        self.assertNotIn("ﷺ", guarded.text)
        self.assertNotIn("نماز", guarded.text)
        self.assertNotIn(QUOTE, guarded.text)
        self.assertEqual(sorted(guarded.values.values()),
                         sorted(["Rasulullah", "ﷺ", QUOTE, "salah", "Insha'Allah"]))
        back = restore(FakeEngine().translate([guarded.text], "ur", "en")[0], guarded.values)
        self.assertIn("Rasulullah ﷺ", back, "The honorific stays beside the name")
        self.assertIn(QUOTE, back)
        self.assertIn("salah pray", back)
        self.assertTrue(back.endswith("Insha'Allah"))
        dropped = restore("Only words", guarded.values)
        self.assertIn("ﷺ", dropped, "A placeholder an engine dropped still comes back")
        self.assertEqual(arabic_spans("یہ اردو میں ایک جملہ ہے"), [], "Urdu is not an Arabic quotation")
        self.assertEqual(prefer("He gave zakah and prayed salaat", GLOSSARY, "en"), "He gave zakat and prayed salah")
        self.assertEqual(prefer("Allaah knows best", GLOSSARY, "en"), "Allah knows best")

    def test_the_glossary_file_is_checked_and_the_owner_may_use_his_own(self):
        own = os.path.join(self.temporary.name, "glossary.json")
        with open(own, "w", encoding="utf-8") as handle:
            handle.write('{"format": "cutroom-glossary", "terms": [{"id": "sabr", "en": "sabr", '
                         '"match": {"ur": ["صبر"]}, "never_translate": true}]}')
        self.captions([[20000, 21500, "صبر بہت اہم ہے"]])
        self.editor.caption_glossary_path = own
        self.editor.translate_captions("en", engine="fake")
        self.assertEqual(self.track_cues("Captions (English)")[0][2], "sabr very important is")
        with open(own, "w", encoding="utf-8") as handle:
            handle.write("[]")
        with self.assertRaisesRegex(ValueError, "is not a Cutroom glossary"):
            self.editor.translate_captions("en", engine="fake")

    # ----- engines
    def test_paid_path_one_batched_request_with_the_cost_shown_first(self):
        ids = self.captions([[20000, 21500, "صبر بہت اہم ہے"], [22000, 24000, "ﷺ آج"]])
        provider, seen = FakeProvider(), []
        engine = ProviderEngine(provider, GLOSSARY, provider_id="claude", model="claude-opus-5-5",
                                confirm=lambda estimate: seen.append(estimate) or True)
        self.editor.caption_translation_engine = engine
        self.editor.translate_captions("en")
        self.assertEqual(len(provider.calls), 1)
        self.assertIn("Preferred spellings", provider.calls[0][0])
        self.assertEqual(len(seen), 1)
        self.assertGreater(seen[0].most_usd, 0)
        self.assertIn("$", seen[0].words())
        self.assertEqual(len(self.track_cues("Captions (English)")), len(ids))
        refused = ProviderEngine(FakeProvider(), GLOSSARY, provider_id="claude", model="claude-opus-5-5",
                                 confirm=lambda estimate: False)
        self.editor.caption_translation_engine = refused
        with self.assertRaisesRegex(ValueError, "nothing was sent"):
            self.editor.translate_captions("en")

    def test_paid_path_is_refused_over_the_budget_with_a_plain_sentence_and_nothing_sent(self):
        self.captions([[20000, 21500, "صبر بہت اہم ہے"]])
        ledger = VideoLedger(self.temporary.name)
        ledger.set_mode(self.editor.project.id, "paid", 0.0)
        provider = FakeProvider()
        guarded = GuardedProvider(provider, Guard(ledger, self.editor.project.id), "claude", "claude-opus-5-5",
                                  caption_translate.TASK)
        self.editor.caption_translation_engine = ProviderEngine(guarded, GLOSSARY, provider_id="claude",
                                                                model="claude-opus-5-5")
        before = self.editor.project.to_dict()
        with self.assertRaisesRegex(ValueError, "budget.*Nothing was sent"):
            self.editor.translate_captions("en")
        self.assertEqual(provider.calls, [])
        self.assertEqual(self.editor.project.to_dict(), before)
        self.assertEqual(ledger.read(self.editor.project.id)["spent_usd"], 0.0)

    def test_paid_and_mixed_need_a_key_consent_and_a_budget_local_needs_the_model(self):
        settings = AISettings(self.temporary.name, secrets=NoKeys())
        for mode in ("paid", "mixed"):
            self.assertEqual(engine_for_video(settings, mode), (None, NO_PAID))
        keyed = AISettings(self.temporary.name, secrets=NoKeys({"claude": "test-key-not-real"}))
        engine, note = engine_for_video(keyed, "paid", consent=lambda provider: False)
        self.assertIsNone(engine)
        self.assertIn("did not allow", note)
        engine, note = engine_for_video(keyed, "mixed", consent=lambda provider: True)
        self.assertIsNone(engine)
        self.assertIn("budget", note)
        fake = FakeProvider()
        engine, note = engine_for_video(keyed, "mixed", consent=lambda provider: True,
                                        guard=lambda provider, choice: fake)
        self.assertEqual(note, "")
        self.assertIs(engine.provider, fake)
        self.assertEqual(engine_for_video(keyed, "local", models_dir=self.temporary.name), (None, NO_LOCAL))
        self.assertIn("checksum", NO_LOCAL)
        with self.assertRaisesRegex(ValueError, "checksum is not recorded"):
            caption_translate.download_local_model(self.temporary.name)
        self.assertEqual(caption_translate.local_model_status(self.temporary.name), (False, NO_LOCAL))

    def test_the_command_is_registered_without_goals_and_its_example_uses_the_fake_engine(self):
        spec = command_layer.get("captions.translate")
        self.assertEqual(spec.goals, ())
        self.assertEqual(spec.example["args"]["engine"], "fake")
        self.assertIn("captions", command_layer.get("captions.emphasise").goals)
        self.assertEqual(ai_budget.routed_side(caption_translate.TASK, "local"), "local")

    # ----- the video's languages (R14): the defaults Translate... and the start question use
    def test_the_spoken_language_comes_from_the_transcript_then_the_captions(self):
        self.assertIsNone(caption_translate.spoken_language(self.editor.project), "No words yet")
        self.captions([[20000, 21500, "Patience is very important"]])
        self.assertEqual(caption_translate.spoken_language(self.editor.project), "en", "From the captions")
        self.editor.set_source_transcript(self.refs["talk"], [[0, 1500, "صبر بہت اہم ہے"]])
        self.assertEqual(caption_translate.spoken_language(self.editor.project), "ur", "The transcript comes first")
        self.assertEqual(ai_budget.default_languages(caption_translate.spoken_language(self.editor.project)),
                         {"title": ["ur", "en"], "caption": ["ur", "en"]})

    def test_a_translation_track_does_not_decide_the_spoken_language(self):
        self.captions([[20000, 21500, "صبر بہت اہم ہے"]])
        self.editor.translate_captions("en", engine="fake")
        self.assertEqual(caption_translate.spoken_language(self.editor.project), "ur")

    def test_the_default_target_is_the_videos_first_other_caption_language(self):
        target = caption_translate.default_target
        self.assertEqual(target("ur", ["ur", "en"]), "en")
        self.assertEqual(target("en", ["ur", "en"]), "ur", "The video's main caption language first")
        self.assertEqual(target("en", ["en"]), "ur", "Nothing else chosen: the other of Urdu and English")
        self.assertEqual(target("ur", ["ar", "en"]), "en", "Arabic is never a translation target")
        self.assertEqual(target("ur", None), "en")
        self.assertEqual(target("ar"), "en")


if __name__ == "__main__":
    unittest.main()
