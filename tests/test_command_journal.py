"""The write-ahead command journal (command_journal.py; plan v2 Phase C "Write-ahead command journal", decision
37): the before line is on disk before the command runs (even when it raises), a torn last line is tolerated, a
replay rebuilds the project byte-identical to the editor's (compare to_dict), a missing media file stops the
replay with a plain sentence and the rest listed, a save truncates the journal, 1 000 commands are journaled in
under a second, a big argument is kept as a hash, a lost line marks a gap. No window, no network."""

import json
import os
from pathlib import Path
import queue
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import command_catalog
import command_journal
import command_layer
from command_journal import CommandJournal, read, replay
from project import Editor, Project, Source, new_id
from project_store import load_project, save_project

command_catalog.install_commands()


class ProbingEditor(Editor):
    """A command that looks at the journal while it runs, then fails (the write-ahead check)."""
    journal = None
    seen = None

    def probe(self, note: str = "x"):
        self.journal.flush()
        ProbingEditor.seen = read(self.journal.path)
        raise RuntimeError(f"boom {note}")


TEST_COMMANDS = [
    command_layer.CommandSpec("test.probe", "probe", "Probe", "Fails after reading the journal (tests).", "Never.",
                              command_layer.params_of(ProbingEditor.probe), "nothing", example={"args": {}}),
]


def setUpModule():
    command_layer.install(ProbingEditor, TEST_COMMANDS)


def tearDownModule():  # The registry is shared: the round-trip tests must not see these.
    for spec in TEST_COMMANDS:
        command_layer.unregister(spec.id)


def _source(path, name="talk.mp4", duration=6500) -> Source:
    return Source(new_id(), str(path), name, "Video", duration, True, True, 1920, 1080, 30.0)


class JournalCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-command-journal-")
        self.root = Path(self.temporary.name)
        self.media = self.root / "talk.mp4"
        self.media.write_bytes(b"not really a video")
        self.file = self.root / "talk.cutroom.json"
        project = Project.new("Talk")
        project.sources.append(_source(self.media))
        project.sources[0].id = "talk"
        save_project(project, self.file)
        self.journal = CommandJournal(self.root / "appdata")

    def tearDown(self):
        self.journal.stop()
        self.temporary.cleanup()

    def _editor(self, journal=None):
        """The editor of the saved file, journaled from that file (an open)."""
        editor = Editor(load_project(self.file))
        journal = journal or self.journal
        journal.watch(editor)
        journal.start(editor, self.file)
        return editor

    def _lines(self, journal=None):
        journal = journal or self.journal
        self.assertTrue(journal.flush())
        return [json.loads(line) for line in journal.path.read_text(encoding="utf-8").splitlines()]


class WriteAheadTests(JournalCase):
    def test_the_before_line_is_on_disk_before_the_command_runs_and_stays_when_it_raises(self):
        editor = ProbingEditor(load_project(self.file))
        ProbingEditor.journal = self.journal
        self.journal.watch(editor)
        self.journal.start(editor, self.file)
        with command_layer.source(editor, "ui"):
            with self.assertRaises(RuntimeError):
                editor.probe(note="loudly")
        seen = ProbingEditor.seen
        self.assertEqual(len(seen.entries), 1, "The before line was on disk while the command ran")
        entry = seen.entries[0]
        self.assertEqual((entry.command, entry.args, entry.source, entry.finished),
                         ("test.probe", {"note": "loudly"}, "ui", False))
        lines = self._lines()
        self.assertEqual([line["phase"] for line in lines], ["base", "before", "after"])
        self.assertEqual(lines[0]["file"], str(self.file))
        self.assertEqual(lines[0]["size"], self.file.stat().st_size)
        self.assertEqual((lines[2]["ok"], lines[2]["error"], lines[2]["changed"]),
                         (False, "RuntimeError: boom loudly", False))
        self.assertEqual(lines[1]["seq"], lines[2]["seq"])
        self.assertEqual(self.journal.path,
                         self.root / "appdata" / "journal" / "commands" / f"{editor.project.id}.jsonl")

    def test_a_refusal_and_a_change_are_both_journaled_with_the_ids_made(self):
        editor = self._editor()
        clip = editor.add_clip("talk", "v1", start_ms=0, in_ms=0, duration_ms=6500)
        with self.assertRaises(ValueError):
            editor.split_clip(clip, 9_000_000)
        marker = editor.add_marker(1000, "Here")
        lines = self._lines()
        afters = [line for line in lines if line["phase"] == "after"]
        self.assertEqual([line["ok"] for line in afters], [True, False, True])
        self.assertEqual(afters[0]["ids"], [clip])
        self.assertEqual(afters[2]["ids"], [marker])
        self.assertTrue(afters[1]["error"].startswith("ValueError"))
        self.assertEqual([line["revision"] for line in lines if line["phase"] == "before"], [0, 1, 1])
        self.assertEqual(afters[2]["revision"], 2)
        contents = read(self.journal.path)
        self.assertEqual([entry.replayable for entry in contents.entries], [True, False, True])

    def test_a_scratch_editor_is_not_journaled_and_paused_commands_are_not_either(self):
        editor = self._editor()
        scratch = Editor(editor.project)
        scratch.add_marker(10, "scratch")
        command_layer.dry_run(editor, "marker.add", {"position_ms": 20, "name": "dry"})
        with self.journal.paused():
            editor.add_marker(30, "paused")
        editor.add_marker(40, "journaled")
        lines = self._lines()
        self.assertEqual([line["args"]["name"] for line in lines if line["phase"] == "before"], ["journaled"])

    def test_a_project_reset_under_the_editor_starts_a_new_journal_by_itself(self):
        editor = self._editor()
        editor.add_marker(10, "old project")
        self.assertTrue(self.journal.flush())
        old_path = self.journal.path
        editor.reset(Project.new("Fresh"), saved=True)
        editor.add_marker(20, "fresh project")
        lines = self._lines()
        self.assertNotEqual(self.journal.path, old_path)
        self.assertEqual(lines[0]["phase"], "base")
        self.assertIsNone(lines[0]["file"])
        self.assertEqual(lines[0]["project"]["name"], "Fresh", "A project never saved is kept whole in the base")
        self.assertEqual([line["args"]["name"] for line in lines if line["phase"] == "before"], ["fresh project"])


