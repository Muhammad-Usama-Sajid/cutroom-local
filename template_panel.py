"""The "Template" section of Picture and Motion for a template instance (template_format, version 2).

TemplateValuesWidget shows one control per parameter of the instance's template, the right one for its kind - a
text box, a colour swatch button, a picture chooser, a number spin, a choice list, a toggle, a font box, a duration
spin, repeater rows with add / remove - with the parameter's own label and help, grouped by what the parameters are
(words, choices, colours, pictures, font and size, timing, items; a parameter's own "section" wins). It emits
valuesChanged(dict) with the complete values after every change; the window runs template.values with them (one
undo each). Self-contained: it knows the template format, not the window.

Kinds beyond the format's seven (plan v2 section 6.6 "Template parameters for easing and choices", P2): a "choice"
parameter carries "choices" (strings, or {"value", "label"} objects) and a "toggle" a true / false default; the
controls are here already, so the format can declare them without a panel change.
"""

from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFileDialog, QFontComboBox,
                               QFormLayout, QFrame, QHBoxLayout, QLineEdit, QPushButton, QVBoxLayout, QWidget)

import ui_kit
import ui_theme
from template_format import MAX_DURATION_MS, MAX_ITEMS, MIN_DURATION_MS, defaults

IMAGE_FILTER = "Pictures (*.png *.jpg *.jpeg *.webp *.bmp *.gif)"
# The sections of the form, in order, and the kinds each gathers; a parameter's own "section" names its own.
SECTIONS = (("Words", ("text",)), ("Choices", ("choice", "toggle")), ("Colours", ("color",)),
            ("Pictures", ("image",)), ("Font and size", ("font", "number")), ("Timing", ("duration",)),
            ("Items", ("repeater",)))
SECTION_OF_KIND = {kind: title for title, kinds in SECTIONS for kind in kinds}


def _whole(parameter: dict) -> bool:
    """A number parameter whose range, default and step are whole numbers is edited as one."""
    return all(type(parameter.get(key, 0)) is int for key in ("min", "max", "default", "step"))


def _choices(parameter: dict) -> list[tuple[str, object]]:
    """[(label, value)] of a choice parameter ("choices": strings, or {"value", "label"} objects)."""
    found = []
    for entry in parameter.get("choices") or []:
        if isinstance(entry, dict):
            value = entry.get("value")
            found.append((str(entry.get("label", value)), value))
        else:
            found.append((str(entry), entry))
    return found


def help_text(parameter: dict) -> str:
    """The parameter's own help ("help", or "hint"), in plain words."""
    return str(parameter.get("help") or parameter.get("hint") or "").strip()


