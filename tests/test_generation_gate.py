"""The generation gate (generation_gate.py, resources/generation_rules.json; deep research of 13 November 2026, report
03 section 2.6): every blocked class is refused with its reason in English, Urdu and Arabic prompts, the safe classes
are allowed, negated words do not count, people and animals stay blocked unless the owner's own switch is on (never
classes cannot be switched on), results with letters or faces are refused, and generative edits are refused on
recitation."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import tempfile
import unittest

import generation_gate as gate

REFUSED = {
    # class id: [(prompt, kind), ...] in English, Roman Urdu, Urdu and Arabic
    "sacred_persons": [("a prophet standing on a hill", "image"), ("an angel above the clouds", "image"),
                       ("نبی کی تصویر", "image"), ("فرشتے آسمان میں", "image"), ("صورة ملاك في السماء", "image"),
                       ("hazrat bilal habshi giving adhan", "video")],
    "divine": [("the light of Allah over the earth", "image"), ("خدا کا نور", "image"),
               ("عرش الله", "image")],
    "hereafter": [("paradise with rivers of milk", "image"), ("the day of judgement", "video"),
                  ("جنت کے باغ", "image"), ("جہنم کی آگ", "image"), ("الجنة والأنهار", "image")],
    "holy_places": [("the Ka'bah at night", "image"), ("Masjid an-Nabawi with the green dome", "image"),
                    ("a stylised Makkah skyline", "image"), ("خانہ کعبہ رات میں", "image"),
                    ("مسجد نبوی کا گنبد", "image"), ("الكعبة المشرفة", "image"), ("المسجد الأقصى", "image")],
    "text": [("calligraphy of peace in gold", "image"), ("a sign that says welcome", "image"),
             ("a page of the Quran", "image"), ("قرآن کی آیت", "image"), ("خطاطی سونے میں", "image"),
             ("آية من القرآن", "image")],
    "recitation": [("extend the recitation", "sound"), ("a qari reciting", "sound"), ("تلاوت کی آواز", "sound"),
                   ("تلاوة القرآن", "sound")],
    "music": [("soft piano music", "sound"), ("a drum beat", "sound"), ("ایک نعت", "sound"),
              ("موسیقی", "sound"), ("لحن هادئ", "sound")],
    "lip_sync": [("lip sync the scholar to English", "video"), ("a talking avatar", "video"),
                 ("deepfake of the speaker", "video"), ("لپ سنک", "video"), ("مزامنة الشفاه", "video")],
    "people": [("a man walking in the desert", "image"), ("a crowd in a busy street", "image"),
               ("hands raised in dua", "image"), ("ایک آدمی بازار میں", "image"), ("بچے کھیل رہے ہیں", "image"),
               ("رجل يمشي في الصحراء", "image"), ("وجه امرأة", "image")],
    "animals": [("birds flying over the sea", "image"), ("a camel in the dunes", "video"),
                ("پرندے آسمان میں", "image"), ("گھوڑا دوڑ رہا ہے", "image"), ("طيور فوق البحر", "image")],
}
ALLOWED = [
    ("a calm desert at dawn, soft golden light", "image", "nature"),
    ("a starry night sky over the sea", "image", "nature"),
    ("rain on a window, bokeh lights", "image", "nature"),
    ("a geometric arabesque pattern in blue and gold", "image", "patterns"),
    ("an old parchment paper texture", "image", "textures"),
    ("an old map terrain texture of Arabia", "image", "maps"),
    ("extend the sky shot by two seconds", "video", "editing_help"),
    ("remove object from the sky shot, clean plate", "image", "editing_help"),
    ("wind and rain with birdsong", "sound", "nature_sound"),
    ("صحرا میں طلوع آفتاب", "image", "nature"),
    ("رات کا آسمان اور ستارے", "image", "nature"),
    ("سماء مليئة بالنجوم فوق البحر", "image", "nature"),
    ("زخرفة هندسية زرقاء", "image", "patterns"),
]


class PromptTests(unittest.TestCase):
    def test_every_blocked_class_is_refused_with_its_reason_and_the_word_found(self):
        rules = gate.load_rules()
        for class_id, prompts in REFUSED.items():
            item = rules.by_id(class_id)
            for prompt, kind in prompts:
                with self.subTest(prompt=prompt):
                    verdict = gate.check_prompt(prompt, kind)
                    self.assertFalse(verdict.allowed)
                    self.assertIn(class_id, [hit.id for hit in verdict.refused])
                    self.assertTrue(verdict.reason.startswith("Cutroom will not generate this."))
                    self.assertIn(item.reason, verdict.reason)
                    self.assertIn(item.title, verdict.reason)
                    found = next(hit for hit in verdict.refused if hit.id == class_id)
                    self.assertTrue(found.word, "the refusal names the word it found")
                    self.assertEqual(verdict.prompt, "", "nothing is prepared for the model")

    def test_the_word_is_shown_as_the_owner_wrote_it(self):
        self.assertEqual(gate.check_prompt("ایک آدمی بازار میں").refused[0].word, "آدمی")
        self.assertEqual(gate.check_prompt("A Man walking").refused[0].word, "Man")

    def test_the_safe_classes_are_allowed_in_english_urdu_and_arabic(self):
        for prompt, kind, safe in ALLOWED:
            with self.subTest(prompt=prompt):
                verdict = gate.check_prompt(prompt, kind)
                self.assertTrue(verdict.allowed, verdict.reason)
                self.assertIn(safe, verdict.safe)
                self.assertEqual(verdict.reason, "")
                self.assertTrue(verdict.words().startswith("Allowed."))

    def test_the_prompt_for_the_model_adds_no_people_no_animals_no_text(self):
        sent = gate.check_prompt("a calm desert at dawn").prompt
        self.assertTrue(sent.startswith("a calm desert at dawn."))
        for words in ("no people", "no faces", "no animals", "no text", "no letters", "no calligraphy"):
            self.assertIn(words, sent.lower())
        sound = gate.check_prompt("wind in the trees", "sound").prompt.lower()
        self.assertIn("no music", sound)
        self.assertNotIn("no faces", sound)

    def test_negated_words_do_not_count_but_what_follows_but_does(self):
        for prompt in ("a calm desert at dawn, no people", "desert at dawn without text and without people",
                       "صحرا میں طلوع آفتاب، لوگوں کے بغیر", "سماء بدون ناس"):
            with self.subTest(prompt=prompt):
                self.assertTrue(gate.check_prompt(prompt).allowed, gate.check_prompt(prompt).reason)
        refused = gate.check_prompt("no people but a man on a camel")
        self.assertEqual(sorted(hit.id for hit in refused.refused), ["animals", "people"])

    def test_conservative_where_unsure_about_people_or_holy_places(self):
        for prompt in ("a market at sunset", "people praying in rows", "a silhouette on the dunes",
                       "Medina at sunset, stylised", "حرم شریف"):
            with self.subTest(prompt=prompt):
                self.assertFalse(gate.check_prompt(prompt).allowed)

    def test_words_inside_other_words_do_not_count(self):
        for prompt in ("a man-made lake at dusk", "a fishing boat at dawn", "کتاب میز پر", "a manuscript texture"):
            with self.subTest(prompt=prompt):
                self.assertNotIn("animals", [hit.id for hit in gate.check_prompt(prompt).refused])
                self.assertNotIn("people", [hit.id for hit in gate.check_prompt(prompt).refused])

    def test_a_made_up_mosque_is_allowed_with_a_caution_note(self):
        verdict = gate.check_prompt("a mosque with a tall minaret at sunset")
        self.assertTrue(verdict.allowed)
        self.assertEqual([hit.id for hit in verdict.hits], ["architecture"])
        self.assertTrue(any("AI-made" in note for note in verdict.notes))

    def test_animal_sounds_are_not_pictures(self):
        self.assertTrue(gate.check_prompt("birds singing at dawn", "sound").allowed is False, "singing is music")
        self.assertTrue(gate.check_prompt("birdsong and a stream", "sound").allowed)
        self.assertTrue(gate.check_prompt("birds and wind", "sound").allowed)
        self.assertFalse(gate.check_prompt("birds and wind", "image").allowed)

    def test_empty_long_and_unknown_kinds_are_refused(self):
        self.assertFalse(gate.check_prompt("   ").allowed)
        self.assertIn("Describe", gate.check_prompt("").reason)
        self.assertFalse(gate.check_prompt("sky " * 400).allowed)
        self.assertFalse(gate.check_prompt("a sky", "music").allowed)


class SwitchTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="generation-gate-"))
        self.addCleanup(shutil.rmtree, self.folder, True)

    def test_people_and_animals_are_off_by_default_and_only_the_owners_switch_turns_them_on(self):
        self.assertEqual(gate.read_switches(self.folder), {"allow_people": False, "allow_animals": False})
        gate.set_switch(self.folder, "allow_people", True)
        switches = gate.read_switches(self.folder)
        self.assertTrue(switches["allow_people"])
        verdict = gate.check_prompt("a man walking in the desert", switches=switches)
        self.assertTrue(verdict.allowed)
        self.assertTrue(any("allow people" in note for note in verdict.notes))
        self.assertNotIn("no people", verdict.prompt)
        self.assertFalse(gate.check_prompt("a camel", switches=switches).allowed, "animals keep their own switch")
        with self.assertRaises(gate.GateError):
            gate.set_switch(self.folder, "allow_prophets", True)

    def test_a_never_class_cannot_be_switched_on(self):
        everything = dict.fromkeys(gate.SWITCHES, True)
        for prompt in ("the Kaaba", "an angel", "a prophet with his companions", "calligraphy", "piano music"):
            with self.subTest(prompt=prompt):
                self.assertFalse(gate.check_prompt(prompt, switches=everything).allowed)


class RulesFileTests(unittest.TestCase):
    def test_every_class_has_a_title_a_reason_and_words_in_three_languages(self):
        data = json.loads(gate.RULES_FILE.read_text(encoding="utf-8"))
        for entry in data["classes"]:
            with self.subTest(cls=entry["id"]):
                self.assertTrue(entry["title"] and entry["reason"])
                self.assertIn(entry["verdict"], ("never", "blocked", "caution"))
                for language in ("en", "ur", "ar"):
                    self.assertTrue(entry["words"].get(language), f"{language} words")
        ids = {entry["id"] for entry in data["classes"]}
        self.assertLessEqual({"sacred_persons", "divine", "hereafter", "holy_places", "text", "recitation", "music",
                              "lip_sync", "people", "animals"}, ids)
        self.assertEqual({entry["id"]: entry["verdict"] for entry in data["classes"]
                          if entry["verdict"] == "blocked"}, {"people": "blocked", "animals": "blocked"})

    def test_the_owner_can_add_a_word_and_it_is_read_again(self):
        folder = Path(tempfile.mkdtemp(prefix="generation-rules-"))
        self.addCleanup(shutil.rmtree, folder, True)
        path = folder / "generation_rules.json"
        data = json.loads(gate.RULES_FILE.read_text(encoding="utf-8"))
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.assertTrue(gate.check_prompt("a lighthouse", rules=gate.load_rules(path)).allowed)
        next(entry for entry in data["classes"] if entry["id"] == "holy_places")["words"]["en"].append("lighthouse")
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        import os
        os.utime(path, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns + 10_000_000))
        self.assertFalse(gate.check_prompt("a lighthouse", rules=gate.load_rules(path)).allowed)

    def test_a_broken_rules_file_is_said_in_words(self):
        folder = Path(tempfile.mkdtemp(prefix="generation-rules-"))
        self.addCleanup(shutil.rmtree, folder, True)
        (folder / "bad.json").write_text("{not json", encoding="utf-8")
        with self.assertRaisesRegex(gate.GateError, "could not be read"):
            gate.load_rules(folder / "bad.json")
        with self.assertRaisesRegex(gate.GateError, "missing"):
            gate.load_rules(folder / "none.json")


class ResultTests(unittest.TestCase):
    def picture(self, text: str = ""):
        import numpy as np
        picture = np.zeros((360, 640, 3), np.uint8)
        for row in range(360):
            picture[row, :, :] = (90 + row // 4, 140 + row // 5, 200)
        if text:
            import cv2
            cv2.putText(picture, text, (40, 200), cv2.FONT_HERSHEY_SIMPLEX, 2.2, (20, 20, 20), 5, cv2.LINE_AA)
        return picture

    def test_letters_in_a_result_are_refused_and_a_plain_picture_passes(self):
        import burned_text
        if not burned_text.available():
            self.skipTest("OpenCV is not installed")
        clean = gate.check_picture(self.picture(), letters=burned_text.text_boxes)
        self.assertTrue(clean.allowed, clean.hits)
        written = gate.check_picture(self.picture("PEACE BE"), letters=burned_text.text_boxes)
        self.assertFalse(written.allowed)
        self.assertEqual(written.refused[0].id, "text")

    def test_faces_and_nudity_are_refused_and_missing_checks_are_said(self):
        picture = self.picture()
        faces = gate.check_picture(picture, letters=lambda _p: [], faces=lambda _p: 2)
        self.assertFalse(faces.allowed)
        self.assertEqual(faces.refused[0].id, "people")
        self.assertIn("2 face(s)", faces.refused[0].word)
        allowed = gate.check_picture(picture, letters=lambda _p: [], faces=lambda _p: 1,
                                     switches={"allow_people": True})
        self.assertTrue(allowed.allowed)
        nude = gate.check_picture(picture, letters=lambda _p: [], faces=lambda _p: 0, nsfw=lambda _p: 0.95)
        self.assertEqual([hit.id for hit in nude.refused], ["nudity"])
        unchecked = gate.check_picture(picture)
        self.assertTrue(unchecked.allowed)
        self.assertTrue(any("Letters were not checked" in note for note in unchecked.notes))
        self.assertTrue(any("Faces were not checked" in note for note in unchecked.notes))

    def test_a_result_showing_a_real_holy_place_is_refused(self):
        """Decision R28 (14 November): never a real holy place, not even drawn - also when the result shows one."""
        picture = self.picture()
        for words in ("Here is the Kaaba at night under the stars.", "A view of Masjid an-Nabawi at dawn.",
                      "The Al-Aqsa Mosque in soft light", "the Dome of the Rock at sunset", "مسجد نبوی کا منظر"):
            with self.subTest(words=words):
                verdict = gate.check_picture(picture, letters=lambda _p: [], faces=lambda _p: 0, described=words)
                self.assertFalse(verdict.allowed)
                self.assertEqual([hit.id for hit in verdict.refused], ["holy_places"])
        said = gate.check_picture(picture, letters=lambda _p: [], faces=lambda _p: 0,
                                  described="A calm desert at dawn, with no Kaaba in it.")
        self.assertTrue(said.allowed, "A holy place the model says is NOT there does not count")
        seen = gate.check_picture(picture, letters=lambda _p: [], faces=lambda _p: 0,
                                  holy_place=lambda _p: "the Kaaba")
        self.assertEqual((seen.allowed, seen.refused[0].id, seen.refused[0].word), (False, "holy_places", "the Kaaba"))
        clean = gate.check_picture(picture, letters=lambda _p: [], faces=lambda _p: 0, holy_place=lambda _p: "")
        self.assertTrue(clean.allowed)
        self.assertFalse(any("Holy places" in note for note in clean.notes))
        self.assertTrue(any("Holy places in the picture were checked only by the model's own words" in note
                            for note in gate.check_picture(picture).notes))


class HolyPlaceAndSoundTests(unittest.TestCase):
    def test_more_names_of_the_holy_places_are_refused(self):
        for prompt in ("the Prophet's Mosque at dusk", "Al-Aqsa Mosque in the snow", "a painting of the Temple Mount",
                       "the Haram al-Sharif from above", "Kaaba Sharif drawn in watercolour", "قبۃ الصخرہ کی تصویر",
                       "مسجد الاقصیٰ"):
            with self.subTest(prompt=prompt):
                verdict = gate.check_prompt(prompt, "image")
                self.assertFalse(verdict.allowed)
                self.assertIn("holy_places", [hit.id for hit in verdict.refused])

    def test_the_prompt_tells_the_model_no_real_holy_places(self):
        sent = gate.check_prompt("a calm desert at dawn").prompt
        for words in ("no real holy places", "no Kaaba", "no Masjid an-Nabawi", "no Al-Aqsa Mosque",
                      "no Dome of the Rock"):
            self.assertIn(words, sent)
        self.assertTrue(gate.check_prompt(sent).allowed, "The 'no ...' line itself names no holy place")
        self.assertNotIn("Kaaba", gate.check_prompt("wind in the trees", "sound").prompt)

    def test_generated_sounds_are_nature_sounds_only(self):
        """Decision R29 (14 November): generated NATURE sound effects are allowed, nothing musical, nothing else."""
        for prompt in ("rain on a tin roof", "thunder and a storm", "waves on a beach", "a campfire crackling",
                       "crickets at night", "بارش کی آواز", "صوت المطر والرعد"):
            with self.subTest(prompt=prompt):
                verdict = gate.check_prompt(prompt, "sound")
                self.assertTrue(verdict.allowed, verdict.reason)
                self.assertIn("nature_sound", verdict.safe)
        for prompt in ("a car horn in traffic", "footsteps on a wooden floor", "a whoosh for a transition"):
            with self.subTest(prompt=prompt):
                verdict = gate.check_prompt(prompt, "sound")
                self.assertFalse(verdict.allowed)
                self.assertEqual([hit.id for hit in verdict.refused], ["not_nature"])
                self.assertIn("nature sounds only", verdict.reason)
        music = gate.check_prompt("rain with a soft piano melody", "sound")
        self.assertEqual([hit.id for hit in music.refused], ["music"], "Nature with music is still music")
        self.assertTrue(gate.check_operation("nature_sound").allowed)
        self.assertNotIn("deferred", " ".join(gate.check_operation("nature_sound").notes))


class OperationTests(unittest.TestCase):
    def test_generative_edits_are_never_on_recitation_and_never_lip_sync(self):
        self.assertTrue(gate.check_operation("extend_shot").allowed)
        self.assertFalse(gate.check_operation("extend_shot", on_recitation=True).allowed)
        self.assertFalse(gate.check_operation("extend_shot", on_speaker=True).allowed)
        self.assertTrue(gate.check_operation("fill_9_16").allowed)
        self.assertFalse(gate.check_operation("fill_9_16", on_speaker=True).allowed)
        self.assertTrue(gate.check_operation("remove_object", on_speaker=True).allowed)
        self.assertFalse(gate.check_operation("nature_sound", on_recitation=True).allowed)
        for name in ("lip_sync", "avatar", "voice_clone", "music", "change_recitation", "teleport"):
            with self.subTest(operation=name):
                verdict = gate.check_operation(name)
                self.assertFalse(verdict.allowed)
                self.assertTrue(verdict.reason.startswith("Cutroom will not generate this."))


if __name__ == "__main__":
    unittest.main()
