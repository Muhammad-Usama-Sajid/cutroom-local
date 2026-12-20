"""Copy on write in Editor._change (the slow-path audit of 14 November 2026, item 5).

A change used to copy and validate the whole project (one clip move with 1 200 clips: 137 ms). Now it copies only
the records it reaches and checks only what it made (project._fork, _settle, _validate_change). Checked here:
(a) every registered command gives exactly the project the classic path gives (Editor.fast_changes = False), with
and without check mode; (b) undo and redo after it give exactly the classic results too; (c) a broken change is still
refused by the quick check alone, with the classic message; and that untouched records stay shared, a move copies
and checks only a few records, every way of reading a list hands out copies, and check mode catches a change that
alters the committed project or keeps one of its working lists.
"""

import contextlib
import itertools
import json
import os
import re
import sys
import tempfile
import unittest
from unittest import mock
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import command_catalog
import command_layer
from command_fixtures import prepare
from effects import Graphic
import project as project_module
from project import Clip, Editor, Marker, Project, Source, plain_data

command_catalog.install_commands()

_UUID = re.compile(r"\b[0-9a-f]{32}\b")
_TEMP = re.escape(json.dumps(tempfile.gettempdir())[1:-1]) + r"(?:\\\\|/)[^\\/\"]+"


def canonical(project) -> str:
    """The project as saved (field, list and key order count), with each generated id renamed in the order it first
    appears and the fixtures' temporary folders blanked: two runs of one example give the same text."""
    text = re.sub(_TEMP, "<temp>", json.dumps(plain_data(project), default=repr, ensure_ascii=False))
    names: dict[str, str] = {}
    return _UUID.sub(lambda match: names.setdefault(match.group(), f"<id{len(names)}>"), text)


@contextlib.contextmanager
def fixed_ids():
    """uuid4 counts up from 1 in every module that uses it: the same new ids on both paths (some commands order new
    records by id)."""
    real, counter = uuid.uuid4, itertools.count(1)

    def counted():
        return uuid.UUID(int=next(counter))
    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.object(uuid, "uuid4", counted))
        for module in list(sys.modules.values()):
            if module is not None and getattr(module, "uuid4", None) is real:
                stack.enter_context(mock.patch.object(module, "uuid4", counted))
        yield


def twin(editor: Editor) -> Editor:
    """Another editor on the same committed project (never changed in place) with its own history: two runs of one
    example start from exactly the same project, ids and all."""
    other = Editor.__new__(Editor)
    other.__dict__.update(editor.__dict__)
    other._undo, other._redo, other.command_history = list(editor._undo), list(editor._redo), []
    return other


def run_example(spec, prepared, fast: bool, checking: bool) -> dict:
    """Run a command's example on one path: the project after it, after undo and after redo (canonical), the
    history and the error, if any."""
    editor, args = twin(prepared[0]), prepared[1]
    outcome = {"start": canonical(editor.project)}
    with mock.patch.object(Editor, "fast_changes", fast), mock.patch.object(Editor, "check_changes", checking), \
            mock.patch.object(Editor, "check_history", False), fixed_ids():
        try:
            getattr(editor, spec.method)(**args)
        except Exception as error:  # noqa: BLE001 - the same error on both paths is the point
            outcome["error"] = f"{type(error).__name__}: {_UUID.sub('<id>', str(error))}"
            outcome["after"] = canonical(editor.project)
            return outcome
        outcome["after"] = canonical(editor.project)
        outcome["history"] = (editor.history(), editor.history_commands())
        if spec.reversible and editor.can_undo:
            editor.undo()
            outcome["undone"] = canonical(editor.project)
            editor.redo()
            outcome["redone"] = canonical(editor.project)
    return outcome


