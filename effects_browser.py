"""The Effects & Presets panel (UI_GAP_LIST row 20; Premiere's Effects panel, After Effects' Effects & Presets).

A searchable tree of everything that can be put on a clip:

  Favourites      the items you starred (right-click: Add to Favourites); remembered in the data folder
  My presets      your saved effect presets (Picture and Motion > Presets > Save Effect Preset)
  Packages        effects from installed .cutroomfx packages (effect_packages.py) and Install Package...
  Video effects   every picture effect, by family (effects_panel.EFFECT_FAMILIES)
  Transitions     the transitions at a cut (transitions.KINDS) by group - Dissolves, Wipes, Slides, Shapes, Zoom and
                  blur (transitions.GROUPS) - and your saved transition templates
  Sound effects   the Sound panel's cleanup presets (Clean voice, Phone recording, Noisy room)

Double-click an item: it is put on EVERY selected clip as one undo step. Drag an item onto a clip on the timeline:
it is put on that clip (the timeline sends effectDropped). The panel never changes the project itself: it names an
item (applyRequested) and the window runs the commands ``commands_for`` returns - effect.add, effect.apply_preset,
transition.add, transition.apply_template or audio.processing - inside one command_layer.group.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile

from PySide6.QtCore import QMimeData, Qt, Signal
from PySide6.QtWidgets import QAbstractItemView, QLineEdit, QMenu, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

import ui_icons
from effects_panel import EFFECT_FAMILIES, EFFECT_NAMES
from transitions import TIPS as TRANSITION_TIPS  # What each transition looks like.
from ui_kit import SPACE, hint

# The drag's data: the item's key as UTF-8 (timeline_widget.EFFECT_MIME is the same text).
EFFECT_MIME = "application/x-cutroom-effect"
FAVOURITES_FILE = "effects_favourites.json"
DEFAULT_TRANSITION_MS = 1000  # As the Add Transition at Cut dialog starts (each kind's own: transitions.default_ms).
KEY_ROLE = Qt.ItemDataRole.UserRole

SECTIONS = (("favourites", "Favourites"), ("presets", "My presets"), ("packages", "Packages"),
            ("video", "Video effects"), ("transitions", "Transitions"), ("sound", "Sound effects"))
ACTION_ROLE = Qt.ItemDataRole.UserRole + 1  # An item that runs an action (Install Package...), not an effect.
INSTALL_PACKAGE = "install_package"
SECTION_TIPS = {
    "packages": "Effects and transitions from installed effect packages (.cutroomfx files: data only, no code). "
                "Each is a stack of Cutroom's own effects with named controls such as Strength.",
    "favourites": "The items you starred. Right-click any item and choose Add to Favourites.",
    "presets": "Effects you saved with their values and animation (Picture and Motion > Presets > Save Effect "
               "Preset).",
    "video": "Picture effects by family: change the size, colour, look or shape of a clip.",
    "transitions": "Ways to go from one clip to the next at a cut, and your saved transition templates.",
    "sound": "Clean-up settings for a voice: rumble, noise, clarity and even loudness. The Sound panel has the same "
             "presets.",
}
EFFECT_TIPS = {
    "crop": "Cuts away the edges of the picture: left, top, right and bottom.",
    "transform": "Moves, sizes, turns and fades the picture: position, scale, rotation and opacity.",
    "color": "Simple colour correction: brightness (exposure), warm or cool, contrast and saturation.",
    "fade": "Fades the picture in from black at the start and out at the end.",
    "mask": "Shows only a rectangle or an ellipse of the picture, with soft edges if you like.",
    "blur": "Softens the whole picture (Gaussian blur).",
    "lut": "Applies a colour look from a .cube LUT file, for example a camera's log-to-normal conversion.",
    "chroma_key": "Removes a green or blue background so the clips below show through.",
    "luma_key": "Removes the dark or the bright parts of the picture.",
    "color_wheels": "Colour grading in three ranges: shadows (lift), midtones (gamma) and highlights (gain).",
    "curves": "Brightness curves and ready looks for the picture's tones.",
    "hsl_secondary": "Changes one colour range only, for example makes the sky bluer or the skin warmer.",
    "sharpen": "Makes edges crisper.",
    "vignette": "Darkens the corners to draw the eye to the middle.",
    "grain": "Adds film grain for a filmic texture.",
    "glow": "Makes the bright parts glow softly.",
    "drop_shadow": "Puts a shadow behind the clip, useful for logos, titles and picture-in-picture.",
    "shake": "Shakes the picture like a hand-held camera.",
    "pixelate": "Turns the picture into big squares (mosaic), for example to hide a face with a mask.",
    "lens": "Bends the picture like a wide-angle lens (barrel) or the opposite (pincushion).",
    "denoise": "Reduces the grain and noise of a dark or high-ISO recording.",
    "flip": "Mirrors the picture left to right, or flips it top to bottom.",
    "white_balance": "Fixes a colour cast: pick something that should be white or grey.",
    "spotlight": "Darkens everything around a spot you choose.",
    "stylize": "Strong looks: invert, sepia, posterize or edges.",
    "corner_pin": "Pins the picture's four corners anywhere, to put it on a screen or a sign (perspective).",
    "subject": "Finds the person and separates them from the background (blur, dim or remove the background). "
               "Opens Isolate Subject, which makes the person mask first.",
    "transform_3d": "Turns the picture in depth: tilt, turn, roll and distance.",
    "draw_on": "A line, arrow, shape or title draws itself in over time: keyframe Drawn from 0 to 1 (Picture and "
               "Motion > Draw On fits the box and keys it with a motion preset).",
    "remove_logo": "Fills a rectangle from the pixels around it, so a still station logo or watermark disappears.",
    "blur_object": "Blurs only what the clip's mask covers, for example a face or a number plate.",
    "recolour_object": "Changes the colour of only what the clip's mask covers.",
}
TRANSITION_NOTE = (" Added at the cut nearest the playhead of each selected clip, with its usual length, centred on "
                   "the cut. Change it in Clip > Add Transition at Cut (Ctrl+D).")


class Favourites:
    """The keys you starred, kept in a small JSON file in the data folder. A damaged file starts empty."""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = Path(path)
        self._keys = self._load()

    def _load(self) -> list[str]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        keys = data.get("favourites") if isinstance(data, dict) else None
        if not isinstance(keys, list):
            return []
        return list(dict.fromkeys(key for key in keys if isinstance(key, str) and ":" in key and len(key) < 300))

    def keys(self) -> list[str]:
        return list(self._keys)

    def __contains__(self, key: str) -> bool:
        return key in self._keys

    def add(self, key: str) -> None:
        if key not in self._keys:
            self._keys.append(key)
            self._save()

    def remove(self, key: str) -> None:
        if key in self._keys:
            self._keys.remove(key)
            self._save()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps({"favourites": self._keys}, ensure_ascii=False, indent=2) + "\n"
        descriptor, name = tempfile.mkstemp(prefix=f".{self.path.name}.", suffix=".tmp", dir=self.path.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(text)
            os.replace(name, self.path)
        finally:
            if os.path.exists(name):
                os.unlink(name)


def package_entries(packages=()) -> list:
    """The Packages section: (key "package:<package id>/<effect id>", name, tooltip) for every installed package
    effect (``packages`` are effect_packages.validate_package records)."""
    entries = []
    for package in packages:
        credit = ", ".join(part for part in (package.get("author"), package.get("licence")) if part)
        for entry in package["effects"]:
            controls = ", ".join(control["name"] for control in entry["controls"])
            tip = " ".join(part for part in (
                entry.get("description") or f"A {entry['type']} from the package {package['name']}.",
                f"Controls: {controls}." if controls else "", f"By {credit}." if credit else "") if part)
            entries.append((f"package:{package['id']}/{entry['id']}", entry["name"], tip))
    return entries


def catalogue(presets=(), packages=()) -> dict[str, list]:
    """{section: entries}. An entry is (key, name, tooltip), or (family name, [entries]) for a family of video
    effects. ``presets`` are preset_store.Preset records (other kinds than effect and transition are left out);
    ``packages`` the installed effect packages."""
    from sound_panel import PRESET_TIPS, PRESETS as SOUND_PRESETS
    from transitions import GROUPS, KIND_GROUPS, KINDS
    families = []
    listed = set()
    for family, kinds in EFFECT_FAMILIES.items():
        entries = [(f"effect:{kind}", EFFECT_NAMES[kind], EFFECT_TIPS.get(kind, "")) for kind in kinds
                   if kind in EFFECT_NAMES]
        listed.update(kinds)
        families.append((family, entries))
    others = [(f"effect:{kind}", name, EFFECT_TIPS.get(kind, "")) for kind, name in EFFECT_NAMES.items()
              if kind not in listed]
    if others:  # An effect a family forgot still shows, as in the Add box.
        families.append(("Other", others))
    my_presets = [(f"preset:{preset.id}", preset.name,
                   f"Your saved {EFFECT_NAMES.get(preset.payload.get('kind'), 'effect')} with its values and "
                   "animation.")
                  for preset in presets if preset.kind == "effect"]
    transitions = [(group, [(f"transition:{kind}", name, TRANSITION_TIPS.get(kind, "") + TRANSITION_NOTE)
                            for kind, name in KINDS.items() if KIND_GROUPS[kind] == group]) for group in GROUPS]
    transitions += [(f"template:{preset.id}", preset.name,
                     "Your saved transition template: fades the selected clip in or out (or dissolves it into the "
                     "clip beneath) with its saved length and easing.")
                    for preset in presets if preset.kind == "transition"]
    sounds = [(f"sound:{name}", name, PRESET_TIPS.get(name, "")) for name in SOUND_PRESETS]
    return {"presets": my_presets, "packages": package_entries(packages), "video": families,
            "transitions": transitions, "sound": sounds}


def flat_entries(catalogue_: dict[str, list]) -> dict[str, tuple[str, str]]:
    """{key: (name, tooltip)} of every item of a catalogue."""
    found = {}
    for entries in catalogue_.values():
        for entry in entries:
            if isinstance(entry[1], list):
                found.update({key: (name, tip) for key, name, tip in entry[1]})
            else:
                found[entry[0]] = (entry[1], entry[2])
    return found


def commands_for(project, key: str, clip_ids, *, presets=(), playhead_ms: int | None = None,
                 packages=()) -> tuple[str, list]:
    """(undo label, [(command id, args)]) that put the item ``key`` on the clips ``clip_ids``. Clips it does not
    suit are left out (a picture effect skips sound clips, a sound preset skips clips without sound); a ValueError
    in plain words when no clip suits it or the item is gone."""
    kind, _, name = key.partition(":")
    by_id = {clip.id: clip for clip in project.clips}
    clips = [by_id[clip_id] for clip_id in dict.fromkeys(clip_ids) if clip_id in by_id and not by_id[clip_id].is_group]
    if not clips:
        raise ValueError("Select one or more clips on the timeline first, then double-click the item (or drag it "
                         "onto a clip).")
    video = [clip for clip in clips if project.track(clip.track_id).kind == "Video"]
    if kind == "package":
        if not video:
            raise ValueError("A package effect works on pictures: select a clip on a video track.")
        names = {entry[0]: entry[1] for entry in package_entries(packages)}
        label = names.get(key, "package effect")
        return f"Apply {label}", [("effect.apply_package", {"clip_id": clip.id, "package_effect": name})
                                  for clip in video]
    if kind == "effect":
        if name not in EFFECT_NAMES:
            raise ValueError("That effect is not known to this version of Cutroom.")
        if not video:
            raise ValueError(f"{EFFECT_NAMES[name]} is a picture effect: select a clip on a video track.")
        return f"Add {EFFECT_NAMES[name]}", [("effect.add", {"clip_id": clip.id, "kind": name}) for clip in video]
    if kind in ("preset", "template"):
        wanted = "effect" if kind == "preset" else "transition"
        preset = next((p for p in presets if p.id == name and p.kind == wanted), None)
        if preset is None:
            raise ValueError("That preset is no longer in the preset library.")
        if not video:
            raise ValueError(f"'{preset.name}' works on pictures: select a clip on a video track.")
        if kind == "template":
            return (f"Apply {preset.name}",
                    [("transition.apply_template", {"clip_id": clip.id, "payload": preset.payload})
                     for clip in video])
        payload = preset.payload
        return (f"Apply {preset.name}",
                [("effect.apply_preset", {"clip_id": clip.id, "kind": payload.get("kind"),
                                          "params": payload.get("params", {}),
                                          "keyframes": payload.get("keyframes", {})}) for clip in video])
    if kind == "transition":
        from transitions import KINDS, adjacent_pair, default_ms
        if name not in KINDS:
            raise ValueError("That transition is not known to this version of Cutroom.")
        pairs = {}
        for clip in video:
            try:
                outgoing, incoming = adjacent_pair(project, clip.id, playhead_ms)
            except ValueError:
                continue
            pairs[(outgoing.id, incoming.id)] = None
        if not pairs:
            raise ValueError("A transition goes at a cut: select a clip that directly touches another clip on the "
                             "same video track.")
        return (f"Add {KINDS[name]}",
                [("transition.add", {"outgoing_id": outgoing_id, "incoming_id": incoming_id, "kind": name,
                                     "duration_ms": default_ms(name), "alignment": "center"})
                 for outgoing_id, incoming_id in pairs])
    if kind == "sound":
        from audio_cleanup import LIMITS
        from sound_panel import PRESETS as SOUND_PRESETS, SHOWN, sounding
        if name not in SOUND_PRESETS:
            raise ValueError("That sound preset is not known to this version of Cutroom.")
        audible = [clip for clip in clips if sounding(project, clip)]
        if not audible:
            raise ValueError(f"{name} cleans up sound: select a clip that plays sound.")
        commands = []
        for clip in audible:
            # As the Sound panel's preset buttons: the preset replaces the values it shows (a treble cut is its
            # De-ess) and keeps the others (the measured noise level, the gate, bass, a treble boost).
            before = {k: v for k, v in clip.audio_processing.items() if v != LIMITS[k][0]}
            values = {k: v for k, v in before.items() if k not in SHOWN and not (k == "high_db" and v < 0)}
            values.update(SOUND_PRESETS[name])
            if values != before:
                commands.append(("audio.processing", {"clip_id": clip.id, "values": values}))
        if not commands:
            raise ValueError(f"The selected clips already use {name}.")
        return name, commands
    raise ValueError("That item is not known to this version of Cutroom.")


class _Tree(QTreeWidget):
    """The tree; an item dragged out carries its key as EFFECT_MIME."""

    def mimeTypes(self):  # noqa: N802 - Qt's name
        return [EFFECT_MIME]

    def mimeData(self, items):  # noqa: N802 - Qt's name
        keys = [item.data(0, KEY_ROLE) for item in items if item.data(0, KEY_ROLE)]
        if not keys:
            return None
        data = QMimeData()
        data.setData(EFFECT_MIME, keys[0].encode("utf-8"))
        data.setText(items[0].text(0))
        return data


class EffectsBrowser(QWidget):
    """Search box, the tree and one line of help. ``applyRequested(key)``: put the item on every selected clip."""

    applyRequested = Signal(str)
    installRequested = Signal()  # Packages > Install Package...: the window asks for a .cutroomfx file.

    def __init__(self, favourites: Favourites, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.favourites = favourites
        self._presets, self._packages = (), ()
        self._catalogue = catalogue()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE[1], SPACE[1], SPACE[1], SPACE[1])
        layout.setSpacing(SPACE[0])
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search effects, presets, transitions, sounds")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(ui_icons.icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.search.setToolTip("Type part of a name or of what it does, for example blur, key, warm or noise.")
        self.search.textChanged.connect(self._filter)
        layout.addWidget(self.search)
        self.tree = _Tree()
        self.tree.setHeaderHidden(True)
        self.tree.setDragEnabled(True)
        self.tree.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.itemDoubleClicked.connect(self._double_clicked)
        layout.addWidget(self.tree, 1)
        layout.addWidget(hint("Double-click to put it on every selected clip (one undo step), or drag it onto a "
                              "clip on the timeline. Right-click to add it to your favourites."))
        self._rebuild()

    # ----- filling
    def set_presets(self, presets) -> None:
        self._presets = tuple(presets)
        self._catalogue = catalogue(self._presets, self._packages)
        self._rebuild()

    def set_packages(self, packages) -> None:
        """The installed effect packages (effect_packages.PackageStore.packages())."""
        self._packages = tuple(packages)
        self._catalogue = catalogue(self._presets, self._packages)
        self._rebuild()

    def _section_icon(self, section: str):
        return {"favourites": ui_icons.icon("star"), "presets": ui_icons.icon("bookmark"),
                "packages": ui_icons.icon("layers"),
                "video": ui_icons.icon("film"), "transitions": ui_icons.icon("blend"),
                "sound": ui_icons.icon("audio-lines")}[section]

    def _item(self, parent, key: str, name: str, tip: str) -> QTreeWidgetItem:
        item = QTreeWidgetItem(parent, [name])
        item.setData(0, KEY_ROLE, key)
        item.setToolTip(0, tip)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsDragEnabled)
        if key in self.favourites:
            item.setIcon(0, ui_icons.icon("star", "playhead"))
        return item

    def _group(self, parent, name: str, tip: str) -> QTreeWidgetItem:
        group = QTreeWidgetItem(parent, [name])
        group.setToolTip(0, tip)
        group.setFlags(Qt.ItemFlag.ItemIsEnabled)
        return group

    def _rebuild(self) -> None:
        self.tree.clear()
        everything = flat_entries(self._catalogue)
        self.sections = {}
        for section, title in SECTIONS:
            group = self._group(self.tree, title, SECTION_TIPS[section])
            group.setIcon(0, self._section_icon(section))
            self.sections[section] = group
            if section == "favourites":
                for key in self.favourites.keys():
                    if key in everything:
                        self._item(group, key, *everything[key])
                if not group.childCount():
                    empty = QTreeWidgetItem(group, ["Right-click an item: Add to Favourites"])
                    empty.setFlags(Qt.ItemFlag.NoItemFlags)
                continue
            for entry in self._catalogue.get(section, []):
                if isinstance(entry[1], list):
                    kind = "transitions" if section == "transitions" else "effects"
                    family = self._group(group, entry[0], f"{entry[0]} {kind}.")
                    for key, name, tip in entry[1]:
                        self._item(family, key, name, tip)
                else:
                    self._item(group, *entry)
            if section == "presets" and not group.childCount():
                empty = QTreeWidgetItem(group, ["None yet: Picture and Motion > Presets > Save Effect Preset"])
                empty.setFlags(Qt.ItemFlag.NoItemFlags)
            if section == "packages":
                install = QTreeWidgetItem(group, ["Install Package..."])
                install.setData(0, ACTION_ROLE, INSTALL_PACKAGE)
                install.setIcon(0, ui_icons.icon("import"))
                install.setToolTip(0, "Add a .cutroomfx effect package. It holds data only (no code) and is checked "
                                      "before it is installed.")
                install.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        self.tree.expandAll()
        self._filter(self.search.text())

    # ----- finding
    def items(self) -> list[QTreeWidgetItem]:
        """Every item with a key (a favourite counts once per place it shows)."""
        found = []

        def walk(item):
            for index in range(item.childCount()):
                child = item.child(index)
                if child.data(0, KEY_ROLE):
                    found.append(child)
                walk(child)
        walk(self.tree.invisibleRootItem())
        return found

    def item(self, key: str, section: str | None = None) -> QTreeWidgetItem | None:
        for found in self.items():
            if found.data(0, KEY_ROLE) == key and (section is None or self._section_of(found) == section):
                return found
        return None

    def _section_of(self, item: QTreeWidgetItem) -> str:
        while item.parent() is not None:
            item = item.parent()
        return next(section for section, group in self.sections.items() if group is item)

    def visible_keys(self) -> list[str]:
        return [item.data(0, KEY_ROLE) for item in self.items() if not self._hidden(item)]

    @staticmethod
    def _hidden(item: QTreeWidgetItem) -> bool:
        while item is not None:
            if item.isHidden():
                return True
            item = item.parent()
        return False

    def _filter(self, text: str) -> None:
        words = text.strip().lower().split()

        def show(item) -> bool:
            """Shows ``item`` when it (or a child) matches the words; says whether it shows. A section or a family
            shows while one of its items does; the "none yet" lines show only without a search."""
            if item.data(0, KEY_ROLE):
                keep = all(word in (item.text(0) + " " + item.toolTip(0)).lower() for word in words)
            else:
                shown = [show(item.child(index)) for index in range(item.childCount())]
                keep = any(shown) or not words
            item.setHidden(not keep)
            return keep
        for index in range(self.tree.topLevelItemCount()):
            show(self.tree.topLevelItem(index))
        if words:
            self.tree.expandAll()

    # ----- using
    def _double_clicked(self, item: QTreeWidgetItem, _column: int = 0) -> None:
        key = item.data(0, KEY_ROLE)
        if key:
            self.applyRequested.emit(key)
        elif item.data(0, ACTION_ROLE) == INSTALL_PACKAGE:
            self.installRequested.emit()

    def favourite_actions(self, key: str) -> list[str]:
        """The right-click menu's entries for ``key``."""
        return ["Remove from Favourites"] if key in self.favourites else ["Add to Favourites"]

    def set_favourite(self, key: str, on: bool) -> None:
        if on:
            self.favourites.add(key)
        else:
            self.favourites.remove(key)
        self._rebuild()

    def _context_menu(self, point) -> None:
        item = self.tree.itemAt(point)
        key = item.data(0, KEY_ROLE) if item is not None else None
        if not key:
            return
        menu = QMenu(self)
        apply = menu.addAction("Apply to Selected Clips")
        apply.triggered.connect(lambda: self.applyRequested.emit(key))
        menu.addSeparator()
        on = key not in self.favourites
        star = menu.addAction(self.favourite_actions(key)[0])
        star.setIcon(ui_icons.icon("star"))
        star.triggered.connect(lambda: self.set_favourite(key, on))
        menu.exec(self.tree.viewport().mapToGlobal(point))


__all__ = ["EFFECT_MIME", "EFFECT_TIPS", "FAVOURITES_FILE", "EffectsBrowser", "Favourites", "catalogue",
           "commands_for", "flat_entries", "package_entries"]
