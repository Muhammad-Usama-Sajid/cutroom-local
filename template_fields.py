"""Exposed template fields: fill in a motion title without opening its layers.

A motion-title payload embeds an editable project. Its top-level layers are
offered as simple fields: each text layer's text and colour, each shape's
colour, each image layer (a logo) as a replaceable file, and the total
duration. Applying values returns a NEW payload (the library template is
never changed); the result is still an ordinary editable composition.

Duration: layers that reach the end are extended or shortened; keyframes in
the first half of a layer stay put (intro) and those in the second half move
with the end (outro), so in/out animations keep their timing.
"""

from __future__ import annotations

from copy import deepcopy
import re

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QColorDialog, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)

from composition_data import checked_project

HEX = re.compile(r"#[0-9a-fA-F]{6}")
MIN_DURATION_MS, MAX_DURATION_MS = 100, 10 * 60 * 1000


def _label(project, source):
    return source.name or "Layer"


def exposed_fields(payload) -> list[dict]:
    """[{key, kind: text|color|logo|duration, label, value}] in layer order."""
    child = checked_project(payload["project"])
    order = {track.id: index for index, track in enumerate(child.tracks)}
    # Deterministic: bottom layer first, then by start (clip ids are random).
    used = [clip.source_id for clip in sorted(child.clips, key=lambda c: (order[c.track_id], c.start_ms))
            if not clip.is_group]
    fields, seen = [], set()
    for source_id in used:
        if source_id in seen:
            continue
        seen.add(source_id)
        source = child.source(source_id)
        label = _label(child, source)
        if source.media_type == "Graphic" and source.graphic is not None:
            if source.graphic.kind == "text":
                fields.append({"key": f"text:{source.id}", "kind": "text", "label": f"Text - {label}",
                               "value": source.graphic.text})
                fields.append({"key": f"color:{source.id}", "kind": "color", "label": f"Text colour - {label}",
                               "value": source.graphic.color})
            elif source.graphic.kind in ("rectangle", "ellipse", "path") and source.graphic.fill_enabled:
                fields.append({"key": f"color:{source.id}", "kind": "color", "label": f"Colour - {label}",
                               "value": source.graphic.color})
        elif source.media_type == "Image":
            fields.append({"key": f"logo:{source.id}", "kind": "logo", "label": f"Logo / image - {label}",
                           "value": source.path})
    fields.append({"key": "duration", "kind": "duration", "label": "Duration (ms)", "value": child.duration_ms})
    intro = intro_length(child)
    if intro:
        fields.append({"key": "animation", "kind": "duration", "label": "In / out animation (ms)", "value": intro})
    return fields


def _local_keys(clip):
    for effect in clip.effects:
        for keys in effect.keyframes.values():
            for key in keys:
                yield key


def intro_length(child) -> int:
    """The template's in-animation length: the latest keyframe in any layer's first half."""
    longest = 0
    for clip in child.clips:
        for key in _local_keys(clip):
            local = key.time_ms - clip.effect_offset_ms
            if 0 < local <= clip.duration_ms / 2:
                longest = max(longest, local)
    return longest


def _scale_animation(child, factor: float) -> None:
    """First-half keys scale from each layer's start, second-half keys from its end."""
    for clip in child.clips:
        half = clip.duration_ms / 2
        for effect in clip.effects:
            for keys in effect.keyframes.values():
                for key in keys:
                    local = key.time_ms - clip.effect_offset_ms
                    if local <= half:
                        local = round(local * factor)
                    else:
                        local = clip.duration_ms - round((clip.duration_ms - local) * factor)
                    key.time_ms = local + clip.effect_offset_ms
                times = [key.time_ms - clip.effect_offset_ms for key in keys]
                if (times != sorted(times) or len(set(times)) != len(times)
                        or (times and (times[0] < 0 or times[-1] > clip.duration_ms))):
                    raise ValueError("That in/out animation is too long for the template's duration.")


def _retime(clip, old_end: int, new_end: int) -> None:
    """Extend/shorten a layer ending at the composition end; outro keys follow the end."""
    delta = new_end - old_end
    old_duration = clip.duration_ms
    clip.duration_ms += delta
    if clip.duration_ms < 1:
        raise ValueError("The duration is shorter than a layer that starts later in this template.")
    half = old_duration / 2
    for effect in clip.effects:
        for keys in effect.keyframes.values():
            for key in keys:
                if key.time_ms - clip.effect_offset_ms > half:
                    key.time_ms += delta
            times = [key.time_ms for key in keys]
            if times != sorted(times) or len(set(times)) != len(times) or (times and times[0] < 0):
                raise ValueError("This duration is too short for the template's in/out animation.")
        if effect.kind == "fade" and effect.params.get("end_ms"):
            effect.params["end_ms"] = clip.duration_ms
    if clip.volume_keys:
        for key in clip.volume_keys:
            if key[0] - clip.effect_offset_ms > half:
                key[0] += delta
        if [k[0] for k in clip.volume_keys] != sorted(k[0] for k in clip.volume_keys):
            raise ValueError("This duration is too short for the template's volume animation.")


