""""Vidu noticed" suggestions, the inbox and the "What's improving" report (order of work step 10, Phase A; owner's
Build Addendum r3 section 12.3): a card only after the same correction 3 times in 2 projects (never after one review),
spellings after one correction, recurring self-check problems, rules that do not seem to help, rejected cards that
return only with twice the evidence, Remind Later until the next session, approval into a rule or a memory, a limit
of new cards per session, and the report's numbers."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import vidu_suggestions
from ai_learning import Learning
from auto_plan import Plan, Step, ToolMemory
from rules_engine import RuleStore
from vidu_memory import MemoryStore
from vidu_suggestions import RunLog, Suggestions, improving


class SuggestionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-suggestions-")
        self.data = Path(self.temporary.name)
        self.learning = Learning(self.data)
        self.rules = RuleStore(self.data / "vidu")
        self.memory = MemoryStore(self.data / "vidu")
        self.runs = RunLog(self.data / "vidu")
        self.suggestions = Suggestions(self.data / "vidu", self.learning, self.rules, self.memory, self.runs)

    def tearDown(self):
        self.temporary.cleanup()

    def unticked(self, project: str, cmd: str = "transition.add", times: int = 1):
        for number in range(times):
            plan = Plan("clean_talk", "s", [Step("timeline.extract", {"start_ms": 0, "end_ms": 500}, "pause", 0.9),
                                           Step(cmd, {"start_ms": 1000 * (number + 1)}, "a soft transition", 0.5)])
            self.learning.record_plan(plan, [0], project=project, project_id=project.lower().replace(" ", "-"),
                                      sequence="Sequence 1")

    def followup(self, project: str, cmd: str = "clip.move", args=None, times: int = 1):
        for _ in range(times):
            self.learning.record_followup("clean_talk", cmd, project=project,
                                          project_id=project.lower().replace(" ", "-"), at_ms=2000,
                                          args=args if args is not None else {"clip_id": "c1", "start_ms": 2000})

    def card(self, card_id: str):
        return next((card for card in self.suggestions.all() if card.id == card_id), None)

    def test_a_card_needs_three_corrections_in_two_projects(self):
        self.unticked("Talk 1", times=3)
        self.assertEqual(self.suggestions.all(), [], "Three times in ONE project is not a pattern yet")
        self.unticked("Talk 2")
        card = self.card("avoid:clean_talk:transition.add")
        self.assertIsNotNone(card)
        self.assertEqual((card.kind, card.target, card.count, card.projects), ("avoid", "rule", 4, 2))
        self.assertEqual(card.sentence, "You unticked 'Add transition' 4 times in 2 projects when Clean a talk proposed it.")
        self.assertEqual(card.proposal["action"], {"avoid_command": "transition.add"})
        self.assertEqual(card.proposal["scope"], {"type": "goal", "value": "clean_talk"})
        self.assertEqual(card.scope_text(), "the goal 'Clean a talk'")
        self.assertEqual([item["project"] for item in card.evidence], ["Talk 1", "Talk 1", "Talk 1", "Talk 2"])
        self.assertEqual(card.evidence[-1]["at_ms"], 1000)
        self.assertIn("Add transition", card.plain_rule())
        self.assertIn('"avoid_command": "transition.add"', card.exact())
        self.followup("Talk 1", times=2)
        self.followup("Talk 3")
        add = self.card("add:clean_talk:clip.move")
        self.assertEqual((add.kind, add.proposal["kind"], add.proposal["action"]),
                         ("add", "procedure", {"add_command": "clip.move", "args": {"clip_id": "c1", "start_ms": 2000}}))
        self.assertEqual(add.sentence, "After Clean a talk, you added 'Move clip' by hand 3 times in 2 projects.")

    def test_one_plan_counts_once_however_many_proposals_or_edits(self):
        """Reviewer's finding 2: a plan with three unticked splits is one correction, three hand edits after one
        plan are one correction; three plans in three projects still make the cards, one evidence item a plan."""
        for project in ("Talk 1", "Talk 2"):
            plan = Plan("clean_talk", "s", [Step("clip.split", {"clip_id": "c", "position_ms": ms}, "a guess", 0.3)
                                            for ms in (1000, 2000, 3000)])
            run = self.learning.record_plan(plan, [], project=project, project_id=project.lower(), sequence="S")
            for _ in range(3):
                self.learning.record_followup("clean_talk", "clip.move", run=run, project=project,
                                              project_id=project.lower(), at_ms=2000, args={"clip_id": "c"})
        self.assertEqual(self.suggestions.all(), [], "Six unticked proposals and six hand edits, but two plans")
        plan = Plan("clean_talk", "s", [Step("clip.split", {"clip_id": "c", "position_ms": 500}, "a guess", 0.3)])
        run = self.learning.record_plan(plan, [], project="Talk 3", project_id="talk-3", sequence="S")
        self.learning.record_followup("clean_talk", "clip.move", run=run, project="Talk 3", project_id="talk-3",
                                      at_ms=700, args={"clip_id": "c"})
        avoid = self.card("avoid:clean_talk:clip.split")
        self.assertEqual((avoid.count, avoid.projects), (3, 3))
        self.assertEqual([item["at_ms"] for item in avoid.evidence], [1000, 1000, 500], "One evidence item a plan")
        add = self.card("add:clean_talk:clip.move")
        self.assertEqual((add.count, add.projects), (3, 3))
        self.assertEqual(add.sentence, "After Clean a talk, you added 'Move clip' by hand 3 times in 3 projects.")

    def test_approve_reject_edit_and_remind_later(self):
        self.unticked("Talk 1", times=2)
        self.unticked("Talk 2")
        card = self.card("avoid:clean_talk:transition.add")
        rule = self.suggestions.approve(card)
        self.assertEqual((rule.source, rule.kind, rule.action), ("suggestion", "preference", {"avoid_command": "transition.add"}))
        self.assertIn("Vidu noticed", rule.basis)
        self.assertIn(rule.id, [item.id for item in self.rules.rules()])
        self.unticked("Talk 3", times=3)
        self.assertIsNone(self.card(card.id), "Approved: not suggested again, however often it recurs")
        self.followup("Talk 1", times=2)
        self.followup("Talk 2")
        add = self.card("add:clean_talk:clip.move")
        self.suggestions.reject(add)
        self.assertIsNone(self.card(add.id))
        self.followup("Talk 2", times=2)
        self.assertIsNone(self.card(add.id), "5 corrections: not yet twice the 3 it had")
        self.followup("Talk 3")
        back = self.card(add.id)
        self.assertEqual(back.count, 6, "Twice the evidence: proposed again")
        edited = self.suggestions.approve(back, {"name": "Always move the first clip", "description": "My words."})
        self.assertEqual((edited.name, edited.description, edited.action["add_command"]),
                         ("Always move the first clip", "My words.", "clip.move"))
        self.followup("Talk 4", cmd="clip.remove", times=2)
        self.followup("Talk 5", cmd="clip.remove")
        later = self.card("add:clean_talk:clip.remove")
        self.suggestions.later(later)
        self.assertIsNone(self.card(later.id), "Remind later: not this session")
        with mock.patch.object(vidu_suggestions, "SESSION", "another"):
            self.assertIsNotNone(self.card(later.id), "The next session shows it again")

    def test_a_spelling_correction_is_a_memory_card_after_one_time(self):
        card = self.suggestions.note_spelling("Jinah", "Jinnah", project="Talk 1", at_ms=1200,
                                              before="Jinah said", after="Jinnah said", pictures=["C:/x/a.jpg"])
        self.assertEqual((card.id, card.kind, card.target), ("spelling:jinah->jinnah", "spelling", "memory"))
        self.assertIn('"Jinah" is spelled "Jinnah"', card.sentence)
        self.assertEqual(card.evidence[0]["what"], "'Jinah said' -> 'Jinnah said'")
        again = self.suggestions.note_spelling("Jinah", "Jinnah", project="Talk 2", before="x Jinah", after="x Jinnah")
        self.assertEqual((again.count, len(again.evidence)), (2, 2), "The same card gathers the evidence")
        self.assertEqual([item.id for item in self.suggestions.inbox()], [card.id])
        preview = self.suggestions.preview(card, None)
        self.assertTrue(preview["ok"] and preview["lines"])
        stored = self.suggestions.approve(card)
        self.assertEqual((stored.kind, stored.data["right"], stored.data["wrong"], stored.source),
                         ("spelling", "Jinnah", ["Jinah"], "correction"))
        self.assertEqual(self.suggestions.inbox(), [])
        self.assertIsNone(self.suggestions.note_spelling("Jinah", "Jinnah"), "Remembered already")
        rejected = self.suggestions.note_spelling("Ahmad", "Ahmed")
        self.suggestions.reject(rejected)
        self.assertIsNone(self.suggestions.note_spelling("Ahmad", "Ahmed"), "Rejected: not asked again")

    def test_recurring_problems_and_rules_that_do_not_help(self):
        for project in ("Talk 1", "Talk 2", "Talk 2"):
            self.runs.append({"type": "run", "run": f"run-{project}", "goal": "captions", "project": project,
                              "project_id": project.lower(), "outcome": "ready",
                              "findings": {"starter.captions.reading_speed": 2},
                              "examples": {"starter.captions.reading_speed": ["The caption at 00:01 needs 30 cps"]}})
        card = self.card("recurring:captions:starter.captions.reading_speed")
        self.assertIsNotNone(card)
        self.assertEqual(card.proposal["action"], {"instruction": "check:starter.captions.reading_speed"})
        self.assertIn("3 runs of Captions (2 projects)", card.sentence)
        self.assertIn("2 problem(s): The caption at 00:01 needs 30 cps", card.evidence[0]["what"])
        rule = self.suggestions.approve(card)
        self.assertEqual((rule.kind, rule.scope), ("procedure", {"type": "goal", "value": "captions"}))
        # A suggested rule whose correction keeps happening after it was approved: retire it.
        self.followup("Talk 1", times=2)
        self.followup("Talk 2")
        added = self.suggestions.approve(self.card("add:clean_talk:clip.move"))
        self.assertEqual(self.suggestions.all(), [], "Everything decided")
        import time
        time.sleep(1.1)  # The corrections after approval must be later than the rule's creation stamp (seconds).
        self.followup("Talk 1", times=2)
        self.followup("Talk 3")
        retire = self.card(f"retire:{added.id}")
        self.assertIsNotNone(retire)
        self.assertEqual((retire.kind, retire.target, retire.count), ("retire", "retire", 3))
        self.assertIn("does not seem to help", retire.sentence)
        self.assertFalse(self.suggestions.approve(retire).active, "Approving the retirement switches the rule off")
        self.assertTrue(self.rules.get(added.id).status == "disabled")

    def test_the_inbox_shows_a_few_new_cards_per_session(self):
        for number in range(5):
            cmd = ("transition.add", "clip.split", "clip.move", "clip.nudge", "clip.slip")[number]
            self.unticked("Talk 1", cmd=cmd, times=2 + number)
            self.unticked("Talk 2", cmd=cmd)
        self.assertEqual(len(self.suggestions.all()), 5)
        inbox = self.suggestions.inbox()
        self.assertEqual(len(inbox), vidu_suggestions.SESSION_LIMIT)
        self.assertEqual([card.count for card in inbox], [7, 6, 5], "Most evidence first")
        fresh = self.suggestions.announce()
        self.assertEqual([card.id for card in fresh], [card.id for card in inbox])
        self.assertEqual(self.suggestions.announce(), [], "Announced once per session")

    def test_the_improving_report(self):
        tools = ToolMemory(self.data)
        tools._write({"seen": ["clip.split", "effect.add"], "trusted": ["clip.split"]})
        for number, project in enumerate(("Talk 1", "Talk 2", "Talk 3", "Talk 4")):
            plan = Plan("clean_talk", "s", [Step("effect.add", {"clip_id": "c"}, "glow", 0.6)])
            self.learning.record_plan(plan, [0] if number % 2 else [], project=project, project_id=project)
            for _ in range(4 - number):
                self.learning.record_followup("clean_talk", "clip.split", project=project, project_id=project)
            self.learning.record_followup("clean_talk", "graphic.update", project=project, project_id=project)
        self.memory.remember_spelling("Jinah", "Jinnah")
        for number in range(3):
            self.runs.append({"type": "run", "run": f"r{number}", "goal": "clean_talk", "project": "Talk 1",
                              "findings": {}})
        report = improving(self.learning, self.rules, self.memory, tools, self.runs)
        self.assertEqual([video["total"] for video in report["videos"]], [5, 4, 3, 2])
        self.assertEqual(report["videos"][0]["cuts"], 4)
        self.assertEqual(report["videos"][0]["graphics"], 1)
        self.assertIn("fewer, the edits are improving", report["trend"])
        self.assertEqual(report["trial_tools"], [{"cmd": "effect.add", "title": "Add effect", "kept": 2, "unticked": 2}])
        self.assertEqual([memory.data["right"] for memory in report["memories_unused"]], ["Jinnah"])
        self.assertEqual(report["runs"], 3)
        self.assertEqual(report["rules_used"], [], "No rule used yet")


if __name__ == "__main__":
    unittest.main()
