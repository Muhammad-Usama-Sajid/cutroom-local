"""Editable normalized easing graph, numeric handles and reusable presets."""
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFormLayout, QHBoxLayout, QInputDialog, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget)

from easing import PRESETS, progress, validate_curve
from ui_theme import color as theme_color


class CurveEditor(QWidget):
    curveChanged = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.curve = list(PRESETS["Ease"])
        self.drag = None
        self.setMinimumSize(260, 190)
        self.setAccessibleName("Editable easing curve; numeric control handles follow")
        self.setToolTip("Drag either control handle. Horizontal = time; vertical = progress.")

    def set_curve(self, curve):
        validate_curve(curve)
        self.curve = list(curve)
        self.update()

    def area(self):
        return QRectF(24, 16, max(1, self.width()-48), max(1, self.height()-40))

    def point(self, x, y):
        rect = self.area()
        return QPointF(rect.left()+x*rect.width(), rect.bottom()-y*rect.height())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), theme_color("surface.base"))
        painter.setPen(QPen(theme_color("line.strong"), 1))
        painter.drawRect(self.area())
        start, end = self.point(0, 0), self.point(1, 1)
        first, second = self.point(*self.curve[:2]), self.point(*self.curve[2:])
        painter.drawLine(start, first)
        painter.drawLine(end, second)
        path = QPainterPath(start)
        path.cubicTo(first, second, end)
        painter.setPen(QPen(theme_color("accent.line"), 2))
        painter.drawPath(path)
        painter.setBrush(theme_color("handle"))
        for point in (first, second):
            painter.drawEllipse(point, 6, 6)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            points = [self.point(*self.curve[:2]), self.point(*self.curve[2:])]
            distances = [(point-event.position()).manhattanLength() for point in points]
            if min(distances) <= 24:
                self.drag = distances.index(min(distances))
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.drag is not None:
            rect = self.area()
            index = self.drag*2
            self.curve[index] = min(1, max(0, (event.position().x()-rect.left())/rect.width()))
            self.curve[index+1] = min(1, max(0, (rect.bottom()-event.position().y())/rect.height()))
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.drag is not None:
            self.mouseMoveEvent(event)
            self.drag = None
            self.curveChanged.emit(list(self.curve))
            event.accept()
            return
        super().mouseReleaseEvent(event)


class CurveDialog(QDialog):
    def __init__(self, curve, store=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Keyframe Easing Curve")
        self.store = store
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Edit the selected keyframe's outgoing curve. Endpoints stay at 0 and 1."))
        self.presets = QComboBox()
        self.presets.addItem("Custom", None)
        for name, values in PRESETS.items():
            self.presets.addItem(name, values)
        if store:
            for preset in store.list_presets("easing"):
                self.presets.addItem(preset.name, preset.payload["curve"])
        self.presets.currentIndexChanged.connect(self._preset)
        layout.addWidget(self.presets)
        self.editor = CurveEditor()
        self.editor.curveChanged.connect(self.set_values)
        layout.addWidget(self.editor)
        form = QFormLayout()
        self.fields = []
        for name in ("First handle: time", "First handle: progress", "Second handle: time", "Second handle: progress"):
            spin = QDoubleSpinBox()
            spin.setRange(0, 1)
            spin.setDecimals(6)
            spin.setSingleStep(.01)
            spin.setAccessibleName(name)
            spin.valueChanged.connect(lambda _value: self.editor.set_curve(self.values()))
            self.fields.append(spin)
            form.addRow(name, spin)
        layout.addLayout(form)
        self.save_button = QPushButton("Save Easing Preset…")
        self.save_button.setEnabled(store is not None)
        self.save_button.clicked.connect(self.save_preset)
        layout.addWidget(self.save_button)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.set_values(curve)

    def values(self):
        return [field.value() for field in self.fields]

    def set_values(self, values):
        for field, value in zip(self.fields, values):
            field.blockSignals(True)
            field.setValue(value)
            field.blockSignals(False)
        self.editor.set_curve(self.values())

    def _preset(self, index):
        values = self.presets.itemData(index)
        if values is not None:
            self.set_values(values)

    def save_preset(self):
        name, accepted = QInputDialog.getText(self, "Save Easing Preset", "Preset name")
        if accepted and name.strip():
            try:
                self.store.save_preset("easing", name.strip(), {"curve": self.values()})
            except (ValueError, OSError) as error:
                QMessageBox.warning(self, "Easing preset", str(error))
            else:
                self.presets.addItem(name.strip(), self.values())