def apply_fields(payload, values: dict, *, probe_image=None) -> dict:
    """Return a new payload with ``values`` ({field key: value}) applied.

    ``probe_image(path) -> Source`` reads a replacement logo (the caller's media
    probe); logos keep their layer, position and effects."""
    child = checked_project(deepcopy(payload["project"]))
    known = {field["key"]: field for field in exposed_fields(payload)}
    for key, value in values.items():
        if key not in known:
            raise ValueError(f"Unknown template field: {key}")
        kind = known[key]["kind"]
        if kind == "duration":
            continue  # Duration and in/out animation length are applied after the layers.
        source = child.source(key.split(":", 1)[1])
        if kind == "text":
            if not isinstance(value, str) or not value.strip() or len(value) > 10_000:
                raise ValueError("Template text must not be empty.")
            source.graphic.text = value
            source.name = value.splitlines()[0][:80]
        elif kind == "color":
            if not isinstance(value, str) or not HEX.fullmatch(value.strip()):
                raise ValueError("Colours are #RRGGBB.")
            source.graphic.color = value.strip()
        elif kind == "logo":
            if value == source.path:
                continue
            if probe_image is None:
                raise ValueError("Replacing a logo needs the media probe.")
            replacement = probe_image(value)
            if replacement.media_type != "Image":
                raise ValueError("Choose an image file for the logo.")
            source.path, source.name = replacement.path, replacement.name
            source.width, source.height = replacement.width, replacement.height
    if "duration" in values:
        duration = values["duration"]
        if type(duration) is not int or not MIN_DURATION_MS <= duration <= MAX_DURATION_MS:
            raise ValueError("Template duration must be 0.1 s to 10 minutes.")
        old_end = child.duration_ms
        if duration != old_end:
            for clip in child.clips:
                if clip.end_ms >= old_end:
                    _retime(clip, old_end, duration)
                    source = child.source(clip.source_id)
                    if source.is_still:
                        source.duration_ms = max(source.duration_ms, clip.duration_ms)
    if "animation" in values:
        length = values["animation"]
        current = intro_length(child)
        if type(length) is not int or not 1 <= length <= MAX_DURATION_MS:
            raise ValueError("The in/out animation length must be a positive number of milliseconds.")
        if current and length != current:
            _scale_animation(child, length / current)
    child.validate()
    return {"project": child.to_dict()}


class TemplateFieldsDialog(QDialog):
    """Fill in a motion title: its texts, colours, logos and duration."""

    def __init__(self, payload, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Fill In Template")
        self.fields = exposed_fields(payload)
        self.editors = {}
        outer = QVBoxLayout(self)
        outer.addWidget(QLabel("Change what you need; everything stays editable on the timeline afterwards."))
        form = QFormLayout()
        outer.addLayout(form)
        for field in self.fields:
            kind, value = field["kind"], field["value"]
            if kind == "text":
                editor = QPlainTextEdit(value)
                editor.setMaximumHeight(64)
                form.addRow(field["label"], editor)
            elif kind == "duration":
                editor = QDoubleSpinBox()
                editor.setRange(MIN_DURATION_MS / 1000, MAX_DURATION_MS / 1000)
                editor.setDecimals(2)
                editor.setSuffix(" s")
                editor.setValue(value / 1000)
                form.addRow(field["label"].replace(" (ms)", ""), editor)
            else:
                row = QWidget()
                layout = QHBoxLayout(row)
                layout.setContentsMargins(0, 0, 0, 0)
                editor = QLineEdit(value)
                button = QPushButton("Pick..." if kind == "color" else "Browse...")
                if kind == "color":
                    button.clicked.connect(lambda _=False, e=editor: self._pick_color(e))
                else:
                    editor.setReadOnly(True)
                    button.clicked.connect(lambda _=False, e=editor: self._pick_image(e))
                layout.addWidget(editor, 1)
                layout.addWidget(button)
                form.addRow(field["label"], row)
            editor.setAccessibleName(field["label"])
            self.editors[field["key"]] = editor
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

    def _pick_color(self, editor):
        color = QColorDialog.getColor(QColor(editor.text()), self, "Template colour",
                                      QColorDialog.ColorDialogOption.DontUseNativeDialog)
        if color.isValid():
            editor.setText(color.name())

    def _pick_image(self, editor):
        path, _filter = QFileDialog.getOpenFileName(self, "Choose logo / image", "",
                                                    "Images (*.png *.jpg *.jpeg *.bmp *.webp)",
                                                    options=QFileDialog.Option.DontUseNativeDialog)
        if path:
            editor.setText(path)

    def values(self) -> dict:
        """Only the fields the user changed."""
        changed = {}
        for field in self.fields:
            editor = self.editors[field["key"]]
            if field["kind"] == "text":
                value = editor.toPlainText()
            elif field["kind"] == "duration":
                value = round(editor.value() * 1000)
            else:
                value = editor.text().strip()
            if value != field["value"]:
                changed[field["key"]] = value
        return changed
