"""Plan v2 Phase C "Review player" (review_player.py): Review Cuts (Fast).

The segment model (cuts, ripple deletes, a gap, a speed clip, a J-cut / L-cut of separated sound, a missing file,
titles), the cuts and their reasons from the changes overlay's records, the switching between two players (with fake
players: Qt Multimedia does not play offscreen), the keys, "go to this cut on the timeline", the window opening and
closing offscreen, and the wiring (the menu command, its catalog entry, the button of What Changed and Why).
"""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from effects import Graphic
from project import Clip, Editor, Source, clone_data
from project_diff import timeline_changes
import review_player
from review_player import CutsPlayback, ReviewCutsWindow, build_model, build_segments, main_track


class FakePlayer:
    """Stands in for QtSegmentPlayer: its position moves only with advance(ms)."""

    def __init__(self, name):
        self.name, self.path, self.pos, self.playing, self.rate, self.muted = name, "", 0, False, 1.0, False
        self.loads, self.seeks, self.closed, self._ended = [], [], False, False
        self.last_image, self.on_frame = None, None

    def load(self, path):
        if path != self.path:
            self.path = path
            self.loads.append(path)

    def seek(self, ms):
        self.pos = ms
        self.seeks.append(ms)

    def position(self):
        return self.pos

    def play(self):
        self.playing = True

    def pause(self):
        self.playing = False

    def set_rate(self, rate):
        self.rate = rate

    def set_muted(self, muted):
        self.muted = muted

    def ended(self):
        return self._ended

    def close(self):
        self.closed = True

    def advance(self, ms):
        if self.playing:
            self.pos += round(ms * self.rate)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def editor_with(*spans, path="talk.mp4", name="Talk"):
    """An editor with one 60 s video file and clips on v1: each span (start, in, duration)."""
    editor = Editor()
    source = editor.add_source(Source("talk", str(Path(path).resolve()), name, "Video", 60000, True, True,
                                      160, 90, 10.0))
    ids = [editor.add_clip(source, "v1", start, in_ms, duration) for start, in_ms, duration in spans]
    return editor, source, ids


def plain(segments):
    return [(s.kind, s.start_ms, s.end_ms, s.in_ms, s.out_ms) for s in segments]


