"""Plan v2 B5, section 6.4 row 3: the changes overlay after an AI edit.

project_diff.timeline_changes lists what an edit added, removed or changed on the timeline, each with the reason of
the plan step that acted there; auto_edit_review pins the critic's open findings to their times, shows the small
"What changed" list that seeks on click, and clears both at the owner's next edit; the timeline draws the overlay
in theme colours and switches it off with the view option "ai_changes".
"""

import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication, QWidget

import auto_edit_review
from auto_edit_review import AIChangesPresenter, ChangeSet, ChangesWindow, build_changes, open_findings
from auto_plan import Plan, Step
import command_catalog
from project import Editor, Marker, Source, clone_data
from project_diff import clock_text, timeline_changes
from timeline_widget import TimelineWidget
from ui_theme import color as theme_color


def three_clips():
    """A sequence of three 5 s clips of one file on v1: 0-5, 5-10, 10-15 s."""
    editor = Editor()
    source = editor.add_source(Source("talk", str(Path("talk.mp4").resolve()), "Talk", "Video", 20000, True, True,
                                      160, 90, 10.0))
    ids = [editor.add_clip(source, "v1", start, start, 5000) for start in (0, 5000, 10000)]
    return editor, ids


def trace_with(findings, texts, still_open):
    step = SimpleNamespace(kind="observe", inputs={"findings": findings}, observations=texts)
    plan_step = SimpleNamespace(kind="plan", inputs={}, observations=[])
    return SimpleNamespace(steps=[plan_step, step], findings=still_open, id="run-1")


class TimelineChangesTests(unittest.TestCase):
    def test_a_cut_is_one_removal_at_the_join_with_its_reason_and_the_moved_clip_is_not_a_change(self):
        editor, (first, middle, last) = three_clips()
        before = clone_data(editor.project)
        editor.extract_ranges([(5000, 10000)])
        changes = timeline_changes(before, editor.project, reasons=[(4750, 5250, 0.9, "Extract range - a long pause")])
        self.assertEqual([(c["change"], c["kind"], c["id"]) for c in changes], [("removed", "clip", middle)],
                         "The last clip only moved up after the cut: the cut is the change, not that clip")
        removed = changes[0]
        self.assertEqual((removed["start_ms"], removed["end_ms"]), (4750, 5250), "The join where the gap closed")
        self.assertEqual(removed["reason"], "Extract range - a long pause")
        self.assertIn("Removed clip 'Talk' (5.0 s) at 0:05.0", removed["text"])

    def test_added_and_changed_clips_markers_and_sequence_settings_are_listed_in_time_order(self):
        editor, (first, _middle, last) = three_clips()
        before = clone_data(editor.project)
        after = clone_data(before)
        after.clip(first).duration_ms = 4000          # Trimmed.
        after.clip(last).audio_gain_db = -6.0          # Changed in place.
        added = clone_data(after.clip(first))
        added.id, added.track_id, added.start_ms = "title-1", "v2", 2000
        after.clips.append(added)
        after.markers.append(Marker("m1", 7000, "Hook"))
        after.width = 1080
        far = [(14000, 15000, 0.5, "Set gain - louder music")]
        changes = timeline_changes(before, after, reasons=far)
        self.assertEqual([(c["change"], c["kind"], c["start_ms"]) for c in changes],
                         [("changed", "clip", 0), ("added", "clip", 2000), ("added", "marker", 7000),
                          ("changed", "clip", 10000), ("changed", "sequence", None)])
        self.assertIn("duration 5.0 s -> 4.0 s", changes[0]["text"])
        self.assertIn("audio gain db 0.0 -> -6.0", changes[3]["text"])
        self.assertEqual(changes[3]["reason"], "Set gain - louder music", "An overlapping step gives the reason")
        self.assertEqual(changes[0]["reason"], "", "No step within 1.5 s: no reason invented")
        self.assertEqual(changes[4]["text"], "Sequence width: 1920 -> 1080.")
        self.assertEqual(timeline_changes(before, clone_data(before)), [], "No edit, no changes")

    def test_clock_text(self):
        self.assertEqual(clock_text(42_500), "0:42.5")
        self.assertEqual(clock_text(61_000), "1:01.0")
        self.assertEqual(clock_text(-5), "0:00.0")


