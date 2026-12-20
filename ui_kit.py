"""The small UI kit (docs/UI_SYSTEM.md): one implementation each of the pieces the panels rebuilt for themselves.

    hint(text)                    a wrapped line of help in the muted colour
    caption(text)                 the same, one size smaller (a note under a control)
    section_title(text)           a section's heading inside a panel
    EmptyState(text, action="")   what a panel shows when it has nothing to show: one sentence that says what to
                                  do and, when given, ONE button that does it (the clicked signal)
    Chip(text)                    a small rounded switch for a filter or a choice
    IconButton(name, tip)         a flat square button with a drawing from ui_icons; the tooltip is required,
                                  because a drawing alone tells a new user nothing
    action_button(action, name)   the same, as a menu action's own button (same key and tooltip as the menu)
    MonitorBar(left, centre, right)  a monitor's one slim bar under the picture (Premiere): the buttons centred,
                                  on a second line when the monitor is narrow
    ToolStrip()                   the timeline's tools in one column, more columns when the panel is short
    CollapsibleGroup(title, caption, key=...)   a heading that folds its controls away; with a key it remembers
                                  whether it was open in a PanelMemory (panel_memory() is the shared one, attached
                                  to <data>/panels.json by the panels when they find their window's data folder)
    StepStrip(["Intent", ...])    numbered steps with a state each: waiting, now, done, blocked

The looks are in ui_theme.STYLESHEET, by role (QLabel[role="hint"], QToolButton[role="chip"], ...), so a widget
made here and one styled by hand look the same. Spacing is 4, 8 or 12 pixels (SPACE); corners are 4 pixels on
controls and 6 on cards (RADIUS_CONTROL, RADIUS_CARD).
"""

from __future__ import annotations

import weakref

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QLayout, QPushButton, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

import ui_icons

SPACE = (4, 8, 12)
RADIUS_CONTROL, RADIUS_CARD = 4, 6


def _label(text: str, role: str, *, wrap: bool = True) -> QLabel:
    label = QLabel(text)
    label.setProperty("role", role)
    label.setWordWrap(wrap)
    return label


def hint(text: str = "") -> QLabel:
    """A wrapped line of help in the muted colour."""
    return _label(text, "hint")


def caption(text: str = "") -> QLabel:
    """A wrapped note one size smaller than a hint: under a control, or a panel's opening line."""
    return _label(text, "caption")


def section_title(text: str) -> QLabel:
    """A section's heading inside a panel (one line)."""
    return _label(text, "section", wrap=False)


class EmptyState(QWidget):
    """What a panel shows when it has nothing to show: a sentence that says what to do, and - when ``action`` is
    given - one button that does it. ``clicked`` is the button's."""

    clicked = Signal()

    def __init__(self, text: str = "", action: str = "", parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE[2], SPACE[2], SPACE[2], SPACE[2])
        layout.setSpacing(SPACE[1])
        self.label = hint(text)
        self.label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.button = QPushButton(action)
        self.button.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.button.setVisible(bool(action))
        self.button.clicked.connect(self.clicked.emit)
        layout.addWidget(self.label)
        layout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addStretch(1)
        self.setAccessibleName(text)

    def text(self) -> str:
        return self.label.text()

    def setText(self, text: str) -> None:  # noqa: N802 - reads like the QLabel it replaces
        self.label.setText(text)
        self.setAccessibleName(text)

    def set_action(self, action: str) -> None:
        """The button's words; "" hides the button."""
        self.button.setText(action)
        self.button.setVisible(bool(action))


class Chip(QToolButton):
    """A small rounded switch for a filter or a choice (checked = on)."""

    def __init__(self, text: str, *, checked: bool = False, tip: str = "", parent=None):
        super().__init__(parent)
        self.setText(text)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setProperty("role", "chip")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(text)
        if tip:
            self.setToolTip(tip)


