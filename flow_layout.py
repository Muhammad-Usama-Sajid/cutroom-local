"""A row of controls that wraps onto the next line when its panel is narrow (Qt's flow layout).

Docked panels can be made narrow; a plain QHBoxLayout row of buttons then forces the whole window wider than
the screen (measured 2026-11-06: the timeline panel's rows needed 1879 px, so the window could not be smaller
than 1927 px). Rows built with FlowLayout keep every control and simply wrap.
"""

from __future__ import annotations

from PySide6.QtCore import QMargins, QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QLayout, QLayoutItem, QSizePolicy, QWidget


class FlowLayout(QLayout):
    def __init__(self, parent: QWidget | None = None, *, spacing: int = 6, line_spacing: int = 4):
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._spacing = spacing
        self._line_spacing = line_spacing
        self.setContentsMargins(QMargins(0, 0, 0, 0))

    # QLayout interface
    def addItem(self, item: QLayoutItem) -> None:  # noqa: N802 - Qt API
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):  # noqa: N802
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):  # noqa: N802
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._arrange(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._arrange(rect, apply=True)

    def sizeHint(self) -> QSize:  # noqa: N802
        """One line wide when there is room."""
        width = height = 0
        for item in self._visible():
            hint = item.sizeHint()
            width += hint.width() + (self._spacing if width else 0)
            height = max(height, hint.height())
        margins = self.contentsMargins()
        return QSize(width + margins.left() + margins.right(), height + margins.top() + margins.bottom())

    def minimumSize(self) -> QSize:  # noqa: N802
        """As narrow as the widest single control."""
        size = QSize()
        for item in self._visible():
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        return size + QSize(margins.left() + margins.right(), margins.top() + margins.bottom())

    # layout
    def _visible(self):
        return [item for item in self._items if not (item.widget() is not None and item.widget().isHidden())]

    def _arrange(self, rect: QRect, *, apply: bool) -> int:
        margins = self.contentsMargins()
        area = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        x, y, line_height = area.x(), area.y(), 0
        line: list[tuple[QLayoutItem, QSize]] = []

        def place_line(items, top, height):
            for item, (left, size) in items:
                # Controls of different heights are centred on the line.
                item.setGeometry(QRect(QPoint(left, top + (height - size.height()) // 2), size))

        wanted: dict[int, int] = {}  # id(item) -> the text width a widget that may shrink would like

        def widen(items):
            """A widget that may shrink (Ignored width) takes the line's spare room, up to its own text width."""
            spare = area.right() + 1 - (items[-1][1][0] + items[-1][1][1].width()) if items else 0
            result, shift = [], 0
            for item, (left, size) in items:
                grow = max(0, min(wanted.get(id(item), size.width()) - size.width(), spare))
                spare -= grow
                result.append((item, (left + shift, QSize(size.width() + grow, size.height()))))
                shift += grow
            return result

        placed = []
        for item in self._visible():
            size = item.sizeHint()
            policy = item.widget().sizePolicy().horizontalPolicy() if item.widget() is not None else None
            if policy == QSizePolicy.Policy.Ignored:
                # Qt gives an Ignored widget a size hint 0 wide, but never draws it narrower than its minimum, so
                # the next control was placed on top of it (a clip title under "Safe Guides", 13 November). It
                # wraps by its minimum and then takes the spare room of its line up to its own text width: its
                # text never decides where the row wraps, so a new clip title does not move the controls or make
                # the monitor's picture jump in size (the canvas tools' drags, 13 November).
                widget = item.widget()
                wanted[id(item)] = max(widget.minimumWidth(), min(widget.sizeHint().width(), area.width()))
                size = QSize(min(widget.minimumWidth(), area.width()), size.height())
            next_x = x + size.width()
            if placed and next_x > area.right() + 1:
                if apply:
                    place_line(widen(placed), y, line_height)
                x = area.x()
                y += line_height + self._line_spacing
                line_height = 0
                placed = []
                next_x = x + size.width()
            placed.append((item, (x, size)))
            x = next_x + self._spacing
            line_height = max(line_height, size.height())
        if apply and placed:
            place_line(widen(placed), y, line_height)
        return y + line_height - rect.y() + margins.bottom()


__all__ = ["FlowLayout"]
