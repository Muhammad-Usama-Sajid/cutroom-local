"""Teach a Style (style_teacher.py, OWNER_REQUESTS 101-103): the owner's own words broken into the parts of a style
(rules first, a closed question to the model for the rest, never an invented tool), shown back as a table, corrected
line by line and saved as his named, versioned style - a BRAIN playbook variant, a motion look and Style DNA - with
the Learn panel's Teach a Style... dialog and the style.teach / style.save commands. No network, no real model, no
owner data: every folder is temporary."""

import json
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import style_teacher as teacher
from style_teacher import Breakdown, TaughtStyles, TeachError

EXAMPLE = ("clean cards on dark teal, bold condensed type with a red script accent, a change every second, text "
           "behind the person")


class FakeModel:
    """A provider with complete_json: records each request and answers with ``answer`` (or raises ``error``)."""

    def __init__(self, answer=None, error=None, supports_images=True):
        self.answer, self.error, self.supports_images = answer or {"why": "", "components": {}}, error, \
            supports_images
        self.requests = []

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600, images=None, cancel_event=None):
        self.requests.append({"system": system, "prompt": prompt, "schema": schema, "images": images, "name": name})
        if self.error is not None:
            raise self.error
        return self.answer


class BreakDownTests(unittest.TestCase):
    def test_the_owners_reference_description_becomes_parts_values_and_tools(self):
        taught = teacher.teach(EXAMPLE)
        parts = taught.components
        self.assertEqual(taught.base, "motion_graphics")
        self.assertEqual((parts["pace"].value, parts["pace"].source), ({"change_ms": 1000}, "your words"))
        self.assertGreaterEqual(parts["pace"].confidence, 0.9)
        self.assertEqual(parts["graphics"].value["kinds"], ["cards", "text_behind"])
        self.assertEqual(parts["graphics"].value["density"], "heavy")
        look = parts["look"].value
        self.assertEqual((look["base"], look["stage"], look["accent"]), ("clean_cards", "#0b4a5a",
                                                                          teacher.COLOURS["red"]))
        self.assertEqual((look["headline_font"], look["accent_font"]), ("condensed", "script"))
        self.assertIn("title.behind_subject", parts["graphics"].tools)
        self.assertIn("engine.render_layer", parts["graphics"].tools)
        self.assertIn("timeline.extract_many", parts["pace"].tools)
        self.assertEqual((taught.unread, taught.not_possible), ([], []))
        # Professional practice where it differs from the plain words is said in the line's note.
        self.assertIn("1.9 s apart", parts["pace"].note)
        # Owner's decision 67: in a motion style text behind the person comes up to 3 times a minute.
        self.assertIn("up to 3 times a minute, only on key moments", parts["graphics"].note)
        self.assertIn("at least 8 s apart, never over recitation", parts["graphics"].note)
        self.assertIn("English words only", parts["look"].note)
        self.assertIn("recitation is never cut", parts["restrictions"].note)
        # Every part the words did not speak about keeps the base style's value, marked.
        self.assertEqual(parts["captions"].source, "base style")
        self.assertEqual(teacher.sure_words(parts["captions"]), "base style (you did not say)")

    def test_a_calm_style_keeps_text_behind_the_person_once_on_the_title(self):
        """Owner's decision 67: a calm Bayan or reminder style keeps text behind the person once, on the title."""
        calm = teacher.teach("calm bayan, text behind the person, soft fades")
        self.assertIn(calm.base, teacher.TEXT_BEHIND_ONCE)
        self.assertIn("once per video, on the title", calm.components["graphics"].note)
        self.assertNotIn("3 times a minute", calm.components["graphics"].note)
        book = teacher.build_playbook("Calm Behind", calm)
        self.assertEqual(book["wishes"]["text_behind"], "title")
        self.assertEqual((book["text_behind"]["once"], book["text_behind"]["per_min"]), (True, 0))
        self.assertNotIn("text_behind", teacher.build_playbook("Plain", teacher.teach("calm bayan")))

    def test_every_tool_shown_is_a_command_the_catalog_has(self):
        import command_layer
        taught = teacher.teach(EXAMPLE + ", icons, a chart, a map, lines that draw on, soft fades, nasheed, b-roll")
        for component in taught.components.values():
            for command_id in component.tools:
                self.assertIn(command_id, command_layer.REGISTRY, component.key)
        rows = teacher.rows(taught)
        self.assertEqual([row["key"] for row in rows], list(teacher.COMPONENTS))
        for row in rows:
            self.assertTrue(row["understood"].startswith(teacher.LABELS[row["key"]]))
            self.assertTrue(row["value"])
        self.assertIn("Put title behind the speaker", rows[3]["tool"])

    def test_roman_urdu_and_urdu_words_are_read(self):
        taught = teacher.teach("Mujhe tez editing chahiye, har 2 second mein kuch badle, bade Urdu captions word by "
                               "word, nasheed halki si")
        parts = taught.components
        self.assertEqual(parts["pace"].value["change_ms"], 2000, "an exact number wins over 'tez'")
        self.assertEqual({key: parts["captions"].value[key] for key in ("style", "language", "size")},
                         {"style": "word", "language": "ur", "size": "large"})
        self.assertEqual(parts["sound"].value["bed"], "nasheed")
        urdu = teacher.teach("ہر ۳ سیکنڈ میں تبدیلی، لال رنگ")
        self.assertEqual(urdu.components["pace"].value["change_ms"], 3000)
        self.assertEqual(urdu.components["look"].value["accent"], teacher.COLOURS["red"])

    def test_music_is_never_added_and_a_nasheed_is_offered(self):
        taught = teacher.teach("upbeat background music and whoosh sound effects")
        sound = taught.components["sound"]
        self.assertEqual(sound.value, {"bed": "none", "effects": "soft"})
        self.assertIn("nasheed", sound.note)
        self.assertIn("never on a verse", sound.note)
        self.assertIn("no_music", taught.components["restrictions"].value["items"])
        self.assertEqual(teacher.build_dna(taught)["music_level"], 0)

    def test_a_wish_no_tool_can_make_is_listed_as_not_possible_yet(self):
        taught = teacher.teach("a spinning 3D logo, calm pace")
        self.assertEqual([entry["words"] for entry in taught.not_possible], ["a spinning 3d logo"])
        self.assertIn("2D", taught.not_possible[0]["why"])
        self.assertEqual(taught.components["pace"].value["change_ms"], 6000)

    def test_words_no_rule_reads_are_listed_when_no_model_is_used(self):
        taught = teacher.teach("bold condensed type, like a premium documentary from the seventies")
        self.assertEqual(taught.unread, ["like a premium documentary from the seventies"])
        self.assertIn("No AI model was used", taught.notes[0])
        with self.assertRaises(TeachError):
            teacher.teach("   ")