class IconButton(QToolButton):
    """A flat square button with a drawing from ui_icons. ``tip`` says what it does (required): it is the tooltip
    and the name a screen reader says. ``token`` colours the drawing; a checkable button is lit in the accent
    colour while it is on."""

    def __init__(self, name: str, tip: str, *, size: int = ui_icons.DEFAULT_SIZE, checkable: bool = False,
                 token: str = "text.secondary", parent=None):
        super().__init__(parent)
        if not tip.strip():
            raise ValueError("An icon button needs a tooltip: a drawing alone says nothing.")
        self._size, self._token = int(size), token
        self.setProperty("role", "icon")
        self.setCheckable(checkable)
        self.setAutoRaise(True)
        self.setIconSize(ui_icons.icon_size(self._size))
        self.setFixedSize(self._size + 2 * SPACE[0] + 2, self._size + 2 * SPACE[0] + 2)
        self.setToolTip(tip)
        self.setAccessibleName(tip.split(".")[0].split("(")[0].strip())
        self.icon_name = ""
        self.set_icon(name)

    def set_icon(self, name: str) -> None:
        """Another drawing on the same button (Play becomes Pause)."""
        self.setIcon(ui_icons.icon(name, self._token, self._size))
        self.icon_name = name


def action_button(action, name: str, *, size: int = ui_icons.DEFAULT_SIZE, token: str = "text.secondary",
                  parent=None) -> QToolButton:
    """A flat icon button that IS a menu action (its default action): the same command, key and tooltip as the menu
    item, so a monitor's button and the Sequence menu never disagree. The drawing is shown on the button only (the
    menus stay words, as in Premiere); the button's text() is the action's short icon text."""
    action.setIcon(ui_icons.icon(name, token, size))
    action.setIconVisibleInMenu(False)
    button = QToolButton(parent)
    button.setProperty("role", "icon")
    button.setAutoRaise(True)
    button.setDefaultAction(action)
    button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
    button.setIconSize(ui_icons.icon_size(size))
    button.setFixedSize(size + 2 * SPACE[0] + 2, size + 2 * SPACE[0] + 2)
    button.setAccessibleName((action.toolTip() or action.text()).split(" (")[0].rstrip("."))
    button.icon_name = name
    return button


