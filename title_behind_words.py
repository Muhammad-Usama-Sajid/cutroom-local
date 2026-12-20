"""Big words behind the speaker in ONE step (the owner's decision 67, 16 November 2026; task BRAIN).

title.behind_speaker (Editor.insert_title_behind_speaker): a big title - the motion look's headline font, high in
the frame - on a new video track, then the speaker's cut-out above it (text_behind.put_title_behind_subject: a copy
of the speaker's clip with the person mask), so the words sit between the picture and the person. One undo for both.
The edit brain uses it on key moments only (the hook headline, a number, a key word): at most 3 a minute, at least
8 s apart, never over recitation (edit_compile); a calm style once, on the title.

The speaker's clip needs a person mask (Isolate Subject) unless a mask record is given - without one the command
refuses in plain words, as title.behind_subject does.
"""

from __future__ import annotations

import math

MAX_WORDS = 4         # Big words: a headline, a number, one key word.
MAX_CHARACTERS = 40
DEFAULT_SIZE = 0.22   # The words' size as a share of the frame's shorter side.
TOP_SHARE = 0.10      # Where the words' block starts (a share of the height): high, behind the head.
GLYPH_SHARE = 0.66    # A bold capital is about this share of the font size wide (kept on the wide side).
LINE_SHARE = 1.25     # One line's height as a share of the font size.


def fitted_lines(words: str, font_size: float, room: float) -> tuple[list[str], float]:
    """The words on ONE line and the font size it fits ``room`` (pixels) at: a second line hides behind the
    speaker's head (natural edit 3, 17 Nov 2026: "HOW EDITORS / M...Y"), and a line too wide for the frame was cut
    by it (natural edit 2: "EDITORS MAKE MONEY" at 158 px on a 720-wide frame)."""
    best = [words]
    longest = len(words)
    return best, math.floor(min(font_size, room / (GLYPH_SHARE * longest)) * 10) / 10  # Rounded down: it fits.


SMALLEST_SHARE = 0.35  # one_drawn_line makes the words at most this much smaller.


def one_drawn_line(graphic: dict, wanted: float = 0.0) -> dict:
    """The title made smaller until it is drawn on ONE line in its box (measured with the real font, when Qt runs):
    the guess of GLYPH_SHARE is short for a wide font - proof run 7 (4 Dec 2026): "PERSONAL BRAND" in Montserrat
    Bold wrapped to two lines, the second hid behind his turban and the review took the effect away. ``wanted``:
    the size asked for - the measure starts there, not at the guess, which is far too small for narrow letters
    (proof run 8: the Urdu "صبر والوں کے لیے" was 92 px by the letter count; it fits one line at 164 px)."""
    from PySide6.QtGui import QGuiApplication
    if QGuiApplication.instance() is None:
        return graphic
    from caption_styles import _widest, drawn_lines
    from effects import graphic_from_dict
    fitted = dict(graphic)
    # The floor stays SMALLEST_SHARE of the guess: a start at ``wanted`` must never stop shrinking sooner (proof run
    # 9: "MAKE MONEY EDITING" stopped at 35 % of 237.6 px, still on two lines, the second behind his turban).
    least = SMALLEST_SHARE * min(float(fitted["font_size"]), wanted or float(fitted["font_size"]))
    if wanted > float(fitted["font_size"]):
        fitted.update(font_size=round(wanted, 1), height=round(wanted * (LINE_SHARE + 0.35), 1))
    def too_big(item) -> bool:  # A second line, or one word wider than the box (it overflows, still one line).
        drawn = graphic_from_dict(item)
        return drawn_lines(drawn) > 1 or _widest(drawn) > float(item["width"])
    while too_big(fitted) and fitted["font_size"] > least:
        size = math.floor(fitted["font_size"] * 0.94 * 10) / 10
        fitted.update(font_size=size, height=round(size * (LINE_SHARE + 0.35), 1))
    return fitted


