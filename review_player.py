"""Review Cuts (Fast): hear every cut of the edit at full speed, straight from the source files (plan v2 Phase C
"Review player"; built on Qt Multimedia, which Cutroom already ships, instead of a libmpv download).

Nothing is rendered. build_model turns the timeline's main video track (and its linked sound) into a list of
segments (source file, In, Out, speed) with the gaps between them, and the cuts between segments with the reason
of the Auto Edit step that made each one (from the changes overlay's records, project_diff.timeline_changes).
CutsPlayback plays the segments one after another: a QMediaPlayer plays the current one while a second player
waits on the next one's first frame, so most switches cost no visible pause; a gap, a still picture or a title on
the main track is shown as a card on a clock. ReviewCutsWindow shows the picture, a strip of the segments with a
mark per cut, the list of cuts with their reasons, and takes the keys Space, Left / Right (cuts), J / L (2 s),
Enter (the main timeline's playhead to this cut) and Esc.

Effects, colour, transitions, the other video tracks and the sound of other tracks are NOT shown: this is a cuts
check; the program monitor shows the finished picture. Titles on other video tracks show as plain text at most.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
import time
from typing import Callable

from PySide6.QtCore import QEvent, QObject, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QFont, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QSizePolicy,
                               QToolTip, QVBoxLayout, QWidget)

from project_diff import clock_text
from ui_theme import color as theme_color

MEDIA_KINDS = ("video", "audio")            # Played by a QMediaPlayer.
CARD_KINDS = ("gap", "image", "graphic", "missing")  # Shown on a clock (a card, a picture or black).
RATE_RANGE = (0.25, 4.0)                    # Speeds the player plays as they are (Cutroom's clip speed limits).
SAME_SPOT_MS = 40                           # Two clips this close in one file play on without a switch.
SYNC_MS = 20                                # Picture and separated sound this close are in sync.
CUT_NEAR_MS = 600                           # A change record this close to a cut gives the cut its reason.
STEP_MS = 2000                              # J / L.
BACK_AGAIN_MS = 400                         # Left this soon after a cut goes to the cut before it.
END_SLACK_MS = 10                           # A segment this near its end switches to the next one.
TICK_MS = 15

NOTE = ("Cuts only: effects, titles and colour are not shown here (titles at most as plain text) - the program "
        "monitor shows the finished picture. It plays straight from your source files; nothing is rendered.")
KEYS = "Space play / pause - Left / Right previous / next cut - J / L back / forward 2 s - Enter go to this cut " \
       "on the timeline - Esc close"


# ----------------------------------------------------------------------------- the model
@dataclass
class Segment:
    """One piece of the edit on the timeline [start_ms, end_ms): the source file's [in_ms, out_ms) played at
    ``rate`` (a gap, a still or a title has no file time)."""
    start_ms: int
    end_ms: int
    kind: str                       # MEDIA_KINDS or CARD_KINDS
    path: str = ""
    in_ms: int = 0
    out_ms: int = 0
    rate: float = 1.0               # The speed it plays at here.
    sound: bool = True              # Its own sound is heard.
    clip_id: str = ""
    name: str = ""
    text: str = ""                  # A title's words (kind "graphic").
    joins_previous: bool = False    # Same file, right after the previous segment (another speed): not a cut.
    notes: list[str] = field(default_factory=list)

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    def source_at(self, timeline_ms: int) -> int:
        return self.in_ms + round((min(max(timeline_ms, self.start_ms), self.end_ms) - self.start_ms) * self.rate)

    def timeline_at(self, source_ms: int) -> int:
        return self.start_ms + round((source_ms - self.in_ms) / (self.rate or 1.0))


@dataclass
class Cut:
    """A cut at ``at_ms`` on the timeline: segment ``index`` starts there. ``text`` / ``reason``: what the AI edit
    changed there and the reason of its plan step ("" when no change record is near)."""
    at_ms: int
    index: int
    text: str = ""
    reason: str = ""
    notes: list[str] = field(default_factory=list)

    def line(self, number: int, total: int) -> str:
        head = f"Cut {number} of {total} at {clock_text(self.at_ms)}"
        what = f": {self.text}" if self.text else " (no AI change recorded here)"
        why = f" Why: {self.reason}" if self.reason else ""
        notes = f" ({'; '.join(self.notes)})" if self.notes else ""
        return f"{head}{what}{why}{notes}"


@dataclass
class ReviewModel:
    segments: list[Segment] = field(default_factory=list)
    cuts: list[Cut] = field(default_factory=list)
    titles: list[tuple[int, int, str]] = field(default_factory=list)
    track_id: str = ""
    track_name: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def duration_ms(self) -> int:
        return self.segments[-1].end_ms if self.segments else 0

    def segment_index_at(self, at_ms: int) -> int:
        for index, segment in enumerate(self.segments):
            if at_ms < segment.end_ms:
                return index
        return max(0, len(self.segments) - 1)

    def next_cut(self, at_ms: int) -> Cut | None:
        return next((cut for cut in self.cuts if cut.at_ms > at_ms + END_SLACK_MS), None)

    def previous_cut(self, at_ms: int) -> Cut | None:
        """The cut before the position; a press just after a cut (BACK_AGAIN_MS) goes to the one before that."""
        earlier = [cut for cut in self.cuts if cut.at_ms <= at_ms - BACK_AGAIN_MS]
        return earlier[-1] if earlier else None

    def current_cut(self, at_ms: int) -> Cut | None:
        """The last cut at or before the position (the cut just heard)."""
        earlier = [cut for cut in self.cuts if cut.at_ms <= at_ms + END_SLACK_MS]
        return earlier[-1] if earlier else None

    def title_at(self, at_ms: int) -> str:
        return "\n".join(text for start, end, text in self.titles if start <= at_ms < end)[:300]

    def summary(self) -> str:
        speed = sum(1 for segment in self.segments if segment.rate != 1.0)
        reasons = sum(1 for cut in self.cuts if cut.text)
        parts = [f"{len(self.cuts)} cut(s) on '{self.track_name}', {clock_text(self.duration_ms)} long"]
        if reasons:
            parts.append(f"{reasons} with the AI edit's reason")
        if speed:
            parts.append(f"{speed} part(s) at another speed")
        return ", ".join(parts) + "."


def _kind(source, check_files: bool) -> str:
    media = getattr(source, "media_type", "")
    if media == "Graphic":
        return "graphic"
    if check_files and (not source.path or not os.path.exists(source.path)):
        return "missing"
    return {"Video": "video", "Audio": "audio", "Image": "image"}.get(media, "missing")


def main_track(project) -> str:
    """The track whose clips make the edit: the first shown Video track (V1 first) with a clip of a video file, else
    the first Video track with any clip, else the first Audio track with a clip (a sound-only edit); "" if none."""
    sources = {source.id: source for source in project.sources}
    used = {}
    for clip in project.clips:
        if not getattr(clip, "is_group", False):
            used.setdefault(clip.track_id, []).append(clip)

    def has_video(track):
        return any(getattr(sources.get(clip.source_id), "media_type", "") == "Video" for clip in used.get(track.id, ()))

    videos = [track for track in project.tracks if track.kind == "Video"]
    for test in (lambda t: not t.hidden and has_video(t), has_video, lambda t: bool(used.get(t.id))):
        found = next((track.id for track in videos if test(track)), "")
        if found:
            return found
    return next((track.id for track in project.tracks if track.kind == "Audio" and used.get(track.id)), "")


def _sound_partner(project, clip, tracks):
    """The separated sound of an unlinked picture clip: the same file on an Audio track, the same speed,
    overlapping and in sync (as Editor._sync_partners finds it)."""
    speed = clip.speed or 1.0
    best = None
    for other in project.clips:
        track = tracks.get(other.track_id)
        if (track is None or track.kind != "Audio" or other.source_id != clip.source_id or other.speed != clip.speed
                or other.start_ms >= clip.end_ms or other.end_ms <= clip.start_ms or other.is_group):
            continue
        offset = (clip.start_ms - clip.in_ms / speed) - (other.start_ms - other.in_ms / speed)
        if abs(offset) <= SYNC_MS and (best is None or other.duration_ms > best.duration_ms):
            best = other
    return best


def _sound(project, clip, tracks, kind) -> tuple[bool, list[str]]:
    """(the sound is heard, notes): a J-cut or L-cut of separated sound is noted, never played as on the timeline."""
    track = tracks.get(clip.track_id)
    if kind == "audio" or getattr(clip, "sound", True):
        if track is not None and track.muted:
            return False, ["track muted: no sound"]
        return True, []
    partner = _sound_partner(project, clip, tracks)
    if partner is None:
        return False, ["no sound (unlinked or removed)"]
    notes = []
    if partner.start_ms < clip.start_ms - SYNC_MS:
        notes.append(f"J-cut: its sound starts {(clip.start_ms - partner.start_ms) / 1000:.1f} s before the picture "
                     f"(heard here from the picture's cut)")
    if partner.end_ms > clip.end_ms + SYNC_MS:
        notes.append(f"L-cut: its sound goes on {(partner.end_ms - clip.end_ms) / 1000:.1f} s after the picture "
                     f"(not heard here)")
    if partner.start_ms > clip.start_ms + SYNC_MS or partner.end_ms < clip.end_ms - SYNC_MS:
        notes.append("its sound is shorter than the picture (heard here for the whole picture)")
    partner_track = tracks.get(partner.track_id)
    if partner_track is not None and partner_track.muted:
        return False, notes + ["sound track muted: no sound"]
    return True, notes


def build_segments(project, track_id: str | None = None, *, check_files: bool = True) -> list[Segment]:
    """The main track as segments in timeline order, gaps included (a disabled clip is a gap); two clips of one
    file that continue each other at one speed are one segment, at another speed they join without a cut."""
    track_id = main_track(project) if track_id is None else track_id
    tracks = {track.id: track for track in project.tracks}
    sources = {source.id: source for source in project.sources}
    clips = sorted((clip for clip in project.clips if clip.track_id == track_id and not clip.is_group
                    and getattr(clip, "enabled", True) and clip.duration_ms > 0 and clip.source_id in sources),
                   key=lambda clip: (clip.start_ms, clip.id))
    segments: list[Segment] = []
    cursor = 0
    for clip in clips:
        if clip.end_ms <= cursor:
            continue  # Wholly under the clip before it (an overlap on one track).
        start = max(clip.start_ms, cursor)
        if start > cursor:
            segments.append(Segment(cursor, start, "gap", name="Gap", notes=["nothing on the main track"]))
        source = sources[clip.source_id]
        kind = _kind(source, check_files)
        speed = float(getattr(clip, "speed", 1.0) or 1.0)
        rate, notes = speed, []
        if speed != 1.0:
            if RATE_RANGE[0] <= speed <= RATE_RANGE[1]:
                notes.append(f"plays at {speed:.0%} speed")
            else:
                rate = 1.0
                notes.append(f"speed not shown ({speed:.0%} on the timeline; plays at 100 % here)")
        if kind == "missing":
            notes.append("the media file is missing")
        if getattr(clip, "effects", None):
            notes.append(f"{len(clip.effects)} effect(s) not shown")
        sound, sound_notes = _sound(project, clip, tracks, kind) if kind in MEDIA_KINDS else (False, [])
        in_ms = clip.in_ms + round((start - clip.start_ms) * rate)
        out_ms = in_ms + round((clip.end_ms - start) * rate)
        graphic = getattr(source, "graphic", None)
        text = str(getattr(graphic, "text", "") or "") if graphic is not None else ""
        segment = Segment(start, clip.end_ms, kind, path=source.path or "", in_ms=in_ms, out_ms=out_ms, rate=rate,
                          sound=sound, clip_id=clip.id, name=getattr(clip, "label", "") or source.name, text=text,
                          notes=notes + sound_notes)
        previous = segments[-1] if segments else None
        if (previous is not None and kind in MEDIA_KINDS and previous.kind == kind and previous.path == segment.path
                and previous.end_ms == segment.start_ms and abs(previous.out_ms - segment.in_ms) <= SAME_SPOT_MS):
            if previous.rate == segment.rate and previous.sound == segment.sound and not segment.notes:
                previous.end_ms, previous.out_ms = segment.end_ms, segment.out_ms  # A split, not a cut.
                cursor = clip.end_ms
                continue
            segment.joins_previous = True
        segments.append(segment)
        cursor = clip.end_ms
    return segments


def _reason_record(at_ms: int, changes) -> dict | None:
    """The change record for a cut: a removed clip whose join covers the cut, else a clip added or changed with an
    edge at the cut, the nearest within CUT_NEAR_MS."""
    best, best_key = None, None
    for record in changes or ():
        start, end = record.get("start_ms"), record.get("end_ms")
        if start is None or end is None or record.get("kind") not in ("clip", None):
            continue
        if record.get("change") == "removed":
            distance = 0 if start <= at_ms <= end else min(abs(at_ms - start), abs(at_ms - end))
        else:
            distance = min(abs(at_ms - start), abs(at_ms - end))
        if distance > CUT_NEAR_MS:
            continue
        key = (distance, record.get("change") != "removed")
        if best_key is None or key < best_key:
            best, best_key = record, key
    return best


def attach_reasons(cuts: list[Cut], changes) -> None:
    for cut in cuts:
        record = _reason_record(cut.at_ms, changes)
        if record is not None:
            cut.text, cut.reason = str(record.get("text", "")), str(record.get("reason", "") or "")


def build_model(project, changes=(), *, track_id: str | None = None, check_files: bool = True) -> ReviewModel:
    """Everything the review window plays and shows. ``changes``: the changes overlay's records of the latest AI
    edit on this sequence (auto_edit_review.ChangeSet.changes), or ()."""
    track_id = main_track(project) if track_id is None else track_id
    segments = build_segments(project, track_id, check_files=check_files)
    cuts = []
    for index in range(1, len(segments)):
        segment = segments[index]
        if segment.joins_previous:
            continue
        notes = [note for note in segment.notes if note.startswith("J-cut")]
        notes += [note for note in segments[index - 1].notes if note.startswith("L-cut")]
        cuts.append(Cut(segment.start_ms, index, notes=notes))
    attach_reasons(cuts, changes)
    sources = {source.id: source for source in project.sources}
    tracks = {track.id: track for track in project.tracks}
    titles = []
    for clip in project.clips:
        track, source = tracks.get(clip.track_id), sources.get(clip.source_id)
        graphic = getattr(source, "graphic", None)
        if (clip.track_id == track_id or track is None or track.kind != "Video" or track.hidden or graphic is None
                or not getattr(clip, "enabled", True)):
            continue
        text = str(getattr(graphic, "text", "") or "").strip()
        if text and getattr(graphic, "kind", "text") == "text":
            titles.append((clip.start_ms, clip.end_ms, text))
    titles.sort()
    track = tracks.get(track_id)
    notes = []
    if any(t.kind == "Video" and t.id != track_id and any(c.track_id == t.id for c in project.clips)
           for t in project.tracks):
        notes.append("The other video tracks are not shown (titles as plain text only).")
    return ReviewModel(segments, cuts, titles, track_id, track.name if track is not None else "", notes)


# ----------------------------------------------------------------------------- the players
class QtSegmentPlayer(QObject):
    """One QMediaPlayer with its sound output and video sink, as CutsPlayback uses it: load a file (only when it is
    another file), seek before the file is open (kept until it is), play / pause, speed, mute; ``on_frame(player,
    image)`` gets each picture; ``last_image`` is the latest one."""

    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
        self._states = QMediaPlayer.MediaStatus
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.sink = QVideoSink(self)
        self.player.setVideoSink(self.sink)
        self.sink.videoFrameChanged.connect(self._frame)
        self.player.mediaStatusChanged.connect(self._status)
        self.path = ""
        self.last_image = None
        self.on_frame: Callable | None = None
        self._loaded = False
        self._pending: int | None = None
        self._want_play = False
        self._ended = False

    def load(self, path: str) -> None:
        if path == self.path:
            return
        self.path, self._loaded, self._ended, self.last_image, self._pending = path, False, False, None, 0
        self.player.setSource(QUrl.fromLocalFile(path))

    def seek(self, source_ms: int) -> None:
        self._ended = False
        if self._loaded:
            self.player.setPosition(max(0, int(source_ms)))
        else:
            self._pending = max(0, int(source_ms))

    def position(self) -> int:
        if not self._loaded:
            return self._pending or 0
        return int(self.player.position())

    def play(self) -> None:
        self._want_play = True
        if self._loaded:
            self.player.play()

    def pause(self) -> None:
        self._want_play = False
        if self._loaded:
            self.player.pause()

    def set_rate(self, rate: float) -> None:
        if self.player.playbackRate() != rate:
            self.player.setPlaybackRate(rate)

    def set_muted(self, muted: bool) -> None:
        self.audio.setMuted(bool(muted))

    def ended(self) -> bool:
        return self._ended

    def close(self) -> None:
        self.on_frame = None
        self._want_play = False
        self.player.stop()
        self.player.setSource(QUrl())
        self.path = ""

    def _status(self, status) -> None:
        if status in (self._states.LoadedMedia, self._states.BufferedMedia) and not self._loaded:
            self._loaded = True
            if self._pending is not None:
                self.player.setPosition(self._pending)
                self._pending = None
            if self._want_play:
                self.player.play()
            else:
                self.player.pause()  # Shows the frame at the position.
        elif status in (self._states.EndOfMedia, self._states.InvalidMedia):
            self._ended = True

    def _frame(self, frame) -> None:
        if not frame.isValid():
            return
        image = frame.toImage()
        if image.isNull():
            return
        self.last_image = image
        if self.on_frame is not None:
            self.on_frame(self, image)


class CutsPlayback(QObject):
    """Plays a ReviewModel: the current media segment in the active player, the next one waiting in the standby
    player (its file open at its In), swapped at the cut. Positions are timeline milliseconds."""

    positionChanged = Signal(int)
    segmentChanged = Signal(int)
    playingChanged = Signal(bool)
    frameReady = Signal(object)        # A QImage of the active player, or None for a card.

    def __init__(self, model: ReviewModel, players=None, *, clock: Callable[[], float] | None = None, parent=None):
        super().__init__(parent)
        self.model = model
        if players is None:
            players = (QtSegmentPlayer(self), QtSegmentPlayer(self))
        self.active, self.standby = players
        for player in players:
            player.on_frame = self._player_frame
        self.clock = clock or (lambda: time.monotonic() * 1000.0)
        self.index = 0
        self.playing = False
        self.switches = 0               # Cuts played through a swap to the waiting player.
        self._standby_index: int | None = None
        self._card_at = 0
        self._card_clock: float | None = None
        self._at_end = False
        self.timer = QTimer(self)
        self.timer.setInterval(TICK_MS)
        self.timer.timeout.connect(self.tick)
        if model.segments:
            self._enter(0, model.segments[0].start_ms)

    # -- where
    @property
    def segment(self) -> Segment | None:
        return self.model.segments[self.index] if self.model.segments else None

    def position(self) -> int:
        segment = self.segment
        if segment is None:
            return 0
        if self._at_end:
            return self.model.duration_ms
        if segment.kind in MEDIA_KINDS:
            if self.active.ended():
                return segment.end_ms
            at = segment.timeline_at(self.active.position())
        else:
            at = self._card_at
            if self.playing and self._card_clock is not None:
                at += round(self.clock() - self._card_clock)
        return max(segment.start_ms, min(segment.end_ms, at))

    # -- moving
    def _enter(self, index: int, at_ms: int) -> None:
        self.index, self._at_end = index, False
        segment = self.model.segments[index]
        if segment.kind in MEDIA_KINDS:
            swapped = self._standby_index == index and abs(at_ms - segment.start_ms) <= 1
            if swapped:
                self.active, self.standby = self.standby, self.active
                self.switches += 1
            else:
                self.active.load(segment.path)
                self.active.seek(segment.source_at(at_ms))
            self.active.set_rate(segment.rate)
            self.active.set_muted(not segment.sound)
            self.standby.pause()
            if self.playing:
                self.active.play()
            else:
                self.active.pause()
            image = getattr(self.active, "last_image", None)
            if swapped and image is not None:
                self.frameReady.emit(image)
        else:
            self.active.pause()
            self.standby.pause()
            self._card_at = max(segment.start_ms, int(at_ms))
            self._card_clock = self.clock() if self.playing else None
            self.frameReady.emit(None)
        self._standby_index = None
        self._prepare_next()
        self.segmentChanged.emit(index)

    def _prepare_next(self) -> None:
        """The next segment's file open at its In in the standby player (unless it simply continues this one)."""
        following = self.index + 1
        if following >= len(self.model.segments):
            return
        upcoming = self.model.segments[following]
        if upcoming.kind not in MEDIA_KINDS or self._continues(following):
            return
        self.standby.load(upcoming.path)
        self.standby.seek(upcoming.in_ms)
        self.standby.set_muted(True)
        self.standby.pause()
        self._standby_index = following

    def _continues(self, index: int) -> bool:
        """Segment ``index`` goes on in the active player: the same file right after (another speed)."""
        segment, before = self.model.segments[index], self.model.segments[index - 1]
        return segment.joins_previous and before.kind in MEDIA_KINDS and before.path == segment.path

    def tick(self) -> None:
        if not self.playing or self.segment is None:
            return
        segment = self.segment
        at = self.position()
        if at >= segment.end_ms - END_SLACK_MS or (segment.kind in MEDIA_KINDS and self.active.ended()):
            following = self.index + 1
            if following >= len(self.model.segments):
                self.pause()
                self._at_end = True
            elif self._continues(following):
                self.index = following
                upcoming = self.model.segments[following]
                self.active.set_rate(upcoming.rate)
                self.active.set_muted(not upcoming.sound)
                self._standby_index = None
                self._prepare_next()
                self.segmentChanged.emit(following)
            else:
                self._enter(following, self.model.segments[following].start_ms)
            at = self.position()
        self.positionChanged.emit(at)

    def seek(self, at_ms: int) -> None:
        if not self.model.segments:
            return
        at_ms = max(0, min(int(at_ms), self.model.duration_ms - 1))
        self._enter(self.model.segment_index_at(at_ms), at_ms)
        self.positionChanged.emit(self.position())

    def play(self) -> None:
        if not self.model.segments or self.playing:
            return
        if self._at_end:
            self.seek(0)
        self.playing = True
        if self.segment.kind in MEDIA_KINDS:
            self.active.play()
        else:
            self._card_clock = self.clock()
        self.timer.start()
        self.playingChanged.emit(True)

    def pause(self) -> None:
        if not self.playing:
            return
        at = self.position()
        self.playing = False
        self.timer.stop()
        self.active.pause()
        self.standby.pause()
        self._card_at, self._card_clock = at, None
        self.playingChanged.emit(False)

    def toggle(self) -> None:
        self.pause() if self.playing else self.play()

    def next_cut(self) -> Cut | None:
        cut = self.model.next_cut(self.position())
        if cut is not None:
            self.seek(cut.at_ms)
        return cut

    def previous_cut(self) -> Cut | None:
        cut = self.model.previous_cut(self.position())
        self.seek(cut.at_ms if cut is not None else 0)
        return cut

    def step(self, delta_ms: int) -> None:
        self.seek(self.position() + delta_ms)

    def close(self) -> None:
        self.timer.stop()
        self.playing = False
        for player in (self.active, self.standby):
            close = getattr(player, "close", None)
            if callable(close):
                close()

    def _player_frame(self, player, image) -> None:
        segment = self.segment
        if player is self.active and segment is not None and segment.kind in MEDIA_KINDS:
            self.frameReady.emit(image)


