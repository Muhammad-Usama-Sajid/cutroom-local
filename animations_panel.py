"""The Animations panel (OWNER_REQUESTS 118: "I opened Cutroom and saw no animation templates option anywhere - these
reusable pieces must have an option in the window").

Every ready piece Cutroom can put on the timeline, in one browser, read from the code each time it fills (a preset
another module adds shows up by itself):

  motion overlays   graphic.insert_motion_overlay's presets (motion_overlay.PRESETS: the training batch's pills and
                    cards, the UI animations, the animation library's glass cards and charts ...)
  UI moments        graphic.insert_ui_moment's moments (reference_match.MOMENTS)
  speaker layouts   layout.speaker's layouts and every other layout.* command of the catalog
  motion titles     the saved motion title templates (title.insert_motion)
  text templates    the Template Studio's library (template.insert)
  my templates      pieces the owner saved here with his own words and settings, under his own names

Each piece has a thumbnail (drawn once from its default plan by overlay_renderer, at a small size, cached as a PNG in
the window's cache folder; a moving preview while the mouse is over it), its name and its instruction card (the
knowledge cards: when, how, where, why, not when, ideas) in plain words. One click (Insert at Playhead) or a drag
onto the timeline runs the piece's command with its defaults - one undo step. The Settings form changes its words,
numbers, colours, look and length; Apply re-runs the command so the change is still one undo step. Favourites and
"Save as my template" keep what the owner likes. Over recitation or another protected part the command refuses, and
its own message is shown here.
"""

from __future__ import annotations

import atexit
from dataclasses import dataclass, field
import hashlib
import html
import json
import os
from pathlib import Path
import re
import tempfile
import time
import weakref

from PySide6.QtCore import QEvent, QMimeData, QObject, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
                           QRadialGradient)
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QColorDialog, QComboBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QListView, QListWidget, QListWidgetItem, QMenu, QPlainTextEdit,
                               QPushButton, QScrollArea, QSpinBox, QSplitter, QStyle, QStyledItemDelegate,
                               QVBoxLayout, QWidget)

from flow_layout import FlowLayout
import ui_icons
from ui_kit import SPACE, CollapsibleGroup, IconButton, caption, hint, section_title
from ui_theme import color as theme_color

ANIM_MIME = "application/x-cutroom-animation"     # A piece dragged from the panel onto the timeline.
OVERLAY = "graphic.insert_motion_overlay"
MOMENT = "graphic.insert_ui_moment"
SPEAKER = "layout.speaker"
TITLE = "title.insert_motion"
TEMPLATE = "template.insert"
THUMB_VERSION = 2            # Raise it when the thumbnail's drawing changes: every cached picture is made again.
PREMIUM_LOOK = "glass_blue"  # The look pieces are shown and placed in unless the project has its own.
RENDER_SIDE = 288            # Pieces are drawn on a square frame this big for the thumbnails and the preview.
TILE_SIDE = 104              # A tile's picture in the grid.
PREVIEW_SIDE = 176           # The moving preview in the details.
PREVIEW_STEP_MS = 80         # The preview's frame step (12.5 frames a second).
SHOWN_AT = 0.72              # A thumbnail shows the piece at this share of its length (built, not yet leaving).
CATEGORY_WIDTH = 132         # The category column left of the tiles.
COUNT_ROLE = Qt.ItemDataRole.UserRole + 1

ALL, FAVOURITES, MINE = "All", "Favourites", "My templates"
ISLAMIC = "Islamic"
MORE = "More pieces"
# The categories in the order the chips show them (a category with no piece is not shown).
CATEGORIES = (ALL, FAVOURITES, MINE, "Text", "Cards", "Numbers", "Lists",
              "Icons", "Light", "UI moments", "Layouts", "Motion titles",
              "Templates", ISLAMIC, MORE)
# Where the known motion overlay presets go; a new preset goes to its source's category (MORE for overlays).
CATEGORY_OF = {
    "text_pop": "Text", "serif_keyword": "Text", "lower_third": "Text",
    "echo_stack": "Text", "text_sequence": "Text", "drawn_underline": "Text",
    "cross_out": "Text", "name_tag_sticker": "Text", "news_banner": "Text",
    "podcast_speaker": "Text", "quote_card": "Text",
    "pill_label": "Cards", "info_card": "Cards", "photo_card": "Cards",
    "message_bubble": "Cards", "device_frame": "Cards", "specs_card": "Cards",
    "pros_cons": "Cards", "quiz_card": "Cards", "follow_card": "Cards",
    "price_tag": "Cards", "callout_pointer": "Cards", "location_pin": "Cards",
    "stat_card": "Numbers", "compare_bars": "Numbers", "bar_chart": "Numbers",
    "line_chart": "Numbers", "rating_stars": "Numbers", "progress_line": "Numbers",
    "timer_ring": "Numbers", "number_ring": "Numbers",
    "step_counter": "Lists", "word_wall": "Lists",
    "icon_glow": "Icons", "asset": "Icons", "object_sticker": "Icons",
    "icon_row": "Icons", "orbit_icons": "Icons",
    "light_sweep": "Light", "falling_assets": "Light",
    "spotlight": "Light", "grid_stage": "Light",
}
NAMES = {"asset": "Animated asset", "icon_glow": "Icon glow", "text_pop": "Words pop"}
_OBJECT = "fluent-3d:{}"     # The 3D objects that ship with Cutroom (offline): icons and pictures for the samples.
# Each known piece's sample words (English): its thumbnail and the defaults of a click. A piece not named here
# tries the GENERIC samples in turn; the first one its command takes becomes its defaults.
SAMPLES = {
    "icon_glow": {"asset_id": _OBJECT.format("light-bulb")},
    "light_sweep": {},
    "asset": {"asset_id": _OBJECT.format("rocket")},
    "text_pop": {"text": "Small deeds"},
    "pill_label": {"items": ["Patience", "Gratitude", "Prayer"]},
    "info_card": {"title": "Three habits", "items": ["Wake for Fajr", "Read one page", "Call your parents"]},
    "photo_card": {"text": "Family", "image": "@picture"},
    "message_bubble": {"text": "How do I stay patient?", "title": "Ahmed"},
    "grid_stage": {"text": "Small deeds", "title": "Lesson one"},
    "device_frame": {"text": "Watch the talk", "image": "@picture"},
    "drawn_underline": {"text": "light"},
    "object_sticker": {"asset_id": _OBJECT.format("hot-beverage"), "items": ["More energy", "Stay focused"]},
    "progress_line": {"title": "Clarity", "value": 0.8},
    "timer_ring": {"text": "60s", "title": "One minute"},
    "step_counter": {"items": ["Wake up", "Pray", "Read"]},
    "number_ring": {"text": "300", "title": "You made"},
    "icon_row": {"asset_ids": [_OBJECT.format(name) for name in ("house", "books", "alarm-clock")],
                 "items": ["Home", "Study", "Time"]},
    "orbit_icons": {"asset_ids": [_OBJECT.format(name) for name in ("light-bulb", "books", "rocket", "trophy")],
                    "text": "Five habits", "title": "that last"},
    "echo_stack": {"text": "clearer"},
    "text_sequence": {"items": ["emotional", "overwhelmed"]},
    "word_wall": {"items": ["Patience", "Prayer", "Charity", "Truth"]},
    "cross_out": {"text": "$300"},
    "name_tag_sticker": {"text": "Ahmed Raza", "title": "Guest speaker"},
    "falling_assets": {"mode": "petals"},
    "serif_keyword": {"text": "and the *Reason* why I say"},
    "lower_third": {"text": "Sarah Ahmed", "title": "Teacher"},
    "quote_card": {"text": "Discipline is choosing what you want most.", "title": "A teacher"},
    "stat_card": {"text": "155", "title": "Homes sold", "items": ["+24%"]},
    "compare_bars": {"items": ["Result: 154%", "Effort: 100%"], "title": "Before vs after"},
    "bar_chart": {"items": ["2023: 40", "2024: 90", "2025: 140"], "title": "Views"},
    "line_chart": {"title": "Growth", "text": "+320%"},
    "rating_stars": {"value": 4.5, "title": "2,140 reviews"},
    "price_tag": {"text": "$899", "items": ["$1,299"], "title": "Monitor"},
    "specs_card": {"items": ["Beds: 3", "Baths: 2", "Size: 1,450 sq ft"]},
    "callout_pointer": {"text": "Hand-stitched", "title": "Detail", "x": 0.4, "y": 0.5},
    "spotlight": {"text": "Watch this", "x": 0.5, "y": 0.4},
    "location_pin": {"text": "Lahore", "title": "Pakistan", "x": 0.4, "y": 0.45},
    "quiz_card": {"text": "Which builds wealth?", "items": ["Saving", "Investing"], "value": 2},
    "pros_cons": {"items": ["+ Fast", "+ Free", "- Windows only"]},
    "news_banner": {"text": "City opens three new parks"},
    "podcast_speaker": {"text": "Omar Khan", "title": "Host"},
    "follow_card": {"text": "@your.channel", "title": "New video every Friday"},
    "hadith_card": {"text": "The best of you are best to their families.", "title": "Tirmidhi 3895"},
    "prayer_times": {"items": ["Fajr: 05:12", "Dhuhr: 12:04", "Asr: 15:01"], "value": 2, "title": "Lahore"},
    "geometric_frame": {"text": "Ramadan Reminders"},
}
GENERIC = ({"text": "Your words"}, {"text": "Your words", "title": "A small line"},
           {"items": ["One", "Two", "Three"]}, {"text": "Your words", "items": ["One", "Two"], "title": "Title"}, {})
