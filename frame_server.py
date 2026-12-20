"""Persistent decoders for paused frames (order of work step 8; Continue Build Instructions section 7: "keep a
persistent decoder per active clip instead of starting FFmpeg per frame - the top remaining speed task for
scrubbing").

A paused frame used to make FFmpeg open the source, seek to the keyframe before the frame and decode every frame
from there (on phone and OBS footage, with a keyframe every 1-8 s, most of a paused frame's time), again for every
scrub step. Here each source stays open in this process (PyAV, built on the same FFmpeg libraries as Cutroom's
FFmpeg), decoding continues from where the previous request stopped, and the latest frames are kept.

render_frame hands the few decoded frames around the requested one to the paused frame's filter graph, timed
from the clip's In point exactly as FFmpeg's seek and the graph's tick restore would time them: in this process
(frame_graph.py, no FFmpeg start at all) or, when the graph needs FFmpeg's command line, as a small raw-video NUT
file (``-itsoffset`` restores the offset exactly; the colour description is passed as decoder options). The graph
is otherwise unchanged (CFR selection, effects, compositing), so the pixels are identical; tests and a sweep over
every command's test project compare the paths frame by frame. Only clips the paused path already seeks are
served (verified 8-bit formats, speed 1, not near the clip's end); sources that are rotated, HDR, colour-converted
(a camera log or Rec.2020, colour_management.py) or not decoded bit-exactly by both builds keep FFmpeg's own
decoding.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from fractions import Fraction
import logging
import math
import os
from pathlib import Path
import tempfile
import threading
import time

ENABLED = True  # Preferences and tests turn it off: render_frame then decodes in FFmpeg as before.
MAX_DECODERS = 3  # Open decoders (one per clip under the playhead); the least recently used closes first.
# Decoded frames kept per source: about 15 at 1080p, 4 at 4K (a sweep over every command's test project held 617 MB
# with 160 MB per source - too much next to FFmpeg on an 8 GB laptop).
KEEP_BYTES = 48 * 1024 * 1024
FORWARD_LIMIT_S = 1.5  # Further ahead than this, seeking (to the keyframe before the frame) is usually faster.
# After a seek, the frames between the keyframe and the asked range that no other frame is built on (H.264 /
# HEVC non-reference frames) are not decoded at all. Every frame the run would keep for scrubbing back
# (KEEP_BYTES worth before the range, at least SKIP_MARGIN_S) is decoded as before. See SourceDecoder._decoded.
SKIP_NONREF = True
SKIP_MARGIN_S = 0.5
# A decoder unused this long closes (its memory and file handle are released): checked by the next paused frame
# and, after the last one, by a timer every IDLE_CHECK_S while any decoder is open (_arm_idle_timer).
IDLE_CLOSE_S = 60.0
IDLE_CHECK_S = 30.0
EXACT_CODECS = {"h264", "hevc"}  # Bit-exact decoders by their standards (the same in both FFmpeg builds).
_LOG = logging.getLogger("cutroom.frame_server")
STATS = {"served": 0, "ffmpeg": 0}  # Clips served from decoded frames / left to FFmpeg (tests, the profile).

# FFmpeg's names for the colour enums (AVColorRange, AVColorSpace, AVColorPrimaries, AVColorTransferCharacteristic,
# AVChromaLocation); unspecified values are not passed, exactly as the source decoder leaves them.
_RANGES = {1: "tv", 2: "pc"}
_SPACES = {0: "gbr", 1: "bt709", 4: "fcc", 5: "bt470bg", 6: "smpte170m", 7: "smpte240m", 8: "ycgco", 9: "bt2020nc",
           10: "bt2020c", 11: "smpte2085", 12: "chroma-derived-nc", 13: "chroma-derived-c", 14: "ictcp"}
_PRIMARIES = {1: "bt709", 4: "bt470m", 5: "bt470bg", 6: "smpte170m", 7: "smpte240m", 8: "film", 9: "bt2020",
              10: "smpte428", 11: "smpte431", 12: "smpte432", 22: "jedec-p22"}
_TRANSFERS = {1: "bt709", 4: "gamma22", 5: "gamma28", 6: "smpte170m", 7: "smpte240m", 8: "linear", 9: "log100",
              10: "log316", 11: "iec61966-2-4", 12: "bt1361e", 13: "iec61966-2-1", 14: "bt2020-10",
              15: "bt2020-12", 17: "smpte428"}
_CHROMA = {1: "left", 2: "center", 3: "topleft", 4: "top", 5: "bottomleft", 6: "bottom"}


def _open_shared(path: str):
    """The file for reading, opened so Windows still lets the owner delete, rename or replace it while a decoder
    keeps it open (FILE_SHARE_DELETE; an ordinary open would lock the file until the decoder closes)."""
    if os.name != "nt":
        return open(path, "rb")
    import ctypes
    from ctypes import wintypes
    import msvcrt
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel32.CreateFileW
    create.restype = ctypes.c_void_p
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                       wintypes.DWORD, ctypes.c_void_p]
    generic_read, share_all, open_existing, normal = 0x80000000, 0x1 | 0x2 | 0x4, 3, 0x80
    handle = create(str(path), generic_read, share_all, None, open_existing, normal, None)
    if handle is None or handle == ctypes.c_void_p(-1).value:
        raise OSError(ctypes.get_last_error(), "The media file could not be opened", str(path))
    descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    return os.fdopen(descriptor, "rb", buffering=1 << 20)


def available() -> bool:
    try:
        import av  # noqa: F401
        return True
    except ImportError:
        return False


def _rescale(value: int | Fraction, source: Fraction, target: Fraction) -> int:
    """FFmpeg's av_rescale_q (round to nearest, halves away from zero)."""
    exact = Fraction(value) * source / target
    whole = math.floor(abs(exact) + Fraction(1, 2))
    return whole if exact >= 0 else -whole