class SegmentModelTests(unittest.TestCase):
    def test_a_cut_made_by_extract_is_two_segments_and_one_cut_and_a_split_is_no_cut(self):
        editor, _source, (first, middle, last) = editor_with((0, 0, 5000), (5000, 5000, 5000), (10000, 10000, 5000))
        self.assertEqual(plain(build_segments(editor.project, check_files=False)), [("video", 0, 15000, 0, 15000)],
                         "Three clips that continue each other in one file play as one segment: no cut")
        editor.split_clip(first, 2000)
        self.assertEqual(len(build_segments(editor.project, check_files=False)), 1, "A split is not a cut")
        editor.extract_ranges([(5000, 10000)])
        model = build_model(editor.project, check_files=False)
        self.assertEqual(plain(model.segments), [("video", 0, 5000, 0, 5000), ("video", 5000, 10000, 10000, 15000)])
        self.assertEqual([(cut.at_ms, cut.index) for cut in model.cuts], [(5000, 1)])
        self.assertEqual(model.track_id, "v1")

    def test_ripple_delete_closes_the_gap_and_a_plain_delete_leaves_a_gap(self):
        spans = ((0, 0, 4000), (4000, 20000, 3000), (7000, 40000, 5000))
        editor, _source, (first, middle, last) = editor_with(*spans)
        editor.remove_clip(middle, ripple=True)
        self.assertEqual(plain(build_segments(editor.project, check_files=False)),
                         [("video", 0, 4000, 0, 4000), ("video", 4000, 9000, 40000, 45000)])
        editor, _source, (first, middle, last) = editor_with(*spans)
        editor.remove_clip(middle)
        segments = build_segments(editor.project, check_files=False)
        self.assertEqual([s.kind for s in segments], ["video", "gap", "video"])
        self.assertEqual((segments[1].start_ms, segments[1].end_ms), (4000, 7000))
        model = build_model(editor.project, check_files=False)
        self.assertEqual([cut.at_ms for cut in model.cuts], [4000, 7000], "Into the gap and out of it")

    def test_a_speed_clip_plays_at_its_speed_and_a_speed_out_of_range_is_flagged(self):
        editor, _source, (first, second) = editor_with((0, 0, 4000), (4000, 30000, 4000))
        editor.set_clip_speed(second, 1.5)
        segments = build_segments(editor.project, check_files=False)
        fast = segments[1]
        self.assertEqual(fast.rate, 1.5)
        self.assertEqual(fast.out_ms - fast.in_ms, round(fast.duration_ms * 1.5), "The source span at 150 %")
        self.assertIn("plays at 150% speed", fast.notes)
        self.assertEqual(fast.timeline_at(fast.in_ms + 1500), fast.start_ms + 1000)
        project = clone_data(editor.project)
        next(c for c in project.clips if c.id == second).speed = 8.0  # Older data or another editor's file.
        odd = build_segments(project, check_files=False)[1]
        self.assertEqual(odd.rate, 1.0)
        self.assertTrue(any(note.startswith("speed not shown") for note in odd.notes), odd.notes)

    def test_contiguous_clips_of_one_file_at_two_speeds_join_without_a_cut(self):
        editor, _source, (first, second) = editor_with((0, 0, 4000), (4000, 4000, 4000))
        editor.set_clip_speed(second, 2.0)
        model = build_model(editor.project, check_files=False)
        self.assertEqual(len(model.segments), 2)
        self.assertTrue(model.segments[1].joins_previous)
        self.assertEqual(model.cuts, [], "A speed change inside one take is not a cut")

    def test_j_cut_and_l_cut_of_separated_sound_are_noted_and_unlinked_without_sound_is_silent(self):
        editor, _source, (first, second) = editor_with((0, 0, 5000), (5000, 20000, 5000))
        sound_two = editor.unlink_audio(second)
        sound_one = editor.unlink_audio(first)
        project = clone_data(editor.project)
        clips = {clip.id: clip for clip in project.clips}
        # J-cut: the second clip's sound starts 0.8 s early (under the first picture), in sync with its picture.
        clips[sound_two].start_ms, clips[sound_two].in_ms, clips[sound_two].duration_ms = 4200, 19200, 5800
        # L-cut: the first clip's sound goes on 0.5 s after its picture.
        clips[sound_one].duration_ms = 5500
        model = build_model(project, check_files=False)
        one, two = model.segments
        self.assertTrue(one.sound and two.sound, "Separated sound in sync is heard with its picture")
        self.assertTrue(any(note.startswith("J-cut: its sound starts 0.8 s before") for note in two.notes), two.notes)
        self.assertTrue(any(note.startswith("L-cut: its sound goes on 0.5 s after") for note in one.notes), one.notes)
        self.assertEqual(len(model.cuts[0].notes), 2, "The cut names its J-cut and its L-cut")
        project.clips = [clip for clip in project.clips if clip.id != sound_two]
        silent = build_segments(project, check_files=False)[1]
        self.assertFalse(silent.sound)
        self.assertIn("no sound (unlinked or removed)", silent.notes)

    def test_a_missing_file_titles_on_other_tracks_and_the_main_track_choice(self):
        editor, source, (clip,) = editor_with((0, 0, 4000), path=str(Path(tempfile.gettempdir()) / "no-such.mp4"))
        editor.add_graphic(Graphic(text="Hello"), "v2", 1000, 2000, name="Title")
        model = build_model(editor.project)
        self.assertEqual(model.segments[0].kind, "missing")
        self.assertEqual(model.title_at(1500), "Hello")
        self.assertEqual(model.title_at(3500), "")
        self.assertTrue(any("other video tracks are not shown" in note for note in model.notes))
        self.assertEqual(main_track(editor.project), "v1", "The track of the video file, not the title's")
        sound = Editor()
        voice = sound.add_source(Source("voice", "voice.wav", "Voice", "Audio", 9000, False, True))
        sound.add_clip(voice, "a1", 0, 0, 9000)
        self.assertEqual(main_track(sound.project), "a1", "A sound-only edit plays its sound track")
        self.assertEqual(build_segments(sound.project, check_files=False)[0].kind, "audio")
        self.assertEqual(build_model(Editor().project).segments, [], "An empty timeline has nothing to play")


