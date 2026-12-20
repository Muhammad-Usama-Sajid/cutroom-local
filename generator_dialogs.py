"""The dialogs of the generators (Picture and Motion > Chart..., Counter..., Callout..., Kinetic Type...; plan v2
Phase C "Chart, counter, callout and kinetic-type generators").

Each dialog collects the values of one generator, shows the data before anything is placed (the labels and values
as a table; the first and last number of a count; the word timings as a list) and answers spec(): the arguments
of the generator's command (chart.insert, counter.insert, callout.insert, kinetic.insert). run() opens a dialog
over the window and places the instance at the playhead through the window's one edit path (one undo). When the
selected clip is an instance made by the same generator, the dialog opens with its values and offers Replace,
which puts the new instance in the old one's place (one undo). The dialogs never change the project themselves.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QHeaderView, QLineEdit, QPlainTextEdit, QPushButton,
                               QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

import chart_generator
import counter_generator
import kinetic_type
import ui_kit

DIALOG_OPTIONS = QFileDialog.Option.DontUseNativeDialog
CHART_KINDS = (("bar", "Bar chart"), ("line", "Line chart"), ("pie", "Pie chart"))
DIGIT_NAMES = (("western", "Western digits (0 1 2)"), ("urdu", "Urdu digits (۰ ۱ ۲)"),
               ("eastern", "Eastern Arabic digits (٠ ١ ٢)"))
EASING_NAMES = (("ease_out", "Ease out (fast, then settles)"), ("linear", "Even"), ("ease_in_out", "Ease in and out"))
SHAPE_NAMES = (("circle", "Circle around the place"), ("box", "Box around the place"), ("arrow", "Arrow to the place"))
PERSONALITY_NAMES = (("pop", "Pop"), ("slide", "Slide in"), ("typewriter", "Typewriter"), ("drop", "Drop in"))
MODE_NAMES = (("word", "Word by word"), ("line", "Line by line"))
DATA_PLACEHOLDER = "One item per line: the label, then the value\nJan, 1200\nFeb, 1800\nMar, 900"


def _combo(pairs, current: str = "") -> QComboBox:
    combo = QComboBox()
    for key, label in pairs:
        combo.addItem(label, key)
    if current:
        index = combo.findData(current)
        if index >= 0:
            combo.setCurrentIndex(index)
    return combo


def _seconds_spin(default_ms: int, low_ms: int = 500, high_ms: int = 60000) -> QDoubleSpinBox:
    spin = QDoubleSpinBox()
    spin.setRange(low_ms / 1000, high_ms / 1000)
    spin.setDecimals(1)
    spin.setSingleStep(0.5)
    spin.setSuffix(" s")
    spin.setValue(default_ms / 1000)
    return spin


class GeneratorDialog(QDialog):
    """What the four dialogs share: the window, the selected instance of the same generator (``existing``), the
    Replace box, the hint line and the Insert / Cancel buttons. ``kind``: the generator record's kind."""
    kind = ""

    def __init__(self, window, title: str, parent=None):
        super().__init__(parent if parent is not None else (window if isinstance(window, QWidget) else None))
        self.window = window
        self.setWindowTitle(title)
        self.existing = self._selected_instance()
        self.layout_ = QVBoxLayout(self)
        self.form = QFormLayout()
        self.layout_.addLayout(self.form)
        self.hint = ui_kit.hint("")
        self.hint.setWordWrap(True)
        self.replace_box = QCheckBox("Replace the selected one (keeps its place and track)")
        self.replace_box.setChecked(self.existing is not None)
        self.replace_box.setVisible(self.existing is not None)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Insert at Playhead")
        self.buttons.accepted.connect(self._accept)
        self.buttons.rejected.connect(self.reject)
        self.replace_box.toggled.connect(lambda on: self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText(
            "Replace" if on else "Insert at Playhead"))
        if self.existing is not None:
            self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Replace")

    def _finish_layout(self) -> None:
        self.layout_.addWidget(self.hint)
        self.layout_.addWidget(self.replace_box)
        self.layout_.addWidget(self.buttons)

    def _selected_instance(self):
        timeline = getattr(self.window, "timeline", None)
        clip_id = getattr(timeline, "selected_clip_id", None)
        editor = getattr(self.window, "editor", None)
        if not clip_id or editor is None:
            return None
        record = chart_generator.generator_of(editor, clip_id)
        if record is None or record.get("kind") != self.kind:
            return None
        record["clip_id"] = clip_id
        return record

    def values(self) -> dict:
        """The generator's arguments from the controls (ValueError in plain words when something is missing)."""
        raise NotImplementedError

    def spec(self) -> dict:
        """The command's arguments; with replace_clip_id when the selected instance is to be replaced."""
        found = self.values()
        if self.existing is not None and self.replace_box.isChecked():
            found["replace_clip_id"] = self.existing["clip_id"]
        return found

    def _accept(self) -> None:
        try:
            self.values()
        except ValueError as error:
            self.hint.setText(str(error))
            return
        self.accept()