SPEAKER_SAMPLE = {"text": "Patience is light", "items": ["Sabr", "Shukr"]}
LAYOUT_ICONS = {"layout.cutout_sticker": "scan-face", "layout.new_background": "image", "layout.make_room":
                "panel-bottom", "layout.split": "columns-2", "layout.focus_box": "focus", "layout.band": "rows-3"}
# The card's parts in the order the details show them, with their plain headings.
CARD_PARTS = (("what", "What it is"), ("when", "Use it when"), ("how", "How"), ("where", "Where"),
              ("why", "Why it works"), ("not_when", "Not when"), ("use_cases", "Ideas"),
              ("by_kind", "By kind of video"), ("limits", "Limits"))
KIND_WORDS = {"bayan_short": "Bayan Short", "bayan_long": "Long Bayan", "motion_explainer": "Motion explainer",
              "family_moment": "Family moment", "recitation": "Recitation"}
# Form labels for the motion overlay command's arguments.
LABELS = {"text": "Words", "title": "Small line", "items": "Items (one a line)", "mode": "Style", "value": "Value",
          "look": "Look", "color": "Main colour", "size": "Size (0 = its own)", "duration_ms": "Length (seconds)",
          "asset_id": "Icon or picture id", "asset_ids": "Icons (one id a line)", "image": "Picture file",
          "blur": "Softness (0-1)", "layout": "Layout", "face_x": "Face across (0-1)", "face_y": "Face down (0-1)"}
_SKIP_ARGS = {"clip_id", "start_ms", "track_id", "record", "preset", "moment", "payload", "template_id"}


# ============================================================================= the pieces (read from the code)
@dataclass
class Piece:
    """One ready piece: its command and default arguments (start_ms is the playhead's), where it is listed and
    its instruction card."""
    key: str                       # "overlay:pill_label", "moment:value_ring", "layout:layout.split", "mine:<id>"
    command: str
    name: str
    category: str
    about: str = ""
    args: dict = field(default_factory=dict)
    card: dict = field(default_factory=dict)
    needs_clip: bool = False       # A layout of the speaker's own footage: it needs the video clip.
    preview: str = ""              # A picture file (a library template's preview.png).
    icon: str = "sparkles"         # The drawing of a tile without a rendered picture.
    base: str = ""                 # "My templates": the piece it was saved from.
    islamic: bool = False

    @property
    def name_key(self) -> str:
        return self.key.split(":", 1)[1]

    def words(self) -> str:
        """Everything the search box looks through."""
        parts = [self.name, self.key, self.category, self.about, self.command, self.base]
        for value in self.card.values():
            parts.append(json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value)
        for value in self.args.values():
            parts.append(json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value)
        return " ".join(parts).casefold()


def plain_name(key: str) -> str:
    return NAMES.get(key) or key.replace("_", " ").replace(".", " ").strip().capitalize()


def _knowledge() -> tuple[dict, dict]:
    """(notes by command id, notes by piece name) from every knowledge card file (brain_knowledge.families): a
    file's "commands" and any other {name: {when ...}} table (the animation library's presets, the moments)."""
    commands, pieces = {}, {}
    try:
        import brain_knowledge
        families = brain_knowledge.families()
    except (ImportError, OSError, ValueError):
        return commands, pieces
    for family in families:
        for key, value in family.items():
            if not isinstance(value, dict):
                continue
            target = commands if key == "commands" else pieces
            for name, note in value.items():
                if isinstance(note, dict) and any(part in note for part in ("when", "how", "why", "where")):
                    target.setdefault(name, note)
    return commands, pieces


def _mentions(text, name: str) -> str:
    """The clauses of a long card text that name ``name`` (a preset inside the command's card)."""
    if not isinstance(text, str) or not name:
        return ""
    pattern = re.compile(rf"\b{re.escape(name)}\b")
    clauses = [part.strip() for part in re.split(r"(?<=[.;])\s+", text) if pattern.search(part)]
    return " ".join(clauses)


def _entries() -> dict:
    try:
        import command_catalog
        return {entry["id"]: entry for entry in command_catalog.ENTRIES}
    except ImportError:
        return {}


def _overlay_presets(entries: dict) -> dict:
    import motion_overlay
    found = dict(motion_overlay.PRESETS)
    choices = entries.get(OVERLAY, {}).get("ranges", {}).get("preset", {}).get("choices", ())
    for name in choices:
        found.setdefault(name, "")
    return found


def _islamic_only() -> tuple:
    try:
        import anim_library
        return tuple(anim_library.ISLAMIC_ONLY)
    except (ImportError, AttributeError):
        return ()


def _example_args(entry: dict) -> dict:
    """A catalog entry's example arguments without the fixture's placeholders ("@...") and the placing ones."""
    args = dict(entry.get("example", {}).get("args", {}))
    return {key: value for key, value in args.items()
            if key not in _SKIP_ARGS and not (isinstance(value, str) and value.startswith("@"))}


def preferred_look(project=None) -> str:
    """The look the panel shows and places pieces in: the project's own motion look when it has one, else the
    premium PREMIUM_LOOK (Clean Cards' plain red accent looked cheap in the browser), else the default."""
    import motion_look
    names = motion_look.names()
    own = str(getattr(project, "motion_look", "") or "")
    if own in names:
        return own
    return PREMIUM_LOOK if PREMIUM_LOOK in names else motion_look.DEFAULT_LOOK


def pieces(*, motion_titles=(), templates=(), mine=(), look: str = "") -> list[Piece]:
    """Every ready piece, read from the code now: the motion overlay presets, the UI moments, the speaker layouts
    and the layout.* commands, then ``motion_titles`` (PresetStore records: id, name, payload), ``templates``
    (TemplateStore.list() summaries) and ``mine`` (AnimationTemplates.list()). ``look``: the motion look every
    piece that takes one starts with (preferred_look)."""
    entries = _entries()
    command_notes, piece_notes = _knowledge()
    found: list[Piece] = []
    islamic = _islamic_only()
    overlay_note = command_notes.get(OVERLAY, {})
    use_when = entries.get(OVERLAY, {}).get("use_when", "")
    for name, about in _overlay_presets(entries).items():
        note = dict(piece_notes.get(name) or {})
        if not note:
            note = {key: overlay_note[key] for key in ("where", "not_when", "limits") if overlay_note.get(key)}
            note["when"] = _mentions(overlay_note.get("when"), name) or _mentions(use_when, name)
        note.setdefault("what", about)
        category = ISLAMIC if name in islamic else CATEGORY_OF.get(name, MORE)
        found.append(Piece(f"overlay:{name}", OVERLAY, plain_name(name), category, about,
                           {"preset": name, **SAMPLES.get(name, GENERIC[0]), "duration_ms": 3000}, note,
                           islamic=name in islamic))
    try:
        import reference_match
        moments = reference_match.MOMENTS
    except (ImportError, AttributeError):
        moments = {}
    for name, spec in moments.items():
        note = dict(piece_notes.get(name) or getattr(reference_match, "MOMENT_CARDS", {}).get(name) or {})
        example = note.pop("example", None) or {}
        note.setdefault("what", spec.get("about", ""))
        args = {"moment": name, "params": dict(example.get("params", {})),
                "duration_ms": int(example.get("duration_ms", 2800))}
        found.append(Piece(f"moment:{name}", MOMENT, plain_name(name), "UI moments", spec.get("about", ""), args,
                           note, icon="gallery-thumbnails"))
    try:
        import motion_presets
        layouts = motion_presets.LAYOUTS
    except (ImportError, AttributeError):
        layouts = {}
    speaker_note = command_notes.get(SPEAKER, {})
    for name, about in layouts.items():
        found.append(Piece(f"speaker:{name}", SPEAKER, plain_name(name), "Layouts", about,
                           {"layout": name, **SPEAKER_SAMPLE, "duration_ms": 3000},
                           {"what": about, **speaker_note}, needs_clip=True, icon="scan-face"))
    for command_id, entry in entries.items():
        if not command_id.startswith("layout.") or command_id == SPEAKER:
            continue
        args = _example_args(entry)
        args.setdefault("duration_ms", 2500)
        note = {"what": entry.get("description", ""), "when": entry.get("use_when", ""),
                **command_notes.get(command_id, {})}
        found.append(Piece(f"layout:{command_id}", command_id, entry.get("title") or plain_name(command_id),
                           "Layouts", entry.get("description", ""), args, note, needs_clip=True,
                           icon=LAYOUT_ICONS.get(command_id, "layout-grid")))
    for preset in motion_titles:
        ident, name = str(getattr(preset, "id", "")), str(getattr(preset, "name", ""))
        if ident:
            found.append(Piece(f"title:{ident}", TITLE, name or "Motion title", "Motion titles",
                               "A saved motion title.", {"payload": getattr(preset, "payload", {})},
                               {"what": "A motion title you saved from the timeline.",
                                "how": "Change its words in the Text panel after you insert it."}, icon="type"))
    for template in templates:
        ident = str(template.get("id", ""))
        if ident:
            found.append(Piece(f"template:{ident}", TEMPLATE, str(template.get("name") or "Template"),
                               "Templates", str(template.get("use_when", "")),
                               {"template_id": ident, "values": {}},
                               {"when": str(template.get("use_when", ""))}, preview=str(template.get("preview") or ""),
                               icon="type"))
    if look:  # The pieces whose command takes a look are shown and placed in it (the form can change it).
        for piece in found:
            if "look" in entries.get(piece.command, {}).get("ranges", {}):
                piece.args.setdefault("look", look)
    by_key = {piece.key: piece for piece in found}
    for saved in mine:
        base = by_key.get(saved.get("piece", ""))
        if base is None:
            continue
        found.append(Piece(f"mine:{saved['id']}", base.command, str(saved.get("name") or base.name), MINE,
                           base.about, dict(saved.get("args") or {}), base.card, base.needs_clip, base.preview,
                           base.icon, base=base.key, islamic=base.islamic))
    return found


