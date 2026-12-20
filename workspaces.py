"""Premiere-style docking panels and workspaces (owner, 2026-11-06: "every tool opens its own panel";
answer to the panel question: "Premiere-style docking").

Every tool lives in a panel (a QDockWidget) that can be docked on any side, stacked with other panels as
tabs, floated as its own window, resized or closed; the program monitor stays in the middle. A row of
workspace tabs (Editing, Color, Effects, Audio, Graphics, Captions, Auto Edit, Learn) switches between
arrangements of the same panels, like Premiere's workspaces bar. Each workspace remembers the user's own
changes; Reset brings back its default; the arrangement of every workspace persists between sessions
(see workspace_settings.py).

A default arrangement is a small function over the manager's helpers (place / tab / split / size), so a new
panel only needs adding to the arrangements it belongs to.
"""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QByteArray, QObject, QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import QDockWidget, QMainWindow, QTabBar, QTabWidget, QWidget

WORKSPACES = ("Editing", "Color", "Effects", "Audio", "Graphics", "Captions", "Auto Edit", "Learn")
# saveState / restoreState version: bump when panel names change, so stale layouts fall back to the defaults.
STATE_VERSION = 10  # 2: Templates, Recipes, Skills and Memory panels; 3: Brand Kit panel; 4: the Vidu panel takes
# the Memory placeholder's place; 5: the Properties panel (step 16); 6: the Captions and Text panels (step 16 batch 2);
# 7: the Sound, Meters and Transcript panels; 8: the Effects & Presets panel (UI_GAP row 20); 9: the Source monitor
# panel beside the Program monitor (UI_GAP row 8); 10: Premiere's layout (owner, 1 Dec 2026) - no Project toolbar,
# slim monitor bars, the timeline's tool strip - saved arrangements return to the defaults once.

LEFT = Qt.DockWidgetArea.LeftDockWidgetArea
RIGHT = Qt.DockWidgetArea.RightDockWidgetArea
BOTTOM = Qt.DockWidgetArea.BottomDockWidgetArea
TOP = Qt.DockWidgetArea.TopDockWidgetArea
HORIZONTAL = Qt.Orientation.Horizontal
VERTICAL = Qt.Orientation.Vertical


class _TabbedTitle(QWidget):
    """The title strip of a panel stacked with others: one pixel high, as its tab already names it. One pixel, not
    none: the panel's own strip is what tells a panel in front from one behind another tab (its visible region)."""

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt API
        return QSize(1, 1)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(1, 1)