def insert_title_behind_speaker(self, text: str, start_ms: int, duration_ms: int = 2500,
                                speaker_clip_id: str = "", record: dict | None = None, look: str = "",
                                color: str = "", size: float = 0.0) -> dict:
    """title.behind_speaker: big ``text`` from ``start_ms`` for ``duration_ms`` behind the speaker, in ONE undo
    (the title on a new track, then the speaker's cut-out above it). Returns {"title_clip_id", "cutout_clip_id"}."""
    import command_layer
    import motion_look
    from effects import graphic_from_dict
    words = " ".join(str(text or "").split())
    if not words or len(words) > MAX_CHARACTERS or len(words.split()) > MAX_WORDS:
        raise ValueError(f"Words behind the speaker are short: 1 to {MAX_WORDS} words, at most {MAX_CHARACTERS} "
                         "letters.")
    if type(start_ms) is not int or start_ms < 0 or type(duration_ms) is not int or not 500 <= duration_ms <= 20000:
        raise ValueError("start_ms is whole milliseconds from 0; duration_ms from 500 to 20000.")
    if type(size) not in (int, float) or not 0 <= size <= 0.6:
        raise ValueError("size is a share of the frame's shorter side from 0 to 0.6 (0: the usual size).")
    try:
        chosen = motion_look.look(look or motion_look.DEFAULT_LOOK)
    except ValueError as error:
        raise ValueError(str(error)) from None
    project = self.project
    width, height = float(project.width), float(project.height)
    font_size = wanted = round((size or DEFAULT_SIZE) * min(width, height), 1)
    latin = not motion_look.is_urdu_or_arabic(words)
    shown = words.upper() if latin else words
    lines, font_size = fitted_lines(shown, font_size, 0.90 * width)
    # Inside the 5 % safe margins (the rule "Text keeps the safe margins" refused 4 %: natural edit 2, 17 Nov).
    graphic = {"kind": "text", "text": "\n".join(lines), "x": round(0.05 * width, 1),
               "y": round(TOP_SHARE * height, 1), "width": round(0.90 * width, 1),
               "height": round(font_size * (LINE_SHARE * len(lines) + 0.35), 1),
               "color": color or chosen.palette.get("text", "#ffffff"),
               "font_family": motion_look.family(chosen, "headline", words), "font_size": font_size,
               "bold": latin, "alignment": "center"}
    graphic = one_drawn_line(graphic, wanted)
    # A refusal (no person mask, no speaker under the words ...) leaves the project as it was (17 Nov 2026: the new
    # track and title stayed after a refusal - test_command_stress). On its own the group is the newest step and is
    # dropped whole; inside an outer group (an Auto Edit plan) only what this command added is taken away again.
    nested = bool(getattr(self, "_command_group", ""))
    revision = self.revision
    track = title = ""
    try:
        with command_layer.group(self, "Words behind the speaker"):
            track = self.add_track("Video")
            self._change(lambda project: _just_above_speaker(project, track, start_ms, speaker_clip_id))
            title = self.add_graphic(graphic_from_dict(graphic), track, start_ms, duration_ms, "Words behind")
            cutout = self.put_title_behind_subject(title, speaker_clip_id or None, record)
    except Exception:
        if self.revision != revision:
            if not nested:
                self.discard_last_step()
            else:
                self._change(lambda project: _take_back(project, track, title))
        raise
    return {"title_clip_id": title, "cutout_clip_id": cutout}


def _just_above_speaker(project, track_id: str, at_ms: int, speaker_clip_id: str = "") -> None:
    """Move the words' new track right above the speaker's picture, so his cut-out (right above the words) stays
    under the captions and every other title (natural edit 2, 17 Nov 2026: his cut-out on top hid the captions)."""
    from engines import TRACK_NAME as MOTION
    from text_behind import TRACK_NAME as CUTOUT
    tracks = {track.id: track for track in project.tracks}
    speaker = next((clip for clip in project.clips if clip.id == speaker_clip_id), None) if speaker_clip_id else None
    if speaker is not None:
        under = speaker.track_id
    else:
        playing = [clip.track_id for clip in project.clips
                   if not clip.is_group and clip.track_id != track_id and clip.start_ms <= at_ms < clip.end_ms
                   and project.source(clip.source_id).media_type == "Video"
                   and tracks[clip.track_id].kind == "Video"
                   and not tracks[clip.track_id].name.startswith((MOTION, CUTOUT))]
        order = [track.id for track in project.tracks]
        under = max(playing, key=order.index) if playing else ""
    if not under:
        return
    moved = tracks[track_id]
    project.tracks.remove(moved)
    project.tracks.insert(next(index for index, track in enumerate(project.tracks) if track.id == under) + 1, moved)


def _take_back(project, track_id: str, title_clip_id: str) -> None:
    """Remove what a refused title.behind_speaker added inside an outer group: its title clip, the title's own
    graphic source and its new (now empty) track."""
    title = next((clip for clip in project.clips if clip.id == title_clip_id), None) if title_clip_id else None
    if title is not None:
        project.clips.remove(title)
        if not any(clip.source_id == title.source_id for clip in project.clips):
            project.sources[:] = [source for source in project.sources if source.id != title.source_id]
    if track_id and not any(clip.track_id == track_id for clip in project.clips):
        project.tracks[:] = [track for track in project.tracks if track.id != track_id]


METHODS = {"insert_title_behind_speaker": insert_title_behind_speaker}


def attach(editor_class) -> None:
    """Give the Editor title.behind_speaker (text_behind's put_title_behind_subject must be attached too)."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


__all__ = ["DEFAULT_SIZE", "MAX_WORDS", "attach", "insert_title_behind_speaker"]