class ChartDialog(GeneratorDialog):
    """Chart...: paste the numbers or open a CSV, choose the kind, see the data as a table, insert at the playhead."""
    kind = "chart"

    def __init__(self, window, parent=None):
        super().__init__(window, "Chart", parent)
        data = chart_generator.chart_data(self.existing) if self.existing else None
        self.kind_box = _combo(CHART_KINDS, data["kind"] if data else "bar")
        self.title_edit = QLineEdit(data["title"] if data else "")
        self.title_edit.setMaxLength(120)
        self.unit_edit = QLineEdit(data["unit"] if data else "")
        self.unit_edit.setMaxLength(24)
        self.unit_edit.setPlaceholderText("km, %, $ ... (shown with every value)")
        self.data_edit = QPlainTextEdit()
        self.data_edit.setPlaceholderText(DATA_PLACEHOLDER)
        self.data_edit.setMinimumHeight(120)
        if data:
            self.data_edit.setPlainText("\n".join(f"{label}, {chart_generator.format_number(value, separators=False)}"
                                                  for label, value in zip(data["labels"], data["values"])))
        self.open_button = QPushButton("Open CSV...")
        self.open_button.clicked.connect(self._open_csv)
        self.digits_box = _combo(DIGIT_NAMES, data["digits"] if data else "western")
        self.length_spin = _seconds_spin(int(data["length"]) if data else chart_generator.DEFAULT_DURATION_MS, 1000)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Label", "Value"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setMinimumHeight(140)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.form.addRow("Kind", self.kind_box)
        self.form.addRow("Title", self.title_edit)
        self.form.addRow("Unit", self.unit_edit)
        row = QHBoxLayout()
        row.addWidget(self.data_edit, 1)
        side = QVBoxLayout()
        side.addWidget(self.open_button)
        side.addStretch(1)
        row.addLayout(side)
        self.form.addRow("Data", row)
        self.form.addRow("Digits", self.digits_box)
        self.form.addRow("Length", self.length_spin)
        self.form.addRow(ui_kit.caption("The data as Cutroom reads it (up to 12 items):"))
        self.form.addRow(self.table)
        self.data_edit.textChanged.connect(self._refresh_table)
        self._finish_layout()
        self._refresh_table()
        self.resize(640, 620)

    def _open_csv(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(self, "Open CSV", "", "Data (*.csv *.txt *.tsv);;All files (*)",
                                                    options=DIALOG_OPTIONS)
        if not path:
            return
        try:
            text = Path(path).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as error:
            self.hint.setText(f"The file could not be read: {error}")
            return
        self.data_edit.setPlainText(text[:20000])

    def _refresh_table(self) -> None:
        self.table.setRowCount(0)
        try:
            labels, values = chart_generator.parse_data(self.data_edit.toPlainText())
        except ValueError as error:
            self.hint.setText(str(error))
            return
        self.hint.setText(f"{len(labels)} item(s).")
        self.table.setRowCount(len(labels))
        for row, (label, value) in enumerate(zip(labels, values)):
            self.table.setItem(row, 0, QTableWidgetItem(label))
            self.table.setItem(row, 1, QTableWidgetItem(chart_generator.format_number(value)))

    def values(self) -> dict:
        labels, values = chart_generator.parse_data(self.data_edit.toPlainText())
        kind = self.kind_box.currentData()
        if kind == "pie" and max(values) <= 0:
            raise ValueError("A pie chart needs at least one value above zero.")
        return {"kind": kind, "labels": labels, "values": values, "title": self.title_edit.text().strip(),
                "unit": self.unit_edit.text().strip(), "duration_ms": int(round(self.length_spin.value() * 1000)),
                "digits": self.digits_box.currentData()}


class CounterDialog(GeneratorDialog):
    """Counter...: an animated number from one value to another, with a prefix / suffix, digits and easing."""
    kind = "counter"

    def __init__(self, window, parent=None):
        super().__init__(window, "Counter", parent)
        old = self.existing or {}
        self.decimals_spin = QSpinBox()
        self.decimals_spin.setRange(0, 4)
        self.decimals_spin.setValue(int(old.get("decimals", 0)))
        self.start_spin, self.end_spin = QDoubleSpinBox(), QDoubleSpinBox()
        for spin, value in ((self.start_spin, old.get("start", 0)), (self.end_spin, old.get("end", 100))):
            spin.setRange(-counter_generator.MAX_ABS, counter_generator.MAX_ABS)
            spin.setDecimals(self.decimals_spin.value())
            spin.setGroupSeparatorShown(True)
            spin.setValue(float(value))
        self.prefix_edit = QLineEdit(old.get("prefix", ""))
        self.prefix_edit.setMaxLength(12)
        self.prefix_edit.setPlaceholderText("$")
        self.suffix_edit = QLineEdit(old.get("suffix", ""))
        self.suffix_edit.setMaxLength(12)
        self.suffix_edit.setPlaceholderText("%  or  km")
        self.digits_box = _combo(DIGIT_NAMES, old.get("digits", "western"))
        self.easing_box = _combo(EASING_NAMES, old.get("easing", "ease_out"))
        self.length_spin = _seconds_spin(int(old.get("duration_ms", counter_generator.DEFAULT_COUNTER_MS)), 1000)
        self.preview = ui_kit.caption("")
        self.preview.setWordWrap(True)
        self.form.addRow("From", self.start_spin)
        self.form.addRow("To", self.end_spin)
        self.form.addRow("Decimals", self.decimals_spin)
        self.form.addRow("Before the number", self.prefix_edit)
        self.form.addRow("After the number", self.suffix_edit)
        self.form.addRow("Digits", self.digits_box)
        self.form.addRow("Motion", self.easing_box)
        self.form.addRow("Length", self.length_spin)
        self.form.addRow(self.preview)
        for widget in (self.start_spin, self.end_spin, self.length_spin):
            widget.valueChanged.connect(self._refresh_preview)
        self.decimals_spin.valueChanged.connect(self._decimals_changed)
        for widget in (self.prefix_edit, self.suffix_edit):
            widget.textChanged.connect(self._refresh_preview)
        for widget in (self.digits_box, self.easing_box):
            widget.currentIndexChanged.connect(self._refresh_preview)
        self._finish_layout()
        self._refresh_preview()

    def _decimals_changed(self, decimals: int) -> None:
        for spin in (self.start_spin, self.end_spin):
            spin.setDecimals(decimals)
        self._refresh_preview()

    def _refresh_preview(self) -> None:
        try:
            found = self.values()
        except ValueError as error:
            self.preview.setText(str(error))
            return
        first = chart_generator.format_number(found["start"], unit=found["suffix"], decimals=found["decimals"],
                                              digits=found["digits"], prefix=found["prefix"])
        last = chart_generator.format_number(found["end"], unit=found["suffix"], decimals=found["decimals"],
                                             digits=found["digits"], prefix=found["prefix"])
        count = found["duration_ms"] * counter_generator.COUNT_SHARE / 1000
        self.preview.setText(f"Shows {first} and counts to {last} in {count:.1f} s, then holds it.")

    def values(self) -> dict:
        return {"start": float(self.start_spin.value()), "end": float(self.end_spin.value()),
                "prefix": self.prefix_edit.text(), "suffix": self.suffix_edit.text(),
                "decimals": int(self.decimals_spin.value()), "digits": self.digits_box.currentData(),
                "easing": self.easing_box.currentData(), "duration_ms": int(round(self.length_spin.value() * 1000))}


class CalloutDialog(GeneratorDialog):
    """Callout...: a circle, box or arrow with a label pointing at a place on the picture (x, y, size in pixels)."""
    kind = "callout"

    def __init__(self, window, parent=None):
        super().__init__(window, "Callout", parent)
        project = getattr(getattr(window, "editor", None), "project", None)
        width = int(getattr(project, "width", 1920) or 1920)
        height = int(getattr(project, "height", 1080) or 1080)
        old = self.existing or {}
        # The record keeps the place on the authored canvas; the spins show it in the sequence's pixels.
        factor = width / max(1, chart_generator.canvas(_aspect_of(width, height))[0]) if old else 1.0
        self.label_edit = QLineEdit(old.get("instance_values", {}).get("label", old.get("label", "")))
        self.label_edit.setMaxLength(120)
        self.shape_box = _combo(SHAPE_NAMES, old.get("shape", "circle"))
        self.x_spin, self.y_spin, self.size_spin = QSpinBox(), QSpinBox(), QSpinBox()
        self.x_spin.setRange(0, width)
        self.y_spin.setRange(0, height)
        self.size_spin.setRange(16, min(width, height))
        self.x_spin.setValue(int(round(old["x"] * factor)) if old else width // 2)
        self.y_spin.setValue(int(round(old["y"] * factor)) if old else height // 2)
        self.size_spin.setValue(int(round(old["size"] * factor)) if old else max(16, round(0.15 * height)))
        for spin in (self.x_spin, self.y_spin, self.size_spin):
            spin.setSuffix(" px")
        self.length_spin = _seconds_spin(int(old.get("duration_ms", counter_generator.DEFAULT_CALLOUT_MS)))
        self.form.addRow("Label", self.label_edit)
        self.form.addRow("Shape", self.shape_box)
        self.form.addRow("X (from the left)", self.x_spin)
        self.form.addRow("Y (from the top)", self.y_spin)
        self.form.addRow("Size", self.size_spin)
        self.form.addRow("Length", self.length_spin)
        self.form.addRow(ui_kit.caption(f"The place in pixels of the sequence ({width} x {height}); 0, 0 is the "
                                        "top left corner. The label sits beside the shape, on the side with room."))
        self._finish_layout()

    def values(self) -> dict:
        return {"label": self.label_edit.text().strip(), "x": float(self.x_spin.value()),
                "y": float(self.y_spin.value()), "size": float(self.size_spin.value()),
                "shape": self.shape_box.currentData(), "duration_ms": int(round(self.length_spin.value() * 1000))}


def _aspect_of(width: int, height: int) -> str:
    from template_format import aspect_of
    return aspect_of(width, height)


def selected_caption(window) -> dict | None:
    """The selected text clip as the Kinetic Type dialog uses it: {"text", "word_times" (from the clip's start,
    one per word, or []), "duration_ms"}; None when no text clip is selected."""
    timeline = getattr(window, "timeline", None)
    clip_id = getattr(timeline, "selected_clip_id", None)
    editor = getattr(window, "editor", None)
    if not clip_id or editor is None:
        return None
    try:
        clip = editor.project.clip(clip_id)
        source = editor.project.source(clip.source_id)
    except (ValueError, KeyError):
        return None
    graphic = source.graphic
    if graphic is None or graphic.kind != "text" or not graphic.text.strip():
        return None
    times = []
    words = graphic.text.split()
    if graphic.word_times and len(graphic.word_times) == len(words):
        times = [[max(0, int(start) - clip.in_ms), max(0, int(end) - clip.in_ms)] for start, end in graphic.word_times]
    return {"text": graphic.text, "word_times": times, "duration_ms": int(clip.duration_ms)}


class KineticTypeDialog(GeneratorDialog):
    """Kinetic Type...: the words of a text (or of the selected caption) entering one by one or line by line with
    a motion personality, timed to the words' spoken times when the caption has them, else evenly."""
    kind = "kinetic"

    def __init__(self, window, parent=None):
        super().__init__(window, "Kinetic Type", parent)
        old = self.existing or {}
        caption = None if old else selected_caption(window)
        self.word_times = list(old.get("word_times", [])) if old.get("timed") else (caption or {}).get("word_times", [])
        self.text_edit = QPlainTextEdit()
        self.text_edit.setPlaceholderText("The words, in the order they should appear (at most 36)")
        self.text_edit.setMinimumHeight(80)
        self.text_edit.setPlainText(old.get("text") or (caption or {}).get("text", ""))
        self.personality_box = _combo(PERSONALITY_NAMES, old.get("personality", "pop"))
        self.mode_box = _combo(MODE_NAMES, old.get("by", "word"))
        default_ms = int(old.get("duration_ms") or (caption or {}).get("duration_ms")
                         or kinetic_type.DEFAULT_KINETIC_MS)
        self.length_spin = _seconds_spin(max(1000, default_ms), 1000)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Word", "Start", "End"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setMinimumHeight(160)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.timing_note = ui_kit.caption("")
        self.timing_note.setWordWrap(True)
        self.form.addRow("Words", self.text_edit)
        self.form.addRow("Motion", self.personality_box)
        self.form.addRow("Enter", self.mode_box)
        self.form.addRow("Length", self.length_spin)
        self.form.addRow(self.timing_note)
        self.form.addRow(self.table)
        self.text_edit.textChanged.connect(self._refresh_timings)
        self.length_spin.valueChanged.connect(self._refresh_timings)
        self._finish_layout()
        self._refresh_timings()
        self.resize(560, 600)

    def _timed(self, words: list) -> list | None:
        return self.word_times if self.word_times and len(self.word_times) == len(words) else None

    def _refresh_timings(self) -> None:
        self.table.setRowCount(0)
        try:
            words = kinetic_type.words_of(self.text_edit.toPlainText())
        except ValueError as error:
            self.hint.setText(str(error))
            return
        self.hint.setText("")
        timed = self._timed(words)
        duration = int(round(self.length_spin.value() * 1000))
        times = kinetic_type.timings(len(words), duration, timed)
        self.timing_note.setText("Timed to the spoken words of the selected caption." if timed else
                                 ("Evenly over the length (the selected caption's word times do not match these "
                                  "words)." if self.word_times else "Evenly over the length (no transcript times)."))
        self.table.setRowCount(len(words))
        for row, (word, (start, end)) in enumerate(zip(words, times)):
            self.table.setItem(row, 0, QTableWidgetItem(word))
            self.table.setItem(row, 1, QTableWidgetItem(f"{start / 1000:.2f} s"))
            self.table.setItem(row, 2, QTableWidgetItem(f"{end / 1000:.2f} s"))

    def values(self) -> dict:
        words = kinetic_type.words_of(self.text_edit.toPlainText())
        timed = self._timed(words)
        return {"text": " ".join(words), "personality": self.personality_box.currentData(),
                "by": self.mode_box.currentData(), "duration_ms": int(round(self.length_spin.value() * 1000)),
                "word_times": [list(pair) for pair in timed] if timed else None}


class MapDialog(GeneratorDialog):
    """Map... (plan v2 Phase C "Animated documentary maps", maps.py): the region, the countries to highlight, the
    pins (a place from the list or "Label; latitude; longitude"), the routes ("Makkah > Madinah"), the camera, the
    labels' language and the look; the pins are shown as a table before anything is placed."""
    kind = "map"
    CAMERA_NAMES = (("", "Stay on the region"), ("route", "Move in to the routes and pins"))
    ROUTE_NAMES = (("great_circle", "Great circle (the shortest way on the globe)"),
                   ("straight", "Straight on the map"))
    LANGUAGE_NAMES = (("ur", "Urdu"), ("ar", "Arabic"), ("en", "English"))
    STYLE_NAMES = (("dark", "Dark (night blue sea)"), ("light", "Light (paper and pale sea)"))

    def __init__(self, window, parent=None):
        import maps
        super().__init__(window, "Map", parent)
        old = maps.map_data(self.existing) if self.existing else {}
        self._custom_region = old.get("region") if isinstance(old.get("region"), list) else None
        self._custom_camera = old.get("camera_to") if isinstance(old.get("camera_to"), list) else None
        regions = [("", "Fit the pins and routes")] + [(key, maps.REGION_NAMES[key]) for key in maps.REGIONS]
        if self._custom_region:
            regions.append(("custom", "The box it was made with"))
        default_region = "arabia" if not old else (old.get("region") or "")
        self.region_box = _combo(regions, "custom" if self._custom_region else default_region)
        self.frame_edit = QLineEdit(", ".join(old.get("frame_countries") or []))
        self.frame_edit.setPlaceholderText("Countries to frame instead (Saudi Arabia, Iraq) - empty: the region")
        self.highlight_edit = QLineEdit(", ".join(item.get("country", "") if isinstance(item, dict) else str(item)
                                                  for item in old.get("highlight") or []))
        self.highlight_edit.setPlaceholderText("Countries to colour (Saudi Arabia, Pakistan)")
        self.pins_edit = QPlainTextEdit()
        self.pins_edit.setPlaceholderText("One pin per line: a place (Makkah, Madinah, Lahore ...) or\n"
                                          "Label; latitude; longitude")
        self.pins_edit.setMinimumHeight(90)
        self.pins_edit.setPlainText("\n".join(self._pin_line(pin) for pin in old.get("pins") or []))
        self.routes_edit = QPlainTextEdit()
        self.routes_edit.setPlaceholderText("One route per line: Makkah > Madinah (a stop may be \"21.42, 39.83\")")
        self.routes_edit.setMinimumHeight(60)
        self.routes_edit.setPlainText("\n".join(
            " > ".join(stop if isinstance(stop, str) else f"{stop[0]}, {stop[1]}" for stop in route)
            for route in old.get("routes") or [] if isinstance(route, list)))
        cameras = list(self.CAMERA_NAMES) + ([("custom", "Move to the framing it was made with")]
                                             if self._custom_camera else [])
        self.camera_box = _combo(cameras, "custom" if self._custom_camera else old.get("camera_to", "route"))
        self.easing_box = _combo([(name, name) for name in maps.CAMERA_EASINGS], old.get("easing", "Move"))
        self.route_box = _combo(self.ROUTE_NAMES, old.get("route_kind", "great_circle"))
        self.language_box = _combo(self.LANGUAGE_NAMES, old.get("language", maps.DEFAULT_LANGUAGE))
        self.style_box = _combo(self.STYLE_NAMES, old.get("style", "dark"))
        self.title_edit = QLineEdit(old.get("title", ""))
        self.title_edit.setMaxLength(120)
        self.route_spin = _seconds_spin(int(old.get("route_ms", maps.ROUTE_MS)), 500, 20000)
        self.length_spin = _seconds_spin(int(old.get("duration_ms", maps.DEFAULT_DURATION_MS)), 1000)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Label", "Latitude", "Longitude"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setMinimumHeight(120)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.form.addRow("Region", self.region_box)
        self.form.addRow("Frame countries", self.frame_edit)
        self.form.addRow("Highlight", self.highlight_edit)
        self.form.addRow("Pins", self.pins_edit)
        self.form.addRow("Routes", self.routes_edit)
        self.form.addRow("Route line", self.route_box)
        self.form.addRow("Camera", self.camera_box)
        self.form.addRow("Camera motion", self.easing_box)
        self.form.addRow("Labels in", self.language_box)
        self.form.addRow("Look", self.style_box)
        self.form.addRow("Title", self.title_edit)
        self.form.addRow("Route draws in", self.route_spin)
        self.form.addRow("Length", self.length_spin)
        self.form.addRow(ui_kit.caption("The pins as Cutroom reads them:"))
        self.form.addRow(self.table)
        rule = ui_kit.caption("Places and journeys only: pins are named points. People are never drawn, and holy "
                              "places are shown only as named pins.")
        rule.setWordWrap(True)
        self.form.addRow(rule)
        self.pins_edit.textChanged.connect(self._refresh_table)
        self.language_box.currentIndexChanged.connect(self._refresh_table)
        self._finish_layout()
        self._refresh_table()
        self.resize(640, 760)

    @staticmethod
    def _pin_line(pin) -> str:
        import maps
        if isinstance(pin, str):
            return pin
        if isinstance(pin, dict) and pin.get("place"):
            found = maps.place(pin["place"])
            if found and pin.get("label"):
                return f"{pin['label']}; {found['lat']}; {found['lon']}"
            return str(pin["place"])
        if isinstance(pin, dict):
            return f"{pin.get('label', '')}; {pin.get('lat')}; {pin.get('lon')}"
        return str(pin)

    def _pins(self) -> list:
        import maps
        return [maps.parse_pin_line(line) for line in self.pins_edit.toPlainText().splitlines() if line.strip()]

    def _refresh_table(self) -> None:
        import maps
        self.table.setRowCount(0)
        try:
            pins = [maps.resolve_pin(pin, self.language_box.currentData()) for pin in self._pins()]
        except ValueError as error:
            self.hint.setText(str(error))
            return
        if len(pins) > maps.MAX_PINS:
            self.hint.setText(f"A map shows at most {maps.MAX_PINS} pins.")
        else:
            self.hint.setText(f"{len(pins)} pin(s).")
        self.table.setRowCount(len(pins))
        for row, pin in enumerate(pins):
            for column, text in enumerate((pin["label"], f"{pin['lat']:.4f}", f"{pin['lon']:.4f}")):
                self.table.setItem(row, column, QTableWidgetItem(text))

    @staticmethod
    def _names(text: str) -> list[str]:
        return [part.strip() for part in text.replace("،", ",").split(",") if part.strip()]

    def values(self) -> dict:
        import maps
        region = self.region_box.currentData()
        region = self._custom_region if region == "custom" else (region or None)
        camera = self.camera_box.currentData()
        camera = self._custom_camera if camera == "custom" else camera
        found = {"region": region, "frame_countries": self._names(self.frame_edit.text()),
                 "highlight": self._names(self.highlight_edit.text()), "pins": self._pins(),
                 "routes": [maps.parse_route_line(line) for line in self.routes_edit.toPlainText().splitlines()
                            if line.strip()],
                 "camera_to": camera, "route_kind": self.route_box.currentData(),
                 "easing": self.easing_box.currentData(), "language": self.language_box.currentData(),
                 "title": self.title_edit.text().strip(), "duration_ms": int(round(self.length_spin.value() * 1000)),
                 "route_ms": int(round(self.route_spin.value() * 1000)), "style": self.style_box.currentData()}
        maps.map_spec(found["region"], found["frame_countries"], found["highlight"], found["pins"], found["routes"],
                      found["camera_to"], found["route_kind"], found["easing"], found["language"], found["title"],
                      found["route_ms"], style=found["style"])
        return found


DIALOGS = {"chart": (ChartDialog, "insert_chart", "Chart"), "counter": (CounterDialog, "insert_counter", "Counter"),
           "callout": (CalloutDialog, "insert_callout", "Callout"),
           "kinetic": (KineticTypeDialog, "insert_kinetic_type", "Kinetic type")}
DIALOGS["map"] = (MapDialog, "insert_map", "Map")


def run(window, kind: str) -> str | None:
    """Open the generator's dialog over the window; on Insert / Replace run its command through the window's one
    edit path (one undo) at the playhead, select the new clip and say so in the status bar. Returns the clip id."""
    dialog_class, method, what = DIALOGS[kind]
    dialog = dialog_class(window)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    spec = dialog.spec()
    if "replace_clip_id" not in spec:
        spec["start_ms"] = int(getattr(window, "_playhead_ms", 0) or 0)
    created = []
    if not window._edit(lambda: created.append(getattr(window.editor, method)(**spec))):
        return None
    if created and getattr(window, "timeline", None) is not None:
        window.timeline.set_selected(created[0])
    window.statusBar().showMessage(
        f"{what} placed as a template instance (one undo): its words and colours are in Picture and Motion > "
        f"Template; open {what}... again with it selected to change its numbers.")
    return created[0] if created else None


__all__ = ["CalloutDialog", "ChartDialog", "CounterDialog", "DIALOGS", "GeneratorDialog", "KineticTypeDialog", "run",
           "selected_caption"]
__all__ += ["MapDialog"]