# ----------------------------------------------------------------------------- the window
class _Picture(QWidget):
    """The picture, fitted; a card's words in place of a picture; a title's words over the bottom."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.image = None
        self.card = ""
        self.overlay = ""
        self.setMinimumSize(320, 180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_image(self, image) -> None:
        self.image, self.card = image, ""
        self.update()

    def set_card(self, text: str, image=None) -> None:
        self.image, self.card = image, text
        self.update()

    def set_overlay(self, text: str) -> None:
        if text != self.overlay:
            self.overlay = text
            self.update()

    def paintEvent(self, _event):  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.fillRect(self.rect(), theme_color("surface.picture_well"))
        if self.image is not None and not self.image.isNull():
            size = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
            target = QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2,
                            size.width(), size.height())
            painter.drawImage(target, self.image)
        if self.card:
            painter.setPen(theme_color("text.muted"))
            painter.drawText(self.rect().adjusted(16, 16, -16, -16),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.card)
        if self.overlay:
            font = QFont(self.font())
            font.setPointSizeF(max(9.0, self.height() / 22))
            painter.setFont(font)
            box = self.rect().adjusted(24, int(self.height() * 0.68), -24, -12)
            bounds = painter.boundingRect(box, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom
                                          | Qt.TextFlag.TextWordWrap, self.overlay)
            painter.fillRect(bounds.adjusted(-8, -4, 8, 4), theme_color("surface.sunken", 190))
            painter.setPen(theme_color("text.primary"))
            painter.drawText(box, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom
                             | Qt.TextFlag.TextWordWrap, self.overlay)
        painter.end()


class CutStrip(QWidget):
    """The segments as blocks across the width, a mark per cut (brighter where the AI edit gave a reason), the
    position as a line. A click seeks; the tooltip names the cut under the pointer and its reason."""

    seekRequested = Signal(int)
    COLORS = {"video": "clip.video", "audio": "clip.audio", "image": "clip.graphic", "graphic": "clip.graphic",
              "missing": "clip.missing", "gap": "timeline.row"}

    def __init__(self, model: ReviewModel, parent=None):
        super().__init__(parent)
        self.model = model
        self.position = 0
        self.setMinimumHeight(34)
        self.setMaximumHeight(44)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)
        self.setAccessibleName("The cuts of the edit")

    def _x(self, at_ms: int) -> float:
        total = max(1, self.model.duration_ms)
        return 4 + (self.width() - 8) * at_ms / total

    def time_at(self, x: float) -> int:
        total = max(1, self.model.duration_ms)
        return max(0, min(total - 1, round((x - 4) / max(1, self.width() - 8) * total)))

    def cut_near(self, x: float, pixels: float = 5) -> Cut | None:
        near = [(abs(self._x(cut.at_ms) - x), cut) for cut in self.model.cuts if abs(self._x(cut.at_ms) - x) <= pixels]
        return min(near, key=lambda pair: pair[0])[1] if near else None

    def set_position(self, at_ms: int) -> None:
        if at_ms != self.position:
            self.position = at_ms
            self.update()

    def paintEvent(self, _event):  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.fillRect(self.rect(), theme_color("surface.sunken"))
        top, height = 6, self.height() - 12
        for segment in self.model.segments:
            left, right = self._x(segment.start_ms), self._x(segment.end_ms)
            painter.fillRect(QRectF(left, top, max(1.0, right - left), height),
                             theme_color(self.COLORS.get(segment.kind, "clip.video")))
            if segment.notes and segment.kind != "gap":
                painter.fillRect(QRectF(left, top + height - 3, max(1.0, right - left), 3),
                                 theme_color("state.warning", 200))
        for cut in self.model.cuts:
            x = self._x(cut.at_ms)
            painter.setPen(QPen(theme_color("marker" if cut.text else "line.strong"), 3 if cut.text else 1))
            painter.drawLine(round(x), 2, round(x), self.height() - 2)
        painter.setPen(QPen(theme_color("playhead"), 2))
        x = round(self._x(self.position))
        painter.drawLine(x, 0, x, self.height())
        painter.end()

    def mousePressEvent(self, event):  # noqa: N802 - Qt API
        if event.button() == Qt.MouseButton.LeftButton:
            x = event.position().x()
            cut = self.cut_near(x)
            self.seekRequested.emit(cut.at_ms if cut is not None else self.time_at(x))

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            cut = self.cut_near(event.pos().x())
            if cut is not None:
                number = self.model.cuts.index(cut) + 1
                QToolTip.showText(event.globalPos(), cut.line(number, len(self.model.cuts)), self)
            else:
                QToolTip.hideText()
            return True
        return super().event(event)


class ReviewCutsWindow(QDialog):
    """Auto Edit > Review Cuts (Fast)...: a small window beside the work (never modal). ``seek(ms)`` moves the main
    timeline's playhead (Enter, "Go to This Cut on the Timeline"). ``players``: two players for tests (fakes); by
    default two QtSegmentPlayer. ``clock``: milliseconds now, for the cards (tests)."""

    closed = Signal()

    def __init__(self, model: ReviewModel, parent=None, *, seek: Callable[[int], None] | None = None,
                 players=None, clock=None, start_ms: int = 0, autoplay: bool = False):
        super().__init__(parent)
        import ui_kit
        self.model = model
        self.seek_timeline = seek
        self.setWindowTitle("Review Cuts (Fast)")
        self.setModal(False)
        self.resize(760, 600)
        layout = QVBoxLayout(self)
        self.note = ui_kit.hint(NOTE)
        layout.addWidget(self.note)
        self.summary = ui_kit.caption(" ".join([model.summary(), *model.notes]))
        layout.addWidget(self.summary)
        self.picture = _Picture()
        layout.addWidget(self.picture, 1)
        self.strip = CutStrip(model)
        self.strip.seekRequested.connect(lambda at: self.playback.seek(at))
        layout.addWidget(self.strip)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setAccessibleName("This cut")
        layout.addWidget(self.info)
        controls = QHBoxLayout()
        self.buttons = {}
        for key, icon, tip in (("previous", "skip-back", "Previous cut (Left)"), ("back", "rewind", "Back 2 s (J)"),
                               ("play", "play", "Play or pause (Space)"), ("forward", "fast-forward",
                                                                          "Forward 2 s (L)"),
                               ("next", "skip-forward", "Next cut (Right)")):
            button = ui_kit.IconButton(icon, tip)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            controls.addWidget(button)
            self.buttons[key] = button
        self.time_label = QLabel()
        self.time_label.setAccessibleName("Review time")
        controls.addWidget(self.time_label)
        controls.addStretch(1)
        self.go_button = QPushButton("Go to This Cut on the Timeline")
        self.go_button.setToolTip("Moves the main timeline's playhead to this cut (Enter), to fix it there.")
        self.go_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.go_button.setEnabled(seek is not None)
        controls.addWidget(self.go_button)
        layout.addLayout(controls)
        self.cut_list = QListWidget()
        self.cut_list.setAccessibleName("The cuts and why they were made")
        self.cut_list.setMaximumHeight(120)
        self.cut_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        total = len(model.cuts)
        for number, cut in enumerate(model.cuts, 1):
            item = QListWidgetItem(cut.line(number, total))
            item.setData(Qt.ItemDataRole.UserRole, cut.at_ms)
            item.setToolTip(item.text())
            self.cut_list.addItem(item)
        self.cut_list.itemClicked.connect(lambda item: self.playback.seek(int(item.data(Qt.ItemDataRole.UserRole))))
        self.cut_list.setVisible(total > 0)
        layout.addWidget(self.cut_list)
        layout.addWidget(ui_kit.caption(KEYS))
        self.playback = CutsPlayback(model, players, clock=clock, parent=self)
        self.playback.positionChanged.connect(self._position)
        self.playback.segmentChanged.connect(self._segment)
        self.playback.frameReady.connect(self._frame)
        self.playback.playingChanged.connect(self._playing)
        self.buttons["previous"].clicked.connect(self.playback.previous_cut)
        self.buttons["back"].clicked.connect(lambda: self.playback.step(-STEP_MS))
        self.buttons["play"].clicked.connect(self.playback.toggle)
        self.buttons["forward"].clicked.connect(lambda: self.playback.step(STEP_MS))
        self.buttons["next"].clicked.connect(self.playback.next_cut)
        self.go_button.clicked.connect(self.go_to_timeline)
        self.shortcuts = []
        for keys, action in ((("Space",), self.playback.toggle), (("Left",), self.playback.previous_cut),
                             (("Right",), self.playback.next_cut), (("J",), lambda: self.playback.step(-STEP_MS)),
                             (("L",), lambda: self.playback.step(STEP_MS)),
                             (("Return", "Enter"), self.go_to_timeline)):
            for key in keys:
                shortcut = QShortcut(QKeySequence(key), self)
                shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
                shortcut.activated.connect(action)
                self.shortcuts.append(shortcut)
        self._segment(self.playback.index)
        if start_ms:
            self.playback.seek(start_ms)
        self._position(self.playback.position())
        if autoplay:
            self.playback.play()

    # -- showing
    def _segment(self, _index: int) -> None:
        segment = self.playback.segment
        if segment is None:
            self.picture.set_card("The main track has no clips to play.")
            return
        if segment.kind == "gap":
            self.picture.set_card("")
        elif segment.kind == "missing":
            self.picture.set_card(f"'{segment.name}': the media file is missing.")
        elif segment.kind == "image":
            from PySide6.QtGui import QImage
            image = QImage(segment.path)
            self.picture.set_card("" if not image.isNull() else segment.name, None if image.isNull() else image)
        elif segment.kind == "graphic":
            self.picture.set_card(segment.text or segment.name)
        elif segment.kind == "audio":
            self.picture.set_card(f"Sound: {segment.name}")

    def _frame(self, image) -> None:
        segment = self.playback.segment
        if image is not None and segment is not None and segment.kind == "video":
            self.picture.set_image(image)

    def _position(self, at_ms: int) -> None:
        self.strip.set_position(at_ms)
        self.time_label.setText(f"{clock_text(at_ms)} / {clock_text(self.model.duration_ms)}")
        self.picture.set_overlay(self.model.title_at(at_ms))
        self.info.setText(self.cut_text(at_ms))
        cut = self.model.current_cut(at_ms)
        row = self.model.cuts.index(cut) if cut is not None else -1
        if self.cut_list.currentRow() != row:
            self.cut_list.setCurrentRow(row)

    def cut_text(self, at_ms: int) -> str:
        """The line under the strip: the cut just heard (with its reason) and what the playing part has noted."""
        cut = self.model.current_cut(at_ms)
        segment = self.playback.segment
        parts = []
        if cut is not None:
            parts.append(cut.line(self.model.cuts.index(cut) + 1, len(self.model.cuts)))
        elif self.model.cuts:
            parts.append(f"Before the first cut ({len(self.model.cuts)} in all). Right goes to the next cut.")
        else:
            parts.append("This edit has no cuts on its main track.")
        if segment is not None and segment.notes:
            parts.append(f"'{segment.name}': {'; '.join(segment.notes)}.")
        return " ".join(parts)

    def _playing(self, playing: bool) -> None:
        self.buttons["play"].set_icon("pause" if playing else "play")

    # -- the main timeline
    def go_to_timeline(self) -> int | None:
        """Pause and move the main timeline's playhead to the cut just heard (or here, before the first cut)."""
        if self.seek_timeline is None:
            return None
        self.playback.pause()
        at = self.playback.position()
        cut = self.model.current_cut(at)
        target = cut.at_ms if cut is not None else at
        self.seek_timeline(int(target))
        self.info.setText(f"The timeline's playhead is at {clock_text(target)}. " + self.cut_text(at))
        return target

    def done(self, result):
        self.playback.close()
        super().done(result)
        self.closed.emit()

    def closeEvent(self, event):  # noqa: N802 - Qt API
        self.playback.close()
        super().closeEvent(event)


__all__ = ["Cut", "CutStrip", "CutsPlayback", "QtSegmentPlayer", "ReviewCutsWindow", "ReviewModel", "Segment",
           "attach_reasons", "build_model", "build_segments", "main_track"]
