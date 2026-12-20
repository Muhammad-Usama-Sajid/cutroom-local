"""The Media Bin's columns, sorting and preview header (UI_GAP row 23) and its picture grid (row 24)."""

import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QColor, QDropEvent, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from media_bin_grid import TILE_MAX, TILE_MIN, MediaBinBrowser, MediaTile
from media_bin_view import (COLUMN_KEYS, DEFAULT_COLUMNS, MediaBinTable, column_text, fps_text, parse_source_ids,
                            selection_text, short_duration, source_summary, used_counts)
from project import MEDIA_LABELS, Editor, Project, Source


def project(folder):
    p = Project.new()
    p.sources = [
        Source("s0", f"{folder}/Bravo.mp4", "Bravo", "Video", 252_000, True, True, 1920, 1080, 25.0),
        Source("s1", f"{folder}/alpha.wav", "alpha", "Audio", 60_000, False, True),
        Source("s2", f"{folder}/Charlie.png", "Charlie", "Image", 5_000, True, False, 640, 480),
        Source("s3", f"{folder}/delta.mp4", "delta", "Video", 10_000, True, True, 1280, 720, 29.97, label="red"),
    ]
    return p


class ColumnTextTests(unittest.TestCase):
    def test_durations_frame_rates_and_the_summary_line(self):
        self.assertEqual([short_duration(ms) for ms in (0, 999, 252_000, 3_723_000)], ["0:00", "0:00", "4:12",
                                                                                      "1:02:03"])
        self.assertEqual([fps_text(f) for f in (25.0, 29.97, 23.976, 0)], ["25", "29.97", "23.976", ""])
        video, audio, image, labelled = project("C:/m").sources
        self.assertEqual(source_summary(video, 3), "1920x1080 · 25 fps · 4:12 · used 3 times")
        self.assertEqual(source_summary(audio, 1), "sound only · 1:00 · used once")
        self.assertEqual(source_summary(image, 0), "640x480 · still picture · not used yet")
        self.assertEqual([column_text(key, labelled, 2) for key in COLUMN_KEYS],
                         ["delta", "Video", "0:10", "29.97", "1280x720", "", "Red", "", "2"])
        self.assertEqual(column_text("duration", image), "", "A still picture has no length")
        self.assertEqual(column_text("fps", audio), "")
        labelled.source_in_ms, labelled.source_out_ms = 2_000, 7_000
        self.assertEqual(column_text("inout", labelled), "0:02 - 0:07")

    def test_the_tooltips_colour_line_shows_the_owners_choice(self):
        """C20: a picture's tooltip line names its colour space and who chose it; sound has none."""
        from media_bin_view import colour_line
        video, audio, image, _labelled = project("C:/m").sources
        self.assertEqual(colour_line(video), "Colour: Rec.709 (normal video) (found in the file). Shown as it is.")
        self.assertEqual(colour_line(audio), "")
        self.assertIn("found in the file", colour_line(image), "A still picture has a colour line too")
        video.color_input = "slog3"
        with patch("colour_management.ocio_version", return_value="2.5.0"):
            self.assertEqual(colour_line(video), "Colour: Sony S-Log3 / S-Gamut3.Cine (chosen by you). Changed to "
                                                 "Rec.709 for the Monitor and the export.")
        with patch("colour_management.ocio_version", return_value=None):
            self.assertIn("OpenColorIO is not installed", colour_line(video))

    def test_selection_text_and_used_counts_in_every_sequence(self):
        self.assertEqual(selection_text(1, 60, 60), "1 of 60 selected")
        self.assertEqual(selection_text(0, 2, 4), "0 of 2 selected (2 hidden by the search or the bin)")
        self.assertEqual(selection_text(0, 0, 0), "No media yet")
        clip = SimpleNamespace
        other = {"Short": {"clips": [{"source_id": "a"}, {"source_id": "b"}]}}
        fake = SimpleNamespace(clips=[clip(source_id="a"), clip(source_id="a"), clip(source_id="")],
                               other_sequences=other)
        self.assertEqual(dict(used_counts(fake)), {"a": 3, "b": 1})


class BrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        import main_window
        self.main_window = main_window
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-bin-browser-")
        folder = Path(self.temporary.name)
        for name in ("Bravo.mp4", "alpha.wav", "Charlie.png", "delta.mp4"):
            (folder / name).write_bytes(b"")
        self.window = main_window.MainWindow(data_dir=folder / "appdata", offer_recovery=False)
        self.window._error = MagicMock()   # Previewing an empty test file may report an error; not tested here.
        editor = Editor(project(folder.as_posix()))
        editor.add_clip("s0", "v1")
        editor.add_clip("s0", "v1")
        editor.add_clip("s3", "v2")
        self.window.editor = editor
        self.window._refresh()
        self.table, self.browser = self.window.media_table, self.window.media_browser

    def tearDown(self):
        if not getattr(self, "closed", False):  # A test that closed the window itself does not close it twice.
            self.close_window()
        self.temporary.cleanup()

    def close_window(self):
        self.closed = True
        self.window.live_preview.stop()
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def ids(self):
        return [self.table.item(row, 0).data(Qt.ItemDataRole.UserRole) for row in range(self.table.rowCount())]

    def row_of(self, source_id):
        return self.ids().index(source_id)

    def test_columns_are_chosen_from_the_menu_and_name_and_type_stay_first(self):
        headers = [self.table.horizontalHeaderItem(i).text() for i in range(self.table.columnCount())]
        self.assertEqual(headers, ["Name", "Type", "Duration", "Frame rate", "Size", "In / Out", "Label", "Bin",
                                   "Used"])
        shown = [key for column, key in enumerate(COLUMN_KEYS) if not self.table.isColumnHidden(column)]
        self.assertEqual(tuple(shown), DEFAULT_COLUMNS)
        row = self.row_of("s0")
        self.assertEqual([self.table.item(row, c).text() for c in range(self.table.columnCount())],
                         ["Bravo", "Video", "4:12", "25", "1920x1080", "", "", "", "2"])
        menu = self.table.column_menu()
        actions = {action.data(): action for action in menu.actions() if action.data()}
        self.assertFalse(actions["name"].isEnabled(), "Name always shows")
        actions["used"].setChecked(True)
        actions["duration"].setChecked(False)
        self.assertFalse(self.table.isColumnHidden(COLUMN_KEYS.index("used")))
        self.assertTrue(self.table.isColumnHidden(COLUMN_KEYS.index("duration")))
        self.window.editor.set_source_label(["s1"], "blue")
        self.window._refresh()
        self.assertFalse(self.table.isColumnHidden(COLUMN_KEYS.index("used")), "The choice lasts past a refresh")
        self.assertTrue(self.table.column_menu().actions()[COLUMN_KEYS.index("used")].isChecked())

    def test_a_click_on_a_title_sorts_then_reverses_then_returns_to_import_order(self):
        self.assertEqual(self.ids(), ["s0", "s1", "s2", "s3"])
        self.table.selectRow(self.row_of("s2"))
        self.assertEqual(self.window._selected_source, "s2")
        header = self.table.horizontalHeader()
        header.sectionClicked.emit(0)
        self.assertEqual(self.ids(), ["s1", "s0", "s2", "s3"], "Name, A to Z, ignoring capitals")
        self.assertTrue(header.isSortIndicatorShown())
        self.assertEqual(self.table.selected_source_ids(), ["s2"], "The selection follows the media")
        header.sectionClicked.emit(0)
        self.assertEqual(self.ids(), ["s3", "s2", "s0", "s1"])
        header.sectionClicked.emit(0)
        self.assertEqual(self.ids(), ["s0", "s1", "s2", "s3"], "A third click: import order")
        self.assertFalse(header.isSortIndicatorShown())
        header.sectionClicked.emit(COLUMN_KEYS.index("duration"))
        self.assertEqual(self.ids(), ["s2", "s3", "s1", "s0"], "Numbers sort as numbers; a picture has no length")
        header.sectionClicked.emit(COLUMN_KEYS.index("used"))
        header.sectionClicked.emit(COLUMN_KEYS.index("used"))
        self.assertEqual(self.ids(), ["s0", "s3", "s1", "s2"], "Most used first")
        self.window.editor.set_source_label(["s1"], "blue")
        self.window._refresh()
        self.assertEqual(self.ids(), ["s0", "s3", "s1", "s2"], "A refresh keeps the order")
        self.assertEqual(self.browser.grid.tile(0).source_id, "s0", "The grid follows the list's order")
        self.window.media_search.setText("delta")
        self.assertFalse(self.table.isRowHidden(1))
        self.assertTrue(self.table.isRowHidden(0), "The search still works on the sorted rows")

    def test_header_shows_the_selected_media_and_how_many_are_selected(self):
        header = self.browser.header
        self.assertEqual(header.count.text(), "0 of 4 selected")
        self.assertEqual(header.name.text(), "No media selected")
        self.table.selectRow(self.row_of("s0"))
        self.assertEqual(header.name.text(), "Bravo")
        self.assertEqual(header.info.text(), "1920x1080 · 25 fps · 4:12 · used 2 times")
        self.assertEqual(header.count.text(), "1 of 4 selected")
        self.window.media_search.setText("delta")
        self.assertEqual(header.count.text(), "1 of 1 selected (3 hidden by the search or the bin)")
        self.assertTrue(self.browser.grid.item(self.row_of("s0")).isHidden(), "The grid hides what the list hides")
        self.assertFalse(self.browser.grid.item(self.row_of("s3")).isHidden())

    def test_grid_switch_selection_both_ways_double_click_and_drag(self):
        browser, grid = self.browser, self.browser.grid
        self.assertIs(browser.views.currentWidget(), self.table)
        self.assertFalse(browser.size_slider.isVisibleTo(browser))
        browser.grid_button.click()
        self.assertEqual(browser.view_mode, "grid")
        self.assertIs(browser.views.currentWidget(), grid)
        self.assertTrue(browser.list_button.isEnabled() and not browser.list_button.isChecked())
        self.assertTrue(browser.size_slider.isVisibleTo(browser))
        self.assertEqual(grid.count(), 4)
        tile = grid.tile(self.row_of("s3"))
        self.assertEqual((tile.duration, tile.label_color), ("0:10", MEDIA_LABELS["red"]))
        self.assertEqual(grid.tile(self.row_of("s2")).duration, "", "A still picture has no duration badge")
        grid.item(self.row_of("s1")).setSelected(True)
        self.assertEqual(self.table.selected_source_ids(), ["s1"], "Picking a picture selects its row")
        self.assertEqual(self.window._selected_source, "s1")
        self.assertEqual(browser.header.name.text(), "alpha")
        self.table.selectRow(self.row_of("s0"))
        self.assertEqual(grid.selected_source_ids(), ["s0"], "The list's selection shows in the grid")
        self.assertEqual(parse_source_ids(grid.create_drag_mime()), ["s0"], "A picture drags to the timeline")
        clips = len(self.window.editor.project.clips)
        grid.itemDoubleClicked.emit(grid.item(self.row_of("s0")))
        # Row 8 changed this: a double-click opens the item in the Source monitor (it used to add it to the timeline).
        self.assertEqual(len(self.window.editor.project.clips), clips, "Double-click no longer adds it")
        self.assertEqual(self.window.source_monitor.source_id, "s0", "It opens in the Source monitor, as in the list")
        browser.list_button.click()
        self.assertIs(browser.views.currentWidget(), self.table)

    def test_local_files_dropped_on_the_grid_are_imported(self):
        received = []
        self.table.filesDropped.disconnect()
        self.table.filesDropped.connect(received.append)
        mime = QMimeData()
        path = Path(self.temporary.name) / "Bravo.mp4"
        mime.setUrls([QUrl.fromLocalFile(str(path))])
        grid = self.browser.grid
        event = QDropEvent(QPointF(10, 10), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier)
        grid.dropEvent(event)
        self.assertTrue(event.isAccepted())
        self.assertEqual(received, [[QUrl.fromLocalFile(str(path)).toLocalFile()]])

    def test_size_slider_thumbnail_and_painting(self):
        browser, grid = self.browser, self.browser.grid
        browser.set_view_mode("grid")
        browser.size_slider.setValue(TILE_MIN)
        small = grid.gridSize()
        browser.size_slider.setValue(TILE_MAX)
        self.assertGreater(grid.gridSize().width(), small.width() * 2)
        self.assertEqual(grid.tile_width, TILE_MAX)
        picture = Path(self.temporary.name) / "thumb.png"
        image = QColor("green")
        pixmap = QPixmap(256, 144)
        pixmap.fill(image)
        pixmap.save(str(picture))
        self.table.selectRow(self.row_of("s0"))
        browser.set_thumbnail("s0", str(picture))
        self.assertEqual(grid.tile(self.row_of("s0")).thumbnail, str(picture))
        self.assertFalse(browser.header.picture.pixmap().isNull())
        self.assertEqual(browser.header.picture.pixmap().toImage().pixelColor(48, 27).name(), image.name())
        browser.size_slider.setValue(128)
        self.window.resize(1400, 900)
        self.window.show()
        self.app.processEvents()
        grid.doItemsLayout()
        shot = grid.viewport().grab().toImage()
        rect = grid.visualItemRect(grid.item(self.row_of("s0")))
        self.assertEqual(shot.pixelColor(rect.center().x(), rect.top() + 30).name(), image.name(),
                         "The tile shows the cached picture")
        dot = grid.visualItemRect(grid.item(self.row_of("s3")))
        self.assertEqual(shot.pixelColor(dot.left() + 2 + 4 + 4 + 5, dot.top() + 2 + 4 + 4 + 5).name(),
                         QColor(MEDIA_LABELS["red"]).name(), "The label badge")

    def wait_for_thumbnails(self):
        for _ in range(500):
            if self.window._thumb_job is None:
                return
            self.app.processEvents()
            QTest.qWait(10)
        self.fail("The thumbnail job did not finish")

    def test_the_window_passes_finished_thumbnails_to_the_grid(self):
        self.wait_for_thumbnails()   # The refresh in setUp started one for the (empty) test files.
        with patch.object(self.browser, "set_thumbnail") as passed, \
                patch("thumbnails.load_or_create", return_value=Path(self.temporary.name) / "t.jpg"):
            self.window._thumb_failed.clear()
            self.window._thumb_failed.update({"s2", "s3"})   # Only s0 waits: no real FFmpeg run after the patch.
            self.window._queue_thumbnails()
            self.assertIsNotNone(self.window._thumb_job)
            self.wait_for_thumbnails()
        passed.assert_any_call("s0", str(Path(self.temporary.name) / "t.jpg"))

    def test_a_closed_window_leaves_no_thread_writing_into_its_data_folder(self):
        """Suite of 15 Nov: the temporary data folder could not be removed ("directory is not empty"). A refresh
        still queued at close started a thumbnail and a waveform job after the close, and the content check of the
        opened project's files wrote content_policy.json a few seconds later. Now a closed window starts no job,
        and close stops the content check after its current file and waits for it."""
        import time
        window = self.window
        self.wait_for_thumbnails()
        for _ in range(500):  # The waveform job the refresh in setUp started (the empty files fail at once).
            if window._waveform_job is None:
                break
            self.app.processEvents()
            QTest.qWait(10)
        checked = []

        def slow_check(path, **_kwargs):
            time.sleep(0.4)  # One file's check takes a moment: close comes while it runs.
            checked.append(Path(path).name)
            return SimpleNamespace(usable=True, status="ok")
        with patch.object(window.content_policy, "verdict", return_value=None), \
                patch.object(window.content_policy, "check_file", side_effect=slow_check):
            window._check_project_sources()  # Bravo.mp4, Charlie.png and delta.mp4 were never checked.
            self.close_window()
            running = [t.name for t in threading.enumerate() if t.name == "cutroom-content-check" and t.is_alive()]
            self.assertEqual(running, [], "Close waits for the content check")
            self.assertLess(len(checked), 3, "The check stops after the file it is on")
        window._thumb_failed.clear()  # Sources still waiting, as when a refresh is queued at close.
        window._waveform_failed.clear()
        window._queue_thumbnails()
        window._queue_waveforms()
        self.assertIsNone(window._thumb_job, "A closed window starts no thumbnail job")
        self.assertIsNone(window._waveform_job, "A closed window starts no waveform job")
        with patch.object(window.live_preview, "request") as frame:
            window._policy_checks_done([])  # The check's signal, queued before the close, arrives after it.
            window._request_live_frame()
        frame.assert_not_called()  # No paused frame is rendered into the closed window's cache.


class StandaloneTableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_browser_around_a_two_column_table_and_an_empty_grid(self):
        table = MediaBinTable(0, 2)
        browser = MediaBinBrowser(table)
        browser.set_tiles([MediaTile("x", "x", "Audio")])
        self.assertEqual(browser.grid.count(), 1)
        self.assertEqual(browser.header.count.text(), "No media yet")
        browser.set_tiles([])
        browser.set_view_mode("grid")
        browser.resize(300, 200)
        self.assertFalse(browser.grid.viewport().grab().isNull(), "The empty grid paints its hint")
        browser.deleteLater()


class ThumbnailCacheTests(unittest.TestCase):
    def test_the_cache_is_named_by_width_and_old_files_go(self):
        import thumbnails
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            video = folder / "v.mp4"
            video.write_bytes(b"x")
            cache = folder / "cache"
            cache.mkdir()
            old = cache / ("0" * 64 + ".jpg")
            old.write_bytes(b"old")

            def ffmpeg(command, **_kwargs):
                Path(command[-1]).write_bytes(b"jpeg")
                return SimpleNamespace(returncode=0)
            source = SimpleNamespace(media_type="Video", path=str(video), duration_ms=10_000)
            with patch.object(thumbnails.engine, "discover_tools", return_value=("ffmpeg", "ffprobe")), \
                    patch.object(thumbnails.subprocess, "run", side_effect=ffmpeg) as run:
                made = thumbnails.load_or_create(cache, source)
            self.assertTrue(made.name.endswith(f"-w{thumbnails.WIDTH}.jpg"))
            self.assertEqual(thumbnails.WIDTH, 256)
            self.assertIn("scale=256:-2", run.call_args.args[0])
            self.assertFalse(old.exists(), "A thumbnail of the old width is removed")
            self.assertEqual(thumbnails.cached_thumbnail(cache, video), made)


if __name__ == "__main__":
    unittest.main()