# ============================================================================= drawing a piece
def _plain(method: str):
    """The Editor method without the command layer's recording (a scratch editor's run is no edit of yours)."""
    from project import Editor
    function = getattr(Editor, method, None)
    return getattr(function, "__wrapped_command__", function)


def sample_picture() -> str:
    """A picture that ships with Cutroom, for the photo and phone pieces' samples."""
    import motion_assets
    return str(motion_assets.BUNDLED_ROOT / "fluent-3d" / "house-with-garden.png")


def resolve(args: dict) -> dict:
    """The sample placeholders filled in ("@picture": the bundled picture)."""
    return {key: (sample_picture() if value == "@picture" else value) for key, value in args.items()}


def piece_plan(piece: Piece, args: dict | None = None, *, side: int = RENDER_SIDE, library=None) -> dict | None:
    """The overlay plan (overlay_renderer's data) a piece draws on a ``side`` x ``side`` frame, made by its own
    command on a scratch project (so it is exactly what a click places); None for a piece without one (a footage
    layout other than layout.speaker, a motion title, a library template). ValueError when its command refuses
    the arguments."""
    args = resolve(dict(piece.args if args is None else args))
    duration = int(args.pop("duration_ms", 3000))
    if piece.command == SPEAKER:
        import motion_look
        import motion_presets
        look = motion_look.look(args.get("look") or motion_look.DEFAULT_LOOK)
        plan, _move = motion_presets.layout_plan(args.get("layout", "speaker_circle"), side, side, 30, duration,
                                                 look, text=str(args.get("text", "")),
                                                 title=str(args.get("title", "")), items=args.get("items"),
                                                 color=str(args.get("color", "")))
        return plan
    methods = {OVERLAY: "insert_motion_overlay", MOMENT: "insert_ui_moment"}
    if piece.command not in methods:
        return None
    from project import Editor, Project
    method = _plain(methods[piece.command])
    if method is None:
        return None
    scratch = Editor(Project.new("Animation preview"))
    _plain("set_sequence_settings")(scratch, width=side, height=side, fps=30)
    if piece.islamic:
        scratch.project.islamic_video = "on"
    if library is not None:
        scratch.motion_asset_library = library
    placed = method(scratch, **args, start_ms=0, duration_ms=duration)
    return scratch.project.source(placed["source_id"]).graphic.overlay


def defaults_that_work(piece: Piece, library=None) -> dict:
    """A new overlay preset nobody wrote samples for: the first GENERIC sample its command takes."""
    if piece.command != OVERLAY or piece.name_key in SAMPLES:
        return piece.args
    for sample in GENERIC:
        args = {"preset": piece.name_key, **sample, "duration_ms": piece.args.get("duration_ms", 3000)}
        if piece.args.get("look"):
            args["look"] = piece.args["look"]
        try:
            piece_plan(piece, args, side=64, library=library)
        except (ValueError, OSError, KeyError, TypeError):
            continue
        return args
    return piece.args


def frame_image(plan: dict, at_ms: float) -> QImage:
    """One frame of a plan as a QImage (straight alpha)."""
    import numpy as np
    import overlay_renderer
    frame = np.ascontiguousarray(overlay_renderer.render_frame(plan, at_ms))
    height, width = frame.shape[:2]
    return QImage(frame.data, width, height, 4 * width, QImage.Format.Format_RGBA8888).copy()


def ink_box(image: QImage, *, margin: float = 0.14, smallest: float = 0.42) -> QRect:
    """The square part of a frame the piece draws on, with a margin round it, so a small pill fills its tile as a
    big card does (a full-frame piece keeps the whole frame). At least ``smallest`` of the frame wide."""
    import numpy as np
    width, height = image.width(), image.height()
    whole = QRect(0, 0, width, height)
    if image.isNull() or not width or not height:
        return whole
    view = image.convertToFormat(QImage.Format.Format_RGBA8888)
    data = np.frombuffer(view.constBits(), dtype=np.uint8, count=view.sizeInBytes())
    alpha = data.reshape(height, view.bytesPerLine())[:, : width * 4].reshape(height, width, 4)[:, :, 3]
    ys, xs = np.nonzero(alpha > 16)
    if not len(xs):
        return whole
    left, right, top, bottom = int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())
    side = max(right - left, bottom - top) * (1 + 2 * margin)
    side = int(min(min(width, height), max(side, smallest * min(width, height))))
    cx, cy = (left + right) / 2, (top + bottom) / 2
    x = int(min(max(0, cx - side / 2), width - side))
    y = int(min(max(0, cy - side / 2), height - side))
    return QRect(x, y, side, side)


def _stage(side: int) -> QPixmap:
    """The ground a piece is shown on: a soft dark gradient with a faint light in the middle, like a dark shot."""
    picture = QPixmap(side, side)
    picture.fill(theme_color("surface.canvas"))
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    ground = QLinearGradient(0, 0, 0, side)
    ground.setColorAt(0.0, theme_color("surface.graph"))
    ground.setColorAt(1.0, theme_color("surface.sunken"))
    painter.fillRect(0, 0, side, side, ground)
    light = QRadialGradient(QPointF(side * 0.5, side * 0.38), side * 0.62)
    light.setColorAt(0.0, theme_color("accent", 34))
    light.setColorAt(1.0, theme_color("accent", 0))
    painter.fillRect(0, 0, side, side, light)
    painter.end()
    return picture


def composed(image: QImage | None, side: int, icon: str = "sparkles", box: QRect | None = None) -> QPixmap:
    """A tile's picture: the drawn part of a piece's frame (``box``; its ink when None) on the stage, or - no
    frame - the piece's drawing."""
    picture = _stage(side)
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    if image is not None and not image.isNull():
        part = box if box is not None else ink_box(image)
        painter.drawImage(QRectF(0, 0, side, side), image, QRectF(part))
    else:
        mark = round(side * 0.36)
        painter.drawPixmap(round((side - mark) / 2), round((side - mark) / 2), ui_icons.pixmap(icon, "text.faint",
                                                                                                mark))
    painter.end()
    return picture


_CODE_STAMP = None

# When Python exits with a panel still alive (a window that was never deleted), the panel lets go of Qt BEFORE Qt
# shuts down (atexit runs the newest handler first; PySide registered its own shutdown on import, earlier): its event
# filters are removed - Qt tearing the widgets down would call the Python eventFilter of a finishing interpreter -,
# its timers stop and its pictures go (17 Nov 2026: test_docking_workspaces ended with an access violation).
_LIVE_PANELS: "weakref.WeakSet" = weakref.WeakSet()


def _before_exit() -> None:
    import shiboken6
    for panel in list(_LIVE_PANELS):
        try:
            if not shiboken6.isValid(panel):
                continue
            for timer in (panel._pump_timer, panel._preview_timer, panel._live_timer):
                timer.stop()
            if shiboken6.isValid(panel.grid):
                panel.grid.viewport().removeEventFilter(panel)
            timeline = getattr(panel, "_timeline", None)
            if timeline is not None and shiboken6.isValid(timeline):
                timeline.viewport().removeEventFilter(panel)
            panel._pictures.clear()
            panel._preview_frames = {}
            # Deleted now, while Python still runs: left for Qt's own shutdown it crashed the process (measured: a
            # shown window with this panel, never deleted, crashed at exit in about 3 runs of 4; deleted here, 0 of 6).
            shiboken6.delete(panel)
        except (AttributeError, RuntimeError):
            pass


atexit.register(_before_exit)


def _code_stamp() -> str:
    """The drawing modules' file times: new drawing code makes new thumbnails."""
    global _CODE_STAMP
    if _CODE_STAMP is None:
        parts = []
        for name in ("motion_overlay", "motion_presets", "anim_library", "reference_match", "overlay_renderer",
                     "motion_look"):
            path = Path(__file__).resolve().parent / f"{name}.py"
            try:
                parts.append(f"{name}:{path.stat().st_mtime_ns}")
            except OSError:
                parts.append(name)
        _CODE_STAMP = "|".join(parts)
    return _CODE_STAMP


def thumb_digest(piece: Piece, args: dict) -> str:
    data = json.dumps([THUMB_VERSION, _code_stamp(), piece.command, args, RENDER_SIDE, TILE_SIDE], sort_keys=True,
                      ensure_ascii=False, default=str)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()[:24]


# ============================================================================= the owner's own records
def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        os.replace(name, path)
    except OSError:
        try:
            os.unlink(name)
        except OSError:
            pass
        raise


