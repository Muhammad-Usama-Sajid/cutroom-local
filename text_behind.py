"""Text Behind the Subject (plan version 2, Phase C; the research's HyperFrames three-layer stack, done natively).

ONE command, title.behind_subject (Editor.put_title_behind_subject): the speaker's video clip is copied above the
title with its person mask (Isolate Subject's mask, subject_isolation.py) and the Subject Isolation effect set to
"remove" the background, so the title sits between the picture and the person. The copy is an ordinary clip on a
new video track right above the title's track, trimmed to the title's time, silent, carrying the speaker's other
effects (Transform, Crop, colour) so the cut-out lines up with the picture under it. One undo removes the track,
the copy and its effect. The speaker's clip needs a person mask first (the clip's own, or a mask record given by
the window after it made one); without the person model the window says so and does nothing.

The check (coverage): the mask's share over the title's box, measured on a few sampled frames of the stored mask
sequence, in plain words - a warning when the person covers too much of the title, never a refusal. The title's
box is mapped into the mask through the picture's fit in the frame (media_engine scales the source to fit and
centres it, the mask the same way); the speaker's Transform is not followed here (a punch-in moves the person a
little - the share is then an estimate).
"""

from __future__ import annotations

from copy import deepcopy
from fractions import Fraction
import math
from pathlib import Path
import struct
import zlib

TRACK_NAME = "Speaker cut-out"
CLIP_LABEL = "Speaker cut-out"
SAMPLES = 9           # Mask frames sampled over the copy for the coverage check.
TOO_MUCH = 0.4        # The person over this share of the title's box: the words may be hard to read.
TITLE_KINDS = ("text", "rectangle", "ellipse", "path", "image", "composition", "null")


# ----------------------------------------------------------------------------- finding the clips
def _video_index(project, track_id: str) -> int:
    """The track's position among the video tracks (higher = on top), -1 for an audio track."""
    videos = [track.id for track in project.tracks if track.kind == "Video"]
    return videos.index(track_id) if track_id in videos else -1


def _is_title(project, clip) -> bool:
    source = project.source(clip.source_id)
    return ((source.media_type == "Graphic" and source.graphic is not None and source.graphic.kind in TITLE_KINDS
             and not clip.is_group) or is_motion_render(project, clip))


def is_motion_render(project, clip) -> bool:
    """A motion graphics render (engine.render_layer: a transparent video on a "Motion graphics" track)."""
    from engines import TRACK_NAME as MOTION
    track = next((item for item in project.tracks if item.id == clip.track_id), None)
    return (track is not None and track.name.startswith(MOTION) and not clip.is_group
            and project.source(clip.source_id).media_type == "Video")


def overlap(title, speaker) -> tuple[int, int]:
    """(start, end) of the time both clips play, end <= start when they never meet."""
    return max(title.start_ms, speaker.start_ms), min(title.end_ms, speaker.end_ms)


def speaker_under(project, title):
    """The video clip that plays under the title: the one on the highest video track below the title's track whose
    time overlaps the title's (the longest overlap wins a tie), or None. Groups, graphics and pictures are passed
    over (a person mask belongs to a video clip)."""
    if not _is_title(project, title):
        raise ValueError("Select a title (a text or graphic clip) to put behind the speaker.")
    title_index = _video_index(project, title.track_id)
    best, best_key = None, None
    for clip in project.clips:
        if clip.id == title.id or clip.is_group or clip.parent_id or not clip.enabled:
            continue
        index = _video_index(project, clip.track_id)
        if index < 0 or index >= title_index:
            continue
        if project.source(clip.source_id).media_type != "Video" or is_motion_render(project, clip):
            continue  # A render below is never the speaker.
        start, end = overlap(title, clip)
        if end <= start:
            continue
        key = (index, end - start)
        if best_key is None or key > best_key:
            best, best_key = clip, key
    return best


