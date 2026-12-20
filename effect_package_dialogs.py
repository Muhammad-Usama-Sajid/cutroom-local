"""The window's dialogs for effect packages, links and expressions (effect_packages.py, expressions.py).

Each dialog only collects values; the window runs the matching command (effect.install_package, effect.link_parameter,
effect.bake_expression) or writes the package file the owner chose. The pure helpers (link_command, numeric_values)
are what the tests drive.
"""

from __future__ import annotations

from pathlib import Path
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QLineEdit, QListWidget,
    QListWidgetItem, QSpinBox, QVBoxLayout,
)

from effects import EFFECT_SPECS
from effect_packages import EXTENSION, package_from_effects, write_package
from ui_kit import hint

MODES = (("expression", "An expression only"), ("effect", "Follow another effect's value"),
         ("audio", "Follow a clip's sound level (0 to 1)"))


def _label(name: str) -> str:
    from effects_panel import PARAM_NAMES
    return PARAM_NAMES.get(name, name)


def numeric_values(effects) -> list[tuple[int, str, str]]:
    """(layer, parameter, label) of every number value that can become a named control: not animated."""
    from effects_panel import EFFECT_NAMES
    found = []
    for index, effect in enumerate(effects):
        for name in EFFECT_SPECS[effect.kind]["ranges"]:
            if name in effect.keyframes or name == "end_ms":
                continue
            found.append((index, name, f"{EFFECT_NAMES.get(effect.kind, effect.kind)}: {_label(name)}"))
    return found


def link_command(clip_id: str, effect_id: str, parameter: str, mode: str, expression: str, *,
                 source_clip_id: str = "", source_effect_id: str = "", source_parameter: str = "",
                 scale: float = 1.0, offset: float = 0.0, delay_frames: int = 0, remove: bool = False):
    """(command id, args) the Link / Expression dialog's answer runs."""
    if remove:
        return "effect.bake_expression", {"clip_id": clip_id, "effect_id": effect_id, "parameter": parameter,
                                          "remove": True}
    if mode == "expression":
        return "effect.bake_expression", {"clip_id": clip_id, "effect_id": effect_id, "parameter": parameter,
                                          "expression": expression.strip()}
    args = {"clip_id": clip_id, "effect_id": effect_id, "parameter": parameter, "source_clip_id": source_clip_id,
            "source": mode, "scale": float(scale), "offset": float(offset), "delay_frames": int(delay_frames),
            "expression": expression.strip() or "v"}
    if mode == "effect":
        args.update(source_effect_id=source_effect_id, source_parameter=source_parameter)
    return "effect.link_parameter", args