class AnimationTemplates:
    """The owner's own animation templates: a piece with his words and settings under a name he chose (and can
    change), kept in a small JSON file in the data folder (in memory when no path is given). A damaged file starts
    empty."""

    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self._items = self._load()

    def _load(self) -> list[dict]:
        if self.path is None:
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        items = data.get("templates") if isinstance(data, dict) else None
        return [item for item in items or [] if isinstance(item, dict) and isinstance(item.get("id"), str)
                and isinstance(item.get("piece"), str) and isinstance(item.get("args"), dict)]

    def _save(self) -> None:
        if self.path is not None:
            _write_json(self.path, {"version": 1, "templates": self._items})

    def list(self) -> list[dict]:
        return [dict(item) for item in sorted(self._items, key=lambda item: str(item.get("name", "")).casefold())]

    def get(self, ident: str) -> dict:
        found = next((item for item in self._items if item["id"] == ident), None)
        if found is None:
            raise ValueError("That template is no longer in My templates.")
        return dict(found)

    @staticmethod
    def _clean(name) -> str:
        name = " ".join(str(name or "").split())[:60]
        if not name:
            raise ValueError("Give the template a name.")
        return name

    def save(self, name: str, piece: str, command: str, args: dict) -> str:
        ident = hashlib.sha256(f"{piece}|{time.time_ns()}|{len(self._items)}".encode()).hexdigest()[:12]
        self._items.append({"id": ident, "name": self._clean(name), "piece": piece, "command": command,
                            "args": json.loads(json.dumps(args, ensure_ascii=False)),
                            "saved": time.strftime("%Y-%m-%d %H:%M")})
        self._save()
        return ident

    def rename(self, ident: str, name: str) -> None:
        found = next((item for item in self._items if item["id"] == ident), None)
        if found is None:
            raise ValueError("That template is no longer in My templates.")
        found["name"] = self._clean(name)
        self._save()

    def delete(self, ident: str) -> None:
        self._items = [item for item in self._items if item["id"] != ident]
        self._save()


class _Favourites:
    """The starred pieces' keys (effects_browser.Favourites in a file, or in memory)."""

    def __init__(self, path=None):
        self._file = None
        self._keys: list[str] = []
        if path:
            from effects_browser import Favourites
            self._file = Favourites(path)

    def __contains__(self, key: str) -> bool:
        return key in self._file if self._file is not None else key in self._keys

    def keys(self) -> list[str]:
        return self._file.keys() if self._file is not None else list(self._keys)

    def toggle(self, key: str) -> bool:
        on = key not in self
        if self._file is not None:
            (self._file.add if on else self._file.remove)(key)
        elif on:
            self._keys.append(key)
        else:
            self._keys.remove(key)
        return on


# ============================================================================= the form
@dataclass
class Field:
    name: str
    label: str
    kind: str                      # text, lines, choice, number, whole, check, colour, json, file
    value: object = None
    place: str = "arg"             # arg (the command's), params (a moment's), values (a template's)
    choices: tuple = ()            # (value, words)
    minimum: float = -1e9
    maximum: float = 1e9
    help: str = ""


def _looks() -> tuple:
    import motion_look
    return (("", "The video's look"), *((key, motion_look.look(key).name) for key in motion_look.names()))


def _modes(preset: str) -> tuple:
    modes = {}
    for module in ("motion_presets", "anim_library"):
        try:
            modes.update(getattr(__import__(module), "MODES", {}))
        except ImportError:
            pass
    return tuple(modes.get(preset, ()))


def _values(preset: str):
    ranges = {}
    for module, name in (("motion_presets", "UI_VALUES"), ("anim_library", "VALUES")):
        try:
            ranges.update(getattr(__import__(module), name, {}))
        except ImportError:
            pass
    return ranges.get(preset)


def _spec_params(command: str) -> dict:
    try:
        import command_layer
        return {param.name: param for param in command_layer.get(command).params}
    except (ImportError, KeyError, ValueError):
        return {}


def _is_colour(name: str, value) -> bool:
    return isinstance(value, str) and (name in ("color", "accent", "box", "ink") or name.endswith("_color")
                                       or bool(re.fullmatch(r"#[0-9a-fA-F]{6}", value)))


def _field_for(name: str, value, place: str, label: str = "", param=None) -> Field:
    label = label or LABELS.get(name) or plain_name(name)
    low = getattr(param, "minimum", None)
    high = getattr(param, "maximum", None)
    choices = tuple(getattr(param, "choices", None) or ())
    if choices:
        return Field(name, label, "choice", value if value is not None else choices[0], place,
                     tuple((choice, plain_name(str(choice)) if choice else "Its own") for choice in choices))
    if _is_colour(name, value):
        return Field(name, label, "colour", value, place)
    if isinstance(value, bool):
        return Field(name, label, "check", value, place)
    if isinstance(value, int):
        return Field(name, label, "whole", value, place, minimum=low if low is not None else -1e9,
                     maximum=high if high is not None else 1e9)
    if isinstance(value, float):
        return Field(name, label, "number", value, place, minimum=low if low is not None else -1e9,
                     maximum=high if high is not None else 1e9)
    if isinstance(value, (list, tuple)) and all(isinstance(item, str) for item in value):
        return Field(name, label, "lines", list(value), place)
    if isinstance(value, (list, dict)):
        return Field(name, label, "json", value, place, help="Data: change it with care.")
    return Field(name, label, "text", "" if value is None else str(value), place)


def fields_for(piece: Piece) -> list[Field]:
    """The Settings form of a piece, from its command's arguments and its defaults."""
    args = piece.args
    fields: list[Field] = []
    params = _spec_params(piece.command)
    if piece.command == OVERLAY:
        preset = args.get("preset", piece.name_key)
        import motion_overlay
        fields.append(Field("text", LABELS["text"], "text", args.get("text", ""), help="English or Urdu."))
        fields.append(Field("title", LABELS["title"], "text", args.get("title", "")))
        fields.append(Field("items", LABELS["items"], "lines", list(args.get("items", []))))
        modes = _modes(preset)
        if modes:
            fields.append(Field("mode", LABELS["mode"], "choice", args.get("mode", modes[0]),
                                choices=tuple((mode, plain_name(mode)) for mode in modes)))
        span = _values(preset)
        if span:
            fields.append(Field("value", LABELS["value"], "number", float(args.get("value", span[1])),
                                minimum=span[0], maximum=span[1]))
        if preset in getattr(motion_overlay, "ASSET_FORMATS", {}):
            fields.append(Field("asset_id", LABELS["asset_id"], "text", args.get("asset_id", ""),
                                help="An id from Find motion assets, such as fluent-3d:light-bulb."))
        if "asset_ids" in args:
            fields.append(Field("asset_ids", LABELS["asset_ids"], "lines", list(args.get("asset_ids", []))))
        if "image" in args:
            fields.append(Field("image", LABELS["image"], "file", args.get("image", "")))
        fields.append(Field("look", LABELS["look"], "choice", args.get("look", ""), choices=_looks()))
        fields.append(Field("color", LABELS["color"], "colour", args.get("color", "")))
        fields.append(Field("size", LABELS["size"], "number", float(args.get("size", 0.0)), minimum=0, maximum=2))
    elif piece.command == MOMENT:
        try:
            import reference_match
            spec = reference_match.MOMENTS[args.get("moment", piece.name_key)]["params"]
        except (ImportError, KeyError):
            spec = {}
        given = args.get("params", {})
        for name, (default, _check) in spec.items():
            if name in ("x", "y", "size"):
                continue
            fields.append(_field_for(name, given.get(name, default), "params"))
        accent = given.get("accent")
        if accent is not None or spec:
            fields.append(Field("accent", "Accent colour", "colour", accent or "", "params"))
    elif piece.command == TEMPLATE:
        for parameter in piece.card.get("_parameters", []):
            kind = {"text": "text", "color": "colour", "number": "number"}.get(parameter.get("kind"))
            if kind:
                fields.append(Field(parameter["key"], str(parameter.get("label") or plain_name(parameter["key"])),
                                    kind, parameter.get("default", ""), "values",
                                    minimum=parameter.get("min", -1e9), maximum=parameter.get("max", 1e9)))
    elif piece.command != TITLE:
        for name, param in params.items():
            if name in _SKIP_ARGS or name == "duration_ms":
                continue
            if name in args or getattr(param, "choices", None) or name in ("text", "title", "look"):
                value = args.get(name, getattr(param, "default", None))
                fields.append(_field_for(name, value, "arg", param=param))
    if piece.command != TITLE:
        fields.append(Field("duration_ms", LABELS["duration_ms"], "number",
                            round(int(args.get("duration_ms", 3000)) / 1000, 2), minimum=0.2, maximum=60))
    return fields


def args_from(piece: Piece, values: dict) -> dict:
    """The command's arguments from the form's values (an empty box keeps the piece's own choice)."""
    args = {key: value for key, value in piece.args.items() if key in ("preset", "moment", "layout", "payload",
                                                                         "template_id")}
    params, template_values = dict(piece.args.get("params", {})), {}
    for name, (place, value) in values.items():
        if name == "duration_ms":
            args["duration_ms"] = int(round(float(value) * 1000))
            continue
        if place == "params":
            params[name] = value
            continue
        if place == "values":
            template_values[name] = value
            continue
        if value in ("", [], None):
            continue
        args[name] = value
    if piece.command == MOMENT:
        args["params"] = {key: value for key, value in params.items() if value is not None}
    if piece.command == TEMPLATE:
        args["values"] = {key: value for key, value in template_values.items() if value not in ("", None)}
    if piece.command == OVERLAY and args.get("size") == 0.0:
        args.pop("size")
    return args


class ColourButton(QPushButton):
    """A colour box: click to choose; "" means the look's own colour."""

    def __init__(self, value: str = "", parent=None):
        super().__init__(parent)
        self.setAccessibleName("Choose a colour")
        self.clicked.connect(self._choose)
        self.set_value(value)

    def value(self) -> str:
        return self._value

    def set_value(self, value: str) -> None:
        self._value = value if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value or "") else ""
        swatch = QPixmap(14, 14)
        swatch.fill(QColor(self._value) if self._value else theme_color("surface.raised"))
        self.setIcon(QIcon(swatch))
        self.setText(self._value.upper() if self._value else "Its own colour")

    def _choose(self) -> None:
        chosen = QColorDialog.getColor(QColor(self._value) if self._value else theme_color("accent"), self,
                                       "Choose a colour")
        if chosen.isValid():
            self.set_value(chosen.name())