class FindingsAndChangeSetTests(unittest.TestCase):
    def test_open_findings_are_the_last_looks_findings_still_counted(self):
        trace = trace_with([["face_cut", "c1", 4200], ["black_frame", "c2", 9000], ["bad"]],
                           ["A face is cut off by the edge.", "The picture is black."], {"face_cut": 1})
        self.assertEqual(open_findings(trace), [{"rule_id": "face_cut", "key": "c1", "start_ms": 4200,
                                                 "end_ms": 4201, "text": "A face is cut off by the edge."}])
        self.assertEqual(open_findings(None), [])
        self.assertEqual(open_findings(SimpleNamespace(steps=[], findings={})), [])

    def test_build_changes_gives_each_change_the_plan_steps_reason(self):
        command_catalog.install_commands()
        editor, (_first, middle, _last) = three_clips()
        before = clone_data(editor.project)
        editor.extract_ranges([(5000, 10000)])
        plan = Plan("clean_talk", "one cut", [Step("timeline.extract", {"start_ms": 5000, "end_ms": 10000},
                                                    "a long pause", 0.9)])
        trace = trace_with([["face_cut", "c1", 1200]], ["A face is cut off."], {"face_cut": 1})
        change_set = build_changes(before, editor.project, plan, [0], trace, editor.project.sequence_name)
        self.assertEqual(change_set.title, "Clean a talk")
        self.assertEqual([c["id"] for c in change_set.changes], [middle])
        self.assertIn("a long pause", change_set.changes[0]["reason"])
        lines = change_set.lines()
        self.assertEqual(lines[0][0], 4750)
        self.assertTrue(lines[0][1].startswith("- Removed clip 'Talk'"), lines[0][1])
        self.assertEqual(lines[1], (1200, "! Check at 0:01.2: A face is cut off."))


class ChangesWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_list_seeks_on_click_and_clear_asks_to_clear(self):
        dialog = ChangesWindow()
        try:
            self.assertFalse(dialog.isModal(), "Never blocks the work (decision X2)")
            self.assertFalse(dialog.clear_button.isEnabled())
            change_set = ChangeSet("Sequence 1", "Clean a talk", [
                {"change": "removed", "start_ms": 4750, "end_ms": 5250, "text": "Removed clip 'Talk'.",
                 "reason": "a pause"},
                {"change": "changed", "kind": "sequence", "start_ms": None, "end_ms": None,
                 "text": "Sequence width: 1920 -> 1080.", "reason": ""}],
                [{"start_ms": 9000, "end_ms": 9001, "text": "The picture is black."}])
            dialog.show_changes(change_set)
            self.assertEqual(dialog.list.count(), 3)
            self.assertIn("2 change(s), 1 note(s)", dialog.heading.text())
            seeks, clears = [], []
            dialog.seekRequested.connect(seeks.append)
            dialog.clearRequested.connect(lambda: clears.append(True))
            dialog.list.itemClicked.emit(dialog.list.item(0))
            dialog.list.itemClicked.emit(dialog.list.item(1))  # A sequence setting has no time: no seek.
            dialog.list.itemClicked.emit(dialog.list.item(2))
            self.assertEqual(seeks, [4750, 9000])
            dialog.clear_button.click()
            self.assertEqual(clears, [True])
        finally:
            dialog.deleteLater()


class TimelineOverlayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.editor, self.ids = three_clips()
        self.timeline = TimelineWidget()
        self.timeline.resize(1200, 300)
        self.timeline.set_project(self.editor.project)
        self.timeline._missing_sources = set()
        self.timeline.set_zoom(60.0)
        self.timeline.horizontalScrollBar().setValue(0)
        self.timeline.show()
        self.app.processEvents()

    def tearDown(self):
        self.timeline.close()
        self.timeline.deleteLater()
        self.app.processEvents()

    def test_the_overlay_draws_in_theme_colours_with_tips_and_switches_off(self):
        timeline = self.timeline
        name = self.editor.project.sequence_name
        removed = {"change": "removed", "start_ms": 4750, "end_ms": 5250, "text": "Removed clip 'Talk'.",
                   "reason": "a long pause"}
        setting = {"change": "changed", "start_ms": None, "end_ms": None, "text": "Sequence width."}
        note = {"start_ms": 12000, "end_ms": 12001, "text": "The picture is black."}
        timeline.set_changes(name, [removed, setting], [note])
        changes, notes = timeline.changes_shown()
        self.assertEqual([c["start_ms"] for c in changes], [4750], "A setting has no place on the timeline")
        self.assertEqual(len(notes), 1)
        x = round(timeline._x_for_time(5000))
        bar_y = timeline.RULER_HEIGHT + 1
        image = timeline.viewport().grab().toImage()
        self.assertEqual(image.pixelColor(x, bar_y).name(), theme_color("state.danger").name(),
                         "The bar under the ruler is the removal's colour token")
        tip = timeline._change_tip(timeline._changes_at(QPoint(x, bar_y)))
        self.assertEqual(tip, "Auto Edit: Removed clip 'Talk'. - a long pause")
        pin = QPoint(round(timeline._x_for_time(12000)), timeline.RULER_HEIGHT + timeline.CHANGE_BAR + 2
                     + timeline.NOTE_RADIUS)
        self.assertEqual(timeline._note_at(pin), note)
        timeline.set_changes("Another sequence", [removed], [note])
        self.assertEqual(timeline.changes_shown(), ([], []), "Drawn for its own sequence only")
        timeline.set_changes(name, [removed], [note])
        timeline.set_view_option("ai_changes", False)
        self.assertEqual(timeline.changes_shown(), ([], []))
        self.assertEqual(timeline._changes_at(QPoint(x, bar_y)), [])
        image = timeline.viewport().grab().toImage()
        self.assertNotEqual(image.pixelColor(x, bar_y).name(), theme_color("state.danger").name())
        self.assertIn(("ai_changes", "AI Changes (what Auto Edit changed)"), TimelineWidget.VIEW_OPTIONS)


class PresenterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()

    def setUp(self):
        self.window = QWidget()
        self.window.timeline = TimelineWidget(self.window)
        self.editor, self.ids = three_clips()
        self.window.timeline.set_project(self.editor.project)
        self.presenter = AIChangesPresenter(self.window)

    def tearDown(self):
        self.presenter.shutdown()
        self.window.deleteLater()
        self.app.processEvents()

    def _record(self):
        before = clone_data(self.editor.project)
        self.editor.extract_ranges([(5000, 10000)])
        self.window.timeline.set_project(self.editor.project)
        plan = Plan("clean_talk", "one cut", [Step("timeline.extract", {"start_ms": 5000, "end_ms": 10000},
                                                    "a long pause", 0.9)])
        return self.presenter.record(before, self.editor.project, plan, [0], None, self.editor.project.sequence_name)

    def test_record_shows_it_and_the_owners_next_edit_clears_it(self):
        self._record()
        self.assertEqual(len(self.window.timeline.changes_shown()[0]), 1)
        self.presenter._command_done(SimpleNamespace(changed=True, source="auto_edit"), None, None)
        self.assertIsNotNone(self.presenter.current, "Auto Edit's own commands do not clear it")
        self.presenter._command_done(SimpleNamespace(changed=False, source="ui"), None, None)
        self.assertIsNotNone(self.presenter.current, "A command that changed nothing does not clear it")
        self.editor.add_marker(1000, "Mine")  # Through the command layer: the listener hears it.
        self.assertIsNone(self.presenter.current)
        self.assertEqual(self.window.timeline.changes_shown(), ([], []))

    def test_toggle_shows_the_list_and_clear_and_seek_work_from_it(self):
        self._record()
        seeks = []
        self.window.timeline.seekRequested.connect(seeks.append)
        self.presenter.toggle(True)
        dialog = self.presenter.dialog
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.list.count(), 1)
        dialog.list.itemClicked.emit(dialog.list.item(0))
        self.assertEqual(seeks, [4750])
        self.presenter.toggle(False)
        self.assertFalse(dialog.isVisible())
        self.assertFalse(self.presenter.shown())
        self.presenter.toggle(True)
        self.assertTrue(self.presenter.shown())
        dialog.clear_button.click()
        self.assertIsNone(self.presenter.current)
        self.assertEqual(dialog.list.count(), 0)
        self.presenter.toggle(False)


class AutoEditApplyTests(unittest.TestCase):
    """The controller records each applied plan on the window's presenter, and the menu action toggles it."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_an_applied_plan_shows_on_the_timeline(self):
        import main_window
        folder = tempfile.TemporaryDirectory(prefix="cutroom-overlay-")
        window = main_window.MainWindow(data_dir=Path(folder.name) / "appdata", offer_recovery=False)
        window._error = mock.Mock()
        try:
            editor, _ids = three_clips()
            window.editor.reset(editor.project, saved=True)
            window._refresh()
            plan = Plan("clean_talk", "one cut", [Step("timeline.extract", {"start_ms": 5000, "end_ms": 10000},
                                                        "a long pause", 0.9)])
            self.assertTrue(window.auto_edit.apply_now(plan, None, {}))
            window._error.assert_not_called()
            changes, _notes = window.timeline.changes_shown()
            self.assertEqual([(c["change"], c["start_ms"]) for c in changes], [("removed", 4750)])
            self.assertIn("a long pause", changes[0]["reason"])
            self.assertTrue(window.ai_changes_action.isCheckable())
            window.ai_changes_action.trigger()  # Off.
            self.assertEqual(window.timeline.changes_shown(), ([], []))
            window.ai_changes_action.trigger()  # On, with the list.
            self.assertEqual(window.ai_changes().dialog.list.count(), 1)
            window._edit(lambda: window.editor.add_marker(500, "Mine"))
            self.assertIsNone(window.ai_changes().current, "The owner's next edit clears it")
        finally:
            window.ai_changes().shutdown()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()
            folder.cleanup()


if __name__ == "__main__":
    unittest.main()