class EveryCommandTests(unittest.TestCase):
    def test_every_command_gives_the_classic_result_with_undo_and_redo(self):
        compared, skipped = 0, []
        for spec in sorted(command_layer.REGISTRY.values(), key=lambda s: s.id):
            with self.subTest(command=spec.id):
                prepared = prepare(spec)
                classic = run_example(spec, prepared, fast=False, checking=False)
                for checking in (False, True):
                    fast = run_example(spec, prepared, fast=True, checking=checking)
                    if fast != classic and run_example(spec, prepared, fast=False, checking=False) != classic:
                        # The classic path itself gives another project the second time (the time, randomness, or
                        # data the first run kept outside the project): nothing to compare.
                        skipped.append(spec.id)
                        break
                    self.assertEqual(fast.get("error"), classic.get("error"), "The same error")
                    for key in ("start", "after", "undone", "redone", "history"):
                        self.assertEqual(fast.get(key), classic.get(key), f"The same project {key}")
                else:
                    compared += 1
        self.assertGreater(compared, 0.9 * len(command_layer.REGISTRY), f"Almost every example compared: {skipped}")

    def test_a_group_gives_the_classic_result(self):
        spec = command_layer.get("clip.split")
        results = []
        for fast in (False, True):
            editor, args = prepare(spec)
            with mock.patch.object(Editor, "fast_changes", fast), mock.patch.object(Editor, "check_changes", False):
                with command_layer.group(editor, "Auto Edit apply"):
                    editor.split_clip(**args)
                    editor.set_clip_audio(args["clip_id"], gain_db=-6.0)
                    editor.add_marker(1234, "Grouped")
                after = canonical(editor.project)
                editor.undo()
                undone = canonical(editor.project)
                editor.redo()
                results.append((after, undone, canonical(editor.project), editor.history()))
        self.assertEqual(results[0], results[1])


def long_talk(pieces: int = 600) -> Editor:
    """600 talk pieces and 600 captions, each caption with its own graphic: a cleaned 30-minute talk."""
    project = Project.new("Long talk")
    project.sources.append(Source("src-talk", "C:/fixtures/talk.mp4", "talk.mp4", "Video", 3_600_000, True, True,
                                  1920, 1080, 30.0))
    for n in range(pieces):
        project.clips.append(Clip(f"talk-{n}", "src-talk", "v1", n * 3000, n * 5000, 2500))
        project.sources.append(Source(f"cap-src-{n}", "", f"cap{n}", "Graphic", 2900, True, False, 1920, 1080,
                                      graphic=Graphic(kind="text", text=f"Caption {n}")))
        project.clips.append(Clip(f"cap-{n}", f"cap-src-{n}", "v2", n * 3000, 0, 2900))
    project.markers.append(Marker("m-1", 1000, "Start"))
    return Editor(project)


class CopyOnWriteTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(Editor, "check_changes", False)  # The path the app runs, without the checks.
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_move_copies_and_checks_only_a_few_records(self):
        editor = long_talk()
        before = editor.project
        with mock.patch.object(project_module._Fork, "take", autospec=True,
                               side_effect=project_module._Fork.take) as take, \
                mock.patch.object(project_module, "_check_clip", side_effect=project_module._check_clip) as check, \
                mock.patch.object(project_module, "_check_source",
                                  side_effect=project_module._check_source) as source_check:
            editor.move_clip("cap-300", 900_007)
        copied = [type(call.args[3]).__name__ for call in take.call_args_list]
        # The clip; tracks are few and may be read in a loop (the background nasheed keeper looks for its track).
        self.assertEqual([name for name in copied if name != "Track"], ["Clip"])
        self.assertEqual(check.call_count, 1)
        self.assertEqual(source_check.call_count, 0)
        after = editor.project
        moved = after.clip("cap-300")
        self.assertEqual(moved.start_ms, 900_007)
        self.assertEqual(before.clip("cap-300").start_ms, 900_000, "The committed project is never changed")
        shared = sum(a is b for a, b in zip(before.clips, after.clips))
        self.assertEqual(shared, len(after.clips) - 1, "Every other clip is the same record, shared")
        self.assertTrue(all(a is b for a, b in zip(before.sources, after.sources)))
        self.assertIs(type(after.clips), list)

    def test_a_record_only_read_is_shared_again(self):
        editor = long_talk(20)
        before = editor.project

        def read(project):
            project.clip("talk-3").start_ms = project.clip("talk-3").start_ms  # The same value, the same object.
            return [clip.duration_ms for clip in project.clips]  # A loop copies every clip it reaches.
        editor._change(read)
        self.assertFalse(editor.can_undo, "Nothing changed")
        self.assertTrue(all(a is b for a, b in zip(before.clips, editor.project.clips)))

    def test_every_way_of_reading_a_list_hands_out_copies(self):
        editor = long_talk(10)
        before = editor.project
        committed = canonical(before)

        def touch_everything(project):
            clips = project.clips
            for clip in reversed(clips):
                clip.audio_gain_db = -1.0
            for clip in clips[2:5]:
                clip.label = "slice"
            clips[-1].label = "last"
            clips.copy()[0].label = "copy"
            (clips + [])[1].label = "added"
            ([] + clips)[6].label = "added"
            (clips * 1)[7].label = "repeated"
            sorted(clips, key=lambda c: c.id)[0].volume_keys.append([0, -3.0])
            list(clips)[8].effects.append(project_module.new_effect("blur"))
            next(iter(project.sources)).name = "Talk"
            popped = clips.pop(9)
            popped.label = "popped"
            clips.append(popped)
            project.markers[0].name = "Changed"
        editor._change(touch_everything)
        self.assertEqual(canonical(before), committed, "The committed project is exactly as it was")
        self.assertEqual(editor.project.sources[0].name, "Talk")
        self.assertEqual(editor.project.markers[0].name, "Changed")
        self.assertEqual(editor.project.clips[-1].label, "popped")
        editor.undo()
        self.assertEqual(canonical(editor.project), committed)

    def test_a_list_built_inside_a_change_holds_copies(self):
        editor = long_talk(10)
        before = editor.project
        committed = canonical(before)

        def rebuild(project):
            project.clips = [clip for clip in project.clips if clip.id != "talk-0"]
            for clip in project.clips:
                clip.label = "kept"
            project.sources = list(project.sources)
            project.sources[0].name = "Rebuilt"
        editor._change(rebuild)
        self.assertEqual(canonical(before), committed)
        self.assertTrue(all(clip.label == "kept" for clip in editor.project.clips))
        self.assertEqual(len(editor.project.clips), len(before.clips) - 1)

    def test_a_long_transcript_is_copied_row_by_row(self):
        editor = long_talk(10)
        editor.project.sources[0].transcript_words = [[n * 400, n * 400 + 300, f"word{n}"] for n in range(500)]
        editor = Editor(editor.project)
        before = editor.project
        committed = canonical(before)
        words = before.source("src-talk").transcript_words
        editor.add_clip("src-talk", "v1", 900_000, 0, 1000)  # Reads the talk's source, changes nothing in it.
        self.assertIs(editor.project.source("src-talk"), before.source("src-talk"), "Shared again")

        def fix_words(project):
            source = project.source("src-talk")
            source.transcript_words[7][2] = "fixed"
            for row in source.transcript_words[100:103]:
                row[1] += 1
            source.name = "Talk"
        editor._change(fix_words)
        self.assertEqual(canonical(before), committed, "The committed transcript is exactly as it was")
        now = editor.project.source("src-talk").transcript_words
        self.assertIs(type(now), list)
        self.assertEqual(now[7][2], "fixed")
        self.assertEqual(now[100][1], words[100][1] + 1)
        self.assertIs(now[8], words[8], "Rows nobody reached are shared")
        editor.undo()
        editor.undo()
        self.assertEqual(canonical(editor.project), committed)

        def move_words(project):  # The list itself goes into a new source: a plain list there.
            source = project.source("src-talk")
            project.sources.append(Source("src-copy", "C:/fixtures/copy.mp4", "copy.mp4", "Video", 3_600_000, True,
                                          True, transcript_words=source.transcript_words))
        editor._change(move_words)
        self.assertIs(type(editor.project.source("src-copy").transcript_words), list)

    def test_a_stored_sequence_is_copied_only_when_reached(self):
        editor = long_talk(50)
        editor.add_sequence("Short")  # The talk is stored; the Short is open.
        piece = editor.add_clip("src-talk", "v1", 0, 0, 1000)
        stored = editor.project.other_sequences["Sequence 1"]
        editor.move_clip(piece, 500)
        self.assertIs(editor.project.other_sequences["Sequence 1"], stored, "Not copied: nothing reached it")
        before = editor.project
        committed = canonical(before)

        def touch(project):
            for record in project.other_sequences.values():
                record["clips"][0]["label"] = "Named in the stored talk"
            name, record = project.other_sequences.popitem()
            project.other_sequences.setdefault(name, record)["clips"][1]["label"] = "Second"
            project.other_sequences = {**project.other_sequences}
        editor._change(touch)
        self.assertEqual(canonical(before), committed, "The committed stored sequence is exactly as it was")
        now = editor.project.other_sequences["Sequence 1"]["clips"]
        self.assertEqual((now[0]["label"], now[1]["label"]), ("Named in the stored talk", "Second"))
        self.assertIs(type(editor.project.other_sequences), dict)
        editor.switch_sequence("Sequence 1")
        self.assertEqual(editor.project.clip(now[0]["id"]).label, "Named in the stored talk")
        editor.undo()
        editor.undo()
        self.assertEqual(canonical(editor.project), committed)

    def test_nothing_changes_when_a_change_fails(self):
        editor = long_talk(10)
        before = editor.project
        committed = canonical(before)

        def fail(project):
            for clip in project.clips:
                clip.start_ms += 1
            raise ValueError("Stopped half-way.")
        with self.assertRaisesRegex(ValueError, "half-way"):
            editor._change(fail)
        self.assertIs(editor.project, before)
        self.assertEqual(canonical(before), committed)


