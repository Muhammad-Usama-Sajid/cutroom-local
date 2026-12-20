"""The edit brain's test set and judge (task EVAL, 15 Nov 2026; review VALIDATE-R change #1).

Before it nobody could say whether the 4B model adds anything over the rules: there was no fixed task set, no
score and no blind pick. Now brain_eval.py plans golden tasks with every planner (rules only; A free; B choose by
ID; C story first), scores hard expectations (protected ranges untouched, the hook in time, the length, no music on
an Islamic video, the critic's must-rules) and soft ones (style, graphics, craft), measures how often the model only
repeats the rules or the first moment listed, and how stable it is when the moments are shuffled; brain_ab_pick.py
lets the owner pick the better of two results without being told which planner made which.
No network and no media files: the models are stand-ins and the two tiny tasks have no files.
"""

from copy import deepcopy
import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest import mock
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QLabel, QListWidget

import brain_ab_pick
import brain_eval
from brain_eval import Task

TALK = [[0, 2600, "Do you know how many years he was ill?"], [3000, 5600, "He was ill for eighteen years."],
        [6000, 8600, "But he never complained once."], [9000, 11600, "He kept his patience every day."],
        [19000, 21600, "His wealth was gone, his children were gone."], [22000, 24600, "Yet his heart was full."],
        [25000, 27600, "That is the lesson of patience."], [28000, 29800, "Remember it in your hardship."]]
MEDIA = {"pictures": {"make": "synthetic", "seconds": 12, "size": [1080, 1920]},
         "talk": {"make": "synthetic", "seconds": 30, "size": [1080, 1920], "audio": True, "transcript": TALK,
                  "protected": [[12, 18]]}}
TASKS = [Task(id="tiny-pictures", clips=[{"use": "pictures"}], name="Family", sequence=(1080, 1920),
              words="motion graphics", should={"style": "motion_graphics", "graphics": [1, 6]}),
         Task(id="tiny-talk", clips=[{"use": "talk"}], name="Bayan", sequence=(1080, 1920),
              words="reminder short", islamic=True, languages=["ur", "en"],
              must={"hook_within_s": 1.0, "length_s": [5, 40], "no_music": True},
              should={"style": "reminder_short", "hook_sentence": True})]
LISTED = re.compile(r"^(M\d+) \[", re.M)


def Editor_with_effect(project, kind: str):  # noqa: N802 - reads like the Editor it uses
    """A copy of ``project`` with one effect of ``kind`` added to its first clip."""
    from project import Editor
    editor = Editor(project)
    editor.add_effect(editor.project.clips[0].id, kind)
    return editor.project