class WorkspaceManager(QObject):
    """Owns the panels of one main window and its workspaces."""

    workspaceChanged = Signal(str)

    def __init__(self, window: QMainWindow, parent: QObject | None = None):
        super().__init__(parent or window)
        self.window = window
        self.docks: dict[str, QDockWidget] = {}
        self._factories: dict[str, Callable[[], QWidget]] = {}  # Lazy panels not built yet (add_lazy_panel)
        self._built: dict[str, QWidget] = {}  # Lazy panels once built (kept: another panel may take one in)
        self.layouts: dict[str, Callable[["WorkspaceManager"], None]] = {}
        self.current = WORKSPACES[0]
        self._states: dict[str, QByteArray] = {}
        # The panels each saved arrangement showed. Qt's saved state also brings back panels that were only taken
        # out (it keeps their places), so after a restore every panel not on this list is hidden.
        self._shown: dict[str, list[str]] = {}
        self._switching = False
        # One tidy after every move of the panels (tidy): coalesced, run when Qt has finished the move.
        self._tidy_timer = QTimer(self)
        self._tidy_timer.setSingleShot(True)
        self._tidy_timer.setInterval(0)
        self._tidy_timer.timeout.connect(self.tidy)
        window.setDockNestingEnabled(True)
        window.setDockOptions(QMainWindow.DockOption.AnimatedDocks | QMainWindow.DockOption.AllowNestedDocks
                              | QMainWindow.DockOption.AllowTabbedDocks | QMainWindow.DockOption.GroupedDragging)
        window.setTabPosition(Qt.DockWidgetArea.AllDockWidgetAreas, QTabWidget.TabPosition.North)
        # The timeline at the bottom spans the whole width, as in every editor.
        window.setCorner(Qt.Corner.BottomLeftCorner, BOTTOM)
        window.setCorner(Qt.Corner.BottomRightCorner, BOTTOM)
        self.tab_bar = QTabBar()
        self.tab_bar.setObjectName("WorkspaceTabs")
        self.tab_bar.setAccessibleName("Workspaces")
        self.tab_bar.setDrawBase(False)
        self.tab_bar.setExpanding(False)
        for index, name in enumerate(WORKSPACES):
            self.tab_bar.addTab(name)
            self.tab_bar.setTabToolTip(index, f"{name} workspace (Alt+Shift+{index + 1}). The panels are arranged for "
                                              "this job; drag a panel's title to move it. Window > Workspaces > Reset "
                                              "brings the arrangement back.")
        self.tab_bar.currentChanged.connect(lambda index: self.switch(WORKSPACES[index]) if index >= 0 else None)

    # ----- panels -----
    def add_panel(self, key: str, title: str, widget: QWidget, *, area=LEFT) -> QDockWidget:
        dock = QDockWidget(title, self.window)
        dock.setObjectName(f"panel-{key}")
        dock.setWidget(widget)
        dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetClosable | QDockWidget.DockWidgetFeature.DockWidgetMovable
                         | QDockWidget.DockWidgetFeature.DockWidgetFloatable)
        dock.toggleViewAction().setText(title)
        dock.toggleViewAction().setToolTip(f"Show or hide the {title} panel")
        self.window.addDockWidget(area, dock)
        self.docks[key] = dock
        # Dragged, floated, docked again, closed or shown: the tabs may have changed (sync_title_bars).
        for signal in (dock.topLevelChanged, dock.dockLocationChanged, dock.visibilityChanged):
            signal.connect(self._tidy_soon)
        return dock

    def _tidy_soon(self, *_args) -> None:
        try:
            self._tidy_timer.start()
        except RuntimeError:  # The window is being deleted.
            pass

    def add_lazy_panel(self, key: str, title: str, factory: Callable[[], QWidget], *, area=LEFT) -> QDockWidget:
        """A panel built the first time its dock shows (or build() asks for it): panels the current workspace does
        not show cost nothing at start-up. (The full budget run after steps 5-9 found start-up 0.78 -> 1.06 s, most
        of it from panels added then - the Brand Kit panel alone took 0.12 s - built in workspaces that hide them.)"""
        dock = self.add_panel(key, title, QWidget(), area=area)
        self._factories[key] = factory
        dock.visibilityChanged.connect(lambda visible, key=key: self.build(key) if visible else None)
        return dock

    def build(self, key: str) -> QWidget:
        """The panel's own widget, built now if it was not yet."""
        dock = self.docks[key]
        factory = self._factories.pop(key, None)
        if factory is not None:
            widget = factory()
            dock.setWidget(widget)
            self._built[key] = widget
            if dock.isVisible():
                widget.show()  # Built while its dock is showing: the slots after this one see it visible.
        # The widget itself, also after another panel took it in (the Auto Edit tools are Vidu's Tools tab).
        return self._built.get(key) or dock.widget()

    def built(self, key: str) -> QWidget | None:
        """The panel's widget if it exists already (None while a lazy panel waits), without building it."""
        if key in self._factories or key not in self.docks:
            return None
        return self._built.get(key) or self.docks[key].widget()

    def dock(self, key: str) -> QDockWidget:
        return self.docks[key]

    def show_panel(self, key: str) -> QDockWidget:
        """Bring a panel to the front in the current workspace (shown where it was, or docked right)."""
        dock = self.docks[key]
        if self.window.dockWidgetArea(dock) == Qt.DockWidgetArea.NoDockWidgetArea and not dock.isFloating():
            self.window.addDockWidget(RIGHT, dock)
        dock.show()
        dock.raise_()
        return dock

    # ----- arrangement helpers used by the default layouts -----
    def place(self, key: str, area) -> QDockWidget:
        dock = self.docks[key]
        dock.setFloating(False)
        self.window.addDockWidget(area, dock)
        dock.show()
        return dock

    def tab(self, keys: list[str], *, front: str | None = None) -> None:
        """Stack panels as tabs on the first one (already placed)."""
        first = self.docks[keys[0]]
        for key in keys[1:]:
            dock = self.docks[key]
            dock.setFloating(False)
            self.window.tabifyDockWidget(first, dock)
            dock.show()
        self.docks[front or keys[0]].raise_()

    def split(self, first: str, second: str, orientation) -> None:
        """Put ``second`` beside (HORIZONTAL) or below (VERTICAL) ``first`` (already placed)."""
        dock = self.docks[second]
        dock.setFloating(False)
        self.window.splitDockWidget(self.docks[first], dock, orientation)
        dock.show()

    def size(self, keys: list[str], sizes: list[int], orientation) -> None:
        self.window.resizeDocks([self.docks[k] for k in keys], sizes, orientation)

    def proportion(self, key: str, share: float, orientation) -> None:
        """Size a docked panel to a share of the window's width (HORIZONTAL) or of the height that the monitor and the
        panels share (VERTICAL: the window minus its menu, tool and status bars), so "the timeline is 43 %" means 43 %
        of what you see between the bars, as with the old splitters."""
        total = self.window.width() if orientation == HORIZONTAL else self._panel_height()
        if total > 0:
            self.size([key], [max(64, round(total * share))], orientation)

    def _panel_height(self) -> int:
        from PySide6.QtWidgets import QStatusBar, QToolBar
        window = self.window
        height = window.height()
        menu = window.menuWidget()
        if menu is not None and not menu.isHidden():
            height -= menu.sizeHint().height()
        rows = [bar.sizeHint().height() for bar in window.findChildren(QToolBar)
                if bar.parent() is window and not bar.isHidden() and not bar.isFloating()
                and window.toolBarArea(bar) in (Qt.ToolBarArea.TopToolBarArea, Qt.ToolBarArea.BottomToolBarArea)]
        height -= max(rows, default=0)  # Cutroom keeps its tool bars on one row.
        status = window.findChild(QStatusBar)
        if status is not None and not status.isHidden():
            height -= status.sizeHint().height()
        return height

    # ----- workspaces -----
    def define(self, name: str, arrange: Callable[["WorkspaceManager"], None]) -> None:
        if name not in WORKSPACES:
            raise ValueError(f"Unknown workspace: {name}")
        self.layouts[name] = arrange

    def _remember(self, name: str) -> None:
        """Keep the current arrangement as ``name``'s, with the panels it shows."""
        self._states[name] = self.window.saveState(STATE_VERSION)
        self._shown[name] = sorted(key for key, dock in self.docks.items() if not dock.isHidden())

    def _hide_unlisted(self, name: str) -> None:
        """After a saved arrangement came back: the panels it did not show are hidden (found 2026-11-07: after a
        visit to Auto Edit, Editing showed Auto Edit's panels too, and every switch added more)."""
        shown = self._shown.get(name)
        if shown is None:
            return
        for key, dock in self.docks.items():
            if key not in shown and not dock.isHidden():
                dock.hide()

    def apply_default(self, name: str | None = None) -> None:
        """Arrange ``name`` (default: the current workspace) as designed."""
        name = name or self.current
        for dock in self.docks.values():
            dock.setFloating(False)
            self.window.removeDockWidget(dock)  # Also hides it; the arrangement shows what it uses.
        arrange = self.layouts.get(name)
        if arrange is not None:
            arrange(self)
        self.tidy()
        self._tidy_timer.start()  # Qt finishes some tab bars on its next layout pass.

    def tidy(self) -> None:
        """After the panels moved: no leftover tab bars, and a title strip only where no tab names the panel."""
        self.hide_stray_tab_bars()
        self.sync_title_bars()

    def sync_title_bars(self) -> None:
        """Premiere shows a panel's name once, on its tab. A panel stacked with others shows only its tab (its own
        title strip repeated the tab's name: "Media Bin" over "Media Bin", "Properties" over "Properties"). A
        panel alone, or floating, keeps its title strip - to drag, float and close it."""
        try:
            for dock in self.docks.values():
                tabbed = not dock.isFloating() and any(
                    not other.isHidden() for other in self.window.tabifiedDockWidgets(dock))
                custom = dock.titleBarWidget()
                if tabbed and custom is None:
                    dock.setTitleBarWidget(_TabbedTitle(dock))
                elif not tabbed and custom is not None:
                    dock.setTitleBarWidget(None)
                    custom.deleteLater()
        except RuntimeError:  # The window is being deleted.
            pass

    def hide_stray_tab_bars(self) -> None:
        """Qt leaves the tab bar of an earlier arrangement on the window, drawn over the monitor: a floating
        "Properties | Text" over the Program monitor's Quality list (the owner's screenshot, 1 Dec 2026). A tab
        bar of the window whose tabs are not exactly a group of panels tabbed together now is such a leftover."""
        try:
            window = self.window
            groups = set()
            for dock in self.docks.values():
                if dock.isHidden() or dock.isFloating():
                    continue
                group = [dock, *window.tabifiedDockWidgets(dock)]
                titles = frozenset(member.windowTitle() for member in group if not member.isHidden())
                if len(titles) > 1:
                    groups.add(titles)
            for bar in window.findChildren(QTabBar):
                if bar is self.tab_bar or bar.parent() is not window or bar.isHidden():
                    continue
                if frozenset(bar.tabText(index) for index in range(bar.count())) not in groups:
                    bar.hide()
        except RuntimeError:  # The window is being deleted.
            pass

    def switch(self, name: str) -> None:
        if name not in WORKSPACES:
            raise ValueError(f"Unknown workspace: {name}")
        if self._switching or name == self.current:
            self._sync_tabs()
            return
        self._switching = True
        try:
            self._remember(self.current)
            self.current = name
            state = self._states.get(name)
            if state is None or not self.window.restoreState(state, STATE_VERSION):
                self.apply_default(name)
            else:
                self._hide_unlisted(name)
                self._tidy_timer.start()
            self._sync_tabs()
        finally:
            self._switching = False
        self.workspaceChanged.emit(name)

    def reset(self, name: str | None = None) -> None:
        """Forget the user's changes to a workspace and arrange it as designed."""
        name = name or self.current
        self._states.pop(name, None)
        self._shown.pop(name, None)
        if name == self.current:
            self.apply_default(name)

    def reset_all(self) -> None:
        self._states.clear()
        self._shown.clear()
        self.apply_default(self.current)

    def _sync_tabs(self) -> None:
        index = WORKSPACES.index(self.current)
        if self.tab_bar.currentIndex() != index:
            self.tab_bar.blockSignals(True)
            self.tab_bar.setCurrentIndex(index)
            self.tab_bar.blockSignals(False)

    # ----- persistence (workspace_settings stores what these return) -----
    def snapshot(self) -> dict:
        self._remember(self.current)
        return {"workspace": self.current, "states": dict(self._states),
                "shown": {name: list(keys) for name, keys in self._shown.items()}}

    def restore_snapshot(self, current: str, states: dict[str, QByteArray], shown: dict | None = None) -> bool:
        """Adopt saved arrangements (and the panels each showed); the current one is applied. False if nothing
        usable was saved."""
        self._states = {name: state for name, state in states.items() if name in WORKSPACES}
        self._shown = {name: [str(key) for key in keys] for name, keys in (shown or {}).items()
                       if name in self._states and isinstance(keys, list)}
        if current not in WORKSPACES:
            current = WORKSPACES[0]
        self.current = current
        self._sync_tabs()
        state = self._states.get(current)
        if state is not None and self.window.restoreState(state, STATE_VERSION):
            self._hide_unlisted(current)
            self._tidy_timer.start()
            return True
        self._states.pop(current, None)
        self.apply_default(current)
        return False


