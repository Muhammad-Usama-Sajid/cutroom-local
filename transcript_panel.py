"""The Transcript panel (UI_GAP_LIST.md row 15, docs/STEP16_BATCH2.md section 3): edit a talk like a document.

The panel shows the words spoken in the sequence, in the order they play, in paragraphs. The words come from each
clip's media transcript (its word timings, or its lines when it has no word timings: then the line's time is shared
out among its words). A word is shown when the middle of it is inside the part of the media the clip uses, at the
time the clip plays it (its In, its start on the timeline and its speed). A switched-off clip, a muted track and a
picture clip whose sound was unlinked add no words, so every word shown is a word you hear. A new paragraph starts
at a pause of 1.5 s or more, when another speaker starts ("Amina: ..." in the transcript, or a speaker turn found
by Detect Speakers, speakers.py; Rename speaker names it), or at the end of a sentence once a paragraph is long.

While the sequence plays, the spoken word lights up. Click a word to go to it. Drag across words, Shift+click or
Ctrl+click to select them, then press Delete (or Remove) to cut them out: the window runs timeline.extract_many with
the selected words' times, joined where they touch and set on frame boundaries, so the rest closes up in one undo
step. A pause longer than 0.7 s shows as a chip [· · ·] that is selected like a word; "Remove pauses longer than"
shortens every such pause at once, keeping 0.15 s of silence on each side so the speech still breathes. Filler
words (um, uh, and their Urdu and Hindi kin) are underlined. Find selects every match. Make captions turns the
selection, or every word, into captions through the window's captions-from-transcript path. Media on the timeline
with no transcript gets a line with a Transcribe button.

The panel never changes the project itself: it asks the window to run one command (commandRequested). It never
cuts a protected part of the media (recitation, quotations): such a cut is refused with the editor's own sentence.

A one-hour talk has about 9 000 words, so the words are drawn, not built from widgets: one list row per paragraph,
painted from a word layout that is worked out once per width. Building takes a small part of a second, and moving
the playhead repaints two words and never rebuilds anything.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
import unicodedata

from PySide6.QtCore import QAbstractListModel, QEvent, QModelIndex, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QDoubleSpinBox, QHBoxLayout, QLabel, QLineEdit, QListView, QPushButton, QSizePolicy,
    QStyledItemDelegate, QToolButton, QToolTip, QVBoxLayout, QWidget,
)

from flow_layout import FlowLayout
from project import Editor
from speech_cleanup import filler_candidates, filler_words, normalize
from subtitles import speaker_of, tidy_caption_timing
from timecode import format_tc, frame_of, ms_of, time_display
from ui_theme import COLORS, color as theme_color

PAUSE_CHIP_MS = 700          # A pause longer than this between two words shows as a chip.
PARAGRAPH_PAUSE_MS = 1500    # A pause this long or longer starts a new paragraph.
PAUSE_KEEP_MS = 150          # Removing a pause keeps this much silence on each side.
LONG_PARAGRAPH_WORDS = 120   # After this many words a paragraph ends at the next sentence end.
SENTENCE_END = ".?!۔؟।"      # Latin, Urdu / Arabic and Hindi sentence ends.
PAUSE_TEXT = "[· · ·]"
CHIP_TEXT = "· · ·"
QUIET_KINDS = ("music", "effects", "ambience")  # Sound kinds that are never offered for transcribing.
MAX_MISSING_LINES = 3
JOINER = "\u2060"  # Holds a word with a space inside together while lines are made (not a space).
MIN_PAUSE_S, MAX_PAUSE_S = 0.4, 10.0

EMPTY_SEQUENCE = "The sequence is empty. Put a talk on the timeline and its words show here."
NO_TRANSCRIPT_YET = ("Transcribe the talk to see its words here. Then click a word to go to it, or select words and "
                     "press Delete to cut them out.")
NO_WORDS_IN_CLIPS = "No spoken words fall inside the clips on the timeline."
NOTHING_SELECTED = "Select words first: click a word, or drag across several, then press Delete."
NO_PAUSES = "No pause is longer than {seconds} s, so nothing was removed."
NOTHING_TO_CAPTION = "There are no words to make captions from."
NO_MATCH = "No word matches."


# ----- the words of the sequence

@dataclass(slots=True)
class Token:
    """One word, or one pause chip, as the panel shows it. Times are sequence times (ms)."""
    kind: str             # "word" or "pause"
    text: str
    start_ms: int         # A pause: the silence between its two words.
    end_ms: int
    clip_id: str
    source_id: str
    source_ms: int        # Where it starts in the media.
    norm: str = ""        # The word as search compares it (speech_cleanup.normalize).
    filler: bool = False
    estimated: bool = False  # Its time was shared out from a transcript line without word timings.
    speaker: str = ""
    direction: str = ""   # "L" or "R": the first letter with a direction; "" when it has none.
    paragraph: int = 0
    run: int = 0          # Tokens of one run play straight on: one clip, or clips that touch on one track.
    line: int = -1        # The media transcript line (cue) it belongs to; -1 for none.


@dataclass(slots=True)
class Paragraph:
    """Tokens first..last-1 of the transcript."""
    first: int
    last: int
    start_ms: int
    speaker: str
    rtl: bool


@dataclass(slots=True)
class Transcript:
    tokens: list
    paragraphs: list
    missing: list         # (source id, file name) of media on the timeline that has no transcript, in time order.
    has_clips: bool


@dataclass(slots=True)
class _Said:
    """One word of a media file's transcript, in media time."""
    start: int
    end: int
    text: str
    norm: str
    speaker: str
    estimated: bool
    direction: str
    line: int
    filler: bool = False


def strong_direction(text: str) -> str:
    """"R" when the first letter with a direction is Urdu, Arabic, Persian or Hebrew, "L" for Latin or Hindi, ""
    when the text has no such letter (numbers, punctuation)."""
    for character in text:
        kind = unicodedata.bidirectional(character)
        if kind in ("R", "AL"):
            return "R"
        if kind == "L":
            return "L"
    return ""