class ModelTests(unittest.TestCase):
    def test_only_the_unread_parts_go_to_the_model_as_a_closed_question(self):
        model = FakeModel({"why": "seventies films are warm", "components": {
            "colour": {"grade": "warm"},
            "look": {"headline_font": "serif", "accent": "gold"},          # The rules read the font: kept.
            "pace": {"change_ms": 999999},                                 # Out of range: left out.
            "tools": {"command": "timeline.magic"},                        # Not a component: left out.
            "graphics": {"kinds": ["holograms"]}},                         # Not an offered value: left out.
            "not_possible": [{"words": "like a premium documentary", "why": "x"},
                             {"words": "flying drones", "why": "invented words are not quoted"}]})
        taught = teacher.teach("bold condensed type, like a premium documentary from the seventies", model=model)
        self.assertEqual(len(model.requests), 1)
        request = model.requests[0]
        self.assertIn("- like a premium documentary from the seventies", request["prompt"])
        self.assertIn("Already read", request["prompt"])
        components = request["schema"]["properties"]["components"]["properties"]
        self.assertEqual(components["colour"]["properties"]["grade"]["enum"], list(teacher.GRADES))
        self.assertEqual(components["look"]["properties"]["accent"]["enum"], sorted(teacher.COLOURS))
        self.assertFalse(request["schema"]["properties"]["components"]["additionalProperties"])
        self.assertEqual(request["schema"]["required"][0], "why")
        parts = taught.components
        self.assertEqual((parts["colour"].value["grade"], parts["colour"].source), ("warm", "the model"))
        self.assertLessEqual(parts["colour"].confidence, teacher.MODEL_CONFIDENCE)
        self.assertEqual(parts["look"].value["headline_font"], "condensed", "the model never changes the rules")
        self.assertEqual(parts["look"].value["accent"], teacher.COLOURS["gold"])
        self.assertEqual(parts["pace"].source, "base style")
        self.assertNotIn("holograms", parts["graphics"].value["kinds"])
        self.assertEqual([entry["words"] for entry in taught.not_possible], ["like a premium documentary"])

    def test_nothing_goes_to_the_model_when_the_rules_read_everything(self):
        model = FakeModel()
        teacher.teach(EXAMPLE, model=model)
        self.assertEqual(model.requests, [])

    def test_a_failing_model_leaves_the_rules_reading(self):
        taught = teacher.teach("bold condensed type, something unusual", model=FakeModel(error=OSError("refused")))
        self.assertEqual(taught.components["look"].value["headline_font"], "condensed")
        self.assertIn("refused", taught.notes[0])