class ReaderTests(JournalCase):
    def test_a_torn_last_line_is_dropped_and_the_rest_is_read(self):
        editor = self._editor()
        editor.add_marker(100, "One")
        editor.add_marker(200, "Two")
        self.assertTrue(self.journal.flush())
        with self.journal.path.open("ab") as stream:
            stream.write(b'{"phase": "before", "seq": 3, "time": 1.0, "command": "marker.add", "args": {"pos')
        contents = read(self.journal.path)
        self.assertEqual(contents.note, "torn")
        self.assertEqual([entry.args["name"] for entry in contents.entries], ["One", "Two"])
        self.assertTrue(all(entry.replayable for entry in contents.entries))
        result = replay(self.file, self.journal.path)
        self.assertEqual(result.count, 2)
        self.assertEqual(result.stopped, "")
        self.assertEqual(result.project.to_dict(), editor.project.to_dict())

    def test_a_damaged_line_before_the_end_ends_what_is_trusted(self):
        editor = self._editor()
        editor.add_marker(100, "One")
        self.assertTrue(self.journal.flush())
        with self.journal.path.open("ab") as stream:
            stream.write(b'{"phase": "before", "seq": 2, "co\n')
            after = {"phase": "after", "seq": 2, "ok": True, "revision": 2, "changed": True}
            stream.write(json.dumps(after).encode() + b"\n")
        contents = read(self.journal.path)
        self.assertEqual(contents.note, "damaged")
        self.assertEqual(len(contents.entries), 1)
        self.assertEqual(contents.entries[0].args["name"], "One")

    def test_a_gap_line_ends_the_replay_with_a_sentence(self):
        editor = self._editor()
        editor.add_marker(100, "One")
        self.assertTrue(self.journal.flush())
        real = self.journal._queue

        class Full:
            def put_nowait(self, item):
                raise queue.Full

        self.journal._queue = Full()
        editor.add_marker(200, "Lost")  # Both of its lines are dropped: the queue was full.
        self.journal._queue = real
        self.assertEqual(self.journal._pending, 0, "A dropped line is not waited for")
        editor.add_marker(300, "After the gap")
        lines = self._lines()
        self.assertEqual([line["phase"] for line in lines], ["base", "before", "after", "gap", "before", "after"])
        contents = read(self.journal.path)
        self.assertEqual((contents.note, [entry.args["name"] for entry in contents.entries]), ("gap", ["One"]))
        result = replay(self.file, self.journal.path)
        self.assertEqual(result.count, 1)
        self.assertIn("lost lines", result.stopped)