def refused(editor: Editor, operation, fast: bool) -> str:
    """The message a change is refused with on one path ("" when it is accepted)."""
    with mock.patch.object(Editor, "fast_changes", fast), mock.patch.object(Editor, "check_changes", False), \
            mock.patch.object(Editor, "check_history", False):
        start = editor.project
        try:
            editor._change(operation)
        except ValueError as error:
            if editor.project is not start:
                return "the project changed although the change was refused"
            return str(error)
        return ""


def _graphic_with_text(text):
    return Graphic(kind="text", text=text)


BROKEN = {
    "a duplicate clip id": lambda p: setattr(p.clip("cap-2"), "id", "cap-3"),
    "a clip over another": lambda p: setattr(p.clip("cap-2"), "start_ms", 3 * 3000 - 100),
    "a clip moved onto a track it overlaps": lambda p: setattr(p.clip("cap-2"), "track_id", "v1"),
    "a clip past its file": lambda p: setattr(p.clip("talk-2"), "duration_ms", 4_000_000),
    "a gain of the wrong type": lambda p: setattr(p.clip("talk-2"), "audio_gain_db", 0),
    "a speed of the wrong type": lambda p: setattr(p.clip("talk-2"), "speed", True),
    "an unknown source": lambda p: setattr(p.clip("talk-2"), "source_id", "nothing"),
    "an unknown track": lambda p: setattr(p.clip("talk-2"), "track_id", "nothing"),
    "a parent that is not a group": lambda p: setattr(p.clip("cap-2"), "parent_id", "talk-2"),
    "a source that is not a source": lambda p: p.sources.append(Marker("x", 0, "x")),
    "a new clip with a taken id": lambda p: p.clips.append(Clip("talk-1", "src-talk", "a1", 900_000, 0, 1000)),
    "a new overlapping clip": lambda p: p.clips.append(Clip("new-1", "src-talk", "v1", 100, 0, 1000)),
    "a picture source on a sound track": lambda p: p.clips.append(Clip("new-2", "cap-src-1", "a1", 900_000, 0, 10)),
    "one clip twice": lambda p: p.clips.append(p.clips[0]),
    "a shorter source under its clips": lambda p: setattr(p.source("src-talk"), "duration_ms", 1000),
    "a source without a picture under video clips": lambda p: setattr(p.source("src-talk"), "has_video", False),
    "a graphic source that is no graphic": lambda p: setattr(p.source("cap-src-2"), "graphic", None),
    "a caption text of the wrong type": lambda p: setattr(p.source("cap-src-2").graphic, "text", 5),
    "a duplicate source id": lambda p: setattr(p.source("cap-src-2"), "id", "cap-src-3"),
    "a source given a new id": lambda p: setattr(p.source("cap-src-2"), "id", "cap-src-new"),
    "a source taken out": lambda p: p.sources.remove(p.source("cap-src-2")),
    "a duplicate file": lambda p: p.sources.append(Source("src-2", "C:/fixtures/talk.mp4", "again", "Video",
                                                          1000, True, True)),
    "a track routed to no bus": lambda p: setattr(p.track("a1"), "bus", "Music"),
    "a track ducking under itself": lambda p: setattr(p.track("a2"), "duck_under", "a2"),
    "a track of another kind": lambda p: setattr(p.track("v2"), "kind", "Audio"),
    "a track taken out under its clips": lambda p: p.tracks.pop(0),
    "a bus taken out while used": lambda p: (p.audio_buses.pop("Voice"),),
    "a duplicate marker id": lambda p: p.markers.append(Marker("m-1", 5, "Again")),
    "a marker before the start": lambda p: setattr(p.markers[0], "position_ms", -1),
    "an odd sequence width": lambda p: setattr(p, "width", 1921),
    "a new project id": lambda p: setattr(p, "id", "bad id!"),
    "a bad brand kit": lambda p: setattr(p, "brand_kit", {"id": "x"}),
    "a group without its null source": lambda p: setattr(p.clip("cap-2"), "is_group", True),
}


