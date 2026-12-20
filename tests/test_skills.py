"""Skills (order of work step 15, docs/PHASE_C_SKILLS.md section 1): the format and its safety rules, the store
(install from a folder or a .zip, remove, list, get, the owner's on / off choice, export, the first-party skills),
progressive loading within a budget, the skill.* commands on their own fixture, Learn's style profile as a skill and
the example plans checked on their fixtures. Every store lives in a temporary data folder; no model is called."""

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import auto_plan
import command_catalog
import command_layer
from command_fixtures import FIXTURES, prepare
from project import clone_data
import skills
from skills import SkillError, SkillStore, for_plan, read_skill, write_skill

command_catalog.install_commands()

URDU = "یہ ایک بیان ہے جس میں ہم نماز کے بارے میں بات کریں گے اور سب کو سلام کہتے ہیں۔"
ARABIC = "بسم الله الرحمن الرحيم الحمد لله رب العالمين الرحمن الرحيم مالك يوم الدين"
HINDI = "नमस्ते दोस्तों आज हम बात करेंगे कि रोज़ वीडियो कैसे बनाएं और क्या सीखा"
TEXT = ("## When to use\nA talk.\n\n## Instructions\nCut the long pauses in one step.\n\n## Do\n- Keep the "
        "speaker's rhythm.\n\n## Don't\n- Don't cut inside a word.")


def manifest(ident="tight-cuts", **changes):
    data = {"id": ident, "name": ident.replace("-", " ").title(), "description": f"The {ident} skill.",
            "goals": ["clean_talk"], "languages": [], "version": "1.0", "cutroom_versions": ">=0.1",
            "requires": ["timeline.extract_many"], "use_when": "Testing.", "author": "Tests"}
    data.update(changes)
    return data


def example(goal="clean_talk", **changes):
    data = {"goal": goal, "summary": "Cut two pauses.", "steps": [
        {"cmd": "timeline.extract_many", "args": {"ranges": [[1000, 2000], [4000, 5000]]}, "reason": "Pauses."}]}
    data.update(changes)
    return data