class SettingsForm(QWidget):
    """The Settings of the selected piece: one control per Field; ``values()`` reads them back."""

    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.form = QFormLayout(self)
        self.form.setContentsMargins(0, 0, 0, 0)
        self.form.setSpacing(SPACE[1])
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.controls: dict[str, tuple[Field, QWidget]] = {}

    def set_fields(self, fields: list[Field]) -> None:
        while self.form.rowCount():
            self.form.removeRow(0)
        self.controls = {}
        for item in fields:
            control = self._control(item)
            control.setAccessibleName(item.label)
            if item.help:
                control.setToolTip(item.help)
            self.form.addRow(item.label, control)
            self.controls[item.name] = (item, control)

    def _control(self, item: Field) -> QWidget:
        if item.kind == "choice":
            box = QComboBox()
            for value, words in item.choices:
                box.addItem(words, value)
            index = box.findData(item.value)
            box.setCurrentIndex(max(0, index))
            box.currentIndexChanged.connect(lambda _index: self.changed.emit())
            return box
        if item.kind in ("number", "whole"):
            box = QDoubleSpinBox() if item.kind == "number" else QSpinBox()
            low, high = max(item.minimum, -1e9), min(item.maximum, 1e9)
            if item.kind == "whole":
                box.setRange(int(max(low, -2**31 + 1)), int(min(high, 2**31 - 1)))
            else:
                box.setDecimals(2)
                box.setSingleStep(0.1)
                box.setRange(low, high)
            box.setValue(item.value or 0)
            box.valueChanged.connect(lambda _value: self.changed.emit())
            return box
        if item.kind == "check":
            box = QCheckBox()
            box.setChecked(bool(item.value))
            box.toggled.connect(lambda _on: self.changed.emit())
            return box
        if item.kind == "colour":
            button = ColourButton(str(item.value or ""))
            button.clicked.connect(self.changed.emit)
            return button
        if item.kind in ("lines", "json"):
            box = QPlainTextEdit()
            box.setPlainText("\n".join(item.value) if item.kind == "lines" else
                             json.dumps(item.value, ensure_ascii=False, indent=1))
            box.setFixedHeight(64 if item.kind == "lines" else 96)
            box.textChanged.connect(self.changed.emit)
            return box
        box = QLineEdit(str(item.value or ""))
        box.textChanged.connect(lambda _text: self.changed.emit())
        if item.kind == "file":
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.addWidget(box, 1)
            browse = IconButton("folder-open", "Choose a picture file.")
            browse.clicked.connect(lambda: self._browse(box))
            line.addWidget(browse)
            row.line_edit = box
            return row
        return box

    def _browse(self, box: QLineEdit) -> None:
        path, _filter = QFileDialog.getOpenFileName(self, "Choose a picture", "", "Pictures (*.png *.jpg *.jpeg)")
        if path:
            box.setText(path)

    def set_value(self, name: str, value) -> None:
        """Change one control (tests, and a saved template's values)."""
        item, control = self.controls[name]
        if isinstance(control, QComboBox):
            control.setCurrentIndex(max(0, control.findData(value)))
        elif isinstance(control, (QDoubleSpinBox, QSpinBox)):
            control.setValue(value)
        elif isinstance(control, QCheckBox):
            control.setChecked(bool(value))
        elif isinstance(control, ColourButton):
            control.set_value(value)
        elif isinstance(control, QPlainTextEdit):
            control.setPlainText("\n".join(value) if item.kind == "lines" else json.dumps(value, ensure_ascii=False))
        elif hasattr(control, "line_edit"):
            control.line_edit.setText(str(value))
        else:
            control.setText(str(value))

    def values(self) -> dict:
        """{name: (place, value)}; ValueError in plain words for a data box that is not valid."""
        found = {}
        for name, (item, control) in self.controls.items():
            if isinstance(control, QComboBox):
                value = control.currentData()
            elif isinstance(control, (QDoubleSpinBox, QSpinBox)):
                value = control.value()
            elif isinstance(control, QCheckBox):
                value = control.isChecked()
            elif isinstance(control, ColourButton):
                value = control.value()
            elif isinstance(control, QPlainTextEdit):
                text = control.toPlainText()
                if item.kind == "lines":
                    value = [line.strip() for line in text.splitlines() if line.strip()]
                else:
                    try:
                        value = json.loads(text) if text.strip() else item.value
                    except ValueError:
                        raise ValueError(f"The {item.label} box is not valid data.") from None
            elif hasattr(control, "line_edit"):
                value = control.line_edit.text().strip()
            else:
                value = control.text().strip()
            found[name] = (item.place, value)
        return found