class ReplayTests(JournalCase):
    def test_replay_rebuilds_the_project_byte_identical_to_the_editor(self):
        editor = self._editor()
        clip = editor.add_clip("talk", "v1", start_ms=0, in_ms=0, duration_ms=6500)
        right = editor.split_clip(clip, 2000)
        editor.add_effect(right, "transform")  # An effect id comes from effects.new_effect (uuid4 there).
        with command_layer.group(editor, "Three markers"):
            for position in (500, 1500, 2500):
                editor.add_marker(position, f"m{position}")
        with command_layer.group(editor, "Three markers"):  # The same label again: a second group.
            editor.add_marker(3500, "m3500")
            editor.set_sequence_settings(width=1280, height=720, fps=30)
        editor.undo()                       # Takes the whole second group back.
        editor.redo()
        with self.assertRaises(ValueError):
            editor.split_clip(right, 9_000_000)   # Refused: nothing to replay.
        editor.remove_clip(clip)
        editor.undo()
        editor.go_to_history(2)
        editor.add_marker(6000, "after the jump")
        second = self.root / "second.mp4"
        second.write_bytes(b"x")
        added = editor.add_source(_source(second, "second.mp4", 3000))
        editor.add_clip(added, "v2", start_ms=100, in_ms=0, duration_ms=3000)
        self.assertTrue(self.journal.flush())
        pending = self.journal.pending()
        self.assertEqual([(item.project_id, item.name, item.base_file) for item in pending],
                         [(editor.project.id, "Talk", str(self.file))])
        self.assertEqual(pending[0].count, 16)
        self.assertIn("16 commands since your last save of 'talk.cutroom.json'", pending[0].offer_text())
        result = replay(self.file, self.journal.path)
        self.assertEqual(result.stopped, "")
        self.assertEqual(result.count, 16)
        self.assertEqual([entry.command for entry in result.skipped], ["clip.split"])
        self.assertEqual(result.left, [])
        self.assertEqual(result.project.to_dict(), editor.project.to_dict(), "Ids and all")
        self.assertEqual(result.base.to_dict(), load_project(self.file).to_dict(), "The base is untouched")
        self.assertEqual(result.until, read(self.journal.path).entries[-1].time)
        self.assertEqual(editor.project.to_dict(), editor.project.to_dict())

    def test_a_missing_media_file_stops_the_replay_with_a_sentence_and_the_rest_listed(self):
        editor = self._editor()
        editor.add_marker(100, "Before")
        before_import = editor.project.to_dict()
        gone = self.root / "gone.mp4"
        gone.write_bytes(b"x")
        added = editor.add_source(_source(gone, "gone.mp4", 3000))
        editor.add_clip(added, "v1", start_ms=0, in_ms=0, duration_ms=3000)
        editor.add_marker(200, "After")
        self.assertTrue(self.journal.flush())
        gone.unlink()
        result = replay(self.file, self.journal.path)
        self.assertEqual(result.count, 1)
        self.assertEqual(result.stopped, f"The media file gone.mp4 is missing ({gone}), so the replay stopped "
                                         "before command 2 of 4 (media.add, "
                                         f"{time.strftime('%H:%M', time.localtime(result.left[0].time))}).")
        self.assertEqual([entry.command for entry in result.left], ["media.add", "clip.add", "marker.add"])
        self.assertIn("- ", result.left_text())
        self.assertEqual(result.left_text().count("\n"), 2)
        self.assertEqual(result.project.to_dict(), before_import)

    def test_a_command_without_its_result_is_not_replayed(self):
        editor = self._editor()
        editor.add_marker(100, "Done")
        self.assertTrue(self.journal.flush())
        text = self.journal.path.read_text(encoding="utf-8")
        before = [line for line in text.splitlines() if '"phase": "before"' in line][0]
        self.journal.path.write_text(text + before.replace('"seq": 1', '"seq": 2') + "\n", encoding="utf-8")
        result = replay(self.file, self.journal.path)
        self.assertEqual(result.count, 1)
        self.assertIn("has no result for command 2 of 2 (marker.add", result.stopped)
        self.assertEqual(len(result.left), 1)

    def test_a_changed_saved_file_refuses_the_replay(self):
        editor = self._editor()
        editor.add_marker(100, "One")
        self.assertTrue(self.journal.flush())
        time.sleep(0.02)
        save_project(editor.project, self.file)
        result = replay(self.file, self.journal.path)
        self.assertIsNone(result.base)
        self.assertIn("changed after the journal was written", result.stopped)
        self.assertEqual(len(result.left), 1)

    def test_a_project_never_saved_replays_from_the_base_line(self):
        editor = Editor(Project.new("Fresh"))
        self.journal.watch(editor)
        self.journal.start(editor, None)
        editor.add_marker(100, "One")
        editor.add_track("Video")
        self.assertTrue(self.journal.flush())
        result = replay(None, self.journal.path)
        self.assertEqual(result.count, 2)
        self.assertEqual(result.project.to_dict(), editor.project.to_dict())
        self.assertIn("since the project was started", self.journal.pending()[0].offer_text())

    def test_a_big_argument_is_kept_as_a_hash_and_stops_a_replay(self):
        editor = self._editor()
        cues = [[index * 10, index * 10 + 9, f"word {index} " + "x" * 40] for index in range(2500)]
        editor.set_source_transcript("talk", cues)
        editor.add_marker(100, "After")
        lines = self._lines()
        big = lines[1]
        self.assertEqual(big["big"], ["cues"])
        self.assertEqual(set(big["args"]["cues"]), {"@too_big"})
        self.assertGreater(big["args"]["cues"]["@too_big"]["bytes"], command_journal.MAX_ARG_BYTES)
        self.assertEqual(len(big["args"]["cues"]["@too_big"]["sha256"]), 64)
        self.assertLess(len(json.dumps(big)), 2000)
        result = replay(self.file, self.journal.path)
        self.assertEqual(result.count, 0)
        self.assertIn("too big for the journal", result.stopped)
        self.assertEqual([entry.command for entry in result.left], ["media.attach_transcript", "marker.add"])

    def test_a_save_truncates_the_journal_to_the_new_base(self):
        editor = self._editor()
        editor.add_marker(100, "One")
        editor.add_marker(200, "Two")
        self.assertTrue(self.journal.flush())
        self.assertEqual(self.journal.pending()[0].count, 2)
        time.sleep(0.02)
        save_project(editor.project, self.file)
        self.journal.start(editor, self.file)  # What the window does after a save.
        lines = self._lines()
        self.assertEqual([line["phase"] for line in lines], ["base"])
        self.assertEqual((lines[0]["size"], lines[0]["mtime_ns"]),
                         (self.file.stat().st_size, self.file.stat().st_mtime_ns))
        self.assertEqual(self.journal.pending(), [])
        editor.add_marker(300, "Three")
        self.assertTrue(self.journal.flush())
        self.assertEqual(self.journal.pending()[0].count, 1)
        self.journal.discard(editor.project.id)
        self.assertEqual(self.journal.pending(), [])

    def test_replayed_entries_written_again_make_one_undo_group(self):
        editor = self._editor()
        editor.add_marker(100, "One")
        editor.add_marker(200, "Two")
        self.assertTrue(self.journal.flush())
        result = replay(self.file, self.journal.path)
        other = CommandJournal(self.root / "appdata2")
        try:
            fresh = Editor(load_project(self.file))
            other.watch(fresh)
            other.start(fresh, self.file, entries=result.replayed, group="Replay 2 commands")
            with other.paused():
                fresh.restore_checkpoint(result.project)
            fresh.undo()
            self.assertTrue(other.flush())
            again = replay(self.file, other.path)
            self.assertEqual(again.count, 3)
            self.assertEqual(again.project.to_dict(), fresh.project.to_dict())
            self.assertEqual(again.project.to_dict(), load_project(self.file).to_dict(), "One undo took both back")
        finally:
            other.stop()