# ----------------------------------------------------------------------------- the command
def put_title_behind_subject(self, title_clip_id: str, speaker_clip_id: str | None = None,
                             record: dict | None = None, feather: float | None = None) -> str:
    """Put a title behind the speaker: a copy of the speaker's clip goes on a new video track right above the
    title's track, trimmed to the title's time, with the person mask and the Subject Isolation effect set to remove
    the background (the person stays, the title shows around them). ``speaker_clip_id``: the video clip under the
    title (found by itself when omitted). ``record``: a person mask record (subject_isolation.mask_record) for the
    copy; omitted, the speaker's own mask is used - without either the command refuses in plain words.
    ``feather``: the cut-out's edge softness in pixels (the speaker's own setting or 1.5). Returns the copy's clip
    id. ONE undo."""
    from effects import EFFECT_SPECS, new_effect
    from project import Track, new_id

    def change(project):
        title = project.clip(title_clip_id)
        self._unlocked(project, title.track_id, title)
        if not _is_title(project, title):
            raise ValueError("Select a title (a text or graphic clip) to put behind the speaker.")
        speaker = project.clip(speaker_clip_id) if speaker_clip_id else speaker_under(project, title)
        if speaker is None:
            raise ValueError("No video clip plays under this title. Put the title above the speaker's clip first.")
        if speaker.is_group or speaker.parent_id:
            raise ValueError("Put the title behind a video clip, not a group or a layer of one.")
        source = project.source(speaker.source_id)
        if source.media_type != "Video":
            raise ValueError("Put the title behind a video clip of the speaker (a person mask belongs to video).")
        title_index, speaker_index = _video_index(project, title.track_id), _video_index(project, speaker.track_id)
        if speaker_index < 0 or speaker_index >= title_index:
            raise ValueError("The speaker's clip must be on a video track below the title's track.")
        start, end = overlap(title, speaker)
        if end <= start:
            raise ValueError("The title and the speaker's clip never play at the same time.")
        mask = deepcopy(record) if record is not None else deepcopy(speaker.subject_mask)
        if not isinstance(mask, dict) or not mask:
            raise ValueError("The speaker's clip has no person mask yet. Run Picture and Motion > Isolate Subject "
                             "on it first (it downloads the person model once), then put the title behind the "
                             "speaker.")
        if feather is not None:
            low, high = EFFECT_SPECS["subject"]["ranges"]["feather"]
            if isinstance(feather, bool) or not isinstance(feather, (int, float)) or not low <= feather <= high:
                raise ValueError(f"The edge softness must be a number from {low:g} to {high:g} pixels.")
        # The new track right above the title's track.
        number = 1 + sum(1 for track in project.tracks if track.name.startswith(TRACK_NAME))
        track = Track(new_id(), TRACK_NAME if number == 1 else f"{TRACK_NAME} {number}", "Video")
        position = next(i for i, item in enumerate(project.tracks) if item.id == title.track_id)
        project.tracks.insert(position + 1, track)
        # The copy: the speaker's clip trimmed to the title's time, silent, on the new track.
        self._anchor_fades(speaker)
        copy = deepcopy(speaker)
        copy.id = new_id()
        copy.track_id = track.id
        copy.parent_id, copy.is_group = "", False
        copy.sound = False
        copy.enabled = True
        copy.label = CLIP_LABEL
        offset = start - speaker.start_ms
        copy.start_ms = start
        copy.in_ms += offset if speaker.speed == 1.0 else round(offset * speaker.speed)
        copy.duration_ms = end - start
        copy.effect_offset_ms += offset
        copy.subject_mask = mask
        own = next((effect for effect in speaker.effects if effect.kind == "subject"), None)
        copy.effects = []
        for effect in speaker.effects:
            if effect.kind == "subject":
                continue
            duplicate = deepcopy(effect)
            duplicate.id = new_id()
            copy.effects.append(duplicate)
        cut_out = new_effect("subject")
        cut_out.params["background"] = "remove"
        if own is not None and "feather" in own.params:
            cut_out.params["feather"] = own.params["feather"]
        if feather is not None:
            cut_out.params["feather"] = float(feather)
        copy.effects.insert(0, cut_out)
        project.clips.append(copy)
        return copy.id
    return self._change(change)


