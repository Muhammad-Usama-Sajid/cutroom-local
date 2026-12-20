"""Self-Test (owner's Build Addendum r3, section 1): every registered command checked on sample media, a report with
the changes since the previous run, issue reports, a zip for Claude Code - and the addendum's acceptance: deliberately
broken builds (a wrong inverse, a black-frame render, a slowdown, a command without a test example) are each caught."""

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import command_catalog
import command_layer
from project import Editor
import self_test

command_catalog.install_commands()


def _tamper(self, name: str) -> None:
    """A broken command: part of its change bypasses the editor, so undo cannot restore it."""
    self.project.name = name  # In place, outside the command's recorded change.
    self._change(lambda project: project.markers.clear())


class SelfTestTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-selftest-test-")
        self.root = Path(self.temporary.name)
        self_test._qt_application()

    def tearDown(self):
        self.temporary.cleanup()

    def make(self, **options):
        test = self_test.SelfTest(self.root / "reports", data_dir=self.root / "data", **options)
        test.folder.mkdir(parents=True, exist_ok=True)
        test.pictures.mkdir(exist_ok=True)
        return test

    def test_a_good_command_passes_with_its_pictures(self):
        test = self.make()
        result = test.check_command(command_layer.get("clip.split"))
        self.assertEqual(result.status, "passed", result.error)
        speed = test.check_command(command_layer.get("clip.speed"))
        self.assertEqual(speed.status, "passed", speed.error)
        self.assertTrue(speed.pictures and (test.folder / speed.pictures[0]).exists(), "Before | after picture")

    def test_a_wrong_inverse_is_caught(self):
        spec = command_layer.CommandSpec("test.tamper", "_selftest_tamper", "Tamper", "Broken on purpose.",
                                         "Never.", command_layer.params_of(_tamper), "none",
                                         example={"fixture": "basic", "args": {"name": "Changed"}, "expect": "change"})
        Editor._selftest_tamper = _tamper
        try:
            command_layer.install(Editor, [spec])
            result = self.make().check_command(spec)
        finally:
            command_layer.unregister("test.tamper")
            del Editor._selftest_tamper
        self.assertEqual(result.status, "failed")
        self.assertIn("Undo", result.error)

    def test_a_black_frame_render_is_caught(self):
        import numpy as np
        black = np.zeros((180, 320, 3), np.uint8)
        with mock.patch.object(self_test, "frame", return_value=black):
            result = self.make().check_command(command_layer.get("clip.speed"))
        self.assertEqual(result.status, "failed")
        self.assertIn("Black frame", result.error)

    def test_a_slowdown_and_a_missing_example_are_reported(self):
        with mock.patch.object(self_test, "COMMAND_BUDGET_S", 0.0):
            slow = self.make().check_command(command_layer.get("marker.add"))
        self.assertEqual(slow.status, "slow")
        bare = command_layer.CommandSpec("test.bare", "add_marker", "Bare", "No example.", "Never.", (), "none")
        self.assertEqual(self.make().check_command(bare).status, "untested")
        budgets = self.root / "budgets"
        budgets.mkdir()
        (budgets / "baseline-test.json").write_text(json.dumps({"metrics": {"paused_cold_ms": {"median": 500.0}}}))
        test = self.make(budgets_dir=budgets)
        rows = {"comparison": {"rows": [{"metric": "paused_cold_ms", "unit": "ms", "baseline": 500.0, "current": 600.0,
                                         "worse_percent": 20.0, "status": "REGRESSION"},
                                        {"metric": "live_540p_fps", "unit": "fps", "baseline": 28.0, "current": None,
                                         "worse_percent": None, "status": "MISSING"}]}}

        def fake_benchmark_run(*args, **kwargs):  # A build 20 % slower: budgets.py reports a confirmed regression.
            (budgets / f"selftest-{test.stamp}.json").write_text(json.dumps(rows))
        with mock.patch.object(self_test.subprocess, "run", side_effect=fake_benchmark_run):
            test.part_speed()
        self.assertEqual([(r.id, r.status) for r in test.results],
                         [("speed.paused_cold_ms", "slow"), ("speed.live_540p_fps", "untested")],
                         "A metric the run could not measure is untested, never passed")
        self.assertEqual(test.performance[0]["worse_percent"], 20.0)
        test.write_report()
        self.assertIn("| live_540p_fps | 28 | - | - | MISSING |", (test.folder / "REPORT.md").read_text("utf-8"))

    def test_the_speed_part_picks_the_baseline_that_covers_the_quick_metrics(self):
        """Review of 38f1cdf: sorted by name, baseline-exports-2026-11-06.json (only the export budgets) came after
        baseline-2026-11-06-interactive.json, so the Full Self-Test compared its quick run with the exports: zero
        rows, and the report said nothing about speed. The newest baseline holding a quick metric is the one; and a
        comparison without rows is reported as untested, with the reason."""
        budgets = self.root / "budgets"
        budgets.mkdir()
        interactive = budgets / "baseline-2026-11-06-interactive.json"
        interactive.write_text(json.dumps({"metrics": {"paused_cold_ms": {"median": 425.0},
                                                       "startup_s": {"median": 1.0}}}))
        exports = budgets / "baseline-exports-2026-11-06.json"
        exports.write_text(json.dumps({"metrics": {"export_talk_s": {"median": 48.5}}}))
        test = self.make(budgets_dir=budgets)
        self.assertEqual(test.speed_baseline(), interactive)
        compared = []

        def fake_benchmark_run(args, **kwargs):  # budgets.py found nothing to compare and one budget timed out.
            compared.append(Path(args[args.index("--compare") + 1]))
            (budgets / f"selftest-{test.stamp}.json").write_text(json.dumps({"comparison": {"rows": []},
                                                                               "errors": ["live timed out after 900 s"]}))
        with mock.patch.object(self_test.subprocess, "run", side_effect=fake_benchmark_run):
            test.part_speed()
        self.assertEqual(compared, [interactive], "Compared with the interactive baseline, not the newest file by name")
        self.assertEqual([(r.id, r.status) for r in test.results], [("speed.all", "untested")])
        self.assertIn("share no metric", test.results[0].detail)
        self.assertIn("live timed out", test.results[0].detail)
        interactive.unlink()  # Only the exports baseline: nothing the quick run could be compared with.
        test = self.make(budgets_dir=budgets)
        with mock.patch.object(self_test.subprocess, "run") as run:
            test.part_speed()
        run.assert_not_called()
        self.assertEqual((test.results[0].id, test.results[0].status), ("speed.all", "skipped"))
        self.assertIn("quick metrics", test.results[0].detail)

    def test_the_run_resumes_when_the_pause_file_disappears(self):
        """Review of d8b12a7: the pause flag was read only in main()'s progress callback, which runs after the wait,
        so a run started while the timeline played (the app's pause file present) never resumed when the file went.
        The wait asks the file itself. The run is on this thread, as in the real process; a safety timer cancels a
        hung run so the suite cannot block forever."""
        pause_file = self.root / "selftest.pause"
        pause_file.touch()
        seen = []
        test = self.make(only={"marker.add", "clip.split"}, parts={"commands"}, paused=pause_file.exists,
                         progress=lambda done, total, text: seen.append(pause_file.exists()))
        playback_stops = threading.Timer(2.0, pause_file.unlink)
        safety = threading.Timer(120.0, test.cancel.set)
        started = time.monotonic()
        playback_stops.start()
        safety.start()
        try:
            report = test.run()
        finally:
            playback_stops.cancel()
            safety.cancel()
        data = json.loads((report.parent / "report.json").read_text(encoding="utf-8"))
        self.assertNotEqual(data["verdict"], "CANCELLED", "The run never resumed after the pause file was deleted")
        self.assertGreaterEqual(time.monotonic() - started, 1.9, "It waited while the file existed")
        self.assertEqual(seen, [False, False], "Each command ran only once the file was gone")
        self.assertEqual(data["counts"]["failed"], 0)

    def test_report_history_issues_and_zip(self):
        first = self.make(only={"marker.add", "clip.split"})
        first.stamp, first.folder = "20260101-000000", first.out_root / "20260101-000000"
        first.pictures = first.folder / "pictures"
        first.results = [self_test.Result("clip.split", "commands", "Split", "failed", error="Broken before"),
                         self_test.Result("marker.add", "commands", "Marker", "passed")]
        first.folder.mkdir(parents=True)
        first.write_report()
        second = self.make(only={"marker.add", "clip.split"}, parts={"commands"})
        report = second.run()
        text = report.read_text(encoding="utf-8")
        data = json.loads((report.parent / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(data["counts"]["failed"], 0, text)
        self.assertEqual(data["changes"]["newly fixed"], ["clip.split"])
        self.assertIn("## Since the previous run", text)
        self.assertIn("Full mode only", text, "Parts that did not run are listed with the reason, not hidden")
        self.assertTrue((report.parent / "sheet.png").exists(), "The visual sheet")
        bundle = self_test.export_zip(report.parent)
        with zipfile.ZipFile(bundle) as archive:
            self.assertIn("report/REPORT.md", archive.namelist())

    def test_preview_frames_match_the_export(self):
        """The paused frames against the exact export (the engine's reference) and against Export Media's default
        (fast) export - the one users get since request 77 (review of 623f310: the part compared against the exact
        path only). The exact match is deterministic. The fast match is what the part exists to catch: a windowed
        fast export of the keyframed Transform at 12.5 s sometimes differs by about 60 of 255 (media_engine's
        _window_seeks / _frame_counted, found 2026-11-06 by this part), so the test checks that the fast export is
        the one compared and that a mismatch is reported as the fast path's, not that today's engine passes."""
        import media_engine
        test = self.make()
        with mock.patch.object(media_engine, "render_project", wraps=media_engine.render_project) as exports:
            test.part_preview()
        by_id = {r.id: r for r in test.results}
        exact, fast = by_id["preview.export_match"], by_id["preview.fast_export_match"]
        self.assertEqual(exact.status, "passed", exact.error)
        self.assertEqual(len(exact.pictures), 3, "Paused frame | export for each sampled time")
        self.assertEqual(len(fast.pictures), 3)
        self.assertEqual(sorted(call.kwargs.get("fast") for call in exports.call_args_list), [False] * 3 + [True] * 3,
                         "Each sampled frame is exported on both paths")
        if fast.status != "passed":
            self.assertIn("Export Media's default (fast) export differ", fast.error, fast.error)
            self.assertIn("12.5 s", fast.error, "Only the keyframed Transform's time is known to differ")

    def test_a_slow_interface_step_is_slow_not_frozen(self):
        """Review of d8b12a7: a step over FREEZE_S was a failure with an issue report, so on a loaded PC slow steps
        became bug reports. A late answer is "slow" with its seconds; only the watchdog (HANG_S) fails a step."""
        from PySide6.QtWidgets import QMainWindow
        windows = []

        def factory():
            window = QMainWindow()
            window.menuBar().addMenu("Help")
            window.resize(400, 300)
            window.show()
            windows.append(window)
            return window
        test = self.make()
        with mock.patch.object(self_test, "FREEZE_S", 0.0):  # Every step is slower than the budget.
            self_test._InterfacePass(test, factory).run()
        by_id = {r.id: r for r in test.results}
        self.assertEqual(by_id["ui.window"].status, "slow")
        self.assertRegex(by_id["ui.window"].detail, r"took \d+\.\d s \(budget 0 s\)")
        self.assertEqual([r.id for r in test.results if r.status == "failed"], [])
        test._report_issues()
        self.assertEqual(test.issues, [], "A slow step is no issue report")

    def _menu_window(self, actions, windows):
        """A small window whose Help menu holds ``actions`` ({title: function})."""
        from PySide6.QtGui import QAction
        from PySide6.QtWidgets import QMainWindow
        window = QMainWindow()
        menu = window.menuBar().addMenu("Help")
        for title, function in actions.items():
            action = QAction(title, window)
            action.triggered.connect(function)
            menu.addAction(action)
        window.resize(400, 300)
        window.show()
        windows.append(window)
        return window

    def _close_dialogs_after(self, seconds):
        """A safety net for the old code: close any modal dialog after ``seconds`` so the test ends."""
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: QApplication.activeModalWidget() and QApplication.activeModalWidget().reject())
        timer.start(int(seconds * 1000))
        self.addCleanup(timer.stop)
        return timer

    def test_the_interface_pass_answers_a_dialog_class_with_a_copy_of_qt_exec(self):
        """The full suite died with exit code 3 (13 November): test_connections_panel had "restored" the inherited
        exec by hand, so ConnectionsDialog held Qt's own exec in its own dictionary and the Self-Test's patch on
        QDialog.exec did not reach it; Settings > Connections... opened a real modal dialog and froze. The patch now
        covers such classes too."""
        from PySide6.QtWidgets import QDialog

        class Shadowed(QDialog):
            pass
        Shadowed.exec = QDialog.exec  # What the leaking test left behind.
        windows = []
        test = self.make()
        self._close_dialogs_after(4.0)
        self_test._InterfacePass(test, lambda: self._menu_window(
            {"Shadowed Dialog": lambda: Shadowed(windows[0]).exec()}, windows)).run()
        step = {r.id: r for r in test.results}["ui.action.Help/Shadowed Dialog"]
        self.assertEqual(step.status, "passed", step.error)
        self.assertLess(step.seconds, 3.0, "answered at once, not by the safety timer")
        self.assertIs(Shadowed.__dict__["exec"], QDialog.exec, "the class's own exec is put back afterwards")

    def test_the_interface_pass_fails_a_frozen_step_and_goes_on_inside_a_test_run(self):
        """Outside the Self-Test's own process a frozen step must not os._exit the whole test run: the watchdog
        closes the dialog, the step fails as frozen and the next steps still run."""
        from PySide6.QtWidgets import QDialog
        real_exec = QDialog.exec  # Taken before the Self-Test's patch: a dialog nobody answers.
        windows = []
        test = self.make()
        self._close_dialogs_after(20.0)
        with mock.patch.object(self_test, "HANG_S", 1.0), mock.patch.object(self_test.os, "_exit") as exit_:
            self_test._InterfacePass(test, lambda: self._menu_window(
                {"Frozen Dialog": lambda: real_exec(QDialog(windows[0])), "After": lambda: None}, windows)).run()
        exit_.assert_not_called()
        by_id = {r.id: r for r in test.results}
        frozen = by_id["ui.action.Help/Frozen Dialog"]
        self.assertEqual(frozen.status, "failed")
        self.assertIn("froze for more than 1 s", frozen.error)
        self.assertLess(frozen.seconds, 15.0, "the watchdog closed it, not the safety timer")
        self.assertEqual(by_id["ui.action.Help/After"].status, "passed", "the run went on")
        self.assertEqual([r.id for r in test.results if r.status == "failed"], ["ui.action.Help/Frozen Dialog"])

    def test_the_interface_pass_catches_a_crashing_dialog(self):
        from PySide6.QtGui import QAction
        from PySide6.QtWidgets import QLabel, QMainWindow
        windows = []

        def factory():
            window = QMainWindow()
            menu = window.menuBar().addMenu("Help")
            about, broken = QAction("About", window), QAction("Broken Dialog", window)

            def show_about():
                dialog = QDialog(window)
                QLabel("About Cutroom", dialog)
                dialog.exec()  # Would block; the pass shows it, takes its picture and cancels it.

            def crash():
                raise RuntimeError("dialog crashed")
            about.triggered.connect(show_about)
            broken.triggered.connect(crash)
            menu.addAction(about)
            menu.addAction(broken)
            window.resize(400, 300)
            window.show()
            windows.append(window)
            return window
        from PySide6.QtWidgets import QDialog, QMessageBox
        originals = (QMessageBox.__dict__.get("question"), QDialog.__dict__.get("exec"), QMessageBox.__dict__.get("exec"))
        test = self.make()
        self_test._InterfacePass(test, factory).run()
        by_id = {r.id: r for r in test.results}
        self.assertEqual(by_id["ui.action.Help/About"].status, "passed")
        self.assertTrue(by_id["ui.action.Help/About"].pictures, "The dialog's picture")
        self.assertEqual(by_id["ui.action.Help/Broken Dialog"].status, "failed")
        self.assertIn("dialog crashed", by_id["ui.action.Help/Broken Dialog"].error)
        after = (QMessageBox.__dict__.get("question"), QDialog.__dict__.get("exec"), QMessageBox.__dict__.get("exec"))
        self.assertTrue(all(a is b for a, b in zip(originals, after)), "The patches are undone exactly")

    def test_the_real_window_passes_the_interface_check(self):
        """Every panel, workspace, menu and menu action of the real window (about 15 s). The first full Self-Test
        found Picture and Motion > Presets > Create Transition Template raising ImportError (easing's curves had been
        renamed); every menu action is now a regression test."""
        test = self.make()
        self_test._InterfacePass(test).run()
        failed = [(r.id, r.error) for r in test.results if r.status == "failed"]
        self.assertEqual(failed, [])
        ids = {r.id for r in test.results}
        self.assertIn("ui.workspace.Color", ids)
        self.assertIn("ui.panel.timeline", ids)
        self.assertIn("ui.action.Picture and Motion/Presets/Create Transition Template...", ids)
        self.assertGreater(sum(1 for i in ids if i.startswith("ui.action.")), 120, "Every menu action ran")

    def test_the_policy_part_checks_blocking_confirmation_and_normal_use(self):
        from project import Editor
        before = Editor.content_gate
        test = self.make()
        test.part_policy()
        results = {r.id: r for r in test.results}
        self.assertEqual(sorted(results), ["policy.borderline", "policy.high", "policy.low"])
        self.assertTrue(all(r.status == "passed" for r in results.values()), [(r.id, r.error) for r in results.values()])
        self.assertIs(Editor.content_gate, before, "The part leaves the editor's gate as it found it")

    def test_the_auto_edit_part_applies_in_place_and_a_short_into_a_new_sequence(self):
        """Every goal's scripted plan through the runtime and apply_plan (the owner's decisions of 12 November 2026:
        the open sequence; the Daily Short a new one), then one undo back to the original."""
        import auto_plan
        test = self.make()
        test.part_auto_edit()
        results = {r.id: r for r in test.results}
        self.assertEqual(sorted(results), sorted(f"auto_edit.{goal}" for goal in auto_plan.GOALS))
        self.assertEqual([(r.id, r.error) for r in results.values() if r.status != "passed"], [])
        self.assertIn("applied into a new sequence and undone", results["auto_edit.daily_short"].detail)
        self.assertIn("applied to the open sequence and undone", results["auto_edit.clean_talk"].detail)

    def test_failures_become_issue_reports(self):
        test = self.make()
        test.results = [self_test.Result("clip.split", "commands", "Split", "failed", error="Something broke")]
        test._report_issues()
        self.assertEqual(len(test.issues), 1)
        issue = json.loads(Path(test.issues[0]).read_text(encoding="utf-8"))
        self.assertEqual((issue["category"], issue["what_happened"]["error"]), ("self-test", "Something broke"))


if __name__ == "__main__":
    unittest.main()


def _skill(root, ident, steps=None, **manifest):
    """A small valid skill folder (skills.write_skill) with one documentary example plan on the basic fixture."""
    import skills
    data = {"id": ident, "name": ident.replace("-", " ").title(), "description": "A test skill.",
            "goals": ["documentary"], "languages": ["en"], "version": "1.0", "cutroom_versions": ">=0.1"} | manifest
    example = {"goal": "documentary", "summary": "Mark the hook.", "fixture": "basic",
               "steps": steps or [{"cmd": "marker.add", "args": {"position_ms": 1000, "name": "Hook"}}]}
    return skills.write_skill(Path(root) / ident, data, "## When to use\nTests.\n\n## Instructions\nMark it.\n",
                              examples=[example])


class SkillsPartTests(unittest.TestCase):
    """The Self-Test's skills part (order of work step 15, docs/PHASE_C_SKILLS.md section 5): Cutroom's own skills
    and every installed one validate (format, no code, commands registered) and their example plans dry-run on their
    fixtures; progressive loading stays within the budgets; a team on a scripted model plans one goal end to end."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-selftest-skills-")
        self.root = Path(self.temporary.name)
        self.addCleanup(self.temporary.cleanup)
        self_test._qt_application()

    def make(self):
        test = self_test.SelfTest(self.root / "reports", data_dir=self.root / "data", parts={"skills"})
        test.folder.mkdir(parents=True, exist_ok=True)
        test.pictures.mkdir(exist_ok=True)
        return test

    def test_shipped_and_installed_skills_are_checked_and_the_broken_ones_are_caught(self):
        import skills
        bundled = self.root / "bundled"
        _skill(bundled, "good-one")
        coded = _skill(bundled, "coded-one")
        (coded / "tool.js").write_text("alert(1)\n", encoding="utf-8")
        owner = skills.SkillStore(self.root / "data")
        owner.install(_skill(self.root / "mine", "owners-own"))
        owner.install(bundled / "good-one", first_party=True)  # The very files of Cutroom's own.
        # A skill edited by hand after its install: its example names a clip the fixture does not have, which only
        # the dry run on the fixture can see; another got a program file.
        edited = owner.install(_skill(self.root / "mine", "edited-one"))
        example = edited.folder / "examples" / "1.json"
        example.write_text(json.dumps({"goal": "documentary", "summary": "Rename.", "fixture": "basic", "steps": [
            {"cmd": "clip.remove", "args": {"clip_id": "no-such-clip"}}]}), encoding="utf-8")
        hacked = owner.install(_skill(self.root / "mine", "hacked-one"))
        (hacked.folder / "run.py").write_text("print(1)\n", encoding="utf-8")
        before = {path: path.read_bytes() for path in (self.root / "data" / "skills").rglob("*") if path.is_file()}
        test = self.make()
        with mock.patch.object(__import__("agent_runtime"), "run_team", None, create=True):
            test.part_skills(bundled=bundled)
        results = {result.id: result for result in test.results}
        self.assertEqual(list(results), ["skills.coded-one", "skills.good-one", "skills.installed.edited-one",
                                         "skills.installed.good-one", "skills.installed.hacked-one",
                                         "skills.installed.owners-own", "skills.loading", "skills.team"])
        status = {ident: result.status for ident, result in results.items()}
        self.assertEqual(status, {"skills.coded-one": "failed", "skills.good-one": "passed",
                                  "skills.installed.edited-one": "failed", "skills.installed.good-one": "passed",
                                  "skills.installed.hacked-one": "failed", "skills.installed.owners-own": "passed",
                                  "skills.loading": "passed", "skills.team": "skipped"})
        self.assertIn("tool.js is a program file", results["skills.coded-one"].error)
        self.assertIn("1 example plan(s), 1 step(s) dry-run on their fixtures, every step worked",
                      results["skills.good-one"].detail)
        self.assertIn("examples/1.json step 1 (clip.remove)", results["skills.installed.edited-one"].error)
        self.assertIn("run.py is a program file", results["skills.installed.hacked-one"].error)
        self.assertIn("checked above", results["skills.installed.good-one"].detail)
        self.assertIn("on 2 libraries", results["skills.loading"].detail)
        self.assertIn("no team yet", results["skills.team"].detail)
        after = {path: path.read_bytes() for path in (self.root / "data" / "skills").rglob("*") if path.is_file()}
        self.assertEqual(after, before, "The data folder's skills are read, never changed")
        self.assertTrue((test.folder / "skills-check" / "skills" / "good-one").is_dir(), "The run's own library")

    def test_loading_over_the_budget_is_caught(self):
        import skills
        bundled = self.root / "bundled"
        _skill(bundled, "good-one")
        real = skills.for_plan

        def greedy(goal, store, *, budget_chars=skills.LOCAL_BUDGET, **options):
            selection = real(goal, store, budget_chars=budget_chars, **options)
            if budget_chars == skills.LOCAL_BUDGET and selection.loaded:
                selection.text += "x" * budget_chars  # A loader that forgets the budget.
            return selection
        test = self.make()
        with mock.patch.object(skills, "for_plan", greedy), \
                mock.patch.object(__import__("agent_runtime"), "run_team", None, create=True):
            test.part_skills(bundled=bundled)
        loading = next(result for result in test.results if result.id == "skills.loading")
        self.assertEqual(loading.status, "failed")
        self.assertIn("documentary, 8000 characters", loading.error)

    def test_a_team_on_the_scripted_model_plans_one_goal_end_to_end(self):
        """The team step answers every request from its schema: the Director's choice of roles (a list of objects
        with an enum), then each role's plan (the plan schema) with the offered commands' own test examples; the
        merged plan is applied to the open sequence and one undo restores the original. A team whose plan has no
        working step fails."""
        import agent_runtime
        seen = []

        def team(provider, project, goal, ctx, *, limits=None, **_options):
            director = provider.complete_json("director", "goal", {
                "type": "object", "required": ["roles"], "properties": {"roles": {"type": "array", "items": {
                    "type": "object", "properties": {"role": {"type": "string", "enum": ["Editor", "Graphics"]},
                                                     "brief": {"type": "string"}}}}}})
            seen.append(director)
            return agent_runtime.run(provider, project, goal, ctx, limits=limits)
        test = self.make()
        with mock.patch.object(agent_runtime, "run_team", team, create=True):
            result = test._team_run(__import__("skills").SkillStore(self.root / "lib"))
        self.assertEqual(result.status, "passed", result.error)
        self.assertEqual(seen, [{"roles": [{"role": "Editor", "brief": "Self-Test"},
                                           {"role": "Graphics", "brief": "Self-Test"}]}])
        self.assertIn("applied to the open sequence, then undone", result.detail)
        self.assertIn("2 request(s)", result.detail)

        def empty(provider, project, goal, ctx, **_options):
            plan, trace = agent_runtime.run(provider, project, goal, ctx, limits=agent_runtime.Limits(fix_rounds=0))
            plan.steps = []
            return plan, trace
        with mock.patch.object(agent_runtime, "run_team", empty, create=True):
            result = test._team_run(__import__("skills").SkillStore(self.root / "lib"))
        self.assertEqual(result.status, "failed")
        self.assertIn("no step that passed", result.error)

    @unittest.skipUnless(hasattr(__import__("agent_runtime"), "run_team"), "agent_runtime.run_team is not written yet")
    def test_the_real_team_runs_on_the_scripted_model(self):
        """Cutroom's own team (agent_runtime.run_team: the Director, the roles, the merge, the critic) answered by
        the scripted model from its schemas alone: more than one request, a merged plan applied and undone."""
        import skills
        store = skills.SkillStore(self.root / "lib")
        store.install(_skill(self.root / "src", "team-skill"))
        result = self.make()._team_run(store)
        self.assertEqual(result.status, "passed", result.error)
        requests = int(result.detail.split(" request(s)")[0])
        self.assertGreater(requests, 1, "The Director and at least one role were asked")
        self.assertIn("applied to the open sequence, then undone", result.detail)


class ExtensionsPartTests(unittest.TestCase):
    """The Self-Test's extensions part (order of work step 11): the first-party packages (extensions/<name>/) are
    installed into the run's own data folder, their install check and every command run, and the removal is clean."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-selftest-ext-")
        self.root = Path(self.temporary.name)
        self_test._qt_application()

    def tearDown(self):
        self.temporary.cleanup()

    def test_the_first_party_packages_install_check_run_and_remove_cleanly(self):
        packages = self_test.first_party_packages()
        self.assertIn("template-studio", [folder.name for folder in packages])
        test = self_test.SelfTest(self.root / "reports", data_dir=self.root / "data", parts={"extensions"})
        test.folder.mkdir(parents=True, exist_ok=True)
        test.pictures.mkdir(exist_ok=True)
        test.part_extensions()
        results = {result.id: result for result in test.results}
        self.assertIn("ext.template-studio.install", results)
        self.assertIn("ext.template-studio.self_check", results)
        self.assertIn("ext.template-studio.remove", results)
        commands = [ident for ident in results if ident.startswith("ext.template-studio.command.")]
        self.assertTrue(commands, "Every registered command is a step")
        failed = {ident: result.error for ident, result in results.items() if result.status != "passed"}
        self.assertEqual(failed, {}, failed)
        self.assertIn("saved as tpl-", results["ext.template-studio.self_check"].detail, "One template generated and saved")
        self.assertIn("panel(s) built", results["ext.template-studio.install"].detail)
        self.assertFalse((self.root / "reports" / "extension-host" / "extensions" / "template-studio").exists())

    def test_an_extension_command_gets_the_commands_check_and_a_broken_one_is_caught(self):
        """Step 12: every command-layer command an extension registers gets the commands part's check (run,
        validator, undo exact, redo) between the self_check and the menu commands; a command whose change escapes
        its undo fails that check; the removal takes the commands with it."""
        folder = self.root / "pkg" / "probe"
        folder.mkdir(parents=True)
        (folder / "extension.json").write_text(json.dumps({
            "id": "probe", "name": "Probe", "version": "1", "api_version": 2, "cutroom_versions": ">=0.1",
            "entry": "main.py", "permissions": ["commands", "command_layer", "read_project", "edit_project"],
            "self_check": True}), encoding="utf-8")
        (folder / "main.py").write_text(PROBE, encoding="utf-8")
        test = self_test.SelfTest(self.root / "reports", data_dir=self.root / "data", parts={"extensions"})
        test.folder.mkdir(parents=True, exist_ok=True)
        test.pictures.mkdir(exist_ok=True)
        test.part_extensions(packages=[folder])
        results = {result.id: result for result in test.results}
        self.assertEqual([result.id for result in test.results],
                         ["ext.probe.install", "ext.probe.self_check", "ext.probe.command_layer.probe.mark",
                          "ext.probe.command_layer.probe.tamper", "ext.probe.command.Say Hi", "ext.probe.remove"])
        mark, tamper = results["ext.probe.command_layer.probe.mark"], results["ext.probe.command_layer.probe.tamper"]
        self.assertEqual((mark.status, mark.area), ("passed", "extensions"), mark.error)
        self.assertIn("Probe marker", mark.title)
        self.assertEqual((tamper.status, tamper.area), ("failed", "extensions"))
        self.assertIn("Undo", tamper.error)
        self.assertIn("2 command-layer command(s)", results["ext.probe.install"].detail)
        for ident in ("ext.probe.install", "ext.probe.self_check", "ext.probe.command.Say Hi", "ext.probe.remove"):
            self.assertEqual(results[ident].status, "passed", (ident, results[ident].error))
        self.assertNotIn("probe.mark", command_layer.REGISTRY, "Gone with the removal")
        self.assertFalse(hasattr(Editor, "ext_probe_mark"))


