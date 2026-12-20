"""Multitrack timeline view. All edits are emitted as commands to the controller.

Each track's header (UI_GAP_LIST row 11, docs/STEP16_BATCH2.md section 7) has a target tab (V1 / A1, lit for the
target track), its name (double-click to rename), a lock and an eye (picture) or M and S (sound). Rows are 40 to
160 px tall: drag a row's lower edge in the header, or Alt + mouse wheel for every row, or Small / Medium / Large
in the header's menu. The heights belong to the view (the window keeps them per sequence), not to the project.
A Master row under the last track shows the sequence's master volume as a drag-number.

Clips (UI_GAP_LIST row 12) show a thumbnail of their media at the head (from the Media Bin's thumbnail cache,
set_thumbnail), an "fx" badge when an effect is on (a click asks the window to open the clip's effects:
effectsBadgeClicked), the name, the waveform, the volume keys and the markers; view_menu() lets the owner switch
each of them off (VIEW_OPTIONS).

Markers (row 25) are drawn in their colour: a flag at the top of the ruler and a dashed line; a range marker also
gets a see-through band over the ruler. Double-click a marker in the ruler to edit it (markerDoubleClicked); moved
and trimmed clips snap to markers (and to a range's end) as they snap to clips and the playhead.

The changes overlay (plan v2 B5, section 6.4 row 3; set_changes) shows what the latest AI edit added, removed or
changed as a wash over the tracks and a bar under the ruler, with the plan step's reason in the tooltip, and the
critic's open findings as pins; the view option "ai_changes" switches it off. auto_edit_review.AIChangesPresenter
fills and clears it.
"""

from bisect import bisect_right
from dataclasses import dataclass, field
import math
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QLineF, QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (QColor, QKeyEvent, QKeySequence, QMouseEvent, QPainter, QPainterPath, QPen, QPixmap,
                           QPolygon, QRegion)
from PySide6.QtWidgets import QAbstractScrollArea, QMenu, QToolTip

from hot_number import HotNumber
from media_bin_view import parse_source_ids
from frame_rate import frame_rate
from ui_theme import TOKENS, color as theme_color

# An Effects & Presets item dragged from its panel (effects_browser.EFFECT_MIME): its key as UTF-8 (row 20).
EFFECT_MIME = "application/x-cutroom-effect"


def _time_label(milliseconds: int, *, precise: bool = False) -> str:
    milliseconds = max(0, int(milliseconds))
    minutes, remainder = divmod(milliseconds, 60_000)
    seconds, fraction = divmod(remainder, 1_000)
    if precise:
        return f"{minutes:02d}:{seconds:02d}.{fraction:03d}"
    if fraction:
        return f"{minutes:02d}:{seconds:02d}.{fraction // 100}"
    return f"{minutes:02d}:{seconds:02d}"


@dataclass(slots=True)
class _Drag:
    clip_id: str
    mode: str
    press_x: int
    scroll_x: int
    start_ms: int
    in_ms: int
    out_ms: int
    track_id: str
    target_start_ms: int
    target_in_ms: int
    target_out_ms: int
    target_track_id: str
    moved: bool = False
    valid: bool = True
    message: str = ""
    others: list = field(default_factory=list)  # [(clip_id, start_ms, track_id)] moving with the primary


@dataclass(slots=True)
class _Drop:
    source_ids: list[str]
    start_ms: int
    track_id: str
    durations: list[int]
    valid: bool
    message: str