class Ineligible(Exception):
    """This source or clip keeps the FFmpeg decoding path."""


class SourceDecoder:
    """One open source: decoding goes on from the last request; the latest frames are kept (one run of
    consecutive frames from the last seek on, so any requested range inside it is complete)."""

    def __init__(self, path: str):
        import av
        self.path = path
        self.stamp = _stamp(path)
        self.lock = threading.RLock()
        self.used = time.monotonic()
        self._file = _open_shared(path)
        try:
            self.container = av.open(self._file, mode="r")
        except Exception:
            self._file.close()
            raise
        streams = self.container.streams.video
        if not streams:
            self._close_now()
            raise Ineligible("no picture stream")
        self.stream = streams[0]
        context = self.stream.codec_context
        self.codec = context.name
        if self.codec not in EXACT_CODECS:
            self._close_now()
            raise Ineligible(f"{self.codec} is not on the bit-exact list")
        self.stream.thread_type = "AUTO"
        self.time_base = Fraction(self.stream.time_base)
        self.start_us = self.container.start_time or 0
        self.rate = float(self.stream.average_rate or self.stream.guessed_rate or 30)
        try:  # One decoded frame's bytes (what KEEP_BYTES means in frames): an empty frame of the stream's format.
            self.frame_bytes = _size(av.VideoFrame(context.width, context.height, context.pix_fmt or "yuv420p"))
        except (ValueError, TypeError, AttributeError):
            self.frame_bytes = max(1, context.width * context.height * 3 // 2)
        self.run: list = []  # Consecutive decoded frames, presentation order.
        self.run_bytes = 0
        self.ended = False
        self.closed = self.closing = False
        self._frames = None  # The decoding iterator (None: seek first).
        self.seeks = 0  # For tests and the profile: how often the decoder had to seek.
        self.skipped = 0  # For tests and the profile: packets handed to the decoder with its NONREF discard on.
        self.decoded = 0  # For tests and the profile: frames the decoder gave back.
        self._disorder = False  # A decoded frame came out of presentation order since the last seek.

    def close(self) -> None:
        """Close the file - at once when no frame is being decoded, otherwise by the decoding thread when it is
        done (a closed file never disappears under a running decode). ``closing`` is set before the wait for
        the lock: a decode finishing meanwhile then sees it and closes (set after a failed wait, it was missed
        and the decoder stayed open until garbage collection)."""
        self.closing = True
        if self.lock.acquire(timeout=0.05):
            try:
                self._close_now()
            finally:
                self.lock.release()

    def _close_now(self) -> None:
        self.closing = False
        if getattr(self, "closed", False):
            return
        self.closed = True
        self.run, self.run_bytes, self._frames = [], 0, None
        for item in (getattr(self, "container", None), getattr(self, "_file", None)):
            try:
                if item is not None:
                    item.close()
            except Exception:  # noqa: BLE001 - closing a broken file
                pass

    def _seek(self, pts: int, skip_before: int | None = None) -> None:
        self.container.seek(max(0, pts), stream=self.stream, backward=True, any_frame=False)
        self._frames = self._decoded(skip_before)
        self.run, self.run_bytes, self.ended, self._disorder = [], 0, False, False
        self.seeks += 1

    def _decoded(self, skip_before: int | None):
        """The frames from the last seek on, in presentation order. With ``skip_before`` (a pts), the packets
        before it go to the decoder with its NONREF discard on: a frame nothing else is built on is not decoded
        at all, and the frames that are decoded come out exactly as without it (nothing was built on the skipped
        ones). The frames before ``skip_before`` may then have gaps: _frames_around never keeps them."""
        context = self.stream.codec_context
        skipping = False
        previous = None
        try:
            for packet in self.container.demux(self.stream):
                skip = skip_before is not None and packet.pts is not None and packet.pts < skip_before
                if skip != skipping:
                    context.skip_frame = "NONREF" if skip else "DEFAULT"
                    skipping = skip
                if skip:
                    self.skipped += 1
                for frame in packet.decode():
                    self.decoded += 1
                    if previous is not None and frame.pts is not None and frame.pts <= previous:
                        self._disorder = True
                    previous = frame.pts
                    yield frame
        finally:
            if skipping:
                context.skip_frame = "DEFAULT"

    def _next(self, keep_from: int):
        """Decode one more frame. Over the memory budget, the oldest frames go - never the last one at or before
        ``keep_from`` (the start of the range being served) or anything after it."""
        try:
            frame = next(self._frames)
        except StopIteration:
            self.ended = True
            return None
        if frame.pts is None:
            raise Ineligible("a frame without a timestamp")
        # Any display matrix: FFmpeg's command line applies it on input (autorotate turns and also flips the
        # picture; refusing rotation alone served a vertically flipped file upside-down, found 2026-11-06).
        if frame.side_data.get("DISPLAYMATRIX") is not None or round(getattr(frame, "rotation", 0) or 0) % 360:
            raise Ineligible("a display matrix (rotated or flipped picture)")
        self.run.append(frame)
        self.run_bytes += _size(frame)
        while self.run_bytes > KEEP_BYTES and len(self.run) > 2 and self.run[1].pts <= keep_from:
            self.run_bytes -= _size(self.run.pop(0))
        return frame

    def _skip_before(self, first_pts: int) -> int | None:
        """The pts before which non-reference frames are skipped after a seek, or None. Only frames the run
        would throw away anyway are skipped: it keeps KEEP_BYTES of frames before the range (0.5 s of 1080p,
        several seconds of 360p), at least SKIP_MARGIN_S; from there on every frame is decoded, as before."""
        if not SKIP_NONREF:
            return None
        kept_s = KEEP_BYTES / max(1, self.frame_bytes) / max(1.0, self.rate)
        return first_pts - int(max(SKIP_MARGIN_S, kept_s) / self.time_base)

    def _decode_to(self, first_pts: int, last_pts: int, cancel_event) -> None:
        """Decode on until a frame after ``last_pts`` is in the run (or the file ends)."""
        while not self.ended and (not self.run or self.run[-1].pts <= last_pts):
            if cancel_event is not None and cancel_event.is_set():
                from media_engine import RenderCancelled
                raise RenderCancelled("Paused frame cancelled.")
            self._next(first_pts)

    def _seek_and_decode(self, first_pts: int, last_pts: int, cancel_event, skip_before: int | None) -> bool:
        """Seek to the keyframe before ``first_pts`` and decode up to ``last_pts``. With ``skip_before`` the
        non-reference frames before it are skipped (_decoded); False then means the run cannot be trusted and
        the caller decodes again without skipping: no decoded frame lies in [skip_before, first_pts] (the frame
        before the range could be a skipped one), or a frame came out of order (a decoder guessing its reorder
        depth from frames it no longer sees). Otherwise the frames before ``skip_before`` are dropped: they may
        have gaps, and a later request inside them seeks again."""
        self._seek(first_pts, skip_before)
        first = self._next(first_pts)
        if first is not None and first.pts > first_pts:
            # Landed after the range (an open GOP or a seek index gap): from one second earlier.
            self._seek(first_pts - int(1 / self.time_base), skip_before)
            self._next(first_pts)
        self._decode_to(first_pts, last_pts, cancel_event)
        if skip_before is None:
            return True
        if self._disorder:
            return False
        if not any(skip_before <= frame.pts <= first_pts for frame in self.run):
            return False
        while self.run and self.run[0].pts < skip_before:
            self.run_bytes -= _size(self.run.pop(0))
        return True

    def frames_around(self, first_pts: int, last_pts: int, cancel_event=None) -> list:
        """The decoded frames from the last one at or before ``first_pts`` to the first one after ``last_pts``
        (fewer at the end of the file), in presentation order."""
        with self.lock:
            if self.closed:
                raise Ineligible("the decoder was closed (another project)")
            self.used = time.monotonic()
            try:
                return self._frames_around(first_pts, last_pts, cancel_event)
            finally:
                if self.closing:
                    self._close_now()

    def _frames_around(self, first_pts: int, last_pts: int, cancel_event) -> list:
        """frames_around under the lock."""
        covered = (self.run and self.run[0].pts <= first_pts
                   and (self.run[-1].pts > last_pts or self.ended))
        if not covered:
            ahead = (self.run and self._frames is not None and not self.ended and self.run[0].pts <= first_pts
                     and (last_pts - self.run[-1].pts) * self.time_base <= FORWARD_LIMIT_S)
            if ahead:
                self._decode_to(first_pts, last_pts, cancel_event)
            else:
                skip_before = self._skip_before(first_pts)
                if not self._seek_and_decode(first_pts, last_pts, cancel_event, skip_before):
                    self._seek_and_decode(first_pts, last_pts, cancel_event, None)
        frames = self.run
        start = max((index for index, frame in enumerate(frames) if frame.pts <= first_pts), default=None)
        if start is None:
            raise Ineligible("the range starts before the decoded frames")
        stop = next((index for index, frame in enumerate(frames) if frame.pts > last_pts), len(frames) - 1)
        return frames[start:stop + 1]

    @staticmethod
    def colour_options(frame) -> list[str]:
        """Decoder options that give the raw frames the colour description the source decoder gave them."""
        options = []
        for option, names, value in (
                ("-color_range", _RANGES, getattr(frame, "color_range", None)),
                ("-colorspace", _SPACES, getattr(frame, "colorspace", None)),
                ("-color_primaries", _PRIMARIES, getattr(frame, "color_primaries", None)),
                ("-color_trc", _TRANSFERS, getattr(frame, "color_trc", None)),
                ("-chroma_sample_location", _CHROMA, getattr(frame, "chroma_location", None))):
            value = int(value) if value is not None else 0
            if value in names:
                options += [option, names[value]]
        return options


def _size(frame) -> int:
    return sum(plane.buffer_size for plane in frame.planes)


def _stamp(path) -> tuple:
    status = os.stat(path)
    return status.st_size, status.st_mtime_ns


class DecoderPool:
    def __init__(self):
        self._decoders: OrderedDict[str, SourceDecoder] = OrderedDict()
        self._refused: dict[tuple, str] = {}
        self._lock = threading.Lock()

    def get(self, path: str, clip_id: str = "") -> SourceDecoder:
        """The decoder for ``clip_id`` on ``path``: one per clip, not per file, because two clips of one source in
        one frame (a picture in picture, a split screen) read far-apart ranges and would seek twice per paused
        frame with a shared decoder (review of 164911f, item 82)."""
        file_key = os.path.normcase(os.path.abspath(path))
        key = (file_key, clip_id)
        stamp = _stamp(path)
        with self._lock:
            if (file_key, stamp) in self._refused:
                raise Ineligible(self._refused[(file_key, stamp)])
            decoder = self._decoders.get(key)
            if decoder is not None and decoder.stamp != stamp:  # The file changed: open it again.
                decoder.close()
                decoder = None
                self._decoders.pop(key, None)
            if decoder is None:
                try:
                    decoder = SourceDecoder(path)
                except Ineligible as reason:
                    self._refused[(file_key, stamp)] = str(reason)
                    raise
                self._decoders[key] = decoder
                while len(self._decoders) > MAX_DECODERS:
                    _key, old = self._decoders.popitem(last=False)
                    old.close()
            self._decoders.move_to_end(key)
            return decoder

    def close_idle(self, seconds: float | None = None) -> None:
        """Close the decoders nobody used for ``seconds`` (IDLE_CLOSE_S as it stands now, if not given; their
        memory and file handles go back)."""
        now = time.monotonic()
        limit = IDLE_CLOSE_S if seconds is None else seconds
        with self._lock:
            idle = [key for key, decoder in self._decoders.items() if now - decoder.used > limit]
            decoders = [self._decoders.pop(key) for key in idle]
        for decoder in decoders:
            decoder.close()

    def refuse(self, path: str, reason: str) -> None:
        file_key = os.path.normcase(os.path.abspath(path))
        with self._lock:
            self._refused[(file_key, _stamp(path))] = reason
            keys = [key for key in self._decoders if key[0] == file_key]
            decoders = [self._decoders.pop(key) for key in keys]
        for decoder in decoders:
            decoder.close()

    def close_all(self) -> None:
        with self._lock:
            decoders, self._decoders = list(self._decoders.values()), OrderedDict()
            self._refused.clear()
        for decoder in decoders:
            decoder.close()
        _cancel_idle_timer()  # Nothing is open: the next paused frame arms it again.


POOL = DecoderPool()
_IDLE = {"timer": None, "lock": threading.Lock()}  # The pending idle check, if any.


def _arm_idle_timer() -> None:
    """Start the idle check unless one is pending: a daemon timer that closes the decoders nobody used for
    IDLE_CLOSE_S and re-arms itself while any decoder is open, so after scrubbing stops they close on their own
    (before 2026-11-06 only the next paused frame closed them: up to MAX_DECODERS x KEEP_BYTES stayed open
    for as long as the project)."""
    with _IDLE["lock"]:
        if _IDLE["timer"] is not None:
            return
        _IDLE["timer"] = timer = threading.Timer(IDLE_CHECK_S, _idle_check)
        timer.daemon = True
        timer.start()


def _cancel_idle_timer() -> None:
    with _IDLE["lock"]:
        timer, _IDLE["timer"] = _IDLE["timer"], None
    if timer is not None:
        timer.cancel()


def _idle_check() -> None:
    with _IDLE["lock"]:
        _IDLE["timer"] = None
    try:
        POOL.close_idle()
    finally:
        if POOL._decoders:
            _arm_idle_timer()


def _write_nut(frames, path: Path, time_base: Fraction, shift: int, aspect=None) -> None:
    """The frames as raw video in NUT, timestamps shifted by ``shift`` ticks (NUT has no negative timestamps)."""
    import av
    output = av.open(str(path), "w", format="nut")
    try:
        stream = output.add_stream("rawvideo")
        first = frames[0]
        stream.width, stream.height, stream.pix_fmt = first.width, first.height, first.format.name
        stream.time_base = time_base
        stream.codec_context.time_base = time_base
        if aspect:
            stream.codec_context.sample_aspect_ratio = aspect
        for frame in frames:
            original = frame.pts
            frame.pts = original + shift
            try:
                for packet in stream.encode(frame):
                    output.mux(packet)
            finally:
                frame.pts = original
        for packet in stream.encode(None):
            output.mux(packet)
    finally:
        output.close()


def _start_us(path: Path) -> int:
    import av
    with av.open(str(path)) as container:
        return container.start_time or 0


@dataclass
class Decoded:
    """One seeked clip's frames for a paused frame: the decoder's own frames (shared; their timestamps are only
    moved while they are handed on, under ``lock``), timed from the clip's In point: delivered time = pts -
    origin, in ``time_base``."""
    frames: list
    time_base: Fraction
    origin: int
    frame_rate: Fraction
    aspect: Fraction | None
    lock: object


def _decode(clip, source, entry, out_tb: Fraction, cancel_event) -> Decoded:
    """The frames around the paused frame of one seeked clip; Ineligible keeps FFmpeg's decoding."""
    local_index, seek_ms, seek_ticks = entry
    decoder = POOL.get(source.path, clip.id)
    tb = decoder.time_base
    if seek_ticks != int(Fraction(seek_ms, 1000) / tb):
        raise Ineligible("a different source clock than the one the seek was verified with")
    # Delivered timestamps of FFmpeg's "-noaccurate_seek -ss In": pts - (start time + In), rounded to ticks.
    offset = _rescale(decoder.start_us + clip.in_ms * 1000, Fraction(1, 1_000_000), tb)
    # Plus the seek's ticks (which the graph then does not add): timed from the clip's original In point.
    origin = offset - seek_ticks
    # CFR then picks output slot ``local_index``; the frames around it (one slot of margin each side) contain
    # FFmpeg's own choice.
    first = origin + math.floor((local_index - 1) * out_tb / tb)
    last = origin + math.ceil((local_index + 1) * out_tb / tb)
    frames = decoder.frames_around(first, last, cancel_event)
    if len(frames) < 2:
        raise Ineligible("too close to the end of the file")
    stream = decoder.stream
    rate = Fraction(stream.guessed_rate or stream.average_rate or 0)
    aspect = stream.codec_context.sample_aspect_ratio
    return Decoded(frames, tb, origin, rate, Fraction(aspect) if aspect else None, decoder.lock)


def cli_arguments(decoded: Decoded, folder: Path, temporary_paths: list) -> list[str]:
    """Input arguments that give FFmpeg's command line the same frames: a raw-video NUT file in ``folder``."""
    tb, origin, frames = decoded.time_base, decoded.origin, decoded.frames
    lowest = min(frame.pts for frame in frames) - origin
    # NUT has no negative timestamps: shift by whole multiples of the time base's numerator in seconds, which are
    # exact in microseconds (the unit of -itsoffset), so the shift is undone without rounding. The NUT muxer may
    # choose a finer time base; times stay exact, which is why the graph gets frames already timed from the In.
    shift = max(1, math.ceil(-lowest * tb) + 1) * tb.denominator
    shift_us = _rescale(shift, tb, Fraction(1, 1_000_000))
    if Fraction(shift_us, 1_000_000) != shift * tb:
        raise Ineligible("the time base cannot be shifted exactly")
    descriptor, name = tempfile.mkstemp(prefix=".cutroom-decoded-", suffix=".nut", dir=folder)
    os.close(descriptor)
    path = Path(name)
    temporary_paths.append(path)
    with decoded.lock:  # Writing shifts each frame's timestamp for a moment; the frames stay the decoder's.
        _write_nut(frames, path, tb, shift - origin, decoded.aspect)
    # ffmpeg: ts_offset = itsoffset - start_time; chosen so the delivered timestamps are exactly pts - origin.
    itsoffset_us = _start_us(path) - shift_us
    sign, whole = ("-" if itsoffset_us < 0 else ""), abs(itsoffset_us)
    return ["-itsoffset", f"{sign}{whole // 1_000_000}.{whole % 1_000_000:06d}",
            *SourceDecoder.colour_options(frames[0]), "-f", "nut", "-i", str(path)]


def prepare(snapshot, preroll: dict, cancel_event=None) -> dict:
    """{clip id: Decoded} for the paused frame's seeked video clips the persistent decoders serve; the others are
    left out (FFmpeg decodes them). ``preroll`` is visual_frame_snapshot's {clip id: (local frame, seek ms, seek
    ticks)} for this snapshot (In points already moved by the seek)."""
    if not ENABLED or not isinstance(preroll, dict) or not available():
        return {}
    import media_engine as engine
    POOL.close_idle()
    result = {}
    out_tb = 1 / Fraction(snapshot.frame_rate)
    for clip in snapshot.clips:
        entry = preroll.get(clip.id)
        if entry is None or not entry[1] or getattr(clip, "speed", 1.0) != 1.0 or clip.is_group:
            continue
        source = snapshot.source(clip.source_id)
        # A source with a colour transform (HDR, a camera log, Rec.2020: plan v2 C20) keeps FFmpeg's own decoding.
        if source.media_type != "Video" or engine.source_colour_filters(source):
            continue
        try:
            result[clip.id] = _decode(clip, source, entry, out_tb, cancel_event)
            STATS["served"] += 1
            continue
        except Ineligible as reason:
            _LOG.debug("Paused frame of %s decoded by FFmpeg: %s", source.path, reason)
        except engine.RenderCancelled:
            raise
        except Exception as error:  # noqa: BLE001 - any decoder problem: this source keeps the FFmpeg path
            _LOG.warning("The persistent decoder could not read %s (%s); FFmpeg decodes it.", source.path, error)
            try:
                POOL.refuse(source.path, str(error))
            except OSError:
                pass
        STATS["ffmpeg"] += 1
    if POOL._decoders:
        _arm_idle_timer()
    return result


__all__ = ["ENABLED", "POOL", "Decoded", "DecoderPool", "Ineligible", "SourceDecoder", "available", "cli_arguments",
           "prepare"]
