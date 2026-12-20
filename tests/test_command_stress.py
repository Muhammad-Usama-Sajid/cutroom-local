"""Random command sequences (owner's command-layer safeguards: random stress tests with the independent validator).

Seeded, so a failure is reproducible: it prints the seed, the round and the exact command list. The unit suite runs
a short version; benchmarks/stress_commands.py runs the long overnight version with the same code.

Each step picks a registered command and runs its test example's arguments (fixture ids resolved against the
current project, numbers jittered) on an evolving project; a refusal (ValueError, the editor's normal "cannot do
that here") is fine, anything else is a bug. After every accepted step the independent validator must pass, and
undo must restore the previous project exactly.
"""

import os
import random
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import command_catalog
import command_layer
from command_fixtures import basic, resolve
from project import clone_data
from project_validator import check

command_catalog.install_commands()

SEED = 20261106


def _jitter(value, name, rng):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return value
    if name.endswith("_ms") or name in ("frames", "delta_ms", "position_ms"):
        return type(value)(value + rng.choice((-1, 1)) * rng.randint(0, 3000)) if isinstance(value, int) else value
    return value


def run_sequence(seed: int, rounds: int, steps: int):
    """Returns (failures, statistics). A failure is a dict with the seed, round, step and the commands so far."""
    rng = random.Random(seed)
    specs = sorted(command_layer.REGISTRY.values(), key=lambda s: s.id)
    failures, accepted, refused = [], 0, 0
    for round_number in range(rounds):
        editor, refs = basic()
        done = []
        for step in range(steps):
            spec = rng.choice(specs)
            example = spec.example
            try:
                results = []
                for command_id, arguments in example.get("setup", []):
                    setup = command_layer.get(command_id)
                    results.append(getattr(editor, setup.method)(**resolve(arguments, editor, refs, results)))
                args = resolve(example.get("args", {}), editor, refs, results)
                args = {name: _jitter(value, name, rng) for name, value in args.items()}
            except (ValueError, KeyError, IndexError) as refusal:  # Its setup or ids no longer fit this project.
                refused += 1
                done.append(f"{spec.id} (setup refused: {type(refusal).__name__})")
                continue
            before = clone_data(editor.project)
            try:
                getattr(editor, spec.method)(**args)
            except ValueError:
                refused += 1
                done.append(f"{spec.id} (refused)")
                if editor.project != before:
                    failures.append({"seed": seed, "round": round_number, "step": step, "command": spec.id,
                                     "problem": "a refused command changed the project", "commands": list(done)})
                continue
            except Exception as error:  # noqa: BLE001 - a bug: report it with the sequence that led to it
                failures.append({"seed": seed, "round": round_number, "step": step, "command": spec.id,
                                 "problem": f"{type(error).__name__}: {error}", "commands": list(done)})
                done.append(f"{spec.id} (CRASHED)")
                continue
            accepted += 1
            done.append(spec.id)
            violations = check(editor.project)
            if violations:
                failures.append({"seed": seed, "round": round_number, "step": step, "command": spec.id,
                                 "problem": "; ".join(map(str, violations[:3])), "commands": list(done)})
                break
            if editor.project != before and rng.random() < 0.15:
                after = clone_data(editor.project)
                editor.undo()
                if editor.project != before:
                    failures.append({"seed": seed, "round": round_number, "step": step, "command": spec.id,
                                     "problem": "undo did not restore the project", "commands": list(done)})
                    break
                editor.redo()
                if editor.project != after:
                    failures.append({"seed": seed, "round": round_number, "step": step, "command": spec.id,
                                     "problem": "redo did not restore the change", "commands": list(done)})
                    break
                done.append("(undo, redo)")
    return failures, {"accepted": accepted, "refused": refused}


class CommandStressTests(unittest.TestCase):
    def test_random_command_sequences_keep_every_invariant(self):
        failures, stats = run_sequence(SEED, rounds=6, steps=45)
        self.assertGreater(stats["accepted"], 60, f"Enough commands were really applied: {stats}")
        if failures:
            first = failures[0]
            self.fail(f"{len(failures)} failure(s). First: seed {first['seed']} round {first['round']} step "
                      f"{first['step']}: {first['command']}: {first['problem']}\nCommands: {first['commands']}")


if __name__ == "__main__":
    unittest.main()