class LinkExpressionDialog(QDialog):
    """Link / Expression for one animatable value of the selected effect."""

    def __init__(self, project, clip, effect, parameter: str, parent=None) -> None:
        super().__init__(parent)
        self.project, self.clip, self.effect, self.parameter = project, clip, effect, parameter
        self.setWindowTitle(f"Link or Expression: {_label(parameter)}")
        stored = ((effect.rig or {}).get("expressions") or {}).get(parameter) or {}
        link = stored.get("link") or {}
        form = QFormLayout(self)
        form.addRow(hint("The result is baked into ordinary keyframes on the frame grid. Names: t (seconds), "
                         "f (frame), v (the linked value) and the package's controls. Functions: min, max, clamp, "
                         "sin, cos, abs, floor."))
        self.mode = QComboBox()
        for key, text in MODES:
            self.mode.addItem(text, key)
        self.mode.setCurrentIndex(max(0, self.mode.findData(link.get("source", "expression"))))
        form.addRow("Value comes from", self.mode)
        self.expression = QLineEdit(stored.get("expression", "v" if link else ""))
        self.expression.setPlaceholderText("For example: v * 2 + 0.1, or 50 + 20 * sin(t * 3)")
        form.addRow("Expression", self.expression)
        self.source_clip = QComboBox()
        for other in project.clips:
            if not other.is_group:
                try:
                    title = project.source(other.source_id).name
                except ValueError:
                    title = other.id[:8]
                self.source_clip.addItem(f"{title} at {other.start_ms / 1000:.2f} s ({other.track_id})", other.id)
        self.source_clip.setCurrentIndex(max(0, self.source_clip.findData(link.get("clip_id", clip.id))))
        form.addRow("Clip to follow", self.source_clip)
        self.source_value = QComboBox()
        form.addRow("Value to follow", self.source_value)
        self.source_clip.currentIndexChanged.connect(self._fill_values)
        self._fill_values()
        if link.get("source") == "effect":
            self.source_value.setCurrentIndex(max(0, self.source_value.findData(
                f"{link.get('effect_id')}|{link.get('parameter')}")))
        self.scale = QDoubleSpinBox()
        self.scale.setRange(-1e6, 1e6)
        self.scale.setDecimals(4)
        self.scale.setValue(link.get("scale", 1.0))
        form.addRow("Times (k)", self.scale)
        self.offset = QDoubleSpinBox()
        self.offset.setRange(-1e6, 1e6)
        self.offset.setDecimals(4)
        self.offset.setValue(link.get("offset", 0.0))
        form.addRow("Plus (c)", self.offset)
        self.delay = QSpinBox()
        self.delay.setRange(-100000, 100000)
        self.delay.setValue(link.get("delay_frames", 0))
        self.delay.setSuffix(" frames")
        form.addRow("Delay", self.delay)
        self.remove = QCheckBox("Forget the link / expression (keep the keyframes)")
        self.remove.setEnabled(bool(stored))
        form.addRow("", self.remove)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Bake")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _fill_values(self) -> None:
        from effects_panel import EFFECT_NAMES
        self.source_value.clear()
        clip_id = self.source_clip.currentData()
        other = next((item for item in self.project.clips if item.id == clip_id), None)
        for effect in (other.effects if other else []):
            for name in EFFECT_SPECS[effect.kind]["ranges"]:
                if effect.id == self.effect.id and name == self.parameter:
                    continue
                self.source_value.addItem(f"{EFFECT_NAMES.get(effect.kind, effect.kind)}: {_label(name)}",
                                          f"{effect.id}|{name}")  # "effect id|parameter".

    def command(self):
        source = (self.source_value.currentData() or "|").split("|", 1)
        return link_command(self.clip.id, self.effect.id, self.parameter, self.mode.currentData(),
                            self.expression.text(), source_clip_id=self.source_clip.currentData() or "",
                            source_effect_id=source[0], source_parameter=source[1], scale=self.scale.value(),
                            offset=self.offset.value(), delay_frames=self.delay.value(),
                            remove=self.remove.isChecked())


class SavePackageDialog(QDialog):
    """Save as Effect Package...: the clip's effects with a name, credits and the values that become controls."""

    def __init__(self, clip, parent=None) -> None:
        super().__init__(parent)
        self.clip = clip
        self.setWindowTitle("Save as Effect Package")
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit("My effect")
        self.author = QLineEdit()
        self.licence = QLineEdit("CC-BY-4.0")
        self.version = QLineEdit("1.0")
        for label, widget in (("Name", self.name), ("Author", self.author), ("Licence", self.licence),
                              ("Version", self.version)):
            form.addRow(label, widget)
        layout.addLayout(form)
        layout.addWidget(hint("Tick the values that should become named controls (sliders people can change)."))
        self.values = QListWidget()
        effects = [effect for effect in clip.effects if effect.enabled]
        for layer, parameter, text in numeric_values(effects):
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, (layer, parameter, _label(parameter)))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.values.addItem(item)
        layout.addWidget(self.values, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Save...")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def package(self) -> dict:
        effects = [effect for effect in self.clip.effects if effect.enabled]
        controls, names = [], set()
        for row in range(self.values.count()):
            item = self.values.item(row)
            if item.checkState() == Qt.CheckState.Checked:
                layer, parameter, label = item.data(Qt.ItemDataRole.UserRole)
                name = label if label not in names else f"{label} {layer + 1}"
                names.add(name)
                controls.append({"layer": layer, "param": parameter, "name": name[:40]})
        name = self.name.text().strip() or "My effect"
        ident = re.sub(r"[^a-z0-9._-]+", "-", name.lower()).strip("-.")[:40] or "effect"
        return package_from_effects(effects, duration_ms=self.clip.duration_ms, offset_ms=self.clip.effect_offset_ms,
                                    package_id=f"my.{ident}" if len(ident) < 3 else ident, name=name,
                                    effect_id=re.sub(r"[^a-z0-9_-]+", "-", ident)[:64] or "effect",
                                    author=self.author.text().strip(), licence=self.licence.text().strip(),
                                    version=self.version.text().strip() or "1.0", controls=controls)


def save_package(data: dict, path) -> Path:
    path = Path(path)
    if path.suffix.lower() != EXTENSION:
        path = path.with_suffix(EXTENSION)
    return write_package(data, path)


__all__ = ["LinkExpressionDialog", "MODES", "SavePackageDialog", "link_command", "numeric_values", "save_package"]