def _shared_by_letters(start: int, end: int, parts: list[str]) -> list[tuple[int, int]]:
    """The time from start to end shared among words by their length (a line without word timings)."""
    total = sum(len(part) for part in parts) or 1
    span, used, times = max(0, end - start), 0, []
    for part in parts:
        first = start + span * used // total
        used += len(part)
        times.append((first, start + span * used // total))
    return times


def _media_key(source) -> int:
    return hash((tuple(map(tuple, source.transcript_words or ())), tuple(map(tuple, source.transcript or ())),
                 repr(getattr(source, "speakers", None) or {})))


def _turn_speakers(source, said: list[_Said]) -> None:
    """Words with no "Name:" in the transcript take the name of the detected speaker turn (Source.speakers,
    speakers.py) that holds their middle, so a new paragraph starts at every speaker turn."""
    record = getattr(source, "speakers", None) or {}
    turns = record.get("turns") or [] if isinstance(record, dict) else []
    if not turns:
        return
    names = list(record.get("names") or [])
    starts = [int(turn[0]) for turn in turns]
    for word in said:
        if word.speaker:
            continue
        middle = (word.start + word.end) // 2
        index = bisect_right(starts, middle) - 1
        if index >= 0 and middle < int(turns[index][1]):
            speaker = int(turns[index][2])
            word.speaker = names[speaker] if speaker < len(names) else f"Speaker {speaker + 1}"


def _media_words(source, fillers) -> tuple[list[int], list[_Said], int]:
    """(the start of each word, the words, the longest word's length) of a media file's transcript, in media time
    and in order."""
    cues = source.transcript or []
    said: list[_Said] = []
    if source.transcript_words:
        cue_starts = [int(cue[0]) for cue in cues]
        names = [speaker_of(str(cue[2]))[0] for cue in cues]
        for start, end, text in source.transcript_words:
            text = " ".join(str(text).split())
            if not text:
                continue
            start, end = int(start), int(end)
            line = bisect_right(cue_starts, start) - 1
            if line >= 0 and start >= int(cues[line][1]):
                line = -1
            said.append(_Said(start, max(start, end), text, normalize(text), names[line] if line >= 0 else "",
                              False, strong_direction(text), line))
    else:
        for line, (start, end, text) in enumerate(cues):
            speaker, words = speaker_of(str(text))
            parts = words.split()
            for (first, last), part in zip(_shared_by_letters(int(start), int(end), parts), parts):
                said.append(_Said(first, last, part, normalize(part), speaker, True, strong_direction(part), line))
    said.sort(key=lambda word: word.start)
    _turn_speakers(source, said)
    for first, last, _kind, _text in filler_candidates([(index, index, word.text) for index, word in enumerate(said)],
                                                         fillers):
        for index in range(first, last + 1):
            said[index].filler = True
    return [word.start for word in said], said, max((word.end - word.start for word in said), default=0)


def _heard(clip, track, source) -> bool:
    """True when the clip's sound plays: a top-level, switched-on clip of a video or sound file on a track that is
    not muted (a picture clip whose sound was unlinked plays none of its own)."""
    return not (clip.is_group or clip.parent_id or not clip.enabled or track.muted or not source.has_audio
                or source.media_type not in ("Video", "Audio") or (track.kind == "Video" and not clip.sound))


def build_transcript(project, cache: dict | None = None, fillers=None) -> Transcript:
    """The words of the sequence in play order, with pause chips and paragraphs. ``cache`` (a dict the caller
    keeps) holds each media file's prepared words between calls, so an unchanged transcript is read once."""
    if project is None:
        return Transcript([], [], [], False)
    fillers = filler_words() if fillers is None else fillers
    cache = {} if cache is None else cache
    tracks = {track.id: (position, track) for position, track in enumerate(project.tracks)}
    sources = {source.id: source for source in project.sources}
    missing, seen = [], set()
    placed = []
    for clip in project.clips:
        entry, source = tracks.get(clip.track_id), sources.get(clip.source_id)
        if entry is None or source is None or not _heard(clip, entry[1], source):
            continue
        if not source.transcript and not source.transcript_words:
            if source.id not in seen and getattr(source, "sound_type", "") not in QUIET_KINDS:
                seen.add(source.id)
                missing.append((clip.start_ms, source.id, source.name))
            continue
        key = _media_key(source)
        prepared = cache.get(source.id)
        if prepared is None or prepared[0] != key:
            prepared = (key, *_media_words(source, fillers))
            cache[source.id] = prepared
        _key, starts, said, longest = prepared
        speed = clip.speed or 1.0
        first_ms, out_ms, at = clip.in_ms, clip.out_ms, clip.start_ms
        # A word belongs to the clip that plays its middle: a word that loses a frame at either end to a cut still
        # shows, and the sliver of a cut-out word left by rounding the cut to a frame does not.
        for word in said[bisect_left(starts, first_ms - longest):bisect_left(starts, out_ms)]:
            if not first_ms <= (word.start + word.end) // 2 < out_ms:
                continue
            start = at + round((max(word.start, first_ms) - first_ms) / speed)
            end = at + round((min(word.end, out_ms) - first_ms) / speed)
            placed.append((start, entry[0], word.start, max(start, end), word, clip))
    placed.sort(key=lambda item: (item[0], item[1], item[2]))
    tokens: list[Token] = []
    paragraphs: list[Paragraph] = []

    def close(first: int, last: int) -> None:
        rtl = next((token.direction for token in tokens[first:last] if token.direction), "L") == "R"
        speaker = next((token.speaker for token in tokens[first:last] if token.kind == "word"), "")
        paragraphs.append(Paragraph(first, last, tokens[first].start_ms, speaker, rtl))

    previous = None
    run, speaker, first, words = 0, "", 0, 0
    for start, _position, media_ms, end, word, clip in placed:
        if previous is not None:
            last, last_word, last_clip = previous
            gap = start - last.end_ms
            joined = clip is last_clip or (clip.track_id == last_clip.track_id
                                           and abs(last_clip.end_ms - clip.start_ms) <= 1)
            if not joined:
                run += 1
            elif gap > PAUSE_CHIP_MS:
                tokens.append(Token("pause", PAUSE_TEXT, last.end_ms, start, last_clip.id, last.source_id,
                                    last_word.end, paragraph=len(paragraphs), run=run))
            if (gap >= PARAGRAPH_PAUSE_MS or (word.speaker and word.speaker != speaker)
                    or (words >= LONG_PARAGRAPH_WORDS and last.text[-1:] in SENTENCE_END)):
                close(first, len(tokens))
                first, words = len(tokens), 0
        if word.speaker:
            speaker = word.speaker
        token = Token("word", word.text, start, end, clip.id, clip.source_id, media_ms, word.norm, word.filler,
                      word.estimated, speaker, word.direction, len(paragraphs), run, word.line)
        tokens.append(token)
        words += 1
        previous = (token, word, clip)
    if tokens:
        close(first, len(tokens))
    missing.sort(key=lambda item: item[0])
    return Transcript(tokens, paragraphs, [(source_id, name) for _at, source_id, name in missing],
                      bool(project.clips))


# ----- ranges to cut

def _merged(spans) -> list[list[int]]:
    result: list[list[int]] = []
    for start, end in sorted(spans):
        if end <= start:
            continue
        if result and start <= result[-1][1]:
            result[-1][1] = max(result[-1][1], end)
        else:
            result.append([start, end])
    return result


def on_frames(spans, fps, limit_ms: int | None = None) -> list[list[int]]:
    """The spans moved to the nearest frame boundaries of ``fps`` (a span shorter than a frame keeps one frame),
    cut at ``limit_ms`` (the end of the sequence), and joined where they touch or overlap: the ranges
    timeline.extract_many takes."""
    aligned = []
    for start, end in spans:
        first, last = frame_of(max(0, int(start)), fps), frame_of(max(0, int(end)), fps)
        if last <= first:
            last = first + 1
        low, high = ms_of(first, fps), ms_of(last, fps)
        if limit_ms is not None:
            high = min(high, int(limit_ms))
        aligned.append((low, high))
    return _merged(aligned)


def _token_groups(tokens, indexes) -> list[list[int]]:
    """[first, last] of each run of selected tokens next to each other in one run."""
    groups: list[list[int]] = []
    for index in sorted(set(indexes)):
        if groups and index == groups[-1][1] + 1 and tokens[index].run == tokens[index - 1].run:
            groups[-1][1] = index
        else:
            groups.append([index, index])
    return groups


def _group_span(tokens, first: int, last: int) -> tuple[int, int] | None:
    head, tail = tokens[first], tokens[last]
    start = head.start_ms + PAUSE_KEEP_MS if head.kind == "pause" else head.start_ms
    end = tail.end_ms - PAUSE_KEEP_MS if tail.kind == "pause" else tail.end_ms
    return (start, max(start, end)) if end > start or head.kind == "word" else None


def token_spans(tokens, indexes) -> list[tuple[int, int]]:
    """The times the tokens at ``indexes`` cover: tokens next to each other in one run make one span, with the
    silence between them. A pause at either end of a span keeps PAUSE_KEEP_MS of its silence."""
    spans = (_group_span(tokens, first, last) for first, last in _token_groups(tokens, indexes))
    return [span for span in spans if span is not None]


def cut_ranges(tokens, indexes, fps, limit_ms: int | None = None) -> list[list[int]]:
    """timeline.extract_many's ranges for cutting out the tokens at ``indexes``: joined, on frame boundaries.
    The word edges are the transcript's, moved out of the sound when it was transcribed
    (transcription.snap_word_edges); an edge rounded to a frame never reaches into a word that stays next to it in
    the same run: it rounds the other way."""
    spans = []
    for first, last in _token_groups(tokens, indexes):
        span = _group_span(tokens, first, last)
        if span is None:
            continue
        start, end = span
        before = tokens[first - 1] if first and tokens[first - 1].run == tokens[first].run else None
        after = tokens[last + 1] if last + 1 < len(tokens) and tokens[last + 1].run == tokens[last].run else None
        low, high = ms_of(frame_of(max(0, start), fps), fps), ms_of(frame_of(max(0, end), fps), fps)
        if before is not None and before.kind == "word" and low < before.end_ms <= start:
            low = ms_of(frame_of(max(0, start), fps) + 1, fps)  # The next frame boundary, after the kept word.
        if after is not None and after.kind == "word" and end <= after.start_ms < high:
            high = ms_of(frame_of(max(0, end), fps) - 1, fps)  # The frame boundary before, ahead of the kept word.
        spans.append((low, max(low, high)))
    return on_frames(spans, fps, limit_ms)


def pause_ranges(tokens, longer_than_ms: int, fps, limit_ms: int | None = None) -> list[list[int]]:
    """timeline.extract_many's ranges that shorten every pause longer than ``longer_than_ms`` between two words of
    one run, keeping PAUSE_KEEP_MS of silence on each side."""
    spans, previous = [], None
    for token in tokens:
        if token.kind != "word":
            continue
        if (previous is not None and previous.run == token.run
                and token.start_ms - previous.end_ms > longer_than_ms):
            start, end = previous.end_ms + PAUSE_KEEP_MS, token.start_ms - PAUSE_KEEP_MS
            if end > start:
                spans.append((start, end))
        previous = token
    return on_frames(spans, fps, limit_ms)


def caption_cues(project, ranges) -> list[list]:
    """Caption cues [start_ms, end_ms, text, word timings] for the words that start inside ``ranges`` (sequence
    ms), ready for captions.insert_template: the same lines as the window's captions-from-transcript path (the
    media's transcript lines, at the times the clips play them), holding only the words inside the ranges. Word
    timings go with words that have their own; lines without them get none. In time order, never overlapping."""
    spans = _merged((int(start), int(end)) for start, end in ranges)
    if project is None or not spans:
        return []
    starts = [start for start, _end in spans]
    groups: dict[tuple, list[Token]] = {}
    turn, speaker = 0, None
    for token in build_transcript(project).tokens:
        if token.kind != "word":
            continue
        if token.speaker != speaker:
            turn, speaker = turn + 1, token.speaker
        span = bisect_right(starts, token.start_ms) - 1
        if span < 0 or token.start_ms >= spans[span][1]:
            continue
        # A caption never holds two speakers: a line that a speaker turn splits becomes one caption per speaker.
        groups.setdefault((span, token.clip_id, token.line, token.run, turn), []).append(token)
    split = {}
    for key in groups:
        split[key[:4]] = split.get(key[:4], 0) + 1
    clips = {clip.id: clip for clip in project.clips}
    sources = {source.id: source for source in project.sources}
    cues = []
    for (span, clip_id, line, run, _turn), words in groups.items():
        if line >= 0 and split[(span, clip_id, line, run)] > 1:
            low, high = spans[span]
            cues.append(_cue(words, max(words[0].start_ms, low), min(words[-1].end_ms, high)))
            continue
        low, high = spans[span]
        if line < 0:
            from transcription import group_words
            position = 0
            for start, end, text in group_words([(word.start_ms, word.end_ms, word.text.replace(" ", JOINER))
                                                 for word in words]):
                count = len(text.split(" "))
                part = words[position:position + count]
                position += count
                cues.append(_cue(part, start, end))
            continue
        clip = clips[clip_id]
        cue = sources[clip.source_id].transcript[line]
        speed = clip.speed or 1.0
        start = clip.start_ms + round((max(int(cue[0]), clip.in_ms) - clip.in_ms) / speed)
        end = clip.start_ms + round((min(int(cue[1]), clip.out_ms) - clip.in_ms) / speed)
        cues.append(_cue(words, max(start, low, clip.start_ms), min(end, high, clip.end_ms)))
    # Readable caption timing (subtitles.tidy_caption_timing): a minimum time and reading time, 2 frames between
    # captions, never an overlap.
    return tidy_caption_timing(cues, project.fps)


def _cue(words: list[Token], start: int, end: int) -> list:
    start = min(start, words[0].start_ms)
    end = max(end, words[-1].end_ms)
    if end <= start:
        end = start + 500
    timings = [] if any(word.estimated for word in words) else [[word.start_ms, word.end_ms, word.text]
                                                                  for word in words]
    return [start, end, " ".join(word.text for word in words), timings]


# ----- drawing the words

class _Metrics:
    """The sizes the words are laid out and drawn with."""

    def __init__(self, panel: QWidget):
        metrics = panel.fontMetrics()
        self.font_metrics = metrics
        self.bold = QFont(panel.font())
        self.bold.setBold(True)
        self.bold_metrics = QFontMetrics(self.bold)
        self.margin, self.margin_v = 8, 6
        self.line_h = metrics.lineSpacing() + 6
        self.header_h = metrics.lineSpacing() + 4
        self.space = max(4, metrics.horizontalAdvance(" "))
        self.pad = 2  # A highlight reaches this far past a word's ends.
        self.chip_w = metrics.horizontalAdvance(CHIP_TEXT) + 14
        self._widths: dict[str, int] = {}

    def width(self, token: Token) -> int:
        if token.kind == "pause":
            return self.chip_w
        width = self._widths.get(token.text)
        if width is None:
            if len(self._widths) > 50000:
                self._widths.clear()
            width = self._widths[token.text] = max(1, self.font_metrics.horizontalAdvance(token.text))
        return width


@dataclass(slots=True)
class _Lines:
    """A paragraph laid out at one width: its height, its lines [(top, [(x, width, token), ...]), ...] in the
    order they are seen from left to right, and where each token is: places[token - first] = (top, x, width)."""
    width: int
    height: int
    lines: list
    places: list


def visual_order(indexes: list[int], directions: list[str], rtl: bool) -> list[int]:
    """One line's tokens in the order they are seen from left to right. A right-to-left paragraph reads from the
    right; a run of English words inside it still reads left to right, and a run of Urdu words inside an English
    paragraph reads right to left. A token with no direction (a pause, a number) goes with its neighbours when they
    agree, otherwise with the paragraph."""
    base = "R" if rtl else "L"
    resolved = list(directions)
    for position, direction in enumerate(directions):
        if direction:
            continue
        before = next((d for d in reversed(directions[:position]) if d), base)
        after = next((d for d in directions[position + 1:] if d), base)
        resolved[position] = before if before == after else base
    runs: list[tuple[str, list[int]]] = []
    for index, direction in zip(indexes, resolved):
        if runs and runs[-1][0] == direction:
            runs[-1][1].append(index)
        else:
            runs.append((direction, [index]))
    order: list[int] = []
    if rtl:
        for direction, members in reversed(runs):
            order.extend(reversed(members) if direction == "R" else members)
    else:
        for direction, members in runs:
            order.extend(members if direction == "L" else reversed(members))
    return order


class _ParagraphModel(QAbstractListModel):
    """One row per paragraph; its text is what a screen reader reads."""

    def __init__(self, panel: "TranscriptPanel"):
        super().__init__(panel)
        self.panel = panel

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802 - Qt API
        return 0 if parent.isValid() else len(self.panel._paragraphs)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        paragraphs = self.panel._paragraphs
        if not index.isValid() or not 0 <= index.row() < len(paragraphs):
            return None
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            paragraph = paragraphs[index.row()]
            words = " ".join(token.text for token in self.panel._tokens[paragraph.first:paragraph.last]
                             if token.kind == "word")
            return f"{paragraph.speaker}: {words}" if paragraph.speaker else words
        return None

    def flags(self, index):
        return Qt.ItemFlag.ItemIsEnabled if index.isValid() else Qt.ItemFlag.NoItemFlags

    def begin(self) -> None:
        self.beginResetModel()

    def end(self) -> None:
        self.endResetModel()


class _ParagraphDelegate(QStyledItemDelegate):
    """Draws a paragraph: its time and speaker, then its words, the lit word, the selection, fillers and pauses."""

    def __init__(self, panel: "TranscriptPanel"):
        super().__init__(panel)
        self.panel = panel

    def sizeHint(self, option, index) -> QSize:  # noqa: N802 - Qt API
        if not 0 <= index.row() < len(self.panel._paragraphs):
            return QSize(0, 0)
        lines = self.panel._lines(index.row())
        return QSize(lines.width, lines.height)

    def paint(self, painter, option, index) -> None:
        panel = self.panel
        row = index.row()
        if not 0 <= row < len(panel._paragraphs):
            return
        paragraph = panel._paragraphs[row]
        lines = panel._lines(row)
        metrics = panel.metrics
        rect = option.rect
        seen = rect.intersected(panel.view.viewport().rect())
        painter.save()
        painter.setClipRect(rect)
        header = QRect(rect.left() + metrics.margin, rect.top() + metrics.margin_v,
                       rect.width() - 2 * metrics.margin, metrics.header_h)
        if header.bottom() >= seen.top() and header.top() <= seen.bottom():
            stamp = format_tc(paragraph.start_ms, panel.fps, show=time_display())
            painter.setPen(QColor(COLORS["muted"]))
            middle = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            painter.drawText(header, middle, stamp)
            if paragraph.speaker:
                left = metrics.font_metrics.horizontalAdvance(stamp) + 10
                room = header.width() - left
                if room > 20:
                    painter.setFont(metrics.bold)
                    painter.setPen(QColor(COLORS["text"]))
                    painter.drawText(header.adjusted(left, 0, 0, 0), middle, metrics.bold_metrics.elidedText(
                        paragraph.speaker, Qt.TextElideMode.ElideRight, room))
                    painter.setFont(option.font)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        for top, entries in lines.lines:
            y = rect.top() + top
            if y + metrics.line_h < seen.top() or y > seen.bottom():
                continue
            for x, width, token_index in entries:
                panel._paint_token(painter, token_index, QRect(rect.left() + x, y, width, metrics.line_h))
        painter.restore()


class _WordView(QListView):
    """The words: a click goes to a word, a drag or Shift+click selects words, Ctrl+click adds or takes away one,
    Delete cuts the selection out, Ctrl+A selects every word, Esc clears the selection."""

    KEYS = (Qt.Key.Key_Delete, Qt.Key.Key_Backspace, Qt.Key.Key_Escape, Qt.Key.Key_Left, Qt.Key.Key_Right)

    def __init__(self, panel: "TranscriptPanel"):
        super().__init__(panel)
        self.panel = panel

    def _ours(self, event) -> bool:
        modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        control = Qt.KeyboardModifier.ControlModifier
        if event.key() in (Qt.Key.Key_A, Qt.Key.Key_F) and modifiers == control:
            return True
        return event.key() in self.KEYS and not modifiers & (control | Qt.KeyboardModifier.AltModifier)

    def event(self, event) -> bool:  # noqa: A003 - Qt API
        # The window's Delete (delete clip) and Ctrl+A shortcuts must not take the keys while the words have focus.
        if event.type() == QEvent.Type.ShortcutOverride and self._ours(event):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if not self._ours(event):
            super().keyPressEvent(event)
            return
        event.accept()
        panel, key = self.panel, event.key()
        shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            panel.remove_selection()
        elif key == Qt.Key.Key_Escape:
            panel.clear_selection()
        elif key == Qt.Key.Key_A:
            panel.select_all()
        elif key == Qt.Key.Key_F:
            panel.find_edit.setFocus(Qt.FocusReason.ShortcutFocusReason)
            panel.find_edit.selectAll()
        else:
            panel._step(-1 if key == Qt.Key.Key_Left else 1, shift)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        event.accept()
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self.panel._press(self.panel.token_at(event.position().toPoint()), event.modifiers())

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 - Qt API
        self.mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt API
        panel = self.panel
        if not panel._dragging or not event.buttons() & Qt.MouseButton.LeftButton:
            return
        event.accept()
        point = event.position().toPoint()
        bar = self.verticalScrollBar()
        if point.y() < 0:
            bar.setValue(bar.value() - panel.metrics.line_h)
        elif point.y() > self.viewport().height():
            bar.setValue(bar.value() + panel.metrics.line_h)
        y = min(max(point.y(), 0), self.viewport().height() - 1)
        panel._drag_to(panel.token_at(QPoint(point.x(), y)))

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt API
        self.panel._dragging = False
        event.accept()

    def viewportEvent(self, event) -> bool:  # noqa: N802 - Qt API
        if event.type() == QEvent.Type.ToolTip:
            tip = self.panel._tip(self.panel.token_at(event.pos())) or self.toolTip()
            if tip:
                QToolTip.showText(event.globalPos(), tip, self.viewport())
            else:
                QToolTip.hideText()
                event.ignore()
            return True
        return super().viewportEvent(event)


# ----- the panel

class TranscriptPanel(QWidget):
    """The sequence's words in paragraphs; the window runs the commands it asks for."""
    commandRequested = Signal(str, object)    # command id, its arguments (a dict): ONE undo step
    seekRequested = Signal(int)               # go to this sequence time (ms)
    makeCaptionsRequested = Signal(list)      # [[start_ms, end_ms], ...]: make captions of the words in these
    transcribeRequested = Signal(str)         # source id: transcribe this media file (the window's offline path)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.project = None
        self.playhead_ms = 0
        self.fps = 30
        self.build_count = 0  # How often the words were built anew (moving the playhead never does it).
        self._tokens: list[Token] = []
        self._paragraphs: list[Paragraph] = []
        self._missing: list[tuple[str, str]] = []
        self._has_clips = False
        self._starts: list[int] = []
        self._hold: list[int] = []  # Token i stays lit until this time (through a short gap after it).
        self._keys: list[tuple] = []
        self._layouts: dict[int, _Lines] = {}
        self._cache: dict = {}
        self._fillers = filler_words()
        self._selected: set[int] = set()
        self._anchor = -1
        self._focus = -1
        self._lit = -1
        self._dragging = False
        self._drag_base: set[int] = set()
        self._search_owned = False  # The selection is the search's matches.
        self._matches: list[tuple[int, int]] = []
        self._match_cursor = -1
        self._pending: tuple[int, str] | None = None
        self.transcribe_buttons: dict[str, QPushButton] = {}
        self.metrics = _Metrics(self)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)
        self._build_find(layout)
        self._build_tools(layout)
        self.message_label = QLabel("")
        self.message_label.setWordWrap(True)
        self.message_label.setStyleSheet(f"color: {COLORS['warning']};")
        self.message_label.setAccessibleName("Why nothing was changed")
        self.message_label.hide()
        layout.addWidget(self.message_label)
        self.note_label = QLabel("")
        self.note_label.setWordWrap(True)
        self.note_label.setProperty("role", "hint")
        self.note_label.setAccessibleName("What was changed")
        self.note_label.hide()
        layout.addWidget(self.note_label)
        self.missing_box = QWidget()
        self._missing_layout = QVBoxLayout(self.missing_box)
        self._missing_layout.setContentsMargins(0, 0, 0, 0)
        self._missing_layout.setSpacing(4)
        self.missing_box.hide()
        layout.addWidget(self.missing_box)
        self.empty_label = QLabel(EMPTY_SEQUENCE)
        self.empty_label.setProperty("role", "hint")
        self.empty_label.setWordWrap(True)
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.empty_label)
        self.model = _ParagraphModel(self)
        self.delegate = _ParagraphDelegate(self)
        self.view = _WordView(self)
        self.view.setModel(self.model)
        self.view.setItemDelegate(self.delegate)
        self.view.setAccessibleName("Transcript words")
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view.setUniformItemSizes(False)
        self.view.setResizeMode(QListView.ResizeMode.Adjust)
        self.view.setLayoutMode(QListView.LayoutMode.SinglePass)
        self.view.setMinimumWidth(0)
        self.view.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.view.setToolTip("Click a word to go to it. Drag across words, or Shift+click, to select them; Ctrl+click "
                             "adds or takes away one word. Delete cuts the selected words out of the sequence.")
        layout.addWidget(self.view, 1)
        self._sync()

    # ----- building
    def _build_find(self, layout) -> None:
        row = QHBoxLayout()
        row.setSpacing(4)
        self.find_edit = QLineEdit()
        self.find_edit.setPlaceholderText("Find words")
        self.find_edit.setAccessibleName("Find words")
        self.find_edit.setToolTip("Find words in the transcript: every match is selected, ready to cut out or to make "
                                  "captions of. Enter goes to the next match.")
        self.find_edit.setClearButtonEnabled(True)
        self.find_edit.setMinimumWidth(80)
        self.find_edit.textChanged.connect(self.find)
        self.find_edit.returnPressed.connect(self.find_next)
        self.next_button = QToolButton()
        self.next_button.setText("Next")
        self.next_button.setAccessibleName("Next match")
        self.next_button.setToolTip("Go to the next match.")
        self.next_button.clicked.connect(self.find_next)
        row.addWidget(self.find_edit, 1)
        row.addWidget(self.next_button)
        layout.addLayout(row)
        self.find_count = QLabel("")
        self.find_count.setProperty("role", "hint")
        self.find_count.setWordWrap(True)
        self.find_count.setAccessibleName("How many words match")
        self.find_count.hide()
        layout.addWidget(self.find_count)

    def _build_tools(self, layout) -> None:
        tools = QWidget()
        tools.setStyleSheet(f"QPushButton:disabled {{ color: {COLORS['placeholder']}; }}")
        flow = FlowLayout(tools, spacing=6, line_spacing=4)
        self.remove_button = QPushButton("Remove")
        self.remove_button.setAccessibleName("Remove selected words")
        self.remove_button.setToolTip("Cut the selected words out of the sequence (Delete). Everything after them "
                                      "moves up, on every unlocked track. One undo puts them back.")
        self.remove_button.clicked.connect(self.remove_selection)
        self.captions_button = QPushButton("Make captions")
        self.captions_button.setToolTip("Make captions of the selected words, or of every word when none is selected, "
                                        "on a caption track. One undo takes them away.")
        self.captions_button.clicked.connect(self.make_captions)
        self.rename_speaker_button = QPushButton("Rename speaker")
        self.rename_speaker_button.setToolTip("Give the speaker of the selected words (or of the word being spoken) a "
                                              "name: \"Speaker 2\" becomes \"Mufti Sahib\" in every paragraph. One "
                                              "undo. Editing Tools > Detect Speakers... finds the speakers.")
        self.rename_speaker_button.clicked.connect(lambda: self.rename_speaker())
        for widget in (self.remove_button, self.captions_button, self.rename_speaker_button):
            widget.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            flow.addWidget(widget)
        layout.addWidget(tools)
        # "Remove pauses longer than [0.7 s]": three parts, so a narrow column wraps them instead of growing wider.
        pauses = QWidget()
        pauses.setStyleSheet(f"QPushButton:disabled, QLabel:disabled {{ color: {COLORS['placeholder']}; }}")
        line = FlowLayout(pauses, spacing=4, line_spacing=4)
        self.pauses_button = QPushButton("Remove pauses")
        self.pauses_button.setAccessibleName("Remove pauses longer than")
        self.pauses_button.setToolTip(f"Shorten every pause longer than this between two words, in one step. "
                                      f"{PAUSE_KEEP_MS / 1000:g} s of silence stays on each side so the speech still "
                                      "breathes. One undo puts the pauses back.")
        self.pauses_button.clicked.connect(lambda: self.remove_pauses())
        self.longer_label = QLabel("longer than")
        self.pause_spin = QDoubleSpinBox()
        self.pause_spin.setAccessibleName("Pause length")
        self.pause_spin.setToolTip("Pauses longer than this are shortened.")
        self.pause_spin.setRange(MIN_PAUSE_S, MAX_PAUSE_S)
        self.pause_spin.setDecimals(1)
        self.pause_spin.setSingleStep(0.1)
        self.pause_spin.setSuffix(" s")
        self.pause_spin.setValue(PAUSE_CHIP_MS / 1000)
        self.longer_label.setBuddy(self.pause_spin)
        for widget in (self.pauses_button, self.longer_label, self.pause_spin):
            widget.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            line.addWidget(widget)
        layout.addWidget(pauses)

    # ----- the context
    def set_context(self, project, playhead_ms: int, fps) -> None:
        """Show the words of ``project`` with the playhead at ``playhead_ms``; cuts fall on frames of ``fps`` (the
        sequence rate). The selection and the place in the list stay where the words stay."""
        transcript = build_transcript(project, self._cache, self._fillers)
        pending, self._pending = self._pending, None
        fps_changed = fps != self.fps
        self.project, self.playhead_ms, self.fps = project, int(playhead_ms), fps
        self._has_clips = transcript.has_clips
        if transcript.missing != self._missing:
            self._show_missing(transcript.missing)
        if transcript.tokens != self._tokens or transcript.paragraphs != self._paragraphs:
            self._rebuild(transcript)
            self._lit = self._token_at_time(self.playhead_ms)
        else:
            if fps_changed:
                self.view.viewport().update()
            self._relight(follow=False)
        if pending is not None:
            self._note(pending[1] if project is not None and project.duration_ms == pending[0] else "")
        self._show_count()
        self._sync()

    def update_playhead(self, playhead_ms: int) -> None:
        """The playhead moved: light the word being spoken and keep it in view. Nothing is rebuilt; the old and the
        new word are repainted."""
        self.playhead_ms = int(playhead_ms)
        self._relight(follow=True)

    def tokens(self) -> list[Token]:
        """The words and pause chips as shown, in play order."""
        return list(self._tokens)

    def paragraphs(self) -> list[Paragraph]:
        return list(self._paragraphs)

    def missing(self) -> list[tuple[str, str]]:
        """(source id, file name) of each media file on the timeline that has no transcript."""
        return list(self._missing)

    def selected(self) -> list[int]:
        """The selected tokens' positions, in order."""
        return sorted(self._selected)

    def lit_token(self) -> int:
        """The position of the token under the playhead (-1 when none)."""
        return self._lit

    def message(self) -> str:
        """The sentence saying why the last change was not made ("" when it was)."""
        return self.message_label.text()

    def note(self) -> str:
        """The sentence saying what the last change did ("" when there is none)."""
        return self.note_label.text()

    def select(self, indexes) -> None:
        """Select exactly these tokens."""
        count = len(self._tokens)
        self._selected = {index for index in indexes if 0 <= index < count}
        self._search_owned = False
        self._selection_changed()

    def select_all(self) -> None:
        self.select(range(len(self._tokens)))

    def clear_selection(self) -> None:
        self.select(())

    def selection_ranges(self) -> list[list[int]]:
        """The ranges cutting the selection out would remove: joined, on frame boundaries."""
        limit = self.project.duration_ms if self.project is not None else None
        return cut_ranges(self._tokens, self._selected, self.fps, limit)

    # ----- the actions
    def remove_selection(self) -> bool:
        """Delete / Remove: ask for timeline.extract_many with the selected words' ranges. False when nothing was
        asked for (nothing selected, or a protected part of the media)."""
        if not self._selected:
            self._say(NOTHING_SELECTED)
            return False
        words = sum(1 for index in self._selected if self._tokens[index].kind == "word")
        pauses = len(self._selected) - words
        parts = []
        if words:
            parts.append(f"{words} word{'s' if words != 1 else ''}")
        if pauses:
            parts.append(f"{pauses} pause{'s' if pauses != 1 else ''}")
        return self._extract(self.selection_ranges(), " and ".join(parts), len(self._selected))

    def remove_pauses(self, longer_than_s: float | None = None) -> bool:
        """"Remove pauses longer than": shorten every longer pause in one step. False when there is none."""
        seconds = self.pause_spin.value() if longer_than_s is None else float(longer_than_s)
        limit = self.project.duration_ms if self.project is not None else None
        ranges = pause_ranges(self._tokens, round(seconds * 1000), self.fps, limit)
        if not ranges:
            self._say(NO_PAUSES.format(seconds=f"{seconds:g}"))
            return False
        count = len(ranges)
        return self._extract(ranges, f"{count} pause{'s' if count != 1 else ''}", count)

    def make_captions(self) -> bool:
        """Make captions: the selected words' ranges, or the whole sequence when nothing is selected."""
        if not self._tokens or self.project is None:
            self._say(NOTHING_TO_CAPTION)
            return False
        if self._selected:
            ranges = _merged(token_spans(self._tokens, self._selected))
        else:
            ranges = [[0, max(self.project.duration_ms, self._tokens[-1].end_ms + 1)]]
        self._say("")
        self.makeCaptionsRequested.emit([list(span) for span in ranges])
        return True

    def find(self, text: str | None = None) -> int:
        """Find words (the search field's words, or ``text`` put into it) and select every match. Returns how many
        matches there are."""
        if text is not None and text != self.find_edit.text():
            self.find_edit.setText(text)  # Comes back here through textChanged.
            return len(self._matches)
        query = normalize(self.find_edit.text()).split()
        self._matches = self._find_matches(query)
        self._match_cursor = -1
        if not query:
            self.find_count.hide()
            if self._search_owned:
                self.clear_selection()
            return 0
        count = len(self._matches)
        self._show_count()
        self._selected = {index for first, last in self._matches for index in range(first, last + 1)}
        self._search_owned = True
        self._selection_changed()
        if self._matches:
            ahead = next((position for position, (first, _last) in enumerate(self._matches)
                          if self._tokens[first].start_ms >= self.playhead_ms), 0)
            self._ensure_visible(self._matches[ahead][0])
        return count

    def _show_count(self) -> None:
        if not normalize(self.find_edit.text()).split():
            self.find_count.hide()
            return
        count = len(self._matches)
        self.find_count.setText(NO_MATCH if not count else f"{count} match{'es' if count != 1 else ''}. Enter goes "
                                "to the next one.")
        self.find_count.show()

    def find_next(self) -> None:
        """Go to the next match (and to the first after the last)."""
        if not self._matches:
            return
        if self._match_cursor < 0:
            self._match_cursor = next((position for position, (first, _last) in enumerate(self._matches)
                                       if self._tokens[first].start_ms > self.playhead_ms), 0)
        else:
            self._match_cursor = (self._match_cursor + 1) % len(self._matches)
        first = self._matches[self._match_cursor][0]
        self._focus = first
        self._ensure_visible(first)
        self.seekRequested.emit(self._tokens[first].start_ms)

    def token_rect(self, index: int) -> QRect:
        """Where the token is drawn, in the list's viewport (empty when it is not in the list)."""
        if not 0 <= index < len(self._tokens):
            return QRect()
        row = self._tokens[index].paragraph
        item = self.view.visualRect(self.model.index(row))
        if not item.isValid():
            return QRect()
        top, x, width = self._lines(row).places[index - self._paragraphs[row].first]
        pad = self.metrics.pad
        return QRect(item.left() + x - pad, item.top() + top, width + 2 * pad, self.metrics.line_h)

    def token_at(self, point) -> int:
        """The token at a point of the list's viewport: on a line, the nearest word; on a paragraph's time, its first
        word (-1 outside the paragraphs)."""
        index = self.view.indexAt(point)
        if not index.isValid():
            return -1
        row = index.row()
        item = self.view.visualRect(index)
        lines = self._lines(row)
        if not lines.lines:
            return -1
        y, x = point.y() - item.top(), point.x() - item.left()
        if y < lines.lines[0][0]:
            return self._paragraphs[row].first
        tops = [top for top, _entries in lines.lines]
        entries = lines.lines[max(0, bisect_right(tops, y) - 1)][1]

        def distance(entry):
            left, width, _token = entry
            return 0 if left <= x < left + width else min(abs(x - left), abs(x - left - width))
        return min(entries, key=distance)[2]

    # ----- inside
    def _rebuild(self, transcript: Transcript) -> None:
        self.build_count += 1
        old_keys = self._keys
        chosen = {old_keys[index] for index in self._selected if index < len(old_keys)}
        anchor = old_keys[self._anchor] if 0 <= self._anchor < len(old_keys) else None
        focus = old_keys[self._focus] if 0 <= self._focus < len(old_keys) else None
        bar = self.view.verticalScrollBar()
        scrolled = bar.value()
        self.model.begin()
        self._tokens, self._paragraphs = transcript.tokens, transcript.paragraphs
        self._layouts = {}
        self._index()
        self.model.end()
        positions = {key: position for position, key in enumerate(self._keys)}
        self._selected = {positions[key] for key in chosen if key in positions}
        self._anchor = positions.get(anchor, -1)
        self._focus = positions.get(focus, -1)
        self._dragging = False
        self._matches = self._find_matches(normalize(self.find_edit.text()).split())
        self._match_cursor = -1
        if scrolled and self._tokens:
            self.view.doItemsLayout()
            bar.setValue(scrolled)

    def _index(self) -> None:
        tokens = self._tokens
        self._starts = [token.start_ms for token in tokens]
        hold = []
        for position, token in enumerate(tokens):
            until = token.end_ms
            if position + 1 < len(tokens):
                after = tokens[position + 1]
                if after.paragraph == token.paragraph and after.start_ms - token.end_ms <= PAUSE_CHIP_MS:
                    until = max(until, after.start_ms)
            hold.append(until)
        self._hold = hold
        keys, seen = [], {}
        for token in tokens:
            key = (token.kind, token.source_id, token.source_ms)
            seen[key] = seen.get(key, -1) + 1
            keys.append((*key, seen[key]))
        self._keys = keys

    def _relight(self, *, follow: bool) -> None:
        """Light the token under the playhead: repaint the old and the new one, and with ``follow`` keep it in view
        (while playing; a refresh after an edit leaves the list where it is)."""
        lit = self._token_at_time(self.playhead_ms)
        if lit == self._lit:
            return
        old, self._lit = self._lit, lit
        viewport = self.view.viewport()
        for index in (old, lit):
            if index >= 0:
                viewport.update(self.token_rect(index).adjusted(-2, -2, 2, 2))
        if follow and lit >= 0 and not self._dragging:
            self._ensure_visible(lit)

    def _token_at_time(self, ms: int) -> int:
        position = bisect_right(self._starts, ms) - 1
        return position if position >= 0 and ms < self._hold[position] else -1

    def _lines(self, row: int) -> _Lines:
        width = max(60, self.view.viewport().width())
        lines = self._layouts.get(row)
        if lines is None or lines.width != width:
            lines = self._layouts[row] = self._lay_out(row, width)
        return lines

    def _lay_out(self, row: int, width: int) -> _Lines:
        metrics = self.metrics
        paragraph = self._paragraphs[row]
        tokens = self._tokens
        room = max(40, width - 2 * metrics.margin)
        logical: list[list[int]] = []
        current: list[int] = []
        used = 0
        for index in range(paragraph.first, paragraph.last):
            size = metrics.width(tokens[index])
            wanted = size if not current else used + metrics.space + size
            if current and wanted > room:
                logical.append(current)
                current, used = [index], size
            else:
                current.append(index)
                used = wanted
        if current:
            logical.append(current)
        top = metrics.margin_v + metrics.header_h
        lines, places = [], [None] * (paragraph.last - paragraph.first)
        for members in logical:
            order = visual_order(members, [tokens[index].direction for index in members], paragraph.rtl)
            sizes = [metrics.width(tokens[index]) for index in order]
            total = sum(sizes) + metrics.space * (len(order) - 1)
            x = metrics.margin + (room - total if paragraph.rtl and total < room else 0)
            entries = []
            for index, size in zip(order, sizes):
                entries.append((x, size, index))
                places[index - paragraph.first] = (top, x, size)
                x += size + metrics.space
            lines.append((top, entries))
            top += metrics.line_h
        return _Lines(width, top + metrics.margin_v, lines, places)

    def _paint_token(self, painter: QPainter, index: int, box: QRect) -> None:
        token = self._tokens[index]
        lit, chosen = index == self._lit, index in self._selected
        pad = self.metrics.pad
        back = box.adjusted(-pad, 1, pad, -1)
        accent = QColor(COLORS["accent"])
        if lit or chosen:
            fill = QColor(accent)
            if not lit:
                fill.setAlpha(110)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            painter.drawRoundedRect(back, 4, 4)
            if lit and chosen:
                painter.setPen(QPen(QColor(COLORS["text"]), 1))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(back, 4, 4)
        text_colour = theme_color("text.on_accent") if lit else theme_color("text.primary")
        centre = Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextSingleLine
        if token.kind == "pause":
            if not (lit or chosen):
                painter.setPen(QPen(QColor(COLORS["border_strong"]), 1))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(back.adjusted(0, 1, 0, -1), 6, 6)
            painter.setPen(text_colour if lit else QColor(COLORS["muted"]))
            painter.drawText(box, centre, CHIP_TEXT)
            return
        painter.setPen(text_colour)
        painter.drawText(box, centre, token.text)
        if token.filler:
            painter.setPen(QPen(QColor(COLORS["warning"]), 2))
            baseline = box.bottom() - 3
            painter.drawLine(box.left(), baseline, box.right(), baseline)

    def _ensure_visible(self, index: int) -> None:
        rect = self.token_rect(index)
        if rect.isNull():
            return
        seen = self.view.viewport().rect()
        if rect.top() >= seen.top() and rect.bottom() <= seen.bottom():
            return
        bar = self.view.verticalScrollBar()
        bar.setValue(bar.value() + rect.top() - seen.height() // 3)

    def _find_matches(self, query: list[str]) -> list[tuple[int, int]]:
        """(first token, last token) of each run of words matching the query: every word whole, the last one may be
        the start of a word (found while typing)."""
        if not query:
            return []
        words = [index for index, token in enumerate(self._tokens) if token.kind == "word"]
        norms = [self._tokens[index].norm for index in words]
        count, last, found = len(query), query[-1], []
        for position in range(len(words) - count + 1):
            if norms[position + count - 1].startswith(last) and all(
                    norms[position + step] == query[step] for step in range(count - 1)):
                found.append((words[position], words[position + count - 1]))
        return found

    def _press(self, index: int, modifiers) -> None:
        shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
        control = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
        self._search_owned = False
        if index < 0:
            if not (shift or control):
                self.clear_selection()
            return
        if shift and self._anchor >= 0:
            base = set(self._selected) if control else set()
            low, high = sorted((self._anchor, index))
            self._selected = base | set(range(low, high + 1))
            self._drag_base = base
        elif control:
            self._selected ^= {index}
            self._anchor = index
            self._drag_base = set(self._selected) - {index}
        else:
            self._anchor = index
            self._selected = {index}
            self._drag_base = set()
            self.seekRequested.emit(self._tokens[index].start_ms)
        self._focus = index
        self._dragging = True
        self._selection_changed()

    def _drag_to(self, index: int) -> None:
        if index < 0 or self._anchor < 0:
            return
        low, high = sorted((self._anchor, index))
        selected = self._drag_base | set(range(low, high + 1))
        self._focus = index
        if selected != self._selected:
            self._selected = selected
            self._selection_changed()

    def _step(self, delta: int, extend: bool) -> None:
        """Left / Right: the word before or after (Shift adds it to the selection). In an Urdu paragraph Left goes
        to the next word, as it reads."""
        if not self._tokens:
            return
        current = self._focus if self._focus >= 0 else max(0, self._lit)
        if self._paragraphs[self._tokens[current].paragraph].rtl:
            delta = -delta
        target = min(len(self._tokens) - 1, max(0, current + delta))
        self._search_owned = False
        if extend and self._anchor >= 0:
            low, high = sorted((self._anchor, target))
            self._selected = set(range(low, high + 1))
        else:
            self._anchor = target
            self._selected = {target}
            self.seekRequested.emit(self._tokens[target].start_ms)
        self._focus = target
        self._selection_changed()
        self._ensure_visible(target)

    def _extract(self, ranges: list[list[int]], what: str, count: int) -> bool:
        if self.project is None or not ranges:
            self._say(NOTHING_SELECTED)
            return False
        for start, end in ranges:
            try:
                Editor._refuse_protected_cut(self.project, start, end)
            except ValueError as refusal:  # The editor's own sentence.
                self._say(str(refusal))
                return False
        self._say("")
        self._note("")
        removed = sum(end - start for start, end in ranges)
        self._pending = (self.project.duration_ms - removed, f"Removed {what} ({removed / 1000:.2f} s). One undo puts "
                         f"{'it' if count == 1 else 'them'} back.")
        self.commandRequested.emit("timeline.extract_many", {"ranges": [list(span) for span in ranges]})
        return True

    def _tip(self, index: int) -> str:
        if not 0 <= index < len(self._tokens):
            return ""
        token = self._tokens[index]
        stamp = format_tc(token.start_ms, self.fps, show=time_display())
        if token.kind == "pause":
            seconds = (token.end_ms - token.start_ms) / 1000
            return (f"{stamp}  A pause of {seconds:.1f} s. Select it and press Delete to shorten it; "
                    f"{PAUSE_KEEP_MS / 1000:g} s of silence stays on each side.")
        notes = []
        if token.filler:
            notes.append("a filler word")
        if token.estimated:
            notes.append("its time is shared out from its line, which has no word timings")
        return f"{stamp}  {token.text}" + (f" ({'; '.join(notes)})" if notes else "")

    def _selection_changed(self) -> None:
        self._say("")  # A new selection: the last refusal no longer applies.
        self.view.viewport().update()
        self._sync()

    def _show_missing(self, missing: list[tuple[str, str]]) -> None:
        self._missing = list(missing)
        while self._missing_layout.count():
            item = self._missing_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self.transcribe_buttons = {}
        for source_id, name in missing[:MAX_MISSING_LINES]:
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(6)
            shown = name if len(name) <= 30 else f"{name[:14]}…{name[-14:]}"
            label = QLabel(f"{shown} has no transcript")
            label.setWordWrap(True)
            label.setToolTip(name)
            button = QPushButton("Transcribe")
            button.setAccessibleName(f"Transcribe {name}")
            button.setToolTip(f"Write down what is said in {name}, on this PC (Transcribe Media Offline). Its words "
                              "then show here.")
            button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            button.clicked.connect(lambda _checked=False, source_id=source_id:
                                   self.transcribeRequested.emit(source_id))
            line.addWidget(label, 1)
            line.addWidget(button)
            self._missing_layout.addWidget(row)
            self.transcribe_buttons[source_id] = button
        more = len(missing) - MAX_MISSING_LINES
        if more > 0:
            files = f"{more} more files on the timeline have" if more != 1 else "1 more file on the timeline has"
            label = QLabel(f"{files} no transcript. Select them in the Media Bin and use Transcribe Media Offline.")
            label.setWordWrap(True)
            label.setProperty("role", "hint")
            self._missing_layout.addWidget(label)
        self.missing_box.setVisible(bool(missing))

    def _sync(self) -> None:
        has_words = bool(self._tokens)
        self.view.setVisible(has_words)
        self.empty_label.setVisible(not has_words)
        if not has_words:
            if self.project is None or not self._has_clips:
                self.empty_label.setText(EMPTY_SEQUENCE)
            elif self._missing:
                self.empty_label.setText(NO_TRANSCRIPT_YET)
            else:
                self.empty_label.setText(NO_WORDS_IN_CLIPS)
        self.remove_button.setEnabled(bool(self._selected))
        self.rename_speaker_button.setVisible(self._speaker_target() is not None)
        for widget in (self.captions_button, self.pauses_button, self.longer_label, self.pause_spin, self.find_edit,
                       self.next_button):
            widget.setEnabled(has_words)

    def _speaker_target(self) -> tuple[Token, int, str] | None:
        """(a word, its detected speaker's number from 1, the name) for Rename speaker: the first selected word, else
        the word being spoken, else the first word with a detected speaker; None when no speaker was detected."""
        if self.project is None or not self._tokens or not any(
                getattr(source, "speakers", None) for source in self.project.sources):
            return None
        order = sorted(self._selected) + ([self._lit] if self._lit >= 0 else []) + list(range(len(self._tokens)))
        sources = {source.id: source for source in self.project.sources}
        for index in order:
            if not 0 <= index < len(self._tokens):
                continue
            token = self._tokens[index]
            record = getattr(sources.get(token.source_id), "speakers", None) or {}
            names = list(record.get("names") or []) if isinstance(record, dict) else []
            if token.kind == "word" and token.speaker in names:
                return token, names.index(token.speaker) + 1, token.speaker
        return None

    def rename_speaker(self, name: str | None = None) -> bool:
        """Rename the detected speaker of the selected (or spoken) word: asks the window for speakers.rename (one
        undo). ``name`` None asks for it."""
        target = self._speaker_target()
        if target is None:
            self._say("No speaker has been detected here yet: Editing Tools > Detect Speakers... finds them.")
            return False
        token, number, old = target
        if name is None:
            from PySide6.QtWidgets import QInputDialog
            name, accepted = QInputDialog.getText(self, "Rename Speaker", f"New name for {old}:", text=old)
            if not accepted:
                return False
        name = " ".join(str(name).split())
        if not name or name == old:
            return False
        self._say("")
        self.commandRequested.emit("speakers.rename", {"clip_id": token.clip_id, "speaker": number, "name": name})
        return True

    def _say(self, text: str) -> None:
        self.message_label.setText(text)
        self.message_label.setVisible(bool(text))
        if text:
            self._note("")

    def _note(self, text: str) -> None:
        self.note_label.setText(text)
        self.note_label.setVisible(bool(text))