class CutPositionAndReasonTests(unittest.TestCase):
    def three_jumps(self):
        editor, _source, ids = editor_with((0, 0, 5000), (5000, 20000, 5000), (10000, 40000, 5000))
        return build_model(editor.project, check_files=False)

    def test_next_previous_and_current_cut(self):
        model = self.three_jumps()
        self.assertEqual([cut.at_ms for cut in model.cuts], [5000, 10000])
        self.assertEqual(model.next_cut(0).at_ms, 5000)
        self.assertEqual(model.next_cut(5000).at_ms, 10000, "At a cut, Right goes to the one after")
        self.assertIsNone(model.next_cut(10000))
        self.assertEqual(model.previous_cut(11000).at_ms, 10000)
        self.assertEqual(model.previous_cut(10100).at_ms, 5000, "Just after a cut, Left goes to the one before")
        self.assertIsNone(model.previous_cut(5200))
        self.assertIsNone(model.current_cut(4000))
        self.assertEqual(model.current_cut(7000).at_ms, 5000)

    def test_the_reason_of_the_plan_step_is_attached_to_its_cut(self):
        editor, _source, ids = editor_with((0, 0, 5000), (5000, 5000, 5000), (10000, 10000, 5000))
        before = clone_data(editor.project)
        editor.extract_ranges([(5000, 10000)])
        changes = timeline_changes(before, editor.project, reasons=[(4750, 5250, 0.9, "A long pause")])
        model = build_model(editor.project, changes, check_files=False)
        cut = model.cuts[0]
        self.assertIn("Removed clip 'Talk' (5.0 s) at 0:05.0", cut.text)
        self.assertEqual(cut.reason, "A long pause")
        self.assertIn("Why: A long pause", cut.line(1, 1))
        far = [{"change": "removed", "kind": "clip", "start_ms": 20000, "end_ms": 20500, "text": "x", "reason": "y"},
               {"change": "added", "kind": "clip", "start_ms": 0, "end_ms": 9000, "text": "Added", "reason": "z"},
               {"change": "changed", "kind": "sequence", "start_ms": None, "end_ms": None, "text": "w"}]
        lonely = build_model(editor.project, far, check_files=False).cuts[0]
        self.assertEqual((lonely.text, lonely.reason), ("", ""), "No record near the cut: no reason invented")
        self.assertIn("no AI change recorded here", lonely.line(1, 1))
        self.assertEqual(model.summary(), "1 cut(s) on 'V1', 0:10.0 long, 1 with the AI edit's reason.")


class SwitchingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def playback(self, project):
        self.a, self.b, self.clock = FakePlayer("a"), FakePlayer("b"), Clock()
        return CutsPlayback(build_model(project, check_files=False), (self.a, self.b), clock=self.clock)

    def test_the_next_segment_waits_in_the_second_player_and_the_cut_swaps_players(self):
        editor, _source, ids = editor_with((0, 0, 5000), (5000, 20000, 5000))
        other = editor.add_source(Source("b", str(Path("b.mp4").resolve()), "B", "Video", 9000, True, True, 160, 90,
                                         10.0))
        editor.add_clip(other, "v1", 11000, 1000, 3000)  # A 1 s gap before it.
        playback = self.playback(editor.project)
        self.assertEqual((self.a.path, self.a.seeks), (str(Path("talk.mp4").resolve()), [0]))
        self.assertEqual((self.b.path, self.b.seeks[-1], self.b.muted), (self.a.path, 20000, True),
                         "The next part waits in the second player at its In, silent")
        played = []
        playback.positionChanged.connect(played.append)
        playback.play()
        self.assertTrue(self.a.playing)
        self.a.advance(4995)
        playback.tick()
        self.assertIs(playback.active, self.b, "At the cut the waiting player takes over: no load, no seek")
        self.assertEqual((playback.index, playback.switches, self.b.playing, self.a.playing), (1, 1, True, False))
        self.assertEqual(playback.position(), 5000)
        self.assertFalse(self.b.muted)
        self.b.advance(5000)
        playback.tick()
        self.assertEqual(playback.segment.kind, "gap")
        self.assertFalse(self.b.playing, "A gap is silent")
        self.assertEqual(self.a.path, str(Path("b.mp4").resolve()), "The file after the gap waits in the other")
        self.clock.now += 600
        playback.tick()
        self.assertEqual(played[-1], 10600, "A gap runs on the clock")
        self.clock.now += 400
        playback.tick()
        self.assertEqual((playback.segment.path, playback.active, playback.switches), (self.a.path, self.a, 2))
        self.a.advance(3000)
        playback.tick()
        self.assertFalse(playback.playing, "It stops at the end")
        self.assertEqual(playback.position(), 14000)
        playback.play()
        self.assertEqual(playback.index, 0, "Play at the end starts again")

    def test_a_speed_change_in_one_take_goes_on_in_the_same_player(self):
        editor, _source, (first, second) = editor_with((0, 0, 4000), (4000, 4000, 4000))
        editor.set_clip_speed(second, 2.0)
        playback = self.playback(editor.project)
        self.assertEqual(self.b.loads, [], "Nothing to wait for: the take goes on")
        playback.play()
        self.a.advance(3995)
        playback.tick()
        self.assertEqual((playback.index, playback.active, self.a.rate, playback.switches), (1, self.a, 2.0, 0))
        self.assertEqual(len(self.a.seeks), 1, "No seek at a speed change")

    def test_seek_jumps_and_keys_move_by_cuts_and_two_seconds(self):
        editor, _source, ids = editor_with((0, 0, 5000), (5000, 20000, 5000), (10000, 40000, 5000))
        playback = self.playback(editor.project)
        playback.seek(7000)
        self.assertEqual((playback.index, playback.active.seeks[-1], playback.position()), (1, 22000, 7000))
        self.assertEqual(self.a.loads, [str(Path("talk.mp4").resolve())], "The same file is never opened again")
        self.assertEqual(playback.next_cut().at_ms, 10000)
        self.assertEqual(playback.position(), 10000)
        self.assertEqual(playback.active.seeks[-1], 40000)
        playback.step(-2000)
        self.assertEqual(playback.position(), 8000)
        playback.previous_cut()
        self.assertEqual(playback.position(), 5000)
        playback.previous_cut()
        self.assertEqual(playback.position(), 0, "Before the first cut: the start")
        playback.step(-2000)
        self.assertEqual(playback.position(), 0)
        playback.step(99999)
        self.assertEqual(playback.position(), 14999)

    def test_a_muted_part_is_played_silent(self):
        editor, _source, (first, second) = editor_with((0, 0, 5000), (5000, 20000, 5000))
        sound = editor.unlink_audio(second)
        project = clone_data(editor.project)
        project.clips = [clip for clip in project.clips if clip.id != sound]
        playback = self.playback(project)
        playback.seek(6000)
        self.assertTrue(playback.active.muted)
        playback.seek(1000)
        self.assertFalse(playback.active.muted)


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def window(self, project, **kwargs):
        self.a, self.b, self.seeks = FakePlayer("a"), FakePlayer("b"), []
        window = ReviewCutsWindow(build_model(project, check_files=False), None, seek=self.seeks.append,
                                  players=(self.a, self.b), clock=Clock(), **kwargs)
        self.addCleanup(window.deleteLater)
        return window

    def test_the_window_opens_shows_the_cuts_and_closes(self):
        editor, _source, ids = editor_with((0, 0, 5000), (5000, 20000, 5000), (10000, 40000, 5000))
        editor.add_graphic(Graphic(text="Chapter one"), "v2", 0, 3000, name="Title")
        window = self.window(editor.project)
        window.show()
        self.app.processEvents()
        self.assertIn("Cuts only", window.note.text())
        self.assertIn("program monitor shows the finished picture", window.note.text())
        self.assertEqual(window.cut_list.count(), 2)
        self.assertEqual(window.picture.overlay, "Chapter one", "A title shows as plain text at most")
        self.assertEqual(window.strip.time_at(window.strip._x(10000)), 10000)
        grabbed = window.grab()
        self.assertFalse(grabbed.isNull())
        closed = []
        window.closed.connect(lambda: closed.append(True))
        window.reject()
        self.assertTrue(closed and self.a.closed and self.b.closed, "Esc / Close stops both players")

    def test_the_keys(self):
        editor, _source, ids = editor_with((0, 0, 5000), (5000, 20000, 5000), (10000, 40000, 5000))
        window = self.window(editor.project)
        keys = {shortcut.key().toString(): shortcut for shortcut in window.shortcuts}
        self.assertEqual(sorted(keys), sorted(["Space", "Left", "Right", "J", "L", "Return", "Enter"]))
        keys["Right"].activated.emit()
        self.assertEqual(window.playback.position(), 5000)
        keys["L"].activated.emit()
        self.assertEqual(window.playback.position(), 7000)
        keys["J"].activated.emit()
        keys["J"].activated.emit()
        self.assertEqual(window.playback.position(), 3000)
        keys["Space"].activated.emit()
        self.assertTrue(window.playback.playing)
        self.assertEqual(window.buttons["play"].icon_name, "pause")
        keys["Space"].activated.emit()
        self.assertFalse(window.playback.playing)
        keys["Left"].activated.emit()
        self.assertEqual(window.playback.position(), 0)

    def test_go_to_this_cut_on_the_timeline_seeks_the_main_playhead(self):
        editor, _source, ids = editor_with((0, 0, 5000), (5000, 20000, 5000), (10000, 40000, 5000))
        window = self.window(editor.project, start_ms=7000)
        window.playback.play()
        self.assertEqual(window.go_to_timeline(), 5000)
        self.assertEqual(self.seeks, [5000], "The cut just heard")
        self.assertFalse(window.playback.playing, "It pauses so the owner can work on the timeline")
        self.assertIn("The timeline's playhead is at 0:05.0", window.info.text())
        window.playback.seek(1200)
        window.go_to_timeline()
        self.assertEqual(self.seeks[-1], 1200, "Before the first cut: the position itself")

    def test_the_real_players_are_made_and_closed_offscreen(self):
        editor, _source, ids = editor_with((0, 0, 5000))
        window = ReviewCutsWindow(build_model(editor.project, check_files=False))
        self.addCleanup(window.deleteLater)
        self.assertIsInstance(window.playback.active, review_player.QtSegmentPlayer)
        self.assertEqual(window.playback.active.position(), 0)
        window.close()
        self.assertEqual(window.playback.active.path, "")


class WiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_menu_command_and_its_catalog_entry(self):
        from ui_command_catalog import UI_COMMANDS
        self.assertIn("review_cuts_fast", UI_COMMANDS)
        source = (Path(__file__).resolve().parents[1] / "main_window.py").read_text(encoding="utf-8")
        self.assertIn('self._action("Review Cuts (Fast)...", self.review_cuts', source)
        import main_window
        self.assertTrue(callable(getattr(main_window.MainWindow, "review_cuts", None)))

    def test_what_changed_and_why_has_the_button_when_the_window_can_review(self):
        from auto_plan import Plan
        from auto_edit_ui import PlanReviewDialog

        class Host(QWidget):
            def __init__(self):
                super().__init__()
                self.asked = 0

            def review_cuts(self):
                self.asked += 1

        host = Host()
        self.addCleanup(host.deleteLater)
        plan = Plan("clean_talk", "nothing", [])
        dialog = PlanReviewDialog(plan, host, mode="after")
        self.assertFalse(dialog.review_cuts_button.isHidden())
        dialog.review_cuts_button.click()
        self.assertEqual(host.asked, 1)
        plain = PlanReviewDialog(plan, None, mode="after")
        self.assertTrue(plain.review_cuts_button.isHidden(), "No window to review in: no button")
        self.assertFalse(hasattr(PlanReviewDialog(plan, host), "review_cuts_button"), "Only after an edit")


if __name__ == "__main__":
    unittest.main()