# ============================================================================= the grid
class _Tile(QStyledItemDelegate):
    """A tile as in a pro editor's browser: the picture in a rounded card, the name under it, a star when it is a
    favourite, an accent outline when selected and a faint one under the mouse."""

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel

    def sizeHint(self, option, index):  # noqa: N802 - Qt's name
        return QSize(TILE_SIDE + 12, TILE_SIDE + 40)

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(option.rect).adjusted(4, 4, -4, -4)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        card = QPainterPath()
        card.addRoundedRect(rect, 6, 6)
        painter.fillPath(card, theme_color("surface.raised"))
        picture_rect = QRectF(rect.left(), rect.top(), rect.width(), rect.width())
        clip = QPainterPath()
        clip.addRoundedRect(picture_rect, 6, 6)
        picture = index.data(Qt.ItemDataRole.DecorationRole)
        if isinstance(picture, QIcon):
            picture = picture.pixmap(QSize(TILE_SIDE, TILE_SIDE))
        if isinstance(picture, QPixmap) and not picture.isNull():
            painter.setClipPath(clip)
            painter.drawPixmap(picture_rect.toRect(), picture)
            painter.setClipping(False)
        key = index.data(Qt.ItemDataRole.UserRole)
        if key in self.panel.favourites:
            star = ui_icons.pixmap("star", "playhead", 14)
            painter.drawPixmap(round(picture_rect.right() - 20), round(picture_rect.top() + 6), star)
        font = painter.font()
        font.setPointSizeF(8.5)
        font.setBold(selected)
        painter.setFont(font)
        painter.setPen(theme_color("text.primary") if selected else theme_color("text.secondary"))
        below = rect.bottom() - picture_rect.bottom()
        words = QRectF(rect.left() + 4, picture_rect.bottom() + 3, rect.width() - 8, below - 4)
        painter.drawText(words, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
                         str(index.data(Qt.ItemDataRole.DisplayRole) or ""))
        if selected or hovered:
            outline = theme_color("accent") if selected else theme_color("line.strong")
            painter.setPen(QPen(outline, 2 if selected else 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect, 6, 6)
        painter.restore()


class _CategoryRow(QStyledItemDelegate):
    """A category row: its name, its count on the right in a faint colour, a lit bar when it is the one shown."""

    def sizeHint(self, option, index):  # noqa: N802 - Qt's name
        return QSize(CATEGORY_WIDTH - 8, 28)

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(option.rect).adjusted(2, 1, -2, -1)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if selected or hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme_color("accent", 60) if selected else theme_color("surface.raised"))
            painter.drawRoundedRect(rect, 4, 4)
        if selected:
            painter.setBrush(theme_color("accent"))
            painter.drawRoundedRect(QRectF(rect.left(), rect.top() + 5, 3, rect.height() - 10), 1.5, 1.5)
        font = painter.font()
        font.setBold(selected)
        painter.setFont(font)
        count = index.data(COUNT_ROLE)
        words = rect.adjusted(10, 0, -30, 0)
        painter.setPen(theme_color("text.primary") if selected else theme_color("text.secondary"))
        name = painter.fontMetrics().elidedText(str(index.data(Qt.ItemDataRole.DisplayRole) or ""),
                                                Qt.TextElideMode.ElideRight, round(words.width()))
        painter.drawText(words, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, name)
        font.setBold(False)
        painter.setFont(font)
        painter.setPen(theme_color("text.faint"))
        painter.drawText(rect.adjusted(0, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                         str(count if count is not None else ""))
        painter.restore()


class _Grid(QListWidget):
    """The tiles; dragging one carries its key (ANIM_MIME) to the timeline."""

    def mimeTypes(self):  # noqa: N802 - Qt's name
        return [ANIM_MIME]

    def mimeData(self, items):  # noqa: N802 - Qt's name
        data = QMimeData()
        if items:
            data.setData(ANIM_MIME, str(items[0].data(Qt.ItemDataRole.UserRole)).encode("utf-8"))
        return data


@dataclass
class Placement:
    """What this panel placed last: re-running it with new settings stays one undo step."""
    key: str
    command: str
    args: dict
    result: object
    revision: int


# ============================================================================= the panel
class AnimationsPanel(QWidget):
    """Browse, preview and insert every ready piece (see the module's words). The window gives:

    editor     () -> the Editor
    playhead   () -> the playhead's time in ms
    run        (operation) -> its result: runs a change as a menu command does (source "ui", the views refresh);
               raises the command's ValueError when it is refused
    selected   () -> the selected timeline clip's id or ""
    library    () -> (motion title presets, library template summaries)
    data_dir   the favourites and My templates files; cache_dir the thumbnails (both optional: in memory)
    """

    statusMessage = Signal(str)
    inserted = Signal(object)          # The command's result after an insert or an applied change.

    def __init__(self, *, editor, playhead=lambda: 0, run=None, selected=lambda: "", library=None,
                 data_dir=None, cache_dir=None, asset_library=None, parent=None):
        super().__init__(parent)
        self._editor, self._playhead, self._selected = editor, playhead, selected
        self._run_hook, self._library = run, library
        self._asset_library = asset_library
        self.cache_dir = Path(cache_dir) if cache_dir else None
        data = Path(data_dir) if data_dir else None
        self.favourites = _Favourites(data / "animation_favourites.json" if data else None)
        self.templates = AnimationTemplates(data / "animation_templates.json" if data else None)
        self._pieces: dict[str, Piece] = {}
        self._items: dict[str, QListWidgetItem] = {}
        self._pictures: dict[str, QPixmap] = {}
        _LIVE_PANELS.add(self)
        self._queue: list[str] = []
        self._placed: Placement | None = None
        self._current = ""
        self._preview_key, self._preview_plan, self._preview_ms, self._preview_frames = "", None, 0, {}
        self._category = ALL
        self._shown = False
        self._build()
        self._pump_timer = QTimer(self)
        self._pump_timer.setSingleShot(True)
        self._pump_timer.setInterval(15)
        self._pump_timer.timeout.connect(self._pump)
        self._preview_timer = QTimer(self)
        self._preview_timer.setInterval(PREVIEW_STEP_MS)
        self._preview_timer.timeout.connect(self._preview_step)
        self._live_timer = QTimer(self)
        self._live_timer.setSingleShot(True)
        self._live_timer.setInterval(300)
        self._live_timer.timeout.connect(self._settings_preview)
        self.refresh()

    # ----- building the widgets
    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE[1], SPACE[1], SPACE[1], SPACE[1])
        layout.setSpacing(SPACE[1])
        top = QHBoxLayout()
        top.setSpacing(SPACE[0])
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search: price, list, name tag, number, Urdu ...")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(ui_icons.icon("search", "text.muted"), QLineEdit.ActionPosition.LeadingPosition)
        self.search.setAccessibleName("Search animations")
        self.search.textChanged.connect(lambda _text: self._filter())
        top.addWidget(self.search, 1)
        self.count = QLabel("")
        self.count.setProperty("role", "caption")
        top.addWidget(self.count)
        layout.addLayout(top)
        # The categories in a column left of the tiles, as in CapCut's and Premiere's browsers.
        self.categories = QListWidget()
        self.categories.setObjectName("AnimationCategories")
        self.categories.setAccessibleName("Animation categories")
        self.categories.setFixedWidth(CATEGORY_WIDTH)
        self.categories.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.categories.setItemDelegate(_CategoryRow(self.categories))
        self.categories.currentItemChanged.connect(
            lambda item, _old: self.set_category(item.data(Qt.ItemDataRole.UserRole)) if item is not None else None)
        self.grid = _Grid()
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setUniformItemSizes(True)
        self.grid.setGridSize(QSize(TILE_SIDE + 12, TILE_SIDE + 40))
        self.grid.setIconSize(QSize(TILE_SIDE, TILE_SIDE))
        self.grid.setSpacing(0)
        self.grid.setMouseTracking(True)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.grid.setDragEnabled(True)
        self.grid.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid.setItemDelegate(_Tile(self))
        self.grid.setAccessibleName("Animations")
        self.grid.currentItemChanged.connect(lambda item, _old: self._select(item))
        self.grid.itemDoubleClicked.connect(lambda item: self.insert(item.data(Qt.ItemDataRole.UserRole)))
        self.grid.itemEntered.connect(lambda item: self._hover(item.data(Qt.ItemDataRole.UserRole)))
        self.grid.customContextMenuRequested.connect(self._context_menu)
        self.grid.viewport().installEventFilter(self)
        self.empty = hint("No piece matches. Clear the search or choose All.")
        self.empty.setVisible(False)
        browser = QWidget()
        row = QHBoxLayout(browser)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE[0])
        row.addWidget(self.categories)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(self.grid, 1)
        column.addWidget(self.empty)
        row.addLayout(column, 1)
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.addWidget(browser)
        self.splitter.addWidget(self._build_details())
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)
        layout.addWidget(self.splitter, 1)

    def _build_details(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        details = QVBoxLayout(body)
        details.setContentsMargins(0, SPACE[0], SPACE[0], SPACE[1])
        details.setSpacing(SPACE[1])
        head = QHBoxLayout()
        head.setSpacing(SPACE[2])
        self.preview = QLabel()
        self.preview.setFixedSize(PREVIEW_SIDE, PREVIEW_SIDE)
        self.preview.setAccessibleName("Preview of the piece")
        head.addWidget(self.preview, 0, Qt.AlignmentFlag.AlignTop)
        side = QVBoxLayout()
        side.setSpacing(SPACE[0])
        self.title = section_title("Choose a piece")
        self.kind = caption("")
        self.about = hint("Click a tile to see what it is for; double-click or drag it onto the timeline to place "
                          "it at that time.")
        side.addWidget(self.title)
        side.addWidget(self.kind)
        side.addWidget(self.about)
        side.addStretch(1)
        buttons = FlowLayout(spacing=SPACE[0], line_spacing=SPACE[0])
        self.insert_button = QPushButton("Insert at Playhead")
        self.insert_button.setProperty("primary", True)
        self.insert_button.setIcon(ui_icons.icon("plus", "text.on_accent"))
        self.insert_button.setToolTip("Put this piece on the timeline at the playhead with the settings below "
                                      "(one undo step).")
        self.insert_button.clicked.connect(lambda: self.insert(self._current, use_form=True))
        buttons.addWidget(self.insert_button)
        self.star = IconButton("star", "Add to Favourites or take it off.", checkable=True)
        self.star.clicked.connect(lambda: self.toggle_favourite(self._current))
        buttons.addWidget(self.star)
        self.save_button = IconButton("save", "Save as my template: this piece with these settings, under a name.")
        self.save_button.clicked.connect(self._ask_save)
        buttons.addWidget(self.save_button)
        side.addLayout(buttons)
        head.addLayout(side, 1)
        details.addLayout(head)
        self.message = hint("")
        self.message.setVisible(False)
        details.addWidget(self.message)
        self.settings_group = CollapsibleGroup("Settings", "Words, numbers, colours, the look and the length.")
        self.form = SettingsForm()
        self.form.changed.connect(lambda: self._live_timer.start())
        self.settings_group.add(self.form)
        self.apply_button = QPushButton("Apply to the Placed One")
        self.apply_button.setToolTip("Make the piece you just placed again with these settings (still one undo "
                                     "step).")
        self.apply_button.clicked.connect(self.apply_changes)
        self.apply_button.setEnabled(False)
        self.settings_group.add(self.apply_button)
        details.addWidget(self.settings_group)
        self.card_group = CollapsibleGroup("How to use it", "When, where and why - and when not.")
        self.card = QLabel("")
        self.card.setWordWrap(True)
        self.card.setTextFormat(Qt.TextFormat.RichText)
        self.card.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.card_group.add(self.card)
        details.addWidget(self.card_group)
        details.addStretch(1)
        scroll.setWidget(body)
        self._set_preview(None)
        return scroll

    # ----- filling
    @property
    def editor(self):
        return self._editor()

    def refresh(self) -> None:
        """Read every piece from the code again (and the library's titles and templates), keep the selection."""
        titles, library = ((), ())
        if self._library is not None:
            try:
                titles, library = self._library()
            except (OSError, ValueError):
                titles, library = (), ()
        found = pieces(motion_titles=titles, templates=library, mine=self.templates.list(),
                       look=preferred_look(self.editor.project))
        for piece in found:
            if piece.command == TEMPLATE:
                summary = next((item for item in library if item.get("id") == piece.name_key), {})
                piece.card["_parameters"] = summary.get("parameters", [])
        self._pieces = {piece.key: piece for piece in found}
        current = self._current
        self.grid.clear()
        self._items = {}
        for piece in found:
            item = QListWidgetItem(piece.name)
            item.setData(Qt.ItemDataRole.UserRole, piece.key)
            item.setToolTip(f"{piece.name} - {piece.about}" if piece.about else piece.name)
            item.setIcon(QIcon(self._picture(piece)))
            self.grid.addItem(item)
            self._items[piece.key] = item
        self._fill_categories()
        self._filter()
        if current in self._items:
            self.grid.setCurrentItem(self._items[current])
        self._pump_timer.start()

    def piece(self, key: str) -> Piece:
        return self._pieces[key]

    def keys(self, *, visible: bool = False) -> list[str]:
        return [key for key, item in self._items.items() if not (visible and item.isHidden())]

    def _islamic_video(self) -> bool:
        try:
            import nasheeds
            return nasheeds.is_islamic(self.editor.project)
        except (ImportError, AttributeError):
            return False

    def _fill_categories(self) -> None:
        """The category column: All, Favourites, My templates, then each category that has pieces (Islamic only
        in an Islamic video), with its count."""
        counts = {}
        for piece in self._pieces.values():
            counts[piece.category] = counts.get(piece.category, 0) + 1
        counts[FAVOURITES] = sum(key in self.favourites for key in self._pieces)
        islamic = self._islamic_video()
        counts[ALL] = sum(islamic or not piece.islamic for piece in self._pieces.values())
        self._filling = True
        self.categories.clear()
        for name in CATEGORIES:
            if name not in (ALL, FAVOURITES, MINE) and not counts.get(name):
                continue
            if name == ISLAMIC and not islamic:
                continue
            item = QListWidgetItem(name)
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setData(COUNT_ROLE, counts.get(name, 0))
            item.setToolTip(f"Show {name.lower()}.")
            self.categories.addItem(item)
        names = [self.categories.item(row).data(Qt.ItemDataRole.UserRole) for row in range(self.categories.count())]
        if self._category not in names:
            self._category = ALL
        self.categories.setCurrentRow(names.index(self._category))
        self._filling = False

    def category_names(self) -> list[str]:
        return [self.categories.item(row).data(Qt.ItemDataRole.UserRole) for row in range(self.categories.count())]

    def set_category(self, name: str) -> None:
        if getattr(self, "_filling", False):
            return
        self._category = name
        names = self.category_names()
        if name in names and self.categories.currentRow() != names.index(name):
            self.categories.setCurrentRow(names.index(name))
            return
        self._filter()

    def _filter(self) -> None:
        words = self.search.text().casefold().split()
        islamic = self._islamic_video()
        shown = 0
        for key, item in self._items.items():
            piece = self._pieces[key]
            visible = ((self._category == ALL and (islamic or not piece.islamic))
                       or (self._category == FAVOURITES and key in self.favourites)
                       or piece.category == self._category)
            if visible and words:
                text = piece.words()
                visible = all(word in text for word in words)
            item.setHidden(not visible)
            shown += visible
        self.empty.setVisible(not shown)
        self.count.setText(f"{shown} pieces")

    # ----- thumbnails
    def _cache_file(self, piece: Piece) -> Path | None:
        if self.cache_dir is None:
            return None
        return self.cache_dir / f"{thumb_digest(piece, piece.args)}.png"

    def _picture(self, piece: Piece) -> QPixmap:
        """The tile's picture now: a cached one, the template's preview, or the drawing while it is being made."""
        if piece.key in self._pictures:
            return self._pictures[piece.key]
        if piece.preview and Path(piece.preview).is_file():
            image = QImage(piece.preview)
            if not image.isNull():
                side = min(image.width(), image.height())
                square = image.copy((image.width() - side) // 2, (image.height() - side) // 2, side, side)
                picture = composed(square, TILE_SIDE)
                self._pictures[piece.key] = picture
                return picture
        cached = self._cache_file(piece)
        if cached is not None and cached.is_file():
            picture = QPixmap(str(cached))
            if not picture.isNull():
                self._pictures[piece.key] = picture
                return picture
        if piece.command in (OVERLAY, MOMENT, SPEAKER) and piece.key not in self._queue:
            self._queue.append(piece.key)
        return composed(None, TILE_SIDE, piece.icon)

    def make_thumbnail(self, key: str) -> QPixmap:
        """Draw one piece's thumbnail now (from its default plan), keep it in the cache folder."""
        piece = self._pieces[key]
        image = None
        try:
            if piece.command == OVERLAY and piece.name_key not in SAMPLES and not piece.base:
                piece.args = defaults_that_work(piece, self._assets())
            plan = piece_plan(piece, library=self._assets())
            if plan is not None:
                image = frame_image(plan, plan["duration_ms"] * SHOWN_AT)
        except (ValueError, OSError, KeyError, TypeError, RuntimeError):
            image = None
        picture = composed(image, TILE_SIDE * 2 if image is not None else TILE_SIDE, piece.icon)
        if image is not None:
            picture = picture.scaled(TILE_SIDE, TILE_SIDE, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
            cached = self._cache_file(piece)
            if cached is not None:
                try:
                    cached.parent.mkdir(parents=True, exist_ok=True)
                    picture.save(str(cached), "PNG")
                except OSError:
                    pass
        self._pictures[key] = picture
        item = self._items.get(key)
        if item is not None:
            item.setIcon(QIcon(picture))
        return picture

    def _pump(self) -> None:
        """One thumbnail per turn of the event loop while the panel shows, so the window never waits."""
        if not self._queue or not self.isVisible():
            return
        key = self._queue.pop(0)
        if key in self._pieces:
            self.make_thumbnail(key)
        if self._queue:
            self._pump_timer.start()

    def showEvent(self, event):  # noqa: N802 - Qt's name
        super().showEvent(event)
        if self._shown:  # Shown again: new presets, titles and templates since, and the video's Islamic switch.
            self.refresh()
        self._shown = True
        self._pump_timer.start()
        if self._current:
            self._preview_timer.start()

    def hideEvent(self, event):  # noqa: N802 - Qt's name
        super().hideEvent(event)
        self._preview_timer.stop()

    def _assets(self):
        if self._asset_library is not None:
            return self._asset_library
        return getattr(self.editor, "motion_asset_library", None)

    # ----- the details and the moving preview
    def _select(self, item) -> None:
        key = item.data(Qt.ItemDataRole.UserRole) if item is not None else ""
        self._current = key or ""
        piece = self._pieces.get(self._current)
        if piece is None:
            self.title.setText("Choose a piece")
            self._set_preview(None)
            return
        self.title.setText(piece.name)
        self.kind.setText(piece.category + (" - needs the speaker's video clip" if piece.needs_clip else ""))
        self.about.setText(piece.about or piece.card.get("what", ""))
        self.star.setChecked(key in self.favourites)
        self.card.setText(card_html(piece.card))
        self.form.set_fields(fields_for(piece))
        self._live_timer.stop()
        self._show_message("")
        self.apply_button.setEnabled(self._placed is not None and self._placed.key == key)
        self._start_preview(key)

    def _hover(self, key: str) -> None:
        if key and key != self._preview_key and key in self._pieces:
            self._start_preview(key)

    def leaveEvent(self, event):  # noqa: N802 - Qt's name
        super().leaveEvent(event)
        if self._current and self._preview_key != self._current:
            self._start_preview(self._current)

    def _start_preview(self, key: str, args: dict | None = None) -> None:
        piece = self._pieces[key]
        self._preview_key, self._preview_ms, self._preview_frames = key, 0, {}
        self._preview_box = None
        try:
            self._preview_plan = piece_plan(piece, args, library=self._assets())
        except (ValueError, OSError, KeyError, TypeError, RuntimeError) as error:
            self._preview_plan = None
            if args is not None:
                self._show_message(str(error), error=True)
        if self._preview_plan is None:
            self._set_preview(self._pictures.get(key) or composed(None, PREVIEW_SIDE, piece.icon))
            self._preview_timer.stop()
            return
        try:  # One part of the frame for every step (the built piece's ink), so the preview does not jump.
            self._preview_box = ink_box(frame_image(self._preview_plan,
                                                    self._preview_plan["duration_ms"] * SHOWN_AT))
        except (ValueError, OSError, RuntimeError):
            self._preview_box = None
        self._preview_step()
        if self.isVisible():
            self._preview_timer.start()

    def _preview_step(self) -> None:
        plan = self._preview_plan
        if plan is None:
            self._preview_timer.stop()
            return
        length = max(1, int(plan["duration_ms"]))
        step = self._preview_ms
        picture = self._preview_frames.get(step)
        if picture is None:
            try:
                picture = composed(frame_image(plan, step), PREVIEW_SIDE, box=self._preview_box)
            except (ValueError, OSError, RuntimeError):
                self._preview_timer.stop()
                return
            self._preview_frames[step] = picture
        self._set_preview(picture)
        self._preview_ms = step + PREVIEW_STEP_MS if step + PREVIEW_STEP_MS < length else 0

    def _set_preview(self, picture: QPixmap | None) -> None:
        if picture is None:
            picture = composed(None, PREVIEW_SIDE, "sparkles")
        if picture.width() != PREVIEW_SIDE:
            picture = picture.scaled(PREVIEW_SIDE, PREVIEW_SIDE, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
        rounded = QPixmap(picture.size())
        rounded.fill(Qt.GlobalColor.transparent)
        painter = QPainter(rounded)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, picture.width(), picture.height()), 6, 6)
        painter.setClipPath(path)
        painter.drawPixmap(0, 0, picture)
        painter.setClipping(False)
        painter.setPen(QPen(theme_color("line.default"), 1))
        painter.setBrush(QBrush(Qt.BrushStyle.NoBrush))
        painter.drawRoundedRect(QRectF(0.5, 0.5, picture.width() - 1, picture.height() - 1), 6, 6)
        painter.end()
        self.preview.setPixmap(rounded)

    def _settings_preview(self) -> None:
        """The Settings changed: the preview shows them (nothing on the timeline changes yet)."""
        piece = self._pieces.get(self._current)
        if piece is None:
            return
        try:
            args = args_from(piece, self.form.values())
        except ValueError as error:
            self._show_message(str(error), error=True)
            return
        self._show_message("")
        self._start_preview(self._current, args)

    def _show_message(self, text: str, *, error: bool = False) -> None:
        self.message.setText(text)
        self.message.setVisible(bool(text))
        tone = theme_color("state.danger" if error else "state.ok").name()
        self.message.setStyleSheet(f"color: {tone};" if text else "")
        if text:
            self.statusMessage.emit(text)

    # ----- placing pieces
    def _run(self, operation):
        if self._run_hook is not None:
            return self._run_hook(operation)
        import command_layer
        with command_layer.source(self.editor, "ui"):
            return operation()

    def _clip_for(self, at_ms: int) -> str:
        """The speaker's video clip a layout goes on: the selected video clip, else the lowest video track's clip
        under the time."""
        project = self.editor.project
        tracks = {track.id: track for track in project.tracks}

        def footage(clip) -> bool:
            track = tracks.get(clip.track_id)
            try:
                source = project.source(clip.source_id)
            except ValueError:
                return False
            return (track is not None and track.kind == "Video" and getattr(source, "graphic", None) is None
                    and str(getattr(source, "kind", "")) == "Video")

        chosen = self._selected() or ""
        clip = next((item for item in project.clips if item.id == chosen), None)
        if clip is not None and footage(clip):
            return clip.id
        order = [track.id for track in project.tracks]
        under = [item for item in project.clips if item.start_ms <= at_ms < item.end_ms and footage(item)]
        under.sort(key=lambda item: order.index(item.track_id) if item.track_id in order else 0)
        return under[0].id if under else ""

    def full_args(self, piece: Piece, args: dict, at_ms: int, clip_id: str = "") -> dict:
        full = resolve(dict(args))
        full["start_ms"] = int(at_ms)
        if piece.needs_clip:
            clip = clip_id or self._clip_for(int(at_ms))
            if not clip:
                raise ValueError("Put the playhead over the speaker's video clip (or select it) first: this layout "
                                 "moves the speaker's own footage.")
            full["clip_id"] = clip
        return full

    def insert(self, key: str, *, at_ms: int | None = None, clip_id: str = "", use_form: bool = False):
        """Place a piece at ``at_ms`` (the playhead) with its defaults - or the Settings form's values - by its own
        command: one undo step. Returns the command's result, or None when it was refused (the reason is shown)."""
        piece = self._pieces.get(key)
        if piece is None:
            return None
        try:
            args = args_from(piece, self.form.values()) if use_form and key == self._current else piece.args
            if piece.command == OVERLAY and not use_form and piece.name_key not in SAMPLES and not piece.base:
                args = piece.args = defaults_that_work(piece, self._assets())
            when = self._playhead() if at_ms is None else at_ms
            full = self.full_args(piece, args, when, clip_id)
            import command_layer
            result = self._run(lambda: command_layer.run(self.editor, piece.command, full, source_name="ui"))
        except (ValueError, OSError) as error:
            self._show_message(str(error), error=True)
            return None
        self._placed = Placement(key, piece.command, full, result, self.editor.revision)
        self.apply_button.setEnabled(key == self._current)
        self._show_message(f"{piece.name} placed at {full['start_ms'] / 1000:.2f} s. One undo step; change it in "
                           "Settings and press Apply.")
        self.inserted.emit(result)
        return result

    def apply_changes(self):
        """Make the piece placed last again with the Settings form's values - still one undo step."""
        placed = self._placed
        piece = self._pieces.get(self._current)
        if placed is None or piece is None or placed.key != piece.key:
            return self.insert(self._current, use_form=True)
        import command_layer
        editor = self.editor
        try:
            args = args_from(piece, self.form.values())
            full = self.full_args(piece, args, placed.args["start_ms"], placed.args.get("clip_id", ""))
            if editor.revision == placed.revision and editor.can_undo:
                def operation():
                    editor.undo()  # The placement goes, its new version comes: one step in the history.
                    try:
                        return command_layer.run(editor, piece.command, full, source_name="ui")
                    except Exception:
                        editor.redo()
                        raise
            else:
                ids = [ident for ident in _clip_ids(placed.result)
                       if any(clip.id == ident for clip in editor.project.clips)]
                if piece.needs_clip or not ids:
                    raise ValueError("Other changes came after this piece was placed. Undo back to it, or insert it "
                                     "again with these settings.")

                def operation():
                    revision = editor.revision
                    try:
                        with command_layer.group(editor, f"Change {piece.name}"):
                            command_layer.run(editor, "clip.remove_many", {"clip_ids": ids}, source_name="ui")
                            return command_layer.run(editor, piece.command, full, source_name="ui")
                    except (ValueError, OSError):
                        if editor.revision != revision:
                            editor.discard_last_step()
                        raise
            result = self._run(operation)
        except (ValueError, OSError) as error:
            self._show_message(str(error), error=True)
            return None
        self._placed = Placement(piece.key, piece.command, full, result, editor.revision)
        self._show_message(f"{piece.name} changed. Still one undo step.")
        self.inserted.emit(result)
        return result

    # ----- favourites and my templates
    def toggle_favourite(self, key: str) -> bool:
        if key not in self._pieces:
            return False
        on = self.favourites.toggle(key)
        self.star.setChecked(on if key == self._current else self.star.isChecked())
        self.grid.viewport().update()
        self._fill_categories()
        self._filter()
        self.statusMessage.emit("Added to Favourites." if on else "Taken off Favourites.")
        return on

    def save_as_template(self, name: str, key: str | None = None) -> str:
        """Save a piece with the Settings form's values (the selected one) as one of My templates."""
        key = key or self._current
        piece = self._pieces[key]
        args = args_from(piece, self.form.values()) if key == self._current else dict(piece.args)
        ident = self.templates.save(name, piece.base or piece.key, piece.command, args)
        self.refresh()
        self.set_category(MINE)
        item = self._items.get(f"mine:{ident}")
        if item is not None:
            self.grid.setCurrentItem(item)
        self._show_message(f"Saved in My templates as '{self.templates.get(ident)['name']}'.")
        return ident

    def rename_template(self, key: str, name: str) -> None:
        self.templates.rename(key.split(":", 1)[1], name)
        self.refresh()

    def delete_template(self, key: str) -> None:
        self.templates.delete(key.split(":", 1)[1])
        self.refresh()

    def _ask_save(self) -> None:
        piece = self._pieces.get(self._current)
        if piece is None:
            return
        name, ok = QInputDialog.getText(self, "Save as My Template", "Name:", text=f"My {piece.name.lower()}")
        if ok and name.strip():
            try:
                self.save_as_template(name)
            except (ValueError, OSError) as error:
                self._show_message(str(error), error=True)

    def _context_menu(self, point) -> None:
        item = self.grid.itemAt(point)
        if item is None:
            return
        key = item.data(Qt.ItemDataRole.UserRole)
        self.grid.setCurrentItem(item)
        menu = QMenu(self)
        menu.addAction("Insert at Playhead", lambda: self.insert(key))
        menu.addAction("Take off Favourites" if key in self.favourites else "Add to Favourites",
                       lambda: self.toggle_favourite(key))
        menu.addAction("Save as My Template...", self._ask_save)
        if key.startswith("mine:"):
            menu.addSeparator()
            menu.addAction("Rename...", lambda: self._ask_rename(key))
            menu.addAction("Delete", lambda: self.delete_template(key))
        menu.exec(self.grid.viewport().mapToGlobal(point))

    def _ask_rename(self, key: str) -> None:
        piece = self._pieces[key]
        name, ok = QInputDialog.getText(self, "Rename Template", "New name:", text=piece.name)
        if ok and name.strip():
            try:
                self.rename_template(key, name)
            except (ValueError, OSError) as error:
                self._show_message(str(error), error=True)

    # ----- dragging onto the timeline
    def attach_timeline(self, timeline) -> None:
        """Pieces dragged from the grid can be dropped on the timeline: placed at the time under the mouse (a
        layout on the clip under it)."""
        import shiboken6
        self._timeline = timeline
        view = timeline.viewport()
        # The view's address only, no reference to it: a kept wrapper of the view made Python's exit crash after
        # the window closed (access violation, 17 Nov 2026).
        self._timeline_view = shiboken6.getCppPointer(view)[0]
        view.installEventFilter(self)

    def eventFilter(self, watched, event):  # noqa: N802 - Qt's name
        # Compared by address, never by asking the timeline: while a closed window is torn down the timeline can be
        # deleted before this panel, and the grid's own events still come here (a RuntimeError looped on 17 Nov).
        timeline = getattr(self, "_timeline", None)
        kind = event.type()
        if (timeline is not None and kind in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop)
                and _address(watched) == getattr(self, "_timeline_view", None)
                and event.mimeData().hasFormat(ANIM_MIME)):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            if kind == QEvent.Type.Drop:
                key = bytes(event.mimeData().data(ANIM_MIME)).decode("utf-8", "replace")
                point = event.position().toPoint()
                at_ms = timeline._time_for_x(point.x())
                clip = timeline._clip_at(point)
                self.insert(key, at_ms=at_ms, clip_id=clip.id if clip is not None else "")
            return True
        return QObject.eventFilter(self, watched, event)


def _address(widget) -> int | None:
    """The C++ address of a Qt object (None for anything else)."""
    import shiboken6
    try:
        return shiboken6.getCppPointer(widget)[0]
    except (TypeError, RuntimeError):
        return None


def _clip_ids(result) -> list[str]:
    """Every clip id a command's result names (clip_id, cutout_clip_id, background_clip_ids ...)."""
    found = []
    if isinstance(result, dict):
        for key, value in result.items():
            if key.endswith("clip_id") and isinstance(value, str) and value:
                found.append(value)
            elif key.endswith("clip_ids") and isinstance(value, list):
                found += [item for item in value if isinstance(item, str)]
    elif isinstance(result, str):
        found.append(result)
    return found


def card_html(card: dict) -> str:
    """The instruction card in plain words: a bold heading and its text for each part it has."""
    parts = []
    for key, heading in CARD_PARTS:
        value = card.get(key)
        if not value:
            continue
        if isinstance(value, dict):
            text = "<br>".join(f"{html.escape(KIND_WORDS.get(name, plain_name(name)))}: {html.escape(str(words))}"
                               for name, words in value.items())
        elif isinstance(value, (list, tuple)):
            text = "<br>".join(f"- {html.escape(str(item))}" for item in value)
        else:
            text = html.escape(str(value))
        parts.append(f"<p style='margin:0 0 6px 0'><b>{html.escape(heading)}</b><br>{text}</p>")
    return "".join(parts) or "<p>No card yet for this piece.</p>"


__all__ = ["ANIM_MIME", "AnimationTemplates", "AnimationsPanel", "Field", "Piece", "SettingsForm", "args_from",
           "card_html", "fields_for", "piece_plan", "pieces"]