class _ThreePartLayout(QLayout):
    """left | centre | right on one line, the centre part centred on the whole width (Premiere's monitor bar). When
    the line is too narrow for the three, the centre part takes a second line of its own, centred."""

    def __init__(self, parent=None, *, spacing: int = SPACE[1], line_spacing: int = SPACE[0]):
        super().__init__(parent)
        self._items: list = []
        self._gap = spacing
        self._line_gap = line_spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item) -> None:  # noqa: N802 - Qt API
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):  # noqa: N802
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):  # noqa: N802
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):  # noqa: N802
        return Qt.Orientation.Horizontal

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def _parts(self):
        """(left, centre, right) size hints; a hidden part counts as empty."""
        hints = []
        for item in (self._items + [None, None, None])[:3]:
            hidden = item is None or (item.widget() is not None and item.widget().isHidden())
            hints.append(QSize(0, 0) if hidden else item.sizeHint())
        return hints

    def _one_line_width(self) -> int:
        left, centre, right = self._parts()
        return centre.width() + 2 * max(left.width(), right.width()) + 2 * self._gap

    def _margins(self) -> tuple[int, int]:
        margins = self.contentsMargins()
        return margins.left() + margins.right(), margins.top() + margins.bottom()

    def _centre_height(self, width: int) -> int:
        """The centre part's height at ``width``: its buttons wrap when even a line of their own is too narrow."""
        item = self._items[1] if len(self._items) > 1 else None
        if item is None or (item.widget() is not None and item.widget().isHidden()):
            return 0
        hint = item.sizeHint()
        if width >= hint.width() or not item.hasHeightForWidth():
            return hint.height()
        return item.heightForWidth(max(1, width))

    def _sides_height(self, width: int) -> int:
        """The time and the wrench on one line, or - in a very narrow monitor - on two."""
        left, _centre, right = self._parts()
        if left.width() + right.width() + self._gap <= width:
            return max(left.height(), right.height())
        return left.height() + self._line_gap + right.height()

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        left, centre, right = self._parts()
        across, down = self._margins()
        if width - across >= self._one_line_width():
            return max(left.height(), centre.height(), right.height()) + down
        return self._sides_height(width - across) + self._line_gap + self._centre_height(width - across) + down

    def sizeHint(self) -> QSize:  # noqa: N802
        left, centre, right = self._parts()
        across, down = self._margins()
        return QSize(self._one_line_width() + across, max(left.height(), centre.height(), right.height()) + down)

    def minimumSize(self) -> QSize:  # noqa: N802
        """As narrow as the centre part allows (its widest button when it wraps), or the two side parts."""
        left, centre, right = self._parts()
        across, down = self._margins()
        centre_min = self._items[1].minimumSize().width() if len(self._items) > 1 else 0
        width = max(min(centre.width(), centre_min), left.width(), right.width())
        return QSize(width + across, max(left.height(), centre.height(), right.height()) + down)

    def setGeometry(self, rect) -> None:  # noqa: N802
        super().setGeometry(rect)
        if len(self._items) < 3:
            return
        margins = self.contentsMargins()
        area = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        left, centre, right = self._parts()
        one_line = area.width() >= self._one_line_width()
        sides_on_one_line = left.width() + right.width() + self._gap <= area.width()
        top_height = max(left.height(), right.height(), centre.height() if one_line else 0)
        right_width = min(right.width(), area.width())
        left_width = min(left.width(), area.width())

        def place(item, x, y, width, height, line_height):
            item.setGeometry(QRect(x, y + (line_height - height) // 2, width, height))
        place(self._items[0], area.x(), area.y(), left_width, left.height(),
              top_height if sides_on_one_line else left.height())
        right_top = area.y() if sides_on_one_line else area.y() + left.height() + self._line_gap
        place(self._items[2], area.right() + 1 - right_width, right_top, right_width, right.height(),
              top_height if sides_on_one_line else right.height())
        width = min(centre.width(), area.width())
        x = area.x() + (area.width() - width) // 2
        if one_line:
            place(self._items[1], x, area.y(), width, centre.height(), top_height)
        else:
            height = self._centre_height(width)
            top = area.y() + self._sides_height(area.width()) + self._line_gap
            place(self._items[1], x, top, width, height, height)


class MonitorBar(QWidget):
    """A monitor's one slim bar under the picture, as in Premiere: ``left`` (the time and the Fit list), ``centre``
    (the buttons, centred) and ``right`` (the wrench and the duration). A narrow monitor puts the buttons on a second
    line instead of making the panel wider."""

    def __init__(self, left: QWidget, centre: QWidget, right: QWidget, parent=None):
        super().__init__(parent)
        self.left, self.centre, self.right = left, centre, right
        layout = _ThreePartLayout(self)
        layout.setContentsMargins(SPACE[1], SPACE[0], SPACE[1], SPACE[0])
        for part in (left, centre, right):
            layout.addWidget(part)
        # Not Fixed: a fixed height would hold the bar to one line, and the second line (the buttons of a narrow
        # monitor) would be drawn outside it.
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def one_line(self) -> bool:
        """True when the buttons share the line with the time and the wrench."""
        layout = self.layout()
        margins = layout.contentsMargins()
        return self.width() - margins.left() - margins.right() >= layout._one_line_width()


class ToolStrip(QWidget):
    """Premiere's tool strip: the timeline's tools as icon buttons in one column beside the tracks. A short panel
    wraps them into more columns instead of making the window taller."""

    def __init__(self, parent=None, *, spacing: int = 2, padding: int = SPACE[0]):
        super().__init__(parent)
        self.buttons: list[QWidget] = []
        self._columns = 1
        self._gap, self._pad = spacing, padding
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        self.setAccessibleName("Tools")

    def add(self, button: QWidget) -> QWidget:
        button.setParent(self)
        self.buttons.append(button)
        self._place()
        self.updateGeometry()
        return button

    def columns(self) -> int:
        return self._columns

    def _cell(self) -> QSize:
        size = QSize(0, 0)
        for button in self.buttons:
            size = size.expandedTo(button.sizeHint())
        return size

    def _size_for(self, columns: int) -> QSize:
        cell, count = self._cell(), max(1, len(self.buttons))
        rows = -(-count // max(1, columns))
        return QSize(columns * cell.width() + (columns - 1) * self._gap + 2 * self._pad,
                     rows * cell.height() + (rows - 1) * self._gap + 2 * self._pad)

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt API
        return self._size_for(self._columns)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        cell = self._cell()
        return QSize(self._size_for(self._columns).width(), cell.height() + 2 * self._pad)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        cell = self._cell()
        rows = max(1, (self.height() - 2 * self._pad + self._gap) // max(1, cell.height() + self._gap))
        columns = max(1, -(-len(self.buttons) // rows))
        if columns != self._columns:
            self._columns = columns
            self.updateGeometry()
        self._place()

    def _place(self) -> None:
        cell = self._cell()
        rows = max(1, -(-len(self.buttons) // self._columns))
        for index, button in enumerate(self.buttons):
            column, row = divmod(index, rows)
            button.setGeometry(self._pad + column * (cell.width() + self._gap),
                               self._pad + row * (cell.height() + self._gap), cell.width(), cell.height())


class PanelMemory:
    """What a panel remembers between sessions (which of its groups are open, ...): small JSON values by key.

    In memory until ``attach(path)`` names the file: then the file's values are read for every key this session has
    not changed, and every later change is written at once. A damaged or missing file is an empty memory, never an
    error. ``panel_memory()`` is the one memory the panels share; a test gives a panel its own."""

    def __init__(self, path=None):
        self.values: dict = {}
        self.path = None
        self._changed: set[str] = set()
        self._watchers: list = []
        if path is not None:
            self.attach(path)

    def get(self, key: str, default=None):
        return self.values.get(key, default)

    def set(self, key: str, value) -> None:
        if self.values.get(key, _NOTHING) == value:
            return
        self.values[key] = value
        self._changed.add(key)
        self._write()

    def attach(self, path) -> bool:
        """Read ``path`` (JSON) and keep writing to it. Returns False when the file could not be read (the memory
        stays as it is and still writes to the path). Attaching the same path again does nothing."""
        import json
        from pathlib import Path
        path = Path(path)
        if self.path == path:
            return True
        self.path = path
        read = True
        try:
            stored = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
            if not isinstance(stored, dict):
                stored, read = {}, False
        except (OSError, ValueError):
            stored, read = {}, False
        for key, value in stored.items():
            if key not in self._changed:
                self.values[key] = value
        if self._changed:
            self._write()
        self._notify()
        return read

    def watch(self, callback) -> None:
        """``callback()`` runs after attach() has read a file, so a group can show its remembered state. A bound
        method is held weakly: a group that is gone is simply skipped."""
        self._watchers.append(weakref.WeakMethod(callback) if hasattr(callback, "__self__") else callback)

    def _notify(self) -> None:
        alive = []
        for reference in self._watchers:
            callback = reference() if isinstance(reference, weakref.ref) else reference
            if callback is None:
                continue
            alive.append(reference)
            try:
                callback()
            except RuntimeError:   # The group's widget was deleted by its parent already.
                alive.pop()
        self._watchers = alive

    def _write(self) -> None:
        if self.path is None:
            return
        import json
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.values, indent=1, sort_keys=True), encoding="utf-8")
        except (OSError, TypeError, ValueError):
            pass


_NOTHING = object()
_MEMORY = PanelMemory()


def panel_memory() -> PanelMemory:
    """The memory every panel shares (attach it to <data>/panels.json once the data folder is known)."""
    return _MEMORY


class _HeaderRow(QWidget):
    """The heading row of a CollapsibleGroup: a click on the title toggles the chevron button."""

    def __init__(self, button: QToolButton, parent=None):
        super().__init__(parent)
        self._button = button

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.MouseButton.LeftButton:
            self._button.click()
            event.accept()
            return
        super().mousePressEvent(event)


class CollapsibleGroup(QWidget):
    """A group of controls under one heading that folds away with a click on the heading. ``key`` names it in a
    PanelMemory (``memory``, or the shared one), so it opens or stays folded as it was last time."""

    toggled = Signal(bool)

    def __init__(self, title: str, caption_text: str = "", *, key: str = "", memory: PanelMemory | None = None,
                 open: bool = True, parent=None):
        super().__init__(parent)
        self.key = key
        self.memory = memory if memory is not None else panel_memory()
        self.title = title
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE[0])
        # The heading row: a chevron button and the title; a click anywhere on the row folds or opens the group.
        self._open = True
        self.header = QToolButton()   # Not checkable: a lit (accent) square beside every open title would shout.
        self.header.setProperty("role", "icon")
        self.header.setAutoRaise(True)
        self.header.setIconSize(ui_icons.icon_size(14))
        self.header.setFixedSize(14 + 2 * SPACE[0] + 2, 14 + 2 * SPACE[0] + 2)
        self.header.setCursor(Qt.CursorShape.PointingHandCursor)
        self.header.setToolTip(f"Show or hide {title}.")
        self.header.setAccessibleName(title)
        self.header.clicked.connect(lambda _checked=False: self.toggle())
        self.title_label = section_title(title)
        self.title_label.setCursor(Qt.CursorShape.PointingHandCursor)
        row = _HeaderRow(self.header)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(SPACE[0])
        row_layout.addWidget(self.header)
        row_layout.addWidget(self.title_label, 1)
        layout.addWidget(row)
        self.body = QWidget()
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(SPACE[1], 0, 0, SPACE[1])
        self.body_layout.setSpacing(SPACE[1])
        self.caption = caption(caption_text)
        self.caption.setVisible(bool(caption_text))
        self.body_layout.addWidget(self.caption)
        layout.addWidget(self.body)
        self.set_open(self._remembered(open), remember=False)
        if self.key:
            self.memory.watch(self._restore)

    def _remembered(self, default: bool) -> bool:
        if not self.key:
            return default
        value = self.memory.get(self.key)
        return bool(value) if isinstance(value, bool) else default

    def _restore(self) -> None:
        self.set_open(self._remembered(self.is_open()), remember=False)

    def add(self, widget: QWidget) -> QWidget:
        self.body_layout.addWidget(widget)
        return widget

    def add_layout(self, layout) -> None:
        self.body_layout.addLayout(layout)

    def is_open(self) -> bool:
        return self._open

    def set_open(self, open: bool, *, remember: bool = True) -> None:
        """Open or fold the group; ``remember`` writes the state under the group's key."""
        self._show(bool(open))
        if remember and self.key:
            self.memory.set(self.key, bool(open))

    def toggle(self) -> None:
        """The click on the heading: the other state, remembered, and ``toggled`` emitted."""
        self.set_open(not self._open)
        self.toggled.emit(self._open)

    def _show(self, open: bool) -> None:
        self._open = open
        self.body.setVisible(open)
        self.header.setIcon(ui_icons.icon("chevron-down" if open else "chevron-right"))
        self.header.setAccessibleDescription("Open" if open else "Folded")


STEP_STATES = {  # state: (the drawing, its colour token, the words a screen reader says)
    "waiting": ("circle", "text.faint", "not yet"),
    "now": ("circle-dot", "accent", "now"),
    "done": ("circle-check", "state.ok", "done"),
    "blocked": ("circle-alert", "state.danger", "needs a fix"),
}


class StepStrip(QWidget):
    """A row of numbered steps, each with its state (waiting, now, done, blocked), for a job done in order."""

    def __init__(self, steps, parent=None):
        super().__init__(parent)
        from flow_layout import FlowLayout
        self.names = [str(step) for step in steps]
        self.states = ["waiting"] * len(self.names)
        self.items: list[tuple[QLabel, QLabel]] = []
        flow = FlowLayout(self, spacing=SPACE[2], line_spacing=SPACE[0])
        for number, name in enumerate(self.names, start=1):
            item = QWidget()
            row = QHBoxLayout(item)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(SPACE[0])
            picture = QLabel()
            words = QLabel(f"{number} {name}")
            row.addWidget(picture)
            row.addWidget(words)
            flow.addWidget(item)
            self.items.append((picture, words))
        self.setAccessibleName("Steps")
        self.set_states(self.states)

    def state(self, step) -> str:
        return self.states[self._index(step)]

    def set_state(self, step, state: str) -> None:
        if state not in STEP_STATES:
            raise ValueError(f"A step is waiting, now, done or blocked, not {state!r}.")
        index = self._index(step)
        self.states[index] = state
        picture, words = self.items[index]
        drawing, token, said = STEP_STATES[state]
        picture.setPixmap(ui_icons.pixmap(drawing, token, 14))
        font = words.font()
        font.setBold(state == "now")
        words.setFont(font)
        words.setEnabled(state != "waiting")   # A waiting step is in the faint colour, like its circle.
        words.setAccessibleName(f"Step {index + 1}, {self.names[index]}: {said}")
        words.setToolTip(f"{self.names[index]}: {said}.")

    def set_states(self, states) -> None:
        for index, state in enumerate(states):
            self.set_state(index, state)

    def _index(self, step) -> int:
        if isinstance(step, str):
            return self.names.index(step)
        return int(step)


__all__ = ["Chip", "CollapsibleGroup", "EmptyState", "IconButton", "MonitorBar", "PanelMemory", "RADIUS_CARD",
           "RADIUS_CONTROL", "SPACE", "STEP_STATES", "StepStrip", "ToolStrip", "action_button", "caption", "hint",
           "panel_memory", "section_title"]
