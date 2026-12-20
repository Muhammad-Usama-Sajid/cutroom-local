"""The Source monitor (UI_GAP_LIST row 8): its own player for one Media Bin item, beside the Program monitor.

Double-clicking a Media Bin item (in the list or the pictures) opens it here; the Program monitor keeps showing the
sequence. While this panel has the keyboard, I and O mark the item's In and Out (the window runs
Editor.set_source_range: one undo step), "," inserts and "." overwrites at the timeline's playhead, and Space plays
it. Dragging the picture (or the grip) onto the timeline places the In to Out: the drag carries the Media Bin's own
drag data, so the timeline's drop code does the work. A sound-only file shows its waveform - the peaks the window
already computes for the timeline's clips.

The panel never changes the project itself: it asks the window through its signals, as the other panels do.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QMimeData, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QDrag, QPainter, QPen
from PySide6.QtWidgets import QApplication, QPushButton, QSizePolicy, QVBoxLayout, QWidget

import ui_theme
from media_bin_view import source_ids_mime
from preview_widget import PreviewWidget
from ui_kit import SPACE, IconButton, caption

BUCKETS_PER_SECOND = 100  # waveforms.BUCKETS_PER_SECOND: one peak (0..255) per 10 ms.
EMPTY_TEXT = "Double-click a Media Bin item to open it here"


class RangeStrip(QWidget):
    """The source's whole length as a strip: the In to Out shaded, its two edges, the playhead - and, for a
    sound-only file, the waveform (the strip then takes the picture's place). A click or a drag moves the playhead."""

    seekRequested = Signal(int)
    STRIP_HEIGHT = 14

    def __init__(self, parent=None):
        super().__init__(parent)
        self.duration_ms = 0
        self.in_ms = 0
        self.out_ms = 0  # 0: to the end
        self.position_ms = 0
        self.peaks: bytes | None = None
        self.waveform = False
        self.reading = True  # No peaks yet: the waveform is still being read (False: it could not be read).
        self.setAccessibleName("Source In and Out")
        self.setToolTip("The source's In to Out (shaded) and its playhead. Click or drag to move the playhead.")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.set_waveform(False)

    def set_waveform(self, on: bool) -> None:
        self.waveform = bool(on)
        if self.waveform:
            self.setMinimumHeight(64)
            self.setMaximumHeight(16777215)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        else:
            self.setFixedHeight(self.STRIP_HEIGHT)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.update()

    def set_range(self, duration_ms: int, in_ms: int, out_ms: int) -> None:
        self.duration_ms, self.in_ms, self.out_ms = max(0, int(duration_ms)), max(0, int(in_ms)), max(0, int(out_ms))
        self.update()

    def set_position(self, position_ms: int) -> None:
        self.position_ms = max(0, int(position_ms))
        self.update()

    def time_at(self, x: float) -> int:
        return round(max(0.0, min(1.0, x / max(1, self.width()))) * self.duration_ms)

    def _x(self, ms: int) -> float:
        return ms / self.duration_ms * self.width() if self.duration_ms > 0 else 0.0

    def column_peaks(self) -> list[int]:
        """The loudest peak under each pixel column (what the waveform draws)."""
        if not self.peaks or self.duration_ms <= 0:
            return []
        width, count = max(1, self.width()), len(self.peaks)
        per_column = self.duration_ms * BUCKETS_PER_SECOND / 1000 / width
        values = []
        for column in range(width):
            start = min(count, int(column * per_column))
            end = min(count, max(start + 1, int((column + 1) * per_column)))
            values.append(max(self.peaks[start:end]) if start < end else 0)
        return values

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt's name
        painter = QPainter(self)
        rect = self.rect()
        painter.fillRect(rect, ui_theme.color("surface.sunken"))
        if self.duration_ms <= 0:
            return
        x_in, x_out = self._x(self.in_ms), self._x(self.out_ms or self.duration_ms)
        painter.fillRect(QRectF(x_in, 0, max(1.0, x_out - x_in), rect.height()), ui_theme.color("range.inout", 120))
        if self.waveform:
            middle, reach = rect.height() / 2, max(1.0, rect.height() / 2 - 2)
            values = self.column_peaks()
            if values:
                painter.setPen(QPen(ui_theme.color("clip.waveform"), 1))
                for column, peak in enumerate(values):
                    if peak:
                        height = peak / 255 * reach
                        painter.drawLine(QPointF(column + .5, middle - height), QPointF(column + .5, middle + height))
            else:
                painter.setPen(ui_theme.color("text.muted"))
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "Reading the sound..." if self.reading
                                 else "The sound could not be read for a waveform")
        painter.setPen(QPen(ui_theme.color("handle"), 1))
        for x in (x_in, x_out):
            if self.in_ms or self.out_ms:
                painter.drawLine(QPointF(x, 0), QPointF(x, rect.height()))
        painter.setPen(QPen(ui_theme.color("playhead"), 2))
        x = self._x(min(self.position_ms, self.duration_ms))
        painter.drawLine(QPointF(x, 0), QPointF(x, rect.height()))

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.duration_ms > 0:
            self.seekRequested.emit(self.time_at(event.position().x()))
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if event.buttons() & Qt.MouseButton.LeftButton and self.duration_ms > 0:
            self.seekRequested.emit(self.time_at(event.position().x()))
        super().mouseMoveEvent(event)


