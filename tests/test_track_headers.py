"""Step 16, batch 2: the track headers (docs/STEP16_BATCH2.md section 7; UI_GAP_LIST.md row 11).

Each header has a target tab (V1 / A1, lit for the target track; a click targets it), its name (double-click to
rename), a lock and an eye (picture) or M and S (sound). Rows are 40 to 160 px tall: drag a row's lower edge in
the header, Alt + mouse wheel for every row, or Small / Medium / Large from the header's menu. Clips, clicks, drops
and the marquee follow the rows' own heights, with 1 track and with 40 tracks scrolled. A Master row under the
last track sends its volume once per gesture. The Type tool (T) selects on the timeline as the selection tool
does. The widget never changes the project: it only asks.
"""

import os
from pathlib import Path
import tempfile
import unittest
import warnings

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QDragEnterEvent, QDragMoveEvent, QDropEvent, QMouseEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu

from media_bin_view import source_ids_mime
from project import Editor, Project, Source, Track
from timeline_widget import TimelineWidget

DEFAULT = TimelineWidget.TRACK_HEIGHT


def centre(rect) -> QPoint:
    return rect.center().toPoint()


class TrackHeaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_track_headers_")
        root = Path(self.temporary.name)
        talk, music = root / "talk.mp4", root / "music.wav"
        for path in (talk, music):
            path.write_bytes(b"not decoded by the view")
        self.editor = Editor()  # V1, V2, A1, A2
        self.editor.add_source(Source("talk", str(talk), talk.name, "Video", 20_000, True, True, 320, 180, 30))
        self.editor.add_source(Source("music", str(music), music.name, "Audio", 20_000, False, True))
        self.v1 = self.editor.add_clip("talk", "v1", start_ms=1_000, in_ms=0, duration_ms=2_000)
        self.v2 = self.editor.add_clip("talk", "v2", start_ms=1_000, in_ms=0, duration_ms=2_000)
        self.a1 = self.editor.add_clip("music", "a1", start_ms=1_000, in_ms=0, duration_ms=2_000)
        self.timeline = TimelineWidget()
        self.timeline.resize(1000, 520)
        self.timeline.set_project(self.editor.project)
        self.timeline.show()
        self.app.processEvents()
        self.viewport = self.timeline.viewport()
        self.changes = []
        self.timeline.heightsChanged.connect(self.changes.append)

    def tearDown(self):
        # A wheel turn with Alt or Ctrl can leave Qt's application-wide modifier state behind: a release resets it.
        QTest.keyRelease(self.timeline, Qt.Key.Key_Alt)
        QTest.keyRelease(self.timeline, Qt.Key.Key_Control)
        self.timeline.close()
        self.timeline.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    # ----- helpers
    def refresh(self):
        self.timeline.set_project(self.editor.project)
        self.app.processEvents()

    def clip_rect(self, clip_id):
        return self.timeline._clip_rect(self.editor.project.clip(clip_id))

    def x(self, ms):
        return round(self.timeline._x_for_time(ms))

    def move(self, widget, point, buttons=Qt.MouseButton.LeftButton):
        event = QMouseEvent(QEvent.Type.MouseMove, QPointF(point), QPointF(widget.mapToGlobal(point)),
                            Qt.MouseButton.NoButton, buttons, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(widget, event)

    def drag(self, start, *points, widget=None):
        """Press at ``start``, move through ``points`` and let go at the last one."""
        widget = widget or self.viewport
        QTest.mousePress(widget, Qt.MouseButton.LeftButton, pos=start)
        for point in points:
            self.move(widget, point)
        QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=points[-1] if points else start)
        self.app.processEvents()

    def drop(self, source_ids, point):
        mime = source_ids_mime(source_ids)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            enter = QDragEnterEvent(point, Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                                    Qt.KeyboardModifier.NoModifier)
            moving = QDragMoveEvent(point, Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                                    Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.viewport, enter)
        QApplication.sendEvent(self.viewport, moving)
        ghost_track = self.timeline._drop.track_id if self.timeline._drop else ""
        QApplication.sendEvent(self.viewport, QDropEvent(QPointF(point), Qt.DropAction.CopyAction, mime,
                                                         Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        self.app.processEvents()
        return ghost_track

    def wheel(self, dy, dx=0, modifiers=Qt.KeyboardModifier.AltModifier, y=None):
        y = self.timeline.RULER_HEIGHT + 10 if y is None else y
        position = QPointF(300, y)
        event = QWheelEvent(position, QPointF(self.viewport.mapToGlobal(position.toPoint())), QPoint(),
                            QPoint(dx, dy), Qt.MouseButton.NoButton, modifiers, Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(self.viewport, event)
        self.app.processEvents()

    def all_rows(self, px):
        return {track.id: px for track in self.editor.project.tracks}

    # ----- rows of their own heights
    def test_rows_of_different_heights_place_clips_clicks_drops_and_the_marquee(self):
        timeline, ruler = self.timeline, self.timeline.RULER_HEIGHT
        timeline.set_track_height("v1", 40)
        timeline.set_track_height("v2", 150)
        self.assertEqual([timeline.row_geometry(track_id) for track_id in ("v1", "v2", "a1", "a2")],
                         [(ruler, 40), (ruler + 40, 150), (ruler + 190, DEFAULT), (ruler + 190 + DEFAULT, DEFAULT)])
        for y, expected in ((ruler, "v1"), (ruler + 39, "v1"), (ruler + 40, "v2"), (ruler + 189, "v2"),
                            (ruler + 190, "a1"), (ruler + 190 + 2 * DEFAULT - 1, "a2"),
                            (ruler + 190 + 2 * DEFAULT, None),
                            (ruler - 1, None)):
            track = timeline._track_at(y)
            self.assertEqual(track.id if track else None, expected, f"y = {y}")
        for clip_id, track_id in ((self.v1, "v1"), (self.v2, "v2"), (self.a1, "a1")):
            rect, (top, height) = self.clip_rect(clip_id), timeline.row_geometry(track_id)
            self.assertTrue(top < rect.top() and rect.bottom() < top + height, (track_id, rect, top, height))
        self.assertEqual(self.clip_rect(self.v2).height(), 150 - 14, "A tall row has a tall clip")
        self.assertGreaterEqual(self.clip_rect(self.v1).height(), 30, "A short row still shows its clip")
        # A click low in the tall row selects its clip, not a clip of the row below.
        tall = self.clip_rect(self.v2)
        QTest.mouseClick(self.viewport, Qt.MouseButton.LeftButton, pos=QPoint(round(tall.center().x()),
                                                                              round(tall.bottom()) - 4))
        self.assertEqual(timeline.selected_clip_id, self.v2)
        # Drops land on the row under the pointer, the ghost too.
        drops = []
        timeline.sourcesDropRequested.connect(lambda *args: drops.append(args))
        self.assertEqual(self.drop(["talk"], QPoint(self.x(8_000), ruler + 180)), "v2")
        self.assertEqual(drops[-1][2], "v2", "Low in the tall row is still V2")
        self.assertEqual(self.drop(["music"], QPoint(self.x(8_000), ruler + 195)), "a1")
        self.assertEqual(drops[-1][2], "a1")
        # A marquee drawn in the lower half of the tall row catches only that row's clip.
        self.drag(QPoint(self.x(500), ruler + 175), QPoint(self.x(2_000), ruler + 140),
                  QPoint(self.x(3_500), ruler + 120))
        self.assertEqual(timeline.selected_ids, [self.v2])
        # ...and one from the short row into the tall one catches both, but not A1 below.
        self.drag(QPoint(self.x(500), ruler + 10), QPoint(self.x(2_000), ruler + 80),
                  QPoint(self.x(3_500), ruler + 100))
        self.assertEqual(set(timeline.selected_ids), {self.v1, self.v2})
        # Dragging V1's clip down into the bottom of the tall row moves it to V2.
        moves = []
        timeline.moveRequested.connect(lambda *args: moves.append(args))
        timeline.set_snapping(False)
        timeline.set_selected(None)  # One clip: a selected group would keep its tracks.
        self.drag(centre(self.clip_rect(self.v1)), QPoint(self.x(9_000), ruler + 100),
                  QPoint(self.x(10_000), ruler + 185))
        self.assertEqual(moves[-1][2], "v2")
        self.assertFalse(timeline.grab().toImage().isNull())

    # ----- dragging a row's lower edge
    def test_dragging_a_row_edge_resizes_only_that_row_and_reports_once_on_release(self):
        timeline = self.timeline
        chosen = []
        timeline.trackChosen.connect(chosen.append)
        top, height = timeline.row_geometry("v2")
        edge = QPoint(60, top + height)
        self.move(self.viewport, edge, Qt.MouseButton.NoButton)
        self.assertEqual(self.viewport.cursor().shape(), Qt.CursorShape.SizeVerCursor,
                         "The edge shows it can be dragged")
        self.drag(edge, QPoint(60, top + height + 12), QPoint(60, top + height + 30))
        expected = {"v1": DEFAULT, "v2": DEFAULT + 30, "a1": DEFAULT, "a2": DEFAULT}
        self.assertEqual(timeline.track_heights(), expected)
        self.assertEqual(self.changes, [expected], "One signal, on release")
        self.assertEqual(chosen, [], "Grabbing an edge does not change the target track")
        self.assertEqual(timeline.row_geometry("a1")[0], top + DEFAULT + 30, "The rows below move down")
        # Far down stops at 160 and far up at 40, still one signal per drag.
        edge = QPoint(60, top + DEFAULT + 30)
        self.drag(edge, QPoint(60, edge.y() + 400))
        self.assertEqual(timeline.track_height("v2"), timeline.MAX_TRACK_HEIGHT)
        edge = QPoint(60, top + timeline.MAX_TRACK_HEIGHT)
        self.drag(edge, QPoint(60, edge.y() + 300), QPoint(60, edge.y() - 400))
        self.assertEqual(timeline.track_height("v2"), timeline.MIN_TRACK_HEIGHT)
        self.assertEqual(len(self.changes), 3)
        self.assertEqual({track_id: px for track_id, px in timeline.track_heights().items() if track_id != "v2"},
                         {"v1": DEFAULT, "a1": DEFAULT, "a2": DEFAULT}, "Only the dragged row changed")
        # Just below an edge (the top of the next row) still grabs the row above it.
        v1_top, v1_height = timeline.row_geometry("v1")
        self.drag(QPoint(60, v1_top + v1_height + 2), QPoint(60, v1_top + v1_height + 22))
        self.assertEqual(timeline.track_height("v1"), DEFAULT + 20)
        self.assertEqual(timeline.track_height("v2"), timeline.MIN_TRACK_HEIGHT)
        # Esc during the drag puts the height back and says nothing to the window.
        count = len(self.changes)
        edge = QPoint(60, v1_top + DEFAULT + 20)
        QTest.mousePress(self.viewport, Qt.MouseButton.LeftButton, pos=edge)
        self.move(self.viewport, QPoint(60, edge.y() + 25))
        self.assertEqual(timeline.track_height("v1"), DEFAULT + 45, "The row follows the pointer while dragging")
        QTest.keyClick(timeline, Qt.Key.Key_Escape)
        QTest.mouseRelease(self.viewport, Qt.MouseButton.LeftButton, pos=QPoint(60, edge.y() + 25))
        self.assertEqual(timeline.track_height("v1"), DEFAULT + 20)
        self.assertEqual(len(self.changes), count)
        # A click without moving changes nothing.
        QTest.mouseClick(self.viewport, Qt.MouseButton.LeftButton, pos=edge)
        self.assertEqual(len(self.changes), count)

    def test_alt_and_the_mouse_wheel_resize_every_row(self):
        timeline = self.timeline
        self.wheel(120)
        self.assertEqual(timeline.track_heights(), self.all_rows(DEFAULT + timeline.HEIGHT_WHEEL_STEP))
        # Qt on Windows reports Alt + wheel as a sideways turn: that counts too.
        self.wheel(0, dx=120)
        self.assertEqual(timeline.track_heights(), self.all_rows(DEFAULT + 2 * timeline.HEIGHT_WHEEL_STEP))
        self.wheel(-360)
        self.assertEqual(timeline.track_heights(), self.all_rows(DEFAULT - timeline.HEIGHT_WHEEL_STEP))
        self.assertEqual(len(self.changes), 3, "One signal per turn")
        self.assertEqual(self.changes[-1], self.all_rows(DEFAULT - timeline.HEIGHT_WHEEL_STEP))
        # Each row keeps inside 40-160; at the limit nothing is reported.
        timeline.set_track_height("v1", 44)
        self.wheel(-120)
        self.assertEqual(timeline.track_height("v1"), timeline.MIN_TRACK_HEIGHT)
        self.assertEqual(timeline.track_height("a2"), DEFAULT - 2 * timeline.HEIGHT_WHEEL_STEP)
        timeline.set_all_heights(timeline.MAX_TRACK_HEIGHT)
        count = len(self.changes)
        self.wheel(120)
        self.assertEqual(len(self.changes), count)
        # Without Alt the wheel does not change the heights (it scrolls; Ctrl zooms).
        zoom = timeline._zoom
        self.wheel(120, modifiers=Qt.KeyboardModifier.NoModifier)
        self.wheel(120, modifiers=Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(timeline.track_heights(), self.all_rows(timeline.MAX_TRACK_HEIGHT))
        self.assertNotEqual(timeline._zoom, zoom)
        self.assertEqual(len(self.changes), count)

    def test_small_medium_and_large_in_the_header_menu_and_the_height_calls(self):
        timeline = self.timeline
        menu = QMenu()
        submenu = timeline.fill_height_menu(menu)
        presets = [action for action in submenu.actions() if action.isCheckable()]
        self.assertEqual([action.text() for action in presets], ["Small (48 px)", "Medium (68 px)", "Large (110 px)"])
        self.assertEqual([action.isChecked() for action in presets], [False, True, False], "Every row is Medium")
        presets[2].trigger()
        self.assertEqual(timeline.track_heights(), self.all_rows(110))
        self.assertEqual(self.changes, [self.all_rows(110)])
        presets[2].trigger()
        self.assertEqual(len(self.changes), 1, "Already Large: nothing to report")
        timeline.set_all_heights(48)
        self.assertEqual(self.changes[-1], self.all_rows(48))
        menu = QMenu()
        self.assertTrue(timeline.fill_height_menu(menu).actions()[0].isChecked(), "Small is ticked now")
        # set_track_height keeps inside 40-160 and refuses what is not a track or a number.
        timeline.set_track_height("a1", 10)
        self.assertEqual(timeline.track_height("a1"), 40)
        timeline.set_track_height("a1", 999)
        self.assertEqual(timeline.track_height("a1"), 160)
        self.assertEqual(len(self.changes), 4)
        with self.assertRaises(ValueError):
            timeline.set_track_height("no-such-track", 60)
        with self.assertRaises(ValueError):
            timeline.set_track_height("a1", "tall")
        with self.assertRaises(ValueError):
            timeline.set_all_heights(float("nan"))
        # Heights kept for a sequence come back without a signal; a track not listed gets the default.
        timeline.restore_heights({"v1": 100, "gone": 90, "a2": 500, "a1": "bad"})
        self.assertEqual(timeline.track_heights(), {"v1": 100, "v2": DEFAULT, "a1": DEFAULT, "a2": 160})
        self.assertEqual(len(self.changes), 4)
        # They survive the window's refresh after an edit, and a new track starts at the default height.
        self.editor.rename_track("a1", "Voice")
        new = self.editor.add_track("Audio")
        self.refresh()
        self.assertEqual(timeline.track_heights(), {"v1": 100, "v2": DEFAULT, "a1": DEFAULT, "a2": 160, new: DEFAULT})
        timeline.restore_heights({})
        self.assertEqual(timeline.track_heights(), {**self.all_rows(DEFAULT)})

    # ----- the header's parts
    def test_the_target_tab_is_lit_for_the_target_track_and_a_click_targets_it(self):
        timeline = self.timeline
        chosen = []
        timeline.trackChosen.connect(chosen.append)
        self.assertEqual([timeline.tab_label(track_id) for track_id in ("v1", "v2", "a1", "a2")],
                         ["V1", "V2", "A1", "A2"])

        def tab_colour(track_id):
            tab = timeline.target_tab_rect(track_id)
            return self.viewport.grab().toImage().pixelColor(round(tab.left()) + 3, round(tab.top()) + 4).name()
        lit, unlit = QColor(timeline.TARGET_TAB_COLOR).name(), QColor(timeline.TAB_COLOR).name()
        self.assertEqual({tab_colour(track_id) for track_id in ("v1", "v2", "a1", "a2")}, {unlit}, "No target yet")
        timeline.set_target("a1")
        self.assertEqual(timeline.target_track, "a1")
        self.assertEqual([tab_colour(track_id) for track_id in ("v1", "v2", "a1", "a2")], [unlit, unlit, lit, unlit])
        QTest.mouseClick(self.viewport, Qt.MouseButton.LeftButton, pos=centre(timeline.target_tab_rect("v2")))
        self.assertEqual(chosen, ["v2"], "A click on the tab asks for that target")
        self.assertEqual(timeline.target_track, "a1", "The window decides; set_target lights the tab")
        timeline.set_target("v2")
        self.assertEqual([tab_colour(track_id) for track_id in ("v1", "v2", "a1")], [unlit, lit, unlit])
        # A short row keeps its tab, and a click on the name also targets the track (as before).
        timeline.set_track_height("a2", 40)
        tab = timeline.target_tab_rect("a2")
        top, height = timeline.row_geometry("a2")
        self.assertTrue(top < tab.top() and tab.bottom() < top + height)
        QTest.mouseClick(self.viewport, Qt.MouseButton.LeftButton, pos=centre(timeline.name_rect("a2")))
        self.assertEqual(chosen, ["v2", "a2"])

    def test_the_eye_m_s_and_lock_ask_for_the_opposite_of_the_tracks_state(self):
        timeline = self.timeline
        requests, chosen = [], []
        timeline.trackStateRequested.connect(lambda *args: requests.append(args))
        timeline.trackChosen.connect(chosen.append)
        video, audio = dict(timeline.header_buttons("v1")), dict(timeline.header_buttons("a1"))
        self.assertEqual(list(video), ["locked", "hidden"], "A picture track: lock and eye")
        self.assertEqual(list(audio), ["locked", "muted", "solo"], "A sound track: lock, M and S")
        for rect in (video["locked"], video["hidden"], audio["muted"], audio["solo"], audio["locked"]):
            QTest.mouseClick(self.viewport, Qt.MouseButton.LeftButton, pos=centre(rect))
        self.assertEqual(requests, [("v1", "locked", True), ("v1", "hidden", True), ("a1", "muted", True),
                                    ("a1", "solo", True), ("a1", "locked", True)])
        self.assertEqual(chosen, ["v1", "v1", "a1", "a1", "a1"], "Each click also targets its track")
        self.assertEqual(self.editor.project.track("v1").hidden, False, "The widget only asks")
        self.editor.set_track_state("v1", hidden=True)
        self.editor.set_track_state("a1", muted=True, solo=True)
        self.refresh()
        self.assertFalse(timeline.grab().toImage().isNull())
        for rect in (dict(timeline.header_buttons("v1"))["hidden"], dict(timeline.header_buttons("a1"))["muted"],
                     dict(timeline.header_buttons("a1"))["solo"]):
            QTest.mouseClick(self.viewport, Qt.MouseButton.LeftButton, pos=centre(rect))
        self.assertEqual(requests[-3:], [("v1", "hidden", False), ("a1", "muted", False), ("a1", "solo", False)])
        # In a short and a tall row the buttons stay inside the header and still answer.
        for height in (40, 160):
            timeline.set_track_height("a2", height)
            top, row = timeline.row_geometry("a2")
            buttons = dict(timeline.header_buttons("a2"))
            for rect in buttons.values():
                self.assertTrue(top < rect.top() and rect.bottom() < top + row
                                and rect.right() < timeline.HEADER_WIDTH)
            QTest.mouseClick(self.viewport, Qt.MouseButton.LeftButton, pos=centre(buttons["muted"]))
            self.assertEqual(requests[-1], ("a2", "muted", True))
        self.assertEqual(self.changes[-1]["a2"], 160)

    def test_double_clicking_the_name_asks_to_rename_and_a_clip_asks_for_its_panel(self):
        timeline = self.timeline
        renames, opened = [], []
        timeline.renameRequested.connect(renames.append)
        timeline.clipDoubleClicked.connect(opened.append)
        QTest.mouseDClick(self.viewport, Qt.MouseButton.LeftButton, pos=centre(timeline.name_rect("a2")))
        self.assertEqual(renames, ["a2"])
        solo = dict(timeline.header_buttons("a2"))["solo"]
        QTest.mouseDClick(self.viewport, Qt.MouseButton.LeftButton, pos=centre(solo))
        QTest.mouseDClick(self.viewport, Qt.MouseButton.LeftButton, pos=centre(timeline.target_tab_rect("a2")))
        self.assertEqual(renames, ["a2"], "A button or the tab is not the name")
        QTest.mouseDClick(self.viewport, Qt.MouseButton.LeftButton, pos=centre(self.clip_rect(self.v2)))
        self.assertEqual(opened, [self.v2])
        self.assertEqual(renames, ["a2"])

    # ----- the Master row
    def test_the_master_row_sits_under_the_last_track_and_sends_one_value_per_gesture(self):
        timeline = self.timeline
        gains = []
        timeline.masterGainRequested.connect(gains.append)
        master = timeline.master_rect()
        top, height = timeline.row_geometry("a2")
        self.assertEqual(master.top(), top + height)
        self.assertIsNone(timeline._track_at(round(master.center().y())), "The Master row is not a track")
        number = timeline.master_number
        self.assertTrue(number.isVisible())
        self.assertTrue(master.top() <= number.geometry().top() and number.geometry().bottom() <= master.bottom())
        self.assertLessEqual(number.geometry().right(), timeline.HEADER_WIDTH)
        self.assertEqual(number.text(), "0.0 dB")
        # One drag is one value, however many moves it has.
        y = number.height() // 2
        self.drag(QPoint(8, y), QPoint(20, y), QPoint(40, y), QPoint(58, y), widget=number)
        self.assertEqual(gains, [5.0], "50 px at 0.1 dB a pixel")
        # set_master_gain shows the sequence's value without asking for it, kept inside -60..+12.
        timeline.set_master_gain(-6.0)
        self.assertEqual((number.text(), gains), ("-6.0 dB", [5.0]))
        timeline.set_master_gain(-80)
        self.assertEqual(timeline.master_gain(), -60.0)
        # A typed value is one value too.
        QTest.mouseClick(number, Qt.MouseButton.LeftButton, pos=QPoint(8, y))
        number.editor.selectAll()
        QTest.keyClicks(number.editor, "-3.5")
        QTest.keyClick(number.editor, Qt.Key.Key_Return)
        self.assertEqual(gains, [5.0, -3.5])
        said = []
        timeline.statusMessage.connect(said.append)
        QTest.mouseClick(number, Qt.MouseButton.LeftButton, pos=QPoint(8, y))
        number.editor.selectAll()
        QTest.keyClicks(number.editor, "loud")
        QTest.keyClick(number.editor, Qt.Key.Key_Escape)
        QTest.mouseClick(number, Qt.MouseButton.LeftButton, pos=QPoint(8, y))
        self.assertEqual(gains, [5.0, -3.5], "Esc leaves the value as it was")
        number.editor.selectAll()
        QTest.keyClicks(number.editor, "loud")
        QTest.keyClick(number.editor, Qt.Key.Key_Return)
        self.assertEqual(gains, [5.0, -3.5], "Not a number: nothing is sent")
        self.assertTrue(said and "number" in said[-1], said)
        QTest.keyClick(number.editor, Qt.Key.Key_Escape)
        # The row and its number follow the rows above.
        timeline.set_track_height("v1", 160)
        self.assertEqual(timeline.master_rect().top(), master.top() + 160 - DEFAULT)
        self.assertTrue(timeline.master_rect().top() <= number.geometry().top())
        # Clicking its strip on the timeline is empty space: it seeks and selects nothing.
        seeks = []
        timeline.seekRequested.connect(seeks.append)
        timeline.set_selected(self.v1)
        QTest.mouseClick(self.viewport, Qt.MouseButton.LeftButton,
                         pos=QPoint(self.x(2_000), round(timeline.master_rect().center().y())))
        self.assertEqual((timeline.selected_ids, timeline.selected_gap), ([], None))
        self.assertEqual(seeks, [2_000])

    # ----- the Type tool
    def test_the_type_tool_selects_and_moves_like_the_selection_tool(self):
        timeline = self.timeline
        tools, splits, moves = [], [], []
        timeline.toolChanged.connect(tools.append)
        timeline.splitRequested.connect(lambda *args: splits.append(args))
        timeline.moveRequested.connect(lambda *args: moves.append(args))
        timeline.set_snapping(False)
        timeline.set_tool("type")
        self.assertEqual((timeline.tool, tools), ("type", ["type"]))
        timeline.set_tool("type")
        self.assertEqual(tools, ["type"], "Already the Type tool: no second signal")
        rect = self.clip_rect(self.v1)
        QTest.mouseClick(self.viewport, Qt.MouseButton.LeftButton, pos=centre(rect))
        self.assertEqual((timeline.selected_clip_id, splits), (self.v1, []), "It selects; it never cuts")
        self.drag(centre(rect), centre(rect) + QPoint(40, 0), centre(rect) + QPoint(80, 0))
        self.assertEqual(moves, [(self.v1, 2_000, "v1")])
        with self.assertRaises(ValueError):
            timeline.set_tool("pen")
        timeline.setFocus()
        QTest.keyClick(timeline, Qt.Key.Key_V)
        QTest.keyClick(timeline, Qt.Key.Key_T)
        QTest.keyClick(timeline, Qt.Key.Key_C)
        self.assertEqual(tools, ["type", "select", "type", "razor"])

    # ----- 1 track, and 40 tracks scrolled
    def test_one_track(self):
        editor = Editor(Project(name="One", tracks=[Track("v1", "V1", "Video")]))
        editor.add_source(self.editor.project.source("talk"))
        clip_id = editor.add_clip("talk", "v1", start_ms=0, in_ms=0, duration_ms=2_000)
        timeline = self.timeline
        timeline.set_project(editor.project)
        self.assertEqual(timeline.track_heights(), {"v1": DEFAULT})
        self.assertEqual(timeline.master_rect().top(), timeline.RULER_HEIGHT + DEFAULT)
        self.assertEqual(timeline.verticalScrollBar().maximum(), 0, "Everything fits")
        self.wheel(120)
        self.assertEqual(timeline.track_heights(), {"v1": DEFAULT + timeline.HEIGHT_WHEEL_STEP})
        top, height = timeline.row_geometry("v1")
        self.drag(QPoint(60, top + height), QPoint(60, top + height + 50))
        self.assertEqual(timeline.track_heights(), {"v1": DEFAULT + timeline.HEIGHT_WHEEL_STEP + 50})
        rect = timeline._clip_rect(editor.project.clip(clip_id))
        self.assertTrue(top < rect.top() and rect.bottom() < top + timeline.track_height("v1"))
        self.assertEqual(timeline.master_rect().top(), top + timeline.track_height("v1"))
        self.assertFalse(timeline.grab().toImage().isNull())

    def test_forty_tracks_of_mixed_heights_scrolled_to_the_bottom(self):
        for number in range(36):
            self.editor.add_track("Video" if number % 2 else "Audio")
        tracks = self.editor.project.tracks
        self.assertEqual(len(tracks), 40)
        last = tracks[-1]
        clip_id = self.editor.add_clip("talk" if last.kind == "Video" else "music", last.id, start_ms=1_000,
                                       in_ms=0, duration_ms=2_000)
        self.refresh()
        timeline = self.timeline
        for index, track in enumerate(tracks):
            timeline.restore_heights({**timeline.track_heights(), track.id: (40, 68, 110, 160)[index % 4]})
        total = sum((40, 68, 110, 160)[index % 4] for index in range(40))
        bar = timeline.verticalScrollBar()
        visible = timeline.viewport().height() - timeline.RULER_HEIGHT
        self.assertEqual(bar.maximum(), total + timeline.MASTER_HEIGHT - visible)
        self.assertFalse(timeline.master_number.isVisible(), "The Master row is out of sight at the top")
        bar.setValue(bar.maximum())
        self.app.processEvents()
        # The last row and the Master row are on screen, right where they should be.
        top, height = timeline.row_geometry(last.id)
        self.assertEqual(top + height + timeline.MASTER_HEIGHT, timeline.viewport().height())
        self.assertEqual(timeline.master_rect().top(), top + height)
        self.assertTrue(timeline.master_number.isVisible())
        for index in range(25, 40):
            track = tracks[index]
            row_top, row_height = timeline.row_geometry(track.id)
            if row_top < timeline.RULER_HEIGHT:
                continue
            self.assertEqual(timeline._track_at(row_top + row_height // 2).id, track.id)
        rect = timeline._clip_rect(self.editor.project.clip(clip_id))
        self.assertTrue(top < rect.top() and rect.bottom() < top + height)
        QTest.mouseClick(self.viewport, Qt.MouseButton.LeftButton, pos=centre(rect))
        self.assertEqual(timeline.selected_clip_id, clip_id)
        # A scrolled header's buttons answer for their own track.
        requests = []
        timeline.trackStateRequested.connect(lambda *args: requests.append(args))
        lock = dict(timeline.header_buttons(last.id))["locked"]
        QTest.mouseClick(self.viewport, Qt.MouseButton.LeftButton, pos=centre(lock))
        self.assertEqual(requests, [(last.id, "locked", True)])
        # Resizing a scrolled row's edge changes that row only.
        before = timeline.track_heights()
        top, height = timeline.row_geometry(tracks[-2].id)
        self.drag(QPoint(60, top + height), QPoint(60, top + height - 30))
        after = timeline.track_heights()
        self.assertEqual({key for key in after if after[key] != before[key]}, {tracks[-2].id})
        self.assertEqual(after[tracks[-2].id], max(40, before[tracks[-2].id] - 30))
        # Alt + wheel keeps the row under the pointer where it was.
        bar.setValue(bar.maximum() // 2)
        self.app.processEvents()
        anchor = next(track for track in tracks if timeline.row_geometry(track.id)[0] >= timeline.RULER_HEIGHT + 50)
        anchor_top = timeline.row_geometry(anchor.id)[0]
        anchor_y = anchor_top + 5
        self.wheel(-120, y=anchor_y)
        self.assertEqual(timeline.row_geometry(anchor.id)[0], anchor_top)
        self.assertEqual(timeline._track_at(anchor_y).id, anchor.id)
        self.assertFalse(timeline.grab().toImage().isNull())


if __name__ == "__main__":
    unittest.main()
