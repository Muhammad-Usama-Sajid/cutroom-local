"""Source/timeline monitor with a shared canvas, audio and paused-frame updates."""

import math
import time

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QActionGroup, QImage
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QHBoxLayout, QLabel, QMenu, QSizePolicy, QSlider, QVBoxLayout, QWidget,
)

import ui_theme
from audio_meter import LevelMeter
from canvas_view import CanvasView
from ui_kit import SPACE, IconButton, MonitorBar


def time_text(milliseconds):
    seconds, ms = divmod(max(0, int(milliseconds)), 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}.{ms:03}"


class _TitleLabel(QLabel):
    """The monitor's title: it may be cut short in a narrow monitor (the header's controls keep their places), so
    the whole text is also its tooltip."""

    def setText(self, text):  # noqa: N802 - Qt API
        super().setText(text)
        self.setToolTip(text)


class PreviewWidget(QWidget):
    measure_levels = False  # The small meter measures loaded files only when shown (_start_meter).
    positionChanged = Signal(int)
    seekRequested = Signal(int)
    playRequested = Signal()
    stopRequested = Signal()
    playbackError = Signal(str)
    slowPlayback = Signal()
    framePresented = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.fps = 30
        self.monitor_auto = False
        self.timeline_mode = False
        self.playback_ready = False
        self._display_position = 0
        self._duration = 0
        self._pending_position = 0
        self._timeline_origin = 0
        self._timeline_total = None
        self._accept_video = True
        self._frame_start = 0.0
        self._frame_count = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        from flow_layout import FlowLayout
        # Premiere's monitor (owner, 1 Dec 2026): nothing above the picture but the panel's tab, and ONE slim bar
        # under it. The old header (the mode, the title, Safe Guides, the zoom in per cent) stays for scripts and
        # tests, never shown: Safe Guides is in the wrench menu, the title in the panel's tab.
        self.header_row = QWidget(self)
        header = FlowLayout(self.header_row)
        self.mode_label = QLabel("SOURCE")
        self.mode_label.setObjectName("ViewerMode")
        self.title = _TitleLabel()
        self.title.setText("Source Preview - select media")
        # A long clip name must not force the monitor (and so the window) wider than the screen.
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.title.setMinimumWidth(60)
        header.addWidget(self.mode_label)
        header.addWidget(self.title)
        self.safe_guides = QCheckBox("Safe Guides")
        self.safe_guides.setToolTip("Show action-safe (90%) and title-safe (80%) areas. Display only; never rendered.")
        self.safe_guides.toggled.connect(self._toggle_safe_guides)
        header.addWidget(self.safe_guides)
        self.zoom_combo = QComboBox()  # The Fit list: in the bar, left, as in Premiere.
        for label, value in (("Fit", None), ("25%", .25), ("50%", .5), ("75%", .75),
                             ("100%", 1.0), ("150%", 1.5), ("200%", 2.0)):
            self.zoom_combo.addItem(label, value)
        self.zoom_combo.setAccessibleName("Viewer zoom")
        self.zoom_combo.setMaximumWidth(self.zoom_combo.fontMetrics().horizontalAdvance("200%") + 40)
        self.zoom_combo.setToolTip("Viewer zoom: Fit shows the whole picture. Display only; never rendered.")
        self.zoom_label = QLabel("")
        header.addWidget(self.zoom_label)
        self.header_row.hide()
        self.canvas = CanvasView()
        self.views = self.canvas
        self.canvas.framePresented.connect(self.framePresented)
        self.canvas.zoomChanged.connect(self._zoom_changed)
        self.zoom_combo.currentIndexChanged.connect(lambda _index: self.canvas.set_zoom(self.zoom_combo.currentData()))
        layout.addWidget(self.canvas, 1)
        self._metadata_values = {"source": "", "canvas": "", "scale": "", "fit": ""}
        # One compact caption row (was three rows) so the picture gets the space.
        self.metadata = QLabel()
        self.metadata.setProperty("role", "caption")
        self.metadata.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.frame_status = QLabel("Select media or a timeline clip")
        self.frame_status.setProperty("role", "caption")
        self.frame_status.hide()  # Kept for compatibility; the canvas badge shows frame state.
        self.playback_status = QLabel("Playback: no media")
        self.playback_status.setProperty("role", "caption")
        self.playback_status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.playback_status.setMinimumWidth(60)
        # The info line (source, canvas, clip scale, fit, zoom) is the wrench menu's first lines and the time's
        # tooltip now; the labels stay, hidden, as the values scripts and tests read.
        self.info_row = QWidget(self)
        state = QHBoxLayout(self.info_row)
        state.setSpacing(12)
        state.addWidget(self.metadata, 1)
        state.addWidget(self.frame_status)
        state.addWidget(self.playback_status)
        self.info_row.hide()

        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.audio.setVolume(.8)
        self.player.setAudioOutput(self.audio)
        self.video_sink = QVideoSink(self)
        self.player.setVideoSink(self.video_sink)
        self.video_sink.videoFrameChanged.connect(self._frame)
        self.player.positionChanged.connect(self._position_changed)
        self.player.durationChanged.connect(self._duration_changed)
        self.player.playbackStateChanged.connect(self._state_changed)
        self.player.mediaStatusChanged.connect(self._media_status)
        self.player.errorOccurred.connect(self._error)
        self.seek_slider = QSlider(Qt.Orientation.Horizontal)
        self.seek_slider.setRange(0, 0)
        self.seek_slider.setAccessibleName("Preview position")
        self.seek_slider.sliderMoved.connect(self.seek)
        self.seek_slider.sliderReleased.connect(lambda: self.seek(self.seek_slider.value()))
        self.seek_slider.setToolTip("Drag to move through the video.")
        layout.addSpacing(SPACE[0])
        layout.addWidget(self.seek_slider)
        # The bar: the time and Fit (left), the buttons (centre), the wrench and the duration (right).
        self.back_button = IconButton("step-back", "Step back one frame (Left arrow).")
        self.back_button.setText("Step Back")
        self.back_button.clicked.connect(lambda: self.step_frame(-1))
        self.play_button = IconButton("play", "Play or pause (Space).", size=20)
        self.play_button.setText("Play")
        self.play_button.clicked.connect(self.toggle_play)
        self.next_button = IconButton("step-forward", "Step forward one frame (Right arrow).")
        self.next_button.setText("Step Forward")
        self.next_button.clicked.connect(lambda: self.step_frame(1))
        self.stop_button = IconButton("square", "Stop and go back to the start.")  # Premiere has none: hidden.
        self.stop_button.clicked.connect(self.stop)
        self.buttons = QWidget()
        self.buttons.setAccessibleName("Monitor buttons")
        # A flow, so a very narrow monitor wraps its buttons instead of making the panel (and the window) wider.
        self._buttons_layout = FlowLayout(self.buttons, spacing=2, line_spacing=2)
        self._button_order = [self.back_button, self.play_button, self.next_button]
        for button in self._button_order:
            self._buttons_layout.addWidget(button)
        self.position_label = QLabel(self._time(0))
        self.position_label.setAccessibleName("Current time")
        self.position_label.setStyleSheet(f"color: {ui_theme.color('accent.line').name()}; font-size: 10pt;")
        self.duration_label = QLabel(self._time(0))
        self.duration_label.setAccessibleName("Duration")
        self.duration_label.setToolTip("The length of what this monitor shows.")
        self.duration_label.setStyleSheet(f"color: {ui_theme.color('text.secondary').name()};")
        left = QWidget()
        left_layout = QHBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(SPACE[1])
        left_layout.addWidget(self.position_label)
        left_layout.addWidget(self.zoom_combo)
        self.settings_button = IconButton("wrench", "Monitor settings: Safe Guides, volume, and what the picture "
                                                    "shows.")
        self.settings_button.clicked.connect(self.show_settings_menu)
        self._settings_providers = []
        self._settings_menu = None
        right = QWidget()
        right_layout = QHBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(SPACE[1])
        right_layout.addWidget(self.settings_button)
        right_layout.addWidget(self.duration_label)
        self.control_bar = MonitorBar(left, self.buttons, right)
        layout.addWidget(self.control_bar)
        # Kept for scripts and tests, not shown: the old "time / duration" text, Stop, the volume slider (the
        # wrench menu's Volume sets it) and the small meter (the Meters panel shows the levels).
        self.time_label = QLabel(f"{self._time(0)} / {self._time(0)}", self.info_row)
        self.time_label.setAccessibleName("Monitor time")
        self.stop_button.setParent(self.info_row)
        self.volume = QSlider(Qt.Orientation.Horizontal, self.info_row)
        self.volume.setRange(0, 100)
        self.volume.setValue(80)
        self.volume.setMaximumWidth(80)
        self.volume.valueChanged.connect(lambda value: self.audio.setVolume(value / 100))
        self.meter = LevelMeter()
        self.meter.setParent(self.info_row)
        self._meter_job = None
        self._set_controls(False)

    # ----- the bar and its wrench menu -----
    def add_buttons(self, before=(), after=()) -> None:
        """A monitor's own buttons around Step Back / Play / Step Forward (the Program monitor's marks and Lift /
        Extract, the Source monitor's marks and Insert / Overwrite)."""
        lead = self._button_order.index(self.back_button)
        self._button_order[lead:lead] = list(before)
        self._button_order.extend(after)
        while self._buttons_layout.count():
            self._buttons_layout.takeAt(0)
        for widget in self._button_order:
            self._buttons_layout.addWidget(widget)

    def add_settings(self, provider) -> None:
        """``provider(menu)`` adds a monitor's own entries at the top of the wrench menu each time it opens."""
        self._settings_providers.append(provider)

    def build_settings_menu(self) -> QMenu:
        """The wrench menu as it is now: the monitor's own entries, Safe Guides, Volume, then what the picture
        shows (the old info line)."""
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        for provider in self._settings_providers:
            provider(menu)
        if menu.actions():
            menu.addSeparator()
        guides = menu.addAction("Safe Guides")
        guides.setCheckable(True)
        guides.setChecked(self.safe_guides.isChecked())
        guides.setToolTip(self.safe_guides.toolTip())
        guides.toggled.connect(self.safe_guides.setChecked)
        volume = menu.addMenu("Volume")
        group = QActionGroup(volume)
        for label, value in (("Mute", 0), ("25 %", 25), ("50 %", 50), ("80 %", 80), ("100 %", 100)):
            action = volume.addAction(label)
            action.setCheckable(True)
            action.setChecked(self.volume.value() == value)
            action.setActionGroup(group)
            action.triggered.connect(lambda _checked=False, value=value: self.volume.setValue(value))
        info = [part for part in self.metadata.text().split("    ") if part.strip() and not part.endswith(": -")]
        if info:
            menu.addSeparator()
            for line in info:
                menu.addAction(line).setEnabled(False)
        return menu

    def show_settings_menu(self) -> None:
        menu = self.build_settings_menu()
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._settings_menu = menu  # Kept alive while shown; popup() never blocks.
        menu.popup(self.settings_button.mapToGlobal(self.settings_button.rect().bottomLeft()))

    def _show_time(self, position_ms) -> None:
        self.time_label.setText(f"{self._time(position_ms)} / {self._time(self._duration)}")
        self.position_label.setText(self._time(position_ms))
        self.duration_label.setText(self._time(self._duration))

    def _set_controls(self, enabled):
        for widget in (self.play_button, self.stop_button, self.back_button, self.next_button, self.seek_slider):
            widget.setEnabled(enabled)

    def _start_meter(self, path):
        """Measure the levels of the file just loaded, in the background (display only) - only while the small
        meter is in use (``measure_levels``): in Premiere's layout it is hidden and the Meters panel shows the live
        levels, so reading the whole sound track of every loaded file would be work nobody sees."""
        self.meter.clear()
        if not self.measure_levels:
            return
        if self._meter_job is not None:
            self._meter_job.cancel()
        from audio_meter import levels
        from background_jobs import Job
        job = Job(lambda cancel, _progress: levels(path, cancel), self)
        self._meter_job = job

        def ready(data, job=job):
            if self._meter_job is job:
                self.meter.set_levels(data)
                self.meter.show_position(self.player.position())

        def finished(job=job):
            if self._meter_job is job:
                self._meter_job = None
            job.deleteLater()
        job.succeeded.connect(ready)
        job.finished.connect(finished)
        job.start()

    def stop_meter(self):
        if self._meter_job is not None:
            self._meter_job.cancel()
            self._meter_job.wait(5000)
            # The job is over; its queued ``finished`` signal may still be on its way (it
            # checks identity, so dropping the reference here is safe) - clear() must
            # leave no job behind even before the event loop runs again.
            self._meter_job = None
        self.meter.clear()

    def clear(self, text="No media selected"):
        self.stop_meter()
        self._accept_video = False
        self.player.stop()
        self.player.setSource(QUrl())
        self.canvas.clear(text)
        self.canvas.set_badge("")
        self.playback_ready = False
        self._set_controls(False)
        self.title.setText(text)

    def _zoom_changed(self, scale):
        self.zoom_label.setText(f"{scale:.0%}")
        self.render_metadata()

    def render_metadata(self):
        values = self._metadata_values
        self.metadata.setText(
            f"Source: {values['source'] or '-'}    Canvas: {values['canvas'] or '-'}    "
            f"Clip Scale: {values['scale'] or '-'}    Fit: {values['fit'] or '-'}    "
            f"Viewer Zoom: {self.zoom_label.text() or '-'}"
        )
        self.metadata.setToolTip(self.metadata.text().replace("    ", "\n"))
        if hasattr(self, "position_label"):
            self.position_label.setToolTip("The time at the playhead.\n" + self.metadata.toolTip())

    def _toggle_safe_guides(self, checked):
        self.canvas.show_safe_guides = bool(checked)
        self.canvas.viewport().update()

    def set_badge(self, text, tone="info"):
        """Monitor overlay: what the picture is (paused/rendering/playback, quality)."""
        self.canvas.set_badge(text, tone)

    def set_timeline_context(self, width, height, *, source="", clip_scale="", fit="", bounds=(),
                             motion_path=(), motion_keys=()):
        """Distinct, display-only framing values for the current timeline clip.

        ``bounds`` describes the transformed clip polygon in sequence canvas
        coordinates; viewer zoom never changes any of these values.
        """
        self._metadata_values = {"source": source, "canvas": f"{width} x {height}" if width else "",
                                 "scale": clip_scale, "fit": fit}
        self.render_metadata()
        self.canvas.set_context(width, height, bounds=list(bounds), mode="timeline")
        self.canvas.set_motion_path(motion_path, motion_keys)

    def invalidate_timeline(self, duration_ms, position_ms):
        self._timeline_origin, self._timeline_total = 0, None
        self.timeline_mode = True
        self.mode_label.setText("TIMELINE")
        self._accept_video = False
        self.player.pause()
        self.player.setSource(QUrl())
        self.playback_ready = False
        self._duration = duration_ms
        self._display_position = position_ms
        self.seek_slider.setRange(0, duration_ms)
        self.set_position(position_ms, seek_player=False)
        self._set_controls(True)
        self.playback_status.setText("Playback: Play (Space) streams the sequence live")

    def show_frame(self, path, position_ms, duration_ms, token):
        image = QImage(path)
        if image.isNull():
            raise ValueError("The updated timeline frame could not be loaded.")
        self.timeline_mode = True
        self.mode_label.setText("TIMELINE")
        self.title.setText("Timeline - paused frame at the playhead")
        self.frame_status.setText("Paused frame")
        self.playback_status.setText("Playback: Play (Space) streams the sequence live")
        self._accept_video = False
        self._duration = duration_ms
        self._display_position = position_ms
        self.seek_slider.setRange(0, duration_ms)
        self.set_position(position_ms, seek_player=False)
        self.canvas.set_image(image, token)
        self._set_controls(True)

    def show_live_image(self, image, position_ms, duration_ms):
        """A picture streamed by live playback (no file, no token)."""
        self.timeline_mode = True
        self.mode_label.setText("TIMELINE")
        self.title.setText("Timeline - live playback")
        self.frame_status.setText("Live playback")
        self.playback_status.setText("Playback: live (every effect, from the playhead)")
        self._accept_video = False
        self.playback_ready = False
        self._duration = duration_ms
        self.seek_slider.setRange(0, duration_ms)
        self.set_position(position_ms, seek_player=False)
        self.canvas.set_image(image)
        self._set_controls(True)

    def set_live_playing(self, playing):
        self.play_button.setText("Pause" if playing else "Play")
        self.play_button.set_icon("pause" if playing else "play")

    def load(self, path, title, *, image=False, position_ms=0, autoplay=False,
             timeline=None, keep_frame=False, timeline_range=None):
        self._accept_video = False
        self.player.stop()
        self.timeline_mode = ("Timeline" in title) if timeline is None else timeline
        self._timeline_origin = timeline_range[0] if timeline_range else 0
        self._timeline_total = timeline_range[2] if timeline_range else None
        if timeline_range:
            self._duration = timeline_range[2]
            self.seek_slider.setRange(0, self._duration)
        self.mode_label.setText("TIMELINE" if self.timeline_mode else "SOURCE")
        self.title.setText(title)
        if not self.timeline_mode:
            self.canvas.set_badge("")
        self._frame_start = 0.0
        self._frame_count = 0
        self._pending_position = max(0, position_ms-self._timeline_origin)
        if image:
            self.stop_meter()
            self.player.setSource(QUrl())
            self.canvas.set_image(QImage(path))
            self._set_controls(False)
            self.time_label.setText("Still image")
            self.position_label.setText("Still image")
            self.duration_label.setText("")
            self.playback_status.setText("Source image")
            return
        if not keep_frame:
            self.canvas.clear("Loading media...")
        self.playback_ready = True
        self._accept_video = True
        self._set_controls(True)
        self.player.setSource(QUrl.fromLocalFile(path))
        self._start_meter(path)
        self.playback_status.setText("Playback: ready" if self.timeline_mode else "Source playback")
        if autoplay:
            self.player.play()

    def set_position(self, position_ms, *, seek_player=True):
        self._display_position = max(0, min(int(position_ms), self._duration))
        if not self.seek_slider.isSliderDown():
            self.seek_slider.setValue(self._display_position)
        self._show_time(self._display_position)
        if seek_player and self.playback_ready:
            self._accept_video = True
            self.player.setPosition(max(0, self._display_position-self._timeline_origin))

    def seek(self, position_ms):
        if self.timeline_mode:
            self.seekRequested.emit(max(0, int(position_ms)))
        else:
            self.player.setPosition(max(0, min(int(position_ms), self.player.duration())))

    def toggle_play(self):
        if self.timeline_mode and not self.playback_ready:
            self.playRequested.emit()
            return
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self._accept_video = True
            if self.player.position() >= self.player.duration():
                self.player.setPosition(0)
            self.player.play()

    def stop(self):
        if self.timeline_mode and not self.playback_ready:
            self.stopRequested.emit()  # Live playback: the window pauses it and returns to the start.
            return
        self.player.stop()
        if self.timeline_mode:
            self.seekRequested.emit(self._timeline_origin)

    def step_frame(self, direction):
        self.player.pause()
        current = self._display_position if self.timeline_mode else self.player.position()
        frame = round(current * self.fps / 1000)
        self.seek(round((frame + direction) * 1000 / self.fps))

    def _position_changed(self, position):
        if self.timeline_mode and not self.playback_ready:
            return
        self.meter.show_position(position)  # File-relative, like the measured levels.
        position += self._timeline_origin
        self._display_position = position
        if not self.seek_slider.isSliderDown():
            self.seek_slider.setValue(position)
        self._show_time(position)
        self.positionChanged.emit(position)

    def _time(self, ms) -> str:
        """A time on the monitor as the Time display preference says: timecode in frames of the sequence rate
        (the default) or seconds."""
        from timecode import format_tc, time_display
        try:
            return format_tc(ms, self.fps, show=time_display())
        except ValueError:
            return time_text(ms)

    def refresh_time(self) -> None:
        """Show the time again (the Time display preference changed)."""
        if self.time_label.text() != "Still image":
            self._show_time(self._display_position)

    def _duration_changed(self, duration):
        if self._timeline_total is not None:
            return
        if not self.timeline_mode or self.playback_ready:
            self._duration = duration
            self.seek_slider.setRange(0, duration)
            if self.time_label.text() != "Still image":
                self.duration_label.setText(self._time(duration))

    def _state_changed(self, state):
        if self.playback_ready or not self.timeline_mode:
            self.set_live_playing(state == QMediaPlayer.PlaybackState.PlayingState)
        self._frame_start, self._frame_count = 0.0, 0

    def _media_status(self, status):
        if status == QMediaPlayer.MediaStatus.LoadedMedia:
            self.player.setPosition(self._pending_position)
            self._pending_position = 0

    def _error(self, _error, message):
        if message:
            self.playbackError.emit(f"Preview could not play this media: {message}")

    def _frame(self, frame):
        if not self._accept_video or not frame.isValid():
            return
        image = frame.toImage()
        if not image.isNull():
            if not self.timeline_mode:
                self.canvas.set_context(image.width(), image.height(), mode="source")
            self.canvas.set_image(image)
        if not self.monitor_auto or self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            return
        now = time.monotonic()
        if not self._frame_start:
            self._frame_start = now
        self._frame_count += 1
        if now - self._frame_start >= 4:
            if self._frame_count / (now - self._frame_start) < self.fps * .65:
                self.slowPlayback.emit()
            self._frame_start, self._frame_count = now, 0