METHODS = {"put_title_behind_subject": put_title_behind_subject}


def attach(editor_class) -> None:
    """Give the Editor the title.behind_subject command method."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


# ----------------------------------------------------------------------------- the coverage check
def read_gray_png(path) -> tuple[int, int, list[bytes]]:
    """(width, height, rows) of a PNG read without any add-on: 8-bit grey, grey + alpha, RGB or RGBA (the first
    channel of each pixel), not interlaced - what the mask sequences are. ValueError for anything else."""
    data = Path(path).read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"Not a PNG picture: {path}")
    position, width, height, depth, colour, interlace, parts = 8, 0, 0, 0, 0, 0, []
    while position + 8 <= len(data):
        length = int.from_bytes(data[position:position + 4], "big")
        kind = data[position + 4:position + 8]
        body = data[position + 8:position + 8 + length]
        position += 12 + length
        if kind == b"IHDR":
            width, height, depth, colour, _compression, _filter, interlace = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            parts.append(body)
        elif kind == b"IEND":
            break
    channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(colour)
    if depth != 8 or interlace or channels is None or not width or not height:
        raise ValueError(f"The mask picture has a shape this reader does not know: {path}")
    raw = zlib.decompress(b"".join(parts))
    stride = width * channels
    if len(raw) < height * (stride + 1):
        raise ValueError(f"The mask picture is cut short: {path}")
    rows, previous, position = [], bytearray(stride), 0
    for _row in range(height):
        filter_type = raw[position]
        line = bytearray(raw[position + 1:position + 1 + stride])
        position += 1 + stride
        if filter_type == 1:
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 255
        elif filter_type == 2:
            for i in range(stride):
                line[i] = (line[i] + previous[i]) & 255
        elif filter_type == 3:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + ((left + previous[i]) >> 1)) & 255
        elif filter_type == 4:
            for i in range(stride):
                a = line[i - channels] if i >= channels else 0
                b = previous[i]
                c = previous[i - channels] if i >= channels else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                predicted = a if pa <= pb and pa <= pc else b if pb <= pc else c
                line[i] = (line[i] + predicted) & 255
        elif filter_type != 0:
            raise ValueError(f"The mask picture uses an unknown filter: {path}")
        rows.append(bytes(line[::channels]) if channels > 1 else bytes(line))
        previous = line
    return width, height, rows


def _box_share(path, box: tuple[int, int, int, int]) -> float:
    """The mean mask value (0-1) inside ``box`` = (x0, y0, x1, y1) in mask pixels (end exclusive)."""
    x0, y0, x1, y1 = box
    try:
        import cv2
        image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        if image is not None:
            x1, y1 = min(x1, image.shape[1]), min(y1, image.shape[0])
            if x1 <= x0 or y1 <= y0:
                return 0.0
            return float(image[y0:y1, x0:x1].mean()) / 255.0
    except ImportError:
        pass
    width, height, rows = read_gray_png(path)
    x1, y1 = min(x1, width), min(y1, height)
    if x1 <= x0 or y1 <= y0:
        return 0.0
    total = sum(sum(row[x0:x1]) for row in rows[y0:y1])
    return total / (255.0 * (x1 - x0) * (y1 - y0))


def title_box_in_mask(project, source, graphic, mask_width: int, mask_height: int) -> tuple[int, int, int, int]:
    """The title's box (sequence pixels) as (x0, y0, x1, y1) in the mask's pixels: the picture is scaled to fit the
    frame and centred (media_engine), the mask fits the picture; a box outside the picture is clipped."""
    frame_w, frame_h = max(1, int(project.width)), max(1, int(project.height))
    picture_w, picture_h = int(source.width) or frame_w, int(source.height) or frame_h
    scale = min(frame_w / picture_w, frame_h / picture_h)
    drawn_w, drawn_h = picture_w * scale, picture_h * scale
    offset_x, offset_y = (frame_w - drawn_w) / 2, (frame_h - drawn_h) / 2

    def to_mask(value, offset, drawn, size):
        return int(round(min(1.0, max(0.0, (value - offset) / drawn)) * size))
    x0 = to_mask(float(graphic.x), offset_x, drawn_w, mask_width)
    x1 = to_mask(float(graphic.x) + float(graphic.width), offset_x, drawn_w, mask_width)
    y0 = to_mask(float(graphic.y), offset_y, drawn_h, mask_height)
    y1 = to_mask(float(graphic.y) + float(graphic.height), offset_y, drawn_h, mask_height)
    return x0, y0, x1, y1


def coverage(project, clip_id: str, title_clip_id: str, *, samples: int = SAMPLES) -> dict:
    """How much of the title the person covers: {"share": 0-1 or None, "frames": sampled frames, "warning": the
    plain warning or "", "words": one plain sentence}. ``clip_id`` is the cut-out (or any clip with a person mask)
    and ``title_clip_id`` the title. The mask's share over the title's box is averaged over up to ``samples``
    frames spread over the time both play. A mask that is not on disk gives share None and no warning."""
    import subject_isolation
    clip, title = project.clip(clip_id), project.clip(title_clip_id)
    record = clip.subject_mask
    frames_on_disk = subject_isolation.mask_frames(record) if record else 0
    if not frames_on_disk:
        return {"share": None, "frames": 0, "warning": "",
                "words": "The person mask is not on this PC yet, so the title's coverage was not measured."}
    graphic = project.source(title.source_id).graphic
    box = title_box_in_mask(project, project.source(clip.source_id), graphic, int(record["width"]),
                            int(record["height"]))
    if box[2] <= box[0] or box[3] <= box[1]:
        return {"share": 0.0, "frames": 0, "warning": "",
                "words": "The title sits outside the speaker's picture, so the person never covers it."}
    start, end = overlap(title, clip)
    if end <= start:
        return {"share": 0.0, "frames": 0, "warning": "",
                "words": "The title and the cut-out never play at the same time."}
    rate = Fraction(str(project.fps))
    local_frames = max(1, math.ceil(Fraction(end - start) * rate / 1000))
    first = max(0, math.floor(Fraction(start - clip.start_ms) * rate / 1000))
    count = max(1, min(int(samples), local_frames))
    folder = subject_isolation.mask_folder(record["key"])
    shares, seen = [], set()
    for step in range(count):
        local = first + (step * (local_frames - 1)) // max(1, count - 1) if count > 1 else first
        index = subject_isolation.mask_frame_index(record, clip, project.fps, local)
        if index in seen:
            continue
        seen.add(index)
        path = folder / f"f{index:06d}.png"
        try:
            shares.append(_box_share(path, box))
        except (OSError, ValueError, zlib.error):
            continue
    if not shares:
        return {"share": None, "frames": 0, "warning": "",
                "words": "The person mask's frames could not be read, so the title's coverage was not measured."}
    share = sum(shares) / len(shares)
    frames = len(shares)
    measured = f"measured on {frames} frame{'s' if frames != 1 else ''}"
    percent = f"{share * 100:.0f} %"
    if share >= TOO_MUCH:
        warning = (f"The speaker covers about {percent} of the title's box ({measured}): the words may be hard "
                   "to read. Move the title, make it bigger or shorten it.")
        return {"share": share, "frames": frames, "warning": warning, "words": warning}
    return {"share": share, "frames": frames, "warning": "",
            "words": f"The speaker covers about {percent} of the title's box ({measured}): the words stay readable."}


__all__ = ["CLIP_LABEL", "METHODS", "SAMPLES", "TOO_MUCH", "TRACK_NAME", "attach", "coverage", "overlap",
           "put_title_behind_subject", "read_gray_png", "speaker_under", "title_box_in_mask"]