class SpeedTests(JournalCase):
    def test_a_thousand_commands_are_journaled_in_under_a_second(self):
        """The journal's own cost for 1 000 commands - their before and after lines queued on the editing thread
        (the watcher, driven by hand with a real record) and every line written and fsynced - is under a second
        of the PC's work (CPU time of this process: the wall clock swings with whatever else runs on the PC, and
        the full suite runs beside this test; the wall-clock number is printed). The editor's own time is kept
        out of the gate for the same reason."""
        editor = self._editor()
        record = command_layer.CommandRecord("track.state", {"track_id": "a2", "gain_db": -3.0}, "ui", time.time(),
                                             0.2, True, 1, 2)
        started, cpu_started = time.perf_counter(), time.process_time()
        for _ in range(1000):
            self.journal._watch(editor, "before", record)
            self.journal._watch(editor, "after", record)
        queued = time.perf_counter() - started
        self.assertTrue(self.journal.flush(30))
        total, cpu = time.perf_counter() - started, time.process_time() - cpu_started
        lines = self._lines()
        self.assertEqual(len(lines), 2001)
        self.assertEqual(lines[-1]["seq"], 1000)
        # For the record: real commands through the editor, alone and with the journal (the editor's time varies).
        plain = Editor(load_project(self.file))
        alone_started = time.perf_counter()
        for index in range(1000):
            plain.set_track_state("a2", gain_db=-1.0 - (index % 7))
        alone = time.perf_counter() - alone_started
        with_started = time.perf_counter()
        for index in range(1000):
            editor.set_track_state("a2", gain_db=-1.0 - (index % 7))
        self.assertTrue(self.journal.flush(30))
        with_journal = time.perf_counter() - with_started
        self.assertEqual(len(self._lines()), 4001)
        print(f"\n1000 commands' journal work: {queued * 1000:.0f} ms to queue on the editing thread "
              f"({queued:.3f} ms each), {total * 1000:.0f} ms of wall clock until every line was fsynced, "
              f"{cpu * 1000:.0f} ms of CPU. 1000 real commands: editor alone {alone:.3f} s, with the journal "
              f"fsynced {with_journal:.3f} s.")
        self.assertLess(cpu, 1.0, f"The journal's work for 1000 commands took {cpu:.3f} s of CPU "
                                  f"({total:.3f} s of wall clock)")


if __name__ == "__main__":
    unittest.main()