class Folder(unittest.TestCase):
    """A temporary folder per test: skill sources in ``self.src``, a data folder in ``self.data``."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-test-skills-")
        self.root = Path(self.temporary.name)
        self.src, self.data = self.root / "src", self.root / "data"
        self.store = SkillStore(self.data)

    def tearDown(self):
        self.temporary.cleanup()

    def skill(self, ident="tight-cuts", text=TEXT, *, examples=(), prefer=None, **changes):
        return write_skill(self.src / ident, manifest(ident, **changes), text, examples=examples, prefer=prefer)


class FormatTests(Folder):
    def test_a_valid_skill_reads_with_every_part(self):
        folder = self.skill(examples=[example()], prefer={"prefer": ["timeline.extract_many"],
                                                          "avoid": ["transition.add"]}, languages=["ur", "en"])
        (folder / "recipes").mkdir()
        (folder / "recipes" / "pauses.cutroom-recipe.json").write_text(json.dumps(
            {"format": "cutroom-recipe", "version": 1, "name": "Pauses", "description": "",
             "steps": [{"cmd": "marker.add", "args": {"position_ms": 0, "name": "Start"}}]}), encoding="utf-8")
        skill = read_skill(folder)
        self.assertEqual((skill.id, skill.goals, skill.languages), ("tight-cuts", ("clean_talk",), ("ur", "en")))
        self.assertEqual(skill.requires, ("timeline.extract_many",))
        self.assertIn("Cut the long pauses", skill.text)
        self.assertEqual(skill.examples[0]["goal"], "clean_talk")
        self.assertEqual(skill.examples[0]["fixture"], "basic")
        self.assertEqual((skill.prefer, skill.avoid), (("timeline.extract_many",), ("transition.add",)))
        self.assertEqual(skill.recipes, ("pauses.cutroom-recipe.json",))
        self.assertEqual(skills.problems(folder), [])
        self.assertEqual(skill.summary()["examples"], 1)

    def test_a_skill_holds_no_code_links_or_large_files(self):
        for name in ("helper.py", "tool.EXE", "native.dll", "page.js", "run.bat", "setup.ps1"):
            with self.subTest(file=name):
                folder = self.skill(f"code-{Path(name).stem.lower()}")
                (folder / "examples").mkdir(exist_ok=True)
                (folder / "examples" / name).write_text("print('hello')", encoding="utf-8")
                with self.assertRaises(SkillError) as caught:
                    read_skill(folder)
                self.assertIn("program file", str(caught.exception))
        folder = self.skill("large")
        (folder / "notes.txt").write_bytes(b"x" * (2 * 1024 * 1024 + 1))
        self.assertTrue(any("larger than 2 MB" in p for p in skills.problems(folder)))

    def test_a_skill_cannot_grant_permissions_or_add_keys(self):
        folder = self.skill(permissions=["edit_project"], entry="main.py")
        found = skills.problems(folder)
        self.assertTrue(any("cannot grant permissions" in p for p in found), found)
        self.assertTrue(any("unknown key 'entry'" in p for p in found), found)

    def test_it_guides_only_within_the_registered_commands(self):
        cases = {
            "requires": (dict(requires=["clip.explode"]), "'clip.explode', which is not a registered command"),
            "example command": (dict(examples=[example(steps=[{"cmd": "clip.explode", "args": {}}])]),
                                "not a registered command"),
            "example argument": (dict(examples=[example(steps=[{"cmd": "timeline.extract_many",
                                                                "args": {"ranges": [], "speed": 2}}])]),
                                 "has no argument 'speed'"),
            "missing argument": (dict(examples=[example(steps=[{"cmd": "timeline.extract_many", "args": {}}])]),
                                 "needs the argument 'ranges'"),
            "not for the goal": (dict(examples=[example(steps=[{"cmd": "graphic.add", "args": {
                "graphic": "@graphic", "track_id": "v2", "start_ms": 0, "duration_ms": 1000}}])]),
                "does not offer for the goal 'clean_talk'"),
            "goal of the example": (dict(examples=[example(goal="polish")]), "is not one of the skill's goals"),
            "goal not text": (dict(examples=[example(goal=["clean_talk"])]), "is not one of the skill's goals"),
            "prefer": (dict(prefer={"prefer": ["clip.explode"]}), "not a registered command"),
            "prefer not ids": (dict(prefer={"prefer": [{"cmd": "x"}], "avoid": [["y"]]}), "a list of command ids"),
            "both": (dict(prefer={"prefer": ["clip.split"], "avoid": ["clip.split"]}), "both prefers and avoids"),
            "unknown goal": (dict(goals=["dance_video"]), "'dance_video', which is not an Auto Edit goal"),
        }
        for label, (changes, words) in cases.items():
            with self.subTest(case=label):
                examples, prefer = changes.pop("examples", ()), changes.pop("prefer", None)
                folder = self.skill(f"case-{label.replace(' ', '-')}", examples=examples, prefer=prefer, **changes)
                found = skills.problems(folder)
                self.assertTrue(any(words in p for p in found), found)
                with self.assertRaises(SkillError):
                    self.store.install(folder)
        self.assertEqual(self.store.list(), [], "Nothing refused was installed")

    def test_every_problem_is_reported_at_once_and_the_text_has_a_limit(self):
        folder = self.skill("many", text="x" * (skills.MAX_TEXT_CHARS + 1), name="", goals=[],
                            requires=["clip.explode"])
        found = skills.problems(folder)
        self.assertGreaterEqual(len(found), 4, found)
        self.assertTrue(any("12,000" in p for p in found), found)
        (folder / "SKILL.md").unlink()
        self.assertTrue(any("SKILL.md is missing" in p for p in skills.problems(folder)))
        self.assertTrue(any("not a skill folder" in p for p in skills.problems(self.root / "nowhere")))

    def test_a_skill_for_another_cutroom_version_is_refused_at_install(self):
        folder = self.skill(cutroom_versions=">=99.0")
        self.assertEqual(skills.problems(folder), [], "Readable")
        with self.assertRaisesRegex(SkillError, "for Cutroom >=99.0"):
            self.store.install(folder)
        found = skills.problems(self.skill("bad", cutroom_versions="~1"))
        self.assertTrue(any("cutroom_versions" in p for p in found), found)


class StoreTests(Folder):
    def test_install_list_get_and_the_owners_choice_are_kept_in_the_data_folder(self):
        skill = self.store.install(self.skill(examples=[example()]))
        self.assertTrue((self.data / "skills" / "tight-cuts" / "SKILL.md").is_file())
        self.assertTrue((self.data / "skills" / "state.json").is_file())
        self.assertTrue(skill.enabled, "On by default")
        self.assertFalse(skill.first_party)
        self.assertEqual([s.id for s in self.store.list()], ["tight-cuts"])
        self.store.set_enabled("tight-cuts", False)
        again = SkillStore(self.data)  # A new store over the same folder sees the choice.
        self.assertFalse(again.get("tight-cuts").enabled)
        self.assertEqual(again.enabled(), [])
        with self.assertRaisesRegex(SkillError, "already installed"):
            again.install(self.skill())
        replaced = again.install(self.skill(description="A new description."), replace=True, enable=False)
        self.assertEqual(replaced.description, "A new description.")
        with self.assertRaisesRegex(SkillError, "no skill"):
            again.get("not-here")
        with self.assertRaises(SkillError):
            again.set_enabled("not-here", True)

    def test_remove_takes_the_folder_and_its_state(self):
        self.store.install(self.skill())
        self.store.remove("tight-cuts")
        self.assertFalse((self.data / "skills" / "tight-cuts").exists())
        self.assertNotIn("tight-cuts", json.loads((self.data / "skills" / "state.json").read_text("utf-8"))["skills"])
        with self.assertRaises(SkillError):
            self.store.remove("tight-cuts")
        with self.assertRaises(SkillError):
            self.store.remove("../data")

    def test_export_and_install_from_the_zip_on_another_pc(self):
        self.store.install(self.skill(examples=[example()], prefer={"prefer": ["timeline.extract_many"]}))
        archive = self.store.export_zip("tight-cuts", self.root / "out" / "tight")
        self.assertEqual(archive.suffix, ".zip")
        with zipfile.ZipFile(archive) as bundle:
            self.assertIn("tight-cuts/skill.json", bundle.namelist())
            self.assertIn("tight-cuts/examples/1.json", bundle.namelist())
        other = SkillStore(self.root / "other-pc")
        skill = other.install(archive)
        self.assertEqual((skill.id, skill.prefer, len(skill.examples)), ("tight-cuts", ("timeline.extract_many",), 1))
        self.assertEqual(skill.text, self.store.get("tight-cuts").text)

    def test_unsafe_zips_are_refused_before_anything_is_written(self):
        def bundle(name, entries):
            path = self.root / f"{name}.zip"
            with zipfile.ZipFile(path, "w") as archive:
                for entry, data in entries:
                    archive.writestr(entry, data)
            return path
        good = [("s/skill.json", json.dumps(manifest("zipped"))), ("s/SKILL.md", TEXT)]
        link = zipfile.ZipInfo("s/link.md")
        link.external_attr = 0o120777 << 16
        cases = {"traversal": good + [("../escaped.md", "x")], "absolute": good + [("/abs.md", "x")],
                 "drive": good + [("C:/drive.md", "x")], "program": good + [("s/run.exe", "MZ")],
                 "link": good + [(link, "target")]}
        for name, entries in cases.items():
            with self.subTest(case=name):
                with self.assertRaisesRegex(SkillError, "unsafe path or link|program file"):
                    self.store.install(bundle(name, entries))
        self.assertFalse((self.root / "escaped.md").exists())
        self.assertEqual(self.store.list(), [])
        (self.root / "broken.zip").write_bytes(b"not a zip")
        with self.assertRaisesRegex(SkillError, "Not a valid .zip"):
            self.store.install(self.root / "broken.zip")
        with self.assertRaisesRegex(SkillError, "folder or a .zip"):
            self.store.install(self.root / "missing.txt")
        self.assertEqual(self.store.install(bundle("good", good)).id, "zipped", "One wrapping folder is fine")

    def test_a_skills_templates_go_into_the_template_library_and_stay(self):
        from template_format import TemplateStore, example_template
        folder = self.skill()
        (folder / "templates").mkdir()
        template = {**example_template("Lower third"), "id": "tpl-0123456789ab", "name": "Skill lower third"}
        (folder / "templates" / "lower.json").write_text(json.dumps(template), encoding="utf-8")
        from command_fixtures import _TINY_PNG
        (folder / "templates" / "lower.png").write_bytes(_TINY_PNG)
        skill = self.store.install(folder)
        self.assertEqual(skill.templates, ("tpl-0123456789ab",))
        library = TemplateStore(self.data / "templates")
        self.assertIn("tpl-0123456789ab", [item["id"] for item in library.list()])
        self.store.remove("tight-cuts")
        self.assertIn("tpl-0123456789ab", [item["id"] for item in library.list()], "Placed instances may use it")
        (folder / "templates" / "lower.json").write_text(json.dumps({**template, "name": ""}), encoding="utf-8")
        self.assertTrue(any(p.startswith("templates/lower.json") for p in skills.problems(folder)))

    def test_first_party_skills_install_once_and_never_overwrite_an_edit(self):
        bundled = self.root / "bundled"
        for ident in ("alpha", "beta", "gamma"):
            write_skill(bundled / ident, manifest(ident), TEXT)
        own = self.store.install(self.skill("gamma", description="The owner's own gamma."))
        self.assertEqual(sorted(self.store.first_party(bundled)), ["alpha", "beta"])
        self.assertTrue(self.store.get("alpha").first_party and self.store.get("alpha").enabled)
        self.assertEqual(self.store.get("gamma").description, own.description, "The owner's own skill stays")
        self.assertEqual(self.store.first_party(bundled), [], "Nothing new the second time")
        # alpha is edited by the owner, beta is switched off; then a new Cutroom brings new versions of both.
        (self.data / "skills" / "alpha" / "SKILL.md").write_text("## When to use\nMy own words.", encoding="utf-8")
        self.store.set_enabled("beta", False)
        for ident in ("alpha", "beta"):
            write_skill(bundled / ident, manifest(ident, version="2.0"), TEXT + "\n\nVersion two.")
        self.assertEqual(self.store.first_party(bundled), ["beta"])
        self.assertEqual(self.store.get("alpha").text, "## When to use\nMy own words.", "An edit is never overwritten")
        self.assertTrue(self.store.edited("alpha"))
        beta = self.store.get("beta")
        self.assertEqual((beta.version, beta.enabled), ("2.0", False), "Updated, keeping the owner's off")
        self.store.remove("beta")
        self.assertEqual(self.store.first_party(bundled), [], "A removed first-party skill stays removed")
        self.assertFalse((self.data / "skills" / "beta").exists())
        self.assertEqual(self.store.first_party(self.root / "no-such-folder"), [])

    def test_the_bundled_folder_is_in_the_repository_or_the_installed_app(self):
        self.assertEqual(skills.bundled_dir(), Path(skills.__file__).resolve().parent / "skills")
        with mock.patch.object(sys, "_MEIPASS", str(self.root), create=True):
            self.assertEqual(skills.bundled_dir(), self.root / "skills")

    def test_problems_names_every_installed_folder(self):
        self.store.install(self.skill())
        broken = self.data / "skills" / "broken"
        shutil.copytree(self.data / "skills" / "tight-cuts", broken)
        (broken / "run.py").write_text("x", encoding="utf-8")
        found = self.store.problems()
        self.assertEqual(found["tight-cuts"], [])
        self.assertTrue(found["broken"], "A hand-edited folder that breaks the rules is named")
        self.assertEqual([s.id for s in self.store.list()], ["tight-cuts"], "Only valid skills are listed")


class ProgressiveLoadingTests(Folder):
    def install(self, ident, text=TEXT, *, on=True, **changes):
        return self.store.install(self.skill(ident, text, **changes), enable=on)

    def test_names_of_the_enabled_skills_for_the_goal_then_the_text_of_at_most_two(self):
        self.install("one", description="First.")
        self.install("two", description="Second.")
        self.install("three", description="Third.")
        self.install("off", on=False)
        self.install("other-goal", goals=["captions"])
        selection = for_plan("clean_talk", self.store, budget_chars=skills.REMOTE_BUDGET)
        self.assertEqual(sorted(selection.listed), ["one", "three", "two"])
        self.assertEqual(len(selection.loaded), skills.MAX_LOADED)
        self.assertTrue(selection.text.startswith(skills.SKILLS_HEADING))
        for ident in ("one", "two", "three"):
            self.assertIn(f"({ident}): ", selection.text)
        self.assertNotIn("(off)", selection.text)
        self.assertNotIn("other-goal", selection.text)
        self.assertEqual(selection.text.count("[its full text follows]"), 2)
        self.assertEqual(selection.text.count("Cut the long pauses"), 2, "Two full texts")
        self.assertEqual(for_plan("documentary", self.store).text, "", "No skill for this goal: no section")
        self.assertEqual(for_plan("clean_talk", None).text, "")

    def test_choice_by_goal_match_then_language_then_the_owners_latest_choice(self):
        self.install("polish-first", goals=["polish", "clean_talk"])
        self.install("talk-later", goals=["clean_talk"])
        self.install("talk-urdu", goals=["clean_talk"], languages=["ur"])
        self.install("talk-english", goals=["clean_talk"], languages=["en"])
        ranked = for_plan("clean_talk", self.store).listed
        self.assertEqual(ranked[-1], "polish-first", "The goal is its second: it ranks last")
        self.assertEqual(ranked[0], "talk-english", "Without a language, the latest installed first")
        self.store.set_enabled("talk-later", True)  # The owner's latest choice.
        self.assertEqual(for_plan("clean_talk", self.store).listed[0], "talk-later")
        editor, refs = FIXTURES["basic"]()
        source = editor.project.clip(refs["v1a"]).source_id
        editor.set_source_transcript(source, [[0, 4000, URDU]])
        selection = for_plan("clean_talk", self.store, project=editor.project)
        self.assertEqual(selection.language, "ur")
        self.assertEqual(selection.listed[0], "talk-urdu", "The project's language comes before the latest choice")
        self.assertEqual(selection.loaded, ["talk-urdu", "talk-later"])
        self.assertIn("talk-english", selection.listed, "Listed ...")
        self.assertTrue(any("talk-english: not loaded, written for en" in note for note in selection.notes))
        self.assertEqual(for_plan("clean_talk", self.store, language="en").loaded[0], "talk-english")

    def test_chosen_skills_load_alone_in_their_order(self):
        for ident in ("one", "two", "three"):
            self.install(ident)
        selection = for_plan("clean_talk", self.store, chosen=["three", "one"], budget_chars=skills.REMOTE_BUDGET)
        self.assertEqual(selection.loaded, ["three", "one"])
        self.assertEqual(selection.listed[:2], ["three", "one"])
        self.assertEqual(for_plan("clean_talk", self.store, chosen=[]).loaded, [])

    def test_the_whole_text_stays_within_the_budget(self):
        long_text = "\n\n".join(f"## Part {n}\n" + "Keep every verse whole and the pause after it. " * 20
                                for n in range(10))
        self.assertGreater(len(long_text), 9000)
        self.install("short-three")
        self.install("long-one", long_text)
        self.install("long-two", long_text)  # Installed last: ranked first.
        local = for_plan("clean_talk", self.store, budget_chars=skills.LOCAL_BUDGET)
        self.assertLessEqual(len(local.text), skills.LOCAL_BUDGET)
        self.assertEqual(local.loaded, ["long-two", "short-three"],
                         "The first shortened at a paragraph; the next that fits whole after it")
        self.assertIn("did not fit this model's reading budget", local.text)
        self.assertTrue(any(note.startswith("long-one: not loaded") for note in local.notes), local.notes)
        self.assertEqual(local.text.count("[its full text follows]"), 2)
        self.assertNotIn("(long-one): The long-one skill. [its full text follows]", local.text)
        remote = for_plan("clean_talk", self.store, budget_chars=skills.REMOTE_BUDGET)
        self.assertLessEqual(len(remote.text), skills.REMOTE_BUDGET)
        self.assertEqual(remote.loaded, ["long-two", "long-one"])
        self.assertNotIn("did not fit", remote.text)
        tiny = for_plan("clean_talk", self.store, budget_chars=300)
        self.assertLessEqual(len(tiny.text), 300)

    def test_examples_for_the_goal_and_the_preferences_are_in_the_loaded_text(self):
        basic_steps = [{"cmd": "clip.split", "args": {"clip_id": "@v1a", "position_ms": 3000}, "reason": "A cut."}]
        polish = {"goal": "polish", "summary": "Fade the cuts.", "steps": [
            {"cmd": "audio.cut_fades", "args": {"fade_ms": 40}}]}
        self.install("shown", goals=["clean_talk", "polish"],
                     examples=[example(summary="Split the opening.", steps=basic_steps), polish],
                     prefer={"prefer": ["timeline.extract_many"], "avoid": ["transition.add"]})
        selection = for_plan("clean_talk", self.store)
        self.assertIn("Approved example plan (clean_talk): Split the opening.", selection.text)
        self.assertIn('clip.split {"clip_id": "<v1a>", "position_ms": 3000} - A cut.', selection.text)
        self.assertNotIn("Fade the cuts.", selection.text, "Only the examples for this goal")
        self.assertIn("Commands this skill prefers: timeline.extract_many.", selection.text)
        self.assertIn("Commands it avoids: transition.add.", selection.text)
        self.assertEqual((selection.prefer, selection.avoid), (["timeline.extract_many"], ["transition.add"]))

    def test_the_language_of_a_transcript_by_its_script(self):
        self.assertEqual(skills.script_language(URDU), "ur")
        self.assertEqual(skills.script_language(ARABIC), "ar")
        self.assertEqual(skills.script_language(HINDI), "hi")
        self.assertEqual(skills.script_language("Welcome back to the channel, today we talk about editing."), "en")
        self.assertEqual(skills.script_language("ok"), "", "Too few letters to say")
        self.assertEqual(skills.script_language(URDU + " " + ARABIC), "ur", "Urdu with an Arabic quotation")
        editor, _refs = FIXTURES["podcast"]()
        self.assertEqual(skills.project_language(editor.project), "en")
        self.assertEqual(skills.project_language(FIXTURES["basic"]()[0].project), "", "No transcript")

    def test_the_budget_by_where_the_model_runs(self):
        for ident in ("local", "ollama", "lmstudio"):
            self.assertEqual(skills.budget_for(ident), 8000, ident)
        for ident in ("anthropic", "openai", "scripted"):
            self.assertEqual(skills.budget_for(ident), 24000, ident)
        self.assertEqual(skills.budget_for(type("P", (), {"id": "local"})()), 8000)


class CommandTests(unittest.TestCase):
    def test_the_skill_commands_are_registered_on_the_skills_fixture_and_never_offered_to_models(self):
        for command_id in ("skill.list", "skill.enable", "skill.disable"):
            spec = command_layer.get(command_id)
            self.assertEqual((spec.example["fixture"], spec.example["expect"]), ("skills", "same"), command_id)
            self.assertFalse(spec.reversible)
            self.assertIn(command_id, auto_plan.NOT_FOR_MODELS)
        self.assertIn("skills", FIXTURES)

    def test_they_change_the_store_and_never_the_project(self):
        editor, refs = FIXTURES["skills"]()
        store = editor.skill_store
        self.assertNotEqual(store.data_dir, Path(os.environ.get("LOCALAPPDATA", "-")) / "Cutroom Local")
        before, depth = clone_data(editor.project), len(editor._undo)
        listed = command_layer.run(editor, "skill.list", {})
        self.assertEqual({item["id"]: item["enabled"] for item in listed},
                         {refs["skill"]: True, refs["skill_off"]: False})
        self.assertEqual(command_layer.run(editor, "skill.enable", {"skill_id": refs["skill_off"]}), refs["skill_off"])
        self.assertEqual(command_layer.run(editor, "skill.disable", {"skill_id": refs["skill"]}), refs["skill"])
        self.assertEqual({s.id: s.enabled for s in store.list()}, {refs["skill"]: False, refs["skill_off"]: True})
        self.assertEqual([item["id"] for item in command_layer.run(editor, "skill.list", {"goal": "polish"})],
                         [refs["skill_off"]])
        self.assertEqual(editor.project, before, "The project is unchanged")
        self.assertEqual(len(editor._undo), depth, "No undo step")
        self.assertEqual(editor.command_history[-1].id, "skill.list", "Logged like every command")
        with self.assertRaisesRegex(ValueError, "not an Auto Edit goal"):
            command_layer.run(editor, "skill.list", {"goal": "dance"})
        with self.assertRaises(SkillError):
            command_layer.run(editor, "skill.enable", {"skill_id": "missing-skill"})

    def test_examples_run_on_their_fixture_with_its_own_store(self):
        for command_id in ("skill.list", "skill.enable", "skill.disable"):
            editor, args = prepare(command_layer.get(command_id))
            self.assertIsNotNone(editor.skill_store)
            self.assertIsNotNone(getattr(editor, command_layer.get(command_id).method)(**args))
        editor, _refs = FIXTURES["basic"]()
        with self.assertRaisesRegex(ValueError, "skills are not open"):
            editor.skill_list()


class StyleProfileTests(Folder):
    def test_a_learned_profile_becomes_a_valid_skill_with_its_numbers_and_the_owners_notes(self):
        from style_profiles import profile_from_cuts
        profile = profile_from_cuts([2000, 4500, 6000, 9000, 12000, 15500], 18000, source="reference.mp4")
        folder = skills.from_style_profile({"number": 3, "profile": profile}, name="Fast Talk",
                                           notes="Jump cut every sentence.\nZoom 110% on punchlines.",
                                           folder=self.root / "made")
        skill = read_skill(folder)
        self.assertEqual(skill.id, "style-fast-talk")
        self.assertEqual(skill.name, "Fast Talk style")
        self.assertNotIn("captions", skill.goals)
        self.assertIn("clean_talk", skill.goals)
        self.assertIn(f"Aim for {profile['cuts_per_minute']} cuts a minute", skill.text)
        self.assertIn("Jump cut every sentence.\nZoom 110% on punchlines.", skill.text, "The notes keep their lines")
        for heading in ("## When to use", "## Instructions", "## Do", "## Don't"):
            self.assertIn(heading, skill.text)
        self.assertEqual(self.store.install(folder).id, "style-fast-talk")
        self.assertIn("style-fast-talk", for_plan("clean_talk", self.store).loaded)
        urdu = [read_skill(skills.from_style_profile(profile, name=name, folder=self.root / f"urdu-{n}")).id
                for n, name in enumerate(("تیز بیان", "آہستہ بیان"))]
        self.assertTrue(all(ident.startswith("style-") for ident in urdu), urdu)
        self.assertNotEqual(urdu[0], urdu[1], "Names in Urdu get ids of their own")

    def test_the_measured_tool_use_becomes_preferences_and_an_empty_profile_is_refused(self):
        from style_profiles import profile_from_project
        editor, _refs = FIXTURES["basic"]()
        profile = profile_from_project(editor.project)
        skill = read_skill(skills.from_style_profile(profile, name="Timeline", folder=self.root / "timeline"))
        self.assertIn("transition.add", skill.avoid, "No transitions in the reference")
        self.assertTrue(set(skill.prefer) | set(skill.avoid) <= set(command_layer.REGISTRY))
        long_notes = "Rule. " * 5000
        folder = skills.from_style_profile(profile, name="Long notes", notes=long_notes, folder=self.root / "long")
        self.assertLessEqual(len(read_skill(folder).text), skills.MAX_TEXT_CHARS)
        with self.assertRaisesRegex(SkillError, "no measured shots"):
            skills.from_style_profile({"shots": {"count": 0}})


class ExampleDryRunTests(unittest.TestCase):
    def test_an_example_plan_runs_on_its_fixture(self):
        podcast = {"goal": "podcast", "summary": "Follow the speaker.", "fixture": "podcast", "steps": [
            {"cmd": "multicam.cut_to_angle", "args": {"track_id": "@host_track", "at_ms": 0}},
            {"cmd": "multicam.cut_to_angle", "args": {"track_id": "@guest_track", "at_ms": 8000}},
            {"cmd": "multicam.cut_to_angle", "args": {"track_id": "@wide_track", "at_ms": 41000}},
            {"cmd": "audio.clip", "args": {"clip_id": "@guest_audio", "gain_db": 2.0}}]}
        self.assertEqual([step.error for step in skills.dry_run_example(podcast)], ["", "", "", ""])
        broken = {**podcast, "steps": [{"cmd": "multicam.cut_to_angle", "args": {"track_id": "@host_track",
                                                                                 "at_ms": 90000}},
                                       {"cmd": "audio.clip", "args": {"clip_id": "@nothing", "gain_db": 1.0}},
                                       {"cmd": "graphic.add", "args": {}}]}
        errors = [step.error for step in skills.dry_run_example(broken)]
        self.assertTrue(errors[0], "No angle under the playhead at 90 s")
        self.assertIn("unknown fixture reference", errors[1])
        self.assertIn("not one of the commands for the goal 'podcast'", errors[2])

    def test_check_examples_names_the_failing_steps_of_an_installed_skill(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-test-skills-") as folder:
            root = Path(folder)
            good = example(steps=[{"cmd": "timeline.extract", "args": {"start_ms": 1000, "end_ms": 2000}}])
            bad = example(steps=[{"cmd": "clip.split", "args": {"clip_id": "@v1a", "position_ms": 999999}}])
            skill = read_skill(write_skill(root / "s", manifest("checked"), TEXT, examples=[good, bad]))
            found = skills.check_examples(skill)
            self.assertEqual(len(found), 1, found)
            self.assertTrue(found[0].startswith("examples/2.json step 1 (clip.split)"), found)

    def test_the_podcast_fixture_has_three_angles_two_microphones_and_speaker_labels(self):
        editor, refs = FIXTURES["podcast"]()
        project = editor.project
        videos = [clip for clip in project.clips if project.track(clip.track_id).kind == "Video"]
        self.assertEqual(len(videos), 3)
        self.assertEqual({clip.track_id for clip in videos}, {"v1", "v2", refs["wide_track"]})
        text, _shortened = auto_plan.timeline_transcript(project)
        self.assertIn("[8.00-20.00] Guest: Thank you.", text)
        self.assertIn("[0.00-7.50] Host: Welcome back.", text)
        from subtitles import speakers
        self.assertEqual(speakers(project.source(refs["host_mic"]).transcript), ["Host"])


if __name__ == "__main__":
    unittest.main()