class PanelTabs:
    """The old left tab widget's interface (Media Bin / Picture and Motion / History) over docked panels.

    Older code, tests and benchmark scripts address those three as tabs by index; with docking they are
    panels. ``setCurrentIndex`` brings a panel to the front, ``currentIndex`` / ``currentWidget`` report the
    one most recently brought forward or shown. The Media Bin is left out while it sits above Picture and
    Motion (the "side" layout), as it was with the tab widget.
    """

    def __init__(self, manager: WorkspaceManager, entries: list[tuple[str, str]], side: Callable[[], bool]):
        self._manager = manager
        self._entries = entries  # (panel key, old tab title)
        self._side = side
        self._front = entries[0][0]
        for key, _title in entries:
            manager.docks[key].visibilityChanged.connect(
                lambda visible, key=key: self._shown(key) if visible else None)

    def _shown(self, key: str) -> None:
        dock = self._manager.docks[key]
        if not dock.isFloating():
            self._front = key

    def _keys(self) -> list[str]:
        return [key for key, _title in self._entries if not (self._side() and key == self._entries[0][0])]

    def count(self) -> int:
        return len(self._keys())

    def tabText(self, index: int) -> str:  # noqa: N802 - mirrors QTabWidget
        titles = dict(self._entries)
        return titles[self._keys()[index]]

    def indexOf(self, widget) -> int:  # noqa: N802
        for index, key in enumerate(self._keys()):
            if self._manager.docks[key].widget() is widget:
                return index
        return -1

    def widget(self, index: int):
        return self._manager.docks[self._keys()[index]].widget()

    def setCurrentIndex(self, index: int) -> None:  # noqa: N802
        keys = self._keys()
        if 0 <= index < len(keys):
            self._manager.show_panel(keys[index])
            self._front = keys[index]

    def currentIndex(self) -> int:  # noqa: N802
        keys = self._keys()
        return keys.index(self._front) if self._front in keys else 0

    def currentWidget(self):  # noqa: N802
        keys = self._keys()
        return self._manager.docks[keys[self.currentIndex()]].widget() if keys else None


__all__ = ["WORKSPACES", "STATE_VERSION", "WorkspaceManager", "PanelTabs", "LEFT", "RIGHT", "BOTTOM", "TOP",
           "HORIZONTAL", "VERTICAL"]