class ReferenceAndFramesTests(unittest.TestCase):
    REFERENCE = {"kind": "reference_video", "shots": {"count": 30, "median_ms": 2400},
                 "usage": {"transitions_per_cut": 0.5}}

    def test_a_measured_reference_fills_what_the_words_did_not_say_and_the_words_win(self):
        taught = teacher.teach("icons and key words", reference=self.REFERENCE)
        self.assertEqual((taught.components["pace"].value["change_ms"], taught.components["pace"].source),
                         (2400, "reference video"))
        self.assertEqual(taught.components["transitions"].value["kind"], "soft")
        words_win = teacher.teach("a change every second", reference=self.REFERENCE)
        self.assertEqual(words_win.components["pace"].value["change_ms"], 1000)
        self.assertIn("your words decide the pace", " ".join(words_win.notes))

    def _frame(self, folder) -> str:
        import cv2
        import numpy as np
        image = np.zeros((90, 160, 3), dtype=np.uint8)
        image[:] = (118, 98, 16)  # BGR of the teal stage #106276
        path = str(Path(folder) / "frame.png")
        cv2.imwrite(path, image)
        return path

    def test_frames_are_measured_here_and_go_to_a_seeing_model_only_as_the_mode_allows(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-teach-frames-") as folder:
            frame = self._frame(folder)
            paid = FakeModel({"why": "cards and big words", "components": {
                "graphics": {"kinds": ["cards", "key_words"]}, "look": {"headline_font": "condensed"}}})
            local_video = teacher.teach("a change every 2 seconds", frames=[frame], vision=paid, mode="local",
                                        vision_side="paid")
            self.assertEqual(paid.requests, [], "a Local video sends no picture off the PC")
            self.assertIn("stayed on this PC", " ".join(local_video.notes))
            stage = local_video.components["look"].value["stage"]
            self.assertEqual(teacher.colour_name(stage), "teal")
            mixed = teacher.teach("a change every 2 seconds", frames=[frame], vision=paid, mode="mixed",
                                  vision_side="paid")
            self.assertEqual(len(paid.requests), 1)
            self.assertEqual(paid.requests[0]["images"], [frame])
            self.assertIn("cards", mixed.components["graphics"].value["kinds"])
            self.assertFalse(teacher.frames_allowed("local", "paid"))
            self.assertTrue(teacher.frames_allowed("local", "local"))


class CorrectionTests(unittest.TestCase):
    def test_any_line_can_be_corrected_in_his_own_words(self):
        taught = teacher.teach(EXAMPLE)
        fixed = teacher.correct(taught, "pace", "a change every 2 seconds")
        self.assertEqual((fixed.components["pace"].value["change_ms"], fixed.components["pace"].source),
                         (2000, "your correction"))
        self.assertEqual(taught.components["pace"].value["change_ms"], 1000, "the old breakdown is not changed")
        off = teacher.correct(fixed, "graphics", "none")
        self.assertEqual(off.components["graphics"].value, {"kinds": [], "density": "none"})
        self.assertEqual(off.components["graphics"].tools, [])
        look = teacher.correct(fixed, "look", "cream cards on navy with a gold accent")
        self.assertEqual((look.components["look"].value["paper"], look.components["look"].value["stage"],
                          look.components["look"].value["accent"]),
                         (teacher.COLOURS["cream"], teacher.COLOURS["navy"], teacher.COLOURS["gold"]))
        with self.assertRaises(TeachError):
            teacher.correct(fixed, "pace", "purple elephants")
        model = FakeModel({"why": "", "components": {"pace": {"change_ms": 4000}, "colour": {"grade": "cool"}}})
        by_model = teacher.correct(fixed, "pace", "like a calm river", model=model)
        self.assertEqual(by_model.components["pace"].value["change_ms"], 4000)
        self.assertEqual(by_model.components["colour"].value["grade"], "natural", "only the corrected line")
        self.assertEqual(list(model.requests[0]["schema"]["properties"]["components"]["properties"]), ["pace"])

    def test_set_value_checks_every_setting(self):
        taught = teacher.set_value(teacher.teach(EXAMPLE), "look", {"accent": "gold"})
        self.assertEqual(taught.components["look"].value["accent"], teacher.COLOURS["gold"])
        with self.assertRaises(TeachError):
            teacher.set_value(taught, "pace", {"change_ms": 10})
        with self.assertRaises(TeachError):
            teacher.set_value(taught, "graphics", {"kinds": ["holograms"]})
        with self.assertRaises(TeachError):
            teacher.set_value(taught, "nonsense", {})

    def test_a_breakdown_survives_its_data_and_bad_data_is_refused(self):
        taught = teacher.teach(EXAMPLE)
        data = json.loads(json.dumps(taught.to_dict()))
        again = Breakdown.from_dict(data)
        self.assertEqual(again.to_dict(), taught.to_dict())
        data["components"]["pace"]["value"]["change_ms"] = "fast"
        with self.assertRaises(TeachError):
            Breakdown.from_dict(data)
        with self.assertRaises(TeachError):
            Breakdown.from_dict({"components": {}, "base": "motion_graphics"})


class SaveTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-teach-save-")
        self.root = Path(self.temporary.name)
        self.library = TaughtStyles(self.root / "styles")

    def tearDown(self):
        self.temporary.cleanup()

    def test_his_style_is_saved_as_a_playbook_a_look_and_style_dna_in_versions(self):
        import edit_compile
        from style_dna import pace_for_shot
        from style_profiles import StyleProfileStore
        profiles = StyleProfileStore(self.root / "style_profiles")
        taught = teacher.teach(EXAMPLE + ", 3D spinning logo")
        first = self.library.save("My Clean Cards", taught, profiles=profiles)
        self.assertEqual((first["version"], first["playbook"]), (1, "taught_my_clean_cards"))
        book = edit_compile.playbooks(self.library.playbook_folder)["taught_my_clean_cards"]
        self.assertEqual(book["title"], "My Clean Cards")
        self.assertEqual(book["budgets"]["visual_changes_per_min"], 60)
        self.assertEqual(book["budgets"]["graphics_per_min"], 30)
        self.assertIn("cards", book["families"])
        self.assertIn("card_scene", book["moves"])
        self.assertEqual(book["look"]["motion_look"], "clean_cards")
        self.assertEqual(book["wishes"]["text_behind"], "key_moments")  # Decision 67 (was "title").
        self.assertEqual(book["text_behind"], {"where": "key_moments", "per_min": 3, "once": False,
                                               "min_gap_ms": 8000, "never_on_protected": True})
        look = self.library.look("My Clean Cards")
        self.assertEqual((look.palette["stage"], look.palette["accent"]), ("#0b4a5a", teacher.COLOURS["red"]))
        self.assertEqual((look.type["headline"].family, look.type["script"].family), ("Anton", "Mr Dafoe"))
        record = self.library.get("My Clean Cards")
        self.assertEqual(record["style_dna"]["pace"], pace_for_shot(teacher.MIN_SPEECH_CUT_MS))
        self.assertTrue(record["style_dna"]["hook"])
        # It is also a Learn style: Auto Edit can follow it, his words are its notes (they win, P08).
        self.assertEqual(profiles.names(), ["My Clean Cards"])
        self.assertEqual(profiles.style_dna("My Clean Cards"), record["style_dna"])
        self.assertEqual(profiles.notes("My Clean Cards"), taught.description)
        self.assertEqual(profiles.active("My Clean Cards")["profile"]["kind"], "taught")
        # What is not possible yet is written down for the coordinator.
        wishes = (self.library.folder / "wishes.md").read_text(encoding="utf-8")
        self.assertIn("| My Clean Cards | 3d spinning logo |", wishes)
        # A second save is a NEW version; the first stays as it was (P10).
        before = (self.library.folder / "my_clean_cards" / "v1.json").read_bytes()
        second = self.library.save("My Clean Cards", teacher.correct(taught, "pace", "a change every 3 seconds"),
                                   profiles=profiles)
        self.assertEqual(second["version"], 2)
        self.assertEqual(self.library.versions("My Clean Cards"), [1, 2])
        self.assertEqual((self.library.folder / "my_clean_cards" / "v1.json").read_bytes(), before)
        self.assertEqual(self.library.playbook("My Clean Cards")["budgets"]["visual_changes_per_min"], 20)
        self.assertEqual(len(profiles.versions("My Clean Cards")), 2)
        self.library.activate("My Clean Cards", 1)
        self.assertEqual(self.library.playbook("My Clean Cards")["budgets"]["visual_changes_per_min"], 60)

    def test_the_brain_finds_his_style_by_name_and_lists_it_as_a_quick_choice(self):
        self.library.save("My Clean Cards", teacher.teach(EXAMPLE))
        self.library.save("Ghar ka Sukoon", teacher.teach("calm pace, soft fades, warm look"))
        self.assertEqual(self.library.match("Edit this in my clean cards style, for Shorts"), "My Clean Cards")
        self.assertEqual(self.library.match("ghar ka sukoon jaisa banao"), "Ghar ka Sukoon")
        self.assertIsNone(self.library.match("make it warm"))
        self.assertEqual([choice["name"] for choice in self.library.quick_choices()],
                         ["Ghar ka Sukoon", "My Clean Cards"])
        self.assertEqual(self.library.quick_choices()[1]["playbook"], "taught_my_clean_cards")

    def test_a_bad_name_is_refused_and_nothing_is_written(self):
        with self.assertRaises(TeachError):
            self.library.save("bad/name", teacher.teach(EXAMPLE))
        with self.assertRaises(TeachError):
            self.library.save("", teacher.teach(EXAMPLE))
        self.assertFalse((self.library.folder / "index.json").exists())

    def test_an_urdu_name_gets_a_safe_file_name(self):
        saved = self.library.save("صاف کارڈ", teacher.teach(EXAMPLE))
        self.assertRegex(saved["playbook"], r"^taught_style_[0-9a-f]{8}$")
        self.assertEqual(self.library.names(), ["صاف کارڈ"])


class CommandTests(unittest.TestCase):
    def test_style_teach_and_style_save_run_on_the_fixtures_own_folder(self):
        import command_catalog
        import command_layer
        from command_fixtures import prepare
        command_catalog.install_commands()
        editor, args = prepare(command_layer.get("style.teach"))
        result = editor.style_teach(**args)
        self.assertEqual(result["components"]["pace"]["value"], {"change_ms": 1000})
        self.assertIn("Put title behind the speaker", result["summary"])
        self.assertEqual(editor.command_history[-1].id, "style.teach")
        editor, args = prepare(command_layer.get("style.save"))
        saved = editor.style_save(**args)
        self.assertEqual(saved["version"], 1)
        folder = Path(editor.style_teacher_folder)
        self.assertTrue(Path(saved["path"]).is_relative_to(folder))
        self.assertEqual(TaughtStyles(folder).get("My Clean Cards")["breakdown"]["components"]["pace"]["value"],
                         {"change_ms": 2000}, "the example's correction")
        self.assertTrue((folder.parent / "style_profiles" / "profiles.json").exists())
        self.assertTrue(command_layer.get("style.save").example["args"]["corrections"])


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-teach-panel-")
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def test_the_learn_panel_teaches_shows_the_table_corrects_a_line_and_saves(self):
        import ui_kit
        from learn_panel import TEACH_TIP, LearnPanel, TeachStyleDialog, profile_rows
        from style_profiles import StyleProfileStore
        store = StyleProfileStore(self.root / "style_profiles")
        panel = LearnPanel(lambda: store, memory=ui_kit.PanelMemory())
        self.assertTrue(panel.groups["learn"].body.isAncestorOf(panel.teach_button))
        self.assertEqual(panel.teach_button.toolTip(), TEACH_TIP)
        dialog = TeachStyleDialog(panel, store=store, references=store.names(), models=teacher.window_models(None))
        self.assertEqual(dialog.folder, self.root / "styles")
        self.assertFalse(dialog.buttons.button(dialog.buttons.StandardButton.Save).isEnabled())
        dialog.description.setPlainText(EXAMPLE)
        dialog.break_button.click()
        self.assertEqual(dialog.table.rowCount(), len(teacher.COMPONENTS))
        self.assertEqual([dialog.table.horizontalHeaderItem(column).text() for column in range(4)],
                         ["What I understood", "Tool", "Value", "How sure"])
        self.assertIn("every 1 s", dialog.table.item(0, 2).text())
        self.assertIn("Put title behind the speaker", dialog.table.item(3, 1).text())
        self.assertIn("1.9 s apart", dialog.notes.text())
        self.assertTrue(dialog.correct("pace", "a change every 2 seconds"))
        self.assertIn("every 2 s", dialog.table.item(0, 2).text())
        self.assertEqual(dialog.table.item(0, 3).text(), "your correction")
        self.assertFalse(dialog.correct("pace", "purple elephants"))
        self.assertIn("did not understand", dialog.status.text())
        dialog.name.setText("My Clean Cards")
        dialog.buttons.button(dialog.buttons.StandardButton.Save).click()
        self.assertEqual(dialog.saved["version"], 1)
        self.assertEqual(store.names(), ["My Clean Cards"])
        panel.refresh("My Clean Cards")
        self.assertEqual(panel.selected(), "My Clean Cards")
        self.assertEqual(profile_rows(store.active("My Clean Cards")["profile"])[0][1],
                         "your own description (Teach a Style)")
        self.assertEqual(TaughtStyles(self.root / "styles").names(), ["My Clean Cards"])

    def test_without_a_window_the_dialog_reads_by_rules_only(self):
        models = teacher.window_models(None)
        self.assertEqual((models["model"], models["vision"], models["mode"]), (None, None, "local"))
        self.assertIn("Rules only", models["note"])


if __name__ == "__main__":
    unittest.main()