class FirstListed:
    """A stand-in model with position bias: it always answers the first moment listed."""
    id, model = "fake", "first-listed"
    supports_images = False

    def __init__(self):
        self.last_usage = None
        self.calls = 0

    def pick(self, ids: list[str]) -> str:
        return ids[0]

    def complete_json(self, system, prompt, schema, **_options):
        self.calls += 1
        properties = schema.get("properties", {})
        self.last_usage = {"input": len(prompt) // 4, "output": 20}
        if "outline" in properties:
            return {"outline": "Open on the strongest moment, then build, then close."}
        if "hook" in properties:
            chosen = self.pick(LISTED.findall(prompt))
            return {"why": "It is the strongest.", "message": "", "hook": chosen, "emphasis": [chosen]}
        if "steps" in properties:
            return {"summary": "Nothing to change.", "steps": []}
        return {}


class ByContent(FirstListed):
    """A stand-in model that picks by what a moment is (its ID), wherever it is listed."""
    model = "by-content"

    def pick(self, ids: list[str]) -> str:
        return sorted(ids, key=lambda ident: int(ident[1:]))[-1]


class RunnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-brain-eval-test-")
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def run_eval(self, model, planners=("rules", "free", "choose", "outline"), run_id="test"):
        return brain_eval.run(TASKS, MEDIA, list(planners), model, model_name="fake", shuffles=1, frames=False,
                              out_dir=self.root / "results", review_dir=self.root / "review",
                              media_dir=self.root / "media", vision=False, run_id=run_id, progress=lambda *_: None)

    def test_every_planner_is_scored_and_the_run_is_written(self):
        self.assertEqual(brain_eval.planner_names()[:2], ["rules", "free"])
        self.assertIn("choose", brain_eval.planner_names())
        model = FirstListed()
        result = self.run_eval(model)
        written = json.loads((self.root / "results" / "test.json").read_text(encoding="utf-8"))
        self.assertEqual(written["format"], brain_eval.FORMAT)
        self.assertEqual(len(written["records"]), 8)
        for record in written["records"]:
            self.assertNotIn("error", record, record)
            self.assertIn("hard", record)
            self.assertTrue(0 <= record["soft_score"] <= 1)
        talk = {record["planner"]: record for record in result["records"] if record["task"] == "tiny-talk"}
        for planner in ("rules", "choose", "outline"):
            checks = {item["check"]: item for item in talk[planner]["hard"]}
            self.assertTrue(checks["protected untouched"]["passed"], checks)
            self.assertIn("no music added", checks)
            self.assertIn("hook within 1 s", checks)
        self.assertEqual(talk["rules"]["calls"], 0, "Rules only: no model call")
        self.assertEqual(talk["choose"]["calls"], 1, "B: one closed question (the shuffled repeat counts apart)")
        self.assertEqual(talk["outline"]["calls"], 2, "C: the outline, then the closed question")
        self.assertGreaterEqual(talk["free"]["calls"], 1)
        self.assertEqual(talk["choose"]["choices"]["style"], "reminder_short")
        self.assertIsNone(talk["rules"]["choices"]["hook_agrees"], "The rules chose: no agreement to measure")
        summary = result["summary"]
        self.assertEqual(list(summary), ["rules", "free", "choose", "outline"])
        self.assertEqual(summary["choose"]["hook_first_listed"], 1.0)
        table = (self.root / "results" / "test.txt").read_text(encoding="utf-8")
        self.assertIn("hook=rules", table)
        self.assertIn("tiny-talk", table)

    def test_a_model_that_answers_the_first_listed_moment_is_caught(self):
        biased = self.run_eval(FirstListed(), ("choose",), "biased")["records"]
        steady = self.run_eval(ByContent(), ("choose",), "steady")["records"]
        biased_talk = next(item for item in biased if item["task"] == "tiny-talk")
        self.assertEqual(biased_talk["choices"]["hook_agrees"], True, "Its first-listed answer is the rules' hook")
        rates = [item["stability"]["rate"] for item in biased if item["stability"]["asked"]]
        self.assertTrue(rates and min(rates) < 1.0, "Shuffled, the first-listed answer changes")
        steady_rates = [item["stability"]["rate"] for item in steady if item["stability"]["asked"]]
        self.assertEqual(steady_rates, [1.0] * len(steady_rates))
        self.assertTrue(steady_rates)

    def test_a_stopped_run_keeps_its_results_and_resumes(self):
        first = self.run_eval(FirstListed(), ("rules",))
        self.assertEqual(len(first["records"]), 2)
        self.assertTrue(first["complete"])
        model = FirstListed()
        with mock.patch.object(brain_eval, "run_one", wraps=brain_eval.run_one) as planned:
            second = self.run_eval(model, ("rules", "choose"))
        self.assertEqual(sorted(call.args[1] for call in planned.call_args_list), ["choose", "choose"],
                         "Only the results not measured yet are planned")
        self.assertEqual(len(second["records"]), 4)
        saved = json.loads((self.root / "results" / "test.json").read_text(encoding="utf-8"))
        self.assertEqual(len(saved["records"]), 4)

    def test_a_missing_media_file_skips_the_task_with_the_reason(self):
        media = {"gone": {"file": "test_media/no-such-file.mp4"}}
        task = Task(id="gone", clips=[{"use": "gone"}])
        result = brain_eval.run([task], media, ["rules"], None, frames=False, out_dir=self.root / "results",
                                review_dir=self.root / "review", media_dir=self.root / "media", vision=False,
                                run_id="gone", progress=lambda *_: None)
        self.assertIn("no-such-file.mp4 is not on this PC", result["records"][0]["skipped"])
        self.assertIn("Tasks skipped", (self.root / "results" / "gone.txt").read_text(encoding="utf-8"))

    def test_a_model_planner_without_a_model_is_skipped(self):
        editor = brain_eval.build_project(TASKS[0], MEDIA, self.root)
        record = brain_eval.run_one(TASKS[0], "choose", None, editor.project, data_dir=self.root)
        self.assertEqual(record["skipped"], "this planner needs a model")


class ScoringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def talk(self):
        return brain_eval.build_project(TASKS[1], MEDIA, Path(tempfile.gettempdir()))

    def test_protected_material_must_stay_exactly_as_it_was(self):
        editor = self.talk()
        base = editor.project
        self.assertEqual(brain_eval.protected_problems(base, deepcopy(base)), [])
        cut = deepcopy(base)
        cut.clips[0].duration_ms = 15000  # The clip now ends inside the protected 12-18 s.
        self.assertIn("it was cut", " ".join(brain_eval.protected_problems(base, cut)))
        self.assertEqual(brain_eval.protected_problems(base, cut, derived=False)[0][:8], "talk.mp4")
        removed = deepcopy(base)
        removed.clips[0].duration_ms = 10000
        self.assertTrue(brain_eval.protected_problems(base, removed), "Left out of the main timeline: a cut")
        self.assertEqual(brain_eval.protected_problems(base, removed, derived=True), [],
                         "A new sequence may leave a protected part out completely")
        fast = deepcopy(base)
        fast.clips[0].speed = 1.5
        fast.clips[0].duration_ms = 20000
        self.assertIn("1.5x speed", " ".join(brain_eval.protected_problems(base, fast)))
        from effects import Graphic
        from project import Editor, Source
        over = Editor(base)
        track = over.add_track("Video")
        over.add_graphic(Graphic(kind="text", text="Patience", x=100, y=100, width=800, height=200, font_size=60,
                                 color="#ffffff"), track, 13000, 2000)
        self.assertIn("a graphic is shown over the protected part",
                      " ".join(brain_eval.protected_problems(base, over.project)))
        music = Editor(base)
        song = music.add_source(Source(uuid.uuid4().hex, "C:/cutroom-fixture/song.wav", "song.wav", "Audio", 60000,
                                       False, True))
        music.add_clip(song, "a1", start_ms=0, in_ms=0, duration_ms=30000)
        self.assertIn("sound was added", " ".join(brain_eval.protected_problems(base, music.project)))
        self.assertEqual(brain_eval.added_sound(base, music.project), ["song.wav"])
        self.assertEqual(brain_eval.added_graphics(base, over.project), (1, 0))

    def test_a_punch_in_counts_only_where_it_frames_the_protected_part(self):
        from effects import Keyframe
        base = self.talk().project
        for start, end, touched in ((3000, 6000, False), (13000, 15000, True)):
            zoomed = Editor_with_effect(base, "transform")
            effect = zoomed.clips[0].effects[-1]
            effect.keyframes["scale"] = [Keyframe(start, 1.0, "hold"), Keyframe(start + 1, 1.2, "hold"),
                                         Keyframe(end, 1.0, "hold")]
            problems = brain_eval.protected_problems(base, zoomed)
            self.assertEqual(any("zoom or move" in item for item in problems), touched, (start, problems))
        steady = Editor_with_effect(base, "color")
        self.assertEqual(brain_eval.protected_problems(base, steady), [], "A colour grade is not a zoom")

    def test_the_hook_and_a_sentence_start_are_measured_on_the_timeline(self):
        base = self.talk().project
        self.assertEqual(brain_eval.first_speech_or_text_ms(base), 0)
        self.assertTrue(brain_eval.hook_on_sentence(base))
        late = deepcopy(base)
        late.clips[0].in_ms, late.clips[0].duration_ms = 1500, 20000  # Starts inside the first sentence.
        self.assertFalse(brain_eval.hook_on_sentence(late))
        quiet = deepcopy(base)
        quiet.clips[0].start_ms = 2500
        self.assertEqual(brain_eval.first_speech_or_text_ms(quiet), 2500)
        task = Task(id="t", clips=[], must={"hook_within_s": 1.0, "length_s": [5, 20]})
        scored = brain_eval.score(task, base, quiet, quiet, plan=None, findings=[], faces_checked=False,
                                  captured={}, seconds=1.0, answers=[], derived=False)
        missed = {item["check"] for item in scored["hard"] if not item["passed"]}
        self.assertEqual(missed, {"hook within 1 s", "length 5-20 s"})
        checks = {item["check"]: item for item in scored["hard"]}
        self.assertTrue(checks["protected untouched"]["passed"], "Moved whole, in one piece: untouched")

    def test_urdu_words_the_model_invented_are_counted(self):
        base = self.talk().project
        self.assertEqual(brain_eval.unknown_urdu([{"title": {"ur": "گھر کی رونق", "en": "Home"}}], base), [])
        found = brain_eval.unknown_urdu([{"title": {"ur": "زرنگوشی بلاٹا"}}, ["زرنگوشی"]], base)
        self.assertEqual(found, ["زرنگوشی", "بلاٹا"])


class TaskFileTests(unittest.TestCase):
    def test_the_golden_tasks_cover_what_the_owner_makes(self):
        media, tasks = brain_eval.load_tasks()
        ids = [task.id for task in tasks]
        self.assertGreaterEqual(len(tasks), 18)
        self.assertEqual(len(ids), len(set(ids)))
        goals = {task.goal for task in tasks}
        self.assertTrue({"polish", "daily_short", "clean_talk", "captions"} <= goals)
        protected = [task for task in tasks if any(media[clip["use"]].get("protected") for clip in task.clips)]
        self.assertGreaterEqual(len(protected), 3, "Recitation tasks: nothing may touch it")
        self.assertTrue(all(task.islamic for task in protected))
        shorts = [task for task in tasks if task.goal == "daily_short"]
        self.assertTrue(shorts and all(task.must.get("hook_within_s") and task.must.get("length_s")
                                       for task in shorts))
        words = " ".join(task.words for task in tasks)
        self.assertRegex(words, "[\u0600-\u06FF]", "An instruction in Urdu script")
        self.assertIn("simple", words)
        self.assertIn("motion graphics", words)
        self.assertIn("warm for Reels", words)
        for spec in media.values():
            if spec.get("external"):
                self.assertFalse(Path(spec["file"]).resolve().is_relative_to(brain_eval.REPO), spec)

    def test_no_task_uses_media_whose_licence_forbids_ai_evaluation(self):
        manifest = json.loads((brain_eval.REPO / "tests" / "golden_media.json").read_text(encoding="utf-8"))
        barred = {entry["path"] for entry in manifest["files"]
                  if "not-for-ai-model-training-or-evaluation" in entry.get("restrictions", [])}
        self.assertTrue(barred)
        media, _tasks = brain_eval.load_tasks()
        used = set()
        for spec in media.values():
            used.add(spec.get("file", ""))
            used.add(spec.get("picture", ""))
            used.update(item[0] for item in spec.get("audio") or [])
        self.assertEqual(used & barred, set())


def write_run(root: Path) -> dict:
    """A brain_eval run record with frames for two planners on one task."""
    records = []
    for planner, colour in (("rules", "#336699"), ("choose", "#996633")):
        folder = root / "review" / "run1" / "tiny" / planner
        folder.mkdir(parents=True)
        frames = []
        for number in range(1, 5):
            picture = QImage(64, 36, QImage.Format.Format_RGB32)
            picture.fill(QColor(colour))
            picture.save(str(folder / f"f{number}.jpg"))
            frames.append(f"f{number}.jpg")
        records.append({"task": "tiny", "planner": planner, "hard": [], "soft_score": 1.0, "length_s": 12.0,
                        "frames": frames, "frames_dir": str(folder)})
    return {"id": "run1", "review_dir": str(root / "review" / "run1"), "tasks": ["tiny"], "records": records,
            "task_info": [{"id": "tiny", "about": "A tiny family clip.", "words": "motion graphics"}]}


class PickTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-brain-pick-")
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def test_pairs_are_blind_and_the_pick_and_reason_are_kept(self):
        folder = brain_ab_pick.make_pairs(write_run(self.root), [("rules", "choose")])
        pairs = brain_ab_pick.load_pairs(folder)
        self.assertEqual([pair["id"] for pair in pairs], ["tiny--rules-vs-choose"])
        pair = pairs[0]
        self.assertEqual(sorted(side["planner"] for side in pair["sides"].values()), ["choose", "rules"])
        self.assertTrue((Path(pair["folder"]) / pair["sides"]["left"]["frames"][0]).is_file())
        dialog = brain_ab_pick.BrainPickDialog(self.root / "data", folder)
        try:
            shown = " ".join([dialog.windowTitle()] + [label.text() for label in dialog.findChildren(QLabel)]
                             + [dialog.list.item(row).text() for row in range(dialog.list.count())]
                             + [button.text() for button in dialog.pick_buttons.values()])
            for name in ("rules", "choose", "B:", "planner A"):
                self.assertNotIn(name, shown, "The dialog never says which planner made which edit")
            self.assertIn("0 of 1 pairs picked", dialog.summary.text())
            self.assertFalse(dialog.views["left"].frames[0].pixmap().isNull())
            dialog.reason.setText("calmer, the title is easy to read")
            entry = dialog.choose("left")
            self.assertEqual(entry["winner"], pair["sides"]["left"]["planner"])
            self.assertEqual(entry["reason"], "calmer, the title is easy to read")
            stored = json.loads((self.root / "data" / brain_ab_pick.PICKS_FILE).read_text(encoding="utf-8"))
            self.assertEqual(stored["picks"]["tiny--rules-vs-choose"]["loser"],
                             pair["sides"]["right"]["planner"])
            self.assertIn(f"Wins: {entry['winner']} 1", dialog.summary.text(), "All picked: the tally is shown")
            self.assertIn("(picked)", dialog.list.item(0).text())
        finally:
            dialog.close()
            dialog.deleteLater()
        self.assertEqual(len(dialog.findChildren(QListWidget)), 1)

    def test_the_tally_waits_until_every_pair_is_picked(self):
        store = brain_ab_pick.PickStore(self.root / "data")
        pairs = [{"id": f"p{number}", "run": "r", "task": "t", "sides": {"left": {"planner": "rules"},
                                                                          "right": {"planner": "choose"}}}
                 for number in range(2)]
        store.pick(pairs[0], "right", "more alive")
        text = brain_ab_pick.tally_text(store.tally(pairs))
        self.assertIn("1 of 2 pairs picked", text)
        self.assertNotIn("choose", text)
        store.pick(pairs[1], "same")
        self.assertEqual(store.tally(pairs)["wins"], {"choose": 1})
        self.assertIn("about the same: 1", brain_ab_pick.tally_text(store.tally(pairs)))
        with self.assertRaises(ValueError):
            store.pick(pairs[0], "A")
        moved = dict(pairs[0], run="another run")
        self.assertIsNone(store.pick_for(moved), "A pick belongs to the run it was made on")
        self.assertEqual(brain_ab_pick.blind_sides("x", "a", "b"), brain_ab_pick.blind_sides("x", "a", "b"))
        orders = {brain_ab_pick.blind_sides(f"pair-{number}", "a", "b") for number in range(16)}
        self.assertEqual(len(orders), 2, "Not the same side for every pair")

    def test_the_data_folder_is_never_the_app_s_own_in_tests(self):
        with mock.patch.dict(os.environ, {"CUTROOM_DATA_DIR": str(self.root / "data")}):
            self.assertEqual(brain_ab_pick.default_data_dir(), self.root / "data")


if __name__ == "__main__":
    unittest.main()
