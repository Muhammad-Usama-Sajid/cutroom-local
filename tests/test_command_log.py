"""Execution log, automatic issue reports and the emergency log (owner's Continue Build Instructions, section 9),
plus the command layer's dispatch budget (performance rule: under 1 ms per command)."""

import json
import os
from pathlib import Path
import statistics
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import command_catalog
import command_layer
from command_fixtures import prepare
from command_log import CommandLog
import issue_reports
from issue_reports import IssueReports
from project import Editor

command_catalog.install_commands()


class BrokenEditor(Editor):
    def explode(self, how: str = "now"):
        raise RuntimeError(f"boom {how}")

    def refuse(self):
        raise ValueError("This track is locked. Unlock it before editing.")


TEST_COMMANDS = [
    command_layer.CommandSpec("test.explode", "explode", "Explode", "Fails on purpose (tests).", "Never.",
                              command_layer.params_of(BrokenEditor.explode), "nothing", example={"args": {}}),
    command_layer.CommandSpec("test.refuse", "refuse", "Refuse", "Refuses on purpose (tests).", "Never.", (), "nothing",
                              example={"args": {}}),
]


def setUpModule():
    command_layer.install(BrokenEditor, TEST_COMMANDS)


def tearDownModule():  # The registry is shared: the round-trip tests must not see these.
    for spec in TEST_COMMANDS:
        command_layer.unregister(spec.id)


class CommandLogTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-command-log-")
        self.root = Path(self.temporary.name)
        self.log = CommandLog(self.root)

    def tearDown(self):
        self.log.stop()
        self.temporary.cleanup()

    def entries(self):
        self.assertTrue(self.log.flush())
        lines = []
        for path in sorted((self.root / "logs").glob("commands-*.jsonl")):
            lines += [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        return lines

    def test_every_command_is_logged_with_where_it_came_from(self):
        editor, args = prepare(command_layer.get("clip.split"))  # Building the fixture is logged too.
        already = len(self.entries())
        with command_layer.source(editor, "ui"):
            editor.split_clip(**args)
        editor.add_marker(1500, "Logged")
        entries = self.entries()[already:]
        self.assertEqual([e["command"] for e in entries], ["clip.split", "marker.add"])
        split = entries[0]
        self.assertEqual((split["source"], split["changed"], split["error"]), ("ui", True, ""))
        self.assertEqual(split["args"]["position_ms"], args["position_ms"])
        self.assertEqual(split["revisions"][1], split["revisions"][0] + 1)
        self.assertEqual(entries[1]["source"], "direct")
        self.assertFalse((self.root / "ISSUES").exists(), "No failure, no issue report")

    def test_an_unexpected_failure_writes_one_issue_report_counted_on_repeats(self):
        editor = BrokenEditor()
        editor.add_marker(100, "Before the failure")
        for _ in range(2):
            with self.assertRaises(RuntimeError):
                editor.explode(how="loudly")
        entries = self.entries()
        self.assertEqual(entries[-1]["error"], "RuntimeError: boom loudly")
        issues = IssueReports(self.root).issues()
        self.assertEqual(len(issues), 1, "The same problem twice is one report")
        issue = issues[0]
        self.assertEqual((issue["count"], issue["status"], issue["category"]), (2, "open", "command"))
        self.assertEqual(issue["what_ran"]["command"], "test.explode")
        self.assertEqual(issue["what_ran"]["args"], {"how": "loudly"})
        self.assertIn("RuntimeError: boom loudly", issue["what_happened"]["trace"])
        self.assertEqual(issue["reproduce"]["commands_before"][0]["command"], "marker.add")
        markdown = (self.root / "ISSUES" / f"issue-{issue['id']}.md").read_text(encoding="utf-8")
        self.assertIn("## How to reproduce", markdown)
        index = (self.root / "ISSUES" / "INDEX.md").read_text(encoding="utf-8")
        self.assertIn("1 open", index)
        IssueReports(self.root).resolve(issue["id"], "abc1234")
        self.assertEqual(IssueReports(self.root).issues()[0]["status"], "resolved")

    def test_a_refusal_is_logged_but_is_not_a_bug_report(self):
        editor = BrokenEditor()
        with self.assertRaises(ValueError):
            editor.refuse()
        self.assertEqual(self.entries()[-1]["error"], "ValueError: This track is locked. Unlock it before editing.")
        self.assertEqual(IssueReports(self.root).issues(), [])

    def test_when_reports_cannot_be_written_the_emergency_log_still_records_it(self):
        reports = IssueReports(self.root)
        with patch.object(issue_reports, "_atomic_write", side_effect=OSError("disk full")):
            self.assertIsNone(reports.report(category="command-layer", title="Registry failed"))
        line = (self.root / "emergency.log").read_text(encoding="utf-8")
        self.assertIn("[issue-report-failed] command-layer: Registry failed", line)
        self.assertIn("disk full", line)

    def test_flush_waits_for_a_record_queued_while_the_writer_finished_the_last_one(self):
        """The reviewer's interleaving: record 2 arrives while the writer thread has just written record 1 and is
        about to look at the queue (the listener's bookkeeping done, the record not yet queued). flush() right
        after must not say "written" with record 2 still unwritten. Also: the record alone is queued."""
        log = self.log
        command_layer.remove_listener(log._listen)  # Driven by hand below.
        record = command_layer.CommandRecord("marker.add", {"position_ms": 1, "name": "x"}, "ui", time.time(), 0.1,
                                             True, 0, 1)
        first_written, after_first, before_second = threading.Event(), threading.Event(), threading.Event()
        calls = []
        real_write = log._write

        def slow_write(*args):
            calls.append(1)
            if len(calls) == 1:
                real_write(*args)
                first_written.set()
                after_first.wait(5)    # Record 1 written; the thread then looks at the queue.
            else:
                before_second.wait(5)  # Record 2 stays unwritten until the test says so.
                real_write(*args)
        log._write = slow_write
        split = _SplitQueue(log._queue)
        log._queue = split
        log._listen(record, "project before", "project after")
        self.assertTrue(first_written.wait(5))
        split.go.clear()
        second = threading.Thread(target=log._listen, args=(record, "project before", "project after"))
        second.start()
        self.assertTrue(split.about_to_put.wait(5))  # Listener 2 has done its bookkeeping, not yet queued.
        after_first.set()
        time.sleep(0.3)                               # The writer thread looks at the queue: empty.
        split.go.set()
        second.join(5)                                # Record 2 is queued now; its write is held back.
        self.assertFalse(log.flush(timeout=0.5), "flush() must not report a record that is still unwritten")
        self.assertEqual(len(self.lines()), 1)
        before_second.set()
        self.assertTrue(log.flush(5))
        self.assertEqual(len(self.lines()), 2)
        self.assertTrue(all(item is record for item in split.items), "The record alone is queued, not the projects")

    def lines(self):
        return [line for path in sorted((self.root / "logs").glob("commands-*.jsonl"))
                for line in path.read_text(encoding="utf-8").splitlines()]


class _SplitQueue:
    """Stands in front of the log's queue: put() pauses between the listener's bookkeeping and the queue when
    ``go`` is cleared, so the writer thread can run in between."""

    def __init__(self, real):
        self._real = real
        self.items = []
        self.about_to_put = threading.Event()
        self.go = threading.Event()
        self.go.set()

    def __getattr__(self, name):
        return getattr(self._real, name)

    def put(self, item):
        if item is not None:
            self.items.append(item)
            self.about_to_put.set()
            self.go.wait(5)
        self._real.put(item)


class DispatchBudgetTests(unittest.TestCase):
    def test_the_command_layer_adds_less_than_a_millisecond(self):
        """The owner's performance rule: dispatch adds under 1 ms per command (logging included)."""
        temporary = tempfile.TemporaryDirectory(prefix="cutroom-dispatch-")
        log = CommandLog(Path(temporary.name))
        try:
            wrapped = Editor.set_track_state
            original = wrapped.__wrapped_command__
            editor_a, _ = prepare(command_layer.get("track.state"))
            editor_b, _ = prepare(command_layer.get("track.state"))
            plain, layered = [], []
            for index in range(240):  # Interleaved, so drift and other load hit both alike.
                gain = -1.0 - (index % 7)
                t0 = time.perf_counter()
                original(editor_a, "a2", gain_db=gain)
                t1 = time.perf_counter()
                wrapped(editor_b, "a2", gain_db=gain)
                t2 = time.perf_counter()
                if index >= 40:  # The first calls warm caches.
                    plain.append(t1 - t0)
                    layered.append(t2 - t1)
            overhead_ms = (statistics.median(layered) - statistics.median(plain)) * 1000
            self.assertLess(overhead_ms, 1.0, f"Dispatch overhead {overhead_ms:.3f} ms")
            self.assertTrue(log.flush())
        finally:
            log.stop()
            temporary.cleanup()


if __name__ == "__main__":
    unittest.main()