class ValueControl(QWidget):
    """One parameter's control (every kind but the repeater). changed(value) fires on each committed change."""
    changed = Signal(object)

    def __init__(self, parameter: dict, value, parent=None):
        super().__init__(parent)
        self.parameter = parameter
        self.kind = parameter["kind"]
        self._value = deepcopy(value)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(ui_kit.SPACE[0])
        kind = self.kind
        if kind == "text":
            self.editor = QLineEdit()
            self.editor.setMaxLength(int(parameter.get("max_length", 2000)))
            self.editor.editingFinished.connect(lambda: self._commit(self.editor.text()))
            layout.addWidget(self.editor, 1)
        elif kind == "color":
            self.editor = QPushButton()
            self.editor.setToolTip("Choose a colour.")
            self.editor.clicked.connect(self._pick_color)
            layout.addWidget(self.editor, 1)
        elif kind == "image":
            self.editor = QLineEdit()
            self.editor.setReadOnly(True)
            self.editor.setPlaceholderText("No picture")
            browse = QPushButton("Browse...")
            browse.setToolTip("Choose a picture file.")
            browse.clicked.connect(self._pick_image)
            clear = QPushButton("Clear")
            clear.setToolTip("No picture.")
            clear.clicked.connect(lambda: self._commit(""))
            layout.addWidget(self.editor, 1)
            layout.addWidget(browse)
            layout.addWidget(clear)
        elif kind == "number":
            self.editor = QDoubleSpinBox()
            self.editor.setRange(float(parameter.get("min", -1e9)), float(parameter.get("max", 1e9)))
            step = parameter.get("step") or (1 if _whole(parameter) else 0.1)
            self.editor.setSingleStep(float(step))
            self.editor.setDecimals(0 if _whole(parameter) else 2)
            self.editor.setKeyboardTracking(False)  # One change per committed value, not per keystroke.
            self.editor.valueChanged.connect(lambda v: self._commit(int(round(v)) if _whole(parameter) else float(v)))
            layout.addWidget(self.editor, 1)
        elif kind == "choice":
            self.editor = QComboBox()
            for label, choice in _choices(parameter):
                self.editor.addItem(label, choice)
            self.editor.currentIndexChanged.connect(lambda index: self._commit(self.editor.itemData(index))
                                                    if index >= 0 else None)
            layout.addWidget(self.editor, 1)
        elif kind == "toggle":
            self.editor = QCheckBox(str(parameter.get("on_label") or "On"))
            self.editor.toggled.connect(lambda on: self._commit(bool(on)))
            layout.addWidget(self.editor, 1)
        elif kind == "font":
            self.editor = QFontComboBox()
            self.editor.currentFontChanged.connect(lambda font: self._commit(font.family()))
            layout.addWidget(self.editor, 1)
        elif kind == "duration":
            self.editor = QDoubleSpinBox()
            low, high = parameter.get("min", MIN_DURATION_MS), parameter.get("max", MAX_DURATION_MS)
            self.editor.setRange(low / 1000, high / 1000)
            self.editor.setDecimals(2)
            self.editor.setSingleStep(0.5)
            self.editor.setSuffix(" s")
            self.editor.setKeyboardTracking(False)
            self.editor.valueChanged.connect(lambda v: self._commit(int(round(v * 1000))))
            layout.addWidget(self.editor, 1)
        else:
            raise ValueError(f"No control for a {kind} parameter.")
        self.editor.setAccessibleName(str(parameter.get("label", parameter["key"])))
        words = help_text(parameter)
        if words:
            self.editor.setToolTip(words)
        self.set_value(value)

    def value(self):
        return deepcopy(self._value)

    def set_value(self, value) -> None:
        """Show ``value`` without emitting a change."""
        self._value = deepcopy(value)
        editor = self.editor
        editor.blockSignals(True)
        try:
            if self.kind in ("text", "image"):
                editor.setText(str(value or ""))
            elif self.kind == "color":
                colour = QColor(str(value))
                editor.setText(str(value))
                ink = ui_theme.color("text.on_accent" if colour.lightness() < 128 else "text.on_bright")
                editor.setStyleSheet(f"background-color: {colour.name()}; color: {ink.name()};")
            elif self.kind == "number":
                editor.setValue(float(value))
            elif self.kind == "choice":
                index = editor.findData(value)
                editor.setCurrentIndex(index if index >= 0 else 0)
            elif self.kind == "toggle":
                editor.setChecked(bool(value))
            elif self.kind == "font":
                editor.setCurrentFont(QFont(str(value)))
            elif self.kind == "duration":
                editor.setValue(int(value) / 1000)
        finally:
            editor.blockSignals(False)

    def _commit(self, value) -> None:
        if value == self._value:
            return
        self.set_value(value)
        self.changed.emit(deepcopy(value))

    def _pick_color(self) -> None:
        colour = QColorDialog.getColor(QColor(str(self._value)), self, str(self.parameter.get("label", "Colour")),
                                       QColorDialog.ColorDialogOption.DontUseNativeDialog)
        if colour.isValid():
            self._commit(colour.name())

    def _pick_image(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(self, str(self.parameter.get("label", "Picture")), "",
                                                    IMAGE_FILTER, options=QFileDialog.Option.DontUseNativeDialog)
        if path:
            self._commit(path)


def _row(form: QFormLayout, parameter: dict, control: QWidget) -> None:
    """One form row: the parameter's label, its control, and its help as a caption under the control."""
    words = help_text(parameter)
    if not words:
        form.addRow(str(parameter.get("label", parameter["key"])), control)
        return
    cell = QWidget()
    column = QVBoxLayout(cell)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(0)
    column.addWidget(control)
    column.addWidget(ui_kit.caption(words))
    form.addRow(str(parameter.get("label", parameter["key"])), cell)


class RepeaterRows(QWidget):
    """A repeater's items, one row of controls each, with Remove on every row and Add below. changed(items)."""
    changed = Signal(object)

    def __init__(self, parameter: dict, items: list, parent=None):
        super().__init__(parent)
        self.parameter = parameter
        self._items = deepcopy(items)
        self._rows: list[tuple[QWidget, dict]] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(ui_kit.SPACE[0])
        self.rows_layout = QVBoxLayout()
        self.rows_layout.setSpacing(ui_kit.SPACE[0])
        layout.addLayout(self.rows_layout)
        self.add_button = QPushButton("Add " + self.item_name().lower())
        self.add_button.setAccessibleName(f"Add {parameter.get('label', 'item')}")
        most = parameter.get("max_items", MAX_ITEMS)
        self.add_button.setToolTip(f"One more {self.item_name().lower()} (at most {most}).")
        self.add_button.clicked.connect(self._add)
        layout.addWidget(self.add_button, 0, Qt.AlignmentFlag.AlignLeft)
        self._rebuild()

    def item_name(self) -> str:
        """What one item is called: the prototype group's name, or the label without its plural s."""
        group = self.parameter.get("group")
        if isinstance(group, str) and group.strip():
            return group.strip()
        return str(self.parameter.get("label", "item")).rstrip("s") or "item"

    def items(self) -> list:
        return deepcopy(self._items)

    def set_items(self, items: list) -> None:
        self._items = deepcopy(items)
        self._rebuild()

    def _rebuild(self) -> None:
        while self.rows_layout.count():
            entry = self.rows_layout.takeAt(0)
            if entry.widget() is not None:
                entry.widget().deleteLater()
        self._rows = []
        low, high = self.parameter.get("min_items", 1), self.parameter.get("max_items", MAX_ITEMS)
        name = self.item_name()
        for index, item in enumerate(self._items):
            row = QFrame()
            row.setFrameShape(QFrame.Shape.StyledPanel)
            form = QFormLayout(row)
            form.setContentsMargins(ui_kit.SPACE[1], ui_kit.SPACE[0], ui_kit.SPACE[1], ui_kit.SPACE[0])
            form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            controls = {}
            for entry in self.parameter.get("item", []):
                control = ValueControl(entry, item.get(entry["key"], entry.get("default")))
                control.changed.connect(lambda value, i=index, k=entry["key"]: self._set(i, k, value))
                _row(form, entry, control)
                controls[entry["key"]] = control
            remove = QPushButton("Remove")
            remove.setAccessibleName(f"Remove item {index + 1}")
            remove.setToolTip(f"Take {name.lower()} {index + 1} out (at least {low} must stay).")
            remove.setEnabled(len(self._items) > low)
            remove.clicked.connect(lambda _checked=False, i=index: self._remove(i))
            form.addRow(f"{name} {index + 1}", remove)
            self.rows_layout.addWidget(row)
            self._rows.append((row, controls))
        self.add_button.setEnabled(len(self._items) < high)

    def _set(self, index: int, key: str, value) -> None:
        if index < len(self._items) and self._items[index].get(key) != value:
            self._items[index][key] = deepcopy(value)
            self.changed.emit(self.items())

    def _add(self) -> None:
        if len(self._items) >= self.parameter.get("max_items", MAX_ITEMS):
            return
        self._items.append({entry["key"]: deepcopy(entry.get("default")) for entry in self.parameter.get("item", [])})
        self._rebuild()
        self.changed.emit(self.items())

    def _remove(self, index: int) -> None:
        if len(self._items) <= self.parameter.get("min_items", 1) or index >= len(self._items):
            return
        del self._items[index]
        self._rebuild()
        self.changed.emit(self.items())


def section_of(parameter: dict) -> str:
    """The section a parameter is shown under: its own "section", else by its kind."""
    own = parameter.get("section")
    if isinstance(own, str) and own.strip():
        return own.strip()
    return SECTION_OF_KIND.get(parameter.get("kind"), "Other")


class TemplateValuesWidget(QWidget):
    """One control per parameter of a template instance, grouped in sections. valuesChanged(dict) carries the
    complete values after each change. ``template`` is the library template (or its summary with full parameters);
    ``values`` the instance's values (Graphic.template["values"]); missing keys take the template's defaults."""
    valuesChanged = Signal(dict)

    def __init__(self, template: dict, values: dict | None = None, parent=None):
        super().__init__(parent)
        self.template = deepcopy(template)
        self.values = {**defaults(self.template), **deepcopy(values or {})}
        self.controls: dict[str, QWidget] = {}
        self.sections: dict[str, QFormLayout] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(ui_kit.SPACE[1])
        layout.addWidget(ui_kit.caption(f"{template.get('name', 'Template')}: every change re-makes the instance "
                                        "from the template, so edits made by hand inside its layers are replaced."))
        parameters = list(self.template.get("parameters", []))
        order = [title for title, _kinds in SECTIONS]
        for parameter in parameters:
            if section_of(parameter) not in order:
                order.append(section_of(parameter))
        by_section = {title: [p for p in parameters if section_of(p) == title] for title in order}
        for title in order:
            if not by_section[title]:
                continue
            layout.addWidget(ui_kit.section_title(title))
            form = QFormLayout()
            form.setContentsMargins(0, 0, 0, 0)
            form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            layout.addLayout(form)
            self.sections[title] = form
            for parameter in by_section[title]:
                key = parameter["key"]
                if parameter["kind"] == "repeater":
                    control = RepeaterRows(parameter, list(self.values.get(key) or []))
                    control.changed.connect(lambda items, k=key: self._set(k, items))
                else:
                    control = ValueControl(parameter, self.values.get(key, parameter.get("default")))
                    control.changed.connect(lambda value, k=key: self._set(k, value))
                _row(form, parameter, control)
                self.controls[key] = control

    def set_values(self, values: dict) -> None:
        """Show new values (after an undo, or another instance of the same template) without emitting."""
        self.values = {**defaults(self.template), **deepcopy(values or {})}
        for key, control in self.controls.items():
            if isinstance(control, RepeaterRows):
                control.set_items(list(self.values.get(key) or []))
            else:
                control.set_value(self.values.get(key))

    def _set(self, key: str, value) -> None:
        if self.values.get(key) == value:
            return
        self.values[key] = deepcopy(value)
        self.valuesChanged.emit(deepcopy(self.values))


__all__ = ["RepeaterRows", "SECTIONS", "TemplateValuesWidget", "ValueControl", "help_text", "section_of"]
