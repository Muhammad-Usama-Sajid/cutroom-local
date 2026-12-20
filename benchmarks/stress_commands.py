"""Overnight random command stress test (owner's command-layer safeguards).

    python benchmarks/stress_commands.py --seeds 50 --rounds 20 --steps 200 [--data-dir <dir>]

Runs the same sequences as tests/test_command_stress.py with many seeds and longer runs. Every failure (a crash, a
broken invariant, an undo that does not restore the project, a refusal that changed the project) is printed with
its seed and exact command list, saved to benchmarks/stress/<time>.json and written as an issue report (category
"command-layer") in <data-dir>/ISSUES so the owner can hand it to Claude Code.
"""

import argparse
import json
import os
from pathlib import Path
import sys
import time

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seeds", type=int, default=20)
    parser.add_argument("--first-seed", type=int, default=1)
    parser.add_argument("--rounds", type=int, default=10)
    parser.add_argument("--steps", type=int, default=150)
    parser.add_argument("--data-dir", type=Path, default=None, help="where ISSUES are written (default: none)")
    args = parser.parse_args()
    from test_command_stress import run_sequence
    from issue_reports import IssueReports
    reports = IssueReports(args.data_dir) if args.data_dir else None
    started = time.perf_counter()
    all_failures, totals = [], {"accepted": 0, "refused": 0}
    for seed in range(args.first_seed, args.first_seed + args.seeds):
        failures, stats = run_sequence(seed, args.rounds, args.steps)
        totals = {key: totals[key] + stats[key] for key in totals}
        all_failures += failures
        print(f"seed {seed}: {stats['accepted']} applied, {stats['refused']} refused, {len(failures)} failure(s)", flush=True)
        for failure in failures:
            print(f"  FAILURE round {failure['round']} step {failure['step']}: {failure['command']}: {failure['problem']}")
            if reports is not None:
                reports.report(category="command-layer", severity="error",
                               title=f"Stress test: {failure['command']}: {failure['problem']}", where=failure["command"],
                               what_ran={"seed": failure["seed"], "round": failure["round"], "step": failure["step"]},
                               what_happened={"problem": failure["problem"]},
                               reproduce={"commands": failure["commands"],
                                          "how": f"run_sequence({failure['seed']}, rounds={failure['round'] + 1}, "
                                                 f"steps={args.steps}) in tests/test_command_stress.py"})
    out = REPO / "benchmarks" / "stress"
    out.mkdir(parents=True, exist_ok=True)
    path = out / time.strftime("stress-%Y%m%d-%H%M%S.json")
    path.write_text(json.dumps({"seeds": [args.first_seed, args.first_seed + args.seeds - 1], "rounds": args.rounds,
                                "steps": args.steps, "totals": totals, "seconds": round(time.perf_counter() - started, 1),
                                "failures": all_failures}, indent=1), encoding="utf-8")
    print(f"{totals['accepted']} commands applied, {totals['refused']} refused, {len(all_failures)} failure(s). "
          f"Written {path}")
    return 1 if all_failures else 0


if __name__ == "__main__":
    sys.exit(main())