class BrokenChangeTests(unittest.TestCase):
    def editor(self) -> Editor:
        editor = long_talk(8)
        editor.add_audio_bus("Voice")
        editor.set_track_bus("a2", "Voice")
        return editor

    def test_the_quick_check_refuses_what_the_whole_validation_refuses(self):
        for name, operation in BROKEN.items():
            with self.subTest(change=name):
                classic = refused(self.editor(), operation, fast=False)
                self.assertTrue(classic, "The example is a broken change")
                self.assertEqual(refused(self.editor(), operation, fast=True), classic)

    def test_good_changes_pass_the_quick_check(self):
        good = {
            "a move": lambda p: setattr(p.clip("cap-2"), "start_ms", 6100),
            "a caption text": lambda p: setattr(p.source("cap-src-2").graphic, "text", "New text"),
            "a negative zero gain": lambda p: setattr(p.clip("talk-2"), "audio_gain_db", -0.0),
            "a new caption": lambda p: (p.sources.append(Source("cap-new", "", "new", "Graphic", 100, True, False,
                                                                graphic=Graphic(kind="text", text="New"))),
                                        p.clips.append(Clip("cap-new", "cap-new", "v2", 900_000, 0, 100))),
            "a clip taken out": lambda p: p.clips.remove(p.clip("cap-3")),
            "the order of the media": lambda p: p.sources.reverse(),
            "a marker": lambda p: p.markers.append(Marker("m-2", 5, "Two")),
            "a track muted": lambda p: setattr(p.track("a1"), "muted", True),
        }
        for name, operation in good.items():
            with self.subTest(change=name):
                classic_editor, fast_editor = self.editor(), self.editor()
                self.assertEqual(refused(classic_editor, operation, fast=False), "")
                self.assertEqual(refused(fast_editor, operation, fast=True), "")
                self.assertEqual(canonical(fast_editor.project), canonical(classic_editor.project))

    def test_values_equal_but_not_the_same_are_kept_as_the_classic_path_keeps_them(self):
        changes = {"-0.0 for 0.0": lambda p: setattr(p.clip("talk-2"), "audio_gain_db", -0.0),
                   "1.0 for 1": lambda p: setattr(p.clip("talk-2"), "start_ms", 6000.0),
                   "an equal new list": lambda p: setattr(p.source("src-talk"), "protected_ranges", [])}
        for name, operation in changes.items():
            with self.subTest(change=name):
                results = []
                for fast in (False, True):
                    editor = self.editor()
                    results.append((refused(editor, operation, fast), canonical(editor.project), editor.can_undo))
                self.assertEqual(results[1], results[0])


class CheckModeTests(unittest.TestCase):
    def test_check_mode_is_on_in_tests(self):
        self.assertTrue(Editor.check_changes)

    def test_a_change_of_the_committed_project_is_caught(self):
        editor = long_talk(5)

        def bypass(project):
            list.__getitem__(project.clips, 0).label = "changed in place"  # A committed record, not its copy.
        with mock.patch.object(Editor, "check_changes", True), self.assertRaisesRegex(AssertionError, "in place"):
            editor._change(bypass)

    def test_a_working_list_kept_in_the_project_is_caught(self):
        editor = long_talk(5)

        def keep(project):
            project.markers.clear()
            # The working list itself, not a plain list, deep in a record (a record's own fields are made plain).
            project.source("cap-src-1").graphic.word_times = project.markers
        with mock.patch.object(Editor, "check_changes", True), \
                self.assertRaisesRegex(AssertionError, "working lists"):
            editor._change(keep)

    def test_a_group_is_validated_in_full_at_its_end(self):
        editor = long_talk(5)
        before = editor.project
        with mock.patch.object(Editor, "check_changes", False), \
                mock.patch.object(project_module, "_validate_change"):  # A quick check that missed the overlap.
            with self.assertRaisesRegex(ValueError, "overlap"):
                with command_layer.group(editor, "Auto Edit apply"):
                    editor.add_marker(100, "Fine")
                    editor._change(lambda p: setattr(p.clip("cap-1"), "start_ms", 3 * 2000 + 100))
        self.assertEqual(canonical(editor.project), canonical(before), "The whole group is taken back")
        self.assertFalse(editor.can_undo or editor.can_redo)

    def test_the_quick_check_and_the_whole_validation_must_agree(self):
        editor = long_talk(5)
        with mock.patch.object(Editor, "check_changes", True), \
                mock.patch.object(project_module, "_validate_change"), \
                self.assertRaisesRegex(AssertionError, "disagrees"):
            editor._change(lambda p: setattr(p.clip("cap-1"), "start_ms", 3 * 2000 + 100))


if __name__ == "__main__":
    unittest.main()
