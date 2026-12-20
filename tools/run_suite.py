"""The full suite, one test module after another, each in its own process, and resumable.

    .\\.venv\\Scripts\\python.exe -B tools\\run_suite.py <results folder> [--only test_a test_b] [--timeout 1800]

Why not ``unittest discover`` alone: this PC has switched itself off under hours of load (November 2026), and one
process for the whole suite then loses everything. Here every module's result is written at once to
<results folder>/results.jsonl; a second run with the same folder skips the modules that are already OK and runs the
rest again. A module counts as OK only when its tests pass AND its process ends with exit code 0 (a crash at exit
after "OK" is not OK). One module runs at a time (docs/TESTING.md: one full suite at a time on this PC).

The last line is the summary: modules, tests, and every module that is not OK with its exit code. The module's own
output is kept in <results folder>/<module>.txt when it is not OK."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
RAN = re.compile(r"^Ran (\d+) tests? in", re.MULTILINE)


def modules(only) -> list[str]:
    names = sorted(path.stem for path in (ROOT / "tests").glob("test_*.py"))
    return [name for name in names if not only or name in only]


def done(results: Path) -> dict:
    """{module: its last record} from an earlier run with the same folder."""
    found = {}
    if results.is_file():
        for line in results.read_text(encoding="utf-8").splitlines():
            try:
                record = json.loads(line)
            except ValueError:
                continue
            found[record["module"]] = record
    return found


def run_module(name: str, timeout: int) -> dict:
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "OPENBLAS_NUM_THREADS": "1", "PYTHONIOENCODING": "utf-8"}
    started = time.perf_counter()
    try:
        ended = subprocess.run([sys.executable, "-B", "-m", "unittest", f"tests.{name}"], cwd=ROOT, env=env,
                               capture_output=True, timeout=timeout)
        output = (ended.stdout + ended.stderr).decode("utf-8", "replace")
        code = ended.returncode
    except subprocess.TimeoutExpired as late:
        output = ((late.stdout or b"") + (late.stderr or b"")).decode("utf-8", "replace") + "\n[timed out]"
        code = -1
    ran = RAN.search(output)
    passed = code == 0 and ran is not None and re.search(r"^OK\b", output, re.MULTILINE) is not None
    return {"module": name, "ok": passed, "exit": code, "tests": int(ran.group(1)) if ran else 0,
            "seconds": round(time.perf_counter() - started, 1), "output": "" if passed else output[-20000:]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--only", nargs="*", default=[])
    parser.add_argument("--timeout", type=int, default=1800)
    args = parser.parse_args()
    args.folder.mkdir(parents=True, exist_ok=True)
    results = args.folder / "results.jsonl"
    earlier = done(results)
    names = modules(set(args.only))
    for number, name in enumerate(names, 1):
        if earlier.get(name, {}).get("ok"):
            continue
        record = run_module(name, args.timeout)
        output = record.pop("output")
        if output:
            (args.folder / f"{name}.txt").write_text(output, encoding="utf-8")
        with results.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record) + "\n")
        earlier[name] = record
        print(f"[{number}/{len(names)}] {name}: {'OK' if record['ok'] else 'NOT OK'} "
              f"({record['tests']} tests, {record['seconds']} s, exit {record['exit']})", flush=True)
    last = [earlier[name] for name in names if name in earlier]
    bad = [f"{record['module']} [exit {record['exit']}]" for record in last if not record["ok"]]
    print(f"SUMMARY: {len(last)} modules, {sum(record['tests'] for record in last)} tests, "
          f"{len(bad)} not OK" + (": " + ", ".join(bad) if bad else ""), flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