class TimelineWidget(QAbstractScrollArea):
    """Paint project data and request edits without changing project state.

    A left-edge trim keeps the original right edge fixed. Its trimRequested
    receiver should apply the source trim with that same anchor (keep_end=True).
    """

    selectionChanged = Signal(str)
    seekRequested = Signal(int)
    moveRequested = Signal(str, int, str)
    moveManyRequested = Signal(list)               # [(clip_id, start_ms, track_id)] for a multi-selection drag
    splitRequested = Signal(str, int)              # razor tool: clip id, sequence time (ms)
    toolChanged = Signal(str)                      # "select" / "razor" / "type"
    trimRequested = Signal(str, int, int)
    rippleTrimRequested = Signal(str, int, int)    # Ripple Edit tool (B): clip id, new in, new out (row 13)
    rollRequested = Signal(str, int)               # Rolling Edit tool (N): left clip id, the cut's new time
    sourcesDropRequested = Signal(list, int, str)
    statusMessage = Signal(str)
    interactionStarted = Signal()
    interactionFinished = Signal()
    trackStateRequested = Signal(str, str, bool)   # track id, field (locked/muted/hidden/solo), new value
    trackChosen = Signal(str)                      # track header clicked: make it the target track
    renameRequested = Signal(str)                  # track name double-clicked: the window asks for the new name
    heightsChanged = Signal(dict)                  # {track id: row height px} after the owner resized rows
    masterGainRequested = Signal(float)            # the Master row's volume in dB, once per drag or typed value
    clipDoubleClicked = Signal(str)                # a clip double-clicked: the window may open its panel (row 3)
    effectsBadgeClicked = Signal(str)              # a clip's "fx" badge clicked: open its effects (row 12)
    markerDoubleClicked = Signal(str)              # a marker double-clicked in the ruler: the window edits it (row 25)
    effectDropped = Signal(str, str)               # clip id, Effects & Presets item key dropped on it (row 20)
    # What clips show (row 12): key, words in the menu. All on by default; the menu switches each off.
    VIEW_OPTIONS = (("thumbnails", "Thumbnails"), ("names", "Clip Names"), ("waveforms", "Waveforms"),
                    ("fx", "Effects Badges (fx)"), ("volume_keys", "Volume Keys"), ("markers", "Markers"),
                    ("ai_changes", "AI Changes (what Auto Edit changed)"))
    # The changes overlay (plan v2 B5, section 6.4 row 3): the wash and the bar under the ruler, by kind of change.
    CHANGE_TOKENS = {"added": "state.ok", "removed": "state.danger", "changed": "state.warning"}
    CHANGE_BAR = 4       # px: the solid bar under the ruler that a tooltip reads
    NOTE_RADIUS = 5      # px: the critic's note pinned under the ruler
    FX_BADGE = QSize(20, 14)
    contextMenuRequested = Signal(str, object)     # clip id ("" on empty space), global QPoint
    trackMenuRequested = Signal(str, object)       # track id (right-click on a track header), global QPoint
    zoomChanged = Signal(float)                    # pixels per second after zoom_to_fit / set_zoom

    HEADER_WIDTH = 132
    RULER_HEIGHT = 30
    TRACK_HEIGHT = 68          # A row's height until the owner changes it (the Medium preset).
    MIN_TRACK_HEIGHT = 40
    MAX_TRACK_HEIGHT = 160
    HEIGHT_PRESETS = (("Small", 48), ("Medium", 68), ("Large", 110))
    HEIGHT_WHEEL_STEP = 8      # Alt + one notch of the mouse wheel: every row this many pixels taller or shorter.
    RESIZE_GRIP = 3            # Pixels either side of a row's lower edge (in the header) that drag its height.
    MASTER_HEIGHT = 36
    MASTER_RANGE = (-60.0, 12.0)
    TAB_COLOR = TOKENS["timeline.tab"]
    TARGET_TAB_COLOR = TOKENS["accent"]
    EDGE_WIDTH = 8
    MIN_ZOOM = 0.5
    MAX_ZOOM = 300.0
    TOOLS = ("select", "razor", "type", "track_select", "ripple", "roll", "hand", "zoom")
    TOOL_WORDS = {  # The status line when a tool is chosen (row 13 added the last five).
        "select": "Selection tool.",
        "razor": "Razor: click a clip to cut it there (V returns to the selection tool).",
        "type": "Type: click the Program monitor where the title goes, then type. On the timeline it selects "
                "and moves clips as V does (V returns to the selection tool).",
        "track_select": "Track Select: click to select that clip and every clip after it on its track "
                        "(Shift+click: on every track).",
        "ripple": "Ripple Edit: drag a clip's edge; the clips after it move to close or open the space.",
        "roll": "Rolling Edit: drag the cut between two clips; one gets longer, the other shorter, the total "
                "stays the same.",
        "hand": "Hand: drag to move the timeline view.",
        "zoom": "Zoom: click to zoom in where you click (Alt+click zooms out).",
    }
    # (field, glyph, tooltip): "lock" and "eye" are drawn as small pictures, other glyphs as letters.
    HEADER_BUTTONS = {"Video": (("locked", "lock", "Lock: protect this track from changes"),
                                ("hidden", "eye", "Eye: show or hide this track's picture")),
                      "Audio": (("locked", "lock", "Lock: protect this track from changes"),
                                ("muted", "M", "Mute: silence this track"),
                                ("solo", "S", "Solo: hear only the soloed tracks (Mute still silences)"))}

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._project: Any | None = None
        self._heights: dict[str, int] = {}  # Track id -> row height in px; a track not listed has TRACK_HEIGHT.
        self._layout_revision = 0           # Bumped when the tracks or a height change: the row layout is redone.
        self._layout_key = None
        self._layout_cache = ([], [], {}, 0, {})
        self._resize: dict | None = None    # While a row's lower edge is dragged: track id, start height, offset.
        self._pan: tuple | None = None       # Hand tool (H) while dragging: press point, scroll values then.
        self._target = ""                   # The target track: its tab is lit.
        self.master_number = HotNumber(self.viewport(), value=0.0, default=0.0, lo=self.MASTER_RANGE[0],
                                       hi=self.MASTER_RANGE[1], decimals=1, step=0.1, suffix=" dB")
        self.master_number.setAccessibleName("Master volume")
        self.master_number.setToolTip("Master volume: the whole sequence, after every track and bus (-60 to +12 dB)."
                                      " Drag left or right (Shift: faster, Ctrl: finer) or click to type.")
        self.master_number.committed.connect(self._master_committed)
        self.master_number.refused.connect(self.statusMessage.emit)  # A typed value that is not a number: why.
        self.master_number.hide()
        self.waveforms: dict[str, bytes] = {}
        self._waveform_pyramids: dict[str, tuple] = {}  # source id -> (peak bytes, waveforms.Pyramid built from them)
        self.thumbnails: dict[str, QPixmap] = {}   # source id -> the Media Bin's thumbnail (row 12)
        self.view = {key: True for key, _words in self.VIEW_OPTIONS}
        self._playhead = 0
        self._painted_playhead_x: int | None = None  # Where the playhead line was drawn last (viewport x).
        self._layer: QPixmap | None = None    # The picture of everything under the playhead (paintEvent).
        self._layer_drawn_key = None
        self._layer_builds = 0
        self._layer_refs: tuple = ()          # What the layer key names by id(), kept alive with it.
        self._strips = QRegion()             # Playhead strips asked for since the last paint.
        self._paint_sources: dict | None = None  # Source id -> source while the layer is painted.
        self._thumbnail_sizes: dict = {}     # (source id, width, height) -> (thumbnail, its scaled copy).
        self._zoom = 80.0
        self._snapping = True
        self._drag: _Drag | None = None
        self._drop: _Drop | None = None
        self._snap_guide: int | None = None
        self._scrubbing = False  # Left button held on the ruler / playhead line.
        self._marquee = None     # Rubber-band selection from empty track area (dict while the button is held).
        self.tool = "select"     # "select" (V) or "razor" (C): a razor click splits the clip under it.
        self._missing_sources: set[str] = set()
        self.selected_clip_id = ""   # Primary (most recently clicked) selected clip.
        self.selected_ids: list[str] = []
        # A clicked gap (track id, start ms, end ms): Delete closes it (UI_GAP_LIST row 10). Selecting a clip clears it.
        self.selected_gap: tuple[str, int, int] | None = None
        self.setAccessibleName("Timeline")
        self.setAccessibleDescription(
            "Multitrack timeline. Click to select or seek. Drag a clip to move it; "
            "drag either edge to trim. Left and Right step one frame. "
            "Drag a track's lower edge in its header to change the row's height."
        )
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumHeight(64)  # Ruler + part of a track (they scroll); the window must fit a laptop at 150 %.
        self.viewport().setMouseTracking(True)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.horizontalScrollBar().setSingleStep(40)
        self.verticalScrollBar().setSingleStep(self.TRACK_HEIGHT)

    def sizeHint(self) -> QSize:
        return QSize(900, 320)

    def set_confidence_spans(self, sequence_name: str, spans) -> None:
        """Auto Edit's confidence strip (order of work step 9): where an applied plan changed this sequence and how
        sure it was - [(start ms, end ms, confidence 0..1, text)] - drawn under the ruler of that sequence only."""
        self._confidence = (sequence_name, list(spans))
        self.viewport().update()

    def _confidence_at(self, point) -> list:
        name, spans = getattr(self, "_confidence", ("", []))
        if not spans or name != getattr(self._project, "sequence_name", None):
            return []
        if not self.RULER_HEIGHT - 9 <= point.y() <= self.RULER_HEIGHT or point.x() < self.HEADER_WIDTH:
            return []
        return [span for span in spans
                if self._x_for_time(span[0]) - 2 <= point.x() <= max(self._x_for_time(span[1]), self._x_for_time(span[0]) + 3) + 2]

    # -- the changes overlay (plan v2 B5, section 6.4 row 3) ----------------------------------------------------
    def set_changes(self, sequence_name: str, changes, notes=()) -> None:
        """What the latest AI edit did to this sequence, as a layer over the tracks (the view option "ai_changes"):
        ``changes`` are project_diff.timeline_changes records (added / removed / changed, each with its range and
        the plan step's reason), ``notes`` the critic's open findings pinned to a time ({"start_ms", "end_ms",
        "text"}). Drawn for that sequence only; set_changes("", []) clears it."""
        self._changes = (sequence_name, [dict(change) for change in changes if change.get("start_ms") is not None],
                         [dict(note) for note in notes if note.get("start_ms") is not None])
        self.viewport().update()

    def changes_shown(self) -> tuple[list, list]:
        """(the changes, the notes) the overlay draws for the open sequence ([] and [] when it draws nothing)."""
        name, changes, notes = getattr(self, "_changes", ("", [], []))
        if not self.view["ai_changes"] or name != getattr(self._project, "sequence_name", None):
            return [], []
        return changes, notes

    def _change_span(self, change) -> tuple[float, float]:
        left = self._x_for_time(change["start_ms"])
        return left, max(self._x_for_time(change["end_ms"]), left + 3)

    def _changes_at(self, point) -> list:
        """The changes whose bar under the ruler lies under a point."""
        changes, _notes = self.changes_shown()
        if not changes or point.x() < self.HEADER_WIDTH or \
                not self.RULER_HEIGHT <= point.y() <= self.RULER_HEIGHT + self.CHANGE_BAR + 3:
            return []
        return [change for change in changes
                if self._change_span(change)[0] - 2 <= point.x() <= self._change_span(change)[1] + 2]

    def _note_at(self, point):
        """The critic's note whose pin lies under a point, or None."""
        _changes, notes = self.changes_shown()
        if not notes or point.x() < self.HEADER_WIDTH:
            return None
        top = self.RULER_HEIGHT + self.CHANGE_BAR + 2
        if not top <= point.y() <= top + 2 * self.NOTE_RADIUS + 2:
            return None
        near = [(abs(point.x() - self._x_for_time(note["start_ms"])), index) for index, note in enumerate(notes)]
        near = [item for item in near if item[0] <= self.NOTE_RADIUS + 3]
        return notes[min(near)[1]] if near else None

    def _change_tip(self, changes) -> str:
        lines = []
        for change in changes[:6]:
            reason = f" - {change['reason']}" if change.get("reason") else ""
            lines.append(f"Auto Edit: {change.get('text', '')}{reason}")
        return "\n".join(lines)

    def _paint_changes(self, painter: QPainter, bounds: QRect) -> None:
        """The overlay: a see-through wash over the tracks and a solid bar under the ruler per change, in the
        colour of its kind (added / removed / changed); the critic's notes as a round pin with a dashed line."""
        changes, notes = self.changes_shown()
        top = self.RULER_HEIGHT
        height = max(0, bounds.height() - top)
        for change in changes:
            left, right = self._change_span(change)
            token = self.CHANGE_TOKENS.get(change.get("change", ""), "accent.line")
            painter.fillRect(QRectF(left, top, right - left, height), theme_color(token, 40))
            painter.fillRect(QRectF(left, top, right - left, self.CHANGE_BAR), theme_color(token))
        for note in notes:
            x = round(self._x_for_time(note["start_ms"]))
            painter.setPen(QPen(theme_color("state.danger"), 1, Qt.PenStyle.DashLine))
            painter.drawLine(x, top, x, bounds.height())
            painter.setPen(QPen(theme_color("state.danger"), 1))
            painter.setBrush(theme_color("state.danger"))
            centre_y = top + self.CHANGE_BAR + 2 + self.NOTE_RADIUS
            painter.drawEllipse(QPointF(x, centre_y), self.NOTE_RADIUS, self.NOTE_RADIUS)
            painter.setPen(theme_color("text.on_bright"))
            painter.drawText(QRectF(x - self.NOTE_RADIUS, centre_y - self.NOTE_RADIUS, 2 * self.NOTE_RADIUS,
                                    2 * self.NOTE_RADIUS), Qt.AlignmentFlag.AlignCenter, "!")

    def set_thumbnail(self, source_id: str, path) -> None:
        """The Media Bin's thumbnail of a media file (thumbnails.py), drawn at the head of its clips."""
        picture = QPixmap(str(path))
        if picture.isNull():
            self.thumbnails.pop(source_id, None)
        else:
            self.thumbnails[source_id] = picture
        self.viewport().update()

    def set_view_option(self, key: str, on: bool) -> None:
        """Show or hide one thing clips show (VIEW_OPTIONS)."""
        if key not in self.view:
            raise KeyError(key)
        self.view[key] = bool(on)
        self.viewport().update()

    def view_menu(self, parent=None) -> QMenu:
        """The menu of what clips show (the wrench in the timeline's toolbar): one tick per VIEW_OPTIONS entry."""
        menu = QMenu(parent or self)
        for key, words in self.VIEW_OPTIONS:
            action = menu.addAction(words)
            action.setCheckable(True)
            action.setChecked(self.view[key])
            action.toggled.connect(lambda on, key=key: self.set_view_option(key, on))
        return menu

    def fx_badge_rect(self, clip, rect: QRectF | None = None, source=None) -> QRectF | None:
        """Where the clip's "fx" badge is drawn (top right, left of its kind-of-sound badge), or None when no effect
        of the clip is on, the badge is switched off or the clip is too small. ``rect`` and ``source``: the clip's
        rectangle and media when the caller has them already."""
        if not self.view["fx"] or not any(getattr(effect, "enabled", True) for effect in getattr(clip, "effects", ())):
            return None
        rect = self._clip_rect(clip) if rect is None else rect
        size = self.FX_BADGE
        sound = self.sound_badge_rect(clip, rect, source)
        right = (sound.left() - 3) if sound is not None else rect.right() - 9
        if rect.width() < size.width() + 50 or rect.height() < size.height() + 6:
            return None
        return QRectF(right - size.width(), rect.top() + 4, size.width(), size.height())

    def thumbnail_rect(self, clip, rect: QRectF | None = None) -> QRectF | None:
        """Where the head thumbnail of a picture clip is drawn (16:9 in the clip's height), or None."""
        if not self.view["thumbnails"] or clip.source_id not in self.thumbnails:
            return None
        rect = self._clip_rect(clip) if rect is None else rect
        height = rect.height() - 8
        width = height * 16 / 9
        if height < 22 or rect.width() < width + 48:
            return None
        return QRectF(rect.left() + 4, rect.top() + 4, width, height)

    def set_waveform(self, source_id: str, peaks: bytes) -> None:
        """Peaks from waveforms.py (100 buckets/second of source time)."""
        self.waveforms[source_id] = peaks
        self.viewport().update()

    def set_project(self, project) -> None:
        had_interaction = self._drag is not None or self._drop is not None
        self._project = project
        self._layout_revision += 1
        if self._resize is not None and self._track_index(self._resize["track_id"]) < 0:
            self._resize = None
            self.viewport().unsetCursor()
        self._drag = None
        self._drop = None
        self._snap_guide = None
        clip_ids = {clip.id for clip in project.clips}
        if self.selected_gap is not None:  # The gap may have closed or changed with the edit.
            track_id, start, _end = self.selected_gap
            gap = self.gap_at(track_id, start) if any(track.id == track_id for track in project.tracks) else None
            self.selected_gap = (track_id, *gap) if gap else None
        kept = [clip_id for clip_id in self.selected_ids if clip_id in clip_ids]
        if kept != self.selected_ids or self.selected_clip_id not in clip_ids:
            self.set_selection(kept, self.selected_clip_id if self.selected_clip_id in clip_ids else "")
        self._missing_sources = {
            source.id for source in project.sources
            if source.media_type != "Graphic" and not Path(source.path).is_file()
        }
        self._update_scrollbars()
        self.viewport().update()
        if had_interaction:
            self.viewport().unsetCursor()
            self.statusMessage.emit("Drag cancelled because the project changed.")
            self.interactionFinished.emit()

    def set_playhead(self, ms: int) -> None:
        """Move the playhead. Only the strips of its old and new line are repainted (a scroll repaints all)."""
        self._playhead = max(0, int(ms))
        if self._scrubbing:  # The pointer drives the view (edge auto-scroll); never jump under it.
            self._update_playhead()
            return
        position = self._playhead * self._zoom / 1_000
        left = self.horizontalScrollBar().value()
        width = max(1, self.viewport().width() - self.HEADER_WIDTH)
        if position < left or position > left + width - 20:
            self.horizontalScrollBar().setValue(max(0, int(position - width * 0.7)))
        self._update_playhead()

    def set_selected(self, clip_id: str | None) -> None:
        """Select exactly one clip (or none)."""
        clip_id = clip_id or ""
        self.set_selection([clip_id] if clip_id else [], clip_id)

    def set_selection(self, clip_ids, primary: str | None = None) -> None:
        """Select several clips; ``primary`` (default: the last) drives the inspector."""
        ids = list(dict.fromkeys(clip_id for clip_id in clip_ids if clip_id))
        primary = primary if primary in ids else (ids[-1] if ids else "")
        changed = ids != self.selected_ids or primary != self.selected_clip_id
        if ids:
            self.selected_gap = None
        self.selected_ids = ids
        self.selected_clip_id = primary
        if changed:
            self.selectionChanged.emit(primary)
            if len(ids) > 1:
                self.statusMessage.emit(f"{len(ids)} clips selected. Drag one to move them all; Delete, Alt+Left/Right "
                                        "and Shift+E act on all; Ctrl-click toggles a clip.")
        self.viewport().update()

    def select_all(self) -> None:
        if self._project:
            self.set_selection([clip.id for clip in self._project.clips], self.selected_clip_id)

    def gap_at(self, track_id: str, at_ms: int) -> tuple[int, int] | None:
        """The empty stretch (start, end) on the track around ``at_ms`` with a clip after it - a gap Delete can
        close - or None (a clip is there, or nothing comes after the empty space)."""
        if not self._project:
            return None
        lane = [clip for clip in self._project.clips if clip.track_id == track_id]
        if any(clip.start_ms <= at_ms < clip.end_ms for clip in lane):
            return None
        start = max((clip.end_ms for clip in lane if clip.end_ms <= at_ms), default=0)
        end = min((clip.start_ms for clip in lane if clip.start_ms > at_ms), default=None)
        return None if end is None or end <= start else (start, end)

    def select_gap(self, track_id: str, at_ms: int) -> bool:
        """Select the gap on the track at ``at_ms`` (it lights up; Delete closes it). False when there is none."""
        gap = self.gap_at(track_id, at_ms) if track_id else None
        self.selected_gap = (track_id, *gap) if gap else None
        if gap:
            self.statusMessage.emit("Gap selected: press Delete to close it (the clips after it on this track move "
                                    "left).")
        self.viewport().update()
        return gap is not None

    def set_tool(self, name: str) -> None:
        """Selection tool (V), razor (C) or Type (T). The razor splits a clip where you click it. The Type tool
        adds a title where you click the Program monitor; on the timeline it works like the selection tool."""
        if name not in self.TOOLS:
            raise ValueError("Tools: " + ", ".join(self.TOOLS) + ".")
        if name == self.tool:
            return
        self.tool = name
        self._drag = None
        self._marquee = None
        self.viewport().unsetCursor()
        self._pan = None
        self.toolChanged.emit(name)
        self.statusMessage.emit(self.TOOL_WORDS[name])
        self.viewport().update()

    def set_snapping(self, enabled: bool) -> None:
        self._snapping = bool(enabled)
        if not enabled:
            self._snap_guide = None

    def zoom(self) -> float:
        """Pixels per second of the timeline (a float: MIN_ZOOM to MAX_ZOOM)."""
        return self._zoom

    def set_zoom(self, value, anchor_x: float | None = None) -> None:
        """Zoom to ``value`` pixels per second; the time at viewport x ``anchor_x`` (the mouse) stays where it
        is, else the left edge's time."""
        value = float(min(self.MAX_ZOOM, max(self.MIN_ZOOM, value)))
        offset = max(0.0, float(anchor_x) - self.HEADER_WIDTH) if anchor_x is not None else 0.0
        anchor_ms = (self.horizontalScrollBar().value() + offset) * 1_000 / self._zoom
        self._zoom = value
        self._update_scrollbars()
        self.horizontalScrollBar().setValue(round(anchor_ms * value / 1_000 - offset))
        self.viewport().update()
        self.zoomChanged.emit(self._zoom)

    def zoom_to_fit(self) -> None:
        """Show the whole sequence (plus a little room) in the visible width."""
        duration = max(1_000, self._project.duration_ms if self._project else 0) + 1_000
        visible = max(50, self.viewport().width() - self.HEADER_WIDTH - 24)
        self.set_zoom(visible * 1_000 / duration)
        self.horizontalScrollBar().setValue(0)

    # ----- track headers (UI_GAP_LIST row 11)
    def header_buttons(self, track_id: str):
        """[(field, QRectF)] of the toggle buttons in a track's header (viewport coordinates): the lock and the eye
        on a picture track; the lock, M and S on a sound track."""
        parts = self._header_rects(track_id)
        return parts["buttons"] if parts else []

    def target_tab_rect(self, track_id: str) -> QRectF | None:
        """The track's target tab (V1 / A1) in viewport coordinates, or None for a track that is not here."""
        parts = self._header_rects(track_id)
        return parts["tab"] if parts else None

    def name_rect(self, track_id: str) -> QRectF | None:
        """Where the track's name is written (double-click it to rename), or None for a track that is not here."""
        parts = self._header_rects(track_id)
        return parts["name"] if parts else None

    def tab_label(self, track_id: str) -> str:
        """The target tab's text: V or A and the track's number among the tracks of its kind, top to bottom."""
        return self._layout()[4].get(track_id, "")

    def set_target(self, track_id: str | None) -> None:
        """Light this track's target tab: the window's target track, where Add to Timeline puts media."""
        track_id = track_id or ""
        if track_id != self._target:
            self._target = track_id
            self.viewport().update()

    @property
    def target_track(self) -> str:
        return self._target

    def row_geometry(self, track_id: str) -> tuple[int, int] | None:
        """(top y in the viewport, height) of the track's row, or None for a track that is not here."""
        tops, heights, index, _total, _labels = self._layout()
        position = index.get(track_id, -1) if self._project else -1
        if position < 0:
            return None
        return self.RULER_HEIGHT + tops[position] - self.verticalScrollBar().value(), heights[position]

    def track_height(self, track_id: str) -> int:
        """One row's height in px (TRACK_HEIGHT until it is changed)."""
        return self._heights.get(track_id, self.TRACK_HEIGHT)

    def track_heights(self) -> dict[str, int]:
        """{track id: row height in px} for every track shown; the window keeps this per sequence."""
        if not self._project:
            return {}
        return {track.id: self.track_height(track.id) for track in self._project.tracks}

    @classmethod
    def clamp_height(cls, px) -> int:
        """A row height in whole pixels, kept inside 40-160; ValueError when it is not a number."""
        if isinstance(px, bool) or not isinstance(px, (int, float)) or not math.isfinite(px):
            raise ValueError("A row height is a number of pixels, such as 68.")
        return int(min(cls.MAX_TRACK_HEIGHT, max(cls.MIN_TRACK_HEIGHT, round(px))))

    def set_track_height(self, track_id: str, px) -> None:
        """One row's height (40-160 px; a value outside is moved inside). heightsChanged follows a change."""
        if self._track_index(track_id) < 0:
            raise ValueError("That track is not on this timeline.")
        if self._apply_heights({track_id: self.clamp_height(px)}):
            self.heightsChanged.emit(self.track_heights())

    def set_all_heights(self, px) -> None:
        """Every row the same height: the header menu's Small (48), Medium (68) and Large (110). heightsChanged
        follows when a row changed."""
        height = self.clamp_height(px)
        if self._project and self._apply_heights({track.id: height for track in self._project.tracks}):
            self.heightsChanged.emit(self.track_heights())

    def restore_heights(self, heights) -> None:
        """Show heights kept earlier ({track id: px}, for example the sequence's own when the window switches
        sequences). A track that is not listed gets the default height. No signal: the owner changed nothing."""
        clean = {}
        for track_id, px in dict(heights or {}).items():
            try:
                clean[str(track_id)] = self.clamp_height(px)
            except ValueError:
                continue
        if clean != self._heights:
            self._heights = clean
            self._relayout()

    def fill_height_menu(self, menu: QMenu) -> QMenu:
        """Add "Track Height" (Small, Medium, Large) to a track header's menu; the window's track menu calls it.
        Returns the new submenu."""
        heights = set(self.track_heights().values())
        submenu = menu.addMenu("Track Height")
        for name, px in self.HEIGHT_PRESETS:
            action = submenu.addAction(f"{name} ({px} px)")
            action.setCheckable(True)
            action.setChecked(heights == {px})
            action.triggered.connect(lambda _checked=False, px=px: self._choose_preset(px))
        submenu.addSeparator()
        hint = submenu.addAction("Or drag a row's lower edge; Alt + mouse wheel changes every row")
        hint.setEnabled(False)
        return submenu

    def _choose_preset(self, px: int) -> None:
        name = next((name for name, height in self.HEIGHT_PRESETS if height == px), f"{px} px")
        self.set_all_heights(px)
        self.statusMessage.emit(f"Every track row is now {name} ({px} px).")

    def _apply_heights(self, changes: dict) -> bool:
        """Set row heights without a signal; True when one changed (the rows are laid out again)."""
        changed = False
        for track_id, height in changes.items():
            if self.track_height(track_id) != height:
                self._heights[track_id] = height
                changed = True
        if changed:
            self._relayout()
        return changed

    def _relayout(self) -> None:
        self._layout_revision += 1
        self._update_scrollbars()
        self.viewport().update()

    def _layout(self):
        """(tops, heights, {track id: index}, total height, {track id: tab label}) of the rows in content
        coordinates (0 is the first row's top). Worked out again only after the tracks or a height changed."""
        tracks = self._project.tracks if self._project else ()
        key = (self._layout_revision, id(tracks), len(tracks))
        if key != self._layout_key:
            tops, heights, index, labels, counts = [], [], {}, {}, {}
            y = 0
            for position, track in enumerate(tracks):
                height = self.track_height(track.id)
                tops.append(y)
                heights.append(height)
                index[track.id] = position
                letter = "V" if track.kind == "Video" else "A"
                counts[letter] = counts.get(letter, 0) + 1
                labels[track.id] = f"{letter}{counts[letter]}"
                y += height
            self._layout_cache = (tops, heights, index, y, labels)
            self._layout_key = key
        return self._layout_cache

    def _header_layout(self, top: int, height: int, kind: str) -> dict:
        """The parts of one header: the target tab down the left, the name on the first line and the buttons on
        the last line (smaller in a short row)."""
        short = height < 56
        name_height, button_height = (16, 16) if short else (18, 19)
        button_top = top + height - 4 - button_height
        return {
            "tab": QRectF(4, top + 3, 22, height - 7),
            "name": QRectF(30, top + (3 if short else 4), self.HEADER_WIDTH - 36, name_height),
            "buttons": [(field, QRectF(30 + column * 24, button_top, 21, button_height))
                        for column, (field, _glyph, _tip) in enumerate(self.HEADER_BUTTONS.get(kind, ()))],
        }

    def _header_rects(self, track_id: str) -> dict | None:
        geometry = self.row_geometry(track_id)
        if geometry is None:
            return None
        return self._header_layout(*geometry, self._project.tracks[self._track_index(track_id)].kind)

    def _grip_at(self, y: int):
        """The track whose lower edge is within RESIZE_GRIP pixels of ``y`` (dragging there resizes it), or None."""
        if not self._project or y < self.RULER_HEIGHT:
            return None
        tops, heights, _index, _total, _labels = self._layout()
        content_y = y - self.RULER_HEIGHT + self.verticalScrollBar().value()
        position = bisect_right(tops, content_y) - 1
        for index in (position, position - 1):
            if 0 <= index < len(tops) and abs(tops[index] + heights[index] - content_y) <= self.RESIZE_GRIP:
                return self._project.tracks[index]
        return None

    def _header_hit(self, point: QPoint):
        """What the pointer is over in the header column: (part, track, field). part is "grip" (a row's lower
        edge), "tab", "button" (field says which), "name" (the rest of the header), "master" or ""."""
        if not self._project or point.x() >= self.HEADER_WIDTH or point.y() < self.RULER_HEIGHT:
            return "", None, ""
        grip = self._grip_at(point.y())
        if grip is not None:
            return "grip", grip, ""
        track = self._track_at(point.y())
        if track is None:
            master = self.master_rect()
            inside = master is not None and master.top() <= point.y() < master.bottom()
            return ("master" if inside else ""), None, ""
        parts = self._header_rects(track.id)
        where = QPointF(point)
        for field, rect in parts["buttons"]:
            if rect.contains(where):
                return "button", track, field
        return ("tab" if parts["tab"].contains(where) else "name"), track, ""

    def _header_tip(self, point: QPoint) -> str:
        part, track, field = self._header_hit(point)
        if part == "grip":
            return "Drag up or down to change this row's height (40 to 160 px). Alt + mouse wheel changes every row."
        if part == "button":
            return next(tip for name, _glyph, tip in self.HEADER_BUTTONS[track.kind] if name == field)
        if part == "tab":
            if track.id == self._target:
                return f"{track.name} is the target track: Add to Timeline puts media here."
            return f"Click to make {track.name} the target track (Add to Timeline puts media there)."
        if part == "name":
            return (f"{track.name}: click to make it the target track, double-click to rename it. Right-click for "
                    "more, such as the row height.")
        if part == "master":
            return "Master: the volume of the whole sequence, after every track and bus."
        return ""

    def _start_resize(self, track, point: QPoint) -> None:
        top, height = self.row_geometry(track.id)
        self._resize = {"track_id": track.id, "start": height, "offset": point.y() - (top + height)}
        self.viewport().setCursor(Qt.CursorShape.SizeVerCursor)
        self.statusMessage.emit(f"Drag up or down to change the height of {track.name} (40 to 160 px). "
                                "Esc puts it back.")
        self.viewport().update()

    def _resize_to(self, y: int) -> None:
        resize = self._resize
        geometry = self.row_geometry(resize["track_id"])
        if geometry is None:
            self._resize = None
            return
        # Measured from the row's top as it is now, so the edge stays under the pointer.
        self._apply_heights({resize["track_id"]: self.clamp_height(y - resize["offset"] - geometry[0])})

    def _finish_resize(self) -> None:
        resize, self._resize = self._resize, None
        self.viewport().unsetCursor()
        self.viewport().update()
        height = self.track_height(resize["track_id"])
        if height != resize["start"] and self._track_index(resize["track_id"]) >= 0:
            name = self._project.track(resize["track_id"]).name
            self.heightsChanged.emit(self.track_heights())
            self.statusMessage.emit(f"{name} is now {height} px tall. Right-click a track name for Small, Medium "
                                    "or Large.")

    def _resize_all_by(self, change: int, anchor_y: int) -> None:
        """Alt + wheel: every row ``change`` px taller (or shorter); the row under the pointer stays put."""
        anchor = self._track_at(anchor_y)
        before = self.row_geometry(anchor.id)[0] if anchor is not None else None
        changes = {track.id: self.clamp_height(self.track_height(track.id) + change)
                   for track in self._project.tracks}
        if not self._apply_heights(changes):
            return
        if anchor is not None:
            after = self.row_geometry(anchor.id)[0]
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() + after - before)
        self.heightsChanged.emit(self.track_heights())

    # ----- the Master row
    def master_rect(self) -> QRectF | None:
        """The Master row under the last track (viewport coordinates, the whole width), or None without a
        project."""
        if not self._project:
            return None
        top = self.RULER_HEIGHT + self._layout()[3] - self.verticalScrollBar().value()
        return QRectF(0, top, self.viewport().width(), self.MASTER_HEIGHT)

    def set_master_gain(self, db) -> None:
        """Show the sequence's master volume in dB (kept inside -60..+12). No signal."""
        self.master_number.set_value(float(db))

    def master_gain(self) -> float:
        return self.master_number.value()

    def _master_committed(self, value: float) -> None:
        self.masterGainRequested.emit(float(value))

    def _place_master(self) -> None:
        """Keep the Master row's drag-number on its row as the rows scroll or change height."""
        number = self.master_number
        rect = self.master_rect()
        if rect is None:
            number.hide()
            return
        height = 24
        y = round(rect.top()) + (self.MASTER_HEIGHT - height) // 2
        number.setGeometry(54, y, self.HEADER_WIDTH - 58, height)
        number.setVisible(self.RULER_HEIGHT <= y < self.viewport().height())

    def _update_scrollbars(self) -> None:
        duration = self._project.duration_ms if self._project else 0
        visible_width = max(1, self.viewport().width() - self.HEADER_WIDTH)
        content_width = min(2_000_000_000, math.ceil((duration + 10_000) * self._zoom / 1_000))
        self.horizontalScrollBar().setRange(0, max(0, content_width - visible_width))
        self.horizontalScrollBar().setPageStep(visible_width)
        visible_height = max(1, self.viewport().height() - self.RULER_HEIGHT)
        content_height = self._layout()[3] + self.MASTER_HEIGHT if self._project else 0
        self.verticalScrollBar().setRange(0, max(0, content_height - visible_height))
        self.verticalScrollBar().setPageStep(visible_height)
        self._place_master()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_scrollbars()

    def scrollContentsBy(self, dx: int, dy: int) -> None:
        self._place_master()
        self.viewport().update()

    def _x_for_time(self, ms: int) -> float:
        return self.HEADER_WIDTH + ms * self._zoom / 1_000 - self.horizontalScrollBar().value()

    def _time_for_x(self, x: int) -> int:
        return max(
            0,
            round((x - self.HEADER_WIDTH + self.horizontalScrollBar().value()) * 1_000 / self._zoom),
        )

    def _track_index(self, track_id: str) -> int:
        return self._layout()[2].get(track_id, -1) if self._project else -1

    def _track_at(self, y: int):
        """The track whose row is at viewport height ``y``, or None (the ruler, the Master row, below it)."""
        if not self._project or y < self.RULER_HEIGHT:
            return None
        tops, _heights, _index, total, _labels = self._layout()
        content_y = y - self.RULER_HEIGHT + self.verticalScrollBar().value()
        if not 0 <= content_y < total:
            return None
        return self._project.tracks[bisect_right(tops, content_y) - 1]

    @staticmethod
    def _clip_inset(row_height: int) -> int:
        """The space above and below a clip in its row: 7 px in a Medium row, less in a short one."""
        return min(7, max(3, (row_height - 28) // 4))

    def _clip_rect(self, clip, *, start_ms=None, duration_ms=None, track_id=None) -> QRectF:
        start_ms = clip.start_ms if start_ms is None else start_ms
        duration_ms = clip.duration_ms if duration_ms is None else duration_ms
        track_id = clip.track_id if track_id is None else track_id
        geometry = self.row_geometry(track_id)
        if geometry is None:  # Not a track (a drag over empty space): one row above the first, as always.
            geometry = (self.RULER_HEIGHT - self.TRACK_HEIGHT - self.verticalScrollBar().value(), self.TRACK_HEIGHT)
        top, height = geometry
        inset = self._clip_inset(height)
        return QRectF(
            self._x_for_time(start_ms),
            top + inset,
            max(3.0, duration_ms * self._zoom / 1_000),
            height - 2 * inset,
        )

    def _clip_at(self, point: QPoint):
        if not self._project or point.x() < self.HEADER_WIDTH or point.y() < self.RULER_HEIGHT:
            return None
        for clip in reversed(self._project.clips):
            if self._clip_rect(clip).contains(point):
                return clip
        return None

    def _find_clip(self, clip_id):
        if self._project:
            return next((clip for clip in self._project.clips if clip.id == clip_id), None)
        return None

    def _find_source(self, source_id):
        if self._paint_sources is not None:  # While the layer is painted: one lookup table for every clip.
            return self._paint_sources.get(source_id)
        if self._project:
            return next((source for source in self._project.sources if source.id == source_id), None)
        return None

    def _scaled_thumbnail(self, source_id: str, picture: QPixmap, size: QSize) -> QPixmap:
        """The thumbnail scaled to cover a clip's head; kept per media file and size, so a repaint does not scale
        the same picture again for each clip."""
        key = (source_id, size.width(), size.height())
        kept = self._thumbnail_sizes.get(key)
        if kept is None or kept[0] is not picture:
            if len(self._thumbnail_sizes) > 512:
                self._thumbnail_sizes.clear()
            kept = (picture, picture.scaled(size, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                            Qt.TransformationMode.SmoothTransformation))
            self._thumbnail_sizes[key] = kept
        return kept[1]

    @staticmethod
    def _source_duration(source) -> int:
        selected_in = getattr(source, "source_in_ms", 0)
        selected_out = getattr(source, "source_out_ms", None)
        if getattr(source, "is_still", source.media_type == "Image") and selected_out is None and not selected_in:
            return 5000
        return (selected_out or source.duration_ms) - selected_in

    def _placement_error(self, source, track_id: str, start: int, duration: int,
                         excluded_id="") -> str:
        excluded = {excluded_id} if isinstance(excluded_id, str) else set(excluded_id)
        if not self._project:
            return "Open a project before dropping media."
        track = next((track for track in self._project.tracks if track.id == track_id), None)
        if track is None:
            return "Drop onto a compatible timeline track."
        if track.locked:
            return f"{track.name} is locked. Unlock the track before editing."
        if source is None:
            return "This media is not available in the current project."
        video = getattr(source, "has_video", source.media_type in ("Video", "Image", "Graphic"))
        audio = getattr(source, "has_audio", source.media_type in ("Video", "Audio"))
        if (track.kind == "Video" and not video) or (track.kind == "Audio" and not audio):
            return f"{source.name} is not compatible with {track.name} ({track.kind})."
        if start < 0 or duration <= 0 or start + duration > 604_800_000:
            return "The proposed clip range is outside the supported timeline."
        if any(
            other.id not in excluded and other.track_id == track_id
            and start < other.end_ms and other.start_ms < start + duration
            for other in self._project.clips
        ):
            return f"The proposed range overlaps another clip on {track.name}. Choose free space."
        return ""

    def _moving_ids(self, drag: _Drag) -> set[str]:
        return {drag.clip_id, *(clip_id for clip_id, _start, _track in drag.others)}

    def _other_targets(self, drag: _Drag):
        """Where the rest of a multi-selection lands: same delta as the primary, own tracks."""
        delta = drag.target_start_ms - drag.start_ms
        return [(clip_id, start_ms + delta, track_id) for clip_id, start_ms, track_id in drag.others]

    def _validate_drag(self, drag: _Drag) -> None:
        clip = self._find_clip(drag.clip_id)
        if clip is None:
            drag.valid, drag.message = False, "The clip is no longer in this project."
            return
        source = self._find_source(clip.source_id)
        duration = drag.target_out_ms - drag.target_in_ms
        moving = self._moving_ids(drag)
        error = self._placement_error(source, drag.target_track_id, drag.target_start_ms, duration, moving)
        if not error and source:
            if drag.target_in_ms < 0 or (
                source.media_type not in ("Image", "Graphic") and drag.target_out_ms > source.duration_ms
            ):
                error = "The trim extends beyond the source file."
        if not error:
            for other_id, other_start, other_track in self._other_targets(drag):
                other = self._find_clip(other_id)
                if other is None:
                    continue
                if other_start < 0:
                    error = "A selected clip would start before the beginning of the timeline."
                    break
                error = self._placement_error(self._find_source(other.source_id), other_track, other_start,
                                              other.duration_ms, moving)
                if error:
                    break
        drag.valid = not error
        if error:
            drag.message = error
        else:
            track = self._project.track(drag.target_track_id)
            operation = {"move": "Move", "left": "Trim In", "right": "Trim Out"}[drag.mode]
            if drag.others:
                operation = f"Move {len(drag.others) + 1} clips"
            snap = f" | Snapped: {_time_label(self._snap_guide, precise=True)}" if self._snap_guide is not None else ""
            drag.message = (
                f"{operation} -> {track.name} | Start {_time_label(drag.target_start_ms, precise=True)}"
                f" | Duration {duration / 1000:.3f} s{snap} | Esc cancels"
            )
        self.statusMessage.emit(drag.message)

    def _auto_scroll(self, point: QPoint) -> None:
        if point.x() > self.viewport().width() - 20:
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() + 16)
        elif point.x() < self.HEADER_WIDTH + 15:
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - 16)
        if point.y() > self.viewport().height() - 15:
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() + 8)
        elif point.y() < self.RULER_HEIGHT + 10:
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - 8)

    def _drop_for_point(self, source_ids: list[str], point: QPoint) -> _Drop:
        sources = [self._find_source(source_id) for source_id in source_ids]
        durations = [self._source_duration(source) if source else 0 for source in sources]
        track = self._track_at(point.y())
        track_id = track.id if track else ""
        start = self._quantize(self._time_for_x(point.x()))
        self._snap_guide = None
        start = self._snap(start, sum(durations), "")
        error = "Drop onto a track, to the right of the track labels." if point.x() < self.HEADER_WIDTH else ""
        cursor = start
        for source, duration in zip(sources, durations):
            error = error or self._placement_error(source, track_id, cursor, duration)
            cursor += duration
        if error:
            message = error
        else:
            snap = f" | Snapped: {_time_label(self._snap_guide, precise=True)}" if self._snap_guide is not None else ""
            message = (
                f"Drop {len(source_ids)} clip{'s' if len(source_ids) != 1 else ''} -> {track.name}"
                f" | Start {_time_label(start, precise=True)} | Duration {sum(durations) / 1000:.3f} s"
                f"{snap} | Esc cancels"
            )
        return _Drop(source_ids, start, track_id, durations, not error, message)

    # -- the clip layer picture (audit 14 Nov, item 7) ------------------------------------------------------------
    # Everything but the playhead (and the header line and focus frame drawn over it) is kept as one picture of the
    # view. A playhead move repaints only two thin strips (where the line was and where it is) from that picture;
    # any other repaint - an edit, zoom, scroll, selection, size, drag, waveform or thumbnail - draws it again.
    LAYER_CACHE = True   # False: paint everything on every repaint (the old way; tests compare the two)
    PLAYHEAD_STRIP = 10  # px either side of the playhead line a playhead move repaints (the handle is 7 px wide)

    def _layer_key(self, bounds: QRect, ratio: float) -> tuple:
        """What the layer picture shows besides the project's content: when one of these changed without a full
        repaint, a strip repaint draws the picture again too."""
        project = self._project
        return (bounds.size().toTuple(), ratio, self.horizontalScrollBar().value(), self.verticalScrollBar().value(),
                self._zoom, id(project), len(project.clips) if project is not None else 0,
                getattr(project, "sequence_name", None), tuple(self.selected_ids), self.selected_gap,
                tuple(self.view.values()), self._target, self.tool, len(self.thumbnails), len(self.waveforms),
                id(getattr(self, "_changes", None)), id(getattr(self, "_confidence", None)), self._layout_revision,
                id(self._drag), id(self._drop), self._snap_guide, self._resize is not None, self._marquee is not None)

    def _update_playhead(self) -> None:
        """Ask for a repaint of the strips around the playhead's old line and its new one only."""
        viewport = self.viewport()
        new_x = round(self._x_for_time(self._playhead))
        old_x = self._painted_playhead_x
        for x in {new_x, new_x if old_x is None else old_x}:
            strip = QRect(x - self.PLAYHEAD_STRIP, 0, 2 * self.PLAYHEAD_STRIP + 1,
                          viewport.height()).intersected(viewport.rect())
            if not strip.isEmpty():
                self._strips = self._strips.united(strip)
                viewport.update(strip)

    def layer_builds(self) -> int:
        """How many times the layer picture was drawn again (tests: a playhead move must not draw it)."""
        return self._layer_builds

    def _draw_layer(self, painter: QPainter, region: QRegion, bounds: QRect) -> None:
        """Copy the layer picture to the painter, drawing it again first unless only playhead strips are repainted
        and nothing it shows has changed."""
        strips, self._strips = self._strips, QRegion()
        allowed = QRegion()
        for strip in strips:  # A pixel of slack: a scaled screen (125 %, 150 %) may round the asked-for rectangles.
            allowed = allowed.united(strip.adjusted(-2, -2, 2, 2))
        ratio = self.viewport().devicePixelRatioF()
        key = self._layer_key(bounds, ratio)
        layer = self._layer
        if layer is None or key != self._layer_drawn_key or not region.subtracted(allowed).isEmpty():
            size = QSize(math.ceil(bounds.width() * ratio), math.ceil(bounds.height() * ratio))
            if layer is None or layer.size() != size:
                layer = QPixmap(size)
            layer.setDevicePixelRatio(ratio)
            layer.fill(theme_color("surface.base"))  # Also the last part-pixel a scaled screen may leave.
            layer_painter = QPainter(layer)
            layer_painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            # As a painter on the widget starts (QPainter::begin on a widget): its font and its foreground pen.
            layer_painter.setFont(self.viewport().font())
            layer_painter.setPen(QPen(self.viewport().palette().brush(self.viewport().foregroundRole()), 1))
            self._paint_layer(layer_painter, bounds)
            layer_painter.end()
            self._layer = layer
            self._layer_drawn_key = key
            # The objects whose id() is in the key stay alive with it, so no new object can take an old id.
            self._layer_refs = (self._project, getattr(self, "_changes", None), getattr(self, "_confidence", None),
                                self._drag, self._drop)
            self._layer_builds += 1
        painter.drawPixmap(0, 0, layer)

    def paintEvent(self, event) -> None:
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        bounds = self.viewport().rect()
        if self.LAYER_CACHE:
            self._draw_layer(painter, event.region(), bounds)
        else:
            self._paint_layer(painter, bounds)
        self._paint_playhead(painter, bounds)

    def _paint_layer(self, painter: QPainter, bounds: QRect) -> None:
        """Everything the view shows under the playhead: rows, headers, ruler, markers, clips, overlays, drags."""
        painter.fillRect(bounds, theme_color("surface.base"))
        painter.fillRect(QRect(0, 0, bounds.width(), self.RULER_HEIGHT), theme_color("surface.panel"))
        painter.setPen(theme_color("text.secondary"))
        painter.drawText(
            QRect(10, 0, self.HEADER_WIDTH - 14, self.RULER_HEIGHT),
            Qt.AlignmentFlag.AlignVCenter,
            "Time / Track",
        )

        if self._project:
            tops, heights, _index, total, labels = self._layout()
            scroll = self.verticalScrollBar().value()
            below_ruler = QRect(0, self.RULER_HEIGHT, bounds.width(), max(0, bounds.height() - self.RULER_HEIGHT))
            proposed = self._drop or (self._drag if self._drag and self._drag.moved else None)
            proposed_track = (proposed.track_id if isinstance(proposed, _Drop)
                              else proposed.target_track_id if proposed else "")
            for index, track in enumerate(self._project.tracks):
                y, height = self.RULER_HEIGHT + tops[index] - scroll, heights[index]
                if y + height <= self.RULER_HEIGHT or y >= bounds.height():
                    continue
                track_bounds = QRect(0, y, bounds.width(), height).intersected(below_ruler)
                painter.fillRect(track_bounds, theme_color("timeline.row_alt" if index % 2 else "timeline.row"))
                if proposed and proposed_track == track.id:
                    painter.fillRect(track_bounds,
                                     theme_color("drop.valid_row" if proposed.valid else "drop.invalid_row", 65))
                painter.setPen(theme_color("line.subtle"))
                painter.drawLine(0, y + height, bounds.width(), y + height)
                self._paint_header(painter, track, y, height, labels[track.id], below_ruler)
            self._paint_master_row(painter, self.RULER_HEIGHT + total - scroll, bounds, below_ruler)

        painter.save()
        painter.setClipRect(QRect(self.HEADER_WIDTH, 0, max(0, bounds.width() - self.HEADER_WIDTH), bounds.height()))
        self._paint_ruler(painter, bounds)
        start = getattr(self._project, "timeline_in_ms", 0)
        end = getattr(self._project, "timeline_out_ms", None)
        if end is not None:
            left, right = self._x_for_time(start), self._x_for_time(end)
            painter.save()
            painter.setClipRect(QRect(self.HEADER_WIDTH, 0, max(0, bounds.width()-self.HEADER_WIDTH), bounds.height()))
            painter.fillRect(QRectF(left, 0, max(1, right-left), self.RULER_HEIGHT), theme_color("range.ruler", 60))
            painter.setPen(QPen(theme_color("accent.line"), 1))
            for x, label in ((left, "I"), (right, "O")):
                painter.drawLine(QPointF(x, 0), QPointF(x, bounds.height()))
                painter.drawText(QPointF(x+3, 12), label)
            painter.restore()
        if self._project:
            for marker in (getattr(self._project, "markers", ()) if self.view["markers"] else ()):
                self._paint_marker(painter, marker, bounds)
            name, spans = getattr(self, "_confidence", ("", []))
            if spans and name == getattr(self._project, "sequence_name", None):
                for start, end, confidence, _text in spans:
                    left = self._x_for_time(start)
                    right = max(self._x_for_time(end), left + 3)
                    colour = theme_color("state.ok" if confidence >= 0.8 else "state.warning" if confidence >= 0.5
                                         else "state.danger")
                    painter.fillRect(QRectF(left, self.RULER_HEIGHT - 5, right - left, 4), colour)
            self._paint_sources = {source.id: source for source in reversed(self._project.sources)}  # First wins.
            try:
                self._paint_clips(painter, bounds)
            finally:
                self._paint_sources = None
            if self.view["ai_changes"]:
                self._paint_changes(painter, bounds)
            if self.selected_gap is not None and self._track_index(self.selected_gap[0]) >= 0:
                track_id, start, end = self.selected_gap
                gap = self._clip_rect(None, start_ms=start, duration_ms=end - start, track_id=track_id)
                painter.setBrush(theme_color("gap.fill", 55))
                painter.setPen(QPen(theme_color("accent.line"), 1, Qt.PenStyle.DashLine))
                painter.drawRoundedRect(gap, 4, 4)
            if not self._project.clips:
                painter.setPen(theme_color("text.muted"))
                painter.drawText(
                    QRect(self.HEADER_WIDTH + 16, self.RULER_HEIGHT + 18, max(0, bounds.width() - self.HEADER_WIDTH - 24), 44),
                    Qt.TextFlag.TextWordWrap,
                    "Add media to a track to begin editing.",
                )
            if self._drag and self._drag.moved:
                clip = self._find_clip(self._drag.clip_id)
                if clip:
                    ghost = self._clip_rect(
                        clip,
                        start_ms=self._drag.target_start_ms,
                        duration_ms=self._drag.target_out_ms - self._drag.target_in_ms,
                        track_id=self._drag.target_track_id,
                    )
                    painter.setBrush(self._drop_fill(self._drag.valid))
                    painter.setPen(self._drop_pen(self._drag.valid))
                    painter.drawRoundedRect(ghost, 4, 4)
                    painter.drawText(ghost.adjusted(8, 6, -6, -4), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                                     self._drag.message.split(" | ")[0])
            if self._drop and self._drop.track_id:
                cursor = self._drop.start_ms
                for source_id, duration in zip(self._drop.source_ids, self._drop.durations):
                    rect = self._clip_rect(None, start_ms=cursor, duration_ms=duration, track_id=self._drop.track_id)
                    painter.setBrush(self._drop_fill(self._drop.valid, 10))
                    painter.setPen(self._drop_pen(self._drop.valid))
                    painter.drawRoundedRect(rect, 4, 4)
                    source = self._find_source(source_id)
                    painter.drawText(rect.adjusted(8, 6, -6, -4), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                                     source.name if source else "Unavailable media")
                    cursor += duration

        if self._drag and self._drag.moved and self._drag.others:
            # The rest of a multi-selection follows the dragged clip.
            for other_id, other_start, other_track in self._other_targets(self._drag):
                other = self._find_clip(other_id)
                if other is None:
                    continue
                ghost = self._clip_rect(other, start_ms=other_start, track_id=other_track)
                painter.setBrush(self._drop_fill(self._drag.valid))
                painter.setPen(self._drop_pen(self._drag.valid))
                painter.drawRoundedRect(ghost, 4, 4)
        if self._marquee is not None and self._marquee["active"]:
            band = QRect(self._marquee["press"], self._marquee["current"]).normalized()
            painter.setPen(QPen(theme_color("accent.line"), 1, Qt.PenStyle.DashLine))
            painter.setBrush(theme_color("accent.line", 40))
            painter.drawRect(band)

        if self._snap_guide is not None and (self._drop or self._drag):
            snap_x = round(self._x_for_time(self._snap_guide))
            painter.setPen(QPen(theme_color("snap"), 2, Qt.PenStyle.DashLine))
            painter.drawLine(snap_x, 0, snap_x, bounds.height())
        painter.restore()

    def _paint_playhead(self, painter: QPainter, bounds: QRect) -> None:
        """The playhead over the layer, then the header column's edge and the focus frame over everything."""
        painter.save()
        painter.setClipRect(QRect(self.HEADER_WIDTH, 0, max(0, bounds.width() - self.HEADER_WIDTH), bounds.height()))
        x = round(self._x_for_time(self._playhead))
        self._painted_playhead_x = x
        painter.setPen(QPen(theme_color("playhead"), 2))
        painter.drawLine(x, 0, x, bounds.height())
        painter.setBrush(theme_color("playhead"))
        # A wide grab handle in the ruler (drag it, or anywhere in the ruler, to scrub).
        painter.drawPolygon(QPolygon([QPoint(x - 7, 0), QPoint(x + 7, 0), QPoint(x + 7, 10),
                                      QPoint(x, 17), QPoint(x - 7, 10)]))
        painter.restore()
        painter.setPen(theme_color("line.default"))
        painter.drawLine(self.HEADER_WIDTH, 0, self.HEADER_WIDTH, bounds.height())
        if self.hasFocus():
            painter.setPen(QPen(theme_color("accent.line"), 2))
            painter.drawRect(bounds.adjusted(1, 1, -2, -2))

    @staticmethod
    def _drop_pen(valid: bool) -> QPen:
        """The dashed outline of a place a clip is dragged to: one colour where it may go, another where not."""
        return QPen(theme_color("drop.valid" if valid else "drop.invalid"), 2, Qt.PenStyle.DashLine)

    @staticmethod
    def _drop_fill(valid: bool, stronger: int = 0) -> QColor:
        """The see-through fill of that place (media dropped from the bin is drawn a little stronger than a clip
        being moved)."""
        return theme_color("drop.valid_fill" if valid else "drop.invalid_fill", (45 if valid else 55) + stronger)

    def _paint_header(self, painter: QPainter, track, top: int, height: int, label: str, area: QRect) -> None:
        """One track's header: the target tab, the name (with "picture" / "sound" when there is room) and the
        buttons; the lit tab marks the target track."""
        painter.save()
        painter.setClipRect(QRect(0, area.top(), self.HEADER_WIDTH, area.height()))
        target = track.id == self._target
        painter.fillRect(QRect(0, top, self.HEADER_WIDTH, height),
                         theme_color("timeline.header_target" if target else "timeline.header"))
        parts = self._header_layout(top, height, track.kind)
        font = painter.font()
        small = painter.font()
        small.setPointSize(max(7, small.pointSize() - 1))
        small.setBold(True)
        tab = parts["tab"]
        painter.setPen(QPen(theme_color("accent.line" if target else "line.strong"), 1))
        painter.setBrush(QColor(self.TARGET_TAB_COLOR if target else self.TAB_COLOR))
        painter.drawRoundedRect(tab, 3, 3)
        painter.setFont(small)
        painter.setPen(theme_color("text.on_bright" if target else "text.muted"))
        painter.drawText(tab, Qt.AlignmentFlag.AlignCenter, label)
        painter.setFont(font)
        name_rect = parts["name"]
        metrics = painter.fontMetrics()
        hint = "picture" if track.kind == "Video" else "sound"
        room = name_rect.width() - metrics.horizontalAdvance(track.name) - metrics.horizontalAdvance(hint) - 8
        painter.setPen(theme_color("text.primary"))
        painter.drawText(name_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         metrics.elidedText(track.name, Qt.TextElideMode.ElideRight, int(name_rect.width())))
        if room >= 0:
            painter.setPen(theme_color("text.faint"))
            painter.drawText(name_rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, hint)
        painter.setFont(small)
        glyphs = {field: glyph for field, glyph, _tip in self.HEADER_BUTTONS.get(track.kind, ())}
        for field, rect in parts["buttons"]:
            active = bool(getattr(track, field, False))
            lit = theme_color("toggle.locked" if field == "locked" else "accent")
            painter.setPen(QPen(lit if active else theme_color("line.strong"), 1))
            painter.setBrush(lit if active else theme_color("surface.raised"))
            painter.drawRoundedRect(rect, 3, 3)
            ink = theme_color("text.on_bright" if active else "text.secondary")
            if glyphs[field] == "lock":
                self._draw_lock(painter, rect, active, ink)
            elif glyphs[field] == "eye":
                self._draw_eye(painter, rect, active, ink)
            else:
                painter.setPen(ink)
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, glyphs[field])
        if self._resize is not None and self._resize["track_id"] == track.id:
            painter.setPen(QPen(QColor(self.TARGET_TAB_COLOR), 2))
            painter.drawLine(0, top + height - 1, self.HEADER_WIDTH, top + height - 1)
        painter.restore()

    @staticmethod
    def _draw_lock(painter: QPainter, rect: QRectF, locked: bool, ink: QColor) -> None:
        """A padlock: the shackle shut when the track is locked, lifted open when it is not."""
        centre = rect.center()
        body = QRectF(centre.x() - 5, centre.y() - 0.5, 10, 6.5)
        lift = 0 if locked else 1.5
        shackle = QPainterPath()
        shackle.moveTo(centre.x() - 3, body.top())
        shackle.lineTo(centre.x() - 3, body.top() - 2.5 - lift)
        shackle.arcTo(QRectF(centre.x() - 3, body.top() - 6 - lift, 6, 7), 180, -180)
        shackle.lineTo(centre.x() + 3, body.top() if locked else body.top() - 2.5 - lift)
        painter.setPen(QPen(ink, 1.4))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(shackle)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ink)
        painter.drawRoundedRect(body, 1.5, 1.5)

    @staticmethod
    def _draw_eye(painter: QPainter, rect: QRectF, hidden: bool, ink: QColor) -> None:
        """An eye; crossed out when the track's picture is hidden."""
        centre = rect.center()
        outline = QPainterPath()
        outline.moveTo(centre.x() - 7, centre.y())
        outline.quadTo(centre.x(), centre.y() - 7, centre.x() + 7, centre.y())
        outline.quadTo(centre.x(), centre.y() + 7, centre.x() - 7, centre.y())
        painter.setPen(QPen(ink, 1.3))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(outline)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ink)
        painter.drawEllipse(centre, 2.2, 2.2)
        if hidden:
            painter.setPen(QPen(ink, 1.6))
            painter.drawLine(QPointF(centre.x() - 6, centre.y() + 5), QPointF(centre.x() + 6, centre.y() - 5))

    def _paint_master_row(self, painter: QPainter, top: int, bounds: QRect, area: QRect) -> None:
        """The Master row under the last track: its name in the header (the volume is the drag-number on it)."""
        if top >= bounds.height() or top + self.MASTER_HEIGHT <= self.RULER_HEIGHT:
            return
        painter.save()
        painter.setClipRect(area)
        painter.fillRect(QRect(0, top, bounds.width(), self.MASTER_HEIGHT), theme_color("surface.master"))
        painter.fillRect(QRect(0, top, self.HEADER_WIDTH, self.MASTER_HEIGHT), theme_color("surface.master_header"))
        painter.setPen(theme_color("line.subtle"))
        painter.drawLine(0, top + self.MASTER_HEIGHT, bounds.width(), top + self.MASTER_HEIGHT)
        painter.setPen(theme_color("text.secondary"))
        painter.drawText(QRect(8, top, 46, self.MASTER_HEIGHT), Qt.AlignmentFlag.AlignVCenter, "Master")
        painter.restore()

    @staticmethod
    def marker_token(marker) -> str:
        """The theme token of a marker's colour ("marker.red"); an unknown colour is drawn as the default one."""
        token = f"marker.{getattr(marker, 'color', 'purple')}"
        return token if token in TOKENS else "marker.purple"

    MARKER_GRAB = 6  # px either side of a marker's flag that a double-click or a tooltip still finds it.

    def _paint_marker(self, painter: QPainter, marker, bounds: QRect) -> None:
        """A marker in its colour (row 25): a flag at the top of the ruler and a dashed line down the tracks; a range
        is also a see-through band over the ruler from its start to its end, with a solid edge along the bottom."""
        token = self.marker_token(marker)
        colour = theme_color(token)
        x = round(self._x_for_time(marker.position_ms))
        painter.save()
        length = getattr(marker, "duration_ms", 0)
        if length > 0:
            right = max(round(self._x_for_time(marker.position_ms + length)), x + 2)
            painter.fillRect(QRect(x, 0, right - x, self.RULER_HEIGHT), theme_color(token, 60))
            painter.fillRect(QRect(x, self.RULER_HEIGHT - 3, right - x, 3), colour)
            painter.setPen(QPen(colour, 1))
            painter.drawLine(right, 0, right, self.RULER_HEIGHT)
        painter.setPen(QPen(colour, 1, Qt.PenStyle.DashLine))
        painter.drawLine(x, self.RULER_HEIGHT, x, bounds.height())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(colour)
        painter.drawPolygon(QPolygon([QPoint(x - 5, 0), QPoint(x + 5, 0), QPoint(x + 5, 7), QPoint(x, 12),
                                      QPoint(x - 5, 7)]))
        painter.setPen(theme_color("marker.label"))
        painter.drawText(x + 7, self.RULER_HEIGHT - 5, marker.name[:30])
        painter.restore()

    def marker_at(self, point: QPoint):
        """The marker under a point of the ruler: its flag (nearest first), else a range the point lies in; or None."""
        if (not self._project or not self.view["markers"] or not 0 <= point.y() < self.RULER_HEIGHT
                or point.x() < self.HEADER_WIDTH):
            return None
        markers = list(getattr(self._project, "markers", ()))
        flags = [(abs(point.x() - self._x_for_time(marker.position_ms)), index) for index, marker in enumerate(markers)]
        near = [hit for hit in flags if hit[0] <= self.MARKER_GRAB]
        if near:
            return markers[min(near)[1]]
        inside = [marker for marker in markers if getattr(marker, "duration_ms", 0) > 0
                  and self._x_for_time(marker.position_ms) <= point.x()
                  <= self._x_for_time(marker.position_ms + marker.duration_ms)]
        return min(inside, key=lambda marker: marker.duration_ms, default=None)  # The shortest: the innermost.

    def _marker_tip(self, marker) -> str:
        length = getattr(marker, "duration_ms", 0)
        when = (f"{_time_label(marker.position_ms, precise=True)} - "
                f"{_time_label(marker.position_ms + length, precise=True)}" if length
                else _time_label(marker.position_ms, precise=True))
        comment = f"\n{marker.comment}" if getattr(marker, "comment", "") else ""
        return f"Marker: {marker.name} ({getattr(marker, 'color', 'purple')})\n{when}{comment}\nDouble-click to edit."

    def _paint_ruler(self, painter: QPainter, bounds: QRect) -> None:
        steps = (100, 200, 500, 1_000, 2_000, 5_000, 10_000, 15_000, 30_000, 60_000, 120_000, 300_000, 600_000)
        step = next((value for value in steps if value * self._zoom / 1_000 >= 75), steps[-1])
        left_ms = self._time_for_x(self.HEADER_WIDTH)
        right_ms = self._time_for_x(bounds.width())
        first = (left_ms // step) * step
        for time_ms in range(first, right_ms + step, step):
            x = round(self._x_for_time(time_ms))
            painter.setPen(theme_color("line.subtle"))
            painter.drawLine(x, self.RULER_HEIGHT, x, bounds.height())
            painter.setPen(theme_color("text.secondary"))
            painter.drawLine(x, self.RULER_HEIGHT - 6, x, self.RULER_HEIGHT)
            painter.drawText(x + 4, 18, self.ruler_label(time_ms, step))

    def ruler_label(self, time_ms: int, step_ms: int) -> str:
        """A ruler mark: minutes and seconds; zoomed in closer than a second it also counts frames (MM:SS:FF), as
        the timecode fields do - unless Preferences > Time display is Seconds (then tenths: 00:02.5)."""
        from timecode import format_tc, time_display
        if step_ms < 1_000 and self._project is not None and time_display() == "timecode":
            text = format_tc(max(0, int(time_ms)), self._project.fps)
            return text[3:] if text.startswith("00:") else text
        return _time_label(time_ms)

    def _paint_clips(self, painter: QPainter, bounds: QRect) -> None:
        """Every clip in the project's order; a clip left or right of the view is skipped with the same test
        _paint_clip makes, before its rectangle and media are looked up."""
        zoom, scroll, header = self._zoom, self.horizontalScrollBar().value(), self.HEADER_WIDTH
        right_limit = bounds.width()
        for clip in self._project.clips:
            x = header + clip.start_ms * zoom / 1_000 - scroll  # Exactly as _x_for_time and _clip_rect work it out.
            if x > right_limit or x + max(3.0, clip.duration_ms * zoom / 1_000) < header:
                continue
            self._paint_clip(painter, clip, bounds)

    def _paint_clip(self, painter: QPainter, clip, bounds: QRect) -> None:
        rect = self._clip_rect(clip)
        if rect.right() < self.HEADER_WIDTH or rect.left() > bounds.width() or rect.bottom() < self.RULER_HEIGHT or rect.top() > bounds.height():
            return
        source = self._project.source(clip.source_id)
        track = self._project.track(clip.track_id)
        missing = source.id in self._missing_sources
        color = theme_color("clip.missing" if missing else "clip.graphic" if source.media_type == "Graphic"
                            else "clip.audio" if track.kind == "Audio" else "clip.video")
        if not missing and getattr(source, "label", ""):
            from project import MEDIA_LABELS
            color = QColor(MEDIA_LABELS[source.label]).darker(135)
        if track.muted or track.hidden or not getattr(clip, "enabled", True):
            color = color.darker(145 if getattr(clip, "enabled", True) else 220)
        painter.setBrush(color)
        selected = clip.id in self.selected_ids
        painter.setPen(QPen(theme_color("clip.selected" if selected else "clip.outline"), 2 if selected else 1))
        painter.drawRoundedRect(rect, 4, 4)
        thumb = self.thumbnail_rect(clip, rect) if source.media_type in ("Video", "Image") and not missing else None
        if thumb is not None:
            picture = self.thumbnails[clip.source_id]
            painter.save()
            painter.setClipRect(thumb)
            scaled = self._scaled_thumbnail(clip.source_id, picture, thumb.size().toSize())
            painter.drawPixmap(round(thumb.center().x() - scaled.width() / 2),
                               round(thumb.center().y() - scaled.height() / 2), scaled)
            painter.restore()
        peaks = (self.waveforms.get(clip.source_id) if self.view["waveforms"] and getattr(source, "has_audio", False)
                 and not getattr(track, "muted", False) else None)
        if peaks:
            self._paint_waveform(painter, clip, rect, bounds, peaks)
        keys = getattr(clip, "volume_keys", None)
        if keys and getattr(source, "has_audio", False) and self.view["volume_keys"]:
            self._paint_volume_keys(painter, clip, rect, keys)
        fx = self.fx_badge_rect(clip, rect, self._find_source(clip.source_id))
        if fx is not None:
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme_color("accent"))
            painter.drawRoundedRect(fx, 3, 3)
            font = painter.font()
            font.setBold(True)
            font.setPixelSize(10)
            painter.setFont(font)
            painter.setPen(theme_color("text.on_accent"))
            painter.drawText(fx, Qt.AlignmentFlag.AlignCenter, "fx")
            painter.restore()
        badge = self.sound_badge_rect(clip, rect, self._find_source(clip.source_id))
        text_area = rect.adjusted(8, 2, -6, -2)
        # A clip too narrow for any letter (zoomed out far) skips the text: its clip area is empty.
        names = self.view["names"] and text_area.width() > 0 and text_area.height() > 0
        painter.save()
        painter.setClipRect(text_area)
        painter.setPen(theme_color("text.primary"))
        label = (("Off · " if not getattr(clip, "enabled", True) else "")
                 + ("Missing: " if missing else "GFX · " if source.media_type == "Graphic" else "")
                 + (getattr(clip, "label", "") or source.name))
        reserved = (badge.width() + 3 if badge is not None else 0) + (fx.width() + 3 if fx is not None else 0)
        indent = round(thumb.width()) + 6 if thumb is not None else 0
        text_rect = rect.adjusted(10 + indent, 5, -8 - reserved, -rect.height() + 23)
        if names:
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter, label)
        if rect.height() >= 44 and names:  # A short row has room for the name only.
            painter.setPen(theme_color("text.secondary"))
            speed = getattr(clip, "speed", 1.0)
            # Under the name: at Medium this is the space left below it; a taller clip keeps it there.
            info = QRectF(rect.left() + 10 + indent, rect.top() + 26, rect.width() - 18 - indent,
                          min(24.0, rect.height() - 30))
            painter.drawText(info, Qt.AlignmentFlag.AlignVCenter,
                             f"{_time_label(clip.in_ms, precise=True)}  |  {clip.duration_ms / 1_000:.2f}s"
                             + (f"  |  {speed:.0%}" if speed != 1.0 else ""))
        painter.restore()
        if badge is not None:
            self._paint_sound_badge(painter, badge, getattr(source, "sound_type", ""))
        if not track.locked and rect.width() >= 12:
            painter.setPen(QPen(theme_color("clip.trim_selected" if selected else "clip.trim"), 3 if selected else 2))
            inner = 14 if rect.height() >= 40 else 6
            top, bottom = round(rect.top() + inner), round(rect.bottom() - inner)
            painter.drawLine(round(rect.left() + 4), top, round(rect.left() + 4), bottom)
            painter.drawLine(round(rect.right() - 4), top, round(rect.right() - 4), bottom)

    # The kind of sound of a clip's media (Source.sound_type, set in the Sound panel): a letter on the clip.
    SOUND_BADGES = {"dialogue": ("D", TOKENS["sound.dialogue"], "Dialogue"),
                    "music": ("M", TOKENS["sound.music"], "Music"),
                    "effects": ("E", TOKENS["sound.effects"], "Effects"),
                    "ambience": ("A", TOKENS["sound.ambience"], "Ambience")}
    SOUND_BADGE_SIZE = 14

    def sound_badge_rect(self, clip, rect: QRectF | None = None, source=None) -> QRectF | None:
        """Where the clip's D / M / E / A badge is drawn (top right, left of the trim handle), or None when its
        media has no kind of sound or the clip is too narrow for it."""
        source = self._find_source(clip.source_id) if source is None else source
        if source is None or getattr(source, "sound_type", "") not in self.SOUND_BADGES:
            return None
        rect = self._clip_rect(clip) if rect is None else rect
        size = self.SOUND_BADGE_SIZE
        if rect.width() < size + 40 or rect.height() < size + 6:
            return None
        return QRectF(rect.right() - 9 - size, rect.top() + 4, size, size)

    def _paint_sound_badge(self, painter: QPainter, badge: QRectF, kind: str) -> None:
        letter, color, _name = self.SOUND_BADGES[kind]
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(badge, 3, 3)
        font = painter.font()
        font.setBold(True)
        font.setPixelSize(10)
        painter.setFont(font)
        painter.setPen(theme_color("text.on_bright"))
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, letter)
        painter.restore()

    VOLUME_KEY_COLOR = TOKENS["keyframe.volume"]

    def waveform_pyramid(self, source_id: str):
        """The min / max pyramid of a source's waveform (waveforms.Pyramid): the one its Peaks carry, else one
        built once from plain peak bytes (kept while the same bytes are shown)."""
        peaks = self.waveforms.get(source_id)
        if not peaks:
            return None
        pyramid = getattr(peaks, "pyramid", None)
        if pyramid is None:
            cached = self._waveform_pyramids.get(source_id)
            if cached is None or cached[0] is not peaks:
                from waveforms import Pyramid
                cached = (peaks, Pyramid.from_peaks(peaks))
                self._waveform_pyramids[source_id] = cached
            pyramid = cached[1]
        return pyramid

    def waveform_columns(self, clip, rect, first: float, count: int):
        """(x positions, tops, bottoms) of the waveform lines of ``count`` pixels from x = ``first`` (plan v2 B4):
        each pixel's min / max over the source time it covers, read from the pyramid level for the zoom (a few
        bins a pixel at any zoom; a peak is never skipped), scaled by the clip's gain and volume keys."""
        import numpy as np
        pyramid = self.waveform_pyramid(clip.source_id)
        area = rect.adjusted(3, rect.height() * .45, -3, -3)
        middle, half = area.center().y(), area.height() / 2
        if pyramid is None or count <= 0:
            return np.zeros(0), np.zeros(0), np.zeros(0)
        per_pixel_ms = 1000 / max(self._zoom, 1e-6)
        speed = float(getattr(clip, "speed", 1.0) or 1.0)
        local = (first - rect.left() + np.arange(count) * 1.0) * per_pixel_ms  # Clip-local timeline ms.
        mins, maxs, valid = pyramid.columns(clip.in_ms + local[0] * speed, per_pixel_ms * speed, count)
        gain_db = np.full(count, float(getattr(clip, "audio_gain_db", 0.0) or 0.0))
        keys = getattr(clip, "volume_keys", None)
        if keys:  # Piecewise linear in dB on the clip clock, held before the first and after the last key.
            times = [clock_ms - clip.effect_offset_ms for clock_ms, _gain in keys]
            gain_db += np.interp(local, times, [float(gain) for _clock, gain in keys])
        scale = np.power(10.0, gain_db / 20) * half / 128
        tops = middle - np.clip(maxs * scale, -half, half)
        bottoms = middle - np.clip(mins * scale, -half, half)
        xs = first + np.arange(count)
        return xs[valid], tops[valid], bottoms[valid]

    def _paint_waveform(self, painter: QPainter, clip, rect, bounds, peaks) -> None:
        """Display only: the clip's own source range as min / max lines, one a pixel, drawn in one call."""
        area = rect.adjusted(3, rect.height() * .45, -3, -3)
        first = max(area.left(), 0)
        last = min(area.right(), bounds.width())
        count = int(math.floor(last - first)) + 1 if last >= first else 0
        xs, tops, bottoms = self.waveform_columns(clip, rect, first, count)
        if not len(xs):
            return
        painter.save()
        painter.setClipRect(area)
        painter.setPen(QPen(theme_color("clip.waveform", 150), 1))
        painter.drawLines([QLineF(x, top, x, bottom) for x, top, bottom in zip(xs.tolist(), tops.tolist(),
                                                                                   bottoms.tolist())])
        painter.restore()

    @staticmethod
    def volume_key_y(rect, gain_db: float) -> float:
        """-60 dB at the clip bottom, +24 dB at its top (0 dB about 29 % down)."""
        return rect.bottom() - 3 - (min(24.0, max(-60.0, gain_db)) + 60) / 84 * (rect.height() - 6)

    def _paint_volume_keys(self, painter: QPainter, clip, rect, keys) -> None:
        """Display only: the clip's volume ramp (held before the first and after the last key)."""
        points = []
        for clock_ms, gain in keys:
            local = clock_ms - clip.effect_offset_ms
            points.append((self._x_for_time(clip.start_ms + min(max(local, 0), clip.duration_ms)),
                           self.volume_key_y(rect, gain)))
        painter.save()
        painter.setClipRect(rect.adjusted(1, 1, -1, -1))
        painter.setPen(QPen(QColor(self.VOLUME_KEY_COLOR), 2))
        line = [QPointF(rect.left(), points[0][1])] + [QPointF(x, y) for x, y in points] + [QPointF(rect.right(), points[-1][1])]
        for start, end in zip(line, line[1:]):
            painter.drawLine(start, end)
        painter.setBrush(QColor(self.VOLUME_KEY_COLOR))
        for x, y in points:
            painter.drawPolygon([QPointF(x, y - 4), QPointF(x + 4, y), QPointF(x, y + 4), QPointF(x - 4, y)])
        painter.restore()

    def _quantize(self, value: int) -> int:
        fps = frame_rate(self._project.fps) if self._project else 30
        return max(0, round(round(value * fps / 1_000) * 1_000 / fps))

    def _marker_snaps(self) -> list[int]:
        """Where clips snap to markers (row 25): each marker's time, and a range marker's end too."""
        times = []
        for marker in getattr(self._project, "markers", ()):
            times.append(marker.position_ms)
            if getattr(marker, "duration_ms", 0) > 0:
                times.append(marker.position_ms + marker.duration_ms)
        return times

    def _snap(self, start_ms: int, duration_ms: int, excluded_id) -> int:
        self._snap_guide = None
        if not self._snapping or not self._project:
            return start_ms
        excluded = {excluded_id} if isinstance(excluded_id, str) else set(excluded_id)
        candidates = [0, self._playhead, *self._marker_snaps()]
        for clip in self._project.clips:
            if clip.id not in excluded:
                candidates.extend((clip.start_ms, clip.end_ms))
        tolerance = 8 * 1_000 / self._zoom
        best = start_ms
        best_distance = tolerance + 1
        for candidate in candidates:
            for edge in (start_ms, start_ms + duration_ms):
                distance = abs(candidate - edge)
                adjusted = start_ms + candidate - edge
                if adjusted >= 0 and distance <= tolerance and distance < best_distance:
                    best, best_distance = adjusted, distance
                    self._snap_guide = candidate
        return best

    def _snap_edge(self, time_ms: int, excluded_id: str) -> int:
        self._snap_guide = None
        if not self._snapping or not self._project:
            return time_ms
        candidates = [0, self._playhead, *self._marker_snaps()]
        for clip in self._project.clips:
            if clip.id != excluded_id:
                candidates.extend((clip.start_ms, clip.end_ms))
        closest = min(candidates, key=lambda value: abs(value - time_ms))
        if abs(closest - time_ms) <= 8 * 1_000 / self._zoom:
            self._snap_guide = closest
            return closest
        return time_ms

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton or not self._project:
            super().mousePressEvent(event)
            return
        self.setFocus()
        point = event.position().toPoint()
        if point.x() < self.HEADER_WIDTH and point.y() >= self.RULER_HEIGHT:
            part, track, field = self._header_hit(point)
            if part == "grip":
                self._start_resize(track, point)
            elif track is not None:
                self.trackChosen.emit(track.id)
                if part == "button":
                    self.trackStateRequested.emit(track.id, field, not bool(getattr(track, field, False)))
            event.accept()
            return
        clip = self._clip_at(point)
        if self._grabs_playhead(point, clip):
            self._start_scrub(point)
            event.accept()
            return
        if self.tool == "hand":
            self._pan = (QPoint(point), self.horizontalScrollBar().value(), self.verticalScrollBar().value())
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        if self.tool == "zoom" and point.x() >= self.HEADER_WIDTH:
            out = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
            self.set_zoom(self._zoom * (0.5 if out else 2.0), anchor_x=point.x())
            event.accept()
            return
        if self.tool == "track_select" and point.x() >= self.HEADER_WIDTH:
            self.select_from(point, every_track=bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
            event.accept()
            return
        fx = self.fx_badge_rect(clip) if clip is not None and self.tool == "select" else None
        if fx is not None and fx.adjusted(-2, -2, 2, 2).contains(QPointF(point)):
            self.effectsBadgeClicked.emit(clip.id)
            event.accept()
            return
        modifiers = event.modifiers()
        if clip and self.tool == "razor":
            cut = self._quantize(self._time_for_x(point.x()))
            if self._project.track(clip.track_id).locked:
                self.statusMessage.emit("This track is locked. Unlock it before cutting.")
            elif clip.start_ms < cut < clip.end_ms:
                self.splitRequested.emit(clip.id, cut)
            else:
                self.statusMessage.emit("Click inside a clip (not on its edge) to cut it.")
            event.accept()
            return
        if clip:
            if modifiers & Qt.KeyboardModifier.ControlModifier:
                # Ctrl-click toggles membership and never starts a drag.
                if clip.id in self.selected_ids:
                    ids = [clip_id for clip_id in self.selected_ids if clip_id != clip.id]
                    self.set_selection(ids, ids[-1] if ids else "")
                else:
                    self.set_selection([*self.selected_ids, clip.id], clip.id)
                event.accept()
                return
            if modifiers & Qt.KeyboardModifier.ShiftModifier:
                self.set_selection([*self.selected_ids, clip.id], clip.id)
                event.accept()
                return
            if clip.id in self.selected_ids:
                self.set_selection(self.selected_ids, clip.id)  # Keep the group; this clip leads the drag.
            else:
                self.set_selected(clip.id)
            if self._project.track(clip.track_id).locked:
                self.statusMessage.emit("This track is locked. Unlock it before moving or trimming clips.")
                event.accept()
                return
            rect = self._clip_rect(clip)
            edge_width = min(self.EDGE_WIDTH, rect.width() / 3)
            mode = "left" if point.x() - rect.left() <= edge_width else "right" if rect.right() - point.x() <= edge_width else "move"
            others = []
            if mode == "move" and len(self.selected_ids) > 1:
                for other_id in self.selected_ids:
                    other = self._find_clip(other_id)
                    if other is None or other.id == clip.id or self._project.track(other.track_id).locked:
                        continue
                    others.append((other.id, other.start_ms, other.track_id))
            self._drag = _Drag(
                clip.id, mode, point.x(), self.horizontalScrollBar().value(),
                clip.start_ms, clip.in_ms, clip.out_ms, clip.track_id,
                clip.start_ms, clip.in_ms, clip.out_ms, clip.track_id, others=others,
            )
            self._snap_guide = None
            self.interactionStarted.emit()
        elif point.x() >= self.HEADER_WIDTH:
            # Empty track area: a drag draws a marquee; a plain click (on release) seeks there.
            additive = bool(modifiers & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier))
            self._marquee = {"press": QPoint(point), "current": QPoint(point), "additive": additive, "active": False}
        event.accept()

    PLAYHEAD_GRAB = 5  # Pixels either side of the playhead line.

    def _at_clip_edge(self, point: QPoint, clip) -> bool:
        rect = self._clip_rect(clip)
        edge_width = min(self.EDGE_WIDTH, rect.width() / 3)
        return point.x() - rect.left() <= edge_width or rect.right() - point.x() <= edge_width

    def _grabs_playhead(self, point: QPoint, clip) -> bool:
        """The ruler always scrubs; the line itself is grabbable over clips too
        (except on a clip's trim handle, which keeps trimming to the playhead possible)."""
        if point.x() < self.HEADER_WIDTH:
            return False
        if point.y() < self.RULER_HEIGHT:
            return True
        near = abs(point.x() - self._x_for_time(self._playhead)) <= self.PLAYHEAD_GRAB
        return near and not (clip and self._at_clip_edge(point, clip))

    def _scrub_time(self, point: QPoint) -> int:
        return min(self._project.duration_ms, self._quantize(self._time_for_x(max(point.x(), self.HEADER_WIDTH))))

    def _start_scrub(self, point: QPoint) -> None:
        self._scrubbing = True
        self.viewport().setCursor(Qt.CursorShape.SizeHorCursor)
        self._scrub_to(point)

    def _scrub_to(self, point: QPoint) -> None:
        position = self._scrub_time(point)
        self._playhead = position
        self._update_playhead()
        self.seekRequested.emit(position)

    def select_from(self, point: QPoint, *, every_track: bool = False) -> list[str]:
        """Track Select (A): the clip under ``point`` and every clip after it on its track - on every track with
        Shift. Returns the selected ids."""
        time_ms = self._time_for_x(point.x())
        track = self._track_at(point.y())
        ids = [clip.id for clip in sorted(self._project.clips, key=lambda clip: clip.start_ms)
               if clip.end_ms > time_ms and not getattr(clip, "is_group", False)
               and (every_track or (track is not None and clip.track_id == track.id))]
        self.set_selection(ids, ids[0] if ids else None)
        self.statusMessage.emit(f"{len(ids)} clip{'s' if len(ids) != 1 else ''} selected"
                                + (" on every track." if every_track else " on this track."))
        return ids

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        point = event.position().toPoint()
        if self._pan is not None and event.buttons() & Qt.MouseButton.LeftButton:
            press, left, top = self._pan
            self.horizontalScrollBar().setValue(left - (point.x() - press.x()))
            self.verticalScrollBar().setValue(top - (point.y() - press.y()))
            event.accept()
            return
        if self._resize is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self._resize_to(point.y())
            event.accept()
            return
        if self._scrubbing and event.buttons() & Qt.MouseButton.LeftButton:
            self._auto_scroll(point)
            if self._scrub_time(point) != self._playhead:
                self._scrub_to(point)
            event.accept()
            return
        if self._marquee is not None and event.buttons() & Qt.MouseButton.LeftButton:
            marquee = self._marquee
            if not marquee["active"] and (point - marquee["press"]).manhattanLength() >= 4:
                marquee["active"] = True
                self.interactionStarted.emit()
            if marquee["active"]:
                self._auto_scroll(point)
                marquee["current"] = QPoint(point)
                self.viewport().update()
            event.accept()
            return
        if self._drag and event.buttons() & Qt.MouseButton.LeftButton:
            drag = self._drag
            self._auto_scroll(point)
            delta_px = point.x() - drag.press_x + self.horizontalScrollBar().value() - drag.scroll_x
            if abs(delta_px) < 3 and not drag.moved:
                return
            drag.moved = True
            delta_ms = round(delta_px * 1_000 / self._zoom)
            frame = max(1, round(1_000 / frame_rate(self._project.fps)))
            if drag.mode == "move":
                duration = drag.out_ms - drag.in_ms
                start = self._quantize(max(0, drag.start_ms + delta_ms))
                drag.target_start_ms = self._snap(start, duration, self._moving_ids(drag))
                if drag.others:
                    # A group keeps every clip on its own track; only time changes.
                    earliest = min(start_ms for _clip_id, start_ms, _track in drag.others)
                    drag.target_start_ms = max(drag.target_start_ms, drag.start_ms - earliest)
                    drag.target_track_id = drag.track_id
                else:
                    target_track = self._track_at(point.y())
                    drag.target_track_id = target_track.id if target_track and point.x() >= self.HEADER_WIDTH else ""
            elif drag.mode == "left":
                new_in = self._quantize(drag.in_ms + delta_ms)
                target_start = drag.start_ms + new_in - drag.in_ms
                new_in += self._snap_edge(target_start, drag.clip_id) - target_start
                # A left trim keeps the timeline's right edge fixed and cannot
                # extend the clip to a negative timeline position.
                new_in = max(max(0, drag.in_ms - drag.start_ms), min(new_in, drag.out_ms - frame))
                drag.target_in_ms = new_in
                drag.target_start_ms = drag.start_ms + new_in - drag.in_ms
            else:
                clip = self._find_clip(drag.clip_id)
                source = self._project.source(clip.source_id)
                maximum = source.duration_ms if source.media_type not in ("Image", "Graphic") else max(source.duration_ms, drag.out_ms + max(0, delta_ms))
                new_out = self._quantize(drag.out_ms + delta_ms)
                target_end = drag.start_ms + new_out - drag.in_ms
                new_out += self._snap_edge(target_end, drag.clip_id) - target_end
                drag.target_out_ms = max(drag.in_ms + frame, min(maximum, new_out))
            self._validate_drag(drag)
            if self.tool in ("ripple", "roll") and drag.mode != "move":
                # These edits move other clips, so a plain trim's overlap check does not apply: the editor's
                # command checks them and says why when one cannot be done.
                drag.valid, drag.message = True, ""
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor if drag.valid else Qt.CursorShape.ForbiddenCursor)
            self.viewport().update()
            event.accept()
            return
        clip = self._clip_at(point)
        if self._project and point.x() < self.HEADER_WIDTH and point.y() >= self.RULER_HEIGHT:
            part = self._header_hit(point)[0]
            QToolTip.showText(event.globalPosition().toPoint(), self._header_tip(point), self.viewport())
            self.viewport().setCursor(Qt.CursorShape.SizeVerCursor if part == "grip"
                                      else Qt.CursorShape.PointingHandCursor if part in ("button", "tab")
                                      else Qt.CursorShape.ArrowCursor)
        elif self._project and clip is not None and self.tool == "razor":
            self.viewport().setCursor(Qt.CursorShape.CrossCursor)
        elif self._project and self.tool == "hand":
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
        elif self._project and self.tool in ("zoom", "track_select") and point.x() >= self.HEADER_WIDTH:
            self.viewport().setCursor(Qt.CursorShape.CrossCursor if self.tool == "zoom"
                                      else Qt.CursorShape.PointingHandCursor)
        elif self._project and self._grabs_playhead(point, clip):
            self.viewport().setCursor(Qt.CursorShape.SplitHCursor)
        elif clip and not self._project.track(clip.track_id).locked:
            at_edge = self._at_clip_edge(point, clip)
            self.viewport().setCursor(Qt.CursorShape.SizeHorCursor if at_edge else Qt.CursorShape.OpenHandCursor)
        elif clip:
            self.viewport().setCursor(Qt.CursorShape.ForbiddenCursor)
        else:
            self.viewport().unsetCursor()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._pan is not None:
            self._pan = None
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._resize is not None:
            self._finish_resize()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._scrubbing:
            self._scrubbing = False
            self.viewport().unsetCursor()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._marquee is not None:
            marquee, self._marquee = self._marquee, None
            point = event.position().toPoint()
            if marquee["active"]:
                rect = QRectF(QRect(marquee["press"], marquee["current"]).normalized())
                caught = [clip.id for clip in self._project.clips if self._clip_rect(clip).intersects(rect)]
                ids = [*self.selected_ids, *caught] if marquee["additive"] else caught
                self.set_selection(ids, caught[-1] if caught else self.selected_clip_id)
                self.interactionFinished.emit()
            else:
                self.set_selected(None)
                self.seekRequested.emit(self._scrub_time(point))
                track = self._track_at(point.y())  # A click between clips selects that gap (Delete closes it).
                self.select_gap(track.id if track is not None else "", round(self._time_for_x(point.x())))
            self.viewport().update()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._drag:
            drag, self._drag = self._drag, None
            self._snap_guide = None
            self.viewport().unsetCursor()
            if drag.moved and drag.valid:
                if drag.mode == "move":
                    if drag.others:
                        if drag.target_start_ms != drag.start_ms:
                            self.moveManyRequested.emit([(drag.clip_id, drag.target_start_ms, drag.target_track_id),
                                                         *self._other_targets(drag)])
                    elif (drag.target_start_ms, drag.target_track_id) != (drag.start_ms, drag.track_id):
                        self.moveRequested.emit(drag.clip_id, drag.target_start_ms, drag.target_track_id)
                elif (drag.target_in_ms, drag.target_out_ms) != (drag.in_ms, drag.out_ms):
                    self._emit_trim(drag)
            elif drag.moved:
                self.statusMessage.emit(drag.message)
            self.interactionFinished.emit()
            self.viewport().update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _emit_trim(self, drag) -> None:
        """A finished edge drag: a plain trim, a ripple trim (B) or a rolling edit (N) of the cut at that edge."""
        if self.tool == "ripple":
            self.rippleTrimRequested.emit(drag.clip_id, drag.target_in_ms, drag.target_out_ms)
            return
        if self.tool == "roll":
            clip = self._find_clip(drag.clip_id)
            if drag.mode == "right":
                self.rollRequested.emit(drag.clip_id, drag.start_ms + drag.target_out_ms - drag.in_ms)
                return
            left = next((other for other in self._project.clips
                         if other.track_id == clip.track_id and other.end_ms == clip.start_ms), None)
            if left is None:
                self.statusMessage.emit("Rolling Edit moves the cut between two clips that touch: there is no "
                                        "clip just before this one.")
                return
            self.rollRequested.emit(left.id, drag.target_start_ms)
            return
        self.trimRequested.emit(drag.clip_id, drag.target_in_ms, drag.target_out_ms)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        """Double-click a track's name to rename it (renameRequested), or a clip (clipDoubleClicked: the window
        may bring its panel to the front), or a marker in the ruler (markerDoubleClicked: the window edits it)."""
        if event.button() == Qt.MouseButton.LeftButton and self._project:
            point = event.position().toPoint()
            marker = self.marker_at(point)
            if marker is not None:
                self.markerDoubleClicked.emit(marker.id)
                event.accept()
                return
            part, track, _field = self._header_hit(point)
            if part == "name":
                self.renameRequested.emit(track.id)
                event.accept()
                return
            clip = self._clip_at(point) if self.tool != "razor" else None
            if clip is not None:
                self.clipDoubleClicked.emit(clip.id)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape and self._resize is not None:
            resize, self._resize = self._resize, None
            self._apply_heights({resize["track_id"]: resize["start"]})
            self.viewport().unsetCursor()
            self.statusMessage.emit("Height change cancelled.")
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and (self._drag or self._drop or self._marquee):
            self._drag = None
            self._drop = None
            self._marquee = None
            self._snap_guide = None
            self.viewport().unsetCursor()
            self.statusMessage.emit("Drag cancelled. The project is unchanged.")
            self.interactionFinished.emit()
            self.viewport().update()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and self.selected_ids:
            self.set_selected(None)
            event.accept()
            return
        if event.matches(QKeySequence.StandardKey.SelectAll) and self._project:
            self.select_all()
            event.accept()
            return
        tools = {Qt.Key.Key_V: "select", Qt.Key.Key_C: "razor", Qt.Key.Key_T: "type"}
        if event.key() in tools and not (event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier):
            self.set_tool(tools[event.key()])
            event.accept()
            return
        if self._project and event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Home, Qt.Key.Key_End):
            if event.key() == Qt.Key.Key_Home:
                position = 0
            elif event.key() == Qt.Key.Key_End:
                position = self._project.duration_ms
            else:
                fps = frame_rate(self._project.fps)
                frame = round(self._playhead * fps / 1_000)
                frame += -1 if event.key() == Qt.Key.Key_Left else 1
                position = max(0, round(frame * 1_000 / fps))
            self.seekRequested.emit(min(self._project.duration_ms, position))
            event.accept()
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event) -> None:
        """Right-click: select the clip under the pointer and let the window show its menu."""
        if not self._project:
            return
        point = event.pos()
        if point.x() < self.HEADER_WIDTH:
            track = self._track_at(point.y())
            if track is not None:
                self.trackMenuRequested.emit(track.id, event.globalPos())
                event.accept()
                return
            if self._header_hit(point)[0] == "master":
                event.accept()
                return
        clip = self._clip_at(point)
        if clip is not None:
            self.set_selected(clip.id)
        elif point.x() >= self.HEADER_WIDTH:
            self.set_selected(None)
        self.contextMenuRequested.emit(clip.id if clip else "", event.globalPos())
        event.accept()

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            # A wheel notch (120) zooms by 1.2; a touchpad's smaller steps by less. Never rounded: a long
            # sequence fitted below 1.5 px/s stayed stuck at round(1.2) = 1 (11 November 2026 research).
            steps = event.angleDelta().y() / 120
            if steps:
                self.set_zoom(self._zoom * 1.2 ** steps, anchor_x=event.position().x())
            event.accept()
            return
        if event.modifiers() & Qt.KeyboardModifier.AltModifier:
            # Alt + wheel: every row taller (turned up) or shorter. Qt on Windows reports an Alt + wheel turn as a
            # sideways one, so either direction counts.
            delta = event.angleDelta().y() or event.angleDelta().x()
            if delta and self._project:
                change = round(self.HEIGHT_WHEEL_STEP * delta / 120) or (1 if delta > 0 else -1)
                self._resize_all_by(change, round(event.position().y()))
            event.accept()
            return
        super().wheelEvent(event)

    def _effect_drag(self, event, *, entering: bool = False, dropping: bool = False) -> bool:
        """An Effects & Presets item dragged over the timeline (row 20): it may be dropped on a clip, which sends
        effectDropped(clip id, key). Accepted on entry anywhere, so Qt keeps sending moves while you find a clip.
        False when the drag is not an effect's."""
        data = event.mimeData()
        if not data.hasFormat(EFFECT_MIME):
            return False
        clip = self._clip_at(event.position().toPoint())
        if clip is None and not entering:
            event.ignore()
            self.statusMessage.emit("Drop it on a clip to put it on that clip.")
            return True
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        if dropping:
            self.effectDropped.emit(clip.id, bytes(data.data(EFFECT_MIME)).decode("utf-8", "replace"))
        return True

    def dragEnterEvent(self, event) -> None:
        if self._effect_drag(event, entering=True):
            return
        source_ids = parse_source_ids(event.mimeData())
        if not source_ids or any(self._find_source(source_id) is None for source_id in source_ids):
            event.ignore()
            self.statusMessage.emit("Drag imported Media Bin files onto a timeline track.")
            return
        self._drop = self._drop_for_point(source_ids, event.position().toPoint())
        self.statusMessage.emit(self._drop.message)
        self.interactionStarted.emit()
        # Accept the supported format on entry, even above an invalid target,
        # so Qt continues sending drag-move events as the user finds a track.
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self.viewport().update()

    def dragMoveEvent(self, event) -> None:
        if self._effect_drag(event):
            return
        source_ids = parse_source_ids(event.mimeData())
        if not source_ids:
            event.ignore()
            return
        point = event.position().toPoint()
        self._auto_scroll(point)
        self._drop = self._drop_for_point(source_ids, point)
        self.statusMessage.emit(self._drop.message)
        if self._drop.valid:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()
        self.viewport().update()

    def dragLeaveEvent(self, event) -> None:
        self._drop = None
        self._snap_guide = None
        self.statusMessage.emit("Drag cancelled. Drop media on a compatible free track to add it.")
        self.interactionFinished.emit()
        self.viewport().update()
        event.accept()

    def dropEvent(self, event) -> None:
        if self._effect_drag(event, dropping=True):
            return
        source_ids = parse_source_ids(event.mimeData())
        proposed = self._drop_for_point(source_ids, event.position().toPoint()) if source_ids else None
        self._drop = None
        self._snap_guide = None
        self.viewport().update()
        if proposed and proposed.valid:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            self.statusMessage.emit(proposed.message)
            self.sourcesDropRequested.emit(proposed.source_ids, proposed.start_ms, proposed.track_id)
        else:
            event.ignore()
            self.statusMessage.emit(proposed.message if proposed else "Drop imported Media Bin files onto a track.")
        self.interactionFinished.emit()

    def viewportEvent(self, event) -> bool:
        if event.type() == QEvent.Type.ToolTip and self._confidence_at(event.pos()):
            spans = self._confidence_at(event.pos())
            lines = [f"Auto Edit, {round(span[2] * 100)} % sure: {span[3]}" for span in spans[:6]]
            QToolTip.showText(event.globalPos(), chr(10).join(lines), self.viewport())
            return True
        if event.type() == QEvent.Type.ToolTip and self.marker_at(event.pos()) is not None:
            QToolTip.showText(event.globalPos(), self._marker_tip(self.marker_at(event.pos())), self.viewport())
            return True
        if event.type() == QEvent.Type.ToolTip and self._note_at(event.pos()) is not None:
            note = self._note_at(event.pos())
            QToolTip.showText(event.globalPos(), f"Auto Edit's check, {_time_label(note['start_ms'], precise=True)}: "
                                                 f"{note.get('text', '')}", self.viewport())
            return True
        if event.type() == QEvent.Type.ToolTip and self._changes_at(event.pos()):
            QToolTip.showText(event.globalPos(), self._change_tip(self._changes_at(event.pos())), self.viewport())
            return True
        if event.type() == QEvent.Type.ToolTip and event.pos().x() < self.HEADER_WIDTH:
            tip = self._header_tip(event.pos())
            if tip:
                QToolTip.showText(event.globalPos(), tip, self.viewport())
            else:
                QToolTip.hideText()
            return True
        if event.type() == QEvent.Type.ToolTip:
            clip = self._clip_at(event.pos())
            if clip:
                source = self._project.source(clip.source_id)
                warning = "\nMissing media: use Relink Media to replace this source." if source.id in self._missing_sources else ""
                kind = self.SOUND_BADGES.get(getattr(source, "sound_type", ""))
                sound = f"\nSound: {kind[2]} (the {kind[0]} on the clip; set in the Sound panel)" if kind else ""
                QToolTip.showText(
                    event.globalPos(),
                    f"{source.name}\n{source.path or 'Editable generated graphic'}\n"
                    f"Timeline: {_time_label(clip.start_ms, precise=True)} - {_time_label(clip.end_ms, precise=True)}\n"
                    f"Source: {_time_label(clip.in_ms, precise=True)} - {_time_label(clip.out_ms, precise=True)}"
                    f"{sound}{warning}",
                    self.viewport(),
                )
            else:
                QToolTip.hideText()
            return True
        return super().viewportEvent(event)