class SourceMonitor(QWidget):
    """The Source panel: a second player, the In / Out strip, Mark In / Out, Insert and Overwrite, the drag grip.

    Signals (the window runs them): ``rangeRequested(source_id, in_ms, out_ms)`` - out 0 means "to the end";
    ``insertRequested(source_id)`` / ``overwriteRequested(source_id)``; ``statusMessage(text)``."""

    rangeRequested = Signal(str, int, int)
    insertRequested = Signal(str)
    overwriteRequested = Signal(str)
    statusMessage = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.source_id = ""
        self.duration_ms = 0
        self.in_ms = 0
        self.out_ms = 0
        self.sound_only = False
        self.still = False
        self._press = None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Source monitor")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE[0])
        self.preview = PreviewWidget()
        self.preview.mode_label.setText("SOURCE")
        # The time ("00:00:01:12 / 00:04:12:00") may be cut rather than make the panel 300 px wide: the Media Bin,
        # this panel, the Program monitor and Properties share a 1280 px laptop window.
        self.preview.time_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.preview.time_label.setMinimumWidth(120)
        # On a 1280 x 720 laptop at 150 % the Source panel shares the left column's height with the Media Bin: its
        # picture may shrink further than the Program's (72 px) so the window still fits (tests/test_workspace_ui).
        self.preview.canvas.setMinimumHeight(40)
        self.strip = RangeStrip()
        picture = self.preview.layout()
        picture.insertWidget(picture.indexOf(self.preview.canvas) + 1, self.strip)
        self.strip.seekRequested.connect(self.preview.seek)
        self.preview.positionChanged.connect(self.strip.set_position)
        self.preview.canvas.viewport().installEventFilter(self)
        layout.addWidget(self.preview, 1)
        # Premiere's Source monitor (owner, 1 Dec 2026): the marks, Insert and Overwrite are icon buttons in the
        # monitor's one bar; Clear In / Out and the typed In / Out are in its wrench menu. The In / Out / duration
        # line is the duration's tooltip (kept, hidden, as the text scripts and tests read).
        self.hidden_rows = QWidget(self)
        self.hidden_rows.hide()
        self.range_label = caption("")
        self.range_label.setAccessibleName("Source In, Out and duration")
        self.range_label.setParent(self.hidden_rows)
        self.rows_holder = QWidget(self.hidden_rows)  # The window's typed In / Out fields (add_row).
        self.rows = QVBoxLayout(self.rows_holder)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.mark_in_button = IconButton("arrow-right-from-line", "Mark In: the source starts at this frame "
                                                                  "(I while this panel has the keyboard).")
        self.mark_in_button.setText("Mark In")
        self.mark_in_button.clicked.connect(self.mark_in)
        self.mark_out_button = IconButton("arrow-left-from-line", "Mark Out: the source ends at this frame "
                                                                  "(O while this panel has the keyboard).")
        self.mark_out_button.setText("Mark Out")
        self.mark_out_button.clicked.connect(self.mark_out)
        self.go_in_button = IconButton("skip-back", "Go to In: show the source's In frame.")
        self.go_in_button.clicked.connect(self.go_to_in)
        self.go_out_button = IconButton("skip-forward", "Go to Out: show the source's Out frame.")
        self.go_out_button.clicked.connect(self.go_to_out)
        self.clear_button = QPushButton("Clear In / Out", self.hidden_rows)  # The wrench menu's "Clear In and Out".
        self.clear_button.setToolTip("Use the whole source again.")
        self.clear_button.clicked.connect(self.clear_marks)
        self.insert_button = IconButton("import", "Insert the In to Out at the timeline's playhead on the target "
                                                  "track; later clips move right (, while this panel has the "
                                                  "keyboard).")
        self.insert_button.setText("Insert")
        self.insert_button.clicked.connect(self.insert)
        self.overwrite_button = IconButton("download", "Overwrite: place the In to Out at the timeline's playhead "
                                                       "over what is there (. while this panel has the keyboard).")
        self.overwrite_button.setText("Overwrite")
        self.overwrite_button.clicked.connect(self.overwrite)
        self.drag_handle = IconButton("grip-vertical", "Drag onto the timeline to place the In to Out there "
                                                       "(or drag the picture).")
        self.drag_handle.setCursor(Qt.CursorShape.OpenHandCursor)
        self.drag_handle.installEventFilter(self)
        self.preview.add_buttons(before=(self.mark_in_button, self.mark_out_button, self.go_in_button),
                                 after=(self.go_out_button, self.insert_button, self.overwrite_button,
                                        self.drag_handle))
        self.preview.add_settings(self._settings_entries)
        self.clear()

    def _settings_entries(self, menu) -> None:
        """The Source monitor's own lines of its wrench menu."""
        loaded = bool(self.source_id) and not self.still
        clear = menu.addAction("Clear In and Out", self.clear_marks)
        clear.setToolTip("Use the whole source again.")
        clear.setEnabled(loaded and bool(self.in_ms or self.out_ms))
        typed = menu.addAction("Type In and Out...", self.type_range)
        typed.setToolTip("Type the In and Out as timecode.")
        typed.setEnabled(loaded and self.rows.count() > 0)

    def type_range(self) -> None:
        """The typed In / Out fields (the window's row) in a small window of their own."""
        from PySide6.QtWidgets import QDialog, QDialogButtonBox
        dialog = QDialog(self)
        dialog.setWindowTitle("Source In and Out")
        layout = QVBoxLayout(dialog)
        self.rows_holder.setParent(dialog)
        layout.addWidget(self.rows_holder)
        self.rows_holder.show()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        try:
            dialog.exec()
        finally:
            self.rows_holder.setParent(self.hidden_rows)
            dialog.deleteLater()

    def go_to_in(self) -> None:
        if self.source_id and not self.still:
            self.preview.seek(self.in_ms)

    def go_to_out(self) -> None:
        if self.source_id and not self.still:
            self.preview.seek(self.out_ms or self.duration_ms)

    # ----- what the panel shows -----
    def add_row(self, widget: QWidget) -> None:
        """A row of the window's own (the typed In / Out fields) under the picture."""
        self.rows.addWidget(widget)

    def clear(self, text: str = EMPTY_TEXT) -> None:
        self.source_id = ""
        self.duration_ms = self.in_ms = self.out_ms = 0
        self.sound_only = self.still = False
        self.preview.clear(text)
        self.preview.canvas.show()
        self.strip.peaks = None
        self.strip.set_waveform(False)
        self.strip.set_range(0, 0, 0)
        self.strip.set_position(0)
        self.range_label.setText("")
        self.preview.duration_label.setToolTip("The length of the open source.")
        self._enable()

    def open(self, source, *, peaks: bytes | None = None) -> None:
        """Show ``source`` (a project.Source). ``peaks``: its waveform when the window has it already (None:
        still being read; b"": it could not be read)."""
        self.source_id = source.id
        self.still = source.media_type == "Image"
        self.sound_only = not self.still and not source.has_video and bool(source.has_audio)
        self.preview.fps = source.fps if source.fps and source.fps > 0 else 30
        self.preview.load(source.path, f"Source - {source.name}", image=self.still, timeline=False)
        self.preview.canvas.setVisible(not self.sound_only)
        self.strip.set_waveform(self.sound_only)
        self.set_peaks(source.id, peaks)
        self.strip.set_position(0)
        self.show_range(source)
        self._enable()

    def set_peaks(self, source_id: str, peaks: bytes | None) -> None:
        """The waveform of ``source_id`` is ready (ignored if another source is open now)."""
        if source_id != self.source_id:
            return
        self.strip.peaks = peaks or None
        self.strip.reading = peaks is None
        self.strip.update()

    def show_range(self, source) -> None:
        """The In / Out as the project has them (Source.source_in_ms / source_out_ms; out 0 = the end)."""
        if source.id != self.source_id:
            return
        self.duration_ms = max(0, int(source.duration_ms))
        self.in_ms, self.out_ms = int(source.source_in_ms or 0), int(source.source_out_ms or 0)
        self.strip.set_range(0 if self.still else self.duration_ms, self.in_ms, self.out_ms)
        if self.still:
            self.range_label.setText("A still picture: Insert or Overwrite places it for 5 seconds.")
            self.preview.duration_label.setToolTip(self.range_label.text())
            return
        end = self.out_ms or self.duration_ms
        time = self.preview._time
        self.range_label.setText(f"In {time(self.in_ms)}    Out {time(end)}    "
                                 f"Duration {time(max(0, end - self.in_ms))}")
        self.preview.duration_label.setToolTip(self.range_label.text().replace("    ", "\n"))

    def _enable(self) -> None:
        loaded = bool(self.source_id)
        for button in (self.mark_in_button, self.mark_out_button, self.clear_button, self.go_in_button,
                       self.go_out_button):
            button.setEnabled(loaded and not self.still)
        for button in (self.insert_button, self.overwrite_button, self.drag_handle):
            button.setEnabled(loaded)

    # ----- marks, edits, playing -----
    def position_ms(self) -> int:
        return max(0, int(self.preview.player.position()))

    def mark_in(self) -> None:
        if not self.source_id or self.still:
            return
        position = min(self.position_ms(), self.duration_ms)
        out_ms = self.out_ms if self.out_ms and self.out_ms > position else 0  # An In after the Out: the Out goes.
        if position >= (out_ms or self.duration_ms):
            self.statusMessage.emit("An In needs at least one frame before the end of the source.")
            return
        self.rangeRequested.emit(self.source_id, position, out_ms)

    def mark_out(self) -> None:
        if not self.source_id or self.still:
            return
        position = min(self.position_ms(), self.duration_ms)
        in_ms = self.in_ms if self.in_ms < position else 0  # An Out before the In: the In goes.
        if position <= in_ms:
            self.statusMessage.emit("An Out needs at least one frame after the start of the source.")
            return
        self.rangeRequested.emit(self.source_id, in_ms, 0 if position >= self.duration_ms else position)

    def clear_marks(self) -> None:
        if self.source_id and not self.still and (self.in_ms or self.out_ms):
            self.rangeRequested.emit(self.source_id, 0, 0)

    def insert(self) -> None:
        if self.source_id:
            self.insertRequested.emit(self.source_id)

    def overwrite(self) -> None:
        if self.source_id:
            self.overwriteRequested.emit(self.source_id)

    def has_keyboard(self) -> bool:
        focus = QApplication.focusWidget()
        return focus is not None and (focus is self or self.isAncestorOf(focus))

    def toggle_play(self) -> None:
        if self.source_id and not self.still:
            self.preview.toggle_play()

    def pause(self) -> None:
        from PySide6.QtMultimedia import QMediaPlayer
        if self.preview.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.preview.player.pause()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        """I / O / , / . reach here while the panel has the keyboard: the window's shortcuts for them work only in
        the timeline (commands.CommandManager), so their keys come to the focused widget and up to this panel."""
        if event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier:
            super().keyPressEvent(event)
            return
        actions = {Qt.Key.Key_I: self.mark_in, Qt.Key.Key_O: self.mark_out, Qt.Key.Key_Comma: self.insert,
                   Qt.Key.Key_Period: self.overwrite}
        action = actions.get(event.key())
        if action is None:
            super().keyPressEvent(event)
            return
        action()
        event.accept()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        super().mousePressEvent(event)

    # ----- dragging to the timeline -----
    def create_drag_mime(self) -> QMimeData:
        """The Media Bin's drag data for the open source: the timeline places its In to Out where it is dropped."""
        return source_ids_mime([self.source_id] if self.source_id else [])

    def start_drag(self) -> None:
        if not self.source_id:
            return
        drag = QDrag(self)
        drag.setMimeData(self.create_drag_mime())
        image = self.preview.canvas.image
        if not self.sound_only and image is not None and not image.isNull():
            from PySide6.QtGui import QPixmap
            drag.setPixmap(QPixmap.fromImage(image).scaled(
                120, 68, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        self.statusMessage.emit("Drop on a track to place the source's In to Out there; Esc cancels.")
        drag.exec(Qt.DropAction.CopyAction, Qt.DropAction.CopyAction)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self.preview.canvas.viewport() or watched is self.drag_handle:
            kind = event.type()
            if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._press = event.position().toPoint()
                if watched is not self.drag_handle:
                    self.setFocus(Qt.FocusReason.MouseFocusReason)
            elif (kind == QEvent.Type.MouseMove and self._press is not None
                  and event.buttons() & Qt.MouseButton.LeftButton):
                if (event.position().toPoint() - self._press).manhattanLength() >= QApplication.startDragDistance():
                    self._press = None
                    self.start_drag()
                    return True
            elif kind == QEvent.Type.MouseButtonRelease:
                self._press = None
        return super().eventFilter(watched, event)


__all__ = ["RangeStrip", "SourceMonitor", "EMPTY_TEXT"]
