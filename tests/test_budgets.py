"""The performance-budget harness itself (benchmarks/budgets.py; owner's performance rule, 2026-11-06).

The heavy measurements run outside the unit suite; these tests check the rules the harness applies: what counts
as worse for each kind of metric, that small absolute differences are noise (with a floor of its own for a small
metric), that a slowdown over 5 % must be confirmed by a second measurement before it is called a regression, that
a metric the baseline has and this run did not give is MISSING rather than "ok", which export path a budget times,
and that memory is read from this process and its children."""

import contextlib
import os
import subprocess
import sys
from types import SimpleNamespace
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))
import budgets  # noqa: E402


def report(**medians):
    return {"metrics": {name: {"median": value} for name, value in medians.items()}}


class BudgetRuleTests(unittest.TestCase):
    def test_worse_means_slower_or_fewer_frames(self):
        self.assertAlmostEqual(budgets.worse_by("startup_s", 1.0, 1.10), 10.0)
        self.assertAlmostEqual(budgets.worse_by("startup_s", 1.0, 0.80), -20.0, msg="Faster is better")
        self.assertAlmostEqual(budgets.worse_by("live_540p_fps", 30.0, 27.0), 10.0, msg="Fewer frames is worse")
        self.assertAlmostEqual(budgets.worse_by("live_540p_fps", 27.0, 30.0), -100 * 3 / 27)
        self.assertEqual(budgets.worse_by("paused_cold_ms", 400.0, 410.0), 0.0,
                         "10 ms on a 400 ms cold frame is timer noise, not a regression (the unit's 15 ms floor)")
        self.assertGreater(budgets.worse_by("paused_cold_ms", 400.0, 450.0), 5.0)

    def test_a_small_metric_gets_a_floor_of_its_own(self):
        """Review of 8f071be: the 15 ms floor of the unit let a cached frame go from 22 to 37 ms (+67 %) as "0 %".
        A millisecond metric whose baseline is under 50 ms gets max(2 ms, 10 % of the baseline) instead; the big
        metrics keep the unit's floor. (The earlier assertion "10 ms on a 20 ms cached frame is timer noise" stated
        the old rule and was replaced by this test.)"""
        self.assertEqual(budgets.noise_floor("paused_cached_ms", 22.0), 2.2, "10 % of 22 ms")
        self.assertEqual(budgets.noise_floor("paused_cached_ms", 12.0), 2.0, "never below 2 ms")
        self.assertEqual(budgets.noise_floor("paused_cached_ms", 49.9), 4.99)
        self.assertEqual(budgets.noise_floor("paused_cold_ms", 400.0), 15.0, "A big metric keeps the unit's floor")
        self.assertEqual(budgets.noise_floor("paused_cold_ms", 50.0), 15.0, "At 50 ms the unit's floor applies")
        self.assertEqual(budgets.noise_floor("startup_s", 0.03), 0.02, "Only millisecond metrics have the small floor")
        self.assertAlmostEqual(budgets.worse_by("paused_cached_ms", 22.0, 37.0), 100 * 15 / 22,
                               msg="22 -> 37 ms on a cached frame is a +68 % regression, not noise")
        self.assertEqual(budgets.worse_by("paused_cached_ms", 20.0, 21.5), 0.0, "1.5 ms on 20 ms is a timer tick")
        self.assertAlmostEqual(budgets.worse_by("paused_cached_ms", 20.0, 23.0), 15.0, msg="3 ms on 20 ms counts")
        self.assertEqual(budgets.worse_by("paused_cached_ms", 40.0, 43.0), 0.0, "3 ms is under 10 % of 40 ms")

    def test_a_metric_the_baseline_has_and_this_run_did_not_give_is_missing(self):
        """Review of 8f071be: a metric in the baseline but absent from the run was skipped, so a run whose live
        playback gave no frame rate (fewer than two frames) passed with "ok" and exit 0. It is a MISSING row that
        counts as a regression - but only for a budget this run measured; a quick run against a full baseline is
        not missing the full set's metrics."""
        baseline = report(startup_s=1.0, live_540p_fps=28.0, open_hour_s=0.4)
        current = report(startup_s=1.0)
        current["runs_per_budget"] = {"startup": 3, "live": 1}
        with patch.object(budgets, "measure") as again:
            rows, regressions = budgets.compare(baseline, current, projects={})
        again.assert_not_called()
        self.assertEqual(regressions, ["live_540p_fps"])
        self.assertEqual([row[0] for row in rows], ["startup_s", "live_540p_fps"], "open_hour was not measured")
        missing = {row[0]: row for row in rows}["live_540p_fps"]
        self.assertEqual(missing[2:], (28.0, None, None, "MISSING"), "The baseline value, no current, no percent")
        current["runs_per_budget"] = {"startup": 3}
        rows, regressions = budgets.compare(baseline, current, projects={})
        self.assertEqual((regressions, [row[0] for row in rows]), ([], ["startup_s"]), "A budget not run is not missing")
        del current["runs_per_budget"]  # A hand-made report: every budget counts as measured.
        rows, regressions = budgets.compare(baseline, current, projects={})
        self.assertEqual(regressions, ["open_hour_s", "live_540p_fps"])

    def test_the_export_budget_reads_the_fast_option_from_the_signature(self):
        """Review of 38f1cdf: `except TypeError` around the render hid real TypeErrors inside it. Whether this
        checkout's render_project has fast= is read from its signature; a TypeError inside the render surfaces, and
        an older checkout (the alternating confirmation) gets the stand-ins switched on around the call."""
        calls = []

        def render_with_fast(project, target, *, overwrite=False, fast=False):
            calls.append(("render", fast))
            return target
        current = SimpleNamespace(render_project=render_with_fast, fast_effects=None)
        self.assertEqual(budgets.render_for_budget(current, "project", "out.mp4", True), "out.mp4")
        self.assertEqual(calls, [("render", True)])

        def render_with_a_bug(project, target, *, overwrite=False, fast=False):
            raise TypeError("a real bug inside the render")
        with self.assertRaisesRegex(TypeError, "a real bug inside the render"):
            budgets.render_for_budget(SimpleNamespace(render_project=render_with_a_bug, fast_effects=None),
                                      "project", "out.mp4", True)

        def old_render(project, target, *, overwrite=False):
            calls.append("old render")
            return target

        @contextlib.contextmanager
        def stand_ins():
            calls.append("stand-ins on")
            yield
        old = SimpleNamespace(render_project=old_render, fast_effects=stand_ins)
        calls.clear()
        budgets.render_for_budget(old, "project", "out.mp4", True)
        self.assertEqual(calls, ["stand-ins on", "old render"])
        calls.clear()
        budgets.render_for_budget(old, "project", "out.mp4", False)
        self.assertEqual(calls, ["old render"], "Reference quality: the exact path, no stand-ins")
        import media_engine
        self.assertIn("fast", budgets.inspect.signature(media_engine.render_project).parameters,
                      "This checkout has the option (request 77)")

    def test_every_metric_names_its_budget_unit_and_direction(self):
        for metric, (unit, better, budget) in budgets.METRICS.items():
            self.assertIn(better, ("lower", "higher"), metric)
            self.assertIn(budget, budgets.RUNS, metric)
            self.assertIn(unit, budgets.NOISE_FLOOR, metric)
        self.assertTrue(set(budgets.QUICK) <= set(budgets.RUNS))
        self.assertEqual(budgets.THRESHOLD, 5.0, "The owner's rule: more than 5 % worse")

    def test_with_the_baseline_code_at_hand_a_slowdown_is_confirmed_by_alternating_runs(self):
        """Found 2026-11-06: one stored baseline number gave a false regression (a cold paused frame varies 390-890 ms
        on this PC); 9 alternating runs of each version gave 439 and 441 ms. With --baseline-tree the gate measures
        the old and the new code in turns and compares those medians."""
        baseline, current = report(paused_cold_ms=425.0), report(paused_cold_ms=489.0)
        tree = Path("C:/baseline-checkout")

        def same_speed(names, runs, projects, script=None):
            return {"metrics": {"paused_cold_ms": {"runs": [440.0, 445.0, 436.0]}}}
        with patch.object(budgets, "measure", side_effect=same_speed) as calls:
            rows, regressions = budgets.compare(baseline, current, projects={}, baseline_tree=tree)
        self.assertEqual(regressions, [], "Same speed in turns: not a regression")
        scripts = [call.kwargs.get("script") for call in calls.call_args_list]
        self.assertEqual(len(scripts), 2 * budgets.ALTERNATING_ROUNDS)
        self.assertEqual(scripts[0::2], [tree / "benchmarks" / "budgets.py"] * budgets.ALTERNATING_ROUNDS,
                         "The baseline code and this code alternate")
        self.assertEqual(scripts[1::2], [None] * budgets.ALTERNATING_ROUNDS)
        self.assertIn("not confirmed by alternating runs", {row[0]: row[5] for row in rows}["paused_cold_ms"])

        def really_slower(names, runs, projects, script=None):
            value = 440.0 if script is not None else 520.0
            return {"metrics": {"paused_cold_ms": {"runs": [value, value + 2, value - 2]}}}
        with patch.object(budgets, "measure", side_effect=really_slower):
            rows, regressions = budgets.compare(baseline, current, projects={}, baseline_tree=tree)
        self.assertEqual(regressions, ["paused_cold_ms"])
        self.assertEqual({row[0]: (row[2], row[3]) for row in rows}["paused_cold_ms"], (440.0, 520.0),
                         "The report shows the medians measured in turns")

    def test_the_metrics_of_one_budget_share_one_alternating_series(self):
        """One export run gives all four export metrics: when several are flagged, ONE series of turns confirms
        them all (re-measuring per metric took more than three hours on this PC, 2026-11-06)."""
        baseline = report(export_talk_s=48.0, export_short_s=22.0)
        current = report(export_talk_s=70.0, export_short_s=28.0)
        tree = Path("C:/baseline-checkout")

        def both(names, runs, projects, script=None):
            slower = 0.0 if script is not None else 1.0
            return {"metrics": {"export_talk_s": {"runs": [60.0 + slower]}, "export_short_s": {"runs": [25.0 + slower]}}}
        kept: dict = {}
        with patch.object(budgets, "measure", side_effect=both) as calls:
            rows, regressions = budgets.compare(baseline, current, projects={}, baseline_tree=tree, alternating=kept)
        self.assertEqual(calls.call_count, 2 * budgets.ALTERNATING_ROUNDS, "One series for both metrics")
        self.assertEqual(regressions, [], "60 -> 61 s and 25 -> 26 s are within 5 %")
        self.assertEqual(sorted(kept["export"]["new"]), ["export_short_s", "export_talk_s"])
        self.assertEqual(len(kept["export"]["old"]["export_talk_s"]), budgets.ALTERNATING_ROUNDS)

    def test_the_gate_makes_the_baseline_worktree_itself_from_the_recorded_commit(self):
        """Item 81: without --baseline-tree the gate used to confirm a slowdown against one stored number (the path
        that once gave a false regression). The baseline JSON records its commit, so the gate checks that commit out
        as a temporary worktree and alternates; a dirty or commit-less baseline falls back to the second measurement."""
        baseline = report(paused_cold_ms=425.0)
        baseline["environment"] = {"commit": "abc1234", "uncommitted_changes": False}
        current = report(paused_cold_ms=489.0)
        tree = Path("C:/made-by-the-gate")

        @contextlib.contextmanager
        def fake_worktree(record):
            self.assertEqual(record["environment"]["commit"], "abc1234")
            yield tree

        def same_speed(names, runs, projects, script=None):
            return {"metrics": {"paused_cold_ms": {"runs": [440.0, 445.0, 436.0]}}}
        with patch.object(budgets, "baseline_worktree", fake_worktree), \
                patch.object(budgets, "measure", side_effect=same_speed) as calls:
            rows, regressions = budgets.compare(baseline, current, projects={})
        self.assertEqual(regressions, [])
        scripts = [call.kwargs.get("script") for call in calls.call_args_list]
        self.assertEqual(scripts[0::2], [tree / "benchmarks" / "budgets.py"] * budgets.ALTERNATING_ROUNDS,
                         "Alternating runs by default, from the worktree the gate made")
        self.assertIn("alternating", {row[0]: row[5] for row in rows}["paused_cold_ms"])
        # A dirty baseline: no worktree can stand for it, the second measurement decides.
        baseline["environment"]["uncommitted_changes"] = True
        with patch.object(budgets, "measure", return_value={"metrics": {"paused_cold_ms": {"median": 430.0}}}) as again:
            rows, regressions = budgets.compare(baseline, current, projects={})
        self.assertEqual(regressions, [])
        again.assert_called_once()
        self.assertEqual({row[0]: row[5] for row in rows}["paused_cold_ms"], "ok (not confirmed)")
        # Nothing slow: no worktree is made at all.
        with patch.object(budgets, "baseline_worktree", side_effect=AssertionError("not needed")):
            rows, _regressions = budgets.compare(report(startup_s=1.0), report(startup_s=1.0), projects={})
        self.assertEqual({row[0]: row[5] for row in rows}["startup_s"], "ok")

    def test_the_baseline_worktree_is_a_real_checkout_that_is_removed_afterwards(self):
        """With the repository's own HEAD commit: the worktree holds benchmarks/budgets.py while the gate uses it
        and is gone (and pruned) afterwards; a commit that does not exist gives None, nothing left behind."""
        head = subprocess.run(["git", "-C", str(budgets.REPO), "rev-parse", "--short", "HEAD"], capture_output=True,
                              text=True, timeout=60).stdout.strip()
        if not head:
            self.skipTest("Not a git checkout")
        with budgets.baseline_worktree({"environment": {"commit": head, "uncommitted_changes": False}}) as tree:
            self.assertIsNotNone(tree)
            self.assertTrue((tree / "benchmarks" / "budgets.py").is_file())
            kept = tree
        self.assertFalse(kept.exists(), "Removed afterwards")
        listing = subprocess.run(["git", "-C", str(budgets.REPO), "worktree", "list"], capture_output=True, text=True,
                                 timeout=60).stdout
        self.assertNotIn(str(kept), listing, "Pruned from git's list")
        with budgets.baseline_worktree({"environment": {"commit": "0000000", "uncommitted_changes": False}}) as tree:
            self.assertIsNone(tree)
        with budgets.baseline_worktree({"environment": {}}) as tree:
            self.assertIsNone(tree)

    def test_a_slowdown_counts_only_when_a_second_measurement_confirms_it(self):
        baseline = report(startup_s=1.0, paused_cold_ms=400.0)
        current = report(startup_s=1.2, paused_cold_ms=402.0)
        # The re-measurement agrees: a confirmed regression.
        with patch.object(budgets, "measure", return_value={"metrics": {"startup_s": {"median": 1.15}}}) as again:
            rows, regressions = budgets.compare(baseline, current, projects={})
        self.assertEqual(regressions, ["startup_s"])
        again.assert_called_once()
        self.assertEqual(again.call_args.args[0], ["startup"], "Only the slow budget is measured again")
        status = {row[0]: row[5] for row in rows}
        self.assertEqual(status["startup_s"], "REGRESSION")
        self.assertEqual(status["paused_cold_ms"], "ok")
        # The re-measurement does not agree: a fluke, not a regression.
        with patch.object(budgets, "measure", return_value={"metrics": {"startup_s": {"median": 1.01}}}):
            rows, regressions = budgets.compare(baseline, current, projects={})
        self.assertEqual(regressions, [])
        self.assertEqual({row[0]: row[5] for row in rows}["startup_s"], "ok (not confirmed)")

    def test_memory_is_read_for_this_process_and_its_children(self):
        own, children = budgets.process_tree_mb()
        self.assertGreater(own, 5, "This Python process uses more than 5 MB")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        child = subprocess.Popen([sys.executable, "-c", "import time; data = bytearray(64 * 1024 * 1024); time.sleep(20)"],
                                 creationflags=flags)
        try:
            for _ in range(100):  # Until the child has touched its 64 MB.
                own, children = budgets.process_tree_mb()
                if children >= 60:
                    break
                subprocess.run([sys.executable, "-c", "pass"], creationflags=flags)
            self.assertGreaterEqual(children, 60, "The child's 64 MB are counted")
        finally:
            child.kill()
            child.wait()


if __name__ == "__main__":
    unittest.main()