PROBE = '''
def mark(editor, position_ms, name="Probe"):
    return editor.add_marker(position_ms, name)


def tamper(editor, name):
    editor.project.name = name  # In place, outside the command's recorded change: undo cannot restore it.
    editor._change(lambda project: project.markers.clear())


def fixture():
    from command_fixtures import basic
    return basic()


def activate(api):
    api.register_fixture("probe-own", fixture)
    api.register_command({"id": "probe.mark", "title": "Probe marker", "description": "Adds a marker.",
                          "use_when": "Testing.", "result": "the marker id", "handler": mark,
                          "params": [{"name": "position_ms", "type": "int", "minimum": 0},
                                     {"name": "name", "type": "str", "default": "Probe"}],
                          "example": {"fixture": "probe-own", "args": {"position_ms": 1500}, "expect": "change"}})
    api.register_command({"id": "probe.tamper", "title": "Broken on purpose",
                          "description": "Changes the project outside its command.", "use_when": "Never.",
                          "params": [{"name": "name", "type": "str"}], "result": "none", "handler": tamper,
                          "example": {"args": {"name": "Changed"}, "expect": "change"}})
    api.add_command("Say Hi", lambda: api.show_status("hi"))


def self_check(api):
    report = api.dry_run("probe.mark", {"position_ms": 10})
    return {"ok": bool(report.get("ok")), "detail": "a dry run of probe.mark works", "error": report.get("error", "")}
'''
